"""真实 ABI12 StagePipeline 出口的 native proof 聚焦契约测试。

这些合成帧只证明 DLL 出口、输入/输出内容身份和累加终帧事实；不证明
S0/S1 覆盖、测距精度、T1/V1/F1、J58、B/L、雨雾或整机性能。
"""

from __future__ import annotations

import ctypes
import hashlib
from dataclasses import fields

import pytest

from core.tof_platform import abi12
from core.tof_platform.replay_service import (
    NativePipelineProof,
    NativePipelineProofError,
    PipelineSnapshot,
)
from tests.tof_platform_abi12_gradient_fixtures import (
    REAL_PUBLIC_DLL,
    load_real_runtime,
)
from core.tof_platform.runtime_profile_materializer import (
    RuntimeProfileHandle,
    materialize_runtime_profile,
)
from tests.tof_platform_abi12_fixtures import build_profile_fixture
from tests.tof_platform_abi12_multiframe_fixtures import (
    MULTIFRAME_ACCUMULATIONS,
    build_multiframe_fixture,
)
from tests.tof_platform_runtime_profile_fixtures import (
    build_complete_profile_content_fixture,
)


EXECUTION_MODE_FORCED_SHADOW = 1
TARGET_MODE_BEST = 0


@pytest.fixture(scope="module")
def runtime() -> abi12.Abi12Runtime:
    """精确加载当前真实公共 DLL，不连接设备或写入任何介质。"""

    if not REAL_PUBLIC_DLL.is_file():
        pytest.fail(
            f"ABI12 真实公共 DLL 不存在: {REAL_PUBLIC_DLL}",
            pytrace=False,
        )
    loaded, _digest = load_real_runtime()
    return loaded


def _structure_bytes(value: ctypes.Structure) -> bytes:
    return ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))


def _build_current_multiframe_fixture() -> tuple[RuntimeProfileHandle, object]:
    """用唯一 PWV1 配方构造三段帧，并保持全部参数载荷生命周期。"""

    handle = materialize_runtime_profile(
        build_complete_profile_content_fixture(max_retries=0)
    )
    baseline = build_profile_fixture()
    baseline.profile = handle.ctypes_profile
    return handle, build_multiframe_fixture(baseline)


def _first_native_snapshot(
    runtime: abi12.Abi12Runtime,
) -> tuple[
    RuntimeProfileHandle,
    object,
    abi12.Abi12CanonicalFrame,
    abi12.TofAccumContext,
    PipelineSnapshot,
]:
    """由数据库事务适配、Canonicalizer 和真实 Pipeline 取得首帧。"""

    handle, fixture = _build_current_multiframe_fixture()
    record = fixture.stage_records()[0][0]
    canonical = runtime.canonicalize(record)
    context = runtime.reset_accumulator(handle, 0)
    snapshot = runtime.analyze_stage(
        canonical,
        handle,
        context,
        execution_mode=EXECUTION_MODE_FORCED_SHADOW,
        target_mode=TARGET_MODE_BEST,
        retry_count=0,
        environment_mask=None,
    )
    assert snapshot.status == 0
    return handle, fixture, canonical, context, snapshot


def _clone_proof_shape(proof: NativePipelineProof) -> NativePipelineProof:
    """模拟普通调用者复制全部可见字段，连私有标记也保持同形。"""

    clone = object.__new__(NativePipelineProof)
    for item in fields(NativePipelineProof):
        object.__setattr__(clone, item.name, getattr(proof, item.name))
    clone.assert_integrity()
    return clone


