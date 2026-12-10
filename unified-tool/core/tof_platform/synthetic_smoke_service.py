"""统一 ToF 训练平台的合成 STP1 生产烟测服务。

本模块只生成三条版本化合成接收波形，并把它们送入真实 ABI12 公共 DLL。
强度、SNR、脉宽能量、频率位置和稳定度均由公共 C 产生；Python 只负责
构造合成输入、显式离线标签、有限整数 Q16 搜索空间和页面可展示的摘要。

本服务永久属于 ``SYNTHETIC / NEVER``，不能证明 T1/V1/F1、物理覆盖、
测距精度或整机性能，也不提供任何设备写入、Flash 或烧录能力。
"""

from __future__ import annotations

import copy
import ctypes
import hashlib
import threading
import zlib
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Mapping, NamedTuple

from . import abi12
from . import training_service as training
from .frame_contract import (
    FRAME_SCHEMA_VERSION,
    BundleStatus,
    DatasetRole,
    FrameBundleRecord,
    FrameEnvelopeRecord,
    MetadataPrefixLayout,
    SourceKind,
    StageConfigRecord,
    StageId,
    StageSlot,
    SlotStatus,
    VersionChain,
    WaveformSemantics,
)
from .frame_marshalling import marshal_database_frame_bundle
from .profile_binding import (
    bind_stage_policy_delta,
    runtime_profile_graph_sha256,
    stage_policy_runtime_sha256,
)
from .profile_contract import Abi12BaselineIdentity, StagePolicyStp1DeltaPackage
from .replay_service import (
    ControllerState,
    ReplayAdmission,
    ReplayOptions,
    StageFrameSource,
    TofReplayService,
)


REAL_PUBLIC_DLL = Path(
    "E:/tof/ruanjianshenzhenxuexi/tof-ranging-core/build/bin/"
    "tof_ranging_core.dll"
)
TRAINING_ITEM_ID = "SYNTHETIC_STAGE_POLICY_LINEAR_V1_SMOKE"
SEARCH_ID = "SYNTHETIC_STP1_S0_THREE_POINT_Q16_V1"
STAGE_ID = 0
SAMPLE_COUNT = 128
PROFILE_VERSION = 17
BASELINE_ADC = 20
FREQUENCY_LOW_HZ = 60_000_000
FREQUENCY_MID_HZ = 70_000_000
FREQUENCY_HIGH_HZ = 80_000_000
FREQUENCY_CONTROL_CODE = 12_000
Q16_ONE = 65_536

FEATURE_STRENGTH = 1 << 0
FEATURE_SNR = 1 << 1
FEATURE_WIDTH = 1 << 2
FEATURE_FREQUENCY = 1 << 3
FEATURE_STABILITY = 1 << 4
REQUIRED_FEATURE_MASK = FEATURE_STRENGTH | FEATURE_SNR | FEATURE_WIDTH
OPTIONAL_FEATURE_MASK = FEATURE_FREQUENCY

ACTION_ACCEPT = 1
ACTION_RETRY_S0 = 2
ACTION_RETRY_S1 = 3
ACTION_RETRY_S2 = 4
ACTION_GOTO_S1 = 5
ACTION_GOTO_S2 = 6
ACTION_NO_TARGET = 7
FORCED_SHADOW_MODE = 1
WAVEFORM_PER_SHOT_AVERAGE = 2
PARAMETER_SECTION_STP1 = 0x53545031
POLICY_LINEAR_V1 = 1
POLICY_LINEAR_V1_VERSION = 1
POLICY_PARAMS_SCHEMA_VERSION = 1
FEATURE_NORMALIZATION_LINEAR_V1 = 1
FEATURE_NORMALIZATION_LINEAR_V1_VERSION = 1

GRADIENT_STRENGTH_SCALE_Q16 = 256 * Q16_ONE
GRADIENT_SNR_SCALE_Q16 = 256 * Q16_ONE
GRADIENT_WIDTH_SCALE_Q16 = 16 * Q16_ONE
GRADIENT_STABILITY_SCALE_Q16 = Q16_ONE
# 三段递归烟测使用单帧终止的独立合成基线：它只验证 FrameBundle、
# Profile 绑定、Pipeline、Controller 与 Trace 接口；多帧累加和重试另有
# 独立契约测试，不能在同一 16 步 Trace 烟测中混成性能结论。
RECURSIVE_ACCUMULATIONS = (1,)
RECURSIVE_STAGE_WAVE_NAMES = ("medium", "medium", "strong_wide")

ACTION_LABELS: Mapping[int, str] = {
    ACTION_ACCEPT: "ACCEPT",
    ACTION_RETRY_S0: "RETRY_S0",
    ACTION_RETRY_S1: "RETRY_S1",
    ACTION_RETRY_S2: "RETRY_S2",
    ACTION_GOTO_S1: "GOTO_S1",
    ACTION_GOTO_S2: "GOTO_S2",
    ACTION_NO_TARGET: "NO_TARGET",
}
EXPECTED_ACTIONS: Mapping[str, int] = {
    "weak_narrow": ACTION_GOTO_S2,
    "medium": ACTION_GOTO_S1,
    "strong_wide": ACTION_ACCEPT,
}


class _CandidateSpec(NamedTuple):
    required_feature_mask: int
    optional_feature_mask: int
    strength_weight_q16: int
    snr_weight_q16: int
    width_weight_q16: int
    frequency_weight_q16: int
    stability_weight_q16: int
    bias_q16: int
    accept_threshold_q16: int
    s0_goto_s1_threshold_q16: int
    ambiguity_margin_q16: int


@dataclass(frozen=True)
class _FactSpec:
    near_guard_pass: bool
    signal_valid: bool
    target_identity_correct: bool
    model_covered: bool
    distance_quality_pass: bool
    repeat_stable: bool
    stage_cost: int


@dataclass
class _ProfileFixture:
    """保持 Profile 借用的所有 ctypes 参数载荷存活。"""

    profile: abi12.TofRangingProfile
    wave_payload: abi12.TofLegacyI2WaveParams
    signal_payload: abi12.TofLegacyI2SignalParams
    policy_payloads: tuple[abi12.TofStagePolicyLinearV1Params, ...]
    distance_payload: abi12.TofLegacyI2DistanceParams

    @property
    def ctypes_profile(self) -> abi12.TofRangingProfile:
        return self.profile

    @property
    def keepalive(self) -> tuple[object, ...]:
        return (
            self.wave_payload,
            self.signal_payload,
            *self.policy_payloads,
            self.distance_payload,
        )


@dataclass
class _WaveCase:
    name: str
    samples: ctypes.Array
    frame: abi12.TofStageFrame


