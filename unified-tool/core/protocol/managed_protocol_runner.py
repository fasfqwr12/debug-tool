"""
协议执行器：从设备协议配置读取并执行 function

职责：
- 读取 data/devices/*/protocols/commands.json
- 按 function 查找命令
- 生成请求帧
- 发送串口
- 收响应
- 按 response_frame/recv_params 解析
- normalize 成标准结果

API：
- run_protocol_function(device_id, function, params=None)
"""

from __future__ import annotations

import json
import logging
import struct
import ast
import operator
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _strip_i2_wave_meta_words(values: List[int], parsed: Dict[str, Any]) -> List[int]:
    if not isinstance(values, list) or len(values) <= 2:
        return values
    try:
        freq_raw = int(parsed.get("freq_raw") or 0)
        add_num_wave = int(parsed.get("add_num_wave") or 0)
    except Exception:
        return values
    if freq_raw > 0 and add_num_wave > 0 and values[0] == freq_raw and values[1] == add_num_wave:
        return values[2:]
    return values


def _device_root_candidates() -> List[Path]:
    """
    Return device protocol roots in priority order.

    Packaged builds keep editable protocol files next to the exe under
    data/devices.  PyInstaller also carries a bundled copy under _internal as
    a fallback.  Source checkout keeps the same data/devices layout at repo
    root.
    """
    current_root = Path(__file__).resolve().parent.parent.parent
    candidates: List[Path] = []
    if getattr(sys, "frozen", False):
        exe_root = Path(sys.executable).resolve().parent
        candidates.append(exe_root / "data" / "devices")
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass).resolve() / "data" / "devices")
    candidates.append(current_root / "data" / "devices")
    seen: set[str] = set()
    unique: List[Path] = []
    for path in candidates:
        key = str(path).lower()
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


# 设备协议根目录（兼容旧调用方；实际加载会按候选路径查找）
DEVICES_ROOT = _device_root_candidates()[0]


def _load_device_commands(device_id: str) -> Optional[Dict[str, Any]]:
    """
    加载设备的协议配置

    Args:
        device_id: 设备 ID，如 j5a10_f_1200m

    Returns:
        commands.json 内容，如果文件不存在返回 None
    """
    commands_path = None
    searched = []
    for root in _device_root_candidates():
        path = root / device_id / "protocols" / "commands.json"
        searched.append(str(path))
        if path.exists():
            commands_path = path
            break
    if commands_path is None:
        logger.warning("设备协议文件不存在: %s", " | ".join(searched))
        return None

    try:
        with open(commands_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"加载设备协议失败: {e}")
        return None


def _find_command_by_function(commands: Dict[str, Any], function: str) -> Optional[Dict[str, Any]]:
    """
    按 function 查找命令

    Args:
        commands: commands.json 内容
        function: 功能名，如 range_snapshot

    Returns:
        命令配置，如果找不到返回 None
    """
    if not commands or "commands" not in commands:
        return None

    for cmd_key, cmd_config in commands["commands"].items():
        if cmd_config.get("function") == function:
            return cmd_config

    return None


