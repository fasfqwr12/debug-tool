from __future__ import annotations

import ctypes
import hashlib
import shutil
import subprocess
import time
from ctypes import POINTER, Structure, c_char_p, c_float, c_int32
from pathlib import Path
from threading import Lock
from typing import Any, Dict


BASE_DIR = Path(__file__).resolve().parent.parent
BALLISTICS_SOURCE_DIR = BASE_DIR / "core" / "algo_c" / "ballistics"
BALLISTICS_BUILD_DIR = BASE_DIR / "core" / "algo_c" / "build"
BALLISTICS_DLL_PATH = BALLISTICS_BUILD_DIR / "ballistics_core.dll"
BALLISTICS_CORE_C = BALLISTICS_SOURCE_DIR / "ballistics_core.c"
BALLISTICS_CORE_H = BALLISTICS_SOURCE_DIR / "ballistics_core.h"
BALLISTICS_EXTERNAL_COMPAT_C = BALLISTICS_SOURCE_DIR / "ballistics_external_compat.c"
BALLISTICS_EXTERNAL_COMPAT_PROFILE_C = BALLISTICS_SOURCE_DIR / "ballistics_external_compat_profile.c"
# 桌面 DLL、积分器 A/B、回归和未来 MCU 工程必须复用这一份基础源清单。
# 公共入口位于首位，便于保留旧工具对 BALLISTICS_CORE_C 的兼容引用。
# 默认 profile 单独放在完整 SDK 源清单尾部，训练验证时可用生成 profile 替换它。
BALLISTICS_COMPAT_BASE_SOURCES = (
    BALLISTICS_CORE_C,
    BALLISTICS_SOURCE_DIR / "ballistics_math.c",
    BALLISTICS_SOURCE_DIR / "ballistics_physics.c",
    BALLISTICS_SOURCE_DIR / "ballistics_policy.c",
    BALLISTICS_EXTERNAL_COMPAT_C,
)
BALLISTICS_CORE_SOURCES = (
    *BALLISTICS_COMPAT_BASE_SOURCES,
    BALLISTICS_EXTERNAL_COMPAT_PROFILE_C,
)
BALLISTICS_GCC = Path(r"C:\Qt\Tools\mingw810_64\bin\gcc.exe")

_LOCK = Lock()
_LIB = None
_LIB_PATH: Path | None = None


class BallisticsInput(Structure):
    _fields_ = [
        ("abi_size", c_int32),
        ("bc", c_float),
        ("angle_deg", c_float),
        ("muzzle_velocity_ms", c_float),
        ("sight_height_mm", c_float),
        ("zero_range_m", c_float),
        ("altitude_m", c_float),
        ("temperature_c", c_float),
        ("humidity_pct", c_float),
        ("pressure_pa", c_float),
        ("head_wind_ms", c_float),
        ("cross_wind_ms", c_float),
        ("drag_model", c_int32),
        ("range_m", c_float),
        ("focal_mm", c_float),
        ("pixel_um", c_float),
        ("detector_w", c_int32),
        ("detector_h", c_int32),
        ("display_w", c_int32),
        ("display_h", c_int32),
        ("bullet_weight_g", c_float),
        ("min_energy_j", c_float),
        ("zoom_x", c_float),
        ("target_width_m", c_float),
        ("reticle_min_range_m", c_float),
        ("reticle_max_range_m", c_float),
        ("reticle_mil_per_row_at_10x", c_float),
        ("reticle_rows", c_int32),
        ("reticle_max_wind_cols", c_int32),
    ]


class BallisticsOutput(Structure):
    _fields_ = [
        ("abi_size", c_int32),
        ("result_flag", c_int32),
        ("range_m", c_float),
        ("effective_range_m", c_float),
        ("time_s", c_float),
        ("final_velocity_ms", c_float),
        ("density_kg_m3", c_float),
        ("drop_m", c_float),
        ("zero_drop_m", c_float),
        ("vertical_correction_m", c_float),
        ("wind_drift_m", c_float),
        ("windage_correction_m", c_float),
        ("elevation_mil", c_float),
        ("windage_mil", c_float),
        ("elevation_moa", c_float),
        ("windage_moa", c_float),
        ("x_offset_px_f", c_float),
        ("y_offset_px_f", c_float),
        ("h_offset_mm", c_int32),
        ("v_offset_mm", c_int32),
        ("x_offset_px", c_int32),
        ("y_offset_px", c_int32),
        ("energy_j", c_float),
        ("min_energy_j", c_float),
        ("shot_margin_pct", c_float),
        ("target_angular_mil", c_float),
        ("reticle_raw_row", c_float),
        ("reticle_x_pct", c_float),
        ("reticle_y_pct", c_float),
        ("shot_status", c_int32),
        ("hud_fault", c_int32),
        ("reticle_row", c_int32),
        ("reticle_col", c_int32),
        ("reticle_side", c_int32),
        ("show_x", c_int32),
        ("show_aim_dot", c_int32),
        ("can_shoot", c_int32),
        ("reticle_flags", c_int32),
    ]


