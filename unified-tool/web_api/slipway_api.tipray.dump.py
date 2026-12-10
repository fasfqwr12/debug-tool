"""
Hybrid recovery module for ``web_api.slipway_api``.

Recovered source (SlipwayApiMixin helpers):
- _dbg
- _get_slipway_soft_limit_mm
- slipway_get_debug_log
- slipway_clear_debug_log
- slipway_save_debug_log
- _measure_int
- _copy_items_tail
- _is_simulation_mode
- _get_slipway_controller
- _get_rotary_controller
- _get_loop
- _run_async

Everything else is loaded from runtime bytecode for now.
"""

from __future__ import annotations

import asyncio
import base64
import ctypes
import json
import math
import os
import random
import statistics
import struct
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from core.utils.logger import logger
from runtime_loader import export_runtime_symbols, load_runtime_module

_I2_VALIDATION_LOCK = threading.Lock()

try:
    import numpy as _i2_np
except Exception:
    _i2_np = None

try:
    from sklearn.neural_network import MLPRegressor as _i2_MLPRegressor
except Exception:
    _i2_MLPRegressor = None

try:
    from core.algo_dll_runner import (
        I2AccumMonitor,
        I2AccumStep,
        I2WaveOut,
        _load_i2_dll,
        algo_dll_reload as _algo_dll_reload_impl,
        algo_dll_status as _algo_dll_status_impl,
        build_i2_wave_replay_dll as _algo_dll_build_i2_impl,
        algo_archive_list as _algo_archive_list_impl,
        algo_archive_save_current as _algo_archive_save_current_impl,
        algo_archive_activate as _algo_archive_activate_impl,
        algo_archive_restore_working as _algo_archive_restore_working_impl,
        algo_archive_delete as _algo_archive_delete_impl,
        algo_archive_update_meta as _algo_archive_update_meta_impl,
        algo_archive_export as _algo_archive_export_impl,
        algo_archive_open_dir as _algo_archive_open_dir_impl,
        algo_archive_diff as _algo_archive_diff_impl,
        i2_accum_decision_name,
        i2_accum_reason_name,
        run_i2_wave_replay_dll,
        run_meas_pipeline_dll,
    )
    _ALGO_DLL_IMPORT_ERROR = ""
except Exception as exc:
    _algo_dll_reload_impl = None
    _algo_dll_status_impl = None
    _algo_dll_build_i2_impl = None
    _algo_archive_list_impl = None
    _algo_archive_save_current_impl = None
    _algo_archive_activate_impl = None
    _algo_archive_restore_working_impl = None
    _algo_archive_delete_impl = None
    _algo_archive_update_meta_impl = None
    _algo_archive_export_impl = None
    _algo_archive_open_dir_impl = None
    _algo_archive_diff_impl = None
    I2AccumMonitor = None
    I2AccumStep = None
    I2WaveOut = None
    _load_i2_dll = None
    i2_accum_decision_name = None
    i2_accum_reason_name = None
    run_i2_wave_replay_dll = None
    run_meas_pipeline_dll = None
    _ALGO_DLL_IMPORT_ERROR = str(exc)

try:
    from core.measure_providers.weiying_i2 import (
        WeiyingI2CompactConfig,
        WeiyingI2FastRangeConfig,
        WeiyingI2WaveConfig,
        weiying_i2_compact_measure_once,
        weiying_i2_fast_range_measure_once,
        weiying_i2_wave_measure_once,
        WeiyingI2ContinuousMeasure,
    )
    from core.measure_providers.weiying_i2 import _as_bool as _i2_as_bool
    HAS_WEIYING_I2 = True
except Exception as _i2_import_error:
    WeiyingI2CompactConfig = None
    WeiyingI2FastRangeConfig = None
    WeiyingI2WaveConfig = None
    weiying_i2_compact_measure_once = None
    weiying_i2_fast_range_measure_once = None
    weiying_i2_wave_measure_once = None
    WeiyingI2ContinuousMeasure = None
    _i2_as_bool = None
    HAS_WEIYING_I2 = False


def _dbg(self, level, msg, extra=None):
    if not self._debug_enabled:
        return None
    try:
        item = {
            "time": datetime.now().strftime("%H:%M:%S.%f")[:-3],
            "level": level,
            "msg": msg,
        }
        if extra:
            item["extra"] = extra
        self._debug_log.append(item)
        if len(self._debug_log) > self._debug_log_max:
            self._debug_log = self._debug_log[-self._debug_log_max :]
        return None
    except Exception:
        return None


def _get_slipway_soft_limit_mm(self, default=None):
    try:
        fallback = float(38000 if default is None else default)
        if hasattr(self, "tool_profile_get"):
            prof_res = self.tool_profile_get(None)
            if isinstance(prof_res, dict) and prof_res.get("success"):
                profile = prof_res.get("profile") or {}
                slipway = profile.get("slipway") or {}
                value = slipway.get("max_position_mm")
                limit = float(value)
                if limit > 0:
                    return limit
        return fallback
    except Exception as e:
        logger.debug(f"读取滑台软限位失败，使用默认值: {e}")
        return float(38000 if default is None else default)


def slipway_get_debug_log(self, limit=None):
    try:
        n = int(limit) if limit is not None else 500
        n = max(1, min(5000, n))
    except Exception:
        n = 500
    return {"success": True, "items": self._debug_log[-n:] if self._debug_log else []}


def slipway_clear_debug_log(self):
    try:
        self._debug_log = []
        return {"success": True}
    except Exception:
        return {"success": True}


def slipway_save_debug_log(self):
    try:
        base_dir = os.path.join(os.path.dirname(__file__), "..", "data", "exports")
        base_dir = os.path.abspath(base_dir)
        os.makedirs(base_dir, exist_ok=True)

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        path_jsonl = os.path.join(base_dir, f"slipway_test_debug_{ts}.jsonl")
        path_log = os.path.join(base_dir, f"slipway_test_debug_{ts}.log")
        items = self._debug_log or []

        with open(path_jsonl, "w", encoding="utf-8") as f:
            for it in items:
                f.write(json.dumps(it, ensure_ascii=False) + "\n")

        with open(path_log, "w", encoding="utf-8") as f:
            for it in items:
                t = it.get("time", "")
                lvl = it.get("level", "")
                msg = it.get("msg", "")
                extra = it.get("extra", None)
                if extra is None:
                    f.write(f"{t} | {lvl:<5} | {msg}\n")
                    continue
                try:
                    extra_str = json.dumps(extra, ensure_ascii=False)
                except Exception:
                    extra_str = str(extra)
                f.write(f"{t} | {lvl:<5} | {msg} | {extra_str}\n")

        return {
            "success": True,
            "path": path_log,
            "path_log": path_log,
            "path_jsonl": path_jsonl,
            "count": len(items),
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


def _measure_int(value, default):
    try:
        return int(value)
    except Exception:
        return default


def _copy_items_tail(self, items, limit):
    if not items:
        return []
    seq = items
    if limit is not None:
        try:
            n = max(int(limit), 0)
        except Exception:
            n = 0
        if n == 0:
            seq = []
        elif len(seq) > n:
            seq = seq[-n:]

    copied = []
    for item in seq:
        if isinstance(item, dict):
            copied.append(item.copy())
        else:
            copied.append(item)
    return copied


def _is_simulation_mode(self):
    try:
        if getattr(_runtime_module, "HAS_SIMULATION", False):
            sm = _runtime_module.get_simulation_manager()
            return sm.enabled
        return False
    except Exception:
        sm = _runtime_module.SimulationManager()
        return sm.enabled


def _get_slipway_controller(self):
    try:
        from core.device_hub import get_device_hub

        hub = get_device_hub()
        ctrl = getattr(hub, "slipway", None)
        if ctrl and getattr(ctrl, "is_connected", False):
            self._install_tool_event_bridge(ctrl)
            return ctrl
        if self._slipway and getattr(self._slipway, "is_connected", False):
            self._install_tool_event_bridge(self._slipway)
            return self._slipway
        return None
    except Exception:
        if self._slipway and getattr(self._slipway, "is_connected", False):
            self._install_tool_event_bridge(self._slipway)
            return self._slipway
        return None


def _get_rotary_controller(self):
    try:
        from core.device_hub import get_device_hub

        hub = get_device_hub()
        ctrl = getattr(hub, "rotary", None)
        if ctrl and getattr(ctrl, "is_connected", False):
            self._install_tool_event_bridge(ctrl)
            return ctrl
        if self._rotary and getattr(self._rotary, "is_connected", False):
            self._install_tool_event_bridge(self._rotary)
            return self._rotary
        return None
    except Exception:
        if self._rotary and getattr(self._rotary, "is_connected", False):
            self._install_tool_event_bridge(self._rotary)
            return self._rotary
        return None


def _get_loop(self):
    if self._loop is None or self._loop.is_closed():
        try:
            self._loop = asyncio.get_event_loop()
            return self._loop
        except RuntimeError:
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            return self._loop
    return self._loop


def _run_async(self, coro, timeout=None):
    if timeout is not None:
        try:
            timeout = float(timeout)
            if timeout <= 0:
                timeout = None
        except Exception:
            timeout = None

    loop = self._get_loop()
    if loop.is_running():
        future = asyncio.run_coroutine_threadsafe(coro, loop)
        try:
            if timeout is None:
                return future.result()
            return future.result(timeout=timeout)
        except TimeoutError:
            future.cancel()
            logger.error(f"[_run_async] 协程执行超时 ({timeout}秒)")
            raise
    else:
        try:
            if timeout is None:
                return loop.run_until_complete(coro)
            async def with_timeout():
                return await asyncio.wait_for(coro, timeout=timeout)

            return loop.run_until_complete(with_timeout())
        except asyncio.TimeoutError:
            logger.error(f"[_run_async] 协程执行超时 ({timeout}秒)")
            raise TimeoutError(f"协程执行超时 ({timeout}秒)")


def _ui_notify(self, level, message, topic, extra=None, **kwargs):
    try:
        from ws_bus import ws_broadcast

        payload = {
            "level": str(level or "info"),
            "message": str(message or ""),
            "time": time.strftime("%H:%M:%S"),
        }
        payload.update(extra or {})
        payload.update(kwargs or {})
        ws_broadcast(str(topic or "ui_notify"), payload)
    except Exception:
        return None


def _build_test_progress_state(self, mode, resume_from, params=None, segments=None, error=None):
    progress = {
        "mode": mode,
        "resume_from": max(int(resume_from or 0), 0),
        "completed_points": max(int(resume_from or 0), 0),
        "result_count": len(self._test_results),
        "updated_at": time.time(),
    }
    if params is not None:
        progress["params"] = params
    if segments is not None:
        progress["segments"] = segments

    result_tail = self._copy_items_tail(self._test_results, self.TEST_PROGRESS_RESULTS_LIMIT)
    if result_tail:
        progress["results"] = result_tail
        progress["last_result"] = result_tail[-1]
    if error:
        progress["error"] = error
    try:
        if mode in ("accuracy", "plan") and progress["resume_from"] > 0:
            _slipway_resume_save(self, progress)
    except Exception:
        pass
    return progress


def _build_test_complete_payload(self, stats, session_id, is_resume=False):
    payload = {
        "stats": stats,
        "session_id": session_id,
        "failed_points": self._copy_items_tail(self._failed_points, self.TEST_FAILED_POINTS_LIMIT),
        "result_count": len(self._test_results),
    }
    if self._test_results:
        last_result = self._test_results[-1]
        payload["last_result"] = last_result.copy() if isinstance(last_result, dict) else last_result
    if is_resume:
        payload["is_resume"] = True
    return payload


def _slipway_resume_data_dir():
    env_data_dir = os.environ.get("GL_DATA_DIR", "").strip()
    if env_data_dir:
        data_dir = Path(env_data_dir).expanduser()
    elif getattr(sys, "frozen", False):
        data_dir = Path(sys.executable).resolve().parent / "data"
    else:
        data_dir = Path(__file__).resolve().parent.parent / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def _slipway_resume_state_path():
    return _slipway_resume_data_dir() / "slipway_resume_state.json"


def _slipway_jsonable(value, depth=0):
    if depth > 8:
        return None
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if isinstance(key, (str, int, float, bool)):
                out[str(key)] = _slipway_jsonable(item, depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [_slipway_jsonable(item, depth + 1) for item in value]
    try:
        return str(value)
    except Exception:
        return None


def _slipway_resume_result_tail(self, results=None, limit=None):
    if limit is None:
        limit = getattr(self, "TEST_PROGRESS_RESULTS_LIMIT", 60)
    try:
        return self._copy_items_tail(results if results is not None else getattr(self, "_test_results", []), limit)
    except Exception:
        seq = results if isinstance(results, list) else []
        return [item.copy() if isinstance(item, dict) else item for item in seq[-int(limit or 0):]]


def _slipway_resume_total_steps(progress):
    if not isinstance(progress, dict):
        return 0
    total = progress.get("total_steps")
    try:
        total = int(total)
        if total > 0:
            return total
    except Exception:
        pass
    mode = progress.get("mode")
    if mode == "plan":
        queue = _i2_build_plan_point_queue({"segments": progress.get("segments") or []})
    else:
        queue = _i2_build_accuracy_point_queue(progress.get("params") or {})
    return len(queue)


def _slipway_resume_point_key(item):
    if not isinstance(item, dict):
        return None
    return (
        item.get("segment_idx"),
        item.get("target_mm"),
        item.get("actual_pos_mm"),
        item.get("reflectance"),
    )


def _slipway_resume_total_points_from_queue(queue):
    if not isinstance(queue, list) or not queue:
        return 0
    total = 0
    last_key = object()
    for item in queue:
        key = _slipway_resume_point_key(item)
        if key != last_key:
            total += 1
            last_key = key
    return total


def _slipway_resume_total_points(progress):
    if not isinstance(progress, dict):
        return 0
    try:
        total = int(progress.get("total_points") or 0)
        if total > 0:
            return total
    except Exception:
        pass
    mode = progress.get("mode")
    if mode == "plan":
        queue = _i2_build_plan_point_queue({"segments": progress.get("segments") or []})
    else:
        queue = _i2_build_accuracy_point_queue(progress.get("params") or {})
    return _slipway_resume_total_points_from_queue(queue)


def _slipway_resume_queue_index_for_point(queue, point_index):
    if not isinstance(queue, list) or not queue:
        return 0
    try:
        target_point = max(int(point_index or 0), 0)
    except Exception:
        target_point = 0
    if target_point <= 0:
        return 0
    points_seen = 0
    last_key = object()
    for idx, item in enumerate(queue):
        key = _slipway_resume_point_key(item)
        if key != last_key:
            if points_seen >= target_point:
                return idx
            points_seen += 1
            last_key = key
    return len(queue)


def _slipway_resume_normalize_progress(self, progress):
    if not isinstance(progress, dict):
        return {}
    data = dict(progress)
    results = data.get("results")
    if not isinstance(results, list):
        results = _slipway_resume_result_tail(self)
    else:
        results = _slipway_resume_result_tail(self, results)
    if results:
        data["results"] = results
        last = results[-1]
        if isinstance(last, dict):
            data["last_result"] = last.copy()
            if data.get("mode") == "plan":
                data["current_segment"] = int(last.get("segment_idx", data.get("current_segment", 0)) or 0)
    data["result_count"] = max(int(data.get("result_count") or 0), len(getattr(self, "_test_results", []) or []), len(results))
    if "resume_from" in data and data.get("resume_from") is not None:
        try:
            data["resume_from"] = max(int(data.get("resume_from") or 0), 0)
        except Exception:
            data["resume_from"] = 0
    else:
        try:
            data["resume_from"] = max(int(data.get("completed_points") or data.get("result_count") or 0), 0)
        except Exception:
            data["resume_from"] = 0
    data["total_steps"] = _slipway_resume_total_steps(data)
    data["total_points"] = _slipway_resume_total_points(data)
    data.setdefault("updated_at", time.time())
    data.setdefault("version", 1)
    return _slipway_jsonable(data) or {}


def _slipway_resume_load(self):
    mem = getattr(self, "_test_progress", None)
    if isinstance(mem, dict) and mem:
        return _slipway_resume_normalize_progress(self, mem)
    path = _slipway_resume_state_path()
    try:
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning(f"[SlipwayResume] 读取断点失败: {exc}")
        return {}
    progress = data.get("progress") if isinstance(data, dict) else None
    progress = _slipway_resume_normalize_progress(self, progress)
    if progress:
        db_results = _slipway_resume_rebuild_results_from_db(progress, limit=5000)
        if db_results and len(db_results) > len(progress.get("results") or []):
            progress["results"] = db_results
            progress["result_count"] = max(int(progress.get("result_count") or 0), len(db_results))
            progress = _slipway_resume_normalize_progress(self, progress)
        try:
            self._test_progress = progress
        except Exception:
            pass
    return progress


def _slipway_resume_save(self, progress=None, *, clear=False):
    path = _slipway_resume_state_path()
    if clear:
        try:
            if path.exists():
                path.unlink()
        except Exception as exc:
            logger.warning(f"[SlipwayResume] 清除断点文件失败: {exc}")
        try:
            self._test_progress = {}
        except Exception:
            pass
        return

    progress = _slipway_resume_normalize_progress(self, progress or getattr(self, "_test_progress", {}) or {})
    if not progress:
        return
    try:
        self._test_progress = progress
    except Exception:
        pass
    payload = {
        "version": 1,
        "updated_at": time.time(),
        "progress": progress,
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(str(tmp), str(path))
    except Exception as exc:
        logger.warning(f"[SlipwayResume] 保存断点失败: {exc}")


def _slipway_resume_progress_from_run(self, mode, params=None, segments=None, resume_from=None, total_steps=None, error=None):
    if resume_from is None:
        resume_from = 0
    progress = self._build_test_progress_state(mode, resume_from, params=params, segments=segments, error=error)
    if total_steps is not None:
        progress["total_steps"] = total_steps
    progress["updated_at"] = time.time()
    return _slipway_resume_normalize_progress(self, progress)


def _slipway_resume_indices_from_queue(self):
    queue = getattr(self, "_i2_slipway_point_queue", None)
    if not isinstance(queue, list) or not queue:
        return 0, 0, 0
    try:
        measure_idx = max(int(getattr(self, "_i2_slipway_point_index", 0) or 0), 0)
    except Exception:
        measure_idx = 0
    measure_idx = min(measure_idx, len(queue))
    completed_groups = 0
    current_key = None
    current_count = 0
    current_expected = 1

    def _key(item):
        return (
            item.get("segment_idx"),
            item.get("target_mm"),
            item.get("actual_pos_mm"),
            item.get("reflectance"),
        )

    for item in queue[:measure_idx]:
        if not isinstance(item, dict):
            continue
        key = _key(item)
        if current_key is not None and key != current_key:
            completed_groups += 1
            current_count = 0
        current_key = key
        current_count += 1
        try:
            current_expected = max(int(item.get("sample_count") or 1), 1)
        except Exception:
            current_expected = 1

    if current_key is not None and current_count >= current_expected:
        completed_groups += 1
    return completed_groups, measure_idx, len(queue)


def _slipway_resume_update_live(self, error=None):
    mode = getattr(self, "_i2_slipway_run_mode", None)
    if mode not in ("accuracy", "plan"):
        return
    resume_from, measure_from, total_steps = _slipway_resume_indices_from_queue(self)
    params = getattr(self, "_i2_slipway_run_params", None) if mode == "accuracy" else None
    segments = getattr(self, "_i2_slipway_run_segments", None) if mode == "plan" else None
    progress = _slipway_resume_progress_from_run(
        self,
        mode,
        params=params if isinstance(params, dict) else None,
        segments=segments if isinstance(segments, list) else None,
        resume_from=resume_from,
        total_steps=total_steps,
        error=error,
    )
    progress["measure_resume_from"] = measure_from
    progress["completed_points"] = resume_from
    _slipway_resume_save(self, progress)


def _slipway_resume_prepare_i2_queue_from_progress(self, progress):
    if not isinstance(progress, dict):
        return
    mode = progress.get("mode")
    if mode == "plan":
        params = {"segments": progress.get("segments") if isinstance(progress.get("segments"), list) else []}
    elif mode == "accuracy":
        params = dict(progress.get("params") or {})
    else:
        return
    params["resume_from"] = max(int(progress.get("resume_from") or progress.get("completed_points") or 0), 0)
    _i2_prepare_slipway_debug_run(self, params, mode)


def _slipway_resume_rebuild_results_from_db(progress, limit=None):
    if not isinstance(progress, dict):
        return []
    sid = None
    if progress.get("mode") == "accuracy":
        params = progress.get("params") if isinstance(progress.get("params"), dict) else {}
        ctx = params.get("debug_context") if isinstance(params.get("debug_context"), dict) else {}
        sid = _i2_first_non_empty(params.get("debug_session_id"), params.get("session_id"), ctx.get("debug_session_id"), ctx.get("session_id"))
    else:
        segments = progress.get("segments") if isinstance(progress.get("segments"), list) else []
        first = segments[0] if segments else {}
        ctx = first.get("debug_context") if isinstance(first, dict) and isinstance(first.get("debug_context"), dict) else {}
        sid = _i2_first_non_empty(
            progress.get("debug_session_id"),
            progress.get("session_id"),
            first.get("debug_session_id") if isinstance(first, dict) else None,
            first.get("session_id") if isinstance(first, dict) else None,
            ctx.get("debug_session_id"),
            ctx.get("session_id"),
        )
    try:
        sid = int(sid) if sid not in (None, "") else None
    except Exception:
        sid = None
    if sid is None:
        return []
    q = _ddb_call("query_range_snapshots", {"session_id": sid}, int(limit or 5000), 0, False, "ts", "asc")
    if not isinstance(q, dict) or not q.get("success"):
        return []
    out = []
    for idx, row in enumerate(q.get("items") or []):
        if not isinstance(row, dict):
            continue
        target = _i2_first_non_empty(row.get("target_mm"), row.get("target"), row.get("actual_pos_mm"))
        actual = _i2_first_non_empty(row.get("distance_mm"), row.get("cal_dist_mm"), row.get("range_mm"))
        err = _i2_first_non_empty(row.get("error_mm"), row.get("error"))
        if err is None:
            err = _i2_slipway_error_mm(actual, target)
        item = {
            "step": idx + 1,
            "target": target,
            "actual": actual,
            "error": err,
            "time_ms": _i2_first_non_empty(row.get("host_roundtrip_ms"), row.get("elapsed_ms"), row.get("time_ms")),
            "reflectance": row.get("reflectance"),
            "segment_idx": row.get("segment_idx"),
            "sample": row.get("sample"),
            "samples": row.get("sample_count"),
            "sample_count": row.get("sample_count"),
            "db_id": row.get("id"),
            "timestamp": row.get("ts"),
        }
        out.append(item)
    return out


def _slipway_resume_clear_if_complete(self, progress=None):
    progress = progress if isinstance(progress, dict) else getattr(self, "_test_progress", {})
    if not isinstance(progress, dict) or not progress:
        return
    total = _slipway_resume_total_points(progress)
    done = max(
        int(progress.get("resume_from") or 0),
        int(progress.get("completed_points") or 0),
    )
    if total > 0 and done >= total:
        _slipway_resume_save(self, clear=True)


def _trim_post_test_cache(self):
    try:
        if len(self._test_results) > self.TEST_POSTRUN_RESULTS_LIMIT:
            trimmed = len(self._test_results) - self.TEST_POSTRUN_RESULTS_LIMIT
            self._test_results = self._test_results[-self.TEST_POSTRUN_RESULTS_LIMIT :]
            logger.info(f"[Memory] 滑台结果缓存已裁剪，释放 {trimmed} 条，保留 {len(self._test_results)} 条")

        if len(self._failed_points) > self.TEST_FAILED_POINTS_LIMIT:
            trimmed_failed = len(self._failed_points) - self.TEST_FAILED_POINTS_LIMIT
            self._failed_points = self._failed_points[-self.TEST_FAILED_POINTS_LIMIT :]
            logger.info(f"[Memory] 失败点缓存已裁剪，释放 {trimmed_failed} 条，保留 {len(self._failed_points)} 条")
    except Exception as e:
        logger.debug(f"[Memory] 裁剪滑台测试缓存失败: {e}")


_I2_WAVE_TYPES = {"weiying_i2_wave", "i2_wave"}
_I2_COMPACT_TYPES = {"weiying_i2_compact", "i2_compact", "weiying_i2", "i2"}
_I2_SLIPWAY_AAEE_PROFILE_ID = "weiying_i2_aaee_stage0"
_I2_SLIPWAY_AAEE_POLL_HEX = "aaeecc0000000000bbff"
_I2_EXTRA_KEYS = (
    "measure_type",
    "cal_dist_mm",
    "uncal_dist_mm",
    "thr_mm",
    "thr_raw",
    "pulse_width",
    "stage",
    "front_x10",
    "front_dist_raw",
    "front_distance_mm",
    "peak_x10",
    "peak_dist_raw",
    "peak_distance_mm",
    "wave_count",
    "wave_format",
    "wave_b64",
    "amplitude",
    "peak_index",
    "baseline",
    "range_mm",
    "quality_x1000",
    "quality",
    "raw_hex",
    "dbg_ver",
    "stop_reason",
    "actual_seg_count",
    "drift",
    "anchor_pos",
    "peak_pos",
    "peak_val",
    "signal_norm100",
    "peak_height_norm100",
    "signal_margin",
    "noise_max",
    "freq_raw",
    "add_num_wave",
    "apd_vol",
    "ld_vol",
    "mcu_temp_x10",
)


def _i2_hex_key(value):
    try:
        return "".join(ch for ch in str(value or "") if ch in "0123456789abcdefABCDEF").lower()
    except Exception:
        return ""

_TRACE_STAGE_SPECS = (
    ("acquire", "1. 采集层", "输入测距请求与当前 profile，输出原始波形与采集上下文。"),
    ("preprocess", "2. 预处理层", "确定有效窗口、估 baseline、噪声中位与噪声尺度。"),
    ("detect", "3. 候选峰检测层", "找主峰或多峰，决定当前是否存在可信候选目标。"),
    ("refine", "4. 峰位精修层", "front / centroid / bipolar，得到更稳定的主峰位置与脉宽。"),
    ("judge", "5. 可信判决层", "用统一规则输出 score、gate、reject_reason。"),
    ("distance", "6. 距离解算层", "输出 uncal_dist，再做标定/温漂/walk 等补偿。"),
    ("status", "7. 状态决策层", "统一产出 ok / weak / no_target / drift / saturate 等状态。"),
    ("packet", "8. 协议封包层", "把核心字段 + 波形发给上位机，供 UI 与数据库记录。"),
)


def _trace_stage(key, state="pending", summary="", kv=None):
    title = key
    desc = ""
    for stage_key, stage_title, stage_desc in _TRACE_STAGE_SPECS:
        if stage_key == key:
            title = stage_title
            desc = stage_desc
            break
    return {
        "key": key,
        "title": title,
        "desc": desc,
        "state": state,
        "summary": summary,
        "kv": kv or {},
    }


def _trace_num(value, digits=None):
    try:
        n = float(value)
    except Exception:
        return "--"
    if digits is None:
        if abs(n - int(n)) < 1e-9:
            return str(int(n))
        return str(round(n, 3))
    return f"{n:.{int(digits)}f}"


def _trace_delta(left, right, digits=None):
    try:
        d = float(right) - float(left)
    except Exception:
        return "--"
    if digits is None:
        if abs(d - int(d)) < 1e-9:
            return f"{int(d):+d}"
        return f"{d:+.3f}"
    return f"{d:+.{int(digits)}f}"


def _trace_record_reject_reason(anomaly):
    text = str(anomaly or "").strip().lower()
    if text in ("", "ok", "normal", "early_stop"):
        return None
    return {
        "drift": "record_drift_unstable",
        "no_target": "record_no_target",
        "sparse": "record_sparse_wave",
        "weak": "record_weak_signal",
        "saturate": "record_saturated_state",
        "noise_only": "record_noise_only",
        "out_of_range": "record_out_of_range",
        "uncal_zero": "record_uncal_zero",
    }.get(text, f"record_{text}")


def _trace_decision_from_state(dll_out, anomaly):
    record_reason = _trace_record_reject_reason(anomaly)
    dll_final_gate = bool(dll_out.get("final_gate")) if dll_out else False
    dll_reason = str(dll_out.get("reject_reason") or "").strip() if dll_out else ""
    saturation = bool(dll_out.get("saturation")) if dll_out else False

    if not dll_final_gate:
        return "reject", dll_reason or "dll_gate_fail", False
    if record_reason == "record_saturated_state" or saturation:
        return "valid_saturated_state", "saturated_state_compensate", True
    return "valid", "ok", True


def _trace_decision_label(decision):
    text = str(decision or "").strip().lower()
    if text == "reject":
        return "未通过"
    if text == "valid":
        return "通过"
    if text == "valid_saturated_state":
        return "通过(饱和补偿)"
    return str(decision or "--")


def _trace_final_score_after_gate(process_score, final_gate):
    try:
        score = int(round(float(process_score)))
    except Exception:
        score = 0
    if final_gate:
        return score
    return min(score, 10)


def _trace_i2_replay_watch_items(result, dll_out, dll_ok, record_width):
    items = []
    add_num_wave = result.get("add_num_wave")
    actual_seg_count = result.get("actual_seg_count")
    stop_reason = result.get("stop_reason")
    anchor_pos = result.get("anchor_pos")
    peak_pos = result.get("peak_pos")
    drift = result.get("drift")
    reject_code = dll_out.get("reject_code") if dll_ok else None
    peak_val = dll_out.get("peak_val") if dll_ok else None
    noise_min = dll_out.get("noise_min") if dll_ok else None
    noise_max = dll_out.get("noise_max") if dll_ok else None
    signal_adc = dll_out.get("signal_adc") if dll_ok else None
    pulse_width = dll_out.get("pulse_width") if dll_ok else record_width
    if stop_reason not in (None, "", 0, "0"):
        items.append(f"固件stop_reason={stop_reason}，明天按原因码回看对应阶段")
    if actual_seg_count not in (None, "", 0, "0"):
        items.append(f"分段累加actual_seg_count={actual_seg_count}，add_num_wave={add_num_wave or '--'}")
    if anchor_pos not in (None, "", 0, "0") or drift not in (None, "", 0, "0"):
        items.append(f"anchor_pos={anchor_pos or '--'} peak_pos={peak_pos or '--'} drift={drift or '--'}；弱信号不要盲信第一段anchor")
    if dll_ok and reject_code == 0 and peak_val in (None, "", 0):
        items.append("风险：无有效候选峰但状态OK，真实波形需判no_target/low_score")
    if dll_ok and reject_code == 0 and signal_adc not in (None, ""):
        try:
            span = float(noise_max) - float(noise_min)
            sig = float(signal_adc)
            if sig < max(30.0, span * 1.5):
                items.append(f"风险：signal={_trace_num(sig)} 接近噪声跨度 { _trace_num(span) }，不宜早退")
        except Exception:
            pass
    if dll_ok and pulse_width not in (None, ""):
        try:
            w = float(pulse_width)
            if w >= 300:
                items.append(f"宽脉冲/饱和平顶观察：pulse_width={_trace_num(w)}，需区分可补偿饱和与不可采信")
        except Exception:
            pass
    if not items:
        items.append("明天实测重点：候选峰是否真实、早退是否过早、drift anchor是否稳定、饱和是否只是状态")
    return items


def _trace_log(stage, level, text, t_ms):
    return {"stage": stage, "level": level, "text": text, "t_ms": t_ms}


def _dll_text_to_logs(trace_text):
    text = str(trace_text or "").replace("\r\n", "\n").strip()
    if not text:
        return []
    rows = []
    for idx, line in enumerate(text.split("\n")):
        line = line.rstrip()
        if not line:
            continue
        rows.append({"stage": "C", "level": "info", "text": line, "t_ms": idx * 4})
    return rows


def _trace_block(stage, title, level, t_ms, inputs=None, outputs=None, diff=None, conclusion=None, note=None):
    parts = [title]
    if inputs:
        parts.append("输入：" + "；".join(inputs))
    if outputs:
        parts.append("输出：" + "；".join(outputs))
    if diff:
        parts.append("差异：" + "；".join(diff))
    if conclusion:
        parts.append("结论：" + conclusion)
    if note:
        parts.append("说明：" + note)
    return {"stage": stage, "level": level, "text": "\n".join(parts), "t_ms": t_ms, "format": "block"}


def _build_i2_trace_logs(result, dll_run, dll_out, dll_in, dll_ok, engine, algo_name, entry_name, trace_distance, trace_uncal, trace_pulse_width, trace_quality, anomaly, trace_anomaly, baseline, peak_pos, peak_val):
    wave_b64_len = len(result.get("wave_b64") or "")
    raw_hex = result.get("raw_hex") or ""
    skip = 2 if engine == "i2_wave_replay_dll" else "--"
    used = dll_in.get("wave_count_used", "--") if dll_ok else "--"
    decoded = dll_in.get("wave_count_decoded", "--") if dll_ok else "--"
    record_dist = result.get("cal_dist_mm") if result.get("cal_dist_mm") is not None else result.get("distance_mm") if result.get("distance_mm") is not None else result.get("distance")
    record_uncal = result.get("uncal_dist_mm")
    record_width = result.get("pulse_width")
    record_front = result.get("front_x10")
    record_peak_index = result.get("peak_index") if result.get("peak_index") not in (None, "") else result.get("peak_pos")
    record_amp = result.get("amplitude") if result.get("amplitude") not in (None, "") else result.get("peak_val")
    record_baseline = result.get("baseline") if result.get("baseline") not in (None, "") else result.get("noise_max")
    record_quality = result.get("quality")
    if record_quality in (None, "") and result.get("quality_x1000") not in (None, ""):
        try:
            record_quality = float(result.get("quality_x1000")) / 1000.0
        except Exception:
            record_quality = None
    dll_source = (dll_run or {}).get("dll_path") or (dll_run or {}).get("source_kind") or "not_loaded"
    watch_items = _trace_i2_replay_watch_items(result, dll_out, dll_ok, record_width)
    decision = dll_out.get("decision") or ("valid" if dll_out.get("final_gate") else "reject")
    reject_reason = dll_out.get("reject_reason") or trace_anomaly
    logs = [
        _trace_block("记录载入", "载入历史记录和 DLL", "ok" if dll_ok else "warn", 0,
                     inputs=[f"db_id={result.get('db_id') or '--'}", f"类型={result.get('measure_type') or '--'}", f"耗时={result.get('time_ms') or '--'}ms"],
                     outputs=[f"DLL={algo_name}", f"入口={entry_name}", f"版本={(dll_run or {}).get('dll_version', '--')}", f"调用耗时={(dll_run or {}).get('elapsed_ms', '--')}ms"],
                     note=f"运行库={dll_source}"),
        _trace_block("波形解码", "解码 wave_b64 为 uint16 波形", "info", 5,
                     inputs=[f"wave_b64长度={wave_b64_len}", f"raw_hex字节={(len(raw_hex.replace(' ', '')) // 2) if raw_hex else 0}"],
                     outputs=[f"解码点数={decoded}", f"使用点数={used}", f"采样格式={dll_in.get('sample_format', '--') if dll_ok else '--'}"],
                     conclusion=f"有效搜索范围=[{skip},{used})，前 {skip} 点按同步标记跳过"),
        _trace_block("底噪估计", "估计 baseline / noise", "ok" if dll_ok else ("warn" if baseline not in (None, '') else "pending"), 10,
                     inputs=["峰值后尾部窗口", "尾部低 20% 样本"],
                     outputs=[f"记录baseline={_trace_num(record_baseline)}", f"DLL baseline={_trace_num(dll_out.get('baseline'))}", f"noise_min={_trace_num(dll_out.get('noise_min'))}", f"noise_max={_trace_num(dll_out.get('noise_max'))}", f"noise_med={_trace_num(dll_out.get('noise_med'))}", f"noise_mad={_trace_num(dll_out.get('noise_mad'))}"],
                     diff=[f"baseline={_trace_delta(record_baseline, dll_out.get('baseline'))}"],
                     conclusion="底噪一致" if _trace_delta(record_baseline, dll_out.get('baseline')) in ("+0", "+0.0") else "底噪有差异"),
        _trace_block("主峰搜索", "搜索有效波形中的主峰", "ok" if (dll_ok and dll_out.get("peak_val") not in (None, "", 0)) else "warn", 14,
                     inputs=[f"搜索范围=[{skip},{used})", "当前回放=全局最大 ADC", "明天验证=候选峰需过自适应噪声门限"],
                     outputs=[f"记录峰位={_trace_num(record_peak_index)}", f"DLL峰位={_trace_num(dll_out.get('peak_index'))}", f"记录幅值={_trace_num(record_amp)}", f"DLL幅值={_trace_num(dll_out.get('amplitude'))}"],
                     diff=[f"峰位={_trace_delta(record_peak_index, dll_out.get('peak_index'))}", f"幅值={_trace_delta(record_amp, dll_out.get('amplitude'))}"],
                     conclusion="主峰一致" if _trace_delta(record_peak_index, dll_out.get('peak_index')) in ("+0", "+0.0") and _trace_delta(record_amp, dll_out.get('amplitude')) in ("+0", "+0.0") else "主峰不一致",
                     note="模型矩阵暴露：无候选峰时不能把噪声argmax当OK；真实波形需记录candidate_count/noise_mad"),
        _trace_block("前沿定位", "半高阈值定位 front_x10", "ok" if dll_ok else "pending", 19,
                     inputs=[f"baseline={_trace_num(dll_out.get('baseline'))}", f"peak_val={_trace_num(dll_out.get('peak_val'))}", "阈值=baseline+(peak-baseline)/2"],
                     outputs=[f"记录front_x10={_trace_num(record_front)}", f"DLL front_x10={_trace_num(dll_out.get('front_x10'))}"],
                     diff=[f"front_x10={_trace_delta(record_front, dll_out.get('front_x10'))}"],
                     conclusion="前沿一致" if _trace_delta(record_front, dll_out.get('front_x10')) in ("+0", "+0.0") else "前沿插值仍需对齐固件"),
        _trace_block("脉宽计算", "半高左右穿越点计算 pulse_width", "ok" if dll_ok else "pending", 23,
                     inputs=["同一半高阈值", "左右穿越点线性插值"],
                     outputs=[f"记录脉宽={_trace_num(record_width)}", f"DLL脉宽={_trace_num(trace_pulse_width)}"],
                     diff=[f"pulse_width={_trace_delta(record_width, trace_pulse_width)}"],
                     conclusion="脉宽一致" if _trace_delta(record_width, trace_pulse_width) in ("+0", "+0.0") else "脉宽计算仍需对齐固件"),
        _trace_block("质量与可信度", "自适应门槛 + 形态门槛 + DLL最终判定", "ok" if (dll_ok and dll_out.get("final_gate")) else "warn", 28,
                     inputs=[f"ADC=8位", f"peak_adc={_trace_num(dll_out.get('amplitude'))}", f"noise_med={_trace_num(dll_out.get('noise_med'))}", f"signal_margin={_trace_num(dll_out.get('signal_margin'))}", f"noise_sigma={_trace_num(dll_out.get('noise_sigma'), 2)}", f"adaptive_thr={_trace_num(dll_out.get('adaptive_thr'))}", f"z_like={_trace_num(dll_out.get('z_like'), 2)}", f"累加字段 add_num_wave={result.get('add_num_wave', '--')} actual_seg_count={result.get('actual_seg_count', '--')}"],
                     outputs=[f"最终分 final_score={_trace_num(dll_out.get('final_score'))}", f"DLL过程分={_trace_num(dll_out.get('dll_process_score'))}", f"signal_gate={dll_out.get('signal_gate', '--')}", f"shape_gate={dll_out.get('shape_gate', '--')}", f"final_gate={dll_out.get('final_gate', '--')}", f"decision={decision}", f"reason={reject_reason}", f"saturation={dll_out.get('saturation', '--')}"],
                     diff=["最终分=当前DLL最终分；记录状态仅做对照，不再直接覆盖DLL通过/未通过"],
                     conclusion="通过" if decision.startswith("valid") else "拦截"),
        _trace_block("早退与拦截观察", "记录明天真实波形验证重点", "warn", 32,
                     inputs=[f"stop_reason={result.get('stop_reason', '--')}", f"actual_seg_count={result.get('actual_seg_count', '--')}", f"anchor_pos={result.get('anchor_pos', '--')}", f"peak_pos={result.get('peak_pos', '--')}", f"drift={result.get('drift', '--')}"],
                     outputs=watch_items,
                     conclusion="先记录不改判定；真实波形回来后用这些项优化自适应早退和拦截"),
        _trace_block("距离与状态", "距离解算与输出策略", "ok" if (dll_ok and dll_out.get("final_gate")) else ("warn" if dll_ok else ("ok" if result.get("success") else "fail")), 36,
                     inputs=[f"记录distance_mm={_trace_num(record_dist, 1)}", f"记录uncal={_trace_num(record_uncal, 1)}"],
                     outputs=[f"诊断距离={_trace_num(trace_distance, 1)}", f"有效输出={_trace_num(trace_distance, 1) if dll_out.get('final_gate') else '--'}", f"波形估距={_trace_num(dll_out.get('wave_est_dist_mm'), 1)}", f"DLL uncal={_trace_num(trace_uncal, 1)}", f"状态={trace_anomaly}", f"decision={decision}"],
                     diff=[f"distance={_trace_delta(record_dist, trace_distance, 1)}", f"状态: 记录={anomaly} / DLL={trace_anomaly}"],
                     note="reject 时距离只作为 DLL 过程诊断值，不进入有效测距输出"),
        _trace_block("输出汇总", "本次 DLL 波形复算结果", "ok" if dll_ok else "warn", 48,
                     outputs=[f"诊断距离={_trace_num(trace_distance, 1)}", f"有效输出={_trace_num(trace_distance, 1) if dll_out.get('final_gate') else '--'}", f"width={_trace_num(trace_pulse_width)}", f"peak={_trace_num(dll_out.get('peak_index'))}/{_trace_num(dll_out.get('amplitude'))}", f"baseline={_trace_num(dll_out.get('baseline'))}", f"最终分={_trace_num(dll_out.get('final_score'))}", f"过程分={_trace_num(dll_out.get('dll_process_score'))}", f"decision={decision}"],
                     conclusion="i2波形回放DLL完成"),
    ]
    if not dll_ok:
        logs.insert(2, _trace_log("DLL状态", "warn", f"{(dll_run or {}).get('source_kind', 'dll_unavailable')}: {(dll_run or {}).get('reason', 'C DLL not executed')}", 2))
    return logs


def _build_i2_algo_trace(result: dict, source: str = "slipway_measure_once") -> dict:
    result = dict(result or {})
    dll_run = None
    if run_i2_wave_replay_dll is not None:
        try:
            dll_run = run_i2_wave_replay_dll(result)
        except Exception as exc:
            dll_run = {"success": False, "source_kind": "i2_dll_exception", "reason": str(exc)}
    if not (isinstance(dll_run, dict) and dll_run.get("success")) and run_meas_pipeline_dll is not None:
        try:
            fallback_run = run_meas_pipeline_dll(result)
            if isinstance(fallback_run, dict) and fallback_run.get("success"):
                fallback_run["fallback_from"] = dll_run
                dll_run = fallback_run
        except Exception:
            pass
    else:
        if dll_run is None:
            dll_run = {
                "success": False,
                "source_kind": "dll_import_error",
                "reason": _ALGO_DLL_IMPORT_ERROR or "core.algo_dll_runner import failed",
            }
    dll_ok = bool(isinstance(dll_run, dict) and dll_run.get("success"))
    dll_out = dict(dll_run.get("output") or {}) if isinstance(dll_run, dict) else {}
    dll_in = dict(dll_run.get("input") or {}) if isinstance(dll_run, dict) else {}
    anomaly = str(result.get("anomaly_code") or ("ok" if result.get("success") else "fail"))
    trace_anomaly = str(dll_out.get("anomaly_code") or anomaly)
    peak_val = result.get("peak_val")
    if peak_val in (None, "", 0):
        peak_val = result.get("amplitude")
    peak_pos = result.get("peak_pos")
    if peak_pos in (None, "", 0):
        peak_pos = result.get("peak_index")
    baseline = result.get("noise_max")
    if baseline in (None, ""):
        baseline = result.get("baseline")
    wave_count = result.get("wave_count")
    raw_hex = result.get("raw_hex") or ""
    accumulated_count = result.get("accumulated_count")
    accumulated_ids = result.get("accumulated_measure_ids") or []
    try:
        accumulated_count_int = int(accumulated_count or 0)
    except Exception:
        accumulated_count_int = 0
    is_accum_replay = accumulated_count_int > 0 or result.get("measure_type") == "history_replay_accum"
    accum_label = f"累加{accumulated_count_int}周期" if is_accum_replay else ""
    quality_x1000 = result.get("quality_x1000")
    quality = result.get("quality")
    if quality in (None, "") and quality_x1000 not in (None, ""):
        try:
            quality = float(quality_x1000) / 1000.0
        except Exception:
            quality = None
    trace_peak_val = dll_out.get("peak_val") if dll_ok else peak_val
    trace_peak_pos = dll_out.get("peak_index") if dll_ok else peak_pos
    trace_baseline = dll_out.get("baseline") if dll_ok else baseline
    trace_distance = dll_out.get("distance_mm") if dll_ok else (result.get("cal_dist_mm") if result.get("cal_dist_mm") is not None else result.get("distance"))
    trace_uncal = dll_out.get("uncal_dist_mm") if dll_ok else result.get("uncal_dist_mm")
    trace_pulse_width = dll_out.get("pulse_width") if dll_ok else result.get("pulse_width")
    trace_quality = dll_out.get("quality") if dll_ok and dll_out.get("quality") is not None else quality
    final_decision, final_reject_reason, final_gate = _trace_decision_from_state(dll_out, anomaly) if dll_ok else ("reject", anomaly, False)
    final_decision_label = _trace_decision_label(final_decision)
    dll_process_score = dll_out.get("final_score") if dll_ok else None
    fused_final_score = _trace_final_score_after_gate(dll_process_score, final_gate) if dll_ok else None
    if dll_ok:
        dll_out["dll_process_score"] = dll_process_score
        dll_out["final_score"] = fused_final_score
        dll_out["decision"] = final_decision
        dll_out["reject_reason"] = final_reject_reason
        dll_out["final_gate"] = final_gate
        if not final_gate and final_reject_reason:
            dll_out["anomaly_code"] = final_reject_reason
    effective_distance = trace_distance if final_gate else None
    effective_uncal = trace_uncal if final_gate else None
    trace_id = f"trace-{int(time.time() * 1000)}"
    engine = (dll_run or {}).get("engine") if dll_ok else "mapped"
    source_kind = (dll_run or {}).get("source_kind") if dll_ok else "measure_mapping"
    algo_name = (dll_run or {}).get("algo_name") if dll_ok else "映射回放 / 非 DLL"
    entry_name = (dll_run or {}).get("entry") if dll_ok else "no DLL entry"
    is_i2_replay = engine == "i2_wave_replay_dll"
    detect_method = ("i2_wave_replay_peak" if is_i2_replay else "c_dll_peak") if dll_ok else ("telemetry_peak" if result.get("peak_pos") not in (None, "", 0) else "front_window")
    trace_anomaly = str(dll_out.get("anomaly_code") or trace_anomaly)
    source_truth = (
        ("i2 wave replay C DLL runtime trace; not hardware-calling measured_distance(seg)"
         if engine == "i2_wave_replay_dll"
         else "C DLL adapter runtime trace; current fallback DLL is J5A90 sim pipeline, not i2 measured_distance(seg)")
        if dll_ok
        else "measurement-result mapping; not C DLL runtime trace"
    )

    stages = [
        _trace_stage("acquire", "ok", f"{result.get('measure_type') or 'unknown'}{(' / ' + accum_label) if accum_label else ''} / {int(result.get('time_ms') or 0)} ms", {
            "measure_type": result.get("measure_type"),
            "accumulated_count": accumulated_count_int if is_accum_replay else None,
            "accumulated_periods": accumulated_count_int if is_accum_replay else None,
            "accumulated_measure_ids": accumulated_ids if is_accum_replay else None,
            "wave_count": wave_count,
            "wave_count_used": dll_in.get("wave_count_used") if dll_ok else None,
            "wave_format": result.get("wave_format"),
            "sample_format": dll_in.get("sample_format") if dll_ok else None,
            "time_ms": result.get("time_ms"),
            "raw_hex_len": len(raw_hex.replace(" ", "")) // 2 if raw_hex else 0,
            "source": source,
            "dll_path": (dll_run or {}).get("dll_path") if dll_ok else None,
        }),
        _trace_stage("preprocess", "ok" if trace_baseline not in (None, "") else ("warn" if baseline not in (None, "") else "pending"), f"baseline={trace_baseline if trace_baseline not in (None, '') else '--'}", {
            "baseline": result.get("baseline"),
            "dll_baseline": dll_out.get("baseline") if dll_ok else None,
            "noise_max": result.get("noise_max"),
            "noise_med": None,
            "noise_mad": None,
            "window_start": None,
            "window_end": None,
        }),
        _trace_stage("detect", "ok" if trace_peak_val not in (None, "", 0) else "warn", f"peak={trace_peak_val if trace_peak_val not in (None, '') else '--'} @ {trace_peak_pos if trace_peak_pos not in (None, '') else '--'}", {
            "front_x10": dll_out.get("front_x10") if dll_ok else result.get("front_x10"),
            "peak_pos": trace_peak_pos,
            "peak_val": trace_peak_val,
            "candidate_count": 1 if trace_peak_val not in (None, "", 0) else 0,
            "detect_method": detect_method,
        }),
        _trace_stage("refine", "ok" if trace_peak_pos not in (None, "", 0) else "pending", f"width={trace_pulse_width if trace_pulse_width not in (None, '') else '--'}", {
            "refined_peak_pos": trace_peak_pos,
            "refined_peak_val": trace_peak_val,
            "pulse_width": trace_pulse_width,
            "refine_method": detect_method,
        }),
        _trace_stage(
            "judge",
            ("ok" if final_gate else "fail") if dll_ok else "pending",
            f"可信分={dll_out.get('final_score') if dll_ok else '--'} / {final_decision_label if dll_ok else '--'} / {dll_out.get('reject_reason') if dll_ok else '--'}",
            {
            "quality_x1000": quality_x1000,
            "quality": trace_quality,
            "signal_level": dll_out.get("signal_level") if dll_ok else None,
            "snr_like": dll_out.get("snr_db") if dll_ok else None,
            "snr_db": dll_out.get("snr_db") if dll_ok else None,
            "noise_med": dll_out.get("noise_med") if dll_ok else None,
            "noise_mad": dll_out.get("noise_mad") if dll_ok else None,
            "noise_sigma": dll_out.get("noise_sigma") if dll_ok else None,
            "signal_margin": dll_out.get("signal_margin") if dll_ok else None,
            "adaptive_thr": dll_out.get("adaptive_thr") if dll_ok else None,
            "z_like": dll_out.get("z_like") if dll_ok else None,
            "score": dll_out.get("final_score") if dll_ok else None,
            "signal_gate": dll_out.get("signal_gate") if dll_ok else None,
            "shape_gate": dll_out.get("shape_gate") if dll_ok else None,
            "final_gate": dll_out.get("final_gate") if dll_ok else None,
            "decision": dll_out.get("decision") if dll_ok else None,
            "flags": None,
            "reject_code": dll_out.get("reject_code") if dll_ok else None,
            "reject_reason": dll_out.get("reject_reason") if dll_ok else (result.get("stop_reason") or anomaly),
            },
        ),
        _trace_stage("distance", ("ok" if final_gate else "warn") if dll_ok else ("ok" if result.get("success") else "fail"), (f"有效输出={float(effective_distance):.1f} mm" if effective_distance is not None else f"未通过，不输出距离；DLL诊断={float(trace_distance or 0.0):.1f} mm"), {
            "cal_dist_mm": effective_distance,
            "uncal_dist_mm": effective_uncal,
            "diagnostic_distance_mm": trace_distance,
            "diagnostic_uncal_dist_mm": trace_uncal,
            "record_cal_dist_mm": result.get("cal_dist_mm") if result.get("cal_dist_mm") is not None else result.get("distance"),
            "record_uncal_dist_mm": result.get("uncal_dist_mm"),
            "wave_est_dist_mm": dll_out.get("wave_est_dist_mm") if dll_ok else None,
            "thr_mm": result.get("thr_mm"),
            "distance_scale_mm": result.get("distance_scale_mm"),
        }),
        _trace_stage("status", ("ok" if final_gate else "fail") if dll_ok else ("ok" if result.get("success") else "fail"), f"{trace_anomaly} / {final_decision_label}", {
            "success": bool(result.get("success")),
            "anomaly_code": anomaly,
            "dll_anomaly_code": trace_anomaly if dll_ok else None,
            "stop_reason": result.get("stop_reason"),
            "drift": result.get("drift"),
            "actual_seg_count": result.get("actual_seg_count"),
            "tracker_locked": dll_out.get("tracker_locked") if dll_ok else None,
            "tracker_fail_reason": dll_out.get("tracker_fail_reason") if dll_ok else None,
        }),
        _trace_stage("packet", "ok", f"db#{result.get('db_id') or '--'} / ws", {
            "db_id": result.get("db_id"),
            "session_id": result.get("session_id"),
            "project_name": result.get("project_name"),
            "ws_topic": "algo_trace_frame",
            "packet_contract": "tof_trace_frame_v1",
        }),
    ]

    raw_dll_trace_text = (dll_run or {}).get("dll_trace_text") if dll_ok else ""
    if raw_dll_trace_text and is_accum_replay:
        raw_dll_trace_text = (
            f"[ACCUM] history_replay_accum: accumulated_count={accumulated_count_int} "
            f"ids={','.join(str(x) for x in accumulated_ids)}\n"
            + raw_dll_trace_text
        )
    logs = _dll_text_to_logs(raw_dll_trace_text) or _build_i2_trace_logs(
        result,
        dll_run,
        dll_out,
        dll_in,
        dll_ok,
        engine,
        algo_name,
        entry_name,
        trace_distance,
        trace_uncal,
        trace_pulse_width,
        trace_quality,
        anomaly,
        trace_anomaly,
        baseline,
        peak_pos,
        peak_val,
    )

    return {
        "schema": "tof_trace_frame_v1",
        "engine": engine,
        "source_kind": source_kind,
        "is_dll": dll_ok,
        "impl_target": "i2_wave_replay_adapter_now__measured_distance_dll_pending" if dll_ok else "c_module_dll_pending",
        "algo_name": algo_name,
        "dll_path": (dll_run or {}).get("dll_path") if dll_ok else None,
        "dll_entry": entry_name if dll_ok else None,
        "dll_version": (dll_run or {}).get("dll_version") if dll_ok else None,
        "raw_trace_text": raw_dll_trace_text,
        "trace_id": trace_id,
        "shot_id": (f"accum-{accumulated_count_int}x-db-{result.get('db_id')}" if is_accum_replay and result.get("db_id") else (f"db-{result.get('db_id')}" if result.get("db_id") else trace_id)),
        "summary": f"{(accum_label + ' / ') if accum_label else ''}{_trace_num(effective_distance, 1)} mm / 可信分={dll_out.get('final_score') if dll_ok else '--'} / {final_decision_label}:{final_reject_reason}",
        "meta": {
            "db_id": result.get("db_id"),
            "source": source,
            "accumulated_count": accumulated_count_int if is_accum_replay else None,
            "accumulated_periods": accumulated_count_int if is_accum_replay else None,
            "accumulated_measure_ids": accumulated_ids if is_accum_replay else None,
            "accum_key": ",".join(str(x) for x in accumulated_ids) if is_accum_replay else None,
            "truth": source_truth,
            "dll_elapsed_ms": (dll_run or {}).get("elapsed_ms") if dll_ok else None,
            "repeat_frames": (dll_run or {}).get("repeat_frames") if dll_ok else None,
            "rerun_ts": time.strftime("%H:%M:%S"),
        },
        "stages": stages,
        "logs": logs,
        "result": {
            "db_id": result.get("db_id"),
            "distance_mm": effective_distance,
            "effective_distance_mm": effective_distance,
            "diagnostic_distance_mm": trace_distance,
            "uncal_dist_mm": effective_uncal,
            "effective_uncal_dist_mm": effective_uncal,
            "diagnostic_uncal_dist_mm": trace_uncal,
            "pulse_width": trace_pulse_width,
            "stage": dll_out.get("stage") if dll_ok else result.get("stage"),
            "amplitude": dll_out.get("amplitude") if dll_ok else result.get("amplitude"),
            "front_x10": dll_out.get("front_x10") if dll_ok else result.get("front_x10"),
            "wave_count": result.get("wave_count"),
            "accumulated_count": accumulated_count_int if is_accum_replay else None,
            "accumulated_periods": accumulated_count_int if is_accum_replay else None,
            "accumulated_measure_ids": accumulated_ids if is_accum_replay else None,
            "time_ms": result.get("time_ms"),
            "quality": trace_quality,
            "peak_index": dll_out.get("peak_index") if dll_ok else result.get("peak_index"),
            "peak_val": trace_peak_val,
            "baseline": dll_out.get("baseline") if dll_ok else result.get("baseline"),
            "anomaly_code": trace_anomaly,
            "reject_code": dll_out.get("reject_code") if dll_ok else None,
            "final_score": dll_out.get("final_score") if dll_ok else None,
            "dll_process_score": dll_out.get("dll_process_score") if dll_ok else None,
            "decision": dll_out.get("decision") if dll_ok else None,
            "decision_label": final_decision_label if dll_ok else None,
            "reject_reason": dll_out.get("reject_reason") if dll_ok else None,
            "final_gate": dll_out.get("final_gate") if dll_ok else None,
            "signal_gate": dll_out.get("signal_gate") if dll_ok else None,
            "shape_gate": dll_out.get("shape_gate") if dll_ok else None,
            "signal_margin": dll_out.get("signal_margin") if dll_ok else None,
            "adaptive_thr": dll_out.get("adaptive_thr") if dll_ok else None,
            "z_like": dll_out.get("z_like") if dll_ok else None,
            "noise_med": dll_out.get("noise_med") if dll_ok else None,
            "noise_mad": dll_out.get("noise_mad") if dll_ok else None,
            "saturation": dll_out.get("saturation") if dll_ok else None,
            "tracker_locked": dll_out.get("tracker_locked") if dll_ok else None,
            "wave_est_dist_mm": dll_out.get("wave_est_dist_mm") if dll_ok else None,
        },
        "pending": {
            "dll_score": dll_out.get("final_score") if dll_ok else None,
            "firmware_score": result.get("quality_x1000"),
            "score_delta": None,
            "final_flags": f"decision={dll_out.get('decision')} reason={dll_out.get('reject_reason')}" if dll_ok else None,
            "replay_status": ("i2波形回放DLL完成" if is_i2_replay else "C DLL适配重算完成") if dll_ok else f"DLL未执行: {(dll_run or {}).get('reason', '--')}",
            "export_batch": (dll_run or {}).get("dll_version") if dll_ok else "等待 i2 measured_distance DLL",
            "dll_entry": entry_name,
            "c_structs": "i2_wave_out_t" if is_i2_replay else "meas_pipe_out_t",
            "score_module": "i2_wave_replay / Measuring_F_FPGA field semantics" if is_i2_replay else "meas_state_machine / meas_signal_score",
            "export_contract": "tof_trace_frame_v1",
            "truth": source_truth,
        },
        "input_summary": dll_in,
    }


def _resolve_i2_wave_measure_cfg(self, override_measure=None):
    measure_type = "firmware"
    measure_cfg = {}
    if isinstance(override_measure, dict) and override_measure.get("type"):
        measure_cfg = override_measure
        measure_type = str(override_measure.get("type") or "firmware").strip().lower() or "firmware"
    else:
        try:
            if hasattr(self, "tool_profile_get"):
                prof_res = self.tool_profile_get(None)
                if isinstance(prof_res, dict) and prof_res.get("success"):
                    profile = prof_res.get("profile") or {}
                    measure_cfg = profile.get("measure") or {}
                    if isinstance(measure_cfg, dict):
                        measure_type = str(measure_cfg.get("type") or "firmware").strip().lower() or "firmware"
        except Exception:
            measure_cfg = {}
            measure_type = "firmware"

    if measure_type in ("competitor_profile", "comp_profile", "profile"):
        profile_id = ""
        try:
            profile_id = str(measure_cfg.get("profile_id") or measure_cfg.get("id") or "").strip()
        except Exception:
            profile_id = ""
        if not profile_id:
            return None
        try:
            get_settings = getattr(self, "get_settings", None)
            settings = get_settings() if callable(get_settings) else {}
            cps = settings.get("competitor_protocols") if isinstance(settings, dict) else {}
            cp = cps.get(profile_id) if isinstance(cps, dict) else None
            if not isinstance(cp, dict):
                return None
            kind = str(cp.get("kind") or "").strip().lower()
            params = cp.get("params") if isinstance(cp.get("params"), dict) else {}
            if kind in (_I2_WAVE_TYPES | _I2_COMPACT_TYPES):
                return {"type": kind, "params": params, "profile_id": profile_id}
        except Exception:
            return None

    if measure_type in (_I2_WAVE_TYPES | _I2_COMPACT_TYPES):
        params = measure_cfg.get("params") if isinstance(measure_cfg.get("params"), dict) else measure_cfg
        profile_id = ""
        try:
            profile_id = str(measure_cfg.get("profile_id") or measure_cfg.get("id") or "").strip()
        except Exception:
            profile_id = ""
        return {"type": measure_type, "params": params if isinstance(params, dict) else {}, "profile_id": profile_id}

    return None


def _i2_is_slipway_aaee_measure(i2_cfg):
    if not isinstance(i2_cfg, dict):
        return False
    params = i2_cfg.get("params") if isinstance(i2_cfg.get("params"), dict) else {}
    profile_id = str(i2_cfg.get("profile_id") or "").strip()
    if profile_id == _I2_SLIPWAY_AAEE_PROFILE_ID:
        return True
    poll_hex = _i2_hex_key(params.get("poll_hex"))
    return poll_hex == _I2_SLIPWAY_AAEE_POLL_HEX


def _i2_apply_slipway_record_kind(data, i2_cfg):
    if not isinstance(data, dict):
        return data
    if not (data.get("source_tab") == "slipway" or data.get("record_type") in ("slipway", "slipway_aaee")):
        return data
    if _i2_is_slipway_aaee_measure(i2_cfg):
        data["source_tab"] = "slipway"
        data["func_tab"] = "slipway_aaee"
        data["record_type"] = "slipway_aaee"
        data["function_name"] = "i2_aaee_stage0"
        data["protocol_profile_id"] = _I2_SLIPWAY_AAEE_PROFILE_ID
    else:
        data.setdefault("source_tab", "slipway")
        data.setdefault("func_tab", "slipway")
        data.setdefault("record_type", "slipway")
        data.setdefault("function_name", "range_snapshot")
    return data


def _do_measure_with_check_i2_patch(self, override_measure=None):
    i2_cfg = _resolve_i2_wave_measure_cfg(self, override_measure)
    if not i2_cfg:
        if _ORIGINAL_DO_MEASURE_WITH_CHECK is None:
            return {"success": False, "distance": 0, "time_ms": 0, "error": "原始滑台测距入口不可用"}
        return _ORIGINAL_DO_MEASURE_WITH_CHECK(self, override_measure)
    if not HAS_WEIYING_I2:
        return {"success": False, "distance": 0, "time_ms": 0, "error": "Weiying i2 Provider 未启用"}

    params = i2_cfg.get("params") if isinstance(i2_cfg.get("params"), dict) else {}
    measure_kind = str(i2_cfg.get("type") or "").strip().lower()
    direct_ctx = {}
    if isinstance(override_measure, dict):
        direct_ctx = _i2_normalize_debug_context(override_measure.get("debug_context"), override_measure)
    save_enabled = getattr(self, "_i2_save_record_enabled", True)
    if isinstance(override_measure, dict) and ("save_record" in override_measure or "record_enabled" in override_measure):
        save_enabled = _i2_bool_param(override_measure.get("save_record"), _i2_bool_param(override_measure.get("record_enabled"), save_enabled))
    queued_ctx = _i2_next_slipway_point_context(self)
    point_ctx = _i2_normalize_debug_context(queued_ctx, direct_ctx)
    if point_ctx.get("source_tab") == "slipway" or point_ctx.get("record_type") == "slipway":
        save_enabled = True
    point_ctx = _i2_apply_slipway_record_kind(point_ctx, i2_cfg)
    try:
        from core.serial_manager import serial_manager
        if not getattr(serial_manager, "is_connected", lambda: False)():
            return {
                "success": False,
                "distance": 0,
                "time_ms": 0,
                "error": "串口未连接，未执行测距",
                "measure_type": measure_kind or "weiying_i2",
                "saved": False,
            }

        if measure_kind in _I2_COMPACT_TYPES:
            cfg = WeiyingI2CompactConfig(
                cmd_hex=str(params.get("cmd_hex") or "AA BB 02 00 00 00 00 00 BB AA"),
                timeout_ms=int(params.get("timeout_ms") or 5000),
                max_d_len=int(params.get("max_d_len") or 2048),
                distance_scale_mm=float(params.get("distance_scale_mm") or 100.0),
            )
            r = weiying_i2_compact_measure_once(serial_manager, cfg)
        else:
            cfg = WeiyingI2WaveConfig(
                handshake_hex=str(params.get("handshake_hex") or "AA EE AF 00 00 00 00 00 BB FF"),
                poll_hex=str(params.get("poll_hex") or ""),
                disconnect_hex=str(params.get("disconnect_hex") or ""),
                timeout_ms=int(params.get("timeout_ms") or 1500),
                handshake_timeout_ms=int(params.get("handshake_timeout_ms") or 500),
                send_handshake=_i2_as_bool(params.get("send_handshake"), False),
                require_handshake_ack=_i2_as_bool(params.get("require_handshake_ack"), False),
                stage=int(params.get("stage") or 0),
                max_d_len=int(params.get("max_d_len") or 2048),
                distance_scale_mm=float(params.get("distance_scale_mm") or 100.0),
            )
            r = weiying_i2_wave_measure_once(serial_manager, cfg)
    except Exception as e:
        return {"success": False, "distance": 0, "time_ms": 0, "error": str(e), "measure_type": measure_kind or "weiying_i2"}

    if not r.get("success"):
        # Build failed result but do NOT early-return;
        # still merge context + save to DB so the UI can display it.
        result = {
            "success": False,
            "distance": 0,
            "time_ms": int(r.get("time_ms") or 0),
            "error": r.get("error") or f"{measure_kind or 'weiying_i2'}失败",
            "measure_type": r.get("measure_type") or measure_kind or "weiying_i2",
            "raw_hex": r.get("raw_hex") or "",
        }
        # Fall through to context merge + save (same as success path)
    else:
        result = {
            "success": True,
            "distance": float(r.get("distance_mm") or 0.0),
            "time_ms": int(r.get("time_ms") or 0),
            "fw_time_ms": None,
            "error": None,
        }
        for key in _I2_EXTRA_KEYS:
            if key in r:
                result[key] = r.get(key)
    result = _merge_serial_device_context(result, serial_info=_hub_serial_info(self))
    if point_ctx:
        result.update(point_ctx)
        result.setdefault("source_tab", "slipway")
        result.setdefault("func_tab", "slipway")
        result.setdefault("record_type", "slipway")
        result.setdefault("function_name", "range_snapshot")
        _i2_apply_slipway_record_kind(result, i2_cfg)
        result["session_id"] = _i2_first_non_empty(result.get("session_id"), result.get("debug_session_id"))
        _i2_apply_distance_error(result)

    if getattr(self, "_test_running", False):
        extra_keys = set(_I2_EXTRA_KEYS) | {
            "source_tab", "func_tab", "record_type", "session_id", "debug_session_id",
            "device_model", "mcu_uid", "firmware_fingerprint", "app_crc",
            "target_mm", "actual_pos_mm", "reflectance", "segment_idx",
            "sample", "sample_count", "error_mm",
        }
        extra = {key: result.get(key) for key in extra_keys if key in result}
        try:
            queue = getattr(self, "_i2_measure_extra_queue", None)
            if not isinstance(queue, list):
                queue = []
                setattr(self, "_i2_measure_extra_queue", queue)
            queue.append(extra)
        except Exception:
            pass

    try:
        _slipway_resume_update_live(self)
    except Exception:
        pass

    # 先落库拿到 db_id, 再把 db_id 塞进 result, 最后广播
    # 这样浮窗 ingestMeasure 收到时就能知道对应数据库哪一行, 直接打备注/tag
    _ddb_id = None
    _ddb_anomaly = None
    if save_enabled:
        try:
            from core import debug_db as _ddb
            _ddb_payload = dict(result)
            _ddb_payload.setdefault("ts", time.time())
            _ddb_sid = _i2_first_non_empty(_ddb_payload.get("session_id"), _ddb_payload.get("debug_session_id"))
            try:
                _ddb_sid = int(_ddb_sid) if _ddb_sid not in (None, "") else None
            except Exception:
                _ddb_sid = None
            if _ddb_payload.get("source_tab") == "slipway" or _ddb_payload.get("record_type") in ("slipway", "slipway_aaee"):
                _ddb_payload["source_tab"] = "slipway"
                _ddb_payload.setdefault("func_tab", "slipway")
                _ddb_payload.setdefault("record_type", _ddb_payload.get("func_tab") or "slipway")
                _ddb_payload.setdefault("function_name", "range_snapshot")
                if _ddb_sid is not None:
                    _ddb_payload["session_id"] = _ddb_sid
                _ddb_r = _ddb.log_range_snapshot(_ddb_payload)
                result["_db_table"] = "range_snapshots"
            else:
                _ddb_r = _ddb.log_measure(_ddb_payload, session_id=_ddb_sid)
                result["_db_table"] = "debug_measures"
            if isinstance(_ddb_r, dict) and _ddb_r.get("success"):
                _ddb_id = _ddb_r.get("id")
                _ddb_anomaly = _ddb_r.get("anomaly_code")
                result["session_id"] = _ddb_r.get("session_id") or result.get("session_id")
        except Exception:
            pass
    result["saved"] = _ddb_id is not None

    # 把落库结果回灌到 result, 让 UI 能用
    try:
        if _ddb_id is not None:
            result["db_id"] = _ddb_id
        if _ddb_anomaly is not None:
            result["anomaly_code"] = _ddb_anomaly
    except Exception:
        pass

    # Broadcast over WS so any UI panel (and external observers) can mirror live.
    try:
        from ws_bus import ws_broadcast

        # Live UI only needs the compact measurement result here.
        # AlgoTracePanel can already reconstruct details from db_id by replay,
        # so avoid pushing a second large trace payload on every shot.
        live_result = dict(result)
        for key in ("wave", "wave_b64", "raw_hex", "raw_lines"):
            live_result.pop(key, None)
        ws_broadcast(
            "weiying_i2_measure",
            {
                "ts": time.time(),
                "source": "slipway_measure_once",
                "source_tab": live_result.get("source_tab"),
                "func_tab": live_result.get("func_tab"),
                "session_id": live_result.get("session_id"),
                "db_id": live_result.get("db_id"),
                "db_table": live_result.get("_db_table"),
                "result": live_result,
            },
        )
    except Exception:
        pass

    return result


def _save_test_report_i2_patch(self, test_type, params, results, stats):
    queue = getattr(self, "_i2_measure_extra_queue", None)
    if isinstance(queue, list) and queue and isinstance(results, list):
        merged = []
        idx = 0
        for item in results:
            if isinstance(item, dict) and idx < len(queue):
                next_item = item.copy()
                extra = queue[idx]
                idx += 1
                if isinstance(extra, dict):
                    next_item.update(extra)
                merged.append(next_item)
            else:
                merged.append(item)
        results = merged
        try:
            setattr(self, "_i2_measure_extra_queue", queue[idx:])
        except Exception:
            pass
    try:
        if _ORIGINAL_SAVE_TEST_REPORT is None:
            return None
        return _ORIGINAL_SAVE_TEST_REPORT(self, test_type, params, results, stats)
    finally:
        try:
            _slipway_resume_clear_if_complete(self)
        except Exception:
            pass
        try:
            setattr(self, "_i2_slipway_debug_context", {})
            setattr(self, "_i2_slipway_point_queue", [])
            setattr(self, "_i2_slipway_point_index", 0)
            setattr(self, "_i2_slipway_debug_session_id", None)
            setattr(self, "_i2_slipway_run_mode", None)
            setattr(self, "_i2_slipway_run_params", None)
            setattr(self, "_i2_slipway_run_segments", None)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# i2 调试库 (data/i2_debug.db) RPC 方法
# 全部 thin-wrapper 转发到 core.debug_db, 模块导入失败时返回 success=False
# ---------------------------------------------------------------------------

def _ddb_call(fn_name, *args, **kw):
    try:
        from core import debug_db as _ddb
    except Exception as e:
        return {"success": False, "error": f"debug_db not available: {e}"}
    fn = getattr(_ddb, fn_name, None)
    if not callable(fn):
        return {"success": False, "error": f"debug_db.{fn_name} not found"}
    try:
        return fn(*args, **kw)
    except Exception as e:
        return {"success": False, "error": f"{fn_name} failed: {e}"}


def debug_db_session_start(self, project_name, note=None, operator=None):
    return _ddb_call("session_start", project_name, note, operator)

def debug_db_session_end(self, session_id=None):
    sid = None if session_id in (None, "", 0) else int(session_id)
    return _ddb_call("session_end", sid)

def debug_db_session_active(self):
    return _ddb_call("session_get_active")

def debug_db_session_list(self, project_name=None, limit=100):
    try:
        lim = int(limit) if limit is not None else 100
    except Exception:
        lim = 100
    return _ddb_call("session_list", project_name or None, lim)


def debug_db_session_classify(self, session_id):
    """单个 session 智能分类 + 用户标签合并."""
    try:
        sid = int(session_id)
    except Exception:
        return {"success": False, "error": "session_id 必须是整数"}
    return _ddb_call("session_classify", sid)


def debug_db_session_classify_all(self, limit=200):
    """批量分类最近 N 个 session (列表渲染用)."""
    try:
        lim = int(limit) if limit is not None else 200
    except Exception:
        lim = 200
    return _ddb_call("session_classify_all", lim)


def debug_db_session_label_get(self, session_id):
    """读取用户手动标签."""
    try:
        sid = int(session_id)
    except Exception:
        return {"success": False, "error": "session_id 必须是整数"}
    return _ddb_call("session_user_label_get", sid)


def debug_db_session_label_set(self, session_id, category=None, trial_mode=None,
                                expected=None, target_mm=None, note=None,
                                must_pass=None, blind_zone_mm=None):
    """写入/更新用户手动标签 (覆盖自动分类). 字段为 None=不动, 空字符串=清除.

    新增:
      must_pass:    1=训练后必过基线 / 0=普通 (老 64-68 自动迁过去)
      blind_zone_mm: 滑台前盲区上限, 训练 / 精度拟合都按此过滤 (默认 2000)
    """
    try:
        sid = int(session_id)
    except Exception:
        return {"success": False, "error": "session_id 必须是整数"}
    return _ddb_call("session_user_label_set", sid, category, trial_mode, expected, target_mm, note, must_pass, blind_zone_mm)


def debug_db_session_label_list_all(self):
    """读取所有用户标签."""
    return _ddb_call("session_user_label_list_all")

def debug_db_session_recent_projects(self, limit=10):
    try:
        lim = int(limit) if limit is not None else 10
    except Exception:
        lim = 10
    return _ddb_call("session_recent_projects", lim)

def debug_db_session_update_note(self, session_id, note):
    return _ddb_call("session_update_note", int(session_id), note)

def debug_db_session_update_project_name(self, session_id, project_name):
    return _ddb_call("session_update_project_name", int(session_id), project_name)

def debug_db_session_delete(self, session_id):
    return _ddb_call("session_delete", int(session_id))

def debug_db_session_export(self, session_id, filename=None):
    return _ddb_call("export_session", int(session_id), filename if filename else None)

def debug_db_sessions_export(self, session_ids, filename=None):
    return _ddb_call("export_sessions", session_ids or [], filename if filename else None)

def debug_db_session_import(self, zip_path, project_name=None):
    return _ddb_call("import_session_zip", str(zip_path or ""), project_name or None)

def debug_db_query(self, filters=None, limit=500, offset=0, order="id_desc", include_wave=False):
    try:
        lim = int(limit) if limit is not None else 500
        off = int(offset) if offset is not None else 0
    except Exception:
        lim, off = 500, 0
    return _ddb_call("query_measures",
                     filters or {}, lim, off, order or "id_desc", bool(include_wave))

def _cmp_num(value):
    try:
        if value is None or value == "":
            return None
        n = float(value)
        if not math.isfinite(n):
            return None
        return n
    except Exception:
        return None

def _cmp_norm_i2_mm(value):
    n = _cmp_num(value)
    if n is None:
        return None
    return n / 100.0 if abs(n) >= 3000000.0 else n

def _cmp_int(value):
    n = _cmp_num(value)
    return int(round(n)) if n is not None else None

def _cmp_first_num(*values):
    for value in values:
        n = _cmp_num(value)
        if n is not None:
            return n
    return None

def _i2_signal_norm100(row=None, out_map=None):
    row = row or {}
    out_map = out_map or {}
    signal = _cmp_first_num(
        out_map.get("signal_norm100"),
        out_map.get("peak_height_norm100"),
        row.get("signal_norm100"),
        row.get("peak_height_norm100"),
    )
    if signal is not None:
        return signal
    signal = _cmp_first_num(out_map.get("signal_margin"), row.get("signal_margin"))
    if signal is not None:
        return signal
    peak_val = _cmp_first_num(out_map.get("peak_val"), out_map.get("amplitude"), row.get("peak_val"))
    noise = _cmp_first_num(out_map.get("noise_med"), out_map.get("noise_max"), row.get("noise_max"))
    if peak_val is not None and noise is not None:
        return max(0.0, float(peak_val) - float(noise))
    return None

def _cmp_delta(a, b):
    na = _cmp_num(a)
    nb = _cmp_num(b)
    return round(na - nb, 3) if na is not None and nb is not None else None

def _cmp_avg(rows, key, abs_value=False):
    vals = []
    for row in rows:
        n = _cmp_num(row.get(key))
        if n is not None:
            vals.append(abs(n) if abs_value else n)
    return round(sum(vals) / len(vals), 3) if vals else None

def _cmp_mode_name(mode_id):
    return {0: "none", 2: "fir3", 3: "matched"}.get(int(mode_id), f"mode{int(mode_id)}")

def debug_db_compare_batch(self, filters=None, limit=500, offset=0, order="id_desc", modes=None):
    if run_i2_wave_replay_dll is None:
        return {"success": False, "error": f"algo DLL runner unavailable: {_ALGO_DLL_IMPORT_ERROR}"}
    try:
        lim = max(1, min(500, int(limit) if limit is not None else 500))
        off = max(0, int(offset) if offset is not None else 0)
    except Exception:
        lim, off = 500, 0
    mode_ids = []
    raw_modes = modes if isinstance(modes, (list, tuple)) else [0, 2, 3]
    for raw in raw_modes:
        try:
            mode_id = int(raw)
        except Exception:
            continue
        if mode_id not in mode_ids:
            mode_ids.append(mode_id)
    if not mode_ids:
        mode_ids = [0, 2, 3]

    rows_r = _ddb_call("query_measures", filters or {}, lim, off, order or "id_desc", True)
    if not rows_r.get("success"):
        return rows_r

    started = time.perf_counter()
    items = rows_r.get("items") or rows_r.get("rows") or []
    summary_rows = {mode_id: [] for mode_id in mode_ids}
    out_rows = []
    for row in items:
        if not isinstance(row, dict):
            continue
        firmware_uncal = _cmp_first_num(row.get("thr_mm"), row.get("uncal_dist_mm"))
        firmware = {
            "distance_mm": _cmp_norm_i2_mm(row.get("distance_mm")),
            "distance_raw_mm": _cmp_num(row.get("distance_mm")),
            "uncal_mm": firmware_uncal,
            "peak_index": _cmp_int(row.get("peak_index")),
            "front_x10": _cmp_int(row.get("front_x10")),
            "pulse_width": _cmp_int(row.get("pulse_width")),
            "amplitude": _cmp_int(row.get("amplitude")),
            "baseline": _cmp_int(row.get("baseline")),
            "anomaly_code": row.get("anomaly_code"),
            "success": bool(row.get("success")),
        }
        compare_row = {
            "db_id": row.get("id"),
            "session_id": row.get("session_id"),
            "ts": row.get("ts"),
            "firmware": firmware,
            "runs": {},
        }
        for mode_id in mode_ids:
            mode_name = _cmp_mode_name(mode_id)
            inp = dict(row)
            inp["db_id"] = row.get("id")
            inp["dll_filter_mode"] = mode_id
            dll_run = run_i2_wave_replay_dll(inp)
            dll_ok = bool(dll_run.get("success"))
            dll_out = dll_run.get("output") or {}
            run = {
                "mode_id": mode_id,
                "mode": mode_name,
                "ok": dll_ok,
                "elapsed_ms": _cmp_num(dll_run.get("elapsed_ms")),
                "dll_version": dll_run.get("dll_version"),
                "filter_name": dll_out.get("filter_name"),
                "final_gate": bool(dll_out.get("final_gate")) if dll_ok else False,
                "decision": dll_out.get("decision") if dll_ok else "error",
                "reject_reason": dll_out.get("reject_reason") if dll_ok else dll_run.get("reason", "dll_error"),
                "final_score": _cmp_int(dll_out.get("final_score")),
                "confidence": _cmp_num(dll_out.get("confidence")),
                "candidate_count": _cmp_int(dll_out.get("candidate_count")),
                "candidate_score": _cmp_int(dll_out.get("candidate_score")),
                "candidate_prominence": _cmp_int(dll_out.get("candidate_prominence")),
                "multi_peak_ratio": _cmp_num(dll_out.get("multi_peak_ratio")),
                "peak_index": _cmp_int(dll_out.get("peak_index")),
                "front_x10": _cmp_int(dll_out.get("front_x10")),
                "cfd_x10": _cmp_int(dll_out.get("cfd_x10")),
                "centroid_x10": _cmp_int(dll_out.get("centroid_x10")),
                "pickoff_x10": _cmp_int(dll_out.get("pickoff_x10")),
                "pulse_width": _cmp_int(dll_out.get("pulse_width")),
                "amplitude": _cmp_int(dll_out.get("amplitude")),
                "baseline": _cmp_int(dll_out.get("baseline")),
                "noise_mad": _cmp_int(dll_out.get("noise_mad")),
                "signal_margin": _cmp_int(dll_out.get("signal_margin")),
                "z_like": _cmp_num(dll_out.get("z_like")),
                "wave_est_dist_mm": _cmp_num(dll_out.get("wave_est_dist_mm")),
                "wave_est_uncal_dist_mm": _cmp_num(dll_out.get("wave_est_uncal_dist_mm")),
                "wave_raw_dist_mm": _cmp_num(dll_out.get("wave_raw_dist_mm")),
                "wave_raw_uncal_dist_mm": _cmp_num(dll_out.get("wave_raw_uncal_dist_mm")),
                "raw_dist_delta_mm": _cmp_num(dll_out.get("raw_dist_delta_mm")),
                "firmware_compensation": dll_out.get("firmware_compensation"),
                "firmware_slope_x10": _cmp_int(dll_out.get("firmware_slope_x10")),
            }
            run["dist_delta_mm"] = _cmp_delta(run.get("wave_est_dist_mm"), firmware.get("distance_mm"))
            run["peak_delta"] = _cmp_delta(run.get("peak_index"), firmware.get("peak_index"))
            run["front_delta_x10"] = _cmp_delta(run.get("front_x10"), firmware.get("front_x10"))
            run["width_delta"] = _cmp_delta(run.get("pulse_width"), firmware.get("pulse_width"))
            compare_row["runs"][mode_name] = run
            summary_rows[mode_id].append(run)
        out_rows.append(compare_row)

    summaries = []
    for mode_id in mode_ids:
        mode_rows = summary_rows.get(mode_id) or []
        reject_counts = {}
        for run in mode_rows:
            reason = str(run.get("reject_reason") or "ok")
            reject_counts[reason] = reject_counts.get(reason, 0) + 1
        passed = sum(1 for run in mode_rows if run.get("final_gate") is True)
        summaries.append({
            "mode_id": mode_id,
            "mode": _cmp_mode_name(mode_id),
            "n": len(mode_rows),
            "dll_ok": sum(1 for run in mode_rows if run.get("ok")),
            "pass_count": passed,
            "pass_rate": round((100.0 * passed / len(mode_rows)), 2) if mode_rows else 0.0,
            "avg_elapsed_ms": _cmp_avg(mode_rows, "elapsed_ms"),
            "avg_abs_dist_delta_mm": _cmp_avg(mode_rows, "dist_delta_mm", True),
            "avg_abs_peak_delta": _cmp_avg(mode_rows, "peak_delta", True),
            "avg_score": _cmp_avg(mode_rows, "final_score"),
            "reject_counts": reject_counts,
        })

    return {
        "success": True,
        "total": rows_r.get("total", len(out_rows)),
        "limit": lim,
        "offset": off,
        "order": order or "id_desc",
        "modes": [_cmp_mode_name(m) for m in mode_ids],
        "summary": summaries,
        "rows": out_rows,
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
    }

def debug_db_get(self, measure_id, include_wave=True):
    return _ddb_call("get_measure", int(measure_id), bool(include_wave))

def debug_db_get_range_snapshot(self, snapshot_id, include_wave=True):
    return _ddb_call("get_range_snapshot", int(snapshot_id), bool(include_wave))

def debug_db_update(self, measure_id, fields=None):
    return _ddb_call("update_measure", int(measure_id), fields or {})

def debug_db_update_range_snapshot(self, snapshot_id, fields=None):
    return _ddb_call("update_range_snapshot", int(snapshot_id), fields or {})

def debug_db_delete(self, measure_id):
    return _ddb_call("delete_measure", int(measure_id))

def debug_db_export(self, filters=None, fmt="csv", filename=None):
    return _ddb_call("export_measures",
                     filters or {}, str(fmt or "csv"),
                     filename if filename else None)

def debug_db_query_fast_range(self, filters=None, limit=500, offset=0):
    try:
        lim = max(1, min(100000, int(limit) if limit is not None else 500))
        off = max(0, int(offset) if offset is not None else 0)
    except Exception:
        lim, off = 500, 0
    return _ddb_call("query_fast_range", filters or {}, lim, off)


def debug_db_query_range_snapshots(self, filters=None, limit=500, offset=0, include_wave=False):
    try:
        lim = max(1, min(100000, int(limit) if limit is not None else 500))
        off = max(0, int(offset) if offset is not None else 0)
    except Exception:
        lim, off = 500, 0
    return _ddb_call("query_range_snapshots", filters or {}, lim, off, bool(include_wave))


def debug_db_query_device_info(self, filters=None, limit=500, offset=0):
    try:
        lim = max(1, min(100000, int(limit) if limit is not None else 500))
        off = max(0, int(offset) if offset is not None else 0)
    except Exception:
        lim, off = 500, 0
    return _ddb_call("query_device_info", filters or {}, lim, off)


def _rr_num(value):
    try:
        if value is None or value == "":
            return None
        n = float(value)
        return n if math.isfinite(n) else None
    except Exception:
        return None


def _rr_parse_true_mm(text):
    import re
    s = str(text or "").lower()
    if _rr_is_air_text(s):
        return 0.0
    mm_matches = list(re.finditer(r"(?:^|[^0-9.])(\d+(?:\.\d+)?)\s*mm(?:[^a-z0-9_]|$)", s, re.I))
    if mm_matches:
        return float(mm_matches[-1].group(1))
    m_matches = list(re.finditer(r"(?:^|[^0-9.])(\d+(?:\.\d+)?)\s*m(?:[^a-z0-9_]|$)", s, re.I))
    if m_matches:
        return float(m_matches[-1].group(1)) * 1000.0
    return None


def _rr_is_air_text(text):
    import re
    return bool(re.search(r"(对空|空测|无目标|no\s*target|air)", str(text or ""), re.I))


def _rr_manual_true_mm(options):
    if not isinstance(options, dict):
        return None
    for key in ("true_mm", "manual_true_mm", "target_mm"):
        n = _rr_num(options.get(key))
        if n is not None:
            return n
    for key in ("true_m", "true_distance_m", "manual_true_m"):
        n = _rr_num(options.get(key))
        if n is not None:
            return n * 1000.0
    parsed = _rr_parse_true_mm(options.get("true_distance_text") or options.get("true_text"))
    return parsed


def _rr_slipway_offset_mm(options):
    if not isinstance(options, dict):
        return 0.0
    for key in ("slipway_offset_mm", "slipwayOffsetMm", "offset_mm", "offsetMm"):
        n = _rr_num(options.get(key))
        if n is not None:
            return n
    for key in ("slipway_offset_m", "slipwayOffsetM", "offset_m", "offsetM"):
        n = _rr_num(options.get(key))
        if n is not None:
            return n * 1000.0
    return 0.0


def _rr_session_by_id(session_id):
    res = _ddb_call("session_list", None, 5000)
    if not res.get("success"):
        return None
    sid = int(session_id)
    for item in res.get("sessions") or []:
        try:
            if int(item.get("id")) == sid:
                return item
        except Exception:
            pass
    return None


def _rr_row_success(row):
    value = row.get("success") if isinstance(row, dict) else None
    if value in (None, ""):
        return True
    return str(value).lower() not in ("0", "false", "fail", "failed")


def _rr_distance_mm(row):
    dist = _rr_num(row.get("distance_mm") if isinstance(row, dict) else None)
    if dist is None:
        dist = _rr_num(row.get("distance") if isinstance(row, dict) else None)
    if dist is None:
        dist = _rr_num(row.get("cal_dist_mm") if isinstance(row, dict) else None)
    if dist is None:
        return None
    if row.get("__table") == "debug_measures" and abs(dist) >= 1000000.0:
        return dist / 100.0
    return dist


def _rr_row_hit(row):
    if not _rr_row_success(row):
        return False
    status = str(row.get("status") or "").lower()
    if status == "miss" or row.get("hit") in (0, False, "0"):
        return False
    dist = _rr_distance_mm(row)
    if status == "hit" or row.get("hit") in (1, True, "1"):
        return dist is not None and dist > 0
    return dist is not None and dist > 0


def _rr_row_source(row):
    table = row.get("__table")
    if table == "fast_range_records":
        return "快测"
    if table == "debug_measures":
        return "旧波形"
    if row.get("source_tab") == "slipway" or row.get("record_type") == "slipway":
        return "滑台"
    if row.get("source_tab") == "forceStage100" or row.get("record_type") == "forceStage100":
        return "AAEE100"
    return "测距+波形"


def _rr_reflectance_label(value):
    if value is None or value == "":
        return "未标注"
    text = str(value).strip()
    if not text:
        return "未标注"
    if text.endswith("%"):
        text = text[:-1].strip()
    n = _rr_num(text)
    if n is not None:
        if abs(n - round(n)) < 1e-6:
            return f"{int(round(n))}%"
        return f"{n:.2f}".rstrip("0").rstrip(".") + "%"
    return text


def _rr_reflectance_sort_value(label):
    if label == "未标注":
        return 9999.0
    n = _rr_num(str(label).replace("%", ""))
    return n if n is not None else 9998.0


def _rr_load_rows(session_id, source, limit):
    sid = int(session_id)
    source = str(source or "all")
    rows = []

    def add_items(res, table):
        if not res.get("success"):
            raise RuntimeError(res.get("error") or f"{table} query failed")
        for item in res.get("items") or res.get("rows") or []:
            if isinstance(item, dict):
                row = dict(item)
                row["__table"] = table
                rows.append(row)

    if source in ("all", "range_snapshot", "slipway"):
        filters = {"session_id": sid}
        if source == "range_snapshot":
            filters["source_tab"] = "range_snapshot,forceStage,forceStage100"
        elif source == "slipway":
            filters["source_tab"] = "slipway"
        add_items(_ddb_call("query_range_snapshots", filters, limit, 0, False), "range_snapshots")
    if source in ("all", "fast_range"):
        add_items(_ddb_call("query_fast_range", {"session_id": sid}, limit, 0), "fast_range_records")
    if source in ("all", "legacy"):
        add_items(_ddb_call("query_measures", {"session_id": sid}, limit, 0, "id_desc", False), "debug_measures")

    rows.sort(key=lambda r: _rr_num(r.get("ts")) if _rr_num(r.get("ts")) is not None else 0.0)
    return rows


def _rr_auto_type(rows, session, requested_type, manual_true_mm):
    requested = str(requested_type or "auto")
    if requested != "auto":
        return requested
    name = str((session or {}).get("project_name") or "")
    for row in rows:
        if row.get("source_tab") == "slipway" or row.get("record_type") == "slipway" or _rr_num(row.get("actual_pos_mm")) is not None:
            return "slipway"
    if _rr_is_air_text(name):
        return "air"
    if manual_true_mm is not None or _rr_parse_true_mm(name) is not None:
        return "fixed"
    return "stability"


def _rr_tolerance_mm(true_mm):
    t = _rr_num(true_mm)
    if t is None:
        return None
    t = abs(t)
    if t == 0:
        return 1000.0
    return 1000.0 if t <= 400000.0 else t * 0.003


def _rr_std(values):
    vals = [float(v) for v in values if _rr_num(v) is not None]
    if len(vals) <= 1:
        return None
    mean = sum(vals) / len(vals)
    return math.sqrt(sum((v - mean) * (v - mean) for v in vals) / len(vals))


def _rr_row_true_mm(row, session, report_type, manual_true_mm, slipway_offset_mm=0.0):
    if report_type == "air":
        return 0.0
    actual = _rr_num(row.get("actual_pos_mm"))
    if actual is not None and actual >= 0:
        return actual + float(slipway_offset_mm or 0.0)
    target = _rr_num(row.get("target_mm"))
    if target is not None and target >= 0:
        return target
    if manual_true_mm is not None:
        return manual_true_mm
    note_true = _rr_parse_true_mm(" ".join(str(row.get(k) or "") for k in ("note", "user_tag")))
    if note_true is not None:
        return note_true
    return _rr_parse_true_mm((session or {}).get("project_name"))


def _rr_build_report(session_id, options=None, include_samples=True):
    options = dict(options or {})
    source = str(options.get("source") or "all")
    requested_type = str(options.get("type") or options.get("report_type") or "auto")
    try:
        limit = max(1, min(100000, int(options.get("limit") or 100000)))
    except Exception:
        limit = 100000
    session = _rr_session_by_id(session_id) or {"id": int(session_id), "project_name": ""}
    manual_true_mm = _rr_manual_true_mm(options)
    slipway_offset_mm = _rr_slipway_offset_mm(options)
    rows = _rr_load_rows(session_id, source, limit)
    report_type = _rr_auto_type(rows, session, requested_type, manual_true_mm)

    samples = []
    for idx, row in enumerate(rows, 1):
        hit = _rr_row_hit(row)
        dist = _rr_distance_mm(row)
        slipway_pos_mm = _rr_num(row.get("actual_pos_mm"))
        true_mm = _rr_row_true_mm(row, session, report_type, manual_true_mm, slipway_offset_mm)
        tol = _rr_tolerance_mm(true_mm)
        err = dist - true_mm if hit and dist is not None and true_mm is not None and true_mm > 0 else None
        if not _rr_row_success(row):
            verdict, reason = "fail", row.get("error_msg") or "采集失败"
        elif report_type == "air":
            verdict = "fail" if hit and (dist or 0) > 0 else "ok"
            reason = "对空乱显" if verdict == "fail" else "对空未命中"
        elif not hit:
            verdict, reason = "miss", "未命中"
        elif err is not None and tol is not None:
            verdict = "ok" if abs(err) <= tol else "fail"
            reason = "误差合格" if verdict == "ok" else "误差超限"
        else:
            verdict, reason = "fail", "缺少真实距离"
        samples.append({
            "index": idx,
            "id": row.get("id"),
            "table": row.get("__table"),
            "source": _rr_row_source(row),
            "ts": _rr_num(row.get("ts")),
            "hit": bool(hit),
            "status": "hit" if hit else "miss",
            "distanceMm": dist,
            "trueMm": true_mm,
            "slipwayPosMm": slipway_pos_mm,
            "slipwayOffsetMm": slipway_offset_mm if slipway_pos_mm is not None else 0.0,
            "toleranceMm": tol,
            "errorMm": err,
            "verdict": verdict,
            "reason": reason,
            "stage": _rr_num(row.get("stage")),
            "peak": _rr_num(row.get("peak_val") if row.get("peak_val") is not None else row.get("amplitude")),
            "noise": _rr_num(row.get("noise_max") if row.get("noise_max") is not None else row.get("baseline")),
            "acc": _rr_num(row.get("add_num_wave")),
            "freq": _rr_num(row.get("freq_raw")),
            "reflectance": _rr_reflectance_label(row.get("reflectance")),
            "apd": _rr_num(row.get("apd_vol")),
            "ld": _rr_num(row.get("ld_vol")),
            "note": row.get("note") or row.get("user_tag") or "",
        })

    groups_map = {}
    for item in samples:
        true_key = 0 if report_type == "air" else (round(item["trueMm"]) if item.get("trueMm") is not None else -1)
        ref_key = "对空" if report_type == "air" else item.get("reflectance") or "未标注"
        key = (true_key, ref_key)
        groups_map.setdefault(key, []).append(item)

    groups = []
    for (true_key, ref_key), items in groups_map.items():
        errs = [s["errorMm"] for s in items if s.get("errorMm") is not None]
        dists = [s["distanceMm"] for s in items if s.get("hit") and s.get("distanceMm") is not None]
        groups.append({
            "trueMm": float(true_key),
            "reflectance": ref_key,
            "count": len(items),
            "ok": sum(1 for s in items if s["verdict"] == "ok"),
            "miss": sum(1 for s in items if s["verdict"] == "miss"),
            "fail": sum(1 for s in items if s["verdict"] == "fail"),
            "hit": sum(1 for s in items if s.get("hit")),
            "meanMm": sum(dists) / len(dists) if dists else None,
            "mae": sum(abs(e) for e in errs) / len(errs) if errs else None,
            "maxAbs": max(abs(e) for e in errs) if errs else None,
            "range": (max(dists) - min(dists)) if dists else None,
            "std": _rr_std(dists),
            "tol": _rr_tolerance_mm(float(true_key)),
        })
    groups.sort(key=lambda g: (g["trueMm"], _rr_reflectance_sort_value(g.get("reflectance"))))

    total = len(samples)
    ok = sum(1 for s in samples if s["verdict"] == "ok")
    miss = sum(1 for s in samples if s["verdict"] == "miss")
    fail = sum(1 for s in samples if s["verdict"] == "fail")
    hits = sum(1 for s in samples if s.get("hit"))
    err_vals = [s["errorMm"] for s in samples if s.get("errorMm") is not None]
    dist_vals = [s["distanceMm"] for s in samples if s.get("hit") and s.get("distanceMm") is not None]
    report = {
        "session": session,
        "source": source,
        "requestedType": requested_type,
        "type": report_type,
        "manualTrueMm": manual_true_mm,
        "slipwayOffsetMm": slipway_offset_mm,
        "groups": groups,
        "total": total,
        "ok": ok,
        "miss": miss,
        "fail": fail,
        "hits": hits,
        "hitRate": hits / total if total else 0.0,
        "passRate": ok / total if total else 0.0,
        "randomRate": (fail / total if total else 0.0) if report_type == "air" else 0.0,
        "mae": sum(abs(e) for e in err_vals) / len(err_vals) if err_vals else None,
        "maxAbs": max(abs(e) for e in err_vals) if err_vals else None,
        "std": _rr_std(dist_vals),
        "range": (max(dist_vals) - min(dist_vals)) if dist_vals else None,
    }
    reflectances = sorted({s.get("reflectance") or "未标注" for s in samples}, key=_rr_reflectance_sort_value)
    report["reflectances"] = reflectances
    report["reflectanceCount"] = len(reflectances)
    report["summary"] = {
        "total": total,
        "ok": ok,
        "miss": miss,
        "fail": fail,
        "hits": hits,
        "pass_pct": round(report["passRate"] * 100.0, 3),
        "hit_pct": round(report["hitRate"] * 100.0, 3),
        "random_pct": round(report["randomRate"] * 100.0, 3),
        "mae_mm": report["mae"],
        "max_abs_mm": report["maxAbs"],
        "std_mm": report["std"],
        "range_mm": report["range"],
        "reflectance_count": report["reflectanceCount"],
        "reflectances": reflectances,
        "slipway_offset_mm": slipway_offset_mm,
    }
    if include_samples:
        report["samples"] = samples
    return report


def debug_db_range_report_generate(self, options=None):
    try:
        opts = dict(options or {})
        sid = int(opts.get("session_id"))
        include_samples = bool(opts.get("include_samples", True))
        report = _rr_build_report(sid, opts, include_samples=include_samples)
        return {"success": True, "report": report}
    except Exception as e:
        return {"success": False, "error": f"range report failed: {e}"}


def _rr_html_escape(value):
    import html
    return html.escape("" if value is None else str(value), quote=True)


def _rr_fmt(value, digits=1, fallback="--"):
    n = _rr_num(value)
    if n is None:
        return fallback
    return f"{n:.{digits}f}"


def _rr_chart_ticks(min_value, max_value, count=5):
    try:
        lo = float(min_value)
        hi = float(max_value)
        count = int(count)
    except Exception:
        return []
    if not math.isfinite(lo) or not math.isfinite(hi) or count <= 1:
        return []
    if lo == hi:
        return [lo]
    return [lo + (hi - lo) * i / (count - 1) for i in range(count)]


def _rr_render_reflectance_chart_html(label, rows):
    rows = [r for r in rows if _rr_num(r.get("trueMm")) is not None and _rr_num(r.get("trueMm")) > 0
            and _rr_num(r.get("errorMm")) is not None and _rr_num(r.get("toleranceMm")) is not None]
    if not rows:
        return ""
    w, h = 720, 220
    pad_l, pad_r, pad_t, pad_b = 50, 16, 12, 32
    xs = [float(r["trueMm"]) / 1000.0 for r in rows]
    ys = [float(r["errorMm"]) for r in rows]
    tols = [abs(float(r["toleranceMm"])) for r in rows]
    x_min, x_max = min(xs), max(xs)
    if x_min == x_max:
        x_min -= 0.5
        x_max += 0.5
    y_limit = max([1.0] + [abs(v) for v in ys] + tols) * 1.12

    def x_scale(x):
        return pad_l + (x - x_min) * (w - pad_l - pad_r) / (x_max - x_min)

    def y_scale(y):
        return pad_t + (y_limit - y) * (h - pad_t - pad_b) / (y_limit * 2.0)

    sorted_rows = sorted(rows, key=lambda r: float(r.get("trueMm") or 0))
    tol_path = " ".join(
        f"{'L' if i else 'M'}{x_scale(float(r['trueMm']) / 1000.0):.2f},{y_scale(abs(float(r['toleranceMm']))):.2f}"
        for i, r in enumerate(sorted_rows)
    )
    neg_tol_path = " ".join(
        f"{'L' if i else 'M'}{x_scale(float(r['trueMm']) / 1000.0):.2f},{y_scale(-abs(float(r['toleranceMm']))):.2f}"
        for i, r in enumerate(sorted_rows)
    )
    grid_parts = []
    for t in _rr_chart_ticks(x_min, x_max, 5):
        x = x_scale(t)
        x_digits = 0 if (x_max - x_min) > 20 else 1
        grid_parts.append(
            f'<line class="grid" x1="{x:.2f}" y1="{pad_t}" x2="{x:.2f}" y2="{h - pad_b}"></line>'
            f'<text x="{x:.2f}" y="{h - 10}" text-anchor="middle">{_rr_html_escape(_rr_fmt(t, x_digits))}</text>'
        )
    for t in _rr_chart_ticks(-y_limit, y_limit, 5):
        y = y_scale(t)
        grid_parts.append(
            f'<line class="grid" x1="{pad_l}" y1="{y:.2f}" x2="{w - pad_r}" y2="{y:.2f}"></line>'
            f'<text x="{pad_l - 8}" y="{y + 3:.2f}" text-anchor="end">{_rr_html_escape(_rr_fmt(t, 0))}</text>'
        )
    point_parts = []
    for r in rows:
        x = x_scale(float(r["trueMm"]) / 1000.0)
        y = y_scale(float(r["errorMm"]))
        verdict = str(r.get("verdict") or "")
        cls = "ok-point" if verdict == "ok" else ("miss-point" if verdict == "miss" else "fail-point")
        title = f"真实 {_rr_fmt(float(r['trueMm']) / 1000.0, 3)}m / 误差 {_rr_fmt(r.get('errorMm'), 1)}mm / {verdict}"
        point_parts.append(
            f'<circle class="{cls}" cx="{x:.2f}" cy="{y:.2f}" r="3.2" opacity="0.82"><title>{_rr_html_escape(title)}</title></circle>'
        )
    ok = sum(1 for r in rows if r.get("verdict") == "ok")
    fail = sum(1 for r in rows if r.get("verdict") == "fail")
    miss = sum(1 for r in rows if r.get("verdict") == "miss")
    x_axis_y = y_scale(0)
    return f"""
      <section class="chart-card">
        <div class="chart-head"><b>{_rr_html_escape(label)}</b><span>N {len(rows)} / OK {ok} / MISS {miss} / FAIL {fail}</span></div>
        <svg viewBox="0 0 {w} {h}" role="img" aria-label="{_rr_html_escape(label)} 误差图">
          {''.join(grid_parts)}
          <line class="axis" x1="{pad_l}" y1="{pad_t}" x2="{pad_l}" y2="{h - pad_b}"></line>
          <line class="axis" x1="{pad_l}" y1="{h - pad_b}" x2="{w - pad_r}" y2="{h - pad_b}"></line>
          <line class="zero" x1="{pad_l}" y1="{x_axis_y:.2f}" x2="{w - pad_r}" y2="{x_axis_y:.2f}"></line>
          <path class="tol" d="{tol_path}" fill="none"></path>
          <path class="tol" d="{neg_tol_path}" fill="none"></path>
          {''.join(point_parts)}
          <text x="{w - pad_r}" y="{pad_t + 10}" text-anchor="end">误差(mm)</text>
          <text x="{w - pad_r}" y="{h - 10}" text-anchor="end">真实距离(m)</text>
        </svg>
      </section>
    """


def _rr_render_report_html(report, csv_path=None):
    samples = report.get("samples") or []
    buckets = {}
    for item in samples:
        if _rr_num(item.get("trueMm")) is None or _rr_num(item.get("trueMm")) <= 0:
            continue
        if _rr_num(item.get("errorMm")) is None or _rr_num(item.get("toleranceMm")) is None:
            continue
        key = item.get("reflectance") or "未标注"
        buckets.setdefault(key, []).append(item)
    charts = "\n".join(
        _rr_render_reflectance_chart_html(label, buckets[label])
        for label in sorted(buckets.keys(), key=_rr_reflectance_sort_value)
    )
    if not charts:
        charts = '<div class="empty">当前报告没有可绘制的真实距离误差数据</div>'
    group_rows = "\n".join(
        "<tr>"
        f"<td>{_rr_html_escape('对空' if g.get('trueMm') == 0 and report.get('type') == 'air' else _rr_fmt((g.get('trueMm') or 0) / 1000.0, 3))}</td>"
        f"<td>{_rr_html_escape(g.get('reflectance') or '--')}</td>"
        f"<td>{int(g.get('count') or 0)}</td>"
        f"<td>{_rr_html_escape(_rr_fmt((g.get('ok') or 0) * 100.0 / (g.get('count') or 1), 1))}%</td>"
        f"<td>{int(g.get('hit') or 0)}</td><td>{int(g.get('miss') or 0)}</td><td>{int(g.get('fail') or 0)}</td>"
        f"<td>{_rr_html_escape(_rr_fmt((g.get('meanMm') or 0) / 1000.0, 3) if _rr_num(g.get('meanMm')) is not None else '--')}</td>"
        f"<td>{_rr_html_escape(_rr_fmt(g.get('mae'), 1))}</td>"
        f"<td>{_rr_html_escape(_rr_fmt(g.get('maxAbs'), 1))}</td>"
        f"<td>{_rr_html_escape(_rr_fmt(g.get('std'), 1))}</td>"
        f"<td>{_rr_html_escape(_rr_fmt(g.get('range'), 1))}</td>"
        f"<td>{_rr_html_escape(_rr_fmt(g.get('tol'), 1))}</td>"
        "</tr>"
        for g in (report.get("groups") or [])
    )
    sample_rows = "\n".join(
        "<tr>"
        f"<td>{int(s.get('index') or 0)}</td><td>{_rr_html_escape(s.get('source'))}</td>"
        f"<td>{_rr_html_escape(s.get('verdict'))}</td><td>{_rr_html_escape(s.get('reason'))}</td>"
        f"<td>{_rr_html_escape(s.get('reflectance') or '--')}</td>"
        f"<td>{_rr_html_escape(_rr_fmt(s.get('slipwayPosMm'), 1))}</td>"
        f"<td>{_rr_html_escape(_rr_fmt(s.get('slipwayOffsetMm'), 1))}</td>"
        f"<td>{_rr_html_escape(_rr_fmt((s.get('trueMm') or 0) / 1000.0, 3) if _rr_num(s.get('trueMm')) is not None else '--')}</td>"
        f"<td>{_rr_html_escape(_rr_fmt((s.get('distanceMm') or 0) / 1000.0, 3) if _rr_num(s.get('distanceMm')) is not None else '--')}</td>"
        f"<td>{_rr_html_escape(_rr_fmt(s.get('errorMm'), 1))}</td>"
        f"<td>{_rr_html_escape(_rr_fmt(s.get('toleranceMm'), 1))}</td>"
        f"<td>{_rr_html_escape(_rr_fmt(s.get('stage'), 0))}</td><td>{_rr_html_escape(_rr_fmt(s.get('acc'), 0))}</td>"
        f"<td>{_rr_html_escape(_rr_fmt(s.get('peak'), 0))}</td><td>{_rr_html_escape(_rr_fmt(s.get('noise'), 0))}</td>"
        "</tr>"
        for s in samples[:5000]
    )
    session = report.get("session") or {}
    title = f"测距报告 #{session.get('id', '')} {session.get('project_name', '')}"
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>{_rr_html_escape(title)}</title>
<style>
body {{ margin:0; padding:20px; background:#0b1220; color:#e5edf5; font-family:"Microsoft YaHei",Segoe UI,sans-serif; font-size:13px; }}
h1 {{ margin:0 0 10px; color:#34d399; font-size:22px; }}
.meta,.kpis,.chart-card,table {{ border:1px solid rgba(255,255,255,.12); background:rgba(255,255,255,.04); border-radius:6px; }}
.meta {{ padding:10px; margin-bottom:10px; color:rgba(229,237,245,.82); }}
.kpis {{ display:grid; grid-template-columns:repeat(5,minmax(120px,1fr)); gap:0; overflow:hidden; margin-bottom:12px; }}
.kpi {{ padding:10px; border-right:1px solid rgba(255,255,255,.08); }}
.kpi:last-child {{ border-right:0; }}
.kpi b {{ display:block; color:#34d399; font-size:18px; margin-top:4px; }}
.chart-list {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(420px,1fr)); gap:10px; margin-bottom:12px; }}
.chart-card {{ padding:10px; }}
.chart-head {{ display:flex; justify-content:space-between; gap:10px; color:#34d399; margin-bottom:6px; }}
.chart-head span {{ color:rgba(229,237,245,.65); font-size:12px; }}
svg {{ width:100%; height:220px; display:block; }}
svg text {{ fill:rgba(229,237,245,.72); font-size:10px; }}
.axis,.grid {{ stroke:rgba(255,255,255,.16); stroke-width:1; vector-effect:non-scaling-stroke; }}
.tol {{ stroke:rgba(255,210,74,.78); stroke-width:1.2; stroke-dasharray:5 4; vector-effect:non-scaling-stroke; }}
.zero {{ stroke:rgba(52,211,153,.72); stroke-width:1; vector-effect:non-scaling-stroke; }}
.ok-point {{ fill:#34d399; }} .fail-point {{ fill:#ff7d7d; }} .miss-point {{ fill:#ffd24a; }}
table {{ width:100%; border-collapse:collapse; margin-bottom:12px; overflow:hidden; }}
th,td {{ padding:6px 7px; border-bottom:1px solid rgba(255,255,255,.07); white-space:nowrap; text-align:left; }}
th {{ color:#34d399; background:rgba(0,0,0,.22); }}
.empty {{ padding:40px; border:1px dashed rgba(255,255,255,.2); color:rgba(229,237,245,.62); text-align:center; border-radius:6px; }}
</style>
</head>
<body>
<h1>{_rr_html_escape(title)}</h1>
<div class="meta">
类型: {_rr_html_escape(report.get('type'))} | 来源: {_rr_html_escape(report.get('source'))} |
样本: {int(report.get('total') or 0)} | CSV: {_rr_html_escape(csv_path or '')}<br>
滑台零点偏移: {_rr_html_escape(_rr_fmt(report.get('slipwayOffsetMm'), 1))} mm |
判定标准: <=400m +/-1m, >400m +/-0.3%d
</div>
<div class="kpis">
<div class="kpi">总样本<b>{int(report.get('total') or 0)}</b></div>
<div class="kpi">OK/MISS/FAIL<b>{int(report.get('ok') or 0)} / {int(report.get('miss') or 0)} / {int(report.get('fail') or 0)}</b></div>
<div class="kpi">合格率<b>{_rr_fmt((report.get('passRate') or 0) * 100.0, 1)}%</b></div>
<div class="kpi">MAE<b>{_rr_html_escape(_rr_fmt(report.get('mae'), 1))} mm</b></div>
<div class="kpi">Max<b>{_rr_html_escape(_rr_fmt(report.get('maxAbs'), 1))} mm</b></div>
</div>
<h2>按反射率图表</h2>
<div class="chart-list">{charts}</div>
<h2>按真实距离/反射率分组</h2>
<table><thead><tr><th>真实(m)</th><th>反射率</th><th>N</th><th>合格</th><th>命中</th><th>MISS</th><th>FAIL</th><th>均值(m)</th><th>MAE(mm)</th><th>Max(mm)</th><th>Std(mm)</th><th>极差(mm)</th><th>阈值(mm)</th></tr></thead><tbody>{group_rows}</tbody></table>
<h2>样本明细</h2>
<table><thead><tr><th>#</th><th>来源</th><th>结论</th><th>原因</th><th>反射率</th><th>滑台(mm)</th><th>偏移(mm)</th><th>真实(m)</th><th>测量(m)</th><th>误差(mm)</th><th>阈值(mm)</th><th>阶段</th><th>累加</th><th>峰值</th><th>噪声</th></tr></thead><tbody>{sample_rows}</tbody></table>
</body>
</html>"""


def debug_db_range_report_export_csv(self, options=None):
    try:
        import csv
        opts = dict(options or {})
        sid = int(opts.get("session_id"))
        report = _rr_build_report(sid, opts, include_samples=True)
        dbp = _ddb_call("db_path")
        base_dir = Path(dbp if isinstance(dbp, str) else dbp.get("path") or dbp.get("db_path") or "data/i2_debug.db").parent
        out_dir = base_dir / "exports" / "range_report"
        out_dir.mkdir(parents=True, exist_ok=True)
        filename = str(opts.get("filename") or "").strip()
        if not filename:
            filename = f"range_report_{sid}_{time.strftime('%Y%m%d_%H%M%S')}.csv"
        if not filename.lower().endswith(".csv"):
            filename += ".csv"
        out_path = out_dir / Path(filename).name
        html_path = out_path.with_suffix(".html")
        cols = ["index", "source", "verdict", "reason", "hit", "reflectance",
                "slipwayPosMm", "slipwayOffsetMm", "trueMm", "distanceMm", "errorMm",
                "toleranceMm", "stage", "acc", "peak", "noise", "apd", "ld", "id", "note"]
        with out_path.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            for item in report.get("samples") or []:
                w.writerow(item)
        html_path.write_text(_rr_render_report_html(report, csv_path=str(out_path)), encoding="utf-8")
        return {
            "success": True,
            "path": str(out_path),
            "csv_path": str(out_path),
            "html_path": str(html_path),
            "count": report.get("total", 0),
            "report": report.get("summary", {}),
        }
    except Exception as e:
        return {"success": False, "error": f"range report export failed: {e}"}


def debug_open_path(self, options=None):
    try:
        opts = options if isinstance(options, dict) else {"path": options}
        raw_path = str((opts or {}).get("path") or "").strip().strip('"')
        select = bool((opts or {}).get("select", True))
        if not raw_path:
            return {"success": False, "error": "path is empty"}
        if raw_path in ("exports", "i2_debug_exports", "data/exports/i2_debug"):
            try:
                from core import debug_db as _ddb_mod
                path = Path(getattr(_ddb_mod, "_EXPORT_DIR", Path("data/exports/i2_debug")))
                path.mkdir(parents=True, exist_ok=True)
            except Exception:
                path = Path("data/exports/i2_debug")
        else:
            path = Path(raw_path).expanduser()
        if not path.exists():
            return {"success": False, "error": f"path not found: {path}"}
        if path.is_file():
            if select:
                subprocess.Popen(["explorer.exe", "/select,", str(path)])
                opened = path.parent
            else:
                os.startfile(str(path.parent))
                opened = path.parent
        else:
            os.startfile(str(path))
            opened = path
        return {"success": True, "path": str(path), "opened": str(opened)}
    except Exception as e:
        return {"success": False, "error": f"open path failed: {e}"}


def debug_db_export_fast_range(self, session_id=None, filename=None, filters=None):
    sid = None if session_id in (None, "", 0) else int(session_id)
    return _ddb_call("export_fast_range_csv", sid, filename if filename else None, filters or None)


def debug_db_export_range_snapshots(self, session_id=None, filename=None, fmt="csv", filters=None):
    sid = None if session_id in (None, "", 0) else int(session_id)
    return _ddb_call("export_range_snapshots",
                     sid,
                     filename if filename else None,
                     str(fmt or "csv"),
                     filters or None)


def debug_db_export_session_package(self, session_ids, filename=None):
    return _ddb_call("export_session_package", session_ids or [], filename if filename else None)


def debug_db_stats(self):
    return _ddb_call("stats_overview")


def algo_dll_status(self):
    if _algo_dll_status_impl is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "algo dll runner unavailable"}
    return _algo_dll_status_impl()


def algo_dll_reload(self):
    if _algo_dll_reload_impl is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "algo dll runner unavailable"}
    return _algo_dll_reload_impl()


def algo_dll_build_i2(self, reload_after=True):
    if _algo_dll_build_i2_impl is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "algo dll runner unavailable"}
    build = _algo_dll_build_i2_impl()
    if build.get("success") and reload_after:
        build["reload"] = _algo_dll_reload_impl() if _algo_dll_reload_impl else None
        # build 成功后自动归档一份, 不丢失任何一版
        if _algo_archive_save_current_impl is not None:
            try:
                build["archive"] = _algo_archive_save_current_impl(label="", note="auto-on-build", auto=True)
            except Exception as exc:
                build["archive"] = {"success": False, "error": str(exc)}
    return build


def algo_archive_list(self):
    if _algo_archive_list_impl is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "algo dll runner unavailable"}
    return _algo_archive_list_impl()


def algo_archive_save_current(self, label="", note=""):
    if _algo_archive_save_current_impl is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "algo dll runner unavailable"}
    return _algo_archive_save_current_impl(label=label or "", note=note or "", auto=False)


def algo_archive_activate(self, archive_id):
    if _algo_archive_activate_impl is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "algo dll runner unavailable"}
    if not archive_id:
        return {"success": False, "error": "archive_id 不能为空"}
    return _algo_archive_activate_impl(str(archive_id))


def algo_archive_restore_working(self):
    if _algo_archive_restore_working_impl is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "algo dll runner unavailable"}
    return _algo_archive_restore_working_impl()


def algo_archive_delete(self, archive_id):
    if _algo_archive_delete_impl is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "algo dll runner unavailable"}
    if not archive_id:
        return {"success": False, "error": "archive_id 不能为空"}
    return _algo_archive_delete_impl(str(archive_id))


def algo_archive_update_meta(self, archive_id, label=None, note=None, pinned=None):
    if _algo_archive_update_meta_impl is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "algo dll runner unavailable"}
    if not archive_id:
        return {"success": False, "error": "archive_id 不能为空"}
    return _algo_archive_update_meta_impl(str(archive_id), label=label, note=note, pinned=pinned)


def algo_archive_export(self, archive_id, dest_dir=None, include_dll=True):
    if _algo_archive_export_impl is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "algo dll runner unavailable"}
    if not archive_id:
        return {"success": False, "error": "archive_id 不能为空"}
    return _algo_archive_export_impl(str(archive_id), dest_dir=dest_dir or None, include_dll=bool(include_dll))


def algo_archive_open_dir(self, archive_id=None):
    if _algo_archive_open_dir_impl is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "algo dll runner unavailable"}
    return _algo_archive_open_dir_impl(archive_id=str(archive_id) if archive_id else None)


def algo_archive_diff(self, left, right, file_filter=None, context=3):
    if _algo_archive_diff_impl is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "algo dll runner unavailable"}
    if not left or not right:
        return {"success": False, "error": "需要 left/right 两个版本 id (或 'current')"}
    return _algo_archive_diff_impl(str(left), str(right), file_filter=file_filter, context=int(context or 3))


# ---------------------------------------------------------------------------
# 算法迭代台 RPC
# ---------------------------------------------------------------------------
try:
    from core.algo_iter import (
        testset_list as _algo_iter_testset_list,
        testset_get as _algo_iter_testset_get,
        testset_save as _algo_iter_testset_save,
        testset_delete as _algo_iter_testset_delete,
        regression_list as _algo_iter_regression_list,
        regression_get as _algo_iter_regression_get,
        regression_run as _algo_iter_regression_run,
        regression_start as _algo_iter_regression_start,
        regression_status as _algo_iter_regression_status,
        regression_delete as _algo_iter_regression_delete,
        regression_ai_payload as _algo_iter_ai_payload,
    )
    _ALGO_ITER_IMPORT_ERROR = ""
except Exception as exc:
    _algo_iter_testset_list = None
    _algo_iter_testset_get = None
    _algo_iter_testset_save = None
    _algo_iter_testset_delete = None
    _algo_iter_regression_list = None
    _algo_iter_regression_get = None
    _algo_iter_regression_run = None
    _algo_iter_regression_start = None
    _algo_iter_regression_status = None
    _algo_iter_regression_delete = None
    _algo_iter_ai_payload = None
    _ALGO_ITER_IMPORT_ERROR = f"algo_iter import failed: {exc}"


# Algo Train (auto-tuning pipeline)
try:
    from core.algo_train import (
        pool_list as _algo_train_pool_list,
        pool_get as _algo_train_pool_get,
        pool_save as _algo_train_pool_save,
        pool_delete as _algo_train_pool_delete,
        pool_validate as _algo_train_pool_validate,
        suggest_default_pool as _algo_train_suggest_default,
        build_pool_from_session_ids as _algo_train_build_pool_from_ids,
        train_start as _algo_train_start,
        train_status as _algo_train_status,
        train_oneshot as _algo_train_oneshot,
    )
    _ALGO_TRAIN_IMPORT_ERROR = ""
except Exception as exc:
    _algo_train_pool_list = None
    _algo_train_pool_get = None
    _algo_train_pool_save = None
    _algo_train_pool_delete = None
    _algo_train_pool_validate = None
    _algo_train_suggest_default = None
    _algo_train_build_pool_from_ids = None
    _algo_train_start = None
    _algo_train_status = None
    _algo_train_oneshot = None
    _ALGO_TRAIN_IMPORT_ERROR = f"algo_train import failed: {exc}"


def _algo_train_check():
    if _algo_train_start is None:
        return {"success": False, "error": _ALGO_TRAIN_IMPORT_ERROR or "algo train unavailable"}
    return None


def algo_train_pool_list(self):
    err = _algo_train_check()
    if err: return err
    return _algo_train_pool_list()


def algo_train_pool_get(self, pool_id):
    err = _algo_train_check()
    if err: return err
    return _algo_train_pool_get(str(pool_id or ""))


def algo_train_pool_save(self, pool_id, pool):
    err = _algo_train_check()
    if err: return err
    return _algo_train_pool_save(str(pool_id or ""), pool or {})


def algo_train_pool_delete(self, pool_id):
    err = _algo_train_check()
    if err: return err
    return _algo_train_pool_delete(str(pool_id or ""))


def algo_train_pool_validate(self, pool):
    err = _algo_train_check()
    if err: return err
    return _algo_train_pool_validate(pool or {})


def algo_train_suggest_default(self):
    err = _algo_train_check()
    if err: return err
    return _algo_train_suggest_default()


def algo_train_pool_build(self, session_ids=None, pool_name="", trials_per_session=200):
    """按 session_ids 列表从 i2_debug.db 构造 pool. 训练台 UI 选 session 时用."""
    err = _algo_train_check()
    if err: return err
    if _algo_train_build_pool_from_ids is None:
        return {"success": False, "error": "build_pool_from_session_ids 不可用"}
    return _algo_train_build_pool_from_ids(
        list(session_ids or []),
        str(pool_name or ""),
        int(trials_per_session or 200),
    )


def algo_train_start(self, pool_id, label=""):
    err = _algo_train_check()
    if err: return err
    return _algo_train_start(str(pool_id or ""), str(label or ""))


def algo_train_status(self, task_id, since=0):
    err = _algo_train_check()
    if err: return err
    return _algo_train_status(str(task_id or ""), since=int(since or 0))


def algo_train_oneshot(self, session_ids=None, pool_id="", label="", trials_per_session=200):
    """一键算法迭代闭环.

    自动: 智能分类挑数据 -> 5 槽建池 -> save -> train_start (异步) -> 训练完自动跑 i2 验证回归.
    返回 task_id, 前端用 algo_train_status 轮询日志和进度.

    args:
        session_ids: 选用的 session id 列表; 不传则用 suggest_default_pool 全集.
        pool_id:     可空, 默认时间戳.
        label:       可空, 默认 oneshot-时间戳.
        trials_per_session: 每 session 多少 trial (默认 200).

    returns:
        {success, task_id, pool_id, pool, pool_validate, message}
    """
    err = _algo_train_check()
    if err: return err
    if _algo_train_oneshot is None:
        return {"success": False, "error": "train_oneshot 不可用"}
    ids = None
    if session_ids:
        try:
            ids = [int(x) for x in session_ids if str(x).strip()]
        except Exception:
            ids = None
    return _algo_train_oneshot(
        session_ids=ids,
        pool_id=str(pool_id or ""),
        label=str(label or ""),
        trials_per_session=int(trials_per_session or 200),
    )


def _algo_iter_check():
    if _algo_iter_testset_list is None:
        return {"success": False, "error": _ALGO_ITER_IMPORT_ERROR or "algo iter unavailable"}
    return None


def algo_iter_testset_list(self):
    err = _algo_iter_check()
    if err: return err
    return _algo_iter_testset_list()


def algo_iter_testset_get(self, testset_id):
    err = _algo_iter_check()
    if err: return err
    return _algo_iter_testset_get(str(testset_id or ""))


def algo_iter_testset_save(self, testset):
    err = _algo_iter_check()
    if err: return err
    return _algo_iter_testset_save(testset or {})


def algo_iter_testset_delete(self, testset_id):
    err = _algo_iter_check()
    if err: return err
    return _algo_iter_testset_delete(str(testset_id or ""))


def algo_iter_regression_list(self):
    err = _algo_iter_check()
    if err: return err
    return _algo_iter_regression_list()


def algo_iter_regression_run(self, testset_id, note=""):
    err = _algo_iter_check()
    if err: return err
    if not testset_id:
        return {"success": False, "error": "testset_id 不能为空"}
    return _algo_iter_regression_run(str(testset_id), note=str(note or ""))


def algo_iter_regression_start(self, testset_id, note=""):
    err = _algo_iter_check()
    if err: return err
    if not testset_id:
        return {"success": False, "error": "testset_id 不能为空"}
    return _algo_iter_regression_start(str(testset_id), note=str(note or ""))


def algo_iter_regression_status(self, run_id, since=0):
    err = _algo_iter_check()
    if err: return err
    return _algo_iter_regression_status(str(run_id or ""), since=int(since or 0))


def algo_iter_regression_get(self, run_id):
    err = _algo_iter_check()
    if err: return err
    return _algo_iter_regression_get(str(run_id or ""))


def algo_iter_regression_delete(self, run_id):
    err = _algo_iter_check()
    if err: return err
    return _algo_iter_regression_delete(str(run_id or ""))


def algo_iter_ai_payload(self, run_id, max_per_class=8):
    err = _algo_iter_check()
    if err: return err
    return _algo_iter_ai_payload(str(run_id or ""), max_per_class=int(max_per_class or 8))


def _broadcast_trace_and_measure(result: dict, source: str = "debug_db_replay") -> Dict[str, Any]:
    payload = dict(result or {})
    try:
        from ws_bus import ws_broadcast
        trace_frame = _build_i2_algo_trace(payload, source=source)
        ws_broadcast(
            "weiying_i2_measure",
            {
                "ts": time.time(),
                "source": source,
                "result": dict(payload),
            },
        )
        ws_broadcast(
            "algo_trace_frame",
            {
                "ts": time.time(),
                "source": source,
                "trace": trace_frame,
                "result": dict(payload),
            },
        )
        return {"success": True, "trace": trace_frame}
    except Exception as e:
        return {"success": False, "error": str(e)}


def _strip_i2_wave_meta_words(values, freq_raw=None, add_num_wave=None):
    if not isinstance(values, list) or len(values) <= 2:
        return values
    try:
        freq = int(freq_raw or 0)
        add = int(add_num_wave or 0)
    except Exception:
        return values
    if freq > 0 and add > 0 and values[0] == freq and values[1] == add:
        return values[2:]
    return values


def _wave_b64_to_u16_list(wave_b64, freq_raw=None, add_num_wave=None):
    if not wave_b64:
        return []
    raw = base64.b64decode(str(wave_b64))
    n = len(raw) // 2
    if n <= 0:
        return []
    values = list(struct.unpack(f">{n}H", raw[: n * 2]))
    return _strip_i2_wave_meta_words(values, freq_raw, add_num_wave)


def _u16_list_to_wave_b64(values):
    raw = b"".join(struct.pack(">H", max(0, min(65535, int(round(v))))) for v in values)
    return base64.b64encode(raw).decode("ascii")


def _gaussian_kernel(sigma, radius=None):
    sigma = float(sigma)
    if sigma <= 0:
        return [1.0]
    if radius is None:
        radius = max(1, int(round(sigma * 3.0)))
    kernel = [math.exp(-(x * x) / (2.0 * sigma * sigma)) for x in range(-radius, radius + 1)]
    s = sum(kernel) or 1.0
    return [v / s for v in kernel]


def _conv_same(values, kernel):
    if not values:
        return []
    radius = len(kernel) // 2
    n = len(values)
    out = []
    for i in range(n):
        acc = 0.0
        for j, kv in enumerate(kernel):
            idx = i + j - radius
            if idx < 0:
                idx = 0
            elif idx >= n:
                idx = n - 1
            acc += float(values[idx]) * float(kv)
        out.append(acc)
    return out


def _apply_accum_filter(values, filter_mode="raw", sigma=1.0):
    mode = str(filter_mode or "raw").strip().lower()
    if mode in ("", "raw", "off", "none"):
        return [int(v) for v in values], {"filter_mode": "raw", "filter_sigma": 0.0}
    if mode in ("gauss", "gaussian", "gauss_light"):
        filtered = _conv_same(values, _gaussian_kernel(float(sigma or 1.0)))
        return filtered, {"filter_mode": "gaussian", "filter_sigma": float(sigma or 1.0)}
    raise ValueError(f"unsupported filter_mode: {filter_mode}")


def debug_db_replay_accum(self, measure_ids, broadcast=True, filter_mode="raw", filter_sigma=1.0):
    if run_i2_wave_replay_dll is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "i2 replay dll unavailable"}
    if not isinstance(measure_ids, (list, tuple)):
        return {"success": False, "error": "measure_ids must be a list"}
    ids = []
    for v in measure_ids:
        try:
            ids.append(int(v))
        except Exception:
            pass
    seen = set()
    ids = [x for x in ids if x > 0 and not (x in seen or seen.add(x))]
    if not ids:
        return {"success": False, "error": "no valid measure_ids"}

    rows = []
    for mid in ids:
        row = _ddb_call("get_measure", mid, True)
        if not row.get("success"):
            return {"success": False, "error": f"get_measure failed for {mid}: {row.get('error', 'unknown')}"}
        item = row.get("item") or {}
        if not item.get("wave_b64"):
            return {"success": False, "error": f"measure {mid} missing wave_b64"}
        rows.append(item)

    decoded = []
    max_len = 0
    for item in rows:
        wave = _wave_b64_to_u16_list(item.get("wave_b64"), item.get("freq_raw"), item.get("add_num_wave"))
        if not wave:
            return {"success": False, "error": f"measure {item.get('id')} decoded empty wave"}
        decoded.append((item, wave))
        if len(wave) > max_len:
            max_len = len(wave)

    summed = [0] * max_len
    for _, wave in decoded:
        for i, v in enumerate(wave):
            summed[i] += int(v)
    try:
        filtered, filter_meta = _apply_accum_filter(summed, filter_mode=filter_mode, sigma=filter_sigma)
    except Exception as exc:
        return {"success": False, "error": str(exc)}

    last = rows[-1]
    total_add = 0
    total_seg = 0
    valid_add = True
    valid_seg = True
    for item in rows:
        try:
            total_add += int(item.get("add_num_wave"))
        except Exception:
            valid_add = False
        try:
            total_seg += int(item.get("actual_seg_count"))
        except Exception:
            valid_seg = False
    result = dict(last)
    result["db_id"] = last.get("id")
    result["distance"] = last.get("distance_mm")
    result["measure_type"] = "history_replay_accum"
    result["_trace_replay_only"] = True
    result["wave_b64"] = _u16_list_to_wave_b64(filtered)
    result["wave_count"] = int(max_len)
    result["accumulated_measure_ids"] = ids
    result["accumulated_count"] = len(rows)
    result["actual_seg_count"] = total_seg if valid_seg else len(rows)
    result["add_num_wave"] = total_add if valid_add else None
    result["accum_filter_mode"] = filter_meta.get("filter_mode")
    result["accum_filter_sigma"] = filter_meta.get("filter_sigma")

    trace_frame = _build_i2_algo_trace(result, source="debug_db_replay_accum")
    if not isinstance(broadcast, bool):
        broadcast = str(broadcast).strip().lower() not in ("0", "false", "no", "off")
    if broadcast:
        try:
            from ws_bus import ws_broadcast
            ws_broadcast(
                "algo_trace_frame",
                {
                    "ts": time.time(),
                    "source": "debug_db_replay_accum",
                    "trace": trace_frame,
                    "result": dict(result),
                },
            )
        except Exception:
            pass
    return {
        "success": True,
        "trace": trace_frame,
        "result": result,
        "accumulation": {
            "measure_ids": ids,
            "count": len(rows),
            "filter_mode": filter_meta.get("filter_mode"),
            "filter_sigma": filter_meta.get("filter_sigma"),
        },
    }


def debug_db_replay(self, measure_id, include_wave=True, broadcast=True):
    try:
        mid = int(measure_id)
    except Exception:
        return {"success": False, "error": "invalid measure_id"}
    row = _ddb_call("get_measure", mid, bool(include_wave))
    if not row.get("success"):
        return row
    result = row.get("item") or row.get("row") or {}
    if not isinstance(result, dict):
        return {"success": False, "error": "measure row missing"}
    result.setdefault("db_id", result.get("id"))
    result.setdefault("distance", result.get("distance_mm"))
    result.setdefault("measure_type", "history_replay")
    result["_trace_replay_only"] = True
    trace_frame = _build_i2_algo_trace(result, source="debug_db_replay")
    if not isinstance(broadcast, bool):
        broadcast = str(broadcast).strip().lower() not in ("0", "false", "no", "off")
    try:
        from ws_bus import ws_broadcast

        if broadcast:
            ws_broadcast(
                "algo_trace_frame",
                {
                    "ts": time.time(),
                    "source": "debug_db_replay",
                    "trace": trace_frame,
                    "result": dict(result),
                },
            )
    except Exception:
        pass
    return {"success": True, "trace": trace_frame, "result": result}


def debug_db_replay_recent(self, limit=10, session_id=None, anomaly=None):
    try:
        lim = max(1, min(200, int(limit)))
    except Exception:
        lim = 10
    filters = {}
    if session_id not in (None, "", 0):
        try:
            filters["session_id"] = int(session_id)
        except Exception:
            pass
    if anomaly not in (None, ""):
        filters["anomaly"] = str(anomaly)
    rows_r = _ddb_call("query_measures", filters, lim, 0, "id_desc", True)
    if not rows_r.get("success"):
        return rows_r
    rows = rows_r.get("rows") or []
    sent = 0
    last_trace = None
    for row in reversed(rows):
        if not isinstance(row, dict):
            continue
        row.setdefault("db_id", row.get("id"))
        row.setdefault("distance", row.get("distance_mm"))
        row.setdefault("measure_type", "history_replay")
        br = _broadcast_trace_and_measure(row, source="debug_db_replay_recent")
        if br.get("success"):
            sent += 1
            last_trace = br.get("trace")
    return {"success": True, "sent": sent, "trace": last_trace}


# ---------------------------------------------------------------------------
# i2 算法验证台 RPC
# 用已有 debug_db + i2_wave_replay.dll 做批量滑窗/随机起点验证。
# ---------------------------------------------------------------------------

def _i2_validation_pct(num, den):
    return round((100.0 * float(num) / float(den)), 1) if den else 0.0


def _i2_validation_median(values):
    vals = []
    for value in values or []:
        try:
            if value is not None and value != "":
                vals.append(float(value))
        except Exception:
            pass
    return round(float(statistics.median(vals)), 2) if vals else None


def _i2_validation_mad(values, med=None):
    vals = [float(v) for v in (values or [])]
    if not vals:
        return 0.0
    if med is None:
        med = statistics.median(vals)
    return float(statistics.median([abs(v - med) for v in vals]))


def _i2_validation_scene(row_or_session):
    text = " ".join(
        str((row_or_session or {}).get(k) or "")
        for k in ("project_name", "name", "note", "scene", "session_name")
    )
    return text.strip() or f"session-{(row_or_session or {}).get('session_id') or (row_or_session or {}).get('id') or '--'}"


def _i2_validation_expected(scene_text):
    text = str(scene_text or "").lower()
    if (
        "对空" in text
        or "空测" in text
        or "倒扣" in text
        or "遮挡" in text
        or "无目标" in text
        or "air" in text
        or "no_target" in text
        or "notarget" in text
        or "cover" in text
        or "blank" in text
    ):
        return "reject"
    return "accept"


def _i2_validation_expected_peak(scene_text):
    text = str(scene_text or "").lower()
    if (
        "对空" in text
        or "空测" in text
        or "倒扣" in text
        or "遮挡" in text
        or "无目标" in text
        or "air" in text
        or "no_target" in text
        or "notarget" in text
        or "cover" in text
        or "blank" in text
    ):
        return None
    if "1250" in text or "1255" in text or "1256" in text:
        return 584
    if "1400" in text:
        return 653
    if "570" in text:
        return 264
    if "170" in text:
        return 78
    return None


def _i2_validation_target_peak_from_mm(target_mm):
    try:
        mm = float(target_mm)
    except Exception:
        return None
    if not math.isfinite(mm) or mm <= 0:
        return None
    known = (
        (170000.0, 78, 20000.0),
        (570000.0, 264, 30000.0),
        (1250000.0, 584, 30000.0),
        (1256000.0, 584, 30000.0),
        (1400000.0, 653, 40000.0),
    )
    for center_mm, peak_idx, half_mm in known:
        if abs(mm - center_mm) <= half_mm:
            return peak_idx
    # Existing i2 datasets align around 2.14 m per sample bin:
    # 1256 m -> ~584, 1400 m -> ~653, 570 m -> ~264, 170 m -> ~78.
    peak = int(round(mm / 2140.0))
    if peak < 0 or peak > 1599:
        return None
    return peak


def _i2_validation_label_for_session(session_id, scene_text=None):
    try:
        cls_res = _ddb_call("session_classify", int(session_id))
    except Exception:
        cls_res = None
    if not cls_res or not cls_res.get("success"):
        return {
            "category": "unknown",
            "trial_mode": "auto",
            "expected": _i2_validation_expected(scene_text or ""),
            "target_mm": None,
            "from_user": False,
        }
    final = dict(cls_res.get("final_label") or {})
    final.setdefault("category", "unknown")
    final.setdefault("trial_mode", "auto")
    final.setdefault("expected", _i2_validation_expected(scene_text or ""))
    final.setdefault("target_mm", None)
    return final


def _i2_validation_label_tag(label):
    label = label or {}
    parts = []
    cat = str(label.get("category") or "").strip()
    mode = str(label.get("trial_mode") or "").strip()
    exp = str(label.get("expected") or "").strip()
    target = label.get("target_mm")
    if cat and cat != "unknown":
        parts.append(cat)
    if exp in ("accept", "reject", "mixed"):
        parts.append(exp)
    if mode and mode != "auto":
        parts.append(mode)
    try:
        if target not in (None, ""):
            parts.append(f"{int(float(target))}mm")
    except Exception:
        pass
    return " / ".join(parts)


def _i2_validation_apply_label(scene_text, label):
    label = label or {}
    expected = _i2_validation_expected(scene_text)
    expected_peak = _i2_validation_expected_peak(scene_text)
    single_shot_mode = _i2_validation_single_shot_mode(scene_text)
    target_mm = label.get("target_mm")
    fl_exp = str(label.get("expected") or "").strip().lower()
    fl_mode = str(label.get("trial_mode") or "").strip().lower()
    if fl_exp in ("accept", "reject"):
        expected = fl_exp
    peak_from_mm = _i2_validation_target_peak_from_mm(target_mm)
    if peak_from_mm is not None:
        expected_peak = peak_from_mm
    if expected == "reject":
        expected_peak = None
    if fl_mode == "single_shot":
        single_shot_mode = True
    elif fl_mode in ("accum_mixed", "accum_sweep", "accum", "force100"):
        single_shot_mode = False
    tag = _i2_validation_label_tag(label)
    if tag:
        scene_text = f"[{tag}] {scene_text}"
    return scene_text, expected, expected_peak, single_shot_mode


def _i2_validation_freq_cap_from_rows(rows, requested_max_accum):
    try:
        cap = max(1, min(200, int(requested_max_accum)))
    except Exception:
        cap = 14
    freqs = []
    for row in rows or []:
        freq = _cmp_first_num(row.get("freq_raw"), row.get("tx_freq"), row.get("freq"))
        if freq is not None and freq > 0:
            freqs.append(int(round(freq)))
    if not freqs:
        return cap, None
    try:
        freq_raw = int(round(statistics.median(freqs)))
    except Exception:
        freq_raw = freqs[0]
    if 1800 <= freq_raw <= 2400:
        return min(cap, 10), freq_raw
    if 2600 <= freq_raw <= 3600:
        return min(cap, 14), freq_raw
    return cap, freq_raw


def _i2_validation_single_shot_mode(scene_text):
    text = str(scene_text or "").lower()
    if (
        "100" in text
        or "100次" in text
        or "100采集" in text
        or "100-acc" in text
        or "force-stage regression" in text
        or "one 100" in text
    ):
        return False
    # 跟训练侧 _classify_session 对齐: slipway / 滑台 / S2 scan 是步进 sweep 数据,
    # 每个 row 是不同距离的目标, 必须 single-shot 评估, 不能累加.
    if (
        "slipway" in text
        or "滑台" in text
        or ("s2" in text and "scan" in text)
    ):
        return True
    return (
        "全测" in text
        or "现场" in text
        or "final" in text
        or "snapshot" in text
        or "倒扣" in text
        or "遮挡" in text
        or "无目标" in text
        or "cover" in text
        or "blank" in text
        or "no_target" in text
        or "notarget" in text
    )


def _i2_validation_source_table(source_table):
    text = str(source_table or "").strip().lower()
    if text in ("rs", "range", "snapshot", "range_snapshot", "range_snapshots"):
        return "range_snapshots"
    return "debug_measures"


def _i2_validation_measure_ref(source_table, mid):
    source = _i2_validation_source_table(source_table)
    prefix = "rs" if source == "range_snapshots" else "dm"
    return f"{prefix}:{int(mid)}"


def _i2_validation_row_ref(row):
    row = row or {}
    try:
        mid = int(row.get("id") or row.get("db_id") or 0)
    except Exception:
        mid = 0
    if mid <= 0:
        return ""
    return _i2_validation_measure_ref(row.get("__i2_source_table"), mid)


def _i2_validation_parse_measure_ref(value):
    text = str(value or "").strip()
    if not text:
        raise ValueError("empty measure ref")
    explicit = False
    source = "debug_measures"
    raw = text
    if ":" in text:
        prefix, raw = text.split(":", 1)
        source = _i2_validation_source_table(prefix)
        explicit = True
    mid = int(str(raw).strip())
    if mid <= 0:
        raise ValueError("invalid measure id")
    return source, mid, explicit


def _i2_validation_normalize_row(row, source_table="debug_measures"):
    item = dict(row or {})
    source = _i2_validation_source_table(source_table)
    item["__i2_source_table"] = source
    ref = _i2_validation_row_ref(item)
    if ref:
        item["__i2_measure_ref"] = ref
    if item.get("db_id") in (None, ""):
        item["db_id"] = item.get("id")
    if source == "range_snapshots":
        if item.get("peak_index") in (None, ""):
            item["peak_index"] = item.get("peak_pos")
        if item.get("peak_pos") in (None, ""):
            item["peak_pos"] = item.get("peak_index")
        if item.get("uncal_dist_mm") in (None, ""):
            item["uncal_dist_mm"] = item.get("uncal_distance_mm")
        if item.get("amplitude") in (None, ""):
            item["amplitude"] = item.get("peak_val")
        if item.get("signal_norm100") in (None, ""):
            item["signal_norm100"] = item.get("peak_val")
        if item.get("baseline") in (None, ""):
            item["baseline"] = item.get("noise_max")
        if item.get("time_ms") in (None, ""):
            item["time_ms"] = item.get("host_roundtrip_ms") or item.get("elapsed_ms")
    else:
        if item.get("peak_pos") in (None, ""):
            item["peak_pos"] = item.get("peak_index")
    return item


def _i2_validation_row_sort_key(row):
    ts = _cmp_num((row or {}).get("ts"))
    if ts is None:
        ts = 0.0
    try:
        mid = int((row or {}).get("id") or 0)
    except Exception:
        mid = 0
    source_order = 1 if (row or {}).get("__i2_source_table") == "range_snapshots" else 0
    return (float(ts), int(source_order), int(mid))


def _i2_validation_fetch_measure_ref(value):
    source, mid, explicit = _i2_validation_parse_measure_ref(value)
    sources = [source]
    if not explicit:
        other = "range_snapshots" if source == "debug_measures" else "debug_measures"
        sources.append(other)
    last_error = ""
    for table in sources:
        fn_name = "get_range_snapshot" if table == "range_snapshots" else "get_measure"
        row_r = _ddb_call(fn_name, mid, True)
        if row_r.get("success"):
            item = dict(row_r.get("item") or row_r.get("row") or {})
            return _i2_validation_normalize_row(item, table)
        last_error = row_r.get("error") or "unknown"
    raise RuntimeError(last_error or "not found")


def _i2_validation_wave_diag(wave, expected_peak=None):
    vals = [int(v) for v in (wave or [])]
    if not vals:
        return {
            "base": 0,
            "noise_mad": 0,
            "global_peak_bin": 0,
            "global_peak_val": 0,
            "global_peak_z": 0,
            "target_peak_bin": None,
            "target_peak_val": None,
            "target_peak_z": None,
            "target_peak_rank": None,
            "target_signal_exists": False,
        }
    noise = []
    for idx, value in enumerate(vals):
        if expected_peak is not None and abs(idx - int(expected_peak)) <= 25:
            continue
        noise.append(value)
    if len(noise) < 64:
        noise = vals[:]
    base = float(statistics.median(noise))
    noise_mad = _i2_validation_mad(noise, base)
    sigma = max(1.0, 1.4826 * noise_mad)
    peak_val = max(vals)
    peak_bin = vals.index(peak_val)
    diag = {
        "base": round(base, 1),
        "noise_mad": round(noise_mad, 1),
        "global_peak_bin": int(peak_bin),
        "global_peak_val": int(peak_val),
        "global_peak_z": round((float(peak_val) - base) / sigma, 2),
        "target_peak_bin": None,
        "target_peak_val": None,
        "target_peak_z": None,
        "target_peak_rank": None,
        "target_signal_exists": False,
    }
    if expected_peak is not None:
        ep = int(expected_peak)
        lo = max(0, ep - 8)
        hi = min(len(vals), ep + 9)
        local = vals[lo:hi]
        if local:
            target_val = max(local)
            target_bin = lo + local.index(target_val)
            rank = 1 + sum(1 for v in vals if v > target_val)
            target_z = (float(target_val) - base) / sigma
            diag.update({
                "target_peak_bin": int(target_bin),
                "target_peak_val": int(target_val),
                "target_peak_z": round(target_z, 2),
                "target_peak_rank": int(rank),
                "target_signal_exists": bool(target_z >= 5.0 and abs(target_bin - ep) <= 8),
            })
    return diag


def _i2_validation_filter_mode(filter_mode=0):
    try:
        mode = int(filter_mode)
    except Exception:
        mode = 0
    if mode not in (0, 1, 2, 3):
        mode = 0
    return mode


def _i2_validation_algo_meta(filter_mode=0):
    status = {}
    if _algo_dll_status_impl is not None:
        try:
            status = _algo_dll_status_impl() or {}
        except Exception:
            status = {}
    return {
        "algo_name": "i2_wave_replay.dll",
        "algo_version": status.get("i2_version") or "",
        "algo_summary": status.get("i2_summary") or "",
        "algo_build_stamp": status.get("i2_build_stamp") or "",
        "algo_abi_version": status.get("i2_abi_version") or 0,
        "algo_filter_mode": _i2_validation_filter_mode(filter_mode),
    }


def _i2_validation_runtime_context(row=None):
    row = row or {}
    stage = _cmp_first_num(row.get("stage"), row.get("measure_stage"), row.get("out_stage"))
    freq_raw = _cmp_first_num(row.get("freq_raw"), row.get("tx_freq"), row.get("freq"))
    if stage is None:
        stage = 0
    else:
        stage = int(stage)
        if stage < 0:
            stage = 0
        elif stage > 2:
            stage = 2
    if freq_raw is None or freq_raw < 0:
        freq_raw = 0
    return {"stage_id": int(stage), "freq_raw": int(freq_raw)}


def _i2_validation_set_runtime_context(lib, context):
    try:
        stage_id = (context or {}).get("stage_id")
        if stage_id is None:
            stage_id = 0
        lib.i2_wave_replay_set_runtime_context(
            ctypes.c_int32(int(stage_id)),
            ctypes.c_int32(int((context or {}).get("freq_raw") or 0)),
        )
    except AttributeError:
        return


def _i2_validation_run_raw_out(wave, filter_mode=0, context=None):
    if _load_i2_dll is None or I2WaveOut is None:
        raise RuntimeError(_ALGO_DLL_IMPORT_ERROR or "i2 replay dll unavailable")
    lib, _dll_path, _version = _load_i2_dll()
    used = [max(0, min(65535, int(v))) for v in (wave or [])[:1600]]
    arr = (ctypes.c_uint16 * len(used))(*used)
    out = I2WaveOut()
    lib.i2_wave_replay_set_filter_mode(_i2_validation_filter_mode(filter_mode))
    _i2_validation_set_runtime_context(lib, context or {})
    lib.i2_wave_replay_run(arr, ctypes.c_uint16(len(used)), ctypes.byref(out))
    return out


def _i2_validation_post_accept_refine(lib, wave, out):
    if int(getattr(out, "final_gate", 0)) == 0:
        return 0
    fn = getattr(lib, "i2_wave_replay_post_accept_refine", None)
    if fn is None:
        return 0
    used = [max(0, min(65535, int(v))) for v in (wave or [])[:1600]]
    arr = (ctypes.c_uint16 * len(used))(*used)
    try:
        return int(fn(arr, ctypes.c_uint16(len(used)), ctypes.byref(out)))
    except AttributeError:
        return 0


def _i2_validation_out_map_from_raw(out):
    if out is None:
        return {}
    cand_count = max(0, min(int(out.candidate_count), 4))
    selected = int(out.selected_candidate)
    candidates = []
    for ci in range(4):
        if ci >= cand_count and int(out.cand_idx[ci]) <= 0:
            continue
        z_x100 = int(out.cand_z_x100[ci])
        candidates.append({
            "ci": ci,
            "selected": ci == selected,
            "cand_idx": int(out.cand_idx[ci]),
            "cand_val": int(out.cand_val[ci]),
            "cand_amp": int(out.cand_pk_amp[ci]),
            "cand_margin": int(out.cand_margin[ci]),
            "cand_margin_ratio_x100": int(out.cand_margin_ratio_x100[ci]),
            "cand_z_x100": z_x100,
            "cand_z": round(z_x100 / 100.0, 2),
            "cand_prominence": int(out.cand_prominence[ci]),
            "cand_width_x100": int(out.cand_width_x100[ci]),
            "cand_width": round(int(out.cand_width_x100[ci]) / 100.0, 2),
            "cand_score": int(out.cand_score[ci]),
        })
    return {
        "wave_est_dist_mm": int(out.cal_dist_mm),
        "wave_raw_dist_mm": int(out.cal_dist_mm),
        "wave_est_uncal_dist_mm": int(out.uncal_dist_mm),
        "wave_raw_uncal_dist_mm": int(out.uncal_dist_mm),
        "peak_index": int(out.peak_index),
        "peak_val": int(out.peak_val),
        "final_score": int(out.score),
        "z_like": round(float(out.z_like_x100) / 100.0, 3),
        "z_like_x100": int(out.z_like_x100),
        "multi_peak_ratio_x100": int(out.multi_peak_ratio_x100),
        "candidate_count": int(out.candidate_count),
        "selected_candidate": selected,
        "candidates": candidates,
        "reject_reason": int(out.reject_reason),
        "final_gate": bool(out.final_gate),
        "front_x10": int(out.front_x10),
        "peak_x10": int(out.peak_x10),
        "pickoff_x10": int(out.pickoff_x10),
        "pulse_width": int(out.pulse_width),
        "signal_margin": int(out.signal_margin),
        "adaptive_thr": int(out.adaptive_thr),
        "runtime_stage": int(out.stage_id),
        "stage_id": int(out.stage_id),
    }


def _i2_validation_classify_row_accum_mode(row):
    """
    按 add_num_wave 实际值判别记录类型 (不看 session 名字):
    - per_seg     : forceStage100/legacy_wave 或 add 在 [50,150] (FPGA 单段, ~100 累加)
                    -> 逐段累加判 (累 N 段模拟固件递进累加)
    - final_accum : add >= 200 (range_snapshot 固件累加完的最终波, 如 1400)
                    -> single_shot 单帧判 (成品, 不能再累)
    """
    if not isinstance(row, dict):
        return "per_seg"
    try:
        add = int(row.get("add_num_wave") or 0)
    except Exception:
        add = 0
    src = str(row.get("source_tab") or row.get("__i2_source_table") or "").strip().lower()
    rtype = str(row.get("record_type") or "").strip().lower()
    fname = str(row.get("function_name") or "").strip().lower()
    if "forcestage" in src or "forcestage" in rtype or fname == "legacy_wave":
        return "per_seg"
    if add >= 200:
        return "final_accum"
    if 50 <= add <= 150:
        return "per_seg"
    if "range_snapshot" in src or "range_snapshot" in rtype or fname == "range_snapshot":
        return "final_accum"
    return "per_seg"


def _i2_validation_load_session_rows(session_id):
    """
    加载一个 session 的所有可用波形记录, 用于仿真累加重放.

    关键修复 (2026-05-29): 必须区分 "FPGA 单段累加输出" 与 "固件最终累加结果":
    - 实际固件流程: FPGA 累 100 次产生一段 → MCU 喂算法 + monitor → 14 段独立递进累加
    - 仿真要等价: 必须用 add=100 的 forceStage100 / legacy_wave 记录逐段累加
    - 老 BUG: 同时把 add=1400 的 range_snapshot 当成 "FPGA 单段输出" 再累 14 次,
      实际等效 14×1400=19600 累加, 完全偏离固件路径, 导致 s201/s202 仿真和固件结果对不上.

    新策略:
      * 如果该 session 同时有 per_seg (add≈100) 和 final_accum (add≥1000) 记录,
        优先使用 per_seg 记录 (这是跟固件路径 1:1 等价的输入).
      * 如果只有 final_accum 记录, 仍然返回, 但调用方应该走 single_shot 模式,
        每条独立重放, 不再累加.
      * 如果只有 per_seg 记录, 直接返回.
    """
    sid = int(session_id)
    rows = []
    errors = []
    q = _ddb_call("query_measures", {"session_id": sid}, 100000, 0, "id_asc", True)
    if q.get("success"):
        for item in q.get("items") or q.get("rows") or []:
            if isinstance(item, dict) and item.get("wave_b64"):
                rows.append(_i2_validation_normalize_row(item, "debug_measures"))
    else:
        errors.append(q.get("error") or "query_measures failed")
    q = _ddb_call("query_range_snapshots", {"session_id": sid}, 100000, 0, True)
    if q.get("success"):
        for item in q.get("items") or q.get("rows") or []:
            if isinstance(item, dict) and item.get("wave_b64"):
                rows.append(_i2_validation_normalize_row(item, "range_snapshots"))
    else:
        errors.append(q.get("error") or "query_range_snapshots failed")
    if not rows and errors:
        raise RuntimeError("; ".join(errors))

    # 按 add_num_wave 给每条打 accum_mode 标签 (per_seg=单段累加判 / final_accum=固件最终波single_shot判).
    # 不再丢数据: 全部保留, run_trials 按组分别用对应判定; 前端样本明细也能按 add 区分.
    per_seg_rows = []
    final_accum_rows = []
    for row in rows:
        mode = _i2_validation_classify_row_accum_mode(row)
        row["__i2_accum_mode"] = mode
        if mode == "per_seg":
            per_seg_rows.append(row)
        else:
            final_accum_rows.append(row)

    if per_seg_rows and final_accum_rows:
        chosen_mode = "mixed_per_seg_and_final"
    elif final_accum_rows:
        chosen_mode = "final_accum_single_shot"
    else:
        chosen_mode = "per_seg"
    for row in rows:
        row["__i2_session_accum_mode"] = chosen_mode

    rows.sort(key=_i2_validation_row_sort_key)
    return rows


# ---------------------------------------------------------------------------
# i2 数据导入: 把外部 CSV/JSON 波形导入 i2_debug.db, 成新 session
# ---------------------------------------------------------------------------
_I2_IMPORT_DB_PATH = None  # lazy

def _i2_import_get_db_path():
    global _I2_IMPORT_DB_PATH
    if _I2_IMPORT_DB_PATH is None:
        from pathlib import Path
        _I2_IMPORT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "i2_debug.db"
    return _I2_IMPORT_DB_PATH


def _i2_import_wave_to_b64(wave_list):
    """List[int u16] -> base64 (big-endian u16 array)."""
    import base64
    if not wave_list:
        return ""
    raw = bytearray()
    for v in wave_list:
        try:
            iv = int(v)
        except Exception:
            iv = 0
        if iv < 0: iv = 0
        if iv > 65535: iv = 65535
        raw.append((iv >> 8) & 0xff)
        raw.append(iv & 0xff)
    return base64.b64encode(bytes(raw)).decode("ascii")


def _i2_import_parse_wave(wave_field):
    """支持多种波形格式: list/tuple/JSON 字符串/逗号分隔字符串."""
    if wave_field is None:
        return []
    if isinstance(wave_field, (list, tuple)):
        return [int(v) for v in wave_field]
    s = str(wave_field).strip()
    if not s:
        return []
    if s.startswith("[") or s.startswith("("):
        try:
            arr = json.loads(s)
            return [int(v) for v in arr]
        except Exception:
            pass
    # 逗号分隔
    if "," in s:
        return [int(float(p.strip())) for p in s.split(",") if p.strip()]
    # 空格分隔
    return [int(float(p.strip())) for p in s.split() if p.strip()]


def _i2_import_classify_scene(scene_type, project_name="", note=""):
    """根据用户标记或字段 inferring 到标准类别 (air/target/cover/slipway)."""
    s = str(scene_type or "").lower()
    if s in ("air", "target", "cover", "slipway"):
        return s
    text = f"{project_name or ''} {note or ''}".lower()
    if "对空" in text or "air" in text:
        return "air"
    if "倒扣" in text or "cover" in text or "盖板" in text:
        return "cover"
    if "滑台" in text or "slipway" in text:
        return "slipway"
    return "target"


def i2_data_import_preview(self, payload):
    """预览导入: 解析数据但不写库. 返回会话/测量计数 + 字段示例.
    payload: {"format": "json|csv|raw_list", "data": <string or list>, ...}
    """
    if not payload or not isinstance(payload, dict):
        return {"success": False, "error": "payload must be dict"}
    fmt = str(payload.get("format") or "").lower()
    data = payload.get("data")
    sessions = []
    try:
        if fmt == "json":
            if isinstance(data, str):
                data = json.loads(data)
            if isinstance(data, dict):
                sessions = [data]
            elif isinstance(data, list):
                sessions = data
            else:
                return {"success": False, "error": "JSON payload must be dict or list of dict"}
        elif fmt == "csv":
            import csv as _csv
            import io
            text = data if isinstance(data, str) else str(data or "")
            # CSV 一行一 measure, 默认 columns: project_name,note,scene_type,wave,freq_raw,stage,pulse_width,ts
            reader = _csv.DictReader(io.StringIO(text))
            grouped = {}
            for row in reader:
                key = row.get("project_name") or "imported"
                grouped.setdefault(key, {"project_name": key, "note": row.get("note") or "",
                                         "scene_type": row.get("scene_type") or "",
                                         "measures": []})
                grouped[key]["measures"].append(row)
            sessions = list(grouped.values())
        elif fmt == "raw_list":
            # data 直接就是 [{measures: [...]}]
            if isinstance(data, list):
                sessions = data
            elif isinstance(data, dict):
                sessions = [data]
            else:
                return {"success": False, "error": "raw_list payload must be list/dict"}
        else:
            return {"success": False, "error": f"unsupported format: {fmt}"}
    except Exception as exc:
        return {"success": False, "error": f"parse failed: {exc}"}

    preview = []
    total_measures = 0
    for s in sessions:
        if not isinstance(s, dict):
            continue
        measures = s.get("measures") or []
        scene_type = _i2_import_classify_scene(
            s.get("scene_type"),
            s.get("project_name"),
            s.get("note"),
        )
        sample_wave_len = 0
        if measures:
            sample_w = _i2_import_parse_wave(measures[0].get("wave") or measures[0].get("wave_b64") or "")
            sample_wave_len = len(sample_w)
        preview.append({
            "project_name": s.get("project_name") or "imported",
            "note": s.get("note") or "",
            "scene_type": scene_type,
            "measure_count": len(measures),
            "sample_wave_len": sample_wave_len,
        })
        total_measures += len(measures)
    return {
        "success": True,
        "sessions": preview,
        "total_sessions": len(preview),
        "total_measures": total_measures,
    }


def i2_data_import_commit(self, payload):
    """实际写库. 同 preview 接收 payload, 但会真插入 debug_sessions + debug_measures."""
    if not payload or not isinstance(payload, dict):
        return {"success": False, "error": "payload must be dict"}
    fmt = str(payload.get("format") or "").lower()
    data = payload.get("data")
    sessions = []
    try:
        if fmt == "json":
            if isinstance(data, str):
                data = json.loads(data)
            if isinstance(data, dict):
                sessions = [data]
            elif isinstance(data, list):
                sessions = data
        elif fmt == "csv":
            import csv as _csv
            import io
            text = data if isinstance(data, str) else str(data or "")
            reader = _csv.DictReader(io.StringIO(text))
            grouped = {}
            for row in reader:
                key = row.get("project_name") or "imported"
                grouped.setdefault(key, {"project_name": key, "note": row.get("note") or "",
                                         "scene_type": row.get("scene_type") or "",
                                         "measures": []})
                grouped[key]["measures"].append(row)
            sessions = list(grouped.values())
        elif fmt == "raw_list":
            if isinstance(data, list):
                sessions = data
            elif isinstance(data, dict):
                sessions = [data]
        else:
            return {"success": False, "error": f"unsupported format: {fmt}"}
    except Exception as exc:
        return {"success": False, "error": f"parse failed: {exc}"}

    import sqlite3 as _sql
    db_path = _i2_import_get_db_path()
    if not db_path.exists():
        return {"success": False, "error": f"i2_debug.db not found: {db_path}"}
    con = _sql.connect(str(db_path))
    cur = con.cursor()
    created_sessions = []
    try:
        for s in sessions:
            if not isinstance(s, dict):
                continue
            measures = s.get("measures") or []
            if not measures:
                continue
            scene_type = _i2_import_classify_scene(
                s.get("scene_type"),
                s.get("project_name"),
                s.get("note"),
            )
            project_name = s.get("project_name") or f"imported-{scene_type}-{int(time.time())}"
            # 把 scene_type 显式塞进 note, 让后面 _i2_validation_scene 能识别
            note_parts = []
            if s.get("note"): note_parts.append(str(s["note"]))
            note_parts.append(f"[scene={scene_type}] [import]")
            full_note = " ".join(note_parts)
            now = time.time()
            cur.execute(
                "INSERT INTO debug_sessions (project_name, note, started_at, ended_at, operator) VALUES (?,?,?,?,?)",
                (project_name, full_note, now, now, "data_import"),
            )
            session_id = cur.lastrowid
            # 写 measures
            inserted = 0
            for m in measures:
                wave = _i2_import_parse_wave(m.get("wave") or m.get("wave_array") or "")
                wave_b64 = m.get("wave_b64") or ""
                if not wave_b64 and wave:
                    wave_b64 = _i2_import_wave_to_b64(wave)
                if not wave_b64:
                    continue
                ts = float(m.get("ts") or now)
                cur.execute(
                    """INSERT INTO debug_measures
                       (session_id, ts, success, pulse_width, stage, wave_count,
                        wave_b64, peak_index, peak_val, baseline, noise_max,
                        record_type, source_tab, note)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        session_id, ts, int(m.get("success") or 1),
                        int(m.get("pulse_width") or 0),
                        int(m.get("stage") or 3),
                        int(m.get("wave_count") or len(wave) or 1600),
                        wave_b64,
                        int(m.get("peak_index") or 0),
                        int(m.get("peak_val") or 0),
                        int(m.get("baseline") or 0),
                        int(m.get("noise_max") or 0),
                        "imported",
                        "data_import",
                        f"src_format={fmt}",
                    ),
                )
                inserted += 1
            con.commit()
            created_sessions.append({
                "session_id": session_id,
                "project_name": project_name,
                "scene_type": scene_type,
                "measure_count": inserted,
            })
    except Exception as exc:
        con.rollback()
        con.close()
        return {"success": False, "error": f"insert failed: {exc}"}
    con.close()
    return {
        "success": True,
        "created_sessions": created_sessions,
        "total_sessions": len(created_sessions),
        "total_measures": sum(s["measure_count"] for s in created_sessions),
    }


def _i2_validation_min_accept_seg_from_peak(peak_idx):
    """v8.65 阶梯, 跟 algo 核 i2_runtime_min_seg_by_peak_idx + MCU meas_stage2_min_accept_seg_from_peak 对齐.
    返回值是"接受最少需要的段数"上限 (cap=15 为 MCU 当前配置)."""
    cap = 15
    if peak_idx is None or peak_idx < 0:
        return cap
    p = int(peak_idx)
    if p >= 800:
        return cap
    if p < 100:
        v = 2
    elif p < 300:
        v = 6
    elif p < 500:
        v = 9
    else:
        v = 12
    return min(v, cap)


def _i2_validation_mcu_in_range(cal_dist_mm):
    """跟 MCU meas_stage2_algo_result_in_range 一致. 单位换 dm 后看 MINI/MAX_DIST."""
    if cal_dist_mm is None or cal_dist_mm <= 0:
        return False
    cal_dm = (int(cal_dist_mm) + 50) // 100
    return 20 <= cal_dm <= 15000


def _i2_validation_mcu_ovf_risk(peak_val, acc_done, next_acc):
    """跟 MCU meas_accum_next_ovf_risk 一致 (MEAS_ACC_OVF_SAFE_LIMIT=60000)."""
    LIMIT = 60000
    if peak_val is None or acc_done is None or next_acc is None:
        return False
    if peak_val <= 0 or acc_done <= 0:
        return False
    if int(peak_val) >= LIMIT:
        return True
    # pred = peak * (acc_done + next_acc) / acc_done
    pred = int(peak_val) * (int(acc_done) + int(next_acc)) // max(1, int(acc_done))
    return pred >= LIMIT


# v8.86: 单帧(固件最终波/逐条)统一放行阈值 (可手动调, 留余量).
# 单帧无法走流式 monitor (后者需多段累加才能建峰位锁), 只能用算法单帧输出判.
# 数据闭环: 真单帧(滑台38m)的 final_gate score 几乎全=100 (最弱 p10 仍=100);
#           对空单帧 final_gate 帧的 score max=37. 门设 50 = 两者之间留足余量.
I2_SINGLE_FRAME_SCORE_MIN = 50


def _i2_validation_run_trials(session_ids, max_accum=14, random_count=50, seed=None, random_mode="mixed", filter_mode=0, progress_cb=None, mcu_shell_mode=True):
    if run_i2_wave_replay_dll is None or _load_i2_dll is None or I2AccumMonitor is None or I2AccumStep is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "i2 replay dll unavailable"}
    try:
        max_accum = max(1, min(200, int(max_accum)))
    except Exception:
        max_accum = 10
    try:
        random_count = max(0, min(1000, int(random_count)))
    except Exception:
        random_count = 50
    random_mode = str(random_mode or "mixed").strip().lower()
    if random_mode not in ("start", "window", "sample", "mixed", "sweep", "firmware"):
        random_mode = "mixed"
    filter_mode = _i2_validation_filter_mode(filter_mode)
    seed_value = int(seed if seed not in (None, "") else time.strftime("%Y%m%d"))
    rng = random.Random(seed_value)
    try:
        lib, _dll_path, _version = _load_i2_dll()
    except Exception as exc:
        return {"success": False, "error": f"load i2 dll failed: {exc}"}

    summaries = []
    failures = []
    trials = []
    session_id_list = [int(v) for v in (session_ids or []) if str(v).strip()]
    total_sessions = len(session_id_list)
    if progress_cb:
        try:
            progress_cb({"phase": "init", "session_idx": 0, "total_sessions": total_sessions, "msg": f"准备 {total_sessions} 个会话"})
        except Exception:
            pass
    for s_idx, sid in enumerate(session_id_list, start=1):
        try:
            rows = _i2_validation_load_session_rows(sid)
        except Exception as exc:
            summaries.append({
                "session_id": sid,
                "scene": f"session-{sid}",
                "success": False,
                "error": str(exc),
            })
            continue
        scene = _i2_validation_scene(rows[0] if rows else {"session_id": sid})
        final_label = _i2_validation_label_for_session(sid, scene)
        scene, expected, expected_peak, single_shot_mode = _i2_validation_apply_label(scene, final_label)
        # 数据按 add 分组判定 (per_seg 累加 / final_accum single_shot), 见下方 specs 构建.
        session_accum_mode = (rows[0].get("__i2_session_accum_mode") if rows else None) or "unknown"
        session_max_accum, session_freq_raw = _i2_validation_freq_cap_from_rows(rows, max_accum)
        waves = [
            _wave_b64_to_u16_list(row.get("wave_b64"), row.get("freq_raw"), row.get("add_num_wave"))[:1600]
            for row in rows
        ]
        # 按 add 分组: per_seg(单段 add≈100) 逐段累加判; final_accum(add>=200 固件最终波) single_shot 单帧判.
        # 不丢数据: 两组都参与, 各按对应判定生成 specs.
        per_seg_idx = [i for i in range(len(rows)) if rows[i].get("__i2_accum_mode") == "per_seg"]
        final_idx = [i for i in range(len(rows)) if rows[i].get("__i2_accum_mode") == "final_accum"]
        specs = []
        # --- final_accum 组: 固件最终波, 每条 single_shot 单帧判 ---
        for idx in final_idx:
            specs.append(("固件最终波", idx, [idx]))
        # --- per_seg 组: 单段, 按场景/模式 累加判 或 单帧判 ---
        if per_seg_idx:
            if single_shot_mode:
                # 场景明确要求单帧 (倒扣/全测等), per_seg 也单帧
                for idx in per_seg_idx:
                    specs.append(("现场逐条", idx, [idx]))
            elif random_mode == "firmware":
                # 固件顺序: 按采集顺序切不重叠窗口, 每窗口=固件一次完整累加测距
                for w in range(0, len(per_seg_idx), session_max_accum):
                    window = per_seg_idx[w:w + session_max_accum]
                    if window:
                        specs.append(("固件顺序", window[0], window))
            elif random_mode == "sweep":
                for j in range(len(per_seg_idx)):
                    window = per_seg_idx[j:j + session_max_accum]
                    if window:
                        specs.append(("滑窗", window[0], window))
        # per_seg 随机累加 (mixed/sample/window/start), 仅在非 single_shot 且非 firmware 时
        if per_seg_idx and (not single_shot_mode) and random_mode not in ("firmware",) and random_count > 0:
            n_ps = len(per_seg_idx)
            for ridx in range(random_count):
                mode = random_mode
                if mode in ("mixed", "sweep"):
                    take = min(session_max_accum, n_ps)
                    import hashlib as _hl
                    text = f"v3|sample|{int(seed_value)}|{int(sid)}|{int(ridx)}|{int(n_ps)}"
                    digest = _hl.sha256(text.encode("utf-8")).digest()
                    rng_local = random.Random(int.from_bytes(digest[:16], "little"))
                    order = rng_local.sample(range(n_ps), n_ps)
                    indices = [per_seg_idx[k] for k in order[:take]]
                    specs.append(("随机组合", indices[0], indices))
                elif mode == "sample":
                    take = rng.randint(1, min(session_max_accum, n_ps))
                    sel = rng.sample(range(n_ps), take)
                    indices = [per_seg_idx[k] for k in sel]
                    specs.append(("随机抽样", indices[0], indices))
                else:
                    s0 = rng.randrange(0, n_ps)
                    if mode == "window":
                        take = rng.randint(1, session_max_accum)
                        indices = [per_seg_idx[k] for k in range(s0, min(n_ps, s0 + take))]
                        specs.append(("随机窗口", indices[0], indices))
                    else:
                        indices = [per_seg_idx[k] for k in range(s0, min(n_ps, s0 + session_max_accum))]
                        specs.append(("随机起点", indices[0], indices))

        session_trials = []
        total_specs = len(specs)
        if progress_cb:
            try:
                progress_cb({
                    "phase": "session_start",
                    "session_idx": s_idx,
                    "total_sessions": total_sessions,
                    "session_id": sid,
                    "scene": scene,
                    "trials_in_session": total_specs,
                    "msg": f"[{s_idx}/{total_sessions}] s{sid} {scene[:40]}: {total_specs} trials",
                })
            except Exception:
                pass
        for spec_idx, (kind, start, indices) in enumerate(specs, start=1):
            mon = I2AccumMonitor()
            lib.i2_wave_replay_accum_monitor_reset(ctypes.byref(mon))
            accum = None
            ids = []
            final = None
            final_diag = None
            end_idx = start
            seg_log = []                      # MCU shell trace: 逐段决策
            mcu_stop_reason = None            # 外壳停止原因 (flowmax/ovf_guard/early/reject_defer/full)
            mcu_apply_dist_mm = 0             # 外壳真正"出"的距离 (符合固件 apply_result 的语义)
            mcu_apply_path = None             # 哪条路径放行了 (flowmax/ovf_guard/early/none)
            for idx in indices[:session_max_accum]:
                wave = waves[idx]
                if accum is None:
                    # 16-bit 累加器: 每个 bin cap 到 65535 (跟 FPGA 硬件一致)
                    accum = [min(int(v), 65535) for v in wave]
                else:
                    n = min(len(accum), len(wave))
                    accum = [min(int(accum[i]) + int(wave[i]), 65535) for i in range(n)]
                ids.append(_i2_validation_row_ref(rows[idx]) or str(rows[idx].get("id")))
                step_no = len(ids)
                inp = dict(rows[idx])
                inp["db_id"] = rows[idx].get("id")
                inp["source_table"] = rows[idx].get("__i2_source_table")
                inp["dll_filter_mode"] = filter_mode
                inp["wave_b64"] = _u16_list_to_wave_b64(accum)
                raw_out = _i2_validation_run_raw_out(
                    accum,
                    filter_mode,
                    _i2_validation_runtime_context(inp),
                )
                step = I2AccumStep()
                # acc_total 跟固件 meas_sync_algo_acc_total 对齐: (seg_idx+1) * MEAS_PER_SEG_ACC (=100)
                # 老 BUG: 这里传 step_no (1..14), 跟固件传的 100..1400 完全偏离, 仅 step.acc_total 字段诊断不准
                lib.i2_wave_replay_accum_monitor_update(
                    ctypes.byref(mon),
                    ctypes.byref(raw_out),
                    ctypes.c_int32(step_no - 1),
                    ctypes.c_int32(step_no * 100),
                    ctypes.byref(step),
                )
                post_refine_delta = 0
                if int(step.decision) == 1:
                    post_refine_delta = _i2_validation_post_accept_refine(lib, accum, raw_out)
                out_map = _i2_validation_out_map_from_raw(raw_out)
                decision_name = i2_accum_decision_name(int(step.decision))
                decision_reason = i2_accum_reason_name(int(step.decision_reason))
                if kind in ("现场逐条", "固件最终波"):
                    # v8.86: 单帧(固件最终波/逐条)无法走流式 monitor (monitor 需多段建锁),
                    # 只能用算法单帧输出判. 但不准偷看 label: 统一阈值 final_gate + score>=门,
                    # 不再"仅当 expected==reject 才卡分" (那是 test-label 泄漏 = 外壳).
                    # 数据闭环: 真单帧(滑台38m) score 几乎全=100, 对空单帧 max=37 -> 门设 50 留足余量.
                    single_accept = bool(out_map.get("final_gate")) and int(out_map.get("final_score") or 0) >= I2_SINGLE_FRAME_SCORE_MIN
                    decision_name = "accept" if single_accept else "reject"
                    decision_reason = "single_final_gate" if single_accept else f"reject_{out_map.get('reject_reason')}"
                end_idx = idx
                final_diag = _i2_validation_wave_diag(accum, expected_peak)

                # ---------------- MCU 外壳模拟 ----------------
                # 即使 mcu_shell_mode=False, 也要把 seg_log 留下 (诊断用).
                # 当 mcu_shell_mode=True 时, 严格按固件路径决定何时停止 + 是否出距离.
                MCU_PER_SEG_ACC = 100
                cur_seg = step_no                   # 1-based
                acc_done = cur_seg * MCU_PER_SEG_ACC
                fg = bool(out_map.get("final_gate"))
                pidx = out_map.get("peak_index") or 0
                pval = out_map.get("peak_val") or 0
                cal_mm = out_map.get("wave_est_dist_mm") or 0
                in_range = _i2_validation_mcu_in_range(cal_mm)
                min_seg = _i2_validation_min_accept_seg_from_peak(pidx)
                flow_max_seg = min(max(min_seg + 1, 1), 15)
                ovf_risk = _i2_validation_mcu_ovf_risk(pval, acc_done, MCU_PER_SEG_ACC)
                seg_entry = {
                    "seg": cur_seg,
                    "decision": decision_name,
                    "reason": decision_reason,
                    "final_gate": fg,
                    "peak_idx": pidx,
                    "peak_val": pval,
                    "score": out_map.get("final_score"),
                    "z_like": out_map.get("z_like"),
                    "cal_mm": cal_mm,
                    "in_range": in_range,
                    "min_seg": min_seg,
                    "flow_max_seg": flow_max_seg,
                    "ovf_risk": ovf_risk,
                }

                final = {
                    "session_id": sid,
                    "scene": scene,
                    "label": final_label,
                    "effective_max_accum": int(session_max_accum),
                    "session_freq_raw": session_freq_raw,
                    "single_shot_mode": bool(single_shot_mode),
                    "trial_kind": kind,
                    "start_offset": int(start),
                    "start_measure_id": _i2_validation_row_ref(rows[start]) or str(rows[start].get("id")),
                    "end_measure_id": _i2_validation_row_ref(rows[idx]) or str(rows[idx].get("id")),
                    "steps": int(step_no),
                    "available_to_end": int(len(indices)),
                    "expected": expected,
                    "decision": decision_name,
                    "decision_reason": decision_reason,
                    "algo_dist_mm": out_map.get("wave_est_dist_mm"),
                    "peak_index": out_map.get("peak_index"),
                    "score": out_map.get("final_score"),
                    "z_like": out_map.get("z_like"),
                    "multi_peak_ratio_x100": out_map.get("multi_peak_ratio_x100"),
                    "stable_count": int(step.stable_count),
                    "candidate_count": out_map.get("candidate_count"),
                    "reject_reason": out_map.get("reject_reason"),
                    "final_gate": out_map.get("final_gate"),
                    "post_refine_delta": post_refine_delta,
                    "measure_ids": list(ids),
                    "expected_peak": expected_peak,
                }

                # 走 MCU 外壳判定
                stop_now = False
                # ---- 仿真 = MCU 外壳唯一路径: 算法核 mon decision 是唯一权威 ----
                # 16-bit 累加器溢出反映在累加波形中 (cap 65535), 算法核自己处理.
                # 外壳只翻译 mon decision:  ACCEPT->出距离  REJECT->拒绝  CONTINUE->继续累
                if kind in ("现场逐条", "固件最终波"):
                    stop_now = True
                    seg_entry["mcu_path"] = "single"
                    if decision_name == "accept":
                        mcu_apply_path = "single_accept"
                        mcu_apply_dist_mm = cal_mm if cal_mm else 0
                        mcu_stop_reason = "single_accept"
                    else:
                        mcu_apply_path = "single_reject"
                        mcu_apply_dist_mm = 0
                        mcu_stop_reason = "single_reject"
                else:
                    decision_int = int(step.decision)  # 0=continue 1=accept 2=reject
                    if decision_int == 1:  # ACCEPT
                        mcu_stop_reason = "mon_accept"
                        mcu_apply_dist_mm = cal_mm
                        mcu_apply_path = "mon_accept"
                        seg_entry["mcu_path"] = "mon_accept"
                        stop_now = True
                    elif decision_int == 2:  # REJECT
                        mcu_stop_reason = "mon_reject"
                        mcu_apply_dist_mm = 0
                        mcu_apply_path = "mon_reject"
                        seg_entry["mcu_path"] = "mon_reject"
                        stop_now = True
                    else:
                        seg_entry["mcu_path"] = "continue"

                seg_log.append(seg_entry)

                if stop_now:
                    break

            if final is None:
                continue
            final["seg_log"] = seg_log
            final["mcu_shell_mode"] = True  # 仿真 = MCU 等价 (永远只此一条路径)
            # ★ v8.86: 去掉外壳兜底放行 (对齐 Measuring_F_FPGA.c L2516-2529 去外壳后版本):
            # 原则: 除采集外, S2 判定只走算法 monitor 一条路.
            #   monitor ACCEPT -> 出距离 ; monitor REJECT -> 0 ; monitor CONTINUE -> 继续累加
            #   累满还是 CONTINUE (到 cap 仍未决) -> 直接 REJECT/0, 不准再用 final_gate 兜底.
            # 早先这里有 full_final_gate 兜底, 是为了复刻"旧固件误放"; 现在固件已删该兜底,
            # 仿真也同步删除, 两边重新对齐成"无外壳"模型.
            # (final_gate/score/饱和/对空风险 若要影响放行, 应放进算法 monitor 内部.)
            if mcu_apply_path is None:
                # 累满/到末段 monitor 既没 ACCEPT 也没 REJECT = 未决 = 拒绝出距离
                mcu_apply_path = "undecided_reject"
                mcu_apply_dist_mm = 0
                mcu_stop_reason = "full_undecided"
            # MCU 视角的最终判定: 是否真出了距离
            if mcu_apply_path is not None and mcu_apply_dist_mm and mcu_apply_dist_mm > 0:
                final["mcu_decision"] = "accept"
            else:
                final["mcu_decision"] = "reject"
            final["mcu_stop_reason"] = mcu_stop_reason or "full"
            final["mcu_apply_path"] = mcu_apply_path or "none"
            final["mcu_apply_dist_mm"] = int(mcu_apply_dist_mm or 0)
            # 改写 decision/reason 用 MCU 视角, success 也按 MCU 算
            final["decision"] = final["mcu_decision"]
            final["decision_reason"] = f"mcu_{mcu_stop_reason or 'full'}_{mcu_apply_path or 'none'}"
            if final is None:
                continue
            final.update(final_diag or {})
            insufficient_accum = int(final.get("available_to_end") or 0) < session_max_accum and final.get("decision") == "continue"
            if expected == "reject":
                final["success"] = bool(final.get("decision") != "accept")
            else:
                final["success"] = bool(final.get("decision") == expected)
            if insufficient_accum:
                final["sample_status"] = "insufficient_accum"
                final["sample_status_label"] = "累加不足"
                final["validation_excluded"] = True
            else:
                final["sample_status"] = "pass" if final["success"] else "fail"
                final["sample_status_label"] = "通过" if final["success"] else "未通过"
                final["validation_excluded"] = False
            session_trials.append(final)
            trials.append(final)
            if not final["success"] and not final.get("validation_excluded"):
                failures.append(final)
            # 进度回调: 每 100 个 trial 一次 (减少 callback 开销, 加速 ~10%), 或最后一次
            if progress_cb and (spec_idx % 100 == 0 or spec_idx == total_specs):
                try:
                    progress_cb({
                        "phase": "trial",
                        "session_idx": s_idx,
                        "total_sessions": total_sessions,
                        "session_id": sid,
                        "trial_idx": spec_idx,
                        "trials_in_session": total_specs,
                        "trials_done_total": len(trials),
                    })
                except Exception:
                    pass

        total = len(session_trials)
        passed = sum(1 for r in session_trials if r.get("success"))
        validatable = [r for r in session_trials if not r.get("validation_excluded")]
        validatable_passed = sum(1 for r in validatable if r.get("success"))
        enough = [r for r in session_trials if int(r.get("available_to_end") or 0) >= session_max_accum]
        enough_passed = sum(1 for r in enough if r.get("success"))
        insufficient = [r for r in session_trials if r.get("validation_excluded")]
        undecided = sum(1 for r in session_trials if r.get("decision") == "continue")
        false_accept = sum(1 for r in session_trials if r.get("expected") == "reject" and r.get("decision") == "accept")
        false_reject = sum(1 for r in validatable if r.get("expected") == "accept" and r.get("decision") == "reject")
        summaries.append({
            "session_id": sid,
            "scene": scene,
            "raw_count": len(rows),
            "trial_count": total,
            "expected": expected,
            "expected_peak": expected_peak,
            "label": final_label,
            "effective_max_accum": int(session_max_accum),
            "session_freq_raw": session_freq_raw,
            "single_shot_mode": bool(single_shot_mode),
            "success_count": passed,
            "success_rate": _i2_validation_pct(passed, total),
            "validatable_count": len(validatable),
            "validatable_success_count": validatable_passed,
            "validatable_success_rate": _i2_validation_pct(validatable_passed, len(validatable)),
            "enough_count": len(enough),
            "enough_success_count": enough_passed,
            "enough_success_rate": _i2_validation_pct(enough_passed, len(enough)),
            "insufficient_accum_count": len(insufficient),
            "undecided_count": undecided,
            "false_accept_count": false_accept,
            "false_reject_count": false_reject,
            "avg_steps": round(sum(int(r.get("steps") or 0) for r in session_trials) / total, 2) if total else 0,
            "failure_count": len(validatable) - validatable_passed,
            "failure_target_signal_count": sum(1 for r in validatable if not r.get("success") and r.get("target_signal_exists")),
            "failure_target_z_median": _i2_validation_median([r.get("target_peak_z") for r in validatable if not r.get("success")]),
            "failure_global_z_median": _i2_validation_median([r.get("global_peak_z") for r in validatable if not r.get("success")]),
        })
    return {
        "success": True,
        "max_accum": max_accum,
        "cap_policy": "per-session frequency cap: 2k<=10, 3k<=14, otherwise request cap",
        "random_count": random_count,
        "max_random_count": 1000,
        "random_mode": random_mode,
        "filter_mode": filter_mode,
        **_i2_validation_algo_meta(filter_mode),
        "seed": seed_value,
        "summary": summaries,
        "failures": failures,
        "trials": trials,
    }


def i2_algo_validation_sessions(self, limit=200):
    res = _ddb_call("session_list", None, max(1, min(1000, int(limit or 200))))
    if not res.get("success"):
        return res
    sessions = res.get("items") or res.get("rows") or res.get("sessions") or []
    items = []
    # 真实 measure 数 (从多张表合计) - 用 db 直查
    measure_counts = {}
    try:
        import sqlite3 as _sql
        from pathlib import Path
        db_path = Path(__file__).resolve().parent.parent / "data" / "i2_debug.db"
        if db_path.exists():
            con = _sql.connect(str(db_path))
            cur = con.cursor()
            for tbl in ("debug_measures", "fast_range_records", "range_snapshots"):
                try:
                    for sid, c in cur.execute(f"SELECT session_id, COUNT(*) FROM {tbl} GROUP BY session_id"):
                        measure_counts[int(sid)] = measure_counts.get(int(sid), 0) + int(c)
                except Exception:
                    pass
            con.close()
    except Exception:
        pass
    for item in sessions:
        if not isinstance(item, dict):
            continue
        sid = item.get("id")
        sid_i = int(sid) if sid not in (None, "") else 0
        scene = _i2_validation_scene(item)
        final_label = _i2_validation_label_for_session(sid_i, scene) if sid_i else {}
        scene, expected, expected_peak, single_shot_mode = _i2_validation_apply_label(scene, final_label)
        # 优先用真实统计, 退回到原 count
        real_count = measure_counts.get(sid_i)
        if real_count is None:
            real_count = item.get("count")
            if real_count in (None, ""):
                real_count = item.get("measure_count")
        items.append({
            "id": sid,
            "project_name": item.get("project_name"),
            "note": item.get("note"),
            "started_at": item.get("started_at"),
            "ended_at": item.get("ended_at"),
            "count": int(real_count or 0),
            "scene": scene,
            "expected": expected,
            "expected_peak": expected_peak,
            "single_shot_mode": bool(single_shot_mode),
            "label": final_label,
            "category": (final_label or {}).get("category") or "unknown",
            "trial_mode": (final_label or {}).get("trial_mode") or "auto",
            "target_mm": (final_label or {}).get("target_mm"),
            "must_pass": int((final_label or {}).get("must_pass") or 0),
            "blind_zone_mm": int((final_label or {}).get("blind_zone_mm") or 0),
        })
    return {"success": True, "items": items}


def i2_algo_validation_run(self, session_ids=None, max_accum=14, random_count=50, seed=None, failure_limit=300, random_mode="mixed", filter_mode=0, mcu_shell_mode=True):
    if not session_ids:
        return {"success": False, "error": "请选择至少一个会话"}
    with _I2_VALIDATION_LOCK:
        result = _i2_validation_run_trials(session_ids, max_accum=max_accum, random_count=random_count, seed=seed, random_mode=random_mode, filter_mode=filter_mode, mcu_shell_mode=mcu_shell_mode)
    if not result.get("success"):
        return result
    try:
        lim = max(1, min(2000, int(failure_limit or 300)))
    except Exception:
        lim = 300
    result["failure_total"] = len(result.get("failures") or [])
    result["failures"] = (result.get("failures") or [])[:lim]
    return result


# ---------------------------------------------------------------------------
# i2 算法验证: 异步 task 接口 (大批量验证用, 例如 17 sessions x 1000 trials)
# ---------------------------------------------------------------------------
_I2_VALIDATION_TASKS = {}
_I2_VALIDATION_TASK_LOCK = threading.Lock()


def _i2_validation_task_set(task_id, **kw):
    with _I2_VALIDATION_TASK_LOCK:
        t = _I2_VALIDATION_TASKS.get(task_id)
        if t is not None:
            t.update(kw)


def _i2_validation_task_get(task_id):
    with _I2_VALIDATION_TASK_LOCK:
        t = _I2_VALIDATION_TASKS.get(task_id)
        if t is None:
            return None
        # shallow copy avoid race
        snap = dict(t)
        return snap


def _i2_validation_task_run(task_id, session_ids, max_accum, random_count, seed, failure_limit, random_mode, filter_mode, mcu_shell_mode=True):
    """后台执行 i2 验证, 通过 progress_cb 写状态."""
    def progress_cb(info):
        with _I2_VALIDATION_TASK_LOCK:
            t = _I2_VALIDATION_TASKS.get(task_id)
            if t is None:
                return
            t["progress"] = info
            t["last_msg"] = info.get("msg", t.get("last_msg", ""))
    try:
        _i2_validation_task_set(task_id, state="running", started_at=time.time())
        with _I2_VALIDATION_LOCK:
            result = _i2_validation_run_trials(
                session_ids, max_accum=max_accum, random_count=random_count,
                seed=seed, random_mode=random_mode, filter_mode=filter_mode,
                mcu_shell_mode=mcu_shell_mode,
                progress_cb=progress_cb,
            )
        if not result.get("success"):
            _i2_validation_task_set(task_id, state="error", error=result.get("error") or "验证失败")
            return
        try:
            lim = max(1, min(2000, int(failure_limit or 300)))
        except Exception:
            lim = 300
        result["failure_total"] = len(result.get("failures") or [])
        result["failures"] = (result.get("failures") or [])[:lim]
        _i2_validation_task_set(task_id, state="done", result=result, finished_at=time.time())
    except Exception as exc:
        import traceback
        _i2_validation_task_set(task_id, state="error", error=f"{exc}\n{traceback.format_exc()[-500:]}")


def i2_algo_validation_start(self, session_ids=None, max_accum=14, random_count=50, seed=None, failure_limit=300, random_mode="mixed", filter_mode=0, mcu_shell_mode=True):
    """异步启动 i2 验证. 返回 task_id, 用 i2_algo_validation_status 轮询.
    适合 17 sessions × 1000 trials 这种几十秒级任务.
    mcu_shell_mode=True 时按 MCU 固件外壳走 (含 flowmax/ovf_guard/accept_defer/reject_defer),
    用来定位"为什么仿真拦得住、固件没拦住".
    """
    if not session_ids:
        return {"success": False, "error": "请选择至少一个会话"}
    task_id = "i2val_" + time.strftime("%Y%m%d_%H%M%S") + "_" + str(int(time.time() * 1000) % 10000)
    with _I2_VALIDATION_TASK_LOCK:
        _I2_VALIDATION_TASKS[task_id] = {
            "task_id": task_id,
            "state": "queued",
            "progress": None,
            "result": None,
            "error": None,
            "last_msg": "排队中",
            "started_at": None,
            "finished_at": None,
            "request": {
                "session_ids": list(session_ids),
                "max_accum": max_accum,
                "random_count": random_count,
                "seed": seed,
                "failure_limit": failure_limit,
                "random_mode": random_mode,
                "filter_mode": filter_mode,
                "mcu_shell_mode": bool(mcu_shell_mode),
            },
        }
    th = threading.Thread(
        target=_i2_validation_task_run,
        args=(task_id, session_ids, max_accum, random_count, seed, failure_limit, random_mode, filter_mode, bool(mcu_shell_mode)),
        daemon=True,
    )
    th.start()
    return {"success": True, "task_id": task_id, "max_random_count": 1000}


def i2_algo_validation_status(self, task_id):
    """查询异步任务状态. state in {queued,running,done,error}.
    state=done 时 result 字段是完整结果 (跟同步 i2_algo_validation_run 同结构).
    """
    if not task_id:
        return {"success": False, "error": "缺少 task_id"}
    snap = _i2_validation_task_get(task_id)
    if snap is None:
        return {"success": False, "error": f"找不到任务: {task_id}"}
    return {
        "success": True,
        "task_id": task_id,
        "state": snap.get("state"),
        "progress": snap.get("progress"),
        "last_msg": snap.get("last_msg"),
        "started_at": snap.get("started_at"),
        "finished_at": snap.get("finished_at"),
        "error": snap.get("error"),
        # result 仅 done 时返回; 否则 None
        "result": snap.get("result") if snap.get("state") == "done" else None,
    }


def i2_algo_validation_task_list(self, include_result=False, limit=20):
    """List recent validation tasks so the UI can adopt runs started through API."""
    try:
        lim = max(1, min(100, int(limit or 20)))
    except Exception:
        lim = 20
    include = bool(include_result)
    with _I2_VALIDATION_TASK_LOCK:
        rows = []
        for task_id, task in _I2_VALIDATION_TASKS.items():
            item = {
                "task_id": task_id,
                "state": task.get("state"),
                "progress": task.get("progress"),
                "last_msg": task.get("last_msg"),
                "request": task.get("request"),
                "error": task.get("error"),
                "started_at": task.get("started_at"),
                "finished_at": task.get("finished_at"),
            }
            if include and task.get("state") == "done":
                item["result"] = task.get("result")
            rows.append(item)
    rows.sort(key=lambda it: float(it.get("finished_at") or it.get("started_at") or 0), reverse=True)
    return {"success": True, "items": rows[:lim]}


def i2_algo_validation_cancel(self, task_id):
    """取消(标记 cancelled, 后台线程下次回调时不会立即停, 但前端不再轮询).
    简化版: 直接从字典移除.
    """
    if not task_id:
        return {"success": False, "error": "缺少 task_id"}
    with _I2_VALIDATION_TASK_LOCK:
        t = _I2_VALIDATION_TASKS.pop(task_id, None)
    if t is None:
        return {"success": False, "error": "任务不存在"}
    return {"success": True}


def i2_algo_validation_detail(self, measure_ids, expected_peak=None, filter_mode=0):
    if run_i2_wave_replay_dll is None or _load_i2_dll is None or I2AccumMonitor is None or I2AccumStep is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "i2 replay dll unavailable"}
    if not isinstance(measure_ids, (list, tuple)):
        return {"success": False, "error": "measure_ids must be list"}
    ids = []
    for v in measure_ids:
        try:
            source, mid, _explicit = _i2_validation_parse_measure_ref(v)
            ids.append(_i2_validation_measure_ref(source, mid) if _explicit else str(mid))
        except Exception:
            pass
    if not ids:
        return {"success": False, "error": "no valid measure ids"}
    filter_mode = _i2_validation_filter_mode(filter_mode)
    rows = []
    row_cache = {}
    for ref in ids:
        if ref in row_cache:
            item = dict(row_cache[ref])
        else:
            try:
                item = _i2_validation_fetch_measure_ref(ref)
            except Exception as exc:
                return {"success": False, "error": f"读取记录 {ref} 失败: {exc}"}
            row_cache[ref] = dict(item)
        if not item.get("wave_b64"):
            return {"success": False, "error": f"记录 {ref} 没有 wave_b64"}
        rows.append(item)
    scene = _i2_validation_scene(rows[0] if rows else {})
    detail_label = None
    if rows:
        sid_for_label = _cmp_first_num(rows[0].get("session_id"))
        if sid_for_label is not None:
            detail_label = _i2_validation_label_for_session(int(sid_for_label), scene)
            scene, _detail_expected, label_peak, _detail_single = _i2_validation_apply_label(scene, detail_label)
            if expected_peak in (None, "") and label_peak is not None:
                expected_peak = label_peak
    if expected_peak in (None, ""):
        expected_peak = _i2_validation_expected_peak(scene)
    else:
        try:
            expected_peak = int(expected_peak)
        except Exception:
            expected_peak = None
    lib, _dll_path, _version = _load_i2_dll()
    mon = I2AccumMonitor()
    lib.i2_wave_replay_accum_monitor_reset(ctypes.byref(mon))
    accum = None
    steps = []
    final_trace = None
    for idx, row in enumerate(rows):
        wave = _wave_b64_to_u16_list(row.get("wave_b64"), row.get("freq_raw"), row.get("add_num_wave"))[:1600]
        if accum is None:
            # 16-bit 累加器: 每个 bin cap 到 65535 (跟 FPGA 硬件一致)
            accum = [min(int(v), 65535) for v in wave]
        else:
            n = min(len(accum), len(wave))
            accum = [min(int(accum[i]) + int(wave[i]), 65535) for i in range(n)]
        inp = dict(row)
        inp["db_id"] = row.get("id")
        inp["source_table"] = row.get("__i2_source_table")
        inp["dll_filter_mode"] = filter_mode
        inp["wave_b64"] = _u16_list_to_wave_b64(accum)
        inp["measure_type"] = "history_replay_accum_step"
        inp["accumulated_count"] = idx + 1
        inp["accumulated_measure_ids"] = ids[:idx + 1]
        raw_out = _i2_validation_run_raw_out(
            accum,
            filter_mode,
            _i2_validation_runtime_context(inp),
        )
        step = I2AccumStep()
        # acc_total 跟固件 meas_sync_algo_acc_total 对齐: (seg_idx+1) * 100
        lib.i2_wave_replay_accum_monitor_update(
            ctypes.byref(mon),
            ctypes.byref(raw_out),
            ctypes.c_int32(idx),
            ctypes.c_int32((idx + 1) * 100),
            ctypes.byref(step),
        )
        post_refine_delta = 0
        if int(step.decision) == 1:
            post_refine_delta = _i2_validation_post_accept_refine(lib, accum, raw_out)
        out_map = _i2_validation_out_map_from_raw(raw_out)
        diag = _i2_validation_wave_diag(accum, expected_peak)
        best_slot = int(mon.pk_best_slot)
        if 0 <= best_slot < len(mon.pk_peak_idx):
            pk_best_hit_count = int(mon.pk_hit_count[best_slot])
            pk_best_tail_count = int(mon.pk_tail_count[best_slot])
            pk_best_valid_hit_count = int(mon.pk_valid_hit_count[best_slot])
            pk_best_valid_tail_count = int(mon.pk_valid_tail_count[best_slot])
            pk_best_horizontal_gap = int(mon.pk_last_horizontal_gap[best_slot])
            pk_best_first_margin = int(mon.pk_first_margin[best_slot])
            pk_best_last_margin = int(mon.pk_last_margin[best_slot])
        else:
            pk_best_hit_count = 0
            pk_best_tail_count = 0
            pk_best_valid_hit_count = 0
            pk_best_valid_tail_count = 0
            pk_best_horizontal_gap = 0
            pk_best_first_margin = 0
            pk_best_last_margin = 0
        steps.append({
            "idx": idx + 1,
            "measure_id": _i2_validation_row_ref(row) or str(row.get("id")),
            "decision": i2_accum_decision_name(int(step.decision)),
            "decision_reason": i2_accum_reason_name(int(step.decision_reason)),
            "algo_dist_mm": out_map.get("wave_est_dist_mm"),
            "peak_index": out_map.get("peak_index"),
            "score": out_map.get("final_score"),
            "z_like": out_map.get("z_like"),
            "multi_peak_ratio_x100": out_map.get("multi_peak_ratio_x100"),
            "stable_count": int(step.stable_count),
            "candidate_count": out_map.get("candidate_count"),
            "selected_candidate": out_map.get("selected_candidate"),
            "candidates": out_map.get("candidates") or [],
            "reject_reason": out_map.get("reject_reason"),
            "final_gate": out_map.get("final_gate"),
            "post_refine_delta": post_refine_delta,
            "amp_score_consistency": int(step.amp_score_consistency),
            "amp_score_trend": int(step.amp_score_trend),
            "amp_score_dominance": int(step.amp_score_dominance),
            "amp_score_z": int(step.amp_score_z),
            "amp_track_score": int(step.amp_track_score),
            "pk_best_peak_idx": int(step.pk_best_peak_idx),
            "pk_best_score": int(step.pk_best_score),
            "pk_second_peak_idx": int(step.pk_second_peak_idx),
            "pk_second_score": int(step.pk_second_score),
            "pk_score_gap": int(step.pk_score_gap),
            "pk_score_ratio_x100": int(step.pk_score_ratio_x100),
            "pk_best_hit_count": pk_best_hit_count,
            "pk_best_tail_count": pk_best_tail_count,
            "pk_best_valid_hit_count": pk_best_valid_hit_count,
            "pk_best_valid_tail_count": pk_best_valid_tail_count,
            "pk_best_horizontal_gap": pk_best_horizontal_gap,
            "pk_best_first_margin": pk_best_first_margin,
            "pk_best_last_margin": pk_best_last_margin,
            "target_signal_exists": diag.get("target_signal_exists"),
            "target_peak_z": diag.get("target_peak_z"),
            "global_peak_bin": diag.get("global_peak_bin"),
            "global_peak_z": diag.get("global_peak_z"),
            "wave": [max(0, min(65535, int(v))) for v in accum[:1600]],
        })
    if accum is None:
        accum = []
    final_result = dict(rows[-1])
    final_result["db_id"] = rows[-1].get("id")
    final_result["source_table"] = rows[-1].get("__i2_source_table")
    final_result["dll_filter_mode"] = filter_mode
    final_result["wave_b64"] = _u16_list_to_wave_b64(accum)
    final_result["measure_type"] = "history_replay_accum"
    final_result["accumulated_count"] = len(ids)
    final_result["accumulated_measure_ids"] = ids
    try:
        final_trace = _build_i2_algo_trace(final_result, source="i2_algo_validation_detail")
    except Exception:
        final_trace = None
    best_step = None
    best_score = None
    for item in steps:
        score = 0
        try:
            score += int(float(item.get("score") or 0)) * 10
        except Exception:
            pass
        try:
            score += int(float(item.get("target_peak_z") or 0) * 20)
        except Exception:
            pass
        if item.get("final_gate"):
            score += 200
        if item.get("target_signal_exists"):
            score += 300
        if item.get("decision") == "accept":
            score += 500
        if best_score is None or score > best_score:
            best_score = score
            best_step = item.get("idx")
    return {
        "success": True,
        "scene": scene,
        "label": detail_label or {},
        "measure_ids": ids,
        "expected_peak": expected_peak,
        **_i2_validation_algo_meta(filter_mode),
        "best_step_idx": best_step,
        "steps": steps,
        "final_diag": _i2_validation_wave_diag(accum, expected_peak),
        "final_wave": [max(0, min(65535, int(v))) for v in accum[:1600]],
        "trace": final_trace,
    }


# ---------------------------------------------------------------------------
# i2 算法验证历史快照: 每次"运行验证"自动落一份 result, 支持收藏/删除/切换.
# 文件位置: <i2_debug.db parent>/i2_algo_validation_history/<id>.json
# ---------------------------------------------------------------------------
def _i2_validation_history_dir():
    try:
        dbp = _ddb_call("db_path")
        base_str = dbp if isinstance(dbp, str) else (
            (dbp or {}).get("path") or (dbp or {}).get("db_path") or "data/i2_debug.db"
        )
    except Exception:
        base_str = "data/i2_debug.db"
    base_dir = Path(base_str).parent
    out = base_dir / "i2_algo_validation_history"
    try:
        out.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return out


def _i2_validation_history_summary(payload):
    p = payload or {}
    rate = p.get("rate")
    if not isinstance(rate, (int, float)):
        try:
            total = int(p.get("total") or 0)
            passed = int(p.get("passed") or 0)
            rate = round(100.0 * passed / total, 1) if total > 0 else 0.0
        except Exception:
            rate = 0.0
    return {
        "id": p.get("id"),
        "saved_at": p.get("saved_at"),
        "label": p.get("label") or "",
        "pinned": bool(p.get("pinned")),
        "algo_version": p.get("algo_version") or "",
        "algo_build_stamp": p.get("algo_build_stamp") or "",
        "algo_summary": p.get("algo_summary") or "",
        "algo_filter_mode": p.get("algo_filter_mode"),
        "session_count": len(p.get("session_results") or p.get("sessions") or []) or len(p.get("session_ids") or []),
        "session_ids": list(p.get("session_ids") or []),
        "trial_total": p.get("trial_total"),
        "rate": rate,
        "total": p.get("total"),
        "passed": p.get("passed"),
        "failure_total": p.get("failure_total"),
        "max_accum": p.get("max_accum"),
        "random_count": p.get("random_count"),
        "random_mode": p.get("random_mode"),
        "seed": p.get("seed"),
    }


def _i2_validation_history_file(snap_id):
    safe = "".join(ch for ch in str(snap_id) if ch.isalnum() or ch in ("_", "-"))
    if not safe:
        return None
    return _i2_validation_history_dir() / (safe + ".json")


def i2_algo_validation_history_list(self, include_payload=False, limit=200):
    out = []
    d = _i2_validation_history_dir()
    try:
        files = sorted(d.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except Exception as exc:
        return {"success": False, "error": f"读取历史目录失败: {exc}", "items": []}
    try:
        lim = max(1, min(2000, int(limit or 200)))
    except Exception:
        lim = 200
    for path in files[:lim]:
        try:
            with open(path, "r", encoding="utf-8") as fp:
                payload = json.load(fp)
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        item = _i2_validation_history_summary(payload)
        if include_payload:
            item["payload"] = payload
        out.append(item)
    return {"success": True, "items": out}


def i2_algo_validation_history_get(self, snap_id):
    path = _i2_validation_history_file(snap_id)
    if path is None or not path.exists():
        return {"success": False, "error": f"找不到历史: {snap_id}"}
    try:
        with open(path, "r", encoding="utf-8") as fp:
            payload = json.load(fp)
    except Exception as exc:
        return {"success": False, "error": f"读取历史失败: {exc}"}
    return {"success": True, "payload": payload}


def i2_algo_validation_history_save(self, payload=None, label=None):
    if not isinstance(payload, dict):
        return {"success": False, "error": "payload 不能为空"}
    snap_id = str(payload.get("id") or "")
    if not snap_id:
        snap_id = time.strftime("snap_%Y%m%d_%H%M%S")
        suffix = 0
        while _i2_validation_history_file(snap_id) and _i2_validation_history_file(snap_id).exists():
            suffix += 1
            snap_id = time.strftime("snap_%Y%m%d_%H%M%S") + f"_{suffix}"
    path = _i2_validation_history_file(snap_id)
    if path is None:
        return {"success": False, "error": "id 非法"}
    payload = dict(payload)
    payload["id"] = snap_id
    if label is not None:
        payload["label"] = str(label)
    payload.setdefault("label", "")
    payload.setdefault("pinned", False)
    payload["saved_at"] = payload.get("saved_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(path, "w", encoding="utf-8") as fp:
            json.dump(payload, fp, ensure_ascii=False)
    except Exception as exc:
        return {"success": False, "error": f"写入失败: {exc}"}
    return {"success": True, "item": _i2_validation_history_summary(payload)}


def i2_algo_validation_history_delete(self, snap_id):
    path = _i2_validation_history_file(snap_id)
    if path is None:
        return {"success": False, "error": "id 非法"}
    if not path.exists():
        return {"success": True, "deleted": False}
    try:
        path.unlink()
    except Exception as exc:
        return {"success": False, "error": f"删除失败: {exc}"}
    return {"success": True, "deleted": True}


def i2_algo_validation_history_pin(self, snap_id, pinned=True, label=None):
    path = _i2_validation_history_file(snap_id)
    if path is None or not path.exists():
        return {"success": False, "error": f"找不到历史: {snap_id}"}
    try:
        with open(path, "r", encoding="utf-8") as fp:
            payload = json.load(fp)
    except Exception as exc:
        return {"success": False, "error": f"读取失败: {exc}"}
    payload["pinned"] = bool(pinned)
    if label is not None:
        payload["label"] = str(label)
    try:
        with open(path, "w", encoding="utf-8") as fp:
            json.dump(payload, fp, ensure_ascii=False)
    except Exception as exc:
        return {"success": False, "error": f"写入失败: {exc}"}
    return {"success": True, "item": _i2_validation_history_summary(payload)}


# ---------------------------------------------------------------------------
# i2 精度验证/残差拟合 RPC
# 从 range_snapshots 读取原始波形, 回放当前 DLL 算法, 再对 true - algo 做拟合.
# ---------------------------------------------------------------------------

def _i2_accuracy_true_mm(row, manual_true=None, true_unit="mm", slipway_offset=0.0):
    for key in ("__i2_true_mm", "true_mm_override", "manual_true_mm"):
        value = _cmp_num((row or {}).get(key))
        if value is not None and value > 0:
            return value
    manual = _cmp_num(manual_true)
    if manual is not None and manual > 0:
        unit = str(true_unit or "mm").lower()
        return manual * 1000.0 if unit in ("m", "meter", "meters") else manual
    for key in ("actual_pos_mm", "target_mm"):
        value = _cmp_num((row or {}).get(key))
        if value is not None and value > 0:
            return value + float(slipway_offset or 0.0)
    return None


def _i2_accuracy_truth_value(value, unit="mm"):
    num = _cmp_num(value)
    if num is None or num <= 0:
        return None
    u = str(unit or "mm").strip().lower()
    return float(num) * 1000.0 if u in ("m", "meter", "meters") else float(num)


def _i2_accuracy_bool(value, default=False):
    if value is None:
        return bool(default)
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "y", "on", "是", "开"):
        return True
    if text in ("0", "false", "no", "n", "off", "否", "关"):
        return False
    return bool(default)


def _i2_accuracy_stage_override(value):
    if value in (None, ""):
        return None
    text = str(value).strip().lower()
    if text.startswith("s"):
        text = text[1:]
    num = _cmp_num(text)
    if num is None:
        return None
    stage = int(num)
    if stage < 0:
        return 0
    if stage > 2:
        return 2
    return stage


def _i2_accuracy_source_table(value):
    text = str(value or "auto").strip().lower()
    aliases = {
        "": "auto",
        "auto": "auto",
        "debug": "debug_measures",
        "measure": "debug_measures",
        "measures": "debug_measures",
        "debug_measure": "debug_measures",
        "debug_measures": "debug_measures",
        "range": "range_snapshots",
        "snapshot": "range_snapshots",
        "snapshots": "range_snapshots",
        "range_snapshot": "range_snapshots",
        "range_snapshots": "range_snapshots",
    }
    return aliases.get(text, "auto")


def _i2_accuracy_parse_distance_token(token):
    text = str(token or "").strip().lower()
    if not text:
        return None, "mm"
    unit = "mm"
    if text.endswith("mm"):
        text = text[:-2].strip()
        unit = "mm"
    elif text.endswith("m"):
        text = text[:-1].strip()
        unit = "m"
    return _cmp_num(text), unit


def _i2_accuracy_parse_extra_distance_line(line):
    text = str(line or "").strip()
    if not text:
        return None
    for old, new in (("，", ","), ("；", ","), (";", ","), ("|", ","), ("@", ","), (":", ","), ("=", ",")):
        text = text.replace(old, new)
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if len(parts) < 2:
        parts = [p.strip() for p in text.split() if p.strip()]
    if len(parts) < 2:
        return None
    sid = _cmp_num(parts[0])
    dist, unit = _i2_accuracy_parse_distance_token(parts[1])
    if sid is None or dist is None:
        return None
    source_table = "auto"
    stage = None
    include_failed = False
    for part in parts[2:]:
        low = str(part).strip().lower()
        if low in ("m", "mm", "meter", "meters"):
            unit = low
            continue
        if low in ("debug", "debug_measures", "measure", "measures", "range", "range_snapshots", "snapshot", "snapshots", "auto"):
            source_table = low
            continue
        if low in ("all", "include_failed", "failed", "失败", "全量"):
            include_failed = True
            continue
        st = _i2_accuracy_stage_override(low)
        if st is not None:
            stage = st
    return {
        "session_id": int(sid),
        "true_distance": float(dist),
        "true_unit": unit,
        "source_table": source_table,
        "stage": stage,
        "include_failed": include_failed,
    }


def _i2_accuracy_extra_distance_specs(extra_distance_sessions):
    raw_items = extra_distance_sessions
    if raw_items in (None, ""):
        return []
    if isinstance(raw_items, str):
        raw_items = [item for item in raw_items.replace("；", "\n").replace(";", "\n").splitlines() if item.strip()]
    if not isinstance(raw_items, list):
        return []
    specs = []
    for item in raw_items:
        if isinstance(item, str):
            parsed = _i2_accuracy_parse_extra_distance_line(item)
            if parsed is None:
                continue
            item = parsed
        if not isinstance(item, dict):
            continue
        sid = _cmp_first_num(item.get("session_id"), item.get("sessionId"), item.get("id"))
        unit = item.get("true_unit", item.get("trueUnit", item.get("unit", "mm")))
        true_mm = _cmp_first_num(item.get("true_mm"), item.get("trueMm"), item.get("actual_mm"), item.get("actualMm"))
        if true_mm is None:
            true_mm = _i2_accuracy_truth_value(
                _cmp_first_num(item.get("true_distance"), item.get("trueDistance"), item.get("distance"), item.get("actual_distance"), item.get("actualDistance")),
                unit,
            )
        if sid is None or true_mm is None or true_mm <= 0:
            continue
        specs.append({
            "session_id": int(sid),
            "true_mm": float(true_mm),
            "source_table": _i2_accuracy_source_table(item.get("source_table", item.get("sourceTable", item.get("table", item.get("source", "auto"))))),
            "stage": _i2_accuracy_stage_override(item.get("stage", item.get("stage_id", item.get("stageId")))),
            "include_failed": _i2_accuracy_bool(item.get("include_failed", item.get("includeFailed")), False),
            "label": item.get("label") or item.get("note") or "",
        })
    return specs


I2_ACCURACY_BASELINES = {"firmware", "dll_est", "dll_uncal", "dll_raw", "point_linear", "stage_point_linear"}
I2_ACCURACY_TARGET_COMP_EXPORT_BASELINES = {"dll_uncal", "dll_raw"}
I2_ACCURACY_FINE_FREQ_GROUP_MODES = {"stage_freq_2k", "stage_freq_1k", "stage_freq_500"}
I2_ACCURACY_RUNTIME_GROUP_MODES = {"stage", "stage_freq"} | I2_ACCURACY_FINE_FREQ_GROUP_MODES
I2_ACCURACY_FIT_GROUP_MODES = {
    "global", "stage", "stage_freq", "stage_base_distance", "stage_freq_base_distance",
    "stage_signal", "stage_freq_signal", "stage_distance", "stage_acc",
    "target", "stage_target", "target_point", "stage_target_point",
} | I2_ACCURACY_FINE_FREQ_GROUP_MODES


def _i2_accuracy_baseline_label(baseline):
    key = str(baseline or "dll_uncal").strip().lower()
    labels = {
        "firmware": "固件distance",
        "dll_est": "DLL最终距(cal/已补偿)",
        "dll_uncal": "DLL物理对齐base(补偿前)",
        "dll_raw": "DLL物理对齐base(补偿前)",
        "point_linear": "物理对齐(同K全局b)",
        "stage_point_linear": "物理对齐(同K分阶段b)",
    }
    return labels.get(key, labels["dll_uncal"])


def _i2_accuracy_baseline_mm(row, out_map, baseline):
    row = row or {}
    out_map = out_map or {}
    key = str(baseline or "dll_uncal").strip().lower()
    if key == "dll_est":
        return _cmp_first_num(out_map.get("wave_est_dist_mm"), out_map.get("distance_mm"))
    if key == "dll_raw":
        return _cmp_first_num(out_map.get("wave_est_uncal_dist_mm"), out_map.get("wave_raw_uncal_dist_mm"), out_map.get("uncal_dist_mm"))
    if key == "dll_uncal":
        return _cmp_first_num(out_map.get("wave_est_uncal_dist_mm"), out_map.get("wave_raw_uncal_dist_mm"), out_map.get("uncal_dist_mm"))
    if key in ("point_linear", "stage_point_linear"):
        # Provisional baseline only. The real point-line baseline is fitted after
        # train/test split; if the point fit is not valid, keep firmware distance.
        return _cmp_norm_i2_mm(row.get("distance_mm"))
    return _cmp_norm_i2_mm(row.get("distance_mm"))


def _i2_accuracy_firmware_mm(row, out_map=None):
    row = row or {}
    out_map = out_map or {}
    return _cmp_first_num(
        _cmp_norm_i2_mm(row.get("distance_mm")),
        out_map.get("distance_mm"),
        out_map.get("wave_est_dist_mm"),
    )


def _i2_accuracy_error_from_distance(mm_value, true_mm):
    value = _cmp_num(mm_value)
    truth = _cmp_num(true_mm)
    if value is None or truth is None:
        return None
    return round(float(value) - float(truth), 3)


def _i2_accuracy_set_base_error_fields(rec):
    if not isinstance(rec, dict):
        return rec
    base_error = _i2_accuracy_error_from_distance(rec.get("base_mm", rec.get("algo_mm")), rec.get("true_mm"))
    if base_error is not None:
        rec["base_error_mm"] = base_error
        rec["residual_mm"] = round(-float(base_error), 3)
        rec["raw_error_mm"] = base_error
    fw_error = _i2_accuracy_error_from_distance(rec.get("firmware_mm"), rec.get("true_mm"))
    if fw_error is not None:
        rec["firmware_error_mm"] = fw_error
    return rec


def _i2_accuracy_record_common_errors(rec, true_mm, firmware_mm, base_mm):
    if not isinstance(rec, dict):
        return rec
    rec["firmware_error_mm"] = _i2_accuracy_error_from_distance(firmware_mm, true_mm)
    rec["base_error_mm"] = _i2_accuracy_error_from_distance(base_mm, true_mm)
    if rec.get("base_error_mm") is not None:
        rec["residual_mm"] = round(-float(rec["base_error_mm"]), 3)
        rec["raw_error_mm"] = rec["base_error_mm"]
    return rec


def _i2_accuracy_point_mode(point_mode=None):
    key = str(point_mode or "pickoff").strip().lower()
    aliases = {
        "front": "front",
        "front_x10": "front",
        "leading": "front",
        "leading_edge": "front",
        "前沿": "front",
        "peak": "peak",
        "peak_index": "peak",
        "peak_pos": "peak",
        "峰值": "peak",
        "峰位": "peak",
        "pickoff": "pickoff",
        "auto": "pickoff",
        "default": "pickoff",
        "": "pickoff",
    }
    return aliases.get(key, "pickoff")


def _i2_accuracy_point_mode_label(point_mode=None):
    mode = _i2_accuracy_point_mode(point_mode)
    return {
        "front": "前沿 front_x10/10",
        "peak": "峰值 peak_x10/10",
        "pickoff": "算法pickoff",
    }.get(mode, "算法pickoff")


def _i2_accuracy_raw_point(row=None, out_map=None, point_mode=None):
    row = row or {}
    out_map = out_map or {}
    mode = _i2_accuracy_point_mode(point_mode)
    if mode == "front":
        front_x10 = _cmp_first_num(out_map.get("front_x10"), row.get("front_x10"))
        if front_x10 is not None and front_x10 > 0:
            return float(front_x10) / 10.0
        return None
    if mode == "peak":
        peak_x10 = _cmp_first_num(out_map.get("peak_x10"), row.get("peak_x10"))
        if peak_x10 is not None and peak_x10 > 0:
            return float(peak_x10) / 10.0
        peak = _cmp_first_num(out_map.get("peak_index"), row.get("peak_index"), row.get("peak_pos"))
        if peak is not None and peak > 0:
            return float(peak)
        return None
    pickoff_x10 = _cmp_first_num(out_map.get("pickoff_x10"), row.get("pickoff_x10"))
    if pickoff_x10 is not None and pickoff_x10 > 0:
        return float(pickoff_x10) / 10.0
    front_x10 = _cmp_first_num(out_map.get("front_x10"), row.get("front_x10"))
    if front_x10 is not None and front_x10 > 0:
        return float(front_x10) / 10.0
    peak = _cmp_first_num(out_map.get("peak_index"), row.get("peak_index"), row.get("peak_pos"))
    if peak is not None and peak > 0:
        return float(peak)
    return None


_I2_PHYS_K_M_PER_POINT = 2.143447740
_I2_PHYS_K_MM_PER_POINT = _I2_PHYS_K_M_PER_POINT * 1000.0


def _i2_accuracy_phys_k_confirmation():
    return {
        "k_m_per_point": _I2_PHYS_K_M_PER_POINT,
        "k_mm_per_point": _I2_PHYS_K_MM_PER_POINT,
        "shared_by_stage": True,
        "formula": "base_mm = b_stage_mm + K_mm_per_point * raw_point",
        "raw_point": "可选: front_x10/10 或 peak_x10/10/peak_index；默认pickoff_x10/10后备兼容",
        "b_fit": "b_stage_mm = mean(true_mm - K_mm_per_point * raw_point)",
        "confirmed_by": "S2滑台近点 + debug session #128 远点1256m",
        "far_point": {
            "true_m": 1256.0,
            "front_x10_values": [5900, 5887],
            "raw_point_avg": 589.35,
        },
        "s2_near_far_fit": {
            "k_m_per_point": 2.143447740,
            "b2_m": -7.228907,
            "far_error_mm": 12.0,
            "near_far_mae_mm": 73.8,
            "near_far_max_abs_mm": 217.3,
        },
        "note": "K由物理斜率确认后锁定；S0/S1/S2只允许b不同，freq/pulse只进入后续残差补偿。",
    }


def _i2_accuracy_fit_point_offset_fixed_k(rows, slope_mm_per_point):
    points = []
    truths = []
    offsets = []
    for rec in rows or []:
        point = _cmp_num(rec.get("raw_point"))
        true_mm = _cmp_num(rec.get("true_mm"))
        if point is None or point <= 0 or true_mm is None:
            continue
        point = float(point)
        true_mm = float(true_mm)
        points.append(point)
        truths.append(true_mm)
        offsets.append(true_mm - float(slope_mm_per_point) * point)
    if not offsets:
        return None
    offset = sum(offsets) / len(offsets)
    corr = _i2_accuracy_pearson(points, truths)
    return {
        "offset_mm": offset,
        "slope_mm_per_point": float(slope_mm_per_point),
        "k_m_per_point": float(slope_mm_per_point) / 1000.0,
        "corr": round(float(corr), 6) if corr is not None else None,
        "count": len(offsets),
        "point_min": round(min(points), 4),
        "point_max": round(max(points), 4),
        "true_min_mm": round(min(truths), 4),
        "true_max_mm": round(max(truths), 4),
        "offset_method": "mean(true_mm - K * raw_point)",
        "fixed_slope": True,
    }


def _i2_accuracy_fit_point_line(rows, ridge=0.0):
    x_rows = []
    y_vals = []
    for rec in rows or []:
        point = _cmp_num(rec.get("raw_point"))
        true_mm = _cmp_num(rec.get("true_mm"))
        if point is None or point <= 0 or true_mm is None:
            continue
        x_rows.append([1.0, float(point)])
        y_vals.append(float(true_mm))
    if len(x_rows) < 2:
        return None
    points = [x[1] for x in x_rows]
    truths = list(y_vals)
    if max(points) - min(points) < 1e-6:
        return None
    if max(truths) - min(truths) < 3000.0:
        return None
    coeffs = _i2_accuracy_solve_linear(x_rows, y_vals, ridge)
    if len(coeffs) < 2:
        return None
    corr = _i2_accuracy_pearson(points, truths)
    slope = float(coeffs[1])
    # Guard against fitting random/phase-wrapped candidate points as the physical
    # sampling bin. The confirmed physical K used by stage_point_linear is
    # 2143.447740 mm/point; values outside this broad band need a dedicated
    # unwrapping model first.
    if corr is None or abs(corr) < 0.6:
        return None
    if slope < 500.0 or slope > 5000.0:
        return None
    return {
        "offset_mm": float(coeffs[0]),
        "slope_mm_per_point": slope,
        "corr": round(float(corr), 6),
        "count": len(x_rows),
        "point_min": round(min(points), 4),
        "point_max": round(max(points), 4),
        "true_min_mm": round(min(truths), 4),
        "true_max_mm": round(max(truths), 4),
    }


def _i2_accuracy_apply_base_formula(records, train_set, baseline, ridge=0.001, point_mode=None):
    baseline = str(baseline or "firmware").strip().lower()
    point_mode = _i2_accuracy_point_mode(point_mode)
    k_info = _i2_accuracy_phys_k_confirmation()
    if baseline not in ("point_linear", "stage_point_linear"):
        return {
            "mode": baseline,
            "applied": False,
            "formula": "base_mm = current algorithm/firmware baseline",
            "reference": k_info,
        }
    train_rows = [rec for idx, rec in enumerate(records or []) if idx in (train_set or set())]
    global_line = _i2_accuracy_fit_point_offset_fixed_k(train_rows, _I2_PHYS_K_MM_PER_POINT)
    if global_line is None:
        global_line = _i2_accuracy_fit_point_offset_fixed_k(records or [], _I2_PHYS_K_MM_PER_POINT)
    if global_line is None:
        return {
            "mode": baseline,
            "applied": False,
            "reason": "fixed-K physical alignment failed; need valid raw_point and true distance",
            "fallback": "current baseline distance",
            "reference": k_info,
        }

    stage_lines = {}
    if baseline == "stage_point_linear":
        stages = sorted({int(_cmp_num(r.get("stage")) or 0) for r in records or []})
        for stage in stages:
            rows = [r for r in train_rows if int(_cmp_num(r.get("stage")) or 0) == stage]
            line = _i2_accuracy_fit_point_offset_fixed_k(rows, _I2_PHYS_K_MM_PER_POINT)
            if line is None:
                line = dict(global_line)
                line["source"] = "global_fallback"
            else:
                line["source"] = "stage_b_only"
            stage_lines[str(stage)] = line

    for rec in records or []:
        point = _cmp_num(_i2_accuracy_raw_point(rec, rec, point_mode))
        if point is not None:
            rec["raw_point"] = point
        else:
            point = _cmp_num(rec.get("raw_point"))
        if point is None:
            continue
        if baseline == "stage_point_linear":
            stage = str(int(_cmp_num(rec.get("stage")) or 0))
            line = stage_lines.get(stage) or global_line
        else:
            line = global_line
        base_mm = float(line.get("offset_mm") or 0.0) + float(line.get("slope_mm_per_point") or 0.0) * float(point)
        if base_mm < 0:
            base_mm = 0.0
        rec["base_mm"] = round(base_mm, 3)
        rec["algo_mm"] = round(base_mm, 3)
        rec["physical_point_mode"] = point_mode
        _i2_accuracy_set_base_error_fields(rec)
        rec["base_formula_source"] = line.get("source") or ("stage" if baseline == "stage_point_linear" else "global")
        rec["features"] = _i2_accuracy_row_features(rec, rec, base_mm)

    return {
        "mode": baseline,
        "applied": True,
        "formula": "base_mm = b_stage_mm + 2143.447740 * raw_point",
        "formula_detail": "K=2143.447740mm/point is shared by S0/S1/S2; only b_stage_mm is fitted per stage.",
        "k_m_per_point": _I2_PHYS_K_M_PER_POINT,
        "k_mm_per_point": _I2_PHYS_K_MM_PER_POINT,
        "slope_locked": True,
        "shared_k": True,
        "physical_point_mode": point_mode,
        "point_source": _i2_accuracy_point_mode_label(point_mode),
        "reference": k_info,
        "confirmation": k_info,
        "offset_method": "b_stage_mm = mean(true_mm - 2143.447740 * raw_point)",
        "global": {
            **{k: round(v, 6) if isinstance(v, float) else v for k, v in global_line.items()},
            "source": "global",
        },
        "stages": {
            key: {k: round(v, 6) if isinstance(v, float) else v for k, v in line.items()}
            for key, line in stage_lines.items()
        },
    }


def _i2_accuracy_apply_frozen_base_formula(records, base_formula):
    base_formula = base_formula if isinstance(base_formula, dict) else {}
    baseline = str(base_formula.get("mode") or "").strip().lower()
    if not base_formula.get("applied") or baseline not in ("point_linear", "stage_point_linear"):
        return False
    global_line = base_formula.get("global") if isinstance(base_formula.get("global"), dict) else {}
    stage_lines = base_formula.get("stages") if isinstance(base_formula.get("stages"), dict) else {}
    point_mode = _i2_accuracy_point_mode(base_formula.get("physical_point_mode") or base_formula.get("point_mode"))
    applied = 0
    for rec in records or []:
        point = _cmp_num(rec.get("raw_point"))
        if point is None:
            continue
        if baseline == "stage_point_linear":
            stage = str(int(_cmp_num(rec.get("stage")) or 0))
            line = stage_lines.get(stage) if isinstance(stage_lines.get(stage), dict) else global_line
        else:
            line = global_line
        slope = _cmp_num(line.get("slope_mm_per_point") if isinstance(line, dict) else None)
        offset = _cmp_num(line.get("offset_mm") if isinstance(line, dict) else None)
        if slope is None or offset is None:
            continue
        base_mm = max(0.0, float(offset) + float(slope) * float(point))
        rec["base_mm"] = round(base_mm, 3)
        rec["algo_mm"] = round(base_mm, 3)
        rec["physical_point_mode"] = point_mode
        rec["base_formula_source"] = (line or {}).get("source") or ("stage_frozen" if baseline == "stage_point_linear" else "global_frozen")
        _i2_accuracy_set_base_error_fields(rec)
        rec["features"] = _i2_accuracy_row_features(rec, rec, base_mm)
        applied += 1
    return applied > 0


def _i2_accuracy_freq_family(freq):
    f = _cmp_num(freq) or 0.0
    if f <= 0:
        return "freq?"
    if f < 3000:
        return "2k"
    if f < 10000:
        return "3-10k"
    return ">=10k"


def _i2_accuracy_freq_bin_key(freq, step_raw):
    f = _cmp_num(freq)
    try:
        step = int(step_raw or 1000)
    except Exception:
        step = 1000
    step = max(1, step)
    if f is None or f <= 0:
        return "freq?"
    lo = int(max(0, math.floor(float(f) / float(step)) * step))
    hi = lo + step
    return f"f{lo}-{hi}"


def _i2_accuracy_freq_step_for_group_mode(group_mode):
    mode = str(group_mode or "").strip().lower()
    if mode == "stage_freq_2k":
        return 2000
    if mode == "stage_freq_1k":
        return 1000
    if mode == "stage_freq_500":
        return 500
    return None


def _i2_accuracy_group_mode_has_freq(group_mode):
    mode = str(group_mode or "").strip().lower()
    return mode in ("stage_freq", "stage_freq_base_distance", "stage_freq_signal") or mode in I2_ACCURACY_FINE_FREQ_GROUP_MODES


def _i2_accuracy_reflectance_key(value):
    text = str(value if value is not None else "").strip()
    if not text:
        return "R?"
    num = _cmp_num(text)
    if num is not None:
        if abs(num - round(num)) < 1e-6:
            return f"R{int(round(num))}"
        return f"R{num:g}"
    return f"R{text}"


def _i2_accuracy_reflectance_label(key):
    text = str(key or "R?").strip()
    if text.startswith("R"):
        text = text[1:] or "?"
    return f"{text}靶"


def _i2_accuracy_point_key(mm):
    value = _cmp_num(mm)
    if value is None:
        return "P?"
    return f"P{int(round(value))}"


def _i2_accuracy_point_label(key):
    text = str(key or "P?").strip()
    if text.startswith("P"):
        text = text[1:]
    value = _cmp_num(text)
    if value is None:
        return "?m"
    if abs(value % 1000.0) < 1e-6:
        return f"{value / 1000.0:g}m"
    return f"{value / 1000.0:.3f}m"


def _i2_accuracy_target_key(row, true_mm):
    row = row or {}
    return _i2_accuracy_reflectance_key(row.get("reflectance"))


def _i2_accuracy_target_point_key(row, true_mm):
    row = row or {}
    point = _cmp_first_num(row.get("actual_pos_mm"), row.get("target_mm"), true_mm)
    return f"{_i2_accuracy_reflectance_key(row.get('reflectance'))}|{_i2_accuracy_point_key(point)}"


def _i2_accuracy_runtime_distance_bucket(mm):
    value = _cmp_num(mm)
    if value is None or value <= 0:
        return "base?"
    bucket = int(max(0.0, float(value)) // 10000) * 10
    return f"{bucket}-{bucket + 10}m"


def _i2_accuracy_signal_bucket(features):
    value = _cmp_num((features or {}).get("signal_k"))
    if value is None:
        return "sig?"
    if value < 2.0:
        return "sig<2k"
    if value < 10.0:
        return "sig2-10k"
    return "sig>=10k"


def _i2_accuracy_group_key(row, true_mm, group_mode, base_mm=None, features=None):
    row = row or {}
    mode = str(group_mode or "global").strip().lower()
    stage = int(_cmp_first_num(row.get("stage")) or 0)
    if mode == "global":
        return "all"
    if mode == "stage_freq":
        return f"S{stage}|{_i2_accuracy_freq_family(row.get('freq_raw'))}"
    freq_step = _i2_accuracy_freq_step_for_group_mode(mode)
    if freq_step:
        return f"S{stage}|{_i2_accuracy_freq_bin_key(row.get('freq_raw'), freq_step)}"
    if mode == "stage_base_distance":
        return f"S{stage}|{_i2_accuracy_runtime_distance_bucket(base_mm)}"
    if mode == "stage_freq_base_distance":
        return f"S{stage}|{_i2_accuracy_freq_family(row.get('freq_raw'))}|{_i2_accuracy_runtime_distance_bucket(base_mm)}"
    if mode == "stage_signal":
        return f"S{stage}|{_i2_accuracy_signal_bucket(features)}"
    if mode == "stage_freq_signal":
        return f"S{stage}|{_i2_accuracy_freq_family(row.get('freq_raw'))}|{_i2_accuracy_signal_bucket(features)}"
    if mode == "stage_distance":
        bucket = int(max(0.0, float(true_mm or 0.0)) // 10000) * 10
        return f"S{stage}|{bucket}-{bucket + 10}m"
    if mode == "stage_acc":
        acc = int(_cmp_first_num(row.get("add_num_wave"), row.get("actual_seg_count")) or 0)
        return f"S{stage}|acc{acc}"
    if mode in ("target", "reflectance"):
        return _i2_accuracy_target_key(row, true_mm)
    if mode in ("stage_target", "stage_reflectance"):
        return f"S{stage}|{_i2_accuracy_target_key(row, true_mm)}"
    if mode == "target_point":
        return _i2_accuracy_target_point_key(row, true_mm)
    if mode == "stage_target_point":
        return f"S{stage}|{_i2_accuracy_target_point_key(row, true_mm)}"
    return f"S{stage}"


def _i2_accuracy_group_label(group_key):
    key = str(group_key or "all")
    if key == "all":
        return "全局"
    parts = []
    for item in key.split("|"):
        if item.startswith("R"):
            parts.append(_i2_accuracy_reflectance_label(item))
        elif item.startswith("P"):
            parts.append(_i2_accuracy_point_label(item))
        else:
            parts.append(item)
    return " / ".join(parts)


def _i2_accuracy_pick_ld(row, out_map):
    row = row or {}
    out_map = out_map or {}
    return _cmp_first_num(
        row.get("ld_vol"), row.get("ld_v"), row.get("ld_voltage"), row.get("tx_vol"), row.get("tx_v"), row.get("tx_voltage"),
        out_map.get("ld_vol"), out_map.get("ld_v"), out_map.get("ld_voltage"), out_map.get("tx_vol"), out_map.get("tx_v"),
    )


def _i2_accuracy_row_features(row, out_map, base_mm, point_mode=None):
    row = row or {}
    out_map = out_map or {}
    # Runtime compensation uses a coherent feature contract:
    # waveform -> shared algo replay -> freq/pulse -> residual correction.
    # Keep these two inputs identical to i2_tof_target_comp_runtime_mm():
    # freq_raw comes from runtime context, pulse_width comes from runtime context
    # when the protocol/database provided it, otherwise falls back to the C output.
    freq = _cmp_first_num(out_map.get("runtime_freq_raw"), out_map.get("freq_raw"), row.get("freq_raw")) or 0.0
    pulse = _cmp_first_num(out_map.get("runtime_pulse_width"), row.get("pulse_width"), out_map.get("pulse_width")) or 0.0
    dfreq5000_k = (float(freq) - 5000.0) / 1000.0
    dpulse500_100 = (float(pulse) - 500.0) / 100.0
    front_x10 = _cmp_first_num(out_map.get("front_x10"), row.get("front_x10")) or 0.0
    front_bin = front_x10 / 10.0 if front_x10 else 0.0
    raw_point = _i2_accuracy_raw_point(row, out_map, point_mode) or 0.0
    peak = _cmp_first_num(out_map.get("peak_index"), row.get("peak_pos")) or 0.0
    peak_val = _cmp_first_num(out_map.get("peak_val"), out_map.get("amplitude"), row.get("peak_val")) or 0.0
    noise = _cmp_first_num(out_map.get("noise_med"), out_map.get("noise_max"), row.get("noise_max")) or 0.0
    signal = _i2_signal_norm100(row, out_map)
    if signal is None:
        signal = 0.0
    z_like = _cmp_first_num(out_map.get("z_like")) or 0.0
    acc = _cmp_first_num(row.get("add_num_wave"), row.get("actual_seg_count")) or 0.0
    apd = _cmp_first_num(row.get("apd_vol"), row.get("apd_voltage"), out_map.get("apd_vol")) or 0.0
    ld = _i2_accuracy_pick_ld(row, out_map) or 0.0
    width = _cmp_first_num(out_map.get("candidate_width_x100"), out_map.get("pulse_width"), row.get("pulse_width")) or 0.0
    gap = peak - front_bin if peak and front_bin else 0.0
    return {
        "base_m": (base_mm or 0.0) / 1000.0,
        "raw_point_100": raw_point / 100.0,
        "freq_k": freq / 1000.0,
        "dfreq5000_k": dfreq5000_k,
        "pulse_100": pulse / 100.0,
        "dpulse500_100": dpulse500_100,
        "front_bin_100": front_bin / 100.0,
        "peak_bin_100": peak / 100.0,
        "front_peak_gap_100": gap / 100.0,
        "peak_val_k": peak_val / 1000.0,
        "signal_k": signal / 1000.0,
        "noise_k": noise / 1000.0,
        "z_10": z_like / 10.0,
        "acc_100": acc / 100.0,
        "apd_100": apd / 100.0,
        "ld_100": ld / 100.0,
        "width_100": width / 100.0,
    }


def _i2_accuracy_feature_label(name):
    labels = {
        "bias": "常数",
        "base_m": "基准距离(m)",
        "raw_point_100": "原始点位/100",
        "freq_k": "频率(kHz)",
        "freq_k^3": "频率^3",
        "pulse_100": "脉宽/100",
        "dpulse500_100": "Δ脉宽(对500)",
        "dpulse500_100_sq": "Δ500脉宽²",
        "dfreq5000_k": "Δ频率(对5000)",
        "dfreq5000_k_sq": "Δ5000频率²",
        "dfreq5000_k^3": "Δ5000频率³",
        "dfreq5000_x_pulse": "Δ5000频率×脉宽",
        "dfreq5000_x_dpulse500": "Δ5000频率×Δ500脉宽",
        "dfreq_k": "Δ频率(对10m锚)",
        "dpulse_100": "Δ脉宽(对10m锚)",
        "dfreq_k_sq": "Δ频率²",
        "dpulse_100_sq": "Δ脉宽²",
        "dfreq_x_dpulse": "Δ频率×Δ脉宽",
        "front_bin_100": "前沿点/100",
        "peak_bin_100": "峰位/100",
        "front_peak_gap_100": "峰-前沿/100",
        "peak_val_k": "峰值/1000",
        "signal_k": "净峰100/1000",
        "noise_k": "底噪/1000",
        "z_10": "z/10",
        "acc_100": "累加/100",
        "apd_100": "APD/100",
        "ld_100": "LD/100",
        "width_100": "候选宽度/100",
        "base_m_sq": "基准距离^2",
        "freq_k_sq": "频率^2",
        "inv_freq_k": "1/频率",
        "inv_pulse_100": "1/脉宽",
        "exp_neg_freq_k": "频率指数",
        "exp_neg_pulse_100": "脉宽指数",
        "base_m_x_freq_k": "距离*频率",
        "peak_bin_x_width": "峰位*宽度",
        "signal_x_noise": "峰高*底噪",
    }
    return labels.get(name, name)


def _i2_accuracy_feature_expr(name):
    exprs = {
        "bias": "1",
        "base_m": "base_mm/1000",
        "raw_point_100": "raw_point/100",
        "freq_k": "freq_raw/1000",
        "freq_k^3": "(freq_raw/1000)^3",
        "pulse_100": "pulse_width/100",
        "dpulse500_100": "(pulse_width - 500)/100",
        "dpulse500_100_sq": "((pulse_width - 500)/100)^2",
        "dfreq5000_k": "(freq_raw - 5000)/1000",
        "dfreq5000_k_sq": "((freq_raw - 5000)/1000)^2",
        "dfreq5000_k^3": "((freq_raw - 5000)/1000)^3",
        "dfreq5000_x_pulse": "((freq_raw - 5000)/1000) * (pulse_width/100)",
        "dfreq5000_x_dpulse500": "((freq_raw - 5000)/1000) * ((pulse_width - 500)/100)",
        "dfreq_k": "freq_k - anchor_freq_k_at_10m",
        "dpulse_100": "pulse_100 - anchor_pulse_100_at_10m",
        "dfreq_k_sq": "(freq_k - anchor_freq_k_at_10m)^2",
        "dpulse_100_sq": "(pulse_100 - anchor_pulse_100_at_10m)^2",
        "dfreq_x_dpulse": "(freq_k - anchor_freq_k_at_10m) * (pulse_100 - anchor_pulse_100_at_10m)",
        "front_bin_100": "(front_x10/10)/100",
        "peak_bin_100": "peak_index/100",
        "front_peak_gap_100": "(peak_index-front_x10/10)/100",
        "peak_val_k": "peak_val/1000",
        "signal_k": "signal_norm100/1000",
        "noise_k": "noise/1000",
        "z_10": "z_like/10",
        "acc_100": "add_num_wave/100",
        "apd_100": "apd_vol/100",
        "ld_100": "ld_vol/100",
        "width_100": "candidate_width/100",
        "base_m_sq": "(base_mm/1000)^2",
        "freq_k_sq": "(freq_raw/1000)^2",
        "inv_freq_k": "1/(freq_raw/1000)",
        "inv_pulse_100": "1/(pulse_width/100)",
        "exp_neg_freq_k": "exp_approx(-(freq_raw/1000))",
        "exp_neg_pulse_100": "exp_approx(-(pulse_width/100))",
        "base_m_x_freq_k": "(base_mm/1000)*(freq_raw/1000)",
        "peak_bin_x_width": "(peak_index/100)*(candidate_width/100)",
        "signal_x_noise": "(signal/1000)*(noise/1000)",
    }
    return exprs.get(name, name)


def _i2_accuracy_exp_neg_approx(value):
    try:
        x = float(value)
    except Exception:
        x = 0.0
    if not math.isfinite(x) or x <= 0.0:
        return 1.0
    if x >= 40.0:
        return 0.0
    base = 1.0 + x / 32.0
    out = 1.0
    for _ in range(32):
        out /= base
    return out


I2_TARGET_COMP_MODEL_KEY = "stage_func_freq_pulse"
I2_TARGET_COMP_BASE_FEATURE_NAMES = ["freq_k", "pulse_100"]
I2_TARGET_COMP_RUNTIME_FEATURE_NAMES = ["freq_k", "pulse_100"]
I2_TARGET_COMP_NN_H1_FREQ_PULSE = 12
I2_TARGET_COMP_NN_H2_FREQ_PULSE = 6


def _i2_accuracy_poly3_feature_names(base_names):
    names = ["bias"]
    base = list(base_names or [])
    names.extend(base)
    names.extend([f"{a}^2" for a in base])
    names.extend([f"{base[i]}*{base[j]}" for i in range(len(base)) for j in range(i + 1, len(base))])
    names.extend([f"{a}^3" for a in base])
    names.extend([f"{a}^2*{b}" for a in base for b in base if b != a])
    names.extend([
        f"{base[i]}*{base[j]}*{base[k]}"
        for i in range(len(base))
        for j in range(i + 1, len(base))
        for k in range(j + 1, len(base))
    ])
    return names


I2_TARGET_COMP_FEATURE_NAMES = _i2_accuracy_poly3_feature_names(I2_TARGET_COMP_BASE_FEATURE_NAMES)
I2_TARGET_COMP_COEF_COUNT = len(I2_TARGET_COMP_FEATURE_NAMES)

I2_ANALYSIS_FEATURE_NAMES = [
    "bias", "freq_k", "front_bin_100", "peak_bin_100", "pulse_100",
]

I2_UI_FEATURE_OPTIONS = [
    ("freq_k", "freq"),
    ("pulse_100", "pulse"),
    ("front_bin_100", "front"),
    ("peak_bin_100", "peak"),
    ("peak_val_k", "peak_val"),
    ("signal_k", "signal"),
    ("noise_k", "noise"),
    ("z_10", "z_like"),
    ("acc_100", "acc"),
    ("apd_100", "apd"),
    ("ld_100", "ld"),
]

I2_MODEL_PRESET_DEFS = {
    "linear": {"family": "linear", "degree": 1, "grouped": False},
    "linear_stage": {"family": "linear", "degree": 1, "grouped": True},
    "poly2": {"family": "poly", "degree": 2, "grouped": False},
    "poly2_stage": {"family": "poly", "degree": 2, "grouped": True},
    "poly3": {"family": "poly", "degree": 3, "grouped": False},
    "poly3_stage": {"family": "poly", "degree": 3, "grouped": True},
    "inverse_stage": {"family": "inverse", "degree": None, "grouped": True},
    "exp_stage": {"family": "exp", "degree": None, "grouped": True},
    "nn_mlp": {"family": "nn", "degree": None, "grouped": False},
    "nn_mlp_stage": {"family": "nn", "degree": None, "grouped": True},
    # delta_anchor: 以 10m 位置的 freq/pulse 为锚点, 用差值做二次补偿
    "delta_anchor": {"family": "delta_anchor", "degree": 2, "grouped": False},
    "delta_anchor_stage": {"family": "delta_anchor", "degree": 2, "grouped": True},
    # delta_5000: 以 freq_raw=5000、pulse_width=500 为中心做二次残差试验
    "delta_5000": {"family": "delta_5000", "degree": 2, "grouped": False},
    "delta_5000_stage": {"family": "delta_5000", "degree": 2, "grouped": True},
    # xy_surface: 通用二维曲面。center 版本变量先减中心点，direct 版本直接用 freq/pulse 原值缩放。
    "xy_surface_center": {"family": "xy_surface_center", "degree": 3, "grouped": False, "analysis_only": True},
    "xy_surface_center_stage": {"family": "xy_surface_center", "degree": 3, "grouped": True, "analysis_only": True},
    "xy_surface_direct": {"family": "xy_surface_direct", "degree": 3, "grouped": False, "analysis_only": True},
    "xy_surface_direct_stage": {"family": "xy_surface_direct", "degree": 3, "grouped": True, "analysis_only": True},
    # freq_dom_5000: 先拟合以5000为中心的频率主趋势，再让脉宽只修正剩余误差
    "freq_dom_5000": {"family": "freq_dom_5000", "degree": 2, "grouped": False, "analysis_only": True},
    "freq_dom_5000_stage": {"family": "freq_dom_5000", "degree": 2, "grouped": True, "analysis_only": True},
}


I2_XY_SURFACE_CENTER_FEATURE_NAMES = [
    "bias",
    "dfreq5000_k",
    "dfreq5000_k_sq",
    "dfreq5000_k^3",
    "dpulse500_100",
    "dpulse500_100_sq",
    "dfreq5000_x_dpulse500",
]

I2_XY_SURFACE_DIRECT_FEATURE_NAMES = [
    "bias",
    "freq_k",
    "freq_k_sq",
    "freq_k^3",
    "pulse_100",
    "pulse_100^2",
    "freq_k*pulse_100",
]


def _i2_accuracy_terms(coeffs, feature_names):
    terms = []
    for i, name in enumerate(feature_names or []):
        coef = float((coeffs or [0.0] * len(feature_names))[i]) if i < len(coeffs or []) else 0.0
        terms.append({
            "name": name,
            "label": _i2_accuracy_feature_label(name),
            "expr": _i2_accuracy_feature_expr(name),
            "coef": round(coef, 6),
        })
    return terms


def _i2_accuracy_formula_text(coeffs, feature_names):
    parts = []
    for i, name in enumerate(feature_names or []):
        if i >= len(coeffs or []):
            continue
        coef = float(coeffs[i])
        if i == 0:
            parts.append(f"{coef:.6g}")
            continue
        sign = "+" if coef >= 0 else "-"
        parts.append(f"{sign} {abs(coef):.6g}*{name}")
    return "correction_mm = " + (" ".join(parts) if parts else "0")


def _i2_accuracy_solve_linear(x_rows, y_vals, ridge=1e-6, penalty_weights=None):
    if not x_rows or not y_vals:
        return []
    def _penalty(i):
        if not penalty_weights:
            return 1.0
        try:
            if i < len(penalty_weights):
                value = float(penalty_weights[i])
                return value if math.isfinite(value) and value >= 0.0 else 1.0
        except Exception:
            pass
        return 1.0
    if _i2_np is not None:
        try:
            x = _i2_np.asarray(x_rows, dtype=float)
            y = _i2_np.asarray(y_vals, dtype=float)
            if x.ndim != 2 or y.ndim != 1 or x.shape[0] != y.shape[0] or x.shape[0] == 0:
                return []
            if x.shape[1] == 0:
                return []
            lam = float(ridge or 0.0)
            if lam > 0.0:
                a = x.T @ x
                b = x.T @ y
                weights = _i2_np.asarray([_penalty(i) for i in range(x.shape[1])], dtype=float)
                penalty = _i2_np.diag(weights) * lam
                penalty[0, 0] = 0.0
                try:
                    return [float(v) for v in _i2_np.linalg.solve(a + penalty, b)]
                except Exception:
                    aug_x = _i2_np.vstack([x, _i2_np.sqrt(penalty)])
                    aug_y = _i2_np.concatenate([y, _i2_np.zeros(x.shape[1], dtype=float)])
                    return [float(v) for v in _i2_np.linalg.lstsq(aug_x, aug_y, rcond=None)[0]]
            return [float(v) for v in _i2_np.linalg.lstsq(x, y, rcond=None)[0]]
        except Exception:
            pass
    m = len(x_rows[0])
    a = [[0.0 for _ in range(m)] for _ in range(m)]
    b = [0.0 for _ in range(m)]
    for x, y in zip(x_rows, y_vals):
        for i in range(m):
            xi = float(x[i])
            b[i] += xi * float(y)
            for j in range(m):
                a[i][j] += xi * float(x[j])
    lam = float(ridge or 0.0)
    for i in range(1, m):
        a[i][i] += lam * _penalty(i)

    for col in range(m):
        pivot = col
        best = abs(a[col][col])
        for r in range(col + 1, m):
            cand = abs(a[r][col])
            if cand > best:
                best = cand
                pivot = r
        if best < 1e-12:
            a[col][col] += 1e-9
            best = abs(a[col][col])
        if pivot != col:
            a[col], a[pivot] = a[pivot], a[col]
            b[col], b[pivot] = b[pivot], b[col]
        div = a[col][col] if abs(a[col][col]) > 1e-12 else 1e-12
        for j in range(col, m):
            a[col][j] /= div
        b[col] /= div
        for r in range(m):
            if r == col:
                continue
            factor = a[r][col]
            if abs(factor) < 1e-18:
                continue
            for j in range(col, m):
                a[r][j] -= factor * a[col][j]
            b[r] -= factor * b[col]
    return b


def _i2_accuracy_dot(coeffs, row):
    return sum(float(c) * float(v) for c, v in zip(coeffs or [], row or []))


def _i2_accuracy_metrics(rows, key):
    vals = []
    signed = []
    for row in rows or []:
        value = _cmp_num(row.get(key))
        if value is None:
            continue
        signed.append(value)
        vals.append(abs(value))
    if not vals:
        return {"count": 0, "mae": None, "rmse": None, "max_abs": None, "mean": None, "p95": None}
    vals_sorted = sorted(vals)
    p95_idx = min(len(vals_sorted) - 1, int(math.ceil(len(vals_sorted) * 0.95)) - 1)
    rmse = math.sqrt(sum(v * v for v in signed) / len(signed))
    n = len(vals)
    le30 = sum(1 for v in vals if v <= 30.0)
    le50 = sum(1 for v in vals if v <= 50.0)
    le100 = sum(1 for v in vals if v <= 100.0)
    le200 = sum(1 for v in vals if v <= 200.0)
    le300 = sum(1 for v in vals if v <= 300.0)
    le500 = sum(1 for v in vals if v <= 500.0)
    return {
        "count": n,
        "mae": round(sum(vals) / n, 3),
        "rmse": round(rmse, 3),
        "max_abs": round(max(vals), 3),
        "mean": round(sum(signed) / len(signed), 3),
        "p95": round(vals_sorted[p95_idx], 3),
        "le30_pct": round(le30 * 100.0 / n, 2),
        "le50_pct": round(le50 * 100.0 / n, 2),
        "le100_pct": round(le100 * 100.0 / n, 2),
        "le200_pct": round(le200 * 100.0 / n, 2),
        "le300_pct": round(le300 * 100.0 / n, 2),
        "le500_pct": round(le500 * 100.0 / n, 2),
        "le300_count": le300,
    }


def _i2_accuracy_metric_delta(before, after):
    b = _cmp_num((before or {}).get("mae"))
    a = _cmp_num((after or {}).get("mae"))
    if b is None or a is None:
        return None
    return round(b - a, 3)


def _i2_accuracy_feature_value(rec, name):
    f = rec.get("features") or {}
    if name == "bias":
        return 1.0
    if name in f:
        return float(f.get(name) or 0.0)
    if name == "base_m_sq":
        v = float(f.get("base_m") or 0.0)
        return v * v
    if name == "freq_k_sq":
        v = float(f.get("freq_k") or 0.0)
        return v * v
    if name in ("inv_freq_k", "freq_k_inv"):
        v = float(f.get("freq_k") or 0.0)
        return 0.0 if abs(v) < 1e-9 else 1.0 / v
    if name in ("inv_pulse_100", "pulse_100_inv"):
        v = float(f.get("pulse_100") or 0.0)
        return 0.0 if abs(v) < 1e-9 else 1.0 / v
    if name == "exp_neg_freq_k":
        return _i2_accuracy_exp_neg_approx(f.get("freq_k") or 0.0)
    if name == "exp_neg_pulse_100":
        return _i2_accuracy_exp_neg_approx(f.get("pulse_100") or 0.0)
    if name == "base_m_x_freq_k":
        return float(f.get("base_m") or 0.0) * float(f.get("freq_k") or 0.0)
    if name == "peak_bin_x_width":
        return float(f.get("peak_bin_100") or 0.0) * float(f.get("width_100") or 0.0)
    if name == "signal_x_noise":
        return float(f.get("signal_k") or 0.0) * float(f.get("noise_k") or 0.0)
    if name == "dfreq5000_k_sq":
        v = float(f.get("dfreq5000_k") or 0.0)
        return v * v
    if name == "dfreq5000_x_pulse":
        return float(f.get("dfreq5000_k") or 0.0) * float(f.get("pulse_100") or 0.0)
    if name == "dpulse500_100_sq":
        v = float(f.get("dpulse500_100") or 0.0)
        return v * v
    if name == "dfreq5000_x_dpulse500":
        return float(f.get("dfreq5000_k") or 0.0) * float(f.get("dpulse500_100") or 0.0)
    if name == "dfreq_k_sq":
        v = float(f.get("dfreq_k") or 0.0)
        return v * v
    if name == "dpulse_100_sq":
        v = float(f.get("dpulse_100") or 0.0)
        return v * v
    if name == "dfreq_x_dpulse":
        return float(f.get("dfreq_k") or 0.0) * float(f.get("dpulse_100") or 0.0)
    if "*" in str(name) or "^" in str(name):
        value = 1.0
        for part in str(name).split("*"):
            part = part.strip()
            if not part:
                continue
            if "^" in part:
                base, power = part.split("^", 1)
                try:
                    n = max(1, int(power))
                except Exception:
                    n = 1
            else:
                base, n = part, 1
            base_value = float(_i2_accuracy_feature_value(rec, base.strip()) or 0.0)
            value *= base_value ** n
        return value
    return 0.0


def _i2_accuracy_make_x(rec, feature_names):
    return [_i2_accuracy_feature_value(rec, name) for name in (feature_names or [])]


def _i2_accuracy_uses_pulse_feature(name):
    text = str(name or "").strip().lower()
    return any(token in text for token in ("pulse", "dpulse", "width"))


def _i2_accuracy_penalty_weights(feature_names, pulse_penalty=1.0):
    try:
        penalty = float(pulse_penalty or 1.0)
    except Exception:
        penalty = 1.0
    if not math.isfinite(penalty) or penalty < 1.0:
        penalty = 1.0
    penalty = min(200.0, penalty)
    weights = []
    for name in feature_names or []:
        if str(name or "") == "bias":
            weights.append(0.0)
        elif _i2_accuracy_uses_pulse_feature(name):
            weights.append(penalty)
        else:
            weights.append(1.0)
    return weights


def _i2_accuracy_effective_ridge(ridge, feature_names, pulse_penalty=1.0):
    try:
        base = float(ridge or 0.0)
    except Exception:
        base = 0.0
    try:
        penalty = float(pulse_penalty or 1.0)
    except Exception:
        penalty = 1.0
    if penalty > 1.0 and any(_i2_accuracy_uses_pulse_feature(name) for name in (feature_names or [])):
        base = max(base, 0.001)
    return base


def _i2_accuracy_pearson(xs, ys):
    vals = [(float(x), float(y)) for x, y in zip(xs or [], ys or []) if x is not None and y is not None]
    n = len(vals)
    if n < 3:
        return None
    sx = sum(x for x, _ in vals)
    sy = sum(y for _, y in vals)
    mx = sx / n
    my = sy / n
    vx = sum((x - mx) * (x - mx) for x, _ in vals)
    vy = sum((y - my) * (y - my) for _, y in vals)
    if vx <= 1e-18 or vy <= 1e-18:
        return None
    cov = sum((x - mx) * (y - my) for x, y in vals)
    return cov / math.sqrt(vx * vy)


def _i2_accuracy_feature_analysis(records, feature_names, group_key_fn=None):
    feature_names = [n for n in (feature_names or []) if n != "bias"]
    buckets = {}
    for rec in records or []:
        key = group_key_fn(rec) if group_key_fn else "all"
        buckets.setdefault(str(key), []).append(rec)
    out = []
    for key in sorted(buckets.keys(), key=lambda k: (999 if not k.startswith("S") else int(_cmp_num(k[1:]) or 0), k)):
        rows = buckets[key]
        residuals = [float(r.get("true_mm") or 0.0) - float(r.get("base_mm") or 0.0) for r in rows]
        items = []
        for name in feature_names:
            xs = [_i2_accuracy_feature_value(r, name) for r in rows]
            corr = _i2_accuracy_pearson(xs, residuals)
            nums = [float(x) for x in xs if x is not None]
            mean = sum(nums) / len(nums) if nums else None
            std = math.sqrt(sum((x - mean) * (x - mean) for x in nums) / len(nums)) if nums and mean is not None else None
            items.append({
                "name": name,
                "label": _i2_accuracy_feature_label(name),
                "expr": _i2_accuracy_feature_expr(name),
                "corr": round(corr, 5) if corr is not None else None,
                "abs_corr": round(abs(corr), 5) if corr is not None else None,
                "mean": round(mean, 5) if mean is not None else None,
                "std": round(std, 5) if std is not None else None,
            })
        items.sort(key=lambda item: item.get("abs_corr") if item.get("abs_corr") is not None else -1, reverse=True)
        out.append({
            "key": key,
            "label": _i2_accuracy_group_label(key),
            "count": len(rows),
            "features": items,
            "top": items[:8],
        })
    return out


def _i2_accuracy_select_features(rows, base_feature_names, max_features=8):
    names = [n for n in (base_feature_names or []) if n != "bias"]
    if not rows:
        return ["bias"] + names[:max_features]
    analysis = _i2_accuracy_feature_analysis(rows, ["bias"] + names, lambda _r: "all")
    ranked = ((analysis or [{}])[0].get("features") or [])
    selected = []
    for required in ("freq_k", "front_bin_100", "peak_bin_100", "pulse_100"):
        if required in names and required not in selected:
            selected.append(required)
    for item in ranked:
        name = item.get("name")
        if not name or name in selected:
            continue
        if item.get("abs_corr") is None:
            continue
        selected.append(name)
        if len(selected) >= max_features:
            break
    for name in names:
        if len(selected) >= max_features:
            break
        if name not in selected:
            selected.append(name)
    return ["bias"] + selected[:max_features]


def _i2_accuracy_model_metrics(records, coeffs, feature_names, id_set=None):
    rows = []
    for rec in records or []:
        if id_set is not None and rec.get("id") not in id_set:
            continue
        corr = _i2_accuracy_dot(coeffs, _i2_accuracy_make_x(rec, feature_names))
        fit = float(rec.get("base_mm") or 0.0) + corr
        rows.append({"err": fit - float(rec.get("true_mm") or 0.0)})
    return _i2_accuracy_metrics(rows, "err")


def _i2_accuracy_normalize_selected_features(selected_features):
    alias_map = {
        "freq": "freq_k",
        "freq_k": "freq_k",
        "pulse": "pulse_100",
        "pulse_100": "pulse_100",
        "front": "front_bin_100",
        "front_bin_100": "front_bin_100",
        "peak": "peak_bin_100",
        "peak_bin_100": "peak_bin_100",
        "peak_val": "peak_val_k",
        "peak_val_k": "peak_val_k",
        "signal": "signal_k",
        "signal_k": "signal_k",
        "noise": "noise_k",
        "noise_k": "noise_k",
        "z": "z_10",
        "z_like": "z_10",
        "z_10": "z_10",
        "acc": "acc_100",
        "acc_100": "acc_100",
        "apd": "apd_100",
        "apd_100": "apd_100",
        "ld": "ld_100",
        "ld_100": "ld_100",
        "inv_freq": "inv_freq_k",
        "inv_freq_k": "inv_freq_k",
        "freq_inv": "inv_freq_k",
        "inv_pulse": "inv_pulse_100",
        "inv_pulse_100": "inv_pulse_100",
        "pulse_inv": "inv_pulse_100",
        "exp_freq": "exp_neg_freq_k",
        "exp_neg_freq_k": "exp_neg_freq_k",
        "exp_pulse": "exp_neg_pulse_100",
        "exp_neg_pulse_100": "exp_neg_pulse_100",
    }
    out = []
    for item in (selected_features or []):
        key = alias_map.get(str(item or "").strip().lower())
        if key and key not in out:
            out.append(key)
    if not out:
        out = list(I2_TARGET_COMP_BASE_FEATURE_NAMES)
    return out


def _i2_accuracy_poly_feature_names(base_names, degree):
    degree = int(degree or 1)
    base_names = list(base_names or [])
    if degree <= 1:
        return ["bias"] + base_names
    if degree == 2:
        names = ["bias"] + base_names
        names.extend([f"{a}^2" for a in base_names])
        names.extend([f"{base_names[i]}*{base_names[j]}" for i in range(len(base_names)) for j in range(i + 1, len(base_names))])
        return names
    return _i2_accuracy_poly3_feature_names(base_names)


def _i2_accuracy_inverse_feature_names(base_names):
    base = list(base_names or [])
    names = ["bias"] + base
    if "freq_k" in base:
        names.append("inv_freq_k")
    if "pulse_100" in base:
        names.append("inv_pulse_100")
    if len(base) >= 2:
        names.append("freq_k*pulse_100")
    return names


def _i2_accuracy_exp_feature_names(base_names):
    base = list(base_names or [])
    names = ["bias"] + base
    if "freq_k" in base:
        names.append("exp_neg_freq_k")
    if "pulse_100" in base:
        names.append("exp_neg_pulse_100")
    if len(base) >= 2:
        names.append("freq_k*pulse_100")
    return names


def _i2_accuracy_selected_model_spec(model_preset, selected_features):
    preset_key = str(model_preset or "poly3_stage").strip().lower()
    preset = dict(I2_MODEL_PRESET_DEFS.get(preset_key) or I2_MODEL_PRESET_DEFS["poly3_stage"])
    base_features = _i2_accuracy_normalize_selected_features(selected_features)
    target_base = list(I2_TARGET_COMP_BASE_FEATURE_NAMES)
    # delta_anchor 模型: 固定 6 维 (1 + dfreq + dpulse + dfreq^2 + dpulse^2 + dfreq*dpulse)
    if preset.get("family") == "delta_anchor":
        return {
            "preset_key": preset_key,
            "family": "delta_anchor",
            "model_family": "delta_anchor_poly2",
            "grouped": preset.get("grouped"),
            "base_features": ["dfreq_k", "dpulse_100"],
            "feature_names": ["bias", "dfreq_k", "dpulse_100", "dfreq_k_sq", "dpulse_100_sq", "dfreq_x_dpulse"],
        }
    if preset.get("family") == "delta_5000":
        return {
            "preset_key": preset_key,
            "family": "delta_5000",
            "model_family": "delta_5000_poly2",
            "grouped": preset.get("grouped"),
            "base_features": ["dfreq5000_k", "dpulse500_100"],
            "feature_names": ["bias", "dfreq5000_k", "dpulse500_100", "dfreq5000_k_sq", "dpulse500_100_sq", "dfreq5000_x_dpulse500"],
        }
    if preset.get("family") == "xy_surface_center":
        return {
            "preset_key": preset_key,
            "family": "xy_surface_center",
            "model_family": "xy_surface_center",
            "grouped": preset.get("grouped"),
            "base_features": ["dfreq5000_k", "dpulse500_100"],
            "feature_names": list(I2_XY_SURFACE_CENTER_FEATURE_NAMES),
        }
    if preset.get("family") == "xy_surface_direct":
        return {
            "preset_key": preset_key,
            "family": "xy_surface_direct",
            "model_family": "xy_surface_direct",
            "grouped": preset.get("grouped"),
            "base_features": ["freq_k", "pulse_100"],
            "feature_names": list(I2_XY_SURFACE_DIRECT_FEATURE_NAMES),
        }
    if preset.get("family") == "freq_dom_5000":
        return {
            "preset_key": preset_key,
            "family": "freq_dom_5000",
            "model_family": "freq_dom_5000_two_step",
            "grouped": preset.get("grouped"),
            "base_features": ["dfreq5000_k", "dpulse500_100"],
            "feature_names": ["bias", "dfreq5000_k", "dfreq5000_k_sq", "dpulse500_100", "dpulse500_100_sq", "dfreq5000_x_dpulse500"],
        }
    target_feature_set = set(target_base)
    target_order_match = len(base_features) == len(target_base) and set(base_features) == target_feature_set
    if target_order_match:
        base_features = target_base
    family = preset.get("family")
    degree = preset.get("degree")
    if family == "nn":
        feature_names = list(base_features)
        model_family = "nn_mlp"
    elif family == "linear":
        feature_names = _i2_accuracy_poly_feature_names(base_features, 1)
        model_family = "linear"
    elif family == "inverse":
        feature_names = _i2_accuracy_inverse_feature_names(base_features)
        model_family = "inverse"
    elif family == "exp":
        feature_names = _i2_accuracy_exp_feature_names(base_features)
        model_family = "exp"
    else:
        feature_names = _i2_accuracy_poly_feature_names(base_features, degree or 3)
        model_family = f"poly{int(degree or 3)}"
    exportable = (
        bool(preset.get("grouped"))
        and preset_key in ("linear_stage", "poly2_stage", "poly3_stage", "inverse_stage", "exp_stage", "nn_mlp_stage")
        and base_features == target_base
    )
    return {
        "preset_key": preset_key,
        "label": preset_key,
        "family": family,
        "model_family": model_family,
        "degree": degree,
        "grouped": bool(preset.get("grouped")),
        "base_features": list(base_features),
        "feature_names": list(feature_names),
        "exportable": exportable,
    }


def _i2_accuracy_is_s0s1_freq_pulse_nn(spec, runtime_group_mode="stage"):
    spec = spec or {}
    return (
        str(spec.get("preset_key") or "").strip().lower() == "nn_mlp_stage"
        and str(runtime_group_mode or "stage").strip().lower() in I2_ACCURACY_RUNTIME_GROUP_MODES
        and list(spec.get("feature_names") or []) == list(I2_TARGET_COMP_RUNTIME_FEATURE_NAMES)
    )


def _i2_accuracy_is_freq_pulse_stage_export_spec(spec, runtime_group_mode="stage"):
    spec = spec or {}
    return (
        str(runtime_group_mode or "stage").strip().lower() in I2_ACCURACY_RUNTIME_GROUP_MODES
        and str(spec.get("preset_key") or "").strip().lower() in ("linear_stage", "poly2_stage", "poly3_stage", "inverse_stage", "exp_stage", "nn_mlp_stage")
        and list(spec.get("base_features") or []) == list(I2_TARGET_COMP_RUNTIME_FEATURE_NAMES)
    )


def _i2_accuracy_is_freq_pulse_stage_poly_spec(spec, runtime_group_mode="stage"):
    spec = spec or {}
    return (
        _i2_accuracy_is_freq_pulse_stage_export_spec(spec, runtime_group_mode)
        and str(spec.get("preset_key") or "").strip().lower() in ("linear_stage", "poly2_stage", "poly3_stage", "inverse_stage", "exp_stage")
    )


def _i2_accuracy_fit_runtime_model(rows, spec, ridge, seed, pulse_penalty=1.0):
    rows = list(rows or [])
    feature_names = list((spec or {}).get("feature_names") or [])
    family = (spec or {}).get("family")
    if not rows:
        return {"kind": "empty", "feature_names": feature_names}
    if family == "freq_dom_5000":
        freq_names = ["bias", "dfreq5000_k", "dfreq5000_k_sq"]
        pulse_names = ["bias", "dpulse500_100", "dpulse500_100_sq", "dfreq5000_x_dpulse500"]
        y_vals = [float(r.get("true_mm") or 0.0) - float(r.get("base_mm") or 0.0) for r in rows]
        freq_coeffs = _i2_accuracy_solve_linear(
            [_i2_accuracy_make_x(r, freq_names) for r in rows],
            y_vals,
            ridge,
        )
        freq_pred = [_i2_accuracy_dot(freq_coeffs, _i2_accuracy_make_x(r, freq_names)) for r in rows]
        residual = [y - p for y, p in zip(y_vals, freq_pred)]
        pulse_ridge = max(float(ridge or 0.0), 0.001) * max(float(pulse_penalty or 1.0), 1.0)
        pulse_coeffs = _i2_accuracy_solve_linear(
            [_i2_accuracy_make_x(r, pulse_names) for r in rows],
            residual,
            pulse_ridge,
            _i2_accuracy_penalty_weights(pulse_names, pulse_penalty),
        )
        combined = {name: 0.0 for name in feature_names}
        for name, coef in zip(freq_names, freq_coeffs or []):
            combined[name] = combined.get(name, 0.0) + float(coef)
        for name, coef in zip(pulse_names, pulse_coeffs or []):
            combined[name] = combined.get(name, 0.0) + float(coef)
        coeffs = [combined.get(name, 0.0) for name in feature_names]
        return {
            "kind": "poly",
            "model_family": (spec or {}).get("model_family"),
            "feature_names": feature_names,
            "coeffs": [float(v) for v in (coeffs or [])],
            "freq_step": {"feature_names": freq_names, "coeffs": [float(v) for v in (freq_coeffs or [])]},
            "pulse_step": {"feature_names": pulse_names, "coeffs": [float(v) for v in (pulse_coeffs or [])]},
            "pulse_penalty": float(pulse_penalty or 1.0),
        }
    if family == "nn":
        if _i2_MLPRegressor is None or _i2_np is None:
            return {"kind": "nn_unavailable", "feature_names": feature_names, "error": "sklearn MLPRegressor unavailable"}
        x = _i2_np.array([_i2_accuracy_make_x(r, feature_names) for r in rows], dtype=float)
        y = _i2_np.array([float(r.get("true_mm") or 0.0) - float(r.get("base_mm") or 0.0) for r in rows], dtype=float)
        if x.ndim != 2 or not len(x):
            return {"kind": "nn_unavailable", "feature_names": feature_names, "error": "empty training matrix"}
        mean = x.mean(axis=0)
        std = x.std(axis=0)
        std[std < 1e-9] = 1.0
        xs = (x - mean) / std
        if list(feature_names) == ["freq_k", "pulse_100"]:
            hidden_1 = I2_TARGET_COMP_NN_H1_FREQ_PULSE
            hidden_2 = I2_TARGET_COMP_NN_H2_FREQ_PULSE
        else:
            hidden_1 = max(4, min(24, len(feature_names) * 4))
            hidden_2 = max(2, min(12, len(feature_names) * 2))
        reg = _i2_MLPRegressor(
            hidden_layer_sizes=(hidden_1, hidden_2),
            activation="relu",
            solver="lbfgs",
            alpha=max(float(ridge or 0.0), 1e-5),
            random_state=int(seed or 20260521),
            max_iter=2000,
        )
        try:
            reg.fit(xs, y)
        except Exception as exc:
            return {"kind": "nn_unavailable", "feature_names": feature_names, "error": str(exc)}
        return {
            "kind": "nn",
            "feature_names": feature_names,
            "mean": [float(v) for v in mean.tolist()],
            "std": [float(v) for v in std.tolist()],
            "weights": [[float(v) for v in layer.ravel().tolist()] for layer in reg.coefs_],
            "weight_shapes": [list(layer.shape) for layer in reg.coefs_],
            "biases": [[float(v) for v in bias.ravel().tolist()] for bias in reg.intercepts_],
            "activation": "relu",
            "solver": "lbfgs",
        }
    coeffs = _i2_accuracy_solve_linear(
        [_i2_accuracy_make_x(r, feature_names) for r in rows],
        [float(r.get("true_mm") or 0.0) - float(r.get("base_mm") or 0.0) for r in rows],
        _i2_accuracy_effective_ridge(ridge, feature_names, pulse_penalty),
        _i2_accuracy_penalty_weights(feature_names, pulse_penalty),
    )
    return {
        "kind": "poly" if family in ("poly", "inverse", "exp", "delta_anchor", "delta_5000", "freq_dom_5000", "xy_surface_center", "xy_surface_direct") else "linear",
        "model_family": (spec or {}).get("model_family"),
        "feature_names": feature_names,
        "coeffs": [float(v) for v in (coeffs or [])],
        "pulse_penalty": float(pulse_penalty or 1.0),
    }


def _i2_accuracy_predict_runtime_model(model, rec):
    model = model or {}
    kind = model.get("kind")
    feature_names = list(model.get("feature_names") or [])
    if kind == "nn":
        if _i2_np is None:
            return 0.0
        vec = _i2_np.array(_i2_accuracy_make_x(rec, feature_names), dtype=float)
        mean = _i2_np.array(model.get("mean") or [0.0 for _ in feature_names], dtype=float)
        std = _i2_np.array(model.get("std") or [1.0 for _ in feature_names], dtype=float)
        if len(mean) != len(vec):
            mean = _i2_np.zeros_like(vec)
        if len(std) != len(vec):
            std = _i2_np.ones_like(vec)
        std[std < 1e-9] = 1.0
        out = (vec - mean) / std
        shapes = model.get("weight_shapes") or []
        weights = model.get("weights") or []
        biases = model.get("biases") or []
        for idx, shape in enumerate(shapes):
            w = _i2_np.array((model.get("weights") or [])[idx], dtype=float).reshape(shape)
            b = _i2_np.array((model.get("biases") or [])[idx], dtype=float)
            out = out @ w + b
            if idx < len(shapes) - 1:
                out = _i2_np.maximum(out, 0.0)
        return float(out[0] if getattr(out, "ndim", 0) else out)
    coeffs = model.get("coeffs") or []
    return _i2_accuracy_dot(coeffs, _i2_accuracy_make_x(rec, feature_names))


def _i2_accuracy_runtime_formula_text(model, spec):
    model = model or {}
    spec = spec or {}
    if model.get("kind") == "nn":
        return "MLP(" + ", ".join(spec.get("base_features") or []) + ")"
    return _i2_accuracy_formula_text(model.get("coeffs"), model.get("feature_names") or spec.get("feature_names"))


def _i2_accuracy_runtime_terms(model, spec):
    model = model or {}
    spec = spec or {}
    if model.get("kind") == "nn":
        return [{
            "name": "nn_mlp",
            "label": "MLP",
            "expr": " -> ".join(["input"] + [f"h{idx+1}" for idx in range(len(model.get("weight_shapes") or []) - 1)] + ["out"]),
            "coef": None,
        }]
    return _i2_accuracy_terms(model.get("coeffs"), model.get("feature_names") or spec.get("feature_names"))


def _i2_accuracy_runtime_model_metrics(records, model, id_set=None):
    rows = []
    for rec in records or []:
        if id_set is not None and rec.get("id") not in id_set:
            continue
        corr = _i2_accuracy_predict_runtime_model(model, rec)
        fit = float(rec.get("base_mm") or 0.0) + corr
        rows.append({"err": fit - float(rec.get("true_mm") or 0.0)})
    return _i2_accuracy_metrics(rows, "err")


def _i2_accuracy_build_runtime_groups(records, group_order, group_all, group_train, train_set, spec, ridge, min_model_train, seed, target_mm, max_correction_mm=0.0, pulse_penalty=1.0):
    spec = spec or {}
    group_models = {}
    groups = []
    train_records = [records[i] for i in sorted(train_set or set()) if i < len(records)]
    global_model = _i2_accuracy_fit_runtime_model(train_records, spec, ridge, seed, pulse_penalty)
    for key in group_order or []:
        rows = [rec for _, rec in (group_all.get(key) or [])]
        stage_train = [rec for _, rec in (group_train.get(key) or [])]
        if len(stage_train) >= max(1, int(min_model_train or 1)):
            model = _i2_accuracy_fit_runtime_model(stage_train, spec, ridge, seed, pulse_penalty)
            source = key if spec.get("grouped") else "group"
        else:
            model = global_model
            source = "global_fallback"
        group_models[key] = {
            "model": model,
            "source": source,
            "train_count": len(stage_train),
            "min_model_train": min_model_train,
        }
        corr_vals = [_i2_accuracy_predict_runtime_model(model, r) for r in rows]
        if corr_vals:
            clamp_min = int(math.floor(max(-20000.0, min(corr_vals) - 50.0)))
            clamp_max = int(math.ceil(min(20000.0, max(corr_vals) + 50.0)))
            if clamp_min > -int(target_mm):
                clamp_min = -int(target_mm)
            if clamp_max < int(target_mm):
                clamp_max = int(target_mm)
        else:
            clamp_min = -int(target_mm)
            clamp_max = int(target_mm)
        try:
            limit = float(max_correction_mm or 0.0)
        except Exception:
            limit = 0.0
        if limit <= 0.0:
            limit = float(target_mm) * 1.5
            limit = max(float(target_mm), limit)
        clamp_min = max(clamp_min, -int(round(limit)))
        clamp_max = min(clamp_max, int(round(limit)))
        groups.append({
            "key": key,
            "label": _i2_accuracy_group_label(key),
            "source": source,
            "count": len(rows),
            "train_count": len(stage_train),
            "min_model_train": min_model_train,
            "terms": _i2_accuracy_runtime_terms(model, spec),
            "formula_text": _i2_accuracy_runtime_formula_text(model, spec),
            "clamp_min_mm": clamp_min,
            "clamp_max_mm": clamp_max,
            "feature_names": list(spec.get("feature_names") or []),
            "base_features": list(spec.get("base_features") or []),
            "model_family": spec.get("model_family"),
            "model_kind": model.get("kind"),
            "pulse_penalty": float(pulse_penalty or 1.0),
        })
    return group_models, groups, global_model


def _i2_accuracy_stage_int(rec):
    return int(_cmp_num((rec or {}).get("stage")) or 0)


def _i2_accuracy_coeffs_x1000(coeffs, feature_names):
    out = []
    for i, _name in enumerate(feature_names or []):
        value = float((coeffs or [0.0] * len(feature_names))[i]) if i < len(coeffs or []) else 0.0
        if value > 2147483.0:
            value = 2147483.0
        if value < -2147483.0:
            value = -2147483.0
        out.append(int(round(value * 1000.0)))
    return out


def _i2_accuracy_c_expr_for_feature(name):
    name = str(name or "").strip()
    if not name:
        return None
    aliases = {
        "bias": "1.0f",
        "freq_k": "freq_k",
        "pulse_100": "pulse_100",
        "inv_freq_k": "i2_target_safe_inv(freq_k)",
        "freq_k_inv": "i2_target_safe_inv(freq_k)",
        "inv_pulse_100": "i2_target_safe_inv(pulse_100)",
        "pulse_100_inv": "i2_target_safe_inv(pulse_100)",
        "exp_neg_freq_k": "i2_target_exp_neg_approx(freq_k)",
        "exp_neg_pulse_100": "i2_target_exp_neg_approx(pulse_100)",
    }
    if name in aliases:
        return aliases[name]
    if "*" in name:
        parts = [_i2_accuracy_c_expr_for_feature(part.strip()) for part in name.split("*")]
        if any(part is None for part in parts):
            return None
        return "(" + " * ".join(parts) + ")"
    if "^" in name:
        base, power = name.split("^", 1)
        expr = _i2_accuracy_c_expr_for_feature(base.strip())
        if expr is None:
            return None
        try:
            n = int(power)
        except Exception:
            return None
        if n <= 1:
            return expr
        if n > 4:
            return None
        return "(" + " * ".join([expr] * n) + ")"
    return None


def _i2_accuracy_feature_order_is_freq_pulse_terms(feature_order):
    if not feature_order:
        return False
    return all(_i2_accuracy_c_expr_for_feature(name) is not None for name in feature_order)


def _i2_accuracy_target_comp_poly_c_block(groups, baseline, feature_order, model_key, model_family, runtime_group_mode="stage"):
    feature_order = list(feature_order or [])
    baseline_key = str(baseline or "dll_uncal").strip().lower()
    if baseline_key not in I2_ACCURACY_TARGET_COMP_EXPORT_BASELINES:
        return None, "polynomial export requires DLL uncal/physical-base baseline"
    if not _i2_accuracy_feature_order_is_freq_pulse_terms(feature_order):
        return None, "C export only supports terms built from freq_k and pulse_100"
    runtime_group_mode = str(runtime_group_mode or "stage").strip().lower()
    if runtime_group_mode not in I2_ACCURACY_RUNTIME_GROUP_MODES:
        return None, "C export only supports stage/stage_freq/fine frequency-bin runtime groups"

    stage_models = []
    for group in groups or []:
        if not isinstance(group, dict):
            continue
        stage_id = _i2_accuracy_stage_from_group(group)
        if stage_id not in (0, 1):
            continue
        model = group.get("runtime_model") or {}
        if model.get("kind") not in ("linear", "poly"):
            return None, f"S{stage_id} runtime model is not polynomial/linear"
        if list(model.get("feature_names") or []) != feature_order:
            return None, f"S{stage_id} feature order mismatch"
        freq_min, freq_max = (0, 2147483647)
        if _i2_accuracy_group_mode_has_freq(runtime_group_mode):
            freq_min, freq_max = _i2_accuracy_freq_range_from_group(group)
        stage_models.append((stage_id, freq_min, freq_max, group, model))

    stage_models.sort(key=lambda item: (item[0], item[1], item[2]))
    if not stage_models:
        return None, "no S0/S1 polynomial model available for C export"

    term_count = len(feature_order)
    version = datetime.now().strftime("func-%Y%m%d-%H%M%S")
    safe_model_key = str(model_key or I2_TARGET_COMP_MODEL_KEY).replace('"', "")
    safe_model_family = str(model_family or "poly").replace('"', "")
    freq_label = "stage+freq" if _i2_accuracy_group_mode_has_freq(runtime_group_mode) else "stage"
    need_inv = any(("inv_" in str(name) or str(name).endswith("_inv")) for name in feature_order)
    need_exp = any(str(name).startswith("exp_") for name in feature_order)
    lines = [
        "/* I2_TARGET_COMP_BEGIN */",
        f"#define I2_TARGET_COMP_VERSION \"{version}\"",
        f"#define I2_TARGET_COMP_BASE \"{baseline_key}\"",
        f"#define I2_TARGET_COMP_MODEL \"{safe_model_key}_{runtime_group_mode}_freq_pulse_s0s1\"",
        f"#define I2_TARGET_COMP_FEATURES \"compact {safe_model_family}(freq_k,pulse_100); {freq_label} S0/S1 only; S2 bypass\"",
        "#define I2_TARGET_COMP_HAS_RUNTIME 1",
        f"#define I2_TARGET_COMP_POLY_TERMS {int(term_count)}",
        "#define I2_TARGET_COMP_POLY_Q 1000",
        "typedef struct {",
        "    int8_t stage_id;",
        "    uint16_t freq_min_raw;",
        "    uint16_t freq_max_raw;",
        "    int16_t clamp_min_mm;",
        "    int16_t clamp_max_mm;",
        "    int32_t coef_x1000[I2_TARGET_COMP_POLY_TERMS];",
        "} i2_tof_target_poly_stage_t;",
        "static const i2_tof_target_poly_stage_t g_i2_target_poly[] = {",
    ]
    for stage_id, freq_min, freq_max, group, model in stage_models:
        coeffs = list(model.get("coeffs") or [])
        coeffs = (coeffs + [0.0] * term_count)[:term_count]
        coeffs_x1000 = _i2_accuracy_quantized_i32(coeffs, 1000.0)
        lines.append("    {")
        lines.append(
            "        %d, %d, %d, %d, %d,"
            % (
                int(stage_id),
                _i2_accuracy_c_u16_freq(freq_min),
                _i2_accuracy_c_u16_freq(freq_max),
                _i2_accuracy_c_i16(group.get("clamp_min_mm") or 0),
                _i2_accuracy_c_i16(group.get("clamp_max_mm") or 0),
            )
        )
        lines.append("        {" + _i2_accuracy_c_i32_array(coeffs_x1000) + "}")
        lines.append(
            "    }, /* %s S%d freq=[%d,%d) %s n=%d train=%d clamp=[%d,%d] */" % (
                str(group.get("key") or ""),
                int(stage_id),
                int(freq_min),
                int(freq_max),
                str(group.get("source") or ""),
                int(group.get("count") or 0),
                int(group.get("train_count") or 0),
                int(group.get("clamp_min_mm") or 0),
                int(group.get("clamp_max_mm") or 0),
            )
        )
    lines.extend([
        "};",
        "static const int32_t g_i2_target_poly_count = (int32_t)(sizeof(g_i2_target_poly) / sizeof(g_i2_target_poly[0]));",
        "",
    ])
    if need_inv:
        lines.extend([
        "static float i2_target_safe_inv(float v)",
        "{",
        "    if (v > -0.001f && v < 0.001f) return 0.0f;",
        "    return 1.0f / v;",
        "}",
        "",
        ])
    if need_exp:
        lines.extend([
        "static float i2_target_exp_neg_approx(float x)",
        "{",
        "    float base;",
        "    float y;",
        "    int32_t i;",
        "    if (x <= 0.0f) return 1.0f;",
        "    if (x >= 40.0f) return 0.0f;",
        "    base = 1.0f + x / 32.0f;",
        "    y = 1.0f;",
        "    for (i = 0; i < 32; ++i) y /= base;",
        "    return y;",
        "}",
        "",
        ])
    lines.extend([
        "static int32_t i2_target_poly_round_i32(float v) { return (int32_t)((v >= 0.0f) ? (v + 0.5f) : (v - 0.5f)); }",
        "",
        "static const i2_tof_target_poly_stage_t *i2_target_poly_find_model(int32_t stage_id, int32_t freq_raw)",
        "{",
        "    int32_t i;",
        "    for (i = 0; i < g_i2_target_poly_count; ++i) {",
        "        if (g_i2_target_poly[i].stage_id == stage_id && freq_raw >= g_i2_target_poly[i].freq_min_raw && freq_raw < g_i2_target_poly[i].freq_max_raw) return &g_i2_target_poly[i];",
        "    }",
        "    return NULL;",
        "}",
        "",
        "static float i2_target_poly_eval_mm(const i2_tof_target_poly_stage_t *m, int32_t freq_raw, int32_t pulse_width)",
        "{",
        "    float freq_k;",
        "    float pulse_100;",
        "    const int32_t *c;",
        "    float y;",
        "    if (m == NULL) return 0.0f;",
        "    freq_k = (float)freq_raw / 1000.0f;",
        "    pulse_100 = (float)pulse_width / 100.0f;",
        "    c = m->coef_x1000;",
        "    y = 0.0f;",
    ])
    for idx, name in enumerate(feature_order):
        expr = _i2_accuracy_c_expr_for_feature(name)
        lines.append(f"    y += ((float)c[{int(idx)}] / (float)I2_TARGET_COMP_POLY_Q) * ({expr}); /* {str(name).replace('*/', '')} */")
    lines.extend([
        "    return y;",
        "}",
        "",
        "static int32_t i2_tof_target_comp_runtime_mm(const i2_tof_algo_out_t *out, int32_t base_mm, int32_t freq_raw)",
        "{",
        "    int32_t stage_id = out ? out->stage_id : 0;",
        "    int32_t pulse_width = g_runtime_pulse_width > 0 ? g_runtime_pulse_width : (out ? out->pulse_width : 0);",
        "    const i2_tof_target_poly_stage_t *m = i2_target_poly_find_model(stage_id, freq_raw);",
        "    int32_t corr;",
        "    if (m == NULL) return base_mm;",
        "    corr = i2_target_poly_round_i32(i2_target_poly_eval_mm(m, freq_raw, pulse_width));",
        "    corr = clamp_i32(corr, m->clamp_min_mm, m->clamp_max_mm);",
        "    return base_mm + corr;",
        "}",
        "/* I2_TARGET_COMP_END */",
    ])
    return "\n".join(lines), None


def _i2_accuracy_target_comp_c_block(groups, baseline):
    c_block, _reason = _i2_accuracy_target_comp_poly_c_block(
        groups,
        baseline,
        list(I2_TARGET_COMP_FEATURE_NAMES),
        I2_TARGET_COMP_MODEL_KEY,
        "poly3",
    )
    return c_block or "\n".join([
        "/* I2_TARGET_COMP_BEGIN */",
        "#define I2_TARGET_COMP_VERSION \"none\"",
        "#define I2_TARGET_COMP_BASE \"dll_uncal\"",
        "#define I2_TARGET_COMP_MODEL \"none_freq_pulse\"",
        "#define I2_TARGET_COMP_FEATURES \"correction_mm = f(freq_raw,pulse_width); no synced model\"",
        "/* I2_TARGET_COMP_END */",
    ])


def _i2_accuracy_c_float(value):
    try:
        v = float(value)
    except Exception:
        v = 0.0
    if not math.isfinite(v) or abs(v) < 1e-30:
        return "0.0f"
    text = f"{v:.9g}"
    if "e" not in text.lower() and "." not in text:
        text += ".0"
    return text + "f"


def _i2_accuracy_c_float_array(values):
    return ", ".join(_i2_accuracy_c_float(v) for v in (values or []))


def _i2_accuracy_c_float_matrix(flat_values, rows, cols):
    vals = list(flat_values or [])
    lines = []
    for r in range(int(rows or 0)):
        row = []
        for c in range(int(cols or 0)):
            idx = r * int(cols or 0) + c
            row.append(vals[idx] if idx < len(vals) else 0.0)
        lines.append("        {" + _i2_accuracy_c_float_array(row) + "},")
    return "\n".join(lines)


def _i2_accuracy_c_i32(value):
    try:
        v = int(round(float(value)))
    except Exception:
        v = 0
    return max(-2147483648, min(2147483647, v))


def _i2_accuracy_c_i16(value):
    try:
        v = int(round(float(value)))
    except Exception:
        v = 0
    return max(-32768, min(32767, v))


def _i2_accuracy_c_i32_array(values):
    return ", ".join(str(_i2_accuracy_c_i32(v)) for v in (values or []))


def _i2_accuracy_c_i16_array(values):
    return ", ".join(str(_i2_accuracy_c_i16(v)) for v in (values or []))


def _i2_accuracy_c_i16_matrix(flat_values, rows, cols, indent="        "):
    vals = list(flat_values or [])
    lines = []
    for r in range(int(rows or 0)):
        row = []
        for c in range(int(cols or 0)):
            idx = r * int(cols or 0) + c
            row.append(vals[idx] if idx < len(vals) else 0)
        lines.append(indent + "{" + _i2_accuracy_c_i16_array(row) + "},")
    return "\n".join(lines)


def _i2_accuracy_c_u16_freq(value):
    try:
        v = int(round(float(value)))
    except Exception:
        v = 0
    if v >= 2147483647:
        return 65535
    return max(0, min(65535, v))


def _i2_accuracy_quantized_i16(values, scale):
    out = []
    for value in values or []:
        try:
            out.append(_i2_accuracy_c_i16(float(value) * float(scale)))
        except Exception:
            out.append(0)
    return out


def _i2_accuracy_quantized_i32(values, scale):
    out = []
    for value in values or []:
        try:
            out.append(_i2_accuracy_c_i32(float(value) * float(scale)))
        except Exception:
            out.append(0)
    return out


def _i2_accuracy_i16_quant_scale(values):
    nums = []
    for value in values or []:
        try:
            v = float(value)
        except Exception:
            v = 0.0
        if math.isfinite(v):
            nums.append(abs(v))
    max_abs = max(nums or [0.0])
    if max_abs <= 1e-12:
        return 32767
    return max(1, min(32767, int(math.floor(32700.0 / max_abs))))


def _i2_accuracy_stage_from_group(group):
    raw = _cmp_num((group or {}).get("stage_id"))
    if raw is not None:
        return int(raw)
    key = str((group or {}).get("key") or "").strip().upper()
    if key.startswith("S"):
        digits = ""
        for ch in key[1:]:
            if ch.isdigit():
                digits += ch
            else:
                break
        if digits:
            return int(digits)
    return None


def _i2_accuracy_freq_range_from_group(group):
    key = str((group or {}).get("key") or "").strip()
    parts = [p.strip() for p in key.split("|")]
    freq_key = ""
    for part in parts[1:]:
        if part in ("2k", "3-10k", ">=10k", "freq?"):
            freq_key = part
            break
        low_part = part.lower()
        if low_part.startswith("f") and "-" in low_part:
            bounds = low_part[1:].split("-", 1)
            lo = _cmp_num(bounds[0] if bounds else None)
            hi = _cmp_num(bounds[1] if len(bounds) > 1 else None)
            if lo is not None and hi is not None and hi > lo:
                return int(max(0, round(lo))), int(max(1, round(hi)))
    if freq_key == "2k":
        return 0, 3000
    if freq_key == "3-10k":
        return 3000, 10000
    if freq_key == ">=10k":
        return 10000, 2147483647
    if freq_key == "freq?":
        return 65535, 65535
    return 0, 2147483647


def _i2_accuracy_nn_model_shape(model):
    shapes = list((model or {}).get("weight_shapes") or [])
    if len(shapes) != 3:
        return None
    try:
        in_n = int(shapes[0][0])
        h1 = int(shapes[0][1])
        h1b = int(shapes[1][0])
        h2 = int(shapes[1][1])
        h2b = int(shapes[2][0])
        out_n = int(shapes[2][1])
    except Exception:
        return None
    if in_n != 2 or h1 <= 0 or h2 <= 0 or h1b != h1 or h2b != h2 or out_n != 1:
        return None
    return h1, h2


def _i2_accuracy_target_comp_nn_c_block(groups, baseline, feature_order, runtime_group_mode="stage"):
    feature_order = list(feature_order or [])
    baseline_key = str(baseline or "dll_uncal").strip().lower()
    if baseline_key not in I2_ACCURACY_TARGET_COMP_EXPORT_BASELINES:
        return None, "NN export requires DLL uncal/physical-base baseline"
    if feature_order != list(I2_TARGET_COMP_RUNTIME_FEATURE_NAMES):
        return None, "NN C export only supports freq_k + pulse_100"
    runtime_group_mode = str(runtime_group_mode or "stage").strip().lower()
    if runtime_group_mode not in I2_ACCURACY_RUNTIME_GROUP_MODES:
        return None, "NN C export only supports stage/stage_freq/fine frequency-bin runtime groups"

    stage_models = []
    shape = None
    for group in groups or []:
        if not isinstance(group, dict):
            continue
        stage_id = _i2_accuracy_stage_from_group(group)
        if stage_id not in (0, 1):
            continue
        model = group.get("runtime_model") or {}
        if model.get("kind") != "nn":
            return None, f"S{stage_id} runtime model is not NN"
        if list(model.get("feature_names") or []) != feature_order:
            return None, f"S{stage_id} feature order mismatch"
        model_shape = _i2_accuracy_nn_model_shape(model)
        if not model_shape:
            return None, f"S{stage_id} NN shape is unsupported"
        if shape is None:
            shape = model_shape
        elif shape != model_shape:
            return None, "S0/S1 NN hidden-layer shapes differ"
        freq_min, freq_max = (0, 2147483647)
        if _i2_accuracy_group_mode_has_freq(runtime_group_mode):
            freq_min, freq_max = _i2_accuracy_freq_range_from_group(group)
        stage_models.append((stage_id, freq_min, freq_max, group, model))

    stage_models.sort(key=lambda item: (item[0], item[1], item[2]))
    if not stage_models:
        return None, "no S0/S1 NN model available for C export"

    h1, h2 = shape or (0, 0)
    version = datetime.now().strftime("nn-%Y%m%d-%H%M%S")
    freq_label = "stage+freq" if _i2_accuracy_group_mode_has_freq(runtime_group_mode) else "stage"
    lines = [
        "/* I2_TARGET_COMP_BEGIN */",
        f"#define I2_TARGET_COMP_VERSION \"{version}\"",
        f"#define I2_TARGET_COMP_BASE \"{baseline_key}\"",
        f"#define I2_TARGET_COMP_MODEL \"nn_mlp_{runtime_group_mode}_freq_pulse_s0s1\"",
        f"#define I2_TARGET_COMP_FEATURES \"compact int16 nn(freq_k,pulse_100); {freq_label} S0/S1 only; S2 bypass\"",
        "#define I2_TARGET_COMP_HAS_RUNTIME 1",
        "#define I2_TARGET_COMP_NN_IN 2",
        f"#define I2_TARGET_COMP_NN_H1 {int(h1)}",
        f"#define I2_TARGET_COMP_NN_H2 {int(h2)}",
        "#define I2_TARGET_COMP_NN_X_Q 100000",
        "typedef struct {",
        "    int8_t stage_id;",
        "    uint16_t freq_min_raw;",
        "    uint16_t freq_max_raw;",
        "    int16_t clamp_min_mm;",
        "    int16_t clamp_max_mm;",
        "    uint16_t q_w0;",
        "    uint16_t q_b0;",
        "    uint16_t q_w1;",
        "    uint16_t q_b1;",
        "    uint16_t q_w2;",
        "    uint16_t q_b2;",
        "    int32_t mean_q[I2_TARGET_COMP_NN_IN];",
        "    int32_t std_q[I2_TARGET_COMP_NN_IN];",
        "    int16_t w0_q[I2_TARGET_COMP_NN_IN][I2_TARGET_COMP_NN_H1];",
        "    int16_t b0_q[I2_TARGET_COMP_NN_H1];",
        "    int16_t w1_q[I2_TARGET_COMP_NN_H1][I2_TARGET_COMP_NN_H2];",
        "    int16_t b1_q[I2_TARGET_COMP_NN_H2];",
        "    int16_t w2_q[I2_TARGET_COMP_NN_H2];",
        "    int32_t b2_q;",
        "} i2_tof_target_nn_stage_t;",
        "static const i2_tof_target_nn_stage_t g_i2_target_nn[] = {",
    ]

    for stage_id, freq_min, freq_max, group, model in stage_models:
        weights = model.get("weights") or []
        biases = model.get("biases") or []
        mean = (list(model.get("mean") or []) + [0.0, 0.0])[:2]
        std_raw = (list(model.get("std") or []) + [1.0, 1.0])[:2]
        std = [v if abs(float(v or 0.0)) >= 1e-9 else 1.0 for v in std_raw]
        w0 = list(weights[0] if len(weights) > 0 else [])
        w1 = list(weights[1] if len(weights) > 1 else [])
        w2 = list(weights[2] if len(weights) > 2 else [])
        b0 = list(biases[0] if len(biases) > 0 else [])
        b1 = list(biases[1] if len(biases) > 1 else [])
        b2 = list(biases[2] if len(biases) > 2 else [0.0])
        q_w0 = _i2_accuracy_i16_quant_scale(w0)
        q_b0 = _i2_accuracy_i16_quant_scale((b0 + [0.0] * h1)[:h1])
        q_w1 = _i2_accuracy_i16_quant_scale(w1)
        q_b1 = _i2_accuracy_i16_quant_scale((b1 + [0.0] * h2)[:h2])
        q_w2 = _i2_accuracy_i16_quant_scale((w2 + [0.0] * h2)[:h2])
        q_b2 = _i2_accuracy_i16_quant_scale(b2)
        mean_q = _i2_accuracy_quantized_i32(mean, 100000.0)
        std_q = [max(1, _i2_accuracy_c_i32(float(v or 1.0) * 100000.0)) for v in std]
        w0_q = _i2_accuracy_quantized_i16(w0, q_w0)
        w1_q = _i2_accuracy_quantized_i16(w1, q_w1)
        w2_q = _i2_accuracy_quantized_i16((w2 + [0.0] * h2)[:h2], q_w2)
        b0_q = _i2_accuracy_quantized_i16((b0 + [0.0] * h1)[:h1], q_b0)
        b1_q = _i2_accuracy_quantized_i16((b1 + [0.0] * h2)[:h2], q_b1)
        b2_q = _i2_accuracy_c_i32((b2[0] if b2 else 0.0) * float(q_b2))
        lines.append("    {")
        lines.append(
            "        %d, %d, %d, %d, %d, %d, %d, %d, %d, %d, %d,"
            % (
                int(stage_id),
                _i2_accuracy_c_u16_freq(freq_min),
                _i2_accuracy_c_u16_freq(freq_max),
                _i2_accuracy_c_i16(group.get("clamp_min_mm") or 0),
                _i2_accuracy_c_i16(group.get("clamp_max_mm") or 0),
                int(q_w0),
                int(q_b0),
                int(q_w1),
                int(q_b1),
                int(q_w2),
                int(q_b2),
            )
        )
        lines.append("        {" + _i2_accuracy_c_i32_array(mean_q) + "},")
        lines.append("        {" + _i2_accuracy_c_i32_array(std_q) + "},")
        lines.append("        {")
        lines.append(_i2_accuracy_c_i16_matrix(w0_q, 2, h1))
        lines.append("        },")
        lines.append("        {" + _i2_accuracy_c_i16_array(b0_q) + "},")
        lines.append("        {")
        lines.append(_i2_accuracy_c_i16_matrix(w1_q, h1, h2))
        lines.append("        },")
        lines.append("        {" + _i2_accuracy_c_i16_array(b1_q) + "},")
        lines.append("        {" + _i2_accuracy_c_i16_array(w2_q) + "},")
        lines.append("        " + str(b2_q))
        lines.append(
            "    }, /* %s S%d freq=[%d,%d) %s n=%d train=%d clamp=[%d,%d] */" % (
                str(group.get("key") or ""),
                int(stage_id),
                int(freq_min),
                int(freq_max),
                str(group.get("source") or ""),
                int(group.get("count") or 0),
                int(group.get("train_count") or 0),
                int(group.get("clamp_min_mm") or 0),
                int(group.get("clamp_max_mm") or 0),
            )
        )

    lines.extend([
        "};",
        "static const int32_t g_i2_target_nn_count = (int32_t)(sizeof(g_i2_target_nn) / sizeof(g_i2_target_nn[0]));",
        "",
        "static float i2_target_nn_relu(float v) { return (v > 0.0f) ? v : 0.0f; }",
        "static int32_t i2_target_nn_round_i32(float v) { return (int32_t)((v >= 0.0f) ? (v + 0.5f) : (v - 0.5f)); }",
        "static float i2_target_nn_scaled(int32_t v, int32_t q) { return (float)v / (float)q; }",
        "static float i2_target_nn_x(int32_t v) { return (float)v / (float)I2_TARGET_COMP_NN_X_Q; }",
        "",
        "static const i2_tof_target_nn_stage_t *i2_target_nn_find_model(int32_t stage_id, int32_t freq_raw)",
        "{",
        "    int32_t i;",
        "    for (i = 0; i < g_i2_target_nn_count; ++i) {",
        "        if (g_i2_target_nn[i].stage_id == stage_id && freq_raw >= g_i2_target_nn[i].freq_min_raw && freq_raw < g_i2_target_nn[i].freq_max_raw) return &g_i2_target_nn[i];",
        "    }",
        "    return NULL;",
        "}",
        "",
        "static float i2_target_nn_eval_mm(const i2_tof_target_nn_stage_t *m, int32_t freq_raw, int32_t pulse_width)",
        "{",
        "    float x[I2_TARGET_COMP_NN_IN];",
        "    float h1[I2_TARGET_COMP_NN_H1];",
        "    float h2[I2_TARGET_COMP_NN_H2];",
        "    float out;",
        "    int32_t i;",
        "    int32_t j;",
        "    if (m == NULL) return 0.0f;",
        "    x[0] = (((float)freq_raw / 1000.0f) - i2_target_nn_x(m->mean_q[0])) / i2_target_nn_x(m->std_q[0]);",
        "    x[1] = (((float)pulse_width / 100.0f) - i2_target_nn_x(m->mean_q[1])) / i2_target_nn_x(m->std_q[1]);",
        "    for (j = 0; j < I2_TARGET_COMP_NN_H1; ++j) {",
        "        float sum = i2_target_nn_scaled(m->b0_q[j], m->q_b0);",
        "        for (i = 0; i < I2_TARGET_COMP_NN_IN; ++i) sum += x[i] * i2_target_nn_scaled(m->w0_q[i][j], m->q_w0);",
        "        h1[j] = i2_target_nn_relu(sum);",
        "    }",
        "    for (j = 0; j < I2_TARGET_COMP_NN_H2; ++j) {",
        "        float sum = i2_target_nn_scaled(m->b1_q[j], m->q_b1);",
        "        for (i = 0; i < I2_TARGET_COMP_NN_H1; ++i) sum += h1[i] * i2_target_nn_scaled(m->w1_q[i][j], m->q_w1);",
        "        h2[j] = i2_target_nn_relu(sum);",
        "    }",
        "    out = i2_target_nn_scaled(m->b2_q, m->q_b2);",
        "    for (i = 0; i < I2_TARGET_COMP_NN_H2; ++i) out += h2[i] * i2_target_nn_scaled(m->w2_q[i], m->q_w2);",
        "    return out;",
        "}",
        "",
        "static int32_t i2_tof_target_comp_runtime_mm(const i2_tof_algo_out_t *out, int32_t base_mm, int32_t freq_raw)",
        "{",
        "    int32_t stage_id = out ? out->stage_id : 0;",
        "    int32_t pulse_width = g_runtime_pulse_width > 0 ? g_runtime_pulse_width : (out ? out->pulse_width : 0);",
        "    const i2_tof_target_nn_stage_t *m = i2_target_nn_find_model(stage_id, freq_raw);",
        "    int32_t corr;",
        "    if (m == NULL) return base_mm;",
        "    corr = i2_target_nn_round_i32(i2_target_nn_eval_mm(m, freq_raw, pulse_width));",
        "    corr = clamp_i32(corr, m->clamp_min_mm, m->clamp_max_mm);",
        "    return base_mm + corr;",
        "}",
        "/* I2_TARGET_COMP_END */",
    ])
    return "\n".join(lines), None


def _i2_accuracy_target_comp_records_metrics(records, key):
    rows = []
    for rec in records or []:
        value = _cmp_num(rec.get(key))
        if value is None:
            continue
        rows.append({"err": value})
    return _i2_accuracy_metrics(rows, "err")


def _i2_accuracy_build_target_compensation(records, train_set, ridge, min_stage_train, baseline, target_mm=500.0):
    feature_names = list(I2_TARGET_COMP_FEATURE_NAMES)
    train_records = [records[i] for i in sorted(train_set or set()) if i < len(records)]
    train_ids = {r.get("id") for r in train_records}
    test_ids = {r.get("id") for i, r in enumerate(records or []) if i not in (train_set or set())}
    min_stage_train = max(int(min_stage_train or 0), len(feature_names))

    def residual(r):
        return float(r.get("true_mm") or 0.0) - float(r.get("base_mm") or 0.0)

    if len(train_records) >= len(feature_names):
        global_coeffs = _i2_accuracy_solve_linear(
            [_i2_accuracy_make_x(r, feature_names) for r in train_records],
            [residual(r) for r in train_records],
            ridge,
        )
    else:
        global_coeffs = [0.0 for _ in feature_names]

    stages = sorted({_i2_accuracy_stage_int(r) for r in records or []})
    if not stages:
        stages = [0, 1, 2]

    groups = []
    coeff_by_stage = {}
    for stage in stages:
        rows = [r for r in records or [] if _i2_accuracy_stage_int(r) == stage]
        stage_train = [r for r in train_records if _i2_accuracy_stage_int(r) == stage]
        if len(stage_train) >= min_stage_train:
            coeffs = _i2_accuracy_solve_linear(
                [_i2_accuracy_make_x(r, feature_names) for r in stage_train],
                [residual(r) for r in stage_train],
                ridge,
            )
            source = "stage"
        else:
            coeffs = list(global_coeffs)
            source = "global_fallback"
        coeff_by_stage[stage] = coeffs
        corr_vals = [_i2_accuracy_dot(coeffs, _i2_accuracy_make_x(r, feature_names)) for r in rows]
        if corr_vals:
            clamp_min = int(math.floor(max(-20000.0, min(corr_vals) - 50.0)))
            clamp_max = int(math.ceil(min(20000.0, max(corr_vals) + 50.0)))
            if clamp_min > -int(target_mm):
                clamp_min = -int(target_mm)
            if clamp_max < int(target_mm):
                clamp_max = int(target_mm)
        else:
            clamp_min = -int(target_mm)
            clamp_max = int(target_mm)
        groups.append({
            "key": f"S{stage}",
            "label": f"S{stage}",
            "stage_id": stage,
            "source": source,
            "count": len(rows),
            "train_count": len(stage_train),
            "min_stage_train": min_stage_train,
            "coeffs": [round(float(c), 10) for c in coeffs],
            "coeffs_x1000": _i2_accuracy_coeffs_x1000(coeffs, feature_names),
            "clamp_min_mm": clamp_min,
            "clamp_max_mm": clamp_max,
            "terms": _i2_accuracy_terms(coeffs, feature_names),
            "formula_text": _i2_accuracy_formula_text(coeffs, feature_names),
        })

    for idx, rec in enumerate(records or []):
        stage = _i2_accuracy_stage_int(rec)
        coeffs = coeff_by_stage.get(stage) or global_coeffs
        corr = _i2_accuracy_dot(coeffs, _i2_accuracy_make_x(rec, feature_names))
        fitted = float(rec.get("base_mm") or 0.0) + corr
        rec["target_comp_correction_mm"] = round(corr, 3)
        rec["target_comp_mm"] = round(fitted, 3)
        rec["target_comp_error_mm"] = round(fitted - float(rec.get("true_mm") or 0.0), 3)
        rec["target_comp_source"] = "train" if idx in (train_set or set()) else "test"

    all_rows = list(records or [])
    train_rows = [r for r in all_rows if r.get("id") in train_ids]
    test_rows = [r for r in all_rows if r.get("id") in test_ids]
    for g in groups:
        rows = [r for r in all_rows if _i2_accuracy_stage_int(r) == int(g.get("stage_id") or 0)]
        g["raw"] = _i2_accuracy_metrics(rows, "raw_error_mm")
        g["fit"] = _i2_accuracy_metrics(rows, "target_comp_error_mm")
        g["improve_mae"] = _i2_accuracy_metric_delta(g["raw"], g["fit"])

    worst = []
    for r in sorted(all_rows, key=lambda item: abs(_cmp_num(item.get("target_comp_error_mm")) or 0.0), reverse=True)[:20]:
        worst.append({
            "id": r.get("id"),
            "session_id": r.get("session_id"),
            "stage": r.get("stage"),
            "true_mm": r.get("true_mm"),
            "base_mm": r.get("base_mm"),
            "target_comp_mm": r.get("target_comp_mm"),
            "raw_error_mm": r.get("raw_error_mm"),
            "target_comp_error_mm": r.get("target_comp_error_mm"),
            "freq_raw": r.get("freq_raw"),
            "front_x10": r.get("front_x10"),
            "peak_index": r.get("peak_index"),
            "pulse_width": r.get("pulse_width"),
            "reflectance": r.get("reflectance"),
        })

    c_block = _i2_accuracy_target_comp_c_block(groups, baseline)
    metrics = {
        "all_raw": _i2_accuracy_metrics(all_rows, "raw_error_mm"),
        "all_fit": _i2_accuracy_metrics(all_rows, "target_comp_error_mm"),
        "train_raw": _i2_accuracy_metrics(train_rows, "raw_error_mm"),
        "train_fit": _i2_accuracy_metrics(train_rows, "target_comp_error_mm"),
        "test_raw": _i2_accuracy_metrics(test_rows, "raw_error_mm"),
        "test_fit": _i2_accuracy_metrics(test_rows, "target_comp_error_mm"),
    }
    return {
        "target": "residual_mm = true_mm - base_mm",
        "prediction": "target_comp_mm = base_mm + correction_mm",
        "model_key": I2_TARGET_COMP_MODEL_KEY,
        "model_family": "poly3",
        "term_count": I2_TARGET_COMP_COEF_COUNT,
        "runtime_group": "stage",
        "runtime_features": feature_names,
        "runtime_base_features": list(I2_TARGET_COMP_BASE_FEATURE_NAMES),
        "feature_scales": [
            {"name": name, "label": _i2_accuracy_feature_label(name), "expr": _i2_accuracy_feature_expr(name)}
            for name in feature_names
        ],
        "baseline": baseline,
        "baseline_label": _i2_accuracy_baseline_label(baseline),
        "ridge": ridge,
        "min_stage_train": min_stage_train,
        "groups": groups,
        "metrics": metrics,
        "worst": worst,
        "c_block": c_block,
        "c_target_file": r"E:\phase1\debug_toll\unified-tool\core\algo_c\i2_wave_replay\i2_tof_algo_core.c",
        "c_marker": "I2_TARGET_COMP_BEGIN/I2_TARGET_COMP_END",
        "notes": [
            "true_mm only trains residual; it is not a runtime input",
            "runtime selection is stage only",
            "runtime base features are freq_raw, front_x10, peak_index, pulse_width with fixed scaling",
            "model is third-order interaction polynomial over freq/pulse",
            "coefficients are exported as x1000 fixed-point integers for i2_tof_algo_core.c",
        ],
    }


def _i2_accuracy_build_generic_compensation(records, train_set, ridge, min_group_train, baseline, target_mm, spec, group_order, group_all, group_train, runtime_group_mode, max_correction_mm=0.0, pulse_penalty=1.0):
    spec = spec or {}
    feature_names = list(spec.get("feature_names") or [])
    base_features = list(spec.get("base_features") or [])
    min_group_train = max(int(min_group_train or 0), 2 if spec.get("family") == "nn" else len(feature_names))
    train_records = [records[i] for i in sorted(train_set or set()) if i < len(records)]
    train_ids = {r.get("id") for r in train_records}
    test_ids = {r.get("id") for i, r in enumerate(records or []) if i not in (train_set or set())}
    if spec.get("grouped"):
        model_keys = list(group_order or [])
    else:
        model_keys = ["all"]
        group_all = {"all": [(idx, rec) for idx, rec in enumerate(records or [])]}
        group_train = {"all": [(idx, rec) for idx, rec in enumerate(records or []) if idx in (train_set or set())]}
    s0s1_export_mode = _i2_accuracy_is_freq_pulse_stage_export_spec(spec, runtime_group_mode)
    try:
        runtime_max_correction_mm = float(max_correction_mm or 0.0)
    except Exception:
        runtime_max_correction_mm = 0.0
    if s0s1_export_mode and runtime_max_correction_mm <= 0.0:
        runtime_max_correction_mm = 750.0
    if not s0s1_export_mode:
        runtime_max_correction_mm = 0.0
    group_models, groups, global_model = _i2_accuracy_build_runtime_groups(
        records,
        model_keys,
        group_all,
        group_train,
        train_set,
        spec,
        ridge,
        min_group_train,
        20260521,
        target_mm,
        runtime_max_correction_mm,
        pulse_penalty,
    )
    group_by_key = {str(g.get("key")): g for g in groups if isinstance(g, dict)}
    for idx, rec in enumerate(records or []):
        key = rec.get("group_key") if spec.get("grouped") else "all"
        if s0s1_export_mode and _i2_accuracy_stage_int(rec) not in (0, 1):
            info = {"model": None, "source": "stage_bypass"}
            corr = 0.0
        else:
            info = group_models.get(key) or {"model": global_model, "source": "global_fallback"}
            corr = _i2_accuracy_predict_runtime_model(info.get("model"), rec)
            clamp_group = group_by_key.get(str(key)) or {}
            lo = _cmp_num(clamp_group.get("clamp_min_mm"))
            hi = _cmp_num(clamp_group.get("clamp_max_mm"))
            if lo is not None and corr < lo:
                corr = lo
            if hi is not None and corr > hi:
                corr = hi
        fitted = float(rec.get("base_mm") or 0.0) + corr
        rec["target_comp_correction_mm"] = round(corr, 3)
        rec["target_comp_mm"] = round(fitted, 3)
        rec["target_comp_error_mm"] = round(fitted - float(rec.get("true_mm") or 0.0), 3)
        rec["target_comp_source"] = "train" if idx in (train_set or set()) else "test"
    all_rows = list(records or [])
    train_rows = [r for r in all_rows if r.get("id") in train_ids]
    test_rows = [r for r in all_rows if r.get("id") in test_ids]
    for g in groups:
        key = g.get("key")
        rows = list(all_rows) if key == "all" else [r for r in all_rows if r.get("group_key") == key]
        g["raw"] = _i2_accuracy_metrics(rows, "raw_error_mm")
        g["fit"] = _i2_accuracy_metrics(rows, "target_comp_error_mm")
        g["improve_mae"] = _i2_accuracy_metric_delta(g["raw"], g["fit"])
        if spec.get("family") != "nn":
            coeffs = (group_models.get(key) or {}).get("model", {}).get("coeffs") or []
            g["coeffs"] = [round(float(c), 10) for c in coeffs]
        stage_id = _i2_accuracy_stage_from_group(g)
        if s0s1_export_mode and stage_id not in (0, 1):
            g["runtime_model"] = None
            g["model_kind"] = "stage_bypass"
            g["source"] = "stage_bypass"
            g["formula_text"] = "S2 bypass: correction_mm = 0"
            g["terms"] = []
            g["clamp_min_mm"] = 0
            g["clamp_max_mm"] = 0
        else:
            g["runtime_model"] = (group_models.get(key) or {}).get("model")
    worst = []
    for r in sorted(all_rows, key=lambda item: abs(_cmp_num(item.get("target_comp_error_mm")) or 0.0), reverse=True)[:20]:
        worst.append({
            "id": r.get("id"),
            "session_id": r.get("session_id"),
            "stage": r.get("stage"),
            "true_mm": r.get("true_mm"),
            "base_mm": r.get("base_mm"),
            "target_comp_mm": r.get("target_comp_mm"),
            "raw_error_mm": r.get("raw_error_mm"),
            "target_comp_error_mm": r.get("target_comp_error_mm"),
            "freq_raw": r.get("freq_raw"),
            "front_x10": r.get("front_x10"),
            "peak_index": r.get("peak_index"),
            "pulse_width": r.get("pulse_width"),
            "reflectance": r.get("reflectance"),
        })
    metrics = {
        "all_raw": _i2_accuracy_metrics(all_rows, "raw_error_mm"),
        "all_fit": _i2_accuracy_metrics(all_rows, "target_comp_error_mm"),
        "train_raw": _i2_accuracy_metrics(train_rows, "raw_error_mm"),
        "train_fit": _i2_accuracy_metrics(train_rows, "target_comp_error_mm"),
        "test_raw": _i2_accuracy_metrics(test_rows, "raw_error_mm"),
        "test_fit": _i2_accuracy_metrics(test_rows, "target_comp_error_mm"),
    }
    return {
        "target": "residual_mm = true_mm - base_mm",
        "prediction": "target_comp_mm = base_mm + correction_mm",
        "model_key": spec.get("preset_key"),
        "model_family": spec.get("model_family"),
        "term_count": len(feature_names),
        "runtime_group": runtime_group_mode if spec.get("grouped") else "global",
        "runtime_group_mode": runtime_group_mode,
        "runtime_features": feature_names,
        "runtime_base_features": base_features,
        "feature_scales": [
            {
                "name": name,
                "label": _i2_accuracy_feature_label(name),
                "expr": _i2_accuracy_feature_expr(name),
                "penalty": _i2_accuracy_penalty_weights(feature_names, pulse_penalty)[idx] if idx < len(feature_names) else 1.0,
            }
            for idx, name in enumerate(feature_names)
        ],
        "baseline": baseline,
        "baseline_label": _i2_accuracy_baseline_label(baseline),
        "ridge": ridge,
        "pulse_penalty": float(pulse_penalty or 1.0),
        "min_stage_train": min_group_train,
        "groups": groups,
        "metrics": metrics,
        "worst": worst,
        "c_block": None,
        "c_target_file": r"E:\phase1\debug_toll\unified-tool\core\algo_c\i2_wave_replay\i2_tof_algo_core.c",
        "c_marker": "I2_TARGET_COMP_BEGIN/I2_TARGET_COMP_END",
        "notes": [
            "true_mm only trains residual; it is not a runtime input",
            "generic validation model; sync C stays disabled unless exportable four-feature stage poly3 is selected",
            "runtime features follow current UI-selected replay parameters",
        ],
    }


def _i2_accuracy_decode_target_coeffs(group, feature_names):
    feature_names = list(feature_names or [])
    coeffs = group.get("coeffs") if isinstance(group, dict) else None
    if isinstance(coeffs, list) and coeffs:
        out = [float(_cmp_num(v) or 0.0) for v in coeffs]
    else:
        fixed = group.get("coeffs_x1000") if isinstance(group, dict) else None
        out = [float(_cmp_num(v) or 0.0) / 1000.0 for v in (fixed or [])]
    if len(out) < len(feature_names):
        out.extend([0.0] * (len(feature_names) - len(out)))
    return out[:len(feature_names)]


def _i2_accuracy_apply_provided_target_compensation(records, target_compensation):
    target_compensation = target_compensation if isinstance(target_compensation, dict) else {}
    feature_names = list(target_compensation.get("runtime_features") or I2_TARGET_COMP_FEATURE_NAMES)
    if not feature_names:
        feature_names = list(I2_TARGET_COMP_FEATURE_NAMES)
    runtime_group_mode = str(target_compensation.get("runtime_group_mode") or "stage").strip().lower()
    model_family = str(target_compensation.get("model_family") or "").strip().lower()
    if model_family == "nn_mlp" or any(isinstance(g, dict) and g.get("runtime_model") for g in (target_compensation.get("groups") or [])):
        raw_groups = [g for g in (target_compensation.get("groups") or []) if isinstance(g, dict)]
        groups = []
        by_key = {}
        by_stage = {}
        fallback_group = None
        for group in raw_groups:
            item = dict(group)
            key = str(item.get("key") or ("all" if runtime_group_mode == "global" else ""))
            item.setdefault("label", _i2_accuracy_group_label(key))
            groups.append(item)
            by_key[key] = item
            stage_id = _i2_accuracy_stage_from_group(item)
            if stage_id is not None and str(item.get("source") or "") != "global_fallback":
                by_stage.setdefault(int(stage_id), item)
            if fallback_group is None and (runtime_group_mode == "global" or str(key).lower() in ("all", "global")):
                fallback_group = item
        for rec in records or []:
            if runtime_group_mode == "global":
                key = "all"
            else:
                key = _i2_accuracy_group_key(rec, rec.get("true_mm"), runtime_group_mode, rec.get("base_mm"), rec.get("features"))
            group = by_key.get(key)
            if group is None and runtime_group_mode == "stage":
                group = by_stage.get(_i2_accuracy_stage_int(rec))
            if group is None and runtime_group_mode == "global":
                group = fallback_group
            if group is None:
                corr = 0.0
                source = "missing_group"
            else:
                corr = _i2_accuracy_predict_runtime_model(group.get("runtime_model") or {}, rec)
                lo = _cmp_num(group.get("clamp_min_mm"))
                hi = _cmp_num(group.get("clamp_max_mm"))
                if lo is not None and corr < lo:
                    corr = lo
                if hi is not None and corr > hi:
                    corr = hi
                source = group.get("source") or group.get("key") or key
            fit = float(rec.get("base_mm") or 0.0) + corr
            rec["target_comp_correction_mm"] = round(corr, 3)
            rec["target_comp_mm"] = round(fit, 3)
            rec["target_comp_error_mm"] = round(fit - float(rec.get("true_mm") or 0.0), 3)
            rec["fit_correction_mm"] = rec["target_comp_correction_mm"]
            rec["fit_mm"] = rec["target_comp_mm"]
            rec["fit_error_mm"] = rec["target_comp_error_mm"]
            rec["target_comp_source"] = "validation"
            rec["model_source"] = source
            rec["group_key"] = key
            rec["group_label"] = _i2_accuracy_group_label(key)
            rec["split"] = "external"
            rec["validation_set"] = True
        for group in groups:
            key = str(group.get("key") or "all")
            rows = [r for r in records or [] if str(r.get("group_key") or "") == key] if key != "all" else list(records or [])
            group["validation_count"] = len(rows)
            group["raw"] = _i2_accuracy_metrics(rows, "raw_error_mm")
            group["fit"] = _i2_accuracy_metrics(rows, "fit_error_mm")
            group["improve_mae"] = _i2_accuracy_metric_delta(group["raw"], group["fit"])
        out = dict(target_compensation)
        out["groups"] = groups
        out["runtime_features"] = feature_names
        out["validation_applied"] = True
        out["validation_clamped_count"] = 0
        out["missing_stages"] = []
        return out
    raw_groups = [g for g in (target_compensation.get("groups") or []) if isinstance(g, dict)]
    groups = []
    by_stage = {}
    fallback_group = None
    for group in raw_groups:
        item = dict(group)
        raw_stage = _cmp_num(item.get("stage_id"))
        if raw_stage is None:
            raw_stage = _cmp_num(str(item.get("key") or "").lstrip("S"))
        try:
            stage_id = int(raw_stage) if raw_stage is not None else 0
        except Exception:
            stage_id = 0
        item["stage_id"] = stage_id
        item["coeffs"] = _i2_accuracy_decode_target_coeffs(item, feature_names)
        item["coeffs_x1000"] = _i2_accuracy_coeffs_x1000(item.get("coeffs"), feature_names)
        item.setdefault("key", f"S{stage_id}")
        item.setdefault("label", item.get("key"))
        item.setdefault("formula_text", _i2_accuracy_formula_text(item.get("coeffs"), feature_names))
        item.setdefault("terms", _i2_accuracy_terms(item.get("coeffs"), feature_names))
        groups.append(item)
        if str(item.get("key") or "").lower() in ("all", "global"):
            if fallback_group is None:
                fallback_group = item
        else:
            by_stage[stage_id] = item
    missing_stages = set()
    clamped_count = 0
    for rec in records or []:
        stage = _i2_accuracy_stage_int(rec)
        group = by_stage.get(stage) or fallback_group
        if group is None:
            corr = 0.0
            source = "missing_stage"
            missing_stages.add(stage)
        else:
            corr = _i2_accuracy_dot(group.get("coeffs"), _i2_accuracy_make_x(rec, feature_names))
            lo = _cmp_num(group.get("clamp_min_mm"))
            hi = _cmp_num(group.get("clamp_max_mm"))
            raw_corr = corr
            if lo is not None and corr < lo:
                corr = lo
            if hi is not None and corr > hi:
                corr = hi
            if abs(corr - raw_corr) > 1e-9:
                clamped_count += 1
            source = group.get("source") or group.get("key") or f"S{stage}"
        fit = float(rec.get("base_mm") or 0.0) + corr
        rec["target_comp_correction_mm"] = round(corr, 3)
        rec["target_comp_mm"] = round(fit, 3)
        rec["target_comp_error_mm"] = round(fit - float(rec.get("true_mm") or 0.0), 3)
        rec["fit_correction_mm"] = rec["target_comp_correction_mm"]
        rec["fit_mm"] = rec["target_comp_mm"]
        rec["fit_error_mm"] = rec["target_comp_error_mm"]
        rec["target_comp_source"] = "validation"
        rec["model_source"] = source
        rec["group_key"] = f"S{stage}"
        rec["group_label"] = _i2_accuracy_group_label(rec.get("group_key"))
        rec["split"] = "external"
        rec["validation_set"] = True

    stages_in_records = sorted({_i2_accuracy_stage_int(r) for r in records or []})
    for stage in stages_in_records:
        if stage not in by_stage:
            missing_stages.add(stage)
    for group in groups:
        stage_id = int(group.get("stage_id") or 0)
        rows = [r for r in records or [] if _i2_accuracy_stage_int(r) == stage_id]
        group["validation_count"] = len(rows)
        group["raw"] = _i2_accuracy_metrics(rows, "raw_error_mm")
        group["fit"] = _i2_accuracy_metrics(rows, "fit_error_mm")
        group["improve_mae"] = _i2_accuracy_metric_delta(group["raw"], group["fit"])

    out = dict(target_compensation)
    out["groups"] = groups
    out["runtime_features"] = feature_names
    out["validation_applied"] = True
    out["validation_clamped_count"] = clamped_count
    out["missing_stages"] = sorted(missing_stages)
    return out


def _i2_accuracy_replace_target_comp_block(source_text, c_block):
    begin = "/* I2_TARGET_COMP_BEGIN */"
    end = "/* I2_TARGET_COMP_END */"
    start = source_text.find(begin)
    if start < 0:
        raise ValueError("target compensation begin marker not found")
    stop = source_text.find(end, start)
    if stop < 0:
        raise ValueError("target compensation end marker not found")
    stop += len(end)
    block = str(c_block or "").strip()
    if begin not in block or end not in block:
        raise ValueError("generated compensation block is missing markers")
    return source_text[:start] + block + source_text[stop:]


def _i2_accuracy_stage_from_out(row, out_map):
    return int(_cmp_first_num(
        (out_map or {}).get("stage_id"),
        (out_map or {}).get("stage"),
        (out_map or {}).get("runtime_stage"),
        (row or {}).get("stage"),
    ) or 0)


def _i2_accuracy_synced_dll_row_from_replay(row, out_map, true_mm, baseline, group_mode, physical_point):
    row = dict(row or {})
    out_map = dict(out_map or {})
    true_mm = float(true_mm)
    base_mm = _cmp_first_num(out_map.get("wave_raw_uncal_dist_mm"), out_map.get("uncal_dist_mm"))
    cal_mm = _cmp_first_num(out_map.get("wave_raw_dist_mm"), out_map.get("cal_dist_mm"), out_map.get("wave_est_dist_mm"))
    if base_mm is None or cal_mm is None:
        return None
    stage = _i2_accuracy_stage_from_out(row, out_map)
    row["stage"] = stage
    row["freq_raw"] = _cmp_first_num(out_map.get("runtime_freq_raw"), out_map.get("freq_raw"), row.get("freq_raw"))
    row["pulse_width"] = _cmp_first_num(out_map.get("runtime_pulse_width"), out_map.get("pulse_width"), row.get("pulse_width"))
    row["front_x10"] = _cmp_first_num(out_map.get("front_x10"), row.get("front_x10"))
    row["peak_pos"] = _cmp_first_num(out_map.get("peak_index"), row.get("peak_pos"))
    row["peak_index"] = row["peak_pos"]
    row["peak_val"] = _cmp_first_num(out_map.get("peak_val"), out_map.get("amplitude"), row.get("peak_val"))
    row["signal_norm100"] = _i2_signal_norm100(row, out_map)
    row["noise_max"] = _cmp_first_num(out_map.get("noise_max"), row.get("noise_max"))
    features = _i2_accuracy_row_features(row, out_map, base_mm, physical_point)
    group_key = _i2_accuracy_group_key(row, true_mm, group_mode, base_mm, features)
    corr = float(cal_mm) - float(base_mm)
    rec = {
        "id": int(row.get("id") or row.get("db_id") or 0),
        "session_id": row.get("session_id"),
        "source_table": row.get("__i2_source_table") or "range_snapshots",
        "true_mm": round(true_mm, 3),
        "base_mm": round(float(base_mm), 3),
        "dll_uncal_mm": round(float(base_mm), 3),
        "dll_cal_mm": round(float(cal_mm), 3),
        "dll_correction_mm": round(corr, 3),
        "dll_error_mm": round(float(cal_mm) - true_mm, 3),
        "raw_error_mm": round(float(base_mm) - true_mm, 3),
        "baseline": baseline,
        "group_key": group_key,
        "group_label": _i2_accuracy_group_label(group_key),
        "target_key": _i2_accuracy_target_key(row, true_mm),
        "target_point_key": _i2_accuracy_target_point_key(row, true_mm),
        "stage": stage,
        "freq_raw": row.get("freq_raw"),
        "pulse_width": row.get("pulse_width"),
        "front_x10": row.get("front_x10"),
        "peak_index": row.get("peak_index"),
        "peak_val": row.get("peak_val"),
        "signal_norm100": row.get("signal_norm100"),
        "noise_max": row.get("noise_max"),
        "features": features,
        "final_gate": bool(out_map.get("final_gate")),
        "reject_reason": out_map.get("reject_reason"),
    }
    return rec


def _i2_accuracy_verify_synced_dll(params, target_compensation, target_mm):
    if run_i2_wave_replay_dll is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "i2 replay dll unavailable"}
    p = _i2_accuracy_params(params)
    baseline = str(p.get("baseline") or "firmware").strip().lower()
    group_mode = str(p.get("group_mode") or "stage").strip().lower()
    physical_point = _i2_accuracy_point_mode(p.get("physical_point"))
    filter_mode = _i2_validation_filter_mode(p.get("filter_mode"))
    try:
        src_rows, session_loads = _i2_accuracy_load_snapshot_rows(p["session_ids"], p["limit_per_session"], True)
        extra_rows, extra_loads = _i2_accuracy_load_extra_distance_rows(p["extra_distance_sessions"], p["limit_per_session"], True)
        src_rows.extend(extra_rows)
        session_loads.extend(extra_loads)
    except Exception as exc:
        return {"success": False, "error": str(exc)}
    try:
        slipway_offset = float(p.get("slipway_offset") or 0.0)
    except Exception:
        slipway_offset = 0.0
    records = []
    skipped_no_truth = 0
    skipped_replay = 0
    skipped_no_output = 0
    skipped_original_no_baseline = 0
    sample_replay = None
    for row in src_rows:
        true_mm = _i2_accuracy_true_mm(row, p["manual_true"], p["true_unit"], slipway_offset)
        if true_mm is None:
            skipped_no_truth += 1
            continue
        if baseline == "firmware":
            original_base = _cmp_norm_i2_mm(row.get("distance_mm"))
            if original_base is None or float(original_base) <= 0.0:
                skipped_original_no_baseline += 1
                continue
        inp = dict(row)
        inp["db_id"] = row.get("id")
        inp["dll_filter_mode"] = filter_mode
        dll = run_i2_wave_replay_dll(inp)
        if not dll or not dll.get("success"):
            skipped_replay += 1
            continue
        if sample_replay is None:
            sample_replay = {k: v for k, v in dll.items() if k not in ("dll_trace_text", "output")}
        rec = _i2_accuracy_synced_dll_row_from_replay(
            row,
            dict(dll.get("output") or {}),
            true_mm,
            baseline,
            group_mode,
            physical_point,
        )
        if rec is None:
            skipped_no_output += 1
            continue
        records.append(rec)
    applied = _i2_accuracy_apply_provided_target_compensation(records, target_compensation)
    diffs = []
    worst = []
    for rec in records:
        py_corr = _cmp_num(rec.get("target_comp_correction_mm"))
        dll_corr = _cmp_num(rec.get("dll_correction_mm"))
        if py_corr is not None and dll_corr is not None:
            delta = round(float(dll_corr) - float(py_corr), 3)
            rec["dll_python_correction_delta_mm"] = delta
            diffs.append(abs(delta))
    for rec in sorted(records, key=lambda r: max(
        abs(_cmp_num(r.get("dll_error_mm")) or 0.0),
        abs(_cmp_num(r.get("dll_python_correction_delta_mm")) or 0.0),
    ), reverse=True)[:20]:
        worst.append({
            "id": rec.get("id"),
            "session_id": rec.get("session_id"),
            "stage": rec.get("stage"),
            "true_mm": rec.get("true_mm"),
            "dll_uncal_mm": rec.get("dll_uncal_mm"),
            "dll_cal_mm": rec.get("dll_cal_mm"),
            "dll_correction_mm": rec.get("dll_correction_mm"),
            "python_correction_mm": rec.get("target_comp_correction_mm"),
            "corr_delta_mm": rec.get("dll_python_correction_delta_mm"),
            "dll_error_mm": rec.get("dll_error_mm"),
            "freq_raw": rec.get("freq_raw"),
            "pulse_width": rec.get("pulse_width"),
        })
    worst_correction_delta = []
    for rec in sorted(records, key=lambda r: abs(_cmp_num(r.get("dll_python_correction_delta_mm")) or 0.0), reverse=True)[:20]:
        worst_correction_delta.append({
            "id": rec.get("id"),
            "session_id": rec.get("session_id"),
            "stage": rec.get("stage"),
            "true_mm": rec.get("true_mm"),
            "dll_correction_mm": rec.get("dll_correction_mm"),
            "python_correction_mm": rec.get("target_comp_correction_mm"),
            "corr_delta_mm": rec.get("dll_python_correction_delta_mm"),
            "freq_raw": rec.get("freq_raw"),
            "pulse_width": rec.get("pulse_width"),
        })
    dll_metrics = _i2_accuracy_metrics(records, "dll_error_mm")
    raw_metrics = _i2_accuracy_metrics(records, "raw_error_mm")
    max_corr_delta = round(max(diffs), 3) if diffs else None
    mean_corr_delta = round(sum(diffs) / len(diffs), 3) if diffs else None
    strict_pass = bool(
        int(dll_metrics.get("count") or 0) == len(records)
        and _cmp_num(dll_metrics.get("max_abs")) is not None
        and float(dll_metrics.get("max_abs")) <= float(target_mm or p.get("target_mm") or 500.0)
    )
    corr_match = bool(max_corr_delta is not None and max_corr_delta <= 1.0)
    return {
        "success": bool(records),
        "error": None if records else "同步后DLL回放没有可验证记录",
        "status": "pass" if (records and strict_pass and corr_match) else "warn" if records else "failed",
        "strict_pass": strict_pass,
        "correction_match": corr_match,
        "count": len(records),
        "loaded": len(src_rows),
        "session_loads": session_loads,
        "skipped_no_truth": skipped_no_truth,
        "skipped_original_no_baseline": skipped_original_no_baseline,
        "skipped_replay": skipped_replay,
        "skipped_no_output": skipped_no_output,
        "target_mm": float(target_mm or p.get("target_mm") or 500.0),
        "raw_metrics": raw_metrics,
        "dll_metrics": dll_metrics,
        "python_metrics": _i2_accuracy_metrics(records, "fit_error_mm"),
        "correction_delta": {
            "count": len(diffs),
            "mean_abs_mm": mean_corr_delta,
            "max_abs_mm": max_corr_delta,
            "pass_threshold_mm": 1.0,
        },
        "applied_model": {
            "model_key": (target_compensation or {}).get("model_key"),
            "model_family": (target_compensation or {}).get("model_family"),
            "runtime_features": (target_compensation or {}).get("runtime_features"),
            "runtime_group_mode": (target_compensation or {}).get("runtime_group_mode"),
            "groups": len((applied or {}).get("groups") or []),
        },
        "sample_replay": {
            "db_id": (sample_replay or {}).get("db_id") or (((sample_replay or {}).get("input") or {}).get("db_id") if isinstance((sample_replay or {}).get("input"), dict) else None),
            "success": (sample_replay or {}).get("success"),
            "dll_path": (sample_replay or {}).get("dll_path"),
            "dll_version": (sample_replay or {}).get("dll_version"),
            "dll_build_stamp": (sample_replay or {}).get("dll_build_stamp"),
            "elapsed_ms": (sample_replay or {}).get("elapsed_ms"),
            "entry": (sample_replay or {}).get("entry"),
        },
        "worst": worst,
        "worst_correction_delta": worst_correction_delta,
        "verified_level": "source C marker write + DLL rebuild/reload + post-sync DLL waveform replay; not live MCU flash",
    }


def _i2_accuracy_core_path():
    return Path(__file__).resolve().parents[1] / "core" / "algo_c" / "i2_wave_replay" / "i2_tof_algo_core.c"


def _i2_accuracy_build_candidate_models(records, group_order, group_all, group_train, train_set,
                                        base_feature_names, ridge, min_model_train):
    train_records = [records[i] for i in sorted(train_set)]
    all_features = list(base_feature_names or [])
    extra_features = [
        "freq_k_sq",
    ]
    selected_features = _i2_accuracy_select_features(train_records, all_features, 8)
    specs = [
        {"key": "linear_all", "label": "全特征线性", "feature_names": all_features, "ridge": 0.0, "grouped": False},
        {"key": "ridge_all", "label": "全特征ridge", "feature_names": all_features, "ridge": ridge, "grouped": False},
        {"key": "stage_ridge_all", "label": "按阶段全特征ridge", "feature_names": all_features, "ridge": ridge, "grouped": True},
        {"key": "ridge_selected", "label": "相关性筛选ridge", "feature_names": selected_features, "ridge": ridge, "grouped": False},
        {"key": "poly2_selected", "label": "筛选+二次交叉", "feature_names": selected_features + extra_features, "ridge": max(float(ridge or 0.0), 0.01), "grouped": False},
        {"key": "stage_ridge_selected", "label": "按阶段筛选ridge", "feature_names": selected_features, "ridge": ridge, "grouped": True},
    ]
    out = []
    train_ids = {records[i].get("id") for i in train_set}
    test_ids = {r.get("id") for i, r in enumerate(records) if i not in train_set}
    y_train_by_id = {r.get("id"): float(r.get("true_mm") or 0.0) - float(r.get("base_mm") or 0.0) for r in train_records}
    for spec in specs:
        names = spec["feature_names"]
        if spec.get("grouped"):
            group_results = []
            for g in group_order:
                train_items = group_train.get(g) or []
                rows = [rec for _, rec in train_items]
                if len(rows) >= max(min_model_train, len(names)):
                    coeffs = _i2_accuracy_solve_linear(
                        [_i2_accuracy_make_x(r, names) for r in rows],
                        [float(r.get("true_mm") or 0.0) - float(r.get("base_mm") or 0.0) for r in rows],
                        spec["ridge"],
                    )
                    source = "group"
                else:
                    coeffs = _i2_accuracy_solve_linear(
                        [_i2_accuracy_make_x(r, names) for r in train_records],
                        [y_train_by_id.get(r.get("id"), 0.0) for r in train_records],
                        spec["ridge"],
                    )
                    source = "global_fallback"
                group_rows = [rec for _, rec in group_all.get(g, [])]
                group_results.append({
                    "key": g,
                    "label": _i2_accuracy_group_label(g),
                    "source": source,
                    "count": len(group_rows),
                    "train_count": len(rows),
                    "all": _i2_accuracy_model_metrics(group_rows, coeffs, names),
                    "coeffs": [round(float(c), 10) for c in coeffs],
                    "terms": _i2_accuracy_terms(coeffs, names),
                    "formula_text": _i2_accuracy_formula_text(coeffs, names),
                })
            # 对 grouped 模型的整体指标按每条记录所属组计算。
            pred_rows = []
            coeff_by_group = {g["key"]: g for g in group_results}
            for rec in records:
                g_model = coeff_by_group.get(rec.get("group_key")) or {}
                coeffs = g_model.get("coeffs") or []
                corr = _i2_accuracy_dot(coeffs, _i2_accuracy_make_x(rec, names))
                fit = float(rec.get("base_mm") or 0.0) + corr
                pred_rows.append({"id": rec.get("id"), "split": rec.get("split"), "err": fit - float(rec.get("true_mm") or 0.0)})
            out.append({
                "key": spec["key"],
                "label": spec["label"],
                "feature_names": names,
                "feature_count": len(names),
                "grouped": True,
                "all": _i2_accuracy_metrics(pred_rows, "err"),
                "train": _i2_accuracy_metrics([r for r in pred_rows if r.get("id") in train_ids], "err"),
                "test": _i2_accuracy_metrics([r for r in pred_rows if r.get("id") in test_ids], "err"),
                "groups": group_results,
            })
            continue
        coeffs = _i2_accuracy_solve_linear(
            [_i2_accuracy_make_x(r, names) for r in train_records],
            [y_train_by_id.get(r.get("id"), 0.0) for r in train_records],
            spec["ridge"],
        )
        out.append({
            "key": spec["key"],
            "label": spec["label"],
            "feature_names": names,
            "feature_count": len(names),
            "grouped": False,
            "ridge": spec["ridge"],
            "all": _i2_accuracy_model_metrics(records, coeffs, names),
            "train": _i2_accuracy_model_metrics(records, coeffs, names, train_ids),
            "test": _i2_accuracy_model_metrics(records, coeffs, names, test_ids),
            "terms": _i2_accuracy_terms(coeffs, names),
            "formula_text": _i2_accuracy_formula_text(coeffs, names),
        })
    out.sort(key=lambda item: (
        float("inf") if (item.get("test") or {}).get("mae") is None else float((item.get("test") or {}).get("mae")),
        float("inf") if (item.get("all") or {}).get("mae") is None else float((item.get("all") or {}).get("mae")),
    ))
    return out


def _i2_accuracy_build_sync_check(records, sample_replay, filter_mode, baseline):
    meta = _i2_validation_algo_meta(filter_mode)
    deltas = {
        "freq_raw": [],
        "front_x10": [],
        "peak_index": [],
        "pulse_width": [],
        "peak_val": [],
        "signal_norm100": [],
        "noise_max": [],
        "distance_mm": [],
    }
    for rec in records or []:
        pairs = (
            ("freq_raw", rec.get("freq_raw"), rec.get("fw_freq_raw")),
            ("front_x10", rec.get("front_x10"), rec.get("fw_front_x10")),
            ("peak_index", rec.get("peak_index"), rec.get("fw_peak_index")),
            ("pulse_width", rec.get("pulse_width"), rec.get("fw_pulse_width")),
            ("peak_val", rec.get("peak_val"), rec.get("fw_peak_val")),
            ("signal_norm100", rec.get("signal_norm100"), rec.get("fw_signal_norm100")),
            ("noise_max", rec.get("noise_max"), rec.get("fw_noise_max")),
            ("distance_mm", rec.get("dll_est_mm"), rec.get("firmware_mm")),
        )
        for key, dll_v, fw_v in pairs:
            a = _cmp_num(dll_v)
            b = _cmp_num(fw_v)
            if a is not None and b is not None:
                deltas[key].append(a - b)
    delta_summary = {}
    for key, vals in deltas.items():
        if vals:
            delta_summary[key] = {
                "count": len(vals),
                "mean": round(sum(vals) / len(vals), 4),
                "max_abs": round(max(abs(v) for v in vals), 4),
            }
        else:
            delta_summary[key] = {"count": 0, "mean": None, "max_abs": None}
    sample = sample_replay or {}
    return {
        "status": "source_static_and_dll_replay_checked",
        "input_contract": "range_snapshots.wave_b64 -> i2_wave_replay_run -> i2_tof_algo_run_with_scratch",
        "firmware_contract": "Measuring_F_FPGA.c includes the same i2_tof_algo_core.c source; firmware does not call the Windows DLL",
        "wrapper_contract": "i2_wave_replay.c exports i2_wave_replay_run and calls i2_tof_algo_run_with_scratch",
        "baseline": baseline,
        "algo": meta,
        "sample_replay": {
            "db_id": sample.get("db_id") or ((sample.get("input") or {}).get("db_id") if isinstance(sample.get("input"), dict) else None),
            "success": sample.get("success"),
            "dll_path": sample.get("dll_path"),
            "dll_version": sample.get("dll_version"),
            "dll_build_stamp": sample.get("dll_build_stamp"),
            "elapsed_ms": sample.get("elapsed_ms"),
            "entry": sample.get("entry"),
        },
        "field_delta": delta_summary,
        "verified_level": "backend replay + static source contract; not live hardware click",
    }


I2_ACCURACY_SYNC_STATES = {
    "analysis_only": "analysis_only",
    "standalone_export": "standalone_export",
    "synced_to_core": "synced_to_core",
}


def _i2_accuracy_sync_contract(firmware_export=None, target_compensation=None,
                               apply_to_core=None, dll_verification=None,
                               sync_state=None, reason=None):
    export = firmware_export if isinstance(firmware_export, dict) else {}
    comp = target_compensation if isinstance(target_compensation, dict) else {}
    apply_info = apply_to_core if isinstance(apply_to_core, dict) else {}
    verify = dll_verification if isinstance(dll_verification, dict) else {}
    exportable = bool(export.get("c_block"))
    applied = bool(apply_info.get("applied"))
    dll_ok = bool(verify.get("success"))
    correction_match = bool(verify.get("correction_match"))
    strict_pass = bool(verify.get("strict_pass"))
    state = str(sync_state or "").strip() or None
    if not state:
        if applied and dll_ok and correction_match:
            state = "synced_to_core"
        elif exportable:
            state = "standalone_export"
        else:
            state = "analysis_only"
    if state == "synced_to_core" and not (applied and dll_ok and correction_match):
        state = "standalone_export" if exportable else "analysis_only"
        if not reason:
            reason = "core write or DLL C/Python correction verification is incomplete"
    if state not in I2_ACCURACY_SYNC_STATES:
        state = "analysis_only"
    labels = {
        "analysis_only": "分析-only: 不允许作为最终固件/DLL算法",
        "standalone_export": "独立C导出: 已生成C block, 尚未通过主核心DLL闭环",
        "synced_to_core": "已同步核心C: i2_tof_algo_core.c + DLL回放闭环",
    }
    return {
        "state": state,
        "label": labels.get(state) or state,
        "publishable": bool(state == "synced_to_core" and strict_pass and correction_match and dll_ok),
        "exportable": exportable,
        "standalone_export": bool(exportable),
        "synced_to_core": bool(state == "synced_to_core"),
        "analysis_only": bool(state == "analysis_only"),
        "main_core_required": True,
        "python_only_allowed_as_final": False,
        "runtime_inputs": ["stage_id", "freq_raw", "pulse_width"],
        "s2_policy": "bypass: correction_mm=0",
        "final_formula": "final_mm = base_mm + correction_mm",
        "c_delta_threshold_mm": 1.0,
        "c_delta_ok": correction_match,
        "dll_verified": dll_ok,
        "dll_strict_pass": strict_pass,
        "reason": reason or export.get("sync_reason") or comp.get("sync_reason") or "",
        "target_file": export.get("target_file"),
        "marker": export.get("marker"),
        "recommended_model": export.get("recommended_model") or comp.get("model_key"),
        "c_runtime_shape": export.get("c_runtime_shape"),
        "correction_delta": (verify.get("correction_delta") or None),
        "verified_level": verify.get("verified_level") or "",
    }


def _i2_accuracy_annotate_sync(firmware_export=None, target_compensation=None,
                               apply_to_core=None, dll_verification=None,
                               sync_state=None, reason=None):
    export = dict(firmware_export or {}) if isinstance(firmware_export, dict) else {}
    comp = dict(target_compensation or {}) if isinstance(target_compensation, dict) else {}
    contract = _i2_accuracy_sync_contract(
        export,
        comp,
        apply_to_core=apply_to_core,
        dll_verification=dll_verification,
        sync_state=sync_state,
        reason=reason,
    )
    export["sync_state"] = contract["state"]
    export["sync_label"] = contract["label"]
    export["publishable"] = contract["publishable"]
    export["sync_contract"] = contract
    comp["sync_state"] = contract["state"]
    comp["sync_label"] = contract["label"]
    comp["publishable"] = contract["publishable"]
    comp["sync_contract"] = contract
    return export, comp, contract


def _i2_accuracy_build_firmware_export(formula, groups, model_candidates, baseline):
    feature_order = list((formula or {}).get("feature_order") or I2_TARGET_COMP_FEATURE_NAMES)
    model_key = (formula or {}).get("model_key") or I2_TARGET_COMP_MODEL_KEY
    model_family = str((formula or {}).get("model_family") or "").strip().lower()
    group_mode = str((formula or {}).get("group_mode") or (formula or {}).get("runtime_group") or "stage").strip().lower()
    export_groups = groups or (formula or {}).get("groups") or []
    c_notes = [
        "训练目标是真值-物理对齐base; 真值/靶子标签不进入运行时",
        "运行时统一只用 freq_raw 和 pulse_width, 缩放为 freq_k 与 pulse_100",
        "当前只导出 S0/S1 独立补偿函数; S2先旁路, correction_mm=0",
        "C同步块统一返回 final_mm = base_mm + correction_mm; 外层只做最终距离夹紧",
        "后续反函数/指数只要转成 freq/pulse term 或新增 runtime term, 同步接口不变",
    ]
    if model_family == "nn_mlp" and model_key == "nn_mlp_stage" and group_mode in I2_ACCURACY_RUNTIME_GROUP_MODES:
        c_block, reason = _i2_accuracy_target_comp_nn_c_block(export_groups, baseline, feature_order, group_mode)
        if c_block:
            group_shape = "stage+freq" if _i2_accuracy_group_mode_has_freq(group_mode) else "stage"
            return {
                "purpose": "target residual runtime compensation for i2_tof_algo_core.c",
                "baseline": baseline,
                "recommended_model": f"nn_mlp_{group_mode}_freq_pulse_s0s1",
                "base_formula": (formula or {}).get("base_formula") or {},
                "feature_order": feature_order,
                "feature_count": len(feature_order),
                "base_features": list(I2_TARGET_COMP_RUNTIME_FEATURE_NAMES),
                "groups": export_groups,
                "c_block": c_block,
                "target_file": r"E:\phase1\debug_toll\unified-tool\core\algo_c\i2_wave_replay\i2_tof_algo_core.c",
                "marker": "I2_TARGET_COMP_BEGIN/I2_TARGET_COMP_END",
                "c_runtime_shape": f"correction_mm = S0/S1 {group_shape} MLP(freq_raw/1000,pulse_width/100); final_mm = base_mm + correction_mm; S2 bypass",
                "c_code": "\n".join([
                    "/* Generated i2 S0/S1 NN target residual compensation block. */",
                    "/* Replace the block between I2_TARGET_COMP_BEGIN/I2_TARGET_COMP_END in i2_tof_algo_core.c. */",
                    "/* Runtime formula:",
                    " *   x0 = freq_raw / 1000",
                    " *   x1 = pulse_width / 100",
                    f" *   correction_mm = MLP_{group_shape}(x0, x1)",
                    " *   final_mm = clamp(base_mm + clamp(correction_mm))",
                    " * S2 and missing stages bypass correction.",
                    " */",
                    c_block,
                ]),
                "notes": c_notes + ["可通过 i2_accuracy_apply_formula_to_core 写回 i2_tof_algo_core.c 的 marker 区"],
            }
        return {
            "purpose": "analysis model only",
            "baseline": baseline,
            "recommended_model": model_key,
            "base_formula": (formula or {}).get("base_formula") or {},
            "feature_order": feature_order,
            "feature_count": len(feature_order),
            "base_features": list((formula or {}).get("feature_order") or []),
            "groups": export_groups,
            "c_block": None,
            "target_file": r"E:\phase1\debug_toll\unified-tool\core\algo_c\i2_wave_replay\i2_tof_algo_core.c",
            "marker": "I2_TARGET_COMP_BEGIN/I2_TARGET_COMP_END",
            "c_runtime_shape": f"analysis-only NN model; C export disabled: {reason or 'unsupported shape'}",
            "c_code": "",
            "notes": [
                "NN同步C当前支持 dll_uncal/dll_raw + stage/stage_freq/细频率分段 + nn_mlp_stage + freq/pulse",
                str(reason or "unsupported NN export"),
            ],
        }
    if model_family in ("linear", "poly2", "poly3", "inverse", "exp") and str(model_key or "").strip().lower() in ("linear_stage", "poly2_stage", "poly3_stage", "inverse_stage", "exp_stage") and group_mode in I2_ACCURACY_RUNTIME_GROUP_MODES:
        c_block, reason = _i2_accuracy_target_comp_poly_c_block(export_groups, baseline, feature_order, model_key, model_family, group_mode)
        if c_block:
            base_formula = (formula or {}).get("base_formula") or {}
            group_shape = "stage+freq" if _i2_accuracy_group_mode_has_freq(group_mode) else "stage"
            c_lines = [
                "/* Generated i2 S0/S1 target residual compensation block. */",
                "/* Replace the block between I2_TARGET_COMP_BEGIN/I2_TARGET_COMP_END in i2_tof_algo_core.c. */",
                "/* Runtime formula:",
                " *   x0 = freq_raw / 1000",
                " *   x1 = pulse_width / 100",
                f" *   correction_mm = {model_family}_{group_shape}(x0, x1)",
                " *   final_mm = clamp(base_mm + clamp(correction_mm))",
                " * S2 and missing stages bypass correction.",
                " */",
                f"/* baseline={baseline}; model={model_key}; features={', '.join(feature_order or [])} */",
            ]
            if base_formula.get("applied"):
                g = base_formula.get("global") or {}
                c_lines.append(
                    "/* global point line: base_mm = %.6f + %.6f * raw_point; point source=%s */" % (
                        float(g.get("offset_mm") or 0.0),
                        float(g.get("slope_mm_per_point") or 0.0),
                        str(base_formula.get("point_source") or "pickoff/front/peak"),
                    )
                )
            c_lines.append(c_block)
            return {
                "purpose": "target residual runtime compensation for i2_tof_algo_core.c",
                "baseline": baseline,
                "recommended_model": f"{model_key}_{group_mode}_freq_pulse_s0s1",
                "base_formula": base_formula,
                "feature_order": feature_order,
                "feature_count": len(feature_order),
                "base_features": list(I2_TARGET_COMP_RUNTIME_FEATURE_NAMES),
                "groups": export_groups,
                "c_block": c_block,
                "target_file": r"E:\phase1\debug_toll\unified-tool\core\algo_c\i2_wave_replay\i2_tof_algo_core.c",
                "marker": "I2_TARGET_COMP_BEGIN/I2_TARGET_COMP_END",
                "c_runtime_shape": f"correction_mm = S0/S1 {group_shape} {model_family}(freq_raw/1000,pulse_width/100); final_mm = base_mm + correction_mm; S2 bypass",
                "c_code": "\n".join(c_lines),
                "notes": c_notes + ["二次/三次/线性/反函数/指数都按同一个 freq/pulse 运行时函数同步"],
            }
        return {
            "purpose": "analysis model only",
            "baseline": baseline,
            "recommended_model": model_key,
            "base_formula": (formula or {}).get("base_formula") or {},
            "feature_order": feature_order,
            "feature_count": len(feature_order),
            "base_features": list((formula or {}).get("feature_order") or []),
            "groups": export_groups,
            "c_block": None,
            "target_file": r"E:\phase1\debug_toll\unified-tool\core\algo_c\i2_wave_replay\i2_tof_algo_core.c",
            "marker": "I2_TARGET_COMP_BEGIN/I2_TARGET_COMP_END",
            "c_runtime_shape": f"analysis-only polynomial model; C export disabled: {reason or 'unsupported shape'}",
            "c_code": "",
            "notes": [str(reason or "unsupported polynomial export")],
        }
    if True:
        return {
            "purpose": "analysis model only",
            "baseline": baseline,
            "recommended_model": model_key,
            "base_formula": (formula or {}).get("base_formula") or {},
            "feature_order": feature_order,
            "feature_count": len(feature_order),
            "base_features": list((formula or {}).get("feature_order") or []),
            "groups": groups or (formula or {}).get("groups") or [],
            "c_block": None,
            "target_file": r"E:\phase1\debug_toll\unified-tool\core\algo_c\i2_wave_replay\i2_tof_algo_core.c",
            "marker": "I2_TARGET_COMP_BEGIN/I2_TARGET_COMP_END",
            "c_runtime_shape": "analysis-only model; C export disabled for non-default feature/model selections",
            "c_code": "",
            "notes": [
                "同步C需要 dll_uncal/dll_raw + stage/stage_freq/细频率分段 + freq/pulse 输入",
                "当前选择的模型或输入参数没有对应固件运行时函数, 只做分析/验证",
            ],
        }


def _i2_accuracy_distance_bucket(true_mm):
    bucket = int(max(0.0, float(true_mm or 0.0)) // 10000) * 10
    return f"{bucket}-{bucket + 10}m"


def _i2_accuracy_stage_key(stage):
    return f"S{int(_cmp_num(stage) or 0)}"


def _i2_accuracy_report_target_label(key):
    return _i2_accuracy_group_label(key)


def _i2_accuracy_report_row(key, label, rows):
    rows = list(rows or [])
    raw_m = _i2_accuracy_metrics(rows, "raw_error_mm")
    fit_m = _i2_accuracy_metrics(rows, "fit_error_mm")
    return {
        "key": str(key),
        "label": str(label),
        "count": len(rows),
        "train_count": sum(1 for r in rows if r.get("split") == "train"),
        "test_count": sum(1 for r in rows if r.get("split") == "test"),
        "raw": raw_m,
        "fit": fit_m,
        "improve_mae": _i2_accuracy_metric_delta(raw_m, fit_m),
    }


def _i2_accuracy_report_section(records, key_fn, label_fn=None, sort_fn=None):
    order = []
    buckets = {}
    for rec in records or []:
        key = key_fn(rec)
        if key is None:
            key = "unknown"
        key = str(key)
        if key not in buckets:
            order.append(key)
            buckets[key] = []
        buckets[key].append(rec)
    if sort_fn:
        order = sorted(order, key=sort_fn)
    return [_i2_accuracy_report_row(k, label_fn(k) if label_fn else k, buckets.get(k) or []) for k in order]


def _i2_accuracy_build_report(records, groups):
    stage_sort = lambda k: int(float(k[1:])) if str(k).startswith("S") and str(k)[1:].replace(".", "", 1).isdigit() else 999
    dist_sort = lambda k: int(str(k).split("-", 1)[0]) if "-" in str(k) and str(k).split("-", 1)[0].isdigit() else 9999
    point_sort = lambda k: float(str(k).split("P", 1)[1].split("|", 1)[0]) if "P" in str(k) and str(k).split("P", 1)[1].split("|", 1)[0].replace(".", "", 1).isdigit() else 1e12
    return {
        "overall": _i2_accuracy_report_row("all", "全部样本", records),
        "by_session": _i2_accuracy_report_section(records, lambda r: r.get("session_id"), lambda k: f"#{k}", lambda k: int(k) if str(k).isdigit() else 999999),
        "by_target": _i2_accuracy_report_section(records, lambda r: r.get("target_key") or "R?", _i2_accuracy_report_target_label, None),
        "by_target_point": _i2_accuracy_report_section(records, lambda r: r.get("target_point_key") or "R?|P?", _i2_accuracy_report_target_label, point_sort),
        "by_stage": _i2_accuracy_report_section(records, lambda r: _i2_accuracy_stage_key(r.get("stage")), None, stage_sort),
        "by_stage_target": _i2_accuracy_report_section(records, lambda r: f"{_i2_accuracy_stage_key(r.get('stage'))}|{r.get('target_key') or 'R?'}", _i2_accuracy_report_target_label, None),
        "by_stage_target_point": _i2_accuracy_report_section(records, lambda r: f"{_i2_accuracy_stage_key(r.get('stage'))}|{r.get('target_point_key') or 'R?|P?'}", _i2_accuracy_report_target_label, point_sort),
        "by_distance": _i2_accuracy_report_section(records, lambda r: _i2_accuracy_distance_bucket(r.get("true_mm")), None, dist_sort),
        "by_group": [_i2_accuracy_report_row(g.get("key"), g.get("label"), [r for r in records if r.get("group_key") == g.get("key")]) for g in (groups or [])],
        "by_freq": _i2_accuracy_report_section(records, lambda r: r.get("freq_family") or "freq?", None, None),
        "by_stage_freq": _i2_accuracy_report_section(records, lambda r: f"{_i2_accuracy_stage_key(r.get('stage'))}|{r.get('freq_family') or 'freq?'}", _i2_accuracy_report_target_label, None),
        "by_split": _i2_accuracy_report_section(
            records,
            lambda r: r.get("split"),
            lambda k: "训练集" if k == "train" else "测试集" if k == "test" else "外部验证集" if k == "external" else str(k),
            None,
        ),
    }


def _i2_accuracy_metric_pack(rows, field):
    return _i2_accuracy_metrics(list(rows or []), field)


def _i2_accuracy_pipeline_step(key, title, input_text, formula_text, output_field, rows, c_target=None, can_push=False, notes=None):
    metric = _i2_accuracy_metric_pack(rows, output_field)
    return {
        "key": key,
        "title": title,
        "input": input_text,
        "formula": formula_text,
        "output": output_field,
        "metrics": metric,
        "c_target": c_target or {},
        "can_push_to_c": bool(can_push),
        "notes": list(notes or []),
    }


def _i2_accuracy_physical_formula_text(base_formula, physical_point=None):
    base_formula = base_formula if isinstance(base_formula, dict) else {}
    point = _i2_accuracy_point_mode(physical_point or base_formula.get("physical_point_mode") or base_formula.get("point_mode") or "front")
    raw = "front_x10 / 10" if point == "front" else "peak_x10 / 10" if point == "peak" else "pickoff_x10 / 10"
    k = _cmp_first_num(base_formula.get("k_mm_per_point"), ((base_formula.get("global") or {}) if isinstance(base_formula.get("global"), dict) else {}).get("slope_mm_per_point"), _I2_PHYS_K_MM_PER_POINT)
    stages = base_formula.get("stages") if isinstance(base_formula.get("stages"), dict) else {}
    parts = []
    for stage in ("0", "1", "2"):
        line = stages.get(stage) if isinstance(stages.get(stage), dict) else None
        if line and line.get("offset_mm") is not None:
            parts.append("S%s b=%.3f" % (stage, float(line.get("offset_mm") or 0.0)))
    b_text = "; ".join(parts) if parts else "b_stage = mean(true_mm - K * raw_point)"
    return "base_mm = b_stage + %.6f * (%s); %s" % (float(k or _I2_PHYS_K_MM_PER_POINT), raw, b_text)


def _i2_accuracy_dual_physical_formula_text(alignment):
    alignment = alignment if isinstance(alignment, dict) else {}
    k = float(_cmp_first_num(alignment.get("k_mm_per_point"), _I2_PHYS_K_MM_PER_POINT) or _I2_PHYS_K_MM_PER_POINT)
    def btxt(name):
        b = ((alignment.get(name) or {}).get("b_stage_mm") or {}) if isinstance(alignment.get(name), dict) else {}
        return "%s: S0=%s S1=%s S2=%s" % (name, b.get("0", "--"), b.get("1", "--"), b.get("2", "--"))
    return "front_dist = %.6f*(front_x10/10)+front_b; peak_dist = %.6f*(peak_x10/10)+peak_b; %s; %s; final=%s" % (
        k, k, btxt("front"), btxt("peak"), alignment.get("point_macro") or "I2_PHYS_ALIGN_POINT_MODE")



def _i2_accuracy_read_core_physical_alignment():
    try:
        text = _i2_accuracy_core_path().read_text(encoding="utf-8")
    except Exception:
        return {}
    defines = {}
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("#define I2_PHYS_ALIGN_"):
            continue
        parts = line.split(None, 2)
        if len(parts) >= 3:
            defines[parts[1]] = parts[2].strip()
    def int_define(name):
        raw = str(defines.get(name, "")).replace("LL", "").strip()
        try:
            return int(raw)
        except Exception:
            return None
    point_macro = defines.get("I2_PHYS_ALIGN_POINT_MODE") or ""
    return {
        "k_x1000000": int_define("I2_PHYS_ALIGN_K_X1000000"),
        "k_mm_per_point": (int_define("I2_PHYS_ALIGN_K_X1000000") or 0) / 1000000.0,
        "point_macro": point_macro,
        "point_mode": "peak" if "PEAK" in point_macro else "front" if "FRONT" in point_macro else "pickoff",
        "front": {"b_stage_mm": {
            "0": int_define("I2_PHYS_ALIGN_FRONT_B_S0_MM"),
            "1": int_define("I2_PHYS_ALIGN_FRONT_B_S1_MM"),
            "2": int_define("I2_PHYS_ALIGN_FRONT_B_S2_MM"),
        }},
        "peak": {"b_stage_mm": {
            "0": int_define("I2_PHYS_ALIGN_PEAK_B_S0_MM"),
            "1": int_define("I2_PHYS_ALIGN_PEAK_B_S1_MM"),
            "2": int_define("I2_PHYS_ALIGN_PEAK_B_S2_MM"),
        }},
        "target_file": str(_i2_accuracy_core_path()),
    }


def _i2_accuracy_base_formula_alignment(base_formula, physical_point=None):
    base_formula = base_formula if isinstance(base_formula, dict) else {}
    if not base_formula.get("applied"):
        return {}
    mode = _i2_accuracy_point_mode(physical_point or base_formula.get("physical_point_mode") or base_formula.get("point_mode") or "front")
    stages = base_formula.get("stages") if isinstance(base_formula.get("stages"), dict) else {}
    k = _cmp_first_num(base_formula.get("k_mm_per_point"), ((base_formula.get("global") or {}) if isinstance(base_formula.get("global"), dict) else {}).get("slope_mm_per_point"), _I2_PHYS_K_MM_PER_POINT)
    out = {
        "k_mm_per_point": float(k or _I2_PHYS_K_MM_PER_POINT),
        "k_x1000000": int(round(float(k or _I2_PHYS_K_MM_PER_POINT) * 1000000.0)),
        "point_mode": mode,
        "point_macro": _i2_accuracy_phys_point_macro(mode),
        "b_stage_mm": {},
    }
    for st in ("0", "1", "2"):
        line = stages.get(st) if isinstance(stages.get(st), dict) else None
        if line and line.get("offset_mm") is not None:
            out["b_stage_mm"][st] = int(round(float(line.get("offset_mm") or 0.0)))
    return out


def _i2_accuracy_compare_formula_to_core(formula_alignment, core_alignment):
    formula_alignment = formula_alignment if isinstance(formula_alignment, dict) else {}
    core_alignment = core_alignment if isinstance(core_alignment, dict) else {}
    mode = _i2_accuracy_point_mode(formula_alignment.get("point_mode") or "front")
    core_b = (((core_alignment.get(mode) or {}).get("b_stage_mm") or {}) if mode in ("front", "peak") else {})
    formula_b = formula_alignment.get("b_stage_mm") or {}
    mismatches = []
    if formula_alignment.get("k_x1000000") and core_alignment.get("k_x1000000") and int(formula_alignment.get("k_x1000000")) != int(core_alignment.get("k_x1000000")):
        mismatches.append("K")
    if formula_alignment.get("point_macro") and core_alignment.get("point_macro") and str(formula_alignment.get("point_macro")) != str(core_alignment.get("point_macro")):
        mismatches.append("POINT_MODE")
    for st in ("0", "1", "2"):
        if st in formula_b and core_b.get(st) is not None and int(formula_b.get(st)) != int(core_b.get(st)):
            mismatches.append(f"{mode}.S{st}")
    return {"matched": not mismatches, "mismatches": mismatches}


def _i2_accuracy_build_pipeline_summary(records, train_rows, test_rows, base_formula, formula, target_comp, firmware_export, physical_point, physical_alignment=None, apply_to_core=None):
    records = list(records or [])
    formula = formula if isinstance(formula, dict) else {}
    target_comp = target_comp if isinstance(target_comp, dict) else {}
    firmware_export = firmware_export if isinstance(firmware_export, dict) else {}
    physical_alignment = physical_alignment if isinstance(physical_alignment, dict) else None
    apply_to_core = apply_to_core if isinstance(apply_to_core, dict) else None
    firmware_metric = _i2_accuracy_metric_pack(records, "firmware_error_mm")
    if not firmware_metric.get("count"):
        firmware_metric = _i2_accuracy_metric_pack(records, "raw_error_mm")
    physical_formula = _i2_accuracy_dual_physical_formula_text(physical_alignment) if physical_alignment else _i2_accuracy_physical_formula_text(base_formula, physical_point)
    core_alignment = _i2_accuracy_read_core_physical_alignment()
    page_formula_alignment = physical_alignment if physical_alignment else _i2_accuracy_base_formula_alignment(base_formula, physical_point)
    core_compare = _i2_accuracy_compare_formula_to_core(page_formula_alignment, core_alignment)
    sync_contract = _i2_accuracy_sync_contract(
        firmware_export,
        target_comp,
        apply_to_core=apply_to_core,
        dll_verification=(apply_to_core or {}).get("dll_verification") if isinstance(apply_to_core, dict) else None,
    )
    steps = [
        _i2_accuracy_pipeline_step(
            "raw",
            "0 原始固件/数据库距离",
            "输入: firmware_mm / DB distance / protocol distance + true_mm",
            "firmware_error_mm = firmware_mm - true_mm",
            "firmware_error_mm" if firmware_metric.get("count") else "raw_error_mm",
            records,
            {"file": "MCU firmware/provider", "replace": "不在本拟合页替换；仅作为对比基线"},
            False,
            ["这是物理对齐前的原始误差基线"],
        ),
        _i2_accuracy_pipeline_step(
            "physical_align",
            "1 物理对齐 K/b",
            "输入: front_x10/peak_x10/pickoff_x10 + stage_id + true_mm",
            physical_formula,
            "base_error_mm",
            records,
            {
                "file": "core/algo_c/i2_wave_replay/i2_tof_algo_core.c",
                "replace": "I2_PHYS_ALIGN_K_X1000000 / FRONT_B_S*_MM / PEAK_B_S*_MM / I2_PHYS_ALIGN_POINT_MODE",
                "functions": "i2_tof_algo_physical_align_front_mm / i2_tof_algo_physical_align_peak_mm / i2_tof_algo_physical_align_mm",
            },
            True,
            ["物理对齐是一层独立步骤：只做 raw_point 到距离，不引入 freq/pulse 残差特征", "front_dist 与 peak_dist 两套公式都保留；POINT_MODE 只决定最终 cal_dist_mm 用哪套"],
        ),
        _i2_accuracy_pipeline_step(
            "residual_fit",
            "2 残差拟合/目标补偿",
            "输入: base_mm + runtime features(%s)" % ",".join(target_comp.get("runtime_features") or formula.get("feature_order") or []),
            "%s; %s" % (formula.get("target") or "residual_mm = true_mm - base_mm", formula.get("prediction") or "fit_mm = base_mm + correction_mm"),
            "fit_error_mm",
            records,
            {
                "file": "core/algo_c/i2_wave_replay/i2_tof_algo_core.c",
                "replace": "I2_TARGET_COMP_BEGIN/END coefficient table",
                "model": firmware_export.get("model") or target_comp.get("model_key") or formula.get("model_key"),
                "sync_state": sync_contract.get("state"),
                "sync_label": sync_contract.get("label"),
            },
            bool(firmware_export.get("c_block_present") or firmware_export.get("c_block")),
            ["这一层只拟合物理对齐后的 residual，不应该重新改变 K/b", sync_contract.get("label") or ""],
        ),
    ]
    def delta(a, b):
        if not a or not b:
            return None
        av = _cmp_num(a.get("mae"))
        bv = _cmp_num(b.get("mae"))
        if av is None or bv is None:
            return None
        return round(float(av) - float(bv), 3)
    steps[0]["metrics"] = firmware_metric
    steps[1]["improve_from_prev_mae"] = delta(steps[0].get("metrics"), steps[1].get("metrics"))
    steps[2]["improve_from_prev_mae"] = delta(steps[1].get("metrics"), steps[2].get("metrics"))
    out = {
        "title": "i2 algorithm calibration pipeline",
        "selected_physical_point": _i2_accuracy_point_mode(physical_point),
        "current_formula_alignment": page_formula_alignment,
        "core_physical_alignment": core_alignment,
        "core_compare": core_compare,
        "sync_contract": sync_contract,
        "steps": steps,
        "train": {
            "physical": _i2_accuracy_metric_pack(train_rows, "base_error_mm"),
            "fit": _i2_accuracy_metric_pack(train_rows, "fit_error_mm"),
        },
        "test": {
            "physical": _i2_accuracy_metric_pack(test_rows, "base_error_mm"),
            "fit": _i2_accuracy_metric_pack(test_rows, "fit_error_mm"),
        },
    }
    if physical_alignment:
        out["physical_alignment"] = physical_alignment
    if apply_to_core:
        out["apply_to_core"] = apply_to_core
    return out


def _i2_accuracy_load_snapshot_rows(session_ids, limit_per_session=0, include_wave=True):
    """加载 session 的 range_snapshots, 自动按用户标的盲区过滤.

    actual_pos_mm 标过且 < blind_zone_mm 的 row 不进入精度拟合 (滑台前盲区数据无意义).
    用户没标 blind_zone_mm 的 session 用默认 2000mm.
    """
    try:
        from core.debug_db import slipway_blind_zone_mm
    except Exception:
        slipway_blind_zone_mm = None
    rows = []
    session_loads = []
    page_limit = 100000
    for sid in [int(v) for v in (session_ids or []) if str(v).strip()]:
        loaded = 0
        fetched = 0
        total = 0
        skipped_blind = 0
        requested = int(limit_per_session or 0)
        try:
            blind_mm = int(slipway_blind_zone_mm(sid)) if slipway_blind_zone_mm else 2000
        except Exception:
            blind_mm = 2000
        while True:
            remaining = requested - fetched if requested > 0 else page_limit
            if remaining <= 0:
                break
            q_limit = min(page_limit, remaining)
            q = _ddb_call("query_range_snapshots", {"session_id": sid}, q_limit, fetched, bool(include_wave))
            if not q.get("success"):
                raise RuntimeError(q.get("error") or f"query_range_snapshots({sid}) failed")
            items = q.get("items") or []
            total = int(q.get("total") or q.get("count") or total or len(items))
            for item in items:
                if not isinstance(item, dict) or not item.get("wave_b64"):
                    continue
                # 滑台盲区过滤 (actual_pos_mm 标过才过滤; 没标的 row 默认放行)
                if blind_mm and item.get("actual_pos_mm") is not None:
                    try:
                        if float(item["actual_pos_mm"]) < float(blind_mm):
                            skipped_blind += 1
                            continue
                    except Exception:
                        pass
                rows.append(dict(item))
                loaded += 1
            fetched += len(items)
            if not items or fetched >= total or (requested > 0 and fetched >= requested):
                break
        session_loads.append({
            "session_id": sid,
            "loaded": loaded,
            "total": total,
            "limited": requested > 0 and fetched < total,
            "skipped_blind": skipped_blind,
            "blind_zone_mm": blind_mm,
        })
    return rows, session_loads


def _i2_accuracy_query_fit_rows(source_table, session_id, limit, offset, include_wave=True):
    if source_table == "debug_measures":
        q = _ddb_call("query_measures", {"session_id": int(session_id)}, int(limit), int(offset), "id_asc", bool(include_wave))
    else:
        q = _ddb_call("query_range_snapshots", {"session_id": int(session_id)}, int(limit), int(offset), bool(include_wave))
    if not q.get("success"):
        raise RuntimeError(q.get("error") or f"{source_table}({session_id}) failed")
    items = q.get("items") or q.get("rows") or []
    total = int(q.get("total") or q.get("count") or len(items))
    return items, total


def _i2_accuracy_load_extra_distance_rows(extra_distance_sessions, limit_per_session=0, include_wave=True):
    rows = []
    session_loads = []
    specs = _i2_accuracy_extra_distance_specs(extra_distance_sessions)
    page_limit = 100000
    try:
        req_limit = int(limit_per_session or 0)
    except Exception:
        req_limit = 0
    for spec in specs:
        sid = int(spec.get("session_id"))
        sources = ["range_snapshots", "debug_measures"] if spec.get("source_table") == "auto" else [spec.get("source_table")]
        loaded = 0
        fetched_total = 0
        total_sum = 0
        skipped_invalid = 0
        for source_table in sources:
            fetched = 0
            total = 0
            while True:
                remaining = req_limit - loaded if req_limit > 0 else page_limit
                if remaining <= 0:
                    break
                q_limit = min(page_limit, remaining)
                items, total = _i2_accuracy_query_fit_rows(source_table, sid, q_limit, fetched, include_wave)
                total_sum += total if fetched == 0 else 0
                for item in items:
                    if not isinstance(item, dict) or not item.get("wave_b64"):
                        continue
                    record_distance = _cmp_norm_i2_mm(item.get("distance_mm"))
                    if not spec.get("include_failed") and (record_distance is None or record_distance <= 0):
                        skipped_invalid += 1
                        continue
                    row = dict(item)
                    row["__i2_true_mm"] = float(spec.get("true_mm"))
                    row["__i2_source_table"] = source_table
                    row["__i2_extra_distance"] = True
                    row["__i2_label"] = spec.get("label") or ""
                    if spec.get("stage") is not None:
                        row["stage"] = int(spec.get("stage"))
                    else:
                        stage = _i2_accuracy_stage_override(row.get("stage"))
                        if stage is not None:
                            row["stage"] = stage
                    if _cmp_num(row.get("actual_pos_mm")) is None:
                        row["actual_pos_mm"] = float(spec.get("true_mm"))
                    if _cmp_num(row.get("target_mm")) is None:
                        row["target_mm"] = float(spec.get("true_mm"))
                    rows.append(row)
                    loaded += 1
                fetched += len(items)
                fetched_total += len(items)
                if not items or fetched >= total or (req_limit > 0 and loaded >= req_limit):
                    break
            if req_limit > 0 and loaded >= req_limit:
                break
        session_loads.append({
            "session_id": sid,
            "loaded": loaded,
            "total": total_sum or fetched_total,
            "limited": req_limit > 0 and loaded >= req_limit,
            "source_table": spec.get("source_table"),
            "annotated_true_mm": float(spec.get("true_mm")),
            "stage": spec.get("stage"),
            "extra_distance": True,
            "include_failed": bool(spec.get("include_failed")),
            "skipped_invalid": skipped_invalid,
        })
    return rows, session_loads


def _i2_accuracy_collect_replay_records(session_ids=None, manual_true=None, true_unit="mm",
                                        limit_per_session=0, filter_mode=0, baseline="dll_uncal",
                                        group_mode="stage", physical_point="pickoff", extra_distance_sessions=None,
                                        slipway_offset=0.0):
    if run_i2_wave_replay_dll is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "i2 replay dll unavailable"}
    if not session_ids and not _i2_accuracy_extra_distance_specs(extra_distance_sessions):
        return {"success": False, "error": "请选择至少一个会话或单点标注会话"}
    try:
        req_limit_per_session = int(limit_per_session or 0)
    except Exception:
        req_limit_per_session = 0
    limit_all_sessions = req_limit_per_session <= 0
    limit_per_session = 0 if limit_all_sessions else max(1, min(100000, req_limit_per_session))
    filter_mode = _i2_validation_filter_mode(filter_mode)
    physical_point = _i2_accuracy_point_mode(physical_point)

    try:
        src_rows, session_loads = _i2_accuracy_load_snapshot_rows(session_ids, limit_per_session, True)
        extra_rows, extra_loads = _i2_accuracy_load_extra_distance_rows(extra_distance_sessions, limit_per_session, True)
        src_rows.extend(extra_rows)
        session_loads.extend(extra_loads)
    except Exception as exc:
        return {"success": False, "error": str(exc)}

    records = []
    skipped_no_truth = 0
    skipped_replay = 0
    skipped_no_baseline = 0
    sample_replay = None
    try:
        slipway_offset = float(slipway_offset or 0.0)
    except Exception:
        slipway_offset = 0.0
    for row in src_rows:
        true_mm = _i2_accuracy_true_mm(row, manual_true, true_unit, slipway_offset)
        if true_mm is None:
            skipped_no_truth += 1
            continue
        inp = dict(row)
        inp["db_id"] = row.get("id")
        inp["dll_filter_mode"] = filter_mode
        dll = run_i2_wave_replay_dll(inp)
        if not dll or not dll.get("success"):
            skipped_replay += 1
            continue
        if sample_replay is None:
            sample_replay = {k: v for k, v in dll.items() if k not in ("dll_trace_text", "output")}
        out = dict(dll.get("output") or {})
        base_mm = _i2_accuracy_baseline_mm(row, out, baseline)
        if base_mm is None or float(base_mm) <= 0:
            skipped_no_baseline += 1
            continue
        firmware_mm = _i2_accuracy_firmware_mm(row, out)
        features = _i2_accuracy_row_features(row, out, base_mm, physical_point)
        raw_error = float(base_mm) - float(true_mm)
        group_key = _i2_accuracy_group_key(row, true_mm, group_mode, base_mm, features)
        target_key = _i2_accuracy_target_key(row, true_mm)
        target_point_key = _i2_accuracy_target_point_key(row, true_mm)
        freq_raw = _cmp_first_num(out.get("freq_raw"), row.get("freq_raw"))
        pulse_width = _cmp_first_num(out.get("pulse_width"), row.get("pulse_width"))
        front_x10 = _cmp_first_num(out.get("front_x10"), row.get("front_x10"))
        peak_index = _cmp_first_num(out.get("peak_index"), row.get("peak_pos"))
        peak_val = _cmp_first_num(out.get("peak_val"), out.get("amplitude"), row.get("peak_val"))
        noise_med = _cmp_first_num(out.get("noise_med"))
        noise_max = _cmp_first_num(out.get("noise_max"), row.get("noise_max"))
        signal_margin = _i2_signal_norm100(row, out)
        apd_vol = _cmp_first_num(row.get("apd_vol"), row.get("apd_voltage"), out.get("apd_vol"))
        ld_vol = _i2_accuracy_pick_ld(row, out)
        actual_pos_mm = _cmp_first_num(row.get("actual_pos_mm"), row.get("target_mm"), true_mm)
        records.append({
            "id": int(row.get("id")),
            "session_id": row.get("session_id"),
            "source_table": row.get("__i2_source_table") or "range_snapshots",
            "extra_distance": bool(row.get("__i2_extra_distance")),
            "true_source": "manual_extra_distance" if row.get("__i2_extra_distance") else "db_or_manual",
            "project_name": row.get("project_name"),
            "ts": row.get("ts"),
            "true_mm": round(float(true_mm), 3),
            "algo_mm": round(float(base_mm), 3),
            "base_mm": round(float(base_mm), 3),
            "baseline": baseline,
            "raw_error_mm": round(raw_error, 3),
            "raw_point": _i2_accuracy_raw_point(row, out, physical_point),
            "physical_point_mode": physical_point,
            "group_key": group_key,
            "group_label": _i2_accuracy_group_label(group_key),
            "target_key": target_key,
            "target_label": _i2_accuracy_group_label(target_key),
            "target_point_key": target_point_key,
            "target_point_label": _i2_accuracy_group_label(target_point_key),
            "target_mm": _cmp_first_num(row.get("target_mm")),
            "actual_pos_mm": actual_pos_mm,
            "reflectance": row.get("reflectance"),
            "firmware_mm": firmware_mm,
            "dll_est_mm": _cmp_first_num(out.get("wave_est_dist_mm"), out.get("distance_mm")),
            "dll_cal_mm": _cmp_first_num(out.get("wave_raw_dist_mm"), out.get("cal_dist_mm"), out.get("wave_est_dist_mm")),
            "dll_raw_mm": _cmp_first_num(out.get("wave_est_uncal_dist_mm"), out.get("wave_raw_uncal_dist_mm"), out.get("uncal_dist_mm")),
            "uncal_mm": _cmp_first_num(out.get("wave_est_uncal_dist_mm"), row.get("uncal_distance_mm")),
            "freq_raw": freq_raw,
            "fw_freq_raw": _cmp_first_num(row.get("freq_raw")),
            "freq_family": _i2_accuracy_freq_family(freq_raw),
            "pulse_width": pulse_width,
            "fw_pulse_width": _cmp_first_num(row.get("pulse_width")),
            "front_x10": front_x10,
            "fw_front_x10": _cmp_first_num(row.get("front_x10")),
            "peak_index": peak_index,
            "fw_peak_index": _cmp_first_num(row.get("peak_pos")),
            "peak_val": peak_val,
            "fw_peak_val": _cmp_first_num(row.get("peak_val")),
            "signal_norm100": signal_margin,
            "fw_signal_norm100": _cmp_first_num(row.get("signal_norm100"), row.get("peak_val")),
            "signal_margin": signal_margin,
            "noise_med": noise_med,
            "noise_max": noise_max,
            "fw_noise_max": _cmp_first_num(row.get("noise_max")),
            "z_like": _cmp_first_num(out.get("z_like")),
            "add_num_wave": _cmp_first_num(row.get("add_num_wave")),
            "stage": _cmp_first_num(row.get("stage")),
            "apd_vol": apd_vol,
            "ld_vol": ld_vol,
            "final_gate": bool(out.get("final_gate")),
            "reject_reason": out.get("reject_reason"),
            "features": features,
        })
        _i2_accuracy_record_common_errors(records[-1], true_mm, firmware_mm, base_mm)

    return {
        "success": True,
        "src_rows": src_rows,
        "session_loads": session_loads,
        "records": records,
        "sample_replay": sample_replay,
        "skipped_no_truth": skipped_no_truth,
        "skipped_replay": skipped_replay,
        "skipped_no_baseline": skipped_no_baseline,
        "limit_per_session": limit_per_session,
        "limit_all_sessions": limit_all_sessions,
        "filter_mode": filter_mode,
        "physical_point": physical_point,
    }


def _i2_stage_compare_true_mm(row, manual_true=None, true_unit="mm", slipway_offset=0.0):
    row = row or {}
    for key in ("__i2_true_mm", "true_mm_override", "manual_true_mm"):
        value = _cmp_num(row.get(key))
        if value is not None and value >= 0:
            return float(value)
    manual = _cmp_num(manual_true)
    if manual is not None and manual > 0:
        unit = str(true_unit or "mm").lower()
        return manual * 1000.0 if unit in ("m", "meter", "meters") else manual
    for key in ("actual_pos_mm", "target_mm"):
        value = _cmp_num(row.get(key))
        if value is not None and value >= 0:
            return float(value) + float(slipway_offset or 0.0)
    return None


def _i2_stage_compare_stage_shift(rows):
    stages = []
    for row in rows or []:
        value = _cmp_num((row or {}).get("stage"))
        if value is not None:
            stages.append(int(round(value)))
    if stages and min(stages) >= 1 and max(stages) <= 3 and 0 not in stages:
        return 1
    return 0


def _i2_stage_compare_norm_stage(value, shift=0):
    raw = _cmp_num(value)
    if raw is None:
        return 0
    stage = int(round(raw)) - int(shift or 0)
    if stage < 0:
        return 0
    if stage > 2:
        return 2
    return stage


def _i2_stage_compare_is_slipway_session(item):
    if not isinstance(item, dict):
        return False
    try:
        snapshot_count = int(item.get("snapshot_count") or item.get("total") or 0)
    except Exception:
        snapshot_count = 0
    if snapshot_count <= 0:
        return False
    category = str(item.get("category") or "").strip().lower()
    trial_mode = str(item.get("trial_mode") or item.get("trialMode") or "").strip().lower()
    text = " ".join(
        str(item.get(key) or "").strip().lower()
        for key in ("project_name", "projectName", "note", "remark", "name")
    )
    return (
        category == "slipway"
        or trial_mode == "slipway"
        or "slipway" in text
        or "滑台" in text
    )


def _i2_stage_compare_load_rows(session_ids, limit_per_session=0, include_wave=True, include_blind=True):
    try:
        from core.debug_db import slipway_blind_zone_mm
    except Exception:
        slipway_blind_zone_mm = None
    rows = []
    session_loads = []
    page_limit = 100000
    try:
        requested_default = int(limit_per_session or 0)
    except Exception:
        requested_default = 0
    for sid in [int(v) for v in (session_ids or []) if str(v).strip()]:
        loaded = 0
        fetched = 0
        total = 0
        skipped_blind = 0
        requested = max(0, requested_default)
        try:
            blind_mm = int(slipway_blind_zone_mm(sid)) if slipway_blind_zone_mm else 2000
        except Exception:
            blind_mm = 2000
        while True:
            remaining = requested - fetched if requested > 0 else page_limit
            if remaining <= 0:
                break
            q_limit = min(page_limit, remaining)
            q = _ddb_call("query_range_snapshots", {"session_id": sid}, q_limit, fetched, bool(include_wave))
            if not q.get("success"):
                raise RuntimeError(q.get("error") or f"query_range_snapshots({sid}) failed")
            items = q.get("items") or []
            total = int(q.get("total") or q.get("count") or total or len(items))
            for item in items:
                if not isinstance(item, dict):
                    continue
                if include_wave and not item.get("wave_b64"):
                    continue
                if not include_blind and blind_mm and item.get("actual_pos_mm") is not None:
                    try:
                        if float(item["actual_pos_mm"]) < float(blind_mm):
                            skipped_blind += 1
                            continue
                    except Exception:
                        pass
                rows.append(dict(item))
                loaded += 1
            fetched += len(items)
            if not items or fetched >= total or (requested > 0 and fetched >= requested):
                break
        session_loads.append({
            "session_id": sid,
            "loaded": loaded,
            "total": total,
            "limited": requested > 0 and fetched < total,
            "skipped_blind": skipped_blind,
            "blind_zone_mm": blind_mm,
            "include_blind": bool(include_blind),
        })
    return rows, session_loads


def _i2_stage_compare_num_pack(rows, field):
    vals = sorted(_cmp_num((row or {}).get(field)) for row in (rows or []))
    vals = [v for v in vals if v is not None]
    if not vals:
        return {"min": None, "max": None, "mean": None, "median": None}
    return {
        "min": round(vals[0], 3),
        "max": round(vals[-1], 3),
        "mean": round(sum(vals) / len(vals), 3),
        "median": round(float(statistics.median(vals)), 3),
    }


def _i2_stage_compare_group_summary(records):
    groups = {}
    for rec in records or []:
        key = (rec.get("session_id"), rec.get("stage"), str(rec.get("reflectance") if rec.get("reflectance") is not None else "NA"))
        groups.setdefault(key, []).append(rec)
    stat_fields = [
        "true_mm", "freq_raw", "pulse_width", "apd_vol", "ld_vol", "add_num_wave",
        "peak_val", "noise_max", "noise_med", "signal_norm100", "front_x10", "peak_index",
    ]
    out = []
    for key, rows in groups.items():
        sid, stage, reflectance = key
        item = {
            "session_id": sid,
            "stage": stage,
            "reflectance": reflectance,
            "n": len(rows),
            "base_error": _i2_accuracy_metrics(rows, "base_error_mm"),
            "cal_error": _i2_accuracy_metrics(rows, "dll_cal_error_mm"),
            "firmware_error": _i2_accuracy_metrics(rows, "firmware_error_mm"),
        }
        for field in stat_fields:
            pack = _i2_stage_compare_num_pack(rows, field)
            item[f"{field}_min"] = pack.get("min")
            item[f"{field}_max"] = pack.get("max")
            item[f"{field}_med"] = pack.get("median")
        out.append(item)
    return sorted(out, key=lambda r: (
        int(_cmp_num(r.get("session_id")) or 0),
        int(_cmp_num(r.get("stage")) or 0),
        str(r.get("reflectance") or ""),
    ))


def _i2_stage_compare_same_points(records, limit=500):
    points = {}
    for rec in records or []:
        true_mm = _cmp_num(rec.get("true_mm"))
        if true_mm is None:
            continue
        key = (
            int(_cmp_num(rec.get("stage")) or 0),
            str(rec.get("reflectance") if rec.get("reflectance") is not None else "NA"),
            round(float(true_mm), 3),
        )
        points.setdefault(key, []).append(rec)
    out = []
    for (stage, reflectance, true_mm), rows in points.items():
        by_session = {}
        for rec in rows:
            sid = rec.get("session_id")
            by_session.setdefault(sid, []).append(rec)
        if len(by_session) < 2:
            continue
        sessions = []
        for sid, srows in sorted(by_session.items(), key=lambda kv: int(_cmp_num(kv[0]) or 0)):
            sessions.append({
                "session_id": sid,
                "n": len(srows),
                "base_error_med": _i2_stage_compare_num_pack(srows, "base_error_mm").get("median"),
                "cal_error_med": _i2_stage_compare_num_pack(srows, "dll_cal_error_mm").get("median"),
                "freq_med": _i2_stage_compare_num_pack(srows, "freq_raw").get("median"),
                "pulse_med": _i2_stage_compare_num_pack(srows, "pulse_width").get("median"),
                "apd_med": _i2_stage_compare_num_pack(srows, "apd_vol").get("median"),
                "ld_med": _i2_stage_compare_num_pack(srows, "ld_vol").get("median"),
                "peak_med": _i2_stage_compare_num_pack(srows, "peak_val").get("median"),
                "noise_med": _i2_stage_compare_num_pack(srows, "noise_max").get("median"),
            })
        def _span(field):
            vals = [_cmp_num(item.get(field)) for item in sessions]
            vals = [v for v in vals if v is not None]
            return round(max(vals) - min(vals), 3) if len(vals) >= 2 else None
        out.append({
            "stage": stage,
            "reflectance": reflectance,
            "true_mm": true_mm,
            "session_count": len(sessions),
            "sample_count": len(rows),
            "base_error_span": _span("base_error_med"),
            "cal_error_span": _span("cal_error_med"),
            "freq_span": _span("freq_med"),
            "pulse_span": _span("pulse_med"),
            "apd_span": _span("apd_med"),
            "ld_span": _span("ld_med"),
            "sessions": sessions,
        })
    out.sort(key=lambda r: abs(_cmp_num(r.get("base_error_span")) or 0.0), reverse=True)
    return out[:max(1, int(limit or 500))]


def _i2_stage_compare_correlations(records, error_key="base_error_mm"):
    fields = [
        ("true_mm", "距离"),
        ("freq_raw", "频率"),
        ("pulse_width", "脉宽"),
        ("apd_vol", "APD"),
        ("ld_vol", "LD"),
        ("reflectance", "反射率"),
        ("add_num_wave", "累加"),
        ("peak_val", "峰值"),
        ("noise_max", "噪声"),
        ("signal_norm100", "信号"),
        ("front_x10", "前沿"),
        ("peak_index", "峰位"),
    ]
    ys = [_cmp_num((rec or {}).get(error_key)) for rec in (records or [])]
    out = []
    for key, label in fields:
        xs = [_cmp_num((rec or {}).get(key)) for rec in (records or [])]
        pairs = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
        if len(pairs) < 3:
            corr = None
        else:
            corr = _i2_accuracy_pearson([p[0] for p in pairs], [p[1] for p in pairs])
        out.append({
            "field": key,
            "label": label,
            "count": len(pairs),
            "corr": None if corr is None else round(float(corr), 4),
            "abs_corr": None if corr is None else round(abs(float(corr)), 4),
        })
    return sorted(out, key=lambda r: (r.get("abs_corr") is None, -(r.get("abs_corr") or 0.0)))


def i2_stage_compare_data(self, params=None):
    data = params if isinstance(params, dict) else {}
    if run_i2_wave_replay_dll is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "i2 replay dll unavailable"}
    session_ids = data.get("session_ids") or data.get("sessionIds") or []
    if isinstance(session_ids, str):
        for sep in (",", "，", "、", ";", "；"):
            session_ids = session_ids.replace(sep, " ")
        session_ids = [v for v in session_ids.split() if str(v).strip()]
    session_meta = {}
    slipway_id_set = set()
    try:
        try:
            meta_limit = max(300, int(data.get("sessionLimit") or 1000))
        except Exception:
            meta_limit = 1000
        sess = i2_accuracy_fit_sessions(self, meta_limit)
        for item in sess.get("items") or []:
            try:
                sid = int(item.get("id"))
            except Exception:
                continue
            meta = dict(item)
            session_meta[sid] = meta
            if _i2_stage_compare_is_slipway_session(meta):
                slipway_id_set.add(sid)
    except Exception:
        session_meta = {}
        slipway_id_set = set()
    if not session_ids:
        try:
            default_count = max(1, min(12, int(data.get("defaultSessionCount") or 6)))
        except Exception:
            default_count = 6
        session_ids = sorted(slipway_id_set, reverse=True)[:default_count]
    else:
        session_ids = [int(v) for v in session_ids if str(v).strip()]
        if slipway_id_set:
            session_ids = [sid for sid in session_ids if sid in slipway_id_set]
    if not session_ids:
        return {"success": False, "error": "没有可对比的滑台会话"}
    baseline = str(data.get("baseline") or "dll_uncal").strip().lower()
    if baseline not in I2_ACCURACY_BASELINES:
        baseline = "dll_uncal"
    physical_point = _i2_accuracy_point_mode(data.get("physical_point", data.get("physicalPoint", "pickoff")))
    filter_mode = _i2_validation_filter_mode(data.get("filter_mode", data.get("filterMode", 0)))
    include_blind = _i2_accuracy_bool(data.get("include_blind", data.get("includeBlind")), True)
    try:
        limit_per_session = int(data.get("limit_per_session", data.get("limitPerSession", 0)) or 0)
    except Exception:
        limit_per_session = 0
    try:
        slipway_offset = float(_cmp_first_num(data.get("slipway_offset"), data.get("slipwayOffset")) or 0.0)
    except Exception:
        slipway_offset = 0.0
    try:
        src_rows, session_loads = _i2_stage_compare_load_rows(session_ids, limit_per_session, True, include_blind)
    except Exception as exc:
        return {"success": False, "error": str(exc)}


    rows_by_session = {}
    for row in src_rows:
        rows_by_session.setdefault(int(row.get("session_id") or 0), []).append(row)
    stage_shift_by_session = {
        sid: _i2_stage_compare_stage_shift(rows)
        for sid, rows in rows_by_session.items()
    }

    records = []
    skipped_no_truth = 0
    skipped_replay = 0
    skipped_no_baseline = 0
    sample_replay = None
    for row in src_rows:
        sid = int(row.get("session_id") or 0)
        shift = int(stage_shift_by_session.get(sid) or 0)
        stage_raw = _cmp_first_num(row.get("stage"))
        stage_norm = _i2_stage_compare_norm_stage(stage_raw, shift)
        true_mm = _i2_stage_compare_true_mm(row, data.get("manual_true", data.get("manualTrue")), data.get("true_unit", data.get("trueUnit", "mm")), slipway_offset)
        if true_mm is None:
            skipped_no_truth += 1
            continue
        inp = dict(row)
        inp["db_id"] = row.get("id")
        inp["stage"] = stage_norm
        inp["dll_filter_mode"] = filter_mode
        try:
            dll = run_i2_wave_replay_dll(inp)
        except Exception:
            dll = None
        if not dll or not dll.get("success"):
            skipped_replay += 1
            continue
        if sample_replay is None:
            sample_replay = {k: v for k, v in dll.items() if k not in ("dll_trace_text", "output")}
        out = dict(dll.get("output") or {})
        base_mm = _i2_accuracy_baseline_mm(inp, out, baseline)
        if base_mm is None:
            skipped_no_baseline += 1
            continue
        firmware_mm = _i2_accuracy_firmware_mm(row, out)
        dll_cal_mm = _cmp_first_num(out.get("wave_raw_dist_mm"), out.get("cal_dist_mm"), out.get("wave_est_dist_mm"))
        freq_raw = _cmp_first_num(out.get("runtime_freq_raw"), out.get("freq_raw"), row.get("freq_raw"))
        pulse_width = _cmp_first_num(out.get("runtime_pulse_width"), row.get("pulse_width"), out.get("pulse_width"))
        front_x10 = _cmp_first_num(out.get("front_x10"), row.get("front_x10"))
        peak_index = _cmp_first_num(out.get("peak_index"), row.get("peak_pos"))
        peak_val = _cmp_first_num(out.get("peak_val"), out.get("amplitude"), row.get("peak_val"))
        noise_med = _cmp_first_num(out.get("noise_med"))
        noise_max = _cmp_first_num(out.get("noise_max"), row.get("noise_max"))
        signal_norm = _i2_signal_norm100(inp, out)
        rec = {
            "id": int(row.get("id") or 0),
            "session_id": sid,
            "project_name": (session_meta.get(sid) or {}).get("project_name"),
            "stage": stage_norm,
            "stage_norm": stage_norm,
            "stage_raw": stage_raw,
            "stage_shift": shift,
            "true_mm": round(float(true_mm), 3),
            "actual_pos_mm": _cmp_first_num(row.get("actual_pos_mm"), row.get("target_mm"), true_mm),
            "target_mm": _cmp_first_num(row.get("target_mm")),
            "reflectance": row.get("reflectance"),
            "baseline": baseline,
            "base_mm": round(float(base_mm), 3),
            "base_error_mm": round(float(base_mm) - float(true_mm), 3),
            "residual_mm": round(float(true_mm) - float(base_mm), 3),
            "firmware_mm": firmware_mm,
            "firmware_error_mm": _i2_accuracy_error_from_distance(firmware_mm, true_mm),
            "dll_cal_mm": dll_cal_mm,
            "dll_cal_error_mm": _i2_accuracy_error_from_distance(dll_cal_mm, true_mm),
            "dll_raw_mm": _cmp_first_num(out.get("wave_est_uncal_dist_mm"), out.get("wave_raw_uncal_dist_mm"), out.get("uncal_dist_mm")),
            "uncal_mm": _cmp_first_num(out.get("wave_est_uncal_dist_mm"), row.get("uncal_distance_mm")),
            "raw_point": _i2_accuracy_raw_point(inp, out, physical_point),
            "physical_point_mode": physical_point,
            "freq_raw": freq_raw,
            "fw_freq_raw": _cmp_first_num(row.get("freq_raw")),
            "freq_family": _i2_accuracy_freq_family(freq_raw),
            "pulse_width": pulse_width,
            "fw_pulse_width": _cmp_first_num(row.get("pulse_width")),
            "apd_vol": _cmp_first_num(row.get("apd_vol"), row.get("apd_voltage"), out.get("apd_vol")),
            "ld_vol": _i2_accuracy_pick_ld(row, out),
            "add_num_wave": _cmp_first_num(row.get("add_num_wave"), row.get("actual_seg_count")),
            "front_x10": front_x10,
            "fw_front_x10": _cmp_first_num(row.get("front_x10")),
            "peak_index": peak_index,
            "peak_x10": _cmp_first_num(out.get("peak_x10"), row.get("peak_x10")),
            "fw_peak_index": _cmp_first_num(row.get("peak_pos")),
            "peak_val": peak_val,
            "fw_peak_val": _cmp_first_num(row.get("peak_val")),
            "noise_med": noise_med,
            "noise_max": noise_max,
            "fw_noise_max": _cmp_first_num(row.get("noise_max")),
            "signal_norm100": signal_norm,
            "z_like": _cmp_first_num(out.get("z_like")),
            "final_gate": bool(out.get("final_gate")),
            "reject_reason": out.get("reject_reason"),
            "features": _i2_accuracy_row_features(inp, out, base_mm, physical_point),
        }
        records.append(rec)

    sessions = []
    for sid in session_ids:
        meta = dict(session_meta.get(int(sid)) or {"id": sid})
        loads = next((item for item in session_loads if int(item.get("session_id") or 0) == int(sid)), {})
        meta.update({
            "id": int(sid),
            "stage_shift": int(stage_shift_by_session.get(int(sid)) or 0),
            "loaded": int(loads.get("loaded") or 0),
            "total": int(loads.get("total") or 0),
            "skipped_blind": int(loads.get("skipped_blind") or 0),
        })
        sessions.append(meta)
    return {
        "success": True,
        "session_ids": session_ids,
        "sessions": sessions,
        "loaded": len(src_rows),
        "used": len(records),
        "records": records,
        "summary": _i2_stage_compare_group_summary(records),
        "same_points": _i2_stage_compare_same_points(records, int(data.get("samePointLimit") or 500)),
        "correlations": _i2_stage_compare_correlations(records, data.get("error_key", data.get("errorKey", "base_error_mm"))),
        "session_loads": session_loads,
        "stage_shift_by_session": stage_shift_by_session,
        "skipped_no_truth": skipped_no_truth,
        "skipped_replay": skipped_replay,
        "skipped_no_baseline": skipped_no_baseline,
        "baseline": baseline,
        "baseline_label": _i2_accuracy_baseline_label(baseline),
        "physical_point": physical_point,
        "physical_point_label": _i2_accuracy_point_mode_label(physical_point),
        "filter_mode": filter_mode,
        "include_blind": bool(include_blind),
        "sample_replay": sample_replay,
        **_i2_validation_algo_meta(filter_mode),
    }


def i2_accuracy_fit_sessions(self, limit=200):
    res = _ddb_call("session_list", None, max(1, min(1000, int(limit or 200))))
    if not res.get("success"):
        return res
    items = []
    for item in res.get("items") or res.get("rows") or res.get("sessions") or []:
        if not isinstance(item, dict):
            continue
        sid = item.get("id")
        try:
            sid_i = int(sid)
        except Exception:
            continue
        snap = _ddb_call("query_range_snapshots", {"session_id": sid_i}, 1, 0, False)
        snap_total = int((snap or {}).get("total") or 0) if (snap or {}).get("success") else 0
        first = ((snap or {}).get("items") or [{}])[0] if snap_total else {}
        true_count = 0
        if snap_total:
            # 只做轻量估计: 当前库会话通常同一真值; 真实可拟合数量在 fit 时精确计算.
            if _i2_accuracy_true_mm(first) is not None:
                true_count = snap_total
        # 智能分类 + 用户标 (含 must_pass / blind_zone_mm)
        scene = _i2_validation_scene(item)
        final_label = _i2_validation_label_for_session(sid_i, scene) if sid_i else {}
        # 直接读 user_label 拿 must_pass / blind_zone_mm
        ulab = (_ddb_call("session_user_label_get", sid_i) or {}).get("label") or {}
        items.append({
            "id": sid,
            "project_name": item.get("project_name"),
            "note": item.get("note"),
            "started_at": item.get("started_at"),
            "ended_at": item.get("ended_at"),
            "count": int(item.get("count") or 0),
            "snapshot_count": snap_total,
            "true_count_hint": true_count,
            "scene": scene,
            "label": final_label,
            "category": (final_label or {}).get("category") or "unknown",
            "trial_mode": (final_label or {}).get("trial_mode") or "auto",
            "target_mm": (final_label or {}).get("target_mm"),
            "must_pass": int(ulab.get("must_pass") or 0),
            "blind_zone_mm": int(ulab.get("blind_zone_mm") or 0),
        })
    return {"success": True, "items": items}


def i2_accuracy_fit_run(self, session_ids=None, manual_true=None, true_unit="mm",
                        limit_per_session=0, train_ratio=0.8, seed=20260521,
                        filter_mode=0, ridge=1e-6, baseline="dll_uncal",
                        group_mode="stage", min_group_train=6, target_mm=500.0,
                        selected_features=None, model_preset="poly3_stage",
                        physical_point="pickoff", extra_distance_sessions=None,
                        slipway_offset=0.0, max_correction_mm=0.0, pulse_penalty=1.0):
    if run_i2_wave_replay_dll is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "i2 replay dll unavailable"}
    if not session_ids and not _i2_accuracy_extra_distance_specs(extra_distance_sessions):
        return {"success": False, "error": "请选择至少一个会话或单点标注会话"}
    baseline = str(baseline or "dll_uncal").strip().lower()
    physical_point = _i2_accuracy_point_mode(physical_point)
    if baseline not in I2_ACCURACY_BASELINES:
        baseline = "dll_uncal"
    group_mode = str(group_mode or "global").strip().lower()
    if group_mode not in I2_ACCURACY_FIT_GROUP_MODES:
        group_mode = "global"
    try:
        req_limit_per_session = int(limit_per_session or 0)
    except Exception:
        req_limit_per_session = 0
    limit_all_sessions = req_limit_per_session <= 0
    limit_per_session = 0 if limit_all_sessions else max(1, min(100000, req_limit_per_session))
    try:
        train_ratio = max(0.2, min(1.0, float(train_ratio or 0.8)))
    except Exception:
        train_ratio = 0.8
    try:
        min_group_train = max(2, min(50, int(min_group_train or 6)))
    except Exception:
        min_group_train = 6
    try:
        target_mm = max(1.0, float(target_mm or 500.0))
    except Exception:
        target_mm = 500.0
    try:
        max_correction_mm = max(0.0, float(max_correction_mm or 0.0))
    except Exception:
        max_correction_mm = 0.0
    try:
        pulse_penalty = max(1.0, min(200.0, float(pulse_penalty or 1.0)))
    except Exception:
        pulse_penalty = 1.0
    filter_mode = _i2_validation_filter_mode(filter_mode)

    try:
        src_rows, session_loads = _i2_accuracy_load_snapshot_rows(session_ids, limit_per_session, True)
        extra_rows, extra_loads = _i2_accuracy_load_extra_distance_rows(extra_distance_sessions, limit_per_session, True)
        src_rows.extend(extra_rows)
        session_loads.extend(extra_loads)
    except Exception as exc:
        return {"success": False, "error": str(exc)}

    records = []
    skipped_no_truth = 0
    skipped_replay = 0
    skipped_no_baseline = 0
    sample_replay = None
    try:
        slipway_offset = float(slipway_offset or 0.0)
    except Exception:
        slipway_offset = 0.0
    for row in src_rows:
        true_mm = _i2_accuracy_true_mm(row, manual_true, true_unit, slipway_offset)
        if true_mm is None:
            skipped_no_truth += 1
            continue
        inp = dict(row)
        inp["db_id"] = row.get("id")
        inp["dll_filter_mode"] = filter_mode
        dll = run_i2_wave_replay_dll(inp)
        if not dll or not dll.get("success"):
            skipped_replay += 1
            continue
        if sample_replay is None:
            sample_replay = {k: v for k, v in dll.items() if k not in ("dll_trace_text", "output")}
        out = dict(dll.get("output") or {})
        base_mm = _i2_accuracy_baseline_mm(row, out, baseline)
        if base_mm is None or float(base_mm) <= 0:
            skipped_no_baseline += 1
            continue
        firmware_mm = _i2_accuracy_firmware_mm(row, out)
        features = _i2_accuracy_row_features(row, out, base_mm, physical_point)
        raw_error = float(base_mm) - float(true_mm)
        group_key = _i2_accuracy_group_key(row, true_mm, group_mode, base_mm, features)
        target_key = _i2_accuracy_target_key(row, true_mm)
        target_point_key = _i2_accuracy_target_point_key(row, true_mm)
        freq_raw = _cmp_first_num(out.get("freq_raw"), row.get("freq_raw"))
        pulse_width = _cmp_first_num(out.get("pulse_width"), row.get("pulse_width"))
        front_x10 = _cmp_first_num(out.get("front_x10"), row.get("front_x10"))
        peak_index = _cmp_first_num(out.get("peak_index"), row.get("peak_pos"))
        peak_val = _cmp_first_num(out.get("peak_val"), out.get("amplitude"), row.get("peak_val"))
        noise_med = _cmp_first_num(out.get("noise_med"))
        noise_max = _cmp_first_num(out.get("noise_max"), row.get("noise_max"))
        signal_margin = _i2_signal_norm100(row, out)
        apd_vol = _cmp_first_num(row.get("apd_vol"), row.get("apd_voltage"), out.get("apd_vol"))
        ld_vol = _i2_accuracy_pick_ld(row, out)
        actual_pos_mm = _cmp_first_num(row.get("actual_pos_mm"), row.get("target_mm"), true_mm)
        rec = {
            "id": int(row.get("id")),
            "session_id": row.get("session_id"),
            "source_table": row.get("__i2_source_table") or "range_snapshots",
            "extra_distance": bool(row.get("__i2_extra_distance")),
            "true_source": "manual_extra_distance" if row.get("__i2_extra_distance") else "db_or_manual",
            "project_name": row.get("project_name"),
            "ts": row.get("ts"),
            "true_mm": round(float(true_mm), 3),
            "algo_mm": round(float(base_mm), 3),
            "base_mm": round(float(base_mm), 3),
            "baseline": baseline,
            "raw_error_mm": round(raw_error, 3),
            "raw_point": _i2_accuracy_raw_point(row, out, physical_point),
            "physical_point_mode": physical_point,
            "group_key": group_key,
            "group_label": _i2_accuracy_group_label(group_key),
            "target_key": target_key,
            "target_label": _i2_accuracy_group_label(target_key),
            "target_point_key": target_point_key,
            "target_point_label": _i2_accuracy_group_label(target_point_key),
            "target_mm": _cmp_first_num(row.get("target_mm")),
            "actual_pos_mm": actual_pos_mm,
            "reflectance": row.get("reflectance"),
            "firmware_mm": firmware_mm,
            "dll_est_mm": _cmp_first_num(out.get("wave_est_dist_mm"), out.get("distance_mm")),
            "dll_cal_mm": _cmp_first_num(out.get("wave_raw_dist_mm"), out.get("cal_dist_mm"), out.get("wave_est_dist_mm")),
            "dll_raw_mm": _cmp_first_num(out.get("wave_est_uncal_dist_mm"), out.get("wave_raw_uncal_dist_mm"), out.get("uncal_dist_mm")),
            "uncal_mm": _cmp_first_num(out.get("wave_est_uncal_dist_mm"), row.get("uncal_distance_mm")),
            "freq_raw": freq_raw,
            "fw_freq_raw": _cmp_first_num(row.get("freq_raw")),
            "freq_family": _i2_accuracy_freq_family(freq_raw),
            "pulse_width": pulse_width,
            "fw_pulse_width": _cmp_first_num(row.get("pulse_width")),
            "front_x10": front_x10,
            "fw_front_x10": _cmp_first_num(row.get("front_x10")),
            "peak_index": peak_index,
            "fw_peak_index": _cmp_first_num(row.get("peak_pos")),
            "peak_val": peak_val,
            "fw_peak_val": _cmp_first_num(row.get("peak_val")),
            "signal_norm100": signal_margin,
            "fw_signal_norm100": _cmp_first_num(row.get("signal_norm100"), row.get("peak_val")),
            "signal_margin": signal_margin,
            "noise_med": noise_med,
            "noise_max": noise_max,
            "fw_noise_max": _cmp_first_num(row.get("noise_max")),
            "z_like": _cmp_first_num(out.get("z_like")),
            "add_num_wave": _cmp_first_num(row.get("add_num_wave")),
            "stage": _cmp_first_num(row.get("stage")),
            "apd_vol": apd_vol,
            "ld_vol": ld_vol,
            "final_gate": bool(out.get("final_gate")),
            "reject_reason": out.get("reject_reason"),
            "features": features,
        }
        _i2_accuracy_record_common_errors(rec, true_mm, firmware_mm, base_mm)
        records.append(rec)

    if len(records) < 2:
        return {
            "success": False,
            "error": f"可拟合样本不足: {len(records)}; no_truth={skipped_no_truth}, replay_fail={skipped_replay}",
            "loaded": len(src_rows),
            "session_loads": session_loads,
            "skipped_no_truth": skipped_no_truth,
            "skipped_replay": skipped_replay,
            "skipped_no_baseline": skipped_no_baseline,
        }

    # delta_anchor: 计算每 stage 的 10m 锚点 (freq_k / pulse_100), 注入到 rec["features"]
    # 锚点 = stage 中真距最接近 10000mm 的若干 record 的均值; 不分 train/test (锚点是物理参数)
    anchor_by_stage = {}
    stage_recs = {}
    for rec in records:
        st = rec.get("stage")
        try:
            st = int(st) if st is not None else 0
        except Exception:
            st = 0
        stage_recs.setdefault(st, []).append(rec)
    for st, recs in stage_recs.items():
        if not recs:
            continue
        # 优先选 |true_mm - 10000| 最小的若干 (最多 8 条) 求均值
        sorted_by_dist = sorted(recs, key=lambda r: abs(float(r.get("true_mm") or 0) - 10000.0))
        # 如果最近的样本距离 10m 都太远 (>50m), 锚点退化为整段中位数
        nearest = sorted_by_dist[0]
        nearest_d = abs(float(nearest.get("true_mm") or 0) - 10000.0)
        if nearest_d > 50000.0:
            # fallback: 用整段 freq_k/pulse_100 中位数
            freq_list = sorted(float((r.get("features") or {}).get("freq_k") or 0) for r in recs)
            pulse_list = sorted(float((r.get("features") or {}).get("pulse_100") or 0) for r in recs)
            anchor_by_stage[st] = {
                "freq_k": freq_list[len(freq_list) // 2],
                "pulse_100": pulse_list[len(pulse_list) // 2],
                "source": "median_fallback",
                "anchor_count": len(recs),
                "nearest_true_mm": float(nearest.get("true_mm") or 0),
            }
        else:
            picks = sorted_by_dist[:min(8, len(sorted_by_dist))]
            avg_freq = sum(float((r.get("features") or {}).get("freq_k") or 0) for r in picks) / len(picks)
            avg_pulse = sum(float((r.get("features") or {}).get("pulse_100") or 0) for r in picks) / len(picks)
            anchor_by_stage[st] = {
                "freq_k": avg_freq,
                "pulse_100": avg_pulse,
                "source": "near_10m",
                "anchor_count": len(picks),
                "nearest_true_mm": float(nearest.get("true_mm") or 0),
            }
    # 注入 dfreq_k / dpulse_100 到每个 rec.features
    for rec in records:
        st = rec.get("stage")
        try:
            st = int(st) if st is not None else 0
        except Exception:
            st = 0
        anchor = anchor_by_stage.get(st) or {}
        f = rec.get("features") or {}
        f["dfreq_k"] = float(f.get("freq_k") or 0) - float(anchor.get("freq_k") or 0)
        f["dpulse_100"] = float(f.get("pulse_100") or 0) - float(anchor.get("pulse_100") or 0)
        f["anchor_freq_k_10m"] = float(anchor.get("freq_k") or 0)
        f["anchor_pulse_100_10m"] = float(anchor.get("pulse_100") or 0)

    selected_spec = _i2_accuracy_selected_model_spec(model_preset, selected_features)
    feature_names = list(selected_spec.get("feature_names") or I2_ANALYSIS_FEATURE_NAMES)
    min_model_train = max(int(min_group_train or 0), 2 if selected_spec.get("family") == "nn" else len(feature_names))
    x_rows = {}
    y_vals = {}
    for rec in records:
        x_rows[rec["id"]] = _i2_accuracy_make_x(rec, feature_names)
        y_vals[rec["id"]] = float(rec["true_mm"]) - float(rec["base_mm"])

    group_order = []
    group_all = {}
    for idx, rec in enumerate(records):
        g = rec["group_key"]
        if g not in group_all:
            group_order.append(g)
        group_all.setdefault(g, []).append((idx, rec))

    rng = random.Random(int(seed or 20260521))
    train_set = set()
    group_train = {}
    for g in group_order:
        items = list(group_all.get(g) or [])
        rng.shuffle(items)
        if len(items) >= 6 and train_ratio < 1.0:
            train_n = max(2, min(len(items) - 1, int(round(len(items) * train_ratio))))
        else:
            train_n = len(items)
        picked = items[:train_n]
        group_train[g] = picked
        train_set.update(idx for idx, _ in picked)

    base_formula = _i2_accuracy_apply_base_formula(records, train_set, baseline, ridge, physical_point)
    if base_formula.get("applied"):
        group_order = []
        group_all = {}
        group_train = {}
        for idx, rec in enumerate(records):
            features = _i2_accuracy_row_features(rec, rec, rec.get("base_mm"), physical_point)
            rec["group_key"] = _i2_accuracy_group_key(rec, rec.get("true_mm"), group_mode, rec.get("base_mm"), features)
            rec["group_label"] = _i2_accuracy_group_label(rec.get("group_key"))
            g = rec["group_key"]
            if g not in group_all:
                group_order.append(g)
            group_all.setdefault(g, []).append((idx, rec))
        for g in group_order:
            group_train[g] = [(idx, rec) for idx, rec in group_all.get(g, []) if idx in train_set]

    if selected_spec.get("grouped"):
        runtime_group_mode = group_mode
        runtime_group_order = list(group_order)
        runtime_group_all = dict(group_all)
        runtime_group_train = dict(group_train)
    else:
        runtime_group_mode = "global"
        runtime_group_order = ["all"]
        runtime_group_all = {"all": [(idx, rec) for idx, rec in enumerate(records)]}
        runtime_group_train = {"all": [(idx, rec) for idx, rec in enumerate(records) if idx in train_set]}

    group_models, runtime_groups, global_model = _i2_accuracy_build_runtime_groups(
        records,
        runtime_group_order,
        runtime_group_all,
        runtime_group_train,
        train_set,
        selected_spec,
        ridge,
        min_model_train,
        seed,
        target_mm,
        0.0,
        pulse_penalty,
    )

    for idx, rec in enumerate(records):
        group_key = rec.get("group_key") if selected_spec.get("grouped") else "all"
        model_info = group_models.get(group_key) or {"model": global_model, "source": "global_fallback"}
        correction = _i2_accuracy_predict_runtime_model(model_info.get("model"), rec)
        fitted = float(rec.get("base_mm") or 0.0) + correction
        rec["fit_correction_mm"] = round(correction, 3)
        rec["fit_mm"] = round(fitted, 3)
        rec["fit_error_mm"] = round(fitted - float(rec.get("true_mm") or 0.0), 3)
        rec["split"] = "train" if idx in train_set else "test"
        rec["model_source"] = model_info.get("source")

    global_terms = _i2_accuracy_runtime_terms(global_model, selected_spec)
    analysis_groups = []
    for g in runtime_group_order:
        rows = [rec for _, rec in runtime_group_all.get(g, [])]
        g_train = [rec for _, rec in runtime_group_train.get(g, [])]
        g_test = [rec for rec in rows if rec not in g_train]
        model = group_models.get(g) or {"model": global_model}
        raw_m = _i2_accuracy_metrics(rows, "raw_error_mm")
        fit_m = _i2_accuracy_metrics(rows, "fit_error_mm")
        analysis_groups.append({
            "key": g,
            "label": _i2_accuracy_group_label(g),
            "source": model.get("source"),
            "count": len(rows),
            "train_count": len(g_train),
            "test_count": len(g_test),
            "min_model_train": min_model_train,
            "raw": raw_m,
            "fit": fit_m,
            "improve_mae": _i2_accuracy_metric_delta(raw_m, fit_m),
            "formula_text": _i2_accuracy_runtime_formula_text(model.get("model"), selected_spec),
            "terms": _i2_accuracy_runtime_terms(model.get("model"), selected_spec),
        })
    formula_groups = [
        {
            "key": g.get("key"),
            "label": g.get("label"),
            "source": g.get("source"),
            "count": g.get("count"),
            "train_count": g.get("train_count"),
            "test_count": g.get("test_count"),
            "min_model_train": g.get("min_model_train"),
            "formula_text": g.get("formula_text"),
            "terms": g.get("terms"),
        }
        for g in analysis_groups
    ]
    feature_analysis = {
        "target": "residual_mm = true_mm - baseline_mm",
        "by_stage": _i2_accuracy_feature_analysis(records, feature_names, lambda r: _i2_accuracy_stage_key(r.get("stage"))),
        "by_group": _i2_accuracy_feature_analysis(records, feature_names, lambda r: r.get("group_key") or "all"),
    }
    model_candidates = _i2_accuracy_build_candidate_models(
        records, group_order, group_all, group_train, train_set,
        feature_names, ridge, min_model_train,
    )
    target_comp = _i2_accuracy_build_generic_compensation(
        records, train_set, ridge, min_group_train, baseline, target_mm,
        selected_spec, runtime_group_order, runtime_group_all, runtime_group_train, runtime_group_mode,
        max_correction_mm,
        pulse_penalty,
    )
    target_groups = target_comp.get("groups") or []
    for idx, rec in enumerate(records):
        rec["fit_correction_mm"] = rec.get("target_comp_correction_mm")
        rec["fit_mm"] = rec.get("target_comp_mm")
        rec["fit_error_mm"] = rec.get("target_comp_error_mm")
        if selected_spec.get("exportable"):
            export_group_key = rec.get("group_key") if runtime_group_mode != "stage" else f"S{_i2_accuracy_stage_int(rec)}"
            export_group = {str(g.get("key") or ""): g for g in target_groups}.get(str(export_group_key)) or {}
            rec["model_source"] = export_group.get("source") or rec.get("model_source")
            rec["group_key"] = export_group_key
            rec["group_label"] = _i2_accuracy_group_label(rec.get("group_key"))
        rec["split"] = "train" if idx in train_set else "test"
    train_rows = [r for i, r in enumerate(records) if i in train_set]
    test_rows = [r for i, r in enumerate(records) if i not in train_set]
    formula = {
        "target": target_comp.get("target"),
        "prediction": target_comp.get("prediction"),
        "correction_template": target_comp.get("model_family") == "nn_mlp"
            and ("correction_mm = MLP(" + ", ".join(target_comp.get("runtime_base_features") or []) + ")")
            or ("correction_mm = " + (target_comp.get("model_family") or "model") + "(" + ", ".join(target_comp.get("runtime_base_features") or []) + ")"),
        "model_key": target_comp.get("model_key"),
        "model_family": target_comp.get("model_family"),
        "term_count": target_comp.get("term_count"),
        "baseline": baseline,
        "baseline_label": _i2_accuracy_baseline_label(baseline),
        "base_formula": base_formula,
        "group_mode": target_comp.get("runtime_group_mode") or ("stage" if selected_spec.get("exportable") else ("custom" if selected_spec.get("grouped") else "global")),
        "feature_order": target_comp.get("runtime_features"),
        "feature_scales": target_comp.get("feature_scales"),
        "pulse_penalty": pulse_penalty,
        "global_formula_text": _i2_accuracy_runtime_formula_text(global_model, selected_spec),
        "global_terms": global_terms,
        "groups": target_groups,
        "analysis_groups": formula_groups,
    }
    sync_check = _i2_accuracy_build_sync_check(records, sample_replay, filter_mode, baseline)
    firmware_export = _i2_accuracy_build_firmware_export(formula, target_groups, model_candidates, baseline)
    firmware_export, target_comp, sync_contract = _i2_accuracy_annotate_sync(firmware_export, target_comp)
    firmware_exportable = bool((firmware_export or {}).get("c_block"))
    report = _i2_accuracy_build_report(records, target_groups)
    display_records_full = sorted(
        records,
        key=lambda r: abs(_cmp_num(r.get("fit_error_mm")) or 0.0),
        reverse=True,
    )[:1000]
    display_records = []
    for rec in display_records_full:
        item = dict(rec)
        item.pop("features", None)
        display_records.append(item)
    plot_records = []
    for rec in records:
        item = dict(rec)
        item.pop("features", None)
        plot_records.append(item)
    warnings = []
    if len(train_rows) < len(feature_names) * 3:
        warnings.append(
            f"样本偏少: train={len(train_rows)}, feature={len(feature_names)}; 当前结果只能看趋势, 不能当最终校准系数"
        )
    if not test_rows:
        warnings.append("没有独立测试集; 请把训练比例调到 0.7~0.8 或增加样本")
    if any(g.get("source") == "global_fallback" for g in target_groups):
        warnings.append(f"部分stage目标补偿样本少于 {max(min_group_train, len(feature_names))}, 已回退全局目标补偿")
    if not firmware_exportable:
        warnings.append("当前结果按所选特征拟合，仅分析/验证；可同步C的组合为 dll_uncal/dll_raw + stage/stage_freq/细频率分段 + linear/poly2/poly3/inverse/exp/nn_mlp_stage(freq,pulse)")
    if any((item or {}).get("limited") for item in session_loads):
        warnings.append(f"部分会话记录超过每会话上限 {limit_per_session}, 本次只使用已加载记录")
    workflow = [
        {
            "step": "数据加载",
            "status": "done",
            "input": f"sessions={','.join(str(v) for v in session_ids or [])}; 每会话={'全部' if limit_all_sessions else limit_per_session}",
            "output": f"loaded={len(src_rows)}, total={sum(int((item or {}).get('total') or 0) for item in session_loads)}, used={len(records)}",
            "evidence": session_loads,
        },
        {
            "step": "波形回放",
            "status": "done",
            "input": "range_snapshots.wave_b64",
            "output": f"replay_ok={len(records)}, replay_fail={skipped_replay}",
            "evidence": sync_check.get("sample_replay"),
        },
        {
            "step": "基础公式校准",
            "status": "done" if base_formula.get("applied") else "reference",
            "input": f"raw_point = {_i2_accuracy_point_mode_label(physical_point)}; K=2143.447740mm/point由S2滑台近点+#128远点1256m确认",
            "output": base_formula.get("formula") or "use current baseline",
            "evidence": base_formula,
        },
        {
            "step": "算法同步",
            "status": "backend_checked",
            "input": "DLL wrapper + shared C core",
            "output": sync_check.get("input_contract"),
            "evidence": sync_check.get("algo"),
        },
        {
            "step": "分阶段建模",
            "status": "done",
            "input": f"runtime_group={formula.get('group_mode')}, baseline={baseline}, model={selected_spec.get('preset_key')}; residual=true_mm-DLL物理对齐base",
            "output": f"target_comp_models={len(target_groups)}, train={len(train_rows)}, test={len(test_rows)}, features={','.join(selected_spec.get('base_features') or [])}",
            "evidence": [{"label": g.get("label"), "count": g.get("count"), "source": g.get("source")} for g in target_groups],
        },
        {
            "step": "相关性分析",
            "status": "done",
            "input": "algorithm replay features -> residual",
            "output": "by_stage/by_group feature ranking",
            "evidence": feature_analysis.get("by_stage"),
        },
        {
            "step": "模型候选验证",
            "status": "done",
            "input": "linear/ridge/selected/poly/stage",
            "output": f"best={(model_candidates or [{}])[0].get('label', '--')}",
            "evidence": model_candidates,
        },
        {
            "step": "目标补偿导出",
            "status": sync_contract.get("state") or ("standalone_export" if firmware_exportable else "analysis_only"),
            "input": firmware_exportable and "stage compensation block for i2_tof_algo_core.c" or "analysis model only, no firmware export",
            "output": sync_contract.get("label") or firmware_export.get("c_runtime_shape"),
            "evidence": {"groups": len(firmware_export.get("groups") or []), "feature_order": firmware_export.get("feature_order"), "exportable": firmware_exportable, "sync_contract": sync_contract},
        },
    ]
    return {
        "success": True,
        "loaded": len(src_rows),
        "loaded_total": sum(int((item or {}).get("total") or 0) for item in session_loads),
        "session_loads": session_loads,
        "used": len(records),
        "records_used": len(records),
        "records_returned": len(display_records),
        "skipped_no_truth": skipped_no_truth,
        "skipped_replay": skipped_replay,
        "skipped_no_baseline": skipped_no_baseline,
        "limit_per_session": limit_per_session,
        "limit_all_sessions": limit_all_sessions,
        "filter_mode": filter_mode,
        "baseline": baseline,
        "baseline_label": _i2_accuracy_baseline_label(baseline),
        "physical_point": physical_point,
        "physical_point_label": _i2_accuracy_point_mode_label(physical_point),
        "base_formula": base_formula,
        "group_mode": formula.get("group_mode") or target_comp.get("runtime_group_mode") or runtime_group_mode,
        "analysis_group_mode": group_mode,
        "min_group_train": min_group_train,
        "min_model_train": min_model_train,
        "train_ratio": train_ratio,
        "train_count": len(train_rows),
        "test_count": len(test_rows),
        "selected_features": selected_spec.get("base_features"),
        "model_preset": selected_spec.get("preset_key"),
        "pulse_penalty": pulse_penalty,
        "model_exportable": firmware_exportable,
        "sync_state": sync_contract.get("state"),
        "sync_label": sync_contract.get("label"),
        "publishable": bool(sync_contract.get("publishable")),
        "sync_contract": sync_contract,
        "warnings": warnings,
        "workflow": workflow,
        "sync_check": sync_check,
        "feature_analysis": feature_analysis,
        "model_candidates": model_candidates,
        "firmware_export": firmware_export,
        "target_compensation": target_comp,
        "feature_names": feature_names,
        "model_terms": global_terms,
        "groups": target_groups,
        "analysis_groups": analysis_groups,
        "formula": formula,
        "accuracy_report": report,
        "pipeline_summary": _i2_accuracy_build_pipeline_summary(records, train_rows, test_rows, base_formula, formula, target_comp, firmware_export, physical_point),
        "metrics": {
            "all_raw": _i2_accuracy_metrics(records, "raw_error_mm"),
            "all_fit": _i2_accuracy_metrics(records, "fit_error_mm"),
            "train_raw": _i2_accuracy_metrics(train_rows, "raw_error_mm"),
            "train_fit": _i2_accuracy_metrics(train_rows, "fit_error_mm"),
            "test_raw": _i2_accuracy_metrics(test_rows, "raw_error_mm"),
            "test_fit": _i2_accuracy_metrics(test_rows, "fit_error_mm"),
        },
        **_i2_validation_algo_meta(filter_mode),
        "records": display_records,
        "plot_records": plot_records,
    }


def i2_accuracy_fit_detail(self, snapshot_id, manual_true=None, true_unit="mm", filter_mode=0, source_table="range_snapshots"):
    if run_i2_wave_replay_dll is None:
        return {"success": False, "error": _ALGO_DLL_IMPORT_ERROR or "i2 replay dll unavailable"}
    source_table = _i2_accuracy_source_table(source_table)
    if source_table == "debug_measures":
        row_r = _ddb_call("get_measure", int(snapshot_id), True)
    else:
        row_r = _ddb_call("get_range_snapshot", int(snapshot_id), True)
    if not row_r.get("success"):
        return row_r
    row = dict(row_r.get("item") or row_r.get("row") or {})
    row["__i2_source_table"] = source_table
    if not row.get("wave_b64"):
        return {"success": False, "error": "记录没有 wave_b64"}
    true_mm = _i2_accuracy_true_mm(row, manual_true, true_unit)
    inp = dict(row)
    inp["db_id"] = row.get("id")
    inp["dll_filter_mode"] = _i2_validation_filter_mode(filter_mode)
    dll = run_i2_wave_replay_dll(inp)
    wave = _wave_b64_to_u16_list(row.get("wave_b64"), row.get("freq_raw"), row.get("add_num_wave"))[:1600]
    out = dict((dll or {}).get("output") or {})
    return {
        "success": bool(dll and dll.get("success")),
        "error": None if dll and dll.get("success") else ((dll or {}).get("reason") or "replay failed"),
        "item": {
            "id": row.get("id"),
            "session_id": row.get("session_id"),
            "project_name": row.get("project_name"),
            "true_mm": true_mm,
            "firmware_mm": _cmp_norm_i2_mm(row.get("distance_mm")),
            "freq_raw": row.get("freq_raw"),
            "add_num_wave": row.get("add_num_wave"),
            "pulse_width": row.get("pulse_width"),
            "peak_pos": row.get("peak_pos"),
            "peak_val": row.get("peak_val"),
            "noise_max": row.get("noise_max"),
        },
        "output": out,
        "wave": [max(0, min(65535, int(v))) for v in wave],
        "dll": {k: v for k, v in (dll or {}).items() if k not in ("dll_trace_text", "output")},
    }


def _i2_accuracy_params(params):
    data = params if isinstance(params, dict) else {}
    selected_features = data.get("selected_features", data.get("selectedFeatures"))
    if not isinstance(selected_features, list):
        selected_features = []
    model_preset = str(data.get("model_preset", data.get("modelPreset", "")) or "").strip()
    if not model_preset:
        model_preset = "poly3_stage"
    return {
        "session_ids": data.get("session_ids") or data.get("sessionIds") or data.get("sessions") or [],
        "validation_session_ids": data.get("validation_session_ids") or data.get("validationSessionIds") or data.get("validation_sessions") or data.get("validationSessions") or [],
        "manual_true": data.get("manual_true", data.get("manualTrue")),
        "true_unit": data.get("true_unit") or data.get("trueUnit") or "mm",
        "limit_per_session": data.get("limit_per_session", data.get("limitPerSession", 0)),
        "train_ratio": data.get("train_ratio", data.get("trainRatio", 0.8)),
        "seed": data.get("seed", 20260521),
        "filter_mode": data.get("filter_mode", data.get("filterMode", 0)),
        "ridge": data.get("ridge", 1e-6),
        "baseline": data.get("baseline", "dll_uncal"),
        "group_mode": data.get("group_mode", data.get("groupMode", "stage")),
        "min_group_train": data.get("min_group_train", data.get("minGroupTrain", 6)),
        "target_mm": data.get("target_mm", data.get("targetMm", 500)),
        "selected_features": selected_features,
        "model_preset": model_preset,
        "physical_point": _i2_accuracy_point_mode(data.get("physical_point", data.get("physicalPoint", "pickoff"))),
        "extra_distance_sessions": _i2_accuracy_extra_distance_specs(data.get("extra_distance_sessions", data.get("extraDistanceSessions", data.get("extra_sessions", data.get("extraSessions"))))),
        "slipway_offset": float(_cmp_first_num(data.get("slipway_offset"), data.get("slipwayOffset")) or 0.0),
        "max_correction_mm": float(_cmp_first_num(data.get("max_correction_mm"), data.get("maxCorrectionMm")) or 0.0),
        "pulse_penalty": float(_cmp_first_num(data.get("pulse_penalty"), data.get("pulsePenalty")) or 1.0),
    }


def _i2_accuracy_target_mm(params):
    data = params if isinstance(params, dict) else {}
    try:
        value = float(data.get("target_mm", data.get("targetMm", 500)))
    except Exception:
        value = 500.0
    return value if value > 0 else 500.0


def _i2_accuracy_metric_num(metrics, key, default=0.0):
    try:
        value = (metrics or {}).get(key)
        if value is None:
            return default
        return float(value)
    except Exception:
        return default


def _i2_accuracy_workflow_summary(result, target_mm=500.0):
    result = result or {}
    metrics = result.get("metrics") or {}
    test_fit = metrics.get("test_fit") or {}
    all_fit = metrics.get("all_fit") or {}
    external_fit = metrics.get("external_fit") or {}
    test_count = int(_i2_accuracy_metric_num(test_fit, "count", 0))
    all_count = int(_i2_accuracy_metric_num(all_fit, "count", 0))
    external_count = int(_i2_accuracy_metric_num(external_fit, "count", 0))
    test_max = _i2_accuracy_metric_num(test_fit, "max_abs", 1e18)
    all_max = _i2_accuracy_metric_num(all_fit, "max_abs", 1e18)
    external_max = _i2_accuracy_metric_num(external_fit, "max_abs", 1e18)
    test_p95 = _i2_accuracy_metric_num(test_fit, "p95", 1e18)
    all_p95 = _i2_accuracy_metric_num(all_fit, "p95", 1e18)
    external_p95 = _i2_accuracy_metric_num(external_fit, "p95", 1e18)
    return {
        "success": bool(result.get("success")),
        "error": result.get("error"),
        "baseline": result.get("baseline"),
        "baseline_label": result.get("baseline_label"),
        "group_mode": result.get("group_mode"),
        "model_preset": result.get("model_preset"),
        "pulse_penalty": result.get("pulse_penalty"),
        "model_exportable": bool(result.get("model_exportable")),
        "recommended_model": ((result.get("firmware_export") or {}).get("recommended_model")),
        "used": result.get("used") or result.get("records_used"),
        "train_count": result.get("train_count"),
        "test_count": result.get("test_count"),
        "target_mm": target_mm,
        "all_fit": all_fit,
        "test_fit": test_fit,
        "external_fit": external_fit,
        "strict_pass_test": test_count > 0 and test_max <= target_mm,
        "strict_pass_all": all_count > 0 and all_max <= target_mm,
        "strict_pass_external": external_count == 0 or external_max <= target_mm,
        "p95_pass_test": test_count > 0 and test_p95 <= target_mm,
        "p95_pass_all": all_count > 0 and all_p95 <= target_mm,
        "p95_pass_external": external_count == 0 or external_p95 <= target_mm,
        "over_target_test": max(0.0, round(test_max - target_mm, 3)) if test_count else None,
        "over_target_all": max(0.0, round(all_max - target_mm, 3)) if all_count else None,
        "over_target_external": max(0.0, round(external_max - target_mm, 3)) if external_count else None,
        "best_candidate": ((result.get("model_candidates") or [{}])[0]).get("key"),
        "warnings": result.get("warnings") or [],
    }


def _i2_accuracy_auto_rank(summary):
    summary = summary or {}
    test = summary.get("test_fit") or {}
    all_fit = summary.get("all_fit") or {}
    if not summary.get("success"):
        return (9, 1e18, 1e18, 1e18, 1e18)
    all_strict_penalty = 0 if summary.get("strict_pass_all") else 1
    test_strict_penalty = 0 if summary.get("strict_pass_test") else 1
    external_strict_penalty = 0 if summary.get("strict_pass_external") else 1
    export_penalty = 0 if summary.get("model_exportable") else 1
    external_fit = summary.get("external_fit") or {}
    external_count = int(_i2_accuracy_metric_num(external_fit, "count", 0))
    if external_count > 0:
        return (
            external_strict_penalty,
            export_penalty,
            _i2_accuracy_metric_num(external_fit, "max_abs", 1e18),
            -_i2_accuracy_metric_pct_for_target(external_fit, summary.get("target_mm") or 500.0),
            _i2_accuracy_metric_num(external_fit, "p95", 1e18),
            _i2_accuracy_metric_num(external_fit, "mae", 1e18),
            all_strict_penalty,
            test_strict_penalty,
            _i2_accuracy_metric_num(all_fit, "max_abs", 1e18),
            _i2_accuracy_metric_num(test, "max_abs", 1e18),
        )
    return (
        external_strict_penalty,
        all_strict_penalty,
        test_strict_penalty,
        export_penalty,
        _i2_accuracy_metric_num(external_fit, "max_abs", 0.0),
        _i2_accuracy_metric_num(all_fit, "max_abs", 1e18),
        -_i2_accuracy_metric_pct_for_target(all_fit, summary.get("target_mm") or 500.0),
        _i2_accuracy_metric_num(test, "max_abs", 1e18),
        _i2_accuracy_metric_num(all_fit, "p95", 1e18),
        _i2_accuracy_metric_num(test, "p95", 1e18),
        _i2_accuracy_metric_num(all_fit, "mae", 1e18),
    )


def _i2_accuracy_metric_pct_for_target(metrics, target_mm):
    try:
        target = float(target_mm or 500.0)
    except Exception:
        target = 500.0
    if target <= 30.0:
        return _i2_accuracy_metric_num(metrics, "le30_pct", 0.0)
    if target <= 50.0:
        return _i2_accuracy_metric_num(metrics, "le50_pct", 0.0)
    if target <= 100.0:
        return _i2_accuracy_metric_num(metrics, "le100_pct", 0.0)
    if target <= 200.0:
        return _i2_accuracy_metric_num(metrics, "le200_pct", 0.0)
    if target <= 300.0:
        return _i2_accuracy_metric_num(metrics, "le300_pct", 0.0)
    return _i2_accuracy_metric_num(metrics, "le500_pct", 0.0)


def _i2_accuracy_api_contract(name):
    return {
        "name": name,
        "input": {
            "session_ids": "number[]; required",
            "validation_session_ids": "optional number[]; external validation sessions; not used for training",
            "manual_true": "optional true distance override",
            "true_unit": "mm|m",
            "limit_per_session": "0 means all snapshots in each session",
            "train_ratio": "0.2..1.0",
            "filter_mode": "0..3 DLL replay filter mode",
            "ridge": "ridge regularization",
            "pulse_penalty": ">=1; extra ridge multiplier for pulse/pulse^2/freq*pulse terms",
            "baseline": "dll_uncal|dll_raw|dll_est|firmware|point_linear|stage_point_linear",
            "group_mode": "stage recommended; also stage_freq/stage_freq_1k/stage_freq_500/global/stage_target_point/etc",
            "min_group_train": "minimum samples before using group-specific model",
            "target_mm": "absolute error target for strict pass and compensation clamps",
        },
        "output": {
            "workflow": "closed-loop step log",
            "sync_check": "DLL/shared-core evidence and field delta summary",
            "sync_contract": "analysis_only|standalone_export|synced_to_core publication contract; Python-only is never final",
            "feature_analysis": "per-stage/per-group feature correlation to residual",
            "model_candidates": "linear/ridge/selected/stage model comparison",
            "formula": "active formula and coefficients",
            "target_compensation": "stage-only target residual compensation using runtime-safe features",
            "firmware_export": "i2_tof_algo_core.c marker-block export",
            "accuracy_report": "grouped regression metrics",
            "records": "worst samples sorted by abs fitted error",
        },
    }


def i2_accuracy_auto_workflow_run(self, params=None):
    """Run several firmware-usable fit modes and choose the strict-target best."""
    data = params if isinstance(params, dict) else {}
    target_mm = _i2_accuracy_target_mm(data)
    p = _i2_accuracy_params(data)
    firmware_best = _i2_accuracy_bool(
        data.get("firmware_best", data.get("firmwareBest", data.get("sync_exportable_only", data.get("syncExportableOnly")))),
        False,
    )
    fast_best = _i2_accuracy_bool(data.get("fast_best", data.get("fastBest")), firmware_best)

    def _list_param(value, default_values):
        if value in (None, ""):
            return list(default_values or [])
        if isinstance(value, str):
            return [item.strip() for item in value.replace("；", ",").replace(";", ",").split(",") if item.strip()]
        if isinstance(value, (list, tuple)):
            return list(value)
        return list(default_values or [])

    firmware_fast_modes = ["stage", "stage_freq_2k", "stage_freq_1k"]
    firmware_full_modes = ["stage", "stage_freq", "stage_freq_2k", "stage_freq_1k", "stage_freq_500"]
    firmware_fast_presets = ["linear_stage", "poly2_stage", "poly3_stage", "inverse_stage", "exp_stage"]
    firmware_full_presets = ["linear_stage", "poly2_stage", "poly3_stage", "inverse_stage", "exp_stage", "nn_mlp_stage"]
    default_modes = (firmware_fast_modes if fast_best else firmware_full_modes) if firmware_best else [
        "stage_base_distance",
        "stage_freq_base_distance",
        "stage",
        "stage_freq",
        "stage_freq_2k",
        "stage_freq_1k",
        "stage_freq_500",
        "stage_acc",
        "stage_signal",
        "stage_freq_signal",
        "global",
    ]
    default_baselines = ["dll_uncal"] if firmware_best else [p["baseline"] or "dll_uncal", "stage_point_linear", "point_linear"]
    default_model_presets = (
        (firmware_fast_presets if fast_best else firmware_full_presets)
        if firmware_best else [p["model_preset"] or "poly3_stage"]
    )
    modes = _list_param(data.get("group_modes", data.get("groupModes")), default_modes)
    baselines = _list_param(data.get("baselines"), default_baselines)
    model_presets = _list_param(
        data.get("model_presets", data.get("modelPresets", data.get("presets"))),
        default_model_presets,
    )
    ridges = _list_param(
        data.get("ridges", data.get("ridge_values", data.get("ridgeValues"))),
        [p["ridge"], 1e-6, 0.001, 0.1] if not firmware_best else ([p["ridge"]] if fast_best else [p["ridge"], 1e-6, 0.001, 0.01]),
    )
    allowed_modes = set(I2_ACCURACY_FIT_GROUP_MODES)
    allowed_baselines = set(I2_ACCURACY_BASELINES)
    allowed_presets = set(I2_MODEL_PRESET_DEFS.keys())
    modes = [str(m).strip() for m in modes if str(m).strip() in allowed_modes]
    baselines = [str(b).strip() for b in baselines if str(b).strip() in allowed_baselines]
    model_presets = [str(m).strip() for m in model_presets if str(m).strip() in allowed_presets]
    if firmware_best:
        modes = [m for m in modes if m in I2_ACCURACY_RUNTIME_GROUP_MODES]
        if not modes:
            modes = list(default_modes)
        baselines = ["dll_uncal"]
        firmware_allowed_presets = tuple(firmware_fast_presets if fast_best else firmware_full_presets)
        model_presets = [m for m in model_presets if m in firmware_allowed_presets]
    if not modes:
        modes = ["stage_base_distance", "stage_freq_base_distance", "stage", "stage_freq", "stage_freq_1k"]
    if not baselines:
        baselines = ["dll_uncal", "stage_point_linear", "point_linear"]
    if not model_presets:
        model_presets = list(default_model_presets)
    ridge_values = []
    for value in ridges:
        try:
            rv = float(value)
        except Exception:
            continue
        if rv < 0:
            continue
        if not any(abs(rv - old) <= 1e-12 for old in ridge_values):
            ridge_values.append(rv)
    if not ridge_values:
        ridge_values = [1e-6]

    started = time.perf_counter()
    runs = []
    best = None
    best_summary = None
    for model_preset in model_presets:
        for baseline in baselines:
            for mode in modes:
                for ridge_value in ridge_values:
                    one = dict(data)
                    one["baseline"] = baseline
                    one["group_mode"] = mode
                    one["ridge"] = ridge_value
                    one["model_preset"] = model_preset
                    if firmware_best:
                        one["selected_features"] = ["freq", "pulse"]
                    result = i2_accuracy_workflow_run(self, one)
                    summary = _i2_accuracy_workflow_summary(result, target_mm)
                    summary["ridge"] = ridge_value
                    summary["model_preset"] = (result or {}).get("model_preset") or model_preset
                    summary["model_exportable"] = bool((result or {}).get("model_exportable"))
                    summary["recommended_model"] = ((result or {}).get("firmware_export") or {}).get("recommended_model")
                    runs.append(summary)
                    if result.get("success") and (best_summary is None or _i2_accuracy_auto_rank(summary) < _i2_accuracy_auto_rank(best_summary)):
                        best = result
                        best_summary = summary

    runs.sort(key=_i2_accuracy_auto_rank)
    if not best:
        return {
            "success": False,
            "error": ((runs or [{}])[0]).get("error") or "auto workflow failed",
            "target_mm": target_mm,
            "runs": runs,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
        }

    best["auto_workflow"] = {
        "target_mm": target_mm,
        "strict_requirement": "max_abs <= target_mm means 100% samples are inside target",
        "rank_rule": "when validation sessions exist: external max/pass/p95/MAE first; otherwise all/test strict pass, C-exportability, lower max_abs/p95/MAE",
        "strict_pass_test": bool(best_summary.get("strict_pass_test")),
        "strict_pass_all": bool(best_summary.get("strict_pass_all")),
        "strict_pass_external": bool(best_summary.get("strict_pass_external")),
        "firmware_best": firmware_best,
        "model_presets": model_presets,
        "ridge_values": ridge_values,
        "best_summary": best_summary,
        "runs": runs,
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
    }
    best["api_contract"] = _i2_accuracy_api_contract("i2_accuracy_auto_workflow_run")
    workflow = list(best.get("workflow") or [])
    workflow.append({
        "step": "一键模型搜索",
        "status": "done",
        "input": f"models={','.join(model_presets)}; baselines={','.join(baselines)}; modes={','.join(modes)}; ridge={','.join('%g' % v for v in ridge_values)}; target=±{target_mm:g}mm",
        "output": (
            f"best={best_summary.get('model_preset')}/{best_summary.get('baseline')}/{best_summary.get('group_mode')}; "
            f"C={'YES' if best_summary.get('model_exportable') else 'NO'}; "
            f"strict_external={'PASS' if best_summary.get('strict_pass_external') else 'FAIL'}; "
            f"strict_test={'PASS' if best_summary.get('strict_pass_test') else 'FAIL'}; "
            f"strict_all={'PASS' if best_summary.get('strict_pass_all') else 'FAIL'}; "
            f"ridge={float(best_summary.get('ridge') or 0.0):g}; "
            f"external_max={_i2_accuracy_metric_num((best_summary.get('external_fit') or {}), 'max_abs', 0.0):.3f}mm; "
            f"all_max={_i2_accuracy_metric_num((best_summary.get('all_fit') or {}), 'max_abs', 0.0):.3f}mm; "
            f"test_max={_i2_accuracy_metric_num((best_summary.get('test_fit') or {}), 'max_abs', 0.0):.3f}mm"
        ),
        "evidence": runs[:8],
    })
    best["workflow"] = workflow
    return best


def i2_accuracy_workflow_run(self, params=None):
    """Single-argument public API for the full accuracy closed loop."""
    p = _i2_accuracy_params(params)
    target_mm = _i2_accuracy_target_mm(params)
    result = i2_accuracy_fit_run(
        self,
        session_ids=p["session_ids"],
        manual_true=p["manual_true"],
        true_unit=p["true_unit"],
        limit_per_session=p["limit_per_session"],
        train_ratio=p["train_ratio"],
        seed=p["seed"],
        filter_mode=p["filter_mode"],
        ridge=p["ridge"],
        baseline=p["baseline"],
        group_mode=p["group_mode"],
        min_group_train=p["min_group_train"],
        target_mm=p["target_mm"],
        selected_features=p["selected_features"],
        model_preset=p["model_preset"],
        physical_point=p["physical_point"],
        extra_distance_sessions=p["extra_distance_sessions"],
        slipway_offset=p.get("slipway_offset") or 0.0,
        max_correction_mm=p.get("max_correction_mm") or 0.0,
        pulse_penalty=p.get("pulse_penalty") or 1.0,
    )
    validation_ids = [int(v) for v in (p.get("validation_session_ids") or []) if str(v).strip()]
    if isinstance(result, dict) and result.get("success") and validation_ids:
        validation_result = i2_accuracy_validate_formula(self, {
            **p,
            "session_ids": validation_ids,
            "target_compensation": result.get("target_compensation"),
            "firmware_export": result.get("firmware_export"),
            "base_formula": result.get("base_formula") or ((result.get("formula") or {}).get("base_formula")),
            "target_mm": target_mm,
        })
        if validation_result.get("success"):
            result = _i2_accuracy_merge_external_validation(result, validation_result, target_mm)
        else:
            result.setdefault("warnings", []).append("外部验证失败: " + str(validation_result.get("error") or validation_result.get("reason") or "unknown"))
            result["external_validation"] = {
                "success": False,
                "session_ids": validation_ids,
                "error": validation_result.get("error") or validation_result.get("reason"),
            }
    if isinstance(result, dict):
        result["api_contract"] = _i2_accuracy_api_contract("i2_accuracy_workflow_run")
    return result


def i2_accuracy_formula_export(self, params=None):
    """Public API for formula export preview after running the same workflow."""
    result = i2_accuracy_workflow_run(self, params)
    if not isinstance(result, dict) or not result.get("success"):
        return result
    firmware_export = result.get("firmware_export")
    target_compensation = result.get("target_compensation")
    firmware_export, target_compensation, sync_contract = _i2_accuracy_annotate_sync(firmware_export, target_compensation)
    return {
        "success": True,
        "api_contract": _i2_accuracy_api_contract("i2_accuracy_formula_export"),
        "used": result.get("used"),
        "loaded": result.get("loaded"),
        "baseline": result.get("baseline"),
        "group_mode": result.get("group_mode"),
        "metrics": result.get("metrics"),
        "model_candidates": result.get("model_candidates"),
        "formula": result.get("formula"),
        "target_compensation": target_compensation,
        "firmware_export": firmware_export,
        "sync_state": sync_contract.get("state"),
        "sync_label": sync_contract.get("label"),
        "publishable": bool(sync_contract.get("publishable")),
        "sync_contract": sync_contract,
        "warnings": result.get("warnings") or [],
        "verified_level": (result.get("sync_check") or {}).get("verified_level"),
    }


def i2_accuracy_validate_formula(self, params=None):
    """Apply an existing fitted target compensation to selected sessions without retraining."""
    data = params if isinstance(params, dict) else {}
    p = _i2_accuracy_params(data)
    target_mm = _i2_accuracy_target_mm(data)
    target_comp = data.get("target_compensation") or data.get("targetCompensation") or {}
    firmware_export = data.get("firmware_export") or data.get("firmwareExport") or {}
    frozen_base_formula = data.get("base_formula") or data.get("baseFormula") or target_comp.get("base_formula") or {}
    if not isinstance(target_comp, dict) or not (target_comp.get("groups") or []):
        return {
            "success": False,
            "error": "缺少可验证的 target_compensation.groups；请先一键拟合或恢复上次拟合结果",
            "api_contract": _i2_accuracy_api_contract("i2_accuracy_validate_formula"),
        }

    baseline = str(target_comp.get("baseline") or p.get("baseline") or "dll_uncal").strip().lower()
    frozen_base_allowed = (
        baseline in ("point_linear", "stage_point_linear")
        and isinstance(frozen_base_formula, dict)
        and frozen_base_formula.get("applied")
    )
    if baseline not in ("firmware", "dll_est", "dll_uncal", "dll_raw") and not frozen_base_allowed:
        return {
            "success": False,
            "error": f"当前缓存模型 baseline={baseline} 需要重新拟合基准线，不能作为无重训模型直接带入新会话验证；请使用 dll_uncal/dll_raw + stage/频率分段 一键拟合模型",
            "api_contract": _i2_accuracy_api_contract("i2_accuracy_validate_formula"),
        }

    validation_point = _i2_accuracy_point_mode(frozen_base_formula.get("physical_point_mode") or p["physical_point"])
    bundle = _i2_accuracy_collect_replay_records(
        session_ids=p["session_ids"],
        manual_true=p["manual_true"],
        true_unit=p["true_unit"],
        limit_per_session=p["limit_per_session"],
        filter_mode=p["filter_mode"],
        baseline=baseline,
        group_mode="stage",
        physical_point=validation_point,
        extra_distance_sessions=p["extra_distance_sessions"],
        slipway_offset=p.get("slipway_offset") or 0.0,
    )
    if not bundle.get("success"):
        bundle["api_contract"] = _i2_accuracy_api_contract("i2_accuracy_validate_formula")
        return bundle
    records = bundle.get("records") or []
    frozen_base_applied = _i2_accuracy_apply_frozen_base_formula(records, frozen_base_formula) if frozen_base_allowed else False
    if not records:
        return {
            "success": False,
            "error": (
                "可验证样本不足: 0; "
                f"loaded={len(bundle.get('src_rows') or [])}, "
                f"no_truth={bundle.get('skipped_no_truth')}, "
                f"replay_fail={bundle.get('skipped_replay')}, "
                f"no_baseline={bundle.get('skipped_no_baseline')}"
            ),
            "loaded": len(bundle.get("src_rows") or []),
            "session_loads": bundle.get("session_loads") or [],
            "api_contract": _i2_accuracy_api_contract("i2_accuracy_validate_formula"),
        }

    applied_comp = _i2_accuracy_apply_provided_target_compensation(records, target_comp)
    groups = applied_comp.get("groups") or []
    validation_group_mode = applied_comp.get("runtime_group_mode") or target_comp.get("runtime_group_mode") or applied_comp.get("runtime_group") or "stage"
    formula = {
        "target": applied_comp.get("target") or "residual_mm = true_mm - baseline_mm",
        "prediction": applied_comp.get("prediction") or "target_comp_mm = baseline_mm + correction_mm",
        "correction_template": "带入已有 correction_stage(freq_k, front_100, peak_100, pulse_100)，不重新拟合",
        "model_key": applied_comp.get("model_key") or I2_TARGET_COMP_MODEL_KEY,
        "model_family": applied_comp.get("model_family") or "poly3",
        "runtime_group": applied_comp.get("runtime_group") or "stage",
        "group_mode": validation_group_mode,
        "feature_order": applied_comp.get("runtime_features") or list(I2_TARGET_COMP_FEATURE_NAMES),
        "feature_scales": applied_comp.get("feature_scales"),
        "groups": groups,
    }
    if not firmware_export or not isinstance(firmware_export, dict):
        firmware_export = _i2_accuracy_build_firmware_export(formula, groups, [], baseline)
    else:
        firmware_export = dict(firmware_export)
        firmware_export.setdefault("groups", groups)
        firmware_export.setdefault("feature_order", formula.get("feature_order"))
        firmware_export.setdefault("recommended_model", formula.get("model_key"))
    firmware_export, applied_comp, sync_contract = _i2_accuracy_annotate_sync(firmware_export, applied_comp)
    sync_check = _i2_accuracy_build_sync_check(records, bundle.get("sample_replay"), bundle.get("filter_mode"), baseline)
    report = _i2_accuracy_build_report(records, groups)
    display_records_full = sorted(
        records,
        key=lambda r: abs(_cmp_num(r.get("fit_error_mm")) or 0.0),
        reverse=True,
    )[:1000]
    display_records = []
    for rec in display_records_full:
        item = dict(rec)
        item.pop("features", None)
        display_records.append(item)
    plot_records = []
    for rec in records:
        item = dict(rec)
        item.pop("features", None)
        plot_records.append(item)

    warnings = []
    if frozen_base_allowed and frozen_base_applied:
        warnings.append(f"验证已使用冻结物理对齐公式: {baseline}")
    elif baseline in ("point_linear", "stage_point_linear"):
        warnings.append(f"验证未能应用冻结物理对齐公式: {baseline}; 请检查 raw_point/公式缓存")
    missing = applied_comp.get("missing_stages") or []
    if missing:
        warnings.append(f"验证数据存在未覆盖stage={','.join(str(v) for v in missing)}，这些样本未使用对应stage专属模型")
    clamped_count = int(applied_comp.get("validation_clamped_count") or 0)
    if clamped_count:
        warnings.append(f"验证中 {clamped_count} 条样本触发补偿clamp")
    if any((item or {}).get("limited") for item in bundle.get("session_loads") or []):
        warnings.append(f"部分会话记录超过每会话上限 {bundle.get('limit_per_session')}, 本次只验证已加载记录")
    metrics = {
        "all_raw": _i2_accuracy_metrics(records, "raw_error_mm"),
        "all_fit": _i2_accuracy_metrics(records, "fit_error_mm"),
        "train_raw": _i2_accuracy_metrics([], "raw_error_mm"),
        "train_fit": _i2_accuracy_metrics([], "fit_error_mm"),
        "test_raw": _i2_accuracy_metrics(records, "raw_error_mm"),
        "test_fit": _i2_accuracy_metrics(records, "fit_error_mm"),
    }
    all_fit = metrics.get("all_fit") or {}
    strict_pass = bool(
        int(all_fit.get("count") or 0) == len(records)
        and _cmp_num(all_fit.get("max_abs")) is not None
        and float(all_fit.get("max_abs")) <= float(target_mm)
    )
    workflow = [
        {
            "step": "加载验证会话",
            "status": "done",
            "input": f"sessions={','.join(str(v) for v in p['session_ids'] or [])}; 每会话={'全部' if bundle.get('limit_all_sessions') else bundle.get('limit_per_session')}",
            "output": f"loaded={len(bundle.get('src_rows') or [])}, total={sum(int((item or {}).get('total') or 0) for item in bundle.get('session_loads') or [])}, used={len(records)}",
            "evidence": bundle.get("session_loads") or [],
        },
        {
            "step": "波形回放",
            "status": "done",
            "input": "range_snapshots.wave_b64",
            "output": f"replay_ok={len(records)}, replay_fail={bundle.get('skipped_replay')}",
            "evidence": sync_check.get("sample_replay"),
        },
        {
            "step": "带入已有模型",
            "status": "done",
            "input": f"model={formula.get('model_key')}; baseline={baseline}; groups={len(groups)}",
            "output": "只套用已拟合stage系数，不重新训练",
            "evidence": [{"label": g.get("label"), "stage_id": g.get("stage_id"), "validation_count": g.get("validation_count")} for g in groups],
        },
        {
            "step": "验证结果",
            "status": "pass" if strict_pass else "failed",
            "input": f"target=±{target_mm:g}mm",
            "output": f"all max={all_fit.get('max_abs')}mm, <=目标={_i2_accuracy_metric_pct_for_target(all_fit, target_mm)}%",
            "evidence": metrics,
        },
    ]
    return {
        "success": True,
        "validation_only": True,
        "source_model_saved_at": data.get("source_model_saved_at") or data.get("sourceModelSavedAt"),
        "loaded": len(bundle.get("src_rows") or []),
        "loaded_total": sum(int((item or {}).get("total") or 0) for item in bundle.get("session_loads") or []),
        "session_loads": bundle.get("session_loads") or [],
        "used": len(records),
        "records_used": len(records),
        "records_returned": len(display_records),
        "skipped_no_truth": bundle.get("skipped_no_truth"),
        "skipped_replay": bundle.get("skipped_replay"),
        "skipped_no_baseline": bundle.get("skipped_no_baseline"),
        "limit_per_session": bundle.get("limit_per_session"),
        "limit_all_sessions": bundle.get("limit_all_sessions"),
        "filter_mode": bundle.get("filter_mode"),
        "baseline": baseline,
        "baseline_label": _i2_accuracy_baseline_label(baseline),
        "group_mode": validation_group_mode,
        "analysis_group_mode": validation_group_mode,
        "min_group_train": target_comp.get("min_stage_train"),
        "min_model_train": len(applied_comp.get("runtime_features") or I2_TARGET_COMP_FEATURE_NAMES),
        "train_ratio": None,
        "train_count": 0,
        "test_count": len(records),
        "warnings": warnings,
        "workflow": workflow,
        "sync_check": sync_check,
        "feature_analysis": {
            "target": "residual_mm = true_mm - baseline_mm",
            "by_stage": _i2_accuracy_feature_analysis(records, I2_TARGET_COMP_FEATURE_NAMES, lambda r: _i2_accuracy_stage_key(r.get("stage"))),
            "by_group": _i2_accuracy_feature_analysis(records, I2_TARGET_COMP_FEATURE_NAMES, lambda r: r.get("group_key") or "all"),
        },
        "model_candidates": [],
        "firmware_export": firmware_export,
        "target_compensation": applied_comp,
        "sync_state": sync_contract.get("state"),
        "sync_label": sync_contract.get("label"),
        "publishable": bool(sync_contract.get("publishable")),
        "sync_contract": sync_contract,
        "feature_names": applied_comp.get("runtime_features") or list(I2_TARGET_COMP_FEATURE_NAMES),
        "model_terms": [],
        "groups": groups,
        "analysis_groups": [],
        "formula": formula,
        "accuracy_report": report,
        "metrics": metrics,
        **_i2_validation_algo_meta(bundle.get("filter_mode")),
        "records": display_records,
        "plot_records": plot_records,
        "api_contract": _i2_accuracy_api_contract("i2_accuracy_validate_formula"),
    }


def _i2_accuracy_merge_external_validation(result, validation_result, target_mm=500.0):
    if not isinstance(result, dict) or not isinstance(validation_result, dict) or not validation_result.get("success"):
        return result
    v_metrics = validation_result.get("metrics") or {}
    external_raw = v_metrics.get("all_raw") or {}
    external_fit = v_metrics.get("all_fit") or {}
    metrics = dict(result.get("metrics") or {})
    metrics["external_raw"] = external_raw
    metrics["external_fit"] = external_fit
    result["metrics"] = metrics
    result["external_validation"] = {
        "success": True,
        "session_ids": [item.get("session_id") for item in validation_result.get("session_loads") or []],
        "used": validation_result.get("used"),
        "loaded": validation_result.get("loaded"),
        "metrics": v_metrics,
        "warnings": validation_result.get("warnings") or [],
        "strict_pass": bool(
            int(external_fit.get("count") or 0) > 0
            and _cmp_num(external_fit.get("max_abs")) is not None
            and float(external_fit.get("max_abs")) <= float(target_mm or 500.0)
        ),
        "records": validation_result.get("records") or [],
    }
    result["external_validation_count"] = int(validation_result.get("used") or 0)
    result["warnings"] = list(result.get("warnings") or []) + [
        f"外部验证: n={external_fit.get('count')}, max={external_fit.get('max_abs')}mm, <=目标={_i2_accuracy_metric_pct_for_target(external_fit, target_mm)}%"
    ] + list(validation_result.get("warnings") or [])
    result["workflow"] = list(result.get("workflow") or []) + list(validation_result.get("workflow") or [])
    result["accuracy_report"] = _i2_accuracy_build_report(
        list(result.get("plot_records") or []) + list(validation_result.get("plot_records") or []),
        result.get("groups") or [],
    )
    merged_records = list(result.get("records") or []) + list(validation_result.get("records") or [])
    merged_records.sort(key=lambda r: abs(_cmp_num(r.get("fit_error_mm")) or 0.0), reverse=True)
    result["records"] = merged_records[:1000]
    result["records_returned"] = len(result["records"])
    result["plot_records"] = list(result.get("plot_records") or []) + list(validation_result.get("plot_records") or [])
    return result



def _i2_accuracy_phys_point_macro(point_mode):
    mode = _i2_accuracy_point_mode(point_mode)
    if mode == "front":
        return "I2_PHYS_ALIGN_POINT_FRONT"
    if mode == "peak":
        return "I2_PHYS_ALIGN_POINT_PEAK"
    return "I2_PHYS_ALIGN_POINT_PICKOFF"


def _i2_accuracy_physical_alignment_from_formula(base_formula, point_mode=None):
    base_formula = base_formula if isinstance(base_formula, dict) else {}
    if not base_formula.get("applied"):
        return None
    stages = base_formula.get("stages") if isinstance(base_formula.get("stages"), dict) else {}
    global_line = base_formula.get("global") if isinstance(base_formula.get("global"), dict) else {}
    k = _cmp_first_num(base_formula.get("k_mm_per_point"), (global_line or {}).get("slope_mm_per_point"), _I2_PHYS_K_MM_PER_POINT)
    if k is None or k <= 0:
        k = _I2_PHYS_K_MM_PER_POINT
    def stage_b(stage):
        line = stages.get(str(stage)) if isinstance(stages.get(str(stage)), dict) else None
        if line is None:
            line = global_line
        value = _cmp_num((line or {}).get("offset_mm"))
        return int(round(value if value is not None else 0.0))
    mode = _i2_accuracy_point_mode(point_mode or base_formula.get("physical_point_mode") or "pickoff")
    return {
        "k_mm_per_point": float(k),
        "k_x1000000": int(round(float(k) * 1000000.0)),
        "b_stage_mm": {"0": stage_b(0), "1": stage_b(1), "2": stage_b(2)},
        "point_mode": mode,
        "point_macro": _i2_accuracy_phys_point_macro(mode),
        "formula": "dist_mm = b_stage_mm + K_mm_per_point * raw_x10 / 10",
    }


def _i2_accuracy_fit_physical_alignment_mode(self, params, point_mode):
    params = params if isinstance(params, dict) else {}
    p = _i2_accuracy_params(params)
    result = i2_accuracy_fit_run(
        self,
        session_ids=p["session_ids"],
        manual_true=p["manual_true"],
        true_unit=p["true_unit"],
        limit_per_session=p["limit_per_session"],
        train_ratio=1.0,
        seed=p["seed"],
        filter_mode=p["filter_mode"],
        ridge=p["ridge"],
        baseline="stage_point_linear",
        group_mode="stage",
        min_group_train=p["min_group_train"],
        target_mm=p["target_mm"],
        selected_features=p["selected_features"],
        model_preset=p["model_preset"],
        physical_point=_i2_accuracy_point_mode(point_mode),
        extra_distance_sessions=p["extra_distance_sessions"],
        slipway_offset=params.get("slipway_offset", params.get("slipwayOffset", p.get("slipway_offset") or 0.0)) or 0.0,
        pulse_penalty=p.get("pulse_penalty") or 1.0,
    )
    if not isinstance(result, dict) or not result.get("success"):
        return result if isinstance(result, dict) else {"success": False, "error": f"{point_mode} physical alignment fit failed"}
    alignment = _i2_accuracy_physical_alignment_from_formula(result.get("base_formula") or {}, point_mode)
    if not alignment:
        return {"success": False, "error": f"{point_mode} physical alignment base_formula missing"}
    return {"success": True, "result": result, "alignment": alignment}


def _i2_accuracy_build_dual_physical_alignment(front_bundle, peak_bundle, selected_point_mode):
    front = (front_bundle or {}).get("alignment") or {}
    peak = (peak_bundle or {}).get("alignment") or {}
    k = _cmp_first_num(front.get("k_mm_per_point"), peak.get("k_mm_per_point"), _I2_PHYS_K_MM_PER_POINT)
    mode = _i2_accuracy_point_mode(selected_point_mode)
    selected = peak if mode == "peak" else front
    return {
        "k_mm_per_point": float(k),
        "k_x1000000": int(round(float(k) * 1000000.0)),
        "point_mode": mode,
        "point_macro": _i2_accuracy_phys_point_macro(mode),
        "front": {
            "point_mode": "front",
            "point_macro": "I2_PHYS_ALIGN_POINT_FRONT",
            "b_stage_mm": dict(front.get("b_stage_mm") or {}),
            "fit_used": ((front_bundle or {}).get("result") or {}).get("used"),
            "metrics": (((front_bundle or {}).get("result") or {}).get("metrics") or {}).get("all_raw"),
        },
        "peak": {
            "point_mode": "peak",
            "point_macro": "I2_PHYS_ALIGN_POINT_PEAK",
            "b_stage_mm": dict(peak.get("b_stage_mm") or {}),
            "fit_used": ((peak_bundle or {}).get("result") or {}).get("used"),
            "metrics": (((peak_bundle or {}).get("result") or {}).get("metrics") or {}).get("all_raw"),
        },
        "b_stage_mm": dict(selected.get("b_stage_mm") or {}),
        "formula": "front_dist uses front_b; peak_dist uses peak_b; final dist uses I2_PHYS_ALIGN_POINT_MODE",
    }


def _i2_accuracy_replace_physical_alignment_defines(source_text, alignment):
    alignment = alignment or {}
    front_b = ((alignment.get("front") or {}).get("b_stage_mm") or alignment.get("b_stage_mm") or {})
    peak_b = ((alignment.get("peak") or {}).get("b_stage_mm") or alignment.get("b_stage_mm") or {})
    replacements = {
        "I2_PHYS_ALIGN_K_X1000000": f"#define I2_PHYS_ALIGN_K_X1000000 {int(alignment.get('k_x1000000') or 0)}LL",
        "I2_PHYS_ALIGN_FRONT_B_S0_MM": f"#define I2_PHYS_ALIGN_FRONT_B_S0_MM {int(front_b.get('0') or 0)}",
        "I2_PHYS_ALIGN_FRONT_B_S1_MM": f"#define I2_PHYS_ALIGN_FRONT_B_S1_MM {int(front_b.get('1') or 0)}",
        "I2_PHYS_ALIGN_FRONT_B_S2_MM": f"#define I2_PHYS_ALIGN_FRONT_B_S2_MM {int(front_b.get('2') or 0)}",
        "I2_PHYS_ALIGN_PEAK_B_S0_MM": f"#define I2_PHYS_ALIGN_PEAK_B_S0_MM {int(peak_b.get('0') or 0)}",
        "I2_PHYS_ALIGN_PEAK_B_S1_MM": f"#define I2_PHYS_ALIGN_PEAK_B_S1_MM {int(peak_b.get('1') or 0)}",
        "I2_PHYS_ALIGN_PEAK_B_S2_MM": f"#define I2_PHYS_ALIGN_PEAK_B_S2_MM {int(peak_b.get('2') or 0)}",
        "I2_PHYS_ALIGN_POINT_MODE": f"#define I2_PHYS_ALIGN_POINT_MODE {alignment.get('point_macro') or 'I2_PHYS_ALIGN_POINT_PICKOFF'}",
    }
    found = {key: False for key in replacements}
    out = []
    for line in str(source_text or "").splitlines():
        stripped = line.strip()
        replaced = False
        for key, value in replacements.items():
            if stripped.startswith(f"#define {key} "):
                out.append(value)
                found[key] = True
                replaced = True
                break
        if not replaced:
            out.append(line)
    missing = [key for key, ok in found.items() if not ok]
    if missing:
        raise ValueError("missing physical alignment defines: " + ",".join(missing))
    return "\n".join(out) + "\n"


def i2_accuracy_apply_physical_alignment_to_core(self, params=None):
    data = params if isinstance(params, dict) else {}
    p = _i2_accuracy_params(data)
    point_mode = _i2_accuracy_point_mode(data.get("physical_point", data.get("physicalPoint", p.get("physical_point", "front"))))
    provided_base = data.get("base_formula") or data.get("baseFormula")
    provided_front_base = data.get("front_base_formula") or data.get("frontBaseFormula")
    provided_peak_base = data.get("peak_base_formula") or data.get("peakBaseFormula")
    def provided_bundle(base_formula, mode):
        if not isinstance(base_formula, dict) or not base_formula.get("applied"):
            return None
        actual_mode = _i2_accuracy_point_mode(base_formula.get("physical_point_mode") or base_formula.get("point_mode") or mode)
        if actual_mode != mode:
            return None
        alignment = _i2_accuracy_physical_alignment_from_formula(base_formula, mode)
        if not alignment:
            return None
        return {"success": True, "result": {"success": True, "base_formula": base_formula, "used": data.get("used"), "metrics": data.get("metrics") or {}}, "alignment": alignment, "provided": True}
    front_bundle = provided_bundle(provided_front_base, "front") or provided_bundle(provided_base, "front")
    peak_bundle = provided_bundle(provided_peak_base, "peak") or provided_bundle(provided_base, "peak")
    if not front_bundle:
        front_bundle = _i2_accuracy_fit_physical_alignment_mode(self, data, "front")
    if not isinstance(front_bundle, dict) or not front_bundle.get("success"):
        return front_bundle
    if not peak_bundle:
        peak_bundle = _i2_accuracy_fit_physical_alignment_mode(self, data, "peak")
    if not isinstance(peak_bundle, dict) or not peak_bundle.get("success"):
        return peak_bundle
    alignment = _i2_accuracy_build_dual_physical_alignment(front_bundle, peak_bundle, point_mode)
    dry_run = _i2_accuracy_bool(data.get("dry_run", data.get("dryRun")), False)
    core_path = _i2_accuracy_core_path()
    try:
        old_text = core_path.read_text(encoding="utf-8")
        new_text = _i2_accuracy_replace_physical_alignment_defines(old_text, alignment)
        changed = new_text != old_text
        if changed and not dry_run:
            core_path.write_text(new_text, encoding="utf-8", newline="")
    except Exception as exc:
        return {"success": False, "error": str(exc), "target_file": str(core_path)}
    dll_build = None
    if (not dry_run) and _algo_dll_build_i2_impl is not None:
        try:
            dll_build = _algo_dll_build_i2_impl()
            if dll_build.get("success") and _algo_dll_reload_impl is not None:
                dll_build["reload"] = _algo_dll_reload_impl()
            # 自动归档 (跟算法迭代闭环对齐)
            if dll_build.get("success") and _algo_archive_save_current_impl is not None:
                try:
                    dll_build["archive"] = _algo_archive_save_current_impl(
                        label="accuracy-phys-align",
                        note="auto-on-accuracy-physical-alignment-apply",
                        auto=True,
                    )
                except Exception as exc:
                    dll_build["archive"] = {"success": False, "error": str(exc)}
        except Exception as exc:
            dll_build = {"success": False, "error": str(exc)}
    front_result = front_bundle.get("result") or {}
    peak_result = peak_bundle.get("result") or {}
    return {
        "success": True,
        "changed": changed,
        "dry_run": dry_run,
        "target_file": str(core_path),
        "physical_alignment": alignment,
        "pipeline_summary": _i2_accuracy_build_pipeline_summary(
            (front_result.get("plot_records") or front_result.get("records") or []),
            [], [],
            front_result.get("base_formula") if point_mode != "peak" else peak_result.get("base_formula"),
            front_result.get("formula") or {},
            front_result.get("target_compensation") or {},
            front_result.get("firmware_export") or {},
            point_mode,
            alignment,
            {"applied": True, "changed": changed, "dry_run": dry_run, "target_file": str(core_path)},
        ),
        "base_formula": front_result.get("base_formula") if point_mode != "peak" else peak_result.get("base_formula"),
        "front_base_formula": front_result.get("base_formula"),
        "peak_base_formula": peak_result.get("base_formula"),
        "fit_used": {"front": front_result.get("used"), "peak": peak_result.get("used")},
        "fit_metrics": {"front": front_result.get("metrics"), "peak": peak_result.get("metrics")},
        "dll_build": dll_build,
        "apply_to_core": {
            "applied": True,
            "changed": changed,
            "dry_run": dry_run,
            "target_file": str(core_path),
            "dll_built": bool((dll_build or {}).get("success")),
            "dll_reloaded": bool(((dll_build or {}).get("reload") or {}).get("success")),
            "verified_level": "front/peak physical alignment macros written + DLL rebuild/reload; not live MCU flash",
        },
        "api_contract": _i2_accuracy_api_contract("i2_accuracy_apply_physical_alignment_to_core"),
    }


def i2_accuracy_apply_formula_to_core(self, params=None):
    """Fit target compensation and write the generated stage table into i2_tof_algo_core.c."""
    data = params if isinstance(params, dict) else {}
    p = _i2_accuracy_params(params)
    if str(p.get("baseline") or "dll_uncal").strip().lower() not in I2_ACCURACY_TARGET_COMP_EXPORT_BASELINES:
        return {
            "success": False,
            "error": "写回核心C必须使用 dll_uncal/dll_raw 基准；补偿必须基于当前DLL物理对齐后的 uncal/base，而不是已补偿 cal 距离",
            "api_contract": _i2_accuracy_api_contract("i2_accuracy_apply_formula_to_core"),
        }
    if str(p.get("group_mode") or "stage").strip().lower() not in I2_ACCURACY_RUNTIME_GROUP_MODES:
        return {
            "success": False,
            "error": "写回核心C必须使用 stage/stage_freq/细频率分段；当前核心C运行时按 S0/S1/S2 和可选频段选公式",
            "api_contract": _i2_accuracy_api_contract("i2_accuracy_apply_formula_to_core"),
        }
    provided_export = data.get("firmware_export") or data.get("firmwareExport")
    if isinstance(provided_export, dict) and provided_export.get("c_block"):
        result = {
            "success": True,
            "used": data.get("used"),
            "metrics": data.get("metrics") or {},
            "target_compensation": data.get("target_compensation") or data.get("targetCompensation") or {},
            "firmware_export": provided_export,
            "workflow": list(data.get("workflow") or []),
            "warnings": list(data.get("warnings") or []),
        }
    else:
        result = i2_accuracy_workflow_run(self, params)
        if not isinstance(result, dict) or not result.get("success"):
            return result
    export = result.get("firmware_export") or {}
    c_block = export.get("c_block")
    if not c_block:
        return {"success": False, "error": "no generated target compensation block"}
    core_path = _i2_accuracy_core_path()
    try:
        old_text = core_path.read_text(encoding="utf-8")
        new_text = _i2_accuracy_replace_target_comp_block(old_text, c_block)
        changed = new_text != old_text
        if changed:
            core_path.write_text(new_text, encoding="utf-8", newline="")
    except Exception as exc:
        return {"success": False, "error": str(exc), "target_file": str(core_path)}
    workflow = list(result.get("workflow") or [])
    workflow.append({
        "step": "写回算法核心",
        "status": "updated" if changed else "unchanged",
        "input": str(core_path),
        "output": "replaced I2_TARGET_COMP marker block" if changed else "marker block already matches",
        "evidence": {"target_file": str(core_path), "marker": export.get("marker"), "groups": len(export.get("groups") or [])},
    })
    dll_build = None
    if _algo_dll_build_i2_impl is not None:
        try:
            dll_build = _algo_dll_build_i2_impl()
            if dll_build.get("success") and _algo_dll_reload_impl is not None:
                dll_build["reload"] = _algo_dll_reload_impl()
            # 自动归档 (跟算法迭代闭环对齐)
            if dll_build.get("success") and _algo_archive_save_current_impl is not None:
                try:
                    dll_build["archive"] = _algo_archive_save_current_impl(
                        label="accuracy-target-comp",
                        note="auto-on-accuracy-formula-apply",
                        auto=True,
                    )
                except Exception as exc:
                    dll_build["archive"] = {"success": False, "error": str(exc)}
        except Exception as exc:
            dll_build = {"success": False, "error": str(exc)}
    workflow.append({
        "step": "重建上位机回放DLL",
        "status": "done" if (dll_build or {}).get("success") else "skipped" if dll_build is None else "failed",
        "input": "core/algo_c/i2_wave_replay -> i2_wave_replay.dll",
        "output": (
            "built and reloaded" if (dll_build or {}).get("success") and (dll_build.get("reload") or {}).get("success")
            else "built" if (dll_build or {}).get("success")
            else "build helper unavailable" if dll_build is None
            else str((dll_build or {}).get("error") or (dll_build or {}).get("stderr") or "build failed")
        ),
        "evidence": dll_build,
    })
    dll_verification = None
    if (dll_build or {}).get("success"):
        try:
            dll_verification = _i2_accuracy_verify_synced_dll(
                params,
                result.get("target_compensation") or {},
                _i2_accuracy_target_mm(params),
            )
        except Exception as exc:
            dll_verification = {"success": False, "error": str(exc), "status": "failed"}
    else:
        dll_verification = {
            "success": False,
            "status": "skipped",
            "error": "DLL build/reload failed or unavailable; post-sync replay not executed",
        }
    workflow.append({
        "step": "同步后DLL回放验证",
        "status": "done" if (dll_verification or {}).get("success") else "failed",
        "input": "new i2_wave_replay.dll + current session wave_b64",
        "output": (
            "PASS: C补偿与Python补偿一致, DLL最终误差达标"
            if (dll_verification or {}).get("success") and (dll_verification or {}).get("strict_pass") and (dll_verification or {}).get("correction_match")
            else "WARN/FAIL: 请查看 dll_verification"
        ),
        "evidence": {
            "count": (dll_verification or {}).get("count"),
            "dll_metrics": (dll_verification or {}).get("dll_metrics"),
            "correction_delta": (dll_verification or {}).get("correction_delta"),
            "error": (dll_verification or {}).get("error"),
        },
    })
    apply_info = {
        "applied": True,
        "changed": changed,
        "target_file": str(core_path),
        "marker": export.get("marker"),
        "dll_built": bool((dll_build or {}).get("success")),
        "dll_reloaded": bool(((dll_build or {}).get("reload") or {}).get("success")),
        "dll_verified": bool((dll_verification or {}).get("success")),
        "dll_strict_pass": bool((dll_verification or {}).get("strict_pass")),
        "dll_correction_match": bool((dll_verification or {}).get("correction_match")),
        "verified_level": "backend fit result + source C marker write + DLL rebuild + post-sync DLL replay; not live MCU hardware validation",
    }
    export, target_compensation, sync_contract = _i2_accuracy_annotate_sync(
        export,
        result.get("target_compensation") or {},
        apply_to_core=apply_info,
        dll_verification=dll_verification,
    )
    apply_info["sync_state"] = sync_contract.get("state")
    apply_info["sync_label"] = sync_contract.get("label")
    apply_info["publishable"] = bool(sync_contract.get("publishable"))
    apply_info["sync_contract"] = sync_contract
    result["workflow"] = workflow
    return {
        "success": True,
        "changed": changed,
        "target_file": str(core_path),
        "marker": export.get("marker"),
        "used": result.get("used"),
        "metrics": result.get("metrics"),
        "target_compensation": target_compensation,
        "firmware_export": export,
        "sync_state": sync_contract.get("state"),
        "sync_label": sync_contract.get("label"),
        "publishable": bool(sync_contract.get("publishable")),
        "sync_contract": sync_contract,
        "dll_build": dll_build,
        "dll_verification": dll_verification,
        "apply_to_core": apply_info,
        "workflow": workflow,
        "warnings": result.get("warnings") or [],
        "api_contract": _i2_accuracy_api_contract("i2_accuracy_apply_formula_to_core"),
    }


# ---------------------------------------------------------------------------
# IAP 烧录辅助 RPC (温柔释放 i2 串口给 flash_app.ps1 用, 不杀进程)
# ---------------------------------------------------------------------------

def flash_helper_get_status(self):
    """看当前 i2 串口连接状态. flash 脚本烧之前先调一次, 决定是否需要释放."""
    fn = getattr(self, "hub_get_status", None)
    if not callable(fn):
        return {"success": False, "error": "hub_get_status not available"}
    try:
        s = fn() or {}
        serial = s.get("serial") or {}
        info = serial.get("info") or {}
        return {
            "success": True,
            "serial_connected": bool(serial.get("connected")),
            "port": info.get("port"),
            "baudrate": info.get("baudrate") or 115200,
            "raw_status": s,
        }
    except Exception as e:
        return {"success": False, "error": f"hub_get_status failed: {e}"}


def flash_helper_release(self):
    """保存当前 i2 串口参数 + 断开. 释放端口给 IAP 烧录工具用.
       返回保存的参数, 烧完用 flash_helper_reclaim 接回去.
    """
    s = flash_helper_get_status(self)
    if not s.get("success"):
        return s
    if not s.get("serial_connected"):
        return {"success": True, "released": False, "saved": None,
                "note": "serial already disconnected, nothing to release"}

    saved = {"port": s.get("port"), "baudrate": s.get("baudrate") or 115200}
    setattr(self, "_flash_helper_saved", saved)  # 进程内缓存

    fn_disc = getattr(self, "hub_disconnect_serial", None)
    if not callable(fn_disc):
        return {"success": False, "error": "hub_disconnect_serial not available"}
    try:
        r = fn_disc() or {}
        return {"success": True, "released": True, "saved": saved, "raw": r}
    except Exception as e:
        return {"success": False, "error": f"disconnect failed: {e}", "saved": saved}


def flash_helper_reclaim(self, port=None, baudrate=None):
    """烧完用这个重新接回 i2 串口. 不传参就用 release 时保存的."""
    fn_conn = getattr(self, "hub_connect_serial", None)
    if not callable(fn_conn):
        return {"success": False, "error": "hub_connect_serial not available"}
    saved = getattr(self, "_flash_helper_saved", None) or {}
    p = port or saved.get("port")
    b = baudrate or saved.get("baudrate") or _get_default_baudrate()
    if not p:
        return {"success": False,
                "error": "no saved port; pass port explicitly or call flash_helper_release first"}
    try:
        r = fn_conn(p, int(b)) or {}
        return {"success": True, "reconnected": True,
                "port": p, "baudrate": int(b), "raw": r}
    except Exception as e:
        return {"success": False, "error": f"reconnect failed: {e}",
                "attempted_port": p, "attempted_baudrate": b}


def _serial_connected_now() -> bool:
    # Check both serial_manager AND DeviceHub - either source saying connected counts.
    sm_ok = False
    try:
        from core.serial_manager import serial_manager
        sm_ok = bool(getattr(serial_manager, "is_connected", lambda: False)())
    except Exception:
        pass
    if sm_ok:
        return True
    try:
        hub = None
        try:
            from core.device_hub import DeviceHub
            hub = DeviceHub()
        except Exception:
            pass
        if hub is not None:
            st = getattr(hub, "get_all_status", lambda: {})()
            serial = st.get("serial") if isinstance(st, dict) else {}
            if isinstance(serial, dict) and serial.get("connected"):
                return True
    except Exception:
        pass
    return False



def _get_default_baudrate() -> int:
    try:
        from core.serial_manager import serial_manager
        bi = getattr(serial_manager, "device_info", None) or getattr(serial_manager, "_device_info", None) or {}
        br = bi.get("baudrate") if isinstance(bi, dict) else None
        if br:
            return int(br)
    except Exception:
        pass
    return 115200

def _serial_required_result(function=None, device_id=None):
    payload = {
        "success": False,
        "saved": False,
        "error": "串口未连接，未执行设备命令",
    }
    if device_id:
        payload["device_model"] = device_id
    return {
        "success": False,
        "saved": False,
        "error": payload["error"],
        "function": function,
        "device_id": device_id,
        "result": payload,
    }


def _hub_serial_info(self):
    try:
        fn = getattr(self, "hub_get_status", None)
        if callable(fn):
            st = fn() or {}
            serial = st.get("serial") if isinstance(st, dict) else {}
            if isinstance(serial, dict) and serial.get("connected"):
                info = serial.get("info") or {}
                if isinstance(info, dict):
                    return info
    except Exception:
        pass
    try:
        from core.serial_manager import serial_manager
        info = getattr(serial_manager, "device_info", None) or getattr(serial_manager, "_device_info", None) or {}
        return info if isinstance(info, dict) else {}
    except Exception:
        return {}


def _merge_serial_device_context(payload, device_id=None, serial_info=None):
    data = dict(payload or {})
    if device_id:
        data.setdefault("device_model", device_id)
    info = serial_info if isinstance(serial_info, dict) else {}

    def first(*keys):
        for key in keys:
            val = info.get(key)
            if val is not None and val != "":
                return val
        return None

    model = first("model_name", "model", "device_model")
    if model is not None:
        data.setdefault("device_model", model)
    uid = first("mcu_uid", "device_id", "uid", "sn")
    if uid is not None:
        data.setdefault("mcu_uid", uid)
    hw = first("hardware_version", "hw_version")
    if hw is not None:
        data.setdefault("hardware_version", hw)
    sw = first("software_version", "sw_version", "version")
    if sw is not None:
        data.setdefault("software_version", sw)
    build_time = first("build_time", "fw_build_time")
    if build_time is not None:
        data.setdefault("build_time", build_time)
    crc = first("firmware_fingerprint", "app_crc", "crc")
    if crc is not None:
        data.setdefault("firmware_fingerprint", crc)
        data.setdefault("app_crc", crc)
    return data


def _i2_first_non_empty(*values):
    for val in values:
        if val is not None and val != "":
            return val
    return None


def _i2_float_or_none(value):
    try:
        if value is None or value == "":
            return None
        return float(value)
    except Exception:
        return None


def _i2_slipway_error_mm(distance_mm, actual_pos_mm):
    dist = _i2_float_or_none(distance_mm)
    actual = _i2_float_or_none(actual_pos_mm)
    if dist is None or actual is None:
        return None
    return dist - actual


def _i2_apply_distance_error(data):
    if not isinstance(data, dict):
        return data
    distance = _i2_first_non_empty(
        data.get("distance_mm"),
        data.get("distance"),
        data.get("cal_dist_mm"),
        data.get("range_mm"),
    )
    actual = _i2_first_non_empty(data.get("actual_pos_mm"), data.get("actual"), data.get("actual_pos"))
    err = _i2_slipway_error_mm(distance, actual)
    if err is not None:
        data["error_mm"] = err
        data["error"] = err
    return data


def _i2_bool_param(value, default=False):
    if value is None:
        return bool(default)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on", "y"):
        return True
    if text in ("0", "false", "no", "off", "n"):
        return False
    return bool(default)


def _i2_normalize_debug_context(ctx=None, extra=None):
    data = {}
    if isinstance(ctx, dict):
        data.update(ctx)
    if isinstance(extra, dict):
        data.update(extra)
    if not data:
        return {}
    if data.get("debug_session_id") is not None and data.get("session_id") in (None, ""):
        data["session_id"] = data.get("debug_session_id")
    data.setdefault("source_tab", "slipway")
    data.setdefault("func_tab", data.get("source_tab") or "slipway")
    data.setdefault("record_type", data.get("source_tab") or "slipway")
    if data.get("target_mm") is None:
        data["target_mm"] = _i2_first_non_empty(data.get("target"), data.get("target_pos"))
    if data.get("actual_pos_mm") is None:
        data["actual_pos_mm"] = _i2_first_non_empty(data.get("actual"), data.get("actual_pos"))
    _i2_apply_distance_error(data)
    if data.get("error_mm") is None:
        data["error_mm"] = _i2_first_non_empty(data.get("error"), data.get("err_mm"))
    if data.get("sample_count") is None:
        data["sample_count"] = _i2_first_non_empty(data.get("samples"), data.get("repeats"))
    return data


def _i2_build_accuracy_point_queue(params):
    if not isinstance(params, dict):
        return []
    base = _i2_normalize_debug_context(params.get("debug_context"), params)
    try:
        start = float(params.get("start_pos", 0) or 0)
        end = float(params.get("end_pos", start) if params.get("end_pos") is not None else start)
        step = float(params.get("step", 0) or 0)
        repeats = max(1, int(params.get("repeats", 1) or 1))
        reflectance = params.get("reflectance", base.get("reflectance"))
    except Exception:
        return []
    if step <= 0:
        positions = [start]
    else:
        positions = []
        pos = start
        if end >= start:
            while pos <= end + 1e-6:
                positions.append(pos)
                pos += step
        else:
            while pos >= end - 1e-6:
                positions.append(pos)
                pos -= step
    queue = []
    for target in positions:
        for sample_idx in range(repeats):
            item = dict(base)
            item.update({
                "source_tab": "slipway",
                "func_tab": "slipway",
                "record_type": "slipway",
                "target_mm": target,
                "actual_pos_mm": target,
                "reflectance": reflectance,
                "sample": sample_idx + 1,
                "sample_count": repeats,
            })
            queue.append(item)
    return queue


def _i2_build_plan_point_queue(plan):
    data = plan if isinstance(plan, dict) else {}
    segments = data.get("segments") if isinstance(data.get("segments"), list) else (plan if isinstance(plan, list) else [])
    base = _i2_normalize_debug_context(data.get("debug_context"), data)
    queue = []
    for seg_idx, seg in enumerate(segments or []):
        if not isinstance(seg, dict):
            continue
        ctx = _i2_normalize_debug_context(base, seg.get("debug_context"))
        try:
            start = float(seg.get("start_pos", 0) or 0)
            end = float(seg.get("end_pos", start) if seg.get("end_pos") is not None else start)
            step = float(seg.get("step", 0) or 0)
            samples = max(1, int(seg.get("samples", seg.get("repeats", 1)) or 1))
        except Exception:
            continue
        reflectance = seg.get("reflectance", ctx.get("reflectance"))
        positions = []
        if step <= 0:
            positions = [start]
        elif end >= start:
            pos = start
            while pos <= end + 1e-6:
                positions.append(pos)
                pos += step
        else:
            pos = start
            while pos >= end - 1e-6:
                positions.append(pos)
                pos -= step
        for target in positions:
            for sample_idx in range(samples):
                item = dict(ctx)
                item.update({
                    "source_tab": "slipway",
                    "func_tab": "slipway",
                    "record_type": "slipway",
                    "segment_idx": seg.get("segment_idx", seg.get("seg_idx", seg_idx)),
                    "target_mm": target,
                    "actual_pos_mm": target,
                    "reflectance": reflectance,
                    "sample": sample_idx + 1,
                    "sample_count": samples,
                })
                queue.append(item)
    return queue


def _i2_prepare_slipway_debug_run(self, params, mode):
    data = params if isinstance(params, dict) else {}
    base = _i2_normalize_debug_context(data.get("debug_context"), data)
    queue = _i2_build_plan_point_queue(data) if mode == "plan" else _i2_build_accuracy_point_queue(data)
    try:
        resume_from = max(int(data.get("resume_from") or 0), 0)
    except Exception:
        resume_from = 0
    queue_index = _slipway_resume_queue_index_for_point(queue, resume_from)
    if queue_index > len(queue):
        queue_index = len(queue)
    setattr(self, "_i2_slipway_debug_context", base)
    setattr(self, "_i2_slipway_point_queue", queue)
    setattr(self, "_i2_slipway_point_index", queue_index)
    setattr(self, "_i2_slipway_run_mode", mode)
    if mode == "plan":
        setattr(self, "_i2_slipway_run_segments", data.get("segments") if isinstance(data.get("segments"), list) else [])
        setattr(self, "_i2_slipway_run_params", None)
    else:
        setattr(self, "_i2_slipway_run_params", dict(data))
        setattr(self, "_i2_slipway_run_segments", None)
    setattr(self, "_i2_slipway_debug_session_id", base.get("session_id") or base.get("debug_session_id"))
    setattr(self, "_i2_save_record_enabled", _i2_bool_param(data.get("save_record"), _i2_bool_param(data.get("record_enabled"), True)))


def _i2_accuracy_reverse_plan(params):
    data = dict(params or {})
    try:
        start = float(data.get("start_pos", 0) or 0)
        end = float(data.get("end_pos", start) if data.get("end_pos") is not None else start)
        step = abs(float(data.get("step", 0) or 0))
        samples = max(1, int(data.get("repeats", data.get("samples", 1)) or 1))
    except Exception:
        return None
    if not (step > 0 and start > end):
        return None

    base = _i2_normalize_debug_context(data.get("debug_context"), data)
    reflectance = data.get("reflectance", base.get("reflectance"))
    seg_ctx = dict(base)
    seg_ctx.update({
        "segment_idx": 0,
        "reflectance": reflectance,
        "target_mm": start,
        "actual_pos_mm": start,
        "sample_count": samples,
    })
    plan = dict(data)
    plan["segments"] = [{
        "reflectance": reflectance,
        "start_pos": start,
        "end_pos": end,
        "step": step,
        "samples": samples,
        "debug_context": seg_ctx,
    }]
    plan["debug_context"] = base
    plan["source_tab"] = "slipway"
    plan["func_tab"] = "slipway"
    plan["record_type"] = "slipway"
    return plan


def _i2_next_slipway_point_context(self):
    base = getattr(self, "_i2_slipway_debug_context", None)
    queue = getattr(self, "_i2_slipway_point_queue", None)
    idx = int(getattr(self, "_i2_slipway_point_index", 0) or 0)
    item = {}
    if isinstance(base, dict):
        item.update(base)
    if isinstance(queue, list) and idx < len(queue) and isinstance(queue[idx], dict):
        item.update(queue[idx])
        try:
            setattr(self, "_i2_slipway_point_index", idx + 1)
        except Exception:
            pass
    return _i2_normalize_debug_context(item)


def _i2_protocol_debug_context(params):
    if not isinstance(params, dict):
        return {}
    keys = {
        "source_tab", "func_tab", "record_type", "debug_source", "session_id", "debug_session_id",
        "device_model", "mcu_uid", "firmware_fingerprint", "app_crc",
        "target_mm", "actual_pos_mm", "reflectance", "segment_idx",
        "sample", "sample_count", "error_mm",
    }
    extra = {key: params.get(key) for key in keys if key in params}
    ctx = params.get("debug_context") if isinstance(params.get("debug_context"), dict) else None
    if not ctx and not extra:
        return {}
    return _i2_normalize_debug_context(ctx, extra)


def _i2_apply_protocol_context(payload, params, default_tab, record_type=None):
    data = dict(payload or {})
    ctx = _i2_protocol_debug_context(params)
    if ctx:
        data.update(ctx)
    data.setdefault("source_tab", default_tab)
    data.setdefault("func_tab", data.get("source_tab") or default_tab)
    data.setdefault("record_type", record_type or default_tab)
    if data.get("session_id") is None and data.get("debug_session_id") is not None:
        data["session_id"] = data.get("debug_session_id")
    return data


_runtime_module = load_runtime_module(__file__, "web_api.slipway_api")
_ORIGINAL_DO_MEASURE_WITH_CHECK = getattr(_runtime_module.SlipwayApiMixin, "_do_measure_with_check", None)
_ORIGINAL_SAVE_TEST_REPORT = getattr(_runtime_module.SlipwayApiMixin, "_save_test_report", None)
_ORIGINAL_SLIPWAY_MEASURE_ONCE = getattr(_runtime_module.SlipwayApiMixin, "slipway_measure_once", None)
_ORIGINAL_TEST_START_ACCURACY = getattr(_runtime_module.SlipwayApiMixin, "test_start_accuracy", None)
_ORIGINAL_TEST_START_PLAN = getattr(_runtime_module.SlipwayApiMixin, "test_start_plan", None)


def _patch_rotary_reflectance_position_wrap():
    """Make rotary reflectance matching tolerant of absolute multi-turn pulses."""
    try:
        from modules.device_control import tcp_controller as _tcp_controller

        cls = getattr(_tcp_controller, "RotaryTcpController", None)
        if cls is None or getattr(cls, "_i2_reflectance_wrap_patch", False):
            return

        original = getattr(cls, "get_reflectance_from_position", None)
        if original is None:
            return

        def _cycle_from_positions(positions):
            vals = sorted({int(v) for v in (positions or {}).values()})
            if len(vals) < 2:
                return 0
            deltas = [vals[i + 1] - vals[i] for i in range(len(vals) - 1) if vals[i + 1] > vals[i]]
            if not deltas:
                return 0
            step = min(deltas)
            return vals[-1] + step

        def _get_reflectance_from_position(self, pulse):
            try:
                positions = getattr(self, "REFLECTANCE_POSITIONS", {}) or {}
                raw = int(round(float(pulse)))
                cycle = _cycle_from_positions(positions)
                norm = raw % cycle if cycle > 0 else raw
                best_ref = None
                best_diff = None
                for ref, pos in positions.items():
                    pos_i = int(pos)
                    diff = abs(norm - pos_i)
                    if cycle > 0:
                        diff = min(diff, cycle - diff)
                    if best_diff is None or diff < best_diff:
                        best_ref, best_diff = ref, diff
                if best_ref is not None and best_diff is not None and best_diff < 50000:
                    if raw != norm:
                        logger.debug(f"[转靶] 脉冲归一化 raw={raw} norm={norm} -> {best_ref} diff={best_diff}")
                    return best_ref
            except Exception as exc:
                logger.warning(f"[转靶] 反射率归一化匹配异常: {exc}")
            return original(self, pulse)

        cls.get_reflectance_from_position = _get_reflectance_from_position
        cls._i2_reflectance_wrap_patch = True
    except Exception as exc:
        logger.warning(f"[转靶] 安装反射率归一化补丁失败: {exc}")


_patch_rotary_reflectance_position_wrap()


def test_start_accuracy_i2_patch(self, params=None):
    if not _serial_connected_now():
        return _serial_required_result("test_start_accuracy", None)
    data = params if isinstance(params, dict) else {}
    try:
        self._test_results = []
        self._failed_points = []
    except Exception:
        pass
    reverse_plan = _i2_accuracy_reverse_plan(data)
    if reverse_plan is not None:
        if not callable(_ORIGINAL_TEST_START_PLAN):
            return {"success": False, "error": "test_start_plan not available for reverse accuracy"}
        _i2_prepare_slipway_debug_run(self, reverse_plan, "plan")
        try:
            self._test_progress = _slipway_resume_progress_from_run(
                self,
                "plan",
                segments=reverse_plan.get("segments"),
                resume_from=int(reverse_plan.get("resume_from") or 0),
                total_steps=len(_i2_build_plan_point_queue(reverse_plan)),
            )
            _slipway_resume_save(self, self._test_progress)
        except Exception:
            pass
        return _ORIGINAL_TEST_START_PLAN(self, reverse_plan)

    _i2_prepare_slipway_debug_run(self, data, "accuracy")
    try:
        self._test_progress = _slipway_resume_progress_from_run(
            self,
            "accuracy",
            params=data,
            resume_from=int(data.get("resume_from") or 0),
            total_steps=len(_i2_build_accuracy_point_queue(data)),
        )
        _slipway_resume_save(self, self._test_progress)
    except Exception:
        pass
    if not callable(_ORIGINAL_TEST_START_ACCURACY):
        return {"success": False, "error": "test_start_accuracy not available"}
    return _ORIGINAL_TEST_START_ACCURACY(self, params)


def test_start_plan_i2_patch(self, params=None):
    if not _serial_connected_now():
        return _serial_required_result("test_start_plan", None)
    data = params if isinstance(params, dict) else {}
    try:
        self._test_results = []
        self._failed_points = []
    except Exception:
        pass
    _i2_prepare_slipway_debug_run(self, data, "plan")
    try:
        self._test_progress = _slipway_resume_progress_from_run(
            self,
            "plan",
            segments=data.get("segments") if isinstance(data.get("segments"), list) else [],
            resume_from=int(data.get("resume_from") or 0),
            total_steps=len(_i2_build_plan_point_queue(data)),
        )
        _slipway_resume_save(self, self._test_progress)
    except Exception:
        pass
    if not callable(_ORIGINAL_TEST_START_PLAN):
        return {"success": False, "error": "test_start_plan not available"}
    return _ORIGINAL_TEST_START_PLAN(self, params)


def slipway_measure_once_live(self, measure=None, save_record=False):
    """Lightweight one-shot RPC for high-frequency UI polling."""
    if not callable(_ORIGINAL_SLIPWAY_MEASURE_ONCE):
        return {"success": False, "error": "slipway_measure_once not available"}
    if not _serial_connected_now():
        return _serial_required_result("slipway_measure_once", None)
    prev_save = getattr(self, "_i2_save_record_enabled", True)
    setattr(self, "_i2_save_record_enabled", bool(save_record))
    try:
        result = _ORIGINAL_SLIPWAY_MEASURE_ONCE(self, measure)
    finally:
        setattr(self, "_i2_save_record_enabled", prev_save)
    if not isinstance(result, dict):
        return result
    result = dict(result)
    result["saved"] = bool(save_record) and bool(result.get("db_id") or (isinstance(result.get("result"), dict) and result.get("result", {}).get("db_id")))
    payload = result.get("result")
    if isinstance(payload, dict):
        slim = dict(payload)
        for key in ("wave", "wave_b64", "raw_hex", "raw_lines"):
            slim.pop(key, None)
        result = dict(result)
        result["result"] = slim
    return result


def _slipway_test_get_progress_patch(self):
    progress = _slipway_resume_load(self)
    can_resume = False
    if progress:
        total = _slipway_resume_total_points(progress)
        done = max(int(progress.get("resume_from") or 0), int(progress.get("completed_points") or 0))
        can_resume = (total <= 0) or (done < total)
        if progress.get("mode") in ("accuracy", "plan") and done > 0 and can_resume:
            _slipway_resume_save(self, progress)
        elif not can_resume:
            _slipway_resume_save(self, clear=True)
            progress = {}
    return {"has_progress": bool(progress), "progress": progress, "can_resume": bool(can_resume)}


def _slipway_test_clear_progress_patch(self):
    _slipway_resume_save(self, clear=True)
    try:
        self._failed_points = []
    except Exception:
        pass
    return {"success": True, "message": "进度已清除"}


def _slipway_test_resume_patch(self, from_segment=-1):
    progress = _slipway_resume_load(self)
    if not progress:
        return {"success": False, "message": "没有可恢复的测试进度"}

    mode = progress.get("mode")
    if mode == "accuracy":
        params = dict(progress.get("params") or {})
        resume_from = max(int(progress.get("resume_from") or progress.get("completed_points") or 0), 0)
        params["resume_from"] = resume_from
        existing = progress.get("results") if isinstance(progress.get("results"), list) else []
        try:
            self._test_results = self._copy_items_tail(existing, None)
        except Exception:
            self._test_results = existing[:]
        _i2_prepare_slipway_debug_run(self, params, "accuracy")
        try:
            self._test_progress = _slipway_resume_progress_from_run(
                self,
                "accuracy",
                params=params,
                resume_from=resume_from,
                total_steps=len(_i2_build_accuracy_point_queue(params)),
            )
            _slipway_resume_save(self, self._test_progress)
        except Exception:
            pass
        if hasattr(self, "_run_accuracy_test"):
            self._test_running = True
            self._test_thread = threading.Thread(target=self._run_accuracy_test, args=(params,), daemon=True)
            self._test_thread.start()
            return {"success": True, "message": f"已从第 {resume_from} 点继续测试", "progress": self._test_progress, "results": self._test_results}
        return {"success": False, "message": "续测入口不可用"}

    if mode == "plan":
        segments = progress.get("segments") if isinstance(progress.get("segments"), list) else []
        if not segments:
            return {"success": False, "message": "断点里没有高级流程 segments"}
        try:
            from_segment_i = int(from_segment)
        except Exception:
            from_segment_i = -1
        existing = progress.get("results") if isinstance(progress.get("results"), list) else []
        if from_segment_i >= 0:
            self._test_results = [
                item for item in existing
                if isinstance(item, dict) and int(item.get("segment_idx", 0) or 0) < from_segment_i
            ]
            kept_points = _slipway_resume_total_points_from_queue(
                _i2_build_plan_point_queue({"segments": segments[:from_segment_i]})
            )
            params = {"segments": segments, "resume_from": kept_points}
            _i2_prepare_slipway_debug_run(self, params, "plan")
            try:
                self._test_progress = _slipway_resume_progress_from_run(
                    self,
                    "plan",
                    segments=segments,
                    resume_from=kept_points,
                    total_steps=len(_i2_build_plan_point_queue(params)),
                )
                self._test_progress["completed_points"] = kept_points
                _slipway_resume_save(self, self._test_progress)
            except Exception:
                pass
            self._test_running = True
            self._test_thread = threading.Thread(target=self._run_plan_test_from_segment, args=(segments, from_segment_i), daemon=True)
            self._test_thread.start()
            return {"success": True, "message": f"已从段 {from_segment_i + 1} 重新开始测试", "progress": self._test_progress, "results": self._test_results}

        resume_from = max(int(progress.get("resume_from") or progress.get("completed_points") or 0), 0)
        try:
            self._test_results = self._copy_items_tail(existing, None)
        except Exception:
            self._test_results = existing[:]
        params = {"segments": segments, "resume_from": resume_from}
        _i2_prepare_slipway_debug_run(self, params, "plan")
        try:
            self._test_progress = _slipway_resume_progress_from_run(
                self,
                "plan",
                segments=segments,
                resume_from=resume_from,
                total_steps=len(_i2_build_plan_point_queue(params)),
            )
            _slipway_resume_save(self, self._test_progress)
        except Exception:
            pass
        self._test_running = True
        self._test_thread = threading.Thread(target=self._run_plan_test_resume, args=(segments, resume_from), daemon=True)
        self._test_thread.start()
        return {"success": True, "message": f"已从第 {resume_from} 点继续测试", "progress": self._test_progress, "results": self._test_results}

    return {"success": False, "message": "断点模式不支持续测"}


def _slipway_test_seed_progress_patch(self, progress=None):
    if not isinstance(progress, dict):
        return {"success": False, "message": "进度参数格式错误"}
    normalized = _slipway_resume_normalize_progress(self, progress)
    if not normalized:
        return {"success": False, "message": "进度为空"}
    try:
        self._test_progress = normalized
        results = normalized.get("results")
        if isinstance(results, list):
            self._test_results = self._copy_items_tail(results, None)
        _slipway_resume_prepare_i2_queue_from_progress(self, normalized)
    except Exception:
        pass
    _slipway_resume_save(self, normalized)
    return {"success": True, "progress": normalized}

# Keep backend resident caches conservative. Results with wave_b64 are large,
# and the browser/UI already keeps its own recent working set.
try:
    _runtime_module.SlipwayApiMixin.TEST_PROGRESS_RESULTS_LIMIT = min(
        int(getattr(_runtime_module.SlipwayApiMixin, "TEST_PROGRESS_RESULTS_LIMIT", 60) or 60),
        60,
    )
except Exception:
    pass
try:
    _runtime_module.SlipwayApiMixin.TEST_POSTRUN_RESULTS_LIMIT = min(
        int(getattr(_runtime_module.SlipwayApiMixin, "TEST_POSTRUN_RESULTS_LIMIT", 120) or 120),
        120,
    )
except Exception:
    pass
try:
    _runtime_module.SlipwayApiMixin.TEST_FAILED_POINTS_LIMIT = min(
        int(getattr(_runtime_module.SlipwayApiMixin, "TEST_FAILED_POINTS_LIMIT", 80) or 80),
        80,
    )
except Exception:
    pass

_runtime_module.SlipwayApiMixin._dbg = _dbg
_runtime_module.SlipwayApiMixin._get_slipway_soft_limit_mm = _get_slipway_soft_limit_mm
_runtime_module.SlipwayApiMixin.slipway_get_debug_log = slipway_get_debug_log
_runtime_module.SlipwayApiMixin.slipway_clear_debug_log = slipway_clear_debug_log
_runtime_module.SlipwayApiMixin.slipway_save_debug_log = slipway_save_debug_log
_runtime_module.SlipwayApiMixin._measure_int = staticmethod(_measure_int)
_runtime_module.SlipwayApiMixin._copy_items_tail = _copy_items_tail
_runtime_module.SlipwayApiMixin._is_simulation_mode = _is_simulation_mode
_runtime_module.SlipwayApiMixin._get_slipway_controller = _get_slipway_controller
_runtime_module.SlipwayApiMixin._get_rotary_controller = _get_rotary_controller
_runtime_module.SlipwayApiMixin._get_loop = _get_loop
_runtime_module.SlipwayApiMixin._run_async = _run_async
_runtime_module.SlipwayApiMixin._ui_notify = _ui_notify
_runtime_module.SlipwayApiMixin._build_test_progress_state = _build_test_progress_state
_runtime_module.SlipwayApiMixin._build_test_complete_payload = _build_test_complete_payload
_runtime_module.SlipwayApiMixin._trim_post_test_cache = _trim_post_test_cache
_runtime_module.SlipwayApiMixin._slipway_resume_load = _slipway_resume_load
_runtime_module.SlipwayApiMixin._slipway_resume_save = _slipway_resume_save
_runtime_module.SlipwayApiMixin._slipway_resume_update_live = _slipway_resume_update_live
_runtime_module.SlipwayApiMixin.test_get_progress = _slipway_test_get_progress_patch
_runtime_module.SlipwayApiMixin.test_resume = _slipway_test_resume_patch
_runtime_module.SlipwayApiMixin.test_seed_progress = _slipway_test_seed_progress_patch
_runtime_module.SlipwayApiMixin.test_clear_progress = _slipway_test_clear_progress_patch
if _ORIGINAL_DO_MEASURE_WITH_CHECK is not None:
    _runtime_module.SlipwayApiMixin._do_measure_with_check = _do_measure_with_check_i2_patch
if _ORIGINAL_SAVE_TEST_REPORT is not None:
    _runtime_module.SlipwayApiMixin._save_test_report = _save_test_report_i2_patch
if _ORIGINAL_TEST_START_ACCURACY is not None:
    _runtime_module.SlipwayApiMixin.test_start_accuracy = test_start_accuracy_i2_patch
if _ORIGINAL_TEST_START_PLAN is not None:
    _runtime_module.SlipwayApiMixin.test_start_plan = test_start_plan_i2_patch

# 挂 i2 调试库 RPC 方法 (前端 API.call('debug_db_*', ...) 可用)
_runtime_module.SlipwayApiMixin.debug_db_session_start          = debug_db_session_start
_runtime_module.SlipwayApiMixin.debug_db_session_end            = debug_db_session_end
_runtime_module.SlipwayApiMixin.debug_db_session_active         = debug_db_session_active
_runtime_module.SlipwayApiMixin.debug_db_session_list           = debug_db_session_list
_runtime_module.SlipwayApiMixin.debug_db_session_classify       = debug_db_session_classify
_runtime_module.SlipwayApiMixin.debug_db_session_classify_all   = debug_db_session_classify_all
_runtime_module.SlipwayApiMixin.debug_db_session_label_get      = debug_db_session_label_get
_runtime_module.SlipwayApiMixin.debug_db_session_label_set      = debug_db_session_label_set
_runtime_module.SlipwayApiMixin.debug_db_session_label_list_all = debug_db_session_label_list_all
_runtime_module.SlipwayApiMixin.debug_db_session_recent_projects = debug_db_session_recent_projects
_runtime_module.SlipwayApiMixin.debug_db_session_update_note    = debug_db_session_update_note
_runtime_module.SlipwayApiMixin.debug_db_session_update_project_name = debug_db_session_update_project_name
_runtime_module.SlipwayApiMixin.debug_db_session_delete         = debug_db_session_delete
_runtime_module.SlipwayApiMixin.debug_db_session_export         = debug_db_session_export
_runtime_module.SlipwayApiMixin.debug_db_sessions_export        = debug_db_sessions_export
_runtime_module.SlipwayApiMixin.debug_db_session_import         = debug_db_session_import
_runtime_module.SlipwayApiMixin.debug_db_query                  = debug_db_query
_runtime_module.SlipwayApiMixin.debug_db_get                    = debug_db_get
_runtime_module.SlipwayApiMixin.debug_db_get_range_snapshot     = debug_db_get_range_snapshot
_runtime_module.SlipwayApiMixin.debug_db_update                 = debug_db_update
_runtime_module.SlipwayApiMixin.debug_db_update_range_snapshot  = debug_db_update_range_snapshot
_runtime_module.SlipwayApiMixin.debug_db_delete                 = debug_db_delete
_runtime_module.SlipwayApiMixin.debug_db_export                 = debug_db_export
_runtime_module.SlipwayApiMixin.debug_db_query_fast_range       = debug_db_query_fast_range
_runtime_module.SlipwayApiMixin.debug_db_query_range_snapshots  = debug_db_query_range_snapshots
_runtime_module.SlipwayApiMixin.debug_db_query_device_info      = debug_db_query_device_info
_runtime_module.SlipwayApiMixin.debug_db_range_report_generate  = debug_db_range_report_generate
_runtime_module.SlipwayApiMixin.debug_db_range_report_export_csv = debug_db_range_report_export_csv
_runtime_module.SlipwayApiMixin.debug_open_path                 = debug_open_path
_runtime_module.SlipwayApiMixin.debug_db_export_fast_range      = debug_db_export_fast_range
_runtime_module.SlipwayApiMixin.debug_db_export_range_snapshots = debug_db_export_range_snapshots
_runtime_module.SlipwayApiMixin.debug_db_export_session_package = debug_db_export_session_package
_runtime_module.SlipwayApiMixin.debug_db_stats                  = debug_db_stats
_runtime_module.SlipwayApiMixin.debug_db_compare_batch          = debug_db_compare_batch
_runtime_module.SlipwayApiMixin.debug_db_replay                 = debug_db_replay
_runtime_module.SlipwayApiMixin.debug_db_replay_accum           = debug_db_replay_accum
_runtime_module.SlipwayApiMixin.debug_db_replay_recent          = debug_db_replay_recent
_runtime_module.SlipwayApiMixin.i2_algo_validation_sessions     = i2_algo_validation_sessions
_runtime_module.SlipwayApiMixin.i2_algo_validation_run          = i2_algo_validation_run
_runtime_module.SlipwayApiMixin.i2_algo_validation_start        = i2_algo_validation_start
_runtime_module.SlipwayApiMixin.i2_algo_validation_status       = i2_algo_validation_status
_runtime_module.SlipwayApiMixin.i2_algo_validation_task_list    = i2_algo_validation_task_list
_runtime_module.SlipwayApiMixin.i2_algo_validation_cancel       = i2_algo_validation_cancel
_runtime_module.SlipwayApiMixin.i2_data_import_preview          = i2_data_import_preview
_runtime_module.SlipwayApiMixin.i2_data_import_commit           = i2_data_import_commit
_runtime_module.SlipwayApiMixin.i2_algo_validation_detail       = i2_algo_validation_detail
_runtime_module.SlipwayApiMixin.i2_algo_validation_history_list = i2_algo_validation_history_list
_runtime_module.SlipwayApiMixin.i2_algo_validation_history_get  = i2_algo_validation_history_get
_runtime_module.SlipwayApiMixin.i2_algo_validation_history_save = i2_algo_validation_history_save
_runtime_module.SlipwayApiMixin.i2_algo_validation_history_delete = i2_algo_validation_history_delete
_runtime_module.SlipwayApiMixin.i2_algo_validation_history_pin  = i2_algo_validation_history_pin
_runtime_module.SlipwayApiMixin.i2_accuracy_fit_sessions        = i2_accuracy_fit_sessions
_runtime_module.SlipwayApiMixin.i2_stage_compare_data          = i2_stage_compare_data
_runtime_module.SlipwayApiMixin.i2_accuracy_fit_run             = i2_accuracy_fit_run
_runtime_module.SlipwayApiMixin.i2_accuracy_fit_detail          = i2_accuracy_fit_detail
_runtime_module.SlipwayApiMixin.i2_accuracy_workflow_run        = i2_accuracy_workflow_run
_runtime_module.SlipwayApiMixin.i2_accuracy_auto_workflow_run   = i2_accuracy_auto_workflow_run
_runtime_module.SlipwayApiMixin.i2_accuracy_formula_export      = i2_accuracy_formula_export
_runtime_module.SlipwayApiMixin.i2_accuracy_validate_formula    = i2_accuracy_validate_formula
_runtime_module.SlipwayApiMixin.i2_accuracy_apply_formula_to_core = i2_accuracy_apply_formula_to_core
_runtime_module.SlipwayApiMixin.i2_accuracy_apply_physical_alignment_to_core = i2_accuracy_apply_physical_alignment_to_core
_runtime_module.SlipwayApiMixin.algo_dll_status                 = algo_dll_status
_runtime_module.SlipwayApiMixin.algo_dll_reload                 = algo_dll_reload
_runtime_module.SlipwayApiMixin.algo_dll_build_i2               = algo_dll_build_i2
_runtime_module.SlipwayApiMixin.algo_archive_list               = algo_archive_list
_runtime_module.SlipwayApiMixin.algo_archive_save_current       = algo_archive_save_current
_runtime_module.SlipwayApiMixin.algo_archive_activate           = algo_archive_activate
_runtime_module.SlipwayApiMixin.algo_archive_restore_working    = algo_archive_restore_working
_runtime_module.SlipwayApiMixin.algo_archive_delete             = algo_archive_delete
_runtime_module.SlipwayApiMixin.algo_archive_update_meta        = algo_archive_update_meta
_runtime_module.SlipwayApiMixin.algo_archive_export             = algo_archive_export
_runtime_module.SlipwayApiMixin.algo_archive_open_dir           = algo_archive_open_dir
_runtime_module.SlipwayApiMixin.algo_archive_diff               = algo_archive_diff
_runtime_module.SlipwayApiMixin.algo_iter_testset_list          = algo_iter_testset_list
_runtime_module.SlipwayApiMixin.algo_iter_testset_get           = algo_iter_testset_get
_runtime_module.SlipwayApiMixin.algo_iter_testset_save          = algo_iter_testset_save
_runtime_module.SlipwayApiMixin.algo_iter_testset_delete        = algo_iter_testset_delete
_runtime_module.SlipwayApiMixin.algo_iter_regression_list       = algo_iter_regression_list
_runtime_module.SlipwayApiMixin.algo_iter_regression_run        = algo_iter_regression_run
_runtime_module.SlipwayApiMixin.algo_iter_regression_start      = algo_iter_regression_start
_runtime_module.SlipwayApiMixin.algo_iter_regression_status     = algo_iter_regression_status
_runtime_module.SlipwayApiMixin.algo_iter_regression_get        = algo_iter_regression_get
_runtime_module.SlipwayApiMixin.algo_iter_regression_delete     = algo_iter_regression_delete
_runtime_module.SlipwayApiMixin.algo_iter_ai_payload            = algo_iter_ai_payload
_runtime_module.SlipwayApiMixin.algo_train_pool_list            = algo_train_pool_list
_runtime_module.SlipwayApiMixin.algo_train_pool_get             = algo_train_pool_get
_runtime_module.SlipwayApiMixin.algo_train_pool_save            = algo_train_pool_save
_runtime_module.SlipwayApiMixin.algo_train_pool_delete          = algo_train_pool_delete
_runtime_module.SlipwayApiMixin.algo_train_pool_validate        = algo_train_pool_validate
_runtime_module.SlipwayApiMixin.algo_train_suggest_default      = algo_train_suggest_default
_runtime_module.SlipwayApiMixin.algo_train_pool_build           = algo_train_pool_build
_runtime_module.SlipwayApiMixin.algo_train_start                = algo_train_start
_runtime_module.SlipwayApiMixin.algo_train_status               = algo_train_status
_runtime_module.SlipwayApiMixin.algo_train_oneshot              = algo_train_oneshot

# 挂 IAP 烧录辅助 RPC (温柔释放/重接 i2 串口)
_runtime_module.SlipwayApiMixin.flash_helper_get_status         = flash_helper_get_status
_runtime_module.SlipwayApiMixin.flash_helper_release            = flash_helper_release
_runtime_module.SlipwayApiMixin.flash_helper_reclaim            = flash_helper_reclaim
_runtime_module.SlipwayApiMixin.slipway_measure_once_live       = slipway_measure_once_live

# ==================== 协议执行器集成 (M3 兼容桥) ====================

def protocol_measure_once(self, device_id, function, params=None, save_record=False):
    """
    使用协议执行器执行功能

    Args:
        device_id: 设备 ID，如 j5a10_f_1200m
        function: 功能名，如 range_snapshot, fast_range, device_info
        params: 额外参数
        save_record: 是否写入分类数据库，默认 False，避免临时测试污染数据

    Returns:
        标准结果字典
    """
    try:
        params = params if isinstance(params, dict) else {}
        def _try_attach_db_result(result_obj, payload_obj, log_func):
            try:
                db_result = log_func(payload_obj)
                if db_result and db_result.get("success"):
                    payload_obj["db_id"] = db_result.get("id")
                    payload_obj["saved"] = True
                    result_obj["db_id"] = db_result.get("id")
                    result_obj["saved"] = True
                else:
                    payload_obj["saved"] = False
                    result_obj["saved"] = False
                    result_obj["save_error"] = (db_result or {}).get("error") if isinstance(db_result, dict) else "save failed"
            except Exception as save_exc:
                payload_obj["saved"] = False
                result_obj["saved"] = False
                result_obj["save_error"] = str(save_exc)

        from core.serial_manager import serial_manager
        if not getattr(serial_manager, "is_connected", lambda: False)():
            return _serial_required_result(function, device_id)
        serial_info = _hub_serial_info(self)
        if function == "fast_range" and HAS_WEIYING_I2 and WeiyingI2FastRangeConfig is not None:
            timeout_ms = params.get("timeout_ms", 2000)
            cmd_hex = params.get("cmd_hex") or "55 AA 88 01 FF 00 01 89"
            cfg = WeiyingI2FastRangeConfig(
                cmd_hex=cmd_hex,
                timeout_ms=int(timeout_ms or 2000),
                max_d_len=int(params.get("max_d_len", 64) or 64),
                distance_scale_mm=float(params.get("distance_scale_mm", 100.0) or 100.0),
            )
            provider_result = weiying_i2_fast_range_measure_once(serial_manager, cfg)
            payload = dict(provider_result or {})
            payload = _merge_serial_device_context(payload, device_id, serial_info)
            payload = _i2_apply_protocol_context(payload, params, "fast_range", "fast_range")
            payload["success"] = bool(provider_result.get("success"))
            payload.setdefault("device_model", device_id)
            payload.setdefault("record_type", "fast_range")
            payload.setdefault("raw_hex", provider_result.get("raw_hex") or "")
            payload.setdefault("raw_response", payload.get("raw_hex", "").replace(" ", "").lower())
            payload["saved"] = False
            result = {
                "success": bool(provider_result.get("success")),
                "function": function,
                "device_id": device_id,
                "record_type": "fast_range",
                "source_tab": payload.get("source_tab"),
                "func_tab": payload.get("func_tab"),
                "result": payload,
                "raw_request": cmd_hex.replace(" ", "").lower(),
                "raw_response": payload.get("raw_response") or payload.get("raw_hex", "").replace(" ", "").lower(),
                "saved": False,
            }
            if not result["success"]:
                result["error"] = provider_result.get("error") or "fast_range provider failed"
                return result
            if save_record:
                from core.debug_db import log_fast_range
                _try_attach_db_result(result, payload, log_fast_range)
            return result

        if function == "legacy_wave" and HAS_WEIYING_I2 and WeiyingI2WaveConfig is not None:
            timeout_ms = params.get("timeout_ms", 5000)
            poll_hex = params.get("poll_hex") or "AA EE CC 02 00 00 00 00 BB FF"
            cfg = WeiyingI2WaveConfig(
                handshake_hex=str(params.get("handshake_hex") or "AA EE AF 00 00 00 00 00 BB FF"),
                poll_hex=str(poll_hex),
                timeout_ms=int(timeout_ms or 5000),
                handshake_timeout_ms=int(params.get("handshake_timeout_ms", 500) or 500),
                send_handshake=_i2_as_bool(params.get("send_handshake"), False),
                require_handshake_ack=_i2_as_bool(params.get("require_handshake_ack"), False),
                stage=int(params.get("stage", 2) or 2),
                max_d_len=int(params.get("max_d_len", 4096) or 4096),
                distance_scale_mm=float(params.get("distance_scale_mm", 100.0) or 100.0),
            )
            provider_result = weiying_i2_wave_measure_once(serial_manager, cfg)
            payload = dict(provider_result or {})
            payload = _merge_serial_device_context(payload, device_id, serial_info)
            payload = _i2_apply_protocol_context(payload, params, "forceStage100", "forceStage100")
            payload["func_tab"] = "range_snapshot"
            payload["success"] = bool(provider_result.get("success"))
            payload.setdefault("device_model", device_id)
            payload["record_type"] = "forceStage100"
            payload["function_name"] = "legacy_wave"
            payload.setdefault("note", "force-stage regression: one 100-acc waveform")
            payload.setdefault("raw_hex", provider_result.get("raw_hex") or "")
            payload["saved"] = False
            result = {
                "success": bool(provider_result.get("success")),
                "function": function,
                "device_id": device_id,
                "source_tab": payload.get("source_tab"),
                "func_tab": payload.get("func_tab"),
                "record_type": payload.get("record_type"),
                "result": payload,
                "raw_request": poll_hex.replace(" ", "").lower(),
                "raw_response": payload.get("raw_hex", "").replace(" ", "").lower(),
                "saved": False,
            }
            if not result["success"]:
                result["error"] = provider_result.get("error") or "legacy_wave provider failed"
                return result
            if save_record:
                from core.debug_db import log_range_snapshot
                _try_attach_db_result(result, payload, log_range_snapshot)
            return result

        if function == "range_snapshot" and HAS_WEIYING_I2 and WeiyingI2CompactConfig is not None:
            timeout_ms = params.get("timeout_ms", 5000)
            cmd_hex = params.get("cmd_hex") or "AA BB 02 00 00 00 00 00 BB AA"
            cfg = WeiyingI2CompactConfig(
                cmd_hex=cmd_hex,
                timeout_ms=int(timeout_ms or 5000),
                max_d_len=int(params.get("max_d_len", 2048) or 2048),
                distance_scale_mm=float(params.get("distance_scale_mm", 100.0) or 100.0),
            )
            provider_result = weiying_i2_compact_measure_once(serial_manager, cfg)
            payload = dict(provider_result or {})
            payload = _merge_serial_device_context(payload, device_id, serial_info)
            payload = _i2_apply_protocol_context(payload, params, "range_snapshot", "range_snapshot")
            payload["success"] = bool(provider_result.get("success"))
            payload.setdefault("device_model", device_id)
            payload.setdefault("record_type", "range_snapshot")
            payload.setdefault("raw_hex", provider_result.get("raw_hex") or "")
            payload["saved"] = False
            result = {
                "success": bool(provider_result.get("success")),
                "function": function,
                "device_id": device_id,
                "source_tab": payload.get("source_tab"),
                "func_tab": payload.get("func_tab"),
                "record_type": payload.get("record_type"),
                "result": payload,
                "raw_request": cmd_hex.replace(" ", "").lower(),
                "raw_response": payload.get("raw_hex", "").replace(" ", "").lower(),
                "saved": False,
            }
            if not result["success"]:
                result["error"] = provider_result.get("error") or "range_snapshot provider failed"
                return result
            if save_record:
                from core.debug_db import log_range_snapshot
                _try_attach_db_result(result, payload, log_range_snapshot)
            return result

        from core.protocol.managed_protocol_runner import run_protocol_function

        def serial_write_read(tx: bytes, cmd_config=None, parse_func=None) -> bytes:
            """串口读写包装"""
            if hasattr(serial_manager, "write_and_wait"):
                timeout_ms = params.get("timeout_ms", 500)
                try:
                    timeout_s = max(0.05, float(timeout_ms) / 1000.0)
                except Exception:
                    timeout_s = 0.5
                if parse_func is not None:
                    return serial_manager.write_and_wait(tx, timeout=timeout_s, parse_func=parse_func) or b""
                return serial_manager.write_and_wait(tx, timeout=timeout_s) or b""
            serial_manager.write(tx)
            deadline = time.monotonic() + max(0.05, float(params.get("timeout_ms", 500)) / 1000.0)
            raw = bytearray()
            reader = getattr(serial_manager, "read_all", None)
            while time.monotonic() < deadline:
                chunk = reader() if callable(reader) else b""
                if chunk:
                    raw.extend(chunk)
                    if parse_func is not None and parse_func(bytes(raw)):
                        return bytes(raw)
                time.sleep(0.005)
            return bytes(raw)

        result = run_protocol_function(
            device_id=device_id,
            function=function,
            params=params,
            serial_write_read_func=serial_write_read,
            auto_bind_device_info=(function != "device_info")
        )
        raw_response = result.get("raw_response")
        if result.get("success") and function in {"fast_range", "range_snapshot", "device_info"} and not raw_response:
            result = dict(result)
            result["success"] = False
            result["saved"] = False
            result["error"] = result.get("error") or "未收到协议响应，未入库"
            payload = dict(result.get("result") or {})
            payload["success"] = False
            payload["saved"] = False
            payload.setdefault("device_model", device_id)
            payload["raw_hex"] = raw_response or ""
            result["result"] = payload
            return result
        if result.get("success"):
            payload = dict(result.get("result") or {})
            payload["success"] = True
            payload = _merge_serial_device_context(payload, device_id, serial_info)
            payload = _i2_apply_protocol_context(payload, params, function, function)
            payload["raw_hex"] = result.get("raw_response")
            payload["saved"] = False
            if save_record:
                if function == "fast_range":
                    from core.debug_db import log_fast_range
                    _try_attach_db_result(result, payload, log_fast_range)
                elif function == "range_snapshot":
                    from core.debug_db import log_range_snapshot
                    _try_attach_db_result(result, payload, log_range_snapshot)
                elif function == "device_info":
                    from core.debug_db import log_device_info
                    _try_attach_db_result(result, payload, log_device_info)
            else:
                result["saved"] = False
            result["result"] = payload
        return result
    except Exception as e:
        logger.error(f"协议执行器测距失败: {e}", exc_info=True)
        return {
            "success": False,
            "error": str(e),
            "function": function,
            "device_id": device_id
        }

_runtime_module.SlipwayApiMixin.protocol_measure_once = protocol_measure_once


# ==================== 流式连续测距 (i2 0x89 / 0x8E) ====================
# 全局控制器单例: 同一时刻只允许一个串口 + 一个连续测距会话
_RANGE_CONTINUOUS_LOCK = threading.Lock()
_RANGE_CONTINUOUS_CTRL = None
_RANGE_CONTINUOUS_FRAMES = []   # 待消费的帧, 前端 polling 拉走
_RANGE_CONTINUOUS_FRAMES_MAX = 200


def _range_continuous_on_frame(parsed):
    """收到一帧的回调, 推到队列, 等前端 polling 取走."""
    global _RANGE_CONTINUOUS_FRAMES
    try:
        item = dict(parsed or {})
        item["recv_ts"] = time.time()
        with _RANGE_CONTINUOUS_LOCK:
            _RANGE_CONTINUOUS_FRAMES.append(item)
            # 限制队列长度, 防止前端长时间不 poll 时内存膨胀
            if len(_RANGE_CONTINUOUS_FRAMES) > _RANGE_CONTINUOUS_FRAMES_MAX:
                _RANGE_CONTINUOUS_FRAMES = _RANGE_CONTINUOUS_FRAMES[-_RANGE_CONTINUOUS_FRAMES_MAX:]
    except Exception:
        pass


def range_continuous_start(self, device_id=None):
    """启动 i2 0x89 流式连续测距. MCU 自己按节奏推帧, 上位机不再轮询发命令.

    返回: {success, started_at, error?}
    """
    if WeiyingI2ContinuousMeasure is None:
        return {"success": False, "error": "weiying_i2 provider 未加载"}
    global _RANGE_CONTINUOUS_CTRL, _RANGE_CONTINUOUS_FRAMES
    serial_manager = getattr(self, "serial_manager", None)
    if serial_manager is None:
        try:
            from core.serial_manager import serial_manager  # type: ignore
        except Exception:
            serial_manager = None
    if serial_manager is None:
        return {"success": False, "error": "无法获取 serial_manager"}
    with _RANGE_CONTINUOUS_LOCK:
        if _RANGE_CONTINUOUS_CTRL is not None and _RANGE_CONTINUOUS_CTRL.is_running():
            return {"success": False, "error": "连续测距已在运行"}
        _RANGE_CONTINUOUS_FRAMES = []
        ctrl = WeiyingI2ContinuousMeasure(
            serial_manager,
            on_frame=_range_continuous_on_frame,
            distance_scale_mm=100.0,
        )
        r = ctrl.start()
        if r.get("success"):
            _RANGE_CONTINUOUS_CTRL = ctrl
        return r


def range_continuous_status(self, drain_frames=True):
    """查询连续测距运行状态 + 拿走累积的帧.

    drain_frames=True 时把队列里的帧返回并清空, False 只看不拿.
    返回: {success, running, stats, frames: [...], drained}
    """
    global _RANGE_CONTINUOUS_FRAMES
    with _RANGE_CONTINUOUS_LOCK:
        ctrl = _RANGE_CONTINUOUS_CTRL
        running = bool(ctrl and ctrl.is_running())
        stats = ctrl.get_stats() if ctrl else {}
        if drain_frames:
            frames = _RANGE_CONTINUOUS_FRAMES
            _RANGE_CONTINUOUS_FRAMES = []
        else:
            frames = list(_RANGE_CONTINUOUS_FRAMES)
    return {
        "success": True,
        "running": running,
        "stats": stats,
        "frames": frames,
        "drained": bool(drain_frames),
    }


def range_continuous_stop(self):
    """停止流式连续测距 (发 0x8E)."""
    global _RANGE_CONTINUOUS_CTRL
    with _RANGE_CONTINUOUS_LOCK:
        ctrl = _RANGE_CONTINUOUS_CTRL
        if ctrl is None:
            return {"success": True, "running": False, "note": "已停止"}
        r = ctrl.stop()
        _RANGE_CONTINUOUS_CTRL = None
        return r


_runtime_module.SlipwayApiMixin.range_continuous_start  = range_continuous_start
_runtime_module.SlipwayApiMixin.range_continuous_status = range_continuous_status
_runtime_module.SlipwayApiMixin.range_continuous_stop   = range_continuous_stop


# ==================== F7 设备扫描 (cal_auto_scan) ====================
# 前端 device_hub.js / calibration_v2.js 调 API.call('cal_auto_scan', baud, bridge_port)
# 协议: TX = AA EE F7 00 00 00 00 F7 BB FF (10字节)
#       RX = AA FE F7 30 [48字节info] XOR BB FF (55字节)

_F7_TX = bytes.fromhex("AA EE F7 00 00 00 00 F7 BB FF")
_F7_RX_HEAD = b"\xAA\xFE\xF7"
_F7_RX_LEN = 55


def _f7_parse_response(buf):
    """从 buf 里抽 55 字节 F7 响应; 返回 (frame, leftover)."""
    if not buf:
        return None, buf
    idx = buf.find(_F7_RX_HEAD)
    if idx < 0:
        return None, buf[-2:] if len(buf) > 2 else buf
    if len(buf) - idx < _F7_RX_LEN:
        return None, buf[idx:]
    candidate = buf[idx:idx + _F7_RX_LEN]
    if candidate[3] != 48 or candidate[-2:] != b"\xBB\xFF":
        return None, buf[idx + 1:]
    # XOR check follows device protocol JSON:
    # scope bytes [2..51], checksum at [52], footer at [53..54].
    xor_val = 0
    for b in candidate[2:52]:
        xor_val ^= b
    if xor_val != candidate[52]:
        return None, buf[idx + 1:]
    return candidate, buf[idx + _F7_RX_LEN:]


def _f7_decode_info(frame):
    """Decode the 48-byte binary F7 device-info payload."""
    if len(frame) < _F7_RX_LEN:
        return {}
    info = frame[4:4 + 48]

    def _ascii_or_hex(raw):
        try:
            txt = raw.rstrip(b"\x00").decode("ascii", errors="replace").strip()
            return txt or raw.hex(" ").upper()
        except Exception:
            return raw.hex(" ").upper()

    def _u16(offset):
        try:
            return int.from_bytes(info[offset:offset + 2], "little")
        except Exception:
            return 0

    def _u32(offset):
        try:
            return int.from_bytes(info[offset:offset + 4], "little")
        except Exception:
            return 0

    try:
        device_id = int.from_bytes(info[0:4], "little")
    except Exception:
        device_id = 0

    model = _ascii_or_hex(info[12:28])
    hw_version = _u16(4)
    sw_version = _u16(6)
    boot_version = _u16(8)
    flash_size = _u32(28)
    app_start = _u32(32)
    app_max_size = _u32(36)
    app_actual_size = _u32(40)
    app_crc = _u32(44)

    return {
        "device_id_hex": f"{device_id:08X}",
        "device_id_int": device_id,
        "device_id": f"{device_id:08X}",
        "uid": f"{device_id:08X}",
        "mcu_uid": device_id,
        "hw_version": hw_version,
        "hardware_version": hw_version,
        "sw_version": sw_version,
        "software_version": sw_version,
        "boot_version": boot_version,
        "bl_version": boot_version,
        "model": model,
        "model_name": model,
        "device_model": model,
        "flash_size": flash_size,
        "app_start": app_start,
        "app_start_hex": f"0x{app_start:08X}",
        "app_max_size": app_max_size,
        "app_actual_size": app_actual_size,
        "app_size": app_actual_size,
        "app_crc": f"{app_crc:08X}",
        "crc": f"{app_crc:08X}",
        "firmware_crc": f"{app_crc:08X}",
        "raw_hex": info.hex(" ").upper(),
    }


def _f7_probe_one_port(port_name, baud=115200, timeout_s=0.3):
    """向单个串口发 F7, 等响应. 返回 (ok, info_or_error)."""
    try:
        import serial as _serial  # pyserial
    except Exception as exc:
        return False, f"pyserial 未安装: {exc}"
    try:
        with _serial.Serial(port_name, baudrate=int(baud or 115200), timeout=float(timeout_s)) as ser:
            ser.reset_input_buffer()
            ser.write(_F7_TX)
            ser.flush()
            buf = b""
            deadline = time.monotonic() + float(timeout_s)
            while time.monotonic() < deadline:
                chunk = ser.read(64)
                if chunk:
                    buf += chunk
                    frame, _leftover = _f7_parse_response(buf)
                    if frame:
                        info = _f7_decode_info(frame)
                        info["port"] = port_name
                        info["baud"] = int(baud or 115200)
                        return True, info
                else:
                    # 短歇一下, 让设备有时间回包
                    time.sleep(0.01)
            return False, "超时未收到 F7 响应"
    except Exception as exc:
        return False, f"打开/读取失败: {exc}"


def cal_auto_scan(self, baud=115200, bridge_port=""):
    """F7 设备识别协议自动扫描所有 COM 口 (上位机扫描兼容).

    步骤:
      1. 列出所有 COM 口
      2. 跳过 bridge_port 自身 (TCP 桥接的本地虚拟口)
      3. 每个口: 发 AA EE F7 ... → 等 55 字节 AA FE F7 30 ... 响应
      4. 解析出 device_id / hw_ver / sw_ver / model 等

    返回: {success, devices: [{port, device_id_hex, model, ...}], scanned: [..]}
    """
    try:
        from serial.tools import list_ports
    except Exception as exc:
        return {"success": False, "error": f"pyserial 未安装: {exc}", "devices": [], "scanned": []}
    bridge = (bridge_port or "").strip()
    found = []
    scanned = []
    failed = []
    for p in list_ports.comports():
        port_name = p.device
        if not port_name:
            continue
        if bridge and port_name.lower() == bridge.lower():
            continue
        scanned.append(port_name)
        ok, info = _f7_probe_one_port(port_name, baud=baud, timeout_s=0.3)
        if ok and isinstance(info, dict):
            # 友好显示
            info["description"] = p.description
            info["hwid"] = p.hwid
            found.append(info)
        else:
            failed.append({"port": port_name, "error": str(info)})
    return {
        "success": True,
        "devices": found,
        "scanned": scanned,
        "failed": failed,
        "device_count": len(found),
    }


_runtime_module.SlipwayApiMixin.cal_auto_scan = cal_auto_scan


# 进程启动即初始化 schema, 后续 log_measure 不再有 first-call 延迟
try:
    from core import debug_db as _ddb_init
    _ddb_init.init_schema()
except Exception:
    pass

export_runtime_symbols(globals(), _runtime_module)
