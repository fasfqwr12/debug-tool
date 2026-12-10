"""统一 ToF 公共 C 当前 ABI 的生产 ctypes 绑定。

本模块只加载精确 DLL、核对完整 ABI/schema/结构布局并绑定唯一生产入口。
它不读取数据库、不训练参数，也不会在失败时回退旧 i2 单帧 DLL。
"""

from __future__ import annotations

import ctypes
import hashlib
import operator
import weakref
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Dict, Mapping, Sequence, Type, TypeVar


TOF_RANGING_ABI_VERSION = 13
TOF_RANGING_PROFILE_SCHEMA_VERSION = 11
TOF_RANGING_FEATURE_SCHEMA_VERSION = 8
TOF_RANGING_TRACE_SCHEMA_VERSION = 7
TOF_TRACE_WIRE_SCHEMA_VERSION = 2
TOF_TRACE_WIRE_HEADER_BYTES = 192
TOF_TRACE_WIRE_MAX_CHUNK_BYTES = 192
TOF_TRACE_WIRE_FRAME_SECTION_COUNT = 10
TOF_TRACE_WIRE_SESSION_SECTION_COUNT = 1
TOF_TRACE_WIRE_MAXIMUM_FRAME_RECORD_BYTES = 2212
TOF_TRACE_WIRE_SESSION_RECORD_BYTES = 240
TOF_TRACE_WIRE_LAYOUT_SIGNATURE_CRC32 = 1904112990
TOF_RANGING_NEAR_FIELD_SCHEMA_VERSION = 1
TOF_RANGING_MODEL_SCHEMA_VERSION = 1
TOF_RANGING_MAX_SAMPLES = 2700
TOF_RANGING_MAX_CANDIDATES = 8
TOF_RANGING_MAX_TRACE_STEPS = 16
TOF_RANGING_MAX_MODEL_PROFILES = 12
TOF_STAGE_S2 = 2
TOF_STAGE_POLICY_FEATURE_FREQUENCY_POSITION = 1 << 3
TOF_STAGE_FREQUENCY_AXIS_NONE = 0
TOF_STAGE_FREQUENCY_AXIS_HZ = 1
TOF_STAGE_FREQUENCY_AXIS_CONTROL_CODE = 2
TOF_WAVEFORM_RAW_SUM = 1
TOF_METADATA_NONE = 1
TOF_PARAMETER_SECTION_LEGACY_I2_WAVE = 0x49325756
TOF_LEGACY_I2_WAVE_PARAMS_SCHEMA_VERSION = 1
TOF_WAVE_ALGORITHM_LEGACY_I2_V886 = 1
TOF_LEGACY_I2_WAVE_ALGORITHM_VERSION = 886
TOF_LEGACY_I2_WAVE_MAX_SAMPLES = 1600
TOF_LEGACY_I2_WAVE_MAX_CANDIDATES = 4
TOF_PARAMETER_SECTION_PUBLIC_WAVE_V1 = 0x50575631
TOF_PUBLIC_WAVE_V1_PARAMS_SCHEMA_VERSION = 1
TOF_WAVE_ALGORITHM_PUBLIC_V1 = 2
TOF_PUBLIC_WAVE_V1_ALGORITHM_VERSION = 1
TOF_PARAMETER_SECTION_LEGACY_I2_SIGNAL = 0x49325347
TOF_LEGACY_I2_SIGNAL_PARAMS_SCHEMA_VERSION = 1
TOF_SIGNAL_ALGORITHM_LEGACY_I2_V886 = 1
TOF_LEGACY_I2_SIGNAL_ALGORITHM_VERSION = 886
TOF_PARAMETER_SECTION_UNIFIED_SIGNAL_THRESHOLD_V1 = 0x55534731
TOF_UNIFIED_SIGNAL_THRESHOLD_PARAMS_SCHEMA_VERSION = 1
TOF_SIGNAL_ALGORITHM_UNIFIED_THRESHOLD_V1 = 2
TOF_UNIFIED_SIGNAL_THRESHOLD_ALGORITHM_VERSION = 1
TOF_SIGNAL_SATURATION_OBSERVE_ONLY = 1
TOF_SIGNAL_SATURATION_MODEL_ROUTED = 2
TOF_PARAMETER_SECTION_STAGE_POLICY_INDEPENDENT_GATES_V1 = 0x53544732
TOF_STAGE_POLICY_INDEPENDENT_GATES_V1_PARAMS_SCHEMA_VERSION = 1
TOF_STAGE_POLICY_INDEPENDENT_GATES_V1 = 2
TOF_STAGE_POLICY_INDEPENDENT_GATES_V1_VERSION = 1
TOF_RANGING_ACCUM_TRACK_COUNT = 8
TOF_PARAMETER_SECTION_LEGACY_I2_ACCUM = 0x49324143
TOF_LEGACY_I2_ACCUM_PARAMS_SCHEMA_VERSION = 1
TOF_ACCUM_ALGORITHM_LEGACY_I2 = 2
TOF_ACCUM_ALGORITHM_PREACCUMULATED_TERMINAL = 3
TOF_PREACCUMULATED_TERMINAL_ALGORITHM_VERSION = 1
TOF_LEGACY_I2_ACCUM_ALGORITHM_VERSION = 886
TOF_LEGACY_I2_ACCUM_PROFILE_ID = 852
TOF_LEGACY_I2_ACCUM_MAX_CANDIDATES = 4
TOF_PARAMETER_SECTION_LEGACY_I2_REFINE = 0x49325246
TOF_LEGACY_I2_REFINE_PARAMS_SCHEMA_VERSION = 1
TOF_REFINE_ALGORITHM_LEGACY_I2_RUN365 = 1
TOF_LEGACY_I2_REFINE_ALGORITHM_VERSION = 886
TOF_LEGACY_I2_REFINE_PROFILE_ID = 852
TOF_LEGACY_I2_REFINE_MAX_SAMPLES = 1600
TOF_LEGACY_I2_REFINE_TEMPLATE = (-3, -2, -1, 1, 4, 6, 4, 1, -1, -2, -3)
TOF_CANDIDATE_QUALITY_LEGACY_PRIMARY = 1 << 0
TOF_CANDIDATE_QUALITY_LEGACY_SATURATION_OBSERVED = 1 << 2
TOF_CANDIDATE_GATE_SIGNAL = 1 << 0
TOF_CANDIDATE_GATE_SHAPE = 1 << 1
TOF_REASON_NONE = 0
TOF_REASON_SIGNAL_UNUSABLE = 3
TOF_INVALID_INDEX = 0xFFFFFFFF
TOF_ACCUM_ACTION_NONE = 0
TOF_ACCUM_ACTION_CONTINUE = 1
TOF_ACCUM_ACTION_ACCEPT = 2
TOF_ACCUM_ACTION_REJECT_AT_CAP = 3
TOF_ACCUM_ACTION_ERROR = 0xFF
TOF_ACCUM_REASON_PREACCUMULATED_TERMINAL = 16
TOF_PARAMETER_SECTION_LEGACY_I2_DISTANCE = 0x49324453
TOF_LEGACY_I2_DISTANCE_PARAMS_SCHEMA_VERSION = 1
TOF_DISTANCE_MODEL_LEGACY_I2_BASE = 1
TOF_LEGACY_I2_DISTANCE_MODEL_VERSION = 886
TOF_LEGACY_I2_DISTANCE_REQUIRED_INPUT_MASK = (1 << 0) | (1 << 1) | (1 << 4)
TOF_PARAMETER_SECTION_J58_V2_ENERGY6XFIT = 0x4A365846
TOF_J58_V2_ENERGY6XFIT_PARAMS_SCHEMA_VERSION = 1
TOF_DISTANCE_MODEL_J58_V2_ENERGY6XFIT = 2
TOF_J58_V2_ENERGY6XFIT_MODEL_VERSION = 2
TOF_J58_V2_WIDTH_CLASS_COUNT = 3
TOF_J58_V2_COEFFICIENT_COUNT = 8
TOF_J58_V2_COEFFICIENT_FORMAT_IEEE754_BINARY32 = 1
TOF_J58_V2_WIDTH_DIVISOR = 1000
TOF_J58_V2_ROUNDING_BIAS_NUMERATOR = 4
TOF_J58_V2_ROUNDING_BIAS_DENOMINATOR = 10
TOF_J58_V2_OUTPUT_UNIT_MM = 100
TOF_J58_V2_RESULT_MIN_EXCLUSIVE_X01M = 0
TOF_J58_V2_RESULT_MAX_INCLUSIVE_X01M = 65535
TOF_J58_V2_ENERGY6XFIT_REQUIRED_INPUT_MASK = (1 << 0) | (1 << 5)
TOF_PRODUCT_MODE_FREQUENCY_TUNED = 1
TOF_PRODUCT_MODE_VOLTAGE_TUNED = 2
TOF_SIGNAL_CLASS_UNKNOWN = 0
TOF_SIGNAL_CLASS_NORMAL = 1
TOF_SIGNAL_CLASS_SATURATED_CALCULABLE = 2
TOF_SIGNAL_CLASS_SATURATED_UNCALCULABLE = 3
TOF_SIGNAL_REAL_NORMAL = 4
TOF_SIGNAL_REAL_SATURATED_CALCULABLE = 5
TOF_SIGNAL_REAL_SATURATED_UNCALCULABLE = 6
TOF_SATURATION_NONE = 0
TOF_TARGET_BEST = 0
LEGACY_I2_DISTANCE_TEST_OUTPUT_MAX_MM = 2_000_000
TOF_PARAMETER_SECTION_PUBLIC_I2_DISTANCE_V1 = 0x50493231
TOF_PUBLIC_I2_DISTANCE_V1_PARAMS_SCHEMA_VERSION = 1
# i2 公共 DistanceSolver 的正式非 Legacy 身份；与 PI21 C 载荷、Trace 键一致。
TOF_DISTANCE_MODEL_I2_PUBLIC_DISTANCE_V1 = 3
TOF_I2_PUBLIC_DISTANCE_V1_MODEL_VERSION = 1
# 保留旧 Python 名称，只允许作为兼容导入，不能创建另一条路由。
TOF_DISTANCE_MODEL_PUBLIC_I2_V1 = TOF_DISTANCE_MODEL_I2_PUBLIC_DISTANCE_V1
TOF_PUBLIC_I2_DISTANCE_MODEL_VERSION = TOF_I2_PUBLIC_DISTANCE_V1_MODEL_VERSION
TOF_PUBLIC_I2_DISTANCE_REQUIRED_INPUT_MASK = (1 << 0) | (1 << 1)
LEGACY_I2_ACCUM_SOURCE_SHA256 = bytes.fromhex(
    "9bc4b36a7f00ed8dec53496a91428b4c39afbb9fb8d0a0912c1fa0a766fd17f3"
)
LEGACY_I2_ACCUM_PARAMETER_SHA256 = bytes.fromhex(
    "6e22e847b35db168abfe1b6e3ba3d93a306f832de265e6e34106a212e811ae55"
)
LEGACY_I2_REFINE_SOURCE_SHA256 = LEGACY_I2_ACCUM_SOURCE_SHA256
LEGACY_I2_REFINE_PARAMETER_SHA256 = bytes.fromhex(
    "306f421695a6a416e1f1e105b6838b248745e68685310b3ffd73cda407e5c221"
)

# 环境前缀散射和产品级补偿载荷属于 ABI12 Profile 运行图的一部分。
# 上位机物化器必须逐字段生成这些结构，不能借用测试 fixture 或隐藏默认值。
TOF_PARAMETER_SECTION_ENVIRONMENT_PREFIX_SCATTER = 0x454E5631
TOF_ENV_PREFIX_SCATTER_PARAMS_SCHEMA_VERSION = 1
TOF_ENV_ALGORITHM_PREFIX_SCATTER_V1 = 1
TOF_ENV_ALGORITHM_PREFIX_SCATTER_VERSION = 1
TOF_ENV_CAPABILITY_NONE = 0
TOF_ENV_CAPABILITY_PREFIX_SCATTER_V1 = 1 << 0
TOF_ENV_ACTION_RETRY_STAGE = 3
TOF_ENV_ACTION_NEXT_STAGE = 4
TOF_PARAMETER_SECTION_LEGACY_I2_COMPENSATION = 0x49324350
TOF_LEGACY_I2_COMPENSATION_PARAMS_SCHEMA_VERSION = 1
TOF_LEGACY_I2_COMPENSATION_ALGORITHM_VERSION = 20260610
TOF_LEGACY_I2_COMPENSATION_BUCKET_COUNT = 8
TOF_LEGACY_I2_COMPENSATION_EXPLICIT_BUCKET_COUNT = 7
TOF_LEGACY_I2_COMPENSATION_FALLBACK_BUCKET = 7
TOF_COMPENSATION_ALGORITHM_NONE = 0
TOF_COMPENSATION_ALGORITHM_LEGACY_I2_S0_FREQ_OFFSET = 1
TOF_COMPENSATION_ALGORITHM_EXPLICIT_PASSTHROUGH_V1 = 2
TOF_COMPENSATION_REASON_NONE = 0
TOF_COMPENSATION_REASON_BUCKET_MATCH = 1
TOF_COMPENSATION_REASON_FALLBACK = 2
TOF_COMPENSATION_REASON_STAGE_BYPASS = 3
TOF_COMPENSATION_REASON_INVALID_INPUT = 4
TOF_COMPENSATION_REASON_EXPLICIT_PASSTHROUGH = 5
TOF_COMPENSATION_BUCKET_NONE = 0xFF
TOF_PARAMETER_SECTION_EXPLICIT_PASSTHROUGH_COMPENSATION = 0x50544331
TOF_EXPLICIT_PASSTHROUGH_PARAMS_SCHEMA_VERSION = 1
TOF_EXPLICIT_PASSTHROUGH_ALGORITHM_VERSION = 1
TOF_PASSTHROUGH_SIGNAL_CLASS_NORMAL_MASK = 1 << TOF_SIGNAL_CLASS_NORMAL
TOF_PASSTHROUGH_SIGNAL_CLASS_SATURATED_MASK = (
    1 << TOF_SIGNAL_CLASS_SATURATED_CALCULABLE
)
TOF_PASSTHROUGH_SIGNAL_CLASS_ALL_KNOWN = (
    TOF_PASSTHROUGH_SIGNAL_CLASS_NORMAL_MASK
    | TOF_PASSTHROUGH_SIGNAL_CLASS_SATURATED_MASK
)

# 旧 S2 DLL 在精修坐标中补了固定 8 bin；公共核心只读取标准帧物理零点。
LEGACY_S2_PHYSICAL_OFFSET_Q16 = 8 << 16
_NATIVE_PIPELINE_INPUT_UNSET = object()

class TofParameterBlock(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("section_id", ctypes.c_uint32),
        ("payload_size", ctypes.c_uint32),
        ("payload_crc32", ctypes.c_uint32),
        ("payload", ctypes.c_void_p),
    ]


