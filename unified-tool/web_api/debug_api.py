"""
Source wrapper for `web_api/debug_api.py` with A3 mixed-stream handling.
"""

from __future__ import annotations

import importlib.util
import itertools
import base64
import json
import binascii
import os
import queue
import random
import traceback
import sys
import threading
import time
from collections import deque
from pathlib import Path

from core.serial_manager import serial_manager
from ws_bus import ws_broadcast


RAW_PUSH_FLUSH_INTERVAL = 0.05
RAW_PUSH_MAX_PENDING_LINES = 256
RAW_PUSH_MAX_PENDING_CHARS = 16 * 1024
RAW_PUSH_EVENT_CHARS = 8 * 1024
TX_SEND_MAX_PENDING = 128
DEBUG_LOG_HISTORY_MAX = 300
_UPGRADE_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "upgrade_settings.json"

_DEBUG_SEND_SEQ = itertools.count(1)


def _upgrade_load_config() -> dict:
    try:
        if _UPGRADE_CONFIG_PATH.exists():
            return json.loads(_UPGRADE_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _upgrade_save_config(data: dict) -> None:
    try:
        _UPGRADE_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        _UPGRADE_CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        try:
            _runtime.logger.warning(f"[升级] 保存配置失败: {e}")
        except Exception:
            pass


def _safe_debug_send_log(message: str):
    try:
        _runtime.logger.warning(message)
    except Exception:
        pass


def _load_runtime_debug_module():
    here = Path(__file__).resolve()
    candidates = [
        here.parents[1] / "runtime" / "web_api" / "debug_api.pyc",
        here.parents[2] / "runtime" / "web_api" / "debug_api.pyc",
    ]
    runtime_pyc = next((path for path in candidates if path.exists()), None)
    if runtime_pyc is None:
        tried = ", ".join(str(path) for path in candidates)
        raise ImportError(f"Unable to load runtime debug_api module. Tried: {tried}")

    spec = importlib.util.spec_from_file_location("web_api._runtime_debug_api", runtime_pyc)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to create spec for runtime debug_api: {runtime_pyc}")

    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_runtime = _load_runtime_debug_module()


def _set_raw_debug_exclusive(enabled: bool):
    setattr(serial_manager, "_raw_debug_exclusive", bool(enabled))


def _ensure_raw_push_state(self):
    if not hasattr(self, "_push_buffer") or self._push_buffer is None:
        self._push_buffer = []
    if not hasattr(self, "_push_buffer_chars") or self._push_buffer_chars is None:
        self._push_buffer_chars = 0
    if not hasattr(self, "_push_lock") or self._push_lock is None:
        self._push_lock = threading.Lock()
    if not hasattr(self, "_push_timer"):
        self._push_timer = None
    if not hasattr(self, "_log_history") or self._log_history is None:
        self._log_history = []
    if not hasattr(self, "_max_log") or not self._max_log:
        # Raw RX/TX history can explode when waveform hex is mirrored line-by-line.
        # Keep only a short rolling window in process memory; full data already
        # lands in the dedicated sqlite debug database when measuring.
        self._max_log = DEBUG_LOG_HISTORY_MAX


def _ensure_tx_send_state(self):
    if not hasattr(self, "_tx_send_queue") or self._tx_send_queue is None:
        self._tx_send_queue = deque()
    if not hasattr(self, "_tx_send_cond") or self._tx_send_cond is None:
        self._tx_send_cond = threading.Condition()
    if not hasattr(self, "_tx_send_stop"):
        self._tx_send_stop = False
    worker = getattr(self, "_tx_send_worker", None)
    if worker is None or not worker.is_alive():
        self._tx_send_stop = False
        worker = threading.Thread(target=_tx_send_worker_loop, args=(self,), daemon=True)
        self._tx_send_worker = worker
        worker.start()


def _is_debug_send_connected(self) -> bool:
    if serial_manager.is_connected():
        return True
    return getattr(self, "_connection_type", None) == "wifi" and bool(getattr(self, "_connection", None))


def _normalize_send_bytes(data: str, is_hex: bool) -> bytes:
    if is_hex:
        cleaned = data.replace(" ", "").replace(",", "")
        return bytes.fromhex(cleaned)
    return data.encode("utf-8")


def _format_send_hex(send_bytes: bytes) -> str:
    return " ".join(f"{byte_val:02X}" for byte_val in send_bytes)


def _append_tx_history(self, hex_str: str, text: str):
    _ensure_raw_push_state(self)
    self._log_history.append(
        {
            "type": "tx",
            "hex": hex_str,
            "text": text,
            "time": time.strftime("%H:%M:%S"),
        }
    )
    if len(self._log_history) > self._max_log:
        self._log_history = self._log_history[-self._max_log :]


def _perform_debug_send_now(self, send_bytes: bytes, original_text: str):
    if not _is_debug_send_connected(self):
        return {"success": False, "message": "未连接"}

    try:
        if getattr(self, "_connection_type", None) == "wifi" and getattr(self, "_connection", None):
            success = self._connection.write(send_bytes)
        else:
            success = serial_manager.write(send_bytes)

        if not success:
            return {"success": False, "message": "发送失败"}

        hex_str = _format_send_hex(send_bytes)
        _append_tx_history(self, hex_str, original_text)
        return {"success": True, "hex": hex_str}
    except Exception as e:
        _runtime.logger.error(f"发送错误: {e}")
        return {"success": False, "message": str(e)}


def _clear_pending_tx_queue(self, reason: str):
    cond = getattr(self, "_tx_send_cond", None)
    queue_ref = getattr(self, "_tx_send_queue", None)
    if cond is None or queue_ref is None:
        return

    dropped = 0
    with cond:
        dropped = len(queue_ref)
        queue_ref.clear()
        cond.notify_all()

    if dropped:
        _safe_debug_send_log(f"[debug_send_trace] cleared_pending count={dropped} reason={reason}")


def _wait_rx_frame_complete(self, timeout: float = 2.0):
    """Block until the RX frame parser returns to 'search' mode, meaning the
    response frame has been fully received and parsed.  Prevents sending a
    new command while a large frame (e.g. A3 waveform) is still in-flight."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = getattr(self, "_a3_stream_state", None)
        if state is None or state.get("mode") == "search":
            return
        time.sleep(0.01)
    _runtime.logger.warning(
        f"[tx_wait] RX frame still in '{state.get('mode')}' after {timeout}s, proceeding anyway"
    )


def _tx_send_worker_loop(self):
    while True:
        with self._tx_send_cond:
            while not self._tx_send_stop and not self._tx_send_queue:
                self._tx_send_cond.wait()
            if self._tx_send_stop:
                return
            item = self._tx_send_queue.popleft()
            pending_after_pop = len(self._tx_send_queue)

        result = _perform_debug_send_now(self, item["send_bytes"], item["original_text"])
        _safe_debug_send_log(
            f"[debug_send_trace] seq={item['seq']} source={item['source']} "
            f"dispatched={result} pending_after={pending_after_pop}"
        )

        # Wait until RX frame parser returns to "search" mode before sending next
        # command, preventing FB/A3 frame interleaving that desyncs the parser.
        _wait_rx_frame_complete(self, timeout=2.0)


def _ensure_a3_stream_state(self):
    state = getattr(self, "_a3_stream_state", None)
    if state is None:
        state = {
            # Only A3 gets structured parsing in DebugPro.
            # Everything else stays in the raw RX path.
            "mode": "search",
            "pending_header": bytearray(),
            "frame_cmd": None,
            "frame_bytes": bytearray(),
            "payload_len": None,
            "expected_frame_bytes": 0,
            "pending_log_bytes": bytearray(),
            "skip_log_until_eol": False,
        }
        self._a3_stream_state = state
    if not hasattr(self, "_line_buffer") or self._line_buffer is None:
        self._line_buffer = bytearray()
    if not hasattr(self, "_binary_buffer") or self._binary_buffer is None:
        self._binary_buffer = bytearray()
    return state


def _append_ascii_bytes(self, data: bytes):
    if not data:
        return
    self._line_buffer.extend(data)
    while True:
        newline_pos = self._line_buffer.find(b"\n")
        if newline_pos == -1:
            break
        line = bytes(self._line_buffer[: newline_pos + 1])
        del self._line_buffer[: newline_pos + 1]
        if line:
            self._queue_push_line(line)

    if len(self._line_buffer) > 4096:
        self._queue_push_line(bytes(self._line_buffer))
        self._line_buffer.clear()


def _flush_line_buffer(self):
    if not hasattr(self, "_line_buffer") or not self._line_buffer:
        return
    self._queue_push_line(bytes(self._line_buffer))
    self._line_buffer.clear()


def _append_raw_binary_bytes(self, data: bytes):
    if not data:
        return
    # Non-A3 binary chunks are preserved as raw HEX for the debug terminal.
    _flush_line_buffer(self)
    self._binary_buffer.extend(data)


def _flush_binary_buffer(self):
    if not hasattr(self, "_binary_buffer") or not self._binary_buffer:
        return
    # Keep terminal semantics: raw binary becomes one HEX line in debug_rx_batch.
    hex_str = bytes(self._binary_buffer).hex(" ").upper()
    _enqueue_rx_text(self, hex_str, hex_str)
    self._binary_buffer.clear()


def _append_search_byte(self, byte_val: int):
    if _is_printable_ascii_byte(byte_val):
        _flush_binary_buffer(self)
        _append_ascii_bytes(self, bytes([byte_val]))
    else:
        _append_raw_binary_bytes(self, bytes([byte_val]))


def _is_printable_ascii_byte(byte_val: int) -> bool:
    return 0x20 <= byte_val <= 0x7E or byte_val in (0x09, 0x0A, 0x0D)


def _decode_line_text(line_data: bytes) -> str:
    try:
        text = line_data.decode("gbk")
    except Exception:
        try:
            text = line_data.decode("utf-8", errors="replace")
        except Exception:
            return line_data.hex(" ").upper()

    # Keep terminal semantics but avoid carrying embedded CR/LF inside one item.
    text = "".join(ch for ch in text if ch.isprintable() or ch == " ")
    return text if text else line_data.hex(" ").upper()


def _build_ws_items(entries: list[dict]) -> list[dict]:
    if not entries:
        return []

    ws_items = []
    chunk_lines = []
    chunk_chars = 0
    chunk_time = None

    def flush_chunk():
        nonlocal chunk_lines, chunk_chars, chunk_time
        if chunk_lines:
            ws_items.append({"text": "\n".join(chunk_lines), "time": chunk_time})
            chunk_lines = []
            chunk_chars = 0
            chunk_time = None

    for entry in entries:
        text = entry.get("text") or ""
        if not text:
            continue

        # Entries with hex field (protocol frames) are emitted as separate items
        # so the frontend HEX toggle can distinguish them from plain text logs.
        hex_val = entry.get("hex")
        if hex_val:
            flush_chunk()
            ws_items.append({"text": text, "hex": hex_val, "time": entry.get("time")})
            continue

        added_chars = len(text) + (1 if chunk_lines else 0)
        if chunk_lines and chunk_chars + added_chars > RAW_PUSH_EVENT_CHARS:
            flush_chunk()
            chunk_lines = [text]
            chunk_chars = len(text)
            chunk_time = entry.get("time")
            continue

        chunk_lines.append(text)
        chunk_chars += added_chars
        chunk_time = entry.get("time")

    flush_chunk()

    return ws_items


def _enqueue_rx_text(self, text: str, hex_str: str = ""):
    _ensure_raw_push_state(self)
    entry = {
        "text": text,
        "time": time.strftime("%H:%M:%S"),
    }
    if hex_str:
        entry["hex"] = hex_str

    self._log_history.append({"type": "rx", **entry})
    if len(self._log_history) > self._max_log:
        self._log_history = self._log_history[-self._max_log :]

    timer_to_start = None
    timer_to_cancel = None
    should_flush_now = False

    with self._push_lock:
        self._push_buffer.append(entry)
        self._push_buffer_chars += len(text) + 1

        over_limit = (
            len(self._push_buffer) >= RAW_PUSH_MAX_PENDING_LINES
            or self._push_buffer_chars >= RAW_PUSH_MAX_PENDING_CHARS
        )
        if over_limit:
            timer_to_cancel = self._push_timer
            self._push_timer = None
            should_flush_now = True
        elif self._push_timer is None:
            timer_to_start = threading.Timer(RAW_PUSH_FLUSH_INTERVAL, self._flush_push_buffer)
            timer_to_start.daemon = True
            self._push_timer = timer_to_start

    if timer_to_start is not None:
        timer_to_start.start()

    if timer_to_cancel is not None:
        timer_to_cancel.cancel()

    if should_flush_now:
        self._flush_push_buffer()


def _patched_queue_push_line(self, line_data: bytes):
    text = _decode_line_text(line_data)
    # Keep the original bytes with every terminal line.  The frontend HEX
    # toggle must render the real UART/BLE bytes, even when those bytes happen
    # to be printable ASCII such as 0x22 0x33 (`"3`).
    _enqueue_rx_text(self, text, line_data.hex(" ").upper())


def _patched_flush_push_buffer(self):
    _ensure_raw_push_state(self)

    with self._push_lock:
        self._push_timer = None
        if not self._push_buffer:
            self._push_buffer_chars = 0
            return

        entries = self._push_buffer
        self._push_buffer = []
        self._push_buffer_chars = 0

    try:
        ws_items = _build_ws_items(entries)
        if ws_items:
            ws_broadcast("debug_rx_batch", {"items": ws_items})
    except Exception as e:
        _runtime.logger.debug(f"WebSocket 推送失败: {e}")


def _classify_log_candidate(data: bytes):
    if not data or data[0] != 0x5B:
        return {"state": "binary"}

    for byte_val in data[1:]:
        if not _is_printable_ascii_byte(byte_val):
            return {"state": "binary"}

    text = data.decode("ascii", errors="ignore")
    close_idx = text.find("]")
    if close_idx == -1:
        return {"state": "binary"} if len(data) > 24 else {"state": "pending"}

    tag = text[1:close_idx]
    if not tag or len(tag) > 16:
        return {"state": "binary"}
    if not all(ch.isalnum() or ch in "_:#-" for ch in tag):
        return {"state": "binary"}
    if close_idx == len(text) - 1:
        return {"state": "pending"}

    next_byte = data[close_idx + 1]
    is_ascii_continuation = (
        next_byte in (0x20, 0x09, 0x0A, 0x0D) or 0x21 <= next_byte <= 0x7E
    )
    if not is_ascii_continuation:
        return {"state": "binary"}

    return {"state": "log", "line_ended": next_byte in (0x0A, 0x0D)}


def _reset_frame_state(self):
    state = _ensure_a3_stream_state(self)
    state["mode"] = "search"
    state["pending_header"].clear()
    state["frame_cmd"] = None
    state["frame_bytes"].clear()
    state["payload_len"] = None
    state["expected_frame_bytes"] = 0
    state["pending_log_bytes"].clear()
    state["skip_log_until_eol"] = False


def _validate_a3_frame(frame_bytes: bytes) -> bool:
    if len(frame_bytes) < 8:
        return False
    payload_len = frame_bytes[3] | (frame_bytes[4] << 8)
    if len(frame_bytes) != payload_len + 8:
        return False
    if frame_bytes[-2:] != b"\xBB\xFF":
        return False
    recv_xor = frame_bytes[-3]
    calc_xor = 0
    for byte_val in frame_bytes[2:-3]:
        calc_xor ^= byte_val
    return (calc_xor & 0xFF) == recv_xor


def _validate_f8_frame(frame_bytes: bytes) -> bool:
    if len(frame_bytes) != 15:
        return False
    if frame_bytes[0:3] != b"\xAA\xFE\xF8" or frame_bytes[3] != 8:
        return False
    if frame_bytes[-2:] != b"\xBB\xFF":
        return False
    recv_xor = frame_bytes[-3]
    calc_xor = 0
    for byte_val in frame_bytes[2:-3]:
        calc_xor ^= byte_val
    return (calc_xor & 0xFF) == recv_xor


def _validate_fa_frame(frame_bytes: bytes) -> bool:
    if len(frame_bytes) != 11:
        return False
    if frame_bytes[0:3] != b"\xAA\xFE\xFA" or frame_bytes[3] != 4:
        return False
    if frame_bytes[-2:] != b"\xBB\xFF":
        return False
    recv_xor = frame_bytes[-3]
    calc_xor = 0
    for byte_val in frame_bytes[2:-3]:
        calc_xor ^= byte_val
    return (calc_xor & 0xFF) == recv_xor


def _emit_raw_frame(self, frame_bytes: bytes):
    _flush_binary_buffer(self)
    _flush_line_buffer(self)
    hex_str = frame_bytes.hex(" ").upper()
    _enqueue_rx_text(self, hex_str, hex_str)


def _emit_a3_waveform(self, frame_bytes: bytes):
    # A3 is the only command with a structured side-channel for DebugPro.
    _flush_binary_buffer(self)
    _flush_line_buffer(self)
    payload_len = frame_bytes[3] | (frame_bytes[4] << 8)
    status = frame_bytes[5]
    count = (payload_len - 1) // 4

    inner = []
    outer = []
    inner_offset = 6
    outer_offset = inner_offset + count * 2

    for _ in range(count):
        inner.append(frame_bytes[inner_offset] | (frame_bytes[inner_offset + 1] << 8))
        outer.append(frame_bytes[outer_offset] | (frame_bytes[outer_offset + 1] << 8))
        inner_offset += 2
        outer_offset += 2

    ws_broadcast(
        "wave_a3",
        {
            "status": status,
            "count": count,
            "inner": inner,
            "outer": outer,
            "hex": frame_bytes.hex(" ").upper(),
        },
    )


def _replay_search_bytes(self, data: bytes):
    for byte_val in data:
        _consume_search_byte(self, byte_val)


def _consume_search_byte(self, byte_val: int):
    state = _ensure_a3_stream_state(self)
    # A3 uses structured waveform parsing; F8 is kept as a complete raw frame
    # so the toolbar can decode bias calibration progress.
    headers = (b"\xAA\xFE\xA3", b"\xAA\xFE\xF8", b"\xAA\xFE\xFA")
    pending = state["pending_header"]

    if not pending:
        if byte_val == 0xAA:
            pending.append(byte_val)
        else:
            _append_search_byte(self, byte_val)
        return

    candidate = bytes(pending) + bytes([byte_val])
    matches = [h for h in headers if h.startswith(candidate)]
    if matches:
        pending.append(byte_val)
        exact = next((h for h in matches if len(h) == len(pending)), None)
        if exact is not None:
            _flush_binary_buffer(self)
            _flush_line_buffer(self)
            state["mode"] = "frame"
            state["frame_cmd"] = exact[2]
            state["frame_bytes"] = bytearray(exact)
            state["payload_len"] = None
            if exact[2] == 0xF8:
                state["expected_frame_bytes"] = 15
            elif exact[2] == 0xFA:
                state["expected_frame_bytes"] = 11
            else:
                state["expected_frame_bytes"] = 0
            state["pending_log_bytes"].clear()
            state["skip_log_until_eol"] = False
            pending.clear()
        return

    retry = bytes(pending) + bytes([byte_val])
    pending.clear()
    _append_raw_binary_bytes(self, retry)


def _consume_frame_binary_byte(self, byte_val: int):
    state = _ensure_a3_stream_state(self)
    frame_bytes = state["frame_bytes"]
    frame_bytes.append(byte_val)

    if state.get("frame_cmd") == 0xF8:
        if len(frame_bytes) == 15:
            frame = bytes(frame_bytes)
            if _validate_f8_frame(frame):
                _emit_raw_frame(self, frame)
                _reset_frame_state(self)
                return

            replay = bytes(frame[1:])
            _reset_frame_state(self)
            _replay_search_bytes(self, replay)
        return

    if state.get("frame_cmd") == 0xFA:
        if len(frame_bytes) == 11:
            frame = bytes(frame_bytes)
            if _validate_fa_frame(frame):
                _emit_raw_frame(self, frame)
                _reset_frame_state(self)
                return

            replay = bytes(frame[1:])
            _reset_frame_state(self)
            _replay_search_bytes(self, replay)
        return

    if len(frame_bytes) == 5 and state["payload_len"] is None:
        payload_len = frame_bytes[3] | (frame_bytes[4] << 8)
        state["payload_len"] = payload_len
        state["expected_frame_bytes"] = payload_len + 8
        if payload_len < 1 or payload_len > 4096:
            replay = bytes(frame_bytes[1:])
            _reset_frame_state(self)
            _replay_search_bytes(self, replay)
            return

    if state["expected_frame_bytes"] and len(frame_bytes) == state["expected_frame_bytes"]:
        frame = bytes(frame_bytes)
        if _validate_a3_frame(frame):
            _emit_a3_waveform(self, frame)
            _reset_frame_state(self)
            return

        replay = bytes(frame[1:])
        _reset_frame_state(self)
        _replay_search_bytes(self, replay)


def _consume_frame_byte(self, byte_val: int):
    state = _ensure_a3_stream_state(self)

    if state.get("frame_cmd") in (0xF8, 0xFA):
        _consume_frame_binary_byte(self, byte_val)
        return

    if state["skip_log_until_eol"]:
        _append_ascii_bytes(self, bytes([byte_val]))
        if byte_val in (0x0A, 0x0D):
            state["skip_log_until_eol"] = False
        return

    pending_log = state["pending_log_bytes"]
    if pending_log:
        pending_log.append(byte_val)
        decision = _classify_log_candidate(bytes(pending_log))
        if decision["state"] == "pending":
            return
        if decision["state"] == "log":
            captured = bytes(pending_log)
            pending_log.clear()
            _append_ascii_bytes(self, captured)
            if not decision.get("line_ended", False):
                state["skip_log_until_eol"] = True
            return

        replay = bytes(pending_log)
        pending_log.clear()
        for replay_byte in replay:
            _consume_frame_binary_byte(self, replay_byte)
        return

    if byte_val == 0x5B:
        pending_log.append(byte_val)
        return

    _consume_frame_binary_byte(self, byte_val)


def _patched_on_data_received(self, data: bytes):
    _ensure_a3_stream_state(self)
    self._rx_count += len(data)
    for byte_val in data:
        state = self._a3_stream_state
        if state["mode"] == "search":
            _consume_search_byte(self, byte_val)
        else:
            _consume_frame_byte(self, byte_val)
    if self._a3_stream_state["mode"] == "search":
        _flush_binary_buffer(self)


DebugApiMixin = _runtime.DebugApiMixin


# ---------------------------------------------------------------------------
# BLE (Bluetooth Low Energy GATT) connection support.
#
# The J57AA board uses a REAL BLE transparent-transmission module
# (E104-BT5005A): service FFF0, FFF1 notify = RX, FFF2 write = TX. Windows does
# NOT expose it as a COM port, so we cannot reuse serial_manager.connect().
#
# Instead we wrap the BLE GATT channel in a pyserial-like object (core.ble_gatt
# .BleSerial) and inject it straight into serial_manager._serial, then start the
# manager's own read loop. From that point on the entire debug pipeline AND the
# Boot SDK upgrade engine (upgrade_start / upgrade_write_batch /
# upgrade_send_and_wait / upgrade_end) work over BLE with zero protocol changes.
#
# Frontend (pywebview-serial-adapter.js -> connectBLE) may call with no args
# (auto-pick E104) or with an explicit address/name.
# ---------------------------------------------------------------------------

import os as _os
import re as _re
import threading as _threading

BLE_DEFAULT_TARGET_NAME = "E104-BT5005A"
BLE_KNOWN_ADDRS = [
    addr.strip()
    for addr in _os.environ.get("GL_BLE_KNOWN_ADDRS", "FE:DB:8F:F4:78:EC").split(",")
    if addr.strip()
]
_ble_connect_lock = threading.Lock()


def _ble_uart_baudrate() -> int:
    try:
        value = int(_os.environ.get("GL_BLE_UART_BAUDRATE", "115200"))
    except Exception:
        value = 115200
    return max(9600, min(value, 921600))


def _ble_write_pacing_baudrate() -> int:
    try:
        value = int(_os.environ.get("GL_BLE_WRITE_PACING_BAUDRATE", str(_ble_uart_baudrate())))
    except Exception:
        value = _ble_uart_baudrate()
    return max(9600, min(value, 921600))


def _normalize_ble_address(value: str | None) -> str:
    match = _re.search(r"(?:ble://)?([0-9a-f]{2}(?::[0-9a-f]{2}){5})", str(value or ""), _re.I)
    return match.group(1).upper() if match else ""
_BLE_GATT_FORCED_MODULE = None


def _load_ble_gatt():
    """Load the editable BLE wrapper beside this runtime when packaged.

    PyInstaller may prefer the embedded ``core.ble_gatt`` module over the
    patched file under ``_internal/core``. For BLE bring-up we need the desktop
    tool to pick up local fixes without a full rebuild, so load the sibling file
    explicitly when it exists.
    """
    global _BLE_GATT_FORCED_MODULE
    if _BLE_GATT_FORCED_MODULE is not None:
        return _BLE_GATT_FORCED_MODULE

    try:
        import importlib.util as _importlib_util
        import sys as _sys
        from pathlib import Path as _Path

        candidate = _Path(__file__).resolve().parents[1] / "core" / "ble_gatt.py"
        if candidate.exists():
            spec = _importlib_util.spec_from_file_location("_gl_forced_ble_gatt", candidate)
            if spec and spec.loader:
                module = _importlib_util.module_from_spec(spec)
                _sys.modules["_gl_forced_ble_gatt"] = module
                spec.loader.exec_module(module)
                _BLE_GATT_FORCED_MODULE = module
                return module
    except Exception as e:
        _runtime.logger.warning(f"[BLE] 加载本地 ble_gatt.py 失败，回退内置模块: {e}")

    from core import ble_gatt
    _BLE_GATT_FORCED_MODULE = ble_gatt
    return ble_gatt


def _ble_inject_serial(ble_serial, port_label: str):
    """Mirror serial_manager.connect()'s tail for a custom _serial object."""
    sm = serial_manager
    try:
        sm.disconnect()
    except Exception:
        pass
    sm._serial = ble_serial
    sm._port = port_label
    sm._baudrate = _ble_uart_baudrate()
    try:
        sm._transport = "ble"
    except Exception:
        pass
    sm._running = True
    t = _threading.Thread(target=sm._read_loop, daemon=True)
    sm._read_thread = t
    t.start()
    # fire connect callbacks if the manager exposes them
    for cb in list(getattr(sm, "_connect_callbacks", []) or []):
        try:
            cb()
        except Exception:
            pass


def _debug_list_ble_ports(self, timeout: float = 2.5):
    """Scan for advertising BLE devices (transparent UART modules first). For UI selection."""
    try:
        ble_gatt = _load_ble_gatt()
    except Exception as e:
        return {"success": False, "error": f"BLE 模块不可用: {e}", "ports": []}
    # 已连接设备无需重新扫描。E104 连接后通常停止广播，强扫只会固定等待
    # 超时，最后仍显示“未扫到”；直接返回存活连接既快也更符合真实状态。
    current_addr = _normalize_ble_address(getattr(serial_manager, "_port", "")) or \
        _normalize_ble_address(getattr(serial_manager, "_last_ble_addr", ""))
    try:
        if current_addr and serial_manager.is_connected() and _upgrade_ble_alive():
            return {
                "success": True,
                "ports": [{
                    "device": current_addr,
                    "address": current_addr,
                    "description": f"{BLE_DEFAULT_TARGET_NAME} 已连接",
                    "name": BLE_DEFAULT_TARGET_NAME,
                    "rssi": None,
                    "uuids": [],
                    "transparent": True,
                    "known": current_addr in BLE_KNOWN_ADDRS,
                    "connected": True,
                    "not_seen": False,
                }],
                "has_transparent": True,
                "scan_skipped": "connected",
                "scan_elapsed_ms": 0,
            }
    except Exception:
        pass
    try:
        scan_timeout = max(0.2, min(float(timeout or 2.5), 5.0))
    except (TypeError, ValueError):
        scan_timeout = 2.5
    scan_started = _sc_time.monotonic()
    try:
        devices = ble_gatt.scan(
            timeout=scan_timeout,
            name_filter=None,
            resolve_names=False,
            stop_addresses=BLE_KNOWN_ADDRS,
            minimum_scan=0.25,
        )
    except Exception as e:
        scan_elapsed_ms = int((_sc_time.monotonic() - scan_started) * 1000)
        ports = [{
            "device": addr,
            "address": addr,
            "description": f"{BLE_DEFAULT_TARGET_NAME} 已知地址候选 (扫描失败: {e})",
            "name": BLE_DEFAULT_TARGET_NAME,
            "rssi": None,
            "uuids": [],
            "transparent": True,
            "known": True,
        } for addr in BLE_KNOWN_ADDRS]
        return {
            "success": True,
            "ports": ports,
            "has_transparent": bool(ports),
            "scan_error": str(e),
            "fallback": "known_addresses",
            "scan_elapsed_ms": scan_elapsed_ms,
        }
    # 只保留有名称或透传模块的设备，过滤掉只有一长串地址的无名设备
    def _dev_has_name(d):
        nm = (d.get("name") or "").strip()
        if not nm:
            return False
        addr = (d.get("address") or "").replace(":", "").replace("-", "").upper()
        return nm.replace(":", "").replace("-", "").replace(" ", "").upper() != addr
    devices = [d for d in devices if _dev_has_name(d) or d.get("transparent")]
    # surface in the same shape the serial UI expects (device/description)
    ports = [{
        "device": d["address"],
        "address": d["address"],
        "description": (d["name"] or "(无名)") + (" ★透传" if d.get("transparent") else "") + f"  RSSI={d['rssi']}",
        "name": d["name"],
        "rssi": d["rssi"],
        "uuids": d.get("uuids", []),
        "transparent": d.get("transparent", False),
    } for d in devices]
    known_seen = {str(p.get("address") or p.get("device") or "").upper() for p in ports}
    for addr in BLE_KNOWN_ADDRS:
        if addr.upper() not in known_seen:
            ports.append({
                "device": addr,
                "address": addr,
                "description": f"{BLE_DEFAULT_TARGET_NAME} 已知地址候选 (本轮未扫到广播)",
                "name": BLE_DEFAULT_TARGET_NAME,
                "rssi": None,
                "uuids": [],
                "transparent": True,
                "known": True,
                "not_seen": True,
            })
    has_transparent = any(p["transparent"] for p in ports)
    return {
        "success": True,
        "ports": ports,
        "has_transparent": has_transparent,
        "scan_elapsed_ms": int((_sc_time.monotonic() - scan_started) * 1000),
    }


def _debug_connect_ble(self, address: str | None = None, name: str | None = None,
                       quick: bool = False):
    _upgrade_release_raw_exclusive_if_stale()
    with _ble_connect_lock:
        return _debug_connect_ble_locked(self, address, name, quick)


def _debug_connect_ble_locked(self, address: str | None = None, name: str | None = None,
                              quick: bool = False):
    """Connect to a BLE transparent module over GATT and route it through
    serial_manager so debug + upgrade reuse the existing pipeline.

    Args:
        address: explicit BLE MAC/UUID. When omitted, scans by ``name``.
        name: advertised name to match (default: E104-BT5005A).
        quick: only try cached/direct address path. Used by upgrade auto
            reconnect so failed probes do not enter slow scan/retry loops.
    """
    try:
        ble_gatt = _load_ble_gatt()
    except Exception as e:
        return {"success": False, "error": f"BLE 模块不可用: {e}"}

    address = _normalize_ble_address(address) or (address or None)
    target_name = name or (None if address else BLE_DEFAULT_TARGET_NAME)
    current_addr = _normalize_ble_address(getattr(serial_manager, "_port", "")) or \
        _normalize_ble_address(getattr(serial_manager, "_last_ble_addr", ""))
    if current_addr and (not address or current_addr == _normalize_ble_address(address)):
        try:
            if serial_manager.is_connected() and _upgrade_ble_alive():
                ser = getattr(serial_manager, "_serial", None)
                return {"success": True, "message": "BLE已连接", "port": f"ble://{current_addr}",
                        "transport": "ble", "reused": True,
                        "connect_strategy": "reuse", "connect_elapsed_ms": 0,
                        "write_response": bool(getattr(ser, "_write_response", False)),
                        "max_wwr": int(getattr(ser, "_max_write_without_response_size", 0) or 0)}
        except Exception:
            pass

    try:
        connect_timeout = 3.0 if quick else 14.0
        candidates = [address] if address else []
        if quick and not candidates:
            candidates = list(BLE_KNOWN_ADDRS)
        if not candidates:
            candidates = [""]

        ble_serial = None
        last_error = None
        connected_addr = None
        for candidate_addr in candidates:
            try:
                ble_serial = ble_gatt.BleSerial(candidate_addr or "",
                                                target_name=target_name,
                                                connect_timeout=connect_timeout,
                                                quick=bool(quick))
                connected_addr = candidate_addr or address or ""
                break
            except Exception as e:
                last_error = e
                if quick:
                    _runtime.logger.warning(f"[BLE] 快速候选连接失败 {candidate_addr or target_name}: {e!r}")
                else:
                    raise
        if ble_serial is None:
            raise last_error or RuntimeError("BLE连接失败")
    except Exception as e:
        err_text = str(e).strip() or f"{e.__class__.__module__}.{e.__class__.__name__}"
        _runtime.logger.error(f"[BLE] 连接失败: {err_text} module={getattr(ble_gatt, '__file__', '')}")
        return {"success": False, "error": err_text,
                "ble_gatt": getattr(ble_gatt, "__file__", "")}

    label = connected_addr or address or target_name or "BLE"
    try:
        _ble_inject_serial(ble_serial, f"ble://{label}")
    except Exception as e:
        try:
            ble_serial.close()
        except Exception:
            pass
        _runtime.logger.error(f"[BLE] 注入串口通道失败: {e}")
        return {"success": False, "error": str(e)}

    # BLE GATT is transport-equivalent to serial for downstream logic, but keep
    # its public transport identity so the UI reconnects through BLE again.
    self._connection_type = "ble"
    try:
        self._broadcast_serial_status(True, f"ble://{label}", _ble_uart_baudrate())
    except Exception:
        pass
    _runtime.logger.info(f"[BLE] 已连接 {label}，通道已接入 serial_manager")
    return {"success": True, "message": f"已连接 {label}", "port": f"ble://{label}",
            "transport": "ble",
            "connect_strategy": str(getattr(ble_serial, "_connect_strategy", "unknown")),
            "connect_elapsed_ms": int(getattr(ble_serial, "_connect_elapsed_ms", 0) or 0),
            "write_response": bool(getattr(ble_serial, "_write_response", False)),
            "max_wwr": int(getattr(ble_serial, "_max_write_without_response_size", 0) or 0)}


_original_debug_activate = DebugApiMixin.debug_activate
_original_debug_deactivate = DebugApiMixin.debug_deactivate
_original_debug_disconnect = DebugApiMixin.debug_disconnect
_original_debug_get_status = DebugApiMixin.debug_get_status
_original_debug_send = DebugApiMixin.debug_send
_original_upgrade_start = getattr(DebugApiMixin, "upgrade_start", None)
_original_upgrade_end = getattr(DebugApiMixin, "upgrade_end", None)
_original_upgrade_send_and_wait = getattr(DebugApiMixin, "upgrade_send_and_wait", None)


# ---------------------------------------------------------------------------
# 枪瞄调试 (J57AA): 传感器 / 测量结果 / 弹道解算
#
# 走当前已连接通道 (serial_manager, BLE 或 串口)，使用 scope_protocol 编解码
# FE FF FF FE ... EF FF FF EF 帧。独立于 Boot SDK 升级链路。
# ---------------------------------------------------------------------------
import threading as _sc_threading
import time as _sc_time

_upgrade_io_lock = _sc_threading.RLock()
_scope_io_lock = _sc_threading.RLock()
_upgrade_exclusive_lock = _sc_threading.Lock()
_upgrade_exclusive_depth = 0
_upgrade_exclusive_since = 0.0
_UPGRADE_EXCLUSIVE_STALE_SECONDS = 300.0


def _upgrade_hold_raw_exclusive():
    global _upgrade_exclusive_depth, _upgrade_exclusive_since
    with _upgrade_exclusive_lock:
        _upgrade_exclusive_depth += 1
        _upgrade_exclusive_since = _sc_time.monotonic()
        _set_raw_debug_exclusive(True)
        return _upgrade_exclusive_depth


def _upgrade_release_raw_exclusive(force: bool = False):
    global _upgrade_exclusive_depth, _upgrade_exclusive_since
    with _upgrade_exclusive_lock:
        if force:
            _upgrade_exclusive_depth = 0
        elif _upgrade_exclusive_depth > 0:
            _upgrade_exclusive_depth -= 1
        if _upgrade_exclusive_depth <= 0:
            _upgrade_exclusive_depth = 0
            _upgrade_exclusive_since = 0.0
            _set_raw_debug_exclusive(False)
        return _upgrade_exclusive_depth


def _upgrade_release_raw_exclusive_if_stale():
    global _upgrade_exclusive_depth, _upgrade_exclusive_since
    with _upgrade_exclusive_lock:
        if _upgrade_exclusive_depth <= 0 or _upgrade_exclusive_since <= 0.0:
            return False
        age = _sc_time.monotonic() - _upgrade_exclusive_since
        if age < _UPGRADE_EXCLUSIVE_STALE_SECONDS:
            return False
        _upgrade_exclusive_depth = 0
        _upgrade_exclusive_since = 0.0
        _set_raw_debug_exclusive(False)
    _runtime.logger.warning(f"[升级] raw独占锁超时释放 age={age:.1f}s")
    return True


def _upgrade_rx_cursor() -> int:
    try:
        return len(serial_manager.get_buffer())
    except Exception:
        return 0


def _upgrade_reset_rx_buffers(ser=None) -> int:
    try:
        serial_manager.reset_input_buffer()
    except Exception:
        if ser is not None:
            try:
                ser.reset_input_buffer()
            except Exception:
                pass
        try:
            serial_manager.clear_buffer()
        except Exception:
            pass
    return _upgrade_rx_cursor()


def _upgrade_read_rx_available(ser, cursor: int) -> tuple[bytes, int]:
    """Read bytes either directly from the transport or from serial_manager's mirror buffer.

    serial_manager has a background read thread for the debug terminal. During
    BLE upgrade/proxy traffic that thread can consume the BleSerial queue before
    this request/response path reads it. The read thread mirrors everything into
    _rx_buffer, so polling both places makes the upgrade parser deterministic.
    """
    chunks = []

    try:
        waiting = int(getattr(ser, "in_waiting", 0) or 0)
    except Exception:
        waiting = 0
    if waiting > 0:
        try:
            io_lock = getattr(serial_manager, "_io_lock", None)
            if io_lock is not None:
                with io_lock:
                    waiting = int(getattr(ser, "in_waiting", 0) or 0)
                    if waiting > 0:
                        chunk = ser.read(min(max(waiting, 1), 4096))
                    else:
                        chunk = b""
            else:
                chunk = ser.read(min(max(waiting, 1), 4096))
        except Exception as e:
            raise RuntimeError(f"读取失败: {e}") from e
        if chunk:
            chunks.append(bytes(chunk))

    try:
        mirrored = serial_manager.get_buffer()
    except Exception:
        mirrored = b""
    if mirrored:
        if cursor < 0 or cursor > len(mirrored):
            cursor = 0
        if len(mirrored) > cursor:
            chunks.append(bytes(mirrored[cursor:]))
            cursor = len(mirrored)

    return b"".join(chunks), cursor


def _proxy_diag_find_event(frames: list[bytes], event: int,
                           cmd: int | None = None, status: int | None = None) -> dict:
    for frame in frames or []:
        ev = _parse_proxy_event_frame(frame)
        if not ev:
            continue
        if int(ev.get("event", -1)) != (event & 0xFF):
            continue
        if cmd is not None and int(ev.get("cmd", -1)) != (cmd & 0xFF):
            continue
        if status is not None and int(ev.get("status", -1)) != (status & 0xFF):
            continue
        return ev
    return {}


def _scope_send_and_wait_unlocked(self, tx_bytes: bytes, timeout: float = 1.5,
                                  want_len: int | None = None):
    """通过 serial_manager 发送一帧，收集 FE..EF 回复帧。

    want_len: 期望回复参数区长度(可选)，用于在多帧里挑选目标帧。
    返回 {success, frame|error}。frame = scope_protocol.find_frames 的单项。
    """
    from core.serial_manager import serial_manager
    from core import scope_protocol as _sp

    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接"}

    collected = bytearray()
    lock = _sc_threading.Lock()

    def _on_data(data: bytes):
        with lock:
            collected.extend(data)

    serial_manager.on_data(_on_data)
    try:
        serial_manager.reset_input_buffer()
        with lock:
            collected.clear()
        if not serial_manager.write(bytes(tx_bytes)):
            return {"success": False, "error": "发送失败"}

        deadline = _sc_time.monotonic() + max(0.2, float(timeout))
        while _sc_time.monotonic() < deadline:
            _sc_time.sleep(0.03)
            with lock:
                snapshot = bytes(collected)
            frames = _sp.find_frames(snapshot)
            valid = [f for f in frames if f["checksum_ok"]]
            if valid:
                if want_len is not None:
                    match = [f for f in valid if f["length"] == want_len]
                    if match:
                        return {"success": True, "frame": match[-1]}
                    # 有合法帧但长度不符，继续等正确的
                    continue
                return {"success": True, "frame": valid[-1]}
        # 超时: 回传已收集到的原始数据便于诊断
        with lock:
            snapshot = bytes(collected)
        return {"success": False, "error": "响应超时",
                "raw": _sp.hexstr(snapshot) if snapshot else ""}
    finally:
        try:
            serial_manager.off_data(_on_data)
        except Exception:
            pass


def _scope_send_and_wait(self, tx_bytes: bytes, timeout: float = 1.5,
                         want_len: int | None = None):
    """串行执行枪瞄运行态协议，避免并发 API 抢收同一条 BLE 回复。"""
    with _scope_io_lock:
        return _scope_send_and_wait_unlocked(self, tx_bytes, timeout, want_len)


def scope_read_sensor(self, timeout: float = 1.5):
    """V1.5 自动获取: 读取海拔/温度/湿度/气压。"""
    from core import scope_protocol as _sp
    tx = _sp.build_sensor_query()
    res = _scope_send_and_wait(self, tx, timeout, want_len=10)
    if not res.get("success"):
        return {"success": False, "error": res.get("error"), "raw": res.get("raw", ""),
                "tx": _sp.hexstr(tx)}
    frame = res["frame"]
    data = _sp.parse_sensor_reply(frame["params"])
    if data is None:
        return {"success": False, "error": "回复长度不足", "rx": _sp.hexstr(frame["raw"])}
    return {"success": True, "sensor": data, "tx": _sp.hexstr(tx),
            "rx": _sp.hexstr(frame["raw"])}


def scope_read_system_status(self, timeout: float = 1.5):
    """主控系统状态: 读取电池、电量档位、倾角、横滚。"""
    from core import scope_protocol as _sp
    tx = _sp.build_system_status_query()
    res = _scope_send_and_wait(self, tx, timeout, want_len=12)
    if not res.get("success"):
        return {"success": False, "error": res.get("error"), "raw": res.get("raw", ""),
                "tx": _sp.hexstr(tx)}
    frame = res["frame"]
    data = _sp.parse_system_status_reply(frame["params"])
    if data is None:
        return {"success": False, "error": "系统状态回复长度不足", "rx": _sp.hexstr(frame["raw"])}
    return {"success": True, "system_status": data, "tx": _sp.hexstr(tx),
            "rx": _sp.hexstr(frame["raw"])}


def scope_read_attitude_diag(self, timeout: float = 1.5):
    """姿态诊断: 并列读取 MC3416 / QMI8658 / QMC6309 调试状态。"""
    from core import scope_protocol as _sp
    tx = _sp.build_attitude_diag_query()
    res = _scope_send_and_wait(self, tx, timeout, want_len=70)
    if not res.get("success"):
        res = _scope_send_and_wait(self, tx, timeout, want_len=32)
    if not res.get("success"):
        res = _scope_send_and_wait(self, tx, timeout, want_len=18)
    if not res.get("success"):
        return {"success": False, "error": res.get("error"), "raw": res.get("raw", ""),
                "tx": _sp.hexstr(tx)}
    frame = res["frame"]
    data = _sp.parse_attitude_diag_reply(frame["params"])
    if data is None:
        return {"success": False, "error": "姿态诊断回复长度不足", "rx": _sp.hexstr(frame["raw"])}
    return {"success": True, "attitude_diag": data, "tx": _sp.hexstr(tx),
            "rx": _sp.hexstr(frame["raw"])}


def scope_read_attitude_cal(self, timeout: float = 1.5):
    """姿态标定状态: 读取 QMI8658 标定偏移/拟合开关/拟合系数。"""
    from core import scope_protocol as _sp
    tx = _sp.build_attitude_cal_query()
    res = _scope_send_and_wait(self, tx, timeout, want_len=24)
    if not res.get("success"):
        return {"success": False, "error": res.get("error"), "raw": res.get("raw", ""),
                "tx": _sp.hexstr(tx)}
    frame = res["frame"]
    data = _sp.parse_attitude_cal_reply(frame["params"])
    if data is None:
        return {"success": False, "error": "姿态标定回复长度不足", "rx": _sp.hexstr(frame["raw"])}
    return {"success": True, "attitude_cal": data, "tx": _sp.hexstr(tx),
            "rx": _sp.hexstr(frame["raw"])}


def scope_write_attitude_cal(self, cal_angle_deg: float, coeffs, fit_enabled: bool = False, timeout: float = 1.5):
    """姿态标定/拟合写入: 运行态下发 Cal_Angle / Nihexishu / fit_flag，并立即读回。"""
    from core import scope_protocol as _sp

    coeff_list = list(coeffs or [])
    if len(coeff_list) != 4:
        return {"success": False, "error": "coeffs 需要 4 个 float"}

    try:
        tx = _sp.build_attitude_cal_set(float(cal_angle_deg), coeff_list, bool(fit_enabled))
    except Exception as e:
        return {"success": False, "error": f"姿态标定写入帧构造失败: {e}"}

    res = _scope_send_and_wait(self, tx, timeout, want_len=24)
    if not res.get("success"):
        return {"success": False, "error": res.get("error"), "raw": res.get("raw", ""),
                "tx": _sp.hexstr(tx)}
    frame = res["frame"]
    data = _sp.parse_attitude_cal_reply(frame["params"])
    if data is None:
        return {"success": False, "error": "姿态标定写入回复长度不足", "rx": _sp.hexstr(frame["raw"])}
    return {"success": True, "attitude_cal": data, "tx": _sp.hexstr(tx),
            "rx": _sp.hexstr(frame["raw"])}





def scope_read_resource_status(self, timeout: float = 1.5):
    """主控资源状态: 按键、背光/亮度、自动关机、LCD/测距状态。"""
    from core import scope_protocol as _sp
    tx = _sp.build_resource_status_query()
    res = _scope_send_and_wait(self, tx, timeout, want_len=21)
    if not res.get("success"):
        return {"success": False, "error": res.get("error"), "raw": res.get("raw", ""), "tx": _sp.hexstr(tx)}
    frame = res["frame"]
    data = _sp.parse_resource_status_reply(frame["params"])
    if data is None:
        return {"success": False, "error": "资源状态回复长度不足", "rx": _sp.hexstr(frame["raw"])}
    return {"success": True, "resource_status": data, "tx": _sp.hexstr(tx), "rx": _sp.hexstr(frame["raw"])}


def scope_read_power_debug(self, timeout: float = 1.5):
    """电源/ADC调试状态: ADC raw、电池mV、屏幕debug mode、关机计数。"""
    from core import scope_protocol as _sp
    tx = _sp.build_power_debug_query()
    res = _scope_send_and_wait(self, tx, timeout)
    if not res.get("success"):
        return {"success": False, "error": res.get("error"), "raw": res.get("raw", ""), "tx": _sp.hexstr(tx)}
    frame = res["frame"]
    data = _sp.parse_power_debug_reply(frame["params"])
    if data is None:
        return {"success": False, "error": "电源调试回复长度不足", "rx": _sp.hexstr(frame["raw"])}
    return {"success": True, "power_debug": data, "tx": _sp.hexstr(tx), "rx": _sp.hexstr(frame["raw"])}


def scope_write_resource_setting(self, backlight_mode: int, brightness: int, shutdown_setting: int,
                                 save: bool = False, timeout: float = 1.5):
    """主控资源设置: 背光模式/亮度/自动关机档，写后读回资源状态。"""
    from core import scope_protocol as _sp
    try:
        tx = _sp.build_resource_setting(backlight_mode, brightness, shutdown_setting, save)
    except Exception as e:
        return {"success": False, "error": f"资源设置帧构造失败: {e}"}
    res = _scope_send_and_wait(self, tx, timeout, want_len=21)
    if not res.get("success"):
        return {"success": False, "error": res.get("error"), "raw": res.get("raw", ""), "tx": _sp.hexstr(tx)}
    frame = res["frame"]
    data = _sp.parse_resource_status_reply(frame["params"])
    if data is None:
        return {"success": False, "error": "资源设置回复长度不足", "rx": _sp.hexstr(frame["raw"])}
    return {"success": True, "resource_status": data, "tx": _sp.hexstr(tx), "rx": _sp.hexstr(frame["raw"])}


def scope_lcd_test(self, mode: int, timeout: float = 1.5):
    """显示测试控制: 0/1/2=组合恢复/全显/清屏, 3/4/5=OLED, 6/7/8=SSD1357 LCD, 12=OLED纯8888, 14=OLED距离888.8, 15=SSD1357距离888.8。"""
    from core import scope_protocol as _sp
    try:
        tx = _sp.build_lcd_test(mode)
    except Exception as e:
        return {"success": False, "error": f"LCD测试帧构造失败: {e}"}
    res = _scope_send_and_wait(self, tx, timeout, want_len=21)
    if not res.get("success"):
        return {"success": False, "error": res.get("error"), "raw": res.get("raw", ""), "tx": _sp.hexstr(tx)}
    frame = res["frame"]
    data = _sp.parse_resource_status_reply(frame["params"])
    if data is None:
        return {"success": False, "error": "LCD测试回复长度不足", "rx": _sp.hexstr(frame["raw"])}
    return {"success": True, "resource_status": data, "tx": _sp.hexstr(tx), "rx": _sp.hexstr(frame["raw"])}


_LCD_DIAG_FRAME_BYTES = 30
_lcd_diag_lock = _sc_threading.Lock()


def _lcd_diag_safe_call(func, *args):
    """执行 LCD 诊断子步骤，并把异常收敛成可序列化结果。"""
    try:
        result = func(*args)
    except Exception as exc:
        return {"success": False, "error": str(exc)}
    if not isinstance(result, dict):
        return {"success": False, "error": "诊断子步骤返回格式无效"}
    return result


def _lcd_diag_parse_frame_hex(value):
    """解析 power-debug 中的显示缓冲；解析失败时返回空值而不伪造结果。"""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return bytes.fromhex(value.replace(",", " "))
    except (TypeError, ValueError):
        return None


def _lcd_diag_snapshot(result: dict) -> dict:
    """提取一次 power-debug 快照，只保留 LCD 自检所需的稳定字段。"""
    power_debug = result.get("power_debug") if isinstance(result, dict) else None
    runtime = power_debug.get("lcd_runtime") if isinstance(power_debug, dict) else None
    runtime = runtime if isinstance(runtime, dict) else {}
    ist3226_driver = power_debug.get("ist3226_driver") if isinstance(power_debug, dict) else None
    ist3226_driver = ist3226_driver if isinstance(ist3226_driver, dict) else None
    frame = _lcd_diag_parse_frame_hex(runtime.get("last_display_buf_hex"))
    reported_len = runtime.get("last_display_len")
    display_count = runtime.get("oled_display_count")
    return {
        "success": bool(result.get("success")),
        "error": result.get("error"),
        "tx": result.get("tx"),
        "rx": result.get("rx"),
        "oled_debug_mode": power_debug.get("oled_debug_mode") if isinstance(power_debug, dict) else None,
        "oled_debug_text": power_debug.get("oled_debug_text") if isinstance(power_debug, dict) else None,
        "ist3226_extension_state": (
            power_debug.get("ist3226_extension_state")
            if isinstance(power_debug, dict) else "absent"
        ),
        "ist3226_gpio_feedback_supported": bool(
            power_debug.get("ist3226_gpio_feedback_supported")
        ) if isinstance(power_debug, dict) else False,
        "ist3226_driver": ist3226_driver,
        "display_count": display_count if isinstance(display_count, int) else None,
        "reported_frame_len": reported_len if isinstance(reported_len, int) else None,
        "parsed_frame_len": len(frame) if frame is not None else None,
        "frame_hex": " ".join(f"{item:02X}" for item in frame) if frame is not None else None,
        "frame_bytes": list(frame) if frame is not None else None,
        "runtime_feedback_supported": (
            isinstance(display_count, int)
            and isinstance(reported_len, int)
            and frame is not None
        ),
    }


def _lcd_diag_command_summary(result: dict, mode: int) -> dict:
    """压缩显示测试命令回执，供界面和日志逐步展示。"""
    resource = result.get("resource_status") if isinstance(result, dict) else None
    return {
        "mode": mode,
        "success": bool(result.get("success")),
        "error": result.get("error"),
        "lcd_state": resource.get("lcd_state") if isinstance(resource, dict) else None,
        "lcd_state_text": resource.get("lcd_state_text") if isinstance(resource, dict) else None,
        "tx": result.get("tx"),
        "rx": result.get("rx"),
    }


def _lcd_diag_counter_delta(before, after):
    """按 uint32 计算刷新计数差，同时排除设备重启造成的反向大跳变。"""
    if not isinstance(before, int) or not isinstance(after, int):
        return None
    delta = (after - before) & 0xFFFFFFFF
    return delta if delta < 0x80000000 else None


def _lcd_diag_driver_counter_delta(before: dict, after: dict, field: str):
    """计算 IST3226 v1 MCU 输出计数差；字段缺失时保持 unknown。"""
    before_driver = before.get("ist3226_driver") if isinstance(before, dict) else None
    after_driver = after.get("ist3226_driver") if isinstance(after, dict) else None
    if not isinstance(before_driver, dict) or not isinstance(after_driver, dict):
        return None
    return _lcd_diag_counter_delta(before_driver.get(field), after_driver.get(field))


def _lcd_diag_frame_stats_match(snapshot: dict, ones: int, zeros: int):
    """核对 MCU 记录的末帧 bit 统计；没有有效统计时返回 unknown。"""
    driver = snapshot.get("ist3226_driver") if isinstance(snapshot, dict) else None
    validity = driver.get("validity") if isinstance(driver, dict) else None
    if not isinstance(validity, dict) or not validity.get("last_frame_stats_valid"):
        return None
    return bool(
        driver.get("last_frame_ones") == int(ones)
        and driver.get("last_frame_zeros") == int(zeros)
        and int(ones) + int(zeros) == _LCD_DIAG_FRAME_BYTES * 8
    )


def _lcd_diag_frame_stats_match_actual(snapshot: dict):
    """将 MCU 末帧位统计与同一次 power-debug 的 30 字节帧复算值比较。"""
    frame_bytes = snapshot.get("frame_bytes") if isinstance(snapshot, dict) else None
    if not isinstance(frame_bytes, list) or len(frame_bytes) != _LCD_DIAG_FRAME_BYTES:
        return None
    ones = sum(int(item).bit_count() for item in frame_bytes)
    return _lcd_diag_frame_stats_match(
        snapshot, ones, _LCD_DIAG_FRAME_BYTES * 8 - ones
    )


def _lcd_diag_crc8_atm(frame_bytes):
    """复算 CRC-8/ATM：poly=0x07、init=0、无反射、无 xorout。"""
    if not isinstance(frame_bytes, list) or len(frame_bytes) != _LCD_DIAG_FRAME_BYTES:
        return None
    crc = 0
    for item in frame_bytes:
        crc ^= int(item) & 0xFF
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def _lcd_diag_frame_crc8_match(snapshot: dict):
    """核对 MCU 上报 CRC；扩展未声明 CRC 有效时保持 unknown。"""
    driver = snapshot.get("ist3226_driver") if isinstance(snapshot, dict) else None
    validity = driver.get("validity") if isinstance(driver, dict) else None
    if not isinstance(validity, dict) or not validity.get("crc8_valid"):
        return None
    expected = _lcd_diag_crc8_atm(snapshot.get("frame_bytes"))
    actual = driver.get("last_frame_crc8")
    if expected is None or not isinstance(actual, int):
        return None
    return actual == expected


def _lcd_diag_read_until(self, timeout_s: float, expected_mode: int,
                         previous_count: int | None) -> tuple[dict, int]:
    """有界轮询显示状态，避开命令 ACK 早于显示任务刷新的短暂窗口。

    仅在调试模式切换、30 字节帧可用且刷新计数前进后返回。帧内容仍由
    调用方独立核对，避免把持续错误的 FF/55 缓冲误判为成功。
    """
    deadline = _sc_time.monotonic() + max(0.3, float(timeout_s))
    attempts = 0
    last_snapshot = {"success": False, "error": "尚未读取 LCD 状态"}
    while True:
        remaining = max(0.0, deadline - _sc_time.monotonic())
        read_timeout = min(0.6, max(0.2, remaining))
        read_result = _lcd_diag_safe_call(scope_read_power_debug, self, read_timeout)
        last_snapshot = _lcd_diag_snapshot(read_result)
        attempts += 1
        count_delta = _lcd_diag_counter_delta(
            previous_count, last_snapshot.get("display_count")
        )
        state_ready = bool(
            last_snapshot.get("success")
            and last_snapshot.get("oled_debug_mode") == expected_mode
            and last_snapshot.get("reported_frame_len") == _LCD_DIAG_FRAME_BYTES
            and last_snapshot.get("parsed_frame_len") == _LCD_DIAG_FRAME_BYTES
            and count_delta is not None
            and count_delta > 0
        )
        if state_ready or _sc_time.monotonic() >= deadline:
            return last_snapshot, attempts
        _sc_time.sleep(min(0.08, max(0.01, deadline - _sc_time.monotonic())))


def _scope_read_lcd_driver_diagnostic_locked(self, timeout: float = 1.5):
    """执行 IST3226 主控侧驱动自检，并诚实保留物理不可检测边界。

    当前硬件是单向移位输出，没有芯片 ID、ACK、末级 EIO 回读、屏幕在位脚或
    LCD 偏压 ADC。因此本接口只验证 W515 命令闭环、240-bit 缓冲生成和驱动
    刷新计数；无论自检是否通过，都不能据此宣布实体屏已插入或已经点亮。
    """
    try:
        timeout_s = max(0.2, float(timeout))
    except (TypeError, ValueError):
        timeout_s = 1.5

    diagnostic = {
        "driver_name": "IST3226",
        "target": "W515 LCD driver",
        "transport_required": "ble",
        "transport": str(getattr(self, "_connection_type", "") or "unknown").lower(),
        "interface": "240-bit 单向移位链",
        "expected_frame_bytes": _LCD_DIAG_FRAME_BYTES,
        "expected_frame_bits": _LCD_DIAG_FRAME_BYTES * 8,
        "controller_link_ok": False,
        "command_roundtrip_ok": False,
        "readback_roundtrip_ok": False,
        "runtime_feedback_supported": False,
        "frame_generation_ok": False,
        "frame_length_ok": False,
        "debug_mode_transition_ok": False,
        "refresh_counter_ok": False,
        "mcu_output_telemetry_supported": False,
        "mcu_gpio_output_latch": None,
        "mcu_gpio_input_level": None,
        "mcu_gpio_output_mode": None,
        "mcu_gpio_output_mode_ok": None,
        "mcu_dispoff_level_ok": None,
        "mcu_output_counter_ok": None,
        "mcu_last_frame_stats_ok": None,
        "mcu_output_execution_ok": None,
        "driver_software_ok": False,
        "restored_to_normal": False,
        "chip_id_supported": False,
        "chip_id": None,
        "chip_id_text": "IST3226 接口不支持读取芯片 ID",
        "presence_feedback_supported": False,
        "physical_presence": "unknown",
        "physical_presence_text": "硬件无反馈，无法判断",
        "physical_display_ok": None,
        "shift_chain_readback_supported": False,
        "lcd_voltage_feedback_supported": False,
        "physical_limit_text": (
            "当前板卡没有末级 EIO 回读、屏幕在位脚和 LCD 偏压 ADC；"
            "正常屏、坏屏或拔掉屏幕时，主控侧软件回执可能完全相同。"
        ),
    }
    steps = {}
    restore = {"attempted": False, "command_ok": False, "readback_ok": False, "mode_normal": False}
    errors = []

    # 该接口是正式 BLE 联调闭环，不允许普通串口连接冒充 W515 蓝牙链路。
    # `_debug_connect_ble` 成功后会把连接类型固定为 ble。
    if diagnostic["transport"] != "ble":
        diagnostic["conclusion"] = (
            "当前不是 W515 BLE 连接，未执行 IST3226 驱动自检；"
            "请先通过上位机连接 W515 蓝牙。"
        )
        return {
            "success": False,
            "transport": diagnostic["transport"],
            "transport_required": "ble",
            "error": "请先连接 W515 蓝牙后再执行屏幕驱动自检",
            "diagnostic": diagnostic,
            "steps": steps,
            "restore": restore,
        }

    before_result = _lcd_diag_safe_call(scope_read_power_debug, self, timeout_s)
    before = _lcd_diag_snapshot(before_result)
    steps["before"] = before
    diagnostic["controller_link_ok"] = bool(before.get("success"))
    if not before.get("success"):
        errors.append(f"读取初始状态失败: {before.get('error') or '未知错误'}")
        diagnostic["conclusion"] = (
            "无法读取 W515 的 LCD 调试状态，尚不能判断软件驱动链；"
            "实体屏在位仍因硬件无反馈而不可判断。"
        )
        return {
            "success": False,
            "transport": "ble",
            "transport_required": "ble",
            "error": "；".join(errors),
            "diagnostic": diagnostic,
            "steps": steps,
            "restore": restore,
        }

    tests = (
        ("ff", 9, 0xFF, 3),
        ("pattern_55", 11, 0x55, 5),
    )
    test_started = False
    restore_readback = {}
    try:
        previous_count = before.get("display_count")
        for name, mode, expected_byte, expected_debug_mode in tests:
            test_started = True
            command_result = _lcd_diag_safe_call(scope_lcd_test, self, mode, timeout_s)
            command = _lcd_diag_command_summary(command_result, mode)
            if command.get("success"):
                readback, read_attempts = _lcd_diag_read_until(
                    self, timeout_s, expected_debug_mode, previous_count
                )
            else:
                read_result = _lcd_diag_safe_call(scope_read_power_debug, self, timeout_s)
                readback = _lcd_diag_snapshot(read_result)
                read_attempts = 1
            frame_bytes = readback.get("frame_bytes")
            frame_len_ok = (
                readback.get("reported_frame_len") == _LCD_DIAG_FRAME_BYTES
                and readback.get("parsed_frame_len") == _LCD_DIAG_FRAME_BYTES
            )
            frame_ok = bool(
                frame_len_ok
                and isinstance(frame_bytes, list)
                and all(item == expected_byte for item in frame_bytes)
            )
            mode_ok = readback.get("oled_debug_mode") == expected_debug_mode
            steps[name] = {
                "mode": mode,
                "expected_byte": f"0x{expected_byte:02X}",
                "expected_debug_mode": expected_debug_mode,
                "command": command,
                "readback": readback,
                "read_attempts": read_attempts,
                "frame_length_ok": frame_len_ok,
                "frame_ok": frame_ok,
                "debug_mode_ok": mode_ok,
            }
            if not command.get("success"):
                errors.append(f"{name} 命令失败: {command.get('error') or '未知错误'}")
            if not readback.get("success"):
                errors.append(f"{name} 状态回读失败: {readback.get('error') or '未知错误'}")
            if isinstance(readback.get("display_count"), int):
                previous_count = readback.get("display_count")
    finally:
        if test_started:
            restore["attempted"] = True
            restore_result = _lcd_diag_safe_call(scope_lcd_test, self, 0, timeout_s)
            restore_command = _lcd_diag_command_summary(restore_result, 0)
            if restore_command.get("success"):
                restore_readback, restore_attempts = _lcd_diag_read_until(
                    self, timeout_s, 0, previous_count
                )
            else:
                restore_read_result = _lcd_diag_safe_call(scope_read_power_debug, self, timeout_s)
                restore_readback = _lcd_diag_snapshot(restore_read_result)
                restore_attempts = 1
            restore.update({
                "command": restore_command,
                "readback": restore_readback,
                "read_attempts": restore_attempts,
                "command_ok": bool(restore_command.get("success")),
                "readback_ok": bool(restore_readback.get("success")),
                "mode_normal": restore_readback.get("oled_debug_mode") == 0,
            })
            if not restore["command_ok"]:
                errors.append(f"恢复正常显示命令失败: {restore_command.get('error') or '未知错误'}")
            if not restore["readback_ok"]:
                errors.append(f"恢复状态回读失败: {restore_readback.get('error') or '未知错误'}")
            elif not restore["mode_normal"]:
                errors.append("恢复后 OLED 调试模式不是 normal")

    ff_step = steps.get("ff", {})
    p55_step = steps.get("pattern_55", {})
    ff_readback = ff_step.get("readback", {})
    p55_readback = p55_step.get("readback", {})
    before_count = before.get("display_count")
    ff_count = ff_readback.get("display_count")
    p55_count = p55_readback.get("display_count")
    ff_delta = _lcd_diag_counter_delta(before_count, ff_count)
    p55_delta = _lcd_diag_counter_delta(ff_count, p55_count)
    total_delta = _lcd_diag_counter_delta(before_count, p55_count)

    # 新固件可选地回传 MCU 输出侧遥测。它能进一步证明 GPIO 写入函数确实
    # 执行过，但依旧不是 FPC 电气波形、LCD 偏压或玻璃段响应的闭环证据。
    telemetry_snapshots = (before, ff_readback, p55_readback, restore_readback)
    telemetry_supported = all(
        snapshot.get("ist3226_extension_state") == "supported"
        and isinstance(snapshot.get("ist3226_driver"), dict)
        for snapshot in telemetry_snapshots
    )
    p55_driver = p55_readback.get("ist3226_driver")
    p55_driver = p55_driver if isinstance(p55_driver, dict) else {}
    p55_validity = p55_driver.get("validity")
    p55_validity = p55_validity if isinstance(p55_validity, dict) else {}
    restore_driver = restore_readback.get("ist3226_driver")
    restore_driver = restore_driver if isinstance(restore_driver, dict) else {}
    gpio_input_supported = bool(
        telemetry_supported and p55_validity.get("gpio_input_level_valid")
    )
    gpio_mode_supported = bool(
        telemetry_supported and p55_validity.get("gpio_output_mode_valid")
    )
    p55_gpio_input = (
        p55_driver.get("mcu_gpio_input_level") if gpio_input_supported else None
    )
    p55_gpio_mode = (
        p55_driver.get("mcu_gpio_output_mode") if gpio_mode_supported else None
    )
    gpio_output_mode_ok = (
        (int(p55_gpio_mode.get("raw", 0)) & 0x0F) == 0x0F
        if isinstance(p55_gpio_mode, dict) else None
    )
    dispoff_level_ok = (
        p55_gpio_input.get("dispoff_pa15") is True
        if isinstance(p55_gpio_input, dict) else None
    )

    telemetry_deltas = {
        "ff": {
            field: _lcd_diag_driver_counter_delta(before, ff_readback, field)
            for field in ("fr_toggle_count", "lp_falling_edge_count", "data_bit_count", "frame_count")
        },
        "pattern_55": {
            field: _lcd_diag_driver_counter_delta(ff_readback, p55_readback, field)
            for field in ("fr_toggle_count", "lp_falling_edge_count", "data_bit_count", "frame_count")
        },
        "restore": {
            field: _lcd_diag_driver_counter_delta(p55_readback, restore_readback, field)
            for field in ("fr_toggle_count", "lp_falling_edge_count", "data_bit_count", "frame_count")
        },
    }
    counters_available = bool(
        telemetry_supported
        and all(
            snapshot["ist3226_driver"].get("validity", {}).get("counters_valid")
            for snapshot in telemetry_snapshots
        )
    )
    if counters_available:
        frame_counters_ok = all(
            deltas.get("lp_falling_edge_count") is not None
            and deltas["lp_falling_edge_count"] >= _LCD_DIAG_FRAME_BYTES * 8
            and deltas.get("data_bit_count") is not None
            and deltas["data_bit_count"] >= _LCD_DIAG_FRAME_BYTES * 8
            and deltas.get("frame_count") is not None
            and deltas["frame_count"] >= 1
            for deltas in telemetry_deltas.values()
        )
        total_fr_delta = _lcd_diag_driver_counter_delta(
            before, restore_readback, "fr_toggle_count"
        )
        mcu_fr_activity_ok = total_fr_delta is not None and total_fr_delta > 0
        mcu_output_counter_ok = bool(frame_counters_ok and mcu_fr_activity_ok)
    else:
        total_fr_delta = None
        mcu_fr_activity_ok = None
        mcu_output_counter_ok = None

    ff_frame_stats_ok = _lcd_diag_frame_stats_match(ff_readback, 240, 0)
    p55_frame_stats_ok = _lcd_diag_frame_stats_match(p55_readback, 120, 120)
    restore_frame_stats_ok = _lcd_diag_frame_stats_match_actual(restore_readback)
    frame_stats_available = all(
        item is not None
        for item in (ff_frame_stats_ok, p55_frame_stats_ok, restore_frame_stats_ok)
    )
    mcu_last_frame_stats_ok = (
        bool(ff_frame_stats_ok and p55_frame_stats_ok and restore_frame_stats_ok)
        if frame_stats_available else None
    )
    ff_crc8_ok = _lcd_diag_frame_crc8_match(ff_readback)
    p55_crc8_ok = _lcd_diag_frame_crc8_match(p55_readback)
    restore_crc8_ok = _lcd_diag_frame_crc8_match(restore_readback)
    crc8_available = all(
        item is not None for item in (ff_crc8_ok, p55_crc8_ok, restore_crc8_ok)
    )
    mcu_last_frame_crc8_ok = (
        bool(ff_crc8_ok and p55_crc8_ok and restore_crc8_ok)
        if crc8_available else None
    )
    available_output_checks = [
        item for item in (
            mcu_output_counter_ok, mcu_last_frame_stats_ok, mcu_last_frame_crc8_ok,
            gpio_output_mode_ok, dispoff_level_ok,
        )
        if item is not None
    ]
    mcu_output_execution_ok = (
        all(available_output_checks) if telemetry_supported and available_output_checks else None
    )

    command_roundtrip_ok = all(
        bool(step.get("command", {}).get("success"))
        for step in (ff_step, p55_step)
    )
    readback_roundtrip_ok = all(
        bool(step.get("readback", {}).get("success"))
        for step in (ff_step, p55_step)
    )
    runtime_feedback_supported = all(
        bool(step.get("readback", {}).get("runtime_feedback_supported"))
        for step in (ff_step, p55_step)
    )
    frame_length_ok = all(bool(step.get("frame_length_ok")) for step in (ff_step, p55_step))
    frame_generation_ok = all(bool(step.get("frame_ok")) for step in (ff_step, p55_step))
    debug_mode_transition_ok = all(bool(step.get("debug_mode_ok")) for step in (ff_step, p55_step))
    refresh_counter_ok = (
        ff_delta is not None and ff_delta > 0
        and p55_delta is not None and p55_delta > 0
    )
    restored_to_normal = bool(
        restore.get("command_ok") and restore.get("readback_ok") and restore.get("mode_normal")
    )
    driver_software_ok = bool(
        command_roundtrip_ok
        and readback_roundtrip_ok
        and runtime_feedback_supported
        and frame_length_ok
        and frame_generation_ok
        and debug_mode_transition_ok
        and refresh_counter_ok
        and mcu_output_execution_ok is not False
    )

    diagnostic.update({
        "command_roundtrip_ok": command_roundtrip_ok,
        "readback_roundtrip_ok": readback_roundtrip_ok,
        "runtime_feedback_supported": runtime_feedback_supported,
        "frame_generation_ok": frame_generation_ok,
        "frame_length_ok": frame_length_ok,
        "debug_mode_transition_ok": debug_mode_transition_ok,
        "refresh_counter_ok": refresh_counter_ok,
        "ist3226_extension_state": p55_readback.get("ist3226_extension_state", "absent"),
        "mcu_output_telemetry_supported": telemetry_supported,
        "mcu_gpio_output_latch": (
            p55_driver.get("mcu_gpio_output_latch")
            if telemetry_supported and p55_validity.get("gpio_latch_valid") else None
        ),
        "mcu_gpio_input_level": p55_gpio_input,
        "mcu_gpio_output_mode": p55_gpio_mode,
        "mcu_gpio_output_mode_ok": gpio_output_mode_ok,
        "mcu_dispoff_level_ok": dispoff_level_ok,
        "mcu_output_counter_ok": mcu_output_counter_ok,
        "mcu_fr_activity_ok": mcu_fr_activity_ok,
        "mcu_fr_total_delta": total_fr_delta,
        "mcu_last_frame_stats_ok": mcu_last_frame_stats_ok,
        "mcu_last_frame_crc8_ok": mcu_last_frame_crc8_ok,
        "mcu_output_execution_ok": mcu_output_execution_ok,
        "mcu_output_counter_deltas": telemetry_deltas if telemetry_supported else None,
        "ff_last_frame_stats_ok": ff_frame_stats_ok,
        "pattern_55_last_frame_stats_ok": p55_frame_stats_ok,
        "restore_last_frame_stats_ok": restore_frame_stats_ok,
        "ff_last_frame_crc8_ok": ff_crc8_ok,
        "pattern_55_last_frame_crc8_ok": p55_crc8_ok,
        "restore_last_frame_crc8_ok": restore_crc8_ok,
        "last_frame_crc8": p55_driver.get("last_frame_crc8") if telemetry_supported else None,
        "frame_crc8": {
            "ff": {
                "reported": (ff_readback.get("ist3226_driver") or {}).get("last_frame_crc8"),
                "expected": _lcd_diag_crc8_atm(ff_readback.get("frame_bytes")),
            },
            "pattern_55": {
                "reported": p55_driver.get("last_frame_crc8"),
                "expected": _lcd_diag_crc8_atm(p55_readback.get("frame_bytes")),
            },
            "restore": {
                "reported": restore_driver.get("last_frame_crc8"),
                "expected": _lcd_diag_crc8_atm(restore_readback.get("frame_bytes")),
            },
        } if telemetry_supported else None,
        "driver_software_ok": driver_software_ok,
        "restored_to_normal": restored_to_normal,
        "before_count": before_count,
        "ff_count": ff_count,
        "pattern_55_count": p55_count,
        "ff_count_delta": ff_delta,
        "pattern_55_count_delta": p55_delta,
        "count_delta": total_delta,
        "refresh_counter_delta": total_delta,
        "ff_frame_ok": bool(ff_step.get("frame_ok")),
        "pattern_55_frame_ok": bool(p55_step.get("frame_ok")),
    })

    operation_complete = bool(
        diagnostic["controller_link_ok"]
        and command_roundtrip_ok
        and readback_roundtrip_ok
        and restored_to_normal
    )
    if driver_software_ok and operation_complete:
        if mcu_output_execution_ok is True:
            diagnostic["conclusion"] = (
                "W515 命令闭环、240-bit 缓冲、刷新计数、四脚 GPIO 方向和 /DISPOFF 实际电平正常；"
                "当前硬件仍无法判断波形是否到达 FPC、实体屏是否插入或实际点亮。"
            )
        else:
            diagnostic["conclusion"] = (
                "W515 命令闭环、240-bit 显示缓冲生成和软件刷新计数正常；"
                "当前固件未提供 MCU 输出侧扩展，且硬件无法判断实体屏是否插入或实际点亮。"
            )
    elif not operation_complete:
        diagnostic["conclusion"] = (
            "IST3226 主控侧自检流程未完整闭环，请先处理命令、回读或恢复失败；"
            "实体屏在位仍因硬件无反馈而不可判断。"
        )
    else:
        diagnostic["conclusion"] = (
            "W515 通信可用，但 240-bit 缓冲、调试模式或刷新计数自检未通过；"
            "这属于主控软件输出链异常，尚不能进入实体屏结论。"
        )

    response = {
        "success": operation_complete,
        "transport": "ble",
        "transport_required": "ble",
        "diagnostic": diagnostic,
        "steps": steps,
        "restore": restore,
    }
    if errors:
        response["error"] = "；".join(errors)
    return response


def scope_read_lcd_driver_diagnostic(self, timeout: float = 1.5):
    """串行执行 W515 BLE LCD 自检，防止并发命令破坏 FF/55/恢复闭环。"""
    with _lcd_diag_lock, _upgrade_io_lock, _scope_io_lock:
        return _scope_read_lcd_driver_diagnostic_locked(self, timeout)


def scope_read_measurement(self, timeout: float = 3.0):
    """监听一帧测量结果 (瞄具主动上报, 23 字节参数)。

    不主动发查询(测量由设备触发)，仅在 timeout 内捕获上报帧。
    """
    from core.serial_manager import serial_manager
    from core import scope_protocol as _sp

    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接"}

    collected = bytearray()
    lock = _sc_threading.Lock()

    def _on_data(data: bytes):
        with lock:
            collected.extend(data)

    serial_manager.on_data(_on_data)
    try:
        deadline = _sc_time.monotonic() + max(0.5, float(timeout))
        while _sc_time.monotonic() < deadline:
            _sc_time.sleep(0.05)
            with lock:
                snapshot = bytes(collected)
            for f in _sp.find_frames(snapshot):
                if f["checksum_ok"] and f["length"] >= 23:
                    m = _sp.parse_measurement(f["params"])
                    if m:
                        return {"success": True, "measurement": m,
                                "rx": _sp.hexstr(f["raw"])}
        return {"success": False, "error": "未捕获到测量结果(请触发一次测距)"}
    finally:
        try:
            serial_manager.off_data(_on_data)
        except Exception:
            pass


def scope_trigger_measurement(self, timeout: float = 6.0):
    """V1.5 主动测距: 发送 0x02 触发帧，然后捕获测量结果(23字节参数)。"""
    from core import scope_protocol as _sp
    from core.serial_manager import serial_manager
    tx = _sp.build_measure_trigger()
    trigger_rx_hex = ""
    trigger_ack = None
    # 先发触发帧，只接受 1 字节 ACK；不能把传感器回复误当成触发确认。
    try:
        res = _scope_send_and_wait(self, tx, timeout=1.0, want_len=1)
        if not res.get("success"):
            return {
                "success": False,
                "stage": "trigger_no_ack",
                "error": "W515未确认测距触发命令",
                "tx": _sp.hexstr(tx),
                "raw": res.get("raw", ""),
            }
        trigger_rx_hex = _sp.hexstr(res["frame"]["raw"])
        trigger_ack = _sp.parse_response_ack(res["frame"]["params"])
        if not trigger_ack or not trigger_ack.get("ok"):
            return {
                "success": False,
                "stage": "trigger_rejected",
                "error": "W515收到测距触发但返回失败ACK",
                "tx": _sp.hexstr(tx),
                "trigger_rx": trigger_rx_hex,
                "trigger_ack": trigger_ack,
            }
    except Exception as e:
        return {
            "success": False,
            "stage": "trigger_exception",
            "error": f"测距触发异常: {e}",
            "tx": _sp.hexstr(tx),
            "trigger_rx": trigger_rx_hex,
        }
    if not serial_manager.is_connected():
        return {"success": False, "stage": "disconnected_after_trigger", "error": "未连接(触发后断连)", "tx": _sp.hexstr(tx), "trigger_rx": trigger_rx_hex, "trigger_ack": trigger_ack}
    collected = bytearray()
    lock = _sc_threading.Lock()
    def _on_data(data: bytes):
        with lock:
            collected.extend(data)
    serial_manager.on_data(_on_data)
    try:
        deadline = _sc_time.monotonic() + max(1.0, float(timeout))
        while _sc_time.monotonic() < deadline:
            _sc_time.sleep(0.05)
            with lock:
                snapshot = bytes(collected)
            for f in _sp.find_frames(snapshot):
                if f["checksum_ok"] and f["length"] >= 23:
                    m = _sp.parse_measurement(f["params"])
                    if m:
                        if not m.get("valid", True):
                            return {"success": False,
                                    "stage": "device_failed",
                                    "error": "设备返回测距失败/无效结果",
                                    "measurement": m,
                                    "tx": _sp.hexstr(tx),
                                    "trigger_rx": trigger_rx_hex,
                                    "trigger_ack": trigger_ack,
                                    "rx": _sp.hexstr(f["raw"])}
                        return {"success": True, "measurement": m,
                                "stage": "measurement_ok",
                                "tx": _sp.hexstr(tx),
                                "trigger_rx": trigger_rx_hex,
                                "trigger_ack": trigger_ack,
                                "rx": _sp.hexstr(f["raw"])}
        return {"success": False,
                "stage": "measurement_no_reply",
                "error": "W515已确认触发，但未收到测距结果(N32/光学无回包)",
                "tx": _sp.hexstr(tx),
                "trigger_rx": trigger_rx_hex,
                "trigger_ack": trigger_ack,
                "raw": _sp.hexstr(bytes(collected))}
    finally:
        try:
            serial_manager.off_data(_on_data)
        except Exception:
            pass


def _scope_ballistic_solve_transaction(self, params: dict, timeout: float = 2.0):
    """弹道板单次闭环事务: 进入专用模式，发送一次查询，接收一次回复后自动退出。"""
    from core import scope_protocol as _sp
    try:
        tx = _sp.build_ballistic_query(params or {})
    except Exception as e:
        return {"success": False, "error": f"参数编码失败: {e}"}

    # N32 owns the board-side timeout (1.8 s). Keep enough host/W515 margin so
    # its terminal status wins over the W515 fallback watchdog.
    wait_s = max(2.5, float(timeout or 2.0))
    reply_timeout_ms = max(200, min(int(wait_s * 1000), 60000))
    total_timeout_ms = max(5000, reply_timeout_ms + 1500)

    with _upgrade_io_lock:
        entered = upgrade_proxy_enter_ballistic(
            self,
            reply_timeout_ms=reply_timeout_ms,
            total_ms=total_timeout_ms,
            timeout_ms=3000,
        )
        if not entered.get("success"):
            return {
                "success": False,
                "stage": "ballistic_proxy_enter",
                "error": entered.get("error") or "进入弹道板事务失败",
                "proxy": entered,
                "tx": _sp.hexstr(tx),
            }

        device_terminal_confirmed = False
        terminal_reason = "ballistic_host_timeout_without_terminal"
        try:
            # 只允许一次查询；失败时不做第二次自动发送。
            res = _scope_send_and_wait(self, tx, wait_s + 0.75, want_len=13)
            if not res.get("success"):
                terminal = _proxy_terminal_status_from_raw(res.get("raw", ""))
                status = int((terminal or {}).get("status", -1))
                if status in (0x10, 0x11, 0x12, 0x13, 0x14, 0x15):
                    device_terminal_confirmed = True
                    terminal_reason = "ballistic_validated_error_terminal"
                stage_by_status = {
                    0x10: "ballistic_bad_query",
                    0x11: "ballistic_w515_timeout",
                    0x12: "ballistic_w515_bad_reply",
                    0x13: "ballistic_n32_board_timeout",
                    0x14: "ballistic_n32_bad_reply",
                    0x15: "ballistic_n32_driver_error",
                }
                error_by_status = {
                    0x10: "W515拒绝了无效的52字节弹道查询",
                    0x11: "W515等待超时，且没有收到N32的弹道事务终态消息",
                    0x12: "W515收到的旧式23字节弹道回复无效",
                    0x13: "N32已发出查询，但弹道板在1.8秒内没有返回任何字节",
                    0x14: "N32收到弹道板数据，但长度、校验或帧结构无效",
                    0x15: "N32的USART2初始化回读或DMA发送检查失败",
                }
                return {
                    "success": False,
                    "stage": stage_by_status.get(status, "ballistic_no_reply"),
                    "error": error_by_status.get(status, res.get("error") or "弹道板无有效回复"),
                    "proxy_status": None if status < 0 else status,
                    "proxy_status_name": _PROXY_ERR_NAMES.get(status, "unknown") if status >= 0 else None,
                    "raw": res.get("raw", ""),
                    "tx": _sp.hexstr(tx),
                }

            frame = res["frame"]
            # A validated 23-byte reply is the success terminal for the
            # one-query/one-reply data plane. W515 closes the mode immediately.
            device_terminal_confirmed = True
            terminal_reason = "ballistic_validated_reply_terminal"
            data = _sp.parse_ballistic_reply(frame["params"])
            if data is None:
                return {
                    "success": False,
                    "stage": "ballistic_bad_reply",
                    "error": "弹道板回复参数区不足13字节",
                    "rx": _sp.hexstr(frame["raw"]),
                    "tx": _sp.hexstr(tx),
                }

            # 固件在UART接收中断置完成标志，由主循环恢复普通UART模式。
            _sc_time.sleep(0.05)
            return {
                "success": True,
                "stage": "ballistic_complete",
                "result": data,
                "tx": _sp.hexstr(tx),
                "rx": _sp.hexstr(frame["raw"]),
            }
        finally:
            if device_terminal_confirmed:
                _sc_time.sleep(0.10)
            upgrade_proxy_clear_local(
                self,
                reason=terminal_reason,
                device_state_confirmed=device_terminal_confirmed,
            )


def scope_ballistic_solve(self, params: dict, timeout: float = 2.0):
    """弹道板事务外层：先完成通信闭环，再追加上位机证据缓存。

    缓存绝不能进入升级 I/O 锁，也不能改写设备事务的成功/失败结论。
    即使本地 C 对照或磁盘写入失败，调用方仍得到真实的设备结果，
    只会额外看到 cache_error。
    """
    response = _scope_ballistic_solve_transaction(self, params, timeout)
    response = dict(response or {})
    try:
        from core.ballistics_device_cache import record_transaction

        cached = record_transaction(
            params or {},
            response.get("tx", ""),
            response,
            # 当前上位机可能通过 BLE 或直连串口接入 W515，不能伪称所有记录都是 BLE。
            source="upper_host_w515_n32_transaction",
        )
        response["cache"] = cached
    except Exception as exc:
        # 设备事务已经结束，缓存是旁路证据，不能用它覆盖硬件原始结论。
        response["cache_error"] = str(exc)
    # 缓存保留外板原始协议字典；缓存完成后再给在线 API 追加完整落点视图，
    # 防止历史记录的严格帧解析校验被展示字段干扰。
    if response.get("success") and isinstance(response.get("result"), dict):
        try:
            from core import scope_protocol as _sp
            from core.ballistics_adjudication import external_board_impact_offset

            tx_bytes = bytes.fromhex(str(response.get("tx") or ""))
            wire = _sp.parse_ballistic_query(tx_bytes) or dict(params or {})
            coordinate_view = external_board_impact_offset(response["result"], wire)
            response["result"] = {**response["result"], **coordinate_view}
        except Exception as exc:
            response["coordinate_error"] = str(exc)
    return response


def scope_ballistic_core_build(self):
    """Build/reload the local portable C ballistics core DLL."""
    try:
        from core.ballistics_runner import reload_ballistics_lib
        return reload_ballistics_lib()
    except Exception as e:
        return {"success": False, "error": str(e)}


def scope_ballistic_solve_local(self, params: dict):
    """Local C ballistics solve. Same C core is intended for firmware porting."""
    try:
        from core.ballistics_runner import solve_ballistics_local
        return solve_ballistics_local(params or {})
    except Exception as e:
        return {"success": False, "error": str(e)}


def scope_ballistic_device_cache_summary(self):
    """读取设备弹道板缓存概览；不会向 W515/N32 或外部板发送任何数据。"""
    try:
        from core.ballistics_device_cache import cache_summary
        result = cache_summary()
        if isinstance(result, dict):
            result["cache_only"] = True
            result["device_io_performed"] = False
        return result
    except Exception as exc:
        return {
            "success": False,
            "cache_only": True,
            "device_io_performed": False,
            "error": str(exc),
        }


def scope_ballistic_device_cache_list(self, limit: int = 20):
    """列出设备弹道板的最近缓存摘要；完整原始帧须按记录 ID 单独读取。"""
    try:
        from core.ballistics_device_cache import list_records
        result = list_records(limit)
        if isinstance(result, dict):
            result["cache_only"] = True
            result["device_io_performed"] = False
        return result
    except Exception as exc:
        return {
            "success": False,
            "cache_only": True,
            "device_io_performed": False,
            "error": str(exc),
            "items": [],
        }


def scope_ballistic_device_cache_get(self, record_id: str):
    """读取一条设备弹道板完整记录，不触发任何设备通信。"""
    try:
        from core.ballistics_device_cache import get_record
        result = get_record(record_id)
        if isinstance(result, dict):
            result["cache_only"] = True
            result["device_io_performed"] = False
        return result
    except Exception as exc:
        return {
            "success": False,
            "cache_only": True,
            "device_io_performed": False,
            "error": str(exc),
        }


def scope_ballistic_device_cache_resolve(self, params: dict | None = None, tx_hex: str | None = None):
    """按量化后的 52B 查询帧只读解析外部弹道板缓存。

    该接口只读取磁盘缓存，不进入弹道透传，也不访问 BLE、W515、N32
    或外部弹道板。调用方可用 ``device_io_performed`` 做防误触发审计。
    """
    try:
        from core.ballistics_device_cache import resolve_external_board
        result = resolve_external_board(params=params, tx_hex=tx_hex)
        if isinstance(result, dict):
            result["device_io_performed"] = False
            result.setdefault("cache_only", True)
        return result
    except Exception as exc:
        return {
            "success": False,
            "cache_only": True,
            "device_io_performed": False,
            "error": str(exc),
        }


def scope_ballistic_closure_summary(self):
    """读取三方弹道闭环概览；不执行任何设备 I/O。"""
    try:
        from core.ballistics_closure_db import summary
        result = summary()
        if isinstance(result, dict):
            result["device_io_performed"] = False
            result.setdefault("cache_only", True)
        return result
    except Exception as exc:
        return {
            "success": False,
            "cache_only": True,
            "device_io_performed": False,
            "error": str(exc),
        }


def scope_ballistic_closure_list(self, limit: int = 100, offset: int = 0):
    """分页读取外部板、模块化前 C、模块化后 C 的一一对应表。"""
    try:
        from core.ballistics_closure_db import list_cases
        result = list_cases(limit=limit, offset=offset)
        if isinstance(result, dict):
            result["device_io_performed"] = False
            result.setdefault("cache_only", True)
        return result
    except Exception as exc:
        return {
            "success": False,
            "cache_only": True,
            "device_io_performed": False,
            "error": str(exc),
        }


def scope_ballistic_closure_get_by_tx(self, tx_hex: str):
    """按实际 52B TX 帧读取单个三方闭环详情；不访问设备。"""
    try:
        from core.ballistics_closure_db import get_case_by_tx
        result = get_case_by_tx(tx_hex)
        if isinstance(result, dict):
            result["device_io_performed"] = False
            result.setdefault("cache_only", True)
        return result
    except Exception as exc:
        return {
            "success": False,
            "cache_only": True,
            "device_io_performed": False,
            "error": str(exc),
        }


def scope_ballistic_adjudication_summary(self):
    """读取外板、当前 C 与独立 RK4 缓存的裁决摘要；绝不访问设备。"""
    try:
        from core.ballistics_adjudication import summary
        result = summary()
        if isinstance(result, dict):
            result["cache_only"] = True
            result["device_io_performed"] = False
        return result
    except Exception as exc:
        return {
            "success": False,
            "cache_only": True,
            "device_io_performed": False,
            "error": str(exc),
            "summary": {},
        }


def scope_ballistic_adjudication_list(
    self,
    limit: int = 200,
    offset: int = 0,
    model: str | None = None,
    winner: str | None = None,
):
    """分页读取算法裁决表；筛选只作用于本地缓存副本。"""
    try:
        from core.ballistics_adjudication import list_cases
        result = list_cases(limit=limit, offset=offset, model=model, winner=winner)
        if isinstance(result, dict):
            result["cache_only"] = True
            result["device_io_performed"] = False
        return result
    except Exception as exc:
        return {
            "success": False,
            "cache_only": True,
            "device_io_performed": False,
            "error": str(exc),
            "rows": [],
        }


def scope_ballistic_adjudication_get(self, identifier):
    """按案例 ID、52B 哈希或完整 TX 读取单条裁决详情。"""
    try:
        from core.ballistics_adjudication import get_case
        result = get_case(identifier)
        if isinstance(result, dict):
            result["cache_only"] = True
            result["device_io_performed"] = False
        return result
    except Exception as exc:
        return {
            "success": False,
            "cache_only": True,
            "device_io_performed": False,
            "error": str(exc),
        }


def scope_ballistic_external_board_model_summary(self):
    """读取外部弹道板黑盒模型覆盖；不访问 BLE、N32 或外板。"""
    try:
        from core.ballistics_external_board_model import summary
        result = summary()
        if isinstance(result, dict):
            result["cache_only"] = True
            result["device_io_performed"] = False
        return result
    except Exception as exc:
        return {
            "success": False, "cache_only": True, "device_io_performed": False,
            "error": str(exc), "curves": [],
        }


def scope_ballistic_external_board_model_list(self, model: str | None = None):
    """列出构建外板黑盒模型的正式缓存样本；只读。"""
    try:
        from core.ballistics_external_board_model import list_samples
        result = list_samples(model=model)
        if isinstance(result, dict):
            result["cache_only"] = True
            result["device_io_performed"] = False
        return result
    except Exception as exc:
        return {
            "success": False, "cache_only": True, "device_io_performed": False,
            "error": str(exc), "samples": [],
        }


def scope_ballistic_external_board_model_predict(self, params: dict | None = None):
    """从正式缓存预测外板响应；未覆盖输入拒绝而非调用本地 C 补值。"""
    try:
        from core.ballistics_external_board_model import predict
        result = predict(params or {})
        if isinstance(result, dict):
            result["cache_only"] = True
            result["device_io_performed"] = False
        return result
    except Exception as exc:
        return {
            "success": False, "cache_only": True, "device_io_performed": False,
            "error": str(exc), "prediction_available": False,
        }


def scope_ballistic_external_board_fit_summary(self, options: dict | None = None):
    """读取外部弹道板兼容拟合摘要；只用缓存，不访问设备。"""
    try:
        from core.ballistics_external_board_fit import summary
        result = summary(options or {})
        if isinstance(result, dict):
            result["cache_only"] = True
            result["device_io_performed"] = False
        return result
    except Exception as exc:
        return {
            "success": False, "cache_only": True, "device_io_performed": False,
            "error": str(exc), "candidate_summaries": [], "rows": [],
        }


def scope_ballistic_external_board_fit_run(self, options: dict | None = None):
    """运行外部弹道板兼容拟合评估；返回候选模型和逐例误差表。"""
    try:
        from core.ballistics_external_board_fit import evaluate
        result = evaluate(options or {})
        if isinstance(result, dict):
            result["cache_only"] = True
            result["device_io_performed"] = False
        return result
    except Exception as exc:
        return {
            "success": False, "cache_only": True, "device_io_performed": False,
            "error": str(exc), "candidate_summaries": [], "rows": [],
        }


def scope_ballistic_external_board_fit_export_profile(self, options: dict | None = None):
    """从完整缓存导出外板兼容 C profile；只写本地制品，不访问任何设备。"""
    try:
        from core.ballistics_external_board_fit import export_profile

        return export_profile(options or {})
    except Exception as exc:
        return {
            "success": False,
            "cache_only": True,
            "device_io_performed": False,
            "workspace_write_performed": False,
            "sdk_sync_performed": False,
            "error": str(exc),
        }


def scope_ballistic_external_board_fit_verify_profile(self, options: dict | None = None):
    """编译临时 DLL 验证已导出 profile；不覆盖 SDK，也不访问真实设备。"""
    try:
        from core.ballistics_external_board_fit import verify_profile

        profile_id = str((options or {}).get("profile_id") or "")
        if not profile_id:
            return {
                "success": False,
                "cache_only": True,
                "device_io_performed": False,
                "workspace_write_performed": False,
                "verified": False,
                "error": "缺少 profile_id；请先导出 C profile",
            }
        return verify_profile(profile_id)
    except Exception as exc:
        return {
            "success": False,
            "cache_only": True,
            "device_io_performed": False,
            "workspace_write_performed": False,
            "verified": False,
            "error": str(exc),
        }


def scope_ballistic_external_board_fit_sync_profile(self, options: dict | None = None):
    """显式确认后同步已验证 profile 到 SDK；不会编译、升级或刷写 N32。"""
    try:
        from core.ballistics_external_board_fit import sync_profile_to_sdk

        cfg = options or {}
        profile_id = str(cfg.get("profile_id") or "")
        if not profile_id:
            return {
                "success": False,
                "cache_only": True,
                "device_io_performed": False,
                "workspace_write_performed": False,
                "synced_to_sdk": False,
                "error": "缺少 profile_id；请先导出并验证 C profile",
            }
        return sync_profile_to_sdk(profile_id, confirmed=bool(cfg.get("confirmed", False)))
    except Exception as exc:
        return {
            "success": False,
            "cache_only": True,
            "device_io_performed": False,
            "workspace_write_performed": False,
            "synced_to_sdk": False,
            "error": str(exc),
        }


def scope_ballistic_device_cache_import_serial_capture(self, tx_hex: str, rx_hex: str, requested_params: dict | None = None):
    """导入人工直连串口抓包；来源固定标记为非 BLE/N32 闭环。"""
    try:
        from core.ballistics_device_cache import import_serial_capture
        return import_serial_capture(tx_hex, rx_hex, requested_params)
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def scope_ballistic_regression_run(self, params: dict | None = None):
    """Run local C vs cached py_ballisticcalc reference regression."""
    try:
        from core.ballistics_regression import run_regression

        cfg = params or {}
        return run_regression(
            matrix=str(cfg.get("matrix") or "coverage"),
            use_cache=bool(cfg.get("use_cache", True)),
            refresh_cache=bool(cfg.get("refresh_cache", False)),
            write_run=bool(cfg.get("write_run", True)),
            export_logs=bool(cfg.get("export_logs", True)),
        )
    except Exception as e:
        return {"success": False, "error": str(e)}


def scope_ballistic_regression_list(self, limit: int = 20):
    """List recorded ballistic regression runs."""
    try:
        from core.ballistics_regression import list_runs
        return list_runs(limit)
    except Exception as e:
        return {"success": False, "error": str(e), "runs": []}


def scope_ballistic_regression_get(self, run_id: str):
    """Read one recorded ballistic regression run by id."""
    try:
        from core.ballistics_regression import get_run
        return get_run(run_id)
    except Exception as e:
        return {"success": False, "error": str(e)}


def scope_send_raw(self, hex_str: str, timeout: float = 1.5):
    """发送任意 hex 帧并捕获 FE..EF 回复(调试用)。"""
    from core import scope_protocol as _sp
    try:
        tx = bytes.fromhex(hex_str.replace(" ", "").replace(",", ""))
    except Exception as e:
        return {"success": False, "error": f"hex 解析失败: {e}"}
    res = _scope_send_and_wait(self, tx, timeout, want_len=None)
    if not res.get("success"):
        return {"success": False, "error": res.get("error"), "raw": res.get("raw", ""),
                "tx": _sp.hexstr(tx)}
    frame = res["frame"]
    return {"success": True, "tx": _sp.hexstr(tx), "rx": _sp.hexstr(frame["raw"]),
            "params": _sp.hexstr(frame["params"])}


def _upgrade_crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte_val in data:
        crc ^= byte_val
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
            crc &= 0xFFFF
    return crc & 0xFFFF


def _upgrade_hex(data: bytes) -> str:
    return data.hex(" ").upper()


def _upgrade_hex_brief(value, limit: int = 384) -> str:
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray)):
        text = _upgrade_hex(bytes(value))
    else:
        text = str(value or "")
    text = " ".join(text.replace(",", " ").split())
    if limit > 0 and len(text) > limit:
        return text[:limit] + f" ...({len(text)} chars)"
    return text


def _upgrade_transport_name() -> str:
    try:
        ser = getattr(serial_manager, "_serial", None)
        transport = str(getattr(serial_manager, "_transport", "") or "")
        port = str(getattr(serial_manager, "_port", "") or "")
        ser_name = ser.__class__.__name__ if ser is not None else "None"
        return f"{transport or 'unknown'}:{port or '-'}:{ser_name}"
    except Exception:
        return "unknown"


def _upgrade_wait_diag(result: dict | None, *, limit: int = 384) -> str:
    if not isinstance(result, dict):
        return ""
    parts = []
    for key, label in (
        ("rx", "RX"),
        ("raw", "RAW"),
        ("n32_raw", "N32_RAW"),
        ("tx", "TX"),
    ):
        value = _upgrade_hex_brief(result.get(key), limit)
        if value:
            parts.append(f"{label}={value}")
    proxy = result.get("proxy_diag")
    if proxy:
        if isinstance(proxy, (list, tuple)):
            proxy_text = " ; ".join(str(x) for x in proxy[:4])
        else:
            proxy_text = str(proxy)
        parts.append(f"PROXY={_upgrade_hex_brief(proxy_text, limit)}")
    for key, label in (
        ("rx_len", "rx_len"),
        ("clean_len", "clean_len"),
        ("timeout_ms", "timeout"),
        ("elapsed_ms", "elapsed"),
        ("expected_cmd", "expect"),
        ("transport", "transport"),
    ):
        value = result.get(key)
        if value not in (None, ""):
            suffix = "ms" if key in ("timeout_ms", "elapsed_ms") else ""
            if key == "expected_cmd" and isinstance(value, int):
                parts.append(f"{label}=0x{value:02X}")
            else:
                parts.append(f"{label}={value}{suffix}")
    for key, label in (
        ("verify_addr", "verify_addr"),
        ("verify_size", "verify_size"),
        ("expected_crc32", "expected_crc"),
        ("actual_crc32", "actual_crc"),
    ):
        value = result.get(key)
        if value not in (None, ""):
            parts.append(f"{label}={value}")
    return " | ".join(parts)


def _is_glpx_diag_frame(frame: bytes) -> bool:
    return bool(
        frame and len(frame) >= 11 and
        frame[0] == 0xAA and frame[1] == _PROXY_REQ_CMD and
        frame[4:8] == _PROXY_MAGIC and frame[8] >= 0x80
    )


def _is_proxy_event_frame(frame: bytes) -> bool:
    return bool(
        frame and len(frame) >= 19 and
        frame[0] == 0xAA and frame[1] == _PROXY_RESP_CMD and
        frame[4:8] == _PROXY_EVENT_MAGIC
    )


def _parse_proxy_event_frame(frame: bytes) -> dict:
    if not _is_proxy_event_frame(frame):
        return {}
    payload_len = (frame[2] << 8) | frame[3]
    if payload_len < 13 or len(frame) < 4 + payload_len + 2:
        return {}
    payload = frame[4:4 + payload_len]
    event = payload[4]
    seq = (payload[5] << 8) | payload[6]
    cmd = payload[7]
    status = payload[8]
    value = int.from_bytes(payload[9:13], "big")
    names = {
        0x81: "w515_tx_to_n32",
        0x82: "n32_first_byte",
        0x83: "n32_reply_timeout",
        0x84: "n32_frame_crc_ok",
        0x85: "n32_frame_crc_bad",
        0x86: "n32_frame_mirror",
    }
    out = {
        "event": event,
        "name": names.get(event, f"event_0x{event:02X}"),
        "seq": seq,
        "cmd": cmd,
        "status": status,
        "value": value,
        "rx": _upgrade_hex(frame),
    }
    if event == 0x86 and payload_len > 13:
        mirror = bytes(payload[13:])
        out["frame"] = mirror.hex().upper()
        out["frame_rx"] = _upgrade_hex(mirror)
        out["frame_len"] = len(mirror)
    return out


def _find_glpx_diag_frames(data: bytes) -> list[bytes]:
    frames = []
    pos = 0
    while pos < len(data):
        sof7e = data.find(b"\xAA\x7E", pos)
        soffe = data.find(b"\xAA\xFE", pos)
        candidates = [x for x in (sof7e, soffe) if x >= 0]
        if not candidates:
            break
        sof = min(candidates)
        if len(data) - sof < 11:
            break
        payload_len = (data[sof + 2] << 8) | data[sof + 3]
        if payload_len < 5 or payload_len > 4096:
            pos = sof + 1
            continue
        total_len = 4 + payload_len + 2
        if len(data) - sof < total_len:
            break
        frame = data[sof:sof + total_len]
        recv_crc = (frame[-2] << 8) | frame[-1]
        calc_crc = _upgrade_crc16(frame[:-2])
        if recv_crc == calc_crc and (_is_glpx_diag_frame(frame) or _is_proxy_event_frame(frame)):
            frames.append(frame)
            pos = sof + total_len
        else:
            pos = sof + 1
    return frames


def _strip_glpx_diag_frames(data: bytes) -> tuple[bytes, list[bytes]]:
    out = bytearray()
    frames = []
    pos = 0
    while pos < len(data):
        sof7e = data.find(b"\xAA\x7E", pos)
        soffe = data.find(b"\xAA\xFE", pos)
        candidates = [x for x in (sof7e, soffe) if x >= 0]
        if not candidates:
            out.extend(data[pos:])
            break
        sof = min(candidates)
        out.extend(data[pos:sof])
        if len(data) - sof < 11:
            out.extend(data[sof:])
            break
        payload_len = (data[sof + 2] << 8) | data[sof + 3]
        if payload_len < 5 or payload_len > 4096:
            out.append(data[sof])
            pos = sof + 1
            continue
        total_len = 4 + payload_len + 2
        if len(data) - sof < total_len:
            out.extend(data[sof:])
            break
        frame = data[sof:sof + total_len]
        recv_crc = (frame[-2] << 8) | frame[-1]
        calc_crc = _upgrade_crc16(frame[:-2])
        if recv_crc == calc_crc and (_is_glpx_diag_frame(frame) or _is_proxy_event_frame(frame)):
            frames.append(frame)
            pos = sof + total_len
        else:
            out.append(data[sof])
            pos = sof + 1
    return bytes(out), frames


def _glpx_diag_summary(frames: list[bytes]) -> list[str]:
    names = {
        0x81: "ble_to_n32",
        0x82: "n32_to_ble_first",
        0x83: "n32_reply_timeout",
        0x84: "n32_frame_crc_ok",
        0x85: "n32_frame_crc_bad",
        0x86: "n32_frame_mirror",
    }
    summary = []
    for frame in frames or []:
        if _is_proxy_event_frame(frame):
            ev = _parse_proxy_event_frame(frame)
            event = int(ev.get("event", 0) or 0)
            summary.append(
                f"0x{event:02X}:{ev.get('name')}:"
                f"seq={int(ev.get('seq', 0) or 0)}:"
                f"cmd=0x{int(ev.get('cmd', 0) or 0):02X}:"
                f"st=0x{int(ev.get('status', 0) or 0):02X}:"
                f"value=0x{int(ev.get('value', 0) or 0):08X}:"
                f"{_upgrade_hex(frame)}"
            )
        else:
            mode = frame[8] if len(frame) > 8 else 0
            summary.append(f"0x{mode:02X}:{names.get(mode, 'legacy_diag')}:{_upgrade_hex(frame)}")
    return summary


def _proxy_diag_find_mirror_frame(frames: list[bytes], expected_cmd: int | None = None):
    expected_rsp = ((expected_cmd | 0x80) & 0xFF) if expected_cmd is not None else None
    for frame in frames or []:
        ev = _parse_proxy_event_frame(frame)
        if int(ev.get("event", -1)) != 0x86:
            continue
        mirror_hex = str(ev.get("frame") or "")
        if not mirror_hex:
            continue
        try:
            mirror = bytes.fromhex(mirror_hex)
        except Exception:
            continue
        if expected_rsp is not None:
            if len(mirror) < 2 or mirror[0] != 0xAA or mirror[1] != expected_rsp:
                continue
        found = _find_upgrade_response_frame(mirror, expected_cmd)
        if found is not None:
            return found
    return None


def _proxy_diag_find_mirror_frames(frames: list[bytes], expected_cmd: int | None = None):
    found_frames = []
    expected_rsp = ((expected_cmd | 0x80) & 0xFF) if expected_cmd is not None else None
    for frame in frames or []:
        ev = _parse_proxy_event_frame(frame)
        if int(ev.get("event", -1)) != 0x86:
            continue
        mirror_hex = str(ev.get("frame") or "")
        if not mirror_hex:
            continue
        try:
            mirror = bytes.fromhex(mirror_hex)
        except Exception:
            continue
        if expected_rsp is not None:
            if len(mirror) < 2 or mirror[0] != 0xAA or mirror[1] != expected_rsp:
                continue
        parsed = _find_upgrade_response_frame(mirror, expected_cmd)
        if parsed is not None:
            found_frames.append(parsed)
    return found_frames


def _find_upgrade_response_frames(data: bytes, expected_cmd: int | None = None,
                                  max_count: int | None = None):
    frames = []
    buf = bytes(data or b"")
    while buf and (max_count is None or len(frames) < int(max_count)):
        frame = _find_upgrade_response_frame(buf, expected_cmd)
        if frame is None:
            break
        frames.append(frame)
        idx = buf.find(frame)
        if idx < 0:
            break
        buf = buf[idx + len(frame):]
    return frames


def _find_n32_short_ack_frame(data: bytes, expected_cmd: int | None = None):
    if expected_cmd is None:
        return None
    expected_rsp = (expected_cmd | 0x80) & 0xFF
    pos = 0
    while pos < len(data):
        sof = data.find(b"\xAA", pos)
        if sof < 0 or len(data) - sof < 6:
            return None
        if data[sof + 1] == expected_rsp and data[sof + 2] == 0x00 and data[sof + 3] == 0x00:
            recv_crc = (data[sof + 4] << 8) | data[sof + 5]
            calc_crc = _upgrade_crc16(data[sof + 1:sof + 4])
            if recv_crc == calc_crc:
                if len(data) - sof >= 7 and data[sof + 6] == 0x55:
                    return data[sof:sof + 7]
                return data[sof:sof + 6]
        pos = sof + 1
    return None


def _find_upgrade_response_frame(data: bytes, expected_cmd: int | None = None):
    pos = 0
    scan_data = data
    if expected_cmd is not None:
        scan_data, _ = _strip_glpx_diag_frames(data)
        short_ack = _find_n32_short_ack_frame(scan_data, expected_cmd)
        if short_ack is not None:
            return short_ack
    while pos < len(scan_data):
        sof = scan_data.find(b"\xAA", pos)
        if sof < 0:
            return None
        if len(scan_data) - sof < 7:
            return None

        cmd = scan_data[sof + 1]
        data_len = (scan_data[sof + 2] << 8) | scan_data[sof + 3]

        is_proxy = (expected_cmd is None)
        total_len = 4 + data_len + (2 if is_proxy else 3)

        if data_len > 4096:
            pos = sof + 1
            continue
        if len(scan_data) - sof < total_len:
            return None

        frame = scan_data[sof:sof + total_len]

        if is_proxy and _is_glpx_diag_frame(frame):
            pos = sof + total_len
            continue

        if is_proxy and (cmd != _PROXY_REQ_CMD or frame[4:8] != _PROXY_MAGIC):
            pos = sof + 1
            continue

        if not is_proxy and frame[-1] != 0x55:
            pos = sof + 1
            continue

        if not is_proxy and cmd != ((expected_cmd | 0x80) & 0xFF):
            pos = sof + 1
            continue

        if is_proxy:
            recv_crc = (frame[-2] << 8) | frame[-1]
            calc_crc = _upgrade_crc16(frame[:-2])
        else:
            recv_crc = (frame[-3] << 8) | frame[-2]
            calc_crc = _upgrade_crc16(frame[1:-3])
            if recv_crc != calc_crc and expected_cmd is not None and expected_cmd >= 0x31:
                calc_crc = _upgrade_crc16(frame[:-3])
        if recv_crc != calc_crc:
            pos = sof + 1
            continue

        return frame

    return None


def _upgrade_is_ble_channel() -> bool:
    ser = getattr(serial_manager, "_serial", None)
    transport = str(getattr(serial_manager, "_transport", "") or "")
    port = str(getattr(serial_manager, "_port", "") or "")
    return bool(
        transport == "ble" or
        port.startswith("ble://") or
        (ser is not None and ser.__class__.__name__ == "BleSerial")
    )


def _upgrade_ble_address() -> str:
    ser = getattr(serial_manager, "_serial", None)
    return (
        _normalize_ble_address(getattr(serial_manager, "_port", "")) or
        _normalize_ble_address(getattr(ser, "_addr", "")) or
        _normalize_ble_address(getattr(serial_manager, "_last_ble_addr", ""))
    )


def _upgrade_ble_alive() -> bool:
    if not _upgrade_is_ble_channel():
        return True
    ser = getattr(serial_manager, "_serial", None)
    if ser is None:
        return False
    try:
        return bool(getattr(ser, "is_open", False))
    except Exception:
        return False


def _upgrade_refresh_ble_connection(self, reason: str):
    addr = _upgrade_ble_address()
    if not addr:
        return {"success": False, "error": "BLE地址未知，无法自动重连"}

    _runtime.logger.warning(f"[升级][BLE] 通道失效，快速重连 {addr}: {reason}")
    try:
        serial_manager.disconnect()
    except Exception as e:
        _runtime.logger.warning(f"[升级][BLE] 清理旧BLE句柄失败: {e}")
    result = _debug_connect_ble(self, addr, None, quick=True)
    if not isinstance(result, dict) or not result.get("success"):
        return result if isinstance(result, dict) else {"success": False, "error": str(result)}

    try:
        if _original_upgrade_start is not None:
            _original_upgrade_start(self)
    except Exception as e:
        _runtime.logger.warning(f"[升级][BLE] 重连后暂停读线程失败: {e}")
    _set_raw_debug_exclusive(True)
    result["refreshed"] = True
    return result


def _upgrade_send_and_wait_once(tx: bytes, expected_cmd: int, timeout_ms: int):
    """Send one Boot SDK request and wait for the expected response frame."""

    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接"}
    ser = getattr(serial_manager, "_serial", None)
    if ser is None:
        return {"success": False, "error": "底层串口未打开"}

    collected = bytearray()
    rx_cursor = 0
    started = _sc_time.monotonic()
    try:
        rx_cursor = _upgrade_reset_rx_buffers(ser)

        try:
            write_ok = serial_manager.write(tx)
        except Exception as e:
            return {
                "success": False,
                "error": str(e) or "发送失败",
                "write_failed": True,
                "tx": _upgrade_hex(tx),
                "expected_cmd": expected_cmd,
                "transport": _upgrade_transport_name(),
            }
        if not write_ok:
            return {
                "success": False,
                "error": "发送失败",
                "tx": _upgrade_hex(tx),
                "expected_cmd": expected_cmd,
                "transport": _upgrade_transport_name(),
            }

        timeout_s = max(0.2, float(timeout_ms or 3000) / 1000.0)
        deadline = _sc_time.monotonic() + timeout_s
        while _sc_time.monotonic() < deadline:
            try:
                chunk, rx_cursor = _upgrade_read_rx_available(ser, rx_cursor)
            except Exception as e:
                raw_err = bytes(collected)
                return {
                    "success": False,
                    "error": str(e),
                    "raw": _upgrade_hex(raw_err),
                    "rx_len": len(raw_err),
                    "tx": _upgrade_hex(tx),
                    "expected_cmd": expected_cmd,
                    "timeout_ms": timeout_ms,
                    "elapsed_ms": int((_sc_time.monotonic() - started) * 1000),
                    "transport": _upgrade_transport_name(),
                }
            if chunk:
                collected.extend(chunk)
                raw_now = bytes(collected)
                clean_now, diag_frames = _strip_glpx_diag_frames(raw_now)
                frame = _find_upgrade_response_frame(raw_now, expected_cmd)
                mirror_frame = None if frame is not None else _proxy_diag_find_mirror_frame(diag_frames, expected_cmd)
                if mirror_frame is not None:
                    frame = mirror_frame
                if frame is not None:
                    return {
                        "success": True,
                        "data": frame.hex().upper(),
                        "rx": _upgrade_hex(frame),
                        "raw": _upgrade_hex(raw_now),
                        "n32_raw": _upgrade_hex(clean_now),
                        "proxy_diag": _glpx_diag_summary(diag_frames),
                        "recovered_from_proxy_mirror": bool(mirror_frame is not None),
                        "tx": _upgrade_hex(tx),
                        "rx_len": len(raw_now),
                        "clean_len": len(clean_now),
                        "expected_cmd": expected_cmd,
                        "timeout_ms": timeout_ms,
                        "elapsed_ms": int((_sc_time.monotonic() - started) * 1000),
                        "transport": _upgrade_transport_name(),
                    }
            else:
                _sc_time.sleep(0.002)

        raw = bytes(collected)
        clean_raw, diag_frames = _strip_glpx_diag_frames(raw)
        err = "响应超时"
        rsp_cmd = (expected_cmd | 0x80) & 0xFF
        ok_ev = _proxy_diag_find_event(diag_frames, 0x84, rsp_cmd, 0x00)
        bad_ev = _proxy_diag_find_event(diag_frames, 0x85, rsp_cmd)
        timeout_ev = _proxy_diag_find_event(diag_frames, 0x83)
        if ok_ev:
            value = int(ok_ev.get("value", 0) or 0)
            err = (
                f"W515已确认N32回包CRC OK，但PC未匹配到原始N32帧"
                f"(len={(value >> 16) & 0xFFFF}, crc=0x{value & 0xFFFF:04X})"
            )
        elif bad_ev:
            value = int(bad_ev.get("value", 0) or 0)
            err = f"W515收到N32回包但CRC/帧格式异常(value=0x{value:08X})"
        elif timeout_ev:
            err = "W515转发后等待N32回复超时"
        elif diag_frames and clean_raw:
            err = "响应超时，已过滤代理诊断帧，剩余疑似N32原始回包未匹配"
        elif diag_frames:
            err = "响应超时，仅收到主控代理诊断帧，未收到N32有效回包"
        return {
            "success": False,
            "error": err,
            "raw": _upgrade_hex(raw) if raw else "",
            "n32_raw": _upgrade_hex(clean_raw) if clean_raw else "",
            "proxy_diag": _glpx_diag_summary(diag_frames),
            "tx": _upgrade_hex(tx),
            "rx_len": len(raw),
            "clean_len": len(clean_raw),
            "expected_cmd": expected_cmd,
            "timeout_ms": timeout_ms,
            "elapsed_ms": int((_sc_time.monotonic() - started) * 1000),
            "transport": _upgrade_transport_name(),
        }
    except Exception as e:
        raw = bytes(collected)
        return {
            "success": False,
            "error": str(e),
            "raw": _upgrade_hex(raw),
            "rx_len": len(raw),
            "tx": _upgrade_hex(tx),
            "expected_cmd": expected_cmd,
            "timeout_ms": timeout_ms,
            "elapsed_ms": int((_sc_time.monotonic() - started) * 1000),
            "transport": _upgrade_transport_name(),
        }


def _patched_upgrade_send_and_wait(self, hex_str: str, timeout_ms: int = 3000):
    with _upgrade_io_lock:
        return _patched_upgrade_send_and_wait_locked(self, hex_str, timeout_ms)


def _patched_upgrade_send_and_wait_locked(self, hex_str: str, timeout_ms: int = 3000):
    """Reliable Boot SDK request/response over the current serial_manager channel.

    Parse AA CMD LEN DATA CRC 55 frames by length.  For BLE GATT we read the
    BleSerial RX queue directly because the runtime read loop can consume
    notifications before an API-local callback sees them.  If Windows keeps a
    stale BLE handle after APP->Boot, refresh the same MAC once and retry.
    """

    try:
        tx = bytes.fromhex((hex_str or "").replace(" ", "").replace(",", ""))
    except Exception as e:
        return {"success": False, "error": f"hex解析失败: {e}"}

    if len(tx) < 7 or tx[0] != 0xAA:
        return {"success": False, "error": "升级帧格式错误", "tx": _upgrade_hex(tx)}

    proxy_target = str(getattr(self, "_upgrade_proxy_target", "") or "").strip().lower()
    proxy_active = bool(getattr(self, "_upgrade_proxy_session_id", None))
    if proxy_active and proxy_target == "range":
        cmd = tx[1]
        if cmd in (0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07):
            return {
                "success": False,
                "error": "当前主控处于测距代理态，主控Boot/App升级命令请先 proxy_stop 后再发",
                "need_proxy_stop": True,
                "tx": _upgrade_hex(tx),
            }

    expected_cmd = tx[1]
    last = None
    for attempt in range(2 if _upgrade_is_ble_channel() else 1):
        if _upgrade_is_ble_channel() and not _upgrade_ble_alive():
            refresh = _upgrade_refresh_ble_connection(self, f"pre-send attempt={attempt + 1}")
            if not refresh.get("success"):
                return {
                    "success": False,
                    "error": refresh.get("error") or "BLE自动重连失败",
                    "reconnect": refresh,
                    "tx": _upgrade_hex(tx),
                }

        result = _upgrade_send_and_wait_once(tx, expected_cmd, timeout_ms)
        if result.get("success"):
            return result

        last = result
        if not _upgrade_is_ble_channel() or attempt >= 1:
            return result

        err = str(result.get("error") or "").lower()
        if result.get("write_failed") or "发送失败" in err or "not connected" in err or "未连接" in err or "ble 未连接" in err:
            refresh = _upgrade_refresh_ble_connection(self, result.get("error") or "write failed")
            if not refresh.get("success"):
                result["reconnect"] = refresh
                return result
            continue
        return result

    return last or {"success": False, "error": "升级发送失败", "tx": _upgrade_hex(tx)}


def _build_upgrade_packet(cmd: int, payload: bytes = b"") -> str:
    payload = bytes(payload or b"")
    body = bytes([cmd & 0xFF, (len(payload) >> 8) & 0xFF, len(payload) & 0xFF]) + payload
    crc = _upgrade_crc16(body)
    return (b"\xAA" + body + bytes([(crc >> 8) & 0xFF, crc & 0xFF, 0x55])).hex().upper()


_PROXY_MAGIC = b"GLPX"
_PROXY_EVENT_MAGIC = b"GLPE"
_PROXY_VERSION = 0x01
_PROXY_CMD_START = 0x01
_PROXY_CMD_STOP = 0x02
_PROXY_CMD_STATUS = 0x03
_PROXY_CMD_KEEPALIVE = 0x04
_PROXY_FLAG_RAW_UPGRADE = 0x02
_PROXY_FLAG_BALLISTIC_TRANSACTION = 0x04
_PROXY_FLAG_RAW_DIAGNOSTIC = 0x08
_PROXY_DEDICATED_MODES = (
    "raw_upgrade",
    "raw_diagnostic",
    "ballistic_transaction",
)
_PROXY_RECOVERY_GUARD_MS = 300
_PROXY_TARGET_MAIN = 0x01
_PROXY_TARGET_RANGE = 0x02
_PROXY_REQ_CMD = 0x7E
_PROXY_RESP_CMD = 0xFE
_PROXY_STATE_NAMES = {
    0x00: "normal",
    0x02: "range_proxy",
}
_PROXY_ERR_NAMES = {
    0x00: "ok",
    0x01: "bad_frame",
    0x02: "bad_target",
    0x03: "busy",
    0x04: "session_mismatch",
    0x05: "inactive",
    0x06: "bad_baud",
    0x07: "unsupported",
    0x10: "ballistic_bad_query",
    0x11: "ballistic_w515_timeout",
    0x12: "ballistic_w515_bad_reply",
    0x13: "ballistic_n32_board_timeout",
    0x14: "ballistic_n32_bad_reply",
    0x15: "ballistic_n32_driver_error",
}


def _proxy_target_value(target) -> int:
    text = str(target or "range").strip().lower()
    if text in ("range", "rangefinder", "tof", "i2", "measure", "distance", "测距", "测距板"):
        return _PROXY_TARGET_RANGE
    if text in ("main", "mcu", "host", "主控", "主控板"):
        return _PROXY_TARGET_MAIN
    try:
        val = int(target)
        if val in (_PROXY_TARGET_MAIN, _PROXY_TARGET_RANGE):
            return val
    except Exception:
        pass
    return _PROXY_TARGET_RANGE


def _proxy_target_name(value: int) -> str:
    return "range" if int(value or 0) == _PROXY_TARGET_RANGE else "main"


def _proxy_u32(value, default: int) -> int:
    try:
        parsed = int(value)
    except Exception:
        parsed = int(default)
    return max(0, min(parsed, 0xFFFFFFFF))


def _build_proxy_packet(cmd: int, session_id: int, target="range",
                        flags: int = 0, baud: int = 115200,
                        idle_ms: int = 60000, total_ms: int = 300000) -> bytes:
    # 固件格式: AA 7E LEN_H LEN_L [GLPX] [mode] [session 4B] [baud 4B] [idle 4B] [total 4B] [flags?] CRC_H CRC_L
    # mode: 0x01=start, 0x02=stop, 0x03=status, 0x04=keepalive (与固件upgrade_proxy.c一致)
    payload = bytearray()
    payload.extend(_PROXY_MAGIC)  # "GLPX"
    payload.append(cmd & 0xFF)    # mode = 纯命令码
    payload.extend(_proxy_u32(session_id, 0).to_bytes(4, "big"))
    payload.extend(_proxy_u32(baud, 115200).to_bytes(4, "big"))
    payload.extend(_proxy_u32(idle_ms, 60000).to_bytes(4, "big"))
    payload.extend(_proxy_u32(total_ms, 300000).to_bytes(4, "big"))
    if (cmd & 0xFF) == _PROXY_CMD_START and int(flags or 0):
        payload.append(int(flags or 0) & 0xFF)
    body = bytes([_PROXY_REQ_CMD, (len(payload) >> 8) & 0xFF, len(payload) & 0xFF]) + bytes(payload)
    full = b"\xAA" + body
    crc = _upgrade_crc16(full)  # 固件CRC覆盖AA+cmd+len+payload
    return full + bytes([(crc >> 8) & 0xFF, crc & 0xFF])


def _parse_proxy_response(frame: bytes) -> dict:
    # 固件响应格式: AA 7E LEN GLPX status CRC (无0x55结束符, cmd=0x7E非0xFE)
    if not frame or len(frame) < 7:
        return {"success": False, "error": "empty proxy response"}
    if frame[0] != 0xAA or frame[1] != _PROXY_REQ_CMD:
        return {"success": False, "error": "not proxy response", "rx": _upgrade_hex(frame)}
    payload_len = (frame[2] << 8) | frame[3]
    if len(frame) != 4 + payload_len + 2:  # AA + cmd + len + payload + crc
        return {"success": False, "error": "proxy response length mismatch", "rx": _upgrade_hex(frame)}
    crc = (frame[-2] << 8) | frame[-1]
    calc = _upgrade_crc16(frame[:-2])  # 固件CRC覆盖AA+cmd+len+payload
    if crc != calc:
        return {"success": False, "error": "proxy response crc mismatch", "rx": _upgrade_hex(frame)}
    payload = frame[4:4 + payload_len]
    if len(payload) < 5 or payload[:4] != _PROXY_MAGIC:
        return {"success": False, "error": "bad proxy payload", "rx": _upgrade_hex(frame)}
    status = payload[4]
    status_name = _PROXY_ERR_NAMES.get(status, f"unknown_0x{status:02X}")
    result = {
        "success": status == 0,
        "status": status,
        "status_name": status_name,
        "err_name": status_name,
        "rx": _upgrade_hex(frame),
    }
    if status != 0:
        result["error"] = f"代理返回 {status_name} (0x{status:02X})"
    return result


def _proxy_terminal_status_from_raw(raw_hex: str) -> dict | None:
    """Find a validated GLPX terminal status embedded in raw transaction bytes."""
    try:
        data = bytes.fromhex(str(raw_hex or "").replace(" ", ""))
    except Exception:
        return None

    for offset in range(max(0, len(data) - 5)):
        if data[offset:offset + 2] != b"\xAA\x7E" or offset + 4 > len(data):
            continue
        payload_len = (data[offset + 2] << 8) | data[offset + 3]
        total_len = 4 + payload_len + 2
        if offset + total_len > len(data):
            continue
        parsed = _parse_proxy_response(data[offset:offset + total_len])
        if "status" in parsed:
            return parsed
    return None


def _proxy_default_idle_ms(mode: str) -> int:
    return 2000 if str(mode or "") in _PROXY_DEDICATED_MODES else 60000


def _proxy_recovery_details(self) -> dict:
    deadline = getattr(self, "_upgrade_proxy_recovery_safe_after_monotonic", None)
    remaining_ms = 0
    if deadline is not None:
        remaining_ms = max(0, int((float(deadline) - _sc_time.monotonic()) * 1000 + 0.999))
    return {
        "previous_mode": getattr(self, "_upgrade_proxy_recovery_mode", None),
        "previous_session_id": getattr(self, "_upgrade_proxy_recovery_session_id", None),
        "previous_target": getattr(self, "_upgrade_proxy_recovery_target", None),
        "idle_ms": getattr(self, "_upgrade_proxy_recovery_idle_ms", None),
        "total_ms": getattr(self, "_upgrade_proxy_recovery_total_ms", None),
        "safe_after": getattr(self, "_upgrade_proxy_recovery_safe_after_epoch", None),
        "remaining_ms": remaining_ms,
    }


def _proxy_set_recovery_state(self, pending: bool, reason: str = "", *,
                              mode: str | None = None,
                              session_id: int | None = None,
                              target=None,
                              idle_ms: int | None = None,
                              total_ms: int | None = None,
                              started_monotonic: float | None = None,
                              safe_after_monotonic: float | None = None):
    pending_b = bool(pending)
    self._upgrade_proxy_recovery_pending = pending_b
    if not pending_b:
        self._upgrade_proxy_recovery_reason = ""
        self._upgrade_proxy_recovery_since = None
        self._upgrade_proxy_recovery_mode = None
        self._upgrade_proxy_recovery_session_id = None
        self._upgrade_proxy_recovery_target = None
        self._upgrade_proxy_recovery_idle_ms = None
        self._upgrade_proxy_recovery_total_ms = None
        self._upgrade_proxy_recovery_safe_after_monotonic = None
        self._upgrade_proxy_recovery_safe_after_epoch = None
        return

    current_mode = str(getattr(self, "_upgrade_proxy_mode", "") or "")
    previous_mode = str(getattr(self, "_upgrade_proxy_recovery_mode", "") or "")
    mode_s = str(mode if mode is not None else (current_mode or previous_mode) or "")
    if session_id is None:
        session_id = getattr(self, "_upgrade_proxy_session_id", None)
    if session_id is None:
        session_id = getattr(self, "_upgrade_proxy_recovery_session_id", None)
    if target is None:
        target = getattr(self, "_upgrade_proxy_target", None)
    if target is None:
        target = getattr(self, "_upgrade_proxy_recovery_target", None)
    if idle_ms is None:
        idle_ms = getattr(self, "_upgrade_proxy_idle_ms", None)
    if idle_ms is None:
        idle_ms = getattr(self, "_upgrade_proxy_recovery_idle_ms", None)
    if total_ms is None:
        total_ms = getattr(self, "_upgrade_proxy_total_ms", None)
    if total_ms is None:
        total_ms = getattr(self, "_upgrade_proxy_recovery_total_ms", None)
    if started_monotonic is None:
        started_monotonic = getattr(self, "_upgrade_proxy_started_monotonic", None)

    idle_i = max(1, int(idle_ms or _proxy_default_idle_ms(mode_s)))
    total_i = max(0, int(total_ms or 0))
    now_mono = _sc_time.monotonic()
    now_epoch = _sc_time.time()
    if mode_s in _PROXY_DEDICATED_MODES and safe_after_monotonic is None:
        deadlines = [now_mono + (idle_i / 1000.0)]
        if total_i > 0 and started_monotonic is not None:
            deadlines.append(float(started_monotonic) + (total_i / 1000.0))
        safe_after_monotonic = max(now_mono, min(deadlines)) + (_PROXY_RECOVERY_GUARD_MS / 1000.0)

    self._upgrade_proxy_recovery_reason = str(reason or "device_state_unconfirmed")
    self._upgrade_proxy_recovery_since = round(now_epoch, 3)
    self._upgrade_proxy_recovery_mode = mode_s or None
    self._upgrade_proxy_recovery_session_id = session_id
    self._upgrade_proxy_recovery_target = target
    self._upgrade_proxy_recovery_idle_ms = idle_i
    self._upgrade_proxy_recovery_total_ms = total_i
    self._upgrade_proxy_recovery_safe_after_monotonic = safe_after_monotonic
    self._upgrade_proxy_recovery_safe_after_epoch = (
        round(now_epoch + max(0.0, float(safe_after_monotonic) - now_mono), 3)
        if safe_after_monotonic is not None else None
    )


def _proxy_recovery_pending(self) -> bool:
    return bool(getattr(self, "_upgrade_proxy_recovery_pending", False))


def _proxy_refresh_recovery_state(self) -> bool:
    """Resolve a dedicated-mode recovery only after its configured timeout is provably over."""
    if not _proxy_recovery_pending(self):
        return False
    details = _proxy_recovery_details(self)
    if details.get("previous_mode") not in _PROXY_DEDICATED_MODES:
        return False
    deadline = getattr(self, "_upgrade_proxy_recovery_safe_after_monotonic", None)
    if deadline is None or _sc_time.monotonic() < float(deadline):
        return False
    self._upgrade_proxy_last_recovery = {
        "result": "inactive_by_idle_or_total_timeout",
        "mode": details.get("previous_mode"),
        "session_id": details.get("previous_session_id"),
        "resolved_at": round(_sc_time.time(), 3),
    }
    _proxy_set_recovery_state(self, False)
    return True


def _proxy_control_guard(self, action: str) -> dict | None:
    _proxy_refresh_recovery_state(self)
    mode = str(getattr(self, "_upgrade_proxy_mode", "") or "")
    session = getattr(self, "_upgrade_proxy_session_id", None)
    if session is not None and mode in _PROXY_DEDICATED_MODES:
        return {
            "success": False,
            "status": 0x03,
            "status_name": "busy",
            "err_name": "busy",
            "error": f"{mode}专用数据面仍活动，不能发送GLPX {str(action).upper()}",
            "mode": mode,
            "session_id": session,
            "control_unavailable_in_dedicated_mode": True,
            "recovery_pending": False,
        }
    if not _proxy_recovery_pending(self):
        return None

    details = _proxy_recovery_details(self)
    previous_mode = str(details.get("previous_mode") or "")
    if previous_mode in _PROXY_DEDICATED_MODES or not previous_mode:
        remaining_ms = int(details.get("remaining_ms") or 0)
        return {
            "success": False,
            "status": 0x03,
            "status_name": "busy",
            "err_name": "busy",
            "error": (
                f"{previous_mode or '未知'}数据面的恢复窗口尚未闭合，"
                f"{remaining_ms}ms内禁止GLPX {str(action).upper()}"
            ),
            "mode": previous_mode or None,
            "session_id": details.get("previous_session_id"),
            "control_unavailable_in_dedicated_mode": True,
            "recovery_pending": True,
            "recover_by_idle_timeout": True,
            "retry_after_ms": remaining_ms,
            "recovery": details,
        }
    if str(action).lower() == "start":
        return {
            "success": False,
            "status": 0x03,
            "status_name": "busy",
            "err_name": "busy",
            "error": "上一次普通协议会话的设备状态未确认；请先调用STATUS或STOP闭环",
            "recovery_pending": True,
            "recovery": details,
        }
    return None


def _proxy_control_session(self, explicit_session) -> int:
    if explicit_session is not None:
        return int(explicit_session) & 0xFFFFFFFF
    current = getattr(self, "_upgrade_proxy_session_id", None)
    if current is not None:
        return int(current) & 0xFFFFFFFF
    recovered = getattr(self, "_upgrade_proxy_recovery_session_id", None)
    return int(recovered or 0) & 0xFFFFFFFF


def _proxy_confirm_normal_active(self, session: int, target, idle_ms: int, total_ms: int):
    recovery_mode = str(getattr(self, "_upgrade_proxy_recovery_mode", "") or "")
    recovery_session = getattr(self, "_upgrade_proxy_recovery_session_id", None)
    if getattr(self, "_upgrade_proxy_session_id", None) is None and recovery_mode == "normal_protocol":
        self._upgrade_proxy_session_id = recovery_session if recovery_session is not None else session
        self._upgrade_proxy_target = getattr(self, "_upgrade_proxy_recovery_target", None) or target
        self._upgrade_proxy_mode = "normal_protocol"
        self._upgrade_proxy_idle_ms = int(
            getattr(self, "_upgrade_proxy_recovery_idle_ms", None) or idle_ms or 60000
        )
        self._upgrade_proxy_total_ms = int(
            getattr(self, "_upgrade_proxy_recovery_total_ms", None) or total_ms or 300000
        )
        self._upgrade_proxy_started_monotonic = _sc_time.monotonic()
    _proxy_set_recovery_state(self, False)


def _proxy_send_and_wait(self, tx: bytes, timeout_ms: int = 3000):
    with _upgrade_io_lock:
        _upgrade_hold_raw_exclusive()
        try:
            return _proxy_send_and_wait_locked(self, tx, timeout_ms)
        finally:
            _upgrade_release_raw_exclusive()


def _proxy_send_and_wait_locked(self, tx: bytes, timeout_ms: int = 3000):
    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接", "tx": _upgrade_hex(tx)}
    ser = getattr(serial_manager, "_serial", None)
    if ser is None:
        return {"success": False, "error": "底层串口未打开", "tx": _upgrade_hex(tx)}

    collected = bytearray()
    rx_cursor = 0
    try:
        rx_cursor = _upgrade_reset_rx_buffers(ser)

        if not serial_manager.write(tx):
            return {"success": False, "error": "发送失败", "tx": _upgrade_hex(tx)}

        deadline = _sc_time.monotonic() + max(0.2, float(timeout_ms or 3000) / 1000.0)
        while _sc_time.monotonic() < deadline:
            try:
                chunk, rx_cursor = _upgrade_read_rx_available(ser, rx_cursor)
            except Exception as e:
                return {"success": False, "error": str(e), "raw": _upgrade_hex(bytes(collected)), "tx": _upgrade_hex(tx)}
            if chunk:
                collected.extend(chunk)
                frame = _find_upgrade_response_frame(bytes(collected), None)
                if frame is not None:
                    parsed = _parse_proxy_response(frame)
                    parsed["tx"] = _upgrade_hex(tx)
                    parsed["raw"] = _upgrade_hex(bytes(collected))
                    return parsed
            else:
                _sc_time.sleep(0.002)
        return {
            "success": False,
            "error": "代理响应超时",
            "raw": _upgrade_hex(bytes(collected)),
            "tx": _upgrade_hex(tx),
        }
    except Exception as e:
        return {"success": False, "error": str(e), "raw": _upgrade_hex(bytes(collected)), "tx": _upgrade_hex(tx)}


def upgrade_proxy_start(self, target: str = "range", baud: int = 115200,
                        idle_ms: int = 60000, total_ms: int = 300000,
                        session_id: int | None = None, force: bool = False,
                        timeout_ms: int = 3000, raw_upgrade: bool = False,
                        ballistic_transaction: bool = False,
                        diagnostic_raw: bool = False):
    selected_modes = sum(bool(value) for value in (
        raw_upgrade, ballistic_transaction, diagnostic_raw
    ))
    if selected_modes > 1:
        return {
            "success": False,
            "error": "升级RAW、诊断RAW和弹道板单次事务最多只能启用一种",
            "status": 0x01,
        }
    guard = _proxy_control_guard(self, "start")
    if guard is not None:
        return guard
    session = int(session_id if session_id is not None else random.randint(1, 0x7FFFFFFF)) & 0xFFFFFFFF
    flags = 0x00
    mode = "normal_protocol"
    if bool(raw_upgrade):
        flags |= _PROXY_FLAG_RAW_UPGRADE
        mode = "raw_upgrade"
    if bool(ballistic_transaction):
        flags |= _PROXY_FLAG_BALLISTIC_TRANSACTION
        mode = "ballistic_transaction"
    if bool(diagnostic_raw):
        flags |= _PROXY_FLAG_RAW_DIAGNOSTIC
        mode = "raw_diagnostic"
    tx = _build_proxy_packet(_PROXY_CMD_START, session, target, flags, baud, idle_ms, total_ms)
    res = _proxy_send_and_wait(self, tx, timeout_ms)
    res.setdefault("session_id", session)
    res["mode"] = mode
    res["raw_upgrade"] = bool(raw_upgrade)
    res["ballistic_transaction"] = bool(ballistic_transaction)
    res["diagnostic_raw"] = bool(diagnostic_raw)
    if res.get("success"):
        self._upgrade_proxy_session_id = session
        self._upgrade_proxy_target = target
        self._upgrade_proxy_mode = mode
        self._upgrade_proxy_idle_ms = int(idle_ms)
        self._upgrade_proxy_total_ms = int(total_ms)
        self._upgrade_proxy_started_monotonic = _sc_time.monotonic()
        _proxy_set_recovery_state(self, False)
    else:
        res["recovery_pending"] = _proxy_recovery_pending(self)
    return res


def upgrade_proxy_enter_raw(self, target: str = "range", baud: int = 115200,
                            idle_ms: int = 2000, total_ms: int = 300000,
                            session_id: int | None = None, timeout_ms: int = 3000):
    return upgrade_proxy_start(
        self, target, baud, idle_ms, total_ms, session_id, True, timeout_ms, True
    )


def upgrade_proxy_enter_diagnostic_raw(self, target: str = "range", baud: int = 115200,
                                       idle_ms: int = 1500, total_ms: int = 10000,
                                       session_id: int | None = None,
                                       timeout_ms: int = 3000):
    """Enter byte-transparent diagnostic mode; W515 must not parse payload bytes."""
    return upgrade_proxy_start(
        self,
        target=target,
        baud=baud,
        idle_ms=idle_ms,
        total_ms=total_ms,
        session_id=session_id,
        force=True,
        timeout_ms=timeout_ms,
        raw_upgrade=False,
        ballistic_transaction=False,
        diagnostic_raw=True,
    )


def upgrade_proxy_enter_ballistic(self, target: str = "range", baud: int = 115200,
                                   reply_timeout_ms: int = 2000, total_ms: int = 5000,
                                   session_id: int | None = None, timeout_ms: int = 3000):
    """Enter the mutually-exclusive one-request/one-response ballistic-board mode."""
    return upgrade_proxy_start(
        self,
        target=target,
        baud=baud,
        idle_ms=reply_timeout_ms,
        total_ms=total_ms,
        session_id=session_id,
        force=True,
        timeout_ms=timeout_ms,
        raw_upgrade=False,
        ballistic_transaction=True,
    )


def upgrade_proxy_clear_local(self, reason: str = "local_state_cleared",
                              device_state_confirmed: bool = False):
    session = getattr(self, "_upgrade_proxy_session_id", None)
    target = getattr(self, "_upgrade_proxy_target", None)
    mode = str(getattr(self, "_upgrade_proxy_mode", "") or "")
    idle_ms = getattr(self, "_upgrade_proxy_idle_ms", None)
    total_ms = getattr(self, "_upgrade_proxy_total_ms", None)
    started_monotonic = getattr(self, "_upgrade_proxy_started_monotonic", None)
    had_local_session = session is not None
    was_pending = _proxy_recovery_pending(self)
    if bool(device_state_confirmed):
        _proxy_set_recovery_state(self, False)
    elif had_local_session:
        _proxy_set_recovery_state(
            self,
            True,
            reason,
            mode=mode,
            session_id=session,
            target=target,
            idle_ms=idle_ms,
            total_ms=total_ms,
            started_monotonic=started_monotonic,
        )
    elif not was_pending:
        _proxy_set_recovery_state(self, False)
    self._upgrade_proxy_session_id = None
    self._upgrade_proxy_target = None
    self._upgrade_proxy_mode = None
    self._upgrade_proxy_idle_ms = None
    self._upgrade_proxy_total_ms = None
    self._upgrade_proxy_started_monotonic = None
    return {
        "success": True,
        "cleared_local_state": True,
        "device_state_confirmed": bool(device_state_confirmed),
        "recovery_pending": _proxy_recovery_pending(self),
        "recovery_reason": getattr(self, "_upgrade_proxy_recovery_reason", ""),
        "recovery": _proxy_recovery_details(self) if _proxy_recovery_pending(self) else None,
    }


def upgrade_proxy_stop(self, target: str = "range", baud: int = 115200,
                       idle_ms: int = 60000, total_ms: int = 300000,
                       session_id: int | None = None, timeout_ms: int = 3000):
    guard = _proxy_control_guard(self, "stop")
    if guard is not None:
        return guard
    session = _proxy_control_session(self, session_id)
    tx = _build_proxy_packet(_PROXY_CMD_STOP, session, target, 0, baud, idle_ms, total_ms)
    res = _proxy_send_and_wait(self, tx, timeout_ms)
    status = int(res.get("status", -1))
    if res.get("success") or status == 0x05:
        already_inactive = status == 0x05
        cleared = upgrade_proxy_clear_local(
            self, reason="stop_ack", device_state_confirmed=True
        )
        res.update(cleared)
        res["success"] = True
        res.pop("error", None)
        res["proxy_active"] = False
        res["already_inactive"] = already_inactive
    elif "超时" in str(res.get("error", "")):
        _proxy_set_recovery_state(self, True, "proxy_stop_timeout")
        res.update({
            "device_state_confirmed": False,
            "recovery_pending": True,
            "retained_local_state": bool(getattr(self, "_upgrade_proxy_session_id", None)),
        })
    return res


def upgrade_proxy_status(self, target: str = "range", baud: int = 115200,
                         idle_ms: int = 60000, total_ms: int = 300000,
                         session_id: int | None = None, timeout_ms: int = 3000):
    guard = _proxy_control_guard(self, "status")
    if guard is not None:
        return guard
    session = _proxy_control_session(self, session_id)
    tx = _build_proxy_packet(_PROXY_CMD_STATUS, session, target, 0, baud, idle_ms, total_ms)
    res = _proxy_send_and_wait(self, tx, timeout_ms)
    status = int(res.get("status", -1))
    if status == 0x05:
        cleared = upgrade_proxy_clear_local(
            self, reason="status_inactive", device_state_confirmed=True
        )
        res.update(cleared)
        res["success"] = True
        res.pop("error", None)
        res["proxy_active"] = False
        res["already_inactive"] = True
    elif res.get("success"):
        _proxy_confirm_normal_active(self, session, target, idle_ms, total_ms)
        res["proxy_active"] = True
        res["device_state_confirmed"] = True
    return res


def upgrade_proxy_keepalive(self, target: str = "range", baud: int = 115200,
                            idle_ms: int = 60000, total_ms: int = 300000,
                            session_id: int | None = None, timeout_ms: int = 3000):
    guard = _proxy_control_guard(self, "keepalive")
    if guard is not None:
        return guard
    session = _proxy_control_session(self, session_id)
    tx = _build_proxy_packet(_PROXY_CMD_KEEPALIVE, session, target, 0, baud, idle_ms, total_ms)
    res = _proxy_send_and_wait(self, tx, timeout_ms)
    status = int(res.get("status", -1))
    if status == 0x05:
        cleared = upgrade_proxy_clear_local(
            self, reason="keepalive_inactive", device_state_confirmed=True
        )
        res.update(cleared)
        res["proxy_active"] = False
    elif res.get("success"):
        _proxy_confirm_normal_active(self, session, target, idle_ms, total_ms)
        res["proxy_active"] = True
        res["device_state_confirmed"] = True
    return res


_RANGE_IAP_CMD_BEGIN = 0x01
_RANGE_IAP_CMD_PROGRAM = 0x02
_RANGE_IAP_CMD_SUCCEED = 0x06
_RANGE_IAP_MODEL_20B = "C.01256-J5A10-A-1200"
_RANGE_IAP_MODEL_17B = "J5A10-F-1200S-V01"
_RANGE_IAP_APP_BASE = 0x08002000
_RANGE_IAP_APP_END = 0x0800FBFF
_RANGE_IAP_SECTOR_SIZE = 0x400
_RANGE_IAP_WRITE_CHUNK_CAP = 160
_RANGE_IAP_LEGACY_DISABLED_MSG = (
    "旧 jswyll/weiyingi2 测距 IAP 不适用于 qiangmiao MCU_Slave/N32G430；"
    "当前已禁用，需先移植/烧录 N32 测距 Boot。"
)


def _range_iap_models(profile: str = "auto") -> list[tuple[str, str]]:
    selected = str(profile or "auto").strip().lower()
    profiles = [
        ("20b", _RANGE_IAP_MODEL_20B),
        ("17b", _RANGE_IAP_MODEL_17B),
    ]
    if selected == "20b":
        return profiles[:1]
    if selected == "17b":
        return profiles[1:]
    return profiles


def _range_iap_frame(cmd: int, payload: bytes = b"", reserved: int = 0x00) -> bytes:
    payload = bytes(payload or b"")
    body_len = 2 + len(payload)
    total_len = 6 + body_len
    if total_len > 0xFFFF:
        raise ValueError("range IAP frame too large")
    frame = bytearray(total_len)
    frame[0] = 0x5A
    frame[1] = 0xA5
    frame[2] = total_len & 0xFF
    frame[3] = (total_len >> 8) & 0xFF
    frame[6] = cmd & 0xFF
    frame[7] = reserved & 0xFF
    frame[8:] = payload
    checksum = sum(frame[6:]) & 0xFFFF
    frame[4] = checksum & 0xFF
    frame[5] = (checksum >> 8) & 0xFF
    return bytes(frame)


def _range_iap_soft_reset_frame(model_id: str = _RANGE_IAP_MODEL_20B) -> bytes:
    model = str(model_id or _RANGE_IAP_MODEL_20B).encode("ascii", "ignore")
    if len(model) != 20:
        raise ValueError(f"range soft-reset model must be 20 bytes, got {len(model)}")
    frame = bytearray(26)
    frame[0] = 0x1C
    frame[1] = 0x00
    frame[4] = 0x01
    frame[5] = 0xFE
    frame[6:26] = model
    checksum = sum(frame[4:26]) & 0xFFFF
    frame[2] = checksum & 0xFF
    frame[3] = (checksum >> 8) & 0xFF
    return bytes(frame)


def _range_iap_find_ack(data: bytes, expected_cmd: int | None = None):
    pos = 0
    while pos <= len(data) - 8:
        sof = data.find(b"\xA5\x5A\x08\x00", pos)
        if sof < 0:
            return None
        frame = data[sof:sof + 8]
        cmd = frame[6]
        status = frame[7]
        checksum = frame[4] | (frame[5] << 8)
        calc = (cmd + status) & 0xFFFF
        if checksum != calc:
            pos = sof + 1
            continue
        if expected_cmd is not None and cmd != (expected_cmd & 0xFF):
            pos = sof + 1
            continue
        return {
            "frame": frame,
            "cmd": cmd,
            "status": status,
            "offset": sof,
        }
    return None


def _range_iap_send_and_wait(self, tx: bytes, expected_cmd: int, timeout_ms: int = 1200,
                             reset_input: bool = True):
    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接", "tx": _upgrade_hex(tx)}
    ser = getattr(serial_manager, "_serial", None)
    if ser is None:
        return {"success": False, "error": "底层串口未打开", "tx": _upgrade_hex(tx)}

    collected = bytearray()
    rx_cursor = _upgrade_rx_cursor()
    try:
        if reset_input:
            rx_cursor = _upgrade_reset_rx_buffers(ser)

        if not serial_manager.write(tx):
            return {"success": False, "error": "发送失败", "tx": _upgrade_hex(tx)}

        deadline = _sc_time.monotonic() + max(0.1, float(timeout_ms or 1200) / 1000.0)
        while _sc_time.monotonic() < deadline:
            try:
                chunk, rx_cursor = _upgrade_read_rx_available(ser, rx_cursor)
            except Exception as e:
                return {"success": False, "error": str(e), "raw": _upgrade_hex(bytes(collected)), "tx": _upgrade_hex(tx)}
            if chunk:
                collected.extend(chunk)
                ack = _range_iap_find_ack(bytes(collected), expected_cmd)
                if ack is not None:
                    frame = ack["frame"]
                    status = int(ack["status"])
                    return {
                        "success": status == 0,
                        "cmd": int(ack["cmd"]),
                        "status": status,
                        "status_hex": f"0x{status:02X}",
                        "rx": _upgrade_hex(frame),
                        "raw": _upgrade_hex(bytes(collected)),
                        "tx": _upgrade_hex(tx),
                        "error": "" if status == 0 else f"IAP状态错误 0x{status:02X}",
                    }
            else:
                _sc_time.sleep(0.003)

        return {
            "success": False,
            "error": "IAP响应超时",
            "raw": _upgrade_hex(bytes(collected)),
            "tx": _upgrade_hex(tx),
        }
    except Exception as e:
        return {"success": False, "error": str(e), "raw": _upgrade_hex(bytes(collected)), "tx": _upgrade_hex(tx)}


def _range_iap_send_only(tx: bytes, chunk_size: int = _RANGE_IAP_WRITE_CHUNK_CAP,
                         chunk_gap_ms: int = 0):
    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接", "tx": _upgrade_hex(tx)}
    try:
        chunk_size = int(chunk_size or _RANGE_IAP_WRITE_CHUNK_CAP)
    except Exception:
        chunk_size = _RANGE_IAP_WRITE_CHUNK_CAP
    chunk_size = max(20, min(chunk_size, 4096))
    try:
        gap_ms = max(0, min(int(chunk_gap_ms or 0), 200))
    except Exception:
        gap_ms = 0

    try:
        if len(tx) <= chunk_size:
            ok = serial_manager.write(tx)
        else:
            ok = True
            for offset in range(0, len(tx), chunk_size):
                part = tx[offset:offset + chunk_size]
                if not serial_manager.write(part):
                    ok = False
                    break
                if gap_ms and offset + len(part) < len(tx):
                    _sc_time.sleep(gap_ms / 1000.0)
        if not ok:
            return {"success": False, "error": "发送失败", "tx": _upgrade_hex(tx)}
        return {"success": True, "bytes": len(tx), "tx": _upgrade_hex(tx)}
    except Exception as e:
        return {"success": False, "error": str(e), "tx": _upgrade_hex(tx)}


def _range_iap_wait_ack(expected_cmd: int, timeout_ms: int = 1200):
    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接"}
    ser = getattr(serial_manager, "_serial", None)
    if ser is None:
        return {"success": False, "error": "底层串口未打开"}

    collected = bytearray()
    rx_cursor = _upgrade_rx_cursor()
    deadline = _sc_time.monotonic() + max(0.1, float(timeout_ms or 1200) / 1000.0)
    try:
        while _sc_time.monotonic() < deadline:
            try:
                chunk, rx_cursor = _upgrade_read_rx_available(ser, rx_cursor)
            except Exception as e:
                return {"success": False, "error": str(e), "raw": _upgrade_hex(bytes(collected))}
            if chunk:
                collected.extend(chunk)
                ack = _range_iap_find_ack(bytes(collected), expected_cmd)
                if ack is not None:
                    status = int(ack["status"])
                    return {
                        "success": status == 0,
                        "cmd": int(ack["cmd"]),
                        "status": status,
                        "status_hex": f"0x{status:02X}",
                        "rx": _upgrade_hex(ack["frame"]),
                        "raw": _upgrade_hex(bytes(collected)),
                        "error": "" if status == 0 else f"IAP状态错误 0x{status:02X}",
                    }
            else:
                _sc_time.sleep(0.003)
        return {"success": False, "error": "IAP响应超时", "raw": _upgrade_hex(bytes(collected))}
    except Exception as e:
        return {"success": False, "error": str(e), "raw": _upgrade_hex(bytes(collected))}


def _range_iap_program_frame(addr: int, data: bytes, rearrange_code: int = 0) -> bytes:
    data = bytes(data or b"")
    if not data or len(data) > _RANGE_IAP_SECTOR_SIZE:
        raise ValueError(f"invalid range PROGRAM data length {len(data)} @0x{int(addr):08X}")
    payload = bytearray(4 + 4 + len(data) + 1)
    payload[0:4] = int(addr).to_bytes(4, "little", signed=False)
    payload[8:8 + len(data)] = data
    payload[-1] = (int(rearrange_code or 0) & 0xFF) if len(data) == _RANGE_IAP_SECTOR_SIZE else 0
    return _range_iap_frame(_RANGE_IAP_CMD_PROGRAM, payload, 0xFD)


def _range_iap_program_plan(firmware: bytes, start_addr: int = _RANGE_IAP_APP_BASE,
                            app_end: int = _RANGE_IAP_APP_END,
                            sector_size: int = _RANGE_IAP_SECTOR_SIZE):
    firmware = bytes(firmware or b"")
    start = int(start_addr) & 0xFFFFFFFF
    end = int(app_end) & 0xFFFFFFFF
    sector = int(sector_size or _RANGE_IAP_SECTOR_SIZE)
    if sector != _RANGE_IAP_SECTOR_SIZE:
        raise ValueError(f"测距板旧Boot sector_size必须是0x400，当前={sector}")
    if not firmware:
        raise ValueError("固件为空")
    if start < _RANGE_IAP_APP_BASE or start > end:
        raise ValueError(f"固件起始地址不在测距APP区: 0x{start:08X}")
    if start + len(firmware) - 1 > end:
        raise ValueError(f"固件超出测距APP区: end=0x{start + len(firmware) - 1:08X}, limit=0x{end:08X}")

    pages: dict[int, bytearray] = {}
    present: dict[int, list[bool]] = {}
    for i, byte_val in enumerate(firmware):
        addr = start + i
        page = addr - (addr % sector)
        off = addr - page
        if page not in pages:
            pages[page] = bytearray([0xFF] * sector)
            present[page] = [False] * sector
        pages[page][off] = byte_val
        present[page][off] = True

    plan = []
    for page in sorted(pages):
        last = -1
        page_present = present[page]
        for idx in range(sector - 1, -1, -1):
            if page_present[idx]:
                last = idx
                break
        if last < 0:
            continue
        data = bytes(pages[page][:last + 1])
        plan.append({"addr": page, "data": data})

    if not plan:
        raise ValueError("APP区内没有可烧录数据")
    return plan


def range_iap_probe(self, profile: str = "auto", timeout_ms: int = 700,
                    allow_legacy_jswyll: bool = False):
    """Probe rangefinder old jswyll boot with BEGIN only."""
    if not allow_legacy_jswyll:
        return {"success": False, "error": _RANGE_IAP_LEGACY_DISABLED_MSG, "mode": "disabled-legacy-jswyll"}
    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接"}
    for name, model in _range_iap_models(profile):
        tx = _range_iap_frame(_RANGE_IAP_CMD_BEGIN, model.encode("ascii"))
        res = _range_iap_send_and_wait(self, tx, _RANGE_IAP_CMD_BEGIN, timeout_ms)
        if res.get("success"):
            res.update({"profile": name, "model_id": model})
            return res
        if res.get("status") is not None:
            res.update({"success": False, "profile": name, "model_id": model})
            return res
    return {"success": False, "error": "未探测到测距Boot", "profile": profile}


def range_iap_soft_reset(self, model_id: str = _RANGE_IAP_MODEL_20B,
                         count: int = 1, gap_ms: int = 8,
                         allow_legacy_jswyll: bool = False):
    if not allow_legacy_jswyll:
        return {"success": False, "error": _RANGE_IAP_LEGACY_DISABLED_MSG, "mode": "disabled-legacy-jswyll"}
    try:
        frame = _range_iap_soft_reset_frame(model_id)
        count_i = max(1, min(int(count or 1), 20))
        gap_i = max(0, min(int(gap_ms or 0), 200))
    except Exception as e:
        return {"success": False, "error": str(e)}
    sent = 0
    for i in range(count_i):
        res = _range_iap_send_only(frame)
        if not res.get("success"):
            res["sent"] = sent
            return res
        sent += 1
        if gap_i and i + 1 < count_i:
            _sc_time.sleep(gap_i / 1000.0)
    return {"success": True, "sent": sent, "bytes": len(frame) * sent, "tx": _upgrade_hex(frame)}


def range_iap_flash(self, firmware_hex: str, start_addr: int = _RANGE_IAP_APP_BASE,
                    profile: str = "auto", app_end: int = _RANGE_IAP_APP_END,
                    sector_size: int = _RANGE_IAP_SECTOR_SIZE,
                    begin_timeout_ms: int = 15000,
                    begin_interval_ms: int = 150,
                    begin_reply_wait_ms: int = 1200,
                    sector_timeout_ms: int = 8000,
                    soft_reset: bool = True,
                    soft_reset_count: int = 1,
                    soft_reset_gap_ms: int = 8,
                    post_begin_settle_ms: int = 500,
                    write_chunk_size: int = _RANGE_IAP_WRITE_CHUNK_CAP,
                    write_chunk_gap_ms: int = 0,
                    rearrange_code: int = 0,
                    allow_legacy_jswyll: bool = False):
    if not allow_legacy_jswyll:
        return {"success": False, "error": _RANGE_IAP_LEGACY_DISABLED_MSG, "written": 0, "mode": "disabled-legacy-jswyll"}
    try:
        firmware = bytes.fromhex((firmware_hex or "").replace(" ", "").replace(",", ""))
        start = int(start_addr)
        plan = _range_iap_program_plan(firmware, start, int(app_end), int(sector_size))
    except Exception as e:
        return {"success": False, "error": f"参数错误: {e}", "written": 0}

    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接", "written": 0}

    total = len(firmware)
    program_bytes = sum(len(item["data"]) for item in plan)
    start_time = _sc_time.monotonic()
    _upgrade_set_write_progress(
        self, state="range_begin", mode="range-jswyll-iap", written=0,
        total=program_bytes, chunk=_RANGE_IAP_SECTOR_SIZE,
        packets=len(plan), packet_index=0, speed=0.0,
        address=f"0x{plan[0]['addr']:08X}",
    )

    try:
        try:
            serial_manager.reset_input_buffer()
        except Exception:
            pass

        if soft_reset:
            try:
                soft_frame = _range_iap_soft_reset_frame(_RANGE_IAP_MODEL_20B)
                for i in range(max(1, min(int(soft_reset_count or 1), 20))):
                    _range_iap_send_only(soft_frame)
                    if int(soft_reset_gap_ms or 0) > 0 and i + 1 < int(soft_reset_count or 1):
                        _sc_time.sleep(max(0, min(int(soft_reset_gap_ms or 0), 200)) / 1000.0)
                _sc_time.sleep(0.15)
            except Exception as e:
                _runtime.logger.warning(f"[range_iap] soft reset skipped/failed: {e}")

        selected_profile = None
        selected_model = None
        begin_result = None
        begin_deadline = _sc_time.monotonic() + max(0.5, float(begin_timeout_ms or 15000) / 1000.0)
        tries = 0
        profiles = _range_iap_models(profile)
        while _sc_time.monotonic() < begin_deadline and selected_profile is None:
            for name, model in profiles:
                tries += 1
                tx = _range_iap_frame(_RANGE_IAP_CMD_BEGIN, model.encode("ascii"))
                begin_result = _range_iap_send_and_wait(
                    self, tx, _RANGE_IAP_CMD_BEGIN, begin_reply_wait_ms, reset_input=True
                )
                if begin_result.get("success"):
                    selected_profile = name
                    selected_model = model
                    break
                if begin_result.get("status") not in (None, 0):
                    _runtime.logger.warning(
                        f"[range_iap] BEGIN {name} rejected status={begin_result.get('status_hex')}"
                    )
            if selected_profile is None:
                _sc_time.sleep(max(0.01, float(begin_interval_ms or 150) / 1000.0))

        if selected_profile is None:
            result = {
                "success": False,
                "error": "测距Boot BEGIN超时",
                "last_begin": begin_result,
                "tries": tries,
                "written": 0,
                "total": program_bytes,
            }
            _upgrade_set_write_progress(self, state="error", error=result["error"], written=0, total=program_bytes)
            return result

        if post_begin_settle_ms:
            _sc_time.sleep(max(0, min(int(post_begin_settle_ms), 3000)) / 1000.0)

        written = 0
        _upgrade_set_write_progress(
            self, state="range_writing", mode="range-jswyll-iap",
            profile=selected_profile, model_id=selected_model, written=0,
            total=program_bytes, packets=len(plan), packet_index=0, speed=0.0,
            address=f"0x{plan[0]['addr']:08X}",
        )

        for index, item in enumerate(plan, start=1):
            addr = int(item["addr"])
            data = bytes(item["data"])
            tx = _range_iap_program_frame(addr, data, rearrange_code)
            send_res = _range_iap_send_only(tx, write_chunk_size, write_chunk_gap_ms)
            if not send_res.get("success"):
                send_res.update({
                    "written": written,
                    "total": program_bytes,
                    "packet_index": index,
                    "address": f"0x{addr:08X}",
                })
                _upgrade_set_write_progress(
                    self, state="error", error=send_res.get("error", "PROGRAM发送失败"),
                    written=written, total=program_bytes, packet_index=index,
                    address=f"0x{addr:08X}",
                )
                return send_res

            ack = _range_iap_wait_ack(_RANGE_IAP_CMD_PROGRAM, sector_timeout_ms)
            if not ack.get("success"):
                ack.update({
                    "written": written,
                    "total": program_bytes,
                    "packet_index": index,
                    "address": f"0x{addr:08X}",
                    "tx": _upgrade_hex(tx[:64]) + (" ..." if len(tx) > 64 else ""),
                })
                _upgrade_set_write_progress(
                    self, state="error", error=ack.get("error", "PROGRAM失败"),
                    written=written, total=program_bytes, packet_index=index,
                    address=f"0x{addr:08X}",
                )
                return ack

            written += len(data)
            elapsed_now = max(_sc_time.monotonic() - start_time, 0.001)
            _upgrade_set_write_progress(
                self, state="range_writing", mode="range-jswyll-iap",
                profile=selected_profile, model_id=selected_model,
                written=written, total=program_bytes, packets=len(plan),
                packet_index=index, offset=written, address=f"0x{addr:08X}",
                speed=round((written / 1024.0) / elapsed_now, 3),
                last_ack=ack.get("rx", ""),
            )

        _upgrade_set_write_progress(
            self, state="range_succeed", mode="range-jswyll-iap",
            profile=selected_profile, model_id=selected_model,
            written=written, total=program_bytes, packets=len(plan),
            packet_index=len(plan), speed=round((written / 1024.0) / max(_sc_time.monotonic() - start_time, 0.001), 3),
        )
        succeed_tx = _range_iap_frame(_RANGE_IAP_CMD_SUCCEED)
        succeed = _range_iap_send_and_wait(self, succeed_tx, _RANGE_IAP_CMD_SUCCEED, 3000, reset_input=True)
        if not succeed.get("success"):
            succeed.update({"written": written, "total": program_bytes, "profile": selected_profile})
            _upgrade_set_write_progress(
                self, state="error", error=succeed.get("error", "SUCCEED失败"),
                written=written, total=program_bytes,
            )
            return succeed

        elapsed = max(_sc_time.monotonic() - start_time, 0.001)
        result = {
            "success": True,
            "mode": "range-jswyll-iap",
            "profile": selected_profile,
            "model_id": selected_model,
            "start_addr": f"0x{start:08X}",
            "firmware_bytes": total,
            "written": written,
            "total": program_bytes,
            "packets": len(plan),
            "time": round(elapsed, 3),
            "elapsed_s": round(elapsed, 3),
            "speed": round((written / 1024.0) / elapsed, 3),
            "begin_tries": tries,
        }
        _upgrade_set_write_progress(self, state="done", **result)
        return result
    except Exception as e:
        _upgrade_set_write_progress(
            self, state="error", error=str(e), written=0, total=program_bytes,
        )
        return {"success": False, "error": str(e), "written": 0, "total": program_bytes}


_RANGE_N32_BOOT_MAGIC = b"N32B"
_RANGE_N32_APP_MAGIC = b"N32A"
_RANGE_N32_MAGIC = _RANGE_N32_BOOT_MAGIC
_RANGE_N32_APP_BASE = 0x08002000
_RANGE_N32_APP_END = 0x0800F7FF
_RANGE_N32_CONFIG_BASE = 0x0800F800
_RANGE_N32_PAGE_SIZE = 0x800
_RANGE_N32_WRITE_CHUNK_CAP = 224
_RANGE_N32_WRITE_RETRIES = 2
_RANGE_N32_STREAM_GAP_MS = 0
_RANGE_N32_CMD_HANDSHAKE = 0x31
_RANGE_N32_CMD_INFO = 0x32
_RANGE_N32_CMD_ERASE = 0x33
_RANGE_N32_CMD_WRITE = 0x34
_RANGE_N32_CMD_VERIFY = 0x35
_RANGE_N32_CMD_RESET = 0x36
_RANGE_N32_CMD_ENTER_APP = 0x37
_RANGE_N32_CMD_APP_ENTER_BOOT = 0x38
_RANGE_N32_CMD_STATUS = 0x39
_RANGE_N32_CMD_BALLISTIC_ECHO = 0x3A


def _range_n32_u32(value) -> int:
    try:
        parsed = int(value)
    except Exception:
        parsed = 0
    return max(0, min(parsed, 0xFFFFFFFF))


def _range_n32_boot_crc32_equiv(data: bytes) -> int:
    """Mirror MCU_Slave_Boot_N32 crc32_update()/crc32_calc_flash()."""
    crc = 0xFFFFFFFF
    for b in bytes(data or b""):
        crc ^= int(b) & 0xFF
        for _ in range(8):
            if crc & 1:
                crc = ((crc >> 1) ^ 0xEDB88320) & 0xFFFFFFFF
            else:
                crc = (crc >> 1) & 0xFFFFFFFF
    return crc ^ 0xFFFFFFFF


def _range_n32_status_name(status: int) -> str:
    names = {
        0x00: "ok",
        0x01: "bad_cmd",
        0x02: "bad_length",
        0x03: "bad_range",
        0x04: "bad_crc",
        0x05: "flash_error",
        0x06: "verify_error",
    }
    return names.get(int(status) & 0xFF, f"status_0x{int(status) & 0xFF:02X}")


def _range_n32_parse_verify_diag(out: dict, body: bytes) -> None:
    body_b = bytes(body or b"")
    if len(body_b) >= 16:
        out["verify_addr"] = f"0x{int.from_bytes(body_b[0:4], 'big'):08X}"
        out["verify_size"] = int.from_bytes(body_b[4:8], "big")
        out["expected_crc32"] = f"0x{int.from_bytes(body_b[8:12], 'big'):08X}"
        out["actual_crc32"] = f"0x{int.from_bytes(body_b[12:16], 'big'):08X}"
    elif len(body_b) >= 8:
        out["expected_crc32"] = f"0x{int.from_bytes(body_b[0:4], 'big'):08X}"
        out["actual_crc32"] = f"0x{int.from_bytes(body_b[4:8], 'big'):08X}"


def _range_n32_parse_status_diag(out: dict, body: bytes) -> None:
    body_b = bytes(body or b"")
    if len(body_b) < 44:
        return
    out["boot_written"] = int.from_bytes(body_b[0:4], "big")
    out["last_write_addr"] = f"0x{int.from_bytes(body_b[4:8], 'big'):08X}"
    out["last_write_len"] = int.from_bytes(body_b[8:12], "big")
    out["rx_irq_count"] = int.from_bytes(body_b[12:16], "big")
    out["rx_overflow_count"] = int.from_bytes(body_b[16:20], "big")
    out["rx_error_count"] = int.from_bytes(body_b[20:24], "big")
    out["last_verify_addr"] = f"0x{int.from_bytes(body_b[24:28], 'big'):08X}"
    out["last_verify_size"] = int.from_bytes(body_b[28:32], "big")
    out["expected_crc32"] = f"0x{int.from_bytes(body_b[32:36], 'big'):08X}"
    out["actual_crc32"] = f"0x{int.from_bytes(body_b[36:40], 'big'):08X}"
    if len(body_b) >= 52:
        out["write_gap_count"] = int.from_bytes(body_b[40:44], "big")
        out["duplicate_write_count"] = int.from_bytes(body_b[44:48], "big")
        out["last_cmd"] = f"0x{body_b[48]:02X}"
        out["last_status"] = int(body_b[49])
        out["last_write_status"] = int(body_b[50])
        out["last_verify_status"] = int(body_b[51])
        if len(body_b) >= 62:
            out["rx_byte_count"] = int.from_bytes(body_b[52:56], "big")
            out["rx_frame_len"] = int.from_bytes(body_b[56:58], "big")
            out["rx_payload_len"] = int.from_bytes(body_b[58:60], "big")
            rx_result = int(body_b[60])
            if rx_result >= 128:
                rx_result -= 256
            out["rx_result"] = rx_result
            out["last_rx_byte"] = f"0x{body_b[61]:02X}"
    else:
        out["write_gap_count"] = None
        out["duplicate_write_count"] = None
        out["last_cmd"] = f"0x{body_b[40]:02X}"
        out["last_status"] = int(body_b[41])
        out["last_write_status"] = int(body_b[42])
        out["last_verify_status"] = int(body_b[43])


def _range_n32_parse_response(res: dict, label: str, expected_cmd: int | None = None):
    out = dict(res or {})
    if not out.get("success"):
        return out

    payload = _upgrade_payload_from_frame_hex(str(out.get("data") or out.get("rx") or ""))
    out["payload_hex"] = payload.hex(" ").upper()
    frame_hex = str(out.get("data") or out.get("rx") or "")
    frame = bytes.fromhex(frame_hex.replace(" ", "")) if frame_hex else b""
    if not payload and len(frame) >= 6 and frame[0] == 0xAA and frame[2] == 0 and frame[3] == 0:
        expected_crc = _upgrade_crc16(frame[1:4])
        actual_crc = (frame[4] << 8) | frame[5]
        if actual_crc == expected_crc and (len(frame) == 6 or frame[-1] == 0x55):
            out["status"] = 0
            out["status_name"] = "short_ack"
            out["payload"] = ""
            out["mode"] = "range-n32-short-ack"
            out["short_ack"] = True
            if expected_cmd in (_RANGE_N32_CMD_HANDSHAKE, _RANGE_N32_CMD_INFO):
                out["success"] = False
                out["error"] = (
                    f"{label} 收到旧版空ACK，没有N32A/N32B版本信息；"
                    "请确认N32 Boot/App烧录的是当前源码"
                )
                return out
            out["error"] = ""
            return out
    if not payload:
        out.update({"success": False, "error": f"{label} 空响应"})
        return out

    if payload.startswith(_RANGE_N32_BOOT_MAGIC) or payload.startswith(_RANGE_N32_APP_MAGIC):
        out["status"] = 0
        out["status_name"] = "ok"
        out["payload"] = payload.hex(" ").upper()
        out["mode"] = "range-n32-app" if payload.startswith(_RANGE_N32_APP_MAGIC) else "range-n32-boot"
        return out

    status = payload[0]
    body = payload[1:]
    if status == 0 and (body.startswith(_RANGE_N32_BOOT_MAGIC) or body.startswith(_RANGE_N32_APP_MAGIC)):
        out["status"] = 0
        out["status_name"] = "ok"
        out["payload"] = body.hex(" ").upper()
        out["mode"] = "range-n32-app" if body.startswith(_RANGE_N32_APP_MAGIC) else "range-n32-boot"
        return out
    out["status"] = int(status)
    out["status_name"] = _range_n32_status_name(status)
    out["payload"] = body.hex(" ").upper()
    if expected_cmd == _RANGE_N32_CMD_VERIFY or status == 0x06:
        _range_n32_parse_verify_diag(out, body)
    if expected_cmd == _RANGE_N32_CMD_STATUS:
        _range_n32_parse_status_diag(out, body)
    if status != 0:
        diag = ""
        if out.get("expected_crc32") or out.get("actual_crc32"):
            loc = ""
            if out.get("verify_addr") or out.get("verify_size"):
                loc = f" addr={out.get('verify_addr', '--')} size={out.get('verify_size', '--')}"
            diag = (
                f"{loc} expected={out.get('expected_crc32')} "
                f"actual={out.get('actual_crc32')}"
            )
        out.update({"success": False, "error": f"{label} 失败: {_range_n32_status_name(status)}{diag}"})
    return out


def _range_n32_parse_ack_frame(frame: bytes, expected_cmd: int = _RANGE_N32_CMD_WRITE) -> dict:
    frame_b = bytes(frame or b"")
    payload = _upgrade_payload_from_frame_hex(frame_b.hex().upper())
    out = {
        "success": False,
        "status": None,
        "status_name": "no_status",
        "rx": _upgrade_hex(frame_b),
    }
    if payload:
        status = int(payload[0])
    elif (
        len(frame_b) >= 6 and frame_b[0] == 0xAA and
        frame_b[1] == ((expected_cmd | 0x80) & 0xFF) and
        frame_b[2] == 0 and frame_b[3] == 0
    ):
        status = 0
    else:
        out["error"] = "ACK帧无状态"
        return out
    out["status"] = status
    out["status_name"] = _range_n32_status_name(status)
    out["success"] = status == 0
    out["error"] = "" if status == 0 else f"N32 ACK错误: {_range_n32_status_name(status)}"
    return out


def _range_n32_collect_ack_frames(ser, rx_cursor: int, expected_count: int,
                                  timeout_ms: int, expected_cmd: int = _RANGE_N32_CMD_WRITE):
    frames = []
    collected = bytearray()
    all_raw = bytearray()
    diag_snapshot = []
    started = _sc_time.monotonic()
    deadline = started + max(0.1, float(timeout_ms or 1200) / 1000.0)
    while len(frames) < int(expected_count or 0) and _sc_time.monotonic() < deadline:
        try:
            chunk, rx_cursor = _upgrade_read_rx_available(ser, rx_cursor)
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "frames": frames,
                "raw": _upgrade_hex(bytes(all_raw)),
                "rx_cursor": rx_cursor,
                "elapsed_ms": int((_sc_time.monotonic() - started) * 1000),
            }
        if chunk:
            collected.extend(chunk)
            all_raw.extend(chunk)
            clean, diag_frames = _strip_glpx_diag_frames(bytes(collected))
            diag_snapshot = diag_frames
            direct_frames = _find_upgrade_response_frames(clean, expected_cmd, expected_count)
            mirror_frames = _proxy_diag_find_mirror_frames(diag_frames, expected_cmd)
            candidate_frames = direct_frames if len(direct_frames) >= len(mirror_frames) else mirror_frames
            frames = candidate_frames[:int(expected_count or 0)]
            if len(frames) >= int(expected_count or 0):
                collected.clear()
                break
        else:
            _sc_time.sleep(0.002)
    ok = len(frames) >= int(expected_count or 0)
    return {
        "success": ok,
        "frames": frames,
        "raw": _upgrade_hex(bytes(all_raw)),
        "proxy_diag": " ; ".join(_glpx_diag_summary(diag_snapshot)) if diag_snapshot else "",
        "rx_cursor": rx_cursor,
        "elapsed_ms": int((_sc_time.monotonic() - started) * 1000),
        "error": "" if ok else f"ACK窗口超时: got={len(frames)}/{expected_count}",
    }


def _range_n32_send_and_wait(self, cmd: int, payload: bytes = b"", timeout_ms: int = 1200, label: str = "N32"):
    tx = _build_upgrade_packet(cmd, bytes(payload or b""))
    res = _patched_upgrade_send_and_wait(self, tx, timeout_ms)
    return _range_n32_parse_response(res, label, cmd)


def _range_n32_send_only(self, cmd: int, payload: bytes = b"", label: str = "N32"):
    tx_hex = _build_upgrade_packet(cmd, bytes(payload or b""))
    try:
        tx = bytes.fromhex(tx_hex)
    except Exception as e:
        return {"success": False, "error": f"{label} hex解析失败: {e}", "tx": tx_hex}
    try:
        if not serial_manager.write(tx):
            return {"success": False, "error": f"{label} 发送失败", "tx": _upgrade_hex(tx)}
    except Exception as e:
        return {"success": False, "error": str(e), "tx": _upgrade_hex(tx)}
    return {"success": True, "bytes": len(tx), "tx": _upgrade_hex(tx)}


def _range_n32_stream_gap_ms(frame_len: int, requested_gap_ms: int | None = None) -> int:
    try:
        requested = int(requested_gap_ms) if requested_gap_ms is not None else int(_RANGE_N32_STREAM_GAP_MS or 0)
    except Exception:
        requested = int(_RANGE_N32_STREAM_GAP_MS or 0)
    return max(0, min(requested, 120))


def _range_n32_validate_window(start: int, size: int, app_end: int = _RANGE_N32_APP_END):
    start_i = _range_n32_u32(start)
    size_i = _range_n32_u32(size)
    end_i = _range_n32_u32(app_end)
    if size_i <= 0:
        raise ValueError("固件为空")
    if start_i < _RANGE_N32_APP_BASE:
        raise ValueError(f"测距N32 APP起始地址不能低于 0x{_RANGE_N32_APP_BASE:08X}")
    if end_i > _RANGE_N32_APP_END:
        raise ValueError(f"测距N32 APP结束地址不能超过 0x{_RANGE_N32_APP_END:08X}，0x0800F800 是配置页")
    if start_i + size_i - 1 > end_i:
        raise ValueError(
            f"固件超出测距N32 APP区: 0x{start_i:08X}+{size_i} > 0x{end_i:08X}"
        )
    if start_i >= _RANGE_N32_CONFIG_BASE:
        raise ValueError("不能写入测距板配置页")
    return start_i, size_i, end_i


def _range_n32_require_proxy(self, label: str,
                             allowed_modes=("normal_protocol",)):
    session = getattr(self, "_upgrade_proxy_session_id", None)
    target = str(getattr(self, "_upgrade_proxy_target", "") or "").strip().lower()
    mode = str(getattr(self, "_upgrade_proxy_mode", "") or "")
    if session and not mode:
        # Compatibility with a normal proxy opened before this patch loaded.
        mode = "normal_protocol"
    allowed = tuple(str(item) for item in (allowed_modes or ()))
    if session and target == "range" and mode in allowed:
        return None
    return {
        "success": False,
        "need_proxy": True,
        "proxy_mode": mode or None,
        "allowed_proxy_modes": list(allowed),
        "error": (
            f"{label}要求测距代理模式为 {', '.join(allowed)}；"
            f"当前 target={target or '--'} mode={mode or '--'}。"
            "请先完成当前事务并进入正确模式"
        ),
    }


def range_n32_enter_boot(self, wait_after_ms: int = 300):
    guard = _range_n32_require_proxy(self, "测距N32进Boot协议")
    if guard:
        return guard
    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接"}
    try:
        wait_i = max(0, min(int(wait_after_ms or 0), 2000))
    except Exception as e:
        return {"success": False, "error": f"参数错误: {e}"}

    frame = _build_upgrade_packet(_RANGE_N32_CMD_APP_ENTER_BOOT, _RANGE_N32_APP_MAGIC)
    data = bytes.fromhex(frame)
    try:
        # Old N32 App versions have two byte feeders. A preceding N32B probe
        # can leave ProbeFeed waiting for a byte and consume the first AA of
        # the real APP_TO_BOOT frame. Match the verified BLE upgrade flow:
        # send one sacrificial AA, wait for the feeder timeout, then send the
        # complete 0x38 frame. This compatibility sync is only for App->Boot.
        try:
            serial_manager.write(b"\xAA")
        except Exception:
            pass
        _sc_time.sleep(0.15)
        if not serial_manager.write(data):
            return {"success": False, "error": "发送进Boot协议失败", "sent": 0, "frame": frame}
        if wait_i > 0:
            _sc_time.sleep(wait_i / 1000.0)
        return {
            "success": True,
            "bytes": len(data) + 1,
            "bait_aa": True,
            "wait_ms": wait_i,
            "cmd": f"0x{_RANGE_N32_CMD_APP_ENTER_BOOT:02X}",
            "frame": frame,
        }
    except Exception as e:
        return {"success": False, "error": str(e), "sent": 0, "frame": frame}


def range_n32_probe(self, timeout_ms: int = 700):
    """Probe qingmiao N32 range side. Both APP and Boot can answer CMD_HANDSHAKE."""
    guard = _range_n32_require_proxy(self, "测距N32状态探测")
    if guard:
        return guard
    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接"}

    ser = getattr(serial_manager, "_serial", None)
    try:
        serial_manager.reset_input_buffer()
    except Exception:
        if ser is not None:
            try:
                ser.reset_input_buffer()
            except Exception:
                pass

    res = _range_n32_send_and_wait(
        self, _RANGE_N32_CMD_HANDSHAKE, _RANGE_N32_BOOT_MAGIC, timeout_ms, "N32状态探测"
    )
    if not res.get("success"):
        return res

    payload = bytes.fromhex(str(res.get("payload") or "").replace(" ", ""))
    mode = str(res.get("mode") or "")
    info = {
        "mode": mode or "range-n32-unknown",
        "app_base": f"0x{_RANGE_N32_APP_BASE:08X}",
        "app_end": f"0x{_RANGE_N32_APP_END:08X}",
        "config_base": f"0x{_RANGE_N32_CONFIG_BASE:08X}",
    }
    if len(payload) >= 8 and payload.startswith(_RANGE_N32_APP_MAGIC):
        version = int.from_bytes(payload[4:6], "big")
        info["version"] = version
        info["version_text"] = f"V{(version >> 8) & 0xFF}.{version & 0xFF}"
    if len(payload) >= 16 and payload.startswith(_RANGE_N32_APP_MAGIC):
        info["app_base"] = f"0x{int.from_bytes(payload[8:12], 'big'):08X}"
        reported_crc = int.from_bytes(payload[12:16], "big")
        info["reported_crc32"] = f"0x{reported_crc:08X}"
        info["crc32_valid"] = reported_crc not in (0, 0xFFFFFFFF)
        if info["crc32_valid"]:
            info["crc32"] = f"0x{reported_crc:08X}"
        if len(payload) >= 32:
            runtime_stage = int(payload[16])
            stage_names = {
                0: "reset",
                1: "hardware-ready",
                2: "power-ready",
                3: "parameters-ready",
                4: "sp56622-initializing",
                5: "sp56622-ready",
                6: "main-loop",
            }
            info.update({
                "runtime_stage": runtime_stage,
                "runtime_stage_name": stage_names.get(runtime_stage, "unknown"),
                "uart1_rx_flag": int(payload[17]),
                "uart1_rx_count": int.from_bytes(payload[18:20], "big"),
                "uart1_rx_bytes": int.from_bytes(payload[20:24], "big"),
                "ballistic_frames_rx": int.from_bytes(payload[24:26], "big"),
                "ballistic_frames_handled": int.from_bytes(payload[26:28], "big"),
                "ballistic_frames_valid": int.from_bytes(payload[28:30], "big"),
                "main_loop_heartbeat": int.from_bytes(payload[30:32], "big"),
            })
    elif len(payload) >= 16 and payload.startswith(_RANGE_N32_BOOT_MAGIC):
        info["version"] = int(payload[4])
        info["version_text"] = f"Boot V{int(payload[4])}"
        info["app_base"] = f"0x{int.from_bytes(payload[5:9], 'big'):08X}"
        info["app_end"] = f"0x{int.from_bytes(payload[9:13], 'big'):08X}"
        info["page_size"] = int.from_bytes(payload[13:15], "big")
        info["app_valid"] = bool(payload[15])
        info["reported_crc32"] = ""
        info["crc32_valid"] = False
    res.update(info)
    _upgrade_txrx_log_append(
        self, "info",
        f"[升级] N32状态解析: mode={info.get('mode')} app_base={info.get('app_base')} "
        f"reported_crc={info.get('reported_crc32', '--')} crc_valid={bool(info.get('crc32_valid'))}"
    )
    return res


_RANGE_N32_BALLISTIC_ECHO_DEFAULT_PARAMS = {
    "bc": 0.3,
    "angle_deg": 0,
    "velocity_ms": 800,
    "baseline_mm": 40,
    "zero_range_m": 100,
    "altitude_m": 0,
    "temp_c": 25,
    "humidity_pct": 50,
    "pressure_pa": 101325,
    "head_wind_ms": 0,
    "cross_wind_ms": 0,
    "model": "G1",
    "range_m": 100,
    "focal_mm": 0,
    "pixel_um": 0,
    "det_w": 0,
    "det_h": 0,
    "disp_w": 0,
    "disp_h": 0,
}


def _range_n32_ballistic_control(self, token: bytes, timeout_ms: int) -> dict:
    token_b = bytes(token or b"")
    res = _range_n32_send_and_wait(
        self,
        _RANGE_N32_CMD_BALLISTIC_ECHO,
        token_b,
        timeout_ms,
        f"N32弹道回环{token_b.decode('ascii', 'replace')}",
    )
    out = dict(res or {})
    try:
        ack_payload = bytes.fromhex(str(out.get("payload") or "").replace(" ", ""))
    except Exception:
        ack_payload = b""
    out["expected_ack_payload"] = token_b.decode("ascii", "replace")
    out["ack_payload"] = ack_payload.decode("ascii", "replace")
    out["ack_payload_match"] = ack_payload == token_b
    if out.get("success") and ack_payload != token_b:
        out["success"] = False
        out["error"] = (
            f"N32弹道回环ACK负载不匹配: expected={token_b!r} actual={ack_payload!r}"
        )
    return out


def _range_n32_collect_exact_echo(ser, rx_cursor: int, expected: bytes,
                                  timeout_ms: int) -> dict:
    expected_b = bytes(expected or b"")
    raw = bytearray()
    started = _sc_time.monotonic()
    deadline = started + max(0.1, float(timeout_ms or 1200) / 1000.0)
    match_offset = -1

    while _sc_time.monotonic() < deadline:
        try:
            chunk, rx_cursor = _upgrade_read_rx_available(ser, rx_cursor)
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "tx_len": len(expected_b),
                "rx_len": 0,
                "raw_rx_len": len(raw),
                "raw": _upgrade_hex(bytes(raw)),
                "exact_match": False,
                "first_diff_index": 0 if expected_b else None,
                "expected_byte": f"0x{expected_b[0]:02X}" if expected_b else None,
                "actual_byte": None,
                "rx_cursor": rx_cursor,
                "elapsed_ms": int((_sc_time.monotonic() - started) * 1000),
            }
        if chunk:
            raw.extend(chunk)
            match_offset = bytes(raw).find(expected_b)
            if match_offset >= 0:
                break
        else:
            _sc_time.sleep(0.002)

    raw_b = bytes(raw)
    if match_offset >= 0:
        candidate = raw_b[match_offset:match_offset + len(expected_b)]
    else:
        header = expected_b[:5]
        candidate_offset = raw_b.find(header) if header else -1
        if candidate_offset < 0:
            candidate_offset = 0
        candidate = raw_b[candidate_offset:candidate_offset + len(expected_b)]
        match_offset = candidate_offset if raw_b else -1

    first_diff = None
    expected_byte = None
    actual_byte = None
    compare_len = min(len(expected_b), len(candidate))
    for index in range(compare_len):
        if expected_b[index] != candidate[index]:
            first_diff = index
            expected_byte = expected_b[index]
            actual_byte = candidate[index]
            break
    if first_diff is None and len(candidate) != len(expected_b):
        first_diff = compare_len
        if compare_len < len(expected_b):
            expected_byte = expected_b[compare_len]
        if compare_len < len(candidate):
            actual_byte = candidate[compare_len]

    exact = len(candidate) == len(expected_b) and candidate == expected_b
    return {
        "success": exact,
        "error": "" if exact else "52字节回环不完整或内容不一致",
        "tx_len": len(expected_b),
        "rx_len": len(candidate),
        "raw_rx_len": len(raw_b),
        "match_offset": match_offset,
        "exact_match": exact,
        "first_diff_index": first_diff,
        "expected_byte": None if expected_byte is None else f"0x{expected_byte:02X}",
        "actual_byte": None if actual_byte is None else f"0x{actual_byte:02X}",
        "tx": _upgrade_hex(expected_b),
        "rx": _upgrade_hex(candidate),
        "raw": _upgrade_hex(raw_b),
        "rx_cursor": rx_cursor,
        "elapsed_ms": int((_sc_time.monotonic() - started) * 1000),
        "mirror_or_extra_bytes": max(0, len(raw_b) - len(candidate)),
    }


def range_n32_ballistic_echo(self, params: dict | None = None,
                             timeout_ms: int = 1200,
                             raw_idle_ms: int = 1800,
                             proxy_total_ms: int = 10000,
                             recover_proxy_idle_ms: int = 60000):
    """Close the PC->W515 RAW->N32 52-byte path, then prove NORMAL recovery."""
    from core import scope_protocol as _sp

    steps = []
    try:
        timeout_i = max(200, min(int(timeout_ms or 1200), 5000))
        raw_idle_i = max(timeout_i + 500, min(int(raw_idle_ms or 1800), 10000))
        total_i = max(raw_idle_i + 2000, min(int(proxy_total_ms or 10000), 60000))
        recover_idle_i = max(1000, min(int(recover_proxy_idle_ms or 60000), 300000))
    except Exception as e:
        return {"success": False, "stage": "parameter_error", "error": f"参数错误: {e}"}

    effective_params = dict(_RANGE_N32_BALLISTIC_ECHO_DEFAULT_PARAMS)
    effective_params.update(dict(params or {}))
    try:
        query = _sp.build_ballistic_query(effective_params)
    except Exception as e:
        return {"success": False, "stage": "query_build", "error": f"弹道查询编码失败: {e}"}
    if len(query) != 52:
        return {
            "success": False,
            "stage": "query_build",
            "error": f"弹道查询长度错误: expected=52 actual={len(query)}",
            "tx": _upgrade_hex(query),
        }
    if not serial_manager.is_connected():
        return {"success": False, "stage": "transport", "error": "未连接"}
    ser = getattr(serial_manager, "_serial", None)
    if ser is None:
        return {"success": False, "stage": "transport", "error": "底层串口未打开"}

    entered_raw = False
    echo_ack = None
    echo_result = None
    stop_ack = None
    recovery_start = None
    recovery_probe = None
    primary_error = ""
    primary_stage = ""

    with _upgrade_io_lock:
        _upgrade_hold_raw_exclusive()
        try:
            current_session = getattr(self, "_upgrade_proxy_session_id", None)
            current_mode = str(getattr(self, "_upgrade_proxy_mode", "") or "")
            if current_session and current_mode in _PROXY_DEDICATED_MODES:
                primary_stage = "proxy_busy_dedicated"
                primary_error = (
                    f"当前已有{current_mode}会话，不能注入GLPX切换命令；"
                    "先停止业务发送并等待其空闲超时"
                )
            elif current_session:
                pre_stop = upgrade_proxy_stop(
                    self, "range", 115200, recover_idle_i, total_i, None, 2000
                )
                steps.append({"step": "close_previous_proxy", "result": pre_stop})
                if not pre_stop.get("success"):
                    primary_stage = "close_previous_proxy"
                    primary_error = pre_stop.get("error") or "旧代理关闭失败"

            if not primary_error:
                entered = upgrade_proxy_enter_diagnostic_raw(
                    self,
                    target="range",
                    baud=115200,
                    idle_ms=raw_idle_i,
                    total_ms=total_i,
                    timeout_ms=3000,
                )
                steps.append({"step": "enter_raw_diagnostic", "result": entered})
                entered_raw = bool(entered.get("success"))
                if not entered_raw:
                    primary_stage = "enter_raw_diagnostic"
                    primary_error = entered.get("error") or "诊断RAW启动失败"

            if entered_raw and not primary_error:
                echo_ack = _range_n32_ballistic_control(self, b"ECHO", timeout_i)
                steps.append({"step": "n32_echo_arm", "result": echo_ack})
                if not echo_ack.get("success"):
                    primary_stage = "n32_echo_arm"
                    primary_error = echo_ack.get("error") or "N32 ECHO ACK失败"

            if entered_raw and not primary_error:
                rx_cursor = _upgrade_reset_rx_buffers(ser)
                try:
                    write_ok = bool(serial_manager.write(query))
                except Exception as e:
                    write_ok = False
                    primary_error = str(e)
                if not write_ok:
                    primary_stage = "query_send"
                    primary_error = primary_error or "52字节查询发送失败"
                    echo_result = {
                        "success": False,
                        "error": primary_error,
                        "tx_len": len(query),
                        "rx_len": 0,
                        "exact_match": False,
                        "tx": _upgrade_hex(query),
                    }
                else:
                    echo_result = _range_n32_collect_exact_echo(
                        ser, rx_cursor, query, timeout_i
                    )
                    if not echo_result.get("success"):
                        primary_stage = "ballistic_echo_compare"
                        primary_error = echo_result.get("error") or "弹道回环不一致"
                steps.append({"step": "ballistic_52b_echo", "result": echo_result})
        finally:
            if entered_raw:
                try:
                    stop_ack = _range_n32_ballistic_control(self, b"STOP", timeout_i)
                except Exception as e:
                    stop_ack = {"success": False, "error": str(e)}
                steps.append({"step": "n32_echo_stop", "result": stop_ack})
                if not primary_error and not stop_ack.get("success"):
                    primary_stage = "n32_echo_stop"
                    primary_error = stop_ack.get("error") or "N32 STOP ACK失败"

                # RAW mode deliberately cannot parse GLPX STOP. Silence is the
                # close signal; wait beyond the configured idle timeout.
                _sc_time.sleep((raw_idle_i + 650) / 1000.0)
                upgrade_proxy_clear_local(
                    self,
                    reason="raw_diagnostic_idle_elapsed",
                    device_state_confirmed=True,
                )
            _upgrade_release_raw_exclusive()

        if not (current_session and current_mode in _PROXY_DEDICATED_MODES):
            for attempt in range(2):
                recovery_start = upgrade_proxy_start(
                    self,
                    target="range",
                    baud=115200,
                    idle_ms=recover_idle_i,
                    total_ms=max(recover_idle_i + 1000, 300000),
                    force=True,
                    timeout_ms=3000,
                )
                if recovery_start.get("success") or attempt >= 1:
                    break
                _sc_time.sleep(0.75)
            steps.append({"step": "restore_normal_proxy", "result": recovery_start})
            if recovery_start and recovery_start.get("success"):
                recovery_probe = range_n32_probe(self, max(timeout_i, 700))
                steps.append({"step": "probe_after_restore", "result": recovery_probe})

    if not primary_error and not (recovery_start and recovery_start.get("success")):
        primary_stage = "restore_normal_proxy"
        primary_error = (recovery_start or {}).get("error") or "普通代理恢复失败"
    if not primary_error and not (recovery_probe and recovery_probe.get("success")):
        primary_stage = "probe_after_restore"
        primary_error = (recovery_probe or {}).get("error") or "恢复后N32探测失败"

    success = not primary_error
    return {
        "success": success,
        "stage": "closed_loop_complete" if success else primary_stage,
        "error": "" if success else primary_error,
        "mode_contract": [
            "enter_raw_diagnostic",
            "n32_echo_arm_ack",
            "ballistic_52b_exact_echo",
            "n32_echo_stop_ack",
            "raw_idle_restore_and_normal_probe",
        ],
        "tx_len": len(query),
        "rx_len": int((echo_result or {}).get("rx_len") or 0),
        "exact_match": bool((echo_result or {}).get("exact_match")),
        "first_diff_index": (echo_result or {}).get("first_diff_index"),
        "expected_byte": (echo_result or {}).get("expected_byte"),
        "actual_byte": (echo_result or {}).get("actual_byte"),
        "tx": _upgrade_hex(query),
        "rx": (echo_result or {}).get("rx", ""),
        "raw": (echo_result or {}).get("raw", ""),
        "echo_ack": echo_ack,
        "stop_ack": stop_ack,
        "recovery": {
            "proxy": recovery_start,
            "probe": recovery_probe,
            "normal_proxy_left_active": bool(
                recovery_start and recovery_start.get("success")
            ),
        },
        "steps": steps,
    }


def range_n32_boot_probe(self, timeout_ms: int = 1200):
    """Probe qingmiao N32 range Boot. Response is AA (cmd|80) LEN [status ...] CRC 55."""
    guard = _range_n32_require_proxy(
        self, "测距N32 Boot握手", ("normal_protocol", "raw_upgrade")
    )
    if guard:
        return guard
    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接"}

    ser = getattr(serial_manager, "_serial", None)
    for _ in range(2):
        try:
            serial_manager.reset_input_buffer()
        except Exception:
            if ser is not None:
                try:
                    ser.reset_input_buffer()
                except Exception:
                    pass
        _sc_time.sleep(0.05)

    res = _range_n32_send_and_wait(
        self, _RANGE_N32_CMD_HANDSHAKE, _RANGE_N32_MAGIC, timeout_ms, "N32 Boot握手"
    )
    if not res.get("success"):
        return res

    payload = bytes.fromhex(str(res.get("payload") or "").replace(" ", ""))
    if payload.startswith(_RANGE_N32_APP_MAGIC) or str(res.get("mode") or "") == "range-n32-app":
        res.update({
            "success": False,
            "mode": "range-n32-app",
            "need_enter_boot": True,
            "error": "N32当前仍在App模式，需要先发送0x38进入Boot",
        })
        return res
    if not payload.startswith(_RANGE_N32_BOOT_MAGIC):
        res.update({
            "success": False,
            "mode": str(res.get("mode") or "range-n32-unknown"),
            "error": "N32 Boot握手未返回N32B",
        })
        return res
    info = {
        "mode": "range-n32-boot",
        "app_base": f"0x{_RANGE_N32_APP_BASE:08X}",
        "app_end": f"0x{_RANGE_N32_APP_END:08X}",
        "config_base": f"0x{_RANGE_N32_CONFIG_BASE:08X}",
        "page_size": _RANGE_N32_PAGE_SIZE,
    }
    if len(payload) >= 16 and payload[:4] == _RANGE_N32_MAGIC:
        info.update({
            "boot_version": payload[4],
            "reported_app_base": f"0x{int.from_bytes(payload[5:9], 'big'):08X}",
            "reported_app_end": f"0x{int.from_bytes(payload[9:13], 'big'):08X}",
            "reported_page_size": int.from_bytes(payload[13:15], "big"),
            "reported_flags": payload[15],
        })
    res.update(info)
    return res


def range_n32_boot_reset(self, enter_app: bool = True, timeout_ms: int = 1000):
    guard = _range_n32_require_proxy(
        self, "测距N32 Boot跳转/复位", ("normal_protocol", "raw_upgrade")
    )
    if guard:
        return guard
    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接"}
    cmd = _RANGE_N32_CMD_ENTER_APP if bool(enter_app) else _RANGE_N32_CMD_RESET
    label = "N32 Boot跳APP" if bool(enter_app) else "N32 Boot复位"
    return _range_n32_send_and_wait(self, cmd, _RANGE_N32_MAGIC, timeout_ms, label)


def range_n32_boot_status(self, timeout_ms: int = 1200):
    guard = _range_n32_require_proxy(
        self, "测距N32 Boot状态", ("normal_protocol", "raw_upgrade")
    )
    if guard:
        return guard
    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接"}
    res = _range_n32_send_and_wait(
        self, _RANGE_N32_CMD_STATUS, b"", timeout_ms, "N32 Boot状态"
    )
    if res.get("success"):
        _upgrade_txrx_log_append(
            self, "info",
            "[升级] N32 Boot状态: "
            f"written={res.get('boot_written')} "
            f"last_write={res.get('last_write_addr')}+{res.get('last_write_len')} "
            f"rx_irq={res.get('rx_irq_count')} overflow={res.get('rx_overflow_count')} "
            f"rx_err={res.get('rx_error_count')} "
            f"gap={res.get('write_gap_count')} dup={res.get('duplicate_write_count')} "
            f"verify={res.get('expected_crc32')}/{res.get('actual_crc32')} "
            f"last_cmd={res.get('last_cmd')} "
            f"rx_result={res.get('rx_result')} rx_len={res.get('rx_payload_len')} "
            f"rx_bytes={res.get('rx_byte_count')} last_rx={res.get('last_rx_byte')}"
        )
    return res


def range_n32_boot_flash(self, firmware_hex: str,
                         start_addr: int = _RANGE_N32_APP_BASE,
                         app_end: int = _RANGE_N32_APP_END,
                         chunk_size: int = _RANGE_N32_WRITE_CHUNK_CAP,
                         erase: bool = True,
                         probe_timeout_ms: int = 1200,
                         erase_timeout_ms: int = 8000,
                         write_timeout_ms: int = 3500,
                         verify_timeout_ms: int = 12000,
                         reset_after: bool = True,
                         stream_write: bool = True,
                         fallback_ack_on_verify_fail: bool = True,
                         ack_window_packets: int = 4,
                         inter_packet_ms: int = 0,
                         raw_recover_idle_ms: int = 2000,
                         raw_reopen_on_fallback: bool = True,
                         ble_gatt_chunk: int | None = None,
                         raw_recover_total_ms: int = 300000):
    """Flash qingmiao N32 range Boot through the main-board UART1 proxy.

    Fast path: erase once, write chunks, and verify only one final CRC32 over
    the real App bytes. Boot should program padded 0xFF bytes when the final
    chunk is not word-aligned, but CRC must be computed on the original bytes.
    """
    try:
        firmware = bytes.fromhex((firmware_hex or "").replace(" ", "").replace(",", ""))
        start, size, end = _range_n32_validate_window(int(start_addr), len(firmware), int(app_end))
        chunk = int(chunk_size or _RANGE_N32_WRITE_CHUNK_CAP)
    except Exception as e:
        return {"success": False, "error": f"参数错误: {e}", "written": 0}

    guard = _range_n32_require_proxy(
        self, "测距N32 Boot升级", ("normal_protocol", "raw_upgrade")
    )
    if guard:
        guard["written"] = 0
        return guard

    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接", "written": 0}

    chunk = max(16, min(chunk, _RANGE_N32_WRITE_CHUNK_CAP))
    chunk = max(16, (chunk // 4) * 4)
    try:
        requested_stream_gap_ms = max(0, min(int(inter_packet_ms if inter_packet_ms is not None else _RANGE_N32_STREAM_GAP_MS), 120))
    except Exception:
        requested_stream_gap_ms = _RANGE_N32_STREAM_GAP_MS
    try:
        raw_recover_idle_i = max(2000, min(int(raw_recover_idle_ms or 2000), 30000))
    except Exception:
        raw_recover_idle_i = 2000
    try:
        requested_gatt_chunk = None if ble_gatt_chunk is None else int(ble_gatt_chunk)
    except Exception:
        requested_gatt_chunk = None
    try:
        raw_recover_total_i = max(raw_recover_idle_i + 1000, min(int(raw_recover_total_ms or 300000), 900000))
    except Exception:
        raw_recover_total_i = 300000
    ser = getattr(serial_manager, "_serial", None)
    transport = str(getattr(serial_manager, "_transport", "") or "")
    is_ble_transport = bool(transport == "ble" or (ser is not None and ser.__class__.__name__ == "BleSerial"))
    old_gatt_chunk = None
    gatt_chunk_was_set = False
    applied_gatt_chunk = None
    if is_ble_transport and ser is not None and requested_gatt_chunk:
        old_gatt_chunk = getattr(ser, "_gatt_write_chunk", None)
        gatt_chunk_was_set = True
        try:
            applied_gatt_chunk = max(20, min(int(requested_gatt_chunk), 244))
            ser._gatt_write_chunk = applied_gatt_chunk
        except Exception:
            pass
    last_stream_gap_ms = requested_stream_gap_ms
    erase_size = ((size + _RANGE_N32_PAGE_SIZE - 1) // _RANGE_N32_PAGE_SIZE) * _RANGE_N32_PAGE_SIZE
    if start + erase_size - 1 > end:
        return {
            "success": False,
            "error": f"擦除范围会碰到配置页/越界: 0x{start:08X}+{erase_size}",
            "written": 0,
        }

    app_crc = binascii.crc32(firmware) & 0xFFFFFFFF
    n32_equiv_crc = _range_n32_boot_crc32_equiv(firmware)
    start_time = _sc_time.monotonic()
    total_packets = (size + chunk - 1) // chunk
    _upgrade_set_write_progress(
        self, state="range_n32_begin", mode="range-n32-boot", written=0,
        total=size, packets=total_packets, packet_index=0,
        address=f"0x{start:08X}", crc=f"0x{app_crc:08X}", speed=0.0,
        txrx_log=[], txrx_log_seq=0,
    )
    _upgrade_txrx_log_append(
        self, "info",
        f"[升级] N32 CRC计划: source=host-binascii.crc32 start=0x{start:08X} "
        f"end=0x{end:08X} size={size}B erase={erase_size}B crc=0x{app_crc:08X} "
        f"chunk={chunk}B stream={bool(stream_write)} gap={requested_stream_gap_ms}ms "
        f"requested_ack_window={int(ack_window_packets or 0)} "
        f"gatt={applied_gatt_chunk or (getattr(ser, '_gatt_write_chunk', None) if ser is not None else None)} "
        f"raw_idle={raw_recover_idle_i}ms raw_total={raw_recover_total_i}ms"
    )
    _upgrade_txrx_log_append(
        self, "info",
        f"[升级] N32 CRC交叉验证: host_binascii=0x{app_crc:08X}, "
        f"n32_boot_c_sim=0x{n32_equiv_crc:08X}, match={app_crc == n32_equiv_crc}, "
        f"range=0x{start:08X}-0x{start + size - 1:08X}, size={size}B"
    )

    try:
        try:
            serial_manager.reset_input_buffer()
        except Exception:
            pass

        probe = range_n32_boot_probe(self, probe_timeout_ms)
        if not probe.get("success"):
            _upgrade_set_write_progress(self, state="error", error=probe.get("error"), written=0, total=size)
            return {
                "success": False,
                "error": probe.get("error") or "N32 Boot握手失败",
                "probe": probe,
                "written": 0,
                "total": size,
            }

        if erase:
            _upgrade_set_write_progress(
                self, state="range_n32_erasing", mode="range-n32-boot",
                written=0, total=size, address=f"0x{start:08X}",
            )
            erase_payload = (
                _RANGE_N32_MAGIC +
                start.to_bytes(4, "big") +
                erase_size.to_bytes(4, "big") +
                _RANGE_N32_PAGE_SIZE.to_bytes(2, "big")
            )
            erase_res = _range_n32_send_and_wait(
                self, _RANGE_N32_CMD_ERASE, erase_payload, erase_timeout_ms, "N32 Boot擦除"
            )
            if not erase_res.get("success"):
                _upgrade_set_write_progress(
                    self, state="error", error=erase_res.get("error"), written=0, total=size
                )
                erase_res.update({"written": 0, "total": size, "erase_size": erase_size})
                return erase_res

        written = 0
        last_ack = None
        used_ack_fallback = False
        _upgrade_set_write_progress(
            self, state="range_n32_writing", mode="range-n32-boot",
            written=0, total=size, packets=total_packets, packet_index=0,
            address=f"0x{start:08X}", speed=0.0,
        )

        def _erase_once(label: str):
            if not erase:
                return {"success": True, "skipped": True}
            _upgrade_txrx_log_append(self, "info", f"[升级] {label}: 擦除 0x{start:08X}+{erase_size}B")
            erase_payload2 = (
                _RANGE_N32_MAGIC +
                start.to_bytes(4, "big") +
                erase_size.to_bytes(4, "big") +
                _RANGE_N32_PAGE_SIZE.to_bytes(2, "big")
            )
            return _range_n32_send_and_wait(
                self, _RANGE_N32_CMD_ERASE, erase_payload2, erase_timeout_ms, f"N32 Boot擦除({label})"
            )

        def _status_once(label: str, timeout_ms: int = 1200):
            res = range_n32_boot_status(self, timeout_ms)
            if res.get("success"):
                _upgrade_txrx_log_append(
                    self, "info",
                    f"[升级] {label}: N32 written={res.get('boot_written')} "
                    f"last_write={res.get('last_write_addr')}+{res.get('last_write_len')} "
                    f"rx_irq={res.get('rx_irq_count')} overflow={res.get('rx_overflow_count')} "
                    f"rx_err={res.get('rx_error_count')} gap={res.get('write_gap_count')} "
                    f"dup={res.get('duplicate_write_count')} verify_actual={res.get('actual_crc32')} "
                    f"rx_result={res.get('rx_result')} rx_len={res.get('rx_payload_len')} "
                    f"rx_bytes={res.get('rx_byte_count')} last_rx={res.get('last_rx_byte')}"
                )
            else:
                _upgrade_txrx_log_append(
                    self, "warn",
                    f"[升级] {label}: N32状态无响应 {res.get('error') or 'timeout'}"
                )
            return res

        def _recover_raw_proxy_for_fallback(reason: str):
            if not bool(raw_reopen_on_fallback):
                return {"success": True, "skipped": True}
            _upgrade_txrx_log_append(
                self, "warn",
                f"[升级] {reason}: 停止BLE输入等待RAW idle {raw_recover_idle_i}ms自动恢复NORMAL"
            )
            _sc_time.sleep((raw_recover_idle_i + 900) / 1000.0)
            try:
                upgrade_proxy_clear_local(
                    self,
                    reason="raw_upgrade_fallback_idle_elapsed",
                    device_state_confirmed=True,
                )
            except Exception:
                pass
            _upgrade_txrx_log_append(
                self, "warn",
                "[升级] ACK重试前重新启动RAW透传代理"
            )
            reopen = upgrade_proxy_start(
                self, "range", 115200, raw_recover_idle_i, raw_recover_total_i,
                None, True, 3000, True
            )
            if not reopen.get("success"):
                _upgrade_txrx_log_append(
                    self, "err",
                    f"[升级] ACK重试RAW代理重启失败: {reopen.get('error') or reopen.get('err_name') or 'unknown'}"
                )
            else:
                _upgrade_txrx_log_append(
                    self, "info",
                    f"[升级] ACK重试RAW代理已重启 session=0x{int(reopen.get('session_id') or 0):08X}"
                )
            return reopen

        def _close_stream_tail_before_verify():
            if not use_stream_write:
                return {"success": True, "skipped": True}
            _sc_time.sleep(0.25)
            _upgrade_txrx_log_append(
                self, "info",
                "[升级] RAW流式写完：跳过多次STATUS尾包探针，直接进入最终CRC VERIFY"
            )
            return {"success": True, "raw_stream_direct_verify": True}

            tail_status = {}
            for attempt in range(1, 6):
                _sc_time.sleep(0.12 + 0.08 * attempt)
                tail_status = _status_once(f"流式尾包落盘确认 {attempt}/5", 1500)
                if not tail_status.get("success"):
                    continue
                try:
                    boot_written = int(tail_status.get("boot_written") or 0)
                except Exception:
                    boot_written = 0
                if boot_written >= size:
                    return {"success": True, "boot_written": boot_written, "status": tail_status}
                if int(tail_status.get("rx_overflow_count") or 0) > 0:
                    return {
                        "success": False,
                        "need_fallback": True,
                        "status": tail_status,
                        "error": "N32 RX overflow during stream write",
                    }

            if not tail_status.get("success"):
                _upgrade_txrx_log_append(
                    self, "warn",
                    "[升级] 流式尾包状态不可用，继续VERIFY；如失败再ACK回退"
                )
                return {"success": True, "status_unavailable": True}

            try:
                boot_written = int(tail_status.get("boot_written") or 0)
            except Exception:
                boot_written = 0
            if 0 <= boot_written < size and (boot_written % 4) == 0:
                missing = size - boot_written
                _upgrade_txrx_log_append(
                    self, "warn",
                    f"[升级] 流式尾包未落盘: N32 written={boot_written}/{size}, "
                    f"缺少{missing}B，改为ACK补写尾部，不整片重擦"
                )
                tail_write = _write_packets(True, "流式尾部补写", boot_written)
                if not tail_write.get("success"):
                    return tail_write
                return {"success": True, "tail_repaired": True, "boot_written": size}

            return {
                "success": False,
                "need_fallback": True,
                "status": tail_status,
                "error": f"N32 written异常: {boot_written}/{size}",
            }

        def _write_packets(write_ack: bool, pass_label: str, start_offset: int = 0):
            nonlocal written, last_ack, last_stream_gap_ms
            try:
                start_offset_i = max(0, min(int(start_offset or 0), size))
            except Exception:
                start_offset_i = 0
            written = start_offset_i
            last_ack = None
            mode_text = "ACK保守模式" if write_ack else "流式无ACK模式"
            start_packet = (start_offset_i // chunk) + 1
            _upgrade_txrx_log_append(
                self, "info",
                f"[升级] {pass_label}: N32 WRITE {mode_text}, chunk={chunk}B, "
                f"packets={total_packets}, start_offset={start_offset_i}"
            )
            for index, offset in enumerate(range(start_offset_i, size, chunk), start=start_packet):
                loop_start = _sc_time.monotonic()
                data = firmware[offset:offset + chunk]
                write_data = data
                if len(write_data) % 4:
                    write_data += b"\xFF" * (4 - (len(write_data) % 4))
                addr = start + offset
                write_payload = (
                    (b"\x01" if write_ack else b"") +
                    addr.to_bytes(4, "big") +
                    write_data
                )
                if write_ack:
                    send_res = {"success": False, "error": "not sent"}
                    max_ack_attempts = 4
                    for ack_attempt in range(1, max_ack_attempts + 1):
                        send_res = _range_n32_send_and_wait(
                            self, _RANGE_N32_CMD_WRITE, write_payload, write_timeout_ms, "N32 Boot写入ACK"
                        )
                        if send_res.get("success"):
                            if ack_attempt > 1:
                                _upgrade_txrx_log_append(
                                    self, "rx",
                                    f"[升级] ← WRITE ACK重试成功 包{index}/{total_packets} "
                                    f"addr=0x{addr:08X} attempt={ack_attempt}"
                                )
                            break
                        if ack_attempt < max_ack_attempts:
                            _upgrade_txrx_log_append(
                                self, "warn",
                                f"[升级] WRITE ACK超时/失败 包{index}/{total_packets} "
                                f"addr=0x{addr:08X} attempt={ack_attempt}/{max_ack_attempts}: "
                                f"{send_res.get('error') or send_res.get('status_name') or 'unknown'}，重发同包"
                            )
                            _sc_time.sleep(0.18 * ack_attempt)
                else:
                    send_res = _range_n32_send_only(
                        self, _RANGE_N32_CMD_WRITE, write_payload, "N32 Boot流式写入"
                    )
                if not send_res.get("success"):
                    send_res.update({
                        "written": written,
                        "total": size,
                        "packet_index": index,
                        "address": f"0x{addr:08X}",
                        "write_ack": write_ack,
                    })
                    _upgrade_set_write_progress(
                        self, state="error", error=send_res.get("error"), written=written,
                        total=size, packet_index=index, address=f"0x{addr:08X}",
                    )
                    return send_res

                frame_len = int(send_res.get("bytes") or (len(write_payload) + 7))
                stream_gap_ms = _range_n32_stream_gap_ms(frame_len, requested_stream_gap_ms)
                last_stream_gap_ms = stream_gap_ms
                written += len(data)
                if write_ack:
                    last_ack = send_res.get("rx") or send_res.get("data") or ""
                elapsed_now = max(_sc_time.monotonic() - start_time, 0.001)
                if index == 1 or (index % 10) == 0 or index == total_packets:
                    _upgrade_txrx_log_append(
                        self, "tx",
                        f"[升级] → WRITE 包{index}/{total_packets} addr=0x{addr:08X} "
                        f"len={len(data)}B ({mode_text}, gap={stream_gap_ms}ms)"
                    )
                _upgrade_set_write_progress(
                    self, state="range_n32_writing", mode="range-n32-boot",
                    written=written, total=size, packets=total_packets, packet_index=index,
                    offset=written, address=f"0x{addr:08X}",
                    speed=round((written / 1024.0) / elapsed_now, 3),
                    last_ack=last_ack, stream_gap_ms=stream_gap_ms,
                    stream_write=not write_ack, write_ack=write_ack,
                )
                min_gap_s = max(0.0, float(stream_gap_ms) / 1000.0)
                elapsed_loop = _sc_time.monotonic() - loop_start
                if elapsed_loop < min_gap_s:
                    _sc_time.sleep(min_gap_s - elapsed_loop)
            return {"success": True, "written": written}

        def _write_packets_window_ack(pass_label: str, window_packets: int):
            nonlocal written, last_ack, last_stream_gap_ms
            ser = getattr(serial_manager, "_serial", None)
            if ser is None:
                return {"success": False, "error": "底层串口未打开", "written": written}
            written = 0
            last_ack = None
            requested_window = max(1, int(window_packets or 1))
            max_by_rx_buf = max(1, int(1100 // max(chunk + 12, 1)))
            window = max(1, min(requested_window, max_by_rx_buf))
            _upgrade_txrx_log_append(
                self, "info",
                f"[升级] {pass_label}: N32 WRITE 窗口ACK模式, chunk={chunk}B, "
                f"packets={total_packets}, requested_window={requested_window}, "
                f"effective_window={window}, proxy_buf≈1100B"
            )
            rx_cursor = _upgrade_reset_rx_buffers(ser)
            packets = []
            for index, offset in enumerate(range(0, size, chunk), start=1):
                data = firmware[offset:offset + chunk]
                write_data = data
                if len(write_data) % 4:
                    write_data += b"\xFF" * (4 - (len(write_data) % 4))
                addr_i = start + offset
                payload_i = b"\x01" + addr_i.to_bytes(4, "big") + write_data
                tx_i = bytes.fromhex(_build_upgrade_packet(_RANGE_N32_CMD_WRITE, payload_i))
                packets.append((index, offset, addr_i, data, tx_i))

            next_send = 0
            acked = 0
            send_count = 0
            while acked < len(packets):
                batch_start = next_send
                batch_end = min(len(packets), batch_start + window)
                if batch_start >= batch_end:
                    break
                for i in range(batch_start, batch_end):
                    index, offset, addr_i, data, tx_i = packets[i]
                    if index == 1 or (index % 10) == 0 or index == total_packets:
                        _upgrade_txrx_log_append(
                            self, "tx",
                            f"[升级] → WRITE 包{index}/{total_packets} addr=0x{addr_i:08X} "
                            f"len={len(data)}B (窗口ACK {window}包)"
                        )
                    try:
                        if not serial_manager.write(tx_i):
                            raise RuntimeError("发送失败")
                    except Exception as e:
                        return {
                            "success": False,
                            "error": f"窗口发送失败 packet={index}/{total_packets}: {e}",
                            "written": written,
                            "packet_index": index,
                            "address": f"0x{addr_i:08X}",
                            "tx": _upgrade_hex(tx_i),
                        }
                    send_count += 1
                next_send = batch_end

                got = _range_n32_collect_ack_frames(
                    ser, rx_cursor, batch_end - batch_start, write_timeout_ms, _RANGE_N32_CMD_WRITE
                )
                rx_cursor = int(got.get("rx_cursor", rx_cursor) or rx_cursor)
                frames = list(got.get("frames") or [])
                if len(frames) < (batch_end - batch_start):
                    raw_hint = str(got.get("raw") or "")
                    _upgrade_txrx_log_append(
                        self, "err",
                        f"[升级] 窗口ACK失败: need={batch_end - batch_start} got={len(frames)} "
                        f"packet={packets[batch_start][0]}/{total_packets} "
                        f"elapsed={got.get('elapsed_ms')}ms raw={raw_hint[:700]}"
                    )
                    return {
                        "success": False,
                        "error": got.get("error") or f"窗口ACK不足 got={len(frames)}/{batch_end - batch_start}",
                        "written": written,
                        "packet_index": packets[batch_start][0],
                        "address": f"0x{packets[batch_start][2]:08X}",
                        "raw": got.get("raw", ""),
                        "elapsed_ms": got.get("elapsed_ms"),
                    }

                for rel, frame in enumerate(frames):
                    pkt = packets[batch_start + rel]
                    ack = _range_n32_parse_ack_frame(frame, _RANGE_N32_CMD_WRITE)
                    if not ack.get("success"):
                        return {
                            "success": False,
                            "error": ack.get("error") or "N32窗口ACK错误",
                            "written": written,
                            "packet_index": pkt[0],
                            "address": f"0x{pkt[2]:08X}",
                            "rx": ack.get("rx", ""),
                            "status": ack.get("status"),
                            "status_name": ack.get("status_name"),
                        }
                    acked += 1
                    written += len(pkt[3])
                    last_ack = ack.get("rx", "")
                    last_stream_gap_ms = 0
                elapsed_now = max(_sc_time.monotonic() - start_time, 0.001)
                _upgrade_set_write_progress(
                    self, state="range_n32_writing", mode="range-n32-window-ack",
                    written=written, total=size, packets=total_packets, packet_index=acked,
                    offset=written, address=f"0x{packets[acked - 1][2]:08X}",
                    speed=round((written / 1024.0) / elapsed_now, 3),
                    last_ack=last_ack, stream_gap_ms=0,
                    stream_write=False, write_ack=True, ack_window_packets=window,
                )
                if acked == total_packets or (acked % 20) == 0:
                    _upgrade_txrx_log_append(
                        self, "rx",
                        f"[升级] ← WINDOW ACK OK {acked}/{total_packets} written={written}B"
                    )
            return {
                "success": True,
                "written": written,
                "window_ack": True,
                "ack_window_packets": window,
                "sent": send_count,
            }

        use_stream_write = bool(stream_write)
        requested_window_ack = (not use_stream_write) and int(ack_window_packets or 0) > 1
        if requested_window_ack:
            _upgrade_txrx_log_append(
                self, "warn",
                "[升级] N32测距升级已禁用窗口ACK，改用每包ACK稳定写；窗口ACK仅保留给主控Boot链路"
            )
        window_ack_enabled = False
        if window_ack_enabled:
            write_res = _write_packets_window_ack("首次写入", int(ack_window_packets or 4))
            if not write_res.get("success"):
                _upgrade_set_write_progress(
                    self, state="error", error=write_res.get("error"), written=write_res.get("written", 0),
                    total=size, packet_index=write_res.get("packet_index"), address=write_res.get("address"),
                )
                return write_res
        else:
            write_res = _write_packets(not use_stream_write, "首次写入")
        if not write_res.get("success"):
            return write_res
        tail_close = _close_stream_tail_before_verify()
        if not tail_close.get("success"):
            _upgrade_txrx_log_append(
                self, "warn",
                f"[升级] 流式尾包闭环失败，后续VERIFY失败将走ACK重试: {tail_close.get('error') or 'unknown'}"
            )

        verify_payload = (
            _RANGE_N32_MAGIC +
            start.to_bytes(4, "big") +
            size.to_bytes(4, "big") +
            app_crc.to_bytes(4, "big")
        )
        verify_payload_hex = verify_payload.hex(" ").upper()
        _upgrade_set_write_progress(
            self, state="range_n32_verifying", mode="range-n32-boot",
            written=written, total=size, crc=f"0x{app_crc:08X}",
        )
        _upgrade_txrx_log_append(
            self, "tx",
            f"[升级] → VERIFY start=0x{start:08X} size={size}B crc=0x{app_crc:08X} "
            f"n32_sim=0x{n32_equiv_crc:08X} written={written}B "
            f"mode={'stream' if use_stream_write else 'ack'} payload={verify_payload_hex}"
        )
        if use_stream_write:
            _status_once("流式写完VERIFY前状态", 1500)
        verify = _range_n32_send_and_wait(
            self, _RANGE_N32_CMD_VERIFY, verify_payload, verify_timeout_ms, "N32 Boot CRC校验"
        )
        if (
            not verify.get("success") and
            use_stream_write and
            bool(fallback_ack_on_verify_fail) and
            bool(erase)
        ):
            used_ack_fallback = True
            _upgrade_txrx_log_append(
                self, "warn",
                f"[升级] ⚠ 流式写入VERIFY失败，改用ACK保守模式重试: {verify.get('error') or 'verify failed'}"
            )
            fail_status = _status_once("流式VERIFY失败后状态", 1500)
            if fail_status.get("success"):
                try:
                    fail_written = int(fail_status.get("boot_written") or 0)
                except Exception:
                    fail_written = 0
                if 0 <= fail_written < size and (fail_written % 4) == 0:
                    _upgrade_txrx_log_append(
                        self, "warn",
                        f"[升级] VERIFY失败但N32未写满: written={fail_written}/{size}, "
                        "先按Boot真实进度ACK补写后再VERIFY"
                    )
                    repair_res = _write_packets(True, "VERIFY失败断点补写", fail_written)
                    if not repair_res.get("success"):
                        return repair_res
                    _upgrade_txrx_log_append(
                        self, "tx",
                        f"[升级] → VERIFY(断点补写后) start=0x{start:08X} size={size}B "
                        f"crc=0x{app_crc:08X} n32_sim=0x{n32_equiv_crc:08X} "
                        f"written={written}B payload={verify_payload_hex}"
                    )
                    verify = _range_n32_send_and_wait(
                        self, _RANGE_N32_CMD_VERIFY, verify_payload, verify_timeout_ms,
                        "N32 Boot CRC校验(断点补写后)"
                    )
                    if verify.get("success"):
                        used_ack_fallback = True
                    else:
                        _upgrade_txrx_log_append(
                            self, "warn",
                            f"[升级] 断点补写后VERIFY仍失败，继续整片擦除ACK重试: "
                            f"{verify.get('error') or verify.get('status_name') or 'verify failed'}"
                        )
            if verify.get("success"):
                _upgrade_txrx_log_append(
                    self, "rx",
                    f"[升级] ← VERIFY OK after resume size={size}B crc=0x{app_crc:08X} "
                    f"{_upgrade_wait_diag(verify, limit=256)}"
                )
            elif not fail_status.get("success"):
                _upgrade_txrx_log_append(
                    self, "warn",
                    "[升级] 当前RAW链路可能已失步；等待主控RAW空闲恢复后需要重新启动RAW代理再执行ACK重试"
                )
                reopen_res = _recover_raw_proxy_for_fallback("流式VERIFY超时")
                if not reopen_res.get("success"):
                    reopen_res.update({"written": written, "total": size})
                    _upgrade_set_write_progress(
                        self, state="error", error=reopen_res.get("error"), written=written, total=size
                    )
                    return reopen_res
            if verify.get("success"):
                pass
            else:
                _upgrade_set_write_progress(
                    self, state="range_n32_erasing", mode="range-n32-boot-ack-retry",
                    written=0, total=size, address=f"0x{start:08X}", crc=f"0x{app_crc:08X}",
                    retry_reason=verify.get("error") or verify.get("status_name") or "verify failed",
                )
                retry_erase = _erase_once("VERIFY失败重试")
                if not retry_erase.get("success"):
                    retry_erase.update({"written": 0, "total": size, "erase_size": erase_size})
                    _upgrade_set_write_progress(
                        self, state="error", error=retry_erase.get("error"), written=0, total=size
                    )
                    return retry_erase
                _upgrade_set_write_progress(
                    self, state="range_n32_writing", mode="range-n32-boot-ack-retry",
                    written=0, total=size, packets=total_packets, packet_index=0,
                    address=f"0x{start:08X}", crc=f"0x{app_crc:08X}",
                    retry_reason=verify.get("error") or verify.get("status_name") or "verify failed",
                )
                write_res = _write_packets(True, "VERIFY失败重试")
                if not write_res.get("success"):
                    return write_res
                _upgrade_set_write_progress(
                    self, state="range_n32_verifying", mode="range-n32-boot",
                    written=written, total=size, crc=f"0x{app_crc:08X}",
                )
                _upgrade_txrx_log_append(
                    self, "tx",
                    f"[升级] → VERIFY(ACK重试) start=0x{start:08X} size={size}B "
                    f"crc=0x{app_crc:08X} n32_sim=0x{n32_equiv_crc:08X} "
                    f"written={written}B payload={verify_payload_hex}"
                )
                verify = _range_n32_send_and_wait(
                    self, _RANGE_N32_CMD_VERIFY, verify_payload, verify_timeout_ms, "N32 Boot CRC校验(ACK重试)"
                )

        if not verify.get("success"):
            verify.update({"written": written, "total": size, "crc": f"0x{app_crc:08X}"})
            final_status = _status_once("VERIFY最终失败后状态", 1500)
            if final_status.get("success"):
                verify["status_after_verify_fail"] = final_status
            crc_diag = ""
            if verify.get("expected_crc32") or verify.get("actual_crc32"):
                crc_diag = f" expected={verify.get('expected_crc32')} actual={verify.get('actual_crc32')}"
            _upgrade_txrx_log_append(
                self, "err",
                f"[升级] VERIFY失败: size={size}B crc=0x{app_crc:08X} "
                f"n32_sim=0x{n32_equiv_crc:08X} "
                f"error={verify.get('error') or verify.get('status_name') or 'unknown'}{crc_diag} "
                f"{_upgrade_wait_diag(verify, limit=256)}"
            )
            _upgrade_set_write_progress(
                self, state="error", error=verify.get("error"), written=written,
                total=size, crc=f"0x{app_crc:08X}",
            )
            return verify

        _upgrade_txrx_log_append(
            self, "rx",
            f"[升级] ← VERIFY OK size={size}B crc=0x{app_crc:08X} "
            f"{_upgrade_wait_diag(verify, limit=256)}"
        )

        elapsed = max(_sc_time.monotonic() - start_time, 0.001)
        reset_result = None
        reset_elapsed = 0.0
        if reset_after:
            reset_start = _sc_time.monotonic()
            reset_result = range_n32_boot_reset(self, True, 1000)
            reset_elapsed = max(_sc_time.monotonic() - reset_start, 0.0)
            if reset_result and not reset_result.get("success"):
                _runtime.logger.warning(f"[range_n32] reset/app jump failed: {reset_result}")

        result = {
            "success": True,
            "mode": "range-n32-boot",
            "start_addr": f"0x{start:08X}",
            "app_end": f"0x{end:08X}",
            "config_base": f"0x{_RANGE_N32_CONFIG_BASE:08X}",
            "firmware_bytes": size,
            "written": written,
            "total": size,
            "erase_size": erase_size,
            "packets": total_packets,
            "crc32": f"0x{app_crc:08X}",
            "n32_equiv_crc32": f"0x{n32_equiv_crc:08X}",
            "time": round(elapsed, 3),
            "elapsed_s": round(elapsed, 3),
            "speed": round((written / 1024.0) / elapsed, 3),
            "last_ack": last_ack,
            "stream_write": bool(use_stream_write and not used_ack_fallback),
            "write_ack": bool(used_ack_fallback or not use_stream_write),
            "window_ack": bool(write_res.get("window_ack")),
            "ack_window_packets": int(write_res.get("ack_window_packets") or 0),
            "ack_fallback": bool(used_ack_fallback),
            "stream_gap_ms": last_stream_gap_ms,
            "gatt_chunk": applied_gatt_chunk or (getattr(ser, "_gatt_write_chunk", None) if ser is not None else None),
            "raw_recover_idle_ms": raw_recover_idle_i,
            "raw_recover_total_ms": raw_recover_total_i,
            "verify": verify,
            "reset": reset_result,
        }
        _upgrade_set_write_progress(self, state="done", **result)
        return result
    except Exception as e:
        _upgrade_set_write_progress(
            self, state="error", error=str(e), written=0, total=size,
        )
        return {"success": False, "error": str(e), "written": 0, "total": size}
    finally:
        if gatt_chunk_was_set and ser is not None:
            try:
                ser._gatt_write_chunk = old_gatt_chunk
            except Exception:
                pass


def range_n32_boot_stream_benchmark(self, firmware_hex: str,
                                    start_addr: int = _RANGE_N32_APP_BASE,
                                    app_end: int = _RANGE_N32_APP_END,
                                    chunk_size: int = _RANGE_N32_WRITE_CHUNK_CAP,
                                    window_packets: int = 10,
                                    inter_packet_ms: int = 0,
                                    burst_packets: int = 1,
                                    erase: bool = True,
                                    probe_timeout_ms: int = 1200,
                                    erase_timeout_ms: int = 8000,
                                    status_timeout_ms: int = 1600,
                                    verify_timeout_ms: int = 12000):
    """Benchmark true N32 stream write stability.

    This path intentionally does not ACK-repair, retry missing tails, or fall
    back to per-packet ACK. It reports the first window where Boot diagnostics
    show missing bytes/gaps/overflow so raw pacing can be tuned honestly.
    """
    try:
        firmware = bytes.fromhex((firmware_hex or "").replace(" ", "").replace(",", ""))
        start, size, end = _range_n32_validate_window(int(start_addr), len(firmware), int(app_end))
        chunk = int(chunk_size or _RANGE_N32_WRITE_CHUNK_CAP)
    except Exception as e:
        return {"success": False, "error": f"参数错误: {e}", "written": 0}

    guard = _range_n32_require_proxy(
        self, "测距N32流式基准", ("normal_protocol", "raw_upgrade")
    )
    if guard:
        guard["written"] = 0
        return guard
    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接", "written": 0}

    chunk = max(16, min(chunk, _RANGE_N32_WRITE_CHUNK_CAP))
    chunk = max(16, (chunk // 4) * 4)
    try:
        window = max(1, min(int(window_packets or 1), 200))
    except Exception:
        window = 10
    try:
        requested_gap_ms = max(0, min(int(inter_packet_ms or 0), 1000))
    except Exception:
        requested_gap_ms = 0
    try:
        burst = max(1, min(int(burst_packets or 1), 64))
    except Exception:
        burst = 1

    erase_size = ((size + _RANGE_N32_PAGE_SIZE - 1) // _RANGE_N32_PAGE_SIZE) * _RANGE_N32_PAGE_SIZE
    if start + erase_size - 1 > end:
        return {"success": False, "error": f"擦除范围会碰到配置页/越界: 0x{start:08X}+{erase_size}", "written": 0}

    app_crc = binascii.crc32(firmware) & 0xFFFFFFFF
    n32_equiv_crc = _range_n32_boot_crc32_equiv(firmware)
    total_packets = (size + chunk - 1) // chunk
    start_time = _sc_time.monotonic()
    _upgrade_set_write_progress(
        self, state="range_n32_stream_benchmark", mode="range-n32-stream-benchmark",
        written=0, total=size, packets=total_packets, packet_index=0,
        address=f"0x{start:08X}", crc=f"0x{app_crc:08X}",
        chunk_size=chunk, window_packets=window, inter_packet_ms=requested_gap_ms,
        burst_packets=burst,
        txrx_log=[], txrx_log_seq=0,
    )
    _upgrade_txrx_log_append(
        self, "info",
        f"[升级] N32流式基准: chunk={chunk}B burst={burst}包 window={window}包 "
        f"group_gap={requested_gap_ms}ms "
        f"size={size}B crc=0x{app_crc:08X} n32_sim=0x{n32_equiv_crc:08X} "
        "no-repair/no-fallback"
    )

    def _diag_bad(status: dict, expected_written: int) -> str:
        if not status.get("success"):
            return status.get("error") or "status timeout"
        boot_written = int(status.get("boot_written") or 0)
        overflow = int(status.get("rx_overflow_count") or 0)
        rx_err = int(status.get("rx_error_count") or 0)
        gap = int(status.get("write_gap_count") or 0)
        if boot_written != expected_written:
            return f"written不连续 {boot_written}/{expected_written}"
        if overflow:
            return f"rx_overflow={overflow}"
        if rx_err:
            return f"rx_err={rx_err}"
        if gap:
            return f"gap={gap}"
        return ""

    try:
        try:
            serial_manager.reset_input_buffer()
        except Exception:
            pass

        probe = range_n32_boot_probe(self, probe_timeout_ms)
        if not probe.get("success"):
            _upgrade_set_write_progress(self, state="error", error=probe.get("error"), written=0, total=size)
            return {"success": False, "error": probe.get("error") or "N32 Boot握手失败", "probe": probe, "written": 0, "total": size}

        if erase:
            erase_payload = (
                _RANGE_N32_MAGIC +
                start.to_bytes(4, "big") +
                erase_size.to_bytes(4, "big") +
                _RANGE_N32_PAGE_SIZE.to_bytes(2, "big")
            )
            erase_res = _range_n32_send_and_wait(
                self, _RANGE_N32_CMD_ERASE, erase_payload, erase_timeout_ms, "N32 Boot擦除(流式基准)"
            )
            if not erase_res.get("success"):
                _upgrade_set_write_progress(self, state="error", error=erase_res.get("error"), written=0, total=size)
                erase_res.update({"written": 0, "total": size, "erase_size": erase_size})
                return erase_res

        written = 0
        status_checks = []
        last_status = {}
        for index, offset in enumerate(range(0, size, chunk), start=1):
            loop_start = _sc_time.monotonic()
            data = firmware[offset:offset + chunk]
            write_data = data
            if len(write_data) % 4:
                write_data += b"\xFF" * (4 - (len(write_data) % 4))
            addr = start + offset
            write_payload = addr.to_bytes(4, "big") + write_data
            send_res = _range_n32_send_only(self, _RANGE_N32_CMD_WRITE, write_payload, "N32 Boot流式基准写入")
            if not send_res.get("success"):
                send_res.update({"written": written, "total": size, "packet_index": index, "address": f"0x{addr:08X}"})
                _upgrade_set_write_progress(self, state="error", error=send_res.get("error"), written=written, total=size)
                return send_res

            written += len(data)
            elapsed_now = max(_sc_time.monotonic() - start_time, 0.001)
            if index == 1 or (index % 10) == 0 or index == total_packets:
                _upgrade_txrx_log_append(
                    self, "tx",
                    f"[升级] → BENCH WRITE 包{index}/{total_packets} addr=0x{addr:08X} "
                    f"len={len(data)}B (burst={burst}, window={window}, group_gap={requested_gap_ms}ms)"
                )
            _upgrade_set_write_progress(
                self, state="range_n32_stream_benchmark", mode="range-n32-stream-benchmark",
                written=written, total=size, packets=total_packets, packet_index=index,
                offset=written, address=f"0x{addr:08X}",
                speed=round((written / 1024.0) / elapsed_now, 3),
                chunk_size=chunk, window_packets=window, inter_packet_ms=requested_gap_ms,
                burst_packets=burst,
            )
            if requested_gap_ms and (index == total_packets or (index % burst) == 0):
                elapsed_loop = _sc_time.monotonic() - loop_start
                sleep_s = requested_gap_ms / 1000.0 - elapsed_loop
                if sleep_s > 0:
                    _sc_time.sleep(sleep_s)

            if index == total_packets or (index % window) == 0:
                _sc_time.sleep(0.08)
                status = range_n32_boot_status(self, status_timeout_ms)
                last_status = status
                expected = written
                bad = _diag_bad(status, expected)
                status_checks.append({
                    "packet_index": index,
                    "expected_written": expected,
                    "status": status,
                    "ok": not bad,
                    "error": bad,
                })
                _upgrade_txrx_log_append(
                    self, "info" if not bad else "warn",
                    f"[升级] BENCH STATUS 包{index}/{total_packets}: "
                    f"expected={expected} written={status.get('boot_written')} "
                    f"gap={status.get('write_gap_count')} overflow={status.get('rx_overflow_count')} "
                    f"rx_err={status.get('rx_error_count')} {bad}"
                )
                if bad:
                    elapsed = max(_sc_time.monotonic() - start_time, 0.001)
                    result = {
                        "success": False,
                        "error": bad,
                        "mode": "range-n32-stream-benchmark",
                        "chunk_size": chunk,
                        "window_packets": window,
                        "inter_packet_ms": requested_gap_ms,
                        "burst_packets": burst,
                        "firmware_bytes": size,
                        "written": written,
                        "boot_written": status.get("boot_written"),
                        "packet_index": index,
                        "packets": total_packets,
                        "crc32": f"0x{app_crc:08X}",
                        "n32_equiv_crc32": f"0x{n32_equiv_crc:08X}",
                        "time": round(elapsed, 3),
                        "elapsed_s": round(elapsed, 3),
                        "speed": round((written / 1024.0) / elapsed, 3),
                        "last_status": status,
                        "status_checks": status_checks,
                    }
                    _upgrade_set_write_progress(self, state="error", **result)
                    return result

        verify_payload = (
            _RANGE_N32_MAGIC +
            start.to_bytes(4, "big") +
            size.to_bytes(4, "big") +
            app_crc.to_bytes(4, "big")
        )
        _upgrade_txrx_log_append(
            self, "tx",
            f"[升级] → BENCH VERIFY start=0x{start:08X} size={size}B crc=0x{app_crc:08X}"
        )
        verify = _range_n32_send_and_wait(
            self, _RANGE_N32_CMD_VERIFY, verify_payload, verify_timeout_ms, "N32 Boot CRC校验(流式基准)"
        )
        elapsed = max(_sc_time.monotonic() - start_time, 0.001)
        result = {
            "success": bool(verify.get("success")),
            "error": "" if verify.get("success") else (verify.get("error") or verify.get("status_name") or "VERIFY失败"),
            "mode": "range-n32-stream-benchmark",
            "chunk_size": chunk,
            "window_packets": window,
            "inter_packet_ms": requested_gap_ms,
            "burst_packets": burst,
            "firmware_bytes": size,
            "written": written,
            "boot_written": last_status.get("boot_written"),
            "packets": total_packets,
            "crc32": f"0x{app_crc:08X}",
            "n32_equiv_crc32": f"0x{n32_equiv_crc:08X}",
            "time": round(elapsed, 3),
            "elapsed_s": round(elapsed, 3),
            "reset_time": round(reset_elapsed, 3),
            "speed": round((written / 1024.0) / elapsed, 3),
            "verify": verify,
            "last_status": last_status,
            "status_checks": status_checks,
        }
        _upgrade_txrx_log_append(
            self, "rx" if result["success"] else "err",
            f"[升级] BENCH VERIFY {'OK' if result['success'] else 'FAIL'} "
            f"speed={result['speed']}KB/s expected={verify.get('expected_crc32')} actual={verify.get('actual_crc32')}"
        )
        _upgrade_set_write_progress(self, state="done" if result["success"] else "error", **result)
        return result
    except Exception as e:
        _upgrade_set_write_progress(self, state="error", error=str(e), written=0, total=size)
        return {"success": False, "error": str(e), "written": 0, "total": size}


_QINGMIAO_ROOT = Path(r"E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507")
_RANGE_N32_APP_HEX = _QINGMIAO_ROOT / "MCU_Slave" / "Keil_project" / "output" / "SP56622-mMod-N32G430_v01p2.hex"

def _read_intel_hex_contiguous(path: Path) -> tuple[bytes, int, int]:
    data: dict[int, int] = {}
    upper = 0
    min_addr = None
    max_addr = None
    for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if not line.startswith(":"):
            raise ValueError(f"不是Intel HEX行: {line[:32]}")
        b = bytes.fromhex(line[1:])
        if len(b) < 5:
            raise ValueError("HEX行过短")
        count = b[0]
        addr16 = (b[1] << 8) | b[2]
        rectype = b[3]
        payload = b[4:4 + count]
        checksum = sum(b) & 0xFF
        if checksum != 0:
            raise ValueError(f"HEX校验失败: {line[:32]}")
        if rectype == 0x00:
            base = upper + addr16
            for i, val in enumerate(payload):
                addr = base + i
                data[addr] = val
                min_addr = addr if min_addr is None else min(min_addr, addr)
                max_addr = addr if max_addr is None else max(max_addr, addr)
        elif rectype == 0x01:
            break
        elif rectype == 0x04:
            if len(payload) != 2:
                raise ValueError("HEX扩展线性地址长度错误")
            upper = ((payload[0] << 8) | payload[1]) << 16
        elif rectype == 0x02:
            if len(payload) != 2:
                raise ValueError("HEX扩展段地址长度错误")
            upper = ((payload[0] << 8) | payload[1]) << 4
    if min_addr is None or max_addr is None:
        raise ValueError("HEX无数据")
    out = bytearray()
    for addr in range(min_addr, max_addr + 1):
        out.append(data.get(addr, 0xFF))
    return bytes(out), int(min_addr), int(max_addr)


def range_n32_boot_stream_benchmark_file(self, firmware_path: str,
                                         start_addr: int = _RANGE_N32_APP_BASE,
                                         app_end: int = _RANGE_N32_APP_END,
                                         chunk_size: int = _RANGE_N32_WRITE_CHUNK_CAP,
                                         window_packets: int = 10,
                                         inter_packet_ms: int = 0,
                                         burst_packets: int = 1,
                                         erase: bool = True,
                                         probe_timeout_ms: int = 1200,
                                         erase_timeout_ms: int = 8000,
                                         status_timeout_ms: int = 1600,
                                         verify_timeout_ms: int = 12000):
    try:
        path = Path(firmware_path or _RANGE_N32_APP_HEX)
        firmware, hex_start, hex_end = _read_intel_hex_contiguous(path)
    except Exception as e:
        return {"success": False, "error": f"读取HEX失败: {e}", "path": str(firmware_path or "")}
    res = range_n32_boot_stream_benchmark(
        self, firmware.hex(), start_addr, app_end, chunk_size, window_packets,
        inter_packet_ms, burst_packets, erase, probe_timeout_ms, erase_timeout_ms,
        status_timeout_ms, verify_timeout_ms,
    )
    if isinstance(res, dict):
        res["firmware_path"] = str(path)
        res["hex_start"] = f"0x{hex_start:08X}"
        res["hex_end"] = f"0x{hex_end:08X}"
        res["hex_size"] = len(firmware)
    return res


def range_n32_ble_ota_closure(self, firmware_path: str = "", ble_addr: str = "FE:DB:8F:F4:78:EC",
                              stream_write: bool = False, inter_packet_ms: int = 3,
                              firmware_hex: str = "", chunk_size: int = _RANGE_N32_WRITE_CHUNK_CAP,
                              raw_idle_ms: int = 2000,
                              proxy_idle_ms: int = 60000,
                              proxy_total_ms: int = 300000,
                              ble_gatt_chunk: int | None = 240):
    steps = []
    _upgrade_set_write_progress(self, state="range_n32_ble_ota_closure", mode="closure", txrx_log=[], txrx_log_seq=0)

    connect = _debug_connect_ble(self, ble_addr or None, None, quick=True)
    steps.append({"step": "connect_ble", "result": connect})
    if not connect.get("success"):
        return {"success": False, "steps": steps, "error": connect.get("error") or "BLE连接失败"}

    fw_path = Path(firmware_path or _RANGE_N32_APP_HEX)
    try:
        if firmware_hex:
            firmware = bytes.fromhex(str(firmware_hex).replace(" ", "").replace(",", ""))
            app_start = _RANGE_N32_APP_BASE
            app_end = _RANGE_N32_APP_END
        elif fw_path.exists() and fw_path.suffix.lower() == ".hex":
            firmware, app_start, app_end = _read_intel_hex_contiguous(fw_path)
        elif fw_path.exists():
            firmware = fw_path.read_bytes()
            app_start = _RANGE_N32_APP_BASE
            app_end = _RANGE_N32_APP_END
        else:
            return {"success": False, "steps": steps, "error": f"测距APP固件不存在: {fw_path}"}
    except Exception as e:
        return {"success": False, "steps": steps, "error": f"读取固件失败: {e}"}

    fw_crc = binascii.crc32(firmware) & 0xFFFFFFFF
    _upgrade_txrx_log_append(
        self, "info",
        f"[闭环] 测距APP固件: {fw_path if not firmware_hex else '<ui-payload>'} "
        f"start=0x{app_start:08X} size={len(firmware)} crc=0x{fw_crc:08X}"
    )
    try:
        chunk_i = max(16, min(int(chunk_size or _RANGE_N32_WRITE_CHUNK_CAP), _RANGE_N32_WRITE_CHUNK_CAP))
        chunk_i = max(16, (chunk_i // 4) * 4)
    except Exception:
        chunk_i = _RANGE_N32_WRITE_CHUNK_CAP
    try:
        raw_idle_i = max(2000, min(int(raw_idle_ms or 2000), 30000))
    except Exception:
        raw_idle_i = 2000
    try:
        proxy_idle_i = max(1000, min(int(proxy_idle_ms or 60000), 300000))
    except Exception:
        proxy_idle_i = 60000
    try:
        proxy_total_i = max(proxy_idle_i + 1000, min(int(proxy_total_ms or 300000), 900000))
    except Exception:
        proxy_total_i = 300000

    normal_proxy = None
    raw_proxy = None
    try:
        normal_proxy = upgrade_proxy_start(self, "range", 115200, proxy_idle_i, proxy_total_i, None, True, 3000, False)
        steps.append({"step": "proxy_start_probe", "result": normal_proxy})
        if not normal_proxy.get("success"):
            return {"success": False, "steps": steps, "error": normal_proxy.get("error") or "代理启动失败"}
        probe = range_n32_boot_probe(self, 900)
        steps.append({"step": "boot_probe", "result": probe})
        if not probe.get("success"):
            enter = range_n32_enter_boot(self, 300)
            steps.append({"step": "enter_boot", "result": enter})
            _sc_time.sleep(1.2)
            probe = range_n32_boot_probe(self, 1200)
            steps.append({"step": "boot_probe_after_enter", "result": probe})
            if not probe.get("success"):
                return {"success": False, "steps": steps, "error": probe.get("error") or "N32 Boot探测失败"}
            stop_after_enter = upgrade_proxy_stop(self, "range", 115200, proxy_idle_i, proxy_total_i, None, 2000)
            steps.append({"step": "proxy_stop_after_enter", "result": stop_after_enter})
            normal_proxy = None
            _sc_time.sleep(0.12)
            normal_proxy = upgrade_proxy_start(self, "range", 115200, proxy_idle_i, proxy_total_i, None, True, 3000, False)
            steps.append({"step": "proxy_restart_boot_confirm", "result": normal_proxy})
            if not normal_proxy.get("success"):
                return {"success": False, "steps": steps, "error": normal_proxy.get("error") or "Boot确认代理重启失败"}
            _sc_time.sleep(0.12)
            probe = range_n32_boot_probe(self, 1200)
            steps.append({"step": "boot_probe_after_restart", "result": probe})
            if not probe.get("success"):
                return {"success": False, "steps": steps, "error": probe.get("error") or "N32 Boot重启代理后探测失败"}
        use_raw_fast_path = bool(stream_write)
        if use_raw_fast_path:
            stop = upgrade_proxy_stop(self, "range", 115200, proxy_idle_i, proxy_total_i, None, 2000)
            steps.append({"step": "proxy_stop_probe", "result": stop})
            normal_proxy = None

            raw_proxy = upgrade_proxy_start(self, "range", 115200, raw_idle_i, proxy_total_i, None, True, 3000, True)
            steps.append({"step": "proxy_start_raw", "result": raw_proxy})
            if not raw_proxy.get("success"):
                return {"success": False, "steps": steps, "error": raw_proxy.get("error") or "RAW代理启动失败"}
        else:
            _upgrade_txrx_log_append(
                self, "info",
                "[闭环] 使用普通测距代理 + ACK稳定写；保持当前代理直接升级"
            )

        ota = range_n32_boot_flash(
            self,
            firmware.hex(),
            app_start,
            _RANGE_N32_APP_END,
            chunk_i,
            True,
            1200,
            9000,
            8000,
            9000,
            False,
            use_raw_fast_path,
            True,
            1,
            int(inter_packet_ms if inter_packet_ms is not None else 3),
            raw_idle_i,
            use_raw_fast_path,
            ble_gatt_chunk,
            proxy_total_i,
        )
        steps.append({"step": "range_n32_boot_flash", "result": ota})
        success = bool(ota.get("success"))
        return {
            "success": success,
            "steps": steps,
            "firmware": str(fw_path) if not firmware_hex else "<ui-payload>",
            "size": len(firmware),
            "crc32": f"0x{fw_crc:08X}",
            "result": ota,
            "error": "" if success else ota.get("error", "测距OTA失败"),
        }
    finally:
        # RAW mode cannot accept GLPX STOP; let W515 idle timeout restore NORMAL.
        if raw_proxy and raw_proxy.get("success"):
            wait_s = (raw_idle_i + 800) / 1000.0
            _upgrade_txrx_log_append(self, "info", f"[闭环] RAW代理结束：停止BLE输入等待{wait_s:.1f}s自动恢复NORMAL")
            _sc_time.sleep(wait_s)
            try:
                upgrade_proxy_clear_local(
                    self,
                    reason="raw_upgrade_idle_elapsed",
                    device_state_confirmed=True,
                )
            except Exception:
                pass
        elif normal_proxy and normal_proxy.get("success"):
            try:
                upgrade_proxy_stop(self, "range", 115200, proxy_idle_i, proxy_total_i, None, 1000)
            except Exception:
                pass


def _upgrade_set_write_progress(self, **updates):
    current = dict(getattr(self, "_upgrade_write_progress", {}) or {})
    current.update(updates)
    current["updated_at"] = round(_sc_time.time(), 3)
    self._upgrade_write_progress = current
    return current


def _upgrade_txrx_log_append(self, log_type: str, msg: str):
    current = dict(getattr(self, "_upgrade_write_progress", {}) or {})
    log_list = current.get("txrx_log") or []
    seq = current.get("txrx_log_seq", 0) + 1
    entry = {
        "seq": seq,
        "t": round(_sc_time.time() * 1000),
        "type": log_type,
        "msg": str(msg),
    }
    log_list.append(entry)
    if len(log_list) > 800:
        log_list = log_list[-800:]
    current["txrx_log"] = log_list
    current["txrx_log_seq"] = seq
    current["updated_at"] = round(_sc_time.time(), 3)
    self._upgrade_write_progress = current
    return entry


def _upgrade_write_progress(self):
    progress = dict(getattr(self, "_upgrade_write_progress", {}) or {})
    if not progress:
        progress = {"success": True, "state": "idle", "written": 0, "total": 0}
    else:
        progress.setdefault("success", True)
    return progress


def _upgrade_parse_status_frame(frame: bytes) -> dict:
    if len(frame) < 12 or frame[0] != 0xAA:
        raise ValueError("status frame too short")
    payload_len = (frame[2] << 8) | frame[3]
    payload = frame[4:4 + payload_len]
    if len(payload) < 5:
        raise ValueError("status payload too short")
    state = int(payload[0])
    written = (
        (int(payload[1]) << 24) |
        (int(payload[2]) << 16) |
        (int(payload[3]) << 8) |
        int(payload[4])
    ) & 0xFFFFFFFF
    out = {"state_code": state, "written_size": written, "payload_len": len(payload)}
    if len(payload) >= 9:
        out["ore_count"] = int.from_bytes(payload[5:9], "big")
    if len(payload) >= 49:
        out["verify_diag"] = {
            "result": int(payload[9]),
            "count": int.from_bytes(payload[13:17], "big"),
            "addr": int.from_bytes(payload[17:21], "big"),
            "size": int.from_bytes(payload[21:25], "big"),
            "expected_crc": int.from_bytes(payload[25:29], "big"),
            "calculated_crc": int.from_bytes(payload[29:33], "big"),
            "meta_magic": int.from_bytes(payload[33:37], "big"),
            "meta_size": int.from_bytes(payload[37:41], "big"),
            "meta_crc": int.from_bytes(payload[41:45], "big"),
            "elapsed_ms": int.from_bytes(payload[45:49], "big"),
        }
    return out


def _upgrade_get_status_quick(timeout_ms: int = 1200) -> dict:
    tx = bytes.fromhex(_build_upgrade_packet(0x09, b""))
    res = _upgrade_send_and_wait_once(tx, 0x09, timeout_ms)
    if not res.get("success"):
        return res
    try:
        frame = bytes.fromhex(str(res.get("data") or ""))
        parsed = _upgrade_parse_status_frame(frame)
    except Exception as e:
        out = dict(res)
        out.update({"success": False, "error": f"状态帧解析失败: {e}"})
        return out
    out = dict(res)
    out.update(parsed)
    return out


def _patched_upgrade_send_fast(self, hex_str: str):
    """Send one Boot SDK frame without waiting for a Boot response."""
    from core.serial_manager import serial_manager

    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接"}
    try:
        tx = bytes.fromhex((hex_str or "").replace(" ", "").replace(",", ""))
    except Exception as e:
        return {"success": False, "error": f"hex解析失败: {e}"}
    if len(tx) < 7 or tx[0] != 0xAA:
        return {"success": False, "error": "升级帧格式错误", "tx": _upgrade_hex(tx)}
    try:
        if not serial_manager.write(tx):
            return {"success": False, "error": "发送失败", "tx": _upgrade_hex(tx)}
        return {"success": True, "bytes": len(tx), "tx": _upgrade_hex(tx)}
    except Exception as e:
        return {"success": False, "error": str(e), "tx": _upgrade_hex(tx)}


def _upgrade_payload_from_frame_hex(hex_str: str) -> bytes:
    try:
        frame = bytes.fromhex((hex_str or "").replace(" ", ""))
    except Exception:
        return b""
    if len(frame) < 7 or frame[0] != 0xAA:
        return b""
    data_len = (frame[2] << 8) | frame[3]
    if len(frame) < 4 + data_len + 3:
        return b""
    return frame[4:4 + data_len]


def _upgrade_write_chunk_cap() -> int:
    """Boot 协议数据区最多 1032B; 写命令扣4B地址后固件块按8B对齐."""
    from core.serial_manager import serial_manager

    flash_align = 8
    boot_max = 1024
    cap = boot_max
    try:
        ser = getattr(serial_manager, "_serial", None)
        if ser is not None and ser.__class__.__name__ == "BleSerial":
            cap = boot_max
    except Exception:
        pass
    cap = (cap // flash_align) * flash_align
    return max(flash_align, cap)


def _patched_upgrade_write_batch(self, firmware_hex: str, start_addr: int, chunk_size: int = 256):
    """Stream W515 Boot write frames; final VERIFY is the authority.

    New W515 Boot and N32 Boot both keep the frame CRC16 for sync, but do not
    ACK successful WRITE packets.  This method intentionally mirrors the fast
    path so old frontend calls cannot block waiting for write ACKs.
    """
    from core.serial_manager import serial_manager

    try:
        firmware = bytes.fromhex((firmware_hex or "").replace(" ", "").replace(",", ""))
        addr = int(start_addr)
        chunk = int(chunk_size or 256)
    except Exception as e:
        return {"success": False, "error": f"参数错误: {e}", "written": 0}

    if not firmware:
        return {"success": False, "error": "固件为空", "written": 0}
    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接", "written": 0}
    if chunk <= 0:
        chunk = 256
    chunk_cap = _upgrade_write_chunk_cap()
    if chunk > chunk_cap:
        chunk = chunk_cap
    if _upgrade_is_ble_channel() and chunk > 208:
        chunk = 208

    written = 0
    total = len(firmware)
    start_time = _sc_time.monotonic()
    packets = (total + chunk - 1) // chunk
    _upgrade_set_write_progress(
        self, state="writing", mode="stream-final-crc", written=0, total=total,
        chunk=chunk, packets=packets, packet_index=0, speed=0.0,
        txrx_log=[], txrx_log_seq=0,
    )
    for offset in range(0, total, chunk):
        data = firmware[offset:offset + chunk]
        packet_index = (offset // chunk) + 1
        payload = (addr + offset).to_bytes(4, "big") + data
        tx = bytes.fromhex(_build_upgrade_packet(0x05, payload))
        if packet_index == 1 or (packet_index % 10) == 0 or packet_index == packets:
            _upgrade_txrx_log_append(
                self, "tx",
                f"[升级] → WRITE 包{packet_index}/{packets} addr=0x{addr + offset:08X} len={len(data)}B (流式模式)"
            )
        try:
            write_ok = serial_manager.write(tx)
        except Exception as e:
            write_ok = False
            err = str(e)
        else:
            err = "发送失败"
        if not write_ok:
            _upgrade_set_write_progress(
                self, state="error", error=err,
                written=written, total=total, offset=offset,
                address=f"0x{addr + offset:08X}",
            )
            return {
                "success": False,
                "error": err,
                "written": written,
                "offset": offset,
                "address": f"0x{addr + offset:08X}",
            }
        written += len(data)
        elapsed_now = max(_sc_time.monotonic() - start_time, 0.001)
        _upgrade_set_write_progress(
            self, state="writing", mode="stream-final-crc", written=written, total=total,
            chunk=chunk, packets=packets, packet_index=(offset // chunk) + 1,
            offset=offset + len(data),
            address=f"0x{addr + offset:08X}",
            speed=round((written / 1024.0) / elapsed_now, 3),
        )

    elapsed = _sc_time.monotonic() - start_time
    elapsed = max(elapsed, 0.001)
    result = {
        "success": True,
        "written": written,
        "total": total,
        "chunk": chunk,
        "packets": packets,
        "time": round(elapsed, 3),
        "elapsed_s": round(elapsed, 3),
        "speed": round((written / 1024.0) / elapsed, 3),
        "stream_write": True,
        "write_ack": False,
    }
    _upgrade_txrx_log_append(
        self, "info",
        f"[升级] ✓ 全部写入完成 {packets}包 / {total}B / {round(elapsed, 2)}s / {round((written / 1024.0) / elapsed, 2)}KB/s"
    )
    _upgrade_set_write_progress(self, state="done", mode="stream-final-crc", **result)
    return result


def _patched_upgrade_write_batch_fast(self, firmware_hex: str, start_addr: int,
                                      chunk_size: int = 256, inter_packet_ms: int = 2,
                                      status_window_packets: int | None = None,
                                      ble_gatt_chunk: int | None = None,
                                      *_, **__):
    """Write firmware frames with a small status window.

    Successful WRITE packets still do not require a per-packet ACK, but BLE OTA
    must prove that Boot is alive and has advanced ``written_size`` before the
    host keeps streaming too far ahead.  Otherwise a lost/desynced frame only
    shows up later as a VERIFY timeout, which is too late to diagnose.
    """
    from core.serial_manager import serial_manager

    try:
        firmware = bytes.fromhex((firmware_hex or "").replace(" ", "").replace(",", ""))
        addr = int(start_addr)
        chunk = int(chunk_size or 256)
        delay_ms = int(inter_packet_ms if inter_packet_ms is not None else 2)
        requested_window = None if status_window_packets is None else int(status_window_packets)
        requested_gatt_chunk = None if ble_gatt_chunk is None else int(ble_gatt_chunk)
    except Exception as e:
        return {"success": False, "error": f"参数错误: {e}", "written": 0}

    if not serial_manager.is_connected():
        return {"success": False, "error": "未连接", "written": 0}
    if not firmware:
        return {"success": False, "error": "固件为空", "written": 0}
    if chunk <= 0:
        chunk = 256
    chunk_cap = _upgrade_write_chunk_cap()
    if chunk > chunk_cap:
        chunk = chunk_cap
    chunk = max(8, (chunk // 4) * 4)
    delay_ms = max(0, min(delay_ms, 80))
    ser = getattr(serial_manager, "_serial", None)
    transport = str(getattr(serial_manager, "_transport", "") or "")
    is_ble_transport = bool(transport == "ble" or (ser is not None and ser.__class__.__name__ == "BleSerial"))
    old_gatt_chunk = None
    applied_gatt_chunk = None
    old_write_response = None
    if is_ble_transport and ser is not None and requested_gatt_chunk:
        old_gatt_chunk = getattr(ser, "_gatt_write_chunk", None)
        try:
            applied_gatt_chunk = max(20, min(int(requested_gatt_chunk), 244))
            ser._gatt_write_chunk = applied_gatt_chunk
        except Exception:
            pass
    if is_ble_transport and ser is not None and hasattr(ser, "_write_response"):
        old_write_response = getattr(ser, "_write_response", None)
        try:
            ser._write_response = True
        except Exception:
            pass
    try:
        baudrate = int(getattr(serial_manager, "_baudrate", 460800) or 460800)
    except Exception:
        baudrate = 460800
    pacing_baudrate = _ble_write_pacing_baudrate() if is_ble_transport else baudrate

    written = 0
    total = len(firmware)
    packets = (total + chunk - 1) // chunk
    start_time = _sc_time.monotonic()
    if is_ble_transport:
        default_window = 6
        if requested_window is None:
            status_window_packets = default_window
        else:
            requested_window = int(requested_window)
            status_window_packets = 0 if requested_window <= 0 else max(1, min(requested_window, 16))
    else:
        status_window_packets = 0 if requested_window is None else max(0, int(requested_window))

    progress_mode = (
        "fast-write-ack" if is_ble_transport and status_window_packets == 1
        else ("fast-window-status" if status_window_packets else "fast-final-crc")
    )
    _upgrade_set_write_progress(
        self, state="writing", mode=progress_mode, written=0, total=total,
        chunk=chunk, packets=packets, packet_index=0, speed=0.0,
        status_window_packets=status_window_packets,
        gatt_chunk=applied_gatt_chunk or (getattr(ser, "_gatt_write_chunk", None) if ser is not None else None),
        txrx_log=[], txrx_log_seq=0,
    )
    last_effective_delay_ms = delay_ms
    last_status_written = 0
    last_status = None
    status_checks = 0
    _ble_trace_installed = False
    ser = getattr(serial_manager, "_serial", None)
    boot_trace_probe = os.environ.get("GL_UPGRADE_BOOT_TRACE_PROBE", "1") not in {"0", "false", "False"}

    def _ble_trace_cb(direction, data, info):
        try:
            hex_preview = bytes(data[:64]).hex(" ").upper()
            if len(data) > 64:
                hex_preview += " ..."
            if direction == "tx":
                off = info.get("offset", 0)
                tot = info.get("total", 0)
                cs = info.get("chunk_size", len(data))
                msg = (
                    f"[升级] → GATT-TX 片 [{off}:{off+len(data)}] "
                    f"{len(data)}B / 共{tot}B 片大小{cs}B | {hex_preview}"
                )
                _upgrade_txrx_log_append(self, "tx", msg)
            elif direction == "rx":
                msg = f"[升级] ← GATT-RX 片 {len(data)}B (notify#{info.get('notify_count', '?')}) | {hex_preview}"
                _upgrade_txrx_log_append(self, "rx", msg)
            elif direction == "line":
                _upgrade_txrx_log_append(self, "info", f"[升级] {info.get('tag', 'GATT')} {hex_preview}")
        except Exception:
            pass

    try:
        if is_ble_transport and ser is not None and hasattr(ser, "set_trace_callback"):
            try:
                ser.set_trace_callback(_ble_trace_cb)
                _ble_trace_installed = True
                _upgrade_txrx_log_append(
                    self, "info", "[升级] BLE GATT分片追踪已开启"
                )
            except Exception:
                pass
        try:
            serial_manager.reset_input_buffer()
        except Exception:
            ser = getattr(serial_manager, "_serial", None)
            if ser is not None:
                try:
                    ser.reset_input_buffer()
                except Exception:
                    pass

        offset = 0
        while offset < total:
            data = firmware[offset:offset + chunk]
            effective_delay_ms = delay_ms
            if is_ble_transport:
                estimated_len = len(data) + 12
                wire_ms = int((estimated_len * 10 * 1000) / max(pacing_baudrate, 1)) + 3
                flash_ms = int((len(data) * 18) / 1024) + 6
                if status_window_packets and status_window_packets > 1:
                    effective_delay_ms = delay_ms
                else:
                    effective_delay_ms = max(delay_ms, min(wire_ms + flash_ms, 80))
            last_effective_delay_ms = effective_delay_ms
            packet_index = (offset // chunk) + 1
            use_write_ack = bool(is_ble_transport and status_window_packets == 1)
            write_payload = (
                b"\x01" + (addr + offset).to_bytes(4, "big") + data
                if use_write_ack else
                (addr + offset).to_bytes(4, "big") + data
            )
            tx = bytes.fromhex(_build_upgrade_packet(0x05, write_payload))
            if use_write_ack:
                if boot_trace_probe:
                    _upgrade_txrx_log_append(
                        self, "info",
                        f"[升级] 协议包: cmd=0x{0x05:02X} addr=0x{addr + offset:08X} len={len(data)}B ack=1"
                    )
                _upgrade_txrx_log_append(
                    self, "tx",
                    f"[升级] → WRITE 包{packet_index}/{packets} addr=0x{addr + offset:08X} len={len(data)}B ({len(tx)}B帧)"
                )
                ack = _upgrade_send_and_wait_once(tx, 0x05, 5000)
                status_checks += 1
                last_status = ack
                if ack.get("success"):
                    _upgrade_txrx_log_append(
                        self, "rx",
                        f"[升级] ← WRITE ACK 包{packet_index} OK err=0x{int(ack.get('data', '')[0:2] or '0', 16):02X}"
                    )
                else:
                    _upgrade_txrx_log_append(
                        self, "err",
                        f"[升级] ✗ WRITE ACK超时 包{packet_index}/{packets} addr=0x{addr + offset:08X} err={ack.get('error')}"
                    )
                if not ack.get("success"):
                    # BLE module (E104-BT5005A) stops forwarding GATT data
                    # after ~13 transparent transmission cycles. Strategy:
                    # 1) Short wait + retry handshake (keep BLE alive)
                    # 2) If that fails, full disconnect/reconnect
                    retry_ok = False
                    for retry_i in range(1, 6):
                        _runtime.logger.warning(
                            "BLE OTA: pkt %d ACK failed (try %d/5): %s",
                            packet_index, retry_i, ack.get("error"))
                        _upgrade_txrx_log_append(
                            self, "warn",
                            f"[升级] ⚠ 重试 {retry_i}/5 包{packet_index} 前次失败: {ack.get('error')}"
                        )
                        if retry_i <= 2:
                            # Short wait, keep BLE connection alive
                            _sc_time.sleep(5.0)
                            ser = getattr(serial_manager, "_serial", None)
                            if ser is not None:
                                _upgrade_reset_rx_buffers(ser)
                            hs_tx = bytes.fromhex(
                                _build_upgrade_packet(0x01, b"\x12\x34\x56\x78"))
                            _upgrade_txrx_log_append(
                                self, "tx", f"[升级] → HANDSHAKE 探活 (重试{retry_i})"
                            )
                            hs_ack = _upgrade_send_and_wait_once(hs_tx, 0x01, 8000)
                            if not hs_ack.get("success"):
                                _runtime.logger.warning(
                                    "BLE OTA: wait-only handshake failed try %d: %s",
                                    retry_i, hs_ack.get("error"))
                                _upgrade_txrx_log_append(
                                    self, "err",
                                    f"[升级] ✗ HANDSHAKE探活失败 (重试{retry_i}): {hs_ack.get('error')}"
                                )
                                continue
                            _runtime.logger.info(
                                "BLE OTA: wait-only handshake OK try %d", retry_i)
                            _upgrade_txrx_log_append(
                                self, "rx", f"[升级] ← HANDSHAKE探活OK (重试{retry_i})"
                            )
                        else:
                            # Full reconnect
                            _upgrade_txrx_log_append(
                                self, "warn", f"[升级] 🔄 BLE重连中 (重试{retry_i})..."
                            )
                            _sc_time.sleep(3.0)
                            refresh = _upgrade_refresh_ble_connection(
                                self, f"retry {retry_i} at pkt {packet_index}")
                            if not refresh.get("success"):
                                _runtime.logger.warning(
                                    "BLE OTA: reconnect failed try %d: %s",
                                    retry_i, refresh.get("error"))
                                _upgrade_txrx_log_append(
                                    self, "err",
                                    f"[升级] ✗ BLE重连失败 (重试{retry_i}): {refresh.get('error')}"
                                )
                                continue
                            _sc_time.sleep(2.0)
                            ser = getattr(serial_manager, "_serial", None)
                            if ser is not None:
                                _upgrade_reset_rx_buffers(ser)
                            hs_tx = bytes.fromhex(
                                _build_upgrade_packet(0x01, b"\x12\x34\x56\x78"))
                            _upgrade_txrx_log_append(
                                self, "tx", f"[升级] → HANDSHAKE 重连后验证 (重试{retry_i})"
                            )
                            hs_ack = _upgrade_send_and_wait_once(hs_tx, 0x01, 8000)
                            if not hs_ack.get("success"):
                                _runtime.logger.warning(
                                    "BLE OTA: re-handshake failed try %d: %s",
                                    retry_i, hs_ack.get("error"))
                                _upgrade_txrx_log_append(
                                    self, "err",
                                    f"[升级] ✗ 重连后握手失败 (重试{retry_i}): {hs_ack.get('error')}"
                                )
                                continue
                            _runtime.logger.info(
                                "BLE OTA: re-handshake OK try %d", retry_i)
                            _upgrade_txrx_log_append(
                                self, "rx", f"[升级] ← 重连后握手OK (重试{retry_i})"
                            )
                        # Retry the same packet
                        _upgrade_txrx_log_append(
                            self, "tx",
                            f"[升级] → WRITE 重试{retry_i} 包{packet_index} addr=0x{addr + offset:08X} len={len(data)}B"
                        )
                        ack = _upgrade_send_and_wait_once(tx, 0x05, 8000)
                        status_checks += 1
                        last_status = ack
                        if ack.get("success"):
                            retry_ok = True
                            _runtime.logger.info(
                                "BLE OTA: pkt %d retry %d succeeded",
                                packet_index, retry_i)
                            _upgrade_txrx_log_append(
                                self, "rx",
                                f"[升级] ← WRITE ACK OK 重试{retry_i} 包{packet_index}"
                            )
                            break
                        else:
                            _upgrade_txrx_log_append(
                                self, "err",
                                f"[升级] ✗ WRITE重试{retry_i}仍失败 包{packet_index}: {ack.get('error')}"
                            )
                    if not retry_ok:
                        ack_diag = _upgrade_wait_diag(ack, limit=512)
                        error = (
                            f"写入ACK无响应: packet={packet_index}/{packets} "
                            f"host={written}/{total} addr=0x{addr + offset:08X} "
                            f"len={len(data)} err={ack.get('error')}"
                            + (f" | {ack_diag}" if ack_diag else "")
                        )
                        _upgrade_set_write_progress(
                            self, state="error", error=error, written=written,
                            total=total, packet_index=packet_index,
                            address=f"0x{addr + offset:08X}", status=ack,
                            tx=_upgrade_hex_brief(tx, 512),
                            raw=_upgrade_hex_brief(ack.get("raw"), 512),
                            rx=_upgrade_hex_brief(ack.get("rx"), 512),
                            transport=_upgrade_transport_name(),
                        )
                        return {
                            "success": False,
                            "error": error,
                            "written": written,
                            "total": total,
                            "packet_index": packet_index,
                            "packets": packets,
                            "offset": offset,
                            "address": f"0x{addr + offset:08X}",
                            "tx": _upgrade_hex(tx),
                            "raw": ack.get("raw", ""),
                            "rx": ack.get("rx", ""),
                            "n32_raw": ack.get("n32_raw", ""),
                            "transport": _upgrade_transport_name(),
                            "status": ack,
                        }
                last_status_written = offset + len(data)
            else:
                if packet_index == 1 or (packet_index % 10) == 0 or packet_index == packets:
                    _upgrade_txrx_log_append(
                        self, "tx",
                        f"[升级] → WRITE 包{packet_index}/{packets} addr=0x{addr + offset:08X} len={len(data)}B (流式/窗口模式)"
                    )
                if not serial_manager.write(tx):
                    error = "发送失败"
                    _upgrade_set_write_progress(
                        self, state="error", error=error, written=written,
                        total=total, offset=offset, address=f"0x{addr + offset:08X}",
                    )
                    return {
                        "success": False,
                        "error": error,
                        "written": written,
                        "offset": offset,
                        "address": f"0x{addr + offset:08X}",
                    }
            written = max(written, offset + len(data))
            elapsed_now = max(_sc_time.monotonic() - start_time, 0.001)
            _upgrade_set_write_progress(
                self, state="writing", mode=progress_mode, written=written,
                total=total, chunk=chunk, packets=packets,
                packet_index=packet_index, offset=offset + len(data),
                address=f"0x{addr + offset:08X}",
                speed=round((written / 1024.0) / elapsed_now, 3),
                delay_ms=effective_delay_ms,
                status_window_packets=status_window_packets,
                gatt_chunk=applied_gatt_chunk or (getattr(ser, "_gatt_write_chunk", None) if ser is not None else None),
                boot_written=last_status_written,
            )
            if effective_delay_ms:
                _sc_time.sleep(effective_delay_ms / 1000.0)

            need_status = bool(
                is_ble_transport and
                status_window_packets and
                not use_write_ack and
                (packet_index == packets or (packet_index % status_window_packets) == 0)
            )
            if need_status:
                status = {}
                target_written = offset + len(data)
                _upgrade_txrx_log_append(
                    self, "tx",
                    f"[升级] → GET_STATUS 窗口校验 包{packet_index} 期望written={target_written}"
                )
                for status_attempt in range(1, 5):
                    status = _upgrade_get_status_quick(1800)
                    status_checks += 1
                    last_status = status
                    if not status.get("success"):
                        break
                    last_status_written = int(status.get("written_size", 0) or 0)
                    if last_status_written >= target_written:
                        _upgrade_txrx_log_append(
                            self, "rx",
                            f"[升级] ← STATUS OK 包{packet_index} boot_written={last_status_written} (尝试{status_attempt})"
                        )
                        break
                    # BLE GATT -> UART bridge and flash programming can lag one
                    # packet behind the host. Give it a short catch-up window
                    # before deciding to resume from Boot's written counter.
                    _sc_time.sleep(min(0.35, 0.06 * status_attempt))
                if not status.get("success"):
                    _upgrade_txrx_log_append(
                        self, "err",
                        f"[升级] ✗ STATUS无响应 包{packet_index} err={status.get('error')}"
                    )
                    status_diag = _upgrade_wait_diag(status, limit=512)
                    error = (
                        f"写入窗口状态无响应: packet={packet_index}/{packets} "
                        f"host={written}/{total} addr=0x{addr + offset:08X} "
                        f"len={len(data)} err={status.get('error')}"
                        + (f" | {status_diag}" if status_diag else "")
                    )
                    _upgrade_set_write_progress(
                        self, state="error",
                        error=error,
                        written=written, total=total, packet_index=packet_index,
                        address=f"0x{addr + offset:08X}",
                        tx=_upgrade_hex_brief(tx, 512),
                        raw=_upgrade_hex_brief(status.get("raw"), 512),
                        rx=_upgrade_hex_brief(status.get("rx"), 512),
                        transport=_upgrade_transport_name(),
                        status=status,
                    )
                    return {
                        "success": False,
                        "error": error,
                        "written": written,
                        "total": total,
                        "packet_index": packet_index,
                        "packets": packets,
                        "offset": offset,
                        "address": f"0x{addr + offset:08X}",
                        "tx": _upgrade_hex(tx),
                        "raw": status.get("raw", ""),
                        "rx": status.get("rx", ""),
                        "transport": _upgrade_transport_name(),
                        "status": status,
                    }
                last_status_written = int(status.get("written_size", 0) or 0)
                if last_status_written < target_written:
                    if 0 <= last_status_written < total and (last_status_written % chunk) == 0:
                        offset = last_status_written
                        written = last_status_written
                        _upgrade_set_write_progress(
                            self, state="writing", mode="fast-window-resume",
                            written=written, total=total, chunk=chunk,
                            packets=packets, packet_index=(offset // chunk),
                            address=f"0x{addr + offset:08X}",
                            speed=round((written / 1024.0) / max(_sc_time.monotonic() - start_time, 0.001), 3),
                            delay_ms=effective_delay_ms,
                            boot_written=last_status_written,
                            boot_state=status.get("state_code"),
                            status_checks=status_checks,
                            last_status=status,
                        )
                        continue
                    error = f"Boot写入计数落后且无法续写 host={target_written} boot={last_status_written}"
                    _upgrade_set_write_progress(
                        self, state="error",
                        error=error,
                        written=target_written, total=total, packet_index=packet_index,
                        address=f"0x{addr + offset:08X}",
                        boot_written=last_status_written,
                        status=status,
                    )
                    return {
                        "success": False,
                        "error": error,
                        "written": target_written,
                        "boot_written": last_status_written,
                        "total": total,
                        "packet_index": packet_index,
                        "packets": packets,
                        "offset": offset,
                        "address": f"0x{addr + offset:08X}",
                        "status": status,
                    }
                if last_status_written > target_written:
                    # Boot reports bytes in the current erase/write session. If
                    # it gets ahead, honor it but realign to a packet boundary so
                    # the host does not duplicate already-programmed data.
                    offset = min(total, (last_status_written // chunk) * chunk)
                    written = min(total, last_status_written)
                    continue
                _upgrade_set_write_progress(
                    self, state="writing", mode="fast-window-status",
                    written=written, total=total, chunk=chunk,
                    packets=packets, packet_index=packet_index,
                    address=f"0x{addr + offset:08X}",
                    speed=round((written / 1024.0) / max(_sc_time.monotonic() - start_time, 0.001), 3),
                    delay_ms=effective_delay_ms,
                    boot_written=last_status_written,
                    boot_state=status.get("state_code"),
                    status_checks=status_checks,
                    last_status=status,
                )
            offset += len(data)

        # Let the final flash program and any partial proxy/UART frame settle
        # before the frontend sends VERIFY. W515 Boot drops half frames after
        # FRAME_TIMEOUT_MS=2000, so BLE needs a full guard interval here.
        settle_s = 2.35 if is_ble_transport else 0.08
        _sc_time.sleep(settle_s)
    except Exception as e:
        _upgrade_set_write_progress(
            self, state="error", error=str(e), written=written, total=total,
        )
        return {"success": False, "error": str(e), "written": written}
    finally:
        if _ble_trace_installed and ser is not None and hasattr(ser, "set_trace_callback"):
            try:
                ser.set_trace_callback(None)
            except Exception:
                pass
        if old_gatt_chunk is not None and ser is not None:
            try:
                ser._gatt_write_chunk = old_gatt_chunk
            except Exception:
                pass
        if old_write_response is not None and ser is not None:
            try:
                ser._write_response = old_write_response
            except Exception:
                pass

    elapsed = max(_sc_time.monotonic() - start_time, 0.001)
    result = {
        "success": True,
        "fast": True,
        "acked": False,
        "written": written,
        "total": total,
        "chunk": chunk,
        "packets": packets,
        "delay_ms": last_effective_delay_ms,
        "requested_delay_ms": delay_ms,
        "transport_delay_ms": last_effective_delay_ms,
        "status_window_packets": status_window_packets,
        "gatt_chunk": applied_gatt_chunk or (getattr(ser, "_gatt_write_chunk", None) if ser is not None else None),
        "write_response": bool(old_write_response is not None),
        "status_checks": status_checks,
        "window_ack": bool(status_window_packets),
        "boot_written": last_status_written,
        "last_status": last_status,
        "settle_s": round(settle_s, 3),
        "baudrate": baudrate if is_ble_transport else None,
        "pacing_baudrate": pacing_baudrate if is_ble_transport else None,
        "time": round(elapsed, 3),
        "elapsed_s": round(elapsed, 3),
        "speed": round((written / 1024.0) / elapsed, 3),
    }
    _upgrade_txrx_log_append(
        self, "info",
        f"[升级] ✓ 全部写入完成 {packets}包 / {total}B / {round(elapsed, 2)}s / {round((written / 1024.0) / elapsed, 2)}KB/s"
    )
    _upgrade_set_write_progress(self, state="done", mode=progress_mode, **result)
    return result


def _upgrade_api_capabilities(self):
    return {
        "success": True,
        "patch": "ble-window-status-v2-range-ack-default",
        "upgrade_write_batch_fast_params": [
            "firmware_hex",
            "start_addr",
            "chunk_size",
            "inter_packet_ms",
            "status_window_packets",
            "ble_gatt_chunk",
        ],
        "default_ble_gatt_chunk": 240,
        "default_ble_chunk_size": 224,
        "default_ble_status_window": 6,
        "default_range_proxy_idle_ms": 60000,
        "default_range_raw_idle_ms": 2000,
        "default_range_proxy_total_ms": 300000,
        "range_n32_boot_flash_params": [
            "firmware_hex",
            "start_addr",
            "app_end",
            "chunk_size",
            "erase",
            "probe_timeout_ms",
            "erase_timeout_ms",
            "write_timeout_ms",
            "verify_timeout_ms",
            "reset_after",
            "stream_write",
            "fallback_ack_on_verify_fail",
            "ack_window_packets",
            "inter_packet_ms",
            "raw_recover_idle_ms",
            "raw_reopen_on_fallback",
            "ble_gatt_chunk",
            "raw_recover_total_ms",
        ],
        "ble_verify_auto_retry": True,
        "range_raw_upgrade_proxy": True,
        "range_raw_diagnostic_proxy": True,
        "range_ballistic_transaction_proxy": True,
        "range_proxy_modes": [
            "normal_protocol",
            "raw_upgrade",
            "raw_diagnostic",
            "ballistic_transaction",
        ],
        "range_proxy_mode_flags": {
            "raw_upgrade": _PROXY_FLAG_RAW_UPGRADE,
            "ballistic_transaction": _PROXY_FLAG_BALLISTIC_TRANSACTION,
            "raw_diagnostic": _PROXY_FLAG_RAW_DIAGNOSTIC,
        },
        "range_n32_ballistic_echo": True,
        "range_n32_ballistic_echo_contract": [
            "enter_raw_diagnostic",
            "n32_echo_arm_ack",
            "ballistic_52b_exact_echo",
            "n32_echo_stop_ack",
            "raw_idle_restore_and_normal_probe",
        ],
        "range_stream_write_default": True,
        "range_n32_stream_benchmark": True,
    }


def upgrade_select_firmware_file(self=None, target: str = "main"):
    cfg = _upgrade_load_config()
    target_key = "range" if str(target or "").lower() == "range" else "main"
    target_last_key = f"last_{target_key}_firmware_path"
    last_path = str(cfg.get(target_last_key) or cfg.get("last_firmware_path") or "")
    initial_dir = ""
    try:
        if last_path and Path(last_path).exists():
            initial_dir = str(Path(last_path).parent)
    except Exception:
        initial_dir = ""
    try:
        import tkinter as _tk
        from tkinter import filedialog as _filedialog
        root = _tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        path = _filedialog.askopenfilename(
            title="选择升级固件",
            initialdir=initial_dir or None,
            filetypes=[
                ("Firmware", "*.bin *.hex *.enc"),
                ("Binary", "*.bin"),
                ("Intel HEX", "*.hex"),
                ("Encrypted", "*.enc"),
                ("All files", "*.*"),
            ],
        )
        root.destroy()
    except Exception as e:
        return {"success": False, "error": f"打开文件选择失败: {e}", "last_path": last_path}
    if not path:
        return {"success": False, "error": "cancelled", "last_path": last_path}
    try:
        p = Path(path)
        data = p.read_bytes()
        cfg[target_last_key] = str(p)
        # Backward-compatible display/fallback only; target-specific keys are authoritative.
        cfg["last_firmware_path"] = str(p)
        _upgrade_save_config(cfg)
        return {
            "success": True,
            "path": str(p),
            "name": p.name,
            "size": len(data),
            "mtime": p.stat().st_mtime,
            "data_b64": base64.b64encode(data).decode("ascii"),
        }
    except Exception as e:
        return {"success": False, "error": f"读取固件失败: {e}", "path": path}


def _patched_debug_activate(self):
    result = _original_debug_activate(self)
    if result.get("success"):
        _ensure_raw_push_state(self)
        _ensure_tx_send_state(self)
        _set_raw_debug_exclusive(True)
    return result


def _patched_debug_deactivate(self):
    try:
        self._flush_push_buffer()
    except Exception:
        pass
    _clear_pending_tx_queue(self, "debug_deactivate")
    result = _original_debug_deactivate(self)
    if result.get("success"):
        upgrade_proxy_clear_local(self, reason="debug_deactivate_device_unconfirmed")
        _upgrade_release_raw_exclusive(force=True)
    return result


def _patched_debug_disconnect(self):
    result = None
    try:
        try:
            self._flush_push_buffer()
        except Exception:
            pass
        _clear_pending_tx_queue(self, "debug_disconnect")
        result = _original_debug_disconnect(self)
        return result
    finally:
        # The runtime disconnect path predates BLE GATT injection and can leave
        # the pyserial-like BleSerial object installed after returning success.
        try:
            serial_manager.disconnect()
        except Exception as e:
            _runtime.logger.warning(f"[BLE] 强制断开 serial_manager 失败: {e}")
        try:
            self._connection_type = None
            self._connection = None
        except Exception:
            pass
        upgrade_proxy_clear_local(self, reason="transport_disconnected_device_unconfirmed")
        _upgrade_release_raw_exclusive(force=True)


def _patched_upgrade_start(self):
    if _original_upgrade_start is None:
        _upgrade_hold_raw_exclusive()
        return {"success": True}
    result = _original_upgrade_start(self)
    if not isinstance(result, dict) or result.get("success", True):
        _upgrade_hold_raw_exclusive()
    return result


def _patched_upgrade_end(self):
    try:
        if _original_upgrade_end is None:
            return {"success": True}
        return _original_upgrade_end(self)
    finally:
        _upgrade_release_raw_exclusive()


def upgrade_force_end(self):
    try:
        if _original_upgrade_end is not None:
            try:
                _original_upgrade_end(self)
            except Exception as e:
                _runtime.logger.warning(f"[升级] force_end 调用 upgrade_end 失败: {e}")
        cleared = upgrade_proxy_clear_local(
            self, reason="upgrade_force_end_device_unconfirmed"
        )
        _upgrade_release_raw_exclusive(force=True)
        return {"success": True, **cleared}
    except Exception as e:
        _upgrade_release_raw_exclusive(force=True)
        return {"success": False, "error": str(e)}


def _patched_debug_send(self, data: str, is_hex: bool = False, source: str | None = None):
    seq = next(_DEBUG_SEND_SEQ)
    try:
        stack_lines = traceback.format_stack(limit=8)
        stack_summary = " | ".join(line.strip().replace("\n", " ") for line in stack_lines[:-1])
    except Exception as e:
        stack_summary = f"<stack unavailable: {e}>"
    preview = data if len(data) <= 96 else f"{data[:96]}..."
    source_label = source or "-"
    _safe_debug_send_log(
        f"[debug_send_trace] seq={seq} is_hex={is_hex} source={source_label} "
        f"data={preview} stack={stack_summary}"
    )
    if not _is_debug_send_connected(self):
        result = {"success": False, "message": "未连接"}
        _safe_debug_send_log(f"[debug_send_trace] seq={seq} source={source_label} result={result}")
        return result

    try:
        send_bytes = _normalize_send_bytes(data, is_hex)
    except Exception as e:
        result = {"success": False, "message": str(e)}
        _safe_debug_send_log(f"[debug_send_trace] seq={seq} source={source_label} result={result}")
        return result

    _ensure_tx_send_state(self)
    item = {
        "seq": seq,
        "source": source_label,
        "original_text": data,
        "send_bytes": send_bytes,
    }

    with self._tx_send_cond:
        pending = len(self._tx_send_queue)
        if pending >= TX_SEND_MAX_PENDING:
            result = {
                "success": False,
                "message": f"发送队列已满({pending}/{TX_SEND_MAX_PENDING})",
            }
            _safe_debug_send_log(f"[debug_send_trace] seq={seq} source={source_label} result={result}")
            return result
        self._tx_send_queue.append(item)
        queue_depth = len(self._tx_send_queue)
        self._tx_send_cond.notify()

    result = {
        "success": True,
        "queued": True,
        "hex": _format_send_hex(send_bytes),
        "queue_depth": queue_depth,
    }
    _safe_debug_send_log(f"[debug_send_trace] seq={seq} source={source_label} result={result}")
    return result


_patched_debug_send_impl = _patched_debug_send


def _patched_debug_send_safe(self, data: str, is_hex: bool = False, source: str | None = None):
    try:
        return _patched_debug_send_impl(self, data, is_hex, source)
    except BaseException as e:
        return {
            "success": False,
            "message": f"debug_send异常: {type(e).__name__}: {e}",
        }


def debug_route_probe(self):
    fn = getattr(self, "debug_send", None)
    raw = getattr(DebugApiMixin, "debug_send", None)
    code = getattr(raw, "__code__", None)
    return {
        "success": True,
        "debug_send_name": getattr(raw, "__name__", None),
        "debug_send_module": getattr(raw, "__module__", None),
        "debug_send_file": getattr(code, "co_filename", None),
        "debug_send_line": getattr(code, "co_firstlineno", None),
        "bound_name": getattr(fn, "__name__", None),
    }


def _codex_serial_required_result(function="device_command", device_id="j5a10_f_1200m"):
    return {
        "success": False,
        "saved": False,
        "error": "串口未连接，未执行设备命令",
        "function": function,
        "device_id": device_id,
        "result": {
            "success": False,
            "saved": False,
            "error": "串口未连接，未执行设备命令",
            "device_model": device_id,
        },
    }


def _codex_serial_connected_now():
    try:
        return bool(getattr(serial_manager, "is_connected", lambda: False)())
    except Exception:
        return False


def measure_once_current(self, measure=None, save_record=False):
    data = measure if isinstance(measure, dict) else {}
    function = str(
        data.get("function")
        or data.get("function_name")
        or data.get("func_tab")
        or data.get("source_tab")
        or data.get("record_type")
        or "fast_range"
    ).strip()
    aliases = {
        "fast-range": "fast_range",
        "range": "fast_range",
        "quick_range": "fast_range",
        "forceStage100": "legacy_wave",
        "force_stage": "legacy_wave",
        "slipway_aaee": "legacy_wave",
    }
    function = aliases.get(function, function)
    device_id = str(
        data.get("device_id")
        or data.get("device_model")
        or data.get("model")
        or "j5a10_f_1200m"
    ).strip() or "j5a10_f_1200m"
    save = bool(save_record or data.get("save_record") or data.get("record_enabled"))
    if function in {"fast_range", "range_snapshot", "legacy_wave", "device_info"}:
        if not _codex_serial_connected_now():
            return _codex_serial_required_result(function, device_id)
        protocol_once = getattr(self, "protocol_measure_once", None)
        if not callable(protocol_once):
            return {"success": False, "error": "protocol_measure_once not available", "function": function, "device_id": device_id}
        params = dict(data)
        params.pop("function", None)
        params.pop("function_name", None)
        return protocol_once(device_id, function, params, save)
    live_once = getattr(self, "slipway_measure_once_live", None) or getattr(self, "slipway_measure_once", None)
    if not callable(live_once):
        return {"success": False, "error": "slipway measure entry not available"}
    return live_once(measure, save) if live_once.__name__ == "slipway_measure_once_live" else live_once(measure)


def _fa_range_frame(op, value=0):
    op = int(op or 0) & 0xFF
    raw = max(0, min(0xFFFF, int(value or 0)))
    hi = (raw >> 8) & 0xFF
    lo = raw & 0xFF
    xor = 0xFA ^ 0x03 ^ op ^ hi ^ lo
    return bytes([0xAA, 0xEE, 0xFA, 0x03, op, hi, lo, xor & 0xFF, 0xBB, 0xFF])


def _fa_range_extract_frame(buf):
    data = bytes(buf or b"")
    idx = data.find(b"\xAA\xFE\xFA\x04")
    if idx < 0 or len(data) < idx + 11:
        return None
    frame = data[idx:idx + 11]
    if frame[-2:] != b"\xBB\xFF":
        return None
    xor = 0
    for b in frame[2:8]:
        xor ^= b
    return frame if (xor & 0xFF) == frame[8] else None


def fa_range_transaction(self, op, value=0, timeout_ms=1200):
    if not _codex_serial_connected_now():
        return _codex_serial_required_result("fa_range", "j5a10_f_1200m")
    try:
        tx = _fa_range_frame(op, value)
        timeout_s = max(0.1, min(float(timeout_ms or 1200) / 1000.0, 5.0))
        raw = b""
        if hasattr(serial_manager, "write_and_wait"):
            try:
                raw = serial_manager.write_and_wait(tx, timeout=timeout_s, parse_func=_fa_range_extract_frame) or b""
            except TypeError:
                raw = serial_manager.write_and_wait(tx, timeout=timeout_s) or b""
        else:
            if not serial_manager.write(tx):
                return {"success": False, "error": "发送失败", "tx": tx.hex(" ").upper()}
            deadline = _sc_time.monotonic() + timeout_s
            reader = getattr(serial_manager, "read_all", None)
            chunks = bytearray()
            while _sc_time.monotonic() < deadline:
                chunk = reader() if callable(reader) else b""
                if chunk:
                    chunks.extend(chunk)
                    if _fa_range_extract_frame(chunks):
                        raw = bytes(chunks)
                        break
                _sc_time.sleep(0.005)
        frame = _fa_range_extract_frame(raw)
        if not frame:
            return {"success": False, "error": "未收到Max_Range回包", "tx": tx.hex(" ").upper(), "raw_hex": (raw or b"").hex(" ").upper()}
        rc = frame[5]
        raw_value = (frame[6] << 8) | frame[7]
        result = {
            "success": rc == 0,
            "op": frame[4],
            "rc": rc,
            "value": raw_value,
            "distance_m": None if raw_value in (0, 0xFFFF) else raw_value / 10.0,
            "tx": tx.hex(" ").upper(),
            "raw_hex": frame.hex(" ").upper(),
        }
        if rc != 0:
            result["error"] = {1: "参数非法", 2: "Flash写入失败"}.get(rc, f"rc={rc}")
        return result
    except Exception as e:
        return {"success": False, "error": str(e)}


def debug_protocol_loopback(self):
    """Run a local protocol loopback through protocol_measure_once with a fake serial transport."""

    class _LoopbackSerial:
        def __init__(self):
            self.sent = []
            self.tx_count = 0
            self.rx_count = 0

        def is_connected(self):
            return True

        def write_and_wait(self, tx, timeout=0.5, parse_func=None):
            tx = bytes(tx or b"")
            self.sent.append(tx)
            self.tx_count += len(tx)
            if not self._valid_fa_request(tx):
                return b""
            op = tx[4]
            value = (tx[5] << 8) | tx[6]
            if op == 3 and value == 0:
                value = 13000
            response = self._fa_response(op, 0, value)
            if parse_func is not None and not parse_func(response):
                return b""
            self.rx_count += len(response)
            return response

        def write(self, tx):
            self.sent.append(bytes(tx or b""))
            self.tx_count += len(bytes(tx or b""))
            return True

        def read_all(self):
            return b""

        @staticmethod
        def _valid_fa_request(tx):
            if len(tx) != 10 or tx[0:2] != b"\xAA\xEE" or tx[2] != 0xFA or tx[-2:] != b"\xBB\xFF":
                return False
            checksum = 0
            for b in tx[2:7]:
                checksum ^= b
            return tx[7] == (checksum & 0xFF)

        @staticmethod
        def _fa_response(op, rc, value):
            frame = bytearray([0xAA, 0xFE, 0xFA, 0x04, op & 0xFF, rc & 0xFF, (value >> 8) & 0xFF, value & 0xFF, 0x00, 0xBB, 0xFF])
            checksum = 0
            for b in frame[2:8]:
                checksum ^= b
            frame[8] = checksum & 0xFF
            return bytes(frame)

    def _expected_tx(op, value):
        frame = bytearray([0xAA, 0xEE, 0xFA, 0x03, op & 0xFF, (value >> 8) & 0xFF, value & 0xFF, 0x00, 0xBB, 0xFF])
        checksum = 0
        for b in frame[2:7]:
            checksum ^= b
        frame[7] = checksum & 0xFF
        return bytes(frame)

    import core.serial_manager as _serial_module

    fake = _LoopbackSerial()
    old_module_serial = getattr(_serial_module, "serial_manager", None)
    old_global_serial = globals().get("serial_manager")
    try:
        _serial_module.serial_manager = fake
        globals()["serial_manager"] = fake
        protocol_once = getattr(self, "protocol_measure_once", None)
        if not callable(protocol_once):
            return {"success": False, "error": "protocol_measure_once not available"}
        cases = [
            ("query", 3, 0),
            ("set_13000", 1, 13000),
        ]
        results = []
        for name, op, value in cases:
            before = len(fake.sent)
            result = protocol_once("j5a10_f_1200m", "max_range_config", {"op": op, "value": value, "timeout_ms": 300}, False)
            tx = fake.sent[before] if len(fake.sent) > before else b""
            expected = _expected_tx(op, value)
            payload = result.get("result") if isinstance(result, dict) else {}
            results.append({
                "case": name,
                "success": bool(isinstance(result, dict) and result.get("success")),
                "tx_hex": tx.hex(),
                "expected_tx_hex": expected.hex(),
                "tx_match": tx == expected,
                "parsed": payload,
                "raw_response": result.get("raw_response") if isinstance(result, dict) else "",
                "error": result.get("error") if isinstance(result, dict) else "invalid result",
            })
        return {
            "success": all(item["success"] and item["tx_match"] for item in results),
            "transport": "fake_serial_loopback",
            "cases": results,
            "tx_count": fake.tx_count,
            "rx_count": fake.rx_count,
        }
    finally:
        if old_module_serial is not None:
            _serial_module.serial_manager = old_module_serial
        globals()["serial_manager"] = old_global_serial


def _patched_debug_get_status(self):
    _upgrade_release_raw_exclusive_if_stale()
    _proxy_refresh_recovery_state(self)
    result = _original_debug_get_status(self)
    if not isinstance(result, dict):
        return result

    queue_ref = getattr(self, "_tx_send_queue", None)
    worker = getattr(self, "_tx_send_worker", None)
    push_buffer = getattr(self, "_push_buffer", None)

    result["tx_queue_depth"] = len(queue_ref) if queue_ref is not None else 0
    result["tx_queue_max"] = TX_SEND_MAX_PENDING
    result["tx_worker_alive"] = bool(worker and worker.is_alive())
    result["rx_push_pending"] = len(push_buffer) if isinstance(push_buffer, list) else 0
    result["raw_debug_exclusive"] = bool(getattr(serial_manager, "_raw_debug_exclusive", False))
    result["upgrade_exclusive_depth"] = int(_upgrade_exclusive_depth)
    result["upgrade_exclusive_age_s"] = (
        round(_sc_time.monotonic() - _upgrade_exclusive_since, 1)
        if _upgrade_exclusive_since else 0.0
    )
    proxy_session = getattr(self, "_upgrade_proxy_session_id", None)
    proxy_target = getattr(self, "_upgrade_proxy_target", None)
    proxy_mode = getattr(self, "_upgrade_proxy_mode", None)
    recovery_pending = _proxy_recovery_pending(self)
    recovery_reason = str(getattr(self, "_upgrade_proxy_recovery_reason", "") or "")
    recovery_since = getattr(self, "_upgrade_proxy_recovery_since", None)
    recovery_details = _proxy_recovery_details(self) if recovery_pending else None
    result["upgrade_proxy_active_local"] = bool(proxy_session)
    result["upgrade_proxy_session_id"] = proxy_session
    result["upgrade_proxy_target"] = proxy_target
    result["upgrade_proxy_mode"] = proxy_mode
    result["upgrade_proxy_recovery_pending"] = recovery_pending
    result["upgrade_proxy"] = {
        "active_local": bool(proxy_session),
        "session_id": proxy_session,
        "target": proxy_target,
        "mode": proxy_mode,
        "control_plane_available": (
            proxy_mode in (None, "normal_protocol") and not recovery_pending
        ),
        "device_state": (
            "recovery_pending" if recovery_pending
            else ("active_local" if proxy_session else "inactive_local")
        ),
        "recovery_pending": recovery_pending,
        "recovery_reason": recovery_reason,
        "recovery_since": recovery_since,
        "recovery": recovery_details,
        "last_recovery": getattr(self, "_upgrade_proxy_last_recovery", None),
    }
    name = str(result.get("name") or getattr(serial_manager, "_port", "") or "")
    transport = str(getattr(serial_manager, "_transport", "") or "")
    ser = getattr(serial_manager, "_serial", None)
    if ser is not None and (transport == "ble" or ser.__class__.__name__ == "BleSerial"):
        result["ble_transport"] = {
            "addr": getattr(ser, "_addr", ""),
            "write_uuid": getattr(ser, "_write_char", ""),
            "write_response": bool(getattr(ser, "_write_response", False)),
            "gatt_write_chunk": getattr(ser, "_gatt_write_chunk", None),
            "max_write_without_response_size": getattr(ser, "_max_write_without_response_size", None),
            "notify_count": int(getattr(ser, "_notify_count", 0) or 0),
            "rx_bytes": int(getattr(ser, "_rx_bytes", 0) or 0),
            "tx_bytes": int(getattr(ser, "_tx_bytes", 0) or 0),
            "in_waiting": int(getattr(ser, "in_waiting", 0) or 0),
        }
    if name.startswith("ble://") or transport == "ble":
        result["type"] = "ble"
        alive = _upgrade_ble_alive()
        result["ble_alive"] = alive
        if not alive:
            result["connected"] = False
            result["message"] = "BLE句柄已失效"
    return result


# ---------------------------------------------------------------------------
# BLE streaming scan — pushes device results via WebSocket "ble_scan" topic
# ---------------------------------------------------------------------------

def _ble_scan_start_streaming(*args, **kwargs) -> dict:
    """Start a background BLE scan. Each advertisement pushes a device dict
    to WebSocket subscribers on the ``ble_scan`` topic.

    Returns ``{"success": True}`` immediately; scan runs in background.
    """
    timeout = kwargs.pop("timeout", 10.0)
    name_filter = kwargs.pop("name_filter", "")
    positional = list(args)
    if positional and not isinstance(positional[0], (int, float, str)):
        positional = positional[1:]
    if len(positional) >= 1:
        timeout = positional[0]
    if len(positional) >= 2:
        name_filter = positional[1]
    try:
        timeout = float(timeout)
    except Exception:
        timeout = 10.0

    try:
        from core.ble_gatt import scan_streaming, scan_is_running
        from ws_bus import ws_broadcast
    except Exception as exc:
        return {"success": False, "error": str(exc)}

    if scan_is_running():
        return {"success": False, "error": "扫描已在运行"}

    def _on_device(info: dict):
        try:
            ws_broadcast("ble_scan", {"event": "device", **info})
        except Exception:
            pass

    def _on_done(devices):
        try:
            ws_broadcast("ble_scan", {"event": "done", "count": len(devices)})
        except Exception:
            pass

    nf = (name_filter or "").strip() or None
    try:
        scan_streaming(on_device=_on_device, on_done=_on_done,
                       timeout=max(2.0, min(timeout, 20.0)),
                       name_filter=nf,
                       resolve_names=False,
                       known_addresses=BLE_KNOWN_ADDRS)
    except Exception as exc:
        return {"success": False, "error": str(exc)}

    return {"success": True}


def _ble_scan_stop_streaming(*args, **kwargs) -> dict:
    """Stop a running background BLE scan."""
    try:
        from core.ble_gatt import scan_stop, scan_is_running
        from ws_bus import ws_broadcast
    except Exception as exc:
        return {"success": False, "error": str(exc)}

    if not scan_is_running():
        return {"success": False, "error": "没有正在运行的扫描"}

    scan_stop()
    try:
        ws_broadcast("ble_scan", {"event": "stopped"})
    except Exception:
        pass
    return {"success": True}


def _ble_scan_status(*args, **kwargs) -> dict:
    """Return whether a BLE scan is currently running."""
    try:
        from core.ble_gatt import scan_is_running
    except Exception:
        return {"running": False}
    return {"running": bool(scan_is_running())}


# ---------------------------------------------------------------------------
# Monkey-patch onto DebugApiMixin
# ---------------------------------------------------------------------------
DebugApiMixin._on_data_received = _patched_on_data_received
DebugApiMixin._queue_push_line = _patched_queue_push_line
DebugApiMixin._flush_push_buffer = _patched_flush_push_buffer
DebugApiMixin.debug_activate = _patched_debug_activate
DebugApiMixin.debug_deactivate = _patched_debug_deactivate
DebugApiMixin.debug_disconnect = _patched_debug_disconnect
DebugApiMixin.debug_get_status = _patched_debug_get_status
DebugApiMixin.debug_send = _patched_debug_send_safe
DebugApiMixin.debug_route_probe = debug_route_probe
DebugApiMixin.debug_protocol_loopback = debug_protocol_loopback
DebugApiMixin.measure_once_current = measure_once_current
DebugApiMixin.fa_range_transaction = fa_range_transaction
DebugApiMixin.debug_connect_ble = _debug_connect_ble
DebugApiMixin.debug_list_ble_ports = _debug_list_ble_ports
DebugApiMixin.upgrade_start = _patched_upgrade_start
DebugApiMixin.upgrade_end = _patched_upgrade_end
DebugApiMixin.upgrade_force_end = upgrade_force_end
DebugApiMixin.upgrade_send_fast = _patched_upgrade_send_fast
DebugApiMixin.upgrade_send_and_wait = _patched_upgrade_send_and_wait
DebugApiMixin.upgrade_write_batch = _patched_upgrade_write_batch
DebugApiMixin.upgrade_write_batch_fast = _patched_upgrade_write_batch_fast
DebugApiMixin.upgrade_write_progress = _upgrade_write_progress
DebugApiMixin.upgrade_api_capabilities = _upgrade_api_capabilities
DebugApiMixin.upgrade_select_firmware_file = upgrade_select_firmware_file
DebugApiMixin.upgrade_proxy_start = upgrade_proxy_start
DebugApiMixin.upgrade_proxy_enter_raw = upgrade_proxy_enter_raw
DebugApiMixin.upgrade_proxy_enter_diagnostic_raw = upgrade_proxy_enter_diagnostic_raw
DebugApiMixin.upgrade_proxy_enter_ballistic = upgrade_proxy_enter_ballistic
DebugApiMixin.upgrade_proxy_clear_local = upgrade_proxy_clear_local
DebugApiMixin.upgrade_proxy_stop = upgrade_proxy_stop
DebugApiMixin.upgrade_proxy_status = upgrade_proxy_status
DebugApiMixin.upgrade_proxy_keepalive = upgrade_proxy_keepalive
DebugApiMixin.range_iap_probe = range_iap_probe
DebugApiMixin.range_iap_soft_reset = range_iap_soft_reset
DebugApiMixin.range_iap_flash = range_iap_flash
DebugApiMixin.range_n32_probe = range_n32_probe
DebugApiMixin.range_n32_ballistic_echo = range_n32_ballistic_echo
DebugApiMixin.range_n32_enter_boot = range_n32_enter_boot
DebugApiMixin.range_n32_boot_probe = range_n32_boot_probe
DebugApiMixin.range_n32_boot_status = range_n32_boot_status
DebugApiMixin.range_n32_boot_flash = range_n32_boot_flash
DebugApiMixin.range_n32_boot_stream_benchmark = range_n32_boot_stream_benchmark
DebugApiMixin.range_n32_boot_stream_benchmark_file = range_n32_boot_stream_benchmark_file
DebugApiMixin.range_n32_boot_reset = range_n32_boot_reset
DebugApiMixin.range_n32_ble_ota_closure = range_n32_ble_ota_closure
DebugApiMixin.scope_read_system_status = scope_read_system_status
DebugApiMixin.scope_read_attitude_diag = scope_read_attitude_diag
DebugApiMixin.scope_read_attitude_cal = scope_read_attitude_cal
DebugApiMixin.scope_write_attitude_cal = scope_write_attitude_cal
DebugApiMixin.scope_read_resource_status = scope_read_resource_status
DebugApiMixin.scope_read_power_debug = scope_read_power_debug
DebugApiMixin.scope_write_resource_setting = scope_write_resource_setting
DebugApiMixin.scope_lcd_test = scope_lcd_test
DebugApiMixin.scope_read_lcd_driver_diagnostic = scope_read_lcd_driver_diagnostic
DebugApiMixin.scope_read_sensor = scope_read_sensor
DebugApiMixin.scope_read_measurement = scope_read_measurement
DebugApiMixin.scope_trigger_measurement = scope_trigger_measurement
DebugApiMixin.scope_ballistic_solve = scope_ballistic_solve
DebugApiMixin.scope_ballistic_core_build = scope_ballistic_core_build
DebugApiMixin.scope_ballistic_solve_local = scope_ballistic_solve_local
DebugApiMixin.scope_ballistic_device_cache_summary = scope_ballistic_device_cache_summary
DebugApiMixin.scope_ballistic_device_cache_list = scope_ballistic_device_cache_list
DebugApiMixin.scope_ballistic_device_cache_get = scope_ballistic_device_cache_get
DebugApiMixin.scope_ballistic_device_cache_resolve = scope_ballistic_device_cache_resolve
DebugApiMixin.scope_ballistic_external_board_model_summary = scope_ballistic_external_board_model_summary
DebugApiMixin.scope_ballistic_external_board_model_list = scope_ballistic_external_board_model_list
DebugApiMixin.scope_ballistic_external_board_model_predict = scope_ballistic_external_board_model_predict
DebugApiMixin.scope_ballistic_external_board_fit_summary = scope_ballistic_external_board_fit_summary
DebugApiMixin.scope_ballistic_external_board_fit_run = scope_ballistic_external_board_fit_run
DebugApiMixin.scope_ballistic_external_board_fit_export_profile = scope_ballistic_external_board_fit_export_profile
DebugApiMixin.scope_ballistic_external_board_fit_verify_profile = scope_ballistic_external_board_fit_verify_profile
DebugApiMixin.scope_ballistic_external_board_fit_sync_profile = scope_ballistic_external_board_fit_sync_profile
DebugApiMixin.scope_ballistic_closure_summary = scope_ballistic_closure_summary
DebugApiMixin.scope_ballistic_closure_list = scope_ballistic_closure_list
DebugApiMixin.scope_ballistic_closure_get_by_tx = scope_ballistic_closure_get_by_tx
DebugApiMixin.scope_ballistic_adjudication_summary = scope_ballistic_adjudication_summary
DebugApiMixin.scope_ballistic_adjudication_list = scope_ballistic_adjudication_list
DebugApiMixin.scope_ballistic_adjudication_get = scope_ballistic_adjudication_get
DebugApiMixin.scope_ballistic_device_cache_import_serial_capture = scope_ballistic_device_cache_import_serial_capture
DebugApiMixin.scope_ballistic_regression_run = scope_ballistic_regression_run
DebugApiMixin.scope_ballistic_regression_list = scope_ballistic_regression_list
DebugApiMixin.scope_ballistic_regression_get = scope_ballistic_regression_get
DebugApiMixin.scope_send_raw = scope_send_raw
DebugApiMixin.ble_scan_start = _ble_scan_start_streaming
DebugApiMixin.ble_scan_stop = _ble_scan_stop_streaming
DebugApiMixin.ble_scan_status = _ble_scan_status
DebugApiMixin._ensure_a3_stream_state = _ensure_a3_stream_state
DebugApiMixin._reset_a3_frame_state = _reset_frame_state

for _name in dir(_runtime):
    if _name.startswith("__"):
        continue
    globals()[_name] = getattr(_runtime, _name)

globals()["DebugApiMixin"] = DebugApiMixin

__all__ = [name for name in globals() if not name.startswith("_")]
