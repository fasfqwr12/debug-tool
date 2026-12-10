"""把权威 ProfileContent 严格物化为当前公共 C 运行时 Profile。

持久化 Profile 使用 canonical JSON 和内容摘要；运行时 Profile 含进程内指针，
只能作为当前回放/控制器会话的只读运行图。本模块逐字段解释已冻结 section，
拒绝缺块、未知字段和隐藏默认值，并由 Handle 持有全部 ctypes 载荷生命周期。
"""

from __future__ import annotations

import ctypes
import threading
import zlib
from contextlib import contextmanager
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from . import abi12
from .frame_contract import StageId
from .profile_binding import (
    ProfileBindingError,
    runtime_profile_graph_sha256 as _runtime_profile_graph_sha256,
)
from .profile_contract import (
    KNOWN_FEATURE_MASK,
    CanonicalBlock,
    ModelBinding,
    ProductMode,
    ProfileContent,
    ProfileContractError,
    SignalClass,
    StageProfileConfig,
    stage_config_canonical_sha256,
)


SECTION_STAGE_RUNTIME = "STAGE_RUNTIME"
SECTION_NEAR_FIELD = "NEAR_FIELD"
SECTION_STAGE_POLICY = "STAGE_POLICY"
SECTION_SIGNAL_JUDGE = "SIGNAL_JUDGE"
SECTION_ACCUMULATION = "ACCUMULATION"
SECTION_REFINE = "REFINE"
SECTION_ENVIRONMENT = "ENVIRONMENT"
SECTION_STAGE_FEATURES = "STAGE_FEATURES"
SECTION_WAVE_PROCESS = "WAVE_PROCESS"
SECTION_COMPENSATION = "COMPENSATION"
SECTION_LEGACY_I2_DISTANCE = "LEGACY_I2_DISTANCE"
SECTION_PUBLIC_I2_DISTANCE_V1 = "PUBLIC_I2_DISTANCE_V1"
SECTION_J58_V2_ENERGY6XFIT = "J58_V2_ENERGY6XFIT"

STAGE_SECTION_IDS = frozenset(
    {
        SECTION_STAGE_RUNTIME,
        SECTION_NEAR_FIELD,
        SECTION_STAGE_POLICY,
        SECTION_SIGNAL_JUDGE,
        SECTION_ACCUMULATION,
        SECTION_REFINE,
        SECTION_ENVIRONMENT,
        SECTION_STAGE_FEATURES,
    }
)
GLOBAL_SECTION_IDS = frozenset({SECTION_WAVE_PROCESS, SECTION_COMPENSATION})
MODEL_SECTION_IDS = frozenset(
    {SECTION_LEGACY_I2_DISTANCE, SECTION_PUBLIC_I2_DISTANCE_V1, SECTION_J58_V2_ENERGY6XFIT}
)

TOF_TUNING_FREQUENCY = 1
TOF_TUNING_VOLTAGE = 2
TOF_ACCUM_ALGORITHM_BUDGET_GUARD = 1
TOF_ACCUM_ALGORITHM_PREACCUMULATED_TERMINAL = (
    abi12.TOF_ACCUM_ALGORITHM_PREACCUMULATED_TERMINAL
)
TOF_REFINE_ALGORITHM_NONE = 0
TOF_STAGE_POLICY_INDEPENDENT_GATES_V1 = (
    abi12.TOF_STAGE_POLICY_INDEPENDENT_GATES_V1
)
TOF_STAGE_POLICY_INDEPENDENT_GATES_V1_VERSION = (
    abi12.TOF_STAGE_POLICY_INDEPENDENT_GATES_V1_VERSION
)
TOF_STAGE_FEATURE_NORMALIZATION_LINEAR_V1 = 1
TOF_STAGE_FEATURE_NORMALIZATION_LINEAR_V1_VERSION = 1
TOF_STAGE_FREQUENCY_AXIS_NONE = abi12.TOF_STAGE_FREQUENCY_AXIS_NONE
TOF_STAGE_FREQUENCY_AXIS_HZ = abi12.TOF_STAGE_FREQUENCY_AXIS_HZ
TOF_STAGE_FREQUENCY_AXIS_CONTROL_CODE = (
    abi12.TOF_STAGE_FREQUENCY_AXIS_CONTROL_CODE
)
TOF_PARAMETER_SECTION_STAGE_POLICY_INDEPENDENT_GATES_V1 = (
    abi12.TOF_PARAMETER_SECTION_STAGE_POLICY_INDEPENDENT_GATES_V1
)
TOF_STAGE_POLICY_INDEPENDENT_GATES_V1_PARAMS_SCHEMA_VERSION = (
    abi12.TOF_STAGE_POLICY_INDEPENDENT_GATES_V1_PARAMS_SCHEMA_VERSION
)

TOF_STAGE_ACTION_ACCEPT = 1
TOF_STAGE_ACTION_RETRY_S0 = 2
TOF_STAGE_ACTION_RETRY_S1 = 3
TOF_STAGE_ACTION_RETRY_S2 = 4
TOF_STAGE_ACTION_GOTO_S1 = 5
TOF_STAGE_ACTION_GOTO_S2 = 6
TOF_STAGE_ACTION_NO_TARGET = 7

_I2CP_EXPECTED_BUCKETS = (
    (2000, 4000, -539),
    (4000, 6000, -432),
    (6000, 8000, -288),
    (8000, 10000, 100),
    (10000, 12000, 200),
    (12000, 14000, 0),
    (14000, 16000, 1),
    (0, 0, -1),
)
_I2CP_SOURCE_BLOCK_SHA256 = (
    "401AAA DA7DB703361124A046E1837FE8D81C4BACD9F82A87A0A920B1D1362708".replace(" ", "")
)
_I2CP_PARAMETER_SET_SHA256 = (
    "09116F3FED40B97D955DD29ADEDF360F399217BEF6651F5CAFFE5C1646EE99E2"
)


class RuntimeProfileErrorCode(str, Enum):
    """稳定错误码用于页面、测试和台账定位失败层。"""

    INPUT_INCOMPLETE = "PROFILE_INPUT_INCOMPLETE"
    SECTION_UNSUPPORTED = "PROFILE_SECTION_UNSUPPORTED"
    FIELD_MISMATCH = "PROFILE_FIELD_MISMATCH"
    VALUE_INVALID = "PROFILE_VALUE_INVALID"
    IDENTITY_MISMATCH = "PROFILE_IDENTITY_MISMATCH"
    RUNTIME_TAMPERED = "RUNTIME_PROFILE_TAMPERED"


class RuntimeProfileMaterializationError(ProfileContractError):
    """ProfileContent 不能无损、安全地形成当前 ABI12 运行图。"""

    def __init__(
        self,
        code: RuntimeProfileErrorCode,
        path: str,
        detail: str,
    ) -> None:
        self.code = code
        self.path = path
        self.detail = detail
        super().__init__(f"{code.value}: {path}: {detail}")


def _fail(code: RuntimeProfileErrorCode, path: str, detail: str) -> None:
    raise RuntimeProfileMaterializationError(code, path, detail)


def _exact_fields(
    payload: Mapping[str, Any], path: str, expected: frozenset[str]
) -> Mapping[str, Any]:
    if not isinstance(payload, Mapping):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "payload 必须是映射")
    actual = set(payload)
    missing = tuple(sorted(expected - actual))
    unknown = tuple(sorted(actual - expected))
    if missing:
        _fail(
            RuntimeProfileErrorCode.FIELD_MISMATCH,
            path,
            "缺少字段: " + ", ".join(missing),
        )
    if unknown:
        _fail(
            RuntimeProfileErrorCode.FIELD_MISMATCH,
            path,
            "未知字段: " + ", ".join(unknown),
        )
    return payload


def _integer(
    value: Any, path: str, minimum: int, maximum: int
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "必须是整数")
    if value < minimum or value > maximum:
        _fail(
            RuntimeProfileErrorCode.VALUE_INVALID,
            path,
            f"超出范围 {minimum}..{maximum}: {value}",
        )
    return value


def _u8(value: Any, path: str) -> int:
    return _integer(value, path, 0, 0xFF)


def _u16(value: Any, path: str) -> int:
    return _integer(value, path, 0, 0xFFFF)


def _u32(value: Any, path: str, *, positive: bool = False) -> int:
    return _integer(value, path, 1 if positive else 0, 0xFFFFFFFF)


def _i32(value: Any, path: str) -> int:
    return _integer(value, path, -(1 << 31), (1 << 31) - 1)


def _boolean(value: Any, path: str) -> bool:
    if type(value) is not bool:
        _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "必须是布尔值")
    return value


def _sequence(value: Any, path: str, length: int) -> tuple[Any, ...]:
    if not isinstance(value, (tuple, list)):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "必须是数组")
    result = tuple(value)
    if len(result) != length:
        _fail(
            RuntimeProfileErrorCode.FIELD_MISMATCH,
            path,
            f"数组长度必须为 {length}，实际为 {len(result)}",
        )
    return result


def _sha256_bytes(value: Any, path: str) -> bytes:
    if not isinstance(value, str):
        _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "必须是 SHA-256 文本")
    normalized = value.strip().upper()
    if (
        len(normalized) != 64
        or set(normalized) == {"0"}
        or any(character not in "0123456789ABCDEF" for character in normalized)
    ):
        _fail(
            RuntimeProfileErrorCode.VALUE_INVALID,
            path,
            "必须是非零 64 位十六进制 SHA-256",
        )
    return bytes.fromhex(normalized)


def _payload_crc32(payload: ctypes.Structure) -> int:
    raw = ctypes.string_at(ctypes.byref(payload), ctypes.sizeof(payload))
    return zlib.crc32(raw) & 0xFFFFFFFF


def _bind_parameter_block(
    target: abi12.TofParameterBlock,
    payload: ctypes.Structure,
    *,
    schema_version: int,
    section_id: int,
    keepalive: list[object],
) -> None:
    target.struct_size = ctypes.sizeof(abi12.TofParameterBlock)
    target.schema_version = schema_version
    target.section_id = section_id
    target.payload_size = ctypes.sizeof(payload)
    target.payload_crc32 = _payload_crc32(payload)
    target.payload = ctypes.cast(ctypes.pointer(payload), ctypes.c_void_p)
    keepalive.append(payload)


def _checked_block(
    block: CanonicalBlock, path: str, section_id: str
) -> Mapping[str, Any]:
    if block.section_id != section_id:
        _fail(
            RuntimeProfileErrorCode.SECTION_UNSUPPORTED,
            path,
            f"期望 section={section_id}，实际={block.section_id}",
        )
    if block.schema_version != 1:
        _fail(
            RuntimeProfileErrorCode.FIELD_MISMATCH,
            path,
            f"section schema 必须为 1，实际为 {block.schema_version}",
        )
    return block.payload


def _stage_block_map(stage: StageProfileConfig, path: str) -> Mapping[str, CanonicalBlock]:
    result = {block.section_id: block for block in stage.parameter_blocks}
    unknown = tuple(sorted(set(result) - STAGE_SECTION_IDS))
    missing = tuple(sorted(STAGE_SECTION_IDS - set(result)))
    if unknown:
        _fail(
            RuntimeProfileErrorCode.SECTION_UNSUPPORTED,
            path,
            "未知阶段 section: " + ", ".join(unknown),
        )
    if missing:
        _fail(
            RuntimeProfileErrorCode.INPUT_INCOMPLETE,
            path,
            "缺少阶段 section: " + ", ".join(missing),
        )
    return MappingProxyType(result)


def _global_block_map(profile: ProfileContent) -> Mapping[str, CanonicalBlock]:
    section_ids = tuple(block.section_id for block in profile.global_blocks)
    if len(set(section_ids)) != len(section_ids):
        _fail(
            RuntimeProfileErrorCode.FIELD_MISMATCH,
            "global_blocks",
            "全局 section 不能重复",
        )
    result = {block.section_id: block for block in profile.global_blocks}
    unknown = tuple(sorted(set(result) - GLOBAL_SECTION_IDS))
    if unknown:
        _fail(
            RuntimeProfileErrorCode.SECTION_UNSUPPORTED,
            "global_blocks",
            "未知全局 section: " + ", ".join(unknown),
        )
    missing = tuple(sorted(GLOBAL_SECTION_IDS - set(result)))
    if missing:
        _fail(
            RuntimeProfileErrorCode.INPUT_INCOMPLETE,
            "global_blocks",
            "缺少全局 section: " + ", ".join(missing),
        )
    return MappingProxyType(result)


