from __future__ import annotations

import hashlib
import json
import zlib
from dataclasses import FrozenInstanceError, replace
from types import SimpleNamespace

import pytest

import core.tof_platform.admission_artifact as admission_artifact_module
from core.tof_platform.data_admission import (
    AdmissionPurpose,
    AdmissionReason,
    DataGrade,
    admit_bundle,
)
from core.tof_platform.data_router import (
    DataRouterError,
    ManifestRouteContext,
    admission_report_sha256,
    route_bundle,
)
from core.tof_platform.dataset_manifest import (
    DATASET_MANIFEST_SCHEMA_VERSION,
    DatasetManifest,
)
from core.tof_platform.frame_contract import (
    FRAME_SCHEMA_VERSION,
    BundleStatus,
    DatasetRole,
    FrameBundleRecord,
    FrameEnvelopeRecord,
    MetadataPrefixLayout,
    SlotStatus,
    SourceKind,
    StageConfigRecord,
    StageId,
    StageSlot,
    VersionChain,
    WaveformSemantics,
)
from core.tof_platform.profile_contract import (
    CanonicalBlock,
    ContractVersions,
    ProductMode,
    ProfileContent,
    StageProfileConfig,
)


HARDWARE_SET_HASH = "A" * 64
BUILD_HASH = "C" * 64
PROFILE_VERSION = 8


def _sha(label: object) -> str:
    return hashlib.sha256(str(label).encode("utf-8")).hexdigest().upper()


def _crc32_u16be(wave: tuple[int, ...]) -> int:
    raw = b"".join(value.to_bytes(2, "big") for value in wave)
    return zlib.crc32(raw) & 0xFFFFFFFF


def _version(*, uid: str = "mcu-001", build_hash: str = BUILD_HASH) -> VersionChain:
    return VersionChain(
        device_model="i2-test",
        mcu_uid=uid,
        hardware_version="hw-1",
        mcu_firmware_version="mcu-1",
        fpga_version="fpga-1",
        protocol_version="protocol-1",
        host_version="host-1",
        public_c_version="public-c-abi12",
        build_hash=build_hash,
    )


def _stage_config(
    stage: StageId,
    wave_count: int,
    *,
    profile_version: int = PROFILE_VERSION,
    config_marker: int = 0,
) -> StageConfigRecord:
    return StageConfigRecord(
        stage_id=stage,
        stage_config_hash=_sha(
            f"router-stage-{int(stage)}-v{profile_version}-marker{config_marker}"
        ),
        profile_version=profile_version,
        tuning_mode="FREQUENCY",
        frequency_low_hz=90_000_000,
        frequency_high_hz=110_000_000,
        frequency_set_hz=100_000_000 + int(stage) + config_marker * 1_000,
        frequency_set_control_code=100 + int(stage) + config_marker,
        ld_setpoint_mv=1200,
        apd_setpoint_mv=1800,
        tx_pulse_width_code=8,
        accumulation_budget=32,
        wave_sample_count=wave_count,
        sample_window_start_bins=0,
        physical_bin_offset_q16=int(stage) << 16,
        delay_q16_bins=int(stage) << 15,
        sample_period_ps=500,
    )


def _profile(
    *,
    profile_version: int = PROFILE_VERSION,
    content_marker: int = 1,
    s1_config_marker: int = 0,
) -> ProfileContent:
    stages = tuple(
        StageProfileConfig(
            stage_config=_stage_config(
                stage,
                4,
                profile_version=profile_version,
                config_marker=(s1_config_marker if stage is StageId.S1 else 0),
            ),
            enabled_feature_mask=0,
        )
        for stage in StageId
    )
    return ProfileContent(
        versions=ContractVersions(),
        profile_version=profile_version,
        product_mode=ProductMode.FREQUENCY_TUNED,
        capability_mask=0x21,
        stage_configs=stages,
        models=(),
        global_blocks=(
            CanonicalBlock(
                section_id="data-router-test-global",
                schema_version=1,
                payload={"content_marker": content_marker},
            ),
        ),
    )


def _profile_configs(profile: ProfileContent) -> tuple[StageConfigRecord, ...]:
    return tuple(stage.stage_config for stage in profile.stage_configs)


def _source_for_role(role: DatasetRole) -> SourceKind:
    if role is DatasetRole.SYNTHETIC:
        return SourceKind.SYNTHETIC
    if role is DatasetRole.DIAGNOSTIC:
        return SourceKind.DB_IMPORT
    return SourceKind.SLIPWAY_LIVE


