"""真实 T1 与独立 V1 数据资格、隔离和锚点覆盖审计。

本服务只消费现有 Profile、原子三段事务和 DataRouter 证据，不训练参数、
不回放算法，也不把合成/诊断数据提升为物理性能证据。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, fields, is_dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from .data_admission import AdmissionPurpose, DataGrade
from .data_router import DataRouteResult
from .frame_contract import (
    BundleStatus,
    DatasetRole,
    FrameBundleRecord,
    SlotStatus,
    SourceKind,
    StageId,
)
from .profile_contract import ProfileContent


DATASET_QUALIFICATION_SCHEMA_VERSION = 1
_REAL_SOURCE_KINDS = frozenset(
    {SourceKind.SLIPWAY_LIVE, SourceKind.DEVICE_FIELD, SourceKind.DB_IMPORT}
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


class DatasetQualificationError(ValueError):
    """资格服务调用类型、制品身份或自身完整性不可信。"""


def _plain(value: Any) -> Any:
    """生成稳定 JSON 事实，不保留代理、枚举或 dataclass 对象。"""

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if is_dataclass(value):
        return {item.name: _plain(getattr(value, item.name)) for item in fields(value)}
    raise DatasetQualificationError(f"不可序列化的资格对象: {type(value).__name__}")


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        _plain(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest().upper()


def _blocker(code: str, detail: str, **identity: Any) -> Mapping[str, Any]:
    return MappingProxyType({"code": code, "detail": detail, **identity})


def _text(name: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DatasetQualificationError(f"{name} 必须是非空文本")
    return value.strip()


def _positive_int(name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise DatasetQualificationError(f"{name} 必须是正整数")
    return value


def _partition_identity(
    bundle: FrameBundleRecord,
) -> tuple[Mapping[str, str] | None, tuple[Mapping[str, Any], ...]]:
    """提取禁止跨 T1/V1 泄漏的组、会话、设备和温度批次身份。"""

    frames = tuple(slot.frame for slot in bundle.slots if slot.frame is not None)
    blockers: list[Mapping[str, Any]] = []
    sessions = {
        str(frame.labels.get("session_id", "")).strip() for frame in frames
    }
    temperature_batches = {
        str(frame.labels.get("temperature_batch_id", "")).strip()
        for frame in frames
    }
    devices = {frame.version.mcu_uid for frame in frames}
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
    if len(devices) != 1 or any(not str(item).strip() for item in devices):
        blockers.append(
            _blocker(
                "MISSING_SPLIT_IDENTITY",
                "三段帧必须绑定同一个 MCU UID",
                truth_group_id=bundle.truth_group_id,
                field="mcu_uid",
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
        return None, tuple(blockers)
    return (
        MappingProxyType(
            {
                "experiment_id": bundle.experiment_id,
                "truth_group_id": bundle.truth_group_id,
                "session_id": next(iter(sessions)),
                "device_id": next(iter(devices)),
                "temperature_batch_id": next(iter(temperature_batches)),
            }
        ),
        (),
    )


def _inspect_partition(
    *,
    name: str,
    expected_role: DatasetRole,
    expected_grade: DataGrade,
    expected_purpose: AdmissionPurpose,
    profile: ProfileContent,
    bundles: tuple[FrameBundleRecord, ...],
    routes: tuple[DataRouteResult, ...],
) -> tuple[Mapping[str, Any], tuple[Mapping[str, str], ...], tuple[Mapping[str, Any], ...]]:
    """逐组复验三段原子性、Profile、准入制品和真实来源。"""

    blockers: list[Mapping[str, Any]] = []
    split_identities: list[Mapping[str, str]] = []
    artifact_hashes: list[str] = []
    manifest_hashes: list[str] = []
    seen_groups: set[str] = set()
    capture_count = 0

    if not bundles or len(bundles) != len(routes):
        raise DatasetQualificationError(
            f"{name} Bundle/RouteResult 必须非空且一一对应"
        )

    for index, (bundle, route) in enumerate(zip(bundles, routes, strict=True)):
        if type(bundle) is not FrameBundleRecord or type(route) is not DataRouteResult:
            raise DatasetQualificationError(f"{name}[{index}] 必须使用强类型制品")
        route.assert_integrity()
        group = bundle.truth_group_id
        if group in seen_groups:
            blockers.append(
                _blocker(
                    "DUPLICATE_TRUTH_GROUP",
                    "同一分区不得重复登记 truth_group_id",
                    partition=name,
                    truth_group_id=group,
                )
            )
        seen_groups.add(group)
        slots = tuple(bundle.slots)
        frames = tuple(slot.frame for slot in slots if slot.frame is not None)
        atomic = (
            bundle.bundle_status is BundleStatus.COMMITTED
            and tuple(slot.stage_id for slot in slots) == tuple(StageId)
            and all(
                slot.status is SlotStatus.CAPTURED and slot.frame is not None
                for slot in slots
            )
        )
        if not atomic:
            blockers.append(
                _blocker(
                    "ATOMIC_S0S1S2_REQUIRED",
                    "资格数据必须是 COMMITTED 且完整强制采集的 S0/S1/S2",
                    partition=name,
                    truth_group_id=group,
                )
            )
        if bundle.dataset_role is not expected_role:
            blockers.append(
                _blocker(
                    "DATASET_ROLE_MISMATCH",
                    f"要求 {expected_role.value}，实际 {bundle.dataset_role.value}",
                    partition=name,
                    truth_group_id=group,
                )
            )
        if bundle.profile_hash != profile.content_sha256:
            blockers.append(
                _blocker(
                    "PROFILE_MISMATCH",
                    "Bundle 与权威 Profile 内容身份不一致",
                    partition=name,
                    truth_group_id=group,
                )
            )
        if any(
            frame.source_kind not in _REAL_SOURCE_KINDS
            or not frame.forced_stage
            or frame.truth_mm is None
            or frame.reflectance_percent is None
            for frame in frames
        ):
            blockers.append(
                _blocker(
                    "REAL_LABELED_CAPTURE_REQUIRED",
                    "T1/V1 只接受真实来源、强制分段且带真值和反射率的帧",
                    partition=name,
                    truth_group_id=group,
                )
            )

        artifact = route.admission_artifact
        manifest = route.dataset_manifest
        report = route.admission_report
        route_ok = (
            not route.rejected
            and len(route.accepted) == 3
            and route.target_role is expected_role
            and route.purpose is expected_purpose
            and report is not None
            and report.accepted
            and report.grade is expected_grade
            and artifact is not None
            and manifest is not None
            and artifact.grade is expected_grade
            and artifact.dataset_role is expected_role
            and manifest.role is expected_role
            and len(manifest.captures) == 3
            and all(
                reference.admitted
                and reference.role is expected_role
                and reference.admission_grade is expected_grade
                for reference in manifest.captures
            )
        )
        if not route_ok:
            blockers.append(
                _blocker(
                    "ROUTE_GRADE_PROOF_INVALID",
                    f"{expected_role.value} 必须由 DataRouter 签发 {expected_grade.value} 三段证据",
                    partition=name,
                    truth_group_id=group,
                )
            )
        else:
            artifact_hashes.append(artifact.canonical_sha256)
            manifest_hashes.append(manifest.canonical_sha256)
            capture_count += len(route.accepted)

        identity, identity_blockers = _partition_identity(bundle)
        blockers.extend(
            MappingProxyType({**dict(item), "partition": name})
            for item in identity_blockers
        )
        if identity is not None:
            split_identities.append(identity)

    summary = MappingProxyType(
        {
            "dataset_role": expected_role.value,
            "required_grade": expected_grade.value,
            "group_count": len(bundles),
            "capture_count": capture_count,
            "truth_group_ids": tuple(sorted(seen_groups)),
            "admission_artifact_sha256s": tuple(sorted(artifact_hashes)),
            "dataset_manifest_sha256s": tuple(sorted(manifest_hashes)),
        }
    )
    return summary, tuple(split_identities), tuple(blockers)


def _split_leakage(
    train: tuple[Mapping[str, str], ...],
    validate: tuple[Mapping[str, str], ...],
) -> tuple[Mapping[str, Any], tuple[Mapping[str, Any], ...]]:
    """汇总试验身份，并按真值组、会话、设备和温度批次隔离。"""

    summary_dimensions = (
        "experiment_id",
        "truth_group_id",
        "session_id",
        "device_id",
        "temperature_batch_id",
    )
    isolation_dimensions = frozenset(summary_dimensions[1:])
    summary: dict[str, Any] = {}
    blockers: list[Mapping[str, Any]] = []
    for dimension in summary_dimensions:
        train_values = {item[dimension] for item in train}
        validate_values = {item[dimension] for item in validate}
        overlap = tuple(sorted(train_values & validate_values))
        summary[dimension] = {
            "train": tuple(sorted(train_values)),
            "validate": tuple(sorted(validate_values)),
            "overlap": overlap,
        }
        if dimension in isolation_dimensions and overlap:
            blockers.append(
                _blocker(
                    "TRAIN_VALIDATE_LEAKAGE",
                    f"训练集与验证集的 {dimension} 不独立",
                    field=dimension,
                    overlap=overlap,
                )
            )
    return MappingProxyType(summary), tuple(blockers)


def _anchor_coverage(
    anchors: tuple[Mapping[str, Any], ...],
    train_bundles: tuple[FrameBundleRecord, ...],
    validate_bundles: tuple[FrameBundleRecord, ...],
) -> tuple[tuple[Mapping[str, Any], ...], tuple[Mapping[str, Any], ...]]:
    """只审计锚点数据覆盖，不把存在样本误称为算法已通过。"""

    coverage: list[Mapping[str, Any]] = []
    blockers: list[Mapping[str, Any]] = []
    partitions = {"TRAIN": train_bundles, "VALIDATE": validate_bundles}
    seen_ids: set[str] = set()
    for index, raw in enumerate(anchors):
        if set(raw) != _ANCHOR_FIELDS:
            raise DatasetQualificationError(
                f"must_pass_anchors[{index}] 字段不符合固定契约"
            )
        anchor_id = _text(f"must_pass_anchors[{index}].anchor_id", raw["anchor_id"])
        if anchor_id in seen_ids:
            raise DatasetQualificationError("must_pass anchor_id 不得重复")
        seen_ids.add(anchor_id)
        role = _text(
            f"must_pass_anchors[{index}].dataset_role", raw["dataset_role"]
        ).upper()
        if role not in partitions:
            raise DatasetQualificationError("锚点 dataset_role 只能为 TRAIN 或 VALIDATE")
        truth_mm = raw["truth_mm"]
        reflectance = raw["reflectance_percent"]
        minimum = _positive_int(
            f"must_pass_anchors[{index}].minimum_group_count",
            raw["minimum_group_count"],
        )
        if isinstance(truth_mm, bool) or not isinstance(truth_mm, int) or truth_mm < 0:
            raise DatasetQualificationError("锚点 truth_mm 必须是非负整数")
        if (
            isinstance(reflectance, bool)
            or not isinstance(reflectance, (int, float))
            or not 0 < float(reflectance) <= 100
        ):
            raise DatasetQualificationError("锚点 reflectance_percent 必须位于 (0,100]")
        matched: list[str] = []
        for bundle in partitions[role]:
            frames = tuple(slot.frame for slot in bundle.slots if slot.frame is not None)
            if frames and all(
                frame.truth_mm == truth_mm
                and frame.reflectance_percent == float(reflectance)
                for frame in frames
            ):
                matched.append(bundle.truth_group_id)
        covered = len(set(matched)) >= minimum
        result = MappingProxyType(
            {
                "anchor_id": anchor_id,
                "dataset_role": role,
                "truth_mm": truth_mm,
                "reflectance_percent": float(reflectance),
                "minimum_group_count": minimum,
                "matched_group_count": len(set(matched)),
                "matched_truth_group_ids": tuple(sorted(set(matched))),
                "data_coverage": "COVERED" if covered else "MISSING",
                "algorithm_pass": "NOT_EVALUATED",
            }
        )
        coverage.append(result)
        if not covered:
            blockers.append(
                _blocker(
                    "MUST_PASS_ANCHOR_DATA_MISSING",
                    "锚点没有达到最小独立真值组数量",
                    anchor_id=anchor_id,
                    dataset_role=role,
                )
            )
    return tuple(coverage), tuple(blockers)


@dataclass(frozen=True, slots=True)
class DatasetQualificationArtifact:
    """T1/V1 资格与隔离事实；本制品永远不直接授予发布资格。"""

    profile_sha256: str
    profile_version: int
    train_summary: Mapping[str, Any]
    validate_summary: Mapping[str, Any]
    split_summary: Mapping[str, Any]
    must_pass_coverage: tuple[Mapping[str, Any], ...]
    blockers: tuple[Mapping[str, Any], ...]
    schema_version: int = DATASET_QUALIFICATION_SCHEMA_VERSION
    canonical_sha256: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "train_summary", MappingProxyType(dict(self.train_summary)))
        object.__setattr__(self, "validate_summary", MappingProxyType(dict(self.validate_summary)))
        object.__setattr__(self, "split_summary", MappingProxyType(dict(self.split_summary)))
        object.__setattr__(
            self,
            "must_pass_coverage",
            tuple(MappingProxyType(dict(item)) for item in self.must_pass_coverage),
        )
        object.__setattr__(
            self,
            "blockers",
            tuple(MappingProxyType(dict(item)) for item in self.blockers),
        )
        object.__setattr__(self, "canonical_sha256", _sha256(self._content()))
        self.assert_integrity()

    @property
    def status(self) -> str:
        return "T1_V1_QUALIFIED" if not self.blockers else "BLOCKED"

    def _content(self) -> Mapping[str, Any]:
        return {
            "schema_version": self.schema_version,
            "profile_sha256": self.profile_sha256,
            "profile_version": self.profile_version,
            "train_summary": self.train_summary,
            "validate_summary": self.validate_summary,
            "split_summary": self.split_summary,
            "must_pass_coverage": self.must_pass_coverage,
            "blockers": self.blockers,
        }

    def assert_integrity(self) -> None:
        if self.schema_version != DATASET_QUALIFICATION_SCHEMA_VERSION:
            raise DatasetQualificationError("资格制品 schema 不兼容")
        if len(self.profile_sha256) != 64 or any(
            character not in "0123456789ABCDEF" for character in self.profile_sha256
        ):
            raise DatasetQualificationError("资格制品 Profile SHA-256 非法")
        if self.profile_version <= 0:
            raise DatasetQualificationError("资格制品 Profile version 非法")
        if _sha256(self._content()) != self.canonical_sha256:
            raise DatasetQualificationError("资格制品内容摘要失效")

    def as_workbench_payload(self) -> Mapping[str, Any]:
        qualified = not self.blockers
        return {
            "success": qualified,
            "schema_version": self.schema_version,
            "status": self.status,
            "canonical_sha256": self.canonical_sha256,
            "profile": {
                "content_sha256": self.profile_sha256,
                "profile_version": self.profile_version,
            },
            "train": _plain(self.train_summary),
            "validate": _plain(self.validate_summary),
            "split_isolation": _plain(self.split_summary),
            "must_pass_coverage": _plain(self.must_pass_coverage),
            "blockers": _plain(self.blockers),
            "qualification": {
                "T1": "DATA_QUALIFIED" if qualified else "NOT_PROVEN",
                "V1": "DATA_QUALIFIED" if qualified else "NOT_PROVEN",
                "F1": "NOT_RUN",
            },
            "release_eligible": False,
            "command_sent": False,
            "device_connected": False,
            "slipway_moved": False,
            "capture_started": False,
            "production_database_written": False,
            "flash_written": False,
        }


def qualify_t1_v1_datasets(
    *,
    acquisition_profile: ProfileContent,
    train_bundles: Sequence[FrameBundleRecord],
    train_route_results: Sequence[DataRouteResult],
    validate_bundles: Sequence[FrameBundleRecord],
    validate_route_results: Sequence[DataRouteResult],
    must_pass_anchors: Sequence[Mapping[str, Any]] = (),
) -> DatasetQualificationArtifact:
    """签发数据资格事实；通过只表示数据可用于后续 T1/V1 执行。"""

    if type(acquisition_profile) is not ProfileContent:
        raise DatasetQualificationError("acquisition_profile 必须是 ProfileContent")
    acquisition_profile.assert_integrity()
    train = tuple(train_bundles)
    train_routes = tuple(train_route_results)
    validate = tuple(validate_bundles)
    validate_routes = tuple(validate_route_results)
    train_summary, train_split, train_blockers = _inspect_partition(
        name="TRAIN",
        expected_role=DatasetRole.TRAIN,
        expected_grade=DataGrade.T1,
        expected_purpose=AdmissionPurpose.TRAIN,
        profile=acquisition_profile,
        bundles=train,
        routes=train_routes,
    )
    validate_summary, validate_split, validate_blockers = _inspect_partition(
        name="VALIDATE",
        expected_role=DatasetRole.VALIDATE,
        expected_grade=DataGrade.V1,
        expected_purpose=AdmissionPurpose.VALIDATE,
        profile=acquisition_profile,
        bundles=validate,
        routes=validate_routes,
    )
    split_summary, leakage_blockers = _split_leakage(train_split, validate_split)
    coverage, anchor_blockers = _anchor_coverage(
        tuple(must_pass_anchors), train, validate
    )
    blockers = tuple(
        sorted(
            (
                *train_blockers,
                *validate_blockers,
                *leakage_blockers,
                *anchor_blockers,
            ),
            key=lambda item: _canonical_bytes(item),
        )
    )
    return DatasetQualificationArtifact(
        profile_sha256=acquisition_profile.content_sha256,
        profile_version=acquisition_profile.profile_version,
        train_summary=train_summary,
        validate_summary=validate_summary,
        split_summary=split_summary,
        must_pass_coverage=coverage,
        blockers=blockers,
    )


__all__ = [
    "DATASET_QUALIFICATION_SCHEMA_VERSION",
    "DatasetQualificationArtifact",
    "DatasetQualificationError",
    "qualify_t1_v1_datasets",
]
