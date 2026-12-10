"""外部弹道板兼容拟合与回归评估。

本模块只读取已经建立好的三方闭环缓存，用外部弹道板结果作为“兼容目标”
评估几种低资源、可移植的修正方式。它不会访问 BLE、W515、N32 或外部
弹道板，也不会修改 physics_core。

注意边界：这里拟合的是购买外板的黑盒行为，不声明它等于实弹真值；
RK4 与本地 C 仍作为对照输入保留在结果表里，方便继续裁决。
"""
from __future__ import annotations

import copy
import ctypes
import hashlib
import json
import math
import os
import re
import shutil
import time
import zlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from core import ballistics_adjudication

MODEL_ID = "external_board_fit_eval_v1"
MODEL_VERSION = 1
EXTERNAL_COMPAT_PROFILE_VERSION = 1
EXTERNAL_COMPAT_CANDIDATE = "residual_range_lut"
EXTERNAL_COMPAT_PROFILE_PREFIX = "external_board_compat_v1_"
_PROFILE_ID_RE = re.compile(r"^external_board_compat_v1_[0-9a-f]{16}$")
_ROOT_DIR = Path(__file__).resolve().parents[1]
_EXPORT_ROOT = _ROOT_DIR / "data" / "ballistics_external_compat" / "exports"


def _readonly(**values: Any) -> dict[str, Any]:
    """给所有返回值补上只读和零设备 I/O 契约。"""
    result = dict(values)
    result["cache_only"] = True
    result["device_io_performed"] = False
    return result


