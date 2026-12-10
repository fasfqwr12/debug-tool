from __future__ import annotations

import math
import statistics
import time
from typing import Any, Callable, Dict, Iterable, List, Optional


ReplayFn = Callable[[Dict[str, Any]], Dict[str, Any]]


def _num(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        out = float(value)
    except Exception:
        return None
    return out if math.isfinite(out) else None


def _first_num(*values: Any) -> Optional[float]:
    for value in values:
        n = _num(value)
        if n is not None:
            return n
    return None


def _int_or_none(value: Any) -> Optional[int]:
    n = _num(value)
    if n is None:
        return None
    return int(round(n))


def _metric(values: Iterable[Any]) -> Dict[str, Any]:
    nums = [float(v) for v in (_num(v) for v in values) if v is not None]
    if not nums:
        return {"n": 0, "min": None, "median": None, "max": None, "mean": None, "abs_median": None}
    return {
        "n": len(nums),
        "min": round(min(nums), 3),
        "median": round(float(statistics.median(nums)), 3),
        "max": round(max(nums), 3),
        "mean": round(sum(nums) / len(nums), 3),
        "abs_median": round(float(statistics.median([abs(v) for v in nums])), 3),
    }


def _issue_from_summary(summary: Dict[str, Any]) -> str:
    front_abs = _num((summary.get("front_delta_x10") or {}).get("abs_median")) or 0.0
    fw_dll_abs = _num((summary.get("fw_minus_dll_cal_mm") or {}).get("abs_median")) or 0.0
    dll_err_abs = _num((summary.get("dll_error_mm") or {}).get("abs_median")) or 0.0
    comp_abs = _num((summary.get("target_comp_delta_mm") or {}).get("abs_median")) or 0.0
    if front_abs >= 8.0:
        return "front_coordinate_delta"
    if fw_dll_abs >= 500.0:
        return "physical_alignment_or_firmware_distance_delta"
    if dll_err_abs >= 500.0 and comp_abs < 200.0:
        return "target_compensation_too_small_for_residual"
    if dll_err_abs >= 500.0:
        return "dll_model_residual_large"
    return "ok_or_small_residual"


class I2AccuracyClosureProbe:
    """Compare firmware DB fields with current DLL replay output."""

    def __init__(self, replay_fn: ReplayFn):
        self.replay_fn = replay_fn

    def analyze_rows(
        self,
        rows: Iterable[Dict[str, Any]],
        *,
        filter_mode: int = 0,
        include_trace: bool = False,
        trace_tail_chars: int = 800,
        max_detail_rows: int = 300,
    ) -> Dict[str, Any]:
        started = time.perf_counter()
        detail: List[Dict[str, Any]] = []
        skipped_no_wave = 0
        skipped_replay = 0
        dll_meta: Dict[str, Any] = {}

        for row in rows or []:
            if not isinstance(row, dict):
                continue
            if not row.get("wave_b64"):
                skipped_no_wave += 1
                continue

            inp = dict(row)
            inp["db_id"] = row.get("id", row.get("db_id"))
            inp["dll_filter_mode"] = int(filter_mode or 0)
            replay = self.replay_fn(inp)
            out = dict((replay or {}).get("output") or {})
            if not replay or not replay.get("success") or not out:
                skipped_replay += 1
                continue

            if not dll_meta:
                dll_meta = {
                    "algo_version": replay.get("algo_version") or replay.get("dll_version"),
                    "algo_summary": replay.get("algo_summary"),
                    "algo_build_stamp": replay.get("algo_build_stamp") or replay.get("dll_build_stamp"),
                    "dll_path": replay.get("dll_path"),
                    "filter_mode": replay.get("filter_mode"),
                    "filter_name": replay.get("filter_name"),
                }

            fw_dist = _first_num(row.get("distance_mm"), row.get("cal_dist_mm"), row.get("range_mm"))
            fw_uncal = _first_num(row.get("uncal_distance_mm"), row.get("uncal_dist_mm"))
            true_mm = _first_num(row.get("actual_pos_mm"), row.get("target_mm"), row.get("true_mm"))
            dll_cal = _first_num(out.get("wave_raw_dist_mm"), out.get("wave_est_dist_mm"), out.get("distance_mm"))
            dll_uncal = _first_num(out.get("wave_raw_uncal_dist_mm"), out.get("wave_est_uncal_dist_mm"), out.get("uncal_dist_mm"))
            fw_front = _first_num(row.get("front_x10"))
            dll_front = _first_num(out.get("front_x10"))
            fw_peak = _first_num(row.get("peak_pos"), row.get("peak_index"))
            dll_peak = _first_num(out.get("peak_index"))
            fw_pulse = _first_num(row.get("pulse_width"))
            dll_pulse = _first_num(out.get("pulse_width"))
            stage = _int_or_none(_first_num(row.get("stage"), row.get("force_stage"), out.get("stage"), out.get("stage_id")))

            item = {
                "id": row.get("id", row.get("db_id")),
                "session_id": row.get("session_id"),
                "target_mm": true_mm,
                "fw_dist_mm": fw_dist,
                "fw_uncal_mm": fw_uncal,
                "dll_cal_mm": dll_cal,
                "dll_uncal_mm": dll_uncal,
                "target_comp_delta_mm": None if dll_cal is None or dll_uncal is None else round(float(dll_cal) - float(dll_uncal), 3),
                "fw_error_mm": None if fw_dist is None or true_mm is None else round(float(fw_dist) - float(true_mm), 3),
                "dll_error_mm": None if dll_cal is None or true_mm is None else round(float(dll_cal) - float(true_mm), 3),
                "fw_minus_dll_cal_mm": None if fw_dist is None or dll_cal is None else round(float(fw_dist) - float(dll_cal), 3),
                "fw_minus_dll_uncal_mm": None if fw_dist is None or dll_uncal is None else round(float(fw_dist) - float(dll_uncal), 3),
                "stage": stage,
                "freq_raw": _int_or_none(_first_num(out.get("runtime_freq_raw"), row.get("freq_raw"))),
                "add_num_wave": _int_or_none(_first_num(out.get("runtime_add_num_wave"), row.get("add_num_wave"))),
                "wave_count": _int_or_none(_first_num(out.get("wave_count"), row.get("wave_count"))),
                "fw_front_x10": fw_front,
                "dll_front_x10": dll_front,
                "front_delta_x10": None if fw_front is None or dll_front is None else round(float(fw_front) - float(dll_front), 3),
                "fw_peak_index": fw_peak,
                "dll_peak_index": dll_peak,
                "peak_delta": None if fw_peak is None or dll_peak is None else round(float(fw_peak) - float(dll_peak), 3),
                "fw_pulse_width": fw_pulse,
                "dll_pulse_width": dll_pulse,
                "pulse_delta": None if fw_pulse is None or dll_pulse is None else round(float(fw_pulse) - float(dll_pulse), 3),
                "reject_code": out.get("reject_code"),
                "reject_reason": out.get("reject_reason"),
            }
            if include_trace:
                text = replay.get("dll_trace_text") or out.get("dll_trace_text") or ""
                item["trace_tail"] = text[-max(0, int(trace_tail_chars or 0)):]
            detail.append(item)

        detail.sort(key=lambda r: (int(r.get("session_id") or 0), int(r.get("id") or 0)))
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for item in detail:
            groups.setdefault(str(item.get("stage") if item.get("stage") is not None else "unknown"), []).append(item)

        summary_by_stage = []
        for key in sorted(groups, key=lambda k: int(k) if str(k).lstrip("-").isdigit() else 999):
            items = groups[key]
            summary = {
                "stage": key,
                "count": len(items),
                "fw_error_mm": _metric(item.get("fw_error_mm") for item in items),
                "dll_error_mm": _metric(item.get("dll_error_mm") for item in items),
                "fw_minus_dll_cal_mm": _metric(item.get("fw_minus_dll_cal_mm") for item in items),
                "front_delta_x10": _metric(item.get("front_delta_x10") for item in items),
                "pulse_delta": _metric(item.get("pulse_delta") for item in items),
                "target_comp_delta_mm": _metric(item.get("target_comp_delta_mm") for item in items),
            }
            summary["likely_issue"] = _issue_from_summary(summary)
            summary_by_stage.append(summary)

        issue_rank = {
            "front_coordinate_delta": 0,
            "physical_alignment_or_firmware_distance_delta": 1,
            "target_compensation_too_small_for_residual": 2,
            "dll_model_residual_large": 3,
            "ok_or_small_residual": 9,
        }
        primary_issue = "ok_or_small_residual"
        if summary_by_stage:
            primary_issue = sorted(
                [s.get("likely_issue") for s in summary_by_stage],
                key=lambda v: issue_rank.get(str(v), 8),
            )[0]

        return {
            "success": True,
            "input_contract": "range_snapshots.wave_b64 + DB firmware fields",
            "replay_contract": "core.algo_dll_runner.run_i2_wave_replay_dll",
            "dll_distance_contract": "wave_raw_dist_mm/wave_raw_uncal_dist_mm are C core out.cal_dist_mm/out.uncal_dist_mm; wave_est_* are fallback only",
            "count": len(detail),
            "returned": min(len(detail), int(max_detail_rows or 0)) if max_detail_rows else len(detail),
            "skipped_no_wave": skipped_no_wave,
            "skipped_replay": skipped_replay,
            "primary_issue": primary_issue,
            "summary_by_stage": summary_by_stage,
            "dll_meta": dll_meta,
            "rows": detail[: int(max_detail_rows or len(detail))] if max_detail_rows else detail,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
        }
