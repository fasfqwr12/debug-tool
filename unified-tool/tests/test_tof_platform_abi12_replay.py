"""真实 ABI 12 公共 C 的三段合成回放契约测试。

合成波形只用于走通 Profile、三段事务、Canonicalizer、StagePipeline、
Controller 和 Trace 接口；本文件不把合成输入解释为精度、覆盖或 T1/V1/F1
证据，也不在 Python 中复制找峰、判真、目标选择、距离或跳段算法。
"""

from __future__ import annotations

import ctypes
import hashlib
from dataclasses import replace
from pathlib import Path
from typing import Mapping

import pytest

from core.tof_platform import abi12
from core.tof_platform.frame_contract import (
    FRAME_SCHEMA_VERSION,
    BundleStatus,
    DatasetRole,
    FrameBundleRecord,
    FrameEnvelopeRecord,
    MetadataPrefixLayout,
    SourceKind,
    StageConfigRecord,
    StageId,
    StageSlot,
    SlotStatus,
    VersionChain,
    WaveformSemantics,
)
from core.tof_platform.frame_marshalling import marshal_database_frame_bundle
from core.tof_platform.runtime_profile_materializer import (
    RuntimeProfileHandle,
    materialize_runtime_profile,
)
from core.tof_platform.replay_service import (
    ControllerState,
    ReplayAdmission,
    ReplayInputError,
    ReplayOptions,
    StageFrameSource,
    TofReplayService,
)
from tests.tof_platform_abi12_fixtures import (
    build_frame_bundle_fixture,
    build_profile_fixture,
)
from tests.tof_platform_abi12_multiframe_fixtures import (
    MULTIFRAME_ACCUMULATIONS,
    build_multiframe_fixture,
    replay_multiframe_with_real_dll,
)
from tests.tof_platform_runtime_profile_fixtures import (
    build_complete_profile_content_fixture,
)


REAL_PUBLIC_DLL = Path(
    "E:/tof/ruanjianshenzhenxuexi/tof-ranging-core/build/bin/tof_ranging_core.dll"
)

PROFILE_VERSION = 17
REPLAY_ACCUMULATIONS = (1, 2, 3, 4, 5, 6, 7, 8)
# 这些值代表夹具中显式记录的采集事实，刻意非连续，禁止按阶段或数组位置生成。
REPLAY_CAPTURE_SEQUENCES = {
    StageId.S0: (101, 307, 509, 701, 907, 1103, 1301, 1601),
    StageId.S1: (4097, 4357, 4621, 4903, 5209, 5521, 5861, 6203),
    StageId.S2: (65539, 65789, 66047, 66301, 66569, 66821, 67087, 67349),
}


@pytest.fixture(scope="module")
def runtime() -> abi12.Abi12Runtime:
    """加载精确的正式 DLL；测试不触碰设备、Flash 或数据库。"""

    if not REAL_PUBLIC_DLL.is_file():
        pytest.fail(f"ABI 12 真实公共 DLL 不存在: {REAL_PUBLIC_DLL}", pytrace=False)
    digest = hashlib.sha256(REAL_PUBLIC_DLL.read_bytes()).hexdigest()
    return abi12.Abi12Runtime.load_for_testing(
        REAL_PUBLIC_DLL, expected_sha256=digest
    )


def _bytes(value: ctypes.Structure) -> bytes:
    return ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))


def _current_multiframe_fixture() -> tuple[RuntimeProfileHandle, object]:
    """让完整递归回放与单事务回放使用同一份现行 PWV1 配方。"""

    handle = materialize_runtime_profile(
        build_complete_profile_content_fixture(max_retries=0)
    )
    baseline = build_profile_fixture()
    baseline.profile = handle.ctypes_profile
    return handle, build_multiframe_fixture(baseline)


