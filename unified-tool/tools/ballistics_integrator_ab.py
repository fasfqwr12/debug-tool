"""Repeatable A/B validation for the compact local C ballistics integrator.

This deliberately uses the same cached py-ballisticcalc reference cases as the
normal regression.  It compiles candidate DLLs beside the normal build output
without replacing the DLL used by the upper-computer service.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import math
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.ballistics_regression import (
    METRIC_KEYS,
    _local_params,
    build_default_cases,
    solve_reference,
)
from core.ballistics_runner import (
    BALLISTICS_CORE_C,
    BALLISTICS_CORE_SOURCES,
    BALLISTICS_GCC,
    BallisticsInput,
    BallisticsOutput,
    _make_input,
    ballistics_core_source_hash,
    ballistics_core_source_manifest,
)


BUILD_DIR = ROOT / "core" / "algo_c" / "build" / "ballistics_integrator_ab"
REPORT_DIR = ROOT / "data" / "ballistics_regression" / "integrator_ab"

INTEGRATOR_EULER = 0
INTEGRATOR_RK2 = 1
DEFAULT_CONFIGS = (
    {"id": "euler_1ms", "integrator": INTEGRATOR_EULER, "dt_s": 0.001},
    {"id": "euler_0p5ms", "integrator": INTEGRATOR_EULER, "dt_s": 0.0005},
    {"id": "rk2_2ms", "integrator": INTEGRATOR_RK2, "dt_s": 0.002},
    {"id": "rk2_1ms", "integrator": INTEGRATOR_RK2, "dt_s": 0.001},
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _stamp() -> str:
    return datetime.now().strftime("ballistic_integrator_ab_%Y%m%d_%H%M%S_%f")[:-3]


def _safe_json(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(key): _safe_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_json(item) for item in value]
    return value


def _source_hash() -> str:
    value = ballistics_core_source_hash()
    if value is None:
        raise RuntimeError("ballistics source hash unavailable")
    return value


def _compile_candidate(config: dict[str, Any]) -> Path:
    if not BALLISTICS_GCC.is_file():
        raise RuntimeError(f"gcc not found: {BALLISTICS_GCC}")
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    path = BUILD_DIR / f"ballistics_core_{config['id']}.dll"
    command = [
        str(BALLISTICS_GCC),
        "-shared",
        "-std=c99",
        "-O2",
        "-Wall",
        "-Wextra",
        "-DBALLISTICS_DLL_EXPORTS",
        f"-DBALLISTICS_INTEGRATOR={int(config['integrator'])}",
        f"-DBALLISTICS_DT_S={float(config['dt_s']):.9g}f",
        "-o",
        str(path),
        *[str(source) for source in BALLISTICS_CORE_SOURCES],
        "-lm",
    ]
    process = subprocess.run(command, cwd=str(ROOT), capture_output=True, text=True, timeout=30)
    if process.returncode != 0:
        raise RuntimeError(
            f"compile {config['id']} failed ({process.returncode}): {process.stderr.strip() or process.stdout.strip()}"
        )
    return path


def _load(path: Path):
    lib = ctypes.CDLL(str(path))
    lib.ballistics_core_version.restype = ctypes.c_char_p
    lib.ballistics_core_solve.argtypes = [ctypes.POINTER(BallisticsInput), ctypes.POINTER(BallisticsOutput)]
    lib.ballistics_core_solve.restype = ctypes.c_int32
    return lib


def _solve(lib: Any, case: dict[str, Any]) -> dict[str, Any]:
    params = _local_params(case)
    inp = _make_input(params)
    out = BallisticsOutput()
    out.abi_size = ctypes.sizeof(BallisticsOutput)
    status = int(lib.ballistics_core_solve(ctypes.byref(inp), ctypes.byref(out)))
    if status != 1:
        return {"status": "local_error", "error": f"ballistics_core_solve returned {status}"}
    bullet_weight_kg = float(case["bullet_weight_g"]) / 1000.0
    return {
        "status": "ok",
        "metrics": {
            "time_s": float(out.time_s),
            "final_velocity_ms": float(out.final_velocity_ms),
            "energy_j": 0.5 * bullet_weight_kg * float(out.final_velocity_ms) ** 2,
            "elevation_mil": float(out.elevation_mil),
            "windage_mil": float(out.windage_mil),
        },
    }


def _metric_summary(rows: list[dict[str, Any]], metric: str) -> dict[str, float | int | None]:
    values = [abs(float(row[f"delta_{metric}"])) for row in rows if math.isfinite(float(row.get(f"delta_{metric}", math.nan)))]
    if not values:
        return {"count": 0, "mean_abs": None, "p95_abs": None, "max_abs": None}
    values.sort()
    p95_index = min(len(values) - 1, max(0, math.ceil(len(values) * 0.95) - 1))
    return {
        "count": len(values),
        "mean_abs": sum(values) / len(values),
        "p95_abs": values[p95_index],
        "max_abs": values[-1],
    }


def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok_rows = [row for row in rows if row.get("status") == "ok"]
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in ok_rows:
        groups.setdefault(str(row["coverage_group"]), []).append(row)

    summary: dict[str, Any] = {
        "total": len(rows),
        "ok": len(ok_rows),
        "reference_unreachable": sum(row.get("status") == "reference_unreachable" for row in rows),
        "metrics": {metric: _metric_summary(ok_rows, metric) for metric in METRIC_KEYS},
        "by_group": {},
    }
    for group, group_rows in groups.items():
        summary["by_group"][group] = {metric: _metric_summary(group_rows, metric) for metric in METRIC_KEYS}

    ranked = sorted(ok_rows, key=lambda row: abs(float(row["delta_elevation_mil"])), reverse=True)[:5]
    summary["worst_elevation"] = [
        {
            "name": row["name"],
            "group": row["coverage_group"],
            "range_m": row["range_m"],
            "angle_deg": row["angle_deg"],
            "delta_elevation_mil": row["delta_elevation_mil"],
            "delta_velocity_pct": row["delta_final_velocity_ms_pct"],
            "delta_windage_mil": row["delta_windage_mil"],
        }
        for row in ranked
    ]
    return summary


def _run_config(config: dict[str, Any], cases: list[dict[str, Any]]) -> dict[str, Any]:
    start = time.perf_counter()
    path = _compile_candidate(config)
    lib = _load(path)
    version = lib.ballistics_core_version().decode("ascii", errors="replace")
    rows: list[dict[str, Any]] = []
    for case in cases:
        reference = solve_reference(case, use_cache=True, refresh_cache=False)
        row = {
            "name": case["name"],
            "coverage_group": case.get("coverage_group") or case["model"],
            "model": case["model"],
            "range_m": case["range_m"],
            "angle_deg": case["angle_deg"],
            "status": "ok",
            "reference_cache": reference.get("cache", "none"),
        }
        if reference.get("status") != "ok":
            row["status"] = "reference_unreachable"
            row["error"] = reference.get("error", "")
            rows.append(row)
            continue
        local = _solve(lib, case)
        if local.get("status") != "ok":
            row["status"] = local.get("status", "local_error")
            row["error"] = local.get("error", "")
            rows.append(row)
            continue
        for metric in METRIC_KEYS:
            reference_value = float(reference["metrics"][metric])
            local_value = float(local["metrics"][metric])
            delta = local_value - reference_value
            row[f"ref_{metric}"] = reference_value
            row[f"local_{metric}"] = local_value
            row[f"delta_{metric}"] = delta
            row[f"delta_{metric}_pct"] = delta / reference_value * 100.0 if abs(reference_value) > 1e-9 else math.nan
        rows.append(row)
    return {
        "config": config,
        "dll": str(path),
        "version": version,
        "elapsed_s": time.perf_counter() - start,
        "summary": _summarize(rows),
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", choices=("quick", "coverage"), default="coverage")
    parser.add_argument("--no-write", action="store_true", help="print the result without persisting it")
    args = parser.parse_args()

    cases = build_default_cases(args.matrix)
    report = {
        "success": True,
        "run_id": _stamp(),
        "created_at": _utc_now(),
        "matrix": args.matrix,
        # source 保留兼容；sources/manifest 用于精确复现 A/B 构建。
        "source": str(BALLISTICS_CORE_C),
        "sources": [str(source) for source in BALLISTICS_CORE_SOURCES],
        "source_sha256": _source_hash(),
        "source_manifest": ballistics_core_source_manifest(),
        "reference": "py_ballisticcalc_RK4_wind_vector_v1 (cached)",
        "candidates": [_run_config(dict(config), cases) for config in DEFAULT_CONFIGS],
    }
    if not args.no_write:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        report_path = REPORT_DIR / f"{report['run_id']}.json"
        report_path.write_text(json.dumps(_safe_json(report), ensure_ascii=False, indent=2), encoding="utf-8")
        report["report_path"] = str(report_path)
    print(json.dumps(_safe_json(report), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
