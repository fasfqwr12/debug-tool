from __future__ import annotations

import hashlib
import json
import zlib
from dataclasses import FrozenInstanceError, replace

import pytest

import core.tof_platform.admission_artifact as admission_artifact_module
from core.tof_platform.admission_artifact import (
    COORDINATE_CONTRACT,
    WAVE_SAMPLE_ENCODING,
    AdmissionArtifact,
    AdmissionArtifactError,
    admit_and_build_admission_artifact,
    build_admission_artifact,
)
from core.tof_platform.data_admission import (
    AdmissionPurpose,
    AdmissionReason,
    DataGrade,
    admit_bundle,
)
from core.tof_platform.data_router import route_bundle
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


PROFILE_VERSION = 7
HARDWARE_PARAM_SET_ID = hashlib.sha256(b"hardware-param-set").hexdigest().upper()


def _sha(label: object) -> str:
    return hashlib.sha256(str(label).encode("utf-8")).hexdigest().upper()


def _wave_bytes(values: tuple[int, ...]) -> bytes:
    return b"".join(value.to_bytes(2, "big", signed=False) for value in values)


def _version(*, marker: str = "base") -> VersionChain:
    return VersionChain(
        device_model="i2-test",
        mcu_uid="mcu-001",
        hardware_version="hw-2",
        mcu_firmware_version=f"mcu-fw-{marker}",
        fpga_version="fpga-3",
        protocol_version="protocol-4",
        host_version="host-5",
        public_c_version="public-c-6",
        build_hash=_sha(f"build-{marker}"),
    )


def _stage_config(
    stage: StageId,
    *,
    profile_version: int = PROFILE_VERSION,
    coordinate_delta_q16: int = 0,
) -> StageConfigRecord:
    stage_number = int(stage)
    return StageConfigRecord(
        stage_id=stage,
        stage_config_hash=_sha(
            f"stage-{stage_number}-v{profile_version}-coord{coordinate_delta_q16}"
        ),
        profile_version=profile_version,
        tuning_mode="FREQUENCY",
        frequency_low_hz=90_000_000 + stage_number * 1_000_000,
        frequency_high_hz=110_000_000 + stage_number * 1_000_000,
        frequency_set_hz=100_000_000 + stage_number * 1_000_000,
        frequency_set_control_code=100 + stage_number,
        ld_setpoint_mv=9_000 + stage_number * 100,
        apd_setpoint_mv=1_500 + stage_number * 10,
        tx_pulse_width_code=8 + stage_number,
        accumulation_budget=16 + stage_number,
        wave_sample_count=4,
        sample_window_start_bins=20 + stage_number,
        physical_bin_offset_q16=65_536 + coordinate_delta_q16,
        delay_q16_bins=stage_number * 65_536,
        sample_period_ps=500,
    )


def _profile(
    *,
    profile_version: int = PROFILE_VERSION,
    content_marker: int = 1,
    coordinate_delta_q16: int = 0,
) -> ProfileContent:
    stages = tuple(
        StageProfileConfig(
            stage_config=_stage_config(
                stage,
                profile_version=profile_version,
                coordinate_delta_q16=(
                    coordinate_delta_q16 if stage is StageId.S1 else 0
                ),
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
                section_id="artifact-test-global",
                schema_version=1,
                payload={"content_marker": content_marker},
            ),
        ),
    )


def _profile_configs(profile: ProfileContent) -> tuple[StageConfigRecord, ...]:
    return tuple(stage.stage_config for stage in profile.stage_configs)


