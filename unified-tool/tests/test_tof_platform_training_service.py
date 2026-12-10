"""STP1 训练服务的真实公共 C 聚焦契约测试。

测试只从真实 StagePipeline 快照签发在线输入；Python 仅构造波形、
Legacy i2 累加参数和独立显式标签，不实例化或回填 TofStagePolicyInput。
本文件只验证合成控制与接口烟测，不声明发布或设备性能资格。
"""

from __future__ import annotations

import ctypes
import hashlib
import zlib
from dataclasses import dataclass, fields, replace
from typing import Any

import pytest

from core.tof_platform import abi12
from core.tof_platform import training_service as training
from core.tof_platform.profile_binding import (
    bind_stage_policy_delta,
)
from core.tof_platform.profile_contract import (
    ProfileProvenanceScope,
    ProfileReleasePolicy,
    StagePolicyStp1DeltaPackage,
)
from tests.tof_platform_abi12_gradient_fixtures import (
    TOF_STAGE_POLICY_FEATURE_STABILITY,
    TOF_STAGE_POLICY_MODE_FORCED_SHADOW,
)
from tests.tof_platform_training_service_fixtures import (
    EXPECTED_ACTION_BY_CASE,
    EXPLICIT_FACTS_BY_CASE,
    TofPlatformTrainingServiceFixture,
    build_training_service_fixture,
    call_real_tof_decide_stage_readonly,
)


_ACCUM_ACTION_CONTINUE = 1
_ACCUM_ACTION_ACCEPT = 2
_STAGE_ACTION_NONE = 0

_FACT_FIELDS = (
    "near_guard_pass",
    "signal_valid",
    "target_identity_correct",
    "model_covered",
    "distance_quality_pass",
    "repeat_stable",
    "stage_cost",
)

_POLICY_PAYLOAD_FIELDS = (
    "policy_id",
    "policy_version",
    "feature_schema_version",
    "stage_id",
    "required_feature_mask",
    "optional_feature_mask",
    "strength_weight_q16",
    "snr_weight_q16",
    "width_weight_q16",
    "frequency_weight_q16",
    "stability_weight_q16",
    "bias_q16",
    "accept_threshold_q16",
    "s0_goto_s1_threshold_q16",
    "ambiguity_margin_q16",
)


def _structure_bytes(value: ctypes.Structure) -> bytes:
    return ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))


def _legacy_i2_s0_accumulation(
    fixture: TofPlatformTrainingServiceFixture,
) -> abi12.TofLegacyI2AccumParams:
    """仅替换内存 Profile 的 S0 累加算法，物理 StageConfig 保持不变。"""

    payload = abi12.TofLegacyI2AccumParams()
    payload.struct_size = ctypes.sizeof(payload)
    payload.schema_version = abi12.TOF_LEGACY_I2_ACCUM_PARAMS_SCHEMA_VERSION
    payload.algorithm_id = abi12.TOF_ACCUM_ALGORITHM_LEGACY_I2
    payload.algorithm_version = abi12.TOF_LEGACY_I2_ACCUM_ALGORITHM_VERSION
    payload.profile_id = abi12.TOF_LEGACY_I2_ACCUM_PROFILE_ID
    payload.max_candidates = abi12.TOF_LEGACY_I2_ACCUM_MAX_CANDIDATES
    payload.track_count = abi12.TOF_RANGING_ACCUM_TRACK_COUNT
    payload.source_bundle_sha256[:] = abi12.LEGACY_I2_ACCUM_SOURCE_SHA256
    payload.parameter_set_sha256[:] = abi12.LEGACY_I2_ACCUM_PARAMETER_SHA256

    raw_payload = _structure_bytes(payload)
    params = fixture.gradient_fixture.profile.accum_params[0]
    params.algorithm_id = abi12.TOF_ACCUM_ALGORITHM_LEGACY_I2
    params.algorithm_version = abi12.TOF_LEGACY_I2_ACCUM_ALGORITHM_VERSION
    params.max_steps = 3
    params.max_total_accumulation = 3
    params.parameters.struct_size = ctypes.sizeof(abi12.TofParameterBlock)
    params.parameters.schema_version = (
        abi12.TOF_LEGACY_I2_ACCUM_PARAMS_SCHEMA_VERSION
    )
    params.parameters.section_id = abi12.TOF_PARAMETER_SECTION_LEGACY_I2_ACCUM
    params.parameters.payload_size = ctypes.sizeof(payload)
    params.parameters.payload_crc32 = zlib.crc32(raw_payload) & 0xFFFFFFFF
    params.parameters.payload = ctypes.cast(
        ctypes.pointer(payload), ctypes.c_void_p
    )
    return payload


