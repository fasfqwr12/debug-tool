from __future__ import annotations

import base64
import ctypes
import difflib
import gc
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import time
from ctypes import POINTER, Structure, c_char_p, c_float, c_int32, c_uint16
from pathlib import Path
from threading import Lock
from typing import Any, Dict, List, Optional

from core.i2_algo_storage import ALGO_REGISTRY_PATH


class MeasPipeOut(Structure):
    _fields_ = [
        ("reject_code", c_int32),
        ("algo_detected", c_int32),
        ("stage_id", c_int32),
        ("cycles_used", c_int32),
        ("cycles_accepted", c_int32),
        ("cum_acc", c_int32),
        ("final_score", c_int32),
        ("peak_bin", c_float),
        ("pulse_width", c_float),
        ("snr_db", c_float),
        ("uncal_dist_mm", c_int32),
        ("cal_dist_mm", c_int32),
        ("tracker_locked", c_int32),
        ("tracker_fail_reason", c_int32),
        ("tracker_x_cm", c_float),
        ("tracker_v_cm_s", c_float),
    ]


class I2WaveOut(Structure):
    _fields_ = [
        ("reject_code", c_int32),
        ("stage_id", c_int32),
        ("wave_count", c_int32),
        ("baseline", c_int32),
        ("noise_min", c_int32),
        ("noise_max", c_int32),
        ("peak_index", c_int32),
        ("peak_val", c_int32),
        ("amplitude", c_int32),
        ("front_x10", c_int32),
        ("pulse_width", c_int32),
        ("uncal_dist_mm", c_int32),
        ("cal_dist_mm", c_int32),
        ("score", c_int32),
        ("snr_x100", c_int32),
        ("drift", c_int32),
        ("early_stop_idx", c_int32),
        ("quality_x1000", c_int32),
        ("noise_med", c_int32),
        ("noise_mad", c_int32),
        ("noise_sigma_x100", c_int32),
        ("signal_margin", c_int32),
        ("adaptive_thr", c_int32),
        ("z_like_x100", c_int32),
        ("signal_gate", c_int32),
        ("shape_gate", c_int32),
        ("final_gate", c_int32),
        ("reject_reason", c_int32),
        ("saturation", c_int32),
        ("peak_x10", c_int32),
        ("cfd_x10", c_int32),
        ("centroid_x10", c_int32),
        ("pickoff_x10", c_int32),
        ("candidate_count", c_int32),
        ("selected_candidate", c_int32),
        ("candidate_score", c_int32),
        ("candidate_prominence", c_int32),
        ("candidate_width_x100", c_int32),
        ("multi_peak_ratio_x100", c_int32),
        ("confidence_x100", c_int32),
        ("pickoff_method", c_int32),
        ("ncc_x10000", c_int32),
        ("cand_idx", c_int32 * 4),
        ("cand_val", c_int32 * 4),
        ("cand_margin", c_int32 * 4),
        ("cand_z_x100", c_int32 * 4),
        ("cand_prominence", c_int32 * 4),
        ("cand_width_x100", c_int32 * 4),
        ("cand_score", c_int32 * 4),
        ("cand_margin_ratio_x100", c_int32 * 4),
        ("cand_pk_amp", c_int32 * 4),
    ]


class I2AccumMonitor(Structure):
    _fields_ = [
        ("initialized", c_int32),
        ("seg_count", c_int32),
        ("anchor_peak_idx", c_int32),
        ("last_peak_idx", c_int32),
        ("stable_count", c_int32),
        ("best_score", c_int32),
        ("last_score", c_int32),
        ("last_multi_peak_ratio_x100", c_int32),
        ("reject_reason", c_int32),
        ("lock_count", c_int32),
        ("lock_last_peak_idx", c_int32),
        ("amp_track_peak_idx", c_int32),
        ("amp_track_age", c_int32),
        ("amp_track_hit_count", c_int32),
        ("amp_track_tail_count", c_int32),
        ("amp_track_first_margin", c_int32),
        ("amp_track_last_margin", c_int32),
        ("amp_track_first_peak_val", c_int32),
        ("amp_track_last_peak_val", c_int32),
        ("amp_track_positive_growth", c_int32),
        ("amp_track_negative_growth", c_int32),
        ("amp_track_last_delta", c_int32),
        ("amp_track_delta_sum", c_int32),
        ("amp_track_delta_diff_sum", c_int32),
        ("amp_score_consistency", c_int32),
        ("amp_score_trend", c_int32),
        ("amp_score_dominance", c_int32),
        ("amp_score_z", c_int32),
        ("amp_track_score", c_int32),
        ("pk_peak_idx", c_int32 * 8),
        ("pk_peak_min", c_int32 * 8),
        ("pk_peak_max", c_int32 * 8),
        ("pk_age", c_int32 * 8),
        ("pk_hit_count", c_int32 * 8),
        ("pk_tail_count", c_int32 * 8),
        ("pk_first_margin", c_int32 * 8),
        ("pk_last_margin", c_int32 * 8),
        ("pk_first_peak_val", c_int32 * 8),
        ("pk_last_peak_val", c_int32 * 8),
        ("pk_positive_growth", c_int32 * 8),
        ("pk_valid_hit_count", c_int32 * 8),
        ("pk_valid_tail_count", c_int32 * 8),
        ("pk_last_delta", c_int32 * 8),
        ("pk_delta_sum", c_int32 * 8),
        ("pk_delta_diff_sum", c_int32 * 8),
        ("pk_last_z_x100", c_int32 * 8),
        ("pk_last_width_x100", c_int32 * 8),
        ("pk_last_prominence", c_int32 * 8),
        ("pk_quality_sum", c_int32 * 8),
        ("pk_last_quality", c_int32 * 8),
        ("pk_last_horizontal_gap", c_int32 * 8),
        ("pk_score", c_int32 * 8),
        ("pk_best_slot", c_int32),
        ("pk_second_slot", c_int32),
        ("pk_best_score", c_int32),
        ("pk_second_score", c_int32),
        ("pk_score_gap", c_int32),
        ("pk_score_ratio_x100", c_int32),
    ]


class I2AccumStep(Structure):
    _fields_ = [
        ("seg_idx", c_int32),
        ("acc_total", c_int32),
        ("decision", c_int32),
        ("decision_reason", c_int32),
        ("peak_idx", c_int32),
        ("peak_val", c_int32),
        ("front_x10", c_int32),
        ("score", c_int32),
        ("candidate_count", c_int32),
        ("multi_peak_ratio_x100", c_int32),
        ("drift_from_anchor", c_int32),
        ("score_delta", c_int32),
        ("stable_count", c_int32),
        ("reject_code", c_int32),
        ("amp_score_consistency", c_int32),
        ("amp_score_trend", c_int32),
        ("amp_score_dominance", c_int32),
        ("amp_score_z", c_int32),
        ("amp_track_score", c_int32),
        ("pk_best_peak_idx", c_int32),
        ("pk_best_score", c_int32),
        ("pk_second_peak_idx", c_int32),
        ("pk_second_score", c_int32),
        ("pk_score_gap", c_int32),
        ("pk_score_ratio_x100", c_int32),
    ]


I2_DLL_PATH = Path(__file__).resolve().parent / "algo_c" / "build" / "i2_wave_replay.dll"
I2_ALGO_SOURCE_DIR = Path(__file__).resolve().parent / "algo_c" / "i2_wave_replay"
I2_ALGO_REGISTRY_PATH = ALGO_REGISTRY_PATH
I2_ALGO_SOURCE_FILES = [
    I2_ALGO_SOURCE_DIR / "i2_tof_algo_core.c",
    I2_ALGO_SOURCE_DIR / "i2_tof_algo_core.h",
    I2_ALGO_SOURCE_DIR / "i2_wave_replay.c",
    I2_ALGO_SOURCE_DIR / "i2_wave_replay.h",
]

DLL_CANDIDATES = [
    Path(
        r"E:\tof\J5A90-1200S_refactor\J5A90-1200S\MCU_研发_YUAN_F_9501-000-01981_J5A90-1400-1200S(北京三盟1.8毫弧度 ) - v0.1.1\sim\algo_c\build\meas_pipeline.dll"
    ),
    Path(
        r"E:\tof\J5A90-1200S\J5A90-1200S\MCU_研发_YUAN_F_9501-000-01981_J5A90-1400-1200S(北京三盟1.8毫弧度 ) - v0.1.1\sim\algo_c\build\meas_pipeline.dll"
    ),
]

_DLL_LOCK = Lock()
_DLL = None
_DLL_PATH: Optional[Path] = None
_DLL_VERSION = ""
_I2_DLL = None
_I2_DLL_VERSION = ""
_I2_DLL_SUMMARY = ""
_I2_DLL_BUILD_STAMP = ""
_I2_DLL_ABI_VERSION = 0
_I2_DLL_PROFILE_ID = ""
_I2_DLL_VALIDATION_ID = ""
_I2_DLL_TRACEABILITY = ""
_I2_DLL_RUNTIME_PATH: Optional[Path] = None
_I2_DLL_LOADED_AT = 0.0


def _decode_c_string(raw: Any) -> str:
    return raw.decode("utf-8", errors="replace") if raw else ""


def _try_bind_cstr(lib: Any, name: str) -> None:
    try:
        fn = getattr(lib, name)
        fn.restype = c_char_p
        fn.argtypes = []
    except AttributeError:
        pass


def i2_algo_source_hash() -> Dict[str, Any]:
    digest = hashlib.sha256()
    files: List[Dict[str, Any]] = []
    for path in I2_ALGO_SOURCE_FILES:
        item: Dict[str, Any] = {"path": str(path), "exists": path.exists()}
        if path.exists():
            data = path.read_bytes()
            file_hash = hashlib.sha256(data).hexdigest()
            item.update({"sha256": file_hash, "bytes": len(data)})
            digest.update(path.name.encode("utf-8"))
            digest.update(b"\0")
            digest.update(data)
        files.append(item)
    return {"sha256": digest.hexdigest(), "files": files}


