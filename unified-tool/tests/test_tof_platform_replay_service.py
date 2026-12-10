from __future__ import annotations

from dataclasses import dataclass

import pytest

import core.tof_platform.abi12 as abi12_module
import core.tof_platform.admission_bridge as admission_bridge_module
from core.tof_platform.replay_service import (
    ControllerEvent,
    ControllerSnapshot,
    ControllerState,
    PipelineSnapshot,
    ReplayAdmission,
    ReplayInputError,
    ReplayOptions,
    ReplayRunResult,
    ReplayRuntimeError,
    StageFrameSource,
    TofReplayService,
)


PROFILE_VERSION = 7


@dataclass
class _Controller:
    state: ControllerState = ControllerState.INIT
    stage: int = 255
    retry_count: int = 0
    trace: list[tuple[int, int]] | None = None


class _FakeBackend:
    """只模拟公共 C 状态输出，不在测试服务中复制算法计算。"""

    def __init__(self, stage_actions: dict[int, list[str]]) -> None:
        self._stage_actions = {k: list(v) for k, v in stage_actions.items()}
        self._current_action = ""
        self.reset_counts = {0: 0, 1: 0, 2: 0}
        self.controller_reset_calls = 0
        self.canonicalized: list[object] = []
        self.identity = {"abi_version": 12, "dll_sha256": "A" * 64}

    def _snapshot(self, c: _Controller) -> ControllerSnapshot:
        return ControllerSnapshot(
            state=c.state,
            current_stage=c.stage,
            retry_count=c.retry_count,
            trace_step_count=len(c.trace or []),
            done=c.state == ControllerState.DONE,
            result={"stage": c.stage} if c.state == ControllerState.DONE else None,
        )

    def controller_reset(self, profile, options):
        self.controller_reset_calls += 1
        c = _Controller(trace=[])
        return c, self._snapshot(c)

    def controller_step(self, c, event, elapsed_ms, *, frame=None, pipeline=None):
        if c.state == ControllerState.INIT and event == ControllerEvent.ADVANCE:
            c.state = ControllerState.DISPATCH
        elif c.state == ControllerState.DISPATCH and event == ControllerEvent.ADVANCE:
            c.stage = 0
            c.state = ControllerState.STAGE_PREPARE
        elif c.state == ControllerState.STAGE_PREPARE and event == ControllerEvent.STAGE_PREPARED:
            c.state = ControllerState.STAGE_ACQUIRE
        elif c.state == ControllerState.STAGE_ACQUIRE and event == ControllerEvent.FRAME_ACQUIRED:
            assert frame is not None
            c.state = ControllerState.STAGE_ANALYZE
        elif c.state == ControllerState.STAGE_ANALYZE and event == ControllerEvent.ANALYSIS_READY:
            assert pipeline is not None
            self._current_action = pipeline["action"]
            c.state = ControllerState.STAGE_DECIDE
        elif c.state == ControllerState.STAGE_DECIDE and event == ControllerEvent.ADVANCE:
            action = self._current_action
            assert c.trace is not None
            c.trace.append((c.stage, len(c.trace)))
            if action == "ACCEPT" or action == "NO_TARGET":
                c.state = ControllerState.FINALIZE
            elif action == "S1":
                c.stage = 1
                c.retry_count = 0
                c.state = ControllerState.STAGE_PREPARE
            elif action == "S2":
                c.stage = 2
                c.retry_count = 0
                c.state = ControllerState.STAGE_PREPARE
            elif action == "RETRY":
                c.retry_count += 1
                c.state = ControllerState.STAGE_PREPARE
            elif action == "CONTINUE":
                c.state = ControllerState.STAGE_ACQUIRE
            else:
                raise AssertionError(action)
        elif c.state == ControllerState.FINALIZE and event == ControllerEvent.ADVANCE:
            c.state = ControllerState.DONE
        else:
            raise AssertionError((c.state, event))
        return self._snapshot(c)

    def canonicalize(self, frame_record):
        self.canonicalized.append(frame_record)
        return ("canonical", frame_record)

    def reset_accumulator(self, profile, stage_id):
        self.reset_counts[stage_id] += 1
        return {"stage": stage_id, "generation": self.reset_counts[stage_id]}

    def analyze_stage(
        self,
        frame,
        profile,
        accum_context,
        *,
        execution_mode,
        target_mode,
        retry_count,
        environment_mask,
    ):
        stage = accum_context["stage"]
        action = self._stage_actions[stage].pop(0)
        return PipelineSnapshot(
            raw_output={"action": action},
            accumulation_updated=action in {"ACCEPT", "CONTINUE"},
            next_accum_context={**accum_context, "updated": True},
        )

    def get_trace(self, controller):
        return tuple(controller.trace or [])


def _frame(
    payload: str,
    capture_sequence: int,
    group_identity: str = "g1",
    *,
    capture_id: str | None = None,
):
    return {
        "payload": payload,
        "identity": {
            "truth_group_id": group_identity,
            "repeat_id": "repeat-1",
            "profile_hash": "profile-1",
            "profile_version": PROFILE_VERSION,
            "hardware_param_set_id": "hardware-1",
            "version": "version-1",
            "capture_id": capture_id or f"capture-{capture_sequence}",
            "capture_sequence": capture_sequence,
        },
    }


