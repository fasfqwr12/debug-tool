"""弹道三方闭环数据库。

以实发的 52 字节弹道查询帧 SHA-256 作为设备输入唯一键。
外部弹道板的真实回复、本地 C 的确定性结果与标准参考的结果分别保存，
且每项都记录来源、版本和上下文，不能互相覆盖或伪造。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "ballistics_closure"
DATABASE_PATH = DATA_DIR / "ballistics_closure.sqlite3"
SCHEMA_VERSION = 2

SOURCE_W515_N32 = "upper_host_w515_n32_transaction"
SOURCE_DIRECT_SERIAL = "user_provided_serial_capture"
EVIDENCE_W515_N32 = "w515_n32_external_board_chain"
EVIDENCE_DIRECT_SERIAL = "direct_serial_candidate"
REQUIRED_CHAIN_SAMPLES = 3

_LOCK = threading.RLock()


def _utc_now() -> str:
    """返回明确 UTC 时间，确保增量采样记录可稳定排序。"""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _json_value(value: Any) -> Any:
    """递归转换为可写入 JSON 的值，异常对象不会破坏整条事务。"""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_value(item) for item in value]
    return str(value)


def _json_text(value: Any) -> str:
    """序列化 JSON 时固定排序，令上下文哈希可复现。"""
    return json.dumps(_json_value(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _json_load(text: Any, fallback: Any = None) -> Any:
    """读取数据库 JSON 文本；历史损坏字段仅降级为默认值。"""
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return fallback


def _hex_bytes(value: Any) -> bytes:
    """恢复日志中的十六进制帧，不能把错误消息伪装成协议输入。"""
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if not isinstance(value, str):
        return b""
    compact = re.sub(r"[\s,:-]", "", value)
    if not compact or len(compact) % 2 or re.fullmatch(r"[0-9A-Fa-f]+", compact) is None:
        return b""
    try:
        return bytes.fromhex(compact)
    except ValueError:
        return b""


def _hex_text(value: bytes) -> str:
    """输出统一的大写空格十六进制，方便和串口日志逐字节对照。"""
    return value.hex(" " ).upper()


def _sha256(value: bytes) -> str:
    """返回完整协议哈希，不用 UI 浮点原值替代设备实际输入。"""
    return hashlib.sha256(value).hexdigest()


def _raw_delta(external: Any, local: Any) -> dict[str, Any] | None:
    """计算外部板减本地结果的原始差值，不解释坐标方向。"""
    if not isinstance(external, Mapping) or not isinstance(local, Mapping):
        return None
    result: dict[str, Any] = {}
    for field in ("range_m", "h_offset_mm", "v_offset_mm", "x_offset_px", "y_offset_px"):
        try:
            value = float(external[field]) - float(local[field])
            if math.isfinite(value):
                result[field] = int(value) if field != "range_m" and value.is_integer() else value
        except (KeyError, TypeError, ValueError):
            pass
    return result or None


def _connect() -> sqlite3.Connection:
    """打开本地 SQLite 并初始化结构；数据库操作没有设备 I/O。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(DATABASE_PATH), timeout=8.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA synchronous = FULL")
    _ensure_schema(connection)
    return connection


