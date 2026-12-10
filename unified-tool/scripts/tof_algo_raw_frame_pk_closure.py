"""
i2 raw-frame + accumulated-candidate PK closure runner.

Purpose:
- Validate the scoring idea before moving it into the C monitor:
  accumulated waveform candidate strength alone is not enough, because no-target
  residual peaks can look stable after accumulation.
- Score every peak track with two aligned views:
  1) accumulated-waveform candidate PK score
  2) original single-frame candidate repeat probability at the same bin

Default focus:
- session 67: air / no target, expected reject
- session 68: 1250m weak target, expected accept
"""
from __future__ import annotations

import argparse
import base64
import csv
import ctypes
import random
import sqlite3
import statistics
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.algo_dll_runner import I2WaveOut, _load_i2_dll, build_i2_wave_replay_dll  # noqa: E402
from core.i2_algo_storage import I2_ALGO_DATA_DIR  # noqa: E402

DEFAULT_DB = ROOT / "data" / "i2_debug.db"
DEFAULT_OUT_DIR = I2_ALGO_DATA_DIR / "raw_frame_pk"
DEFAULT_SESSIONS = [67, 68]
SESSION_LABELS = {67: "air", 68: "1250"}
EXPECTED = {67: "reject", 68: "accept"}

W_ACC_PK = 25
W_RAW_PROB = 35
W_ACC_PROB = 15
W_RAW_PK = 10
W_RAW_TAIL = 10
W_POS = 5


def _decode_wave_b64(wave_b64: str) -> List[int]:
    raw = base64.b64decode(wave_b64)
    return [int.from_bytes(raw[i:i + 2], "big") for i in range(0, len(raw), 2)][:1600]


def _load_session_rows(db_path: Path, session_id: int) -> List[Tuple[int, List[int]]]:
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    rows = con.execute(
        """
        select id, wave_b64
        from debug_measures
        where session_id=? and wave_b64 is not null and wave_b64 != ''
        order by id asc
        """,
        (session_id,),
    ).fetchall()
    con.close()
    return [(int(r["id"]), _decode_wave_b64(str(r["wave_b64"]))) for r in rows]


def _accumulate(acc: Optional[List[int]], wave: Sequence[int]) -> List[int]:
    if acc is None:
        return list(wave)
    if len(acc) < len(wave):
        acc.extend([0] * (len(wave) - len(acc)))
    for i, value in enumerate(wave):
        acc[i] += int(value)
    return acc


def _u16_array(values: Sequence[int]):
    n = len(values)
    return (ctypes.c_uint16 * n)(*[max(0, min(65535, int(v))) for v in values])


def _run_out(lib: Any, wave: Sequence[int]) -> I2WaveOut:
    arr = _u16_array(wave)
    out = I2WaveOut()
    lib.i2_wave_replay_run(arr, ctypes.c_uint16(len(wave)), ctypes.byref(out))
    return out


def _candidates(out: I2WaveOut) -> List[Dict[str, Any]]:
    cands: List[Dict[str, Any]] = []
    for i in range(int(out.candidate_count)):
        idx = int(out.cand_idx[i])
        raw_score = int(out.cand_score[i])
        if idx <= 24 or raw_score <= 0:
            continue
        cands.append(
            {
                "idx": idx,
                "amp": int(out.cand_pk_amp[i]),
                "margin": int(out.cand_margin[i]),
                "z_x100": max(0, int(out.cand_z_x100[i])),
                "prom": int(out.cand_prominence[i]),
                "raw_score": raw_score,
                "ratio_x100": int(out.cand_margin_ratio_x100[i]),
            }
        )
    if not cands:
        return []
    max_amp = max(c["amp"] for c in cands) or 1
    max_z = max(c["z_x100"] for c in cands) or 1
    max_prom = max(c["prom"] for c in cands) or 1
    max_raw = max(c["raw_score"] for c in cands) or 1
    for c in cands:
        c["frame_pk_score"] = (
            10.0 * c["amp"] / max_amp
            + 25.0 * c["z_x100"] / max_z
            + 30.0 * c["prom"] / max_prom
            + 35.0 * c["raw_score"] / max_raw
        )
    cands.sort(key=lambda x: (-float(x["frame_pk_score"]), int(x["idx"])))
    return cands


