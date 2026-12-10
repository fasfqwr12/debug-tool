"""
算法迭代台核心模块.

职责:
- 管理"测试集"(冻结的输入参数, 用于复用)
- 管理"回归运行"(一次 closure + 自动分诊)
- 自动分诊样本到 4 大类
- 异步执行回归: start_run → 后台 thread + subprocess, status/log 接口轮询

数据落地:
    data/algo_iter/
    ├── testsets.json
    ├── testsets/<id>.json
    ├── regressions.json
    └── regressions/<id>/{meta,triage,samples}.json
"""
from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from threading import Lock
from typing import Any, Dict, List, Optional, Tuple

from core.i2_algo_storage import PK_CACHE_DB, prune_cache_runs


_BASE_DIR = Path(__file__).resolve().parent.parent
ITER_ROOT = _BASE_DIR / "data" / "algo_iter"
TESTSETS_INDEX = ITER_ROOT / "testsets.json"
TESTSETS_DIR = ITER_ROOT / "testsets"
REGRESSIONS_INDEX = ITER_ROOT / "regressions.json"
REGRESSIONS_DIR = ITER_ROOT / "regressions"
CLOSURE_SCRIPT = _BASE_DIR / "scripts" / "tof_algo_pk_metric_closure.py"

_LOCK = Lock()


# 4 个默认测试集 (内置, 第一次访问时自动落盘)
DEFAULT_TESTSETS = [
    {
        "id": "default_old_baseline",
        "name": "🛡️ 老基线守门",
        "description": "64 65 66 67 68 (必须 100/100 的释放保护)",
        "sessions": [64, 65, 66, 67, 68],
        "trials": 100,
        "max_accum": 14,
        "seed": 20260527,
        "random_mode": "sample",
        "filter_mode": 0,
        "top_n": 5,
        "freq_split": False,  # 不需要 152 单独 cap=10
        "preset": True,
    },
    {
        "id": "default_air_guard",
        "name": "🚨 air/cover 守门",
        "description": "67 129 154 158 159 175 (空场/盖板必须 reject 100/100)",
        "sessions": [67, 129, 154, 158, 159, 175],
        "trials": 100,
        "max_accum": 14,
        "seed": 20260527,
        "random_mode": "sample",
        "filter_mode": 0,
        "top_n": 5,
        "freq_split": False,
        "preset": True,
    },
    {
        "id": "default_weak_target",
        "name": "🎯 弱目标",
        "description": "150 152 153 161 162 173 (弱信号, cap 内可能不可分)",
        "sessions": [150, 152, 153, 161, 162, 173],
        "trials": 100,
        "max_accum": 14,
        "seed": 20260527,
        "random_mode": "sample",
        "filter_mode": 0,
        "top_n": 5,
        "freq_split": True,  # 152 是 2k 单独 cap=10
        "preset": True,
    },
    {
        "id": "default_front_stray",
        "name": "🧱 前端结构杂光/低端相连",
        "description": "210 211 212 214 (211黑布前挡风, 214黑靶前遮挡28m). 前端结构杂光必须被忽略, 后峰能接管或 reject",
        "sessions": [210, 211, 212, 214],
        "trials": 100,
        "max_accum": 14,
        "seed": 20260527,
        "random_mode": "sample",
        "filter_mode": 0,
        "top_n": 5,
        "freq_split": False,
        "preset": True,
    },
    {
        "id": "default_full_set",
        "name": "🌍 全集 (run 139)",
        "description": "16 套全集 (老基线 + air + 弱目标), 对应 skill 中 run 139",
        "sessions": [64, 65, 66, 67, 68, 129, 150, 152, 153, 154, 158, 159, 161, 162, 173, 175],
        "trials": 100,
        "max_accum": 14,
        "seed": 20260527,
        "random_mode": "sample",
        "filter_mode": 0,
        "top_n": 5,
        "freq_split": True,
        "preset": True,
    },
]

# 2k 频段对应的 session id, freq_split 时这些用 cap=10
SESSIONS_2K = {152, 173, 175}


# 分诊阈值 (可后续做成可调)
T_STRONG_Z = 4.0  # target_zone z >= 4 视为"真有信号"


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------
def _ensure_dirs():
    ITER_ROOT.mkdir(parents=True, exist_ok=True)
    TESTSETS_DIR.mkdir(parents=True, exist_ok=True)
    REGRESSIONS_DIR.mkdir(parents=True, exist_ok=True)


