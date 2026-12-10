import json
import sqlite3
from collections import Counter

sid = "e73f2951-7af1-43e9-9afd-7fbe3eb5fe31"
con = sqlite3.connect(r"E:/phase1/debug_toll/unified-tool/runtime/data/test_records.db")
cur = con.cursor()
cur.execute(
    "SELECT position, reflectance, raw_data FROM data_points WHERE session_id=? ORDER BY timestamp",
    (sid,),
)
groups = Counter()
stage_lists = {}
for pos, refl, raw in cur.fetchall():
    d = json.loads(raw) if raw else {}
    key = (round(float(pos or 0), 3), int(refl or 0))
    groups[key] += 1
    stage_lists.setdefault(key, []).append(d.get("force_stage"))

print("unique (pos,refl)", len(groups))
print("count dist", Counter(groups.values()))
bad = {k: v for k, v in stage_lists.items() if sorted(v) != [0, 1, 2] and len(v) <= 3}
print("keys without full S0S1S2 (first 10):", list(bad.items())[:10])
# compare debug 220 snapshots for same reflectance 90
con2 = sqlite3.connect(r"E:/phase1/debug_toll/unified-tool/data/i2_debug.db")
cur2 = con2.cursor()
cur2.execute(
    "SELECT target_mm, GROUP_CONCAT(force_stage) FROM range_snapshots WHERE session_id=220 AND reflectance='90' GROUP BY target_mm ORDER BY target_mm LIMIT 8"
)
print("debug220 refl90 snapshots per target:")
for r in cur2.fetchall():
    print(" ", r)
