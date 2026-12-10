"""真实 TRAIN/T1 与独立 VALIDATE/V1 证据文件的离线导入入口。

浏览器把两份外部 JSON 文件按原始字节提交到本服务。本服务只复验文件
SHA-256、Profile、角色、真实来源、三段原子性和四维集合隔离，然后组装既有
qualification 请求；不读取任意本地路径、不扫描或写入数据库，也不创建
持久化 T1/V1 身份。最终资格仍由 qualification_trace_request_service 签发。
"""

from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import json
import math
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from typing import Any, Mapping, Sequence

from .capture_transaction_store import frame_bundle_from_manifest
from .frame_contract import (
    BundleStatus,
    DatasetRole,
    FrameBundleRecord,
    SlotStatus,
    SourceKind,
    StageId,
)
from .profile_snapshot_io import import_profile_snapshot_content


REAL_EVIDENCE_IMPORT_SCHEMA_VERSION = 1
REAL_EVIDENCE_PACKAGE_SCHEMA_VERSION = 1
MAX_EVIDENCE_FILE_SIZE_BYTES = 64 * 1024 * 1024

_IMPORT_REQUEST_FIELDS = frozenset(
    {"schema_version", "train_file", "validate_file"}
)
_FILE_DESCRIPTOR_FIELDS = frozenset(
    {"file_name", "size_bytes", "sha256", "content_base64"}
)
_PACKAGE_FIELDS = frozenset(
    {
        "schema_version",
        "dataset_role",
        "profile_snapshot_json",
        "profile_identity",
        "bundle_manifests",
        "route_context",
        "must_pass_anchors",
    }
)
_PROFILE_IDENTITY_FIELDS = frozenset(
    {"content_sha256", "content_crc32", "profile_version"}
)
_ROUTE_CONTEXT_FIELDS = frozenset(
    {
        "item_id",
        "manifest_id_prefix",
        "manifest_version",
        "recipe_version",
        "created_by",
        "created_at",
    }
)
_ANCHOR_FIELDS = frozenset(
    {
        "anchor_id",
        "dataset_role",
        "truth_mm",
        "reflectance_percent",
        "minimum_group_count",
    }
)
_REAL_SOURCE_KINDS = frozenset(
    {SourceKind.SLIPWAY_LIVE, SourceKind.DEVICE_FIELD, SourceKind.DB_IMPORT}
)
_ISOLATION_DIMENSIONS = (
    "truth_group_id",
    "session_id",
    "device_id",
    "temperature_batch_id",
)
_QUALIFIED_STATUS = "T1_V1_QUALIFIED"
_QUALIFICATION_FALSE_FIELDS = (
    "command_sent",
    "device_connected",
    "slipway_moved",
    "capture_started",
    "production_database_written",
    "flash_written",
    "release_eligible",
)


class RealEvidenceImportError(ValueError):
    """外部文件字节、JSON 包或导入请求不符合冻结契约。"""


def _exact(
    name: str, value: object, expected: frozenset[str]
) -> Mapping[str, Any]:
    """拒绝缺字段和未知字段，防止调用端猜测默认语义。"""

    if not isinstance(value, Mapping):
        raise RealEvidenceImportError(f"{name} 必须是对象")
    data = {str(key): item for key, item in value.items()}
    missing = tuple(sorted(expected - set(data)))
    extras = tuple(sorted(set(data) - expected))
    if missing or extras:
        raise RealEvidenceImportError(
            f"{name} 字段不符合契约: missing={missing}, extras={extras}"
        )
    return data