def _terminal_public_c_observations(
    fixture: TofPlatformTrainingServiceFixture,
) -> tuple[tuple[Any, ...], tuple[Any, ...], abi12.TofLegacyI2AccumParams]:
    """共享夹具已经推进到终帧，此处只返回同源对象，禁止二次签发。"""

    snapshots = tuple(point.pipeline for point in fixture.pipeline_points)
    return fixture.observations, snapshots, fixture.legacy_accum_payload


def _request(
    fixture: TofPlatformTrainingServiceFixture,
    *,
    observations: tuple[Any, ...],
    labels: tuple[Any, ...],
    search_space: Any | None = None,
) -> Any:
    baseline = fixture.request
    return training.StagePolicyTrainingRequest(
        training_item_id=baseline.training_item_id,
        stage_id=baseline.stage_id,
        observations=observations,
        labels=labels,
        search_space=(
            _baseline_outer_search_space(fixture)
            if search_space is None
            else search_space
        ),
        cost_recipe=baseline.cost_recipe,
        evidence_scope=baseline.evidence_scope,
        claim_scope=baseline.claim_scope,
    )


def _baseline_outer_max_retries(
    fixture: TofPlatformTrainingServiceFixture,
) -> int:
    stage = int(fixture.request.stage_id)
    return int(
        fixture.gradient_fixture.profile.stage_policies[stage].max_retries
    )


def _baseline_outer_candidates(
    fixture: TofPlatformTrainingServiceFixture,
) -> tuple[Any, ...]:
    """训练候选必须继承目标策略外壳的重试预算。"""

    max_retries = _baseline_outer_max_retries(fixture)
    return tuple(
        replace(candidate, max_retries=max_retries)
        for candidate in fixture.search_candidates
    )


def _baseline_outer_search_space(
    fixture: TofPlatformTrainingServiceFixture,
    *,
    candidates: tuple[Any, ...] | None = None,
    search_id: str | None = None,
) -> Any:
    return training.DeterministicStagePolicySearchSpace(
        search_id=search_id or fixture.search_space.search_id,
        candidates=(
            _baseline_outer_candidates(fixture)
            if candidates is None
            else candidates
        ),
    )


def _policy_manifest(policy: abi12.TofStagePolicy) -> dict[str, int]:
    assert policy.parameters.payload
    payload = ctypes.cast(
        policy.parameters.payload,
        ctypes.POINTER(abi12.TofStagePolicyLinearV1Params),
    ).contents
    result = {
        name: int(getattr(payload, name)) for name in _POLICY_PAYLOAD_FIELDS
    }
    result["max_retries"] = int(policy.max_retries)
    result["allowed_actions_mask"] = int(policy.allowed_actions_mask)
    return result


def _stage_config_bytes_with_version(
    config: ctypes.Structure, profile_version: int
) -> bytes:
    normalized = type(config).from_buffer_copy(_structure_bytes(config))
    normalized.profile_version = profile_version
    return _structure_bytes(normalized)


def _payload_bytes(block: abi12.TofParameterBlock) -> bytes:
    size = int(block.payload_size)
    if size == 0:
        return b""
    assert block.payload
    return ctypes.string_at(block.payload, size)


