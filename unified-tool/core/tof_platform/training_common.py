"""统一 ToF 离线训练器共用的确定性数据、数学和 Delta 身份。

训练输入只接受已经分类、已经准入且带 Profile/Artifact/Manifest 身份的数据。
本模块不读取设备、数据库或波形文件；所有算法只消费调用方显式传入的整数
特征。回归使用 Fraction 精确求解，避免不同 Python/CPU 的浮点求解器产生候选
漂移；需要进入 J58 ABI 的系数只在最终出口量化一次为 IEEE754 binary32 位型。
"""

from __future__ import annotations

import hashlib
import json
import math
import struct
import zlib
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from fractions import Fraction
from types import MappingProxyType
from typing import Any, Iterable, Mapping, Sequence

from .profile_contract import CanonicalBlock


TRAINING_COMMON_SCHEMA_VERSION = 1
MAX_TRAINING_OBSERVATIONS = 200_000
MAX_SEARCH_CANDIDATES = 16_384


class TrainingDataError(ValueError):
    """训练数据、身份或确定性数学条件不成立。"""


def require_mapping(name: str, value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise TrainingDataError(f"{name} 必须是对象")
    return value


def require_sequence(name: str, value: Any, *, minimum: int = 1) -> tuple[Any, ...]:
    if not isinstance(value, (tuple, list)):
        raise TrainingDataError(f"{name} 必须是数组")
    result = tuple(value)
    if len(result) < minimum:
        raise TrainingDataError(f"{name} 至少需要 {minimum} 项")
    if len(result) > MAX_TRAINING_OBSERVATIONS:
        raise TrainingDataError(f"{name} 超过 {MAX_TRAINING_OBSERVATIONS} 项上限")
    return result


def require_text(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TrainingDataError(f"{name} 不能为空")
    return value.strip()


def require_int(
    name: str,
    value: Any,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TrainingDataError(f"{name} 必须是整数")
    if minimum is not None and value < minimum:
        raise TrainingDataError(f"{name} 不能小于 {minimum}")
    if maximum is not None and value > maximum:
        raise TrainingDataError(f"{name} 不能大于 {maximum}")
    return value


def optional_int(
    name: str,
    value: Any,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int | None:
    if value is None:
        return None
    return require_int(name, value, minimum=minimum, maximum=maximum)


def require_bool(name: str, value: Any) -> bool:
    if type(value) is not bool:
        raise TrainingDataError(f"{name} 必须是布尔值")
    return value


def require_sha256(name: str, value: Any) -> str:
    text = require_text(name, value).upper()
    if (
        len(text) != 64
        or set(text) == {"0"}
        or any(character not in "0123456789ABCDEF" for character in text)
    ):
        raise TrainingDataError(f"{name} 必须是非零 64 位十六进制 SHA-256")
    return text


def ppm(name: str, value: Any, *, default: int) -> int:
    if value is None:
        return default
    return require_int(name, value, minimum=0, maximum=1_000_000)


def ratio_ppm(numerator: int, denominator: int) -> int:
    """按最近整数输出百万分比；零分母表示该类别未覆盖。"""

    if denominator <= 0:
        return 0
    return (numerator * 1_000_000 + denominator // 2) // denominator


@dataclass(frozen=True, slots=True)
class TrainingIdentity:
    """所有候选参数共同绑定的多事务训练集合身份。"""

    profile_sha256: str
    training_dataset_collection_sha256: str
    admission_artifact_sha256s: tuple[str, ...]
    source_dataset_manifest_sha256s: tuple[str, ...]
    dataset_role: str
    schema_version: int = 2

    def __post_init__(self) -> None:
        if self.schema_version != 2:
            raise TrainingDataError("训练身份 schema 必须为 2")
        object.__setattr__(self, "profile_sha256", require_sha256("profile_sha256", self.profile_sha256))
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
            raise TrainingDataError(
                "训练身份必须绑定非空且等量的 Artifact/源 Manifest 集合"
            )
        object.__setattr__(
            self, "admission_artifact_sha256s", artifact_ids
        )
        object.__setattr__(
            self, "source_dataset_manifest_sha256s", manifest_ids
        )
        role = require_text("dataset_role", self.dataset_role).upper()
        if role not in {"TRAIN", "SYNTHETIC", "DIAGNOSTIC"}:
            raise TrainingDataError(
                "训练器只接受 TRAIN、SYNTHETIC 或 DIAGNOSTIC 数据角色"
            )
        object.__setattr__(self, "dataset_role", role)

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            "schema_version": self.schema_version,
            "profile_sha256": self.profile_sha256,
            "training_dataset_collection_sha256": (
                self.training_dataset_collection_sha256
            ),
            "admission_artifact_sha256s": self.admission_artifact_sha256s,
            "source_dataset_manifest_sha256s": (
                self.source_dataset_manifest_sha256s
            ),
            "dataset_role": self.dataset_role,
        }


def parse_training_identity(request: Mapping[str, Any]) -> TrainingIdentity:
    """解析 v2 多事务集合身份；旧单 Artifact 身份不再可用于训练。"""

    source = request.get("identity")
    identity = require_mapping("identity", source)
    expected = {
        "schema_version",
        "profile_sha256",
        "training_dataset_collection_sha256",
        "admission_artifact_sha256s",
        "source_dataset_manifest_sha256s",
        "dataset_role",
    }
    if set(identity) != expected:
        raise TrainingDataError(
            f"identity 字段不完整: missing={sorted(expected-set(identity))}, "
            f"extras={sorted(set(identity)-expected)}"
        )
    return TrainingIdentity(
        schema_version=require_int(
            "identity.schema_version", identity["schema_version"], minimum=2, maximum=2
        ),
        profile_sha256=identity["profile_sha256"],
        training_dataset_collection_sha256=(
            identity["training_dataset_collection_sha256"]
        ),
        admission_artifact_sha256s=tuple(require_sequence(
            "identity.admission_artifact_sha256s",
            identity["admission_artifact_sha256s"],
            minimum=1,
        )),
        source_dataset_manifest_sha256s=tuple(require_sequence(
            "identity.source_dataset_manifest_sha256s",
            identity["source_dataset_manifest_sha256s"],
            minimum=1,
        )),
        dataset_role=identity["dataset_role"],
    )


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, Enum):
        return _plain(value.value)
    if isinstance(value, Fraction):
        return {"numerator": value.numerator, "denominator": value.denominator}
    if isinstance(value, CanonicalBlock):
        return _plain(value.as_manifest())
    if isinstance(value, Mapping):
        return {str(key): _plain(value[key]) for key in sorted(value, key=str)}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if is_dataclass(value):
        return {
            item.name: _plain(getattr(value, item.name))
            for item in fields(value)
            if item.init
        }
    as_manifest = getattr(value, "as_manifest", None)
    if callable(as_manifest):
        return _plain(as_manifest())
    raise TrainingDataError(f"{type(value).__name__} 不能进入训练制品 canonical JSON")


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        _plain(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def canonical_identity(value: Any) -> tuple[str, int, int]:
    raw = canonical_bytes(value)
    return (
        hashlib.sha256(raw).hexdigest().upper(),
        zlib.crc32(raw) & 0xFFFFFFFF,
        len(raw),
    )


def frozen_mapping(value: Mapping[str, Any]) -> Mapping[str, Any]:
    """浅层冻结结构化指标；内部值必须已经是不可变标量或元组。"""

    return MappingProxyType(dict(value))


@dataclass(frozen=True, slots=True)
class TrainingDeltaArtifact:
    """四类训练器共用的候选 Delta 内容身份与不可发布边界。"""

    domain_id: str
    delta_kind: str
    identity: TrainingIdentity
    parameter_blocks: tuple[CanonicalBlock, ...]
    model_deltas: tuple[Mapping[str, Any], ...]
    metrics: Mapping[str, Any]
    runtime_compatible: bool
    runtime_blockers: tuple[str, ...] = ()
    schema_version: int = TRAINING_COMMON_SCHEMA_VERSION
    canonical_sha256: str = ""
    canonical_crc32: int = 0
    canonical_size_bytes: int = 0

    def __post_init__(self) -> None:
        if self.schema_version != TRAINING_COMMON_SCHEMA_VERSION:
            raise TrainingDataError("训练 Delta schema 不匹配")
        object.__setattr__(self, "domain_id", require_text("domain_id", self.domain_id))
        object.__setattr__(self, "delta_kind", require_text("delta_kind", self.delta_kind))
        if not isinstance(self.identity, TrainingIdentity):
            raise TrainingDataError("identity 必须是 TrainingIdentity")
        blocks = tuple(self.parameter_blocks)
        if any(not isinstance(item, CanonicalBlock) for item in blocks):
            raise TrainingDataError("parameter_blocks 只能包含 CanonicalBlock")
        models = tuple(frozen_mapping(dict(item)) for item in self.model_deltas)
        blockers = tuple(require_text("runtime_blocker", item) for item in self.runtime_blockers)
        if self.runtime_compatible and blockers:
            raise TrainingDataError("runtime_compatible=true 时不得携带运行时阻塞")
        object.__setattr__(self, "parameter_blocks", blocks)
        object.__setattr__(self, "model_deltas", models)
        object.__setattr__(self, "metrics", frozen_mapping(dict(self.metrics)))
        object.__setattr__(self, "runtime_blockers", blockers)
        sha, crc, size = canonical_identity(self._content_manifest())
        object.__setattr__(self, "canonical_sha256", sha)
        object.__setattr__(self, "canonical_crc32", crc)
        object.__setattr__(self, "canonical_size_bytes", size)

    def _content_manifest(self) -> Mapping[str, Any]:
        return {
            "schema_version": self.schema_version,
            "domain_id": self.domain_id,
            "delta_kind": self.delta_kind,
            "identity": self.identity.as_manifest(),
            "parameter_blocks": tuple(item.as_manifest() for item in self.parameter_blocks),
            "model_deltas": self.model_deltas,
            "metrics": self.metrics,
            "runtime_compatible": self.runtime_compatible,
            "runtime_blockers": self.runtime_blockers,
        }

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            **self._content_manifest(),
            "canonical_sha256": self.canonical_sha256,
            "canonical_crc32": self.canonical_crc32,
            "canonical_size_bytes": self.canonical_size_bytes,
        }

    def as_workbench_payload(self) -> dict[str, Any]:
        return {
            "success": True,
            "status": (
                "CANDIDATE_DELTA_READY"
                if self.runtime_compatible
                else "CANDIDATE_DELTA_READY_WITH_RUNTIME_BLOCKERS"
            ),
            "domain_id": self.domain_id,
            "candidate_delta": _plain(self.as_manifest()),
            "metrics": _plain(self.metrics),
            "runtime_compatible": self.runtime_compatible,
            "blockers": [
                {"code": item, "detail": item} for item in self.runtime_blockers
            ],
            "qualification": {
                "T1": "EVIDENCE_IDENTITY_BOUND_NOT_PERFORMANCE_VERIFIED",
                "V1": "NOT_RUN",
                "F1": "NOT_RUN",
            },
            "release_eligible": False,
            "device_connected": False,
            "slipway_moved": False,
            "production_database_written": False,
            "flash_written": False,
        }


def select_grid(values: Iterable[int], *, maximum_points: int = 5) -> tuple[int, ...]:
    """从有序唯一门限中确定性抽取端点和等距分位，限制笛卡尔积规模。"""

    unique = sorted(set(int(item) for item in values))
    if not unique:
        return ()
    if len(unique) <= maximum_points:
        return tuple(unique)
    indexes = {
        (index * (len(unique) - 1)) // (maximum_points - 1)
        for index in range(maximum_points)
    }
    return tuple(unique[index] for index in sorted(indexes))


def limited_product(*axes: Sequence[Any], limit: int = MAX_SEARCH_CANDIDATES):
    """按轴顺序生成确定性有限搜索空间，超过预算时立即拒绝而非静默截断。"""

    total = 1
    for axis in axes:
        total *= len(axis)
    if total > limit:
        raise TrainingDataError(f"候选搜索空间 {total} 超过上限 {limit}")

    def walk(depth: int, prefix: tuple[Any, ...]):
        if depth == len(axes):
            yield prefix
            return
        for item in axes[depth]:
            yield from walk(depth + 1, (*prefix, item))

    return walk(0, ())


def solve_exact_least_squares(
    rows: Sequence[Sequence[int | Fraction]],
    targets: Sequence[int | Fraction],
) -> tuple[Fraction, ...]:
    """用正规方程和有理数高斯消元求唯一解；秩不足明确失败关闭。"""

    if not rows or len(rows) != len(targets):
        raise TrainingDataError("回归矩阵和目标数量不一致或为空")
    width = len(rows[0])
    if width == 0 or any(len(row) != width for row in rows):
        raise TrainingDataError("回归矩阵列数必须一致且非零")
    if len(rows) < width:
        raise TrainingDataError(f"回归至少需要 {width} 条观测")
    matrix = [[Fraction(value) for value in row] for row in rows]
    vector = [Fraction(value) for value in targets]
    normal = [
        [sum((row[left] * row[right] for row in matrix), Fraction(0)) for right in range(width)]
        + [sum((row[left] * target for row, target in zip(matrix, vector)), Fraction(0))]
        for left in range(width)
    ]
    for column in range(width):
        pivot = next((row for row in range(column, width) if normal[row][column] != 0), None)
        if pivot is None:
            raise TrainingDataError("回归矩阵秩不足，不能生成确定模型")
        if pivot != column:
            normal[column], normal[pivot] = normal[pivot], normal[column]
        divisor = normal[column][column]
        normal[column] = [value / divisor for value in normal[column]]
        for row in range(width):
            if row == column:
                continue
            factor = normal[row][column]
            if factor != 0:
                normal[row] = [
                    left - factor * right
                    for left, right in zip(normal[row], normal[column])
                ]
    return tuple(normal[index][-1] for index in range(width))


def fraction_manifest(value: Fraction) -> Mapping[str, int]:
    return {"numerator": value.numerator, "denominator": value.denominator}


def fraction_to_f32_bits(value: Fraction) -> int:
    """候选系数只在 ABI 出口量化一次，返回无符号 binary32 位型。"""

    converted = float(value)
    if not math.isfinite(converted):
        raise TrainingDataError("拟合系数超出有限 float32 候选范围")
    try:
        raw = struct.pack("<f", converted)
    except OverflowError as exc:
        raise TrainingDataError("拟合系数无法表示为 float32") from exc
    bits = int.from_bytes(raw, "little")
    if (bits & 0x7F800000) == 0x7F800000:
        raise TrainingDataError("拟合系数量化后成为 NaN/Inf")
    return bits


def f32_from_bits(bits: int) -> float:
    value = require_int("float32 bits", bits, minimum=0, maximum=0xFFFFFFFF)
    return struct.unpack("<f", value.to_bytes(4, "little"))[0]


def ceil_div(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        raise TrainingDataError("ceil_div 分母必须大于零")
    return -(-numerator // denominator)


def regression_metrics(actual: Sequence[int], predicted: Sequence[int]) -> Mapping[str, int]:
    if not actual or len(actual) != len(predicted):
        raise TrainingDataError("回归指标输入数量不一致或为空")
    residuals = [estimate - truth for truth, estimate in zip(actual, predicted)]
    absolute = sorted(abs(value) for value in residuals)
    count = len(residuals)
    mae = (sum(absolute) + count // 2) // count
    mse_floor = sum(value * value for value in residuals) // count
    rmse = math.isqrt(mse_floor)
    p95_index = max(0, ceil_div(95 * count, 100) - 1)
    return MappingProxyType(
        {
            "sample_count": count,
            "mean_error_mm": int(round(sum(residuals) / count)),
            "mae_mm": mae,
            "rmse_floor_mm": rmse,
            "p95_abs_error_mm": absolute[p95_index],
            "max_abs_error_mm": absolute[-1],
        }
    )


__all__ = [
    "MAX_SEARCH_CANDIDATES",
    "TRAINING_COMMON_SCHEMA_VERSION",
    "TrainingDataError",
    "TrainingDeltaArtifact",
    "TrainingIdentity",
    "canonical_bytes",
    "canonical_identity",
    "ceil_div",
    "f32_from_bits",
    "fraction_manifest",
    "fraction_to_f32_bits",
    "limited_product",
    "optional_int",
    "parse_training_identity",
    "ppm",
    "ratio_ppm",
    "regression_metrics",
    "require_bool",
    "require_int",
    "require_mapping",
    "require_sequence",
    "require_sha256",
    "require_text",
    "select_grid",
    "solve_exact_least_squares",
]
