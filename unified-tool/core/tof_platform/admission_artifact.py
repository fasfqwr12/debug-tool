"""统一 ToF 数据准入的冻结、规范、内容寻址证据制品。

制品只能由真实 ``FrameBundleRecord``、指定 ``AdmissionPurpose`` 与权威采集
``ProfileContent`` 经统一签发入口构造。签发事务只执行一次权威准入，拒绝数据
不产生制品；直接构造、外部报告和私有收据均不能替代该次准入。canonical SHA-256
覆盖完整 Profile 内容、完整帧事实与原始波形；CRC32 仅用于快速完整性检查，
不能把 SYNTHETIC、H0/H1 或拒绝数据提升为产品性能证据。
"""

from __future__ import annotations

import hashlib
import json
import math
import zlib
from dataclasses import dataclass, field, fields, is_dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping

from .data_admission import (
    AdmissionIssue,
    AdmissionPurpose,
    AdmissionReason,
    AdmissionReport,
    DataGrade,
    admit_bundle,
)
from .frame_contract import (
    BundleStatus,
    DatasetRole,
    FrameBundleRecord,
    FrameEnvelopeRecord,
    MetadataPrefixLayout,
    SlotStatus,
    SourceKind,
    StageConfigRecord,
    StageId,
    StageSlot,
    VersionChain,
    WaveformSemantics,
)
from .profile_contract import ContractVersions, ProfileContent


ADMISSION_ARTIFACT_SCHEMA_VERSION = 1
WAVE_SAMPLE_ENCODING = "U16_BE"
COORDINATE_CONTRACT = "STAGE_CONFIG_Q16_BINS_V1"
_MAPPING_PROXY_TYPE = type(MappingProxyType({}))


class AdmissionArtifactError(ValueError):
    """输入错配、非规范内容或制品身份失效。"""