def _new_track(cand: Dict[str, Any]) -> Dict[str, Any]:
    idx = int(cand["idx"])
    return {
        "peak": idx,
        "peak_min": idx,
        "peak_max": idx,
        "acc_hit": 0,
        "acc_tail": 0,
        "acc_pk_sum": 0.0,
        "raw_hit": 0,
        "raw_tail": 0,
        "raw_pk_sum": 0.0,
        "last_acc_pk": 0.0,
        "last_raw_pk": 0.0,
    }


def _track_score(track: Dict[str, Any], step: int) -> Dict[str, float]:
    acc_hit = int(track["acc_hit"])
    raw_hit = int(track["raw_hit"])
    acc_pk = float(track["acc_pk_sum"]) / acc_hit if acc_hit else 0.0
    raw_pk = float(track["raw_pk_sum"]) / raw_hit if raw_hit else 0.0
    raw_prob = min(100.0, raw_hit * 100.0 / step) if step > 0 else 0.0
    acc_prob = min(100.0, acc_hit * 100.0 / step) if step > 0 else 0.0
    raw_tail = min(100.0, int(track["raw_tail"]) * 100.0 / step) if step > 0 else 0.0
    drift = int(track["peak_max"]) - int(track["peak_min"])
    pos = max(0.0, 100.0 - drift * 25.0)
    total = (
        acc_pk * W_ACC_PK
        + raw_prob * W_RAW_PROB
        + acc_prob * W_ACC_PROB
        + raw_pk * W_RAW_PK
        + raw_tail * W_RAW_TAIL
        + pos * W_POS
    ) / 100.0
    return {
        "score": round(total, 3),
        "acc_pk": round(acc_pk, 3),
        "raw_prob": round(raw_prob, 3),
        "acc_prob": round(acc_prob, 3),
        "raw_pk": round(raw_pk, 3),
        "raw_tail_score": round(raw_tail, 3),
        "pos": round(pos, 3),
    }


def _associate(tracks: List[Dict[str, Any]], idx: int) -> int:
    best = -1
    best_d = 999
    for i, track in enumerate(tracks):
        d = abs(int(track["peak"]) - idx)
        if d <= 3 and d < best_d:
            best = i
            best_d = d
    return best


def _update_tracks(
    tracks: List[Dict[str, Any]],
    acc_cands: List[Dict[str, Any]],
    raw_cands: List[Dict[str, Any]],
) -> None:
    touched = [False] * len(tracks)
    for cand in acc_cands[:8]:
        idx = int(cand["idx"])
        slot = _associate(tracks, idx)
        if slot < 0:
            tracks.append(_new_track(cand))
            touched.append(False)
            slot = len(tracks) - 1
        track = tracks[slot]
        track["peak"] = idx
        track["peak_min"] = min(int(track["peak_min"]), idx)
        track["peak_max"] = max(int(track["peak_max"]), idx)
        track["acc_hit"] = int(track["acc_hit"]) + 1
        track["acc_tail"] = int(track["acc_tail"]) + 1
        track["acc_pk_sum"] = float(track["acc_pk_sum"]) + float(cand["frame_pk_score"])
        track["last_acc_pk"] = float(cand["frame_pk_score"])
        touched[slot] = True

    for i, track in enumerate(tracks):
        if i >= len(touched) or not touched[i]:
            track["acc_tail"] = 0

    raw_touched = [False] * len(tracks)
    for i, track in enumerate(tracks):
        for cand in raw_cands[:8]:
            if abs(int(track["peak"]) - int(cand["idx"])) <= 3:
                track["raw_hit"] = int(track["raw_hit"]) + 1
                track["raw_tail"] = int(track["raw_tail"]) + 1
                track["raw_pk_sum"] = float(track["raw_pk_sum"]) + float(cand["frame_pk_score"])
                track["last_raw_pk"] = float(cand["frame_pk_score"])
                raw_touched[i] = True
                break

    for i, track in enumerate(tracks):
        if not raw_touched[i]:
            track["raw_tail"] = 0


