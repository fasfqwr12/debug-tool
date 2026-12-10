"""调频 i2 与调压 J58 普通/饱和距离模型的确定性训练服务。

调频产品拟合一条公共斜率和 S0/S1/S2 三个偏移；只有候选逐字段等于当前
I2DS v886 数学身份时才标记可直接物化，否则输出明确的公共 C 新模型阻塞。
调压产品严格复现 J58 energy6xfit：按脉宽三档分别拟合八个系数，普通与
饱和可算独立路由，最终只量化一次为公共 ABI 使用的 float32 位型。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from types import MappingProxyType
from typing import Any, Mapping

from . import abi12
from .frame_contract import StageId
from .profile_contract import CanonicalBlock, ProductMode, SignalClass
from .training_common import (
    TrainingDataError,
    TrainingDeltaArtifact,
    ceil_div,
    f32_from_bits,
    fraction_manifest,
    fraction_to_f32_bits,
    regression_metrics,
    require_bool,
    require_int,
    require_mapping,
    require_sequence,
    require_text,
    solve_exact_least_squares,
)
from .training_dataset_collection import parse_collection_bound_training_identity


DISTANCE_MODEL_TRAINING_SCHEMA_VERSION = 1
_I2_DENOMINATOR = 10_000_000
_I2_NUMERATOR = 2_143_447_740
_I2_OFFSETS = (-1902, -2259, -6321)
_J58_WIDTH_DIVISOR = 1000


@dataclass(frozen=True, slots=True)
class DistanceObservation:
    """一个已判真并选中候选的模型输入和训练真值。"""

    product_mode: ProductMode
    stage_id: StageId
    signal_class: SignalClass
    feature_schema_version: int
    truth_mm: int
    leading_edge_q16_bins: int | None
    fit_width_x100: int | None
    raw_x10: int | None


def _enum_value(name: str, value: Any, enum_type: type) -> Any:
    """同时接受稳定枚举整数和名称，禁止模糊字符串匹配。"""

    if isinstance(value, str):
        text = require_text(name, value).upper()
        try:
            return enum_type[text]
        except KeyError:
            try:
                value = int(text, 10)
            except ValueError as exc:
                raise TrainingDataError(f"{name} 非法: {text}") from exc
    try:
        return enum_type(value)
    except (TypeError, ValueError) as exc:
        raise TrainingDataError(f"{name} 非法: {value}") from exc


def _observation(index: int, raw: Any) -> DistanceObservation:
    item = require_mapping(f"observations[{index}]", raw)
    product = _enum_value(
        f"observations[{index}].product_mode",
        item.get("product_mode"),
        ProductMode,
    )
    stage = _enum_value(
        f"observations[{index}].stage_id", item.get("stage_id"), StageId
    )
    signal = _enum_value(
        f"observations[{index}].signal_class",
        item.get("signal_class"),
        SignalClass,
    )
    if signal is SignalClass.SATURATED_UNCALCULABLE:
        raise TrainingDataError(
            f"observations[{index}] 饱和不可算只能形成覆盖拒绝，不能训练距离模型"
        )
    feature_schema = require_int(
        f"observations[{index}].feature_schema_version",
        item.get("feature_schema_version"),
        minimum=1,
        maximum=0xFFFFFFFF,
    )
    if feature_schema != abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION:
        raise TrainingDataError(
            f"observations[{index}] Feature schema 与公共 ABI 不一致"
        )
    leading = item.get("leading_edge_q16_bins")
    width = item.get("fit_width_x100")
    raw_x10 = item.get("raw_x10")
    if product is ProductMode.VOLTAGE_TUNED:
        leading = require_int(
            f"observations[{index}].leading_edge_q16_bins",
            leading,
            minimum=-0x80000000,
            maximum=0x7FFFFFFF,
        )
        width = require_int(
            f"observations[{index}].fit_width_x100",
            width,
            minimum=0,
            maximum=0xFFFFFFFF,
        )
        raw_x10 = None
    else:
        if signal is not SignalClass.NORMAL:
            raise TrainingDataError("当前 i2 公共距离模型只支持 NORMAL 路由")
        if raw_x10 is None:
            leading_value = require_int(
                f"observations[{index}].leading_edge_q16_bins",
                leading,
                minimum=-0x80000000,
                maximum=0x7FFFFFFF,
            )
            raw_x10 = (
                0 if leading_value <= 0 else ceil_div(leading_value * 10, 1 << 16)
            )
        raw_x10 = require_int(
            f"observations[{index}].raw_x10",
            raw_x10,
            minimum=1,
            maximum=0x7FFFFFFF,
        )
        leading = None
        width = None
    return DistanceObservation(
        product_mode=product,
        stage_id=stage,
        signal_class=signal,
        feature_schema_version=feature_schema,
        truth_mm=require_int(
            f"observations[{index}].truth_mm",
            item.get("truth_mm"),
            minimum=0,
            maximum=10_000_000,
        ),
        leading_edge_q16_bins=leading,
        fit_width_x100=width,
        raw_x10=raw_x10,
    )


def _round_fraction(value: Fraction) -> int:
    """确定性最近整数，恰好半单位时远离零。"""

    sign = -1 if value < 0 else 1
    magnitude = abs(value)
    quotient, remainder = divmod(magnitude.numerator, magnitude.denominator)
    if remainder * 2 >= magnitude.denominator:
        quotient += 1
    return sign * quotient


def _i2_predict(raw_x10: int, stage: StageId, numerator: int, offsets: tuple[int, ...]) -> int:
    value = (raw_x10 * numerator + _I2_DENOMINATOR // 2) // _I2_DENOMINATOR
    value += offsets[int(stage)]
    return min(2_000_000, max(0, value))


def _train_i2(
    rows: tuple[DistanceObservation, ...], request: Mapping[str, Any]
) -> tuple[tuple[Mapping[str, Any], ...], Mapping[str, Any], tuple[str, ...]]:
    """联合拟合公共斜率和三段截距，保持 stage 与 model_id 解耦。"""

    for stage in StageId:
        if sum(item.stage_id is stage for item in rows) < 2:
            raise TrainingDataError(f"i2 {stage.name} 至少需要两条不同距离观测")
    matrix = []
    targets = []
    for item in rows:
        assert item.raw_x10 is not None
        matrix.append(
            (
                item.raw_x10,
                1 if item.stage_id is StageId.S0 else 0,
                1 if item.stage_id is StageId.S1 else 0,
                1 if item.stage_id is StageId.S2 else 0,
            )
        )
        targets.append(item.truth_mm)
    slope, offset0, offset1, offset2 = solve_exact_least_squares(matrix, targets)
    numerator = _round_fraction(slope * _I2_DENOMINATOR)
    offsets = tuple(_round_fraction(value) for value in (offset0, offset1, offset2))
    predicted = [
        _i2_predict(item.raw_x10 or 0, item.stage_id, numerator, offsets)
        for item in rows
    ]
    metrics = dict(regression_metrics([item.truth_mm for item in rows], predicted))
    metrics.update(
        {
            "slope_exact": fraction_manifest(slope),
            "slope_numerator": numerator,
            "slope_denominator": _I2_DENOMINATOR,
            "front_offset_mm": offsets,
        }
    )
    constraints = require_mapping("constraints", request.get("constraints", {}))
    max_mae = require_int(
        "constraints.max_mae_mm",
        constraints.get("max_mae_mm", 0x7FFFFFFF),
        minimum=0,
        maximum=0x7FFFFFFF,
    )
    max_abs = require_int(
        "constraints.max_abs_error_mm",
        constraints.get("max_abs_error_mm", 0x7FFFFFFF),
        minimum=0,
        maximum=0x7FFFFFFF,
    )
    if metrics["mae_mm"] > max_mae or metrics["max_abs_error_mm"] > max_abs:
        raise TrainingDataError("i2 候选未满足距离误差硬约束")

    runtime_compatible = numerator == _I2_NUMERATOR and offsets == _I2_OFFSETS
    if runtime_compatible:
        block = CanonicalBlock(
            section_id="LEGACY_I2_DISTANCE",
            schema_version=1,
            payload={
                "model_id": abi12.TOF_DISTANCE_MODEL_LEGACY_I2_BASE,
                "model_version": abi12.TOF_LEGACY_I2_DISTANCE_MODEL_VERSION,
                "slope_numerator": numerator,
                "slope_denominator": _I2_DENOMINATOR,
                "rounding_bias": _I2_DENOMINATOR // 2,
                "front_offset_mm": offsets,
                "special_stage_min": int(StageId.S2),
                "special_peak_index_min": 300,
                "special_width_min_exclusive_x100": 0,
                "special_width_max_exclusive_x100": 15,
                "special_distance_offset_mm": 3500,
                "model_min_mm": 0,
                "model_max_mm": 2_000_000,
                "output_min_mm": 200,
                "output_max_mm": 1_300_000,
            },
        )
        version = abi12.TOF_LEGACY_I2_DISTANCE_MODEL_VERSION
    else:
        block = CanonicalBlock(
            section_id="I2_LINEAR_CANDIDATE_V1",
            schema_version=1,
            payload={
                "model_id": abi12.TOF_DISTANCE_MODEL_LEGACY_I2_BASE,
                "candidate_model_version": require_int(
                    "i2_candidate_model_version",
                    request.get("i2_candidate_model_version", 887),
                    minimum=1,
                    maximum=0xFFFFFFFF,
                ),
                "slope": fraction_manifest(slope),
                "slope_numerator": numerator,
                "slope_denominator": _I2_DENOMINATOR,
                "rounding_bias": _I2_DENOMINATOR // 2,
                "front_offset_mm": offsets,
                "model_min_mm": 0,
                "model_max_mm": 2_000_000,
                "output_min_mm": 200,
                "output_max_mm": 1_300_000,
            },
        )
        version = int(block.payload["candidate_model_version"])
    deltas = tuple(
        MappingProxyType(
            {
                "route": MappingProxyType(
                    {
                        "product_mode": int(ProductMode.FREQUENCY_TUNED),
                        "stage_id": int(stage),
                        "signal_class": int(SignalClass.NORMAL),
                        "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
                    }
                ),
                "model_id": abi12.TOF_DISTANCE_MODEL_LEGACY_I2_BASE,
                "model_version": version,
                "required_input_mask": abi12.TOF_LEGACY_I2_DISTANCE_REQUIRED_INPUT_MASK,
                "capability_mask": 0,
                "parameters": block.as_manifest(),
            }
        )
        for stage in StageId
    )
    blockers = () if runtime_compatible else ("PUBLIC_C_I2_LINEAR_CANDIDATE_MODEL_VERSION_MISSING",)
    return deltas, MappingProxyType(metrics), blockers


def _width_class(width_x100: int, pw_limit_bins: int, pw_class_bins: int) -> int:
    if width_x100 > pw_class_bins * 100:
        return 0
    if width_x100 > pw_limit_bins * 100:
        return 1
    return 2


def _j58_thresholds(
    stage: StageId, request: Mapping[str, Any]
) -> tuple[int, int]:
    config = require_mapping("j58_config", request.get("j58_config"))
    stages = config.get("stage_thresholds", {})
    stage_map = stages if isinstance(stages, Mapping) else {}
    selected = stage_map.get(str(int(stage)), stage_map.get(stage.name, config))
    values = require_mapping(f"j58_config.{stage.name}", selected)
    limit = require_int("pw_limit_bins", values.get("pw_limit_bins"), minimum=0, maximum=0xFFFFFFFF)
    width_class = require_int("pw_class_bins", values.get("pw_class_bins"), minimum=1, maximum=0xFFFFFFFF)
    if width_class <= limit or width_class * 100 > 0xFFFFFFFF:
        raise TrainingDataError(f"{stage.name} pw_class 必须大于 pw_limit")
    return limit, width_class


def _j58_features(item: DistanceObservation) -> tuple[Fraction, ...]:
    assert item.leading_edge_q16_bins is not None and item.fit_width_x100 is not None
    index = Fraction(item.leading_edge_q16_bins, 1 << 16)
    width = Fraction(item.fit_width_x100, _J58_WIDTH_DIVISOR)
    powers = [width]
    for _ in range(5):
        powers.append(powers[-1] * width)
    return (Fraction(1), index, *powers)


def _j58_predict(item: DistanceObservation, bits: tuple[int, ...]) -> int:
    features = _j58_features(item)
    fit = sum(
        float(coefficient) * float(feature)
        for coefficient, feature in zip((f32_from_bits(value) for value in bits), features)
    ) + 0.4
    if fit <= 0.0 or fit > 65535.0:
        raise TrainingDataError("J58 拟合结果超出公共模型覆盖域")
    result_x01m = int(fit)
    if result_x01m <= 0:
        raise TrainingDataError("J58 拟合结果截断后为零")
    return result_x01m * 100


def _train_j58_route(
    stage: StageId,
    signal: SignalClass,
    rows: tuple[DistanceObservation, ...],
    request: Mapping[str, Any],
) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    limit, width_class = _j58_thresholds(stage, request)
    coefficient_rows: list[tuple[int, ...]] = []
    predicted_by_id: dict[int, int] = {}
    class_metrics: dict[str, Any] = {}
    for class_id in range(3):
        selected = tuple(
            item
            for item in rows
            if _width_class(item.fit_width_x100 or 0, limit, width_class) == class_id
        )
        if len(selected) < 8:
            raise TrainingDataError(
                f"J58 {stage.name}/{signal.name}/width_class={class_id} 至少需要 8 条满秩观测"
            )
        coefficients = solve_exact_least_squares(
            [_j58_features(item) for item in selected],
            [Fraction(item.truth_mm, 100) - Fraction(2, 5) for item in selected],
        )
        bits = tuple(fraction_to_f32_bits(value) for value in coefficients)
        coefficient_rows.append(bits)
        estimates = [_j58_predict(item, bits) for item in selected]
        for item, estimate in zip(selected, estimates):
            predicted_by_id[id(item)] = estimate
        class_metrics[str(class_id)] = MappingProxyType(
            {
                **dict(regression_metrics([item.truth_mm for item in selected], estimates)),
                "coefficient_exact": tuple(fraction_manifest(value) for value in coefficients),
                "coefficient_f32_bits": bits,
            }
        )
    predicted = [predicted_by_id[id(item)] for item in rows]
    route_metrics = dict(regression_metrics([item.truth_mm for item in rows], predicted))
    route_metrics["width_classes"] = MappingProxyType(class_metrics)
    constraints = require_mapping("constraints", request.get("constraints", {}))
    max_mae = require_int(
        "constraints.max_mae_mm",
        constraints.get("max_mae_mm", 0x7FFFFFFF),
        minimum=0,
        maximum=0x7FFFFFFF,
    )
    max_abs = require_int(
        "constraints.max_abs_error_mm",
        constraints.get("max_abs_error_mm", 0x7FFFFFFF),
        minimum=0,
        maximum=0x7FFFFFFF,
    )
    if route_metrics["mae_mm"] > max_mae or route_metrics["max_abs_error_mm"] > max_abs:
        raise TrainingDataError(f"J58 {stage.name}/{signal.name} 未满足距离误差硬约束")
    block = CanonicalBlock(
        section_id="J58_V2_ENERGY6XFIT",
        schema_version=1,
        payload={
            "model_id": abi12.TOF_DISTANCE_MODEL_J58_V2_ENERGY6XFIT,
            "model_version": abi12.TOF_J58_V2_ENERGY6XFIT_MODEL_VERSION,
            "product_mode": int(ProductMode.VOLTAGE_TUNED),
            "stage_id": int(stage),
            "signal_class": int(signal),
            "coefficient_format": abi12.TOF_J58_V2_COEFFICIENT_FORMAT_IEEE754_BINARY32,
            "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
            "pw_limit_bins": limit,
            "pw_class_bins": width_class,
            "width_divisor": abi12.TOF_J58_V2_WIDTH_DIVISOR,
            "rounding_bias_numerator": abi12.TOF_J58_V2_ROUNDING_BIAS_NUMERATOR,
            "rounding_bias_denominator": abi12.TOF_J58_V2_ROUNDING_BIAS_DENOMINATOR,
            "output_unit_mm": abi12.TOF_J58_V2_OUTPUT_UNIT_MM,
            "result_min_exclusive_x01m": abi12.TOF_J58_V2_RESULT_MIN_EXCLUSIVE_X01M,
            "result_max_inclusive_x01m": abi12.TOF_J58_V2_RESULT_MAX_INCLUSIVE_X01M,
            "coefficient_f32_bits": tuple(coefficient_rows),
        },
    )
    delta = MappingProxyType(
        {
            "route": MappingProxyType(
                {
                    "product_mode": int(ProductMode.VOLTAGE_TUNED),
                    "stage_id": int(stage),
                    "signal_class": int(signal),
                    "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
                }
            ),
            "model_id": abi12.TOF_DISTANCE_MODEL_J58_V2_ENERGY6XFIT,
            "model_version": abi12.TOF_J58_V2_ENERGY6XFIT_MODEL_VERSION,
            "required_input_mask": abi12.TOF_J58_V2_ENERGY6XFIT_REQUIRED_INPUT_MASK,
            "capability_mask": 0,
            "parameters": block.as_manifest(),
        }
    )
    return delta, MappingProxyType(route_metrics)


def _train_j58(
    rows: tuple[DistanceObservation, ...], request: Mapping[str, Any]
) -> tuple[tuple[Mapping[str, Any], ...], Mapping[str, Any], tuple[str, ...]]:
    require_complete = require_bool(
        "j58_config.require_complete_routes",
        require_mapping("j58_config", request.get("j58_config")).get(
            "require_complete_routes", True
        ),
    )
    routes = tuple(
        (stage, signal)
        for stage in StageId
        for signal in (SignalClass.NORMAL, SignalClass.SATURATED_CALCULABLE)
    )
    deltas = []
    metrics: dict[str, Any] = {}
    for stage, signal in routes:
        selected = tuple(
            item
            for item in rows
            if item.stage_id is stage and item.signal_class is signal
        )
        if not selected:
            if require_complete:
                raise TrainingDataError(f"缺少 J58 {stage.name}/{signal.name} 路由数据")
            continue
        delta, route_metrics = _train_j58_route(stage, signal, selected, request)
        deltas.append(delta)
        metrics[f"{stage.name}:{signal.name}"] = route_metrics
    if not deltas:
        raise TrainingDataError("没有形成任何 J58 模型路由")
    return tuple(deltas), MappingProxyType(metrics), ()


def read_distance_model_training_contract() -> dict[str, Any]:
    return {
        "schema_version": DISTANCE_MODEL_TRAINING_SCHEMA_VERSION,
        "domain_id": "distance-model",
        "route_key": [
            "product_mode", "stage_id", "signal_class", "feature_schema_version"
        ],
        "request_template": {
            "schema_version": 1,
            "dataset_role": "TRAIN",
            "identity": {
                "schema_version": 2,
                "profile_sha256": "A" * 64,
                "training_dataset_collection_sha256": "D" * 64,
                "admission_artifact_sha256s": ["B" * 64],
                "source_dataset_manifest_sha256s": ["C" * 64],
                "dataset_role": "TRAIN",
            },
            "training_dataset_collection": None,
            "observations": [],
            "constraints": {
                "max_mae_mm": 500,
                "max_abs_error_mm": 1500,
            },
            "j58_config": {
                "pw_limit_bins": 2,
                "pw_class_bins": 4,
                "require_complete_routes": True,
            },
        },
        "release_eligible": False,
    }


def run_distance_model_training(request: Mapping[str, Any]) -> dict[str, Any]:
    try:
        request = require_mapping("request", request)
        require_int("schema_version", request.get("schema_version", 1), minimum=1, maximum=1)
        identity = parse_collection_bound_training_identity(request)
        observations = tuple(
            _observation(index, raw)
            for index, raw in enumerate(
                require_sequence("observations", request.get("observations"), minimum=6)
            )
        )
        products = {item.product_mode for item in observations}
        if len(products) != 1:
            raise TrainingDataError("一次训练请求只能绑定一个产品 Profile")
        product = next(iter(products))
        if product is ProductMode.FREQUENCY_TUNED:
            deltas, metrics, blockers = _train_i2(observations, request)
        else:
            deltas, metrics, blockers = _train_j58(observations, request)
        artifact = TrainingDeltaArtifact(
            domain_id="distance-model",
            delta_kind="NORMAL_AND_SATURATED_MODEL_DELTA",
            identity=identity,
            parameter_blocks=(),
            model_deltas=deltas,
            metrics=metrics,
            runtime_compatible=not blockers,
            runtime_blockers=blockers,
        )
        return artifact.as_workbench_payload()
    except Exception as exc:
        return {
            "success": False,
            "status": "TRAINING_BLOCKED",
            "domain_id": "distance-model",
            "blockers": [{"code": "DISTANCE_MODEL_TRAINING_FAILED", "detail": str(exc)}],
            "release_eligible": False,
            "device_connected": False,
            "production_database_written": False,
            "flash_written": False,
        }


__all__ = [
    "DISTANCE_MODEL_TRAINING_SCHEMA_VERSION",
    "DistanceObservation",
    "read_distance_model_training_contract",
    "run_distance_model_training",
]
