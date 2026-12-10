"""统一 ToF portable Trace Wire v2 的纯 Python 解码器。

本模块只校验并逐字段复制公共 C 已经编码的事实。它不会重新找峰、判真、
选择目标、计算距离、执行补偿或运行阶段策略。
"""

from __future__ import annotations

import copy
import hashlib
import struct
import zlib
from collections.abc import Mapping, Sequence
from typing import Any


TRACE_WIRE_MAGIC = 0x32574654
TRACE_WIRE_SCHEMA_VERSION = 2
TRACE_WIRE_HEADER_BYTES = 192
# Wire v2 的物理布局保持不变，但头部必须与当前公共C ABI13/Trace7一致。
TRACE_WIRE_ABI_VERSION = 13
TRACE_WIRE_CONTROLLER_TRACE_SCHEMA_VERSION = 7
TRACE_WIRE_ENVELOPE_SCHEMA_VERSION = 1
TRACE_WIRE_FLAG_PORTABLE_FIELDS = 1
TRACE_WIRE_MAX_CANDIDATES = 8

TRACE_WIRE_RECORD_FRAME = 1
TRACE_WIRE_RECORD_SESSION_END = 2

_LAYOUT_DESCRIPTOR = (
    b"TFW2;LE;H192;S8;F96;N108;W64+C104;Q12+Q40;"
    b"E116;T116;D48;P104;C20;R104;Z40"
)
TRACE_WIRE_LAYOUT_SIGNATURE_CRC32 = zlib.crc32(_LAYOUT_DESCRIPTOR) & 0xFFFFFFFF

_SECTION_SCHEMA_VERSION = 1
_SECTION_PREFIX_BYTES = 8
_CANDIDATE_BYTES = 104
_QUALITY_BYTES = 40
_FRAME_FIXED_PAYLOAD_BYTES = 868
_FRAME_PER_CANDIDATE_BYTES = 144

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

_FRAME_SECTION_LAYOUT = (
    (1, "FrameCanonicalizer", 96),
    (2, "NearFieldGuard", 108),
    (3, "WaveProcess", None),
    (4, "SignalJudge", None),
    (5, "EnvironmentGate", 116),
    (6, "TargetSelector", 116),
    (7, "DistanceSolver", 48),
    (8, "StagePolicy", 104),
    (9, "Compensation", 20),
    (10, "Controller", 104),
)


class TraceWireDecodeError(ValueError):
    """Wire v2 记录或 envelope 输入违反冻结协议。"""


class _Cursor:
    """只允许固定小端逐字段读取，不使用任何本机 C 布局。"""

    __slots__ = ("_data", "offset", "scope")

    def __init__(self, data: bytes | memoryview, scope: str) -> None:
        self._data = memoryview(data).cast("B")
        self.offset = 0
        self.scope = scope

    @property
    def size(self) -> int:
        return len(self._data)

    @property
    def remaining(self) -> int:
        return self.size - self.offset

    def take(self, size: int, field: str) -> bytes:
        if size < 0 or self.remaining < size:
            raise TraceWireDecodeError(
                f"{self.scope}.{field} 截断: 需要 {size} 字节, 仅剩 {self.remaining}"
            )
        start = self.offset
        self.offset += size
        return self._data[start : start + size].tobytes()

    def u8(self, field: str) -> int:
        return self.take(1, field)[0]

    def bool_u8(self, field: str) -> int:
        value = self.u8(field)
        if value not in (0, 1):
            raise TraceWireDecodeError(f"{self.scope}.{field} 必须为 0 或 1")
        return value

    def u16(self, field: str) -> int:
        return struct.unpack("<H", self.take(2, field))[0]

    def i16(self, field: str) -> int:
        return struct.unpack("<h", self.take(2, field))[0]

    def u32(self, field: str) -> int:
        return struct.unpack("<I", self.take(4, field))[0]

    def i32(self, field: str) -> int:
        return struct.unpack("<i", self.take(4, field))[0]

    def digest(self, field: str) -> str:
        return self.take(32, field).hex().upper()

    def finish(self) -> None:
        if self.remaining:
            raise TraceWireDecodeError(
                f"{self.scope} 长度不匹配: 尚有 {self.remaining} 个未解析字节"
            )


def _expect_zero(value: int | bytes, field: str) -> None:
    if isinstance(value, bytes):
        nonzero = any(value)
    else:
        nonzero = value != 0
    if nonzero:
        raise TraceWireDecodeError(f"{field} 是保留字段，必须为零")


def _expect_nonzero_digest(value: str, field: str) -> None:
    if len(value) != 64 or set(value) == {"0"}:
        raise TraceWireDecodeError(f"{field} 必须为非零 SHA-256")


def _verify_plaintext_digest(name: str, plaintext: str | None, actual: str) -> None:
    if plaintext is None:
        return
    if not isinstance(plaintext, str) or not plaintext:
        raise TraceWireDecodeError(f"{name} 明文必须是非空字符串")
    expected = hashlib.sha256(plaintext.encode("utf-8")).hexdigest().upper()
    if expected != actual:
        raise TraceWireDecodeError(f"{name} 明文 SHA-256 与 Wire 摘要不一致")


def _expect_length(cursor: _Cursor, expected: int) -> None:
    if cursor.size != expected:
        raise TraceWireDecodeError(
            f"{cursor.scope} section 长度应为 {expected}，实际为 {cursor.size}"
        )


def _parse_route_key(cursor: _Cursor, field: str) -> dict[str, int]:
    result = {
        "product_mode": cursor.u8(f"{field}.product_mode"),
        "stage_id": cursor.u8(f"{field}.stage_id"),
        "signal_class": cursor.u8(f"{field}.signal_class"),
    }
    _expect_zero(cursor.u8(f"{field}.reserved0"), f"{cursor.scope}.{field}.reserved0")
    result["feature_schema_version"] = cursor.u32(
        f"{field}.feature_schema_version"
    )
    return result