def _parameter_blocks(
    profile: abi12.TofRangingProfile,
) -> tuple[tuple[str, abi12.TofParameterBlock], ...]:
    rows: list[tuple[str, abi12.TofParameterBlock]] = []
    for stage in range(3):
        rows.append(
            (f"stage_policies[{stage}]", profile.stage_policies[stage].parameters)
        )
    rows.append(("wave_params", profile.wave_params.parameters))
    for name in (
        "signal_params",
        "accum_params",
        "refine_params",
        "environment_params",
    ):
        values = getattr(profile, name)
        for stage in range(3):
            rows.append((f"{name}[{stage}]", values[stage].parameters))
    for index in range(len(profile.model_registry.items)):
        rows.append(
            (
                f"model_registry.items[{index}]",
                profile.model_registry.items[index].parameters,
            )
        )
    rows.append(("compensation_params", profile.compensation_params.parameters))
    return tuple(rows)


def _parameter_block_snapshot(
    profile: abi12.TofRangingProfile,
) -> dict[str, tuple[bytes, int, bytes]]:
    return {
        path: (
            _structure_bytes(block),
            int(block.payload or 0),
            _payload_bytes(block),
        )
        for path, block in _parameter_blocks(profile)
    }


@dataclass(frozen=True)
class _SuccessfulScenario:
    fixture: TofPlatformTrainingServiceFixture
    observations: tuple[Any, ...]
    snapshots: tuple[Any, ...]
    legacy_payload: abi12.TofLegacyI2AccumParams
    request: Any
    result: Any


@pytest.fixture(scope="module")
def service_fixture() -> TofPlatformTrainingServiceFixture:
    return build_training_service_fixture()


@pytest.fixture(scope="module")
def successful_scenario(
    service_fixture: TofPlatformTrainingServiceFixture,
) -> _SuccessfulScenario:
    observations, snapshots, payload = _terminal_public_c_observations(
        service_fixture
    )
    request = _request(
        service_fixture,
        observations=observations,
        labels=service_fixture.labels,
    )
    result = training.search_stage_policy(
        service_fixture.runtime,
        service_fixture.gradient_fixture.profile_fixture,
        request,
    )
    baseline_max_retries = _baseline_outer_max_retries(service_fixture)
    assert all(
        candidate.max_retries == baseline_max_retries
        for candidate in request.search_space.candidates
    )
    assert all(
        item.candidate.max_retries == baseline_max_retries
        for item in result.ranked_candidates
    )
    assert result.status is training.TrainingStatus.SUCCESS
    assert result.winner is not None
    assert not hasattr(result, "package")
    assert not hasattr(result, "profile_package")
    assert result.delta_package is not None
    return _SuccessfulScenario(
        service_fixture,
        observations,
        snapshots,
        payload,
        request,
        result,
    )


def test_real_public_c_policy_input_is_paired_with_explicit_seven_fact_labels(
    service_fixture: TofPlatformTrainingServiceFixture,
) -> None:
    """在线输入逐字节来自 Pipeline，标签仅含独立七项受控事实。"""

    fixture = service_fixture
    assert tuple(item.sample_id for item in fixture.observations) == tuple(
        EXPECTED_ACTION_BY_CASE
    )
    assert {item.sample_id for item in fixture.observations} == {
        item.sample_id for item in fixture.labels
    }
    assert tuple(field.name for field in fields(training.ControlledPolicyFacts)) == (
        _FACT_FIELDS
    )

    observation_by_id = {item.sample_id: item for item in fixture.observations}
    label_by_id = {item.sample_id: item for item in fixture.labels}
    for point in fixture.pipeline_points:
        sample_id = point.case.spec.name
        observation = observation_by_id[sample_id]
        raw = _structure_bytes(point.pipeline.raw_output.policy_input)
        assert observation.policy_input_bytes == raw
        assert (
            observation.policy_input_sha256
            == hashlib.sha256(raw).hexdigest().upper()
        )
        assert _structure_bytes(observation.to_ctypes()) == raw
        assert observation.public_c_sha256 == fixture.dll_sha256.upper()

        label = label_by_id[sample_id]
        expected_facts = EXPLICIT_FACTS_BY_CASE[sample_id]
        assert label.expected_action is training.StagePolicyAction(
            EXPECTED_ACTION_BY_CASE[sample_id]
        )
        assert label.source is training.PolicyLabelSource.CONTROLLED_SCENE_FACTS
        assert label.baseline_action_for_comparison is None
        assert label.facts.as_manifest() == {
            name: getattr(expected_facts, name) for name in _FACT_FIELDS
        }