def _admission(
    level="SYNTHETIC",
    group_identity="g1",
    capture_sequence=1,
):
    sequences = (
        {0: (capture_sequence,)}
        if isinstance(capture_sequence, int)
        else {stage: tuple(values) for stage, values in capture_sequence.items()}
    )
    return ReplayAdmission._for_test(
        accepted=True,
        level=level,
        identity={
            "truth_group_id": group_identity,
            "repeat_id": "repeat-1",
            "profile_hash": "profile-1",
            "profile_version": PROFILE_VERSION,
            "hardware_param_set_id": "hardware-1",
            "version": "version-1",
            "capture_id_by_stage": {
                stage: tuple(f"capture-{value}" for value in values)
                for stage, values in sequences.items()
            },
            "capture_sequence": sequences,
        },
    )


def _test_service(backend):
    return TofReplayService._for_test_backend(backend)


def test_production_constructor_rejects_fake_backend():
    backend = _FakeBackend({0: ["ACCEPT"]})

    with pytest.raises(ReplayInputError, match="PRODUCTION_BACKEND_REQUIRED"):
        TofReplayService(backend)


def test_test_constructor_rejects_real_runtime_even_through_private_entry(
    monkeypatch: pytest.MonkeyPatch,
):
    backend = _FakeBackend({0: ["ACCEPT"]})
    monkeypatch.setattr(abi12_module, "Abi12Runtime", _FakeBackend)

    with pytest.raises(ReplayInputError, match="FAKE_BACKEND_REQUIRED"):
        TofReplayService._for_test_backend(backend)


def test_s0_accept_uses_one_explicit_frame_and_marks_synthetic_scope():
    backend = _FakeBackend({0: ["ACCEPT"]})
    source = StageFrameSource("g1", {0: (_frame("s0-0", 1),)})
    result = _test_service(backend).run(
        admission=_admission(), frame_source=source, profile=object()
    )
    assert result.final_controller.done is True
    assert dict(result.consumed_frames) == {0: 1}
    assert result.evidence_scope == "CONTROL_AND_INTERFACE_ONLY"
    assert backend.reset_counts == {0: 1, 1: 0, 2: 0}


def test_s0_to_s1_to_s2_no_target_follows_backend_actions_only():
    backend = _FakeBackend({0: ["S1"], 1: ["S2"], 2: ["NO_TARGET"]})
    source = StageFrameSource(
        "g1",
        {0: (_frame("s0", 1),), 1: (_frame("s1", 2),), 2: (_frame("s2", 3),)},
    )
    result = _test_service(backend).run(
        admission=_admission("H1", capture_sequence={0: (1,), 1: (2,), 2: (3,)}),
        frame_source=source,
        profile=object(),
    )
    assert result.final_controller.done is True
    assert dict(result.consumed_frames) == {0: 1, 1: 1, 2: 1}
    assert result.pipeline_steps == 3
    assert result.evidence_scope == "CONTROL_AND_INTERFACE_ONLY"


def test_s0_direct_s2_never_consumes_s1():
    backend = _FakeBackend({0: ["S2"], 2: ["ACCEPT"]})
    source = StageFrameSource("g1", {0: (_frame("s0", 1),), 1: (_frame("s1", 2),), 2: (_frame("s2", 3),)})
    result = _test_service(backend).run(
        admission=_admission(capture_sequence={0: (1,), 1: (2,), 2: (3,)}),
        frame_source=source,
        profile=object(),
    )
    assert dict(result.consumed_frames) == {0: 1, 1: 0, 2: 1}


def test_retry_resets_accumulator_and_requires_another_same_stage_frame():
    backend = _FakeBackend({0: ["RETRY", "ACCEPT"]})
    source = StageFrameSource("g1", {0: (_frame("s0-a", 1), _frame("s0-b", 2))})
    result = _test_service(backend).run(
        admission=_admission(capture_sequence={0: (1, 2)}),
        frame_source=source,
        profile=object(),
    )
    assert result.final_controller.done is True
    assert backend.reset_counts[0] == 2
    assert dict(result.consumed_frames) == {0: 2}


def test_continue_requires_explicit_next_frame_without_reset():
    backend = _FakeBackend({0: ["CONTINUE", "ACCEPT"]})
    source = StageFrameSource("g1", {0: (_frame("s0-a", 1), _frame("s0-b", 2))})
    _test_service(backend).run(
        admission=_admission(capture_sequence={0: (1, 2)}),
        frame_source=source,
        profile=object(),
    )
    assert backend.reset_counts[0] == 1


