"""一次性脚本: 看 test_records.db 现有表结构."""
import sqlite3, sys
from pathlib import Path
db_path = Path(__file__).resolve().parent.parent / "data" / "test_records.db"
if not db_path.exists():
    print(f"DB not found: {db_path}"); sys.exit(1)
db = sqlite3.connect(str(db_path))
print(f"DB: {db_path}  size={db_path.stat().st_size} B\n")
print("===== TABLES =====")
for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
    print(f"  {name}")
print("\n===== SCHEMA =====")
for (name, sql) in db.execute("SELECT name, sql FROM sqlite_master WHERE type='table' ORDER BY name"):
    print(f"-- {name}")
    print(sql or "  (no SQL)")
    print()
print("===== ROW COUNT =====")
for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
    n = db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
    print(f"  {name}: {n} rows")
