"""采集/准入 Tab 的只读生产能力视图。"""

from __future__ import annotations

from typing import Any, Mapping


def _safety() -> dict[str, bool]:
    return {
        "read_only": True,
        "command_sent": False,
        "device_connected": False,
        "slipway_moved": False,
        "capture_started": False,
        "production_database_written": False,
        "training_started": False,
        "regression_started": False,
        "flash_written": False,
        "release_eligible": False,
    }


def read_capture_admission_workbench(
    request: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """只检查调用方声明的输入键；不构造上下文、不读库、不执行采集。"""

    request = {} if request is None else request
    if not isinstance(request, Mapping):
        raise TypeError("request 必须是对象")
    required = (
        "capture_cycle_context",
        "stage_payloads",
        "transaction_store",
        "training_item",
        "manifest_context",
    )
    declared = tuple(name for name in required if request.get(name) is not None)
    missing = tuple(name for name in required if name not in declared)
    return {
        "success": True,
        "schema_version": 1,
        "status": "IMPLEMENTED_WAITING_FOR_INJECTED_INPUT" if missing else "INPUT_DECLARED_UNVERIFIED",
        "operation": "READ_CAPTURE_ADMISSION_WORKBENCH",
        "input_integrity": {
            "status": "INPUT_INCOMPLETE" if missing else "DECLARED_NOT_EXECUTED",
            "required": list(required),
            "declared": list(declared),
            "missing": list(missing),
        },
        "production_chain": [
            "adapt_frozen_capture_cycle",
            "CaptureTransactionStore.log_capture_group",
            "load_capture_group + S0/S1/S2 integrity",
            "DataRouter.route_bundle(TRAIN)",
            "AdmissionArtifact + DatasetManifest v2 assert_integrity",
        ],
        "profile_parameters": request.get("profile_identity"),
        "candidate_delta": {"status": "NOT_APPLICABLE", "kind": "ADMISSION_ARTIFACT"},
        "replay_result": {"status": "NOT_RUN", "next": "software_closure_service"},
        "blockers": [
            {"code": "INPUT_INCOMPLETE", "field": name} for name in missing
        ] + [
            {
                "code": "READ_ONLY_WORKBENCH",
                "detail": "工作台读取不会执行采集、事务写入或 DataRouter",
            }
        ],
        **_safety(),
    }


__all__ = ["read_capture_admission_workbench"]