def test_real_analyze_stage_issues_reproducible_fully_bound_proof(
    runtime: abi12.Abi12Runtime,
) -> None:
    handle, fixture, canonical, context, snapshot = _first_native_snapshot(runtime)
    proof = runtime.verify_native_pipeline_proof(
        snapshot,
        frame=canonical,
        profile=handle,
        accum_context=context,
        execution_mode=EXECUTION_MODE_FORCED_SHADOW,
        target_mode=TARGET_MODE_BEST,
        retry_count=0,
        environment_mask=None,
    )

    profile_identity = runtime.profile_identity(handle)
    output = snapshot.raw_output
    frozen_frame = abi12.TofStageFrame.from_buffer_copy(
        proof.canonical_frame_bytes
    )
    assert snapshot.native_proof is proof
    assert proof.successful is True
    assert proof.dll_sha256 == str(runtime.identity["dll_sha256"]).upper()
    assert proof.stage_id == int(canonical.frame.stage_id) == 0
    assert proof.execution_mode == EXECUTION_MODE_FORCED_SHADOW
    assert proof.target_mode == TARGET_MODE_BEST
    assert proof.retry_count == 0
    assert proof.profile_hash == str(profile_identity["profile_hash"]).upper()
    assert proof.profile_version == int(profile_identity["profile_version"])
    assert proof.pipeline_output_bytes == _structure_bytes(output)
    assert proof.pipeline_output_sha256 == hashlib.sha256(
        proof.pipeline_output_bytes
    ).hexdigest().upper()
    assert proof.input_accum_context_bytes == _structure_bytes(context)
    assert proof.sample_word_count == int(canonical.frame.sample_word_count)
    assert proof.sample_words_bytes == ctypes.string_at(
        canonical.frame.sample_words, proof.sample_word_count * 2
    )
    assert not bool(frozen_frame.sample_words)
    assert int(frozen_frame.sample_word_count) == proof.sample_word_count
    assert proof.environment_mask_present is False
    assert proof.environment_mask_bytes == b""
    assert proof.accumulation_action == int(output.accum_step.action)
    assert proof.accumulation_reason == int(output.accum_step.reason)
    assert proof.accumulation_step_index == int(output.accum_step.step_index)
    assert proof.accumulation_total == int(output.accum_step.accumulation_total)

    # 同一真实输入、全新累加上下文再次执行应形成同一内容 proof。
    fresh_context = runtime.reset_accumulator(handle, 0)
    repeated = runtime.analyze_stage(
        canonical,
        handle,
        fresh_context,
        execution_mode=EXECUTION_MODE_FORCED_SHADOW,
        target_mode=TARGET_MODE_BEST,
        retry_count=0,
        environment_mask=None,
    )
    repeated_proof = runtime.verify_native_pipeline_proof(repeated)
    assert repeated_proof.proof_sha256 == proof.proof_sha256
    assert repeated_proof.pipeline_output_bytes == proof.pipeline_output_bytes


def test_same_shape_snapshot_and_proof_cannot_impersonate_native_exit(
    runtime: abi12.Abi12Runtime,
) -> None:
    _handle, _fixture, _canonical, _context, snapshot = _first_native_snapshot(runtime)
    proof = snapshot.native_pipeline_proof
    assert proof is not None

    copied_output = abi12.TofStagePipelineOutput.from_buffer_copy(
        proof.pipeline_output_bytes
    )
    copied_snapshot = PipelineSnapshot(
        raw_output=copied_output,
        accumulation_updated=snapshot.accumulation_updated,
        next_accum_context=snapshot.next_accum_context,
        environment_mask=snapshot.environment_mask,
        status=snapshot.status,
        reason=snapshot.reason,
        native_pipeline_proof=proof,
    )
    with pytest.raises(NativePipelineProofError, match="OBJECT_MISMATCH"):
        runtime.verify_native_pipeline_proof(copied_snapshot)

    forged_proof = _clone_proof_shape(proof)
    forged_snapshot = PipelineSnapshot(
        raw_output=snapshot.raw_output,
        accumulation_updated=snapshot.accumulation_updated,
        next_accum_context=snapshot.next_accum_context,
        environment_mask=snapshot.environment_mask,
        status=snapshot.status,
        reason=snapshot.reason,
        native_pipeline_proof=forged_proof,
    )
    with pytest.raises(NativePipelineProofError, match="NOT_ISSUED"):
        runtime.verify_native_pipeline_proof(forged_snapshot)

    # 即使加载完全相同的 DLL，未执行本次调用的 Runtime 也不能背书该对象。
    other_runtime, _digest = load_real_runtime()
    with pytest.raises(NativePipelineProofError, match="NOT_ISSUED"):
        other_runtime.verify_native_pipeline_proof(snapshot)


