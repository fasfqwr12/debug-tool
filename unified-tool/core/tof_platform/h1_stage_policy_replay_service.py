"""历史 i2 三段原始波形的 H1 公共 C 诊断边界。

历史实测事实只认 wave_b64、add_num_wave 和 freq_raw。窗口、坐标、
LD/APD、温度与版本链从权威 Profile 借用时必须逐项列为诊断假设。
本模块始终返回 H1_DIAGNOSTIC_ONLY / NEVER / release_eligible=false。
"""

from __future__ import annotations

import base64
import ctypes
import dataclasses
import enum
import hashlib
import json
import math
import statistics
import struct
import zlib
from dataclasses import replace
from typing import Any, Mapping, Sequence

from . import abi12
from .frame_contract import (
    FRAME_SCHEMA_VERSION, BundleStatus, DatasetRole, FrameBundleRecord,
    FrameEnvelopeRecord, MetadataPrefixLayout, SlotStatus, SourceKind,
    StageConfigRecord, StageId, StageSlot, VersionChain, WaveformSemantics,
)
from .frame_marshalling import marshal_database_frame_bundle
from .capture_transaction_store import frame_bundle_from_manifest
from .h1_i2_diagnostic_profile import build_h1_i2_diagnostic_profile
from .profile_contract import (
    FEATURE_FREQUENCY_POSITION, FEATURE_STRENGTH, Abi12BaselineIdentity, CanonicalBlock,
    ProductMode, ProfileContent, StagePolicyIndependentGatesDeltaPackage,
    ProfileProvenanceScope, ProfileReleasePolicy, StageProfileConfig,
    bind_stage_config_canonical_hash,
)
from .profile_binding import stage_policy_runtime_sha256
from .profile_snapshot_io import (
    export_profile_snapshot, import_profile_snapshot_content,
)
from .runtime_profile_materializer import materialize_runtime_profile
from .replay_service import ControllerEvent, ControllerState, ReplayOptions
from .training_service import (
    H1_CLAIM_SCOPE, H1_EVIDENCE_SCOPE, StagePolicyAction,
)

H1_REPLAY_SCHEMA_VERSION = 1
_STAGE_FEATURES = "STAGE_FEATURES"
_STAGE_POLICY = "STAGE_POLICY"
_ACCUMULATION = "ACCUMULATION"
_NEAR_FIELD = "NEAR_FIELD"
_S2_DEFAULT_FRONT_MASK_BINS = 8


class H1StagePolicyReplayError(ValueError):
    """H1 波形、Profile 或公共 C 无法形成确定性诊断闭环。"""


def _sha(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest().upper()


def _plain_json_value(value: Any) -> Any:
    """递归解除 MappingProxyType 等只读容器，保证 WebView 可序列化。"""

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, enum.Enum):
        return _plain_json_value(value.value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: _plain_json_value(getattr(value, field.name))
            for field in dataclasses.fields(value)
        }
    if isinstance(value, Mapping):
        return {str(key): _plain_json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_plain_json_value(item) for item in value]
    if isinstance(value, bytes):
        return value.hex().upper()
    if hasattr(value, "__fspath__"):
        return str(value)
    return value


def _integer(row: Mapping[str, Any], name: str, low: int, high: int) -> int:
    value = row.get(name)
    if isinstance(value, bool):
        raise H1StagePolicyReplayError(f"{name} 不能是布尔值")
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise H1StagePolicyReplayError(f"{name} 缺失或不是整数") from exc
    if not low <= result <= high:
        raise H1StagePolicyReplayError(f"{name} 超出 {low}..{high}")
    return result


def _wave(row: Mapping[str, Any]) -> tuple[int, ...]:
    """历史 wave_b64 是纯 U16BE；前两个点也是波形，禁止删除。"""
    encoded = row.get("wave_b64")
    if not isinstance(encoded, str) or not encoded.strip():
        raise H1StagePolicyReplayError("wave_b64 缺失")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except Exception as exc:
        raise H1StagePolicyReplayError("wave_b64 不是合法 Base64") from exc
    if not raw or len(raw) % 2:
        raise H1StagePolicyReplayError("wave_b64 不是非空偶数字节 U16BE")
    count = len(raw) // 2
    wave = tuple(struct.unpack(f">{count}H", raw))
    declared = row.get("wave_count")
    if declared not in (None, "") and int(declared) != count:
        raise H1StagePolicyReplayError("wave_count 与 U16BE 实际点数不一致")
    return wave


def _profile(
    source: Mapping[str, Any], *, allow_diagnostic_fallback: bool = True
) -> tuple[ProfileContent, str]:
    """导入权威快照；正式回归禁止用诊断基线补造 Profile。"""

    required = (
        "profile_snapshot_json", "expected_profile_sha256",
        "expected_profile_crc32", "expected_profile_version",
    )
    present = tuple(name in source and source.get(name) not in (None, "")
                    for name in required)
    if not any(present):
        if not allow_diagnostic_fallback:
            raise H1StagePolicyReplayError(
                "正式公共C回归缺RangingProfile原文及SHA-256/CRC32/version身份")
        return build_h1_i2_diagnostic_profile(), "AUTO_H1_I2_DIAGNOSTIC_BASELINE"
    if not all(present):
        missing = [name for name, exists in zip(required, present) if not exists]
        raise H1StagePolicyReplayError("Profile身份字段不完整: " + ", ".join(missing))
    try:
        profile = import_profile_snapshot_content(
            source["profile_snapshot_json"],
            expected_sha256=str(source["expected_profile_sha256"]),
            expected_crc32=int(source["expected_profile_crc32"]),
            expected_profile_version=int(source["expected_profile_version"]),
        )
        return profile, "VALIDATED_PROFILE_SNAPSHOT"
    except KeyError as exc:
        raise H1StagePolicyReplayError(
            f"缺权威 Profile 字段: {exc.args[0]}") from exc
    except Exception as exc:
        raise H1StagePolicyReplayError(f"权威 Profile 导入失败: {exc}") from exc


def _replace_block(stage: StageProfileConfig, section: str,
                   replacement: CanonicalBlock) -> tuple[CanonicalBlock, ...]:
    found = 0
    blocks = []
    for block in stage.parameter_blocks:
        if block.section_id == section:
            blocks.append(replacement)
            found += 1
        else:
            blocks.append(block)
    if found != 1:
        raise H1StagePolicyReplayError(
            f"{stage.stage_id.name} 必须且只能有一份 {section}")
    return tuple(blocks)


def _axes(groups: Sequence[Mapping[str, Any]], stage: StageId,
          frequency_domain_groups: Sequence[Mapping[str, Any]] | None = None,
          ) -> tuple[int, int, int, int]:
    counts, accumulations = set(), set()
    domain = tuple(frequency_domain_groups or groups)
    codes = []
    for group in groups:
        rows = group.get("stages")
        if not isinstance(rows, Mapping) or int(stage) not in rows:
            raise H1StagePolicyReplayError(
                f"{group.get('position_mm')}/{group.get('repeat_key')} 缺 {stage.name}")
        row = rows[int(stage)]
        counts.add(len(_wave(row)))
        accumulations.add(_integer(row, "add_num_wave", 1, 0xFFFFFFFF))
    if len(counts) != 1 or len(accumulations) != 1:
        raise H1StagePolicyReplayError(
            f"{stage.name} 波形长度或实际累加不一致")
    for group in domain:
        rows = group.get("stages")
        if not isinstance(rows, Mapping) or int(stage) not in rows:
            raise H1StagePolicyReplayError(
                f"{group.get('position_mm')}/{group.get('repeat_key')} 缺 {stage.name}")
        codes.append(_integer(rows[int(stage)], "freq_raw", 0, 0xFFFF))
    low, high = min(codes), max(codes)
    margin = max(1, math.ceil(max(1, high - low) * 0.10))
    return (next(iter(counts)), next(iter(accumulations)),
            max(0, low - margin), min(0xFFFF, high + margin))


