"""
9 次累加自动跳出策略 — sessions 64..68 数据库回放验证。

策略:
- 每个 session 从 debug_measures 按 id 升序取记录, 每条带 wave_b64
- 每段 wave 跑一次 i2_wave_replay_run (matched filter), 然后调 i2_tof_accum_monitor_update
- decision == ACCEPT 立即跳出 (PASS)
- decision == REJECT 也跳出 (内核当前实现不做提前 REJECT, 仅外层兜底)
- 走完 9 段还没 ACCEPT 视为兜底 REJECT (max_accum_exhausted)

输出:
- data\\i2_algo_validation\\accumulation\\tof_algo_accum9_sessions_64_68_<ts>.md
- data\\i2_algo_validation\\accumulation\\tof_algo_accum9_sessions_64_68_<ts>.csv
"""
from __future__ import annotations

import argparse
import base64
import csv
import ctypes
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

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
)
from core.i2_algo_storage import I2_ALGO_DATA_DIR  # noqa: E402


DEFAULT_DB = ROOT / "data" / "i2_debug.db"
DEFAULT_OUT_DIR = I2_ALGO_DATA_DIR / "accumulation"
MAX_ACCUM = 9

SESSIONS = [
    (64, "170m"),
    (65, "570m"),
    (66, "1400m"),
    (67, "对空"),
    (68, "1250m"),
]

EXPECTED = {
    64: "accept",
    65: "accept",
    66: "accept",
    67: "reject",
    68: "accept",
}


def _decode_wave_b64(wave_b64: str) -> List[int]:
    if not wave_b64:
        return []
    raw = base64.b64decode(wave_b64)
    return [int.from_bytes(raw[i:i + 2], "big") for i in range(0, len(raw), 2)][:1600]


def _accumulate(prev_sum: List[int], new_wave: List[int]) -> List[int]:
    if not prev_sum:
        return list(new_wave)
    n = max(len(prev_sum), len(new_wave))
    return [
        (prev_sum[i] if i < len(prev_sum) else 0)
        + (new_wave[i] if i < len(new_wave) else 0)
        for i in range(n)
    ]


def _scale_for_replay(acc: List[int], seg_count: int) -> List[int]:
    """直接求和累加, 不做归一化。

    旧版 9 段策略 (sessions_64_68 2026-05-15 16:38 报告) 的可见特征:
    margin 与 thr 都跟着 N 单调增大 (sqrt(N) 量级), 符合"逐段相加"的统计累加。
    这里采用同样的累加口径, 让 z_like 随 N 以 sqrt(N) 增大;
    uint16 (0..65535) 足够容纳 9 段 8bit 峰值 (peak<=200*9=1800)。
    """
    return list(acc)


def _run_replay(wav: List[int], lib) -> I2WaveOut:
    n = min(len(wav), 1600)
    arr = (ctypes.c_uint16 * n)(*[max(0, min(65535, int(v))) for v in wav[:n]])
    out = I2WaveOut()
    lib.i2_wave_replay_set_filter_mode(0)
    lib.i2_wave_replay_run(arr, ctypes.c_uint16(n), ctypes.byref(out))
    return out


def _load_session_rows(db_path: Path, session_id: int) -> List[Dict[str, Any]]:
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "select id, ts, distance_mm, uncal_dist_mm, front_x10, peak_index, amplitude, wave_count, wave_b64 "
            "from debug_measures where session_id=? order by id asc",
            (int(session_id),),
        ).fetchall()
    finally:
        con.close()
    return [dict(r) for r in rows]


