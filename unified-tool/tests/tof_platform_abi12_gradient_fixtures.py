"""ABI 12 合成 STP1 烟测的真实 StagePipeline 波形梯度夹具。

本夹具只服务 ``SYNTHETIC_STAGE_POLICY_LINEAR_V1_SMOKE``。Python 仅构造
接收波形和版本化 Profile 尺度；强度、SNR、接收脉宽、频率位置与稳定度
五个在线字段都只能从真实公共 C ``tof_analyze_stage_frame`` 的
``policy_input`` 读取。合成结果不表达精度、覆盖范围或 T1/V1/F1 资格。
"""

from __future__ import annotations

import ctypes
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.tof_platform import abi12
from tests.tof_platform_abi12_fixtures import (
    Abi12ProfileFixture,
    Abi12WaveformFixture,
    SAMPLE_COUNT,
    TOF_STAGE_POLICY_FEATURE_FREQUENCY_POSITION,
    TOF_STAGE_POLICY_FEATURE_SNR,
    TOF_STAGE_POLICY_FEATURE_STABILITY,
    TOF_STAGE_POLICY_FEATURE_STRENGTH,
    TOF_STAGE_POLICY_FEATURE_WIDTH_ENERGY,
    TOF_STAGE_POLICY_Q16_ONE,
    build_profile_fixture,
    build_waveform_fixture,
)


SYNTHETIC_STAGE_POLICY_LINEAR_V1_SMOKE = (
    "SYNTHETIC_STAGE_POLICY_LINEAR_V1_SMOKE"
)
REAL_PUBLIC_DLL = Path(
    "E:/tof/ruanjianshenzhenxuexi/tof-ranging-core/build/bin/"
    "tof_ranging_core.dll"
)

GRADIENT_STAGE_ID = 0
GRADIENT_BASELINE_ADC = 20
GRADIENT_CENTER_BY_STAGE = (50, 70, 90)
TOF_STAGE_POLICY_MODE_FORCED_SHADOW = 1
TOF_TARGET_BEST = 0

# 原 ABI12 fixture 的 1.0 Q16 尺度会让正常合成峰全部钳到 65536。烟测只
# 放宽归一化观察范围，不改变公共 C 的找峰、判真、脉宽或归一化公式。
GRADIENT_STRENGTH_SCALE_Q16 = 256 * TOF_STAGE_POLICY_Q16_ONE
GRADIENT_SNR_SCALE_Q16 = 256 * TOF_STAGE_POLICY_Q16_ONE
GRADIENT_WIDTH_SCALE_Q16 = 16 * TOF_STAGE_POLICY_Q16_ONE
GRADIENT_STABILITY_SCALE_Q16 = TOF_STAGE_POLICY_Q16_ONE

TRAINABLE_GRADIENT_FEATURE_MASK = (
    TOF_STAGE_POLICY_FEATURE_STRENGTH
    | TOF_STAGE_POLICY_FEATURE_SNR
    | TOF_STAGE_POLICY_FEATURE_WIDTH_ENERGY
)
FIRST_FRAME_EXPECTED_FEATURE_MASK = (
    TRAINABLE_GRADIENT_FEATURE_MASK
    | TOF_STAGE_POLICY_FEATURE_FREQUENCY_POSITION
)


@dataclass(frozen=True)
class SyntheticGradientWaveSpec:
    """只描述相对底噪的接收波形形状，不包含任何在线策略特征。"""

    name: str
    offsets_and_delta_adc: tuple[tuple[int, int], ...]


GRADIENT_WAVE_SPECS = (
    SyntheticGradientWaveSpec(
        "weak_narrow",
        ((-3, 10), (-2, 35), (-1, 80), (0, 110),
         (1, 80), (2, 35), (3, 10)),
    ),
    SyntheticGradientWaveSpec(
        "medium",
        ((-4, 15), (-3, 35), (-2, 75), (-1, 125), (0, 155),
         (1, 125), (2, 75), (3, 35), (4, 15)),
    ),
    SyntheticGradientWaveSpec(
        "strong_wide",
        ((-6, 15), (-5, 35), (-4, 70), (-3, 115), (-2, 155),
         (-1, 170), (0, 170), (1, 170), (2, 155), (3, 115),
         (4, 70), (5, 35), (6, 15)),
    ),
)