def _contract_bundle() -> tuple[RuntimeProfileHandle, FrameBundleRecord]:
    """把现有 ABI fixture 映射成严格的只读 FrameBundleRecord。

    真正的样本和阶段字段仍来自现有夹具；本函数只做契约字段编组，
    不从波形数值推导任何算法结论。
    """

    profile = materialize_runtime_profile(
        build_complete_profile_content_fixture(max_retries=0)
    )
    baseline = build_profile_fixture()
    baseline.profile = profile.ctypes_profile
    fixture = build_frame_bundle_fixture(baseline)
    hardware_hash = bytes(fixture.bundle.hardware_param_set_id).hex()
    profile_hash = bytes(profile.ctypes_profile.profile_hash).hex()
    version = VersionChain(
        "synthetic-device", "synthetic-mcu", "hw-synthetic",
        "mcu-synthetic", "fpga-synthetic", "protocol-12",
        "host-test", "public-c-test", "C" * 64,
    )
    slots: list[StageSlot] = []
    for stage in range(3):
        stage_id = StageId(stage)
        capture_sequence = REPLAY_CAPTURE_SEQUENCES[stage_id][0]
        source = fixture.waveform_fixture.samples[stage]
        source_frame = fixture.waveform_fixture.frames[stage]
        config = profile.ctypes_profile.stage_configs[stage]
        stage_config = StageConfigRecord(
            stage_id=stage_id,
            profile_version=PROFILE_VERSION,
            stage_config_hash=bytes(config.stage_config_hash).hex(),
            tuning_mode="FREQUENCY",
            frequency_low_hz=int(config.frequency_low_hz),
            frequency_high_hz=int(config.frequency_high_hz),
            frequency_set_hz=int(config.frequency_set_hz),
            frequency_set_control_code=int(config.frequency_set_control_code),
            ld_setpoint_mv=int(config.ld_setpoint_mv),
            apd_setpoint_mv=int(config.apd_setpoint_mv),
            tx_pulse_width_code=0,
            accumulation_budget=int(config.accumulation_budget),
            wave_sample_count=128,
            sample_window_start_bins=0,
            physical_bin_offset_q16=0,
            delay_q16_bins=0,
            sample_period_ps=int(config.sample_period_ps),
            frequency_low_control_code=int(config.frequency_low_control_code),
            frequency_high_control_code=int(config.frequency_high_control_code),
            accumulation_lower=int(config.accumulation_lower),
            threshold_judge_count=int(config.threshold_judge_count),
            pre_threshold_code=int(config.pre_threshold_code),
            stream_segment_accumulation=int(config.stream_segment_accumulation),
            stream_segment_count=int(config.stream_segment_count),
            ld_applied_code=int(config.ld_applied_code),
            apd_applied_code=int(config.apd_applied_code),
        )
        slots.append(StageSlot(
            stage_id, SlotStatus.CAPTURED, FrameEnvelopeRecord(
                schema_version=FRAME_SCHEMA_VERSION,
                experiment_id="synthetic-experiment",
                recipe_id="synthetic-recipe",
                truth_group_id="synthetic-group",
                capture_id=f"synthetic-capture-{capture_sequence}",
                capture_sequence=capture_sequence,
                repeat_id="synthetic-repeat",
                dataset_role=DatasetRole.SYNTHETIC,
                source_kind=SourceKind.SYNTHETIC,
                hardware_param_set_id=hardware_hash,
                profile_hash=profile_hash,
                version=version,
                stage_config=stage_config,
                forced_stage=True,
                range_mode="AUTOMATIC",
                target_mode="BEST",
                environment_mode="NONE",
                waveform_semantics=WaveformSemantics.RAW_SUM,
                metadata_prefix_layout=MetadataPrefixLayout.NONE,
                actual_accumulation=1,
                actual_frequency_hz=int(config.frequency_set_hz),
                actual_frequency_control_code=int(config.frequency_set_control_code),
                wave_u16=tuple(int(source[index]) for index in range(128)),
                wave_crc32=0,
                acquisition_complete=True,
                truth_mm=None,
                reflectance_percent=None,
                temperature_millic=int(source_frame.temperature_mdeg_c),
                labels={"session_id": "SYNTHETIC-ABI12-PWV1-SESSION"},
                # 这些值来自同一合成采集帧，不从 Profile 设定值反推。
                actual_ld_feedback_mv=int(source_frame.ld_feedback_mv),
                actual_apd_feedback_mv=int(source_frame.apd_feedback_mv),
                actual_window_bins=int(source_frame.sample_window_start_bins),
                actual_coordinate_offset_q16=int(source_frame.physical_bin_offset_q16),
                actual_delay_q16=int(source_frame.delay_q16_bins),
                acquisition_flags=int(source_frame.acquisition_flags),
            )))
    bundle = FrameBundleRecord(
        schema_version=FRAME_SCHEMA_VERSION,
        experiment_id="synthetic-experiment",
        truth_group_id="synthetic-group",
        repeat_id="synthetic-repeat",
        dataset_role=DatasetRole.SYNTHETIC,
        hardware_param_set_id=hardware_hash,
        profile_hash=profile_hash,
        bundle_status=BundleStatus.COMMITTED,
        slots=tuple(slots),
    )
    return profile, bundle


