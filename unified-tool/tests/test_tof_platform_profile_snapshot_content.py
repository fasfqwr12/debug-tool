from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from types import MappingProxyType
from typing import Any

import pytest

from core.tof_platform.frame_contract import StageConfigRecord, StageId
from core.tof_platform.profile_contract import (
    FEATURE_FREQUENCY_POSITION,
    FEATURE_SNR,
    FEATURE_STABILITY,
    FEATURE_STRENGTH,
    FEATURE_WIDTH_ENERGY,
    CanonicalBlock,
    ContractVersions,
    ModelBinding,
    ModelRoute,
    ProductMode,
    ProfileContent,
    SignalClass,
    StageProfileConfig,
)
from core.tof_platform.profile_snapshot_io import (
    ProfileSnapshotError,
    export_profile_snapshot,
    import_profile_snapshot_content,
)


PROFILE_VERSION = 41
FEATURE_MASK = (
    FEATURE_STRENGTH
    | FEATURE_SNR
    | FEATURE_WIDTH_ENERGY
    | FEATURE_FREQUENCY_POSITION
    | FEATURE_STABILITY
)


def _sha(value: int) -> str:
    return f"{value:064X}"


def _stage(stage: StageId) -> StageProfileConfig:
    return StageProfileConfig(
        stage_config=StageConfigRecord(
            stage_id=stage,
            stage_config_hash=_sha(100 + int(stage)),
            profile_version=PROFILE_VERSION,
            tuning_mode="FREQUENCY",
            frequency_low_hz=60_000_000,
            frequency_high_hz=80_000_000,
            frequency_set_hz=65_000_000 + int(stage) * 5_000_000,
            frequency_set_control_code=300 + int(stage),
            ld_setpoint_mv=10_000 + int(stage) * 1_000,
            apd_setpoint_mv=120_000 + int(stage) * 1_000,
            tx_pulse_width_code=10 + int(stage),
            accumulation_budget=16 + int(stage) * 8,
            wave_sample_count=64,
            sample_window_start_bins=24,
            physical_bin_offset_q16=int(stage) << 16,
            delay_q16_bins=int(stage) << 15,
            sample_period_ps=500,
        ),
        enabled_feature_mask=FEATURE_MASK,
        parameter_blocks=(
            CanonicalBlock(
                section_id="STAGE_POLICY",
                schema_version=1,
                payload={
                    "stage_id": int(stage),
                    "accept_threshold_q16": 65_536 + int(stage),
                },
            ),
        ),
    )


def _model(stage: StageId) -> ModelBinding:
    return ModelBinding(
        route=ModelRoute(
            product_mode=ProductMode.FREQUENCY_TUNED,
            stage_id=stage,
            signal_class=SignalClass.NORMAL,
        ),
        model_id=1_000 + int(stage),
        model_version=1,
        required_input_mask=0x13,
        capability_mask=0x01,
        parameters=CanonicalBlock(
            section_id="NORMAL_DISTANCE_MODEL",
            schema_version=1,
            payload={
                "stage_id": int(stage),
                "offset_mm": int(stage),
                "slope_q16": 65_536,
            },
        ),
    )


def _profile() -> ProfileContent:
    return ProfileContent(
        versions=ContractVersions(),
        profile_version=PROFILE_VERSION,
        product_mode=ProductMode.FREQUENCY_TUNED,
        capability_mask=0x23,
        stage_configs=tuple(_stage(stage) for stage in StageId),
        models=tuple(_model(stage) for stage in StageId),
        global_blocks=(
            CanonicalBlock(
                section_id="COMPENSATION",
                schema_version=1,
                payload={
                    "algorithm_id": 1,
                    "coefficients_q16": [65_536, -128, 7],
                },
            ),
        ),
    )


def _expected(profile: ProfileContent) -> dict[str, Any]:
    return {
        "expected_sha256": profile.content_sha256,
        "expected_crc32": profile.content_crc32,
        "expected_profile_version": profile.profile_version,
    }


def _canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def test_validated_snapshot_restores_strongly_typed_canonical_profile_content() -> None:
    original = _profile()
    exported = export_profile_snapshot(original)

    restored = import_profile_snapshot_content(exported, **_expected(original))

    assert isinstance(restored, ProfileContent)
    assert restored is not original
    assert restored.stage_configs[0] is not original.stage_configs[0]
    assert restored.canonical_bytes() == original.canonical_bytes()
    assert restored.content_sha256 == original.content_sha256
    assert restored.content_crc32 == original.content_crc32
    assert restored.content_size_bytes == original.content_size_bytes
    restored.verify_identity(original.content_sha256, original.content_crc32)
    restored.assert_integrity()
    assert (
        export_profile_snapshot(restored)["canonical_json"]
        == exported["canonical_json"]
    )


def test_content_tampering_is_rejected_before_profile_content_is_returned() -> None:
    profile = _profile()
    document = json.loads(export_profile_snapshot(profile)["canonical_json"])
    document["profile"]["global_blocks"][0]["payload"][
        "algorithm_id"
    ] = 99

    with pytest.raises(ProfileSnapshotError, match="canonical SHA-256 不匹配"):
        import_profile_snapshot_content(
            _canonical_json(document),
            **_expected(profile),
        )


@pytest.mark.parametrize(
    ("identity_name", "wrong_value", "message"),
    (
        ("expected_sha256", "F" * 64, "外部期望 Profile SHA-256 不匹配"),
        ("expected_crc32", None, "外部期望 Profile CRC32 不匹配"),
        (
            "expected_profile_version",
            PROFILE_VERSION + 1,
            "外部期望 Profile version 不匹配",
        ),
    ),
    ids=("sha256", "crc32", "profile-version"),
)
def test_external_expected_identity_mismatch_fails_closed(
    identity_name: str,
    wrong_value: object,
    message: str,
) -> None:
    profile = _profile()
    expected = _expected(profile)
    expected[identity_name] = (
        profile.content_crc32 ^ 1 if wrong_value is None else wrong_value
    )

    with pytest.raises(ProfileSnapshotError, match=message):
        import_profile_snapshot_content(
            export_profile_snapshot(profile),
            **expected,
        )


@pytest.mark.parametrize(
    "missing_identity",
    ("expected_sha256", "expected_crc32", "expected_profile_version"),
)
def test_profile_content_entry_cannot_skip_any_external_identity(
    missing_identity: str,
) -> None:
    profile = _profile()
    expected = _expected(profile)
    expected[missing_identity] = None

    with pytest.raises(ProfileSnapshotError, match="必须同时提供外部期望"):
        import_profile_snapshot_content(
            export_profile_snapshot(profile),
            **expected,
        )


def test_mutating_input_after_import_cannot_change_the_frozen_result() -> None:
    profile = _profile()
    source = bytearray(
        export_profile_snapshot(profile)["canonical_json"].encode("utf-8")
    )
    restored = import_profile_snapshot_content(source, **_expected(profile))
    canonical_before = restored.canonical_bytes()

    source[:] = b"{\"snapshot_kind\":\"CHANGED\"}"

    assert restored.canonical_bytes() == canonical_before
    assert restored.content_sha256 == profile.content_sha256
    assert isinstance(restored.global_blocks[0].payload, MappingProxyType)
    assert restored.global_blocks[0].payload["coefficients_q16"] == (
        65_536,
        -128,
        7,
    )
    with pytest.raises(TypeError):
        restored.global_blocks[0].payload["algorithm_id"] = 2
    with pytest.raises(FrozenInstanceError):
        restored.profile_version = PROFILE_VERSION + 1
    restored.assert_integrity()