def _require_text(name: str, value: object, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise AdmissionArtifactError(f"{name} 必须是字符串")
    if not allow_empty and not value.strip():
        raise AdmissionArtifactError(f"{name} 不能为空")
    return value


def _require_sha256(name: str, value: object) -> str:
    normalized = _require_text(name, value).upper()
    if len(normalized) != 64 or any(ch not in "0123456789ABCDEF" for ch in normalized):
        raise AdmissionArtifactError(f"{name} 必须是 64 位十六进制 SHA-256")
    if set(normalized) == {"0"}:
        raise AdmissionArtifactError(f"{name} 不能为全零身份")
    return normalized


def _require_u32(name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFFFFFF:
        raise AdmissionArtifactError(f"{name} 必须位于 U32 范围")
    return value


def _require_positive_u32(name: str, value: object) -> int:
    result = _require_u32(name, value)
    if result == 0:
        raise AdmissionArtifactError(f"{name} 必须大于零")
    return result


def _plain(value: Any) -> Any:
    """把冻结对象转换为无地址、可重复编码的 JSON 值。"""

    if isinstance(value, Enum):
        return _plain(value.value)
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if math.isnan(value):
            return {"__float__": "NaN"}
        if math.isinf(value):
            return {"__float__": "Infinity" if value > 0 else "-Infinity"}
        return value
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key in sorted(value):
            if not isinstance(key, str):
                raise AdmissionArtifactError("canonical 映射键必须是字符串")
            result[key] = _plain(value[key])
        return result
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if is_dataclass(value) and not isinstance(value, type):
        return {
            descriptor.name: _plain(getattr(value, descriptor.name))
            for descriptor in fields(value)
            if descriptor.init
        }
    raise AdmissionArtifactError(
        f"对象 {type(value).__module__}.{type(value).__qualname__} 不能进入 canonical JSON"
    )


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        _plain(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _identity(raw: bytes) -> tuple[str, int, int]:
    return (
        hashlib.sha256(raw).hexdigest().upper(),
        zlib.crc32(raw) & 0xFFFFFFFF,
        len(raw),
    )


def _freeze_json(value: Any, path: str = "value") -> Any:
    """复制并递归冻结已经可由标准 JSON 表达的内容。"""

    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, Mapping):
        frozen: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise AdmissionArtifactError(f"{path} 的键必须是字符串")
            frozen[key] = _freeze_json(item, f"{path}.{key}")
        return MappingProxyType(dict(sorted(frozen.items())))
    if isinstance(value, (tuple, list)):
        return tuple(_freeze_json(item, f"{path}[{index}]") for index, item in enumerate(value))
    raise AdmissionArtifactError(f"{path} 含不可规范化对象 {type(value).__name__}")


def _version_manifest(version: VersionChain) -> dict[str, Any]:
    return {
        "device_model": version.device_model,
        "mcu_uid": version.mcu_uid,
        "hardware_version": version.hardware_version,
        "mcu_firmware_version": version.mcu_firmware_version,
        "fpga_version": version.fpga_version,
        "protocol_version": version.protocol_version,
        "host_version": version.host_version,
        "public_c_version": version.public_c_version,
        "build_hash": version.build_hash,
    }


def _clone_version(version: object) -> VersionChain:
    if not isinstance(version, VersionChain):
        raise AdmissionArtifactError("VERSION_CHAIN_INVALID: version 必须是 VersionChain")
    try:
        result = VersionChain(**_version_manifest(version))
    except (TypeError, ValueError) as exc:
        raise AdmissionArtifactError(f"VERSION_CHAIN_INVALID: {exc}") from exc
    if result != version:
        raise AdmissionArtifactError("VERSION_CHAIN_INVALID: 版本链已失去规范化身份")
    return result


def _stage_config_manifest(config: StageConfigRecord) -> dict[str, Any]:
    return {
        "stage_id": int(config.stage_id),
        "stage_config_hash": config.stage_config_hash,
        "profile_version": config.profile_version,
        "tuning_mode": config.tuning_mode,
        "frequency_low_hz": config.frequency_low_hz,
        "frequency_high_hz": config.frequency_high_hz,
        "frequency_set_hz": config.frequency_set_hz,
        "frequency_set_control_code": config.frequency_set_control_code,
        "ld_setpoint_mv": config.ld_setpoint_mv,
        "apd_setpoint_mv": config.apd_setpoint_mv,
        "tx_pulse_width_code": config.tx_pulse_width_code,
        "accumulation_budget": config.accumulation_budget,
        "wave_sample_count": config.wave_sample_count,
        "sample_window_start_bins": config.sample_window_start_bins,
        "physical_bin_offset_q16": config.physical_bin_offset_q16,
        "delay_q16_bins": config.delay_q16_bins,
        "sample_period_ps": config.sample_period_ps,
        "frequency_low_control_code": config.frequency_low_control_code,
        "frequency_high_control_code": config.frequency_high_control_code,
        "accumulation_lower": config.accumulation_lower,
        "threshold_judge_count": config.threshold_judge_count,
        "pre_threshold_code": config.pre_threshold_code,
        "stream_segment_accumulation": config.stream_segment_accumulation,
        "stream_segment_count": config.stream_segment_count,
        "ld_applied_code": config.ld_applied_code,
        "apd_applied_code": config.apd_applied_code,
    }


def _clone_stage_config(config: object) -> StageConfigRecord:
    if not isinstance(config, StageConfigRecord):
        raise AdmissionArtifactError("STAGE_CONFIG_INVALID: stage_config 类型错误")
    try:
        result = StageConfigRecord(**_stage_config_manifest(config))
    except (TypeError, ValueError) as exc:
        raise AdmissionArtifactError(f"STAGE_CONFIG_INVALID: {exc}") from exc
    if result != config:
        raise AdmissionArtifactError("STAGE_CONFIG_INVALID: StageConfig 已失去规范化身份")
    return result


def _versions_manifest(versions: ContractVersions) -> dict[str, int]:
    return {
        "package_schema_version": versions.package_schema_version,
        "abi_version": versions.abi_version,
        "profile_schema_version": versions.profile_schema_version,
        "feature_schema_version": versions.feature_schema_version,
        "trace_schema_version": versions.trace_schema_version,
        "frame_schema_version": versions.frame_schema_version,
    }


def _clone_contract_versions(versions: object) -> ContractVersions:
    if not isinstance(versions, ContractVersions):
        raise AdmissionArtifactError("PROFILE_VERSIONS_INVALID: versions 类型错误")
    try:
        result = ContractVersions(**_versions_manifest(versions))
    except (TypeError, ValueError) as exc:
        raise AdmissionArtifactError(f"PROFILE_VERSIONS_INVALID: {exc}") from exc
    if result != versions:
        raise AdmissionArtifactError("PROFILE_VERSIONS_INVALID: Profile 版本链已失效")
    return result


def _wave_bytes(samples: tuple[int, ...]) -> bytes:
    raw = bytearray()
    for value in samples:
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 0xFFFF:
            raise AdmissionArtifactError("WAVEFORM_INVALID: wave_u16 只能包含 U16")
        raw.extend(value.to_bytes(2, "big", signed=False))
    return bytes(raw)


def _freeze_labels(labels: object) -> Mapping[str, str]:
    if not isinstance(labels, Mapping):
        raise AdmissionArtifactError("LABELS_INVALID: labels 必须是映射")
    copied: dict[str, str] = {}
    for key, value in labels.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise AdmissionArtifactError("LABELS_INVALID: labels 必须是 str -> str")
        copied[key] = value
    return MappingProxyType(dict(sorted(copied.items())))


@dataclass(frozen=True, slots=True)
class ArtifactFrame:
    """一帧完整事实及由真实波形即时计算的内容身份。"""

    schema_version: int
    experiment_id: str
    recipe_id: str
    truth_group_id: str
    capture_id: str
    capture_sequence: int
    repeat_id: str
    dataset_role: DatasetRole
    source_kind: SourceKind
    hardware_param_set_id: str
    profile_hash: str
    version: VersionChain
    stage_config: StageConfigRecord
    forced_stage: bool
    range_mode: str
    target_mode: str
    environment_mode: str
    waveform_semantics: WaveformSemantics
    metadata_prefix_layout: MetadataPrefixLayout
    actual_accumulation: int
    actual_frequency_hz: int | None
    actual_frequency_control_code: int | None
    wave_u16: tuple[int, ...]
    wave_crc32: int
    computed_wave_crc32: int
    wave_sha256: str
    wave_size_bytes: int
    acquisition_complete: bool
    truth_mm: int | None
    reflectance_percent: float | None
    temperature_millic: int | None
    labels: Mapping[str, str]
    actual_ld_feedback_mv: int | None = None
    actual_apd_feedback_mv: int | None = None
    actual_window_bins: int | None = None
    actual_coordinate_offset_q16: int | None = None
    actual_delay_q16: int | None = None
    acquisition_flags: int | None = None

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "dataset_role", DatasetRole(self.dataset_role))
            object.__setattr__(self, "source_kind", SourceKind(self.source_kind))
            object.__setattr__(
                self, "waveform_semantics", WaveformSemantics(self.waveform_semantics)
            )
            object.__setattr__(
                self,
                "metadata_prefix_layout",
                MetadataPrefixLayout(self.metadata_prefix_layout),
            )
        except (TypeError, ValueError) as exc:
            raise AdmissionArtifactError(f"FRAME_ENUM_INVALID: {exc}") from exc
        object.__setattr__(self, "version", _clone_version(self.version))
        object.__setattr__(self, "stage_config", _clone_stage_config(self.stage_config))
        object.__setattr__(self, "wave_u16", tuple(self.wave_u16))
        object.__setattr__(self, "labels", _freeze_labels(self.labels))
        object.__setattr__(self, "wave_sha256", _require_sha256("wave_sha256", self.wave_sha256))
        self.assert_integrity()

    @property
    def stage_id(self) -> StageId:
        return self.stage_config.stage_id

    def _content_manifest(self) -> dict[str, Any]:
        config = self.stage_config
        return {
            "schema_version": self.schema_version,
            "experiment_id": self.experiment_id,
            "recipe_id": self.recipe_id,
            "truth_group_id": self.truth_group_id,
            "capture_id": self.capture_id,
            "capture_sequence": self.capture_sequence,
            "repeat_id": self.repeat_id,
            "dataset_role": self.dataset_role.value,
            "source_kind": self.source_kind.value,
            "hardware_param_set_id": self.hardware_param_set_id,
            "profile_hash": self.profile_hash,
            "version_chain": _version_manifest(self.version),
            "stage_config": _stage_config_manifest(config),
            "forced_stage": self.forced_stage,
            "range_mode": self.range_mode,
            "target_mode": self.target_mode,
            "environment_mode": self.environment_mode,
            "actual_frequency_hz": self.actual_frequency_hz,
            "actual_frequency_control_code": self.actual_frequency_control_code,
            "actual_ld_feedback_mv": self.actual_ld_feedback_mv,
            "actual_apd_feedback_mv": self.actual_apd_feedback_mv,
            "actual_window_bins": self.actual_window_bins,
            "actual_coordinate_offset_q16": self.actual_coordinate_offset_q16,
            "actual_delay_q16": self.actual_delay_q16,
            "acquisition_flags": self.acquisition_flags,
            "waveform_contract": {
                "sample_encoding": WAVE_SAMPLE_ENCODING,
                "semantics": self.waveform_semantics.value,
                "metadata_prefix_layout": self.metadata_prefix_layout.value,
                "actual_accumulation": self.actual_accumulation,
                "sample_count": len(self.wave_u16),
                "declared_crc32": self.wave_crc32,
                "computed_crc32": self.computed_wave_crc32,
                "sha256": self.wave_sha256,
                "size_bytes": self.wave_size_bytes,
                "wave_u16": self.wave_u16,
            },
            "coordinate_contract": {
                "contract_id": COORDINATE_CONTRACT,
                "sample_window_start_bins": self.actual_window_bins,
                "physical_bin_offset_q16": self.actual_coordinate_offset_q16,
                "delay_q16_bins": self.actual_delay_q16,
                "sample_period_ps": config.sample_period_ps,
            },
            "acquisition_complete": self.acquisition_complete,
            "truth_mm": self.truth_mm,
            "reflectance_percent": self.reflectance_percent,
            "temperature_millic": self.temperature_millic,
            "labels": self.labels,
        }

    def as_manifest(self) -> dict[str, Any]:
        return _plain(self._content_manifest())

    def assert_integrity(self) -> None:
        """复验帧契约和真实波形派生身份，不要求拒绝帧的声明 CRC 正确。"""

        if _clone_version(self.version) != self.version:
            raise AdmissionArtifactError("FRAME_INTEGRITY: VersionChain 身份失效")
        if _clone_stage_config(self.stage_config) != self.stage_config:
            raise AdmissionArtifactError("FRAME_INTEGRITY: StageConfig 身份失效")
        if not isinstance(self.labels, _MAPPING_PROXY_TYPE):
            raise AdmissionArtifactError("FRAME_INTEGRITY: labels 冻结身份失效")
        if _freeze_labels(self.labels) != self.labels:
            raise AdmissionArtifactError("FRAME_INTEGRITY: labels 规范身份失效")
        if not isinstance(self.wave_u16, tuple) or not self.wave_u16:
            raise AdmissionArtifactError("FRAME_INTEGRITY: wave_u16 冻结身份失效")
        _frame_record_from_snapshot(self)
        raw = _wave_bytes(self.wave_u16)
        digest, crc32, size = _identity(raw)
        if (
            digest != self.wave_sha256
            or crc32 != self.computed_wave_crc32
            or size != self.wave_size_bytes
        ):
            raise AdmissionArtifactError("FRAME_INTEGRITY: 波形内容身份失效")
        _require_u32("wave_crc32", self.wave_crc32)


def _frame_record_from_snapshot(frame: ArtifactFrame) -> FrameEnvelopeRecord:
    try:
        return FrameEnvelopeRecord(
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
            version=_clone_version(frame.version),
            stage_config=_clone_stage_config(frame.stage_config),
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
    except (TypeError, ValueError) as exc:
        raise AdmissionArtifactError(f"FRAME_INTEGRITY: {exc}") from exc


def _snapshot_frame(frame: object) -> ArtifactFrame:
    if not isinstance(frame, FrameEnvelopeRecord):
        raise AdmissionArtifactError("REAL_FRAME_REQUIRED: 槽位必须携带 FrameEnvelopeRecord")
    samples = tuple(frame.wave_u16)
    raw = _wave_bytes(samples)
    digest, crc32, size = _identity(raw)
    return ArtifactFrame(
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
        version=_clone_version(frame.version),
        stage_config=_clone_stage_config(frame.stage_config),
        forced_stage=frame.forced_stage,
        range_mode=frame.range_mode,
        target_mode=frame.target_mode,
        environment_mode=frame.environment_mode,
        waveform_semantics=frame.waveform_semantics,
        metadata_prefix_layout=frame.metadata_prefix_layout,
        actual_accumulation=frame.actual_accumulation,
        actual_frequency_hz=frame.actual_frequency_hz,
        actual_frequency_control_code=frame.actual_frequency_control_code,
        wave_u16=samples,
        wave_crc32=frame.wave_crc32,
        computed_wave_crc32=crc32,
        wave_sha256=digest,
        wave_size_bytes=size,
        acquisition_complete=frame.acquisition_complete,
        truth_mm=frame.truth_mm,
        reflectance_percent=frame.reflectance_percent,
        temperature_millic=frame.temperature_millic,
        labels=frame.labels,
        actual_ld_feedback_mv=frame.actual_ld_feedback_mv,
        actual_apd_feedback_mv=frame.actual_apd_feedback_mv,
        actual_window_bins=frame.actual_window_bins,
        actual_coordinate_offset_q16=frame.actual_coordinate_offset_q16,
        actual_delay_q16=frame.actual_delay_q16,
        acquisition_flags=frame.acquisition_flags,
    )


@dataclass(frozen=True, slots=True)
class ArtifactStageSlot:
    """保存 CAPTURED 与缺帧/保护状态，禁止只序列化成功帧掩盖组事实。"""

    stage_id: StageId
    status: SlotStatus
    frame: ArtifactFrame | None
    reason: str | None = None

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "stage_id", StageId(self.stage_id))
            object.__setattr__(self, "status", SlotStatus(self.status))
        except (TypeError, ValueError) as exc:
            raise AdmissionArtifactError(f"SLOT_INVALID: {exc}") from exc
        if self.reason is not None and not isinstance(self.reason, str):
            raise AdmissionArtifactError("SLOT_INVALID: reason 必须是字符串或 null")
        self.assert_integrity()

    def as_manifest(self) -> dict[str, Any]:
        return {
            "stage_id": int(self.stage_id),
            "status": self.status.value,
            "reason": self.reason,
            "frame": None if self.frame is None else self.frame.as_manifest(),
        }

    def assert_integrity(self) -> None:
        if self.status is SlotStatus.CAPTURED:
            if not isinstance(self.frame, ArtifactFrame):
                raise AdmissionArtifactError("SLOT_INVALID: CAPTURED 必须携带真实帧快照")
            self.frame.assert_integrity()
            if self.frame.stage_id is not self.stage_id:
                raise AdmissionArtifactError("SLOT_INVALID: 槽位与帧阶段不一致")
        elif self.frame is not None:
            raise AdmissionArtifactError("SLOT_INVALID: 非 CAPTURED 槽位不得携带波形")
        if self.status is SlotStatus.EXPECTED_BLOCKED and not self.reason:
            raise AdmissionArtifactError("SLOT_INVALID: EXPECTED_BLOCKED 必须保存原因")


def _snapshot_slot(slot: object) -> ArtifactStageSlot:
    if not isinstance(slot, StageSlot):
        raise AdmissionArtifactError("SLOT_INVALID: slots 只能包含 StageSlot")
    return ArtifactStageSlot(
        stage_id=slot.stage_id,
        status=slot.status,
        frame=None if slot.frame is None else _snapshot_frame(slot.frame),
        reason=slot.reason,
    )


@dataclass(frozen=True, slots=True)
class AcquisitionProfileSnapshot:
    """权威采集 Profile 的完整 canonical 内容，而不只是一个外来哈希串。"""

    content_sha256: str
    content_crc32: int
    content_size_bytes: int
    profile_version: int
    versions: ContractVersions
    content: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "content_sha256", _require_sha256("profile.content_sha256", self.content_sha256)
        )
        object.__setattr__(self, "versions", _clone_contract_versions(self.versions))
        object.__setattr__(self, "content", _freeze_json(self.content, "profile.content"))
        self.assert_integrity()

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(self.content)

    def as_manifest(self) -> dict[str, Any]:
        return {
            "content_sha256": self.content_sha256,
            "content_crc32": self.content_crc32,
            "content_size_bytes": self.content_size_bytes,
            "profile_version": self.profile_version,
            "versions": _versions_manifest(self.versions),
            "content": _plain(self.content),
        }

    def stage_config_manifest(self, stage_id: StageId) -> Mapping[str, Any]:
        stage_items = self.content.get("stage_configs")
        if not isinstance(stage_items, tuple):
            raise AdmissionArtifactError("PROFILE_INTEGRITY: stage_configs 冻结身份失效")
        matches = []
        for item in stage_items:
            if not isinstance(item, Mapping):
                raise AdmissionArtifactError("PROFILE_INTEGRITY: stage_configs 元素类型错误")
            config = item.get("stage_config")
            if isinstance(config, Mapping) and config.get("stage_id") == int(stage_id):
                matches.append(config)
        if len(matches) != 1:
            raise AdmissionArtifactError(
                f"PROFILE_INTEGRITY: Profile 必须唯一提供 S{int(stage_id)} StageConfig"
            )
        return matches[0]

    def assert_integrity(self) -> None:
        if not isinstance(self.content, _MAPPING_PROXY_TYPE):
            raise AdmissionArtifactError("PROFILE_INTEGRITY: content 冻结身份失效")
        _require_positive_u32("profile_version", self.profile_version)
        _require_u32("profile.content_crc32", self.content_crc32)
        _require_u32("profile.content_size_bytes", self.content_size_bytes)
        raw = self.canonical_bytes()
        digest, crc32, size = _identity(raw)
        if (
            digest != self.content_sha256
            or crc32 != self.content_crc32
            or size != self.content_size_bytes
        ):
            raise AdmissionArtifactError("PROFILE_INTEGRITY: canonical 内容身份失效")
        expected_keys = {
            "versions",
            "profile_version",
            "product_mode",
            "capability_mask",
            "stage_configs",
            "models",
            "global_blocks",
        }
        if set(self.content) != expected_keys:
            raise AdmissionArtifactError("PROFILE_INTEGRITY: Profile canonical 字段集合失效")
        if self.content.get("profile_version") != self.profile_version:
            raise AdmissionArtifactError("PROFILE_INTEGRITY: Profile 版本字段不一致")
        if _plain(self.content.get("versions")) != _versions_manifest(self.versions):
            raise AdmissionArtifactError("PROFILE_INTEGRITY: ContractVersions 内容不一致")
        for stage in StageId:
            self.stage_config_manifest(stage)