def test_missing_retry_frame_is_rejected_instead_of_reusing_or_borrowing():
    backend = _FakeBackend({0: ["RETRY"]})
    source = StageFrameSource("g1", {0: (_frame("s0-only", 1),), 1: (_frame("forbidden", 2),)})
    with pytest.raises(ReplayInputError, match="DATA_MISSING"):
        _test_service(backend).run(
            admission=_admission(capture_sequence={0: (1,), 1: (2,)}),
            frame_source=source,
            profile=object(),
        )
    assert backend.canonicalized[0]["payload"] == "s0-only"


def test_rejected_admission_and_group_mismatch_stop_before_dll_calls():
    backend = _FakeBackend({0: ["ACCEPT"]})
    source = StageFrameSource("g1", {0: (_frame("s0", 1),)})
    with pytest.raises(ReplayInputError, match="INPUT_INCOMPLETE"):
        _test_service(backend).run(
            admission=ReplayAdmission._for_test(
                accepted=False,
                level="H0",
                reason_codes=("MISSING_VERSION",),
                identity={},
            ),
            frame_source=source,
            profile=object(),
        )
    with pytest.raises(ReplayInputError, match="CONFIG_MISMATCH"):
        _test_service(backend).run(
            admission=_admission("H1", group_identity="other"),
            frame_source=source,
            profile=object(),
        )
    assert backend.reset_counts == {0: 0, 1: 0, 2: 0}


def test_host_loop_limit_is_a_hard_failure():
    backend = _FakeBackend({0: ["ACCEPT"]})
    source = StageFrameSource("g1", {0: (_frame("s0", 1),)})
    with pytest.raises(ReplayRuntimeError, match="HOST_LOOP_LIMIT"):
        _test_service(backend).run(
            admission=_admission(),
            frame_source=source,
            profile=object(),
            options=ReplayOptions(host_step_limit=1),
        )


@pytest.mark.parametrize("grade", ["T1", "V1", "F1"])
def test_for_test_cannot_map_fake_backend_to_performance_grade(grade: str):
    with pytest.raises(ReplayInputError, match="TEST_EVIDENCE_GRADE_FORBIDDEN"):
        _admission(grade)


def test_fake_backend_accepts_only_for_test_proof():
    backend = _FakeBackend({0: ["ACCEPT"]})
    source = StageFrameSource("g1", {0: (_frame("s0", 1),)})
    legacy_synthetic = ReplayAdmission._from_verified_report(
        accepted=True,
        level="SYNTHETIC",
        identity=dict(_admission().identity),
    )

    with pytest.raises(ReplayInputError, match="TEST_ADMISSION_PROOF_REQUIRED"):
        _test_service(backend).run(
            admission=legacy_synthetic,
            frame_source=source,
            profile=object(),
        )
    assert backend.controller_reset_calls == 0


def test_production_reverification_fails_before_any_backend_call(
    monkeypatch: pytest.MonkeyPatch,
):
    backend = _FakeBackend({0: ["ACCEPT"]})
    monkeypatch.setattr(abi12_module, "Abi12Runtime", _FakeBackend)
    service = TofReplayService(backend)
    admission = _admission()
    object.__setattr__(admission, "_proof", admission._verified_proof_token())
    calls: list[ReplayAdmission] = []

    def reject_tampered(actual: ReplayAdmission):
        calls.append(actual)
        raise ReplayInputError("PROOF_INTEGRITY_INVALID: tampered before DLL")

    monkeypatch.setattr(
        admission_bridge_module, "reverify_replay_admission", reject_tampered
    )
    source = StageFrameSource("g1", {0: (_frame("s0", 1),)})

    with pytest.raises(ReplayInputError, match="PROOF_INTEGRITY_INVALID"):
        service.run(
            admission=admission,
            frame_source=source,
            profile=object(),
        )
    assert calls == [admission]
    assert backend.controller_reset_calls == 0
    assert backend.canonicalized == []
    assert backend.reset_counts == {0: 0, 1: 0, 2: 0}


def test_replay_run_result_deep_freezes_artifact_and_manifest_identity():
    result = ReplayRunResult(
        runtime_identity={"dll": {"sha256": "A" * 64}},
        admission_level="SYNTHETIC",
        admission_identity={"capture_sequence": {0: [1]}},
        admission_artifact_identity={
            "canonical_sha256": "B" * 64,
            "capture_ids": ["capture-1"],
        },
        dataset_manifest_identity={
            "canonical_sha256": "C" * 64,
            "capture_ids": ["capture-1"],
        },
        profile_binding_identity={"applied": {"version": 7}},
        final_controller=ControllerSnapshot(
            state=ControllerState.DONE, current_stage=0, done=True
        ),
        trace=(),
        consumed_frames={0: 1},
        pipeline_steps=1,
        evidence_scope="CONTROL_AND_INTERFACE_ONLY",
    )

    with pytest.raises(TypeError):
        result.admission_artifact_identity["canonical_sha256"] = "changed"  # type: ignore[index]
    with pytest.raises(TypeError):
        result.dataset_manifest_identity["capture_ids"][0] = "changed"  # type: ignore[index]
    with pytest.raises(TypeError):
        result.runtime_identity["dll"]["sha256"] = "changed"  # type: ignore[index]
