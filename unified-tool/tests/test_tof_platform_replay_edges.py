from __future__ import annotations

import pytest

from core.tof_platform.replay_service import (
    ControllerEvent,
    ControllerSnapshot,
    ControllerState,
    PipelineSnapshot,
    ReplayAdmission,
    ReplayInputError,
    ReplayOptions,
    ReplayRuntimeError,
    StageFrameSource,
    TofReplayService,
)


PROFILE_VERSION = 7


def _snapshot(
    state: ControllerState,
    *,
    stage: int = 0,
    status: int = 0,
    reason: int = 0,
) -> ControllerSnapshot:
    return ControllerSnapshot(
        state=state,
        current_stage=stage,
        status=status,
        reason=reason,
        done=state == ControllerState.DONE,
    )


def _admission(group_identity: str = "group-1") -> ReplayAdmission:
    return ReplayAdmission._for_test(
        accepted=True,
        level="SYNTHETIC",
        identity={
            "truth_group_id": group_identity,
            "repeat_id": "repeat-1",
            "profile_hash": "profile-1",
            "profile_version": PROFILE_VERSION,
            "hardware_param_set_id": "hardware-1",
            "version": "version-1",
            "capture_id_by_stage": {0: ("capture-1",)},
            "capture_sequence": {0: (1,)},
        },
    )


