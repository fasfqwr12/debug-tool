"""STP1 训练服务的最小真实 Pipeline 共享夹具。

本文件只把合成接收波形送入真实 ABI12 DLL，再把完整 PipelineSnapshot
交给训练服务签发只读观察。七项事实和动作标签属于独立离线烟测数据，
绝不回填 ``TofStagePolicyInput``。候选均为有限整数 Q16；动作只能来自
真实 ``tof_decide_stage``。本夹具不表达 T1/V1/F1 或设备性能资格。
"""

from __future__ import annotations

import ctypes
import hashlib
import zlib
from dataclasses import dataclass
from importlib import import_module
from types import MappingProxyType
from typing import Any, Mapping, NamedTuple

from core.tof_platform import abi12
from tests.tof_platform_abi12_fixtures import (
    TOF_STAGE_ACTION_ACCEPT,
    TOF_STAGE_ACTION_GOTO_S1,
    TOF_STAGE_ACTION_GOTO_S2,
    TOF_STAGE_POLICY_FEATURE_FREQUENCY_POSITION,
    TOF_STAGE_POLICY_FEATURE_SNR,
    TOF_STAGE_POLICY_FEATURE_STRENGTH,
    TOF_STAGE_POLICY_FEATURE_WIDTH_ENERGY,
    TOF_STAGE_POLICY_Q16_ONE,
)
from tests.tof_platform_abi12_gradient_fixtures import (
    Abi12GradientFixture,
    Abi12GradientPipelinePoint,
    GRADIENT_STAGE_ID,
    SYNTHETIC_STAGE_POLICY_LINEAR_V1_SMOKE,
    build_gradient_fixture,
    load_real_runtime,
    TOF_STAGE_POLICY_MODE_FORCED_SHADOW,
)


TRAINING_SERVICE_MODULE = "core.tof_platform.training_service"
Q16_SEARCH_ID = "SYNTHETIC_STP1_S0_THREE_POINT_Q16_V1"

REQUIRED_FEATURE_MASK = (
    TOF_STAGE_POLICY_FEATURE_STRENGTH
    | TOF_STAGE_POLICY_FEATURE_SNR
    | TOF_STAGE_POLICY_FEATURE_WIDTH_ENERGY
)
OPTIONAL_FEATURE_MASK = (
    TOF_STAGE_POLICY_FEATURE_FREQUENCY_POSITION
)

EXPECTED_ACTION_BY_CASE: Mapping[str, int] = MappingProxyType(
    {
        "weak_narrow": TOF_STAGE_ACTION_GOTO_S2,
        "medium": TOF_STAGE_ACTION_GOTO_S1,
        "strong_wide": TOF_STAGE_ACTION_ACCEPT,
    }
)
_ACCUM_ACTION_CONTINUE = 1
_ACCUM_ACTION_ACCEPT = 2


class IntegerQ16CandidateSpec(NamedTuple):
    """与训练服务候选构造器同序的有限整数参数行。"""

    required_feature_mask: int
    optional_feature_mask: int
    strength_weight_q16: int
    snr_weight_q16: int
    width_weight_q16: int
    frequency_weight_q16: int
    stability_weight_q16: int
    bias_q16: int
    accept_threshold_q16: int
    s0_goto_s1_threshold_q16: int
    ambiguity_margin_q16: int
    max_retries: int


# 三行均为显式、有限、可完全枚举的整数 Q16；不在本文件计算动作。
INTEGER_Q16_CANDIDATE_SPECS = (
    IntegerQ16CandidateSpec(
        REQUIRED_FEATURE_MASK,
        OPTIONAL_FEATURE_MASK,
        TOF_STAGE_POLICY_Q16_ONE,
        0,
        0,
        0,
        0,
        0,
        42_000,
        35_000,
        0,
        0,
    ),
    IntegerQ16CandidateSpec(
        REQUIRED_FEATURE_MASK,
        OPTIONAL_FEATURE_MASK,
        TOF_STAGE_POLICY_Q16_ONE,
        TOF_STAGE_POLICY_Q16_ONE // 4,
        0,
        0,
        0,
        0,
        49_000,
        40_000,
        0,
        0,
    ),
    IntegerQ16CandidateSpec(
        REQUIRED_FEATURE_MASK,
        OPTIONAL_FEATURE_MASK,
        TOF_STAGE_POLICY_Q16_ONE // 2,
        TOF_STAGE_POLICY_Q16_ONE // 2,
        TOF_STAGE_POLICY_Q16_ONE // 2,
        0,
        0,
        0,
        47_000,
        36_000,
        0,
        0,
    ),
)