def _frame(
    stage: StageId,
    *,
    profile: ProfileContent,
    stage_config: StageConfigRecord,
    role: DatasetRole,
    version: VersionChain,
    source_kind: SourceKind | None = None,
    capture_id: str | None = None,
    truth_group_id: str = "truth-group-1",
    hardware_param_set_id: str = HARDWARE_SET_HASH,
    declared_profile_hash: str | None = None,
    acquisition_complete: bool = True,
    wave_crc32: int | None = None,
    recipe_id: str = "recipe-v3",
) -> FrameEnvelopeRecord:
    wave = (int(stage) + 1, 100, 200, 300)
    assert stage_config.wave_sample_count == len(wave)
    profile_hash = declared_profile_hash or profile.content_sha256
    return FrameEnvelopeRecord(
        schema_version=FRAME_SCHEMA_VERSION,
        experiment_id="experiment-1",
        recipe_id=recipe_id,
        truth_group_id=truth_group_id,
        capture_id=capture_id or f"capture-{stage.name.lower()}",
        capture_sequence=101 + int(stage) * 97,
        repeat_id="repeat-1",
        dataset_role=role,
        source_kind=source_kind or _source_for_role(role),
        hardware_param_set_id=hardware_param_set_id,
        profile_hash=profile_hash,
        version=version,
        stage_config=stage_config,
        forced_stage=True,
        range_mode="FORCED_STAGE",
        target_mode="FIRST",
        environment_mode="NORMAL",
        waveform_semantics=WaveformSemantics.RAW_SUM,
        metadata_prefix_layout=MetadataPrefixLayout.NONE,
        actual_accumulation=stage_config.accumulation_budget,
        actual_frequency_hz=stage_config.frequency_set_hz,
        actual_frequency_control_code=stage_config.frequency_set_control_code,
        wave_u16=wave,
        wave_crc32=_crc32_u16be(wave) if wave_crc32 is None else wave_crc32,
        acquisition_complete=acquisition_complete,
        truth_mm=100_000,
        reflectance_percent=50.0,
        temperature_millic=25_000,
        labels={"scene": "SINGLE_TARGET"},
    )


def _bundle(
    role: DatasetRole = DatasetRole.TRAIN,
    *,
    profile: ProfileContent | None = None,
    frame_configs: tuple[StageConfigRecord, ...] | None = None,
    declared_profile_hash: str | None = None,
    status: BundleStatus = BundleStatus.COMMITTED,
) -> FrameBundleRecord:
    actual_profile = profile or _profile()
    configs = frame_configs or _profile_configs(actual_profile)
    profile_hash = declared_profile_hash or actual_profile.content_sha256
    version = _version()
    slots = tuple(
        StageSlot(
            stage_id=stage,
            status=SlotStatus.CAPTURED,
            frame=_frame(
                stage,
                profile=actual_profile,
                stage_config=config,
                role=role,
                version=version,
                declared_profile_hash=profile_hash,
            ),
        )
        for stage, config in zip(StageId, configs, strict=True)
    )
    return FrameBundleRecord(
        schema_version=FRAME_SCHEMA_VERSION,
        experiment_id="experiment-1",
        truth_group_id="truth-group-1",
        repeat_id="repeat-1",
        dataset_role=role,
        hardware_param_set_id=HARDWARE_SET_HASH,
        profile_hash=profile_hash,
        bundle_status=status,
        slots=slots,
    )


def _replace_frame(
    bundle: FrameBundleRecord,
    stage: StageId,
    **changes: object,
) -> FrameBundleRecord:
    slots: list[StageSlot] = []
    for slot in bundle.slots:
        if slot.stage_id is stage:
            assert slot.frame is not None
            slot = replace(slot, frame=replace(slot.frame, **changes))
        slots.append(slot)
    return replace(bundle, slots=tuple(slots))


def _context(**changes: object) -> ManifestRouteContext:
    values: dict[str, object] = {
        "manifest_id": "manifest-signal-v2",
        "manifest_version": 2,
        "recipe_version": "recipe-v3",
        "created_by": "pytest",
        "created_at": "2026-07-28T08:00:00+08:00",
    }
    values.update(changes)
    return ManifestRouteContext(**values)


def _assert_rejected_without_proof(result: object) -> None:
    assert result.accepted == ()
    assert result.admission_artifact is None
    assert result.capture_references == ()
    assert result.dataset_manifest is None
    assert all(record.manifest_reference is None for record in result.rejected)