@dataclass
class _SyntheticRunFixture:
    profile_fixture: _ProfileFixture
    cases: tuple[_WaveCase, ...]
    accumulation_payload: abi12.TofLegacyI2AccumParams
    terminal_snapshots: tuple[Any, ...]
    observations: tuple[training.NativePolicyObservation, ...]
    labels: tuple[training.ExplicitStagePolicyLabel, ...]
    request: training.StagePolicyTrainingRequest

    @property
    def keepalive(self) -> tuple[object, ...]:
        return (
            self.profile_fixture,
            *self.profile_fixture.keepalive,
            *self.cases,
            self.accumulation_payload,
            *self.terminal_snapshots,
            *self.observations,
            *self.labels,
            self.request,
        )


_WAVE_SPECS: tuple[tuple[str, tuple[tuple[int, int], ...]], ...] = (
    (
        "weak_narrow",
        ((-3, 10), (-2, 35), (-1, 80), (0, 110), (1, 80), (2, 35), (3, 10)),
    ),
    (
        "medium",
        (
            (-4, 15), (-3, 35), (-2, 75), (-1, 125), (0, 155),
            (1, 125), (2, 75), (3, 35), (4, 15),
        ),
    ),
    (
        "strong_wide",
        (
            (-6, 15), (-5, 35), (-4, 70), (-3, 115), (-2, 155),
            (-1, 170), (0, 170), (1, 170), (2, 155), (3, 115),
            (4, 70), (5, 35), (6, 15),
        ),
    ),
)

_FACT_SPECS: Mapping[str, _FactSpec] = {
    "weak_narrow": _FactSpec(True, True, True, False, False, False, 3),
    "medium": _FactSpec(True, True, True, True, False, True, 2),
    "strong_wide": _FactSpec(True, True, True, True, True, True, 0),
}

_CANDIDATE_SPECS: tuple[_CandidateSpec, ...] = (
    _CandidateSpec(
        REQUIRED_FEATURE_MASK, OPTIONAL_FEATURE_MASK, Q16_ONE, 0, 0, 0, 0, 0,
        42_000, 35_000, 0,
    ),
    _CandidateSpec(
        REQUIRED_FEATURE_MASK, OPTIONAL_FEATURE_MASK, Q16_ONE, Q16_ONE // 4,
        0, 0, 0, 0, 49_000, 40_000, 0,
    ),
    _CandidateSpec(
        REQUIRED_FEATURE_MASK, OPTIONAL_FEATURE_MASK, Q16_ONE // 2,
        Q16_ONE // 2, Q16_ONE // 2, 0, 0, 0, 47_000, 36_000, 0,
    ),
)

_run_lock = threading.Lock()
_last_result: dict[str, Any] | None = None


def _structure_bytes(value: ctypes.Structure) -> bytes:
    return ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))


def _crc32(value: ctypes.Structure) -> int:
    return zlib.crc32(_structure_bytes(value)) & 0xFFFFFFFF


def _fill_hash(target: ctypes.Array, seed: int) -> None:
    for index in range(len(target)):
        target[index] = (seed + index) & 0xFF


def _content_addressed_id(prefix: str, *parts: object) -> str:
    material = "|".join(str(part) for part in parts).encode("utf-8")
    return f"{prefix}-{hashlib.sha256(material).hexdigest().upper()}"


def _action_mask(stage: int) -> int:
    if stage == 0:
        actions = (ACTION_ACCEPT, ACTION_RETRY_S0, ACTION_GOTO_S1, ACTION_GOTO_S2)
    elif stage == 1:
        actions = (ACTION_ACCEPT, ACTION_RETRY_S1, ACTION_GOTO_S2)
    else:
        actions = (ACTION_ACCEPT, ACTION_RETRY_S2, ACTION_NO_TARGET)
    return sum(1 << action for action in actions)


def _make_policy(
    stage: int, payload: abi12.TofStagePolicyLinearV1Params
) -> abi12.TofStagePolicy:
    """构造与公共 C STP1 合约一致的策略外壳和载荷。"""

    payload.struct_size = ctypes.sizeof(payload)
    payload.schema_version = POLICY_PARAMS_SCHEMA_VERSION
    payload.policy_id = POLICY_LINEAR_V1
    payload.policy_version = POLICY_LINEAR_V1_VERSION
    payload.feature_schema_version = abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION
    payload.stage_id = stage
    payload.required_feature_mask = FEATURE_STRENGTH | FEATURE_SNR
    payload.optional_feature_mask = FEATURE_WIDTH | FEATURE_FREQUENCY | FEATURE_STABILITY
    payload.strength_weight_q16 = Q16_ONE
    payload.snr_weight_q16 = Q16_ONE
    payload.width_weight_q16 = 32_768
    payload.frequency_weight_q16 = 16_384
    payload.stability_weight_q16 = 16_384
    payload.accept_threshold_q16 = 60_000
    payload.s0_goto_s1_threshold_q16 = 30_000 if stage == 0 else 0
    payload.ambiguity_margin_q16 = 500

    policy = abi12.TofStagePolicy()
    policy.struct_size = ctypes.sizeof(policy)
    policy.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
    policy.stage_id = stage
    policy.max_retries = 2
    policy.allowed_actions_mask = _action_mask(stage)
    policy.policy_id = POLICY_LINEAR_V1
    policy.policy_version = POLICY_LINEAR_V1_VERSION
    policy.parameters.struct_size = ctypes.sizeof(abi12.TofParameterBlock)
    policy.parameters.schema_version = POLICY_PARAMS_SCHEMA_VERSION
    policy.parameters.section_id = PARAMETER_SECTION_STP1
    policy.parameters.payload_size = ctypes.sizeof(payload)
    policy.parameters.payload_crc32 = _crc32(payload)
    policy.parameters.payload = ctypes.cast(ctypes.pointer(payload), ctypes.c_void_p)
    return policy