class BallisticsExternalCompatInfo(Structure):
    """C SDK 外部板兼容层状态；布局与 ballistics_external_compat_info_t 一一对应。"""
    _fields_ = [
        ("abi_size", c_int32),
        ("result_flag", c_int32),
        ("profile_version", c_int32),
        ("profile_crc32", ctypes.c_uint32),
        ("drag_model", c_int32),
        ("point_count", c_int32),
        ("flags", c_int32),
        ("residual_h_mm", c_float),
        ("residual_v_mm", c_float),
    ]


_MODEL_MAP = {
    "G1": 1,
    "G2": 2,
    "GA": 3,
    "G5": 5,
    "G6": 6,
    "G7": 7,
    "G8": 8,
    "GL": 9,
}


def _float(params: Dict[str, Any], key: str, default: float) -> float:
    try:
        value = params.get(key, default)
        if value is None or value == "":
            return float(default)
        return float(value)
    except Exception:
        return float(default)


def _int(params: Dict[str, Any], key: str, default: int) -> int:
    try:
        value = params.get(key, default)
        if value is None or value == "":
            return int(default)
        return int(float(value))
    except Exception:
        return int(default)


def _configure_lib(lib):
    lib.ballistics_core_version.restype = c_char_p
    lib.ballistics_core_solve.argtypes = [POINTER(BallisticsInput), POINTER(BallisticsOutput)]
    lib.ballistics_core_solve.restype = c_int32
    # 历史 DLL 没有兼容层导出，必须保持可被模块化前后回归工具加载。
    if hasattr(lib, "ballistics_external_compat_profile_id"):
        lib.ballistics_external_compat_profile_id.restype = c_char_p
    if hasattr(lib, "ballistics_external_compat_solve"):
        lib.ballistics_external_compat_solve.argtypes = [
            POINTER(BallisticsInput), POINTER(BallisticsOutput), POINTER(BallisticsExternalCompatInfo)
        ]
        lib.ballistics_external_compat_solve.restype = c_int32
    return lib


def ballistics_sources_hash(sources: tuple[Path, ...] | list[Path]) -> str | None:
    """返回指定 C 源清单的有序指纹，供 profile 导出和编译审计共用。"""
    try:
        digest = hashlib.sha256()
        for source in sources:
            digest.update(source.name.encode("utf-8"))
            digest.update(b"\0")
            digest.update(source.read_bytes())
            digest.update(b"\0")
        return digest.hexdigest()
    except OSError:
        return None


def ballistics_core_source_hash() -> str | None:
    """返回默认完整 SDK（含当前 profile）的有序源码指纹。"""
    return ballistics_sources_hash(BALLISTICS_CORE_SOURCES)


def ballistics_compat_base_source_hash() -> str | None:
    """返回不含可训练 profile 的基础 SDK 源码指纹。

    同步训练表后 profile 文件必然变化，因此同步门禁不能拿完整 SDK 哈希判断
    物理核心是否漂移；这里专门记录核心、物理、策略和兼容执行器的固定部分。
    """
    return ballistics_sources_hash(BALLISTICS_COMPAT_BASE_SOURCES)


def ballistics_source_manifest(sources: tuple[Path, ...] | list[Path]) -> list[dict[str, str | None]]:
    """返回指定构建源清单及单文件指纹，避免 profile 被遗漏。"""
    manifest: list[dict[str, str | None]] = []
    for source in sources:
        try:
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
        except OSError:
            digest = None
        manifest.append({"path": str(source), "sha256": digest})
    return manifest


def ballistics_core_source_manifest() -> list[dict[str, str | None]]:
    """返回默认完整 SDK 的构建源清单。"""
    return ballistics_source_manifest(BALLISTICS_CORE_SOURCES)


