"""统一 ToF 最小回放闭环的不可变 ProfilePackage 契约。

本模块只描述上位机可持久化、可内容寻址的 Profile 与发布证据。运行时
ctypes 指针、设备连接、数据库句柄和 Flash 写入均不属于该契约。所有
SHA-256 都基于 UTF-8 canonical JSON；CRC32 只用于内容完整性检查，不是安全
签名，也不能替代训练、独立验证或真实设备证据。
"""

from __future__ import annotations

import hashlib
import json
import zlib
from dataclasses import dataclass, field, fields, is_dataclass, replace
from enum import Enum, IntEnum
from types import MappingProxyType
from typing import Any, Mapping

from .abi12 import (
    TOF_RANGING_ABI_VERSION,
    TOF_RANGING_FEATURE_SCHEMA_VERSION,
    TOF_RANGING_PROFILE_SCHEMA_VERSION,
    TOF_RANGING_TRACE_SCHEMA_VERSION,
)
from .frame_contract import FRAME_SCHEMA_VERSION, StageConfigRecord, StageId


PROFILE_PACKAGE_SCHEMA_VERSION = 1
STAGE_POLICY_STP1_DELTA_PACKAGE_SCHEMA_VERSION = 1
STAGE_POLICY_INDEPENDENT_GATES_DELTA_PACKAGE_SCHEMA_VERSION = 1
_PROFILE_ORIGIN_POLICY_SECTION_ID = "__PROFILE_ORIGIN_POLICY_V1__"
FEATURE_STRENGTH = 1 << 0
FEATURE_SNR = 1 << 1
FEATURE_WIDTH_ENERGY = 1 << 2
FEATURE_FREQUENCY_POSITION = 1 << 3
FEATURE_STABILITY = 1 << 4
KNOWN_FEATURE_MASK = (
    FEATURE_STRENGTH
    | FEATURE_SNR
    | FEATURE_WIDTH_ENERGY
    | FEATURE_FREQUENCY_POSITION
    | FEATURE_STABILITY
)


class ProfileContractError(ValueError):
    """Profile 内容、身份或证据无法按当前冻结契约解释。"""


class ReleaseEligibilityError(ProfileContractError):
    """ProfilePackage 尚未满足全部发布硬门。"""


class ProductMode(IntEnum):
    """产品模式只选择能力和模型路由，不改变公共状态机。"""

    FREQUENCY_TUNED = 1
    VOLTAGE_TUNED = 2


class SignalClass(IntEnum):
    """只有普通和饱和可算信号能够注册距离模型。"""

    NORMAL = 1
    SATURATED_CALCULABLE = 2
    SATURATED_UNCALCULABLE = 3


class EvidenceRole(str, Enum):
    TRAINING = "TRAINING"
    VALIDATION = "VALIDATION"


class EvidenceScope(str, Enum):
    """T1/V1 是证据资格，不表示任何性能数值已经通过。"""

    T1 = "T1"
    V1 = "V1"


class GateStatus(str, Enum):
    NOT_RUN = "NOT_RUN"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    PASS = "PASS"
    FAIL = "FAIL"
    STALE = "STALE"


class GateEvidenceScope(str, Enum):
    STATIC = "STATIC"
    BUILD = "BUILD"
    REAL_DATA = "REAL_DATA"
    SYNTHETIC = "SYNTHETIC"
    DIAGNOSTIC = "DIAGNOSTIC"


class ProfileProvenanceScope(str, Enum):
    """Profile 参数的永久来源身份，禁止在换包时降格或抹除。"""

    REAL = "REAL"
    SYNTHETIC = "SYNTHETIC"


class ProfileReleasePolicy(str, Enum):
    """Profile 的发布上限；NEVER 不允许被后补证据提升。"""

    EVIDENCE_GATED = "EVIDENCE_GATED"
    NEVER = "NEVER"


class ReleaseGate(str, Enum):
    """对应现行平台规范 G0 至 G8 的不可跳过发布门。"""

    G0_STATIC = "G0_STATIC"
    G1_ACQUISITION = "G1_ACQUISITION"
    G2_CROSS_END_CANONICAL = "G2_CROSS_END_CANONICAL"
    G3_MODULE = "G3_MODULE"
    G4_INDEPENDENT_VALIDATION = "G4_INDEPENDENT_VALIDATION"
    G5_C_SYNC = "G5_C_SYNC"
    G6_RECURSIVE_REPLAY = "G6_RECURSIVE_REPLAY"
    G7_AUTO_MODE = "G7_AUTO_MODE"
    G8_SYSTEM_FINAL = "G8_SYSTEM_FINAL"


REQUIRED_GATE_SCOPES: Mapping[ReleaseGate, GateEvidenceScope] = MappingProxyType(
    {
        ReleaseGate.G0_STATIC: GateEvidenceScope.STATIC,
        ReleaseGate.G1_ACQUISITION: GateEvidenceScope.REAL_DATA,
        ReleaseGate.G2_CROSS_END_CANONICAL: GateEvidenceScope.REAL_DATA,
        ReleaseGate.G3_MODULE: GateEvidenceScope.REAL_DATA,
        ReleaseGate.G4_INDEPENDENT_VALIDATION: GateEvidenceScope.REAL_DATA,
        ReleaseGate.G5_C_SYNC: GateEvidenceScope.BUILD,
        ReleaseGate.G6_RECURSIVE_REPLAY: GateEvidenceScope.REAL_DATA,
        ReleaseGate.G7_AUTO_MODE: GateEvidenceScope.REAL_DATA,
        ReleaseGate.G8_SYSTEM_FINAL: GateEvidenceScope.REAL_DATA,
    }
)