def _build_profile_fixture() -> _ProfileFixture:
    """建立能通过真实 ABI12 Pipeline 的完整三阶段调频 Profile。"""

    profile = abi12.TofRangingProfile()
    profile.struct_size = ctypes.sizeof(profile)
    profile.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
    profile.profile_version = PROFILE_VERSION
    profile.product_mode = abi12.TOF_PRODUCT_MODE_FREQUENCY_TUNED
    _fill_hash(profile.profile_hash, 0x80)

    wave_payload = abi12.TofLegacyI2WaveParams()
    wave_payload.struct_size = ctypes.sizeof(wave_payload)
    wave_payload.schema_version = abi12.TOF_LEGACY_I2_WAVE_PARAMS_SCHEMA_VERSION
    wave_payload.algorithm_id = abi12.TOF_WAVE_ALGORITHM_LEGACY_I2_V886
    wave_payload.algorithm_version = abi12.TOF_LEGACY_I2_WAVE_ALGORITHM_VERSION
    wave_payload.max_samples = 1600
    wave_payload.max_candidates = 4
    profile.wave_params.struct_size = ctypes.sizeof(profile.wave_params)
    profile.wave_params.schema_version = abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION
    profile.wave_params.max_samples = abi12.TOF_RANGING_MAX_SAMPLES
    profile.wave_params.max_candidates = abi12.TOF_RANGING_MAX_CANDIDATES
    profile.wave_params.parameters.struct_size = ctypes.sizeof(abi12.TofParameterBlock)
    profile.wave_params.parameters.schema_version = abi12.TOF_LEGACY_I2_WAVE_PARAMS_SCHEMA_VERSION
    profile.wave_params.parameters.section_id = abi12.TOF_PARAMETER_SECTION_LEGACY_I2_WAVE
    profile.wave_params.parameters.payload_size = ctypes.sizeof(wave_payload)
    profile.wave_params.parameters.payload_crc32 = _crc32(wave_payload)
    profile.wave_params.parameters.payload = ctypes.cast(
        ctypes.pointer(wave_payload), ctypes.c_void_p
    )

    signal_payload = abi12.TofLegacyI2SignalParams()
    signal_payload.struct_size = ctypes.sizeof(signal_payload)
    signal_payload.schema_version = abi12.TOF_LEGACY_I2_SIGNAL_PARAMS_SCHEMA_VERSION
    signal_payload.algorithm_id = abi12.TOF_SIGNAL_ALGORITHM_LEGACY_I2_V886
    signal_payload.algorithm_version = abi12.TOF_LEGACY_I2_SIGNAL_ALGORITHM_VERSION
    signal_payload.min_z_x100 = 450
    signal_payload.min_local_margin_adc = 6
    signal_payload.min_global_margin_adc = 6
    signal_payload.min_width_x100 = 180
    signal_payload.max_width_x100 = 800
    signal_payload.head_guard_bins = 2
    signal_payload.tail_guard_bins = 3

    policy_payloads: list[abi12.TofStagePolicyLinearV1Params] = []
    for stage in range(3):
        config = profile.stage_configs[stage]
        config.struct_size = ctypes.sizeof(config)
        config.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
        config.stage_id = stage
        config.tuning_mode = 1
        config.frequency_valid = 1
        config.frequency_control_code_valid = 1
        config.frequency_low_hz = FREQUENCY_LOW_HZ
        config.frequency_high_hz = FREQUENCY_HIGH_HZ
        config.frequency_set_hz = FREQUENCY_MID_HZ
        config.frequency_set_control_code = FREQUENCY_CONTROL_CODE
        config.accumulation_budget = 8
        config.wave_sample_count = SAMPLE_COUNT
        config.sample_period_ps = 1_000
        config.profile_version = PROFILE_VERSION
        _fill_hash(config.stage_config_hash, 1 + stage * 32)
        config.frequency_low_control_code = 10_000
        config.frequency_high_control_code = 14_000

        near = profile.near_field_params[stage]
        near.struct_size = ctypes.sizeof(near)
        near.schema_version = abi12.TOF_RANGING_NEAR_FIELD_SCHEMA_VERSION
        near.stage_id = stage
        near.dynamic_front_enabled = 0

        policy_payload = abi12.TofStagePolicyLinearV1Params()
        profile.stage_policies[stage] = _make_policy(stage, policy_payload)
        policy_payloads.append(policy_payload)

        signal = profile.signal_params[stage]
        signal.struct_size = ctypes.sizeof(signal)
        signal.schema_version = abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION
        signal.stage_id = stage
        signal.parameters.struct_size = ctypes.sizeof(abi12.TofParameterBlock)
        signal.parameters.schema_version = abi12.TOF_LEGACY_I2_SIGNAL_PARAMS_SCHEMA_VERSION
        signal.parameters.section_id = abi12.TOF_PARAMETER_SECTION_LEGACY_I2_SIGNAL
        signal.parameters.payload_size = ctypes.sizeof(signal_payload)
        signal.parameters.payload_crc32 = _crc32(signal_payload)
        signal.parameters.payload = ctypes.cast(
            ctypes.pointer(signal_payload), ctypes.c_void_p
        )

        accum = profile.accum_params[stage]
        accum.struct_size = ctypes.sizeof(accum)
        accum.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
        accum.stage_id = stage
        accum.track_capacity = abi12.TOF_RANGING_ACCUM_TRACK_COUNT
        accum.algorithm_id = 1
        accum.algorithm_version = 1
        accum.max_steps = 3
        accum.max_total_accumulation = 3

        refine = profile.refine_params[stage]
        refine.struct_size = ctypes.sizeof(refine)
        refine.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
        refine.stage_id = stage

        environment = profile.environment_params[stage]
        environment.struct_size = ctypes.sizeof(environment)
        environment.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
        environment.stage_id = stage

        features = profile.stage_feature_params[stage]
        features.struct_size = ctypes.sizeof(features)
        features.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
        features.algorithm_id = FEATURE_NORMALIZATION_LINEAR_V1
        features.algorithm_version = FEATURE_NORMALIZATION_LINEAR_V1_VERSION
        features.stage_id = stage
        features.enabled_feature_mask = (
            FEATURE_STRENGTH | FEATURE_SNR | FEATURE_WIDTH | FEATURE_FREQUENCY
            | FEATURE_STABILITY
        )
        features.strength_scale_q16 = Q16_ONE
        features.snr_scale_q16 = Q16_ONE
        features.width_scale_q16 = Q16_ONE
        features.stability_scale_q16 = Q16_ONE

    profile.model_registry.struct_size = ctypes.sizeof(profile.model_registry)
    profile.model_registry.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
    profile.model_registry.capacity = abi12.TOF_RANGING_MAX_MODEL_PROFILES

    distance_payload = abi12.TofLegacyI2DistanceParams()
    distance_payload.struct_size = ctypes.sizeof(distance_payload)
    distance_payload.schema_version = abi12.TOF_LEGACY_I2_DISTANCE_PARAMS_SCHEMA_VERSION
    distance_payload.model_id = abi12.TOF_DISTANCE_MODEL_LEGACY_I2_BASE
    distance_payload.model_version = abi12.TOF_LEGACY_I2_DISTANCE_MODEL_VERSION
    distance_payload.slope_numerator = 2_143_447_740
    distance_payload.slope_denominator = 10_000_000
    distance_payload.rounding_bias = 5_000_000
    distance_payload.front_offset_mm[:] = (-1902, -2259, -6321)
    distance_payload.special_stage_min = 2
    distance_payload.special_peak_index_min = 300
    distance_payload.special_width_max_exclusive_x100 = 15
    distance_payload.special_distance_offset_mm = 3500
    distance_payload.model_min_mm = 0
    distance_payload.model_max_mm = 2_000_000
    distance_payload.output_min_mm = 200
    distance_payload.output_max_mm = 1_300_000

    for stage in range(3):
        model = profile.model_registry.items[stage]
        model.struct_size = ctypes.sizeof(model)
        model.schema_version = abi12.TOF_RANGING_MODEL_SCHEMA_VERSION
        model.model_key.struct_size = ctypes.sizeof(model.model_key)
        model.model_key.abi_version = abi12.TOF_RANGING_ABI_VERSION
        model.model_key.product_mode = profile.product_mode
        model.model_key.stage_id = stage
        model.model_key.signal_class = abi12.TOF_SIGNAL_CLASS_NORMAL
        model.model_key.feature_schema_version = abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION
        model.model_key.model_id = abi12.TOF_DISTANCE_MODEL_LEGACY_I2_BASE
        model.model_key.model_version = abi12.TOF_LEGACY_I2_DISTANCE_MODEL_VERSION
        model.required_input_mask = abi12.TOF_LEGACY_I2_DISTANCE_REQUIRED_INPUT_MASK
        model.parameters.struct_size = ctypes.sizeof(abi12.TofParameterBlock)
        model.parameters.schema_version = abi12.TOF_LEGACY_I2_DISTANCE_PARAMS_SCHEMA_VERSION
        model.parameters.section_id = abi12.TOF_PARAMETER_SECTION_LEGACY_I2_DISTANCE
        model.parameters.payload_size = ctypes.sizeof(distance_payload)
        model.parameters.payload_crc32 = _crc32(distance_payload)
        model.parameters.payload = ctypes.cast(
            ctypes.pointer(distance_payload), ctypes.c_void_p
        )
    profile.model_registry.count = 3

    gradient = profile.stage_feature_params[STAGE_ID]
    gradient.strength_scale_q16 = GRADIENT_STRENGTH_SCALE_Q16
    gradient.snr_scale_q16 = GRADIENT_SNR_SCALE_Q16
    gradient.width_scale_q16 = GRADIENT_WIDTH_SCALE_Q16
    gradient.stability_scale_q16 = GRADIENT_STABILITY_SCALE_Q16
    identity_material = (
        f"{TRAINING_ITEM_ID}|stage={STAGE_ID}|scales="
        f"{GRADIENT_STRENGTH_SCALE_Q16},{GRADIENT_SNR_SCALE_Q16},"
        f"{GRADIENT_WIDTH_SCALE_Q16},{GRADIENT_STABILITY_SCALE_Q16}"
    ).encode("ascii")
    profile.profile_hash[:] = hashlib.sha256(identity_material).digest()

    return _ProfileFixture(
        profile, wave_payload, signal_payload, tuple(policy_payloads), distance_payload
    )


