"""外部弹道板的缓存驱动替代模型。

该模型从正式 W515 -> N32 -> 外板的 52 组原始输入/输出建立。它不是
厂家源码的还原；只把已经观测到的外板行为压缩为可运行、可版本化的模型。
模型绝不导入本地 C、旧 DLL 或 RK4，避免比较对象循环论证。
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Mapping

from core.ballistics_closure_db import DATABASE_PATH as CLOSURE_DATABASE_PATH


U16_PERIOD_MM = 65536.0
MODEL_FORMAT = "external_board_surrogate_v1"


def _finite(value: Any) -> float | None:
    """仅接受有限数值，损坏字段不能参与拟合。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _json(value: Any) -> dict[str, Any]:
    """安全读取 SQLite JSON 对象。"""
    try:
        value = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _projection_mm(pixel: Any, wire: Mapping[str, Any], axis: str) -> float | None:
    """仅按外板像素和同帧光学参数反算目标平面位移。"""
    px = _finite(pixel)
    pixel_um = _finite(wire.get("pixel_um"))
    range_m = _finite(wire.get("range_m"))
    focal_mm = _finite(wire.get("focal_mm"))
    detector = _finite(wire.get("det_w" if axis == "h" else "det_h"))
    display = _finite(wire.get("disp_w" if axis == "h" else "disp_h"))
    if None in (px, pixel_um, range_m, focal_mm, detector, display):
        return None
    if pixel_um <= 0 or range_m <= 0 or focal_mm <= 0 or detector <= 0 or display <= 0:
        return None
    return px * pixel_um * range_m * detector / (focal_mm * display)


def _projection_px(offset_mm: Any, wire: Mapping[str, Any], axis: str) -> float | None:
    """把外板落点偏移按同一光学约定投影回显示像素。"""
    offset = _finite(offset_mm)
    pixel_um = _finite(wire.get("pixel_um"))
    range_m = _finite(wire.get("range_m"))
    focal_mm = _finite(wire.get("focal_mm"))
    detector = _finite(wire.get("det_w" if axis == "h" else "det_h"))
    display = _finite(wire.get("disp_w" if axis == "h" else "disp_h"))
    if None in (offset, pixel_um, range_m, focal_mm, detector, display):
        return None
    if pixel_um <= 0 or range_m <= 0 or focal_mm <= 0 or detector <= 0 or display <= 0:
        return None
    return offset * focal_mm * display / (pixel_um * range_m * detector)


def _unwrap(raw_mm: Any, projection_mm: Any) -> tuple[float | None, int | None]:
    """只以外板自身像素投影恢复 H/V 的 16 位自然回绕。"""
    raw, projected = _finite(raw_mm), _finite(projection_mm)
    if raw is None or projected is None:
        return None, None
    candidates = [(raw + k * U16_PERIOD_MM, k) for k in range(-8, 9)]
    return min(candidates, key=lambda pair: (abs(pair[0] - projected), abs(pair[1]), pair[1]))


def _signature(wire: Mapping[str, Any]) -> str:
    """生成弹药/环境/光学簇标识，不包含距离、风和倾角。"""
    excluded = {"model", "model_code", "range_m", "angle_deg", "head_wind_ms", "cross_wind_ms", "raw"}
    payload = {key: wire[key] for key in sorted(wire) if key not in excluded}
    source = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]


def _linear(points: Iterable[tuple[float, float]], x: float) -> tuple[float, bool]:
    """分段线性插值；越界外推时返回第二个标志。"""
    items = sorted((float(px), float(py)) for px, py in points)
    if len(items) < 2:
        raise ValueError("校准点不足，不能建立外板曲线")
    for index, (right_x, right_y) in enumerate(items):
        if math.isclose(x, right_x, rel_tol=0.0, abs_tol=1e-9):
            return right_y, False
        if index and x < right_x:
            left_x, left_y = items[index - 1]
            return left_y + (right_y - left_y) * (x - left_x) / (right_x - left_x), False
    if x < items[0][0]:
        left_x, left_y, right_x, right_y = *items[0], *items[1]
    else:
        left_x, left_y, right_x, right_y = *items[-2], *items[-1]
    return left_y + (right_y - left_y) * (x - left_x) / (right_x - left_x), True