def test_input_and_candidate_reordering_keeps_winner_result_and_delta_identity(
    successful_scenario: _SuccessfulScenario,
) -> None:
    scenario = successful_scenario
    fixture = scenario.fixture
    baseline_candidates = _baseline_outer_candidates(fixture)
    permuted_candidates = (
        *tuple(reversed(baseline_candidates)),
        baseline_candidates[-1],
        baseline_candidates[0],
    )
    permuted_space = training.DeterministicStagePolicySearchSpace(
        search_id=fixture.search_space.search_id,
        candidates=permuted_candidates,
    )
    permuted_request = _request(
        fixture,
        observations=tuple(reversed(scenario.observations)),
        labels=tuple(reversed(fixture.labels)),
        search_space=permuted_space,
    )
    permuted = training.search_stage_policy(
        fixture.runtime,
        fixture.gradient_fixture.profile_fixture,
        permuted_request,
    )

    baseline = scenario.result
    assert permuted.winner is not None and baseline.winner is not None
    assert (
        permuted.delta_package is not None
        and baseline.delta_package is not None
    )
    assert permuted.winner.candidate == baseline.winner.candidate
    assert permuted.winner.as_manifest() == baseline.winner.as_manifest()
    assert permuted.input_sha256 == baseline.input_sha256
    assert permuted.search_space_sha256 == baseline.search_space_sha256
    assert permuted.result_sha256 == baseline.result_sha256
    assert (
        permuted.delta_package.canonical_sha256
        == baseline.delta_package.canonical_sha256
    )
    assert (
        permuted.delta_package.canonical_crc32
        == baseline.delta_package.canonical_crc32
    )


def test_baseline_comparison_action_is_excluded_from_training_identity(
    successful_scenario: _SuccessfulScenario,
) -> None:
    scenario = successful_scenario
    fixture = scenario.fixture
    comparison_actions = {
        "weak_narrow": training.StagePolicyAction.ACCEPT,
        "medium": training.StagePolicyAction.GOTO_S2,
        "strong_wide": training.StagePolicyAction.GOTO_S1,
    }
    changed_labels = tuple(
        replace(
            label,
            baseline_action_for_comparison=comparison_actions[label.sample_id],
        )
        for label in fixture.labels
    )
    for original, changed in zip(fixture.labels, changed_labels):
        assert original.baseline_action_for_comparison is None
        assert changed.baseline_action_for_comparison is not None
        assert changed.training_manifest() == original.training_manifest()

    changed_request = _request(
        fixture,
        observations=scenario.observations,
        labels=changed_labels,
    )
    changed = training.search_stage_policy(
        fixture.runtime,
        fixture.gradient_fixture.profile_fixture,
        changed_request,
    )

    baseline = scenario.result
    assert changed.winner is not None and baseline.winner is not None
    assert changed.delta_package is not None and baseline.delta_package is not None
    assert changed.winner.candidate == baseline.winner.candidate
    assert changed.input_sha256 == baseline.input_sha256
    assert changed.result_sha256 == baseline.result_sha256
    assert (
        changed.delta_package.canonical_sha256
        == baseline.delta_package.canonical_sha256
    )
    assert (
        changed.delta_package.canonical_crc32
        == baseline.delta_package.canonical_crc32
    )