_STAGE_RUNTIME_FIELDS = frozenset(
    {
        "stage_id",
        "tx_timebase_id",
        "temperature_correction_q16_bins",
        "voltage_correction_q16_bins",
    }
)
_NEAR_FIELD_FIELDS = frozenset(
    {
        "stage_id",
        "dynamic_front_enabled",
        "static_mask_end_exclusive",
        "baseline_start",
        "baseline_end_exclusive",
        "front_scan_start",
        "front_scan_end_exclusive",
        "recovery_scan_end_exclusive",
        "recovery_consecutive",
        "tail_guard_bins",
        "front_margin_min_q16",
        "front_peak_min_q16",
        "recovery_noise_multiplier_q16",
        "recovery_delta_min_q16",
    }
)
_POLICY_FIELDS = frozenset(
    {
        "stage_id",
        "max_retries",
        "allowed_actions_mask",
        "policy_id",
        "policy_version",
        "feature_schema_version",
        "frequency_gate_enabled",
        "s0_to_s1_height_gate_adc",
        "s0_to_s1_freq_gate_raw",
        "s0_to_s2_height_gate_adc",
        "s0_to_s2_freq_gate_raw",
        "s1_to_s2_height_gate_adc",
        "s1_to_s2_freq_gate_raw",
    }
)
_SIGNAL_FIELDS = frozenset(
    {
        "stage_id",
        "saturation_policy",
        "algorithm_id",
        "algorithm_version",
        "min_z_x100",
        "min_local_margin_adc",
        "min_global_margin_adc",
        "min_width_x100",
        "max_width_x100",
        "head_guard_bins",
        "tail_guard_bins",
    }
)
_ACCUM_BASE_FIELDS = frozenset(
    {
        "stage_id",
        "track_capacity",
        "algorithm_id",
        "algorithm_version",
        "max_steps",
        "max_total_accumulation",
    }
)
_ACCUM_LEGACY_FIELDS = _ACCUM_BASE_FIELDS | frozenset(
    {
        "profile_id",
        "max_candidates",
        "track_count",
        "source_bundle_sha256",
        "parameter_set_sha256",
    }
)
_REFINE_BASE_FIELDS = frozenset({"stage_id", "algorithm_id", "algorithm_version"})
_REFINE_LEGACY_FIELDS = _REFINE_BASE_FIELDS | frozenset(
    {
        "profile_id",
        "max_samples",
        "statistics_search_start",
        "geometry_search_start",
        "peak_min_exclusive",
        "matched_search_radius",
        "max_delta_bins",
        "matched_template",
        "matched_response_divisor",
        "ncc_right_shift",
        "ncc_scale",
        "ncc_template_square_sum",
        "saturation_threshold",
        "quality_full_scale_adc",
        "source_bundle_sha256",
        "parameter_set_sha256",
    }
)
_ENV_BASE_FIELDS = frozenset({"stage_id", "capability_mask"})
_ENV_PREFIX_FIELDS = _ENV_BASE_FIELDS | frozenset(
    {
        "algorithm_id",
        "algorithm_version",
        "feature_schema_version",
        "unresolved_action",
        "suspect_start",
        "suspect_end_exclusive",
        "recovery_scan_end_exclusive",
        "post_signal_scan_end_exclusive",
        "recovery_consecutive",
        "post_signal_consecutive",
        "tail_guard_bins",
        "recovery_noise_multiplier_q16",
        "recovery_delta_min_q16",
        "post_signal_noise_multiplier_q16",
        "post_signal_delta_min_q16",
    }
)
_FEATURE_FIELDS = frozenset(
    {
        "stage_id",
        "algorithm_id",
        "algorithm_version",
        "enabled_feature_mask",
        "strength_scale_q16",
        "snr_scale_q16",
        "width_scale_q16",
        "stability_scale_q16",
    }
)
_FEATURE_V2_FIELDS = frozenset(
    {
        "frequency_axis",
        "frequency_control_code_low",
        "frequency_control_code_high",
    }
)
_WAVE_FIELDS = frozenset(
    {
        "max_samples",
        "max_candidates",
        "algorithm_id",
        "algorithm_version",
        "algorithm_max_samples",
        "algorithm_max_candidates",
        "filter_mode",
    }
)
_PUBLIC_WAVE_V1_FIELDS = frozenset(
    {
        "max_samples",
        "max_candidates",
        "algorithm_id",
        "algorithm_version",
        "algorithm_max_samples",
        "algorithm_max_candidates",
        "min_peak_margin_adc",
        "min_peak_separation_bins",
    }
)
_LEGACY_I2_DISTANCE_FIELDS = frozenset(
    {
        "model_id",
        "model_version",
        "slope_numerator",
        "slope_denominator",
        "rounding_bias",
        "front_offset_mm",
        "special_stage_min",
        "special_peak_index_min",
        "special_width_min_exclusive_x100",
        "special_width_max_exclusive_x100",
        "special_distance_offset_mm",
        "model_min_mm",
        "model_max_mm",
        "output_min_mm",
        "output_max_mm",
    }
)
_PUBLIC_I2_DISTANCE_V1_FIELDS = frozenset(
    {"model_id", "model_version", "slope_numerator", "slope_denominator",
     "rounding_bias", "stage_offset_mm", "model_min_mm", "model_max_mm",
     "output_min_mm", "output_max_mm"}
)
_J58_V2_DISTANCE_FIELDS = frozenset(
    {
        "model_id",
        "model_version",
        "product_mode",
        "stage_id",
        "signal_class",
        "coefficient_format",
        "feature_schema_version",
        "pw_limit_bins",
        "pw_class_bins",
        "width_divisor",
        "rounding_bias_numerator",
        "rounding_bias_denominator",
        "output_unit_mm",
        "result_min_exclusive_x01m",
        "result_max_inclusive_x01m",
        "coefficient_f32_bits",
    }
)
_LEGACY_I2_COMPENSATION_FIELDS = frozenset(
    {
        "algorithm_id",
        "algorithm_version",
        "base_model_id",
        "base_model_version",
        "product_mode",
        "bucket_count",
        "explicit_bucket_count",
        "fallback_bucket_index",
        "buckets",
        "clamp_min_mm",
        "clamp_max_mm",
        "source_block_sha256",
        "parameter_set_sha256",
    }
)
_COMPENSATION_BUCKET_FIELDS = frozenset(
    {"lower_inclusive", "upper_exclusive", "correction_mm"}
)
_PTC1_COMPENSATION_FIELDS = frozenset(
    {
        "algorithm_id",
        "algorithm_version",
        "product_mode",
        "base_model_id",
        "base_model_version",
        "feature_schema_version",
        "allowed_signal_class_mask",
        "model_whitelist",
    }
)
_PTC1_MODEL_WHITELIST_FIELDS = frozenset(
    {
        "product_mode",
        "stage_id",
        "signal_class",
        "base_model_id",
        "base_model_version",
        "feature_schema_version",
    }
)


def _require_stage(payload: Mapping[str, Any], stage: int, path: str) -> None:
    if _u8(payload["stage_id"], f"{path}.stage_id") != stage:
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "stage_id 与数组槽位不一致")


def _materialize_stage_config(
    profile: abi12.TofRangingProfile,
    stage_profile: StageProfileConfig,
    runtime_payload: Mapping[str, Any],
    stage: int,
    path: str,
) -> None:
    payload = _exact_fields(runtime_payload, path, _STAGE_RUNTIME_FIELDS)
    _require_stage(payload, stage, path)
    source = stage_profile.stage_config
    target = profile.stage_configs[stage]
    target.struct_size = ctypes.sizeof(target)
    target.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
    target.stage_id = stage
    tuning_mode = source.tuning_mode.upper()
    if tuning_mode == "FREQUENCY":
        target.tuning_mode = TOF_TUNING_FREQUENCY
        # 调频只描述产品能力，不能据此伪造物理 Hz。三个 Hz 字段必须成组出现；
        # i2 只有同帧 FPGA 控制码时，合法形态就是“Hz 轴无效、控制码轴有效”。
        hz_values = (
            source.frequency_low_hz,
            source.frequency_high_hz,
            source.frequency_set_hz,
        )
        hz_present = tuple(value is not None for value in hz_values)
        if any(hz_present) and not all(hz_present):
            _fail(
                RuntimeProfileErrorCode.FIELD_MISMATCH,
                f"{path}.frequency_hz",
                "frequency_low_hz/frequency_high_hz/frequency_set_hz 必须同时存在或同时缺失",
            )
        hz_valid = all(hz_present)
        control_code_valid = source.frequency_set_control_code is not None
        if not hz_valid and not control_code_valid:
            _fail(
                RuntimeProfileErrorCode.INPUT_INCOMPLETE,
                f"{path}.frequency",
                "调频阶段必须提供完整 Hz 配置或 FPGA 控制码配置",
            )

        target.frequency_valid = int(hz_valid)
        if hz_valid:
            frequency_low_hz = _u32(
                source.frequency_low_hz, f"{path}.frequency_low_hz", positive=True
            )
            frequency_high_hz = _u32(
                source.frequency_high_hz, f"{path}.frequency_high_hz", positive=True
            )
            frequency_set_hz = _u32(
                source.frequency_set_hz, f"{path}.frequency_set_hz", positive=True
            )
            if (
                frequency_low_hz >= frequency_high_hz
                or frequency_set_hz < frequency_low_hz
                or frequency_set_hz > frequency_high_hz
            ):
                _fail(
                    RuntimeProfileErrorCode.VALUE_INVALID,
                    f"{path}.frequency_hz",
                    "Hz 下限必须小于上限，设置值必须位于闭区间内",
                )
            target.frequency_low_hz = frequency_low_hz
            target.frequency_high_hz = frequency_high_hz
            target.frequency_set_hz = frequency_set_hz

        target.frequency_control_code_valid = int(control_code_valid)
        if control_code_valid:
            target.frequency_set_control_code = _u16(
                source.frequency_set_control_code,
                f"{path}.frequency_set_control_code",
            )
    elif tuning_mode == "VOLTAGE":
        target.tuning_mode = TOF_TUNING_VOLTAGE
    else:
        _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, f"未知 tuning_mode: {source.tuning_mode}")
    target.ld_setpoint_mv = _u32(source.ld_setpoint_mv, f"{path}.ld_setpoint_mv")
    target.apd_setpoint_mv = _u32(source.apd_setpoint_mv, f"{path}.apd_setpoint_mv")
    target.tx_pulse_width_code = _u32(source.tx_pulse_width_code, f"{path}.tx_pulse_width_code")
    target.tx_timebase_id = _u32(payload["tx_timebase_id"], f"{path}.tx_timebase_id")
    target.accumulation_budget = _u32(source.accumulation_budget, f"{path}.accumulation_budget", positive=True)
    target.wave_sample_count = _u32(source.wave_sample_count, f"{path}.wave_sample_count", positive=True)
    target.sample_window_start_bins = _i32(source.sample_window_start_bins, f"{path}.sample_window_start_bins")
    target.physical_bin_offset_q16 = _i32(source.physical_bin_offset_q16, f"{path}.physical_bin_offset_q16")
    target.delay_q16_bins = _i32(source.delay_q16_bins, f"{path}.delay_q16_bins")
    target.sample_period_ps = _u32(source.sample_period_ps, f"{path}.sample_period_ps", positive=True)
    target.temperature_correction_q16_bins = _i32(payload["temperature_correction_q16_bins"], f"{path}.temperature_correction_q16_bins")
    target.voltage_correction_q16_bins = _i32(payload["voltage_correction_q16_bins"], f"{path}.voltage_correction_q16_bins")
    target.profile_version = profile.profile_version
    canonical_stage_hash = stage_config_canonical_sha256(source, payload)
    if source.stage_config_hash != canonical_stage_hash:
        _fail(
            RuntimeProfileErrorCode.IDENTITY_MISMATCH,
            f"{path}.stage_config_hash",
            "Profile 10 StageConfig SHA-256 与完整字段前映像不一致",
        )
    target.stage_config_hash[:] = _sha256_bytes(
        canonical_stage_hash, f"{path}.stage_config_hash"
    )
    target.frequency_low_control_code = _u16(
        source.frequency_low_control_code, f"{path}.frequency_low_control_code"
    )
    target.frequency_high_control_code = _u16(
        source.frequency_high_control_code, f"{path}.frequency_high_control_code"
    )
    target.accumulation_lower = _u16(source.accumulation_lower, f"{path}.accumulation_lower")
    target.threshold_judge_count = _u16(
        source.threshold_judge_count, f"{path}.threshold_judge_count"
    )
    target.pre_threshold_code = _u16(source.pre_threshold_code, f"{path}.pre_threshold_code")
    target.stream_segment_accumulation = _u16(
        source.stream_segment_accumulation, f"{path}.stream_segment_accumulation"
    )
    target.stream_segment_count = _u16(
        source.stream_segment_count, f"{path}.stream_segment_count"
    )
    target.ld_applied_code = _u16(source.ld_applied_code, f"{path}.ld_applied_code")
    target.apd_applied_code = _u16(source.apd_applied_code, f"{path}.apd_applied_code")


def _materialize_near_field(
    profile: abi12.TofRangingProfile,
    block: CanonicalBlock,
    stage: int,
    path: str,
) -> None:
    payload = _exact_fields(_checked_block(block, path, SECTION_NEAR_FIELD), path, _NEAR_FIELD_FIELDS)
    _require_stage(payload, stage, path)
    target = profile.near_field_params[stage]
    target.struct_size = ctypes.sizeof(target)
    target.schema_version = abi12.TOF_RANGING_NEAR_FIELD_SCHEMA_VERSION
    target.stage_id = stage
    target.dynamic_front_enabled = int(_boolean(payload["dynamic_front_enabled"], f"{path}.dynamic_front_enabled"))
    for name in (
        "static_mask_end_exclusive", "baseline_start", "baseline_end_exclusive",
        "front_scan_start", "front_scan_end_exclusive", "recovery_scan_end_exclusive",
        "front_margin_min_q16", "front_peak_min_q16",
        "recovery_noise_multiplier_q16", "recovery_delta_min_q16",
    ):
        setattr(target, name, _u32(payload[name], f"{path}.{name}"))
    target.recovery_consecutive = _u16(payload["recovery_consecutive"], f"{path}.recovery_consecutive")
    target.tail_guard_bins = _u16(payload["tail_guard_bins"], f"{path}.tail_guard_bins")