def build_ballistics_dll(
    profile_source: str | Path | None = None,
    output_path: str | Path | None = None,
) -> Dict[str, Any]:
    """编译默认 SDK 或指定训练 profile 的临时 DLL。

    训练验证仅替换最后一个 profile 源文件，核心/物理/策略/兼容执行器始终来自
    BALLISTICS_COMPAT_BASE_SOURCES。这样临时 DLL 可以证明 profile 行为，却不会覆盖
    SDK 当前 profile，更不会触及 N32、BLE 或外部弹道板。
    """
    selected_profile = Path(profile_source) if profile_source is not None else BALLISTICS_EXTERNAL_COMPAT_PROFILE_C
    target_dll = Path(output_path) if output_path is not None else BALLISTICS_DLL_PATH
    sources = (*BALLISTICS_COMPAT_BASE_SOURCES, selected_profile)
    target_dll.parent.mkdir(parents=True, exist_ok=True)
    if not BALLISTICS_GCC.exists():
        return {"success": False, "error": f"gcc not found: {BALLISTICS_GCC}"}
    missing_sources = [str(path) for path in sources if not path.exists()]
    if missing_sources or not BALLISTICS_CORE_H.exists():
        return {
            "success": False,
            "error": "ballistics source missing",
            "missing_sources": missing_sources,
            "missing_header": None if BALLISTICS_CORE_H.exists() else str(BALLISTICS_CORE_H),
        }

    cmd = [
        str(BALLISTICS_GCC),
        "-shared",
        "-std=c99",
        "-O2",
        "-Wall",
        "-Wextra",
        "-DBALLISTICS_DLL_EXPORTS",
        # profile 制品位于 data/ 目录时仍只允许包含 SDK 私有头文件；这不是平台依赖。
        "-I",
        str(BALLISTICS_SOURCE_DIR),
        "-o",
        str(target_dll),
        *[str(source) for source in sources],
        "-lm",
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            timeout=20,
        )
    except Exception as exc:
        return {"success": False, "error": str(exc), "cmd": cmd}

    return {
        "success": proc.returncode == 0,
        "returncode": proc.returncode,
        "cmd": cmd,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "dll_path": str(target_dll),
        # source 字段保留给旧 API；sources 是实际参与构建的完整清单。
        "source": str(BALLISTICS_CORE_C),
        "sources": [str(source) for source in sources],
        "source_sha256": ballistics_sources_hash(sources),
        "source_manifest": ballistics_source_manifest(sources),
        "base_source_sha256": ballistics_compat_base_source_hash(),
        "profile_source": str(selected_profile),
    }


def load_ballistics_lib(force: bool = False):
    global _LIB, _LIB_PATH

    with _LOCK:
        if _LIB is not None and not force:
            return _LIB
        if not BALLISTICS_DLL_PATH.exists():
            build = build_ballistics_dll()
            if not build.get("success"):
                raise RuntimeError(build.get("error") or build.get("stderr") or "build failed")

        runtime_path = BALLISTICS_BUILD_DIR / f"ballistics_core_runtime_{int(time.time() * 1000)}.dll"
        shutil.copy2(BALLISTICS_DLL_PATH, runtime_path)
        _LIB = _configure_lib(ctypes.CDLL(str(runtime_path)))
        _LIB_PATH = runtime_path
        return _LIB


def reload_ballistics_lib() -> Dict[str, Any]:
    build = build_ballistics_dll()
    if not build.get("success"):
        return build
    try:
        lib = load_ballistics_lib(force=True)
        version = lib.ballistics_core_version().decode("ascii", errors="replace")
        return {
            "success": True,
            "build": build,
            "version": version,
            "runtime_dll": str(_LIB_PATH) if _LIB_PATH else None,
        }
    except Exception as exc:
        return {"success": False, "build": build, "error": str(exc)}


def _make_input(params: Dict[str, Any]) -> BallisticsInput:
    model_raw = str(params.get("model", "G1")).upper()
    inp = BallisticsInput()
    inp.abi_size = ctypes.sizeof(BallisticsInput)
    inp.bc = _float(params, "bc", 0.48)
    inp.angle_deg = _float(params, "angle_deg", 0.0)
    inp.muzzle_velocity_ms = _float(params, "velocity_ms", _float(params, "muzzle_velocity_ms", 500.0))
    inp.sight_height_mm = _float(params, "baseline_mm", _float(params, "sight_height_mm", 50.0))
    inp.zero_range_m = _float(params, "zero_range_m", 100.0)
    inp.altitude_m = _float(params, "altitude_m", 0.0)
    inp.temperature_c = _float(params, "temp_c", _float(params, "temperature_c", 15.0))
    inp.humidity_pct = _float(params, "humidity_pct", 50.0)
    inp.pressure_pa = _float(params, "pressure_pa", 101325.0)
    inp.head_wind_ms = _float(params, "head_wind_ms", 0.0)
    inp.cross_wind_ms = _float(params, "cross_wind_ms", 0.0)
    inp.drag_model = _MODEL_MAP.get(model_raw, 1)
    inp.range_m = _float(params, "range_m", 300.0)
    inp.focal_mm = _float(params, "focal_mm", 50.0)
    inp.pixel_um = _float(params, "pixel_um", 12.0)
    inp.detector_w = _int(params, "det_w", _int(params, "detector_w", 640))
    inp.detector_h = _int(params, "det_h", _int(params, "detector_h", 480))
    inp.display_w = _int(params, "disp_w", _int(params, "display_w", 1024))
    inp.display_h = _int(params, "disp_h", _int(params, "display_h", 600))
    inp.bullet_weight_g = _float(params, "bullet_weight_g", 4.0)
    inp.min_energy_j = _float(params, "shotcall_j", _float(params, "min_energy_j", 0.0))
    inp.zoom_x = _float(params, "zoom_x", _float(params, "zoom", 10.0))
    inp.target_width_m = _float(params, "target_width_m", 0.0)
    inp.reticle_min_range_m = _float(params, "reticle_min_range_m", 100.0)
    inp.reticle_max_range_m = _float(params, "reticle_max_range_m", 1500.0)
    inp.reticle_mil_per_row_at_10x = _float(params, "reticle_mil_per_row_at_10x", 1.28)
    inp.reticle_rows = _int(params, "reticle_rows", 17)
    inp.reticle_max_wind_cols = _int(params, "reticle_max_wind_cols", 6)
    return inp


