import sqlite3
conn = sqlite3.connect(r'e:\phase1\debug_toll\unified-tool\data\i2_debug.db')
c = conn.cursor()

# range_snapshots schema
c.execute("PRAGMA table_info(range_snapshots)")
print("range_snapshots columns:")
for r in c.fetchall():
    print(f"  {r}")

# session 229 data - key fields
c.execute("SELECT * FROM range_snapshots WHERE session_id=229")
rows = c.fetchall()
col_names = [d[0] for d in c.description]
print(f"\nsession 229: {len(rows)} rows")
for r in rows[:5]:
    d = dict(zip(col_names, r))
    # Truncate long fields
    for k,v in list(d.items()):
        if isinstance(v, str) and len(v) > 300:
            d[k] = v[:300] + "..."
    print(d)
