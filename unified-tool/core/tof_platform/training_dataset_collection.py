"""多真值组三段训练数据的内容寻址集合身份。

每个成员继续保留自己的 AdmissionArtifact 与 DatasetManifest 身份；集合只聚合
不可变引用，不复制波形，也不把第一组事务冒充整套训练数据。四个训练器、
STP1 和候选 Profile 必须绑定同一个集合 SHA，观测还必须逐条绑定到成员 capture。
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from .data_router import DataRouteResult
from .dataset_manifest import DatasetManifest
from .frame_contract import DatasetRole, FrameBundleRecord
from .profile_contract import ProfileContent
from .training_common import (
    TrainingIdentity,
    TrainingDataError,
    canonical_identity,
    require_int,
    require_mapping,
    require_sequence,
    require_sha256,
    require_text,
    parse_training_identity,
)


TRAINING_DATASET_COLLECTION_SCHEMA_VERSION = 1
_ALLOWED_ROLES = frozenset(
    {DatasetRole.TRAIN, DatasetRole.SYNTHETIC, DatasetRole.DIAGNOSTIC}
)


class TrainingDatasetCollectionError(ValueError):
    """集合成员、观测来源或内容身份不可信。"""


def _role(value: Any) -> DatasetRole:
    try:
        result = DatasetRole(value)
    except (TypeError, ValueError) as exc:
        raise TrainingDatasetCollectionError(f"非法训练数据角色: {value}") from exc
    if result not in _ALLOWED_ROLES:
        raise TrainingDatasetCollectionError(
            "训练集合只允许 TRAIN、SYNTHETIC 或 DIAGNOSTIC"
        )
    return result


@dataclass(frozen=True, slots=True)
class TrainingDatasetMember:
    """一笔三段事务在训练集合中的完整引用身份。"""

    experiment_id: str
    truth_group_id: str
    repeat_id: str
    admission_artifact_sha256: str
    admission_artifact_crc32: int
    admission_artifact_size_bytes: int
    source_manifest: DatasetManifest
    capture_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        for name in ("experiment_id", "truth_group_id", "repeat_id"):
            object.__setattr__(self, name, require_text(name, getattr(self, name)))
        object.__setattr__(
            self,
            "admission_artifact_sha256",
            require_sha256(
                "admission_artifact_sha256", self.admission_artifact_sha256
            ),
        )
        object.__setattr__(
            self,
            "admission_artifact_crc32",
            require_int(
                "admission_artifact_crc32",
                self.admission_artifact_crc32,
                minimum=0,
                maximum=0xFFFFFFFF,
            ),
        )
        object.__setattr__(
            self,
            "admission_artifact_size_bytes",
            require_int(
                "admission_artifact_size_bytes",
                self.admission_artifact_size_bytes,
                minimum=1,
            ),
        )
        if type(self.source_manifest) is not DatasetManifest:
            raise TrainingDatasetCollectionError("source_manifest 类型错误")
        self.source_manifest.assert_integrity()
        captures = tuple(require_text("capture_id", item) for item in self.capture_ids)
        if not captures or len(captures) != len(set(captures)):
            raise TrainingDatasetCollectionError("成员 capture_ids 为空或重复")
        references = self.source_manifest.captures
        if tuple(item.capture_id for item in references) != captures:
            raise TrainingDatasetCollectionError(
                "成员 capture_ids 与源 DatasetManifest 不一致"
            )
        for reference in references:
            if (
                reference.experiment_id != self.experiment_id
                or reference.truth_group_id != self.truth_group_id
                or reference.admission_artifact_sha256
                != self.admission_artifact_sha256
                or reference.admission_artifact_crc32
                != self.admission_artifact_crc32
                or reference.admission_artifact_size_bytes
                != self.admission_artifact_size_bytes
            ):
                raise TrainingDatasetCollectionError(
                    "源 Manifest 的组身份或 Artifact 身份与成员不一致"
                )
        object.__setattr__(self, "capture_ids", captures)

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            "experiment_id": self.experiment_id,
            "truth_group_id": self.truth_group_id,
            "repeat_id": self.repeat_id,
            "admission_artifact_sha256": self.admission_artifact_sha256,
            "admission_artifact_crc32": self.admission_artifact_crc32,
            "admission_artifact_size_bytes": self.admission_artifact_size_bytes,
            "source_manifest": self.source_manifest.as_manifest(),
            "capture_ids": self.capture_ids,
        }

    @classmethod
    def from_manifest(cls, value: Any) -> "TrainingDatasetMember":
        raw = require_mapping("training_dataset_member", value)
        expected = {
            "experiment_id", "truth_group_id", "repeat_id",
            "admission_artifact_sha256", "admission_artifact_crc32",
            "admission_artifact_size_bytes", "source_manifest", "capture_ids",
        }
        if set(raw) != expected:
            raise TrainingDatasetCollectionError(
                f"训练集合成员字段不完整: missing={sorted(expected-set(raw))}, "
                f"extras={sorted(set(raw)-expected)}"
            )
        return cls(
            experiment_id=raw["experiment_id"],
            truth_group_id=raw["truth_group_id"],
            repeat_id=raw["repeat_id"],
            admission_artifact_sha256=raw["admission_artifact_sha256"],
            admission_artifact_crc32=raw["admission_artifact_crc32"],
            admission_artifact_size_bytes=raw["admission_artifact_size_bytes"],
            source_manifest=DatasetManifest.from_manifest(raw["source_manifest"]),
            capture_ids=tuple(
                require_sequence("capture_ids", raw["capture_ids"], minimum=1)
            ),
        )


@dataclass(frozen=True, slots=True)
class TrainingDatasetCollection:
    """覆盖多个距离、反射率和重复组的统一训练数据身份。"""

    profile_sha256: str
    profile_version: int
    dataset_role: DatasetRole
    members: tuple[TrainingDatasetMember, ...]
    schema_version: int = TRAINING_DATASET_COLLECTION_SCHEMA_VERSION
    canonical_sha256: str = ""
    canonical_crc32: int = 0
    canonical_size_bytes: int = 0

    def __post_init__(self) -> None:
        if self.schema_version != TRAINING_DATASET_COLLECTION_SCHEMA_VERSION:
            raise TrainingDatasetCollectionError("训练集合 schema 不匹配")
        object.__setattr__(
            self, "profile_sha256", require_sha256("profile_sha256", self.profile_sha256)
        )
        object.__setattr__(
            self,
            "profile_version",
            require_int("profile_version", self.profile_version, minimum=1),
        )
        object.__setattr__(self, "dataset_role", _role(self.dataset_role))
        members = tuple(
            sorted(
                self.members,
                key=lambda item: (
                    item.experiment_id, item.truth_group_id, item.repeat_id,
                    item.admission_artifact_sha256,
                ),
            )
        )
        if not members or any(type(item) is not TrainingDatasetMember for item in members):
            raise TrainingDatasetCollectionError("训练集合至少需要一个强类型成员")
        member_keys = {
            (item.experiment_id, item.truth_group_id, item.repeat_id) for item in members
        }
        all_captures = [capture for item in members for capture in item.capture_ids]
        if len(member_keys) != len(members) or len(all_captures) != len(set(all_captures)):
            raise TrainingDatasetCollectionError("训练成员组身份或 capture_id 重复")
        if any(item.source_manifest.role is not self.dataset_role for item in members):
            raise TrainingDatasetCollectionError("成员 Manifest 角色与训练集合不一致")
        object.__setattr__(self, "members", members)
        sha, crc, size = canonical_identity(self._content_manifest())
        supplied = (self.canonical_sha256, self.canonical_crc32, self.canonical_size_bytes)
        if any(supplied) and supplied != (sha, crc, size):
            raise TrainingDatasetCollectionError("训练集合 canonical 身份不匹配")
        object.__setattr__(self, "canonical_sha256", sha)
        object.__setattr__(self, "canonical_crc32", crc)
        object.__setattr__(self, "canonical_size_bytes", size)

    @property
    def admission_artifact_sha256s(self) -> tuple[str, ...]:
        return tuple(sorted({item.admission_artifact_sha256 for item in self.members}))

    @property
    def source_dataset_manifest_sha256s(self) -> tuple[str, ...]:
        return tuple(sorted({item.source_manifest.canonical_sha256 for item in self.members}))

    def _content_manifest(self) -> Mapping[str, Any]:
        return {
            "schema_version": self.schema_version,
            "profile_sha256": self.profile_sha256,
            "profile_version": self.profile_version,
            "dataset_role": self.dataset_role.value,
            "members": tuple(item.as_manifest() for item in self.members),
        }

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            **self._content_manifest(),
            "canonical_sha256": self.canonical_sha256,
            "canonical_crc32": self.canonical_crc32,
            "canonical_size_bytes": self.canonical_size_bytes,
        }

    def assert_integrity(self) -> None:
        for item in self.members:
            item.source_manifest.assert_integrity()
        if canonical_identity(self._content_manifest()) != (
            self.canonical_sha256, self.canonical_crc32, self.canonical_size_bytes
        ):
            raise TrainingDatasetCollectionError("训练集合 canonical 身份已失效")

    def assert_observations_bound(self, observations: Sequence[Any]) -> None:
        """逐条核对特征观测来源，禁止脱离原三段事务的手填特征。"""

        lookup: dict[str, TrainingDatasetMember] = {
            capture_id: member
            for member in self.members
            for capture_id in member.capture_ids
        }
        for index, raw in enumerate(observations):
            item = require_mapping(f"observations[{index}]", raw)
            provenance = require_mapping(
                f"observations[{index}].provenance", item.get("provenance")
            )
            expected_fields = {
                "truth_group_id", "capture_id",
                "admission_artifact_sha256", "source_dataset_manifest_sha256",
            }
            if set(provenance) != expected_fields:
                raise TrainingDatasetCollectionError(
                    f"observations[{index}].provenance 字段不完整"
                )
            capture_id = require_text(
                f"observations[{index}].capture_id", provenance["capture_id"]
            )
            member = lookup.get(capture_id)
            if member is None:
                raise TrainingDatasetCollectionError(
                    f"observations[{index}] capture 不属于训练集合"
                )
            actual = (
                require_text("truth_group_id", provenance["truth_group_id"]),
                require_sha256(
                    "admission_artifact_sha256",
                    provenance["admission_artifact_sha256"],
                ),
                require_sha256(
                    "source_dataset_manifest_sha256",
                    provenance["source_dataset_manifest_sha256"],
                ),
            )
            expected = (
                member.truth_group_id,
                member.admission_artifact_sha256,
                member.source_manifest.canonical_sha256,
            )
            if actual != expected:
                raise TrainingDatasetCollectionError(
                    f"observations[{index}] 来源身份与 capture 所属事务不一致"
                )

    @classmethod
    def from_manifest(cls, value: Any) -> "TrainingDatasetCollection":
        raw = require_mapping("training_dataset_collection", value)
        expected = {
            "schema_version", "profile_sha256", "profile_version",
            "dataset_role", "members", "canonical_sha256",
            "canonical_crc32", "canonical_size_bytes",
        }
        if set(raw) != expected:
            raise TrainingDatasetCollectionError(
                f"训练集合字段不完整: missing={sorted(expected-set(raw))}, "
                f"extras={sorted(set(raw)-expected)}"
            )
        return cls(
            schema_version=raw["schema_version"],
            profile_sha256=raw["profile_sha256"],
            profile_version=raw["profile_version"],
            dataset_role=raw["dataset_role"],
            members=tuple(
                TrainingDatasetMember.from_manifest(item)
                for item in require_sequence("members", raw["members"], minimum=1)
            ),
            canonical_sha256=raw["canonical_sha256"],
            canonical_crc32=raw["canonical_crc32"],
            canonical_size_bytes=raw["canonical_size_bytes"],
        )


def build_training_dataset_collection(
    *,
    acquisition_profile: ProfileContent,
    bundles: Sequence[FrameBundleRecord],
    route_results: Sequence[DataRouteResult],
) -> TrainingDatasetCollection:
    """从真实 DataRouter 结果构造多组训练集合，不接受调用方自报摘要。"""

    if type(acquisition_profile) is not ProfileContent:
        raise TrainingDatasetCollectionError("acquisition_profile 必须是 ProfileContent")
    acquisition_profile.assert_integrity()
    frozen_bundles = tuple(bundles)
    frozen_routes = tuple(route_results)
    if not frozen_bundles or len(frozen_bundles) != len(frozen_routes):
        raise TrainingDatasetCollectionError("Bundle 与 RouteResult 必须非空且一一对应")
    roles = {bundle.dataset_role for bundle in frozen_bundles}
    if len(roles) != 1:
        raise TrainingDatasetCollectionError("一个训练集合只能使用一种数据角色")
    role = _role(next(iter(roles)))
    members = []
    for index, (bundle, route) in enumerate(zip(frozen_bundles, frozen_routes)):
        if type(bundle) is not FrameBundleRecord or type(route) is not DataRouteResult:
            raise TrainingDatasetCollectionError("集合只接受强类型 Bundle/RouteResult")
        route.assert_integrity()
        artifact = route.admission_artifact
        manifest = route.dataset_manifest
        if (
            route.rejected or len(route.accepted) != 3
            or artifact is None or manifest is None
        ):
            raise TrainingDatasetCollectionError(f"bundle[{index}] 未原子准入三段")
        if (
            bundle.profile_hash != acquisition_profile.content_sha256
            or artifact.profile_hash != acquisition_profile.content_sha256
            or artifact.profile_version != acquisition_profile.profile_version
            or route.target_role is not role
            or manifest.role is not role
        ):
            raise TrainingDatasetCollectionError(f"bundle[{index}] Profile 或角色不一致")
        members.append(
            TrainingDatasetMember(
                experiment_id=bundle.experiment_id,
                truth_group_id=bundle.truth_group_id,
                repeat_id=bundle.repeat_id,
                admission_artifact_sha256=artifact.canonical_sha256,
                admission_artifact_crc32=artifact.canonical_crc32,
                admission_artifact_size_bytes=artifact.canonical_size_bytes,
                source_manifest=manifest,
                capture_ids=tuple(item.capture_id for item in manifest.captures),
            )
        )
    return TrainingDatasetCollection(
        profile_sha256=acquisition_profile.content_sha256,
        profile_version=acquisition_profile.profile_version,
        dataset_role=role,
        members=tuple(members),
    )


def bind_training_request_to_collection(
    request: Mapping[str, Any], collection: TrainingDatasetCollection
) -> Mapping[str, Any]:
    """把上位机训练请求绑定到集合身份，并立即复验逐条观测来源。"""

    if type(collection) is not TrainingDatasetCollection:
        raise TrainingDatasetCollectionError("collection 类型错误")
    collection.assert_integrity()
    result = dict(require_mapping("training_request", request))
    raw_observations = require_sequence(
        "observations", result.get("observations"), minimum=1
    )
    member_by_capture = {
        capture_id: member
        for member in collection.members
        for capture_id in member.capture_ids
    }
    bound_observations = []
    for index, raw in enumerate(raw_observations):
        observation = dict(require_mapping(f"observations[{index}]", raw))
        existing = observation.get("provenance")
        existing_map = (
            require_mapping(f"observations[{index}].provenance", existing)
            if existing is not None
            else {}
        )
        capture_id = observation.get(
            "capture_id", existing_map.get("capture_id")
        )
        capture_id = require_text(
            f"observations[{index}].capture_id", capture_id
        )
        member = member_by_capture.get(capture_id)
        if member is None:
            raise TrainingDatasetCollectionError(
                f"observations[{index}] capture 不属于训练集合"
            )
        declared_group = observation.get(
            "truth_group_id", existing_map.get("truth_group_id")
        )
        if declared_group is not None and declared_group != member.truth_group_id:
            raise TrainingDatasetCollectionError(
                f"observations[{index}] truth_group_id 与 capture 不一致"
            )
        observation["provenance"] = {
            "truth_group_id": member.truth_group_id,
            "capture_id": capture_id,
            "admission_artifact_sha256": member.admission_artifact_sha256,
            "source_dataset_manifest_sha256": (
                member.source_manifest.canonical_sha256
            ),
        }
        bound_observations.append(observation)
    result["observations"] = bound_observations
    result["dataset_role"] = collection.dataset_role.value
    result["identity"] = {
        "schema_version": 2,
        "profile_sha256": collection.profile_sha256,
        "training_dataset_collection_sha256": collection.canonical_sha256,
        "admission_artifact_sha256s": collection.admission_artifact_sha256s,
        "source_dataset_manifest_sha256s": (
            collection.source_dataset_manifest_sha256s
        ),
        "dataset_role": collection.dataset_role.value,
    }
    result["training_dataset_collection"] = collection.as_manifest()
    collection.assert_observations_bound(bound_observations)
    return MappingProxyType(result)


def parse_collection_bound_training_identity(
    request: Mapping[str, Any],
) -> TrainingIdentity:
    """复验集合 manifest、逐条观测来源和紧凑身份三者完全一致。"""

    collection = TrainingDatasetCollection.from_manifest(
        request.get("training_dataset_collection")
    )
    identity = parse_training_identity(request)
    expected = (
        collection.profile_sha256,
        collection.canonical_sha256,
        collection.admission_artifact_sha256s,
        collection.source_dataset_manifest_sha256s,
        collection.dataset_role.value,
    )
    actual = (
        identity.profile_sha256,
        identity.training_dataset_collection_sha256,
        identity.admission_artifact_sha256s,
        identity.source_dataset_manifest_sha256s,
        identity.dataset_role,
    )
    if actual != expected:
        raise TrainingDatasetCollectionError(
            "训练 identity 与 training_dataset_collection 不一致"
        )
    collection.assert_observations_bound(
        require_sequence("observations", request.get("observations"), minimum=1)
    )
    return identity


__all__ = [
    "TRAINING_DATASET_COLLECTION_SCHEMA_VERSION",
    "TrainingDatasetCollection",
    "TrainingDatasetCollectionError",
    "TrainingDatasetMember",
    "bind_training_request_to_collection",
    "build_training_dataset_collection",
    "parse_collection_bound_training_identity",
]
