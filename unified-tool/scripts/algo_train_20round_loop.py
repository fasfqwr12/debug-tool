"""20 轮训练-验证闭环驱动.

设计:
  - 每轮独立: 训练前把 .c/.h 还原到 baseline (本脚本启动时的现状), 让每轮都是从同一起点探索
  - 不同 grid_seed / safety_margin / n_random 让搜索覆盖不同区域
  - 训练完自动验证 (Step 6 已经做), 收集 fp_per_thousand
  - 全部跑完后, 按 (FP < 3‰ 优先 → target_pass 越高越好) 选出最优, 激活该 archive

输出:
  data/algo_train/loop_runs/loop_<ts>/
    summary.json   # 每轮结果汇总
    progress.txt   # 实时日志
"""
from __future__ import annotations
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import algo_train
from core.algo_dll_runner import (
    build_i2_wave_replay_dll,
    algo_dll_reload,
    algo_dll_status,
    algo_archive_list,
    algo_archive_activate,
    algo_archive_save_current,
)

ALGO_C_DIR = Path(r"E:\phase1\debug_toll\unified-tool\core\algo_c\i2_wave_replay")
C_FILE = ALGO_C_DIR / "i2_tof_algo_core.c"
H_FILE = ALGO_C_DIR / "i2_tof_algo_core.h"

LOOP_ROOT = ROOT / "data" / "algo_train" / "loop_runs"


# ---- 多轮探索参数 ----
ROUND_CONFIGS = [
    # (grid_seed, safety_margin, n_random) — 20 组探索点
    (20260528, 2, 16000),
    (20260528, 3, 16000),
    (20260528, 4, 16000),
    (20260528, 5, 16000),
    (20260615, 2, 20000),
    (20260615, 3, 20000),
    (20260615, 4, 20000),
    (20260722, 2, 18000),
    (20260722, 3, 18000),
    (20260722, 4, 24000),
    (20260830, 2, 22000),
    (20260830, 3, 22000),
    (20260930, 3, 26000),
    (20261015, 2, 20000),
    (20261015, 4, 22000),
    (20261111, 3, 24000),
    (20261111, 4, 26000),
    (20261225, 2, 24000),
    (20261225, 5, 22000),
    (20270301, 3, 30000),
]


