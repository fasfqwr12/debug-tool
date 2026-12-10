"""ABI 12 公共 ToF 合约的 ctypes 测试夹具。

夹具只服务接口、内存生命周期和显式状态机测试。合成波形不表达测距精度、
覆盖范围、T1/V1/F1 资格，也不包含距离真值、滑台位置或反射率标签。
"""

from __future__ import annotations

import ctypes
import zlib
from dataclasses import dataclass
from typing import Iterable

from core.tof_platform import abi12


SAMPLE_COUNT = 128
ACCUMULATION_BUDGET = 3
PROFILE_VERSION = 17
FREQUENCY_LOW_HZ = 60_000_000
FREQUENCY_MID_HZ = 70_000_000
FREQUENCY_HIGH_HZ = 80_000_000
FREQUENCY_CONTROL_CODE = 12_000

TOF_STAGE_S0 = 0
TOF_STAGE_S1 = 1
TOF_STAGE_S2 = 2
TOF_STAGE_INVALID = 255
TOF_TUNING_FREQUENCY = 1
TOF_WAVEFORM_PER_SHOT_AVERAGE = 2
TOF_STAGE_POLICY_MODE_AUTOMATIC = 0
TOF_TARGET_BEST = 0
TOF_TARGET_SCOPE_STAGE_LOCAL = 0

TOF_STAGE_POLICY_FEATURE_STRENGTH = 1 << 0
TOF_STAGE_POLICY_FEATURE_SNR = 1 << 1
TOF_STAGE_POLICY_FEATURE_WIDTH_ENERGY = 1 << 2
TOF_STAGE_POLICY_FEATURE_FREQUENCY_POSITION = 1 << 3
TOF_STAGE_POLICY_FEATURE_STABILITY = 1 << 4
TOF_STAGE_POLICY_Q16_ONE = 65_536

TOF_STAGE_ACTION_ACCEPT = 1
TOF_STAGE_ACTION_RETRY_S0 = 2
TOF_STAGE_ACTION_RETRY_S1 = 3
TOF_STAGE_ACTION_RETRY_S2 = 4
TOF_STAGE_ACTION_GOTO_S1 = 5
TOF_STAGE_ACTION_GOTO_S2 = 6
TOF_STAGE_ACTION_NO_TARGET = 7

TOF_PARAMETER_SECTION_STAGE_POLICY_LINEAR_V1 = 0x53545031
TOF_STAGE_POLICY_UNIFIED_LINEAR_V1 = 1
TOF_STAGE_POLICY_UNIFIED_LINEAR_V1_VERSION = 1
TOF_STAGE_POLICY_LINEAR_V1_PARAMS_SCHEMA_VERSION = 1
TOF_STAGE_FEATURE_NORMALIZATION_LINEAR_V1 = 1
TOF_STAGE_FEATURE_NORMALIZATION_LINEAR_V1_VERSION = 1

TOF_PROVENANCE_DATABASE_REQUIRED = 0x00000FFF
TOF_DB_ALL_STAGES_PRESENT = 0x07


def _crc32(value: ctypes.Structure) -> int:
    """按公共 C 使用的 IEEE CRC32 计算无指针参数载荷摘要。"""

    raw = ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))
    return zlib.crc32(raw) & 0xFFFFFFFF


def _fill_hash(target: ctypes.Array, seed: int) -> None:
    """写入非零、可区分的二进制身份；不把身份当作文本。"""

    for index in range(len(target)):
        target[index] = (seed + index) & 0xFF


def _action_mask(stage: int) -> int:
    """复现冻结状态图的允许动作集合，不在 Python 推导决策结论。"""

    if stage == TOF_STAGE_S0:
        actions = (TOF_STAGE_ACTION_ACCEPT, TOF_STAGE_ACTION_RETRY_S0,
                   TOF_STAGE_ACTION_GOTO_S1, TOF_STAGE_ACTION_GOTO_S2)
    elif stage == TOF_STAGE_S1:
        actions = (TOF_STAGE_ACTION_ACCEPT, TOF_STAGE_ACTION_RETRY_S1,
                   TOF_STAGE_ACTION_GOTO_S2)
    else:
        actions = (TOF_STAGE_ACTION_ACCEPT, TOF_STAGE_ACTION_RETRY_S2,
                   TOF_STAGE_ACTION_NO_TARGET)
    return sum(1 << action for action in actions)