def _replace_bundle_group_identity(
    bundle: FrameBundleRecord,
    **changes: str,
) -> FrameBundleRecord:
    """同时替换 Bundle 与三帧组身份，构造另一笔内部合法事务。"""

    slots = tuple(
        replace(
            slot,
            frame=(
                None
                if slot.frame is None
                else replace(slot.frame, **changes)
            ),
        )
        for slot in bundle.slots
    )
    return replace(bundle, slots=slots, **changes)


def _replace_route_proof_chain(result: object, proof_source: object):
    """保留当前 RoutedCapture，只把另一笔路由的 proof 链整体接入。"""

    assert len(result.accepted) == len(proof_source.accepted)
    records = tuple(
        replace(record, manifest_reference=proof_record.manifest_reference)
        for record, proof_record in zip(
            result.accepted,
            proof_source.accepted,
            strict=True,
        )
    )
    return replace(
        result,
        accepted=records,
        admission_artifact=proof_source.admission_artifact,
        dataset_manifest=proof_source.dataset_manifest,
    )


@pytest.mark.parametrize(
    ("target", "role", "purpose", "grade", "route_name"),
    [
        ("TRAIN", DatasetRole.TRAIN, AdmissionPurpose.TRAIN, DataGrade.T1, "TRAIN"),
        ("V1", DatasetRole.VALIDATE, AdmissionPurpose.VALIDATE, DataGrade.V1, "V1"),
        ("F1", DatasetRole.FINAL_TEST, AdmissionPurpose.FINAL_TEST, DataGrade.F1, "F1"),
        (
            "DIAGNOSTIC",
            DatasetRole.DIAGNOSTIC,
            AdmissionPurpose.DIAGNOSTIC,
            DataGrade.H1,
            "DIAGNOSTIC",
        ),
        (
            "SYNTHETIC",
            DatasetRole.SYNTHETIC,
            AdmissionPurpose.SYNTHETIC_CONTROL,
            DataGrade.SYNTHETIC,
            "SYNTHETIC",
        ),
    ],
)
def test_five_strict_routes_call_existing_admission_once_and_build_manifest(
    monkeypatch: pytest.MonkeyPatch,
    target: str,
    role: DatasetRole,
    purpose: AdmissionPurpose,
    grade: DataGrade,
    route_name: str,
) -> None:
    profile = _profile()
    bundle = _bundle(role, profile=profile)
    calls: list[tuple[FrameBundleRecord, AdmissionPurpose]] = []

    def counted(bundle: FrameBundleRecord, actual_purpose: AdmissionPurpose):
        calls.append((bundle, actual_purpose))
        return admit_bundle(bundle, actual_purpose)

    monkeypatch.setattr(admission_artifact_module, "admit_bundle", counted)
    result = route_bundle(
        bundle,
        {"item_id": "signal-judge", "target_role": target},
        manifest_context=_context(),
        acquisition_profile=profile,
    )

    assert len(calls) == 1
    assert calls[0][1] is purpose
    assert result.purpose is purpose
    assert result.target_role is role
    assert result.route_name == route_name
    assert result.admission_report is not None
    assert result.admission_report.grade is grade
    assert result.admission_artifact is not None
    assert result.admission_artifact.profile_hash == profile.content_sha256
    assert result.reason_codes == ()
    assert len(result.accepted) == 3
    assert result.rejected == ()
    assert all(record.admission_grade is grade for record in result.accepted)
    assert all(record.manifest_reference is not None for record in result.accepted)
    assert isinstance(result.dataset_manifest, DatasetManifest)
    assert result.dataset_manifest.schema_version == DATASET_MANIFEST_SCHEMA_VERSION == 2
    assert result.dataset_manifest.role is role
    assert result.dataset_manifest.item_id == "signal-judge"
    assert result.dataset_manifest.admitted_capture_ids == (
        "capture-s0",
        "capture-s1",
        "capture-s2",
    )
    result.assert_integrity()
    result.admission_artifact.assert_content_integrity()
    result.dataset_manifest.assert_integrity()
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("source_role", "target"),
    [
        (DatasetRole.TRAIN, "V1"),
        (DatasetRole.VALIDATE, "TRAIN"),
        (DatasetRole.TRAIN, "DIAGNOSTIC"),
        (DatasetRole.DIAGNOSTIC, "SYNTHETIC"),
    ],
)
def test_role_and_purpose_mismatch_is_always_routed_to_rejection(
    source_role: DatasetRole,
    target: str,
) -> None:
    profile = _profile()
    result = route_bundle(
        _bundle(source_role, profile=profile),
        {"item_id": "signal-judge", "target_role": target},
        manifest_context=_context(),
        acquisition_profile=profile,
    )

    _assert_rejected_without_proof(result)
    assert len(result.rejected) == 3
    assert AdmissionReason.DATASET_ROLE_MISMATCH.value in result.reason_codes
    assert all(record.admitted is False for record in result.rejected)
    assert all(
        record.admission_grade is DataGrade.REJECTED
        for record in result.rejected
    )
    result.assert_integrity()


