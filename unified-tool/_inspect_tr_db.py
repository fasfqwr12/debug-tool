import json
import sqlite3
from collections import Counter
from pathlib import Path

p = Path(r"E:/phase1/debug_toll/unified-tool/runtime/data/test_records.db")
print("exists", p.exists())
if not p.exists():
    raise SystemExit(1)
con = sqlite3.connect(p)
cur = con.cursor()
cur.execute("SELECT id, test_name, test_type, created_at FROM test_sessions ORDER BY created_at DESC LIMIT 5")
sessions = cur.fetchall()
print("recent sessions:")
for s in sessions:
    print(" ", s)
if not sessions:
    raise SystemExit(0)
sid = sessions[0][0]
cur.execute(
    "SELECT position, reflectance, measured, raw_data FROM data_points WHERE session_id=? ORDER BY timestamp",
    (sid,),
)
rows = cur.fetchall()
print("latest session", sid, "points", len(rows))
fs = []
keys = []
for pos, refl, meas, raw in rows:
    d = json.loads(raw) if raw else {}
    st = d.get("force_stage", d.get("aaee_force_stage"))
    fs.append(st)
    keys.append((refl, round(float(pos or 0), 3)))
print("force_stage dist", Counter(fs))
print("unique (refl,pos)", len(set(keys)))
# show first 12
for pos, refl, meas, raw in rows[:12]:
    d = json.loads(raw) if raw else {}
    print(
        f"  pos={pos} refl={refl} meas={meas} fs={d.get('force_stage')} wave={bool(d.get('wave_b64'))}"
    )
cur.execute(
    "SELECT position, json_extract(raw_data, '$.force_stage') FROM data_points WHERE session_id=? ORDER BY timestamp LIMIT 9",
    (sid,),
)
print("data_points order (pos, fs):")
for r in cur.fetchall():
    print(" ", r)
d0 = json.loads(rows[0][3]) if rows else {}
print("debug_session_id in raw_data:", d0.get("debug_session_id"), d0.get("session_id"))
con.close()