def _finite(value: Any) -> float | None:
    """只接受有限数值，避免坏缓存污染拟合。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _metric(values: Iterable[float]) -> dict[str, float | None]:
    """计算一组误差的均值、95 分位和最大值。"""
    items = sorted(float(item) for item in values if math.isfinite(float(item)))
    if not items:
        return {"mean": None, "p95": None, "max": None}
    index = min(len(items) - 1, int(math.ceil(len(items) * 0.95)) - 1)
    return {"mean": sum(items) / len(items), "p95": items[index], "max": items[-1]}


def _round_key(value: Any, digits: int = 4) -> float:
    """把缓存浮点量规范成可稳定分组的键。"""
    number = _finite(value)
    return round(number if number is not None else 0.0, digits)


def _safe_div(numerator: float, denominator: float) -> float | None:
    """小工具：避免仿射拟合出现除零。"""
    if abs(denominator) < 1e-12:
        return None
    return numerator / denominator


@dataclass(frozen=True)
class FitSample:
    """一条外板/本地 C/RK4 已对齐的拟合样本。"""

    case_id: int
    tx_sha256: str
    model: str
    range_m: float
    angle_deg: float
    head_wind_ms: float
    cross_wind_ms: float
    external_h: float
    external_v: float
    local_h: float
    local_v: float
    rk4_h: float | None
    rk4_v: float | None
    wire_input: dict[str, Any]

    @property
    def residual_h(self) -> float:
        """外板目标相对当前 C 的水平残差。"""
        return self.external_h - self.local_h

    @property
    def residual_v(self) -> float:
        """外板目标相对当前 C 的垂直残差。"""
        return self.external_v - self.local_v

    @property
    def context_key(self) -> tuple[str, float, float, float]:
        """模型、倾角、纵风、横风组成的扰动上下文键。"""
        return (self.model, _round_key(self.angle_deg), _round_key(self.head_wind_ms), _round_key(self.cross_wind_ms))


PredictionFn = Callable[[FitSample], tuple[float, float, list[str]]]


def _extract_samples(path: str | None = None) -> tuple[list[FitSample], dict[str, Any]]:
    """从裁决缓存抽取统一落点字段，固定右/上为正。"""
    result = ballistics_adjudication.list_cases(limit=2000, path=path)
    if not result.get("success"):
        raise RuntimeError(str(result.get("error") or "裁决缓存读取失败"))
    samples: list[FitSample] = []
    skipped: list[dict[str, Any]] = []
    for row in result.get("rows") or []:
        impact = row.get("impact_offset_mm") if isinstance(row, Mapping) else {}
        external = impact.get("external_board") if isinstance(impact, Mapping) else {}
        local = impact.get("local_c") if isinstance(impact, Mapping) else {}
        rk4 = impact.get("rk4_reference") if isinstance(impact, Mapping) else {}
        values = {
            "external_h": _finite((external or {}).get("h")),
            "external_v": _finite((external or {}).get("v")),
            "local_h": _finite((local or {}).get("h")),
            "local_v": _finite((local or {}).get("v")),
            "range_m": _finite(row.get("range_m")),
        }
        if any(value is None for value in values.values()) or not row.get("adjudication_available"):
            skipped.append({"case_id": row.get("case_id"), "reason": "外板/本地C/射程字段不完整"})
            continue
        samples.append(FitSample(
            case_id=int(row.get("case_id")),
            tx_sha256=str(row.get("tx_sha256") or ""),
            model=str(row.get("model") or "UNKNOWN").upper(),
            range_m=float(values["range_m"]),
            angle_deg=float(_finite(row.get("angle_deg")) or 0.0),
            head_wind_ms=float(_finite(row.get("head_wind_ms")) or 0.0),
            cross_wind_ms=float(_finite(row.get("cross_wind_ms")) or 0.0),
            external_h=float(values["external_h"]),
            external_v=float(values["external_v"]),
            local_h=float(values["local_h"]),
            local_v=float(values["local_v"]),
            rk4_h=_finite((rk4 or {}).get("h")),
            rk4_v=_finite((rk4 or {}).get("v")),
            wire_input=copy.deepcopy(row.get("wire_input") or {}),
        ))
    meta = {
        "source_total": result.get("total"),
        "skipped": skipped,
        "reference_method": result.get("reference_method"),
        "contracts": result.get("contracts") or {},
        "coordinate_contract": {
            "comparison_semantics": "impact_offset_mm",
            "horizontal_positive": "right",
            "vertical_positive": "up",
        },
    }
    return samples, meta


def _mean_pair(samples: Iterable[FitSample]) -> tuple[float, float] | None:
    """计算样本残差均值。"""
    items = list(samples)
    if not items:
        return None
    return (sum(item.residual_h for item in items) / len(items), sum(item.residual_v for item in items) / len(items))


def _group_by_model(samples: Iterable[FitSample]) -> dict[str, list[FitSample]]:
    """按 G1/G7 等模型分组。"""
    groups: dict[str, list[FitSample]] = {}
    for sample in samples:
        groups.setdefault(sample.model, []).append(sample)
    return groups


def _avg_by_range(samples: Iterable[FitSample]) -> dict[str, list[tuple[float, float, float, int]]]:
    """每个模型按射程聚合残差点，返回 range/h/v/count。"""
    buckets: dict[tuple[str, float], list[FitSample]] = {}
    for sample in samples:
        buckets.setdefault((sample.model, sample.range_m), []).append(sample)
    by_model: dict[str, list[tuple[float, float, float, int]]] = {}
    for (model, distance), rows in buckets.items():
        pair = _mean_pair(rows)
        if pair is None:
            continue
        by_model.setdefault(model, []).append((distance, pair[0], pair[1], len(rows)))
    for points in by_model.values():
        points.sort(key=lambda item: item[0])
    return by_model


def _linear(points: list[tuple[float, float]], x: float) -> tuple[float, bool]:
    """分段线性插值；点不足或越界时标记为外推。"""
    items = sorted((float(px), float(py)) for px, py in points)
    if not items:
        return 0.0, True
    if len(items) == 1:
        return items[0][1], True
    for index, (right_x, right_y) in enumerate(items):
        if math.isclose(x, right_x, rel_tol=0.0, abs_tol=1e-9):
            return right_y, False
        if index and x < right_x:
            left_x, left_y = items[index - 1]
            if math.isclose(left_x, right_x, rel_tol=0.0, abs_tol=1e-12):
                return right_y, True
            return left_y + (right_y - left_y) * (x - left_x) / (right_x - left_x), False
    left_x, left_y = items[-2] if x > items[-1][0] else items[0]
    right_x, right_y = items[-1] if x > items[-1][0] else items[1]
    if math.isclose(left_x, right_x, rel_tol=0.0, abs_tol=1e-12):
        return right_y, True
    return left_y + (right_y - left_y) * (x - left_x) / (right_x - left_x), True


def _make_local_raw(_train: list[FitSample]) -> PredictionFn:
    """不做拟合：当前本地 C 原始输出。"""
    def predict(sample: FitSample) -> tuple[float, float, list[str]]:
        return sample.local_h, sample.local_v, []
    return predict


def _make_group_mean(train: list[FitSample]) -> PredictionFn:
    """每个模型一个平均残差，资源最小但表达能力弱。"""
    model_means = {model: _mean_pair(rows) for model, rows in _group_by_model(train).items()}
    global_mean = _mean_pair(train) or (0.0, 0.0)

    def predict(sample: FitSample) -> tuple[float, float, list[str]]:
        residual = model_means.get(sample.model) or global_mean
        flags = [] if sample.model in model_means else ["model_mean_fallback_global"]
        return sample.local_h + residual[0], sample.local_v + residual[1], flags

    return predict


def _make_range_lut(train: list[FitSample]) -> PredictionFn:
    """按模型建立残差-射程 LUT，适合 C 端低资源落地。"""
    by_range = _avg_by_range(train)
    means = {model: _mean_pair(rows) for model, rows in _group_by_model(train).items()}
    global_mean = _mean_pair(train) or (0.0, 0.0)

    def predict(sample: FitSample) -> tuple[float, float, list[str]]:
        points = by_range.get(sample.model) or []
        flags: list[str] = []
        if len(points) >= 2:
            h, h_extra = _linear([(p[0], p[1]) for p in points], sample.range_m)
            v, v_extra = _linear([(p[0], p[2]) for p in points], sample.range_m)
            if h_extra or v_extra:
                flags.append("range_lut_extrapolated")
        else:
            residual = means.get(sample.model) or global_mean
            h, v = residual
            flags.append("range_lut_fallback_mean")
        return sample.local_h + h, sample.local_v + v, flags

    return predict


def _make_context_lut(train: list[FitSample]) -> PredictionFn:
    """优先按模型+倾角+风场上下文拟合残差，缺失时退回模型射程 LUT。"""
    by_context: dict[tuple[str, float, float, float], list[FitSample]] = {}
    for sample in train:
        by_context.setdefault(sample.context_key, []).append(sample)
    context_points = {key: _avg_by_range(rows).get(key[0], []) for key, rows in by_context.items()}
    range_predict = _make_range_lut(train)

    def predict(sample: FitSample) -> tuple[float, float, list[str]]:
        points = context_points.get(sample.context_key) or []
        if len(points) >= 2:
            h, h_extra = _linear([(p[0], p[1]) for p in points], sample.range_m)
            v, v_extra = _linear([(p[0], p[2]) for p in points], sample.range_m)
            flags = ["context_lut_extrapolated"] if h_extra or v_extra else []
            return sample.local_h + h, sample.local_v + v, flags
        h, v, flags = range_predict(sample)
        return h, v, ["context_lut_fallback_range"] + flags

    return predict


def _affine_coefficients(rows: list[tuple[float, float]]) -> tuple[float, float] | None:
    """闭式一元仿射拟合 y=a*x+b。"""
    if not rows:
        return None
    xs = [item[0] for item in rows]
    ys = [item[1] for item in rows]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    denom = sum((x - mean_x) ** 2 for x in xs)
    slope = _safe_div(sum((x - mean_x) * (y - mean_y) for x, y in rows), denom)
    if slope is None:
        return 1.0, mean_y - mean_x
    return slope, mean_y - slope * mean_x


def _make_affine(train: list[FitSample]) -> PredictionFn:
    """按模型分别拟合 H/V 仿射关系，主要用于诊断。"""
    grouped = _group_by_model(train)
    coeffs: dict[str, tuple[tuple[float, float], tuple[float, float]]] = {}
    for model, rows in grouped.items():
        h_coeff = _affine_coefficients([(row.local_h, row.external_h) for row in rows])
        v_coeff = _affine_coefficients([(row.local_v, row.external_v) for row in rows])
        if h_coeff and v_coeff:
            coeffs[model] = (h_coeff, v_coeff)
    global_h = _affine_coefficients([(row.local_h, row.external_h) for row in train]) or (1.0, 0.0)
    global_v = _affine_coefficients([(row.local_v, row.external_v) for row in train]) or (1.0, 0.0)

    def predict(sample: FitSample) -> tuple[float, float, list[str]]:
        h_coeff, v_coeff = coeffs.get(sample.model, (global_h, global_v))
        flags = [] if sample.model in coeffs else ["affine_fallback_global"]
        return h_coeff[0] * sample.local_h + h_coeff[1], v_coeff[0] * sample.local_v + v_coeff[1], flags

    return predict


CANDIDATES: dict[str, dict[str, Any]] = {
    "local_c_raw": {
        "label": "当前本地 C 原始输出",
        "factory": _make_local_raw,
        "complexity": "zero",
        "mcu_cost": "0B 表；只作为基线",
        "portable_c": True,
    },
    "residual_group_mean": {
        "label": "按模型平均残差",
        "factory": _make_group_mean,
        "complexity": "very_low",
        "mcu_cost": "每模型 H/V 两个常量",
        "portable_c": True,
    },
    "residual_range_lut": {
        "label": "按模型距离残差 LUT",
        "factory": _make_range_lut,
        "complexity": "low",
        "mcu_cost": "每模型若干 range/h/v 点，线性插值",
        "portable_c": True,
    },
    "residual_context_lut": {
        "label": "按倾角/风场上下文的残差 LUT",
        "factory": _make_context_lut,
        "complexity": "medium",
        "mcu_cost": "上下文键 + 小型 LUT；覆盖更强但表稍大",
        "portable_c": True,
    },
    "affine_by_model": {
        "label": "按模型仿射诊断",
        "factory": _make_affine,
        "complexity": "low",
        "mcu_cost": "每模型 H/V 的 a,b；适合诊断，不优先固化",
        "portable_c": True,
    },
}


def _evaluate_rows(samples: list[FitSample], predictor: PredictionFn, mode: str) -> list[dict[str, Any]]:
    """对一组样本执行预测并生成逐条误差行。"""
    rows: list[dict[str, Any]] = []
    for sample in samples:
        pred_h, pred_v, flags = predictor(sample)
        err_h = pred_h - sample.external_h
        err_v = pred_v - sample.external_v
        rk4_pred_h = None if sample.rk4_h is None else pred_h - sample.rk4_h
        rk4_pred_v = None if sample.rk4_v is None else pred_v - sample.rk4_v
        rows.append({
            "case_id": sample.case_id,
            "tx_sha256": sample.tx_sha256,
            "model": sample.model,
            "range_m": sample.range_m,
            "angle_deg": sample.angle_deg,
            "head_wind_ms": sample.head_wind_ms,
            "cross_wind_ms": sample.cross_wind_ms,
            "mode": mode,
            "impact_offset_mm": {
                "external_board": {"h": sample.external_h, "v": sample.external_v},
                "local_c": {"h": sample.local_h, "v": sample.local_v},
                "rk4_reference": {"h": sample.rk4_h, "v": sample.rk4_v},
                "prediction": {"h": pred_h, "v": pred_v},
            },
            # 兼容旧上位机字段；数值现已明确属于落点口径。
            "external_board_mm": {"h": sample.external_h, "v": sample.external_v},
            "local_c_mm": {"h": sample.local_h, "v": sample.local_v},
            "rk4_reference_mm": {"h": sample.rk4_h, "v": sample.rk4_v},
            "prediction_mm": {"h": pred_h, "v": pred_v},
            "legacy_mm_fields_semantics": "impact_offset_mm",
            "fit_error_mm": {
                "h": err_h,
                "v": err_v,
                "abs_h": abs(err_h),
                "abs_v": abs(err_v),
                "vector": math.hypot(err_h, err_v),
            },
            "prediction_vs_rk4_mm": None if rk4_pred_h is None or rk4_pred_v is None else {
                "h": rk4_pred_h,
                "v": rk4_pred_v,
                "vector": math.hypot(rk4_pred_h, rk4_pred_v),
            },
            "residual_external_minus_local_mm": {"h": sample.residual_h, "v": sample.residual_v},
            "coverage_flags": sorted(set(flags)),
            "wire_input": copy.deepcopy(sample.wire_input),
        })
    return rows


def _summarize_candidate(candidate_id: str, rows: list[dict[str, Any]], loocv_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """汇总候选模型训练误差与留一误差。"""
    info = CANDIDATES[candidate_id]
    train_vectors = [row["fit_error_mm"]["vector"] for row in rows]
    loocv_vectors = [row["fit_error_mm"]["vector"] for row in loocv_rows]
    train_abs_h = [row["fit_error_mm"]["abs_h"] for row in rows]
    train_abs_v = [row["fit_error_mm"]["abs_v"] for row in rows]
    loocv_abs_h = [row["fit_error_mm"]["abs_h"] for row in loocv_rows]
    loocv_abs_v = [row["fit_error_mm"]["abs_v"] for row in loocv_rows]
    return {
        "candidate_id": candidate_id,
        "label": info["label"],
        "complexity": info["complexity"],
        "mcu_cost": info["mcu_cost"],
        "portable_c": bool(info.get("portable_c")),
        "sample_count": len(rows),
        "train": {
            "vector_error_mm": _metric(train_vectors),
            "mean_abs_h_mm": _metric(train_abs_h)["mean"],
            "mean_abs_v_mm": _metric(train_abs_v)["mean"],
            "max_case_id": max(rows, key=lambda row: row["fit_error_mm"]["vector"])["case_id"] if rows else None,
        },
        "loocv": {
            "vector_error_mm": _metric(loocv_vectors),
            "mean_abs_h_mm": _metric(loocv_abs_h)["mean"],
            "mean_abs_v_mm": _metric(loocv_abs_v)["mean"],
            "max_case_id": max(loocv_rows, key=lambda row: row["fit_error_mm"]["vector"])["case_id"] if loocv_rows else None,
        },
        "flags": sorted({flag for row in loocv_rows for flag in row.get("coverage_flags", [])}),
    }


def _loocv(samples: list[FitSample], candidate_id: str) -> list[dict[str, Any]]:
    """留一验证：每条样本用其余 51 条训练后再预测。"""
    factory = CANDIDATES[candidate_id]["factory"]
    rows: list[dict[str, Any]] = []
    if len(samples) <= 1:
        return rows
    for index, sample in enumerate(samples):
        train = samples[:index] + samples[index + 1:]
        predictor = factory(train)
        rows.extend(_evaluate_rows([sample], predictor, "loocv"))
    return rows


def _best_candidate(summaries: list[dict[str, Any]]) -> dict[str, Any] | None:
    """按留一误差和资源复杂度选择当前推荐。"""
    order = {"zero": 0, "very_low": 1, "low": 2, "medium": 3, "high": 4}
    usable = [item for item in summaries if item["candidate_id"] != "local_c_raw" and item["loocv"]["vector_error_mm"]["mean"] is not None]
    if not usable:
        return None
    best = min(usable, key=lambda item: (
        float(item["loocv"]["vector_error_mm"]["mean"]),
        float(item["loocv"]["vector_error_mm"]["max"] or 1e18),
        order.get(str(item.get("complexity")), 99),
    ))
    baseline = next((item for item in summaries if item["candidate_id"] == "local_c_raw"), None)
    baseline_mean = None if baseline is None else baseline["loocv"]["vector_error_mm"]["mean"]
    best_mean = best["loocv"]["vector_error_mm"]["mean"]
    improvement = None if baseline_mean in (None, 0) or best_mean is None else (baseline_mean - best_mean) / baseline_mean * 100.0
    return {
        "candidate_id": best["candidate_id"],
        "label": best["label"],
        "reason": "优先按留一均值误差选择，同时约束 MCU 表规模和 C99 可移植性",
        "loocv_mean_vector_error_mm": best_mean,
        "loocv_max_vector_error_mm": best["loocv"]["vector_error_mm"]["max"],
        "improvement_vs_local_c_percent": improvement,
        "next_step": "若这个候选稳定，再导出为 external_board_compat_v1 的小型 C LUT；暂不改 physics_core。",
    }


def evaluate(options: Mapping[str, Any] | None = None, path: str | None = None) -> dict[str, Any]:
    """运行外部弹道板兼容拟合评估。

    options 支持 candidate、model 和 max_rows，用于页面筛选；默认全量 52 条。
    """
    try:
        cfg = dict(options or {})
        samples, meta = _extract_samples(path=path)
        model_filter = str(cfg.get("model") or "ALL").upper()
        if model_filter and model_filter != "ALL":
            samples = [sample for sample in samples if sample.model == model_filter]
        if not samples:
            return _readonly(success=False, model_id=MODEL_ID, model_version=MODEL_VERSION, error="没有可用于拟合的外部弹道板样本", rows=[])
        wanted = str(cfg.get("candidate") or "ALL")
        candidate_ids = list(CANDIDATES) if wanted.upper() == "ALL" else [wanted]
        candidate_ids = [name for name in candidate_ids if name in CANDIDATES]
        if not candidate_ids:
            return _readonly(success=False, model_id=MODEL_ID, model_version=MODEL_VERSION, error="候选模型不存在", rows=[])

        summaries: list[dict[str, Any]] = []
        all_rows: dict[str, list[dict[str, Any]]] = {}
        for candidate_id in candidate_ids:
            predictor = CANDIDATES[candidate_id]["factory"](samples)
            train_rows = _evaluate_rows(samples, predictor, "train")
            loocv_rows = _loocv(samples, candidate_id)
            summaries.append(_summarize_candidate(candidate_id, train_rows, loocv_rows))
            all_rows[candidate_id] = train_rows

        preferred = _best_candidate(summaries)
        selected = str(cfg.get("rows_candidate") or (preferred or {}).get("candidate_id") or candidate_ids[0])
        rows = all_rows.get(selected) or all_rows[candidate_ids[0]]
        max_rows = int(cfg.get("max_rows") or 300)
        rows = rows[:max(1, min(max_rows, 2000))]
        by_model = {
            model: {
                "sample_count": len(items),
                "range_min_m": min(item.range_m for item in items),
                "range_max_m": max(item.range_m for item in items),
                "contexts": len({item.context_key for item in items}),
            }
            for model, items in _group_by_model(samples).items()
        }
        return _readonly(
            success=True,
            model_id=MODEL_ID,
            model_version=MODEL_VERSION,
            sample_count=len(samples),
            source_total=meta.get("source_total"),
            database_reference_method=meta.get("reference_method"),
            candidate_summaries=summaries,
            recommended=preferred,
            selected_rows_candidate=selected,
            rows=rows,
            by_model=by_model,
            skipped=meta.get("skipped", []),
            contracts={
                "source": "只读三方闭环缓存；不触发 BLE/W515/N32/外板",
                "target": "外部弹道板黑盒兼容目标，不等于实弹真值",
                "core_boundary": "physics_core 不按外板拟合结果改写；兼容层应独立命名",
                "validation": "同时返回训练误差和 LOOCV 留一误差，防止只背缓存",
                "c_porting": "推荐候选必须能转成 C99 小表或常量，无动态内存",
            },
        )
    except Exception as exc:
        return _readonly(success=False, model_id=MODEL_ID, model_version=MODEL_VERSION, error=str(exc), rows=[])


def summary(options: Mapping[str, Any] | None = None, path: str | None = None) -> dict[str, Any]:
    """API 友好的摘要入口。"""
    result = evaluate(options=options, path=path)
    if not result.get("success"):
        return result
    return _readonly(
        success=True,
        model_id=result["model_id"],
        model_version=result["model_version"],
        sample_count=result["sample_count"],
        source_total=result.get("source_total"),
        candidate_summaries=copy.deepcopy(result["candidate_summaries"]),
        recommended=copy.deepcopy(result.get("recommended")),
        by_model=copy.deepcopy(result.get("by_model")),
        contracts=copy.deepcopy(result.get("contracts")),
    )


# ---------------------------------------------------------------------------
# 外部板兼容 profile 的受控导出、验证与同步。
#
# 这里故意不把 profile 写进 physics_core：购买外板只是兼容目标，物理主入口仍
# 由 ballistics_core_solve() 独立维护。导出/验证只有本地文件和桌面 DLL I/O，
# 不会访问 BLE、W515、N32、UART 或外部弹道板。
# ---------------------------------------------------------------------------


def _workspace_result(workspace_write_performed: bool = True, **values: Any) -> dict[str, Any]:
    """标记本地制品写入，同时明确没有任何真实设备 I/O。"""
    result = dict(values)
    result["cache_only"] = True
    result["device_io_performed"] = False
    result["workspace_write_performed"] = bool(workspace_write_performed)
    return result


def _canonical_json(value: Any) -> str:
    """生成稳定的 UTF-8 JSON，供 profile ID、CRC 和数据源哈希共同使用。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_bytes(value: bytes) -> str:
    """返回字节内容 SHA-256，统一避免文本编码差异。"""
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str | None:
    """读取本地文件指纹；缺失时返回 None，供受控同步门禁判断。"""
    try:
        return _sha256_bytes(path.read_bytes())
    except OSError:
        return None


