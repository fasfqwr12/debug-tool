"""外部弹道板的唯一对外黑盒模型接口。

模型来源只允许是已经完成的 W515 -> N32 -> 外部弹道板正式链路缓存。
它把 52 组实测数据组织为：

1. G1/G7 各自的基础射程曲线；
2. 在 600 m 实测到的倾角、纵风、横风扰动增量；
3. 16 位 H/V 偏移按同一帧 X/Y 像素和光学参数恢复的自然回绕。

本文件是上位机/API 的唯一入口。绝不读取本地 C、旧 DLL 或 RK4，因此
外板模型和我们的算法之间没有循环论证。它能精确回放已采样工况；没有
采到的扰动/距离会带不确定性标志，提示后续通过 N32 透传增量采集。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from core import external_ballistics_board_model as _surrogate
from core.ballistics_closure_db import DATABASE_PATH as CLOSURE_DATABASE_PATH


DATABASE_PATH = CLOSURE_DATABASE_PATH
MODEL_ID = "external_board_surrogate_v1"
MODEL_VERSION = 1


def _readonly(**values: Any) -> dict[str, Any]:
    """为所有接口附加只读和零设备 I/O 的不可省略契约。"""
    result = dict(values)
    result["cache_only"] = True
    result["device_io_performed"] = False
    return result


def _model() -> dict[str, Any]:
    """仅在内存中从 SQLite 正式缓存重建外板模型，不写库不访问设备。"""
    return _surrogate.build_model(DATABASE_PATH)


def _source_hash(model: Mapping[str, Any]) -> str:
    """为当前模型版本生成稳定证据哈希，便于后续增量缓存后比较。"""
    raw = json.dumps(model, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _wire(params: Mapping[str, Any] | None) -> tuple[dict[str, Any] | None, str | None]:
    """用同一 52B 编解码规范输入，防止 UI 浮点文本与外板实际输入脱节。"""
    if not isinstance(params, Mapping):
        return None, "params 必须是对象"
    try:
        from core import scope_protocol as protocol

        encoded = protocol.build_ballistic_query(dict(params))
        decoded = protocol.parse_ballistic_query(encoded)
    except Exception as exc:
        return None, f"52B 查询帧编码失败: {exc}"
    if not isinstance(decoded, dict) or not decoded.get("model"):
        return None, "52B 查询帧无法恢复有效弹道模型"
    return decoded, None


def _sample_view(sample: Mapping[str, Any]) -> dict[str, Any]:
    """把外板原始落点偏移和统一瞄准修正同时展示，保持语义可追溯。"""
    wire = dict(sample["wire"])
    h = float(sample["h_mm"])
    v = float(sample["v_mm"])
    return {
        "case_id": sample["case_id"],
        "cache_record_id": sample["cache_record_id"],
        "tx_sha256": sample.get("tx_sha256"),
        "tx_hex": sample.get("tx_hex"),
        "rx_hex": sample.get("rx_hex"),
        "model": wire.get("model"),
        "range_m": wire.get("range_m"),
        "angle_deg": wire.get("angle_deg"),
        "head_wind_ms": wire.get("head_wind_ms"),
        "cross_wind_ms": wire.get("cross_wind_ms"),
        "wire_input": wire,
        "external_board": {
            "protocol_raw": {
                "h_offset_mm": sample.get("h_raw_mm"), "v_offset_mm": sample.get("v_raw_mm"),
                "range_m": wire.get("range_m"),
            },
            "unwrapped_landing_offset_mm": {"h": h, "v": v},
            "aim_correction_mm": {"h": -h, "v": -v},
            "display_px": {"x": sample.get("x_raw_px"), "y": sample.get("y_raw_px")},
            "unwrap": {
                "h_wrap_count": sample["h_wrap"], "v_wrap_count": sample["v_wrap"],
                "selection_source": "external_board_pixel_projection_only",
            },
        },
    }


def summary(path: Path | str | None = None) -> dict[str, Any]:
    """读取外板模型覆盖范围和扰动样本数；只读。"""
    try:
        if path is not None and Path(path).resolve() != DATABASE_PATH.resolve():
            raise ValueError("当前上位机只允许使用正式闭环外板缓存库")
        model = _model()
        curves = []
        for family_name, family in model["families"].items():
            curve = family["base_curve"]
            perturbations = family["perturbations"]
            curves.append({
                "family": family_name, "model": family["model"],
                "sample_count": len(family["calibration_case_ids"]),
                "range_min_m": family["range_envelope_m"][0],
                "range_max_m": family["range_envelope_m"][1],
                "ranges_m": [row["range_m"] for row in curve],
                "case_ids": family["calibration_case_ids"],
                "perturbation_samples": {key: len(value) for key, value in perturbations.items()},
            })
        return _readonly(
            success=True, model_id=MODEL_ID, model_version=MODEL_VERSION, source_hash=_source_hash(model),
            sample_count=model["sample_count"], exact_key_count=model["sample_count"],
            curve_count=len(curves), curves=curves, database_path=str(DATABASE_PATH),
            contracts={
                "source": "仅正式W515/N32外部弹道板缓存",
                "model": "G1/G7基础射程曲线 + 已观测倾角/纵风/横风扰动层",
                "independence": "不读取本地C、旧DLL或RK4",
                "coverage": "未覆盖输入返回uncertainty_flags，需经N32透传增量采集",
                "truth_boundary": "外板响应模型不是厂家源码反编译，也不是实弹真值",
            },
        )
    except Exception as exc:
        return _readonly(success=False, error=str(exc), curves=[])


def list_samples(model: str | None = None, path: Path | str | None = None) -> dict[str, Any]:
    """列出组成外板模型的所有正式缓存样本，不混入本地算法结果。"""
    try:
        if path is not None and Path(path).resolve() != DATABASE_PATH.resolve():
            raise ValueError("当前上位机只允许使用正式闭环外板缓存库")
        name = str(model or "").strip().upper()
        rows = [_sample_view(item) for item in _surrogate.load_samples(DATABASE_PATH)]
        if name and name != "ALL":
            rows = [item for item in rows if str(item.get("model") or "").upper() == name]
        built = _model()
        return _readonly(success=True, model_id=MODEL_ID, model_version=MODEL_VERSION,
                         source_hash=_source_hash(built), total=len(rows), samples=rows)
    except Exception as exc:
        return _readonly(success=False, error=str(exc), samples=[])


def predict(params: Mapping[str, Any] | None, path: Path | str | None = None) -> dict[str, Any]:
    """按当前量化输入运行外板响应模型，并显式返回覆盖不足标志。"""
    wire, error = _wire(params)
    if wire is None:
        return _readonly(success=False, model_id=MODEL_ID, error=error, prediction_available=False)
    try:
        if path is not None and Path(path).resolve() != DATABASE_PATH.resolve():
            raise ValueError("当前上位机只允许使用正式闭环外板缓存库")
        built = _model()
        result = _surrogate.predict(built, wire)
        landing_h = float(result["h_offset_mm_unwrapped"])
        landing_v = float(result["v_offset_mm_unwrapped"])
        flags = list(result.get("uncertainty_flags") or [])
        mode = "calibrated_external_board_replay" if not flags else "external_board_surrogate_with_coverage_warning"
        return _readonly(
            success=True, prediction_available=True, model_id=MODEL_ID, model_version=MODEL_VERSION,
            source_hash=_source_hash(built), wire_input=wire,
            prediction={
                "prediction_mode": mode, "model": wire.get("model"), "range_m": wire.get("range_m"),
                "unwrapped_landing_offset_mm": {"h": landing_h, "v": landing_v},
                "aim_correction_mm": {"h": -landing_h, "v": -landing_v},
                "display_px": {"x": result.get("x_offset_px"), "y": result.get("y_offset_px")},
                "protocol_offset_mm": {"h": result.get("h_offset_mm_protocol"), "v": result.get("v_offset_mm_protocol")},
                "calibration_case_ids": result.get("calibration_case_ids", []),
                "uncertainty_flags": flags,
                "limits": "无标志=已采样层内回放/插值；有标志=覆盖不足，应通过N32透传增量采集后再纳入模型",
            },
            coverage={"matched": "calibrated" if not flags else "partially_uncovered",
                      "uncertainty_flags": flags},
        )
    except Exception as exc:
        return _readonly(success=False, model_id=MODEL_ID, error=str(exc), prediction_available=False)