def solve_ballistics_local(params: Dict[str, Any]) -> Dict[str, Any]:
    lib = load_ballistics_lib()
    inp = _make_input(params or {})
    out = BallisticsOutput()
    out.abi_size = ctypes.sizeof(BallisticsOutput)
    ret = int(lib.ballistics_core_solve(ctypes.byref(inp), ctypes.byref(out)))
    version = lib.ballistics_core_version().decode("ascii", errors="replace")

    # C ABI 的 h/v_offset_mm 历史含义是“瞄准修正”。上位机算法对比统一使用
    # 落点偏移，因此在绑定层追加明确字段；不改变 C 结构体布局和旧字段语义。
    aim_h_mm = int(out.h_offset_mm)
    aim_v_mm = int(out.v_offset_mm)
    impact_h_mm = -aim_h_mm
    impact_v_mm = -aim_v_mm

    return {
        "success": ret == 1,
        "version": version,
        "runtime_dll": str(_LIB_PATH) if _LIB_PATH else None,
        "result": {
            "result_flag": int(out.result_flag),
            "range_m": float(out.range_m),
            "effective_range_m": float(out.effective_range_m),
            "time_s": float(out.time_s),
            "final_velocity_ms": float(out.final_velocity_ms),
            "density_kg_m3": float(out.density_kg_m3),
            "drop_m": float(out.drop_m),
            "zero_drop_m": float(out.zero_drop_m),
            "vertical_correction_m": float(out.vertical_correction_m),
            "wind_drift_m": float(out.wind_drift_m),
            "windage_correction_m": float(out.windage_correction_m),
            "elevation_mil": float(out.elevation_mil),
            "windage_mil": float(out.windage_mil),
            "elevation_moa": float(out.elevation_moa),
            "windage_moa": float(out.windage_moa),
            "x_offset_px_f": float(out.x_offset_px_f),
            "y_offset_px_f": float(out.y_offset_px_f),
            "h_offset_mm": aim_h_mm,
            "v_offset_mm": aim_v_mm,
            "aim_correction_mm": {"h": aim_h_mm, "v": aim_v_mm},
            "impact_offset_mm": {"h": impact_h_mm, "v": impact_v_mm},
            "coordinate_contract": {
                "comparison_semantics": "impact_offset_mm",
                "horizontal_positive": "right",
                "vertical_positive": "up",
                "legacy_hv_semantics": "aim_correction_mm",
            },
            "x_offset_px": int(out.x_offset_px),
            "y_offset_px": int(out.y_offset_px),
            "energy_j": float(out.energy_j),
            "min_energy_j": float(out.min_energy_j),
            "shot_margin_pct": float(out.shot_margin_pct),
            "target_angular_mil": float(out.target_angular_mil),
            "reticle_raw_row": float(out.reticle_raw_row),
            "reticle_x_pct": float(out.reticle_x_pct),
            "reticle_y_pct": float(out.reticle_y_pct),
            "shot_status": int(out.shot_status),
            "hud_fault": int(out.hud_fault),
            "reticle_row": int(out.reticle_row),
            "reticle_col": int(out.reticle_col),
            "reticle_side": int(out.reticle_side),
            "show_x": bool(out.show_x),
            "show_aim_dot": bool(out.show_aim_dot),
            "can_shoot": bool(out.can_shoot),
            "reticle_flags": int(out.reticle_flags),
        },
        "input": {
            "bc": float(inp.bc),
            "velocity_ms": float(inp.muzzle_velocity_ms),
            "range_m": float(inp.range_m),
            "zero_range_m": float(inp.zero_range_m),
            "drag_model": int(inp.drag_model),
        },
    }
