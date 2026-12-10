"""统一 ToF 可见训练平台首版的聚焦验收。"""

from __future__ import annotations

from pathlib import Path

import pytest

from core.tof_platform import synthetic_smoke_service as service
from web_api import WebApi
from web_api import tof_platform_api


@pytest.fixture(scope="module")
def synthetic_result() -> dict:
    """整组测试只实际运行一次真实公共 DLL。"""

    return service.run_synthetic_stp1()


def test_status_is_read_only_and_truthful() -> None:
    status = service.tof_platform_status()
    assert status["success"] is True
    assert status["runtime_available"] is True
    assert status["mode"] == "SYNTHETIC"
    assert status["release_policy"] == "NEVER"
    assert status["release_eligible"] is False
    assert status["qualification"] == {
        "T1": "NOT_RUN", "V1": "NOT_RUN", "F1": "NOT_RUN"
    }
    assert len(status["workflow"]) == 8


def test_production_service_does_not_import_test_fixtures() -> None:
    source = Path(service.__file__).read_text(encoding="utf-8")
    assert "from tests" not in source
    assert "import tests" not in source


def test_real_dll_pipeline_training_and_native_decisions_close(
    synthetic_result: dict,
) -> None:
    result = synthetic_result
    assert result["success"] is True
    assert result["training"]["status"] == "SUCCESS"
    assert result["training"]["reason_code"] == "STP1_TRAIN_OK"
    assert result["training"]["candidate_count"] == 3
    assert result["winner"]["parameter_tuple"] == [
        7, 8, 65536, 0, 0, 0, 0, 0, 42000, 35000, 0, 2
    ]
    assert {
        item["sample_id"]: item["actual_action"]["name"]
        for item in result["samples"]
    } == {
        "weak_narrow": "GOTO_S2",
        "medium": "GOTO_S1",
        "strong_wide": "ACCEPT",
    }
    assert all(item["label_match"] for item in result["samples"])
    assert all(item["native_pipeline_proof_sha256"] for item in result["samples"])


def test_delta_and_qualification_can_never_claim_release(
    synthetic_result: dict,
) -> None:
    result = synthetic_result
    assert result["mode"] == "SYNTHETIC"
    assert result["release_policy"] == "NEVER"
    assert result["release_eligible"] is False
    assert result["delta"]["provenance_scope"] == "SYNTHETIC"
    assert result["delta"]["release_policy"] == "NEVER"
    assert result["delta"]["release_eligible"] is False
    assert result["qualification"] == {
        "T1": "NOT_RUN", "V1": "NOT_RUN", "F1": "NOT_RUN"
    }


def test_web_api_methods_are_exposed_and_keep_failure_truthful(monkeypatch) -> None:
    assert callable(getattr(WebApi, "tof_platform_status", None))
    assert callable(getattr(WebApi, "tof_platform_run_synthetic_stp1", None))
    monkeypatch.setattr(
        tof_platform_api,
        "run_synthetic_stp1",
        lambda: (_ for _ in ()).throw(RuntimeError("synthetic failure")),
    )
    response = tof_platform_api.tof_platform_run_synthetic_stp1(None)
    assert response["success"] is False
    assert response["mode"] == "SYNTHETIC"
    assert response["release_policy"] == "NEVER"
    assert response["release_eligible"] is False
    assert response["qualification"]["T1"] == "NOT_RUN"
