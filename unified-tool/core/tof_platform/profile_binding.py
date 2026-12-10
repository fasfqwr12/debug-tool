"""ProfilePackage 到 ABI 12 候选 Profile 的受信任绑定。

当前纵向切片只物化 STAGE_POLICY/LINEAR_V1 参数。未修改的波形、判真、
累加、拟合和模型载荷继续借用已准入的采集基线 Profile，并由绑定对象固定其
生命周期。这样既不改写原始 FrameEnvelope 身份，也不会让调用方用自填 hash
的裸 ctypes Profile 冒充候选包。
"""

from __future__ import annotations

import ctypes
import hashlib
import zlib
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from . import abi12
from .profile_contract import (
    ProfileContractError,
    ProfilePackage,
    ProductMode,
    StagePolicyStp1DeltaPackage,
)


STAGE_POLICY_SECTION_ID = "STAGE_POLICY"
BASE_PROFILE_SECTION_ID = "ABI12_BASE_PROFILE"
BASE_PROFILE_MATERIALIZATION_KIND = "STAGE_POLICY_LINEAR_V1_DELTA"
STAGE_POLICY_PARAMETER_SECTION_ID = 0x53545031
STAGE_POLICY_PARAMETER_SCHEMA_VERSION = 1
STAGE_POLICY_ID_LINEAR_V1 = 1
STAGE_POLICY_VERSION_LINEAR_V1 = 1

_BINDING_PROOF = object()
_CANDIDATE_BINDING_PROOF = object()
_POLICY_FIELDS = (
    "stage_id",
    "max_retries",
    "allowed_actions_mask",
    "policy_id",
    "policy_version",
    "feature_schema_version",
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
)
_DELTA_STP1_FIELDS = (
    "policy_id",
    "policy_version",
    "feature_schema_version",
    "stage_id",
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
)


class ProfileBindingError(ValueError):
    """候选包、采集基线或 ABI Profile 无法形成可信绑定。"""


def _normalize_sha256(name: str, value: Any) -> str:
    """把运行身份统一为大写 SHA-256，拒绝空值和非十六进制文本。"""

    if not isinstance(value, str):
        raise ProfileBindingError(f"{name} 必须是 SHA-256 文本")
    normalized = value.strip().upper()
    if (
        len(normalized) != 64
        or set(normalized) == {"0"}
        or any(char not in "0123456789ABCDEF" for char in normalized)
    ):
        raise ProfileBindingError(f"{name} 必须是非零 64 位十六进制 SHA-256")
    return normalized


def _checked_int(name: str, value: Any, minimum: int, maximum: int) -> int:
    """在写入 ctypes 前拒绝 bool、浮点和静默截断。"""

    if isinstance(value, bool) or not isinstance(value, int):
        raise ProfileBindingError(f"{name} 必须是整数")
    if value < minimum or value > maximum:
        raise ProfileBindingError(f"{name} 超出允许范围 {minimum}..{maximum}")
    return value


def _payload_crc32(value: ctypes.Structure) -> int:
    """按公共 C 的无指针 STP1 载荷字节计算 IEEE CRC32。"""

    raw = ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))
    return zlib.crc32(raw) & 0xFFFFFFFF


def _copy_profile(value: abi12.TofRangingProfile) -> abi12.TofRangingProfile:
    """复制 Profile 外层和值字段；未替换的载荷指针由绑定 keepalive 保活。"""

    return abi12.TofRangingProfile.from_buffer_copy(
        ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))
    )


def _structure_bytes(value: ctypes.Structure) -> bytes:
    return ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))


def _parameter_blocks(
    profile: abi12.TofRangingProfile,
) -> tuple[tuple[str, abi12.TofParameterBlock], ...]:
    """按 ABI12 固定布局枚举全部 29 个内容寻址参数块。"""

    rows: list[tuple[str, abi12.TofParameterBlock]] = []
    for stage in range(3):
        rows.append(
            (f"stage_policies[{stage}]", profile.stage_policies[stage].parameters)
        )
    rows.append(("wave_params", profile.wave_params.parameters))
    for name in (
        "signal_params",
        "accum_params",
        "refine_params",
        "environment_params",
    ):
        values = getattr(profile, name)
        for stage in range(3):
            rows.append((f"{name}[{stage}]", values[stage].parameters))
    for index in range(len(profile.model_registry.items)):
        rows.append(
            (
                f"model_registry.items[{index}]",
                profile.model_registry.items[index].parameters,
            )
        )
    rows.append(("compensation_params", profile.compensation_params.parameters))
    return tuple(rows)


def _parameter_payload_bytes(path: str, block: abi12.TofParameterBlock) -> bytes:
    size = int(block.payload_size)
    if size == 0:
        return b""
    if not block.payload:
        raise ProfileBindingError(f"PARAMETER_PAYLOAD_POINTER_MISSING: {path}")
    return ctypes.string_at(block.payload, size)


def _parameter_block_snapshots(
    profile: abi12.TofRangingProfile,
) -> tuple[tuple[str, bytes, int, bytes], ...]:
    return tuple(
        (
            path,
            _structure_bytes(block),
            int(block.payload or 0),
            _parameter_payload_bytes(path, block),
        )
        for path, block in _parameter_blocks(profile)
    )


def _update_framed_hash(digest: Any, label: str, raw: bytes) -> None:
    encoded = label.encode("utf-8")
    digest.update(len(encoded).to_bytes(4, "little"))
    digest.update(encoded)
    digest.update(len(raw).to_bytes(8, "little"))
    digest.update(raw)


def runtime_profile_graph_sha256(profile: abi12.TofRangingProfile) -> str:
    """计算清零自身份和载荷地址、但覆盖全部实际载荷的运行图 SHA。"""

    if not isinstance(profile, abi12.TofRangingProfile):
        raise ProfileBindingError("runtime graph 只接受 TofRangingProfile")
    payloads = tuple(
        (path, _parameter_payload_bytes(path, block))
        for path, block in _parameter_blocks(profile)
    )
    normalized = _copy_profile(profile)
    normalized.profile_hash[:] = bytes(32)
    for _, block in _parameter_blocks(normalized):
        block.payload = None
    digest = hashlib.sha256()
    _update_framed_hash(digest, "TofRangingProfile", _structure_bytes(normalized))
    for path, raw in payloads:
        _update_framed_hash(digest, path, raw)
    return digest.hexdigest().upper()


