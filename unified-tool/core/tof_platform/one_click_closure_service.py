"""统一 ToF 的一次调用软件闭环编排。

执行顺序固定为近端保护、信号判别、分段策略、距离模型、温压补偿、候选
Profile、受信任绑定和公共 DLL Controller/Trace。任一步失败立即关闭后续链，
并保留已经完成步骤的结构化结果；不连接设备、不移动滑台、不写正式数据库。
"""

from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from . import abi12
from .candidate_profile_assembly_service import (
    CandidateProfileAssemblyArtifact,
    assemble_candidate_profile,
)
from .data_router import DataRouteResult
from .frame_contract import FrameBundleRecord
from .profile_binding import CandidateProfileBinding, bind_candidate_profile_assembly
from .profile_contract import ProfileContent
from .replay_service import ReplayOptions
from .software_closure_service import SoftwareClosureResult, run_admitted_software_replay
from .stage_policy_mapping_service import (
    RoutedStagePolicyTrainingArtifact,
    train_stage_policy_from_routed_bundles,
)
from .training_execution_service import run_offline_training
from .training_dataset_collection import (
    TrainingDatasetCollection,
    bind_training_request_to_collection,
    build_training_dataset_collection,
)


ONE_CLICK_CLOSURE_SCHEMA_VERSION = 1
_OFFLINE_DOMAINS = (
    "near-field",
    "signal-judge",
    "distance-model",
    "compensation",
)


class OneClickClosureError(ValueError):
    """某个依赖步骤失败或身份未闭合。"""


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    for name in ("as_workbench_payload", "as_manifest"):
        method = getattr(value, name, None)
        if callable(method):
            return _plain(method())
    # 保留对象自定义的工作台/清单语义；没有专用出口的 slots dataclass
    # 再按声明字段递归展开，避免为 ContractVersions 等契约对象逐个硬编码。
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: _plain(getattr(value, field.name)) for field in fields(value)}
    raise OneClickClosureError(f"不可序列化的软件闭环对象: {type(value).__name__}")


@dataclass(frozen=True, slots=True)
class OneClickClosureArtifact:
    """一次软件闭环的训练、候选、绑定和 DLL Trace 汇总。"""

    training_dataset: TrainingDatasetCollection
    training_results: Mapping[str, Mapping[str, Any]]
    stage_policy: RoutedStagePolicyTrainingArtifact
    candidate: CandidateProfileAssemblyArtifact
    binding: CandidateProfileBinding
    replay: SoftwareClosureResult
    schema_version: int = ONE_CLICK_CLOSURE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != ONE_CLICK_CLOSURE_SCHEMA_VERSION:
            raise OneClickClosureError("one-click schema 不匹配")
        if set(self.training_results) != set(_OFFLINE_DOMAINS):
            raise OneClickClosureError("四类训练结果不完整")
        if type(self.training_dataset) is not TrainingDatasetCollection:
            raise OneClickClosureError("training_dataset 制品类型错误")
        self.training_dataset.assert_integrity()
        if type(self.stage_policy) is not RoutedStagePolicyTrainingArtifact:
            raise OneClickClosureError("stage_policy 制品类型错误")
        self.stage_policy.assert_integrity()
        if (
            self.stage_policy.training_dataset_collection_sha256
            != self.training_dataset.canonical_sha256
        ):
            raise OneClickClosureError("STP1 未绑定当前训练数据集合")
        self.candidate.assert_integrity()
        if (
            self.candidate.training_dataset_collection_sha256
            != self.training_dataset.canonical_sha256
        ):
            raise OneClickClosureError("候选 Profile 未绑定当前训练数据集合")
        if type(self.binding) is not CandidateProfileBinding:
            raise OneClickClosureError("candidate binding 类型错误")
        if type(self.replay) is not SoftwareClosureResult:
            raise OneClickClosureError("DLL replay 结果类型错误")
        if self.binding.assembly is not self.candidate:
            raise OneClickClosureError("Binding 未绑定当前候选汇合制品")
        binding_identity = self.binding.identity
        if (
            binding_identity["candidate_assembly_sha256"]
            != self.candidate.canonical_sha256
            or binding_identity["applied_profile_hash"]
            != self.candidate.profile_package.profile_hash
        ):
            raise OneClickClosureError("候选、Binding 与运行 Profile 身份未闭合")
        object.__setattr__(
            self,
            "training_results",
            MappingProxyType(dict(self.training_results)),
        )

    def as_workbench_payload(self) -> Mapping[str, Any]:
        return {
            "success": True,
            "schema_version": self.schema_version,
            "status": "ONE_CLICK_SOFTWARE_CLOSURE_READY",
            "steps": {
                "training-dataset": _plain(self.training_dataset),
                **{domain: _plain(result) for domain, result in self.training_results.items()},
                "stage-policy": _plain(self.stage_policy),
                "candidate-profile": _plain(self.candidate),
                "profile-binding": _plain(self.binding.identity),
                "dll-replay": _plain(self.replay.as_workbench_payload()),
            },
            "candidate_profile": _plain(self.candidate.profile_package.profile.as_manifest()),
            "training_dataset": _plain(self.training_dataset),
            "profile_binding": _plain(self.binding.identity),
            "recursive_replay": _plain(self.replay.as_workbench_payload()),
            "release_eligible": False,
            "release_blockers": list(self.candidate.release_blockers),
            "qualification": {"T1": "UNVERIFIED", "V1": "NOT_RUN", "F1": "NOT_RUN"},
            "command_sent": False,
            "device_connected": False,
            "slipway_moved": False,
            "capture_started": False,
            "production_database_written": False,
            "flash_written": False,
        }