def _require_text(name: str, value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProfileContractError(f"{name} 不能为空")
    return value.strip()


def _require_sha256(name: str, value: str) -> str:
    normalized = _require_text(name, value).upper()
    if len(normalized) != 64 or any(ch not in "0123456789ABCDEF" for ch in normalized):
        raise ProfileContractError(f"{name} 必须是 64 位十六进制 SHA-256")
    if set(normalized) == {"0"}:
        raise ProfileContractError(f"{name} 不能为全零身份")
    return normalized


def _require_u32(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFFFFFF:
        raise ProfileContractError(f"{name} 必须位于 U32 范围")
    return value


def _require_positive_u32(name: str, value: int) -> int:
    value = _require_u32(name, value)
    if value == 0:
        raise ProfileContractError(f"{name} 必须大于零")
    return value


def _freeze_canonical(value: Any, path: str = "payload") -> Any:
    """复制并递归冻结仅含确定性 JSON 标量的参数内容。"""

    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        if not -(1 << 63) <= value <= (1 << 64) - 1:
            raise ProfileContractError(f"{path} 整数超出 canonical 64 位范围")
        return value
    if isinstance(value, Mapping):
        frozen: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str) or not key:
                raise ProfileContractError(f"{path} 的键必须是非空字符串")
            frozen[key] = _freeze_canonical(item, f"{path}.{key}")
        return MappingProxyType(dict(sorted(frozen.items())))
    if isinstance(value, (tuple, list)):
        return tuple(
            _freeze_canonical(item, f"{path}[{index}]")
            for index, item in enumerate(value)
        )
    raise ProfileContractError(
        f"{path} 只能包含字符串、整数、布尔、null、映射或序列；禁止浮点和可变对象"
    )


def _plain(value: Any) -> Any:
    """把冻结值转为 canonical JSON 可编码的普通对象。"""

    if isinstance(value, Enum):
        return _plain(value.value)
    if isinstance(value, Mapping):
        return {key: _plain(value[key]) for key in sorted(value)}
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    if is_dataclass(value):
        return {
            item.name: _plain(getattr(value, item.name))
            for item in fields(value)
            if item.init
        }
    if value is None or isinstance(value, (str, bool, int)):
        return value
    raise ProfileContractError(f"对象 {type(value).__name__} 不能进入 canonical JSON")


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        _plain(value),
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


def stage_config_canonical_manifest(
    config: StageConfigRecord, runtime_payload: Mapping[str, Any]
) -> Mapping[str, Any]:
    """生成 Profile 10 唯一 StageConfig 身份前映像。

    哈希字段本身不进入前映像，避免自引用。字段名、JSON 键序和整数值均由
    本模块固定；固件不重复计算 SHA-256，而是在同帧启动事务中逐字段证明
    实际配置相等后，才复制发布者生成的摘要。
    """

    if not isinstance(config, StageConfigRecord):
        raise ProfileContractError("config 必须是 StageConfigRecord")
    if not isinstance(runtime_payload, Mapping):
        raise ProfileContractError("STAGE_RUNTIME payload 必须是映射")
    required_runtime = {
        "stage_id",
        "tx_timebase_id",
        "temperature_correction_q16_bins",
        "voltage_correction_q16_bins",
    }
    if set(runtime_payload) != required_runtime:
        raise ProfileContractError("STAGE_RUNTIME 字段不完整或包含未知字段")
    if int(runtime_payload["stage_id"]) != int(config.stage_id):
        raise ProfileContractError("STAGE_RUNTIME 阶段与 StageConfig 不一致")
    return MappingProxyType(
        {
            "schema_version": TOF_RANGING_PROFILE_SCHEMA_VERSION,
            "stage_id": int(config.stage_id),
            "tuning_mode": config.tuning_mode,
            "frequency_low_hz": config.frequency_low_hz,
            "frequency_high_hz": config.frequency_high_hz,
            "frequency_set_hz": config.frequency_set_hz,
            "frequency_set_control_code": config.frequency_set_control_code,
            "ld_setpoint_mv": config.ld_setpoint_mv,
            "apd_setpoint_mv": config.apd_setpoint_mv,
            "tx_pulse_width_code": config.tx_pulse_width_code,
            "tx_timebase_id": _require_u32(
                "tx_timebase_id", int(runtime_payload["tx_timebase_id"])
            ),
            "accumulation_budget": config.accumulation_budget,
            "wave_sample_count": config.wave_sample_count,
            "sample_window_start_bins": config.sample_window_start_bins,
            "physical_bin_offset_q16": config.physical_bin_offset_q16,
            "delay_q16_bins": config.delay_q16_bins,
            "sample_period_ps": config.sample_period_ps,
            "temperature_correction_q16_bins": int(
                runtime_payload["temperature_correction_q16_bins"]
            ),
            "voltage_correction_q16_bins": int(
                runtime_payload["voltage_correction_q16_bins"]
            ),
            "profile_version": config.profile_version,
            "frequency_low_control_code": config.frequency_low_control_code,
            "frequency_high_control_code": config.frequency_high_control_code,
            "accumulation_lower": config.accumulation_lower,
            "threshold_judge_count": config.threshold_judge_count,
            "pre_threshold_code": config.pre_threshold_code,
            "stream_segment_accumulation": config.stream_segment_accumulation,
            "stream_segment_count": config.stream_segment_count,
            "ld_applied_code": config.ld_applied_code,
            "apd_applied_code": config.apd_applied_code,
        }
    )


def stage_config_canonical_sha256(
    config: StageConfigRecord, runtime_payload: Mapping[str, Any]
) -> str:
    """按 Profile 10 固定 canonical JSON 计算完整 StageConfig SHA-256。"""

    return hashlib.sha256(
        _canonical_bytes(stage_config_canonical_manifest(config, runtime_payload))
    ).hexdigest().upper()


def bind_stage_config_canonical_hash(
    config: StageConfigRecord, runtime_payload: Mapping[str, Any]
) -> StageConfigRecord:
    """返回仅替换摘要的不可变 StageConfig，供发布者唯一生成身份。"""

    return replace(
        config,
        stage_config_hash=stage_config_canonical_sha256(config, runtime_payload),
    )


@dataclass(frozen=True, slots=True)
class ContractVersions:
    """最小回放包必须与当前 ABI 12 全版本链逐项一致。"""

    package_schema_version: int = PROFILE_PACKAGE_SCHEMA_VERSION
    abi_version: int = TOF_RANGING_ABI_VERSION
    profile_schema_version: int = TOF_RANGING_PROFILE_SCHEMA_VERSION
    feature_schema_version: int = TOF_RANGING_FEATURE_SCHEMA_VERSION
    trace_schema_version: int = TOF_RANGING_TRACE_SCHEMA_VERSION
    frame_schema_version: int = FRAME_SCHEMA_VERSION

    def __post_init__(self) -> None:
        expected = {
            "package_schema_version": PROFILE_PACKAGE_SCHEMA_VERSION,
            "abi_version": TOF_RANGING_ABI_VERSION,
            "profile_schema_version": TOF_RANGING_PROFILE_SCHEMA_VERSION,
            "feature_schema_version": TOF_RANGING_FEATURE_SCHEMA_VERSION,
            "trace_schema_version": TOF_RANGING_TRACE_SCHEMA_VERSION,
            "frame_schema_version": FRAME_SCHEMA_VERSION,
        }
        for name, wanted in expected.items():
            actual = getattr(self, name)
            if actual != wanted:
                raise ProfileContractError(f"{name} 必须为 {wanted}，实际为 {actual}")


@dataclass(frozen=True, slots=True)
class CanonicalBlock:
    """逐字段序列化的参数块；身份覆盖 section、schema 与实际内容。"""

    section_id: str
    schema_version: int
    payload: Mapping[str, Any]
    content_sha256: str = field(init=False)
    content_crc32: int = field(init=False)
    content_size_bytes: int = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "section_id", _require_text("section_id", self.section_id))
        object.__setattr__(
            self,
            "schema_version",
            _require_positive_u32("schema_version", self.schema_version),
        )
        if not isinstance(self.payload, Mapping):
            raise ProfileContractError("payload 必须是映射")
        object.__setattr__(self, "payload", _freeze_canonical(self.payload))
        digest, crc32, size = _identity(self.canonical_bytes())
        object.__setattr__(self, "content_sha256", digest)
        object.__setattr__(self, "content_crc32", crc32)
        object.__setattr__(self, "content_size_bytes", size)

    def _content_manifest(self) -> Mapping[str, Any]:
        return {
            "section_id": self.section_id,
            "schema_version": self.schema_version,
            "payload": self.payload,
        }

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(self._content_manifest())

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            **self._content_manifest(),
            "content_sha256": self.content_sha256,
            "content_crc32": self.content_crc32,
            "content_size_bytes": self.content_size_bytes,
        }

    def verify_identity(self, sha256: str, crc32: int) -> None:
        if _require_sha256("expected_sha256", sha256) != self.content_sha256:
            raise ProfileContractError("参数块 canonical SHA-256 不匹配")
        if _require_u32("expected_crc32", crc32) != self.content_crc32:
            raise ProfileContractError("参数块 CRC32 不匹配")


