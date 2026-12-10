import sqlite3
conn = sqlite3.connect(r'e:\phase1\debug_toll\unified-tool\data\i2_debug.db')
c = conn.cursor()
c.execute("SELECT name FROM sqlite_master WHERE type='table'")
tables = [r[0] for r in c.fetchall()]
print("Tables:", tables)

# Check segment_debug_records for 229
for t in tables:
    c.execute(f"PRAGMA table_info({t})")
    cols = [r[1] for r in c.fetchall()]
    if 'session_id' in cols:
        c.execute(f"SELECT DISTINCT session_id FROM {t} WHERE CAST(session_id AS TEXT) LIKE '%229%' LIMIT 5")
        sids = c.fetchall()
        if sids:
            print(f"\n{t} sessions with 229:", sids)
