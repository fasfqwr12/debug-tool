"""把公共 DLL 的原生逐帧事实封装为跨端 Trace envelope。

本模块只做字段复制、身份绑定和结构裁剪，不重新执行找峰、判真、目标选择、
距离求解、补偿或跳段。固件侧必须按同一 schema 导出其公共 C 运行事实，随后
由 ``cross_end_trace_compare_service`` 做同帧逐字段精确比较。
"""

from __future__ import annotations

import ctypes
import math
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Sequence


DLL_TRACE_ENVELOPE_SCHEMA_VERSION = 1
_MODULE_ORDER = (
    "FrameCanonicalizer",
    "NearFieldGuard",
    "WaveProcess",
    "SignalJudge",
    "EnvironmentGate",
    "TargetSelector",
    "DistanceSolver",
    "StagePolicy",
    "Compensation",
    "Controller",
)
_HEX_ARRAY_LENGTHS = frozenset((16, 20, 32, 64))


class DllTraceEnvelopeError(ValueError):
    """原生回放事实无法形成同帧、同版本的标准 envelope。"""


def _native_plain(value: Any) -> Any:
    """递归复制 ctypes 值；去掉 ABI 填充但不改写业务字段。"""

    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise DllTraceEnvelopeError("原生 Trace 不允许 NaN 或 Infinity")
        return value
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): _native_plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_native_plain(item) for item in value]
    if isinstance(value, ctypes.Array):
        element_type = getattr(value, "_type_", None)
        if element_type in (ctypes.c_uint8, ctypes.c_ubyte) and len(value) in _HEX_ARRAY_LENGTHS:
            return bytes(value).hex().upper()
        return [_native_plain(item) for item in value]
    if isinstance(value, ctypes.Structure):
        result: dict[str, Any] = {}
        for name, *_rest in value._fields_:
            if name == "struct_size" or name.startswith("reserved"):
                continue
            result[name] = _native_plain(getattr(value, name))
        return result
    raise DllTraceEnvelopeError(
        f"原生 Trace 含不可序列化对象: {type(value).__name__}"
    )


def _nonzero_sha(name: str, value: object) -> str:
    """统一 SHA 文本格式并拒绝空身份。"""

    if not isinstance(value, str):
        raise DllTraceEnvelopeError(f"{name} 必须是 SHA-256 文本")
    normalized = value.strip().upper()
    if (
        len(normalized) != 64
        or any(character not in "0123456789ABCDEF" for character in normalized)
        or set(normalized) == {"0"}
    ):
        raise DllTraceEnvelopeError(f"{name} 必须是非零 SHA-256")
    return normalized


def _integer(value: Any, name: str) -> int:
    """读取 ctypes/Python 整数并拒绝布尔冒充。"""

    if isinstance(value, bool):
        raise DllTraceEnvelopeError(f"{name} 不能是布尔值")
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise DllTraceEnvelopeError(f"{name} 必须是整数") from exc


def _frame_identity(frame_trace: Any) -> str:
    """冻结固件和 DLL 都可直接生成的 capture#sequence 身份。"""

    capture_id = str(getattr(frame_trace, "capture_id", "")).strip()
    sequence = _integer(
        getattr(frame_trace, "capture_sequence", None), "capture_sequence"
    )
    if not capture_id or sequence < 0:
        raise DllTraceEnvelopeError("逐帧 Trace 缺少合法 capture 身份")
    return f"{capture_id}#{sequence}"


def _candidate_snapshots(output: Any) -> list[Mapping[str, Any]]:
    """只导出公共 WaveProcess 声明的有效候选槽。"""

    candidates = output.analysis.candidates
    count = _integer(candidates.count, "candidate_count")
    capacity = len(candidates.items)
    if count < 0 or count > capacity:
        raise DllTraceEnvelopeError("WaveProcess candidate_count 超出容量")
    return [_native_plain(candidates.items[index]) for index in range(count)]


def _quality_snapshots(output: Any) -> list[Mapping[str, Any]]:
    """质量数组必须与当前候选数一一对应，禁止导出零填充尾槽。"""

    count = _integer(output.candidate_quality_count, "candidate_quality_count")
    candidate_count = _integer(output.analysis.candidates.count, "candidate_count")
    if count != candidate_count or count < 0 or count > len(output.candidate_qualities):
        raise DllTraceEnvelopeError("SignalJudge 质量数量与候选数量不一致")
    return [_native_plain(output.candidate_qualities[index]) for index in range(count)]


def _module(status: int, reason: int, **facts: Any) -> Mapping[str, Any]:
    """所有模块统一携带 status/reason，其他事实保持原生命名。"""

    return MappingProxyType(
        {
            "status": int(status),
            "reason": int(reason),
            **{name: _native_plain(value) for name, value in facts.items()},
        }
    )


