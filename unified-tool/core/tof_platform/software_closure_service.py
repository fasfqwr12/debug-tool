"""统一 ToF 软件闭环的唯一离线汇合服务。

本模块不重新实现波形、判真、跳段、拟合或补偿算法。它只把已经通过
DataRouter 的三段事务，依次绑定到 AdmissionArtifact、DatasetManifest、
ABI12 Profile、公共 DLL RangeController 和完整 Trace。任何缺失、身份漂移
或状态机借帧请求都明确失败，禁止把接口烟测提升为 T1/V1/F1 性能证据。
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping

from .abi12 import Abi12Runtime
from .admission_bridge import build_replay_admission
from .data_router import DataRouteResult
from .frame_contract import FrameBundleRecord, StageId
from .frame_marshalling import marshal_database_frame_bundle
from .profile_contract import ProfileContent
from .replay_service import ReplayOptions, StageFrameSource, TofReplayService
from .runtime_profile_materializer import (
    RuntimeProfileHandle,
    materialize_runtime_profile,
)


SOFTWARE_CLOSURE_SCHEMA_VERSION = 1


class SoftwareClosureError(RuntimeError):
    """软件闭环信任链不完整或公共 DLL 回放失败。"""


def read_software_closure_contract(
    _request: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """供工作台读取闭环能力；本入口不加载 DLL、不回放、不写存储。"""

    return {
        "success": True,
        "schema_version": SOFTWARE_CLOSURE_SCHEMA_VERSION,
        "status": "IMPLEMENTED_WAITING_FOR_ADMITTED_INPUT",
        "operation": "READ_SOFTWARE_CLOSURE_CONTRACT",
        "input_integrity": {
            "required": [
                "Abi12Runtime",
                "COMMITTED S0/S1/S2 FrameBundle",
                "DataRouteResult with AdmissionArtifact",
                "DatasetManifest schema v2",
                "acquisition ProfileContent or verified candidate binding",
            ],
            "status": "AWAITING_CALLER_INJECTION",
        },
        "pipeline": [
            "DataRouteResult.assert_integrity",
            "build_replay_admission",
            "materialize_runtime_profile / verified candidate binding",
            "marshal_database_frame_bundle",
            "TofReplayService.run",
            "RangeController + StagePipeline + Trace",
        ],
        "outputs": [
            "final controller state/result",
            "per-frame pipeline trace",
            "per-frame DLL ten-module trace envelope",
            "controller trace",
            "runtime/profile/artifact/manifest identity",
        ],
        "blockers": [
            {"code": "ADMITTED_INPUT_REQUIRED", "detail": "尚未注入本次完整三段准入结果"},
            {"code": "T1_V1_F1_NOT_PROVEN", "detail": "软件闭环不等于真实性能验收"},
        ],
        "read_only": True,
        "device_connected": False,
        "slipway_moved": False,
        "capture_started": False,
        "production_database_written": False,
        "training_started": False,
        "regression_started": False,
        "flash_written": False,
        "release_eligible": False,
    }


def _plain(value: Any) -> Any:
    """只用于输出事实摘要；不参与任何算法或参数计算。"""

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if isinstance(value, ctypes.Array):
        return [_plain(item) for item in value]
    if isinstance(value, ctypes.Structure):
        return {
            name: _plain(getattr(value, name))
            for name, *_rest in value._fields_
            if name not in {"reserved", "reserved0", "reserved1"}
        }
    if is_dataclass(value):
        return {item.name: _plain(getattr(value, item.name)) for item in fields(value)}
    return str(value)


def _trace_summary(trace: Any) -> Mapping[str, Any]:
    """保存真实有效步，不把固定容量尾部的零结构误当成执行步骤。"""

    step_count = int(getattr(trace, "step_count", 0))
    capacity = int(getattr(trace, "capacity", 0))
    if step_count < 0 or capacity <= 0 or step_count > capacity:
        raise SoftwareClosureError("TRACE_INVALID: Trace step_count/capacity 非法")
    steps = getattr(trace, "steps", None)
    if steps is None:
        raise SoftwareClosureError("TRACE_INVALID: Trace 缺少步骤数组")
    return MappingProxyType(
        {
            "trace_schema_version": int(
                getattr(trace, "trace_schema_version", 0)
            ),
            "capacity": capacity,
            "step_count": step_count,
            "overflowed": bool(getattr(trace, "overflowed", False)),
            "steps": tuple(_plain(steps[index]) for index in range(step_count)),
        }
    )


@dataclass(frozen=True, slots=True)
class SoftwareClosureResult:
    """一次完整软件回放的不可发布事实；对象仍持有原生回放结果。"""

    route_result: DataRouteResult
    runtime_profile: RuntimeProfileHandle | None
    replay_result: Any
    trace_summary: Mapping[str, Any]
    profile_binding_used: bool

    def __post_init__(self) -> None:
        if type(self.route_result) is not DataRouteResult:
            raise SoftwareClosureError("ROUTE_RESULT_REQUIRED")
        object.__setattr__(
            self, "trace_summary", MappingProxyType(dict(self.trace_summary))
        )

    @property
    def release_eligible(self) -> bool:
        """软件回放本身永远不能替代 T1、V1、跨端 Trace 和 F1。"""

        return False

    def as_workbench_payload(self) -> dict[str, Any]:
        final = self.replay_result.final_controller
        route = self.route_result
        return {
            "success": True,
            "schema_version": SOFTWARE_CLOSURE_SCHEMA_VERSION,
            "status": "SOFTWARE_REPLAY_READY",
            "route": {
                "item_id": route.item_id,
                "target_role": route.target_role.value,
                "accepted_count": len(route.accepted),
                "rejected_count": len(route.rejected),
                "admission_artifact_sha256": (
                    None
                    if route.admission_artifact is None
                    else route.admission_artifact.canonical_sha256
                ),
                "dataset_manifest_sha256": (
                    None
                    if route.dataset_manifest is None
                    else route.dataset_manifest.canonical_sha256
                ),
            },
            "runtime_identity": _plain(self.replay_result.runtime_identity),
            "profile_binding_identity": _plain(
                self.replay_result.profile_binding_identity
            ),
            "controller": {
                "state": int(final.state),
                "stage": int(final.current_stage),
                "action": int(final.action),
                "would_action": int(final.would_action),
                "reason": int(final.reason),
                "status": int(final.status),
                "done": bool(final.done),
                "result": _plain(final.result),
            },
            "consumed_frames": _plain(self.replay_result.consumed_frames),
            "pipeline_steps": int(self.replay_result.pipeline_steps),
            "frame_traces": _plain(self.replay_result.frame_traces),
            "dll_trace_envelopes": _plain(
                self.replay_result.dll_trace_envelopes
            ),
            "trace": _plain(self.trace_summary),
            "evidence_scope": self.replay_result.evidence_scope,
            "qualification": {
                "SW_M1": "SOFTWARE_REPLAY_READY",
                "T1": "NOT_PROVEN_BY_SOFTWARE_REPLAY",
                "V1": "NOT_RUN",
                "F1": "NOT_RUN",
            },
            "release_eligible": False,
            "device_connected": False,
            "slipway_moved": False,
            "production_database_written": False,
            "flash_written": False,
        }


def run_admitted_software_replay(
    *,
    runtime: Abi12Runtime,
    bundle: FrameBundleRecord,
    route_result: DataRouteResult,
    acquisition_profile: ProfileContent | None = None,
    profile_binding: Any | None = None,
    options: ReplayOptions | None = None,
) -> SoftwareClosureResult:
    """执行 DataRouter 到公共 DLL 的唯一闭环，不训练、不发布、不写设备。

    基线回放必须显式提供采集时的 ProfileContent；候选回放必须提供已经由
    ProfileBinding 服务签发的绑定。二者互斥，禁止直接把任意候选 Profile
    替换采集 Profile 后绕过 Delta、基线和 DLL 身份校验。
    """

    if type(runtime) is not Abi12Runtime:
        raise SoftwareClosureError("PRODUCTION_ABI12_RUNTIME_REQUIRED")
    if type(bundle) is not FrameBundleRecord:
        raise SoftwareClosureError("FRAME_BUNDLE_REQUIRED")
    if type(route_result) is not DataRouteResult:
        raise SoftwareClosureError("DATA_ROUTE_RESULT_REQUIRED")
    route_result.assert_integrity()
    if route_result.rejected or len(route_result.accepted) != 3:
        raise SoftwareClosureError("INPUT_INCOMPLETE: 三段事务未被原子准入")
    if route_result.admission_artifact is None:
        raise SoftwareClosureError("ADMISSION_ARTIFACT_REQUIRED")
    if route_result.dataset_manifest is None:
        raise SoftwareClosureError("DATASET_MANIFEST_V2_REQUIRED")
    if bundle.truth_group_id != route_result.admission_artifact.truth_group_id:
        raise SoftwareClosureError("CONFIG_MISMATCH: Bundle 与 Artifact 真值组不一致")
    if (acquisition_profile is None) == (profile_binding is None):
        raise SoftwareClosureError(
            "PROFILE_INPUT_CONFLICT: 基线 Profile 与候选 Binding 必须且只能提供一个"
        )

    runtime_profile: RuntimeProfileHandle | None = None
    if acquisition_profile is not None:
        if type(acquisition_profile) is not ProfileContent:
            raise SoftwareClosureError("PROFILE_CONTENT_REQUIRED")
        if acquisition_profile.content_sha256 != bundle.profile_hash:
            raise SoftwareClosureError(
                "CONFIG_MISMATCH: ProfileContent 与采集 Bundle 身份不一致"
            )
        runtime_profile = materialize_runtime_profile(acquisition_profile)

    admission = build_replay_admission(
        route_result.admission_artifact, route_result.dataset_manifest
    )
    active_profile = runtime_profile if runtime_profile is not None else profile_binding
    stage_records = {
        int(stage): (
            marshal_database_frame_bundle(
                bundle, stage, profile=active_profile, runtime=runtime
            ),
        )
        for stage in StageId
    }
    replay = TofReplayService(runtime).run(
        admission=admission,
        frame_source=StageFrameSource(bundle.truth_group_id, stage_records),
        profile=runtime_profile,
        profile_binding=profile_binding,
        options=ReplayOptions() if options is None else options,
    )
    if not replay.final_controller.done or int(replay.final_controller.status) != 0:
        raise SoftwareClosureError("CONTROLLER_NOT_DONE: 公共状态机未正常结束")
    summary = _trace_summary(replay.trace)
    if int(summary["step_count"]) != int(replay.final_controller.trace_step_count):
        raise SoftwareClosureError("TRACE_STEP_COUNT_MISMATCH")
    return SoftwareClosureResult(
        route_result=route_result,
        runtime_profile=runtime_profile,
        replay_result=replay,
        trace_summary=summary,
        profile_binding_used=profile_binding is not None,
    )


def run_capture_execution_replay(
    *,
    runtime: Abi12Runtime,
    capture_execution: Any,
    acquisition_profile: ProfileContent | None = None,
    profile_binding: Any | None = None,
    options: ReplayOptions | None = None,
) -> SoftwareClosureResult:
    """把工作包 B 的强类型结果接入闭环；不接受同形 dict 冒充证明。"""

    if not bool(getattr(capture_execution, "ready", False)):
        raise SoftwareClosureError("CAPTURE_EXECUTION_NOT_READY")
    bundle = getattr(capture_execution, "bundle", None)
    route_result = getattr(capture_execution, "route_result", None)
    return run_admitted_software_replay(
        runtime=runtime,
        bundle=bundle,
        route_result=route_result,
        acquisition_profile=acquisition_profile,
        profile_binding=profile_binding,
        options=options,
    )


__all__ = [
    "SOFTWARE_CLOSURE_SCHEMA_VERSION",
    "SoftwareClosureError",
    "SoftwareClosureResult",
    "read_software_closure_contract",
    "run_admitted_software_replay",
    "run_capture_execution_replay",
]