def _policy(
    stage: int,
    payload: abi12.TofStagePolicyLinearV1Params,
) -> abi12.TofStagePolicy:
    """建立与 C 合约相同的 STP1 外层头和借用载荷指针。"""

    payload.struct_size = ctypes.sizeof(payload)
    payload.schema_version = TOF_STAGE_POLICY_LINEAR_V1_PARAMS_SCHEMA_VERSION
    payload.policy_id = TOF_STAGE_POLICY_UNIFIED_LINEAR_V1
    payload.policy_version = TOF_STAGE_POLICY_UNIFIED_LINEAR_V1_VERSION
    payload.feature_schema_version = abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION
    payload.stage_id = stage
    payload.required_feature_mask = (
        TOF_STAGE_POLICY_FEATURE_STRENGTH | TOF_STAGE_POLICY_FEATURE_SNR
    )
    payload.optional_feature_mask = (
        TOF_STAGE_POLICY_FEATURE_WIDTH_ENERGY
        | TOF_STAGE_POLICY_FEATURE_FREQUENCY_POSITION
        | TOF_STAGE_POLICY_FEATURE_STABILITY
    )
    payload.strength_weight_q16 = TOF_STAGE_POLICY_Q16_ONE
    payload.snr_weight_q16 = TOF_STAGE_POLICY_Q16_ONE
    payload.width_weight_q16 = 32_768
    payload.frequency_weight_q16 = 16_384
    payload.stability_weight_q16 = 16_384
    payload.accept_threshold_q16 = 60_000
    payload.s0_goto_s1_threshold_q16 = 30_000 if stage == TOF_STAGE_S0 else 0
    payload.ambiguity_margin_q16 = 500

    policy = abi12.TofStagePolicy()
    policy.struct_size = ctypes.sizeof(policy)
    policy.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
    policy.stage_id = stage
    policy.max_retries = 2
    policy.allowed_actions_mask = _action_mask(stage)
    policy.policy_id = TOF_STAGE_POLICY_UNIFIED_LINEAR_V1
    policy.policy_version = TOF_STAGE_POLICY_UNIFIED_LINEAR_V1_VERSION
    policy.parameters.struct_size = ctypes.sizeof(abi12.TofParameterBlock)
    policy.parameters.schema_version = TOF_STAGE_POLICY_LINEAR_V1_PARAMS_SCHEMA_VERSION
    policy.parameters.section_id = TOF_PARAMETER_SECTION_STAGE_POLICY_LINEAR_V1
    policy.parameters.payload_size = ctypes.sizeof(payload)
    policy.parameters.payload_crc32 = _crc32(payload)
    policy.parameters.payload = ctypes.cast(ctypes.pointer(payload), ctypes.c_void_p)
    return policy


@dataclass
class Abi12ProfileFixture:
    """Profile 及其所有被 Profile 借用的参数载荷。"""

    profile: abi12.TofRangingProfile
    wave_payload: abi12.TofLegacyI2WaveParams
    signal_payload: abi12.TofLegacyI2SignalParams
    policy_payloads: tuple[abi12.TofStagePolicyLinearV1Params, ...]
    distance_payload: abi12.TofLegacyI2DistanceParams

    @property
    def ctypes_profile(self) -> abi12.TofRangingProfile:
        """供 ABI12 运行时识别显式 ctypes Profile。"""

        return self.profile

    @property
    def keepalive(self) -> tuple[object, ...]:
        """固定所有 payload 对象，避免 ctypes 指针悬空。"""

        return (
            self.wave_payload,
            self.signal_payload,
            *self.policy_payloads,
            self.distance_payload,
        )


