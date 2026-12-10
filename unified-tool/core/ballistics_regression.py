from __future__ import annotations

import csv
import contextlib
import hashlib
import json
import math
import sys
import time
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.ballistics_runner import (
    BALLISTICS_CORE_C,
    BALLISTICS_CORE_SOURCES,
    BALLISTICS_DLL_PATH,
    ballistics_core_source_hash,
    ballistics_core_source_manifest,
    solve_ballistics_local,
)


ROOT = Path(__file__).resolve().parents[1]
REF_PATH = Path(r"C:\UserData\AppData\Local\Temp\codex_py_ballisticcalc_ref")
DATA_DIR = ROOT / "data" / "ballistics_regression"
REFERENCE_CACHE_DIR = DATA_DIR / "reference_cache"
RUNS_DIR = DATA_DIR / "runs"
RUNS_INDEX = DATA_DIR / "runs.json"

REFERENCE_METHOD = "py_ballisticcalc_RK4_wind_vector_v1"
METRIC_KEYS = ("time_s", "final_velocity_ms", "energy_j", "elevation_mil", "windage_mil")
CASE_FIELDS = (
    "model",
    "bc",
    "velocity_ms",
    "bullet_weight_g",
    "zero_range_m",
    "range_m",
    "sight_height_mm",
    "angle_deg",
    "head_wind_ms",
    "cross_wind_ms",
    "altitude_m",
    "temp_c",
    "humidity_pct",
    "pressure_pa",
)

if REF_PATH.exists() and str(REF_PATH) not in sys.path:
    sys.path.insert(0, str(REF_PATH))


def _load_reference_lib():
    from py_ballisticcalc import (  # type: ignore
        Ammo,
        Angular,
        Atmo,
        Calculator,
        Distance,
        DragModel,
        Shot,
        TableG1,
        TableG7,
        Unit,
        Velocity,
        Weapon,
        Wind,
    )

    return {
        "Ammo": Ammo,
        "Angular": Angular,
        "Atmo": Atmo,
        "Calculator": Calculator,
        "Distance": Distance,
        "DragModel": DragModel,
        "Shot": Shot,
        "TableG1": TableG1,
        "TableG7": TableG7,
        "Unit": Unit,
        "Velocity": Velocity,
        "Weapon": Weapon,
        "Wind": Wind,
    }


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _run_stamp() -> str:
    return datetime.now().strftime("ballistic_reg_%Y%m%d_%H%M%S_%f")[:-3]


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return float(default)
        number = float(value)
        return number if math.isfinite(number) else float(default)
    except Exception:
        return float(default)


