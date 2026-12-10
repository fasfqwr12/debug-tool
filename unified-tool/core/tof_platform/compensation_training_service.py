"""基础距离模型之后的温度、电压与残差补偿确定性训练服务。

训练器按完整模型路由分别拟合 residual_mm = intercept + temperature + voltage。
基础模型 ID、版本、产品、阶段和信号类在整个训练过程中保持冻结，任何身份漂移
都会整体拒绝。所有路由残差严格为零时生成公共 C 已支持的显式直通 PTC1；
存在非零温压项时生成版本化线性候选，并明确报告公共 C 运行时扩展缺口。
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
    fraction_manifest,
    regression_metrics,
    require_int,
    require_mapping,
    require_sequence,
    require_text,
    solve_exact_least_squares,
)
from .training_dataset_collection import parse_collection_bound_training_identity


COMPENSATION_TRAINING_SCHEMA_VERSION = 1


@dataclass(frozen=True, slots=True)
class CompensationObservation:
    """一个冻结基础模型输出及其环境现场量和真值残差。"""

    product_mode: ProductMode
    stage_id: StageId
    signal_class: SignalClass
    feature_schema_version: int
    base_model_id: int
    base_model_version: int
    base_distance_mm: int
    truth_mm: int
    temperature_millic: int
    voltage_mv: int

    @property
    def residual_mm(self) -> int:
        return self.truth_mm - self.base_distance_mm

    @property
    def route_key(self) -> tuple[int, int, int, int, int, int]:
        return (
            int(self.product_mode),
            int(self.stage_id),
            int(self.signal_class),
            self.feature_schema_version,
            self.base_model_id,
            self.base_model_version,
        )


def _enum_value(name: str, value: Any, enum_type: type) -> Any:
    """只接受稳定枚举名或整数，不按产品名称做模糊推断。"""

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


def _observation(index: int, raw: Any) -> CompensationObservation:
    """解析一条补偿观测；温度、电压与模型身份均禁止缺省。"""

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
            f"observations[{index}] 饱和不可算没有基础距离，不能训练补偿"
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
    return CompensationObservation(
        product_mode=product,
        stage_id=stage,
        signal_class=signal,
        feature_schema_version=feature_schema,
        base_model_id=require_int(
            f"observations[{index}].base_model_id",
            item.get("base_model_id"),
            minimum=1,
            maximum=0xFFFFFFFF,
        ),
        base_model_version=require_int(
            f"observations[{index}].base_model_version",
            item.get("base_model_version"),
            minimum=1,
            maximum=0xFFFFFFFF,
        ),
        base_distance_mm=require_int(
            f"observations[{index}].base_distance_mm",
            item.get("base_distance_mm"),
            minimum=-0x80000000,
            maximum=0x7FFFFFFF,
        ),
        truth_mm=require_int(
            f"observations[{index}].truth_mm",
            item.get("truth_mm"),
            minimum=0,
            maximum=10_000_000,
        ),
        temperature_millic=require_int(
            f"observations[{index}].temperature_millic",
            item.get("temperature_millic"),
            minimum=-100_000,
            maximum=200_000,
        ),
        voltage_mv=require_int(
            f"observations[{index}].voltage_mv",
            item.get("voltage_mv"),
            minimum=1,
            maximum=1_000_000,
        ),
    )


def _median_lower(values: tuple[int, ...]) -> int:
    """选取下中位数作为确定参考点，避免偶数样本引入半单位。"""

    ordered = sorted(values)
    return ordered[(len(ordered) - 1) // 2]


def _round_fraction(value: Fraction) -> int:
    """确定性最近整数，半单位远离零。"""

    sign = -1 if value < 0 else 1
    magnitude = abs(value)
    quotient, remainder = divmod(magnitude.numerator, magnitude.denominator)
    if remainder * 2 >= magnitude.denominator:
        quotient += 1
    return sign * quotient


def _predict_mm(
    row: CompensationObservation,
    reference_temperature_millic: int,
    reference_voltage_mv: int,
    coefficients: tuple[Fraction, Fraction, Fraction],
) -> int:
    """按候选精确公式计算补偿后毫米值，最终出口只取整一次。"""

    intercept, temperature_coefficient, voltage_coefficient = coefficients
    correction = (
        intercept
        + temperature_coefficient
        * (row.temperature_millic - reference_temperature_millic)
        + voltage_coefficient * (row.voltage_mv - reference_voltage_mv)
    )
    return row.base_distance_mm + _round_fraction(correction)


def _train_route(
    rows: tuple[CompensationObservation, ...],
    constraints: Mapping[str, Any],
) -> tuple[Mapping[str, Any], Mapping[str, Any], bool]:
    """拟合一条完整模型路由，温度或电压无跨度时明确拒绝。"""

    if len(rows) < 3:
        raise TrainingDataError("每条补偿路由至少需要三条观测")
    temperatures = tuple(item.temperature_millic for item in rows)
    voltages = tuple(item.voltage_mv for item in rows)
    if min(temperatures) == max(temperatures):
        raise TrainingDataError("补偿训练缺少温度跨度")
    if min(voltages) == max(voltages):
        raise TrainingDataError("补偿训练缺少电压跨度")
    reference_temperature = _median_lower(temperatures)
    reference_voltage = _median_lower(voltages)
    matrix = [
        (
            1,
            item.temperature_millic - reference_temperature,
            item.voltage_mv - reference_voltage,
        )
        for item in rows
    ]
    coefficients = solve_exact_least_squares(
        matrix, [item.residual_mm for item in rows]
    )
    predicted = [
        _predict_mm(
            item,
            reference_temperature,
            reference_voltage,
            coefficients,
        )
        for item in rows
    ]
    metrics = dict(regression_metrics([item.truth_mm for item in rows], predicted))
    metrics.update(
        {
            "temperature_min_millic": min(temperatures),
            "temperature_max_millic": max(temperatures),
            "voltage_min_mv": min(voltages),
            "voltage_max_mv": max(voltages),
            "reference_temperature_millic": reference_temperature,
            "reference_voltage_mv": reference_voltage,
        }
    )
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
        raise TrainingDataError("补偿候选未满足误差硬约束")
    first = rows[0]
    route = MappingProxyType(
        {
            "product_mode": int(first.product_mode),
            "stage_id": int(first.stage_id),
            "signal_class": int(first.signal_class),
            "feature_schema_version": first.feature_schema_version,
            "base_model_id": first.base_model_id,
            "base_model_version": first.base_model_version,
            "reference_temperature_millic": reference_temperature,
            "reference_voltage_mv": reference_voltage,
            "intercept_mm": fraction_manifest(coefficients[0]),
            "temperature_mm_per_millic": fraction_manifest(coefficients[1]),
            "voltage_mm_per_mv": fraction_manifest(coefficients[2]),
            "temperature_min_millic": min(temperatures),
            "temperature_max_millic": max(temperatures),
            "voltage_min_mv": min(voltages),
            "voltage_max_mv": max(voltages),
        }
    )
    zero_correction = all(value == 0 for value in coefficients)
    return route, MappingProxyType(metrics), zero_correction


def _passthrough_block(
    product_mode: ProductMode,
    routes: tuple[Mapping[str, Any], ...],
) -> CanonicalBlock:
    """为全零残差生成现有 PTC1，可直接进入当前公共 C。"""

    model_ids = {int(route["base_model_id"]) for route in routes}
    model_versions = {int(route["base_model_version"]) for route in routes}
    if len(model_ids) != 1 or len(model_versions) != 1:
        raise TrainingDataError("PTC1 要求全部白名单路由共享基础模型 ID 和版本")
    signal_mask = 0
    whitelist = []
    for route in routes:
        signal_class = int(route["signal_class"])
        signal_mask |= 1 << signal_class
        whitelist.append(
            {
                "product_mode": int(product_mode),
                "stage_id": int(route["stage_id"]),
                "signal_class": signal_class,
                "base_model_id": int(route["base_model_id"]),
                "base_model_version": int(route["base_model_version"]),
                "feature_schema_version": int(route["feature_schema_version"]),
            }
        )
    return CanonicalBlock(
        section_id="COMPENSATION",
        schema_version=1,
        payload={
            "algorithm_id": abi12.TOF_COMPENSATION_ALGORITHM_EXPLICIT_PASSTHROUGH_V1,
            "algorithm_version": abi12.TOF_EXPLICIT_PASSTHROUGH_ALGORITHM_VERSION,
            "product_mode": int(product_mode),
            "base_model_id": next(iter(model_ids)),
            "base_model_version": next(iter(model_versions)),
            "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
            "allowed_signal_class_mask": signal_mask,
            "model_whitelist": tuple(
                sorted(
                    whitelist,
                    key=lambda item: (
                        item["stage_id"], item["signal_class"], item["base_model_id"]
                    ),
                )
            ),
        },
    )


def read_compensation_training_contract() -> dict[str, Any]:
    """返回上位机温压矩阵所需字段和候选请求模板。"""

    return {
        "schema_version": COMPENSATION_TRAINING_SCHEMA_VERSION,
        "domain_id": "compensation",
        "formula": "residual_mm = intercept + k_temperature*dT_millic + k_voltage*dV_mv",
        "required_observation_fields": [
            "product_mode",
            "stage_id",
            "signal_class",
            "feature_schema_version",
            "base_model_id",
            "base_model_version",
            "base_distance_mm",
            "truth_mm",
            "temperature_millic",
            "voltage_mv",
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
            "constraints": {"max_mae_mm": 300, "max_abs_error_mm": 1000},
        },
        "release_eligible": False,
    }


def run_compensation_training(request: Mapping[str, Any]) -> dict[str, Any]:
    """按模型路由拟合补偿并生成 PTC1 或线性候选 Delta。"""

    try:
        request = require_mapping("request", request)
        require_int(
            "schema_version", request.get("schema_version", 1), minimum=1, maximum=1
        )
        identity = parse_collection_bound_training_identity(request)
        observations = tuple(
            _observation(index, raw)
            for index, raw in enumerate(
                require_sequence(
                    "observations", request.get("observations"), minimum=3
                )
            )
        )
        products = {item.product_mode for item in observations}
        if len(products) != 1:
            raise TrainingDataError("一次补偿训练只能绑定一个产品 Profile")
        constraints = require_mapping("constraints", request.get("constraints", {}))
        grouped: dict[tuple[int, int, int, int, int, int], list[CompensationObservation]] = {}
        for item in observations:
            grouped.setdefault(item.route_key, []).append(item)
        routes = []
        metrics: dict[str, Any] = {}
        all_zero = True
        for key in sorted(grouped):
            selected = tuple(grouped[key])
            route, route_metrics, zero_correction = _train_route(
                selected, constraints
            )
            routes.append(route)
            route_name = (
                f"{ProductMode(key[0]).name}:{StageId(key[1]).name}:"
                f"{SignalClass(key[2]).name}:M{key[4]}V{key[5]}"
            )
            metrics[route_name] = route_metrics
            all_zero = all_zero and zero_correction
        product = next(iter(products))
        if all_zero:
            block = _passthrough_block(product, tuple(routes))
            runtime_compatible = True
            blockers: tuple[str, ...] = ()
        else:
            block = CanonicalBlock(
                section_id="COMPENSATION_LINEAR_TV_V1",
                schema_version=1,
                payload={
                    "algorithm_id": 3,
                    "algorithm_version": 1,
                    "product_mode": int(product),
                    "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
                    "routes": tuple(routes),
                },
            )
            runtime_compatible = False
            blockers = ("PUBLIC_C_LINEAR_TEMPERATURE_VOLTAGE_COMPENSATION_MISSING",)
        artifact = TrainingDeltaArtifact(
            domain_id="compensation",
            delta_kind="COMPENSATION_DELTA",
            identity=identity,
            parameter_blocks=(block,),
            model_deltas=(),
            metrics=MappingProxyType(metrics),
            runtime_compatible=runtime_compatible,
            runtime_blockers=blockers,
        )
        return artifact.as_workbench_payload()
    except Exception as exc:
        return {
            "success": False,
            "status": "TRAINING_BLOCKED",
            "domain_id": "compensation",
            "blockers": [
                {"code": "COMPENSATION_TRAINING_FAILED", "detail": str(exc)}
            ],
            "release_eligible": False,
            "device_connected": False,
            "production_database_written": False,
            "flash_written": False,
        }


__all__ = [
    "COMPENSATION_TRAINING_SCHEMA_VERSION",
    "CompensationObservation",
    "read_compensation_training_contract",
    "run_compensation_training",
]