def _parse_model_key(cursor: _Cursor, field: str) -> dict[str, int]:
    result = _parse_route_key(cursor, field)
    result["model_id"] = cursor.u32(f"{field}.model_id")
    result["model_version"] = cursor.u32(f"{field}.model_version")
    return result


def _parse_candidate(cursor: _Cursor, field: str) -> dict[str, int]:
    start = cursor.offset
    result = {
        "candidate_id": cursor.u16(f"{field}.candidate_id"),
        "frame_candidate_count": cursor.u16(
            f"{field}.frame_candidate_count"
        ),
        "amplitude_rank": cursor.u16(f"{field}.amplitude_rank"),
    }
    _expect_zero(cursor.u16(f"{field}.reserved0"), f"{cursor.scope}.{field}.reserved0")
    for name in (
        "peak_index",
        "leading_edge_q16_bins",
        "physical_peak_q16_bins",
        "peak_value_q16",
        "baseline_q16",
        "local_noise_q16",
        "snr_margin_q16",
        "z_score_q16",
        "prominence_q16",
        "pulse_width_q16_bins",
        "fit_width_q16_bins",
        "cfd_q16_bins",
        "centroid_q16_bins",
        "pickoff_q16_bins",
        "candidate_width_q16_bins",
        "local_threshold_q16",
        "competing_margin_ratio_q16",
        "raw_score_q16",
        "margin_ratio_to_top_q16",
        "amplitude_ratio_to_top_q16",
        "peak_amplitude_q16",
    ):
        signed = name in {
            "leading_edge_q16_bins",
            "physical_peak_q16_bins",
            "snr_margin_q16",
            "z_score_q16",
            "cfd_q16_bins",
            "centroid_q16_bins",
            "pickoff_q16_bins",
            "raw_score_q16",
        }
        result[name] = cursor.i32(f"{field}.{name}") if signed else cursor.u32(
            f"{field}.{name}"
        )
    result.update(
        {
            "pickoff_method": cursor.u8(f"{field}.pickoff_method"),
            "edge_complete": cursor.bool_u8(f"{field}.edge_complete"),
            "saturation_state": cursor.u8(f"{field}.saturation_state"),
            "signal_state": cursor.u8(f"{field}.signal_state"),
            "feature_valid_mask": cursor.u32(f"{field}.feature_valid_mask"),
            "quality_flags": cursor.u32(f"{field}.quality_flags"),
        }
    )
    if cursor.offset - start != _CANDIDATE_BYTES:
        raise TraceWireDecodeError(
            f"{cursor.scope}.{field} 未按 Wire v2 的 104 字节 Candidate 解析"
        )
    return result


def _parse_quality(cursor: _Cursor, field: str) -> dict[str, int]:
    result = {
        "signal_state": cursor.u8(f"{field}.signal_state"),
        "saturation_state": cursor.u8(f"{field}.saturation_state"),
        "evaluated": cursor.bool_u8(f"{field}.evaluated"),
    }
    _expect_zero(cursor.u8(f"{field}.reserved0"), f"{cursor.scope}.{field}.reserved0")
    result.update(
        {
            "quality_score_q16": cursor.i32(f"{field}.quality_score_q16"),
            "signal_margin_q16": cursor.i32(f"{field}.signal_margin_q16"),
            "snr_q16": cursor.i32(f"{field}.snr_q16"),
            "multi_peak_ratio_q16": cursor.u32(
                f"{field}.multi_peak_ratio_q16"
            ),
            "confidence_q16": cursor.u32(f"{field}.confidence_q16"),
            "ncc_q16": cursor.i32(f"{field}.ncc_q16"),
            "gate_flags": cursor.u32(f"{field}.gate_flags"),
            "reason_flags": cursor.u32(f"{field}.reason_flags"),
            "status": cursor.i32(f"{field}.status"),
        }
    )
    return result


def _parse_frame_canonicalizer(cursor: _Cursor) -> dict[str, Any]:
    _expect_length(cursor, 96)
    frame = {
        "stage_id": cursor.u8("stage_id"),
        "waveform_semantics": cursor.u8("waveform_semantics"),
        "metadata_layout": cursor.u8("metadata_layout"),
        "frequency_valid": cursor.bool_u8("frequency_valid"),
        "frequency_control_code_valid": cursor.bool_u8(
            "frequency_control_code_valid"
        ),
    }
    _expect_zero(cursor.u8("reserved0"), f"{cursor.scope}.reserved0")
    _expect_zero(cursor.u16("reserved1"), f"{cursor.scope}.reserved1")
    for name, signed in (
        ("sample_word_count", False),
        ("metadata_prefix_words", False),
        ("wave_sample_count", False),
        ("actual_accumulation", False),
        ("actual_frequency_hz", False),
        ("actual_frequency_control_code", False),
        ("ld_feedback_mv", False),
        ("apd_feedback_mv", False),
        ("temperature_mdeg_c", True),
        ("sample_window_start_bins", True),
        ("physical_bin_offset_q16", True),
        ("delay_q16_bins", True),
        ("acquisition_flags", False),
    ):
        frame[name] = cursor.i32(name) if signed else cursor.u32(name)
    frame["stage_config_hash"] = cursor.digest("stage_config_hash")
    frame["sample_crc32"] = cursor.u32("sample_crc32")
    cursor.finish()
    return {"status": 0, "reason": 0, "frame": frame}


