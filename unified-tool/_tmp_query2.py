import sqlite3
conn = sqlite3.connect(r'e:\phase1\debug_toll\unified-tool\data\i2_debug.db')
c = conn.cursor()

# Find session 229 related records
c.execute("SELECT DISTINCT session_id FROM segment_records WHERE CAST(session_id AS TEXT) LIKE '%229%'")
sessions = c.fetchall()
print("Sessions with 229:", sessions)

for (sid,) in sessions:
    print(f"\n=== Session {sid} ===")
    c.execute("SELECT id, session_id, ts, distance_mm, uncal_distance_mm, peak_index, peak_val, signal_margin, z_like_x100, score, final_gate, reject_code, stage_id, front_x10, front_recover_idx, confidence_x100 FROM segment_records WHERE session_id=? ORDER BY id LIMIT 30", (sid,))
    rows = c.fetchall()
    cols = [d[0] for d in c.description]
    print("Columns:", cols)
    for r in rows:
        print(dict(zip(cols, r)))

# Also check session_user_labels for 229
c.execute("SELECT * FROM session_user_labels WHERE CAST(session_id AS TEXT) LIKE '%229%'")
labels = c.fetchall()
print("\n=== User labels for 229 ===")
for l in labels:
    print(l)
