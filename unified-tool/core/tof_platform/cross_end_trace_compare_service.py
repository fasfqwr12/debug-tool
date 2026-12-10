"""公共 DLL 与固件的同帧、同 Profile、逐模块精确 Trace 比较。"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field, fields, is_dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Sequence


CROSS_END_TRACE_CONTEXT_SCHEMA_VERSION = 1
CROSS_END_TRACE_COMPARISON_SCHEMA_VERSION = 1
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
_ENVELOPE_FIELDS = frozenset({"schema_version", "identity", "modules", "final_result"})
_IDENTITY_FIELDS = frozenset(
    {
        "frame_identity",
        "stage_id",
        "profile_hash",
        "profile_version",
        "binary_sha256",
        "build_id",
        "abi_version",
        "trace_schema_version",
    }
)
_CRITICAL_SUFFIXES = (
    ".status",
    ".reason",
    ".action",
    ".next_stage",
)


class CrossEndTraceComparisonError(ValueError):
    """Trace 身份、schema、模块或比较制品违反冻结契约。"""


def _text(name: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CrossEndTraceComparisonError(f"{name} 必须是非空文本")
    return value.strip()


def _sha_text(name: str, value: object) -> str:
    normalized = _text(name, value).upper()
    if len(normalized) != 64 or any(
        character not in "0123456789ABCDEF" for character in normalized
    ) or set(normalized) == {"0"}:
        raise CrossEndTraceComparisonError(f"{name} 必须是非零 SHA-256")
    return normalized


def _positive_int(name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise CrossEndTraceComparisonError(f"{name} 必须是正整数")
    return value


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CrossEndTraceComparisonError("Trace 不允许 NaN 或 Infinity")
        return value
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if is_dataclass(value):
        return {item.name: _plain(getattr(value, item.name)) for item in fields(value)}
    raise CrossEndTraceComparisonError(f"Trace 含不可序列化对象: {type(value).__name__}")


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        _plain(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest().upper()


def _exact(name: str, value: object, expected: frozenset[str]) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CrossEndTraceComparisonError(f"{name} 必须是对象")
    missing = tuple(sorted(expected - set(value)))
    extras = tuple(sorted(set(value) - expected))
    if missing or extras:
        raise CrossEndTraceComparisonError(
            f"{name} 字段不符合契约: missing={missing}, extras={extras}"
        )
    return value


@dataclass(frozen=True, slots=True)
class CrossEndTraceContext:
    """两端 Trace 必须共同绑定的同帧、Profile、ABI 和二进制身份。"""

    schema_version: int
    frame_identity: str
    stage_id: int
    profile_hash: str
    profile_version: int
    public_dll_sha256: str
    firmware_sha256: str
    firmware_build_id: str
    abi_version: int
    trace_schema_version: int

    def __post_init__(self) -> None:
        if self.schema_version != CROSS_END_TRACE_CONTEXT_SCHEMA_VERSION:
            raise CrossEndTraceComparisonError("跨端上下文 schema 不兼容")
        object.__setattr__(self, "frame_identity", _text("frame_identity", self.frame_identity))
        if isinstance(self.stage_id, bool) or self.stage_id not in (0, 1, 2):
            raise CrossEndTraceComparisonError("stage_id 只能为 0、1、2")
        object.__setattr__(self, "profile_hash", _sha_text("profile_hash", self.profile_hash))
        object.__setattr__(
            self, "public_dll_sha256", _sha_text("public_dll_sha256", self.public_dll_sha256)
        )
        object.__setattr__(
            self, "firmware_sha256", _sha_text("firmware_sha256", self.firmware_sha256)
        )
        object.__setattr__(
            self, "firmware_build_id", _text("firmware_build_id", self.firmware_build_id)
        )
        for name in ("profile_version", "abi_version", "trace_schema_version"):
            _positive_int(name, getattr(self, name))


def _validate_envelope(
    endpoint: str,
    value: Mapping[str, Any],
    context: CrossEndTraceContext,
) -> Mapping[str, Any]:
    """先校验端点身份再比较内容，禁止不同帧或不同版本产生伪差异。"""

    envelope = _exact(endpoint, value, _ENVELOPE_FIELDS)
    if envelope["schema_version"] != context.trace_schema_version:
        raise CrossEndTraceComparisonError(f"{endpoint} envelope schema 与上下文不一致")
    identity = _exact(f"{endpoint}.identity", envelope["identity"], _IDENTITY_FIELDS)
    expected_common = {
        "frame_identity": context.frame_identity,
        "stage_id": context.stage_id,
        "profile_hash": context.profile_hash,
        "profile_version": context.profile_version,
        "abi_version": context.abi_version,
        "trace_schema_version": context.trace_schema_version,
    }
    for name, expected in expected_common.items():
        actual = identity[name]
        if name == "profile_hash":
            actual = _sha_text(f"{endpoint}.identity.{name}", actual)
        if actual != expected or type(actual) is not type(expected):
            raise CrossEndTraceComparisonError(
                f"{endpoint}.identity.{name} 与比较上下文不一致"
            )
    expected_binary = (
        context.public_dll_sha256 if endpoint == "dll_trace" else context.firmware_sha256
    )
    if _sha_text(f"{endpoint}.identity.binary_sha256", identity["binary_sha256"]) != expected_binary:
        raise CrossEndTraceComparisonError(f"{endpoint} 二进制身份与上下文不一致")
    build_id = _text(f"{endpoint}.identity.build_id", identity["build_id"])
    if endpoint == "firmware_trace" and build_id != context.firmware_build_id:
        raise CrossEndTraceComparisonError("firmware_trace build_id 与上下文不一致")

    modules = envelope["modules"]
    if not isinstance(modules, Mapping) or set(modules) != set(_MODULE_ORDER):
        raise CrossEndTraceComparisonError(
            f"{endpoint}.modules 必须精确包含冻结运行链十个模块"
        )
    normalized_modules: dict[str, Any] = {}
    for module in _MODULE_ORDER:
        snapshot = modules[module]
        if not isinstance(snapshot, Mapping):
            raise CrossEndTraceComparisonError(f"{endpoint}.modules.{module} 必须是对象")
        if "status" not in snapshot or "reason" not in snapshot:
            raise CrossEndTraceComparisonError(
                f"{endpoint}.modules.{module} 缺 status/reason"
            )
        if module in {"StagePolicy", "Controller"} and (
            "action" not in snapshot or "next_stage" not in snapshot
        ):
            raise CrossEndTraceComparisonError(
                f"{endpoint}.modules.{module} 缺 action/next_stage"
            )
        normalized_modules[module] = _plain(snapshot)
    return MappingProxyType(
        {
            "schema_version": envelope["schema_version"],
            "identity": _plain(identity),
            "modules": normalized_modules,
            "final_result": _plain(envelope["final_result"]),
        }
    )


def _flatten(value: Any, path: str = "") -> Mapping[str, Any]:
    result: dict[str, Any] = {}
    if isinstance(value, Mapping):
        if not value:
            result[path] = {}
        for key in sorted(value):
            child = f"{path}.{key}" if path else str(key)
            result.update(_flatten(value[key], child))
    elif isinstance(value, list):
        if not value:
            result[path] = []
        for index, item in enumerate(value):
            result.update(_flatten(item, f"{path}[{index}]"))
    else:
        result[path] = value
    return MappingProxyType(result)


def _module_from_path(path: str) -> str:
    if path.startswith("modules."):
        candidate = path.split(".", 2)[1]
        if candidate in _MODULE_ORDER:
            return candidate
    if path.startswith("final_result"):
        return "Controller"
    return "IDENTITY"


def _validate_ignore_paths(
    ignore_paths: Sequence[str],
    dll_flat: Mapping[str, Any],
    firmware_flat: Mapping[str, Any],
) -> tuple[str, ...]:
    normalized = tuple(_text("ignore_path", item) for item in ignore_paths)
    if len(set(normalized)) != len(normalized):
        raise CrossEndTraceComparisonError("ignore_paths 不得重复")
    for path in normalized:
        if "*" in path or path.startswith("identity") or path.startswith("final_result"):
            raise CrossEndTraceComparisonError("ignore_paths 不得使用通配符或忽略身份/最终结果")
        if path.endswith(_CRITICAL_SUFFIXES) or path in {
            "modules.StagePolicy.action",
            "modules.StagePolicy.next_stage",
            "modules.Controller.action",
            "modules.Controller.next_stage",
        }:
            raise CrossEndTraceComparisonError("ignore_paths 不得隐藏状态、原因或动作")
        if path not in dll_flat or path not in firmware_flat:
            raise CrossEndTraceComparisonError(f"ignore_path 在两端并非共同叶子字段: {path}")
    return tuple(sorted(normalized))


@dataclass(frozen=True, slots=True)
class CrossEndTraceComparisonArtifact:
    """逐字段差异、首错模块和比较身份的不可发布制品。"""

    context: CrossEndTraceContext
    dll_trace_sha256: str
    firmware_trace_sha256: str
    ignore_paths: tuple[str, ...]
    module_results: tuple[Mapping[str, Any], ...]
    mismatches: tuple[Mapping[str, Any], ...]
    first_mismatch_module: str | None
    schema_version: int = CROSS_END_TRACE_COMPARISON_SCHEMA_VERSION
    canonical_sha256: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "ignore_paths", tuple(self.ignore_paths))
        object.__setattr__(
            self,
            "module_results",
            tuple(MappingProxyType(dict(item)) for item in self.module_results),
        )
        object.__setattr__(
            self,
            "mismatches",
            tuple(MappingProxyType(dict(item)) for item in self.mismatches),
        )
        object.__setattr__(self, "canonical_sha256", _sha256(self._content()))
        self.assert_integrity()

    @property
    def status(self) -> str:
        return "CROSS_END_TRACE_MATCH" if not self.mismatches else "CROSS_END_TRACE_MISMATCH"

    def _content(self) -> Mapping[str, Any]:
        return {
            "schema_version": self.schema_version,
            "context": self.context,
            "dll_trace_sha256": self.dll_trace_sha256,
            "firmware_trace_sha256": self.firmware_trace_sha256,
            "ignore_paths": self.ignore_paths,
            "module_results": self.module_results,
            "mismatches": self.mismatches,
            "first_mismatch_module": self.first_mismatch_module,
        }

    def assert_integrity(self) -> None:
        if self.schema_version != CROSS_END_TRACE_COMPARISON_SCHEMA_VERSION:
            raise CrossEndTraceComparisonError("比较制品 schema 不兼容")
        for name in ("dll_trace_sha256", "firmware_trace_sha256"):
            _sha_text(name, getattr(self, name))
        expected_first = self.mismatches[0]["module"] if self.mismatches else None
        if self.first_mismatch_module != expected_first:
            raise CrossEndTraceComparisonError("首错模块与差异序列不一致")
        if _sha256(self._content()) != self.canonical_sha256:
            raise CrossEndTraceComparisonError("比较制品内容摘要失效")

    def as_workbench_payload(self) -> Mapping[str, Any]:
        matched = not self.mismatches
        return {
            "success": matched,
            "schema_version": self.schema_version,
            "status": self.status,
            "canonical_sha256": self.canonical_sha256,
            "context": _plain(self.context),
            "dll_trace_sha256": self.dll_trace_sha256,
            "firmware_trace_sha256": self.firmware_trace_sha256,
            "ignore_paths": list(self.ignore_paths),
            "module_results": _plain(self.module_results),
            "mismatch_count": len(self.mismatches),
            "first_mismatch_module": self.first_mismatch_module,
            "mismatches": _plain(self.mismatches),
            "qualification": {"cross_end_trace": "PASS" if matched else "FAIL"},
            "release_eligible": False,
            "command_sent": False,
            "device_connected": False,
            "slipway_moved": False,
            "capture_started": False,
            "production_database_written": False,
            "flash_written": False,
        }


def compare_cross_end_traces(
    *,
    dll_trace: Mapping[str, Any],
    firmware_trace: Mapping[str, Any],
    context: CrossEndTraceContext,
    ignore_paths: Sequence[str] = (),
) -> CrossEndTraceComparisonArtifact:
    """比较两端完整模块事实；身份不一致直接拒绝，业务差异结构化返回。"""

    if type(context) is not CrossEndTraceContext:
        raise CrossEndTraceComparisonError("context 必须是 CrossEndTraceContext")
    dll = _validate_envelope("dll_trace", dll_trace, context)
    firmware = _validate_envelope("firmware_trace", firmware_trace, context)
    dll_flat = _flatten({"modules": dll["modules"], "final_result": dll["final_result"]})
    firmware_flat = _flatten(
        {"modules": firmware["modules"], "final_result": firmware["final_result"]}
    )
    ignored = _validate_ignore_paths(ignore_paths, dll_flat, firmware_flat)
    paths = sorted(set(dll_flat) | set(firmware_flat))
    mismatches: list[Mapping[str, Any]] = []
    module_counts = {module: {"compared": 0, "mismatched": 0} for module in _MODULE_ORDER}
    missing = object()
    for path in paths:
        if path in ignored:
            continue
        module = _module_from_path(path)
        left = dll_flat.get(path, missing)
        right = firmware_flat.get(path, missing)
        if module in module_counts:
            module_counts[module]["compared"] += 1
        equal = left is not missing and right is not missing and type(left) is type(right) and left == right
        if not equal:
            if module in module_counts:
                module_counts[module]["mismatched"] += 1
            mismatches.append(
                MappingProxyType(
                    {
                        "module": module,
                        "path": path,
                        "dll_value": "<MISSING>" if left is missing else left,
                        "firmware_value": "<MISSING>" if right is missing else right,
                    }
                )
            )
    order = {name: index for index, name in enumerate(_MODULE_ORDER)}
    mismatches.sort(key=lambda item: (order.get(str(item["module"]), -1), str(item["path"])))
    module_results = tuple(
        MappingProxyType(
            {
                "module": module,
                "compared_field_count": module_counts[module]["compared"],
                "mismatch_count": module_counts[module]["mismatched"],
                "status": "PASS" if module_counts[module]["mismatched"] == 0 else "FAIL",
            }
        )
        for module in _MODULE_ORDER
    )
    return CrossEndTraceComparisonArtifact(
        context=context,
        dll_trace_sha256=_sha256(dll),
        firmware_trace_sha256=_sha256(firmware),
        ignore_paths=ignored,
        module_results=module_results,
        mismatches=tuple(mismatches),
        first_mismatch_module=(str(mismatches[0]["module"]) if mismatches else None),
    )


__all__ = [
    "CROSS_END_TRACE_COMPARISON_SCHEMA_VERSION",
    "CROSS_END_TRACE_CONTEXT_SCHEMA_VERSION",
    "CrossEndTraceComparisonArtifact",
    "CrossEndTraceComparisonError",
    "CrossEndTraceContext",
    "compare_cross_end_traces",
]
