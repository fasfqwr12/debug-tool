"""统一公共 C 的已审核 StagePolicy Profile 参数源。

本服务不修改 ``tof_ranging_policy.c`` 的算法。公共 C 始终从 RangingProfile
读取三个 STG2 参数块；本文件只负责显示当前值、审核候选、用 271/272 原始
三段波形复回归，并在全部通过后原子更新唯一 Profile 参数源。
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .frame_contract import StageId
from .profile_contract import ProductMode, ProfileContent
from .profile_snapshot_io import import_profile_snapshot_content


PUBLIC_STAGE_POLICY_SOURCE_SCHEMA_VERSION = 1
PUBLIC_STAGE_POLICY_UPDATE_CONFIRMATION = (
    "我已核对三条跳段门限，并批准更新统一公共C的Profile参数源"
)
PUBLIC_STAGE_POLICY_ROOT = Path(
    r"E:\tof\ruanjianshenzhenxuexi\tof-ranging-core\profiles"
)
PUBLIC_STAGE_POLICY_DERIVED_ROOT = PUBLIC_STAGE_POLICY_ROOT / "derived"
I2_PROVIDER_MANIFEST_PATH = Path(
    r"E:\tof\weiyingi2\MCU_研发_YUAN_F_9501-000-02171_MCU"
    r"\components\Measuring\tof_ranging_profile_generated_i2"
    r"\tof_ranging_profile_generated_i2.manifest.json"
)
_SECTION = "STAGE_POLICY"
_BOUNDARIES = (
    ("S0_TO_S1", StageId.S0, "s0_to_s1_height_gate_adc",
     "s0_to_s1_freq_gate_raw"),
    ("S0_TO_S2", StageId.S0, "s0_to_s2_height_gate_adc",
     "s0_to_s2_freq_gate_raw"),
    ("S1_TO_S2", StageId.S1, "s1_to_s2_height_gate_adc",
     "s1_to_s2_freq_gate_raw"),
)


class PublicStagePolicySourceError(ValueError):
    """候选身份、回归门或唯一参数源不满足时失败关闭。"""


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _target(value: object) -> tuple[str, ProductMode]:
    key = str(value or "").strip().lower()
    if key == "i2":
        return key, ProductMode.FREQUENCY_TUNED
    if key == "j58":
        return key, ProductMode.VOLTAGE_TUNED
    raise PublicStagePolicySourceError("target 只能是 i2 或 j58")


def _source_path(target: str) -> Path:
    return PUBLIC_STAGE_POLICY_ROOT / target / "approved_stage_policy_profile.json"


def _authority_source_path() -> Path:
    """当前审核证据来自i2调频数据；全平台只保留这一份权威Profile源。"""

    return _source_path("i2")


def _policy_payload(profile: ProfileContent, stage: StageId) -> Mapping[str, Any]:
    blocks = [
        block for block in profile.stage_configs[int(stage)].parameter_blocks
        if block.section_id == _SECTION
    ]
    if len(blocks) != 1:
        raise PublicStagePolicySourceError(
            f"{stage.name}必须且只能有一份STAGE_POLICY参数块")
    payload = blocks[0].payload
    if int(payload.get("policy_id", 0)) != 2:
        raise PublicStagePolicySourceError(f"{stage.name}不是STG2独立门策略")
    return payload


def _gates(profile: ProfileContent) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for boundary, stage, height_name, freq_name in _BOUNDARIES:
        payload = _policy_payload(profile, stage)
        height = int(payload.get(height_name, 0))
        frequency = int(payload.get(freq_name, 0))
        enabled = bool(payload.get("frequency_gate_enabled"))
        if height <= 0:
            raise PublicStagePolicySourceError(f"{boundary}高度门限必须大于零")
        if profile.product_mode is ProductMode.FREQUENCY_TUNED:
            if not enabled or frequency <= 0:
                raise PublicStagePolicySourceError(
                    f"{boundary}调频候选必须启用非零频率门限")
        elif enabled or frequency != 0:
            raise PublicStagePolicySourceError(
                f"{boundary}调压候选必须关闭频率门限")
        rows.append({
            "boundary": boundary, "stage_id": stage.name,
            "height_gate_adc": height, "freq_gate_raw": frequency,
            "frequency_gate_enabled": enabled,
        })
    return rows


def _normalized_non_gate_manifest(profile: ProfileContent) -> dict[str, Any]:
    """删除身份和六个允许门限后比较；其余公共算法配置必须逐字段不变。"""

    manifest = _plain(profile.as_manifest())
    for name in ("content_sha256", "content_crc32", "content_size_bytes"):
        manifest.pop(name, None)
    manifest["profile_version"] = "<VERSION>"
    for stage in manifest.get("stage_configs") or []:
        config = stage.get("stage_config") or {}
        config["profile_version"] = "<VERSION>"
        config["stage_config_hash"] = "<HASH>"
        for block in stage.get("parameter_blocks") or []:
            if block.get("section_id") != _SECTION:
                continue
            block.pop("content_sha256", None)
            block.pop("content_crc32", None)
            block.pop("content_size_bytes", None)
            payload = block.get("payload") or {}
            for _, _, height_name, freq_name in _BOUNDARIES:
                if height_name in payload:
                    payload[height_name] = "<GATE>"
                if freq_name in payload:
                    payload[freq_name] = "<GATE>"
    return manifest


def _render_c_gate_source(target: str, profile: ProfileContent) -> str:
    """生成公共核心仓可审核的六门限C源镜像；算法函数不写死这些值。"""

    prefix = target.upper()
    lines = [
        "/* 由公共Profile审核服务生成；禁止手改，算法从RangingProfile读取。 */",
        f"/* profile_sha256={profile.content_sha256}; version={profile.profile_version} */",
    ]
    for row in _gates(profile):
        boundary = str(row["boundary"])
        lines.append(
            f"#define TOF_APPROVED_{prefix}_{boundary}_HEIGHT_GATE_ADC "
            f"{int(row['height_gate_adc'])}U"
        )
        lines.append(
            f"#define TOF_APPROVED_{prefix}_{boundary}_FREQ_GATE_RAW "
            f"{int(row['freq_gate_raw'])}U"
        )
    return "\n".join(lines) + "\n"


def _derived_gates(target: str, profile: ProfileContent) -> list[dict[str, Any]]:
    """从同一审核Profile派生产品视图；J58只关闭频率轴，不改高度门。"""

    rows = _gates(profile)
    if target == "i2":
        return rows
    return [
        {**row, "freq_gate_raw": 0, "frequency_gate_enabled": False}
        for row in rows
    ]


def _render_derived_gate_source(
    target: str, profile: ProfileContent, gates: list[dict[str, Any]]
) -> str:
    """生成只含六个门限的适配镜像；它不是完整固件Profile。"""

    prefix = target.upper()
    lines = [
        "/* 由统一公共StagePolicy参数源派生；禁止手改。 */",
        f"/* authority_profile_sha256={profile.content_sha256}; version={profile.profile_version} */",
        "/* 本文件仅为门限适配视图，不是完整RangingProfile或烧录包。 */",
    ]
    for row in gates:
        boundary = str(row["boundary"])
        lines.extend([
            f"#define TOF_DERIVED_{prefix}_{boundary}_HEIGHT_GATE_ADC "
            f"{int(row['height_gate_adc'])}U",
            f"#define TOF_DERIVED_{prefix}_{boundary}_FREQ_GATE_RAW "
            f"{int(row['freq_gate_raw'])}U",
        ])
    lines.append(
        f"#define TOF_DERIVED_{prefix}_FREQUENCY_GATE_ENABLED "
        f"{1 if target == 'i2' else 0}U"
    )
    return "\n".join(lines) + "\n"


def _i2_provider_state(profile: ProfileContent, gates: list[dict[str, Any]]) -> dict[str, Any]:
    """只读核对现有i2 Provider；Provider始终不是公共参数权威源。"""

    if not I2_PROVIDER_MANIFEST_PATH.is_file():
        return {"status": "PROVIDER_MISSING", "path": str(I2_PROVIDER_MANIFEST_PATH)}
    try:
        manifest = json.loads(I2_PROVIDER_MANIFEST_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return {"status": "PROVIDER_UNREADABLE", "path": str(I2_PROVIDER_MANIFEST_PATH),
                "reason": str(exc)}
    identity = manifest.get("profile") or {}
    same = (
        str(identity.get("content_sha256") or "").upper() == profile.content_sha256
        and int(identity.get("content_crc32") or 0) == profile.content_crc32
        and int(identity.get("profile_version") or 0) == profile.profile_version
    )
    return {
        "status": "SAME_AUTHORITY_PROFILE" if same else "PROFILE_IDENTITY_MISMATCH",
        "path": str(I2_PROVIDER_MANIFEST_PATH), "identity": identity,
        "gate_count": len(gates), "read_only": True,
    }


def write_stage_policy_derivatives(profile: ProfileContent) -> dict[str, Any]:
    """原子生成两端门限视图；J58缺基础Profile时显式保持待绑定。"""

    outputs: dict[str, Any] = {}
    for target in ("i2", "j58"):
        gates = _derived_gates(target, profile)
        root = PUBLIC_STAGE_POLICY_DERIVED_ROOT / target
        document = {
            "schema_version": 1,
            "kind": "UNIFIED_TOF_STAGE_POLICY_DERIVATIVE",
            "target": target,
            "authority_profile": {
                "content_sha256": profile.content_sha256,
                "content_crc32": profile.content_crc32,
                "profile_version": profile.profile_version,
            },
            "gates": gates,
            "frequency_axis": "CONTROL_CODE" if target == "i2" else "DISABLED",
            "status": ("I2_PROVIDER_IDENTITY_CHECKED" if target == "i2"
                       else "J58_HEIGHT_GATES_READY_BASE_PROFILE_REQUIRED"),
            "complete_provider_ready": target == "i2",
            "release_eligible": False, "flash_written": False,
        }
        if target == "i2":
            document["provider"] = _i2_provider_state(profile, gates)
            document["complete_provider_ready"] = (
                document["provider"]["status"] == "SAME_AUTHORITY_PROFILE"
            )
        else:
            document["provider"] = {
                "status": "BASE_PROFILE_REQUIRED",
                "reason": "缺少已审核J58调压StageConfig、距离模型和饱和模型；禁止从i2复制。",
            }
        json_path = root / "approved_stage_policy_derivative.json"
        inc_path = root / "approved_stage_policy_derivative.inc"
        root.mkdir(parents=True, exist_ok=True)
        inc_path.write_text(
            _render_derived_gate_source(target, profile, gates),
            encoding="utf-8", newline="\n",
        )
        _atomic_write(json_path, document)
        outputs[target] = {**document, "json_path": str(json_path),
                           "inc_path": str(inc_path)}
    return outputs


def _read_stage_policy_derivatives() -> dict[str, Any]:
    """页面刷新只读派生状态，禁止用一次查询制造新的文件写入。"""

    outputs: dict[str, Any] = {}
    for target in ("i2", "j58"):
        root = PUBLIC_STAGE_POLICY_DERIVED_ROOT / target
        json_path = root / "approved_stage_policy_derivative.json"
        document = _read_document(json_path)
        outputs[target] = ({
            "status": "DERIVATIVE_NOT_GENERATED", "target": target,
            "json_path": str(json_path), "gates": [],
            "complete_provider_ready": False, "release_eligible": False,
        } if document is None else {
            **document, "json_path": str(json_path),
            "inc_path": str(root / "approved_stage_policy_derivative.inc"),
        })
    return outputs


def _read_document(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PublicStagePolicySourceError(f"公共参数源无法读取: {exc}") from exc
    if not isinstance(value, dict):
        raise PublicStagePolicySourceError("公共参数源根节点必须是对象")
    if value.get("schema_version") != PUBLIC_STAGE_POLICY_SOURCE_SCHEMA_VERSION:
        raise PublicStagePolicySourceError("公共参数源schema不匹配")
    return value


def read_public_stage_policy_source(target: str = "i2") -> dict[str, Any]:
    """只读返回公共Profile当前门限；Provider文件不作为权威源。"""

    key, _ = _target(target)
    path = _authority_source_path()
    document = _read_document(path)
    if document is None:
        return {
            "success": True, "status": "NOT_ESTABLISHED",
            "target": key, "authority_target": "i2",
            "source_path": str(path), "gates": [],
            "profile": None, "read_only": True,
            "release_eligible": False, "flash_written": False,
        }
    snapshot = document.get("profile_snapshot_json")
    identity = document.get("profile") or {}
    profile = import_profile_snapshot_content(
        snapshot, expected_sha256=str(identity.get("content_sha256") or ""),
        expected_crc32=int(identity.get("content_crc32") or 0),
        expected_profile_version=int(identity.get("profile_version") or 0),
    )
    gates = _gates(profile)
    if gates != document.get("gates"):
        raise PublicStagePolicySourceError("公共参数源门限摘要与Profile不一致")
    return {
        "success": True, "status": "ESTABLISHED",
        "target": key, "authority_target": "i2",
        "source_path": str(path), "gates": (
            gates if key == "i2" else _derived_gates("j58", profile)
        ),
        "profile": _plain(profile.as_manifest()),
        "review": document.get("review"),
        "regression": document.get("regression"),
        "read_only": True, "release_eligible": False,
        "flash_written": False,
        "derivatives": _read_stage_policy_derivatives(),
    }


def _atomic_write(path: Path, document: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        document, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ) + "\n"
    handle, temporary = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _write_public_sources(
    path: Path, document: Mapping[str, Any], profile: ProfileContent
) -> Path:
    """先写可再生C镜像，最后提交JSON权威源；失败不提交新权威身份。"""

    c_path = path.with_name("approved_stage_policy_gates.inc")
    c_path.parent.mkdir(parents=True, exist_ok=True)
    c_path.write_text(_render_c_gate_source(str(document["target"]), profile),
                      encoding="utf-8", newline="\n")
    _atomic_write(path, document)
    return c_path


def _parse_request(source: str | Mapping[str, Any]) -> Mapping[str, Any]:
    if isinstance(source, str):
        try:
            value = json.loads(source)
        except json.JSONDecodeError as exc:
            raise PublicStagePolicySourceError(f"请求JSON无效: {exc}") from exc
    else:
        value = source
    if not isinstance(value, Mapping):
        raise PublicStagePolicySourceError("请求必须是对象")
    required = {
        "schema_version", "target", "candidate_profile_snapshot_json",
        "expected_profile_sha256", "expected_profile_crc32",
        "expected_profile_version", "training_session_id",
        "validation_session_id", "stage_request", "review",
    }
    if set(value) != required:
        raise PublicStagePolicySourceError(
            "审核更新请求字段不精确: " +
            ",".join(sorted(required.symmetric_difference(value))))
    if value["schema_version"] != PUBLIC_STAGE_POLICY_SOURCE_SCHEMA_VERSION:
        raise PublicStagePolicySourceError("审核更新请求schema不匹配")
    if int(value["training_session_id"]) != 271 or int(
        value["validation_session_id"]
    ) != 272:
        raise PublicStagePolicySourceError(
            "当前节点固定使用训练会话271和独立验证会话272")
    review = value["review"]
    if not isinstance(review, Mapping):
        raise PublicStagePolicySourceError("review必须是对象")
    reviewer = str(review.get("reviewer") or "").strip()
    if not reviewer or len(reviewer) > 128:
        raise PublicStagePolicySourceError("审核人必须为1至128字符")
    if review.get("confirmation") != PUBLIC_STAGE_POLICY_UPDATE_CONFIRMATION:
        raise PublicStagePolicySourceError("人工确认文本不匹配")
    return value


def commit_public_stage_policy_source(
    request_source: str | Mapping[str, Any],
) -> dict[str, Any]:
    """审核候选并用271/272复回归；全部通过后才原子替换唯一参数源。"""

    request = _parse_request(request_source)
    key, mode = _target(request["target"])
    candidate = import_profile_snapshot_content(
        request["candidate_profile_snapshot_json"],
        expected_sha256=str(request["expected_profile_sha256"]),
        expected_crc32=int(request["expected_profile_crc32"]),
        expected_profile_version=int(request["expected_profile_version"]),
    )
    if candidate.product_mode is not mode:
        raise PublicStagePolicySourceError("候选产品模式与目标不一致")
    gates = _gates(candidate)
    stage_request = dict(request["stage_request"])
    stage_request["history_session_id"] = int(request["training_session_id"])
    stage_request["validation_session_id"] = int(request["validation_session_id"])

    from .stage_calibration_service import regress_frozen_stage_policy_profile

    result = regress_frozen_stage_policy_profile(stage_request, candidate)
    common = result.get("common_c") or {}
    training = common.get("training_mismatch") or {}
    validation = common.get("validation") or {}
    validation_mismatch = validation.get("mismatch") or {}
    if int(training.get("decision_mismatch_count", -1)) != 0:
        raise PublicStagePolicySourceError("271训练集冻结候选动作回归未通过")
    if (
        validation.get("candidate_gate") != "VALIDATION_PASSED_H1"
        or int(validation_mismatch.get("decision_mismatch_count", -1)) != 0
    ):
        raise PublicStagePolicySourceError("272独立验证集冻结候选动作回归未通过")
    if (common.get("candidate_profile") or {}).get("content_sha256") != (
        candidate.content_sha256
    ):
        raise PublicStagePolicySourceError("回归使用的候选Profile身份发生变化")

    current = read_public_stage_policy_source(key)
    if current["status"] == "ESTABLISHED":
        current_profile = import_profile_snapshot_content(
            _read_document(_source_path(key))["profile_snapshot_json"],
            expected_sha256=str(current["profile"]["content_sha256"]),
            expected_crc32=int(current["profile"]["content_crc32"]),
            expected_profile_version=int(current["profile"]["profile_version"]),
        )
        if _normalized_non_gate_manifest(current_profile) != (
            _normalized_non_gate_manifest(candidate)
        ):
            raise PublicStagePolicySourceError(
                "候选除六个STG2门限外还修改了公共算法配置，拒绝更新")
    reviewed_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat(
    ).replace("+00:00", "Z")
    document = {
        "schema_version": PUBLIC_STAGE_POLICY_SOURCE_SCHEMA_VERSION,
        "kind": "UNIFIED_TOF_APPROVED_STAGE_POLICY_PROFILE_SOURCE",
        "target": key,
        "profile_snapshot_json": request["candidate_profile_snapshot_json"],
        "profile": {
            "content_sha256": candidate.content_sha256,
            "content_crc32": candidate.content_crc32,
            "profile_version": candidate.profile_version,
            "product_mode": int(candidate.product_mode),
        },
        "gates": gates,
        "previous": {
            "status": current["status"],
            "profile": current.get("profile"),
            "gates": current.get("gates") or [],
        },
        "review": {
            "reviewer": str(request["review"]["reviewer"]).strip(),
            "confirmation": PUBLIC_STAGE_POLICY_UPDATE_CONFIRMATION,
            "reviewed_at_utc": reviewed_at,
        },
        "regression": {
            "training_session_id": 271,
            "validation_session_id": 272,
            "training_group_count": training.get("group_count"),
            "training_decision_mismatch_count": 0,
            "validation_group_count": validation_mismatch.get("group_count"),
            "validation_decision_mismatch_count": 0,
            "public_c_status": common.get("status"),
            "runtime_identity": common.get("runtime_identity"),
        },
        "safety": {
            "diagnostic_only": True, "release_eligible": False,
            "device_connected": False, "flash_written": False,
            "firmware_built": False,
        },
    }
    path = _source_path(key)
    c_path = _write_public_sources(path, document, candidate)
    derivatives = write_stage_policy_derivatives(candidate)
    return {
        "success": True, "status": "PUBLIC_PROFILE_SOURCE_UPDATED",
        "target": key, "source_path": str(path),
        "c_parameter_source_path": str(c_path),
        "previous_gates": current.get("gates") or [],
        "current_gates": gates, "profile": document["profile"],
        "regression": document["regression"],
        "release_eligible": False, "firmware_built": False,
        "device_connected": False, "flash_written": False,
        "derivatives": derivatives,
    }


__all__ = [
    "PUBLIC_STAGE_POLICY_SOURCE_SCHEMA_VERSION",
    "PUBLIC_STAGE_POLICY_UPDATE_CONFIRMATION",
    "PublicStagePolicySourceError",
    "commit_public_stage_policy_source",
    "read_public_stage_policy_source",
    "write_stage_policy_derivatives",
]
