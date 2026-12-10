"""STP1 训练服务关键失败关闭负测。

只使用真实公共 C Pipeline 共享夹具；不表达 T1/V1/F1 或性能资格。
"""

from __future__ import annotations

from dataclasses import fields, replace
from typing import Any

import pytest

from core.tof_platform import training_service as training
from core.tof_platform.profile_contract import (
    FEATURE_SNR,
    FEATURE_STABILITY,
    FEATURE_STRENGTH,
    FEATURE_WIDTH_ENERGY,
    StagePolicyStp1DeltaPackage,
)
from tests.tof_platform_training_service_fixtures import (
    TofPlatformTrainingServiceFixture,
    build_training_service_fixture,
)


COMMON_REQUIRED_MASK = FEATURE_STRENGTH | FEATURE_SNR | FEATURE_WIDTH_ENERGY


def _clone_frozen(value: Any, **changes: Any) -> Any:
    """绕过构造器复制冻结 dataclass，用于模拟构造后的内存篡改。"""

    clone = object.__new__(type(value))
    for item in fields(value):
        object.__setattr__(clone, item.name, getattr(value, item.name))
    for name, replacement in changes.items():
        object.__setattr__(clone, name, replacement)
    return clone


def _different_sha256(value: str) -> str:
    return ("A" if value[0].upper() != "A" else "B") + value[1:]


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
    """所有合法候选都继承目标 StagePolicy 外层的重试预算。"""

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


def _request(
    fixture: TofPlatformTrainingServiceFixture,
    *,
    observations: tuple[Any, ...] | None = None,
    labels: tuple[Any, ...] | None = None,
    search_space: Any | None = None,
) -> training.StagePolicyTrainingRequest:
    baseline = fixture.request
    return training.StagePolicyTrainingRequest(
        training_item_id=baseline.training_item_id,
        stage_id=baseline.stage_id,
        observations=baseline.observations if observations is None else observations,
        labels=baseline.labels if labels is None else labels,
        search_space=(
            _baseline_outer_search_space(fixture)
            if search_space is None
            else search_space
        ),
        cost_recipe=baseline.cost_recipe,
        evidence_scope=baseline.evidence_scope,
        claim_scope=baseline.claim_scope,
    )


def _hardware_gap_labels(
    fixture: TofPlatformTrainingServiceFixture,
) -> tuple[training.ExplicitStagePolicyLabel, ...]:
    labels = list(fixture.labels)
    labels[0] = replace(
        labels[0],
        kind=training.PolicyLabelKind.HARDWARE_GAP,
        expected_action=None,
        known_target=True,
    )
    return tuple(labels)


def _search(
    fixture: TofPlatformTrainingServiceFixture,
    request: training.StagePolicyTrainingRequest,
) -> training.StagePolicyTrainingResult:
    return training.search_stage_policy(
        fixture.runtime,
        fixture.gradient_fixture.profile_fixture,
        request,
    )


def _assert_integrity_rejected(result: training.StagePolicyTrainingResult) -> None:
    with pytest.raises(training.StagePolicyTrainingError) as raised:
        result.assert_integrity()
    assert raised.value.reason_code is training.TrainingReasonCode.HARD_CONSTRAINT_FAILED


@pytest.fixture(scope="module")
def service_fixture() -> TofPlatformTrainingServiceFixture:
    return build_training_service_fixture()


def test_hardware_gap_is_returned_only_after_valid_preflight(
    service_fixture: TofPlatformTrainingServiceFixture,
) -> None:
    result = _search(
        service_fixture,
        _request(service_fixture, labels=_hardware_gap_labels(service_fixture)),
    )

    assert result.status is training.TrainingStatus.HARDWARE_GAP
    assert result.reason_code is training.TrainingReasonCode.HARDWARE_GAP
    assert result.ranked_candidates == ()
    assert result.winner is None
    assert not hasattr(result, "package")
    assert not hasattr(result, "profile_package")
    assert result.delta_package is None
    result.assert_integrity()


def test_hardware_gap_rejects_already_acceptable_stage_facts(
    service_fixture: TofPlatformTrainingServiceFixture,
) -> None:
    acceptable = next(
        label
        for label in service_fixture.labels
        if label.facts.accepts_current_stage
    )

    with pytest.raises(training.StagePolicyTrainingError) as raised:
        replace(
            acceptable,
            kind=training.PolicyLabelKind.HARDWARE_GAP,
            expected_action=None,
            known_target=True,
        )
    assert raised.value.reason_code is training.TrainingReasonCode.LABEL_REJECTED


def test_hardware_gap_rejects_non_must_pass_sample(
    service_fixture: TofPlatformTrainingServiceFixture,
) -> None:
    not_acceptable = next(
        label
        for label in service_fixture.labels
        if not label.facts.accepts_current_stage
    )

    with pytest.raises(training.StagePolicyTrainingError) as raised:
        replace(
            not_acceptable,
            kind=training.PolicyLabelKind.HARDWARE_GAP,
            expected_action=None,
            known_target=True,
            must_pass=False,
        )
    assert raised.value.reason_code is training.TrainingReasonCode.LABEL_REJECTED