class TofStagePolicyInput(ctypes.Structure):
    """当前 ABI 阶段策略输入；高度与频率均保持同帧实际整数。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("execution_mode", ctypes.c_uint8),
        ("accumulation_action", ctypes.c_uint8),
        ("processing_complete", ctypes.c_uint8),
        ("waveform_complete", ctypes.c_uint8),
        ("online_usable", ctypes.c_uint8),
        ("target_valid", ctypes.c_uint8),
        ("retry_recommended", ctypes.c_uint8),
        ("signal_state", ctypes.c_uint8),
        ("environment_action", ctypes.c_uint8),
        ("model_coverage", ctypes.c_uint8),
        ("distance_valid", ctypes.c_uint8),
        ("output_range_valid", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8 * 3),
        ("retry_count", ctypes.c_uint16),
        ("reserved1", ctypes.c_uint16),
        ("feature_valid_mask", ctypes.c_uint32),
        ("height_adc", ctypes.c_uint32),
        ("snr_norm_q16", ctypes.c_uint32),
        ("width_energy_norm_q16", ctypes.c_uint32),
        ("frequency_raw", ctypes.c_uint32),
        ("stability_norm_q16", ctypes.c_uint32),
        ("upstream_reason", ctypes.c_uint16),
        ("reserved2", ctypes.c_uint16),
    ]

    # 只在宿主 ABI 边界兼容旧调用方；新训练和 Trace 必须使用 height_adc。
    @property
    def strength_norm_q16(self) -> int:
        return int(self.height_adc)

    @strength_norm_q16.setter
    def strength_norm_q16(self, value: int) -> None:
        self.height_adc = value

    # 旧调用方只读兼容；正式训练、Trace和策略必须使用 frequency_raw。
    @property
    def frequency_position_norm_q16(self) -> int:
        return int(self.frequency_raw)

    @frequency_position_norm_q16.setter
    def frequency_position_norm_q16(self, value: int) -> None:
        self.frequency_raw = value


class TofStagePolicyLinearV1Params(ctypes.Structure):
    """STP1 定点载荷布局，供上位机生成器与公共 DLL 握手。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("policy_id", ctypes.c_uint32),
        ("policy_version", ctypes.c_uint32),
        ("feature_schema_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8 * 3),
        ("required_feature_mask", ctypes.c_uint32),
        ("optional_feature_mask", ctypes.c_uint32),
        ("strength_weight_q16", ctypes.c_int32),
        ("snr_weight_q16", ctypes.c_int32),
        ("width_weight_q16", ctypes.c_int32),
        ("frequency_weight_q16", ctypes.c_int32),
        ("stability_weight_q16", ctypes.c_int32),
        ("bias_q16", ctypes.c_int32),
        ("accept_threshold_q16", ctypes.c_int32),
        ("s0_goto_s1_threshold_q16", ctypes.c_int32),
        ("ambiguity_margin_q16", ctypes.c_uint32),
        ("reserved1", ctypes.c_uint32),
    ]


class TofStagePolicy(ctypes.Structure):
    """Profile 8 外层阶段策略，参数地址只在当前 DLL 调用期有效。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("max_retries", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint16),
        ("allowed_actions_mask", ctypes.c_uint32),
        ("policy_id", ctypes.c_uint32),
        ("policy_version", ctypes.c_uint32),
        ("parameters", TofParameterBlock),
    ]


class TofLegacyI2WaveParams(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("algorithm_id", ctypes.c_uint32),
        ("algorithm_version", ctypes.c_uint32),
        ("max_samples", ctypes.c_uint32),
        ("max_candidates", ctypes.c_uint16),
        ("filter_mode", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8),
    ]


class TofStagePolicyIndependentGatesV1Params(ctypes.Structure):
    """STG2三条独立高度/频率闭边界；不包含权重或综合分数。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("policy_id", ctypes.c_uint32),
        ("policy_version", ctypes.c_uint32),
        ("feature_schema_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("frequency_gate_enabled", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8 * 2),
        ("s0_to_s1_height_gate_adc", ctypes.c_uint32),
        ("s0_to_s1_freq_gate_raw", ctypes.c_uint32),
        ("s0_to_s2_height_gate_adc", ctypes.c_uint32),
        ("s0_to_s2_freq_gate_raw", ctypes.c_uint32),
        ("s1_to_s2_height_gate_adc", ctypes.c_uint32),
        ("s1_to_s2_freq_gate_raw", ctypes.c_uint32),
        ("reserved1", ctypes.c_uint32),
    ]


class TofPublicWaveV1Params(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32), ("schema_version", ctypes.c_uint32),
        ("algorithm_id", ctypes.c_uint32), ("algorithm_version", ctypes.c_uint32),
        ("max_samples", ctypes.c_uint32), ("max_candidates", ctypes.c_uint16),
        ("min_peak_margin_adc", ctypes.c_uint16), ("min_peak_separation_bins", ctypes.c_uint16),
        ("reserved0", ctypes.c_uint16),
    ]


class TofWaveParams(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("max_samples", ctypes.c_uint32),
        ("max_candidates", ctypes.c_uint16),
        ("reserved0", ctypes.c_uint16),
        ("parameters", TofParameterBlock),
    ]


class TofLegacyI2SignalParams(ctypes.Structure):
    """内容寻址的旧 i2 v8.86 判真参数载荷。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("algorithm_id", ctypes.c_uint32),
        ("algorithm_version", ctypes.c_uint32),
        ("min_z_x100", ctypes.c_uint16),
        ("min_local_margin_adc", ctypes.c_uint16),
        ("min_global_margin_adc", ctypes.c_uint16),
        ("min_width_x100", ctypes.c_uint16),
        ("max_width_x100", ctypes.c_uint16),
        ("head_guard_bins", ctypes.c_uint16),
        ("tail_guard_bins", ctypes.c_uint16),
        ("reserved0", ctypes.c_uint16),
    ]


class TofSignalParams(ctypes.Structure):
    """按阶段绑定唯一判真参数块的公开 ABI 结构。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("saturation_policy", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8 * 2),
        ("parameters", TofParameterBlock),
    ]


class TofLegacyI2AccumParams(ctypes.Structure):
    """内容寻址的旧 i2 v8.86 八轨迹参数身份。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("algorithm_id", ctypes.c_uint32),
        ("algorithm_version", ctypes.c_uint32),
        ("profile_id", ctypes.c_uint32),
        ("max_candidates", ctypes.c_uint16),
        ("track_count", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8),
        ("source_bundle_sha256", ctypes.c_uint8 * 32),
        ("parameter_set_sha256", ctypes.c_uint8 * 32),
    ]


class TofAccumParams(ctypes.Structure):
    """按阶段绑定 Legacy 算法身份和两类显式预算。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("track_capacity", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint16),
        ("algorithm_id", ctypes.c_uint32),
        ("algorithm_version", ctypes.c_uint32),
        ("max_steps", ctypes.c_uint32),
        ("max_total_accumulation", ctypes.c_uint32),
        ("parameters", TofParameterBlock),
    ]


class TofLegacyI2RefineParams(ctypes.Structure):
    """内容寻址的 run365 ACCEPT 后局部匹配精修参数。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("algorithm_id", ctypes.c_uint32),
        ("algorithm_version", ctypes.c_uint32),
        ("profile_id", ctypes.c_uint32),
        ("max_samples", ctypes.c_uint32),
        ("statistics_search_start", ctypes.c_uint32),
        ("geometry_search_start", ctypes.c_uint32),
        ("peak_min_exclusive", ctypes.c_uint32),
        ("matched_search_radius", ctypes.c_uint32),
        ("max_delta_bins", ctypes.c_uint32),
        ("matched_template", ctypes.c_int32 * 11),
        ("matched_response_divisor", ctypes.c_uint32),
        ("ncc_right_shift", ctypes.c_uint32),
        ("ncc_scale", ctypes.c_uint32),
        ("ncc_template_square_sum", ctypes.c_uint32),
        ("saturation_threshold", ctypes.c_uint32),
        ("quality_full_scale_adc", ctypes.c_uint32),
        ("source_bundle_sha256", ctypes.c_uint8 * 32),
        ("parameter_set_sha256", ctypes.c_uint8 * 32),
        ("reserved0", ctypes.c_uint32),
    ]


class TofRefineParams(ctypes.Structure):
    """按阶段绑定精修算法身份和完整 I2RF 参数块。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8 * 3),
        ("algorithm_id", ctypes.c_uint32),
        ("algorithm_version", ctypes.c_uint32),
        ("parameters", TofParameterBlock),
    ]


class TofAccumCandidateObservation(ctypes.Structure):
    """单个候选进入跨累加跟踪的在线 Top4 证据。"""

    _fields_ = [
        ("peak_index", ctypes.c_uint32),
        ("peak_value_q16", ctypes.c_uint32),
        ("margin_q16", ctypes.c_int32),
        ("z_score_q16", ctypes.c_int32),
        ("prominence_q16", ctypes.c_uint32),
        ("width_q16_bins", ctypes.c_uint32),
        ("score_q16", ctypes.c_int32),
        ("margin_ratio_to_top_q16", ctypes.c_uint32),
        ("peak_amplitude_q16", ctypes.c_uint32),
    ]


class TofAccumObservation(ctypes.Structure):
    """WaveProcess、SignalJudge 与冻结在线距离事实的唯一累加输入。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("feature_schema_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("frequency_valid", ctypes.c_uint8),
        ("selected_valid", ctypes.c_uint8),
        ("signal_gate_passed", ctypes.c_uint8),
        ("shape_gate_passed", ctypes.c_uint8),
        ("distance_valid", ctypes.c_uint8),
        ("output_range_valid", ctypes.c_uint8),
        ("frequency_control_code_valid", ctypes.c_uint8),
        ("step_index", ctypes.c_uint32),
        ("accumulation_total", ctypes.c_uint32),
        ("actual_frequency_hz", ctypes.c_uint32),
        ("actual_frequency_control_code", ctypes.c_uint32),
        ("front_recovery_index", ctypes.c_int32),
        ("candidate_count", ctypes.c_uint16),
        ("selected_candidate_index", ctypes.c_uint16),
        ("selected_peak_index", ctypes.c_uint32),
        ("selected_peak_value_q16", ctypes.c_uint32),
        ("selected_leading_edge_q16_bins", ctypes.c_int32),
        ("selected_score_q16", ctypes.c_int32),
        ("selected_margin_q16", ctypes.c_int32),
        ("selected_z_score_q16", ctypes.c_int32),
        ("noise_max_q16", ctypes.c_uint32),
        ("selected_adaptive_threshold_q16", ctypes.c_uint32),
        ("multi_peak_ratio_q16", ctypes.c_uint32),
        ("raw_distance_mm", ctypes.c_int32),
        ("reject_reason", ctypes.c_uint16),
        ("reserved1", ctypes.c_uint16),
        ("candidates", TofAccumCandidateObservation * TOF_RANGING_ACCUM_TRACK_COUNT),
    ]


class TofAccumTrack(ctypes.Structure):
    """调用方持有的一条跨快照轨迹；累计域使用 64 位 Q16。"""

    _fields_ = [
        ("valid", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8 * 3),
        ("peak_index", ctypes.c_int32),
        ("peak_min", ctypes.c_int32),
        ("peak_max", ctypes.c_int32),
        ("age", ctypes.c_int32),
        ("hit_count", ctypes.c_int32),
        ("tail_count", ctypes.c_int32),
        ("first_margin_q16", ctypes.c_int64),
        ("last_margin_q16", ctypes.c_int64),
        ("first_peak_value_q16", ctypes.c_int64),
        ("last_peak_value_q16", ctypes.c_int64),
        ("positive_growth_count", ctypes.c_int32),
        ("negative_growth_count", ctypes.c_int32),
        ("valid_hit_count", ctypes.c_int32),
        ("valid_tail_count", ctypes.c_int32),
        ("last_delta_q16", ctypes.c_int64),
        ("delta_sum_q16", ctypes.c_int64),
        ("delta_diff_sum_q16", ctypes.c_int64),
        ("last_z_score_q16", ctypes.c_int64),
        ("last_width_q16_bins", ctypes.c_int64),
        ("last_prominence_q16", ctypes.c_int64),
        ("quality_sum_q16", ctypes.c_int64),
        ("last_quality_q16", ctypes.c_int32),
        ("last_horizontal_gap_q16", ctypes.c_int32),
        ("score_q16", ctypes.c_int32),
    ]


class TofAccumContext(ctypes.Structure):
    """一个阶段会话的完整八轨迹状态，不含任何文件静态指针。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("configured", ctypes.c_uint8),
        ("has_observation", ctypes.c_uint8),
        ("completed", ctypes.c_uint8),
        ("track_capacity", ctypes.c_uint16),
        ("reserved0", ctypes.c_uint16),
        ("algorithm_id", ctypes.c_uint32),
        ("algorithm_version", ctypes.c_uint32),
        ("max_steps", ctypes.c_uint32),
        ("max_total_accumulation", ctypes.c_uint32),
        ("consumed_steps", ctypes.c_uint32),
        ("last_accumulation_total", ctypes.c_uint32),
        ("anchor_peak_index", ctypes.c_int32),
        ("last_peak_index", ctypes.c_int32),
        ("stable_count", ctypes.c_int32),
        ("best_score_q16", ctypes.c_int32),
        ("last_score_q16", ctypes.c_int32),
        ("last_multi_peak_ratio_q16", ctypes.c_uint32),
        ("last_reason", ctypes.c_uint16),
        ("reserved1", ctypes.c_uint16),
        ("lock_count", ctypes.c_int32),
        ("lock_last_peak_index", ctypes.c_int32),
        ("selected_track", TofAccumTrack),
        ("selected_consistency_q16", ctypes.c_int32),
        ("selected_trend_q16", ctypes.c_int32),
        ("selected_dominance_q16", ctypes.c_int32),
        ("selected_z_component_q16", ctypes.c_int32),
        ("selected_track_score_q16", ctypes.c_int32),
        ("tracks", TofAccumTrack * TOF_RANGING_ACCUM_TRACK_COUNT),
        ("best_track_slot", ctypes.c_int16),
        ("second_track_slot", ctypes.c_int16),
        ("best_track_score_q16", ctypes.c_int32),
        ("second_track_score_q16", ctypes.c_int32),
        ("track_score_gap_q16", ctypes.c_int32),
        ("track_score_ratio_q16", ctypes.c_uint32),
        ("status", ctypes.c_int32),
    ]


class TofAccumStep(ctypes.Structure):
    """一次更新的公共动作、原因和八轨迹摘要。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("action", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint16),
        ("step_index", ctypes.c_uint32),
        ("accumulation_total", ctypes.c_uint32),
        ("reason", ctypes.c_uint16),
        ("reserved1", ctypes.c_uint16),
        ("legacy_oracle_reason", ctypes.c_int32),
        ("selected_peak_index", ctypes.c_int32),
        ("selected_peak_value_q16", ctypes.c_uint32),
        ("selected_leading_edge_q16_bins", ctypes.c_int32),
        ("selected_score_q16", ctypes.c_int32),
        ("candidate_count", ctypes.c_uint32),
        ("multi_peak_ratio_q16", ctypes.c_uint32),
        ("drift_from_anchor_bins", ctypes.c_int32),
        ("score_delta_q16", ctypes.c_int32),
        ("stable_count", ctypes.c_int32),
        ("reject_reason", ctypes.c_uint16),
        ("reserved2", ctypes.c_uint16),
        ("selected_consistency_q16", ctypes.c_int32),
        ("selected_trend_q16", ctypes.c_int32),
        ("selected_dominance_q16", ctypes.c_int32),
        ("selected_z_component_q16", ctypes.c_int32),
        ("selected_track_score_q16", ctypes.c_int32),
        ("best_track_peak_index", ctypes.c_int32),
        ("best_track_score_q16", ctypes.c_int32),
        ("second_track_peak_index", ctypes.c_int32),
        ("second_track_score_q16", ctypes.c_int32),
        ("track_score_gap_q16", ctypes.c_int32),
        ("track_score_ratio_q16", ctypes.c_uint32),
        ("status", ctypes.c_int32),
    ]


class TofStageConfigSnapshot(ctypes.Structure):
    """一次阶段采集锁定的硬件设置、物理坐标与双频率身份。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("tuning_mode", ctypes.c_uint8),
        ("frequency_valid", ctypes.c_uint8),
        ("frequency_control_code_valid", ctypes.c_uint8),
        ("frequency_low_hz", ctypes.c_uint32),
        ("frequency_high_hz", ctypes.c_uint32),
        ("frequency_set_hz", ctypes.c_uint32),
        ("frequency_set_control_code", ctypes.c_uint32),
        ("ld_setpoint_mv", ctypes.c_uint32),
        ("apd_setpoint_mv", ctypes.c_uint32),
        ("tx_pulse_width_code", ctypes.c_uint32),
        ("tx_timebase_id", ctypes.c_uint32),
        ("accumulation_budget", ctypes.c_uint32),
        ("wave_sample_count", ctypes.c_uint32),
        ("sample_window_start_bins", ctypes.c_int32),
        ("physical_bin_offset_q16", ctypes.c_int32),
        ("delay_q16_bins", ctypes.c_int32),
        ("sample_period_ps", ctypes.c_uint32),
        ("temperature_correction_q16_bins", ctypes.c_int32),
        ("voltage_correction_q16_bins", ctypes.c_int32),
        ("profile_version", ctypes.c_uint32),
        ("stage_config_hash", ctypes.c_uint8 * 32),
        ("frequency_low_control_code", ctypes.c_uint32),
        ("frequency_high_control_code", ctypes.c_uint32),
        ("accumulation_lower", ctypes.c_uint32),
        ("threshold_judge_count", ctypes.c_uint32),
        ("pre_threshold_code", ctypes.c_uint32),
        ("stream_segment_accumulation", ctypes.c_uint32),
        ("stream_segment_count", ctypes.c_uint32),
        ("ld_applied_code", ctypes.c_uint32),
        ("apd_applied_code", ctypes.c_uint32),
    ]


