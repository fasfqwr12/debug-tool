# -*- coding: utf-8 -*-
"""直接把 s201 的 6 条假目标 range_snapshot 波 (add=1400 固件最终波)
喂给 v8.82 算法核 single-shot 重放, 看算法核怎么判.
这是固件实际喂算法的输入 (固件 14x100 累完的最终波)."""
import sys, base64, struct, ctypes
sys.path.insert(0, ".")
import sqlite3
from core.algo_dll_runner import _load_i2_dll, I2WaveOut

db = r'e:\phase1\debug_toll\unified-tool\data\i2_debug.db'
conn = sqlite3.connect(db)
conn.row_factory = sqlite3.Row
cur = conn.cursor()

lib, path, ver = _load_i2_dll()
print("dll:", path)
try:
    print("ver:", lib.i2_wave_replay_version())
except Exception:
    pass

def b64_to_u16(b64, freq, add):
    raw = base64.b64decode(b64)
    n = len(raw)//2
    vals = list(struct.unpack(f">{n}H", raw[:n*2]))
    # strip meta words if present
    if len(vals) > 2 and freq and add and vals[0]==freq and vals[1]==add:
        vals = vals[2:]
    return vals

for sid in (201, 202):
    print(f"\n=== session {sid} range_snapshot 假目标重放 (v8.82) ===")
    rows = cur.execute("SELECT id, wave_b64, freq_raw, add_num_wave, distance_mm, peak_pos, peak_val, noise_max, stage FROM range_snapshots WHERE session_id=? AND distance_mm>0 ORDER BY id", (sid,)).fetchall()
    for r in rows:
        wave = b64_to_u16(r['wave_b64'], r['freq_raw'], r['add_num_wave'])[:1600]
        arr = (ctypes.c_uint16 * len(wave))(*wave)
        out = I2WaveOut()
        # set runtime context: stage 2, freq from row
        try:
            lib.i2_wave_replay_set_runtime_context(ctypes.c_int32(2), ctypes.c_int32(int(r['freq_raw'] or 0)))
        except Exception:
            pass
        lib.i2_wave_replay_run(arr, ctypes.c_uint16(len(wave)), ctypes.byref(out))
        print(f"  id={r['id']} stored_dist={r['distance_mm']} stored_peak_pos={r['peak_pos']} freq={r['freq_raw']} add={r['add_num_wave']}")
        print(f"    -> algo: final_gate={out.final_gate} peak_index={out.peak_index} peak_val={out.peak_val} score={out.score} reject={out.reject_reason} cal_dist_mm={out.cal_dist_mm} uncal={out.uncal_dist_mm} margin={out.signal_margin} thr={out.adaptive_thr} z={out.z_like_x100} multi={out.multi_peak_ratio_x100}")
conn.close()
