"""外部弹道板、本地 C 与独立参考的只读算法裁决。

本模块只以 SQLite 只读模式读取既有闭环数据库。它不会调用 BLE、W515、
N32、外部弹道板，也不会重新运行或刷新第三方参考。设备板的纵向 16 位
回绕仅依据同一回复中的 Y 像素和同一 52B 请求中的光学参数恢复，禁止借用
本地 C 结果选择回绕圈数，避免循环论证。

裁决对象统一为“落点偏移向量”：外部板协议结果在按自身像素恢复 16 位
回绕后直接使用；本地 C 与 RK4 的瞄准修正 H/V 各取反。坐标固定为右/上
为正，左/下为负。软件参考只能帮助定位模型差异，不等于实弹真值。
"""
from __future__ import annotations

import copy
import json
import math
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Mapping

from core.ballistics_closure_db import DATABASE_PATH as CLOSURE_DATABASE_PATH


DATABASE_PATH = CLOSURE_DATABASE_PATH
U16_PERIOD_MM = 65536.0
WRAP_COUNTS = tuple(range(-8, 9))
WINNER_TIE_MM = 0.5
REFERENCE_METHOD = "py_ballisticcalc_RK4_wind_vector_v1"


def _readonly_result(**values: Any) -> dict[str, Any]:
    """为所有成功与失败结果附加不可省略的只读安全契约。"""
    result = dict(values)
    result["cache_only"] = True
    result["device_io_performed"] = False
    return result