@dataclass(frozen=True, slots=True)
class Abi12BaselineIdentity:
    """单阶段增量必须精确命中的 ABI12 基线与目标策略前像。"""

    profile_hash: str
    profile_version: int
    runtime_graph_sha256: str
    target_policy_sha256: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "profile_hash",
            _require_sha256("baseline.profile_hash", self.profile_hash),
        )
        object.__setattr__(
            self,
            "profile_version",
            _require_positive_u32("baseline.profile_version", self.profile_version),
        )
        object.__setattr__(
            self,
            "runtime_graph_sha256",
            _require_sha256(
                "baseline.runtime_graph_sha256", self.runtime_graph_sha256
            ),
        )
        object.__setattr__(
            self,
            "target_policy_sha256",
            _require_sha256(
                "baseline.target_policy_sha256", self.target_policy_sha256
            ),
        )

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            "profile_hash": self.profile_hash,
            "profile_version": self.profile_version,
            "runtime_graph_sha256": self.runtime_graph_sha256,
            "target_policy_sha256": self.target_policy_sha256,
        }


@dataclass(frozen=True, slots=True)
class StagePolicyStp1DeltaPackage:
    """只替换一个阶段 STP1 的不可发布、内容寻址增量包。"""

    versions: ContractVersions
    baseline: Abi12BaselineIdentity
    target_stage: StageId
    applied_profile_version: int
    replacement_stp1: CanonicalBlock
    public_c_sha256: str
    provenance_scope: ProfileProvenanceScope = ProfileProvenanceScope.SYNTHETIC
    release_policy: ProfileReleasePolicy = ProfileReleasePolicy.NEVER
    canonical_sha256: str = field(init=False)
    canonical_crc32: int = field(init=False)
    canonical_size_bytes: int = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.versions, ContractVersions):
            raise ProfileContractError("delta versions 必须是 ContractVersions")
        if not isinstance(self.baseline, Abi12BaselineIdentity):
            raise ProfileContractError("delta baseline 必须是 Abi12BaselineIdentity")
        try:
            object.__setattr__(self, "target_stage", StageId(self.target_stage))
        except ValueError as exc:
            raise ProfileContractError(f"delta target_stage 非法: {self.target_stage}") from exc
        applied_version = _require_positive_u32(
            "delta.applied_profile_version", self.applied_profile_version
        )
        if applied_version <= self.baseline.profile_version:
            raise ProfileContractError("delta applied_profile_version 必须高于基线版本")
        object.__setattr__(self, "applied_profile_version", applied_version)
        if not isinstance(self.replacement_stp1, CanonicalBlock):
            raise ProfileContractError("delta replacement_stp1 必须是 CanonicalBlock")
        if self.replacement_stp1.section_id != "STAGE_POLICY":
            raise ProfileContractError("delta 只接受 STAGE_POLICY 参数块")
        if self.replacement_stp1.schema_version != 1:
            raise ProfileContractError("delta STAGE_POLICY schema 必须为 1")
        object.__setattr__(
            self,
            "public_c_sha256",
            _require_sha256("delta.public_c_sha256", self.public_c_sha256),
        )
        try:
            object.__setattr__(
                self,
                "provenance_scope",
                ProfileProvenanceScope(self.provenance_scope),
            )
            object.__setattr__(
                self,
                "release_policy",
                ProfileReleasePolicy(self.release_policy),
            )
        except ValueError as exc:
            raise ProfileContractError(f"delta 来源或发布策略非法: {exc}") from exc
        if (
            self.provenance_scope is not ProfileProvenanceScope.SYNTHETIC
            or self.release_policy is not ProfileReleasePolicy.NEVER
        ):
            raise ProfileContractError(
                "STP1 delta 永久限定为 SYNTHETIC/NEVER，不得升级发布资格"
            )
        digest, crc32, size = _identity(self.canonical_bytes())
        object.__setattr__(self, "canonical_sha256", digest)
        object.__setattr__(self, "canonical_crc32", crc32)
        object.__setattr__(self, "canonical_size_bytes", size)

    def _package_manifest(self) -> Mapping[str, Any]:
        return {
            "package_kind": "STAGE_POLICY_STP1_DELTA",
            "package_schema_version": STAGE_POLICY_STP1_DELTA_PACKAGE_SCHEMA_VERSION,
            "versions": self.versions,
            "baseline": self.baseline.as_manifest(),
            "target_stage": self.target_stage,
            "applied_profile_version": self.applied_profile_version,
            "replacement_stp1": self.replacement_stp1.as_manifest(),
            "public_c_sha256": self.public_c_sha256,
            "provenance_scope": self.provenance_scope.value,
            "release_policy": self.release_policy.value,
        }

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(self._package_manifest())

    def as_manifest(self) -> Mapping[str, Any]:
        """公开输出完整包及其内容身份，供候选汇合和上位机安全序列化。"""

        self.assert_integrity()
        return {
            **self._package_manifest(),
            "canonical_sha256": self.canonical_sha256,
            "canonical_crc32": self.canonical_crc32,
            "canonical_size_bytes": self.canonical_size_bytes,
        }

    def assert_integrity(self) -> None:
        block_digest, block_crc32, block_size = _identity(
            self.replacement_stp1.canonical_bytes()
        )
        if (
            block_digest != self.replacement_stp1.content_sha256
            or block_crc32 != self.replacement_stp1.content_crc32
            or block_size != self.replacement_stp1.content_size_bytes
        ):
            raise ProfileContractError("delta STP1 canonical 身份已失效")
        digest, crc32, size = _identity(self.canonical_bytes())
        if (
            digest != self.canonical_sha256
            or crc32 != self.canonical_crc32
            or size != self.canonical_size_bytes
        ):
            raise ProfileContractError("StagePolicyStp1DeltaPackage 身份已失效")

    def verify_identity(self, sha256: str, crc32: int) -> None:
        self.assert_integrity()
        if _require_sha256("expected_delta_sha256", sha256) != self.canonical_sha256:
            raise ProfileContractError("delta canonical SHA-256 不匹配")
        if _require_u32("expected_delta_crc32", crc32) != self.canonical_crc32:
            raise ProfileContractError("delta canonical CRC32 不匹配")

    @property
    def release_blockers(self) -> tuple[str, ...]:
        """合成 STP1 delta 永久不可发布，后补证据也不能解除。"""

        return ("SYNTHETIC_PROVENANCE", "RELEASE_POLICY_NEVER")

    @property
    def release_eligible(self) -> bool:
        return False

    def assert_release_eligible(self) -> None:
        raise ReleaseEligibilityError(
            "STP1 delta 是合成训练中间产物，永久禁止直接发布"
        )


