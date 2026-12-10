"""滑台三段采集 dry-run 任务包页面的直接静态 UI 门。"""

from __future__ import annotations

from pathlib import Path
import re


def _sources() -> tuple[str, str, str]:
    root = Path(__file__).resolve().parents[1]
    return (
        (root / "web/pages/tof_training_platform.html").read_text(encoding="utf-8"),
        (root / "web/js/pages/tof_training_platform.js").read_text(encoding="utf-8"),
        (root / "web/js/api.js").read_text(encoding="utf-8"),
    )


def test_dry_run_workbench_binds_profile_and_renders_frozen_contract() -> None:
    page, script, api = _sources()

    assert "滑台三段采集 dry-run 任务包" in page
    for element_id in (
        "tof-build-slipway-dry-run-package",
        "tof-slipway-dry-run-request",
        "tof-slipway-dry-run-status",
        "tof-slipway-dry-run-summary",
        "tof-slipway-dry-run-issues",
        "tof-slipway-dry-run-groups",
        "tof-slipway-dry-run-safety",
    ):
        assert element_id in page
        assert element_id in script

    for request_key in (
        "schema_version",
        "profile_snapshot_json",
        "expected_profile_sha256",
        "expected_profile_crc32",
        "expected_profile_version",
        "experiment_id",
        "recipe_id",
        "dataset_role",
        "hardware_param_set_id",
        "training_item_id",
        "device_id",
        "version_chain_candidate",
        "capture_matrix",
        "positions_mm",
        "reflectances_percent",
        "repeats",
        "range_mode",
        "target_mode",
        "environment_mode",
        "waveform_semantics",
        "metadata_prefix_layout",
        "capture_id_prefix",
        "capture_sequence_start",
        "labels",
    ):
        assert request_key in script

    for response_key in (
        "status",
        "dry_run_package_id",
        "matrix_summary",
        "truth_groups",
        "planned_target_mm",
        "planned_reflectance_percent",
        "repeat_id",
        "stages",
        "pending_actual_fields",
        "qualification",
        "command_sent",
        "device_connected",
        "slipway_moved",
        "capture_started",
        "production_database_written",
        "release_eligible",
    ):
        assert response_key in script

    assert "buildSlipwayCaptureDryRunPackage(request)" in script
    assert "buildSlipwayCaptureDryRunPackage(request)" in api
    assert "tof_platform_build_slipway_capture_dry_run_package" in api
    assert "JSON.stringify(request)" in api
    assert "state.validatedProfile.snapshotJson" in script
    assert "state.validatedProfile.expectedProfileSha256" in script
    assert "state.validatedProfile.expectedProfileCrc32" in script
    assert "state.validatedProfile.expectedProfileVersion" in script


def test_dry_run_section_has_only_offline_package_action() -> None:
    page, _, _ = _sources()
    section = page.split("滑台三段采集 dry-run 任务包", 1)[1].split("离线三段事务预演", 1)[0]
    button_labels = {
        re.sub(r"<[^>]+>", "", label).strip()
        for label in re.findall(r"<button\b[^>]*>(.*?)</button>", section, re.S)
    }

    assert button_labels == {"生成离线任务包"}
    assert "S0-S2 命令意图" in section
    assert "待回填字段" in section
    for forbidden in (
        "连接设备",
        "移动滑台",
        "开始采集",
        "写库",
        "训练",
        "发布",
        "Flash",
    ):
        assert forbidden not in button_labels