def build_profile_fixture() -> Abi12ProfileFixture:
    """构造 C 合约要求的完整三段调频 Profile。"""

    profile = abi12.TofRangingProfile()
    profile.struct_size = ctypes.sizeof(profile)
    profile.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
    profile.profile_version = PROFILE_VERSION
    profile.product_mode = abi12.TOF_PRODUCT_MODE_FREQUENCY_TUNED
    _fill_hash(profile.profile_hash, 0x80)

    # 现行 Profile 契约要求即使未发布补偿，也必须提供完整 NONE 外壳；
    # 参数块本身保持全零，明确表示没有隐藏 I2CP 载荷。
    compensation = profile.compensation_params
    compensation.struct_size = ctypes.sizeof(compensation)
    compensation.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
    compensation.product_mode = abi12.TOF_PRODUCT_MODE_FREQUENCY_TUNED
    compensation.algorithm_id = abi12.TOF_COMPENSATION_ALGORITHM_NONE
    compensation.algorithm_version = 0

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
    profile.wave_params.parameters.payload = ctypes.cast(ctypes.pointer(wave_payload), ctypes.c_void_p)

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
        config.tuning_mode = TOF_TUNING_FREQUENCY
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

        near = profile.near_field_params[stage]
        near.struct_size = ctypes.sizeof(near)
        near.schema_version = abi12.TOF_RANGING_NEAR_FIELD_SCHEMA_VERSION
        near.stage_id = stage
        near.dynamic_front_enabled = 0

        policy_payload = abi12.TofStagePolicyLinearV1Params()
        profile.stage_policies[stage] = _policy(stage, policy_payload)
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
        signal.parameters.payload = ctypes.cast(ctypes.pointer(signal_payload), ctypes.c_void_p)

        accum = profile.accum_params[stage]
        accum.struct_size = ctypes.sizeof(accum)
        accum.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
        accum.stage_id = stage
        accum.track_capacity = abi12.TOF_RANGING_ACCUM_TRACK_COUNT
        accum.algorithm_id = 1
        accum.algorithm_version = 1
        accum.max_steps = ACCUMULATION_BUDGET
        accum.max_total_accumulation = ACCUMULATION_BUDGET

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
        features.algorithm_id = TOF_STAGE_FEATURE_NORMALIZATION_LINEAR_V1
        features.algorithm_version = TOF_STAGE_FEATURE_NORMALIZATION_LINEAR_V1_VERSION
        features.stage_id = stage
        features.enabled_feature_mask = (
            TOF_STAGE_POLICY_FEATURE_STRENGTH
            | TOF_STAGE_POLICY_FEATURE_SNR
            | TOF_STAGE_POLICY_FEATURE_WIDTH_ENERGY
            | TOF_STAGE_POLICY_FEATURE_FREQUENCY_POSITION
            | TOF_STAGE_POLICY_FEATURE_STABILITY
        )
        features.strength_scale_q16 = TOF_STAGE_POLICY_Q16_ONE
        features.snr_scale_q16 = TOF_STAGE_POLICY_Q16_ONE
        features.width_scale_q16 = TOF_STAGE_POLICY_Q16_ONE
        features.stability_scale_q16 = TOF_STAGE_POLICY_Q16_ONE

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
    distance_payload.special_stage_min = TOF_STAGE_S2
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
        model.parameters.payload = ctypes.cast(ctypes.pointer(distance_payload), ctypes.c_void_p)
    profile.model_registry.count = 3

    return Abi12ProfileFixture(
        profile=profile,
        wave_payload=wave_payload,
        signal_payload=signal_payload,
        policy_payloads=tuple(policy_payloads),
        distance_payload=distance_payload,
    )


def make_profile_fixture() -> Abi12ProfileFixture:
    """兼容测试命名的 Profile 工厂。"""

    return build_profile_fixture()


def make_profile() -> abi12.TofRangingProfile:
    """返回直接可传给底层 ctypes 入口的 Profile，并保留 payload 引用。"""

    fixture = build_profile_fixture()
    profile = fixture.profile
    profile._tof_fixture_keepalive = fixture  # type: ignore[attr-defined]
    return profile


