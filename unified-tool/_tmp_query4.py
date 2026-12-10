import sqlite3, json
conn = sqlite3.connect(r'e:\phase1\debug_toll\unified-tool\data\i2_debug.db')
c = conn.cursor()

# range_snapshots schema
c.execute("PRAGMA table_info(range_snapshots)")
cols = [r for r in c.fetchall()]
print("range_snapshots columns:")
for col in cols:
    print(f"  {col}")

# session 229 data
c.execute("SELECT * FROM range_snapshots WHERE session_id=229")
rows = c.fetchall()
col_names = [d[0] for d in c.description]
print(f"\nSession 229: {len(rows)} rows")
for r in rows[:5]:
    d = dict(zip(col_names, r))
    # Truncate long fields
    for k,v in d.items():
        if isinstance(v, str) and len(v) > 200:
            d[k] = v[:200] + "..."
    print(d)

# Also check debug_measures for 229
c.execute("PRAGMA table_info(debug_measures)")
print("\ndebug_measures columns:", [r[1] for r in c.fetchall()])
c.execute("SELECT * FROM debug_measures WHERE session_id=229 LIMIT 5")
rows2 = c.fetchall()
if rows2:
    col_names2 = [d[0] for d in c.description]
    print(f"\ndebug_measures session 229: {len(rows2)} rows shown")
    for r in rows2:
        d = dict(zip(col_names2, r))
        for k,v in d.items():
            if isinstance(v, str) and len(v) > 200:
                d[k] = v[:200] + "..."
        print(d)

# Check segment_debug_records for 229
c.execute("SELECT * FROM segment_debug_records WHERE session_id=229 LIMIT 3")
rows3 = c.fetchall()
if rows3:
    col_names3 = [d[0] for d in c.description]
    print(f"\nsegment_debug_records session 229:")
    for r in rows3:
        d = dict(zip(col_names3, r))
        for k,v in d.items():
            if isinstance(v, str) and len(v) > 200:
                d[k] = v[:200] + "..."
        print(d)
