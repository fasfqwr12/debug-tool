"""真实 ABI12 StagePipeline 的合成 STP1 波形梯度契约测试。

该测试只证明合成 smoke 的公共 C 特征、确定性和有效位，不证明测距精度、
覆盖范围、真实产品数据等级或 T1/V1/F1 资格。
"""

from __future__ import annotations

import ctypes

import pytest

from core.tof_platform import abi12
from tests.tof_platform_abi12_gradient_fixtures import (
    FIRST_FRAME_EXPECTED_FEATURE_MASK,
    GRADIENT_STAGE_ID,
    REAL_PUBLIC_DLL,
    SYNTHETIC_STAGE_POLICY_LINEAR_V1_SMOKE,
    TOF_STAGE_POLICY_FEATURE_STABILITY,
    TOF_STAGE_POLICY_MODE_FORCED_SHADOW,
    TRAINABLE_GRADIENT_FEATURE_MASK,
    build_gradient_fixture,
    load_real_runtime,
    run_gradient_through_stage_pipeline,
)


@pytest.fixture(scope="module")
def real_runtime_and_sha() -> tuple[abi12.Abi12Runtime, str]:
    """只加载真实公共 DLL，不触碰设备、Flash 或数据库。"""

    if not REAL_PUBLIC_DLL.is_file():
        pytest.fail(
            f"ABI12 真实公共 DLL 不存在: {REAL_PUBLIC_DLL}",
            pytrace=False,
        )
    return load_real_runtime()


def _structure_bytes(value: ctypes.Structure) -> bytes:
    return ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))


def _strictly_increasing(values: tuple[int, ...]) -> bool:
    return all(left < right for left, right in zip(values, values[1:]))


def test_real_stage_pipeline_generates_three_trainable_gradient_points(
    real_runtime_and_sha: tuple[abi12.Abi12Runtime, str],
) -> None:
    runtime, dll_sha256 = real_runtime_and_sha
    fixture = build_gradient_fixture()
    points = run_gradient_through_stage_pipeline(runtime, fixture)

    # 2026-07-27 最小参数扫描发现（当前 DLL SHA-256 由本次 fixture 动态核验）：
    # 现有 ABI12 fixture 的 strength/snr/width 尺度均为 1.0 Q16，三条正常
    # 单峰都会被公共 C 钳到 65536，无法训练。保持底噪=20、S0 峰位=50，
    # 仅把 smoke Profile 尺度改为 256/256/16 后，依次写入窄弱峰、中等峰、
    # 宽平台峰，真实 StagePipeline 得到：
    # weak_narrow=(28160,19025,12738)，medium=(39680,26808,16056)，
    # strong_wide=(43520,29404,30023)。这些数字是扫描观测，不在夹具中回填。
    assert fixture.training_item == SYNTHETIC_STAGE_POLICY_LINEAR_V1_SMOKE
    assert len(dll_sha256) == 64
    assert runtime.identity["dll_sha256"].lower() == dll_sha256.lower()
    assert len(points) == 3

    for point in points:
        output = point.pipeline.raw_output
        policy_input = output.policy_input
        assert point.pipeline.status == 0
        assert output.status == 0
        assert output.stage_id == GRADIENT_STAGE_ID
        assert output.accumulation_updated == 1
        assert output.analysis.selected_target.valid == 1
        assert output.candidate_quality_count >= 1
        assert policy_input.struct_size == ctypes.sizeof(abi12.TofStagePolicyInput)
        assert policy_input.abi_version == abi12.TOF_RANGING_ABI_VERSION
        assert policy_input.stage_id == GRADIENT_STAGE_ID
        assert policy_input.execution_mode == TOF_STAGE_POLICY_MODE_FORCED_SHADOW
        assert (
            policy_input.feature_valid_mask & TRAINABLE_GRADIENT_FEATURE_MASK
        ) == TRAINABLE_GRADIENT_FEATURE_MASK
        assert policy_input.feature_valid_mask == FIRST_FRAME_EXPECTED_FEATURE_MASK
        assert (
            policy_input.feature_valid_mask & TOF_STAGE_POLICY_FEATURE_STABILITY
        ) == 0
        assert policy_input.stability_norm_q16 == 0

    feature_rows = tuple(point.trainable_features_q16 for point in points)
    strength_values = tuple(row[0] for row in feature_rows)
    snr_values = tuple(row[1] for row in feature_rows)
    width_values = tuple(row[2] for row in feature_rows)

    # 三个点的强度、SNR 与接收脉宽都必须由公共 C 形成三个不同值。
    assert len(set(strength_values)) == 3
    assert len(set(snr_values)) == 3
    assert len(set(width_values)) == 3
    assert _strictly_increasing(strength_values)
    assert _strictly_increasing(snr_values)
    assert _strictly_increasing(width_values)
    # 显式保留“至少一个可训练轴有多个值”的最低 smoke 门，防止未来删弱。
    assert any(len(set(axis)) > 1 for axis in (
        strength_values, snr_values, width_values
    ))


def test_gradient_stage_pipeline_is_deterministic_and_inputs_are_read_only(
    real_runtime_and_sha: tuple[abi12.Abi12Runtime, str],
) -> None:
    runtime, _ = real_runtime_and_sha
    fixture = build_gradient_fixture()
    profile_before = _structure_bytes(fixture.profile)
    frames_before = tuple(_structure_bytes(case.frame) for case in fixture.cases)
    samples_before = tuple(
        tuple(int(value) for value in case.samples) for case in fixture.cases
    )

    first = run_gradient_through_stage_pipeline(runtime, fixture)
    second = run_gradient_through_stage_pipeline(runtime, fixture)

    assert tuple(
        _structure_bytes(point.pipeline.raw_output) for point in first
    ) == tuple(
        _structure_bytes(point.pipeline.raw_output) for point in second
    )
    assert tuple(point.all_online_features_q16 for point in first) == tuple(
        point.all_online_features_q16 for point in second
    )
    assert _structure_bytes(fixture.profile) == profile_before
    assert tuple(_structure_bytes(case.frame) for case in fixture.cases) == frames_before
    assert tuple(
        tuple(int(value) for value in case.samples) for case in fixture.cases
    ) == samples_before
