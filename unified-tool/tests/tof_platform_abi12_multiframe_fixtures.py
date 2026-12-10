"""ABI 12 三快照三段 RAW_SUM 回放夹具。

本文件只构造接口和状态机测试输入：三份独立的 committed S0/S1/S2
FrameBundle 共用同一组、硬件参数和 Profile 身份；每个阶段的
actual_accumulation 为 1、2、3，RAW_SUM 样本按同一比例精确缩放。
合成数据不能证明精度、覆盖范围或 T1/V1/F1 资格。
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
from typing import Mapping

from core.tof_platform import abi12
from core.tof_platform.replay_service import (
    ReplayAdmission,
    ReplayOptions,
    ReplayRunResult,
    StageFrameSource,
    TofReplayService,
)

from tests.tof_platform_abi12_fixtures import (
    Abi12FrameBundleFixture,
    Abi12ProfileFixture,
    Abi12WaveformFixture,
    SAMPLE_COUNT,
    build_frame_bundle_fixture,
    build_profile_fixture,
    build_waveform_fixture,
)


MULTIFRAME_SNAPSHOT_COUNT = 3
MULTIFRAME_ACCUMULATIONS = (1, 2, 3)
MULTIFRAME_STAGE_COUNT = 3
MULTIFRAME_SESSION_ID = "SYNTHETIC-WIRE-V2-CONTROL-SESSION"


def _fill_unique_hash(target: ctypes.Array, seed: int) -> None:
    """写入稳定且唯一的二进制 capture_id。"""

    for index in range(len(target)):
        target[index] = (seed + index) & 0xFF


@dataclass(frozen=True)
class Abi12MultiFrameFixture:
    """三份独立 committed bundle 及其完整 ctypes 生命周期锚点。"""

    profile_fixture: Abi12ProfileFixture
    bundles: tuple[Abi12FrameBundleFixture, ...]

    @property
    def profile(self) -> abi12.TofRangingProfile:
        """返回三份快照共同借用的 Profile。"""

        return self.profile_fixture.profile

    @property
    def group_identity(self) -> str:
        """返回 ReplayService 使用的稳定 truth_group_id 文本表示。"""

        return bytes(self.bundles[0].bundle.truth_group_id).hex()

    @property
    def keepalive(self) -> tuple[object, ...]:
        """固定 Profile、三份事务、样本数组和所有嵌套指针载荷。"""

        return (
            self.profile_fixture,
            *self.profile_fixture.keepalive,
            *self.bundles,
            *(item for bundle in self.bundles for item in bundle.keepalive),
        )

    def stage_records(self) -> Mapping[int, tuple[abi12.Abi12DatabaseStageFrame, ...]]:
        """按阶段返回三帧显式序列；每帧来自不同 committed bundle。"""

        records: dict[int, tuple[abi12.Abi12DatabaseStageFrame, ...]] = {}
        profile_hash = bytes(self.profile.profile_hash).hex()
        hardware_hash = bytes(self.bundles[0].bundle.hardware_param_set_id).hex()
        version = bytes(self.bundles[0].identities[0].version_chain_id).hex()
        for stage in range(MULTIFRAME_STAGE_COUNT):
            stage_records: list[abi12.Abi12DatabaseStageFrame] = []
            for bundle in self.bundles:
                record = bundle.database_stage(stage)
                identity = bundle.identities[stage]
                object.__setattr__(record, "truth_group_id", self.group_identity)
                object.__setattr__(record, "repeat_id", "synthetic-repeat")
                object.__setattr__(record, "profile_hash", profile_hash)
                object.__setattr__(
                    record,
                    "profile_version",
                    int(bundle.bundle.stages[stage].stage_config.profile_version),
                )
                object.__setattr__(record, "hardware_param_set_id", hardware_hash)
                object.__setattr__(record, "version", version)
                object.__setattr__(record, "capture_id", bytes(identity.capture_id).hex())
                object.__setattr__(
                    record,
                    "capture_sequence",
                    int(bundle.provenance[stage].capture_sequence),
                )
                object.__setattr__(record, "session_id", MULTIFRAME_SESSION_ID)
                stage_records.append(record)
            records[stage] = tuple(stage_records)
        return records

    def frame_source(self) -> StageFrameSource:
        """构造禁止跨组借帧或循环复用的 ReplayService 帧源。"""

        return StageFrameSource(self.group_identity, self.stage_records())


def _structure_bytes(value: ctypes.Structure) -> bytes:
    """读取 ctypes 结构的完整值，用于确认配置快照没有被悄然改写。"""

    return ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))


def _validate_profile_and_stage_config(
    fixture: Abi12MultiFrameFixture,
    bundle: Abi12FrameBundleFixture,
    stage: int,
) -> None:
    """确认每个 bundle 的 StageConfig 与唯一 Profile 身份完全一致。"""

    profile = fixture.profile_fixture.profile
    expected = profile.stage_configs[stage]
    actual = bundle.bundle.stages[stage].stage_config
    if int(profile.profile_version) != 17:
        raise AssertionError("Profile profile_version 必须保持为 17")
    if int(actual.schema_version) != abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION:
        raise AssertionError("StageConfig schema_version 必须为 8")
    if int(actual.profile_version) != int(profile.profile_version):
        raise AssertionError("StageConfig profile_version 与 Profile 不一致")
    if int(actual.stage_id) != stage or int(expected.stage_id) != stage:
        raise AssertionError("StageConfig stage_id 与 bundle 阶段不一致")
    if _structure_bytes(actual) != _structure_bytes(expected):
        raise AssertionError("bundle StageConfig 与 Profile 的配置快照不一致")


def _scale_raw_sum_samples(
    waveform: Abi12WaveformFixture,
    accumulation: int,
) -> None:
    """把每段基线的每炮样本按累计总量同比放大为 RAW_SUM。"""

    for stage, samples in enumerate(waveform.samples):
        for index in range(SAMPLE_COUNT):
            samples[index] *= accumulation
        frame = waveform.frames[stage]
        frame.waveform_semantics = abi12.TOF_WAVEFORM_RAW_SUM
        frame.actual_accumulation = accumulation
        frame.sample_words = ctypes.cast(samples, ctypes.POINTER(ctypes.c_uint16))
        frame.sample_word_count = SAMPLE_COUNT
        frame.wave_sample_count = SAMPLE_COUNT


def _rewrite_bundle_identity(
    fixture: Abi12FrameBundleFixture,
    *,
    snapshot_index: int,
    group_id: bytes,
    hardware_id: bytes,
) -> None:
    """为一份独立事务写入唯一采集身份并同步嵌套结构副本。"""

    fixture.bundle.truth_group_id[:] = group_id
    fixture.bundle.hardware_param_set_id[:] = hardware_id
    for stage in range(MULTIFRAME_STAGE_COUNT):
        identity = fixture.identities[stage]
        _fill_unique_hash(identity.capture_id, 0x10 + snapshot_index * 16 + stage)
        identity.truth_group_id[:] = group_id
        _fill_unique_hash(identity.device_id, 0x20)
        _fill_unique_hash(identity.version_chain_id, 0x30)
        _fill_unique_hash(identity.build_id, 0x50)
        identity.hardware_param_set_id[:] = hardware_id

        provenance = fixture.provenance[stage]
        provenance.capture_sequence = snapshot_index * MULTIFRAME_STAGE_COUNT + stage + 1
        provenance.acquisition_complete = 1

        frame_input = fixture.inputs[stage]
        frame_input.identity = identity
        frame_input.provenance = provenance
        frame_input.source_frame = fixture.waveform_fixture.frames[stage]
        fixture.bundle.stages[stage] = frame_input


def build_multiframe_fixture(
    profile_fixture: Abi12ProfileFixture | None = None,
) -> Abi12MultiFrameFixture:
    """构造三份独立 committed 三段 bundle，累计量严格为 1、2、3。"""

    profile_fixture = profile_fixture or build_profile_fixture()
    # 本夹具只验证三帧累加封顶后的 S0→S1→S2 状态机链路。
    # 完整同段重采已由公共 C 独立契约覆盖，因此这里显式关闭该独立预算；
    # 否则控制器会正确请求第 4 个 S0 帧，而夹具不得借用或循环复用旧帧。
    for stage in range(MULTIFRAME_STAGE_COUNT):
        profile_fixture.profile.stage_policies[stage].max_retries = 0
    group_id = bytes((0x40 + index) & 0xFF for index in range(32))
    hardware_id = bytes((0x60 + index) & 0xFF for index in range(32))
    bundles: list[Abi12FrameBundleFixture] = []

    for snapshot_index, accumulation in enumerate(MULTIFRAME_ACCUMULATIONS):
        waveform = build_waveform_fixture(profile_fixture)
        _scale_raw_sum_samples(waveform, accumulation)
        bundle = build_frame_bundle_fixture(profile_fixture, waveform)
        _rewrite_bundle_identity(
            bundle,
            snapshot_index=snapshot_index,
            group_id=group_id,
            hardware_id=hardware_id,
        )
        for stage in range(MULTIFRAME_STAGE_COUNT):
            bundle.bundle.stages[stage].source_frame = waveform.frames[stage]
        bundles.append(bundle)

    result = Abi12MultiFrameFixture(profile_fixture, tuple(bundles))
    validate_multiframe_fixture(result)
    return result


def validate_multiframe_fixture(fixture: Abi12MultiFrameFixture) -> None:
    """只校验 ABI 事务、身份、累计尺度和指针生命周期契约。"""

    if len(fixture.bundles) != MULTIFRAME_SNAPSHOT_COUNT:
        raise AssertionError("必须提供三份独立快照 bundle")
    capture_ids: set[bytes] = set()
    capture_sequences: set[int] = set()
    group_ids: set[bytes] = set()
    hardware_ids: set[bytes] = set()
    snapshot_accumulations: list[int] = []
    for snapshot_index, bundle in enumerate(fixture.bundles):
        if int(bundle.bundle.committed) != 1:
            raise AssertionError("每份多快照 bundle 都必须 committed")
        if int(bundle.bundle.present_mask) != 0x07:
            raise AssertionError("每份 bundle 都必须包含 S0/S1/S2")
        group_ids.add(bytes(bundle.bundle.truth_group_id))
        hardware_ids.add(bytes(bundle.bundle.hardware_param_set_id))
        expected_accumulation = MULTIFRAME_ACCUMULATIONS[snapshot_index]
        snapshot_accumulations.append(expected_accumulation)
        for stage in range(MULTIFRAME_STAGE_COUNT):
            frame_input = bundle.bundle.stages[stage]
            identity = frame_input.identity
            provenance = frame_input.provenance
            source = frame_input.source_frame
            _validate_profile_and_stage_config(fixture, bundle, stage)
            capture_id = bytes(identity.capture_id)
            capture_ids.add(capture_id)
            capture_sequences.add(int(provenance.capture_sequence))
            if int(source.actual_accumulation) != expected_accumulation:
                raise AssertionError("actual_accumulation 未严格递增")
            if int(source.waveform_semantics) != abi12.TOF_WAVEFORM_RAW_SUM:
                raise AssertionError("多快照样本必须声明 RAW_SUM")
            if bytes(identity.truth_group_id) != bytes(bundle.bundle.truth_group_id):
                raise AssertionError("帧与 bundle 的 truth_group_id 不一致")
            if bytes(identity.hardware_param_set_id) != bytes(bundle.bundle.hardware_param_set_id):
                raise AssertionError("帧与 bundle 的 hardware_param_set_id 不一致")
    if len(group_ids) != 1 or len(hardware_ids) != 1:
        raise AssertionError("组身份和硬件 Profile 身份必须跨快照保持一致")
    if len(capture_ids) != 9 or len(capture_sequences) != 9:
        raise AssertionError("capture_id/capture_sequence 必须逐帧唯一")
    if any(left >= right for left, right in zip(snapshot_accumulations, snapshot_accumulations[1:])):
        raise AssertionError("三份快照的 actual_accumulation 必须严格递增")


def replay_multiframe_with_real_dll(
    runtime: object,
    fixture: Abi12MultiFrameFixture | None = None,
    *,
    verify_wire_chunk_equivalence: bool = False,
) -> ReplayRunResult:
    """用真实 ABI 12 runtime 逐帧 canonicalize + StagePipeline 回放。

    ReplayService 在每次 STAGE_ACQUIRE 中 canonicalize 当前 bundle stage，随后
    在 STAGE_ANALYZE 调用唯一 StagePipeline；任一 INVALID_ACCUMULATION（-4）
    会立即以非零状态抛出，因此正常返回即证明本回放没有该接口错误。
    """

    fixture = fixture or build_multiframe_fixture()
    validate_multiframe_fixture(fixture)
    stage_records = fixture.stage_records()
    canonical_accumulations: dict[int, list[int]] = {
        stage: [] for stage in range(MULTIFRAME_STAGE_COUNT)
    }
    pipeline_accumulations: dict[int, list[int]] = {
        stage: [] for stage in range(MULTIFRAME_STAGE_COUNT)
    }
    for stage, records in stage_records.items():
        accum_context = runtime.reset_accumulator(fixture.profile, stage)
        for record in records:
            canonical = runtime.canonicalize(record)
            actual_accumulation = int(canonical.frame.actual_accumulation)
            canonical_accumulations[stage].append(actual_accumulation)
            pipeline = runtime.analyze_stage(
                canonical,
                fixture.profile,
                accum_context,
                execution_mode=0,
                target_mode=0,
                retry_count=0,
                environment_mask=None,
            )
            if pipeline.status == -4:
                raise AssertionError(
                    f"真实 DLL StagePipeline 返回 INVALID_ACCUMULATION: S{stage}, "
                    f"actual_accumulation={actual_accumulation}"
                )
            if pipeline.status != 0:
                raise AssertionError(
                    f"真实 DLL StagePipeline 返回非零状态: S{stage}, "
                    f"status={pipeline.status}, reason={pipeline.reason}"
                )
            pipeline_accumulations[stage].append(actual_accumulation)
            if pipeline.accumulation_updated:
                accum_context = pipeline.next_accum_context
    for stage, values in canonical_accumulations.items():
        if values != list(MULTIFRAME_ACCUMULATIONS):
            raise AssertionError(
                f"真实 DLL canonicalize 的 S{stage} actual_accumulation 不严格递增: {values}"
            )
        if pipeline_accumulations[stage] != values:
            raise AssertionError(
                f"真实 DLL StagePipeline 未逐帧验证 S{stage} actual_accumulation: "
                f"{pipeline_accumulations[stage]}"
            )
    sequences = {
        stage: tuple(int(bundle.provenance[stage].capture_sequence) for bundle in fixture.bundles)
        for stage in range(MULTIFRAME_STAGE_COUNT)
    }
    capture_ids = {
        stage: tuple(record.capture_id for record in records)
        for stage, records in stage_records.items()
    }
    result = TofReplayService(runtime).run(
        admission=ReplayAdmission._from_verified_report(
            accepted=True,
            level="SYNTHETIC",
            identity={
                "truth_group_id": fixture.group_identity,
                "repeat_id": "synthetic-repeat",
                "session_id": MULTIFRAME_SESSION_ID,
                "profile_hash": bytes(fixture.profile.profile_hash).hex(),
                "profile_version": int(stage_records[0][0].profile_version),
                "hardware_param_set_id": bytes(
                    fixture.bundles[0].bundle.hardware_param_set_id
                ).hex(),
                "version": bytes(
                    fixture.bundles[0].identities[0].version_chain_id
                ).hex(),
                "capture_id_by_stage": capture_ids,
                "capture_sequence": sequences,
            },
        ),
        frame_source=StageFrameSource(fixture.group_identity, stage_records),
        profile=fixture.profile,
        options=ReplayOptions(
            host_step_limit=256,
            verify_wire_chunk_equivalence=verify_wire_chunk_equivalence,
        ),
    )
    if result.final_controller.status != 0:
        raise AssertionError(
            f"真实 DLL Controller 返回非零状态: {result.final_controller.status}"
        )
    return result


make_multiframe_fixture = build_multiframe_fixture


__all__ = [
    "Abi12MultiFrameFixture",
    "MULTIFRAME_ACCUMULATIONS",
    "MULTIFRAME_SESSION_ID",
    "MULTIFRAME_SNAPSHOT_COUNT",
    "build_multiframe_fixture",
    "make_multiframe_fixture",
    "replay_multiframe_with_real_dll",
    "validate_multiframe_fixture",
]
