from __future__ import annotations

import argparse
import json
import sqlite3
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "i2_debug.db"
DEFAULT_BASE = "http://127.0.0.1:8766"


def rpc(method: str, *params, base: str = DEFAULT_BASE):
    payload = json.dumps({"method": method, "params": list(params)}).encode("utf-8")
    req = urllib.request.Request(
        base.rstrip("/") + "/api/call",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10.0) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def load_recent(limit: int = 10):
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "select id, session_id, ts, success, distance_mm, anomaly_code, wave_count, length(wave_b64) as wave_b64_len "
        "from debug_measures order by id desc limit ?",
        (int(limit),)
    ).fetchall()
    return [dict(r) for r in rows]


def cmd_stats(args):
    rows = load_recent(args.limit)
    total = len(rows)
    success = sum(1 for r in rows if r.get("success"))
    with_wave = sum(1 for r in rows if (r.get("wave_b64_len") or 0) > 0)
    anomalies = {}
    for row in rows:
        key = str(row.get("anomaly_code") or "unknown")
        anomalies[key] = anomalies.get(key, 0) + 1
    print(json.dumps({
        "db": str(DB_PATH),
        "sampled": total,
        "success": success,
        "with_wave": with_wave,
        "anomalies": anomalies,
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_push(args):
    resp = rpc("debug_db_replay_recent", int(args.limit), args.session_id, args.anomaly, base=args.base)
    print(json.dumps(resp, ensure_ascii=False, indent=2))
    return 0 if resp.get("success") else 1


def cmd_one(args):
    resp = rpc("debug_db_replay", int(args.measure_id), True, base=args.base)
    print(json.dumps(resp, ensure_ascii=False, indent=2))
    return 0 if resp.get("success") else 1


def build_parser():
    p = argparse.ArgumentParser(description="Replay history rows from i2_debug.db into algo trace UI")
    p.add_argument("--base", default=DEFAULT_BASE)
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("stats")
    sp.add_argument("--limit", type=int, default=50)
    sp.set_defaults(func=cmd_stats)

    sp = sub.add_parser("push")
    sp.add_argument("--limit", type=int, default=5)
    sp.add_argument("--session-id", type=int, default=None)
    sp.add_argument("--anomaly", default=None)
    sp.set_defaults(func=cmd_push)

    sp = sub.add_parser("one")
    sp.add_argument("--measure-id", type=int, required=True)
    sp.set_defaults(func=cmd_one)

    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
