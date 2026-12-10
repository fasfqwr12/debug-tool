"""把已准入三段波形转换为公共 DLL 策略输入并训练 STP1。

本模块不在 Python 中重算强度、SNR、脉宽、频率或稳定性。每条观察都先经过
数据库适配、Canonicalizer 和唯一 StagePipeline，再由运行时签发的 proof 构造
NativePolicyObservation。标签只描述受控场景事实，旧策略动作不得成为训练真值。
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from . import abi12
from .data_router import DataRouteResult
from .frame_contract import FrameBundleRecord, StageId
from .frame_marshalling import marshal_database_frame_bundle
from .profile_contract import ProfileContent
from .runtime_profile_materializer import RuntimeProfileHandle, materialize_runtime_profile
from .training_common import (
    canonical_identity,
    require_bool,
    require_int,
    require_mapping,
    require_sequence,
    require_sha256,
    require_text,
)
from .training_service import (
    DEFAULT_STAGE_POLICY_COST_RECIPE,
    ControlledPolicyFacts,
    DeterministicStagePolicySearchSpace,
    ExplicitStagePolicyLabel,
    NativePolicyObservation,
    PolicyLabelKind,
    StagePolicyAction,
    StagePolicyLinearV1Candidate,
    StagePolicyTrainingRequest,
    StagePolicyTrainingResult,
    TrainingStatus,
    search_stage_policy,
)
from .training_dataset_collection import (
    TrainingDatasetCollection,
    build_training_dataset_collection,
)


STAGE_POLICY_MAPPING_SCHEMA_VERSION = 2
_CANDIDATE_FIELDS = frozenset(
    {
        "required_feature_mask",
        "optional_feature_mask",
        "strength_weight_q16",
        "snr_weight_q16",
        "width_weight_q16",
        "frequency_weight_q16",
        "stability_weight_q16",
        "bias_q16",
        "accept_threshold_q16",
        "s0_goto_s1_threshold_q16",
        "ambiguity_margin_q16",
        "max_retries",
    }
)
_FACT_FIELDS = frozenset(
    {
        "near_guard_pass",
        "signal_valid",
        "target_identity_correct",
        "model_covered",
        "distance_quality_pass",
        "repeat_stable",
    }
)


class StagePolicyMappingError(ValueError):
    """路由数据、公共 DLL 观察、标签或搜索空间不能形成可信训练输入。"""


def _stage(value: Any, path: str) -> StageId:
    """统一接受 0/1/2、S0/S1/S2，其他值直接拒绝。"""

    if isinstance(value, str):
        text = value.strip().upper()
        if text in {"S0", "S1", "S2"}:
            return StageId(int(text[1]))
    try:
        return StageId(value)
    except (TypeError, ValueError) as exc:
        raise StagePolicyMappingError(f"{path} 非法: {value}") from exc


def _action(value: Any, path: str) -> StagePolicyAction:
    """动作名称与公共 C 数值共用同一枚举。"""

    if isinstance(value, str):
        try:
            return StagePolicyAction[value.strip().upper()]
        except KeyError:
            pass
    try:
        return StagePolicyAction(value)
    except (TypeError, ValueError) as exc:
        raise StagePolicyMappingError(f"{path} 非法: {value}") from exc


def _label_index(values: Sequence[Mapping[str, Any]]) -> Mapping[tuple[str, StageId], Mapping[str, Any]]:
    """标签只按真值组和阶段绑定；capture_id 在 DLL 观察产生后再次核对。"""

    result: dict[tuple[str, StageId], Mapping[str, Any]] = {}
    for index, raw in enumerate(values):
        item = require_mapping(f"labels[{index}]", raw)
        truth_group_id = require_text(
            f"labels[{index}].truth_group_id", item.get("truth_group_id")
        )
        stage = _stage(item.get("stage_id"), f"labels[{index}].stage_id")
        key = (truth_group_id, stage)
        if key in result:
            raise StagePolicyMappingError(f"标签重复: {truth_group_id}/{stage.name}")
        result[key] = item
    return MappingProxyType(result)


def _candidate(raw: Mapping[str, Any], path: str) -> StagePolicyLinearV1Candidate:
    """逐字段构造定点候选，不允许未知参数或浮点隐式量化。"""

    item = require_mapping(path, raw)
    missing = tuple(sorted(_CANDIDATE_FIELDS - set(item)))
    extras = tuple(sorted(set(item) - _CANDIDATE_FIELDS))
    if missing or extras:
        raise StagePolicyMappingError(
            f"{path} 字段不完整: missing={missing}, extras={extras}"
        )
    return StagePolicyLinearV1Candidate(
        **{
            name: require_int(
                f"{path}.{name}",
                item[name],
                minimum=(0 if name in {"required_feature_mask", "optional_feature_mask", "ambiguity_margin_q16", "max_retries"} else -(1 << 31)),
                maximum=(
                    0xFF
                    if name == "max_retries"
                    else (1 << 16)
                    if name == "ambiguity_margin_q16"
                    else 0xFFFFFFFF
                    if name in {"required_feature_mask", "optional_feature_mask"}
                    else (1 << 31) - 1
                ),
            )
            for name in _CANDIDATE_FIELDS
        }
    )


def _search_spaces(value: Mapping[Any, Any]) -> Mapping[StageId, DeterministicStagePolicySearchSpace]:
    """三个阶段分别拥有候选集合，但仍调用同一个搜索器。"""

    source = require_mapping("search_spaces", value)
    result: dict[StageId, DeterministicStagePolicySearchSpace] = {}
    for raw_stage, raw in source.items():
        stage = _stage(raw_stage, "search_spaces key")
        item = require_mapping(f"search_spaces.{stage.name}", raw)
        candidates = tuple(
            _candidate(candidate, f"search_spaces.{stage.name}.candidates[{index}]")
            for index, candidate in enumerate(
                require_sequence(
                    f"search_spaces.{stage.name}.candidates",
                    item.get("candidates"),
                    minimum=1,
                )
            )
        )
        result[stage] = DeterministicStagePolicySearchSpace(
            search_id=require_text(
                f"search_spaces.{stage.name}.search_id",
                item.get("search_id", f"ROUTED_STP1_{stage.name}_V1"),
            ),
            candidates=candidates,
        )
    if set(result) != set(StageId):
        raise StagePolicyMappingError("search_spaces 必须完整覆盖 S0、S1、S2")
    return MappingProxyType(result)


def _facts(item: Mapping[str, Any], action: StagePolicyAction | None, path: str) -> ControlledPolicyFacts:
    """六项真假来自受控场景；动作成本只由冻结成本配方生成。"""

    raw = require_mapping(f"{path}.facts", item.get("facts"))
    missing = tuple(sorted(_FACT_FIELDS - set(raw)))
    extras = tuple(sorted(set(raw) - _FACT_FIELDS))
    if missing or extras:
        raise StagePolicyMappingError(
            f"{path}.facts 字段不完整: missing={missing}, extras={extras}"
        )
    stage_cost = (
        DEFAULT_STAGE_POLICY_COST_RECIPE.invalid_action_cost
        if action is None
        else DEFAULT_STAGE_POLICY_COST_RECIPE.cost_for(action)
    )
    return ControlledPolicyFacts(
        **{
            name: require_bool(f"{path}.facts.{name}", raw[name])
            for name in _FACT_FIELDS
        },
        stage_cost=stage_cost,
    )


@dataclass(frozen=True, slots=True)
class RoutedStagePolicyTrainingArtifact:
    """三段公共 DLL 观察、标签、训练结果与 Delta 的内容寻址制品。"""

    baseline_profile_sha256: str
    training_dataset_collection_sha256: str
    admission_artifact_sha256s: tuple[str, ...]
    source_dataset_manifest_sha256s: tuple[str, ...]
    dataset_role: str
    results: tuple[StagePolicyTrainingResult, ...]
    schema_version: int = STAGE_POLICY_MAPPING_SCHEMA_VERSION
    canonical_sha256: str = ""
    canonical_crc32: int = 0
    canonical_size_bytes: int = 0

    def __post_init__(self) -> None:
        if self.schema_version != STAGE_POLICY_MAPPING_SCHEMA_VERSION:
            raise StagePolicyMappingError("stage-policy mapping schema 不匹配")
        results = tuple(sorted(self.results, key=lambda item: int(item.stage_id)))
        if tuple(item.stage_id for item in results) != tuple(StageId):
            raise StagePolicyMappingError("训练结果必须严格覆盖 S0、S1、S2")
        if any(
            item.status is not TrainingStatus.SUCCESS or item.delta_package is None
            for item in results
        ):
            raise StagePolicyMappingError("三个阶段都成功后才能形成候选 Delta 集")
        for item in results:
            item.assert_integrity()
            if item.acquisition_profile_hash != self.baseline_profile_sha256:
                raise StagePolicyMappingError("STP1 结果未绑定同一采集 Profile")
        object.__setattr__(self, "results", results)
        object.__setattr__(self, "baseline_profile_sha256", require_sha256(
            "baseline_profile_sha256", self.baseline_profile_sha256
        ))
        object.__setattr__(
            self,
            "training_dataset_collection_sha256",
            require_sha256(
                "training_dataset_collection_sha256",
                self.training_dataset_collection_sha256,
            ),
        )
        artifact_ids = tuple(sorted({
            require_sha256("admission_artifact_sha256s", item)
            for item in self.admission_artifact_sha256s
        }))
        manifest_ids = tuple(sorted({
            require_sha256("source_dataset_manifest_sha256s", item)
            for item in self.source_dataset_manifest_sha256s
        }))
        if not artifact_ids or not manifest_ids or len(artifact_ids) != len(manifest_ids):
            raise StagePolicyMappingError("训练数据集合身份为空或 Artifact/Manifest 数量不一致")
        object.__setattr__(self, "admission_artifact_sha256s", artifact_ids)
        object.__setattr__(self, "source_dataset_manifest_sha256s", manifest_ids)
        role = require_text("dataset_role", self.dataset_role).upper()
        if role not in {"TRAIN", "SYNTHETIC", "DIAGNOSTIC"}:
            raise StagePolicyMappingError("STP1 数据角色非法")
        object.__setattr__(self, "dataset_role", role)
        sha, crc, size = canonical_identity(self._content_manifest())
        object.__setattr__(self, "canonical_sha256", sha)
        object.__setattr__(self, "canonical_crc32", crc)
        object.__setattr__(self, "canonical_size_bytes", size)
        self.assert_integrity()

    @property
    def delta_packages(self) -> tuple[Any, ...]:
        return tuple(item.delta_package for item in self.results)

    def _content_manifest(self) -> Mapping[str, Any]:
        return {
            "schema_version": self.schema_version,
            "baseline_profile_sha256": self.baseline_profile_sha256,
            "training_dataset_collection_sha256": (
                self.training_dataset_collection_sha256
            ),
            "admission_artifact_sha256s": self.admission_artifact_sha256s,
            "source_dataset_manifest_sha256s": (
                self.source_dataset_manifest_sha256s
            ),
            "dataset_role": self.dataset_role,
            "results": tuple(item.as_manifest() for item in self.results),
        }

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            **self._content_manifest(),
            "canonical_sha256": self.canonical_sha256,
            "canonical_crc32": self.canonical_crc32,
            "canonical_size_bytes": self.canonical_size_bytes,
            "release_eligible": False,
            "qualification": {"T1": "UNVERIFIED", "V1": "NOT_RUN", "F1": "NOT_RUN"},
        }

    def assert_integrity(self) -> None:
        """复验全部 S0/S1/S2 结果和集合内容身份，禁止只检查第一段。"""

        if tuple(item.stage_id for item in self.results) != tuple(StageId):
            raise StagePolicyMappingError("STP1 制品不再完整覆盖 S0/S1/S2")
        for item in self.results:
            item.assert_integrity()
            if item.acquisition_profile_hash != self.baseline_profile_sha256:
                raise StagePolicyMappingError("STP1 结果基线身份已失效")
        sha, crc, size = canonical_identity(self._content_manifest())
        if (sha, crc, size) != (
            self.canonical_sha256,
            self.canonical_crc32,
            self.canonical_size_bytes,
        ):
            raise StagePolicyMappingError("STP1 路由训练制品 canonical 身份已失效")


def train_stage_policy_from_routed_bundles(
    *,
    runtime: abi12.Abi12Runtime,
    acquisition_profile: ProfileContent | RuntimeProfileHandle,
    training_dataset_collection: TrainingDatasetCollection,
    bundles: Sequence[FrameBundleRecord],
    route_results: Sequence[DataRouteResult],
    labels: Sequence[Mapping[str, Any]],
    search_spaces: Mapping[Any, Any],
) -> RoutedStagePolicyTrainingArtifact:
    """从真实 DataRouter 事务提取三段策略输入并复用唯一 STP1 搜索器。"""

    if type(runtime) is not abi12.Abi12Runtime:
        raise StagePolicyMappingError("PRODUCTION_ABI12_RUNTIME_REQUIRED")
    if type(acquisition_profile) is ProfileContent:
        profile_handle = materialize_runtime_profile(acquisition_profile)
        baseline_hash = acquisition_profile.content_sha256
    elif type(acquisition_profile) is RuntimeProfileHandle:
        profile_handle = acquisition_profile
        baseline_hash = acquisition_profile.content_sha256
    else:
        raise StagePolicyMappingError("ACQUISITION_PROFILE_CONTENT_OR_HANDLE_REQUIRED")
    frozen_bundles = tuple(bundles)
    frozen_routes = tuple(route_results)
    if not frozen_bundles or len(frozen_bundles) != len(frozen_routes):
        raise StagePolicyMappingError("bundles 与 route_results 必须非空且一一对应")
    if type(training_dataset_collection) is not TrainingDatasetCollection:
        raise StagePolicyMappingError("TRAINING_DATASET_COLLECTION_REQUIRED")
    training_dataset_collection.assert_integrity()
    rebuilt_collection = build_training_dataset_collection(
        acquisition_profile=(
            acquisition_profile
            if type(acquisition_profile) is ProfileContent
            else acquisition_profile.profile_content
        ),
        bundles=frozen_bundles,
        route_results=frozen_routes,
    )
    if (
        rebuilt_collection.canonical_sha256
        != training_dataset_collection.canonical_sha256
        or training_dataset_collection.profile_sha256 != baseline_hash
    ):
        raise StagePolicyMappingError(
            "STP1 输入未绑定调用方冻结的训练数据集合"
        )
    label_map = _label_index(tuple(labels))
    spaces = _search_spaces(search_spaces)
    observations: dict[StageId, list[NativePolicyObservation]] = {
        stage: [] for stage in StageId
    }
    explicit_labels: dict[StageId, list[ExplicitStagePolicyLabel]] = {
        stage: [] for stage in StageId
    }
    artifact_ids: list[str] = []
    manifest_ids: list[str] = []

    for bundle_index, (bundle, route) in enumerate(zip(frozen_bundles, frozen_routes)):
        if type(bundle) is not FrameBundleRecord or type(route) is not DataRouteResult:
            raise StagePolicyMappingError("只接受强类型 FrameBundleRecord/DataRouteResult")
        route.assert_integrity()
        if route.rejected or len(route.accepted) != 3:
            raise StagePolicyMappingError(f"bundle[{bundle_index}] 未原子准入三段")
        if route.admission_artifact is None or route.dataset_manifest is None:
            raise StagePolicyMappingError(f"bundle[{bundle_index}] 缺 Artifact/Manifest")
        if bundle.profile_hash != baseline_hash:
            raise StagePolicyMappingError(f"bundle[{bundle_index}] Profile hash 与基线不一致")
        if route.admission_artifact.truth_group_id != bundle.truth_group_id:
            raise StagePolicyMappingError(f"bundle[{bundle_index}] 真值组身份不一致")
        artifact_ids.append(route.admission_artifact.canonical_sha256)
        manifest_ids.append(route.dataset_manifest.canonical_sha256)
        slots = bundle.slot_map()
        for stage in StageId:
            slot = slots.get(stage)
            if slot is None or slot.frame is None:
                raise StagePolicyMappingError(
                    f"bundle[{bundle_index}] 缺少 {stage.name} 实际波形"
                )
            raw = marshal_database_frame_bundle(
                bundle, stage, profile=profile_handle, runtime=runtime
            )
            canonical = runtime.canonicalize(raw)
            accumulator = runtime.reset_accumulator(profile_handle, int(stage))
            pipeline = runtime.analyze_stage(
                canonical,
                profile_handle,
                accumulator,
                execution_mode=0,
                target_mode=0,
                retry_count=0,
                environment_mask=None,
            )
            if not pipeline.is_terminal_frame:
                raise StagePolicyMappingError(
                    f"{bundle.truth_group_id}/{stage.name} 不是累加终帧，必须补采而非复制波形"
                )
            item_id = f"STP1_{stage.name}_ROUTED_V1"
            sample_id = f"{bundle.truth_group_id}:{stage.name}:{slot.frame.capture_id}"
            observation = NativePolicyObservation.from_pipeline_snapshot(
                sample_id,
                runtime,
                profile_handle,
                pipeline,
                training_item_id=item_id,
                recipe_sha256=DEFAULT_STAGE_POLICY_COST_RECIPE.canonical_sha256,
                truth_group_id=bundle.truth_group_id,
                capture_id=slot.frame.capture_id,
            )
            spec = label_map.get((bundle.truth_group_id, stage))
            if spec is None:
                raise StagePolicyMappingError(
                    f"缺少 {bundle.truth_group_id}/{stage.name} 受控事实标签"
                )
            expected_capture = spec.get("capture_id")
            if expected_capture is not None and expected_capture != slot.frame.capture_id:
                raise StagePolicyMappingError(
                    f"{bundle.truth_group_id}/{stage.name} 标签 capture_id 不匹配"
                )
            kind_text = str(spec.get("kind", "ACTION")).strip().upper()
            try:
                kind = PolicyLabelKind(kind_text)
            except ValueError as exc:
                raise StagePolicyMappingError(f"标签 kind 非法: {kind_text}") from exc
            action = (
                None
                if kind is PolicyLabelKind.HARDWARE_GAP
                else _action(spec.get("expected_action"), f"{sample_id}.expected_action")
            )
            label = ExplicitStagePolicyLabel(
                sample_id=sample_id,
                training_item_id=item_id,
                recipe_sha256=DEFAULT_STAGE_POLICY_COST_RECIPE.canonical_sha256,
                truth_group_id=bundle.truth_group_id,
                capture_id=slot.frame.capture_id,
                stage_id=stage,
                stage_config_hash=observation.stage_config_hash,
                observation_sha256=observation.observation_sha256,
                native_pipeline_proof_sha256=observation.native_pipeline_proof_sha256,
                facts=_facts(spec, action, sample_id),
                expected_action=action,
                kind=kind,
                known_target=require_bool(
                    f"{sample_id}.known_target", spec.get("known_target", True)
                ),
                must_pass=require_bool(
                    f"{sample_id}.must_pass", spec.get("must_pass", True)
                ),
                baseline_action_for_comparison=(
                    None
                    if spec.get("baseline_action_for_comparison") is None
                    else _action(
                        spec.get("baseline_action_for_comparison"),
                        f"{sample_id}.baseline_action_for_comparison",
                    )
                ),
            )
            observations[stage].append(observation)
            explicit_labels[stage].append(label)

    if set(label_map) != {
        (bundle.truth_group_id, stage)
        for bundle in frozen_bundles
        for stage in StageId
    }:
        raise StagePolicyMappingError("labels 含未消费项或缺少精确三段项")
    results = []
    for stage in StageId:
        request = StagePolicyTrainingRequest(
            training_item_id=f"STP1_{stage.name}_ROUTED_V1",
            stage_id=stage,
            observations=tuple(observations[stage]),
            labels=tuple(explicit_labels[stage]),
            search_space=spaces[stage],
        )
        result = search_stage_policy(runtime, profile_handle, request)
        if result.status is not TrainingStatus.SUCCESS or result.delta_package is None:
            raise StagePolicyMappingError(
                f"{stage.name} STP1 无可用候选: {result.reason_code.value}"
            )
        results.append(result)
    return RoutedStagePolicyTrainingArtifact(
        baseline_profile_sha256=baseline_hash,
        training_dataset_collection_sha256=(
            training_dataset_collection.canonical_sha256
        ),
        admission_artifact_sha256s=tuple(artifact_ids),
        source_dataset_manifest_sha256s=tuple(manifest_ids),
        dataset_role=training_dataset_collection.dataset_role.value,
        results=tuple(results),
    )


__all__ = [
    "STAGE_POLICY_MAPPING_SCHEMA_VERSION",
    "RoutedStagePolicyTrainingArtifact",
    "StagePolicyMappingError",
    "train_stage_policy_from_routed_bundles",
]