@dataclass(frozen=True, slots=True)
class StagePolicyIndependentGatesDeltaPackage:
    """只替换一个阶段STG2独立门的内容寻址诊断增量包。

    S0块携带S0到S1、S0到S2两条边界，S1块只携带S1到S2边界，
    S2块不携带后跳边界。该类型永久保持NEVER发布策略，只允许
    上位机生成Git可回滚候选并用同一批原始波形做推送后复回归。
    """

    versions: ContractVersions
    baseline: Abi12BaselineIdentity
    target_stage: StageId
    applied_profile_version: int
    replacement_independent_gates: CanonicalBlock
    public_c_sha256: str
    provenance_scope: ProfileProvenanceScope = ProfileProvenanceScope.SYNTHETIC
    release_policy: ProfileReleasePolicy = ProfileReleasePolicy.NEVER
    canonical_sha256: str = field(init=False)
    canonical_crc32: int = field(init=False)
    canonical_size_bytes: int = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.versions, ContractVersions):
            raise ProfileContractError("STG2 delta versions必须是ContractVersions")
        if not isinstance(self.baseline, Abi12BaselineIdentity):
            raise ProfileContractError("STG2 delta baseline必须是Abi12BaselineIdentity")
        try:
            object.__setattr__(self, "target_stage", StageId(self.target_stage))
        except ValueError as exc:
            raise ProfileContractError(
                f"STG2 delta target_stage非法: {self.target_stage}"
            ) from exc
        applied_version = _require_positive_u32(
            "STG2 delta.applied_profile_version", self.applied_profile_version
        )
        if applied_version <= self.baseline.profile_version:
            raise ProfileContractError("STG2 delta版本必须高于基线Profile版本")
        object.__setattr__(self, "applied_profile_version", applied_version)
        block = self.replacement_independent_gates
        if not isinstance(block, CanonicalBlock):
            raise ProfileContractError("STG2 delta替换内容必须是CanonicalBlock")
        if block.section_id != "STAGE_POLICY" or block.schema_version != 1:
            raise ProfileContractError("STG2 delta只接受STAGE_POLICY schema 1参数块")
        payload = block.payload
        expected_keys = {
            "stage_id", "max_retries", "allowed_actions_mask",
            "policy_id", "policy_version", "feature_schema_version",
            "frequency_gate_enabled",
            "s0_to_s1_height_gate_adc", "s0_to_s1_freq_gate_raw",
            "s0_to_s2_height_gate_adc", "s0_to_s2_freq_gate_raw",
            "s1_to_s2_height_gate_adc", "s1_to_s2_freq_gate_raw",
        }
        if set(payload) != expected_keys:
            raise ProfileContractError("STG2 delta字段集合不完整或含旧权重字段")
        if int(payload["stage_id"]) != int(self.target_stage):
            raise ProfileContractError("STG2 delta阶段与参数块stage_id不一致")
        if int(payload["policy_id"]) != 2 or int(payload["policy_version"]) != 1:
            raise ProfileContractError("STG2 delta必须使用独立门策略2/v1")
        if int(payload["feature_schema_version"]) != self.versions.feature_schema_version:
            raise ProfileContractError("STG2 delta Feature schema与版本链不一致")
        object.__setattr__(
            self, "public_c_sha256",
            _require_sha256("STG2 delta.public_c_sha256", self.public_c_sha256),
        )
        try:
            object.__setattr__(
                self, "provenance_scope", ProfileProvenanceScope(self.provenance_scope)
            )
            object.__setattr__(
                self, "release_policy", ProfileReleasePolicy(self.release_policy)
            )
        except ValueError as exc:
            raise ProfileContractError(f"STG2 delta来源或发布策略非法: {exc}") from exc
        if (self.provenance_scope is not ProfileProvenanceScope.SYNTHETIC
                or self.release_policy is not ProfileReleasePolicy.NEVER):
            raise ProfileContractError("STG2诊断delta永久限定为SYNTHETIC/NEVER")
        digest, crc32, size = _identity(self.canonical_bytes())
        object.__setattr__(self, "canonical_sha256", digest)
        object.__setattr__(self, "canonical_crc32", crc32)
        object.__setattr__(self, "canonical_size_bytes", size)

    def _package_manifest(self) -> Mapping[str, Any]:
        return {
            "package_kind": "STAGE_POLICY_INDEPENDENT_GATES_DELTA",
            "package_schema_version": (
                STAGE_POLICY_INDEPENDENT_GATES_DELTA_PACKAGE_SCHEMA_VERSION
            ),
            "versions": self.versions,
            "baseline": self.baseline.as_manifest(),
            "target_stage": self.target_stage,
            "applied_profile_version": self.applied_profile_version,
            "replacement_independent_gates": (
                self.replacement_independent_gates.as_manifest()
            ),
            "public_c_sha256": self.public_c_sha256,
            "provenance_scope": self.provenance_scope.value,
            "release_policy": self.release_policy.value,
        }

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(self._package_manifest())

    def as_manifest(self) -> Mapping[str, Any]:
        self.assert_integrity()
        return {
            **self._package_manifest(),
            "canonical_sha256": self.canonical_sha256,
            "canonical_crc32": self.canonical_crc32,
            "canonical_size_bytes": self.canonical_size_bytes,
        }

    def assert_integrity(self) -> None:
        block = self.replacement_independent_gates
        block_digest, block_crc32, block_size = _identity(block.canonical_bytes())
        if (block_digest != block.content_sha256
                or block_crc32 != block.content_crc32
                or block_size != block.content_size_bytes):
            raise ProfileContractError("STG2 delta参数块canonical身份已失效")
        digest, crc32, size = _identity(self.canonical_bytes())
        if (digest != self.canonical_sha256
                or crc32 != self.canonical_crc32
                or size != self.canonical_size_bytes):
            raise ProfileContractError("STG2 delta包身份已失效")

    @property
    def release_blockers(self) -> tuple[str, ...]:
        return ("SYNTHETIC_PROVENANCE", "RELEASE_POLICY_NEVER")

    @property
    def release_eligible(self) -> bool:
        return False

    def assert_release_eligible(self) -> None:
        raise ReleaseEligibilityError("STG2诊断delta永久禁止直接发布")