def _bundle(
    profile: ProfileContent,
    *,
    role: DatasetRole = DatasetRole.TRAIN,
    source_kind: SourceKind = SourceKind.SLIPWAY_LIVE,
    version: VersionChain | None = None,
    semantics: WaveformSemantics = WaveformSemantics.RAW_SUM,
    frame_configs: tuple[StageConfigRecord, ...] | None = None,
    declared_profile_hash: str | None = None,
    wave_delta: int = 0,
    capture_suffix: str = "",
) -> FrameBundleRecord:
    actual_version = version or _version()
    configs = frame_configs or _profile_configs(profile)
    profile_hash = declared_profile_hash or profile.content_sha256
    slots: list[StageSlot] = []
    for stage, config in zip(StageId, configs, strict=True):
        stage_number = int(stage)
        samples = tuple(
            100 * (stage_number + 1) + index + wave_delta
            for index in range(config.wave_sample_count)
        )
        raw = _wave_bytes(samples)
        frame = FrameEnvelopeRecord(
            schema_version=FRAME_SCHEMA_VERSION,
            experiment_id="experiment-001",
            recipe_id="recipe-001",
            truth_group_id="truth-group-001",
            capture_id=f"capture-s{stage_number}{capture_suffix}",
            capture_sequence=stage_number + 11,
            repeat_id="repeat-003",
            dataset_role=role,
            source_kind=source_kind,
            hardware_param_set_id=HARDWARE_PARAM_SET_ID,
            profile_hash=profile_hash,
            version=actual_version,
            stage_config=config,
            forced_stage=True,
            range_mode="AUTO",
            target_mode="B",
            environment_mode="NORMAL",
            waveform_semantics=semantics,
            metadata_prefix_layout=MetadataPrefixLayout.NONE,
            actual_accumulation=8 + stage_number,
            actual_frequency_hz=config.frequency_set_hz,
            actual_frequency_control_code=config.frequency_set_control_code,
            wave_u16=samples,
            wave_crc32=zlib.crc32(raw) & 0xFFFFFFFF,
            acquisition_complete=True,
            truth_mm=1_250,
            reflectance_percent=10.0,
            temperature_millic=25_000,
            labels={"scene": "SINGLE_TARGET", "stage": f"S{stage_number}"},
        )
        slots.append(
            StageSlot(
                stage_id=stage,
                status=SlotStatus.CAPTURED,
                frame=frame,
            )
        )
    return FrameBundleRecord(
        schema_version=FRAME_SCHEMA_VERSION,
        experiment_id="experiment-001",
        truth_group_id="truth-group-001",
        repeat_id="repeat-003",
        dataset_role=role,
        hardware_param_set_id=HARDWARE_PARAM_SET_ID,
        profile_hash=profile_hash,
        bundle_status=BundleStatus.COMMITTED,
        slots=tuple(slots),
    )


def _artifact(
    profile: ProfileContent,
    bundle: FrameBundleRecord,
    purpose: AdmissionPurpose = AdmissionPurpose.TRAIN,
) -> AdmissionArtifact:
    return build_admission_artifact(bundle, purpose, profile)


def test_single_admission_factory_issues_once_and_revalidates_only_at_replay_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _profile()
    bundle = _bundle(profile)
    calls: list[tuple[FrameBundleRecord, AdmissionPurpose]] = []

    def counted(actual_bundle: FrameBundleRecord, purpose: AdmissionPurpose):
        calls.append((actual_bundle, purpose))
        return admit_bundle(actual_bundle, purpose)

    monkeypatch.setattr(admission_artifact_module, "admit_bundle", counted)
    report, artifact = admit_and_build_admission_artifact(
        bundle, AdmissionPurpose.TRAIN, profile
    )

    assert report.accepted is True
    assert artifact is not None
    assert len(calls) == 1
    artifact.assert_content_integrity()
    assert len(calls) == 1

    artifact.assert_integrity()
    assert len(calls) == 2


def test_single_admission_factory_never_signs_rejected_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _profile()
    bundle = _bundle(profile)
    calls = 0

    def counted(actual_bundle: FrameBundleRecord, purpose: AdmissionPurpose):
        nonlocal calls
        calls += 1
        return admit_bundle(actual_bundle, purpose)

    monkeypatch.setattr(admission_artifact_module, "admit_bundle", counted)
    report, artifact = admit_and_build_admission_artifact(
        bundle, AdmissionPurpose.VALIDATE, profile
    )

    assert calls == 1
    assert report.accepted is False
    assert artifact is None