def stage_policy_runtime_sha256(
    profile: abi12.TofRangingProfile,
    target_stage: Any,
) -> str:
    """计算一个目标策略外壳、去地址块头和旧 STP1 载荷的前像。"""

    if not isinstance(profile, abi12.TofRangingProfile):
        raise ProfileBindingError("target policy preimage 只接受 TofRangingProfile")
    stage = _checked_int("target_stage", int(target_stage), 0, 2)
    source = profile.stage_policies[stage]
    raw_payload = _parameter_payload_bytes(
        f"stage_policies[{stage}]", source.parameters
    )
    normalized = abi12.TofStagePolicy.from_buffer_copy(_structure_bytes(source))
    normalized.parameters.payload = None
    digest = hashlib.sha256()
    _update_framed_hash(
        digest, f"stage_policies[{stage}]", _structure_bytes(normalized)
    )
    _update_framed_hash(digest, "STP1.payload", raw_payload)
    return digest.hexdigest().upper()


def _allowed_delta_outer_offsets(target_stage: int) -> frozenset[int]:
    profile_type = abi12.TofRangingProfile
    config_type = abi12.TofStageConfigSnapshot
    policy_type = abi12.TofStagePolicy
    block_type = abi12.TofParameterBlock

    def region(offset: int, size: int) -> set[int]:
        return set(range(offset, offset + size))

    allowed = region(profile_type.profile_version.offset, ctypes.sizeof(ctypes.c_uint32))
    allowed |= region(profile_type.profile_hash.offset, 32)
    for stage in range(3):
        allowed |= region(
            profile_type.stage_configs.offset
            + stage * ctypes.sizeof(config_type)
            + config_type.profile_version.offset,
            ctypes.sizeof(ctypes.c_uint32),
        )
    block_base = (
        profile_type.stage_policies.offset
        + target_stage * ctypes.sizeof(policy_type)
        + policy_type.parameters.offset
    )
    allowed |= region(
        block_base + block_type.payload_crc32.offset,
        ctypes.sizeof(ctypes.c_uint32),
    )
    allowed |= region(
        block_base + block_type.payload.offset,
        ctypes.sizeof(ctypes.c_void_p),
    )
    return frozenset(allowed)


def _materialize_delta_stp1(
    package: StagePolicyStp1DeltaPackage,
    candidate: abi12.TofRangingProfile,
    baseline: abi12.TofRangingProfile,
    stage: int,
) -> abi12.TofStagePolicyLinearV1Params:
    """只分配目标 72 字节 STP1；目标策略外壳和块头继续继承基线。"""

    values = package.replacement_stp1.payload
    missing = tuple(name for name in _DELTA_STP1_FIELDS if name not in values)
    extras = tuple(sorted(set(values) - set(_DELTA_STP1_FIELDS)))
    if missing or extras:
        raise ProfileBindingError(
            f"DELTA_STP1_FIELDS_MISMATCH: missing={missing}, extras={extras}"
        )
    source_policy = baseline.stage_policies[stage]
    source_block = source_policy.parameters
    if (
        int(source_policy.stage_id) != stage
        or int(source_block.struct_size) != ctypes.sizeof(abi12.TofParameterBlock)
        or int(source_block.schema_version) != STAGE_POLICY_PARAMETER_SCHEMA_VERSION
        or int(source_block.section_id) != STAGE_POLICY_PARAMETER_SECTION_ID
        or int(source_block.payload_size)
        != ctypes.sizeof(abi12.TofStagePolicyLinearV1Params)
        or not source_block.payload
    ):
        raise ProfileBindingError("BASELINE_TARGET_POLICY_INVALID")
    source_payload = ctypes.cast(
        source_block.payload,
        ctypes.POINTER(abi12.TofStagePolicyLinearV1Params),
    ).contents
    if (
        int(source_block.payload_crc32) != _payload_crc32(source_payload)
        or int(source_payload.struct_size) != ctypes.sizeof(source_payload)
        or int(source_payload.schema_version)
        != STAGE_POLICY_PARAMETER_SCHEMA_VERSION
        or int(source_payload.stage_id) != stage
        or int(source_payload.policy_id) != int(source_policy.policy_id)
        or int(source_payload.policy_version) != int(source_policy.policy_version)
    ):
        raise ProfileBindingError("BASELINE_TARGET_POLICY_INVALID")

    payload = abi12.TofStagePolicyLinearV1Params()
    payload.struct_size = ctypes.sizeof(payload)
    payload.schema_version = STAGE_POLICY_PARAMETER_SCHEMA_VERSION
    payload.policy_id = _checked_int("policy_id", values["policy_id"], 1, 0xFFFFFFFF)
    payload.policy_version = _checked_int(
        "policy_version", values["policy_version"], 1, 0xFFFFFFFF
    )
    payload.feature_schema_version = _checked_int(
        "feature_schema_version", values["feature_schema_version"], 1, 0xFFFFFFFF
    )
    payload.stage_id = _checked_int("stage_id", values["stage_id"], 0, 2)
    if int(payload.stage_id) != stage:
        raise ProfileBindingError("DELTA_STP1_STAGE_MISMATCH")
    if (
        int(payload.policy_id) != STAGE_POLICY_ID_LINEAR_V1
        or int(payload.policy_version) != STAGE_POLICY_VERSION_LINEAR_V1
        or int(payload.feature_schema_version)
        != abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION
        or int(payload.policy_id) != int(source_policy.policy_id)
        or int(payload.policy_version) != int(source_policy.policy_version)
    ):
        raise ProfileBindingError("DELTA_STP1_IDENTITY_MISMATCH")
    payload.required_feature_mask = _checked_int(
        "required_feature_mask", values["required_feature_mask"], 0, 0xFFFFFFFF
    )
    payload.optional_feature_mask = _checked_int(
        "optional_feature_mask", values["optional_feature_mask"], 0, 0xFFFFFFFF
    )
    for name in (
        "strength_weight_q16",
        "snr_weight_q16",
        "width_weight_q16",
        "frequency_weight_q16",
        "stability_weight_q16",
        "bias_q16",
        "accept_threshold_q16",
        "s0_goto_s1_threshold_q16",
    ):
        setattr(
            payload,
            name,
            _checked_int(name, values[name], -(1 << 31), (1 << 31) - 1),
        )
    payload.ambiguity_margin_q16 = _checked_int(
        "ambiguity_margin_q16", values["ambiguity_margin_q16"], 0, 0xFFFFFFFF
    )
    if stage == 0:
        if payload.accept_threshold_q16 <= payload.s0_goto_s1_threshold_q16:
            raise ProfileBindingError("S0 accept_threshold 必须大于 goto_s1_threshold")
    elif payload.s0_goto_s1_threshold_q16 != 0:
        raise ProfileBindingError("S1/S2 的 s0_goto_s1_threshold 必须为零")

    target_block = candidate.stage_policies[stage].parameters
    target_block.payload_crc32 = _payload_crc32(payload)
    target_block.payload = ctypes.cast(ctypes.pointer(payload), ctypes.c_void_p)
    return payload