def _legal_action_mask(stage: int) -> int:
    actions = {
        0: (TOF_STAGE_ACTION_ACCEPT, TOF_STAGE_ACTION_RETRY_S0, TOF_STAGE_ACTION_GOTO_S1, TOF_STAGE_ACTION_GOTO_S2),
        1: (TOF_STAGE_ACTION_ACCEPT, TOF_STAGE_ACTION_RETRY_S1, TOF_STAGE_ACTION_GOTO_S2),
        2: (TOF_STAGE_ACTION_ACCEPT, TOF_STAGE_ACTION_RETRY_S2, TOF_STAGE_ACTION_NO_TARGET),
    }[stage]
    return sum(1 << action for action in actions)


def _materialize_policy(
    profile: abi12.TofRangingProfile,
    block: CanonicalBlock,
    stage_profile: StageProfileConfig,
    stage: int,
    path: str,
    keepalive: list[object],
) -> None:
    payload = _exact_fields(_checked_block(block, path, SECTION_STAGE_POLICY), path, _POLICY_FIELDS)
    _require_stage(payload, stage, path)
    policy_id = _u32(payload["policy_id"], f"{path}.policy_id", positive=True)
    policy_version = _u32(payload["policy_version"], f"{path}.policy_version", positive=True)
    if (policy_id, policy_version) != (
        TOF_STAGE_POLICY_INDEPENDENT_GATES_V1,
        TOF_STAGE_POLICY_INDEPENDENT_GATES_V1_VERSION,
    ):
        _fail(RuntimeProfileErrorCode.SECTION_UNSUPPORTED, path, "当前生产Profile只支持STG2独立门v1")
    feature_schema = _u32(payload["feature_schema_version"], f"{path}.feature_schema_version", positive=True)
    if feature_schema != abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION:
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "Feature schema 与当前公共C不一致")
    allowed = _u32(payload["allowed_actions_mask"], f"{path}.allowed_actions_mask", positive=True)
    if allowed & ~_legal_action_mask(stage):
        _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "allowed_actions_mask 突破冻结状态图")
    frequency_gate_enabled = _boolean(
        payload["frequency_gate_enabled"], f"{path}.frequency_gate_enabled"
    )
    if frequency_gate_enabled != bool(stage_profile.frequency_axis_enabled):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "频率门开关必须与本段调频/调压配置一致")

    inner = abi12.TofStagePolicyIndependentGatesV1Params()
    inner.struct_size = ctypes.sizeof(inner)
    inner.schema_version = TOF_STAGE_POLICY_INDEPENDENT_GATES_V1_PARAMS_SCHEMA_VERSION
    inner.policy_id = policy_id
    inner.policy_version = policy_version
    inner.feature_schema_version = feature_schema
    inner.stage_id = stage
    inner.frequency_gate_enabled = int(frequency_gate_enabled)
    for name in (
        "s0_to_s1_height_gate_adc", "s0_to_s1_freq_gate_raw",
        "s0_to_s2_height_gate_adc", "s0_to_s2_freq_gate_raw",
        "s1_to_s2_height_gate_adc", "s1_to_s2_freq_gate_raw",
    ):
        setattr(inner, name, _u32(payload[name], f"{path}.{name}"))
    if stage == 0:
        if inner.s0_to_s1_height_gate_adc == 0 or inner.s0_to_s2_height_gate_adc == 0:
            _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "S0必须同时发布S0到S1和S0到S2高度门")
        if inner.s1_to_s2_height_gate_adc or inner.s1_to_s2_freq_gate_raw:
            _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "S0块不得携带S1到S2门")
    elif stage == 1:
        if inner.s1_to_s2_height_gate_adc == 0:
            _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "S1必须发布S1到S2高度门")
        if any((inner.s0_to_s1_height_gate_adc, inner.s0_to_s1_freq_gate_raw,
                inner.s0_to_s2_height_gate_adc, inner.s0_to_s2_freq_gate_raw)):
            _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "S1块不得携带S0后跳门")
    elif any((inner.s0_to_s1_height_gate_adc, inner.s0_to_s1_freq_gate_raw,
              inner.s0_to_s2_height_gate_adc, inner.s0_to_s2_freq_gate_raw,
              inner.s1_to_s2_height_gate_adc, inner.s1_to_s2_freq_gate_raw)):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "S2终段不得携带后跳门")
    if frequency_gate_enabled:
        required_freqs = (inner.s0_to_s1_freq_gate_raw, inner.s0_to_s2_freq_gate_raw) if stage == 0 else ((inner.s1_to_s2_freq_gate_raw,) if stage == 1 else ())
        if any(value == 0 for value in required_freqs):
            _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "调频产品的有效后跳门必须携带freq_raw边界")
    elif any((inner.s0_to_s1_freq_gate_raw, inner.s0_to_s2_freq_gate_raw, inner.s1_to_s2_freq_gate_raw)):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "调压产品关闭频率轴时所有频率门必须为零")

    target = profile.stage_policies[stage]
    target.struct_size = ctypes.sizeof(target)
    target.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
    target.stage_id = stage
    target.max_retries = _u8(payload["max_retries"], f"{path}.max_retries")
    target.allowed_actions_mask = allowed
    target.policy_id = policy_id
    target.policy_version = policy_version
    _bind_parameter_block(
        target.parameters, inner,
        schema_version=TOF_STAGE_POLICY_INDEPENDENT_GATES_V1_PARAMS_SCHEMA_VERSION,
        section_id=TOF_PARAMETER_SECTION_STAGE_POLICY_INDEPENDENT_GATES_V1,
        keepalive=keepalive,
    )


def _materialize_signal(
    profile: abi12.TofRangingProfile,
    block: CanonicalBlock,
    product_mode: ProductMode,
    stage: int,
    path: str,
    keepalive: list[object],
) -> None:
    payload = _exact_fields(
        _checked_block(block, path, SECTION_SIGNAL_JUDGE), path, _SIGNAL_FIELDS
    )
    _require_stage(payload, stage, path)
    algorithm_id = _u32(payload["algorithm_id"], f"{path}.algorithm_id", positive=True)
    algorithm_version = _u32(
        payload["algorithm_version"], f"{path}.algorithm_version", positive=True
    )
    algorithm_key = (algorithm_id, algorithm_version)
    supported_algorithms = {
        (
            abi12.TOF_SIGNAL_ALGORITHM_LEGACY_I2_V886,
            abi12.TOF_LEGACY_I2_SIGNAL_ALGORITHM_VERSION,
        ): (
            abi12.TOF_PARAMETER_SECTION_LEGACY_I2_SIGNAL,
            abi12.TOF_LEGACY_I2_SIGNAL_PARAMS_SCHEMA_VERSION,
        ),
        (
            abi12.TOF_SIGNAL_ALGORITHM_UNIFIED_THRESHOLD_V1,
            abi12.TOF_UNIFIED_SIGNAL_THRESHOLD_ALGORITHM_VERSION,
        ): (
            abi12.TOF_PARAMETER_SECTION_UNIFIED_SIGNAL_THRESHOLD_V1,
            abi12.TOF_UNIFIED_SIGNAL_THRESHOLD_PARAMS_SCHEMA_VERSION,
        ),
    }
    if algorithm_key not in supported_algorithms:
        _fail(
            RuntimeProfileErrorCode.SECTION_UNSUPPORTED,
            path,
            "当前只支持固定 Legacy i2 v886 或统一可训练门限 v1",
        )
    section_id, parameter_schema = supported_algorithms[algorithm_key]
    inner = abi12.TofLegacyI2SignalParams()
    inner.struct_size = ctypes.sizeof(inner)
    inner.schema_version = parameter_schema
    inner.algorithm_id = algorithm_id
    inner.algorithm_version = algorithm_version
    for name in (
        "min_z_x100",
        "min_local_margin_adc",
        "min_global_margin_adc",
        "min_width_x100",
        "max_width_x100",
        "head_guard_bins",
        "tail_guard_bins",
    ):
        setattr(inner, name, _u16(payload[name], f"{path}.{name}"))
    if inner.min_width_x100 > inner.max_width_x100:
        _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "脉宽下限不能大于上限")
    if algorithm_id == abi12.TOF_SIGNAL_ALGORITHM_LEGACY_I2_V886:
        frozen = (450, 6, 6, 180, 800, 2, 3)
        actual = tuple(
            int(getattr(inner, name))
            for name in (
                "min_z_x100",
                "min_local_margin_adc",
                "min_global_margin_adc",
                "min_width_x100",
                "max_width_x100",
                "head_guard_bins",
                "tail_guard_bins",
            )
        )
        if actual != frozen:
            _fail(
                RuntimeProfileErrorCode.FIELD_MISMATCH,
                path,
                "Legacy i2 v886 必须保持冻结门限；训练结果应使用统一门限 v1",
            )
    target = profile.signal_params[stage]
    target.struct_size = ctypes.sizeof(target)
    target.schema_version = abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION
    target.stage_id = stage
    target.saturation_policy = (
        abi12.TOF_SIGNAL_SATURATION_OBSERVE_ONLY
        if product_mode is ProductMode.FREQUENCY_TUNED
        else abi12.TOF_SIGNAL_SATURATION_MODEL_ROUTED
    )
    declared_saturation_policy = _u8(
        payload["saturation_policy"], f"{path}.saturation_policy"
    )
    if declared_saturation_policy != int(target.saturation_policy):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "Signal饱和策略必须与调频/调压产品模式一致")
    _bind_parameter_block(
        target.parameters,
        inner,
        schema_version=parameter_schema,
        section_id=section_id,
        keepalive=keepalive,
    )


def _materialize_accumulation(
    profile: abi12.TofRangingProfile,
    block: CanonicalBlock,
    stage: int,
    path: str,
    keepalive: list[object],
) -> None:
    raw = _checked_block(block, path, SECTION_ACCUMULATION)
    algorithm_id = _u32(raw.get("algorithm_id"), f"{path}.algorithm_id", positive=True)
    expected = (
        _ACCUM_BASE_FIELDS
        if algorithm_id in {
            TOF_ACCUM_ALGORITHM_BUDGET_GUARD,
            TOF_ACCUM_ALGORITHM_PREACCUMULATED_TERMINAL,
        }
        else _ACCUM_LEGACY_FIELDS
    )
    payload = _exact_fields(raw, path, expected)
    _require_stage(payload, stage, path)
    target = profile.accum_params[stage]
    target.struct_size = ctypes.sizeof(target)
    target.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
    target.stage_id = stage
    target.track_capacity = _u8(payload["track_capacity"], f"{path}.track_capacity")
    target.algorithm_id = algorithm_id
    target.algorithm_version = _u32(
        payload["algorithm_version"], f"{path}.algorithm_version", positive=True
    )
    target.max_steps = _u32(payload["max_steps"], f"{path}.max_steps", positive=True)
    target.max_total_accumulation = _u32(
        payload["max_total_accumulation"],
        f"{path}.max_total_accumulation",
        positive=True,
    )
    if target.track_capacity != abi12.TOF_RANGING_ACCUM_TRACK_COUNT:
        _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "track_capacity 必须为 8")
    if target.max_total_accumulation > profile.stage_configs[stage].accumulation_budget:
        _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "总累加预算超过 StageConfig")
    if algorithm_id == TOF_ACCUM_ALGORITHM_BUDGET_GUARD:
        if target.algorithm_version != 1:
            _fail(RuntimeProfileErrorCode.SECTION_UNSUPPORTED, path, "BudgetGuard 只支持 v1")
        return
    if algorithm_id == TOF_ACCUM_ALGORITHM_PREACCUMULATED_TERMINAL:
        if (
            target.algorithm_version
            != abi12.TOF_PREACCUMULATED_TERMINAL_ALGORITHM_VERSION
        ):
            _fail(
                RuntimeProfileErrorCode.SECTION_UNSUPPORTED,
                path,
                "预累加终帧只支持 v1",
            )
        if target.max_steps != 1:
            _fail(
                RuntimeProfileErrorCode.VALUE_INVALID,
                path,
                "预累加终帧 max_steps 必须为 1",
            )
        return
    if algorithm_id != abi12.TOF_ACCUM_ALGORITHM_LEGACY_I2:
        _fail(RuntimeProfileErrorCode.SECTION_UNSUPPORTED, path, "未知累加算法")
    if target.algorithm_version != abi12.TOF_LEGACY_I2_ACCUM_ALGORITHM_VERSION:
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "Legacy i2 Accum 版本不匹配")
    inner = abi12.TofLegacyI2AccumParams()
    inner.struct_size = ctypes.sizeof(inner)
    inner.schema_version = abi12.TOF_LEGACY_I2_ACCUM_PARAMS_SCHEMA_VERSION
    inner.algorithm_id = algorithm_id
    inner.algorithm_version = target.algorithm_version
    inner.profile_id = _u32(payload["profile_id"], f"{path}.profile_id", positive=True)
    inner.max_candidates = _u16(payload["max_candidates"], f"{path}.max_candidates")
    inner.track_count = _u8(payload["track_count"], f"{path}.track_count")
    inner.source_bundle_sha256[:] = _sha256_bytes(
        payload["source_bundle_sha256"], f"{path}.source_bundle_sha256"
    )
    inner.parameter_set_sha256[:] = _sha256_bytes(
        payload["parameter_set_sha256"], f"{path}.parameter_set_sha256"
    )
    if (
        inner.profile_id != abi12.TOF_LEGACY_I2_ACCUM_PROFILE_ID
        or inner.max_candidates != abi12.TOF_LEGACY_I2_ACCUM_MAX_CANDIDATES
        or inner.track_count != abi12.TOF_RANGING_ACCUM_TRACK_COUNT
    ):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "Legacy i2 Accum 固定身份不匹配")
    _bind_parameter_block(
        target.parameters,
        inner,
        schema_version=abi12.TOF_LEGACY_I2_ACCUM_PARAMS_SCHEMA_VERSION,
        section_id=abi12.TOF_PARAMETER_SECTION_LEGACY_I2_ACCUM,
        keepalive=keepalive,
    )


