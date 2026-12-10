"""设备弹道板事务缓存。

本模块只保存已经结束的设备弹道事务，不参与 BLE、W515、N32 或
外部弹道板的收发与超时决策。缓存写入、本地 C 对照和页面查询均不得
改变一问一答的数据面时序。

本地 C 对照使用实际发出的 52 字节查询帧反解析后的量化输入，避免 UI
浮点原值和设备实际收到的参数不一致。设备字段保留协议原始语义；坐标
方向契约实测确认前，仅记录“设备 - 本地 C”的原始差值。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data" / "ballistics_device_cache"
RECORDS_DIR = CACHE_DIR / "records"
INDEX_PATH = CACHE_DIR / "index.json"
SCHEMA_VERSION = 2

# 外部弹道板是独立参考设备。来源等级只描述取证链路，不能推导坐标方向。
SOURCE_W515_N32 = "upper_host_w515_n32_transaction"
SOURCE_DIRECT_SERIAL = "user_provided_serial_capture"
EVIDENCE_W515_N32 = "w515_n32_external_board_chain"
EVIDENCE_DIRECT_SERIAL = "direct_serial_candidate"
EVIDENCE_UNQUALIFIED = "unqualified_transaction"
REQUIRED_CHAIN_SAMPLES = 3

# 以下字段全部被 52B 查询帧编码。缓存键只认这条量化后的实际帧，
# 不认 UI 上未编码的显示字段，也不认调用者传入的浮点文本格式。
WIRE_INPUT_FIELDS = (
    "bc",
    "angle_deg",
    "velocity_ms",
    "baseline_mm",
    "zero_range_m",
    "altitude_m",
    "temp_c",
    "humidity_pct",
    "pressure_pa",
    "head_wind_ms",
    "cross_wind_ms",
    "model",
    "range_m",
    "focal_mm",
    "pixel_um",
    "det_w",
    "det_h",
    "disp_w",
    "disp_h",
)

# 该锁只保护上位机本地文件。真实设备的一问一答仍由 debug_api 的升级 I/O 锁负责。
_LOCK = threading.RLock()
_SEQUENCE = 0


def _utc_now() -> str:
    """返回明确 UTC 时间，避免 Windows 本地时区变化影响设备记录排序。"""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _json_value(value: Any) -> Any:
    """把 ctypes/API 值递归转换为严格 JSON，不让异常对象破坏缓存写入。"""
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


def _write_json_atomic(path: Path, payload: Any) -> None:
    """原子替换 JSON，防止进程被终止时留下半截记录。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        text = json.dumps(_json_value(payload), ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        with temp_path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    finally:
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass


def _normalise_hex(value: Any) -> str:
    """仅接受标准十六进制日志，错误文本不能被伪装成原始帧。"""
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex(" ").upper()
    if not isinstance(value, str):
        return ""
    compact = re.sub(r"[\s,:-]", "", value)
    if not compact or len(compact) % 2 or re.fullmatch(r"[0-9A-Fa-f]+", compact) is None:
        return ""
    return " ".join(compact[index:index + 2].upper() for index in range(0, len(compact), 2))


def _hex_bytes(value: Any) -> bytes:
    text = _normalise_hex(value)
    if not text:
        return b""
    try:
        return bytes.fromhex(text)
    except ValueError:
        return b""


def _tx_hash(tx_hex: str) -> str | None:
    raw = _hex_bytes(tx_hex)
    return hashlib.sha256(raw).hexdigest() if raw else None


def _sha256_bytes(value: bytes) -> str | None:
    """返回字节的稳定哈希；空值不伪装成设备证据。"""
    return hashlib.sha256(value).hexdigest() if value else None


def _wire_input(tx_hex: str) -> tuple[dict[str, Any] | None, str | None]:
    """从实际 52B 帧恢复设备实际收到的量化输入，不触发任何设备 I/O。"""
    from core import scope_protocol as protocol

    tx = _hex_bytes(tx_hex)
    if not tx:
        return None, "缺少可解析的52字节查询帧"
    parsed = protocol.parse_ballistic_query(tx)
    if parsed is None:
        return None, "52字节查询帧长度、帧结构或校验无效"
    if not parsed.get("model"):
        return parsed, f"未知弹道模型编号: {parsed.get('model_code')}"
    return parsed, None


def _external_board_evidence(record: Mapping[str, Any]) -> dict[str, Any]:
    """从已结束事务提取外部板证据等级，整个过程没有设备 I/O。

    只有一条严格有效的 52B 请求和 23B 成功回复才会成为外部板样本。
    直连串口样本可用于协议和重复性验证，但不冒充 W515-N32 正式链路。
    """
    from core import scope_protocol as protocol

    wire = record.get("wire") if isinstance(record.get("wire"), Mapping) else {}
    transaction = record.get("transaction") if isinstance(record.get("transaction"), Mapping) else {}
    device = record.get("device") if isinstance(record.get("device"), Mapping) else {}
    source = str(record.get("source") or "")
    tx = _hex_bytes(wire.get("tx_hex"))
    rx = _hex_bytes(wire.get("rx_hex"))
    query = protocol.parse_ballistic_query(tx) if len(tx) == 52 else None
    query_valid = bool(query and query.get("model") and protocol.build_ballistic_query(query) == tx)
    frames = protocol.find_frames(rx) if len(rx) == 23 else []
    frame = next((item for item in frames if item.get("length") == 13 and item.get("checksum_ok") and item.get("raw") == rx), None)
    parsed_reply = protocol.parse_ballistic_reply(frame["params"]) if frame else None
    device_result = device.get("result") if isinstance(device.get("result"), Mapping) else None
    reply_valid = bool(parsed_reply and int(parsed_reply.get("result_flag", -1)) == 1)
    result_match = bool(reply_valid and isinstance(device_result, Mapping) and dict(device_result) == parsed_reply)
    valid_sample = bool(transaction.get("success") and query_valid and reply_valid and result_match)
    evidence_class = EVIDENCE_UNQUALIFIED
    chain_eligible = False
    if valid_sample and source == SOURCE_W515_N32 and transaction.get("stage") == "ballistic_complete":
        evidence_class, chain_eligible = EVIDENCE_W515_N32, True
    elif valid_sample and source == SOURCE_DIRECT_SERIAL and transaction.get("stage") == "serial_capture_import":
        evidence_class = EVIDENCE_DIRECT_SERIAL
    return {
        "valid_sample": valid_sample,
        "evidence_class": evidence_class,
        "chain_eligible": chain_eligible,
        "query_valid": query_valid,
        "reply_valid": reply_valid,
        "result_matches_reply": result_match,
        "tx_sha256": _sha256_bytes(tx),
        "rx_sha256": _sha256_bytes(rx),
        "wire_input": query,
        "result": parsed_reply if reply_valid else None,
        "direction_contract": "unverified",
    }


def _record_view(record: Mapping[str, Any]) -> dict[str, Any]:
    """返回带当前证据判定的只读记录视图，不改写历史原始抓包。

    早期 v1 记录没有 ``external_board`` 字段。这里每次按原始 TX/RX
    重新计算证据，既能让旧记录立刻参与查询，又不把推导结果伪装成
    当时采集到的原始设备数据。
    """
    view = dict(record)
    view["external_board"] = _external_board_evidence(view)
    view["cache_view_schema_version"] = SCHEMA_VERSION
    return view


def _solve_local(wire_input: dict[str, Any] | None, input_error: str | None) -> dict[str, Any]:
    """以设备实际输入运行本地 C；对照失败不能覆盖设备事务结果。"""
    if wire_input is None:
        return {"status": "skipped", "reason": input_error or "没有线上输入快照"}
    if input_error:
        return {"status": "skipped", "reason": input_error}
    try:
        from core.ballistics_runner import ballistics_core_source_hash, solve_ballistics_local

        solved = solve_ballistics_local(dict(wire_input))
        if not solved.get("success"):
            return {
                "status": "error",
                "error": solved.get("error") or "本地 C 解算未成功",
                "version": solved.get("version"),
                "source_hash": ballistics_core_source_hash(),
            }
        return {
            "status": "ok",
            "version": solved.get("version"),
            "source_hash": ballistics_core_source_hash(),
            "input": solved.get("input"),
            "result": solved.get("result"),
        }
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


def _raw_delta(device: Any, local: Any) -> dict[str, Any] | None:
    """保存设备减本地 C 的原始值，不推断落点偏移/修正量的方向关系。"""
    if not isinstance(device, Mapping) or not isinstance(local, Mapping):
        return None
    result: dict[str, Any] = {}
    for key in ("range_m", "h_offset_mm", "v_offset_mm", "x_offset_px", "y_offset_px"):
        try:
            delta = float(device[key]) - float(local[key])
            if math.isfinite(delta):
                result[key] = int(delta) if key != "range_m" and delta.is_integer() else delta
        except (KeyError, TypeError, ValueError):
            pass
    return result or None


def _transaction_snapshot(response: Mapping[str, Any] | None) -> dict[str, Any]:
    value = dict(response or {})
    return {
        "success": bool(value.get("success")),
        "stage": value.get("stage") or "unknown",
        "error": value.get("error"),
        "proxy_status": value.get("proxy_status"),
        "proxy_status_name": value.get("proxy_status_name"),
        "proxy": _json_value(value.get("proxy")),
        "raw_hex": _normalise_hex(value.get("raw")),
    }


def _new_record_id(created_at: str, tx_hex: str) -> str:
    global _SEQUENCE
    _SEQUENCE += 1
    clock = re.sub(r"[^0-9A-Za-z]", "", created_at)
    # 时间、查询哈希便于追溯；随机尾缀保证进程重启后的同毫秒重复请求
    # 仍然是追加记录，而不会覆盖先前的稳定性样本。
    return f"device-{clock}-{(_tx_hash(tx_hex) or 'noquery')[:8]}-{_SEQUENCE:05d}-{uuid.uuid4().hex[:8]}"


def _build_record(
    requested_params: Any, tx_hex: Any, response: Mapping[str, Any] | None, *, source: str, imported_at: str | None = None
) -> dict[str, Any]:
    """构造可审计记录但不写盘，供在线事务和人工抓包导入复用。"""
    response_value = dict(response or {})
    tx = _normalise_hex(tx_hex or response_value.get("tx"))
    rx = _normalise_hex(response_value.get("rx"))
    raw = _normalise_hex(response_value.get("raw"))
    wire_input, input_error = _wire_input(tx)
    local = _solve_local(wire_input, input_error)
    device_result = _json_value(response_value.get("result")) if response_value.get("success") else None
    local_result = local.get("result") if local.get("status") == "ok" else None
    created_at = imported_at or _utc_now()

    record = {
        "schema_version": SCHEMA_VERSION,
        "record_id": _new_record_id(created_at, tx),
        "created_at": created_at,
        "imported_at": imported_at,
        "source": str(source or "unknown"),
        "requested_params": _json_value(requested_params if isinstance(requested_params, Mapping) else {}),
        "wire": {
            "tx_hex": tx,
            "tx_sha256": _tx_hash(tx),
            "rx_hex": rx,
            "raw_hex": raw,
            "input": wire_input,
            "input_error": input_error,
        },
        "transaction": _transaction_snapshot(response_value),
        # 外部板结果保持协议原义，不能在缓存层自动改成“修正量”。
        "device": {"result": device_result},
        "local": local,
        "comparison": {
            "raw_delta_device_minus_local": _raw_delta(device_result, local_result),
            "direction_contract": "unverified",
            "judgment_allowed": False,
            "note": "设备字段与本地C字段的方向/语义尚未通过实测坐标契约确认，仅保存原始差值。",
        },
    }
    # 外部板证据独立于本地 C 对照。即使本地 C 失败，原始 TX/RX 和
    # 第三方板回复仍可作为独立参考样本保存和复核。
    record["external_board"] = _external_board_evidence(record)
    return record


def _index_item(record: Mapping[str, Any]) -> dict[str, Any]:
    view = _record_view(record)
    transaction = view.get("transaction") if isinstance(view.get("transaction"), Mapping) else {}
    wire = view.get("wire") if isinstance(view.get("wire"), Mapping) else {}
    device = view.get("device") if isinstance(view.get("device"), Mapping) else {}
    device_result = device.get("result") if isinstance(device.get("result"), Mapping) else {}
    local = view.get("local") if isinstance(view.get("local"), Mapping) else {}
    evidence = view["external_board"]
    wire_input = evidence.get("wire_input") if isinstance(evidence.get("wire_input"), Mapping) else None
    return {
        "record_id": view.get("record_id"),
        "created_at": view.get("created_at"),
        "source": view.get("source"),
        "success": transaction.get("success"),
        "stage": transaction.get("stage"),
        "error": transaction.get("error"),
        "range_m": device_result.get("range_m"),
        "local_status": local.get("status"),
        "tx_sha256": evidence.get("tx_sha256") or _tx_hash(wire.get("tx_hex")),
        "rx_sha256": evidence.get("rx_sha256"),
        "external_board_valid_sample": bool(evidence.get("valid_sample")),
        "evidence_class": evidence.get("evidence_class"),
        "chain_eligible": bool(evidence.get("chain_eligible")),
        "model": (wire_input or {}).get("model"),
        "wire_range_m": (wire_input or {}).get("range_m"),
    }


def _read_record(path: Path) -> dict[str, Any] | None:
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
        return value if isinstance(value, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _read_record_views_for_tx(tx_sha256: str) -> list[dict[str, Any]]:
    """按实际 52B 查询帧哈希读取全部历史事务，含成功和终态失败。"""
    records: list[dict[str, Any]] = []
    if not RECORDS_DIR.is_dir():
        return records
    for path in RECORDS_DIR.glob("*.json"):
        record = _read_record(path)
        if not record or not record.get("record_id"):
            continue
        view = _record_view(record)
        evidence = view.get("external_board") if isinstance(view.get("external_board"), Mapping) else {}
        if evidence.get("tx_sha256") == tx_sha256:
            records.append(view)
    records.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
    return records


def _rebuild_index() -> dict[str, Any]:
    """索引缺失/损坏时从原始记录重建；绝不删除现有 record 文件。"""
    records = []
    if RECORDS_DIR.is_dir():
        for path in RECORDS_DIR.glob("*.json"):
            record = _read_record(path)
            if record and record.get("record_id"):
                records.append(_index_item(record))
    records.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
    return {"schema_version": SCHEMA_VERSION, "updated_at": _utc_now(), "records": records}


def _read_index() -> dict[str, Any]:
    """读取 v2 索引；发现旧索引时只重建索引，不修改原始记录。"""
    if INDEX_PATH.is_file():
        value = _read_record(INDEX_PATH)
        if (
            value is not None
            and value.get("schema_version") == SCHEMA_VERSION
            and isinstance(value.get("records"), list)
        ):
            return value
    rebuilt = _rebuild_index()
    _write_json_atomic(INDEX_PATH, rebuilt)
    return rebuilt


def record_transaction(
    requested_params: Any,
    tx_hex: Any,
    response: Mapping[str, Any] | None,
    *,
    source: str = SOURCE_W515_N32,
    imported_at: str | None = None,
) -> dict[str, Any]:
    """追加已结束事务；不修改调用方的 response，缓存失败也不会改其结论。"""
    record = _build_record(requested_params, tx_hex, response, source=source, imported_at=imported_at)
    with _LOCK:
        record_path = RECORDS_DIR / f"{record['record_id']}.json"
        _write_json_atomic(record_path, record)
        index = _read_index()
        items = [item for item in index.get("records", []) if item.get("record_id") != record["record_id"]]
        items.insert(0, _index_item(record))
        _write_json_atomic(INDEX_PATH, {
            "schema_version": SCHEMA_VERSION,
            "updated_at": _utc_now(),
            "records": items,
        })
    return {"success": True, "record_id": record["record_id"], "path": str(record_path), "count": len(items)}


def cache_summary() -> dict[str, Any]:
    """缓存概览，读取不创建、不清理用户历史数据。"""
    with _LOCK:
        items = list(_read_index().get("records", []))
    success_count = sum(1 for item in items if item.get("success") is True)
    valid_samples = [item for item in items if item.get("external_board_valid_sample")]
    direct_samples = [item for item in valid_samples if item.get("evidence_class") == EVIDENCE_DIRECT_SERIAL]
    chain_samples = [item for item in valid_samples if item.get("evidence_class") == EVIDENCE_W515_N32]
    chain_cases: dict[str, int] = {}
    for item in chain_samples:
        tx_sha256 = item.get("tx_sha256")
        if isinstance(tx_sha256, str) and tx_sha256:
            chain_cases[tx_sha256] = chain_cases.get(tx_sha256, 0) + 1
    stable_case_count = sum(1 for count in chain_cases.values() if count >= REQUIRED_CHAIN_SAMPLES)
    return {
        "success": True,
        "schema_version": SCHEMA_VERSION,
        "storage_path": str(CACHE_DIR),
        "count": len(items),
        "success_count": success_count,
        "failure_count": len(items) - success_count,
        "latest": items[0] if items else None,
        "external_board_sample_count": len(valid_samples),
        "direct_serial_candidate_count": len(direct_samples),
        "w515_n32_chain_sample_count": len(chain_samples),
        "external_board_unique_query_count": len({item.get("tx_sha256") for item in valid_samples if item.get("tx_sha256")}),
        "w515_n32_unique_query_count": len(chain_cases),
        "stable_external_board_case_count": stable_case_count,
        "latest_w515_n32_chain": next((item for item in chain_samples), None),
    }


def list_records(limit: int = 20) -> dict[str, Any]:
    """列出最新摘要；完整原始帧由 get_record(record_id) 单独读取。

    列表额外返回外部板解析结果和帧长度，供上位机一次绘制缓存表。
    这里仍然只读本地 JSON；不会触发 BLE、W515、N32 或外部板通信。
    """
    try:
        take = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        take = 20
    with _LOCK:
        items = list(_read_index().get("records", []))
        listed: list[dict[str, Any]] = []
        for item in items[:take]:
            summary = dict(item)
            record_id = str(summary.get("record_id") or "")
            record = _read_record(RECORDS_DIR / f"{record_id}.json") if record_id else None
            if record is not None:
                view = _record_view(record)
                evidence = view.get("external_board") if isinstance(view.get("external_board"), Mapping) else {}
                wire = view.get("wire") if isinstance(view.get("wire"), Mapping) else {}
                result = evidence.get("result") if isinstance(evidence.get("result"), Mapping) else None
                summary["external_board_result"] = _json_value(result)
                summary["tx_byte_count"] = len(_hex_bytes(wire.get("tx_hex")))
                summary["rx_byte_count"] = len(_hex_bytes(wire.get("rx_hex")))
            else:
                # 索引仍可审计；原始文件缺失时不能伪造外板结果或帧长度。
                summary["external_board_result"] = None
                summary["tx_byte_count"] = 0
                summary["rx_byte_count"] = 0
            listed.append(summary)
    return {"success": True, "count": len(items), "items": listed}


def get_record(record_id: str) -> dict[str, Any]:
    """读取一条完整记录，并阻止 API record_id 路径穿越。"""
    if not isinstance(record_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,160}", record_id) is None:
        return {"success": False, "error": "非法缓存记录ID"}
    with _LOCK:
        record = _read_record(RECORDS_DIR / f"{record_id}.json")
    return {"success": True, "record": _record_view(record)} if record is not None else {"success": False, "error": "未找到该缓存记录"}


def _lookup_wire_input(params: Any = None, tx_hex: Any = None) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """把参数规范成唯一 52B 键；这里只编码/解码，不访问设备。"""
    from core import scope_protocol as protocol

    supplied_tx = _normalise_hex(tx_hex) if tx_hex is not None else ""
    requested = dict(params) if isinstance(params, Mapping) else None
    params_tx = ""
    if params is not None and requested is None:
        return None, {"error": "params 必须是对象", "input_source": "invalid"}
    if requested is not None:
        try:
            params_tx = _normalise_hex(protocol.build_ballistic_query(requested))
        except Exception as exc:
            return None, {"error": f"52字节查询帧编码失败: {exc}", "input_source": "params"}
    if tx_hex is not None and not supplied_tx:
        return None, {"error": "tx_hex 不是合法十六进制数据", "input_source": "tx_hex"}
    if supplied_tx and params_tx and _hex_bytes(supplied_tx) != _hex_bytes(params_tx):
        return None, {"error": "params 编码后的52字节帧与 tx_hex 不一致", "input_source": "mismatch"}

    tx = supplied_tx or params_tx
    if not tx:
        return None, {"error": "必须提供 params 或 tx_hex", "input_source": "missing"}
    wire_input, input_error = _wire_input(tx)
    if input_error or wire_input is None:
        return None, {
            "error": input_error or "无法恢复设备实际输入",
            "input_source": "tx_hex" if supplied_tx else "params",
            "tx_hex": tx,
        }
    ignored = sorted(str(key) for key in (requested or {}) if str(key) not in WIRE_INPUT_FIELDS)
    return wire_input, {
        "input_source": "tx_hex" if supplied_tx else "params",
        "tx_hex": tx,
        "tx_sha256": _tx_hash(tx),
        "ignored_requested_fields": ignored,
    }


def resolve_external_board(params: Any = None, tx_hex: Any = None) -> dict[str, Any]:
    """按精确 52B 帧读取外部板缓存；整个函数不发送任何设备命令。"""
    wire_input, lookup = _lookup_wire_input(params, tx_hex)
    if wire_input is None:
        return {"success": False, "cache_only": True, "device_io_performed": False, **lookup}

    tx_sha256 = str(lookup["tx_sha256"])
    with _LOCK:
        records = _read_record_views_for_tx(tx_sha256)
    valid_samples: list[dict[str, Any]] = []
    direct_samples: list[dict[str, Any]] = []
    chain_samples: list[dict[str, Any]] = []
    for record in records:
        evidence = record.get("external_board") if isinstance(record.get("external_board"), Mapping) else {}
        if not evidence.get("valid_sample"):
            continue
        valid_samples.append(record)
        if evidence.get("evidence_class") == EVIDENCE_DIRECT_SERIAL:
            direct_samples.append(record)
        elif evidence.get("evidence_class") == EVIDENCE_W515_N32:
            chain_samples.append(record)

    required_more = max(0, REQUIRED_CHAIN_SAMPLES - len(chain_samples))
    return {
        "success": True,
        "cache_only": True,
        "device_io_performed": False,
        "cache_key_contract": "仅按实际52字节查询帧SHA-256命中",
        "encoded_wire_fields": list(WIRE_INPUT_FIELDS),
        "wire_input": wire_input,
        "tx_hex": lookup["tx_hex"],
        "tx_sha256": tx_sha256,
        "input_source": lookup["input_source"],
        "ignored_requested_fields": lookup["ignored_requested_fields"],
        "record_count": len(records),
        "terminal_failure_count": sum(1 for item in records if not item.get("transaction", {}).get("success")),
        "external_board_sample_count": len(valid_samples),
        "direct_serial_candidate_count": len(direct_samples),
        "w515_n32_chain_sample_count": len(chain_samples),
        "cache_hit": bool(valid_samples),
        "shared_chain_cache_hit": bool(chain_samples),
        "external_board_fetch_required": not bool(valid_samples),
        "w515_n32_chain_fetch_required": not bool(chain_samples),
        "stable_external_board_reference": len(chain_samples) >= REQUIRED_CHAIN_SAMPLES,
        "stability_samples_required": required_more,
        "latest_external_board_sample": valid_samples[0] if valid_samples else None,
        "latest_w515_n32_chain_sample": chain_samples[0] if chain_samples else None,
        "raw_samples": records,
    }


def import_serial_capture(tx_hex: str, rx_hex: str, requested_params: Any = None) -> dict[str, Any]:
    """导入用户人工直连串口抓包，明确标识为非 BLE/N32 闭环证据。"""
    from core import scope_protocol as protocol

    tx = _normalise_hex(tx_hex)
    rx = _normalise_hex(rx_hex)
    query = protocol.parse_ballistic_query(_hex_bytes(tx))
    reply = next((frame for frame in protocol.find_frames(_hex_bytes(rx)) if frame.get("length") == 13 and frame.get("checksum_ok")), None)
    result = protocol.parse_ballistic_reply(reply["params"]) if reply else None
    if query is None:
        response: dict[str, Any] = {"success": False, "stage": "serial_capture_bad_query", "error": "人工导入的查询帧不是有效52字节弹道协议帧", "tx": tx, "rx": rx}
    elif result is None:
        response = {"success": False, "stage": "serial_capture_bad_reply", "error": "人工导入的回复帧不是有效23字节弹道协议帧", "tx": tx, "rx": rx}
    else:
        response = {"success": True, "stage": "serial_capture_import", "result": result, "tx": tx, "rx": rx}
    requested = dict(requested_params) if isinstance(requested_params, Mapping) else (query or {})
    return record_transaction(requested, tx, response, source="user_provided_serial_capture", imported_at=_utc_now())
