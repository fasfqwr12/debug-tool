from __future__ import annotations

import argparse
import base64
import ctypes
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.algo_dll_runner import (  # noqa: E402
    I2AccumMonitor,
    I2AccumStep,
    I2WaveOut,
    _load_i2_dll,
    algo_dll_reload,
    build_i2_wave_replay_dll,
    i2_accum_decision_name,
    i2_accum_reason_name,
    run_i2_wave_replay_dll,
)
from core.i2_algo_storage import I2_ALGO_DATA_DIR  # noqa: E402


DEFAULT_DB = ROOT / "data" / "i2_debug.db"
DEFAULT_OUT = I2_ALGO_DATA_DIR / "accumulation" / "tof_algo_accum_monitor_probe.md"


def _load_rows(db_path: Path, ids: Iterable[int]) -> List[Dict[str, Any]]:
    ids = list(dict.fromkeys(int(i) for i in ids))
    if not ids:
        return []
    placeholders = ",".join("?" for _ in ids)
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        rows = [dict(row) for row in con.execute(
            f"select * from debug_measures where id in ({placeholders}) order by id asc",
            ids,
        ).fetchall()]
    finally:
        con.close()
    by_id = {int(row["id"]): row for row in rows}
    return [by_id[i] for i in ids if i in by_id]


def _decode_wave(row: Dict[str, Any]) -> List[int]:
    raw = base64.b64decode(row.get("wave_b64") or "")
    return [int.from_bytes(raw[i:i + 2], "big") for i in range(0, len(raw), 2)][:1600]


def _run_raw_struct(row: Dict[str, Any]) -> I2WaveOut:
    lib, _dll_path, _version = _load_i2_dll()
    wave = _decode_wave(row)
    arr = (ctypes.c_uint16 * len(wave))(*wave)
    out = I2WaveOut()
    lib.i2_wave_replay_set_filter_mode(0)
    lib.i2_wave_replay_run(arr, ctypes.c_uint16(len(wave)), ctypes.byref(out))
    return out


def _run_sequence(name: str, rows: List[Dict[str, Any]]) -> List[str]:
    lib, _dll_path, _version = _load_i2_dll()
    mon = I2AccumMonitor()
    lib.i2_wave_replay_accum_monitor_reset(ctypes.byref(mon))
    lines = [
        f"## {name}",
        "|seg|id|decision|reason|fw_mm|algo_mm|peak|score|z|margin/thr|multi|stable|drift|rej|cand|width|",
        "|-:|-:|-|-|-:|-:|-:|-:|-:|-|-:|-:|-:|-|-:|-:|",
    ]
    for seg_idx, row in enumerate(rows):
        row = dict(row)
        row["db_id"] = row.get("id")
        row["dll_filter_mode"] = 0
        dll = run_i2_wave_replay_dll(row)
        out_map = dll.get("output") or {}
        raw_out = _run_raw_struct(row)
        step = I2AccumStep()
        lib.i2_wave_replay_accum_monitor_update(
            ctypes.byref(mon),
            ctypes.byref(raw_out),
            ctypes.c_int32(seg_idx),
            ctypes.c_int32(seg_idx + 1),
            ctypes.byref(step),
        )
        lines.append(
            "|{seg}|{id}|{decision}|{reason}|{fw}|{algo}|{peak}|{score}|{z}|{margin}/{thr}|{multi}|{stable}|{drift}|{rej}|{cand}|{width}|".format(
                seg=seg_idx,
                id=row.get("id"),
                decision=i2_accum_decision_name(step.decision),
                reason=i2_accum_reason_name(step.decision_reason),
                fw=row.get("distance_mm"),
                algo=out_map.get("wave_est_dist_mm"),
                peak=out_map.get("peak_index"),
                score=out_map.get("final_score"),
                z=out_map.get("z_like"),
                margin=out_map.get("signal_margin"),
                thr=out_map.get("adaptive_thr"),
                multi=out_map.get("multi_peak_ratio_x100"),
                stable=int(step.stable_count),
                drift=int(step.drift_from_anchor),
                rej=out_map.get("reject_reason"),
                cand=out_map.get("candidate_count"),
                width=out_map.get("pulse_width"),
            )
        )
        if step.decision != 0:
            break
    lines.append("")
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe segmented accumulation monitor decisions on DB sequences.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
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

    groups = {
        "single_strong_2442": [2442],
        "stable_65m_2431_2442": list(range(2431, 2443)),
        "zero_anomaly_2424_2429": list(range(2424, 2430)),
        "near_head_1980_1985": list(range(1980, 1986)),
        "unstable_120m_2363_2378": list(range(2363, 2379)),
    }
    lines = [
        "# ToF 累加监控闭环探针",
        "",
        f"- time: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        "- 语义: 第一段只允许 strong_first_snapshot；常规 early accept 仍依赖累计稳定性。",
        "- 判据: final_gate + 局部 CFAR/MAD + 形态 + 量程；多峰用 top2/top1 竞争比例降权，不按候选总数硬砍。",
        "",
    ]
    for name, ids in groups.items():
        rows = _load_rows(args.db, ids)
        lines.extend(_run_sequence(name, rows))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines), encoding="utf-8")
    print(f"REPORT: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