def _build_request_frame(cmd_config: Dict[str, Any], params: Optional[Dict[str, Any]] = None) -> bytes:
    """
    构建请求帧

    优先使用 request_hex，如果不存在则用 code + frame_format 组装

    Args:
        cmd_config: 命令配置
        params: 请求参数

    Returns:
        请求帧 bytes
    """
    params = params if isinstance(params, dict) else {}

    # 如果有 request_hex，以它为模板，然后按 send_params 覆盖动态字段
    if "request_hex" in cmd_config:
        hex_str = cmd_config["request_hex"]
        frame = bytearray(bytes.fromhex(hex_str.replace(" ", "")))
        for item in cmd_config.get("send_params") or []:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            if not name:
                continue
            value = params.get(name, item.get("default", 0))
            field_type = str(item.get("type") or "uint8").lower()
            offset = _cfg_int(item.get("offset"), -1)
            if offset < 0 and item.get("offset_hex") is not None:
                offset = _cfg_int(item.get("offset_hex"), -1)
            if offset < 0 or offset >= len(frame):
                raise ValueError(f"send_param {name} offset out of range")
            value_i = _cfg_int(value, 0)
            if field_type in ("uint8", "u8"):
                frame[offset] = value_i & 0xFF
            elif field_type in ("uint16_be", "u16be"):
                if offset + 2 > len(frame):
                    raise ValueError(f"send_param {name} uint16_be out of range")
                frame[offset] = (value_i >> 8) & 0xFF
                frame[offset + 1] = value_i & 0xFF
            elif field_type in ("uint16", "uint16_le", "u16", "u16le"):
                if offset + 2 > len(frame):
                    raise ValueError(f"send_param {name} uint16 out of range")
                frame[offset] = value_i & 0xFF
                frame[offset + 1] = (value_i >> 8) & 0xFF
            else:
                raise ValueError(f"不支持的 send_param 类型: {field_type}")
        checksum_cfg = cmd_config.get("request_checksum") or {}
        checksum = str(checksum_cfg.get("checksum") or "").strip().lower()
        if checksum == "xor":
            checksum_offset = _cfg_int(checksum_cfg.get("checksum_offset"), -1)
            start, end = _parse_sum_scope(checksum_cfg.get("checksum_scope"), checksum_offset - 1)
            if checksum_offset < 0 or checksum_offset >= len(frame) or end < start or end >= len(frame):
                raise ValueError("request xor checksum config out of range")
            calc = 0
            for b in frame[start:end + 1]:
                calc ^= b
            frame[checksum_offset] = calc & 0xFF
        elif checksum == "sum8":
            checksum_offset = _cfg_int(checksum_cfg.get("checksum_offset"), -1)
            start, end = _parse_sum_scope(checksum_cfg.get("checksum_scope"), checksum_offset - 1)
            if checksum_offset < 0 or checksum_offset >= len(frame) or end < start or end >= len(frame):
                raise ValueError("request sum8 checksum config out of range")
            frame[checksum_offset] = sum(frame[start:end + 1]) & 0xFF
        return bytes(frame)

    raise ValueError("协议配置缺少 request_hex，拒绝发送空请求")


def _parse_length_value(data: bytes, offset: int, field_type: str, endian: str = "") -> int:
    if offset < 0 or offset >= len(data):
        raise ValueError("length offset out of range")
    t = str(field_type or "uint16").lower()
    e = str(endian or "").lower()
    if t in ("uint8", "u8"):
        return int(data[offset])
    if offset + 2 > len(data):
        raise ValueError("length field incomplete")
    if t in ("uint16_be", "u16be") or (t in ("uint16", "u16") and e == "be"):
        return struct.unpack(">H", data[offset:offset + 2])[0]
    if t in ("uint16", "uint16_le", "u16", "u16le") or e in ("le", "little"):
        return struct.unpack("<H", data[offset:offset + 2])[0]
    return int(_parse_field_by_type(data, offset, field_type))


def _cfg_int(value: Any, default: int = 0) -> int:
    try:
        if isinstance(value, str):
            text = value.strip().lower()
            if text.startswith("0x"):
                return int(text, 16)
            return int(text)
        return int(value)
    except Exception:
        return int(default)


def _parse_sum_scope(scope: Any, default_end: int) -> tuple[int, int]:
    text = str(scope or "").strip()
    if ".." in text:
        left, right = text.split("..", 1)
        return max(0, _cfg_int(left, 0)), max(0, _cfg_int(right, default_end))
    if ":" in text:
        left, right = text.split(":", 1)
        start = max(0, _cfg_int(left, 0))
        # Python-style end is accepted here for convenience, but converted
        # to inclusive because firmware protocol docs use byte ranges.
        return start, max(start, _cfg_int(right, default_end + 1) - 1)
    return 0, max(0, default_end)