def _ensure_schema(connection: sqlite3.Connection) -> None:
    """建立三方闭环表，不对已有记录做破坏性迁移。"""
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cases (
            case_id INTEGER PRIMARY KEY AUTOINCREMENT,
            tx_sha256 TEXT NOT NULL UNIQUE,
            tx_hex TEXT NOT NULL,
            wire_input_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS device_samples (
            sample_id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_id INTEGER NOT NULL REFERENCES cases(case_id),
            cache_record_id TEXT NOT NULL UNIQUE,
            evidence_class TEXT NOT NULL,
            chain_eligible INTEGER NOT NULL,
            source TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            rx_hex TEXT NOT NULL,
            transaction_json TEXT NOT NULL,
            result_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_device_samples_case ON device_samples(case_id, sample_id DESC);
        CREATE TABLE IF NOT EXISTS local_c_results (
            result_id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_id INTEGER NOT NULL REFERENCES cases(case_id),
            source_hash TEXT NOT NULL,
            version TEXT,
            result_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(case_id, source_hash)
        );
        CREATE TABLE IF NOT EXISTS legacy_c_results (
            result_id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_id INTEGER NOT NULL REFERENCES cases(case_id),
            legacy_dll_sha256 TEXT NOT NULL,
            version TEXT,
            result_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(case_id, legacy_dll_sha256)
        );
        CREATE INDEX IF NOT EXISTS idx_legacy_c_results_case ON legacy_c_results(case_id, result_id DESC);
        CREATE TABLE IF NOT EXISTS standard_results (
            result_id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_id INTEGER NOT NULL REFERENCES cases(case_id),
            reference_method TEXT NOT NULL,
            reference_context_hash TEXT NOT NULL,
            context_json TEXT NOT NULL,
            status TEXT NOT NULL,
            result_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(case_id, reference_method, reference_context_hash)
        );
    """)
    connection.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", ("schema_version", str(SCHEMA_VERSION)))
    connection.commit()


def _case_row(connection: sqlite3.Connection, tx: bytes, wire_input: Mapping[str, Any]) -> sqlite3.Row:
    """按量化帧取得或创建一个唯一三方案例。"""
    tx_hash = _sha256(tx)
    now = _utc_now()
    tx_hex = _hex_text(tx)
    connection.execute(
        "INSERT OR IGNORE INTO cases(tx_sha256, tx_hex, wire_input_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (tx_hash, tx_hex, _json_text(wire_input), now, now),
    )
    connection.execute(
        "UPDATE cases SET tx_hex=?, wire_input_json=?, updated_at=? WHERE tx_sha256=?",
        (tx_hex, _json_text(wire_input), now, tx_hash),
    )
    row = connection.execute("SELECT * FROM cases WHERE tx_sha256=?", (tx_hash,)).fetchone()
    if row is None:
        raise RuntimeError("无法创建弹道闭环案例")
    return row


def _standard_context(context: Any) -> dict[str, Any]:
    """冻结标准参考中协议未承载的补充参数，避免隐式默认值。"""
    raw = dict(context) if isinstance(context, Mapping) else {}
    try:
        weight = float(raw.get("bullet_weight_g", 4.0))
    except (TypeError, ValueError):
        weight = 4.0
    if not math.isfinite(weight) or weight <= 0.0:
        raise ValueError("标准参考弹重必须为正的有限数值")
    return {"bullet_weight_g": weight}


def _c_artifacts() -> tuple[dict[str, Any], dict[str, Any]]:
    """固定旧 C 与当前模块化 C 的可复现 DLL 产物。

    闭环库不能借用正在运行上位机进程中的临时 DLL；当前源码发生变化时，
    它必须得到一个新哈希的独立产物，而历史结果仍保留在旧哈希名下。
    """
    from tools.ballistics_modular_equivalence import archive_legacy_dll, build_modular_dll_artifact

    return archive_legacy_dll(), build_modular_dll_artifact()


def _c_snapshot(dll_path: str, wire_input: Mapping[str, Any]) -> dict[str, Any]:
    """以实际量化输入运行一个已固定 DLL，返回所有 ABI 输出字段。"""
    from tools.ballistics_modular_equivalence import solve_dll_snapshot

    return solve_dll_snapshot(Path(dll_path), wire_input)


def _standard_snapshot(wire_input: Mapping[str, Any], context: Mapping[str, Any]) -> dict[str, Any]:
    """从同一量化输入构造标准参考，补充项必须显式记录。"""
    from core import ballistics_regression as regression

    reference_case = dict(wire_input)
    reference_case["bullet_weight_g"] = context["bullet_weight_g"]
    reference_case["sight_height_mm"] = reference_case.get("baseline_mm", 0.0)
    reference = regression.solve_reference(reference_case, use_cache=True, refresh_cache=False)
    return {
        "status": reference.get("status"),
        "error": reference.get("error"),
        "reference_method": reference.get("reference_method") or regression.REFERENCE_METHOD,
        "metrics": reference.get("metrics"),
        "cache": reference.get("cache"),
        "cache_key": reference.get("cache_key"),
    }


def _ensure_algorithm_results(connection: sqlite3.Connection, case: sqlite3.Row, standard_context: Mapping[str, Any]) -> dict[str, Any]:
    """增量补齐旧 C、模块化 C 和辅助标准参考。

    已有同一帧、同一 DLL/源码哈希和同一标准参考上下文的记录只读缓存。
    这里没有 BLE、串口或外部弹道板 I/O；缺外部板证据只由调用方显示状态。
    """
    wire_input = _json_load(case["wire_input_json"], {})
    if not isinstance(wire_input, Mapping):
        raise ValueError("闭环案例缺少可用的量化输入")

    legacy_artifact, modular_artifact = _c_artifacts()
    legacy_info = legacy_artifact.get("artifact") if isinstance(legacy_artifact.get("artifact"), Mapping) else {}
    modular_info = modular_artifact.get("artifact") if isinstance(modular_artifact.get("artifact"), Mapping) else {}
    legacy_hash = str(legacy_info.get("sha256") or "")
    modular_hash = str(modular_artifact.get("source_sha256") or "")
    legacy_path = str(legacy_info.get("path") or "")
    modular_path = str(modular_info.get("path") or "")
    if not legacy_hash or not legacy_path or not modular_hash or not modular_path:
        raise RuntimeError("旧 C 或模块化 C 归档产物缺少身份信息")

    legacy_exists = connection.execute(
        "SELECT 1 FROM legacy_c_results WHERE case_id=? AND legacy_dll_sha256=?",
        (case["case_id"], legacy_hash),
    ).fetchone() is not None
    if not legacy_exists:
        legacy = _c_snapshot(legacy_path, wire_input)
        connection.execute(
            "INSERT INTO legacy_c_results(case_id, legacy_dll_sha256, version, result_json, created_at) VALUES (?, ?, ?, ?, ?)",
            (case["case_id"], legacy_hash, legacy.get("version"), _json_text(legacy), _utc_now()),
        )

    modular_exists = connection.execute(
        "SELECT 1 FROM local_c_results WHERE case_id=? AND source_hash=?",
        (case["case_id"], modular_hash),
    ).fetchone() is not None
    if not modular_exists:
        modular = _c_snapshot(modular_path, wire_input)
        modular["source_sha256"] = modular_hash
        modular["source_manifest"] = modular_artifact.get("source_manifest")
        connection.execute(
            "INSERT INTO local_c_results(case_id, source_hash, version, result_json, created_at) VALUES (?, ?, ?, ?, ?)",
            (case["case_id"], modular_hash, modular.get("version"), _json_text(modular), _utc_now()),
        )

    from core import ballistics_regression as regression

    method = str(regression.REFERENCE_METHOD)
    context_hash = _sha256(_json_text(standard_context).encode("utf-8"))
    standard_exists = connection.execute(
        "SELECT 1 FROM standard_results WHERE case_id=? AND reference_method=? AND reference_context_hash=?",
        (case["case_id"], method, context_hash),
    ).fetchone() is not None
    if not standard_exists:
        standard = _standard_snapshot(wire_input, standard_context)
        actual_method = str(standard.get("reference_method") or method)
        connection.execute(
            "INSERT INTO standard_results(case_id, reference_method, reference_context_hash, context_json, status, result_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (case["case_id"], actual_method, context_hash, _json_text(standard_context), str(standard.get("status") or "error"), _json_text(standard), _utc_now()),
        )

    return {
        "legacy_c": {"available": True, "cache_hit": legacy_exists, "legacy_dll_sha256": legacy_hash},
        "modular_c": {"available": True, "cache_hit": modular_exists, "source_hash": modular_hash},
        "standard_reference": {"available": True, "cache_hit": standard_exists, "context_hash": context_hash},
    }


def _read_case_bundle(connection: sqlite3.Connection, case: sqlite3.Row) -> dict[str, Any]:
    """读取一个案例的三方结果与重复采样统计，不做任何模型方向推断。"""
    samples = connection.execute("SELECT * FROM device_samples WHERE case_id=? ORDER BY sample_id DESC", (case["case_id"],)).fetchall()
    local_rows = connection.execute("SELECT * FROM local_c_results WHERE case_id=? ORDER BY result_id DESC", (case["case_id"],)).fetchall()
    legacy_rows = connection.execute("SELECT * FROM legacy_c_results WHERE case_id=? ORDER BY result_id DESC", (case["case_id"],)).fetchall()
    standard_rows = connection.execute("SELECT * FROM standard_results WHERE case_id=? ORDER BY result_id DESC", (case["case_id"],)).fetchall()
    decoded_samples = [
        {
            "sample_id": row["sample_id"],
            "cache_record_id": row["cache_record_id"],
            "evidence_class": row["evidence_class"],
            "chain_eligible": bool(row["chain_eligible"]),
            "source": row["source"],
            "observed_at": row["observed_at"],
            "rx_hex": row["rx_hex"],
            "transaction": _json_load(row["transaction_json"], {}),
            "result": _json_load(row["result_json"], {}),
        }
        for row in samples
    ]
    legacy_values = [
        {
            "legacy_dll_sha256": row["legacy_dll_sha256"],
            "version": row["version"],
            "created_at": row["created_at"],
            "snapshot": _json_load(row["result_json"], {}),
        }
        for row in legacy_rows
    ]
    local_values = [
        {
            "source_hash": row["source_hash"],
            "version": row["version"],
            "created_at": row["created_at"],
            "snapshot": _json_load(row["result_json"], {}),
        }
        for row in local_rows
    ]
    external_result = decoded_samples[0]["result"] if decoded_samples else None
    legacy_snapshot = legacy_values[0]["snapshot"] if legacy_values else {}
    local_snapshot = local_values[0]["snapshot"] if local_values else {}
    legacy_result = legacy_snapshot.get("result") if isinstance(legacy_snapshot, Mapping) else None
    local_result = local_snapshot.get("result") if isinstance(local_snapshot, Mapping) else None
    legacy_modular_equal = None
    if legacy_values and local_values:
        legacy_modular_equal = (
            legacy_snapshot.get("return_code") == local_snapshot.get("return_code")
            and legacy_snapshot.get("result_raw_sha256") == local_snapshot.get("result_raw_sha256")
        )
    return {
        "case": {
            "case_id": case["case_id"],
            "tx_sha256": case["tx_sha256"],
            "tx_hex": case["tx_hex"],
            "wire_input": _json_load(case["wire_input_json"], {}),
            "created_at": case["created_at"],
            "updated_at": case["updated_at"],
        },
        "external_board": {
            "samples": decoded_samples,
            "chain_sample_count": sum(item["chain_eligible"] for item in decoded_samples),
            "direct_serial_candidate_count": sum(item["evidence_class"] == EVIDENCE_DIRECT_SERIAL for item in decoded_samples),
            "stable": sum(item["chain_eligible"] for item in decoded_samples) >= REQUIRED_CHAIN_SAMPLES,
            "direction_contract": "unverified",
            "judgment_allowed": False,
        },
        "legacy_c": legacy_values,
        "local_c": local_values,
        "standard_reference": [
            {
                "reference_method": row["reference_method"],
                "reference_context": _json_load(row["context_json"], {}),
                "status": row["status"],
                "created_at": row["created_at"],
                "snapshot": _json_load(row["result_json"], {}),
            }
            for row in standard_rows
        ],
        "comparison": {
            "external_minus_legacy_c": _raw_delta(external_result, legacy_result),
            "external_minus_modular_c": _raw_delta(external_result, local_result),
            "legacy_vs_modular_byte_equal": legacy_modular_equal,
            "direction_contract": "unverified",
            "judgment_allowed": False,
        },
        "contract": {
            "case_key": "实发52字节查询帧SHA-256",
            "external_board": "只接受实际设备缓存中的有效23字节回复",
            "local_c": "以同一52字节帧反解析后的量化输入计算",
            "standard_reference": "以同一量化输入加显式补充上下文计算",
            "direction_contract": "unverified",
        },
    }


def resolve_case(params: Any, standard_context: Any = None) -> dict[str, Any]:
    """创建或读取一个三方案例，并补齐 C 与标准参考；不访问外部板。"""
    from core import scope_protocol as protocol

    try:
        tx = protocol.build_ballistic_query(dict(params or {}))
        wire_input = protocol.parse_ballistic_query(tx)
        if wire_input is None or not wire_input.get("model"):
            raise ValueError("无法构造可回读的52字节弹道请求")
        context = _standard_context(standard_context)
        with _LOCK:
            connection = _connect()
            try:
                with connection:
                    case = _case_row(connection, tx, wire_input)
                    _ensure_algorithm_results(connection, case, context)
                return {"success": True, "closure": _read_case_bundle(connection, case)}
            finally:
                connection.close()
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def ingest_device_cache_record(record_id: str, standard_context: Any = None) -> dict[str, Any]:
    """将一个已结束的真实设备缓存记录纳入闭环数据库；不重新发设备命令。"""
    if not isinstance(record_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,160}", record_id) is None:
        return {"success": False, "error": "非法设备缓存记录ID"}
    try:
        from core import ballistics_device_cache as cache
        from core import scope_protocol as protocol

        raw = cache.get_record(record_id)
        record = raw.get("record") if raw.get("success") else None
        if not isinstance(record, Mapping):
            raise ValueError(raw.get("error") or "未找到设备缓存记录")
        transaction = record.get("transaction") if isinstance(record.get("transaction"), Mapping) else {}
        wire = record.get("wire") if isinstance(record.get("wire"), Mapping) else {}
        device = record.get("device") if isinstance(record.get("device"), Mapping) else {}
        device_result = device.get("result") if isinstance(device.get("result"), Mapping) else None
        source = str(record.get("source") or "")
        if transaction.get("success") is not True or not isinstance(device_result, Mapping):
            raise ValueError("设备缓存记录不是可归档的成功外部板事务")
        if int(device_result.get("result_flag", -1)) != 1:
            raise ValueError("设备缓存记录没有 result_flag=1 的外部板回复")

        tx = _hex_bytes(wire.get("tx_hex"))
        rx = _hex_bytes(wire.get("rx_hex"))
        if len(tx) != 52 or len(rx) != 23:
            raise ValueError("设备缓存记录缺少有效52字节请求或23字节回复")
        wire_input = protocol.parse_ballistic_query(tx)
        if wire_input is None or not wire_input.get("model") or protocol.build_ballistic_query(wire_input) != tx:
            raise ValueError("设备缓存请求帧不能严格回读")
        frames = protocol.find_frames(rx)
        frame = next((item for item in frames if item.get("length") == 13 and item.get("checksum_ok") and item.get("raw") == rx), None)
        parsed_reply = protocol.parse_ballistic_reply(frame["params"]) if frame else None
        if parsed_reply is None or int(parsed_reply.get("result_flag", -1)) != 1:
            raise ValueError("设备缓存回复帧不是有效的外部板成功回复")

        if source == SOURCE_W515_N32 and transaction.get("stage") == "ballistic_complete":
            evidence_class, chain_eligible = EVIDENCE_W515_N32, True
        elif source == SOURCE_DIRECT_SERIAL and transaction.get("stage") == "serial_capture_import":
            evidence_class, chain_eligible = EVIDENCE_DIRECT_SERIAL, False
        else:
            raise ValueError("设备缓存来源或终态不满足外部板参考证据条件")
        context = _standard_context(standard_context)

        with _LOCK:
            connection = _connect()
            try:
                with connection:
                    case = _case_row(connection, tx, wire_input)
                    _ensure_algorithm_results(connection, case, context)
                    existed = connection.execute(
                        "SELECT 1 FROM device_samples WHERE cache_record_id=?",
                        (record_id,),
                    ).fetchone() is not None
                    connection.execute(
                        "INSERT OR IGNORE INTO device_samples(case_id, cache_record_id, evidence_class, chain_eligible, source, observed_at, rx_hex, transaction_json, result_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (case["case_id"], record_id, evidence_class, int(chain_eligible), source, str(record.get("created_at") or _utc_now()), _hex_text(rx), _json_text(transaction), _json_text(parsed_reply), _utc_now()),
                    )
                bundle = _read_case_bundle(connection, case)
                return {
                    "success": True,
                    "already_cached": existed,
                    "evidence_class": evidence_class,
                    "chain_eligible": chain_eligible,
                    "closure": bundle,
                }
            finally:
                connection.close()
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def get_case_by_tx(tx_hex: str) -> dict[str, Any]:
    """按实际 52B 请求读取一个闭环案例，不发送任何协议帧。"""
    tx = _hex_bytes(tx_hex)
    if len(tx) != 52:
        return {"success": False, "error": "需要有效的52字节弹道查询帧"}
    with _LOCK:
        connection = _connect()
        try:
            case = connection.execute("SELECT * FROM cases WHERE tx_sha256=?", (_sha256(tx),)).fetchone()
            if case is None:
                return {"success": False, "error": "闭环数据库中没有该52字节输入"}
            return {"success": True, "closure": _read_case_bundle(connection, case)}
        finally:
            connection.close()


def list_cases(limit: int = 200, offset: int = 0) -> dict[str, Any]:
    """返回上位机可直接展示的回归表；读取过程没有设备 I/O。"""
    try:
        take = max(1, min(int(limit), 2000))
        skip = max(0, int(offset))
    except (TypeError, ValueError):
        take, skip = 200, 0
    with _LOCK:
        connection = _connect()
        try:
            total = int(connection.execute("SELECT COUNT(*) FROM cases").fetchone()[0])
            cases = connection.execute(
                "SELECT * FROM cases ORDER BY case_id LIMIT ? OFFSET ?",
                (take, skip),
            ).fetchall()
            rows = []
            for case in cases:
                bundle = _read_case_bundle(connection, case)
                external = bundle["external_board"]
                wire = bundle["case"]["wire_input"]
                samples = external["samples"]
                latest_external = samples[0]["result"] if samples else None
                latest_legacy = bundle["legacy_c"][0] if bundle["legacy_c"] else None
                latest_local = bundle["local_c"][0] if bundle["local_c"] else None
                rows.append({
                    "case_id": bundle["case"]["case_id"],
                    "tx_sha256": bundle["case"]["tx_sha256"],
                    "tx_hex": bundle["case"]["tx_hex"],
                    "model": wire.get("model"),
                    "range_m": wire.get("range_m"),
                    "angle_deg": wire.get("angle_deg"),
                    "head_wind_ms": wire.get("head_wind_ms"),
                    "cross_wind_ms": wire.get("cross_wind_ms"),
                    "wire_input": wire,
                    "external_board_sample_count": len(samples),
                    "w515_n32_chain_sample_count": external["chain_sample_count"],
                    "direct_serial_candidate_count": external["direct_serial_candidate_count"],
                    "stable_external_board_reference": external["stable"],
                    "external_board": latest_external,
                    "legacy_c": None if latest_legacy is None else latest_legacy["snapshot"].get("result"),
                    "modular_c": None if latest_local is None else latest_local["snapshot"].get("result"),
                    "legacy_c_sha256": None if latest_legacy is None else latest_legacy["legacy_dll_sha256"],
                    "modular_c_source_hash": None if latest_local is None else latest_local["source_hash"],
                    "comparison": bundle["comparison"],
                })
            return {
                "success": True,
                "device_io_performed": False,
                "total": total,
                "offset": skip,
                "limit": take,
                "rows": rows,
                "database_path": str(DATABASE_PATH),
            }
        finally:
            connection.close()


def summary() -> dict[str, Any]:
    """返回闭环数据库概览；不会触发 BLE、主控、N32 或外部板。"""
    with _LOCK:
        connection = _connect()
        try:
            case_count = int(connection.execute("SELECT COUNT(*) FROM cases").fetchone()[0])
            device_count = int(connection.execute("SELECT COUNT(*) FROM device_samples").fetchone()[0])
            chain_count = int(connection.execute("SELECT COUNT(*) FROM device_samples WHERE chain_eligible=1").fetchone()[0])
            direct_count = int(connection.execute("SELECT COUNT(*) FROM device_samples WHERE evidence_class=?", (EVIDENCE_DIRECT_SERIAL,)).fetchone()[0])
            local_count = int(connection.execute("SELECT COUNT(*) FROM local_c_results").fetchone()[0])
            standard_count = int(connection.execute("SELECT COUNT(*) FROM standard_results").fetchone()[0])
            stable_count = int(connection.execute("SELECT COUNT(*) FROM (SELECT case_id FROM device_samples WHERE chain_eligible=1 GROUP BY case_id HAVING COUNT(*) >= ?)", (REQUIRED_CHAIN_SAMPLES,)).fetchone()[0])
            latest = connection.execute("SELECT c.tx_sha256, c.wire_input_json, d.cache_record_id, d.evidence_class, d.created_at FROM device_samples d JOIN cases c ON c.case_id=d.case_id ORDER BY d.sample_id DESC LIMIT 1").fetchone()
            return {
                "success": True,
                "schema_version": SCHEMA_VERSION,
                "database_path": str(DATABASE_PATH),
                "case_count": case_count,
                "external_board_sample_count": device_count,
                "w515_n32_chain_sample_count": chain_count,
                "direct_serial_candidate_count": direct_count,
                "local_c_result_count": local_count,
                "standard_reference_result_count": standard_count,
                "stable_external_board_case_count": stable_count,
                "required_chain_samples": REQUIRED_CHAIN_SAMPLES,
                "latest_external_board_sample": None if latest is None else {
                    "tx_sha256": latest["tx_sha256"],
                    "wire_input": _json_load(latest["wire_input_json"], {}),
                    "cache_record_id": latest["cache_record_id"],
                    "evidence_class": latest["evidence_class"],
                    "created_at": latest["created_at"],
                },
                "contract": {
                    "unique_key": "实发52字节查询帧SHA-256",
                    "external_board_policy": "仅真实设备缓存成功回复可入库；缓存读取不发送设备命令",
                    "direct_serial_policy": "仅候选，不计入W515-N32链路稳定样本",
                    "direction_contract": "unverified",
                },
            }
        finally:
            connection.close()