class TofStageFrame(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("waveform_semantics", ctypes.c_uint8),
        ("metadata_layout", ctypes.c_uint8),
        ("frequency_valid", ctypes.c_uint8),
        ("frequency_control_code_valid", ctypes.c_uint8),
        ("reserved_frequency", ctypes.c_uint8 * 3),
        ("sample_words", ctypes.POINTER(ctypes.c_uint16)),
        ("sample_word_count", ctypes.c_uint32),
        ("metadata_prefix_words", ctypes.c_uint16),
        ("reserved0", ctypes.c_uint16),
        ("wave_sample_count", ctypes.c_uint32),
        ("actual_accumulation", ctypes.c_uint32),
        ("actual_frequency_hz", ctypes.c_uint32),
        ("actual_frequency_control_code", ctypes.c_uint32),
        ("ld_feedback_mv", ctypes.c_uint32),
        ("apd_feedback_mv", ctypes.c_uint32),
        ("temperature_mdeg_c", ctypes.c_int32),
        ("sample_window_start_bins", ctypes.c_int32),
        ("physical_bin_offset_q16", ctypes.c_int32),
        ("delay_q16_bins", ctypes.c_int32),
        ("acquisition_flags", ctypes.c_uint32),
        ("stage_config_hash", ctypes.c_uint8 * 32),
    ]


class TofNearFieldParams(ctypes.Structure):
    """每段盲区、近端尾迹和动态恢复规则的 ABI 12 参数块。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("dynamic_front_enabled", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8 * 2),
        ("static_mask_end_exclusive", ctypes.c_uint32),
        ("baseline_start", ctypes.c_uint32),
        ("baseline_end_exclusive", ctypes.c_uint32),
        ("front_scan_start", ctypes.c_uint32),
        ("front_scan_end_exclusive", ctypes.c_uint32),
        ("recovery_scan_end_exclusive", ctypes.c_uint32),
        ("recovery_consecutive", ctypes.c_uint16),
        ("tail_guard_bins", ctypes.c_uint16),
        ("front_margin_min_q16", ctypes.c_uint32),
        ("front_peak_min_q16", ctypes.c_uint32),
        ("recovery_noise_multiplier_q16", ctypes.c_uint32),
        ("recovery_delta_min_q16", ctypes.c_uint32),
    ]


class TofNearFieldResult(ctypes.Structure):
    """近端保护的掩码范围、恢复位置、物理坐标和原因输出。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("source_semantics", ctypes.c_uint8),
        ("evaluated", ctypes.c_uint8),
        ("normalization_applied", ctypes.c_uint8),
        ("dynamic_front_enabled", ctypes.c_uint8),
        ("front_peak_found", ctypes.c_uint8),
        ("recovery_found", ctypes.c_uint8),
        ("downstream_allowed", ctypes.c_uint8),
        ("wave_sample_count", ctypes.c_uint32),
        ("actual_accumulation", ctypes.c_uint32),
        ("static_mask_end_exclusive", ctypes.c_uint32),
        ("final_mask_end_exclusive", ctypes.c_uint32),
        ("front_peak_index", ctypes.c_uint32),
        ("recovery_index", ctypes.c_uint32),
        ("front_peak_physical_q16_bins", ctypes.c_int32),
        ("recovery_physical_q16_bins", ctypes.c_int32),
        ("first_search_physical_q16_bins", ctypes.c_int32),
        ("source_physical_bin_offset_q16", ctypes.c_int32),
        ("baseline_q16", ctypes.c_uint32),
        ("noise_sigma_q16", ctypes.c_uint32),
        ("front_peak_value_q16", ctypes.c_uint32),
        ("front_peak_margin_q16", ctypes.c_uint32),
        ("recovery_threshold_q16", ctypes.c_uint32),
        ("reason_flags", ctypes.c_uint32),
        ("stage_config_hash", ctypes.c_uint8 * 32),
        ("status", ctypes.c_int32),
    ]


class TofEnvironmentPrefixScatterParams(ctypes.Structure):
    """ENV1 前缀散射门的完整定点参数载荷。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("algorithm_id", ctypes.c_uint32),
        ("algorithm_version", ctypes.c_uint32),
        ("feature_schema_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("unresolved_action", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint16),
        ("suspect_start", ctypes.c_uint32),
        ("suspect_end_exclusive", ctypes.c_uint32),
        ("recovery_scan_end_exclusive", ctypes.c_uint32),
        ("post_signal_scan_end_exclusive", ctypes.c_uint32),
        ("recovery_consecutive", ctypes.c_uint16),
        ("post_signal_consecutive", ctypes.c_uint16),
        ("tail_guard_bins", ctypes.c_uint16),
        ("reserved1", ctypes.c_uint16),
        ("recovery_noise_multiplier_q16", ctypes.c_uint32),
        ("recovery_delta_min_q16", ctypes.c_uint32),
        ("post_signal_noise_multiplier_q16", ctypes.c_uint32),
        ("post_signal_delta_min_q16", ctypes.c_uint32),
    ]


class TofEnvironmentParams(ctypes.Structure):
    """环境门的阶段能力和内容寻址参数块；H0 只核对 ABI，不启用该能力。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8 * 3),
        ("capability_mask", ctypes.c_uint32),
        ("parameters", TofParameterBlock),
    ]


class TofEnvironmentResult(ctypes.Structure):
    """同一只读 StageFrame 上的非破坏环境掩码与可追溯证据。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("source_semantics", ctypes.c_uint8),
        ("action", ctypes.c_uint8),
        ("evaluated", ctypes.c_uint8),
        ("mask_applied", ctypes.c_uint8),
        ("suspect_found", ctypes.c_uint8),
        ("recovery_found", ctypes.c_uint8),
        ("downstream_signal_found", ctypes.c_uint8),
        ("normalization_applied", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8 * 3),
        ("wave_sample_count", ctypes.c_uint32),
        ("actual_accumulation", ctypes.c_uint32),
        ("source_physical_bin_offset_q16", ctypes.c_int32),
        ("near_mask_end_exclusive", ctypes.c_uint32),
        ("mask_end_exclusive", ctypes.c_uint32),
        ("suspect_candidate_id", ctypes.c_uint32),
        ("suspect_peak_index", ctypes.c_uint32),
        ("recovery_index", ctypes.c_uint32),
        ("downstream_signal_index", ctypes.c_uint32),
        ("recovery_threshold_q16", ctypes.c_uint32),
        ("downstream_threshold_q16", ctypes.c_uint32),
        ("normalized_wave_crc32", ctypes.c_uint32),
        ("parameter_section_id", ctypes.c_uint32),
        ("parameter_schema_version", ctypes.c_uint32),
        ("parameter_payload_crc32", ctypes.c_uint32),
        ("reason_flags", ctypes.c_uint32),
        ("mask_id", ctypes.c_uint32),
        ("stage_config_hash", ctypes.c_uint8 * 32),
        ("status", ctypes.c_int32),
    ]


class TofCandidate(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("candidate_id", ctypes.c_uint16),
        ("reserved0", ctypes.c_uint16),
        ("peak_index", ctypes.c_uint32),
        ("leading_edge_q16_bins", ctypes.c_int32),
        ("physical_peak_q16_bins", ctypes.c_int32),
        ("peak_value_q16", ctypes.c_uint32),
        ("baseline_q16", ctypes.c_uint32),
        ("local_noise_q16", ctypes.c_uint32),
        ("snr_margin_q16", ctypes.c_int32),
        ("z_score_q16", ctypes.c_int32),
        ("prominence_q16", ctypes.c_uint32),
        ("pulse_width_q16_bins", ctypes.c_uint32),
        ("fit_width_q16_bins", ctypes.c_uint32),
        ("cfd_q16_bins", ctypes.c_int32),
        ("centroid_q16_bins", ctypes.c_int32),
        ("pickoff_q16_bins", ctypes.c_int32),
        ("candidate_width_q16_bins", ctypes.c_uint32),
        ("frame_candidate_count", ctypes.c_uint16),
        ("reserved_competition", ctypes.c_uint16),
        ("local_threshold_q16", ctypes.c_uint32),
        ("competing_margin_ratio_q16", ctypes.c_uint32),
        ("amplitude_rank", ctypes.c_uint16),
        ("reserved_rank", ctypes.c_uint16),
        ("raw_score_q16", ctypes.c_int32),
        ("margin_ratio_to_top_q16", ctypes.c_uint32),
        ("amplitude_ratio_to_top_q16", ctypes.c_uint32),
        ("peak_amplitude_q16", ctypes.c_uint32),
        ("pickoff_method", ctypes.c_uint8),
        ("reserved_pickoff", ctypes.c_uint8 * 3),
        ("feature_valid_mask", ctypes.c_uint32),
        ("quality_flags", ctypes.c_uint32),
        ("edge_complete", ctypes.c_uint8),
        ("saturation_state", ctypes.c_uint8),
        ("signal_state", ctypes.c_uint8),
        ("reserved1", ctypes.c_uint8),
    ]


class TofCandidateList(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("count", ctypes.c_uint16),
        ("capacity", ctypes.c_uint16),
        ("overflowed", ctypes.c_uint8),
        ("reserved", ctypes.c_uint8 * 3),
        ("items", TofCandidate * TOF_RANGING_MAX_CANDIDATES),
    ]


class TofWaveFeatures(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("feature_schema_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("frequency_control_code_valid", ctypes.c_uint8),
        ("reserved_stage", ctypes.c_uint8 * 2),
        ("source_semantics", ctypes.c_uint8),
        ("core_semantics", ctypes.c_uint8),
        ("normalization_applied", ctypes.c_uint8),
        ("frequency_valid", ctypes.c_uint8),
        ("actual_accumulation", ctypes.c_uint32),
        ("wave_sample_count", ctypes.c_uint32),
        ("actual_frequency_hz", ctypes.c_uint32),
        ("actual_frequency_control_code", ctypes.c_uint32),
        ("baseline_q16", ctypes.c_uint32),
        ("noise_max_q16", ctypes.c_uint32),
        ("noise_min_q16", ctypes.c_uint32),
        ("noise_median_q16", ctypes.c_uint32),
        ("noise_mad_q16", ctypes.c_uint32),
        ("noise_sigma_q16", ctypes.c_uint32),
        ("adaptive_threshold_q16", ctypes.c_uint32),
        ("wave_flags", ctypes.c_uint32),
    ]


class TofCandidateQuality(ctypes.Structure):
    """一次候选判真的完整状态、门位、分数和原因输出。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("signal_state", ctypes.c_uint8),
        ("saturation_state", ctypes.c_uint8),
        ("evaluated", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8),
        ("quality_score_q16", ctypes.c_int32),
        ("signal_margin_q16", ctypes.c_int32),
        ("snr_q16", ctypes.c_int32),
        ("multi_peak_ratio_q16", ctypes.c_uint32),
        ("confidence_q16", ctypes.c_uint32),
        ("ncc_q16", ctypes.c_int32),
        ("gate_flags", ctypes.c_uint32),
        ("reason_flags", ctypes.c_uint32),
        ("status", ctypes.c_int32),
    ]


class TofSelectedTarget(ctypes.Structure):
    """按值复制候选的公开目标选择输出；合成路由不保存原列表指针。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("valid", ctypes.c_uint8),
        ("mode", ctypes.c_uint8),
        ("candidate_index", ctypes.c_uint16),
        ("candidate", TofCandidate),
    ]


class TofPostAcceptRefineResult(ctypes.Structure):
    """精修后的目标副本与统一尺度诊断，不在此结构内计算毫米距离。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("evaluated", ctypes.c_uint8),
        ("applied", ctypes.c_uint8),
        ("saturation_observed", ctypes.c_uint8),
        ("reason", ctypes.c_uint16),
        ("reserved0", ctypes.c_uint16),
        ("delta_bins", ctypes.c_int32),
        ("original_peak_index", ctypes.c_uint32),
        ("refined_peak_index", ctypes.c_uint32),
        ("refined_peak_value_q16", ctypes.c_uint32),
        ("baseline_q16", ctypes.c_uint32),
        ("noise_median_q16", ctypes.c_uint32),
        ("noise_sigma_q16", ctypes.c_uint32),
        ("signal_margin_q16", ctypes.c_int32),
        ("snr_q16", ctypes.c_int32),
        ("quality_q16", ctypes.c_uint32),
        ("ncc_q16", ctypes.c_int32),
        ("refined_target", TofSelectedTarget),
        ("status", ctypes.c_int32),
    ]


class TofDistanceRouteKey(ctypes.Structure):
    """未命中模型时也必须保留的产品、阶段、信号类别与特征路由。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("product_mode", ctypes.c_uint8),
        ("stage_id", ctypes.c_uint8),
        ("signal_class", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8),
        ("feature_schema_version", ctypes.c_uint32),
    ]


class TofDistanceModelKey(ctypes.Structure):
    """产品、阶段、信号类型、特征和模型版本组成完整距离路由键。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("product_mode", ctypes.c_uint8),
        ("stage_id", ctypes.c_uint8),
        ("signal_class", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8),
        ("feature_schema_version", ctypes.c_uint32),
        ("model_id", ctypes.c_uint32),
        ("model_version", ctypes.c_uint32),
    ]


class TofLegacyI2DistanceParams(ctypes.Structure):
    """内容寻址 I2DS v886 固定整数公式、三段偏移与双层范围载荷。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("model_id", ctypes.c_uint32),
        ("model_version", ctypes.c_uint32),
        ("slope_numerator", ctypes.c_uint32),
        ("slope_denominator", ctypes.c_uint32),
        ("rounding_bias", ctypes.c_uint32),
        ("front_offset_mm", ctypes.c_int32 * 3),
        ("special_stage_min", ctypes.c_uint32),
        ("special_peak_index_min", ctypes.c_uint32),
        ("special_width_min_exclusive_x100", ctypes.c_uint32),
        ("special_width_max_exclusive_x100", ctypes.c_uint32),
        ("special_distance_offset_mm", ctypes.c_int32),
        ("model_min_mm", ctypes.c_int32),
        ("model_max_mm", ctypes.c_int32),
        ("output_min_mm", ctypes.c_int32),
        ("output_max_mm", ctypes.c_int32),
        ("reserved0", ctypes.c_uint32),
    ]


class TofPublicI2DistanceV1Params(ctypes.Structure):
    """PI21 V1 的公开前沿线性距离公式及独立量程契约。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32), ("schema_version", ctypes.c_uint32),
        ("model_id", ctypes.c_uint32), ("model_version", ctypes.c_uint32),
        ("slope_numerator", ctypes.c_uint32), ("slope_denominator", ctypes.c_uint32),
        ("rounding_bias", ctypes.c_uint32), ("stage_offset_mm", ctypes.c_int32 * 3),
        ("model_min_mm", ctypes.c_int32), ("model_max_mm", ctypes.c_int32),
        ("output_min_mm", ctypes.c_int32), ("output_max_mm", ctypes.c_int32),
        ("reserved0", ctypes.c_uint32),
    ]


class TofJ58V2Energy6xfitParams(ctypes.Structure):
    """J6XF V2 路由、公式常量与三档八系数 float32 位型载荷。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("model_id", ctypes.c_uint32),
        ("model_version", ctypes.c_uint32),
        ("product_mode", ctypes.c_uint8),
        ("stage_id", ctypes.c_uint8),
        ("signal_class", ctypes.c_uint8),
        ("coefficient_format", ctypes.c_uint8),
        ("feature_schema_version", ctypes.c_uint32),
        ("pw_limit_bins", ctypes.c_uint32),
        ("pw_class_bins", ctypes.c_uint32),
        ("width_divisor", ctypes.c_uint32),
        ("rounding_bias_numerator", ctypes.c_uint32),
        ("rounding_bias_denominator", ctypes.c_uint32),
        ("output_unit_mm", ctypes.c_uint32),
        ("result_min_exclusive_x01m", ctypes.c_int32),
        ("result_max_inclusive_x01m", ctypes.c_int32),
        (
            "coefficient_f32_bits",
            (ctypes.c_uint32 * TOF_J58_V2_COEFFICIENT_COUNT)
            * TOF_J58_V2_WIDTH_CLASS_COUNT,
        ),
        ("reserved0", ctypes.c_uint32),
    ]


class TofModelProfile(ctypes.Structure):
    """公开模型 Profile 精确绑定模型键、必需输入、能力和 I2DS 参数块。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("model_key", TofDistanceModelKey),
        ("required_input_mask", ctypes.c_uint32),
        ("capability_mask", ctypes.c_uint32),
        ("parameters", TofParameterBlock),
    ]