def test_public_builder_admits_once_and_direct_construction_is_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _profile()
    bundle = _bundle(profile)
    calls = 0

    def counted(actual_bundle: FrameBundleRecord, purpose: AdmissionPurpose):
        nonlocal calls
        calls += 1
        return admit_bundle(actual_bundle, purpose)

    monkeypatch.setattr(admission_artifact_module, "admit_bundle", counted)
    artifact = build_admission_artifact(
        bundle, AdmissionPurpose.TRAIN, profile
    )

    assert artifact.accepted is True
    assert calls == 1
    with pytest.raises(AdmissionArtifactError, match="DIRECT_CONSTRUCTION_FORBIDDEN"):
        AdmissionArtifact()


def test_no_importable_token_or_lightweight_receipt_can_forge_artifact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _profile()
    bundle = _bundle(profile)
    calls = 0

    class LightweightReceipt:
        accepted = True
        grade = DataGrade.T1
        profile_hash = profile.content_sha256

    assert not {
        name
        for name in vars(admission_artifact_module)
        if "receipt" in name.lower() or "token" in name.lower()
    }

    def counted(actual_bundle: FrameBundleRecord, purpose: AdmissionPurpose):
        nonlocal calls
        calls += 1
        return admit_bundle(actual_bundle, purpose)

    monkeypatch.setattr(admission_artifact_module, "admit_bundle", counted)
    fake_receipt = LightweightReceipt()
    with pytest.raises(AdmissionArtifactError, match="PROFILE_TYPE_MISMATCH"):
        build_admission_artifact(
            bundle, AdmissionPurpose.TRAIN, fake_receipt  # type: ignore[arg-type]
        )
    with pytest.raises(AdmissionArtifactError, match="PROFILE_TYPE_MISMATCH"):
        admit_and_build_admission_artifact(
            bundle, AdmissionPurpose.TRAIN, fake_receipt  # type: ignore[arg-type]
        )
    with pytest.raises(AdmissionArtifactError, match="DIRECT_CONSTRUCTION_FORBIDDEN"):
        AdmissionArtifact(receipt=fake_receipt)

    assert calls == 0


def test_canonical_identity_is_deterministic_and_binds_complete_real_content() -> None:
    first_profile = _profile()
    first_bundle = _bundle(first_profile)
    first = _artifact(first_profile, first_bundle)

    second_profile = _profile()
    second = _artifact(second_profile, _bundle(second_profile))

    assert first.canonical_bytes() == second.canonical_bytes()
    assert first.canonical_json() == second.canonical_json()
    assert first.sha256 == second.sha256
    assert first.crc32 == second.crc32
    assert first.size_bytes == second.size_bytes
    assert first.sha256 == hashlib.sha256(first.canonical_bytes()).hexdigest().upper()
    assert first.crc32 == zlib.crc32(first.canonical_bytes()) & 0xFFFFFFFF
    assert first.size_bytes == len(first.canonical_bytes())
    first.verify_identity(first.sha256, first.crc32, first.size_bytes)

    assert first.purpose is AdmissionPurpose.TRAIN
    assert first.accepted is True
    assert first.grade is DataGrade.T1
    assert first.evidence_scope == "ADMISSION_BOUND_REPLAY"
    assert first.capture_ids == ("capture-s0", "capture-s1", "capture-s2")
    assert first.hardware_param_set_id == HARDWARE_PARAM_SET_ID
    assert first.profile_hash == first_profile.content_sha256
    assert first.profile_version == first_profile.profile_version
    assert first.version_chain == _version()
    assert all(frame.version == _version() for frame in first.frames)

    manifest = json.loads(first.canonical_json())
    assert manifest["acquisition_profile"]["content"] == json.loads(
        first_profile.canonical_bytes().decode("utf-8")
    )
    assert manifest["slots"][1]["frame"]["capture_sequence"] == 12
    assert manifest["slots"][1]["frame"]["repeat_id"] == "repeat-003"
    assert manifest["slots"][1]["frame"]["source_kind"] == "SLIPWAY_LIVE"
    assert manifest["slots"][1]["frame"]["stage_config"] == {
        key: value
        for key, value in manifest["acquisition_profile"]["content"]
        ["stage_configs"][1]["stage_config"].items()
    }
    waveform = manifest["slots"][1]["frame"]["waveform_contract"]
    assert waveform["sample_encoding"] == WAVE_SAMPLE_ENCODING
    assert waveform["semantics"] == WaveformSemantics.RAW_SUM.value
    assert waveform["sha256"] == hashlib.sha256(
        _wave_bytes(first.frames[1].wave_u16)
    ).hexdigest().upper()
    coordinates = manifest["slots"][1]["frame"]["coordinate_contract"]
    assert coordinates["contract_id"] == COORDINATE_CONTRACT
    assert coordinates["physical_bin_offset_q16"] == 65_536

    with pytest.raises(FrozenInstanceError):
        first.accepted = False  # type: ignore[misc]
    with pytest.raises(TypeError):
        first.report_identity["profile_hash"] = _sha("forged")  # type: ignore[index]