def run_one_session(lib, session_id: int, project: str, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    mon = I2AccumMonitor()
    lib.i2_wave_replay_accum_monitor_reset(ctypes.byref(mon))

    acc: List[int] = []
    seg_logs: List[Dict[str, Any]] = []
    final_decision = "continue"
    final_reason = ""
    used_ids: List[int] = []
    stop_seg = 0
    last_out: Optional[I2WaveOut] = None
    last_step: Optional[I2AccumStep] = None

    for idx, row in enumerate(rows[:MAX_ACCUM], start=1):
        wave = _decode_wave_b64(row.get("wave_b64") or "")
        if not wave:
            continue
        acc = _accumulate(acc, wave)
        replay_wave = _scale_for_replay(acc, idx)
        out = _run_replay(replay_wave, lib)
        step = I2AccumStep()
        lib.i2_wave_replay_accum_monitor_update(
            ctypes.byref(mon),
            ctypes.byref(out),
            ctypes.c_int32(idx - 1),
            ctypes.c_int32(idx),
            ctypes.byref(step),
        )
        used_ids.append(int(row.get("id")))
        last_out = out
        last_step = step
        seg_logs.append({
            "seg": idx,
            "id": int(row.get("id")),
            "decision": i2_accum_decision_name(int(step.decision)),
            "reason": i2_accum_reason_name(int(step.decision_reason)),
            "gate": bool(out.final_gate),
            "reject_code": int(out.reject_code),
            "score": int(out.score),
            "algo_mm": int(out.cal_dist_mm),
            "peak": int(out.peak_index),
            "z_like": round(int(out.z_like_x100) / 100.0, 2),
            "multi_ratio": int(out.multi_peak_ratio_x100),
            "cand_count": int(out.candidate_count),
            "stable": int(step.stable_count),
            "lock_count": int(mon.lock_count),
            "drift": int(step.drift_from_anchor),
            "signal_margin": int(out.signal_margin),
            "adaptive_thr": int(out.adaptive_thr),
            "ncc": round(int(out.ncc_x10000) / 10000.0, 4),
            "ncc_x10000": int(out.ncc_x10000),
        })
        stop_seg = idx
        if int(step.decision) != 0:
            final_decision = i2_accum_decision_name(int(step.decision))
            final_reason = i2_accum_reason_name(int(step.decision_reason))
            break

    if final_decision == "continue":
        final_decision = "reject"
        final_reason = "max_accum_exhausted"

    expected = EXPECTED.get(session_id, "")
    success = (final_decision == expected)

    return {
        "session_id": session_id,
        "project": project,
        "expected": expected,
        "final_decision": final_decision,
        "final_reason": final_reason,
        "stop_seg": stop_seg,
        "used_ids": used_ids,
        "n_rows_available": len(rows),
        "success": success,
        "seg_logs": seg_logs,
        "last_out": last_out,
        "last_step": last_step,
    }


def _format_md(results: List[Dict[str, Any]], dll_path: str, dll_version: str) -> str:
    lines: List[str] = []
    ts_str = time.strftime("%Y-%m-%d %H:%M:%S")
    lines.append("# i2 累加9次策略验证 (改后算法)")
    lines.append("")
    lines.append(f"- time: {ts_str}")
    lines.append(f"- dll: {dll_path}")
    lines.append(f"- dll_version: {dll_version}")
    lines.append(f"- source: debug_db sessions=[{','.join(str(s) for s,_ in SESSIONS)}], include_wave=True")
    lines.append(f"- max_accum: {MAX_ACCUM}")
    lines.append("- 策略: 每段累加波形 wave_b64 -> i2_wave_replay_run(matched) -> monitor_update; ACCEPT 即跳出, 跑满 9 段未 ACCEPT 兜底 REJECT")
    lines.append("- 优化点 (与昨日 7 段版对比):")
    lines.append("  1. valid_snapshot 软化: final_gate=True && (score>=35 || (signal_margin>=adaptive_thr && z>=4.0)) 都算 valid")
    lines.append("  2. lock_count 跟踪: 不看 score, 只要 final_gate=True 且峰位漂移 <=3 bin 就 +1, 失锁清零")
    lines.append("  3. score_delta 容忍 -15 -> -25")
    lines.append("  4. ACCEPT reason 7 peak_locked_persist: lock_count>=4 + final_gate + z>=6.5 + margin>=thr + cand<=5 直接放行")
    lines.append('  5. 不内化 REJECT — 对空靠 "final_gate 始终 False -> 9 次都不 ACCEPT -> 外层兜底 REJECT"')
    lines.append("")

    # summary
    lines.append("## 总览")
    lines.append("")
    pass_count = sum(1 for r in results if r["success"])
    lines.append(f"成功率: **{pass_count}/{len(results)}**")
    lines.append("")
    lines.append("|session|project|stop_seg|期望|实际|原因|算法距离 mm|peak|score|z|stable|lock|ids|")
    lines.append("|---:|---|---:|---|---|---|---:|---:|---:|---:|---:|---:|---|")
    for r in results:
        last_out = r["last_out"]
        last_step = r["last_step"]
        algo_mm = int(last_out.cal_dist_mm) if last_out is not None else 0
        peak = int(last_out.peak_index) if last_out is not None else 0
        score = int(last_out.score) if last_out is not None else 0
        z = round(int(last_out.z_like_x100) / 100.0, 2) if last_out is not None else 0
        stable = int(last_step.stable_count) if last_step is not None else 0
        lock = r["seg_logs"][-1]["lock_count"] if r["seg_logs"] else 0
        lines.append(
            f"|{r['session_id']}|{r['project']}|{r['stop_seg']}|{r['expected']}|{r['final_decision']}|{r['final_reason']}|{algo_mm}|{peak}|{score}|{z}|{stable}|{lock}|{','.join(str(i) for i in r['used_ids'])}|"
        )
    lines.append("")

    # per-session detail
    for r in results:
        lines.append(f"## session {r['session_id']} {r['project']}")
        lines.append("")
        lines.append("|seg|id|decision|reason|gate|reject|score|algo_mm|peak|z|ncc|multi|cand|stable|lock|drift|margin/thr|")
        lines.append("|---:|---:|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
        for s in r["seg_logs"]:
            lines.append(
                "|{seg}|{id}|{decision}|{reason}|{gate}|{rc}|{score}|{algo}|{peak}|{z}|{ncc}|{multi}|{cand}|{stable}|{lock}|{drift}|{margin}/{thr}|".format(
                    seg=s["seg"],
                    id=s["id"],
                    decision=s["decision"],
                    reason=s["reason"],
                    gate="True" if s["gate"] else "False",
                    rc=s["reject_code"],
                    score=s["score"],
                    algo=s["algo_mm"],
                    peak=s["peak"],
                    z=s["z_like"],
                    ncc=s["ncc"],
                    multi=s["multi_ratio"],
                    cand=s["cand_count"],
                    stable=s["stable"],
                    lock=s["lock_count"],
                    drift=s["drift"],
                    margin=s["signal_margin"],
                    thr=s["adaptive_thr"],
                )
            )
        lines.append("")
    return "\n".join(lines)


def _write_csv(path: Path, results: List[Dict[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow([
            "session_id", "project", "seg", "id", "decision", "reason",
            "gate", "reject_code", "score", "algo_mm", "peak", "z_like",
            "ncc", "ncc_x10000", "multi_ratio", "cand_count", "stable",
            "lock_count", "drift", "signal_margin", "adaptive_thr",
        ])
        for r in results:
            for s in r["seg_logs"]:
                w.writerow([
                    r["session_id"], r["project"], s["seg"], s["id"],
                    s["decision"], s["reason"], s["gate"], s["reject_code"],
                    s["score"], s["algo_mm"], s["peak"], s["z_like"],
                    s["ncc"], s["ncc_x10000"], s["multi_ratio"], s["cand_count"],
                    s["stable"], s["lock_count"], s["drift"],
                    s["signal_margin"], s["adaptive_thr"],
                ])


def main() -> int:
    parser = argparse.ArgumentParser(description="9-accum auto-exit validation on DB sessions 64..68")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--no-build", action="store_true")
    args = parser.parse_args()

    if not args.no_build:
        build = build_i2_wave_replay_dll()
        if not build.get("success"):
            print("BUILD FAIL:", build)
            return 2
    reload = algo_dll_reload()
    if not reload.get("success"):
        print("RELOAD FAIL:", reload)
        return 3

    lib, dll_path, dll_version = _load_i2_dll()

    results: List[Dict[str, Any]] = []
    for sid, name in SESSIONS:
        rows = _load_session_rows(args.db, sid)
        if not rows:
            print(f"WARN: session {sid} has 0 measures")
            continue
        r = run_one_session(lib, sid, name, rows)
        results.append(r)
        print(
            f"session={sid:>3} project={name:<10} stop_seg={r['stop_seg']} "
            f"decision={r['final_decision']} reason={r['final_reason']} "
            f"expected={r['expected']} success={r['success']}"
        )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    ts_tag = time.strftime("%Y%m%d_%H%M%S")
    md_path = args.out_dir / f"tof_algo_accum9_sessions_64_68_{ts_tag}.md"
    csv_path = args.out_dir / f"tof_algo_accum9_sessions_64_68_{ts_tag}.csv"
    md_path.write_text(_format_md(results, str(dll_path), str(dll_version)), encoding="utf-8")
    _write_csv(csv_path, results)

    print(f"\nREPORT MD : {md_path}")
    print(f"REPORT CSV: {csv_path}")
    pass_count = sum(1 for r in results if r["success"])
    print(f"\n成功率: {pass_count}/{len(results)}")
    return 0 if pass_count == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