def _base_block(package: ProfilePackage) -> Mapping[str, Any]:
    """读取候选声明的唯一采集基线，禁止隐式选择任意旧 Profile。"""

    blocks = tuple(
        block
        for block in package.profile.global_blocks
        if block.section_id == BASE_PROFILE_SECTION_ID
    )
    if len(blocks) != 1 or len(package.profile.global_blocks) != 1:
        raise ProfileBindingError(
            "UNSUPPORTED_PROFILE_MATERIALIZATION: 必须且只能提供 ABI12_BASE_PROFILE"
        )
    payload = blocks[0].payload
    if payload.get("materialization_kind") != BASE_PROFILE_MATERIALIZATION_KIND:
        raise ProfileBindingError("ABI12_BASE_PROFILE materialization_kind 不匹配")
    return payload


def _policy_block(package: ProfilePackage, stage: int) -> Mapping[str, Any]:
    """读取本段唯一 STP1 参数块，并拒绝当前物化器不能执行的其他增量。"""

    stage_profile = package.profile.stage_configs[stage]
    blocks = tuple(
        block
        for block in stage_profile.parameter_blocks
        if block.section_id == STAGE_POLICY_SECTION_ID
    )
    if len(blocks) != 1 or len(stage_profile.parameter_blocks) != 1:
        raise ProfileBindingError(
            f"UNSUPPORTED_PROFILE_MATERIALIZATION: S{stage} 必须且只能提供 STAGE_POLICY"
        )
    block = blocks[0]
    if block.schema_version != STAGE_POLICY_PARAMETER_SCHEMA_VERSION:
        raise ProfileBindingError(f"S{stage} STAGE_POLICY schema 必须为 1")
    payload = block.payload
    missing = tuple(name for name in _POLICY_FIELDS if name not in payload)
    extras = tuple(sorted(set(payload) - set(_POLICY_FIELDS)))
    if missing or extras:
        raise ProfileBindingError(
            f"S{stage} STAGE_POLICY 字段不完整: missing={missing}, extras={extras}"
        )
    return payload


def _assert_physical_stage_compatible(
    package: ProfilePackage,
    baseline: abi12.TofRangingProfile,
    stage: int,
) -> None:
    """逐字段证明候选没有用旧波形模拟新的硬件工作点。"""

    expected = package.profile.stage_configs[stage]
    record = expected.stage_config
    actual = baseline.stage_configs[stage]
    mode_value = {
        "FIXED": 0,
        "FREQUENCY": 1,
        "VOLTAGE": 2,
    }.get(record.tuning_mode.upper())
    if mode_value is None:
        raise ProfileBindingError(f"S{stage} tuning_mode 无法映射到 ABI12")
    comparisons = {
        "stage_id": (int(actual.stage_id), int(record.stage_id)),
        "tuning_mode": (int(actual.tuning_mode), mode_value),
        "ld_setpoint_mv": (int(actual.ld_setpoint_mv), record.ld_setpoint_mv),
        "apd_setpoint_mv": (int(actual.apd_setpoint_mv), record.apd_setpoint_mv),
        "tx_pulse_width_code": (
            int(actual.tx_pulse_width_code),
            record.tx_pulse_width_code,
        ),
        "accumulation_budget": (
            int(actual.accumulation_budget),
            record.accumulation_budget,
        ),
        "wave_sample_count": (int(actual.wave_sample_count), record.wave_sample_count),
        "sample_window_start_bins": (
            int(actual.sample_window_start_bins),
            record.sample_window_start_bins,
        ),
        "physical_bin_offset_q16": (
            int(actual.physical_bin_offset_q16),
            record.physical_bin_offset_q16,
        ),
        "delay_q16_bins": (int(actual.delay_q16_bins), record.delay_q16_bins),
        "sample_period_ps": (int(actual.sample_period_ps), record.sample_period_ps),
        "stage_config_hash": (
            bytes(actual.stage_config_hash).hex().upper(),
            record.stage_config_hash.upper(),
        ),
        "enabled_feature_mask": (
            int(baseline.stage_feature_params[stage].enabled_feature_mask),
            expected.enabled_feature_mask,
        ),
    }
    if record.frequency_low_hz is None:
        comparisons["frequency_valid"] = (int(actual.frequency_valid), 0)
        comparisons["frequency_control_code_valid"] = (
            int(actual.frequency_control_code_valid),
            0,
        )
    else:
        comparisons.update(
            {
                "frequency_valid": (int(actual.frequency_valid), 1),
                "frequency_low_hz": (
                    int(actual.frequency_low_hz),
                    record.frequency_low_hz,
                ),
                "frequency_high_hz": (
                    int(actual.frequency_high_hz),
                    record.frequency_high_hz,
                ),
                "frequency_set_hz": (
                    int(actual.frequency_set_hz),
                    record.frequency_set_hz,
                ),
                "frequency_control_code_valid": (
                    int(actual.frequency_control_code_valid),
                    1 if record.frequency_set_control_code is not None else 0,
                ),
                "frequency_set_control_code": (
                    int(actual.frequency_set_control_code),
                    record.frequency_set_control_code,
                ),
            }
        )
    mismatches = {
        name: {"baseline": left, "candidate": right}
        for name, (left, right) in comparisons.items()
        if left != right
    }
    if mismatches:
        raise ProfileBindingError(
            f"ACQUISITION_PROFILE_INCOMPATIBLE: S{stage} {mismatches}"
        )