@dataclass(frozen=True, slots=True)
class StageProfileConfig:
    """一个阶段的硬件快照、策略特征轴和内容寻址参数块。"""

    stage_config: StageConfigRecord
    enabled_feature_mask: int
    parameter_blocks: tuple[CanonicalBlock, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.stage_config, StageConfigRecord):
            raise ProfileContractError("stage_config 必须是 StageConfigRecord")
        mask = _require_u32("enabled_feature_mask", self.enabled_feature_mask)
        if mask & ~KNOWN_FEATURE_MASK:
            raise ProfileContractError("enabled_feature_mask 含未知特征位")
        object.__setattr__(self, "enabled_feature_mask", mask)
        blocks = tuple(self.parameter_blocks)
        if any(not isinstance(block, CanonicalBlock) for block in blocks):
            raise ProfileContractError("parameter_blocks 只能包含 CanonicalBlock")
        blocks = tuple(sorted(blocks, key=lambda block: (block.section_id, block.schema_version)))
        if len({block.section_id for block in blocks}) != len(blocks):
            raise ProfileContractError("同一阶段不得出现重复参数 section")
        object.__setattr__(self, "parameter_blocks", blocks)
        runtime_blocks = tuple(
            block for block in blocks if block.section_id == "STAGE_RUNTIME"
        )
        if len(runtime_blocks) != 1 or runtime_blocks[0].schema_version != 1:
            raise ProfileContractError(
                "Profile 10 每段必须且只能包含一个 STAGE_RUNTIME V1"
            )
        expected_hash = stage_config_canonical_sha256(
            self.stage_config, runtime_blocks[0].payload
        )
        if self.stage_config.stage_config_hash != expected_hash:
            raise ProfileContractError(
                "stage_config_hash 与 Profile 10 完整配置前映像不一致"
            )

    @property
    def stage_id(self) -> StageId:
        return self.stage_config.stage_id

    @property
    def frequency_axis_enabled(self) -> bool:
        return bool(self.enabled_feature_mask & FEATURE_FREQUENCY_POSITION)

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            "stage_config": self.stage_config,
            "enabled_feature_mask": self.enabled_feature_mask,
            "parameter_blocks": tuple(
                block.as_manifest() for block in self.parameter_blocks
            ),
        }


@dataclass(frozen=True, slots=True)
class ModelRoute:
    """模型请求只由产品、阶段、信号类别和 Feature schema 组成。"""

    product_mode: ProductMode
    stage_id: StageId
    signal_class: SignalClass
    feature_schema_version: int = TOF_RANGING_FEATURE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "product_mode", ProductMode(self.product_mode))
            object.__setattr__(self, "stage_id", StageId(self.stage_id))
            object.__setattr__(self, "signal_class", SignalClass(self.signal_class))
        except ValueError as exc:
            raise ProfileContractError(f"非法模型路由枚举: {exc}") from exc
        if self.signal_class is SignalClass.SATURATED_UNCALCULABLE:
            raise ProfileContractError("饱和不可算只能形成未覆盖事实，不得注册距离模型")
        if self.feature_schema_version != TOF_RANGING_FEATURE_SCHEMA_VERSION:
            raise ProfileContractError(
                f"模型路由 Feature schema 必须为 {TOF_RANGING_FEATURE_SCHEMA_VERSION}"
            )

    def sort_key(self) -> tuple[int, int, int, int]:
        return (
            int(self.product_mode),
            int(self.stage_id),
            int(self.signal_class),
            self.feature_schema_version,
        )


@dataclass(frozen=True, slots=True)
class ModelBinding:
    """唯一请求路由命中的完整模型身份与参数内容。"""

    route: ModelRoute
    model_id: int
    model_version: int
    required_input_mask: int
    capability_mask: int
    parameters: CanonicalBlock

    def __post_init__(self) -> None:
        if not isinstance(self.route, ModelRoute):
            raise ProfileContractError("route 必须是 ModelRoute")
        object.__setattr__(self, "model_id", _require_positive_u32("model_id", self.model_id))
        object.__setattr__(
            self,
            "model_version",
            _require_positive_u32("model_version", self.model_version),
        )
        object.__setattr__(
            self,
            "required_input_mask",
            _require_u32("required_input_mask", self.required_input_mask),
        )
        object.__setattr__(
            self,
            "capability_mask",
            _require_u32("capability_mask", self.capability_mask),
        )
        if not isinstance(self.parameters, CanonicalBlock):
            raise ProfileContractError("parameters 必须是 CanonicalBlock")

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            "route": self.route,
            "model_id": self.model_id,
            "model_version": self.model_version,
            "required_input_mask": self.required_input_mask,
            "capability_mask": self.capability_mask,
            "parameters": self.parameters.as_manifest(),
        }


