"""统一 ToF 数据路由的不可变 DatasetManifest。

Manifest 只保存原始采集的内容引用、身份链和针对当前训练项的准入事实。
它不持有波形、标签快照或数据库对象，也不提供任何回写原始数据的接口。
SHA-256 与 CRC32 均覆盖 UTF-8 canonical JSON；CRC32 只用于快速完整性
检查，不是安全签名，也不能把 H0/H1/SYNTHETIC 提升为产品证据。
"""

from __future__ import annotations

import hashlib
import json
import zlib
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Iterable, Mapping

from .data_admission import DataGrade
from .frame_contract import DatasetRole


DATASET_MANIFEST_SCHEMA_VERSION = 2
LEGACY_MANIFEST_V1_UNTRUSTED = "LEGACY_MANIFEST_V1_UNTRUSTED"


class DatasetManifestError(ValueError):
    """Manifest 身份、引用或准入事实违反冻结契约。"""


_ACCEPTED_GRADES_BY_ROLE: Mapping[DatasetRole, frozenset[DataGrade]] = (
    MappingProxyType(
        {
            DatasetRole.TRAIN: frozenset((DataGrade.T1,)),
            DatasetRole.VALIDATE: frozenset((DataGrade.V1,)),
            DatasetRole.FINAL_TEST: frozenset((DataGrade.F1,)),
            DatasetRole.DIAGNOSTIC: frozenset((DataGrade.H0, DataGrade.H1)),
            DatasetRole.SYNTHETIC: frozenset((DataGrade.SYNTHETIC,)),
        }
    )
)


def _require_text(name: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DatasetManifestError(f"{name} 不能为空")
    return value.strip()


def _require_positive_u32(name: str, value: object) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= 0xFFFFFFFF
    ):
        raise DatasetManifestError(f"{name} 必须是正 U32 整数")
    return value


def _require_u32(name: str, value: object) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 0 <= value <= 0xFFFFFFFF
    ):
        raise DatasetManifestError(f"{name} 必须位于 U32 范围")
    return value


def _require_sha256(name: str, value: object) -> str:
    normalized = _require_text(name, value).upper()
    if len(normalized) != 64 or any(
        character not in "0123456789ABCDEF" for character in normalized
    ):
        raise DatasetManifestError(f"{name} 必须是 64 位十六进制 SHA-256")
    if set(normalized) == {"0"}:
        raise DatasetManifestError(f"{name} 不能为全零身份")
    return normalized


def _coerce_role(value: object) -> DatasetRole:
    try:
        return DatasetRole(value)
    except (TypeError, ValueError) as exc:
        raise DatasetManifestError(f"非法 dataset role: {value!r}") from exc


def _coerce_grade(value: object) -> DataGrade:
    try:
        return DataGrade(value)
    except (TypeError, ValueError) as exc:
        raise DatasetManifestError(f"非法 admission grade: {value!r}") from exc


def _normalize_reason_codes(values: object) -> tuple[str, ...]:
    if isinstance(values, (str, bytes, bytearray)):
        raise DatasetManifestError("reason_codes 必须是原因码序列")
    try:
        source = tuple(values)  # type: ignore[arg-type]
    except TypeError as exc:
        raise DatasetManifestError("reason_codes 必须是原因码序列") from exc

    normalized: list[str] = []
    for value in source:
        if isinstance(value, Enum) and isinstance(value.value, str):
            value = value.value
        normalized.append(_require_text("reason_code", value))
    if len(set(normalized)) != len(normalized):
        raise DatasetManifestError("同一 capture 不得包含重复 reason_code")
    return tuple(sorted(normalized))


