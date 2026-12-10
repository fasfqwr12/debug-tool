"""RuntimeProfile 物化器使用的完整、内容寻址 ProfileContent 夹具。

夹具只服务 ABI、生命周期和状态机测试。调频版本逐字段等效既有 ABI12
fixture；调压版本只证明 J58 六路模型路由可被严格物化，不表达真实拟合性能。
"""

from __future__ import annotations

from core.tof_platform import abi12
from core.tof_platform.frame_contract import StageConfigRecord, StageId
from core.tof_platform.profile_contract import (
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
    SignalClass,
    StageProfileConfig,
    bind_stage_config_canonical_hash,
)
from tests.tof_platform_abi12_fixtures import (
    FREQUENCY_CONTROL_CODE,
    FREQUENCY_HIGH_HZ,
    FREQUENCY_LOW_HZ,
    FREQUENCY_MID_HZ,
    PROFILE_VERSION,
    SAMPLE_COUNT,
)


_Q16_ONE = 65_536
_ALL_FEATURES = (
    FEATURE_STRENGTH
    | FEATURE_SNR
    | FEATURE_WIDTH_ENERGY
    | FEATURE_FREQUENCY_POSITION
    | FEATURE_STABILITY
)
_VOLTAGE_FEATURES = _ALL_FEATURES & ~FEATURE_FREQUENCY_POSITION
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


def _stage_runtime_payload(stage: StageId) -> dict[str, int]:
    """返回参与 Profile 10 StageConfig 身份的唯一运行时载荷。"""

    return {
        "stage_id": int(stage),
        "tx_timebase_id": 0,
        "temperature_correction_q16_bins": 0,
        "voltage_correction_q16_bins": 0,
    }


def _action_mask(stage: StageId) -> int:
    actions = {
        StageId.S0: (1, 2, 5, 6),
        StageId.S1: (1, 3, 6),
        StageId.S2: (1, 4, 7),
    }[stage]
    return sum(1 << action for action in actions)


def _block(section_id: str, payload: dict[str, object]) -> CanonicalBlock:
    return CanonicalBlock(section_id=section_id, schema_version=1, payload=payload)


def _stage_config(stage: StageId, mode: ProductMode) -> StageConfigRecord:
    frequency_tuned = mode is ProductMode.FREQUENCY_TUNED
    placeholder_hash = bytes(
        (1 + int(stage) * 32 + index) & 0xFF for index in range(32)
    ).hex().upper()
    config = StageConfigRecord(
        stage_id=stage,
        # 不可变 DTO 禁止全零身份；该占位值不会离开本函数，下一行即由
        # 唯一 canonical 绑定入口替换，调用方只能看到正式 SHA-256。
        stage_config_hash=placeholder_hash,
        profile_version=PROFILE_VERSION,
        tuning_mode="FREQUENCY" if frequency_tuned else "VOLTAGE",
        frequency_low_hz=FREQUENCY_LOW_HZ if frequency_tuned else None,
        frequency_high_hz=FREQUENCY_HIGH_HZ if frequency_tuned else None,
        frequency_set_hz=FREQUENCY_MID_HZ if frequency_tuned else None,
        frequency_set_control_code=(
            FREQUENCY_CONTROL_CODE if frequency_tuned else None
        ),
        ld_setpoint_mv=0,
        apd_setpoint_mv=0,
        tx_pulse_width_code=0,
        accumulation_budget=8,
        wave_sample_count=SAMPLE_COUNT,
        sample_window_start_bins=0,
        physical_bin_offset_q16=0,
        delay_q16_bins=0,
        sample_period_ps=1_000,
        # 这些值属于同帧 StageConfig 事实；测试夹具必须显式给出，
        # 禁止让 marshaller 或 DLL 用隐藏默认值补齐寄存器配置。
        frequency_low_control_code=(
            FREQUENCY_CONTROL_CODE - 2_000 if frequency_tuned else 0
        ),
        frequency_high_control_code=(
            FREQUENCY_CONTROL_CODE + 2_000 if frequency_tuned else 0
        ),
        accumulation_lower=1,
        threshold_judge_count=1,
        pre_threshold_code=0,
        stream_segment_accumulation=0,
        stream_segment_count=0,
        ld_applied_code=0,
        apd_applied_code=0,
    )
    return bind_stage_config_canonical_hash(config, _stage_runtime_payload(stage))


