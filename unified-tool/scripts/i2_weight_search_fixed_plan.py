from __future__ import annotations

import argparse
import ctypes
import json
import random
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.algo_dll_runner import I2AccumMonitor, I2AccumStep, I2WaveOut, _load_i2_dll
from scripts.tof_algo_pk_metric_closure import (
    _accumulate,
    _final_trial_metrics,
    _load_session_rows,
    _u16_array,
)


DEFAULT_DB = ROOT / "data" / "i2_debug.db"
LABELS = {64: "170", 65: "570", 66: "1400", 67: "air", 68: "1250"}
EXPECTED = {64: "accept", 65: "accept", 66: "accept", 67: "reject", 68: "accept"}


@dataclass(frozen=True)
class Strategy:
    name: str
    filter_mode: int
    min_step: int
    fast_min_step: int
    score_min: int
    fast_score_min: int
    z_min: float
    fast_z_min: float
    stage_min: float
    fast_stage_min: float
    gap_min: float
    fast_gap_min: float
    score_gap_min: int
    fast_score_gap_min: int
    horizontal_min: float
    fast_horizontal_min: float
    stability_min: float
    fast_stability_min: float
    target_stage_preset: str = "default"


def pct(values: Sequence[float], points: Sequence[int] = (0, 10, 25, 50, 75, 90, 95, 99, 100)) -> Dict[int, Optional[float]]:
    vals = sorted(float(v) for v in values if v is not None)
    if not vals:
        return {p: None for p in points}
    return {p: vals[round((len(vals) - 1) * p / 100)] for p in points}


def mean(values: Sequence[float]) -> Optional[float]:
    vals = [float(v) for v in values if v is not None]
    return statistics.mean(vals) if vals else None


def fnum(value: Optional[float], nd: int = 3) -> str:
    if value is None:
        return "NA"
    return f"{float(value):.{nd}f}"


def is_target_peak(session_id: int, peak: int) -> bool:
    if session_id == 68:
        return abs(int(peak) - 584) <= 2
    return session_id != 67 and int(peak) >= 25


def decision_for(row: Dict[str, Any], strategy: Strategy) -> bool:
    step = int(row["used_count"])
    selected_score = float(row["selected_score"])
    selected_z = float(row["selected_z"])
    pk1_score = int(row["pk1_score"])
    stage_total = float(row["pk1_stage_total"])
    stage_gap = float(row["stage_total_gap"])
    score_gap = int(row["score_gap"])
    horizontal_gap = float(row["horizontal_gap"])
    stability_gap = float(row["stability_gap"])
    final_gate = int(row["final_gate"]) != 0
    valid_hit = int(row["pk1_valid_hit"])
    valid_tail = int(row["pk1_valid_tail"])
    pk_hit = int(row["pk1_hit"])
    pk_tail = int(row["pk1_tail"])
    peak = int(row["pk1_peak"])

    if not final_gate or peak < 25:
        return False

    # Strong single-frame release: keep it rare and late enough to avoid matched-filter air spikes.
    if (
        step >= strategy.fast_min_step
        and selected_score >= strategy.fast_score_min
        and selected_z >= strategy.fast_z_min
        and stage_total >= strategy.fast_stage_min
        and stage_gap >= strategy.fast_gap_min
        and score_gap >= strategy.fast_score_gap_min
        and horizontal_gap >= strategy.fast_horizontal_min
        and stability_gap >= strategy.fast_stability_min
        and valid_hit >= 2
        and valid_tail >= 2
    ):
        return True

    if step < strategy.min_step:
        return False
    if pk_hit < 5 or pk_tail < 3:
        return False
    if valid_hit < 3 and valid_tail < 3:
        return False
    if pk1_score < strategy.score_min:
        return False
    if selected_z < strategy.z_min:
        return False
    if stage_total < strategy.stage_min:
        return False
    if stage_gap < strategy.gap_min:
        return False
    if score_gap < strategy.score_gap_min:
        return False
    if horizontal_gap < strategy.horizontal_min:
        return False
    if stability_gap < strategy.stability_min:
        return False
    return True


def build_plans(rows_by_session: Dict[int, List[Tuple[int, List[int]]]], sessions: Sequence[int], trials: int, max_accum: int, seed: int) -> Dict[int, List[List[int]]]:
    rng = random.Random(seed)
    plans: Dict[int, List[List[int]]] = {}
    for sid in sessions:
        rows = rows_by_session[sid]
        n = min(max_accum, len(rows))
        plans[sid] = [rng.sample(range(len(rows)), n) for _ in range(trials)]
    return plans