@dataclass(frozen=True, slots=True)
class ProfileContent:
    """可送入同源公共 C 的结构化 Profile 内容及其唯一身份。"""

    versions: ContractVersions
    profile_version: int
    product_mode: ProductMode
    capability_mask: int
    stage_configs: tuple[StageProfileConfig, ...]
    models: tuple[ModelBinding, ...]
    global_blocks: tuple[CanonicalBlock, ...] = ()
    provenance_scope: ProfileProvenanceScope = ProfileProvenanceScope.REAL
    release_policy: ProfileReleasePolicy = ProfileReleasePolicy.EVIDENCE_GATED
    content_sha256: str = field(init=False)
    content_crc32: int = field(init=False)
    content_size_bytes: int = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.versions, ContractVersions):
            raise ProfileContractError("versions 必须是 ContractVersions")
        object.__setattr__(
            self,
            "profile_version",
            _require_positive_u32("profile_version", self.profile_version),
        )
        try:
            object.__setattr__(self, "product_mode", ProductMode(self.product_mode))
        except ValueError as exc:
            raise ProfileContractError(f"非法 product_mode: {self.product_mode}") from exc
        try:
            object.__setattr__(
                self,
                "provenance_scope",
                ProfileProvenanceScope(self.provenance_scope),
            )
            object.__setattr__(
                self,
                "release_policy",
                ProfileReleasePolicy(self.release_policy),
            )
        except ValueError as exc:
            raise ProfileContractError(f"非法 Profile 来源或发布策略: {exc}") from exc
        if (
            self.provenance_scope is ProfileProvenanceScope.SYNTHETIC
            and self.release_policy is not ProfileReleasePolicy.NEVER
        ):
            raise ProfileContractError(
                "SYNTHETIC Profile 的 release_policy 必须为 NEVER"
            )
        object.__setattr__(
            self,
            "capability_mask",
            _require_u32("capability_mask", self.capability_mask),
        )

        stages = tuple(self.stage_configs)
        if any(not isinstance(stage, StageProfileConfig) for stage in stages):
            raise ProfileContractError("stage_configs 只能包含 StageProfileConfig")
        expected_stages = (StageId.S0, StageId.S1, StageId.S2)
        if len(stages) != 3 or tuple(stage.stage_id for stage in stages) != expected_stages:
            raise ProfileContractError("stage_configs 必须严格按 S0、S1、S2 提供且各一份")
        for stage in stages:
            if stage.stage_config.profile_version != self.profile_version:
                raise ProfileContractError(
                    "StageConfig profile_version 必须与外层 ProfileContent 一致"
                )
        self._validate_product_axes(stages)
        object.__setattr__(self, "stage_configs", stages)

        models = tuple(self.models)
        if any(not isinstance(model, ModelBinding) for model in models):
            raise ProfileContractError("models 只能包含 ModelBinding")
        models = tuple(sorted(models, key=lambda model: model.route.sort_key()))
        routes: set[ModelRoute] = set()
        for model in models:
            if model.route.product_mode is not self.product_mode:
                raise ProfileContractError("模型 product_mode 与 Profile 不一致")
            if model.route.feature_schema_version != self.versions.feature_schema_version:
                raise ProfileContractError("模型 Feature schema 与 Profile 版本链不一致")
            if model.route in routes:
                raise ProfileContractError("同一四维请求路由不得注册多个模型")
            routes.add(model.route)
        object.__setattr__(self, "models", models)

        blocks = tuple(self.global_blocks)
        if any(not isinstance(block, CanonicalBlock) for block in blocks):
            raise ProfileContractError("global_blocks 只能包含 CanonicalBlock")
        blocks = tuple(sorted(blocks, key=lambda block: (block.section_id, block.schema_version)))
        if len({block.section_id for block in blocks}) != len(blocks):
            raise ProfileContractError("Profile 不得出现重复全局参数 section")
        if any(
            block.section_id == _PROFILE_ORIGIN_POLICY_SECTION_ID for block in blocks
        ):
            raise ProfileContractError(
                "Profile 来源与发布策略保留 section 只能由契约生成"
            )
        object.__setattr__(self, "global_blocks", blocks)

        digest, crc32, size = _identity(self.canonical_bytes())
        object.__setattr__(self, "content_sha256", digest)
        object.__setattr__(self, "content_crc32", crc32)
        object.__setattr__(self, "content_size_bytes", size)

    def _validate_product_axes(self, stages: tuple[StageProfileConfig, ...]) -> None:
        for stage in stages:
            config = stage.stage_config
            tuning_mode = config.tuning_mode.upper()
            frequency_values = (
                config.frequency_low_hz,
                config.frequency_high_hz,
                config.frequency_set_hz,
                config.frequency_set_control_code,
            )
            if self.product_mode is ProductMode.VOLTAGE_TUNED:
                if tuning_mode != "VOLTAGE":
                    raise ProfileContractError("调压 Profile 的三段 tuning_mode 必须为 VOLTAGE")
                if any(value is not None for value in frequency_values):
                    raise ProfileContractError(
                        "调压 Profile 必须用 None 关闭配置频率轴，不能用数值零伪装"
                    )
                if stage.frequency_axis_enabled:
                    raise ProfileContractError("调压 Profile 必须清除频率策略特征位")
            else:
                if tuning_mode != "FREQUENCY":
                    raise ProfileContractError("调频 Profile 的三段 tuning_mode 必须为 FREQUENCY")
                low, high, selected, _ = frequency_values
                if low is None or high is None or selected is None:
                    raise ProfileContractError(
                        "调频 Profile 必须显式提供频率下限、上限和设置值"
                    )
                if high <= low or not low <= selected <= high:
                    raise ProfileContractError(
                        "调频范围必须满足 low < high 且设置值位于范围内"
                    )

    def _canonical_global_blocks(self) -> tuple[Mapping[str, Any], ...]:
        """在既有扩展槽编码非默认身份，保持真实默认 Profile 的旧 canonical 兼容。"""

        blocks = self.global_blocks
        if (
            self.provenance_scope is not ProfileProvenanceScope.REAL
            or self.release_policy is not ProfileReleasePolicy.EVIDENCE_GATED
        ):
            blocks = (
                *blocks,
                CanonicalBlock(
                    section_id=_PROFILE_ORIGIN_POLICY_SECTION_ID,
                    schema_version=1,
                    payload={
                        "provenance_scope": self.provenance_scope.value,
                        "release_policy": self.release_policy.value,
                    },
                ),
            )
        return tuple(
            block.as_manifest()
            for block in sorted(
                blocks,
                key=lambda block: (block.section_id, block.schema_version),
            )
        )

    def _content_manifest(self) -> Mapping[str, Any]:
        return {
            "versions": self.versions,
            "profile_version": self.profile_version,
            "product_mode": self.product_mode,
            "capability_mask": self.capability_mask,
            "stage_configs": tuple(stage.as_manifest() for stage in self.stage_configs),
            "models": tuple(model.as_manifest() for model in self.models),
            "global_blocks": self._canonical_global_blocks(),
        }

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(self._content_manifest())

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            **self._content_manifest(),
            "content_sha256": self.content_sha256,
            "content_crc32": self.content_crc32,
            "content_size_bytes": self.content_size_bytes,
        }

    def verify_identity(self, sha256: str, crc32: int) -> None:
        if _require_sha256("expected_profile_sha256", sha256) != self.content_sha256:
            raise ProfileContractError("Profile canonical SHA-256 不匹配")
        if _require_u32("expected_profile_crc32", crc32) != self.content_crc32:
            raise ProfileContractError("Profile CRC32 不匹配")

    def assert_integrity(self) -> None:
        """递归重算内容身份，拒绝被绕过 frozen 保护后的篡改对象。"""

        for stage in self.stage_configs:
            for block in stage.parameter_blocks:
                digest, crc32, size = _identity(block.canonical_bytes())
                if (
                    digest != block.content_sha256
                    or crc32 != block.content_crc32
                    or size != block.content_size_bytes
                ):
                    raise ProfileContractError("阶段参数块 canonical 身份已失效")
        for model in self.models:
            block = model.parameters
            digest, crc32, size = _identity(block.canonical_bytes())
            if (
                digest != block.content_sha256
                or crc32 != block.content_crc32
                or size != block.content_size_bytes
            ):
                raise ProfileContractError("模型参数块 canonical 身份已失效")
        for block in self.global_blocks:
            digest, crc32, size = _identity(block.canonical_bytes())
            if (
                digest != block.content_sha256
                or crc32 != block.content_crc32
                or size != block.content_size_bytes
            ):
                raise ProfileContractError("全局参数块 canonical 身份已失效")
        digest, crc32, size = _identity(self.canonical_bytes())
        if (
            digest != self.content_sha256
            or crc32 != self.content_crc32
            or size != self.content_size_bytes
        ):
            raise ProfileContractError("ProfileContent canonical 身份已失效")

    def model_for(self, route: ModelRoute) -> ModelBinding | None:
        if not isinstance(route, ModelRoute):
            raise ProfileContractError("route 必须是 ModelRoute")
        matches = tuple(model for model in self.models if model.route == route)
        if len(matches) > 1:
            raise ProfileContractError("Profile 内部出现重复模型路由")
        return matches[0] if matches else None