def append_i2_algo_registry(record: Dict[str, Any], registry_path: Optional[Path] = None) -> Dict[str, Any]:
    path = registry_path or I2_ALGO_REGISTRY_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(record or {})
    payload.setdefault("created_at", time.strftime("%Y-%m-%d %H:%M:%S"))
    payload.setdefault("registry_schema", 1)
    status = algo_dll_status()
    payload.setdefault("algo", {
        "version": status.get("i2_version"),
        "summary": status.get("i2_summary"),
        "profile_id": status.get("i2_profile_id"),
        "validation_id": status.get("i2_validation_id"),
        "traceability": status.get("i2_traceability"),
        "build_stamp": status.get("i2_build_stamp"),
        "abi_version": status.get("i2_abi_version"),
        "source_hash": status.get("i2_source_hash"),
    })
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
    return {"success": True, "path": str(path), "record": payload}


def _decode_wave_b64(wave_b64: str) -> List[int]:
    raw = base64.b64decode(wave_b64)
    n = len(raw) // 2
    if n <= 0:
        return []
    return list(struct.unpack(f">{n}H", raw[: n * 2]))


def _strip_wave_meta_words(wave: List[int], result: Dict[str, Any]) -> List[int]:
    if not isinstance(wave, list) or len(wave) <= 2:
        return wave
    try:
        freq_raw = int(result.get("freq_raw") or 0)
        add_num_wave = int(result.get("add_num_wave") or 0)
    except Exception:
        return wave
    if freq_raw > 0 and add_num_wave > 0 and wave[0] == freq_raw and wave[1] == add_num_wave:
        return wave[2:]
    return wave


def _find_dll() -> Optional[Path]:
    for path in DLL_CANDIDATES:
        if path.exists():
            return path
    return None


def _load_dll():
    global _DLL, _DLL_PATH, _DLL_VERSION
    with _DLL_LOCK:
        if _DLL is not None:
            return _DLL, _DLL_PATH, _DLL_VERSION
        dll_path = _find_dll()
        if dll_path is None:
            raise FileNotFoundError("meas_pipeline.dll not found in configured candidates")
        lib = ctypes.CDLL(str(dll_path))
        lib.meas_pipeline_reset.restype = None
        lib.meas_pipeline_reset.argtypes = []
        lib.meas_pipeline_run_frame.restype = None
        lib.meas_pipeline_run_frame.argtypes = [
            POINTER(c_uint16),
            c_uint16,
            c_float,
            POINTER(MeasPipeOut),
        ]
        lib.meas_pipeline_out_size.restype = c_int32
        lib.meas_pipeline_out_size.argtypes = []
        lib.meas_pipeline_version.restype = c_char_p
        lib.meas_pipeline_version.argtypes = []

        c_size = int(lib.meas_pipeline_out_size())
        py_size = ctypes.sizeof(MeasPipeOut)
        if c_size != py_size:
            raise RuntimeError(f"meas_pipe_out_t size mismatch: C={c_size}, Python={py_size}")

        version_raw = lib.meas_pipeline_version()
        _DLL_VERSION = version_raw.decode("utf-8", errors="replace") if version_raw else ""
        _DLL = lib
        _DLL_PATH = dll_path
        return _DLL, _DLL_PATH, _DLL_VERSION


def _load_i2_dll():
    global _I2_DLL, _I2_DLL_VERSION, _I2_DLL_SUMMARY, _I2_DLL_BUILD_STAMP, _I2_DLL_ABI_VERSION
    global _I2_DLL_PROFILE_ID, _I2_DLL_VALIDATION_ID, _I2_DLL_TRACEABILITY
    global _I2_DLL_RUNTIME_PATH, _I2_DLL_LOADED_AT
    with _DLL_LOCK:
        if _I2_DLL is not None:
            return _I2_DLL, _I2_DLL_RUNTIME_PATH or I2_DLL_PATH, _I2_DLL_VERSION
        if not I2_DLL_PATH.exists():
            raise FileNotFoundError(f"i2_wave_replay.dll not found: {I2_DLL_PATH}")
        runtime_dir = I2_DLL_PATH.parent / "runtime"
        runtime_dir.mkdir(parents=True, exist_ok=True)
        runtime_path = runtime_dir / f"i2_wave_replay_{int(time.time() * 1000)}_{os.getpid()}.dll"
        shutil.copy2(I2_DLL_PATH, runtime_path)
        lib = ctypes.CDLL(str(runtime_path))
        lib.i2_wave_replay_run.restype = None
        lib.i2_wave_replay_run.argtypes = [
            POINTER(c_uint16),
            c_uint16,
            POINTER(I2WaveOut),
        ]
        try:
            lib.i2_wave_replay_post_accept_refine.restype = c_int32
            lib.i2_wave_replay_post_accept_refine.argtypes = [
                POINTER(c_uint16),
                c_uint16,
                POINTER(I2WaveOut),
            ]
        except AttributeError:
            pass
        lib.i2_wave_replay_out_size.restype = c_int32
        lib.i2_wave_replay_out_size.argtypes = []
        lib.i2_wave_replay_version.restype = c_char_p
        lib.i2_wave_replay_version.argtypes = []
        try:
            lib.i2_wave_replay_summary.restype = c_char_p
            lib.i2_wave_replay_summary.argtypes = []
        except AttributeError:
            pass
        try:
            lib.i2_wave_replay_build_stamp.restype = c_char_p
            lib.i2_wave_replay_build_stamp.argtypes = []
        except AttributeError:
            pass
        try:
            lib.i2_wave_replay_abi_version.restype = c_int32
            lib.i2_wave_replay_abi_version.argtypes = []
        except AttributeError:
            pass
        _try_bind_cstr(lib, "i2_wave_replay_profile_id")
        _try_bind_cstr(lib, "i2_wave_replay_validation_id")
        _try_bind_cstr(lib, "i2_wave_replay_traceability")
        lib.i2_wave_replay_last_trace.restype = c_char_p
        lib.i2_wave_replay_last_trace.argtypes = []
        lib.i2_wave_replay_set_filter_mode.restype = None
        lib.i2_wave_replay_set_filter_mode.argtypes = [c_int32]
        lib.i2_wave_replay_get_filter_mode.restype = c_int32
        lib.i2_wave_replay_get_filter_mode.argtypes = []
        lib.i2_wave_replay_filter_mode_name.restype = c_char_p
        lib.i2_wave_replay_filter_mode_name.argtypes = []
        try:
            lib.i2_wave_replay_set_runtime_context.restype = None
            lib.i2_wave_replay_set_runtime_context.argtypes = [c_int32, c_int32]
        except AttributeError:
            pass
        try:
            lib.i2_wave_replay_get_runtime_stage_id.restype = c_int32
            lib.i2_wave_replay_get_runtime_stage_id.argtypes = []
        except AttributeError:
            pass
        try:
            lib.i2_wave_replay_get_runtime_freq_raw.restype = c_int32
            lib.i2_wave_replay_get_runtime_freq_raw.argtypes = []
        except AttributeError:
            pass
        try:
            lib.i2_wave_replay_set_runtime_pulse_width.restype = None
            lib.i2_wave_replay_set_runtime_pulse_width.argtypes = [c_int32]
        except AttributeError:
            pass
        try:
            lib.i2_wave_replay_get_runtime_pulse_width.restype = c_int32
            lib.i2_wave_replay_get_runtime_pulse_width.argtypes = []
        except AttributeError:
            pass
        try:
            lib.i2_wave_replay_set_runtime_add_num_wave.restype = None
            lib.i2_wave_replay_set_runtime_add_num_wave.argtypes = [c_int32]
        except AttributeError:
            pass
        try:
            lib.i2_wave_replay_get_runtime_add_num_wave.restype = c_int32
            lib.i2_wave_replay_get_runtime_add_num_wave.argtypes = []
        except AttributeError:
            pass
        lib.i2_wave_replay_accum_monitor_reset.restype = None
        lib.i2_wave_replay_accum_monitor_reset.argtypes = [POINTER(I2AccumMonitor)]
        lib.i2_wave_replay_accum_monitor_update.restype = None
        lib.i2_wave_replay_accum_monitor_update.argtypes = [
            POINTER(I2AccumMonitor),
            POINTER(I2WaveOut),
            c_int32,
            c_int32,
            POINTER(I2AccumStep),
        ]
        lib.i2_wave_replay_accum_monitor_size.restype = c_int32
        lib.i2_wave_replay_accum_monitor_size.argtypes = []
        lib.i2_wave_replay_accum_step_size.restype = c_int32
        lib.i2_wave_replay_accum_step_size.argtypes = []

        c_size = int(lib.i2_wave_replay_out_size())
        py_size = ctypes.sizeof(I2WaveOut)
        if c_size != py_size:
            raise RuntimeError(f"i2_wave_out_t size mismatch: C={c_size}, Python={py_size}")
        c_mon_size = int(lib.i2_wave_replay_accum_monitor_size())
        py_mon_size = ctypes.sizeof(I2AccumMonitor)
        if c_mon_size != py_mon_size:
            raise RuntimeError(f"i2_tof_accum_monitor_t size mismatch: C={c_mon_size}, Python={py_mon_size}")
        c_step_size = int(lib.i2_wave_replay_accum_step_size())
        py_step_size = ctypes.sizeof(I2AccumStep)
        if c_step_size != py_step_size:
            raise RuntimeError(f"i2_tof_accum_step_t size mismatch: C={c_step_size}, Python={py_step_size}")
        _I2_DLL_VERSION = _decode_c_string(lib.i2_wave_replay_version())
        try:
            _I2_DLL_SUMMARY = _decode_c_string(lib.i2_wave_replay_summary())
        except AttributeError:
            _I2_DLL_SUMMARY = ""
        try:
            _I2_DLL_BUILD_STAMP = _decode_c_string(lib.i2_wave_replay_build_stamp())
        except AttributeError:
            _I2_DLL_BUILD_STAMP = ""
        try:
            _I2_DLL_ABI_VERSION = int(lib.i2_wave_replay_abi_version())
        except AttributeError:
            _I2_DLL_ABI_VERSION = 0
        try:
            _I2_DLL_PROFILE_ID = _decode_c_string(lib.i2_wave_replay_profile_id())
        except AttributeError:
            _I2_DLL_PROFILE_ID = ""
        try:
            _I2_DLL_VALIDATION_ID = _decode_c_string(lib.i2_wave_replay_validation_id())
        except AttributeError:
            _I2_DLL_VALIDATION_ID = ""
        try:
            _I2_DLL_TRACEABILITY = _decode_c_string(lib.i2_wave_replay_traceability())
        except AttributeError:
            _I2_DLL_TRACEABILITY = ""
        _I2_DLL = lib
        _I2_DLL_RUNTIME_PATH = runtime_path
        _I2_DLL_LOADED_AT = time.time()
        return _I2_DLL, runtime_path, _I2_DLL_VERSION


