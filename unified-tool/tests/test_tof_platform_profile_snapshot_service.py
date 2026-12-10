"""离线 Profile 校验服务、公开 API 与可见入口的聚焦测试。"""

from __future__ import annotations

from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest

from core.tof_platform import profile_snapshot_service as service
from web_api import WebApi
from web_api import tof_platform_api


def _frozen_document() -> MappingProxyType:
    versions = {
        "package_schema_version": 1,
        "abi_version": 12,
        "profile_schema_version": 8,
        "feature_schema_version": 7,
        "trace_schema_version": 6,
        "frame_schema_version": 1,
    }
    stages = []
    for stage in range(3):
        stages.append(
            {
                "stage_config": {
                    "stage_id": stage,
                    "stage_config_hash": f"{stage + 1:064X}",
                    "tuning_mode": "VOLTAGE",
                    "frequency_set_hz": 1_000_000,
                    "frequency_set_control_code": None,
                    "ld_setpoint_mv": 10_000 + stage * 10_000,
                    "apd_setpoint_mv": 120_000,
                    "tx_pulse_width_code": 10,
                    "accumulation_budget": 16,
                    "wave_sample_count": 64,
                },
                "enabled_feature_mask": 7,
                "parameter_blocks": (
                    {"section_id": "STAGE_POLICY"},
                ),
            }
        )
    models = (
        {
            "route": {
                "product_mode": 2,
                "stage_id": 0,
                "signal_class": 1,
                "feature_schema_version": 7,
            },
            "model_id": 2,
            "model_version": 2,
            "required_input_mask": 0x31,
            "capability_mask": 1,
            "parameters": {
                "section_id": "J58_ENERGY6XFIT",
                "content_sha256": "A" * 64,
            },
        },
        {
            "route": {
                "product_mode": 2,
                "stage_id": 0,
                "signal_class": 2,
                "feature_schema_version": 7,
            },
            "model_id": 2,
            "model_version": 2,
            "required_input_mask": 0x31,
            "capability_mask": 1,
            "parameters": {
                "section_id": "J58_ENERGY6XFIT",
                "content_sha256": "B" * 64,
            },
        },
    )
    return MappingProxyType(
        {
            "identity": MappingProxyType(
                {
                    "content_sha256": "C" * 64,
                    "content_crc32": 123,
                    "content_size_bytes": 456,
                    "profile_version": 2,
                    "versions": MappingProxyType(versions),
                }
            ),
            "profile": MappingProxyType(
                {
                    "product_mode": 2,
                    "capability_mask": 3,
                    "stage_configs": tuple(stages),
                    "models": models,
                    "global_blocks": (),
                }
            ),
        }
    )


def test_service_requires_external_sha_binding(monkeypatch) -> None:
    called = False

    def should_not_import(*_args, **_kwargs):
        nonlocal called
        called = True

    monkeypatch.setattr(service, "import_profile_snapshot", should_not_import)
    with pytest.raises(ValueError, match="expected_sha256 必填"):
        service.validate_profile_snapshot_payload("{}", expected_sha256="")
    assert called is False


def test_service_summarizes_three_stages_and_normal_saturated_routes(monkeypatch) -> None:
    calls = []

    def import_stub(source, *, expected_sha256=None):
        calls.append((source, expected_sha256))
        return _frozen_document()

    monkeypatch.setattr(service, "import_profile_snapshot", import_stub)
    result = service.validate_profile_snapshot_payload(
        "canonical-json", expected_sha256="C" * 64
    )
    assert calls == [("canonical-json", "C" * 64)]
    assert result["status"] == "IDENTITY_BOUND_PROFILE_READY"
    assert result["eligible_for_capture_freeze"] is True
    assert result["selected_for_capture"] is False
    assert [item["stage_name"] for item in result["profile"]["stage_configs"]] == [
        "S0", "S1", "S2"
    ]
    assert {item["signal_class"] for item in result["profile"]["models"]} == {
        "NORMAL", "SATURATED_CALCULABLE"
    }
    assert result["device_connected"] is False
    assert result["database_written"] is False
    assert result["release_eligible"] is False


def test_public_api_is_exposed_and_fails_closed(monkeypatch) -> None:
    def load_stub(name: str):
        assert name == "core.tof_platform.profile_snapshot_service"

        def validate(*_args, **_kwargs):
            raise ValueError("外部 SHA 不匹配")

        return SimpleNamespace(validate_profile_snapshot_payload=validate)

    monkeypatch.setattr(tof_platform_api, "import_module", load_stub)
    assert callable(getattr(WebApi, "tof_platform_validate_profile_snapshot", None))
    result = tof_platform_api.tof_platform_validate_profile_snapshot(
        None, "{}", "D" * 64
    )
    assert result["success"] is False
    assert result["eligible_for_capture_freeze"] is False
    assert result["database_written"] is False
    assert "外部 SHA 不匹配" in result["error"]


def test_workbench_exposes_file_sha_and_read_only_validation() -> None:
    root = Path(__file__).resolve().parents[1]
    page = (root / "web/pages/tof_training_platform.html").read_text(encoding="utf-8")
    script = (root / "web/js/pages/tof_training_platform.js").read_text(encoding="utf-8")
    api = (root / "web/js/api.js").read_text(encoding="utf-8")
    assert "tof-profile-file" in page
    assert "tof-profile-sha256" in page
    assert "tof-validate-profile" in page
    assert "validateProfileSnapshot" in script
    assert "tof_platform_validate_profile_snapshot" in api
