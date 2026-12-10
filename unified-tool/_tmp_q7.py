import sqlite3
conn = sqlite3.connect(r'e:\phase1\debug_toll\unified-tool\data\i2_debug.db')
c = conn.cursor()

c.execute("SELECT * FROM segment_debug_records WHERE session_id=229 ORDER BY id LIMIT 10")
rows = c.fetchall()
col_names = [d[0] for d in c.description]
print(f"segment_debug_records session 229: {len(rows)} rows")
print(f"Columns: {col_names}")
for r in rows:
    d = dict(zip(col_names, r))
    # Truncate wave_b64
    for k,v in list(d.items()):
        if isinstance(v, str) and len(v) > 200:
            d[k] = v[:200] + "..."
    print(d)