def _materialize_refine(
    profile: abi12.TofRangingProfile,
    block: CanonicalBlock,
    stage: int,
    path: str,
    keepalive: list[object],
) -> None:
    raw = _checked_block(block, path, SECTION_REFINE)
    algorithm_id = _u32(raw.get("algorithm_id"), f"{path}.algorithm_id")
    expected = _REFINE_BASE_FIELDS if algorithm_id == TOF_REFINE_ALGORITHM_NONE else _REFINE_LEGACY_FIELDS
    payload = _exact_fields(raw, path, expected)
    _require_stage(payload, stage, path)
    target = profile.refine_params[stage]
    target.struct_size = ctypes.sizeof(target)
    target.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
    target.stage_id = stage
    target.algorithm_id = algorithm_id
    target.algorithm_version = _u32(payload["algorithm_version"], f"{path}.algorithm_version")
    if algorithm_id == TOF_REFINE_ALGORITHM_NONE:
        if target.algorithm_version != 0:
            _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "Refine NONE 版本必须为零")
        return
    if (
        algorithm_id != abi12.TOF_REFINE_ALGORITHM_LEGACY_I2_RUN365
        or target.algorithm_version != abi12.TOF_LEGACY_I2_REFINE_ALGORITHM_VERSION
    ):
        _fail(RuntimeProfileErrorCode.SECTION_UNSUPPORTED, path, "当前只支持 Legacy i2 Refine v886")
    inner = abi12.TofLegacyI2RefineParams()
    inner.struct_size = ctypes.sizeof(inner)
    inner.schema_version = abi12.TOF_LEGACY_I2_REFINE_PARAMS_SCHEMA_VERSION
    inner.algorithm_id = algorithm_id
    inner.algorithm_version = target.algorithm_version
    for name in (
        "profile_id", "max_samples", "statistics_search_start",
        "geometry_search_start", "peak_min_exclusive", "matched_search_radius",
        "max_delta_bins", "matched_response_divisor", "ncc_right_shift",
        "ncc_scale", "ncc_template_square_sum", "saturation_threshold",
        "quality_full_scale_adc",
    ):
        setattr(inner, name, _u32(payload[name], f"{path}.{name}"))
    template = _sequence(payload["matched_template"], f"{path}.matched_template", 11)
    inner.matched_template[:] = tuple(
        _i32(value, f"{path}.matched_template[{index}]")
        for index, value in enumerate(template)
    )
    inner.source_bundle_sha256[:] = _sha256_bytes(
        payload["source_bundle_sha256"], f"{path}.source_bundle_sha256"
    )
    inner.parameter_set_sha256[:] = _sha256_bytes(
        payload["parameter_set_sha256"], f"{path}.parameter_set_sha256"
    )
    if inner.profile_id != abi12.TOF_LEGACY_I2_REFINE_PROFILE_ID:
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "Refine Profile 身份不匹配")
    _bind_parameter_block(
        target.parameters,
        inner,
        schema_version=abi12.TOF_LEGACY_I2_REFINE_PARAMS_SCHEMA_VERSION,
        section_id=abi12.TOF_PARAMETER_SECTION_LEGACY_I2_REFINE,
        keepalive=keepalive,
    )


def _materialize_environment(
    profile: abi12.TofRangingProfile,
    block: CanonicalBlock,
    stage: int,
    path: str,
    keepalive: list[object],
) -> None:
    raw = _checked_block(block, path, SECTION_ENVIRONMENT)
    capability = _u32(raw.get("capability_mask"), f"{path}.capability_mask")
    expected = _ENV_BASE_FIELDS if capability == abi12.TOF_ENV_CAPABILITY_NONE else _ENV_PREFIX_FIELDS
    payload = _exact_fields(raw, path, expected)
    _require_stage(payload, stage, path)
    target = profile.environment_params[stage]
    target.struct_size = ctypes.sizeof(target)
    target.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
    target.stage_id = stage
    target.capability_mask = capability
    if capability == abi12.TOF_ENV_CAPABILITY_NONE:
        return
    if capability != abi12.TOF_ENV_CAPABILITY_PREFIX_SCATTER_V1:
        _fail(RuntimeProfileErrorCode.SECTION_UNSUPPORTED, path, "未知环境能力")
    inner = abi12.TofEnvironmentPrefixScatterParams()
    inner.struct_size = ctypes.sizeof(inner)
    inner.schema_version = abi12.TOF_ENV_PREFIX_SCATTER_PARAMS_SCHEMA_VERSION
    inner.algorithm_id = _u32(payload["algorithm_id"], f"{path}.algorithm_id", positive=True)
    inner.algorithm_version = _u32(payload["algorithm_version"], f"{path}.algorithm_version", positive=True)
    inner.feature_schema_version = _u32(payload["feature_schema_version"], f"{path}.feature_schema_version", positive=True)
    inner.stage_id = stage
    inner.unresolved_action = _u8(payload["unresolved_action"], f"{path}.unresolved_action")
    if (
        inner.algorithm_id != abi12.TOF_ENV_ALGORITHM_PREFIX_SCATTER_V1
        or inner.algorithm_version != abi12.TOF_ENV_ALGORITHM_PREFIX_SCATTER_VERSION
        or inner.feature_schema_version != abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION
    ):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "ENV1 算法或 Feature 版本不匹配")
    if inner.unresolved_action not in (
        abi12.TOF_ENV_ACTION_RETRY_STAGE,
        abi12.TOF_ENV_ACTION_NEXT_STAGE,
    ) or (stage == 2 and inner.unresolved_action == abi12.TOF_ENV_ACTION_NEXT_STAGE):
        _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "环境保守动作不符合阶段拓扑")
    for name in (
        "suspect_start", "suspect_end_exclusive", "recovery_scan_end_exclusive",
        "post_signal_scan_end_exclusive", "recovery_noise_multiplier_q16",
        "recovery_delta_min_q16", "post_signal_noise_multiplier_q16",
        "post_signal_delta_min_q16",
    ):
        setattr(inner, name, _u32(payload[name], f"{path}.{name}"))
    for name in ("recovery_consecutive", "post_signal_consecutive", "tail_guard_bins"):
        setattr(inner, name, _u16(payload[name], f"{path}.{name}"))
    _bind_parameter_block(
        target.parameters,
        inner,
        schema_version=abi12.TOF_ENV_PREFIX_SCATTER_PARAMS_SCHEMA_VERSION,
        section_id=abi12.TOF_PARAMETER_SECTION_ENVIRONMENT_PREFIX_SCATTER,
        keepalive=keepalive,
    )


def _materialize_stage_features(
    profile: abi12.TofRangingProfile,
    block: CanonicalBlock,
    stage_profile: StageProfileConfig,
    stage: int,
    path: str,
) -> None:
    source = _checked_block(block, path, SECTION_STAGE_FEATURES)
    version = _u32(source.get("algorithm_version"), f"{path}.algorithm_version", positive=True)
    expected_fields = (
        _FEATURE_FIELDS | _FEATURE_V2_FIELDS
        if version in (2, 3)
        else _FEATURE_FIELDS
    )
    payload = _exact_fields(source, path, expected_fields)
    _require_stage(payload, stage, path)
    target = profile.stage_feature_params[stage]
    target.struct_size = ctypes.sizeof(target)
    target.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
    target.algorithm_id = _u32(payload["algorithm_id"], f"{path}.algorithm_id", positive=True)
    target.algorithm_version = version
    target.stage_id = stage
    target.enabled_feature_mask = _u32(payload["enabled_feature_mask"], f"{path}.enabled_feature_mask")
    if (
        target.algorithm_id != TOF_STAGE_FEATURE_NORMALIZATION_LINEAR_V1
        or target.algorithm_version not in (1, 2, 3)
    ):
        _fail(RuntimeProfileErrorCode.SECTION_UNSUPPORTED, path, "当前只支持 StageFeature Linear v1")
    if target.enabled_feature_mask != stage_profile.enabled_feature_mask:
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "enabled_feature_mask 与 StageProfileConfig 不一致")
    for name in ("strength_scale_q16", "snr_scale_q16", "width_scale_q16", "stability_scale_q16"):
        setattr(target, name, _u32(payload[name], f"{path}.{name}", positive=True))
    if target.algorithm_version in (2, 3):
        target.frequency_axis = _integer(
            payload["frequency_axis"],
            f"{path}.frequency_axis",
            TOF_STAGE_FREQUENCY_AXIS_NONE,
            TOF_STAGE_FREQUENCY_AXIS_CONTROL_CODE,
        )
        target.frequency_control_code_low = _integer(
            payload["frequency_control_code_low"],
            f"{path}.frequency_control_code_low", 0, 0xFFFF,
        )
        target.frequency_control_code_high = _integer(
            payload["frequency_control_code_high"],
            f"{path}.frequency_control_code_high", 0, 0xFFFF,
        )


def _materialize_wave(
    profile: abi12.TofRangingProfile,
    block: CanonicalBlock,
    path: str,
    keepalive: list[object],
) -> int:
    """把全局波形 section 物化为 ABI 外壳和唯一 I2WV 载荷。"""

    source = _checked_block(block, path, SECTION_WAVE_PROCESS)
    algorithm_id = _u32(source.get("algorithm_id"), f"{path}.algorithm_id", positive=True)
    payload = _exact_fields(
        source, path,
        _PUBLIC_WAVE_V1_FIELDS if algorithm_id == abi12.TOF_WAVE_ALGORITHM_PUBLIC_V1 else _WAVE_FIELDS,
    )
    target = profile.wave_params
    target.struct_size = ctypes.sizeof(target)
    target.schema_version = abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION
    target.max_samples = _u32(payload["max_samples"], f"{path}.max_samples", positive=True)
    target.max_candidates = _integer(
        payload["max_candidates"], f"{path}.max_candidates", 1, 0xFFFF
    )
    if target.max_samples > abi12.TOF_RANGING_MAX_SAMPLES:
        _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "Wave 外层点数超过 ABI12 容量")
    if target.max_candidates > abi12.TOF_RANGING_MAX_CANDIDATES:
        _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "Wave 外层候选数超过 ABI12 容量")

    if algorithm_id == abi12.TOF_WAVE_ALGORITHM_PUBLIC_V1:
        inner = abi12.TofPublicWaveV1Params()
        inner.struct_size = ctypes.sizeof(inner)
        inner.schema_version = abi12.TOF_PUBLIC_WAVE_V1_PARAMS_SCHEMA_VERSION
        inner.algorithm_id = algorithm_id
        inner.algorithm_version = _u32(payload["algorithm_version"], f"{path}.algorithm_version", positive=True)
        inner.max_samples = _u32(payload["algorithm_max_samples"], f"{path}.algorithm_max_samples", positive=True)
        inner.max_candidates = _integer(payload["algorithm_max_candidates"], f"{path}.algorithm_max_candidates", 1, 4)
        inner.min_peak_margin_adc = _integer(payload["min_peak_margin_adc"], f"{path}.min_peak_margin_adc", 0, 0xFFFF)
        inner.min_peak_separation_bins = _integer(payload["min_peak_separation_bins"], f"{path}.min_peak_separation_bins", 1, 0xFFFF)
        if (inner.algorithm_version != abi12.TOF_PUBLIC_WAVE_V1_ALGORITHM_VERSION or
                inner.max_samples > target.max_samples or inner.max_candidates > target.max_candidates):
            _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "PWV1 算法版本或容量不匹配")
        _bind_parameter_block(target.parameters, inner,
                              schema_version=abi12.TOF_PUBLIC_WAVE_V1_PARAMS_SCHEMA_VERSION,
                              section_id=abi12.TOF_PARAMETER_SECTION_PUBLIC_WAVE_V1,
                              keepalive=keepalive)
        return int(inner.max_samples)

    inner = abi12.TofLegacyI2WaveParams()
    inner.struct_size = ctypes.sizeof(inner)
    inner.schema_version = abi12.TOF_LEGACY_I2_WAVE_PARAMS_SCHEMA_VERSION
    inner.algorithm_id = algorithm_id
    inner.algorithm_version = _u32(
        payload["algorithm_version"], f"{path}.algorithm_version", positive=True
    )
    inner.max_samples = _u32(
        payload["algorithm_max_samples"],
        f"{path}.algorithm_max_samples",
        positive=True,
    )
    inner.max_candidates = _integer(
        payload["algorithm_max_candidates"],
        f"{path}.algorithm_max_candidates",
        1,
        0xFFFF,
    )
    inner.filter_mode = _u8(payload["filter_mode"], f"{path}.filter_mode")
    if (
        inner.algorithm_id != abi12.TOF_WAVE_ALGORITHM_LEGACY_I2_V886
        or inner.algorithm_version != abi12.TOF_LEGACY_I2_WAVE_ALGORITHM_VERSION
    ):
        _fail(RuntimeProfileErrorCode.SECTION_UNSUPPORTED, path, "当前只支持 Legacy i2 Wave v886")
    if (
        inner.max_samples != abi12.TOF_LEGACY_I2_WAVE_MAX_SAMPLES
        or inner.max_candidates != abi12.TOF_LEGACY_I2_WAVE_MAX_CANDIDATES
        or inner.filter_mode != 0
    ):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "I2WV 固定容量或滤波模式不匹配")
    if inner.max_samples > target.max_samples or inner.max_candidates > target.max_candidates:
        _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "I2WV 内层容量超过 Wave 外层容量")
    _bind_parameter_block(
        target.parameters,
        inner,
        schema_version=abi12.TOF_LEGACY_I2_WAVE_PARAMS_SCHEMA_VERSION,
        section_id=abi12.TOF_PARAMETER_SECTION_LEGACY_I2_WAVE,
        keepalive=keepalive,
    )
    # 外层 ABI 容量允许 2700 点，但当前 I2WV v886 算法只实现 1600 点。
    # 返回算法自身容量，由三段配置统一校验，避免生成“可物化、运行必失败”的长窗口 Profile。
    return int(inner.max_samples)