@pytest.mark.parametrize(
    "variation",
    (
        "profile-content",
        "profile-version",
        "stage-config",
        "version-chain",
        "waveform-semantics",
        "waveform-content",
    ),
)
def test_each_bound_fact_changes_the_content_address(variation: str) -> None:
    baseline_profile = _profile()
    baseline = _artifact(baseline_profile, _bundle(baseline_profile))

    if variation == "profile-content":
        changed_profile = _profile(content_marker=2)
        changed_bundle = _bundle(changed_profile)
    elif variation == "profile-version":
        changed_profile = _profile(profile_version=PROFILE_VERSION + 1)
        changed_bundle = _bundle(changed_profile)
    elif variation == "stage-config":
        changed_profile = _profile(coordinate_delta_q16=65_536)
        changed_bundle = _bundle(changed_profile)
    elif variation == "version-chain":
        changed_profile = baseline_profile
        changed_bundle = _bundle(changed_profile, version=_version(marker="next"))
    elif variation == "waveform-semantics":
        changed_profile = baseline_profile
        changed_bundle = _bundle(
            changed_profile, semantics=WaveformSemantics.PER_SHOT_AVERAGE
        )
    else:
        changed_profile = baseline_profile
        changed_bundle = _bundle(changed_profile, wave_delta=1)

    changed = _artifact(changed_profile, changed_bundle)

    assert changed.canonical_bytes() != baseline.canonical_bytes()
    assert changed.sha256 != baseline.sha256
    assert changed.crc32 != baseline.crc32


def test_artifact_is_a_deep_frozen_snapshot_of_source_objects() -> None:
    profile = _profile()
    bundle = _bundle(profile)
    artifact = _artifact(profile, bundle)
    original_identity = (artifact.sha256, artifact.crc32, artifact.size_bytes)
    source_frame = bundle.slots[0].frame
    assert source_frame is not None

    object.__setattr__(source_frame, "wave_u16", (9, 9, 9, 9))
    object.__setattr__(source_frame.version, "host_version", "mutated-source")

    artifact.assert_integrity()
    assert (artifact.sha256, artifact.crc32, artifact.size_bytes) == original_identity
    assert artifact.frames[0].wave_u16 != source_frame.wave_u16
    assert artifact.frames[0].version.host_version == "host-5"


@pytest.mark.parametrize(
    "tamper_target",
    ("wave", "version", "profile", "digest"),
)
def test_assert_integrity_detects_nested_and_top_level_tampering(
    tamper_target: str,
) -> None:
    profile = _profile()
    artifact = _artifact(profile, _bundle(profile))

    if tamper_target == "wave":
        object.__setattr__(artifact.frames[0], "wave_u16", (1, 2, 3, 5))
    elif tamper_target == "version":
        object.__setattr__(artifact.frames[0].version, "host_version", "tampered")
    elif tamper_target == "profile":
        object.__setattr__(
            artifact.acquisition_profile, "content_sha256", _sha("tampered-profile")
        )
    else:
        object.__setattr__(artifact, "canonical_sha256", _sha("tampered-artifact"))

    with pytest.raises(AdmissionArtifactError, match="INTEGRITY|INVALID|身份"):
        artifact.assert_integrity()


