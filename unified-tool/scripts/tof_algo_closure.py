from __future__ import annotations

import argparse
import csv
import os
import sqlite3
import statistics
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.algo_dll_runner import (  # noqa: E402
    algo_dll_reload,
    build_i2_wave_replay_dll,
    run_i2_wave_replay_dll,
)
from core.i2_algo_storage import I2_ALGO_DATA_DIR  # noqa: E402


DEFAULT_DB = ROOT / "data" / "i2_debug.db"
DEFAULT_OUT_DIR = I2_ALGO_DATA_DIR / "filter_sweeps"


def _load_rows(db_path: Path, limit: int = 0) -> List[Dict[str, Any]]:
    sql = (
        "select * from debug_measures "
        "where wave_b64 is not null and length(wave_b64)>0 "
        "order by id asc"
    )
    if limit > 0:
        sql += f" limit {int(limit)}"
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in con.execute(sql).fetchall()]
    finally:
        con.close()


def _median(rows: Iterable[Dict[str, Any]], key: str) -> Optional[float]:
    vals: List[float] = []
    for row in rows:
        value = row.get(key)
        try:
            if value is not None and value != "":
                vals.append(float(value))
        except (TypeError, ValueError):
            pass
    return statistics.median(vals) if vals else None


def _mean(rows: Iterable[Dict[str, Any]], key: str) -> Optional[float]:
    vals: List[float] = []
    for row in rows:
        value = row.get(key)
        try:
            if value is not None and value != "":
                vals.append(float(value))
        except (TypeError, ValueError):
            pass
    return (sum(vals) / len(vals)) if vals else None


def _pct(num: int, den: int) -> float:
    return (100.0 * float(num) / float(den)) if den else 0.0


def _run_sweep(rows: List[Dict[str, Any]], modes: List[tuple[int, str]]) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    for mode_id, mode_name in modes:
        started = time.perf_counter()
        for row in rows:
            inp = dict(row)
            inp["db_id"] = row.get("id")
            inp["dll_filter_mode"] = mode_id
            dll_run = run_i2_wave_replay_dll(inp)
            out = dll_run.get("output") or {}
            peak_delta = None
            if row.get("peak_index") is not None and out.get("peak_index") is not None:
                peak_delta = int(out.get("peak_index")) - int(row.get("peak_index"))
            results.append(
                {
                    "mode": mode_name,
                    "mode_id": mode_id,
                    "db_id": row.get("id"),
                    "session_id": row.get("session_id"),
                    "record_anomaly": row.get("anomaly_code"),
                    "record_success": row.get("success"),
                    "record_distance_mm": row.get("distance_mm"),
                    "record_peak_index": row.get("peak_index"),
                    "record_front_x10": row.get("front_x10"),
                    "record_width": row.get("pulse_width"),
                    "record_amp": row.get("amplitude"),
                    "record_baseline": row.get("baseline"),
                    "ok": bool(dll_run.get("success")),
                    "elapsed_ms": dll_run.get("elapsed_ms"),
                    "dll_version": dll_run.get("dll_version"),
                    "filter_name": out.get("filter_name"),
                    "final_gate": out.get("final_gate"),
                    "decision": out.get("decision"),
                    "reject_reason": out.get("reject_reason"),
                    "final_score": out.get("final_score"),
                    "candidate_count": out.get("candidate_count"),
                    "selected_candidate": out.get("selected_candidate"),
                    "candidate_score": out.get("candidate_score"),
                    "candidate_prominence": out.get("candidate_prominence"),
                    "candidate_width_x100": out.get("candidate_width_x100"),
                    "multi_peak_ratio_x100": out.get("multi_peak_ratio_x100"),
                    "peak_index": out.get("peak_index"),
                    "front_x10": out.get("front_x10"),
                    "cfd_x10": out.get("cfd_x10"),
                    "centroid_x10": out.get("centroid_x10"),
                    "pickoff_x10": out.get("pickoff_x10"),
                    "pulse_width": out.get("pulse_width"),
                    "amplitude": out.get("amplitude"),
                    "baseline": out.get("baseline"),
                    "noise_med": out.get("noise_med"),
                    "noise_mad": out.get("noise_mad"),
                    "signal_margin": out.get("signal_margin"),
                    "adaptive_thr": out.get("adaptive_thr"),
                    "z_like": out.get("z_like"),
                    "signal_gate": out.get("signal_gate"),
                    "shape_gate": out.get("shape_gate"),
                    "saturation": out.get("saturation"),
                    "wave_est_uncal_dist_mm": out.get("wave_est_uncal_dist_mm"),
                    "peak_delta": peak_delta,
                }
            )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        print(f"{mode_name}: {len(rows)} rows in {elapsed_ms:.1f} ms")
    return results


