"""老 i2 会话进入公共 C 回放时使用的只读诊断基线 Profile。

历史数据库没有保存完整同帧 Profile/StageConfig。本模块只为 H1 诊断补齐
公共 C 运行图，所有参数均显式标记为 SYNTHETIC/NEVER，不能生成发布包。
波形长度、实际累加和频率控制码范围随后由历史帧事实覆盖。
"""

from __future__ import annotations

from . import abi12
from .frame_contract import StageConfigRecord, StageId
from .profile_contract import (
    FEATURE_FREQUENCY_POSITION,
    FEATURE_SNR,
    FEATURE_STABILITY,
    FEATURE_STRENGTH,
    FEATURE_WIDTH_ENERGY,
    CanonicalBlock,
    ContractVersions,
    ModelBinding,
    ModelRoute,
    ProductMode,
    ProfileContent,
    ProfileProvenanceScope,
    ProfileReleasePolicy,
    SignalClass,
    StageProfileConfig,
    bind_stage_config_canonical_hash,
)

_PROFILE_VERSION = 18
_Q16_ONE = 65_536
_ALL_FEATURES = (
    FEATURE_STRENGTH | FEATURE_SNR | FEATURE_WIDTH_ENERGY
    | FEATURE_FREQUENCY_POSITION | FEATURE_STABILITY
)
_I2_COMPENSATION_BUCKETS = (
    (2000, 4000, -539),
    (4000, 6000, -432),
    (6000, 8000, -288),
    (8000, 10000, 100),
    (10000, 12000, 200),
    (12000, 14000, 0),
    (14000, 16000, 1),
    (0, 0, -1),
)
_I2_COMPENSATION_SOURCE_SHA256 = (
    "401AAADA7DB703361124A046E1837FE8D81C4BACD9F82A87A0A920B1D1362708"
)
_I2_COMPENSATION_PARAMETER_SHA256 = (
    "09116F3FED40B97D955DD29ADEDF360F399217BEF6651F5CAFFE5C1646EE99E2"
)


def _block(section_id: str, payload: dict[str, object]) -> CanonicalBlock:
    return CanonicalBlock(section_id=section_id, schema_version=1, payload=payload)


def _action_mask(stage: StageId) -> int:
    actions = {
        StageId.S0: (1, 2, 5, 6),
        StageId.S1: (1, 3, 6),
        StageId.S2: (1, 4, 7),
    }[stage]
    return sum(1 << action for action in actions)


def _stage(stage: StageId) -> StageProfileConfig:
    """建立完整三段运行块；采集事实会在回放服务中逐帧覆盖。"""

    runtime_payload = {
        "stage_id": int(stage),
        "tx_timebase_id": 0,
        "temperature_correction_q16_bins": 0,
        "voltage_correction_q16_bins": 0,
    }
    config = StageConfigRecord(
        stage_id=stage,
        stage_config_hash=("01" * 32),
        profile_version=_PROFILE_VERSION,
        tuning_mode="FREQUENCY",
        frequency_low_hz=60_000_000,
        frequency_high_hz=80_000_000,
        frequency_set_hz=70_000_000,
        frequency_set_control_code=12_000,
        ld_setpoint_mv=0,
        apd_setpoint_mv=0,
        tx_pulse_width_code=0,
        accumulation_budget=8,
        wave_sample_count=128,
        sample_window_start_bins=0,
        physical_bin_offset_q16=0,
        delay_q16_bins=0,
        sample_period_ps=1_000,
        frequency_low_control_code=10_000,
        frequency_high_control_code=14_000,
        accumulation_lower=0,
        threshold_judge_count=0,
        pre_threshold_code=0,
        stream_segment_accumulation=0,
        stream_segment_count=0,
        ld_applied_code=0,
        apd_applied_code=0,
    )
    config = bind_stage_config_canonical_hash(config, runtime_payload)
    blocks = (
        _block("STAGE_RUNTIME", runtime_payload),
        _block("NEAR_FIELD", {
            "stage_id": int(stage), "dynamic_front_enabled": False,
            "static_mask_end_exclusive": 0, "baseline_start": 0,
            "baseline_end_exclusive": 0, "front_scan_start": 0,
            "front_scan_end_exclusive": 0, "recovery_scan_end_exclusive": 0,
            "recovery_consecutive": 0, "tail_guard_bins": 0,
            "front_margin_min_q16": 0, "front_peak_min_q16": 0,
            "recovery_noise_multiplier_q16": 0, "recovery_delta_min_q16": 0,
        }),
        # H1 基线必须能够被当前 ABI13 物化，因此直接使用 STG2。这里的
        # 非零边界只是让原始波形进入公共 C 的诊断占位值；回放服务会
        # 用 12m/28m 锚点提取的三条独立门生成新候选 Profile。
        _block("STAGE_POLICY", {
            "stage_id": int(stage), "max_retries": 0,
            "allowed_actions_mask": _action_mask(stage),
            "policy_id": abi12.TOF_STAGE_POLICY_INDEPENDENT_GATES_V1,
            "policy_version": abi12.TOF_STAGE_POLICY_INDEPENDENT_GATES_V1_VERSION,
            "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
            "frequency_gate_enabled": True,
            "s0_to_s1_height_gate_adc": 1 if stage is StageId.S0 else 0,
            "s0_to_s1_freq_gate_raw": 1 if stage is StageId.S0 else 0,
            "s0_to_s2_height_gate_adc": 1 if stage is StageId.S0 else 0,
            "s0_to_s2_freq_gate_raw": 1 if stage is StageId.S0 else 0,
            "s1_to_s2_height_gate_adc": 1 if stage is StageId.S1 else 0,
            "s1_to_s2_freq_gate_raw": 1 if stage is StageId.S1 else 0,
        }),
        _block("SIGNAL_JUDGE", {
            "stage_id": int(stage),
            "saturation_policy": abi12.TOF_SIGNAL_SATURATION_OBSERVE_ONLY,
            "algorithm_id": abi12.TOF_SIGNAL_ALGORITHM_UNIFIED_THRESHOLD_V1,
            "algorithm_version": abi12.TOF_UNIFIED_SIGNAL_THRESHOLD_ALGORITHM_VERSION,
            "min_z_x100": 450, "min_local_margin_adc": 6,
            "min_global_margin_adc": 6, "min_width_x100": 180,
            "max_width_x100": 800, "head_guard_bins": 2, "tail_guard_bins": 3,
        }),
        _block("ACCUMULATION", {
            "stage_id": int(stage), "track_capacity": abi12.TOF_RANGING_ACCUM_TRACK_COUNT,
            "algorithm_id": 1, "algorithm_version": 1,
            "max_steps": 3, "max_total_accumulation": 3,
        }),
        _block("REFINE", {
            "stage_id": int(stage), "algorithm_id": 0, "algorithm_version": 0,
        }),
        _block("ENVIRONMENT", {"stage_id": int(stage), "capability_mask": 0}),
        _block("STAGE_FEATURES", {
            "stage_id": int(stage), "algorithm_id": 1, "algorithm_version": 1,
            "enabled_feature_mask": _ALL_FEATURES,
            "strength_scale_q16": _Q16_ONE, "snr_scale_q16": _Q16_ONE,
            "width_scale_q16": _Q16_ONE, "stability_scale_q16": _Q16_ONE,
        }),
    )
    return StageProfileConfig(config, _ALL_FEATURES, blocks)