def _snapshot_profile(profile: object) -> AcquisitionProfileSnapshot:
    if not isinstance(profile, ProfileContent):
        raise AdmissionArtifactError("PROFILE_TYPE_MISMATCH: 必须提供权威 ProfileContent")
    try:
        profile.assert_integrity()
        raw = profile.canonical_bytes()
        content = json.loads(raw.decode("utf-8"))
    except (TypeError, ValueError, UnicodeError, json.JSONDecodeError) as exc:
        raise AdmissionArtifactError(f"PROFILE_INTEGRITY: {exc}") from exc
    snapshot = AcquisitionProfileSnapshot(
        content_sha256=profile.content_sha256,
        content_crc32=profile.content_crc32,
        content_size_bytes=profile.content_size_bytes,
        profile_version=profile.profile_version,
        versions=_clone_contract_versions(profile.versions),
        content=content,
    )
    if snapshot.canonical_bytes() != raw:
        raise AdmissionArtifactError("PROFILE_INTEGRITY: canonical Profile 无法无损冻结")
    return snapshot


def _normalize_issues(issues: object) -> tuple[AdmissionIssue, ...]:
    if isinstance(issues, (str, bytes, bytearray)):
        raise AdmissionArtifactError("REPORT_INVALID: issues 必须是 AdmissionIssue 序列")
    try:
        source = tuple(issues)  # type: ignore[arg-type]
    except TypeError as exc:
        raise AdmissionArtifactError("REPORT_INVALID: issues 必须是 AdmissionIssue 序列") from exc
    normalized: list[AdmissionIssue] = []
    for issue in source:
        if not isinstance(issue, AdmissionIssue):
            raise AdmissionArtifactError("REPORT_INVALID: issues 只能包含 AdmissionIssue")
        try:
            reason = AdmissionReason(issue.reason)
        except (TypeError, ValueError) as exc:
            raise AdmissionArtifactError(f"REPORT_INVALID: 非法 reason {issue.reason!r}") from exc
        normalized.append(
            AdmissionIssue(
                reason=reason,
                path=_require_text("issue.path", issue.path),
                detail=_require_text("issue.detail", issue.detail),
            )
        )
    return tuple(sorted(normalized, key=lambda item: (item.reason.value, item.path, item.detail)))