def _build_wave_cases(profile_fixture: _ProfileFixture) -> tuple[_WaveCase, ...]:
    """只写底噪和峰形；任何策略特征都留给公共 C 计算。"""

    cases: list[_WaveCase] = []
    center = 50
    for name, offsets in _WAVE_SPECS:
        samples = (ctypes.c_uint16 * SAMPLE_COUNT)()
        for index in range(SAMPLE_COUNT):
            samples[index] = BASELINE_ADC
        for offset, delta_adc in offsets:
            samples[center + offset] = BASELINE_ADC + delta_adc

        frame = abi12.TofStageFrame()
        frame.struct_size = ctypes.sizeof(frame)
        frame.abi_version = abi12.TOF_RANGING_ABI_VERSION
        frame.stage_id = STAGE_ID
        frame.waveform_semantics = WAVEFORM_PER_SHOT_AVERAGE
        frame.metadata_layout = abi12.TOF_METADATA_NONE
        frame.frequency_valid = 1
        frame.frequency_control_code_valid = 1
        frame.sample_words = ctypes.cast(samples, ctypes.POINTER(ctypes.c_uint16))
        frame.sample_word_count = SAMPLE_COUNT
        frame.wave_sample_count = SAMPLE_COUNT
        frame.actual_accumulation = 1
        frame.actual_frequency_hz = FREQUENCY_MID_HZ
        frame.actual_frequency_control_code = FREQUENCY_CONTROL_CODE
        frame.ld_feedback_mv = 1000
        frame.apd_feedback_mv = 1000
        frame.temperature_mdeg_c = 25_000
        frame.sample_window_start_bins = 0
        frame.physical_bin_offset_q16 = 0
        frame.delay_q16_bins = 0
        frame.stage_config_hash[:] = (
            profile_fixture.profile.stage_configs[STAGE_ID].stage_config_hash
        )
        cases.append(_WaveCase(name, samples, frame))
    return tuple(cases)


def _load_runtime() -> tuple[abi12.Abi12Runtime, str, Path]:
    resolved = REAL_PUBLIC_DLL.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"ABI12 真实公共 DLL 不存在: {resolved}")
    digest = hashlib.sha256(resolved.read_bytes()).hexdigest().upper()
    # 本服务只运行不可发布的合成控制烟测，旧手工 ctypes Profile 被明确隔离在
    # 测试适配运行时；真实 T1/V1 回放必须使用标准 RuntimeProfileHandle。
    runtime = abi12.Abi12Runtime.load_for_testing(
        resolved, expected_sha256=digest
    )
    return runtime, digest, resolved


def _configure_terminal_accumulation(
    profile_fixture: _ProfileFixture,
) -> abi12.TofLegacyI2AccumParams:
    """让公共 C 对每个梯度点执行三帧累加并自行签发终帧。"""

    payload = abi12.TofLegacyI2AccumParams()
    payload.struct_size = ctypes.sizeof(payload)
    payload.schema_version = abi12.TOF_LEGACY_I2_ACCUM_PARAMS_SCHEMA_VERSION
    payload.algorithm_id = abi12.TOF_ACCUM_ALGORITHM_LEGACY_I2
    payload.algorithm_version = abi12.TOF_LEGACY_I2_ACCUM_ALGORITHM_VERSION
    payload.profile_id = abi12.TOF_LEGACY_I2_ACCUM_PROFILE_ID
    payload.max_candidates = abi12.TOF_LEGACY_I2_ACCUM_MAX_CANDIDATES
    payload.track_count = abi12.TOF_RANGING_ACCUM_TRACK_COUNT
    payload.source_bundle_sha256[:] = abi12.LEGACY_I2_ACCUM_SOURCE_SHA256
    payload.parameter_set_sha256[:] = abi12.LEGACY_I2_ACCUM_PARAMETER_SHA256

    params = profile_fixture.profile.accum_params[STAGE_ID]
    params.algorithm_id = abi12.TOF_ACCUM_ALGORITHM_LEGACY_I2
    params.algorithm_version = abi12.TOF_LEGACY_I2_ACCUM_ALGORITHM_VERSION
    params.max_steps = 3
    params.max_total_accumulation = 3
    params.parameters.struct_size = ctypes.sizeof(abi12.TofParameterBlock)
    params.parameters.schema_version = abi12.TOF_LEGACY_I2_ACCUM_PARAMS_SCHEMA_VERSION
    params.parameters.section_id = abi12.TOF_PARAMETER_SECTION_LEGACY_I2_ACCUM
    params.parameters.payload_size = ctypes.sizeof(payload)
    params.parameters.payload_crc32 = _crc32(payload)
    params.parameters.payload = ctypes.cast(ctypes.pointer(payload), ctypes.c_void_p)
    return payload