def test_explicit_target_cannot_override_training_item_role() -> None:
    with pytest.raises(DataRouterError, match="角色.*不一致"):
        route_bundle(
            _bundle(DatasetRole.TRAIN),
            {"item_id": "signal-judge", "target_role": "TRAIN"},
            "V1",
        )


def test_conflicting_roles_inside_training_item_are_rejected() -> None:
    with pytest.raises(DataRouterError, match="角色.*不一致"):
        route_bundle(
            _bundle(DatasetRole.TRAIN),
            {
                "item_id": "signal-judge",
                "target_role": "TRAIN",
                "dataset_role": "V1",
            },
        )


def test_unknown_historical_grade_is_not_a_route_role() -> None:
    with pytest.raises(DataRouterError, match="非法 target role"):
        route_bundle(_bundle(), "signal-judge", "H1")


def test_mixed_frame_roles_are_rejected_without_partial_acceptance() -> None:
    profile = _profile()
    bundle = _replace_frame(
        _bundle(profile=profile),
        StageId.S1,
        dataset_role=DatasetRole.VALIDATE,
    )
    result = route_bundle(
        bundle,
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
        acquisition_profile=profile,
    )

    _assert_rejected_without_proof(result)
    assert AdmissionReason.DATASET_ROLE_MISMATCH.value in result.reason_codes
    assert all(record.admission_grade is DataGrade.REJECTED for record in result.rejected)


def test_missing_stage_is_rejected_without_artifact_or_manifest() -> None:
    profile = _profile()
    source = _bundle(profile=profile)
    bundle = replace(source, slots=source.slots[:2])
    result = route_bundle(
        bundle,
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
        acquisition_profile=profile,
    )

    _assert_rejected_without_proof(result)
    assert AdmissionReason.STAGE_MISSING.value in result.reason_codes


@pytest.mark.parametrize(
    ("mutation", "reason"),
    [
        (
            lambda bundle: replace(bundle, bundle_status=BundleStatus.INCOMPLETE),
            AdmissionReason.BUNDLE_NOT_COMMITTED,
        ),
        (
            lambda bundle: _replace_frame(bundle, StageId.S1, wave_crc32=0),
            AdmissionReason.WAVE_CRC_MISMATCH,
        ),
        (
            lambda bundle: _replace_frame(
                bundle,
                StageId.S2,
                acquisition_complete=False,
            ),
            AdmissionReason.CAPTURE_INCOMPLETE,
        ),
    ],
)
def test_unadmitted_bundle_can_never_keep_a_usable_grade(
    mutation,
    reason: AdmissionReason,
) -> None:
    profile = _profile()
    result = route_bundle(
        mutation(_bundle(profile=profile)),
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
        acquisition_profile=profile,
    )

    _assert_rejected_without_proof(result)
    assert reason.value in result.reason_codes
    assert all(record.admission_grade is DataGrade.REJECTED for record in result.rejected)
    assert result.rejected_references == ()


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"truth_group_id": "borrowed-group"}, AdmissionReason.GROUP_MISMATCH),
        ({"hardware_param_set_id": "D" * 64}, AdmissionReason.HARDWARE_SET_MISMATCH),
        ({"profile_hash": "E" * 64}, AdmissionReason.PROFILE_MISMATCH),
        ({"version": _version(uid="mcu-other")}, AdmissionReason.VERSION_MISMATCH),
    ],
)
def test_group_hardware_profile_and_version_identity_tampering_is_rejected(
    changes: dict[str, object],
    reason: AdmissionReason,
) -> None:
    profile = _profile()
    result = route_bundle(
        _replace_frame(_bundle(profile=profile), StageId.S1, **changes),
        "signal-judge",
        "TRAIN",
        acquisition_profile=profile,
    )

    _assert_rejected_without_proof(result)
    assert reason.value in result.reason_codes