def algo_dll_status() -> Dict[str, Any]:
    if _I2_DLL is None and I2_DLL_PATH.exists():
        try:
            _load_i2_dll()
        except Exception:
            pass
    source_hash = i2_algo_source_hash()
    with _DLL_LOCK:
        return {
            "success": True,
            "i2_source_path": str(I2_DLL_PATH),
            "i2_source_exists": I2_DLL_PATH.exists(),
            "i2_runtime_path": str(_I2_DLL_RUNTIME_PATH) if _I2_DLL_RUNTIME_PATH else None,
            "i2_loaded": _I2_DLL is not None,
            "i2_version": _I2_DLL_VERSION,
            "i2_summary": _I2_DLL_SUMMARY,
            "i2_build_stamp": _I2_DLL_BUILD_STAMP,
            "i2_abi_version": _I2_DLL_ABI_VERSION,
            "i2_profile_id": _I2_DLL_PROFILE_ID,
            "i2_validation_id": _I2_DLL_VALIDATION_ID,
            "i2_traceability": _I2_DLL_TRACEABILITY,
            "i2_source_hash": source_hash.get("sha256"),
            "i2_source_hash_detail": source_hash,
            "i2_registry_path": str(I2_ALGO_REGISTRY_PATH),
            "i2_loaded_at": _I2_DLL_LOADED_AT,
            "j5_loaded": _DLL is not None,
            "j5_path": str(_DLL_PATH) if _DLL_PATH else None,
            "j5_version": _DLL_VERSION,
        }


def algo_dll_reload() -> Dict[str, Any]:
    global _I2_DLL, _I2_DLL_VERSION, _I2_DLL_SUMMARY, _I2_DLL_BUILD_STAMP, _I2_DLL_ABI_VERSION
    global _I2_DLL_PROFILE_ID, _I2_DLL_VALIDATION_ID, _I2_DLL_TRACEABILITY
    global _I2_DLL_RUNTIME_PATH, _I2_DLL_LOADED_AT
    old_runtime = None
    with _DLL_LOCK:
        old_runtime = _I2_DLL_RUNTIME_PATH
        _I2_DLL = None
        _I2_DLL_VERSION = ""
        _I2_DLL_SUMMARY = ""
        _I2_DLL_BUILD_STAMP = ""
        _I2_DLL_ABI_VERSION = 0
        _I2_DLL_PROFILE_ID = ""
        _I2_DLL_VALIDATION_ID = ""
        _I2_DLL_TRACEABILITY = ""
        _I2_DLL_RUNTIME_PATH = None
        _I2_DLL_LOADED_AT = 0.0
    gc.collect()
    try:
        lib, runtime_path, version = _load_i2_dll()
        _ = lib
        return {
            "success": True,
            "reloaded": True,
            "old_runtime_path": str(old_runtime) if old_runtime else None,
            "runtime_path": str(runtime_path),
            "version": version,
            "summary": _I2_DLL_SUMMARY,
            "build_stamp": _I2_DLL_BUILD_STAMP,
            "abi_version": _I2_DLL_ABI_VERSION,
            "profile_id": _I2_DLL_PROFILE_ID,
            "validation_id": _I2_DLL_VALIDATION_ID,
            "traceability": _I2_DLL_TRACEABILITY,
            "source_hash": i2_algo_source_hash().get("sha256"),
        }
    except Exception as exc:
        return {
            "success": False,
            "reloaded": False,
            "old_runtime_path": str(old_runtime) if old_runtime else None,
            "error": str(exc),
        }


def build_i2_wave_replay_dll() -> Dict[str, Any]:
    src_dir = I2_DLL_PATH.parent.parent / "i2_wave_replay"
    src = src_dir / "i2_wave_replay.c"
    core_src = src_dir / "i2_tof_algo_core.c"
    gcc = Path(r"C:\Qt\Tools\mingw810_64\bin\gcc.exe")
    if not gcc.exists():
        return {"success": False, "error": f"gcc not found: {gcc}"}
    cmd = [
        str(gcc),
        "-shared",
        "-O2",
        "-Wall",
        "-Wextra",
        # 注意: 不要加 -DI2_TOF_ALGO_NO_TRACE_TEXT=1, trace 在上位机算法跟踪面板用
        "-o",
        str(I2_DLL_PATH),
        str(src),
        str(core_src),
    ]
    try:
        proc = subprocess.run(cmd, cwd=str(Path(__file__).resolve().parent.parent), capture_output=True, text=True, timeout=20)
    except Exception as exc:
        return {"success": False, "error": str(exc), "cmd": cmd}
    return {
        "success": proc.returncode == 0,
        "returncode": proc.returncode,
        "cmd": cmd,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "dll_path": str(I2_DLL_PATH),
    }


# ---------------------------------------------------------------------------
# 算法版本归档 / 临时切换
# 每一版（源码 + 已编译 DLL + meta）保存到 data/algo_archive/archives/<id>/
# manifest.json 维护索引；切换前自动给当前版本做 working_copy 备份, 切回不丢工作.
# ---------------------------------------------------------------------------
ALGO_ARCHIVE_ROOT = Path(__file__).resolve().parent.parent / "data" / "algo_archive"
ALGO_ARCHIVE_DIR = ALGO_ARCHIVE_ROOT / "archives"
ALGO_ARCHIVE_MANIFEST = ALGO_ARCHIVE_ROOT / "manifest.json"
ALGO_ARCHIVE_WORKING = ALGO_ARCHIVE_ROOT / "__working__"
_ALGO_ARCHIVE_LOCK = Lock()


def _algo_archive_init():
    ALGO_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    if not ALGO_ARCHIVE_MANIFEST.exists():
        ALGO_ARCHIVE_MANIFEST.write_text(json.dumps({"version": 1, "items": [], "active_archive_id": None}, ensure_ascii=False), encoding="utf-8")


def _algo_archive_load_manifest() -> Dict[str, Any]:
    _algo_archive_init()
    try:
        with ALGO_ARCHIVE_MANIFEST.open("r", encoding="utf-8") as fp:
            data = json.load(fp)
            if not isinstance(data, dict):
                data = {}
    except Exception:
        data = {}
    data.setdefault("version", 1)
    data.setdefault("items", [])
    data.setdefault("active_archive_id", None)
    return data


def _algo_archive_save_manifest(data: Dict[str, Any]) -> None:
    ALGO_ARCHIVE_MANIFEST.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _algo_archive_clean_id(version_text: str) -> str:
    raw = (version_text or "").replace("i2_wave_replay.dll wrapper -> ", "").strip()
    cleaned = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in raw)
    return cleaned[:96] or "unknown"


def _algo_archive_copy_files(target_dir: Path, include_dll: bool = True) -> Dict[str, Any]:
    target_dir.mkdir(parents=True, exist_ok=True)
    copied = []
    missing = []
    for src in I2_ALGO_SOURCE_FILES:
        if src.exists():
            shutil.copy2(src, target_dir / src.name)
            copied.append(src.name)
        else:
            missing.append(src.name)
    if include_dll and I2_DLL_PATH.exists():
        shutil.copy2(I2_DLL_PATH, target_dir / I2_DLL_PATH.name)
        copied.append(I2_DLL_PATH.name)
    elif include_dll:
        missing.append(I2_DLL_PATH.name)
    return {"copied": copied, "missing": missing}


def _algo_archive_meta_payload(label: str = "", note: str = "", auto: bool = False) -> Dict[str, Any]:
    status = algo_dll_status()
    src_hash = i2_algo_source_hash()
    return {
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "label": label or "",
        "note": note or "",
        "auto": bool(auto),
        "version": status.get("i2_version") or "",
        "summary": status.get("i2_summary") or "",
        "build_stamp": status.get("i2_build_stamp") or "",
        "abi_version": status.get("i2_abi_version") or 0,
        "profile_id": status.get("i2_profile_id") or "",
        "validation_id": status.get("i2_validation_id") or "",
        "traceability": status.get("i2_traceability") or "",
        "source_hash": src_hash.get("sha256"),
        "source_files": src_hash.get("files"),
        "dll_present": I2_DLL_PATH.exists(),
        "dll_size": I2_DLL_PATH.stat().st_size if I2_DLL_PATH.exists() else 0,
    }


