"""CaptureFacts Web/API 桥接的聚焦验收。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from web_api import WebApi
from web_api import tof_platform_api


SERVICE_MODULE = "core.tof_platform.capture_facts_workbench_service"
REAL_ACTION_AND_RELEASE_FLAGS = (
    "command_sent",
    "device_connected",
    "slipway_moved",
    "capture_started",
    "production_database_written",
    "flash_written",
    "training_started",
    "regression_started",
    "release_eligible",
)


def test_capture_facts_methods_are_installed_and_exported() -> None:
    assert callable(getattr(WebApi, "tof_platform_import_capture_facts", None))
    assert callable(
        getattr(WebApi, "tof_platform_run_capture_facts_simulation", None)
    )
    assert "tof_platform_import_capture_facts" in tof_platform_api.__all__
    assert (
        "tof_platform_run_capture_facts_simulation"
        in tof_platform_api.__all__
    )


def test_capture_facts_requests_are_passed_through_without_core_import(
    monkeypatch,
) -> None:
    calls: list[tuple[str, str]] = []
    import_result = {"success": True, "status": "CAPTURE_FACTS_IMPORTED"}
    simulation_result = {
        "success": True,
        "status": "CAPTURE_FACTS_SIMULATED",
        "release_eligible": False,
    }

    def run_import(request_json: str) -> dict:
        calls.append(("import", request_json))
        return import_result

    def run_simulation(request_json: str) -> dict:
        calls.append(("simulation", request_json))
        return simulation_result

    def load_stub(name: str) -> SimpleNamespace:
        assert name == SERVICE_MODULE
        return SimpleNamespace(
            run_capture_facts_workbench_request=run_import,
            run_synthetic_capture_facts_workbench_request=run_simulation,
        )

    monkeypatch.setattr(tof_platform_api, "import_module", load_stub)
    import_request = '{"capture_id":"capture-001"}'
    simulation_request = '{"fixture":"synthetic-three-stage"}'

    actual_import = tof_platform_api.tof_platform_import_capture_facts(
        None, import_request
    )
    actual_simulation = (
        tof_platform_api.tof_platform_run_capture_facts_simulation(
            None, simulation_request
        )
    )

    assert actual_import is import_result
    assert actual_simulation is simulation_result
    assert calls == [
        ("import", import_request),
        ("simulation", simulation_request),
    ]


def test_capture_facts_exceptions_fail_closed_with_structured_issues(
    monkeypatch,
) -> None:
    def blocked(_request_json: str) -> dict:
        raise RuntimeError("capture facts core is not ready")

    monkeypatch.setattr(
        tof_platform_api,
        "import_module",
        lambda name: SimpleNamespace(
            run_capture_facts_workbench_request=blocked,
            run_synthetic_capture_facts_workbench_request=blocked,
        )
        if name == SERVICE_MODULE
        else None,
    )

    responses = (
        tof_platform_api.tof_platform_import_capture_facts(None, "{}"),
        tof_platform_api.tof_platform_run_capture_facts_simulation(
            None, "{}"
        ),
    )

    for response in responses:
        assert response["success"] is False
        assert response["status"] == "BLOCKED_BY_CAPTURE_FACTS"
        assert len(response["issues"]) == 1
        issue = response["issues"][0]
        assert set(issue) == {"code", "path", "detail"}
        assert issue["code"] == "BLOCKED_BY_CAPTURE_FACTS"
        assert issue["path"].startswith(SERVICE_MODULE)
        assert "not ready" in issue["detail"]
        assert response["read_only"] is True
        for flag in REAL_ACTION_AND_RELEASE_FLAGS:
            assert response[flag] is False


def test_api_js_exposes_capture_facts_bridges() -> None:
    source = (
        Path(tof_platform_api.__file__).resolve().parents[1]
        / "web"
        / "js"
        / "api.js"
    ).read_text(encoding="utf-8")

    assert "async importCaptureFacts(requestJson)" in source
    assert (
        "API.call('tof_platform_import_capture_facts', requestJson)" in source
    )
    assert "async runCaptureFactsSimulation(requestJson)" in source
    assert (
        "API.call('tof_platform_run_capture_facts_simulation', requestJson)"
        in source
    )