def _initialize_model_header(
    target: abi12.TofModelProfile,
    binding: ModelBinding,
    path: str,
) -> None:
    """只装配公共模型键；具体公式载荷由独立模型函数负责。"""

    route = binding.route
    target.struct_size = ctypes.sizeof(target)
    target.schema_version = abi12.TOF_RANGING_MODEL_SCHEMA_VERSION
    target.model_key.struct_size = ctypes.sizeof(target.model_key)
    target.model_key.abi_version = abi12.TOF_RANGING_ABI_VERSION
    target.model_key.product_mode = int(route.product_mode)
    target.model_key.stage_id = int(route.stage_id)
    target.model_key.signal_class = int(route.signal_class)
    target.model_key.feature_schema_version = _u32(
        route.feature_schema_version, f"{path}.route.feature_schema_version", positive=True
    )
    target.model_key.model_id = _u32(binding.model_id, f"{path}.model_id", positive=True)
    target.model_key.model_version = _u32(
        binding.model_version, f"{path}.model_version", positive=True
    )
    target.required_input_mask = _u32(
        binding.required_input_mask, f"{path}.required_input_mask"
    )
    target.capability_mask = _u32(binding.capability_mask, f"{path}.capability_mask")


def _materialize_legacy_i2_distance(
    target: abi12.TofModelProfile,
    binding: ModelBinding,
    path: str,
    keepalive: list[object],
) -> None:
    """物化调频普通候选使用的 I2DS v886 整数距离公式。"""

    payload = _exact_fields(
        _checked_block(binding.parameters, f"{path}.parameters", SECTION_LEGACY_I2_DISTANCE),
        f"{path}.parameters",
        _LEGACY_I2_DISTANCE_FIELDS,
    )
    route = binding.route
    if route.product_mode is not ProductMode.FREQUENCY_TUNED:
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "I2DS 只允许调频产品")
    if route.signal_class is not SignalClass.NORMAL:
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "I2DS 只允许普通信号路由")
    if (
        binding.model_id != abi12.TOF_DISTANCE_MODEL_LEGACY_I2_BASE
        or binding.model_version != abi12.TOF_LEGACY_I2_DISTANCE_MODEL_VERSION
        or binding.required_input_mask != abi12.TOF_LEGACY_I2_DISTANCE_REQUIRED_INPUT_MASK
    ):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "I2DS 外层模型身份不匹配")

    inner = abi12.TofLegacyI2DistanceParams()
    inner.struct_size = ctypes.sizeof(inner)
    inner.schema_version = abi12.TOF_LEGACY_I2_DISTANCE_PARAMS_SCHEMA_VERSION
    for name in (
        "model_id",
        "model_version",
        "slope_numerator",
        "slope_denominator",
        "rounding_bias",
        "special_stage_min",
        "special_peak_index_min",
        "special_width_min_exclusive_x100",
        "special_width_max_exclusive_x100",
    ):
        setattr(inner, name, _u32(payload[name], f"{path}.parameters.{name}"))
    for name in (
        "special_distance_offset_mm",
        "model_min_mm",
        "model_max_mm",
        "output_min_mm",
        "output_max_mm",
    ):
        setattr(inner, name, _i32(payload[name], f"{path}.parameters.{name}"))
    offsets = _sequence(payload["front_offset_mm"], f"{path}.parameters.front_offset_mm", 3)
    inner.front_offset_mm[:] = tuple(
        _i32(value, f"{path}.parameters.front_offset_mm[{index}]")
        for index, value in enumerate(offsets)
    )
    if inner.model_id != binding.model_id or inner.model_version != binding.model_version:
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "I2DS 内外模型身份不一致")
    if (
        inner.slope_numerator != 2_143_447_740
        or inner.slope_denominator != 10_000_000
        or inner.rounding_bias != 5_000_000
        or tuple(inner.front_offset_mm) != (-1902, -2259, -6321)
        or inner.special_stage_min != int(StageId.S2)
        or inner.special_peak_index_min != 300
        or inner.special_width_min_exclusive_x100 != 0
        or inner.special_width_max_exclusive_x100 != 15
        or inner.special_distance_offset_mm != 3500
        or inner.model_min_mm != 0
        or inner.model_max_mm != abi12.LEGACY_I2_DISTANCE_TEST_OUTPUT_MAX_MM
    ):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "I2DS v886 固定数学身份不匹配")
    if not (
        inner.model_min_mm <= inner.output_min_mm <= inner.output_max_mm <= inner.model_max_mm
    ):
        _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "I2DS 输出范围不在模型范围内")
    _bind_parameter_block(
        target.parameters,
        inner,
        schema_version=abi12.TOF_LEGACY_I2_DISTANCE_PARAMS_SCHEMA_VERSION,
        section_id=abi12.TOF_PARAMETER_SECTION_LEGACY_I2_DISTANCE,
        keepalive=keepalive,
    )


def _materialize_public_i2_distance_v1(
    target: abi12.TofModelProfile,
    binding: ModelBinding,
    path: str,
    keepalive: list[object],
) -> None:
    """物化 PI21：独立于 I2DS v886 的公开前沿线性模型。"""
    payload = _exact_fields(
        _checked_block(binding.parameters, f"{path}.parameters", SECTION_PUBLIC_I2_DISTANCE_V1),
        f"{path}.parameters", _PUBLIC_I2_DISTANCE_V1_FIELDS,
    )
    route = binding.route
    if (route.product_mode is not ProductMode.FREQUENCY_TUNED or
            route.signal_class is not SignalClass.NORMAL or
            binding.model_id != abi12.TOF_DISTANCE_MODEL_I2_PUBLIC_DISTANCE_V1 or
            binding.model_version != abi12.TOF_I2_PUBLIC_DISTANCE_V1_MODEL_VERSION or
            binding.required_input_mask != abi12.TOF_PUBLIC_I2_DISTANCE_REQUIRED_INPUT_MASK):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "PI21 外层路由或模型身份不匹配")
    inner = abi12.TofPublicI2DistanceV1Params()
    inner.struct_size = ctypes.sizeof(inner)
    inner.schema_version = abi12.TOF_PUBLIC_I2_DISTANCE_V1_PARAMS_SCHEMA_VERSION
    for name in ("model_id", "model_version", "slope_numerator", "slope_denominator", "rounding_bias"):
        setattr(inner, name, _u32(payload[name], f"{path}.parameters.{name}", positive=True))
    offsets = _sequence(payload["stage_offset_mm"], f"{path}.parameters.stage_offset_mm", 3)
    inner.stage_offset_mm[:] = tuple(_i32(value, f"{path}.parameters.stage_offset_mm[{index}]") for index, value in enumerate(offsets))
    for name in ("model_min_mm", "model_max_mm", "output_min_mm", "output_max_mm"):
        setattr(inner, name, _i32(payload[name], f"{path}.parameters.{name}"))
    if (inner.model_id != binding.model_id or inner.model_version != binding.model_version or
            inner.slope_denominator == 0 or inner.rounding_bias >= inner.slope_denominator or
            not (inner.model_min_mm <= inner.output_min_mm <= inner.output_max_mm <= inner.model_max_mm)):
        _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "PI21 公式或输出范围非法")
    _bind_parameter_block(target.parameters, inner,
                          schema_version=abi12.TOF_PUBLIC_I2_DISTANCE_V1_PARAMS_SCHEMA_VERSION,
                          section_id=abi12.TOF_PARAMETER_SECTION_PUBLIC_I2_DISTANCE_V1,
                          keepalive=keepalive)


def _materialize_j58_v2_distance(
    target: abi12.TofModelProfile,
    binding: ModelBinding,
    path: str,
    keepalive: list[object],
) -> None:
    """物化 J58 普通/饱和可算六路 J6XF V2 精确位型系数。"""

    payload = _exact_fields(
        _checked_block(
            binding.parameters,
            f"{path}.parameters",
            SECTION_J58_V2_ENERGY6XFIT,
        ),
        f"{path}.parameters",
        _J58_V2_DISTANCE_FIELDS,
    )
    route = binding.route
    if route.product_mode is not ProductMode.VOLTAGE_TUNED:
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "J6XF 只允许调压产品")
    if route.signal_class not in (
        SignalClass.NORMAL,
        SignalClass.SATURATED_CALCULABLE,
    ):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "J6XF 信号类别不支持")
    if (
        binding.model_id != abi12.TOF_DISTANCE_MODEL_J58_V2_ENERGY6XFIT
        or binding.model_version != abi12.TOF_J58_V2_ENERGY6XFIT_MODEL_VERSION
        or binding.required_input_mask
        != abi12.TOF_J58_V2_ENERGY6XFIT_REQUIRED_INPUT_MASK
    ):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "J6XF 外层模型身份不匹配")

    inner = abi12.TofJ58V2Energy6xfitParams()
    inner.struct_size = ctypes.sizeof(inner)
    inner.schema_version = abi12.TOF_J58_V2_ENERGY6XFIT_PARAMS_SCHEMA_VERSION
    inner.model_id = _u32(payload["model_id"], f"{path}.parameters.model_id", positive=True)
    inner.model_version = _u32(
        payload["model_version"], f"{path}.parameters.model_version", positive=True
    )
    inner.product_mode = _u8(payload["product_mode"], f"{path}.parameters.product_mode")
    inner.stage_id = _u8(payload["stage_id"], f"{path}.parameters.stage_id")
    inner.signal_class = _u8(payload["signal_class"], f"{path}.parameters.signal_class")
    inner.coefficient_format = _u8(
        payload["coefficient_format"], f"{path}.parameters.coefficient_format"
    )
    inner.feature_schema_version = _u32(
        payload["feature_schema_version"],
        f"{path}.parameters.feature_schema_version",
        positive=True,
    )
    for name in (
        "pw_limit_bins",
        "pw_class_bins",
        "width_divisor",
        "rounding_bias_numerator",
        "rounding_bias_denominator",
        "output_unit_mm",
    ):
        setattr(inner, name, _u32(payload[name], f"{path}.parameters.{name}", positive=True))
    inner.result_min_exclusive_x01m = _i32(
        payload["result_min_exclusive_x01m"],
        f"{path}.parameters.result_min_exclusive_x01m",
    )
    inner.result_max_inclusive_x01m = _i32(
        payload["result_max_inclusive_x01m"],
        f"{path}.parameters.result_max_inclusive_x01m",
    )
    rows = _sequence(
        payload["coefficient_f32_bits"],
        f"{path}.parameters.coefficient_f32_bits",
        abi12.TOF_J58_V2_WIDTH_CLASS_COUNT,
    )
    for row_index, row in enumerate(rows):
        values = _sequence(
            row,
            f"{path}.parameters.coefficient_f32_bits[{row_index}]",
            abi12.TOF_J58_V2_COEFFICIENT_COUNT,
        )
        for column_index, value in enumerate(values):
            bits = _u32(
                value,
                f"{path}.parameters.coefficient_f32_bits[{row_index}][{column_index}]",
            )
            if bits & 0x7F800000 == 0x7F800000:
                _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "J6XF 系数不能是 NaN 或无穷")
            inner.coefficient_f32_bits[row_index][column_index] = bits
    if (
        inner.model_id != binding.model_id
        or inner.model_version != binding.model_version
        or inner.product_mode != int(route.product_mode)
        or inner.stage_id != int(route.stage_id)
        or inner.signal_class != int(route.signal_class)
        or inner.feature_schema_version != route.feature_schema_version
    ):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "J6XF 内外路由身份不一致")
    if (
        inner.coefficient_format
        != abi12.TOF_J58_V2_COEFFICIENT_FORMAT_IEEE754_BINARY32
        or inner.width_divisor != abi12.TOF_J58_V2_WIDTH_DIVISOR
        or inner.rounding_bias_numerator
        != abi12.TOF_J58_V2_ROUNDING_BIAS_NUMERATOR
        or inner.rounding_bias_denominator
        != abi12.TOF_J58_V2_ROUNDING_BIAS_DENOMINATOR
        or inner.output_unit_mm != abi12.TOF_J58_V2_OUTPUT_UNIT_MM
        or inner.result_min_exclusive_x01m
        != abi12.TOF_J58_V2_RESULT_MIN_EXCLUSIVE_X01M
        or inner.result_max_inclusive_x01m
        != abi12.TOF_J58_V2_RESULT_MAX_INCLUSIVE_X01M
    ):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "J6XF 固定公式常量不匹配")
    if (
        inner.pw_class_bins <= inner.pw_limit_bins
        or inner.pw_class_bins * 100 > 0xFFFFFFFF
    ):
        _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "J6XF 脉宽分档门限非法")
    _bind_parameter_block(
        target.parameters,
        inner,
        schema_version=abi12.TOF_J58_V2_ENERGY6XFIT_PARAMS_SCHEMA_VERSION,
        section_id=abi12.TOF_PARAMETER_SECTION_J58_V2_ENERGY6XFIT,
        keepalive=keepalive,
    )