@pytest.mark.parametrize(
    ("field_name", "expected_error"),
    (
        ("sha256", "SHA256_MISMATCH"),
        ("crc32", "CRC32_MISMATCH"),
        ("size", "SIZE_MISMATCH"),
    ),
)
def test_verify_identity_rejects_each_external_identity_mismatch(
    field_name: str,
    expected_error: str,
) -> None:
    profile = _profile()
    artifact = _artifact(profile, _bundle(profile))
    sha256 = artifact.sha256
    crc32 = artifact.crc32
    size = artifact.size_bytes
    if field_name == "sha256":
        sha256 = _sha("wrong-artifact")
    elif field_name == "crc32":
        crc32 ^= 1
    else:
        size += 1

    with pytest.raises(AdmissionArtifactError, match=expected_error):
        artifact.verify_identity(sha256, crc32, size)


def test_caller_pre_admitted_report_cannot_trigger_internal_readmission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _profile()
    bundle = _bundle(profile)
    calls = 0

    def counted(actual_bundle: FrameBundleRecord, purpose: AdmissionPurpose):
        nonlocal calls
        calls += 1
        return admit_bundle(actual_bundle, purpose)

    monkeypatch.setattr(admission_artifact_module, "admit_bundle", counted)
    train_report = admission_artifact_module.admit_bundle(
        bundle, AdmissionPurpose.TRAIN
    )
    assert calls == 1

    with pytest.raises(AdmissionArtifactError, match="ADMISSION_REJECTED"):
        build_admission_artifact(bundle, AdmissionPurpose.VALIDATE, profile)
    assert calls == 2

    with pytest.raises(AdmissionArtifactError, match="PROFILE_TYPE_MISMATCH"):
        build_admission_artifact(
            bundle, AdmissionPurpose.TRAIN, train_report  # type: ignore[arg-type]
        )
    with pytest.raises(AdmissionArtifactError, match="PROFILE_TYPE_MISMATCH"):
        admit_and_build_admission_artifact(
            bundle, AdmissionPurpose.TRAIN, train_report  # type: ignore[arg-type]
        )
    assert calls == 2

    # 旧接口允许调用方带入 AdmissionReport；现在额外位置参数必须直接拒绝。
    with pytest.raises(TypeError):
        build_admission_artifact(
            bundle, AdmissionPurpose.TRAIN, train_report, profile
        )  # type: ignore[call-arg]
    assert calls == 2


def test_data_router_admits_once_and_replay_boundary_revalidates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _profile()
    bundle = _bundle(profile)
    calls: list[AdmissionPurpose] = []

    def counted(actual_bundle: FrameBundleRecord, purpose: AdmissionPurpose):
        calls.append(purpose)
        return admit_bundle(actual_bundle, purpose)

    monkeypatch.setattr(admission_artifact_module, "admit_bundle", counted)
    result = route_bundle(
        bundle,
        {"item_id": "artifact-admission", "target_role": "TRAIN"},
        acquisition_profile=profile,
    )

    assert calls == [AdmissionPurpose.TRAIN]
    assert result.admission_report is not None
    assert result.admission_report.accepted is True
    assert result.admission_artifact is not None
    result.assert_integrity()
    assert calls == [AdmissionPurpose.TRAIN]

    result.admission_artifact.assert_integrity()
    assert calls == [AdmissionPurpose.TRAIN, AdmissionPurpose.TRAIN]


def test_authoritative_profile_hash_and_content_must_match_acquisition() -> None:
    acquired_profile = _profile(content_marker=1)
    bundle = _bundle(acquired_profile)
    other_profile = _profile(content_marker=2)

    with pytest.raises(AdmissionArtifactError, match="PROFILE_HASH_MISMATCH"):
        build_admission_artifact(bundle, AdmissionPurpose.TRAIN, other_profile)