def _marshal_replay_frame(
    bundle: FrameBundleRecord, stage: StageId, snapshot_index: int
) -> abi12.Abi12DatabaseStageFrame:
    """先把显式采集事实写入 FrameEnvelope，再交给生产 marshaller。"""

    if not 0 <= snapshot_index < len(REPLAY_ACCUMULATIONS):
        raise IndexError("snapshot_index 超出显式夹具范围")
    accumulation = REPLAY_ACCUMULATIONS[snapshot_index]
    slots: list[StageSlot] = []
    for slot in bundle.slots:
        assert slot.frame is not None
        capture_sequence = REPLAY_CAPTURE_SEQUENCES[slot.stage_id][snapshot_index]
        frame = replace(
            slot.frame,
            capture_id=f"synthetic-capture-{capture_sequence}",
            capture_sequence=capture_sequence,
            actual_accumulation=accumulation,
        )
        slots.append(replace(slot, frame=frame))
    snapshot_bundle = replace(bundle, slots=tuple(slots))
    return marshal_database_frame_bundle(snapshot_bundle, stage)


def _records(
    bundle: FrameBundleRecord,
) -> dict[int, tuple[abi12.Abi12DatabaseStageFrame, ...]]:
    """构造三段显式帧序列，身份全部来自 FrameEnvelope/marshaller。"""

    return {
        stage: tuple(
            _marshal_replay_frame(bundle, StageId(stage), snapshot_index)
            for snapshot_index in range(len(REPLAY_ACCUMULATIONS))
        )
        for stage in range(3)
    }


def _admission(
    records: Mapping[int, tuple[abi12.Abi12DatabaseStageFrame, ...]],
) -> ReplayAdmission:
    """按真实帧身份签发带 proof 的测试准入，禁止手写另一套身份。"""

    first = next(record for stage_records in records.values() for record in stage_records)
    return ReplayAdmission._from_verified_report(
        accepted=True,
        level="SYNTHETIC",
        identity={
            "session_id": first.session_id,
            "truth_group_id": first.truth_group_id,
            "repeat_id": first.repeat_id,
            "profile_hash": first.profile_hash,
            "profile_version": first.profile_version,
            "hardware_param_set_id": first.hardware_param_set_id,
            "version": first.version,
            "capture_id_by_stage": {
                stage: tuple(record.capture_id for record in stage_records)
                for stage, stage_records in records.items()
            },
            "capture_sequence": {
                stage: tuple(record.capture_sequence for record in stage_records)
                for stage, stage_records in records.items()
            },
        },
    )


