"""统一 ToF FrameBundle 的只读、严格角色数据路由。

路由器只负责把一笔冻结的采集事务交给现有 ``admit_bundle()`` 一次，
并将准入结论绑定到 TRAIN / VALIDATE / FINAL_TEST / DIAGNOSTIC /
SYNTHETIC 五条互斥路径。路由器不重算数据等级，也不会把拒绝数据提升为
可用证据；它只会在角色用途错配时把准入结论进一步降为 REJECTED。

每条输出都保留采集 Profile、Profile 版本、StageConfig、硬件参数集合、
完整版本链和源内容 SHA-256。DatasetManifest 只引用这些不可变内容身份，
不复制波形或标签。
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field, fields, is_dataclass, replace
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping

from .admission_artifact import (
    AdmissionArtifact,
    AdmissionArtifactError,
    admit_and_build_admission_artifact,
)
from .data_admission import (
    AdmissionIssue,
    AdmissionPurpose,
    AdmissionReason,
    AdmissionReport,
    DataGrade,
    admit_bundle,
)
from .dataset_manifest import (
    CaptureReference,
    DatasetManifest,
    DatasetManifestError,
    build_dataset_manifest,
)
from .frame_contract import (
    DatasetRole,
    FrameBundleRecord,
    FrameEnvelopeRecord,
    SlotStatus,
    SourceKind,
    StageConfigRecord,
    StageId,
    StageSlot,
    VersionChain,
)
from .profile_contract import ProfileContent


class DataRouterError(ValueError):
    """公开路由参数、身份或完整性不符合冻结契约。"""


_PURPOSE_BY_ROLE: Mapping[DatasetRole, AdmissionPurpose] = MappingProxyType(
    {
        DatasetRole.TRAIN: AdmissionPurpose.TRAIN,
        DatasetRole.VALIDATE: AdmissionPurpose.VALIDATE,
        DatasetRole.FINAL_TEST: AdmissionPurpose.FINAL_TEST,
        DatasetRole.DIAGNOSTIC: AdmissionPurpose.DIAGNOSTIC,
        DatasetRole.SYNTHETIC: AdmissionPurpose.SYNTHETIC_CONTROL,
    }
)

_ROUTE_NAME_BY_ROLE: Mapping[DatasetRole, str] = MappingProxyType(
    {
        DatasetRole.TRAIN: "TRAIN",
        DatasetRole.VALIDATE: "V1",
        DatasetRole.FINAL_TEST: "F1",
        DatasetRole.DIAGNOSTIC: "DIAGNOSTIC",
        DatasetRole.SYNTHETIC: "SYNTHETIC",
    }
)

_TARGET_ROLE_ALIASES: Mapping[str, DatasetRole] = MappingProxyType(
    {
        "TRAIN": DatasetRole.TRAIN,
        "VALIDATE": DatasetRole.VALIDATE,
        "V1": DatasetRole.VALIDATE,
        "FINAL_TEST": DatasetRole.FINAL_TEST,
        "F1": DatasetRole.FINAL_TEST,
        "DIAGNOSTIC": DatasetRole.DIAGNOSTIC,
        "SYNTHETIC": DatasetRole.SYNTHETIC,
    }
)

_PRODUCT_EVIDENCE_ROLES = frozenset(
    (DatasetRole.TRAIN, DatasetRole.VALIDATE, DatasetRole.FINAL_TEST)
)

_MANIFEST_CONTEXT_FIELDS = (
    "manifest_id",
    "manifest_version",
    "recipe_version",
    "created_by",
    "created_at",
)


def _require_text(name: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DataRouterError(f"{name} 不能为空")
    return value.strip()


def _require_positive_u32(name: str, value: object) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= 0xFFFFFFFF
    ):
        raise DataRouterError(f"{name} 必须是正 U32 整数")
    return value


def _coerce_role(value: object) -> DatasetRole:
    if isinstance(value, DatasetRole):
        return value
    if isinstance(value, str):
        normalized = value.strip().upper()
        role = _TARGET_ROLE_ALIASES.get(normalized)
        if role is not None:
            return role
    raise DataRouterError(f"非法 target role: {value!r}")


def _extract_item_id(training_item: object) -> str:
    """接受 item_id 字符串、定义对象或只读映射。"""

    if isinstance(training_item, str):
        return _require_text("item_id", training_item)
    if isinstance(training_item, Mapping):
        return _require_text("item_id", training_item.get("item_id"))
    return _require_text("item_id", getattr(training_item, "item_id", None))


def _declared_training_role(training_item: object) -> DatasetRole | None:
    """汇总训练项内的角色字段，拒绝同一对象声明多个用途。"""

    declared: list[tuple[str, DatasetRole]] = []
    for name in ("target_role", "dataset_role", "role"):
        if isinstance(training_item, Mapping):
            if name not in training_item or training_item[name] is None:
                continue
            raw = training_item[name]
        else:
            raw = getattr(training_item, name, None)
            if raw is None:
                continue
        declared.append((name, _coerce_role(raw)))

    if not declared:
        return None
    first_name, first_role = declared[0]
    conflicting = [
        name for name, role in declared[1:] if role is not first_role
    ]
    if conflicting:
        names = ",".join((first_name, *conflicting))
        raise DataRouterError(f"训练项角色字段不一致: {names}")
    return first_role


def _extract_target_role(
    training_item: object,
    explicit_target_role: object,
) -> DatasetRole:
    declared = _declared_training_role(training_item)
    if explicit_target_role is None:
        if declared is None:
            raise DataRouterError("target_role 不能为空")
        return declared

    explicit = _coerce_role(explicit_target_role)
    if declared is not None and declared is not explicit:
        raise DataRouterError(
            "显式目标角色与训练项角色不一致: "
            f"{explicit.value} != {declared.value}"
        )
    return explicit


def _canonical_value(value: object) -> object:
    """把冻结契约对象转成无地址、无字典顺序依赖的 JSON 值。"""

    if value is None:
        return None
    if isinstance(value, Enum):
        return {
            "__enum__": f"{type(value).__module__}.{type(value).__qualname__}",
            "value": _canonical_value(value.value),
        }
    if isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if math.isnan(value):
            return {"__float__": "NaN"}
        if math.isinf(value):
            return {
                "__float__": "Infinity" if value > 0 else "-Infinity"
            }
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"__bytes__": bytes(value).hex().upper()}
    if is_dataclass(value) and not isinstance(value, type):
        frozen_fields: dict[str, object] = {}
        for descriptor in fields(value):
            try:
                field_value = getattr(value, descriptor.name)
            except AttributeError:
                field_value = {"__missing_field__": True}
            frozen_fields[descriptor.name] = _canonical_value(field_value)
        return {
            "__dataclass__": (
                f"{type(value).__module__}.{type(value).__qualname__}"
            ),
            "fields": frozen_fields,
        }
    if isinstance(value, Mapping):
        pairs = [
            (_canonical_value(key), _canonical_value(item))
            for key, item in value.items()
        ]
        pairs.sort(
            key=lambda pair: json.dumps(
                pair[0],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        )
        return {"__mapping__": [[key, item] for key, item in pairs]}
    if isinstance(value, tuple):
        return {"__tuple__": [_canonical_value(item) for item in value]}
    if isinstance(value, list):
        return {"__list__": [_canonical_value(item) for item in value]}
    if isinstance(value, (set, frozenset)):
        items = [_canonical_value(item) for item in value]
        items.sort(
            key=lambda item: json.dumps(
                item,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        )
        return {"__set__": items}
    raise DataRouterError(
        f"对象 {type(value).__module__}.{type(value).__qualname__} "
        "不能形成确定性内容身份"
    )


def _content_sha256(value: object) -> str:
    raw = json.dumps(
        _canonical_value(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest().upper()


def admission_report_sha256(report: AdmissionReport) -> str:
    """返回 AdmissionReport 的确定性内容身份，不生成替代 proof。"""

    if not isinstance(report, AdmissionReport):
        raise DataRouterError("report 必须是 AdmissionReport")
    return _content_sha256(report)


def _artifact_report_identity(report: AdmissionReport) -> Mapping[str, object]:
    """按 AdmissionArtifact 的规范形式统一阶段键，避免 int/str 假错配。"""

    identity = dict(report.identity)
    sequences = identity.get("capture_sequence")
    if not isinstance(sequences, Mapping):
        raise DataRouterError("AdmissionReport.capture_sequence 身份无效")
    normalized_sequences: dict[str, tuple[object, ...]] = {}
    for key, values in sequences.items():
        try:
            normalized_key = str(int(key))
        except (TypeError, ValueError) as exc:
            raise DataRouterError("AdmissionReport.capture_sequence 阶段键无效") from exc
        if isinstance(values, (str, bytes, bytearray)):
            raise DataRouterError("AdmissionReport.capture_sequence 序列值无效")
        try:
            normalized_sequences[normalized_key] = tuple(values)  # type: ignore[arg-type]
        except TypeError as exc:
            raise DataRouterError("AdmissionReport.capture_sequence 序列值无效") from exc
    identity["capture_sequence"] = MappingProxyType(normalized_sequences)
    return MappingProxyType(identity)


def _version_chain_identity(version: VersionChain | None) -> str:
    """把当前 VersionChain 重建为 AdmissionReport 使用的规范身份。"""

    if version is None:
        return ""
    return "|".join(
        (
            version.device_model,
            version.mcu_uid,
            version.hardware_version,
            version.mcu_firmware_version,
            version.fpga_version,
            version.protocol_version,
            version.host_version,
            version.public_c_version,
            version.build_hash,
        )
    )


def _artifact_frame_source_sha256(frame: object) -> str:
    """从当前 ArtifactFrame 重建原 FrameEnvelope 的内容身份。"""

    try:
        source = FrameEnvelopeRecord(
            schema_version=frame.schema_version,
            experiment_id=frame.experiment_id,
            recipe_id=frame.recipe_id,
            truth_group_id=frame.truth_group_id,
            capture_id=frame.capture_id,
            capture_sequence=frame.capture_sequence,
            repeat_id=frame.repeat_id,
            dataset_role=frame.dataset_role,
            source_kind=frame.source_kind,
            hardware_param_set_id=frame.hardware_param_set_id,
            profile_hash=frame.profile_hash,
            version=frame.version,
            stage_config=frame.stage_config,
            forced_stage=frame.forced_stage,
            range_mode=frame.range_mode,
            target_mode=frame.target_mode,
            environment_mode=frame.environment_mode,
            waveform_semantics=frame.waveform_semantics,
            metadata_prefix_layout=frame.metadata_prefix_layout,
            actual_accumulation=frame.actual_accumulation,
            actual_frequency_hz=frame.actual_frequency_hz,
            actual_frequency_control_code=frame.actual_frequency_control_code,
            wave_u16=frame.wave_u16,
            wave_crc32=frame.wave_crc32,
            acquisition_complete=frame.acquisition_complete,
            truth_mm=frame.truth_mm,
            reflectance_percent=frame.reflectance_percent,
            temperature_millic=frame.temperature_millic,
            labels=dict(frame.labels),
            actual_ld_feedback_mv=frame.actual_ld_feedback_mv,
            actual_apd_feedback_mv=frame.actual_apd_feedback_mv,
            actual_window_bins=frame.actual_window_bins,
            actual_coordinate_offset_q16=frame.actual_coordinate_offset_q16,
            actual_delay_q16=frame.actual_delay_q16,
            acquisition_flags=frame.acquisition_flags,
        )
    except (AttributeError, TypeError, ValueError, OverflowError) as exc:
        raise DataRouterError(
            f"AdmissionArtifact 帧无法重建 source identity: {exc}"
        ) from exc
    return _content_sha256(source)


@dataclass(frozen=True, slots=True)
class TrainingRouteTarget:
    """训练项身份与唯一目标角色；不携带调用方自定义等级。"""

    item_id: str
    target_role: DatasetRole

    def __post_init__(self) -> None:
        object.__setattr__(self, "item_id", _require_text("item_id", self.item_id))
        object.__setattr__(self, "target_role", _coerce_role(self.target_role))


@dataclass(frozen=True, slots=True)
class ManifestRouteContext:
    """构建 DatasetManifest 所需的全部显式外部身份。"""

    manifest_id: str
    manifest_version: int
    recipe_version: str
    created_by: str
    created_at: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "manifest_id", _require_text("manifest_id", self.manifest_id)
        )
        object.__setattr__(
            self,
            "manifest_version",
            _require_positive_u32("manifest_version", self.manifest_version),
        )
        for name in ("recipe_version", "created_by", "created_at"):
            object.__setattr__(self, name, _require_text(name, getattr(self, name)))


def _coerce_manifest_context(value: object) -> ManifestRouteContext | None:
    if value is None:
        return None
    if isinstance(value, Mapping):
        missing = [name for name in _MANIFEST_CONTEXT_FIELDS if name not in value]
        if missing:
            raise DataRouterError(
                "manifest_context 缺少字段: " + ",".join(missing)
            )
        unknown = sorted(set(value) - set(_MANIFEST_CONTEXT_FIELDS))
        if unknown:
            raise DataRouterError(
                "manifest_context 包含未知字段: " + ",".join(unknown)
            )
        values = {name: value[name] for name in _MANIFEST_CONTEXT_FIELDS}
    else:
        missing = [
            name
            for name in _MANIFEST_CONTEXT_FIELDS
            if not hasattr(value, name)
        ]
        if missing:
            raise DataRouterError(
                "manifest_context 缺少字段: " + ",".join(missing)
            )
        values = {name: getattr(value, name) for name in _MANIFEST_CONTEXT_FIELDS}
    return ManifestRouteContext(**values)


@dataclass(frozen=True, slots=True)
class RoutedCapture:
    """逐帧路由事实；配置和版本链是源帧的独立只读快照。"""

    item_id: str
    target_role: DatasetRole
    acquisition_role: DatasetRole | None
    stage_id: StageId | None
    capture_id: str | None
    capture_sequence: int | None
    recipe_id: str | None
    truth_group_id: str | None
    experiment_id: str | None
    repeat_id: str | None
    source_kind: SourceKind | None
    acquisition_profile_hash: str | None
    acquisition_profile_version: int | None
    hardware_param_set_id: str | None
    stage_config_hash: str | None
    version: VersionChain | None
    stage_config: StageConfigRecord | None
    admitted: bool
    admission_grade: DataGrade
    reason_codes: tuple[str, ...]
    admission_report: AdmissionReport | None
    admission_report_sha256: str | None
    source_sha256: str | None
    manifest_reference: CaptureReference | None
    actual_ld_feedback_mv: int | None = None
    actual_apd_feedback_mv: int | None = None
    actual_window_bins: int | None = None
    actual_coordinate_offset_q16: int | None = None
    actual_delay_q16: int | None = None
    acquisition_flags: int | None = None
    detail: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "reason_codes", tuple(self.reason_codes))
        if self.admitted:
            if self.admission_grade is DataGrade.REJECTED or self.reason_codes:
                raise DataRouterError("已接受路由不得携带拒绝等级或原因")
        elif self.admission_grade is not DataGrade.REJECTED:
            raise DataRouterError("未接受路由不得保留可用数据等级")
        elif not self.reason_codes:
            raise DataRouterError("未接受路由必须保存拒绝原因")

    @property
    def accepted(self) -> bool:
        return self.admitted

    @property
    def profile_hash(self) -> str | None:
        return self.acquisition_profile_hash

    @property
    def admission_identity(self) -> Mapping[str, object] | None:
        if self.admission_report is None:
            return None
        return self.admission_report.identity

    @property
    def hardware_identity(self) -> Mapping[str, object]:
        return MappingProxyType(
            {
                "hardware_param_set_id": self.hardware_param_set_id,
                "stage_config": self.stage_config,
                "version": self.version,
            }
        )


@dataclass(frozen=True, slots=True)
class DataRouteResult:
    """一笔 Bundle 的原子接受或拒绝分区及可选 Manifest。"""

    target: TrainingRouteTarget
    purpose: AdmissionPurpose
    admission_report: AdmissionReport | None
    admission_report_sha256: str | None
    accepted: tuple[RoutedCapture, ...]
    rejected: tuple[RoutedCapture, ...]
    routing_reason_codes: tuple[str, ...]
    admission_artifact: AdmissionArtifact | None = None
    dataset_manifest: DatasetManifest | None = None
    _records_sha256: str = field(init=False, repr=False, compare=False)
    _report_sha256_at_route: str | None = field(
        init=False, repr=False, compare=False
    )
    _manifest_sha256_at_route: str | None = field(
        init=False, repr=False, compare=False
    )
    _artifact_sha256_at_route: str | None = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        object.__setattr__(self, "accepted", tuple(self.accepted))
        object.__setattr__(self, "rejected", tuple(self.rejected))
        object.__setattr__(
            self, "routing_reason_codes", tuple(self.routing_reason_codes)
        )
        self._assert_structure()

        current_report_hash = (
            admission_report_sha256(self.admission_report)
            if self.admission_report is not None
            else None
        )
        if current_report_hash != self.admission_report_sha256:
            raise DataRouterError("AdmissionReport 内容身份与路由哈希不一致")
        object.__setattr__(
            self, "_report_sha256_at_route", current_report_hash
        )
        object.__setattr__(
            self, "_records_sha256", self._calculate_records_sha256()
        )

        artifact_hash = None
        if self.admission_artifact is not None:
            try:
                self.admission_artifact.assert_content_integrity()
            except (AdmissionArtifactError, AttributeError, TypeError, ValueError) as exc:
                raise DataRouterError(
                    f"AdmissionArtifact content/身份校验失败: {exc}"
                ) from exc
            artifact_hash = self.admission_artifact.canonical_sha256
        object.__setattr__(self, "_artifact_sha256_at_route", artifact_hash)

        manifest_hash = None
        if self.dataset_manifest is not None:
            try:
                self.dataset_manifest.assert_integrity()
            except (DatasetManifestError, AttributeError, TypeError, ValueError) as exc:
                raise DataRouterError(
                    f"DatasetManifest integrity/身份校验失败: {exc}"
                ) from exc
            manifest_hash = self.dataset_manifest.canonical_sha256
        object.__setattr__(
            self, "_manifest_sha256_at_route", manifest_hash
        )

        # 构造边界必须立即复验当前五类对象的交叉身份，不能先把经
        # dataclasses.replace() 重组的 Report/Artifact/Reference/Manifest
        # 登记成新基线，再等待调用方显式执行 assert_integrity()。
        self._assert_current_cross_bindings(current_report_hash)

    @property
    def item_id(self) -> str:
        return self.target.item_id

    @property
    def target_role(self) -> DatasetRole:
        return self.target.target_role

    @property
    def route_name(self) -> str:
        return _ROUTE_NAME_BY_ROLE[self.target_role]

    @property
    def accepted_captures(self) -> tuple[RoutedCapture, ...]:
        return self.accepted

    @property
    def rejected_captures(self) -> tuple[RoutedCapture, ...]:
        return self.rejected

    @property
    def records(self) -> tuple[RoutedCapture, ...]:
        return self.accepted + self.rejected

    @property
    def capture_references(self) -> tuple[CaptureReference, ...]:
        return tuple(
            record.manifest_reference
            for record in self.records
            if record.manifest_reference is not None
        )

    @property
    def accepted_references(self) -> tuple[CaptureReference, ...]:
        return tuple(
            record.manifest_reference
            for record in self.accepted
            if record.manifest_reference is not None
        )

    @property
    def rejected_references(self) -> tuple[CaptureReference, ...]:
        return tuple(
            record.manifest_reference
            for record in self.rejected
            if record.manifest_reference is not None
        )

    @property
    def reason_codes(self) -> tuple[str, ...]:
        return self.routing_reason_codes

    def _assert_structure(self) -> None:
        if not isinstance(self.target, TrainingRouteTarget):
            raise DataRouterError("路由目标身份已失效")
        if self.purpose is not _PURPOSE_BY_ROLE[self.target_role]:
            raise DataRouterError("路由角色与 AdmissionPurpose 不一致")
        if len(set(self.routing_reason_codes)) != len(self.routing_reason_codes):
            raise DataRouterError("路由拒绝原因不得重复")
        if self.accepted and self.rejected:
            raise DataRouterError("同一 FrameBundle 不得部分准入")
        if self.accepted and self.routing_reason_codes:
            raise DataRouterError("接受分区不得携带拒绝原因")
        if self.rejected and not self.routing_reason_codes:
            raise DataRouterError("拒绝分区必须携带原因")

        for record in self.records:
            if record.item_id != self.item_id or record.target_role is not self.target_role:
                raise DataRouterError("逐帧路由目标身份不一致")
            if record.admission_report is not self.admission_report:
                raise DataRouterError("逐帧 AdmissionReport 绑定已失效")
            if record.admission_report_sha256 != self.admission_report_sha256:
                raise DataRouterError("逐帧 AdmissionReport 哈希绑定已失效")

        for record in self.accepted:
            if not record.admitted or record.reason_codes:
                raise DataRouterError("接受分区含有拒绝记录")
            if self.admission_report is None:
                raise DataRouterError("接受记录缺少 AdmissionReport")
            if record.admission_grade is not self.admission_report.grade:
                raise DataRouterError("接受记录擅自改变准入等级")
            if record.manifest_reference is None:
                raise DataRouterError("接受记录缺少 AdmissionArtifact Manifest 引用")

        for record in self.rejected:
            if record.admitted or record.admission_grade is not DataGrade.REJECTED:
                raise DataRouterError("拒绝记录仍保留可用等级")
            if record.reason_codes != self.routing_reason_codes:
                raise DataRouterError("逐帧拒绝原因与事务结论不一致")
            if record.manifest_reference is not None:
                raise DataRouterError("拒绝记录不得生成可用 Artifact 引用")

        if self.accepted and self.admission_artifact is None:
            raise DataRouterError("接受路由必须绑定 AdmissionArtifact")
        if self.rejected and self.admission_artifact is not None:
            raise DataRouterError("拒绝路由不得绑定 AdmissionArtifact")

        if self.admission_report is None:
            if self.admission_report_sha256 is not None:
                raise DataRouterError("缺少报告时不得伪造报告哈希")
            if any(record.manifest_reference is not None for record in self.records):
                raise DataRouterError("缺少报告时不得生成 Manifest proof")
            if self.admission_artifact is not None:
                raise DataRouterError("缺少报告时不得生成 AdmissionArtifact")
        else:
            if self.admission_report.accepted != bool(self.accepted):
                raise DataRouterError("AdmissionReport 与路由分区不一致")
            if self.admission_report.reason_codes != self.routing_reason_codes:
                raise DataRouterError("AdmissionReport 原因与路由结论不一致")

    def _calculate_records_sha256(self) -> str:
        return _content_sha256(
            {
                "target": self.target,
                "purpose": self.purpose,
                "reason_codes": self.routing_reason_codes,
                "accepted": self.accepted,
                "rejected": self.rejected,
                "admission_artifact_sha256": (
                    None
                    if self.admission_artifact is None
                    else self.admission_artifact.canonical_sha256
                ),
            }
        )

    def _assert_current_cross_bindings(self, report_sha256: str | None) -> None:
        """只信当前五类对象，逐层重建一次准入证明链交叉绑定。"""

        report = self.admission_report
        if report is None:
            return
        if report.purpose is not self.purpose:
            raise DataRouterError("AdmissionReport 与当前路由用途身份不一致")
        if not self.accepted:
            return

        artifact = self.admission_artifact
        if artifact is None or report_sha256 is None:
            raise DataRouterError("接受路由缺少可交叉复验的 AdmissionArtifact")

        current_report_identity = _artifact_report_identity(report)
        if (
            artifact.accepted is not report.accepted
            or artifact.grade is not report.grade
            or artifact.purpose is not report.purpose
            or artifact.evidence_scope != report.evidence_scope
            or _canonical_value(artifact.issues)
            != _canonical_value(report.issues)
            or _canonical_value(artifact.report_identity)
            != _canonical_value(current_report_identity)
        ):
            raise DataRouterError(
                "AdmissionArtifact Report 身份与当前 AdmissionReport 不一致"
            )

        records = self.accepted
        frames = artifact.frames
        if len(frames) != len(records):
            raise DataRouterError("AdmissionArtifact 与 RoutedCapture 数量身份不一致")
        if artifact.dataset_role is not self.target_role:
            raise DataRouterError("AdmissionArtifact 与当前路由角色身份不一致")

        sequences: dict[str, tuple[int, ...]] = {}
        capture_ids: list[str] = []
        for record, frame in zip(records, frames, strict=True):
            if record.stage_id is None or record.capture_sequence is None:
                raise DataRouterError("RoutedCapture 缺少阶段或采集序号身份")
            stage_key = str(int(record.stage_id))
            if stage_key in sequences:
                raise DataRouterError("RoutedCapture 阶段身份重复")
            sequences[stage_key] = (record.capture_sequence,)
            if record.capture_id is None:
                raise DataRouterError("RoutedCapture 缺少 capture 身份")
            capture_ids.append(record.capture_id)

            artifact_group_matches = (
                frame.experiment_id == artifact.experiment_id
                and frame.truth_group_id == artifact.truth_group_id
                and frame.repeat_id == artifact.repeat_id
                and frame.dataset_role is artifact.dataset_role
                and frame.hardware_param_set_id == artifact.hardware_param_set_id
                and frame.profile_hash == artifact.profile_hash
                and frame.stage_config.profile_version == artifact.profile_version
                and frame.version == artifact.version_chain
            )
            if not artifact_group_matches:
                raise DataRouterError(
                    "AdmissionArtifact 帧与 Artifact 组/Profile 身份不一致"
                )

            routed_matches = (
                record.acquisition_role is frame.dataset_role
                and record.stage_id is frame.stage_id
                and record.capture_id == frame.capture_id
                and record.capture_sequence == frame.capture_sequence
                and record.recipe_id == frame.recipe_id
                and record.truth_group_id == frame.truth_group_id
                and record.experiment_id == frame.experiment_id
                and record.repeat_id == frame.repeat_id
                and record.source_kind is frame.source_kind
                and record.acquisition_profile_hash == frame.profile_hash
                and record.acquisition_profile_version
                == frame.stage_config.profile_version
                and record.hardware_param_set_id == frame.hardware_param_set_id
                and record.stage_config_hash
                == frame.stage_config.stage_config_hash
                and record.version == frame.version
                and record.stage_config == frame.stage_config
                and record.actual_ld_feedback_mv == frame.actual_ld_feedback_mv
                and record.actual_apd_feedback_mv == frame.actual_apd_feedback_mv
                and record.actual_window_bins == frame.actual_window_bins
                and record.actual_coordinate_offset_q16
                == frame.actual_coordinate_offset_q16
                and record.actual_delay_q16 == frame.actual_delay_q16
                and record.acquisition_flags == frame.acquisition_flags
                and record.source_sha256
                == _artifact_frame_source_sha256(frame)
            )
            if not routed_matches:
                raise DataRouterError(
                    "RoutedCapture 与当前 AdmissionArtifact 帧身份不一致"
                )

            reference = record.manifest_reference
            if reference is None:
                raise DataRouterError("接受记录缺少 CaptureReference")
            try:
                reference.assert_valid()
            except (DatasetManifestError, AttributeError, TypeError, ValueError) as exc:
                raise DataRouterError(
                    f"CaptureReference integrity/身份校验失败: {exc}"
                ) from exc
            reference_matches = (
                reference.capture_id == record.capture_id
                and reference.truth_group_id == record.truth_group_id
                and reference.experiment_id == record.experiment_id
                and reference.role is record.target_role
                and reference.admission_grade is record.admission_grade
                and reference.admitted is record.admitted
                and reference.source_sha256 == record.source_sha256
                and reference.stage_config_hash == record.stage_config_hash
                and reference.admission_report_sha256 == report_sha256
                and reference.admission_artifact_sha256
                == artifact.canonical_sha256
                and reference.admission_artifact_crc32
                == artifact.canonical_crc32
                and reference.admission_artifact_size_bytes
                == artifact.canonical_size_bytes
                and reference.reason_codes == record.reason_codes
            )
            if not reference_matches:
                raise DataRouterError(
                    "CaptureReference 与当前 RoutedCapture/Report/Artifact "
                    "交叉绑定身份不一致"
                )

        rebuilt_report_identity = MappingProxyType(
            {
                "experiment_id": artifact.experiment_id,
                "truth_group_id": artifact.truth_group_id,
                "capture_ids": ",".join(capture_ids),
                "capture_sequence": MappingProxyType(sequences),
                "repeat_id": artifact.repeat_id,
                "hardware_param_set_id": artifact.hardware_param_set_id,
                "profile_hash": artifact.profile_hash,
                "profile_version": str(artifact.profile_version),
                "version": _version_chain_identity(artifact.version_chain),
            }
        )
        if _canonical_value(current_report_identity) != _canonical_value(
            rebuilt_report_identity
        ):
            raise DataRouterError(
                "AdmissionArtifact Profile/Report 身份与当前路由不一致"
            )

        manifest = self.dataset_manifest
        if manifest is None:
            return
        recipe_ids = {record.recipe_id for record in records}
        if recipe_ids != {manifest.recipe_version}:
            raise DataRouterError(
                "DatasetManifest recipe 与当前 RoutedCapture 身份不一致"
            )
        expected_references = tuple(
            sorted(
                self.capture_references,
                key=lambda reference: (
                    reference.experiment_id,
                    reference.truth_group_id,
                    reference.capture_id,
                    reference.role.value,
                ),
            )
        )
        if tuple(
            reference.as_manifest() for reference in manifest.captures
        ) != tuple(reference.as_manifest() for reference in expected_references):
            raise DataRouterError(
                "DatasetManifest 与当前 CaptureReference 身份不一致"
            )

    def build_manifest(self, context: object) -> DatasetManifest:
        """使用完整显式上下文构建清单，不补默认值。"""

        self.assert_integrity()
        normalized = _coerce_manifest_context(context)
        if normalized is None:
            raise DataRouterError("manifest_context 不能为空")
        return _build_manifest_for_result(self, normalized)

    def assert_integrity(self) -> None:
        """复验报告、逐帧快照、引用和 Manifest 的内容身份。"""

        self._assert_structure()
        current_report_hash = None
        if self.admission_report is not None:
            current_report_hash = admission_report_sha256(self.admission_report)
            if (
                current_report_hash != self.admission_report_sha256
                or current_report_hash != self._report_sha256_at_route
            ):
                raise DataRouterError("AdmissionReport 内容身份已失效")
        elif self._report_sha256_at_route is not None:
            raise DataRouterError("AdmissionReport 空身份已失效")

        if self.admission_artifact is not None:
            try:
                self.admission_artifact.assert_content_integrity()
            except (AdmissionArtifactError, AttributeError, TypeError, ValueError) as exc:
                raise DataRouterError(
                    f"AdmissionArtifact content/身份校验失败: {exc}"
                ) from exc
            if (
                self.admission_artifact.canonical_sha256
                != self._artifact_sha256_at_route
            ):
                raise DataRouterError("AdmissionArtifact 内容身份已失效")
            if (
                self.admission_artifact.purpose is not self.purpose
                or self.admission_artifact.grade is not self.admission_report.grade
                or self.admission_artifact.capture_ids
                != tuple(record.capture_id for record in self.accepted)
            ):
                raise DataRouterError("AdmissionArtifact 路由身份不一致")
        elif self._artifact_sha256_at_route is not None:
            raise DataRouterError("AdmissionArtifact 空身份已失效")

        if self.dataset_manifest is not None:
            try:
                self.dataset_manifest.assert_integrity()
            except (DatasetManifestError, AttributeError, TypeError, ValueError) as exc:
                raise DataRouterError(
                    f"DatasetManifest integrity/身份校验失败: {exc}"
                ) from exc
            if (
                self.dataset_manifest.canonical_sha256
                != self._manifest_sha256_at_route
            ):
                raise DataRouterError("DatasetManifest 内容身份已失效")
            if (
                self.dataset_manifest.item_id != self.item_id
                or self.dataset_manifest.role is not self.target_role
            ):
                raise DataRouterError("DatasetManifest 路由身份不一致")
            expected = {
                reference.capture_id: reference.as_manifest()
                for reference in self.capture_references
            }
            actual = {
                reference.capture_id: reference.as_manifest()
                for reference in self.dataset_manifest.captures
            }
            if actual != expected:
                raise DataRouterError("DatasetManifest capture 身份不一致")
        elif self._manifest_sha256_at_route is not None:
            raise DataRouterError("DatasetManifest 空身份已失效")

        self._assert_current_cross_bindings(current_report_hash)

        if self._calculate_records_sha256() != self._records_sha256:
            raise DataRouterError("路由 records identity/身份已失效")


def _safe_attr(value: object, name: str) -> object | None:
    try:
        return getattr(value, name)
    except (AttributeError, TypeError):
        return None


def _safe_enum(enum_type: type[Enum], value: object) -> Any:
    try:
        return enum_type(value)
    except (TypeError, ValueError):
        return None


def _captured_frames(bundle: FrameBundleRecord) -> tuple[FrameEnvelopeRecord, ...]:
    return tuple(
        slot.frame
        for slot in bundle.slots
        if slot.status is SlotStatus.CAPTURED
        and isinstance(slot.frame, FrameEnvelopeRecord)
    )


def _snapshot_bundle(bundle: FrameBundleRecord) -> FrameBundleRecord:
    """重走宿主契约构造器并复制嵌套事实，拒绝进程内篡改。"""

    source_hash = _content_sha256(bundle)
    cloned_slots: list[StageSlot] = []
    for slot in bundle.slots:
        if not isinstance(slot, StageSlot):
            raise DataRouterError("FrameBundle slots 只能包含 StageSlot")
        cloned_frame = None
        if slot.frame is not None:
            frame = slot.frame
            if not isinstance(frame, FrameEnvelopeRecord):
                raise DataRouterError("StageSlot.frame 必须是 FrameEnvelopeRecord")
            if not isinstance(frame.version, VersionChain):
                raise DataRouterError("FrameEnvelope.version 身份无效")
            if not isinstance(frame.stage_config, StageConfigRecord):
                raise DataRouterError("FrameEnvelope.stage_config 身份无效")
            cloned_version = replace(frame.version)
            cloned_config = replace(frame.stage_config)
            cloned_frame = replace(
                frame,
                version=cloned_version,
                stage_config=cloned_config,
                wave_u16=tuple(frame.wave_u16),
                labels=dict(frame.labels),
            )
        cloned_slots.append(
            StageSlot(
                stage_id=slot.stage_id,
                status=slot.status,
                frame=cloned_frame,
                reason=slot.reason,
            )
        )
    snapshot = replace(bundle, slots=tuple(cloned_slots))
    if _content_sha256(snapshot) != source_hash:
        raise DataRouterError("SOURCE_IDENTITY_INVALID: 输入规范化身份已被篡改")
    return snapshot


def _version_identity(frame: FrameEnvelopeRecord | None) -> str:
    if frame is None:
        return ""
    return _version_chain_identity(frame.version)


def _expected_report_identity(bundle: FrameBundleRecord) -> Mapping[str, object]:
    frames = _captured_frames(bundle)
    profile_version = str(frames[0].stage_config.profile_version) if frames else ""
    capture_sequence = {
        int(slot.stage_id): (slot.frame.capture_sequence,)
        for slot in bundle.slots
        if slot.status is SlotStatus.CAPTURED
        and isinstance(slot.frame, FrameEnvelopeRecord)
    }
    return MappingProxyType(
        {
            "experiment_id": bundle.experiment_id,
            "truth_group_id": bundle.truth_group_id,
            "capture_ids": ",".join(frame.capture_id for frame in frames),
            "capture_sequence": MappingProxyType(capture_sequence),
            "repeat_id": bundle.repeat_id,
            "hardware_param_set_id": bundle.hardware_param_set_id,
            "profile_hash": bundle.profile_hash,
            "profile_version": profile_version,
            "version": _version_identity(frames[0] if frames else None),
        }
    )


def _expected_grade(
    bundle: FrameBundleRecord,
    purpose: AdmissionPurpose,
    accepted: bool,
) -> DataGrade:
    if not accepted:
        return DataGrade.REJECTED
    frames = _captured_frames(bundle)
    synthetic = bundle.dataset_role is DatasetRole.SYNTHETIC or any(
        frame.source_kind is SourceKind.SYNTHETIC for frame in frames
    )
    if synthetic:
        return DataGrade.SYNTHETIC
    return {
        AdmissionPurpose.TRAIN: DataGrade.T1,
        AdmissionPurpose.VALIDATE: DataGrade.V1,
        AdmissionPurpose.FINAL_TEST: DataGrade.F1,
        AdmissionPurpose.DIAGNOSTIC: DataGrade.H1,
        AdmissionPurpose.SYNTHETIC_CONTROL: DataGrade.H1,
    }[purpose]


def _bundle_is_synthetic(bundle: FrameBundleRecord) -> bool:
    """证据范围由采集来源决定；拒绝状态不得抹掉合成来源事实。"""

    return bundle.dataset_role is DatasetRole.SYNTHETIC or any(
        frame.source_kind is SourceKind.SYNTHETIC
        for frame in _captured_frames(bundle)
    )


def _verify_admission_report(
    report: object,
    bundle: FrameBundleRecord,
    purpose: AdmissionPurpose,
) -> AdmissionReport:
    """不重复准入，只验证 admit_bundle 返回值与输入身份自洽。"""

    if not isinstance(report, AdmissionReport):
        raise DataRouterError("admit_bundle 未返回 AdmissionReport")
    if not isinstance(report.accepted, bool):
        raise DataRouterError("AdmissionReport.accepted 不是布尔值")
    if report.purpose is not purpose:
        raise DataRouterError("ADMISSION_PURPOSE_MISMATCH: 准入用途被篡改")
    if not isinstance(report.grade, DataGrade):
        raise DataRouterError("AdmissionReport.grade 身份无效")
    if not isinstance(report.issues, tuple) or any(
        not isinstance(issue, AdmissionIssue) for issue in report.issues
    ):
        raise DataRouterError("AdmissionReport.issues 身份无效")
    if report.accepted == bool(report.issues):
        raise DataRouterError("AdmissionReport 接受状态与拒绝问题不一致")
    if not isinstance(report.identity, Mapping):
        raise DataRouterError("AdmissionReport.identity 必须是映射")

    expected_identity = _expected_report_identity(bundle)
    if _canonical_value(report.identity) != _canonical_value(expected_identity):
        raise DataRouterError(
            "ADMISSION_IDENTITY_MISMATCH: 准入报告与输入 Bundle 身份不一致"
        )

    expected_grade = _expected_grade(bundle, purpose, report.accepted)
    if report.grade is not expected_grade:
        raise DataRouterError(
            "ADMISSION_GRADE_MISMATCH: "
            f"准入报告等级 {report.grade.value} 应为 {expected_grade.value}"
        )
    expected_scope = (
        "CONTROL_AND_INTERFACE_ONLY"
        if _bundle_is_synthetic(bundle)
        else "ADMISSION_BOUND_REPLAY"
    )
    if report.evidence_scope != expected_scope:
        raise DataRouterError("AdmissionReport evidence_scope 身份不一致")
    return report


def _strict_role_report(
    report: AdmissionReport,
    bundle: FrameBundleRecord,
    target_role: DatasetRole,
) -> AdmissionReport:
    """角色是路由硬边界；只允许保留或降低 admit_bundle 的等级。"""

    source_roles = [bundle.dataset_role]
    source_roles.extend(frame.dataset_role for frame in _captured_frames(bundle))
    mismatched = [role for role in source_roles if role is not target_role]
    if not mismatched:
        return report

    issues = list(report.issues)
    existing = {issue.reason for issue in issues}
    if AdmissionReason.DATASET_ROLE_MISMATCH not in existing:
        issues.append(
            AdmissionIssue(
                reason=AdmissionReason.DATASET_ROLE_MISMATCH,
                path="dataset_role",
                detail=f"采集角色不得路由到 {target_role.value}",
            )
        )
    if (
        target_role in _PRODUCT_EVIDENCE_ROLES
        and any(role in _PRODUCT_EVIDENCE_ROLES for role in mismatched)
        and AdmissionReason.TRAIN_VALIDATE_LEAKAGE not in existing
    ):
        issues.append(
            AdmissionIssue(
                reason=AdmissionReason.TRAIN_VALIDATE_LEAKAGE,
                path="dataset_role",
                detail="训练、独立验证和最终测试不得互借",
            )
        )
    return AdmissionReport(
        accepted=False,
        grade=DataGrade.REJECTED,
        purpose=report.purpose,
        issues=tuple(issues),
        identity=report.identity,
        evidence_scope=report.evidence_scope,
    )


def _make_reference(
    *,
    frame: FrameEnvelopeRecord,
    report: AdmissionReport,
    report_sha256: str,
    target_role: DatasetRole,
    source_sha256: str,
    artifact: AdmissionArtifact,
) -> CaptureReference:
    artifact.assert_content_integrity()
    if not artifact.accepted or artifact.grade is DataGrade.REJECTED:
        raise DataRouterError("拒绝 AdmissionArtifact 不得生成 CaptureReference")
    if artifact.purpose is not report.purpose:
        raise DataRouterError("AdmissionArtifact 与 AdmissionReport 用途不一致")
    if artifact.report_identity != _artifact_report_identity(report):
        raise DataRouterError("AdmissionArtifact 与 AdmissionReport 身份不一致")
    try:
        return CaptureReference(
            capture_id=frame.capture_id,
            truth_group_id=frame.truth_group_id,
            experiment_id=frame.experiment_id,
            role=target_role,
            admission_grade=report.grade,
            admitted=report.accepted,
            source_sha256=source_sha256,
            stage_config_hash=frame.stage_config.stage_config_hash,
            admission_report_sha256=report_sha256,
            admission_artifact_sha256=artifact.canonical_sha256,
            admission_artifact_crc32=artifact.canonical_crc32,
            admission_artifact_size_bytes=artifact.canonical_size_bytes,
            reason_codes=tuple(dict.fromkeys(report.reason_codes)),
        )
    except DatasetManifestError as exc:
        raise DataRouterError(f"Manifest capture 引用身份无效: {exc}") from exc


def _record_from_frame(
    *,
    frame: FrameEnvelopeRecord,
    target: TrainingRouteTarget,
    report: AdmissionReport,
    report_sha256: str,
    artifact: AdmissionArtifact | None,
) -> RoutedCapture:
    source_sha256 = _content_sha256(frame)
    stage_config = replace(frame.stage_config)
    version = replace(frame.version)
    reference = None
    if artifact is not None:
        reference = _make_reference(
            frame=frame,
            report=report,
            report_sha256=report_sha256,
            target_role=target.target_role,
            source_sha256=source_sha256,
            artifact=artifact,
        )
    return RoutedCapture(
        item_id=target.item_id,
        target_role=target.target_role,
        acquisition_role=frame.dataset_role,
        stage_id=frame.stage_config.stage_id,
        capture_id=frame.capture_id,
        capture_sequence=frame.capture_sequence,
        recipe_id=frame.recipe_id,
        truth_group_id=frame.truth_group_id,
        experiment_id=frame.experiment_id,
        repeat_id=frame.repeat_id,
        source_kind=frame.source_kind,
        acquisition_profile_hash=frame.profile_hash,
        acquisition_profile_version=frame.stage_config.profile_version,
        hardware_param_set_id=frame.hardware_param_set_id,
        stage_config_hash=frame.stage_config.stage_config_hash,
        version=version,
        stage_config=stage_config,
        admitted=report.accepted,
        admission_grade=report.grade,
        reason_codes=tuple(report.reason_codes),
        admission_report=report,
        admission_report_sha256=report_sha256,
        source_sha256=source_sha256,
        manifest_reference=reference,
        actual_ld_feedback_mv=frame.actual_ld_feedback_mv,
        actual_apd_feedback_mv=frame.actual_apd_feedback_mv,
        actual_window_bins=frame.actual_window_bins,
        actual_coordinate_offset_q16=frame.actual_coordinate_offset_q16,
        actual_delay_q16=frame.actual_delay_q16,
        acquisition_flags=frame.acquisition_flags,
    )


def _bundle_level_rejection(
    *,
    bundle: object,
    target: TrainingRouteTarget,
    report: AdmissionReport | None,
    report_sha256: str | None,
    reason_codes: tuple[str, ...],
    detail: str,
) -> RoutedCapture:
    return RoutedCapture(
        item_id=target.item_id,
        target_role=target.target_role,
        acquisition_role=_safe_enum(
            DatasetRole, _safe_attr(bundle, "dataset_role")
        ),
        stage_id=None,
        capture_id=None,
        capture_sequence=None,
        recipe_id=None,
        truth_group_id=_safe_attr(bundle, "truth_group_id"),  # type: ignore[arg-type]
        experiment_id=_safe_attr(bundle, "experiment_id"),  # type: ignore[arg-type]
        repeat_id=_safe_attr(bundle, "repeat_id"),  # type: ignore[arg-type]
        source_kind=None,
        acquisition_profile_hash=_safe_attr(bundle, "profile_hash"),  # type: ignore[arg-type]
        acquisition_profile_version=None,
        hardware_param_set_id=_safe_attr(bundle, "hardware_param_set_id"),  # type: ignore[arg-type]
        stage_config_hash=None,
        version=None,
        stage_config=None,
        admitted=False,
        admission_grade=DataGrade.REJECTED,
        reason_codes=reason_codes,
        admission_report=report,
        admission_report_sha256=report_sha256,
        source_sha256=None,
        manifest_reference=None,
        detail=detail,
    )


def _build_manifest_for_result(
    result: DataRouteResult,
    context: ManifestRouteContext,
) -> DatasetManifest:
    references = result.capture_references
    if not references:
        raise DataRouterError("没有可绑定的真实 capture，不能构建 DatasetManifest")

    recipe_ids = {
        record.recipe_id
        for record in result.records
        if record.manifest_reference is not None
    }
    if recipe_ids != {context.recipe_version}:
        raise DataRouterError(
            "manifest_context.recipe_version 与采集 recipe_id 不一致"
        )
    try:
        return build_dataset_manifest(
            manifest_id=context.manifest_id,
            manifest_version=context.manifest_version,
            item_id=result.item_id,
            recipe_version=context.recipe_version,
            role=result.target_role,
            captures=references,
            created_by=context.created_by,
            created_at=context.created_at,
        )
    except DatasetManifestError as exc:
        raise DataRouterError(f"DatasetManifest 构建失败: {exc}") from exc


def _finish_result(
    *,
    target: TrainingRouteTarget,
    purpose: AdmissionPurpose,
    report: AdmissionReport | None,
    report_sha256: str | None,
    artifact: AdmissionArtifact | None,
    accepted: tuple[RoutedCapture, ...],
    rejected: tuple[RoutedCapture, ...],
    reason_codes: tuple[str, ...],
    manifest_context: ManifestRouteContext | None,
) -> DataRouteResult:
    result = DataRouteResult(
        target=target,
        purpose=purpose,
        admission_report=report,
        admission_report_sha256=report_sha256,
        accepted=accepted,
        rejected=rejected,
        routing_reason_codes=reason_codes,
        admission_artifact=artifact,
        dataset_manifest=None,
    )
    if manifest_context is None or not result.capture_references:
        return result
    manifest = _build_manifest_for_result(result, manifest_context)
    return replace(result, dataset_manifest=manifest)


class DataRouter:
    """把一笔采集事务路由到一个训练项和一个冻结目标角色。"""

    def __init__(
        self,
        training_item: object = None,
        target_role: object = None,
        *,
        manifest_context: object = None,
        acquisition_profile: ProfileContent | None = None,
    ) -> None:
        self._training_item = training_item
        self._target_role = target_role
        self._manifest_context = manifest_context
        self._acquisition_profile = acquisition_profile

    def route(
        self,
        bundle: FrameBundleRecord,
        training_item: object = None,
        target_role: object = None,
        *,
        item_id: object = None,
        manifest_context: object = None,
        acquisition_profile: ProfileContent | None = None,
    ) -> DataRouteResult:
        """只读路由一笔 Bundle；合法契约输入恰好准入一次。"""

        if training_item is None:
            training_item = (
                item_id if item_id is not None else self._training_item
            )
        elif item_id is not None and _extract_item_id(
            training_item
        ) != _require_text("item_id", item_id):
            raise DataRouterError("training_item 与 item_id 不一致")

        explicit_role = target_role if target_role is not None else self._target_role
        target = TrainingRouteTarget(
            item_id=_extract_item_id(training_item),
            target_role=_extract_target_role(training_item, explicit_role),
        )
        purpose = _PURPOSE_BY_ROLE[target.target_role]
        raw_context = (
            manifest_context
            if manifest_context is not None
            else self._manifest_context
        )
        context = _coerce_manifest_context(raw_context)
        selected_profile = (
            acquisition_profile
            if acquisition_profile is not None
            else self._acquisition_profile
        )

        if not isinstance(bundle, FrameBundleRecord):
            reasons = (AdmissionReason.SCHEMA_MISMATCH.value,)
            rejected = (
                _bundle_level_rejection(
                    bundle=bundle,
                    target=target,
                    report=None,
                    report_sha256=None,
                    reason_codes=reasons,
                    detail="输入不是当前 FrameBundleRecord，禁止补字段或猜身份",
                ),
            )
            return _finish_result(
                target=target,
                purpose=purpose,
                report=None,
                report_sha256=None,
                artifact=None,
                accepted=(),
                rejected=rejected,
                reason_codes=reasons,
                manifest_context=context,
            )

        try:
            snapshot = _snapshot_bundle(bundle)
        except (
            AttributeError,
            KeyError,
            TypeError,
            ValueError,
            OverflowError,
        ) as exc:
            reasons = (AdmissionReason.SCHEMA_MISMATCH.value,)
            rejected = (
                _bundle_level_rejection(
                    bundle=bundle,
                    target=target,
                    report=None,
                    report_sha256=None,
                    reason_codes=reasons,
                    detail=f"FrameBundle 契约身份无效: {type(exc).__name__}: {exc}",
                ),
            )
            return _finish_result(
                target=target,
                purpose=purpose,
                report=None,
                report_sha256=None,
                artifact=None,
                accepted=(),
                rejected=rejected,
                reason_codes=reasons,
                manifest_context=context,
            )

        source_identity_before = _content_sha256(snapshot)
        try:
            raw_report, artifact = admit_and_build_admission_artifact(
                snapshot,
                purpose,
                selected_profile,
            )
        except (
            AttributeError,
            KeyError,
            TypeError,
            ValueError,
            OverflowError,
        ) as exc:
            try:
                source_identity_after = _content_sha256(snapshot)
            except (AttributeError, TypeError, ValueError):
                source_identity_after = "INVALID"
            if source_identity_after != source_identity_before:
                raise DataRouterError(
                    "SOURCE_IDENTITY_MUTATED: admit_bundle 调用期间输入被修改"
                ) from exc
            reasons = (AdmissionReason.SCHEMA_MISMATCH.value,)
            rejected = (
                _bundle_level_rejection(
                    bundle=snapshot,
                    target=target,
                    report=None,
                    report_sha256=None,
                    reason_codes=reasons,
                    detail=f"准入或 Artifact 签发无法解释输入: {type(exc).__name__}: {exc}",
                ),
            )
            return _finish_result(
                target=target,
                purpose=purpose,
                report=None,
                report_sha256=None,
                artifact=None,
                accepted=(),
                rejected=rejected,
                reason_codes=reasons,
                manifest_context=context,
            )

        try:
            source_identity_after = _content_sha256(snapshot)
        except (AttributeError, TypeError, ValueError) as exc:
            raise DataRouterError(
                "SOURCE_IDENTITY_MUTATED: admit_bundle 调用期间输入失去身份"
            ) from exc
        if source_identity_after != source_identity_before:
            raise DataRouterError(
                "SOURCE_IDENTITY_MUTATED: admit_bundle 调用期间输入被修改"
            )

        report = _verify_admission_report(raw_report, snapshot, purpose)
        report = _strict_role_report(report, snapshot, target.target_role)
        if not report.accepted:
            artifact = None
        report_hash = admission_report_sha256(report)
        frames = _captured_frames(snapshot)
        records = tuple(
            _record_from_frame(
                frame=frame,
                target=target,
                report=report,
                report_sha256=report_hash,
                artifact=artifact,
            )
            for frame in frames
        )
        if report.accepted and not records:
            raise DataRouterError("通过的 AdmissionReport 未绑定真实 capture")

        if report.accepted:
            accepted, rejected = records, ()
        else:
            accepted, rejected = (), records
            if not rejected:
                rejected = (
                    _bundle_level_rejection(
                        bundle=snapshot,
                        target=target,
                        report=report,
                        report_sha256=report_hash,
                        reason_codes=tuple(report.reason_codes),
                        detail="准入拒绝且没有可引用的真实 capture",
                    ),
                )
        return _finish_result(
            target=target,
            purpose=purpose,
            report=report,
            report_sha256=report_hash,
            artifact=artifact,
            accepted=accepted,
            rejected=rejected,
            reason_codes=tuple(report.reason_codes),
            manifest_context=context,
        )

    def route_bundle(
        self,
        bundle: FrameBundleRecord,
        training_item: object = None,
        target_role: object = None,
        *,
        item_id: object = None,
        manifest_context: object = None,
        acquisition_profile: ProfileContent | None = None,
    ) -> DataRouteResult:
        return self.route(
            bundle,
            training_item,
            target_role,
            item_id=item_id,
            manifest_context=manifest_context,
            acquisition_profile=acquisition_profile,
        )


def route_bundle(
    bundle: FrameBundleRecord,
    training_item: object = None,
    target_role: object = None,
    *,
    item_id: object = None,
    manifest_context: object = None,
    acquisition_profile: ProfileContent | None = None,
) -> DataRouteResult:
    """无状态便捷入口；行为与 ``DataRouter.route`` 一致。"""

    return DataRouter().route(
        bundle,
        training_item,
        target_role,
        item_id=item_id,
        manifest_context=manifest_context,
        acquisition_profile=acquisition_profile,
    )


RouteTarget = TrainingRouteTarget
RouteEntry = RoutedCapture
RouteResult = DataRouteResult


__all__ = [
    "DataRouterError",
    "TrainingRouteTarget",
    "RouteTarget",
    "ManifestRouteContext",
    "RoutedCapture",
    "RouteEntry",
    "DataRouteResult",
    "RouteResult",
    "DataRouter",
    "admission_report_sha256",
    "route_bundle",
]