def log(loop_dir: Path, msg: str):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(loop_dir / "progress.txt", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def backup_baseline(loop_dir: Path):
    """把当前 .c/.h 留作 baseline; 每轮训练前恢复."""
    bdir = loop_dir / "baseline"
    bdir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(C_FILE, bdir / C_FILE.name)
    shutil.copy2(H_FILE, bdir / H_FILE.name)
    log(loop_dir, f"baseline 备份 -> {bdir}")
    return bdir


def restore_baseline(loop_dir: Path, bdir: Path):
    shutil.copy2(bdir / C_FILE.name, C_FILE)
    shutil.copy2(bdir / H_FILE.name, H_FILE)
    # 重建 dll, reload
    br = build_i2_wave_replay_dll()
    if not br.get("success"):
        log(loop_dir, f"⚠ baseline 重建失败: {br.get('stderr','')[-200:]}")
        return False
    algo_dll_reload()
    return True


def build_default_pool() -> dict:
    """用 suggest_default_pool 自动建池."""
    res = algo_train.suggest_default_pool(trials_per_session=200)
    if not res.get("success"):
        raise RuntimeError(f"build pool 失败: {res.get('error')}")
    return res["pool"]


def save_pool(pool: dict, pool_id: str):
    pool["id"] = pool_id
    res = algo_train.pool_save(pool_id, pool)
    if not res.get("success"):
        raise RuntimeError(f"pool_save 失败: {res}")


def run_one_round(loop_dir: Path, round_idx: int, grid_seed: int, safety_margin: int,
                  n_random: int, pool_id: str) -> dict:
    """跑一轮训练, 返回 (status, validation, archive_id, weights, T_per_seg)."""
    # 1. 改 pool settings
    pool_resp = algo_train.pool_get(pool_id)
    if not pool_resp.get("success"):
        return {"round": round_idx, "state": "error", "error": "pool_get 失败"}
    pool = pool_resp["item"]
    pool["settings"]["safety_margin"] = int(safety_margin)
    pool["settings"]["grid_seed"] = int(grid_seed)
    pool["settings"]["grid_n_random"] = int(n_random)
    pool["settings"]["trials_per_session"] = 200  # 训练用 200 trial/sess
    save_pool(pool, pool_id)

    label = f"loop-r{round_idx:02d}-s{grid_seed}-m{safety_margin}-n{n_random}"
    log(loop_dir, f"--- Round {round_idx}/20: seed={grid_seed} margin={safety_margin} n={n_random} ---")
    ts = algo_train.train_start(pool_id, label)
    if not ts.get("success"):
        return {"round": round_idx, "state": "error", "error": ts.get("error")}
    task_id = ts["task_id"]
    log(loop_dir, f"  task_id={task_id}")

    # 2. 轮询 (最长 25 分钟/轮)
    max_wait = 25 * 60
    t0 = time.time()
    last_step = -1
    last_log = 0.0
    while True:
        time.sleep(3.0)
        st = algo_train.train_status(task_id)
        state = (st or {}).get("state") or ""
        step = (st or {}).get("step") or ""
        step_idx = (st or {}).get("step_idx", 0)
        if step_idx != last_step:
            log(loop_dir, f"  step {step_idx}/6 = {step}")
            last_step = step_idx
        if state in ("done", "error", "rejected"):
            break
        if time.time() - t0 > max_wait:
            log(loop_dir, f"  ⚠ 超时 ({max_wait}s) 放弃这一轮")
            return {"round": round_idx, "state": "timeout", "task_id": task_id}
        if time.time() - last_log > 30.0:
            log(loop_dir, f"  ... still running step={step} idx={step_idx}")
            last_log = time.time()

    final = algo_train.train_status(task_id)
    state = final.get("state")
    result = final.get("result") or {}
    best = result.get("best") or {}
    val = result.get("validation") or {}
    archive_id = result.get("archive_id")
    fp_pct = val.get("fp_per_thousand")
    target_pass_rate = best.get("target_pass_rate")
    air_fp = best.get("air_fp")
    air_total = best.get("air_total")
    weights = best.get("weights")
    summary = {
        "round": round_idx,
        "label": label,
        "state": state,
        "task_id": task_id,
        "grid_seed": grid_seed,
        "safety_margin": safety_margin,
        "n_random": n_random,
        "weights": weights,
        "T_per_seg": best.get("T_per_seg"),
        "air_fp": air_fp,
        "air_total": air_total,
        "air_fp_pct": (air_fp * 100.0 / max(1, air_total)) if air_total else None,
        "target_pass_rate": target_pass_rate,
        "archive_id": archive_id,
        "validation": val,  # {fp_per_thousand, false_accept, false_reject, trial_total, sessions}
        "old_pass": result.get("old_pass"),
        "old_total": result.get("old_total"),
        "slip_msg": result.get("slip_msg"),
        "error": final.get("error"),
    }
    log(loop_dir, f"  >> state={state} archive={archive_id} air_fp={air_fp}/{air_total} "
                  f"target_pass={(target_pass_rate or 0)*100:.1f}% "
                  f"val_fp_per_thousand={fp_pct}")
    return summary


def pick_best(summaries: list) -> dict | None:
    """选最优:
      1. 优先 state=done + validation.fp_per_thousand < 3.0 (千分之三)
      2. 在该集合内 target_pass_rate 越大越好
      3. 同 target_pass_rate, FP 越小越好
      4. 若没人 <3‰, 取 FP 最小的 done"""
    done = [s for s in summaries if s.get("state") == "done" and s.get("archive_id")]
    if not done:
        return None
    # 验证集 FP < 3‰ 的子集
    strict = [s for s in done if (s.get("validation") or {}).get("fp_per_thousand") is not None
              and (s["validation"]["fp_per_thousand"]) < 3.0]
    pool = strict if strict else done
    pool.sort(key=lambda s: (
        -float(s.get("target_pass_rate") or 0),
        float((s.get("validation") or {}).get("fp_per_thousand") or 999),
    ))
    return pool[0]


def main():
    LOOP_ROOT.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    loop_dir = LOOP_ROOT / f"loop_{ts}"
    loop_dir.mkdir(parents=True, exist_ok=True)

    # 0) 算法版本
    st = algo_dll_status()
    log(loop_dir, f"起始算法版本: {st.get('i2_version','?')} hash={(st.get('i2_source_hash','') or '')[:12]}")
    log(loop_dir, f"loop_dir = {loop_dir}")

    # 1) 备份 baseline
    bdir = backup_baseline(loop_dir)

    # 2) 自动建池
    log(loop_dir, "=== 建默认 pool (智能分类) ===")
    pool = build_default_pool()
    pool_id = f"loop_pool_{ts}"
    save_pool(pool, pool_id)
    slots_summary = {k: len(v) for k, v in pool.get("slots", {}).items() if v}
    log(loop_dir, f"pool_id={pool_id} slots={slots_summary}")

    # 3) 20 轮训练
    summaries = []
    t_start = time.time()
    for i, (gs, sm, nr) in enumerate(ROUND_CONFIGS, start=1):
        # 每轮 restore baseline (独立探索)
        ok = restore_baseline(loop_dir, bdir)
        if not ok:
            log(loop_dir, f"⚠ Round {i} 跳过 (baseline 重建失败)")
            continue
        try:
            sm_res = run_one_round(loop_dir, i, gs, sm, nr, pool_id)
        except Exception as exc:
            sm_res = {"round": i, "state": "exception", "error": str(exc)}
            log(loop_dir, f"⚠ Round {i} 异常: {exc}")
        summaries.append(sm_res)
        # 每轮写一次 summary, 防中断丢
        with open(loop_dir / "summary.json", "w", encoding="utf-8") as f:
            json.dump({
                "loop_dir": str(loop_dir),
                "started_at": ts,
                "elapsed_sec": int(time.time() - t_start),
                "rounds_done": i,
                "rounds_total": len(ROUND_CONFIGS),
                "summaries": summaries,
            }, f, ensure_ascii=False, indent=2)

    # 4) 挑最优, 激活
    log(loop_dir, "=" * 60)
    log(loop_dir, f"=== 20 轮完成, 总耗时 {int(time.time()-t_start)}s ===")
    best = pick_best(summaries)
    final = {
        "loop_dir": str(loop_dir),
        "started_at": ts,
        "ended_at": time.strftime("%Y%m%d_%H%M%S"),
        "elapsed_sec": int(time.time() - t_start),
        "rounds": summaries,
        "best": best,
    }
    if best:
        log(loop_dir, f"最优轮: round {best['round']} archive={best.get('archive_id')} "
                      f"target_pass={best.get('target_pass_rate')} "
                      f"val_fp_per_thousand={(best.get('validation') or {}).get('fp_per_thousand')}")
        # 激活最优 archive
        if best.get("archive_id"):
            ar = algo_archive_activate(best["archive_id"])
            log(loop_dir, f"  activate -> success={ar.get('success')}")
            final["activate"] = {
                "success": ar.get("success"),
                "active_archive_id": ar.get("active_archive_id"),
                "error": ar.get("error"),
            }
    else:
        log(loop_dir, "⚠ 没有任何一轮成功完成 (全 error/rejected/timeout)")
    with open(loop_dir / "summary.json", "w", encoding="utf-8") as f:
        json.dump(final, f, ensure_ascii=False, indent=2)
    log(loop_dir, f"summary -> {loop_dir / 'summary.json'}")


if __name__ == "__main__":
    main()