def test_hardware_gap_does_not_mask_tampered_native_input(
    service_fixture: TofPlatformTrainingServiceFixture,
) -> None:
    observations = tuple(_clone_frozen(item) for item in service_fixture.observations)
    request = _request(
        service_fixture,
        observations=observations,
        labels=_hardware_gap_labels(service_fixture),
    )
    raw = observations[0].policy_input_bytes
    object.__setattr__(
        observations[0],
        "policy_input_bytes",
        bytes((raw[0] ^ 0x01,)) + raw[1:],
    )

    with pytest.raises(training.StagePolicyTrainingError) as raised:
        _search(service_fixture, request)
    assert raised.value.reason_code is training.TrainingReasonCode.INPUT_REJECTED


def test_hardware_gap_does_not_mask_invalid_candidate(
    service_fixture: TofPlatformTrainingServiceFixture,
) -> None:
    baseline = _baseline_outer_candidates(service_fixture)[0]
    candidate = replace(
        baseline,
        optional_feature_mask=baseline.optional_feature_mask | FEATURE_STRENGTH,
    )
    search_space = training.DeterministicStagePolicySearchSpace(
        search_id=f"{service_fixture.search_space.search_id}_OVERLAP",
        candidates=(candidate,),
    )
    request = _request(
        service_fixture,
        labels=_hardware_gap_labels(service_fixture),
        search_space=search_space,
    )

    with pytest.raises(training.StagePolicyTrainingError) as raised:
        _search(service_fixture, request)
    assert raised.value.reason_code is training.TrainingReasonCode.CANDIDATE_REJECTED


def test_hardware_gap_does_not_mask_invalid_action_label(
    service_fixture: TofPlatformTrainingServiceFixture,
) -> None:
    labels = list(_hardware_gap_labels(service_fixture))
    action_index = next(
        index
        for index, label in enumerate(labels)
        if label.kind is training.PolicyLabelKind.ACTION
    )
    action_label = labels[action_index]
    labels[action_index] = replace(
        action_label,
        facts=replace(
            action_label.facts,
            stage_cost=action_label.facts.stage_cost + 1,
        ),
    )

    with pytest.raises(training.StagePolicyTrainingError) as raised:
        _request(service_fixture, labels=tuple(labels))
    assert raised.value.reason_code is training.TrainingReasonCode.LABEL_REJECTED


@pytest.mark.parametrize(
    "required_mask",
    (
        COMMON_REQUIRED_MASK & ~FEATURE_STRENGTH,
        COMMON_REQUIRED_MASK & ~FEATURE_SNR,
        COMMON_REQUIRED_MASK & ~FEATURE_WIDTH_ENERGY,
        COMMON_REQUIRED_MASK | FEATURE_STABILITY,
    ),
    ids=("missing-strength", "missing-snr", "missing-width", "extra-stability"),
)
def test_required_mask_is_exactly_strength_snr_width(
    service_fixture: TofPlatformTrainingServiceFixture,
    required_mask: int,
) -> None:
    assert training.STP1_COMMON_REQUIRED_FEATURE_MASK == COMMON_REQUIRED_MASK
    candidate = replace(
        _baseline_outer_candidates(service_fixture)[0],
        required_feature_mask=required_mask,
    )
    search_space = training.DeterministicStagePolicySearchSpace(
        search_id=f"{service_fixture.search_space.search_id}_{required_mask:08X}",
        candidates=(candidate,),
    )

    with pytest.raises(training.StagePolicyTrainingError) as raised:
        _search(service_fixture, _request(service_fixture, search_space=search_space))
    assert raised.value.reason_code is training.TrainingReasonCode.CANDIDATE_REJECTED
    assert "必需轴" in raised.value.detail


def test_candidate_max_retries_must_equal_baseline_outer_value(
    service_fixture: TofPlatformTrainingServiceFixture,
) -> None:
    baseline_value = _baseline_outer_max_retries(service_fixture)
    changed_value = baseline_value + 1 if baseline_value < 0xFF else baseline_value - 1
    candidate = replace(
        _baseline_outer_candidates(service_fixture)[0],
        max_retries=changed_value,
    )
    search_space = _baseline_outer_search_space(
        service_fixture,
        candidates=(candidate,),
        search_id=f"{service_fixture.search_space.search_id}_OUTER_RETRY_DRIFT",
    )

    with pytest.raises(training.StagePolicyTrainingError) as raised:
        _search(
            service_fixture,
            _request(service_fixture, search_space=search_space),
        )
    assert raised.value.reason_code is training.TrainingReasonCode.CANDIDATE_REJECTED


