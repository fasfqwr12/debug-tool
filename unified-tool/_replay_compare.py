# -*- coding: utf-8 -*-
import sys, base64, struct, ctypes, sqlite3
sys.path.insert(0, r'e:\phase1\debug_toll\unified-tool')
from core.algo_dll_runner import _load_i2_dll, I2WaveOut

db = r'e:\phase1\debug_toll\unified-tool\data\i2_debug.db'
conn = sqlite3.connect(f'file:{db}?mode=ro&immutable=1', uri=True)
conn.row_factory = sqlite3.Row
cur = conn.cursor()

lib, path, ver = _load_i2_dll()
print('dll:', path)

def b64_to_u16(b64, freq, add):
    raw = base64.b64decode(b64)
    n = len(raw) // 2
    vals = list(struct.unpack(f'>{n}H', raw[:n*2]))
    if len(vals) > 2 and freq and add and vals[0] == freq and vals[1] == add:
        vals = vals[2:]
    return vals

K = 2143447740
B = {0: -1975, 1: -2398, 2: -6394}

rows = cur.execute(
    "SELECT id, wave_b64, freq_raw, add_num_wave, distance_mm, uncal_distance_mm, "
    "stage, pulse_width, target_mm, front_x10 "
    "FROM range_snapshots ORDER BY id DESC LIMIT 8"
).fetchall()

print()
print("id | tgt | fw_dist | fw_uncal | fw_fx | DLL_cal | DLL_uncal | DLL_fx | DLL_stage | K*DLL_fx+b")
for r in rows:
    if not r['wave_b64']:
        print(f"  id={r['id']} no wave")
        continue
    wave = b64_to_u16(r['wave_b64'], r['freq_raw'], r['add_num_wave'])[:1600]
    arr = (ctypes.c_uint16 * len(wave))(*wave)
    out = I2WaveOut()
    st = int(r['stage'] or 0)
    try:
        lib.i2_wave_replay_set_runtime_context(ctypes.c_int32(st), ctypes.c_int32(int(r['freq_raw'] or 0)))
    except Exception:
        pass
    try:
        lib.i2_wave_replay_set_runtime_pulse_width(ctypes.c_int32(int(r['pulse_width'] or 0)))
    except Exception:
        pass
    lib.i2_wave_replay_run(arr, ctypes.c_uint16(len(wave)), ctypes.byref(out))

    dll_expect = None
    try:
        dll_expect = round((out.front_x10 * K + 5000000) // 10000000 + B.get(st, 0))
    except:
        dll_expect = 'NA'

    print(f"  {r['id']} | tgt={r['target_mm']} | fw_dist={r['distance_mm']} | "
          f"fw_uncal={r['uncal_distance_mm']} | fw_fx={r['front_x10']} | "
          f"DLLcal={out.cal_dist_mm} | DLLuncal={out.uncal_dist_mm} | "
          f"DLLfx={out.front_x10} | S{out.stage_id} | K*fx+b={dll_expect}")
conn.close()