def _stage_blocks(
    stage: StageId, mode: ProductMode, max_retries: int
) -> tuple[CanonicalBlock, ...]:
    frequency_tuned = mode is ProductMode.FREQUENCY_TUNED
    enabled = _ALL_FEATURES if frequency_tuned else _VOLTAGE_FEATURES
    optional = FEATURE_WIDTH_ENERGY | FEATURE_STABILITY
    if frequency_tuned:
        optional |= FEATURE_FREQUENCY_POSITION
    return (
        _block(
            "STAGE_RUNTIME",
            _stage_runtime_payload(stage),
        ),
        _block(
            "NEAR_FIELD",
            {
                "stage_id": int(stage),
                "dynamic_front_enabled": False,
                "static_mask_end_exclusive": 0,
                "baseline_start": 0,
                "baseline_end_exclusive": 0,
                "front_scan_start": 0,
                "front_scan_end_exclusive": 0,
                "recovery_scan_end_exclusive": 0,
                "recovery_consecutive": 0,
                "tail_guard_bins": 0,
                "front_margin_min_q16": 0,
                "front_peak_min_q16": 0,
                "recovery_noise_multiplier_q16": 0,
                "recovery_delta_min_q16": 0,
            },
        ),
        _block(
            "STAGE_POLICY",
            {
                "stage_id": int(stage),
                "max_retries": max_retries,
                "allowed_actions_mask": _action_mask(stage),
                "policy_id": 1,
                "policy_version": 1,
                "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
                "required_feature_mask": FEATURE_STRENGTH | FEATURE_SNR,
                "optional_feature_mask": optional,
                "strength_weight_q16": _Q16_ONE,
                "snr_weight_q16": _Q16_ONE,
                "width_weight_q16": 32_768,
                "frequency_weight_q16": 16_384 if frequency_tuned else 0,
                "stability_weight_q16": 16_384,
                "bias_q16": 0,
                "accept_threshold_q16": 60_000,
                "s0_goto_s1_threshold_q16": 30_000 if stage is StageId.S0 else 0,
                "ambiguity_margin_q16": 500,
            },
        ),
        _block(
            "SIGNAL_JUDGE",
            {
                "stage_id": int(stage),
                "algorithm_id": abi12.TOF_SIGNAL_ALGORITHM_UNIFIED_THRESHOLD_V1,
                "algorithm_version": abi12.TOF_UNIFIED_SIGNAL_THRESHOLD_ALGORITHM_VERSION,
                "min_z_x100": 450,
                "min_local_margin_adc": 6,
                "min_global_margin_adc": 6,
                # PWV1 当前公开能力固定输出 1.00 bin；D1 合成 Profile 必须与其能力一致。
                "min_width_x100": 100,
                "max_width_x100": 800,
                "head_guard_bins": 2,
                "tail_guard_bins": 3,
            },
        ),
        _block(
            "ACCUMULATION",
            {
                "stage_id": int(stage),
                "track_capacity": abi12.TOF_RANGING_ACCUM_TRACK_COUNT,
                "algorithm_id": 1,
                "algorithm_version": 1,
                "max_steps": 3,
                "max_total_accumulation": 3,
            },
        ),
        _block(
            "REFINE",
            {"stage_id": int(stage), "algorithm_id": 0, "algorithm_version": 0},
        ),
        _block(
            "ENVIRONMENT",
            {"stage_id": int(stage), "capability_mask": 0},
        ),
        _block(
            "STAGE_FEATURES",
            {
                "stage_id": int(stage),
                "algorithm_id": 1,
                "algorithm_version": 1,
                "enabled_feature_mask": enabled,
                "strength_scale_q16": _Q16_ONE,
                "snr_scale_q16": _Q16_ONE,
                "width_scale_q16": _Q16_ONE,
                "stability_scale_q16": _Q16_ONE,
            },
        ),
    )


def _stages(
    mode: ProductMode, max_retries: int
) -> tuple[StageProfileConfig, ...]:
    enabled = _ALL_FEATURES if mode is ProductMode.FREQUENCY_TUNED else _VOLTAGE_FEATURES
    return tuple(
        StageProfileConfig(
            stage_config=_stage_config(stage, mode),
            enabled_feature_mask=enabled,
            parameter_blocks=_stage_blocks(stage, mode, max_retries),
        )
        for stage in StageId
    )


