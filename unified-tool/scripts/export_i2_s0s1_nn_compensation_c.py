from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

import numpy as np
from sklearn.neural_network import MLPRegressor
from sklearn.preprocessing import StandardScaler


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.algo_dll_runner import run_i2_wave_replay_dll  # noqa: E402


FEATURE_NAMES = ("freq_raw", "pulse_width")
TRAIN_STAGES = (0, 1)
ARCH = (12, 6)


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value is None:
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _metric(errors: Iterable[float]) -> Dict[str, Any]:
    arr = np.asarray(list(errors), dtype=float)
    if arr.size == 0:
        return {"n": 0}
    abs_arr = np.abs(arr)
    return {
        "n": int(arr.size),
        "mean": round(float(np.mean(arr)), 3),
        "mae": round(float(np.mean(abs_arr)), 3),
        "rmse": round(float(math.sqrt(np.mean(arr * arr))), 3),
        "p95": round(float(np.percentile(abs_arr, 95)), 3),
        "max": round(float(np.max(abs_arr)), 3),
        "le300": f"{int(np.sum(abs_arr <= 300.0))}/{int(arr.size)}",
        "le500": f"{int(np.sum(abs_arr <= 500.0))}/{int(arr.size)}",
    }


def _load_records(db_path: Path, session_id: int, min_true_mm: float) -> List[Dict[str, Any]]:
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            """
            SELECT *
            FROM range_snapshots
            WHERE session_id = ?
              AND COALESCE(NULLIF(actual_pos_mm, 0), target_mm, 0) >= ?
              AND wave_b64 IS NOT NULL
              AND wave_b64 != ''
            ORDER BY id ASC
            """,
            (int(session_id), float(min_true_mm)),
        ).fetchall()
    finally:
        con.close()

    records: List[Dict[str, Any]] = []
    for row in rows:
        rec = dict(row)
        true_mm = _as_float(rec.get("actual_pos_mm"), 0.0)
        if true_mm <= 0.0:
            true_mm = _as_float(rec.get("target_mm"), 0.0)
        if true_mm < min_true_mm:
            continue

        replay = run_i2_wave_replay_dll(rec)
        if not replay.get("success"):
            continue
        out = replay.get("output") or {}
        base_mm = out.get("wave_raw_dist_mm", out.get("wave_est_dist_mm", out.get("distance_mm")))
        if base_mm is None:
            continue

        stage = _as_int(out.get("runtime_stage", out.get("stage", rec.get("stage"))), 0)
        freq_raw = _as_int(out.get("runtime_freq_raw", rec.get("freq_raw")), 0)
        pulse_width = _as_int(out.get("runtime_pulse_width", out.get("pulse_width", rec.get("pulse_width"))), 0)
        base = _as_float(base_mm, 0.0)
        records.append(
            {
                "id": _as_int(rec.get("id"), 0),
                "stage": stage,
                "freq_raw": freq_raw,
                "pulse_width": pulse_width,
                "true_mm": true_mm,
                "base_mm": base,
                "base_error_mm": base - true_mm,
                "residual_mm": true_mm - base,
                "sample": _as_int(rec.get("sample"), 0),
                "reflectance": rec.get("reflectance"),
            }
        )
    return records


def _fit_stage_model(records: List[Dict[str, Any]], stage: int, alpha: float, seed: int) -> Dict[str, Any]:
    stage_records = [r for r in records if r["stage"] == stage]
    if len(stage_records) < 8:
        raise RuntimeError(f"stage {stage} has too few rows: {len(stage_records)}")

    x = np.asarray([[r["freq_raw"], r["pulse_width"]] for r in stage_records], dtype=float)
    y = np.asarray([r["residual_mm"] for r in stage_records], dtype=float).reshape(-1, 1)

    x_scaler = StandardScaler()
    y_scaler = StandardScaler()
    x_scaled = x_scaler.fit_transform(x)
    y_scaled = y_scaler.fit_transform(y).ravel()

    model = MLPRegressor(
        hidden_layer_sizes=ARCH,
        activation="relu",
        solver="adam",
        alpha=float(alpha),
        learning_rate_init=0.01,
        max_iter=5000,
        random_state=int(seed) + stage,
        tol=1e-7,
        n_iter_no_change=80,
    )
    model.fit(x_scaled, y_scaled)

    return {
        "stage": int(stage),
        "n": len(stage_records),
        "x_mean": x_scaler.mean_.astype(float).tolist(),
        "x_scale": x_scaler.scale_.astype(float).tolist(),
        "y_mean": float(y_scaler.mean_[0]),
        "y_scale": float(y_scaler.scale_[0]),
        "coefs": [c.astype(float).tolist() for c in model.coefs_],
        "intercepts": [b.astype(float).tolist() for b in model.intercepts_],
        "loss": float(model.loss_),
        "n_iter": int(model.n_iter_),
    }