def _materialize_models(
    profile: abi12.TofRangingProfile,
    models: Sequence[ModelBinding],
    keepalive: list[object],
) -> None:
    """按 ProfileContent 已排序的精确四维路由生成固定容量模型表。"""

    registry = profile.model_registry
    registry.struct_size = ctypes.sizeof(registry)
    registry.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
    registry.capacity = abi12.TOF_RANGING_MAX_MODEL_PROFILES
    if len(models) > registry.capacity:
        _fail(RuntimeProfileErrorCode.VALUE_INVALID, "models", "模型数量超过 ABI12 固定容量")
    for index, binding in enumerate(models):
        if not isinstance(binding, ModelBinding):
            _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, f"models[{index}]", "必须是 ModelBinding")
        path = f"models[{index}]"
        if binding.parameters.section_id not in MODEL_SECTION_IDS:
            _fail(
                RuntimeProfileErrorCode.SECTION_UNSUPPORTED,
                f"{path}.parameters",
                f"未知模型 section: {binding.parameters.section_id}",
            )
        target = registry.items[index]
        _initialize_model_header(target, binding, path)
        if binding.parameters.section_id == SECTION_LEGACY_I2_DISTANCE:
            _materialize_legacy_i2_distance(target, binding, path, keepalive)
        elif binding.parameters.section_id == SECTION_PUBLIC_I2_DISTANCE_V1:
            _materialize_public_i2_distance_v1(target, binding, path, keepalive)
        else:
            _materialize_j58_v2_distance(target, binding, path, keepalive)
    registry.count = len(models)


def _assert_public_i2_s1_identity(profile: abi12.TofRangingProfile) -> None:
    """PWV1 Profile 必须把 Wave/Signal/Accum/Refine/Distance 固定为同一公开链。

    此检查只在 PWV1 激活时生效，Legacy Profile 不会被强制迁移。它让导出的
    Profile、DistanceSolver 路由和 Trace ModelKey 共享同一版本化身份，避免仅把
    旧 i2 公式换名后混入 PUBLIC_SHADOW。
    """

    if int(profile.wave_params.parameters.section_id) != abi12.TOF_PARAMETER_SECTION_PUBLIC_WAVE_V1:
        return
    expected_routes = {
        (stage, abi12.TOF_DISTANCE_MODEL_I2_PUBLIC_DISTANCE_V1,
         abi12.TOF_I2_PUBLIC_DISTANCE_V1_MODEL_VERSION)
        for stage in range(3)
    }
    actual_routes: set[tuple[int, int, int]] = set()
    for stage in range(3):
        signal = profile.signal_params[stage]
        accum = profile.accum_params[stage]
        refine = profile.refine_params[stage]
        # 在线连续帧由 BudgetGuard 管理累加；数据库 RAW_SUM 是硬件已完成累加的
        # 同帧终帧，只能声明为 PreaccumulatedTerminal。两者均为公共 C 正式身份，
        # 不能为了通过回放而把历史终帧伪装成在线累加，也不能放入 Legacy 累加。
        accum_identity = (int(accum.algorithm_id), int(accum.algorithm_version))
        allowed_accum_identities = {
            (TOF_ACCUM_ALGORITHM_BUDGET_GUARD, 1),
            (
                TOF_ACCUM_ALGORITHM_PREACCUMULATED_TERMINAL,
                abi12.TOF_PREACCUMULATED_TERMINAL_ALGORITHM_VERSION,
            ),
        }
        if (int(signal.parameters.section_id) != abi12.TOF_PARAMETER_SECTION_UNIFIED_SIGNAL_THRESHOLD_V1
                or accum_identity not in allowed_accum_identities
                or int(refine.algorithm_id) != TOF_REFINE_ALGORITHM_NONE
                or int(refine.algorithm_version) != 0
                or int(refine.parameters.payload_size) != 0):
            _fail(RuntimeProfileErrorCode.IDENTITY_MISMATCH, f"stage_configs[{stage}]",
                  "PWV1 必须使用 UNIFIED_THRESHOLD_V1、公共在线/预累加终帧 v1 和显式 Refine NONE")
    for index in range(int(profile.model_registry.count)):
        item = profile.model_registry.items[index]
        key = item.model_key
        if int(key.model_id) == abi12.TOF_DISTANCE_MODEL_I2_PUBLIC_DISTANCE_V1:
            if (int(key.product_mode) != abi12.TOF_PRODUCT_MODE_FREQUENCY_TUNED
                    or int(key.signal_class) != abi12.TOF_SIGNAL_CLASS_NORMAL
                    or int(key.model_version) != abi12.TOF_I2_PUBLIC_DISTANCE_V1_MODEL_VERSION
                    or int(item.required_input_mask) != abi12.TOF_PUBLIC_I2_DISTANCE_REQUIRED_INPUT_MASK
                    or int(item.parameters.section_id) != abi12.TOF_PARAMETER_SECTION_PUBLIC_I2_DISTANCE_V1):
                _fail(RuntimeProfileErrorCode.IDENTITY_MISMATCH, f"models[{index}]",
                      "PI21 DistanceSolver 路由、输入或 ParameterBlock 身份不一致")
            actual_routes.add((int(key.stage_id), int(key.model_id), int(key.model_version)))
    if actual_routes != expected_routes:
        _fail(RuntimeProfileErrorCode.IDENTITY_MISMATCH, "models",
              "PWV1 需要 S0/S1/S2 三个正式 PI21 DistanceSolver 注册项")