class TofStageFeatureParams(ctypes.Structure):
    """每段策略特征的版本化 Q16 归一化尺度。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("algorithm_id", ctypes.c_uint32),
        ("algorithm_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("frequency_axis", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8 * 2),
        ("enabled_feature_mask", ctypes.c_uint32),
        ("strength_scale_q16", ctypes.c_uint32),
        ("snr_scale_q16", ctypes.c_uint32),
        ("width_scale_q16", ctypes.c_uint32),
        ("stability_scale_q16", ctypes.c_uint32),
        ("frequency_control_code_low", ctypes.c_uint16),
        ("frequency_control_code_high", ctypes.c_uint16),
    ]


class TofModelRegistry(ctypes.Structure):
    """固定容量模型注册表；参数载荷指针仅在当前 DLL 调用期有效。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("count", ctypes.c_uint16),
        ("capacity", ctypes.c_uint16),
        ("reserved0", ctypes.c_uint32),
        ("items", TofModelProfile * TOF_RANGING_MAX_MODEL_PROFILES),
    ]


class TofDistanceResult(ctypes.Structure):
    """距离结果分别保留模型覆盖、数学有效和协议输出范围门。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("requested_route", TofDistanceRouteKey),
        ("model_key", TofDistanceModelKey),
        ("raw_distance_mm", ctypes.c_int32),
        ("solved_distance_mm", ctypes.c_int32),
        ("input_valid_mask", ctypes.c_uint32),
        ("model_coverage", ctypes.c_uint8),
        ("distance_valid", ctypes.c_uint8),
        ("output_range_valid", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8),
        ("reason", ctypes.c_uint16),
        ("reserved1", ctypes.c_uint16),
        ("status", ctypes.c_int32),
    ]


class TofLegacyI2CompensationBucket(ctypes.Structure):
    """I2CP 单个 FPGA 控制码半开区间及毫米残差。"""

    _fields_ = [
        ("lower_inclusive", ctypes.c_uint16),
        ("upper_exclusive", ctypes.c_uint16),
        ("correction_mm", ctypes.c_int32),
    ]


class TofLegacyI2CompensationParams(ctypes.Structure):
    """I2CP 七个显式桶、一个回退桶及双摘要载荷。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("algorithm_id", ctypes.c_uint32),
        ("algorithm_version", ctypes.c_uint32),
        ("base_model_id", ctypes.c_uint32),
        ("base_model_version", ctypes.c_uint32),
        ("product_mode", ctypes.c_uint8),
        ("bucket_count", ctypes.c_uint8),
        ("explicit_bucket_count", ctypes.c_uint8),
        ("fallback_bucket_index", ctypes.c_uint8),
        (
            "buckets",
            TofLegacyI2CompensationBucket
            * TOF_LEGACY_I2_COMPENSATION_BUCKET_COUNT,
        ),
        ("clamp_min_mm", ctypes.c_int32),
        ("clamp_max_mm", ctypes.c_int32),
        ("source_block_sha256", ctypes.c_uint8 * 32),
        ("parameter_set_sha256", ctypes.c_uint8 * 32),
        ("reserved0", ctypes.c_uint32),
    ]


class TofExplicitPassthroughCompensationParams(ctypes.Structure):
    """PTC1 显式零残差载荷；模型链白名单与公共 C 逐字段一致。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("algorithm_id", ctypes.c_uint32),
        ("algorithm_version", ctypes.c_uint32),
        ("product_mode", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8 * 3),
        ("base_model_id", ctypes.c_uint32),
        ("base_model_version", ctypes.c_uint32),
        ("feature_schema_version", ctypes.c_uint32),
        ("allowed_signal_class_mask", ctypes.c_uint32),
        ("reserved1", ctypes.c_uint32),
    ]


class TofCompensationParams(ctypes.Structure):
    """产品级补偿算法身份与内容寻址参数块。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("product_mode", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8 * 3),
        ("algorithm_id", ctypes.c_uint32),
        ("algorithm_version", ctypes.c_uint32),
        ("parameters", TofParameterBlock),
    ]


class TofCompensationResult(ctypes.Structure):
    """补偿结果分别保留表值、实际值、旁路、回退和夹紧诊断。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("product_mode", ctypes.c_uint8),
        ("bucket_index", ctypes.c_uint8),
        ("evaluated", ctypes.c_uint8),
        ("fallback_used", ctypes.c_uint8),
        ("stage_bypassed", ctypes.c_uint8),
        ("clamped", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8 * 3),
        ("algorithm_id", ctypes.c_uint32),
        ("algorithm_version", ctypes.c_uint32),
        ("base_model_key", TofDistanceModelKey),
        ("input_distance_mm", ctypes.c_int32),
        ("table_correction_mm", ctypes.c_int32),
        ("applied_correction_mm", ctypes.c_int32),
        ("compensated_distance_mm", ctypes.c_int32),
        ("reason", ctypes.c_uint16),
        ("reserved1", ctypes.c_uint16),
        ("status", ctypes.c_int32),
    ]


class TofStageAnalysis(ctypes.Structure):
    """Pipeline 固定装配得到的完整单阶段分析事实。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("signal_state", ctypes.c_uint8),
        ("online_usable", ctypes.c_uint8),
        ("distance_valid", ctypes.c_uint8),
        ("near_field", TofNearFieldResult),
        ("wave", TofWaveFeatures),
        ("candidates", TofCandidateList),
        ("environment", TofEnvironmentResult),
        ("selected_target", TofSelectedTarget),
        ("distance", TofDistanceResult),
        ("reason", ctypes.c_uint16),
        ("reserved0", ctypes.c_uint16),
    ]


class TofRangingProfile(ctypes.Structure):
    """一次会话锁定的完整产品、三段参数、模型与补偿配置。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("schema_version", ctypes.c_uint32),
        ("profile_version", ctypes.c_uint32),
        ("product_mode", ctypes.c_uint8),
        ("reserved_product", ctypes.c_uint8 * 3),
        ("capability_mask", ctypes.c_uint32),
        ("stage_configs", TofStageConfigSnapshot * 3),
        ("near_field_params", TofNearFieldParams * 3),
        ("stage_policies", TofStagePolicy * 3),
        ("wave_params", TofWaveParams),
        ("signal_params", TofSignalParams * 3),
        ("accum_params", TofAccumParams * 3),
        ("refine_params", TofRefineParams * 3),
        ("environment_params", TofEnvironmentParams * 3),
        ("stage_feature_params", TofStageFeatureParams * 3),
        ("model_registry", TofModelRegistry),
        ("compensation_params", TofCompensationParams),
        ("profile_hash", ctypes.c_uint8 * 32),
    ]


class TofStagePipelineInput(ctypes.Structure):
    """生产 Pipeline 的只读帧、Profile 与可选同帧环境掩码。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("execution_mode", ctypes.c_uint8),
        ("target_mode", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8 * 2),
        ("retry_count", ctypes.c_uint16),
        ("reserved1", ctypes.c_uint16),
        ("frame", ctypes.POINTER(TofStageFrame)),
        ("profile", ctypes.POINTER(TofRangingProfile)),
        ("environment_mask", ctypes.POINTER(TofEnvironmentResult)),
    ]


class TofStagePipelineOutput(ctypes.Structure):
    """提交给 RangeController 的唯一完整阶段事实。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("stage_id", ctypes.c_uint8),
        ("product_mode", ctypes.c_uint8),
        ("accumulation_updated", ctypes.c_uint8),
        ("refinement_executed", ctypes.c_uint8),
        ("candidate_quality_count", ctypes.c_uint16),
        ("profile_version", ctypes.c_uint32),
        ("profile_hash", ctypes.c_uint8 * 32),
        ("candidate_qualities", TofCandidateQuality * TOF_RANGING_MAX_CANDIDATES),
        ("accum_observation", TofAccumObservation),
        ("next_accum_context", TofAccumContext),
        ("accum_step", TofAccumStep),
        ("refinement", TofPostAcceptRefineResult),
        ("analysis", TofStageAnalysis),
        ("policy_input", TofStagePolicyInput),
        ("reason", ctypes.c_uint16),
        ("reserved0", ctypes.c_uint16),
        ("status", ctypes.c_int32),
    ]


class TofAbiInfo(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_uint32)
        for name in (
            "abi_version",
            "profile_schema_version",
            "feature_schema_version",
            "trace_schema_version",
            "near_field_schema_version",
            "model_schema_version",
            "pointer_bits",
            "max_samples",
            "max_candidates",
            "max_trace_steps",
            "max_accum_tracks",
            "sizeof_candidate",
            "sizeof_candidate_list",
            "sizeof_wave_features",
            "sizeof_candidate_quality",
            "sizeof_signal_params",
            "sizeof_near_field_params",
            "sizeof_near_field_result",
            "sizeof_environment_params",
            "sizeof_environment_result",
            "sizeof_distance_route_key",
            "sizeof_distance_model_key",
            "sizeof_model_profile",
            "sizeof_distance_result",
            "sizeof_stage_analysis",
            "sizeof_stage_decision",
            "sizeof_stage_policy_input",
            "sizeof_stage_policy",
            "sizeof_stage_policy_linear_v1_params",
            "sizeof_stage_policy_independent_gates_v1_params",
            "sizeof_range_result",
            "sizeof_range_trace",
            "sizeof_accum_params",
            "sizeof_accum_observation",
            "sizeof_accum_track",
            "sizeof_accum_context",
            "sizeof_accum_step",
            "sizeof_refine_params",
            "sizeof_post_accept_refine_result",
            "sizeof_stage_config_snapshot",
            "sizeof_stage_frame",
            "sizeof_compensation_params",
            "sizeof_compensation_result",
            "sizeof_controller_config",
            "sizeof_controller_event",
            "sizeof_controller_output",
            "sizeof_controller_context",
            "sizeof_stage_feature_params",
            "sizeof_model_registry",
            "sizeof_ranging_profile",
            "sizeof_stage_pipeline_input",
            "sizeof_stage_pipeline_output",
        )
    ]


EXPECTED_LAYOUTS = {
    "TofParameterBlock": 32,
    "TofLegacyI2WaveParams": 24,
    "TofPublicWaveV1Params": 28,
    "TofPublicI2DistanceV1Params": 64,
    "TofWaveParams": 48,
    "TofLegacyI2SignalParams": 32,
    "TofSignalParams": 48,
    "TofLegacyI2AccumParams": 88,
    "TofAccumParams": 64,
    "TofAccumCandidateObservation": 36,
    "TofAccumObservation": 372,
    "TofAccumTrack": 152,
    "TofAccumContext": 1496,
    "TofAccumStep": 116,
    "TofLegacyI2RefineParams": 180,
    "TofRefineParams": 56,
    "TofStageConfigSnapshot": 148,
    "TofStageFrame": 112,
    "TofNearFieldParams": 56,
    "TofNearFieldResult": 116,
    "TofEnvironmentParams": 48,
    "TofEnvironmentResult": 124,
    "TofCandidate": 116,
    "TofCandidateList": 944,
    "TofWaveFeatures": 64,
    "TofCandidateQuality": 44,
    "TofSelectedTarget": 124,
    "TofPostAcceptRefineResult": 188,
    "TofDistanceRouteKey": 16,
    "TofDistanceModelKey": 24,
    "TofLegacyI2DistanceParams": 80,
    "TofJ58V2Energy6xfitParams": 156,
    "TofModelProfile": 72,
    "TofDistanceResult": 68,
    "TofLegacyI2CompensationParams": 168,
    "TofExplicitPassthroughCompensationParams": 40,
    "TofCompensationParams": 56,
    "TofCompensationResult": 76,
    "TofStageAnalysis": 1456,
    "TofStageFeatureParams": 44,
    "TofModelRegistry": 880,
    "TofRangingProfile": 2600,
    "TofStagePipelineInput": 40,
    "TofStagePipelineOutput": 4096,
    "TofStagePolicyInput": 56,
    "TofStagePolicy": 56,
    "TofStagePolicyLinearV1Params": 72,
    "TofStagePolicyIndependentGatesV1Params": 52,
    "TofAbiInfo": 208,
}




# Frame schema 由采集适配头文件冻结；当前 AbiInfo 没有单独返回该字段。
TOF_RANGING_FRAME_SCHEMA_VERSION = 2
TOF_PROVENANCE_DATABASE_REQUIRED = 0x00000FFF
TOF_DB_ALL_STAGES_PRESENT = 0x07
TOF_FRAME_SOURCE_DATABASE = 3
TOF_STAGE_INVALID = 255


class TofRangeResult(ctypes.Structure):
    """一次完整控制器会话的最终稳定结果。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("target_valid", ctypes.c_uint8),
        ("final_stage", ctypes.c_uint8),
        ("target_mode", ctypes.c_uint8),
        ("target_scope", ctypes.c_uint8),
        ("model_key", TofDistanceModelKey),
        ("raw_distance_mm", ctypes.c_int32),
        ("distance_mm", ctypes.c_int32),
        ("signal_state", ctypes.c_uint8),
        ("model_coverage", ctypes.c_uint8),
        ("reason", ctypes.c_uint16),
        ("status", ctypes.c_int32),
    ]


class TofStageDecision(ctypes.Structure):
    """公共 StagePolicy 的动作、分数和原因输出。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("from_stage", ctypes.c_uint8),
        ("to_stage", ctypes.c_uint8),
        ("action", ctypes.c_uint8),
        ("would_action", ctypes.c_uint8),
        ("retain_selected_target", ctypes.c_uint8),
        ("shadow_only", ctypes.c_uint8),
        ("score_valid", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8),
        ("reason", ctypes.c_uint16),
        ("retry_count", ctypes.c_uint16),
        ("retry_budget", ctypes.c_uint16),
        ("reserved1", ctypes.c_uint16),
        ("policy_id", ctypes.c_uint32),
        ("policy_version", ctypes.c_uint32),
        ("used_feature_mask", ctypes.c_uint32),
        ("missing_feature_mask", ctypes.c_uint32),
        ("score_q16", ctypes.c_int32),
        ("decision_boundary_q16", ctypes.c_int32),
        ("score_margin_q16", ctypes.c_int32),
        ("status", ctypes.c_int32),
    ]


class TofTraceStep(ctypes.Structure):
    """Controller 一次阶段决策的完整可追溯事实。"""

    _fields_ = [
        ("sequence", ctypes.c_uint16),
        ("stage_id", ctypes.c_uint8),
        ("action", ctypes.c_uint8),
        ("reason", ctypes.c_uint16),
        ("retry_count", ctypes.c_uint16),
        ("requested_model_route", TofDistanceRouteKey),
        ("model_key", TofDistanceModelKey),
        ("signal_state", ctypes.c_uint8),
        ("model_coverage", ctypes.c_uint8),
        ("distance_valid", ctypes.c_uint8),
        ("online_usable", ctypes.c_uint8),
        ("distance_mm", ctypes.c_int32),
        ("status", ctypes.c_int32),
        ("accumulation_step_index", ctypes.c_uint32),
        ("accumulation_total", ctypes.c_uint32),
        ("accumulation_action", ctypes.c_uint8),
        ("reserved_accum0", ctypes.c_uint8),
        ("accumulation_reason", ctypes.c_uint16),
        ("best_track_slot", ctypes.c_int16),
        ("second_track_slot", ctypes.c_int16),
        ("best_track_score_q16", ctypes.c_int32),
        ("track_score_gap_q16", ctypes.c_int32),
        ("controller_state_before", ctypes.c_uint8),
        ("controller_state_after", ctypes.c_uint8),
        ("controller_flow", ctypes.c_uint8),
        ("would_action", ctypes.c_uint8),
        ("shadow_only", ctypes.c_uint8),
        ("target_scope", ctypes.c_uint8),
        ("global_last_operation", ctypes.c_uint8),
        ("global_candidate_before_valid", ctypes.c_uint8),
        ("global_candidate_after_valid", ctypes.c_uint8),
        ("global_source_stage_before", ctypes.c_uint8),
        ("global_source_stage_after", ctypes.c_uint8),
        ("actual_next_stage", ctypes.c_uint8),
        ("scanned_stage_mask", ctypes.c_uint8),
        ("policy_reason", ctypes.c_uint16),
        ("reserved_global0", ctypes.c_uint16),
        ("global_physical_peak_before_q16_bins", ctypes.c_int32),
        ("current_physical_peak_q16_bins", ctypes.c_int32),
        ("global_physical_peak_after_q16_bins", ctypes.c_int32),
    ]


class TofRangeTrace(ctypes.Structure):
    """固定容量 Trace；溢出时公共 C 终止而不是覆盖旧证据。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("trace_schema_version", ctypes.c_uint32),
        ("step_count", ctypes.c_uint16),
        ("capacity", ctypes.c_uint16),
        ("overflowed", ctypes.c_uint8),
        ("reserved", ctypes.c_uint8 * 3),
        ("steps", TofTraceStep * TOF_RANGING_MAX_TRACE_STEPS),
    ]


