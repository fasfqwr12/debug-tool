"""CaptureFacts 工作台的纯内存三段汇合与前端接线聚焦门。

本文件只使用显式合成观测和静态源码文本，不连接设备、数据库或网络。合成
READY 仅证明控制与接口闭合，所有结果都必须保持 NEVER_RELEASE。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from core.tof_platform.capture_facts_import_service import (
    CAPTURE_FACTS_BLOCKED,
    CAPTURE_FACTS_READY,
)
from core.tof_platform.capture_facts_wire import (
    VALID_KNOWN_MASK,
    CaptureFactsMetadataLayout,
    CaptureFactsProductMode,
    CaptureFactsWaveformSemantics,
)
from core.tof_platform.capture_facts_workbench_service import (
    run_capture_facts_workbench_request,
    run_synthetic_capture_facts_workbench_request,
)
from core.tof_platform.frame_contract import (
    DatasetRole,
    MetadataPrefixLayout,
    WaveformSemantics,
)
from core.tof_platform.profile_snapshot_io import export_profile_snapshot
from tests.test_tof_platform_profile_snapshot_content import _profile
from web_api import WebApi
from web_api import tof_platform_api


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
CONTEXT_FIELDS = (
    "schema_version",
    "profile_snapshot_json",
    "expected_profile_sha256",
    "expected_profile_crc32",
    "expected_profile_version",
    "capture_plan",
    "version_chain",
    "expected_request_id",
)
ACTION_AND_RELEASE_FLAGS = (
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


def _synthetic_request(*, fault: str | dict[str, str] = "none") -> dict[str, object]:
    """构造三段显式现场事实；服务不得从 Profile 计划值补字段。"""

    profile = _profile()
    snapshot = export_profile_snapshot(profile)
    request_id = 7_301
    sequence_start = 9_001
    firmware_build_hash = "B" * 64
    boot_session_id = "C" * 32
    observations: dict[str, dict[str, object]] = {}

    for stage_profile in profile.stage_configs:
        config = stage_profile.stage_config
        stage_number = int(config.stage_id)
        assert config.frequency_set_hz is not None
        assert config.frequency_set_control_code is not None
        logical_wave = [
            1_000 + stage_number * 100 + index
            for index in range(config.wave_sample_count)
        ]
        observations[config.stage_id.name] = {
            "valid_fields": VALID_KNOWN_MASK,
            "capture_sequence": sequence_start + stage_number,
            "request_id": request_id,
            "product_mode": int(CaptureFactsProductMode.I2_FREQUENCY_TUNED),
            "stage_id": stage_number,
            "waveform_semantics": int(CaptureFactsWaveformSemantics.RAW_SUM),
            "metadata_layout": int(
                CaptureFactsMetadataLayout.FREQ_CONTROL_AND_ACCUMULATION
            ),
            "metadata_prefix_words": 2,
            "actual_accumulation": config.accumulation_budget,
            "actual_frequency_hz": config.frequency_set_hz,
            "actual_frequency_control_code": config.frequency_set_control_code,
            "ld_feedback_mv": 9_500 + stage_number,
            "apd_feedback_mv": 118_000 + stage_number,
            "temperature_mdeg_c": 25_000,
            "sample_window_start_bins": config.sample_window_start_bins,
            "physical_bin_offset_q16": config.physical_bin_offset_q16,
            "delay_q16_bins": config.delay_q16_bins,
            "acquisition_flags": 0,
            "stage_config_hash": config.stage_config_hash,
            "firmware_build_hash": firmware_build_hash,
            "boot_session_id": boot_session_id,
            "sample_words": [
                config.frequency_set_control_code,
                config.accumulation_budget,
                *logical_wave,
            ],
        }

    return {
        "schema_version": 1,
        "profile_snapshot_json": snapshot["canonical_json"],
        "expected_profile_sha256": profile.content_sha256,
        "expected_profile_crc32": profile.content_crc32,
        "expected_profile_version": profile.profile_version,
        "capture_plan": {
            "experiment_id": "capture-facts-gate-experiment",
            "recipe_id": "capture-facts-gate-recipe",
            "truth_group_id": "capture-facts-gate-truth-group",
            "repeat_id": "capture-facts-gate-repeat",
            "dataset_role": DatasetRole.SYNTHETIC.value,
            "hardware_param_set_id": "A" * 64,
            "truth_mm": 10_000,
            "reflectance_percent": 10.0,
            "temperature_millic": 25_000,
            "range_mode": "FORCED_STAGE",
            "target_mode": "B",
            "environment_mode": "NORMAL",
            "waveform_semantics": WaveformSemantics.RAW_SUM.value,
            "metadata_prefix_layout": (
                MetadataPrefixLayout.FREQ_CONTROL_AND_ACCUMULATION.value
            ),
            "capture_id_prefix": "capture-facts-gate",
            "capture_sequence_start": sequence_start,
            "labels": {"evidence_scope": "CONTROL_AND_INTERFACE_ONLY"},
        },
        "version_chain": {
            "device_model": "i2-synthetic-gate",
            "mcu_uid": "synthetic-mcu-no-device",
            "hardware_version": "synthetic-hw-1",
            "mcu_firmware_version": "synthetic-mcu-fw-1",
            "fpga_version": "synthetic-fpga-1",
            "protocol_version": "synthetic-tcf1-1",
            "host_version": "synthetic-host-1",
            "public_c_version": "synthetic-public-c-abi12",
            "build_hash": firmware_build_hash,
        },
        "expected_request_id": request_id,
        "synthetic_observations": observations,
        "fault": fault,
    }


def _assert_never_release(response: dict[str, object]) -> None:
    assert response["never_release"] is True
    assert response["read_only"] is True
    assert response["qualification"] == {
        "T1": "NOT_CREATED",
        "V1": "NOT_RUN",
        "F1": "NOT_RUN",
    }
    for flag in ACTION_AND_RELEASE_FLAGS:
        assert response[flag] is False, flag


def test_synthetic_ready_and_returned_wire_use_the_same_three_stage_join() -> None:
    request = _synthetic_request()

    simulated = run_synthetic_capture_facts_workbench_request(request)

    assert simulated["success"] is True
    assert simulated["status"] == CAPTURE_FACTS_READY
    assert simulated["ready"] is True
    assert simulated["issues"] == []
    assert simulated["missing_fields"] == []
    assert [item["stage_name"] for item in simulated["records"]] == [
        "S0",
        "S1",
        "S2",
    ]
    assert simulated["wire"]["record_count"] == 3
    assert simulated["artifact"]["bundle"]["captured_stage_count"] == 3
    assert [
        item["stage_name"]
        for item in simulated["artifact"]["logical_waves"]
    ] == ["S0", "S1", "S2"]
    _assert_never_release(simulated)

    imported_request = {name: request[name] for name in CONTEXT_FIELDS}
    imported_request["wire_b64"] = simulated["wire_b64"]
    imported = run_capture_facts_workbench_request(imported_request)

    assert imported["success"] is True
    assert imported["status"] == CAPTURE_FACTS_READY
    assert imported["ready"] is True
    assert imported["records"] == simulated["records"]
    assert imported["artifact"] == simulated["artifact"]
    assert imported["wire"] == simulated["wire"]
    _assert_never_release(imported)


@pytest.mark.parametrize(
    "fault",
    (
        {
            "kind": "drop_valid_bit",
            "stage": "S1",
            "field": "actual_ld_feedback_mv",
        },
        {"kind": "corrupt_crc", "stage": "S2"},
    ),
    ids=("drop-valid-bit", "corrupt-crc"),
)
def test_missing_valid_fact_and_corrupt_crc_both_fail_closed(
    fault: dict[str, str],
) -> None:
    response = run_synthetic_capture_facts_workbench_request(
        _synthetic_request(fault=fault)
    )

    assert response["status"] == CAPTURE_FACTS_BLOCKED
    assert response["ready"] is False
    assert response["artifact"] is None
    assert response["issues"]
    issue_codes = {item["code"] for item in response["issues"]}
    if fault["kind"] == "drop_valid_bit":
        assert "MISSING_FIELD" in issue_codes
        assert "S1.actual_ld_feedback_mv" in response["missing_fields"]
    else:
        assert any("CRC" in code for code in issue_codes)
    _assert_never_release(response)


def test_api_html_and_page_script_expose_the_capture_facts_workbench() -> None:
    assert callable(getattr(WebApi, "tof_platform_import_capture_facts", None))
    assert callable(
        getattr(WebApi, "tof_platform_run_capture_facts_simulation", None)
    )
    assert "tof_platform_import_capture_facts" in tof_platform_api.__all__
    assert "tof_platform_run_capture_facts_simulation" in tof_platform_api.__all__

    api_js = (REPOSITORY_ROOT / "web" / "js" / "api.js").read_text(
        encoding="utf-8"
    )
    for expected in (
        "async importCaptureFacts(requestJson)",
        "API.call('tof_platform_import_capture_facts', requestJson)",
        "async runCaptureFactsSimulation(requestJson)",
        "API.call('tof_platform_run_capture_facts_simulation', requestJson)",
    ):
        assert expected in api_js, expected

    html = (
        REPOSITORY_ROOT / "web" / "pages" / "tof_training_platform.html"
    ).read_text(encoding="utf-8")
    dom_ids = (
        "tof-capture-facts-title",
        "tof-capture-facts-wire-file",
        "tof-import-capture-facts",
        "tof-capture-facts-context",
        "tof-load-capture-facts-simulation-template",
        "tof-run-capture-facts-simulation",
        "tof-download-capture-facts-wire",
        "tof-capture-facts-simulation",
        "tof-capture-facts-status",
        "tof-capture-facts-summary",
        "tof-capture-facts-stage-body",
        "tof-capture-facts-missing-fields",
        "tof-capture-facts-issues",
    )
    for dom_id in dom_ids:
        assert f'id="{dom_id}"' in html, dom_id

    for safety_text in (
        "STRICT / READ_ONLY",
        "SYNTHETIC_ONLY / NEVER_RELEASE",
        "command_sent=false",
        "device_connected=false",
        "slipway_moved=false",
        "capture_started=false",
        "production_database_written=false",
        "flash_written=false",
        "training_started=false",
        "regression_started=false",
        "release_eligible=false",
        "模板不含距离结论",
    ):
        assert safety_text in html, safety_text

    page_js = (
        REPOSITORY_ROOT
        / "web"
        / "js"
        / "pages"
        / "tof_training_platform.js"
    ).read_text(encoding="utf-8")
    for method in (
        "async function importCaptureFacts",
        "async function runCaptureFactsSimulation",
        "API.tofPlatform.importCaptureFacts(",
        "API.tofPlatform.runCaptureFactsSimulation(",
    ):
        assert method in page_js, method
    for dom_id in dom_ids[1:]:
        assert f"'{dom_id}'" in page_js, dom_id
    for safety_field in (
        "never_release",
        "command_sent",
        "device_connected",
        "slipway_moved",
        "capture_started",
        "production_database_written",
        "flash_written",
        "training_started",
        "regression_started",
        "release_eligible",
    ):
        assert safety_field in page_js, safety_field
