from __future__ import annotations

import hashlib
import zlib
from dataclasses import replace

import pytest

import core.tof_platform.abi12 as abi12_module
from core.tof_platform.admission_bridge import (
    AdmissionBridgeError,
    build_replay_admission,
    reverify_replay_admission,
)
from core.tof_platform.data_admission import AdmissionPurpose, admit_bundle
from core.tof_platform.data_router import ManifestRouteContext, route_bundle
from core.tof_platform.dataset_manifest import LEGACY_MANIFEST_V1_UNTRUSTED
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
from core.tof_platform.replay_service import (
    REPLAY_PROOF_SCHEMA_VERSION,
    ReplayAdmission,
    TofReplayService,
)


PROFILE_VERSION = 17
HARDWARE_HASH = hashlib.sha256(b"bridge-hardware").hexdigest().upper()
BUILD_HASH = hashlib.sha256(b"bridge-build").hexdigest().upper()
CAPTURE_SEQUENCES = (101, 4097, 65539)


def _sha(value: object) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest().upper()


def _wave_crc32(wave: tuple[int, ...]) -> int:
    raw = b"".join(value.to_bytes(2, "big") for value in wave)
    return zlib.crc32(raw) & 0xFFFFFFFF


def _version() -> VersionChain:
    return VersionChain(
        device_model="i2-test",
        mcu_uid="mcu-001",
        hardware_version="hw-1",
        mcu_firmware_version="mcu-1",
        fpga_version="fpga-1",
        protocol_version="protocol-1",
        host_version="host-1",
        public_c_version="public-c-abi12",
        build_hash=BUILD_HASH,
    )


def _stage_config(stage: StageId, *, profile_version: int = PROFILE_VERSION) -> StageConfigRecord:
    stage_number = int(stage)
    return StageConfigRecord(
        stage_id=stage,
        stage_config_hash=_sha(f"bridge-stage-{stage_number}-v{profile_version}"),
        profile_version=profile_version,
        tuning_mode="FREQUENCY",
        frequency_low_hz=90_000_000,
        frequency_high_hz=110_000_000,
        frequency_set_hz=100_000_000 + stage_number,
        frequency_set_control_code=100 + stage_number,
        ld_setpoint_mv=1_200,
        apd_setpoint_mv=1_800,
        tx_pulse_width_code=8,
        accumulation_budget=32,
        wave_sample_count=4,
        sample_window_start_bins=stage_number,
        physical_bin_offset_q16=stage_number << 16,
        delay_q16_bins=stage_number << 15,
        sample_period_ps=500,
    )


def _profile(*, content_marker: int = 1) -> ProfileContent:
    return ProfileContent(
        versions=ContractVersions(),
        profile_version=PROFILE_VERSION,
        product_mode=ProductMode.FREQUENCY_TUNED,
        capability_mask=0x21,
        stage_configs=tuple(
            StageProfileConfig(
                stage_config=_stage_config(stage),
                enabled_feature_mask=0,
            )
            for stage in StageId
        ),
        models=(),
        global_blocks=(
            CanonicalBlock(
                section_id="bridge-test-global",
                schema_version=1,
                payload={"content_marker": content_marker},
            ),
        ),
    )


def _source_for_role(role: DatasetRole) -> SourceKind:
    return (
        SourceKind.SYNTHETIC
        if role is DatasetRole.SYNTHETIC
        else SourceKind.SLIPWAY_LIVE
    )


def _bundle(profile: ProfileContent, *, role: DatasetRole = DatasetRole.TRAIN) -> FrameBundleRecord:
    configs = tuple(stage.stage_config for stage in profile.stage_configs)
    slots: list[StageSlot] = []
    for stage, sequence, config in zip(
        StageId, CAPTURE_SEQUENCES, configs, strict=True
    ):
        wave = (int(stage) + 1, 100, 200, 300)
        frame = FrameEnvelopeRecord(
            schema_version=FRAME_SCHEMA_VERSION,
            experiment_id="experiment-1",
            recipe_id="recipe-v3",
            truth_group_id="truth-group-1",
            capture_id=f"capture-{stage.name.lower()}",
            capture_sequence=sequence,
            repeat_id="repeat-1",
            dataset_role=role,
            source_kind=_source_for_role(role),
            hardware_param_set_id=HARDWARE_HASH,
            profile_hash=profile.content_sha256,
            version=_version(),
            stage_config=config,
            forced_stage=True,
            range_mode="FORCED_STAGE",
            target_mode="FIRST",
            environment_mode="NORMAL",
            waveform_semantics=WaveformSemantics.RAW_SUM,
            metadata_prefix_layout=MetadataPrefixLayout.NONE,
            actual_accumulation=config.accumulation_budget,
            actual_frequency_hz=config.frequency_set_hz,
            actual_frequency_control_code=config.frequency_set_control_code,
            wave_u16=wave,
            wave_crc32=_wave_crc32(wave),
            acquisition_complete=True,
            truth_mm=100_000,
            reflectance_percent=10.0,
            temperature_millic=25_000,
            labels={"scene": "SINGLE_TARGET"},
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
        experiment_id="experiment-1",
        truth_group_id="truth-group-1",
        repeat_id="repeat-1",
        dataset_role=role,
        hardware_param_set_id=HARDWARE_HASH,
        profile_hash=profile.content_sha256,
        bundle_status=BundleStatus.COMMITTED,
        slots=tuple(slots),
    )