def _normalize_case(case: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(case)
    normalized["model"] = str(normalized.get("model", "G1")).upper()
    defaults = {
        "bc": 0.48,
        "velocity_ms": 500.0,
        "bullet_weight_g": 4.0,
        "zero_range_m": 100.0,
        "range_m": 300.0,
        "sight_height_mm": normalized.get("baseline_mm", 50.0),
        "angle_deg": 0.0,
        "head_wind_ms": 0.0,
        "cross_wind_ms": 0.0,
        "altitude_m": 0.0,
        "temp_c": normalized.get("temperature_c", 15.0),
        "humidity_pct": 50.0,
        "pressure_pa": 101325.0,
    }
    for key, default in defaults.items():
        normalized[key] = _safe_float(normalized.get(key, default), float(default))
    normalized.setdefault("name", f"{normalized['model']} {normalized['range_m']:.0f}m angle{normalized['angle_deg']:.0f}")
    return normalized


def build_default_cases(matrix: str = "coverage") -> list[dict[str, Any]]:
    baseline_cases: list[dict[str, Any]] = [
        dict(name="223 REM 55gr V-MAX 300m", model="G1", bc=0.255, velocity_ms=990, bullet_weight_g=3.56,
             zero_range_m=100, range_m=300, sight_height_mm=50, cross_wind_ms=0),
        dict(name="5.56 NATO 62gr FMJ 300m", model="G1", bc=0.304, velocity_ms=920, bullet_weight_g=4.02,
             zero_range_m=100, range_m=300, sight_height_mm=50, cross_wind_ms=0),
        dict(name="243 WIN 95gr SST 400m", model="G1", bc=0.355, velocity_ms=940, bullet_weight_g=6.16,
             zero_range_m=180, range_m=400, sight_height_mm=50, cross_wind_ms=0),
        dict(name="6.5 Creedmoor 143gr ELD-X 600m wind4", model="G7", bc=0.315, velocity_ms=823, bullet_weight_g=9.27,
             zero_range_m=200, range_m=600, sight_height_mm=50, cross_wind_ms=4),
        dict(name="308 WIN 168gr Match 300m", model="G7", bc=0.223, velocity_ms=808, bullet_weight_g=10.89,
             zero_range_m=100, range_m=300, sight_height_mm=50, cross_wind_ms=0),
        dict(name="308 WIN 168gr Match 300m uphill20", model="G7", bc=0.223, velocity_ms=808, bullet_weight_g=10.89,
             zero_range_m=100, range_m=300, sight_height_mm=50, cross_wind_ms=0, angle_deg=20),
        dict(name="308 WIN 168gr Match 300m uphill35", model="G7", bc=0.223, velocity_ms=808, bullet_weight_g=10.89,
             zero_range_m=100, range_m=300, sight_height_mm=50, cross_wind_ms=0, angle_deg=35),
        dict(name="308 WIN 168gr Match 600m wind4", model="G7", bc=0.223, velocity_ms=808, bullet_weight_g=10.89,
             zero_range_m=100, range_m=600, sight_height_mm=50, cross_wind_ms=4),
        dict(name="300 WM 178gr ELD-X 800m wind4", model="G7", bc=0.278, velocity_ms=900, bullet_weight_g=11.53,
             zero_range_m=200, range_m=800, sight_height_mm=50, cross_wind_ms=4),
    ]
    user_g1_base = dict(
        model="G1", bc=0.48, velocity_ms=500, bullet_weight_g=4.0,
        zero_range_m=100, sight_height_mm=20, angle_deg=20,
        head_wind_ms=-2, cross_wind_ms=1, altitude_m=264, temp_c=29,
        humidity_pct=45, pressure_pa=98183,
    )
    quick_cases = baseline_cases + [
        dict(user_g1_base, name=f"user G1 500m/s {range_m}m tilt20 wind", range_m=range_m)
        for range_m in (50, 100, 150, 200, 250, 300)
    ]
    if matrix == "quick":
        return [_normalize_case(c) for c in quick_cases]

    ranges_m = tuple(range(50, 2001, 50))
    angles_deg = (-20, 0, 20, 35)
    profiles: list[dict[str, Any]] = [
        dict(
            tag="G1-low-field",
            model="G1", bc=0.48, velocity_ms=500, bullet_weight_g=4.0,
            zero_range_m=100, sight_height_mm=20,
            head_wind_ms=-2, cross_wind_ms=1,
            altitude_m=264, temp_c=29, humidity_pct=45, pressure_pa=98183,
        ),
        dict(
            tag="G1-fast-flat",
            model="G1", bc=0.304, velocity_ms=920, bullet_weight_g=4.02,
            zero_range_m=100, sight_height_mm=50,
            head_wind_ms=0, cross_wind_ms=0,
            altitude_m=0, temp_c=15, humidity_pct=50, pressure_pa=101325,
        ),
        dict(
            tag="G1-long-high-bc-wind",
            model="G1", bc=0.62, velocity_ms=850, bullet_weight_g=10.0,
            zero_range_m=200, sight_height_mm=50,
            head_wind_ms=3, cross_wind_ms=5,
            altitude_m=1500, temp_c=5, humidity_pct=35, pressure_pa=85000,
        ),
        dict(
            tag="G7-reference-wind",
            model="G7", bc=0.223, velocity_ms=808, bullet_weight_g=10.89,
            zero_range_m=100, sight_height_mm=50,
            head_wind_ms=0, cross_wind_ms=4,
            altitude_m=0, temp_c=15, humidity_pct=50, pressure_pa=101325,
        ),
    ]
    coverage_cases: list[dict[str, Any]] = []
    for profile in profiles:
        for angle in angles_deg:
            for range_m in ranges_m:
                coverage_cases.append(
                    dict(
                        profile,
                        name=f"coverage {profile['tag']} {range_m}m angle{angle}",
                        range_m=range_m,
                        angle_deg=angle,
                        coverage_group=profile["tag"],
                    )
                )
    return [_normalize_case(c) for c in (quick_cases + coverage_cases)]


def case_cache_key(case: dict[str, Any]) -> str:
    normalized = _normalize_case(case)
    payload = {
        "reference_method": REFERENCE_METHOD,
        "case": {key: normalized.get(key) for key in CASE_FIELDS},
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _cache_path(cache_key: str) -> Path:
    return REFERENCE_CACHE_DIR / f"{cache_key}.json"


def _read_cached_reference(cache_key: str) -> dict[str, Any] | None:
    path = _cache_path(cache_key)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _write_cached_reference(cache_key: str, entry: dict[str, Any]) -> None:
    REFERENCE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _cache_path(cache_key).write_text(json.dumps(entry, ensure_ascii=False, indent=2), encoding="utf-8")


def _drag_table(model: str, lib: dict[str, Any]):
    return lib["TableG7"] if model.upper() == "G7" else lib["TableG1"]


def _grain(weight_g: float) -> float:
    return weight_g * 15.4323583529


def solve_reference(case: dict[str, Any], *, use_cache: bool = True, refresh_cache: bool = False) -> dict[str, Any]:
    normalized = _normalize_case(case)
    cache_key = case_cache_key(normalized)
    if use_cache and not refresh_cache:
        cached = _read_cached_reference(cache_key)
        if cached is not None:
            cached = dict(cached)
            cached["cache"] = "hit"
            cached["cache_key"] = cache_key
            return cached

    lib = _load_reference_lib()
    try:
        dm = lib["DragModel"](
            normalized["bc"],
            _drag_table(normalized["model"], lib),
            lib["Unit"].Grain(_grain(normalized["bullet_weight_g"])),
        )
        ammo = lib["Ammo"](dm, lib["Velocity"](normalized["velocity_ms"], lib["Unit"].MPS))
        weapon = lib["Weapon"](sight_height=lib["Distance"](normalized["sight_height_mm"], lib["Unit"].Millimeter))
        atmo = lib["Atmo"](
            altitude=lib["Distance"](normalized["altitude_m"], lib["Unit"].Meter),
            pressure=lib["Unit"].hPa(normalized["pressure_pa"] / 100.0),
            temperature=lib["Unit"].Celsius(normalized["temp_c"]),
            humidity=normalized["humidity_pct"],
        )
        winds = []
        hw = normalized["head_wind_ms"]
        cw = normalized["cross_wind_ms"]
        wind_speed = math.hypot(hw, cw)
        if wind_speed > 1e-9:
            direction_from = math.degrees(math.atan2(cw, hw)) % 360.0
            winds.append(
                lib["Wind"](
                    velocity=lib["Velocity"](wind_speed, lib["Unit"].MPS),
                    direction_from=lib["Angular"](direction_from, lib["Unit"].Degree),
                )
            )
        zero_shot = lib["Shot"](
            ammo=ammo,
            weapon=weapon,
            atmo=atmo,
            winds=winds,
            look_angle=lib["Angular"](0, lib["Unit"].Degree),
        )
        calc = lib["Calculator"]()
        calc.set_weapon_zero(zero_shot, lib["Distance"](normalized["zero_range_m"], lib["Unit"].Meter))
        shot = lib["Shot"](
            ammo=ammo,
            weapon=weapon,
            atmo=atmo,
            winds=winds,
            look_angle=lib["Angular"](normalized["angle_deg"], lib["Unit"].Degree),
        )
        horizontal_range_m = normalized["range_m"] * math.cos(math.radians(normalized["angle_deg"]))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            warning_cls = getattr(lib["Calculator"].__module__, "Warning", None)
            with contextlib.redirect_stderr(sys.stdout):
                result = calc.fire(
                    shot,
                    trajectory_range=lib["Distance"](horizontal_range_m, lib["Unit"].Meter),
                    trajectory_step=lib["Distance"](horizontal_range_m, lib["Unit"].Meter),
                    extra_data=True,
                )
        row = result[-1]
        entry: dict[str, Any] = {
            "status": "ok",
            "error": "",
            "reference_method": REFERENCE_METHOD,
            "created_at": _utc_now(),
            "metrics": {
                "time_s": float(row.time),
                "final_velocity_ms": row.velocity.get_in(lib["Unit"].MPS),
                "elevation_mil": -row.drop_angle.get_in(lib["Unit"].Mil),
                "windage_mil": -row.windage_angle.get_in(lib["Unit"].Mil),
                "energy_j": row.energy.get_in(lib["Unit"].Joule),
            },
        }
    except Exception as exc:
        entry = {
            "status": "reference_unreachable",
            "error": str(exc),
            "reference_method": REFERENCE_METHOD,
            "created_at": _utc_now(),
            "metrics": {key: math.nan for key in METRIC_KEYS},
        }

    if use_cache:
        _write_cached_reference(cache_key, entry)
    entry = dict(entry)
    entry["cache"] = "miss"
    entry["cache_key"] = cache_key
    return entry


def _local_params(case: dict[str, Any]) -> dict[str, Any]:
    normalized = _normalize_case(case)
    return {
        "bc": normalized["bc"],
        "model": normalized["model"],
        "velocity_ms": normalized["velocity_ms"],
        "bullet_weight_g": normalized["bullet_weight_g"],
        "baseline_mm": normalized["sight_height_mm"],
        "zero_range_m": normalized["zero_range_m"],
        "range_m": normalized["range_m"],
        "altitude_m": normalized["altitude_m"],
        "temp_c": normalized["temp_c"],
        "humidity_pct": normalized["humidity_pct"],
        "pressure_pa": normalized["pressure_pa"],
        "head_wind_ms": normalized["head_wind_ms"],
        "cross_wind_ms": normalized["cross_wind_ms"],
        "angle_deg": normalized["angle_deg"],
        "focal_mm": 50,
        "pixel_um": 12,
        "det_w": 640,
        "det_h": 480,
        "disp_w": 1024,
        "disp_h": 600,
    }


def solve_local(case: dict[str, Any]) -> dict[str, Any]:
    normalized = _normalize_case(case)
    res = solve_ballistics_local(_local_params(normalized))
    if not res.get("success"):
        return {
            "status": "local_error",
            "error": res.get("error") or "local C solve failed",
            "metrics": {key: math.nan for key in METRIC_KEYS},
            "raw": res,
        }
    out = res["result"]
    bw_kg = normalized["bullet_weight_g"] / 1000.0
    energy_j = 0.5 * bw_kg * out["final_velocity_ms"] * out["final_velocity_ms"]
    return {
        "status": "ok",
        "error": "",
        "metrics": {
            "time_s": out["time_s"],
            "final_velocity_ms": out["final_velocity_ms"],
            "elevation_mil": out["elevation_mil"],
            "windage_mil": out["windage_mil"],
            "energy_j": energy_j,
        },
        "version": res.get("version"),
        "runtime_dll": res.get("runtime_dll"),
    }


def _diff(local: dict[str, float], ref: dict[str, float], key: str) -> tuple[float, float]:
    delta = local[key] - ref[key]
    pct = delta / ref[key] * 100.0 if abs(ref[key]) > 1e-9 else math.nan
    return delta, pct


def _json_safe(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


def _source_hash() -> str | None:
    return ballistics_core_source_hash()


def _row_for_case(case: dict[str, Any], *, use_cache: bool, refresh_cache: bool) -> tuple[dict[str, Any], str]:
    normalized = _normalize_case(case)
    row: dict[str, Any] = {
        "name": normalized["name"],
        "model": normalized["model"],
        "coverage_group": normalized.get("coverage_group", ""),
        "bc": normalized["bc"],
        "range_m": normalized["range_m"],
        "zero_m": normalized["zero_range_m"],
        "angle_deg": normalized["angle_deg"],
        "head_wind_ms": normalized["head_wind_ms"],
        "cross_wind_ms": normalized["cross_wind_ms"],
        "status": "ok",
        "error": "",
    }
    ref = solve_reference(normalized, use_cache=use_cache, refresh_cache=refresh_cache)
    cache_state = str(ref.get("cache") or "none")
    local = solve_local(normalized) if ref.get("status") == "ok" else {
        "status": "skipped",
        "error": "reference not reachable",
        "metrics": {key: math.nan for key in METRIC_KEYS},
    }
    if ref.get("status") != "ok":
        row["status"] = ref.get("status", "reference_error")
        row["error"] = ref.get("error", "")
    elif local.get("status") != "ok":
        row["status"] = local.get("status", "local_error")
        row["error"] = local.get("error", "")

    ref_metrics = ref.get("metrics", {})
    local_metrics = local.get("metrics", {})
    for key in METRIC_KEYS:
        ref_value = float(ref_metrics.get(key, math.nan))
        local_value = float(local_metrics.get(key, math.nan))
        row[f"ref_{key}"] = ref_value
        row[f"local_{key}"] = local_value
        if row["status"] == "ok":
            delta, pct = _diff(local_metrics, ref_metrics, key)
            row[f"delta_{key}"] = delta
            row[f"delta_{key}_pct"] = pct
        else:
            row[f"delta_{key}"] = math.nan
            row[f"delta_{key}_pct"] = math.nan
    row["reference_cache"] = cache_state
    row["reference_cache_key"] = ref.get("cache_key", "")
    return row, cache_state


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok_rows = [r for r in rows if r.get("status") == "ok"]
    status_counts: dict[str, int] = {}
    for row in rows:
        status = str(row.get("status", "unknown"))
        status_counts[status] = status_counts.get(status, 0) + 1

    def max_abs(key: str) -> float | None:
        values = [abs(float(r.get(key, math.nan))) for r in ok_rows if math.isfinite(float(r.get(key, math.nan)))]
        return max(values) if values else None

    def worst_rows(key: str, limit: int = 5) -> list[dict[str, Any]]:
        ranked = [r for r in ok_rows if math.isfinite(float(r.get(key, math.nan)))]
        ranked.sort(key=lambda r: abs(float(r.get(key, 0))), reverse=True)
        out: list[dict[str, Any]] = []
        for r in ranked[:limit]:
            out.append({
                "name": r.get("name"),
                "model": r.get("model"),
                "coverage_group": r.get("coverage_group"),
                "range_m": r.get("range_m"),
                "angle_deg": r.get("angle_deg"),
                key: r.get(key),
                "delta_elevation_mil": r.get("delta_elevation_mil"),
                "delta_final_velocity_ms_pct": r.get("delta_final_velocity_ms_pct"),
                "delta_windage_mil": r.get("delta_windage_mil"),
            })
        return out

    by_group: dict[str, dict[str, Any]] = {}
    for row in rows:
        group = row.get("coverage_group") or row.get("model") or "baseline"
        item = by_group.setdefault(str(group), {"total": 0, "ok": 0, "unreachable": 0})
        item["total"] += 1
        if row.get("status") == "ok":
            item["ok"] += 1
        else:
            item["unreachable"] += 1
    for group, item in by_group.items():
        subset = [r for r in ok_rows if (r.get("coverage_group") or r.get("model") or "baseline") == group]
        item["max_abs_velocity_pct"] = max((abs(float(r.get("delta_final_velocity_ms_pct", 0))) for r in subset), default=None)
        item["max_abs_elevation_mil"] = max((abs(float(r.get("delta_elevation_mil", 0))) for r in subset), default=None)
        item["max_abs_windage_mil"] = max((abs(float(r.get("delta_windage_mil", 0))) for r in subset), default=None)

    return {
        "total": len(rows),
        "ok": len(ok_rows),
        "status_counts": status_counts,
        "max_abs_velocity_pct": max_abs("delta_final_velocity_ms_pct"),
        "max_abs_elevation_mil": max_abs("delta_elevation_mil"),
        "max_abs_windage_mil": max_abs("delta_windage_mil"),
        "by_group": by_group,
        "worst_velocity_pct": worst_rows("delta_final_velocity_ms_pct"),
        "worst_elevation_mil": worst_rows("delta_elevation_mil"),
        "worst_windage_mil": worst_rows("delta_windage_mil"),
    }


def _write_run(run: dict[str, Any]) -> Path:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    path = RUNS_DIR / f"{run['run_id']}.json"
    path.write_text(json.dumps(_json_safe(run), ensure_ascii=False, indent=2), encoding="utf-8")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    try:
        index = json.loads(RUNS_INDEX.read_text(encoding="utf-8")) if RUNS_INDEX.exists() else []
    except Exception:
        index = []
    index.insert(0, {
        "run_id": run["run_id"],
        "created_at": run["created_at"],
        "matrix": run["matrix"],
        "summary": run["summary"],
        "path": str(path),
    })
    del index[50:]
    RUNS_INDEX.write_text(json.dumps(_json_safe(index), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def export_legacy_logs(rows: list[dict[str, Any]], *, csv_path: Path | None = None, json_path: Path | None = None) -> dict[str, str]:
    csv_path = csv_path or (ROOT / "logs" / "scope_ballistic_regression.csv")
    json_path = json_path or (ROOT / "logs" / "scope_ballistic_regression.json")
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0].keys()) if rows else []
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    json_path.write_text(json.dumps(_json_safe(rows), ensure_ascii=False, indent=2), encoding="utf-8")
    return {"csv": str(csv_path), "json": str(json_path)}


def run_regression(
    matrix: str = "coverage",
    *,
    use_cache: bool = True,
    refresh_cache: bool = False,
    write_run: bool = True,
    export_logs: bool = False,
) -> dict[str, Any]:
    start = time.perf_counter()
    matrix = matrix if matrix in {"quick", "coverage"} else "coverage"
    cases = build_default_cases(matrix)
    rows: list[dict[str, Any]] = []
    cache_hits = 0
    cache_misses = 0
    for case in cases:
        row, cache_state = _row_for_case(case, use_cache=use_cache, refresh_cache=refresh_cache)
        rows.append(row)
        if cache_state == "hit":
            cache_hits += 1
        elif cache_state == "miss":
            cache_misses += 1

    summary = summarize(rows)
    run_id = _run_stamp()
    run = {
        "success": True,
        "run_id": run_id,
        "created_at": _utc_now(),
        "elapsed_s": time.perf_counter() - start,
        "matrix": matrix,
        "reference_method": REFERENCE_METHOD,
        "reference_cache": {
            "enabled": bool(use_cache),
            "refresh": bool(refresh_cache),
            "hits": cache_hits,
            "misses": cache_misses,
            "dir": str(REFERENCE_CACHE_DIR),
        },
        "core": {
            # source 保留给旧报告读取方；sources 才是本次真实回归的全量源清单。
            "source": str(BALLISTICS_CORE_C),
            "sources": [str(path) for path in BALLISTICS_CORE_SOURCES],
            "source_sha256": _source_hash(),
            "source_manifest": ballistics_core_source_manifest(),
            "dll": str(BALLISTICS_DLL_PATH),
        },
        "summary": summary,
        "rows": rows,
    }
    if write_run:
        run["run_path"] = str(_write_run(run))
    if export_logs:
        run["legacy_logs"] = export_legacy_logs(rows)
    return _json_safe(run)


def list_runs(limit: int = 20) -> dict[str, Any]:
    try:
        index = json.loads(RUNS_INDEX.read_text(encoding="utf-8")) if RUNS_INDEX.exists() else []
    except Exception as exc:
        return {"success": False, "error": str(exc), "runs": []}
    return {"success": True, "runs": index[: max(1, int(limit))]}


def get_run(run_id: str) -> dict[str, Any]:
    safe = "".join(ch for ch in str(run_id) if ch.isalnum() or ch in "_-.")
    path = RUNS_DIR / f"{safe}.json"
    if not path.exists():
        return {"success": False, "error": f"run not found: {run_id}"}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        data["success"] = True
        return data
    except Exception as exc:
        return {"success": False, "error": str(exc)}
