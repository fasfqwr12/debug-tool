from __future__ import annotations

from dataclasses import FrozenInstanceError, replace

import pytest

from core.tof_platform.abi12 import (
    TOF_RANGING_ABI_VERSION,
    TOF_RANGING_FEATURE_SCHEMA_VERSION,
    TOF_RANGING_PROFILE_SCHEMA_VERSION,
    TOF_RANGING_TRACE_SCHEMA_VERSION,
)
from core.tof_platform.frame_contract import (
    FRAME_SCHEMA_VERSION,
    StageConfigRecord,
    StageId,
)
from core.tof_platform.profile_contract import (
    FEATURE_FREQUENCY_POSITION,
    FEATURE_SNR,
    FEATURE_STABILITY,
    FEATURE_STRENGTH,
    FEATURE_WIDTH_ENERGY,
    REQUIRED_GATE_SCOPES,
    CanonicalBlock,
    ContractVersions,
    DatasetSeparationEvidence,
    EvidenceIdentity,
    EvidenceRole,
    EvidenceScope,
    GateEvidence,
    GateEvidenceScope,
    GateStatus,
    ModelBinding,
    ModelRoute,
    ProductMode,
    ProfileContent,
    ProfileContractError,
    ProfilePackage,
    ReleaseEligibilityError,
    ReleaseGate,
    SignalClass,
    StageProfileConfig,
)


PUBLIC_C_SHA256 = "A" * 64
ROLLBACK_SHA256 = "B" * 64
BASE_FEATURES = (
    FEATURE_STRENGTH
    | FEATURE_SNR
    | FEATURE_WIDTH_ENERGY
    | FEATURE_STABILITY
)


def _sha(index: int) -> str:
    return f"{index:064X}"