def _materialize_policy(
    package: ProfilePackage,
    candidate: abi12.TofRangingProfile,
    baseline: abi12.TofRangingProfile,
    stage: int,
) -> abi12.TofStagePolicyLinearV1Params:
    """从 canonical 参数逐字段构造 STP1，绝不接受调用方提供的载荷指针。"""

    payload_values = _policy_block(package, stage)
    if _checked_int("stage_id", payload_values["stage_id"], 0, 2) != stage:
        raise ProfileBindingError(f"S{stage} STAGE_POLICY stage_id 不匹配")
    payload = abi12.TofStagePolicyLinearV1Params()
    payload.struct_size = ctypes.sizeof(payload)
    payload.schema_version = STAGE_POLICY_PARAMETER_SCHEMA_VERSION
    payload.policy_id = _checked_int("policy_id", payload_values["policy_id"], 1, 0xFFFFFFFF)
    payload.policy_version = _checked_int(
        "policy_version", payload_values["policy_version"], 1, 0xFFFFFFFF
    )
    payload.feature_schema_version = _checked_int(
        "feature_schema_version",
        payload_values["feature_schema_version"],
        1,
        0xFFFFFFFF,
    )
    if payload.policy_id != STAGE_POLICY_ID_LINEAR_V1 or payload.policy_version != STAGE_POLICY_VERSION_LINEAR_V1:
        raise ProfileBindingError("当前物化器只支持 STP1 LINEAR_V1")
    if payload.feature_schema_version != abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION:
        raise ProfileBindingError("STP1 feature_schema_version 与 ABI12 不一致")
    payload.stage_id = stage
    payload.required_feature_mask = _checked_int(
        "required_feature_mask", payload_values["required_feature_mask"], 0, 0xFFFFFFFF
    )
    payload.optional_feature_mask = _checked_int(
        "optional_feature_mask", payload_values["optional_feature_mask"], 0, 0xFFFFFFFF
    )
    for name in (
        "strength_weight_q16",
        "snr_weight_q16",
        "width_weight_q16",
        "frequency_weight_q16",
        "stability_weight_q16",
        "bias_q16",
        "accept_threshold_q16",
        "s0_goto_s1_threshold_q16",
    ):
        setattr(
            payload,
            name,
            _checked_int(name, payload_values[name], -(1 << 31), (1 << 31) - 1),
        )
    payload.ambiguity_margin_q16 = _checked_int(
        "ambiguity_margin_q16", payload_values["ambiguity_margin_q16"], 0, 0xFFFFFFFF
    )
    if stage == 0:
        if payload.accept_threshold_q16 <= payload.s0_goto_s1_threshold_q16:
            raise ProfileBindingError("S0 accept_threshold 必须大于 goto_s1_threshold")
    elif payload.s0_goto_s1_threshold_q16 != 0:
        raise ProfileBindingError("S1/S2 的 s0_goto_s1_threshold 必须为零")

    source_policy = baseline.stage_policies[stage]
    policy = candidate.stage_policies[stage]
    policy.max_retries = _checked_int(
        "max_retries", payload_values["max_retries"], 0, 0xFF
    )
    policy.allowed_actions_mask = _checked_int(
        "allowed_actions_mask", payload_values["allowed_actions_mask"], 1, 0xFFFFFFFF
    )
    if int(policy.allowed_actions_mask) != int(source_policy.allowed_actions_mask):
        raise ProfileBindingError("当前 STP1 烟测不得改变冻结动作能力位图")
    policy.policy_id = payload.policy_id
    policy.policy_version = payload.policy_version
    policy.parameters.struct_size = ctypes.sizeof(abi12.TofParameterBlock)
    policy.parameters.schema_version = STAGE_POLICY_PARAMETER_SCHEMA_VERSION
    policy.parameters.section_id = STAGE_POLICY_PARAMETER_SECTION_ID
    policy.parameters.payload_size = ctypes.sizeof(payload)
    policy.parameters.payload_crc32 = _payload_crc32(payload)
    policy.parameters.payload = ctypes.cast(ctypes.pointer(payload), ctypes.c_void_p)
    return payload


