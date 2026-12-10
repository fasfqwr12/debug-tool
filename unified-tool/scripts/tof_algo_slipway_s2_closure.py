"""
Slipway S2-only closure for i2 peak-selection.

This is deliberately separate from the generic PK metric runner because slipway
sessions contain many physical distances. Randomly accumulating rows across
different positions is not a valid firmware-like check. This runner:

- filters range_snapshots to stage=2;
- groups rows by actual_pos_mm / target_mm / distance_mm;
- checks single final snapshots for wrong-accept peak selection;
- optionally replays same-position no-replacement accumulation as a stress
  guard, never mixing different physical positions.
"""
from __future__ import annotations

import argparse
import csv
import ctypes
import random
import sqlite3
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import core.algo_dll_runner as algo_dll_runner  # noqa: E402
from core.i2_algo_storage import I2_ALGO_DATA_DIR  # noqa: E402
from scripts import tof_algo_pk_metric_closure as pk  # noqa: E402

DEFAULT_DB = ROOT / "data" / "i2_debug.db"
DEFAULT_OUT_DIR = I2_ALGO_DATA_DIR / "slipway_s2_grouped"
DEFAULT_SESSIONS = [99, 101, 123, 125, 140, 141, 142, 168, 169]


def _pos_key(row: Dict[str, Any]) -> int:
    for key in ("actual_pos_mm", "target_mm", "distance_mm"):
        value = row.get(key)
        if value is None:
            continue
        try:
            return int(round(float(value)))
        except Exception:
            continue
    return 0


def _load_s2_rows(db_path: Path, session_id: int) -> List[Dict[str, Any]]:
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    rows = con.execute(
        """
        select rs.*, ds.project_name
        from range_snapshots rs
        left join debug_sessions ds on ds.id = rs.session_id
        where rs.session_id=?
          and rs.stage=2
          and rs.wave_b64 is not null
          and rs.wave_b64 != ''
        order by coalesce(rs.actual_pos_mm, rs.target_mm, rs.distance_mm), rs.id
        """,
        (int(session_id),),
    ).fetchall()
    con.close()

    out: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["source_table"] = "range_snapshots"
        item["measure_ref"] = f"rs:{int(item['id'])}"
        item["peak_index"] = item.get("peak_pos")
        wave = pk._decode_wave_b64(str(item.get("wave_b64") or ""))
        item["wave"] = pk._strip_wave_meta_words(wave, item)
        out.append(item)
    return out


def _u16_array(values: Sequence[int]):
    n = len(values)
    return (ctypes.c_uint16 * n)(*[max(0, min(65535, int(v))) for v in values])


def _accumulate(acc: Optional[List[int]], wave: Sequence[int]) -> List[int]:
    if acc is None:
        return list(wave)
    if len(acc) < len(wave):
        acc.extend([0] * (len(wave) - len(acc)))
    for i, value in enumerate(wave):
        acc[i] += int(value)
    return acc


def _run_one(lib: Any, wave: Sequence[int], row: Dict[str, Any]) -> pk.I2WaveOut:
    pk._set_runtime_context(lib, row)
    arr = _u16_array(wave)
    out = pk.I2WaveOut()
    lib.i2_wave_replay_run(arr, ctypes.c_uint16(len(wave)), ctypes.byref(out))
    return out


def _peak_ok(peak: int, record_peak: int, tol: int) -> bool:
    return abs(int(peak) - int(record_peak)) <= int(tol)


