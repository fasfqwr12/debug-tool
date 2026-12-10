"""统一 ToF i2 数据只读扫描 API 的聚焦测试。"""

from __future__ import annotations

from types import SimpleNamespace

from web_api import WebApi
from web_api import tof_platform_api


def test_scan_api_is_exposed_and_delegates_default_and_explicit_path(
    monkeypatch,
) -> None:
    calls: list[str | None] = []

    def scan_i2_database(db_path: str | None = None) -> dict:
        calls.append(db_path)
        return {
            "success": True,
            "read_only": True,
            "database_written": False,
            "device_connected": False,
            "db_path": db_path or r"E:\phase1\debug_toll\unified-tool\data\i2_debug.db",
            "total_frames": 12,
            "three_stage_candidate_groups": 4,
            "classification_counts": {
                "H1_REPLAY_DIAGNOSTIC_ONLY": 3,
                "T1_READY_FOR_REVIEW": 0,
                "REJECT_STRUCTURAL": 1,
            },
            "groups": [],
        }

    def load_stub(name: str) -> SimpleNamespace:
        assert name == "core.tof_platform.data_ingress_service"
        return SimpleNamespace(scan_i2_database=scan_i2_database)

    monkeypatch.setattr(tof_platform_api, "import_module", load_stub)

    default_result = tof_platform_api.tof_platform_scan_i2_data(None)
    fixture_path = r"E:\fixtures\i2_scan_read_only.db"
    explicit_result = tof_platform_api.tof_platform_scan_i2_data(
        None, fixture_path
    )

    assert callable(getattr(WebApi, "tof_platform_scan_i2_data", None))
    assert calls == [None, fixture_path]
    assert default_result["success"] is True
    assert explicit_result["db_path"] == fixture_path
    assert explicit_result["read_only"] is True
    assert explicit_result["database_written"] is False
    assert explicit_result["device_connected"] is False


def test_scan_api_returns_clear_error_when_service_is_not_available(
    monkeypatch,
) -> None:
    def unavailable(_name: str):
        raise ModuleNotFoundError(
            "No module named core.tof_platform.data_ingress_service"
        )

    monkeypatch.setattr(tof_platform_api, "import_module", unavailable)
    response = tof_platform_api.tof_platform_scan_i2_data(None)

    assert response["success"] is False
    assert response["error_code"] == "TOF_DATA_INGRESS_SERVICE_UNAVAILABLE"
    assert "只读扫描服务尚未就绪" in response["error"]
    assert response["read_only"] is True
    assert response["database_written"] is False
    assert response["device_connected"] is False
