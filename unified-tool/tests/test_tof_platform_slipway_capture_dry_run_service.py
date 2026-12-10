from __future__ import annotations

import json

from core.tof_platform.profile_snapshot_io import export_profile_snapshot
from core.tof_platform.slipway_capture_dry_run_service import (
    SLIPWAY_DRY_RUN_BLOCKED,
    SLIPWAY_DRY_RUN_WAITING,
    build_slipway_capture_dry_run_package,
)
from tests.test_tof_platform_profile_snapshot_content import _profile
from web_api import tof_platform_api


def _request() -> dict[str, object]:
    profile = _profile()
    snapshot = export_profile_snapshot(profile)
    return {
        "schema_version": 1,
        "profile_snapshot_json": snapshot["canonical_json"],
        "expected_profile_sha256": profile.content_sha256,
        "expected_profile_crc32": profile.content_crc32,
        "expected_profile_version": profile.profile_version,
        "experiment_id": "dry-run-experiment-001",
        "recipe_id": "dry-run-recipe-001",
        "dataset_role": "TRAIN",
        "hardware_param_set_id": "A" * 64,
        "training_item_id": "stage-policy",
        "device_id": "i2-dry-run",
        "version_chain_candidate": {
            "device_model": "i2",
            "mcu_uid": "candidate-mcu-001",
            "hardware_version": "candidate-hw-1",
            "mcu_firmware_version": "candidate-mcu-fw-1",
            "fpga_version": "candidate-fpga-1",
            "protocol_version": "candidate-protocol-1",
            "host_version": "candidate-host-1",
            "public_c_version": "candidate-public-c-abi12",
            "build_hash": "B" * 64,
        },
        "capture_matrix": {
            "positions_mm": [10_000, 12_000],
            "reflectances_percent": [10, 90],
            "repeats": 2,
        },
        "range_mode": "FORCED_STAGE",
        "target_mode": "B",
        "environment_mode": "NORMAL",
        "waveform_semantics": "RAW_SUM",
        "metadata_prefix_layout": "NONE",
        "capture_id_prefix": "dry-run-capture",
        "capture_sequence_start": 1001,
        "labels": {"scene": "SINGLE_TARGET"},
    }


def test_matrix_expands_to_atomic_s0_s1_s2_command_intents() -> None:
    result = build_slipway_capture_dry_run_package(json.dumps(_request()))

    assert result["success"] is True
    assert result["status"] == SLIPWAY_DRY_RUN_WAITING
    assert result["task_package_ready"] is True
    assert result["matrix_summary"]["truth_group_count"] == 8
    assert result["matrix_summary"]["command_intent_count"] == 24
    assert len({item["truth_group_id"] for item in result["truth_groups"]}) == 8
    expected_poll = [
        "AA EE CC 00 00 00 00 00 BB FF",
        "AA EE CC 01 00 00 00 00 BB FF",
        "AA EE CC 02 00 00 00 00 BB FF",
    ]
    for group in result["truth_groups"]:
        assert [item["stage_name"] for item in group["stages"]] == [
            "S0", "S1", "S2"
        ]
        assert [
            item["command_intent"]["params"]["poll_hex"]
            for item in group["stages"]
        ] == expected_poll
        assert all(
            item["command_intent"]["function"] == "legacy_wave"
            for item in group["stages"]
        )
        assert all(
            item["command_intent"]["save_record"] is False
            for item in group["stages"]
        )
        assert all(item["command_sent"] is False for item in group["stages"])


def test_planned_matrix_values_never_masquerade_as_actual_truth() -> None:
    result = build_slipway_capture_dry_run_package(_request())
    first = result["truth_groups"][0]
    template = first["preview_request_template"]

    assert first["planned_target_mm"] == 10_000
    assert first["planned_reflectance_percent"] == 10
    assert template["capture_plan"]["truth_mm"] is None
    assert template["capture_plan"]["reflectance_percent"] is None
    assert template["capture_plan"]["temperature_millic"] is None
    assert template["version_chain"] is None
    assert first["preview_request_template_executable"] is False
    assert "actual_pos_mm" in first["pending_actual_fields"]
    assert "version_chain_confirmation" in first["pending_actual_fields"]
    assert "stage_config_confirmation" in first["pending_actual_fields"]
    assert set(template) == {
        "schema_version",
        "profile_snapshot_json",
        "expected_profile_sha256",
        "expected_profile_crc32",
        "expected_profile_version",
        "capture_plan",
        "version_chain",
        "stage_payloads",
        "training_item_id",
    }
    assert result["qualification"]["T1"] == "NOT_CREATED"


def test_unknown_cycle_or_wrong_profile_identity_fails_closed() -> None:
    unknown = _request()
    unknown["stage_cycle"] = ["S0", "S2"]
    blocked = build_slipway_capture_dry_run_package(unknown)
    assert blocked["status"] == SLIPWAY_DRY_RUN_BLOCKED
    assert blocked["issues"][0]["code"] == "UNKNOWN_FIELD"

    wrong_profile = _request()
    wrong_profile["expected_profile_sha256"] = "F" * 64
    blocked = build_slipway_capture_dry_run_package(wrong_profile)
    assert blocked["status"] == SLIPWAY_DRY_RUN_BLOCKED
    assert blocked["issues"][0]["code"] == "PROFILE_IDENTITY_INVALID"
    assert blocked["truth_groups"] == []
    assert blocked["command_sent"] is False
    assert blocked["production_database_written"] is False


def test_api_failure_preserves_all_physical_safety_boundaries(monkeypatch) -> None:
    def load_stub(_name):
        raise ImportError("dry-run service unavailable")

    monkeypatch.setattr(tof_platform_api, "import_module", load_stub)
    result = (
        tof_platform_api.tof_platform_build_slipway_capture_dry_run_package(
            None, "{}"
        )
    )
    assert result["status"] == SLIPWAY_DRY_RUN_BLOCKED
    assert result["command_sent"] is False
    assert result["device_connected"] is False
    assert result["slipway_moved"] is False
    assert result["capture_started"] is False
    assert result["production_database_written"] is False
    assert result["release_eligible"] is False