@dataclass(frozen=True, slots=True, init=False)
class ReplayProfileBinding:
    """采集基线、候选包和实际 ABI Profile 的不可变会话绑定。"""

    package: ProfilePackage | None
    delta_package: StagePolicyStp1DeltaPackage | None
    ctypes_profile: abi12.TofRangingProfile
    acquisition_profile_hash: str
    acquisition_profile_version: int
    applied_profile_hash: str
    applied_profile_version: int
    profile_package_sha256: str | None
    profile_package_crc32: int | None
    delta_package_sha256: str | None
    delta_package_crc32: int | None
    target_stage: int | None
    baseline_runtime_graph_sha256: str | None
    baseline_target_policy_sha256: str | None
    public_c_sha256: str
    runtime_dll_sha256: str
    keepalive: tuple[Any, ...]
    _baseline_profile: abi12.TofRangingProfile | None
    _baseline_outer_bytes: bytes | None
    _baseline_parameter_blocks: tuple[tuple[str, bytes, int, bytes], ...]
    _target_payload_bytes: bytes | None
    _target_payload_pointer: int | None
    _proof: object

    @property
    def identity(self) -> Mapping[str, Any]:
        values = {
            "acquisition_profile_hash": self.acquisition_profile_hash,
            "acquisition_profile_version": self.acquisition_profile_version,
            "applied_profile_hash": self.applied_profile_hash,
            "applied_profile_version": self.applied_profile_version,
            "profile_package_sha256": self.profile_package_sha256,
            "profile_package_crc32": self.profile_package_crc32,
            "public_c_sha256": self.public_c_sha256,
            "runtime_dll_sha256": self.runtime_dll_sha256,
        }
        if self.delta_package is not None:
            values.update(
                {
                    "delta_package_sha256": self.delta_package_sha256,
                    "delta_package_crc32": self.delta_package_crc32,
                    "target_stage": self.target_stage,
                    "baseline_runtime_graph_sha256": self.baseline_runtime_graph_sha256,
                    "baseline_target_policy_sha256": self.baseline_target_policy_sha256,
                }
            )
        return MappingProxyType(values)

    def borrow_ctypes_profile(
        self, runtime: abi12.Abi12Runtime
    ) -> abi12.TofRangingProfile:
        """复验证明后只借出当前候选运行图，不转移 payload 所有权。"""

        self.verify(runtime)
        return self.ctypes_profile

    def verify(self, runtime: abi12.Abi12Runtime) -> None:
        """在每次 DLL 调用前按完整包或单段 delta 的原始证明路径重验。"""

        if self._proof is not _BINDING_PROOF:
            raise ProfileBindingError("PROFILE_BINDING_PROOF_REQUIRED")
        if type(self.package) is ProfilePackage and self.delta_package is None:
            self._verify_profile_package(runtime)
            return
        if self.package is None and type(self.delta_package) is StagePolicyStp1DeltaPackage:
            self._verify_stage_policy_delta(runtime)
            return
        raise ProfileBindingError("PROFILE_BINDING_PROOF_REQUIRED")

    def _verify_profile_package(self, runtime: abi12.Abi12Runtime) -> None:
        """保持既有完整 ProfilePackage 的三段 STP1 校验语义。"""

        assert type(self.package) is ProfilePackage
        self.package.assert_integrity()
        dll_sha256 = _normalize_sha256("runtime.dll_sha256", runtime.identity["dll_sha256"])
        if dll_sha256 != self.runtime_dll_sha256 or dll_sha256 != self.public_c_sha256:
            raise ProfileBindingError("PUBLIC_C_IDENTITY_MISMATCH")
        identity = runtime._read_profile_identity(self.ctypes_profile)
        if _normalize_sha256("native.profile_hash", identity["profile_hash"]) != self.applied_profile_hash:
            raise ProfileBindingError("APPLIED_PROFILE_HASH_MISMATCH")
        if int(identity["profile_version"]) != self.applied_profile_version:
            raise ProfileBindingError("APPLIED_PROFILE_VERSION_MISMATCH")
        if self.package.canonical_sha256 != self.profile_package_sha256 or self.package.canonical_crc32 != self.profile_package_crc32:
            raise ProfileBindingError("PROFILE_PACKAGE_IDENTITY_MISMATCH")
        for stage in range(3):
            values = _policy_block(self.package, stage)
            policy = self.ctypes_profile.stage_policies[stage]
            if not policy.parameters.payload:
                raise ProfileBindingError(f"S{stage} STP1 payload 指针为空")
            native = ctypes.cast(
                policy.parameters.payload,
                ctypes.POINTER(abi12.TofStagePolicyLinearV1Params),
            ).contents
            if int(policy.parameters.payload_crc32) != _payload_crc32(native):
                raise ProfileBindingError(f"S{stage} STP1 payload CRC 已失效")
            for name in _POLICY_FIELDS:
                if name == "max_retries":
                    actual = int(policy.max_retries)
                elif name == "allowed_actions_mask":
                    actual = int(policy.allowed_actions_mask)
                else:
                    actual = int(getattr(native, name))
                if actual != int(values[name]):
                    raise ProfileBindingError(f"S{stage} STP1 {name} 与 ProfilePackage 不一致")

    def _verify_stage_policy_delta(self, runtime: abi12.Abi12Runtime) -> None:
        """证明基线未变、非目标块逐字节继承且目标差异仅为 STP1。"""

        package = self.delta_package
        if type(package) is not StagePolicyStp1DeltaPackage:
            raise ProfileBindingError("PROFILE_BINDING_PROOF_REQUIRED")
        package.assert_integrity()
        if (
            package.canonical_sha256 != self.delta_package_sha256
            or package.canonical_crc32 != self.delta_package_crc32
        ):
            raise ProfileBindingError("DELTA_PACKAGE_IDENTITY_MISMATCH")
        dll_sha256 = _normalize_sha256(
            "runtime.dll_sha256", runtime.identity["dll_sha256"]
        )
        if dll_sha256 != self.runtime_dll_sha256 or dll_sha256 != self.public_c_sha256:
            raise ProfileBindingError("PUBLIC_C_IDENTITY_MISMATCH")

        baseline = self._baseline_profile
        baseline_outer = self._baseline_outer_bytes
        if baseline is None or baseline_outer is None or self.target_stage is None:
            raise ProfileBindingError("PROFILE_BINDING_PROOF_REQUIRED")
        baseline_identity = runtime._read_profile_identity(baseline)
        if (
            _normalize_sha256(
                "baseline.profile_hash", baseline_identity["profile_hash"]
            )
            != self.acquisition_profile_hash
            or int(baseline_identity["profile_version"])
            != self.acquisition_profile_version
        ):
            raise ProfileBindingError("BASELINE_PROFILE_MUTATED")
        baseline_graph = runtime_profile_graph_sha256(baseline)
        if (
            baseline_graph != self.baseline_runtime_graph_sha256
            or baseline_graph != package.baseline.runtime_graph_sha256
        ):
            raise ProfileBindingError("BASELINE_RUNTIME_GRAPH_MISMATCH")
        target_preimage = stage_policy_runtime_sha256(baseline, self.target_stage)
        if (
            target_preimage != self.baseline_target_policy_sha256
            or target_preimage != package.baseline.target_policy_sha256
        ):
            raise ProfileBindingError("BASELINE_TARGET_POLICY_MISMATCH")
        if (
            _structure_bytes(baseline) != baseline_outer
            or _parameter_block_snapshots(baseline)
            != self._baseline_parameter_blocks
        ):
            raise ProfileBindingError("BASELINE_PROFILE_MUTATED")

        target_path = f"stage_policies[{self.target_stage}]"
        expected_blocks = {
            row[0]: row[1:] for row in self._baseline_parameter_blocks
        }
        candidate_blocks = {
            row[0]: row[1:]
            for row in _parameter_block_snapshots(self.ctypes_profile)
        }
        for path, expected in expected_blocks.items():
            if path != target_path and candidate_blocks.get(path) != expected:
                raise ProfileBindingError(
                    f"NON_TARGET_PARAMETER_BLOCK_CHANGED: {path}"
                )

        candidate_outer = _structure_bytes(self.ctypes_profile)
        changed_offsets = {
            index
            for index, (before, after) in enumerate(
                zip(baseline_outer, candidate_outer)
            )
            if before != after
        }
        if not changed_offsets <= _allowed_delta_outer_offsets(self.target_stage):
            raise ProfileBindingError("DELTA_OUTER_DIFF_OUTSIDE_WHITELIST")

        identity = runtime._read_profile_identity(self.ctypes_profile)
        if (
            _normalize_sha256("native.profile_hash", identity["profile_hash"])
            != self.applied_profile_hash
        ):
            raise ProfileBindingError("APPLIED_PROFILE_HASH_MISMATCH")
        if int(identity["profile_version"]) != self.applied_profile_version:
            raise ProfileBindingError("APPLIED_PROFILE_VERSION_MISMATCH")
        if any(
            int(config.profile_version) != self.applied_profile_version
            for config in self.ctypes_profile.stage_configs
        ):
            raise ProfileBindingError("APPLIED_STAGE_PROFILE_VERSION_MISMATCH")

        target_block = self.ctypes_profile.stage_policies[
            self.target_stage
        ].parameters
        target_bytes = _parameter_payload_bytes(target_path, target_block)
        if int(target_block.payload or 0) != self._target_payload_pointer:
            raise ProfileBindingError("DELTA_TARGET_POINTER_MISMATCH")
        if target_bytes != self._target_payload_bytes:
            raise ProfileBindingError("DELTA_STP1_CONTENT_MISMATCH")
        if int(target_block.payload_crc32) != zlib.crc32(target_bytes) & 0xFFFFFFFF:
            raise ProfileBindingError("DELTA_STP1_CRC_MISMATCH")
        if runtime_profile_graph_sha256(self.ctypes_profile) != self.applied_profile_hash:
            raise ProfileBindingError("APPLIED_RUNTIME_GRAPH_MISMATCH")