def _distance_model(stage: StageId) -> ModelBinding:
    parameters = _block("PUBLIC_I2_DISTANCE_V1", {
        "model_id": abi12.TOF_DISTANCE_MODEL_PUBLIC_I2_V1,
        "model_version": abi12.TOF_PUBLIC_I2_DISTANCE_MODEL_VERSION,
        "slope_numerator": 2_143_447_740, "slope_denominator": 10_000_000,
        "rounding_bias": 5_000_000,
        "stage_offset_mm": [-1902, -2259, -6321],
        "model_min_mm": 0, "model_max_mm": 2_000_000,
        "output_min_mm": 200, "output_max_mm": 1_300_000,
    })
    return ModelBinding(
        ModelRoute(ProductMode.FREQUENCY_TUNED, stage, SignalClass.NORMAL),
        abi12.TOF_DISTANCE_MODEL_PUBLIC_I2_V1,
        abi12.TOF_PUBLIC_I2_DISTANCE_MODEL_VERSION,
        abi12.TOF_PUBLIC_I2_DISTANCE_REQUIRED_INPUT_MASK,
        0,
        parameters,
    )


def _compensation_block() -> CanonicalBlock:
    """PI21 诊断基线明确旁路旧 I2CP，不能把旧补偿借给新模型身份。"""
    whitelist = tuple({
        "product_mode": int(ProductMode.FREQUENCY_TUNED), "stage_id": int(stage),
        "signal_class": int(SignalClass.NORMAL),
        "base_model_id": abi12.TOF_DISTANCE_MODEL_PUBLIC_I2_V1,
        "base_model_version": abi12.TOF_PUBLIC_I2_DISTANCE_MODEL_VERSION,
        "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
    } for stage in StageId)
    return _block("COMPENSATION", {
        "algorithm_id": abi12.TOF_COMPENSATION_ALGORITHM_EXPLICIT_PASSTHROUGH_V1,
        "algorithm_version": abi12.TOF_EXPLICIT_PASSTHROUGH_ALGORITHM_VERSION,
        "base_model_id": abi12.TOF_DISTANCE_MODEL_PUBLIC_I2_V1,
        "base_model_version": abi12.TOF_PUBLIC_I2_DISTANCE_MODEL_VERSION,
        "product_mode": int(ProductMode.FREQUENCY_TUNED),
        "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
        "allowed_signal_class_mask": 1 << int(SignalClass.NORMAL),
        "model_whitelist": whitelist,
    })


def build_h1_i2_diagnostic_profile() -> ProfileContent:
    """返回确定性的H1诊断基线；永久禁止发布和写入设备。"""

    wave = _block("WAVE_PROCESS", {
        "max_samples": abi12.TOF_RANGING_MAX_SAMPLES,
        "max_candidates": 4,
        "algorithm_id": abi12.TOF_WAVE_ALGORITHM_PUBLIC_V1,
        "algorithm_version": abi12.TOF_PUBLIC_WAVE_V1_ALGORITHM_VERSION,
        "algorithm_max_samples": abi12.TOF_RANGING_MAX_SAMPLES,
        "algorithm_max_candidates": 4,
        "min_peak_margin_adc": 6,
        "min_peak_separation_bins": 2,
    })
    return ProfileContent(
        ContractVersions(), _PROFILE_VERSION, ProductMode.FREQUENCY_TUNED, 0,
        tuple(_stage(stage) for stage in StageId),
        tuple(_distance_model(stage) for stage in StageId),
        (wave, _compensation_block()),
        ProfileProvenanceScope.SYNTHETIC, ProfileReleasePolicy.NEVER,
    )


__all__ = ["build_h1_i2_diagnostic_profile"]
