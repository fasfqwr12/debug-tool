# -*- coding: utf-8 -*-
"""当前 active 算法全面体检: 对空FP / 目标命中 / 老基线, 固件顺序 + 随机模式双跑."""
import sys, time
sys.path.insert(0, ".")
import web_api.slipway_api as _sw
from core.algo_dll_runner import algo_dll_status
api = _sw.SlipwayApiMixin()

st = algo_dll_status()
print("算法版本:", st.get("i2_version"))
print()

AIR = [67,154,156,157,158,159,165,166,175,176,177,181,182,184,186,201,202,203]  # 期望 reject (s157/167已清理)
# 远距离用最近几天的正确新数据(add=100可累加), 不用老的 s128(stage3整帧)
TGT = {64:"170m",65:"570m",68:"1250m",162:"1256m新",164:"1256m新2",173:"1256m全测",197:"滑台0-38m",200:"滑台0-38m"}

def run(sids, mode, rc):
    s = api.i2_algo_validation_start(session_ids=sids, max_accum=14, random_count=rc, seed=20260515,
                                     failure_limit=5000, random_mode=mode, filter_mode=0)
    tid=s.get("task_id"); t0=time.time()
    while True:
        time.sleep(2)
        r = api.i2_algo_validation_status(tid) or {}
        if r.get("state") in ("done","error","cancelled"): break
        if time.time()-t0>400: break
    return (api.i2_algo_validation_status(tid) or {}).get("result") or {}

for mode, rc, name in (("firmware",0,"固件顺序(真实路径)"), ("mixed",200,"随机压力")):
    print(f"========== {name} ==========")
    # air
    r = run(AIR, mode, rc)
    sums = r.get("summary") or []
    tt=sum(int(x.get("trial_count") or 0) for x in sums); fp=sum(int(x.get("false_accept_count") or 0) for x in sums)
    print(f"  对空: {tt} trial, FP={fp} = {100.0*fp/max(1,tt):.3f}%")
    bad=[(x.get('session_id'),x.get('false_accept_count'),x.get('trial_count')) for x in sums if int(x.get('false_accept_count') or 0)>0]
    for sid,f,n in bad: print(f"     s{sid}: {f}/{n}")
    # target
    r = run(list(TGT.keys()), mode, rc)
    sums = r.get("summary") or []
    print("  目标命中:")
    for x in sums:
        sid=x.get("session_id"); rate=x.get("validatable_success_rate",0)
        print(f"     s{sid} {TGT.get(sid,'')}: {rate}%")
    print()