def make_controller_config() -> abi12.TofRangeControllerConfig:
    """构造 C 合约中的自动 BEST、段内作用域 Controller 配置。"""

    config = abi12.TofRangeControllerConfig()
    config.struct_size = ctypes.sizeof(config)
    config.abi_version = abi12.TOF_RANGING_ABI_VERSION
    config.execution_mode = TOF_STAGE_POLICY_MODE_AUTOMATIC
    config.forced_stage = TOF_STAGE_INVALID
    config.target_mode = TOF_TARGET_BEST
    config.target_scope = TOF_TARGET_SCOPE_STAGE_LOCAL
    config.max_transitions = 128
    config.max_reprocess_per_frame = 2
    config.timeout_ms = 1_000
    return config


@dataclass
class Abi12WaveformFixture:
    """三段样本数组和与之绑定的标准 StageFrame。"""

    samples: tuple[ctypes.Array, ctypes.Array, ctypes.Array]
    frames: tuple[abi12.TofStageFrame, abi12.TofStageFrame, abi12.TofStageFrame]
    profile_fixture: Abi12ProfileFixture

    @property
    def keepalive(self) -> tuple[object, ...]:
        """保持三段样本、Profile 和所有载荷存活。"""

        return (*self.samples, *self.frames, self.profile_fixture, *self.profile_fixture.keepalive)


def _synthetic_wave(stage: int) -> ctypes.Array:
    """生成仅用于接口路径的基线加单峰数组，不在 Python 判真或算距。"""

    samples = (ctypes.c_uint16 * SAMPLE_COUNT)()
    for index in range(SAMPLE_COUNT):
        samples[index] = 20
    center = (50, 70, 90)[stage]
    for offset, value in ((-4, 35), (-3, 60), (-2, 110), (-1, 170),
                          (0, 190), (1, 170), (2, 110), (3, 60), (4, 35)):
        samples[center + offset] = value
    return samples


def build_waveform_fixture(
    profile_fixture: Abi12ProfileFixture | None = None,
) -> Abi12WaveformFixture:
    """构造 S0、S1、S2 三段合成波形及标准帧头。"""

    profile_fixture = profile_fixture or build_profile_fixture()
    samples = tuple(_synthetic_wave(stage) for stage in range(3))
    frames: list[abi12.TofStageFrame] = []
    for stage, sample_array in enumerate(samples):
        frame = abi12.TofStageFrame()
        frame.struct_size = ctypes.sizeof(frame)
        frame.abi_version = abi12.TOF_RANGING_ABI_VERSION
        frame.stage_id = stage
        frame.waveform_semantics = TOF_WAVEFORM_PER_SHOT_AVERAGE
        frame.metadata_layout = abi12.TOF_METADATA_NONE
        frame.frequency_valid = 1
        frame.frequency_control_code_valid = 1
        frame.sample_words = ctypes.cast(sample_array, ctypes.POINTER(ctypes.c_uint16))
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
        frame.stage_config_hash[:] = profile_fixture.profile.stage_configs[stage].stage_config_hash
        frames.append(frame)
    return Abi12WaveformFixture(samples, tuple(frames), profile_fixture)


def make_waveform_fixture(
    profile_fixture: Abi12ProfileFixture | None = None,
) -> Abi12WaveformFixture:
    """兼容测试命名的三段波形工厂。"""

    return build_waveform_fixture(profile_fixture)


@dataclass
class Abi12FrameBundleFixture:
    """数据库三段事务和其身份、样本、Profile 的生命周期锚点。"""

    bundle: abi12.TofDbFrameBundle
    waveform_fixture: Abi12WaveformFixture
    inputs: tuple[abi12.TofAdapterFrameInput, ...]
    identities: tuple[abi12.TofFrameIdentity, ...]
    provenance: tuple[abi12.TofFrameProvenance, ...]

    @property
    def keepalive(self) -> tuple[object, ...]:
        """FrameBundle 内所有 sample_words 与 payload 指针的存活集合。"""

        return (self.bundle, *self.inputs, *self.identities, *self.provenance, self.waveform_fixture, *self.waveform_fixture.keepalive)

    def database_stage(self, stage_id: int) -> abi12.Abi12DatabaseStageFrame:
        """返回带完整事务 keepalive 的单阶段数据库回放包装。"""

        return abi12.Abi12DatabaseStageFrame(self.bundle, stage_id, self.keepalive)


