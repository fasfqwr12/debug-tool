from __future__ import annotations

import json
from pathlib import Path

import pytest

from core import ballistics_adjudication as adjudication
from tools import ballistics_device_cache_audit


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("unwrapped", "raw", "expected_wrap"),
    [
        (-1000.0, -1000.0, 0),
        (-70000.0, -4464.0, -1),
        (-135000.0, -3928.0, -2),
        (-200000.0, -3392.0, -3),
    ],
)
def test_unwrap_uses_natural_u16_period_and_external_projection_only(unwrapped, raw, expected_wrap):
    result = adjudication.unwrap_u16_offset(raw, unwrapped + 11.0)

    assert result["success"] is True
    assert result["period_mm"] == 65536.0
    assert result["wrap_count"] == expected_wrap
    assert result["unwrapped_mm"] == unwrapped
    assert result["selection_source"] == "external_board_pixel_projection_only"


def test_unwrap_refuses_to_borrow_local_c_when_projection_missing():
    result = adjudication.unwrap_u16_offset(14328, None)

    assert result["success"] is False
    assert "禁止借用本地C" in result["error"]


def test_winner_is_based_on_unified_impact_vector():
    c_error = {"vector_mm": 12.0}
    device_error = {"vector_mm": 27.0}

    winner, reason = adjudication._winner(c_error, device_error)

    assert winner == "local_c"
    assert "12.0" in reason and "27.0" in reason
    assert adjudication._winner({"vector_mm": 10.0}, {"vector_mm": 10.4})[0] == "tie"


def test_real_52_case_cache_closes_without_device_io():
    report = adjudication.summary(ROOT / "data" / "ballistics_closure" / "ballistics_closure.sqlite3")

    assert report["success"] is True
    assert report["cache_only"] is True
    assert report["device_io_performed"] is False
    summary = report["summary"]
    assert summary["case_count"] == 52
    assert summary["adjudicated_count"] == 52
    assert summary["winner_counts"] == {
        "local_c": 46, "external_board": 4, "tie": 2, "unavailable": 0
    }
    assert summary["vertical_wrap_counts"] == {"0": 37, "-1": 5, "-2": 4, "-3": 6}
    assert summary["vertical_wrap_case_count"] == 15
    assert summary["all_legacy_vs_modular_byte_equal"] is True


def test_list_and_get_keep_one_to_one_case_identity():
    listed = adjudication.list_cases(limit=52, offset=0)

    assert listed["success"] is True
    assert listed["total"] == 52
    assert len(listed["rows"]) == 52
    assert len({row["tx_sha256"] for row in listed["rows"]}) == 52
    long_range = next(row for row in listed["rows"] if row["model"] == "G1" and row["range_m"] == 2000.0)
    assert long_range["protocol"]["v_wrap_count"] == -3
    assert long_range["protocol"]["device_v_unwrapped_mm"] == -196517.0
    assert long_range["impact_offset_mm"]["external_board"]["v"] == -196517.0
    assert long_range["aim_correction_mm"]["external_board"]["v"] == 196517.0
    assert long_range["winner"] == "local_c"

    # 三方比较一律使用落点；兼容保留的瞄准修正必须逐轴严格反号。
    for row in listed["rows"]:
        assert row["adjudication_available"] is True
        for source in ("external_board", "local_c", "rk4_reference"):
            impact = row["impact_offset_mm"][source]
            correction = row["aim_correction_mm"][source]
            assert impact["h"] is not None and impact["v"] is not None
            assert correction["h"] == pytest.approx(-impact["h"], abs=1e-9)
            assert correction["v"] == pytest.approx(-impact["v"], abs=1e-9)

    detail = adjudication.get_case(long_range["case_id"])
    assert detail["success"] is True
    assert detail["case"]["tx_sha256"] == long_range["tx_sha256"]
    assert detail["cache_only"] is True
    assert detail["device_io_performed"] is False


def test_errors_still_declare_zero_device_io(tmp_path):
    missing = adjudication.summary(tmp_path / "missing.sqlite3")
    invalid_page = adjudication.list_cases(limit="bad")
    missing_case = adjudication.get_case(999999)

    for result in (missing, invalid_page, missing_case):
        assert result["success"] is False
        assert result["cache_only"] is True
        assert result["device_io_performed"] is False


def test_report_generator_reuses_the_single_adjudication_source(tmp_path):
    report = ballistics_device_cache_audit.audit()

    assert report["success"] is True
    assert report["cache_only"] is True
    assert report["device_io_performed"] is False
    assert report["summary"]["winner_counts"] == {
        "local_c": 46, "external_board": 4, "tie": 2, "unavailable": 0
    }
    assert len(report["rows"]) == 52

    json_path, csv_path = ballistics_device_cache_audit.write_report(report, tmp_path)
    assert json_path.is_file() and csv_path.is_file()
    assert json.loads(json_path.read_text(encoding="utf-8"))["summary"]["case_count"] == 52
    assert len(csv_path.read_text(encoding="utf-8-sig").splitlines()) == 53
