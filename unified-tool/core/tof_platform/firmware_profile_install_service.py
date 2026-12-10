"""人工审核后的只读 ToF Profile Provider 两阶段安装服务。

预检只读取候选四件套、Manifest、Keil 工程和既有安装文件；正式安装必须
重新得到相同计划摘要并携带独立授权。目标路径固定在本模块中，调用方不能传入
输出目录或工程路径。安装不编译、不连接设备、不写 Flash，也不提升 T1/V1/F1。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .firmware_profile_export_service import (
    FIRMWARE_PROFILE_DIAGNOSTIC_SCOPE,
    FIRMWARE_PROFILE_INSTALL_SCOPE,
    FIRMWARE_PROFILE_REVIEW_CONFIRMATION,
    FIRMWARE_PROFILE_REVIEW_DECISION,
)

FIRMWARE_PROFILE_INSTALL_REQUEST_SCHEMA_VERSION = 1
FIRMWARE_PROFILE_INSTALL_CONFIRMATION = "AUTHORIZE_INSTALL_READ_ONLY_TOF_PROFILE_PROVIDER"
_STG2_SECTION = "0x53544732"


class FirmwareProfileInstallError(ValueError):
    """候选、工程、计划或授权不满足合同时的失败关闭错误。"""


@dataclass(frozen=True)
class _InstallTarget:
    key: str
    product_mode: int
    provider_symbol: str
    install_dir: Path
    project_file: Path
    source_name: str
    header_name: str
    data_name: str
    manifest_name: str
    project_source_path: str
    shadow_anchor_name: str


_TARGETS: dict[str, _InstallTarget] = {
    "i2": _InstallTarget(
        "i2", 1, "I2_TofPublicShadow_GetProfile",
        Path("E:/tof/weiyingi2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/Measuring/tof_ranging_profile_generated_i2"),
        Path("E:/tof/weiyingi2/MCU_研发_YUAN_F_9501-000-02171_MCU/bsp/GD32F150/project.uvprojx"),
        "tof_ranging_profile_generated_i2.c",
        "tof_ranging_profile_generated_i2.h",
        "tof_ranging_profile_generated_i2_data.inc",
        "tof_ranging_profile_generated_i2.manifest.json",
        r"..\..\components\Measuring\tof_ranging_profile_generated_i2\tof_ranging_profile_generated_i2.c",
        "I2_Tof_Public_Shadow_Hook.c",
    ),
    "j58": _InstallTarget(
        "j58", 2, "J58_TofPublicShadow_GetProfile",
        Path("E:/tof/ruanjianshenzhenxuexi/J58C0/J51GE_DF_mcu_project_20240826/components/Measuring/tof_ranging_profile_generated_j58"),
        Path("E:/tof/ruanjianshenzhenxuexi/J58C0/J51GE_DF_mcu_project_20240826/Template/Keil_project/Project.uvprojx"),
        "tof_ranging_profile_generated_j58.c",
        "tof_ranging_profile_generated_j58.h",
        "tof_ranging_profile_generated_j58_data.inc",
        "tof_ranging_profile_generated_j58.manifest.json",
        r"..\..\components\Measuring\tof_ranging_profile_generated_j58\tof_ranging_profile_generated_j58.c",
        "J58_Tof_Public_Shadow_Hook.c",
    ),
}

_INSTALL_LOCK = threading.Lock()
_SHA256_RE = re.compile(r"^[0-9A-Fa-f]{64}$")
_UTC_SECONDS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest().upper()


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _plain(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False))


def _mapping(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise FirmwareProfileInstallError(f"{path} 必须是对象")
    return value


def _exact(value: Any, path: str, fields: set[str]) -> Mapping[str, Any]:
    result = _mapping(value, path)
    keys = set(result)
    if keys != fields:
        raise FirmwareProfileInstallError(
            f"{path} 字段不精确：缺少={sorted(fields - keys)}；未知={sorted(str(x) for x in keys - fields)}"
        )
    return result


def _request(source: Any, path: str = "request") -> Mapping[str, Any]:
    if isinstance(source, str):
        try:
            value = json.loads(source)
        except json.JSONDecodeError as exc:
            raise FirmwareProfileInstallError(f"{path} JSON 无法解析：{exc}") from exc
    elif isinstance(source, (bytes, bytearray)):
        try:
            value = json.loads(bytes(source).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FirmwareProfileInstallError(f"{path} JSON 无法解析：{exc}") from exc
    else:
        value = source
    return _mapping(value, path)


def _target(value: Any) -> _InstallTarget:
    if not isinstance(value, str):
        raise FirmwareProfileInstallError("candidate_package.target 必须是字符串")
    try:
        return _TARGETS[value.strip().lower()]
    except KeyError as exc:
        raise FirmwareProfileInstallError("candidate_package.target 只能是 i2 或 j58") from exc


def _names(target: _InstallTarget) -> tuple[str, ...]:
    return target.header_name, target.data_name, target.source_name, target.manifest_name


def _stage_rows(value: Any, path: str) -> tuple[dict[str, Any], ...]:
    if not isinstance(value, list) or len(value) != 3:
        raise FirmwareProfileInstallError(f"{path} 必须严格包含三段")
    rows: list[dict[str, Any]] = []
    seen: set[int] = set()
    for index, raw in enumerate(value):
        row = dict(_mapping(raw, f"{path}[{index}]"))
        stage_id = row.get("stage_id")
        digest = row.get("stage_config_hash")
        if type(stage_id) is not int or stage_id not in (0, 1, 2) or stage_id in seen:
            raise FirmwareProfileInstallError(f"{path}[{index}].stage_id 非法或重复")
        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest) or set(digest.upper()) == {"0"}:
            raise FirmwareProfileInstallError(f"{path}[{index}].stage_config_hash 非法或全零")
        seen.add(stage_id)
        row["stage_config_hash"] = digest.upper()
        rows.append(row)
    return tuple(sorted(rows, key=lambda row: int(row["stage_id"])))


def _validate_stg2_payloads(value: Any) -> None:
    """候选必须精确携带S0/S1/S2三份STG2，旧STP1不能进入Git副本。"""

    if not isinstance(value, list):
        raise FirmwareProfileInstallError("manifest.payloads必须是列表")
    expected = {f"profile.stage_policies[{stage}].parameters" for stage in range(3)}
    found: set[str] = set()
    for index, raw in enumerate(value):
        row = _mapping(raw, f"manifest.payloads[{index}]")
        path = row.get("path")
        if path not in expected:
            continue
        if (
            path in found
            or row.get("section_id") != _STG2_SECTION
            or row.get("c_type")
            != "tof_stage_policy_independent_gates_v1_params_t"
            or row.get("schema_version") != 1
        ):
            raise FirmwareProfileInstallError(f"{path}不是唯一STG2 schema 1载荷")
        found.add(str(path))
    if found != expected:
        raise FirmwareProfileInstallError("Manifest未精确包含S0/S1/S2三份STG2载荷")


def _validate_candidate(source: Any) -> tuple[_InstallTarget, dict[str, Any], dict[str, bytes]]:
    candidate = dict(_mapping(source, "candidate_package"))
    if candidate.get("success") is not True or candidate.get("schema_version") != 2:
        raise FirmwareProfileInstallError("候选 success/schema_version 不满足安装合同")
    if candidate.get("status") != "H1_DIAGNOSTIC_GIT_COPY_ONLY_EXPORT_READY":
        raise FirmwareProfileInstallError("候选状态不是H1诊断Git副本候选")
    if (
        candidate.get("evidence_scope") != FIRMWARE_PROFILE_DIAGNOSTIC_SCOPE
        or candidate.get("install_scope") != FIRMWARE_PROFILE_INSTALL_SCOPE
        or
        candidate.get("execution_mode") != "PUBLIC_SHADOW"
        or candidate.get("release_policy") != "NOT_RELEASE_ELIGIBLE"
        or candidate.get("flash_policy") != "PROHIBITED"
    ):
        raise FirmwareProfileInstallError("候选必须明确限定为 PUBLIC_SHADOW、不可发布且禁止写 Flash")
    for field in ("firmware_project_written", "flash_written", "release_eligible"):
        if candidate.get(field) is not False:
            raise FirmwareProfileInstallError(f"candidate_package.{field} 必须为 false")
    target = _target(candidate.get("target"))
    if candidate.get("provider_symbol") != target.provider_symbol:
        raise FirmwareProfileInstallError("候选 Provider 符号与目标不一致")
    profile = _mapping(candidate.get("profile"), "candidate_package.profile")
    if (
        profile.get("provenance_scope") != "SYNTHETIC"
        or profile.get("release_policy") != "NEVER"
    ):
        raise FirmwareProfileInstallError("候选Profile必须保持SYNTHETIC/NEVER")
    if profile.get("product_mode") != target.product_mode:
        raise FirmwareProfileInstallError("候选产品模式与目标不一致")
    profile_sha = profile.get("content_sha256")
    if not isinstance(profile_sha, str) or not _SHA256_RE.fullmatch(profile_sha):
        raise FirmwareProfileInstallError("候选 Profile SHA-256 非法")
    stages = _stage_rows(candidate.get("stage_configs"), "candidate_package.stage_configs")

    review = _mapping(candidate.get("review"), "candidate_package.review")
    if review.get("decision") != FIRMWARE_PROFILE_REVIEW_DECISION or review.get("confirmation") != FIRMWARE_PROFILE_REVIEW_CONFIRMATION:
        raise FirmwareProfileInstallError("候选人工审核记录无效")
    if review.get("profile_sha256") != profile_sha or review.get("profile_crc32") != profile.get("content_crc32") or review.get("profile_version") != profile.get("profile_version"):
        raise FirmwareProfileInstallError("候选人工审核身份与 Profile 不一致")

    manifest = dict(_mapping(candidate.get("manifest"), "candidate_package.manifest"))
    if (
        manifest.get("schema_version") != 2
        or manifest.get("kind") != "UNIFIED_TOF_FIRMWARE_PROFILE_C99_CANDIDATE"
        or manifest.get("candidate_status") != "H1_DIAGNOSTIC_GIT_COPY_ONLY_NOT_FLASHED"
        or manifest.get("evidence_scope") != FIRMWARE_PROFILE_DIAGNOSTIC_SCOPE
        or manifest.get("install_scope") != FIRMWARE_PROFILE_INSTALL_SCOPE
        or manifest.get("execution_mode") != "PUBLIC_SHADOW"
        or manifest.get("release_policy") != "NOT_RELEASE_ELIGIBLE"
        or manifest.get("flash_policy") != "PROHIBITED"
    ):
        raise FirmwareProfileInstallError("Manifest schema/kind/status 无效")
    safety = _mapping(manifest.get("safety"), "manifest.safety")
    if (
        safety.get("diagnostic_only") is not True
        or safety.get("git_copy_only") is not True
        or
        safety.get("shadow_only") is not True
        or safety.get("not_release_eligible") is not True
        or safety.get("flash_prohibited") is not True
        or safety.get("release_eligible") is not False
        or safety.get("flash_written") is not False
    ):
        raise FirmwareProfileInstallError("Manifest 安全边界未闭合")
    manifest_target = _mapping(manifest.get("target"), "manifest.target")
    if manifest_target.get("key") != target.key or manifest_target.get("product_mode") != target.product_mode or manifest_target.get("provider_symbol") != target.provider_symbol:
        raise FirmwareProfileInstallError("Manifest 目标身份不一致")
    manifest_profile = _mapping(manifest.get("profile"), "manifest.profile")
    for field in ("content_sha256", "content_crc32", "profile_version", "product_mode",
                  "provenance_scope", "release_policy"):
        if manifest_profile.get(field) != profile.get(field):
            raise FirmwareProfileInstallError(f"Manifest profile.{field} 不一致")
    manifest_stages = _stage_rows(manifest.get("stage_configs"), "manifest.stage_configs")
    if [x["stage_config_hash"] for x in manifest_stages] != [x["stage_config_hash"] for x in stages]:
        raise FirmwareProfileInstallError("Manifest StageConfig 摘要不一致")
    if _plain(manifest.get("review")) != _plain(review):
        raise FirmwareProfileInstallError("Manifest 审核记录不一致")
    _validate_stg2_payloads(manifest.get("payloads"))

    raw_files = candidate.get("files")
    if not isinstance(raw_files, list) or len(raw_files) != 4:
        raise FirmwareProfileInstallError("候选必须严格包含 C/H/INC/Manifest 四件套")
    expected = set(_names(target))
    payloads: dict[str, bytes] = {}
    for index, raw in enumerate(raw_files):
        item = _mapping(raw, f"candidate_package.files[{index}]")
        name = item.get("relative_path")
        if not isinstance(name, str) or name not in expected or Path(name).name != name or name in payloads:
            raise FirmwareProfileInstallError(f"候选文件名非法或重复：{name}")
        content = item.get("content")
        if not isinstance(content, str):
            raise FirmwareProfileInstallError(f"候选文件 {name} 缺少文本内容")
        payload = content.encode("utf-8")
        if item.get("size_bytes") != len(payload) or str(item.get("sha256", "")).upper() != _sha256(payload):
            raise FirmwareProfileInstallError(f"候选文件 {name} 摘要或长度不一致")
        payloads[name] = payload
    if set(payloads) != expected:
        raise FirmwareProfileInstallError("候选四件套文件名不完整")
    try:
        manifest_file = json.loads(payloads[target.manifest_name].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FirmwareProfileInstallError("Manifest 文件无法解析") from exc
    if manifest_file != manifest:
        raise FirmwareProfileInstallError("Manifest 文件内容与候选对象不一致")
    manifest_files = manifest.get("files")
    if not isinstance(manifest_files, list) or len(manifest_files) != 3:
        raise FirmwareProfileInstallError("Manifest.files 必须记录 C/H/INC")
    manifest_file_names: set[str] = set()
    for raw in manifest_files:
        item = _mapping(raw, "manifest.files[]")
        name = item.get("relative_path")
        if name not in {target.source_name, target.header_name, target.data_name}:
            raise FirmwareProfileInstallError("Manifest.files 出现未知文件")
        if name in manifest_file_names:
            raise FirmwareProfileInstallError(f"Manifest.files 出现重复文件：{name}")
        manifest_file_names.add(name)
        if item.get("size_bytes") != len(payloads[name]) or str(item.get("sha256", "")).upper() != _sha256(payloads[name]):
            raise FirmwareProfileInstallError(f"Manifest.files 中 {name} 摘要不一致")
    if manifest_file_names != {target.source_name, target.header_name, target.data_name}:
        raise FirmwareProfileInstallError("Manifest.files 未精确覆盖 C/H/INC")
    source_text = payloads[target.source_name].decode("utf-8")
    if source_text.count(f"{target.provider_symbol}(void)") != 1 or source_text.count(f"{target.provider_symbol}StageConfig(uint8_t stage_id)") != 1:
        raise FirmwareProfileInstallError("生成 C 中强 Provider 定义缺失或重复")
    return target, candidate, payloads


def _decode_project(raw: bytes, path: Path) -> tuple[str, bool, str]:
    bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FirmwareProfileInstallError(f"目标工程不是 UTF-8 明文 XML：{path}") from exc
    if not text.lstrip().startswith("<"):
        raise FirmwareProfileInstallError(f"目标工程不是明文 XML：{path}")
    try:
        ET.fromstring(text)
    except ET.ParseError as exc:
        raise FirmwareProfileInstallError(f"目标工程 XML 无法解析：{exc}") from exc
    return text, bom, "\r\n" if "\r\n" in text else "\n"


def _norm_path(value: str) -> str:
    return value.strip().replace("/", "\\").lower()


def _project_rows(text: str, target: _InstallTarget) -> tuple[dict[str, Any], ...]:
    root = ET.fromstring(text)
    rows: list[dict[str, Any]] = []
    expected_path = _norm_path(target.project_source_path)
    for index, node in enumerate(root.findall(".//Target")):
        name = (node.findtext("TargetName") or f"target-{index}").strip()
        files = node.findall(".//File")
        anchors = [x for x in files if (x.findtext("FileName") or "").strip() == target.shadow_anchor_name]
        generated = [x for x in files if (x.findtext("FileName") or "").strip() == target.source_name or _norm_path(x.findtext("FilePath") or "") == expected_path]
        if anchors or generated:
            if len(anchors) != 1:
                raise FirmwareProfileInstallError(f"Keil Target {name} 的 Shadow Hook 锚点必须且只能出现一次")
            if len(generated) > 1:
                raise FirmwareProfileInstallError(f"Keil Target {name} 的生成 Provider 源条目重复")
            if generated and ((generated[0].findtext("FileName") or "").strip() != target.source_name or _norm_path(generated[0].findtext("FilePath") or "") != expected_path):
                raise FirmwareProfileInstallError(f"Keil Target {name} 的生成 Provider 名称或路径冲突")
            rows.append({"target_name": name, "installed": bool(generated)})
    if not rows:
        raise FirmwareProfileInstallError("Keil 工程没有目标 Shadow Hook")
    return tuple(rows)


def _render_project(text: str, target: _InstallTarget, newline: str) -> str:
    target_re = re.compile(r"<Target>(?P<body>.*?)</Target>", re.DOTALL)
    anchor_re = re.compile(
        rf"(?P<indent>^[ \t]*)<File>\s*<FileName>\s*{re.escape(target.shadow_anchor_name)}\s*</FileName>.*?</File>",
        re.DOTALL | re.MULTILINE,
    )
    def replace(match: re.Match[str]) -> str:
        body = match.group("body")
        if target.shadow_anchor_name not in body or target.source_name in body or target.project_source_path in body:
            return match.group(0)
        anchors = list(anchor_re.finditer(body))
        if len(anchors) != 1:
            raise FirmwareProfileInstallError("Target 文本锚点与 XML 预检不一致")
        anchor = anchors[0]
        indent = anchor.group("indent")
        child = indent + "  "
        block = newline.join((
            f"{indent}<File>",
            f"{child}<FileName>{target.source_name}</FileName>",
            f"{child}<FileType>1</FileType>",
            f"{child}<FilePath>{target.project_source_path}</FilePath>",
            f"{indent}</File>",
        ))
        return "<Target>" + body[:anchor.end()] + newline + block + body[anchor.end():] + "</Target>"
    updated = target_re.sub(replace, text)
    rows = _project_rows(updated, target)
    if any(not row["installed"] for row in rows):
        raise FirmwareProfileInstallError("生成 Provider 未进入全部相关 Target")
    return updated


def _encode_project(text: str, bom: bool) -> bytes:
    raw = text.encode("utf-8")
    return b"\xef\xbb\xbf" + raw if bom else raw


def _git_root(path: Path) -> Path:
    """只允许固定目标落在现有Git工作树，保证候选可审阅和可回滚。"""

    current = path.resolve()
    if current.is_file():
        current = current.parent
    for candidate in (current, *current.parents):
        if (candidate / ".git").exists():
            return candidate
    raise FirmwareProfileInstallError(f"目标不在Git工作树内：{path}")


def _build_plan(request: Mapping[str, Any]) -> tuple[dict[str, Any], dict[Path, bytes]]:
    target, candidate, payloads = _validate_candidate(request["candidate_package"])
    if not target.project_file.is_file():
        raise FirmwareProfileInstallError(f"目标 Keil 工程不存在：{target.project_file}")
    project_git_root = _git_root(target.project_file)
    if _git_root(target.install_dir.parent) != project_git_root:
        raise FirmwareProfileInstallError("Provider目录与Keil工程不属于同一Git工作树")
    project_raw = target.project_file.read_bytes()
    text, bom, newline = _decode_project(project_raw, target.project_file)
    target_rows = _project_rows(text, target)
    rendered_raw = _encode_project(_render_project(text, target, newline), bom)
    desired = {target.install_dir / name: payloads[name] for name in _names(target)}
    desired[target.project_file] = rendered_raw
    writes: list[dict[str, Any]] = []
    for path, content in desired.items():
        before = path.read_bytes() if path.is_file() else None
        action = "UNCHANGED" if before == content else ("REPLACE" if before is not None else "CREATE")
        writes.append({
            "kind": "KEIL_PROJECT" if path == target.project_file else "PROVIDER_FILE",
            "path": str(path).replace("\\", "/"),
            "action": action,
            "before_sha256": None if before is None else _sha256(before),
            "after_sha256": _sha256(content),
            "size_bytes": len(content),
        })
    content = {
        "schema_version": 1,
        "target": target.key,
        "provider_symbol": target.provider_symbol,
        "profile_sha256": candidate["profile"]["content_sha256"].upper(),
        "profile_crc32": candidate["profile"]["content_crc32"],
        "profile_version": candidate["profile"]["profile_version"],
        "project_path": str(target.project_file).replace("\\", "/"),
        "project_sha256": _sha256(project_raw),
        "project_after_sha256": _sha256(rendered_raw),
        "target_entries": list(target_rows),
        "planned_writes": writes,
        "install_scope": FIRMWARE_PROFILE_INSTALL_SCOPE,
        "git_root": str(project_git_root).replace("\\", "/"),
    }
    plan = {**content, "install_plan_sha256": _sha256(_canonical_bytes(content))}
    return plan, desired


def preflight_firmware_profile_install(source: Any) -> dict[str, Any]:
    request = _exact(_request(source), "request", {"schema_version", "candidate_package"})
    if request["schema_version"] != 1:
        raise FirmwareProfileInstallError("request.schema_version 只支持 1")
    plan, _ = _build_plan(request)
    changed = [x for x in plan["planned_writes"] if x["action"] != "UNCHANGED"]
    return {
        "success": True,
        "schema_version": 1,
        "operation": "PREFLIGHT_DIAGNOSTIC_TOF_PROFILE_GIT_COPY_INSTALL",
        "status": "PREFLIGHT_READY" if changed else "ALREADY_INSTALLED",
        "target": plan["target"],
        "install_plan_sha256": plan["install_plan_sha256"],
        "project_sha256": plan["project_sha256"],
        "project_after_sha256": plan["project_after_sha256"],
        "planned_writes": plan["planned_writes"],
        "plan": plan,
        "read_only": True,
        "diagnostic_only": True,
        "git_copy_only": True,
        "project_file_modified": False,
        "firmware_files_written": False,
        "backup_created": False,
        "build_started": False,
        "device_connected": False,
        "flash_written": False,
        "release_eligible": False,
        "qualification": {"T1": "NOT_RUN", "V1": "NOT_RUN", "F1": "NOT_RUN"},
    }


def _authorization(value: Any) -> dict[str, Any]:
    auth = dict(_exact(value, "request.authorization", {"allow_project_write", "confirmation", "operator", "authorized_at_utc"}))
    if auth["allow_project_write"] is not True or auth["confirmation"] != FIRMWARE_PROFILE_INSTALL_CONFIRMATION:
        raise FirmwareProfileInstallError("工程写入授权或固定确认文本不成立")
    if not isinstance(auth["operator"], str) or not auth["operator"].strip() or len(auth["operator"].strip()) > 128:
        raise FirmwareProfileInstallError("authorization.operator 必须是 1 至 128 字符")
    stamp = auth["authorized_at_utc"]
    if not isinstance(stamp, str) or not _UTC_SECONDS_RE.fullmatch(stamp):
        raise FirmwareProfileInstallError("authorization.authorized_at_utc 必须是 UTC 秒级时间")
    try:
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError as exc:
        raise FirmwareProfileInstallError("authorization.authorized_at_utc 无效") from exc
    if parsed.tzinfo != timezone.utc:
        raise FirmwareProfileInstallError("authorization.authorized_at_utc 必须使用 UTC")
    auth["operator"] = auth["operator"].strip()
    return auth


def _replace(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    temp = Path(temp_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def _atomic_replace_bytes(path: Path, content: bytes) -> None:
    """独立包装供聚焦门注入写中故障；回滚不经过此入口。"""
    _replace(path, content)


def _backup_dir(target: _InstallTarget, plan_sha: str) -> Path:
    root = target.install_dir / ".provider_install_backups"
    stem = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + plan_sha[:12]
    result = root / stem
    index = 1
    while result.exists():
        result = root / f"{stem}_{index}"
        index += 1
    return result


def install_firmware_profile_package(source: Any) -> dict[str, Any]:
    request = _exact(_request(source), "request", {"schema_version", "candidate_package", "expected_install_plan_sha256", "authorization"})
    if request["schema_version"] != 1:
        raise FirmwareProfileInstallError("request.schema_version 只支持 1")
    expected = request["expected_install_plan_sha256"]
    if not isinstance(expected, str) or not _SHA256_RE.fullmatch(expected):
        raise FirmwareProfileInstallError("expected_install_plan_sha256 必须是 SHA-256")
    auth = _authorization(request["authorization"])
    with _INSTALL_LOCK:
        plan, desired = _build_plan({"schema_version": 1, "candidate_package": request["candidate_package"]})
        if plan["install_plan_sha256"] != expected.upper():
            raise FirmwareProfileInstallError("安装计划已变化，拒绝 TOCTOU 写入；请重新预检")
        target = _TARGETS[plan["target"]]
        changed = [Path(x["path"]) for x in plan["planned_writes"] if x["action"] != "UNCHANGED"]
        if not changed:
            return {
                "success": True, "schema_version": 1,
                "operation": "INSTALL_DIAGNOSTIC_TOF_PROFILE_TO_GIT_COPY",
                "status": "ALREADY_INSTALLED_NOT_BUILT", "target": target.key,
                "install_plan_sha256": plan["install_plan_sha256"],
                "project_sha256": plan["project_sha256"], "planned_writes": plan["planned_writes"],
                "operator": auth["operator"], "backup_created": False,
                "rollback_performed": False, "project_file_modified": False,
                "diagnostic_only": True, "git_copy_only": True,
                "firmware_files_written": False, "build_started": False,
                "device_connected": False, "flash_written": False, "release_eligible": False,
                "qualification": {"T1": "NOT_RUN", "V1": "NOT_RUN", "F1": "NOT_RUN"},
            }
        snapshots = {path: (path.read_bytes() if path.is_file() else None) for path in changed}
        backup = _backup_dir(target, plan["install_plan_sha256"])
        backup.mkdir(parents=True, exist_ok=False)
        backup_rows = []
        for index, (path, previous) in enumerate(snapshots.items()):
            name = f"{index:02d}_{path.name}"
            if previous is not None:
                (backup / name).write_bytes(previous)
            backup_rows.append({"path": str(path).replace("\\", "/"), "existed": previous is not None, "sha256": None if previous is None else _sha256(previous), "backup_file": name if previous is not None else None})
        (backup / "rollback_manifest.json").write_text(json.dumps({"schema_version": 1, "install_plan_sha256": plan["install_plan_sha256"], "operator": auth["operator"], "authorized_at_utc": auth["authorized_at_utc"], "files": backup_rows}, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        try:
            for path in changed:
                _atomic_replace_bytes(path, desired[path])
            for path, content in desired.items():
                if not path.is_file() or path.read_bytes() != content:
                    raise FirmwareProfileInstallError(f"写后摘要复验失败：{path}")
            text, _, _ = _decode_project(target.project_file.read_bytes(), target.project_file)
            if any(not row["installed"] for row in _project_rows(text, target)):
                raise FirmwareProfileInstallError("写后 Keil Target 源条目复验失败")
        except Exception as exc:
            errors = []
            for path, previous in snapshots.items():
                try:
                    if previous is None:
                        if path.exists():
                            path.unlink()
                    else:
                        _replace(path, previous)
                except Exception as restore_exc:
                    errors.append(f"{path}: {restore_exc}")
            if errors:
                raise FirmwareProfileInstallError(f"安装失败且回滚不完整：{exc}；{'；'.join(errors)}") from exc
            raise FirmwareProfileInstallError(f"安装失败，已完整回滚：{exc}") from exc
        return {
            "success": True, "schema_version": 1,
            "operation": "INSTALL_DIAGNOSTIC_TOF_PROFILE_TO_GIT_COPY",
            "status": "INSTALLED_NOT_BUILT", "target": target.key,
            "install_plan_sha256": plan["install_plan_sha256"],
            "project_sha256": _sha256(target.project_file.read_bytes()),
            "planned_writes": plan["planned_writes"], "operator": auth["operator"],
            "backup_created": True, "backup_dir": str(backup).replace("\\", "/"),
            "rollback_performed": False,
            "diagnostic_only": True, "git_copy_only": True,
            "project_file_modified": target.project_file in changed,
            "firmware_files_written": any(path != target.project_file for path in changed),
            "build_started": False, "device_connected": False, "flash_written": False,
            "release_eligible": False,
            "qualification": {"T1": "NOT_RUN", "V1": "NOT_RUN", "F1": "NOT_RUN"},
        }


__all__ = [
    "FIRMWARE_PROFILE_INSTALL_CONFIRMATION",
    "FIRMWARE_PROFILE_INSTALL_REQUEST_SCHEMA_VERSION",
    "FirmwareProfileInstallError",
    "install_firmware_profile_package",
    "preflight_firmware_profile_install",
]