def _parse_near_field(cursor: _Cursor) -> dict[str, Any]:
    _expect_length(cursor, 108)
    result = {
        "stage_id": cursor.u8("stage_id"),
        "source_semantics": cursor.u8("source_semantics"),
        "evaluated": cursor.bool_u8("evaluated"),
        "normalization_applied": cursor.bool_u8("normalization_applied"),
        "dynamic_front_enabled": cursor.bool_u8("dynamic_front_enabled"),
        "front_peak_found": cursor.bool_u8("front_peak_found"),
        "recovery_found": cursor.bool_u8("recovery_found"),
        "downstream_allowed": cursor.bool_u8("downstream_allowed"),
    }
    for name, signed in (
        ("wave_sample_count", False),
        ("actual_accumulation", False),
        ("static_mask_end_exclusive", False),
        ("final_mask_end_exclusive", False),
        ("front_peak_index", False),
        ("recovery_index", False),
        ("front_peak_physical_q16_bins", True),
        ("recovery_physical_q16_bins", True),
        ("first_search_physical_q16_bins", True),
        ("source_physical_bin_offset_q16", True),
        ("baseline_q16", False),
        ("noise_sigma_q16", False),
        ("front_peak_value_q16", False),
        ("front_peak_margin_q16", False),
        ("recovery_threshold_q16", False),
        ("reason_flags", False),
        ("status", True),
    ):
        result[name] = cursor.i32(name) if signed else cursor.u32(name)
    result["stage_config_hash"] = cursor.digest("stage_config_hash")
    cursor.finish()
    return {
        "status": result["status"],
        "reason": result["reason_flags"],
        "result": result,
    }


def _parse_wave_process(cursor: _Cursor) -> tuple[dict[str, Any], int]:
    if cursor.size < 64 or (cursor.size - 64) % _CANDIDATE_BYTES:
        raise TraceWireDecodeError(
            f"{cursor.scope} 长度必须是 64 + N*104，实际为 {cursor.size}"
        )
    status = cursor.i32("status")
    features = {
        "stage_id": cursor.u8("stage_id"),
        "source_semantics": cursor.u8("source_semantics"),
        "core_semantics": cursor.u8("core_semantics"),
        "frequency_control_code_valid": cursor.bool_u8(
            "frequency_control_code_valid"
        ),
        "normalization_applied": cursor.bool_u8("normalization_applied"),
        "frequency_valid": cursor.bool_u8("frequency_valid"),
    }
    _expect_zero(cursor.u16("reserved0"), f"{cursor.scope}.reserved0")
    for name in (
        "actual_accumulation",
        "wave_sample_count",
        "actual_frequency_hz",
        "actual_frequency_control_code",
        "baseline_q16",
        "noise_max_q16",
        "noise_min_q16",
        "noise_median_q16",
        "noise_mad_q16",
        "noise_sigma_q16",
        "adaptive_threshold_q16",
        "wave_flags",
    ):
        features[name] = cursor.u32(name)
    count = cursor.u16("candidate_count")
    overflowed = cursor.bool_u8("overflowed")
    _expect_zero(cursor.u8("reserved1"), f"{cursor.scope}.reserved1")
    if count > TRACE_WIRE_MAX_CANDIDATES:
        raise TraceWireDecodeError("WaveProcess candidate_count 超过 8")
    expected = 64 + count * _CANDIDATE_BYTES
    if cursor.size != expected:
        raise TraceWireDecodeError(
            f"WaveProcess section 声明长度与 candidate_count 不一致: {cursor.size} != {expected}"
        )
    candidates = [
        _parse_candidate(cursor, f"candidates[{index}]") for index in range(count)
    ]
    cursor.finish()
    features["candidate_count"] = count
    features["overflowed"] = overflowed
    return (
        {
            "status": status,
            "reason": 0,
            "features": features,
            "candidates": candidates,
        },
        count,
    )


def _parse_signal_judge(cursor: _Cursor, candidate_count: int) -> dict[str, Any]:
    if cursor.size < 12 or (cursor.size - 12) % _QUALITY_BYTES:
        raise TraceWireDecodeError(
            f"{cursor.scope} 长度必须是 12 + N*40，实际为 {cursor.size}"
        )
    status = cursor.i32("status")
    reason = cursor.u32("reason")
    signal_state = cursor.u8("signal_state")
    online_usable = cursor.bool_u8("online_usable")
    quality_count = cursor.u16("quality_count")
    if quality_count != candidate_count:
        raise TraceWireDecodeError(
            "SignalJudge quality_count 与 WaveProcess candidate_count 不一致"
        )
    expected = 12 + quality_count * _QUALITY_BYTES
    if cursor.size != expected:
        raise TraceWireDecodeError(
            f"SignalJudge section 声明长度与 quality_count 不一致: {cursor.size} != {expected}"
        )
    qualities = [
        _parse_quality(cursor, f"qualities[{index}]")
        for index in range(quality_count)
    ]
    cursor.finish()
    return {
        "status": status,
        "reason": reason,
        "signal_state": signal_state,
        "online_usable": online_usable,
        "qualities": qualities,
    }


def _parse_environment_gate(cursor: _Cursor) -> dict[str, Any]:
    _expect_length(cursor, 116)
    result = {
        "stage_id": cursor.u8("stage_id"),
        "source_semantics": cursor.u8("source_semantics"),
        "action": cursor.u8("action"),
        "evaluated": cursor.bool_u8("evaluated"),
        "mask_applied": cursor.bool_u8("mask_applied"),
        "suspect_found": cursor.bool_u8("suspect_found"),
        "recovery_found": cursor.bool_u8("recovery_found"),
        "downstream_signal_found": cursor.bool_u8("downstream_signal_found"),
        "normalization_applied": cursor.bool_u8("normalization_applied"),
    }
    _expect_zero(cursor.u8("reserved0"), f"{cursor.scope}.reserved0")
    _expect_zero(cursor.u16("reserved1"), f"{cursor.scope}.reserved1")
    for name, signed in (
        ("wave_sample_count", False),
        ("actual_accumulation", False),
        ("source_physical_bin_offset_q16", True),
        ("near_mask_end_exclusive", False),
        ("mask_end_exclusive", False),
        ("suspect_candidate_id", False),
        ("suspect_peak_index", False),
        ("recovery_index", False),
        ("downstream_signal_index", False),
        ("recovery_threshold_q16", False),
        ("downstream_threshold_q16", False),
        ("normalized_wave_crc32", False),
        ("parameter_section_id", False),
        ("parameter_schema_version", False),
        ("parameter_payload_crc32", False),
        ("reason_flags", False),
        ("mask_id", False),
        ("status", True),
    ):
        result[name] = cursor.i32(name) if signed else cursor.u32(name)
    result["stage_config_hash"] = cursor.digest("stage_config_hash")
    cursor.finish()
    return {
        "status": result["status"],
        "reason": result["reason_flags"],
        "result": result,
    }