@dataclass
class Abi12GradientWaveCase:
    """一条波形规格及其现有 ABI12 标准帧生命周期锚点。"""

    spec: SyntheticGradientWaveSpec
    stage_id: int
    waveform_fixture: Abi12WaveformFixture

    @property
    def frame(self) -> abi12.TofStageFrame:
        return self.waveform_fixture.frames[self.stage_id]

    @property
    def samples(self) -> ctypes.Array:
        return self.waveform_fixture.samples[self.stage_id]


@dataclass
class Abi12GradientFixture:
    """共享 Profile 的三点合成波形梯度夹具。"""

    profile_fixture: Abi12ProfileFixture
    stage_id: int
    cases: tuple[Abi12GradientWaveCase, ...]
    training_item: str = SYNTHETIC_STAGE_POLICY_LINEAR_V1_SMOKE

    @property
    def profile(self) -> abi12.TofRangingProfile:
        return self.profile_fixture.profile

    @property
    def keepalive(self) -> tuple[object, ...]:
        return (
            self.profile_fixture,
            *self.profile_fixture.keepalive,
            *self.cases,
            *(case.waveform_fixture for case in self.cases),
            *(item for case in self.cases for item in case.waveform_fixture.keepalive),
        )


@dataclass(frozen=True)
class Abi12GradientPipelinePoint:
    """保留真实 StagePipeline 输出，特征属性只读其 policy_input。"""

    case: Abi12GradientWaveCase
    pipeline: Any

    @property
    def policy_input(self) -> abi12.TofStagePolicyInput:
        return self.pipeline.raw_output.policy_input

    @property
    def trainable_features_q16(self) -> tuple[int, int, int]:
        policy_input = self.policy_input
        return (
            int(policy_input.strength_norm_q16),
            int(policy_input.snr_norm_q16),
            int(policy_input.width_energy_norm_q16),
        )

    @property
    def all_online_features_q16(self) -> tuple[int, int, int, int, int]:
        policy_input = self.policy_input
        return (
            int(policy_input.strength_norm_q16),
            int(policy_input.snr_norm_q16),
            int(policy_input.width_energy_norm_q16),
            int(policy_input.frequency_position_norm_q16),
            int(policy_input.stability_norm_q16),
        )


def _structure_bytes(value: ctypes.Structure) -> bytes:
    """序列化无指针输出结构，用于确定性比较。"""

    return ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))


def _configure_gradient_profile(
    profile_fixture: Abi12ProfileFixture,
    stage_id: int,
) -> None:
    """只设置烟测特征尺度和可追溯 Profile 身份。"""

    params = profile_fixture.profile.stage_feature_params[stage_id]
    params.strength_scale_q16 = GRADIENT_STRENGTH_SCALE_Q16
    params.snr_scale_q16 = GRADIENT_SNR_SCALE_Q16
    params.width_scale_q16 = GRADIENT_WIDTH_SCALE_Q16
    params.stability_scale_q16 = GRADIENT_STABILITY_SCALE_Q16
    identity_material = (
        f"{SYNTHETIC_STAGE_POLICY_LINEAR_V1_SMOKE}|stage={stage_id}|"
        f"scales={GRADIENT_STRENGTH_SCALE_Q16},"
        f"{GRADIENT_SNR_SCALE_Q16},{GRADIENT_WIDTH_SCALE_Q16},"
        f"{GRADIENT_STABILITY_SCALE_Q16}"
    ).encode("ascii")
    profile_fixture.profile.profile_hash[:] = hashlib.sha256(
        identity_material
    ).digest()