def _public_i2_model(stage: StageId) -> ModelBinding:
    parameters = _block(
        "PUBLIC_I2_DISTANCE_V1",
        {
            "model_id": abi12.TOF_DISTANCE_MODEL_I2_PUBLIC_DISTANCE_V1,
            "model_version": abi12.TOF_I2_PUBLIC_DISTANCE_V1_MODEL_VERSION,
            "slope_numerator": 2_143_447_740,
            "slope_denominator": 10_000_000,
            "rounding_bias": 5_000_000,
            "stage_offset_mm": [-1902, -2259, -6321],
            "model_min_mm": 0,
            "model_max_mm": 2_000_000,
            "output_min_mm": 200,
            "output_max_mm": 1_300_000,
        },
    )
    return ModelBinding(
        route=ModelRoute(
            ProductMode.FREQUENCY_TUNED, stage, SignalClass.NORMAL
        ),
        model_id=abi12.TOF_DISTANCE_MODEL_I2_PUBLIC_DISTANCE_V1,
        model_version=abi12.TOF_I2_PUBLIC_DISTANCE_V1_MODEL_VERSION,
        required_input_mask=abi12.TOF_PUBLIC_I2_DISTANCE_REQUIRED_INPUT_MASK,
        capability_mask=0,
        parameters=parameters,
    )


def _j58_model(stage: StageId, signal_class: SignalClass) -> ModelBinding:
    # 有限 float32 位型只用于验证精确序列化；不冒充真实 J58 拟合参数。
    coefficient_rows = tuple(
        tuple(0x3F800000 if column == 0 else 0 for column in range(8))
        for _ in range(3)
    )
    parameters = _block(
        "J58_V2_ENERGY6XFIT",
        {
            "model_id": abi12.TOF_DISTANCE_MODEL_J58_V2_ENERGY6XFIT,
            "model_version": abi12.TOF_J58_V2_ENERGY6XFIT_MODEL_VERSION,
            "product_mode": int(ProductMode.VOLTAGE_TUNED),
            "stage_id": int(stage),
            "signal_class": int(signal_class),
            "coefficient_format": abi12.TOF_J58_V2_COEFFICIENT_FORMAT_IEEE754_BINARY32,
            "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
            "pw_limit_bins": 2,
            "pw_class_bins": 4,
            "width_divisor": abi12.TOF_J58_V2_WIDTH_DIVISOR,
            "rounding_bias_numerator": abi12.TOF_J58_V2_ROUNDING_BIAS_NUMERATOR,
            "rounding_bias_denominator": abi12.TOF_J58_V2_ROUNDING_BIAS_DENOMINATOR,
            "output_unit_mm": abi12.TOF_J58_V2_OUTPUT_UNIT_MM,
            "result_min_exclusive_x01m": abi12.TOF_J58_V2_RESULT_MIN_EXCLUSIVE_X01M,
            "result_max_inclusive_x01m": abi12.TOF_J58_V2_RESULT_MAX_INCLUSIVE_X01M,
            "coefficient_f32_bits": coefficient_rows,
        },
    )
    return ModelBinding(
        route=ModelRoute(ProductMode.VOLTAGE_TUNED, stage, signal_class),
        model_id=abi12.TOF_DISTANCE_MODEL_J58_V2_ENERGY6XFIT,
        model_version=abi12.TOF_J58_V2_ENERGY6XFIT_MODEL_VERSION,
        required_input_mask=abi12.TOF_J58_V2_ENERGY6XFIT_REQUIRED_INPUT_MASK,
        capability_mask=0,
        parameters=parameters,
    )


def _wave_block() -> CanonicalBlock:
    return _block(
        "WAVE_PROCESS",
        {
            "max_samples": abi12.TOF_RANGING_MAX_SAMPLES,
            # PWV1 的实际固定工作区只有四槽；外层容量必须与算法容量一致。
            "max_candidates": 4,
            "algorithm_id": abi12.TOF_WAVE_ALGORITHM_PUBLIC_V1,
            "algorithm_version": abi12.TOF_PUBLIC_WAVE_V1_ALGORITHM_VERSION,
            "algorithm_max_samples": abi12.TOF_RANGING_MAX_SAMPLES,
            "algorithm_max_candidates": 4,
            "min_peak_margin_adc": 6,
            "min_peak_separation_bins": 2,
        },
    )