def _materialize_compensation(
    profile: abi12.TofRangingProfile,
    block: CanonicalBlock,
    keepalive: list[object],
) -> None:
    """严格物化显式 PTC1 或正式 I2CP；缺失块不得生成默认补偿。"""

    target = profile.compensation_params
    target.struct_size = ctypes.sizeof(target)
    target.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
    target.product_mode = profile.product_mode
    path = "global_blocks.COMPENSATION"
    raw_payload = _checked_block(block, path, SECTION_COMPENSATION)
    if not isinstance(raw_payload, Mapping):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "payload 必须是映射")
    if "algorithm_id" not in raw_payload:
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "缺少字段: algorithm_id")
    algorithm_id = _u32(
        raw_payload["algorithm_id"], f"{path}.algorithm_id", positive=True
    )

    # PTC1 只物化显式声明的零残差模型链；白名单不会写入 C 载荷，
    # 而是在物化时逐路由证明其与固定模型注册表完全一致。
    if algorithm_id == abi12.TOF_COMPENSATION_ALGORITHM_EXPLICIT_PASSTHROUGH_V1:
        payload = _exact_fields(raw_payload, path, _PTC1_COMPENSATION_FIELDS)
        target.algorithm_id = algorithm_id
        target.algorithm_version = _u32(
            payload["algorithm_version"],
            f"{path}.algorithm_version",
            positive=True,
        )
        if (
            target.algorithm_version
            != abi12.TOF_EXPLICIT_PASSTHROUGH_ALGORITHM_VERSION
        ):
            _fail(RuntimeProfileErrorCode.SECTION_UNSUPPORTED, path, "当前只支持 PTC1 v1")

        inner = abi12.TofExplicitPassthroughCompensationParams()
        inner.struct_size = ctypes.sizeof(inner)
        inner.schema_version = abi12.TOF_EXPLICIT_PASSTHROUGH_PARAMS_SCHEMA_VERSION
        inner.algorithm_id = target.algorithm_id
        inner.algorithm_version = target.algorithm_version
        inner.product_mode = _u8(payload["product_mode"], f"{path}.product_mode")
        inner.base_model_id = _u32(
            payload["base_model_id"], f"{path}.base_model_id", positive=True
        )
        inner.base_model_version = _u32(
            payload["base_model_version"],
            f"{path}.base_model_version",
            positive=True,
        )
        inner.feature_schema_version = _u32(
            payload["feature_schema_version"],
            f"{path}.feature_schema_version",
            positive=True,
        )
        inner.allowed_signal_class_mask = _u32(
            payload["allowed_signal_class_mask"],
            f"{path}.allowed_signal_class_mask",
            positive=True,
        )
        if (
            inner.product_mode != profile.product_mode
            or inner.product_mode
            not in (
                abi12.TOF_PRODUCT_MODE_FREQUENCY_TUNED,
                abi12.TOF_PRODUCT_MODE_VOLTAGE_TUNED,
            )
        ):
            _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "PTC1 产品身份不匹配")
        if inner.feature_schema_version != abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION:
            _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "PTC1 Feature schema 不匹配")
        if (
            inner.allowed_signal_class_mask
            & ~abi12.TOF_PASSTHROUGH_SIGNAL_CLASS_ALL_KNOWN
        ):
            _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "PTC1 信号位图包含未知或不可算类别")

        raw_whitelist = payload["model_whitelist"]
        if not isinstance(raw_whitelist, (tuple, list)):
            _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, f"{path}.model_whitelist", "必须是数组")
        whitelist = tuple(raw_whitelist)
        if not whitelist or len(whitelist) > abi12.TOF_RANGING_MAX_MODEL_PROFILES:
            _fail(
                RuntimeProfileErrorCode.VALUE_INVALID,
                f"{path}.model_whitelist",
                "必须显式包含 1..12 个模型路由",
            )

        declared_routes: set[tuple[int, ...]] = set()
        represented_signal_mask = 0
        for index, raw_route in enumerate(whitelist):
            route_path = f"{path}.model_whitelist[{index}]"
            values = _exact_fields(
                raw_route, route_path, _PTC1_MODEL_WHITELIST_FIELDS
            )
            product_mode = _u8(values["product_mode"], f"{route_path}.product_mode")
            stage_id = _u8(values["stage_id"], f"{route_path}.stage_id")
            signal_class = _u8(values["signal_class"], f"{route_path}.signal_class")
            base_model_id = _u32(
                values["base_model_id"], f"{route_path}.base_model_id", positive=True
            )
            base_model_version = _u32(
                values["base_model_version"],
                f"{route_path}.base_model_version",
                positive=True,
            )
            feature_schema_version = _u32(
                values["feature_schema_version"],
                f"{route_path}.feature_schema_version",
                positive=True,
            )
            if stage_id not in (0, 1, 2):
                _fail(RuntimeProfileErrorCode.VALUE_INVALID, route_path, "PTC1 阶段只允许 S0/S1/S2")
            if signal_class not in (
                abi12.TOF_SIGNAL_CLASS_NORMAL,
                abi12.TOF_SIGNAL_CLASS_SATURATED_CALCULABLE,
            ):
                _fail(RuntimeProfileErrorCode.VALUE_INVALID, route_path, "PTC1 只允许普通或饱和可算信号")
            signal_bit = 1 << signal_class
            if (
                product_mode != inner.product_mode
                or base_model_id != inner.base_model_id
                or base_model_version != inner.base_model_version
                or feature_schema_version != inner.feature_schema_version
                or not (inner.allowed_signal_class_mask & signal_bit)
            ):
                _fail(
                    RuntimeProfileErrorCode.FIELD_MISMATCH,
                    route_path,
                    "白名单路由与 PTC1 产品、基础模型、Feature schema 或信号位图不一致",
                )
            route = (
                product_mode,
                stage_id,
                signal_class,
                base_model_id,
                base_model_version,
                feature_schema_version,
            )
            if route in declared_routes:
                _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, route_path, "PTC1 白名单路由重复")
            declared_routes.add(route)
            represented_signal_mask |= signal_bit

        registered_routes: set[tuple[int, ...]] = set()
        for index in range(int(profile.model_registry.count)):
            key = profile.model_registry.items[index].model_key
            signal_class = int(key.signal_class)
            if signal_class not in (
                abi12.TOF_SIGNAL_CLASS_NORMAL,
                abi12.TOF_SIGNAL_CLASS_SATURATED_CALCULABLE,
            ):
                continue
            signal_bit = 1 << signal_class
            if (
                int(key.product_mode) == inner.product_mode
                and int(key.model_id) == inner.base_model_id
                and int(key.model_version) == inner.base_model_version
                and int(key.feature_schema_version) == inner.feature_schema_version
                and inner.allowed_signal_class_mask & signal_bit
            ):
                registered_routes.add(
                    (
                        int(key.product_mode),
                        int(key.stage_id),
                        signal_class,
                        int(key.model_id),
                        int(key.model_version),
                        int(key.feature_schema_version),
                    )
                )
        if declared_routes != registered_routes:
            _fail(
                RuntimeProfileErrorCode.IDENTITY_MISMATCH,
                f"{path}.model_whitelist",
                "PTC1 显式白名单与已物化模型注册表路由不完全一致",
            )
        if represented_signal_mask != inner.allowed_signal_class_mask:
            _fail(
                RuntimeProfileErrorCode.FIELD_MISMATCH,
                f"{path}.allowed_signal_class_mask",
                "PTC1 信号位图存在没有白名单模型证明的类别",
            )
        _bind_parameter_block(
            target.parameters,
            inner,
            schema_version=abi12.TOF_EXPLICIT_PASSTHROUGH_PARAMS_SCHEMA_VERSION,
            section_id=abi12.TOF_PARAMETER_SECTION_EXPLICIT_PASSTHROUGH_COMPENSATION,
            keepalive=keepalive,
        )
        return

    if algorithm_id != abi12.TOF_COMPENSATION_ALGORITHM_LEGACY_I2_S0_FREQ_OFFSET:
        _fail(RuntimeProfileErrorCode.SECTION_UNSUPPORTED, path, "未知补偿算法身份")
    payload = _exact_fields(raw_payload, path, _LEGACY_I2_COMPENSATION_FIELDS)
    target.algorithm_id = algorithm_id
    target.algorithm_version = _u32(
        payload["algorithm_version"], f"{path}.algorithm_version", positive=True
    )
    if target.algorithm_version != abi12.TOF_LEGACY_I2_COMPENSATION_ALGORITHM_VERSION:
        _fail(RuntimeProfileErrorCode.SECTION_UNSUPPORTED, path, "当前只支持 I2CP v20260610")
    inner = abi12.TofLegacyI2CompensationParams()
    inner.struct_size = ctypes.sizeof(inner)
    inner.schema_version = abi12.TOF_LEGACY_I2_COMPENSATION_PARAMS_SCHEMA_VERSION
    inner.algorithm_id = target.algorithm_id
    inner.algorithm_version = target.algorithm_version
    inner.base_model_id = _u32(payload["base_model_id"], f"{path}.base_model_id", positive=True)
    inner.base_model_version = _u32(
        payload["base_model_version"], f"{path}.base_model_version", positive=True
    )
    inner.product_mode = _u8(payload["product_mode"], f"{path}.product_mode")
    inner.bucket_count = _u8(payload["bucket_count"], f"{path}.bucket_count")
    inner.explicit_bucket_count = _u8(
        payload["explicit_bucket_count"], f"{path}.explicit_bucket_count"
    )
    inner.fallback_bucket_index = _u8(
        payload["fallback_bucket_index"], f"{path}.fallback_bucket_index"
    )
    if (
        inner.product_mode != profile.product_mode
        or inner.product_mode != abi12.TOF_PRODUCT_MODE_FREQUENCY_TUNED
        or inner.base_model_id != abi12.TOF_DISTANCE_MODEL_LEGACY_I2_BASE
        or inner.base_model_version != abi12.TOF_LEGACY_I2_DISTANCE_MODEL_VERSION
        or inner.bucket_count != abi12.TOF_LEGACY_I2_COMPENSATION_BUCKET_COUNT
        or inner.explicit_bucket_count
        != abi12.TOF_LEGACY_I2_COMPENSATION_EXPLICIT_BUCKET_COUNT
        or inner.fallback_bucket_index
        != abi12.TOF_LEGACY_I2_COMPENSATION_FALLBACK_BUCKET
    ):
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "I2CP 产品、基础模型或桶身份不匹配")
    buckets = _sequence(payload["buckets"], f"{path}.buckets", inner.bucket_count)
    previous_upper = 0
    for index, raw_bucket in enumerate(buckets):
        values = _exact_fields(raw_bucket, f"{path}.buckets[{index}]", _COMPENSATION_BUCKET_FIELDS)
        bucket = inner.buckets[index]
        bucket.lower_inclusive = _u16(
            values["lower_inclusive"], f"{path}.buckets[{index}].lower_inclusive"
        )
        bucket.upper_exclusive = _u16(
            values["upper_exclusive"], f"{path}.buckets[{index}].upper_exclusive"
        )
        bucket.correction_mm = _i32(
            values["correction_mm"], f"{path}.buckets[{index}].correction_mm"
        )
        if index < inner.explicit_bucket_count:
            if bucket.lower_inclusive >= bucket.upper_exclusive:
                _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "I2CP 显式桶必须是非空半开区间")
            if index and bucket.lower_inclusive < previous_upper:
                _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "I2CP 显式桶不能重叠或倒序")
            previous_upper = bucket.upper_exclusive
    inner.clamp_min_mm = _i32(payload["clamp_min_mm"], f"{path}.clamp_min_mm")
    inner.clamp_max_mm = _i32(payload["clamp_max_mm"], f"{path}.clamp_max_mm")
    if inner.clamp_min_mm > inner.clamp_max_mm:
        _fail(RuntimeProfileErrorCode.VALUE_INVALID, path, "I2CP 夹紧下限不能大于上限")
    inner.source_block_sha256[:] = _sha256_bytes(
        payload["source_block_sha256"], f"{path}.source_block_sha256"
    )
    inner.parameter_set_sha256[:] = _sha256_bytes(
        payload["parameter_set_sha256"], f"{path}.parameter_set_sha256"
    )
    actual_buckets = tuple(
        (int(bucket.lower_inclusive), int(bucket.upper_exclusive), int(bucket.correction_mm))
        for bucket in inner.buckets
    )
    if actual_buckets != _I2CP_EXPECTED_BUCKETS:
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "I2CP 桶表与正式参数族不一致")
    if inner.clamp_min_mm != 0 or inner.clamp_max_mm != 2_000_000:
        _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, path, "I2CP 固定夹紧范围不匹配")
    if (
        bytes(inner.source_block_sha256).hex().upper() != _I2CP_SOURCE_BLOCK_SHA256
        or bytes(inner.parameter_set_sha256).hex().upper()
        != _I2CP_PARAMETER_SET_SHA256
    ):
        _fail(RuntimeProfileErrorCode.IDENTITY_MISMATCH, path, "I2CP 正式来源或参数摘要不匹配")
    _bind_parameter_block(
        target.parameters,
        inner,
        schema_version=abi12.TOF_LEGACY_I2_COMPENSATION_PARAMS_SCHEMA_VERSION,
        section_id=abi12.TOF_PARAMETER_SECTION_LEGACY_I2_COMPENSATION,
        keepalive=keepalive,
    )


def _structure_bytes(value: ctypes.Structure) -> bytes:
    return ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))


def _runtime_parameter_blocks(
    profile: abi12.TofRangingProfile,
) -> tuple[tuple[str, abi12.TofParameterBlock], ...]:
    """枚举运行图内全部内容块，顺序与公共运行图摘要函数保持一致。"""

    rows: list[tuple[str, abi12.TofParameterBlock]] = []
    for stage in range(3):
        rows.append((f"stage_policies[{stage}]", profile.stage_policies[stage].parameters))
    rows.append(("wave_params", profile.wave_params.parameters))
    for name in ("signal_params", "accum_params", "refine_params", "environment_params"):
        values = getattr(profile, name)
        for stage in range(3):
            rows.append((f"{name}[{stage}]", values[stage].parameters))
    for index in range(abi12.TOF_RANGING_MAX_MODEL_PROFILES):
        rows.append((f"model_registry.items[{index}]", profile.model_registry.items[index].parameters))
    rows.append(("compensation_params", profile.compensation_params.parameters))
    return tuple(rows)


def _payload_bytes(path: str, block: abi12.TofParameterBlock) -> bytes:
    size = int(block.payload_size)
    if size == 0:
        return b""
    if not block.payload:
        _fail(RuntimeProfileErrorCode.RUNTIME_TAMPERED, path, "非零载荷长度对应空指针")
    return ctypes.string_at(block.payload, size)


def _runtime_payload_snapshot(
    profile: abi12.TofRangingProfile,
) -> tuple[tuple[str, bytes], ...]:
    return tuple((path, _payload_bytes(path, block)) for path, block in _runtime_parameter_blocks(profile))


_RUNTIME_PROFILE_PROOF = object()


class RuntimeProfileHandle:
    """拥有 ABI Profile 及全部借用载荷，并在每次取用前执行防篡改复验。"""

    __slots__ = (
        "_profile_content",
        "_ctypes_profile",
        "_keepalive",
        "_content_sha256",
        "_content_crc32",
        "_profile_version",
        "_runtime_graph_sha256",
        "_outer_snapshot",
        "_payload_snapshot",
        "_identity",
        "_proof",
        "_batch_lock",
        "_batch_owner",
        "_batch_depth",
    )

    def __init__(
        self,
        profile_content: ProfileContent,
        ctypes_profile: abi12.TofRangingProfile,
        keepalive: tuple[object, ...],
        runtime_graph_sha256: str,
        *,
        proof: object,
    ) -> None:
        if proof is not _RUNTIME_PROFILE_PROOF:
            raise RuntimeProfileMaterializationError(
                RuntimeProfileErrorCode.IDENTITY_MISMATCH,
                "RuntimeProfileHandle",
                "Handle 只能由 materialize_runtime_profile 创建",
            )
        self._profile_content = profile_content
        self._ctypes_profile = ctypes_profile
        self._keepalive = keepalive
        self._content_sha256 = profile_content.content_sha256
        self._content_crc32 = profile_content.content_crc32
        self._profile_version = profile_content.profile_version
        self._runtime_graph_sha256 = runtime_graph_sha256
        self._outer_snapshot = _structure_bytes(ctypes_profile)
        self._payload_snapshot = _runtime_payload_snapshot(ctypes_profile)
        self._identity = MappingProxyType(
            {
                "content_sha256": self._content_sha256,
                "content_crc32": self._content_crc32,
                "profile_version": self._profile_version,
                "runtime_profile_graph_sha256": self._runtime_graph_sha256,
            }
        )
        self._proof = proof
        self._batch_lock = threading.RLock()
        self._batch_owner = 0
        self._batch_depth = 0
        # ctypes 视图本身可被调用方暂存；反向所有权标记让 ABI 入口即使收到该别名，
        # 也能在进入原生 DLL 前回到本 Handle 复验外层与全部 payload。
        setattr(self._ctypes_profile, "_tof_runtime_profile_owner", self)

    @property
    def profile_content(self) -> ProfileContent:
        self.assert_integrity()
        return self._profile_content

    def borrow_ctypes_profile(
        self, _runtime: abi12.Abi12Runtime | None = None
    ) -> abi12.TofRangingProfile:
        """完成一次递归复验后借出会话期 ctypes 视图。"""

        self.assert_integrity()
        return self._ctypes_profile

    @property
    def ctypes_profile(self) -> abi12.TofRangingProfile:
        return self.borrow_ctypes_profile()

    @property
    def keepalive(self) -> tuple[object, ...]:
        # 不向调用方暴露可变 ctypes payload；Handle 自身已经拥有完整 keepalive 集合。
        self.assert_integrity()
        return (self,)

    @property
    def content_sha256(self) -> str:
        self.assert_integrity()
        return self._content_sha256

    @property
    def content_crc32(self) -> int:
        self.assert_integrity()
        return self._content_crc32

    @property
    def profile_version(self) -> int:
        self.assert_integrity()
        return self._profile_version

    @property
    def runtime_profile_graph_sha256(self) -> str:
        self.assert_integrity()
        return self._runtime_graph_sha256

    @property
    def identity(self) -> Mapping[str, Any]:
        self.assert_integrity()
        return self._identity

    def assert_integrity(self) -> None:
        """递归重验持久化内容、外层字节、载荷字节和确定性运行图。"""

        # 同一线程的只读批量会话已在入口完成全量校验，并由RLock保证
        # 会话嵌套顺序；逐帧ABI调用只做线程所有权检查，避免重复规范化
        # 整个Profile。退出批量会话时会再次执行完整校验。
        if (self._batch_depth > 0 and
                self._batch_owner == threading.get_ident()):
            return
        self._assert_integrity_full()

    def _assert_integrity_full(self) -> None:
        """执行一次完整内容、载荷和运行图校验。"""

        if self._proof is not _RUNTIME_PROFILE_PROOF:
            _fail(RuntimeProfileErrorCode.RUNTIME_TAMPERED, "RuntimeProfileHandle", "内部证明失效")
        try:
            self._profile_content.assert_integrity()
        except ProfileContractError as exc:
            _fail(RuntimeProfileErrorCode.IDENTITY_MISMATCH, "profile_content", str(exc))
        profile = self._ctypes_profile
        if bytes(profile.profile_hash) != bytes.fromhex(self._content_sha256):
            _fail(RuntimeProfileErrorCode.RUNTIME_TAMPERED, "profile_hash", "ABI Profile 内容身份已改变")
        if int(profile.profile_version) != self._profile_version:
            _fail(RuntimeProfileErrorCode.RUNTIME_TAMPERED, "profile_version", "ABI Profile 版本已改变")
        if _structure_bytes(profile) != self._outer_snapshot:
            _fail(RuntimeProfileErrorCode.RUNTIME_TAMPERED, "ctypes_profile", "ABI Profile 外层字节已改变")
        if _runtime_payload_snapshot(profile) != self._payload_snapshot:
            _fail(RuntimeProfileErrorCode.RUNTIME_TAMPERED, "parameters", "运行时参数载荷已改变")
        try:
            graph = _runtime_profile_graph_sha256(profile)
        except ProfileBindingError as exc:
            _fail(RuntimeProfileErrorCode.RUNTIME_TAMPERED, "runtime_graph", str(exc))
        if graph != self._runtime_graph_sha256:
            _fail(RuntimeProfileErrorCode.RUNTIME_TAMPERED, "runtime_graph", "运行图身份已改变")

    @contextmanager
    def readonly_batch(self):
        """锁定一次只读批量调用，入口和出口各完整校验一次。

        该优化只减少Python绑定层重复校验，不缓存或替换任何公共C结果；
        Profile在批量期间仍由同一Handle持有，退出前篡改会失败关闭。
        """

        with self._batch_lock:
            owner = threading.get_ident()
            if self._batch_depth == 0:
                self._assert_integrity_full()
                self._batch_owner = owner
            elif self._batch_owner != owner:
                raise RuntimeProfileMaterializationError(
                    RuntimeProfileErrorCode.RUNTIME_TAMPERED,
                    "RuntimeProfileHandle", "只读批量会话跨线程复用",
                )
            self._batch_depth += 1
            try:
                yield self
            finally:
                self._batch_depth -= 1
                if self._batch_depth == 0:
                    self._batch_owner = 0
                    self._assert_integrity_full()


