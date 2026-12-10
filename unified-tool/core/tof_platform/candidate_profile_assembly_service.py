"""把五类训练增量汇合为一个可物化、可回滚的完整候选 Profile。

本服务只处理已经准入的离线训练制品，不读取数据库、不连接设备，也不写
Flash。采集 Profile 始终作为不可变基线；候选 Profile 使用更高版本和独立内容
身份。训练真值、反射率和滑台位置只存在于训练制品中，不进入 MCU 在线参数。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from .frame_contract import StageId
from .profile_contract import (
    CanonicalBlock,
    ModelBinding,
    ModelRoute,
    ProductMode,
    ProfileContent,
    ProfilePackage,
    ProfileProvenanceScope,
    ProfileReleasePolicy,
    SignalClass,
    StagePolicyIndependentGatesDeltaPackage,
    StageProfileConfig,
    bind_stage_config_canonical_hash,
)
from .stage_policy_mapping_service import RoutedStagePolicyTrainingArtifact
from .training_dataset_collection import TrainingDatasetCollection
from .training_common import (
    TrainingDataError,
    TrainingDeltaArtifact,
    TrainingIdentity,
    canonical_identity,
    require_bool,
    require_int,
    require_mapping,
    require_sequence,
    require_sha256,
    require_text,
)


CANDIDATE_PROFILE_ASSEMBLY_SCHEMA_VERSION = 2
_TRAINING_DOMAINS = (
    "near-field",
    "signal-judge",
    "distance-model",
    "compensation",
)
_STAGE_REPLACEMENT_SECTIONS = frozenset(
    {"NEAR_FIELD", "SIGNAL_JUDGE", "ENVIRONMENT", "STAGE_POLICY"}
)


class CandidateProfileAssemblyError(ValueError):
    """训练增量、基线身份或完整候选 Profile 无法形成闭环。"""


def _exact(name: str, value: Any, fields: frozenset[str]) -> Mapping[str, Any]:
    """拒绝未知字段和隐式默认，避免序列化制品悄悄改变语义。"""

    data = require_mapping(name, value)
    actual = set(data)
    missing = tuple(sorted(fields - actual))
    extras = tuple(sorted(actual - fields))
    if missing or extras:
        raise CandidateProfileAssemblyError(
            f"{name} 字段不完整: missing={missing}, extras={extras}"
        )
    return data


def _canonical_block(value: Any, path: str) -> CanonicalBlock:
    """从训练制品逐字段重建参数块，并复验 SHA、CRC 和长度。"""

    if isinstance(value, CanonicalBlock):
        value = value.as_manifest()
    data = _exact(
        path,
        value,
        frozenset(
            {
                "section_id",
                "schema_version",
                "payload",
                "content_sha256",
                "content_crc32",
                "content_size_bytes",
            }
        ),
    )
    block = CanonicalBlock(
        section_id=require_text(f"{path}.section_id", data["section_id"]),
        schema_version=require_int(
            f"{path}.schema_version", data["schema_version"], minimum=1, maximum=0xFFFFFFFF
        ),
        payload=require_mapping(f"{path}.payload", data["payload"]),
    )
    block.verify_identity(
        require_sha256(f"{path}.content_sha256", data["content_sha256"]),
        require_int(
            f"{path}.content_crc32", data["content_crc32"], minimum=0, maximum=0xFFFFFFFF
        ),
    )
    expected_size = require_int(
        f"{path}.content_size_bytes", data["content_size_bytes"], minimum=1
    )
    if block.content_size_bytes != expected_size:
        raise CandidateProfileAssemblyError(f"{path} canonical 长度不匹配")
    return block


def _training_delta(value: Any, domain: str) -> TrainingDeltaArtifact:
    """统一接收强类型结果或 API manifest，但始终重新计算内容身份。"""

    if isinstance(value, Mapping) and "candidate_delta" in value:
        value = value["candidate_delta"]
    if isinstance(value, TrainingDeltaArtifact):
        value = value.as_manifest()
    data = _exact(
        f"{domain}.candidate_delta",
        value,
        frozenset(
            {
                "schema_version",
                "domain_id",
                "delta_kind",
                "identity",
                "parameter_blocks",
                "model_deltas",
                "metrics",
                "runtime_compatible",
                "runtime_blockers",
                "canonical_sha256",
                "canonical_crc32",
                "canonical_size_bytes",
            }
        ),
    )
    identity_data = _exact(
        f"{domain}.identity",
        data["identity"],
        frozenset(
            {
                "schema_version",
                "profile_sha256",
                "training_dataset_collection_sha256",
                "admission_artifact_sha256s",
                "source_dataset_manifest_sha256s",
                "dataset_role",
            }
        ),
    )
    identity = TrainingIdentity(
        schema_version=require_int(
            f"{domain}.identity.schema_version",
            identity_data["schema_version"],
            minimum=2,
            maximum=2,
        ),
        profile_sha256=identity_data["profile_sha256"],
        training_dataset_collection_sha256=(
            identity_data["training_dataset_collection_sha256"]
        ),
        admission_artifact_sha256s=tuple(require_sequence(
            f"{domain}.identity.admission_artifact_sha256s",
            identity_data["admission_artifact_sha256s"],
            minimum=1,
        )),
        source_dataset_manifest_sha256s=tuple(require_sequence(
            f"{domain}.identity.source_dataset_manifest_sha256s",
            identity_data["source_dataset_manifest_sha256s"],
            minimum=1,
        )),
        dataset_role=identity_data["dataset_role"],
    )
    blocks = tuple(
        _canonical_block(item, f"{domain}.parameter_blocks[{index}]")
        for index, item in enumerate(
            require_sequence(
                f"{domain}.parameter_blocks", data["parameter_blocks"], minimum=0
            )
        )
    )
    model_deltas = tuple(
        require_mapping(f"{domain}.model_deltas[{index}]", item)
        for index, item in enumerate(
            require_sequence(f"{domain}.model_deltas", data["model_deltas"], minimum=0)
        )
    )
    blockers = tuple(
        require_text(f"{domain}.runtime_blockers[{index}]", item)
        for index, item in enumerate(
            require_sequence(
                f"{domain}.runtime_blockers", data["runtime_blockers"], minimum=0
            )
        )
    )
    artifact = TrainingDeltaArtifact(
        schema_version=require_int(
            f"{domain}.schema_version", data["schema_version"], minimum=1, maximum=1
        ),
        domain_id=require_text(f"{domain}.domain_id", data["domain_id"]),
        delta_kind=require_text(f"{domain}.delta_kind", data["delta_kind"]),
        identity=identity,
        parameter_blocks=blocks,
        model_deltas=model_deltas,
        metrics=require_mapping(f"{domain}.metrics", data["metrics"]),
        runtime_compatible=require_bool(
            f"{domain}.runtime_compatible", data["runtime_compatible"]
        ),
        runtime_blockers=blockers,
    )
    if artifact.domain_id != domain:
        raise CandidateProfileAssemblyError(
            f"训练域错路由: 期望 {domain}，实际 {artifact.domain_id}"
        )
    if (
        artifact.canonical_sha256
        != require_sha256(f"{domain}.canonical_sha256", data["canonical_sha256"])
        or artifact.canonical_crc32
        != require_int(
            f"{domain}.canonical_crc32",
            data["canonical_crc32"],
            minimum=0,
            maximum=0xFFFFFFFF,
        )
        or artifact.canonical_size_bytes
        != require_int(
            f"{domain}.canonical_size_bytes", data["canonical_size_bytes"], minimum=1
        )
    ):
        raise CandidateProfileAssemblyError(f"{domain} Delta canonical 身份不匹配")
    return artifact


def _stage_policy_packages(
    values: Mapping[Any, Any] | Sequence[Any],
) -> tuple[StagePolicyIndependentGatesDeltaPackage, ...]:
    """把三个STG2独立门Delta按S0/S1/S2排序，禁止旧权重包混入。"""

    source = tuple(values.values()) if isinstance(values, Mapping) else tuple(values)
    if len(source) != 3 or any(
        type(item) is not StagePolicyIndependentGatesDeltaPackage for item in source
    ):
        raise CandidateProfileAssemblyError(
            "stage_policy_deltas必须提供三个强类型STG2独立门Delta，禁止STP1权重包"
        )
    packages = tuple(sorted(source, key=lambda item: int(item.target_stage)))
    if tuple(item.target_stage for item in packages) != tuple(StageId):
        raise CandidateProfileAssemblyError("STG2 Delta必须严格覆盖S0、S1、S2")
    for item in packages:
        item.assert_integrity()
    return packages


def _block_by_stage(
    artifact: TrainingDeltaArtifact,
    section_id: str,
) -> Mapping[StageId, CanonicalBlock]:
    """按参数块内部 stage_id 路由，禁止依赖数组顺序猜测阶段。"""

    result: dict[StageId, CanonicalBlock] = {}
    for block in artifact.parameter_blocks:
        if block.section_id != section_id:
            continue
        raw_stage = block.payload.get("stage_id")
        try:
            stage = StageId(raw_stage)
        except (TypeError, ValueError) as exc:
            raise CandidateProfileAssemblyError(
                f"{artifact.domain_id}/{section_id} stage_id 非法"
            ) from exc
        if stage in result:
            raise CandidateProfileAssemblyError(
                f"{artifact.domain_id}/{section_id} 重复 {stage.name}"
            )
        result[stage] = block
    if set(result) != set(StageId):
        missing = tuple(stage.name for stage in StageId if stage not in result)
        raise CandidateProfileAssemblyError(
            f"{artifact.domain_id}/{section_id} 未完整覆盖三段: {missing}"
        )
    return MappingProxyType(result)


def _full_stage_policy_block(
    baseline: StageProfileConfig,
    package: StagePolicyIndependentGatesDeltaPackage,
) -> CanonicalBlock:
    """用强类型Delta的完整STG2块替换旧策略，不继承任何权重字段。"""

    blocks = tuple(
        item for item in baseline.parameter_blocks if item.section_id == "STAGE_POLICY"
    )
    if len(blocks) != 1:
        raise CandidateProfileAssemblyError(
            f"{baseline.stage_id.name} 基线必须且只能有一个 STAGE_POLICY"
        )
    if blocks[0].schema_version != 1:
        raise CandidateProfileAssemblyError("基线STAGE_POLICY schema必须为1")
    replacement = package.replacement_independent_gates
    if replacement.schema_version != 1:
        raise CandidateProfileAssemblyError("当前候选只支持STG2 schema v1")
    if replacement.payload.get("stage_id") != int(baseline.stage_id):
        raise CandidateProfileAssemblyError("STG2替换块与目标阶段不一致")
    return replacement


def _model_binding(value: Mapping[str, Any], index: int) -> ModelBinding:
    """按完整四维路由重建模型；stage_id 从不代替 model_id。"""

    path = f"distance-model.model_deltas[{index}]"
    data = _exact(
        path,
        value,
        frozenset(
            {
                "route",
                "model_id",
                "model_version",
                "required_input_mask",
                "capability_mask",
                "parameters",
            }
        ),
    )
    route_data = _exact(
        f"{path}.route",
        data["route"],
        frozenset(
            {
                "product_mode",
                "stage_id",
                "signal_class",
                "feature_schema_version",
            }
        ),
    )
    return ModelBinding(
        route=ModelRoute(
            product_mode=ProductMode(route_data["product_mode"]),
            stage_id=StageId(route_data["stage_id"]),
            signal_class=SignalClass(route_data["signal_class"]),
            feature_schema_version=require_int(
                f"{path}.route.feature_schema_version",
                route_data["feature_schema_version"],
                minimum=1,
                maximum=0xFFFFFFFF,
            ),
        ),
        model_id=require_int(f"{path}.model_id", data["model_id"], minimum=1),
        model_version=require_int(
            f"{path}.model_version", data["model_version"], minimum=1
        ),
        required_input_mask=require_int(
            f"{path}.required_input_mask",
            data["required_input_mask"],
            minimum=0,
            maximum=0xFFFFFFFF,
        ),
        capability_mask=require_int(
            f"{path}.capability_mask",
            data["capability_mask"],
            minimum=0,
            maximum=0xFFFFFFFF,
        ),
        parameters=_canonical_block(data["parameters"], f"{path}.parameters"),
    )


def _identity_matches(
    artifact: TrainingDeltaArtifact,
    *,
    baseline_sha256: str,
    collection: TrainingDatasetCollection,
) -> None:
    identity = artifact.identity
    actual = (
        identity.profile_sha256,
        identity.training_dataset_collection_sha256,
        identity.admission_artifact_sha256s,
        identity.source_dataset_manifest_sha256s,
        identity.dataset_role,
    )
    expected = (
        baseline_sha256,
        collection.canonical_sha256,
        collection.admission_artifact_sha256s,
        collection.source_dataset_manifest_sha256s,
        collection.dataset_role.value,
    )
    if actual != expected:
        raise CandidateProfileAssemblyError(
            f"{artifact.domain_id} 未绑定同一基线与训练数据集合"
        )
    if not artifact.runtime_compatible:
        detail = ",".join(artifact.runtime_blockers) or "UNSPECIFIED"
        raise CandidateProfileAssemblyError(
            f"{artifact.domain_id} 含公共 C 运行时阻塞: {detail}"
        )


@dataclass(frozen=True, slots=True)
class CandidateProfileAssemblyArtifact:
    """完整候选 Profile、回滚基线和全部训练输入身份的不可变宿主。"""

    baseline_profile_sha256: str
    baseline_profile_version: int
    training_dataset_collection_sha256: str
    training_admission_artifact_sha256s: tuple[str, ...]
    training_source_dataset_manifest_sha256s: tuple[str, ...]
    training_dataset_role: str
    public_c_sha256: str
    delta_sha256_by_domain: Mapping[str, str]
    stage_policy_proofs: tuple[Mapping[str, Any], ...]
    profile_package: ProfilePackage
    runtime_blockers: tuple[str, ...]
    release_blockers: tuple[str, ...]
    schema_version: int = CANDIDATE_PROFILE_ASSEMBLY_SCHEMA_VERSION
    canonical_sha256: str = ""
    canonical_crc32: int = 0
    canonical_size_bytes: int = 0

    def __post_init__(self) -> None:
        if self.schema_version != CANDIDATE_PROFILE_ASSEMBLY_SCHEMA_VERSION:
            raise CandidateProfileAssemblyError("候选汇合 schema 不匹配")
        object.__setattr__(
            self,
            "baseline_profile_sha256",
            require_sha256("baseline_profile_sha256", self.baseline_profile_sha256),
        )
        object.__setattr__(
            self,
            "baseline_profile_version",
            require_int(
                "baseline_profile_version", self.baseline_profile_version, minimum=1
            ),
        )
        for name in ("training_dataset_collection_sha256", "public_c_sha256"):
            object.__setattr__(self, name, require_sha256(name, getattr(self, name)))
        artifact_ids = tuple(sorted({
            require_sha256("training_admission_artifact_sha256s", item)
            for item in self.training_admission_artifact_sha256s
        }))
        manifest_ids = tuple(sorted({
            require_sha256("training_source_dataset_manifest_sha256s", item)
            for item in self.training_source_dataset_manifest_sha256s
        }))
        if not artifact_ids or len(artifact_ids) != len(manifest_ids):
            raise CandidateProfileAssemblyError(
                "候选汇合的训练 Artifact/Manifest 集合身份非法"
            )
        object.__setattr__(self, "training_admission_artifact_sha256s", artifact_ids)
        object.__setattr__(
            self, "training_source_dataset_manifest_sha256s", manifest_ids
        )
        role = require_text("training_dataset_role", self.training_dataset_role).upper()
        object.__setattr__(self, "training_dataset_role", role)
        deltas = MappingProxyType(
            {
                require_text("delta domain", key): require_sha256(
                    f"delta_sha256_by_domain.{key}", value
                )
                for key, value in sorted(self.delta_sha256_by_domain.items())
            }
        )
        required = set(_TRAINING_DOMAINS) | {
            f"stage-policy:{stage.name}" for stage in StageId
        }
        if set(deltas) != required:
            raise CandidateProfileAssemblyError(
                f"候选汇合 Delta 集不完整: missing={tuple(sorted(required-set(deltas)))}"
            )
        proofs = tuple(MappingProxyType(dict(item)) for item in self.stage_policy_proofs)
        if tuple(int(item.get("stage_id", -1)) for item in proofs) != (0, 1, 2):
            raise CandidateProfileAssemblyError("STG2基线证明必须严格按S0/S1/S2")
        if type(self.profile_package) is not ProfilePackage:
            raise CandidateProfileAssemblyError("profile_package 类型错误")
        blockers = tuple(require_text("runtime_blocker", item) for item in self.runtime_blockers)
        release = tuple(require_text("release_blocker", item) for item in self.release_blockers)
        if blockers:
            raise CandidateProfileAssemblyError("可物化候选不得携带运行时阻塞")
        object.__setattr__(self, "delta_sha256_by_domain", deltas)
        object.__setattr__(self, "stage_policy_proofs", proofs)
        object.__setattr__(self, "runtime_blockers", blockers)
        object.__setattr__(self, "release_blockers", release)
        sha, crc, size = canonical_identity(self._content_manifest())
        object.__setattr__(self, "canonical_sha256", sha)
        object.__setattr__(self, "canonical_crc32", crc)
        object.__setattr__(self, "canonical_size_bytes", size)
        self.assert_integrity()

    @property
    def release_eligible(self) -> bool:
        return False

    def _content_manifest(self) -> Mapping[str, Any]:
        return {
            "schema_version": self.schema_version,
            "baseline_profile_sha256": self.baseline_profile_sha256,
            "baseline_profile_version": self.baseline_profile_version,
            "training_dataset_collection_sha256": (
                self.training_dataset_collection_sha256
            ),
            "training_admission_artifact_sha256s": (
                self.training_admission_artifact_sha256s
            ),
            "training_source_dataset_manifest_sha256s": (
                self.training_source_dataset_manifest_sha256s
            ),
            "training_dataset_role": self.training_dataset_role,
            "public_c_sha256": self.public_c_sha256,
            "delta_sha256_by_domain": self.delta_sha256_by_domain,
            "stage_policy_proofs": self.stage_policy_proofs,
            "profile_package": self.profile_package.as_manifest(),
            "runtime_blockers": self.runtime_blockers,
            "release_blockers": self.release_blockers,
        }

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            **self._content_manifest(),
            "canonical_sha256": self.canonical_sha256,
            "canonical_crc32": self.canonical_crc32,
            "canonical_size_bytes": self.canonical_size_bytes,
        }

    def assert_integrity(self) -> None:
        self.profile_package.assert_integrity()
        profile = self.profile_package.profile
        if (
            self.profile_package.rollback_profile_sha256
            != self.baseline_profile_sha256
            or profile.profile_version <= self.baseline_profile_version
            or self.profile_package.public_c_sha256 != self.public_c_sha256
        ):
            raise CandidateProfileAssemblyError("候选版本、公共 C 或回滚身份失效")
        sha, crc, size = canonical_identity(self._content_manifest())
        if (
            sha != self.canonical_sha256
            or crc != self.canonical_crc32
            or size != self.canonical_size_bytes
        ):
            raise CandidateProfileAssemblyError("候选汇合制品 canonical 身份失效")

    def as_workbench_payload(self) -> Mapping[str, Any]:
        return {
            "success": True,
            "status": "CANDIDATE_PROFILE_READY_FOR_DLL_REPLAY",
            "candidate_profile": self.profile_package.profile.as_manifest(),
            "profile_package": self.profile_package.as_manifest(),
            "assembly_identity": {
                "canonical_sha256": self.canonical_sha256,
                "canonical_crc32": self.canonical_crc32,
                "canonical_size_bytes": self.canonical_size_bytes,
            },
            "training_dataset_identity": {
                "collection_sha256": self.training_dataset_collection_sha256,
                "admission_artifact_sha256s": (
                    self.training_admission_artifact_sha256s
                ),
                "source_dataset_manifest_sha256s": (
                    self.training_source_dataset_manifest_sha256s
                ),
                "dataset_role": self.training_dataset_role,
            },
            "delta_sha256_by_domain": dict(self.delta_sha256_by_domain),
            "runtime_compatible": True,
            "release_eligible": False,
            "release_blockers": self.release_blockers,
            "qualification": {"T1": "UNVERIFIED", "V1": "NOT_RUN", "F1": "NOT_RUN"},
            "device_connected": False,
            "slipway_moved": False,
            "production_database_written": False,
            "flash_written": False,
        }


def assemble_candidate_profile(
    *,
    baseline_profile: ProfileContent,
    training_dataset_collection: TrainingDatasetCollection,
    near_field_delta: Any,
    signal_judge_delta: Any,
    stage_policy_artifact: RoutedStagePolicyTrainingArtifact,
    distance_model_delta: Any,
    compensation_delta: Any,
    public_c_sha256: str,
) -> CandidateProfileAssemblyArtifact:
    """按固定依赖顺序汇合五类参数，并生成不可发布的完整候选包。"""

    if type(baseline_profile) is not ProfileContent:
        raise CandidateProfileAssemblyError("baseline_profile 必须是精确 ProfileContent")
    if type(training_dataset_collection) is not TrainingDatasetCollection:
        raise CandidateProfileAssemblyError("training_dataset_collection 类型错误")
    if type(stage_policy_artifact) is not RoutedStagePolicyTrainingArtifact:
        raise CandidateProfileAssemblyError("stage_policy_artifact 类型错误")
    baseline_profile.assert_integrity()
    training_dataset_collection.assert_integrity()
    stage_policy_artifact.assert_integrity()
    if (
        training_dataset_collection.profile_sha256
        != baseline_profile.content_sha256
        or training_dataset_collection.profile_version
        != baseline_profile.profile_version
    ):
        raise CandidateProfileAssemblyError("训练集合与基线 Profile 不一致")
    if baseline_profile.profile_version == 0xFFFFFFFF:
        raise CandidateProfileAssemblyError("基线 Profile version 已无递增空间")

    public_c = require_sha256("public_c_sha256", public_c_sha256)
    artifacts = {
        "near-field": _training_delta(near_field_delta, "near-field"),
        "signal-judge": _training_delta(signal_judge_delta, "signal-judge"),
        "distance-model": _training_delta(distance_model_delta, "distance-model"),
        "compensation": _training_delta(compensation_delta, "compensation"),
    }
    for artifact in artifacts.values():
        _identity_matches(
            artifact,
            baseline_sha256=baseline_profile.content_sha256,
            collection=training_dataset_collection,
        )

    if (
        stage_policy_artifact.training_dataset_collection_sha256
        != training_dataset_collection.canonical_sha256
        or stage_policy_artifact.admission_artifact_sha256s
        != training_dataset_collection.admission_artifact_sha256s
        or stage_policy_artifact.source_dataset_manifest_sha256s
        != training_dataset_collection.source_dataset_manifest_sha256s
        or stage_policy_artifact.dataset_role
        != training_dataset_collection.dataset_role.value
    ):
        raise CandidateProfileAssemblyError("STG2未绑定同一训练数据集合")
    policies = _stage_policy_packages(stage_policy_artifact.delta_packages)
    for package in policies:
        if (
            package.versions != baseline_profile.versions
            or package.provenance_scope is not ProfileProvenanceScope.SYNTHETIC
            or package.release_policy is not ProfileReleasePolicy.NEVER
            or
            package.baseline.profile_hash != baseline_profile.content_sha256
            or package.baseline.profile_version != baseline_profile.profile_version
            or package.applied_profile_version != baseline_profile.profile_version + 1
            or package.public_c_sha256 != public_c
        ):
            raise CandidateProfileAssemblyError(
                f"{package.target_stage.name} STG2 Delta未绑定当前基线/版本/公共C"
            )

    near = _block_by_stage(artifacts["near-field"], "NEAR_FIELD")
    signal = _block_by_stage(artifacts["signal-judge"], "SIGNAL_JUDGE")
    environment = _block_by_stage(artifacts["signal-judge"], "ENVIRONMENT")
    if set(item.section_id for item in artifacts["near-field"].parameter_blocks) != {
        "NEAR_FIELD"
    }:
        raise CandidateProfileAssemblyError("near-field Delta 含非 NEAR_FIELD 参数块")
    if set(item.section_id for item in artifacts["signal-judge"].parameter_blocks) != {
        "SIGNAL_JUDGE",
        "ENVIRONMENT",
    }:
        raise CandidateProfileAssemblyError("signal-judge Delta 参数块集合非法")

    candidate_version = baseline_profile.profile_version + 1
    stages = []
    for stage in StageId:
        baseline_stage = baseline_profile.stage_configs[int(stage)]
        replacements = {
            "NEAR_FIELD": near[stage],
            "SIGNAL_JUDGE": signal[stage],
            "ENVIRONMENT": environment[stage],
            "STAGE_POLICY": _full_stage_policy_block(
                baseline_stage, policies[int(stage)]
            ),
        }
        base_sections = {item.section_id for item in baseline_stage.parameter_blocks}
        if not _STAGE_REPLACEMENT_SECTIONS <= base_sections:
            raise CandidateProfileAssemblyError(
                f"{stage.name} 基线缺少可替换公共 section"
            )
        blocks = tuple(
            replacements.get(item.section_id, item)
            for item in baseline_stage.parameter_blocks
        )
        updated_config = replace(
            baseline_stage.stage_config, profile_version=candidate_version
        )
        runtime_blocks = tuple(
            item for item in blocks if item.section_id == "STAGE_RUNTIME"
        )
        if len(runtime_blocks) != 1:
            raise CandidateProfileAssemblyError(
                f"{stage.name} 必须且只能有一份 STAGE_RUNTIME"
            )
        updated_config = bind_stage_config_canonical_hash(
            updated_config, runtime_blocks[0].payload
        )
        stages.append(
            StageProfileConfig(
                stage_config=updated_config,
                enabled_feature_mask=baseline_stage.enabled_feature_mask,
                parameter_blocks=blocks,
            )
        )

    distance = artifacts["distance-model"]
    if distance.parameter_blocks or not distance.model_deltas:
        raise CandidateProfileAssemblyError("distance-model 必须只输出非空模型 Delta")
    models = tuple(
        _model_binding(item, index)
        for index, item in enumerate(distance.model_deltas)
    )
    baseline_routes = {item.route for item in baseline_profile.models}
    candidate_routes = {item.route for item in models}
    if candidate_routes != baseline_routes:
        raise CandidateProfileAssemblyError(
            "距离模型 Delta 必须精确覆盖基线全部四维模型路由"
        )

    compensation = artifacts["compensation"]
    if compensation.model_deltas or len(compensation.parameter_blocks) != 1:
        raise CandidateProfileAssemblyError("compensation 必须只输出一个参数块")
    compensation_block = compensation.parameter_blocks[0]
    if compensation_block.section_id != "COMPENSATION":
        raise CandidateProfileAssemblyError("当前公共 C 只接受可运行 COMPENSATION 块")
    global_blocks = tuple(
        compensation_block if item.section_id == "COMPENSATION" else item
        for item in baseline_profile.global_blocks
    )
    if sum(item.section_id == "COMPENSATION" for item in global_blocks) != 1:
        raise CandidateProfileAssemblyError("基线必须且只能有一个 COMPENSATION section")

    candidate = ProfileContent(
        versions=baseline_profile.versions,
        profile_version=candidate_version,
        product_mode=baseline_profile.product_mode,
        capability_mask=baseline_profile.capability_mask,
        stage_configs=tuple(stages),
        models=models,
        global_blocks=global_blocks,
        provenance_scope=ProfileProvenanceScope.SYNTHETIC,
        release_policy=ProfileReleasePolicy.NEVER,
    )
    package = ProfilePackage(
        profile=candidate,
        public_c_sha256=public_c,
        rollback_profile_sha256=baseline_profile.content_sha256,
    )
    package.assert_integrity()
    delta_hashes = {
        domain: artifact.canonical_sha256 for domain, artifact in artifacts.items()
    }
    proofs = []
    for package_delta in policies:
        stage = package_delta.target_stage
        delta_hashes[f"stage-policy:{stage.name}"] = package_delta.canonical_sha256
        proofs.append(
            {
                "stage_id": int(stage),
                "delta_package_sha256": package_delta.canonical_sha256,
                "baseline_runtime_graph_sha256": package_delta.baseline.runtime_graph_sha256,
                "baseline_target_policy_sha256": package_delta.baseline.target_policy_sha256,
            }
        )
    return CandidateProfileAssemblyArtifact(
        baseline_profile_sha256=baseline_profile.content_sha256,
        baseline_profile_version=baseline_profile.profile_version,
        training_dataset_collection_sha256=(
            training_dataset_collection.canonical_sha256
        ),
        training_admission_artifact_sha256s=(
            training_dataset_collection.admission_artifact_sha256s
        ),
        training_source_dataset_manifest_sha256s=(
            training_dataset_collection.source_dataset_manifest_sha256s
        ),
        training_dataset_role=training_dataset_collection.dataset_role.value,
        public_c_sha256=public_c,
        delta_sha256_by_domain=delta_hashes,
        stage_policy_proofs=tuple(proofs),
        profile_package=package,
        runtime_blockers=(),
        release_blockers=(
            "H1_DIAGNOSTIC_ONLY",
            "SYNTHETIC_STG2_INDEPENDENT_GATES_DELTA",
            "RELEASE_POLICY_NEVER",
            "T1_PERFORMANCE_UNVERIFIED",
            "V1_NOT_RUN",
            "F1_NOT_RUN",
        ),
    )


__all__ = [
    "CANDIDATE_PROFILE_ASSEMBLY_SCHEMA_VERSION",
    "CandidateProfileAssemblyArtifact",
    "CandidateProfileAssemblyError",
    "assemble_candidate_profile",
]