class TofTraceWireInfo(ctypes.Structure):
    """跨 MCU、DLL 与离线回放的 portable Wire v2 能力握手。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("wire_schema_version", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("trace_schema_version", ctypes.c_uint32),
        ("header_bytes", ctypes.c_uint32),
        ("max_chunk_bytes", ctypes.c_uint32),
        ("frame_section_count", ctypes.c_uint32),
        ("session_section_count", ctypes.c_uint32),
        ("maximum_frame_record_bytes", ctypes.c_uint32),
        ("session_record_bytes", ctypes.c_uint32),
        ("layout_signature_crc32", ctypes.c_uint32),
    ]


class TofTraceWireFrameInput(ctypes.Structure):
    """同一标准帧、Pipeline、策略和 Controller 步的 Wire 输入。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("frame_sequence", ctypes.c_uint32),
        ("reserved0", ctypes.c_uint32),
        ("capture_id_sha256", ctypes.c_uint8 * 32),
        ("session_id_sha256", ctypes.c_uint8 * 32),
        ("producer_binary_sha256", ctypes.c_uint8 * 32),
        ("frame", ctypes.POINTER(TofStageFrame)),
        ("pipeline_output", ctypes.POINTER(TofStagePipelineOutput)),
        ("policy_decision", ctypes.POINTER(TofStageDecision)),
        ("controller_step", ctypes.POINTER(TofTraceStep)),
    ]


class TofTraceWireSessionInput(ctypes.Structure):
    """Controller DONE 后唯一 SESSION_END 记录的稳定输入。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("session_sequence", ctypes.c_uint32),
        ("controller_state", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8 * 3),
        ("profile_version", ctypes.c_uint32),
        ("profile_hash", ctypes.c_uint8 * 32),
        ("session_id_sha256", ctypes.c_uint8 * 32),
        ("producer_binary_sha256", ctypes.c_uint8 * 32),
        ("result", ctypes.POINTER(TofRangeResult)),
    ]


# 固件分块出口也纳入必需 ABI；上位机生产路径只调用连续缓冲出口。
TofTraceWireWriteFn = ctypes.CFUNCTYPE(
    ctypes.c_int32,
    ctypes.c_void_p,
    ctypes.POINTER(ctypes.c_uint8),
    ctypes.c_uint32,
)


class TofRangeControllerConfig(ctypes.Structure):
    """会话模式、目标模式、迁移预算和超时配置。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("execution_mode", ctypes.c_uint8),
        ("forced_stage", ctypes.c_uint8),
        ("target_mode", ctypes.c_uint8),
        ("target_scope", ctypes.c_uint8),
        ("max_transitions", ctypes.c_uint16),
        ("max_reprocess_per_frame", ctypes.c_uint16),
        ("timeout_ms", ctypes.c_uint32),
        ("reserved1", ctypes.c_uint32),
    ]


