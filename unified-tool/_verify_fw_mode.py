# -*- coding: utf-8 -*-
"""固件顺序模式 (random_mode='firmware') vs 固件实测 对照.
firmware 模式: 按采集顺序切窗口, 每窗口 = 固件一次测距, monitor 早退.
"""
import time, sys
sys.path.insert(0, ".")
import web_api.slipway_api as _sw
api = _sw.SlipwayApiMixin()

start = api.i2_algo_validation_start(
    session_ids=[201, 202, 203], max_accum=14, random_count=0,
    seed=20260515, failure_limit=2000, random_mode="firmware", filter_mode=0,
)
task_id = start.get("task_id")
print(f"task_id={task_id}", flush=True)

t0 = time.time()
while True:
    time.sleep(2.0)
    sres = api.i2_algo_validation_status(task_id) or {}
    if sres.get("state") in ("done", "error", "cancelled"):
        break
    if time.time() - t0 > 300:
        break

final = api.i2_algo_validation_status(task_id) or {}
r = final.get("result") or {}
sums = r.get("summary") or []
print("\n=== firmware 顺序模式 仿真 vs 固件实测 ===\n")
fw_actual = {201: '6/62 (9.7%)', 202: '4/63 (6.3%)', 203: '0/31 (0%)'}
for s in sums:
    sid = s.get("session_id")
    fa = s.get("false_accept_count", 0)
    n = s.get("trial_count", 0)
    rate = s.get("validatable_success_rate", 0)
    print(f"  s{sid}: 仿真窗口数={n} pass={rate}% false_accept={fa}  | 固件实测: {fw_actual.get(sid,'?')}")

print()
trials = r.get("trials") or []
for sid in (201, 202, 203):
    fa_t = [t for t in trials if t.get("session_id") == sid and t.get("decision") == "accept" and t.get("expected") == "reject"]
    print(f"s{sid} 误放窗口 ({len(fa_t)}):")
    for t in fa_t[:8]:
        print(f"  steps={t.get('steps')} start_id={t.get('start_measure_id')} peak_idx={t.get('peak_index')} score={t.get('score')} z={t.get('z_like')} dist_mm={t.get('algo_dist_mm')}")
