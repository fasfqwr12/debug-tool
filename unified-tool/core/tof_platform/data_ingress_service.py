"""统一 ToF 历史 i2 数据的只读准入前置诊断。

本模块只识别旧 ``range_snapshots`` 中连续的强制 S0/S1/S2 记录。旧记录只会
获得临时 ``legacy_pair_id``，绝不会被补造成正式 ``truth_group_id`` 或
``FrameBundleRecord``。因此本服务位于 DataRouter 之前，且不导入 DataRouter。
"""

from __future__ import annotations

import base64
import hashlib
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any, Iterable


DEFAULT_I2_DATABASE = Path(__file__).resolve().parents[2] / "data" / "i2_debug.db"
H1_DIAGNOSTIC_ONLY = "H1_DIAGNOSTIC_ONLY"
T1_READY = "T1_READY"
REJECT_STRUCTURAL = "REJECT_STRUCTURAL"

# 旧表诊断使用稳定原因码。中文说明可以迭代，自动路由和页面判断只消费这些代码。
REASON_LEGACY_STAGE_SEQUENCE_INVALID = "LEGACY_STAGE_SEQUENCE_INVALID"
REASON_LEGACY_GROUP_CONDITION_MISMATCH = "LEGACY_GROUP_CONDITION_MISMATCH"
REASON_LEGACY_WAVEFORM_INVALID = "LEGACY_WAVEFORM_INVALID"
REASON_ACTUAL_ACCUM_COUNT_MISSING = "ACTUAL_ACCUM_COUNT_MISSING"
REASON_FORMAL_CONTRACT_FIELDS_MISSING = "FORMAL_CONTRACT_FIELDS_MISSING"
REASON_LEGACY_NON_ATOMIC_GROUPING = "LEGACY_NON_ATOMIC_GROUPING"

# 工作台只消费稳定动作码，不从中文建议反推是否允许训练或怎样补采。
INVENTORY_ROUTE_H1 = H1_DIAGNOSTIC_ONLY
INVENTORY_ROUTE_RECAPTURE = "RECAPTURE_REQUIRED"
RECAPTURE_ACTION_NEW_ATOMIC_GROUP = "NEW_ATOMIC_S0S1S2_CAPTURE"

# 旧表没有这些正式契约字段时只能做 H1 诊断，禁止按行号、备注或相邻关系伪造。
FORMAL_IDENTITY_FIELDS = (
    "experiment_id",
    "truth_group_id",
    "hardware_param_set_id",
    "stage_config_hash",
    "waveform_semantics",
    "metadata_prefix_layout",
    "physical_bin_offset",
    "sample_window_start",
    "delay_bins",
    "feature_schema_version",
    "protocol_version",
    "build_hash",
)
VERSION_FIELDS = (
    "mcu_uid",
    "hardware_version",
    "software_version",
    "firmware_fingerprint",
)


def _file_sha256(path: Path) -> str:
    """流式计算数据库身份，避免把约 150 MiB 文件一次读入内存。"""

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().upper()


def _readonly_uri(path: Path) -> str:
    """生成 SQLite 只读 URI；immutable 避免创建 WAL/SHM 等旁路文件。"""

    return "file:" + path.as_posix() + "?mode=ro&immutable=1"


def _meaningful(value: Any) -> bool:
    """判断旧字段是否真的携带身份，不把 ``--`` 等占位符算作证据。"""

    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().lower() not in {"", "--", "none", "null", "unknown"}
    return True


def _same_value(left: Any, right: Any) -> bool:
    """比较组内真值条件；数字允许极小的 SQLite 浮点表示误差。"""

    try:
        return abs(float(left) - float(right)) <= 1e-6
    except (TypeError, ValueError):
        return str(left or "").strip() == str(right or "").strip()


