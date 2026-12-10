#!/usr/bin/env python
"""Run the i2 accuracy fitting closed loop from a database.

The script intentionally reuses ``web_api.slipway_api.i2_accuracy_workflow_run``
so the command-line workflow, backend API, and UI are driven by the same replay
and fitting code.
"""

from __future__ import annotations

import argparse
import csv
import importlib
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


RUNTIME_GROUP_MODES = [
    "global",
    "stage",
    "stage_freq",
    "stage_freq_2k",
    "stage_freq_1k",
    "stage_freq_500",
    "stage_acc",
    "stage_base_distance",
    "stage_freq_base_distance",
    "stage_signal",
    "stage_freq_signal",
]

DIAG_GROUP_MODES = [
    "stage_distance",
    "target",
    "stage_target",
    "target_point",
    "stage_target_point",
]

BASELINES = ["dll_uncal", "dll_raw", "dll_est", "firmware", "stage_point_linear", "point_linear"]

THEORY_WORKFLOW_STEPS = [
    {
        "step": "tof_principle",
        "purpose": "Use physics to define the base distance layer before compensation.",
        "formula": "distance = c * delta_t / 2; base_mm = offset[group] + slope[group] * raw_time_point",
        "notes": [
            "ADC sample rate controls mm per raw sample point.",
            "TX repetition frequency does not replace ADC sample rate, but affects accumulation time, SNR, saturation, waveform shape, stage behavior, and range-walk bias.",
        ],
    },
    {
        "step": "waveform_replay",
        "purpose": "Replay raw waveforms through the same algorithm path and extract runtime variables.",
        "variables": [
            "stage", "freq_raw", "add_num_wave", "apd_vol", "ld_vol", "raw_point",
            "front_x10", "peak_index", "pulse_width", "peak_val", "signal_margin",
            "noise", "z_like", "base_mm", "true_mm",
        ],
    },
    {
        "step": "variable_analysis",
        "purpose": "Analyze residuals before selecting a compensation model.",
        "methods": ["global correlation", "by-stage correlation", "by-stage-frequency report", "distance bucket report", "worst-record inspection"],
    },
    {
        "step": "model_selection",
        "purpose": "Compare model families from simple to firmware-usable nonlinear forms.",
        "families": ["linear/ridge baseline", "piecewise stage/frequency/distance", "polynomial interactions", "LUT by signal/width/frequency", "spline/GAM for analysis", "tree/GBDT for rule discovery"],
    },
    {
        "step": "strict_validation",
        "purpose": "Optimize for 100 percent within target, not just MAE or p95.",
        "rule": "PASS only when validation max_abs <= target_mm",
    },
]

VARIABLE_MAP = [
    {"concept": "stage", "field": "stage", "role": "runtime group"},
    {"concept": "TX frequency", "field": "freq_raw / freq_k", "role": "group + feature"},
    {"concept": "accumulation", "field": "add_num_wave / acc_100", "role": "feature"},
    {"concept": "raw time point", "field": "raw_point, front_x10, peak_index", "role": "base formula candidate"},
    {"concept": "base distance", "field": "base_mm", "role": "base layer"},
    {"concept": "truth", "field": "true_mm", "role": "supervision"},
    {"concept": "width", "field": "pulse_width / width_100", "role": "range-walk feature"},
    {"concept": "amplitude", "field": "peak_val / peak_val_k", "role": "range-walk feature"},
    {"concept": "signal", "field": "signal_margin / signal_k", "role": "range-walk feature"},
    {"concept": "noise", "field": "noise_max / noise_k", "role": "range-walk feature"},
    {"concept": "front-to-peak gap", "field": "front_peak_gap_100", "role": "waveform-shape feature"},
    {"concept": "APD/LD voltage", "field": "apd_vol, ld_vol", "role": "stage/electrical feature"},
    {"concept": "reflectance/target", "field": "reflectance", "role": "analysis label only"},
]