@dataclass(frozen=True, slots=True)
class EvidenceIdentity:
    """训练或独立验证制品的身份；不在此结构中保存或推断性能值。"""

    role: EvidenceRole
    scope: EvidenceScope
    status: GateStatus
    evidence_id: str
    subject_profile_sha256: str
    dataset_manifest_sha256: str
    admission_report_sha256: str
    run_manifest_sha256: str
    result_sha256: str
    public_c_sha256: str
    versions: ContractVersions
    experiment_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "role", EvidenceRole(self.role))
            object.__setattr__(self, "scope", EvidenceScope(self.scope))
            object.__setattr__(self, "status", GateStatus(self.status))
        except ValueError as exc:
            raise ProfileContractError(f"非法证据枚举: {exc}") from exc
        expected_scope = {
            EvidenceRole.TRAINING: EvidenceScope.T1,
            EvidenceRole.VALIDATION: EvidenceScope.V1,
        }[self.role]
        if self.scope is not expected_scope:
            raise ProfileContractError(
                f"{self.role.value} 证据必须使用 {expected_scope.value} 身份"
            )
        object.__setattr__(self, "evidence_id", _require_text("evidence_id", self.evidence_id))
        for name in (
            "subject_profile_sha256",
            "dataset_manifest_sha256",
            "admission_report_sha256",
            "run_manifest_sha256",
            "result_sha256",
            "public_c_sha256",
        ):
            object.__setattr__(self, name, _require_sha256(name, getattr(self, name)))
        if not isinstance(self.versions, ContractVersions):
            raise ProfileContractError("证据 versions 必须是 ContractVersions")
        experiment_ids = tuple(
            sorted({_require_text("experiment_id", item) for item in self.experiment_ids})
        )
        if not experiment_ids:
            raise ProfileContractError("证据必须绑定至少一个 experiment_id")
        object.__setattr__(self, "experiment_ids", experiment_ids)

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            "role": self.role,
            "scope": self.scope,
            "status": self.status,
            "evidence_id": self.evidence_id,
            "subject_profile_sha256": self.subject_profile_sha256,
            "dataset_manifest_sha256": self.dataset_manifest_sha256,
            "admission_report_sha256": self.admission_report_sha256,
            "run_manifest_sha256": self.run_manifest_sha256,
            "result_sha256": self.result_sha256,
            "public_c_sha256": self.public_c_sha256,
            "versions": self.versions,
            "experiment_ids": self.experiment_ids,
        }


@dataclass(frozen=True, slots=True)
class DatasetSeparationEvidence:
    """T1 与 V1 清单的零交叠证明身份。"""

    status: GateStatus
    training_manifest_sha256: str
    validation_manifest_sha256: str
    disjointness_report_sha256: str
    overlap_count: int

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "status", GateStatus(self.status))
        except ValueError as exc:
            raise ProfileContractError(f"非法隔离证据状态: {self.status}") from exc
        for name in (
            "training_manifest_sha256",
            "validation_manifest_sha256",
            "disjointness_report_sha256",
        ):
            object.__setattr__(self, name, _require_sha256(name, getattr(self, name)))
        object.__setattr__(
            self,
            "overlap_count",
            _require_u32("overlap_count", self.overlap_count),
        )

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            "status": self.status,
            "training_manifest_sha256": self.training_manifest_sha256,
            "validation_manifest_sha256": self.validation_manifest_sha256,
            "disjointness_report_sha256": self.disjointness_report_sha256,
            "overlap_count": self.overlap_count,
        }


@dataclass(frozen=True, slots=True)
class GateEvidence:
    """一个 G0..G8 门的状态和不可变证据制品身份。"""

    gate: ReleaseGate
    status: GateStatus
    scope: GateEvidenceScope
    evidence_sha256: str
    subject_profile_sha256: str
    public_c_sha256: str
    versions: ContractVersions

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "gate", ReleaseGate(self.gate))
            object.__setattr__(self, "status", GateStatus(self.status))
            object.__setattr__(self, "scope", GateEvidenceScope(self.scope))
        except ValueError as exc:
            raise ProfileContractError(f"非法门禁枚举: {exc}") from exc
        for name in ("evidence_sha256", "subject_profile_sha256", "public_c_sha256"):
            object.__setattr__(self, name, _require_sha256(name, getattr(self, name)))
        if not isinstance(self.versions, ContractVersions):
            raise ProfileContractError("门禁 versions 必须是 ContractVersions")

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            "gate": self.gate,
            "status": self.status,
            "scope": self.scope,
            "evidence_sha256": self.evidence_sha256,
            "subject_profile_sha256": self.subject_profile_sha256,
            "public_c_sha256": self.public_c_sha256,
            "versions": self.versions,
        }