def _decode_wave(row: sqlite3.Row) -> tuple[bool, str | None]:
    """验证旧 u16be_b64 波形可解码且字节数与 wave_count 一致。"""

    if not _meaningful(row["wave_b64"]):
        return False, "wave_b64 缺失"
    if row["wave_format"] != "u16be_b64":
        return False, f"未知 wave_format={row['wave_format']!r}"
    try:
        raw = base64.b64decode(row["wave_b64"], validate=True)
    except Exception as exc:  # binascii.Error 的具体文本不作为稳定接口。
        return False, f"wave_b64 无法解码: {type(exc).__name__}"
    try:
        expected = int(row["wave_count"]) * 2
    except (TypeError, ValueError):
        return False, "wave_count 无效"
    if expected <= 0 or len(raw) != expected:
        return False, f"波形字节数 {len(raw)} 与 wave_count*2={expected} 不一致"
    return True, None


def _row_stage(row: sqlite3.Row) -> int | None:
    """强制采集以 force_stage 为权威；历史 result.stage 可能仍写算法内部段。"""

    value = row["force_stage"]
    try:
        stage = int(value)
    except (TypeError, ValueError):
        return None
    return stage if stage in (0, 1, 2) else None


def _group_result(
    rows: list[sqlite3.Row],
    *,
    legacy_pair_id: str,
    table_columns: set[str],
) -> dict[str, Any]:
    """检查一组三帧并返回诊断分级；不会构造生产 FrameBundle。"""

    reasons: list[str] = []
    reason_codes: list[str] = []
    missing: list[str] = []
    stage_sequence = [_row_stage(row) for row in rows]
    index_sequence = [row["stage_cycle_index"] for row in rows]
    structural = len(rows) != 3 or stage_sequence != [0, 1, 2] or index_sequence != [1, 2, 3]
    if structural:
        reason_codes.append(REASON_LEGACY_STAGE_SEQUENCE_INVALID)
        reasons.append("连续阶段必须严格为 S0(1/3)->S1(2/3)->S2(3/3)")

    if len(rows) == 3:
        for field in ("session_id", "target_mm", "actual_pos_mm", "reflectance", "sample_repeat"):
            values = [row[field] for row in rows]
            if not all(_same_value(values[0], value) for value in values[1:]):
                structural = True
                reason_codes.append(REASON_LEGACY_GROUP_CONDITION_MISMATCH)
                reasons.append(f"组内 {field} 不一致")

    for index, row in enumerate(rows):
        ok, wave_reason = _decode_wave(row)
        if not ok:
            structural = True
            reason_codes.append(REASON_LEGACY_WAVEFORM_INVALID)
            reasons.append(f"frame[{index}]: {wave_reason}")
        if not _meaningful(row["add_num_wave"]):
            structural = True
            reason_codes.append(REASON_ACTUAL_ACCUM_COUNT_MISSING)
            reasons.append(f"frame[{index}]: actual_accum_count 缺失")

    # 正式 T1 字段必须既存在于 schema 又在每帧有值；缺失只降级 H1，不伪造。
    for field in FORMAL_IDENTITY_FIELDS:
        if field not in table_columns or any(not _meaningful(row[field]) for row in rows):
            missing.append(field)
    for field in VERSION_FIELDS:
        if field not in table_columns or any(not _meaningful(row[field]) for row in rows):
            missing.append(field)

    if structural:
        classification = REJECT_STRUCTURAL
        suggestions = ["按同一真值条件重新强制采集完整 S0/S1/S2 三段事务"]
    else:
        # 本函数处理的是逐帧旧表，三段关系来自 session 内的相邻顺序，而不是
        # capture_groups/capture_frames 的原子事务。即使旧表后来补了同名字段，
        # 也不能据此证明三帧来自同一份不可变配置，因此永远不得签发 T1。
        classification = H1_DIAGNOSTIC_ONLY
        reason_codes.append(REASON_LEGACY_NON_ATOMIC_GROUPING)
        if missing:
            reason_codes.append(REASON_FORMAL_CONTRACT_FIELDS_MISSING)
            reasons.append("连续三段可用于诊断，但正式身份、配置或波形语义不完整")
            suggestions = ["使用新采集事务补齐 truth_group_id、完整版本链、StageConfig 和波形语义"]
        else:
            reasons.append("旧逐帧表缺少原子组提交证明，字段齐全也只能用于 H1 诊断")
            suggestions = ["从 capture_groups/capture_frames 原子事务读取并经 DataRouter 复验"]

    # legacy_pair_id 只标识本次只读盘点中的诊断条目，绝不冒充 truth_group_id。
    inventory_route = (
        INVENTORY_ROUTE_H1
        if classification == H1_DIAGNOSTIC_ONLY
        else INVENTORY_ROUTE_RECAPTURE
    )
    condition_row = rows[0] if rows else None
    condition = {
        "target_mm": condition_row["target_mm"] if condition_row else None,
        "actual_pos_mm": condition_row["actual_pos_mm"] if condition_row else None,
        "reflectance": condition_row["reflectance"] if condition_row else None,
        "sample_repeat": condition_row["sample_repeat"] if condition_row else None,
    }

    return {
        "inventory_id": legacy_pair_id,
        "legacy_pair_id": legacy_pair_id,
        "truth_group_id": None,
        "session_id": rows[0]["session_id"] if rows else None,
        "source_table": "range_snapshots",
        "condition": condition,
        "frame_ids": [row["id"] for row in rows],
        "stage_sequence": [f"S{stage}" if stage is not None else "INVALID" for stage in stage_sequence],
        "classification": classification,
        "inventory_route": inventory_route,
        "diagnostic_replay_allowed": classification == H1_DIAGNOSTIC_ONLY,
        "training_allowed": False,
        "recapture_required": True,
        "recapture_action": RECAPTURE_ACTION_NEW_ATOMIC_GROUP,
        "reason_codes": list(dict.fromkeys(reason_codes)),
        "reasons": list(dict.fromkeys(reasons)),
        "missing_fields": sorted(set(missing)),
        "recapture_suggestions": suggestions,
        "routed_to_data_router": False,
    }