def _stage_config(stage: StageId, mode: ProductMode) -> StageConfigRecord:
    frequency_mode = mode is ProductMode.FREQUENCY_TUNED
    return StageConfigRecord(
        stage_id=stage,
        stage_config_hash=_sha(100 + int(stage)),
        profile_version=7,
        tuning_mode="FREQUENCY" if frequency_mode else "VOLTAGE",
        frequency_low_hz=60_000_000 if frequency_mode else None,
        frequency_high_hz=80_000_000 if frequency_mode else None,
        frequency_set_hz=70_000_000 if frequency_mode else None,
        frequency_set_control_code=300 + int(stage) if frequency_mode else None,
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


def _stage(stage: StageId, mode: ProductMode) -> StageProfileConfig:
    feature_mask = BASE_FEATURES
    if mode is ProductMode.FREQUENCY_TUNED:
        feature_mask |= FEATURE_FREQUENCY_POSITION
    return StageProfileConfig(
        stage_config=_stage_config(stage, mode),
        enabled_feature_mask=feature_mask,
        parameter_blocks=(
            CanonicalBlock(
                section_id="STAGE_POLICY",
                schema_version=1,
                payload={"stage_id": int(stage), "accept_threshold_q16": 65_536},
            ),
        ),
    )


def _model(
    stage: StageId,
    mode: ProductMode,
    *,
    signal_class: SignalClass = SignalClass.NORMAL,
    model_id: int | None = None,
) -> ModelBinding:
    return ModelBinding(
        route=ModelRoute(
            product_mode=mode,
            stage_id=stage,
            signal_class=signal_class,
        ),
        model_id=model_id or 1_000 + int(stage),
        model_version=1,
        required_input_mask=0x13,
        capability_mask=0,
        parameters=CanonicalBlock(
            section_id="DISTANCE_MODEL",
            schema_version=1,
            payload={"stage_id": int(stage), "slope_q16": 65_536},
        ),
    )


def _profile(
    mode: ProductMode = ProductMode.FREQUENCY_TUNED,
    *,
    stages: tuple[StageProfileConfig, ...] | None = None,
    models: tuple[ModelBinding, ...] | None = None,
) -> ProfileContent:
    stage_values = stages or tuple(_stage(stage, mode) for stage in StageId)
    model_values = models or tuple(_model(stage, mode) for stage in StageId)
    return ProfileContent(
        versions=ContractVersions(),
        profile_version=7,
        product_mode=mode,
        capability_mask=0x21,
        stage_configs=stage_values,
        models=model_values,
        global_blocks=(
            CanonicalBlock(
                section_id="COMPENSATION",
                schema_version=1,
                payload={"algorithm_id": 1, "algorithm_version": 1},
            ),
        ),
    )


def _evidence(
    profile: ProfileContent,
    role: EvidenceRole,
    *,
    status: GateStatus = GateStatus.PASS,
    manifest_sha256: str | None = None,
    experiment_ids: tuple[str, ...] | None = None,
    public_c_sha256: str = PUBLIC_C_SHA256,
) -> EvidenceIdentity:
    training = role is EvidenceRole.TRAINING
    return EvidenceIdentity(
        role=role,
        scope=EvidenceScope.T1 if training else EvidenceScope.V1,
        status=status,
        evidence_id="train-evidence" if training else "validation-evidence",
        subject_profile_sha256=profile.content_sha256,
        dataset_manifest_sha256=(
            manifest_sha256 or (_sha(201) if training else _sha(202))
        ),
        admission_report_sha256=_sha(203 if training else 204),
        run_manifest_sha256=_sha(205 if training else 206),
        result_sha256=_sha(207 if training else 208),
        public_c_sha256=public_c_sha256,
        versions=profile.versions,
        experiment_ids=(
            experiment_ids or (("experiment-train",) if training else ("experiment-v1",))
        ),
    )


def _gates(
    profile: ProfileContent,
    *,
    status_overrides: dict[ReleaseGate, GateStatus] | None = None,
    scope_overrides: dict[ReleaseGate, GateEvidenceScope] | None = None,
) -> tuple[GateEvidence, ...]:
    status_overrides = status_overrides or {}
    scope_overrides = scope_overrides or {}
    return tuple(
        GateEvidence(
            gate=gate,
            status=status_overrides.get(gate, GateStatus.PASS),
            scope=scope_overrides.get(gate, REQUIRED_GATE_SCOPES[gate]),
            evidence_sha256=_sha(300 + index),
            subject_profile_sha256=profile.content_sha256,
            public_c_sha256=PUBLIC_C_SHA256,
            versions=profile.versions,
        )
        for index, gate in enumerate(ReleaseGate)
    )


def _package(
    profile: ProfileContent | None = None,
    *,
    training: EvidenceIdentity | None = None,
    validation: EvidenceIdentity | None = None,
    separation: DatasetSeparationEvidence | None = None,
    gates: tuple[GateEvidence, ...] | None = None,
    rollback_profile_sha256: str | None = ROLLBACK_SHA256,
) -> ProfilePackage:
    profile = profile or _profile()
    training = training or _evidence(profile, EvidenceRole.TRAINING)
    validation = validation or _evidence(profile, EvidenceRole.VALIDATION)
    separation = separation or DatasetSeparationEvidence(
        status=GateStatus.PASS,
        training_manifest_sha256=training.dataset_manifest_sha256,
        validation_manifest_sha256=validation.dataset_manifest_sha256,
        disjointness_report_sha256=_sha(209),
        overlap_count=0,
    )
    return ProfilePackage(
        profile=profile,
        public_c_sha256=PUBLIC_C_SHA256,
        training_evidence=training,
        validation_evidence=validation,
        separation_evidence=separation,
        gates=_gates(profile) if gates is None else gates,
        rollback_profile_sha256=rollback_profile_sha256,
    )


def test_version_chain_is_exactly_bound_to_current_abi_schemas():
    versions = ContractVersions()

    assert versions.abi_version == TOF_RANGING_ABI_VERSION == 12
    assert versions.profile_schema_version == TOF_RANGING_PROFILE_SCHEMA_VERSION == 8
    assert versions.feature_schema_version == TOF_RANGING_FEATURE_SCHEMA_VERSION == 7
    assert versions.trace_schema_version == TOF_RANGING_TRACE_SCHEMA_VERSION == 6
    assert versions.frame_schema_version == FRAME_SCHEMA_VERSION == 2
    with pytest.raises(ProfileContractError, match="abi_version 必须为 12"):
        ContractVersions(abi_version=11)


def test_canonical_block_is_deeply_immutable_and_order_independent():
    nested = {"z": [3, {"b": 2, "a": 1}], "a": True}
    block = CanonicalBlock("POLICY", 1, nested)
    reordered = CanonicalBlock(
        "POLICY", 1, {"a": True, "z": [3, {"a": 1, "b": 2}]}
    )
    original_sha = block.content_sha256

    nested["z"][1]["a"] = 999
    nested["z"].append(4)

    assert block.content_sha256 == reordered.content_sha256 == original_sha
    assert block.content_crc32 == reordered.content_crc32
    assert block.content_size_bytes == len(block.canonical_bytes())
    with pytest.raises(TypeError):
        block.payload["a"] = False
    with pytest.raises(TypeError):
        block.payload["z"][1]["a"] = 9


def test_canonical_payload_rejects_floats_and_non_string_keys():
    with pytest.raises(ProfileContractError, match="禁止浮点"):
        CanonicalBlock("MODEL", 1, {"coefficient": 1.25})
    with pytest.raises(ProfileContractError, match="键必须是非空字符串"):
        CanonicalBlock("MODEL", 1, {1: "bad"})


@pytest.mark.parametrize(
    "stages",
    [
        tuple(_stage(stage, ProductMode.FREQUENCY_TUNED) for stage in (StageId.S0, StageId.S1)),
        tuple(
            _stage(stage, ProductMode.FREQUENCY_TUNED)
            for stage in (StageId.S0, StageId.S2, StageId.S1)
        ),
        tuple(
            _stage(stage, ProductMode.FREQUENCY_TUNED)
            for stage in (StageId.S0, StageId.S1, StageId.S1)
        ),
    ],
    ids=["missing-s2", "wrong-order", "duplicate-s1"],
)
def test_profile_requires_exactly_three_strictly_ordered_stage_configs(stages):
    with pytest.raises(ProfileContractError, match="严格按 S0、S1、S2"):
        _profile(stages=stages)


def test_product_mode_is_explicit_and_cannot_be_inferred():
    profile = _profile(ProductMode.FREQUENCY_TUNED)
    with pytest.raises(ProfileContractError, match="非法 product_mode"):
        replace(profile, product_mode=0)


def test_voltage_tuned_profile_closes_frequency_config_and_feature_axes():
    profile = _profile(ProductMode.VOLTAGE_TUNED)

    assert all(not stage.frequency_axis_enabled for stage in profile.stage_configs)
    assert all(
        stage.stage_config.frequency_set_hz is None for stage in profile.stage_configs
    )

    bad_feature = replace(
        profile.stage_configs[0],
        enabled_feature_mask=BASE_FEATURES | FEATURE_FREQUENCY_POSITION,
    )
    with pytest.raises(ProfileContractError, match="清除频率策略特征位"):
        replace(profile, stage_configs=(bad_feature, *profile.stage_configs[1:]))

    bad_config = replace(profile.stage_configs[0].stage_config, frequency_set_hz=1)
    with pytest.raises(ProfileContractError, match="必须用 None 关闭配置频率轴"):
        replace(
            profile,
            stage_configs=(
                replace(profile.stage_configs[0], stage_config=bad_config),
                *profile.stage_configs[1:],
            ),
        )


def test_frequency_tuned_profile_requires_real_range_not_zero_or_fixed_axis():
    profile = _profile()
    bad_config = replace(
        profile.stage_configs[0].stage_config,
        frequency_high_hz=60_000_000,
        frequency_set_hz=60_000_000,
    )
    with pytest.raises(ProfileContractError, match="low < high"):
        replace(
            profile,
            stage_configs=(
                replace(profile.stage_configs[0], stage_config=bad_config),
                *profile.stage_configs[1:],
            ),
        )


def test_model_registry_rejects_duplicate_four_dimensional_routes():
    first = _model(StageId.S0, ProductMode.FREQUENCY_TUNED, model_id=11)
    duplicate = _model(StageId.S0, ProductMode.FREQUENCY_TUNED, model_id=12)

    with pytest.raises(ProfileContractError, match="同一四维请求路由"):
        _profile(models=(first, duplicate))


def test_model_registry_rejects_cross_product_and_uncalculable_routes():
    cross_product = _model(StageId.S0, ProductMode.VOLTAGE_TUNED)
    with pytest.raises(ProfileContractError, match="模型 product_mode"):
        _profile(models=(cross_product,))
    with pytest.raises(ProfileContractError, match="饱和不可算"):
        ModelRoute(
            ProductMode.FREQUENCY_TUNED,
            StageId.S0,
            SignalClass.SATURATED_UNCALCULABLE,
        )


def test_model_lookup_is_exact_and_zero_match_is_explicit_none():
    profile = _profile()
    existing = ModelRoute(
        ProductMode.FREQUENCY_TUNED, StageId.S1, SignalClass.NORMAL
    )
    missing = ModelRoute(
        ProductMode.FREQUENCY_TUNED,
        StageId.S1,
        SignalClass.SATURATED_CALCULABLE,
    )

    assert profile.model_for(existing) is not None
    assert profile.model_for(existing).route == existing
    assert profile.model_for(missing) is None


def test_profile_sha256_crc_and_content_size_are_canonical_and_tamper_evident():
    first = _profile()
    second = _profile(
        stages=tuple(reversed(tuple(reversed(first.stage_configs)))),
        models=tuple(reversed(first.models)),
    )

    assert first.content_sha256 == second.content_sha256
    assert first.content_crc32 == second.content_crc32
    assert first.content_size_bytes == len(first.canonical_bytes())
    first.verify_identity(first.content_sha256.lower(), first.content_crc32)
    with pytest.raises(ProfileContractError, match="SHA-256 不匹配"):
        first.verify_identity(_sha(999), first.content_crc32)
    with pytest.raises(ProfileContractError, match="CRC32 不匹配"):
        first.verify_identity(first.content_sha256, first.content_crc32 ^ 1)

    changed_version = first.profile_version + 1
    changed_stages = tuple(
        replace(
            stage,
            stage_config=replace(
                stage.stage_config,
                profile_version=changed_version,
            ),
        )
        for stage in first.stage_configs
    )
    changed = replace(
        first,
        profile_version=changed_version,
        stage_configs=changed_stages,
    )
    assert changed.content_sha256 != first.content_sha256
    assert changed.content_crc32 != first.content_crc32


def test_profile_content_rejects_stage_profile_version_mismatch():
    profile = _profile()
    bad_stage = replace(
        profile.stage_configs[0],
        stage_config=replace(
            profile.stage_configs[0].stage_config,
            profile_version=profile.profile_version + 1,
        ),
    )

    with pytest.raises(
        ProfileContractError,
        match="StageConfig profile_version 必须与外层 ProfileContent 一致",
    ):
        replace(
            profile,
            stage_configs=(bad_stage, *profile.stage_configs[1:]),
        )


def test_evidence_role_scope_and_subject_identity_are_hard_bound():
    profile = _profile()
    with pytest.raises(ProfileContractError, match="TRAINING 证据必须使用 T1"):
        replace(
            _evidence(profile, EvidenceRole.TRAINING),
            scope=EvidenceScope.V1,
        )
    stale = replace(
        _evidence(profile, EvidenceRole.TRAINING),
        subject_profile_sha256=_sha(777),
    )
    with pytest.raises(ProfileContractError, match="未绑定当前 Profile"):
        ProfilePackage(
            profile=profile,
            public_c_sha256=PUBLIC_C_SHA256,
            training_evidence=stale,
        )


def test_profile_package_defensively_freezes_all_mutable_inputs():
    profile = _profile()
    gates = list(_gates(profile))
    package = _package(profile, gates=gates)

    gates.clear()

    assert len(package.gates) == len(ReleaseGate)
    with pytest.raises(FrozenInstanceError):
        package.public_c_sha256 = _sha(888)
    with pytest.raises(FrozenInstanceError):
        package.profile = profile


def test_missing_or_not_run_release_gates_are_hard_blockers():
    profile = _profile()
    incomplete = _package(profile, gates=_gates(profile)[:-1])
    assert incomplete.release_eligible is False
    assert "G8_SYSTEM_FINAL_MISSING" in incomplete.release_blockers

    not_run = _package(
        profile,
        gates=_gates(
            profile,
            status_overrides={ReleaseGate.G7_AUTO_MODE: GateStatus.NOT_RUN},
        ),
    )
    assert "G7_AUTO_MODE_NOT_RUN" in not_run.release_blockers
    with pytest.raises(ReleaseEligibilityError, match="G7_AUTO_MODE_NOT_RUN"):
        not_run.assert_release_eligible()


def test_synthetic_or_diagnostic_evidence_cannot_satisfy_real_release_gates():
    profile = _profile()
    package = _package(
        profile,
        gates=_gates(
            profile,
            scope_overrides={
                ReleaseGate.G4_INDEPENDENT_VALIDATION: GateEvidenceScope.SYNTHETIC
            },
        ),
    )

    assert package.release_eligible is False
    assert (
        "G4_INDEPENDENT_VALIDATION_SCOPE_SYNTHETIC" in package.release_blockers
    )


def test_training_and_validation_manifest_or_experiment_reuse_blocks_release():
    profile = _profile()
    shared_manifest = _sha(500)
    training = _evidence(
        profile,
        EvidenceRole.TRAINING,
        manifest_sha256=shared_manifest,
        experiment_ids=("shared-experiment",),
    )
    validation = _evidence(
        profile,
        EvidenceRole.VALIDATION,
        manifest_sha256=shared_manifest,
        experiment_ids=("shared-experiment",),
    )
    separation = DatasetSeparationEvidence(
        status=GateStatus.FAIL,
        training_manifest_sha256=shared_manifest,
        validation_manifest_sha256=shared_manifest,
        disjointness_report_sha256=_sha(501),
        overlap_count=1,
    )
    package = _package(
        profile,
        training=training,
        validation=validation,
        separation=separation,
    )

    assert "TRAIN_VALIDATION_MANIFEST_REUSED" in package.release_blockers
    assert "TRAIN_VALIDATION_EXPERIMENT_OVERLAP" in package.release_blockers
    assert "DATASET_SEPARATION_FAIL" in package.release_blockers
    assert "DATASET_SEPARATION_OVERLAP" in package.release_blockers


def test_stale_training_or_validation_evidence_blocks_release_without_metrics():
    profile = _profile()
    training = _evidence(profile, EvidenceRole.TRAINING, status=GateStatus.STALE)
    package = _package(profile, training=training)

    assert package.release_eligible is False
    assert "TRAINING_EVIDENCE_STALE" in package.release_blockers


def test_rollback_identity_is_required_and_must_differ_from_candidate():
    profile = _profile()
    missing = _package(profile, rollback_profile_sha256=None)
    same = _package(profile, rollback_profile_sha256=profile.content_sha256)

    assert "ROLLBACK_PROFILE_MISSING" in missing.release_blockers
    assert "ROLLBACK_PROFILE_EQUALS_CANDIDATE" in same.release_blockers


def test_complete_identity_bound_package_is_release_eligible():
    package = _package()

    assert package.release_blockers == ()
    assert package.release_eligible is True
    assert package.profile_hash == package.profile.content_sha256
    assert package.profile_crc32 == package.profile.content_crc32
    assert package.canonical_size_bytes == len(package.canonical_bytes())
    package.assert_release_eligible()
    package.verify_identity(package.canonical_sha256.lower(), package.canonical_crc32)


def test_package_identity_changes_when_evidence_identity_changes():
    first = _package()
    replacement_validation = replace(
        first.validation_evidence,
        result_sha256=_sha(650),
    )
    second = _package(first.profile, validation=replacement_validation)

    assert first.profile_hash == second.profile_hash
    assert first.canonical_sha256 != second.canonical_sha256
    assert first.canonical_crc32 != second.canonical_crc32