def _run_terminal_snapshots(
    runtime: abi12.Abi12Runtime,
    profile_fixture: _ProfileFixture,
    cases: tuple[_WaveCase, ...],
) -> tuple[Any, ...]:
    """逐点运行真实 Pipeline，拒绝 Python 伪造终帧或在线特征。"""

    terminal_snapshots: list[Any] = []
    for case in cases:
        context = runtime.reset_accumulator(profile_fixture.profile, STAGE_ID)
        terminal = None
        for actual_accumulation in (1, 2, 3):
            frame = abi12.TofStageFrame.from_buffer_copy(_structure_bytes(case.frame))
            frame.actual_accumulation = actual_accumulation
            terminal = runtime.analyze_stage(
                frame,
                profile_fixture.profile,
                context,
                execution_mode=FORCED_SHADOW_MODE,
                target_mode=abi12.TOF_TARGET_BEST,
                retry_count=0,
                environment_mask=None,
            )
            if terminal.status != 0:
                raise RuntimeError(
                    f"真实 DLL StagePipeline 失败: case={case.name}, "
                    f"status={terminal.status}, reason={terminal.reason}"
                )
            if terminal.accumulation_updated:
                if terminal.next_accum_context is None:
                    raise RuntimeError("公共 C 声明更新累加却未返回下一上下文")
                context = terminal.next_accum_context
            if int(terminal.raw_output.policy_input.accumulation_action) != 1:
                break

        if terminal is None:
            raise RuntimeError(f"{case.name} 未产生 Pipeline 输出")
        if int(terminal.raw_output.policy_input.accumulation_action) != 2:
            raise RuntimeError(f"{case.name} 未由公共 C 进入 ACCEPT 终帧")
        proof = terminal.native_pipeline_proof
        if proof is None or not proof.is_terminal_frame:
            raise RuntimeError(f"{case.name} 缺少真实 native 终帧 proof")
        terminal_snapshots.append(terminal)
    return tuple(terminal_snapshots)


def _build_observations(
    runtime: abi12.Abi12Runtime,
    profile_fixture: _ProfileFixture,
    cases: tuple[_WaveCase, ...],
    snapshots: tuple[Any, ...],
) -> tuple[training.NativePolicyObservation, ...]:
    recipe_sha256 = training.DEFAULT_STAGE_POLICY_COST_RECIPE.canonical_sha256
    observations: list[training.NativePolicyObservation] = []
    for case, snapshot in zip(cases, snapshots):
        proof = snapshot.native_pipeline_proof
        truth_group_id = _content_addressed_id(
            "TG", TRAINING_ITEM_ID, STAGE_ID, case.name
        )
        capture_id = _content_addressed_id(
            "CAP", truth_group_id, proof.canonical_frame_sha256,
            proof.sample_words_sha256, proof.proof_sha256,
        )
        observations.append(
            training.NativePolicyObservation.from_pipeline_snapshot(
                case.name,
                runtime,
                profile_fixture,
                snapshot,
                training_item_id=TRAINING_ITEM_ID,
                recipe_sha256=recipe_sha256,
                truth_group_id=truth_group_id,
                capture_id=capture_id,
            )
        )
    return tuple(observations)


def _build_labels(
    observations: tuple[training.NativePolicyObservation, ...],
) -> tuple[training.ExplicitStagePolicyLabel, ...]:
    observation_by_id = {item.sample_id: item for item in observations}
    labels: list[training.ExplicitStagePolicyLabel] = []
    for sample_id, action in EXPECTED_ACTIONS.items():
        observation = observation_by_id[sample_id]
        spec = _FACT_SPECS[sample_id]
        facts = training.ControlledPolicyFacts(
            near_guard_pass=spec.near_guard_pass,
            signal_valid=spec.signal_valid,
            target_identity_correct=spec.target_identity_correct,
            model_covered=spec.model_covered,
            distance_quality_pass=spec.distance_quality_pass,
            repeat_stable=spec.repeat_stable,
            stage_cost=spec.stage_cost,
        )
        labels.append(
            training.ExplicitStagePolicyLabel(
                sample_id=sample_id,
                training_item_id=observation.training_item_id,
                recipe_sha256=observation.recipe_sha256,
                truth_group_id=observation.truth_group_id,
                capture_id=observation.capture_id,
                stage_id=observation.stage_id,
                stage_config_hash=observation.stage_config_hash,
                observation_sha256=observation.observation_sha256,
                native_pipeline_proof_sha256=(
                    observation.native_pipeline_proof_sha256
                ),
                facts=facts,
                expected_action=training.StagePolicyAction(action),
                known_target=True,
                must_pass=True,
            )
        )
    return tuple(labels)


def _build_request(
    profile_fixture: _ProfileFixture,
    observations: tuple[training.NativePolicyObservation, ...],
    labels: tuple[training.ExplicitStagePolicyLabel, ...],
) -> training.StagePolicyTrainingRequest:
    max_retries = int(profile_fixture.profile.stage_policies[STAGE_ID].max_retries)
    candidates = tuple(
        training.StagePolicyLinearV1Candidate(
            **spec._asdict(), max_retries=max_retries
        )
        for spec in _CANDIDATE_SPECS
    )
    search_space = training.DeterministicStagePolicySearchSpace(
        search_id=SEARCH_ID, candidates=candidates
    )
    return training.StagePolicyTrainingRequest(
        training_item_id=TRAINING_ITEM_ID,
        stage_id=STAGE_ID,
        observations=observations,
        labels=labels,
        search_space=search_space,
    )


def _make_fixture(runtime: abi12.Abi12Runtime) -> _SyntheticRunFixture:
    profile_fixture = _build_profile_fixture()
    cases = _build_wave_cases(profile_fixture)
    accumulation_payload = _configure_terminal_accumulation(profile_fixture)
    snapshots = _run_terminal_snapshots(runtime, profile_fixture, cases)
    observations = _build_observations(runtime, profile_fixture, cases, snapshots)
    labels = _build_labels(observations)
    request = _build_request(profile_fixture, observations, labels)
    return _SyntheticRunFixture(
        profile_fixture, cases, accumulation_payload, snapshots,
        observations, labels, request,
    )


def _action_summary(action: int) -> dict[str, Any]:
    code = int(action)
    return {
        "code": code,
        "name": "NONE" if code == 0 else ACTION_LABELS.get(code, "ERROR"),
    }


def _wave_crc32_u16be(samples: tuple[int, ...]) -> int:
    """按采集契约的 U16 大端字节序计算波形 CRC，不解释波形内容。"""

    raw = b"".join(int(value).to_bytes(2, "big") for value in samples)
    return zlib.crc32(raw) & 0xFFFFFFFF


