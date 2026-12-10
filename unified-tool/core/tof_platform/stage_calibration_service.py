"""统一训练台01～03的分段策略参数确认服务。

本模块只生成滑台试验计划并只读诊断历史 i2 数据。它不发送串口命令、不移动
滑台、不写数据库、不写 Flash，也不在 Python 中替代公共 C 的波形处理或阶段
决策。历史结论固定为 H1_DIAGNOSTIC，不能作为正式 Profile 发布证据。
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import math
import sqlite3
import statistics
import struct
import threading
from collections import Counter
from pathlib import Path
from typing import Any, Mapping


SCHEMA_VERSION = 1
DEFAULT_DB_PATH = Path(r"E:\phase1\debug_toll\unified-tool\data\i2_debug.db")
_STAGES = ("S0", "S1", "S2")
_REGRESSION_CACHE: dict[str, dict[str, Any]] = {}
_REGRESSION_CACHE_LOCK = threading.RLock()
_REGRESSION_CACHE_MAX = 8
_HISTORY_IDENTITY_COLUMNS = (
    "stage_config_hash",
    "stage_config_snapshot",
    "stage_config_snapshot_json",
    "profile_hash",
    "profile_crc32",
    "profile_sha256",
    "acquisition_profile_hash",
    "profile_version",
    "profile_snapshot_json",
    "frame_bundle_json",
    "frame_bundle_sha256",
)
_HISTORY_CAPTURE_PROOF_COLUMNS = (
    "source_tab",
    "record_type",
    "function_name",
    "protocol_cycle",
    "stage_cycle_index",
    "stage_cycle_count",
    "mcu_temp_x10",
)
_STAGE_CONFIG_REQUIRED_FIELDS = (
    "stage_id",
    "stage_config_hash",
    "profile_version",
    "tuning_mode",
    "frequency_low_hz",
    "frequency_high_hz",
    "frequency_set_hz",
    "frequency_set_control_code",
    "ld_setpoint_mv",
    "apd_setpoint_mv",
    "tx_pulse_width_code",
    "accumulation_budget",
    "wave_sample_count",
    "sample_window_start_bins",
    "physical_bin_offset_q16",
    "delay_q16_bins",
    "sample_period_ps",
)


class StageCalibrationError(ValueError):
    """输入计划、历史数据身份或三段配对不满足确认闭环时抛出。"""


def _regression_cache_key(
    source: Mapping[str, Any], path: Path, *, strict_public_c: bool,
    frozen_candidate_profile: Any = None,
) -> str:
    """生成回归缓存身份；文件、请求或候选Profile变化都会自动失效。"""

    db_identity: dict[str, Any] = {}
    # SQLite可能只更新-WAL而主库mtime暂时不变；三件套一起绑定，避免新数据误命中。
    for suffix in ("", "-wal", "-shm"):
        item = Path(str(path) + suffix)
        try:
            stat = item.stat()
            db_identity[suffix or "main"] = {
                "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
            }
        except OSError:
            db_identity[suffix or "main"] = {"missing": True}
    profile_sha = (
        frozen_candidate_profile if isinstance(frozen_candidate_profile, str)
        else getattr(frozen_candidate_profile, "content_sha256", None)
    )
    relevant = {
        key: value for key, value in source.items()
        if key not in {"compact_response"}
    }
    relevant["_strict_public_c"] = bool(strict_public_c)
    relevant["_frozen_candidate_sha256"] = profile_sha
    payload = json.dumps(
        {"request": relevant, "db": db_identity,
         "dll_sha256": "63BAC6E800EC197D06FB7730947FAE6DB911245E500366FC696AAC33807AF4E0"},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _regression_cache_get(key: str) -> dict[str, Any] | None:
    with _REGRESSION_CACHE_LOCK:
        result = _REGRESSION_CACHE.get(key)
        return copy.deepcopy(result) if result is not None else None


def _regression_cache_put(key: str, result: dict[str, Any], *aliases: str) -> None:
    with _REGRESSION_CACHE_LOCK:
        for cache_key in (key, *aliases):
            _REGRESSION_CACHE[cache_key] = copy.deepcopy(result)
        while len(_REGRESSION_CACHE) > _REGRESSION_CACHE_MAX:
            _REGRESSION_CACHE.pop(next(iter(_REGRESSION_CACHE)))


def _strict_session_profile_source(
    source: Mapping[str, Any], complete_groups: list[Mapping[str, Any]]
) -> dict[str, Any]:
    """从同一会话三段帧恢复唯一Profile及三段配置外部身份。"""

    rows = [
        row for group in complete_groups
        for row in (group.get("stages") or {}).values()
    ]
    if not rows:
        raise StageCalibrationError("正式公共C回归没有完整三段原子事务")
    fields = (
        "profile_snapshot_json", "profile_hash",
        "profile_crc32", "profile_version",
    )
    unique: dict[str, Any] = {}
    missing: list[str] = []
    for name in fields:
        raw_values = [str(row.get(name) or "").strip() for row in rows]
        values = {value for value in raw_values if value}
        # 正式同帧准入要求每一段、每一组都携带完整Profile证据。
        # 不能因为同会话其他行存在同值，就替缺失行恢复或补造Profile。
        if any(not value for value in raw_values):
            missing.append(name + "缺失")
        elif len(values) != 1:
            missing.append(name + ("不一致" if values else "缺失"))
        else:
            unique[name] = next(iter(values))
    if missing:
        raise StageCalibrationError(
            "正式公共C回归缺同帧RangingProfile证据: " + ", ".join(missing))
    enriched = dict(source)
    enriched.update({
        "profile_snapshot_json": unique["profile_snapshot_json"],
        "expected_profile_sha256": unique["profile_hash"].upper(),
        "expected_profile_crc32": int(unique["profile_crc32"]),
        "expected_profile_version": int(unique["profile_version"]),
    })
    stage_inputs = dict(enriched.get("stages") or {})
    for stage_number, stage_name in enumerate(("s0", "s1", "s2")):
        stage_rows = [
            (group.get("stages") or {}).get(stage_number)
            for group in complete_groups
        ]
        snapshots = {
            str(row.get("stage_config_snapshot_json") or "").strip()
            for row in stage_rows if isinstance(row, Mapping)
        }
        snapshots.discard("")
        hashes = {
            str(row.get("stage_config_hash") or "").strip().upper()
            for row in stage_rows if isinstance(row, Mapping)
        }
        hashes.discard("")
        if len(snapshots) != 1 or len(hashes) != 1:
            raise StageCalibrationError(
                f"正式公共C回归{stage_name.upper()}同帧StageConfig缺失或不一致")
        stage_inputs[stage_name] = {
            **dict(stage_inputs.get(stage_name) or {}),
            "stage_config_snapshot_json": next(iter(snapshots)),
            "expected_stage_config_hash": next(iter(hashes)),
        }
    enriched["stages"] = stage_inputs
    return enriched


def _legacy_i2_reconstruction_proof(
    complete_groups: list[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """识别可进入旧i2采集适配器的纯历史三段会话。

    这里只证明三段来自原滑台S0/S1/S2循环并且保留了原始波形、实际累加、
    频率控制码和硬件记录；它不把后来重建的Profile冒充采集时同帧身份。
    一旦任一行已经携带部分新身份字段，必须回到严格门报错，禁止混用两套来源。
    """

    if not complete_groups:
        return None
    rows = [
        (group, stage, row)
        for group in complete_groups
        for stage, row in (group.get("stages") or {}).items()
    ]
    if not rows or any(not isinstance(row, Mapping) for _, _, row in rows):
        return None
    identity_fields = (
        "profile_snapshot_json", "profile_hash", "profile_crc32",
        "profile_version", "stage_config_hash",
        "stage_config_snapshot_json", "frame_bundle_json",
        "frame_bundle_sha256",
    )
    if any(
        row.get(name) not in (None, "")
        for _, _, row in rows for name in identity_fields
    ):
        return None
    for group, stage, row in rows:
        expected_stage = int(stage)
        if (
            str(group.get("repeat_key") or "") == "LEGACY_UNGROUPED"
            or str(row.get("protocol_cycle") or "").upper() != "S0S1S2"
            or str(row.get("source_tab") or "").lower() != "slipway"
            or str(row.get("record_type") or "").lower() != "slipway_aaee"
            or str(row.get("function_name") or "").lower()
               != f"i2_aaee_stage{expected_stage}"
            # S0 的合法阶段值就是 0，不能用 ``value or -1``，否则会把
            # 完整的 S0 原始帧误判成缺失。这里统一走严格整数解析。
            or _integer(row.get("force_stage"), "force_stage", 0, 2)
               != expected_stage
            or int(row.get("stage_cycle_index") or 0) != expected_stage + 1
            or int(row.get("stage_cycle_count") or 0) != 3
            or not str(row.get("wave_b64") or "").strip()
        ):
            return None
        _integer(row.get("add_num_wave"), "add_num_wave", 1, 0xFFFFFFFF)
        _integer(row.get("freq_raw"), "freq_raw", 0, 0xFFFF)
        _integer(row.get("wave_count"), "wave_count", 1, 2700)
    return {
        "mode": "RECONSTRUCTED_LEGACY_I2",
        "adapter": "H1_I2_RAW_STAGE_CAPTURE_ADAPTER",
        "source_facts": [
            "wave_b64", "add_num_wave", "freq_raw", "wave_count",
            "ld_vol", "apd_vol", "mcu_temp_x10",
            "protocol_cycle", "sample_repeat",
        ],
        "reconstructed_facts": [
            "RangingProfile", "StageConfigSnapshot", "VersionChain",
            "sample_window_start_bins", "physical_bin_offset_q16",
            "delay_q16_bins", "sample_period_ps",
        ],
        "truth_group_count": len(complete_groups),
        "release_eligible": False,
    }


def _number(value: Any, path: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StageCalibrationError(f"{path} 必须是数值")
    result = float(value)
    if not minimum <= result <= maximum:
        raise StageCalibrationError(f"{path} 必须在 {minimum}..{maximum} 范围内")
    return result


def _integer(value: Any, path: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise StageCalibrationError(f"{path} 必须是整数")
    if not minimum <= value <= maximum:
        raise StageCalibrationError(f"{path} 必须在 {minimum}..{maximum} 范围内")
    return value


def _stage_spec(source: Mapping[str, Any], stage: str, blind_end_mm: int) -> dict[str, Any]:
    raw = source.get(stage.lower())
    if not isinstance(raw, Mapping):
        raise StageCalibrationError(f"stages.{stage.lower()} 必须是对象")
    points = raw.get("points_mm")
    if not isinstance(points, list) or not 3 <= len(points) <= 20:
        raise StageCalibrationError(
            f"stages.{stage.lower()}.points_mm 必须包含3..20个自动等距点"
        )
    point_values = [round(_number(value, f"stages.{stage.lower()}.points_mm", 0, 2_000_000)) for value in points]
    if len(set(point_values)) != len(point_values):
        raise StageCalibrationError(f"stages.{stage.lower()}.points_mm 不允许重复")
    if any(value <= blind_end_mm for value in point_values):
        raise StageCalibrationError(
            f"stages.{stage.lower()}.points_mm 含物理盲区点，必须先排除再自动补点"
        )
    anchor_mm = round(_number(raw.get("anchor_mm"), f"stages.{stage.lower()}.anchor_mm", 0, 2_000_000))
    if anchor_mm <= blind_end_mm:
        raise StageCalibrationError(f"stages.{stage.lower()}.anchor_mm 必须位于物理盲区外")
    redundancy_mm = round(_number(raw.get("redundancy_mm"), f"stages.{stage.lower()}.redundancy_mm", 0, 500_000))
    interval_start_mm = round(_number(
        raw.get("interval_start_mm", min(point_values)),
        f"stages.{stage.lower()}.interval_start_mm", 0, 2_000_000,
    ))
    interval_end_mm = round(_number(
        raw.get("interval_end_mm", max(point_values)),
        f"stages.{stage.lower()}.interval_end_mm", 0, 2_000_000,
    ))
    explicit_interval = "interval_start_mm" in raw or "interval_end_mm" in raw
    if explicit_interval and point_values != sorted(point_values):
        raise StageCalibrationError(f"stages.{stage.lower()}.points_mm 自动等距点必须递增")
    if min(point_values) != interval_start_mm or max(point_values) != interval_end_mm:
        raise StageCalibrationError(
            f"stages.{stage.lower()} 的自动等距点必须精确保留区间起点和终点"
        )
    if explicit_interval:
        expected_points = [round(
            interval_start_mm
            + (interval_end_mm - interval_start_mm) * index / (len(point_values) - 1)
        ) for index in range(len(point_values))]
        if point_values != expected_points:
            raise StageCalibrationError(
                f"stages.{stage.lower()}.points_mm 必须由区间端点自动等距生成"
            )
    if not interval_start_mm <= anchor_mm <= interval_end_mm:
        raise StageCalibrationError(f"stages.{stage.lower()}.anchor_mm 必须位于本段覆盖区间内")
    if explicit_interval and interval_end_mm != anchor_mm + redundancy_mm:
        raise StageCalibrationError(
            f"stages.{stage.lower()}.interval_end_mm 必须等于锚点加冗余"
        )
    base_ld_vbr = _integer(raw.get("base_ld_vbr"), f"stages.{stage.lower()}.base_ld_vbr", 1, 250)
    candidate_ld_vbr = _integer(raw.get("candidate_ld_vbr"), f"stages.{stage.lower()}.candidate_ld_vbr", 1, 250)
    # APD属于初始硬件工作点，不参与后续LD正负20搜索；旧请求按当前产品默认120兼容。
    apd_vbr = _integer(raw.get("apd_vbr", 120), f"stages.{stage.lower()}.apd_vbr", 1, 250)
    if stage == "S2":
        if candidate_ld_vbr != base_ld_vbr:
            raise StageCalibrationError("S2固定最高资源档，candidate_ld_vbr 必须等于 base_ld_vbr")
    elif abs(candidate_ld_vbr - base_ld_vbr) > 20:
        raise StageCalibrationError(f"{stage}候选LD必须位于基准值正负20 VBR内")
    return {
        "stage_id": stage,
        "anchor_mm": anchor_mm,
        "redundancy_mm": redundancy_mm,
        "interval_start_mm": interval_start_mm,
        "interval_end_mm": interval_end_mm,
        "point_count": len(point_values),
        "points_mm": point_values,
        "base_ld_vbr": base_ld_vbr,
        "candidate_ld_vbr": candidate_ld_vbr,
        "apd_vbr": apd_vbr,
    }


def _request(source: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(source, Mapping):
        raise StageCalibrationError("请求必须是对象")
    blind_end_mm = round(_number(source.get("optical_blind_end_mm"), "optical_blind_end_mm", 0, 500_000))
    reflectances = source.get("reflectances")
    if not isinstance(reflectances, list) or not reflectances:
        raise StageCalibrationError("reflectances 必须是非空数组")
    reflectance_values = sorted({round(_number(value, "reflectances", 1, 100), 3) for value in reflectances})
    repeats = _integer(source.get("repeat_count"), "repeat_count", 1, 100)
    stages = source.get("stages")
    if not isinstance(stages, Mapping):
        raise StageCalibrationError("stages 必须是对象")
    stage_specs = [_stage_spec(stages, stage, blind_end_mm) for stage in _STAGES]
    unique_positions = sorted({
        point for spec in stage_specs for point in spec["points_mm"]
    })
    missing_anchors = [
        spec["anchor_mm"] for spec in stage_specs
        if spec["anchor_mm"] not in unique_positions
    ]
    if missing_anchors:
        raise StageCalibrationError(
            "所有覆盖锚点都必须存在于合并后的滑台执行位置中: "
            + ", ".join(str(value) for value in missing_anchors)
        )

    generation = source.get("point_generation")
    generation_result: dict[str, Any] | None = None
    if generation is not None:
        if not isinstance(generation, Mapping):
            raise StageCalibrationError("point_generation 必须是对象")
        mode = str(generation.get("mode") or "").strip()
        if mode != "EQUAL_INTERVAL_ENDPOINTS_V1":
            raise StageCalibrationError("point_generation.mode 不受支持")
        points_per_stage = _integer(
            generation.get("points_per_stage"), "point_generation.points_per_stage", 3, 20
        )
        if any(spec["point_count"] != points_per_stage for spec in stage_specs):
            raise StageCalibrationError("三段自动等距点数与 point_generation 不一致")
        declared_positions = generation.get("unique_positions_mm")
        if declared_positions is not None:
            if not isinstance(declared_positions, list):
                raise StageCalibrationError("point_generation.unique_positions_mm 必须是数组")
            declared_values = sorted({
                round(_number(value, "point_generation.unique_positions_mm", 0, 2_000_000))
                for value in declared_positions
            })
            if declared_values != unique_positions:
                raise StageCalibrationError("前端声明的去重点位与三段自动点位不一致")
        generation_result = {
            "mode": mode,
            "points_per_stage": points_per_stage,
            "requested_effective_start_mm": generation.get("requested_effective_start_mm"),
            "effective_start_mm": generation.get("effective_start_mm"),
        }
    return {
        "optical_blind_end_mm": blind_end_mm,
        "reflectances": reflectance_values,
        "repeat_count": repeats,
        "stages": stage_specs,
        "point_generation": generation_result,
    }


def build_stage_calibration_plan(source: Mapping[str, Any]) -> dict[str, Any]:
    """生成01试验编排；物理盲区只作为排除条件，绝不产生采集组。"""

    request = _request(source)
    points = sorted({point for spec in request["stages"] for point in spec["points_mm"]})
    labels: dict[int, list[str]] = {point: [] for point in points}
    for spec in request["stages"]:
        stage = str(spec["stage_id"])
        for point in spec["points_mm"]:
            labels[point].append(f"{stage}_INTERVAL")
        labels[spec["interval_start_mm"]].append(f"{stage}_START")
        labels[spec["anchor_mm"]].append(f"{stage}_ANCHOR")
        labels[spec["interval_end_mm"]].append(f"{stage}_END")
    position_labels = [
        {"position_mm": point, "labels": list(dict.fromkeys(labels[point]))}
        for point in points
    ]
    groups: list[dict[str, Any]] = []
    for reflectance in request["reflectances"]:
        for point_mm in points:
            for repeat_index in range(1, request["repeat_count"] + 1):
                groups.append({
                    "truth_group_id": f"STAGECAL-R{reflectance:g}-P{point_mm}-N{repeat_index}",
                    "position_mm": point_mm,
                    "reflectance": reflectance,
                    "repeat_index": repeat_index,
                    "force_stages": list(_STAGES),
                    "coverage_labels": list(dict.fromkeys(labels[point_mm])),
                })
    return {
        "success": True,
        "software_flow_completed": True,
        "training_qualified": False,
        "training_ready": False,
        "schema_version": SCHEMA_VERSION,
        "operation": "BUILD_STAGE_CALIBRATION_PLAN",
        "mode": "PLAN_ONLY",
        "evidence_level": "PLAN_NOT_CAPTURED",
        "read_only": True,
        "command_sent": False,
        "device_connected": False,
        "slipway_moved": False,
        "capture_started": False,
        "production_database_written": False,
        "flash_written": False,
        "release_eligible": False,
        "admission": {
            "qualified": False,
            "required_repeat_count": request["repeat_count"],
            "min_complete_repeat_count": 0,
            "repeat_count_qualified": False,
            "unique_mapping_qualified": False,
            "stage_config_identity_qualified": False,
            "coverage_qualified": False,
            "selected_position_count": 0,
            "actual_complete_group_count": 0,
            "issues": [{
                "code": "PLAN_NOT_CAPTURED",
                "detail": "当前结果只生成采集计划，尚无历史数据可执行训练准入。",
            }],
        },
        "qualification": {
            "status": "PLAN_ONLY_NOT_CAPTURED",
            "software_flow_completed": True,
            "training_qualified": False,
            "training_ready": False,
            "performance_status": "NOT_EVALUATED",
            "release_eligible": False,
            "success_semantics": "success仅表示计划生成软件流程完成，不表示数据、训练或性能通过。",
        },
        "plan": {
            **request,
            "unique_positions_mm": points,
            "position_labels": position_labels,
            "truth_group_count": len(groups),
            "groups": groups,
            "capture_rule": "关键边界生成三段等距点；合并去重后每个有效位置均强制采S0、S1、S2。",
        },
    }


def _decode_u16be(value: Any) -> list[int]:
    if not isinstance(value, str) or not value.strip():
        return []
    try:
        raw = base64.b64decode(value, validate=True)
    except Exception:
        return []
    if len(raw) < 2 or len(raw) % 2:
        return []
    return list(struct.unpack(f">{len(raw) // 2}H", raw))


def _distance_error(row: Mapping[str, Any], position_mm: int) -> float | None:
    value = row.get("distance_mm")
    if not isinstance(value, (int, float)) or value <= 0:
        return None
    return float(value) - float(position_mm)


def _signal_features(row: Mapping[str, Any]) -> dict[str, Any]:
    peak = row.get("peak_val")
    noise = row.get("noise_max")
    accumulation = row.get("add_num_wave")
    signal = None
    amp_norm100 = None
    if isinstance(peak, (int, float)) and isinstance(noise, (int, float)):
        signal = max(0.0, float(peak) - float(noise))
        if isinstance(accumulation, (int, float)) and accumulation > 0:
            amp_norm100 = round(signal * 100.0 / float(accumulation))
    return {
        "peak_val": peak,
        "noise_max": noise,
        "signal_margin": signal,
        "amp_norm100": amp_norm100,
        "pulse_width": row.get("pulse_width"),
        "freq_raw": row.get("freq_raw"),
        "add_num_wave": accumulation,
        "actual_accumulation": accumulation,
        "ld_vol": row.get("ld_vol"),
    }


def _identity_text(value: Any) -> str | None:
    """把可比较身份规范为大写文本；空值不被伪造成有效身份。"""

    if value is None:
        return None
    text = str(value).strip()
    return text.upper() if text else None


def _stage_config_snapshot(value: Any) -> tuple[Mapping[str, Any] | None, list[str]]:
    """解析完整 StageConfigSnapshot；任一权威字段缺失都保持失败关闭。"""

    parsed = value
    if isinstance(parsed, (bytes, bytearray)):
        try:
            parsed = bytes(parsed).decode("utf-8")
        except UnicodeDecodeError:
            return None, list(_STAGE_CONFIG_REQUIRED_FIELDS)
    if isinstance(parsed, str):
        if not parsed.strip():
            return None, list(_STAGE_CONFIG_REQUIRED_FIELDS)
        try:
            parsed = json.loads(parsed)
        except (TypeError, ValueError):
            return None, list(_STAGE_CONFIG_REQUIRED_FIELDS)
    if not isinstance(parsed, Mapping):
        return None, list(_STAGE_CONFIG_REQUIRED_FIELDS)
    nested = parsed.get("stage_config")
    if isinstance(nested, Mapping):
        parsed = nested
    missing = [name for name in _STAGE_CONFIG_REQUIRED_FIELDS if name not in parsed]
    return parsed, missing


def _first_identity(source: Mapping[str, Any], names: tuple[str, ...]) -> str | None:
    for name in names:
        value = _identity_text(source.get(name))
        if value is not None:
            return value
    return None


def _expected_profile_identity(source: Mapping[str, Any]) -> str | None:
    direct = _first_identity(
        source,
        ("expected_profile_sha256", "profile_hash", "profile_sha256", "acquisition_profile_hash"),
    )
    if direct is not None:
        return direct
    nested = source.get("profile_identity")
    if isinstance(nested, Mapping):
        return _first_identity(
            nested,
            ("content_sha256", "profile_hash", "profile_sha256", "acquisition_profile_hash"),
        )
    return None


def _expected_stage_config_identity(source: Mapping[str, Any], stage_id: str) -> str | None:
    stages = source.get("stages")
    if not isinstance(stages, Mapping):
        return None
    stage = stages.get(stage_id.lower())
    if not isinstance(stage, Mapping):
        return None
    direct = _first_identity(stage, ("expected_stage_config_hash", "stage_config_hash"))
    if direct is not None:
        return direct
    snapshot, _ = _stage_config_snapshot(
        stage.get("stage_config_snapshot", stage.get("stage_config_snapshot_json"))
    )
    return _identity_text(snapshot.get("stage_config_hash")) if snapshot is not None else None


def _selected_row_identity(
    source: Mapping[str, Any], spec: Mapping[str, Any], row: Mapping[str, Any]
) -> dict[str, Any]:
    """只比较历史行中可证明的身份；缺字段必须保持不完整而不是猜测。"""

    expected_ld = int(spec["candidate_ld_vbr"])
    observed_ld = row.get("ld_vol")
    if isinstance(observed_ld, bool) or not isinstance(observed_ld, (int, float)):
        ld_status = "LD_IDENTITY_MISSING"
    elif float(observed_ld) != float(expected_ld):
        ld_status = "LD_IDENTITY_MISMATCH"
    else:
        ld_status = "LD_IDENTITY_MATCH"

    expected_stage_hash = _expected_stage_config_identity(source, str(spec["stage_id"]))
    snapshot_value = row.get("stage_config_snapshot")
    if snapshot_value is None:
        snapshot_value = row.get("stage_config_snapshot_json")
    snapshot, snapshot_missing_fields = _stage_config_snapshot(snapshot_value)
    snapshot_complete = snapshot is not None and not snapshot_missing_fields
    observed_stage_hash = _first_identity(row, ("stage_config_hash",))
    if observed_stage_hash is None and snapshot is not None:
        observed_stage_hash = _identity_text(snapshot.get("stage_config_hash"))
    if expected_stage_hash is not None and observed_stage_hash is not None and expected_stage_hash != observed_stage_hash:
        stage_config_status = "STAGE_CONFIG_IDENTITY_MISMATCH"
    elif expected_stage_hash is not None and observed_stage_hash is not None and snapshot_complete:
        stage_config_status = "STAGE_CONFIG_IDENTITY_MATCH"
    else:
        stage_config_status = "STAGE_CONFIG_IDENTITY_INCOMPLETE"

    expected_profile_hash = _expected_profile_identity(source)
    observed_profile_hash = _first_identity(
        row, ("profile_hash", "profile_sha256", "acquisition_profile_hash")
    )
    if expected_profile_hash is not None and observed_profile_hash is not None and expected_profile_hash != observed_profile_hash:
        profile_status = "PROFILE_IDENTITY_MISMATCH"
    elif expected_profile_hash is not None and observed_profile_hash is not None:
        profile_status = "PROFILE_IDENTITY_MATCH"
    else:
        profile_status = "PROFILE_IDENTITY_INCOMPLETE"

    statuses = (ld_status, stage_config_status, profile_status)
    mismatch = any(value.endswith("_MISMATCH") for value in statuses)
    qualified = statuses == (
        "LD_IDENTITY_MATCH",
        "STAGE_CONFIG_IDENTITY_MATCH",
        "PROFILE_IDENTITY_MATCH",
    )
    return {
        "status": (
            "CONFIG_IDENTITY_MATCH"
            if qualified
            else "CONFIG_IDENTITY_MISMATCH"
            if mismatch
            else "CONFIG_IDENTITY_INCOMPLETE"
        ),
        "qualified": qualified,
        "candidate_ld_vbr": expected_ld,
        "observed_ld_vbr": observed_ld,
        "ld_status": ld_status,
        "expected_stage_config_hash": expected_stage_hash,
        "observed_stage_config_hash": observed_stage_hash,
        "stage_config_snapshot_present": snapshot is not None,
        "stage_config_snapshot_complete": snapshot_complete,
        "stage_config_snapshot_missing_fields": snapshot_missing_fields,
        "stage_config_status": stage_config_status,
        "expected_profile_hash": expected_profile_hash,
        "observed_profile_hash": observed_profile_hash,
        "profile_status": profile_status,
    }


def _h1_gate_candidate(spec: Mapping[str, Any], history: Mapping[int, Mapping[int, Mapping[str, Any]]]) -> dict[str, Any]:
    """从最近锚点提取原始特征候选；定点Q16权重仍必须等待完整公共C输入。"""

    stage_number = int(str(spec["stage_id"])[1])
    position_mm = _nearest_position(history, int(spec["anchor_mm"]), 1_500)
    if position_mm is None:
        return {"stage_id": spec["stage_id"], "status": "MISSING_ANCHOR"}
    row = history[position_mm][stage_number]
    features = _signal_features(row)
    peak = features["peak_val"]
    noise = features["noise_max"]
    accumulation = features["add_num_wave"]
    if not isinstance(peak, (int, float)) or not isinstance(noise, (int, float)) or not isinstance(accumulation, (int, float)) or accumulation <= 0:
        return {"stage_id": spec["stage_id"], "status": "ANCHOR_FEATURE_MISSING"}
    margin = float(peak) - float(noise)
    candidate = {
        "stage_id": spec["stage_id"],
        "status": "H1_CANDIDATE_ONLY",
        "planned_anchor_mm": spec["anchor_mm"],
        "history_anchor_mm": position_mm,
        "history_offset_mm": position_mm - int(spec["anchor_mm"]),
        "strength_margin_raw_min": margin,
        "strength_margin_per_acc_min": margin / float(accumulation),
        "snr_ratio_min": float(peak) / float(noise) if float(noise) > 0 else None,
        "width_observed": features["pulse_width"],
        "frequency_observed": features["freq_raw"],
        "actual_accumulation": accumulation,
        "ld_vbr": features["ld_vol"],
        "apd_vbr": row.get("apd_vol"),
        "reason": "单次历史锚点只能形成原始特征候选；Q16尺度、权重、重试和正式门限等待完整配置及重复新采。",
    }
    if spec["stage_id"] == "S0":
        candidate["candidate_actions"] = {
            "accept_min_strength_margin_per_acc": candidate["strength_margin_per_acc_min"],
            "goto_s1_below_strength_margin_per_acc": candidate["strength_margin_per_acc_min"],
            "goto_s2": "NOT_IDENTIFIED_H1",
        }
    elif spec["stage_id"] == "S1":
        candidate["candidate_actions"] = {
            "accept_min_strength_margin_per_acc": candidate["strength_margin_per_acc_min"],
            "goto_s2_below_strength_margin_per_acc": candidate["strength_margin_per_acc_min"],
        }
    return candidate


def _stage_gate_boundary(
    history: Mapping[int, Mapping[int, Mapping[str, Any]]],
    complete_groups: list[Mapping[str, Any]],
    *,
    boundary_id: str,
    stage_number: int,
    planned_mm: int,
) -> dict[str, Any]:
    """从指定距离的强采阶段提取调频跳段二维边界，频率统一向上留10%冗余。"""

    history_mm = _nearest_position(history, planned_mm, 1_500)
    if history_mm is None:
        return {
            "boundary_id": boundary_id,
            "status": "H1_CANDIDATE_ONLY",
            "candidate_type": "FIELD_CANDIDATE",
            "field_status": "MISSING_BOUNDARY_POINT",
            "planned_mm": planned_mm,
            "amp_norm100": None,
            "freq_boundary_raw": None,
            "freq_gate_raw": None,
            "training_ready": False,
            "release_eligible": False,
        }
    rows = [
        group["stages"][stage_number]
        for group in complete_groups
        if int(group["position_mm"]) == history_mm
    ]
    samples = []
    for row in rows:
        features = _signal_features(row)
        if isinstance(features.get("amp_norm100"), (int, float)) and isinstance(features.get("freq_raw"), (int, float)):
            samples.append((row, features))
    if not samples:
        row = history[history_mm][stage_number]
        features = _signal_features(row)
        return {
            "boundary_id": boundary_id,
            "status": "H1_CANDIDATE_ONLY",
            "candidate_type": "FIELD_CANDIDATE",
            "field_status": "BOUNDARY_FEATURE_MISSING",
            "planned_mm": planned_mm,
            "history_mm": history_mm,
            "record_id": row.get("id"),
            "record_ids": [row.get("id")],
            "amp_norm100": None,
            "freq_boundary_raw": features.get("freq_raw"),
            "freq_gate_raw": None,
            "training_ready": False,
            "release_eligible": False,
        }
    amp_values = sorted(int(features["amp_norm100"]) for _, features in samples)
    freq_values = sorted(round(float(features["freq_raw"])) for _, features in samples)
    middle = len(samples) // 2
    amp_norm100 = amp_values[middle] if len(samples) % 2 else round((amp_values[middle - 1] + amp_values[middle]) / 2)
    freq_boundary = freq_values[middle] if len(samples) % 2 else round((freq_values[middle - 1] + freq_values[middle]) / 2)
    representative_row, representative_features = min(
        samples,
        key=lambda item: (
            abs(int(item[1]["amp_norm100"]) - amp_norm100),
            abs(round(float(item[1]["freq_raw"])) - freq_boundary),
            int(item[0].get("id") or 0),
        ),
    )
    return {
        "boundary_id": boundary_id,
        "status": "H1_CANDIDATE_ONLY",
        "candidate_type": "FIELD_CANDIDATE",
        "field_status": "FIELD_CANDIDATE",
        "training_ready": False,
        "release_eligible": False,
        "stage_id": f"S{stage_number}",
        "planned_mm": planned_mm,
        "history_mm": history_mm,
        "record_id": representative_row.get("id"),
        "record_ids": [int(row.get("id") or 0) for row, _ in samples],
        "support_sample_count": len(samples),
        "amp_norm100_range": [min(amp_values), max(amp_values)],
        "freq_raw_range": [min(freq_values), max(freq_values)],
        "amp_norm100": amp_norm100,
        "freq_boundary_raw": freq_boundary,
        "freq_redundancy_percent": 10,
        "freq_gate_raw": math.ceil(freq_boundary * 1.10),
        "peak_val": representative_features.get("peak_val"),
        "noise_max": representative_features.get("noise_max"),
        "actual_accumulation": representative_features.get("actual_accumulation"),
        "reason": "边界值取同一真值位置全部完整重复样本的中位候选；距离和反射率只用于离线标签，MCU在线只消费amp_norm100与freq_gate_raw。",
    }


def _stage_gate_boundaries(
    request: Mapping[str, Any],
    history: Mapping[int, Mapping[int, Mapping[str, Any]]],
    complete_groups: list[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """输出三条锚点边界；14米和30米仅用于覆盖冗余验证。"""

    specs = {spec["stage_id"]: spec for spec in request["stages"]}
    s0_anchor = int(specs["S0"]["anchor_mm"])
    # S1锚点28米同时定义S0直跳S2和S1跳S2；30米不得参与门限提取。
    s1_boundary = int(specs["S1"]["anchor_mm"])
    return [
        _stage_gate_boundary(history, complete_groups, boundary_id="S0_ACCEPT_TO_S1", stage_number=0, planned_mm=s0_anchor),
        _stage_gate_boundary(history, complete_groups, boundary_id="S0_DIRECT_TO_S2", stage_number=0, planned_mm=s1_boundary),
        _stage_gate_boundary(history, complete_groups, boundary_id="S1_ACCEPT_TO_S2", stage_number=1, planned_mm=s1_boundary),
    ]


def _row_is_usable(row: Mapping[str, Any], position_mm: int, error_limit_mm: int) -> bool:
    error = _distance_error(row, position_mm)
    features = _signal_features(row)
    return bool(
        error is not None
        and abs(error) <= error_limit_mm
        and isinstance(features["signal_margin"], (int, float))
        and features["signal_margin"] > 0
    )


def _load_history(
    db_path: Path, session_id: int, reflectance: float, blind_end_mm: int
) -> tuple[
    dict[int, dict[int, Mapping[str, Any]]],
    dict[int, dict[str, Any]],
    list[dict[str, Any]],
]:
    """只读保留每个位置的重复组，并另外选择最新完整组供字段诊断。"""

    connection = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        columns = {
            str(row["name"])
            for row in connection.execute("PRAGMA table_info(range_snapshots)")
        }
        repeat_column = "sample_repeat" if "sample_repeat" in columns else "NULL AS sample_repeat"
        group_column = "user_tag" if "user_tag" in columns else "NULL AS user_tag"
        identity_columns = ", ".join(
            name if name in columns else f"NULL AS {name}"
            for name in _HISTORY_IDENTITY_COLUMNS
        )
        capture_proof_columns = ", ".join(
            name if name in columns else f"NULL AS {name}"
            for name in _HISTORY_CAPTURE_PROOF_COLUMNS
        )
        rows = connection.execute(
            f"""
            SELECT id, session_id, actual_pos_mm, target_mm, reflectance, force_stage,
                   distance_mm, peak_val, noise_max, pulse_width, freq_raw, add_num_wave,
                   ld_vol, apd_vol, wave_b64, wave_count, wave_format, peak_pos,
                   {repeat_column}, {group_column}, {identity_columns},
                   {capture_proof_columns}
            FROM range_snapshots
            WHERE session_id = ? AND force_stage IN (0, 1, 2)
            ORDER BY id
            """,
            (session_id,),
        ).fetchall()
    finally:
        connection.close()
    candidates: dict[int, dict[str, dict[int, list[Mapping[str, Any]]]]] = {}
    for raw in rows:
        row = dict(raw)
        row_reflectance = row.get("reflectance")
        try:
            if abs(float(row_reflectance) - reflectance) > 0.001:
                continue
            position_mm = round(float(row.get("actual_pos_mm") or row.get("target_mm")))
        except (TypeError, ValueError):
            continue
        if position_mm < blind_end_mm:
            continue
        stage = row.get("force_stage")
        if stage not in (0, 1, 2):
            continue
        repeat_key = str(
            row.get("user_tag") or row.get("sample_repeat") or "LEGACY_UNGROUPED"
        )
        candidates.setdefault(position_mm, {}).setdefault(repeat_key, {}).setdefault(
            int(stage), []
        ).append(row)

    # 同一位置的每个重复键独立判定完整性，禁止跨重复键拼成三段组。
    grouped: dict[int, dict[int, Mapping[str, Any]]] = {}
    position_statistics: dict[int, dict[str, Any]] = {}
    complete_groups: list[dict[str, Any]] = []
    for position_mm, repeats in candidates.items():
        complete = [
            (
                repeat_key,
                {stage: stage_rows[0] for stage, stage_rows in stages.items()},
            )
            for repeat_key, stages in repeats.items()
            if set(stages) == {0, 1, 2}
            and all(len(stage_rows) == 1 for stage_rows in stages.values())
        ]
        incomplete = [
            {
                "repeat_key": repeat_key,
                "available_stages": [f"S{stage}" for stage in sorted(stages)],
                "missing_stages": [f"S{stage}" for stage in (0, 1, 2) if stage not in stages],
                "stage_row_counts": {
                    f"S{stage}": len(stage_rows)
                    for stage, stage_rows in sorted(stages.items())
                },
                "duplicate_stage_rows": [
                    f"S{stage}" for stage, stage_rows in sorted(stages.items())
                    if len(stage_rows) > 1
                ],
            }
            for repeat_key, stages in sorted(repeats.items())
            if set(stages) != {0, 1, 2}
            or any(len(stage_rows) != 1 for stage_rows in stages.values())
        ]
        selected_key: str | None = None
        selected: dict[int, Mapping[str, Any]] | None = None
        if complete:
            selected_key, selected = max(
                complete,
                key=lambda item: max(int(row.get("id") or 0) for row in item[1].values()),
            )
            grouped[position_mm] = selected
            for repeat_key, complete_stages in complete:
                complete_groups.append({
                    "position_mm": position_mm,
                    "repeat_key": repeat_key,
                    "stages": complete_stages,
                })
        position_statistics[position_mm] = {
            "position_mm": position_mm,
            "repeat_group_count": len(repeats),
            "complete_repeat_count": len(complete),
            "complete_repeat_keys": sorted(repeat_key for repeat_key, _ in complete),
            "incomplete_repeat_groups": incomplete,
            "selected_repeat_key": selected_key,
            "selected_record_ids": (
                {f"S{stage}": int(row.get("id") or 0) for stage, row in sorted(selected.items())}
                if selected is not None
                else {}
            ),
        }
    complete_groups.sort(key=lambda item: (int(item["position_mm"]), str(item["repeat_key"])))
    return grouped, position_statistics, complete_groups


def _public_c_stage_reports(
    request: Mapping[str, Any], common_c: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """把公共 C 逐帧事实整理成页面覆盖图；不读取数据库旧算法结果。"""

    frames = list(common_c.get("frames") or [])
    coverage_gate = common_c.get("coverage_gate") or {}
    stage_gate = {
        str(item.get("stage_id")): item
        for item in coverage_gate.get("stages") or []
    }
    reports: list[dict[str, Any]] = []
    for spec in request["stages"]:
        stage_id = str(spec["stage_id"])
        points: list[dict[str, Any]] = []
        for planned_mm in spec["points_mm"]:
            matches = [
                item for item in frames
                if str(item.get("stage_id")) == stage_id
                and int(item.get("position_mm") or -1) == int(planned_mm)
            ]
            if not matches:
                points.append({
                    "planned_mm": int(planned_mm),
                    "status": "MISSING_PUBLIC_C_FRAME",
                    "usable": False,
                    "features": {},
                    "public_c_frame_count": 0,
                })
                continue
            heights = [int(item.get("height_adc") or 0) for item in matches]
            frequencies = [int(item.get("freq_raw") or 0) for item in matches]
            usable = all(
                int(item.get("pipeline_status") or 0) == 0
                and bool((item.get("features") or {}).get("online_usable"))
                and bool((item.get("features") or {}).get("target_valid"))
                and bool((item.get("features") or {}).get("model_coverage"))
                and bool((item.get("features") or {}).get("distance_valid"))
                and bool((item.get("features") or {}).get("output_range_valid"))
                for item in matches
            )
            points.append({
                "planned_mm": int(planned_mm),
                "history_mm": int(planned_mm),
                "status": (
                    "PUBLIC_C_MEASURABLE" if usable else "PUBLIC_C_REJECTED"
                ),
                "usable": usable,
                "features": {
                    "height_adc": round(statistics.median(heights)),
                    "height_adc_range": [min(heights), max(heights)],
                    "freq_raw": round(statistics.median(frequencies)),
                    "freq_raw_range": [min(frequencies), max(frequencies)],
                },
                "public_c_frame_count": len(matches),
                "record_ids": [str(item.get("record_id")) for item in matches],
            })
        stage_result = stage_gate.get(stage_id, {})
        anchor = next(
            (item for item in points
             if int(item["planned_mm"]) == int(spec["anchor_mm"])), None
        )
        margin = next(
            (item for item in points
             if int(item["planned_mm"]) == int(spec["interval_end_mm"])), None
        )
        stage_pass = bool(stage_result.get("anchor_redundancy_pass"))
        reports.append({
            "stage_id": stage_id,
            "base_ld_vbr": spec["base_ld_vbr"],
            "candidate_ld_vbr": spec["candidate_ld_vbr"],
            "apd_vbr": spec["apd_vbr"],
            "apd_adjustment": "FROZEN",
            "allowed_ld_range_vbr": (
                [spec["base_ld_vbr"], spec["base_ld_vbr"]]
                if stage_id == "S2" else
                [max(1, spec["base_ld_vbr"] - 20),
                 min(250, spec["base_ld_vbr"] + 20)]
            ),
            "coverage_status": (
                "PUBLIC_C_COVERAGE_CONFIRMED"
                if stage_pass else "PUBLIC_C_COVERAGE_BLOCKED"
            ),
            "coverage_qualified": stage_pass,
            "training_qualified": stage_pass,
            "points": points,
            "anchor_point": anchor,
            "margin_point": margin,
            "advice": str(stage_result.get("ld_action") or "REVIEW_PUBLIC_C_RESULT"),
            "source": "PUBLIC_C_RAW_WAVEFORM_PIPELINE",
        })
    return reports


def _select_truth_positions(
    position_statistics: Mapping[int, Mapping[str, Any]],
    planned_positions: list[int],
    tolerance_mm: int,
    required_repeat_count: int,
) -> list[dict[str, Any]]:
    """把计划真值位置映射到最近历史位置，并保留实际完整重复数。"""

    selected: list[dict[str, Any]] = []
    for planned_mm in planned_positions:
        history_mm = _nearest_position(position_statistics, planned_mm, tolerance_mm)
        if history_mm is None:
            selected.append({
                "planned_mm": planned_mm,
                "history_mm": None,
                "status": "MISSING_HISTORY_POSITION",
                "complete_repeat_count": 0,
                "required_repeat_count": required_repeat_count,
                "repeat_count_qualified": False,
            })
            continue
        statistic = position_statistics[history_mm]
        complete_count = int(statistic["complete_repeat_count"])
        selected.append({
            "planned_mm": planned_mm,
            "history_mm": history_mm,
            "offset_mm": history_mm - planned_mm,
            "status": "MATCHED_HISTORY_POSITION",
            "complete_repeat_count": complete_count,
            "required_repeat_count": required_repeat_count,
            "repeat_count_qualified": complete_count >= required_repeat_count,
            "complete_repeat_keys": list(statistic["complete_repeat_keys"]),
            "selected_repeat_key": statistic["selected_repeat_key"],
        })
    return selected


def _mark_duplicate_stage_mappings(mapped_points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """标记同一阶段自动区间点或锚点复用同一历史位置的情况。"""

    by_position: dict[int, list[dict[str, Any]]] = {}
    for item in mapped_points:
        history_mm = item.get("history_mm")
        if isinstance(history_mm, int):
            by_position.setdefault(history_mm, []).append(item)
    duplicates: list[dict[str, Any]] = []
    for history_mm, items in sorted(by_position.items()):
        duplicate = len(items) > 1 or len({item.get("record_id") for item in items}) < len(items)
        for item in items:
            item["mapping_unique"] = not duplicate
        if duplicate:
            duplicates.append({
                "history_mm": history_mm,
                "planned_points_mm": [int(item["planned_mm"]) for item in items],
                "record_ids": sorted({int(item["record_id"]) for item in items if item.get("record_id") is not None}),
            })
    for item in mapped_points:
        item.setdefault("mapping_unique", False)
    return duplicates


def _nearest_position(points: Mapping[int, Any], planned_mm: int, tolerance_mm: int) -> int | None:
    if not points:
        return None
    candidate = min(points, key=lambda value: (abs(value - planned_mm), value))
    return candidate if abs(candidate - planned_mm) <= tolerance_mm else None


def _s2_front_candidate(rows: list[Mapping[str, Any]]) -> dict[str, Any]:
    """只在远段真实主峰之前寻找位置稳定的前部干扰，禁止把移动主峰当杂散光。"""

    observations: list[tuple[list[int], int, float]] = []
    for row in rows:
        wave = _decode_u16be(row.get("wave_b64"))
        peak_pos = row.get("peak_pos")
        noise = row.get("noise_max")
        if not wave or not isinstance(peak_pos, (int, float)) or peak_pos < 8:
            continue
        observations.append((wave, int(peak_pos), float(noise or 0.0)))
    if len(observations) < 2:
        return {
            "status": "INSUFFICIENT_WAVEFORMS",
            "static_mask_end_exclusive": None,
            "reason": "历史有效S2波形不足两条，无法确认固定前部干扰峰",
        }
    scan_end = min(min(peak - 4 for _, peak, _ in observations), 96)
    stable_indices: list[int] = []
    for index in range(max(0, scan_end)):
        values = [wave[index] for wave, _, _ in observations if index < len(wave)]
        if len(values) != len(observations):
            continue
        median = sorted(values)[len(values) // 2]
        span = max(values) - min(values)
        noise_median = sorted(noise for _, _, noise in observations)[len(observations) // 2]
        if median >= noise_median * 2.0 and span <= max(80.0, median * 0.10):
            stable_indices.append(index)
    if not stable_indices:
        return {
            "status": "UNSTABLE_FRONT_PEAK",
            "static_mask_end_exclusive": None,
            "reason": "目标峰之前未找到幅值和位置都稳定的前部干扰，不能生成S2静态屏蔽参数",
        }
    return {
        "status": "H1_CANDIDATE_ONLY",
        "static_mask_end_exclusive": max(stable_indices) + 1,
        "stable_front_indices": stable_indices,
        "stable_count": len(stable_indices),
        "reason": "只在每条远段真实主峰前至少4个bin的窗口内寻找稳定干扰；缺少完整坐标/StageConfig，禁止发布。",
    }


def _candidate_gate_action(
    stage_id: str,
    row: Mapping[str, Any],
    boundaries: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """只用幅值和最终频率执行候选分段门限；真值距离不进入在线动作。"""

    features = _signal_features(row)
    amp = features.get("amp_norm100")
    freq = features.get("freq_raw")
    result = {
        "stage_id": stage_id,
        "record_id": row.get("id"),
        "amp_norm100": amp,
        "freq_raw": freq,
        "action": f"{stage_id}_INPUT_INCOMPLETE",
        "reason": "缺少amp_norm100或FPGA最终频率，候选策略失败关闭。",
    }
    if not isinstance(amp, (int, float)) or not isinstance(freq, (int, float)):
        return result

    if stage_id == "S0":
        accept = boundaries.get("S0_ACCEPT_TO_S1", {})
        direct = boundaries.get("S0_DIRECT_TO_S2", {})
        accept_amp = accept.get("amp_norm100")
        accept_freq = accept.get("freq_gate_raw")
        direct_amp = direct.get("amp_norm100")
        direct_freq = direct.get("freq_gate_raw")
        if not all(isinstance(value, (int, float)) for value in (
            accept_amp, accept_freq, direct_amp, direct_freq,
        )):
            result["reason"] = "S0接受门或直跳S2门不完整，候选策略失败关闭。"
            return result
        if amp >= accept_amp:
            result.update(action="S0_ACCEPT", reason="amp_norm100达到S0接受门。")
        elif amp <= direct_amp and freq <= direct_freq:
            result.update(action="S0_GOTO_S2", reason="幅值进入极弱区且频率未超过直跳S2冗余门。")
        elif direct_amp < amp < accept_amp and freq <= accept_freq:
            result.update(action="S0_GOTO_S1", reason="幅值处于S0中间区且频率未超过转S1冗余门。")
        else:
            result.update(action="S0_RETRY_OUTSIDE_GATE", reason="幅值偏弱但频率超出候选二维区域，不能猜测跳段。")
        return result

    if stage_id == "S1":
        gate = boundaries.get("S1_ACCEPT_TO_S2", {})
        gate_amp = gate.get("amp_norm100")
        gate_freq = gate.get("freq_gate_raw")
        if not all(isinstance(value, (int, float)) for value in (gate_amp, gate_freq)):
            result["reason"] = "S1接受/跳S2门不完整，候选策略失败关闭。"
            return result
        if amp >= gate_amp:
            result.update(action="S1_ACCEPT", reason="amp_norm100达到S1接受门。")
        elif amp < gate_amp and freq <= gate_freq:
            result.update(action="S1_GOTO_S2", reason="幅值低于S1接受门且频率未超过跳S2冗余门。")
        else:
            result.update(action="S1_RETRY_OUTSIDE_GATE", reason="幅值偏弱但频率超出候选二维区域，不能猜测跳段。")
        return result

    # S2没有后续阶段；只有记录明确给出正距离和正信号时才确认现场接受。
    # 强制采集中的distance_mm=0常表示“未执行距离计算”，不能偷换成NO_TARGET。
    distance = row.get("distance_mm")
    signal_margin = features.get("signal_margin")
    if isinstance(distance, (int, float)) and distance > 0 and isinstance(signal_margin, (int, float)) and signal_margin > 0:
        result.update(action="S2_ACCEPT_FIELD_RESULT", reason="S2记录含正测距结果且净信号为正；仅为H1现场结果候选。")
    else:
        result.update(
            action="S2_RESULT_NOT_EVALUATED",
            reason="强制S2记录缺少可证明的公共信号判别或距离有效状态；distance_mm=0不能等同无目标。",
        )
    return result


def _expected_stage_actions(position_mm: int, request: Mapping[str, Any]) -> dict[str, str]:
    """由距离标签生成离线期望动作；该结果只用于混淆矩阵，不输入候选策略。"""

    specs = {spec["stage_id"]: spec for spec in request["stages"]}
    s0_anchor = int(specs["S0"]["anchor_mm"])
    s1_handoff = int(specs["S1"]["interval_end_mm"])
    if position_mm <= s0_anchor:
        s0_action = "S0_ACCEPT"
    elif position_mm >= s1_handoff:
        s0_action = "S0_GOTO_S2"
    else:
        s0_action = "S0_GOTO_S1"
    return {
        "S0": s0_action,
        "S1": "S1_ACCEPT" if position_mm < s1_handoff else "S1_GOTO_S2",
    }


def _replay_candidate_policy(
    complete_groups: list[Mapping[str, Any]],
    request: Mapping[str, Any],
    gate_boundaries: list[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """对每个真实三段重复组递归回放，禁止跨位置或重复号挑选更好波形。"""

    boundary_map = {
        str(item.get("boundary_id")): item
        for item in gate_boundaries
        if isinstance(item, Mapping)
    }
    recursive: list[dict[str, Any]] = []
    action_counts: Counter[str] = Counter()
    first_action_matches = 0
    for group in complete_groups:
        position_mm = int(group["position_mm"])
        stages = group["stages"]
        stage_actions = {
            "S0": _candidate_gate_action("S0", stages[0], boundary_map),
            "S1": _candidate_gate_action("S1", stages[1], boundary_map),
            "S2": _candidate_gate_action("S2", stages[2], boundary_map),
        }
        first_action = stage_actions["S0"]["action"]
        trace = [stage_actions["S0"]]
        if first_action == "S0_GOTO_S1":
            trace.append(stage_actions["S1"])
            if stage_actions["S1"]["action"] == "S1_GOTO_S2":
                trace.append(stage_actions["S2"])
        elif first_action == "S0_GOTO_S2":
            trace.append(stage_actions["S2"])
        would_path = ">".join(str(item["action"]) for item in trace)
        expected = _expected_stage_actions(position_mm, request)
        first_match = first_action == expected["S0"]
        first_action_matches += int(first_match)
        action_counts[would_path] += 1
        recursive.append({
            "position_mm": position_mm,
            "repeat_key": str(group["repeat_key"]),
            "record_ids": {f"S{stage}": int(row.get("id") or 0) for stage, row in stages.items()},
            "stage_actions": stage_actions,
            "decision_trace": trace,
            "would_path": would_path,
            "expected_stage_actions": expected,
            "first_action_match": first_match,
            "source": "H1_STAGE_GATE_CANDIDATE_REPLAY",
        })
    sample_count = len(recursive)
    return recursive, {
        "status": "H1_CANDIDATE_REPLAY",
        "sample_count": sample_count,
        "first_action_match_count": first_action_matches,
        "first_action_mismatch_count": sample_count - first_action_matches,
        "first_action_match_rate": (
            round(first_action_matches * 100.0 / sample_count, 3) if sample_count else None
        ),
        "path_counts": dict(sorted(action_counts.items())),
        "terminal_not_evaluated_count": sum(
            count for path, count in action_counts.items()
            if path.endswith("S2_RESULT_NOT_EVALUATED")
        ),
        "online_inputs": ["amp_norm100", "freq_raw"],
        "label_only_inputs": ["position_mm", "reflectance"],
        "release_eligible": False,
    }


def diagnose_stage_calibration_history(
    source: Mapping[str, Any], db_path: str | Path | None = None,
    *, strict_public_c: bool = False, frozen_candidate_profile: Any = None,
) -> dict[str, Any]:
    """按01计划只读回放历史配对帧，产出02/03的H1诊断而非发布参数。"""

    cache_source = copy.deepcopy(dict(source))
    request = _request(source)
    session_id = _integer(source.get("history_session_id"), "history_session_id", 1, 2_000_000_000)
    validation_session_raw = source.get("validation_session_id")
    validation_session_id = (
        None if validation_session_raw in (None, "") else
        _integer(validation_session_raw, "validation_session_id", 1, 2_000_000_000)
    )
    if validation_session_id == session_id:
        raise StageCalibrationError(
            "validation_session_id 必须与训练 history_session_id 隔离")
    tolerance_mm = _integer(source.get("history_tolerance_mm", 1500), "history_tolerance_mm", 0, 20_000)
    error_limit_mm = _integer(source.get("distance_error_limit_mm", 500), "distance_error_limit_mm", 1, 20_000)
    if db_path is None:
        try:
            from core.debug_db import db_path as current_debug_db_path

            path = Path(current_debug_db_path())
        except Exception:
            path = DEFAULT_DB_PATH
    else:
        path = Path(db_path)
    if not path.is_file():
        raise StageCalibrationError(f"历史数据库不存在: {path}")
    cache_key = _regression_cache_key(
        cache_source, path, strict_public_c=strict_public_c,
        frozen_candidate_profile=frozen_candidate_profile,
    )
    cached = _regression_cache_get(cache_key)
    if cached is not None:
        cached["regression_cache"] = {
            "status": "HIT", "key": cache_key,
            "identity_bound": True,
        }
        return cached
    if len(request["reflectances"]) != 1:
        raise StageCalibrationError("历史H1首轮一次只允许选择一个反射率")
    reflectance = request["reflectances"][0]
    history, position_statistics, complete_groups = _load_history(
        path, session_id, reflectance, request["optical_blind_end_mm"]
    )
    if not history:
        raise StageCalibrationError("该会话没有满足反射率、物理盲区和S0/S1/S2完整配对条件的记录")
    legacy_reconstruction = None
    strict_same_frame = strict_public_c
    if strict_public_c and frozen_candidate_profile is None:
        try:
            source = _strict_session_profile_source(source, complete_groups)
        except StageCalibrationError:
            legacy_reconstruction = _legacy_i2_reconstruction_proof(
                complete_groups
            )
            if legacy_reconstruction is None:
                raise
            # 旧会话只重建采集输入合同；公共C、训练器和状态机仍走唯一现有路径。
            strict_same_frame = False
    elif frozen_candidate_profile is not None:
        # 审核提交后的271/272复回归使用冻结候选Profile。旧数据库只提供原始
        # 波形和采集事实，不能反向覆盖已经审核的STG2参数或再次触发训练。
        legacy_reconstruction = _legacy_i2_reconstruction_proof(complete_groups)
        if legacy_reconstruction is None:
            raise StageCalibrationError(
                "冻结候选复回归要求完整原始三段波形及Legacy i2采集证明")
        strict_same_frame = False

    plan = build_stage_calibration_plan(source)["plan"]
    selected_truth_positions = _select_truth_positions(
        position_statistics,
        list(plan["unique_positions_mm"]),
        tolerance_mm,
        request["repeat_count"],
    )
    selected_history_positions = sorted({
        int(item["history_mm"])
        for item in selected_truth_positions
        if isinstance(item.get("history_mm"), int)
    })
    selected_position_count = sum(
        1 for item in selected_truth_positions
        if isinstance(item.get("history_mm"), int)
    )
    min_complete_repeat_count = min(
        (int(item["complete_repeat_count"]) for item in selected_truth_positions),
        default=0,
    )
    repeat_count_qualified = bool(selected_truth_positions) and all(
        bool(item["repeat_count_qualified"])
        for item in selected_truth_positions
    )
    actual_complete_group_count = sum(
        int(position_statistics[position]["complete_repeat_count"])
        for position in selected_history_positions
    )
    # 回放范围必须与本次计划映射一致；同会话其他距离点不能悄悄混入门限统计或路径分布。
    selected_complete_groups = [
        group for group in complete_groups
        if int(group["position_mm"]) in selected_history_positions
    ]
    if strict_public_c and frozen_candidate_profile is None and any(
        str(group.get("repeat_key")) == "LEGACY_UNGROUPED"
        for group in selected_complete_groups
    ):
        raise StageCalibrationError(
            "正式公共C回归缺同一原子事务的truth_group/repeat身份；禁止按位置拼接三段")
    validation_complete_groups: list[dict[str, Any]] = []
    validation_history_summary: dict[str, Any] = {
        "status": "NOT_REQUESTED", "session_id": validation_session_id,
        "selected_positions_mm": [], "complete_group_count": 0,
    }
    if validation_session_id is not None:
        validation_history, validation_statistics, validation_groups = _load_history(
            path, validation_session_id, reflectance,
            request["optical_blind_end_mm"],
        )
        if not validation_history:
            raise StageCalibrationError(
                "独立验证会话没有满足反射率、物理盲区和三段完整配对的记录")
        validation_truth_positions = _select_truth_positions(
            validation_statistics, list(plan["unique_positions_mm"]),
            tolerance_mm, request["repeat_count"],
        )
        validation_positions = sorted({
            int(item["history_mm"])
            for item in validation_truth_positions
            if isinstance(item.get("history_mm"), int)
        })
        if len(validation_positions) != len(selected_history_positions):
            raise StageCalibrationError(
                "独立验证会话未覆盖与训练会话相同的计划位置集合")
        validation_complete_groups = [
            group for group in validation_groups
            if int(group["position_mm"]) in validation_positions
        ]
        validation_history_summary = {
            "status": "READ_ONLY_ISOLATED_VALIDATION_READY",
            "session_id": validation_session_id,
            "selected_positions_mm": validation_positions,
            "complete_group_count": len(validation_complete_groups),
        }
    issues: list[dict[str, Any]] = []
    insufficient_repeats = [
        {
            "planned_mm": item["planned_mm"],
            "history_mm": item.get("history_mm"),
            "actual_complete_repeat_count": item["complete_repeat_count"],
            "required_repeat_count": item["required_repeat_count"],
        }
        for item in selected_truth_positions
        if not item["repeat_count_qualified"]
    ]
    if insufficient_repeats:
        issues.append({
            "code": "REPEAT_COUNT_INSUFFICIENT",
            "detail": "至少一个计划真值位置的同重复键完整S0/S1/S2组数不足。",
            "positions": insufficient_repeats,
        })

    stage_reports: list[dict[str, Any]] = []
    for spec in request["stages"]:
        def map_stage_point(planned_mm: int) -> dict[str, Any]:
            """同一滑台真值点已强采三段，因此锚点可来自相邻区间的全局点位。"""

            actual_mm = _nearest_position(history, planned_mm, tolerance_mm)
            if actual_mm is None:
                return {
                    "planned_mm": planned_mm,
                    "status": "MISSING_HISTORY_POINT",
                    "usable": False,
                    "mapping_unique": False,
                    "config_identity": {
                        "status": "CONFIG_IDENTITY_INCOMPLETE",
                        "qualified": False,
                    },
                }
            row = history[actual_mm][int(spec["stage_id"][1])]
            return {
                "planned_mm": planned_mm,
                "history_mm": actual_mm,
                "offset_mm": actual_mm - planned_mm,
                "record_id": row["id"],
                "usable": _row_is_usable(row, actual_mm, error_limit_mm),
                "error_mm": _distance_error(row, actual_mm),
                "features": _signal_features(row),
                "config_identity": _selected_row_identity(source, spec, row),
            }

        mapped_points: list[dict[str, Any]] = []
        for planned_mm in spec["points_mm"]:
            mapped_points.append(map_stage_point(planned_mm))
        anchor = next(
            (item for item in mapped_points if item.get("planned_mm") == spec["anchor_mm"]),
            None,
        )
        if anchor is None:
            anchor = map_stage_point(int(spec["anchor_mm"]))
        evaluation_points = mapped_points if anchor in mapped_points else [*mapped_points, anchor]
        duplicate_mappings = _mark_duplicate_stage_mappings(evaluation_points)
        required_point_count = len(evaluation_points)
        unique_mapping_qualified = all(
            bool(item.get("mapping_unique")) for item in evaluation_points
        )
        if duplicate_mappings:
            issues.append({
                "code": "DUPLICATE_STAGE_MAPPING",
                "detail": "同一阶段的多个计划点映射到同一历史位置或记录，该阶段不可训练。",
                "stage_id": spec["stage_id"],
                "duplicates": duplicate_mappings,
            })
        margin = next(
            (item for item in mapped_points if item.get("planned_mm") == spec["interval_end_mm"]),
            None,
        )
        usable_count = sum(1 for item in mapped_points if item.get("usable"))
        evaluated_usable_count = sum(1 for item in evaluation_points if item.get("usable"))
        coverage_qualified = evaluated_usable_count == required_point_count
        if not coverage_qualified:
            issues.append({
                "code": "COVERAGE_NOT_QUALIFIED",
                "detail": "阶段自动等距点及覆盖锚点未全部通过当前距离误差与信号准入。",
                "stage_id": spec["stage_id"],
                "usable_point_count": evaluated_usable_count,
                "required_point_count": required_point_count,
            })

        identity_failures = [
            {
                "planned_mm": item["planned_mm"],
                "history_mm": item.get("history_mm"),
                "record_id": item.get("record_id"),
                **dict(item.get("config_identity") or {}),
            }
            for item in evaluation_points
            if not bool((item.get("config_identity") or {}).get("qualified"))
        ]
        stage_config_identity_qualified = not identity_failures
        if identity_failures:
            issues.append({
                "code": "CONFIG_IDENTITY_NOT_QUALIFIED",
                "detail": "选中行的候选LD、完整StageConfigSnapshot或Profile身份缺失或不一致。",
                "stage_id": spec["stage_id"],
                "failures": identity_failures,
            })
        ld_mismatches = [
            item for item in identity_failures
            if item.get("ld_status") == "LD_IDENTITY_MISMATCH"
        ]
        if ld_mismatches:
            issues.append({
                "code": "LD_IDENTITY_MISMATCH",
                "detail": "选中历史行的LD身份与当前阶段候选LD不一致。",
                "stage_id": spec["stage_id"],
                "points": ld_mismatches,
            })
        stage_hash_mismatches = [
            item for item in identity_failures
            if item.get("stage_config_status") == "STAGE_CONFIG_IDENTITY_MISMATCH"
        ]
        if stage_hash_mismatches:
            issues.append({
                "code": "STAGE_CONFIG_IDENTITY_MISMATCH",
                "detail": "选中历史行的StageConfig身份与当前候选不一致。",
                "stage_id": spec["stage_id"],
                "points": stage_hash_mismatches,
            })
        if anchor is None or not anchor.get("usable"):
            coverage = "H1_ANCHOR_NOT_USABLE"
            advice = "历史锚点未满足当前精度/信号准入；不能据此调整LD，需冻结完整配置后真实复采。"
        elif margin is None or not margin.get("usable"):
            coverage = "H1_MARGIN_NOT_USABLE"
            advice = "历史冗余点未满足当前准入；只形成复采任务，不能从旧帧推导调压方向。"
        elif coverage_qualified:
            coverage = "COVERAGE_CONFIRMED_H1"
            advice = "历史工作点覆盖完整；仍需新采数据确认，不可发布。"
        else:
            coverage = "PARTIAL"
            advice = "历史自动等距点存在缺失或临界点；保持当前候选并执行真实复采。"
        stage_reports.append({
            "stage_id": spec["stage_id"],
            "base_ld_vbr": spec["base_ld_vbr"],
            "candidate_ld_vbr": spec["candidate_ld_vbr"],
            "apd_vbr": spec["apd_vbr"],
            "apd_adjustment": "FROZEN",
            "allowed_ld_range_vbr": (
                [spec["base_ld_vbr"], spec["base_ld_vbr"]]
                if spec["stage_id"] == "S2"
                else [max(1, spec["base_ld_vbr"] - 20), min(250, spec["base_ld_vbr"] + 20)]
            ),
            "coverage_status": coverage if spec["stage_id"] != "S2" else "S2_FIXED_H1",
            "usable_point_count": usable_count,
            "evaluated_usable_point_count": evaluated_usable_count,
            "required_point_count": required_point_count,
            "coverage_qualified": coverage_qualified,
            "unique_mapping_qualified": unique_mapping_qualified,
            "duplicate_mappings": duplicate_mappings,
            "stage_config_identity_qualified": stage_config_identity_qualified,
            "training_qualified": bool(
                repeat_count_qualified
                and coverage_qualified
                and unique_mapping_qualified
                and stage_config_identity_qualified
            ),
            "points": mapped_points,
            "anchor_point": anchor,
            "margin_point": margin,
            "advice": advice if spec["stage_id"] != "S2" else "S2固定最高资源档；覆盖不足只能记录硬件缺口，不允许再提高LD。",
        })

    unique_mapping_qualified = all(
        bool(stage["unique_mapping_qualified"]) for stage in stage_reports
    )
    stage_config_identity_qualified = all(
        bool(stage["stage_config_identity_qualified"]) for stage in stage_reports
    )
    coverage_qualified = all(
        bool(stage["coverage_qualified"]) for stage in stage_reports
    )
    training_qualified = bool(
        repeat_count_qualified
        and unique_mapping_qualified
        and stage_config_identity_qualified
        and coverage_qualified
    )
    admission = {
        "qualified": training_qualified,
        "required_repeat_count": request["repeat_count"],
        "min_complete_repeat_count": min_complete_repeat_count,
        "repeat_count_qualified": repeat_count_qualified,
        "unique_mapping_qualified": unique_mapping_qualified,
        "stage_config_identity_qualified": stage_config_identity_qualified,
        "coverage_qualified": coverage_qualified,
        "selected_position_count": selected_position_count,
        "actual_complete_group_count": actual_complete_group_count,
        "issues": issues,
        "requested_position_count": len(selected_truth_positions),
        "selected_unique_history_position_count": len(selected_history_positions),
    }

    legacy_gate_boundaries = _stage_gate_boundaries(
        request, history, selected_complete_groups
    )
    legacy_recursive, legacy_replay_summary = _replay_candidate_policy(
        selected_complete_groups, request, legacy_gate_boundaries
    )
    s2_start_mm = min(
        next(spec for spec in request["stages"] if spec["stage_id"] == "S2")["points_mm"]
    )
    s2_front_peak = _s2_front_candidate([
        group["stages"][2]
        for group in selected_complete_groups
        if int(group["position_mm"]) >= s2_start_mm
    ])
    # 正式结果只允许来自原始三段波形和统一公共 C。旧 Python 门限、旧字段
    # 特征与旧递归路径只保留在 legacy_comparison，不能再生成 winner。
    from .abi12 import Abi12Runtime
    from .h1_stage_policy_replay_service import run_h1_stage_policy_replay
    from .one_click_closure_request_service import (
        FIXED_PUBLIC_DLL, FIXED_PUBLIC_DLL_SHA256,
    )

    runtime = Abi12Runtime.load(
        FIXED_PUBLIC_DLL, expected_sha256=FIXED_PUBLIC_DLL_SHA256
    )
    common_c = run_h1_stage_policy_replay(
        source=source,
        request=request,
        complete_groups=selected_complete_groups,
        runtime=runtime,
        session_id=session_id,
        reflectance=reflectance,
        validation_complete_groups=validation_complete_groups,
        validation_session_id=validation_session_id,
        strict_same_frame=strict_same_frame,
        frozen_candidate_profile=frozen_candidate_profile,
    )
    if strict_public_c:
        if legacy_reconstruction is not None:
            common_c = {
                **dict(common_c),
                "status": "EXECUTED_LEGACY_RECONSTRUCTED_PUBLIC_C",
                "evidence_level": "H1_DIAGNOSTIC_ONLY",
                "provenance_scope": "RECONSTRUCTED_LEGACY_I2",
                "legacy_reconstruction": legacy_reconstruction,
            }
        stage_reports = _public_c_stage_reports(request, common_c)
        coverage_qualified = bool(
            (common_c.get("coverage_gate") or {}).get("coverage_pass"))
        candidate_count = sum(
            "CANDIDATE" in str(item.get("status") or "")
            for item in common_c.get("training") or []
        )
        training_qualified = bool(
            repeat_count_qualified and unique_mapping_qualified
            and stage_config_identity_qualified and coverage_qualified
            and candidate_count == 3
        )
        admission.update({
            "qualified": training_qualified,
            "coverage_qualified": coverage_qualified,
            "public_c_candidate_count": candidate_count,
            "public_c_executed": True,
        })
    evidence_level = (
        "H1_DIAGNOSTIC_ONLY" if legacy_reconstruction is not None else
        "D1_DESKTOP_PUBLIC_C" if strict_public_c else "H1_DIAGNOSTIC_ONLY"
    )
    operation = (
        "REGRESS_STAGE_CALIBRATION_PUBLIC_C"
        if strict_public_c else "DIAGNOSE_STAGE_CALIBRATION_HISTORY"
    )

    result = {
        "success": True,
        "software_flow_completed": True,
        "training_qualified": training_qualified,
        "training_ready": training_qualified,
        "schema_version": SCHEMA_VERSION,
        "operation": operation,
        "evidence_level": evidence_level,
        "release_eligible": False,
        "read_only": True,
        "command_sent": False,
        "device_connected": False,
        "slipway_moved": False,
        "capture_started": False,
        "production_database_written": False,
        "flash_written": False,
        "admission": admission,
        "qualification": {
            **admission,
            "status": "TRAINING_QUALIFIED" if training_qualified else "TRAINING_NOT_QUALIFIED",
            "software_flow_completed": True,
            "training_qualified": training_qualified,
            "training_ready": training_qualified,
            "performance_status": "NOT_EVALUATED",
            "release_eligible": False,
            "success_semantics": (
                "success表示完整同帧事务已进入当前公共C并返回可追溯结果；"
                "不表示固件执行、物理性能或Profile发布通过。"
                if strict_public_c else
                "success仅表示历史诊断软件流程完成，不表示训练、性能或发布通过。"
            ),
        },
        "history": {
            "database_path": str(path),
            "session_id": session_id,
            "reflectance": reflectance,
            "complete_pair_positions": sorted(history),
            "position_repeat_statistics": [
                position_statistics[position]
                for position in sorted(position_statistics)
            ],
            "selected_truth_positions": selected_truth_positions,
            "selected_complete_pair_positions": selected_history_positions,
            "tolerance_mm": tolerance_mm,
            "distance_error_limit_mm": error_limit_mm,
        },
        "validation_history": validation_history_summary,
        "plan": plan,
        "s2_front_peak": common_c["s2_front_mask"],
        "h1_gate_candidates": [_h1_gate_candidate(spec, history) for spec in request["stages"]],
        "stage_gate_boundaries": common_c["training"],
        "coverage": stage_reports,
        "recursive_h1": common_c["recursive_replay"],
        "recursive_replay_summary": common_c["recursive_replay_summary"],
        "common_c": common_c,
        "legacy_reconstruction": legacy_reconstruction,
        "legacy_comparison": {
            "stage_gate_boundaries": legacy_gate_boundaries,
            "recursive_h1": legacy_recursive,
            "recursive_replay_summary": legacy_replay_summary,
            "s2_front_peak": s2_front_peak,
            "formal_result": False,
        },
        "blockers": ([
            "旧会话Profile/StageConfig由Legacy i2采集适配器重建；公共C已执行，但该身份不是采集时同帧证据。",
            "候选仅可用于历史诊断、C/H生成和安装前后等价回归，不得发布或写Flash。",
        ] if legacy_reconstruction is not None else [
            "当前仅取得桌面公共C控制与接口证据，尚无固件执行和物理性能证据。",
            "本节点只生成分段候选，不写Flash、不发布Profile。",
        ] if strict_public_c else [
            "历史H1借用权威Profile形成诊断假设；结果永久不可发布。",
            "改变LD后必须由工具栏标定并真实复采，历史波形不能推演新工作点。",
            "S2前峰结果只是候选，需真实远端多点数据确认坐标和屏蔽边界。",
        ]),
    }
    result["regression_cache"] = {
        "status": "MISS_COMPUTED", "key": cache_key,
        "identity_bound": True,
    }
    aliases: list[str] = []
    if strict_public_c and frozen_candidate_profile is None:
        candidate_sha = str(
            ((common_c.get("candidate_profile") or {}).get("content_sha256"))
            or ""
        ).strip().upper()
        if candidate_sha:
            aliases.append(_regression_cache_key(
                cache_source, path, strict_public_c=True,
                frozen_candidate_profile=candidate_sha,
            ))
    _regression_cache_put(cache_key, result, *aliases)
    return result


def regress_stage_calibration_public_c(
    source: Mapping[str, Any], db_path: str | Path | None = None
) -> dict[str, Any]:
    """正式阶段1入口：同帧事实不完整时在进入公共 C 前失败关闭。"""

    return diagnose_stage_calibration_history(
        source, db_path, strict_public_c=True
    )


def regress_frozen_stage_policy_profile(
    source: Mapping[str, Any], frozen_candidate_profile: Any,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """用已审核候选复回归271/272，不重新训练、不改变Profile身份。"""

    return diagnose_stage_calibration_history(
        source, db_path, strict_public_c=True,
        frozen_candidate_profile=frozen_candidate_profile,
    )


__all__ = [
    "StageCalibrationError",
    "build_stage_calibration_plan",
    "diagnose_stage_calibration_history",
    "regress_stage_calibration_public_c",
    "regress_frozen_stage_policy_profile",
]