def _partition_legacy_rows(rows: Iterable[sqlite3.Row]) -> list[list[sqlite3.Row]]:
    """按显式循环序号分组；错序帧单独拒绝，不跨条件借帧补齐。"""

    groups: list[list[sqlite3.Row]] = []
    pending: list[sqlite3.Row] = []
    for row in rows:
        index = row["stage_cycle_index"]
        stage = _row_stage(row)
        if index == 1 and stage == 0:
            if pending:
                groups.extend([[item] for item in pending])
            pending = [row]
        elif pending and index == len(pending) + 1 and stage == len(pending):
            pending.append(row)
            if len(pending) == 3:
                groups.append(pending)
                pending = []
        else:
            if pending:
                groups.extend([[item] for item in pending])
                pending = []
            groups.append([row])
    if pending:
        groups.extend([[item] for item in pending])
    return groups


def scan_i2_database(db_path: str | Path | None = None) -> dict[str, Any]:
    """只读扫描旧 i2 数据库并输出可 JSON 序列化的前置诊断结果。"""

    path = Path(db_path) if db_path is not None else DEFAULT_I2_DATABASE
    path = path.expanduser().resolve(strict=True)
    if not path.is_file():
        raise FileNotFoundError(f"i2 数据库不是普通文件: {path}")

    before = path.stat()
    connection = sqlite3.connect(_readonly_uri(path), uri=True)
    connection.row_factory = sqlite3.Row
    try:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(range_snapshots)")}
        required = {
            "id", "session_id", "force_stage", "stage_cycle_index",
            "stage_cycle_count", "protocol_cycle", "target_mm",
            "actual_pos_mm", "reflectance", "sample_repeat",
            "wave_b64", "wave_count", "wave_format", "add_num_wave",
        }
        absent = sorted(required - columns)
        if absent:
            raise ValueError("range_snapshots 缺少必需字段: " + ", ".join(absent))
        total_frames = connection.execute("SELECT COUNT(*) FROM range_snapshots").fetchone()[0]
        selected_columns = sorted(columns)
        query = (
            "SELECT " + ",".join(f'\"{name}\"' for name in selected_columns)
            + " FROM range_snapshots WHERE protocol_cycle='S0S1S2' "
              "AND stage_cycle_count=3 ORDER BY session_id,id"
        )
        candidate_rows = list(connection.execute(query))
    finally:
        connection.close()

    groups: list[dict[str, Any]] = []
    session_counters: Counter[int] = Counter()
    by_session: dict[int, list[sqlite3.Row]] = {}
    for row in candidate_rows:
        by_session.setdefault(int(row["session_id"]), []).append(row)
    for session_id, session_rows in sorted(by_session.items()):
        for item_rows in _partition_legacy_rows(session_rows):
            session_counters[session_id] += 1
            pair_id = f"LEGACY-S{session_id}-P{session_counters[session_id]:04d}"
            groups.append(_group_result(item_rows, legacy_pair_id=pair_id, table_columns=columns))

    counts = Counter(group["classification"] for group in groups)
    missing_counts: Counter[str] = Counter()
    reason_code_counts: Counter[str] = Counter()
    for group in groups:
        missing_counts.update(group["missing_fields"])
        reason_code_counts.update(group["reason_codes"])

    # Facet 只描述本次已经返回的诊断库存，前端据此做内存筛选，不再查询数据库。
    filter_facets = {
        "session_ids": sorted({group["session_id"] for group in groups if group["session_id"] is not None}),
        "classifications": sorted({group["classification"] for group in groups}),
        "reason_codes": sorted(reason_code_counts),
        "missing_fields": sorted(missing_counts),
        "reflectances": sorted(
            {
                str(group["condition"]["reflectance"])
                for group in groups
                if _meaningful(group["condition"]["reflectance"])
            }
        ),
    }
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise RuntimeError("扫描期间数据库身份发生变化，拒绝签发诊断结果")

    return {
        "success": True,
        "inventory_schema_version": 1,
        "operation": "SCAN_I2_DATABASE",
        "read_only": True,
        "database_written": False,
        "device_connected": False,
        "database_identity": {
            "path": str(path),
            "size_bytes": before.st_size,
            "mtime_ns": before.st_mtime_ns,
            "sha256": _file_sha256(path),
            "sqlite_uri_mode": "ro+immutable",
        },
        "total_frames": int(total_frames),
        "structured_stage_frames": len(candidate_rows),
        "three_stage_candidate_groups": len(groups),
        "classification_counts": {
            H1_DIAGNOSTIC_ONLY: counts[H1_DIAGNOSTIC_ONLY],
            T1_READY: counts[T1_READY],
            REJECT_STRUCTURAL: counts[REJECT_STRUCTURAL],
        },
        "groups": groups,
        "filter_facets": filter_facets,
        "missing_field_counts": dict(sorted(missing_counts.items())),
        "reason_code_counts": dict(sorted(reason_code_counts.items())),
        "recapture_suggestions": [
            "新采集必须以同一个 truth_group_id 原子提交强制 S0/S1/S2",
            "补齐完整版本链、StageConfigSnapshot、累加与波形语义",
            "训练、独立验证和最终测试必须使用隔离采集批次",
        ],
        "truthfulness": {
            "legacy_pair_id_is_diagnostic_only": True,
            "legacy_range_snapshots_can_be_t1": False,
            "frame_bundle_fabricated": False,
            "data_router_called": False,
        },
    }


__all__ = [
    "DEFAULT_I2_DATABASE", "H1_DIAGNOSTIC_ONLY", "REJECT_STRUCTURAL",
    "REASON_ACTUAL_ACCUM_COUNT_MISSING",
    "REASON_FORMAL_CONTRACT_FIELDS_MISSING",
    "REASON_LEGACY_GROUP_CONDITION_MISMATCH",
    "REASON_LEGACY_NON_ATOMIC_GROUPING",
    "REASON_LEGACY_STAGE_SEQUENCE_INVALID",
    "REASON_LEGACY_WAVEFORM_INVALID",
    "INVENTORY_ROUTE_H1", "INVENTORY_ROUTE_RECAPTURE",
    "RECAPTURE_ACTION_NEW_ATOMIC_GROUP",
    "T1_READY", "scan_i2_database",
]