def _rank_tracks(tracks: List[Dict[str, Any]], step: int) -> List[Dict[str, Any]]:
    rows = []
    for track in tracks:
        scores = _track_score(track, step)
        row = dict(track)
        row.update(scores)
        rows.append(row)
    rows.sort(key=lambda x: (-float(x["score"]), -int(x["raw_hit"]), -int(x["acc_hit"]), int(x["peak"])))
    return rows


def _run_trial(
    lib: Any,
    rows: List[Tuple[int, List[int]]],
    picks: Sequence[int],
    raw_cache: Dict[int, List[Dict[str, Any]]],
    score_min: float,
    gap_min: float,
    min_step: int,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    acc: Optional[List[int]] = None
    tracks: List[Dict[str, Any]] = []
    used_ids: List[int] = []
    decision = "reject"
    reason = "max_accum_exhausted"
    stop_step = len(picks)
    final_ranked: List[Dict[str, Any]] = []

    for step, row_idx in enumerate(picks, start=1):
        measure_id, wave = rows[row_idx]
        used_ids.append(measure_id)
        if measure_id not in raw_cache:
            raw_cache[measure_id] = _candidates(_run_out(lib, wave))
        acc = _accumulate(acc, wave)
        acc_cands = _candidates(_run_out(lib, acc))
        _update_tracks(tracks, acc_cands, raw_cache[measure_id])
        ranked = _rank_tracks(tracks, step)
        final_ranked = ranked
        top1 = ranked[0] if ranked else None
        top2 = ranked[1] if len(ranked) > 1 else None
        gap = (float(top1["score"]) - float(top2["score"])) if top1 and top2 else (float(top1["score"]) if top1 else 0.0)
        if step >= min_step and top1 and float(top1["score"]) >= score_min and gap >= gap_min:
            decision = "accept"
            reason = "raw_frame_pk_winner"
            stop_step = step
            break

    top1 = final_ranked[0] if final_ranked else {}
    top2 = final_ranked[1] if len(final_ranked) > 1 else {}
    row = {
        "decision": decision,
        "reason": reason,
        "stop_step": stop_step,
        "measure_ids": " ".join(str(x) for x in used_ids),
        "pk1_peak": int(top1.get("peak", -1)),
        "pk1_score": round(float(top1.get("score", 0.0)), 3),
        "pk1_raw_prob": round(float(top1.get("raw_prob", 0.0)), 3),
        "pk1_acc_prob": round(float(top1.get("acc_prob", 0.0)), 3),
        "pk1_acc_pk": round(float(top1.get("acc_pk", 0.0)), 3),
        "pk1_raw_pk": round(float(top1.get("raw_pk", 0.0)), 3),
        "pk1_raw_hit": int(top1.get("raw_hit", 0)),
        "pk1_acc_hit": int(top1.get("acc_hit", 0)),
        "pk1_raw_tail": int(top1.get("raw_tail", 0)),
        "pk1_acc_tail": int(top1.get("acc_tail", 0)),
        "pk2_peak": int(top2.get("peak", -1)),
        "pk2_score": round(float(top2.get("score", 0.0)), 3),
        "pk2_raw_prob": round(float(top2.get("raw_prob", 0.0)), 3),
        "pk2_acc_prob": round(float(top2.get("acc_prob", 0.0)), 3),
        "pk2_acc_pk": round(float(top2.get("acc_pk", 0.0)), 3),
        "pk2_raw_pk": round(float(top2.get("raw_pk", 0.0)), 3),
        "pk2_raw_hit": int(top2.get("raw_hit", 0)),
        "pk2_acc_hit": int(top2.get("acc_hit", 0)),
        "score_gap": round(float(top1.get("score", 0.0)) - float(top2.get("score", 0.0)), 3),
    }

    top_rows = []
    for rank, track in enumerate(final_ranked[:5], start=1):
        tr = dict(row)
        tr.update(
            {
                "rank": rank,
                "track_peak": int(track["peak"]),
                "track_score": round(float(track["score"]), 3),
                "track_acc_pk": round(float(track["acc_pk"]), 3),
                "track_raw_prob": round(float(track["raw_prob"]), 3),
                "track_acc_prob": round(float(track["acc_prob"]), 3),
                "track_raw_pk": round(float(track["raw_pk"]), 3),
                "track_raw_tail_score": round(float(track["raw_tail_score"]), 3),
                "track_pos": round(float(track["pos"]), 3),
                "track_raw_hit": int(track["raw_hit"]),
                "track_acc_hit": int(track["acc_hit"]),
                "track_raw_tail": int(track["raw_tail"]),
                "track_acc_tail": int(track["acc_tail"]),
                "track_peak_min": int(track["peak_min"]),
                "track_peak_max": int(track["peak_max"]),
            }
        )
        top_rows.append(tr)
    return row, top_rows


def _write_csv(path: Path, rows: List[Dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8-sig")
        return
    keys: List[str] = []
    for row in rows:
        for key in row:
            if key not in keys:
                keys.append(key)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


def _pct(values: List[float], q: float) -> float:
    if not values:
        return 0.0
    vals = sorted(values)
    return round(vals[round((len(vals) - 1) * q)], 3)


def _write_markdown(path: Path, summary_rows: List[Dict[str, Any]], trial_rows: List[Dict[str, Any]], top_rows: List[Dict[str, Any]], args: argparse.Namespace) -> None:
    lines = [
        "# i2 Raw Frame PK Closure",
        "",
        f"- time: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- sessions: {list(args.sessions)}",
        f"- trials: {args.trials}",
        f"- max_accum: {args.max_accum}",
        f"- seed: {args.seed}",
        "- random: no replacement within each session",
        f"- release: min_step={args.min_step}, score_min={args.score_min}, gap_min={args.gap_min}",
        f"- weights: acc_pk={W_ACC_PK} raw_prob={W_RAW_PROB} acc_prob={W_ACC_PROB} raw_pk={W_RAW_PK} raw_tail={W_RAW_TAIL} pos={W_POS}",
        "",
        "## Summary",
        "|session|label|expected|success|accepts|rejects|avg_stop|reasons|",
        "|---:|---|---|---:|---:|---:|---:|---|",
    ]
    for row in summary_rows:
        lines.append(
            f"|{row['session']}|{row['label']}|{row['expected']}|"
            f"{row['success']}/{row['trials']} ({row['success_rate'] * 100:.1f}%)|"
            f"{row['accepts']}|{row['rejects']}|{row['avg_stop']}|{row['reason_counts']}|"
        )
    lines.extend(["", "## Error Details", ""])
    errors = [r for r in trial_rows if not int(r["success"])]
    lines.append("|session|label|trial|decision|stop|pk1|s1|raw1|acc1|pk2|s2|raw2|acc2|gap|")
    lines.append("|---:|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for r in errors[:80]:
        lines.append(
            f"|{r['session']}|{r['label']}|{r['trial']}|{r['decision']}|{r['stop_step']}|"
            f"{r['pk1_peak']}|{r['pk1_score']}|{r['pk1_raw_prob']}|{r['pk1_acc_prob']}|"
            f"{r['pk2_peak']}|{r['pk2_score']}|{r['pk2_raw_prob']}|{r['pk2_acc_prob']}|{r['score_gap']}|"
        )
    lines.extend(["", "## Group Percentiles", ""])
    for label in sorted({r["label"] for r in trial_rows}):
        for decision in ("accept", "reject"):
            grp = [r for r in trial_rows if r["label"] == label and r["decision"] == decision]
            if not grp:
                continue
            lines.append(f"### {label}_{decision}")
            lines.append(f"- n: {len(grp)}")
            lines.append("|metric|P10|P50|P90|")
            lines.append("|---|---:|---:|---:|")
            for metric in ("pk1_score", "pk1_raw_prob", "pk1_acc_prob", "pk1_acc_pk", "pk2_score", "pk2_raw_prob", "score_gap"):
                vals = [float(r[metric]) for r in grp]
                lines.append(f"|{metric}|{_pct(vals, 0.1)}|{_pct(vals, 0.5)}|{_pct(vals, 0.9)}|")
            lines.append("")
    lines.extend([
        "## Output CSVs",
        "",
        f"- summary: {args._summary_path}",
        f"- trials: {args._trials_path}",
        f"- topN: {args._top_path}",
    ])
    path.write_text("\n".join(lines), encoding="utf-8")


def run(args: argparse.Namespace) -> int:
    if args.build:
        result = build_i2_wave_replay_dll()
        if int(result.get("returncode", -1)) != 0:
            print(result.get("stderr") or result)
            return 2

    lib, _dll_path, _dll_version = _load_i2_dll()
    lib.i2_wave_replay_set_filter_mode(int(args.filter_mode))

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)
    trial_rows: List[Dict[str, Any]] = []
    top_rows: List[Dict[str, Any]] = []
    summary_rows: List[Dict[str, Any]] = []

    for session_id in args.sessions:
        rows = _load_session_rows(Path(args.db), session_id)
        if not rows:
            print(f"session {session_id}: no rows")
            continue
        expected = EXPECTED.get(session_id, "accept")
        label = SESSION_LABELS.get(session_id, str(session_id))
        sample_n = min(int(args.max_accum), len(rows))
        raw_cache: Dict[int, List[Dict[str, Any]]] = {}
        counts: Counter[str] = Counter()
        reasons: Counter[str] = Counter()
        stops: List[int] = []

        for trial in range(int(args.trials)):
            picks = rng.sample(range(len(rows)), sample_n)
            row, per_top = _run_trial(
                lib,
                rows,
                picks,
                raw_cache,
                float(args.score_min),
                float(args.gap_min),
                int(args.min_step),
            )
            row.update(
                {
                    "session": session_id,
                    "label": label,
                    "trial": trial,
                    "expected": expected,
                    "success": int(row["decision"] == expected),
                }
            )
            for tr in per_top:
                tr.update({"session": session_id, "label": label, "trial": trial, "expected": expected, "success": row["success"]})
            trial_rows.append(row)
            top_rows.extend(per_top)
            counts[str(row["decision"])] += 1
            reasons[str(row["reason"])] += 1
            stops.append(int(row["stop_step"]))

        success = counts[expected]
        summary = {
            "session": session_id,
            "label": label,
            "expected": expected,
            "trials": int(args.trials),
            "success": int(success),
            "success_rate": round(success / int(args.trials), 4),
            "accepts": int(counts["accept"]),
            "rejects": int(counts["reject"]),
            "avg_stop": round(statistics.mean(stops), 3) if stops else 0,
            "reason_counts": dict(reasons),
        }
        summary_rows.append(summary)
        print(summary)

    stamp = time.strftime("%Y%m%d_%H%M%S")
    prefix = f"raw_frame_pk_closure_{stamp}"
    args._summary_path = out_dir / f"{prefix}_summary.csv"
    args._trials_path = out_dir / f"{prefix}_trials.csv"
    args._top_path = out_dir / f"{prefix}_top5.csv"
    args._md_path = out_dir / f"{prefix}.md"
    _write_csv(args._summary_path, summary_rows)
    _write_csv(args._trials_path, trial_rows)
    _write_csv(args._top_path, top_rows)
    _write_markdown(args._md_path, summary_rows, trial_rows, top_rows, args)
    print("SUMMARY", args._summary_path)
    print("TRIALS ", args._trials_path)
    print("TOPN   ", args._top_path)
    print("REPORT ", args._md_path)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--sessions", nargs="+", type=int, default=DEFAULT_SESSIONS)
    parser.add_argument("--trials", type=int, default=300)
    parser.add_argument("--max-accum", type=int, default=12)
    parser.add_argument("--seed", type=int, default=2026051613)
    parser.add_argument("--filter-mode", type=int, default=0)
    parser.add_argument("--score-min", type=float, default=70.0)
    parser.add_argument("--gap-min", type=float, default=15.0)
    parser.add_argument("--min-step", type=int, default=4)
    parser.add_argument("--build", action="store_true")
    return run(parser.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