def load_samples(database_path: Path | str = CLOSURE_DATABASE_PATH) -> list[dict[str, Any]]:
    """只读加载每条正式链路的外板结果，且完全不读取本地算法结果。"""
    path = Path(database_path).resolve()
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5.0)
    connection.row_factory = sqlite3.Row
    try:
        sql = ("SELECT c.case_id,c.tx_sha256,c.tx_hex,c.wire_input_json,d.cache_record_id,d.rx_hex,d.result_json FROM cases c "
               "JOIN device_samples d ON d.case_id=c.case_id WHERE d.chain_eligible=1 "
               "ORDER BY c.case_id,d.sample_id DESC")
        output, seen = [], set()
        for row in connection.execute(sql):
            case_id = int(row["case_id"])
            if case_id in seen:
                continue
            seen.add(case_id)
            wire, reply = _json(row["wire_input_json"]), _json(row["result_json"])
            h, h_wrap = _unwrap(reply.get("h_offset_mm"), _projection_mm(reply.get("x_offset_px"), wire, "h"))
            v, v_wrap = _unwrap(reply.get("v_offset_mm"), _projection_mm(reply.get("y_offset_px"), wire, "v"))
            if None not in (h, h_wrap, v, v_wrap):
                output.append({"case_id": case_id, "cache_record_id": row["cache_record_id"],
                               "tx_sha256": row["tx_sha256"], "tx_hex": row["tx_hex"], "rx_hex": row["rx_hex"], "wire": wire,
                               # 协议原值与解回绕值必须并存，不能把模型处理结果伪装成原始回包。
                               "h_raw_mm": reply.get("h_offset_mm"), "v_raw_mm": reply.get("v_offset_mm"),
                               "x_raw_px": reply.get("x_offset_px"), "y_raw_px": reply.get("y_offset_px"),
                               "h_mm": h, "v_mm": v, "h_wrap": h_wrap, "v_wrap": v_wrap})
        return output
    finally:
        connection.close()


def build_model(database_path: Path | str = CLOSURE_DATABASE_PATH) -> dict[str, Any]:
    """建立独立外板模型：基线距离曲线加已观测风/倾角的增量率。"""
    samples = load_samples(database_path)
    families: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for sample in samples:
        wire = sample["wire"]
        key = (str(wire.get("model") or "UNKNOWN").upper(), _signature(wire))
        families.setdefault(key, []).append(sample)
    model_families: dict[str, Any] = {}
    for (model_name, signature), group in families.items():
        baseline = [item for item in group if all((_finite(item["wire"].get(key)) or 0.0) == 0.0 for key in ("angle_deg", "head_wind_ms", "cross_wind_ms"))]
        by_range = {float(item["wire"]["range_m"]): item for item in baseline}
        if len(by_range) < 2:
            continue
        base_points = [{"range_m": distance, "h_mm": item["h_mm"], "v_mm": item["v_mm"]} for distance, item in sorted(by_range.items())]
        perturbations: dict[str, list[dict[str, float]]] = {"angle": [], "head_wind": [], "cross_wind": []}
        rules = (("angle", "angle_deg"), ("head_wind", "head_wind_ms"), ("cross_wind", "cross_wind_ms"))
        for item in group:
            wire, distance = item["wire"], float(item["wire"]["range_m"])
            if distance not in by_range:
                continue
            base_h, _ = _linear([(p["range_m"], p["h_mm"]) for p in base_points], distance)
            base_v, _ = _linear([(p["range_m"], p["v_mm"]) for p in base_points], distance)
            active = [(name, field, _finite(wire.get(field)) or 0.0) for name, field in rules]
            non_zero = [(name, value) for name, _, value in active if value != 0.0]
            if len(non_zero) == 1:
                name, value = non_zero[0]
                perturbations[name].append({"range_m": distance, "input": value,
                                            "h_per_unit_mm": (item["h_mm"] - base_h) / value,
                                            "v_per_unit_mm": (item["v_mm"] - base_v) / value})
        key = f"{model_name}:{signature}"
        model_families[key] = {"model": model_name, "wire_signature": signature, "base_curve": base_points,
                               "perturbations": perturbations, "range_envelope_m": [base_points[0]["range_m"], base_points[-1]["range_m"]],
                               "calibration_case_ids": sorted(item["case_id"] for item in group),
                               "calibration_cache_record_ids": sorted(str(item["cache_record_id"]) for item in group)}
    if not model_families:
        raise ValueError("正式缓存无法形成外板基线曲线")
    return {"format": MODEL_FORMAT, "sample_count": len(samples), "families": model_families,
            "contracts": {"source": "正式W515-N32链路外板缓存", "independence": "不读取本地C、旧DLL或RK4",
                          "coordinates": "输出为外板协议语义的落点偏移", "wrap": "H/V按外板自身像素解65536mm回绕",
                          "boundary": "黑盒行为替代模型，不是厂家内部阻力表或实弹真值"}}


def _perturbation(entries: list[Mapping[str, Any]], range_m: float, input_value: float, axis: str) -> tuple[float, bool]:
    """根据已测扰动面计算一个轴的增量。

    先命中同一距离和同一扰动值的采集锚点，保证模型对已采集外板行为
    可逐例复现；未知输入则在同距离的输入轴线性插值，最后才对距离外推。
    """
    if input_value == 0.0:
        return 0.0, False
    if not entries:
        return 0.0, True
    by_range: dict[float, list[tuple[float, float]]] = {}
    for row in entries:
        observed_range = _finite(row.get("range_m"))
        observed_input = _finite(row.get("input"))
        rate = _finite(row.get(f"{axis}_per_unit_mm"))
        if None in (observed_range, observed_input, rate) or observed_input == 0.0:
            continue
        by_range.setdefault(observed_range, []).append((observed_input, rate * observed_input))
    if not by_range:
        return 0.0, True
    value_by_range: list[tuple[float, float]] = []
    for observed_range, input_points in by_range.items():
        try:
            value, input_extrapolated = _linear(input_points, input_value)
        except ValueError:
            # 只有一个扰动锚点时保持线性比例，并明确标记为覆盖不足。
            anchor_input, anchor_delta = input_points[0]
            value, input_extrapolated = anchor_delta * input_value / anchor_input, True
        value_by_range.append((observed_range, value))
        if input_extrapolated:
            value_by_range[-1] = (observed_range, value)
    if len(value_by_range) == 1:
        return value_by_range[0][1], True
    value, range_extrapolated = _linear(value_by_range, range_m)
    return value, range_extrapolated


