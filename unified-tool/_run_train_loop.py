# -*- coding: utf-8 -*-
"""一键闭环训练 (轻量版, 防 grid_search 卡顿):
- trials_per_session 降到 80 (air 矩阵小)
- grid_n_random 降到 4000
- 打印 grid_search 子进度日志
"""
import sys, time
sys.path.insert(0, ".")
_LOG = open(r"e:\tof\_train_live.log", "w", encoding="utf-8")
def _p(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    _LOG.write(s + "\n"); _LOG.flush()
from core import algo_train
from core.algo_dll_runner import algo_dll_status

st = algo_dll_status()
_p(f"起始算法: {st.get('i2_version','?')}")

SESSION_IDS = [
    # 对空 air (add=100 纯单段, 能正确累加)
    158, 166, 175, 177, 182, 186, 203,
    # 对空 (固件实测 add=1400, 走 single_shot)
    201, 202,
    # 倒扣 cover
    156, 157,
    # 远距离 target 1256m (add=100 新数据, 能累加) — 这才是真正的远距目标
    162, 164, 173,
    # 滑台 slipway 0-38m 全程
    195, 196, 197, 198, 199, 200,
    # 老基线必过 (整帧, 保 100%)
    64, 65, 68,
]
print(f"session_ids={SESSION_IDS}", flush=True)

# 先建池, 改 settings 降量, 再 train_start
br = algo_train.build_pool_from_session_ids(SESSION_IDS, pool_name="zmulti_pool", trials_per_session=80)
if not br.get("success"):
    print("build pool FAILED:", br.get("error")); sys.exit(1)
pool = br["pool"]
pool["settings"]["trials_per_session"] = 120
pool["settings"]["grid_n_random"] = 5000
pool["settings"]["safety_margin"] = 6   # 余量: T_per_seg 在最小安全门上 +6, 留真实波动缓冲
pool["settings"]["grid_seed"] = 20260529
slots_n = {k: len(v) for k, v in pool["slots"].items() if v}
print("slots:", slots_n, flush=True)
ps = algo_train.pool_save("zmulti_pool", pool)
if not ps.get("success"):
    print("pool_save FAILED:", ps); sys.exit(1)

ts = algo_train.train_start("zmulti_pool", "zmulti-closure")
if not ts.get("success"):
    print("train_start FAILED:", ts.get("error")); sys.exit(1)
task_id = ts["task_id"]
print(f"task_id={task_id}", flush=True)

t0 = time.time()
since = 0
last_step = -1
while True:
    time.sleep(2.5)
    s = algo_train.train_status(task_id, since=since)
    since = s.get("next_since", since)
    for ln in (s.get("logs") or []):
        print("   |", ln, flush=True)
    state = (s or {}).get("state") or ""
    step_idx = (s or {}).get("step_idx", 0)
    if step_idx != last_step:
        print(f"== step {step_idx}/6 ({int(time.time()-t0)}s) ==", flush=True)
        last_step = step_idx
    if state in ("done", "error", "rejected"):
        break
    if time.time() - t0 > 40*60:
        print("TIMEOUT"); break

final = algo_train.train_status(task_id)
_p("\n=== 训练结果 ===")
_p("state:", final.get("state"))
if final.get("error"):
    _p("error:", final.get("error"))
r = final.get("result") or {}
best = r.get("best") or {}
val = r.get("validation") or {}
_p("weights:", best.get("weights"))
_p("T_per_seg:", best.get("T_per_seg"))
_p("air_fp:", best.get("air_fp"), "/", best.get("air_total"))
_p("target_pass_rate:", best.get("target_pass_rate"))
_p("archive_id:", r.get("archive_id"))
_p("old_pass(老基线):", r.get("old_pass"), "/", r.get("old_total"))
_p("slip_msg:", r.get("slip_msg"))
_p("validation fp_per_thousand:", val.get("fp_per_thousand"))
_p("validation false_accept:", val.get("false_accept"), " false_reject:", val.get("false_reject"))
# 每个 target session 的命中
_p("--- 验证集各 session ---")
for su in (r.get("validation", {}).get("sessions") or []):
    _p("  ", su)
_LOG.close()