def collect_rows(
    lib: Any,
    rows_by_session: Dict[int, List[Tuple[int, List[int]]]],
    plans: Dict[int, List[List[int]]],
    sessions: Sequence[int],
    filter_mode: int,
) -> Dict[int, List[List[Dict[str, Any]]]]:
    lib.i2_wave_replay_set_filter_mode(int(filter_mode))
    by_session: Dict[int, List[List[Dict[str, Any]]]] = {}
    for sid in sessions:
        trials: List[List[Dict[str, Any]]] = []
        for trial, picks in enumerate(plans[sid]):
            mon = I2AccumMonitor()
            lib.i2_wave_replay_accum_monitor_reset(ctypes.byref(mon))
            acc: Optional[List[int]] = None
            used_ids: List[int] = []
            step_metrics: List[Dict[str, Any]] = []
            for step_no, row_idx in enumerate(picks, start=1):
                mid, wave = rows_by_session[sid][row_idx]
                used_ids.append(mid)
                acc = _accumulate(acc, wave)
                arr = _u16_array(acc)
                out = I2WaveOut()
                step = I2AccumStep()
                lib.i2_wave_replay_run(arr, ctypes.c_uint16(len(acc)), ctypes.byref(out))
                lib.i2_wave_replay_accum_monitor_update(
                    ctypes.byref(mon),
                    ctypes.byref(out),
                    ctypes.c_int32(step_no - 1),
                    ctypes.c_int32(step_no),
                    ctypes.byref(step),
                )
                row, _ = _final_trial_metrics(sid, LABELS.get(sid, str(sid)), trial, EXPECTED.get(sid, "accept"), list(used_ids), out, step, mon, 0)
                row["session"] = sid
                row["trial"] = trial
                row["used_count"] = step_no
                row["measure_ids"] = " ".join(str(x) for x in used_ids)
                row["target_peak_ok"] = int(is_target_peak(sid, int(row["selected_peak"])))
                step_metrics.append(row)
            trials.append(step_metrics)
        by_session[sid] = trials
    return by_session


def evaluate_strategy(data: Dict[int, List[List[Dict[str, Any]]]], strategy: Strategy, sessions: Sequence[int]) -> Dict[str, Any]:
    summary: Dict[int, Dict[str, Any]] = {}
    failures: List[Dict[str, Any]] = []
    for sid in sessions:
        expected = EXPECTED.get(sid, "accept")
        accepts = 0
        successes = 0
        target_peak_ok = 0
        stops: List[int] = []
        accepted_rows: List[Dict[str, Any]] = []
        for trial_rows in data[sid]:
            chosen: Optional[Dict[str, Any]] = None
            for row in trial_rows:
                if decision_for(row, strategy):
                    chosen = row
                    break
            decision = "accept" if chosen is not None else "reject"
            if chosen is None:
                chosen = trial_rows[-1]
            success = decision == expected
            accepts += int(decision == "accept")
            successes += int(success)
            stops.append(int(chosen["used_count"]))
            if sid != 67 and decision == "accept" and is_target_peak(sid, int(chosen["selected_peak"])):
                target_peak_ok += 1
            if decision == "accept":
                accepted_rows.append(chosen)
            if not success and len(failures) < 20:
                failures.append({
                    "session": sid,
                    "label": LABELS.get(sid, str(sid)),
                    "trial": int(chosen["trial"]),
                    "decision": decision,
                    "step": int(chosen["used_count"]),
                    "peak": int(chosen["selected_peak"]),
                    "z": float(chosen["selected_z"]),
                    "score": int(chosen["selected_score"]),
                    "pk1_score": int(chosen["pk1_score"]),
                    "stage_total": float(chosen["pk1_stage_total"]),
                    "stage_gap": float(chosen["stage_total_gap"]),
                    "score_gap": int(chosen["score_gap"]),
                    "ids": chosen["measure_ids"],
                })
        n = len(data[sid])
        summary[sid] = {
            "expected": expected,
            "trials": n,
            "success": successes,
            "accepts": accepts,
            "false_accepts": accepts if expected == "reject" else 0,
            "misses": n - accepts if expected == "accept" else 0,
            "avg_stop": mean(stops),
            "p90_stop": pct(stops).get(90),
            "target_peak_ok": target_peak_ok if expected == "accept" else None,
            "accepted_z_p10": pct([float(r["selected_z"]) for r in accepted_rows]).get(10),
            "accepted_stage_p10": pct([float(r["pk1_stage_total"]) for r in accepted_rows]).get(10),
        }
    total_success = sum(s["success"] for s in summary.values())
    total_trials = sum(s["trials"] for s in summary.values())
    false_accepts = sum(s["false_accepts"] for s in summary.values())
    misses = sum(s["misses"] for s in summary.values())
    target_avg_stop = mean([summary[sid]["avg_stop"] for sid in sessions if EXPECTED.get(sid) == "accept"])
    score = (
        total_success * 10000
        - false_accepts * 50000
        - misses * 8000
        - (target_avg_stop or 12) * 100
    )
    return {
        "strategy": strategy.__dict__,
        "summary": summary,
        "score": score,
        "total_success": total_success,
        "total_trials": total_trials,
        "false_accepts": false_accepts,
        "misses": misses,
        "target_avg_stop": target_avg_stop,
        "failures": failures,
    }


