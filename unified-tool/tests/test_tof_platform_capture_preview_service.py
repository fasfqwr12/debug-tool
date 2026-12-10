from __future__ import annotations

import base64
import json
from copy import deepcopy

from core.tof_platform.capture_preview_service import (
    CAPTURE_PREVIEW_BLOCKED,
    CAPTURE_PREVIEW_READY,
    preview_capture_transaction,
)
from core.tof_platform.frame_contract import StageId
from core.tof_platform.profile_snapshot_io import export_profile_snapshot
from tests.test_tof_platform_profile_snapshot_content import _profile
from web_api import tof_platform_api


def _wave_b64(words: tuple[int, ...]) -> str:
    raw = b"".join(value.to_bytes(2, "big") for value in words)
    return base64.b64encode(raw).decode("ascii")


def _request() -> dict[str, object]:
    profile = _profile()
    snapshot = export_profile_snapshot(profile)
    payloads = {}
    for stage_profile in profile.stage_configs:
        config = stage_profile.stage_config
        stage = config.stage_id
        wave = tuple((int(stage) + index + 1) & 0xFFFF for index in range(64))
        payloads[stage.name] = {
            "success": True,
            "actual_accumulation": config.accumulation_budget,
            "add_num_wave": config.accumulation_budget,
            "actual_frequency_hz": config.frequency_set_hz,
            "actual_frequency_control_code": config.frequency_set_control_code,
            "freq_raw": config.frequency_set_control_code,
            "wave_format": "u16be_b64",
            "wave_b64": _wave_b64(wave),
            "wave_count": len(wave),
            "acquisition_complete": True,
            "labels": {"provider": "offline-preview-fixture"},
        }
    return {
        "schema_version": 1,
        "profile_snapshot_json": snapshot["canonical_json"],
        "expected_profile_sha256": profile.content_sha256,
        "expected_profile_crc32": profile.content_crc32,
        "expected_profile_version": profile.profile_version,
        "capture_plan": {
            "experiment_id": "preview-experiment-001",
            "recipe_id": "preview-recipe-001",
            "truth_group_id": "preview-truth-001",
            "repeat_id": "preview-repeat-001",
            "dataset_role": "TRAIN",
            "hardware_param_set_id": "A" * 64,
            "truth_mm": 10_000,
            "reflectance_percent": 10.0,
            "temperature_millic": 25_000,
            "range_mode": "FORCED_STAGE",
            "target_mode": "B",
            "environment_mode": "NORMAL",
            "waveform_semantics": "RAW_SUM",
            "metadata_prefix_layout": "NONE",
            "capture_id_prefix": "preview-001",
            "capture_sequence_start": 1,
            "labels": {"scene": "SINGLE_TARGET"},
        },
        "version_chain": {
            "device_model": "i2-preview",
            "mcu_uid": "preview-mcu-001",
            "hardware_version": "preview-hw-1",
            "mcu_firmware_version": "preview-mcu-fw-1",
            "fpga_version": "preview-fpga-1",
            "protocol_version": "preview-protocol-1",
            "host_version": "preview-host-1",
            "public_c_version": "preview-public-c-abi12",
            "build_hash": "B" * 64,
        },
        "stage_payloads": payloads,
        "training_item_id": "signal-judge",
    }


def test_complete_preview_uses_temporary_store_reload_and_data_router() -> None:
    result = preview_capture_transaction(json.dumps(_request()))

    assert result["success"] is True
    assert result["status"] == CAPTURE_PREVIEW_READY
    assert result["ready"] is True
    assert result["temporary_store"]["group_count"] == 1
    assert result["temporary_store"]["frame_count"] == 3
    assert result["temporary_store"]["database_deleted_after_preview"] is True
    assert result["data_router"]["integrity_verified"] is True
    assert result["data_router"]["accepted_count"] == 3
    assert result["qualification"]["T1"] == "PREVIEW_CONTRACT_ONLY"
    assert result["device_connected"] is False
    assert result["production_database_written"] is False
    assert result["release_eligible"] is False


def test_missing_actual_field_is_blocked_without_bundle_or_temporary_write() -> None:
    request = _request()
    request["stage_payloads"]["S0"].pop("actual_accumulation")

    result = preview_capture_transaction(request)

    assert result["success"] is True
    assert result["status"] == CAPTURE_PREVIEW_BLOCKED
    assert result["ready"] is False
    assert "S0.actual_accumulation" in {item["path"] for item in result["issues"]}
    assert result["temporary_store"]["created"] is False
    assert result["temporary_store"]["frame_count"] == 0
    assert result["data_router"]["executed"] is False
    assert result["qualification"]["T1"] == "NOT_CREATED"


def test_wrong_external_profile_identity_fails_closed_before_temporary_store() -> None:
    request = _request()
    request["expected_profile_sha256"] = "F" * 64

    result = preview_capture_transaction(request)

    assert result["success"] is False
    assert result["status"] == CAPTURE_PREVIEW_BLOCKED
    assert result["issues"][0]["code"] == "PROFILE_IDENTITY_INVALID"
    assert result["temporary_store"]["created"] is False
    assert result["production_database_written"] is False


def test_non_train_role_and_api_failure_both_preserve_safe_boundaries(monkeypatch) -> None:
    request = _request()
    request["capture_plan"]["dataset_role"] = "VALIDATE"
    blocked = preview_capture_transaction(request)
    assert blocked["issues"][0]["code"] == "PREVIEW_ROLE_NOT_ALLOWED"

    def load_stub(_name):
        raise ImportError("preview unavailable")

    monkeypatch.setattr(tof_platform_api, "import_module", load_stub)
    failed = tof_platform_api.tof_platform_preview_capture_transaction(None, "{}")
    assert failed["status"] == "BLOCKED"
    assert failed["device_connected"] is False
    assert failed["production_database_written"] is False
    assert failed["release_eligible"] is False