def test_common_required_mask_rejects_extra_stability_axis(
    service_fixture: TofPlatformTrainingServiceFixture,
) -> None:
    fixture = service_fixture
    assert all(
        int(observation.to_ctypes().feature_valid_mask)
        & TOF_STAGE_POLICY_FEATURE_STABILITY
        for observation in fixture.observations
    )
    baseline_candidate = _baseline_outer_candidates(fixture)[0]
    candidate = replace(
        baseline_candidate,
        required_feature_mask=(
            baseline_candidate.required_feature_mask
            | TOF_STAGE_POLICY_FEATURE_STABILITY
        ),
        optional_feature_mask=(
            baseline_candidate.optional_feature_mask
            & ~TOF_STAGE_POLICY_FEATURE_STABILITY
        ),
    )
    search_space = training.DeterministicStagePolicySearchSpace(
        search_id=f"{fixture.search_space.search_id}_REQUIRE_STABILITY",
        candidates=(candidate,),
    )
    request = _request(
        fixture,
        observations=fixture.observations,
        labels=fixture.labels,
        search_space=search_space,
    )

    with pytest.raises(training.StagePolicyTrainingError) as raised:
        training.search_stage_policy(
            fixture.runtime,
            fixture.gradient_fixture.profile_fixture,
            request,
        )
    assert raised.value.reason_code is training.TrainingReasonCode.CANDIDATE_REJECTED
    assert "必需轴" in str(raised.value)


def test_no_feasible_profile_returns_no_delta_package(
    successful_scenario: _SuccessfulScenario,
) -> None:
    scenario = successful_scenario
    fixture = scenario.fixture
    impossible_labels = tuple(
        replace(
            label,
            facts=replace(
                label.facts,
                stage_cost=fixture.request.cost_recipe.cost_for(
                    training.StagePolicyAction.RETRY_S0
                ),
            ),
            expected_action=training.StagePolicyAction.RETRY_S0,
        )
        for label in fixture.labels
    )
    request = _request(
        fixture,
        observations=scenario.observations,
        labels=impossible_labels,
    )
    result = training.search_stage_policy(
        fixture.runtime,
        fixture.gradient_fixture.profile_fixture,
        request,
    )

    assert result.status is training.TrainingStatus.NO_FEASIBLE_PROFILE
    assert result.reason_code is training.TrainingReasonCode.NO_FEASIBLE_PROFILE
    assert result.winner is None
    assert not hasattr(result, "package")
    assert not hasattr(result, "profile_package")
    assert result.delta_package is None
    assert result.ranked_candidates
    assert all(not item.feasible for item in result.ranked_candidates)


def test_success_delta_binds_and_real_decider_routes_three_signal_levels(
    successful_scenario: _SuccessfulScenario,
) -> None:
    scenario = successful_scenario
    fixture = scenario.fixture
    result = scenario.result
    delta = result.delta_package
    assert type(delta) is StagePolicyStp1DeltaPackage
    assert result.winner is not None

    delta.assert_integrity()
    assert delta.target_stage is result.stage_id
    assert result.winner.delta_package_sha256 == delta.canonical_sha256
    assert delta.baseline.profile_hash == result.acquisition_profile_hash
    assert delta.public_c_sha256 == result.public_c_sha256
    assert delta.provenance_scope is ProfileProvenanceScope.SYNTHETIC
    assert delta.release_policy is ProfileReleasePolicy.NEVER
    assert delta.release_blockers == (
        "SYNTHETIC_PROVENANCE",
        "RELEASE_POLICY_NEVER",
    )
    assert delta.release_eligible is False

    binding = bind_stage_policy_delta(
        fixture.runtime,
        delta,
        fixture.gradient_fixture.profile_fixture,
    )
    binding.verify(fixture.runtime)
    assert binding.package is None
    assert binding.delta_package is delta
    assert binding.profile_package_sha256 is None
    assert binding.profile_package_crc32 is None
    assert binding.delta_package_sha256 == delta.canonical_sha256
    assert binding.delta_package_crc32 == delta.canonical_crc32
    assert binding.target_stage == int(result.stage_id)
    assert binding.delta_package.release_eligible is False

    winner_actions = {
        decision.sample_id: int(decision.actual_action)
        for decision in result.winner.decisions
    }
    assert winner_actions == dict(EXPECTED_ACTION_BY_CASE)

    for observation in scenario.observations:
        assert (
            int(observation.to_ctypes().execution_mode)
            == TOF_STAGE_POLICY_MODE_FORCED_SHADOW
        )
        decision = call_real_tof_decide_stage_readonly(
            fixture.runtime,
            observation,
            binding,
            int(result.stage_id),
        )
        assert int(decision.status) == 0
        assert int(decision.action) == _STAGE_ACTION_NONE
        assert int(decision.shadow_only) == 1
        assert int(decision.would_action) == EXPECTED_ACTION_BY_CASE[
            observation.sample_id
        ]