def test_invalid_mutated_stage_config_identity_cannot_be_accepted() -> None:
    profile = _profile()
    bundle = _bundle(profile=profile)
    frame = bundle.slots[0].frame
    assert frame is not None
    object.__setattr__(frame.stage_config, "stage_config_hash", "BAD")

    result = route_bundle(
        bundle,
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
        acquisition_profile=profile,
    )

    _assert_rejected_without_proof(result)
    assert result.admission_report is None
    assert result.admission_report_sha256 is None
    assert result.reason_codes == (AdmissionReason.SCHEMA_MISMATCH.value,)


def test_missing_authoritative_profile_is_rejected_without_proof() -> None:
    profile = _profile()
    result = route_bundle(
        _bundle(profile=profile),
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
    )

    _assert_rejected_without_proof(result)
    assert result.reason_codes == (AdmissionReason.PROFILE_MISMATCH.value,)
    assert result.admission_report is not None


def test_wrong_profile_content_hash_is_rejected_without_proof() -> None:
    acquisition_profile = _profile(content_marker=1)
    wrong_profile = _profile(content_marker=2)
    assert acquisition_profile.content_sha256 != wrong_profile.content_sha256

    result = route_bundle(
        _bundle(profile=acquisition_profile),
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
        acquisition_profile=wrong_profile,
    )

    _assert_rejected_without_proof(result)
    assert result.reason_codes == (AdmissionReason.PROFILE_MISMATCH.value,)


def test_wrong_profile_version_is_rejected_without_proof() -> None:
    captured_profile = _profile()
    wrong_profile = _profile(profile_version=PROFILE_VERSION + 1)
    bundle = _bundle(
        profile=captured_profile,
        declared_profile_hash=wrong_profile.content_sha256,
    )

    result = route_bundle(
        bundle,
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
        acquisition_profile=wrong_profile,
    )

    _assert_rejected_without_proof(result)
    assert result.reason_codes == (
        AdmissionReason.PROFILE_VERSION_MISMATCH.value,
    )


def test_wrong_profile_stage_config_is_rejected_without_proof() -> None:
    captured_profile = _profile()
    wrong_profile = _profile(s1_config_marker=1)
    bundle = _bundle(
        profile=captured_profile,
        declared_profile_hash=wrong_profile.content_sha256,
    )

    result = route_bundle(
        bundle,
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
        acquisition_profile=wrong_profile,
    )

    _assert_rejected_without_proof(result)
    assert result.reason_codes == (AdmissionReason.CONFIG_MISMATCH.value,)


def test_forged_admission_report_identity_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _profile()
    bundle = _bundle(profile=profile)

    def forged(bundle: FrameBundleRecord, purpose: AdmissionPurpose):
        report = admit_bundle(bundle, purpose)
        identity = dict(report.identity)
        identity["truth_group_id"] = "forged-group"
        return replace(report, identity=identity)

    monkeypatch.setattr(admission_artifact_module, "admit_bundle", forged)
    with pytest.raises(DataRouterError, match="ADMISSION_IDENTITY_MISMATCH"):
        route_bundle(
            bundle,
            "signal-judge",
            "TRAIN",
            acquisition_profile=profile,
        )