def _recursive_stage_config(
    profile_fixture: _ProfileFixture, stage: int
) -> StageConfigRecord:
    """逐字段复制公共 Profile 的物理采集配置，禁止生成另一套隐式配置。"""

    source = profile_fixture.profile.stage_configs[stage]
    tuning_mode = {1: "FREQUENCY", 2: "VOLTAGE"}.get(
        int(source.tuning_mode)
    )
    if tuning_mode is None:
        raise RuntimeError(f"S{stage} 合成递归回放不支持 tuning_mode={source.tuning_mode}")
    frequency_valid = bool(source.frequency_valid)
    control_valid = bool(source.frequency_control_code_valid)
    return StageConfigRecord(
        stage_id=StageId(stage),
        stage_config_hash=bytes(source.stage_config_hash).hex().upper(),
        profile_version=int(source.profile_version),
        tuning_mode=tuning_mode,
        frequency_low_hz=(int(source.frequency_low_hz) if frequency_valid else None),
        frequency_high_hz=(int(source.frequency_high_hz) if frequency_valid else None),
        frequency_set_hz=(int(source.frequency_set_hz) if frequency_valid else None),
        frequency_set_control_code=(
            int(source.frequency_set_control_code) if control_valid else None
        ),
        ld_setpoint_mv=int(source.ld_setpoint_mv),
        apd_setpoint_mv=int(source.apd_setpoint_mv),
        tx_pulse_width_code=int(source.tx_pulse_width_code),
        accumulation_budget=int(source.accumulation_budget),
        wave_sample_count=int(source.wave_sample_count),
        sample_window_start_bins=int(source.sample_window_start_bins),
        physical_bin_offset_q16=int(source.physical_bin_offset_q16),
        delay_q16_bins=int(source.delay_q16_bins),
        sample_period_ps=int(source.sample_period_ps),
        frequency_low_control_code=int(source.frequency_low_control_code),
        frequency_high_control_code=int(source.frequency_high_control_code),
        accumulation_lower=int(source.accumulation_lower),
        threshold_judge_count=int(source.threshold_judge_count),
        pre_threshold_code=int(source.pre_threshold_code),
        stream_segment_accumulation=int(source.stream_segment_accumulation),
        stream_segment_count=int(source.stream_segment_count),
        ld_applied_code=int(source.ld_applied_code),
        apd_applied_code=int(source.apd_applied_code),
    )


def _recursive_raw_sum_wave(stage: int, accumulation: int) -> tuple[int, ...]:
    """构造版本化合成 RAW_SUM；判真、算距和跳段仍全部交给公共 DLL。"""

    if accumulation not in (1, 2, 3):
        raise RuntimeError("合成递归回放只允许冻结的 1/2/3 累加快照")
    spec_by_name = {name: offsets for name, offsets in _WAVE_SPECS}
    wave_name = RECURSIVE_STAGE_WAVE_NAMES[stage]
    samples = [BASELINE_ADC * accumulation] * SAMPLE_COUNT
    center = (50, 70, 90)[stage]
    for offset, delta_adc in spec_by_name[wave_name]:
        samples[center + offset] = (BASELINE_ADC + delta_adc) * accumulation
    return tuple(samples)


def _build_recursive_bundles(
    profile_fixture: _ProfileFixture,
) -> tuple[FrameBundleRecord, ...]:
    """建立三份 committed 三段事务；每个阶段均有独立且不可复用的采集身份。"""

    profile = profile_fixture.profile
    profile_hash = bytes(profile.profile_hash).hex().upper()
    hardware_hash = hashlib.sha256(
        b"UNIFIED_TOF_SYNTHETIC_RECURSIVE_HARDWARE_V1"
    ).hexdigest().upper()
    build_hash = hashlib.sha256(
        b"UNIFIED_TOF_SYNTHETIC_RECURSIVE_BUILD_V1"
    ).hexdigest().upper()
    version = VersionChain(
        device_model="SYNTHETIC-ABI12",
        mcu_uid="SYNTHETIC-MCU",
        hardware_version="SYNTHETIC-HW-V1",
        mcu_firmware_version="SYNTHETIC-MCU-V1",
        fpga_version="SYNTHETIC-FPGA-V1",
        protocol_version="12",
        host_version="UNIFIED-TOF-PLATFORM-V1",
        public_c_version="ABI12",
        build_hash=build_hash,
    )
    bundles: list[FrameBundleRecord] = []
    for snapshot_index, accumulation in enumerate(RECURSIVE_ACCUMULATIONS):
        slots: list[StageSlot] = []
        for stage in range(3):
            config = _recursive_stage_config(profile_fixture, stage)
            wave = _recursive_raw_sum_wave(stage, accumulation)
            sequence = snapshot_index * 3 + stage + 1
            frame = FrameEnvelopeRecord(
                schema_version=FRAME_SCHEMA_VERSION,
                experiment_id="SYNTHETIC-RECURSIVE-ABI12-V1",
                recipe_id="SYNTHETIC-THREE-STAGE-RAW-SUM-V1",
                truth_group_id="SYNTHETIC-RECURSIVE-GROUP-V1",
                capture_id=f"SYNTHETIC-RECURSIVE-CAPTURE-{sequence:02d}",
                capture_sequence=sequence,
                repeat_id="SYNTHETIC-RECURSIVE-REPEAT-V1",
                dataset_role=DatasetRole.SYNTHETIC,
                source_kind=SourceKind.SYNTHETIC,
                hardware_param_set_id=hardware_hash,
                profile_hash=profile_hash,
                version=version,
                stage_config=config,
                forced_stage=True,
                range_mode="AUTOMATIC",
                target_mode="BEST",
                environment_mode="NONE",
                waveform_semantics=WaveformSemantics.RAW_SUM,
                metadata_prefix_layout=MetadataPrefixLayout.NONE,
                actual_accumulation=accumulation,
                actual_frequency_hz=(
                    int(profile.stage_configs[stage].frequency_set_hz)
                    if profile.stage_configs[stage].frequency_valid
                    else None
                ),
                actual_frequency_control_code=(
                    int(profile.stage_configs[stage].frequency_set_control_code)
                    if profile.stage_configs[stage].frequency_control_code_valid
                    else None
                ),
                wave_u16=wave,
                wave_crc32=_wave_crc32_u16be(wave),
                acquisition_complete=True,
                truth_mm=None,
                reflectance_percent=None,
                temperature_millic=25_000,
                labels={
                    "scope": "CONTROL_AND_INTERFACE_ONLY",
                    "wave_case": RECURSIVE_STAGE_WAVE_NAMES[stage],
                },
            )
            slots.append(StageSlot(StageId(stage), SlotStatus.CAPTURED, frame))
        bundles.append(
            FrameBundleRecord(
                schema_version=FRAME_SCHEMA_VERSION,
                experiment_id="SYNTHETIC-RECURSIVE-ABI12-V1",
                truth_group_id="SYNTHETIC-RECURSIVE-GROUP-V1",
                repeat_id="SYNTHETIC-RECURSIVE-REPEAT-V1",
                dataset_role=DatasetRole.SYNTHETIC,
                hardware_param_set_id=hardware_hash,
                profile_hash=profile_hash,
                bundle_status=BundleStatus.COMMITTED,
                slots=tuple(slots),
            )
        )
    return tuple(bundles)