def test_candidate_delta_changes_only_target_stp1_and_no_physical_config(
    successful_scenario: _SuccessfulScenario,
) -> None:
    scenario = successful_scenario
    fixture = scenario.fixture
    result = scenario.result
    delta = result.delta_package
    assert type(delta) is StagePolicyStp1DeltaPackage
    assert result.winner is not None
    baseline = fixture.gradient_fixture.profile
    target_stage = int(result.stage_id)
    target_path = f"stage_policies[{target_stage}]"
    baseline_outer_before = _structure_bytes(baseline)
    baseline_configs_before = tuple(
        _structure_bytes(baseline.stage_configs[stage]) for stage in range(3)
    )
    baseline_blocks_before = _parameter_block_snapshot(baseline)
    baseline_policy_manifests = [
        _policy_manifest(baseline.stage_policies[stage]) for stage in range(3)
    ]
    assert delta.target_stage is result.stage_id
    assert delta.applied_profile_version == int(baseline.profile_version) + 1
    assert set(delta.replacement_stp1.payload) == set(_POLICY_PAYLOAD_FIELDS)
    assert "max_retries" not in delta.replacement_stp1.payload
    assert "allowed_actions_mask" not in delta.replacement_stp1.payload
    assert result.winner.candidate.max_retries == baseline_policy_manifests[
        target_stage
    ]["max_retries"]

    binding = bind_stage_policy_delta(
        fixture.runtime,
        delta,
        fixture.gradient_fixture.profile_fixture,
    )
    binding.verify(fixture.runtime)
    assert _structure_bytes(baseline) == baseline_outer_before
    assert tuple(
        _structure_bytes(baseline.stage_configs[stage]) for stage in range(3)
    ) == baseline_configs_before
    assert _parameter_block_snapshot(baseline) == baseline_blocks_before

    bound_policy_manifests = [
        _policy_manifest(binding.ctypes_profile.stage_policies[stage])
        for stage in range(3)
    ]
    assert [
        stage
        for stage in range(3)
        if bound_policy_manifests[stage] != baseline_policy_manifests[stage]
    ] == [target_stage]
    assert (
        bound_policy_manifests[target_stage]["max_retries"]
        == baseline_policy_manifests[target_stage]["max_retries"]
    )
    assert (
        bound_policy_manifests[target_stage]["allowed_actions_mask"]
        == baseline_policy_manifests[target_stage]["allowed_actions_mask"]
    )

    bound_blocks = _parameter_block_snapshot(binding.ctypes_profile)
    for path, before in baseline_blocks_before.items():
        if path == target_path:
            assert bound_blocks[path][1] != before[1]
            assert bound_blocks[path][2] != before[2]
        else:
            assert bound_blocks[path] == before, path

    for stage in range(3):
        source = baseline.stage_configs[stage]
        bound = binding.ctypes_profile.stage_configs[stage]
        assert int(bound.profile_version) == delta.applied_profile_version
        assert _stage_config_bytes_with_version(
            bound, int(source.profile_version)
        ) == _structure_bytes(source)