_REPORT_IDENTITY_KEYS = frozenset(
    (
        "experiment_id",
        "truth_group_id",
        "capture_ids",
        "capture_sequence",
        "repeat_id",
        "hardware_param_set_id",
        "profile_hash",
        "profile_version",
        "version",
    )
)


def _normalize_report_identity(identity: object) -> Mapping[str, Any]:
    if not isinstance(identity, Mapping):
        raise AdmissionArtifactError("REPORT_INVALID: identity 必须是映射")
    if set(identity) != _REPORT_IDENTITY_KEYS:
        raise AdmissionArtifactError("REPORT_INVALID: identity 字段集合不符合 AdmissionReport 契约")
    normalized: dict[str, Any] = {}
    for name in _REPORT_IDENTITY_KEYS - {"capture_sequence"}:
        value = identity[name]
        normalized[name] = _require_text(
            f"report.identity.{name}",
            value,
            allow_empty=name in {"capture_ids", "profile_version", "version"},
        )
    sequences = identity["capture_sequence"]
    if not isinstance(sequences, Mapping):
        raise AdmissionArtifactError("REPORT_INVALID: capture_sequence 必须是阶段映射")
    frozen_sequences: dict[str, tuple[int, ...]] = {}
    for stage_key, values in sequences.items():
        if isinstance(stage_key, bool) or not isinstance(stage_key, int):
            raise AdmissionArtifactError("REPORT_INVALID: capture_sequence 阶段键必须是整数")
        try:
            stage = StageId(stage_key)
        except ValueError as exc:
            raise AdmissionArtifactError("REPORT_INVALID: capture_sequence 含非法阶段") from exc
        if isinstance(values, (str, bytes, bytearray)):
            raise AdmissionArtifactError("REPORT_INVALID: capture_sequence 值必须是序列")
        try:
            sequence_values = tuple(values)
        except TypeError as exc:
            raise AdmissionArtifactError("REPORT_INVALID: capture_sequence 值必须是序列") from exc
        frozen_sequences[str(int(stage))] = tuple(
            _require_positive_u32("capture_sequence", value) for value in sequence_values
        )
    normalized["capture_sequence"] = MappingProxyType(dict(sorted(frozen_sequences.items())))
    return MappingProxyType(dict(sorted(normalized.items())))