def _round_i32(value: float) -> int:
    """与 C 的 ballistics_math_round_i32 相同：半值向远离零方向舍入。"""
    return int(math.floor(value + 0.5)) if value >= 0.0 else int(math.ceil(value - 0.5))


def _utc_stamp() -> str:
    """生成文件名安全的 UTC 时间戳；仅用于验证报告和可恢复备份名称。"""
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")


def _atomic_write_text(path: Path, text: str) -> None:
    """原子写入文本，避免导出或同步中断留下半份 C profile。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8", newline="\n")
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _atomic_copy(source: Path, target: Path) -> None:
    """原子复制已验证 C profile；只供确认后的 SDK 同步调用。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        shutil.copyfile(source, temporary)
        os.replace(temporary, target)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _profile_training_rows(samples: list[FitSample]) -> list[dict[str, Any]]:
    """提取与 profile 行为有关的稳定训练来源摘要，避免只凭文件名追溯。"""
    rows: list[dict[str, Any]] = []
    for sample in sorted(samples, key=lambda item: (item.model, item.range_m, item.case_id, item.tx_sha256)):
        rows.append({
            "case_id": sample.case_id,
            "tx_sha256": sample.tx_sha256,
            "model": sample.model,
            "range_m": _round_key(sample.range_m, 6),
            "angle_deg": _round_key(sample.angle_deg, 6),
            "head_wind_ms": _round_key(sample.head_wind_ms, 6),
            "cross_wind_ms": _round_key(sample.cross_wind_ms, 6),
            "external_h_mm": _round_key(sample.external_h, 6),
            "external_v_mm": _round_key(sample.external_v, 6),
            "local_h_mm": _round_key(sample.local_h, 6),
            "local_v_mm": _round_key(sample.local_v, 6),
        })
    return rows