@dataclass(frozen=True, slots=True, init=False)
class CandidateProfileBinding:
    """采集基线、训练证据、完整候选包和运行 Handle 的受信任绑定。"""

    assembly: Any
    acquisition_profile: Any
    candidate_profile: Any
    replay_admission_artifact: Any
    replay_dataset_manifest: Any
    public_c_sha256: str
    runtime_dll_sha256: str
    _proof: object

    @property
    def identity(self) -> Mapping[str, Any]:
        """向 Trace/上位机暴露基线与候选两套身份，禁止混成一个 hash。"""

        self.assembly.assert_integrity()
        return MappingProxyType(
            {
                "binding_kind": "FULL_CANDIDATE_PROFILE_V1",
                "acquisition_profile_hash": self.assembly.baseline_profile_sha256,
                "acquisition_profile_version": self.assembly.baseline_profile_version,
                "applied_profile_hash": self.assembly.profile_package.profile_hash,
                "applied_profile_version": self.assembly.profile_package.profile_version,
                "profile_package_sha256": self.assembly.profile_package.canonical_sha256,
                "profile_package_crc32": self.assembly.profile_package.canonical_crc32,
                "candidate_assembly_sha256": self.assembly.canonical_sha256,
                "candidate_assembly_crc32": self.assembly.canonical_crc32,
                "training_dataset_collection_sha256": (
                    self.assembly.training_dataset_collection_sha256
                ),
                "training_admission_artifact_sha256s": (
                    self.assembly.training_admission_artifact_sha256s
                ),
                "training_source_dataset_manifest_sha256s": (
                    self.assembly.training_source_dataset_manifest_sha256s
                ),
                "training_dataset_role": self.assembly.training_dataset_role,
                "replay_admission_artifact_sha256": (
                    self.replay_admission_artifact.canonical_sha256
                ),
                "replay_dataset_manifest_sha256": (
                    self.replay_dataset_manifest.canonical_sha256
                ),
                "public_c_sha256": self.public_c_sha256,
                "runtime_dll_sha256": self.runtime_dll_sha256,
            }
        )

    @property
    def ctypes_profile(self) -> abi12.TofRangingProfile:
        """候选运行图仍由 RuntimeProfileHandle 持有，不复制裸指针。"""

        return self.candidate_profile.borrow_ctypes_profile()

    def borrow_ctypes_profile(
        self, runtime: abi12.Abi12Runtime
    ) -> abi12.TofRangingProfile:
        self.verify(runtime)
        return self.candidate_profile.borrow_ctypes_profile(runtime)

    def verify(self, runtime: abi12.Abi12Runtime) -> None:
        """每次 DLL 调用前重验基线、证据、候选包、运行图和公共 C。"""

        if self._proof is not _CANDIDATE_BINDING_PROOF:
            raise ProfileBindingError("PROFILE_BINDING_PROOF_REQUIRED")
        from .admission_artifact import AdmissionArtifact
        from .admission_bridge import build_replay_admission
        from .candidate_profile_assembly_service import (
            CandidateProfileAssemblyArtifact,
        )
        from .dataset_manifest import DatasetManifest
        from .runtime_profile_materializer import RuntimeProfileHandle

        if type(self.assembly) is not CandidateProfileAssemblyArtifact:
            raise ProfileBindingError("CANDIDATE_ASSEMBLY_PROOF_REQUIRED")
        if type(self.acquisition_profile) is not RuntimeProfileHandle:
            raise ProfileBindingError("ACQUISITION_RUNTIME_PROFILE_REQUIRED")
        if type(self.candidate_profile) is not RuntimeProfileHandle:
            raise ProfileBindingError("CANDIDATE_RUNTIME_PROFILE_REQUIRED")
        if type(self.replay_admission_artifact) is not AdmissionArtifact:
            raise ProfileBindingError("REPLAY_ADMISSION_ARTIFACT_REQUIRED")
        if type(self.replay_dataset_manifest) is not DatasetManifest:
            raise ProfileBindingError("REPLAY_DATASET_MANIFEST_V2_REQUIRED")
        self.assembly.assert_integrity()
        self.acquisition_profile.assert_integrity()
        self.candidate_profile.assert_integrity()
        self.replay_admission_artifact.assert_content_integrity()
        self.replay_dataset_manifest.assert_integrity()
        admission = build_replay_admission(
            self.replay_admission_artifact, self.replay_dataset_manifest
        )
        if not admission.accepted:
            raise ProfileBindingError("INPUT_INCOMPLETE")
        if (
            admission.identity.get("profile_hash")
            != self.assembly.baseline_profile_sha256
            or int(admission.identity.get("profile_version", -1))
            != self.assembly.baseline_profile_version
        ):
            raise ProfileBindingError("REPLAY_EVIDENCE_BASELINE_MISMATCH")

        dll_sha256 = _normalize_sha256(
            "runtime.dll_sha256", runtime.identity["dll_sha256"]
        )
        if (
            dll_sha256 != self.runtime_dll_sha256
            or dll_sha256 != self.public_c_sha256
            or dll_sha256 != self.assembly.public_c_sha256
        ):
            raise ProfileBindingError("PUBLIC_C_IDENTITY_MISMATCH")
        baseline_identity = runtime.profile_identity(self.acquisition_profile)
        candidate_identity = runtime.profile_identity(self.candidate_profile)
        if (
            _normalize_sha256(
                "baseline.profile_hash", baseline_identity["profile_hash"]
            )
            != self.assembly.baseline_profile_sha256
            or int(baseline_identity["profile_version"])
            != self.assembly.baseline_profile_version
        ):
            raise ProfileBindingError("BASELINE_PROFILE_MUTATED")
        package = self.assembly.profile_package
        if (
            _normalize_sha256(
                "candidate.profile_hash", candidate_identity["profile_hash"]
            )
            != package.profile_hash
            or int(candidate_identity["profile_version"])
            != package.profile_version
            or package.rollback_profile_sha256
            != self.assembly.baseline_profile_sha256
        ):
            raise ProfileBindingError("APPLIED_PROFILE_IDENTITY_MISMATCH")
        baseline = runtime._unwrap_profile(self.acquisition_profile)
        for stage in range(3):
            _assert_physical_stage_compatible(package, baseline, stage)
        baseline_graph = runtime_profile_graph_sha256(baseline)
        for proof in self.assembly.stage_policy_proofs:
            stage = int(proof["stage_id"])
            if baseline_graph != proof["baseline_runtime_graph_sha256"]:
                raise ProfileBindingError("BASELINE_RUNTIME_GRAPH_MISMATCH")
            if (
                stage_policy_runtime_sha256(baseline, stage)
                != proof["baseline_target_policy_sha256"]
            ):
                raise ProfileBindingError("BASELINE_TARGET_POLICY_MISMATCH")