def _apply_wave_spec(
    samples: ctypes.Array,
    *,
    center: int,
    spec: SyntheticGradientWaveSpec,
) -> None:
    """写入底噪加单峰；不计算或写入任何 policy_input 字段。"""

    for index in range(SAMPLE_COUNT):
        samples[index] = GRADIENT_BASELINE_ADC
    for offset, delta_adc in spec.offsets_and_delta_adc:
        index = center + offset
        value = GRADIENT_BASELINE_ADC + delta_adc
        if not 0 <= index < SAMPLE_COUNT:
            raise ValueError(f"波形 {spec.name} 的 offset 越过采样窗口")
        if not 0 <= value <= 0xFFFF:
            raise ValueError(f"波形 {spec.name} 的 ADC 值越界")
        samples[index] = value


def build_gradient_fixture(stage_id: int = GRADIENT_STAGE_ID) -> Abi12GradientFixture:
    """基于现有 ABI12 fixture 构造同阶段三条独立接收波形。"""

    if stage_id not in (0, 1, 2):
        raise ValueError(f"stage_id 必须为 0、1 或 2，实际为 {stage_id}")
    profile_fixture = build_profile_fixture()
    _configure_gradient_profile(profile_fixture, stage_id)
    center = GRADIENT_CENTER_BY_STAGE[stage_id]
    cases: list[Abi12GradientWaveCase] = []
    for spec in GRADIENT_WAVE_SPECS:
        waveform_fixture = build_waveform_fixture(profile_fixture)
        _apply_wave_spec(
            waveform_fixture.samples[stage_id],
            center=center,
            spec=spec,
        )
        cases.append(
            Abi12GradientWaveCase(spec, stage_id, waveform_fixture)
        )
    return Abi12GradientFixture(profile_fixture, stage_id, tuple(cases))


def load_real_runtime(
    dll_path: Path = REAL_PUBLIC_DLL,
) -> tuple[abi12.Abi12Runtime, str]:
    """按当前文件 SHA-256 精确加载真实 ABI12 公共 DLL。"""

    resolved = dll_path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"ABI12 真实公共 DLL 不存在: {resolved}")
    digest = hashlib.sha256(resolved.read_bytes()).hexdigest()
    return abi12.Abi12Runtime.load_for_testing(
        resolved, expected_sha256=digest
    ), digest


def run_gradient_through_stage_pipeline(
    runtime: abi12.Abi12Runtime,
    fixture: Abi12GradientFixture,
) -> tuple[Abi12GradientPipelinePoint, ...]:
    """逐波形调用真实 StagePipeline，再保留其原生 policy_input。

    每个点使用全新公共 C 累加上下文，避免前一个梯度点的轨迹状态污染下一个
    点。此函数从不实例化或赋值 ``TofStagePolicyInput``。
    """

    points: list[Abi12GradientPipelinePoint] = []
    for case in fixture.cases:
        context = runtime.reset_accumulator(fixture.profile, fixture.stage_id)
        pipeline = runtime.analyze_stage(
            case.frame,
            fixture.profile,
            context,
            execution_mode=TOF_STAGE_POLICY_MODE_FORCED_SHADOW,
            target_mode=TOF_TARGET_BEST,
            retry_count=0,
            environment_mask=None,
        )
        if pipeline.status != 0:
            raise AssertionError(
                f"真实 DLL StagePipeline 失败: case={case.spec.name}, "
                f"status={pipeline.status}, reason={pipeline.reason}"
            )
        points.append(Abi12GradientPipelinePoint(case, pipeline))
    return tuple(points)


make_gradient_fixture = build_gradient_fixture


__all__ = [
    "Abi12GradientFixture",
    "Abi12GradientPipelinePoint",
    "Abi12GradientWaveCase",
    "FIRST_FRAME_EXPECTED_FEATURE_MASK",
    "GRADIENT_STAGE_ID",
    "GRADIENT_WAVE_SPECS",
    "REAL_PUBLIC_DLL",
    "SYNTHETIC_STAGE_POLICY_LINEAR_V1_SMOKE",
    "TOF_STAGE_POLICY_FEATURE_STABILITY",
    "TOF_STAGE_POLICY_MODE_FORCED_SHADOW",
    "TRAINABLE_GRADIENT_FEATURE_MASK",
    "build_gradient_fixture",
    "load_real_runtime",
    "make_gradient_fixture",
    "run_gradient_through_stage_pipeline",
]
