"""i2 debug_db smoke test.

用法:
    python tests/test_debug_db.py
"""
from __future__ import annotations

import sys, time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core import debug_db


def main() -> int:
    debug_db.init_schema()
    print(f"[1] DB path: {debug_db.db_path()}")

    s = debug_db.session_start("i2-smoke", note="unit test")
    print(f"[2] session_start -> {s}")
    sid = s["session_id"]

    # 落 3 条不同 anomaly_code
    samples = [
        # 正常
        dict(success=True, distance_mm=5500.0, cal_dist_raw=550,
             uncal_dist_raw=552, uncal_dist_mm=5520.0,
             pulse_width=410, stage=1, front_x10=39, wave_count=1200,
             amplitude=156, peak_index=4, baseline=17, quality_x1000=33,
             time_ms=210),
        # 无目标
        dict(success=True, distance_mm=0.0, cal_dist_raw=0,
             uncal_dist_raw=0, uncal_dist_mm=0.0,
             pulse_width=1, stage=3, front_x10=30, wave_count=1200,
             amplitude=0, peak_index=2, baseline=3623, quality_x1000=0,
             time_ms=781),
        # 饱和
        dict(success=True, distance_mm=0.0, cal_dist_raw=0,
             uncal_dist_raw=0, uncal_dist_mm=0.0,
             pulse_width=2, stage=3, front_x10=40, wave_count=1200,
             amplitude=0, peak_index=3, baseline=3900, quality_x1000=0,
             time_ms=765),
    ]
    for sp in samples:
        r = debug_db.log_measure(sp)
        print(f"[3] log_measure -> id={r['id']} anomaly={r['anomaly_code']}")

    # 查询全部
    q = debug_db.query_measures({"session_id": sid})
    print(f"[4] query total={q['total']} stats={q['stats']}")
    assert q["total"] == 3, q

    # 查询只异常
    q2 = debug_db.query_measures({"session_id": sid, "anomaly": "saturate,no_target"})
    print(f"[5] anomaly filter -> total={q2['total']} stats={q2['stats']}")
    assert q2["total"] == 2

    # 查询范围
    q3 = debug_db.query_measures({"session_id": sid, "range": "10m"})
    print(f"[6] range=10m -> total={q3['total']}")
    assert q3["total"] == 3

    # 备注
    mid = q["items"][0]["id"]
    debug_db.update_measure(mid, {"note": "测试备注", "user_tag": "⭐"})
    one = debug_db.get_measure(mid)
    print(f"[7] update + get -> note={one['item']['note']} tag={one['item']['user_tag']}")
    assert one["item"]["note"] == "测试备注"

    # 导出 csv
    e1 = debug_db.export_measures({"session_id": sid}, fmt="csv")
    print(f"[8] export csv -> {e1}")
    assert Path(e1["path"]).exists()

    # 导出 jsonl
    e2 = debug_db.export_measures({"session_id": sid}, fmt="jsonl")
    print(f"[9] export jsonl -> {e2}")
    assert Path(e2["path"]).exists()

    # 导出 zip
    e3 = debug_db.export_measures({"session_id": sid}, fmt="zip")
    print(f"[10] export zip -> {e3}")
    assert Path(e3["path"]).exists()

    # active session
    a = debug_db.session_get_active()
    print(f"[11] active session -> {a['session']['project_name']} id={a['session']['id']}")
    assert a["session"]["id"] == sid

    # close session
    c = debug_db.session_end(sid)
    print(f"[12] session_end -> {c}")

    a2 = debug_db.session_get_active()
    assert a2["session"] is None, a2

    # 最近项目
    rp = debug_db.session_recent_projects()
    print(f"[13] recent projects -> {rp}")

    # overview
    ov = debug_db.stats_overview()
    print(f"[14] overview -> sessions={ov['sessions']} measures={ov['measures']} anomaly={ov['anomaly']}")

    print("\nALL OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