def _passthrough_compensation_block(
    mode: ProductMode, models: tuple[ModelBinding, ...]
) -> CanonicalBlock:
    """显式声明零残差链，禁止把“缺 section”解释成隐式 NONE。"""

    whitelist = tuple(
        {
            "product_mode": int(binding.route.product_mode),
            "stage_id": int(binding.route.stage_id),
            "signal_class": int(binding.route.signal_class),
            "base_model_id": binding.model_id,
            "base_model_version": binding.model_version,
            "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
        }
        for binding in models
    )
    signal_mask = 0
    for binding in models:
        signal_mask |= 1 << int(binding.route.signal_class)
    base_model = models[0]
    return _block(
        "COMPENSATION",
        {
            "algorithm_id": abi12.TOF_COMPENSATION_ALGORITHM_EXPLICIT_PASSTHROUGH_V1,
            "algorithm_version": abi12.TOF_EXPLICIT_PASSTHROUGH_ALGORITHM_VERSION,
            "product_mode": int(mode),
            "base_model_id": base_model.model_id,
            "base_model_version": base_model.model_version,
            "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
            "allowed_signal_class_mask": signal_mask,
            "model_whitelist": whitelist,
        },
    )


def build_i2_compensation_block_fixture() -> CanonicalBlock:
    """构造与公共 C 正式 I2CP v20260610 逐字段一致的补偿块。"""

    return _block(
        "COMPENSATION",
        {
            "algorithm_id": abi12.TOF_COMPENSATION_ALGORITHM_LEGACY_I2_S0_FREQ_OFFSET,
            "algorithm_version": abi12.TOF_LEGACY_I2_COMPENSATION_ALGORITHM_VERSION,
            "base_model_id": abi12.TOF_DISTANCE_MODEL_LEGACY_I2_BASE,
            "base_model_version": abi12.TOF_LEGACY_I2_DISTANCE_MODEL_VERSION,
            "product_mode": int(ProductMode.FREQUENCY_TUNED),
            "bucket_count": abi12.TOF_LEGACY_I2_COMPENSATION_BUCKET_COUNT,
            "explicit_bucket_count": abi12.TOF_LEGACY_I2_COMPENSATION_EXPLICIT_BUCKET_COUNT,
            "fallback_bucket_index": abi12.TOF_LEGACY_I2_COMPENSATION_FALLBACK_BUCKET,
            "buckets": tuple(
                {
                    "lower_inclusive": lower,
                    "upper_exclusive": upper,
                    "correction_mm": correction,
                }
                for lower, upper, correction in _I2_COMPENSATION_BUCKETS
            ),
            "clamp_min_mm": 0,
            "clamp_max_mm": 2_000_000,
            "source_block_sha256": _I2_COMPENSATION_SOURCE_SHA256,
            "parameter_set_sha256": _I2_COMPENSATION_PARAMETER_SHA256,
        },
    )


def build_complete_profile_content_fixture(
    *,
    product_mode: ProductMode = ProductMode.FREQUENCY_TUNED,
    max_retries: int = 2,
    include_i2_compensation: bool = False,
) -> ProfileContent:
    """构造无隐藏默认、可确定性快照和物化的完整三段配方。"""

    mode = ProductMode(product_mode)
    if isinstance(max_retries, bool) or not isinstance(max_retries, int):
        raise TypeError("max_retries 必须是整数")
    if not 0 <= max_retries <= 0xFF:
        raise ValueError("max_retries 必须位于 U8 范围")
    if type(include_i2_compensation) is not bool:
        raise TypeError("include_i2_compensation 必须是布尔值")
    if mode is ProductMode.FREQUENCY_TUNED:
        models = tuple(_public_i2_model(stage) for stage in StageId)
    else:
        models = tuple(
            _j58_model(stage, signal_class)
            for stage in StageId
            for signal_class in (
                SignalClass.NORMAL,
                SignalClass.SATURATED_CALCULABLE,
            )
        )
    global_blocks = [_wave_block(), _passthrough_compensation_block(mode, models)]
    if include_i2_compensation:
        global_blocks[-1] = build_i2_compensation_block_fixture()
    return ProfileContent(
        versions=ContractVersions(),
        profile_version=PROFILE_VERSION,
        product_mode=mode,
        capability_mask=0,
        stage_configs=_stages(mode, max_retries),
        models=models,
        global_blocks=tuple(global_blocks),
    )