def _validate_response_candidate(candidate: bytes, response_frame: Dict[str, Any]) -> bool:
    if not candidate:
        return False

    marker_offset = response_frame.get("marker_offset")
    marker = response_frame.get("marker")
    if marker_offset is not None and marker is not None:
        off = _cfg_int(marker_offset, -1)
        marker_bytes = bytes.fromhex(str(marker).replace(" ", ""))
        if off < 0 or off + len(marker_bytes) > len(candidate) or candidate[off:off + len(marker_bytes)] != marker_bytes:
            return False

    status_offset = response_frame.get("status_offset")
    valid_status = response_frame.get("valid_status")
    if status_offset is not None and isinstance(valid_status, list):
        off = _cfg_int(status_offset, -1)
        allowed = {_cfg_int(v, -1) & 0xFF for v in valid_status}
        if off < 0 or off >= len(candidate) or candidate[off] not in allowed:
            return False

    checksum = str(response_frame.get("checksum") or "").strip().lower()
    if checksum == "sum8":
        checksum_offset = _cfg_int(response_frame.get("checksum_offset"), len(candidate) - 1)
        if checksum_offset < 0 or checksum_offset >= len(candidate):
            return False
        start, end = _parse_sum_scope(response_frame.get("checksum_scope"), checksum_offset - 1)
        if end < start or end >= len(candidate):
            return False
        calc = sum(candidate[start:end + 1]) & 0xFF
        if candidate[checksum_offset] != calc:
            return False
    elif checksum == "xor":
        checksum_offset = _cfg_int(response_frame.get("checksum_offset"), len(candidate) - 1)
        if checksum_offset < 0 or checksum_offset >= len(candidate):
            return False
        start, end = _parse_sum_scope(response_frame.get("checksum_scope"), checksum_offset - 1)
        if end < start or end >= len(candidate):
            return False
        calc = 0
        for b in candidate[start:end + 1]:
            calc ^= b
        if candidate[checksum_offset] != (calc & 0xFF):
            return False

    return True


def _response_type_values(response_frame: Dict[str, Any]) -> set[int]:
    raw = response_frame.get("types")
    if raw is None:
        raw = response_frame.get("type")
    if raw is None:
        return set()
    if not isinstance(raw, list):
        raw = [raw]
    values: set[int] = set()
    for item in raw:
        text = str(item).strip().lower().replace("0x", "")
        if not text:
            continue
        values.add(int(text, 16))
    return values


def _response_type_key(frame: bytes, response_frame: Dict[str, Any]) -> str:
    type_offset = response_frame.get("type_offset")
    if type_offset is None:
        return ""
    idx = _cfg_int(type_offset, -1)
    if idx < 0 or idx >= len(frame):
        return ""
    return f"{frame[idx]:02X}"


def _type_variant_config(base: Dict[str, Any], frame: bytes, response_frame: Dict[str, Any]) -> Dict[str, Any]:
    variant = dict(base or {})
    by_type = (base or {}).get("by_type") or {}
    type_key = _response_type_key(frame, response_frame)
    type_cfg = by_type.get(type_key) or by_type.get(type_key.lower()) or by_type.get(f"0x{type_key}") or by_type.get(f"0x{type_key.lower()}")
    if isinstance(type_cfg, dict):
        variant.update(type_cfg)
    return variant


def _typed_offset(config: Dict[str, Any], frame: bytes, response_frame: Dict[str, Any]) -> Any:
    by_type = (config or {}).get("offset_by_type") or {}
    type_key = _response_type_key(frame, response_frame)
    if type_key:
        for key in (type_key, type_key.lower(), f"0x{type_key}", f"0x{type_key.lower()}"):
            if key in by_type:
                return by_type[key]
    return (config or {}).get("offset")