def _write_csv(path: Path, rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def _write_report(path: Path, csv_path: Path, sample_count: int, results: List[Dict[str, Any]]) -> None:
    modes = list(dict.fromkeys(row["mode"] for row in results))
    anomalies = sorted({str(row.get("record_anomaly")) for row in results})
    lines: List[str] = [
        "# ToF 算法闭环滤波扫描",
        "",
        "- 目标: 用历史 wave_b64 批量 A/B none、fir3、matched, 评估候选峰、gate、score、耗时。",
        "- 说明: 历史 anomaly_code 是现场/旧规则标签, 不是绝对真值; drift 需继续拆分强回波与真漂移。",
        f"- 样本: {sample_count} 条带 wave_b64 历史波形",
        f"- CSV: `{csv_path}`",
        "",
    ]
    for mode in modes:
        mode_rows = [row for row in results if row["mode"] == mode]
        pass_count = sum(1 for row in mode_rows if row.get("final_gate") is True)
        cand0 = sum(1 for row in mode_rows if int(row.get("candidate_count") or 0) == 0)
        avg_elapsed = _mean(mode_rows, "elapsed_ms")
        lines.extend(
            [
                f"## {mode}",
                f"- pass: {pass_count} / {len(mode_rows)} ({_pct(pass_count, len(mode_rows)):.1f}%)",
                f"- candidate_count=0: {cand0} ({_pct(cand0, len(mode_rows)):.1f}%)",
                f"- avg elapsed_ms: {avg_elapsed:.4f}" if avg_elapsed is not None else "- avg elapsed_ms: --",
                f"- reject_reason: {dict(Counter(row.get('reject_reason') for row in mode_rows))}",
                "",
                "| anomaly | n | pass% | cand0% | med_score | med_width | med_z | med_peak_delta |",
                "|---|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for anomaly in anomalies:
            rows = [row for row in mode_rows if str(row.get("record_anomaly")) == anomaly]
            if not rows:
                continue
            passed = sum(1 for row in rows if row.get("final_gate") is True)
            cand0 = sum(1 for row in rows if int(row.get("candidate_count") or 0) == 0)
            lines.append(
                f"| {anomaly} | {len(rows)} | {_pct(passed, len(rows)):.1f} | {_pct(cand0, len(rows)):.1f} | "
                f"{_median(rows, 'final_score')} | {_median(rows, 'pulse_width')} | "
                f"{_median(rows, 'z_like')} | {_median(rows, 'peak_delta')} |"
            )
        lines.append("")

    lines.extend(
        [
            "## 横向重点",
            "| anomaly | mode | pass% | cand0% | med_score | med_signal_margin | med_prom | med_width |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for anomaly in anomalies:
        for mode in modes:
            rows = [row for row in results if str(row.get("record_anomaly")) == anomaly and row["mode"] == mode]
            if not rows:
                continue
            passed = sum(1 for row in rows if row.get("final_gate") is True)
            cand0 = sum(1 for row in rows if int(row.get("candidate_count") or 0) == 0)
            lines.append(
                f"| {anomaly} | {mode} | {_pct(passed, len(rows)):.1f} | {_pct(cand0, len(rows)):.1f} | "
                f"{_median(rows, 'final_score')} | {_median(rows, 'signal_margin')} | "
                f"{_median(rows, 'candidate_prominence')} | {_median(rows, 'pulse_width')} |"
            )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run pulsed ToF algorithm closure sweep on i2_debug.db waveforms.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--tag", default=time.strftime("%Y%m%d_%H%M%S"))
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--no-build", action="store_true")
    args = parser.parse_args()

    if not args.no_build:
        build = build_i2_wave_replay_dll()
        if not build.get("success"):
            print(build)
            return 2
    reload_result = algo_dll_reload()
    if not reload_result.get("success"):
        print(reload_result)
        return 3

    rows = _load_rows(args.db, limit=args.limit)
    modes = [(0, "none"), (2, "fir3"), (3, "matched")]
    results = _run_sweep(rows, modes)
    csv_path = args.out_dir / f"tof_algo_closure_{args.tag}.csv"
    md_path = args.out_dir / f"tof_algo_closure_{args.tag}.md"
    _write_csv(csv_path, results)
    _write_report(md_path, csv_path, len(rows), results)
    print(f"CSV: {csv_path}")
    print(f"REPORT: {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