def _derive_profile(
    base: ProfileContent,
    groups: Sequence[Mapping[str, Any]],
    frequency_domain_groups: Sequence[Mapping[str, Any]] | None = None,
    s2_front_mask_bins: int = _S2_DEFAULT_FRONT_MASK_BINS,
) -> tuple[ProfileContent, list[dict[str, Any]]]:
    """显式派生 V2 控制码轴 Profile；该 Profile 永久不可发布。"""
    version = base.profile_version + 1
    if version > 0xFFFFFFFF:
        raise H1StagePolicyReplayError("H1 Profile version 溢出")
    tuned = base.product_mode is ProductMode.FREQUENCY_TUNED
    stages, assumptions = [], []
    for stage in StageId:
        source = base.stage_configs[int(stage)]
        count, accumulation, code_low, code_high = _axes(
            groups, stage, frequency_domain_groups)
        # 旧i2 S2窗口相对物理坐标固定延后8 bin；只写入physical offset一次，
        # DistanceSolver不得再次增加delay。S0/S1沿用权威基线的零偏移。
        physical_offset_q16 = (8 << 16) if stage is StageId.S2 else (
            source.stage_config.physical_bin_offset_q16
        )
        config = replace(
            source.stage_config, stage_config_hash="A" * 64,
            profile_version=version, accumulation_budget=accumulation,
            wave_sample_count=count,
            frequency_set_control_code=(code_low + code_high) // 2 if tuned else None,
            frequency_low_control_code=code_low if tuned else 0,
            frequency_high_control_code=code_high if tuned else 0,
            physical_bin_offset_q16=physical_offset_q16,
        )
        runtime_blocks = tuple(
            block for block in source.parameter_blocks
            if block.section_id == "STAGE_RUNTIME"
        )
        if len(runtime_blocks) != 1:
            raise H1StagePolicyReplayError(
                f"{stage.name} 必须且只能有一份 STAGE_RUNTIME"
            )
        config = bind_stage_config_canonical_hash(
            config, runtime_blocks[0].payload
        )
        feature = [b for b in source.parameter_blocks
                   if b.section_id == _STAGE_FEATURES]
        if len(feature) != 1:
            raise H1StagePolicyReplayError(
                f"{stage.name} 必须且只能有一份 STAGE_FEATURES")
        payload = dict(feature[0].payload)
        payload.update(
            # V3 的强度轴直接输出扣底噪后的单次整数 ADC 高度。
            algorithm_version=3,
            # 该字段只为保持 Profile 结构兼容而非零；V3 公共 C 不读取它换算高度。
            strength_scale_q16=1,
            frequency_axis=(abi12.TOF_STAGE_FREQUENCY_AXIS_CONTROL_CODE
                            if tuned else abi12.TOF_STAGE_FREQUENCY_AXIS_NONE),
            frequency_control_code_low=code_low if tuned else 0,
            frequency_control_code_high=code_high if tuned else 0,
        )
        replacement = CanonicalBlock(
            _STAGE_FEATURES, feature[0].schema_version, payload)
        accumulation_blocks = [
            block for block in source.parameter_blocks
            if block.section_id == _ACCUMULATION
        ]
        if len(accumulation_blocks) != 1:
            raise H1StagePolicyReplayError(
                f"{stage.name} 必须且只能有一份 ACCUMULATION"
            )
        # 历史库每条 RAW_SUM 已是硬件完成全部累加后的终帧。H1 只声明该事实，
        # 不再构造 Legacy i2 私有轨迹，也不复制终帧伪造在线跨帧序列。
        accumulation_payload = dict(
            stage_id=int(stage),
            track_capacity=abi12.TOF_RANGING_ACCUM_TRACK_COUNT,
            algorithm_id=abi12.TOF_ACCUM_ALGORITHM_PREACCUMULATED_TERMINAL,
            algorithm_version=(
                abi12.TOF_PREACCUMULATED_TERMINAL_ALGORITHM_VERSION
            ),
            max_steps=1,
            max_total_accumulation=accumulation,
        )
        accumulation_replacement = CanonicalBlock(
            _ACCUMULATION,
            accumulation_blocks[0].schema_version,
            accumulation_payload,
        )
        policy_blocks = [
            block for block in source.parameter_blocks
            if block.section_id == _STAGE_POLICY
        ]
        if len(policy_blocks) != 1:
            raise H1StagePolicyReplayError(
                f"{stage.name} 必须且只能有一份 STAGE_POLICY"
            )
        # H1 每个 truth_group 的每段只有一张硬件完整累加终帧，无法提供
        # Controller 同段重试所需的第二张独立波形。诊断 Profile 因而将
        # 外层重试预算冻结为 0；这不是训练变量，也不修改线上生产基线。
        policy_payload = dict(policy_blocks[0].payload)
        policy_payload["max_retries"] = 0
        policy_replacement = CanonicalBlock(
            _STAGE_POLICY, policy_blocks[0].schema_version, policy_payload
        )
        stage_blocks = _replace_block(
            source, _STAGE_FEATURES, replacement
        )
        stage_with_features = StageProfileConfig(
            config, source.enabled_feature_mask, stage_blocks
        )
        stage_with_accumulation = StageProfileConfig(
            config, source.enabled_feature_mask,
            _replace_block(
                stage_with_features, _ACCUMULATION, accumulation_replacement
            ),
        )
        # S2历史波形沿用已冻结的前八点固定杂散屏蔽。该设置只改变公共C
        # 搜索起点，不改变原始波形，也不把距离真值带入在线处理。
        stage_for_policy = stage_with_accumulation
        if stage is StageId.S2:
            near_blocks = [
                block for block in source.parameter_blocks
                if block.section_id == _NEAR_FIELD
            ]
            if len(near_blocks) != 1:
                raise H1StagePolicyReplayError("S2必须且只能有一份NEAR_FIELD")
            near_payload = dict(near_blocks[0].payload)
            near_payload["static_mask_end_exclusive"] = int(s2_front_mask_bins)
            near_replacement = CanonicalBlock(
                _NEAR_FIELD, near_blocks[0].schema_version, near_payload
            )
            stage_for_policy = StageProfileConfig(
                config, source.enabled_feature_mask,
                _replace_block(stage_with_accumulation, _NEAR_FIELD, near_replacement),
            )
        stages.append(StageProfileConfig(
            config, source.enabled_feature_mask,
            _replace_block(
                stage_for_policy, _STAGE_POLICY, policy_replacement
            ),
        ))
        for field in (
            "ld_setpoint_mv", "apd_setpoint_mv", "tx_pulse_width_code",
            "sample_window_start_bins", "physical_bin_offset_q16",
            "delay_q16_bins", "sample_period_ps",
        ):
            assumptions.append({
                "stage_id": stage.name, "field": field,
                "source": "AUTHORITATIVE_PROFILE_BORROWED_FOR_H1",
                "value": getattr(config, field),
            })
        assumptions.append({
            "stage_id": stage.name, "field": "frequency_control_code_bounds",
            "source": "OBSERVED_FREQ_RAW_DOMAIN_FOR_H1_ADMISSIBILITY",
            "value": [code_low, code_high],
        })
        assumptions.append({
            "stage_id": stage.name,
            "field": "max_total_accumulation",
            "source": "OBSERVED_ADD_NUM_WAVE",
            "value": accumulation,
        })
        assumptions.append({
            "stage_id": stage.name,
            "field": "max_retries",
            "source": "H1_SINGLE_TERMINAL_FRAME_PER_STAGE",
            "value": 0,
        })
    return ProfileContent(
        base.versions, version, base.product_mode, base.capability_mask,
        tuple(stages), base.models, base.global_blocks,
        ProfileProvenanceScope.SYNTHETIC, ProfileReleasePolicy.NEVER,
    ), assumptions


def _strict_stage_config(
    row: Mapping[str, Any], stage: StageId, expected: StageConfigRecord
) -> StageConfigRecord:
    """只接受帧内完整配置，且内容必须与本次锁定 Profile 完全一致。"""

    value = row.get("stage_config_snapshot")
    if value is None:
        value = row.get("stage_config_snapshot_json")
    if isinstance(value, (bytes, bytearray)):
        try:
            value = bytes(value).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise H1StagePolicyReplayError(
                f"{stage.name}同帧StageConfig不是UTF-8") from exc
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError) as exc:
            raise H1StagePolicyReplayError(
                f"{stage.name}同帧StageConfig不是合法JSON") from exc
    if not isinstance(value, Mapping):
        raise H1StagePolicyReplayError(f"{stage.name}缺同帧StageConfigSnapshot")
    nested = value.get("stage_config")
    if isinstance(nested, Mapping):
        value = nested
    fields = {field.name for field in dataclasses.fields(StageConfigRecord)}
    missing = sorted(fields.difference(value))
    if missing:
        raise H1StagePolicyReplayError(
            f"{stage.name}同帧StageConfig缺字段: {', '.join(missing)}")
    payload = {name: value[name] for name in fields}
    raw_stage = payload.get("stage_id")
    if isinstance(raw_stage, str) and raw_stage.upper() == stage.name:
        payload["stage_id"] = int(stage)
    try:
        actual = StageConfigRecord(**payload)
    except Exception as exc:
        raise H1StagePolicyReplayError(
            f"{stage.name}同帧StageConfig无效: {exc}") from exc
    if actual != expected:
        raise H1StagePolicyReplayError(
            f"{stage.name}同帧StageConfig与锁定RangingProfile不一致")
    return actual


def _ctypes_json(value: Any) -> Any:
    """把公共 C 固定 ABI 结果转成页面可追溯的普通 JSON。"""

    if isinstance(value, ctypes.Structure):
        return {name: _ctypes_json(getattr(value, name)) for name, *_ in value._fields_}
    if isinstance(value, ctypes.Array):
        return [_ctypes_json(item) for item in value]
    if isinstance(value, ctypes._SimpleCData):
        return value.value
    return value