def _text(name: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RealEvidenceImportError(f"{name} 必须是非空文本")
    return value.strip()


def _integer(
    name: str, value: object, *, minimum: int, maximum: int
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RealEvidenceImportError(f"{name} 必须是整数")
    if value < minimum or value > maximum:
        raise RealEvidenceImportError(
            f"{name} 必须位于 [{minimum},{maximum}]"
        )
    return value


def _sha256_text(name: str, value: object) -> str:
    result = _text(name, value).upper()
    if len(result) != 64 or any(
        character not in "0123456789ABCDEF" for character in result
    ):
        raise RealEvidenceImportError(f"{name} 必须是 64 位 SHA-256")
    if set(result) == {"0"}:
        raise RealEvidenceImportError(f"{name} 不得为全零身份")
    return result


def _sequence(
    name: str, value: object, *, minimum: int = 0
) -> tuple[Any, ...]:
    if not isinstance(value, (list, tuple)):
        raise RealEvidenceImportError(f"{name} 必须是数组")
    result = tuple(value)
    if len(result) < minimum:
        raise RealEvidenceImportError(
            f"{name} 至少需要 {minimum} 项，实际为 {len(result)}"
        )
    return result


def _blocker(code: str, detail: str, **identity: Any) -> dict[str, Any]:
    return {"code": code, "detail": detail, **identity}


def _canonical_sha256(value: object) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def _contract_plain(value: object) -> object:
    """把强类型 Bundle 还原为公开 JSON，用于拒绝未知字段和隐式改型。"""

    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return {
            item.name: _contract_plain(getattr(value, item.name))
            for item in fields(value)
        }
    if isinstance(value, Mapping):
        return {str(key): _contract_plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_contract_plain(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise RealEvidenceImportError(
        f"Bundle 含不可序列化类型: {type(value).__name__}"
    )


def _same_json_contract(source: object, rebuilt: object) -> bool:
    """数值允许 JSON 的 int/float 等值，其余类型、字段和数组必须完全一致。"""

    if isinstance(source, bool) or isinstance(rebuilt, bool):
        return type(source) is bool and type(rebuilt) is bool and source == rebuilt
    if isinstance(source, (int, float)) and isinstance(rebuilt, (int, float)):
        return source == rebuilt
    if isinstance(source, Mapping) and isinstance(rebuilt, Mapping):
        return set(source) == set(rebuilt) and all(
            _same_json_contract(source[key], rebuilt[key]) for key in source
        )
    if isinstance(source, list) and isinstance(rebuilt, list):
        return len(source) == len(rebuilt) and all(
            _same_json_contract(left, right)
            for left, right in zip(source, rebuilt, strict=True)
        )
    return type(source) is type(rebuilt) and source == rebuilt


def _offline_safety() -> dict[str, bool]:
    """显式冻结该入口绝不会执行的动作。"""

    return {
        "real_t1_identity_created": False,
        "real_v1_identity_created": False,
        "command_sent": False,
        "device_connected": False,
        "slipway_moved": False,
        "capture_started": False,
        "production_database_read": False,
        "production_database_written": False,
        "flash_written": False,
        "release_eligible": False,
    }


def _json_object_pairs(pairs: Sequence[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise RealEvidenceImportError(f"JSON 出现重复字段: {key}")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise RealEvidenceImportError(f"JSON 不允许非有限数值: {value}")


def _decode_json_file(
    name: str, value: object
) -> tuple[dict[str, Any], dict[str, Any]]:
    """复验浏览器声明的原始文件大小和 SHA，再严格解析 JSON。"""

    descriptor = _exact(name, value, _FILE_DESCRIPTOR_FIELDS)
    file_name = _text(f"{name}.file_name", descriptor["file_name"])
    if (
        "/" in file_name
        or "\\" in file_name
        or not file_name.lower().endswith(".json")
    ):
        raise RealEvidenceImportError(
            f"{name}.file_name 必须是不含路径的 .json 文件名"
        )
    declared_size = _integer(
        f"{name}.size_bytes",
        descriptor["size_bytes"],
        minimum=1,
        maximum=MAX_EVIDENCE_FILE_SIZE_BYTES,
    )
    declared_sha = _sha256_text(f"{name}.sha256", descriptor["sha256"])
    encoded = _text(f"{name}.content_base64", descriptor["content_base64"])
    maximum_encoded = ((MAX_EVIDENCE_FILE_SIZE_BYTES + 2) // 3) * 4
    if len(encoded) > maximum_encoded:
        raise RealEvidenceImportError(f"{name}.content_base64 超过离线导入上限")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise RealEvidenceImportError(
            f"{name}.content_base64 不是规范 Base64"
        ) from exc
    actual_size = len(raw)
    actual_sha = hashlib.sha256(raw).hexdigest().upper()
    if actual_size != declared_size:
        raise RealEvidenceImportError(
            f"{name} 文件大小复验失败: "
            f"declared={declared_size}, actual={actual_size}"
        )
    if actual_sha != declared_sha:
        raise RealEvidenceImportError(
            f"{name} SHA-256 复验失败: "
            f"declared={declared_sha}, actual={actual_sha}"
        )
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise RealEvidenceImportError(f"{name} 必须是 UTF-8 JSON") from exc
    try:
        parsed = json.loads(
            text,
            object_pairs_hook=_json_object_pairs,
            parse_constant=_reject_json_constant,
        )
    except (json.JSONDecodeError, RealEvidenceImportError) as exc:
        raise RealEvidenceImportError(f"{name} JSON 解析失败: {exc}") from exc
    if not isinstance(parsed, dict):
        raise RealEvidenceImportError(f"{name} JSON 根节点必须是对象")
    return (
        parsed,
        {
            "file_name": file_name,
            "size_bytes": actual_size,
            "declared_sha256": declared_sha,
            "computed_sha256": actual_sha,
            "sha256_verified": True,
        },
    )


def _profile_identity(
    name: str, value: object
) -> tuple[dict[str, Any], str, int, int]:
    data = _exact(name, value, _PROFILE_IDENTITY_FIELDS)
    sha256 = _sha256_text(f"{name}.content_sha256", data["content_sha256"])
    crc32 = _integer(
        f"{name}.content_crc32",
        data["content_crc32"],
        minimum=0,
        maximum=0xFFFFFFFF,
    )
    version = _integer(
        f"{name}.profile_version",
        data["profile_version"],
        minimum=1,
        maximum=0xFFFFFFFF,
    )
    return (
        {
            "content_sha256": sha256,
            "content_crc32": crc32,
            "profile_version": version,
        },
        sha256,
        crc32,
        version,
    )


def _validate_route_context(name: str, value: object) -> dict[str, Any]:
    data = _exact(name, value, _ROUTE_CONTEXT_FIELDS)
    return {
        "item_id": _text(f"{name}.item_id", data["item_id"]),
        "manifest_id_prefix": _text(
            f"{name}.manifest_id_prefix", data["manifest_id_prefix"]
        ),
        "manifest_version": _integer(
            f"{name}.manifest_version",
            data["manifest_version"],
            minimum=1,
            maximum=0xFFFFFFFF,
        ),
        "recipe_version": _text(
            f"{name}.recipe_version", data["recipe_version"]
        ),
        "created_by": _text(f"{name}.created_by", data["created_by"]),
        "created_at": _text(f"{name}.created_at", data["created_at"]),
    }


def _validate_anchors(
    name: str, value: object, expected_role: DatasetRole
) -> tuple[dict[str, Any], ...]:
    anchors: list[dict[str, Any]] = []
    for index, raw in enumerate(_sequence(name, value)):
        item_name = f"{name}[{index}]"
        item = _exact(item_name, raw, _ANCHOR_FIELDS)
        role = _text(f"{item_name}.dataset_role", item["dataset_role"])
        if role != expected_role.value:
            raise RealEvidenceImportError(
                f"{item_name}.dataset_role={role}，要求 {expected_role.value}"
            )
        truth_mm = _integer(
            f"{item_name}.truth_mm",
            item["truth_mm"],
            minimum=0,
            maximum=0x7FFFFFFF,
        )
        reflectance = item["reflectance_percent"]
        if (
            isinstance(reflectance, bool)
            or not isinstance(reflectance, (int, float))
            or not 0 < float(reflectance) <= 100
        ):
            raise RealEvidenceImportError(
                f"{item_name}.reflectance_percent 必须位于 (0,100]"
            )
        anchors.append(
            {
                "anchor_id": _text(
                    f"{item_name}.anchor_id", item["anchor_id"]
                ),
                "dataset_role": role,
                "truth_mm": truth_mm,
                "reflectance_percent": float(reflectance),
                "minimum_group_count": _integer(
                    f"{item_name}.minimum_group_count",
                    item["minimum_group_count"],
                    minimum=1,
                    maximum=0x7FFFFFFF,
                ),
            }
        )
    return tuple(anchors)


def _bundle_split_identity(
    bundle: FrameBundleRecord,
) -> tuple[dict[str, str] | None, list[dict[str, Any]]]:
    """提取既有资格服务冻结的四个隔离维度。"""

    frames = tuple(slot.frame for slot in bundle.slots if slot.frame is not None)
    blockers: list[dict[str, Any]] = []
    sessions = {
        str(frame.labels.get("session_id", "")).strip() for frame in frames
    }
    temperature_batches = {
        str(frame.labels.get("temperature_batch_id", "")).strip()
        for frame in frames
    }
    devices = {str(frame.version.mcu_uid).strip() for frame in frames}
    if "" in sessions or len(sessions) != 1:
        blockers.append(
            _blocker(
                "MISSING_SPLIT_IDENTITY",
                "三段帧必须携带同一个非空 labels.session_id",
                truth_group_id=bundle.truth_group_id,
                field="session_id",
            )
        )
    if "" in temperature_batches or len(temperature_batches) != 1:
        blockers.append(
            _blocker(
                "MISSING_SPLIT_IDENTITY",
                "三段帧必须携带同一个非空 labels.temperature_batch_id",
                truth_group_id=bundle.truth_group_id,
                field="temperature_batch_id",
            )
        )
    if "" in devices or len(devices) != 1:
        blockers.append(
            _blocker(
                "MISSING_SPLIT_IDENTITY",
                "三段帧必须绑定同一个非空 MCU UID",
                truth_group_id=bundle.truth_group_id,
                field="device_id",
            )
        )
    if any(frame.temperature_millic is None for frame in frames):
        blockers.append(
            _blocker(
                "MISSING_SPLIT_IDENTITY",
                "温度批次隔离还需要每段实际 temperature_millic",
                truth_group_id=bundle.truth_group_id,
                field="temperature_millic",
            )
        )
    if blockers:
        return None, blockers
    return (
        {
            "experiment_id": bundle.experiment_id,
            "truth_group_id": bundle.truth_group_id,
            "session_id": next(iter(sessions)),
            "device_id": next(iter(devices)),
            "temperature_batch_id": next(iter(temperature_batches)),
        },
        [],
    )


@dataclass(slots=True)
class _LoadedPackage:
    role: DatasetRole
    file_summary: dict[str, Any]
    profile_identity: dict[str, Any]
    profile_snapshot_json: str
    bundle_manifests: tuple[dict[str, Any], ...]
    route_context: dict[str, Any]
    anchors: tuple[dict[str, Any], ...]
    bundles: tuple[FrameBundleRecord, ...]
    split_identities: tuple[dict[str, str], ...]
    blockers: tuple[dict[str, Any], ...]


def _load_package(
    descriptor_name: str,
    descriptor: object,
    expected_role: DatasetRole,
) -> _LoadedPackage:
    package_raw, file_summary = _decode_json_file(descriptor_name, descriptor)
    package = dict(
        _exact(descriptor_name + ".package", package_raw, _PACKAGE_FIELDS)
    )
    _integer(
        descriptor_name + ".package.schema_version",
        package["schema_version"],
        minimum=REAL_EVIDENCE_PACKAGE_SCHEMA_VERSION,
        maximum=REAL_EVIDENCE_PACKAGE_SCHEMA_VERSION,
    )
    role_text = _text(
        descriptor_name + ".package.dataset_role", package["dataset_role"]
    )
    if role_text != expected_role.value:
        raise RealEvidenceImportError(
            f"{descriptor_name}.package.dataset_role={role_text}，"
            f"要求 {expected_role.value}"
        )
    role = expected_role
    identity, profile_sha, profile_crc, profile_version = _profile_identity(
        descriptor_name + ".package.profile_identity",
        package["profile_identity"],
    )
    profile_snapshot_json = _text(
        descriptor_name + ".package.profile_snapshot_json",
        package["profile_snapshot_json"],
    )
    try:
        profile = import_profile_snapshot_content(
            profile_snapshot_json,
            expected_sha256=profile_sha,
            expected_crc32=profile_crc,
            expected_profile_version=profile_version,
        )
        profile.assert_integrity()
    except Exception as exc:
        raise RealEvidenceImportError(
            f"{descriptor_name} Profile 快照复验失败: {exc}"
        ) from exc
    route_context = _validate_route_context(
        descriptor_name + ".package.route_context", package["route_context"]
    )
    anchors = _validate_anchors(
        descriptor_name + ".package.must_pass_anchors",
        package["must_pass_anchors"],
        expected_role,
    )
    raw_manifests = _sequence(
        descriptor_name + ".package.bundle_manifests",
        package["bundle_manifests"],
        minimum=1,
    )
    manifests: list[dict[str, Any]] = []
    bundles: list[FrameBundleRecord] = []
    blockers: list[dict[str, Any]] = []
    split_identities: list[dict[str, str]] = []
    seen_groups: set[str] = set()
    source_kinds: set[str] = set()
    atomic_count = 0
    role_count = 0
    profile_count = 0
    real_source_count = 0
    for index, raw_manifest in enumerate(raw_manifests):
        if not isinstance(raw_manifest, Mapping):
            raise RealEvidenceImportError(
                f"{descriptor_name}.package.bundle_manifests[{index}] 必须是对象"
            )
        manifest = copy.deepcopy(dict(raw_manifest))
        try:
            bundle = frame_bundle_from_manifest(manifest)
        except Exception as exc:
            raise RealEvidenceImportError(
                f"{descriptor_name}.package.bundle_manifests[{index}] "
                f"强类型重建失败: {exc}"
            ) from exc
        rebuilt_manifest = _contract_plain(bundle)
        if not _same_json_contract(manifest, rebuilt_manifest):
            raise RealEvidenceImportError(
                f"{descriptor_name}.package.bundle_manifests[{index}] "
                "包含未知字段或依赖隐式类型转换"
            )
        manifests.append(manifest)
        bundles.append(bundle)
        group = bundle.truth_group_id
        if group in seen_groups:
            blockers.append(
                _blocker(
                    "DUPLICATE_TRUTH_GROUP",
                    "同一外部文件不得重复登记 truth_group_id",
                    partition=role.value,
                    truth_group_id=group,
                )
            )
        seen_groups.add(group)
        frames = tuple(
            slot.frame for slot in bundle.slots if slot.frame is not None
        )
        capture_sequences = tuple(frame.capture_sequence for frame in frames)
        transaction_identity_matched = all(
            frame.experiment_id == bundle.experiment_id
            and frame.truth_group_id == bundle.truth_group_id
            and frame.repeat_id == bundle.repeat_id
            and frame.hardware_param_set_id == bundle.hardware_param_set_id
            for frame in frames
        )
        atomic = (
            bundle.bundle_status is BundleStatus.COMMITTED
            and tuple(slot.stage_id for slot in bundle.slots) == tuple(StageId)
            and len(frames) == len(tuple(StageId))
            and all(
                slot.status is SlotStatus.CAPTURED and slot.frame is not None
                for slot in bundle.slots
            )
            and all(frame.forced_stage for frame in frames)
            and all(frame.acquisition_complete for frame in frames)
            and all(
                left < right
                for left, right in zip(
                    capture_sequences, capture_sequences[1:], strict=False
                )
            )
            and len({frame.recipe_id for frame in frames}) == 1
            and transaction_identity_matched
        )
        if atomic:
            atomic_count += 1
        else:
            blockers.append(
                _blocker(
                    "ATOMIC_S0S1S2_REQUIRED",
                    "外部资格数据必须是 COMMITTED 且完整强制采集的 S0/S1/S2",
                    partition=role.value,
                    truth_group_id=group,
                    capture_sequences=list(capture_sequences),
                )
            )
        role_matched = (
            len(frames) == len(tuple(StageId))
            and bundle.dataset_role is expected_role
            and all(frame.dataset_role is expected_role for frame in frames)
        )
        if role_matched:
            role_count += 1
        else:
            blockers.append(
                _blocker(
                    "DATASET_ROLE_MISMATCH",
                    "Bundle 与三段 Frame 的角色必须全部匹配文件角色",
                    partition=role.value,
                    truth_group_id=group,
                )
            )
        profile_matched = (
            len(frames) == len(tuple(StageId))
            and bundle.profile_hash == profile_sha
            and all(frame.profile_hash == profile_sha for frame in frames)
            and all(
                frame.stage_config.profile_version == profile_version
                for frame in frames
            )
        )
        if profile_matched:
            profile_count += 1
        else:
            blockers.append(
                _blocker(
                    "PROFILE_MISMATCH",
                    "Bundle/Frame/Profile version 与外部包的权威 Profile 身份不一致",
                    partition=role.value,
                    truth_group_id=group,
                )
            )
        invalid_sources = sorted(
            {
                frame.source_kind.value
                for frame in frames
                if frame.source_kind not in _REAL_SOURCE_KINDS
            }
        )
        group_source_kinds = {frame.source_kind.value for frame in frames}
        source_kinds.update(group_source_kinds)
        real_labels = len(frames) == len(tuple(StageId)) and all(
            isinstance(frame.truth_mm, int)
            and not isinstance(frame.truth_mm, bool)
            and frame.truth_mm >= 0
            and isinstance(frame.reflectance_percent, (int, float))
            and not isinstance(frame.reflectance_percent, bool)
            and math.isfinite(float(frame.reflectance_percent))
            and 0.0 <= float(frame.reflectance_percent) <= 100.0
            for frame in frames
        )
        real_source = (
            not invalid_sources
            and len(group_source_kinds) == 1
            and real_labels
        )
        if real_source:
            real_source_count += 1
        else:
            blockers.append(
                _blocker(
                    "REAL_LABELED_CAPTURE_REQUIRED",
                    "只接受同一真实来源且带有效真值与反射率的三段帧",
                    partition=role.value,
                    truth_group_id=group,
                    invalid_source_kinds=invalid_sources,
                    source_kinds=sorted(group_source_kinds),
                )
            )
        split_identity, split_blockers = _bundle_split_identity(bundle)
        blockers.extend(
            {**item, "partition": role.value} for item in split_blockers
        )
        if split_identity is not None:
            split_identities.append(split_identity)
    file_summary.update(
        {
            "package_schema_version": REAL_EVIDENCE_PACKAGE_SCHEMA_VERSION,
            "package_role": role.value,
            "profile_sha256": profile_sha,
            "profile_crc32": profile_crc,
            "profile_version": profile_version,
            "group_count": len(bundles),
            "atomic_group_count": atomic_count,
            "role_matched_group_count": role_count,
            "profile_matched_group_count": profile_count,
            "real_source_group_count": real_source_count,
            "source_kinds": sorted(source_kinds),
            "status": "FILE_PRECHECK_READY" if not blockers else "BLOCKED",
        }
    )
    return _LoadedPackage(
        role=role,
        file_summary=file_summary,
        profile_identity=identity,
        profile_snapshot_json=profile_snapshot_json,
        bundle_manifests=tuple(manifests),
        route_context=route_context,
        anchors=anchors,
        bundles=tuple(bundles),
        split_identities=tuple(split_identities),
        blockers=tuple(blockers),
    )


def _split_isolation(
    train: _LoadedPackage, validate: _LoadedPackage
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """experiment_id 只汇总；其余四维任一重叠都阻塞。"""

    summary: dict[str, Any] = {}
    blockers: list[dict[str, Any]] = []
    for dimension in ("experiment_id", *_ISOLATION_DIMENSIONS):
        train_values = sorted(
            {item[dimension] for item in train.split_identities}
        )
        validate_values = sorted(
            {item[dimension] for item in validate.split_identities}
        )
        overlap = sorted(set(train_values) & set(validate_values))
        summary[dimension] = {
            "train": train_values,
            "validate": validate_values,
            "overlap": overlap,
        }
        if dimension in _ISOLATION_DIMENSIONS and overlap:
            blockers.append(
                _blocker(
                    "TRAIN_VALIDATE_LEAKAGE",
                    f"TRAIN 与 VALIDATE 的 {dimension} 不独立",
                    field=dimension,
                    overlap=overlap,
                )
            )
    return summary, blockers


def _qualification_request(
    train: _LoadedPackage, validate: _LoadedPackage
) -> dict[str, Any]:
    """只组装既有服务的冻结请求，不复制 DataRouter 或资格算法。"""

    return {
        "schema_version": 1,
        "profile_snapshot_json": train.profile_snapshot_json,
        "profile_identity": copy.deepcopy(train.profile_identity),
        "train": {
            "bundle_manifests": copy.deepcopy(list(train.bundle_manifests)),
            "route_context": copy.deepcopy(train.route_context),
        },
        "validate": {
            "bundle_manifests": copy.deepcopy(list(validate.bundle_manifests)),
            "route_context": copy.deepcopy(validate.route_context),
        },
        "must_pass_anchors": copy.deepcopy(
            [*train.anchors, *validate.anchors]
        ),
    }


def _blocked_payload(
    detail: str, code: str = "REAL_EVIDENCE_IMPORT_FAILED"
) -> dict[str, Any]:
    precheck = {
        "schema_version": REAL_EVIDENCE_IMPORT_SCHEMA_VERSION,
        "status": "BLOCKED",
        "files": {},
        "profile": None,
        "group_counts": {"TRAIN": 0, "VALIDATE": 0},
        "split_isolation": {},
        "blockers": [_blocker(code, detail)],
        "qualification_request_sha256": None,
        "safety": _offline_safety(),
    }
    return {
        "success": False,
        "operation": "IMPORT_AND_QUALIFY_REAL_T1_V1_EVIDENCE_OFFLINE",
        "status": "BLOCKED",
        "import_precheck": precheck,
        "qualification_request": None,
        **_offline_safety(),
    }


def _precheck_or_raise(request: Mapping[str, Any]) -> dict[str, Any]:
    data = _exact("request", request, _IMPORT_REQUEST_FIELDS)
    _integer(
        "request.schema_version",
        data["schema_version"],
        minimum=REAL_EVIDENCE_IMPORT_SCHEMA_VERSION,
        maximum=REAL_EVIDENCE_IMPORT_SCHEMA_VERSION,
    )
    train = _load_package(
        "request.train_file", data["train_file"], DatasetRole.TRAIN
    )
    validate = _load_package(
        "request.validate_file", data["validate_file"], DatasetRole.VALIDATE
    )
    blockers = [*train.blockers, *validate.blockers]
    if (
        train.file_summary["computed_sha256"]
        == validate.file_summary["computed_sha256"]
    ):
        blockers.append(
            _blocker(
                "TRAIN_VALIDATE_FILE_REUSED",
                "TRAIN 与 VALIDATE 必须选择两份内容独立的外部 JSON 文件",
                sha256=train.file_summary["computed_sha256"],
            )
        )
    if train.profile_identity != validate.profile_identity:
        blockers.append(
            _blocker(
                "PROFILE_MISMATCH",
                "TRAIN 与 VALIDATE 外部包必须绑定同一权威 Profile 身份",
                train_profile=train.profile_identity,
                validate_profile=validate.profile_identity,
            )
        )
    anchor_ids = [
        item["anchor_id"] for item in (*train.anchors, *validate.anchors)
    ]
    if len(anchor_ids) != len(set(anchor_ids)):
        blockers.append(
            _blocker(
                "DUPLICATE_ANCHOR_ID",
                "TRAIN 与 VALIDATE 合并后的 must-pass anchor_id 不得重复",
            )
        )
    split_summary, split_blockers = _split_isolation(train, validate)
    blockers.extend(split_blockers)
    blockers = sorted(blockers, key=_canonical_sha256)
    ready = not blockers
    qualification_request = (
        _qualification_request(train, validate) if ready else None
    )
    request_sha = (
        _canonical_sha256(qualification_request)
        if qualification_request is not None
        else None
    )
    precheck = {
        "schema_version": REAL_EVIDENCE_IMPORT_SCHEMA_VERSION,
        "status": "IMPORT_PRECHECK_READY" if ready else "BLOCKED",
        "files": {
            "TRAIN": copy.deepcopy(train.file_summary),
            "VALIDATE": copy.deepcopy(validate.file_summary),
        },
        "profile": {
            "content_sha256": train.profile_identity["content_sha256"],
            "content_crc32": train.profile_identity["content_crc32"],
            "profile_version": train.profile_identity["profile_version"],
            "cross_file_match": (
                train.profile_identity == validate.profile_identity
            ),
        },
        "group_counts": {
            "TRAIN": len(train.bundles),
            "VALIDATE": len(validate.bundles),
        },
        "split_isolation": split_summary,
        "blockers": blockers,
        "qualification_request_sha256": request_sha,
        "safety": _offline_safety(),
    }
    return {
        "success": ready,
        "operation": "IMPORT_AND_QUALIFY_REAL_T1_V1_EVIDENCE_OFFLINE",
        "status": precheck["status"],
        "import_precheck": precheck,
        "qualification_request": qualification_request,
        **_offline_safety(),
    }


def precheck_real_evidence_import_request(
    request: Mapping[str, Any],
) -> dict[str, Any]:
    """导入两份独立文件并生成 qualification 请求，不执行资格服务。"""

    try:
        return _precheck_or_raise(request)
    except Exception as exc:
        return _blocked_payload(str(exc))


def _qualification_result_passed(result: Mapping[str, Any]) -> bool:
    """只有资格、状态、阻塞和安全位完全一致时才接受下游成功。"""

    qualification = result.get("qualification")
    blockers = result.get("blockers")
    return (
        result.get("success") is True
        and result.get("status") == _QUALIFIED_STATUS
        and isinstance(qualification, Mapping)
        and qualification.get("T1") == "DATA_QUALIFIED"
        and qualification.get("V1") == "DATA_QUALIFIED"
        and qualification.get("F1") == "NOT_RUN"
        and isinstance(blockers, (list, tuple))
        and not blockers
        and all(result.get(field) is False for field in _QUALIFICATION_FALSE_FIELDS)
    )


def _fail_closed_qualification_result(
    result: Mapping[str, Any],
) -> dict[str, Any]:
    """把矛盾或无明确阻塞的下游响应收敛为可解释的 BLOCKED。"""

    normalized = copy.deepcopy(dict(result))
    raw_blockers = normalized.get("blockers")
    blockers = (
        list(raw_blockers)
        if isinstance(raw_blockers, (list, tuple))
        else []
    )
    if not blockers or normalized.get("success") is True or (
        normalized.get("status") == _QUALIFIED_STATUS
    ):
        blockers.append(
            _blocker(
                "QUALIFICATION_RESULT_INCONSISTENT",
                "资格服务未同时满足成功状态、T1/V1 资格、空阻塞和只读安全位",
            )
        )
    normalized.update(
        {
            "success": False,
            "status": "BLOCKED",
            "blockers": blockers,
            "qualification": {
                "T1": "NOT_PROVEN",
                "V1": "NOT_PROVEN",
                "F1": "NOT_RUN",
            },
            **_offline_safety(),
        }
    )
    return normalized


def run_real_evidence_qualification_request(
    request: Mapping[str, Any],
) -> dict[str, Any]:
    """预检通过后调用既有资格服务，只返回预检、请求和资格结果。"""

    imported = precheck_real_evidence_import_request(request)
    qualification_request = imported.get("qualification_request")
    if not imported.get("success") or not isinstance(
        qualification_request, dict
    ):
        return {**imported, "qualification_result": None}
    try:
        from .qualification_trace_request_service import (
            run_dataset_qualification_request,
        )

        qualification_result = run_dataset_qualification_request(
            qualification_request
        )
        if not isinstance(qualification_result, dict):
            raise RealEvidenceImportError(
                "既有 qualification 服务必须返回对象"
            )
    except Exception as exc:
        qualification_result = {
            "success": False,
            "status": "BLOCKED",
            "operation": "QUALIFY_IMPORTED_REAL_EVIDENCE_OFFLINE",
            "blockers": [
                _blocker("T1_V1_QUALIFICATION_FAILED", str(exc))
            ],
            "qualification": {
                "T1": "NOT_PROVEN",
                "V1": "NOT_PROVEN",
                "F1": "NOT_RUN",
            },
            **_offline_safety(),
        }
    qualification_passed = _qualification_result_passed(qualification_result)
    if qualification_passed:
        qualification_result = {
            **copy.deepcopy(qualification_result),
            **_offline_safety(),
        }
    else:
        qualification_result = _fail_closed_qualification_result(
            qualification_result
        )
    return {
        "success": qualification_passed,
        "operation": "IMPORT_AND_QUALIFY_REAL_T1_V1_EVIDENCE_OFFLINE",
        "status": _QUALIFIED_STATUS if qualification_passed else "BLOCKED",
        "import_precheck": imported["import_precheck"],
        "qualification_request": qualification_request,
        "qualification_result": qualification_result,
        **_offline_safety(),
    }


run_real_evidence_import_request = run_real_evidence_qualification_request


__all__ = [
    "MAX_EVIDENCE_FILE_SIZE_BYTES",
    "REAL_EVIDENCE_IMPORT_SCHEMA_VERSION",
    "REAL_EVIDENCE_PACKAGE_SCHEMA_VERSION",
    "RealEvidenceImportError",
    "precheck_real_evidence_import_request",
    "run_real_evidence_import_request",
    "run_real_evidence_qualification_request",
]