def _profile_points(samples: list[FitSample]) -> dict[str, list[dict[str, int]]]:
    """把落点残差转换为旧 C ABI 可叠加的瞄准修正残差。

    拟合空间为外板落点减本地落点；兼容 C 入口仍输出瞄准修正，
    两者互为相反数，因此写入 C 表时必须逐轴取负。
    """
    averaged = _avg_by_range(samples)
    result: dict[str, list[dict[str, int]]] = {}
    for model in ("G1", "G7"):
        rows = averaged.get(model) or []
        if len(rows) < 2:
            raise RuntimeError(f"{model} 有效距离锚点不足，拒绝生成兼容 profile")
        points: list[dict[str, int]] = []
        previous_range: int | None = None
        for range_m, residual_h, residual_v, _count in rows:
            distance = _round_i32(float(range_m))
            if not math.isclose(float(distance), float(range_m), rel_tol=0.0, abs_tol=1e-6):
                raise RuntimeError(f"{model} 距离锚点不是整米：{range_m}")
            if previous_range is not None and distance <= previous_range:
                raise RuntimeError(f"{model} 距离锚点未严格递增：{distance}")
            points.append({
                "range_m": distance,
                "residual_h_mm": _round_i32(-float(residual_h)),
                "residual_v_mm": _round_i32(-float(residual_v)),
            })
            previous_range = distance
        result[model] = points
    return result