def test_real_dll_profile_reset_and_three_stage_canonicalize_are_read_only(runtime):
    profile, bundle = _contract_bundle()
    raw_profile = profile.ctypes_profile
    before = _bytes(raw_profile)
    session, snapshot = runtime.controller_reset(profile, ReplayOptions())

    assert snapshot.status == 0
    assert snapshot.state is ControllerState.INIT
    assert snapshot.done is False
    assert _bytes(raw_profile) == before

    canonical = []
    for stage in range(3):
        marshalled = _marshal_replay_frame(bundle, StageId(stage), 0)
        for raw_stage in range(3):
            stage_config = marshalled.bundle.stages[raw_stage].stage_config
            assert stage_config.schema_version == abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
            assert stage_config.profile_version == PROFILE_VERSION
        frame_before = _bytes(marshalled.bundle)
        result = runtime.canonicalize(marshalled)
        canonical.append(result)
        assert result.frame.stage_id == stage
        assert result.frame.sample_word_count == 128
        assert _bytes(marshalled.bundle) == frame_before
    assert [item.frame.stage_id for item in canonical] == [0, 1, 2]
    assert session.profile is raw_profile


def test_complete_three_stage_replay_uses_atomic_pipeline_output_and_controller_trace(runtime):
    profile, bundle = _contract_bundle()
    records = _records(bundle)
    result = TofReplayService(runtime).run(
        admission=_admission(records),
        frame_source=StageFrameSource(bundle.truth_group_id, records),
        profile=profile,
        options=ReplayOptions(host_step_limit=256),
    )

    assert result.evidence_scope == "CONTROL_AND_INTERFACE_ONLY"
    assert result.final_controller.done is True
    assert result.final_controller.state is ControllerState.DONE
    assert result.final_controller.status == 0
    assert result.pipeline_steps >= 1
    assert all(count >= 1 for count in result.consumed_frames.values())

    trace = result.trace
    assert trace.trace_schema_version == abi12.TOF_RANGING_TRACE_SCHEMA_VERSION
    assert trace.capacity == abi12.TOF_RANGING_MAX_TRACE_STEPS
    assert trace.overflowed == 0
    assert trace.step_count == result.final_controller.trace_step_count
    for index in range(trace.step_count):
        step = trace.steps[index]
        assert step.sequence == index
        assert step.status == 0


def test_real_dll_multiframe_replay_consumes_three_explicit_snapshots_per_stage(runtime):
    """三段都以 1→2→3 累加封顶后后跳，且不得为重采借用旧帧。"""

    handle, fixture = _current_multiframe_fixture()
    result = replay_multiframe_with_real_dll(runtime, fixture)
    handle.assert_integrity()

    assert result.final_controller.done is True
    assert result.final_controller.state is ControllerState.DONE
    assert result.final_controller.status == 0
    assert dict(result.consumed_frames) == {0: 3, 1: 3, 2: 3}
    assert result.pipeline_steps == 9
    assert result.evidence_scope == "CONTROL_AND_INTERFACE_ONLY"
    assert tuple(MULTIFRAME_ACCUMULATIONS) == (1, 2, 3)


def test_missing_stage_frame_is_rejected_without_borrowing_or_native_replay(runtime):
    profile, bundle = _contract_bundle()
    records = {0: (_marshal_replay_frame(bundle, StageId.S0, 0),)}
    source = StageFrameSource(
        bundle.truth_group_id,
        records,
    )
    with pytest.raises(ReplayInputError, match="DATA_MISSING"):
        TofReplayService(runtime).run(
            admission=_admission(records),
            frame_source=source,
            profile=profile,
            options=ReplayOptions(host_step_limit=32),
        )
    assert dict(source.consumed()) == {0: 1}


def test_invalid_committed_transaction_is_rejected_before_canonicalize(runtime):
    profile, bundle = _contract_bundle()
    incomplete = replace(bundle, slots=bundle.slots[:2])
    with pytest.raises(Exception):
        marshal_database_frame_bundle(incomplete, StageId.S0)