def _align_response_frame(response: bytes, response_frame: Dict[str, Any], log_mismatch: bool = True) -> bytes:
    header = response_frame.get("header", "")
    if not header:
        return response
    header_bytes = bytes.fromhex(header.replace(" ", ""))
    if not header_bytes:
        return response
    type_offset = response_frame.get("type_offset")
    expected_type_values = _response_type_values(response_frame)
    tail = response_frame.get("tail", "")
    tail_bytes = bytes.fromhex(tail.replace(" ", "")) if tail else b""
    length_field = response_frame.get("length_field") or {}
    fixed_len = int(response_frame.get("fixed_len") or 0)
    endian = response_frame.get("endian", "")
    start = 0
    while True:
        idx = response.find(header_bytes, start)
        if idx < 0:
            if log_mismatch:
                logger.warning(
                    "未找到有效协议帧: header=%s scanned_from=%d raw_head=%s",
                    header_bytes.hex(),
                    start,
                    response[:min(len(response), 16)].hex(),
                )
            return b""
        frame = response[idx:]
        if expected_type_values and type_offset is not None:
            type_idx = int(type_offset)
            if len(frame) <= type_idx:
                return b""
            if frame[type_idx] not in expected_type_values:
                start = idx + 1
                continue
        if fixed_len > 0:
            if len(frame) < fixed_len:
                return b""
            candidate = frame[:fixed_len]
            if not _validate_response_candidate(candidate, response_frame):
                start = idx + 1
                continue
            if idx > 0:
                logger.debug("协议响应跳过前导字节: skipped=%d header=%s", idx, header_bytes.hex())
            return candidate
        if length_field:
            try:
                lf = _type_variant_config(length_field, frame, response_frame)
                off = int(lf.get("offset", 0))
                field_type = str(lf.get("type", "uint16"))
                count = _parse_length_value(frame, off, field_type, endian)
                elem_size = int(lf.get("element_size", 1))
                base_len = int(lf.get("base_len", 0))
                total_len = base_len + count * elem_size
            except Exception:
                start = idx + 1
                continue
            if total_len <= 0:
                start = idx + 1
                continue
            if len(frame) < total_len:
                return b""
            candidate = frame[:total_len]
            if tail_bytes and not candidate.endswith(tail_bytes):
                start = idx + 1
                continue
            if not _validate_response_candidate(candidate, response_frame):
                start = idx + 1
                continue
            if idx > 0:
                logger.debug("协议响应跳过前导字节: skipped=%d header=%s", idx, header_bytes.hex())
            return candidate
        if tail_bytes:
            tail_idx = frame.find(tail_bytes, len(header_bytes))
            if tail_idx < 0:
                return b""
            candidate = frame[:tail_idx + len(tail_bytes)]
            if not _validate_response_candidate(candidate, response_frame):
                start = idx + 1
                continue
            if idx > 0:
                logger.debug("协议响应跳过前导字节: skipped=%d header=%s", idx, header_bytes.hex())
            return candidate
        if idx > 0:
            logger.debug("协议响应跳过前导字节: skipped=%d header=%s", idx, header_bytes.hex())
        if not _validate_response_candidate(frame, response_frame):
            start = idx + 1
            continue
        return frame


def _make_response_parse_func(cmd_config: Dict[str, Any]):
    response_frame = cmd_config.get("response_frame") or {}
    if not response_frame:
        return None

    def _parse(data: bytes):
        frame = _align_response_frame(bytes(data or b""), response_frame, log_mismatch=False)
        return frame or None

    return _parse


def _parse_response_frame(
    response: bytes,
    cmd_config: Dict[str, Any]
) -> Dict[str, Any]:
    """
    解析响应帧

    Args:
        response: 串口响应 bytes
        cmd_config: 命令配置

    Returns:
        解析后的字段字典
    """
    result = {}

    response_frame = cmd_config.get("response_frame")
    if not response_frame:
        return result

    response = _align_response_frame(response, response_frame)
    if not response:
        return result

    # 解析 recv_params
    recv_params = cmd_config.get("recv_params", [])
    for param in recv_params:
        name = param.get("name")
        param_type = param.get("type")
        optional = param.get("optional", False)
        offset = _typed_offset(param, response, response_frame)

        if offset is None or param_type is None:
            continue

        try:
            value = _parse_field_by_type(response, offset, param_type)
            result[name] = value
        except Exception as e:
            if not optional:
                logger.warning(f"解析字段 {name} 失败: {e}")
            result[name] = None

    # 解析 arrays（波形等）
    arrays = cmd_config.get("arrays", [])
    for array_config in arrays:
        name = array_config.get("name")
        count_field = array_config.get("count")
        array_type = array_config.get("type")
        encoding = array_config.get("encoding")
        output = array_config.get("output")
        offset = _typed_offset(array_config, response, response_frame)

        if offset is None or array_type is None or count_field is None:
            continue

        # 从已解析的字段中获取 count
        count = result.get(count_field, 0)
        if count is None or count <= 0:
            continue

        try:
            if encoding == "u16be_b64":
                # 解析 u16be 数组并转为 base64
                values = []
                for i in range(count):
                    idx = offset + i * 2
                    if idx + 2 > len(response):
                        break
                    val = struct.unpack(">H", response[idx:idx+2])[0]
                    values.append(val)
                values = _strip_i2_wave_meta_words(values, result)
                if len(values) != count:
                    result[count_field] = len(values)
                # 转 base64
                import base64
                wave_bytes = struct.pack(f">{len(values)}H", *values)
                wave_b64 = base64.b64encode(wave_bytes).decode("ascii")
                result[output] = wave_b64
            else:
                logger.warning(f"不支持的编码: {encoding}")
        except Exception as e:
            logger.error(f"解析数组 {name} 失败: {e}")

    return result