def _parse_target_selector(cursor: _Cursor) -> dict[str, Any]:
    _expect_length(cursor, 116)
    status = cursor.i32("status")
    reason = cursor.u32("reason")
    result = {
        "valid": cursor.bool_u8("valid"),
        "mode": cursor.u8("mode"),
        "candidate_index": cursor.u16("candidate_index"),
        "candidate": _parse_candidate(cursor, "candidate"),
    }
    cursor.finish()
    return {"status": status, "reason": reason, "result": result}


def _parse_distance_solver(cursor: _Cursor) -> dict[str, Any]:
    _expect_length(cursor, 48)
    result = {
        "status": cursor.i32("status"),
        "reason": cursor.u32("reason"),
        "requested_route": _parse_route_key(cursor, "requested_route"),
        "model_key": _parse_model_key(cursor, "model_key"),
        "raw_distance_mm": cursor.i32("raw_distance_mm"),
        "solved_distance_mm": cursor.i32("solved_distance_mm"),
        "input_valid_mask": cursor.u32("input_valid_mask"),
        "model_coverage": cursor.u8("model_coverage"),
        "distance_valid": cursor.bool_u8("distance_valid"),
        "output_range_valid": cursor.bool_u8("output_range_valid"),
    }
    _expect_zero(cursor.u8("reserved0"), f"{cursor.scope}.reserved0")
    cursor.finish()
    return {
        "status": result["status"],
        "reason": result["reason"],
        "result": result,
    }


def _parse_stage_policy(cursor: _Cursor) -> dict[str, Any]:
    _expect_length(cursor, 104)
    policy_input = {
        "stage_id": cursor.u8("input.stage_id"),
        "execution_mode": cursor.u8("input.execution_mode"),
        "accumulation_action": cursor.u8("input.accumulation_action"),
        "processing_complete": cursor.bool_u8("input.processing_complete"),
        "waveform_complete": cursor.bool_u8("input.waveform_complete"),
        "online_usable": cursor.bool_u8("input.online_usable"),
        "target_valid": cursor.bool_u8("input.target_valid"),
        "retry_recommended": cursor.bool_u8("input.retry_recommended"),
        "signal_state": cursor.u8("input.signal_state"),
        "environment_action": cursor.u8("input.environment_action"),
        "model_coverage": cursor.u8("input.model_coverage"),
        "distance_valid": cursor.bool_u8("input.distance_valid"),
        "output_range_valid": cursor.bool_u8("input.output_range_valid"),
    }
    _expect_zero(cursor.u8("input.reserved0"), f"{cursor.scope}.input.reserved0")
    _expect_zero(cursor.u16("input.reserved1"), f"{cursor.scope}.input.reserved1")
    policy_input["retry_count"] = cursor.u16("input.retry_count")
    _expect_zero(cursor.u16("input.reserved2"), f"{cursor.scope}.input.reserved2")
    for name in (
        "feature_valid_mask",
        "height_adc",
        "snr_norm_q16",
        "width_energy_norm_q16",
        "frequency_raw",
        "stability_norm_q16",
        "upstream_reason",
    ):
        policy_input[name] = cursor.u32(f"input.{name}")

    decision = {
        "from_stage": cursor.u8("decision.from_stage"),
        "to_stage": cursor.u8("decision.to_stage"),
        "action": cursor.u8("decision.action"),
        "would_action": cursor.u8("decision.would_action"),
        "retain_selected_target": cursor.bool_u8(
            "decision.retain_selected_target"
        ),
        "shadow_only": cursor.bool_u8("decision.shadow_only"),
        "score_valid": cursor.bool_u8("decision.score_valid"),
    }
    _expect_zero(
        cursor.u8("decision.reserved0"), f"{cursor.scope}.decision.reserved0"
    )
    decision.update(
        {
            "reason": cursor.u32("decision.reason"),
            "retry_count": cursor.u16("decision.retry_count"),
            "retry_budget": cursor.u16("decision.retry_budget"),
            "policy_id": cursor.u32("decision.policy_id"),
            "policy_version": cursor.u32("decision.policy_version"),
            "used_feature_mask": cursor.u32("decision.used_feature_mask"),
            "missing_feature_mask": cursor.u32("decision.missing_feature_mask"),
            "score_q16": cursor.i32("decision.score_q16"),
            "decision_boundary_q16": cursor.i32(
                "decision.decision_boundary_q16"
            ),
            "score_margin_q16": cursor.i32("decision.score_margin_q16"),
            "status": cursor.i32("decision.status"),
        }
    )
    controller_snapshot = {
        "state": cursor.u8("controller_snapshot.state"),
    }
    _expect_zero(
        cursor.u8("controller_snapshot.reserved0"),
        f"{cursor.scope}.controller_snapshot.reserved0",
    )
    _expect_zero(
        cursor.u16("controller_snapshot.reserved1"),
        f"{cursor.scope}.controller_snapshot.reserved1",
    )
    controller_snapshot["retry_count"] = cursor.u32(
        "controller_snapshot.retry_count"
    )
    cursor.finish()
    return {
        "status": decision["status"],
        "reason": decision["reason"],
        "action": decision["action"],
        "next_stage": decision["to_stage"],
        "would_action": decision["would_action"],
        "input": policy_input,
        "decision": decision,
        "controller_snapshot": controller_snapshot,
    }


