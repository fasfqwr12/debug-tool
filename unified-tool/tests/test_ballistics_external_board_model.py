"""外部板经验模型回归：只认外板缓存，绝不把本地 C 用作预测来源。"""
from __future__ import annotations

from core import ballistics_device_cache as cache
from core import ballistics_external_board_model as model
from web_api.debug_api import DebugApiMixin


def _standard_wire_input() -> dict:
    """从正式外板缓存取一条基础距离曲线的量化输入。"""
    for item in cache.list_records(200)["items"]:
        record = cache.get_record(item["record_id"])["record"]
        wire = record["external_board"].get("wire_input") or {}
        if (record["external_board"].get("chain_eligible")
                and wire.get("model") == "G1"
                and wire.get("range_m") == 500.0
                and wire.get("angle_deg") == 0.0
                and wire.get("head_wind_ms") == 0.0
                and wire.get("cross_wind_ms") == 0.0):
            return dict(wire)
    raise AssertionError("未找到正式 G1 基础外板曲线样本")


def test_external_model_summary_declares_its_empirical_boundary():
    result = model.summary()

    assert result["success"] is True
    assert result["cache_only"] is True
    assert result["device_io_performed"] is False
    assert result["model_id"] == "external_board_surrogate_v1"
    assert result["sample_count"] == 52
    g1_curve = next(curve for curve in result["curves"] if curve["model"] == "G1" and curve["sample_count"] >= 10)
    assert 50.0 in g1_curve["ranges_m"] and 2000.0 in g1_curve["ranges_m"]


def test_external_model_returns_exact_measurement_and_distance_interpolation_only():
    params = _standard_wire_input()

    exact = model.predict(params=params)
    assert exact["success"] is True
    assert exact["prediction"]["prediction_mode"] == "calibrated_external_board_replay"
    assert exact["coverage"]["matched"] == "calibrated"
    assert exact["prediction"]["uncertainty_flags"] == []

    params["range_m"] = 550.0
    interpolated = model.predict(params=params)
    assert interpolated["success"] is True
    assert interpolated["prediction"]["prediction_mode"] == "calibrated_external_board_replay"
    assert interpolated["coverage"]["matched"] == "calibrated"
    assert interpolated["prediction"]["uncertainty_flags"] == []


def test_external_model_refuses_configuration_change_and_distance_extrapolation():
    params = _standard_wire_input()
    params["cross_wind_ms"] = 1.0
    changed = model.predict(params=params)
    assert changed["success"] is True
    assert changed["prediction_available"] is True
    assert "cross_wind_uncovered_or_extrapolated" in changed["prediction"]["uncertainty_flags"]

    params = _standard_wire_input()
    params["range_m"] = 2100.0
    beyond = model.predict(params=params)
    assert beyond["success"] is True
    assert beyond["prediction_available"] is True
    assert "range_extrapolated" in beyond["prediction"]["uncertainty_flags"]


def test_external_model_api_stays_readonly():
    api = object.__new__(DebugApiMixin)
    summary = api.scope_ballistic_external_board_model_summary()
    predicted = api.scope_ballistic_external_board_model_predict(_standard_wire_input())

    for result in (summary, predicted):
        assert result["cache_only"] is True
        assert result["device_io_performed"] is False
        assert result["model_id"] == "external_board_surrogate_v1"
