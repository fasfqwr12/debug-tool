"""i2 调试数据库 (独立 SQLite, 不混入 test_records.db).

设计文档: docs/I2_DEBUG_DB.md

提供:
- 自动 schema 初始化 (CREATE TABLE IF NOT EXISTS)
- 会话 CRUD       (start / end / list / get_active)
- 测距点写入       (log_measure)
- 查询 + 过滤      (query_measures)
- 异常自动分类      (基于已有字段; reject_code 来自固件后落地)
- 导出             (csv / jsonl / zip)

所有公共函数线程安全 (内部连接池 + lock).
所有公共函数返回 dict, 没有抛异常 — 调用方查 `success` 字段.
"""

from __future__ import annotations

import base64
import csv
import io
import json
import os
import sqlite3
import struct
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# 路径解析: 优先 main_web.py 同级 data/, 兼容 PyInstaller 打包后路径
# ---------------------------------------------------------------------------

def _resolve_data_dir() -> Path:
    env_data_dir = os.environ.get("GL_DATA_DIR", "").strip()
    if env_data_dir:
        data_dir = Path(env_data_dir).expanduser()
        data_dir.mkdir(parents=True, exist_ok=True)
        return data_dir

    here = Path(__file__).resolve()
    # core/debug_db.py -> project root = here.parent.parent
    candidates = [
        here.parent.parent / "data",
    ]
    meipass = os.environ.get("_MEIPASS")
    if meipass:
        candidates.insert(0, Path(meipass) / "data")
    for cand in candidates:
        if cand.exists():
            return cand
    candidates[0].mkdir(parents=True, exist_ok=True)
    return candidates[0]


_DATA_DIR = _resolve_data_dir()
_DB_PATH = _DATA_DIR / "i2_debug.db"
_EXPORT_DIR = _DATA_DIR / "exports" / "i2_debug"
_EXPORT_DIR.mkdir(parents=True, exist_ok=True)

_LOCK = threading.RLock()
_ACTIVE_SESSION_ID: Optional[int] = None   # 进程内缓存

SCHEMA_SQL = """
-- 公共字段：所有表都包含设备身份和追踪字段
-- device_model, mcu_uid, hardware_version, software_version, build_time, firmware_fingerprint

CREATE TABLE IF NOT EXISTS debug_sessions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    project_name TEXT    NOT NULL,
    note         TEXT,
    started_at   REAL    NOT NULL,
    ended_at     REAL,
    operator     TEXT
);
CREATE INDEX IF NOT EXISTS idx_ds_project ON debug_sessions(project_name);
CREATE INDEX IF NOT EXISTS idx_ds_started ON debug_sessions(started_at);

-- 快速测距记录（不含波形）
CREATE TABLE IF NOT EXISTS fast_range_records (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL REFERENCES debug_sessions(id),
    ts              REAL    NOT NULL,
    success         INTEGER NOT NULL,
    error_msg       TEXT,
    -- 测距结果
    distance_mm     REAL,
    uncal_distance_mm REAL,
    status          TEXT,
    stop_reason     TEXT,

    -- 时间统计
    firmware_measure_ms INTEGER,
    host_roundtrip_ms   INTEGER,

    -- 设备信息
    device_model    TEXT,
    mcu_uid         TEXT,
    hardware_version INTEGER,
    software_version INTEGER,
    build_time      TEXT,
    firmware_fingerprint TEXT,

    -- 其他
    mcu_temp_x10    INTEGER,
    apd_vol         INTEGER,
    ld_vol          INTEGER,
    raw_hex         TEXT,
    note            TEXT,
    user_tag        TEXT
);
CREATE INDEX IF NOT EXISTS idx_fr_session ON fast_range_records(session_id);
CREATE INDEX IF NOT EXISTS idx_fr_ts ON fast_range_records(ts);

-- 现场快照记录（含波形）
CREATE TABLE IF NOT EXISTS range_snapshots (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL REFERENCES debug_sessions(id),
    ts              REAL    NOT NULL,
    success         INTEGER NOT NULL,
    error_msg       TEXT,
    hit             INTEGER,
    status          TEXT,

    -- 测距结果
    distance_mm     REAL,
    uncal_distance_mm REAL,
    pulse_width     INTEGER,
    stage           INTEGER,
    force_stage     INTEGER,
    front_x10       INTEGER,
    front_dist_raw  INTEGER,
    front_distance_mm REAL,
    peak_x10        INTEGER,
    peak_dist_raw   INTEGER,
    peak_distance_mm REAL,
    stop_reason     TEXT,
    actual_seg_count INTEGER,

    -- 算法字段
    drift           INTEGER,
    anchor_pos      INTEGER,
    peak_pos        INTEGER,
    peak_val        INTEGER,
    signal_norm100  INTEGER,
    noise_max       INTEGER,
    freq_raw        INTEGER,
    add_num_wave    INTEGER,

    -- 设备信息
    device_model    TEXT,
    mcu_uid         TEXT,
    hardware_version INTEGER,
    software_version INTEGER,
    build_time      TEXT,
    firmware_fingerprint TEXT,

    -- 系统字段
    apd_vol         INTEGER,
    ld_vol          INTEGER,
    mcu_temp_x10    INTEGER,

    -- 波形
    wave_count      INTEGER,
    wave_b64        TEXT,
    wave_format     TEXT,

    -- 时间
    host_roundtrip_ms INTEGER,

    -- 原始数据
    raw_hex         TEXT,
    note            TEXT,
    user_tag        TEXT
);
CREATE INDEX IF NOT EXISTS idx_rs_session ON range_snapshots(session_id);
CREATE INDEX IF NOT EXISTS idx_rs_ts ON range_snapshots(ts);

-- 分段调试记录
CREATE TABLE IF NOT EXISTS segment_debug_records (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL REFERENCES debug_sessions(id),
    ts              REAL    NOT NULL,
    success         INTEGER NOT NULL,
    error_msg       TEXT,

    -- 强制参数
    force_stage     INTEGER,
    force_seg       INTEGER,
    force_freq      INTEGER,

    -- 结果
    distance_mm     REAL,
    actual_seg_count INTEGER,
    seg_summary     TEXT,

    -- 设备信息
    device_model    TEXT,
    mcu_uid         TEXT,

    -- 波形（可选）
    wave_count      INTEGER,
    wave_b64        TEXT,

    raw_hex         TEXT,
    note            TEXT
);
CREATE INDEX IF NOT EXISTS idx_sd_session ON segment_debug_records(session_id);

-- 参数配置记录
CREATE TABLE IF NOT EXISTS device_config_records (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL REFERENCES debug_sessions(id),
    ts              REAL    NOT NULL,

    -- 配置项
    config_key      TEXT NOT NULL,
    config_value    TEXT,
    config_category TEXT,

    -- 设备信息
    device_model    TEXT,
    mcu_uid         TEXT,

    note            TEXT
);
CREATE INDEX IF NOT EXISTS idx_dc_session ON device_config_records(session_id);
CREATE INDEX IF NOT EXISTS idx_dc_key ON device_config_records(config_key);

-- 校准会话
CREATE TABLE IF NOT EXISTS calibration_records (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL REFERENCES debug_sessions(id),
    ts              REAL    NOT NULL,

    -- 校准信息
    calibration_type TEXT,
    standard_distances TEXT,
    offset          REAL,
    scale           REAL,
    fit_r2          REAL,

    -- 设备信息
    device_model    TEXT,
    mcu_uid         TEXT,

    note            TEXT
);
CREATE INDEX IF NOT EXISTS idx_cr_session ON calibration_records(session_id);

-- 校准点采样
CREATE TABLE IF NOT EXISTS calibration_points (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    calibration_id  INTEGER NOT NULL REFERENCES calibration_records(id),
    ts              REAL    NOT NULL,

    -- 采样信息
    standard_distance_mm REAL,
    measured_distance_mm REAL,
    error_mm       REAL,

    -- 设备信息
    device_model    TEXT,
    mcu_uid         TEXT,

    raw_hex         TEXT,
    note            TEXT
);
CREATE INDEX IF NOT EXISTS idx_cp_calibration ON calibration_points(calibration_id);

-- 设备信息记录
CREATE TABLE IF NOT EXISTS device_info_records (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL REFERENCES debug_sessions(id),
    ts              REAL    NOT NULL,

    -- 设备身份
    device_model    TEXT,
    mcu_uid         TEXT,
    hardware_version INTEGER,
    software_version INTEGER,
    bl_version      INTEGER,
    flash_size      INTEGER,
    app_start       INTEGER,
    app_max_size    INTEGER,
    app_actual_size INTEGER,
    app_crc         INTEGER,
    firmware_fingerprint TEXT,

    -- 协议版本
    protocol_version TEXT,

    raw_hex         TEXT,
    note            TEXT
);
CREATE INDEX IF NOT EXISTS idx_di_session ON device_info_records(session_id);
CREATE INDEX IF NOT EXISTS idx_di_uid ON device_info_records(mcu_uid);

-- 保留旧表用于兼容
CREATE TABLE IF NOT EXISTS debug_measures (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL REFERENCES debug_sessions(id),
    ts              REAL    NOT NULL,
    success         INTEGER NOT NULL,
    error_msg       TEXT,

    cal_dist_raw    INTEGER,
    uncal_dist_raw  INTEGER,
    pulse_width     INTEGER,
    stage           INTEGER,
    front_x10       INTEGER,
    front_dist_raw  INTEGER,
    front_distance_mm REAL,
    peak_x10        INTEGER,
    peak_dist_raw   INTEGER,
    peak_distance_mm REAL,
    wave_count      INTEGER,

    distance_mm     REAL,
    uncal_dist_mm   REAL,
    amplitude       INTEGER,
    peak_index      INTEGER,
    baseline        INTEGER,
    quality_x1000   INTEGER,

    raw_hex         TEXT,
    wave_b64        TEXT,
    time_ms         INTEGER,

    -- 固件 telemetry (后续 Session 3 填; 现阶段 NULL)
    reject_code     INTEGER,
    seg_count       INTEGER,
    drift           INTEGER,
    noise_max       INTEGER,
    peak_val        INTEGER,
    apd_vol         INTEGER,
    ld_vol          INTEGER,
    mcu_temp        INTEGER,

    anomaly_code    TEXT,
    user_tag        TEXT,
    note            TEXT
);
CREATE INDEX IF NOT EXISTS idx_dm_session ON debug_measures(session_id);
CREATE INDEX IF NOT EXISTS idx_dm_ts      ON debug_measures(ts);
CREATE INDEX IF NOT EXISTS idx_dm_anomaly ON debug_measures(anomaly_code);
CREATE INDEX IF NOT EXISTS idx_dm_session_ts ON debug_measures(session_id, ts);
"""


_SLIPWAY_CONTEXT_COLUMNS: List[Tuple[str, str]] = [
    ("source_tab", "TEXT"),
    ("record_type", "TEXT"),
    ("function_name", "TEXT"),
    ("device_model", "TEXT"),
    ("mcu_uid", "TEXT"),
    ("firmware_fingerprint", "TEXT"),
    ("app_crc", "TEXT"),
    ("target_mm", "REAL"),
    ("actual_pos_mm", "REAL"),
    ("reflectance", "TEXT"),
    ("segment_idx", "INTEGER"),
    ("sample", "INTEGER"),
    ("sample_count", "INTEGER"),
    ("sample_repeat", "INTEGER"),
    ("base_sample_count", "INTEGER"),
    ("protocol_cycle", "TEXT"),
    ("stage_cycle_index", "INTEGER"),
    ("stage_cycle_count", "INTEGER"),
    ("error_mm", "REAL"),
]

_CATEGORY_CONTEXT_COLUMNS: List[Tuple[str, str]] = [
    ("source_tab", "TEXT"),
    ("record_type", "TEXT"),
    ("function_name", "TEXT"),
    ("app_crc", "TEXT"),
    ("target_mm", "REAL"),
    ("actual_pos_mm", "REAL"),
    ("reflectance", "TEXT"),
    ("segment_idx", "INTEGER"),
    ("sample", "INTEGER"),
    ("sample_count", "INTEGER"),
    ("sample_repeat", "INTEGER"),
    ("base_sample_count", "INTEGER"),
    ("protocol_cycle", "TEXT"),
    ("stage_cycle_index", "INTEGER"),
    ("stage_cycle_count", "INTEGER"),
    ("error_mm", "REAL"),
]

_ELECTRICAL_COLUMNS: List[Tuple[str, str]] = [
    ("ld_vol", "INTEGER"),
]

_PICKOFF_DIAG_COLUMNS: List[Tuple[str, str]] = [
    ("front_dist_raw", "INTEGER"),
    ("front_distance_mm", "REAL"),
    ("peak_x10", "INTEGER"),
    ("peak_dist_raw", "INTEGER"),
    ("peak_distance_mm", "REAL"),
]

# 完整同帧事务证据只由严格 CaptureFacts 汇合链写入；历史行保持 NULL，
# 不执行迁移补造。三个阶段行保存相同 Bundle JSON/SHA，并各自保存阶段哈希。
_TOF_FRAME_EVIDENCE_COLUMNS: List[Tuple[str, str]] = [
    ("profile_hash", "TEXT"),
    ("profile_crc32", "INTEGER"),
    ("profile_version", "INTEGER"),
    ("profile_snapshot_json", "TEXT"),
    ("stage_config_hash", "TEXT"),
    ("stage_config_snapshot_json", "TEXT"),
    ("frame_bundle_json", "TEXT"),
    ("frame_bundle_sha256", "TEXT"),
]

_RANGE_STATE_COLUMNS: List[Tuple[str, str]] = [
    ("hit", "INTEGER"),
    ("status", "TEXT"),
    ("force_stage", "INTEGER"),
]

_RANGE_SIGNAL_COLUMNS: List[Tuple[str, str]] = [
    ("signal_norm100", "INTEGER"),
]

_EXTRA_TABLE_COLUMNS: Dict[str, List[Tuple[str, str]]] = {
    "debug_measures": _SLIPWAY_CONTEXT_COLUMNS + _ELECTRICAL_COLUMNS + _PICKOFF_DIAG_COLUMNS,
    "fast_range_records": _CATEGORY_CONTEXT_COLUMNS + _ELECTRICAL_COLUMNS,
    "range_snapshots": _CATEGORY_CONTEXT_COLUMNS + _ELECTRICAL_COLUMNS + _PICKOFF_DIAG_COLUMNS + _RANGE_STATE_COLUMNS + _RANGE_SIGNAL_COLUMNS + _TOF_FRAME_EVIDENCE_COLUMNS,
}