def predict(model: Mapping[str, Any], wire: Mapping[str, Any]) -> dict[str, Any]:
    """执行外板模型；越出缓存覆盖范围时显式标记，不偷用其它模型。"""
    if model.get("format") != MODEL_FORMAT:
        raise ValueError("不是可识别的外板模型")
    family_name = f"{str(wire.get('model') or 'UNKNOWN').upper()}:{_signature(wire)}"
    family = model.get("families", {}).get(family_name)
    if not isinstance(family, Mapping):
        raise ValueError("弹药/环境/光学参数不在外板模型校准簇内")
    range_m = _finite(wire.get("range_m"))
    if range_m is None or range_m <= 0.0:
        raise ValueError("射程必须为正数")
    curve = family.get("base_curve")
    h_mm, h_extra = _linear([(row["range_m"], row["h_mm"]) for row in curve], range_m)
    v_mm, v_extra = _linear([(row["range_m"], row["v_mm"]) for row in curve], range_m)
    flags = ["range_extrapolated"] if h_extra or v_extra else []
    mapping = (("angle", "angle_deg"), ("head_wind", "head_wind_ms"), ("cross_wind", "cross_wind_ms"))
    for name, field in mapping:
        value = _finite(wire.get(field)) or 0.0
        entries = family.get("perturbations", {}).get(name, [])
        dh, h_unknown = _perturbation(entries, range_m, value, "h")
        dv, v_unknown = _perturbation(entries, range_m, value, "v")
        h_mm += dh; v_mm += dv
        if h_unknown or v_unknown:
            flags.append(f"{name}_uncovered_or_extrapolated")
    h_u16, v_u16 = (int(round(h_mm)) + 32767) & 0xFFFF, (int(round(v_mm)) + 32767) & 0xFFFF
    h_px = _projection_px(h_mm, wire, "h")
    v_px = _projection_px(v_mm, wire, "v")
    h_px_i = None if h_px is None else int(round(h_px))
    v_px_i = None if v_px is None else int(round(v_px))
    return {"success": True, "family": family_name, "output_semantics": "external_board_impact_offset_mm",
            "h_offset_mm_unwrapped": h_mm, "v_offset_mm_unwrapped": v_mm,
            "h_offset_mm_protocol": h_u16 - 32767, "v_offset_mm_protocol": v_u16 - 32767,
            "h_offset_u16": h_u16, "v_offset_u16": v_u16,
            "x_offset_px": h_px_i, "y_offset_px": v_px_i,
            "x_offset_u16": None if h_px_i is None else (h_px_i + 32767) & 0xFFFF,
            "y_offset_u16": None if v_px_i is None else (v_px_i + 32767) & 0xFFFF,
            "uncertainty_flags": sorted(set(flags)),
            "calibration_case_ids": list(family.get("calibration_case_ids", []))}


def validate_against_cache(model: Mapping[str, Any], database_path: Path | str = CLOSURE_DATABASE_PATH) -> dict[str, Any]:
    """执行外板自身缓存回归；不访问设备、不读取本地算法。"""
    rows = []
    for sample in load_samples(database_path):
        expected = predict(model, sample["wire"])
        dh, dv = expected["h_offset_mm_unwrapped"] - sample["h_mm"], expected["v_offset_mm_unwrapped"] - sample["v_mm"]
        rows.append({"case_id": sample["case_id"], "model": sample["wire"].get("model"), "range_m": sample["wire"].get("range_m"),
                     "h_error_mm": dh, "v_error_mm": dv, "vector_error_mm": math.hypot(dh, dv),
                     "uncertainty_flags": expected["uncertainty_flags"]})
    return {"success": True, "cache_only": True, "device_io_performed": False, "sample_count": len(rows),
            "max_vector_error_mm": max((row["vector_error_mm"] for row in rows), default=None),
            "mean_vector_error_mm": sum(row["vector_error_mm"] for row in rows) / len(rows) if rows else None,
            "rows": rows, "boundary": "训练缓存回归只证明可复现外板行为，不等于未知工况或实弹真值。"}


def write_model(model: Mapping[str, Any], path: Path | str) -> Path:
    """显式写出版本化外板模型文件。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(model, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def read_model(path: Path | str) -> dict[str, Any]:
    """读取已版本化的外板模型，防止调用者把普通缓存误当模型。"""
    model = _json(Path(path).read_text(encoding="utf-8"))
    if model.get("format") != MODEL_FORMAT:
        raise ValueError("外板模型格式或版本不正确")
    return model