def _canonical_bytes(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _identity(raw: bytes) -> tuple[str, int, int]:
    return (
        hashlib.sha256(raw).hexdigest().upper(),
        zlib.crc32(raw) & 0xFFFFFFFF,
        len(raw),
    )


def _require_exact_keys(
    value: object,
    expected: frozenset[str],
    path: str,
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise DatasetManifestError(f"{path} 必须是映射")
    actual = set(value)
    missing = sorted(expected - actual)
    unknown = sorted(actual - expected)
    if missing or unknown:
        details: list[str] = []
        if missing:
            details.append("缺少 " + ", ".join(missing))
        if unknown:
            details.append("包含未知字段 " + ", ".join(unknown))
        raise DatasetManifestError(f"{path} 字段不符合契约: {'; '.join(details)}")
    return value


@dataclass(frozen=True, slots=True)
class CaptureReference:
    """一条原始 capture 的只读引用及其逐项准入事实。

    source_sha256 指向不可变原始采集内容，stage_config_hash 指向采集配置，
    admission_report_sha256 指向产生本结论的准入报告；AdmissionArtifact 的
    SHA-256、CRC32 和 size 共同绑定承载该组准入证据的完整制品。本结构刻意
    不提供可容纳 wave_u16、真值标签副本或任意可变 payload 的字段。
    """

    capture_id: str
    truth_group_id: str
    experiment_id: str
    role: DatasetRole
    admission_grade: DataGrade
    admitted: bool
    source_sha256: str
    stage_config_hash: str
    admission_report_sha256: str
    admission_artifact_sha256: str
    admission_artifact_crc32: int
    admission_artifact_size_bytes: int
    reason_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for name in ("capture_id", "truth_group_id", "experiment_id"):
            object.__setattr__(self, name, _require_text(name, getattr(self, name)))
        object.__setattr__(self, "role", _coerce_role(self.role))
        object.__setattr__(
            self, "admission_grade", _coerce_grade(self.admission_grade)
        )
        if not isinstance(self.admitted, bool):
            raise DatasetManifestError("admitted 必须是布尔值")
        for name in (
            "source_sha256",
            "stage_config_hash",
            "admission_report_sha256",
            "admission_artifact_sha256",
        ):
            object.__setattr__(
                self, name, _require_sha256(name, getattr(self, name))
            )
        object.__setattr__(
            self,
            "admission_artifact_crc32",
            _require_u32(
                "admission_artifact_crc32", self.admission_artifact_crc32
            ),
        )
        object.__setattr__(
            self,
            "admission_artifact_size_bytes",
            _require_positive_u32(
                "admission_artifact_size_bytes",
                self.admission_artifact_size_bytes,
            ),
        )
        object.__setattr__(
            self, "reason_codes", _normalize_reason_codes(self.reason_codes)
        )
        self._assert_admission_semantics()

    def _assert_admission_semantics(self) -> None:
        if self.admitted:
            if self.reason_codes:
                raise DatasetManifestError(
                    f"已准入 capture {self.capture_id} 不得携带拒绝原因"
                )
            allowed = _ACCEPTED_GRADES_BY_ROLE[self.role]
            if self.admission_grade not in allowed:
                expected = ",".join(sorted(grade.value for grade in allowed))
                raise DatasetManifestError(
                    f"{self.admission_grade.value} 不得伪装为 {self.role.value} "
                    f"证据；该角色只接受 {expected}"
                )
        else:
            if self.admission_grade is not DataGrade.REJECTED:
                raise DatasetManifestError(
                    f"未准入 capture {self.capture_id} 必须标记 REJECTED，"
                    "不能保留可用等级"
                )
            if not self.reason_codes:
                raise DatasetManifestError(
                    f"未准入 capture {self.capture_id} 必须保存 reason_codes"
                )

    def assert_valid(self) -> None:
        """复验冻结后的字段，检测绕过 dataclass 的进程内篡改。"""

        for name in ("capture_id", "truth_group_id", "experiment_id"):
            if _require_text(name, getattr(self, name)) != getattr(self, name):
                raise DatasetManifestError(f"{name} 已失去规范化身份")
        if not isinstance(self.role, DatasetRole):
            raise DatasetManifestError("capture role 身份已被篡改")
        if not isinstance(self.admission_grade, DataGrade):
            raise DatasetManifestError("capture admission_grade 已被篡改")
        if not isinstance(self.admitted, bool):
            raise DatasetManifestError("capture admitted 已被篡改")
        for name in (
            "source_sha256",
            "stage_config_hash",
            "admission_report_sha256",
            "admission_artifact_sha256",
        ):
            if _require_sha256(name, getattr(self, name)) != getattr(self, name):
                raise DatasetManifestError(f"{name} 已失去规范化身份")
        _require_u32(
            "admission_artifact_crc32", self.admission_artifact_crc32
        )
        _require_positive_u32(
            "admission_artifact_size_bytes",
            self.admission_artifact_size_bytes,
        )
        if (
            not isinstance(self.reason_codes, tuple)
            or _normalize_reason_codes(self.reason_codes) != self.reason_codes
        ):
            raise DatasetManifestError("reason_codes 冻结或排序身份已失效")
        self._assert_admission_semantics()

    @property
    def accepted(self) -> bool:
        """与 AdmissionReport.accepted 对齐的只读别名。"""

        return self.admitted

    def as_manifest(self) -> dict[str, Any]:
        return {
            "capture_id": self.capture_id,
            "truth_group_id": self.truth_group_id,
            "experiment_id": self.experiment_id,
            "role": self.role.value,
            "admission_grade": self.admission_grade.value,
            "admitted": self.admitted,
            "source_sha256": self.source_sha256,
            "stage_config_hash": self.stage_config_hash,
            "admission_report_sha256": self.admission_report_sha256,
            "admission_artifact_sha256": self.admission_artifact_sha256,
            "admission_artifact_crc32": self.admission_artifact_crc32,
            "admission_artifact_size_bytes": self.admission_artifact_size_bytes,
            "reason_codes": list(self.reason_codes),
        }

    @classmethod
    def from_manifest(cls, value: object) -> "CaptureReference":
        expected = frozenset(
            (
                "capture_id",
                "truth_group_id",
                "experiment_id",
                "role",
                "admission_grade",
                "admitted",
                "source_sha256",
                "stage_config_hash",
                "admission_report_sha256",
                "admission_artifact_sha256",
                "admission_artifact_crc32",
                "admission_artifact_size_bytes",
                "reason_codes",
            )
        )
        raw = _require_exact_keys(value, expected, "capture_reference")
        return cls(
            capture_id=raw["capture_id"],
            truth_group_id=raw["truth_group_id"],
            experiment_id=raw["experiment_id"],
            role=raw["role"],
            admission_grade=raw["admission_grade"],
            admitted=raw["admitted"],
            source_sha256=raw["source_sha256"],
            stage_config_hash=raw["stage_config_hash"],
            admission_report_sha256=raw["admission_report_sha256"],
            admission_artifact_sha256=raw["admission_artifact_sha256"],
            admission_artifact_crc32=raw["admission_artifact_crc32"],
            admission_artifact_size_bytes=raw["admission_artifact_size_bytes"],
            reason_codes=raw["reason_codes"],
        )


def _capture_sort_key(reference: CaptureReference) -> tuple[str, str, str, str]:
    return (
        reference.experiment_id,
        reference.truth_group_id,
        reference.capture_id,
        reference.role.value,
    )


@dataclass(frozen=True, slots=True)
class DatasetManifest:
    """确定性排序、内容寻址且不携带原始数据的数据集清单。"""

    manifest_id: str
    manifest_version: int
    item_id: str
    recipe_version: str
    role: DatasetRole
    captures: tuple[CaptureReference, ...]
    created_by: str
    created_at: str
    schema_version: int = DATASET_MANIFEST_SCHEMA_VERSION
    canonical_sha256: str = field(init=False)
    canonical_crc32: int = field(init=False)
    canonical_size_bytes: int = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "manifest_id", _require_text("manifest_id", self.manifest_id)
        )
        object.__setattr__(
            self,
            "manifest_version",
            _require_positive_u32("manifest_version", self.manifest_version),
        )
        object.__setattr__(self, "item_id", _require_text("item_id", self.item_id))
        object.__setattr__(
            self,
            "recipe_version",
            _require_text("recipe_version", self.recipe_version),
        )
        object.__setattr__(self, "role", _coerce_role(self.role))
        object.__setattr__(
            self, "created_by", _require_text("created_by", self.created_by)
        )
        object.__setattr__(
            self, "created_at", _require_text("created_at", self.created_at)
        )
        if self.schema_version != DATASET_MANIFEST_SCHEMA_VERSION:
            raise DatasetManifestError(
                f"schema_version 必须为 {DATASET_MANIFEST_SCHEMA_VERSION}"
            )

        if isinstance(self.captures, (str, bytes, bytearray)):
            raise DatasetManifestError("captures 必须是 CaptureReference 序列")
        try:
            captures = tuple(self.captures)
        except TypeError as exc:
            raise DatasetManifestError(
                "captures 必须是 CaptureReference 序列"
            ) from exc
        if not captures:
            raise DatasetManifestError("DatasetManifest 必须引用至少一个 capture")
        if any(not isinstance(item, CaptureReference) for item in captures):
            raise DatasetManifestError("captures 只能包含 CaptureReference")
        captures = tuple(sorted(captures, key=_capture_sort_key))
        self._validate_capture_set(captures)
        object.__setattr__(self, "captures", captures)

        digest, crc32, size = _identity(self.canonical_bytes())
        object.__setattr__(self, "canonical_sha256", digest)
        object.__setattr__(self, "canonical_crc32", crc32)
        object.__setattr__(self, "canonical_size_bytes", size)

    def _validate_capture_set(
        self, captures: tuple[CaptureReference, ...]
    ) -> None:
        seen_capture_ids: set[str] = set()
        artifact_by_group: dict[tuple[str, str], str] = {}
        identity_by_artifact: dict[
            str, tuple[int, int, str, str, str]
        ] = {}
        for reference in captures:
            reference.assert_valid()
            if reference.capture_id in seen_capture_ids:
                raise DatasetManifestError(
                    f"重复 capture_id: {reference.capture_id}"
                )
            seen_capture_ids.add(reference.capture_id)
            if reference.role is not self.role:
                raise DatasetManifestError(
                    f"capture {reference.capture_id} 的角色 {reference.role.value} "
                    f"与 manifest 角色 {self.role.value} 不一致"
                )

            group_identity = (
                reference.experiment_id,
                reference.truth_group_id,
            )
            previous_artifact = artifact_by_group.setdefault(
                group_identity, reference.admission_artifact_sha256
            )
            if previous_artifact != reference.admission_artifact_sha256:
                raise DatasetManifestError(
                    "同一 experiment_id + truth_group_id 只能绑定一个 "
                    "AdmissionArtifact"
                )

            artifact_identity = (
                reference.admission_artifact_crc32,
                reference.admission_artifact_size_bytes,
                reference.experiment_id,
                reference.truth_group_id,
                reference.admission_report_sha256,
            )
            previous_identity = identity_by_artifact.setdefault(
                reference.admission_artifact_sha256, artifact_identity
            )
            if previous_identity != artifact_identity:
                raise DatasetManifestError(
                    "同一 AdmissionArtifact SHA 的 CRC32、size、组身份和 "
                    "AdmissionReport 身份必须一致"
                )

    def _content_manifest(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "manifest_id": self.manifest_id,
            "manifest_version": self.manifest_version,
            "item_id": self.item_id,
            "recipe_version": self.recipe_version,
            "role": self.role.value,
            "captures": [reference.as_manifest() for reference in self.captures],
            "created_by": self.created_by,
            "created_at": self.created_at,
        }

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(self._content_manifest())

    def canonical_json(self) -> str:
        return self.canonical_bytes().decode("utf-8")

    def as_manifest(self) -> dict[str, Any]:
        """返回普通对象副本；修改返回值不会影响冻结的 Manifest。"""

        return {
            **self._content_manifest(),
            "canonical_sha256": self.canonical_sha256,
            "canonical_crc32": self.canonical_crc32,
            "canonical_size_bytes": self.canonical_size_bytes,
        }

    def to_dict(self) -> dict[str, Any]:
        return self.as_manifest()

    @property
    def dataset_id(self) -> str:
        """与设计文档 dataset_id 命名兼容的只读别名。"""

        return self.manifest_id

    @property
    def dataset_role(self) -> DatasetRole:
        return self.role

    @property
    def manifest_sha256(self) -> str:
        return self.canonical_sha256

    @property
    def manifest_crc32(self) -> int:
        return self.canonical_crc32

    @property
    def capture_ids(self) -> tuple[str, ...]:
        return tuple(reference.capture_id for reference in self.captures)

    @property
    def admitted_capture_ids(self) -> tuple[str, ...]:
        return tuple(
            reference.capture_id for reference in self.captures if reference.admitted
        )

    @property
    def rejected_capture_ids(self) -> tuple[str, ...]:
        return tuple(
            reference.capture_id
            for reference in self.captures
            if not reference.admitted
        )

    @property
    def truth_group_ids(self) -> tuple[str, ...]:
        return tuple(sorted({item.truth_group_id for item in self.captures}))

    @property
    def experiment_ids(self) -> tuple[str, ...]:
        return tuple(sorted({item.experiment_id for item in self.captures}))

    @property
    def group_split_keys(self) -> tuple[tuple[str, str, str], ...]:
        return tuple(
            sorted(
                {
                    (item.experiment_id, item.truth_group_id, item.role.value)
                    for item in self.captures
                }
            )
        )

    @property
    def stage_config_hashes(self) -> tuple[str, ...]:
        return tuple(sorted({item.stage_config_hash for item in self.captures}))

    @property
    def source_hashes(self) -> tuple[str, ...]:
        return tuple(sorted({item.source_sha256 for item in self.captures}))

    @property
    def identity(self) -> Mapping[str, object]:
        """暴露不可变的 manifest/capture/group/experiment/role 身份。"""

        return MappingProxyType(
            {
                "manifest_id": self.manifest_id,
                "capture_ids": self.capture_ids,
                "truth_group_ids": self.truth_group_ids,
                "experiment_ids": self.experiment_ids,
                "role": self.role.value,
            }
        )

    def assert_integrity(self) -> None:
        """复算结构和摘要，检测序列化后或绕过冻结机制的篡改。"""

        if self.schema_version != DATASET_MANIFEST_SCHEMA_VERSION:
            raise DatasetManifestError("DatasetManifest schema 身份已失效")
        scalar_checks = (
            ("manifest_id", _require_text),
            ("item_id", _require_text),
            ("recipe_version", _require_text),
            ("created_by", _require_text),
            ("created_at", _require_text),
        )
        for name, checker in scalar_checks:
            if checker(name, getattr(self, name)) != getattr(self, name):
                raise DatasetManifestError(f"{name} 已失去规范化身份")
        _require_positive_u32("manifest_version", self.manifest_version)
        if not isinstance(self.role, DatasetRole):
            raise DatasetManifestError("DatasetManifest role 身份已被篡改")
        if not isinstance(self.captures, tuple) or not self.captures:
            raise DatasetManifestError("DatasetManifest capture 冻结身份已失效")
        if tuple(sorted(self.captures, key=_capture_sort_key)) != self.captures:
            raise DatasetManifestError("DatasetManifest capture 顺序已失效")
        self._validate_capture_set(self.captures)

        digest, crc32, size = _identity(self.canonical_bytes())
        if (
            digest != self.canonical_sha256
            or crc32 != self.canonical_crc32
            or size != self.canonical_size_bytes
        ):
            raise DatasetManifestError("DatasetManifest canonical 身份已失效")

    def verify_identity(self, sha256: object, crc32: object) -> None:
        self.assert_integrity()
        if _require_sha256("expected_manifest_sha256", sha256) != (
            self.canonical_sha256
        ):
            raise DatasetManifestError("DatasetManifest canonical SHA-256 不匹配")
        if _require_u32("expected_manifest_crc32", crc32) != self.canonical_crc32:
            raise DatasetManifestError("DatasetManifest CRC32 不匹配")

    @classmethod
    def from_manifest(cls, value: object) -> "DatasetManifest":
        """从持久化清单恢复并核对随附摘要，不读取任何原始 capture。"""

        # v1 没有 AdmissionArtifact 三元身份，不能静默补字段或按 v2 重解释。
        if (
            isinstance(value, Mapping)
            and type(value.get("schema_version")) is int
            and value.get("schema_version") == 1
        ):
            raise DatasetManifestError(LEGACY_MANIFEST_V1_UNTRUSTED)

        expected = frozenset(
            (
                "schema_version",
                "manifest_id",
                "manifest_version",
                "item_id",
                "recipe_version",
                "role",
                "captures",
                "created_by",
                "created_at",
                "canonical_sha256",
                "canonical_crc32",
                "canonical_size_bytes",
            )
        )
        raw = _require_exact_keys(value, expected, "dataset_manifest")
        serialized_captures = raw["captures"]
        if isinstance(serialized_captures, (str, bytes, bytearray, Mapping)):
            raise DatasetManifestError("dataset_manifest.captures 必须是序列")
        try:
            captures = tuple(
                CaptureReference.from_manifest(item)
                for item in serialized_captures
            )
        except TypeError as exc:
            raise DatasetManifestError(
                "dataset_manifest.captures 必须是序列"
            ) from exc

        result = cls(
            manifest_id=raw["manifest_id"],
            manifest_version=raw["manifest_version"],
            item_id=raw["item_id"],
            recipe_version=raw["recipe_version"],
            role=raw["role"],
            captures=captures,
            created_by=raw["created_by"],
            created_at=raw["created_at"],
            schema_version=raw["schema_version"],
        )
        result.verify_identity(raw["canonical_sha256"], raw["canonical_crc32"])
        if _require_u32(
            "expected_manifest_size_bytes", raw["canonical_size_bytes"]
        ) != result.canonical_size_bytes:
            raise DatasetManifestError("DatasetManifest canonical size 不匹配")
        return result


def build_dataset_manifest(
    *,
    manifest_id: str,
    manifest_version: int,
    item_id: str,
    recipe_version: str,
    role: DatasetRole,
    captures: Iterable[CaptureReference],
    created_by: str,
    created_at: str,
) -> DatasetManifest:
    """纯函数式构建清单；不读取、移动或改写 capture 源。"""

    return DatasetManifest(
        manifest_id=manifest_id,
        manifest_version=manifest_version,
        item_id=item_id,
        recipe_version=recipe_version,
        role=role,
        captures=tuple(captures),
        created_by=created_by,
        created_at=created_at,
    )


# 兼容调用方使用“条目”或“准入事实”命名；三者均保持同一严格结构。
DatasetManifestEntry = CaptureReference
CaptureAdmissionFact = CaptureReference


__all__ = [
    "DATASET_MANIFEST_SCHEMA_VERSION",
    "LEGACY_MANIFEST_V1_UNTRUSTED",
    "DatasetManifestError",
    "DatasetRole",
    "DataGrade",
    "CaptureReference",
    "DatasetManifestEntry",
    "CaptureAdmissionFact",
    "DatasetManifest",
    "build_dataset_manifest",
]