def _build_profile_payload(samples: list[FitSample], base_sdk_source_sha256: str) -> dict[str, Any]:
    """建立 C profile 的规范内容、训练数据指纹和稳定 profile ID。"""
    training_rows = _profile_training_rows(samples)
    training_sha = _sha256_bytes(_canonical_json(training_rows).encode("utf-8"))
    points = _profile_points(samples)
    payload = {
        "schema": "external_board_compat_profile_v1",
        "candidate_id": EXTERNAL_COMPAT_CANDIDATE,
        "profile_version": EXTERNAL_COMPAT_PROFILE_VERSION,
        # profile ID 同时绑定训练表与固定 SDK 基线；核心代码变化后必须重新导出/验证。
        "base_sdk_source_sha256": base_sdk_source_sha256,
        "training_sample_count": len(samples),
        "training_data_sha256": training_sha,
        "points": points,
        "coverage": {
            model: {"range_min_m": rows[0]["range_m"], "range_max_m": rows[-1]["range_m"], "point_count": len(rows)}
            for model, rows in points.items()
        },
    }
    encoded = _canonical_json(payload).encode("utf-8")
    content_sha = _sha256_bytes(encoded)
    return {
        **payload,
        "profile_id": f"{EXTERNAL_COMPAT_PROFILE_PREFIX}{content_sha[:16]}",
        "profile_crc32": zlib.crc32(encoded) & 0xFFFFFFFF,
        "profile_content_sha256": content_sha,
    }


def _render_profile_c(profile: Mapping[str, Any]) -> str:
    """渲染无动态内存、无文件 I/O 的可移植 C99 profile 源文件。"""
    profile_id = str(profile["profile_id"])
    if not _PROFILE_ID_RE.fullmatch(profile_id):
        raise RuntimeError("profile ID 非法，拒绝渲染 C 文件")
    points_by_model = profile.get("points") if isinstance(profile.get("points"), Mapping) else {}
    lines = [
        "/*",
        " * 自动生成的外部弹道板兼容 profile。",
        " *",
        " * 训练目标是复现已缓存的购买外板输出，不代表实弹真值；基础物理入口",
        " * ballistics_core_solve() 不会调用本文件。仅 ballistics_external_compat_solve()",
        " * 在调用方明确选择时读取此表。请勿手工编辑，修改后必须重新导出并验证。",
        " */",
        "#include \"ballistics_internal.h\"",
        "",
    ]
    for model in ("G1", "G7"):
        points = list(points_by_model.get(model) or [])
        if len(points) < 2:
            raise RuntimeError(f"{model} profile 点数不足")
        symbol = f"g_external_board_compat_{model.lower()}_points"
        lines.append(f"static const ballistics_external_compat_point_t {symbol}[] = {{")
        for point in points:
            lines.append(
                "    { %d, %d, %d }," % (
                    int(point["range_m"]), int(point["residual_h_mm"]), int(point["residual_v_mm"])
                )
            )
        lines.extend(["};", ""])
    lines.extend([
        "/* 兼容 profile 元数据由导出器按量化表内容计算，供上位机和固件日志核对。 */",
        "const ballistics_external_compat_profile_t g_ballistics_external_compat_profile = {",
        f"    \"{profile_id}\",",
        f"    {int(profile['profile_version'])},",
        f"    0x{int(profile['profile_crc32']):08X}U,",
        "    1,",
        "    g_external_board_compat_g1_points,",
        f"    {len(points_by_model['G1'])},",
        "    g_external_board_compat_g7_points,",
        f"    {len(points_by_model['G7'])}",
        "};",
        "",
    ])
    return "\n".join(lines)


def _candidate_summary(result: Mapping[str, Any], candidate_id: str) -> dict[str, Any]:
    """从评估结果中取唯一候选摘要，导出时拒绝模糊或缺失状态。"""
    for item in result.get("candidate_summaries") or []:
        if isinstance(item, Mapping) and item.get("candidate_id") == candidate_id:
            return copy.deepcopy(dict(item))
    raise RuntimeError(f"没有找到候选：{candidate_id}")


def _export_directory(profile_id: str, export_root: Path | None = None) -> Path:
    """返回受控 profile 目录；ID 先校验，避免 API 参数构成路径穿越。"""
    if not _PROFILE_ID_RE.fullmatch(profile_id):
        raise RuntimeError("profile_id 格式非法")
    root = (export_root or _EXPORT_ROOT).resolve()
    directory = (root / profile_id).resolve()
    if directory.parent != root:
        raise RuntimeError("profile 导出目录不在允许根目录内")
    return directory