def _parse_compensation(cursor: _Cursor) -> dict[str, Any]:
    _expect_length(cursor, 20)
    result = {
        "executed": cursor.bool_u8("executed"),
        "succeeded": cursor.bool_u8("succeeded"),
    }
    _expect_zero(cursor.u16("reserved0"), f"{cursor.scope}.reserved0")
    result.update(
        {
            "status": cursor.i32("status"),
            "reason": cursor.u32("reason"),
            "input_distance_mm": cursor.i32("input_distance_mm"),
            "compensated_distance_mm": cursor.i32("compensated_distance_mm"),
        }
    )
    cursor.finish()
    return result


def _parse_controller(cursor: _Cursor) -> dict[str, Any]:
    _expect_length(cursor, 104)
    step = {
        "sequence": cursor.u16("sequence"),
        "stage_id": cursor.u8("stage_id"),
        "action": cursor.u8("action"),
        "reason": cursor.u32("reason"),
        "retry_count": cursor.u16("retry_count"),
    }
    _expect_zero(cursor.u16("reserved0"), f"{cursor.scope}.reserved0")
    step["requested_model_route"] = _parse_route_key(
        cursor, "requested_model_route"
    )
    step["model_key"] = _parse_model_key(cursor, "model_key")
    step.update(
        {
            "signal_state": cursor.u8("signal_state"),
            "model_coverage": cursor.u8("model_coverage"),
            "distance_valid": cursor.bool_u8("distance_valid"),
            "online_usable": cursor.bool_u8("online_usable"),
            "distance_mm": cursor.i32("distance_mm"),
            "status": cursor.i32("status"),
            "accumulation_step_index": cursor.u32("accumulation_step_index"),
            "accumulation_total": cursor.u32("accumulation_total"),
            "accumulation_action": cursor.u8("accumulation_action"),
        }
    )
    _expect_zero(cursor.u8("reserved1"), f"{cursor.scope}.reserved1")
    step.update(
        {
            "accumulation_reason": cursor.u16("accumulation_reason"),
            "best_track_slot": cursor.i16("best_track_slot"),
            "second_track_slot": cursor.i16("second_track_slot"),
            "best_track_score_q16": cursor.i32("best_track_score_q16"),
            "track_score_gap_q16": cursor.i32("track_score_gap_q16"),
            "controller_state_before": cursor.u8("controller_state_before"),
            "controller_state_after": cursor.u8("controller_state_after"),
            "controller_flow": cursor.u8("controller_flow"),
            "would_action": cursor.u8("would_action"),
            "shadow_only": cursor.bool_u8("shadow_only"),
            "target_scope": cursor.u8("target_scope"),
            "global_last_operation": cursor.u8("global_last_operation"),
            "global_candidate_before_valid": cursor.bool_u8(
                "global_candidate_before_valid"
            ),
            "global_candidate_after_valid": cursor.bool_u8(
                "global_candidate_after_valid"
            ),
            "global_source_stage_before": cursor.u8(
                "global_source_stage_before"
            ),
            "global_source_stage_after": cursor.u8(
                "global_source_stage_after"
            ),
            "actual_next_stage": cursor.u8("actual_next_stage"),
            "scanned_stage_mask": cursor.u8("scanned_stage_mask"),
        }
    )
    _expect_zero(cursor.u8("reserved2"), f"{cursor.scope}.reserved2")
    _expect_zero(cursor.u16("reserved3"), f"{cursor.scope}.reserved3")
    step.update(
        {
            "policy_reason": cursor.u32("policy_reason"),
            "global_physical_peak_before_q16_bins": cursor.i32(
                "global_physical_peak_before_q16_bins"
            ),
            "current_physical_peak_q16_bins": cursor.i32(
                "current_physical_peak_q16_bins"
            ),
            "global_physical_peak_after_q16_bins": cursor.i32(
                "global_physical_peak_after_q16_bins"
            ),
        }
    )
    cursor.finish()
    return {
        "status": step["status"],
        "reason": step["reason"],
        "action": step["action"],
        "next_stage": step["actual_next_stage"],
        "would_action": step["would_action"],
        "trace_step": step,
    }


def _parse_session_result(cursor: _Cursor) -> dict[str, Any]:
    _expect_length(cursor, 40)
    result = {
        "target_valid": cursor.bool_u8("target_valid"),
        "final_stage": cursor.u8("final_stage"),
        "target_mode": cursor.u8("target_mode"),
        "target_scope": cursor.u8("target_scope"),
        "model_key": _parse_model_key(cursor, "model_key"),
        "raw_distance_mm": cursor.i32("raw_distance_mm"),
        "distance_mm": cursor.i32("distance_mm"),
        "signal_state": cursor.u8("signal_state"),
        "model_coverage": cursor.u8("model_coverage"),
    }
    _expect_zero(cursor.u16("reserved0"), f"{cursor.scope}.reserved0")
    result["reason"] = cursor.u32("reason")
    result["status"] = cursor.i32("status")
    cursor.finish()
    return result


def _read_section(
    payload: _Cursor, expected_id: int, name: str, expected_bytes: int | None
) -> _Cursor:
    section_id = payload.u16(f"{name}.section_id")
    schema = payload.u16(f"{name}.section_schema")
    payload_bytes = payload.u32(f"{name}.section_payload_bytes")
    if section_id != expected_id:
        raise TraceWireDecodeError(
            f"section 顺序/id 错误: {name} 应为 {expected_id}，实际为 {section_id}"
        )
    if schema != _SECTION_SCHEMA_VERSION:
        raise TraceWireDecodeError(
            f"{name} section schema 应为 1，实际为 {schema}"
        )
    if expected_bytes is not None and payload_bytes != expected_bytes:
        raise TraceWireDecodeError(
            f"{name} section 长度应为 {expected_bytes}，实际为 {payload_bytes}"
        )
    return _Cursor(payload.take(payload_bytes, f"{name}.payload"), name)