def _write_csv(path: Path, rows: List[Dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8-sig")
        return
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def run(args: argparse.Namespace) -> int:
    if args.dll:
        dll_path = Path(args.dll).resolve()
        if not dll_path.exists():
            print(f"--dll not found: {dll_path}")
            return 2
        algo_dll_runner.I2_DLL_PATH = dll_path

    lib, _dll_path, version = algo_dll_runner._load_i2_dll()
    lib.i2_wave_replay_set_filter_mode(int(args.filter_mode))

    rng = random.Random(int(args.seed))
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    summary_rows: List[Dict[str, Any]] = []
    single_rows: List[Dict[str, Any]] = []
    trial_rows: List[Dict[str, Any]] = []

    for session_id in args.sessions:
        rows = _load_s2_rows(Path(args.db), int(session_id))
        groups: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
        for row in rows:
            groups[_pos_key(row)].append(row)

        single_total = single_accept = single_reject = 0
        single_correct_accept = single_wrong_accept = 0

        for pos, group_rows in groups.items():
            for row in group_rows:
                out = _run_one(lib, row["wave"], row)
                record_peak = int(row.get("peak_pos") or row.get("peak_index") or -999)
                decision = "accept" if int(out.final_gate) else "reject"
                ok = _peak_ok(int(out.peak_index), record_peak, int(args.peak_tol))
                wrong_accept = decision == "accept" and not ok
                single_total += 1
                single_accept += int(decision == "accept")
                single_reject += int(decision == "reject")
                single_correct_accept += int(decision == "accept" and ok)
                single_wrong_accept += int(wrong_accept)
                single_rows.append(
                    {
                        "session": int(session_id),
                        "pos": int(pos),
                        "id": int(row["id"]),
                        "record_peak": record_peak,
                        "record_dist": row.get("distance_mm"),
                        "record_add": row.get("add_num_wave"),
                        "freq": row.get("freq_raw"),
                        "decision": decision,
                        "peak": int(out.peak_index),
                        "peak_ok": int(ok),
                        "wrong_accept": int(wrong_accept),
                        "score": int(out.score),
                        "margin": int(out.signal_margin),
                        "z": round(int(out.z_like_x100) / 100.0, 3),
                        "ncc": int(out.ncc_x10000),
                        "cand0_idx": int(out.cand_idx[0]),
                        "cand0_margin": int(out.cand_margin[0]),
                        "cand1_idx": int(out.cand_idx[1]),
                        "cand1_margin": int(out.cand_margin[1]),
                    }
                )

        group_trials = group_accept = group_correct_accept = 0
        group_reject = group_wrong_accept = 0
        stop_steps: List[int] = []
        for pos, group_rows in groups.items():
            sample_n = min(int(args.max_accum), len(group_rows))
            if sample_n <= 0:
                continue
            for trial in range(int(args.trials)):
                if len(group_rows) == 1:
                    picks = [0]
                else:
                    picks = rng.sample(range(len(group_rows)), sample_n)
                mon = pk.I2AccumMonitor()
                lib.i2_wave_replay_accum_monitor_reset(ctypes.byref(mon))
                acc: Optional[List[int]] = None
                final_out: Optional[pk.I2WaveOut] = None
                final_step: Optional[pk.I2AccumStep] = None
                used_ids: List[int] = []
                record_peaks: List[int] = []

                for step_no, idx in enumerate(picks, start=1):
                    row = group_rows[idx]
                    used_ids.append(int(row["id"]))
                    record_peaks.append(int(row.get("peak_pos") or row.get("peak_index") or -999))
                    acc = _accumulate(acc, row["wave"])
                    out = _run_one(lib, acc, row)
                    step = pk.I2AccumStep()
                    lib.i2_wave_replay_accum_monitor_update(
                        ctypes.byref(mon),
                        ctypes.byref(out),
                        ctypes.c_int32(step_no - 1),
                        ctypes.c_int32(step_no),
                        ctypes.byref(step),
                    )
                    final_out = out
                    final_step = step
                    if int(step.decision) == 1 and not args.no_stop:
                        break

                if final_out is None or final_step is None:
                    continue
                record_peak = int(round(statistics.median(record_peaks))) if record_peaks else -999
                decision = "accept" if int(final_step.decision) == 1 else "reject"
                ok = _peak_ok(int(final_step.peak_idx), record_peak, int(args.peak_tol))
                wrong_accept = decision == "accept" and not ok
                group_trials += 1
                group_accept += int(decision == "accept")
                group_correct_accept += int(decision == "accept" and ok)
                group_reject += int(decision == "reject")
                group_wrong_accept += int(wrong_accept)
                stop_steps.append(int(final_step.acc_total))
                trial_rows.append(
                    {
                        "session": int(session_id),
                        "pos": int(pos),
                        "trial": int(trial),
                        "n_rows": len(group_rows),
                        "sample_n": sample_n,
                        "decision": decision,
                        "peak": int(final_step.peak_idx),
                        "record_peak_median": record_peak,
                        "peak_ok": int(ok),
                        "wrong_accept": int(wrong_accept),
                        "stop_step": int(final_step.acc_total),
                        "reason": pk.i2_accum_reason_name(int(final_step.decision_reason))
                        if decision == "accept"
                        else "max_accum_exhausted",
                        "score": int(final_step.score),
                        "out_score": int(final_out.score),
                        "margin": int(final_out.signal_margin),
                        "z": round(int(final_out.z_like_x100) / 100.0, 3),
                        "used_ids": " ".join(str(x) for x in used_ids),
                    }
                )

        summary_rows.append(
            {
                "session": int(session_id),
                "s2_rows": len(rows),
                "s2_groups": len(groups),
                "single_total": single_total,
                "single_accept": single_accept,
                "single_correct_accept": single_correct_accept,
                "single_reject": single_reject,
                "single_wrong_accept": single_wrong_accept,
                "single_wrong_accept_rate": round(single_wrong_accept / max(1, single_accept), 4),
                "group_trials": group_trials,
                "group_accept": group_accept,
                "group_correct_accept": group_correct_accept,
                "group_reject": group_reject,
                "group_wrong_accept": group_wrong_accept,
                "group_wrong_accept_rate": round(group_wrong_accept / max(1, group_accept), 4),
                "group_accept_rate": round(group_accept / max(1, group_trials), 4),
                "avg_stop": round(sum(stop_steps) / len(stop_steps), 2) if stop_steps else 0,
            }
        )

    prefix = out_dir / f"slipway_s2_grouped_{int(time.time())}"
    summary_path = Path(str(prefix) + "_summary.csv")
    single_path = Path(str(prefix) + "_single.csv")
    trials_path = Path(str(prefix) + "_trials.csv")
    _write_csv(summary_path, summary_rows)
    _write_csv(single_path, single_rows)
    _write_csv(trials_path, trial_rows)

    print(f"version {version}")
    print(f"SUMMARY {summary_path}")
    print(f"SINGLE  {single_path}")
    print(f"TRIALS  {trials_path}")
    for row in summary_rows:
        print(row)
    return 0


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Slipway S2-only grouped closure")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--sessions", nargs="+", type=int, default=DEFAULT_SESSIONS)
    parser.add_argument("--trials", type=int, default=100)
    parser.add_argument("--max-accum", type=int, default=12)
    parser.add_argument("--seed", type=int, default=20260527)
    parser.add_argument("--peak-tol", type=int, default=3)
    parser.add_argument("--filter-mode", type=int, default=0)
    parser.add_argument("--dll", default="")
    parser.add_argument("--no-stop", action="store_true")
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