def build_dll_trace_envelopes(
    *,
    frame_traces: Sequence[Any],
    pipeline_snapshots: Sequence[Any],
    decision_snapshots: Sequence[Any],
    policy_decisions: Sequence[Any],
    controller_trace: Any,
    final_result: Any,
    runtime_identity: Mapping[str, Any],
) -> tuple[Mapping[str, Any], ...]:
    """从同一次真实 ABI 回放生成逐帧十模块 DLL Trace。

    ``trace_schema_version`` 是本 envelope schema，不等同于公共 Controller
    原生 Trace schema；后者保存在 Controller 模块内，避免两个版本概念混用。
    """

    traces = tuple(frame_traces)
    pipelines = tuple(pipeline_snapshots)
    decisions = tuple(decision_snapshots)
    policy_outputs = tuple(policy_decisions)
    step_count = _integer(getattr(controller_trace, "step_count", None), "step_count")
    if not (
        len(traces)
        == len(pipelines)
        == len(decisions)
        == len(policy_outputs)
        == step_count
    ):
        raise DllTraceEnvelopeError(
            "逐帧 Pipeline、Controller 决策和原生 Trace 步数不一致"
        )
    steps = getattr(controller_trace, "steps", None)
    if steps is None or step_count > len(steps):
        raise DllTraceEnvelopeError("Controller Trace 步骤数组不完整")

    dll_sha256 = _nonzero_sha(
        "runtime_identity.dll_sha256", runtime_identity.get("dll_sha256")
    )
    abi_version = _integer(runtime_identity.get("abi_version"), "abi_version")
    native_trace_schema = _integer(
        runtime_identity.get("trace_schema_version"),
        "native_trace_schema_version",
    )
    build_id = str(runtime_identity.get("build_id") or f"PUBLIC-DLL-{dll_sha256[:16]}")
    final_plain = _native_plain(final_result)
    final_valid = bool(getattr(final_result, "target_valid", False))
    final_stage = _integer(getattr(final_result, "final_stage", 255), "final_stage")
    envelopes: list[Mapping[str, Any]] = []

    for index, (
        frame_trace,
        pipeline,
        decision_snapshot,
        policy_decision,
    ) in enumerate(
        zip(traces, pipelines, decisions, policy_outputs, strict=True)
    ):
        output = getattr(pipeline, "raw_output", None)
        proof = getattr(pipeline, "native_pipeline_proof", None)
        if output is None or proof is None:
            raise DllTraceEnvelopeError(
                "DLL envelope 只接受带原生 proof 的 PipelineSnapshot"
            )
        proof_sha = _nonzero_sha(
            "native_pipeline_proof_sha256", getattr(proof, "proof_sha256", None)
        )
        proof_dll = _nonzero_sha("proof.dll_sha256", getattr(proof, "dll_sha256", None))
        if proof_dll != dll_sha256:
            raise DllTraceEnvelopeError("Pipeline proof 与运行 DLL 身份不一致")

        stage_id = _integer(getattr(frame_trace, "stage_id", None), "stage_id")
        if stage_id not in (0, 1, 2):
            raise DllTraceEnvelopeError("stage_id 只能为 S0/S1/S2")
        if (
            _integer(output.stage_id, "output.stage_id") != stage_id
            or _integer(getattr(proof, "stage_id", None), "proof.stage_id") != stage_id
        ):
            raise DllTraceEnvelopeError("Frame、Pipeline 与 proof 阶段不一致")

        profile_hash = _nonzero_sha(
            "output.profile_hash", bytes(output.profile_hash).hex()
        )
        profile_version = _integer(output.profile_version, "profile_version")
        if (
            profile_hash != _nonzero_sha(
                "proof.profile_hash", getattr(proof, "profile_hash", None)
            )
            or profile_version != _integer(
                getattr(proof, "profile_version", None), "proof.profile_version"
            )
        ):
            raise DllTraceEnvelopeError("Pipeline 输出与 proof 的 Profile 身份不一致")

        step = steps[index]
        if _integer(step.stage_id, "trace_step.stage_id") != stage_id:
            raise DllTraceEnvelopeError("Controller Trace 与逐帧 Pipeline 阶段不一致")
        action = _integer(step.action, "trace_step.action")
        next_stage = _integer(step.actual_next_stage, "trace_step.actual_next_stage")
        if action != _integer(
            getattr(frame_trace, "controller_action", None),
            "frame_trace.controller_action",
        ):
            raise DllTraceEnvelopeError("Controller Trace 动作与逐帧回执不一致")
        if policy_decision is None:
            raise DllTraceEnvelopeError("生产 DLL Trace 缺少原生 StagePolicy 决策")
        policy_action = _integer(policy_decision.action, "policy.action")
        policy_would_action = _integer(
            policy_decision.would_action, "policy.would_action"
        )
        policy_reason = _integer(policy_decision.reason, "policy.reason")
        if (
            policy_would_action != _integer(step.would_action, "trace_step.would_action")
            or policy_reason != _integer(step.policy_reason, "trace_step.policy_reason")
        ):
            raise DllTraceEnvelopeError(
                "独立公共 StagePolicy 输出与 Controller 保存的策略事实不一致"
            )
        if not bool(policy_decision.shadow_only) and policy_action != action:
            raise DllTraceEnvelopeError(
                "自动模式 StagePolicy 动作与 Controller 实际动作不一致"
            )

        near = output.analysis.near_field
        environment = output.analysis.environment
        distance = output.analysis.distance
        # Controller Trace 明确规定：只有 ACCEPT 调用补偿；仅补偿成功时
        # distance_valid/distance_mm 才成立。全局 LAST 可能继续扫段，因此不能用
        # 会话最终来源阶段反推某帧是否执行过补偿。
        executed_for_frame = action == 1
        compensation_succeeded = bool(step.distance_valid)
        compensation_status = (
            _integer(step.status, "trace_step.status")
            if executed_for_frame
            else 0
        )
        compensation_reason = (
            _integer(step.reason, "trace_step.reason")
            if executed_for_frame
            else 0
        )

        modules = MappingProxyType(
            {
                "FrameCanonicalizer": _module(
                    0,
                    0,
                    canonical_frame_sha256=getattr(proof, "canonical_frame_sha256"),
                    sample_words_sha256=getattr(proof, "sample_words_sha256"),
                    sample_word_count=getattr(proof, "sample_word_count"),
                    native_pipeline_proof_sha256=proof_sha,
                ),
                "NearFieldGuard": _module(
                    _integer(near.status, "near_field.status"),
                    _integer(near.reason_flags, "near_field.reason_flags"),
                    result=near,
                ),
                "WaveProcess": _module(
                    _integer(output.status, "pipeline.status"),
                    0,
                    features=output.analysis.wave,
                    candidates=_candidate_snapshots(output),
                ),
                "SignalJudge": _module(
                    _integer(output.status, "pipeline.status"),
                    _integer(output.analysis.reason, "analysis.reason"),
                    signal_state=output.analysis.signal_state,
                    online_usable=output.analysis.online_usable,
                    qualities=_quality_snapshots(output),
                ),
                "EnvironmentGate": _module(
                    _integer(environment.status, "environment.status"),
                    _integer(environment.reason_flags, "environment.reason_flags"),
                    result=environment,
                ),
                "TargetSelector": _module(
                    _integer(output.status, "pipeline.status"),
                    _integer(output.analysis.reason, "analysis.reason"),
                    result=output.analysis.selected_target,
                ),
                "DistanceSolver": _module(
                    _integer(distance.status, "distance.status"),
                    _integer(distance.reason, "distance.reason"),
                    result=distance,
                ),
                "StagePolicy": _module(
                    _integer(policy_decision.status, "policy.status"),
                    policy_reason,
                    action=policy_action,
                    next_stage=policy_decision.to_stage,
                    would_action=policy_would_action,
                    input=output.policy_input,
                    decision=policy_decision,
                    controller_snapshot={
                        "state": _integer(
                            getattr(decision_snapshot, "state", -1),
                            "decision_snapshot.state",
                        ),
                        "retry_count": _integer(
                            getattr(decision_snapshot, "retry_count", 0),
                            "decision_snapshot.retry_count",
                        ),
                    },
                ),
                "Compensation": _module(
                    compensation_status,
                    compensation_reason,
                    executed=executed_for_frame,
                    succeeded=compensation_succeeded,
                    input_distance_mm=(
                        _integer(distance.solved_distance_mm, "solved_distance_mm")
                        if executed_for_frame and bool(distance.distance_valid)
                        else None
                    ),
                    compensated_distance_mm=(
                        _integer(step.distance_mm, "trace_step.distance_mm")
                        if compensation_succeeded
                        else None
                    ),
                ),
                "Controller": _module(
                    _integer(step.status, "trace_step.status"),
                    _integer(step.reason, "trace_step.reason"),
                    action=action,
                    next_stage=next_stage,
                    would_action=step.would_action,
                    trace_step=step,
                ),
            }
        )
        if tuple(modules) != _MODULE_ORDER:
            raise DllTraceEnvelopeError("十模块 Trace 顺序或集合被破坏")
        envelopes.append(
            MappingProxyType(
                {
                    "schema_version": DLL_TRACE_ENVELOPE_SCHEMA_VERSION,
                    "identity": MappingProxyType(
                        {
                            "frame_identity": _frame_identity(frame_trace),
                            "stage_id": stage_id,
                            "profile_hash": profile_hash,
                            "profile_version": profile_version,
                            "binary_sha256": dll_sha256,
                            "build_id": build_id,
                            "abi_version": abi_version,
                            "trace_schema_version": DLL_TRACE_ENVELOPE_SCHEMA_VERSION,
                        }
                    ),
                    "modules": modules,
                    "final_result": MappingProxyType(
                        {
                            "native_controller_trace_schema_version": native_trace_schema,
                            "session_result": final_plain,
                        }
                    ),
                }
            )
        )

    return tuple(envelopes)


__all__ = [
    "DLL_TRACE_ENVELOPE_SCHEMA_VERSION",
    "DllTraceEnvelopeError",
    "build_dll_trace_envelopes",
]
