# -*- coding: utf-8 -*-
"""快速回归: 统一噪声基准后, 对空FP + 老基线 + 目标 是否还OK."""
import sys, time
sys.path.insert(0, ".")
import web_api.slipway_api as _sw
api=_sw.SlipwayApiMixin()
AIR=[67,154,156,157,158,159,165,166,175,176,177,181,182,184,186,201,202,203]
OLD={64:"170m",65:"570m",68:"1250m"}  # 老基线必过
def run(sids,mode,rc):
    s=api.i2_algo_validation_start(session_ids=sids,max_accum=14,random_count=rc,seed=20260515,failure_limit=5000,random_mode=mode,filter_mode=0)
    tid=s.get("task_id"); t0=time.time()
    while True:
        time.sleep(2)
        r=api.i2_algo_validation_status(tid) or {}
        if r.get("state") in ("done","error","cancelled"): break
        if time.time()-t0>400: break
    return (api.i2_algo_validation_status(tid) or {}).get("result") or {}
r=run(AIR,"mixed",150)
sums=r.get("summary") or []
tt=sum(int(x.get("trial_count") or 0) for x in sums); fp=sum(int(x.get("false_accept_count") or 0) for x in sums)
print(f"对空 随机: {tt} trial FP={fp} = {100.0*fp/max(1,tt):.3f}%")
for x in sums:
    if int(x.get('false_accept_count') or 0)>0: print(f"   s{x.get('session_id')}: {x.get('false_accept_count')}/{x.get('trial_count')}")
r=run(list(OLD.keys()),"mixed",100)
print("老基线:")
for x in (r.get("summary") or []):
    print(f"   s{x.get('session_id')} {OLD.get(x.get('session_id'))}: {x.get('validatable_success_rate')}%")