def run_one_click_software_closure(
    *,
    runtime: abi12.Abi12Runtime,
    acquisition_profile: ProfileContent,
    bundles: Sequence[FrameBundleRecord],
    route_results: Sequence[DataRouteResult],
    training_requests: Mapping[str, Mapping[str, Any]],
    stage_policy_labels: Sequence[Mapping[str, Any]],
    stage_policy_search_spaces: Mapping[Any, Any],
    replay_bundle: FrameBundleRecord | None = None,
    replay_route_result: DataRouteResult | None = None,
    replay_options: ReplayOptions | None = None,
) -> OneClickClosureArtifact:
    """连续完成全部软件生产路径；不允许调用方跳过中间身份证明。"""

    if type(runtime) is not abi12.Abi12Runtime:
        raise OneClickClosureError("PRODUCTION_ABI12_RUNTIME_REQUIRED")
    if type(acquisition_profile) is not ProfileContent:
        raise OneClickClosureError("PROFILE_CONTENT_REQUIRED")
    requests = dict(training_requests)
    if set(requests) != set(_OFFLINE_DOMAINS):
        raise OneClickClosureError("training_requests 必须精确包含四个训练域")
    frozen_bundles = tuple(bundles)
    frozen_routes = tuple(route_results)
    if not frozen_bundles or len(frozen_bundles) != len(frozen_routes):
        raise OneClickClosureError("训练 Bundle 与 DataRouteResult 必须一一对应")
    training_dataset = build_training_dataset_collection(
        acquisition_profile=acquisition_profile,
        bundles=frozen_bundles,
        route_results=frozen_routes,
    )

    training_results: dict[str, Mapping[str, Any]] = {}
    deltas: dict[str, Mapping[str, Any]] = {}
    for domain in _OFFLINE_DOMAINS:
        bound_request = bind_training_request_to_collection(
            requests[domain], training_dataset
        )
        result = run_offline_training(domain, bound_request)
        training_results[domain] = result
        inner = result.get("result") if isinstance(result, Mapping) else None
        if result.get("success") is False or not isinstance(inner, Mapping):
            raise OneClickClosureError(f"{domain} 训练失败: {result.get('blockers')}")
        candidate_delta = inner.get("candidate_delta")
        if not isinstance(candidate_delta, Mapping):
            raise OneClickClosureError(f"{domain} 未返回候选 Delta")
        if inner.get("runtime_compatible") is not True:
            raise OneClickClosureError(
                f"{domain} 公共 C 不兼容: {inner.get('blockers')}"
            )
        deltas[domain] = candidate_delta

    stage_policy = train_stage_policy_from_routed_bundles(
        runtime=runtime,
        acquisition_profile=acquisition_profile,
        training_dataset_collection=training_dataset,
        bundles=frozen_bundles,
        route_results=frozen_routes,
        labels=stage_policy_labels,
        search_spaces=stage_policy_search_spaces,
    )
    target_bundle = frozen_bundles[0] if replay_bundle is None else replay_bundle
    target_route = frozen_routes[0] if replay_route_result is None else replay_route_result
    if type(target_bundle) is not FrameBundleRecord or type(target_route) is not DataRouteResult:
        raise OneClickClosureError("回放输入必须是强类型 Bundle/RouteResult")
    if target_route.admission_artifact is None or target_route.dataset_manifest is None:
        raise OneClickClosureError("回放 RouteResult 缺 Artifact/Manifest")
    candidate = assemble_candidate_profile(
        baseline_profile=acquisition_profile,
        training_dataset_collection=training_dataset,
        near_field_delta=deltas["near-field"],
        signal_judge_delta=deltas["signal-judge"],
        stage_policy_artifact=stage_policy,
        distance_model_delta=deltas["distance-model"],
        compensation_delta=deltas["compensation"],
        public_c_sha256=str(runtime.identity["dll_sha256"]),
    )
    binding = bind_candidate_profile_assembly(
        runtime,
        candidate,
        acquisition_profile,
        target_route.admission_artifact,
        target_route.dataset_manifest,
    )
    replay = run_admitted_software_replay(
        runtime=runtime,
        bundle=target_bundle,
        route_result=target_route,
        profile_binding=binding,
        options=ReplayOptions() if replay_options is None else replay_options,
    )
    return OneClickClosureArtifact(
        training_dataset=training_dataset,
        training_results=training_results,
        stage_policy=stage_policy,
        candidate=candidate,
        binding=binding,
        replay=replay,
    )


__all__ = [
    "ONE_CLICK_CLOSURE_SCHEMA_VERSION",
    "OneClickClosureArtifact",
    "OneClickClosureError",
    "run_one_click_software_closure",
]
