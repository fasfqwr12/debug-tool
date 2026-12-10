"""ABI 12 高层后端的边界契约测试。

本文件只验证真实 DLL 握手、ctypes 输入边界、失败状态传播、对象生命周期和
Trace 结构快照。零初始化结构或合成 Trace 只证明接口/状态机契约，不证明测距
精度、覆盖、T1/V1/F1，也不连接设备、烧录或写入任何持久化介质。
"""

from __future__ import annotations

import ctypes
import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from core.tof_platform import abi12
from core.tof_platform.replay_service import ControllerEvent, ReplayOptions


REAL_PUBLIC_DLL = Path("E:/tof/ruanjianshenzhenxuexi/tof-ranging-core/build/bin/tof_ranging_core.dll")


@pytest.fixture(scope="module")
def real_dll_path() -> Path:
    if not REAL_PUBLIC_DLL.is_file():
        pytest.fail(f"ABI 12 真实公共 DLL 不存在: {REAL_PUBLIC_DLL}", pytrace=False)
    return REAL_PUBLIC_DLL.resolve()


@pytest.fixture(scope="module")
def runtime(real_dll_path: Path) -> abi12.Abi12Runtime:
    digest = hashlib.sha256(real_dll_path.read_bytes()).hexdigest().upper()
    return abi12.Abi12Runtime.load_for_testing(
        real_dll_path, expected_sha256=digest
    )


def _zero_profile() -> abi12.TofRangingProfile:
    return abi12.TofRangingProfile()


def _zero_frame() -> abi12.TofStageFrame:
    return abi12.TofStageFrame()


def _zero_bundle() -> abi12.TofDbFrameBundle:
    return abi12.TofDbFrameBundle()


def _bytes(value: Any) -> bytes:
    return ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))


def _options_values() -> dict[str, int]:
    options = ReplayOptions()
    return {
        "execution_mode": options.execution_mode,
        "forced_stage": options.forced_stage,
        "target_mode": options.target_mode,
        "target_scope": options.target_scope,
        "max_transitions": options.max_transitions,
        "max_reprocess_per_frame": options.max_reprocess_per_frame,
        "timeout_ms": options.timeout_ms,
    }


def test_real_dll_handshake_exposes_abi12_identity(runtime: abi12.Abi12Runtime) -> None:
    assert runtime.identity["abi_version"] == 12
    assert runtime.identity["profile_schema_version"] == 8
    assert runtime.identity["feature_schema_version"] == 7
    assert runtime.identity["trace_schema_version"] == 6
    assert runtime.identity["frame_schema_version"] == 2
    assert runtime.identity["max_samples"] == 2700
    assert runtime.identity["max_candidates"] == 8
    assert runtime.identity["max_trace_steps"] == 16
    assert runtime.identity["max_accum_tracks"] == 8
    assert set(abi12.Abi12Runtime.REQUIRED_EXPORTS) <= set(
        name
        for name in abi12.Abi12Runtime.REQUIRED_EXPORTS
        if hasattr(runtime.unsafe_test_library(), name)
    )


def test_reset_reports_real_dll_rejection_for_incomplete_profile(
    runtime: abi12.Abi12Runtime,
) -> None:
    _session, snapshot = runtime.controller_reset(_zero_profile(), ReplayOptions())

    assert snapshot.status != 0
    assert snapshot.done is False
    assert snapshot.state == 255
    assert int(snapshot.result.target_valid) == 0


def test_step_reports_real_dll_rejection_after_failed_reset(
    runtime: abi12.Abi12Runtime,
) -> None:
    session, reset_snapshot = runtime.controller_reset(_zero_profile(), ReplayOptions())
    step_snapshot = runtime.controller_step(session, ControllerEvent.ADVANCE, 0)

    assert reset_snapshot.status != 0
    assert step_snapshot.status != 0
    assert step_snapshot.done is False


def test_get_trace_propagates_real_dll_failure_as_abi12_call_error(
    runtime: abi12.Abi12Runtime,
) -> None:
    session, _snapshot = runtime.controller_reset(_zero_profile(), ReplayOptions())

    with pytest.raises(abi12.Abi12CallError, match="RangeTrace"):
        runtime.get_trace(session)


def test_reset_does_not_mutate_profile_or_options(
    runtime: abi12.Abi12Runtime,
) -> None:
    profile = _zero_profile()
    options = ReplayOptions()
    profile_before = _bytes(profile)
    options_before = tuple(getattr(options, name) for name in _options_values())

    runtime.controller_reset(profile, options)

    assert _bytes(profile) == profile_before
    assert tuple(getattr(options, name) for name in _options_values()) == options_before


def test_rejected_step_does_not_mutate_frame_input(
    runtime: abi12.Abi12Runtime,
) -> None:
    session, _snapshot = runtime.controller_reset(_zero_profile(), ReplayOptions())
    frame = _zero_frame()
    frame_before = _bytes(frame)

    runtime.controller_step(session, ControllerEvent.FRAME_ACQUIRED, 0, frame=frame)

    assert _bytes(frame) == frame_before


def test_controller_session_keeps_profile_wrapper_and_nested_anchors_alive(
    runtime: abi12.Abi12Runtime,
) -> None:
    anchor = object()
    raw_profile = _zero_profile()
    wrapper = SimpleNamespace(profile=raw_profile, keepalive=(anchor,))

    session, _snapshot = runtime.controller_reset(wrapper, ReplayOptions())

    assert session.profile is raw_profile
    assert session.keepalive[0] is wrapper
    assert session.keepalive[1] is anchor