def _manifest_context(*, manifest_version: int = 2) -> ManifestRouteContext:
    return ManifestRouteContext(
        manifest_id=f"manifest-bridge-v{manifest_version}",
        manifest_version=manifest_version,
        recipe_version="recipe-v3",
        created_by="pytest",
        created_at="2026-07-28T12:00:00+08:00",
    )


def _proof_inputs(
    *,
    role: DatasetRole = DatasetRole.TRAIN,
    content_marker: int = 1,
    manifest_version: int = 2,
):
    profile = _profile(content_marker=content_marker)
    bundle = _bundle(profile, role=role)
    routed = route_bundle(
        bundle,
        "signal-judge",
        role.value,
        manifest_context=_manifest_context(manifest_version=manifest_version),
        acquisition_profile=profile,
    )
    assert routed.admission_artifact is not None
    assert routed.dataset_manifest is not None
    return (
        routed.admission_artifact,
        routed.dataset_manifest,
        profile,
        bundle,
    )


def test_builds_v2_replay_admission_and_freezes_both_proof_identities() -> None:
    artifact, manifest, profile, _ = _proof_inputs()

    replay = build_replay_admission(artifact, manifest)

    assert isinstance(replay, ReplayAdmission)
    assert replay.accepted is True
    assert replay.level == "T1"
    assert replay.reason_codes == ()
    assert replay.replay_proof_schema_version == REPLAY_PROOF_SCHEMA_VERSION == 2
    assert replay.evidence_scope == "ADMISSION_BOUND_REPLAY"
    assert replay.identity["truth_group_id"] == "truth-group-1"
    assert replay.identity["profile_hash"] == profile.content_sha256
    assert replay.identity["dataset_manifest_schema_version"] == 2
    assert replay.identity["dataset_manifest_version"] == 2
    assert replay.identity["stage_order"] == ("S0", "S1", "S2")
    assert dict(replay.identity["capture_id_by_stage"]) == {
        0: "capture-s0",
        1: "capture-s1",
        2: "capture-s2",
    }
    assert dict(replay.identity["capture_sequence"]) == {
        0: (101,),
        1: (4097,),
        2: (65539,),
    }
    assert replay.admission_artifact_identity["canonical_sha256"] == (
        artifact.canonical_sha256
    )
    assert replay.dataset_manifest_identity["canonical_sha256"] == (
        manifest.canonical_sha256
    )
    verified_artifact, verified_manifest = reverify_replay_admission(replay)
    assert verified_artifact == replay.admission_artifact_identity
    assert verified_manifest == replay.dataset_manifest_identity


def test_replay_and_nested_proof_identities_are_immutable() -> None:
    artifact, manifest, _, _ = _proof_inputs()
    replay = build_replay_admission(artifact, manifest)

    with pytest.raises(TypeError):
        replay.identity["profile_hash"] = "changed"  # type: ignore[index]
    with pytest.raises(TypeError):
        replay.identity["capture_id_by_stage"][0] = "changed"  # type: ignore[index]
    with pytest.raises(TypeError):
        replay.admission_artifact_identity["canonical_sha256"] = "changed"  # type: ignore[index]
    with pytest.raises(TypeError):
        replay.dataset_manifest_identity["canonical_sha256"] = "changed"  # type: ignore[index]


def test_synthetic_stays_control_and_interface_only_without_t1_v1_f1_mapping() -> None:
    artifact, manifest, _, _ = _proof_inputs(role=DatasetRole.SYNTHETIC)

    replay = build_replay_admission(artifact, manifest)

    assert replay.level == "SYNTHETIC"
    assert replay.evidence_scope == "CONTROL_AND_INTERFACE_ONLY"
    assert manifest.role is DatasetRole.SYNTHETIC
    assert replay.level not in {"T1", "V1", "F1"}


def test_old_report_and_bundle_production_input_is_not_compatible() -> None:
    _, _, _, bundle = _proof_inputs()
    report = admit_bundle(bundle, AdmissionPurpose.TRAIN)
    legacy_inputs: tuple[object, object] = (report, bundle)

    with pytest.raises(AdmissionBridgeError, match="ADMISSION_ARTIFACT_REQUIRED"):
        build_replay_admission(*legacy_inputs)  # type: ignore[arg-type]


