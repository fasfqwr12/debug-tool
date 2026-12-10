"""STP1 合成 Profile 的永久来源污点与发布阻断契约。"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from core.tof_platform.frame_contract import StageConfigRecord, StageId
from core.tof_platform.profile_contract import (
    REQUIRED_GATE_SCOPES,
    ContractVersions,
    DatasetSeparationEvidence,
    EvidenceIdentity,
    EvidenceRole,
    EvidenceScope,
    GateEvidence,
    GateStatus,
    ProductMode,
    ProfileContent,
    ProfileContractError,
    ProfilePackage,
    ProfileProvenanceScope,
    ProfileReleasePolicy,
    ReleaseEligibilityError,
    ReleaseGate,
    StageProfileConfig,
)


PUBLIC_C_SHA256 = "A" * 64
ROLLBACK_SHA256 = "B" * 64


def _sha(index: int) -> str:
    return f"{index:064X}"


def _stage_config(stage: StageId) -> StageConfigRecord:
    return StageConfigRecord(
        stage_id=stage,
        stage_config_hash=_sha(100 + int(stage)),
        profile_version=7,
        tuning_mode="FREQUENCY",
        frequency_low_hz=60_000_000,
        frequency_high_hz=80_000_000,
        frequency_set_hz=70_000_000,
        frequency_set_control_code=300 + int(stage),
        ld_setpoint_mv=10_000 + int(stage) * 5_000,
        apd_setpoint_mv=120_000 + int(stage) * 5_000,
        tx_pulse_width_code=10 + int(stage),
        accumulation_budget=10 + int(stage),
        wave_sample_count=16,
        sample_window_start_bins=25,
        physical_bin_offset_q16=int(stage) << 16,
        delay_q16_bins=int(stage) << 15,
        sample_period_ps=500,
    )


def _profile(
    *,
    provenance_scope: ProfileProvenanceScope = ProfileProvenanceScope.REAL,
    release_policy: ProfileReleasePolicy = ProfileReleasePolicy.EVIDENCE_GATED,
) -> ProfileContent:
    return ProfileContent(
        versions=ContractVersions(),
        profile_version=7,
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
        provenance_scope=provenance_scope,
        release_policy=release_policy,
    )


def _evidence(profile: ProfileContent, role: EvidenceRole) -> EvidenceIdentity:
    training = role is EvidenceRole.TRAINING
    return EvidenceIdentity(
        role=role,
        scope=EvidenceScope.T1 if training else EvidenceScope.V1,
        status=GateStatus.PASS,
        evidence_id="training" if training else "validation",
        subject_profile_sha256=profile.content_sha256,
        dataset_manifest_sha256=_sha(201 if training else 202),
        admission_report_sha256=_sha(203 if training else 204),
        run_manifest_sha256=_sha(205 if training else 206),
        result_sha256=_sha(207 if training else 208),
        public_c_sha256=PUBLIC_C_SHA256,
        versions=profile.versions,
        experiment_ids=("training-experiment" if training else "validation-experiment",),
    )


def _fully_evidenced_package(profile: ProfileContent) -> ProfilePackage:
    training = _evidence(profile, EvidenceRole.TRAINING)
    validation = _evidence(profile, EvidenceRole.VALIDATION)
    return ProfilePackage(
        profile=profile,
        public_c_sha256=PUBLIC_C_SHA256,
        training_evidence=training,
        validation_evidence=validation,
        separation_evidence=DatasetSeparationEvidence(
            status=GateStatus.PASS,
            training_manifest_sha256=training.dataset_manifest_sha256,
            validation_manifest_sha256=validation.dataset_manifest_sha256,
            disjointness_report_sha256=_sha(209),
            overlap_count=0,
        ),
        gates=tuple(
            GateEvidence(
                gate=gate,
                status=GateStatus.PASS,
                scope=REQUIRED_GATE_SCOPES[gate],
                evidence_sha256=_sha(300 + index),
                subject_profile_sha256=profile.content_sha256,
                public_c_sha256=PUBLIC_C_SHA256,
                versions=profile.versions,
            )
            for index, gate in enumerate(ReleaseGate)
        ),
        rollback_profile_sha256=ROLLBACK_SHA256,
    )


def test_default_real_profile_keeps_existing_evidence_gated_release_behavior() -> None:
    profile = _profile()
    package = _fully_evidenced_package(profile)
    profile_manifest = json.loads(profile.canonical_bytes())
    package_manifest = json.loads(package.canonical_bytes())

    assert profile.provenance_scope is ProfileProvenanceScope.REAL
    assert profile.release_policy is ProfileReleasePolicy.EVIDENCE_GATED
    assert set(profile_manifest) == {
        "versions",
        "profile_version",
        "product_mode",
        "capability_mask",
        "stage_configs",
        "models",
        "global_blocks",
    }
    assert profile_manifest["global_blocks"] == []
    assert package_manifest["profile"]["global_blocks"] == []
    assert package.release_blockers == ()
    assert package.release_eligible is True


def test_synthetic_profile_requires_permanent_never_policy() -> None:
    with pytest.raises(
        ProfileContractError,
        match="SYNTHETIC Profile 的 release_policy 必须为 NEVER",
    ):
        _profile(provenance_scope=ProfileProvenanceScope.SYNTHETIC)


def test_synthetic_taint_survives_copy_and_repackaging_with_all_gates_passed() -> None:
    real_profile = _profile()
    synthetic_profile = _profile(
        provenance_scope=ProfileProvenanceScope.SYNTHETIC,
        release_policy=ProfileReleasePolicy.NEVER,
    )
    copied_profile = replace(synthetic_profile)
    profile_manifest = json.loads(synthetic_profile.canonical_bytes())

    assert synthetic_profile.content_sha256 != real_profile.content_sha256
    assert synthetic_profile.content_crc32 != real_profile.content_crc32
    assert copied_profile.content_sha256 == synthetic_profile.content_sha256
    assert copied_profile.canonical_bytes() == synthetic_profile.canonical_bytes()
    assert len(profile_manifest["global_blocks"]) == 1
    assert profile_manifest["global_blocks"][0]["payload"] == {
        "provenance_scope": "SYNTHETIC",
        "release_policy": "NEVER",
    }

    package = _fully_evidenced_package(synthetic_profile)
    repackaged = replace(
        package,
        validation_evidence=replace(
            package.validation_evidence,
            result_sha256=_sha(650),
        ),
    )

    assert package.provenance_scope is ProfileProvenanceScope.SYNTHETIC
    assert package.release_policy is ProfileReleasePolicy.NEVER
    package_manifest = json.loads(package.canonical_bytes())
    assert package_manifest["profile"]["global_blocks"][0]["payload"] == {
        "provenance_scope": "SYNTHETIC",
        "release_policy": "NEVER",
    }
    assert package.release_blockers == (
        "PROVENANCE_SCOPE_SYNTHETIC",
        "RELEASE_POLICY_NEVER",
    )
    assert package.release_eligible is False
    assert repackaged.canonical_sha256 != package.canonical_sha256
    assert repackaged.release_blockers == package.release_blockers
    assert repackaged.release_eligible is False
    with pytest.raises(ReleaseEligibilityError, match="RELEASE_POLICY_NEVER"):
        repackaged.assert_release_eligible()