def export_profile(
    options: Mapping[str, Any] | None = None,
    path: str | None = None,
    export_root: Path | None = None,
) -> dict[str, Any]:
    """从完整 52 条缓存导出不可变的 C profile 包，绝不替换 SDK 目标文件。"""
    try:
        cfg = dict(options or {})
        requested_candidate = str(cfg.get("candidate") or EXTERNAL_COMPAT_CANDIDATE)
        requested_model = str(cfg.get("model") or "ALL").upper()
        if requested_candidate != EXTERNAL_COMPAT_CANDIDATE:
            return _workspace_result(
                success=False,
                error="当前 C profile 只支持 residual_range_lut；上下文/仿射候选暂不允许静默降级导出",
                sdk_sync_performed=False,
            )
        if requested_model != "ALL":
            return _workspace_result(
                success=False,
                error="C profile 必须同时包含 G1 和 G7 的完整缓存，不能只导出单模型",
                sdk_sync_performed=False,
            )

        samples, source_meta = _extract_samples(path=path)
        if len(samples) < 2 or {sample.model for sample in samples} != {"G1", "G7"}:
            return _workspace_result(success=False, error="训练缓存未同时覆盖 G1/G7，拒绝导出", sdk_sync_performed=False)
        from core import ballistics_runner as runner

        base_sdk_source_sha256 = runner.ballistics_compat_base_source_hash()
        if not base_sdk_source_sha256:
            raise RuntimeError("无法读取基础 SDK 源码哈希")
        profile = _build_profile_payload(samples, base_sdk_source_sha256)
        evaluation = evaluate({"candidate": "ALL", "max_rows": 1}, path=path)
        if not evaluation.get("success"):
            raise RuntimeError(str(evaluation.get("error") or "拟合评估失败"))
        candidate = _candidate_summary(evaluation, EXTERNAL_COMPAT_CANDIDATE)
        directory = _export_directory(str(profile["profile_id"]), export_root)
        c_path = directory / "ballistics_external_compat_profile.c"
        manifest_path = directory / "manifest.json"
        c_text = _render_profile_c(profile)
        c_sha = _sha256_bytes(c_text.encode("utf-8"))

        # 同一 profile ID 代表相同量化内容；若同名文件内容不同，宁可报错也不覆盖。
        if c_path.exists() and _sha256_file(c_path) != c_sha:
            return _workspace_result(success=False, error="同一 profile ID 的 C 文件哈希冲突，拒绝覆盖", sdk_sync_performed=False)

        manifest = {
            "schema": "external_board_compat_export_manifest_v1",
            "profile": profile,
            "candidate_summary": candidate,
            "source": {
                "adjudication_source_total": source_meta.get("source_total"),
                "training_sample_count": len(samples),
                "training_data_sha256": profile["training_data_sha256"],
                "base_sdk_source_sha256": base_sdk_source_sha256,
                "base_sdk_sources": runner.ballistics_source_manifest(runner.BALLISTICS_COMPAT_BASE_SOURCES),
            },
            "artifacts": {
                "profile_c": {"path": str(c_path), "sha256": c_sha},
            },
            "contracts": {
                "target": "外部弹道板缓存兼容目标；不是实弹真值",
                "core_boundary": "不修改 physics_core 或 ballistics_core_solve() 的物理语义",
                "device_io": "导出仅读取 SQLite 缓存和写入本地制品；不访问 BLE/W515/N32/外板",
                "next_step": "必须使用临时 DLL 验证通过后，才能请求同步到 SDK profile.c",
            },
        }
        manifest_text = _canonical_json(manifest) + "\n"
        manifest_sha = _sha256_bytes(manifest_text.encode("utf-8"))
        existing_manifest_sha = _sha256_file(manifest_path)
        if existing_manifest_sha not in (None, manifest_sha):
            return _workspace_result(success=False, error="同一 profile ID 的 manifest 冲突，拒绝覆盖", sdk_sync_performed=False)

        if not c_path.exists():
            _atomic_write_text(c_path, c_text)
        if not manifest_path.exists():
            _atomic_write_text(manifest_path, manifest_text)
        return _workspace_result(
            success=True,
            exported=True,
            reused=bool(existing_manifest_sha),
            sdk_sync_performed=False,
            profile_id=profile["profile_id"],
            profile_version=profile["profile_version"],
            profile_crc32=profile["profile_crc32"],
            profile_content_sha256=profile["profile_content_sha256"],
            training_sample_count=len(samples),
            coverage=copy.deepcopy(profile["coverage"]),
            candidate_summary=candidate,
            artifact={
                "directory": str(directory),
                "profile_c": str(c_path),
                "profile_c_sha256": c_sha,
                "manifest": str(manifest_path),
                "manifest_sha256": manifest_sha,
            },
            contracts=manifest["contracts"],
        )
    except Exception as exc:
        return _workspace_result(success=False, error=str(exc), sdk_sync_performed=False)


def _load_export(profile_id: str, export_root: Path | None = None) -> tuple[dict[str, Any], Path, Path]:
    """读取并校验不可变 profile 包的 manifest 与 C 源码哈希。"""
    directory = _export_directory(profile_id, export_root)
    manifest_path = directory / "manifest.json"
    c_path = directory / "ballistics_external_compat_profile.c"
    if not manifest_path.is_file() or not c_path.is_file():
        raise RuntimeError("profile 制品不存在；请先导出")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    profile = manifest.get("profile") if isinstance(manifest, Mapping) else None
    artifact = manifest.get("artifacts") if isinstance(manifest, Mapping) else None
    expected_sha = ((artifact or {}).get("profile_c") or {}).get("sha256") if isinstance(artifact, Mapping) else None
    if not isinstance(profile, Mapping) or profile.get("profile_id") != profile_id:
        raise RuntimeError("manifest 的 profile ID 不一致")
    if _sha256_file(c_path) != expected_sha:
        raise RuntimeError("profile C 文件与 manifest 哈希不一致")
    return dict(manifest), c_path, manifest_path


def _lut_residual(profile: Mapping[str, Any], model: str, range_m: float) -> tuple[float, float] | None:
    """按 C 相同规则复算整数表的线性插值残差；范围外拒绝而不是外推。"""
    points_by_model = profile.get("points") if isinstance(profile.get("points"), Mapping) else {}
    points = list(points_by_model.get(str(model).upper()) or [])
    if len(points) < 2:
        return None
    if range_m < float(points[0]["range_m"]) or range_m > float(points[-1]["range_m"]):
        return None
    for index, right in enumerate(points):
        right_range = float(right["range_m"])
        if math.isclose(range_m, right_range, rel_tol=0.0, abs_tol=1e-5):
            return float(right["residual_h_mm"]), float(right["residual_v_mm"])
        if index > 0 and range_m < right_range:
            left = points[index - 1]
            left_range = float(left["range_m"])
            fraction = (range_m - left_range) / (right_range - left_range)
            return (
                float(left["residual_h_mm"]) + (float(right["residual_h_mm"]) - float(left["residual_h_mm"])) * fraction,
                float(left["residual_v_mm"]) + (float(right["residual_v_mm"]) - float(left["residual_v_mm"])) * fraction,
            )
    return None


def _solve_core_raw(lib: Any, runner: Any, params: Mapping[str, Any]) -> tuple[int, Any, bytes]:
    """调用指定 DLL 的基础入口，并保留整个 ABI 输出字节用于严格不漂移检查。"""
    input_value = runner._make_input(dict(params))
    output_value = runner.BallisticsOutput()
    output_value.abi_size = ctypes.sizeof(runner.BallisticsOutput)
    result_code = int(lib.ballistics_core_solve(ctypes.byref(input_value), ctypes.byref(output_value)))
    raw = ctypes.string_at(ctypes.byref(output_value), ctypes.sizeof(runner.BallisticsOutput))
    return result_code, output_value, raw