def _parse_frame_payload(payload_bytes: bytes, header: Mapping[str, Any]) -> dict[str, Any]:
    payload = _Cursor(payload_bytes, "FRAME.payload")
    modules: dict[str, dict[str, Any]] = {}
    candidate_count = -1
    parsers = {
        "FrameCanonicalizer": _parse_frame_canonicalizer,
        "NearFieldGuard": _parse_near_field,
        "EnvironmentGate": _parse_environment_gate,
        "TargetSelector": _parse_target_selector,
        "DistanceSolver": _parse_distance_solver,
        "StagePolicy": _parse_stage_policy,
        "Compensation": _parse_compensation,
        "Controller": _parse_controller,
    }
    for section_id, name, fixed_bytes in _FRAME_SECTION_LAYOUT:
        section = _read_section(payload, section_id, name, fixed_bytes)
        if name == "WaveProcess":
            module, candidate_count = _parse_wave_process(section)
        elif name == "SignalJudge":
            if candidate_count < 0:
                raise TraceWireDecodeError("SignalJudge 之前缺少 WaveProcess")
            module = _parse_signal_judge(section, candidate_count)
        else:
            module = parsers[name](section)
        modules[name] = module
    payload.finish()

    expected_payload = _FRAME_FIXED_PAYLOAD_BYTES + (
        candidate_count * _FRAME_PER_CANDIDATE_BYTES
    )
    if len(payload_bytes) != expected_payload:
        raise TraceWireDecodeError(
            "FRAME payload 未按 Wire v2 的 868 + N*144 字节布局编码"
        )
    if tuple(modules) != _MODULE_ORDER:
        raise TraceWireDecodeError("FRAME 十模块顺序或集合不符合冻结契约")
    for name, module in modules.items():
        if "status" not in module or "reason" not in module:
            raise TraceWireDecodeError(f"{name} 缺少 status/reason")
    for name in ("StagePolicy", "Controller"):
        if "action" not in modules[name] or "next_stage" not in modules[name]:
            raise TraceWireDecodeError(f"{name} 缺少 action/next_stage")

    stage_id = header["stage_id"]
    stage_fields = (
        modules["FrameCanonicalizer"]["frame"]["stage_id"],
        modules["NearFieldGuard"]["result"]["stage_id"],
        modules["WaveProcess"]["features"]["stage_id"],
        modules["EnvironmentGate"]["result"]["stage_id"],
        modules["StagePolicy"]["input"]["stage_id"],
        modules["StagePolicy"]["decision"]["from_stage"],
        modules["Controller"]["trace_step"]["stage_id"],
    )
    if any(value != stage_id for value in stage_fields):
        raise TraceWireDecodeError("FRAME header 与模块 stage_id 不一致")
    frame_hash = modules["FrameCanonicalizer"]["frame"]["stage_config_hash"]
    near_hash = modules["NearFieldGuard"]["result"]["stage_config_hash"]
    if frame_hash != near_hash:
        raise TraceWireDecodeError("FrameCanonicalizer 与 NearFieldGuard 配置摘要不一致")
    selected = modules["TargetSelector"]["result"]
    if selected["valid"] and selected["candidate_index"] >= candidate_count:
        raise TraceWireDecodeError("TargetSelector 有效候选下标越界")
    policy = modules["StagePolicy"]
    controller = modules["Controller"]
    if (
        policy["would_action"] != controller["would_action"]
        or policy["reason"] != controller["trace_step"]["policy_reason"]
        or (
            not policy["decision"]["shadow_only"]
            and policy["action"] != controller["action"]
        )
    ):
        raise TraceWireDecodeError("StagePolicy 与 Controller 原子步骤事实不一致")
    return modules


def _parse_session_payload(payload_bytes: bytes, header: Mapping[str, Any]) -> dict[str, Any]:
    payload = _Cursor(payload_bytes, "SESSION_END.payload")
    section = _read_section(payload, 11, "SessionResult", 40)
    result = _parse_session_result(section)
    payload.finish()
    if len(payload_bytes) != 48:
        raise TraceWireDecodeError("SESSION_END payload 必须为 48 字节")
    if result["final_stage"] != header["stage_id"]:
        raise TraceWireDecodeError("SESSION_END header 与结果 final_stage 不一致")
    if result["target_valid"] and result["final_stage"] not in (0, 1, 2):
        raise TraceWireDecodeError("有效会话结果的 final_stage 必须为 S0/S1/S2")
    return result