def _report_facts(report: object) -> tuple[
    bool,
    DataGrade,
    AdmissionPurpose,
    str,
    tuple[AdmissionIssue, ...],
    Mapping[str, Any],
]:
    if not isinstance(report, AdmissionReport):
        raise AdmissionArtifactError("REPORT_TYPE_MISMATCH: report 必须是 AdmissionReport")
    if not isinstance(report.accepted, bool):
        raise AdmissionArtifactError("REPORT_INVALID: accepted 必须是 bool")
    try:
        grade = DataGrade(report.grade)
        purpose = AdmissionPurpose(report.purpose)
    except (TypeError, ValueError) as exc:
        raise AdmissionArtifactError(f"REPORT_INVALID: {exc}") from exc
    scope = _require_text("report.evidence_scope", report.evidence_scope)
    return (
        report.accepted,
        grade,
        purpose,
        scope,
        _normalize_issues(report.issues),
        _normalize_report_identity(report.identity),
    )


def _issue_manifest(issue: AdmissionIssue) -> dict[str, str]:
    return {
        "reason": issue.reason.value,
        "path": issue.path,
        "detail": issue.detail,
    }


def _bundle_from_snapshot(artifact: "AdmissionArtifact") -> FrameBundleRecord:
    slots: list[StageSlot] = []
    for snapshot in artifact.slots:
        snapshot.assert_integrity()
        frame = None if snapshot.frame is None else _frame_record_from_snapshot(snapshot.frame)
        try:
            slots.append(
                StageSlot(
                    stage_id=snapshot.stage_id,
                    status=snapshot.status,
                    frame=frame,
                    reason=snapshot.reason,
                )
            )
        except (TypeError, ValueError) as exc:
            raise AdmissionArtifactError(f"SLOT_INVALID: {exc}") from exc
    try:
        return FrameBundleRecord(
            schema_version=artifact.bundle_schema_version,
            experiment_id=artifact.experiment_id,
            truth_group_id=artifact.truth_group_id,
            repeat_id=artifact.repeat_id,
            dataset_role=artifact.dataset_role,
            hardware_param_set_id=artifact.hardware_param_set_id,
            profile_hash=artifact.profile_hash,
            bundle_status=artifact.bundle_status,
            slots=tuple(slots),
            abort_reason=artifact.abort_reason,
        )
    except (TypeError, ValueError) as exc:
        raise AdmissionArtifactError(f"BUNDLE_INTEGRITY: {exc}") from exc


def _validate_profile_binding(
    bundle: FrameBundleRecord,
    profile: AcquisitionProfileSnapshot,
) -> None:
    profile.assert_integrity()
    if bundle.profile_hash != profile.content_sha256:
        raise AdmissionArtifactError(
            "PROFILE_HASH_MISMATCH: Bundle profile_hash 未绑定权威 ProfileContent"
        )
    for slot in bundle.slots:
        frame = slot.frame
        if frame is None:
            continue
        if frame.profile_hash != profile.content_sha256:
            raise AdmissionArtifactError(
                f"PROFILE_HASH_MISMATCH: S{int(slot.stage_id)} 帧未绑定权威 ProfileContent"
            )
        if frame.stage_config.profile_version != profile.profile_version:
            raise AdmissionArtifactError(
                f"PROFILE_VERSION_MISMATCH: S{int(slot.stage_id)} 采集版本与 ProfileContent 不一致"
            )
        expected = _plain(profile.stage_config_manifest(slot.stage_id))
        actual = _stage_config_manifest(frame.stage_config)
        if actual != expected:
            raise AdmissionArtifactError(
                f"STAGE_CONFIG_MISMATCH: S{int(slot.stage_id)} 现场配置与权威 ProfileContent 不一致"
            )


