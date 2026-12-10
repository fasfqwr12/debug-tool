import json
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

p = Path(r"E:/phase1/debug_toll/unified-tool/data/i2_debug.db")
if not p.exists():
    p = Path(r"E:/phase1/debug_toll/unified-tool/runtime/data/i2_debug.db")
print("db", p, "exists", p.exists())
if not p.exists():
    raise SystemExit(1)
con = sqlite3.connect(p)
cur = con.cursor()
cur.execute("SELECT id, project_name, started_at FROM debug_sessions ORDER BY id DESC LIMIT 3")
for s in cur.fetchall():
    print("session", s)
sid = cur.fetchone()
cur.execute("SELECT id, project_name, started_at FROM debug_sessions ORDER BY id DESC LIMIT 1")
row = cur.fetchone()
if not row:
    raise SystemExit(0)
sid = row[0]
print("latest", row)
cur.execute(
    """SELECT target_mm, reflectance, force_stage, distance_mm, wave_b64 IS NOT NULL as has_wave
       FROM range_snapshots WHERE session_id=? ORDER BY id LIMIT 30""",
    (sid,),
)
rows = cur.fetchall()
print("snapshots", len(rows), "shown", min(30, len(rows)))
by_pos = defaultdict(list)
for t, refl, fs, dist, hw in rows:
    by_pos[(round(float(t or 0), 1), refl)].append(fs)
for k, v in list(by_pos.items())[:8]:
    print(" ", k, "stages", v)
cur.execute("SELECT COUNT(*) FROM range_snapshots WHERE session_id=?", (sid,))
print("total snapshots", cur.fetchone()[0])
con.close()