@pytest.mark.parametrize("bare_side", ["artifact", "manifest"])
def test_bare_hash_is_rejected_instead_of_becoming_a_proof(bare_side: str) -> None:
    artifact, manifest, _, _ = _proof_inputs()

    with pytest.raises(
        AdmissionBridgeError,
        match=(
            "ADMISSION_ARTIFACT_REQUIRED"
            if bare_side == "artifact"
            else "DATASET_MANIFEST_REQUIRED"
        ),
    ):
        build_replay_admission(
            artifact.canonical_sha256 if bare_side == "artifact" else artifact,
            manifest.canonical_sha256 if bare_side == "manifest" else manifest,
        )  # type: ignore[arg-type]


@pytest.mark.parametrize("manifest_version", [1, 3])
def test_schema_v2_accepts_independent_positive_business_versions(
    manifest_version: int,
) -> None:
    artifact, manifest, _, _ = _proof_inputs(
        manifest_version=manifest_version
    )

    replay = build_replay_admission(artifact, manifest)

    assert manifest.schema_version == 2
    assert manifest.manifest_version == manifest_version
    assert replay.identity["dataset_manifest_schema_version"] == 2
    assert replay.identity["dataset_manifest_version"] == manifest_version


def test_persisted_schema_v1_mapping_is_explicitly_untrusted() -> None:
    artifact, manifest, _, _ = _proof_inputs()
    legacy = manifest.as_manifest()
    legacy["schema_version"] = 1
    for reference in legacy["captures"]:
        reference.pop("admission_artifact_sha256")
        reference.pop("admission_artifact_crc32")
        reference.pop("admission_artifact_size_bytes")

    with pytest.raises(
        AdmissionBridgeError, match=LEGACY_MANIFEST_V1_UNTRUSTED
    ):
        build_replay_admission(artifact, legacy)  # type: ignore[arg-type]


class _NeverCalledProductionBackend:
    """schema proof 失败时，任何真实后端入口都不应被触碰。"""

    def __init__(self) -> None:
        self.calls = 0
        self.identity = {"abi_version": 12, "dll_sha256": "A" * 64}

    def controller_reset(self, profile, options):  # pragma: no cover - 必须不可达
        self.calls += 1
        raise AssertionError("proof 复验失败后不应调用 DLL backend")


def test_schema_tampering_is_rejected_before_first_production_backend_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    artifact, manifest, _, _ = _proof_inputs(manifest_version=3)
    replay = build_replay_admission(artifact, manifest)
    object.__setattr__(manifest, "schema_version", 1)
    backend = _NeverCalledProductionBackend()
    monkeypatch.setattr(abi12_module, "Abi12Runtime", _NeverCalledProductionBackend)
    service = TofReplayService(backend)

    with pytest.raises(AdmissionBridgeError, match="PROOF_INTEGRITY_INVALID"):
        service.run(
            admission=replay,
            frame_source=object(),  # proof 门在读取帧源之前执行
            profile=object(),
        )  # type: ignore[arg-type]

    assert backend.calls == 0


def test_manifest_must_bind_current_artifact_sha_crc_and_size() -> None:
    artifact, manifest, _, _ = _proof_inputs(content_marker=1)
    other_artifact, _, _, _ = _proof_inputs(content_marker=2)
    mismatched_references = tuple(
        replace(
            reference,
            admission_artifact_sha256=other_artifact.canonical_sha256,
            admission_artifact_crc32=other_artifact.canonical_crc32,
            admission_artifact_size_bytes=other_artifact.canonical_size_bytes,
        )
        for reference in manifest.captures
    )
    mismatched_manifest = replace(manifest, captures=mismatched_references)

    with pytest.raises(AdmissionBridgeError, match="MANIFEST_ARTIFACT_MISMATCH"):
        build_replay_admission(artifact, mismatched_manifest)


@pytest.mark.parametrize("component", ["artifact", "manifest"])
def test_signed_component_replacement_is_rejected_on_reverification(
    component: str,
) -> None:
    artifact, manifest, _, _ = _proof_inputs(content_marker=1)
    other_artifact, other_manifest, _, _ = _proof_inputs(content_marker=2)
    replay = build_replay_admission(artifact, manifest)

    if component == "artifact":
        object.__setattr__(replay, "_admission_artifact", other_artifact)
    else:
        object.__setattr__(replay, "_dataset_manifest", other_manifest)

    with pytest.raises(
        AdmissionBridgeError,
        match=(
            "ADMISSION_ARTIFACT_REPLACED"
            if component == "artifact"
            else "DATASET_MANIFEST_REPLACED"
        ),
    ):
        reverify_replay_admission(replay)


@pytest.mark.parametrize("component", ["artifact", "manifest"])
def test_signed_content_tampering_is_rejected_on_reverification(component: str) -> None:
    artifact, manifest, _, _ = _proof_inputs()
    replay = build_replay_admission(artifact, manifest)

    if component == "artifact":
        object.__setattr__(artifact.frames[0], "wave_u16", (9, 9, 9, 9))
    else:
        object.__setattr__(manifest.captures[0], "source_sha256", "F" * 64)

    with pytest.raises(AdmissionBridgeError, match="PROOF_INTEGRITY_INVALID"):
        reverify_replay_admission(replay)