def _frame(
    payload: str,
    capture_sequence: int,
    group_identity: str = "group-1",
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


class _ScriptedBackend:
    """只返回预设公共状态，不复制任何波形或跳段算法。"""

    def __init__(
        self,
        *,
        reset_snapshot: ControllerSnapshot | None = None,
        step_snapshots: tuple[ControllerSnapshot, ...] = (),
        pipeline_snapshot: PipelineSnapshot | None = None,
    ) -> None:
        self._reset_snapshot = reset_snapshot or _snapshot(
            ControllerState.INIT, stage=255
        )
        self._step_snapshots = list(step_snapshots)
        self._pipeline_snapshot = pipeline_snapshot or PipelineSnapshot(
            raw_output={"scripted": True}, accumulation_updated=False
        )
        self.identity = {"abi_version": 12, "dll_sha256": "E" * 64}
        self.reset_calls = 0
        self.step_events: list[ControllerEvent] = []
        self.analyze_calls = 0

    def controller_reset(self, profile, options):
        self.reset_calls += 1
        return self, self._reset_snapshot

    def controller_step(
        self, controller, event, elapsed_ms, *, frame=None, pipeline=None
    ):
        self.step_events.append(event)
        if self._step_snapshots:
            return self._step_snapshots.pop(0)
        return self._reset_snapshot

    def canonicalize(self, frame_record):
        return ("canonical", frame_record)

    def reset_accumulator(self, profile, stage_id):
        return {"stage_id": stage_id}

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
        self.analyze_calls += 1
        return self._pipeline_snapshot

    def get_trace(self, controller):
        return ()


def _backend_reaching_analysis(pipeline: PipelineSnapshot) -> _ScriptedBackend:
    return _ScriptedBackend(
        step_snapshots=(
            _snapshot(ControllerState.DISPATCH, stage=255),
            _snapshot(ControllerState.STAGE_PREPARE, stage=0),
            _snapshot(ControllerState.STAGE_ACQUIRE, stage=0),
            _snapshot(ControllerState.STAGE_ANALYZE, stage=0),
        ),
        pipeline_snapshot=pipeline,
    )


def _test_service(backend):
    return TofReplayService._for_test_backend(backend)


@pytest.mark.parametrize("stage_id", (-1, 3, 255))
def test_frame_source_rejects_illegal_stage(stage_id):
    with pytest.raises(ReplayInputError, match=rf"非法阶段: {stage_id}"):
        StageFrameSource("group-1", {stage_id: ("frame",)})


def test_frame_source_rejects_empty_explicit_sequence():
    with pytest.raises(ReplayInputError, match="阶段 S1 的显式帧序列为空"):
        StageFrameSource("group-1", {1: ()})


def test_frame_source_exhaustion_is_a_hard_data_missing_failure():
    source = StageFrameSource("group-1", {0: (_frame("only-frame", 1),)})

    assert source.take(0)["payload"] == "only-frame"
    with pytest.raises(ReplayInputError, match=r"DATA_MISSING:.*S0.*第 2 个"):
        source.take(0)
    assert dict(source.consumed()) == {0: 1}


def test_frame_source_does_not_modify_the_input_frame_sequence():
    first = _frame("capture-a", 1)
    second = _frame("capture-b", 2)
    records = [first, second]
    original = tuple(records)
    source = StageFrameSource("group-1", {0: records})

    assert source.take(0) is first
    assert source.take(0) is second
    assert records == list(original)
    assert records[0] is first
    assert records[1] is second


def test_group_identity_conflict_stops_before_controller_reset():
    backend = _ScriptedBackend()
    source = StageFrameSource("group-1", {0: (_frame("frame", 1),)})

    with pytest.raises(ReplayInputError, match="CONFIG_MISMATCH"):
        _test_service(backend).run(
            admission=_admission("other-group"),
            frame_source=source,
            profile=object(),
        )

    assert backend.reset_calls == 0
    assert dict(source.consumed()) == {0: 0}


def test_pipeline_update_without_next_context_is_a_hard_failure():
    backend = _backend_reaching_analysis(
        PipelineSnapshot(
            raw_output={"scripted": True},
            accumulation_updated=True,
            next_accum_context=None,
        )
    )
    source = StageFrameSource("group-1", {0: (_frame("frame", 1),)})

    with pytest.raises(ReplayRuntimeError, match="ACCUM_STATE_CONFLICT"):
        _test_service(backend).run(
            admission=_admission(), frame_source=source, profile=object()
        )

    assert backend.analyze_calls == 1
    assert ControllerEvent.ANALYSIS_READY not in backend.step_events
    assert dict(source.consumed()) == {0: 1}


def test_nonzero_controller_status_from_step_is_a_hard_failure():
    backend = _ScriptedBackend(
        step_snapshots=(
            _snapshot(
                ControllerState.DISPATCH, stage=255, status=17, reason=23
            ),
        )
    )
    source = StageFrameSource("group-1", {0: (_frame("frame", 1),)})

    with pytest.raises(
        ReplayRuntimeError, match=r"status=17, reason=23"
    ):
        _test_service(backend).run(
            admission=_admission(), frame_source=source, profile=object()
        )

    assert backend.step_events == [ControllerEvent.ADVANCE]
    assert dict(source.consumed()) == {0: 0}


def test_illegal_controller_state_from_step_is_a_hard_failure():
    invalid = ControllerSnapshot(state=99, current_stage=0)  # type: ignore[arg-type]
    backend = _ScriptedBackend(step_snapshots=(invalid,))
    source = StageFrameSource("group-1", {0: (_frame("frame", 1),)})

    with pytest.raises(ReplayRuntimeError, match="非法状态: 99"):
        _test_service(backend).run(
            admission=_admission(), frame_source=source, profile=object()
        )

    assert backend.step_events == [ControllerEvent.ADVANCE]
    assert dict(source.consumed()) == {0: 0}


def test_host_loop_limit_stops_a_controller_that_never_advances():
    backend = _ScriptedBackend()
    source = StageFrameSource("group-1", {0: (_frame("frame", 1),)})

    with pytest.raises(ReplayRuntimeError, match="HOST_LOOP_LIMIT"):
        _test_service(backend).run(
            admission=_admission(),
            frame_source=source,
            profile=object(),
            options=ReplayOptions(host_step_limit=2),
        )

    assert backend.step_events == [
        ControllerEvent.ADVANCE,
        ControllerEvent.ADVANCE,
    ]
    assert dict(source.consumed()) == {0: 0}


def test_frame_source_requires_complete_transaction_identity():
    with pytest.raises(ReplayInputError, match="FRAME_IDENTITY_INCOMPLETE"):
        StageFrameSource("group-1", {0: ({"payload": "missing"},)})


def test_frame_source_rejects_same_object_in_two_slots():
    frame = _frame("duplicate", 1)
    with pytest.raises(ReplayInputError, match="FRAME_REUSED"):
        StageFrameSource("group-1", {0: (frame,), 1: (frame,)})


def test_frame_source_rejects_distinct_objects_with_duplicate_capture_id():
    first = _frame("first-copy", 1, capture_id="capture-duplicate")
    second = _frame("second-copy", 2, capture_id="capture-duplicate")
    assert first is not second

    with pytest.raises(ReplayInputError, match=r"FRAME_REUSED:.*capture_id"):
        StageFrameSource("group-1", {0: (first, second)})


def test_admission_capture_sequence_must_match_each_stage():
    backend = _ScriptedBackend()
    source = StageFrameSource("group-1", {0: (_frame("frame", 2),)})
    with pytest.raises(ReplayInputError, match="capture_sequence"):
        _test_service(backend).run(
            admission=_admission(), frame_source=source, profile=object()
        )
    assert backend.reset_calls == 0