def _decode_header(
    record: bytes, *, capture_id: str | None, session_id: str | None
) -> tuple[dict[str, Any], bytes]:
    if len(record) < TRACE_WIRE_HEADER_BYTES:
        raise TraceWireDecodeError(
            f"记录短于固定 192 字节头: {len(record)}"
        )
    raw_header = record[:TRACE_WIRE_HEADER_BYTES]
    cursor = _Cursor(raw_header, "header")
    magic = cursor.u32("magic")
    wire_schema = cursor.u16("wire_schema_version")
    header_bytes = cursor.u16("header_bytes")
    record_bytes = cursor.u32("record_bytes")
    record_type_id = cursor.u8("record_type")
    stage_id = cursor.u8("stage_id")
    section_count = cursor.u16("section_count")
    abi_version = cursor.u32("abi_version")
    trace_schema = cursor.u32("controller_trace_schema_version")
    layout_signature = cursor.u32("layout_signature_crc32")
    sequence = cursor.u32("sequence")
    profile_version = cursor.u32("profile_version")
    profile_hash = cursor.digest("profile_hash")
    capture_digest = cursor.digest("capture_id_sha256")
    session_digest = cursor.digest("session_id_sha256")
    producer_digest = cursor.digest("producer_binary_sha256")
    payload_crc32 = cursor.u32("payload_crc32")
    header_crc32 = cursor.u32("header_crc32")
    payload_bytes = cursor.u32("payload_bytes")
    flags = cursor.u32("flags")
    reserved = cursor.take(12, "reserved0")
    cursor.finish()

    if magic != TRACE_WIRE_MAGIC:
        raise TraceWireDecodeError("magic 不是 TFW2")
    if wire_schema != TRACE_WIRE_SCHEMA_VERSION:
        raise TraceWireDecodeError("Wire schema 不是 v2")
    if header_bytes != TRACE_WIRE_HEADER_BYTES:
        raise TraceWireDecodeError("header_bytes 必须为 192")
    if record_bytes != len(record):
        raise TraceWireDecodeError(
            f"record_bytes 与输入长度不一致: {record_bytes} != {len(record)}"
        )
    if record_type_id not in (TRACE_WIRE_RECORD_FRAME, TRACE_WIRE_RECORD_SESSION_END):
        raise TraceWireDecodeError(f"未知 record_type: {record_type_id}")
    record_type = (
        "FRAME" if record_type_id == TRACE_WIRE_RECORD_FRAME else "SESSION_END"
    )
    expected_sections = 10 if record_type_id == TRACE_WIRE_RECORD_FRAME else 1
    if section_count != expected_sections:
        raise TraceWireDecodeError(
            f"{record_type} section_count 应为 {expected_sections}"
        )
    if abi_version != TRACE_WIRE_ABI_VERSION:
        raise TraceWireDecodeError(
            f"公共 ABI 应为 {TRACE_WIRE_ABI_VERSION}，实际为 {abi_version}"
        )
    if trace_schema != TRACE_WIRE_CONTROLLER_TRACE_SCHEMA_VERSION:
        raise TraceWireDecodeError(
            "Controller Trace schema 与 Wire v2 冻结版本不一致"
        )
    if layout_signature != TRACE_WIRE_LAYOUT_SIGNATURE_CRC32:
        raise TraceWireDecodeError(
            "layout signature 不匹配 C104/T116 的 Wire v2 描述"
        )
    if sequence == 0:
        raise TraceWireDecodeError("sequence 必须为正整数")
    if profile_version == 0:
        raise TraceWireDecodeError("profile_version 必须为正整数")
    _expect_nonzero_digest(profile_hash, "profile_hash")
    _expect_nonzero_digest(session_digest, "session_id_sha256")
    _expect_nonzero_digest(producer_digest, "producer_binary_sha256")
    if record_type_id == TRACE_WIRE_RECORD_FRAME:
        if stage_id not in (0, 1, 2):
            raise TraceWireDecodeError("FRAME stage_id 必须为 S0/S1/S2")
        _expect_nonzero_digest(capture_digest, "capture_id_sha256")
    else:
        if stage_id not in (0, 1, 2, 255):
            raise TraceWireDecodeError("SESSION_END stage_id 非法")
        _expect_zero(bytes.fromhex(capture_digest), "header.capture_id_sha256")
        if capture_id is not None:
            raise TraceWireDecodeError("SESSION_END 不携带 capture_id，不能复算该摘要")
    if payload_bytes != record_bytes - TRACE_WIRE_HEADER_BYTES:
        raise TraceWireDecodeError("payload_bytes 与 record_bytes/header_bytes 不一致")
    if flags != TRACE_WIRE_FLAG_PORTABLE_FIELDS:
        raise TraceWireDecodeError("flags 必须仅包含 PORTABLE_FIELDS")
    _expect_zero(reserved, "header.reserved0")

    header_for_crc = bytearray(raw_header)
    header_for_crc[168:172] = b"\x00\x00\x00\x00"
    actual_header_crc = zlib.crc32(header_for_crc) & 0xFFFFFFFF
    if actual_header_crc != header_crc32:
        raise TraceWireDecodeError(
            f"header CRC32 不匹配: {header_crc32:08X} != {actual_header_crc:08X}"
        )
    payload = record[TRACE_WIRE_HEADER_BYTES:]
    actual_payload_crc = zlib.crc32(payload) & 0xFFFFFFFF
    if actual_payload_crc != payload_crc32:
        raise TraceWireDecodeError(
            f"payload CRC32 不匹配: {payload_crc32:08X} != {actual_payload_crc:08X}"
        )
    _verify_plaintext_digest("capture_id", capture_id, capture_digest)
    _verify_plaintext_digest("session_id", session_id, session_digest)

    return (
        {
            "magic": magic,
            "wire_schema_version": wire_schema,
            "header_bytes": header_bytes,
            "record_bytes": record_bytes,
            "record_type_id": record_type_id,
            "record_type": record_type,
            "stage_id": stage_id,
            "section_count": section_count,
            "abi_version": abi_version,
            "controller_trace_schema_version": trace_schema,
            "layout_signature_crc32": layout_signature,
            "sequence": sequence,
            "profile_version": profile_version,
            "profile_hash": profile_hash,
            "capture_id_sha256": capture_digest,
            "session_id_sha256": session_digest,
            "producer_binary_sha256": producer_digest,
            "payload_crc32": payload_crc32,
            "header_crc32": header_crc32,
            "payload_bytes": payload_bytes,
            "flags": flags,
            "verified_capture_id": capture_id,
            "verified_session_id": session_id,
        },
        payload,
    )