def strategy_grid(filter_mode: int, mode_name: str) -> List[Strategy]:
    # Small, defensible grid. The expensive part is not DLL replay but rescanning
    # every step for every strategy; keep this set focused on plausible gates.
    presets = [
        # name, min_step, score_min, z_min, stage_min, gap_min, score_gap_min, horizontal_min, stability_min
        ("balanced", 5, 74, 5.0, 78.0, 20.0, 18, 30.0, 15.0),
        ("stable", 6, 74, 5.0, 78.0, 24.0, 20, 35.0, 20.0),
        ("strict_gap", 6, 76, 5.2, 80.0, 28.0, 24, 40.0, 20.0),
        ("strict_stable", 6, 78, 5.2, 80.0, 24.0, 24, 35.0, 28.0),
        ("late_safe", 7, 76, 5.0, 78.0, 24.0, 20, 35.0, 20.0),
        ("high_z", 5, 72, 5.8, 78.0, 18.0, 18, 30.0, 15.0),
        ("high_stage", 5, 72, 5.0, 84.0, 20.0, 18, 30.0, 15.0),
        ("no_fast_safe", 6, 74, 5.0, 78.0, 22.0, 20, 35.0, 18.0),
    ]
    out: List[Strategy] = []
    for preset in presets:
        pname, min_step, score_min, z_min, stage_min, gap_min, score_gap_min, horizontal_min, stability_min = preset
        for fast_enabled in (0, 1):
            out.append(Strategy(
                name=f"{mode_name}_{pname}_{'fast' if fast_enabled else 'nofast'}",
                filter_mode=filter_mode,
                min_step=min_step,
                fast_min_step=max(4, min_step - 1) if fast_enabled else 99,
                score_min=score_min,
                fast_score_min=max(48, score_min - 20),
                z_min=z_min,
                fast_z_min=max(7.2, z_min + 1.2),
                stage_min=stage_min,
                fast_stage_min=max(82.0, stage_min + 3.0),
                gap_min=gap_min,
                fast_gap_min=max(34.0, gap_min + 10.0),
                score_gap_min=score_gap_min,
                fast_score_gap_min=max(34, score_gap_min + 12),
                horizontal_min=horizontal_min,
                fast_horizontal_min=max(45.0, horizontal_min + 10.0),
                stability_min=stability_min,
                fast_stability_min=max(32.0, stability_min + 12.0),
                target_stage_preset=pname,
            ))
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--sessions", nargs="+", type=int, default=[67, 68])
    ap.add_argument("--trials", type=int, default=500)
    ap.add_argument("--max-accum", type=int, default=12)
    ap.add_argument("--seed", type=int, default=20260515)
    ap.add_argument("--top", type=int, default=30)
    ap.add_argument("--out", default=str(ROOT / "data" / "i2_weight_search_fixed_plan.json"))
    args = ap.parse_args(argv)

    rows_by_session = {sid: _load_session_rows(Path(args.db), sid) for sid in args.sessions}
    plans = build_plans(rows_by_session, args.sessions, args.trials, args.max_accum, args.seed)
    lib, _, _ = _load_i2_dll()

    all_results: List[Dict[str, Any]] = []
    for filter_mode, mode_name in ((0, "none"), (2, "fir3"), (3, "matched")):
        data = collect_rows(lib, rows_by_session, plans, args.sessions, filter_mode)
        candidates = strategy_grid(filter_mode, mode_name)
        for strategy in candidates:
            all_results.append(evaluate_strategy(data, strategy, args.sessions))

    all_results.sort(key=lambda r: (
        r["false_accepts"],
        r["misses"],
        r["target_avg_stop"] if r["target_avg_stop"] is not None else 99,
        -r["total_success"],
    ))
    top = all_results[: int(args.top)]
    output = {
        "seed": args.seed,
        "sessions": args.sessions,
        "trials": args.trials,
        "max_accum": args.max_accum,
        "plan_first": {
            str(sid): " ".join(str(rows_by_session[sid][i][0]) for i in plans[sid][0])
            for sid in args.sessions
        },
        "top": top,
    }
    Path(args.out).write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"OUT {args.out}")
    for rank, result in enumerate(top[:10], start=1):
        st = result["strategy"]
        print(
            f"#{rank} {st['name']} false={result['false_accepts']} miss={result['misses']} "
            f"target_avg_stop={fnum(result['target_avg_stop'])} success={result['total_success']}/{result['total_trials']}"
        )
        for sid, row in result["summary"].items():
            print(
                f"  sid={sid} {LABELS.get(int(sid), sid)} accept={row['accepts']}/{row['trials']} "
                f"success={row['success']}/{row['trials']} avg_stop={fnum(row['avg_stop'])} "
                f"p90_stop={fnum(row['p90_stop'])} target_ok={row['target_peak_ok']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