def _json_default(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    return str(value)


def _metric(metrics: Optional[Dict[str, Any]], name: str, default: float = 0.0) -> float:
    value = (metrics or {}).get(name)
    try:
        if value is None:
            return default
        return float(value)
    except Exception:
        return default


def _metric_pct_for_target(metrics: Optional[Dict[str, Any]], target_mm: float) -> float:
    target = abs(float(target_mm or 500.0))
    if target <= 30:
        return _metric(metrics, "le30_pct")
    if target <= 50:
        return _metric(metrics, "le50_pct")
    if target <= 100:
        return _metric(metrics, "le100_pct")
    if target <= 200:
        return _metric(metrics, "le200_pct")
    if target <= 300:
        return _metric(metrics, "le300_pct")
    return _metric(metrics, "le500_pct")


def _metric_count_for_target(metrics: Optional[Dict[str, Any]], target_mm: float) -> int:
    count = int(_metric(metrics, "count", 0))
    return int(round(count * _metric_pct_for_target(metrics, target_mm) / 100.0))


def _fmt_metric(metrics: Optional[Dict[str, Any]], target_mm: float = 500.0) -> str:
    if not metrics or not metrics.get("count"):
        return "n=0"
    return (
        f"n={metrics.get('count')} "
        f"mae={metrics.get('mae')} "
        f"p95={metrics.get('p95')} "
        f"max={metrics.get('max_abs')} "
        f"<={target_mm:g}={_metric_pct_for_target(metrics, target_mm)}%"
    )


def _ensure_output_dir(path: Optional[str]) -> Path:
    if path:
        out_dir = Path(path).expanduser().resolve()
    else:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        out_dir = ROOT / "data" / "i2_accuracy_workflows" / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def _prepare_db_env(db_path: Optional[str], data_dir: Optional[str]) -> Tuple[Optional[tempfile.TemporaryDirectory], str]:
    if db_path:
        src = Path(db_path).expanduser().resolve()
        if not src.exists():
            raise FileNotFoundError(f"db not found: {src}")
        if src.name.lower() == "i2_debug.db":
            chosen_data_dir = str(src.parent)
            os.environ["GL_DATA_DIR"] = chosen_data_dir
            return None, chosen_data_dir
        tmp = tempfile.TemporaryDirectory(prefix="i2_accuracy_db_")
        dst = Path(tmp.name) / "i2_debug.db"
        shutil.copy2(src, dst)
        os.environ["GL_DATA_DIR"] = tmp.name
        return tmp, tmp.name
    if data_dir:
        chosen = str(Path(data_dir).expanduser().resolve())
        os.environ["GL_DATA_DIR"] = chosen
        return None, chosen
    return None, os.environ.get("GL_DATA_DIR") or str(ROOT / "data")


def _reload_debug_modules() -> Any:
    if "core.debug_db" in sys.modules:
        importlib.reload(sys.modules["core.debug_db"])
    # This project deliberately keeps runtime .pyc modules beside editable
    # source. A plain import can resolve to runtime/web_api/slipway_api.pyc, so
    # load the editable hybrid source by path for this offline workflow.
    module_name = "_i2_accuracy_slipway_source"
    source_path = ROOT / "web_api" / "slipway_api.py"
    sys.modules.pop(module_name, None)
    spec = importlib.util.spec_from_file_location(module_name, source_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {source_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _connect_db(data_dir: str) -> sqlite3.Connection:
    db_path = Path(data_dir) / "i2_debug.db"
    if not db_path.exists():
        raise FileNotFoundError(f"i2_debug.db not found in {data_dir}")
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    return con


def _parse_csv_ints(text: Optional[str]) -> List[int]:
    if not text:
        return []
    values = []
    for item in str(text).replace(";", ",").split(","):
        item = item.strip()
        if not item:
            continue
        values.append(int(item))
    return values


def _discover_sessions(data_dir: str, sessions_arg: Optional[str]) -> List[int]:
    if sessions_arg and str(sessions_arg).strip().lower() != "all":
        return _parse_csv_ints(sessions_arg)
    con = _connect_db(data_dir)
    try:
        rows = con.execute(
            """
            SELECT s.id, COUNT(rs.id) AS n,
                   SUM(CASE WHEN COALESCE(rs.actual_pos_mm, rs.target_mm, 0) > 0 THEN 1 ELSE 0 END) AS truth_n
            FROM debug_sessions s
            JOIN range_snapshots rs ON rs.session_id = s.id
            GROUP BY s.id
            HAVING n > 0 AND truth_n > 0
            ORDER BY s.id
            """
        ).fetchall()
        return [int(row["id"]) for row in rows]
    finally:
        con.close()


def _session_summary(data_dir: str, sessions: Sequence[int]) -> List[Dict[str, Any]]:
    if not sessions:
        return []
    con = _connect_db(data_dir)
    try:
        q_marks = ",".join("?" for _ in sessions)
        rows = con.execute(
            f"""
            SELECT s.id, s.project_name, s.note, COUNT(rs.id) AS snap_count,
                   SUM(CASE WHEN COALESCE(rs.actual_pos_mm, rs.target_mm, 0) > 0 THEN 1 ELSE 0 END) AS truth_count,
                   MIN(COALESCE(NULLIF(rs.actual_pos_mm, 0), rs.target_mm)) AS min_mm,
                   MAX(COALESCE(rs.actual_pos_mm, rs.target_mm)) AS max_mm,
                   GROUP_CONCAT(DISTINCT rs.stage) AS stages,
                   GROUP_CONCAT(DISTINCT rs.reflectance) AS reflectance
            FROM debug_sessions s
            LEFT JOIN range_snapshots rs ON rs.session_id = s.id
            WHERE s.id IN ({q_marks})
            GROUP BY s.id
            ORDER BY s.id
            """,
            list(sessions),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        con.close()


def _summarize_result(result: Dict[str, Any], target_mm: float) -> Dict[str, Any]:
    metrics = result.get("metrics") or {}
    all_fit = metrics.get("all_fit") or {}
    test_fit = metrics.get("test_fit") or {}
    train_fit = metrics.get("train_fit") or {}
    best_candidate = (result.get("model_candidates") or [{}])[0]
    cand_test = best_candidate.get("test") or {}
    meets_p95 = bool(
        _metric(test_fit, "count") > 0
        and _metric(test_fit, "p95", 1e18) <= target_mm
        and _metric_pct_for_target(test_fit, target_mm) >= 95.0
    )
    meets_strict = bool(
        _metric(test_fit, "count") > 0
        and _metric(test_fit, "max_abs", 1e18) <= target_mm
    )
    return {
        "success": bool(result.get("success")),
        "error": result.get("error"),
        "baseline": result.get("baseline"),
        "group_mode": result.get("group_mode"),
        "used": result.get("used") or result.get("records_used"),
        "loaded": result.get("loaded"),
        "train_count": result.get("train_count"),
        "test_count": result.get("test_count"),
        "all_fit": all_fit,
        "train_fit": train_fit,
        "test_fit": test_fit,
        "best_candidate_key": best_candidate.get("key"),
        "best_candidate_label": best_candidate.get("label"),
        "best_candidate_test": cand_test,
        "target_mm": target_mm,
        "meets_p95_target": meets_p95,
        "meets_strict_target": meets_strict,
        "meets_target": meets_strict,
        "warnings": result.get("warnings") or [],
    }


def _rank_key(run: Dict[str, Any]) -> Tuple[float, float, float, float, int]:
    summary = run.get("summary") or {}
    m = summary.get("test_fit") or {}
    if not summary.get("success") or _metric(m, "count") <= 0:
        return (1.0, 1e18, 1e18, 1e18, 999999)
    target_mm = float(summary.get("target_mm") or 500.0)
    return (
        -_metric_pct_for_target(m, target_mm),
        _metric(m, "p95", 1e18),
        _metric(m, "max_abs", 1e18),
        _metric(m, "mae", 1e18),
        int(summary.get("used") or 999999),
    )


def _top_correlations(result: Dict[str, Any], limit: int = 8) -> List[Dict[str, Any]]:
    out = []
    for group in ((result.get("feature_analysis") or {}).get("by_stage") or []):
        out.append({
            "group": group.get("label") or group.get("key"),
            "count": group.get("count"),
            "top": [
                {
                    "name": item.get("name"),
                    "label": item.get("label"),
                    "corr": item.get("corr"),
                    "abs_corr": item.get("abs_corr"),
                }
                for item in (group.get("top") or [])[:limit]
            ],
        })
    return out


def _worst_records(result: Dict[str, Any], limit: int = 50) -> List[Dict[str, Any]]:
    rows = []
    for rec in result.get("records") or []:
        item = {
            "id": rec.get("id"),
            "session_id": rec.get("session_id"),
            "stage": rec.get("stage"),
            "target_label": rec.get("target_label"),
            "target_point_label": rec.get("target_point_label"),
            "true_mm": rec.get("true_mm"),
            "base_mm": rec.get("base_mm"),
            "fit_mm": rec.get("fit_mm"),
            "raw_error_mm": rec.get("raw_error_mm"),
            "fit_error_mm": rec.get("fit_error_mm"),
            "freq_raw": rec.get("freq_raw"),
            "freq_family": rec.get("freq_family"),
            "front_x10": rec.get("front_x10"),
            "peak_index": rec.get("peak_index"),
            "peak_val": rec.get("peak_val"),
            "signal_margin": rec.get("signal_margin"),
            "noise_max": rec.get("noise_max"),
            "add_num_wave": rec.get("add_num_wave"),
            "apd_vol": rec.get("apd_vol"),
            "ld_vol": rec.get("ld_vol"),
            "group_label": rec.get("group_label"),
            "split": rec.get("split"),
            "model_source": rec.get("model_source"),
        }
        rows.append(item)
    rows.sort(key=lambda row: abs(float(row.get("fit_error_mm") or 0.0)), reverse=True)
    return rows[:limit]


def _report_sections(result: Dict[str, Any]) -> Dict[str, Any]:
    report = result.get("accuracy_report") or {}
    sections = {}
    for key in (
        "overall", "by_session", "by_target", "by_target_point", "by_stage",
        "by_stage_freq", "by_stage_target", "by_stage_target_point",
        "by_distance", "by_group", "by_freq", "by_split",
    ):
        rows = report.get(key) or []
        sections[key] = rows
    return sections


def _model_candidate_summaries(result: Dict[str, Any], limit: int = 12) -> List[Dict[str, Any]]:
    rows = []
    for item in (result.get("model_candidates") or [])[:limit]:
        rows.append({
            "key": item.get("key"),
            "label": item.get("label"),
            "feature_count": len(item.get("feature_names") or []),
            "grouped": item.get("grouped"),
            "all": item.get("all"),
            "test": item.get("test"),
            "train": item.get("train"),
        })
    return rows


def _find_feature_corr(feature_analysis: Dict[str, Any], feature_name: str) -> List[Dict[str, Any]]:
    out = []
    for section_name, groups in (feature_analysis or {}).items():
        if not isinstance(groups, list):
            continue
        for group in groups or []:
            if not isinstance(group, dict):
                continue
            for item in group.get("features") or group.get("top") or []:
                if not isinstance(item, dict):
                    continue
                if item.get("name") != feature_name:
                    continue
                out.append({
                    "section": section_name,
                    "group": group.get("label") or group.get("key"),
                    "count": group.get("count"),
                    "corr": item.get("corr"),
                    "abs_corr": item.get("abs_corr"),
                    "mean": item.get("mean"),
                    "std": item.get("std"),
                })
    out.sort(key=lambda row: row.get("abs_corr") if row.get("abs_corr") is not None else -1, reverse=True)
    return out


def _compact_report_rows(rows: Sequence[Dict[str, Any]], limit: int = 12) -> List[Dict[str, Any]]:
    out = []
    for row in (rows or [])[:limit]:
        out.append({
            "key": row.get("key"),
            "label": row.get("label"),
            "raw": row.get("raw"),
            "fit": row.get("fit"),
            "improve_mae": row.get("improve_mae"),
        })
    return out


def _build_scientific_analysis(result: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
    summary = ((payload.get("best_runtime") or {}).get("summary") or {})
    metrics = result.get("metrics") or {}
    test_fit = metrics.get("test_fit") or summary.get("test_fit") or {}
    all_fit = metrics.get("all_fit") or summary.get("all_fit") or {}
    target_mm = float(payload.get("target_mm") or 500.0)
    test_count = int(_metric(test_fit, "count", 0))
    all_count = int(_metric(all_fit, "count", 0))
    test_ok = _metric_count_for_target(test_fit, target_mm)
    all_ok = _metric_count_for_target(all_fit, target_mm)
    feature_analysis = result.get("feature_analysis") or {}
    report = result.get("accuracy_report") or {}
    freq_corr = _find_feature_corr(feature_analysis, "freq_k")
    base_formula = result.get("base_formula") or {}
    model_candidates = _model_candidate_summaries(result)
    best_candidate = model_candidates[0] if model_candidates else {}
    return {
        "methodology": THEORY_WORKFLOW_STEPS,
        "variable_map": VARIABLE_MAP,
        "base_formula_decision": {
            "baseline": result.get("baseline"),
            "applied": base_formula.get("applied"),
            "formula": base_formula.get("formula"),
            "reason": base_formula.get("reason"),
            "fallback": base_formula.get("fallback"),
            "groups": base_formula.get("groups"),
            "conclusion": (
                "point-linear base is usable for this run"
                if base_formula.get("applied")
                else "point-linear base is not proven; keep current baseline or fix raw_time_point extraction before firmware export"
            ),
        },
        "tx_frequency_evidence": {
            "conclusion": (
                "TX frequency must be modeled; freq_k is strongly correlated with residual in at least one stage/group"
                if any(float(row.get("abs_corr") or 0.0) >= 0.3 for row in freq_corr)
                else "TX frequency still needs grouping tests; current correlation is weak or unavailable"
            ),
            "freq_correlations": freq_corr[:12],
            "by_stage_freq": _compact_report_rows(report.get("by_stage_freq") or [], 20),
        },
        "model_family_evidence": {
            "best_candidate": best_candidate,
            "candidate_ranking": model_candidates,
            "runtime_ranking": (payload.get("runtime_runs") or [])[:12],
            "diagnostic_ranking": (payload.get("diagnostic_runs") or [])[:8],
        },
        "strict_validation": {
            "target_mm": target_mm,
            "test": {
                "metrics": test_fit,
                "pass_count": test_ok,
                "fail_count": max(0, test_count - test_ok),
                "strict_pass": bool(test_count > 0 and _metric(test_fit, "max_abs", 1e18) <= target_mm),
            },
            "all": {
                "metrics": all_fit,
                "pass_count": all_ok,
                "fail_count": max(0, all_count - all_ok),
                "strict_pass": bool(all_count > 0 and _metric(all_fit, "max_abs", 1e18) <= target_mm),
            },
        },
        "failure_focus": {
            "worst_records": _worst_records(result, 30),
            "by_distance": _compact_report_rows(report.get("by_distance") or [], 20),
            "by_stage": _compact_report_rows(report.get("by_stage") or [], 10),
        },
        "next_model_plan": [
            "Validate raw_time_point candidates per stage+TX-frequency before exporting base_mm = offset + slope*point.",
            "Add Spearman/monotonicity and binned residual plots for freq, distance, signal, width, and front_peak_gap.",
            "Compare piecewise stage+freq+distance models against stage_base_distance.",
            "Add firmware-usable LUT candidates by stage+freq+signal/width when residual curves are nonlinear.",
            "Treat tree/GBDT only as a rule-discovery pass, then convert useful splits into tables or piecewise formula.",
            "Do not declare firmware-ready until validation max_abs <= target and every failed waveform is explained.",
        ],
    }


def _write_csv(path: Path, rows: Sequence[Dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fields = sorted({k for row in rows for k in row.keys()})
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _write_jsonl(path: Path, rows: Sequence[Dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for row in rows or []:
            f.write(json.dumps(row, ensure_ascii=False, default=_json_default) + "\n")


def _write_tsv_text(path: Path, rows: Sequence[Dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fields = sorted({k for row in rows for k in row.keys()})
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write("\t".join(fields) + "\n")
        for row in rows:
            vals = []
            for field in fields:
                value = row.get(field)
                if isinstance(value, (dict, list)):
                    text = json.dumps(value, ensure_ascii=False, default=_json_default)
                elif value is None:
                    text = ""
                else:
                    text = str(value)
                vals.append(text.replace("\t", " ").replace("\r", " ").replace("\n", " "))
            f.write("\t".join(vals) + "\n")


def _flatten_run_summary(run: Dict[str, Any]) -> Dict[str, Any]:
    summary = run.get("summary") or {}
    row = {
        "baseline": summary.get("baseline"),
        "group_mode": summary.get("group_mode"),
        "used": summary.get("used"),
        "train_count": summary.get("train_count"),
        "test_count": summary.get("test_count"),
        "best_candidate_key": summary.get("best_candidate_key"),
        "meets_p95_target": summary.get("meets_p95_target"),
        "meets_strict_target": summary.get("meets_strict_target"),
    }
    for prefix in ("all_fit", "train_fit", "test_fit", "best_candidate_test"):
        metrics = summary.get(prefix) or {}
        for key in ("count", "mae", "rmse", "p95", "max_abs", "mean", "le200_pct", "le300_pct", "le500_pct"):
            row[f"{prefix}_{key}"] = metrics.get(key)
    return row


def _write_markdown(path: Path, payload: Dict[str, Any]) -> None:
    lines = []
    lines.append("# i2 Accuracy Workflow Report")
    lines.append("")
    lines.append(f"- db: `{payload.get('db_path')}`")
    lines.append(f"- data_dir: `{payload.get('data_dir')}`")
    lines.append(f"- sessions: `{','.join(str(v) for v in payload.get('sessions') or [])}`")
    lines.append(f"- target: ±{payload.get('target_mm')} mm")
    lines.append(f"- workflow: DLL replay shared C core -> feature analysis -> grouped residual fitting -> validation")
    lines.append("")

    lines.append("## Session Summary")
    for row in payload.get("session_summary") or []:
        lines.append(
            f"- #{row.get('id')} {row.get('project_name')}: snap={row.get('snap_count')} "
            f"truth={row.get('truth_count')} range={row.get('min_mm')}..{row.get('max_mm')} "
            f"stage={row.get('stages')} target={row.get('reflectance')}"
        )
    lines.append("")

    best = payload.get("best_runtime") or {}
    if best:
        s = best.get("summary") or {}
        lines.append("## Best Runtime Model")
        lines.append(
            f"- baseline/group: `{s.get('baseline')}` / `{s.get('group_mode')}`; "
            f"used={s.get('used')} train={s.get('train_count')} test={s.get('test_count')}"
        )
        lines.append(f"- all: {_fmt_metric(s.get('all_fit'))}")
        lines.append(f"- test: {_fmt_metric(s.get('test_fit'))}")
        lines.append(f"- best candidate: `{s.get('best_candidate_key')}` {s.get('best_candidate_label')} test={_fmt_metric(s.get('best_candidate_test'))}")
        lines.append(f"- target p95 verdict: {'PASS' if s.get('meets_p95_target') else 'FAIL'}")
        lines.append(f"- target strict verdict: {'PASS' if s.get('meets_strict_target') else 'FAIL'}")
        lines.append("")

    scientific = payload.get("scientific_analysis") or {}
    if scientific:
        lines.append("## Scientific Workflow")
        for item in scientific.get("methodology") or []:
            detail = item.get("formula") or item.get("rule") or item.get("purpose") or ""
            lines.append(f"- `{item.get('step')}`: {detail}")
        lines.append("")

        lines.append("## Theory Variable Map")
        for item in scientific.get("variable_map") or []:
            lines.append(f"- {item.get('concept')}: `{item.get('field')}` -> {item.get('role')}")
        lines.append("")

        base = scientific.get("base_formula_decision") or {}
        lines.append("## Base Formula Decision")
        lines.append(f"- baseline: `{base.get('baseline')}`")
        lines.append(f"- applied: `{base.get('applied')}`")
        lines.append(f"- formula: `{base.get('formula') or '--'}`")
        if base.get("reason"):
            lines.append(f"- reason: {base.get('reason')}")
        if base.get("fallback"):
            lines.append(f"- fallback: {base.get('fallback')}")
        lines.append(f"- conclusion: {base.get('conclusion')}")
        lines.append("")

        freq = scientific.get("tx_frequency_evidence") or {}
        lines.append("## TX Frequency Evidence")
        lines.append(f"- conclusion: {freq.get('conclusion')}")
        for item in (freq.get("freq_correlations") or [])[:8]:
            lines.append(
                f"- {item.get('section')} / {item.get('group')}: "
                f"freq_k corr={item.get('corr')} abs={item.get('abs_corr')} n={item.get('count')}"
            )
        lines.append("")

        strict = scientific.get("strict_validation") or {}
        lines.append("## Strict Validation")
        for split in ("test", "all"):
            part = strict.get(split) or {}
            lines.append(
                f"- {split}: pass={part.get('pass_count')} fail={part.get('fail_count')} "
                f"strict={'PASS' if part.get('strict_pass') else 'FAIL'} metrics={_fmt_metric(part.get('metrics'))}"
            )
        lines.append("")

        model = scientific.get("model_family_evidence") or {}
        lines.append("## Model Family Evidence")
        for item in (model.get("candidate_ranking") or [])[:8]:
            lines.append(
                f"- `{item.get('key')}` {item.get('label')}: "
                f"features={item.get('feature_count')} grouped={item.get('grouped')} "
                f"test={_fmt_metric(item.get('test'))}"
            )
        lines.append("")

        plan = scientific.get("next_model_plan") or []
        lines.append("## Next Model Plan")
        for item in plan:
            lines.append(f"- {item}")
        lines.append("")

    lines.append("## Runtime Ranking")
    for idx, run in enumerate((payload.get("runtime_runs") or [])[:20], 1):
        s = run.get("summary") or {}
        lines.append(
            f"{idx}. `{s.get('baseline')}` / `{s.get('group_mode')}` "
            f"test={_fmt_metric(s.get('test_fit'))} all={_fmt_metric(s.get('all_fit'))}"
        )
    lines.append("")

    lines.append("## Diagnostic Ranking")
    for idx, run in enumerate((payload.get("diagnostic_runs") or [])[:15], 1):
        s = run.get("summary") or {}
        lines.append(
            f"{idx}. `{s.get('baseline')}` / `{s.get('group_mode')}` "
            f"test={_fmt_metric(s.get('test_fit'))} all={_fmt_metric(s.get('all_fit'))}"
        )
    lines.append("")

    lines.append("## Correlation")
    for group in payload.get("best_correlations") or []:
        top = ", ".join(
            f"{item.get('name')}={item.get('corr')}" for item in (group.get("top") or [])[:6]
        )
        lines.append(f"- {group.get('group')} n={group.get('count')}: {top}")
    lines.append("")

    lines.append("## Worst Fitted Records")
    for row in (payload.get("worst_records") or [])[:30]:
        lines.append(
            f"- id={row.get('id')} S{row.get('stage')} {row.get('target_label')} {row.get('target_point_label')} "
            f"true={row.get('true_mm')} fit={row.get('fit_mm')} err={row.get('fit_error_mm')} "
            f"freq={row.get('freq_raw')} sig={row.get('signal_margin')} apd={row.get('apd_vol')} ld={row.get('ld_vol')}"
        )
    lines.append("")

    lines.append("## Closure Level")
    lines.append("- Static/backend closure: completed by this script.")
    lines.append("- UI closure: not run by this script.")
    lines.append("- Live hardware closure: not run by this script.")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _run_one(api: Any, params: Dict[str, Any]) -> Dict[str, Any]:
    started = time.perf_counter()
    fn = getattr(api, "i2_accuracy_workflow_run", None)
    if fn is None:
        runtime_module = getattr(api, "_runtime_module", None)
        mixin = getattr(runtime_module, "SlipwayApiMixin", None)
        fn = getattr(mixin, "i2_accuracy_workflow_run", None)
    if fn is None:
        raise RuntimeError("i2_accuracy_workflow_run is not available from editable slipway_api source")
    result = fn(None, params)
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
    summary = _summarize_result(result if isinstance(result, dict) else {}, float(params.get("target_mm") or 500.0))
    return {
        "params": dict(params),
        "elapsed_ms": elapsed_ms,
        "summary": summary,
        "result": result,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="i2 accuracy fitting workflow")
    parser.add_argument("--db", help="Path to i2_debug.db. Non-standard names are copied to a temp GL_DATA_DIR.")
    parser.add_argument("--data-dir", help="Directory containing i2_debug.db. Ignored when --db is set.")
    parser.add_argument("--sessions", default="all", help="Comma-separated session ids, or all.")
    parser.add_argument("--target-mm", type=float, default=500.0, help="Pass target in mm.")
    parser.add_argument("--limit-per-session", type=int, default=0, help="0 means all snapshots.")
    parser.add_argument("--train-ratio", type=float, default=0.8)
    parser.add_argument("--seed", type=int, default=20260521)
    parser.add_argument("--filter-mode", type=int, default=0)
    parser.add_argument("--ridge", type=float, default=0.001)
    parser.add_argument("--min-group-train", type=int, default=6)
    parser.add_argument("--baselines", default="dll_uncal,dll_raw,dll_est,firmware")
    parser.add_argument("--group-modes", default="runtime", help="runtime, all, or comma list.")
    parser.add_argument("--out-dir", help="Output directory. Default data/i2_accuracy_workflows/<timestamp>.")
    parser.add_argument("--keep-full-results", action="store_true", help="Write full per-run result JSON files.")
    args = parser.parse_args(argv)

    tmp_dir, data_dir = _prepare_db_env(args.db, args.data_dir)
    out_dir = _ensure_output_dir(args.out_dir)
    try:
        api = _reload_debug_modules()
        sessions = _discover_sessions(data_dir, args.sessions)
        if not sessions:
            raise RuntimeError("no sessions with range snapshots and true distance found")

        baselines = [b for b in [x.strip() for x in args.baselines.split(",")] if b in BASELINES]
        if not baselines:
            baselines = ["dll_uncal"]

        group_mode_arg = str(args.group_modes or "runtime").strip().lower()
        if group_mode_arg == "runtime":
            runtime_modes = list(RUNTIME_GROUP_MODES)
            diag_modes = list(DIAG_GROUP_MODES)
        elif group_mode_arg == "all":
            runtime_modes = list(RUNTIME_GROUP_MODES)
            diag_modes = list(DIAG_GROUP_MODES)
        else:
            selected = [x.strip() for x in group_mode_arg.split(",") if x.strip()]
            runtime_modes = [m for m in selected if m in RUNTIME_GROUP_MODES]
            diag_modes = [m for m in selected if m in DIAG_GROUP_MODES]
            if not runtime_modes and not diag_modes:
                runtime_modes = ["stage"]

        session_rows = _session_summary(data_dir, sessions)
        runs = []
        total = len(baselines) * (len(runtime_modes) + len(diag_modes))
        index = 0
        for baseline in baselines:
            for mode in runtime_modes + diag_modes:
                index += 1
                params = {
                    "session_ids": sessions,
                    "limit_per_session": args.limit_per_session,
                    "group_mode": mode,
                    "baseline": baseline,
                    "train_ratio": args.train_ratio,
                    "seed": args.seed,
                    "filter_mode": args.filter_mode,
                    "ridge": args.ridge,
                    "min_group_train": args.min_group_train,
                    "target_mm": args.target_mm,
                }
                print(f"[{index}/{total}] baseline={baseline} group={mode}", flush=True)
                run = _run_one(api, params)
                runs.append(run)
                s = run.get("summary") or {}
                print(f"    test {_fmt_metric(s.get('test_fit'))}; all {_fmt_metric(s.get('all_fit'))}", flush=True)
                if args.keep_full_results:
                    name = f"run_{index:02d}_{baseline}_{mode}.json"
                    (out_dir / name).write_text(json.dumps(run, ensure_ascii=False, indent=2, default=_json_default), encoding="utf-8")

        runtime_runs = [r for r in runs if (r.get("summary") or {}).get("group_mode") in RUNTIME_GROUP_MODES]
        diagnostic_runs = [r for r in runs if (r.get("summary") or {}).get("group_mode") in DIAG_GROUP_MODES]
        runtime_runs.sort(key=_rank_key)
        diagnostic_runs.sort(key=_rank_key)

        best_runtime = runtime_runs[0] if runtime_runs else None
        best_diag = diagnostic_runs[0] if diagnostic_runs else None
        best_result = (best_runtime or {}).get("result") or {}

        payload = {
            "success": True,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "db_path": str(Path(args.db).expanduser().resolve()) if args.db else str(Path(data_dir) / "i2_debug.db"),
            "data_dir": data_dir,
            "sessions": sessions,
            "target_mm": args.target_mm,
            "session_summary": session_rows,
            "runtime_group_modes": runtime_modes,
            "diagnostic_group_modes": diag_modes,
            "baselines": baselines,
            "best_runtime": {
                "params": (best_runtime or {}).get("params"),
                "elapsed_ms": (best_runtime or {}).get("elapsed_ms"),
                "summary": (best_runtime or {}).get("summary"),
                "formula": best_result.get("formula"),
                "firmware_export": best_result.get("firmware_export"),
            } if best_runtime else None,
            "best_diagnostic": {
                "params": (best_diag or {}).get("params"),
                "elapsed_ms": (best_diag or {}).get("elapsed_ms"),
                "summary": (best_diag or {}).get("summary"),
            } if best_diag else None,
            "runtime_runs": [{"params": r.get("params"), "elapsed_ms": r.get("elapsed_ms"), "summary": r.get("summary")} for r in runtime_runs],
            "diagnostic_runs": [{"params": r.get("params"), "elapsed_ms": r.get("elapsed_ms"), "summary": r.get("summary")} for r in diagnostic_runs],
            "best_correlations": _top_correlations(best_result),
            "best_report_sections": _report_sections(best_result),
            "worst_records": _worst_records(best_result, 100),
            "verified_level": "backend DLL replay + SQLite workflow; not UI/live hardware",
        }
        payload["scientific_analysis"] = _build_scientific_analysis(best_result, payload)

        (out_dir / "summary.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default), encoding="utf-8")
        runtime_rank_rows = [_flatten_run_summary(r) for r in runtime_runs]
        diagnostic_rank_rows = [_flatten_run_summary(r) for r in diagnostic_runs]
        worst_rows = payload.get("worst_records") or []
        _write_csv(out_dir / "runtime_ranking.csv", runtime_rank_rows)
        _write_csv(out_dir / "diagnostic_ranking.csv", diagnostic_rank_rows)
        _write_csv(out_dir / "worst_records.csv", worst_rows)
        _write_jsonl(out_dir / "runtime_ranking.jsonl", runtime_rank_rows)
        _write_jsonl(out_dir / "diagnostic_ranking.jsonl", diagnostic_rank_rows)
        _write_jsonl(out_dir / "worst_records.jsonl", worst_rows)
        _write_tsv_text(out_dir / "runtime_ranking.tsv.txt", runtime_rank_rows)
        _write_tsv_text(out_dir / "diagnostic_ranking.tsv.txt", diagnostic_rank_rows)
        _write_tsv_text(out_dir / "worst_records.tsv.txt", worst_rows)
        _write_markdown(out_dir / "report.md", payload)

        best_summary = ((payload.get("best_runtime") or {}).get("summary") or {})
        print("")
        print(f"output: {out_dir}")
        print(f"best_runtime: baseline={best_summary.get('baseline')} group={best_summary.get('group_mode')}")
        print(f"all_fit:  {_fmt_metric(best_summary.get('all_fit'))}")
        print(f"test_fit: {_fmt_metric(best_summary.get('test_fit'))}")
        print(f"target_p95: {'PASS' if best_summary.get('meets_p95_target') else 'FAIL'} for ±{args.target_mm:g}mm")
        print(f"target_strict: {'PASS' if best_summary.get('meets_strict_target') else 'FAIL'} for ±{args.target_mm:g}mm")
        return 0
    finally:
        if tmp_dir is not None:
            tmp_dir.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