def test_success_result_integrity_and_tamper_rejection(
    service_fixture: TofPlatformTrainingServiceFixture,
) -> None:
    result = _search(service_fixture, _request(service_fixture))
    assert result.status is training.TrainingStatus.SUCCESS
    assert result.winner is not None
    assert not hasattr(result, "package")
    assert not hasattr(result, "profile_package")
    assert result.delta_package is not None
    result.assert_integrity()

    digest_tamper = _clone_frozen(
        result,
        result_sha256=_different_sha256(result.result_sha256),
    )
    _assert_integrity_rejected(digest_tamper)

    other_evaluation = next(
        item for item in result.ranked_candidates if item is not result.winner
    )
    ranked = tuple(
        _clone_frozen(item, stage_cost=item.stage_cost + 1)
        if item is other_evaluation
        else item
        for item in result.ranked_candidates
    )
    _assert_integrity_rejected(_clone_frozen(result, ranked_candidates=ranked))

    other_candidate = next(
        item
        for item in _baseline_outer_candidates(service_fixture)
        if item != result.winner.candidate
    )
    other_delta = training.build_stage_policy_candidate_delta(
        service_fixture.runtime,
        service_fixture.gradient_fixture.profile_fixture,
        service_fixture.request.stage_id,
        other_candidate,
    )
    assert type(other_delta) is StagePolicyStp1DeltaPackage
    assert (
        other_delta.canonical_sha256
        != result.delta_package.canonical_sha256
    )
    _assert_integrity_rejected(
        _clone_frozen(result, delta_package=other_delta)
    )
    result.assert_integrity()


def test_all_result_statuses_pass_public_integrity_check(
    service_fixture: TofPlatformTrainingServiceFixture,
) -> None:
    success = _search(service_fixture, _request(service_fixture))
    hardware_gap = _search(
        service_fixture,
        _request(service_fixture, labels=_hardware_gap_labels(service_fixture)),
    )

    retry = training.StagePolicyAction.RETRY_S0
    retry_cost = service_fixture.request.cost_recipe.cost_for(retry)
    impossible_labels = tuple(
        replace(
            label,
            facts=replace(label.facts, stage_cost=retry_cost),
            expected_action=retry,
        )
        for label in service_fixture.labels
    )
    no_feasible = _search(
        service_fixture,
        _request(service_fixture, labels=impossible_labels),
    )

    assert success.status is training.TrainingStatus.SUCCESS
    assert hardware_gap.status is training.TrainingStatus.HARDWARE_GAP
    assert no_feasible.status is training.TrainingStatus.NO_FEASIBLE_PROFILE
    assert no_feasible.ranked_candidates
    assert all(not item.feasible for item in no_feasible.ranked_candidates)
    for result in (success, hardware_gap, no_feasible):
        assert not hasattr(result, "package")
        assert not hasattr(result, "profile_package")
        result.assert_integrity()


def test_success_result_rejects_status_winner_and_order_tampering(
    service_fixture: TofPlatformTrainingServiceFixture,
) -> None:
    result = _search(service_fixture, _request(service_fixture))
    assert result.winner is not None
    assert len(result.ranked_candidates) > 1

    status_tamper = _clone_frozen(
        result,
        status=training.TrainingStatus.HARDWARE_GAP,
    )
    _assert_integrity_rejected(status_tamper)

    other_evaluation = next(
        item for item in result.ranked_candidates if item is not result.winner
    )
    _assert_integrity_rejected(_clone_frozen(result, winner=other_evaluation))
    _assert_integrity_rejected(
        _clone_frozen(
            result,
            ranked_candidates=tuple(reversed(result.ranked_candidates)),
        )
    )
    result.assert_integrity()


def test_non_success_results_reject_forbidden_or_incomplete_content(
    service_fixture: TofPlatformTrainingServiceFixture,
) -> None:
    success = _search(service_fixture, _request(service_fixture))
    assert success.winner is not None and success.delta_package is not None

    hardware_gap = _search(
        service_fixture,
        _request(service_fixture, labels=_hardware_gap_labels(service_fixture)),
    )
    injected_gap = _clone_frozen(
        hardware_gap,
        ranked_candidates=success.ranked_candidates,
        winner=success.winner,
        delta_package=success.delta_package,
    )
    _assert_integrity_rejected(injected_gap)

    retry = training.StagePolicyAction.RETRY_S0
    retry_cost = service_fixture.request.cost_recipe.cost_for(retry)
    impossible_labels = tuple(
        replace(
            label,
            facts=replace(label.facts, stage_cost=retry_cost),
            expected_action=retry,
        )
        for label in service_fixture.labels
    )
    no_feasible = _search(
        service_fixture,
        _request(service_fixture, labels=impossible_labels),
    )
    _assert_integrity_rejected(
        _clone_frozen(no_feasible, ranked_candidates=())
    )
    hardware_gap.assert_integrity()
    no_feasible.assert_integrity()