def _plain_value(value: Any) -> Any:
    """只把结构化 Trace 复制成 JSON 标量，不读取或重算任何算法。"""

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): _plain_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain_value(item) for item in value]
    if is_dataclass(value):
        return {item.name: _plain_value(getattr(value, item.name)) for item in fields(value)}
    return str(value)


def _controller_trace_payload(trace: Any) -> list[dict[str, Any]]:
    """复制公共 Controller 的决策 Trace；不在宿主侧推导动作。"""

    result: list[dict[str, Any]] = []
    for index in range(int(trace.step_count)):
        step = trace.steps[index]
        result.append(
            {
                "sequence": int(step.sequence),
                "stage_id": int(step.stage_id),
                "action": _action_summary(int(step.action)),
                "would_action": _action_summary(int(step.would_action)),
                "reason": int(step.reason),
                "policy_reason": int(step.policy_reason),
                "retry_count": int(step.retry_count),
                "signal_state": int(step.signal_state),
                "model_coverage": int(step.model_coverage),
                "distance_valid": bool(step.distance_valid),
                "online_usable": bool(step.online_usable),
                "distance_mm": int(step.distance_mm),
                "accumulation_step_index": int(step.accumulation_step_index),
                "accumulation_total": int(step.accumulation_total),
                "accumulation_action": int(step.accumulation_action),
                "accumulation_reason": int(step.accumulation_reason),
                "controller_state_before": int(step.controller_state_before),
                "controller_state_after": int(step.controller_state_after),
                "actual_next_stage": int(step.actual_next_stage),
                "status": int(step.status),
            }
        )
    return result


def _recursive_result_payload(result: Any, bundle_count: int) -> dict[str, Any]:
    """将一次完整公共状态机回放压缩为工作台可见事实。"""

    final = result.final_controller.result
    final_model = getattr(final, "model_key", None)
    frame_traces = tuple(getattr(result, "frame_traces", ()))
    return {
        "status": "DONE" if result.final_controller.state is ControllerState.DONE else "FAILED",
        "evidence_scope": result.evidence_scope,
        "release_eligible": False,
        "input": {
            "contract": "FrameBundleRecord-v2 / COMMITTED / S0S1S2",
            "bundle_count": bundle_count,
            "frames_per_stage": len(RECURSIVE_ACCUMULATIONS),
            "actual_accumulation_pattern": list(RECURSIVE_ACCUMULATIONS),
        },
        "profile_binding": _plain_value(result.profile_binding_identity),
        "final_result": {
            "target_valid": bool(getattr(final, "target_valid", False)),
            "final_stage": int(getattr(final, "final_stage", 255)),
            "raw_distance_mm": int(getattr(final, "raw_distance_mm", 0)),
            "distance_mm": int(getattr(final, "distance_mm", 0)),
            "signal_state": int(getattr(final, "signal_state", 0)),
            "model_coverage": int(getattr(final, "model_coverage", 0)),
            "reason": int(getattr(final, "reason", 0)),
            "status": int(getattr(final, "status", result.final_controller.status)),
            "model_id": int(getattr(final_model, "model_id", 0)),
            "model_version": int(getattr(final_model, "model_version", 0)),
        },
        "consumed_frames": {
            f"S{int(stage)}": int(count)
            for stage, count in result.consumed_frames.items()
        },
        "pipeline_steps": int(result.pipeline_steps),
        "frame_traces": [_plain_value(item) for item in frame_traces],
        "controller_trace": _controller_trace_payload(result.trace),
    }


def _run_recursive_replay(
    runtime: abi12.Abi12Runtime,
    fixture: _SyntheticRunFixture,
    training_result: training.StagePolicyTrainingResult,
) -> dict[str, Any]:
    """把候选 Delta、完整三段事务和公共 DLL Controller 串成一次真实回放。"""

    delta = training_result.delta_package
    if delta is None:
        raise RuntimeError("完整状态机回放缺少训练候选 Delta")
    # 递归烟测基线与训练采集基线物理配置一致，但显式把每段累加与重试
    # 预算固定为一次。重新签发 baseline preimage，禁止把旧 delta 偷借给
    # 另一运行图；候选 STP1 内容仍逐字节来自本轮训练 winner。
    replay_profile = _build_profile_fixture()
    for stage in range(3):
        replay_profile.profile.stage_policies[stage].max_retries = 0
        replay_profile.profile.accum_params[stage].max_steps = 1
        replay_profile.profile.accum_params[stage].max_total_accumulation = 1
    baseline_graph = runtime_profile_graph_sha256(replay_profile.profile)
    replay_profile.profile.profile_hash[:] = bytes.fromhex(baseline_graph)
    replay_delta = StagePolicyStp1DeltaPackage(
        versions=delta.versions,
        baseline=Abi12BaselineIdentity(
            profile_hash=baseline_graph,
            profile_version=int(replay_profile.profile.profile_version),
            runtime_graph_sha256=baseline_graph,
            target_policy_sha256=stage_policy_runtime_sha256(
                replay_profile.profile, int(delta.target_stage)
            ),
        ),
        target_stage=delta.target_stage,
        applied_profile_version=int(replay_profile.profile.profile_version) + 1,
        replacement_stp1=delta.replacement_stp1,
        public_c_sha256=delta.public_c_sha256,
    )
    binding = bind_stage_policy_delta(runtime, replay_delta, replay_profile)
    bundles = _build_recursive_bundles(replay_profile)
    records = {
        stage: tuple(
            marshal_database_frame_bundle(
                bundle, StageId(stage), profile=replay_profile, runtime=runtime
            )
            for bundle in bundles
        )
        for stage in range(3)
    }
    first = records[0][0]
    admission = ReplayAdmission._from_verified_report(
        accepted=True,
        level="SYNTHETIC",
        identity={
            "truth_group_id": first.truth_group_id,
            "repeat_id": first.repeat_id,
            "profile_hash": first.profile_hash,
            "profile_version": first.profile_version,
            "hardware_param_set_id": first.hardware_param_set_id,
            "version": first.version,
            "capture_id_by_stage": {
                stage: tuple(item.capture_id for item in stage_records)
                for stage, stage_records in records.items()
            },
            "capture_sequence": {
                stage: tuple(item.capture_sequence for item in stage_records)
                for stage, stage_records in records.items()
            },
        },
    )
    replay = TofReplayService(runtime).run(
        admission=admission,
        frame_source=StageFrameSource(first.truth_group_id, records),
        profile_binding=binding,
        options=ReplayOptions(host_step_limit=256),
    )
    payload = _recursive_result_payload(replay, len(bundles))
    payload["profile_binding"]["training_delta_sha256"] = delta.canonical_sha256
    payload["profile_binding"]["replay_delta_sha256"] = replay_delta.canonical_sha256
    payload["profile_binding"]["replay_baseline_kind"] = (
        "SYNTHETIC_SINGLE_FRAME_CONTROLLER_SMOKE"
    )
    return payload