class InstalledProviderProfileHandle:
    """借用固件生成Provider的静态const Profile，并在每次调用前复验完整运行图。"""

    __slots__ = (
        "_runtime", "_provider_pointer", "_ctypes_profile", "_manifest",
        "_content_sha256", "_content_crc32", "_profile_version",
        "_runtime_graph_sha256", "_outer_snapshot", "_payload_snapshot",
    )

    def __init__(
        self,
        runtime: abi12.Abi12Runtime,
        manifest: Mapping[str, Any],
        provider_symbol: str,
    ) -> None:
        if not isinstance(runtime, abi12.Abi12Runtime):
            _fail(RuntimeProfileErrorCode.INPUT_INCOMPLETE, "runtime", "必须是公共C运行时")
        if not isinstance(manifest, Mapping):
            _fail(RuntimeProfileErrorCode.INPUT_INCOMPLETE, "manifest", "必须是安装Manifest对象")
        profile_meta = manifest.get("profile")
        target_meta = manifest.get("target")
        stage_rows = manifest.get("stage_configs")
        if not isinstance(profile_meta, Mapping) or not isinstance(target_meta, Mapping):
            _fail(RuntimeProfileErrorCode.INPUT_INCOMPLETE, "manifest", "缺Profile或目标身份")
        if not isinstance(stage_rows, Sequence) or len(stage_rows) != 3:
            _fail(RuntimeProfileErrorCode.INPUT_INCOMPLETE, "manifest.stage_configs", "必须是三段")
        if (
            manifest.get("candidate_status") != "H1_DIAGNOSTIC_GIT_COPY_ONLY_NOT_FLASHED"
            or manifest.get("evidence_scope") != "H1_DIAGNOSTIC_ONLY"
            or manifest.get("execution_mode") != "PUBLIC_SHADOW"
            or manifest.get("flash_policy") != "PROHIBITED"
            or profile_meta.get("provenance_scope") != "SYNTHETIC"
            or profile_meta.get("release_policy") != "NEVER"
            or target_meta.get("provider_symbol") != provider_symbol
        ):
            _fail(RuntimeProfileErrorCode.IDENTITY_MISMATCH, "manifest", "诊断Provider安全身份不闭合")

        pointer = runtime._borrow_const_profile_provider(provider_symbol)
        profile = pointer.contents
        expected_sha = str(profile_meta.get("content_sha256") or "").upper()
        expected_crc = int(profile_meta.get("content_crc32") or 0)
        expected_version = int(profile_meta.get("profile_version") or 0)
        if (
            len(expected_sha) != 64
            or int(profile.struct_size) != ctypes.sizeof(abi12.TofRangingProfile)
            or int(profile.schema_version) != abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
            or int(profile.profile_version) != expected_version
            or int(profile.product_mode) != int(profile_meta.get("product_mode"))
            or bytes(profile.profile_hash).hex().upper() != expected_sha
            or int(runtime.identity["abi_version"]) != int(profile_meta.get("abi_version"))
        ):
            _fail(RuntimeProfileErrorCode.IDENTITY_MISMATCH, "provider.profile", "外层Profile身份不一致")
        for stage_id, row in enumerate(stage_rows):
            config = profile.stage_configs[stage_id]
            if (
                not isinstance(row, Mapping)
                or int(config.stage_id) != stage_id
                or int(config.profile_version) != expected_version
                or bytes(config.stage_config_hash).hex().upper()
                != str(row.get("stage_config_hash") or "").upper()
            ):
                _fail(
                    RuntimeProfileErrorCode.IDENTITY_MISMATCH,
                    f"provider.stage_configs[{stage_id}]",
                    "阶段配置身份不一致",
                )
        for path, block in _runtime_parameter_blocks(profile):
            payload = _payload_bytes(path, block)
            if payload and (zlib.crc32(payload) & 0xFFFFFFFF) != int(block.payload_crc32):
                _fail(RuntimeProfileErrorCode.IDENTITY_MISMATCH, path, "ParameterBlock CRC32不一致")
        _assert_public_i2_s1_identity(profile)
        try:
            graph_sha = _runtime_profile_graph_sha256(profile)
        except ProfileBindingError as exc:
            _fail(RuntimeProfileErrorCode.IDENTITY_MISMATCH, "provider.runtime_graph", str(exc))

        self._runtime = runtime
        self._provider_pointer = pointer
        self._ctypes_profile = profile
        self._manifest = MappingProxyType(dict(manifest))
        self._content_sha256 = expected_sha
        self._content_crc32 = expected_crc
        self._profile_version = expected_version
        self._runtime_graph_sha256 = graph_sha
        self._outer_snapshot = _structure_bytes(profile)
        self._payload_snapshot = _runtime_payload_snapshot(profile)
        setattr(self._ctypes_profile, "_tof_runtime_profile_owner", self)
        self.assert_integrity()

    def borrow_ctypes_profile(
        self, runtime: abi12.Abi12Runtime | None = None
    ) -> abi12.TofRangingProfile:
        if runtime is not None and runtime is not self._runtime:
            _fail(RuntimeProfileErrorCode.IDENTITY_MISMATCH, "runtime", "Provider不属于该DLL")
        self.assert_integrity()
        return self._ctypes_profile

    @property
    def identity(self) -> Mapping[str, Any]:
        self.assert_integrity()
        return MappingProxyType({
            "content_sha256": self._content_sha256,
            "content_crc32": self._content_crc32,
            "profile_version": self._profile_version,
            "runtime_profile_graph_sha256": self._runtime_graph_sha256,
        })

    def assert_integrity(self) -> None:
        profile = self._ctypes_profile
        if (
            bytes(profile.profile_hash).hex().upper() != self._content_sha256
            or int(profile.profile_version) != self._profile_version
            or _structure_bytes(profile) != self._outer_snapshot
            or _runtime_payload_snapshot(profile) != self._payload_snapshot
        ):
            _fail(RuntimeProfileErrorCode.RUNTIME_TAMPERED, "provider", "静态Profile或载荷已改变")
        try:
            graph = _runtime_profile_graph_sha256(profile)
        except ProfileBindingError as exc:
            _fail(RuntimeProfileErrorCode.RUNTIME_TAMPERED, "provider.runtime_graph", str(exc))
        if graph != self._runtime_graph_sha256:
            _fail(RuntimeProfileErrorCode.RUNTIME_TAMPERED, "provider.runtime_graph", "运行图身份已改变")


def borrow_installed_provider_profile(
    runtime: abi12.Abi12Runtime,
    manifest: Mapping[str, Any],
    provider_symbol: str,
) -> InstalledProviderProfileHandle:
    """建立固件生成Provider到现有公共C回放入口的唯一只读边界。"""

    return InstalledProviderProfileHandle(runtime, manifest, provider_symbol)


def materialize_runtime_profile(profile_content: ProfileContent) -> RuntimeProfileHandle:
    """把完整权威配方一次性物化为带所有权、防篡改的 ABI12 Handle。"""

    if type(profile_content) is not ProfileContent:
        _fail(RuntimeProfileErrorCode.INPUT_INCOMPLETE, "profile_content", "必须是精确 ProfileContent")
    try:
        profile_content.assert_integrity()
    except ProfileContractError as exc:
        _fail(RuntimeProfileErrorCode.IDENTITY_MISMATCH, "profile_content", str(exc))

    profile = abi12.TofRangingProfile()
    profile.struct_size = ctypes.sizeof(profile)
    profile.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
    profile.profile_version = profile_content.profile_version
    profile.product_mode = int(profile_content.product_mode)
    profile.capability_mask = profile_content.capability_mask
    profile.profile_hash[:] = bytes.fromhex(profile_content.content_sha256)
    global_blocks = _global_block_map(profile_content)
    keepalive: list[object] = []

    for stage, stage_profile in enumerate(profile_content.stage_configs):
        if int(stage_profile.stage_id) != stage:
            _fail(RuntimeProfileErrorCode.FIELD_MISMATCH, f"stage_configs[{stage}]", "阶段顺序不是 S0/S1/S2")
        blocks = _stage_block_map(stage_profile, f"stage_configs[{stage}]")
        prefix = f"stage_configs[{stage}].parameter_blocks"
        _materialize_stage_config(
            profile,
            stage_profile,
            _checked_block(blocks[SECTION_STAGE_RUNTIME], f"{prefix}.STAGE_RUNTIME", SECTION_STAGE_RUNTIME),
            stage,
            f"{prefix}.STAGE_RUNTIME",
        )
        _materialize_near_field(profile, blocks[SECTION_NEAR_FIELD], stage, f"{prefix}.NEAR_FIELD")
        _materialize_policy(
            profile,
            blocks[SECTION_STAGE_POLICY],
            stage_profile,
            stage,
            f"{prefix}.STAGE_POLICY",
            keepalive,
        )
        _materialize_signal(
            profile, blocks[SECTION_SIGNAL_JUDGE], profile_content.product_mode,
            stage, f"{prefix}.SIGNAL_JUDGE", keepalive
        )
        _materialize_accumulation(profile, blocks[SECTION_ACCUMULATION], stage, f"{prefix}.ACCUMULATION", keepalive)
        _materialize_refine(profile, blocks[SECTION_REFINE], stage, f"{prefix}.REFINE", keepalive)
        _materialize_environment(profile, blocks[SECTION_ENVIRONMENT], stage, f"{prefix}.ENVIRONMENT", keepalive)
        _materialize_stage_features(
            profile,
            blocks[SECTION_STAGE_FEATURES],
            stage_profile,
            stage,
            f"{prefix}.STAGE_FEATURES",
        )

    algorithm_max_samples = _materialize_wave(
        profile,
        global_blocks[SECTION_WAVE_PROCESS],
        "global_blocks.WAVE_PROCESS",
        keepalive,
    )
    for stage in range(3):
        wave_count_path = f"stage_configs[{stage}].stage_config.wave_sample_count"
        if profile.stage_configs[stage].wave_sample_count > profile.wave_params.max_samples:
            _fail(RuntimeProfileErrorCode.VALUE_INVALID, wave_count_path, "阶段点数超过 Wave 外层容量")
        if profile.stage_configs[stage].wave_sample_count > algorithm_max_samples:
            _fail(
                RuntimeProfileErrorCode.VALUE_INVALID,
                wave_count_path,
                "阶段点数超过当前 Wave 算法容量",
            )
    _materialize_models(profile, profile_content.models, keepalive)
    _assert_public_i2_s1_identity(profile)
    _materialize_compensation(profile, global_blocks[SECTION_COMPENSATION], keepalive)

    try:
        graph_sha256 = _runtime_profile_graph_sha256(profile)
    except ProfileBindingError as exc:
        _fail(RuntimeProfileErrorCode.IDENTITY_MISMATCH, "runtime_graph", str(exc))
    handle = RuntimeProfileHandle(
        profile_content,
        profile,
        tuple(keepalive),
        graph_sha256,
        proof=_RUNTIME_PROFILE_PROOF,
    )
    handle.assert_integrity()
    return handle