def _parse_field_by_type(data: bytes, offset: int, field_type: str) -> Any:
    """
    按 offset 和类型解析字段

    Args:
        data: 原始数据
        offset: 偏移
        field_type: 类型，如 uint8, uint16_be, int16_be, uint16

    Returns:
        解析后的值
    """
    if field_type == "uint8":
        return data[offset]
    elif field_type == "uint16":
        return struct.unpack("<H", data[offset:offset+2])[0]
    elif field_type == "uint16_be":
        return struct.unpack(">H", data[offset:offset+2])[0]
    elif field_type == "uint32":
        return struct.unpack("<I", data[offset:offset+4])[0]
    elif field_type == "uint32_be":
        return struct.unpack(">I", data[offset:offset+4])[0]
    elif field_type == "int16_be":
        return struct.unpack(">h", data[offset:offset+2])[0]
    elif field_type == "string16":
        # 16字节字符串
        end = offset + 16
        return data[offset:end].decode("ascii", errors="ignore").strip("\x00")
    else:
        raise ValueError(f"不支持的类型: {field_type}")


_SAFE_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
_SAFE_CMP_OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
}


def _split_ternary(expr: str) -> Optional[tuple[str, str, str]]:
    quote = ""
    depth = 0
    q_idx = -1
    for i, ch in enumerate(expr):
        if quote:
            if ch == quote and (i == 0 or expr[i - 1] != "\\"):
                quote = ""
            continue
        if ch in ("'", '"'):
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif ch == "?" and depth == 0:
            q_idx = i
            break
    if q_idx < 0:
        return None
    quote = ""
    depth = 0
    for i in range(q_idx + 1, len(expr)):
        ch = expr[i]
        if quote:
            if ch == quote and expr[i - 1] != "\\":
                quote = ""
            continue
        if ch in ("'", '"'):
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif ch == ":" and depth == 0:
            return expr[:q_idx].strip(), expr[q_idx + 1:i].strip(), expr[i + 1:].strip()
    return None


