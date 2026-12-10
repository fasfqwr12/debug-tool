"""跑 s201/s202/s203 三个 session, 看仿真在 v8.81 算法上的 false-accept 比例.
关键: s201 那批是烧录前固件采的, s202 是烧录后的混合 (39 force100 + 63 正常 1400),
     s203 是新烧录后又跑的 force-stage100.
     
仿真等效检验:
- 仿真 s201 → 0 假 (但固件 6 假)
- 仿真 s202 → ?? (固件 4 假)
- 仿真 s203 → 应该 0 假 (固件 0 假, 一致)
"""
import time, sys
sys.path.insert(0, ".")
import web_api.slipway_api as _sw
api = _sw.SlipwayApiMixin()

start = api.i2_algo_validation_start(
    session_ids=[201, 202, 203], max_accum=14, random_count=300,
    seed=20260515, failure_limit=2000, random_mode="mixed", filter_mode=0,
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
print(f"\n=== v8.81 算法仿真 vs 固件实测 对照 ===\n")
fmt = "  s{sid:<3} 仿真: trial={n:>4} pass={rate:>6}% fp={fa:>3} miss={fr:>3}    | 固件实测对空 false-accept"
for s in sums:
    sid = s.get("session_id")
    fa = s.get("false_accept_count", 0)
    fr = s.get("false_reject_count", 0)
    n = s.get("trial_count", 0)
    rate = s.get("validatable_success_rate", 0)
    fw_actual = {201: '6/62 (9.7%)', 202: '4/63 (6.3%)', 203: '0/31 (0%)'}.get(sid, '?')
    print(fmt.format(sid=sid, n=n, rate=rate, fa=fa, fr=fr) + f": {fw_actual}")

print()
trials = r.get("trials") or []
for sid in (201, 202, 203):
    fa_trials = [t for t in trials if t.get("session_id") == sid and t.get("decision") == "accept"]
    print(f"s{sid} 仿真 false-accept trial ({len(fa_trials)}):")
    for t in fa_trials[:5]:
        print(f"  steps={t.get('steps')} peak_idx={t.get('peak_index')} score={t.get('score')} z={t.get('z_like')} dist_mm={t.get('algo_dist_mm')}")