def test_database_stage_wrapper_normalizes_and_retains_keepalive() -> None:
    anchor = object()
    record = abi12.Abi12DatabaseStageFrame(_zero_bundle(), 1, [anchor])

    assert record.stage_id == 1
    assert record.keepalive == (anchor,)


@pytest.mark.parametrize(
    ("field", "bad_value"),
    (
        ("execution_mode", -1),
        ("execution_mode", 256),
        ("forced_stage", 256),
        ("max_transitions", -1),
        ("max_transitions", 1 << 16),
        ("max_reprocess_per_frame", 1 << 16),
        ("timeout_ms", -1),
        ("timeout_ms", 1 << 32),
    ),
)
def test_controller_reset_rejects_uint_overflow_before_native_call(
    runtime: abi12.Abi12Runtime, field: str, bad_value: int
) -> None:
    values = _options_values()
    values[field] = bad_value
    options = SimpleNamespace(**values)

    with pytest.raises(ValueError, match=field):
        runtime.controller_reset(_zero_profile(), options)


@pytest.mark.parametrize(
    ("event", "elapsed_ms"),
    ((-1, 0), (256, 0), (int(ControllerEvent.ADVANCE), -1), (int(ControllerEvent.ADVANCE), 1 << 32)),
)
def test_controller_step_rejects_uint_overflow_before_native_call(
    runtime: abi12.Abi12Runtime, event: int, elapsed_ms: int
) -> None:
    session, _snapshot = runtime.controller_reset(_zero_profile(), ReplayOptions())

    with pytest.raises(ValueError):
        runtime.controller_step(session, event, elapsed_ms)


@pytest.mark.parametrize("stage_id", (-1, 3, 256))
def test_accumulator_reset_rejects_invalid_stage_uint(
    runtime: abi12.Abi12Runtime, stage_id: int
) -> None:
    with pytest.raises(ValueError):
        runtime.reset_accumulator(_zero_profile(), stage_id)


def test_uint_checker_rejects_non_integer_type() -> None:
    with pytest.raises(TypeError, match="必须是整数"):
        abi12.Abi12Runtime._checked_uint("elapsed_ms", "10", 32)


@pytest.mark.parametrize(
    ("method", "args", "message"),
    (
        ("controller_reset", (object(), ReplayOptions()), "TofRangingProfile"),
        ("controller_step", (object(), ControllerEvent.ADVANCE, 0), "Abi12ControllerSession"),
        ("canonicalize", (object(),), "Abi12DatabaseStageFrame"),
    ),
)
def test_high_level_type_errors_are_explicit(
    runtime: abi12.Abi12Runtime, method: str, args: tuple[Any, ...], message: str
) -> None:
    with pytest.raises(TypeError, match=message):
        getattr(runtime, method)(*args)


def test_database_call_failure_preserves_bundle_and_raises_abi12_call_error(
    runtime: abi12.Abi12Runtime,
) -> None:
    bundle = _zero_bundle()
    record = abi12.Abi12DatabaseStageFrame(bundle, 0)
    before = _bytes(bundle)

    with pytest.raises(abi12.Abi12CallError, match="FrameBundle"):
        runtime.canonicalize(record)

    assert _bytes(bundle) == before


def test_accumulator_reset_propagates_real_dll_failure(
    runtime: abi12.Abi12Runtime,
) -> None:
    with pytest.raises(abi12.Abi12CallError, match="累加器复位失败"):
        runtime.reset_accumulator(_zero_profile(), 0)


def test_missing_dll_is_identity_error_without_native_loading() -> None:
    with pytest.raises(abi12.Abi12IdentityError, match="不存在"):
        abi12.Abi12Runtime.load("E:/does-not-exist/tof_ranging_core.dll")


def test_loader_oserror_is_wrapped_as_identity_error(
    real_dll_path: Path,
) -> None:
    def blocked_loader(_path: str) -> Any:
        raise OSError("loader blocked for offline boundary test")

    with pytest.raises(abi12.Abi12IdentityError, match="无法加载公共 DLL"):
        abi12.Abi12Runtime.load(real_dll_path, loader=blocked_loader)


class _TraceFunction:
    argtypes: Any = None
    restype: Any = None

    def __call__(self, _context: Any, trace_pointer: Any) -> int:
        trace = ctypes.cast(
            trace_pointer, ctypes.POINTER(abi12.TofRangeTrace)
        ).contents
        trace.struct_size = ctypes.sizeof(abi12.TofRangeTrace)
        trace.trace_schema_version = abi12.TOF_RANGING_TRACE_SCHEMA_VERSION
        trace.step_count = 1
        trace.capacity = abi12.TOF_RANGING_MAX_TRACE_STEPS
        trace.overflowed = 0
        trace.steps[0].sequence = 9
        trace.steps[0].stage_id = 2
        trace.steps[0].status = -18
        return 0


def test_trace_snapshot_preserves_fixed_capacity_and_failure_fact() -> None:
    runtime = object.__new__(abi12.Abi12Runtime)
    runtime._lib = SimpleNamespace(tof_range_controller_get_trace=_TraceFunction())
    runtime._allow_unsafe_test_profiles = True
    session = abi12.Abi12ControllerSession(
        abi12.TofRangeControllerContext(), abi12.TofRangingProfile()
    )

    trace = runtime.get_trace(session)

    assert isinstance(trace, abi12.TofRangeTrace)
    assert trace.struct_size == ctypes.sizeof(abi12.TofRangeTrace)
    assert trace.trace_schema_version == 6
    assert trace.step_count == 1
    assert trace.capacity == 16
    assert trace.overflowed == 0
    assert trace.steps[0].sequence == 9
    assert trace.steps[0].stage_id == 2
    assert trace.steps[0].status == -18