def _eval_ast_expr(node: ast.AST, values: Dict[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_ast_expr(node.body, values)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in ("true", "True"):
            return True
        if node.id in ("false", "False"):
            return False
        if node.id in ("null", "None"):
            return None
        return values.get(node.id)
    if isinstance(node, ast.UnaryOp):
        val = _eval_ast_expr(node.operand, values)
        if isinstance(node.op, ast.Not):
            return not bool(val)
        if isinstance(node.op, ast.USub):
            return -val
        if isinstance(node.op, ast.UAdd):
            return +val
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            for item in node.values:
                if not bool(_eval_ast_expr(item, values)):
                    return False
            return True
        if isinstance(node.op, ast.Or):
            for item in node.values:
                if bool(_eval_ast_expr(item, values)):
                    return True
            return False
    if isinstance(node, ast.BinOp):
        op = _SAFE_BIN_OPS.get(type(node.op))
        if not op:
            raise ValueError("unsupported operator")
        left = _eval_ast_expr(node.left, values)
        right = _eval_ast_expr(node.right, values)
        if left is None or right is None:
            return None
        return op(left, right)
    if isinstance(node, ast.Compare):
        left = _eval_ast_expr(node.left, values)
        for op_node, comparator in zip(node.ops, node.comparators):
            right = _eval_ast_expr(comparator, values)
            op = _SAFE_CMP_OPS.get(type(op_node))
            if not op:
                raise ValueError("unsupported comparator")
            if left is None or right is None or not op(left, right):
                return False
            left = right
        return True
    raise ValueError("unsupported expression")


def _eval_normalize_expr(expr: str, values: Dict[str, Any]) -> Any:
    text = str(expr or "").strip()
    if not text:
        return ""
    ternary = _split_ternary(text)
    if ternary:
        cond, yes_expr, no_expr = ternary
        return _eval_normalize_expr(yes_expr if bool(_eval_normalize_expr(cond, values)) else no_expr, values)
    if text in values:
        return values[text]
    py_expr = text.replace("&&", " and ").replace("||", " or ")
    try:
        tree = ast.parse(py_expr, mode="eval")
        return _eval_ast_expr(tree, values)
    except Exception:
        return text


def _normalize_result(
    parsed: Dict[str, Any],
    cmd_config: Dict[str, Any]
) -> Dict[str, Any]:
    """
    归一化结果，应用 normalize 规则

    Args:
        parsed: 解析后的字段
        cmd_config: 命令配置

    Returns:
        归一化后的结果
    """
    normalize = cmd_config.get("normalize", {})
    if not normalize:
        return parsed

    result = dict(parsed)

    # 应用归一化规则
    for key, expr in normalize.items():
        if isinstance(expr, str):
            try:
                result[key] = _eval_normalize_expr(expr, result)
            except Exception as e:
                logger.warning(f"归一化表达式解析失败 {key}={expr}: {e}")
                result[key] = None
        else:
            result[key] = expr

    return result


_DEVICE_INFO_CACHE = {}  # {device_id: device_info_dict}


def _get_or_fetch_device_info(device_id: str, serial_write_read_func: callable) -> Optional[Dict[str, Any]]:
    """
    获取或缓存设备信息

    Args:
        device_id: 设备 ID
        serial_write_read_func: 串口读写函数

    Returns:
        设备信息字典
    """
    if device_id in _DEVICE_INFO_CACHE:
        return _DEVICE_INFO_CACHE[device_id]

    commands = _load_device_commands(device_id)
    if not commands:
        return None

    cmd_config = _find_command_by_function(commands, "device_info")
    if not cmd_config:
        return None
    if not cmd_config.get("request_hex") or not cmd_config.get("response_frame"):
        return None

    try:
        request = _build_request_frame(cmd_config, {})
        response = serial_write_read_func(request)
        parsed = _parse_response_frame(response, cmd_config)
        _DEVICE_INFO_CACHE[device_id] = parsed
        return parsed
    except Exception as e:
        logger.error(f"获取设备信息失败: {e}")
        return None


def run_protocol_function(
    device_id: str,
    function: str,
    params: Optional[Dict[str, Any]] = None,
    serial_write_read_func: Optional[callable] = None,
    auto_bind_device_info: bool = True
) -> Dict[str, Any]:
    """
    执行协议功能

    Args:
        device_id: 设备 ID，如 j5a10_f_1200m
        function: 功能名，如 range_snapshot
        params: 请求参数
        serial_write_read_func: 串口读写函数签名 (tx: bytes) -> rx: bytes
        auto_bind_device_info: 是否自动绑定设备信息

    Returns:
        标准结果字典
    """
    if serial_write_read_func is None:
        return {
            "success": False,
            "error": "serial_write_read_func 未提供"
        }

    # 加载设备协议
    commands = _load_device_commands(device_id)
    if not commands:
        return {
            "success": False,
            "error": f"设备 {device_id} 协议配置不存在"
        }

    # 查找命令
    cmd_config = _find_command_by_function(commands, function)
    if not cmd_config:
        return {
            "success": False,
            "error": f"设备 {device_id} 不支持功能 {function}"
        }

    # 自动获取设备信息（如果需要）
    device_info = None
    if auto_bind_device_info and function != "device_info":
        device_info = _get_or_fetch_device_info(device_id, serial_write_read_func)

    try:
        # 构建请求帧
        request = _build_request_frame(cmd_config, params)

        # 发送串口
        parse_func = _make_response_parse_func(cmd_config)
        try:
            response = serial_write_read_func(request, cmd_config=cmd_config, parse_func=parse_func)
        except TypeError:
            try:
                response = serial_write_read_func(request, parse_func)
            except TypeError:
                response = serial_write_read_func(request)
        response = response or b""

        # 解析响应
        parsed = _parse_response_frame(response, cmd_config)
        if cmd_config.get("response_frame") and not parsed:
            return {
                "success": False,
                "function": function,
                "device_id": device_id,
                "result": {},
                "raw_request": request.hex(),
                "raw_response": response.hex(),
                "error": "未解析到有效协议帧"
            }

        # 归一化
        normalized = _normalize_result(parsed, cmd_config)

        # 绑定设备信息
        if device_info:
            normalized["device_model"] = device_info.get("device_model")
            normalized["mcu_uid"] = device_info.get("mcu_uid")
            normalized["hardware_version"] = device_info.get("hardware_version")
            normalized["software_version"] = device_info.get("software_version")
            normalized["firmware_fingerprint"] = device_info.get("app_crc")

        return {
            "success": True,
            "function": function,
            "device_id": device_id,
            "result": normalized,
            "raw_request": request.hex(),
            "raw_response": response.hex(),
            "device_info": device_info
        }
    except Exception as e:
        logger.error(f"执行协议功能失败: {e}", exc_info=True)
        return {
            "success": False,
            "error": str(e)
        }