def _solve_compat_raw(lib: Any, runner: Any, params: Mapping[str, Any]) -> tuple[int, Any, Any]:
    """调用指定 DLL 的显式兼容入口，并取得 profile 状态信息。"""
    input_value = runner._make_input(dict(params))
    output_value = runner.BallisticsOutput()
    output_value.abi_size = ctypes.sizeof(runner.BallisticsOutput)
    info_value = runner.BallisticsExternalCompatInfo()
    info_value.abi_size = ctypes.sizeof(runner.BallisticsExternalCompatInfo)
    result_code = int(lib.ballistics_external_compat_solve(
        ctypes.byref(input_value), ctypes.byref(output_value), ctypes.byref(info_value)
    ))
    return result_code, output_value, info_value


def _load_c_library(path: Path, runner: Any) -> Any:
    """加载刚生成的临时 DLL，绑定 public ABI；不复用长期运行时 DLL。"""
    return runner._configure_lib(ctypes.CDLL(str(path.resolve())))


def verify_profile(
    profile_id: str,
    export_root: Path | None = None,
    profile_source: Path | None = None,
) -> dict[str, Any]:
    """用临时 DLL 验证 C profile：52 条核心不漂移、表插值正确且能改善外板复现。"""
    try:
        manifest, artifact_c, _manifest_path = _load_export(profile_id, export_root)
        profile = dict(manifest["profile"])
        source_path = (profile_source or artifact_c).resolve()
        expected_c_sha = manifest["artifacts"]["profile_c"]["sha256"]
        if _sha256_file(source_path) != expected_c_sha:
            return _workspace_result(
                success=False,
                verified=False,
                error="待验证 profile 源码哈希不等于已导出制品，拒绝使用未审计代码",
                sdk_sync_performed=False,
            )
        from core import ballistics_runner as runner

        current_base_hash = runner.ballistics_compat_base_source_hash()
        exported_base_hash = profile.get("base_sdk_source_sha256") or (manifest.get("source") or {}).get("base_sdk_source_sha256")
        if not current_base_hash or current_base_hash != exported_base_hash:
            return _workspace_result(
                success=False,
                verified=False,
                error="基础 SDK 源码已在 profile 导出后变化；必须重新导出训练 profile",
                sdk_sync_performed=False,
                exported_base_sdk_source_sha256=exported_base_hash,
                current_base_sdk_source_sha256=current_base_hash,
            )

        # 验证产物固定写回导出包，避免 profile 已同步到 SDK 时污染 C 源码目录。
        verification_directory = _export_directory(profile_id, export_root) / "verifications" / _utc_stamp()
        baseline_dll = verification_directory / "baseline_disabled_profile.dll"
        compat_dll = verification_directory / "external_compat_profile.dll"
        baseline_build = runner.build_ballistics_dll(
            profile_source=runner.BALLISTICS_EXTERNAL_COMPAT_PROFILE_C,
            output_path=baseline_dll,
        )
        compat_build = runner.build_ballistics_dll(profile_source=source_path, output_path=compat_dll)
        if not baseline_build.get("success") or not compat_build.get("success"):
            return _workspace_result(
                success=False,
                verified=False,
                error="临时 DLL 编译失败",
                sdk_sync_performed=False,
                baseline_build=baseline_build,
                compat_build=compat_build,
            )
        baseline_lib = _load_c_library(baseline_dll, runner)
        compat_lib = _load_c_library(compat_dll, runner)
        observed_profile_id = compat_lib.ballistics_external_compat_profile_id().decode("ascii", errors="replace")
        samples, _source_meta = _extract_samples()
        rows: list[dict[str, Any]] = []
        core_differences: list[int] = []
        execution_failures: list[int] = []
        semantic_failures: list[int] = []
        profile_identity_failures: list[int] = []
        compatible_errors: list[float] = []
        local_errors: list[float] = []
        for sample in samples:
            baseline_ret, baseline_output, baseline_raw = _solve_core_raw(baseline_lib, runner, sample.wire_input)
            compat_core_ret, compat_core_output, compat_core_raw = _solve_core_raw(compat_lib, runner, sample.wire_input)
            compat_ret, compat_output, info = _solve_compat_raw(compat_lib, runner, sample.wire_input)
            residual = _lut_residual(profile, sample.model, sample.range_m)
            base_equal = baseline_ret == compat_core_ret == 1 and baseline_raw == compat_core_raw
            if not base_equal:
                core_differences.append(sample.case_id)
            identity_ok = (
                observed_profile_id == profile_id
                and int(info.profile_version) == int(profile["profile_version"])
                and int(info.profile_crc32) == int(profile["profile_crc32"])
            )
            if not identity_ok:
                profile_identity_failures.append(sample.case_id)
            execution_ok = compat_ret == 1 and int(info.result_flag) == 1 and residual is not None
            if not execution_ok:
                execution_failures.append(sample.case_id)
                residual_h = residual_v = 0.0
            else:
                residual_h, residual_v = residual
            expected_h_correction = float(baseline_output.windage_correction_m) + residual_h * 0.001
            expected_v_correction = float(baseline_output.vertical_correction_m) + residual_v * 0.001
            semantic_ok = execution_ok and (
                math.isclose(float(compat_output.windage_correction_m), expected_h_correction, rel_tol=0.0, abs_tol=2e-5)
                and math.isclose(float(compat_output.vertical_correction_m), expected_v_correction, rel_tol=0.0, abs_tol=2e-5)
                and int(compat_output.h_offset_mm) == _round_i32(float(compat_output.windage_correction_m) * 1000.0)
                and int(compat_output.v_offset_mm) == _round_i32(float(compat_output.vertical_correction_m) * 1000.0)
            )
            if not semantic_ok:
                semantic_failures.append(sample.case_id)
            # C ABI 输出仍是瞄准修正；统一反号为落点后再与外板比较。
            compat_impact_h = -float(compat_output.h_offset_mm)
            compat_impact_v = -float(compat_output.v_offset_mm)
            compatible_error = math.hypot(compat_impact_h - sample.external_h,
                                          compat_impact_v - sample.external_v)
            local_error = math.hypot(sample.local_h - sample.external_h, sample.local_v - sample.external_v)
            compatible_errors.append(compatible_error)
            local_errors.append(local_error)
            rows.append({
                "case_id": sample.case_id,
                "model": sample.model,
                "range_m": sample.range_m,
                "core_output_byte_equal": base_equal,
                "compat_return_code": compat_ret,
                "profile_identity_ok": identity_ok,
                "semantic_ok": semantic_ok,
                "residual_h_mm": residual_h,
                "residual_v_mm": residual_v,
                "external_board_h_mm": sample.external_h,
                "external_board_v_mm": sample.external_v,
                "compat_aim_h_mm": int(compat_output.h_offset_mm),
                "compat_aim_v_mm": int(compat_output.v_offset_mm),
                "compat_impact_h_mm": -int(compat_output.h_offset_mm),
                "compat_impact_v_mm": -int(compat_output.v_offset_mm),
                "local_error_mm": local_error,
                "compat_error_mm": compatible_error,
            })
        compat_metric = _metric(compatible_errors)
        local_metric = _metric(local_errors)
        quality_improved = (
            compat_metric["mean"] is not None
            and local_metric["mean"] is not None
            and float(compat_metric["mean"]) < float(local_metric["mean"])
        )
        passed = not core_differences and not execution_failures and not semantic_failures and not profile_identity_failures and quality_improved
        report = {
            "schema": "external_board_compat_c_verification_v1",
            "verified_at_utc": datetime.now(timezone.utc).isoformat(),
            "profile_id": profile_id,
            "profile_version": profile["profile_version"],
            "profile_crc32": profile["profile_crc32"],
            "observed_profile_id": observed_profile_id,
            "source": {
                "profile_c": str(source_path),
                "profile_c_sha256": expected_c_sha,
                "base_sdk_source_sha256": current_base_hash,
                "training_sample_count": len(samples),
            },
            "build": {"baseline": baseline_build, "compat": compat_build},
            "gates": {
                "base_solver_52_case_byte_equal": {"passed": not core_differences, "different_case_ids": core_differences},
                "profile_identity": {"passed": not profile_identity_failures, "failed_case_ids": profile_identity_failures},
                "compat_execution_and_coverage": {"passed": not execution_failures, "failed_case_ids": execution_failures},
                "compat_semantic_output": {"passed": not semantic_failures, "failed_case_ids": semantic_failures},
                "compatibility_improves_cached_external_target": {
                    "passed": quality_improved,
                    "local_c_error_mm": local_metric,
                    "compat_error_mm": compat_metric,
                },
            },
            "passed": passed,
            "rows": rows,
            "contracts": {
                "meaning": "此验证只证明 C profile 对缓存外板目标的兼容行为与基础 C 不漂移；不证明实弹真值",
                "device_io": "未访问 BLE/W515/N32/外板；所有输入来自已有缓存",
                "firmware": "通过不等于已集成、编译或刷写到 N32",
            },
        }
        report_path = verification_directory / "verification.json"
        _atomic_write_text(report_path, _canonical_json(report) + "\n")
        return _workspace_result(
            success=True,
            verified=passed,
            sdk_sync_performed=False,
            profile_id=profile_id,
            report_path=str(report_path),
            report_sha256=_sha256_file(report_path),
            profile_c=str(source_path),
            profile_c_sha256=expected_c_sha,
            base_sdk_source_sha256=current_base_hash,
            gates=report["gates"],
            compatibility_error_mm=compat_metric,
            local_c_error_mm=local_metric,
            case_count=len(rows),
            contracts=report["contracts"],
        )
    except Exception as exc:
        return _workspace_result(success=False, verified=False, error=str(exc), sdk_sync_performed=False)