def _common_version(frames: tuple[ArtifactFrame, ...]) -> VersionChain | None:
    if not frames:
        return None
    first = frames[0].version
    if any(frame.version != first for frame in frames[1:]):
        return None
    return _clone_version(first)


@dataclass(frozen=True, slots=True, init=False)
class AdmissionArtifact:
    """从真实准入输入构造的自包含证据；不提供任意字段构造入口。"""

    schema_version: int
    bundle_schema_version: int
    purpose: AdmissionPurpose
    accepted: bool
    grade: DataGrade
    evidence_scope: str
    issues: tuple[AdmissionIssue, ...]
    report_identity: Mapping[str, Any]
    experiment_id: str
    truth_group_id: str
    repeat_id: str
    dataset_role: DatasetRole
    bundle_status: BundleStatus
    hardware_param_set_id: str
    profile_hash: str
    profile_version: int
    abort_reason: str | None
    version_chain: VersionChain | None
    acquisition_profile: AcquisitionProfileSnapshot
    slots: tuple[ArtifactStageSlot, ...]
    canonical_sha256: str = field(init=False)
    canonical_crc32: int = field(init=False)
    canonical_size_bytes: int = field(init=False)

    def __init__(self, *args: object, **kwargs: object) -> None:
        """禁止绕过权威准入直接构造证据制品。"""

        del args, kwargs
        raise AdmissionArtifactError(
            "DIRECT_CONSTRUCTION_FORBIDDEN: 请使用 build_admission_artifact 或 "
            "admit_and_build_admission_artifact"
        )

    @property
    def frames(self) -> tuple[ArtifactFrame, ...]:
        return tuple(slot.frame for slot in self.slots if slot.frame is not None)

    @property
    def capture_ids(self) -> tuple[str, ...]:
        return tuple(frame.capture_id for frame in self.frames)

    @property
    def sha256(self) -> str:
        return self.canonical_sha256

    @property
    def crc32(self) -> int:
        return self.canonical_crc32

    @property
    def size_bytes(self) -> int:
        return self.canonical_size_bytes

    @property
    def artifact_id(self) -> str:
        return self.canonical_sha256

    def _content_manifest(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "bundle_schema_version": self.bundle_schema_version,
            "purpose": self.purpose.value,
            "admission": {
                "accepted": self.accepted,
                "grade": self.grade.value,
                "evidence_scope": self.evidence_scope,
                "issues": tuple(_issue_manifest(issue) for issue in self.issues),
                "identity": self.report_identity,
            },
            "group_identity": {
                "experiment_id": self.experiment_id,
                "truth_group_id": self.truth_group_id,
                "repeat_id": self.repeat_id,
                "dataset_role": self.dataset_role.value,
                "bundle_status": self.bundle_status.value,
                "hardware_param_set_id": self.hardware_param_set_id,
                "profile_hash": self.profile_hash,
                "profile_version": self.profile_version,
                "abort_reason": self.abort_reason,
            },
            "version_chain": (
                None if self.version_chain is None else _version_manifest(self.version_chain)
            ),
            "acquisition_profile": self.acquisition_profile.as_manifest(),
            "slots": tuple(slot.as_manifest() for slot in self.slots),
        }

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(self._content_manifest())

    def canonical_json(self) -> str:
        return self.canonical_bytes().decode("utf-8")

    def as_manifest(self) -> dict[str, Any]:
        return {
            **_plain(self._content_manifest()),
            "canonical_sha256": self.canonical_sha256,
            "canonical_crc32": self.canonical_crc32,
            "canonical_size_bytes": self.canonical_size_bytes,
        }

    def to_dict(self) -> dict[str, Any]:
        return self.as_manifest()

    def _assert_integrity(self, *, revalidate_admission: bool) -> None:
        """校验冻结内容；按信任边界决定是否重新执行权威准入。"""

        if self.schema_version != ADMISSION_ARTIFACT_SCHEMA_VERSION:
            raise AdmissionArtifactError("ARTIFACT_INTEGRITY: schema_version 失效")
        try:
            purpose = AdmissionPurpose(self.purpose)
            grade = DataGrade(self.grade)
            dataset_role = DatasetRole(self.dataset_role)
            bundle_status = BundleStatus(self.bundle_status)
        except (TypeError, ValueError) as exc:
            raise AdmissionArtifactError(f"ARTIFACT_INTEGRITY: 枚举身份失效: {exc}") from exc
        if purpose is not self.purpose or grade is not self.grade:
            raise AdmissionArtifactError("ARTIFACT_INTEGRITY: 准入枚举类型失效")
        if dataset_role is not self.dataset_role or bundle_status is not self.bundle_status:
            raise AdmissionArtifactError("ARTIFACT_INTEGRITY: 组枚举类型失效")
        if not isinstance(self.accepted, bool):
            raise AdmissionArtifactError("ARTIFACT_INTEGRITY: accepted 类型失效")
        _require_text("evidence_scope", self.evidence_scope)
        _require_sha256("hardware_param_set_id", self.hardware_param_set_id)
        if _require_sha256("profile_hash", self.profile_hash) != self.profile_hash:
            raise AdmissionArtifactError("ARTIFACT_INTEGRITY: profile_hash 规范身份失效")
        _require_positive_u32("profile_version", self.profile_version)
        if self.abort_reason is not None and not isinstance(self.abort_reason, str):
            raise AdmissionArtifactError("ARTIFACT_INTEGRITY: abort_reason 类型失效")
        if not isinstance(self.slots, tuple) or not self.frames:
            raise AdmissionArtifactError("ARTIFACT_INTEGRITY: 真实帧或槽位冻结身份失效")
        if len({slot.stage_id for slot in self.slots}) != len(self.slots):
            raise AdmissionArtifactError("ARTIFACT_INTEGRITY: 阶段槽位重复")
        if tuple(sorted(self.slots, key=lambda item: int(item.stage_id))) != self.slots:
            raise AdmissionArtifactError("ARTIFACT_INTEGRITY: 槽位排序失效")
        for slot in self.slots:
            if not isinstance(slot, ArtifactStageSlot):
                raise AdmissionArtifactError("ARTIFACT_INTEGRITY: slot 类型失效")
            slot.assert_integrity()

        if not isinstance(self.acquisition_profile, AcquisitionProfileSnapshot):
            raise AdmissionArtifactError("ARTIFACT_INTEGRITY: acquisition_profile 类型失效")
        self.acquisition_profile.assert_integrity()
        if (
            self.profile_hash != self.acquisition_profile.content_sha256
            or self.profile_version != self.acquisition_profile.profile_version
        ):
            raise AdmissionArtifactError("ARTIFACT_INTEGRITY: Profile 顶层身份失效")

        if not isinstance(self.issues, tuple):
            raise AdmissionArtifactError("ARTIFACT_INTEGRITY: issues 冻结身份失效")
        if _normalize_issues(self.issues) != self.issues:
            raise AdmissionArtifactError("ARTIFACT_INTEGRITY: issues 排序或内容身份失效")
        if not isinstance(self.report_identity, _MAPPING_PROXY_TYPE):
            raise AdmissionArtifactError("ARTIFACT_INTEGRITY: report_identity 冻结身份失效")
        normalized_identity = _normalize_report_identity(_restore_report_identity(self.report_identity))
        if normalized_identity != self.report_identity:
            raise AdmissionArtifactError("ARTIFACT_INTEGRITY: report_identity 内容失效")

        bundle = _bundle_from_snapshot(self)
        _validate_profile_binding(bundle, self.acquisition_profile)
        actual = (
            self.accepted,
            grade,
            purpose,
            self.evidence_scope,
            self.issues,
            self.report_identity,
        )
        if revalidate_admission:
            expected = _report_facts(admit_bundle(bundle, purpose))
            if actual != expected:
                raise AdmissionArtifactError("ARTIFACT_INTEGRITY: 准入报告事实失效")

        synthetic = dataset_role is DatasetRole.SYNTHETIC or any(
            frame.source_kind is SourceKind.SYNTHETIC for frame in self.frames
        )
        if synthetic and self.evidence_scope != "CONTROL_AND_INTERFACE_ONLY":
            raise AdmissionArtifactError("SYNTHETIC_SCOPE_INVALID: 合成数据只能证明控制和接口")
        expected_version = _common_version(self.frames)
        if expected_version != self.version_chain:
            raise AdmissionArtifactError("ARTIFACT_INTEGRITY: 公共 VersionChain 身份失效")

        digest, crc32, size = _identity(self.canonical_bytes())
        if (
            digest != self.canonical_sha256
            or crc32 != self.canonical_crc32
            or size != self.canonical_size_bytes
        ):
            raise AdmissionArtifactError("ARTIFACT_INTEGRITY: canonical 内容身份失效")

    def assert_content_integrity(self) -> None:
        """只校验冻结内容；签发事务内不得因此重复执行权威准入。"""

        self._assert_integrity(revalidate_admission=False)

    def assert_integrity(self) -> None:
        """回放等新信任边界重新准入，并校验全部冻结内容身份。"""

        self._assert_integrity(revalidate_admission=True)

    def verify_identity(
        self,
        sha256: object,
        crc32: object,
        size_bytes: object | None = None,
    ) -> None:
        self.assert_integrity()
        if _require_sha256("expected_artifact_sha256", sha256) != self.canonical_sha256:
            raise AdmissionArtifactError("SHA256_MISMATCH: AdmissionArtifact SHA-256 不匹配")
        if _require_u32("expected_artifact_crc32", crc32) != self.canonical_crc32:
            raise AdmissionArtifactError("CRC32_MISMATCH: AdmissionArtifact CRC32 不匹配")
        if size_bytes is not None:
            if _require_u32("expected_artifact_size_bytes", size_bytes) != self.canonical_size_bytes:
                raise AdmissionArtifactError("SIZE_MISMATCH: AdmissionArtifact size 不匹配")