@dataclass(frozen=True)
class ExplicitFactSpec:
    """独立离线标签的七项事实；不含任何在线特征字段。"""

    near_guard_pass: bool
    signal_valid: bool
    target_identity_correct: bool
    model_covered: bool
    distance_quality_pass: bool
    repeat_stable: bool
    stage_cost: int


EXPLICIT_FACTS_BY_CASE: Mapping[str, ExplicitFactSpec] = MappingProxyType(
    {
        "weak_narrow": ExplicitFactSpec(
            True, True, True, False, False, False, 3
        ),
        "medium": ExplicitFactSpec(
            True, True, True, True, False, True, 2
        ),
        "strong_wide": ExplicitFactSpec(
            True, True, True, True, True, True, 0
        ),
    }
)


@dataclass(frozen=True)
class TofPlatformTrainingServiceFixture:
    """真实 DLL 三点 Pipeline 与延迟构造的训练服务对象集合。"""

    runtime: abi12.Abi12Runtime
    dll_sha256: str
    gradient_fixture: Abi12GradientFixture
    pipeline_points: tuple[Abi12GradientPipelinePoint, ...]
    legacy_accum_payload: abi12.TofLegacyI2AccumParams
    observations: tuple[Any, ...]
    facts: tuple[Any, ...]
    labels: tuple[Any, ...]
    search_candidates: tuple[Any, ...]
    search_space: Any
    request: Any

    @property
    def keepalive(self) -> tuple[object, ...]:
        return (
            self.gradient_fixture,
            *self.gradient_fixture.keepalive,
            *self.pipeline_points,
            self.legacy_accum_payload,
            *self.observations,
            *self.facts,
            *self.labels,
            *self.search_candidates,
            self.search_space,
            self.request,
        )


def _training_service() -> Any:
    """延迟导入，允许 fixture 先于 training_service.py 落盘。"""

    return import_module(TRAINING_SERVICE_MODULE)


def _structure_bytes(value: ctypes.Structure) -> bytes:
    return ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))


def _content_addressed_id(prefix: str, *parts: object) -> str:
    """用冻结输入内容生成稳定身份，避免散落的人工字符串互相串样。"""

    material = "|".join(str(part) for part in parts).encode("utf-8")
    return f"{prefix}-{hashlib.sha256(material).hexdigest().upper()}"


def _configure_legacy_i2_terminal_accumulation(
    fixture: Abi12GradientFixture,
) -> abi12.TofLegacyI2AccumParams:
    """把合成 S0 配成三步 Legacy i2 累加，使公共 C 自己产生终帧。"""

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
    params = fixture.profile.accum_params[fixture.stage_id]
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
    params.parameters.payload = ctypes.cast(ctypes.pointer(payload), ctypes.c_void_p)
    return payload


def run_gradient_to_native_terminal_frames(
    runtime: abi12.Abi12Runtime,
    fixture: Abi12GradientFixture,
) -> tuple[tuple[Abi12GradientPipelinePoint, ...], abi12.TofLegacyI2AccumParams]:
    """逐点推进累加，只有公共 C 签发的 ACCEPT 终帧才进入训练。"""

    payload = _configure_legacy_i2_terminal_accumulation(fixture)
    points: list[Abi12GradientPipelinePoint] = []
    for case in fixture.cases:
        context = runtime.reset_accumulator(fixture.profile, fixture.stage_id)
        terminal = None
        for actual_accumulation in (1, 2, 3):
            frame = abi12.TofStageFrame.from_buffer_copy(_structure_bytes(case.frame))
            frame.actual_accumulation = actual_accumulation
            terminal = runtime.analyze_stage(
                frame,
                fixture.profile,
                context,
                execution_mode=TOF_STAGE_POLICY_MODE_FORCED_SHADOW,
                target_mode=abi12.TOF_TARGET_BEST,
                retry_count=0,
                environment_mask=None,
            )
            if terminal.status != 0:
                raise AssertionError(
                    f"真实 DLL StagePipeline 失败: case={case.spec.name}, "
                    f"status={terminal.status}, reason={terminal.reason}"
                )
            if terminal.accumulation_updated:
                if terminal.next_accum_context is None:
                    raise AssertionError("公共 C 声明更新累加却未返回下一上下文")
                context = terminal.next_accum_context
            if (
                int(terminal.raw_output.policy_input.accumulation_action)
                != _ACCUM_ACTION_CONTINUE
            ):
                break

        if terminal is None:
            raise AssertionError(f"{case.spec.name} 未产生 Pipeline 输出")
        policy_input = terminal.raw_output.policy_input
        if int(policy_input.accumulation_action) != _ACCUM_ACTION_ACCEPT:
            raise AssertionError(f"{case.spec.name} 未由公共 C 进入 ACCEPT 终帧")
        proof = terminal.native_pipeline_proof
        if proof is None or not proof.is_terminal_frame:
            raise AssertionError(f"{case.spec.name} 缺少真实 native 终帧 proof")
        points.append(Abi12GradientPipelinePoint(case, terminal))
    return tuple(points), payload


