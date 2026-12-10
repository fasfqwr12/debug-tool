"""统一 ToF 三段采集契约状态与公开 API 的聚焦测试。"""

from __future__ import annotations

from pathlib import Path

from core.tof_platform.capture_contract_service import capture_contract_status
from web_api import WebApi
from web_api import tof_platform_api


def test_status_exposes_real_code_readiness_and_runtime_blockers() -> None:
    result = capture_contract_status()

    assert result["success"] is True
    assert result["status"] == "IMPLEMENTATION_READY_INPUTS_BLOCKED"
    assert all(result["implementation"].values())
    assert [item["step"] for item in result["flow"]] == [1, 2, 3, 4]
    assert result["qualification"] == {
        "T1": "NOT_CREATED", "V1": "NOT_RUN", "F1": "NOT_RUN"
    }
    assert result["device_connected"] is False
    assert result["capture_started"] is False
    assert result["database_written"] is False
    assert result["release_eligible"] is False


def test_planned_and_actual_fields_are_kept_separate() -> None:
    result = capture_contract_status()

    frozen = set(result["frozen_before_s0_fields"])
    actual = set(result["required_actual_stage_fields"])
    assert "StageConfig[S0/S1/S2]" in frozen
    assert "actual_accumulation" in actual
    assert "actual_accumulation" not in frozen
    assert any("actual_frequency_hz" in item for item in actual)
    assert any(item["code"] == "SLIPWAY_ACTUAL_OBSERVATIONS_NOT_BOUND" for item in result["blockers"])


def test_public_api_is_exposed_and_truthful() -> None:
    assert callable(getattr(WebApi, "tof_platform_capture_contract_status", None))
    result = tof_platform_api.tof_platform_capture_contract_status(None)
    assert result["success"] is True
    assert result["operation"] == "CAPTURE_CONTRACT_PREFLIGHT"
    assert result["device_connected"] is False


def test_workbench_contains_visible_contract_preflight() -> None:
    root = Path(__file__).resolve().parents[1]
    page = (root / "web/pages/tof_training_platform.html").read_text(encoding="utf-8")
    script = (root / "web/js/pages/tof_training_platform.js").read_text(encoding="utf-8")
    assert "tof-check-capture-contract" in page
    assert "tof-capture-contract-flow" in page
    assert "tof_platform_capture_contract_status" in script or "captureContractStatus" in script