def _workflow_steps() -> list[dict[str, str]]:
    return [
        {"id": "sync_profile", "name": "同步配置", "status": "DONE",
         "detail": "加载版本化合成 Profile，不连接设备"},
        {"id": "capture_import", "name": "采集/导入", "status": "DONE",
         "detail": "构造 weak/medium/strong 三条合成接收波形"},
        {"id": "admission", "name": "数据准入", "status": "SYNTHETIC_ONLY",
         "detail": "只准入合成烟测，不能获得 T1 资格"},
        {"id": "native_features", "name": "公共C特征", "status": "DONE",
         "detail": "真实 tof_analyze_stage_frame 产生终帧 policy_input"},
        {"id": "parameter_search", "name": "参数优化", "status": "DONE",
         "detail": "枚举有限整数 Q16 候选"},
        {"id": "delta", "name": "候选Delta", "status": "DONE",
         "detail": "只生成 S0 STP1 Delta"},
        {"id": "native_replay", "name": "DLL动作回放", "status": "DONE",
         "detail": "真实 tof_decide_stage 输出三个动作"},
        {"id": "qualification", "name": "T1/V1/F1", "status": "NOT_RUN",
         "detail": "真实训练、独立验证和整机验收均未执行"},
    ]


def _result_payload(
    runtime: abi12.Abi12Runtime,
    dll_path: Path,
    fixture: _SyntheticRunFixture,
    result: training.StagePolicyTrainingResult,
    recursive_replay: Mapping[str, Any],
) -> dict[str, Any]:
    if result.winner is None or result.delta_package is None:
        raise RuntimeError(f"合成 STP1 未找到可行候选: {result.status.value}")

    decision_by_sample = {item.sample_id: item for item in result.winner.decisions}
    samples: list[dict[str, Any]] = []
    for observation in fixture.observations:
        policy_input = observation.to_ctypes()
        decision = decision_by_sample[observation.sample_id]
        samples.append(
            {
                "sample_id": observation.sample_id,
                "feature_valid_mask": int(policy_input.feature_valid_mask),
                "strength_norm_q16": int(policy_input.strength_norm_q16),
                "snr_norm_q16": int(policy_input.snr_norm_q16),
                "width_energy_norm_q16": int(policy_input.width_energy_norm_q16),
                "frequency_position_norm_q16": int(
                    policy_input.frequency_position_norm_q16
                ),
                "stability_norm_q16": int(policy_input.stability_norm_q16),
                "expected_action": _action_summary(int(decision.expected_action)),
                "actual_action": _action_summary(int(decision.actual_action)),
                "label_match": bool(decision.label_match),
                "score_q16": int(decision.score_q16),
                "boundary_q16": int(decision.boundary_q16),
                "policy_input_sha256": observation.policy_input_sha256,
                "native_pipeline_proof_sha256": (
                    observation.native_pipeline_proof_sha256
                ),
            }
        )

    delta = result.delta_package
    return {
        "success": True,
        "mode": "SYNTHETIC",
        "release_policy": "NEVER",
        "release_eligible": False,
        "device_connected": False,
        "database_written": False,
        "truthfulness": {
            "banner": "SYNTHETIC / NEVER / 不可发布",
            "claim": "仅证明控制、接口、确定性训练和发布阻断",
            "not_proven": [
                "物理覆盖率", "测距精度", "J58调压性能",
                "饱和拟合", "B/L", "雨雾", "整机性能",
            ],
        },
        "qualification": {"T1": "NOT_RUN", "V1": "NOT_RUN", "F1": "NOT_RUN"},
        "workflow": _workflow_steps(),
        "runtime": {
            "dll_path": str(dll_path),
            "dll_sha256": str(runtime.identity["dll_sha256"]).upper(),
            "abi_version": abi12.TOF_RANGING_ABI_VERSION,
        },
        "training": {
            "status": result.status.value,
            "reason_code": result.reason_code.value,
            "training_item_id": result.training_item_id,
            "stage_id": int(result.stage_id),
            "input_sha256": result.input_sha256,
            "search_space_sha256": result.search_space_sha256,
            "result_sha256": result.result_sha256,
            "candidate_count": len(result.ranked_candidates),
        },
        "samples": samples,
        "winner": {
            "parameter_tuple": list(result.winner.candidate.parameter_tuple()),
            "parameters": {
                name: value
                for name, value in zip(
                    result.winner.candidate.__dataclass_fields__,
                    result.winner.candidate.parameter_tuple(),
                )
            },
            "hard_failure_count": result.winner.hard_failure_count,
            "must_pass_error_count": result.winner.must_pass_error_count,
            "label_error_count": result.winner.label_error_count,
            "stage_cost": result.winner.stage_cost,
        },
        "delta": {
            "target_stage": int(delta.target_stage),
            "sha256": delta.canonical_sha256,
            "crc32": delta.canonical_crc32,
            "size_bytes": delta.canonical_size_bytes,
            "provenance_scope": delta.provenance_scope.value,
            "release_policy": delta.release_policy.value,
            "release_eligible": delta.release_eligible,
        },
        "recursive_replay": _plain_value(recursive_replay),
    }


def tof_platform_status() -> dict[str, Any]:
    """返回页面首屏状态，不加载 DLL、不执行训练。"""

    resolved = REAL_PUBLIC_DLL.resolve()
    available = resolved.is_file()
    digest = (
        hashlib.sha256(resolved.read_bytes()).hexdigest().upper()
        if available
        else None
    )
    return {
        "success": True,
        "service": "UNIFIED_TOF_TRAINING_PLATFORM_V1",
        "runtime_available": available,
        "dll_path": str(resolved),
        "dll_sha256": digest,
        "mode": "SYNTHETIC",
        "release_policy": "NEVER",
        "release_eligible": False,
        "qualification": {"T1": "NOT_RUN", "V1": "NOT_RUN", "F1": "NOT_RUN"},
        "workflow": _workflow_steps(),
        "last_run": None if _last_result is None else {
            "training": copy.deepcopy(_last_result["training"]),
            "delta": copy.deepcopy(_last_result["delta"]),
        },
    }


def run_synthetic_stp1() -> dict[str, Any]:
    """执行一次真实公共 DLL 合成训练，不触碰任何真实设备或数据库。"""

    global _last_result
    if not _run_lock.acquire(blocking=False):
        raise RuntimeError("统一 ToF 合成训练正在运行，请等待当前调用完成")
    try:
        runtime, _dll_sha256, dll_path = _load_runtime()
        fixture = _make_fixture(runtime)
        result = training.search_stage_policy(
            runtime, fixture.profile_fixture, fixture.request
        )
        recursive_replay = _run_recursive_replay(runtime, fixture, result)
        payload = _result_payload(
            runtime, dll_path, fixture, result, recursive_replay
        )
        _last_result = copy.deepcopy(payload)
        return payload
    finally:
        _run_lock.release()


__all__ = [
    "REAL_PUBLIC_DLL",
    "TRAINING_ITEM_ID",
    "run_synthetic_stp1",
    "tof_platform_status",
]