def _finite(value: Any) -> float | None:
    """仅接受有限数值，损坏字段不得参与回绕或赢家计算。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _json_object(value: Any) -> dict[str, Any]:
    """读取数据库 JSON 对象，非法内容返回空对象而不是猜测。"""
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _open_readonly(path: Path | str | None = None) -> sqlite3.Connection:
    """以 SQLite ``mode=ro`` 打开闭环库，保证裁决过程不能改库。"""
    database = Path(path or DATABASE_PATH).resolve()
    if not database.is_file():
        raise FileNotFoundError(f"闭环数据库不存在：{database}")
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=5.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    return connection


def _projection_mm(pixel: Any, wire: Mapping[str, Any], axis: str) -> float | None:
    """由设备自身像素和光学参数反算该轴的落点偏移毫米。

    显示像素先按 ``探测器尺寸 / 显示尺寸`` 换回探测器像素，再用
    针孔投影换算目标平面位移。这个估计与本地 C 完全独立。
    """
    px = _finite(pixel)
    pixel_um = _finite(wire.get("pixel_um"))
    range_m = _finite(wire.get("range_m"))
    focal_mm = _finite(wire.get("focal_mm"))
    detector = _finite(wire.get("det_w" if axis == "x" else "det_h"))
    display = _finite(wire.get("disp_w" if axis == "x" else "disp_h"))
    values = (px, pixel_um, range_m, focal_mm, detector, display)
    if any(value is None for value in values):
        return None
    if pixel_um <= 0.0 or range_m <= 0.0 or focal_mm <= 0.0 or detector <= 0.0 or display <= 0.0:
        return None
    return px * pixel_um * range_m * detector / (focal_mm * display)


def _projection_px(offset_mm: Any, wire: Mapping[str, Any], axis: str) -> float | None:
    """把目标平面毫米按外板的探测器到显示器比例投影为像素。"""
    offset = _finite(offset_mm)
    pixel_um = _finite(wire.get("pixel_um"))
    range_m = _finite(wire.get("range_m"))
    focal_mm = _finite(wire.get("focal_mm"))
    detector = _finite(wire.get("det_w" if axis == "x" else "det_h"))
    display = _finite(wire.get("disp_w" if axis == "x" else "disp_h"))
    values = (offset, pixel_um, range_m, focal_mm, detector, display)
    if any(value is None for value in values):
        return None
    denominator = pixel_um * range_m * detector
    if denominator <= 0.0 or focal_mm <= 0.0 or display <= 0.0:
        return None
    return offset * focal_mm * display / denominator


def unwrap_u16_offset(
    raw_mm: Any,
    projected_mm: Any,
    wrap_counts: Iterable[int] = WRAP_COUNTS,
) -> dict[str, Any]:
    """仅按独立像素投影选择 ``raw + k*65536`` 的最优候选。

    函数签名故意不接受本地 C 或 RK4 结果，因此调用方不能用待比较模型
    反向决定外部板真实值。候选差值相同时优先绝对圈数更小的结果。
    """
    raw = _finite(raw_mm)
    projected = _finite(projected_mm)
    if raw is None:
        return {"success": False, "error": "设备原始偏移不是有限数值"}
    if projected is None:
        return {"success": False, "error": "缺少独立像素投影，禁止借用本地C解回绕"}
    candidates = []
    for count in wrap_counts:
        try:
            wrap_count = int(count)
        except (TypeError, ValueError):
            continue
        value = raw + wrap_count * U16_PERIOD_MM
        candidates.append({
            "wrap_count": wrap_count,
            "value_mm": value,
            "projection_residual_mm": value - projected,
        })
    if not candidates:
        return {"success": False, "error": "没有可用的16位回绕候选"}
    selected = min(
        candidates,
        key=lambda item: (abs(item["projection_residual_mm"]), abs(item["wrap_count"]), item["wrap_count"]),
    )
    return {
        "success": True,
        "raw_mm": raw,
        "projected_mm": projected,
        "period_mm": U16_PERIOD_MM,
        "wrap_count": selected["wrap_count"],
        "unwrapped_mm": selected["value_mm"],
        "projection_residual_mm": selected["projection_residual_mm"],
        "candidates": candidates,
        "selection_source": "external_board_pixel_projection_only",
    }


def external_board_impact_offset(
    result: Mapping[str, Any] | None,
    wire: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """把外板协议短整数恢复为可比较的完整落点偏移。

    外板 H/V 本身就是落点语义，这里只依据同帧 X/Y 与 52B 光学参数选择
    65536 mm 回绕圈数，不读取本地 C 或 RK4。返回坐标统一为右/上为正。
    """
    board = result if isinstance(result, Mapping) else {}
    query = wire if isinstance(wire, Mapping) else {}
    raw_h = _finite(board.get("h_offset_mm"))
    raw_v = _finite(board.get("v_offset_mm"))
    raw_x = _finite(board.get("x_offset_px"))
    raw_y = _finite(board.get("y_offset_px"))
    projected_h = _projection_mm(raw_x, query, "x")
    projected_v = _projection_mm(raw_y, query, "y")
    h_unwrap = unwrap_u16_offset(raw_h, projected_h)
    v_unwrap = unwrap_u16_offset(raw_v, projected_v)
    success = bool(h_unwrap.get("success") and v_unwrap.get("success"))
    impact_h = h_unwrap.get("unwrapped_mm") if h_unwrap.get("success") else None
    impact_v = v_unwrap.get("unwrapped_mm") if v_unwrap.get("success") else None
    return {
        "success": success,
        "impact_offset_mm": {"h": impact_h, "v": impact_v},
        "aim_correction_mm": {
            "h": None if impact_h is None else -float(impact_h),
            "v": None if impact_v is None else -float(impact_v),
        },
        "coordinate_contract": {
            "comparison_semantics": "impact_offset_mm",
            "horizontal_positive": "right",
            "vertical_positive": "up",
        },
        "protocol": {
            "device_h_raw_mm": raw_h, "device_v_raw_mm": raw_v,
            "device_x_raw_px": raw_x, "device_y_raw_px": raw_y,
            "device_h_unwrapped_mm": impact_h, "device_v_unwrapped_mm": impact_v,
            "h_wrap_count": h_unwrap.get("wrap_count"),
            "v_wrap_count": v_unwrap.get("wrap_count"),
            "u16_period_mm": U16_PERIOD_MM,
            "h_selection_source": h_unwrap.get("selection_source"),
            "v_selection_source": v_unwrap.get("selection_source"),
            "h_projection_mm": projected_h, "v_projection_mm": projected_v,
            "h_projection_residual_mm": h_unwrap.get("projection_residual_mm"),
            "v_projection_residual_mm": v_unwrap.get("projection_residual_mm"),
        },
        "error": None if success else "外板落点缺少有效协议值或独立像素投影",
    }


def _reference_mm(mil: Any, range_m: Any) -> float | None:
    """把缓存中的角度 mil 换算到目标平面的瞄准修正毫米。"""
    angle_mil = _finite(mil)
    distance = _finite(range_m)
    if angle_mil is None or distance is None or distance <= 0.0:
        return None
    return math.tan(angle_mil / 1000.0) * distance * 1000.0


def _vector_error(h_mm: Any, v_mm: Any, reference_h_mm: Any, reference_v_mm: Any) -> dict[str, Any] | None:
    """计算到独立参考的逐轴残差和二维欧氏误差。"""
    h = _finite(h_mm)
    v = _finite(v_mm)
    ref_h = _finite(reference_h_mm)
    ref_v = _finite(reference_v_mm)
    if None in (h, v, ref_h, ref_v):
        return None
    delta_h = h - ref_h
    delta_v = v - ref_v
    return {
        "h_mm": delta_h,
        "v_mm": delta_v,
        "abs_h_mm": abs(delta_h),
        "abs_v_mm": abs(delta_v),
        "vector_mm": math.hypot(delta_h, delta_v),
    }


def _winner(c_error: Mapping[str, Any] | None, device_error: Mapping[str, Any] | None) -> tuple[str, str]:
    """按二维修正向量误差判定软件参考赢家，并给出可展示理由。"""
    c_value = _finite(c_error.get("vector_mm") if isinstance(c_error, Mapping) else None)
    device_value = _finite(device_error.get("vector_mm") if isinstance(device_error, Mapping) else None)
    if c_value is None or device_value is None:
        return "unavailable", "缺少C、设备或独立参考结果，禁止判定"
    if abs(c_value - device_value) <= WINNER_TIE_MM:
        return "tie", f"两侧到RK4参考的二维误差差≤{WINNER_TIE_MM:g} mm"
    if c_value < device_value:
        return "local_c", f"当前C二维误差 {c_value:.1f} mm，小于外板 {device_value:.1f} mm"
    return "external_board", f"外板二维误差 {device_value:.1f} mm，小于当前C {c_value:.1f} mm"


def _latest(connection: sqlite3.Connection, sql: str, case_id: int) -> sqlite3.Row | None:
    """读取一个案例的最新缓存行；只用于本地 SQLite。"""
    return connection.execute(sql, (case_id,)).fetchone()


def _build_row(connection: sqlite3.Connection, case: sqlite3.Row) -> dict[str, Any]:
    """把一个正式链路案例归一成可裁决、可审计的扁平记录。"""
    case_id = int(case["case_id"])
    device_row = _latest(connection, "SELECT * FROM device_samples WHERE case_id=? AND chain_eligible=1 ORDER BY sample_id DESC LIMIT 1", case_id)
    local_row = _latest(connection, "SELECT * FROM local_c_results WHERE case_id=? ORDER BY result_id DESC LIMIT 1", case_id)
    legacy_row = _latest(connection, "SELECT * FROM legacy_c_results WHERE case_id=? ORDER BY result_id DESC LIMIT 1", case_id)
    reference_row = connection.execute(
        "SELECT * FROM standard_results WHERE case_id=? AND status='ok' AND reference_method=? ORDER BY result_id DESC LIMIT 1",
        (case_id, REFERENCE_METHOD),
    ).fetchone()

    wire = _json_object(case["wire_input_json"])
    device = _json_object(device_row["result_json"]) if device_row is not None else {}
    local_snapshot = _json_object(local_row["result_json"]) if local_row is not None else {}
    legacy_snapshot = _json_object(legacy_row["result_json"]) if legacy_row is not None else {}
    reference_snapshot = _json_object(reference_row["result_json"]) if reference_row is not None else {}
    local = local_snapshot.get("result") if isinstance(local_snapshot.get("result"), Mapping) else {}
    legacy = legacy_snapshot.get("result") if isinstance(legacy_snapshot.get("result"), Mapping) else {}
    metrics = reference_snapshot.get("metrics") if isinstance(reference_snapshot.get("metrics"), Mapping) else {}

    device_view = external_board_impact_offset(device, wire)
    protocol_view = device_view.get("protocol") or {}
    raw_h = protocol_view.get("device_h_raw_mm")
    raw_v = protocol_view.get("device_v_raw_mm")
    raw_x = protocol_view.get("device_x_raw_px")
    raw_y = protocol_view.get("device_y_raw_px")
    unwrapped_h = protocol_view.get("device_h_unwrapped_mm")
    unwrapped_v = protocol_view.get("device_v_unwrapped_mm")

    # 三方统一为落点：外板直接使用，C/RK4 的瞄准修正各轴取反一次。
    device_impact_h = _finite((device_view.get("impact_offset_mm") or {}).get("h"))
    device_impact_v = _finite((device_view.get("impact_offset_mm") or {}).get("v"))
    local_aim_h = _finite(local.get("h_offset_mm"))
    local_aim_v = _finite(local.get("v_offset_mm"))
    reference_aim_h = _reference_mm(metrics.get("windage_mil"), wire.get("range_m"))
    reference_aim_v = _reference_mm(metrics.get("elevation_mil"), wire.get("range_m"))
    local_impact_h = None if local_aim_h is None else -local_aim_h
    local_impact_v = None if local_aim_v is None else -local_aim_v
    reference_impact_h = None if reference_aim_h is None else -reference_aim_h
    reference_impact_v = None if reference_aim_v is None else -reference_aim_v
    local_error = _vector_error(local_impact_h, local_impact_v, reference_impact_h, reference_impact_v)
    device_error = _vector_error(device_impact_h, device_impact_v, reference_impact_h, reference_impact_v)
    winner, reason = _winner(local_error, device_error)

    predicted_x = _projection_px(unwrapped_h, wire, "x")
    predicted_y = _projection_px(unwrapped_v, wire, "y")
    detector_w = _finite(wire.get("det_w"))
    detector_h = _finite(wire.get("det_h"))
    display_w = _finite(wire.get("disp_w"))
    display_h = _finite(wire.get("disp_h"))
    local_x = _finite(local.get("x_offset_px"))
    local_y = _finite(local.get("y_offset_px"))
    local_x_scaled = None if None in (local_x, detector_w, display_w) or detector_w <= 0 else local_x * display_w / detector_w
    local_y_scaled = None if None in (local_y, detector_h, display_h) or detector_h <= 0 else local_y * display_h / detector_h
    device_aim_x = None if raw_x is None else -raw_x

    legacy_equal = (
        bool(local_snapshot) and bool(legacy_snapshot)
        and local_snapshot.get("return_code") == legacy_snapshot.get("return_code")
        and local_snapshot.get("result_raw_sha256") == legacy_snapshot.get("result_raw_sha256")
    )
    available = all((device, local, metrics, device_view.get("success"), local_error, device_error))
    return {
        "case_id": case_id,
        "tx_sha256": case["tx_sha256"],
        "tx_hex": case["tx_hex"],
        "cache_record_id": None if device_row is None else device_row["cache_record_id"],
        "rx_hex": None if device_row is None else device_row["rx_hex"],
        "reference_method": None if reference_row is None else reference_row["reference_method"],
        "reference_context": {} if reference_row is None else _json_object(reference_row["context_json"]),
        "reference_created_at": None if reference_row is None else reference_row["created_at"],
        "local_c_source_hash": None if local_row is None else local_row["source_hash"],
        "local_c_version": None if local_row is None else local_row["version"],
        "legacy_c_sha256": None if legacy_row is None else legacy_row["legacy_dll_sha256"],
        "model": wire.get("model"),
        "range_m": wire.get("range_m"),
        "angle_deg": wire.get("angle_deg"),
        "head_wind_ms": wire.get("head_wind_ms"),
        "cross_wind_ms": wire.get("cross_wind_ms"),
        "wire_input": wire,
        "protocol": protocol_view,
        "impact_offset_mm": {
            "external_board": {"h": device_impact_h, "v": device_impact_v},
            "local_c": {"h": local_impact_h, "v": local_impact_v},
            "rk4_reference": {"h": reference_impact_h, "v": reference_impact_v},
        },
        "aim_correction_mm": {
            "external_board": {"h": None if device_impact_h is None else -device_impact_h, "v": None if device_impact_v is None else -device_impact_v},
            "local_c": {"h": local_aim_h, "v": local_aim_v},
            "rk4_reference": {"h": reference_aim_h, "v": reference_aim_v},
        },
        "reference_angles_mil": {
            "windage": _finite(metrics.get("windage_mil")),
            "elevation": _finite(metrics.get("elevation_mil")),
        },
        "errors_vs_rk4": {"external_board": device_error, "local_c": local_error},
        "display_mapping": {
            "device_predicted_x_px": predicted_x, "device_predicted_y_px": predicted_y,
            "device_projection_x_residual_px": None if raw_x is None or predicted_x is None else raw_x - predicted_x,
            "device_projection_y_residual_px": None if raw_y is None or predicted_y is None else raw_y - predicted_y,
            "device_aim_x_px": device_aim_x, "device_display_y_px": raw_y,
            "local_c_x_px": local_x, "local_c_y_px": local_y,
            "local_c_x_scaled_px": local_x_scaled, "local_c_y_scaled_px": local_y_scaled,
            "scaled_x_residual_px": None if device_aim_x is None or local_x_scaled is None else device_aim_x - local_x_scaled,
            "scaled_y_residual_px": None if raw_y is None or local_y_scaled is None else raw_y - local_y_scaled,
        },
        "legacy_c": {
            "available": bool(legacy), "byte_equal_to_modular": legacy_equal,
            "h_offset_mm": _finite(legacy.get("h_offset_mm")),
            "v_offset_mm": _finite(legacy.get("v_offset_mm")),
            "impact_h_mm": None if _finite(legacy.get("h_offset_mm")) is None else -_finite(legacy.get("h_offset_mm")),
            "impact_v_mm": None if _finite(legacy.get("v_offset_mm")) is None else -_finite(legacy.get("v_offset_mm")),
        },
        "winner": winner if available else "unavailable",
        "winner_reason": reason if available else "正式设备、当前C、光学解回绕或RK4缓存不完整",
        "adjudication_available": bool(available),
        "truth_level": "independent_software_reference_not_live_fire_truth",
    }


def _safe_mean(values: Iterable[Any]) -> float | None:
    """计算有限值均值；没有样本时返回空。"""
    numbers = [value for item in values if (value := _finite(item)) is not None]
    return None if not numbers else sum(numbers) / len(numbers)


def _group_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """生成赢家、回绕、模型与距离段摘要。"""
    winner_counts = {"local_c": 0, "external_board": 0, "tie": 0, "unavailable": 0}
    wrap_counts: dict[str, int] = {}
    for row in rows:
        winner = str(row.get("winner") or "unavailable")
        winner_counts[winner] = winner_counts.get(winner, 0) + 1
        wrap = row.get("protocol", {}).get("v_wrap_count")
        key = str(wrap) if wrap is not None else "unavailable"
        wrap_counts[key] = wrap_counts.get(key, 0) + 1

    def subset_summary(items: list[dict[str, Any]]) -> dict[str, Any]:
        counts = {"local_c": 0, "external_board": 0, "tie": 0, "unavailable": 0}
        for item in items:
            name = str(item.get("winner") or "unavailable")
            counts[name] = counts.get(name, 0) + 1
        return {"case_count": len(items), "winner_counts": counts}

    by_model = {name: subset_summary([row for row in rows if row.get("model") == name]) for name in sorted({str(row.get("model")) for row in rows})}
    near_rows = [row for row in rows if (_finite(row.get("range_m")) or 0.0) <= 900.0]
    long_rows = [row for row in rows if (_finite(row.get("range_m")) or 0.0) >= 1000.0]
    return {
        "case_count": len(rows),
        "adjudicated_count": sum(bool(row.get("adjudication_available")) for row in rows),
        "winner_counts": winner_counts,
        "vertical_wrap_counts": wrap_counts,
        "vertical_wrap_case_count": sum(
            row.get("protocol", {}).get("v_wrap_count") not in (None, 0) for row in rows
        ),
        "all_legacy_vs_modular_byte_equal": bool(rows) and all(row.get("legacy_c", {}).get("byte_equal_to_modular") for row in rows),
        "local_c_vertical_mae_mm": _safe_mean(row.get("errors_vs_rk4", {}).get("local_c", {}).get("abs_v_mm") for row in rows),
        "external_board_vertical_mae_mm": _safe_mean(row.get("errors_vs_rk4", {}).get("external_board", {}).get("abs_v_mm") for row in rows),
        "local_c_vector_mae_mm": _safe_mean(row.get("errors_vs_rk4", {}).get("local_c", {}).get("vector_mm") for row in rows),
        "external_board_vector_mae_mm": _safe_mean(row.get("errors_vs_rk4", {}).get("external_board", {}).get("vector_mm") for row in rows),
        "by_model": by_model,
        "range_groups": {"0_900_m": subset_summary(near_rows), "1000_2000_m": subset_summary(long_rows)},
    }


def _load_all(path: Path | str | None = None) -> dict[str, Any]:
    """读取并裁决全部正式案例；任何错误均保留零设备 I/O 契约。"""
    try:
        connection = _open_readonly(path)
        try:
            cases = connection.execute("SELECT * FROM cases ORDER BY case_id").fetchall()
            rows = [_build_row(connection, case) for case in cases]
        finally:
            connection.close()
        summary = _group_summary(rows)
        counts = summary["winner_counts"]
        summary["verdict"] = (
            f"独立软件参考更支持当前C：C {counts['local_c']}，外板 {counts['external_board']}，"
            f"持平 {counts['tie']}；该结论不是实弹真值。"
        )
        return _readonly_result(
            success=True,
            summary=summary,
            rows=rows,
            database_path=str(Path(path or DATABASE_PATH).resolve()),
            reference_method=REFERENCE_METHOD,
            contracts={
                "case_key": "同一实发52B查询帧SHA-256",
                "protocol": "原始H/V保留；16位自然回绕周期为65536mm",
                "unwrap": "只用外板X/Y与52B光学参数选圈，禁止借用本地C",
                "coordinates": "三方统一为落点偏移：右/上为正，左/下为负；C/RK4瞄准修正各轴取反一次；Y显示轴单独处理",
                "winner": "以二维落点偏移向量到RK4落点的误差判定；差值不超过0.5mm视为整毫米量化持平",
                "truth_boundary": "RK4是独立软件参考，不是靶纸落点、测速和环境实测真值",
            },
        )
    except Exception as exc:
        return _readonly_result(success=False, error=str(exc), summary={}, rows=[])


def summary(path: Path | str | None = None) -> dict[str, Any]:
    """返回全部裁决摘要，不访问设备、不刷新任何算法缓存。"""
    result = _load_all(path)
    if not result.get("success"):
        return result
    return _readonly_result(
        success=True, summary=copy.deepcopy(result["summary"]),
        database_path=result["database_path"], reference_method=result["reference_method"],
        contracts=copy.deepcopy(result["contracts"]),
    )


def list_cases(
    limit: int = 200,
    offset: int = 0,
    model: str | None = None,
    winner: str | None = None,
    path: Path | str | None = None,
) -> dict[str, Any]:
    """分页返回裁决记录；模型和赢家筛选也只作用于内存副本。"""
    result = _load_all(path)
    if not result.get("success"):
        return result
    try:
        take = max(1, min(int(limit), 2000))
        skip = max(0, int(offset))
    except (TypeError, ValueError):
        return _readonly_result(success=False, error="分页参数必须是整数", rows=[])
    rows = result["rows"]
    model_name = str(model or "").strip().upper()
    winner_name = str(winner or "").strip().lower()
    if model_name and model_name != "ALL":
        rows = [row for row in rows if str(row.get("model") or "").upper() == model_name]
    if winner_name and winner_name != "all":
        rows = [row for row in rows if str(row.get("winner") or "").lower() == winner_name]
    return _readonly_result(
        success=True, total=len(rows), offset=skip, limit=take, rows=copy.deepcopy(rows[skip:skip + take]),
        reference_method=result["reference_method"], contracts=copy.deepcopy(result["contracts"]),
    )


def get_case(identifier: Any, path: Path | str | None = None) -> dict[str, Any]:
    """按案例 ID、TX SHA-256 或完整 TX 十六进制读取单条裁决详情。"""
    result = _load_all(path)
    if not result.get("success"):
        return result
    text = str(identifier or "").strip()
    compact_hex = "".join(char for char in text.upper() if char in "0123456789ABCDEF")
    row = next((item for item in result["rows"] if (
        str(item.get("case_id")) == text
        or str(item.get("tx_sha256") or "").lower() == text.lower()
        or (len(compact_hex) == 104 and "".join(str(item.get("tx_hex") or "").split()).upper() == compact_hex)
    )), None)
    if row is None:
        return _readonly_result(success=False, error="裁决缓存中没有该案例")
    return _readonly_result(
        success=True, case=copy.deepcopy(row), reference_method=result["reference_method"],
        contracts=copy.deepcopy(result["contracts"]),
    )