def bind_candidate_profile_assembly(
    runtime: abi12.Abi12Runtime,
    assembly: Any,
    acquisition_profile: Any,
    replay_admission_artifact: Any,
    replay_dataset_manifest: Any,
) -> CandidateProfileBinding:
    """把完整候选 Profile 物化为独立运行图，并保留采集基线信任链。"""

    from .candidate_profile_assembly_service import CandidateProfileAssemblyArtifact
    from .profile_contract import ProfileContent
    from .runtime_profile_materializer import (
        RuntimeProfileHandle,
        materialize_runtime_profile,
    )

    if type(assembly) is not CandidateProfileAssemblyArtifact:
        raise ProfileBindingError("CANDIDATE_ASSEMBLY_PROOF_REQUIRED")
    assembly.assert_integrity()
    if type(acquisition_profile) is ProfileContent:
        acquisition_handle = materialize_runtime_profile(acquisition_profile)
    elif type(acquisition_profile) is RuntimeProfileHandle:
        acquisition_handle = acquisition_profile
    else:
        raise ProfileBindingError("ACQUISITION_PROFILE_CONTENT_OR_HANDLE_REQUIRED")
    candidate_handle = materialize_runtime_profile(assembly.profile_package.profile)
    dll_sha256 = _normalize_sha256(
        "runtime.dll_sha256", runtime.identity["dll_sha256"]
    )
    binding = object.__new__(CandidateProfileBinding)
    values = {
        "assembly": assembly,
        "acquisition_profile": acquisition_handle,
        "candidate_profile": candidate_handle,
        "replay_admission_artifact": replay_admission_artifact,
        "replay_dataset_manifest": replay_dataset_manifest,
        "public_c_sha256": assembly.public_c_sha256,
        "runtime_dll_sha256": dll_sha256,
        "_proof": _CANDIDATE_BINDING_PROOF,
    }
    for name, value in values.items():
        object.__setattr__(binding, name, value)
    binding.verify(runtime)
    return binding


def bind_stage_policy_profile_package(
    runtime: abi12.Abi12Runtime,
    package: ProfilePackage,
    acquisition_profile: Any,
) -> ReplayProfileBinding:
    """从真实 ProfilePackage 和已准入采集 Profile 生成唯一候选运行对象。"""

    if type(package) is not ProfilePackage:
        raise ProfileBindingError("候选绑定只接受精确 ProfilePackage")
    package.assert_integrity()
    dll_sha256 = _normalize_sha256("runtime.dll_sha256", runtime.identity["dll_sha256"])
    if package.public_c_sha256 != dll_sha256:
        raise ProfileBindingError("ProfilePackage public_c_sha256 与实际 DLL 不一致")
    if package.profile.models:
        raise ProfileBindingError("当前 STP1 物化器不接受模型增量")
    baseline = runtime._unwrap_profile(acquisition_profile)
    acquisition_identity = runtime.profile_identity(acquisition_profile)
    acquisition_hash = _normalize_sha256(
        "acquisition_profile_hash", acquisition_identity["profile_hash"]
    )
    acquisition_version = int(acquisition_identity["profile_version"])
    base = _base_block(package)
    if _normalize_sha256("base.acquisition_profile_hash", base.get("acquisition_profile_hash")) != acquisition_hash:
        raise ProfileBindingError("候选包绑定的采集 Profile hash 与基线不一致")
    if _checked_int(
        "base.acquisition_profile_version",
        base.get("acquisition_profile_version"),
        1,
        0xFFFFFFFF,
    ) != acquisition_version:
        raise ProfileBindingError("候选包绑定的采集 Profile version 与基线不一致")
    if package.profile.profile_version <= acquisition_version:
        raise ProfileBindingError("候选 Profile version 必须高于采集基线版本")
    if int(package.profile.product_mode) != int(baseline.product_mode):
        raise ProfileBindingError("候选 product_mode 与采集基线不一致")
    if int(package.profile.capability_mask) != int(baseline.capability_mask):
        raise ProfileBindingError("候选 capability_mask 与采集基线不一致")

    candidate = _copy_profile(baseline)
    payloads: list[abi12.TofStagePolicyLinearV1Params] = []
    for stage in range(3):
        _assert_physical_stage_compatible(package, baseline, stage)
        payloads.append(_materialize_policy(package, candidate, baseline, stage))
        candidate.stage_configs[stage].profile_version = package.profile.profile_version
    candidate.profile_version = package.profile.profile_version
    candidate.profile_hash[:] = bytes.fromhex(package.profile_hash)
    keepalive = (
        acquisition_profile,
        baseline,
        *tuple(getattr(acquisition_profile, "keepalive", ())),
        *payloads,
    )
    binding = object.__new__(ReplayProfileBinding)
    values = {
        "package": package,
        "delta_package": None,
        "ctypes_profile": candidate,
        "acquisition_profile_hash": acquisition_hash,
        "acquisition_profile_version": acquisition_version,
        "applied_profile_hash": package.profile_hash,
        "applied_profile_version": package.profile_version,
        "profile_package_sha256": package.canonical_sha256,
        "profile_package_crc32": package.canonical_crc32,
        "delta_package_sha256": None,
        "delta_package_crc32": None,
        "target_stage": None,
        "baseline_runtime_graph_sha256": None,
        "baseline_target_policy_sha256": None,
        "public_c_sha256": package.public_c_sha256,
        "runtime_dll_sha256": dll_sha256,
        "keepalive": keepalive,
        "_baseline_profile": None,
        "_baseline_outer_bytes": None,
        "_baseline_parameter_blocks": (),
        "_target_payload_bytes": None,
        "_target_payload_pointer": None,
        "_proof": _BINDING_PROOF,
    }
    for name, value in values.items():
        object.__setattr__(binding, name, value)
    binding.verify(runtime)
    return binding