def build_native_policy_observations(
    runtime: abi12.Abi12Runtime,
    fixture: Abi12GradientFixture,
    points: tuple[Abi12GradientPipelinePoint, ...],
) -> tuple[Any, ...]:
    """把每个 native 终帧及其内容寻址身份交给受控工厂。"""

    training = _training_service()
    recipe_sha256 = training.DEFAULT_STAGE_POLICY_COST_RECIPE.canonical_sha256
    observations: list[Any] = []
    for point in points:
        proof = point.pipeline.native_pipeline_proof
        if proof is None:
            raise AssertionError(f"{point.case.spec.name} 缺少 native proof")
        truth_group_id = _content_addressed_id(
            "TG", fixture.training_item, fixture.stage_id, point.case.spec.name
        )
        capture_id = _content_addressed_id(
            "CAP",
            truth_group_id,
            proof.canonical_frame_sha256,
            proof.sample_words_sha256,
            proof.proof_sha256,
        )
        observations.append(
            training.NativePolicyObservation.from_pipeline_snapshot(
                point.case.spec.name,
                runtime,
                fixture.profile_fixture,
                point.pipeline,
                training_item_id=fixture.training_item,
                recipe_sha256=recipe_sha256,
                truth_group_id=truth_group_id,
                capture_id=capture_id,
            )
        )
    observations = tuple(observations)
    if tuple(item.sample_id for item in observations) != tuple(
        EXPECTED_ACTION_BY_CASE
    ):
        raise AssertionError("真实 Pipeline 三点名称或顺序已漂移")
    return observations


def build_explicit_facts_and_labels(
    observations: tuple[Any, ...],
) -> tuple[tuple[Any, ...], tuple[Any, ...]]:
    """构造七项离线事实及 weak/medium/strong 显式动作标签。"""

    training = _training_service()
    facts: list[Any] = []
    labels: list[Any] = []
    observation_by_id = {item.sample_id: item for item in observations}
    if set(observation_by_id) != set(EXPECTED_ACTION_BY_CASE):
        raise AssertionError("终帧观察与显式标签样本集合不一致")
    for sample_id, action in EXPECTED_ACTION_BY_CASE.items():
        observation = observation_by_id[sample_id]
        spec = EXPLICIT_FACTS_BY_CASE[sample_id]
        fact = training.ControlledPolicyFacts(
            near_guard_pass=spec.near_guard_pass,
            signal_valid=spec.signal_valid,
            target_identity_correct=spec.target_identity_correct,
            model_covered=spec.model_covered,
            distance_quality_pass=spec.distance_quality_pass,
            repeat_stable=spec.repeat_stable,
            stage_cost=spec.stage_cost,
        )
        facts.append(fact)
        labels.append(
            training.ExplicitStagePolicyLabel(
                sample_id=sample_id,
                training_item_id=observation.training_item_id,
                recipe_sha256=observation.recipe_sha256,
                truth_group_id=observation.truth_group_id,
                capture_id=observation.capture_id,
                stage_id=observation.stage_id,
                stage_config_hash=observation.stage_config_hash,
                observation_sha256=observation.observation_sha256,
                native_pipeline_proof_sha256=(
                    observation.native_pipeline_proof_sha256
                ),
                facts=fact,
                expected_action=training.StagePolicyAction(action),
                known_target=True,
                must_pass=True,
            )
        )
    return tuple(facts), tuple(labels)


def build_integer_q16_search_candidates() -> tuple[Any, ...]:
    """按冻结字段名构造有限候选；不接受或生成浮点数。"""

    candidate_type = _training_service().StagePolicyLinearV1Candidate
    return tuple(candidate_type(**spec._asdict()) for spec in INTEGER_Q16_CANDIDATE_SPECS)