def _relu(v: float) -> float:
    return v if v > 0.0 else 0.0


def _predict_one(model: Dict[str, Any], freq_raw: float, pulse_width: float) -> float:
    x = [
        (float(freq_raw) - model["x_mean"][0]) / model["x_scale"][0],
        (float(pulse_width) - model["x_mean"][1]) / model["x_scale"][1],
    ]
    layer: List[float] = x
    for coefs, intercepts in zip(model["coefs"][:-1], model["intercepts"][:-1]):
        next_layer: List[float] = []
        for j, bias in enumerate(intercepts):
            v = float(bias)
            for i, prev in enumerate(layer):
                v += prev * float(coefs[i][j])
            next_layer.append(_relu(v))
        layer = next_layer
    out = float(model["intercepts"][-1][0])
    for i, prev in enumerate(layer):
        out += prev * float(model["coefs"][-1][i][0])
    return out * model["y_scale"] + model["y_mean"]


def _apply_models(records: List[Dict[str, Any]], models: Dict[int, Dict[str, Any]], clamp_mm: int) -> List[Dict[str, Any]]:
    applied: List[Dict[str, Any]] = []
    for r in records:
        corr = 0.0
        if r["stage"] in models:
            corr = _predict_one(models[r["stage"]], r["freq_raw"], r["pulse_width"])
            corr = max(-float(clamp_mm), min(float(clamp_mm), corr))
        fit_error = r["base_error_mm"] + corr
        item = dict(r)
        item.update({"comp_mm": corr, "fit_mm": r["base_mm"] + corr, "fit_error_mm": fit_error})
        applied.append(item)
    return applied


def _fmt_float(v: float) -> str:
    if abs(float(v)) < 1.0e-30:
        return "0.0f"
    text = f"{float(v):.9g}"
    if "e" not in text.lower() and "." not in text:
        text += ".0"
    return f"{text}f"


def _fmt_array_1d(values: Iterable[float], indent: str = "    ") -> str:
    vals = list(values)
    parts = [_fmt_float(v) for v in vals]
    return indent + ", ".join(parts)


def _fmt_array_2d(values: List[List[float]], indent: str = "    ") -> str:
    lines = []
    for row in values:
        lines.append(indent + "{ " + ", ".join(_fmt_float(v) for v in row) + " }")
    return ",\n".join(lines)


