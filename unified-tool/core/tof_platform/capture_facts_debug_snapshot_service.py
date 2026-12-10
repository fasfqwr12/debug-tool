"""把严格汇合成功的 CaptureFacts 三段事实写入调试实时会话。

本模块只负责现有 ``range_snapshots`` 的兼容映射。它不创建会话、不猜测
会话、不改训练角色，也不从 Profile 补造现场反馈。数据库提交由
``log_range_snapshot_group`` 保证 S0/S1/S2 同组原子性。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from .capture_facts_import_service import (
    CaptureFactsImportResult,
    encode_u16be_b64,
)
from .capture_facts_wire import (
    VALID_ACTUAL_ACCUMULATION,
    VALID_ACTUAL_FREQUENCY_HZ,
    VALID_APD_FEEDBACK_MV,
    VALID_FREQUENCY_CONTROL_CODE,
    VALID_LD_FEEDBACK_MV,
    VALID_TEMPERATURE_MDEG_C,
)


def _mapping(value: object, name: str) -> dict[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} 必须是对象")
    return dict(value)


def _positive_int(value: object, name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} 必须是正整数")
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须是正整数") from exc
    if result <= 0:
        raise ValueError(f"{name} 必须是正整数")
    return result


def _repeat_number(value: object) -> int:
    """把 R0001 等重复身份映射到现有 sample_repeat 字段。"""
    match = re.search(r"(\d+)", str(value or ""))
    return max(1, int(match.group(1))) if match else 1


def _version_integer(value: object) -> int | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _volts_from_mv(value: int | None) -> int | None:
    """旧实时面板按整数伏显示；精确 mV 仍完整写入 note。"""
    return None if value is None else int(round(value / 1000.0))


def persist_capture_facts_debug_group(
    *,
    debug_session_id: object,
    imported: CaptureFactsImportResult,
    device_request: Mapping[str, object],
    matrix_group_request: Mapping[str, object],
) -> dict[str, Any]:
    """将 READY 的同一组三段事实原子写入显式活动调试会话。"""

    session_id = _positive_int(debug_session_id, "debug_session_id")
    if not isinstance(imported, CaptureFactsImportResult) or not imported.ready:
        raise ValueError("只有严格汇合 READY 的 CaptureFacts 才允许入库")
    artifact = imported.artifact
    if artifact is None:
        raise ValueError("CaptureFacts artifact 缺失")

    request = _mapping(device_request, "device_request")
    group = _mapping(matrix_group_request, "matrix_group_request")
    plan = _mapping(request.get("capture_plan"), "capture_plan")
    version = _mapping(request.get("version_chain"), "version_chain")
    truth_group_id = str(group.get("truth_group_id") or "").strip()
    repeat_id = str(group.get("repeat_id") or "").strip()
    if not truth_group_id or not repeat_id:
        raise ValueError("truth_group_id 和 repeat_id 不能为空")
    actual_position = group.get("actual_position_mm")
    actual_reflectance = group.get("actual_reflectance_percent")
    if actual_position is None or actual_reflectance is None:
        raise ValueError("正式入库必须携带滑台位置与反射率 actual")

    repeat_number = _repeat_number(repeat_id)
    group_tag = f"TCF1:{truth_group_id}:{repeat_id}"
    built = artifact.adaptation.built
    if built is None:
        raise ValueError("READY adaptation 缺 BuiltCaptureTransaction")
    from .capture_transaction_store import serialize_frame_bundle

    bundle = built.bundle
    bundle_json, bundle_sha256 = serialize_frame_bundle(bundle)
    bundle_manifest = json.loads(bundle_json)
    if bundle.truth_group_id != truth_group_id or bundle.repeat_id != repeat_id:
        raise ValueError("BuiltCaptureTransaction 与本轮真值组身份不一致")
    if bundle.profile_hash.upper() != str(request.get("expected_profile_sha256") or "").upper():
        raise ValueError("BuiltCaptureTransaction Profile 与冻结请求不一致")
    slot_map = bundle.slot_map()
    rows: list[dict[str, Any]] = []
    for stage_index, (record, logical_wave, payload) in enumerate(
        zip(
            artifact.records, artifact.logical_waves_u16,
            artifact.stage_payloads, strict=True,
        )
    ):
        if int(record.stage_id) != stage_index:
            raise ValueError("CaptureFacts artifact 阶段顺序不是 S0/S1/S2")
        accumulation = (
            record.actual_accumulation
            if record.has(VALID_ACTUAL_ACCUMULATION) else None
        )
        frequency_code = (
            record.actual_frequency_control_code
            if record.has(VALID_FREQUENCY_CONTROL_CODE) else None
        )
        frequency_hz = (
            record.actual_frequency_hz
            if record.has(VALID_ACTUAL_FREQUENCY_HZ) else None
        )
        ld_mv = record.ld_feedback_mv if record.has(VALID_LD_FEEDBACK_MV) else None
        apd_mv = record.apd_feedback_mv if record.has(VALID_APD_FEEDBACK_MV) else None
        temperature_mdeg = (
            record.temperature_mdeg_c
            if record.has(VALID_TEMPERATURE_MDEG_C) else None
        )
        provenance = {
            "truth_group_id": truth_group_id,
            "repeat_id": repeat_id,
            "capture_sequence": record.capture_sequence,
            "request_id": record.request_id,
            "stage_config_hash": record.stage_config_hash_hex,
            "record_crc32": f"{record.record_crc32:08X}",
            "actual_frequency_hz": frequency_hz,
            "actual_frequency_control_code": frequency_code,
            "actual_ld_feedback_mv": ld_mv,
            "actual_apd_feedback_mv": apd_mv,
            "temperature_mdeg_c": temperature_mdeg,
            "dataset_role": plan.get("dataset_role"),
            "profile_sha256": request.get("expected_profile_sha256"),
            "version_chain": version,
        }
        slot = slot_map.get(record.stage_id)
        if slot is None or slot.frame is None:
            raise ValueError(f"BuiltCaptureTransaction 缺 S{stage_index} FrameEnvelope")
        if tuple(slot.frame.wave_u16) != tuple(logical_wave):
            raise ValueError(f"S{stage_index} FrameEnvelope 与逻辑波形不一致")
        stage_config_json = json.dumps(
            bundle_manifest["slots"][stage_index]["frame"]["stage_config"],
            ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        )
        rows.append({
            "session_id": session_id,
            "success": True,
            "status": "CAPTURE_FACTS_READY",
            "stage": stage_index,
            "force_stage": stage_index,
            "freq_raw": frequency_code,
            "add_num_wave": accumulation,
            "device_model": version.get("device_model"),
            "mcu_uid": version.get("mcu_uid"),
            "hardware_version": _version_integer(version.get("hardware_version")),
            "software_version": _version_integer(version.get("mcu_firmware_version")),
            "firmware_fingerprint": record.firmware_build_hash_hex,
            "app_crc": record.firmware_build_hash_hex,
            "ld_vol": _volts_from_mv(ld_mv),
            "apd_vol": _volts_from_mv(apd_mv),
            "mcu_temp_x10": (
                None if temperature_mdeg is None
                else int(round(temperature_mdeg / 100.0))
            ),
            # 数据库保存剥离元数据前缀后的逻辑波形，避免前两个控制字被当成近端峰。
            "wave_count": len(logical_wave),
            "wave_b64": encode_u16be_b64(logical_wave),
            "wave_format": "u16be_b64",
            "source_tab": "slipway",
            "record_type": "slipway_aaee",
            "function_name": f"capture_facts_s{stage_index}",
            "target_mm": plan.get("truth_mm"),
            "actual_pos_mm": actual_position,
            "reflectance": str(actual_reflectance),
            "segment_idx": stage_index,
            "sample": (repeat_number - 1) * 3 + stage_index + 1,
            "sample_count": 3,
            "sample_repeat": repeat_number,
            "protocol_cycle": "S0S1S2",
            "stage_cycle_index": stage_index + 1,
            "stage_cycle_count": 3,
            "note": json.dumps(provenance, ensure_ascii=False, sort_keys=True),
            "user_tag": group_tag,
            "profile_hash": bundle.profile_hash,
            "profile_crc32": int(request.get("expected_profile_crc32") or 0),
            "profile_version": slot.frame.stage_config.profile_version,
            "profile_snapshot_json": str(request.get("profile_snapshot_json") or ""),
            "stage_config_hash": slot.frame.stage_config.stage_config_hash,
            "stage_config_snapshot_json": stage_config_json,
            "frame_bundle_json": bundle_json,
            "frame_bundle_sha256": bundle_sha256,
        })

    from core.debug_db import log_range_snapshot_group

    result = log_range_snapshot_group(session_id, rows)
    if result.get("success") is not True:
        raise RuntimeError(str(result.get("status") or result.get("error")))
    return {
        **result,
        "truth_group_id": truth_group_id,
        "repeat_id": repeat_id,
        "stage_names": ["S0", "S1", "S2"],
    }


__all__ = ["persist_capture_facts_debug_group"]