def build_frame_bundle_fixture(
    profile_fixture: Abi12ProfileFixture | None = None,
    waveform_fixture: Abi12WaveformFixture | None = None,
) -> Abi12FrameBundleFixture:
    """构造合法 committed 三段 FrameBundle，不填充任何训练真值。"""

    profile_fixture = profile_fixture or build_profile_fixture()
    waveform_fixture = waveform_fixture or build_waveform_fixture(profile_fixture)
    group_id = bytes((0x40 + index) & 0xFF for index in range(32))
    hardware_id = bytes((0x60 + index) & 0xFF for index in range(32))
    inputs: list[abi12.TofAdapterFrameInput] = []
    identities: list[abi12.TofFrameIdentity] = []
    provenance: list[abi12.TofFrameProvenance] = []

    for stage in range(3):
        identity = abi12.TofFrameIdentity()
        identity.struct_size = ctypes.sizeof(identity)
        identity.frame_schema_version = abi12.TOF_RANGING_FRAME_SCHEMA_VERSION
        _fill_hash(identity.capture_id, 0x10 + stage * 8)
        identity.truth_group_id[:] = group_id
        _fill_hash(identity.device_id, 0x20)
        _fill_hash(identity.version_chain_id, 0x30)
        _fill_hash(identity.build_id, 0x50)
        identity.hardware_param_set_id[:] = hardware_id

        source = waveform_fixture.frames[stage]
        config = profile_fixture.profile.stage_configs[stage]
        frame_input = abi12.TofAdapterFrameInput()
        frame_input.struct_size = ctypes.sizeof(frame_input)
        frame_input.frame_schema_version = abi12.TOF_RANGING_FRAME_SCHEMA_VERSION
        frame_input.identity = identity
        frame_input.stage_config = config
        frame_input.source_frame = source
        prov = frame_input.provenance
        prov.struct_size = ctypes.sizeof(prov)
        prov.frame_schema_version = abi12.TOF_RANGING_FRAME_SCHEMA_VERSION
        prov.valid_fields = TOF_PROVENANCE_DATABASE_REQUIRED
        prov.protocol_version = 1
        prov.wave_format_version = 1
        prov.adapter_version = 1
        prov.capture_sequence = stage + 1
        prov.acquisition_complete = 1
        identities.append(identity)
        provenance.append(prov)
        inputs.append(frame_input)

    bundle = abi12.TofDbFrameBundle()
    bundle.struct_size = ctypes.sizeof(bundle)
    bundle.frame_schema_version = abi12.TOF_RANGING_FRAME_SCHEMA_VERSION
    bundle.committed = 1
    bundle.present_mask = TOF_DB_ALL_STAGES_PRESENT
    bundle.truth_group_id[:] = group_id
    bundle.hardware_param_set_id[:] = hardware_id
    for stage, frame_input in enumerate(inputs):
        bundle.stages[stage] = frame_input
    return Abi12FrameBundleFixture(bundle, waveform_fixture, tuple(inputs), tuple(identities), tuple(provenance))


def make_frame_bundle_fixture(
    profile_fixture: Abi12ProfileFixture | None = None,
    waveform_fixture: Abi12WaveformFixture | None = None,
) -> Abi12FrameBundleFixture:
    """兼容测试命名的三段 FrameBundle 工厂。"""

    return build_frame_bundle_fixture(profile_fixture, waveform_fixture)


def build_abi12_fixture() -> tuple[Abi12ProfileFixture, abi12.TofRangeControllerConfig, Abi12FrameBundleFixture]:
    """一次性返回 Profile、Controller 配置和三段 FrameBundle。"""

    profile = build_profile_fixture()
    waves = build_waveform_fixture(profile)
    bundle = build_frame_bundle_fixture(profile, waves)
    return profile, make_controller_config(), bundle


__all__ = [
    "Abi12FrameBundleFixture",
    "Abi12ProfileFixture",
    "Abi12WaveformFixture",
    "SAMPLE_COUNT",
    "build_abi12_fixture",
    "build_frame_bundle_fixture",
    "build_profile_fixture",
    "build_waveform_fixture",
    "make_controller_config",
    "make_frame_bundle_fixture",
    "make_profile",
    "make_profile_fixture",
    "make_waveform_fixture",
]