def _emit_c(models: Dict[int, Dict[str, Any]], args: argparse.Namespace) -> Tuple[str, str]:
    guard = "I2_S0S1_FREQ_PULSE_NN_COMPENSATION_H"
    header = f"""#ifndef {guard}
#define {guard}

#include <stdint.h>

#ifdef __cplusplus
extern "C" {{
#endif

#define I2_S0S1_NN_COMP_CLAMP_MM {int(args.clamp_mm)}

const char *i2_s0s1_nn_compensation_version(void);
int32_t i2_s0s1_nn_compensation_mm(int32_t stage_id, int32_t freq_raw, int32_t pulse_width);
int32_t i2_s0s1_nn_apply_mm(int32_t base_mm, int32_t stage_id, int32_t freq_raw, int32_t pulse_width);

#ifdef __cplusplus
}}
#endif

#endif
"""
    c_lines = [
        '#include "i2_s0s1_freq_pulse_nn_compensation.h"',
        "",
        "typedef struct {",
        "    float x_mean[2];",
        "    float x_scale[2];",
        "    float y_mean;",
        "    float y_scale;",
        "    float w0[2][12];",
        "    float b0[12];",
        "    float w1[12][6];",
        "    float b1[6];",
        "    float w2[6][1];",
        "    float b2[1];",
        "} i2_s0s1_nn_model_t;",
        "",
        f'static const char *I2_S0S1_NN_VERSION = "session={args.session_id}; min_true_mm={args.min_true_mm:g}; features=freq_raw,pulse_width; arch=2-12-6-1; s2_comp=0";',
        "",
    ]

    for stage in TRAIN_STAGES:
        m = models[stage]
        c_lines.extend(
            [
                f"static const i2_s0s1_nn_model_t I2_S{stage}_NN = {{",
                "    { " + ", ".join(_fmt_float(v) for v in m["x_mean"]) + " },",
                "    { " + ", ".join(_fmt_float(v) for v in m["x_scale"]) + " },",
                f"    {_fmt_float(m['y_mean'])},",
                f"    {_fmt_float(m['y_scale'])},",
                "    {",
                _fmt_array_2d(m["coefs"][0], "        "),
                "    },",
                "    { " + ", ".join(_fmt_float(v) for v in m["intercepts"][0]) + " },",
                "    {",
                _fmt_array_2d(m["coefs"][1], "        "),
                "    },",
                "    { " + ", ".join(_fmt_float(v) for v in m["intercepts"][1]) + " },",
                "    {",
                _fmt_array_2d(m["coefs"][2], "        "),
                "    },",
                "    { " + ", ".join(_fmt_float(v) for v in m["intercepts"][2]) + " }",
                "};",
                "",
            ]
        )

    c_lines.extend(
        [
            "static float i2_relu(float v)",
            "{",
            "    return (v > 0.0f) ? v : 0.0f;",
            "}",
            "",
            "static int32_t i2_round_i32(float v)",
            "{",
            "    return (v >= 0.0f) ? (int32_t)(v + 0.5f) : (int32_t)(v - 0.5f);",
            "}",
            "",
            "static int32_t i2_clamp_i32(int32_t v, int32_t lo, int32_t hi)",
            "{",
            "    if (v < lo) return lo;",
            "    if (v > hi) return hi;",
            "    return v;",
            "}",
            "",
            "static float i2_nn_eval(const i2_s0s1_nn_model_t *m, int32_t freq_raw, int32_t pulse_width)",
            "{",
            "    float x0 = ((float)freq_raw - m->x_mean[0]) / m->x_scale[0];",
            "    float x1 = ((float)pulse_width - m->x_mean[1]) / m->x_scale[1];",
            "    float h0[12];",
            "    float h1[6];",
            "    float y;",
            "    int i;",
            "    int j;",
            "",
            "    for (j = 0; j < 12; ++j) {",
            "        h0[j] = i2_relu(m->b0[j] + x0 * m->w0[0][j] + x1 * m->w0[1][j]);",
            "    }",
            "    for (j = 0; j < 6; ++j) {",
            "        float v = m->b1[j];",
            "        for (i = 0; i < 12; ++i) {",
            "            v += h0[i] * m->w1[i][j];",
            "        }",
            "        h1[j] = i2_relu(v);",
            "    }",
            "    y = m->b2[0];",
            "    for (i = 0; i < 6; ++i) {",
            "        y += h1[i] * m->w2[i][0];",
            "    }",
            "    return y * m->y_scale + m->y_mean;",
            "}",
            "",
            "const char *i2_s0s1_nn_compensation_version(void)",
            "{",
            "    return I2_S0S1_NN_VERSION;",
            "}",
            "",
            "int32_t i2_s0s1_nn_compensation_mm(int32_t stage_id, int32_t freq_raw, int32_t pulse_width)",
            "{",
            "    int32_t comp;",
            "    if (stage_id == 0) {",
            "        comp = i2_round_i32(i2_nn_eval(&I2_S0_NN, freq_raw, pulse_width));",
            "    } else if (stage_id == 1) {",
            "        comp = i2_round_i32(i2_nn_eval(&I2_S1_NN, freq_raw, pulse_width));",
            "    } else {",
            "        return 0;",
            "    }",
            "    return i2_clamp_i32(comp, -I2_S0S1_NN_COMP_CLAMP_MM, I2_S0S1_NN_COMP_CLAMP_MM);",
            "}",
            "",
            "int32_t i2_s0s1_nn_apply_mm(int32_t base_mm, int32_t stage_id, int32_t freq_raw, int32_t pulse_width)",
            "{",
            "    return base_mm + i2_s0s1_nn_compensation_mm(stage_id, freq_raw, pulse_width);",
            "}",
            "",
        ]
    )
    return header, "\n".join(c_lines)


def _emit_single_c(header: str, source: str) -> str:
    public_lines = []
    keep = False
    for line in header.splitlines():
        if line.startswith("#include "):
            public_lines.append(line)
        elif line.startswith("#define I2_S0S1_NN_COMP_CLAMP_MM"):
            public_lines.append(line)
        elif line.startswith("const char *") or line.startswith("int32_t "):
            public_lines.append(line)
        elif line.startswith("#ifdef __cplusplus"):
            keep = True
            public_lines.append(line)
        elif line.startswith("#endif") and keep:
            public_lines.append(line)
            keep = False
        elif keep:
            public_lines.append(line)

    body = source.replace('#include "i2_s0s1_freq_pulse_nn_compensation.h"\n\n', "", 1)
    return "\n".join(public_lines) + "\n\n" + body