def _bundle(group: Mapping[str, Any], profile: ProfileContent,
            runtime: abi12.Abi12Runtime, session_id: int,
            reflectance: float, *, strict_same_frame: bool = False
            ) -> FrameBundleRecord:
    if strict_same_frame:
        rows = group.get("stages")
        if not isinstance(rows, Mapping) or set(rows) != {0, 1, 2}:
            raise H1StagePolicyReplayError("正式回归缺完整S0/S1/S2原子组")
        snapshots = {str(rows[index].get("frame_bundle_json") or "") for index in range(3)}
        digests = {str(rows[index].get("frame_bundle_sha256") or "").upper() for index in range(3)}
        if len(snapshots) != 1 or not next(iter(snapshots)):
            raise H1StagePolicyReplayError("三段缺同一FrameBundle快照或快照不一致")
        if len(digests) != 1 or not next(iter(digests)):
            raise H1StagePolicyReplayError("三段缺同一FrameBundle SHA-256或摘要不一致")
        snapshot_json = next(iter(snapshots))
        actual_digest = hashlib.sha256(snapshot_json.encode("utf-8")).hexdigest().upper()
        if actual_digest != next(iter(digests)):
            raise H1StagePolicyReplayError("FrameBundle SHA-256校验失败")
        try:
            restored = frame_bundle_from_manifest(json.loads(snapshot_json))
        except Exception as exc:
            raise H1StagePolicyReplayError(f"FrameBundle快照无法恢复: {exc}") from exc
        if restored.profile_hash.upper() != profile.content_sha256.upper():
            raise H1StagePolicyReplayError("FrameBundle与锁定RangingProfile身份不一致")
        if restored.bundle_status is not BundleStatus.COMMITTED:
            raise H1StagePolicyReplayError("FrameBundle不是COMMITTED原子事务")
        repeat_key = str(group.get("repeat_key") or "")
        expected_group_tag = f"TCF1:{restored.truth_group_id}:{restored.repeat_id}"
        if repeat_key != expected_group_tag:
            raise H1StagePolicyReplayError(
                "FrameBundle truth_group/repeat与数据库原子组身份不一致")
        slot_map = restored.slot_map()
        for stage in StageId:
            row = rows[int(stage)]
            slot = slot_map.get(stage)
            if slot is None or slot.frame is None:
                raise H1StagePolicyReplayError(f"FrameBundle缺{stage.name}原始帧")
            frame = slot.frame
            expected = profile.stage_configs[int(stage)].stage_config
            if frame.stage_config != expected:
                raise H1StagePolicyReplayError(
                    f"{stage.name}同帧StageConfig与锁定RangingProfile不一致")
            if tuple(frame.wave_u16) != _wave(row):
                raise H1StagePolicyReplayError(f"{stage.name}行波形与FrameEnvelope不一致")
            if int(frame.actual_accumulation) != _integer(row, "add_num_wave", 1, 0xFFFFFFFF):
                raise H1StagePolicyReplayError(f"{stage.name}实际累加与FrameEnvelope不一致")
            if profile.product_mode is ProductMode.FREQUENCY_TUNED and (
                frame.actual_frequency_control_code != _integer(row, "freq_raw", 0, 0xFFFF)
            ):
                raise H1StagePolicyReplayError(f"{stage.name}频率控制码与FrameEnvelope不一致")
            if str(row.get("stage_config_hash") or "").upper() != frame.stage_config.stage_config_hash.upper():
                raise H1StagePolicyReplayError(f"{stage.name}StageConfig索引身份不一致")
            if str(row.get("profile_hash") or "").upper() != restored.profile_hash.upper():
                raise H1StagePolicyReplayError(f"{stage.name}Profile索引身份不一致")
        return restored

    position, repeat_id = int(group["position_mm"]), str(group["repeat_key"])
    truth_id = f"H1-S{session_id}-P{position}-R{repeat_id}"
    experiment = f"H1-STAGE-POLICY-{session_id}"
    hardware = _sha({"profile": profile.content_sha256, "session": session_id})
    version = VersionChain(
        "I2-HISTORY-H1", f"SESSION-{session_id}", "PROFILE-BORROWED",
        "UNKNOWN", "UNKNOWN", "H1-U16BE-V1", "UNIFIED-H1-V1",
        str(runtime.identity.get("abi_version", 12)),
        str(runtime.identity["dll_sha256"]),
    )
    slots = []
    for stage in StageId:
        row = group["stages"][int(stage)]
        wave = _wave(row)
        expected_config = profile.stage_configs[int(stage)].stage_config
        config = (
            _strict_stage_config(row, stage, expected_config)
            if strict_same_frame else expected_config
        )
        if strict_same_frame:
            observed_profile = str(
                row.get("profile_hash") or row.get("profile_sha256") or
                row.get("acquisition_profile_hash") or ""
            ).strip().upper()
            if observed_profile != profile.content_sha256.upper():
                raise H1StagePolicyReplayError(
                    f"{stage.name}同帧Profile身份缺失或与锁定Profile不一致")
        record_id = _integer(row, "id", 1, 0xFFFFFFFF)
        code = _integer(row, "freq_raw", 0, 0xFFFF)
        packed = struct.pack(f">{len(wave)}H", *wave)
        frame = FrameEnvelopeRecord(
            FRAME_SCHEMA_VERSION, experiment, "H1-STAGE-POLICY-V1", truth_id,
            f"H1-ROW-{record_id}-{stage.name}", record_id, repeat_id,
            DatasetRole.DIAGNOSTIC, SourceKind.DB_IMPORT, hardware,
            profile.content_sha256, version, config, True, "H1_DIAGNOSTIC",
            "BEST", "NORMAL", WaveformSemantics.RAW_SUM,
            MetadataPrefixLayout.NONE,
            _integer(row, "add_num_wave", 1, 0xFFFFFFFF), None,
            code if profile.product_mode is ProductMode.FREQUENCY_TUNED else None,
            wave, zlib.crc32(packed) & 0xFFFFFFFF, True, position, reflectance,
            25_000, {"record_id": str(record_id),
                     "evidence": H1_EVIDENCE_SCOPE},
            config.ld_setpoint_mv, config.apd_setpoint_mv,
            config.sample_window_start_bins, config.physical_bin_offset_q16,
            config.delay_q16_bins, 0,
        )
        slots.append(StageSlot(stage, SlotStatus.CAPTURED, frame))
    return FrameBundleRecord(
        FRAME_SCHEMA_VERSION, experiment, truth_id, repeat_id,
        DatasetRole.DIAGNOSTIC, hardware, profile.content_sha256,
        BundleStatus.COMMITTED, tuple(slots))


def _features(value: abi12.TofStagePolicyInput) -> dict[str, int]:
    names = (
        "feature_valid_mask", "height_adc", "snr_norm_q16",
        "width_energy_norm_q16", "frequency_raw",
        "stability_norm_q16", "signal_state", "model_coverage",
        "distance_valid", "output_range_valid", "target_valid",
        "online_usable", "upstream_reason",
    )
    return {name: int(getattr(value, name)) for name in names}


def _q16_to_uint(value: int) -> int:
    """把非负单次 Q16 事实四舍五入为整数 ADC，不施加 195 上限。"""
    return (max(0, int(value)) + 0x8000) >> 16