def test_forged_admission_grade_cannot_upgrade_route(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _profile()
    bundle = _bundle(profile=profile)

    def forged(bundle: FrameBundleRecord, purpose: AdmissionPurpose):
        return replace(admit_bundle(bundle, purpose), grade=DataGrade.V1)

    monkeypatch.setattr(admission_artifact_module, "admit_bundle", forged)
    with pytest.raises(DataRouterError, match="ADMISSION_GRADE_MISMATCH"):
        route_bundle(
            bundle,
            "signal-judge",
            "TRAIN",
            acquisition_profile=profile,
        )


def test_mutation_during_admission_is_detected_without_second_admission_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _profile()
    bundle = _bundle(profile=profile)
    calls = 0

    def mutating(bundle: FrameBundleRecord, purpose: AdmissionPurpose):
        nonlocal calls
        calls += 1
        report = admit_bundle(bundle, purpose)
        frame = bundle.slots[0].frame
        assert frame is not None
        object.__setattr__(frame, "profile_hash", "D" * 64)
        return report

    monkeypatch.setattr(admission_artifact_module, "admit_bundle", mutating)
    result = route_bundle(
        bundle,
        "signal-judge",
        "TRAIN",
        acquisition_profile=profile,
    )
    assert calls == 1
    _assert_rejected_without_proof(result)
    assert result.reason_codes == (AdmissionReason.SCHEMA_MISMATCH.value,)
    assert "SOURCE_IDENTITY_MUTATED" in result.rejected[0].detail


def test_non_report_return_from_admission_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _profile()
    replacement = lambda *_: object()
    monkeypatch.setattr(admission_artifact_module, "admit_bundle", replacement)
    result = route_bundle(
        _bundle(profile=profile),
        "signal-judge",
        "TRAIN",
        acquisition_profile=profile,
    )

    _assert_rejected_without_proof(result)
    assert result.reason_codes == (AdmissionReason.SCHEMA_MISMATCH.value,)
    assert "无法解释输入" in result.rejected[0].detail
    assert "accepted" in result.rejected[0].detail


def test_routed_capture_preserves_profile_stage_hardware_and_version_chain() -> None:
    profile = _profile()
    source = _bundle(profile=profile)
    result = route_bundle(
        source,
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
        acquisition_profile=profile,
    )
    record = result.accepted[1]
    source_frame = source.slots[1].frame
    assert source_frame is not None

    assert record.capture_id == source_frame.capture_id
    assert record.capture_sequence == source_frame.capture_sequence
    assert record.recipe_id == source_frame.recipe_id
    assert record.acquisition_profile_hash == profile.content_sha256
    assert record.acquisition_profile_version == PROFILE_VERSION
    assert record.hardware_param_set_id == HARDWARE_SET_HASH
    assert record.stage_config_hash == source_frame.stage_config.stage_config_hash
    assert record.stage_config == source_frame.stage_config
    assert record.version == source_frame.version
    assert record.stage_config is not source_frame.stage_config
    assert record.version is not source_frame.version
    assert record.admission_report is result.admission_report
    assert record.admission_report_sha256 == result.admission_report_sha256
    assert record.manifest_reference is not None
    assert result.admission_artifact is not None
    assert record.manifest_reference.source_sha256 == record.source_sha256
    assert (
        record.manifest_reference.admission_report_sha256
        == result.admission_report_sha256
    )
    assert (
        record.manifest_reference.admission_artifact_sha256,
        record.manifest_reference.admission_artifact_crc32,
        record.manifest_reference.admission_artifact_size_bytes,
    ) == (
        result.admission_artifact.canonical_sha256,
        result.admission_artifact.canonical_crc32,
        result.admission_artifact.canonical_size_bytes,
    )
    assert result.admission_report is not None
    assert result.admission_report.identity["profile_hash"] == profile.content_sha256
    assert result.admission_report.identity["profile_version"] == str(PROFILE_VERSION)
    assert result.admission_report.identity["hardware_param_set_id"] == HARDWARE_SET_HASH


def test_manifest_v2_binds_every_capture_to_artifact_triple_identity() -> None:
    profile = _profile()
    result = route_bundle(
        _bundle(profile=profile),
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
        acquisition_profile=profile,
    )
    artifact = result.admission_artifact
    manifest = result.dataset_manifest
    assert artifact is not None
    assert manifest is not None

    expected = (
        artifact.canonical_sha256,
        artifact.canonical_crc32,
        artifact.canonical_size_bytes,
    )
    assert manifest.schema_version == DATASET_MANIFEST_SCHEMA_VERSION == 2
    assert len(manifest.captures) == 3
    assert all(
        (
            reference.admission_artifact_sha256,
            reference.admission_artifact_crc32,
            reference.admission_artifact_size_bytes,
        )
        == expected
        for reference in manifest.captures
    )


@pytest.mark.parametrize(
    "field_name",
    (
        "canonical_sha256",
        "canonical_crc32",
        "canonical_size_bytes",
    ),
)
def test_artifact_triple_identity_tampering_fails_closed(
    field_name: str,
) -> None:
    profile = _profile()
    result = route_bundle(
        _bundle(profile=profile),
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
        acquisition_profile=profile,
    )
    artifact = result.admission_artifact
    assert artifact is not None

    tampered = {
        "canonical_sha256": _sha("tampered-artifact"),
        "canonical_crc32": (artifact.canonical_crc32 + 1) & 0xFFFFFFFF,
        "canonical_size_bytes": artifact.canonical_size_bytes + 1,
    }[field_name]
    object.__setattr__(artifact, field_name, tampered)

    with pytest.raises(DataRouterError, match="AdmissionArtifact.*(身份|integrity|content)"):
        result.assert_integrity()


@pytest.mark.parametrize(
    "field_name",
    (
        "admission_artifact_sha256",
        "admission_artifact_crc32",
        "admission_artifact_size_bytes",
    ),
)
def test_manifest_artifact_triple_tampering_fails_closed(
    field_name: str,
) -> None:
    profile = _profile()
    result = route_bundle(
        _bundle(profile=profile),
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
        acquisition_profile=profile,
    )
    manifest = result.dataset_manifest
    artifact = result.admission_artifact
    assert manifest is not None
    assert artifact is not None
    reference = manifest.captures[0]

    tampered = {
        "admission_artifact_sha256": _sha("tampered-reference"),
        "admission_artifact_crc32": (artifact.canonical_crc32 + 1) & 0xFFFFFFFF,
        "admission_artifact_size_bytes": artifact.canonical_size_bytes + 1,
    }[field_name]
    object.__setattr__(reference, field_name, tampered)

    with pytest.raises(DataRouterError, match="DatasetManifest.*(身份|integrity)"):
        result.assert_integrity()


def test_capture_reference_and_manifest_are_immutable_and_tamper_evident() -> None:
    profile = _profile()
    result = route_bundle(
        _bundle(profile=profile),
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
        acquisition_profile=profile,
    )
    assert result.dataset_manifest is not None
    reference = result.dataset_manifest.captures[0]

    with pytest.raises(FrozenInstanceError):
        reference.capture_id = "forbidden"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        result.dataset_manifest.manifest_id = "forbidden"  # type: ignore[misc]

    object.__setattr__(reference, "capture_id", "tampered")
    with pytest.raises(DataRouterError, match="identity|身份|integrity"):
        result.assert_integrity()


def test_admission_report_post_route_tampering_is_detected() -> None:
    profile = _profile()
    result = route_bundle(
        _bundle(profile=profile),
        "signal-judge",
        "TRAIN",
        acquisition_profile=profile,
    )
    assert result.admission_report is not None
    object.__setattr__(result.admission_report, "evidence_scope", "TAMPERED")

    with pytest.raises(DataRouterError, match="AdmissionReport.*身份"):
        result.assert_integrity()


@pytest.mark.parametrize(
    ("field_name", "replacement_value"),
    (
        ("experiment_id", "experiment-other"),
        ("truth_group_id", "truth-group-other"),
        ("repeat_id", "repeat-other"),
    ),
)
def test_replace_cannot_rebaseline_cross_group_artifact_swap(
    field_name: str,
    replacement_value: str,
) -> None:
    profile = _profile()
    base_bundle = _bundle(profile=profile)
    other_bundle = _replace_bundle_group_identity(
        base_bundle,
        **{field_name: replacement_value},
    )
    base = route_bundle(
        base_bundle,
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
        acquisition_profile=profile,
    )
    other = route_bundle(
        other_bundle,
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
        acquisition_profile=profile,
    )

    with pytest.raises(DataRouterError, match="(AdmissionArtifact|RoutedCapture).*身份"):
        _replace_route_proof_chain(base, other)


def test_replace_cannot_rebaseline_forged_reference_and_manifest_chain() -> None:
    profile = _profile()
    result = route_bundle(
        _bundle(profile=profile),
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
        acquisition_profile=profile,
    )
    assert result.admission_artifact is not None
    assert result.dataset_manifest is not None

    forged_artifact_sha256 = _sha("forged-artifact")
    forged_report_sha256 = _sha("forged-report")
    forged_references = tuple(
        replace(
            record.manifest_reference,
            experiment_id="forged-experiment",
            truth_group_id="forged-group",
            source_sha256=_sha(f"forged-source-{record.capture_id}"),
            stage_config_hash=_sha(f"forged-stage-{record.capture_id}"),
            admission_report_sha256=forged_report_sha256,
            admission_artifact_sha256=forged_artifact_sha256,
            admission_artifact_crc32=0x13572468,
            admission_artifact_size_bytes=0x2468,
        )
        for record in result.accepted
    )
    forged_records = tuple(
        replace(record, manifest_reference=reference)
        for record, reference in zip(
            result.accepted,
            forged_references,
            strict=True,
        )
    )
    forged_manifest = replace(
        result.dataset_manifest,
        captures=forged_references,
    )
    with pytest.raises(DataRouterError, match="CaptureReference.*(交叉绑定|身份)"):
        replace(
            result,
            accepted=forged_records,
            dataset_manifest=forged_manifest,
        )


@pytest.mark.parametrize("mismatch_kind", ("profile", "report_identity"))
def test_replace_cannot_rebaseline_artifact_profile_or_report_identity(
    mismatch_kind: str,
) -> None:
    profile = _profile(content_marker=1)
    base_bundle = _bundle(profile=profile)
    if mismatch_kind == "profile":
        other_profile = _profile(content_marker=2)
        other_bundle = _bundle(profile=other_profile)
    else:
        other_profile = profile
        other_bundle = _replace_frame(
            base_bundle,
            StageId.S1,
            capture_sequence=0x1234,
        )

    base = route_bundle(
        base_bundle,
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
        acquisition_profile=profile,
    )
    other = route_bundle(
        other_bundle,
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
        acquisition_profile=other_profile,
    )

    with pytest.raises(
        DataRouterError,
        match="AdmissionArtifact.*(Profile|Report|报告|身份)",
    ):
        _replace_route_proof_chain(base, other)


def test_manifest_is_deterministic_and_contains_no_waveform_payload() -> None:
    context = _context()
    profile = _profile()
    left = route_bundle(
        _bundle(profile=profile),
        "signal-judge",
        "TRAIN",
        manifest_context=context,
        acquisition_profile=profile,
    )
    right = route_bundle(
        _bundle(profile=profile),
        "signal-judge",
        "TRAIN",
        manifest_context=context,
        acquisition_profile=profile,
    )
    assert left.dataset_manifest is not None
    assert right.dataset_manifest is not None

    assert left.dataset_manifest.canonical_bytes() == right.dataset_manifest.canonical_bytes()
    assert left.dataset_manifest.canonical_sha256 == right.dataset_manifest.canonical_sha256
    assert "wave_u16" not in json.dumps(
        left.dataset_manifest.as_manifest(),
        ensure_ascii=False,
    )


def test_manifest_can_be_built_explicitly_without_hidden_defaults() -> None:
    profile = _profile()
    result = route_bundle(
        _bundle(profile=profile),
        "signal-judge",
        "TRAIN",
        acquisition_profile=profile,
    )
    assert result.dataset_manifest is None
    assert result.admission_artifact is not None

    manifest = result.build_manifest(_context())
    assert manifest.role is DatasetRole.TRAIN
    assert manifest.schema_version == DATASET_MANIFEST_SCHEMA_VERSION == 2
    assert manifest.capture_ids == ("capture-s0", "capture-s1", "capture-s2")
    manifest.assert_integrity()


def test_incomplete_manifest_context_is_rejected_instead_of_fabricated() -> None:
    profile = _profile()
    with pytest.raises(DataRouterError, match="manifest_context.*缺少"):
        route_bundle(
            _bundle(profile=profile),
            "signal-judge",
            "TRAIN",
            manifest_context={"manifest_id": "manifest-only"},
            acquisition_profile=profile,
        )


def test_non_bundle_input_returns_schema_rejection_without_fake_proof(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replacement = lambda *_: pytest.fail(
        "非法 schema 不应伪装成可准入 FrameBundle"
    )
    monkeypatch.setattr(admission_artifact_module, "admit_bundle", replacement)
    result = route_bundle(
        SimpleNamespace(
            experiment_id="legacy",
            truth_group_id="legacy-group",
            dataset_role="TRAIN",
        ),
        "signal-judge",
        "TRAIN",
        manifest_context=_context(),
    )

    _assert_rejected_without_proof(result)
    assert len(result.rejected) == 1
    assert result.reason_codes == (AdmissionReason.SCHEMA_MISMATCH.value,)
    assert result.admission_report is None
    assert result.admission_report_sha256 is None


def test_admission_report_hash_is_stable_and_identity_sensitive() -> None:
    train = admit_bundle(_bundle(), AdmissionPurpose.TRAIN)
    same = admit_bundle(_bundle(), AdmissionPurpose.TRAIN)
    changed_bundle = _replace_frame(
        _bundle(),
        StageId.S2,
        capture_id="capture-s2-other",
    )
    changed = admit_bundle(changed_bundle, AdmissionPurpose.TRAIN)

    assert admission_report_sha256(train) == admission_report_sha256(same)
    assert admission_report_sha256(train) != admission_report_sha256(changed)