def _write_report(
    path: Path,
    args: argparse.Namespace,
    records: List[Dict[str, Any]],
    applied: List[Dict[str, Any]],
    models: Dict[int, Dict[str, Any]],
) -> None:
    base_metric = _metric(r["base_error_mm"] for r in records)
    fit_metric = _metric(r["fit_error_mm"] for r in applied)
    by_stage = {}
    for stage in sorted({r["stage"] for r in records}):
        by_stage[stage] = {
            "base": _metric(r["base_error_mm"] for r in records if r["stage"] == stage),
            "fit": _metric(r["fit_error_mm"] for r in applied if r["stage"] == stage),
        }
    worst = sorted(applied, key=lambda r: abs(r["fit_error_mm"]), reverse=True)[:12]
    payload = {
        "session_id": args.session_id,
        "db": str(args.db),
        "min_true_mm": args.min_true_mm,
        "features": FEATURE_NAMES,
        "trained_stages": TRAIN_STAGES,
        "s2_compensation": 0,
        "clamp_mm": args.clamp_mm,
        "architecture": [2, *ARCH, 1],
        "record_count": len(records),
        "stage_counts": {str(s): sum(1 for r in records if r["stage"] == s) for s in sorted({r["stage"] for r in records})},
        "base_metric": base_metric,
        "fit_metric_backfit": fit_metric,
        "by_stage_backfit": by_stage,
        "models": {
            str(stage): {
                "n": models[stage]["n"],
                "loss": models[stage]["loss"],
                "n_iter": models[stage]["n_iter"],
                "x_mean": models[stage]["x_mean"],
                "x_scale": models[stage]["x_scale"],
                "y_mean": models[stage]["y_mean"],
                "y_scale": models[stage]["y_scale"],
            }
            for stage in TRAIN_STAGES
        },
        "worst_fit_records": worst,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Export S0/S1 independent freq+pulse NN residual compensation to C.")
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "i2_debug.db")
    parser.add_argument("--session-id", type=int, default=142)
    parser.add_argument("--min-true-mm", type=float, default=2000.0)
    parser.add_argument("--clamp-mm", type=int, default=1500)
    parser.add_argument("--alpha", type=float, default=0.1)
    parser.add_argument("--seed", type=int, default=20260525)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "data" / "exports")
    parser.add_argument("--prefix", default="i2_s0s1_freq_pulse_nn_compensation")
    args = parser.parse_args()

    args.db = args.db.resolve()
    args.out_dir = args.out_dir.resolve()
    args.out_dir.mkdir(parents=True, exist_ok=True)

    records = _load_records(args.db, args.session_id, args.min_true_mm)
    if not records:
        raise RuntimeError("no usable records")

    models = {stage: _fit_stage_model(records, stage, args.alpha, args.seed) for stage in TRAIN_STAGES}
    applied = _apply_models(records, models, args.clamp_mm)

    header, source = _emit_c(models, args)
    h_path = args.out_dir / f"{args.prefix}.h"
    c_path = args.out_dir / f"{args.prefix}.c"
    h_text_path = args.out_dir / f"{args.prefix}.h.txt"
    c_text_path = args.out_dir / f"{args.prefix}.c.txt"
    single_c_path = args.out_dir / f"{args.prefix}_single.c"
    single_c_text_path = args.out_dir / f"{args.prefix}_single.c.txt"
    compile_unit_path = args.out_dir / f"{args.prefix}_compile_unit.c.txt"
    json_path = args.out_dir / f"{args.prefix}.json"
    report_path = args.out_dir / f"{args.prefix}_report.json"

    h_path.write_text(header, encoding="ascii")
    c_path.write_text(source, encoding="ascii")
    h_text_path.write_text(header, encoding="ascii")
    c_text_path.write_text(source, encoding="ascii")
    single_c = _emit_single_c(header, source)
    single_c_path.write_text(single_c, encoding="ascii")
    single_c_text_path.write_text(single_c, encoding="ascii")
    compile_unit = single_c
    compile_unit_path.write_text(compile_unit, encoding="ascii")
    json_path.write_text(json.dumps({"models": models}, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_report(report_path, args, records, applied, models)

    print(f"records={len(records)}")
    print(f"base={_metric(r['base_error_mm'] for r in records)}")
    print(f"fit_backfit={_metric(r['fit_error_mm'] for r in applied)}")
    for stage in sorted({r["stage"] for r in records}):
        print(f"stage {stage} base={_metric(r['base_error_mm'] for r in records if r['stage'] == stage)}")
        print(f"stage {stage} fit ={_metric(r['fit_error_mm'] for r in applied if r['stage'] == stage)}")
    print(f"wrote {c_path}")
    print(f"wrote {h_path}")
    print(f"wrote {c_text_path}")
    print(f"wrote {h_text_path}")
    print(f"wrote {single_c_path}")
    print(f"wrote {single_c_text_path}")
    print(f"wrote {compile_unit_path}")
    print(f"wrote {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