def sync_profile_to_sdk(
    profile_id: str,
    confirmed: bool = False,
    export_root: Path | None = None,
    target_path: Path | None = None,
) -> dict[str, Any]:
    """在显式确认后，将已验证 profile 同步到 SDK 唯一可替换目标并重新编译。"""
    if not confirmed:
        return _workspace_result(
            success=False,
            synced_to_sdk=False,
            error="同步会替换 SDK 的 ballistics_external_compat_profile.c；请传 confirmed=true 明确确认",
            workspace_write_performed=False,
        )
    try:
        manifest, artifact_c, _manifest_path = _load_export(profile_id, export_root)
        verification = verify_profile(profile_id, export_root=export_root)
        if not verification.get("success") or not verification.get("verified"):
            return _workspace_result(
                success=False,
                synced_to_sdk=False,
                error="profile 临时 DLL 验证未通过，拒绝同步 SDK",
                verification=verification,
            )
        from core import ballistics_runner as runner

        target = (target_path or runner.BALLISTICS_EXTERNAL_COMPAT_PROFILE_C).resolve()
        if target_path is None and target != runner.BALLISTICS_EXTERNAL_COMPAT_PROFILE_C.resolve():
            raise RuntimeError("SDK 同步目标异常")
        artifact_sha = manifest["artifacts"]["profile_c"]["sha256"]
        if _sha256_file(artifact_c) != artifact_sha:
            raise RuntimeError("导出 profile 在同步前已变化")
        backup_root = (export_root or _EXPORT_ROOT).resolve() / "sync_backups"
        before_sha = _sha256_file(target)
        backup_token = (before_sha or "missing")[:12]
        backup_path = backup_root / f"{target.stem}.{_utc_stamp()}.{backup_token}.c"
        if target.exists():
            backup_root.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backup_path)
        else:
            backup_path = None

        _atomic_copy(artifact_c, target)
        # 实际 SDK 同步更新默认 DLL；测试传入临时 target 时只在临时目录验证构建。
        build_output = None if target == runner.BALLISTICS_EXTERNAL_COMPAT_PROFILE_C.resolve() else target.parent / "profile_sync_check.dll"
        build = runner.build_ballistics_dll(profile_source=target, output_path=build_output)
        if not build.get("success"):
            if backup_path is not None:
                _atomic_copy(backup_path, target)
                runner.build_ballistics_dll(profile_source=target, output_path=build_output)
            return _workspace_result(
                success=False,
                synced_to_sdk=False,
                rolled_back=backup_path is not None,
                error="同步后的默认 SDK 编译失败，已回滚可恢复副本",
                build=build,
                backup_path=None if backup_path is None else str(backup_path),
            )
        target_sha = _sha256_file(target)
        if target_sha != artifact_sha:
            raise RuntimeError("SDK 同步后 profile 源码哈希不一致")
        post_verification = verify_profile(profile_id, export_root=export_root, profile_source=target)
        if not post_verification.get("success") or not post_verification.get("verified"):
            if backup_path is not None:
                _atomic_copy(backup_path, target)
                runner.build_ballistics_dll(profile_source=target, output_path=build_output)
            return _workspace_result(
                success=False,
                synced_to_sdk=False,
                rolled_back=backup_path is not None,
                error="同步后的 SDK profile 复验失败，已回滚可恢复副本",
                verification=post_verification,
                backup_path=None if backup_path is None else str(backup_path),
            )
        return _workspace_result(
            success=True,
            synced_to_sdk=True,
            firmware_updated=False,
            device_io_performed=False,
            profile_id=profile_id,
            sdk_profile_path=str(target),
            sdk_profile_sha256=target_sha,
            backup_path=None if backup_path is None else str(backup_path),
            build=build,
            verification=post_verification,
            contracts={
                "sdk": "已同步到桌面/未来 MCU 共用 C SDK 的外板兼容 profile；基础物理入口未改写",
                "firmware": "尚未集成、编译、升级或刷写 N32；这需要独立的固件接入与实机验收",
                "device_io": "同步与 DLL 复验未访问 BLE/W515/N32/外部板",
            },
        )
    except Exception as exc:
        return _workspace_result(success=False, synced_to_sdk=False, error=str(exc))