@dataclass(frozen=True, slots=True)
class _TemporaryArtifactView:
    """在正式制品生成前用深拷贝帧重建一次 Bundle 契约。"""

    bundle: FrameBundleRecord
    slots: tuple[ArtifactStageSlot, ...]

    def to_bundle(self) -> FrameBundleRecord:
        reconstructed_slots = tuple(
            StageSlot(
                stage_id=slot.stage_id,
                status=slot.status,
                frame=None if slot.frame is None else _frame_record_from_snapshot(slot.frame),
                reason=slot.reason,
            )
            for slot in self.slots
        )
        try:
            return FrameBundleRecord(
                schema_version=self.bundle.schema_version,
                experiment_id=self.bundle.experiment_id,
                truth_group_id=self.bundle.truth_group_id,
                repeat_id=self.bundle.repeat_id,
                dataset_role=self.bundle.dataset_role,
                hardware_param_set_id=self.bundle.hardware_param_set_id,
                profile_hash=self.bundle.profile_hash,
                bundle_status=self.bundle.bundle_status,
                slots=reconstructed_slots,
                abort_reason=self.bundle.abort_reason,
            )
        except (TypeError, ValueError) as exc:
            raise AdmissionArtifactError(f"BUNDLE_INTEGRITY: {exc}") from exc


def _restore_report_identity(identity: Mapping[str, Any]) -> Mapping[str, Any]:
    """把制品中的字符串阶段键恢复成 AdmissionReport 的整数阶段键。"""

    restored = dict(identity)
    sequences = identity.get("capture_sequence")
    if not isinstance(sequences, Mapping):
        raise AdmissionArtifactError("REPORT_INVALID: capture_sequence 冻结身份失效")
    restored["capture_sequence"] = {int(key): tuple(value) for key, value in sequences.items()}
    return restored