def _load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as fp:
            return json.load(fp)
    except Exception:
        return default


def _save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# TestSet 管理
# ---------------------------------------------------------------------------
def _seed_default_testsets():
    _ensure_dirs()
    first_time = not TESTSETS_INDEX.exists()
    index = _load_json(TESTSETS_INDEX, {"version": 1, "items": []}) if not first_time else {"version": 1, "items": []}
    index_items = list(index.get("items") or [])
    known_ids = {it.get("id") for it in index_items if it.get("id")}
    # 已落盘的 testset 文件也算已存在 (避免重复 seed 用户改过的预设)
    for f in TESTSETS_DIR.glob("*.json"):
        known_ids.add(f.stem)
    added = False
    for ts in DEFAULT_TESTSETS:
        # 非破坏性: 只补齐缺失的预设, 不覆盖用户已存在/已改的同名 testset
        if ts["id"] in known_ids:
            continue
        item = dict(ts)
        item["created_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _save_json(TESTSETS_DIR / f"{item['id']}.json", item)
        index_items.append({"id": item["id"], "name": item["name"], "description": item["description"]})
        known_ids.add(item["id"])
        added = True
    if first_time or added:
        _save_json(TESTSETS_INDEX, {"version": 1, "items": index_items})


def testset_list() -> Dict[str, Any]:
    with _LOCK:
        _seed_default_testsets()
        out = []
        for f in sorted(TESTSETS_DIR.glob("*.json")):
            data = _load_json(f, None)
            if isinstance(data, dict) and data.get("id"):
                out.append(data)
        # preset 在前
        out.sort(key=lambda x: (not bool(x.get("preset")), x.get("name") or x.get("id") or ""))
        return {"success": True, "items": out}


def testset_get(testset_id: str) -> Dict[str, Any]:
    with _LOCK:
        _seed_default_testsets()
        path = TESTSETS_DIR / f"{testset_id}.json"
        if not path.exists():
            return {"success": False, "error": f"测试集不存在: {testset_id}"}
        return {"success": True, "item": _load_json(path, {})}


def testset_save(testset: Dict[str, Any]) -> Dict[str, Any]:
    with _LOCK:
        _ensure_dirs()
        if not isinstance(testset, dict):
            return {"success": False, "error": "testset 必须是 dict"}
        ts_id = str(testset.get("id") or "").strip()
        if not ts_id:
            ts_id = "user_" + time.strftime("%Y%m%d_%H%M%S")
        sessions = testset.get("sessions") or []
        if not isinstance(sessions, list) or not sessions:
            return {"success": False, "error": "sessions 不能为空"}
        try:
            sessions = [int(s) for s in sessions]
        except Exception:
            return {"success": False, "error": "sessions 必须是整数列表"}
        item = {
            "id": ts_id,
            "name": str(testset.get("name") or ts_id),
            "description": str(testset.get("description") or ""),
            "sessions": sessions,
            "trials": int(testset.get("trials") or 100),
            "max_accum": int(testset.get("max_accum") or 14),
            "seed": int(testset.get("seed") or 20260527),
            "random_mode": str(testset.get("random_mode") or "sample"),
            "filter_mode": int(testset.get("filter_mode") or 0),
            "top_n": int(testset.get("top_n") or 5),
            "freq_split": bool(testset.get("freq_split", False)),
            "preset": False,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        _save_json(TESTSETS_DIR / f"{ts_id}.json", item)
        # rebuild index
        index = _load_json(TESTSETS_INDEX, {"version": 1, "items": []})
        index_items = [it for it in (index.get("items") or []) if it.get("id") != ts_id]
        index_items.append({"id": ts_id, "name": item["name"], "description": item["description"]})
        _save_json(TESTSETS_INDEX, {"version": 1, "items": index_items})
        return {"success": True, "item": item}


def testset_delete(testset_id: str) -> Dict[str, Any]:
    with _LOCK:
        path = TESTSETS_DIR / f"{testset_id}.json"
        if not path.exists():
            return {"success": False, "error": f"测试集不存在: {testset_id}"}
        data = _load_json(path, {})
        if data.get("preset"):
            return {"success": False, "error": "默认测试集不能删除"}
        path.unlink()
        index = _load_json(TESTSETS_INDEX, {"version": 1, "items": []})
        index["items"] = [it for it in (index.get("items") or []) if it.get("id") != testset_id]
        _save_json(TESTSETS_INDEX, index)
        return {"success": True, "deleted": testset_id}


# ---------------------------------------------------------------------------
# Regression: 跑闭环
# ---------------------------------------------------------------------------
# 全局任务状态: run_id -> dict(progress)
_RUN_TASKS: Dict[str, Dict[str, Any]] = {}
_RUN_TASKS_LOCK = Lock()


def _task_get(run_id: str) -> Optional[Dict[str, Any]]:
    with _RUN_TASKS_LOCK:
        t = _RUN_TASKS.get(run_id)
        if t is None:
            return None
        # 浅拷贝，但 logs 单独 list(deque)
        snap = dict(t)
        snap["logs"] = list(t.get("logs") or [])
        return snap


def _task_set(run_id: str, **kw):
    with _RUN_TASKS_LOCK:
        t = _RUN_TASKS.get(run_id)
        if t is None:
            return
        t.update(kw)


def _task_log(run_id: str, line: str, level: str = "info"):
    line = (line or "").rstrip()
    if not line:
        return
    with _RUN_TASKS_LOCK:
        t = _RUN_TASKS.get(run_id)
        if t is None:
            return
        logs = t.setdefault("logs", deque(maxlen=400))
        logs.append({"t": time.strftime("%H:%M:%S"), "level": level, "msg": line[:600]})
        # 解析进度信号
        m = re.search(r"trial\s+(\d+)\s*/\s*(\d+)", line)
        if m:
            t["trial_done"] = int(m.group(1))
            t["trial_total"] = int(m.group(2))
        m = re.search(r"session\s+(\d+)", line, re.IGNORECASE)
        if m:
            t["last_session"] = int(m.group(1))


def _algo_status_snapshot() -> Dict[str, Any]:
    try:
        from core.algo_dll_runner import algo_dll_status
        s = algo_dll_status() or {}
        return {
            "version": s.get("i2_version") or "",
            "summary": s.get("i2_summary") or "",
            "build_stamp": s.get("i2_build_stamp") or "",
            "abi_version": s.get("i2_abi_version") or 0,
            "source_hash": s.get("i2_source_hash") or "",
        }
    except Exception:
        return {}


def _run_closure_subprocess_streaming(run_id: str, sessions: List[int], max_accum: int, trials: int, seed: int,
                                      random_mode: str, filter_mode: int, top_n: int, note: str) -> Tuple[int, Optional[int]]:
    """流式跑 closure 子进程，把 stdout/stderr 实时写到任务日志，返回 (rc, cache_run_id)."""
    cmd = [
        sys.executable, "-u", str(CLOSURE_SCRIPT),
        "--sessions", *[str(s) for s in sessions],
        "--trials", str(int(trials)),
        "--max-accum", str(int(max_accum)),
        "--seed", str(int(seed)),
        "--random-mode", random_mode,
        "--top-n", str(int(top_n)),
        "--filter-mode", str(int(filter_mode)),
        "--result-profile", "triage",
        "--note", note or "",
    ]
    _task_log(run_id, f"$ closure: sessions={sessions} cap={max_accum} trials={trials}", "info")
    try:
        proc = subprocess.Popen(
            cmd, cwd=str(_BASE_DIR),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
    except Exception as exc:
        _task_log(run_id, f"启动失败: {exc}", "error")
        return -1, None
    cache_run_id: Optional[int] = None
    try:
        for line in iter(proc.stdout.readline, ""):
            line = line.rstrip()
            if not line:
                continue
            _task_log(run_id, line, "info")
            # 抓 cache run_id
            if "run_id" in line.lower():
                m = re.search(r"run_id\s+(\d+)", line)
                if m:
                    cache_run_id = int(m.group(1))
        proc.stdout.close()
        rc = proc.wait()
    except Exception as exc:
        _task_log(run_id, f"读取输出异常: {exc}", "error")
        try:
            proc.kill()
        except Exception:
            pass
        rc = -1
    return rc, cache_run_id


def _execute_regression(run_id: str, testset_id: str, note: str):
    """后台 thread 执行回归全过程."""
    cache_run_ids: List[int] = []
    retention: Optional[Dict[str, Any]] = None
    try:
        ts_resp = testset_get(testset_id)
        if not ts_resp.get("success"):
            _task_set(run_id, state="error", error=ts_resp.get("error"), finished_at=time.strftime("%Y-%m-%d %H:%M:%S"))
            _task_log(run_id, f"测试集错误: {ts_resp.get('error')}", "error")
            return
        ts = ts_resp["item"]
        sessions = list(ts.get("sessions") or [])
        algo_meta = _algo_status_snapshot()
        out_dir = REGRESSIONS_DIR / run_id
        out_dir.mkdir(parents=True, exist_ok=True)
        _task_log(run_id, f"算法版本: {algo_meta.get('version','?')}", "info")
        _task_log(run_id, f"source_hash: {algo_meta.get('source_hash','?')[:16]}...", "info")

        sub_runs = []
        if ts.get("freq_split"):
            s2k = [s for s in sessions if s in SESSIONS_2K]
            s_else = [s for s in sessions if s not in SESSIONS_2K]
            if s_else:
                sub_runs.append({"sessions": s_else, "max_accum": int(ts.get("max_accum") or 14)})
            if s2k:
                sub_runs.append({"sessions": s2k, "max_accum": 10})
        else:
            sub_runs.append({"sessions": sessions, "max_accum": int(ts.get("max_accum") or 14)})

        _task_set(run_id, state="running", sub_runs_total=len(sub_runs), sub_runs_done=0,
                  trial_total=int(ts.get("trials") or 100) * len(sessions),
                  trial_done=0, last_session=0)

        for i, sub in enumerate(sub_runs, 1):
            _task_log(run_id, f"=== 子任务 {i}/{len(sub_runs)}: sessions={sub['sessions']} cap={sub['max_accum']} ===", "info")
            rc, rid = _run_closure_subprocess_streaming(
                run_id=run_id,
                sessions=sub["sessions"],
                max_accum=sub["max_accum"],
                trials=int(ts.get("trials") or 100),
                seed=int(ts.get("seed") or 20260527),
                random_mode=str(ts.get("random_mode") or "sample"),
                filter_mode=int(ts.get("filter_mode") or 0),
                top_n=int(ts.get("top_n") or 5),
                note=f"{run_id}/{note}".strip("/"),
            )
            if rc != 0:
                _task_set(run_id, state="error", error=f"closure 失败 rc={rc}", finished_at=time.strftime("%Y-%m-%d %H:%M:%S"))
                _task_log(run_id, f"closure 失败 rc={rc}", "error")
                return
            if rid is not None:
                cache_run_ids.append(rid)
                _task_log(run_id, f"  ✓ cache run_id={rid}", "info")
            _task_set(run_id, sub_runs_done=i)

        _task_log(run_id, "=== 分诊 ===", "info")
        _task_set(run_id, state="triaging")
        triage = _triage_runs(cache_run_ids, ts)
        sm = triage.get("summary") or {}
        _task_log(run_id, f"  total={sm.get('total')} success={sm.get('success_rate')}% TP={sm.get('TP_ok')} TN={sm.get('TN_ok')}", "info")
        _task_log(run_id, f"  FP_top_close(可救)={sm.get('FP_topset_indistinguishable')} FN_signal(可救)={sm.get('FN_signal_present_but_missed')}", "info")
        _task_log(run_id, f"  FP_signal={sm.get('FP_signal_present')} FN_nosig={sm.get('FN_no_signal')}", "info")

        try:
            retention = prune_cache_runs(cache_run_ids, PK_CACHE_DB, keep_trials=False)
            _task_log(run_id, f"  cache已归档为索引+汇总: {retention.get('deleted', {})}", "info")
        except Exception as exc:
            retention = {"success": False, "error": str(exc), "run_ids": cache_run_ids}
            _task_log(run_id, f"  cache归档失败: {exc}", "warn")

        finished_at = time.strftime("%Y-%m-%d %H:%M:%S")
        meta = {
            "id": run_id,
            "testset_id": ts.get("id"),
            "testset_name": ts.get("name"),
            "testset_snapshot": ts,
            "started_at": _task_get(run_id).get("started_at"),
            "finished_at": finished_at,
            "note": note or "",
            "algo": algo_meta,
            "cache_run_ids": cache_run_ids,
            "summary": triage.get("summary"),
            "session_summary": triage.get("session_summary"),
            "cache_retention": retention,
        }
        _save_json(out_dir / "meta.json", meta)
        _save_json(out_dir / "triage.json", triage)

        with _LOCK:
            index = _load_json(REGRESSIONS_INDEX, {"version": 1, "items": []})
            items = list(index.get("items") or [])
            items.insert(0, {
                "id": run_id,
                "testset_id": ts.get("id"),
                "testset_name": ts.get("name"),
                "started_at": meta["started_at"],
                "finished_at": finished_at,
                "algo_version": algo_meta.get("version"),
                "algo_source_hash": algo_meta.get("source_hash"),
                "summary": triage.get("summary"),
            })
            _save_json(REGRESSIONS_INDEX, {"version": 1, "items": items})

        _task_set(run_id, state="done", finished_at=finished_at, summary=triage.get("summary"))
        _task_log(run_id, "✓ 完成", "info")
    except Exception as exc:
        _task_set(run_id, state="error", error=str(exc), finished_at=time.strftime("%Y-%m-%d %H:%M:%S"))
        _task_log(run_id, f"异常: {exc}", "error")
    finally:
        if cache_run_ids and not (retention or {}).get("success"):
            try:
                fallback = prune_cache_runs(cache_run_ids, PK_CACHE_DB, keep_trials=False)
                _task_log(run_id, f"cache异常收尾已归档: {fallback.get('deleted', {})}", "info")
            except Exception as exc:
                _task_log(run_id, f"cache异常收尾归档失败: {exc}", "warn")


def regression_start(testset_id: str, note: str = "") -> Dict[str, Any]:
    """异步开始回归: 立即返回 run_id, 后台 thread 执行."""
    with _LOCK:
        _ensure_dirs()
    if not testset_id:
        return {"success": False, "error": "testset_id 不能为空"}
    # 先验证测试集存在
    ts_resp = testset_get(testset_id)
    if not ts_resp.get("success"):
        return ts_resp
    run_id = "reg_" + time.strftime("%Y%m%d_%H%M%S")
    started_at = time.strftime("%Y-%m-%d %H:%M:%S")
    with _RUN_TASKS_LOCK:
        _RUN_TASKS[run_id] = {
            "run_id": run_id,
            "testset_id": testset_id,
            "testset_name": ts_resp["item"].get("name"),
            "state": "queued",
            "started_at": started_at,
            "finished_at": None,
            "trial_done": 0,
            "trial_total": 0,
            "sub_runs_total": 0,
            "sub_runs_done": 0,
            "last_session": 0,
            "logs": deque(maxlen=400),
            "summary": None,
            "error": None,
        }
    th = threading.Thread(target=_execute_regression, args=(run_id, testset_id, note), daemon=True)
    th.start()
    return {"success": True, "run_id": run_id, "started_at": started_at}


def regression_status(run_id: str, since: int = 0) -> Dict[str, Any]:
    """查询任务状态 + 增量日志.
    since: 客户端已收到的最后一条日志序号 (0 = 全量)
    """
    snap = _task_get(run_id)
    if snap is None:
        # 看看是否在磁盘 (已完成且任务 dict 已被清掉)
        out_dir = REGRESSIONS_DIR / run_id
        if out_dir.exists():
            meta = _load_json(out_dir / "meta.json", {})
            return {
                "success": True,
                "run_id": run_id,
                "state": "done",
                "started_at": meta.get("started_at"),
                "finished_at": meta.get("finished_at"),
                "summary": meta.get("summary"),
                "logs": [],
                "next_since": 0,
                "persisted": True,
            }
        return {"success": False, "error": f"未找到任务: {run_id}"}
    logs = snap.get("logs") or []
    sliced = logs[max(0, int(since or 0)):]
    return {
        "success": True,
        "run_id": run_id,
        "state": snap.get("state"),
        "started_at": snap.get("started_at"),
        "finished_at": snap.get("finished_at"),
        "trial_done": snap.get("trial_done", 0),
        "trial_total": snap.get("trial_total", 0),
        "sub_runs_done": snap.get("sub_runs_done", 0),
        "sub_runs_total": snap.get("sub_runs_total", 0),
        "last_session": snap.get("last_session"),
        "summary": snap.get("summary"),
        "error": snap.get("error"),
        "logs": sliced,
        "next_since": len(logs),
    }


def regression_run(testset_id: str, note: str = "") -> Dict[str, Any]:
    """同步入口 (兼容老调用): 启动异步任务并轮询直到结束."""
    started = regression_start(testset_id, note=note)
    if not started.get("success"):
        return started
    run_id = started["run_id"]
    while True:
        time.sleep(1.0)
        st = regression_status(run_id)
        if st.get("state") in ("done", "error"):
            break
    if st.get("state") == "error":
        return {"success": False, "error": st.get("error"), "run_id": run_id}
    return regression_get(run_id)


def regression_list() -> Dict[str, Any]:
    with _LOCK:
        _ensure_dirs()
        index = _load_json(REGRESSIONS_INDEX, {"version": 1, "items": []})
        return {"success": True, "items": list(index.get("items") or [])}


def regression_get(run_id: str) -> Dict[str, Any]:
    with _LOCK:
        out_dir = REGRESSIONS_DIR / run_id
        if not out_dir.exists():
            return {"success": False, "error": f"回归不存在: {run_id}"}
        meta = _load_json(out_dir / "meta.json", {})
        triage = _load_json(out_dir / "triage.json", {})
        return {"success": True, "meta": meta, "triage": triage}


def regression_delete(run_id: str) -> Dict[str, Any]:
    import shutil
    with _LOCK:
        out_dir = REGRESSIONS_DIR / run_id
        if not out_dir.exists():
            return {"success": False, "error": f"回归不存在: {run_id}"}
        try:
            shutil.rmtree(out_dir)
        except Exception as exc:
            return {"success": False, "error": f"删除失败: {exc}"}
        index = _load_json(REGRESSIONS_INDEX, {"version": 1, "items": []})
        index["items"] = [it for it in (index.get("items") or []) if it.get("id") != run_id]
        _save_json(REGRESSIONS_INDEX, index)
        return {"success": True, "deleted": run_id}


# ---------------------------------------------------------------------------
# 分诊核心
# ---------------------------------------------------------------------------
def _open_cache():
    if not PK_CACHE_DB.exists():
        return None
    con = sqlite3.connect(str(PK_CACHE_DB))
    con.row_factory = sqlite3.Row
    return con


def _trial_target_zone_metric(trial: Dict[str, Any]) -> Tuple[float, str]:
    """返回 (target_zone_z, source) 估算"目标位置是否真有信号"."""
    # 现有 trial 没有专门的 target_zone_z 字段, 但 selected_z 是 selected slot 的 z
    # 在 expected=accept 场景, selected_peak 接近真实目标; expected=reject 场景, 看 pk1_z 能反映"算法误以为有信号"的强度
    # 这里取一个综合: 优先 selected_z, 其次 pk1_z
    z = trial.get("selected_z")
    if z is None or z == 0:
        z = trial.get("pk1_z")
    try:
        return float(z or 0.0), "selected_z|pk1_z"
    except Exception:
        return 0.0, "selected_z|pk1_z"


def _triage_one_trial(trial: Dict[str, Any]) -> str:
    expected = (trial.get("expected") or "").strip()
    decision = (trial.get("decision") or "").strip()
    success = bool(trial.get("success"))
    z, _ = _trial_target_zone_metric(trial)
    if expected == "reject":
        if decision == "accept":
            # FP
            if z >= T_STRONG_Z:
                return "FP_signal_present"  # 真有强信号被释放, 避不了 (这种本来不该出现, 数据需检查)
            return "FP_topset_indistinguishable"
        return "TN_ok"
    elif expected == "accept":
        if decision == "reject" or not success:
            if z >= T_STRONG_Z:
                return "FN_signal_present_but_missed"  # 目标位置有信号但漏 → 可救
            return "FN_no_signal"  # 目标位置确实弱 → 累加不够
        return "TP_ok"
    else:
        return "UNKNOWN"


def _triage_runs(cache_run_ids: List[int], testset: Dict[str, Any]) -> Dict[str, Any]:
    """从 pk cache 读所有 cache_run_id 的 trial, 分诊."""
    con = _open_cache()
    if con is None:
        return {"success": False, "error": "pk_metric_cache.sqlite not found", "samples": [], "summary": {}}
    try:
        rows: List[Dict[str, Any]] = []
        for rid in cache_run_ids:
            cur = con.execute(
                "select session_id, trial, decision, success, stop_step, reason, selected_peak, pk1_peak, pk1_score, pk2_peak, pk2_score, row_json, group_id from pk_trial_results where run_id=?",
                (int(rid),),
            )
            for row in cur.fetchall():
                rec = dict(row)
                full = {}
                try:
                    full = json.loads(rec.pop("row_json") or "{}")
                except Exception:
                    full = {}
                merged = {**full, **rec, "_cache_run_id": int(rid)}
                rows.append(merged)
    finally:
        con.close()

    bucket: Dict[str, List[Dict[str, Any]]] = {
        "TP_ok": [], "TN_ok": [],
        "FP_signal_present": [], "FP_topset_indistinguishable": [],
        "FN_signal_present_but_missed": [], "FN_no_signal": [],
        "UNKNOWN": [],
    }
    session_stat: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        cls = _triage_one_trial(row)
        bucket[cls].append(row)
        sid = int(row.get("session_id") or row.get("session") or 0)
        if sid not in session_stat:
            session_stat[sid] = {
                "session": sid,
                "label": row.get("label", ""),
                "expected": row.get("expected", ""),
                "trials": 0,
                "TP_ok": 0, "TN_ok": 0,
                "FP_signal_present": 0, "FP_topset_indistinguishable": 0,
                "FN_signal_present_but_missed": 0, "FN_no_signal": 0,
                "UNKNOWN": 0,
            }
        session_stat[sid]["trials"] += 1
        session_stat[sid][cls] = session_stat[sid].get(cls, 0) + 1
    for s in session_stat.values():
        ok = int(s.get("TP_ok") or 0) + int(s.get("TN_ok") or 0)
        s["success_count"] = ok
        s["success_rate"] = round(100.0 * ok / max(1, s["trials"]), 1)

    summary = {
        "total": len(rows),
        "TP_ok": len(bucket["TP_ok"]),
        "TN_ok": len(bucket["TN_ok"]),
        "FP_signal_present": len(bucket["FP_signal_present"]),
        "FP_topset_indistinguishable": len(bucket["FP_topset_indistinguishable"]),
        "FN_signal_present_but_missed": len(bucket["FN_signal_present_but_missed"]),
        "FN_no_signal": len(bucket["FN_no_signal"]),
        "UNKNOWN": len(bucket["UNKNOWN"]),
    }
    success = summary["TP_ok"] + summary["TN_ok"]
    summary["success_rate"] = round(100.0 * success / max(1, summary["total"]), 2)
    summary["fail_actionable"] = summary["FP_topset_indistinguishable"] + summary["FN_signal_present_but_missed"]
    summary["fail_acceptable"] = summary["FP_signal_present"] + summary["FN_no_signal"]

    # 每类只保留前 200 个样本 (按 stop_step 排序; FP 优先保留信号弱的, FN 优先保留信号强的)
    def _sample_key(row, cls):
        z = float(row.get("selected_z") or row.get("pk1_z") or 0.0)
        if cls.startswith("FP"):
            return z  # 越小越值得看 (top set 越接近)
        return -z   # FN: z 越大越可救
    triaged_samples: Dict[str, List[Dict[str, Any]]] = {}
    for cls, items in bucket.items():
        items_sorted = sorted(items, key=lambda r: _sample_key(r, cls))
        triaged_samples[cls] = items_sorted[:200]

    return {
        "success": True,
        "summary": summary,
        "session_summary": list(sorted(session_stat.values(), key=lambda x: x["session"])),
        "samples": triaged_samples,
        "T_strong_z": T_STRONG_Z,
        "cache_run_ids": cache_run_ids,
    }


# ---------------------------------------------------------------------------
# AI payload 导出
# ---------------------------------------------------------------------------
def _format_sample_md(row: Dict[str, Any], idx: int) -> str:
    sid = row.get("session_id") or row.get("session")
    trial = row.get("trial")
    expected = row.get("expected", "")
    decision = row.get("decision", "")
    reason = row.get("reason", "")
    selected_peak = row.get("selected_peak")
    selected_z = row.get("selected_z")
    pk1 = (row.get("pk1_peak"), row.get("pk1_score"), row.get("pk1_z"), row.get("pk1_margin"), row.get("pk1_prominence"))
    pk2 = (row.get("pk2_peak"), row.get("pk2_score"), row.get("pk2_z"), row.get("pk2_margin"), row.get("pk2_prominence"))
    score_gap = row.get("score_gap")
    margin_ratio = row.get("margin_ratio")
    z_ratio = row.get("z_ratio")
    prom_ratio = row.get("prom_ratio")
    amp_ratio = row.get("amp_ratio")
    hgap = row.get("horizontal_gap")
    return (
        f"### Sample {idx}: session={sid} trial={trial} expected={expected} decision={decision}\n"
        f"  reason: `{reason}` selected_peak={selected_peak} selected_z={selected_z}\n"
        f"  pk1: peak={pk1[0]} score={pk1[1]} z={pk1[2]} margin={pk1[3]} prom={pk1[4]}\n"
        f"  pk2: peak={pk2[0]} score={pk2[1]} z={pk2[2]} margin={pk2[3]} prom={pk2[4]}\n"
        f"  score_gap={score_gap} margin_ratio={margin_ratio} z_ratio={z_ratio} prom_ratio={prom_ratio} amp_ratio={amp_ratio} horizontal_gap={hgap}\n"
    )


def regression_ai_payload(run_id: str, max_per_class: int = 8) -> Dict[str, Any]:
    """生成给 LLM 分析用的 markdown payload."""
    resp = regression_get(run_id)
    if not resp.get("success"):
        return resp
    meta = resp["meta"]
    triage = resp["triage"]
    summary = triage.get("summary") or {}
    sess = triage.get("session_summary") or []
    samples = triage.get("samples") or {}

    lines: List[str] = []
    lines.append(f"# 算法回归分析 — {run_id}")
    lines.append("")
    lines.append(f"- 测试集: **{meta.get('testset_name')}** (`{meta.get('testset_id')}`)")
    lines.append(f"- 算法版本: **{(meta.get('algo') or {}).get('version','?')}**")
    lines.append(f"- source_hash: `{(meta.get('algo') or {}).get('source_hash','?')[:16]}...`")
    lines.append(f"- summary: {(meta.get('algo') or {}).get('summary','')}")
    lines.append(f"- 用时: {meta.get('started_at')} → {meta.get('finished_at')}")
    lines.append("")
    lines.append("## 总览")
    lines.append("")
    lines.append(f"- 总样本: {summary.get('total')}")
    lines.append(f"- ✅ 通过: TP={summary.get('TP_ok')}, TN={summary.get('TN_ok')}, success={summary.get('success_rate')}%")
    lines.append(f"- ⚠️ 可救(应优先优化): FP_topset_indistinguishable={summary.get('FP_topset_indistinguishable')}, FN_signal_present_but_missed={summary.get('FN_signal_present_but_missed')}")
    lines.append(f"- 🟡 已知边界(承认): FP_signal_present={summary.get('FP_signal_present')}, FN_no_signal={summary.get('FN_no_signal')}")
    lines.append("")
    lines.append("## 分会话")
    lines.append("")
    lines.append("|session|label|expected|trials|success%|TP|TN|FP_strong|FP_topclose|FN_signal|FN_nosignal|")
    lines.append("|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for s in sess:
        lines.append(
            f"|{s['session']}|{s.get('label','')}|{s.get('expected','')}|{s['trials']}|{s.get('success_rate',0)}|"
            f"{s.get('TP_ok',0)}|{s.get('TN_ok',0)}|{s.get('FP_signal_present',0)}|{s.get('FP_topset_indistinguishable',0)}|"
            f"{s.get('FN_signal_present_but_missed',0)}|{s.get('FN_no_signal',0)}|"
        )
    lines.append("")

    actionable_classes = ["FP_topset_indistinguishable", "FN_signal_present_but_missed",
                          "FP_signal_present", "FN_no_signal"]
    for cls in actionable_classes:
        items = samples.get(cls) or []
        if not items:
            continue
        lines.append(f"## {cls}  ({len(items)} 个样本，下面展示前 {min(len(items), max_per_class)} 个)")
        lines.append("")
        for i, row in enumerate(items[:max_per_class], 1):
            lines.append(_format_sample_md(row, i))
        lines.append("")

    lines.append("## 期望你的分析")
    lines.append("")
    lines.append(
        "请基于以上样本的 Top1/Top2/Top3/Top4 候选指标，建议在 `i2_tof_algo_core.c` 的 release 路径上"
        "加哪条/改哪条子约束，能压住 **FP_topset_indistinguishable** + 救回 **FN_signal_present_but_missed**，"
        "同时不能伤老基线 64/65/66/67/68，不能新增 air false-accept。"
    )
    lines.append("")

    return {"success": True, "markdown": "\n".join(lines), "run_id": run_id}