def algo_archive_list() -> Dict[str, Any]:
    """返回 manifest 中所有归档的概览 + 当前激活档 id."""
    with _ALGO_ARCHIVE_LOCK:
        manifest = _algo_archive_load_manifest()
        items = list(manifest.get("items") or [])
        active_id = manifest.get("active_archive_id")
        # 保证当前 dll 的 source_hash 总是被识别 (即便没有 archive)
        try:
            current_hash = i2_algo_source_hash().get("sha256")
        except Exception:
            current_hash = None
        for it in items:
            it["is_active"] = bool(active_id and it.get("id") == active_id)
            it["matches_current_source"] = bool(current_hash and it.get("source_hash") == current_hash)
        return {
            "success": True,
            "items": items,
            "active_archive_id": active_id,
            "current_source_hash": current_hash,
            "archive_dir": str(ALGO_ARCHIVE_DIR),
            "working_present": ALGO_ARCHIVE_WORKING.exists(),
        }


def algo_archive_save_current(label: str = "", note: str = "", auto: bool = False) -> Dict[str, Any]:
    """把当前 (源码 + DLL) 归档为新一档. 若 source_hash 已存在则只更新 meta."""
    with _ALGO_ARCHIVE_LOCK:
        manifest = _algo_archive_load_manifest()
        meta = _algo_archive_meta_payload(label=label, note=note, auto=auto)
        # 同 source_hash 已存在 -> 只更新 label/note/saved_at, 不创建新档
        existing = None
        for it in manifest.get("items", []):
            if meta.get("source_hash") and it.get("source_hash") == meta.get("source_hash"):
                existing = it
                break
        if existing is not None:
            updates = {}
            if label:
                updates["label"] = label
            if note:
                updates["note"] = note
            updates["saved_at"] = meta["saved_at"]
            existing.update(updates)
            try:
                arc_dir = ALGO_ARCHIVE_DIR / existing["id"]
                if arc_dir.exists():
                    (arc_dir / "meta.json").write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass
            _algo_archive_save_manifest(manifest)
            return {"success": True, "item": existing, "reused": True}
        ts = time.strftime("%Y%m%d_%H%M%S")
        ver_id = _algo_archive_clean_id(meta.get("version", ""))
        archive_id = f"{ts}_{ver_id}"
        idx = 1
        while (ALGO_ARCHIVE_DIR / archive_id).exists():
            idx += 1
            archive_id = f"{ts}_{ver_id}_{idx}"
        target_dir = ALGO_ARCHIVE_DIR / archive_id
        copy_result = _algo_archive_copy_files(target_dir, include_dll=True)
        meta["id"] = archive_id
        meta["dir"] = str(target_dir)
        meta["copied_files"] = copy_result.get("copied")
        meta["missing_files"] = copy_result.get("missing")
        try:
            (target_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        manifest.setdefault("items", []).insert(0, meta)
        _algo_archive_save_manifest(manifest)
        return {"success": True, "item": meta, "reused": False}


def _algo_archive_capture_working():
    """把当前活动文件备份到 __working__/, 用于切换前保存现场."""
    if ALGO_ARCHIVE_WORKING.exists():
        # 已经有 working copy, 不要覆盖, 否则 switch 链路会丢失更早的工作版本
        return {"success": True, "skipped": True, "reason": "working copy already present"}
    res = _algo_archive_copy_files(ALGO_ARCHIVE_WORKING, include_dll=True)
    meta = _algo_archive_meta_payload(label="working", note="auto-saved before activate", auto=True)
    meta["id"] = "__working__"
    try:
        (ALGO_ARCHIVE_WORKING / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
    return {"success": True, "skipped": False, "copied": res.get("copied")}


def _algo_archive_apply_files(src_dir: Path) -> Dict[str, Any]:
    if not src_dir.exists() or not src_dir.is_dir():
        return {"success": False, "error": f"archive dir missing: {src_dir}"}
    applied = []
    missing = []
    for src in I2_ALGO_SOURCE_FILES:
        candidate = src_dir / src.name
        if candidate.exists():
            shutil.copy2(candidate, src)
            applied.append(src.name)
        else:
            missing.append(src.name)
    dll_candidate = src_dir / I2_DLL_PATH.name
    if dll_candidate.exists():
        I2_DLL_PATH.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dll_candidate, I2_DLL_PATH)
        applied.append(I2_DLL_PATH.name)
    else:
        missing.append(I2_DLL_PATH.name)
    return {"success": True, "applied": applied, "missing": missing}


def algo_archive_activate(archive_id: str) -> Dict[str, Any]:
    """临时切换到某一归档版本. 切换前自动给当前活动版本做 working copy."""
    with _ALGO_ARCHIVE_LOCK:
        manifest = _algo_archive_load_manifest()
        item = None
        for it in manifest.get("items", []):
            if it.get("id") == archive_id:
                item = it
                break
        if item is None:
            return {"success": False, "error": f"archive not found: {archive_id}"}
        target_dir = ALGO_ARCHIVE_DIR / archive_id
        if not target_dir.exists():
            return {"success": False, "error": f"archive dir missing: {target_dir}"}
        # 1. 切之前先 capture working copy (如果当前不是从 archive 切来的)
        captured = _algo_archive_capture_working()
        # 2. 应用 archive 文件
        applied = _algo_archive_apply_files(target_dir)
        if not applied.get("success"):
            return applied
        # 3. 标记 active
        manifest["active_archive_id"] = archive_id
        _algo_archive_save_manifest(manifest)
    # 4. reload DLL (锁外面调, 内部有自己的 _DLL_LOCK)
    reload_result = algo_dll_reload()
    return {
        "success": True,
        "active_archive_id": archive_id,
        "captured_working": captured,
        "applied": applied,
        "reload": reload_result,
        "item": item,
    }


def algo_archive_restore_working() -> Dict[str, Any]:
    """从 __working__/ 恢复到活动目录 (即切换前的版本). 恢复后清除 active 标记."""
    with _ALGO_ARCHIVE_LOCK:
        if not ALGO_ARCHIVE_WORKING.exists():
            return {"success": False, "error": "没有 working 备份, 无可恢复版本"}
        applied = _algo_archive_apply_files(ALGO_ARCHIVE_WORKING)
        if not applied.get("success"):
            return applied
        manifest = _algo_archive_load_manifest()
        manifest["active_archive_id"] = None
        _algo_archive_save_manifest(manifest)
        # 还原后删除 working copy, 让下一次 activate 重新捕获现场
        try:
            shutil.rmtree(ALGO_ARCHIVE_WORKING)
        except Exception:
            pass
    reload_result = algo_dll_reload()
    return {"success": True, "applied": applied, "reload": reload_result}


def algo_archive_delete(archive_id: str) -> Dict[str, Any]:
    """删除某一档. 当前活动档不允许删."""
    with _ALGO_ARCHIVE_LOCK:
        manifest = _algo_archive_load_manifest()
        if manifest.get("active_archive_id") == archive_id:
            return {"success": False, "error": "当前活动档不能删除, 请先切换到别的版本或恢复工作版本"}
        items = manifest.get("items") or []
        new_items = [it for it in items if it.get("id") != archive_id]
        if len(new_items) == len(items):
            return {"success": False, "error": f"未找到归档: {archive_id}"}
        target_dir = ALGO_ARCHIVE_DIR / archive_id
        try:
            if target_dir.exists():
                shutil.rmtree(target_dir)
        except Exception as exc:
            return {"success": False, "error": f"删除目录失败: {exc}"}
        manifest["items"] = new_items
        _algo_archive_save_manifest(manifest)
        return {"success": True, "deleted": archive_id}


def algo_archive_update_meta(archive_id: str, label: Optional[str] = None, note: Optional[str] = None, pinned: Optional[bool] = None) -> Dict[str, Any]:
    """更新某档的 label/note/pinned. 用于收藏与备注."""
    with _ALGO_ARCHIVE_LOCK:
        manifest = _algo_archive_load_manifest()
        target = None
        for it in manifest.get("items") or []:
            if it.get("id") == archive_id:
                target = it
                break
        if target is None:
            return {"success": False, "error": f"未找到归档: {archive_id}"}
        if label is not None:
            target["label"] = str(label)
        if note is not None:
            target["note"] = str(note)
        if pinned is not None:
            target["pinned"] = bool(pinned)
        try:
            arc_dir = ALGO_ARCHIVE_DIR / archive_id
            if arc_dir.exists():
                (arc_dir / "meta.json").write_text(json.dumps(target, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        _algo_archive_save_manifest(manifest)
        return {"success": True, "item": target}


def algo_archive_export(archive_id: str, dest_dir: Optional[str] = None, include_dll: bool = True) -> Dict[str, Any]:
    """把某一档导出到任意目录, 默认 data/algo_archive/exports/<id>/."""
    with _ALGO_ARCHIVE_LOCK:
        arc_dir = ALGO_ARCHIVE_DIR / archive_id
        if not arc_dir.exists():
            return {"success": False, "error": f"归档目录不存在: {archive_id}"}
        if dest_dir:
            target = Path(dest_dir).expanduser()
        else:
            target = ALGO_ARCHIVE_ROOT / "exports" / archive_id
        try:
            target.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            return {"success": False, "error": f"创建目标目录失败: {exc}"}
        copied: List[str] = []
        skipped: List[str] = []
        # 源码
        for src in I2_ALGO_SOURCE_FILES:
            cand = arc_dir / src.name
            if cand.exists():
                shutil.copy2(cand, target / src.name)
                copied.append(src.name)
            else:
                skipped.append(src.name)
        # DLL (可选)
        dll_cand = arc_dir / I2_DLL_PATH.name
        if include_dll and dll_cand.exists():
            shutil.copy2(dll_cand, target / I2_DLL_PATH.name)
            copied.append(I2_DLL_PATH.name)
        elif include_dll:
            skipped.append(I2_DLL_PATH.name)
        # meta.json 也带一份, 便于追溯
        meta_cand = arc_dir / "meta.json"
        if meta_cand.exists():
            shutil.copy2(meta_cand, target / "meta.json")
            copied.append("meta.json")
        return {
            "success": True,
            "archive_id": archive_id,
            "dest_dir": str(target),
            "copied": copied,
            "skipped": skipped,
        }


def algo_archive_open_dir(archive_id: Optional[str] = None) -> Dict[str, Any]:
    """在系统文件管理器里打开归档目录, 不传 id 则打开归档根目录."""
    if archive_id:
        target = ALGO_ARCHIVE_DIR / archive_id
        if not target.exists():
            return {"success": False, "error": f"归档目录不存在: {archive_id}"}
    else:
        target = ALGO_ARCHIVE_ROOT
        target.mkdir(parents=True, exist_ok=True)
    try:
        if os.name == "nt":
            os.startfile(str(target))  # noqa: S606
        elif sys.platform == "darwin":  # type: ignore[name-defined]
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return {"success": True, "path": str(target)}
    except Exception as exc:
        return {"success": False, "error": f"打开目录失败: {exc}", "path": str(target)}


def _algo_diff_resolve_source(spec: str) -> Dict[str, Any]:
    """根据 spec 解析待对比的源码目录.
    - "current" / "working" / 空 -> 当前活动工作目录 (I2_ALGO_SOURCE_DIR)
    - 其它 -> 视为 archive_id, 返回 ALGO_ARCHIVE_DIR / archive_id
    """
    key = (spec or "").strip().lower()
    if not key or key in ("current", "working", "now"):
        return {
            "kind": "working",
            "label": "当前工作版本",
            "dir": I2_ALGO_SOURCE_DIR,
            "meta": None,
        }
    arc_dir = ALGO_ARCHIVE_DIR / spec
    if not arc_dir.exists():
        return {"kind": "missing", "label": spec, "dir": None, "meta": None, "error": f"找不到归档: {spec}"}
    meta = None
    meta_path = arc_dir / "meta.json"
    if meta_path.exists():
        try:
            with meta_path.open("r", encoding="utf-8") as fp:
                meta = json.load(fp)
        except Exception:
            meta = None
    label = (meta or {}).get("version") or spec
    return {"kind": "archive", "label": label, "dir": arc_dir, "meta": meta, "id": spec}


def _algo_diff_read_lines(directory: Path, name: str) -> List[str]:
    if directory is None:
        return []
    p = directory / name
    if not p.exists():
        return []
    try:
        text = p.read_text(encoding="utf-8")
    except Exception:
        try:
            text = p.read_bytes().decode("utf-8", errors="replace")
        except Exception:
            return []
    # splitlines(keepends=True) 让 unified_diff 输出更可读
    return text.splitlines(keepends=True)


def algo_archive_diff(left: str, right: str, file_filter: Optional[List[str]] = None,
                      context: int = 3) -> Dict[str, Any]:
    """对比两个版本的源码 (.c .h 4 个文件) 并返回 unified diff.
    left/right 可以是 archive_id 或 'current'/'working'.
    """
    a = _algo_diff_resolve_source(left)
    b = _algo_diff_resolve_source(right)
    if a.get("kind") == "missing":
        return {"success": False, "error": a.get("error")}
    if b.get("kind") == "missing":
        return {"success": False, "error": b.get("error")}
    files = [p.name for p in I2_ALGO_SOURCE_FILES]
    if file_filter:
        wanted = {str(x).strip() for x in file_filter if str(x).strip()}
        files = [n for n in files if n in wanted]
    items: List[Dict[str, Any]] = []
    total_added = 0
    total_removed = 0
    total_changed_files = 0
    for name in files:
        a_lines = _algo_diff_read_lines(a.get("dir"), name)
        b_lines = _algo_diff_read_lines(b.get("dir"), name)
        a_present = bool(a_lines) or (a.get("dir") and (a["dir"] / name).exists())
        b_present = bool(b_lines) or (b.get("dir") and (b["dir"] / name).exists())
        diff_lines = list(difflib.unified_diff(
            a_lines, b_lines,
            fromfile=f"{a.get('label')}/{name}",
            tofile=f"{b.get('label')}/{name}",
            n=max(0, min(20, int(context or 3))),
        ))
        added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
        if added or removed:
            total_changed_files += 1
        total_added += added
        total_removed += removed
        items.append({
            "name": name,
            "left_present": a_present,
            "right_present": b_present,
            "left_bytes": len("".join(a_lines).encode("utf-8")) if a_lines else 0,
            "right_bytes": len("".join(b_lines).encode("utf-8")) if b_lines else 0,
            "left_lines": len(a_lines),
            "right_lines": len(b_lines),
            "added": added,
            "removed": removed,
            "diff": "".join(diff_lines),
            "identical": (added == 0 and removed == 0),
        })
    return {
        "success": True,
        "left": {"kind": a.get("kind"), "id": a.get("id"), "label": a.get("label"), "dir": str(a.get("dir") or "")},
        "right": {"kind": b.get("kind"), "id": b.get("id"), "label": b.get("label"), "dir": str(b.get("dir") or "")},
        "items": items,
        "summary": {
            "files": len(items),
            "changed_files": total_changed_files,
            "added": total_added,
            "removed": total_removed,
        },
        "context": int(context or 3),
    }


def _prepare_wave(result: Dict[str, Any]):
    wave_b64 = result.get("wave_b64") or ""
    if not wave_b64:
        return None, {
            "success": False,
            "source_kind": "no_wave",
            "reason": "missing wave_b64; cannot run C DLL replay",
        }
    try:
        wave = _decode_wave_b64(wave_b64)
        wave = _strip_wave_meta_words(wave, result)
    except Exception as exc:
        return None, {
            "success": False,
            "source_kind": "decode_error",
            "reason": f"wave_b64 decode failed: {exc}",
        }
    if not wave:
        return None, {
            "success": False,
            "source_kind": "empty_wave",
            "reason": "decoded wave has zero uint16 samples",
        }
    return wave, None


I2_FW_SLOPE = 2141.535247514
I2_FW_OFFSET_NEAR = -4780.52
I2_FW_OFFSET_FAR = 2400.0


def _safe_float(value):
    try:
        if value is None or value == "":
            return None
        return float(value)
    except Exception:
        return None


def _safe_int(value):
    try:
        if value is None or value == "":
            return None
        return int(float(value))
    except Exception:
        return None


def _normalize_i2_mm(value):
    num = _safe_float(value)
    if num is None:
        return None
    if abs(num) >= 3000000.0:
        return num / 100.0
    return num


def _parse_i2_compact_telemetry(raw_hex: Any) -> Dict[str, Any]:
    text = str(raw_hex or "").replace(" ", "").replace(",", "")
    if not text:
        return {}
    try:
        frame = bytes.fromhex(text)
    except Exception:
        return {}
    if len(frame) < 38 or frame[0] != 0xAA or frame[1] != 0xBB or frame[-2:] != b"\xBB\xAA":
        return {}
    if frame[2] not in (0x1E, 0x20, 0x22, 0x24, 0x26, 0x2A):
        return {}

    def u16(off: int) -> int:
        return (frame[off] << 8) | frame[off + 1]

    def s16(off: int) -> int:
        value = u16(off)
        return value - 0x10000 if value & 0x8000 else value

    dbg_ver = frame[3]
    peak_val = u16(24)
    out = {
        "dbg_ver": dbg_ver,
        "dist_raw": u16(4),
        "pulse_width": u16(6),
        "stage": u16(8),
        "front_x10": u16(10),
        "thr_raw": u16(12),
        "stop_reason": frame[14],
        "actual_seg_count": frame[15],
        "drift": u16(18),
        "anchor_pos": u16(20),
        "peak_pos": u16(22),
        "peak_val": peak_val,
        "signal_norm100": peak_val if dbg_ver >= 2 else None,
        "peak_height_norm100": peak_val if dbg_ver >= 2 else None,
        "noise_max": u16(26),
        "freq_raw": u16(28),
        "add_num_wave": u16(30),
        "apd_vol": u16(32),
        "mcu_temp_x10": s16(34),
        "ld_vol": u16(36) if frame[2] in (0x20, 0x24, 0x26, 0x2A) and len(frame) >= 40 else None,
        "front_dist_raw": None,
        "front_distance_mm": None,
        "peak_x10": None,
        "peak_dist_raw": None,
        "peak_distance_mm": None,
    }
    if len(frame) >= 40 and frame[2] == 0x22:
        out["d_len"] = u16(36)
    elif len(frame) >= 42 and frame[2] == 0x24:
        out["d_len"] = u16(38)
    elif len(frame) >= 44 and frame[2] == 0x26:
        out["front_dist_raw"] = u16(38)
        out["front_distance_mm"] = float(out["front_dist_raw"]) * 100.0
        out["d_len"] = u16(40)
    elif len(frame) >= 48 and frame[2] == 0x2A:
        out["front_dist_raw"] = u16(38)
        out["front_distance_mm"] = float(out["front_dist_raw"]) * 100.0
        out["peak_x10"] = u16(40)
        out["peak_dist_raw"] = u16(42)
        out["peak_distance_mm"] = float(out["peak_dist_raw"]) * 100.0
        out["d_len"] = u16(44)
    return out


def _i2_measure_result_cal_dm(uncal_dm: float, phase: int) -> float:
    x = float(max(0, int(phase))) * 0.001
    if phase <= 6000:
        cal_data = 1.3
    elif phase <= 9000:
        cal_data = -0.07723 * x * x + 0.8396 * x - 1.007
        if cal_data <= 0.2:
            cal_data = 0.2
        elif cal_data >= 1.3:
            cal_data = 1.3
    else:
        cal_data = 0.2
    return float(uncal_dm) - cal_data * 10.0


def _first_int(*values):
    for value in values:
        parsed = _safe_int(value)
        if parsed is not None:
            return parsed
    return None


def _i2_normalize_stage_id(stage_id: Any, dbg_ver: Any = None) -> int:
    del dbg_ver
    parsed_stage = _safe_int(stage_id)
    if parsed_stage is None:
        return 0
    if parsed_stage < 0:
        return 0
    if parsed_stage > 2:
        return 2
    return parsed_stage


def _i2_runtime_context_from_result(result: Dict[str, Any]) -> Dict[str, int]:
    telemetry = _parse_i2_compact_telemetry((result or {}).get("raw_hex"))
    stage_id = _first_int(
        (result or {}).get("force_stage"),
        (result or {}).get("aaee_force_stage"),
        (result or {}).get("stage"),
        (result or {}).get("measure_stage"),
        (result or {}).get("out_stage"),
        telemetry.get("stage"),
    )
    freq_raw = _first_int(
        (result or {}).get("freq_raw"),
        (result or {}).get("tx_freq"),
        (result or {}).get("freq"),
        telemetry.get("freq_raw"),
    )
    dbg_ver = _first_int(
        (result or {}).get("dbg_ver"),
        (result or {}).get("debug_proto_ver"),
        (result or {}).get("proto_ver"),
        telemetry.get("dbg_ver"),
    )
    stage_id = _i2_normalize_stage_id(stage_id, dbg_ver)
    if freq_raw is None or freq_raw < 0:
        freq_raw = 0
    pulse_width = _first_int((result or {}).get("pulse_width"), telemetry.get("pulse_width"))
    if pulse_width is None or pulse_width < 0:
        pulse_width = 0
    add_num_wave = _first_int((result or {}).get("add_num_wave"), telemetry.get("add_num_wave"))
    if add_num_wave is None or add_num_wave < 0:
        add_num_wave = 0
    return {
        "stage_id": int(stage_id),
        "freq_raw": int(freq_raw),
        "pulse_width": int(pulse_width),
        "add_num_wave": int(add_num_wave),
    }


def _i2_set_runtime_context_if_available(
    lib: Any,
    stage_id: int,
    freq_raw: int,
    pulse_width: int = 0,
    add_num_wave: int = 0,
) -> None:
    try:
        lib.i2_wave_replay_set_runtime_context(c_int32(int(stage_id)), c_int32(int(freq_raw)))
    except AttributeError:
        pass
    try:
        lib.i2_wave_replay_set_runtime_pulse_width(c_int32(int(pulse_width or 0)))
    except AttributeError:
        pass
    try:
        lib.i2_wave_replay_set_runtime_add_num_wave(c_int32(int(add_num_wave or 0)))
    except AttributeError:
        pass


def _estimate_i2_firmware_slope_x10(wave: List[int], peak_index: int) -> Optional[int]:
    if not wave or peak_index is None:
        return None
    peak = int(peak_index)
    n = len(wave)
    if peak <= 0 or peak >= n:
        return None

    def der_at(slot: int) -> int:
        if peak < 51 and slot < (53 - peak):
            return 0
        right = peak + slot - 50
        left = right - 1
        if right >= n - 1:
            right = n - 1
            left = max(0, n - 2)
        if left < 0 or right < 0 or left >= n or right >= n:
            return 0
        return int(wave[right]) - int(wave[left])

    slop_num = 0
    slop_value = 0
    for slot in range(50, 45, -1):
        der = der_at(slot)
        if der < 0:
            continue
        slop_value += der
        slop_num += der * slot
    if slop_value == 0 and slop_num == 0:
        edge_front = 51.0 - float(peak)
    else:
        edge_front = float(slop_num) / float(slop_value)
    peak_point = edge_front - 51.0 + float(peak)
    return int(round(peak_point * 10.0))


def _apply_i2_firmware_compensation(result: Dict[str, Any], out: I2WaveOut, pickoff_x10: Optional[int] = None, pickoff_name: str = "dll_pickoff") -> Dict[str, Any]:
    telemetry = _parse_i2_compact_telemetry(result.get("raw_hex"))
    stage_export = _first_int(result.get("stage"), telemetry.get("stage")) or 0
    stage_internal = _i2_normalize_stage_id(stage_export)
    record_front_x10 = _first_int(result.get("front_x10"), telemetry.get("front_x10"))
    record_uncal_dm = _first_int(result.get("thr_raw"), telemetry.get("thr_raw"))
    if record_uncal_dm is None:
        uncal_mm = _normalize_i2_mm(
            result.get("uncal_dist_mm") if result.get("uncal_dist_mm") is not None else result.get("thr_mm")
        )
        record_uncal_dm = int(round(uncal_mm / 100.0)) if uncal_mm is not None else None
    if record_front_x10 is None or record_front_x10 <= 0 or record_uncal_dm is None or record_uncal_dm <= 0:
        return {
            "success": False,
            "reason": "missing record front_x10/thr_raw; fallback to DLL raw distance",
            "telemetry": telemetry,
        }

    offset = I2_FW_OFFSET_FAR if stage_internal >= 2 else I2_FW_OFFSET_NEAR
    record_peak_point = float(record_front_x10) / 10.0
    delay_bins = (((float(record_uncal_dm) - 0.5) * 100.0 - offset) / I2_FW_SLOPE) - record_peak_point
    if delay_bins < -20.0 or delay_bins > 50.0:
        alt_offset = I2_FW_OFFSET_NEAR if offset == I2_FW_OFFSET_FAR else I2_FW_OFFSET_FAR
        alt_delay = (((float(record_uncal_dm) - 0.5) * 100.0 - alt_offset) / I2_FW_SLOPE) - record_peak_point
        if abs(alt_delay) < abs(delay_bins):
            offset = alt_offset
            delay_bins = alt_delay

    used_pickoff_x10 = int(pickoff_x10) if pickoff_x10 is not None else int(out.pickoff_x10)
    pickoff_point = float(used_pickoff_x10) / 10.0
    if pickoff_point <= 1.0:
        uncal_dm = 0.0
    else:
        uncal_dm = ((pickoff_point + delay_bins) * I2_FW_SLOPE + offset) / 100.0 + 0.5

    freq_raw = _first_int(result.get("freq_raw"), telemetry.get("freq_raw")) or 0
    add_num_wave = _first_int(result.get("add_num_wave"), telemetry.get("add_num_wave")) or 0
    apd_vol = _first_int(result.get("apd_vol"), telemetry.get("apd_vol"))
    ld_vol = _first_int(result.get("ld_vol"), result.get("ld_voltage"), telemetry.get("ld_vol"))
    mcu_temp_x10 = _first_int(result.get("mcu_temp_x10"), result.get("mcu_temp"), telemetry.get("mcu_temp_x10"))
    peak_val = _first_int(result.get("peak_val"), result.get("amplitude"), telemetry.get("peak_val"), out.peak_val) or int(out.peak_val)
    applied = []

    if uncal_dm < 10.0:
        cal_dm = 0.0
        applied.append("uncal<10 => Cal_dist=0")
    else:
        phase = freq_raw if freq_raw > 0 else 7875
        cal_dm = _i2_measure_result_cal_dm(uncal_dm, phase)
        applied.append(f"measure_result_cal(phase={phase})")

    if mcu_temp_x10 is not None and mcu_temp_x10 > 400:
        cal_dm -= 3.0
        applied.append("mcu_temp>40C: -3")
    if apd_vol is not None and apd_vol > 0 and apd_vol < 135:
        cal_dm -= 4.0
        applied.append("APD_vol<135: -4")
    if stage_internal <= 1 and add_num_wave > 0 and peak_val > 195 * add_num_wave:
        cal_dm += 3.0
        applied.append("saturation stage<=1: +3")
    if cal_dm < 0.0:
        cal_dm = 0.0

    return {
        "success": True,
        "stage_export": stage_export,
        "stage_internal": stage_internal,
        "offset": offset,
        "delay_bins": delay_bins,
        "record_uncal_dm": record_uncal_dm,
        "record_front_x10": record_front_x10,
        "pickoff_name": pickoff_name,
        "pickoff_x10": used_pickoff_x10,
        "uncal_dm": uncal_dm,
        "cal_dm": cal_dm,
        "uncal_mm": uncal_dm * 100.0,
        "cal_mm": cal_dm * 100.0,
        "freq_raw": freq_raw,
        "add_num_wave": add_num_wave,
        "apd_vol": apd_vol,
        "ld_vol": ld_vol,
        "mcu_temp_x10": mcu_temp_x10,
        "peak_val": peak_val,
        "applied": applied,
        "telemetry": telemetry,
    }


def run_i2_wave_replay_dll(result: Dict[str, Any]) -> Dict[str, Any]:
    """Run the local i2 wave replay C DLL.

    This is not the hardware-calling measured_distance(seg) entry. It is a
    desktop DLL that replays captured wave_b64 samples and emits fields named
    after Measuring_F_FPGA debug telemetry.
    """
    result = dict(result or {})
    wave, error = _prepare_wave(result)
    if error:
        return error

    used_wave = wave[:1600]
    n_bins = len(used_wave)
    arr_type = c_uint16 * n_bins
    arr = arr_type(*[max(0, min(65535, int(v))) for v in used_wave])
    out = I2WaveOut()
    runtime_context = _i2_runtime_context_from_result(result)
    try:
        lib, dll_path, dll_version = _load_i2_dll()
        started = time.perf_counter()
        with _DLL_LOCK:
            requested_filter_mode = result.get("dll_filter_mode", os.environ.get("I2_WAVE_REPLAY_FILTER_MODE", 0))
            try:
                lib.i2_wave_replay_set_filter_mode(int(requested_filter_mode))
            except Exception:
                lib.i2_wave_replay_set_filter_mode(0)
            _i2_set_runtime_context_if_available(
                lib,
                runtime_context["stage_id"],
                runtime_context["freq_raw"],
                runtime_context.get("pulse_width", 0),
                runtime_context.get("add_num_wave", 0),
            )
            lib.i2_wave_replay_run(arr, c_uint16(n_bins), ctypes.byref(out))
            trace_raw = lib.i2_wave_replay_last_trace()
            filter_mode_raw = lib.i2_wave_replay_get_filter_mode()
            filter_name_raw = lib.i2_wave_replay_filter_mode_name()
        elapsed_ms = (time.perf_counter() - started) * 1000.0
    except Exception as exc:
        return {
            "success": False,
            "source_kind": "i2_dll_error",
            "reason": f"i2 wave replay DLL call failed: {exc}",
        }

    reject_reason_map = {
        0: "ok",
        3: "window_invalid",
        4: "adaptive_signal_fail",
        5: "shape_invalid",
        6: "no_target_candidate",
    }
    z_like = round(float(out.z_like_x100) / 100.0, 3)
    dll_trace_text = trace_raw.decode("utf-8", errors="replace") if trace_raw else ""
    dll_filter_mode = int(filter_mode_raw)
    dll_filter_name = filter_name_raw.decode("utf-8", errors="replace") if filter_name_raw else str(dll_filter_mode)

    def _normalize_record_distance_mm(value):
        num = _safe_float(value)
        if num is None:
            return None
        # 兼容早期历史库: i2 固件距离按 dm 解析后又套了旧 scale,
        # 典型值会放大 100 倍，例如 64920000 -> 649200 mm。
        if abs(num) >= 3000000.0:
            return num / 100.0
        return num

    record_distance_raw = _safe_float(
        result.get("cal_dist_mm")
        if result.get("cal_dist_mm") is not None
        else result.get("distance_mm")
        if result.get("distance_mm") is not None
        else result.get("distance")
    )
    record_distance_mm = _safe_float(
        result.get("cal_dist_mm")
        if result.get("cal_dist_mm") is not None
        else result.get("distance_mm")
        if result.get("distance_mm") is not None
        else result.get("distance")
    )
    record_distance_mm = _normalize_record_distance_mm(record_distance_mm)
    record_uncal_raw = _safe_float(
        result.get("uncal_dist_mm")
        if result.get("uncal_dist_mm") is not None
        else result.get("thr_mm")
    )
    record_front_x10 = _safe_int(result.get("front_x10"))
    record_peak_index = _safe_int(result.get("peak_index") if result.get("peak_index") not in (None, "") else result.get("peak_pos"))
    pickoff_point = float(out.pickoff_x10) / 10.0
    fw_slope_x10 = _estimate_i2_firmware_slope_x10(used_wave, int(out.peak_index))
    physical_dist_mm = float(out.cal_dist_mm)
    algo_dist_mm = physical_dist_mm
    algo_uncal_mm = float(out.uncal_dist_mm)
    target_comp_delta_mm = int(out.cal_dist_mm) - int(out.uncal_dist_mm)
    target_comp_enabled = target_comp_delta_mm != 0
    fw_comp = {
        "success": bool(target_comp_enabled),
        "reason": "target compensation applied" if target_comp_enabled else "target compensation bypassed or zero",
        "applied": [{"name": "target_compensation", "delta_mm": int(target_comp_delta_mm)}] if target_comp_enabled else [],
        "pickoff_x10": int(out.pickoff_x10),
        "pickoff_name": "dll_pickoff",
    }
    dist_delta_mm = algo_dist_mm - record_distance_mm if record_distance_mm is not None else None
    raw_dist_delta_mm = physical_dist_mm - record_distance_mm if record_distance_mm is not None else None
    front_delta_x10 = int(out.front_x10) - record_front_x10 if record_front_x10 is not None else None
    peak_delta = int(out.peak_index) - record_peak_index if record_peak_index is not None else None
    diag_lines = [
        "历史记录对照: 固件记录distance_mm=%s(raw=%s) uncal/thr=%s front_x10=%s peak=%s"
        % (
            f"{record_distance_mm:.1f}" if record_distance_mm is not None else "--",
            f"{record_distance_raw:.1f}" if record_distance_raw is not None else "--",
            f"{record_uncal_raw:.1f}" if record_uncal_raw is not None else "--",
            record_front_x10 if record_front_x10 is not None else "--",
            record_peak_index if record_peak_index is not None else "--",
        ),
        "物理对齐输出: K=2143.447740mm/pt raw_point=%.3f base_mm=%.1f half_front_x10=%d firmware_slope_x10=%s peak=%d"
        % (pickoff_point, algo_uncal_mm, int(out.front_x10), fw_slope_x10 if fw_slope_x10 is not None else "--", int(out.peak_index)),
        "差异判断: physical_delta_mm=%s raw_delta_mm=%s front_delta_x10=%s peak_delta=%s"
        % (
            f"{dist_delta_mm:+.1f}" if dist_delta_mm is not None else "--",
            f"{raw_dist_delta_mm:+.1f}" if raw_dist_delta_mm is not None else "--",
            f"{front_delta_x10:+d}" if front_delta_x10 is not None else "--",
            f"{peak_delta:+d}" if peak_delta is not None else "--",
        ),
        "补偿层: target_comp=%s delta_mm=%+d；wave_raw_uncal=物理对齐base，wave_raw_dist=base+补偿"
        % ("ON" if target_comp_enabled else "OFF", int(target_comp_delta_mm)),
    ]
    if dll_trace_text:
        dll_trace_text = dll_trace_text.rstrip() + "\n" + "\n".join(diag_lines) + "\n"
    else:
        dll_trace_text = "\n".join(diag_lines) + "\n"
    output = {
        "db_id": result.get("db_id"),
        "distance_mm": record_distance_mm,
        "uncal_dist_mm": record_uncal_raw if record_uncal_raw is not None else algo_uncal_mm,
        "wave_est_dist_mm": int(round(algo_dist_mm)),
        "wave_est_uncal_dist_mm": int(round(algo_uncal_mm)),
        "wave_raw_dist_mm": int(out.cal_dist_mm),
        "wave_raw_uncal_dist_mm": int(out.uncal_dist_mm),
        "dist_delta_mm": round(dist_delta_mm, 3) if dist_delta_mm is not None else None,
        "raw_dist_delta_mm": round(raw_dist_delta_mm, 3) if raw_dist_delta_mm is not None else None,
        "front_delta_x10": front_delta_x10,
        "peak_delta": peak_delta,
        "firmware_compensation": fw_comp,
        "physical_alignment": {
            "k_mm_per_point": 2143.447740,
            "raw_point": round(pickoff_point, 4),
            "base_mm": int(round(algo_uncal_mm)),
            "target_compensation_enabled": bool(target_comp_enabled),
            "target_compensation_delta_mm": int(target_comp_delta_mm),
        },
        "firmware_slope_x10": fw_slope_x10,
        "runtime_stage": runtime_context["stage_id"],
        "runtime_freq_raw": runtime_context["freq_raw"],
        "runtime_pulse_width": runtime_context.get("pulse_width", 0),
        "runtime_add_num_wave": runtime_context.get("add_num_wave", 0),
        "record_distance_raw_mm": record_distance_raw,
        "pulse_width": int(out.pulse_width),
        "stage": _first_int(result.get("stage"), result.get("measure_stage"), result.get("out_stage"), _parse_i2_compact_telemetry(result.get("raw_hex")).get("stage"), out.stage_id),
        "stage_id": int(out.stage_id),
        "amplitude": int(out.amplitude),
        "front_x10": int(out.front_x10),
        "peak_x10": int(out.peak_x10),
        "cfd_x10": int(out.cfd_x10),
        "centroid_x10": int(out.centroid_x10),
        "pickoff_x10": int(out.pickoff_x10),
        "pickoff_method": int(out.pickoff_method),
        "wave_count": result.get("wave_count") or int(out.wave_count),
        "time_ms": result.get("time_ms"),
        "quality": None,
        "quality_x1000": None,
        "signal_level": round(float(out.quality_x1000) / 1000.0, 3),
        "signal_level_x1000": int(out.quality_x1000),
        "signal_adc": int(out.signal_margin),
        "adc_bits": 8,
        "adc_full_scale": 255,
        "peak_index": int(out.peak_index),
        "peak_val": int(out.peak_val),
        "baseline": int(out.baseline),
        "noise_min": int(out.noise_min),
        "noise_max": int(out.noise_max),
        "noise_med": int(out.noise_med),
        "noise_mad": int(out.noise_mad),
        "noise_sigma": round(float(out.noise_sigma_x100) / 100.0, 3),
        "noise_sigma_x100": int(out.noise_sigma_x100),
        "signal_margin": int(out.signal_margin),
        "adaptive_thr": int(out.adaptive_thr),
        "z_like": z_like,
        "z_like_x100": int(out.z_like_x100),
        "signal_gate": bool(out.signal_gate),
        "shape_gate": bool(out.shape_gate),
        "final_gate": bool(out.final_gate),
        "gate_state": "pass" if int(out.final_gate) else "reject",
        "decision": "valid" if int(out.final_gate) else "reject",
        "reject_reason": reject_reason_map.get(int(out.reject_reason), f"reject_{int(out.reject_reason)}"),
        "saturation": bool(out.saturation),
        "anomaly_code": "ok" if int(out.reject_code) == 0 else reject_reason_map.get(int(out.reject_reason), f"reject_{int(out.reject_code)}"),
        "reject_code": int(out.reject_code),
        "final_score": int(out.score),
        "confidence": round(float(out.confidence_x100) / 100.0, 3),
        "confidence_x100": int(out.confidence_x100),
        "confidence_status": "industry_confidence_v1",
        "candidate_count": int(out.candidate_count),
        "selected_candidate": int(out.selected_candidate),
        "candidate_score": int(out.candidate_score),
        "candidate_prominence": int(out.candidate_prominence),
        "candidate_width_x100": int(out.candidate_width_x100),
        "multi_peak_ratio": round(float(out.multi_peak_ratio_x100) / 100.0, 3),
        "multi_peak_ratio_x100": int(out.multi_peak_ratio_x100),
        "ncc": round(float(out.ncc_x10000) / 10000.0, 4),
        "ncc_x10000": int(out.ncc_x10000),
        "snr_db": z_like,
        "drift": int(out.drift),
        "early_stop_idx": int(out.early_stop_idx),
        "filter_mode": dll_filter_mode,
        "filter_name": dll_filter_name,
        "dll_trace_text": dll_trace_text,
    }

    return {
        "success": True,
        "engine": "i2_wave_replay_dll",
        "source_kind": "i2_wave_replay_dll",
        "algo_name": "i2_wave_replay.dll / 微影 i2 波形回放 C 适配",
        "entry": "i2_wave_replay_run(uint16_t* wav, uint16_t n_bins, i2_wave_out_t* out)",
        "dll_path": str(dll_path),
        "dll_version": dll_version,
        "dll_build_stamp": _I2_DLL_BUILD_STAMP,
        "dll_abi_version": _I2_DLL_ABI_VERSION,
        "algo_version": dll_version,
        "algo_summary": _I2_DLL_SUMMARY,
        "algo_build_stamp": _I2_DLL_BUILD_STAMP,
        "algo_abi_version": _I2_DLL_ABI_VERSION,
        "elapsed_ms": round(elapsed_ms, 3),
        "filter_mode": dll_filter_mode,
        "filter_name": dll_filter_name,
        "dll_trace_text": dll_trace_text,
        "repeat_frames": 1,
        "input": {
            "db_id": result.get("db_id"),
            "wave_b64_len": len(result.get("wave_b64") or ""),
            "wave_count_record": result.get("wave_count"),
            "wave_count_decoded": len(wave),
            "wave_count_used": n_bins,
            "sample_format": "uint16 big-endian decoded from wave_b64",
            "record_distance_mm": result.get("cal_dist_mm") if result.get("cal_dist_mm") is not None else result.get("distance"),
            "record_uncal_dist_mm": result.get("uncal_dist_mm"),
            "record_stage": result.get("stage"),
            "record_pulse_width": result.get("pulse_width"),
            "record_front_x10": result.get("front_x10"),
            "record_peak_index": result.get("peak_index"),
            "record_amplitude": result.get("amplitude"),
            "record_baseline": result.get("baseline"),
            "runtime_context": runtime_context,
        },
        "output": output,
    }


def i2_accum_decision_name(value: int) -> str:
    return {
        0: "continue",
        1: "accept",
        2: "reject",
    }.get(int(value), f"unknown_{int(value)}")


def i2_accum_reason_name(value: int) -> str:
    return {
        0: "",
        1: "stable_high_conf",
        2: "strong_snapshot_after_confirm",
        3: "strong_first_snapshot",
        4: "stable_mid_conf",
        5: "stable_long_conf",
        6: "no_candidate_persist",
        7: "peak_locked_persist",
        8: "range_invalid_persist",
        9: "pk_track_winner",
        10: "pk_fast_winner",
        11: "pk_late_winner",
        12: "pk_top4_winner",
        13: "runtime_current_winner",
        14: "runtime_mature_rear_winner",
        15: "runtime_tail_cfar_winner",
    }.get(int(value), f"reason_{int(value)}")


def i2_wave_replay_accum_monitor_steps(outputs: List[I2WaveOut], acc_totals: Optional[List[int]] = None) -> List[Dict[str, Any]]:
    lib, _dll_path, _dll_version = _load_i2_dll()
    mon = I2AccumMonitor()
    steps: List[Dict[str, Any]] = []
    with _DLL_LOCK:
        lib.i2_wave_replay_accum_monitor_reset(ctypes.byref(mon))
        for idx, out in enumerate(outputs):
            step = I2AccumStep()
            acc_total = int(acc_totals[idx]) if acc_totals and idx < len(acc_totals) else idx + 1
            lib.i2_wave_replay_accum_monitor_update(
                ctypes.byref(mon),
                ctypes.byref(out),
                c_int32(idx),
                c_int32(acc_total),
                ctypes.byref(step),
            )
            steps.append(
                {
                    "seg_idx": int(step.seg_idx),
                    "acc_total": int(step.acc_total),
                    "decision": i2_accum_decision_name(int(step.decision)),
                    "decision_code": int(step.decision),
                    "decision_reason": i2_accum_reason_name(int(step.decision_reason)),
                    "decision_reason_code": int(step.decision_reason),
                    "peak_idx": int(step.peak_idx),
                    "peak_val": int(step.peak_val),
                    "front_x10": int(step.front_x10),
                    "score": int(step.score),
                    "candidate_count": int(step.candidate_count),
                    "multi_peak_ratio_x100": int(step.multi_peak_ratio_x100),
                    "drift_from_anchor": int(step.drift_from_anchor),
                    "score_delta": int(step.score_delta),
                    "stable_count": int(step.stable_count),
                    "reject_code": int(step.reject_code),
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
                }
            )
    return steps


def run_meas_pipeline_dll(result: Dict[str, Any], repeat_frames: int = 6) -> Dict[str, Any]:
    """Run the available C measurement pipeline DLL against a recorded i2 waveform.

    This is a real C DLL execution path, but the DLL currently available in the
    workspace is the J5A90 sim pipeline wrapper, not the i2 firmware
    measured_distance(seg) entry. Keep the distinction visible in UI labels.
    """
    result = dict(result or {})
    wave, error = _prepare_wave(result)
    if error:
        return error

    used_wave = wave[:1600]
    n_bins = len(used_wave)
    arr_type = c_uint16 * n_bins
    arr = arr_type(*[max(0, min(65535, int(v))) for v in used_wave])
    out = MeasPipeOut()

    try:
        lib, dll_path, dll_version = _load_dll()
        started = time.perf_counter()
        with _DLL_LOCK:
            lib.meas_pipeline_reset()
            for frame_idx in range(max(1, int(repeat_frames))):
                lib.meas_pipeline_run_frame(arr, c_uint16(n_bins), c_float(frame_idx * 0.05), ctypes.byref(out))
        elapsed_ms = (time.perf_counter() - started) * 1000.0
    except Exception as exc:
        return {
            "success": False,
            "source_kind": "dll_error",
            "reason": f"C DLL call failed: {exc}",
        }

    baseline_samples = used_wave[: min(64, n_bins)]
    baseline = int(sum(baseline_samples) / len(baseline_samples)) if baseline_samples else None
    peak_val = max(used_wave) if used_wave else None
    peak_index = used_wave.index(peak_val) if peak_val is not None else None
    amplitude = int(peak_val - baseline) if peak_val is not None and baseline is not None else None
    public_stage = _first_int(
        result.get("stage"),
        result.get("measure_stage"),
        result.get("out_stage"),
        _parse_i2_compact_telemetry(result.get("raw_hex")).get("stage"),
    )
    if public_stage is None:
        public_stage = int(out.stage_id)
    public_stage = _i2_normalize_stage_id(public_stage)

    output = {
        "db_id": result.get("db_id"),
        "distance_mm": int(out.cal_dist_mm),
        "uncal_dist_mm": int(out.uncal_dist_mm),
        "pulse_width": round(float(out.pulse_width), 3),
        "stage": int(public_stage),
        "stage_id": int(out.stage_id),
        "amplitude": amplitude,
        "front_x10": round(float(out.peak_bin) * 10.0, 1),
        "wave_count": result.get("wave_count") or len(wave),
        "time_ms": result.get("time_ms"),
        "quality": round(float(out.final_score) / 100.0, 3),
        "peak_index": round(float(out.peak_bin), 3),
        "peak_val": peak_val,
        "baseline": baseline,
        "anomaly_code": "ok" if int(out.reject_code) == 0 else f"reject_{int(out.reject_code)}",
        "reject_code": int(out.reject_code),
        "algo_detected": int(out.algo_detected),
        "cycles_used": int(out.cycles_used),
        "cycles_accepted": int(out.cycles_accepted),
        "cum_acc": int(out.cum_acc),
        "final_score": int(out.final_score),
        "snr_db": round(float(out.snr_db), 3),
        "tracker_locked": int(out.tracker_locked),
        "tracker_fail_reason": int(out.tracker_fail_reason),
        "tracker_x_cm": round(float(out.tracker_x_cm), 3),
        "tracker_v_cm_s": round(float(out.tracker_v_cm_s), 3),
    }

    return {
        "success": True,
        "engine": "dll_adapter",
        "source_kind": "c_dll_adapter",
        "algo_name": "meas_pipeline.dll / J5A90 sim C pipeline adapter",
        "entry": "meas_pipeline_run_frame(uint16_t* wav, uint16_t n_bins, float t_s, meas_pipe_out_t* out)",
        "dll_path": str(dll_path),
        "dll_version": dll_version,
        "elapsed_ms": round(elapsed_ms, 3),
        "repeat_frames": max(1, int(repeat_frames)),
        "input": {
            "db_id": result.get("db_id"),
            "wave_b64_len": len(result.get("wave_b64") or ""),
            "wave_count_record": result.get("wave_count"),
            "wave_count_decoded": len(wave),
            "wave_count_used": n_bins,
            "sample_format": "uint16 big-endian decoded from wave_b64",
            "record_distance_mm": result.get("cal_dist_mm") if result.get("cal_dist_mm") is not None else result.get("distance"),
            "record_uncal_dist_mm": result.get("uncal_dist_mm"),
            "record_stage": result.get("stage"),
            "record_pulse_width": result.get("pulse_width"),
            "record_front_x10": result.get("front_x10"),
            "record_peak_index": result.get("peak_index"),
            "record_amplitude": result.get("amplitude"),
            "record_baseline": result.get("baseline"),
        },
        "output": output,
    }