def build_admission_artifact(
    bundle: FrameBundleRecord,
    purpose: AdmissionPurpose,
    acquisition_profile: ProfileContent | None = None,
    *,
    profile: ProfileContent | None = None,
) -> AdmissionArtifact:
    """执行一次权威准入并签发 accepted 制品；拒绝时显式失败。"""

    if acquisition_profile is not None and profile is not None:
        raise AdmissionArtifactError(
            "PROFILE_ARGUMENT_AMBIGUOUS: acquisition_profile 与 profile 不能同时提供"
        )
    selected_profile = acquisition_profile if acquisition_profile is not None else profile
    if selected_profile is not None and not isinstance(selected_profile, ProfileContent):
        raise AdmissionArtifactError(
            "PROFILE_TYPE_MISMATCH: 必须提供权威 ProfileContent；外部 "
            "AdmissionReport、receipt 或 token 不能作为签发凭据"
        )
    report, artifact = admit_and_build_admission_artifact(
        bundle, purpose, selected_profile
    )
    if artifact is None:
        reasons = ",".join(issue.reason.value for issue in report.issues) or "UNKNOWN"
        details = " | ".join(issue.detail for issue in report.issues if issue.detail)
        suffix = f": {details}" if details else ""
        raise AdmissionArtifactError(
            f"ADMISSION_REJECTED: {report.purpose.value} 数据未通过准入: "
            f"{reasons}{suffix}"
        )
    return artifact


def admit_and_build_admission_artifact(
    bundle: FrameBundleRecord,
    purpose: AdmissionPurpose,
    acquisition_profile: ProfileContent | None,
) -> tuple[AdmissionReport, AdmissionArtifact | None]:
    """执行一次权威准入；Profile 门失败时只返回拒绝报告。"""

    if not isinstance(bundle, FrameBundleRecord):
        raise AdmissionArtifactError("BUNDLE_TYPE_MISMATCH: bundle 必须是 FrameBundleRecord")
    try:
        actual_purpose = AdmissionPurpose(purpose)
    except (TypeError, ValueError) as exc:
        raise AdmissionArtifactError(f"PURPOSE_INVALID: {purpose!r}") from exc
    if acquisition_profile is not None and not isinstance(
        acquisition_profile, ProfileContent
    ):
        raise AdmissionArtifactError(
            "PROFILE_TYPE_MISMATCH: 必须提供权威 ProfileContent；外部 "
            "AdmissionReport、receipt 或 token 不能作为签发凭据"
        )

    slots = tuple(_snapshot_slot(slot) for slot in bundle.slots)
    temporary = _TemporaryArtifactView(bundle=bundle, slots=slots).to_bundle()
    source_identity_before = hashlib.sha256(
        _canonical_bytes(_plain(temporary))
    ).hexdigest().upper()
    report = admit_bundle(temporary, actual_purpose)
    source_identity_after = hashlib.sha256(
        _canonical_bytes(_plain(temporary))
    ).hexdigest().upper()
    if source_identity_after != source_identity_before:
        raise AdmissionArtifactError(
            "SOURCE_IDENTITY_MUTATED: admit_bundle 调用期间输入被修改"
        )
    if not report.accepted:
        return report, None

    try:
        profile_snapshot = _snapshot_profile(acquisition_profile)
        _validate_profile_binding(temporary, profile_snapshot)
    except AdmissionArtifactError as exc:
        code = str(exc).split(":", 1)[0]
        reason = {
            "PROFILE_VERSION_MISMATCH": AdmissionReason.PROFILE_VERSION_MISMATCH,
            "STAGE_CONFIG_MISMATCH": AdmissionReason.CONFIG_MISMATCH,
        }.get(code, AdmissionReason.PROFILE_MISMATCH)
        rejected = AdmissionReport(
            accepted=False,
            grade=DataGrade.REJECTED,
            purpose=report.purpose,
            issues=(
                AdmissionIssue(
                    reason=reason,
                    path="acquisition_profile",
                    detail=str(exc),
                ),
            ),
            identity=report.identity,
            evidence_scope=report.evidence_scope,
        )
        return rejected, None

    accepted, grade, _, scope, issues, identity = _report_facts(report)
    if not accepted:
        raise AdmissionArtifactError(
            "INTERNAL_ADMISSION_STATE_INVALID: rejected 报告不得进入签发分支"
        )
    frames = tuple(slot.frame for slot in slots if slot.frame is not None)
    if not frames:
        raise AdmissionArtifactError(
            "REAL_FRAME_REQUIRED: AdmissionArtifact 至少绑定一帧真实内容"
        )

    # 直接构造入口永久关闭；只有本函数完成一次准入和 Profile 门后才分配实例。
    artifact = object.__new__(AdmissionArtifact)
    object.__setattr__(artifact, "schema_version", ADMISSION_ARTIFACT_SCHEMA_VERSION)
    object.__setattr__(artifact, "bundle_schema_version", temporary.schema_version)
    object.__setattr__(artifact, "purpose", actual_purpose)
    object.__setattr__(artifact, "accepted", True)
    object.__setattr__(artifact, "grade", grade)
    object.__setattr__(artifact, "evidence_scope", scope)
    object.__setattr__(artifact, "issues", issues)
    object.__setattr__(artifact, "report_identity", identity)
    object.__setattr__(artifact, "experiment_id", temporary.experiment_id)
    object.__setattr__(artifact, "truth_group_id", temporary.truth_group_id)
    object.__setattr__(artifact, "repeat_id", temporary.repeat_id)
    object.__setattr__(artifact, "dataset_role", temporary.dataset_role)
    object.__setattr__(artifact, "bundle_status", temporary.bundle_status)
    object.__setattr__(artifact, "hardware_param_set_id", temporary.hardware_param_set_id)
    object.__setattr__(artifact, "profile_hash", profile_snapshot.content_sha256)
    object.__setattr__(artifact, "profile_version", profile_snapshot.profile_version)
    object.__setattr__(artifact, "abort_reason", temporary.abort_reason)
    object.__setattr__(artifact, "version_chain", _common_version(frames))
    object.__setattr__(artifact, "acquisition_profile", profile_snapshot)
    object.__setattr__(artifact, "slots", slots)
    digest, crc32, size = _identity(artifact.canonical_bytes())
    object.__setattr__(artifact, "canonical_sha256", digest)
    object.__setattr__(artifact, "canonical_crc32", crc32)
    object.__setattr__(artifact, "canonical_size_bytes", size)
    artifact.assert_content_integrity()
    return report, artifact


__all__ = [
    "ADMISSION_ARTIFACT_SCHEMA_VERSION",
    "WAVE_SAMPLE_ENCODING",
    "COORDINATE_CONTRACT",
    "AdmissionArtifactError",
    "ArtifactFrame",
    "ArtifactStageSlot",
    "AcquisitionProfileSnapshot",
    "AdmissionArtifact",
    "build_admission_artifact",
    "admit_and_build_admission_artifact",
]