def build_integer_q16_search_space(
    candidates: tuple[Any, ...] | None = None,
) -> Any:
    """交给训练服务完成规范排序与去重。"""

    training = _training_service()
    return training.DeterministicStagePolicySearchSpace(
        search_id=Q16_SEARCH_ID,
        candidates=(
            build_integer_q16_search_candidates()
            if candidates is None
            else tuple(candidates)
        ),
    )


def build_training_service_fixture(
    runtime: abi12.Abi12Runtime | None = None,
) -> TofPlatformTrainingServiceFixture:
    """加载真实 DLL，生成三点 Pipeline，并建立合成训练请求。"""

    if runtime is None:
        runtime, dll_sha256 = load_real_runtime()
    else:
        dll_sha256 = str(runtime.identity["dll_sha256"]).lower()
    gradient_fixture = build_gradient_fixture()
    points, legacy_accum_payload = run_gradient_to_native_terminal_frames(
        runtime, gradient_fixture
    )
    observations = build_native_policy_observations(
        runtime, gradient_fixture, points
    )
    facts, labels = build_explicit_facts_and_labels(observations)
    candidates = build_integer_q16_search_candidates()
    search_space = build_integer_q16_search_space(candidates)
    training = _training_service()
    request = training.StagePolicyTrainingRequest(
        training_item_id=SYNTHETIC_STAGE_POLICY_LINEAR_V1_SMOKE,
        stage_id=GRADIENT_STAGE_ID,
        observations=observations,
        labels=labels,
        search_space=search_space,
    )
    return TofPlatformTrainingServiceFixture(
        runtime=runtime,
        dll_sha256=dll_sha256,
        gradient_fixture=gradient_fixture,
        pipeline_points=points,
        legacy_accum_payload=legacy_accum_payload,
        observations=observations,
        facts=facts,
        labels=labels,
        search_candidates=candidates,
        search_space=search_space,
        request=request,
    )


def call_real_tof_decide_stage_readonly(
    runtime: abi12.Abi12Runtime,
    policy_input_or_observation: Any,
    profile: Any,
    stage_id: int,
) -> abi12.TofStageDecision:
    """调用真实 tof_decide_stage，并证明输入、策略与载荷只读。

    本函数不计算分数、不选择动作，也不修补任何在线字段。
    """

    if isinstance(policy_input_or_observation, abi12.TofStagePolicyInput):
        policy_input = policy_input_or_observation
    else:
        to_ctypes = getattr(policy_input_or_observation, "to_ctypes", None)
        if not callable(to_ctypes):
            raise TypeError(
                "policy_input_or_observation 必须来自 NativePolicyObservation"
            )
        policy_input = to_ctypes()
    if not isinstance(policy_input, abi12.TofStagePolicyInput):
        raise TypeError("观察未提供 TofStagePolicyInput")
    raw_profile = runtime._unwrap_profile(profile)
    policy = raw_profile.stage_policies[stage_id]

    payload_address = int(policy.parameters.payload or 0)
    if payload_address == 0:
        raise ValueError("STP1 policy payload 为空")
    payload = abi12.TofStagePolicyLinearV1Params.from_address(payload_address)
    input_before = _structure_bytes(policy_input)
    policy_before = _structure_bytes(policy)
    payload_before = _structure_bytes(payload)

    decision = runtime.decide_stage(policy_input, profile, stage_id)

    if _structure_bytes(policy_input) != input_before:
        raise AssertionError("真实 tof_decide_stage 改写了策略输入")
    if _structure_bytes(policy) != policy_before:
        raise AssertionError("真实 tof_decide_stage 改写了外层策略")
    if _structure_bytes(payload) != payload_before:
        raise AssertionError("真实 tof_decide_stage 改写了 STP1 载荷")
    return decision


make_training_service_fixture = build_training_service_fixture
native_decide_readonly = call_real_tof_decide_stage_readonly


__all__ = [
    "EXPECTED_ACTION_BY_CASE",
    "EXPLICIT_FACTS_BY_CASE",
    "INTEGER_Q16_CANDIDATE_SPECS",
    "OPTIONAL_FEATURE_MASK",
    "Q16_SEARCH_ID",
    "REQUIRED_FEATURE_MASK",
    "ExplicitFactSpec",
    "IntegerQ16CandidateSpec",
    "TofPlatformTrainingServiceFixture",
    "build_explicit_facts_and_labels",
    "build_integer_q16_search_candidates",
    "build_integer_q16_search_space",
    "build_native_policy_observations",
    "run_gradient_to_native_terminal_frames",
    "build_training_service_fixture",
    "call_real_tof_decide_stage_readonly",
    "make_training_service_fixture",
    "native_decide_readonly",
]
