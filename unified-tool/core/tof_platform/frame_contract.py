"""统一 ToF 采集帧与三段事务的不可变宿主契约。

这里保存上位机采集或导入时的显式事实，不找峰、不判真、不计算距离，也不
根据波形数值猜测累加语义。真正送入公共 C 前仍必须经过数据准入和 ABI 12
数据库适配器/Canonicalizer。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, IntEnum
from types import MappingProxyType
from typing import Mapping


MAX_WAVE_SAMPLES = 2700
FRAME_SCHEMA_VERSION = 2


class ContractError(ValueError):
    """采集事实本身无法按当前契约解释。"""


class DatasetRole(str, Enum):
    """数据用途必须在采集计划阶段冻结，禁止采后随机拆分。"""

    TRAIN = "TRAIN"
    VALIDATE = "VALIDATE"
    FINAL_TEST = "FINAL_TEST"
    DIAGNOSTIC = "DIAGNOSTIC"
    SYNTHETIC = "SYNTHETIC"


class SourceKind(str, Enum):
    """来源只影响准入证据，不允许选择另一套测距算法。"""

    SLIPWAY_LIVE = "SLIPWAY_LIVE"
    DEVICE_FIELD = "DEVICE_FIELD"
    DB_IMPORT = "DB_IMPORT"
    WAVE_FIXTURE = "WAVE_FIXTURE"
    SYNTHETIC = "SYNTHETIC"


class WaveformSemantics(str, Enum):
    """波形数值的物理尺度；UNKNOWN 只能进入拒绝报告。"""

    RAW_SUM = "RAW_SUM"
    PER_SHOT_AVERAGE = "PER_SHOT_AVERAGE"
    FPGA_SNAPSHOT = "FPGA_SNAPSHOT"
    UNKNOWN = "UNKNOWN"


class MetadataPrefixLayout(str, Enum):
    """源波形前缀必须由协议声明，不能比较前两个数值后猜测。"""

    NONE = "NONE"
    FREQ_CONTROL_AND_ACCUMULATION = "FREQ_CONTROL_AND_ACCUMULATION"
    UNKNOWN = "UNKNOWN"


class SlotStatus(str, Enum):
    """三段槽位状态区分真实缺帧和按设计不应采集。"""

    CAPTURED = "CAPTURED"
    EXPECTED_BLOCKED = "EXPECTED_BLOCKED"
    NOT_REQUIRED = "NOT_REQUIRED"
    CAPTURE_FAILED = "CAPTURE_FAILED"
    CONFIG_MISMATCH = "CONFIG_MISMATCH"


class BundleStatus(str, Enum):
    """只有 COMMITTED 事务可进入正式递归回放。"""

    COMMITTED = "COMMITTED"
    INCOMPLETE = "INCOMPLETE"
    ABORTED = "ABORTED"


class StageId(IntEnum):
    """阶段仅表示资源档位，不表示真值距离区间。"""

    S0 = 0
    S1 = 1
    S2 = 2


def _require_text(name: str, value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractError(f"{name} 不能为空")
    return value.strip()


def _require_hash(name: str, value: str) -> str:
    normalized = _require_text(name, value).upper()
    if len(normalized) != 64 or any(ch not in "0123456789ABCDEF" for ch in normalized):
        raise ContractError(f"{name} 必须是 64 位十六进制 SHA-256")
    if set(normalized) == {"0"}:
        raise ContractError(f"{name} 不能为全零身份")
    return normalized


@dataclass(frozen=True)
class VersionChain:
    """同一版本字符串但构建不同的帧仍必须保持隔离。"""

    device_model: str
    mcu_uid: str
    hardware_version: str
    mcu_firmware_version: str
    fpga_version: str
    protocol_version: str
    host_version: str
    public_c_version: str
    build_hash: str

    def __post_init__(self) -> None:
        for field_name in (
            "device_model",
            "mcu_uid",
            "hardware_version",
            "mcu_firmware_version",
            "fpga_version",
            "protocol_version",
            "host_version",
            "public_c_version",
        ):
            object.__setattr__(self, field_name, _require_text(field_name, getattr(self, field_name)))
        object.__setattr__(self, "build_hash", _require_hash("build_hash", self.build_hash))


@dataclass(frozen=True)
class StageConfigRecord:
    """会改变波形或物理坐标的阶段现场，单位全部写入字段名。"""

    stage_id: StageId
    stage_config_hash: str
    profile_version: int
    tuning_mode: str
    frequency_low_hz: int | None
    frequency_high_hz: int | None
    frequency_set_hz: int | None
    frequency_set_control_code: int | None
    ld_setpoint_mv: int
    apd_setpoint_mv: int
    tx_pulse_width_code: int
    accumulation_budget: int
    wave_sample_count: int
    sample_window_start_bins: int
    physical_bin_offset_q16: int
    delay_q16_bins: int
    sample_period_ps: int
    frequency_low_control_code: int
    frequency_high_control_code: int
    accumulation_lower: int
    threshold_judge_count: int
    pre_threshold_code: int
    stream_segment_accumulation: int
    stream_segment_count: int
    ld_applied_code: int
    apd_applied_code: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "stage_id", StageId(self.stage_id))
        object.__setattr__(self, "stage_config_hash", _require_hash("stage_config_hash", self.stage_config_hash))
        if (
            isinstance(self.profile_version, bool)
            or not isinstance(self.profile_version, int)
            or not 1 <= self.profile_version <= 0xFFFFFFFF
        ):
            raise ContractError("profile_version 必须位于 1..U32_MAX")
        object.__setattr__(self, "tuning_mode", _require_text("tuning_mode", self.tuning_mode))
        if not 1 <= self.wave_sample_count <= MAX_WAVE_SAMPLES:
            raise ContractError("wave_sample_count 必须位于 1..2700")
        if self.accumulation_budget <= 0 or self.sample_period_ps <= 0:
            raise ContractError("累加预算和采样周期必须大于零")
        if self.ld_setpoint_mv < 0 or self.apd_setpoint_mv < 0:
            raise ContractError("LD/APD 电压不能为负数")
        for field_name in ("frequency_low_hz", "frequency_high_hz", "frequency_set_hz"):
            value = getattr(self, field_name)
            if value is not None and value <= 0:
                raise ContractError(f"{field_name} 有效时必须大于零")
        if self.frequency_set_control_code is not None and not 0 <= self.frequency_set_control_code <= 0xFFFF:
            raise ContractError("frequency_set_control_code 必须位于 U16 范围")
        register_fields = (
            "frequency_low_control_code",
            "frequency_high_control_code",
            "accumulation_lower",
            "threshold_judge_count",
            "pre_threshold_code",
            "stream_segment_accumulation",
            "stream_segment_count",
            "ld_applied_code",
            "apd_applied_code",
        )
        for field_name in register_fields:
            value = getattr(self, field_name)
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFF:
                raise ContractError(f"{field_name} 必须位于 U16 范围")
        if self.accumulation_lower > self.accumulation_budget:
            raise ContractError("accumulation_lower 不得超过 accumulation_budget")
        if bool(self.stream_segment_accumulation) != bool(self.stream_segment_count):
            raise ContractError("B2/B3 必须同时为零或同时有效")
        control_valid = self.frequency_set_control_code is not None
        if control_valid:
            if not (
                self.frequency_low_control_code < self.frequency_high_control_code
                and self.frequency_low_control_code
                <= self.frequency_set_control_code
                <= self.frequency_high_control_code
            ):
                raise ContractError("A3 设置码必须位于 AD/AC 控制码闭区间")
        elif self.frequency_low_control_code or self.frequency_high_control_code:
            raise ContractError("控制码轴关闭时 AD/AC 必须为零")


@dataclass(frozen=True)
class FrameEnvelopeRecord:
    """一次不可变单阶段采集及其完整来源证据。"""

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
    acquisition_complete: bool
    truth_mm: int | None
    reflectance_percent: float | None
    temperature_millic: int | None
    labels: Mapping[str, str]
    # 下列字段只能来自本帧采集反馈。旧记录允许缺失，但不得由 Profile 设定值补齐。
    actual_ld_feedback_mv: int | None = None
    actual_apd_feedback_mv: int | None = None
    actual_window_bins: int | None = None
    actual_coordinate_offset_q16: int | None = None
    actual_delay_q16: int | None = None
    acquisition_flags: int | None = None

    def __post_init__(self) -> None:
        if self.schema_version != FRAME_SCHEMA_VERSION:
            raise ContractError(f"Frame schema 必须为 {FRAME_SCHEMA_VERSION}")
        for field_name in ("experiment_id", "recipe_id", "truth_group_id", "capture_id", "repeat_id"):
            object.__setattr__(self, field_name, _require_text(field_name, getattr(self, field_name)))
        if (
            isinstance(self.capture_sequence, bool)
            or not isinstance(self.capture_sequence, int)
            or not 1 <= self.capture_sequence <= 0xFFFFFFFF
        ):
            raise ContractError("capture_sequence 必须位于 1..U32_MAX")
        object.__setattr__(self, "hardware_param_set_id", _require_hash("hardware_param_set_id", self.hardware_param_set_id))
        object.__setattr__(self, "profile_hash", _require_hash("profile_hash", self.profile_hash))
        object.__setattr__(self, "dataset_role", DatasetRole(self.dataset_role))
        object.__setattr__(self, "source_kind", SourceKind(self.source_kind))
        object.__setattr__(self, "waveform_semantics", WaveformSemantics(self.waveform_semantics))
        object.__setattr__(self, "metadata_prefix_layout", MetadataPrefixLayout(self.metadata_prefix_layout))
        for field_name in ("range_mode", "target_mode", "environment_mode"):
            object.__setattr__(self, field_name, _require_text(field_name, getattr(self, field_name)))
        samples = tuple(self.wave_u16)
        if not 1 <= len(samples) <= MAX_WAVE_SAMPLES:
            raise ContractError("wave_u16 点数必须位于 1..2700")
        if any(not isinstance(value, int) or not 0 <= value <= 0xFFFF for value in samples):
            raise ContractError("wave_u16 只能包含 U16")
        if len(samples) != self.stage_config.wave_sample_count:
            raise ContractError("波形点数与 StageConfig 不一致")
        if self.actual_accumulation <= 0:
            raise ContractError("actual_accumulation 必须大于零")
        if not 0 <= self.wave_crc32 <= 0xFFFFFFFF:
            raise ContractError("wave_crc32 必须位于 U32 范围")
        if self.actual_frequency_hz is not None and self.actual_frequency_hz <= 0:
            raise ContractError("actual_frequency_hz 有效时必须大于零")
        if self.actual_frequency_control_code is not None and not 0 <= self.actual_frequency_control_code <= 0xFFFF:
            raise ContractError("actual_frequency_control_code 必须位于 U16 范围")
        for field_name in ("actual_ld_feedback_mv", "actual_apd_feedback_mv", "acquisition_flags"):
            value = getattr(self, field_name)
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not 0 <= value <= 0xFFFFFFFF
            ):
                raise ContractError(f"{field_name} 有效时必须位于 U32 范围")
        for field_name in (
            "actual_window_bins",
            "actual_coordinate_offset_q16",
            "actual_delay_q16",
        ):
            value = getattr(self, field_name)
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not -(1 << 31) <= value < (1 << 31)
            ):
                raise ContractError(f"{field_name} 有效时必须位于 I32 范围")
        object.__setattr__(self, "wave_u16", samples)
        object.__setattr__(self, "labels", MappingProxyType(dict(self.labels)))


@dataclass(frozen=True)
class StageSlot:
    """阶段槽位不会用空波形冒充 EXPECTED_BLOCKED。"""

    stage_id: StageId
    status: SlotStatus
    frame: FrameEnvelopeRecord | None
    reason: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "stage_id", StageId(self.stage_id))
        object.__setattr__(self, "status", SlotStatus(self.status))
        if self.status is SlotStatus.CAPTURED:
            if self.frame is None or self.frame.stage_config.stage_id is not self.stage_id:
                raise ContractError("CAPTURED 槽位必须携带同阶段 FrameEnvelope")
        elif self.frame is not None:
            raise ContractError("非 CAPTURED 槽位不得携带伪波形")
        if self.status is SlotStatus.EXPECTED_BLOCKED and not self.reason:
            raise ContractError("EXPECTED_BLOCKED 必须给出保护原因")


@dataclass(frozen=True)
class FrameBundleRecord:
    """同一真值、重复号和硬件工作点下的原子三段事务。"""

    schema_version: int
    experiment_id: str
    truth_group_id: str
    repeat_id: str
    dataset_role: DatasetRole
    hardware_param_set_id: str
    profile_hash: str
    bundle_status: BundleStatus
    slots: tuple[StageSlot, ...]
    abort_reason: str | None = None

    def __post_init__(self) -> None:
        if self.schema_version != FRAME_SCHEMA_VERSION:
            raise ContractError(f"Bundle schema 必须为 {FRAME_SCHEMA_VERSION}")
        for field_name in ("experiment_id", "truth_group_id", "repeat_id"):
            object.__setattr__(self, field_name, _require_text(field_name, getattr(self, field_name)))
        object.__setattr__(self, "dataset_role", DatasetRole(self.dataset_role))
        object.__setattr__(self, "hardware_param_set_id", _require_hash("hardware_param_set_id", self.hardware_param_set_id))
        object.__setattr__(self, "profile_hash", _require_hash("profile_hash", self.profile_hash))
        object.__setattr__(self, "bundle_status", BundleStatus(self.bundle_status))
        slots = tuple(self.slots)
        if len({slot.stage_id for slot in slots}) != len(slots):
            raise ContractError("同一 FrameBundle 不得出现重复阶段槽位")
        if any(slots[index].stage_id >= slots[index + 1].stage_id for index in range(len(slots) - 1)):
            raise ContractError("阶段槽位必须按 S0、S1、S2 严格排序")
        object.__setattr__(self, "slots", slots)

    def slot_map(self) -> Mapping[StageId, StageSlot]:
        return MappingProxyType({slot.stage_id: slot for slot in self.slots})