@dataclass(frozen=True, slots=True)
class ProfilePackage:
    """Profile 内容、证据和发布门的最终不可变宿主包。"""

    profile: ProfileContent
    public_c_sha256: str
    training_evidence: EvidenceIdentity | None = None
    validation_evidence: EvidenceIdentity | None = None
    separation_evidence: DatasetSeparationEvidence | None = None
    gates: tuple[GateEvidence, ...] = ()
    rollback_profile_sha256: str | None = None
    canonical_sha256: str = field(init=False)
    canonical_crc32: int = field(init=False)
    canonical_size_bytes: int = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.profile, ProfileContent):
            raise ProfileContractError("profile 必须是 ProfileContent")
        object.__setattr__(
            self,
            "public_c_sha256",
            _require_sha256("public_c_sha256", self.public_c_sha256),
        )
        if self.rollback_profile_sha256 is not None:
            object.__setattr__(
                self,
                "rollback_profile_sha256",
                _require_sha256("rollback_profile_sha256", self.rollback_profile_sha256),
            )

        self._validate_evidence(self.training_evidence, EvidenceRole.TRAINING)
        self._validate_evidence(self.validation_evidence, EvidenceRole.VALIDATION)
        if self.separation_evidence is not None:
            if not isinstance(self.separation_evidence, DatasetSeparationEvidence):
                raise ProfileContractError("separation_evidence 类型错误")
            if self.training_evidence is None or self.validation_evidence is None:
                raise ProfileContractError("隔离证据必须同时绑定训练和验证证据")
            if (
                self.separation_evidence.training_manifest_sha256
                != self.training_evidence.dataset_manifest_sha256
                or self.separation_evidence.validation_manifest_sha256
                != self.validation_evidence.dataset_manifest_sha256
            ):
                raise ProfileContractError("隔离证据引用的数据清单与 T1/V1 身份不一致")

        gates = tuple(self.gates)
        if any(not isinstance(gate, GateEvidence) for gate in gates):
            raise ProfileContractError("gates 只能包含 GateEvidence")
        gates = tuple(sorted(gates, key=lambda gate: gate.gate.value))
        if len({gate.gate for gate in gates}) != len(gates):
            raise ProfileContractError("同一发布门不得提供多份相互竞争的状态")
        for gate in gates:
            if gate.subject_profile_sha256 != self.profile.content_sha256:
                raise ProfileContractError(f"{gate.gate.value} 未绑定当前 Profile 内容身份")
            if gate.public_c_sha256 != self.public_c_sha256:
                raise ProfileContractError(f"{gate.gate.value} 未绑定当前公共 C 身份")
            if gate.versions != self.profile.versions:
                raise ProfileContractError(f"{gate.gate.value} 版本链与当前 Profile 不一致")
        object.__setattr__(self, "gates", gates)

        digest, crc32, size = _identity(self.canonical_bytes())
        object.__setattr__(self, "canonical_sha256", digest)
        object.__setattr__(self, "canonical_crc32", crc32)
        object.__setattr__(self, "canonical_size_bytes", size)

    def _validate_evidence(
        self,
        evidence: EvidenceIdentity | None,
        expected_role: EvidenceRole,
    ) -> None:
        if evidence is None:
            return
        if not isinstance(evidence, EvidenceIdentity) or evidence.role is not expected_role:
            raise ProfileContractError(f"{expected_role.value} evidence 类型或角色错误")
        if evidence.subject_profile_sha256 != self.profile.content_sha256:
            raise ProfileContractError(f"{expected_role.value} evidence 未绑定当前 Profile")
        if evidence.public_c_sha256 != self.public_c_sha256:
            raise ProfileContractError(f"{expected_role.value} evidence 未绑定当前公共 C")
        if evidence.versions != self.profile.versions:
            raise ProfileContractError(f"{expected_role.value} evidence 版本链不一致")

    def _package_manifest(self) -> Mapping[str, Any]:
        return {
            "profile": self.profile.as_manifest(),
            "public_c_sha256": self.public_c_sha256,
            "training_evidence": (
                None
                if self.training_evidence is None
                else self.training_evidence.as_manifest()
            ),
            "validation_evidence": (
                None
                if self.validation_evidence is None
                else self.validation_evidence.as_manifest()
            ),
            "separation_evidence": (
                None
                if self.separation_evidence is None
                else self.separation_evidence.as_manifest()
            ),
            "gates": tuple(gate.as_manifest() for gate in self.gates),
            "rollback_profile_sha256": self.rollback_profile_sha256,
        }

    def canonical_bytes(self) -> bytes:
        return _canonical_bytes(self._package_manifest())

    def as_manifest(self) -> Mapping[str, Any]:
        """返回公开、可复验的包清单，同时保留内容寻址身份。"""

        return {
            **self._package_manifest(),
            "canonical_sha256": self.canonical_sha256,
            "canonical_crc32": self.canonical_crc32,
            "canonical_size_bytes": self.canonical_size_bytes,
        }

    @property
    def profile_hash(self) -> str:
        """供 FrameEnvelope/Profile 快照绑定的运行内容 SHA-256。"""

        return self.profile.content_sha256

    @property
    def profile_crc32(self) -> int:
        return self.profile.content_crc32

    @property
    def profile_version(self) -> int:
        """候选运行时 Profile 版本；与包证据身份分开。"""

        return self.profile.profile_version

    @property
    def provenance_scope(self) -> ProfileProvenanceScope:
        """只读透传 Profile 的永久来源身份。"""

        return self.profile.provenance_scope

    @property
    def release_policy(self) -> ProfileReleasePolicy:
        """只读透传 Profile 的发布上限，换包不能覆盖。"""

        return self.profile.release_policy

    def assert_integrity(self) -> None:
        """重新计算 Profile 与整个包身份，供候选运行时绑定前复验。"""

        self.profile.assert_integrity()
        digest, crc32, size = _identity(self.canonical_bytes())
        if (
            digest != self.canonical_sha256
            or crc32 != self.canonical_crc32
            or size != self.canonical_size_bytes
        ):
            raise ProfileContractError("ProfilePackage canonical 身份已失效")

    @property
    def release_blockers(self) -> tuple[str, ...]:
        blockers: list[str] = []
        training = self.training_evidence
        validation = self.validation_evidence
        separation = self.separation_evidence

        if self.provenance_scope is ProfileProvenanceScope.SYNTHETIC:
            blockers.append("PROVENANCE_SCOPE_SYNTHETIC")
        if self.release_policy is ProfileReleasePolicy.NEVER:
            blockers.append("RELEASE_POLICY_NEVER")

        if training is None:
            blockers.append("TRAINING_EVIDENCE_MISSING")
        elif training.status is not GateStatus.PASS:
            blockers.append(f"TRAINING_EVIDENCE_{training.status.value}")
        if validation is None:
            blockers.append("VALIDATION_EVIDENCE_MISSING")
        elif validation.status is not GateStatus.PASS:
            blockers.append(f"VALIDATION_EVIDENCE_{validation.status.value}")

        if training is not None and validation is not None:
            if training.dataset_manifest_sha256 == validation.dataset_manifest_sha256:
                blockers.append("TRAIN_VALIDATION_MANIFEST_REUSED")
            if set(training.experiment_ids) & set(validation.experiment_ids):
                blockers.append("TRAIN_VALIDATION_EXPERIMENT_OVERLAP")
        if separation is None:
            blockers.append("DATASET_SEPARATION_EVIDENCE_MISSING")
        else:
            if separation.status is not GateStatus.PASS:
                blockers.append(f"DATASET_SEPARATION_{separation.status.value}")
            if separation.overlap_count != 0:
                blockers.append("DATASET_SEPARATION_OVERLAP")

        if self.rollback_profile_sha256 is None:
            blockers.append("ROLLBACK_PROFILE_MISSING")
        elif self.rollback_profile_sha256 == self.profile.content_sha256:
            blockers.append("ROLLBACK_PROFILE_EQUALS_CANDIDATE")

        gate_map = {gate.gate: gate for gate in self.gates}
        for required_gate, required_scope in REQUIRED_GATE_SCOPES.items():
            gate = gate_map.get(required_gate)
            if gate is None:
                blockers.append(f"{required_gate.value}_MISSING")
                continue
            if gate.status is not GateStatus.PASS:
                blockers.append(f"{required_gate.value}_{gate.status.value}")
            if gate.scope is not required_scope:
                blockers.append(f"{required_gate.value}_SCOPE_{gate.scope.value}")
        return tuple(blockers)

    @property
    def release_eligible(self) -> bool:
        """同时满足永久策略和证据硬门；不自行伪造任何性能结论。"""

        return not self.release_blockers

    def assert_release_eligible(self) -> None:
        blockers = self.release_blockers
        if blockers:
            raise ReleaseEligibilityError(
                "ProfilePackage 发布硬门未通过: " + ", ".join(blockers)
            )

    def verify_identity(self, sha256: str, crc32: int) -> None:
        if _require_sha256("expected_package_sha256", sha256) != self.canonical_sha256:
            raise ProfileContractError("ProfilePackage canonical SHA-256 不匹配")
        if _require_u32("expected_package_crc32", crc32) != self.canonical_crc32:
            raise ProfileContractError("ProfilePackage CRC32 不匹配")


__all__ = [
    "PROFILE_PACKAGE_SCHEMA_VERSION",
    "STAGE_POLICY_STP1_DELTA_PACKAGE_SCHEMA_VERSION",
    "STAGE_POLICY_INDEPENDENT_GATES_DELTA_PACKAGE_SCHEMA_VERSION",
    "FEATURE_STRENGTH",
    "FEATURE_SNR",
    "FEATURE_WIDTH_ENERGY",
    "FEATURE_FREQUENCY_POSITION",
    "FEATURE_STABILITY",
    "KNOWN_FEATURE_MASK",
    "ProfileContractError",
    "ReleaseEligibilityError",
    "ProductMode",
    "SignalClass",
    "EvidenceRole",
    "EvidenceScope",
    "GateStatus",
    "GateEvidenceScope",
    "ProfileProvenanceScope",
    "ProfileReleasePolicy",
    "ReleaseGate",
    "REQUIRED_GATE_SCOPES",
    "ContractVersions",
    "CanonicalBlock",
    "Abi12BaselineIdentity",
    "StagePolicyStp1DeltaPackage",
    "StagePolicyIndependentGatesDeltaPackage",
    "StageProfileConfig",
    "ModelRoute",
    "ModelBinding",
    "ProfileContent",
    "EvidenceIdentity",
    "DatasetSeparationEvidence",
    "GateEvidence",
    "ProfilePackage",
]