def bind_stage_policy_delta(
    runtime: abi12.Abi12Runtime,
    package: StagePolicyStp1DeltaPackage,
    acquisition_profile: Any,
) -> ReplayProfileBinding:
    """在精确 ABI12 基线上只物化目标阶段 STP1，并返回可复验绑定。"""

    if type(package) is not StagePolicyStp1DeltaPackage:
        raise ProfileBindingError("delta 绑定只接受精确 StagePolicyStp1DeltaPackage")
    package.assert_integrity()
    dll_sha256 = _normalize_sha256(
        "runtime.dll_sha256", runtime.identity["dll_sha256"]
    )
    if package.public_c_sha256 != dll_sha256:
        raise ProfileBindingError("PUBLIC_C_IDENTITY_MISMATCH")

    baseline = runtime._unwrap_profile(acquisition_profile)
    acquisition_identity = runtime.profile_identity(acquisition_profile)
    acquisition_hash = _normalize_sha256(
        "acquisition_profile_hash", acquisition_identity["profile_hash"]
    )
    acquisition_version = int(acquisition_identity["profile_version"])
    if package.baseline.profile_hash != acquisition_hash:
        raise ProfileBindingError("BASELINE_PROFILE_HASH_MISMATCH")
    if package.baseline.profile_version != acquisition_version:
        raise ProfileBindingError("BASELINE_PROFILE_VERSION_MISMATCH")

    stage = int(package.target_stage)
    baseline_graph = runtime_profile_graph_sha256(baseline)
    if baseline_graph != package.baseline.runtime_graph_sha256:
        raise ProfileBindingError("BASELINE_RUNTIME_GRAPH_MISMATCH")
    target_preimage = stage_policy_runtime_sha256(baseline, stage)
    if target_preimage != package.baseline.target_policy_sha256:
        raise ProfileBindingError("BASELINE_TARGET_POLICY_MISMATCH")

    baseline_outer = _structure_bytes(baseline)
    baseline_blocks = _parameter_block_snapshots(baseline)
    candidate = _copy_profile(baseline)
    payload = _materialize_delta_stp1(package, candidate, baseline, stage)
    candidate.profile_version = package.applied_profile_version
    for config in candidate.stage_configs:
        config.profile_version = package.applied_profile_version
    applied_hash = runtime_profile_graph_sha256(candidate)
    candidate.profile_hash[:] = bytes.fromhex(applied_hash)

    target_block = candidate.stage_policies[stage].parameters
    target_payload_bytes = _parameter_payload_bytes(
        f"stage_policies[{stage}]", target_block
    )
    target_payload_pointer = int(target_block.payload or 0)
    keepalive = (
        acquisition_profile,
        baseline,
        *tuple(getattr(acquisition_profile, "keepalive", ())),
        payload,
    )
    binding = object.__new__(ReplayProfileBinding)
    values = {
        "package": None,
        "delta_package": package,
        "ctypes_profile": candidate,
        "acquisition_profile_hash": acquisition_hash,
        "acquisition_profile_version": acquisition_version,
        "applied_profile_hash": applied_hash,
        "applied_profile_version": package.applied_profile_version,
        "profile_package_sha256": None,
        "profile_package_crc32": None,
        "delta_package_sha256": package.canonical_sha256,
        "delta_package_crc32": package.canonical_crc32,
        "target_stage": stage,
        "baseline_runtime_graph_sha256": baseline_graph,
        "baseline_target_policy_sha256": target_preimage,
        "public_c_sha256": package.public_c_sha256,
        "runtime_dll_sha256": dll_sha256,
        "keepalive": keepalive,
        "_baseline_profile": baseline,
        "_baseline_outer_bytes": baseline_outer,
        "_baseline_parameter_blocks": baseline_blocks,
        "_target_payload_bytes": target_payload_bytes,
        "_target_payload_pointer": target_payload_pointer,
        "_proof": _BINDING_PROOF,
    }
    for name, value in values.items():
        object.__setattr__(binding, name, value)
    binding.verify(runtime)
    return binding


__all__ = [
    "BASE_PROFILE_MATERIALIZATION_KIND",
    "BASE_PROFILE_SECTION_ID",
    "ProfileBindingError",
    "CandidateProfileBinding",
    "ReplayProfileBinding",
    "STAGE_POLICY_SECTION_ID",
    "bind_candidate_profile_assembly",
    "bind_stage_policy_delta",
    "bind_stage_policy_profile_package",
    "runtime_profile_graph_sha256",
    "stage_policy_runtime_sha256",
]