def decode_trace_wire_record(
    record: bytes | bytearray | memoryview,
    *,
    capture_id: str | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """校验并解码一条完整 FRAME 或 SESSION_END Wire v2 记录。

    ``capture_id``（仅 FRAME）和 ``session_id`` 是可选外部明文；提供后会
    按 UTF-8 复算 SHA-256 并与头部摘要精确核对。返回的 FRAME 只含逐帧
    十模块事实，刻意不包含 ``final_result`` 或会话结果。
    """

    if not isinstance(record, (bytes, bytearray, memoryview)):
        raise TraceWireDecodeError("record 必须是 bytes-like 对象")
    raw = bytes(record)
    header, payload = _decode_header(
        raw, capture_id=capture_id, session_id=session_id
    )
    decoded: dict[str, Any] = {
        "wire_schema_version": TRACE_WIRE_SCHEMA_VERSION,
        "record_type": header["record_type"],
        "header": header,
    }
    if header["record_type_id"] == TRACE_WIRE_RECORD_FRAME:
        decoded["modules"] = _parse_frame_payload(payload, header)
    else:
        decoded["session_result"] = _parse_session_payload(payload, header)
    return decoded


def _require_decoded_record(
    value: Mapping[str, Any], expected_type: str, name: str
) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    if not isinstance(value, Mapping):
        raise TraceWireDecodeError(f"{name} 必须是已解码记录")
    if value.get("wire_schema_version") != TRACE_WIRE_SCHEMA_VERSION:
        raise TraceWireDecodeError(f"{name} 不是 Wire v2 解码结果")
    if value.get("record_type") != expected_type:
        raise TraceWireDecodeError(f"{name} 必须是 {expected_type}")
    header = value.get("header")
    if not isinstance(header, Mapping) or header.get("record_type") != expected_type:
        raise TraceWireDecodeError(f"{name}.header 不完整")
    return value, header


def build_trace_wire_envelopes(
    *,
    frame_records: Sequence[Mapping[str, Any]],
    session_end: Mapping[str, Any],
    build_id: str,
) -> tuple[dict[str, Any], ...]:
    """用已解码 FRAME 与已解码 SESSION_END 组装跨端 envelope。

    FRAME 不能单独生成 envelope；``session_end`` 必须存在并与每帧的
    Profile、session、producer、ABI 和 Controller Trace schema 完全一致。
    producer 摘要原样成为 ``binary_sha256``，``build_id`` 不推导且必须由
    调用方显式提供。
    """

    if not isinstance(build_id, str) or not build_id.strip():
        raise TraceWireDecodeError("build_id 必须由调用方显式提供非空文本")
    normalized_build_id = build_id.strip()
    if isinstance(frame_records, (str, bytes, bytearray)) or not isinstance(
        frame_records, Sequence
    ):
        raise TraceWireDecodeError("frame_records 必须是已解码 FRAME 序列")
    frames = tuple(frame_records)
    if not frames:
        raise TraceWireDecodeError("至少需要一条已解码 FRAME")
    session_record, session_header = _require_decoded_record(
        session_end, "SESSION_END", "session_end"
    )
    session_result = session_record.get("session_result")
    if not isinstance(session_result, Mapping):
        raise TraceWireDecodeError("session_end 缺少已解码会话结果")

    envelopes: list[dict[str, Any]] = []
    seen_frame_identities: set[str] = set()
    for index, raw_frame in enumerate(frames):
        frame, header = _require_decoded_record(
            raw_frame, "FRAME", f"frame_records[{index}]"
        )
        modules = frame.get("modules")
        if not isinstance(modules, Mapping) or tuple(modules) != _MODULE_ORDER:
            raise TraceWireDecodeError(
                f"frame_records[{index}] 缺少有序十模块事实"
            )
        for module_name in _MODULE_ORDER:
            module = modules[module_name]
            if not isinstance(module, Mapping) or not {"status", "reason"}.issubset(
                module
            ):
                raise TraceWireDecodeError(
                    f"frame_records[{index}].{module_name} 缺 status/reason"
                )
            if module_name in {"StagePolicy", "Controller"} and not {
                "action",
                "next_stage",
            }.issubset(module):
                raise TraceWireDecodeError(
                    f"frame_records[{index}].{module_name} 缺 action/next_stage"
                )
        for field in (
            "profile_version",
            "profile_hash",
            "session_id_sha256",
            "producer_binary_sha256",
            "abi_version",
            "controller_trace_schema_version",
        ):
            if header.get(field) != session_header.get(field):
                raise TraceWireDecodeError(
                    f"frame_records[{index}] 的 {field} 与 SESSION_END 不一致"
                )
        capture_text = header.get("verified_capture_id")
        capture_identity = (
            capture_text
            if isinstance(capture_text, str) and capture_text
            else f"capture-sha256:{header['capture_id_sha256']}"
        )
        frame_identity = f"{capture_identity}#{header['sequence']}"
        if frame_identity in seen_frame_identities:
            raise TraceWireDecodeError("frame_identity 不得重复")
        seen_frame_identities.add(frame_identity)
        envelopes.append(
            {
                "schema_version": TRACE_WIRE_ENVELOPE_SCHEMA_VERSION,
                "identity": {
                    "frame_identity": frame_identity,
                    "stage_id": header["stage_id"],
                    "profile_hash": header["profile_hash"],
                    "profile_version": header["profile_version"],
                    "binary_sha256": header["producer_binary_sha256"],
                    "build_id": normalized_build_id,
                    "abi_version": header["abi_version"],
                    "trace_schema_version": TRACE_WIRE_ENVELOPE_SCHEMA_VERSION,
                },
                "modules": copy.deepcopy(dict(modules)),
                "final_result": {
                    "native_controller_trace_schema_version": session_header[
                        "controller_trace_schema_version"
                    ],
                    "session_result": copy.deepcopy(dict(session_result)),
                },
            }
        )
    return tuple(envelopes)


__all__ = [
    "TRACE_WIRE_ABI_VERSION",
    "TRACE_WIRE_CONTROLLER_TRACE_SCHEMA_VERSION",
    "TRACE_WIRE_ENVELOPE_SCHEMA_VERSION",
    "TRACE_WIRE_HEADER_BYTES",
    "TRACE_WIRE_LAYOUT_SIGNATURE_CRC32",
    "TRACE_WIRE_MAGIC",
    "TRACE_WIRE_SCHEMA_VERSION",
    "TraceWireDecodeError",
    "build_trace_wire_envelopes",
    "decode_trace_wire_record",
]
