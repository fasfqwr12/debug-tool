import sqlite3
conn = sqlite3.connect(r'e:\phase1\debug_toll\unified-tool\data\i2_debug.db')
c = conn.cursor()
c.execute("SELECT name FROM sqlite_master WHERE type='table'")
tables = [r[0] for r in c.fetchall()]
print("Tables:", tables)

# Find tables that might contain session/trial data with "229"
for t in tables:
    c.execute(f"PRAGMA table_info({t})")
    cols = [r[1] for r in c.fetchall()]
    print(f"\n{t}: {cols}")
    if len(cols) > 0:
        # Try to find 229-related data
        for col in cols:
            try:
                c.execute(f"SELECT COUNT(*) FROM {t} WHERE CAST({col} AS TEXT) LIKE '%229%'")
                cnt = c.fetchone()[0]
                if cnt > 0:
                    print(f"  ** {col} has {cnt} rows with '229'")
            except:
                pass