def test_authoritative_profile_rejects_stage_config_and_version_drift() -> None:
    baseline_profile = _profile()
    changed_stage_profile = _profile(coordinate_delta_q16=65_536)
    stage_drift_bundle = _bundle(
        changed_stage_profile,
        frame_configs=_profile_configs(baseline_profile),
    )
    stage_drift_report = admit_bundle(stage_drift_bundle, AdmissionPurpose.TRAIN)
    assert stage_drift_report.accepted is True

    with pytest.raises(AdmissionArtifactError, match="STAGE_CONFIG_MISMATCH"):
        build_admission_artifact(
            stage_drift_bundle,
            AdmissionPurpose.TRAIN,
            changed_stage_profile,
        )

    changed_version_profile = _profile(profile_version=PROFILE_VERSION + 1)
    profile_version_drift_bundle = _bundle(
        changed_version_profile,
        frame_configs=_profile_configs(baseline_profile),
    )
    profile_version_drift_report = admit_bundle(
        profile_version_drift_bundle, AdmissionPurpose.TRAIN
    )
    assert profile_version_drift_report.accepted is True

    with pytest.raises(AdmissionArtifactError, match="PROFILE_VERSION_MISMATCH"):
        build_admission_artifact(
            profile_version_drift_bundle,
            AdmissionPurpose.TRAIN,
            changed_version_profile,
        )


def test_random_well_formed_sha_cannot_impersonate_authoritative_profile() -> None:
    profile = _profile()
    random_sha = _sha("caller-supplied-random-profile-identity")
    assert random_sha != profile.content_sha256
    forged_bundle = _bundle(profile, declared_profile_hash=random_sha)
    forged_report = admit_bundle(forged_bundle, AdmissionPurpose.TRAIN)
    assert forged_report.accepted is True

    with pytest.raises(AdmissionArtifactError, match="PROFILE_HASH_MISMATCH"):
        build_admission_artifact(
            forged_bundle,
            AdmissionPurpose.TRAIN,
            profile,
        )
    with pytest.raises(AdmissionArtifactError, match="PROFILE_TYPE_MISMATCH"):
        build_admission_artifact(
            forged_bundle,
            AdmissionPurpose.TRAIN,
            random_sha,  # type: ignore[arg-type]
        )


def test_rejected_path_returns_report_but_never_allocates_artifact() -> None:
    profile = _profile()
    train_bundle = _bundle(profile)
    report, artifact = admit_and_build_admission_artifact(
        train_bundle, AdmissionPurpose.VALIDATE, profile
    )
    assert report.accepted is False
    assert len(report.issues) > 1
    assert report.grade is DataGrade.REJECTED
    assert artifact is None
    with pytest.raises(AdmissionArtifactError, match="ADMISSION_REJECTED"):
        build_admission_artifact(
            train_bundle, AdmissionPurpose.VALIDATE, profile
        )


def test_synthetic_artifact_is_permanently_control_and_interface_only() -> None:
    profile = _profile()
    synthetic_bundle = _bundle(
        profile,
        role=DatasetRole.SYNTHETIC,
        source_kind=SourceKind.SYNTHETIC,
    )
    artifact = build_admission_artifact(
        synthetic_bundle,
        AdmissionPurpose.SYNTHETIC_CONTROL,
        profile,
    )

    assert artifact.accepted is True
    assert artifact.grade is DataGrade.SYNTHETIC
    assert artifact.evidence_scope == "CONTROL_AND_INTERFACE_ONLY"
    artifact.assert_integrity()

    train_report, rejected = admit_and_build_admission_artifact(
        synthetic_bundle, AdmissionPurpose.TRAIN, profile
    )
    assert rejected is None
    assert train_report.accepted is False
    assert train_report.grade is DataGrade.REJECTED
    assert train_report.evidence_scope == "CONTROL_AND_INTERFACE_ONLY"
    assert AdmissionReason.SYNTHETIC_PERFORMANCE_FORBIDDEN in {
        issue.reason for issue in train_report.issues
    }
    with pytest.raises(AdmissionArtifactError, match="ADMISSION_REJECTED"):
        build_admission_artifact(
            synthetic_bundle,
            AdmissionPurpose.TRAIN,
            profile,
        )
