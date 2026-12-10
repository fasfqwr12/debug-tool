"""Baseline inspection for sessions 211/214 (front structural stray) on current v8.86 DLL.
Confirms root cause: is the real rear peak being over-blocked by front_recover?
Runs each captured wave through the current DLL and prints the key trace lines."""
import sqlite3
import sys
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
DB = ROOT / "data" / "i2_debug.db"

from core.algo_dll_runner import run_i2_wave_replay_dll, _load_i2_dll

try:
    _, dll_path, dll_ver = _load_i2_dll()
    print("DLL:", dll_ver, "|", dll_path)
except Exception as exc:
    print("DLL load failed:", exc)

con = sqlite3.connect(str(DB))
con.row_factory = sqlite3.Row
cur = con.cursor()

COLS = "id, session_id, success, distance_mm, uncal_distance_mm, pulse_width, stage, front_x10, stop_reason, peak_pos, peak_val, noise_max, freq_raw, wave_b64, raw_hex, note, target_mm, actual_pos_mm"

# pick out the interesting trace lines
KEEP = ("\u5e95\u566a\u4f30\u8ba1", "\u6c47\u603b:", "\u5019\u9009[", "\u53ef\u4fe1\u5224\u51b3")

def trace_lines(trace):
    out = []
    for ln in (trace or "").splitlines():
        s = ln.strip()
        if any(k in s for k in KEEP):
            out.append(s)
    return out

for sess in (211, 214):
    cur.execute(f"SELECT {COLS} FROM range_snapshots WHERE session_id=? ORDER BY id", (sess,))
    rows = cur.fetchall()
    print("\n" + "=" * 90)
    lbl = "211=\u9ed1\u5e03\u524d\u6709\u6321\u98ce" if sess == 211 else "214=\u9ed1\u9776\u524d\u6709\u906e\u632628m"
    print(f"SESSION {sess}  ({lbl})  rows={len(rows)}")
    for r in rows:
        res = {k: r[k] for k in r.keys()}
        rep = run_i2_wave_replay_dll(res)
        rec_d = r["distance_mm"]
        tgt = r["target_mm"]
        print("-" * 80)
        print(f"id={r['id']} stage={r['stage']} freq={r['freq_raw']} rec_dist={rec_d} target={tgt} fw_front_x10={r['front_x10']} fw_peak_pos={r['peak_pos']} note={r['note']}")
        if not rep.get("success") and rep.get("source_kind"):
            print("   replay:", rep.get("source_kind"), rep.get("reason"))
        for ln in trace_lines(rep.get("dll_trace") or rep.get("trace") or ""):
            print("   ", ln)

con.close()