class TofRangeControllerEvent(ctypes.Structure):
    """每个稳定状态只接受一种显式事件。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("type", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8 * 3),
        ("elapsed_ms", ctypes.c_uint32),
        ("source_status", ctypes.c_int32),
        ("source_reason", ctypes.c_uint16),
        ("reserved1", ctypes.c_uint16),
        ("frame", ctypes.POINTER(TofStageFrame)),
        ("pipeline_output", ctypes.POINTER(TofStagePipelineOutput)),
    ]


class TofRangeControllerOutput(ctypes.Structure):
    """每次 reset/step 后的稳定状态摘要与最终结果。"""

    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("state", ctypes.c_uint8),
        ("current_stage", ctypes.c_uint8),
        ("flow", ctypes.c_uint8),
        ("action", ctypes.c_uint8),
        ("would_action", ctypes.c_uint8),
        ("shadow_only", ctypes.c_uint8),
        ("forced_complete", ctypes.c_uint8),
        ("done", ctypes.c_uint8),
        ("target_scope", ctypes.c_uint8),
        ("global_candidate_valid", ctypes.c_uint8),
        ("global_candidate_stage", ctypes.c_uint8),
        ("scanned_stage_mask", ctypes.c_uint8),
        ("reserved_global0", ctypes.c_uint8 * 3),
        ("transition_count", ctypes.c_uint16),
        ("retry_count", ctypes.c_uint16),
        ("retry_budget", ctypes.c_uint16),
        ("trace_step_count", ctypes.c_uint16),
        ("reprocess_count", ctypes.c_uint16),
        ("reason", ctypes.c_uint16),
        ("reserved1", ctypes.c_uint16),
        ("status", ctypes.c_int32),
        ("result", TofRangeResult),
    ]


class TofRangeControllerContext(ctypes.Structure):
    """上下文由公共 C 独占解释，宿主只静态分配并原样回传。"""

    _fields_ = [("opaque", ctypes.c_uint8 * 4768)]


class TofFrameIdentity(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("frame_schema_version", ctypes.c_uint32),
        ("capture_id", ctypes.c_uint8 * 32),
        ("truth_group_id", ctypes.c_uint8 * 32),
        ("device_id", ctypes.c_uint8 * 32),
        ("version_chain_id", ctypes.c_uint8 * 32),
        ("build_id", ctypes.c_uint8 * 32),
        ("hardware_param_set_id", ctypes.c_uint8 * 32),
    ]


class TofFrameProvenance(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("frame_schema_version", ctypes.c_uint32),
        ("valid_fields", ctypes.c_uint32),
        ("protocol_version", ctypes.c_uint32),
        ("wave_format_version", ctypes.c_uint32),
        ("adapter_version", ctypes.c_uint32),
        ("capture_sequence", ctypes.c_uint32),
        ("acquisition_complete", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint8 * 3),
    ]


class TofAdapterFrameInput(ctypes.Structure):
    pass


class TofFrameEnvelope(ctypes.Structure):
    pass


TofAdapterFrameInput._fields_ = [
    ("struct_size", ctypes.c_uint32),
    ("frame_schema_version", ctypes.c_uint32),
    ("identity", TofFrameIdentity),
    ("provenance", TofFrameProvenance),
    ("stage_config", TofStageConfigSnapshot),
    ("source_frame", TofStageFrame),
]

TofFrameEnvelope._fields_ = [
    ("struct_size", ctypes.c_uint32),
    ("frame_schema_version", ctypes.c_uint32),
    ("source_kind", ctypes.c_uint8),
    ("reserved0", ctypes.c_uint8 * 3),
    ("identity", TofFrameIdentity),
    ("provenance", TofFrameProvenance),
    ("stage_config", TofStageConfigSnapshot),
    ("source_frame", TofStageFrame),
]


class TofDbFrameBundle(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("frame_schema_version", ctypes.c_uint32),
        ("committed", ctypes.c_uint8),
        ("present_mask", ctypes.c_uint8),
        ("reserved0", ctypes.c_uint16),
        ("truth_group_id", ctypes.c_uint8 * 32),
        ("hardware_param_set_id", ctypes.c_uint8 * 32),
        ("stages", TofAdapterFrameInput * 3),
    ]


@dataclass(frozen=True)
class Abi12DatabaseStageFrame:
    """把完整三段数据库事务与本次请求阶段绑定为一个回放输入。"""

    bundle: TofDbFrameBundle
    stage_id: int
    keepalive: tuple[Any, ...] = ()
    truth_group_id: str = ""
    repeat_id: str = ""
    profile_hash: str = ""
    profile_version: int = 0
    hardware_param_set_id: str = ""
    version: str = ""
    capture_id: str = ""
    capture_sequence: int = 0
    session_id: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.bundle, TofDbFrameBundle):
            raise TypeError("bundle 必须是 TofDbFrameBundle")
        if int(self.stage_id) not in (0, 1, 2):
            raise ValueError(f"非法数据库阶段: {self.stage_id}")
        object.__setattr__(self, "stage_id", int(self.stage_id))
        object.__setattr__(self, "keepalive", tuple(self.keepalive))


@dataclass(frozen=True)
class Abi12CanonicalFrame:
    """规范化标准帧及其借用样本、Envelope 和事务的生命周期锚点。"""

    frame: TofStageFrame
    envelope: TofFrameEnvelope
    keepalive: tuple[Any, ...] = ()


@dataclass(frozen=True)
class Abi12ControllerSession:
    """公共 Controller 上下文和会话期只读 Profile 生命周期锚点。"""

    context: TofRangeControllerContext
    profile: TofRangingProfile
    keepalive: tuple[Any, ...] = ()


class Abi12Error(RuntimeError):
    """所有 ABI 12 加载、身份或调用错误的基类。"""


class Abi12IdentityError(Abi12Error):
    """DLL 哈希、schema、位数或结构布局不匹配。"""


class Abi12ExportError(Abi12Error):
    """DLL 缺少生产链必需导出。"""


class Abi12CallError(Abi12Error):
    """公共 C 入口返回非零状态。"""


ABI_INFO_LAYOUT_TYPES = {
    "sizeof_candidate": TofCandidate,
    "sizeof_candidate_list": TofCandidateList,
    "sizeof_wave_features": TofWaveFeatures,
    "sizeof_candidate_quality": TofCandidateQuality,
    "sizeof_signal_params": TofSignalParams,
    "sizeof_near_field_params": TofNearFieldParams,
    "sizeof_near_field_result": TofNearFieldResult,
    "sizeof_environment_params": TofEnvironmentParams,
    "sizeof_environment_result": TofEnvironmentResult,
    "sizeof_distance_route_key": TofDistanceRouteKey,
    "sizeof_distance_model_key": TofDistanceModelKey,
    "sizeof_model_profile": TofModelProfile,
    "sizeof_distance_result": TofDistanceResult,
    "sizeof_stage_analysis": TofStageAnalysis,
    "sizeof_stage_decision": TofStageDecision,
    "sizeof_stage_policy_input": TofStagePolicyInput,
    "sizeof_stage_policy": TofStagePolicy,
    "sizeof_stage_policy_linear_v1_params": TofStagePolicyLinearV1Params,
    "sizeof_stage_policy_independent_gates_v1_params": TofStagePolicyIndependentGatesV1Params,
    "sizeof_range_result": TofRangeResult,
    "sizeof_range_trace": TofRangeTrace,
    "sizeof_accum_params": TofAccumParams,
    "sizeof_accum_observation": TofAccumObservation,
    "sizeof_accum_track": TofAccumTrack,
    "sizeof_accum_context": TofAccumContext,
    "sizeof_accum_step": TofAccumStep,
    "sizeof_refine_params": TofRefineParams,
    "sizeof_post_accept_refine_result": TofPostAcceptRefineResult,
    "sizeof_stage_config_snapshot": TofStageConfigSnapshot,
    "sizeof_stage_frame": TofStageFrame,
    "sizeof_compensation_params": TofCompensationParams,
    "sizeof_compensation_result": TofCompensationResult,
    "sizeof_controller_config": TofRangeControllerConfig,
    "sizeof_controller_event": TofRangeControllerEvent,
    "sizeof_controller_output": TofRangeControllerOutput,
    "sizeof_controller_context": TofRangeControllerContext,
    "sizeof_stage_feature_params": TofStageFeatureParams,
    "sizeof_model_registry": TofModelRegistry,
    "sizeof_ranging_profile": TofRangingProfile,
    "sizeof_stage_pipeline_input": TofStagePipelineInput,
    "sizeof_stage_pipeline_output": TofStagePipelineOutput,
}


class Abi12Runtime:
    """精确加载一个公共 DLL，并在任何算法调用前完成完整握手。"""

    REQUIRED_EXPORTS = (
        "tof_get_abi_info",
        "tof_adapt_i2_frame",
        "tof_adapt_j58_frame",
        "tof_adapt_database_bundle_stage",
        "tof_canonicalize_frame",
        "tof_accum_reset",
        "tof_analyze_stage_frame",
        "tof_decide_stage",
        "tof_range_controller_reset",
        "tof_range_controller_step",
        "tof_range_controller_get_trace",
        "tof_trace_wire_get_info",
        "tof_trace_wire_encode_frame",
        "tof_trace_wire_write_frame",
        "tof_trace_wire_encode_session_end",
        "tof_trace_wire_write_session_end",
    )

    def __init__(
        self,
        path: Path,
        sha256: str,
        library: Any,
        *,
        allow_unsafe_test_profiles: bool = False,
    ) -> None:
        self.path = path
        self.sha256 = sha256
        # 原生库只允许本绑定内部持有。生产代码必须走受控方法，不能直接调用
        # CDLL 绕过 Profile 所有权、输入只读和调用前后完整性检查。
        self._lib = library
        self._allow_unsafe_test_profiles = bool(allow_unsafe_test_profiles)
        self._bind_exports()
        self.identity = MappingProxyType(self._verify_identity())
        # proof 既校验内容，也登记到实际执行本次 native 调用的 Runtime。
        # WeakKeyDictionary 不延长快照生命周期，并以对象身份而非同形字段判等。
        self._native_pipeline_proofs: Any = weakref.WeakKeyDictionary()

    @classmethod
    def load(
        cls,
        dll_path: str | Path,
        expected_sha256: str | None = None,
        *,
        loader: Any = ctypes.CDLL,
    ) -> "Abi12Runtime":
        return cls._load(
            dll_path,
            expected_sha256,
            loader=loader,
            allow_unsafe_test_profiles=False,
        )

    @classmethod
    def _load(
        cls,
        dll_path: str | Path,
        expected_sha256: str | None,
        *,
        loader: Any,
        allow_unsafe_test_profiles: bool,
    ) -> "Abi12Runtime":
        path = Path(dll_path).expanduser().resolve()
        if not path.is_file():
            raise Abi12IdentityError(f"公共 DLL 不存在: {path}")
        digest = hashlib.sha256(path.read_bytes()).hexdigest().upper()
        if expected_sha256 is not None and digest != expected_sha256.strip().upper():
            raise Abi12IdentityError(
                f"公共 DLL SHA-256 不匹配: actual={digest} expected={expected_sha256}"
            )
        try:
            library = loader(str(path))
        except (OSError, AttributeError) as exc:
            raise Abi12IdentityError(f"无法加载公共 DLL: {path}: {exc}") from exc
        return cls(
            path,
            digest,
            library,
            allow_unsafe_test_profiles=allow_unsafe_test_profiles,
        )

    @classmethod
    def load_for_testing(
        cls,
        dll_path: str | Path,
        expected_sha256: str | None = None,
        *,
        loader: Any = ctypes.CDLL,
    ) -> "Abi12Runtime":
        """显式建立旧 ctypes fixture 适配运行时，禁止正式回放使用。"""

        return cls._load(
            dll_path,
            expected_sha256,
            loader=loader,
            allow_unsafe_test_profiles=True,
        )

    def unsafe_test_library(self) -> Any:
        """仅向显式测试运行时借出原生库，供 ABI 负测使用。"""

        if not self._allow_unsafe_test_profiles:
            raise Abi12IdentityError(
                "生产 Abi12Runtime 不公开原生库；请调用受控 ABI 方法"
            )
        return self._lib

    def _borrow_const_profile_provider(
        self, provider_symbol: str
    ) -> ctypes.POINTER(TofRangingProfile):
        """只向受控运行Profile句柄借出同DLL中的静态const Provider指针。"""

        if provider_symbol not in {
            "I2_TofPublicShadow_GetProfile",
            "J58_TofPublicShadow_GetProfile",
        }:
            raise Abi12IdentityError("固件Profile Provider符号不在受控白名单")
        try:
            provider = getattr(self._lib, provider_symbol)
        except AttributeError as exc:
            raise Abi12ExportError(
                f"复回归DLL缺少固件Profile Provider: {provider_symbol}"
            ) from exc
        provider.restype = ctypes.POINTER(TofRangingProfile)
        provider.argtypes = []
        pointer = provider()
        if not bool(pointer):
            raise Abi12IdentityError(
                f"固件Profile Provider自检失败并返回空指针: {provider_symbol}"
            )
        return pointer

    def _require_export(self, name: str) -> Any:
        try:
            return getattr(self._lib, name)
        except AttributeError as exc:
            raise Abi12ExportError(f"公共 DLL 缺少必需导出: {name}") from exc

    def _bind_exports(self) -> None:
        for name in self.REQUIRED_EXPORTS:
            self._require_export(name)
        self._lib.tof_get_abi_info.restype = None
        self._lib.tof_get_abi_info.argtypes = [ctypes.POINTER(TofAbiInfo)]
        self._lib.tof_adapt_i2_frame.restype = ctypes.c_int32
        self._lib.tof_adapt_i2_frame.argtypes = [ctypes.POINTER(TofAdapterFrameInput), ctypes.POINTER(TofFrameEnvelope)]
        self._lib.tof_adapt_j58_frame.restype = ctypes.c_int32
        self._lib.tof_adapt_j58_frame.argtypes = [ctypes.POINTER(TofAdapterFrameInput), ctypes.POINTER(TofFrameEnvelope)]
        self._lib.tof_adapt_database_bundle_stage.restype = ctypes.c_int32
        self._lib.tof_adapt_database_bundle_stage.argtypes = [ctypes.POINTER(TofDbFrameBundle), ctypes.c_uint8, ctypes.POINTER(TofFrameEnvelope)]
        self._lib.tof_canonicalize_frame.restype = ctypes.c_int32
        self._lib.tof_canonicalize_frame.argtypes = [ctypes.POINTER(TofFrameEnvelope), ctypes.POINTER(TofStageFrame)]
        self._lib.tof_accum_reset.restype = ctypes.c_int32
        self._lib.tof_accum_reset.argtypes = [ctypes.POINTER(TofAccumContext), ctypes.POINTER(TofAccumParams)]
        self._lib.tof_analyze_stage_frame.restype = ctypes.c_int32
        self._lib.tof_analyze_stage_frame.argtypes = [ctypes.POINTER(TofStagePipelineInput), ctypes.POINTER(TofAccumContext), ctypes.POINTER(TofStagePipelineOutput)]
        self._lib.tof_decide_stage.restype = TofStageDecision
        self._lib.tof_decide_stage.argtypes = [
            ctypes.POINTER(TofStagePolicyInput),
            ctypes.POINTER(TofStagePolicy),
        ]
        self._lib.tof_range_controller_reset.restype = ctypes.c_int32
        self._lib.tof_range_controller_reset.argtypes = [ctypes.POINTER(TofRangeControllerContext), ctypes.POINTER(TofRangeControllerConfig), ctypes.POINTER(TofRangingProfile), ctypes.POINTER(TofRangeControllerOutput)]
        self._lib.tof_range_controller_step.restype = ctypes.c_int32
        self._lib.tof_range_controller_step.argtypes = [ctypes.POINTER(TofRangeControllerContext), ctypes.POINTER(TofRangeControllerEvent), ctypes.POINTER(TofRangeControllerOutput)]
        self._lib.tof_range_controller_get_trace.restype = ctypes.c_int32
        self._lib.tof_range_controller_get_trace.argtypes = [ctypes.POINTER(TofRangeControllerContext), ctypes.POINTER(TofRangeTrace)]
        self._lib.tof_trace_wire_get_info.restype = None
        self._lib.tof_trace_wire_get_info.argtypes = [ctypes.POINTER(TofTraceWireInfo)]
        self._lib.tof_trace_wire_encode_frame.restype = ctypes.c_int32
        self._lib.tof_trace_wire_encode_frame.argtypes = [
            ctypes.POINTER(TofTraceWireFrameInput),
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        self._lib.tof_trace_wire_write_frame.restype = ctypes.c_int32
        self._lib.tof_trace_wire_write_frame.argtypes = [
            ctypes.POINTER(TofTraceWireFrameInput),
            TofTraceWireWriteFn,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        self._lib.tof_trace_wire_encode_session_end.restype = ctypes.c_int32
        self._lib.tof_trace_wire_encode_session_end.argtypes = [
            ctypes.POINTER(TofTraceWireSessionInput),
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        self._lib.tof_trace_wire_write_session_end.restype = ctypes.c_int32
        self._lib.tof_trace_wire_write_session_end.argtypes = [
            ctypes.POINTER(TofTraceWireSessionInput),
            TofTraceWireWriteFn,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]

    def _verify_identity(self) -> dict[str, Any]:
        info = TofAbiInfo()
        self._lib.tof_get_abi_info(ctypes.byref(info))
        wire_info = TofTraceWireInfo()
        wire_info.struct_size = ctypes.sizeof(TofTraceWireInfo)
        self._lib.tof_trace_wire_get_info(ctypes.byref(wire_info))
        expected_scalars = {
            "abi_version": TOF_RANGING_ABI_VERSION,
            "profile_schema_version": TOF_RANGING_PROFILE_SCHEMA_VERSION,
            "feature_schema_version": TOF_RANGING_FEATURE_SCHEMA_VERSION,
            "trace_schema_version": TOF_RANGING_TRACE_SCHEMA_VERSION,
            "near_field_schema_version": TOF_RANGING_NEAR_FIELD_SCHEMA_VERSION,
            "model_schema_version": TOF_RANGING_MODEL_SCHEMA_VERSION,
            "pointer_bits": ctypes.sizeof(ctypes.c_void_p) * 8,
            "max_samples": TOF_RANGING_MAX_SAMPLES,
            "max_candidates": TOF_RANGING_MAX_CANDIDATES,
            "max_trace_steps": TOF_RANGING_MAX_TRACE_STEPS,
            "max_accum_tracks": TOF_RANGING_ACCUM_TRACK_COUNT,
        }
        mismatches: dict[str, tuple[int, int]] = {}
        for name, expected in expected_scalars.items():
            actual = int(getattr(info, name))
            if actual != expected:
                mismatches[name] = (actual, expected)
        layouts: dict[str, int] = {}
        for name, structure in ABI_INFO_LAYOUT_TYPES.items():
            expected = ctypes.sizeof(structure)
            actual = int(getattr(info, name))
            layouts[name] = actual
            if actual != expected:
                mismatches[name] = (actual, expected)
        if ctypes.sizeof(TofAbiInfo) != 208:
            mismatches["sizeof_abi_info"] = (ctypes.sizeof(TofAbiInfo), 208)
        expected_wire = {
            "struct_size": ctypes.sizeof(TofTraceWireInfo),
            "wire_schema_version": TOF_TRACE_WIRE_SCHEMA_VERSION,
            "abi_version": TOF_RANGING_ABI_VERSION,
            "trace_schema_version": TOF_RANGING_TRACE_SCHEMA_VERSION,
            "header_bytes": TOF_TRACE_WIRE_HEADER_BYTES,
            "max_chunk_bytes": TOF_TRACE_WIRE_MAX_CHUNK_BYTES,
            "frame_section_count": TOF_TRACE_WIRE_FRAME_SECTION_COUNT,
            "session_section_count": TOF_TRACE_WIRE_SESSION_SECTION_COUNT,
            "maximum_frame_record_bytes": TOF_TRACE_WIRE_MAXIMUM_FRAME_RECORD_BYTES,
            "session_record_bytes": TOF_TRACE_WIRE_SESSION_RECORD_BYTES,
            "layout_signature_crc32": TOF_TRACE_WIRE_LAYOUT_SIGNATURE_CRC32,
        }
        for name, expected in expected_wire.items():
            actual = int(getattr(wire_info, name))
            if actual != expected:
                mismatches[f"wire.{name}"] = (actual, expected)
        if mismatches:
            raise Abi12IdentityError(f"公共 DLL ABI 12 握手失败: {mismatches}")
        wire_identity = MappingProxyType(
            {name: int(getattr(wire_info, name)) for name in expected_wire}
        )
        return {
            "dll_path": str(self.path),
            "dll_sha256": self.sha256,
            # build_id 是调用层传给 Wire envelope 的显式生产者标签；真正的
            # 防篡改身份仍由完整 DLL SHA-256 承担。
            "build_id": f"PUBLIC-DLL-{self.sha256[:16]}",
            **expected_scalars,
            "frame_schema_version": TOF_RANGING_FRAME_SCHEMA_VERSION,
            "structure_sizes": MappingProxyType(layouts),
            "wire": wire_identity,
            "wire_schema_version": wire_identity["wire_schema_version"],
            "wire_header_bytes": wire_identity["header_bytes"],
            "wire_layout_signature_crc32": wire_identity["layout_signature_crc32"],
        }

    @staticmethod
    def _copy_structure(value: Any, structure_type: Type[Any]) -> Any:
        """复制 ctypes 结构，防止返回对象继续引用临时输出缓冲区。"""

        if not isinstance(value, structure_type):
            raise TypeError(
                f"期望 {structure_type.__name__}，实际为 {type(value).__name__}"
            )
        return structure_type.from_buffer_copy(
            ctypes.string_at(ctypes.byref(value), ctypes.sizeof(structure_type))
        )

    @staticmethod
    def _structure_bytes(value: Any, structure_type: Type[Any]) -> bytes:
        """按 ABI 布局冻结结构字节，并拒绝同名或同形 Python 对象。"""

        if type(value) is not structure_type:
            raise TypeError(
                f"期望精确 {structure_type.__name__}，实际为 {type(value).__name__}"
            )
        return ctypes.string_at(ctypes.byref(value), ctypes.sizeof(structure_type))

    @classmethod
    def _snapshot_stage_frame(cls, frame: TofStageFrame) -> tuple[bytes, bytes, int]:
        """冻结无瞬态地址的标准帧头和指针所指的完整 uint16 样本。"""

        count = int(frame.sample_word_count)
        if count < 0 or count > TOF_RANGING_MAX_SAMPLES:
            raise Abi12IdentityError(
                f"标准帧 sample_word_count 超出 ABI12 上限: {count}"
            )
        if count and not bool(frame.sample_words):
            raise Abi12IdentityError(
                "标准帧 sample_word_count 非零但 sample_words 为空"
            )
        samples = (
            ctypes.string_at(frame.sample_words, count * ctypes.sizeof(ctypes.c_uint16))
            if count
            else b""
        )
        header = cls._copy_structure(frame, TofStageFrame)
        # 指针地址只代表当前进程生命周期；样本内容已经单独完整绑定。
        header.sample_words = ctypes.POINTER(ctypes.c_uint16)()
        return cls._structure_bytes(header, TofStageFrame), samples, count

    @staticmethod
    def _checked_uint(name: str, value: Any, bits: int) -> int:
        """在交给 ctypes 前拒绝负数和静默截断，保留跨端同一数值。"""

        try:
            checked = operator.index(value)
        except TypeError as exc:
            raise TypeError(f"{name} 必须是整数") from exc
        maximum = (1 << bits) - 1
        if checked < 0 or checked > maximum:
            raise ValueError(f"{name} 超出 uint{bits} 范围: {checked}")
        return checked

    @staticmethod
    def _wire_identity_sha256(name: str, value: Any) -> bytes:
        """把外部明文身份规范化为 Wire 摘要，禁止空值或隐式字符串化。"""

        if not isinstance(value, str):
            raise Abi12IdentityError(f"{name} 必须是非空文本")
        normalized = value.strip()
        if not normalized:
            raise Abi12IdentityError(f"{name} 必须是非空文本")
        return hashlib.sha256(normalized.encode("utf-8")).digest()

    @classmethod
    def _wire_identity_digest(
        cls, name: str, plaintext: Any, precomputed_sha256: bytes | None
    ) -> bytes:
        """优先采用已由MCU Wire证明的摘要，否则沿用明文身份规范化。"""

        if precomputed_sha256 is None:
            return cls._wire_identity_sha256(name, plaintext)
        if type(precomputed_sha256) is not bytes or len(precomputed_sha256) != 32:
            raise Abi12IdentityError(f"{name}_sha256 必须是 32 字节摘要")
        if not any(precomputed_sha256):
            raise Abi12IdentityError(f"{name}_sha256 不得全零")
        return precomputed_sha256

    @staticmethod
    def _wire_set_hash(target: Any, digest: bytes, name: str) -> None:
        """逐字节写入固定 32 字节数组，拒绝错误摘要长度。"""

        if type(digest) is not bytes or len(digest) != 32:
            raise Abi12IdentityError(f"{name} 必须是 32 字节 SHA-256")
        target[:] = digest

    def _assert_profile_integrity(self, profile: Any) -> None:
        """复验 Handle/Binding 所有权证明；测试裸结构不伪造证明。"""

        checker = getattr(profile, "assert_integrity", None)
        if callable(checker):
            checker()
            return
        verifier = getattr(profile, "verify", None)
        if callable(verifier):
            verifier(self)
            return
        owner = getattr(profile, "_tof_runtime_profile_owner", None)
        checker = getattr(owner, "assert_integrity", None)
        if callable(checker):
            checker()

    def _unwrap_profile(self, profile: Any) -> TofRangingProfile:
        """正式入口只借用带所有权证明的运行 Profile。"""

        if isinstance(profile, TofRangingProfile):
            owner = getattr(profile, "_tof_runtime_profile_owner", None)
            if owner is not None:
                self._assert_profile_integrity(owner)
                return profile
            if self._allow_unsafe_test_profiles:
                return profile
            raise TypeError(
                "生产 ABI 入口拒绝无所有者的裸 TofRangingProfile；"
                "必须提供 RuntimeProfileHandle 或已验证 ProfileBinding"
            )
        borrower = getattr(profile, "borrow_ctypes_profile", None)
        if callable(borrower):
            candidate = borrower(self)
            if isinstance(candidate, TofRangingProfile):
                return candidate
            raise TypeError("RuntimeProfile 借用接口未返回 TofRangingProfile")
        if self._allow_unsafe_test_profiles:
            for name in ("ctypes_profile", "raw_profile", "profile"):
                candidate = getattr(profile, name, None)
                if isinstance(candidate, TofRangingProfile):
                    return candidate
        raise TypeError("回放 Profile 未提供带所有权证明的 TofRangingProfile")

    @staticmethod
    def _unwrap_frame(frame: Any) -> TofStageFrame:
        """Controller 和 Pipeline 只接收已经规范化的标准帧。"""

        if isinstance(frame, Abi12CanonicalFrame):
            return frame.frame
        candidate = getattr(frame, "frame", None)
        if isinstance(candidate, TofStageFrame):
            return candidate
        if isinstance(frame, TofStageFrame):
            return frame
        raise TypeError("回放帧未提供 TofStageFrame")

    @staticmethod
    def _unwrap_pipeline(pipeline: Any) -> TofStagePipelineOutput:
        """ANALYSIS_READY 只允许提交唯一完整 StagePipelineOutput。"""

        if isinstance(pipeline, TofStagePipelineOutput):
            return pipeline
        candidate = getattr(pipeline, "raw_output", None)
        if isinstance(candidate, TofStagePipelineOutput):
            return candidate
        raise TypeError("分析结果未提供 TofStagePipelineOutput")

    @staticmethod
    def _unwrap_controller(controller: Any) -> Abi12ControllerSession:
        """拒绝把不透明上下文脱离锁定 Profile 单独传回 DLL。"""

        if isinstance(controller, Abi12ControllerSession):
            return controller
        raise TypeError("控制器句柄必须是 Abi12ControllerSession")

    @staticmethod
    def _controller_snapshot(output: TofRangeControllerOutput, call_status: int) -> Any:
        """把 ABI 输出转成上位机编排层只读摘要，不复制业务算法。"""

        from .replay_service import ControllerSnapshot, ControllerState

        raw_state = int(output.state)
        try:
            state: Any = ControllerState(raw_state)
        except ValueError:
            state = raw_state
        result = Abi12Runtime._copy_structure(output.result, TofRangeResult)
        status = int(call_status) if int(call_status) != 0 else int(output.status)
        return ControllerSnapshot(
            state=state,
            current_stage=int(output.current_stage),
            flow=int(output.flow),
            action=int(output.action),
            would_action=int(output.would_action),
            retry_count=int(output.retry_count),
            trace_step_count=int(output.trace_step_count),
            done=bool(output.done),
            status=status,
            reason=int(output.reason),
            result=result,
        )

    def controller_reset(self, profile: Any, options: Any) -> tuple[Any, Any]:
        """锁定一次 Profile 与会话配置并返回显式 INIT 状态。"""

        raw_profile = self._unwrap_profile(profile)
        config = TofRangeControllerConfig()
        config.struct_size = ctypes.sizeof(TofRangeControllerConfig)
        config.abi_version = TOF_RANGING_ABI_VERSION
        config.execution_mode = self._checked_uint(
            "execution_mode", options.execution_mode, 8
        )
        config.forced_stage = self._checked_uint(
            "forced_stage", options.forced_stage, 8
        )
        config.target_mode = self._checked_uint(
            "target_mode", options.target_mode, 8
        )
        config.target_scope = self._checked_uint(
            "target_scope", options.target_scope, 8
        )
        config.max_transitions = self._checked_uint(
            "max_transitions", options.max_transitions, 16
        )
        config.max_reprocess_per_frame = self._checked_uint(
            "max_reprocess_per_frame", options.max_reprocess_per_frame, 16
        )
        config.timeout_ms = self._checked_uint(
            "timeout_ms", options.timeout_ms, 32
        )
        context = TofRangeControllerContext()
        output = TofRangeControllerOutput()
        try:
            call_status = int(
                self._lib.tof_range_controller_reset(
                    ctypes.byref(context),
                    ctypes.byref(config),
                    ctypes.byref(raw_profile),
                    ctypes.byref(output),
                )
            )
        finally:
            # 原生 ABI 声明 Profile 只读；返回后复验可捕获错误 DLL 的越权写入。
            self._assert_profile_integrity(profile)
        keepalive = tuple(getattr(profile, "keepalive", ()))
        session = Abi12ControllerSession(context, raw_profile, (profile,) + keepalive)
        return session, self._controller_snapshot(output, call_status)

    def controller_step(
        self,
        controller: Any,
        event: Any,
        elapsed_ms: int,
        *,
        frame: Any | None = None,
        pipeline: Any | None = None,
    ) -> Any:
        """向公共状态机提交当前稳定状态唯一允许的一种事件。"""

        session = self._unwrap_controller(controller)
        # Controller 已复制外层 Profile，但参数载荷仍由会话调用方持有；每次 step 前
        # 复验原始所有者，阻止 reset 后篡改 payload 再绕过 Handle。
        if session.keepalive:
            self._assert_profile_integrity(session.keepalive[0])
        else:
            self._assert_profile_integrity(session.profile)
        message = TofRangeControllerEvent()
        message.struct_size = ctypes.sizeof(TofRangeControllerEvent)
        message.abi_version = TOF_RANGING_ABI_VERSION
        message.type = self._checked_uint("controller_event", event, 8)
        message.elapsed_ms = self._checked_uint("elapsed_ms", elapsed_ms, 32)
        message.source_status = 0
        message.source_reason = TOF_REASON_NONE
        raw_frame: TofStageFrame | None = None
        raw_pipeline: TofStagePipelineOutput | None = None
        if frame is not None:
            raw_frame = self._unwrap_frame(frame)
            message.frame = ctypes.pointer(raw_frame)
        if pipeline is not None:
            raw_pipeline = self._unwrap_pipeline(pipeline)
            message.pipeline_output = ctypes.pointer(raw_pipeline)
        output = TofRangeControllerOutput()
        try:
            call_status = int(
                self._lib.tof_range_controller_step(
                    ctypes.byref(session.context),
                    ctypes.byref(message),
                    ctypes.byref(output),
                )
            )
        finally:
            if session.keepalive:
                self._assert_profile_integrity(session.keepalive[0])
            else:
                self._assert_profile_integrity(session.profile)
        return self._controller_snapshot(output, call_status)

    def canonicalize(self, frame_record: Any) -> Abi12CanonicalFrame:
        """通过正式数据库适配器验证完整三段事务，再执行唯一 Canonicalizer。"""

        envelope = TofFrameEnvelope()
        if not isinstance(frame_record, Abi12DatabaseStageFrame):
            raise TypeError(
                "数据库回放必须提供完整三段事务的 Abi12DatabaseStageFrame"
            )
        call_status = int(
            self._lib.tof_adapt_database_bundle_stage(
                ctypes.byref(frame_record.bundle),
                self._checked_uint("stage_id", frame_record.stage_id, 8),
                ctypes.byref(envelope),
            )
        )
        keepalive = (frame_record,) + tuple(frame_record.keepalive)
        if call_status != 0:
            raise Abi12CallError(
                f"数据库 FrameBundle 适配失败: status={call_status}"
            )
        canonical = TofStageFrame()
        call_status = int(
            self._lib.tof_canonicalize_frame(
                ctypes.byref(envelope), ctypes.byref(canonical)
            )
        )
        if call_status != 0:
            raise Abi12CallError(f"FrameCanonicalizer 失败: status={call_status}")
        return Abi12CanonicalFrame(canonical, envelope, keepalive)

    def profile_identity(self, profile: Any) -> Mapping[str, Any]:
        """读取本次真正交给公共 C 的 Profile 哈希与版本身份。"""

        raw_profile = self._unwrap_profile(profile)
        return self._read_profile_identity(raw_profile)

    @staticmethod
    def _read_profile_identity(
        raw_profile: TofRangingProfile,
    ) -> Mapping[str, Any]:
        """供已完成自身证明的 Handle/Binding 读取原始身份。"""

        if type(raw_profile) is not TofRangingProfile:
            raise TypeError("Profile 身份读取只接受精确 TofRangingProfile")
        profile_version = int(raw_profile.profile_version)
        profile_hash = bytes(raw_profile.profile_hash)
        if not 1 <= profile_version <= 0xFFFFFFFF:
            raise Abi12IdentityError("实际 Profile version 必须位于 1..U32_MAX")
        if len(profile_hash) != 32 or not any(profile_hash):
            raise Abi12IdentityError("实际 Profile hash 必须是非零 SHA-256")
        return MappingProxyType(
            {
                "profile_version": profile_version,
                "profile_hash": profile_hash.hex(),
            }
        )

    def decide_stage(
        self,
        policy_input: TofStagePolicyInput,
        profile: Any,
        stage_id: int,
    ) -> TofStageDecision:
        """用已验证 Profile 的指定阶段策略调用唯一公共决策器。"""

        if type(policy_input) is not TofStagePolicyInput:
            raise TypeError("阶段决策输入必须是精确 TofStagePolicyInput")
        stage = self._checked_uint("stage_id", stage_id, 8)
        if stage not in (0, 1, 2):
            raise ValueError(f"非法策略阶段: {stage}")
        raw_profile = self._unwrap_profile(profile)
        policy = raw_profile.stage_policies[stage]
        if int(policy_input.stage_id) != stage or int(policy.stage_id) != stage:
            raise Abi12CallError("阶段策略输入、Profile 策略与请求阶段不一致")
        input_before = self._structure_bytes(policy_input, TofStagePolicyInput)
        policy_before = self._structure_bytes(policy, TofStagePolicy)
        payload_size = int(policy.parameters.payload_size)
        if payload_size < 0 or payload_size > 0xFFFFFFFF:
            raise Abi12CallError("阶段策略 payload_size 非法")
        if payload_size and not bool(policy.parameters.payload):
            raise Abi12CallError("阶段策略 payload 非零但指针为空")
        payload_before = (
            ctypes.string_at(policy.parameters.payload, payload_size)
            if payload_size
            else b""
        )
        try:
            decision = self._lib.tof_decide_stage(
                ctypes.byref(policy_input), ctypes.byref(policy)
            )
            if (
                self._structure_bytes(policy_input, TofStagePolicyInput)
                != input_before
                or self._structure_bytes(policy, TofStagePolicy) != policy_before
                or (
                    ctypes.string_at(policy.parameters.payload, payload_size)
                    if payload_size
                    else b""
                )
                != payload_before
            ):
                raise Abi12CallError(
                    "真实 tof_decide_stage 改写了只读输入或策略"
                )
            return self._copy_structure(decision, TofStageDecision)
        finally:
            self._assert_profile_integrity(profile)

    def reset_accumulator(self, profile: Any, stage_id: int) -> TofAccumContext:
        """按当前 Profile 的本段参数建立独立累加上下文。"""

        stage = self._checked_uint("stage_id", stage_id, 8)
        if stage not in (0, 1, 2):
            raise ValueError(f"非法累加阶段: {stage}")
        raw_profile = self._unwrap_profile(profile)
        params = raw_profile.accum_params[stage]
        context = TofAccumContext()
        try:
            call_status = int(
                self._lib.tof_accum_reset(ctypes.byref(context), ctypes.byref(params))
            )
        finally:
            self._assert_profile_integrity(profile)
        if call_status != 0:
            raise Abi12CallError(
                f"累加器复位失败: stage={stage}, status={call_status}"
            )
        return context

    def analyze_stage(
        self,
        frame: Any,
        profile: Any,
        accum_context: Any,
        *,
        execution_mode: int,
        target_mode: int,
        retry_count: int,
        environment_mask: Any | None,
    ) -> Any:
        """调用唯一生产 StagePipeline，并返回完整原子输出。"""

        from .replay_service import PipelineSnapshot, _issue_native_pipeline_proof

        raw_frame = self._unwrap_frame(frame)
        raw_profile = self._unwrap_profile(profile)
        if not isinstance(accum_context, TofAccumContext):
            raise TypeError("累加上下文必须是 TofAccumContext")
        raw_mask: TofEnvironmentResult | None = None
        if environment_mask is not None:
            if not isinstance(environment_mask, TofEnvironmentResult):
                candidate = getattr(environment_mask, "environment", None)
                if not isinstance(candidate, TofEnvironmentResult):
                    raise TypeError("环境掩码必须是 TofEnvironmentResult")
                raw_mask = candidate
            else:
                raw_mask = environment_mask
        checked_execution_mode = self._checked_uint(
            "execution_mode", execution_mode, 8
        )
        checked_target_mode = self._checked_uint("target_mode", target_mode, 8)
        checked_retry_count = self._checked_uint("retry_count", retry_count, 16)
        stage_id = int(raw_frame.stage_id)
        frame_bytes, sample_words_bytes, sample_word_count = (
            self._snapshot_stage_frame(raw_frame)
        )
        accum_context_bytes = self._structure_bytes(
            accum_context, TofAccumContext
        )
        environment_mask_bytes = (
            b""
            if raw_mask is None
            else self._structure_bytes(raw_mask, TofEnvironmentResult)
        )
        profile_version = int(raw_profile.profile_version)
        profile_hash = bytes(raw_profile.profile_hash).hex().upper()
        pipeline_input = TofStagePipelineInput()
        pipeline_input.struct_size = ctypes.sizeof(TofStagePipelineInput)
        pipeline_input.abi_version = TOF_RANGING_ABI_VERSION
        pipeline_input.execution_mode = checked_execution_mode
        pipeline_input.target_mode = checked_target_mode
        pipeline_input.retry_count = checked_retry_count
        pipeline_input.frame = ctypes.pointer(raw_frame)
        pipeline_input.profile = ctypes.pointer(raw_profile)
        if raw_mask is not None:
            pipeline_input.environment_mask = ctypes.pointer(raw_mask)
        output = TofStagePipelineOutput()
        try:
            call_status = int(
                self._lib.tof_analyze_stage_frame(
                    ctypes.byref(pipeline_input),
                    ctypes.byref(accum_context),
                    ctypes.byref(output),
                )
            )
        finally:
            self._assert_profile_integrity(profile)
        status = call_status if call_status != 0 else int(output.status)
        next_context = None
        if bool(output.accumulation_updated):
            next_context = self._copy_structure(
                output.next_accum_context, TofAccumContext
            )
        environment = self._copy_structure(
            output.analysis.environment, TofEnvironmentResult
        )
        proof = _issue_native_pipeline_proof(
            dll_sha256=self.sha256,
            stage_id=stage_id,
            execution_mode=checked_execution_mode,
            target_mode=checked_target_mode,
            retry_count=checked_retry_count,
            profile_hash=profile_hash,
            profile_version=profile_version,
            canonical_frame_bytes=frame_bytes,
            sample_words_bytes=sample_words_bytes,
            sample_word_count=sample_word_count,
            input_accum_context_bytes=accum_context_bytes,
            environment_mask_present=raw_mask is not None,
            environment_mask_bytes=environment_mask_bytes,
            pipeline_output_bytes=self._structure_bytes(
                output, TofStagePipelineOutput
            ),
            call_status=call_status,
            effective_status=status,
            pipeline_reason=int(output.reason),
            accumulation_updated=bool(output.accumulation_updated),
            accumulation_action=int(output.accum_step.action),
            accumulation_reason=int(output.accum_step.reason),
            accumulation_step_index=int(output.accum_step.step_index),
            accumulation_total=int(output.accum_step.accumulation_total),
        )
        snapshot = PipelineSnapshot(
            raw_output=output,
            accumulation_updated=bool(output.accumulation_updated),
            next_accum_context=next_context,
            environment_mask=environment,
            status=status,
            reason=int(output.reason),
            native_pipeline_proof=proof,
        )
        self._native_pipeline_proofs[proof] = (
            weakref.ref(snapshot),
            proof.proof_sha256,
            output,
        )
        return snapshot

    def verify_native_pipeline_proof(
        self,
        pipeline: Any,
        *,
        frame: Any = _NATIVE_PIPELINE_INPUT_UNSET,
        profile: Any = _NATIVE_PIPELINE_INPUT_UNSET,
        accum_context: Any = _NATIVE_PIPELINE_INPUT_UNSET,
        execution_mode: Any = _NATIVE_PIPELINE_INPUT_UNSET,
        target_mode: Any = _NATIVE_PIPELINE_INPUT_UNSET,
        retry_count: Any = _NATIVE_PIPELINE_INPUT_UNSET,
        environment_mask: Any = _NATIVE_PIPELINE_INPUT_UNSET,
    ) -> Any:
        """复验 proof 内容、原快照身份及可选的原始调用输入。

        仅复制字段、ctypes 输出或 proof 都不能通过本方法：proof 和返回的
        ``PipelineSnapshot`` 必须是当前 Runtime 执行 native 出口后登记的原对象。
        可选输入用于在保存快照后再次逐字节核对标准帧、样本和调用参数。
        """

        from .replay_service import (
            NativePipelineProof,
            NativePipelineProofError,
            PipelineSnapshot,
        )

        if type(pipeline) is not PipelineSnapshot:
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_SNAPSHOT_REQUIRED: 必须提供原始 PipelineSnapshot"
            )
        proof = pipeline.native_pipeline_proof
        if type(proof) is not NativePipelineProof:
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_PROOF_REQUIRED: 快照没有 native proof"
            )
        proof.assert_integrity()
        try:
            registered = self._native_pipeline_proofs[proof]
        except (AttributeError, KeyError, TypeError):
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_PROOF_NOT_ISSUED: proof 不属于当前 Runtime"
            ) from None
        snapshot_ref, registered_digest, registered_output = registered
        if (
            snapshot_ref() is not pipeline
            or registered_digest != proof.proof_sha256
            or registered_output is not pipeline.raw_output
        ):
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_PROOF_OBJECT_MISMATCH: 同形或复制对象不能冒充原快照"
            )
        if type(pipeline.raw_output) is not TofStagePipelineOutput:
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_OUTPUT_INVALID: 原快照输出类型已失效"
            )
        output_bytes = self._structure_bytes(
            pipeline.raw_output, TofStagePipelineOutput
        )
        if output_bytes != proof.pipeline_output_bytes:
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_OUTPUT_TAMPERED: 完整 StagePipeline 输出已改变"
            )
        if (
            bool(pipeline.accumulation_updated) != proof.accumulation_updated
            or int(pipeline.status) != proof.effective_status
            or int(pipeline.reason) != proof.pipeline_reason
        ):
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_SNAPSHOT_TAMPERED: 快照摘要与原生输出不一致"
            )

        frozen_frame = TofStageFrame.from_buffer_copy(proof.canonical_frame_bytes)
        frozen_output = TofStagePipelineOutput.from_buffer_copy(
            proof.pipeline_output_bytes
        )
        if (
            int(frozen_frame.stage_id) != proof.stage_id
            or int(frozen_frame.sample_word_count) != proof.sample_word_count
            or int(frozen_output.accum_step.action) != proof.accumulation_action
            or int(frozen_output.policy_input.accumulation_action)
            != proof.accumulation_action
            or int(frozen_output.accum_step.reason) != proof.accumulation_reason
            or int(frozen_output.accum_step.step_index)
            != proof.accumulation_step_index
            or int(frozen_output.accum_step.accumulation_total)
            != proof.accumulation_total
            or bool(frozen_output.accumulation_updated)
            != proof.accumulation_updated
            or int(frozen_output.reason) != proof.pipeline_reason
        ):
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_FACT_MISMATCH: proof 字段不再对应原生字节"
            )
        expected_status = (
            proof.call_status
            if proof.call_status != 0
            else int(frozen_output.status)
        )
        if expected_status != proof.effective_status:
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_STATUS_MISMATCH: native 调用状态组合失效"
            )
        if proof.dll_sha256 != str(self.sha256).upper():
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_DLL_MISMATCH: proof 与当前 DLL SHA 不一致"
            )
        if proof.effective_status == 0 and (
            int(frozen_output.stage_id) != proof.stage_id
            or int(frozen_output.profile_version) != proof.profile_version
            or bytes(frozen_output.profile_hash).hex().upper()
            != proof.profile_hash
            or int(frozen_output.policy_input.stage_id) != proof.stage_id
            or int(frozen_output.policy_input.execution_mode)
            != proof.execution_mode
            or int(frozen_output.policy_input.retry_count) != proof.retry_count
        ):
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_NATIVE_IDENTITY_MISMATCH: 成功输出未回传锁定身份"
            )

        if frame is not _NATIVE_PIPELINE_INPUT_UNSET:
            raw_frame = self._unwrap_frame(frame)
            header, samples, count = self._snapshot_stage_frame(raw_frame)
            if (
                header != proof.canonical_frame_bytes
                or samples != proof.sample_words_bytes
                or count != proof.sample_word_count
            ):
                raise NativePipelineProofError(
                    "NATIVE_PIPELINE_FRAME_MISMATCH: 标准帧头或完整样本不一致"
                )
        if profile is not _NATIVE_PIPELINE_INPUT_UNSET:
            raw_profile = self._unwrap_profile(profile)
            if (
                int(raw_profile.profile_version) != proof.profile_version
                or bytes(raw_profile.profile_hash).hex().upper()
                != proof.profile_hash
            ):
                raise NativePipelineProofError(
                    "NATIVE_PIPELINE_PROFILE_MISMATCH: Profile hash/version 不一致"
                )
        if accum_context is not _NATIVE_PIPELINE_INPUT_UNSET:
            if type(accum_context) is not TofAccumContext:
                raise NativePipelineProofError(
                    "NATIVE_PIPELINE_ACCUM_CONTEXT_INVALID: 累加上下文类型非法"
                )
            if self._structure_bytes(
                accum_context, TofAccumContext
            ) != proof.input_accum_context_bytes:
                raise NativePipelineProofError(
                    "NATIVE_PIPELINE_ACCUM_CONTEXT_MISMATCH: 输入累加上下文不一致"
                )
        for name, supplied, bits, expected in (
            ("execution_mode", execution_mode, 8, proof.execution_mode),
            ("target_mode", target_mode, 8, proof.target_mode),
            ("retry_count", retry_count, 16, proof.retry_count),
        ):
            if supplied is not _NATIVE_PIPELINE_INPUT_UNSET and (
                self._checked_uint(name, supplied, bits) != expected
            ):
                raise NativePipelineProofError(
                    f"NATIVE_PIPELINE_CALL_INPUT_MISMATCH: {name} 不一致"
                )
        if environment_mask is not _NATIVE_PIPELINE_INPUT_UNSET:
            raw_mask: TofEnvironmentResult | None = None
            if environment_mask is not None:
                if isinstance(environment_mask, TofEnvironmentResult):
                    raw_mask = environment_mask
                else:
                    candidate = getattr(environment_mask, "environment", None)
                    if not isinstance(candidate, TofEnvironmentResult):
                        raise NativePipelineProofError(
                            "NATIVE_PIPELINE_ENVIRONMENT_MASK_INVALID: 环境掩码类型非法"
                        )
                    raw_mask = candidate
            supplied_bytes = (
                b""
                if raw_mask is None
                else self._structure_bytes(raw_mask, TofEnvironmentResult)
            )
            if (
                (raw_mask is not None) != proof.environment_mask_present
                or supplied_bytes != proof.environment_mask_bytes
            ):
                raise NativePipelineProofError(
                    "NATIVE_PIPELINE_ENVIRONMENT_MASK_MISMATCH: 环境掩码不一致"
                )
        return proof

    def _prepare_trace_wire_frame_input(
        self,
        *,
        frame_sequence: int,
        capture_id: str,
        session_id: str,
        frame: Any,
        pipeline: Any,
        policy_decision: Any,
        controller_step: Any,
        capture_id_sha256: bytes | None = None,
        session_id_sha256: bytes | None = None,
    ) -> tuple[TofTraceWireFrameInput, tuple[Any, ...]]:
        """构造唯一 FRAME Wire 输入，并固定本次原生调用借用对象的生命周期。"""

        sequence = self._checked_uint("frame_sequence", frame_sequence, 32)
        if sequence == 0:
            raise Abi12IdentityError("frame_sequence 必须位于 1..U32_MAX")
        raw_frame = self._unwrap_frame(frame)
        raw_output = self._unwrap_pipeline(pipeline)
        # 只有当前 Runtime 真实执行并登记的 PipelineSnapshot 才能进入 Wire。
        self.verify_native_pipeline_proof(pipeline, frame=frame)
        if type(policy_decision) is not TofStageDecision:
            raise TypeError("Wire FRAME 只接受精确 TofStageDecision")
        if type(controller_step) is not TofTraceStep:
            raise TypeError("Wire FRAME 只接受精确 TofTraceStep")

        wire_input = TofTraceWireFrameInput()
        wire_input.struct_size = ctypes.sizeof(TofTraceWireFrameInput)
        wire_input.abi_version = TOF_RANGING_ABI_VERSION
        wire_input.frame_sequence = sequence
        wire_input.reserved0 = 0
        self._wire_set_hash(
            wire_input.capture_id_sha256,
            self._wire_identity_digest(
                "capture_id", capture_id, capture_id_sha256
            ),
            "capture_id_sha256",
        )
        self._wire_set_hash(
            wire_input.session_id_sha256,
            self._wire_identity_digest(
                "session_id", session_id, session_id_sha256
            ),
            "session_id_sha256",
        )
        self._wire_set_hash(
            wire_input.producer_binary_sha256,
            bytes.fromhex(self.sha256),
            "producer_binary_sha256",
        )
        wire_input.frame = ctypes.pointer(raw_frame)
        wire_input.pipeline_output = ctypes.pointer(raw_output)
        wire_input.policy_decision = ctypes.pointer(policy_decision)
        wire_input.controller_step = ctypes.pointer(controller_step)
        return wire_input, (
            raw_frame,
            raw_output,
            policy_decision,
            controller_step,
        )

    def encode_trace_wire_frame(
        self,
        *,
        frame_sequence: int,
        capture_id: str,
        session_id: str,
        frame: Any,
        pipeline: Any,
        policy_decision: Any,
        controller_step: Any,
        capture_id_sha256: bytes | None = None,
        session_id_sha256: bytes | None = None,
    ) -> bytes:
        """由公共 C 连续编码同帧十模块事实，Python 不重算算法字段。"""

        wire_input, keepalive = self._prepare_trace_wire_frame_input(
            frame_sequence=frame_sequence,
            capture_id=capture_id,
            session_id=session_id,
            frame=frame,
            pipeline=pipeline,
            policy_decision=policy_decision,
            controller_step=controller_step,
            capture_id_sha256=capture_id_sha256,
            session_id_sha256=session_id_sha256,
        )

        storage = (ctypes.c_uint8 * TOF_TRACE_WIRE_MAXIMUM_FRAME_RECORD_BYTES)()
        written = ctypes.c_uint32(0)
        status = int(
            self._lib.tof_trace_wire_encode_frame(
                ctypes.byref(wire_input),
                storage,
                len(storage),
                ctypes.byref(written),
            )
        )
        size = int(written.value)
        if status != 0:
            raise Abi12CallError(
                f"Wire FRAME 编码失败: status={status}, required={size}"
            )
        if not TOF_TRACE_WIRE_HEADER_BYTES < size <= len(storage):
            raise Abi12CallError(f"Wire FRAME 返回非法长度: {size}")
        _ = keepalive
        return bytes(storage[:size])

    def _prepare_trace_wire_session_input(
        self,
        *,
        session_sequence: int,
        session_id: str,
        controller_state: int,
        profile: Any,
        result: Any,
        session_id_sha256: bytes | None = None,
    ) -> tuple[TofTraceWireSessionInput, tuple[Any, ...]]:
        """构造唯一 SESSION_END Wire 输入，并固定 Profile/结果借用期。"""

        sequence = self._checked_uint("session_sequence", session_sequence, 32)
        if sequence == 0:
            raise Abi12IdentityError("session_sequence 必须位于 1..U32_MAX")
        state = self._checked_uint("controller_state", controller_state, 8)
        if state != 7:
            raise Abi12CallError("Wire SESSION_END 只允许 Controller DONE 状态")
        raw_profile = self._unwrap_profile(profile)
        if type(result) is not TofRangeResult:
            raise TypeError("Wire SESSION_END 只接受精确 TofRangeResult")

        wire_input = TofTraceWireSessionInput()
        wire_input.struct_size = ctypes.sizeof(TofTraceWireSessionInput)
        wire_input.abi_version = TOF_RANGING_ABI_VERSION
        wire_input.session_sequence = sequence
        wire_input.controller_state = state
        wire_input.profile_version = int(raw_profile.profile_version)
        self._wire_set_hash(
            wire_input.profile_hash,
            bytes(raw_profile.profile_hash),
            "profile_hash",
        )
        self._wire_set_hash(
            wire_input.session_id_sha256,
            self._wire_identity_digest(
                "session_id", session_id, session_id_sha256
            ),
            "session_id_sha256",
        )
        self._wire_set_hash(
            wire_input.producer_binary_sha256,
            bytes.fromhex(self.sha256),
            "producer_binary_sha256",
        )
        wire_input.result = ctypes.pointer(result)
        return wire_input, (raw_profile, result)

    def encode_trace_wire_session_end(
        self,
        *,
        session_sequence: int,
        session_id: str,
        controller_state: int,
        profile: Any,
        result: Any,
        session_id_sha256: bytes | None = None,
    ) -> bytes:
        """仅在 Controller DONE 后由公共 C 连续编码唯一会话最终结果。"""

        wire_input, keepalive = self._prepare_trace_wire_session_input(
            session_sequence=session_sequence,
            session_id=session_id,
            controller_state=controller_state,
            profile=profile,
            result=result,
            session_id_sha256=session_id_sha256,
        )

        storage = (ctypes.c_uint8 * TOF_TRACE_WIRE_SESSION_RECORD_BYTES)()
        written = ctypes.c_uint32(0)
        status = int(
            self._lib.tof_trace_wire_encode_session_end(
                ctypes.byref(wire_input),
                storage,
                len(storage),
                ctypes.byref(written),
            )
        )
        size = int(written.value)
        if status != 0:
            raise Abi12CallError(
                f"Wire SESSION_END 编码失败: status={status}, required={size}"
            )
        if size != TOF_TRACE_WIRE_SESSION_RECORD_BYTES:
            raise Abi12CallError(f"Wire SESSION_END 返回非法长度: {size}")
        _ = keepalive
        return bytes(storage[:size])

    @staticmethod
    def _collect_trace_wire_chunks(
        native_writer: Any,
        wire_input: Any,
        *,
        record_name: str,
    ) -> tuple[bytes, ...]:
        """收集 MCU 同源回调出口，逐块强制执行一百九十二字节上限。"""

        chunks: list[bytes] = []
        callback_errors: list[str] = []

        @TofTraceWireWriteFn
        def collect_chunk(
            _user_context: Any,
            chunk: Any,
            chunk_size: int,
        ) -> int:
            size = int(chunk_size)
            if (
                size <= 0
                or size > TOF_TRACE_WIRE_MAX_CHUNK_BYTES
                or not bool(chunk)
            ):
                callback_errors.append(
                    f"{record_name} 回调块非法: size={size}"
                )
                return -1
            chunks.append(ctypes.string_at(chunk, size))
            return 0

        written = ctypes.c_uint32(0)
        status = int(
            native_writer(
                ctypes.byref(wire_input),
                collect_chunk,
                None,
                ctypes.byref(written),
            )
        )
        if callback_errors:
            raise Abi12CallError(callback_errors[0])
        if status != 0:
            raise Abi12CallError(
                f"{record_name} 分块编码失败: status={status}, "
                f"written={int(written.value)}"
            )
        total = sum(len(chunk) for chunk in chunks)
        if total != int(written.value) or not chunks:
            raise Abi12CallError(
                f"{record_name} 分块总长不一致: chunks={total}, "
                f"written={int(written.value)}"
            )
        return tuple(chunks)

    def encode_trace_wire_frame_chunks(
        self,
        *,
        frame_sequence: int,
        capture_id: str,
        session_id: str,
        frame: Any,
        pipeline: Any,
        policy_decision: Any,
        controller_step: Any,
        capture_id_sha256: bytes | None = None,
        session_id_sha256: bytes | None = None,
    ) -> tuple[bytes, ...]:
        """调用 MCU 使用的同源 FRAME 分块出口，供固件适配和跨端验收。"""

        wire_input, keepalive = self._prepare_trace_wire_frame_input(
            frame_sequence=frame_sequence,
            capture_id=capture_id,
            session_id=session_id,
            frame=frame,
            pipeline=pipeline,
            policy_decision=policy_decision,
            controller_step=controller_step,
            capture_id_sha256=capture_id_sha256,
            session_id_sha256=session_id_sha256,
        )
        chunks = self._collect_trace_wire_chunks(
            self._lib.tof_trace_wire_write_frame,
            wire_input,
            record_name="Wire FRAME",
        )
        _ = keepalive
        return chunks

    def encode_trace_wire_session_end_chunks(
        self,
        *,
        session_sequence: int,
        session_id: str,
        controller_state: int,
        profile: Any,
        result: Any,
        session_id_sha256: bytes | None = None,
    ) -> tuple[bytes, ...]:
        """调用 MCU 使用的同源 SESSION_END 分块出口并返回有序块。"""

        wire_input, keepalive = self._prepare_trace_wire_session_input(
            session_sequence=session_sequence,
            session_id=session_id,
            controller_state=controller_state,
            profile=profile,
            result=result,
            session_id_sha256=session_id_sha256,
        )
        chunks = self._collect_trace_wire_chunks(
            self._lib.tof_trace_wire_write_session_end,
            wire_input,
            record_name="Wire SESSION_END",
        )
        _ = keepalive
        return chunks

    def get_trace(self, controller: Any) -> TofRangeTrace:
        """取得公共 Controller 的固定容量 Trace，不在 Python 重建路径。"""

        session = self._unwrap_controller(controller)
        trace = TofRangeTrace()
        call_status = int(
            self._lib.tof_range_controller_get_trace(
                ctypes.byref(session.context), ctypes.byref(trace)
            )
        )
        if call_status != 0:
            raise Abi12CallError(f"读取 RangeTrace 失败: status={call_status}")
        return trace
