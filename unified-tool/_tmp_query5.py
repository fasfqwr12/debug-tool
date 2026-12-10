import sqlite3
conn = sqlite3.connect(r'e:\phase1\debug_toll\unified-tool\data\i2_debug.db')
c = conn.cursor()

# Focus on debug_measures for session 229 - key fields only
c.execute("""SELECT id, ts, success, distance_mm, uncal_dist_mm, peak_index, peak_val, 
             front_x10, pulse_width, stage, reject_code, seg_count, amplitude, baseline,
             quality_x1000, signal_norm100
             FROM debug_measures WHERE session_id=229 ORDER BY id""")
rows = c.fetchall()
col_names = [d[0] for d in c.description]
print(f"debug_measures session 229: {len(rows)} rows")
for r in rows[:20]:
    d = dict(zip(col_names, r))
    print(d)