def _ensure_extra_columns(conn) -> None:
    """Migrate nullable debug/slipway columns in-place; safe for old DB files."""
    for table, cols in _EXTRA_TABLE_COLUMNS.items():
        existing = {
            str(row["name"])
            for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for name, decl in cols:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                existing.add(name)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dm_source_tab ON debug_measures(source_tab)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dm_record_type ON debug_measures(record_type)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_fr_source_tab ON fast_range_records(source_tab)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_rs_source_tab ON range_snapshots(source_tab)")
    # 性能: session_list 的设备汇总 GROUP BY(session_id, device_model, mcu_uid) 复合索引,
    # 让聚合走索引不回表扫大 blob 页. 实测 session_list 28ms -> 2ms.
    for _tbl in ("range_snapshots", "fast_range_records", "debug_measures", "device_info_records"):
        try:
            conn.execute(
                f"CREATE INDEX IF NOT EXISTS idx_{_tbl[:6]}_sid_dev "
                f"ON {_tbl}(session_id, device_model, mcu_uid)"
            )
        except Exception:
            pass
    # 性能: session_classify_all 的指纹扫描覆盖索引. range_snapshots 行里夹着 wave_b64/raw_hex
    # 大 blob, 普通全表扫会读大量 blob 页(~126ms); 覆盖索引只含指纹列, 扫描跳过 blob.
    # 实测 classify_all(200) 165ms -> 63ms.
    try:
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_rs_fp_cover ON range_snapshots("
            "session_id, record_type, source_tab, add_num_wave, stage, freq_raw, "
            "peak_pos, distance_mm, actual_pos_mm)"
        )
    except Exception:
        pass
    conn.execute(
        "UPDATE range_snapshots SET signal_norm100 = peak_val "
        "WHERE signal_norm100 IS NULL AND peak_val IS NOT NULL"
    )


# ---------------------------------------------------------------------------
# 连接管理
# ---------------------------------------------------------------------------

def _connect() -> sqlite3.Connection:
    """每次拿一条新连接, SQLite 内部串行化, 加 row_factory 让查询返回 dict."""
    conn = sqlite3.connect(str(_DB_PATH), timeout=15.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


_SCHEMA_INITED = False


def init_schema() -> None:
    """启动时调一次. 重复调安全 (IF NOT EXISTS)."""
    global _SCHEMA_INITED
    with _LOCK:
        if _SCHEMA_INITED:
            return
        with _connect() as conn:
            conn.executescript(SCHEMA_SQL)
            _ensure_extra_columns(conn)
        _SCHEMA_INITED = True


def _ensure_schema() -> None:
    if not _SCHEMA_INITED:
        init_schema()


def db_path() -> str:
    """供 UI / 调试用, 返回 db 绝对路径."""
    return str(_DB_PATH)


# ---------------------------------------------------------------------------
# 会话 CRUD
# ---------------------------------------------------------------------------

def session_start(project_name: str, note: Optional[str] = None,
                  operator: Optional[str] = None) -> Dict[str, Any]:
    """开一个新会话, 自动 end 之前任何活跃会话."""
    _ensure_schema()
    global _ACTIVE_SESSION_ID
    project_name = (project_name or "").strip() or "default"
    now = time.time()
    with _LOCK:
        with _connect() as conn:
            # close 之前同进程残留的活跃会话 (理论上只有一个, 兜底)
            conn.execute(
                "UPDATE debug_sessions SET ended_at = ? "
                "WHERE ended_at IS NULL", (now,)
            )
            cur = conn.execute(
                "INSERT INTO debug_sessions(project_name, note, started_at, ended_at, operator) "
                "VALUES (?, ?, ?, NULL, ?)",
                (project_name, note, now, operator),
            )
            sid = cur.lastrowid
        _ACTIVE_SESSION_ID = sid
    return {"success": True, "session_id": sid, "project_name": project_name, "started_at": now}


def session_end(session_id: Optional[int] = None) -> Dict[str, Any]:
    """关一个会话 (默认: 当前活跃)."""
    _ensure_schema()
    global _ACTIVE_SESSION_ID
    now = time.time()
    with _LOCK:
        sid = session_id if session_id is not None else _ACTIVE_SESSION_ID
        if sid is None:
            return {"success": False, "error": "no active session"}
        with _connect() as conn:
            conn.execute(
                "UPDATE debug_sessions SET ended_at = ? WHERE id = ? AND ended_at IS NULL",
                (now, sid),
            )
        if _ACTIVE_SESSION_ID == sid:
            _ACTIVE_SESSION_ID = None
    return {"success": True, "session_id": sid, "ended_at": now}


def session_get_active() -> Dict[str, Any]:
    """返回当前活跃会话 row, 没有就 null."""
    _ensure_schema()
    with _LOCK:
        with _connect() as conn:
            row = conn.execute(
                "SELECT * FROM debug_sessions WHERE ended_at IS NULL "
                "ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
    if row is None:
        return {"success": True, "session": None}
    return {"success": True, "session": dict(row)}


def session_validate_capture_target(session_id: int) -> Dict[str, Any]:
    """校验真实采集的显式入库会话；不创建、猜测或切换会话。"""
    _ensure_schema()
    try:
        sid = int(session_id)
    except (TypeError, ValueError):
        return {"success": False, "status": "SESSION_ID_INVALID", "session": None}
    if sid <= 0:
        return {"success": False, "status": "SESSION_ID_INVALID", "session": None}
    with _LOCK:
        with _connect() as conn:
            row = conn.execute(
                "SELECT * FROM debug_sessions WHERE id = ?", (sid,)
            ).fetchone()
    if row is None:
        return {"success": False, "status": "SESSION_NOT_FOUND", "session": None}
    item = dict(row)
    if item.get("ended_at") is not None:
        return {"success": False, "status": "SESSION_NOT_ACTIVE", "session": item}
    return {"success": True, "status": "SESSION_READY", "session": item}


_SESSION_CHILD_TABLES = (
    "debug_measures",
    "fast_range_records",
    "range_snapshots",
    "device_info_records",
)


def _session_child_count(conn, sid: int) -> int:
    total = 0
    for table in _SESSION_CHILD_TABLES:
        total += int(conn.execute(
            f"SELECT COUNT(*) AS n FROM {table} WHERE session_id = ?", (sid,)
        ).fetchone()["n"])
    return total


def _session_device_summary(conn, sid: int) -> Dict[str, Any]:
    model_counts: Dict[str, int] = {}
    uid_counts: Dict[str, int] = {}
    for table in _SESSION_CHILD_TABLES:
        rows = conn.execute(
            f"SELECT device_model, mcu_uid, COUNT(*) AS n FROM {table} "
            "WHERE session_id = ? GROUP BY device_model, mcu_uid",
            (sid,)
        ).fetchall()
        for row in rows:
            n = int(row["n"] or 0)
            model = _clean_group_value(row["device_model"])
            uid = _clean_group_value(row["mcu_uid"])
            if model:
                model_counts[model] = model_counts.get(model, 0) + n
            if uid:
                uid_counts[uid] = uid_counts.get(uid, 0) + n

    def _ranked(counts: Dict[str, int]) -> List[str]:
        return [k for k, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]

    models = _ranked(model_counts)
    uids = _ranked(uid_counts)
    model_label = models[0] if models else "未分类"
    uid_label = uids[0] if uids else "未分类"
    return {
        "device_model": model_label,
        "mcu_uid": uid_label,
        "device_models": models,
        "mcu_uids": uids,
        "device_group": f"{model_label} / {uid_label}",
        "unclassified_device": 0 if (models or uids) else 1,
    }


def _session_counts_batch(conn, sids: List[int]) -> Dict[int, Dict[str, int]]:
    """批量统计每个 session 的各子表行数 (替代 session_list 里的 per-session 6 个相关子查询).
    一张子表一条 GROUP BY 查询, 在内存里合并, 把 O(N*子表数) 降到 O(子表数)."""
    out: Dict[int, Dict[str, int]] = {
        sid: {
            "legacy_count": 0,
            "fast_range_count": 0,
            "range_snapshot_count": 0,
            "slipway_count": 0,
            "slipway_aaee_count": 0,
            "device_info_count": 0,
        }
        for sid in sids
    }
    if not sids:
        return out
    # 单查询全量 GROUP BY (不带 session_id IN 列表, 直接全表 group; 子表都有 session_id 索引)
    for col, table in (
        ("legacy_count", "debug_measures"),
        ("fast_range_count", "fast_range_records"),
        ("range_snapshot_count", "range_snapshots"),
        ("device_info_count", "device_info_records"),
    ):
        try:
            for r in conn.execute(
                f"SELECT session_id AS sid, COUNT(*) AS n FROM {table} GROUP BY session_id"
            ):
                sid = int(r["sid"])
                if sid in out:
                    out[sid][col] = int(r["n"] or 0)
        except Exception:
            pass
    # slipway 子计数
    try:
        for r in conn.execute(
            "SELECT session_id AS sid, COUNT(*) AS n FROM range_snapshots "
            "WHERE (source_tab = 'slipway' OR record_type = 'slipway') GROUP BY session_id"
        ):
            sid = int(r["sid"])
            if sid in out:
                out[sid]["slipway_count"] = int(r["n"] or 0)
    except Exception:
        pass
    try:
        for r in conn.execute(
            "SELECT session_id AS sid, COUNT(*) AS n FROM range_snapshots "
            "WHERE record_type = 'slipway_aaee' OR function_name IN ('i2_aaee_stage0','i2_aaee_stage1','i2_aaee_stage2') "
            "GROUP BY session_id"
        ):
            sid = int(r["sid"])
            if sid in out:
                out[sid]["slipway_aaee_count"] = int(r["n"] or 0)
    except Exception:
        pass
    for sid, c in out.items():
        c["count"] = (c["legacy_count"] + c["fast_range_count"]
                      + c["range_snapshot_count"] + c["device_info_count"])
    return out


def _session_device_summary_batch(conn, sids: List[int]) -> Dict[int, Dict[str, Any]]:
    """批量算每个 session 的设备汇总 (替代 per-session 4 张子表各一条 GROUP BY).
    每张子表一条全量 GROUP BY (session_id, device_model, mcu_uid), 内存里聚合."""
    model_counts: Dict[int, Dict[str, int]] = {sid: {} for sid in sids}
    uid_counts: Dict[int, Dict[str, int]] = {sid: {} for sid in sids}
    sid_set = set(sids)
    for table in _SESSION_CHILD_TABLES:
        try:
            rows = conn.execute(
                f"SELECT session_id AS sid, device_model, mcu_uid, COUNT(*) AS n FROM {table} "
                "GROUP BY session_id, device_model, mcu_uid"
            ).fetchall()
        except Exception:
            continue
        for row in rows:
            sid = int(row["sid"]) if row["sid"] is not None else None
            if sid not in sid_set:
                continue
            n = int(row["n"] or 0)
            model = _clean_group_value(row["device_model"])
            uid = _clean_group_value(row["mcu_uid"])
            if model:
                model_counts[sid][model] = model_counts[sid].get(model, 0) + n
            if uid:
                uid_counts[sid][uid] = uid_counts[sid].get(uid, 0) + n

    def _ranked(counts: Dict[str, int]) -> List[str]:
        return [k for k, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]

    out: Dict[int, Dict[str, Any]] = {}
    for sid in sids:
        models = _ranked(model_counts.get(sid, {}))
        uids = _ranked(uid_counts.get(sid, {}))
        model_label = models[0] if models else "未分类"
        uid_label = uids[0] if uids else "未分类"
        out[sid] = {
            "device_model": model_label,
            "mcu_uid": uid_label,
            "device_models": models,
            "mcu_uids": uids,
            "device_group": f"{model_label} / {uid_label}",
            "unclassified_device": 0 if (models or uids) else 1,
        }
    return out


def session_list(project_name: Optional[str] = None, limit: int = 100) -> Dict[str, Any]:
    """列会话 (可按项目名过滤). 含每会话的 measure 计数.

    性能: 旧版对每个 session 跑 6 个相关子查询 + 4 张子表 GROUP BY (N+1, 60 个会话 ~146ms).
    新版先取 session 行, 再用批量 GROUP BY 一次性算 counts/device_summary 在内存合并.
    """
    _ensure_schema()
    sql = "SELECT s.* FROM debug_sessions s "
    params: List[Any] = []
    if project_name:
        sql += "WHERE s.project_name = ? "
        params.append(project_name)
    sql += "ORDER BY s.started_at DESC LIMIT ?"
    params.append(int(limit))
    with _LOCK:
        with _connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            sids = [int(r["id"]) for r in rows]
            counts = _session_counts_batch(conn, sids)
            summaries = _session_device_summary_batch(conn, sids)
            sessions = []
            for row in rows:
                item = dict(row)
                sid = int(item["id"])
                item.update(counts.get(sid, {}))
                item.update(summaries.get(sid, {}))
                sessions.append(item)
    return {"success": True, "sessions": sessions}


def session_update_note(session_id: int, note: Optional[str]) -> Dict[str, Any]:
    _ensure_schema()
    with _LOCK:
        with _connect() as conn:
            conn.execute(
                "UPDATE debug_sessions SET note = ? WHERE id = ?",
                (note, session_id),
            )
    return {"success": True}


def session_update_project_name(session_id: int, project_name: str) -> Dict[str, Any]:
    _ensure_schema()
    sid = int(session_id)
    name = (project_name or "").strip()
    if not name:
        return {"success": False, "error": "project_name is empty"}
    with _LOCK:
        with _connect() as conn:
            row = conn.execute(
                "SELECT * FROM debug_sessions WHERE id = ?", (sid,)
            ).fetchone()
            if row is None:
                return {"success": False, "error": f"session not found: {sid}"}
            conn.execute(
                "UPDATE debug_sessions SET project_name = ? WHERE id = ?",
                (name, sid),
            )
            updated = conn.execute(
                "SELECT * FROM debug_sessions WHERE id = ?", (sid,)
            ).fetchone()
    return {"success": True, "session_id": sid, "project_name": name, "session": dict(updated)}


def session_delete(session_id: int) -> Dict[str, Any]:
    """删除一个调试会话，并同步删除该会话下的所有波形/测距记录。"""
    _ensure_schema()
    sid = int(session_id)
    global _ACTIVE_SESSION_ID
    with _LOCK:
        with _connect() as conn:
            row = conn.execute(
                "SELECT id, project_name FROM debug_sessions WHERE id = ?", (sid,)
            ).fetchone()
            if row is None:
                return {"success": False, "error": f"session not found: {sid}"}
            count = _session_child_count(conn, sid)
            for table in _SESSION_CHILD_TABLES:
                conn.execute(f"DELETE FROM {table} WHERE session_id = ?", (sid,))
            conn.execute("DELETE FROM debug_sessions WHERE id = ?", (sid,))
            if _ACTIVE_SESSION_ID == sid:
                _ACTIVE_SESSION_ID = None
    return {
        "success": True,
        "session_id": sid,
        "project_name": row["project_name"],
        "count": int(count),
    }


def session_recent_projects(limit: int = 10) -> Dict[str, Any]:
    """供 UI 项目下拉用: 最近用过的项目名 (按最近开会话时间)."""
    _ensure_schema()
    with _LOCK:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT project_name, MAX(started_at) AS last_ts "
                "FROM debug_sessions GROUP BY project_name "
                "ORDER BY last_ts DESC LIMIT ?", (int(limit),)
            ).fetchall()
    return {"success": True, "projects": [r["project_name"] for r in rows]}


# ---------------------------------------------------------------------------
# 用户手动标签 (覆盖自动分类)
# ---------------------------------------------------------------------------

def _ensure_user_label_table(conn) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS session_user_labels ("
        "  session_id INTEGER PRIMARY KEY,"
        "  category   TEXT,"
        "  trial_mode TEXT,"
        "  expected   TEXT,"
        "  target_mm  INTEGER,"
        "  note       TEXT,"
        "  updated_at TEXT,"
        "  must_pass  INTEGER DEFAULT 0,"  # 必过基线: 训练后 100% 过这些 session 才算通过
        "  blind_zone_mm INTEGER DEFAULT 0"  # 滑台盲区上限 (0 = 默认 2000mm, >0 = 自定义)
        ")"
    )
    # 老库 migrate (新加列)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(session_user_labels)").fetchall()]
    if "must_pass" not in cols:
        try:
            conn.execute("ALTER TABLE session_user_labels ADD COLUMN must_pass INTEGER DEFAULT 0")
        except Exception:
            pass
    if "blind_zone_mm" not in cols:
        try:
            conn.execute("ALTER TABLE session_user_labels ADD COLUMN blind_zone_mm INTEGER DEFAULT 0")
        except Exception:
            pass


def session_user_label_get(session_id: int) -> Dict[str, Any]:
    _ensure_schema()
    sid = int(session_id)
    with _LOCK:
        with _connect() as conn:
            _ensure_user_label_table(conn)
            row = conn.execute(
                "SELECT * FROM session_user_labels WHERE session_id = ?", (sid,)
            ).fetchone()
    return {"success": True, "label": dict(row) if row else None}


def session_user_label_set(session_id: int, category: Optional[str] = None,
                            trial_mode: Optional[str] = None,
                            expected: Optional[str] = None,
                            target_mm: Optional[int] = None,
                            note: Optional[str] = None,
                            must_pass: Optional[int] = None,
                            blind_zone_mm: Optional[int] = None) -> Dict[str, Any]:
    """写入/更新用户标签. 字段为 None 表示不改 (保留旧值); 空字符串表示清除."""
    _ensure_schema()
    sid = int(session_id)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    with _LOCK:
        with _connect() as conn:
            _ensure_user_label_table(conn)
            row = conn.execute(
                "SELECT * FROM session_user_labels WHERE session_id = ?", (sid,)
            ).fetchone()
            if row:
                cur = dict(row)
                if category is not None: cur["category"] = category or None
                if trial_mode is not None: cur["trial_mode"] = trial_mode or None
                if expected is not None: cur["expected"] = expected or None
                if target_mm is not None:
                    try:
                        cur["target_mm"] = int(target_mm) if str(target_mm).strip() else None
                    except Exception:
                        cur["target_mm"] = None
                if note is not None: cur["note"] = note or None
                if must_pass is not None:
                    try:
                        cur["must_pass"] = 1 if int(must_pass) else 0
                    except Exception:
                        cur["must_pass"] = 0
                if blind_zone_mm is not None:
                    try:
                        cur["blind_zone_mm"] = max(0, int(blind_zone_mm))
                    except Exception:
                        cur["blind_zone_mm"] = 0
                cur["updated_at"] = now
                conn.execute(
                    "UPDATE session_user_labels SET category=?, trial_mode=?, expected=?, target_mm=?, note=?, must_pass=?, blind_zone_mm=?, updated_at=? WHERE session_id=?",
                    (cur["category"], cur["trial_mode"], cur["expected"], cur["target_mm"], cur["note"],
                     int(cur.get("must_pass") or 0), int(cur.get("blind_zone_mm") or 0),
                     cur["updated_at"], sid),
                )
            else:
                tm = None
                try:
                    tm = int(target_mm) if target_mm not in (None, "") else None
                except Exception:
                    pass
                mp = 0
                try:
                    mp = 1 if int(must_pass or 0) else 0
                except Exception:
                    pass
                bz = 0
                try:
                    bz = max(0, int(blind_zone_mm or 0))
                except Exception:
                    pass
                conn.execute(
                    "INSERT INTO session_user_labels (session_id, category, trial_mode, expected, target_mm, note, must_pass, blind_zone_mm, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (sid, category or None, trial_mode or None, expected or None, tm, note or None, mp, bz, now),
                )
            row = conn.execute(
                "SELECT * FROM session_user_labels WHERE session_id = ?", (sid,)
            ).fetchone()
    return {"success": True, "label": dict(row) if row else None}


def session_user_label_list_all() -> Dict[str, Any]:
    _ensure_schema()
    with _LOCK:
        with _connect() as conn:
            _ensure_user_label_table(conn)
            rows = conn.execute("SELECT * FROM session_user_labels").fetchall()
    return {"success": True, "labels": [dict(r) for r in rows]}


def must_pass_session_ids() -> Dict[str, Any]:
    """列出所有用户标了 must_pass=1 的 session id (供训练老基线 / 验证回归用)."""
    _ensure_schema()
    with _LOCK:
        with _connect() as conn:
            _ensure_user_label_table(conn)
            rows = conn.execute(
                "SELECT session_id FROM session_user_labels WHERE COALESCE(must_pass,0) > 0"
            ).fetchall()
    return {"success": True, "ids": [int(r["session_id"]) for r in rows]}


# 滑台盲区默认值 (mm). 用户没标 blind_zone_mm 时用此值.
SLIPWAY_BLIND_ZONE_DEFAULT_MM = 2000


def slipway_blind_zone_mm(session_id: int) -> int:
    """返回 session 的滑台盲区上限. 用户标过用用户的, 否则用默认 2000mm."""
    _ensure_schema()
    sid = int(session_id)
    with _LOCK:
        with _connect() as conn:
            _ensure_user_label_table(conn)
            row = conn.execute(
                "SELECT blind_zone_mm FROM session_user_labels WHERE session_id = ?",
                (sid,),
            ).fetchone()
    if row and row["blind_zone_mm"] is not None:
        try:
            v = int(row["blind_zone_mm"])
            if v > 0:
                return v
        except Exception:
            pass
    return SLIPWAY_BLIND_ZONE_DEFAULT_MM


# ---------------------------------------------------------------------------
# 智能会话分类 (按 row 内容自动分: air / cover / target / slipway / mixed)
# ---------------------------------------------------------------------------

def _session_fingerprint(conn, session_id: int) -> Dict[str, Any]:
    """扫描 session 下所有 row, 统计指纹: 类型/累加次数/距离/峰位 等分布."""
    sid = int(session_id)
    fp = {
        "row_count": 0,
        "source_tables": {},
        "record_types": {},
        "add_num_distribution": {},
        "stage_distribution": {},
        "freq_distribution": {},
        "actual_pos_range": None,
        "actual_pos_unique_count": 0,
        "peak_idx_range": None,
        "peak_idx_median": None,
        "distance_range": None,
        "distance_median": None,
    }
    rows_all = []  # collect (record_type, add_num, stage, freq, peak, dist, actual_pos)

    # range_snapshots
    try:
        cur = conn.execute(
            "SELECT record_type, source_tab, add_num_wave, stage, freq_raw, peak_pos, distance_mm, actual_pos_mm "
            "FROM range_snapshots WHERE session_id = ?", (sid,)
        )
        for r in cur:
            rt = (dict(r).get("record_type")) or (dict(r).get("source_tab")) or "range_snapshot"
            rows_all.append({
                "src": "range_snapshots",
                "record_type": rt,
                "add_num": dict(r).get("add_num_wave"),
                "stage": dict(r).get("stage"),
                "freq": dict(r).get("freq_raw"),
                "peak": dict(r).get("peak_pos"),
                "distance": dict(r).get("distance_mm"),
                "actual_pos": dict(r).get("actual_pos_mm"),
            })
    except Exception:
        pass

    # debug_measures (legacy) — schema differs across versions, defensive
    try:
        # check columns first
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(debug_measures)")]
        sel_cols = []
        for c in ("add_num_wave", "stage", "freq_raw", "peak_pos", "peak_index", "distance_mm"):
            if c in cols:
                sel_cols.append(c)
        if sel_cols:
            cur = conn.execute(
                f"SELECT {', '.join(sel_cols)} FROM debug_measures WHERE session_id = ?", (sid,)
            )
            for r in cur:
                d = dict(r)
                rows_all.append({
                    "src": "debug_measures",
                    "record_type": "debug_measure",
                    "add_num": d.get("add_num_wave"),
                    "stage": d.get("stage"),
                    "freq": d.get("freq_raw"),
                    "peak": d.get("peak_pos") or d.get("peak_index"),
                    "distance": d.get("distance_mm"),
                    "actual_pos": None,
                })
    except Exception:
        pass

    # fast_range_records
    try:
        cur = conn.execute(
            "SELECT 'fast_range' AS record_type, distance_mm, peak_pos "
            "FROM fast_range_records WHERE session_id = ?", (sid,)
        )
        for r in cur:
            rows_all.append({
                "src": "fast_range_records",
                "record_type": "fast_range",
                "add_num": None,
                "stage": None,
                "freq": None,
                "peak": dict(r).get("peak_pos"),
                "distance": dict(r).get("distance_mm"),
                "actual_pos": None,
            })
    except Exception:
        pass

    fp["row_count"] = len(rows_all)
    if not rows_all:
        return fp

    actual_positions = []
    peaks = []
    distances = []
    for r in rows_all:
        fp["source_tables"][r["src"]] = fp["source_tables"].get(r["src"], 0) + 1
        rt = r["record_type"] or "unknown"
        fp["record_types"][rt] = fp["record_types"].get(rt, 0) + 1
        if r["add_num"] is not None:
            key = str(int(r["add_num"]))
            fp["add_num_distribution"][key] = fp["add_num_distribution"].get(key, 0) + 1
        if r["stage"] is not None:
            key = str(int(r["stage"]))
            fp["stage_distribution"][key] = fp["stage_distribution"].get(key, 0) + 1
        if r["freq"] is not None:
            try:
                f = int(r["freq"])
                # bucket freq into 500Hz bands for cleaner distribution
                band = (f // 500) * 500
                fp["freq_distribution"][str(band)] = fp["freq_distribution"].get(str(band), 0) + 1
            except Exception:
                pass
        if r["actual_pos"] is not None:
            try:
                actual_positions.append(float(r["actual_pos"]))
            except Exception:
                pass
        if r["peak"] is not None:
            try:
                peaks.append(int(r["peak"]))
            except Exception:
                pass
        if r["distance"] is not None:
            try:
                distances.append(float(r["distance"]))
            except Exception:
                pass

    if actual_positions:
        fp["actual_pos_range"] = [min(actual_positions), max(actual_positions)]
        fp["actual_pos_unique_count"] = len(set(round(p, 0) for p in actual_positions))
    if peaks:
        peaks_sorted = sorted(peaks)
        fp["peak_idx_range"] = [peaks_sorted[0], peaks_sorted[-1]]
        fp["peak_idx_median"] = peaks_sorted[len(peaks_sorted) // 2]
    if distances:
        d_sorted = sorted(distances)
        fp["distance_range"] = [d_sorted[0], d_sorted[-1]]
        fp["distance_median"] = d_sorted[len(d_sorted) // 2]

    return fp


def _empty_fingerprint() -> Dict[str, Any]:
    return {
        "row_count": 0,
        "source_tables": {},
        "record_types": {},
        "add_num_distribution": {},
        "stage_distribution": {},
        "freq_distribution": {},
        "actual_pos_range": None,
        "actual_pos_unique_count": 0,
        "peak_idx_range": None,
        "peak_idx_median": None,
        "distance_range": None,
        "distance_median": None,
    }


def _finalize_fingerprint(fp: Dict[str, Any], actual_positions, peaks, distances) -> None:
    if actual_positions:
        fp["actual_pos_range"] = [min(actual_positions), max(actual_positions)]
        fp["actual_pos_unique_count"] = len(set(round(p, 0) for p in actual_positions))
    if peaks:
        peaks_sorted = sorted(peaks)
        fp["peak_idx_range"] = [peaks_sorted[0], peaks_sorted[-1]]
        fp["peak_idx_median"] = peaks_sorted[len(peaks_sorted) // 2]
    if distances:
        d_sorted = sorted(distances)
        fp["distance_range"] = [d_sorted[0], d_sorted[-1]]
        fp["distance_median"] = d_sorted[len(d_sorted) // 2]


def _session_fingerprint_batch(conn, sids: List[int]) -> Dict[int, Dict[str, Any]]:
    """批量算多个 session 的指纹 (替代 per-session 各 3 张子表查询).
    每张子表一条全量查询带 session_id, 内存里按 session 聚合. 把 classify_all 的
    O(N*3) 查询降到 3 条 (N=200 时从 ~239ms 降到个位数 ms)."""
    fps: Dict[int, Dict[str, Any]] = {sid: _empty_fingerprint() for sid in sids}
    acc: Dict[int, Dict[str, list]] = {
        sid: {"actual_pos": [], "peaks": [], "distances": []} for sid in sids
    }
    sid_set = set(sids)

    def _bump(fp, key, sub, val):
        if val is None:
            return
        try:
            k = str(int(val))
        except Exception:
            return
        fp[key][k] = fp[key].get(k, 0) + 1

    # range_snapshots
    try:
        cur = conn.execute(
            "SELECT session_id AS sid, record_type, source_tab, add_num_wave, stage, freq_raw, "
            "peak_pos, distance_mm, actual_pos_mm FROM range_snapshots"
        )
        for r in cur:
            sid = int(r["sid"]) if r["sid"] is not None else None
            if sid not in sid_set:
                continue
            fp = fps[sid]
            rt = r["record_type"] or r["source_tab"] or "range_snapshot"
            fp["row_count"] += 1
            fp["source_tables"]["range_snapshots"] = fp["source_tables"].get("range_snapshots", 0) + 1
            fp["record_types"][rt] = fp["record_types"].get(rt, 0) + 1
            _bump(fp, "add_num_distribution", "add", r["add_num_wave"])
            _bump(fp, "stage_distribution", "stage", r["stage"])
            if r["freq_raw"] is not None:
                try:
                    band = (int(r["freq_raw"]) // 500) * 500
                    fp["freq_distribution"][str(band)] = fp["freq_distribution"].get(str(band), 0) + 1
                except Exception:
                    pass
            if r["actual_pos_mm"] is not None:
                try: acc[sid]["actual_pos"].append(float(r["actual_pos_mm"]))
                except Exception: pass
            if r["peak_pos"] is not None:
                try: acc[sid]["peaks"].append(int(r["peak_pos"]))
                except Exception: pass
            if r["distance_mm"] is not None:
                try: acc[sid]["distances"].append(float(r["distance_mm"]))
                except Exception: pass
    except Exception:
        pass

    # debug_measures (legacy, schema 可能不同)
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(debug_measures)")]
        sel = [c for c in ("add_num_wave", "stage", "freq_raw", "peak_pos", "peak_index", "distance_mm") if c in cols]
        if sel:
            cur = conn.execute(f"SELECT session_id AS sid, {', '.join(sel)} FROM debug_measures")
            for r in cur:
                d = dict(r)
                sid = int(d["sid"]) if d.get("sid") is not None else None
                if sid not in sid_set:
                    continue
                fp = fps[sid]
                fp["row_count"] += 1
                fp["source_tables"]["debug_measures"] = fp["source_tables"].get("debug_measures", 0) + 1
                fp["record_types"]["debug_measure"] = fp["record_types"].get("debug_measure", 0) + 1
                _bump(fp, "add_num_distribution", "add", d.get("add_num_wave"))
                _bump(fp, "stage_distribution", "stage", d.get("stage"))
                if d.get("freq_raw") is not None:
                    try:
                        band = (int(d["freq_raw"]) // 500) * 500
                        fp["freq_distribution"][str(band)] = fp["freq_distribution"].get(str(band), 0) + 1
                    except Exception:
                        pass
                peak = d.get("peak_pos") if d.get("peak_pos") is not None else d.get("peak_index")
                if peak is not None:
                    try: acc[sid]["peaks"].append(int(peak))
                    except Exception: pass
                if d.get("distance_mm") is not None:
                    try: acc[sid]["distances"].append(float(d["distance_mm"]))
                    except Exception: pass
    except Exception:
        pass

    # fast_range_records
    try:
        cur = conn.execute("SELECT session_id AS sid, distance_mm, peak_pos FROM fast_range_records")
        for r in cur:
            sid = int(r["sid"]) if r["sid"] is not None else None
            if sid not in sid_set:
                continue
            fp = fps[sid]
            fp["row_count"] += 1
            fp["source_tables"]["fast_range_records"] = fp["source_tables"].get("fast_range_records", 0) + 1
            fp["record_types"]["fast_range"] = fp["record_types"].get("fast_range", 0) + 1
            if r["peak_pos"] is not None:
                try: acc[sid]["peaks"].append(int(r["peak_pos"]))
                except Exception: pass
            if r["distance_mm"] is not None:
                try: acc[sid]["distances"].append(float(r["distance_mm"]))
                except Exception: pass
    except Exception:
        pass

    for sid in sids:
        _finalize_fingerprint(fps[sid], acc[sid]["actual_pos"], acc[sid]["peaks"], acc[sid]["distances"])
    return fps


import re as _re_classify_helper

def _re_target_in_note(note: str) -> bool:
    """note 是否含距离描述: '37m', '170米', '1256m', 'NNNm_', '黑靶', 或纯数字距离 '1256'/'1400'/'170'/'570'."""
    if not note:
        return False
    # 带单位 (m / 米 / m_)
    if _re_classify_helper.search(r"(\d+(?:\.\d+)?)\s*(?:m\b|米|m_)", note):
        return True
    # 常见纯数字距离 (单位场景: 米)
    if _re_classify_helper.search(r"\b(170|570|1250|1256|1400|3000)\b", note):
        return True
    return False


def _infer_trial_mode_from_fp(fp: Dict[str, Any]) -> str:
    """按 add_num 分布判 trial_mode.

    判定:
      single_shot - add_num 主导值 == 1 (现场逐条) 或 add_num 分布只有一种且 <= 20
      accum_sweep - add_num 跨度大 (3 种以上, 或最大-最小 > 200) → 滑窗扫描
      accum_mixed - add_num 主导 >= 50 (累加多帧)
      auto        - 兜底
    """
    add = fp.get("add_num_distribution") or {}
    if not add:
        return "auto"
    # 主导
    main_n = None
    main_c = 0
    for k, c in add.items():
        try:
            ki = int(k)
        except Exception:
            continue
        if c > main_c:
            main_c = c
            main_n = ki
    nums = sorted(int(k) for k in add.keys() if str(k).isdigit())
    if not nums:
        return "auto"
    span = nums[-1] - nums[0]
    distinct = len(nums)
    # add_num=1 的数据 = 现场逐条 single_shot
    if main_n == 1:
        return "single_shot"
    # 单一值且 ≤ 20: 视为单段
    if distinct == 1 and (main_n is None or main_n <= 20):
        return "single_shot"
    # 跨度大 (≥3 种且 span ≥ 200): 滑窗扫描
    if distinct >= 3 and span >= 200:
        return "accum_sweep"
    # 主导 ≥ 50: 累加
    if main_n is not None and main_n >= 50:
        return "accum_mixed"
    # 主导 < 50 视为 single_shot
    return "single_shot"


def _re_target_mm_from_note(note: str):
    """从 note 提取距离 → mm. '37m' → 37000, '1256m' → 1256000, '1256' → 1256000."""
    if not note:
        return None
    # 带单位
    m = _re_classify_helper.search(r"(\d+(?:\.\d+)?)\s*(m\b|米|m_)", note)
    if m:
        try:
            return int(float(m.group(1)) * 1000)
        except Exception:
            pass
    # 纯数字常见距离
    m = _re_classify_helper.search(r"\b(170|570|1250|1256|1400|3000)\b", note)
    if m:
        try:
            return int(m.group(1)) * 1000
        except Exception:
            pass
    return None


def _auto_label_from_fingerprint(fp: Dict[str, Any], session_note: str = "") -> Dict[str, Any]:
    """按指纹推断标签. 返回 {category, trial_mode, expected, target_mm, confidence, reason}."""
    label = {
        "category": "unknown",
        "trial_mode": "auto",
        "expected": "mixed",
        "target_mm": None,
        "confidence": 0.0,
        "reason": "",
    }
    if fp["row_count"] == 0:
        label["reason"] = "no rows"
        return label

    note = str(session_note or "").lower()
    record_types = fp["record_types"] or {}
    add_num_dist = fp["add_num_distribution"] or {}
    pk_med = fp.get("peak_idx_median")
    pk_rng = fp.get("peak_idx_range")
    dist_med = fp.get("distance_median")
    actual_unique = fp.get("actual_pos_unique_count") or 0

    # 主导类型
    main_rt = None
    main_count = 0
    for rt, c in record_types.items():
        if c > main_count:
            main_count = c
            main_rt = rt

    # 主导累加次数
    main_add_num = None
    main_add_count = 0
    for an, c in add_num_dist.items():
        if c > main_add_count:
            main_add_count = c
            try:
                main_add_num = int(an)
            except Exception:
                pass

    # === 规则 1: 滑台扫描 (最稳) ===
    if main_rt in ("slipway", "slipway_aaee") and actual_unique >= 5:
        label["category"] = "slipway"
        label["trial_mode"] = "single_shot"
        label["expected"] = "accept"
        label["target_mm"] = None
        label["confidence"] = 0.98
        label["reason"] = f"record_type={main_rt} × {main_count} + actual_pos 不同位置 {actual_unique} 个 → 滑台 sweep"
        return label

    if main_rt == "slipway_aaee":
        label["category"] = "slipway"
        label["trial_mode"] = "single_shot"
        label["expected"] = "accept" if actual_unique > 0 else "mixed"
        label["target_mm"] = None
        label["confidence"] = 0.75 if actual_unique > 0 else 0.45
        label["reason"] = f"record_type=slipway_aaee × {main_count} → 滑台 AAEE 强制阶段"
        return label

    # === 规则 2: forceStage 单段累加测试 ===
    if str(main_rt or "").startswith("forceStage"):
        main_rt_label = str(main_rt or "forceStage")
        # 强信号: note 明确说"对空/无目标" → air
        if "对空" in note or "无目标" in note or "blank" in note:
            label["category"] = "air"
            label["expected"] = "reject"
            label["confidence"] = 0.95
            label["reason"] = f"record_type={main_rt_label} ({main_count} 行, add_num={main_add_num}) + note 含'对空' → 对空单段测试"
        # 强信号: note 含 "靶"/数字m/数字m_/N米 → target (无论 peak 在哪)
        elif "靶" in note or _re_target_in_note(note):
            label["category"] = "target"
            label["expected"] = "accept"
            label["target_mm"] = _re_target_mm_from_note(note) or (int(dist_med) if dist_med else None)
            label["confidence"] = 0.85
            label["reason"] = f"record_type={main_rt_label} + note 含'靶/距离描述' → 单段目标"
        elif pk_med is not None and pk_med < 30:
            label["category"] = "air"
            label["expected"] = "reject"
            label["confidence"] = 0.6  # 降低: 仅 peak<30 不够强
            label["reason"] = f"record_type={main_rt_label} + peak_idx 集中在 {pk_med} (近底噪) → 推测对空 (note无强信号)"
        else:
            label["category"] = "target"
            label["expected"] = "accept"
            label["target_mm"] = int(dist_med) if dist_med else None
            label["confidence"] = 0.7
            label["reason"] = f"record_type={main_rt_label} + peak_idx={pk_med}, dist={dist_med}mm → 单段目标"
        label["trial_mode"] = "single_shot"
        return label

    # === 规则 3: range_snapshot 大累加 ===
    if main_rt == "range_snapshot" and main_add_num and main_add_num >= 1000:
        if "倒扣" in note or "cover" in note:
            label["category"] = "cover"
            label["expected"] = "reject"
            label["confidence"] = 0.95
            label["reason"] = f"range_snapshot add_num={main_add_num} + note 含'倒扣' → cover 累加"
            label["trial_mode"] = "accum_mixed"
            return label
        # ⚠️ note/project_name 含"对空/全测/air/无目标" 是强信号: 即使 peak 落在远端,
        # 数据本身也是"对空场景下 algo 看到了什么", 应归 air (expected=reject).
        if "对空" in note or "无目标" in note or "blank" in note or "no_target" in note:
            label["category"] = "air"
            label["expected"] = "reject"
            label["confidence"] = 0.92
            label["reason"] = f"range_snapshot add_num={main_add_num} + note 含'对空/无目标' → 对空累加"
            label["trial_mode"] = "accum_mixed"
            return label
        # 看 peak 分布
        if pk_med is not None:
            if pk_med < 30 and (not dist_med or dist_med < 5000):
                label["category"] = "air"
                label["expected"] = "reject"
                label["confidence"] = 0.85
                label["reason"] = f"range_snapshot add_num={main_add_num} + peak_idx_median={pk_med} (近底噪) + dist={dist_med}mm → 对空累加"
                label["trial_mode"] = "accum_mixed"
                return label
            if pk_med >= 200:
                label["category"] = "target"
                label["expected"] = "accept"
                label["target_mm"] = int(dist_med) if dist_med else None
                label["confidence"] = 0.85
                label["reason"] = f"range_snapshot add_num={main_add_num} + peak_idx_median={pk_med} (远端) + dist={dist_med}mm → 远距目标累加"
                label["trial_mode"] = "accum_mixed"
                return label
            # peak 范围跨度大 (近+远都有)
            if pk_rng and (pk_rng[1] - pk_rng[0]) > 500:
                label["category"] = "mixed"
                label["expected"] = "mixed"
                label["confidence"] = 0.6
                label["reason"] = f"range_snapshot peak 跨度大 [{pk_rng[0]}, {pk_rng[1]}] → 混合场景"
                label["trial_mode"] = "accum_mixed"
                return label

    # === 规则 4: range_snapshot 中等累加 (200-700) ===
    if main_rt == "range_snapshot" and main_add_num and 200 <= main_add_num < 1000:
        if "倒扣" in note or "cover" in note:
            label["category"] = "cover"
            label["expected"] = "reject"
            label["confidence"] = 0.9
            label["reason"] = f"range_snapshot add_num={main_add_num} + note 含'倒扣' → cover"
            label["trial_mode"] = "single_shot"
            return label
        if "对空" in note or "无目标" in note or "blank" in note:
            label["category"] = "air"
            label["expected"] = "reject"
            label["confidence"] = 0.85
            label["reason"] = f"range_snapshot add_num={main_add_num} + note 含'对空/无目标' → 对空"
            label["trial_mode"] = "accum_mixed"
            return label

    # === 规则 5: note 关键词兜底 ===
    if "slipway" in note or "滑台" in note:
        label["category"] = "slipway"
        label["trial_mode"] = "single_shot"
        label["expected"] = "accept"
        label["confidence"] = 0.6
        label["reason"] = f"note 含 'slipway' (兜底)"
        return label
    # 对空 / 无目标: 优先看具体词, "全测" 不一定是对空, 不能单独判
    if "对空" in note or "无目标" in note or "blank" in note or "no_target" in note or "notarget" in note:
        label["category"] = "air"
        label["expected"] = "reject"
        label["trial_mode"] = "single_shot"
        label["confidence"] = 0.6
        label["reason"] = f"note 含 '对空/无目标' (兜底)"
        return label
    if "倒扣" in note or "cover" in note:
        label["category"] = "cover"
        label["expected"] = "reject"
        label["trial_mode"] = "single_shot"
        label["confidence"] = 0.6
        label["reason"] = f"note 含 '倒扣' (兜底)"
        return label
    # 黑靶 / N米靶 / Nm 距离 → target (note 里有距离描述就是有目标)
    import re as _re_target
    target_dist_match = _re_target.search(r"(\d+(?:\.\d+)?)\s*(?:m\b|米|m_|mm)", note)
    if "靶" in note or "target" in note.lower() or target_dist_match:
        label["category"] = "target"
        label["expected"] = "accept"
        label["trial_mode"] = "single_shot"
        if target_dist_match:
            try:
                v = float(target_dist_match.group(1))
                # 含 mm 的按 mm, 否则按 m → mm
                unit = target_dist_match.group(0).lower()
                label["target_mm"] = int(v) if "mm" in unit else int(v * 1000)
            except Exception:
                pass
        label["confidence"] = 0.65
        label["reason"] = f"note 含 '靶/target/距离描述' (兜底)"
        return label

    # 兜底
    label["reason"] = f"未匹配规则 (main_rt={main_rt}, add_num={main_add_num}, peak={pk_med}, dist={dist_med})"
    return label


def session_classify(session_id: int) -> Dict[str, Any]:
    """对单个 session 做指纹扫描 + 智能分类 + 用户标签合并."""
    _ensure_schema()
    sid = int(session_id)
    with _LOCK:
        with _connect() as conn:
            _ensure_user_label_table(conn)
            sess_row = conn.execute("SELECT * FROM debug_sessions WHERE id = ?", (sid,)).fetchone()
            if not sess_row:
                return {"success": False, "error": f"session not found: {sid}"}
            note = sess_row["note"] or ""
            project_name = sess_row["project_name"] or ""
            fp = _session_fingerprint(conn, sid)
            user_label_row = conn.execute(
                "SELECT * FROM session_user_labels WHERE session_id = ?", (sid,)
            ).fetchone()
    auto = _auto_label_from_fingerprint(fp, session_note=f"{project_name} {note}")
    # 统一按 add_num 分布推 trial_mode (slipway 不动)
    if (auto.get("category") or "") != "slipway":
        auto["trial_mode"] = _infer_trial_mode_from_fp(fp) or auto.get("trial_mode") or "auto"
    user = dict(user_label_row) if user_label_row else None
    # 合并: 用户标签字段非空时覆盖自动标签
    final = dict(auto)
    final["from_user"] = bool(user)
    if user:
        for k in ("category", "trial_mode", "expected", "target_mm", "note"):
            v = user.get(k)
            if v is not None and v != "":
                final[k] = v
        # must_pass / blind_zone_mm 直接透出 (不属于自动分类范围)
        try:
            final["must_pass"] = int(user.get("must_pass") or 0)
        except Exception:
            final["must_pass"] = 0
        try:
            final["blind_zone_mm"] = int(user.get("blind_zone_mm") or 0)
        except Exception:
            final["blind_zone_mm"] = 0
    else:
        final["must_pass"] = 0
        final["blind_zone_mm"] = 0
    return {
        "success": True,
        "session_id": sid,
        "fingerprint": fp,
        "auto_label": auto,
        "user_label": user,
        "final_label": final,
    }


def session_classify_all(limit: int = 200) -> Dict[str, Any]:
    """批量分类: 给最近 N 个 session 都跑一遍 (UI 列表渲染用).

    性能: 旧版对每个 session 跑 _session_fingerprint (3 张子表查询) + 1 次 label 查询
    (N+1, N=200 时 ~239ms). 新版用 _session_fingerprint_batch 一次性算所有指纹,
    label 也一次性全取, 内存里合并.
    """
    _ensure_schema()
    with _LOCK:
        with _connect() as conn:
            _ensure_user_label_table(conn)
            sess_rows = conn.execute(
                "SELECT id, project_name, note FROM debug_sessions ORDER BY started_at DESC LIMIT ?",
                (int(limit),)
            ).fetchall()
            sids = [int(s["id"]) for s in sess_rows]
            fps = _session_fingerprint_batch(conn, sids)
            # 一次性取所有用户标签
            labels: Dict[int, Dict[str, Any]] = {}
            try:
                for lr in conn.execute("SELECT * FROM session_user_labels"):
                    labels[int(lr["session_id"])] = dict(lr)
            except Exception:
                pass
    results = []
    for s in sess_rows:
        sid = int(s["id"])
        note = s["note"] or ""
        project_name = s["project_name"] or ""
        fp = fps.get(sid) or _empty_fingerprint()
        auto = _auto_label_from_fingerprint(fp, session_note=f"{project_name} {note}")
        if (auto.get("category") or "") != "slipway":
            auto["trial_mode"] = _infer_trial_mode_from_fp(fp) or auto.get("trial_mode") or "auto"
        user = labels.get(sid)
        final = dict(auto)
        final["from_user"] = bool(user)
        if user:
            for k in ("category", "trial_mode", "expected", "target_mm", "note"):
                v = user.get(k)
                if v is not None and v != "":
                    final[k] = v
            try:
                final["must_pass"] = int(user.get("must_pass") or 0)
            except Exception:
                final["must_pass"] = 0
            try:
                final["blind_zone_mm"] = int(user.get("blind_zone_mm") or 0)
            except Exception:
                final["blind_zone_mm"] = 0
        else:
            final["must_pass"] = 0
            final["blind_zone_mm"] = 0
        results.append({
            "session_id": sid,
            "fingerprint": fp,
            "auto_label": auto,
            "user_label": user,
            "final_label": final,
        })
    return {"success": True, "items": results}


# ---------------------------------------------------------------------------
# 异常自动分类 (上位机本地启发式, 后续 reject_code 来自固件后会替换)
# ---------------------------------------------------------------------------

def _classify_anomaly(point: Dict[str, Any]) -> str:
    """临时启发式分类. 固件 reject_code 落地后, 优先用 reject_code 映射."""
    if not point.get("success"):
        return "fail"
    rc = point.get("reject_code")
    if rc is not None:
        # 固件版枚举映射 (见 docs/I2_DEBUG_DB.md 第 5 节)
        return {
            0x00: "ok",
            0x01: "early_stop",
            0x02: "drift",
            0x03: "seg_limit",
            0x04: "noise_only",
            0x05: "out_of_range",
            0x06: "uncal_zero",
            0x07: "saturate",
        }.get(rc, f"unknown_{rc:02x}")
    # 老固件: 启发式
    amp = point.get("amplitude") or 0
    base = point.get("baseline") or 0
    cal_raw = point.get("cal_dist_raw") or 0
    stage = point.get("stage") or 0
    if base > 3500:                       return "saturate"
    if cal_raw == 0 and amp < 30:         return "no_target"
    if cal_raw == 0 and stage >= 3:       return "drift"
    if cal_raw > 0 and amp < 50:          return "weak"
    if cal_raw > 0:                       return "normal"
    return "sparse"


# ---------------------------------------------------------------------------
# 测距落库
# ---------------------------------------------------------------------------

_MEASURE_COLUMNS = [
    "session_id", "ts", "success", "error_msg",
    "cal_dist_raw", "uncal_dist_raw", "pulse_width", "stage", "front_x10",
    "front_dist_raw", "front_distance_mm", "peak_x10", "peak_dist_raw", "peak_distance_mm",
    "wave_count",
    "distance_mm", "uncal_dist_mm", "amplitude", "peak_index", "baseline", "quality_x1000",
    "raw_hex", "wave_b64", "time_ms",
    "reject_code", "seg_count", "drift", "noise_max", "peak_val", "apd_vol", "ld_vol", "mcu_temp",
    "anomaly_code", "user_tag", "note",
    "source_tab", "record_type", "function_name",
    "device_model", "mcu_uid", "firmware_fingerprint", "app_crc",
    "target_mm", "actual_pos_mm", "reflectance", "segment_idx",
    "sample", "sample_count", "error_mm",
]


def _first_non_empty(*values):
    for val in values:
        if val is not None and val != "":
            return val
    return None


def _safe_session_part(value, fallback: str = "NA") -> str:
    text = str(value if value is not None else "").strip()
    if not text or text == "--":
        text = fallback
    out = []
    for ch in text:
        if ch.isalnum() or ch in ("_", "-", "."):
            out.append(ch)
        else:
            out.append("_")
    cleaned = "".join(out).strip("_")
    return cleaned or fallback


def _format_session_distance(value) -> str:
    n = _to_float_or_none(value)
    if n is None:
        return "unknown"
    if abs(n) >= 1000:
        meters = n / 1000.0
        if abs(meters - round(meters)) < 0.0005:
            return f"{int(round(meters))}m"
        return f"{meters:.3f}".rstrip("0").rstrip(".") + "m"
    if abs(n - round(n)) < 0.0005:
        return f"{int(round(n))}mm"
    return f"{n:.1f}".rstrip("0").rstrip(".") + "mm"


def _auto_session_project(data: Dict[str, Any], default_tab: str = "fast_range") -> str:
    tab = _first_non_empty(data.get("source_tab"), data.get("func_tab"), data.get("record_type"),
                           data.get("function_name"), default_tab)
    model = _first_non_empty(data.get("device_model"), data.get("model_name"), data.get("model"), "unknown_model")
    uid = _first_non_empty(data.get("mcu_uid"), data.get("device_id"), data.get("uid"), "NOID")
    crc = _first_non_empty(data.get("app_crc"), data.get("firmware_fingerprint"), data.get("crc"), "NOCRC")
    dist = _first_non_empty(data.get("actual_pos_mm"), data.get("target_mm"), data.get("distance_mm"),
                            data.get("distance"), data.get("cal_dist_mm"))
    return "_".join([
        _safe_session_part(model, "unknown_model"),
        _safe_session_part(uid, "NOID"),
        _safe_session_part(crc, "NOCRC"),
        _safe_session_part(tab, default_tab),
        _safe_session_part(_format_session_distance(dist), "unknown"),
    ])


def _is_auto_session(row) -> bool:
    if row is None:
        return False
    project = str(row["project_name"] or "").strip()
    note = str(row["note"] or "").strip()
    if project in ("default", "auto"):
        return True
    return note.startswith("auto-created")


def _is_manual_debug_session(row) -> bool:
    if row is None:
        return False
    note = str(row["note"] or "").strip()
    return "manual-debug-record" in note


def _resolve_record_session_id(data: Dict[str, Any],
                               explicit_session_id: Optional[int] = None,
                               default_tab: str = "fast_range") -> int:
    sid = explicit_session_id or data.get("session_id") or data.get("debug_session_id")
    try:
        sid = int(sid) if sid is not None and sid != "" else None
    except Exception:
        sid = None
    if sid is not None:
        return sid

    auto_enabled = bool(data.get("_allow_auto_session") or data.get("allow_auto_session"))
    source = str(_first_non_empty(data.get("source_tab"), data.get("record_type"), default_tab) or "")
    is_slipway = source == "slipway" or str(data.get("debug_source") or "") == "slipway"
    if not auto_enabled and not is_slipway:
        with _connect() as conn:
            row = conn.execute(
                "SELECT id, note FROM debug_sessions WHERE ended_at IS NULL "
                "ORDER BY started_at DESC, id DESC LIMIT 1"
            ).fetchone()
        if _is_manual_debug_session(row):
            return int(row["id"])
        raise RuntimeError("no active manual debug session")

    auto_project = str(data.get("project_name") or "").strip() or _auto_session_project(data, default_tab)
    global _ACTIVE_SESSION_ID
    if _ACTIVE_SESSION_ID is not None:
        with _connect() as conn:
            row = conn.execute(
                "SELECT id, project_name, note FROM debug_sessions WHERE id = ? AND ended_at IS NULL",
                (int(_ACTIVE_SESSION_ID),)
            ).fetchone()
        if row is not None and not is_slipway and _is_manual_debug_session(row):
            return int(_ACTIVE_SESSION_ID)
        if row is not None and str(row["project_name"] or "") == auto_project:
            return int(_ACTIVE_SESSION_ID)

    note = f"auto-created by {data.get('source_tab') or data.get('record_type') or default_tab}"
    r = session_start(auto_project, note=note)
    return int(r["session_id"])


def _to_float_or_none(value):
    try:
        if value is None or value == "":
            return None
        return float(value)
    except Exception:
        return None


def _csv_list(v):
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()]
    if isinstance(v, str):
        return [x.strip() for x in v.split(",") if x.strip()]
    return []


def _int_list(v):
    if v is None:
        return []
    if isinstance(v, (list, tuple, set)):
        raw = list(v)
    elif isinstance(v, str):
        text = v.replace("，", ",").replace(";", ",").replace("；", ",").replace("|", ",")
        raw = []
        for part in text.split(","):
            raw.extend(part.split())
    else:
        raw = [v]
    out = []
    for item in raw:
        try:
            n = int(str(item).strip())
        except Exception:
            continue
        if n > 0 and n not in out:
            out.append(n)
    return out


def _clean_group_value(value):
    text = str(value if value is not None else "").strip()
    if not text:
        return None
    if text.lower() in {"--", "none", "null", "unknown", "unknown_model", "noid"}:
        return None
    return text


def _device_filter_condition(alias: str, key: str, value: Any):
    text = str(value if value is not None else "").strip()
    if not text:
        return None, []
    col = f"{alias}.{key}" if alias else key
    if text.lower() in {"未分类", "__unclassified__", "__blank__", "--"}:
        return (
            f"({col} IS NULL OR TRIM({col}) = '' OR TRIM({col}) = '--' "
            f"OR LOWER(TRIM({col})) IN ('unknown', 'unknown_model', 'noid'))"
        ), []
    return f"{col} LIKE ?", [f"%{text}%"]


def _normalize_record(data: Dict[str, Any],
                      default_source: Optional[str] = None,
                      default_record_type: Optional[str] = None,
                      function_name: Optional[str] = None) -> Dict[str, Any]:
    row = dict(data or {})
    if default_source:
        row.setdefault("source_tab", default_source)
        row.setdefault("func_tab", default_source)
    if default_record_type:
        row.setdefault("record_type", default_record_type)
    if function_name:
        row.setdefault("function_name", function_name)
    row.setdefault("function_name", row.get("function") or row.get("measure_type"))
    row.setdefault("source_tab", row.get("func_tab"))
    row.setdefault("func_tab", row.get("source_tab"))

    row["distance_mm"] = _first_non_empty(row.get("distance_mm"), row.get("distance"), row.get("cal_dist_mm"), row.get("range_mm"))
    row["uncal_dist_mm"] = _first_non_empty(row.get("uncal_dist_mm"), row.get("uncal_distance_mm"), row.get("uncal_dist_raw"))
    row["uncal_distance_mm"] = _first_non_empty(row.get("uncal_distance_mm"), row.get("uncal_dist_mm"))
    row["target_mm"] = _first_non_empty(row.get("target_mm"), row.get("target"), row.get("target_pos"))
    row["actual_pos_mm"] = _first_non_empty(row.get("actual_pos_mm"), row.get("actual"), row.get("actual_pos"))
    row["sample_count"] = _first_non_empty(row.get("sample_count"), row.get("samples"), row.get("repeats"))
    row["firmware_fingerprint"] = _first_non_empty(row.get("firmware_fingerprint"), row.get("app_crc"), row.get("crc"))
    row["app_crc"] = _first_non_empty(row.get("app_crc"), row.get("firmware_fingerprint"), row.get("crc"))
    row["error_msg"] = _first_non_empty(row.get("error_msg"), row.get("error"), row.get("message"))
    row["firmware_measure_ms"] = _first_non_empty(row.get("firmware_measure_ms"), row.get("fw_time_ms"))
    row["host_roundtrip_ms"] = _first_non_empty(row.get("host_roundtrip_ms"), row.get("time_ms"))
    row["mcu_temp_x10"] = _first_non_empty(row.get("mcu_temp_x10"), row.get("mcu_temp"))
    row["apd_vol"] = _first_non_empty(row.get("apd_vol"), row.get("apd_voltage"))
    row["ld_vol"] = _first_non_empty(row.get("ld_vol"), row.get("ld_voltage"), row.get("ld_v"), row.get("tx_vol"), row.get("tx_voltage"), row.get("tx_v"))

    dist = _to_float_or_none(row.get("distance_mm"))
    actual = _to_float_or_none(row.get("actual_pos_mm"))
    if dist is not None and actual is not None:
        row["error_mm"] = dist - actual
    elif row.get("error_mm") is None:
        row["error_mm"] = _first_non_empty(row.get("error"), row.get("err_mm"))
    return row


def _insert_dict(conn, table: str, columns: List[str], row: Dict[str, Any]):
    cols = ",".join(columns)
    placeholders = ",".join(["?"] * len(columns))
    values = [row.get(c) for c in columns]
    return conn.execute(f"INSERT INTO {table}({cols}) VALUES ({placeholders})", values)


def log_measure(result: Dict[str, Any],
                session_id: Optional[int] = None,
                auto_session_project: str = "auto") -> Dict[str, Any]:
    """落库一条 measure result. 没手动会话时按设备 + Tab + 距离自动建会话.

    Args:
        result: weiying_i2_wave_measure_once 返回的 dict (或同样字段的 dict).
        session_id: 显式指定; 不传就用当前活跃会话; 都没就 auto 建.
        auto_session_project: 兼容旧调用; 仅在记录里缺少 Tab 信息时作为兜底类型.

    Returns:
        {success, id, session_id, anomaly_code}
    """
    _ensure_schema()
    if not isinstance(result, dict):
        return {"success": False, "error": "result must be dict"}
    result = _normalize_record(result)

    global _ACTIVE_SESSION_ID
    with _LOCK:
        sid = _resolve_record_session_id(
            result,
            explicit_session_id=session_id,
            default_tab=str(result.get("source_tab") or result.get("record_type") or auto_session_project or "measure"),
        )

        anomaly = _classify_anomaly(result)
        ts = float(result.get("ts") or time.time())

        # 把 result 映射到列, 缺啥填 None
        row = {col: result.get(col) for col in _MEASURE_COLUMNS}
        row["session_id"] = sid
        row["ts"] = ts
        row["success"] = 1 if result.get("success") else 0
        row["error_msg"] = result.get("error") or result.get("error_msg")
        row["anomaly_code"] = anomaly

        cols = ",".join(_MEASURE_COLUMNS)
        placeholders = ",".join(["?"] * len(_MEASURE_COLUMNS))
        values = [row[c] for c in _MEASURE_COLUMNS]
        with _connect() as conn:
            cur = conn.execute(
                f"INSERT INTO debug_measures({cols}) VALUES ({placeholders})", values
            )
            mid = cur.lastrowid
    return {"success": True, "id": mid, "session_id": sid, "anomaly_code": anomaly}


# ---------------------------------------------------------------------------
# 查询 + 过滤
# ---------------------------------------------------------------------------

def query_measures(filters: Optional[Dict[str, Any]] = None,
                   limit: int = 500, offset: int = 0,
                   order: str = "id_desc",
                   include_wave: bool = False) -> Dict[str, Any]:
    """按过滤条件查询.

    filters 支持字段 (全部可选):
      session_id      INT
      range           today | 1h | 10m | all       (作用于 ts)
      ts_min, ts_max  REAL (unix)
      id_min, id_max  INT
      anomaly         CSV 字符串 / list, 如 'normal,weak'
      stage           CSV 字符串 / list, 如 '1,2'
      dist_min, dist_max  REAL
      amp_min, amp_max    INT
      note_keyword    TEXT (LIKE %kw%)
      success_only    bool
    """
    _ensure_schema()
    filters = dict(filters or {})
    where: List[str] = []
    params: List[Any] = []

    if filters.get("session_id") is not None:
        where.append("dm.session_id = ?")
        params.append(int(filters["session_id"]))
    else:
        session_ids = _int_list(filters.get("session_ids") or filters.get("sessionIds"))
        if session_ids:
            where.append("dm.session_id IN (" + ",".join(["?"] * len(session_ids)) + ")")
            params.extend(session_ids)

    rng = (filters.get("range") or "").strip()
    now = time.time()
    if rng == "today":
        import datetime as _dt
        midnight = _dt.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        where.append("dm.ts >= ?"); params.append(midnight)
    elif rng == "1h":
        where.append("dm.ts >= ?"); params.append(now - 3600)
    elif rng == "10m":
        where.append("dm.ts >= ?"); params.append(now - 600)

    if filters.get("ts_min") is not None:
        where.append("dm.ts >= ?"); params.append(float(filters["ts_min"]))
    if filters.get("ts_max") is not None:
        where.append("dm.ts <= ?"); params.append(float(filters["ts_max"]))
    if filters.get("id_min") is not None:
        where.append("dm.id >= ?"); params.append(int(filters["id_min"]))
    if filters.get("id_max") is not None:
        where.append("dm.id <= ?"); params.append(int(filters["id_max"]))

    def _csv_list(v):
        if isinstance(v, (list, tuple)):
            return [str(x).strip() for x in v if str(x).strip()]
        if isinstance(v, str):
            return [x.strip() for x in v.split(",") if x.strip()]
        return []

    al = _csv_list(filters.get("anomaly"))
    if al:
        where.append("dm.anomaly_code IN (" + ",".join(["?"] * len(al)) + ")")
        params.extend(al)
    sl = _csv_list(filters.get("stage"))
    if sl:
        where.append("dm.stage IN (" + ",".join(["?"] * len(sl)) + ")")
        params.extend([int(x) for x in sl])

    if filters.get("dist_min") is not None:
        where.append("dm.distance_mm >= ?"); params.append(float(filters["dist_min"]))
    if filters.get("dist_max") is not None:
        where.append("dm.distance_mm <= ?"); params.append(float(filters["dist_max"]))
    if filters.get("amp_min") is not None:
        where.append("dm.amplitude >= ?"); params.append(int(filters["amp_min"]))
    if filters.get("amp_max") is not None:
        where.append("dm.amplitude <= ?"); params.append(int(filters["amp_max"]))

    cond, vals = _device_filter_condition("dm", "device_model", filters.get("device_model"))
    if cond:
        where.append(cond); params.extend(vals)
    cond, vals = _device_filter_condition("dm", "mcu_uid", filters.get("mcu_uid"))
    if cond:
        where.append(cond); params.extend(vals)

    for key in ("source_tab", "record_type"):
        vals = _csv_list(filters.get(key))
        if vals:
            where.append(f"dm.{key} IN (" + ",".join(["?"] * len(vals)) + ")")
            params.extend(vals)

    kw = (filters.get("note_keyword") or "").strip()
    if kw:
        where.append("(dm.note LIKE ? OR dm.user_tag LIKE ? OR ds.project_name LIKE ? OR dm.device_model LIKE ? OR dm.mcu_uid LIKE ?)")
        kw_like = f"%{kw}%"
        params.extend([kw_like, kw_like, kw_like, kw_like, kw_like])

    if filters.get("success_only"):
        where.append("dm.success = 1")

    where_clause = " WHERE " + " AND ".join(where) if where else ""
    order_map = {
        "id_desc": "dm.id DESC", "id_asc": "dm.id ASC",
        "ts_desc": "dm.ts DESC", "ts_asc": "dm.ts ASC",
    }
    order_clause = order_map.get(order, "id DESC")

    # 不要默认把 wave_b64 拉出, 它很大
    if include_wave:
        select_cols = "dm.*, ds.project_name AS project_name"
    else:
        select_cols = ",".join([f"dm.{c}" for c in (["id"] + _MEASURE_COLUMNS) if c != "wave_b64"]) + ", ds.project_name AS project_name"

    from_clause = " FROM debug_measures dm LEFT JOIN debug_sessions ds ON ds.id = dm.session_id"
    sql_count = f"SELECT COUNT(*) AS n{from_clause}{where_clause}"
    sql_stats = (
        f"SELECT dm.anomaly_code, COUNT(*) AS n{from_clause}{where_clause} "
        f"GROUP BY dm.anomaly_code"
    )
    sql_rows = (
        f"SELECT {select_cols}{from_clause}{where_clause} "
        f"ORDER BY {order_clause} LIMIT ? OFFSET ?"
    )

    with _LOCK:
        with _connect() as conn:
            total = conn.execute(sql_count, params).fetchone()["n"]
            stats_rows = conn.execute(sql_stats, params).fetchall()
            rows = conn.execute(sql_rows, params + [int(limit), int(offset)]).fetchall()

    stats = {r["anomaly_code"]: r["n"] for r in stats_rows}
    return {
        "success": True,
        "total": total,
        "stats": stats,
        "limit": int(limit),
        "offset": int(offset),
        "items": [dict(r) for r in rows],
    }


def get_measure(mid: int, include_wave: bool = True) -> Dict[str, Any]:
    _ensure_schema()
    cols = "dm.*, ds.project_name AS project_name" if include_wave else ",".join([f"dm.{c}" for c in (["id"] + _MEASURE_COLUMNS) if c != "wave_b64"]) + ", ds.project_name AS project_name"
    with _LOCK:
        with _connect() as conn:
            row = conn.execute(
                f"SELECT {cols} FROM debug_measures dm LEFT JOIN debug_sessions ds ON ds.id = dm.session_id WHERE dm.id = ?",
                (int(mid),)
            ).fetchone()
    if row is None:
        return {"success": False, "error": "not found"}
    return {"success": True, "item": dict(row)}


def update_measure(mid: int, fields: Dict[str, Any]) -> Dict[str, Any]:
    """改备注 / tag / anomaly_code (其他字段不开放修改)."""
    _ensure_schema()
    allowed = {"note", "user_tag", "anomaly_code"}
    sets = []
    params: List[Any] = []
    for k, v in (fields or {}).items():
        if k in allowed:
            sets.append(f"{k} = ?"); params.append(v)
    if not sets:
        return {"success": False, "error": "no allowed fields"}
    params.append(int(mid))
    with _LOCK:
        with _connect() as conn:
            conn.execute(
                f"UPDATE debug_measures SET {','.join(sets)} WHERE id = ?", params
            )
    return {"success": True}


def delete_measure(mid: int) -> Dict[str, Any]:
    _ensure_schema()
    with _LOCK:
        with _connect() as conn:
            conn.execute("DELETE FROM debug_measures WHERE id = ?", (int(mid),))
    return {"success": True}


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------

_WAVE_EXPORT_POINT_COUNT = 160

_EXPORT_BASIC_COLS = [
    "id", "session_id", "project_name", "ts", "success", "error_msg",
    "source_tab", "record_type", "function_name",
    "device_model", "mcu_uid", "firmware_fingerprint", "app_crc",
    "reflectance", "target_mm", "actual_pos_mm", "error_mm", "segment_idx", "sample", "sample_count",
    "cal_dist_raw", "uncal_dist_raw", "pulse_width", "stage", "front_x10",
    "front_dist_raw", "front_distance_mm", "peak_x10", "peak_dist_raw", "peak_distance_mm",
    "distance_mm", "uncal_dist_mm", "amplitude", "peak_index", "baseline",
    "quality_x1000", "wave_count", "wave_b64", "wave_u16",
    *[f"wave_{i:04d}" for i in range(_WAVE_EXPORT_POINT_COUNT)],
    "raw_hex", "time_ms",
    "reject_code", "seg_count", "drift", "noise_max", "peak_val", "apd_vol", "ld_vol", "mcu_temp",
    "anomaly_code", "user_tag", "note",
]


def export_measures(filters: Optional[Dict[str, Any]] = None,
                    fmt: str = "csv",
                    filename: Optional[str] = None) -> Dict[str, Any]:
    """导出 measures 到 data/exports/i2_debug/.

    fmt = csv (含 wave_b64/raw_hex) / jsonl (含 wave) / zip (jsonl + meta.json).
    返回 {success, path, count, size_bytes}.
    """
    _ensure_schema()
    fmt = (fmt or "csv").lower()
    if fmt == "cvs":
        fmt = "csv"
    if fmt not in ("csv", "jsonl", "zip"):
        return {"success": False, "error": f"unknown format: {fmt}"}

    # 查全部 (不分页), CSV 也保留 wave_b64/raw_hex 便于离线复盘.
    q = query_measures(filters, limit=10_000_000, offset=0,
                       order="id_asc", include_wave=True)
    items = q.get("items", [])
    if not items:
        return {"success": False, "error": "no rows match filter"}

    ts_tag = time.strftime("%Y%m%d_%H%M%S")
    if not filename:
        filename = f"i2_debug_{ts_tag}.{fmt}"
    out_path = _EXPORT_DIR / filename
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if fmt == "csv":
        with out_path.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=_EXPORT_BASIC_COLS, extrasaction="ignore")
            w.writeheader()
            for it in items:
                row = {k: it.get(k) for k in _EXPORT_BASIC_COLS}
                _fill_wave_export_columns(row, it)
                w.writerow(row)

    elif fmt == "jsonl":
        with out_path.open("w", encoding="utf-8") as f:
            for it in items:
                f.write(json.dumps(it, ensure_ascii=False, default=_json_default))
                f.write("\n")

    elif fmt == "zip":
        meta = {
            "export_time": time.time(),
            "filter": filters or {},
            "count": len(items),
            "schema": "i2_debug v1",
        }
        with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
            buf = io.StringIO()
            for it in items:
                buf.write(json.dumps(it, ensure_ascii=False, default=_json_default))
                buf.write("\n")
            zf.writestr("measures.jsonl", buf.getvalue())

    size_b = out_path.stat().st_size
    return {
        "success": True,
        "path": str(out_path),
        "count": len(items),
        "size_bytes": size_b,
        "format": fmt,
    }


def export_session(session_id: int, filename: Optional[str] = None) -> Dict[str, Any]:
    """把单个会话和完整波形记录导出成可导入 ZIP."""
    _ensure_schema()
    sid = int(session_id)
    with _LOCK:
        with _connect() as conn:
            session = conn.execute(
                "SELECT * FROM debug_sessions WHERE id = ?", (sid,)
            ).fetchone()
    if session is None:
        return {"success": False, "error": f"session not found: {sid}"}

    q = query_measures({"session_id": sid}, limit=10_000_000, offset=0,
                       order="id_asc", include_wave=True)
    if not q.get("success"):
        return q
    items = q.get("items", [])
    fast_items = query_fast_range({"session_id": sid}, limit=100_000, offset=0).get("items", [])
    snap_items = query_range_snapshots({"session_id": sid}, limit=100_000, offset=0, include_wave=True).get("items", [])
    info_items = query_device_info({"session_id": sid}, limit=100_000, offset=0).get("items", [])
    total_count = len(items) + len(fast_items) + len(snap_items) + len(info_items)

    ts_tag = time.strftime("%Y%m%d_%H%M%S")
    safe_project = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in (session["project_name"] or "session"))
    if not filename:
        filename = f"i2_session_{sid}_{safe_project}_{ts_tag}.zip"
    if not filename.lower().endswith(".zip"):
        filename += ".zip"
    out_path = _EXPORT_DIR / filename
    out_path.parent.mkdir(parents=True, exist_ok=True)

    meta = {
        "schema": "i2_debug_session_export_v1",
        "export_time": time.time(),
        "source_db": str(_DB_PATH),
        "session_id": sid,
        "count": total_count,
        "debug_measure_count": len(items),
        "fast_range_count": len(fast_items),
        "range_snapshot_count": len(snap_items),
        "device_info_count": len(info_items),
    }
    session_obj = dict(session)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=2, default=_json_default))
        zf.writestr("session.json", json.dumps(session_obj, ensure_ascii=False, indent=2, default=_json_default))
        buf = io.StringIO()
        for it in items:
            buf.write(json.dumps(it, ensure_ascii=False, default=_json_default))
            buf.write("\n")
        zf.writestr("measures.jsonl", buf.getvalue())
        for name, rows in [
            ("fast_range.jsonl", fast_items),
            ("range_snapshots.jsonl", snap_items),
            ("device_info.jsonl", info_items),
        ]:
            buf = io.StringIO()
            for it in rows:
                buf.write(json.dumps(it, ensure_ascii=False, default=_json_default))
                buf.write("\n")
            zf.writestr(name, buf.getvalue())

    return {
        "success": True,
        "path": str(out_path),
        "session_id": sid,
        "count": total_count,
        "size_bytes": out_path.stat().st_size,
        "format": "zip",
    }


def export_sessions(session_ids: List[int], filename: Optional[str] = None) -> Dict[str, Any]:
    """把多个会话导出成一个可导入 ZIP 包."""
    _ensure_schema()
    ids = []
    for x in session_ids or []:
        try:
            sid = int(x)
            if sid > 0 and sid not in ids:
                ids.append(sid)
        except Exception:
            pass
    if not ids:
        return {"success": False, "error": "no session ids"}

    sessions = []
    total = 0
    with _LOCK:
        with _connect() as conn:
            for sid in ids:
                row = conn.execute("SELECT * FROM debug_sessions WHERE id = ?", (sid,)).fetchone()
                if row is not None:
                    sessions.append(dict(row))
    if not sessions:
        return {"success": False, "error": "sessions not found"}

    ts_tag = time.strftime("%Y%m%d_%H%M%S")
    if not filename:
        filename = f"i2_sessions_{len(sessions)}_{ts_tag}.zip"
    if not filename.lower().endswith(".zip"):
        filename += ".zip"
    out_path = _EXPORT_DIR / filename
    out_path.parent.mkdir(parents=True, exist_ok=True)

    meta = {
        "schema": "i2_debug_sessions_export_v1",
        "export_time": time.time(),
        "source_db": str(_DB_PATH),
        "session_ids": [int(s["id"]) for s in sessions],
        "session_count": len(sessions),
    }
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=2, default=_json_default))
        for session in sessions:
            sid = int(session["id"])
            q = query_measures({"session_id": sid}, limit=10_000_000, offset=0,
                               order="id_asc", include_wave=True)
            items = q.get("items", []) if q.get("success") else []
            fast_items = query_fast_range({"session_id": sid}, limit=100_000, offset=0).get("items", [])
            snap_items = query_range_snapshots({"session_id": sid}, limit=100_000, offset=0, include_wave=True).get("items", [])
            info_items = query_device_info({"session_id": sid}, limit=100_000, offset=0).get("items", [])
            total += len(items) + len(fast_items) + len(snap_items) + len(info_items)
            base = f"sessions/{sid}"
            zf.writestr(f"{base}/session.json", json.dumps(session, ensure_ascii=False, indent=2, default=_json_default))
            buf = io.StringIO()
            for it in items:
                buf.write(json.dumps(it, ensure_ascii=False, default=_json_default))
                buf.write("\n")
            zf.writestr(f"{base}/measures.jsonl", buf.getvalue())
            for name, rows in [
                ("fast_range.jsonl", fast_items),
                ("range_snapshots.jsonl", snap_items),
                ("device_info.jsonl", info_items),
            ]:
                buf = io.StringIO()
                for it in rows:
                    buf.write(json.dumps(it, ensure_ascii=False, default=_json_default))
                    buf.write("\n")
                zf.writestr(f"{base}/{name}", buf.getvalue())

    return {
        "success": True,
        "path": str(out_path),
        "session_count": len(sessions),
        "session_ids": [int(s["id"]) for s in sessions],
        "count": total,
        "size_bytes": out_path.stat().st_size,
        "format": "zip",
    }


def _insert_imported_session(conn, session: Dict[str, Any], measures: List[Dict[str, Any]],
                             project_name: Optional[str], src_name: str) -> Dict[str, Any]:
    orig_sid = session.get("id")
    pname = (project_name or session.get("project_name") or "import").strip() or "import"
    note_parts = [
        f"imported from session {orig_sid}",
        f"file={src_name}",
    ]
    if session.get("note"):
        note_parts.append(f"note={session.get('note')}")
    now = time.time()

    cur = conn.execute(
        "INSERT INTO debug_sessions(project_name, note, started_at, ended_at, operator) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            pname,
            " | ".join(note_parts),
            float(session.get("started_at") or now),
            session.get("ended_at"),
            session.get("operator"),
        ),
    )
    new_sid = int(cur.lastrowid)
    cols = ",".join(_MEASURE_COLUMNS)
    placeholders = ",".join(["?"] * len(_MEASURE_COLUMNS))
    inserted = 0
    for item in measures:
        row = {col: item.get(col) for col in _MEASURE_COLUMNS}
        old_id = item.get("id")
        row["session_id"] = new_sid
        if row.get("ts") is None:
            row["ts"] = now
        row["success"] = 1 if item.get("success") else 0
        if old_id is not None:
            old_note = row.get("note") or ""
            prefix = f"import_src_session={orig_sid} src_id={old_id}"
            row["note"] = prefix if not old_note else prefix + " | " + old_note
        conn.execute(
            f"INSERT INTO debug_measures({cols}) VALUES ({placeholders})",
            [row[c] for c in _MEASURE_COLUMNS],
        )
        inserted += 1
    return {
        "session_id": new_sid,
        "source_session_id": orig_sid,
        "count": inserted,
        "project_name": pname,
    }


def import_session_zip(zip_path: str, project_name: Optional[str] = None) -> Dict[str, Any]:
    """导入 export_session 生成的 ZIP, 新建会话避免 ID 冲突."""
    _ensure_schema()
    raw_path = str(zip_path or "").strip().strip('"').strip("'")
    src = Path(raw_path).expanduser()
    if src.is_dir():
        zips = sorted(src.glob("i2_session_*.zip"))
        if not zips:
            zips = sorted(src.glob("*.zip"))
        if not zips:
            return {"success": False, "error": f"no session zip found in directory: {zip_path}"}
        results = []
        total = 0
        failed = []
        for zp in zips:
            r = import_session_zip(str(zp), project_name)
            if r.get("success"):
                total += int(r.get("count") or 0)
            else:
                failed.append({"path": str(zp), "error": r.get("error")})
            results.append({"path": str(zp), **r})
        return {
            "success": len(failed) == 0,
            "imported": len(results) - len(failed),
            "failed": failed,
            "count": total,
            "items": results,
        }
    if not src.is_file() and src.suffix.lower() != ".zip":
        zip_sibling = Path(str(src) + ".zip")
        if zip_sibling.is_file():
            src = zip_sibling
    if not src.is_file() and src.is_dir():
        zip_sibling = src.with_name(src.name + ".zip")
        if zip_sibling.is_file():
            src = zip_sibling
    if not src.exists() or not src.is_file():
        return {"success": False, "error": f"zip not found: {zip_path}"}

    try:
        with zipfile.ZipFile(src, "r") as zf:
            meta = json.loads(zf.read("meta.json").decode("utf-8"))
            if meta.get("schema") == "i2_debug_sessions_export_v1":
                names = zf.namelist()
                session_files = sorted(n for n in names if n.startswith("sessions/") and n.endswith("/session.json"))
                imported = []
                total = 0
                with _LOCK:
                    with _connect() as conn:
                        for session_file in session_files:
                            base = session_file.rsplit("/", 1)[0]
                            session = json.loads(zf.read(session_file).decode("utf-8"))
                            raw_lines = zf.read(f"{base}/measures.jsonl").decode("utf-8").splitlines()
                            measures = []
                            for line in raw_lines:
                                line = line.strip()
                                if line:
                                    measures.append(json.loads(line))
                            item = _insert_imported_session(conn, session, measures, project_name, src.name)
                            imported.append(item)
                            total += int(item.get("count") or 0)
                return {
                    "success": True,
                    "session_count": len(imported),
                    "imported": len(imported),
                    "count": total,
                    "items": imported,
                    "session_id": imported[0]["session_id"] if len(imported) == 1 else None,
                }
            session = json.loads(zf.read("session.json").decode("utf-8"))
            raw_lines = zf.read("measures.jsonl").decode("utf-8").splitlines()
    except Exception as exc:
        return {"success": False, "error": f"invalid session zip: {exc}"}

    if meta.get("schema") != "i2_debug_session_export_v1":
        return {"success": False, "error": f"unsupported schema: {meta.get('schema')}"}

    measures = []
    for line in raw_lines:
        line = line.strip()
        if not line:
            continue
        try:
            measures.append(json.loads(line))
        except Exception as exc:
            return {"success": False, "error": f"bad measures.jsonl: {exc}"}

    with _LOCK:
        with _connect() as conn:
            imported = _insert_imported_session(conn, session, measures, project_name, src.name)

    return {
        "success": True,
        **imported,
    }


def _json_default(o):
    if isinstance(o, (bytes, bytearray)):
        return base64.b64encode(o).decode("ascii")
    try:
        return str(o)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 杂项
# ---------------------------------------------------------------------------

def stats_overview() -> Dict[str, Any]:
    """给浮窗顶部用的聚合统计."""
    _ensure_schema()
    with _LOCK:
        with _connect() as conn:
            n_sessions = conn.execute(
                "SELECT COUNT(*) AS n FROM debug_sessions"
            ).fetchone()["n"]
            n_active = conn.execute(
                "SELECT COUNT(*) AS n FROM debug_sessions WHERE ended_at IS NULL"
            ).fetchone()["n"]
            n_measures = conn.execute(
                "SELECT "
                "(SELECT COUNT(*) FROM debug_measures) + "
                "(SELECT COUNT(*) FROM fast_range_records) + "
                "(SELECT COUNT(*) FROM range_snapshots) + "
                "(SELECT COUNT(*) FROM device_info_records) AS n"
            ).fetchone()["n"]
            n_anomaly = conn.execute(
                "SELECT COUNT(*) AS n FROM debug_measures "
                "WHERE anomaly_code NOT IN ('ok','normal','early_stop')"
            ).fetchone()["n"]
    return {
        "success": True,
        "sessions": n_sessions,
        "active": n_active,
        "measures": n_measures,
        "anomaly": n_anomaly,
        "db_path": str(_DB_PATH),
        "db_size_bytes": _DB_PATH.stat().st_size if _DB_PATH.exists() else 0,
    }


# ---------------------------------------------------------------------------
# 新增：按功能分类的数据写入函数 (M5 数据分类与入库)
# ---------------------------------------------------------------------------

_FAST_RANGE_COLUMNS = [
    "session_id", "ts", "success", "error_msg",
    "distance_mm", "uncal_distance_mm", "status", "stop_reason",
    "firmware_measure_ms", "host_roundtrip_ms",
    "device_model", "mcu_uid", "hardware_version", "software_version",
    "build_time", "firmware_fingerprint",
    "mcu_temp_x10", "apd_vol", "ld_vol", "raw_hex", "note", "user_tag",
    "source_tab", "record_type", "function_name", "app_crc",
    "target_mm", "actual_pos_mm", "reflectance", "segment_idx",
    "sample", "sample_count", "error_mm",
]

def _normalize_hit_status(row: Dict[str, Any]) -> None:
    if row.get("hit") is not None:
        hit_text = str(row.get("hit")).strip().lower()
        row["hit"] = 1 if hit_text in ("1", "true", "hit", "ok", "yes") else 0
    elif str(row.get("status") or "").lower() in ("hit", "miss"):
        row["hit"] = 1 if str(row.get("status")).lower() == "hit" else 0
    if not row.get("status") and row.get("hit") is not None:
        row["status"] = "hit" if int(row.get("hit") or 0) else "miss"

_RANGE_SNAPSHOT_COLUMNS = [
    "session_id", "ts", "success", "error_msg", "hit", "status",
    "distance_mm", "uncal_distance_mm", "pulse_width", "stage", "force_stage", "front_x10",
    "front_dist_raw", "front_distance_mm", "peak_x10", "peak_dist_raw", "peak_distance_mm",
    "stop_reason", "actual_seg_count",
    "drift", "anchor_pos", "peak_pos", "peak_val", "signal_norm100", "noise_max", "freq_raw", "add_num_wave",
    "device_model", "mcu_uid", "hardware_version", "software_version",
    "build_time", "firmware_fingerprint",
    "apd_vol", "ld_vol", "mcu_temp_x10",
    "wave_count", "wave_b64", "wave_format",
    "host_roundtrip_ms", "raw_hex", "note", "user_tag",
    "source_tab", "record_type", "function_name", "app_crc",
    "target_mm", "actual_pos_mm", "reflectance", "segment_idx",
    "sample", "sample_count", "sample_repeat", "base_sample_count",
    "protocol_cycle", "stage_cycle_index", "stage_cycle_count",
    "error_mm",
    "profile_hash", "profile_crc32", "profile_version",
    "profile_snapshot_json", "stage_config_hash",
    "stage_config_snapshot_json",
    "frame_bundle_json", "frame_bundle_sha256",
]
_RANGE_SNAPSHOT_LIST_EXCLUDE = {"wave_b64", "raw_hex"}
_RANGE_SNAPSHOT_EXPORT_COLS = (
    ["id"] + _RANGE_SNAPSHOT_COLUMNS + ["wave_u16"]
    + [f"wave_{i:04d}" for i in range(_WAVE_EXPORT_POINT_COUNT)]
    + ["project_name"]
)


def _wave_b64_to_u16_values(value: Any, freq_raw: Any = None, add_num_wave: Any = None, limit: int = 0) -> List[int]:
    if not value:
        return []
    try:
        raw = base64.b64decode(str(value), validate=False)
        n = len(raw) // 2
        if n <= 0:
            return []
        vals = list(struct.unpack(f">{n}H", raw[: n * 2]))
        try:
            freq = int(freq_raw) if freq_raw not in (None, "") else None
            add = int(add_num_wave) if add_num_wave not in (None, "") else None
            if len(vals) > 2 and freq and add and vals[0] == freq and vals[1] == add:
                vals = vals[2:]
        except Exception:
            pass
        if limit and limit > 0:
            vals = vals[: int(limit)]
        return [int(v) for v in vals]
    except Exception:
        return []


def _wave_b64_to_u16_csv(value: Any, freq_raw: Any = None, add_num_wave: Any = None, limit: int = 0) -> str:
    vals = _wave_b64_to_u16_values(value, freq_raw, add_num_wave, limit)
    if not vals:
        return ""
    return " ".join(str(int(v)) for v in vals)


def _fill_wave_export_columns(row: Dict[str, Any], item: Dict[str, Any]) -> None:
    vals = _wave_b64_to_u16_values(item.get("wave_b64"), item.get("freq_raw"), item.get("add_num_wave"), _WAVE_EXPORT_POINT_COUNT)
    row["wave_u16"] = " ".join(str(int(v)) for v in vals)
    for i in range(_WAVE_EXPORT_POINT_COUNT):
        row[f"wave_{i:04d}"] = vals[i] if i < len(vals) else ""


def log_fast_range(data: Dict[str, Any]) -> Dict[str, Any]:
    """写入快速测距记录（不含波形）"""
    _ensure_schema()
    data = _normalize_record(data, default_source="fast_range", default_record_type="fast_range", function_name="fast_range")
    sid = _resolve_record_session_id(data, default_tab="fast_range")

    now = float(data.get("ts") or time.time())
    row = {col: data.get(col) for col in _FAST_RANGE_COLUMNS}
    row["session_id"] = sid
    row["ts"] = now
    row["success"] = 1 if data.get("success", True) else 0
    with _LOCK:
        with _connect() as conn:
            cur = _insert_dict(conn, "fast_range_records", _FAST_RANGE_COLUMNS, row)
            rid = cur.lastrowid
    return {"success": True, "id": rid, "session_id": sid, "ts": now}


def log_range_snapshot(data: Dict[str, Any]) -> Dict[str, Any]:
    """写入现场快照记录（含波形）"""
    _ensure_schema()
    data = _normalize_record(data, default_source="range_snapshot", default_record_type="range_snapshot", function_name="range_snapshot")
    sid = _resolve_record_session_id(data, default_tab="range_snapshot")

    now = float(data.get("ts") or time.time())
    row = {col: data.get(col) for col in _RANGE_SNAPSHOT_COLUMNS}
    if row.get("signal_norm100") in (None, ""):
        row["signal_norm100"] = data.get("peak_height_norm100")
    if row.get("signal_norm100") in (None, ""):
        row["signal_norm100"] = data.get("signal_margin")
    if row.get("signal_norm100") in (None, ""):
        row["signal_norm100"] = row.get("peak_val")
    row["session_id"] = sid
    row["ts"] = now
    row["success"] = 1 if data.get("success", True) else 0
    _normalize_hit_status(row)
    with _LOCK:
        with _connect() as conn:
            cur = _insert_dict(conn, "range_snapshots", _RANGE_SNAPSHOT_COLUMNS, row)
            rid = cur.lastrowid
    return {"success": True, "id": rid, "session_id": sid, "ts": now}


def log_range_snapshot_group(session_id: int, records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """把同一真值组的 S0/S1/S2 波形原子写入已有活动会话。

    本入口禁止自动建会话。三段、波形或组身份任一缺失时整组回滚，避免训练
    路由把半组三段记录误判为可用数据。相同组身份的完整记录按幂等成功返回。
    """
    _ensure_schema()
    try:
        sid = int(session_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("session_id 必须是正整数") from exc
    if sid <= 0 or not isinstance(records, list) or len(records) != 3:
        raise ValueError("必须显式提供活动 session_id 和恰好三条 S0/S1/S2 记录")

    prepared: List[Dict[str, Any]] = []
    stages = set()
    group_tags = set()
    now = time.time()
    for index, source in enumerate(records):
        if not isinstance(source, dict):
            raise ValueError(f"records[{index}] 必须是对象")
        item = _normalize_record(
            source, default_source="slipway",
            default_record_type="slipway_aaee",
            function_name="capture_facts_stage",
        )
        if item.get("session_id") not in (None, sid):
            raise ValueError(f"records[{index}].session_id 与目标会话不一致")
        stage = item.get("force_stage", item.get("stage"))
        try:
            stage = int(stage)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"records[{index}] 缺少有效阶段") from exc
        if stage not in (0, 1, 2) or stage in stages:
            raise ValueError("三条记录必须唯一覆盖 S0、S1、S2")
        if not item.get("wave_b64") or item.get("wave_format") != "u16be_b64":
            raise ValueError(f"records[{index}] 缺少 u16be_b64 波形")
        group_tag = str(item.get("user_tag") or "").strip()
        if not group_tag:
            raise ValueError(f"records[{index}] 缺少原子组身份 user_tag")
        stages.add(stage)
        group_tags.add(group_tag)
        row = {column: item.get(column) for column in _RANGE_SNAPSHOT_COLUMNS}
        row.update({
            "session_id": sid, "ts": float(item.get("ts") or now),
            "success": 1 if item.get("success", True) else 0,
            "stage": stage, "force_stage": stage,
            "source_tab": "slipway", "record_type": "slipway_aaee",
        })
        _normalize_hit_status(row)
        prepared.append(row)
    if stages != {0, 1, 2} or len(group_tags) != 1:
        raise ValueError("三段必须属于同一个原子真值组")

    group_tag = next(iter(group_tags))
    with _LOCK:
        with _connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                session = conn.execute(
                    "SELECT id, ended_at FROM debug_sessions WHERE id = ?", (sid,)
                ).fetchone()
                if session is None:
                    raise RuntimeError("目标调试会话不存在")
                if session["ended_at"] is not None:
                    raise RuntimeError("目标调试会话已经结束，禁止写入历史会话")
                existing = conn.execute(
                    "SELECT id, force_stage FROM range_snapshots "
                    "WHERE session_id = ? AND record_type = 'slipway_aaee' AND user_tag = ? "
                    "ORDER BY force_stage",
                    (sid, group_tag),
                ).fetchall()
                if existing:
                    existing_stages = {int(row["force_stage"]) for row in existing}
                    if len(existing) == 3 and existing_stages == {0, 1, 2}:
                        conn.execute("COMMIT")
                        return {
                            "success": True, "session_id": sid,
                            "ids": [int(row["id"]) for row in existing],
                            "record_count": 3, "group_tag": group_tag,
                            "idempotent": True, "production_database_written": True,
                        }
                    raise RuntimeError("检测到同组残缺记录，拒绝追加以掩盖历史损坏")
                ids = [
                    int(_insert_dict(conn, "range_snapshots", _RANGE_SNAPSHOT_COLUMNS, row).lastrowid)
                    for row in sorted(prepared, key=lambda value: int(value["force_stage"]))
                ]
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
    return {
        "success": True, "session_id": sid, "ids": ids,
        "record_count": 3, "group_tag": group_tag,
        "idempotent": False, "production_database_written": True,
    }


def log_device_info(data: Dict[str, Any]) -> Dict[str, Any]:
    """写入设备信息记录"""
    _ensure_schema()
    if not isinstance(data, dict):
        data = {}
    data = dict(data)
    data.setdefault("source_tab", "device_info")
    data.setdefault("record_type", "device_info")
    data.setdefault("function_name", "device_info")
    sid = _resolve_record_session_id(data, default_tab="device_info")

    now = time.time()
    with _LOCK:
        with _connect() as conn:
            cur = conn.execute(
                """INSERT INTO device_info_records (
                    session_id, ts,
                    device_model, mcu_uid, hardware_version, software_version,
                    bl_version, flash_size, app_start, app_max_size, app_actual_size, app_crc,
                    firmware_fingerprint, protocol_version,
                    raw_hex, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    sid,
                    now,
                    data.get("device_model"),
                    data.get("mcu_uid"),
                    data.get("hardware_version"),
                    data.get("software_version"),
                    data.get("bl_version"),
                    data.get("flash_size"),
                    data.get("app_start"),
                    data.get("app_max_size"),
                    data.get("app_actual_size"),
                    data.get("app_crc"),
                    data.get("firmware_fingerprint"),
                    data.get("protocol_version"),
                    data.get("raw_hex"),
                    data.get("note")
                )
            )
            rid = cur.lastrowid
    return {"success": True, "id": rid, "session_id": sid, "ts": now}


def query_fast_range(filters: Optional[Dict[str, Any]] = None, limit: int = 1000, offset: int = 0) -> Dict[str, Any]:
    """查询快速测距记录"""
    _ensure_schema()
    filters = dict(filters or {})
    sql = "SELECT fr.*, ds.project_name AS project_name FROM fast_range_records fr LEFT JOIN debug_sessions ds ON ds.id = fr.session_id WHERE 1=1"
    sql_count = "SELECT COUNT(*) AS n FROM fast_range_records fr LEFT JOIN debug_sessions ds ON ds.id = fr.session_id WHERE 1=1"
    params = []
    count_params = []

    if "session_id" in filters:
        sql += " AND fr.session_id = ?"
        sql_count += " AND fr.session_id = ?"
        params.append(filters["session_id"])
        count_params.append(filters["session_id"])
    else:
        session_ids = _int_list(filters.get("session_ids") or filters.get("sessionIds"))
        if session_ids:
            clause = " AND fr.session_id IN (" + ",".join(["?"] * len(session_ids)) + ")"
            sql += clause
            sql_count += clause
            params.extend(session_ids)
            count_params.extend(session_ids)
    rng = (filters.get("range") or "").strip()
    now = time.time()
    if rng == "today":
        import datetime as _dt
        midnight = _dt.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        sql += " AND fr.ts >= ?"; sql_count += " AND fr.ts >= ?"; params.append(midnight); count_params.append(midnight)
    elif rng == "1h":
        sql += " AND fr.ts >= ?"; sql_count += " AND fr.ts >= ?"; params.append(now - 3600); count_params.append(now - 3600)
    elif rng == "10m":
        sql += " AND fr.ts >= ?"; sql_count += " AND fr.ts >= ?"; params.append(now - 600); count_params.append(now - 600)
    if filters.get("id_min") is not None:
        sql += " AND fr.id >= ?"; sql_count += " AND fr.id >= ?"; params.append(int(filters["id_min"])); count_params.append(int(filters["id_min"]))
    if filters.get("id_max") is not None:
        sql += " AND fr.id <= ?"; sql_count += " AND fr.id <= ?"; params.append(int(filters["id_max"])); count_params.append(int(filters["id_max"]))
    if filters.get("dist_min") is not None:
        sql += " AND fr.distance_mm >= ?"; sql_count += " AND fr.distance_mm >= ?"; params.append(float(filters["dist_min"])); count_params.append(float(filters["dist_min"]))
    if filters.get("dist_max") is not None:
        sql += " AND fr.distance_mm <= ?"; sql_count += " AND fr.distance_mm <= ?"; params.append(float(filters["dist_max"])); count_params.append(float(filters["dist_max"]))

    for key in ("device_model", "mcu_uid"):
        cond, vals = _device_filter_condition("fr", key, filters.get(key))
        if cond:
            sql += " AND " + cond
            sql_count += " AND " + cond
            params.extend(vals)
            count_params.extend(vals)
    for key in ("source_tab", "record_type"):
        vals = _csv_list(filters.get(key))
        if vals:
            clause = f" AND fr.{key} IN (" + ",".join(["?"] * len(vals)) + ")"
            sql += clause
            sql_count += clause
            params.extend(vals)
            count_params.extend(vals)
    kw = (filters.get("note_keyword") or "").strip()
    if kw:
        clause = " AND (fr.note LIKE ? OR fr.user_tag LIKE ? OR ds.project_name LIKE ? OR fr.device_model LIKE ? OR fr.mcu_uid LIKE ?)"
        like = f"%{kw}%"
        sql += clause
        sql_count += clause
        params.extend([like, like, like, like, like])
        count_params.extend([like, like, like, like, like])

    sql += " ORDER BY fr.ts DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    with _LOCK:
        with _connect() as conn:
            total = conn.execute(sql_count, count_params).fetchone()["n"]
            rows = conn.execute(sql, params).fetchall()
    return {"success": True, "items": [dict(r) for r in rows], "count": len(rows), "total": int(total)}


def query_range_snapshots(filters: Optional[Dict[str, Any]] = None, limit: int = 1000, offset: int = 0, include_wave: bool = False) -> Dict[str, Any]:
    """查询现场快照记录"""
    _ensure_schema()
    filters = dict(filters or {})
    base_cols = "rs.*, ds.project_name AS project_name" if include_wave else ",".join([f"rs.{c}" for c in _RANGE_SNAPSHOT_COLUMNS if c not in _RANGE_SNAPSHOT_LIST_EXCLUDE]) + ", ds.project_name AS project_name"
    base_cols = "rs.id," + base_cols if not include_wave else base_cols
    sql = f"SELECT {base_cols} FROM range_snapshots rs LEFT JOIN debug_sessions ds ON ds.id = rs.session_id WHERE 1=1"
    sql_count = "SELECT COUNT(*) AS n FROM range_snapshots rs LEFT JOIN debug_sessions ds ON ds.id = rs.session_id WHERE 1=1"
    params = []
    count_params = []

    if "session_id" in filters:
        sql += " AND rs.session_id = ?"
        sql_count += " AND rs.session_id = ?"
        params.append(filters["session_id"])
        count_params.append(filters["session_id"])
    else:
        session_ids = _int_list(filters.get("session_ids") or filters.get("sessionIds"))
        if session_ids:
            clause = " AND rs.session_id IN (" + ",".join(["?"] * len(session_ids)) + ")"
            sql += clause
            sql_count += clause
            params.extend(session_ids)
            count_params.extend(session_ids)
    rng = (filters.get("range") or "").strip()
    now = time.time()
    if rng == "today":
        import datetime as _dt
        midnight = _dt.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        sql += " AND rs.ts >= ?"; sql_count += " AND rs.ts >= ?"; params.append(midnight); count_params.append(midnight)
    elif rng == "1h":
        sql += " AND rs.ts >= ?"; sql_count += " AND rs.ts >= ?"; params.append(now - 3600); count_params.append(now - 3600)
    elif rng == "10m":
        sql += " AND rs.ts >= ?"; sql_count += " AND rs.ts >= ?"; params.append(now - 600); count_params.append(now - 600)
    if filters.get("id_min") is not None:
        sql += " AND rs.id >= ?"; sql_count += " AND rs.id >= ?"; params.append(int(filters["id_min"])); count_params.append(int(filters["id_min"]))
    if filters.get("id_max") is not None:
        sql += " AND rs.id <= ?"; sql_count += " AND rs.id <= ?"; params.append(int(filters["id_max"])); count_params.append(int(filters["id_max"]))
    if filters.get("dist_min") is not None:
        sql += " AND rs.distance_mm >= ?"; sql_count += " AND rs.distance_mm >= ?"; params.append(float(filters["dist_min"])); count_params.append(float(filters["dist_min"]))
    if filters.get("dist_max") is not None:
        sql += " AND rs.distance_mm <= ?"; sql_count += " AND rs.distance_mm <= ?"; params.append(float(filters["dist_max"])); count_params.append(float(filters["dist_max"]))
    if filters.get("amp_min") is not None:
        sql += " AND COALESCE(rs.signal_norm100, rs.peak_val, 0) >= ?"
        sql_count += " AND COALESCE(rs.signal_norm100, rs.peak_val, 0) >= ?"
        params.append(float(filters["amp_min"])); count_params.append(float(filters["amp_min"]))
    if filters.get("amp_max") is not None:
        sql += " AND COALESCE(rs.signal_norm100, rs.peak_val, 0) <= ?"
        sql_count += " AND COALESCE(rs.signal_norm100, rs.peak_val, 0) <= ?"
        params.append(float(filters["amp_max"])); count_params.append(float(filters["amp_max"]))
    force_stage_filter = filters.get("force_stage")
    if force_stage_filter is None:
        force_stage_filter = filters.get("forceStage")
    if force_stage_filter is None:
        force_stage_filter = filters.get("aaee_force_stage")
    force_stage_vals = []
    if force_stage_filter is not None:
        raw_force_stage_vals = force_stage_filter if isinstance(force_stage_filter, (list, tuple, set)) else str(force_stage_filter).replace("，", ",").split(",")
        for item in raw_force_stage_vals:
            try:
                n = int(str(item).strip())
            except Exception:
                continue
            if 0 <= n <= 2 and n not in force_stage_vals:
                force_stage_vals.append(n)
    if force_stage_vals:
        clause = " AND rs.force_stage IN (" + ",".join(["?"] * len(force_stage_vals)) + ")"
        sql += clause
        sql_count += clause
        params.extend(force_stage_vals)
        count_params.extend(force_stage_vals)

    for key in ("device_model", "mcu_uid"):
        cond, vals = _device_filter_condition("rs", key, filters.get(key))
        if cond:
            sql += " AND " + cond
            sql_count += " AND " + cond
            params.extend(vals)
            count_params.extend(vals)
    for key in ("source_tab", "record_type"):
        vals = _csv_list(filters.get(key))
        if vals:
            clause = f" AND rs.{key} IN (" + ",".join(["?"] * len(vals)) + ")"
            sql += clause
            sql_count += clause
            params.extend(vals)
            count_params.extend(vals)
    kw = (filters.get("note_keyword") or "").strip()
    if kw:
        clause = " AND (rs.note LIKE ? OR rs.user_tag LIKE ? OR ds.project_name LIKE ? OR rs.device_model LIKE ? OR rs.mcu_uid LIKE ?)"
        like = f"%{kw}%"
        sql += clause
        sql_count += clause
        params.extend([like, like, like, like, like])
        count_params.extend([like, like, like, like, like])

    sql += " ORDER BY rs.ts DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    with _LOCK:
        with _connect() as conn:
            total = conn.execute(sql_count, count_params).fetchone()["n"]
            rows = conn.execute(sql, params).fetchall()
            items = [dict(r) for r in rows]
    return {"success": True, "items": items, "count": len(items), "total": int(total)}


def _session_stage_route_stage(row: Dict[str, Any]) -> Optional[int]:
    """解析强制三段记录的阶段号，force_stage 优先，stage 兜底。"""
    for key in ("force_stage", "stage"):
        text = str(row.get(key) if row.get(key) is not None else "").strip().upper()
        if text in {"0", "S0"}:
            return 0
        if text in {"1", "S1"}:
            return 1
        if text in {"2", "S2"}:
            return 2
    return None


def _session_stage_route_forced(row: Dict[str, Any]) -> bool:
    """判断是否属于训练平台需要的强制 S0/S1/S2 采集记录。"""
    record_type = str(row.get("record_type") or "").strip().lower()
    function_name = str(row.get("function_name") or "").strip().lower()
    protocol_cycle = str(row.get("protocol_cycle") or "").strip().upper()
    user_tag = str(row.get("user_tag") or "").strip().upper()
    if record_type == "slipway_aaee":
        return True
    if function_name in {"i2_aaee_stage0", "i2_aaee_stage1", "i2_aaee_stage2"}:
        return True
    if protocol_cycle == "S0S1S2" and int(row.get("stage_cycle_count") or 0) == 3:
        return True
    return user_tag.startswith("TCF1:")


def _session_stage_route_has_wave(row: Dict[str, Any]) -> bool:
    """只判断波形是否存在，不读取 wave_b64 的大字段内容。"""
    return bool(int(row.get("has_wave_b64") or 0) or int(row.get("wave_count") or 0) > 0)


def _session_stage_route_truth_key(row: Dict[str, Any]) -> Optional[str]:
    """用位置、反射率和重复号形成三段原子组键。"""
    position = row.get("actual_pos_mm") if row.get("actual_pos_mm") is not None else row.get("target_mm")
    reflectance = row.get("reflectance")
    if position is None or reflectance is None or str(reflectance).strip() == "":
        return None
    truth_group = None
    repeat = row.get("sample_repeat")
    user_tag = str(row.get("user_tag") or "").strip()
    if user_tag.upper().startswith("TCF1:"):
        parts = user_tag.split(":")
        if len(parts) >= 3:
            if repeat in (None, ""):
                repeat = parts[-1]
            truth_group = ":".join(parts[1:-1]).strip() or None
    if repeat in (None, "") or str(repeat).strip() == "":
        return None
    identity = "group:" + truth_group if truth_group else "legacy"
    return "|".join([identity, str(position), str(reflectance), str(repeat)])


def session_stage_route_summary_batch(session_ids: Optional[List[int]] = None) -> Dict[str, Any]:
    """批量生成 ToF 训练平台左侧历史池摘要。

    只读取轻量路由字段，不返回波形、不更新数据库。列表刷新不能再逐会话拉取明细。
    """
    _ensure_schema()
    ids = _int_list(session_ids)[:500]
    if not ids:
        return {"success": True, "summaries": {}, "count": 0, "source": "range_snapshots_aggregate_v1"}
    placeholders = ",".join(["?"] * len(ids))
    sql = f"""
        SELECT id, session_id, record_type, function_name, protocol_cycle, stage_cycle_count,
               force_stage, stage, actual_pos_mm, target_mm, reflectance, sample_repeat,
               sample, sample_count, user_tag, wave_count,
               CASE WHEN wave_b64 IS NOT NULL AND wave_b64 <> '' THEN 1 ELSE 0 END AS has_wave_b64
        FROM range_snapshots
        WHERE session_id IN ({placeholders})
    """
    started = time.perf_counter()
    def _empty_summary() -> Dict[str, Any]:
        return {
            "counts": {
                "total": 0, "range_snapshots": 0, "legacy": 0, "fast": 0, "waves": 0,
                "labelled": 0, "truth_rows": 0, "s0": 0, "s1": 0, "s2": 0,
                "complete_groups": 0,
            },
            "truncated": False, "source": "range_snapshots_aggregate_v1", "_groups": {},
        }
    by_session: Dict[int, Dict[str, Any]] = {sid: _empty_summary() for sid in ids}
    with _LOCK:
        with _connect() as conn:
            rows = conn.execute(sql, ids).fetchall()
    for raw in rows:
        row = dict(raw)
        if not _session_stage_route_forced(row):
            continue
        sid = int(row.get("session_id") or 0)
        summary = by_session.setdefault(sid, _empty_summary())
        counts = summary["counts"]
        counts["total"] += 1
        counts["range_snapshots"] += 1
        if _session_stage_route_has_wave(row):
            counts["waves"] += 1
        key = _session_stage_route_truth_key(row)
        if key:
            counts["truth_rows"] += 1
        stage = _session_stage_route_stage(row)
        if stage is None:
            continue
        counts[f"s{stage}"] += 1
        if not key:
            continue
        stages = summary["_groups"].setdefault(key, {})
        stages[stage] = stages.get(stage, False) or _session_stage_route_has_wave(row)
    for summary in by_session.values():
        groups = summary.pop("_groups", {})
        summary["counts"]["complete_groups"] = sum(
            1 for stages in groups.values() if all(stages.get(stage) for stage in (0, 1, 2))
        )
    return {
        "success": True,
        "summaries": {str(sid): value for sid, value in by_session.items()},
        "count": len(by_session),
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
        "source": "range_snapshots_aggregate_v1",
    }


def get_range_snapshot(mid: int, include_wave: bool = True) -> Dict[str, Any]:
    _ensure_schema()
    cols = "rs.*, ds.project_name AS project_name" if include_wave else "rs.id," + ",".join([f"rs.{c}" for c in _RANGE_SNAPSHOT_COLUMNS if c not in _RANGE_SNAPSHOT_LIST_EXCLUDE]) + ", ds.project_name AS project_name"
    with _LOCK:
        with _connect() as conn:
            row = conn.execute(
                f"SELECT {cols} FROM range_snapshots rs LEFT JOIN debug_sessions ds ON ds.id = rs.session_id WHERE rs.id = ?",
                (int(mid),)
            ).fetchone()
    if row is None:
        return {"success": False, "error": "not found"}
    return {"success": True, "item": dict(row)}


def update_range_snapshot(mid: int, fields: Dict[str, Any]) -> Dict[str, Any]:
    _ensure_schema()
    allowed = {"note", "user_tag"}
    sets = []
    params: List[Any] = []
    for k, v in (fields or {}).items():
        if k in allowed:
            sets.append(f"{k} = ?")
            params.append(v)
    if not sets:
        return {"success": False, "error": "no allowed fields"}
    params.append(int(mid))
    with _LOCK:
        with _connect() as conn:
            conn.execute(
                f"UPDATE range_snapshots SET {','.join(sets)} WHERE id = ?",
                params
            )
    return {"success": True}


def query_device_info(filters: Optional[Dict[str, Any]] = None, limit: int = 1000, offset: int = 0) -> Dict[str, Any]:
    """查询设备信息记录"""
    _ensure_schema()
    filters = filters or {}
    sql = "SELECT * FROM device_info_records WHERE 1=1"
    params = []

    if "session_id" in filters:
        sql += " AND session_id = ?"
        params.append(filters["session_id"])
    if "device_model" in filters:
        sql += " AND device_model = ?"
        params.append(filters["device_model"])
    if "mcu_uid" in filters:
        sql += " AND mcu_uid = ?"
        params.append(filters["mcu_uid"])

    sql += " ORDER BY ts DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    with _LOCK:
        with _connect() as conn:
            rows = conn.execute(sql, params).fetchall()
    return {"success": True, "items": [dict(r) for r in rows], "count": len(rows)}


# ---------------------------------------------------------------------------
# 新增：按功能分类的导出函数 (M7 导出与报表)
# ---------------------------------------------------------------------------

def export_fast_range_csv(session_id: Optional[int] = None,
                          filename: Optional[str] = None,
                          filters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """导出快速测距记录为 CSV."""
    _ensure_schema()
    q_filters = dict(filters or {})
    if session_id:
        q_filters["session_id"] = session_id
    q = query_fast_range(q_filters, limit=100_000, offset=0)
    if not q.get("success"):
        return {"success": False, "error": "查询失败"}

    items = q.get("items", [])
    if not items:
        return {"success": False, "error": "没有数据"}

    if not filename:
        ts_tag = time.strftime("%Y%m%d_%H%M%S")
        filename = f"fast_range_{ts_tag}.csv"

    out_path = _EXPORT_DIR / filename
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with open(out_path, "w", newline="", encoding="utf-8-sig") as f:
        if items:
            writer = csv.DictWriter(f, fieldnames=items[0].keys())
            writer.writeheader()
            for it in items:
                writer.writerow(it)

    return {
        "success": True,
        "path": str(out_path),
        "count": len(items),
        "size_bytes": out_path.stat().st_size
    }


def export_range_snapshots(session_id: Optional[int] = None,
                           filename: Optional[str] = None,
                           fmt: str = "csv",
                           filters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """导出现场快照记录.

    csv: 适合 Excel/人工检查, 含 wave_b64/raw_hex.
    jsonl: 含波形, 适合仿真复盘.
    """
    _ensure_schema()
    fmt = (fmt or "csv").lower()
    if fmt == "cvs":
        fmt = "csv"
    if fmt not in ("csv", "jsonl"):
        return {"success": False, "error": f"unknown format: {fmt}"}
    q_filters = dict(filters or {})
    if session_id:
        q_filters["session_id"] = session_id
    q = query_range_snapshots(q_filters, limit=10_000_000, offset=0, include_wave=True)
    if not q.get("success"):
        return {"success": False, "error": "查询失败"}

    items = q.get("items", [])
    if not items:
        return {"success": False, "error": "没有数据"}

    if not filename:
        ts_tag = time.strftime("%Y%m%d_%H%M%S")
        filename = f"range_snapshots_{ts_tag}.{fmt}"

    out_path = _EXPORT_DIR / filename
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if fmt == "csv":
        with out_path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=_RANGE_SNAPSHOT_EXPORT_COLS, extrasaction="ignore")
            writer.writeheader()
            for it in items:
                row = {k: it.get(k) for k in _RANGE_SNAPSHOT_EXPORT_COLS}
                _fill_wave_export_columns(row, it)
                writer.writerow(row)
    else:
        with out_path.open("w", encoding="utf-8") as f:
            for it in items:
                f.write(json.dumps(it, ensure_ascii=False, default=_json_default))
                f.write("\n")

    return {
        "success": True,
        "path": str(out_path),
        "count": len(items),
        "size_bytes": out_path.stat().st_size,
        "format": fmt,
    }


def export_range_snapshots_jsonl(session_id: Optional[int] = None, filename: Optional[str] = None) -> Dict[str, Any]:
    """导出现场快照记录为 JSONL（含波形）"""
    return export_range_snapshots(session_id=session_id, filename=filename, fmt="jsonl")


def export_session_package(session_ids: List[int], filename: Optional[str] = None) -> Dict[str, Any]:
    """导出会话整体包（包含所有分类数据）"""
    _ensure_schema()
    ids = []
    for x in session_ids or []:
        try:
            sid = int(x)
            if sid > 0 and sid not in ids:
                ids.append(sid)
        except Exception:
            pass
    if not ids:
        return {"success": False, "error": "no session ids"}

    # 查询会话信息
    sessions = []
    with _LOCK:
        with _connect() as conn:
            for sid in ids:
                row = conn.execute("SELECT * FROM debug_sessions WHERE id = ?", (sid,)).fetchone()
                if row is not None:
                    sessions.append(dict(row))
    if not sessions:
        return {"success": False, "error": "sessions not found"}

    ts_tag = time.strftime("%Y%m%d_%H%M%S")
    if not filename:
        filename = f"session_package_{len(sessions)}_{ts_tag}.zip"
    if not filename.lower().endswith(".zip"):
        filename += ".zip"
    out_path = _EXPORT_DIR / filename
    out_path.parent.mkdir(parents=True, exist_ok=True)

    meta = {
        "schema": "i2_session_package_v1",
        "export_time": time.time(),
        "source_db": str(_DB_PATH),
        "session_ids": [int(s["id"]) for s in sessions],
        "session_count": len(sessions),
    }

    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=2, default=_json_default))

        for session in sessions:
            sid = int(session["id"])
            base = f"sessions/{sid}"
            zf.writestr(f"{base}/session.json", json.dumps(session, ensure_ascii=False, indent=2, default=_json_default))

            for export_name, q in [
                ("measures.jsonl", query_measures({"session_id": sid}, limit=100_000, offset=0, order="id_asc", include_wave=True)),
                ("fast_range.jsonl", query_fast_range({"session_id": sid}, limit=100_000, offset=0)),
                ("range_snapshots.jsonl", query_range_snapshots({"session_id": sid}, limit=100_000, offset=0, include_wave=True)),
                ("device_info.jsonl", query_device_info({"session_id": sid}, limit=100_000, offset=0)),
            ]:
                items = q.get("items", []) if q.get("success") else []
                buf = io.StringIO()
                for it in items:
                    buf.write(json.dumps(it, ensure_ascii=False, default=_json_default))
                    buf.write("\n")
                zf.writestr(f"{base}/{export_name}", buf.getvalue())

    return {
        "success": True,
        "path": str(out_path),
        "session_count": len(sessions),
        "session_ids": [int(s["id"]) for s in sessions],
        "size_bytes": out_path.stat().st_size,
        "format": "zip"
    }
