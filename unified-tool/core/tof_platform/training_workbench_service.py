"""六个训练 Tab 共用的只读事实适配器。"""

from __future__ import annotations

from typing import Any, Mapping

from .training_execution_service import read_training_contract
from .training_workflow_service import read_training_workflow


def _safety() -> dict[str, bool]:
    return {
        "read_only": True,
        "device_connected": False,
        "slipway_moved": False,
        "capture_started": False,
        "production_database_written": False,
        "training_started": False,
        "regression_started": False,
        "flash_written": False,
        "release_eligible": False,
    }


def _read_domain(domain_id: str, request: Mapping[str, Any] | None) -> dict[str, Any]:
    workflow = read_training_workflow(request)
    step = next(item for item in workflow["steps"] if item["step_id"] == domain_id)
    training_contract = (
        read_training_contract(domain_id)
        if domain_id in {"near-field", "signal-judge", "distance-model", "compensation"}
        else None
    )
    return {
        "success": True,
        "schema_version": workflow["schema_version"],
        "domain_id": domain_id,
        "status": step["status"],
        "implementation": step["implementation"],
        "implementation_ref": step["implementation_ref"],
        "input_integrity": step["input_integrity"],
        "profile_parameters": {
            "sections": step["profile_sections"],
            "training_contract": (
                None if training_contract is None else training_contract.get("contract")
            ),
        },
        "candidate_delta": step["candidate_delta"],
        "replay_result": step["replay_result"],
        "dependencies": step["dependencies"],
        "blockers": step["blockers"],
        "training_operation": (
            None
            if training_contract is None
            else {
                "status": training_contract.get("status"),
                "domain_id": domain_id,
                "entry": "training_execution_service.run_offline_training",
            }
        ),
        "workflow_order": workflow["workflow"]["step_order"],
        "qualification": workflow["qualification"],
        **_safety(),
    }


def read_near_field_workbench(request: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return _read_domain("near-field", request)


def read_signal_judge_workbench(request: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return _read_domain("signal-judge", request)


def read_stage_policy_workbench(request: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return _read_domain("stage-policy", request)


def read_distance_model_workbench(request: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return _read_domain("distance-model", request)


def read_compensation_workbench(request: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return _read_domain("compensation", request)


def read_regression_release_workbench(request: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return _read_domain("regression-release", request)


__all__ = [
    "read_compensation_workbench",
    "read_distance_model_workbench",
    "read_near_field_workbench",
    "read_regression_release_workbench",
    "read_signal_judge_workbench",
    "read_stage_policy_workbench",
]