def _analyze(
    runtime: abi12.Abi12Runtime,
    profile: ProfileContent,
    bundles: Sequence[FrameBundleRecord],
    *, runtime_profile: Any | None = None,
) -> tuple[Any, dict[StageId, list[dict[str, Any]]]]:
    """把每张原始三段波形送入同一公共C，保留原生输出与证明。"""
    handle = (materialize_runtime_profile(profile)
              if runtime_profile is None else runtime_profile)
    output = {stage: [] for stage in StageId}
    for bundle in bundles:
        for stage in StageId:
            raw = marshal_database_frame_bundle(
                bundle, stage, profile=handle, runtime=runtime)
            canonical = runtime.canonicalize(raw)
            accumulator = runtime.reset_accumulator(handle, int(stage))
            pipeline = runtime.analyze_stage(
                canonical, handle, accumulator, execution_mode=0,
                target_mode=0, retry_count=0, environment_mask=None)
            proof = runtime.verify_native_pipeline_proof(
                pipeline, frame=canonical, profile=handle,
                accum_context=accumulator, execution_mode=0, target_mode=0,
                retry_count=0, environment_mask=None)
            frame = bundle.slot_map()[stage].frame
            if frame is None:
                raise H1StagePolicyReplayError("完整组内部缺帧")
            # FrameBundle在SQLite提交前已经冻结，因此不能伪造尚不存在的
            # 自增record_id。页面优先显示既有数据库标签；新采原子事务没有
            # 该标签时使用同帧capture_id，仍可稳定追溯到原始波形。
            record_id = str(frame.labels.get("record_id") or frame.capture_id)
            policy_input = pipeline.raw_output.policy_input
            selected = pipeline.raw_output.analysis.selected_target
            candidate = selected.candidate
            peak_level_adc = _q16_to_uint(candidate.peak_value_q16) if selected.valid else 0
            height_adc = int(policy_input.height_adc)
            output[stage].append({
                "stage_id": stage.name,
                "position_mm": int(frame.truth_mm), "repeat_id": bundle.repeat_id,
                "truth_group_id": bundle.truth_group_id,
                "capture_id": frame.capture_id,
                "record_id": record_id,
                "policy_input": policy_input,
                # 首次公共C分析的标准帧和Pipeline输出在候选回放中复用；
                # 候选只改变StagePolicy门限，不得再次执行波形处理链。
                "canonical": canonical,
                "pipeline": pipeline, "features": _features(policy_input),
                "pipeline_status": int(pipeline.status),
                "pipeline_reason": int(pipeline.reason),
                "peak_level_adc": peak_level_adc,
                "noise_level_adc": max(0, peak_level_adc - height_adc),
                "height_adc": height_adc,
                "saturation_observed": bool(
                    int(candidate.quality_flags) &
                    abi12.TOF_CANDIDATE_QUALITY_LEGACY_SATURATION_OBSERVED
                ) if selected.valid else False,
                "freq_raw": int(frame.actual_frequency_control_code or 0),
                "terminal_frame": proof.is_terminal_frame,
                "native_pipeline_proof_sha256": proof.proof_sha256,
                "modules": {
                    "wave": _ctypes_json(pipeline.raw_output.analysis.wave),
                    "signal": {
                        "signal_state": int(pipeline.raw_output.analysis.signal_state),
                        "online_usable": int(pipeline.raw_output.analysis.online_usable),
                        "reason": int(pipeline.raw_output.analysis.reason),
                    },
                    "target": _ctypes_json(
                        pipeline.raw_output.analysis.selected_target),
                    "distance": _ctypes_json(pipeline.raw_output.analysis.distance),
                    "stage_policy_input": _ctypes_json(
                        pipeline.raw_output.policy_input),
                },
            })
    return handle, output


def _analyze_batched(
    runtime: abi12.Abi12Runtime,
    profile: ProfileContent,
    bundles: Sequence[FrameBundleRecord],
) -> tuple[Any, dict[StageId, list[dict[str, Any]]]]:
    """一次校验锁定Profile后处理整批帧，公共C逐帧语义保持不变。"""

    handle = materialize_runtime_profile(profile)
    with handle.readonly_batch():
        return _analyze(runtime, profile, bundles, runtime_profile=handle)