def test_verifier_rejects_output_sample_profile_and_call_input_tampering(
    runtime: abi12.Abi12Runtime,
) -> None:
    handle, fixture, canonical, context, snapshot = _first_native_snapshot(runtime)

    original_reason = int(snapshot.raw_output.reason)
    snapshot.raw_output.reason = original_reason ^ 1
    try:
        with pytest.raises(NativePipelineProofError, match="OUTPUT_TAMPERED"):
            runtime.verify_native_pipeline_proof(snapshot)
    finally:
        snapshot.raw_output.reason = original_reason

    original_sample = int(canonical.frame.sample_words[0])
    canonical.frame.sample_words[0] = original_sample ^ 1
    try:
        with pytest.raises(NativePipelineProofError, match="FRAME_MISMATCH"):
            runtime.verify_native_pipeline_proof(snapshot, frame=canonical)
    finally:
        canonical.frame.sample_words[0] = original_sample

    tampered_profile = abi12.TofRangingProfile.from_buffer_copy(
        _structure_bytes(handle.ctypes_profile)
    )
    tampered_profile.profile_hash[0] ^= 1
    with pytest.raises(NativePipelineProofError, match="PROFILE_MISMATCH"):
        runtime.verify_native_pipeline_proof(snapshot, profile=tampered_profile)

    with pytest.raises(NativePipelineProofError, match="execution_mode"):
        runtime.verify_native_pipeline_proof(snapshot, execution_mode=0)
    with pytest.raises(NativePipelineProofError, match="target_mode"):
        runtime.verify_native_pipeline_proof(snapshot, target_mode=1)
    with pytest.raises(NativePipelineProofError, match="retry_count"):
        runtime.verify_native_pipeline_proof(snapshot, retry_count=1)

    # 恢复后，原始对象和全部输入仍可复验。
    runtime.verify_native_pipeline_proof(
        snapshot,
        frame=canonical,
        profile=handle,
        accum_context=context,
        execution_mode=EXECUTION_MODE_FORCED_SHADOW,
        target_mode=TARGET_MODE_BEST,
        retry_count=0,
        environment_mask=None,
    )


def test_native_accum_action_and_reason_define_terminal_frame_fact(
    runtime: abi12.Abi12Runtime,
) -> None:
    handle, fixture = _build_current_multiframe_fixture()
    context = runtime.reset_accumulator(handle, 0)
    snapshots: list[PipelineSnapshot] = []

    for record in fixture.stage_records()[0]:
        canonical = runtime.canonicalize(record)
        input_context = abi12.TofAccumContext.from_buffer_copy(
            _structure_bytes(context)
        )
        snapshot = runtime.analyze_stage(
            canonical,
            handle,
            context,
            execution_mode=0,
            target_mode=TARGET_MODE_BEST,
            retry_count=0,
            environment_mask=None,
        )
        runtime.verify_native_pipeline_proof(
            snapshot,
            frame=canonical,
            profile=handle,
            accum_context=input_context,
            execution_mode=0,
            target_mode=TARGET_MODE_BEST,
            retry_count=0,
            environment_mask=None,
        )
        snapshots.append(snapshot)
        assert snapshot.next_accum_context is not None
        context = snapshot.next_accum_context

    proofs = tuple(item.native_pipeline_proof for item in snapshots)
    assert all(item is not None for item in proofs)
    actions = tuple(int(item.accumulation_action) for item in proofs if item)
    reasons = tuple(int(item.accumulation_reason) for item in proofs if item)
    assert tuple(MULTIFRAME_ACCUMULATIONS) == (1, 2, 3)
    assert actions == (
        abi12.TOF_ACCUM_ACTION_CONTINUE,
        abi12.TOF_ACCUM_ACTION_CONTINUE,
        abi12.TOF_ACCUM_ACTION_REJECT_AT_CAP,
    )
    assert tuple(item.is_terminal_frame for item in snapshots) == (
        False,
        False,
        True,
    )
    assert proofs[-1] is not None
    assert proofs[-1].is_terminal_accumulation_frame is True
    assert reasons[-1] == int(snapshots[-1].raw_output.accum_step.reason)
    assert reasons[-1] != 0
    assert proofs[-1].accumulation_total == MULTIFRAME_ACCUMULATIONS[-1]