def _independent_gate_candidates(
    analyzed: Mapping[StageId, Sequence[Mapping[str, Any]]],
    request: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """从公共 C 波形结果提取三条高度/频率诊断边界。

    高度门取锚点全部重复中的最小值，保证锚点重复仍落在当前段覆盖侧；
    频率边界取重复中位数，再按已冻结规则增加 10% 数值冗余。锚点任一
    重复不能被公共C识别为可测时，本条门失败关闭，禁止用距离标签补造。
    """

    specs = {str(item["stage_id"]): item for item in request["stages"]}
    boundaries = (
        ("S0_ACCEPT_TO_S1", StageId.S0, int(specs["S0"]["anchor_mm"])),
        # S0直跳S2从28m交接锚点提取；28m到30m仍由S1形成冗余覆盖，
        # 因而在线可按实际特征选择直达S2或先经S1，不能写入距离判断。
        ("S0_DIRECT_TO_S2", StageId.S0, int(specs["S1"]["anchor_mm"])),
        ("S1_ACCEPT_TO_S2", StageId.S1, int(specs["S1"]["anchor_mm"])),
    )
    candidates: list[dict[str, Any]] = []
    for boundary_id, stage, position_mm in boundaries:
        frames = [
            item for item in analyzed[stage]
            if int(item["position_mm"]) == position_mm
        ]
        if not frames:
            candidates.append({
                "boundary_id": boundary_id, "stage_id": stage.name,
                "planned_mm": position_mm, "status": "MISSING_BOUNDARY_WAVEFORM",
                "training_ready": False, "release_eligible": False,
                "reason": "公共C结果中没有该锚点的原始波形重复。",
            })
            continue
        prediction_boundary = boundary_id == "S0_DIRECT_TO_S2"
        invalid_frames = [
            item for item in frames
            if not (
                _frame_has_stage_policy_features(item)
                if prediction_boundary else _frame_is_measurable(item)
            )
        ]
        if invalid_frames:
            candidates.append({
                "boundary_id": boundary_id, "stage_id": stage.name,
                "planned_mm": position_mm, "status": "ANCHOR_NOT_MEASURABLE",
                "training_ready": False, "release_eligible": False,
                "record_ids": [str(item["record_id"]) for item in invalid_frames],
                "reason": (
                    "S0预测锚点经公共C后缺完整height_adc/freq_raw，禁止提取直跳门。"
                    if prediction_boundary else
                    "锚点原始波形经公共C后存在不可测重复，禁止提取门限。"
                ),
            })
            continue
        height_values = [int(item["height_adc"]) for item in frames]
        frequency_values = [int(item["freq_raw"]) for item in frames]
        frequency_boundary = int(statistics.median(frequency_values))
        # 纯整数上取整，避免12000 * 1.10的二进制浮点误差产生13201。
        frequency_gate = (frequency_boundary * 110 + 99) // 100
        # 接受边界的锚点本身必须留在当前段，故使用严格小于门配合
        # 重复最小值。S0预测直跳边界相反：最弱锚点已经代表极弱侧，
        # 整数门增加一格，使等于该最小值的样本能够命中直跳S2。
        height_gate = min(height_values) + (1 if prediction_boundary else 0)
        candidates.append({
            "boundary_id": boundary_id, "stage_id": stage.name,
            "planned_mm": position_mm, "history_mm": position_mm,
            "status": "H1_CANDIDATE_ONLY",
            "candidate_source": "PUBLIC_C_RAW_WAVEFORM_ANALYSIS",
            "height_gate_adc": height_gate,
            "height_adc_range": [min(height_values), max(height_values)],
            "height_rule": ("MIN_REPEAT_PLUS_ONE_FOR_PREDICTION_BOUNDARY"
                            if prediction_boundary else
                            "MIN_REPEAT_AT_ACCEPT_BOUNDARY"),
            "freq_boundary_raw": frequency_boundary,
            "freq_raw_range": [min(frequency_values), max(frequency_values)],
            "freq_redundancy_percent": 10,
            "freq_gate_raw": frequency_gate,
            "freq_rule": "BOUNDARY_PLUS_10_PERCENT_NUMERIC",
            "support_sample_count": len(frames),
            "record_ids": [str(item["record_id"]) for item in frames],
            "repeat_ids": [str(item["repeat_id"]) for item in frames],
            "online_inputs": ["height_adc", "freq_raw"],
            "distance_and_reflectance_role": "OFFLINE_LABEL_ONLY",
            "boundary_input_semantics": (
                "PUBLIC_C_PREDICTION_FEATURES" if prediction_boundary else
                "PUBLIC_C_MEASURABLE_TARGET"
            ),
            "training_ready": False, "release_eligible": False,
            "candidate_profile_ready": True,
            "reason": (
                "原始波形已由统一公共C处理；字段可装入STG2诊断候选并"
                "递归回放，但H1历史身份不完整，永久禁止正式发布。"
            ),
        })
    return candidates


def _frame_is_measurable(item: Mapping[str, Any]) -> bool:
    """覆盖门只确认公共C识别真实信号并输出有效距离，不评价距离精度。"""

    value = item["policy_input"]
    return bool(
        int(item["pipeline_status"]) == 0
        and value.processing_complete
        and value.waveform_complete
        and value.online_usable
        and value.target_valid
        and value.model_coverage
        and value.distance_valid
        and value.output_range_valid
    )


def _coverage_gate(
    analyzed: Mapping[StageId, Sequence[Mapping[str, Any]]],
    request: Mapping[str, Any],
) -> dict[str, Any]:
    """先验证锚点和冗余点，再依据覆盖不足、过宽或过强给出LD动作。"""

    specs = {str(item["stage_id"]): item for item in request["stages"]}
    required = (
        (StageId.S0, int(specs["S0"]["anchor_mm"]), "ANCHOR"),
        (StageId.S0, int(specs["S0"]["interval_end_mm"]), "REDUNDANCY"),
        (StageId.S1, int(specs["S1"]["anchor_mm"]), "ANCHOR"),
        (StageId.S1, int(specs["S1"]["interval_end_mm"]), "REDUNDANCY"),
        (StageId.S2, int(specs["S2"]["anchor_mm"]), "ANCHOR"),
    )
    checks: list[dict[str, Any]] = []
    required_frames = {stage: [] for stage in StageId}
    stage_pass = {stage: True for stage in StageId}
    for stage, position_mm, role in required:
        frames = [
            item for item in analyzed[stage]
            if int(item["position_mm"]) == position_mm
        ]
        required_frames[stage].extend(frames)
        rows = []
        for item in frames:
            distance = item["pipeline"].raw_output.analysis.distance
            measurable = _frame_is_measurable(item)
            rows.append({
                "repeat_id": str(item["repeat_id"]),
                "record_id": str(item["record_id"]),
                "measurable": measurable,
                "height_adc": int(item["height_adc"]),
                "peak_level_adc": int(item["peak_level_adc"]),
                "freq_raw": int(item["freq_raw"]),
                "saturation_observed": bool(item["saturation_observed"]),
                "distance_valid": bool(distance.distance_valid),
                "distance_mm": (
                    int(distance.solved_distance_mm)
                    if bool(distance.distance_valid) else None
                ),
                "pipeline_reason": int(item["pipeline_reason"]),
            })
        passed = bool(rows) and all(row["measurable"] for row in rows)
        stage_pass[stage] = stage_pass[stage] and passed
        checks.append({
            "stage_id": stage.name,
            "role": role,
            "position_mm": position_mm,
            "repeat_count": len(rows),
            "measurable_count": sum(row["measurable"] for row in rows),
            "passed": passed,
            "frames": rows,
        })

    # 越过冗余终点后仍可识别只说明存在继续衰减的信号梯度，不能单凭
    # “可识别”直接判覆盖过宽。只有独立高度/频率门无法分离动作区域时，
    # 才把该事实升级为降LD任务。
    overreach_probe = {
        StageId.S0: int(specs["S1"]["anchor_mm"]),
        StageId.S1: int(specs["S2"]["anchor_mm"]),
    }
    stages = []
    for stage in StageId:
        stage_frames = list(analyzed[stage])
        too_high = any(
            bool(item["saturation_observed"])
            or int(item["peak_level_adc"]) >= 195
            for item in required_frames[stage]
        )
        probe_mm = overreach_probe.get(stage)
        probe_frames = [] if probe_mm is None else [
            item for item in stage_frames
            if int(item["position_mm"]) == probe_mm
        ]
        extension_observed = bool(probe_frames) and all(
            _frame_is_measurable(item) for item in probe_frames
        )
        if not stage_pass[stage]:
            action = (
                "S2_FIXED_HARDWARE_GAP"
                if stage is StageId.S2 else "INCREASE_LD_AND_RECAPTURE"
            )
        elif too_high:
            action = (
                "S2_FIXED_REVIEW_SIGNAL_RANGE"
                if stage is StageId.S2 else "DECREASE_LD_AND_RECAPTURE"
            )
        else:
            action = "KEEP_LD"
        stages.append({
            "stage_id": stage.name,
            "anchor_redundancy_pass": stage_pass[stage],
            "too_high": too_high,
            "coverage_extension_observed": extension_observed,
            "over_coverage": False,
            "overcoverage_status": "DEFER_TO_INDEPENDENT_GATE_SEPARABILITY",
            "overreach_probe_mm": probe_mm,
            "ld_action": action,
        })
    hardware_ready = all(item["ld_action"] == "KEEP_LD" for item in stages)
    return _plain_json_value({
        "semantics": "PUBLIC_C_SIGNAL_AND_VALID_DISTANCE_ONLY",
        "distance_accuracy_checked": False,
        "checks": checks,
        "stages": stages,
        "coverage_pass": all(stage_pass.values()),
        "hardware_ready_for_thresholds": hardware_ready,
        "threshold_extraction_allowed": hardware_ready,
    })


def _expected_action(stage: StageId, position_mm: int,
                     request: Mapping[str, Any]) -> StagePolicyAction:
    """用12米、28米锚点和30米冗余终点验收动作，真值不进入在线输入。

    十四米与三十米先验证当前段仍能正常测距。S0在十二米锚点之后
    交给S1，越过三十米冗余终点后直达S2；S1在二十八米锚点之后按
    实际特征交接S2。锚点及冗余区允许当前段继续承接，避免覆盖断层。
    """
    specs = {str(item["stage_id"]): item for item in request["stages"]}
    s0_anchor = int(specs["S0"]["anchor_mm"])
    s1_anchor = int(specs["S1"]["anchor_mm"])
    # S1的30m冗余终点是S0直跳S2的交接位置；28m到30m仍允许先经S1。
    s0_direct_s2 = int(specs["S1"]["anchor_mm"])
    if stage is StageId.S0:
        if position_mm <= s0_anchor:
            return StagePolicyAction.ACCEPT
        return (StagePolicyAction.GOTO_S2 if position_mm >= s0_direct_s2
                else StagePolicyAction.GOTO_S1)
    if stage is StageId.S1:
        return (StagePolicyAction.ACCEPT if position_mm <= s1_anchor
                else StagePolicyAction.GOTO_S2)
    return StagePolicyAction.ACCEPT


def _candidate_profile(
    base: ProfileContent,
    gates: Sequence[Mapping[str, Any]],
    runtime: abi12.Abi12Runtime,
) -> tuple[ProfileContent, tuple[StagePolicyIndependentGatesDeltaPackage, ...]]:
    """把三条公共C字段边界装入唯一STG2候选和NEVER诊断Delta。"""

    by_id = {str(item["boundary_id"]): item for item in gates}
    required = ("S0_ACCEPT_TO_S1", "S0_DIRECT_TO_S2", "S1_ACCEPT_TO_S2")
    if any(key not in by_id or by_id[key].get("status") != "H1_CANDIDATE_ONLY"
           for key in required):
        raise H1StagePolicyReplayError("三条STG2锚点字段没有全部就绪")
    version = base.profile_version + 1
    tuned = base.product_mode is ProductMode.FREQUENCY_TUNED
    blocks: dict[StageId, CanonicalBlock] = {}
    stages = []
    for stage in StageId:
        source = base.stage_configs[int(stage)]
        runtime_block = next(
            block for block in source.parameter_blocks
            if block.section_id == "STAGE_RUNTIME"
        )
        config = replace(
            source.stage_config, stage_config_hash="A" * 64,
            profile_version=version,
        )
        config = bind_stage_config_canonical_hash(config, runtime_block.payload)
        old_policy = next(
            block for block in source.parameter_blocks
            if block.section_id == _STAGE_POLICY
        )
        payload = {
            "stage_id": int(stage),
            "max_retries": int(old_policy.payload["max_retries"]),
            "allowed_actions_mask": int(old_policy.payload["allowed_actions_mask"]),
            "policy_id": abi12.TOF_STAGE_POLICY_INDEPENDENT_GATES_V1,
            "policy_version": abi12.TOF_STAGE_POLICY_INDEPENDENT_GATES_V1_VERSION,
            "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
            "frequency_gate_enabled": tuned,
            "s0_to_s1_height_gate_adc": 0,
            "s0_to_s1_freq_gate_raw": 0,
            "s0_to_s2_height_gate_adc": 0,
            "s0_to_s2_freq_gate_raw": 0,
            "s1_to_s2_height_gate_adc": 0,
            "s1_to_s2_freq_gate_raw": 0,
        }
        if stage is StageId.S0:
            payload.update(
                s0_to_s1_height_gate_adc=int(by_id[required[0]]["height_gate_adc"]),
                s0_to_s1_freq_gate_raw=(int(by_id[required[0]]["freq_gate_raw"]) if tuned else 0),
                s0_to_s2_height_gate_adc=int(by_id[required[1]]["height_gate_adc"]),
                s0_to_s2_freq_gate_raw=(int(by_id[required[1]]["freq_gate_raw"]) if tuned else 0),
            )
        elif stage is StageId.S1:
            payload.update(
                s1_to_s2_height_gate_adc=int(by_id[required[2]]["height_gate_adc"]),
                s1_to_s2_freq_gate_raw=(int(by_id[required[2]]["freq_gate_raw"]) if tuned else 0),
            )
        block = CanonicalBlock(_STAGE_POLICY, 1, payload)
        blocks[stage] = block
        stages.append(StageProfileConfig(
            config, source.enabled_feature_mask,
            _replace_block(source, _STAGE_POLICY, block),
        ))
    candidate = ProfileContent(
        base.versions, version, base.product_mode, base.capability_mask,
        tuple(stages), base.models, base.global_blocks,
        ProfileProvenanceScope.SYNTHETIC, ProfileReleasePolicy.NEVER,
    )
    base_handle = materialize_runtime_profile(base)
    deltas = tuple(
        StagePolicyIndependentGatesDeltaPackage(
            versions=base.versions,
            baseline=Abi12BaselineIdentity(
                profile_hash=base.content_sha256,
                profile_version=base.profile_version,
                runtime_graph_sha256=base_handle.runtime_profile_graph_sha256,
                target_policy_sha256=stage_policy_runtime_sha256(
                    base_handle.ctypes_profile, int(stage)),
            ),
            target_stage=stage,
            applied_profile_version=version,
            replacement_independent_gates=blocks[stage],
            public_c_sha256=str(runtime.identity["dll_sha256"]),
        )
        for stage in (StageId.S0, StageId.S1)
    )
    return candidate, deltas


def _frame_has_stage_policy_features(item: Mapping[str, Any]) -> bool:
    """S0预测距只要求公共C完成处理并输出强度、频率两个在线事实。"""

    value = item["policy_input"]
    required = FEATURE_STRENGTH | FEATURE_FREQUENCY_POSITION
    return bool(
        int(item["pipeline_status"]) == 0
        and value.processing_complete
        and (int(value.feature_valid_mask) & required) == required
        and int(value.height_adc) > 0
        and int(value.frequency_raw) > 0
    )


def _candidate_bundle(source: FrameBundleRecord,
                      profile: ProfileContent) -> FrameBundleRecord:
    slots = []
    for stage in StageId:
        frame = source.slot_map()[stage].frame
        if frame is None:
            raise H1StagePolicyReplayError("候选回放缺原始三段帧")
        config = profile.stage_configs[int(stage)].stage_config
        slots.append(StageSlot(stage, SlotStatus.CAPTURED, replace(
            frame, profile_hash=profile.content_sha256, stage_config=config,
            actual_window_bins=config.sample_window_start_bins,
            actual_coordinate_offset_q16=config.physical_bin_offset_q16,
            actual_delay_q16=config.delay_q16_bins)))
    return replace(source, profile_hash=profile.content_sha256,
                   slots=tuple(slots))


def _rebind_cached_pipeline(cached: Mapping[str, Any],
                            candidate_handle: Any) -> Any:
    """只重绑定候选Profile身份，不重复执行候选无关的公共分析链。

    三条候选门限只属于StagePolicy参数块；WaveProcess、SignalJudge、
    DistanceSolver及其原生证明仍来自首次完整公共C分析。Controller会用
    候选Profile内的唯一策略重新调用tof_decide_stage。
    """

    source = cached["pipeline"]
    raw = source.raw_output
    rebound = type(raw).from_buffer_copy(bytes(raw))
    profile = candidate_handle.ctypes_profile
    rebound.profile_version = int(profile.profile_version)
    for index, value in enumerate(bytes(profile.profile_hash)):
        rebound.profile_hash[index] = value
    return replace(source, raw_output=rebound)


def _recursive(runtime: abi12.Abi12Runtime, candidate: ProfileContent,
               bundles: Sequence[FrameBundleRecord], *, remap_profile: bool = True,
               runtime_profile: Any | None = None,
               analyzed: Mapping[StageId, Sequence[Mapping[str, Any]]] | None = None,
               ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """只按公共Controller当前阶段提交同组波形，禁止Python手工拼接路径。"""
    handle = (materialize_runtime_profile(candidate)
              if runtime_profile is None else runtime_profile)
    analyzed_index = {}
    if analyzed is not None:
        analyzed_index = {
            (str(item.get("truth_group_id")), str(item.get("repeat_id")), int(stage)): item
            for stage, items in analyzed.items() for item in items
        }
    rows, counts = [], {}
    for source in bundles:
        bundle = _candidate_bundle(source, candidate) if remap_profile else source
        controller, snapshot = runtime.controller_reset(handle, ReplayOptions())
        accumulators: dict[int, Any] = {}
        consumed_stages: set[int] = set()
        current_frame = None
        pending_decision = None
        trace: list[dict[str, Any]] = []
        elapsed_ms = 0
        host_steps = 0
        while snapshot.state is not ControllerState.DONE:
            elapsed_ms += 1
            host_steps += 1
            if host_steps > 64:
                raise H1StagePolicyReplayError("公共Controller超过H1单组步数预算")
            if snapshot.state in (ControllerState.INIT, ControllerState.DISPATCH,
                                  ControllerState.FINALIZE):
                snapshot = runtime.controller_step(
                    controller, ControllerEvent.ADVANCE, elapsed_ms)
                continue
            stage = int(snapshot.current_stage)
            if stage not in (0, 1, 2):
                raise H1StagePolicyReplayError("公共Controller请求非法阶段")
            if snapshot.state is ControllerState.STAGE_PREPARE:
                accumulators[stage] = runtime.reset_accumulator(handle, stage)
                current_frame = None
                pending_decision = None
                snapshot = runtime.controller_step(
                    controller, ControllerEvent.STAGE_PREPARED, elapsed_ms)
                continue
            if snapshot.state is ControllerState.STAGE_ACQUIRE:
                if stage in consumed_stages:
                    raise H1StagePolicyReplayError(
                        f"DATA_MISSING: 同组S{stage}只有一帧，禁止重试时复用")
                cached = analyzed_index.get((str(bundle.truth_group_id), str(bundle.repeat_id), stage))
                if cached is not None and not remap_profile:
                    current_frame = cached["canonical"]
                else:
                    raw = marshal_database_frame_bundle(
                        bundle, StageId(stage), profile=handle, runtime=runtime)
                    current_frame = runtime.canonicalize(raw)
                consumed_stages.add(stage)
                snapshot = runtime.controller_step(
                    controller, ControllerEvent.FRAME_ACQUIRED, elapsed_ms,
                    frame=current_frame)
                continue
            if snapshot.state is ControllerState.STAGE_ANALYZE:
                if current_frame is None or stage not in accumulators:
                    raise H1StagePolicyReplayError(
                        "Controller分析态缺当前帧或累加上下文")
                cached = analyzed_index.get((str(bundle.truth_group_id), str(bundle.repeat_id), stage))
                if cached is not None:
                    # Pipeline已由首次公共C完整分析；这里只重算候选门限决策。
                    pipeline = (cached["pipeline"] if not remap_profile else
                                _rebind_cached_pipeline(cached, handle))
                else:
                    pipeline = runtime.analyze_stage(
                        current_frame, handle, accumulators[stage], execution_mode=0,
                        target_mode=0, retry_count=int(snapshot.retry_count),
                        environment_mask=None)
                if int(pipeline.status) != 0:
                    source_frame = bundle.slot_map()[StageId(stage)].frame
                    source_record = (
                        "UNKNOWN"
                        if source_frame is None
                        else str(
                            source_frame.labels.get("record_id")
                            or source_frame.capture_id
                        )
                    )
                    raise H1StagePolicyReplayError(
                        "公共Pipeline失败: "
                        f"truth_group_id={bundle.truth_group_id}, "
                        f"position_mm={bundle.slots[0].frame.truth_mm}, "
                        f"repeat_id={bundle.repeat_id}, stage=S{stage}, "
                        f"record_id={source_record}, status={pipeline.status}"
                    )
                if pipeline.accumulation_updated:
                    accumulators[stage] = pipeline.next_accum_context
                proof_sha = (cached or {}).get("native_pipeline_proof_sha256")
                if proof_sha:
                    proof = type("_Proof", (), {"proof_sha256": proof_sha})()
                else:
                    proof = runtime.verify_native_pipeline_proof(
                        pipeline, frame=current_frame, profile=handle)
                decision = runtime.decide_stage(
                    pipeline.raw_output.policy_input, handle, stage)
                pending_decision = {
                    "stage_id": f"S{stage}", "status": int(decision.status),
                    "action": int(decision.action),
                    "action_name": StagePolicyAction(int(decision.action)).name,
                    "reason": int(decision.reason),
                    "height_adc": int(pipeline.raw_output.policy_input.height_adc),
                    "freq_raw": int(pipeline.raw_output.policy_input.frequency_raw),
                    "used_feature_mask": int(decision.used_feature_mask),
                    "missing_feature_mask": int(decision.missing_feature_mask),
                    "native_pipeline_proof_sha256": proof.proof_sha256,
                }
                snapshot = runtime.controller_step(
                    controller, ControllerEvent.ANALYSIS_READY, elapsed_ms,
                    pipeline=pipeline)
                continue
            if snapshot.state is ControllerState.STAGE_DECIDE:
                if pending_decision is None:
                    raise H1StagePolicyReplayError(
                        "Controller决策态缺公共策略事实")
                snapshot = runtime.controller_step(
                    controller, ControllerEvent.ADVANCE, elapsed_ms)
                if int(snapshot.action) != int(pending_decision["action"]):
                    raise H1StagePolicyReplayError(
                        "Controller动作与公共策略输出不一致")
                trace.append(pending_decision)
                pending_decision = None
                continue
            raise H1StagePolicyReplayError(
                f"公共Controller进入未支持状态: {snapshot.state}")
        native_trace = runtime.get_trace(controller)
        if int(native_trace.step_count) != len(trace):
            raise H1StagePolicyReplayError(
                "公共RangeTrace与决策路径长度不一致")
        path = ">".join(f"{item['stage_id']}:{item['action_name']}"
                        for item in trace)
        counts[path] = counts.get(path, 0) + 1
        rows.append({
            "truth_group_id": bundle.truth_group_id,
            "repeat_id": bundle.repeat_id,
            "position_mm": bundle.slots[0].frame.truth_mm,
            "would_path": path, "decision_trace": trace,
            "stage_consumption": {
                f"S{stage}": int(stage in consumed_stages) for stage in (0, 1, 2)
            },
            "controller_final_state": snapshot.state.name,
            "range_trace": _ctypes_json(native_trace),
        })
    return rows, {"status": "EXECUTED_BY_PUBLIC_C",
                  "sample_count": len(rows), "path_counts": counts}


def _recursive_batched(
    runtime: abi12.Abi12Runtime,
    candidate: ProfileContent,
    bundles: Sequence[FrameBundleRecord],
    *,
    remap_profile: bool = True,
    analyzed: Mapping[StageId, Sequence[Mapping[str, Any]]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """在同一只读Profile会话内执行全部Controller组，避免逐步重复验签。"""

    handle = materialize_runtime_profile(candidate)
    with handle.readonly_batch():
        return _recursive(
            runtime, candidate, bundles, remap_profile=remap_profile,
            runtime_profile=handle, analyzed=analyzed,
        )


def _mismatch_summary(rows: Sequence[Mapping[str, Any]],
                      request: Mapping[str, Any]) -> dict[str, Any]:
    """按离线距离标签核对公共Controller动作，标签绝不进入在线输入。"""
    mismatch_groups, decision_mismatches = [], 0
    for row in rows:
        position = int(row["position_mm"])
        trace = list(row["decision_trace"])
        issues = []
        expected_s0 = _expected_action(StageId.S0, position, request)
        actual_s0 = (StagePolicyAction(int(trace[0]["action"]))
                     if trace else None)
        specs = {str(item["stage_id"]): item for item in request["stages"]}
        s0_overlap_end = int(specs["S1"]["interval_end_mm"])
        s0_overlap_start = int(specs["S1"]["anchor_mm"])
        s0_overlap_ok = bool(
            s0_overlap_start <= position <= s0_overlap_end
            and actual_s0 in (StagePolicyAction.GOTO_S1, StagePolicyAction.GOTO_S2)
        )
        if actual_s0 is not expected_s0 and not s0_overlap_ok:
            issues.append({"stage_id": "S0",
                           "expected": expected_s0.name,
                           "actual": None if actual_s0 is None else actual_s0.name})
        if actual_s0 is StagePolicyAction.GOTO_S1 and (
            expected_s0 is StagePolicyAction.GOTO_S1 or s0_overlap_ok
        ):
            s1_step = next((item for item in trace
                            if item["stage_id"] == "S1"), None)
            expected_s1 = _expected_action(StageId.S1, position, request)
            actual_s1 = (None if s1_step is None else
                         StagePolicyAction(int(s1_step["action"])))
            # 28m锚点到30m冗余终点是S1/S2重叠覆盖区。这里验证的是
            # S1仍可测且策略能按波形特征交接，ACCEPT和GOTO_S2均合法；
            # 只有越过冗余终点仍不后跳，才属于真正动作不一致。
            s1_anchor = int(specs["S1"]["anchor_mm"])
            s1_overlap_end = int(specs["S1"]["interval_end_mm"])
            s1_overlap_ok = bool(
                s1_anchor < position <= s1_overlap_end
                and actual_s1 in (StagePolicyAction.ACCEPT,
                                  StagePolicyAction.GOTO_S2)
            )
            if actual_s1 is not expected_s1 and not s1_overlap_ok:
                issues.append({"stage_id": "S1",
                               "expected": expected_s1.name,
                               "actual": (None if actual_s1 is None
                                          else actual_s1.name)})
        if issues:
            decision_mismatches += len(issues)
            mismatch_groups.append({
                "truth_group_id": row["truth_group_id"],
                "position_mm": position, "issues": issues,
            })
    return {
        "group_count": len(rows),
        "mismatch_group_count": len(mismatch_groups),
        "decision_mismatch_count": decision_mismatches,
        "mismatch_groups": mismatch_groups,
    }


def run_h1_stage_policy_replay(*, source: Mapping[str, Any],
                               request: Mapping[str, Any],
                               complete_groups: Sequence[Mapping[str, Any]],
                               runtime: abi12.Abi12Runtime, session_id: int,
                               reflectance: float,
                               validation_complete_groups:
                                   Sequence[Mapping[str, Any]] = (),
                               validation_session_id: int | None = None,
                               strict_same_frame: bool = False,
                               frozen_candidate_profile:
                                   ProfileContent | None = None,
                               ) -> dict[str, Any]:
    """#271只训练并冻结候选；可选#272只复用候选做公共C验证。"""
    groups = tuple(complete_groups)
    if type(runtime) is not abi12.Abi12Runtime or not groups:
        raise H1StagePolicyReplayError("缺固定 Runtime 或完整三段组")
    validation_groups = tuple(validation_complete_groups)
    domain_groups = groups + validation_groups
    if frozen_candidate_profile is not None:
        if not isinstance(frozen_candidate_profile, ProfileContent):
            raise H1StagePolicyReplayError("冻结候选必须是完整ProfileContent")
        frozen_candidate_profile.assert_integrity()
        profile = frozen_candidate_profile
        authority = profile
        authority_source = "FROZEN_REVIEWED_STAGE_POLICY_PROFILE"
        assumptions = []
    else:
        authority, authority_source = _profile(
            source, allow_diagnostic_fallback=not strict_same_frame)
        if strict_same_frame:
            profile, assumptions = authority, []
        else:
            profile, assumptions = _derive_profile(
                authority, groups, frequency_domain_groups=domain_groups)
    bundles = tuple(_bundle(
        group, profile, runtime, session_id, reflectance,
        strict_same_frame=strict_same_frame)
                     for group in groups)
    _, analyzed = _analyze_batched(runtime, profile, bundles)
    # S2前部屏蔽固定为已确认的[0, 8)。不能仅凭某个强峰重复出现就扩大
    # 屏蔽范围；目标峰会随滑台距离移动，例如本批数据从bin 10/11移动
    # 到35m的bin 14，自动扩屏蔽会错误删除真实目标。
    s2_front_mask_bins = _S2_DEFAULT_FRONT_MASK_BINS
    coverage = _coverage_gate(analyzed, request)
    # 三条诊断边界只依赖公共C处理后的原始波形事实。S2饱和模型缺口会
    # 阻止最终Profile发布，但不能再清空S0/S1已经形成的独立字段候选。
    training = _independent_gate_candidates(analyzed, request)
    independent_gate_candidate_ready = (
        len(training) == 3
        and all(item.get("status") == "H1_CANDIDATE_ONLY" for item in training)
    )
    recursive, recursive_summary, candidate_manifest = [], {
        "status": "NOT_EXECUTED_BOUNDARY_DATA_INCOMPLETE",
        "sample_count": 0}, None
    candidate_deltas: list[dict[str, Any]] = []
    thresholds = {
        "status": ("H1_CANDIDATE_ONLY" if independent_gate_candidate_ready
                   else "H1_BOUNDARY_DATA_INCOMPLETE"),
        "public_c_independent_gate_abi": "ABI13_STG2_V1",
        "release_eligible": False,
        "parameters": training,
    }
    training_mismatch = None
    validation = {
        "status": "NOT_REQUESTED", "session_id": validation_session_id,
        "truth_group_count": 0, "frame_count": 0,
        "frames": [], "recursive_replay": [],
        "recursive_replay_summary": {"status": "NOT_REQUESTED"},
        "mismatch": None, "retrained": False,
    }
    if strict_same_frame and frozen_candidate_profile is None:
        recursive, recursive_summary = _recursive_batched(
            runtime, profile, bundles, remap_profile=False, analyzed=analyzed)
        controller_stage_consumption = {
            stage: sum(int(row["stage_consumption"].get(stage, 0)) for row in recursive)
            for stage in ("S0", "S1", "S2")
        }
        frames = [{key: value for key, value in item.items()
                   if key not in {"observation", "pipeline", "policy_input",
                                  "canonical"}}
                  for stage in StageId for item in analyzed[stage]]
        pipeline_stage_consumption = {
            stage.name: len(analyzed[stage]) for stage in StageId
        }
        strict_training = [
            {**item, "status": (
                "PUBLIC_C_FIELD_CANDIDATE"
                if item.get("status") == "H1_CANDIDATE_ONLY"
                else item.get("status")
            )}
            for item in training
        ]
        return _plain_json_value({
            "schema_version": H1_REPLAY_SCHEMA_VERSION,
            "status": "EXECUTED_STRICT_PUBLIC_C",
            "evidence_level": "D1_DESKTOP_PUBLIC_C",
            "claim_scope": "CONTROL_AND_INTERFACE_ONLY",
            "provenance_scope": "RECORDED_SAME_FRAME",
            "release_policy": "NEVER",
            "release_eligible": False,
            "runtime_identity": dict(runtime.identity),
            "authority_profile_source": authority_source,
            "authority_profile_sha256": authority.content_sha256,
            "diagnostic_profile": None,
            "diagnostic_assumptions": [],
            "truth_group_count": len(bundles),
            "frame_count": len(frames),
            "native_proof_count": sum(
                bool(item["native_pipeline_proof_sha256"]) for item in frames),
            "stage_consumption": pipeline_stage_consumption,
            "controller_stage_consumption": controller_stage_consumption,
            "frames": frames,
            "training": strict_training,
            "coverage_gate": coverage,
            "independent_gate_candidate_ready": independent_gate_candidate_ready,
            "final_profile_blocked": True,
            "final_profile_blockers": [
                "当前节点只验证上位机与公共C闭环，不发布Profile。"],
            "trained_thresholds": thresholds,
            "candidate_profile": None,
            "recursive_replay": recursive,
            "recursive_replay_summary": recursive_summary,
            "training_mismatch": None,
            "validation": validation,
            "s2_front_mask": {
                "public_c_candidate": None, "status": "FIXED_DEFAULT",
                "default_bins": 8, "effective_bins": s2_front_mask_bins,
                "static_mask_end_exclusive": s2_front_mask_bins,
                "first_search_bin": s2_front_mask_bins,
                "rule": "FIXED_VERIFIED_FRONT_MASK_0_TO_7",
            },
            "safety": {
                "read_only": True, "device_command_sent": False,
                "slipway_moved": False, "database_written": False,
                "flash_written": False,
            },
        })
    if frozen_candidate_profile is not None:
        recursive, recursive_summary = _recursive_batched(
            runtime, profile, bundles, remap_profile=False, analyzed=analyzed)
        candidate_manifest = profile.as_manifest()
        training_mismatch = _mismatch_summary(recursive, request)
        if validation_groups:
            if validation_session_id is None:
                raise H1StagePolicyReplayError(
                    "提供验证组时必须显式提供 validation_session_id")
            validation_bundles = tuple(
                _bundle(group, profile, runtime, validation_session_id,
                        reflectance) for group in validation_groups)
            _, validation_analyzed = _analyze_batched(
                runtime, profile, validation_bundles)
            validation_recursive, validation_summary = _recursive_batched(
                runtime, profile, validation_bundles, remap_profile=False,
                analyzed=validation_analyzed)
            validation_frames = [
                {key: value for key, value in item.items()
                 if key not in {"observation", "pipeline", "policy_input",
                                "canonical"}}
                for stage in StageId for item in validation_analyzed[stage]
            ]
            validation_mismatch = _mismatch_summary(
                validation_recursive, request)
            validation = {
                "status": "EXECUTED_WITH_FROZEN_REVIEW_CANDIDATE",
                "session_id": validation_session_id,
                "truth_group_count": len(validation_bundles),
                "frame_count": len(validation_frames),
                "frames": validation_frames,
                "recursive_replay": validation_recursive,
                "recursive_replay_summary": validation_summary,
                "mismatch": validation_mismatch,
                "candidate_gate": (
                    "VALIDATION_PASSED_H1"
                    if validation_mismatch["decision_mismatch_count"] == 0
                    else "VALIDATION_FAILED_H1_NO_RELEASE"
                ),
                "next_action": (
                    "KEEP_FROZEN_CANDIDATE"
                    if validation_mismatch["decision_mismatch_count"] == 0
                    else "REJECT_FROZEN_CANDIDATE"
                ),
                "candidate_profile_sha256": profile.content_sha256,
                "retrained": False,
            }
    elif independent_gate_candidate_ready:
        candidate, deltas = _candidate_profile(profile, training, runtime)
        recursive, recursive_summary = _recursive_batched(
            runtime, candidate, bundles, analyzed=analyzed)
        candidate_manifest = candidate.as_manifest()
        candidate_deltas = [delta.as_manifest() for delta in deltas]
        training_mismatch = _mismatch_summary(recursive, request)
        if validation_groups:
            if validation_session_id is None:
                raise H1StagePolicyReplayError(
                    "提供验证组时必须显式提供 validation_session_id")
            validation_bundles = tuple(
                _bundle(group, candidate, runtime, validation_session_id,
                        reflectance) for group in validation_groups)
            _, validation_analyzed = _analyze_batched(
                runtime, candidate, validation_bundles)
            validation_recursive, validation_summary = _recursive_batched(
                runtime, candidate, validation_bundles,
                analyzed=validation_analyzed)
            validation_frames = [
                {key: value for key, value in item.items()
                 if key not in {"observation", "pipeline", "policy_input",
                                "canonical"}}
                for stage in StageId for item in validation_analyzed[stage]
            ]
            validation_mismatch = _mismatch_summary(
                validation_recursive, request)
            validation = {
                "status": "EXECUTED_WITH_FROZEN_TRAINING_CANDIDATE",
                "session_id": validation_session_id,
                "truth_group_count": len(validation_bundles),
                "frame_count": len(validation_frames),
                "frames": validation_frames,
                "recursive_replay": validation_recursive,
                "recursive_replay_summary": validation_summary,
                "mismatch": validation_mismatch,
                "candidate_gate": (
                    "VALIDATION_PASSED_H1"
                    if validation_mismatch["decision_mismatch_count"] == 0
                    else "VALIDATION_FAILED_H1_NO_RELEASE"
                ),
                "next_action": (
                    "KEEP_FROZEN_CANDIDATE"
                    if validation_mismatch["decision_mismatch_count"] == 0
                    else "ADJUST_HARDWARE_AND_RECAPTURE_BOUNDARY_GROUPS"
                ),
                "candidate_profile_sha256": candidate.content_sha256,
                "retrained": False,
            }
    # 冻结审核分支直接复用传入的 Profile，不会创建重新训练用的 candidate
    # 局部变量；快照必须绑定本次实际回放的同一 Profile，避免输出阶段误报。
    snapshot_profile = profile if frozen_candidate_profile is not None else (
        candidate if candidate_manifest is not None else None
    )
    candidate_snapshot = (
        None if snapshot_profile is None else
        _plain_json_value(export_profile_snapshot(snapshot_profile))
    )
    frames = [{key: value for key, value in item.items()
               if key not in {"observation", "pipeline", "policy_input",
                              "canonical"}}
              for stage in StageId for item in analyzed[stage]]
    # Legacy i2 重建路径与严格同帧路径使用同一个页面准入合同。这里直接
    # 汇总公共 C Pipeline 的真实消费数量，不能让前端从帧数组或旧字段猜测。
    pipeline_stage_consumption = {
        stage.name: len(analyzed[stage]) for stage in StageId
    }
    controller_stage_consumption = {
        stage: sum(int(row["stage_consumption"].get(stage, 0)) for row in recursive)
        for stage in ("S0", "S1", "S2")
    }
    return _plain_json_value({
        "schema_version": H1_REPLAY_SCHEMA_VERSION,
        "status": ("EXECUTED_FROZEN_STG2_PUBLIC_C"
                   if frozen_candidate_profile is not None else "EXECUTED"),
        "evidence_level": H1_EVIDENCE_SCOPE, "claim_scope": H1_CLAIM_SCOPE,
        "provenance_scope": "SYNTHETIC", "release_policy": "NEVER",
        "release_eligible": False, "runtime_identity": dict(runtime.identity),
        "authority_profile_source": authority_source,
        "authority_profile_sha256": authority.content_sha256,
        "diagnostic_profile": profile.as_manifest(),
        "diagnostic_assumptions": assumptions,
        "truth_group_count": len(bundles), "frame_count": len(frames),
        "native_proof_count": sum(
            bool(item["native_pipeline_proof_sha256"]) for item in frames),
        "stage_consumption": pipeline_stage_consumption,
        "controller_stage_consumption": controller_stage_consumption,
        "frames": frames, "training": training,
        "coverage_gate": coverage,
        "independent_gate_candidate_ready": independent_gate_candidate_ready,
        "final_profile_blocked": True,
        "final_profile_blockers": [
            "H1历史数据缺完整同帧Profile/StageConfig，只能诊断。",
            *([] if coverage["coverage_pass"] else
              ["三段硬件覆盖未全部通过；S2缺口不影响三条诊断候选。"]),
        ],
        "s0_s1_winner_ready": independent_gate_candidate_ready,
        "s2_policy_status": "STG2_TERMINAL_NO_DOWNSTREAM_GATE",
        "trained_thresholds": thresholds,
        "candidate_profile": candidate_manifest,
        "candidate_profile_snapshot": candidate_snapshot,
        "candidate_delta_packages": candidate_deltas,
        "recursive_replay": recursive,
        "recursive_replay_summary": recursive_summary,
        "training_mismatch": training_mismatch,
        "validation": validation,
        "s2_front_mask": {"public_c_candidate": None,
                          "status": "H1_FIXED_DEFAULT",
                          "default_bins": 8,
                          "effective_bins": s2_front_mask_bins,
                          "static_mask_end_exclusive": s2_front_mask_bins,
                          "first_search_bin": s2_front_mask_bins,
                          "rule": "FIXED_VERIFIED_FRONT_MASK_0_TO_7"},
        "safety": {"read_only": True, "device_command_sent": False,
                   "slipway_moved": False, "database_written": False,
                   "flash_written": False},
    })


__all__ = ["H1_REPLAY_SCHEMA_VERSION", "H1StagePolicyReplayError",
           "run_h1_stage_policy_replay"]
