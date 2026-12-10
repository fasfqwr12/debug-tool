"""CaptureFacts 真实设备会话的最小、失败关闭编排核心。

本模块只依赖调用方注入的同步 transport，不创建串口、不导入 serial_manager，
也不拥有 transport 的打开与关闭。transport 必须提供 ``write(bytes)`` 以及
``read(max_bytes, timeout_ms)``；后者必须遵守本次调用给出的毫秒超时。

计划入口始终零写。执行入口只有在三个授权位均为真且确认文本逐字匹配时才会
触碰 transport。设备返回的 actual 事实只由现有 TCF1 解码器产生，最终仍交给
现有严格 S0/S1/S2 汇合器，禁止从 Profile 或命令计划补造现场值。
"""

from __future__ import annotations

import json
import math
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from threading import Lock
from typing import Any, Callable, Protocol, runtime_checkable

from .capture_cycle_context import CaptureCycleContextError
from .capture_facts_import_service import (
    CaptureFactsImportResult,
    import_capture_facts_records,
)
from .capture_facts_wire import (
    TCF1_HEADER_SIZE,
    TCF1_MAGIC,
    TCF1_MAX_RECORD_SIZE,
    TCF1_TRAILER_SIZE,
    VALID_ACQUISITION_FLAGS,
    VALID_ACTUAL_ACCUMULATION,
    VALID_ACTUAL_FREQUENCY_HZ,
    VALID_APD_FEEDBACK_MV,
    VALID_DELAY_Q16_BINS,
    VALID_FREQUENCY_CONTROL_CODE,
    VALID_LD_FEEDBACK_MV,
    VALID_PHYSICAL_BIN_OFFSET_Q16,
    VALID_SAMPLE_WINDOW_START_BINS,
    VALID_TEMPERATURE_MDEG_C,
    CaptureFactsWireError,
    CaptureFactsWireRecord,
    decode_capture_facts_record,
)
from .capture_preview_service import (
    CapturePreviewRequestError,
    build_capture_cycle_context,
    import_capture_profile_snapshot,
)
from .frame_contract import DatasetRole
from .profile_snapshot_io import ProfileSnapshotError


CAPTURE_FACTS_DEVICE_SESSION_SCHEMA_VERSION = 1
CAPTURE_FACTS_DEVICE_SESSION_CONFIRMATION = (
    "AUTHORIZE_CAPTURE_FACTS_DEVICE_SESSION"
)
CAPTURE_FACTS_DEVICE_SESSION_PLAN_OPERATION = (
    "PLAN_CAPTURE_FACTS_DEVICE_SESSION_READ_ONLY"
)
CAPTURE_FACTS_DEVICE_SESSION_EXECUTE_OPERATION = (
    "EXECUTE_CAPTURE_FACTS_DEVICE_SESSION"
)

# 超时采用固定闭区间，既拒绝零超时忙轮询，也限制异常 transport 长时间占锁。
CAPTURE_FACTS_ACK_TIMEOUT_MIN_MS = 10
CAPTURE_FACTS_ACK_TIMEOUT_MAX_MS = 10_000
CAPTURE_FACTS_STAGE_TIMEOUT_MIN_MS = 100
CAPTURE_FACTS_STAGE_TIMEOUT_MAX_MS = 120_000

# 上限统计本会话从 transport 收到的所有字节，包括噪声、旧波形和 ACK。
CAPTURE_FACTS_DEVICE_MAX_INPUT_BYTES = 1 * 1024 * 1024
CAPTURE_FACTS_DEVICE_MAX_REQUEST_BYTES = 16 * 1024 * 1024
CAPTURE_FACTS_DEVICE_READ_CHUNK_BYTES = 4096
CAPTURE_FACTS_DEVICE_MAX_EVENT_LOG = 256
CAPTURE_FACTS_COMMAND_SIZE = 10

CAPTURE_FACTS_AF_COMMAND = bytes.fromhex(
    "AA EE AF 00 00 00 00 00 BB FF"
)
CAPTURE_FACTS_E9_ENABLE_COMMAND = bytes.fromhex(
    "AA EE E9 01 00 00 00 00 BB FF"
)
CAPTURE_FACTS_E9_DISABLE_COMMAND = bytes.fromhex(
    "AA EE E9 00 00 00 00 00 BB FF"
)
CAPTURE_FACTS_E9_QUERY_COMMAND = bytes.fromhex(
    "AA EE E9 02 00 00 00 00 BB FF"
)
CAPTURE_FACTS_EB_COMMAND = bytes.fromhex(
    "AA EE EB 00 00 00 00 00 BB FF"
)

# 短名称便于协议适配器复用；所有值均为冻结的十字节常量。
AF_COMMAND = CAPTURE_FACTS_AF_COMMAND
E9_ENABLE_COMMAND = CAPTURE_FACTS_E9_ENABLE_COMMAND
E9_DISABLE_COMMAND = CAPTURE_FACTS_E9_DISABLE_COMMAND
E9_QUERY_COMMAND = CAPTURE_FACTS_E9_QUERY_COMMAND
EB_COMMAND = CAPTURE_FACTS_EB_COMMAND

_ACK_PREFIX = bytes((0xAA, 0xEE))
_ACK_SUFFIX = bytes((0xBB, 0xFF))
_STAGE_NAMES = ("S0", "S1", "S2")
_CONTEXT_FIELDS = frozenset(
    {
        "schema_version",
        "profile_snapshot_json",
        "expected_profile_sha256",
        "expected_profile_crc32",
        "expected_profile_version",
        "capture_plan",
        "version_chain",
        "expected_request_id",
    }
)
_SESSION_FIELDS_WITHOUT_AUTHORIZATION = _CONTEXT_FIELDS | {
    "ack_timeout_ms",
    "stage_timeout_ms",
}
_SESSION_FIELDS = _SESSION_FIELDS_WITHOUT_AUTHORIZATION | {"authorization"}
_AUTHORIZATION_FIELDS = frozenset(
    {"allow_device", "allow_command", "allow_capture", "confirmation"}
)
_PHYSICAL_DATASET_ROLES = (
    DatasetRole.TRAIN,
    DatasetRole.VALIDATE,
    DatasetRole.FINAL_TEST,
    DatasetRole.DIAGNOSTIC,
)

_SESSION_LOCK = Lock()


@runtime_checkable
class CaptureFactsDeviceTransport(Protocol):
    """调用方拥有的同步字节 transport；核心不会调用 open/close。"""

    def write(self, data: bytes) -> int | None:
        """写入完整命令；返回 None 或实际写入字节数。"""

    def read(self, max_bytes: int, timeout_ms: int) -> bytes | bytearray | memoryview | None:
        """在指定毫秒内读取至多 max_bytes；超时可返回空值。"""


class CaptureFactsDeviceSessionError(RuntimeError):
    """带稳定 code/path 的设备会话错误。"""

    def __init__(self, code: str, path: str, detail: str) -> None:
        super().__init__(f"{code}:{path}: {detail}")
        self.code = str(code)
        self.path = str(path)
        self.detail = str(detail)


@dataclass(frozen=True, slots=True)
class _PreparedRequest:
    request: Mapping[str, object]
    context: object
    request_id: int
    ack_timeout_ms: int
    stage_timeout_ms: int
    authorization_present: bool
    authorization_granted: bool


@dataclass(frozen=True, slots=True)
class _AckFrame:
    command: int
    state: int
    raw: bytes
    stream_offset: int


@dataclass(frozen=True, slots=True)
class _RecordFrame:
    record: CaptureFactsWireRecord
    stream_offset: int


def _hex(raw: bytes) -> str:
    return " ".join(f"{value:02X}" for value in raw)


def _plain_int(value: object, path: str, minimum: int, maximum: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise CaptureFactsDeviceSessionError(
            "INVALID_FIELD",
            path,
            f"必须是 {minimum}..{maximum} 的整数",
        )
    return value


def build_capture_facts_cc_command(stage_id: int, request_id: int) -> bytes:
    """编码冻结的 CC 命令；request_id 在线上固定使用大端 U32。"""

    stage = _plain_int(stage_id, "stage_id", 0, 2)
    frozen_request_id = _plain_int(
        request_id, "request_id", 1, 0xFFFFFFFF
    )
    return (
        bytes((0xAA, 0xEE, 0xCC, stage))
        + frozen_request_id.to_bytes(4, "big")
        + bytes((0xBB, 0xFF))
    )


def build_capture_facts_e9_command(state: int) -> bytes:
    """编码 E9 enable(1)、disable(0) 或 query(2) 十字节命令。"""

    value = _plain_int(state, "e9_state", 0, 2)
    return bytes((0xAA, 0xEE, 0xE9, value, 0, 0, 0, 0, 0xBB, 0xFF))


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise CaptureFactsDeviceSessionError(
                "DUPLICATE_FIELD", key, "JSON 对象存在重复字段"
            )
        result[key] = value
    return result


def _load_request(
    source: str | bytes | bytearray | Mapping[str, object],
) -> dict[str, object]:
    if isinstance(source, Mapping):
        return dict(source)
    if isinstance(source, str):
        if len(source.encode("utf-8")) > CAPTURE_FACTS_DEVICE_MAX_REQUEST_BYTES:
            raise CaptureFactsDeviceSessionError(
                "REQUEST_TOO_LARGE", "request", "请求超过固定输入上限"
            )
        raw: str | bytes = source
    elif isinstance(source, (bytes, bytearray)):
        if len(source) > CAPTURE_FACTS_DEVICE_MAX_REQUEST_BYTES:
            raise CaptureFactsDeviceSessionError(
                "REQUEST_TOO_LARGE", "request", "请求超过固定输入上限"
            )
        raw = bytes(source)
    else:
        raise CaptureFactsDeviceSessionError(
            "INVALID_REQUEST", "request", "必须是 JSON 或 Mapping"
        )
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object)
    except CaptureFactsDeviceSessionError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CaptureFactsDeviceSessionError(
            "INVALID_JSON", "request", str(exc)
        ) from exc
    if not isinstance(value, dict):
        raise CaptureFactsDeviceSessionError(
            "INVALID_REQUEST", "request", "顶层必须是对象"
        )
    return value


def _require_exact_fields(
    value: Mapping[str, object], expected: frozenset[str], path: str
) -> None:
    actual = set(value)
    missing = sorted(expected - actual)
    unknown = sorted(str(item) for item in actual - expected)
    if missing:
        raise CaptureFactsDeviceSessionError(
            "MISSING_FIELD", path, "缺少：" + ",".join(missing)
        )
    if unknown:
        raise CaptureFactsDeviceSessionError(
            "UNKNOWN_FIELD", path, "不允许：" + ",".join(unknown)
        )


def _validate_authorization(
    value: object, *, execution: bool
) -> tuple[bool, bool]:
    if value is None and not execution:
        return False, False
    if not isinstance(value, Mapping):
        code = "AUTHORIZATION_REQUIRED" if execution else "INVALID_FIELD"
        raise CaptureFactsDeviceSessionError(
            code, "authorization", "必须是严格授权对象"
        )
    _require_exact_fields(value, _AUTHORIZATION_FIELDS, "authorization")
    booleans: list[bool] = []
    for name in ("allow_device", "allow_command", "allow_capture"):
        item = value[name]
        if type(item) is not bool:
            raise CaptureFactsDeviceSessionError(
                "INVALID_FIELD", f"authorization.{name}", "必须是布尔值"
            )
        booleans.append(item)
    confirmation = value["confirmation"]
    if not isinstance(confirmation, str):
        raise CaptureFactsDeviceSessionError(
            "INVALID_FIELD",
            "authorization.confirmation",
            "必须是文本",
        )
    granted = (
        all(booleans)
        and confirmation == CAPTURE_FACTS_DEVICE_SESSION_CONFIRMATION
    )
    if execution and not granted:
        raise CaptureFactsDeviceSessionError(
            "AUTHORIZATION_DENIED",
            "authorization",
            "三个授权位必须全为 true，且 confirmation 必须逐字匹配固定文本",
        )
    if not execution and any(booleans):
        raise CaptureFactsDeviceSessionError(
            "PLAN_AUTHORIZATION_MUST_BE_FALSE",
            "authorization",
            "只读计划只接受缺省授权或三个授权位全为 false",
        )
    return True, granted


def _prepare_request(
    source: str | bytes | bytearray | Mapping[str, object],
    *,
    execution: bool,
) -> _PreparedRequest:
    request = _load_request(source)
    if execution:
        _require_exact_fields(request, _SESSION_FIELDS, "request")
    elif set(request) == set(_SESSION_FIELDS_WITHOUT_AUTHORIZATION):
        pass
    else:
        _require_exact_fields(request, _SESSION_FIELDS, "request")

    _plain_int(
        request["schema_version"],
        "schema_version",
        CAPTURE_FACTS_DEVICE_SESSION_SCHEMA_VERSION,
        CAPTURE_FACTS_DEVICE_SESSION_SCHEMA_VERSION,
    )
    request_id = _plain_int(
        request["expected_request_id"],
        "expected_request_id",
        1,
        0xFFFFFFFF,
    )
    ack_timeout_ms = _plain_int(
        request["ack_timeout_ms"],
        "ack_timeout_ms",
        CAPTURE_FACTS_ACK_TIMEOUT_MIN_MS,
        CAPTURE_FACTS_ACK_TIMEOUT_MAX_MS,
    )
    stage_timeout_ms = _plain_int(
        request["stage_timeout_ms"],
        "stage_timeout_ms",
        CAPTURE_FACTS_STAGE_TIMEOUT_MIN_MS,
        CAPTURE_FACTS_STAGE_TIMEOUT_MAX_MS,
    )
    authorization_present, authorization_granted = _validate_authorization(
        request.get("authorization"), execution=execution
    )

    snapshot = request.get("profile_snapshot_json")
    if isinstance(snapshot, str):
        snapshot_size = len(snapshot.encode("utf-8"))
    elif isinstance(snapshot, (bytes, bytearray)):
        snapshot_size = len(snapshot)
    else:
        snapshot_size = 0
    if snapshot_size > CAPTURE_FACTS_DEVICE_MAX_REQUEST_BYTES:
        raise CaptureFactsDeviceSessionError(
            "REQUEST_TOO_LARGE",
            "profile_snapshot_json",
            "Profile 快照超过固定输入上限",
        )

    try:
        profile = import_capture_profile_snapshot(request)
        context = build_capture_cycle_context(
            request, profile, allowed_roles=_PHYSICAL_DATASET_ROLES
        )
    except CapturePreviewRequestError as exc:
        raise CaptureFactsDeviceSessionError(
            str(getattr(exc, "code", "CAPTURE_CONTEXT_INVALID")),
            str(getattr(exc, "path", "request")),
            str(getattr(exc, "detail", exc)),
        ) from exc
    except ProfileSnapshotError as exc:
        raise CaptureFactsDeviceSessionError(
            "PROFILE_IDENTITY_INVALID", "profile_snapshot_json", str(exc)
        ) from exc
    except CaptureCycleContextError as exc:
        raise CaptureFactsDeviceSessionError(
            "CAPTURE_CONTEXT_INVALID", "capture_plan", str(exc)
        ) from exc
    except (TypeError, ValueError) as exc:
        raise CaptureFactsDeviceSessionError(
            "CAPTURE_CONTEXT_INVALID", "request", str(exc)
        ) from exc

    return _PreparedRequest(
        request=request,
        context=context,
        request_id=request_id,
        ack_timeout_ms=ack_timeout_ms,
        stage_timeout_ms=stage_timeout_ms,
        authorization_present=authorization_present,
        authorization_granted=authorization_granted,
    )


def _empty_cleanup() -> dict[str, object]:
    return {
        "required": False,
        "fallback_attempted": False,
        "e9_disable": {
            "attempts": 0,
            "acknowledged": False,
            "last_error": None,
        },
        "eb_exit": {
            "attempts": 0,
            "acknowledged": False,
            "last_error": None,
        },
        "complete": True,
    }


def _base_result(operation: str, *, read_only: bool) -> dict[str, Any]:
    return {
        "schema_version": CAPTURE_FACTS_DEVICE_SESSION_SCHEMA_VERSION,
        "operation": operation,
        "success": False,
        "status": "VALIDATING",
        "state": "VALIDATE_REQUEST",
        "failed_state": None,
        "request_id": None,
        "timeouts": None,
        "limits": {
            "max_input_bytes": CAPTURE_FACTS_DEVICE_MAX_INPUT_BYTES,
            "read_chunk_bytes": CAPTURE_FACTS_DEVICE_READ_CHUNK_BYTES,
            "ack_timeout_ms": [
                CAPTURE_FACTS_ACK_TIMEOUT_MIN_MS,
                CAPTURE_FACTS_ACK_TIMEOUT_MAX_MS,
            ],
            "stage_timeout_ms": [
                CAPTURE_FACTS_STAGE_TIMEOUT_MIN_MS,
                CAPTURE_FACTS_STAGE_TIMEOUT_MAX_MS,
            ],
        },
        "commands": [],
        "acks": [],
        "records": [],
        "issues": [],
        "cleanup": _empty_cleanup(),
        "capture_facts": None,
        "database_write": None,
        "production_database_written": False,
        "flash_written": False,
        "safety": {
            "read_only": read_only,
            "zero_write": True,
            "authorization_present": False,
            "authorization_granted": False,
            "single_session_lock_acquired": False,
            "single_session_lock_released": False,
            "device_write_attempted": False,
            "command_write_attempts": 0,
            "command_write_count": 0,
            "capture_started": False,
            "input_bytes": 0,
            "input_within_limit": True,
            "noise_bytes_discarded": 0,
            "stale_records_ignored": 0,
            "actual_values_fabricated": False,
            "strict_three_stage_ready": False,
            "e9_disabled_confirmed": False,
            "eb_exit_confirmed": False,
            "cleanup_complete": True,
            "device_left_safe": True,
        },
    }


def _append_issue(
    result: dict[str, Any],
    code: str,
    path: str,
    detail: str,
    *,
    fatal: bool,
) -> None:
    issues: list[dict[str, object]] = result["issues"]
    if len(issues) < CAPTURE_FACTS_DEVICE_MAX_EVENT_LOG:
        issues.append(
            {
                "code": str(code),
                "path": str(path),
                "detail": str(detail),
                "fatal": bool(fatal),
            }
        )


def _command_descriptor(
    sequence: int,
    state: str,
    name: str,
    raw: bytes,
    *,
    wait_for: str,
    expected_ack_state: int | None = None,
    cleanup: bool = False,
) -> dict[str, object]:
    return {
        "sequence": sequence,
        "state": state,
        "name": name,
        "command": f"0x{raw[2]:02X}",
        "hex": _hex(raw),
        "size_bytes": len(raw),
        "wait_for": wait_for,
        "expected_ack_state": expected_ack_state,
        "cleanup": cleanup,
        "write_attempted": False,
        "written": False,
        "stream_barrier": None,
        "write_result": None,
    }


def _planned_commands(request_id: int) -> list[dict[str, object]]:
    definitions = (
        ("ENTER_AF", "AF", CAPTURE_FACTS_AF_COMMAND, "ACK_AF", None),
        (
            "ENABLE_E9",
            "E9_ENABLE",
            CAPTURE_FACTS_E9_ENABLE_COMMAND,
            "ACK_E9_STATE_1",
            1,
        ),
        ("CC_S0", "CC_S0", build_capture_facts_cc_command(0, request_id), "TCF1_S0", None),
        ("CC_S1", "CC_S1", build_capture_facts_cc_command(1, request_id), "TCF1_S1", None),
        ("CC_S2", "CC_S2", build_capture_facts_cc_command(2, request_id), "TCF1_S2", None),
        (
            "DISABLE_E9",
            "E9_DISABLE",
            CAPTURE_FACTS_E9_DISABLE_COMMAND,
            "ACK_E9_STATE_0",
            0,
        ),
        ("EXIT_EB", "EB", CAPTURE_FACTS_EB_COMMAND, "ACK_EB", None),
    )
    return [
        _command_descriptor(
            index,
            state,
            name,
            raw,
            wait_for=wait_for,
            expected_ack_state=expected_state,
        )
        for index, (state, name, raw, wait_for, expected_state) in enumerate(
            definitions, start=1
        )
    ]


class _MixedStreamDecoder:
    """从同一任意分块流中提取 ACK 与裸 TCF1，并有界丢弃噪声。"""

    def __init__(self, result: dict[str, Any]) -> None:
        self._result = result
        self._buffer = bytearray()
        self._buffer_offset = 0
        self.total_input_bytes = 0
        self.noise_bytes = 0
        self.wire_error_count = 0

    @property
    def buffered_bytes(self) -> int:
        return len(self._buffer)

    def _consume(self, count: int, *, noise: bool = False) -> bytes:
        raw = bytes(self._buffer[:count])
        del self._buffer[:count]
        self._buffer_offset += count
        if noise:
            self.noise_bytes += count
        return raw

    def _wire_issue(self, code: str, detail: str, offset: int) -> None:
        self.wire_error_count += 1
        _append_issue(
            self._result,
            code,
            f"stream[{offset}]",
            detail,
            fatal=False,
        )

    def _drop_until_sync(self) -> bool:
        indexes = [
            index
            for index in (
                self._buffer.find(TCF1_MAGIC),
                self._buffer.find(_ACK_PREFIX),
            )
            if index >= 0
        ]
        if indexes:
            drop = min(indexes)
            if drop:
                self._consume(drop, noise=True)
                return True
            return False

        keep = 0
        for marker in (TCF1_MAGIC, _ACK_PREFIX):
            maximum = min(len(marker) - 1, len(self._buffer))
            for size in range(maximum, 0, -1):
                if self._buffer[-size:] == marker[:size]:
                    keep = max(keep, size)
                    break
        drop = len(self._buffer) - keep
        if drop:
            self._consume(drop, noise=True)
        return False

    def feed(
        self, chunk: bytes | bytearray | memoryview
    ) -> tuple[_AckFrame | _RecordFrame, ...]:
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            raise CaptureFactsDeviceSessionError(
                "TRANSPORT_READ_INVALID",
                "transport.read",
                "返回值必须是 bytes-like 或 None",
            )
        data = bytes(chunk)
        if self.total_input_bytes + len(data) > CAPTURE_FACTS_DEVICE_MAX_INPUT_BYTES:
            raise CaptureFactsDeviceSessionError(
                "INPUT_LIMIT_EXCEEDED",
                "transport.read",
                f"累计输入超过 {CAPTURE_FACTS_DEVICE_MAX_INPUT_BYTES} 字节",
            )
        if data:
            if not self._buffer:
                self._buffer_offset = self.total_input_bytes
            self._buffer.extend(data)
            self.total_input_bytes += len(data)

        events: list[_AckFrame | _RecordFrame] = []
        minimum_record_size = TCF1_HEADER_SIZE + 2 + TCF1_TRAILER_SIZE
        while self._buffer:
            if self._buffer.startswith(TCF1_MAGIC):
                start = self._buffer_offset
                if len(self._buffer) < 12:
                    break
                total_size = int.from_bytes(self._buffer[8:12], "little")
                if not minimum_record_size <= total_size <= TCF1_MAX_RECORD_SIZE:
                    self._wire_issue(
                        "TCF1_SIZE_INVALID",
                        f"声明长度 {total_size} 超出冻结范围",
                        start,
                    )
                    self._consume(1, noise=True)
                    continue
                if len(self._buffer) < TCF1_HEADER_SIZE:
                    break

                # 用现有解码器先验证完整头；仅 TRUNCATED_RECORD 表示头合法但载荷未齐。
                if len(self._buffer) < total_size:
                    try:
                        decode_capture_facts_record(
                            bytes(self._buffer[:TCF1_HEADER_SIZE])
                        )
                    except CaptureFactsWireError as exc:
                        if exc.code != "TRUNCATED_RECORD":
                            self._wire_issue(
                                f"TCF1_{exc.code}", str(exc), start
                            )
                            self._consume(1, noise=True)
                            continue
                    break

                raw = bytes(self._buffer[:total_size])
                try:
                    record = decode_capture_facts_record(raw)
                except CaptureFactsWireError as exc:
                    self._wire_issue(f"TCF1_{exc.code}", str(exc), start)
                    self._consume(total_size, noise=True)
                    continue
                self._consume(total_size)
                events.append(_RecordFrame(record=record, stream_offset=start))
                continue

            if self._buffer.startswith(_ACK_PREFIX):
                start = self._buffer_offset
                if len(self._buffer) < CAPTURE_FACTS_COMMAND_SIZE:
                    break
                raw = bytes(self._buffer[:CAPTURE_FACTS_COMMAND_SIZE])
                if raw[3:7] != b"\x00\x00\x00\x00" or raw[8:] != _ACK_SUFFIX:
                    self._wire_issue(
                        "ACK_FRAME_INVALID",
                        "AA EE 候选不符合十字节 ACK 固定布局",
                        start,
                    )
                    self._consume(1, noise=True)
                    continue
                self._consume(CAPTURE_FACTS_COMMAND_SIZE)
                events.append(
                    _AckFrame(
                        command=raw[2],
                        state=raw[7],
                        raw=raw,
                        stream_offset=start,
                    )
                )
                continue

            if not self._drop_until_sync():
                break
        return tuple(events)


def _record_summary(record: CaptureFactsWireRecord) -> dict[str, object]:
    def actual(bit: int, value: int) -> int | None:
        return value if record.has(bit) else None

    return {
        "stage_id": int(record.stage_id),
        "stage_name": record.stage_name,
        "request_id": record.request_id,
        "capture_sequence": record.capture_sequence,
        "product_mode": record.product_mode.name,
        "waveform_semantics": record.waveform_semantics.name,
        "metadata_layout": record.metadata_layout.name,
        "sample_count": record.sample_word_count,
        "valid_fields": f"0x{record.valid_fields:08X}",
        "sample_payload_crc32": f"{record.sample_payload_crc32:08X}",
        "header_crc32": f"{record.header_crc32:08X}",
        "record_crc32": f"{record.record_crc32:08X}",
        "stage_config_hash": record.stage_config_hash_hex,
        "firmware_build_hash": record.firmware_build_hash_hex,
        "boot_session_id": record.boot_session_id_hex,
        "actual": {
            "accumulation": actual(
                VALID_ACTUAL_ACCUMULATION, record.actual_accumulation
            ),
            "frequency_hz": actual(
                VALID_ACTUAL_FREQUENCY_HZ, record.actual_frequency_hz
            ),
            "frequency_control_code": actual(
                VALID_FREQUENCY_CONTROL_CODE,
                record.actual_frequency_control_code,
            ),
            "ld_feedback_mv": actual(
                VALID_LD_FEEDBACK_MV, record.ld_feedback_mv
            ),
            "apd_feedback_mv": actual(
                VALID_APD_FEEDBACK_MV, record.apd_feedback_mv
            ),
            "temperature_mdeg_c": actual(
                VALID_TEMPERATURE_MDEG_C, record.temperature_mdeg_c
            ),
            "sample_window_start_bins": actual(
                VALID_SAMPLE_WINDOW_START_BINS,
                record.sample_window_start_bins,
            ),
            "physical_bin_offset_q16": actual(
                VALID_PHYSICAL_BIN_OFFSET_Q16,
                record.physical_bin_offset_q16,
            ),
            "delay_q16_bins": actual(
                VALID_DELAY_Q16_BINS, record.delay_q16_bins
            ),
            "acquisition_flags": actual(
                VALID_ACQUISITION_FLAGS, record.acquisition_flags
            ),
        },
    }


class _SessionRunner:
    def __init__(
        self,
        prepared: _PreparedRequest,
        transport: CaptureFactsDeviceTransport,
        result: dict[str, Any],
    ) -> None:
        self.prepared = prepared
        self.transport = transport
        self.result = result
        self.decoder = _MixedStreamDecoder(result)
        self.pending: deque[_AckFrame | _RecordFrame] = deque()
        self.accepted_records: list[CaptureFactsWireRecord] = []
        self.device_touched = False
        self.write_attempts = 0
        self.write_count = 0
        self.stale_records = 0
        self.dropped_ack_events = 0
        self.dropped_record_events = 0
        self.e9_disabled_confirmed = False
        self.eb_exit_confirmed = False

    def _set_state(self, state: str) -> None:
        self.result["state"] = state

    def _append_ack(
        self,
        frame: _AckFrame,
        *,
        phase: str,
        matched: bool,
        disposition: str,
    ) -> None:
        entries: list[dict[str, object]] = self.result["acks"]
        if len(entries) >= CAPTURE_FACTS_DEVICE_MAX_EVENT_LOG:
            self.dropped_ack_events += 1
            return
        entries.append(
            {
                "sequence": len(entries) + 1,
                "phase": phase,
                "command": f"0x{frame.command:02X}",
                "state": frame.state,
                "hex": _hex(frame.raw),
                "stream_offset": frame.stream_offset,
                "matched": matched,
                "disposition": disposition,
            }
        )

    def _append_record(
        self,
        frame: _RecordFrame,
        *,
        phase: str,
        accepted: bool,
        disposition: str,
    ) -> None:
        entries: list[dict[str, object]] = self.result["records"]
        if len(entries) >= CAPTURE_FACTS_DEVICE_MAX_EVENT_LOG:
            self.dropped_record_events += 1
            return
        entry = _record_summary(frame.record)
        entry.update(
            {
                "sequence": len(entries) + 1,
                "phase": phase,
                "stream_offset": frame.stream_offset,
                "accepted": accepted,
                "disposition": disposition,
            }
        )
        entries.append(entry)

    def _send(
        self,
        state: str,
        name: str,
        raw: bytes,
        *,
        wait_for: str,
        expected_ack_state: int | None = None,
        cleanup: bool = False,
    ) -> int:
        if len(raw) != CAPTURE_FACTS_COMMAND_SIZE:
            raise CaptureFactsDeviceSessionError(
                "COMMAND_SIZE_INVALID", state, "命令必须恰好十字节"
            )
        self._set_state(state)
        barrier = self.decoder.total_input_bytes
        commands: list[dict[str, object]] = self.result["commands"]
        entry = _command_descriptor(
            len(commands) + 1,
            state,
            name,
            raw,
            wait_for=wait_for,
            expected_ack_state=expected_ack_state,
            cleanup=cleanup,
        )
        entry["stream_barrier"] = barrier
        commands.append(entry)

        self.device_touched = True
        self.write_attempts += 1
        entry["write_attempted"] = True
        try:
            written = self.transport.write(raw)
        except Exception as exc:
            entry["write_result"] = "ERROR"
            raise CaptureFactsDeviceSessionError(
                "TRANSPORT_WRITE_FAILED", state, str(exc)
            ) from exc
        if written is not None and (
            isinstance(written, bool)
            or not isinstance(written, int)
            or written != len(raw)
        ):
            entry["write_result"] = written
            raise CaptureFactsDeviceSessionError(
                "TRANSPORT_SHORT_WRITE",
                state,
                f"期望 {len(raw)} 字节，transport 返回 {written!r}",
            )
        entry["written"] = True
        entry["write_result"] = len(raw) if written is None else written
        self.write_count += 1
        if raw[2] == 0xCC:
            self.result["safety"]["capture_started"] = True
        return barrier

    def _read(self, remaining_ms: int) -> bytes:
        try:
            chunk = self.transport.read(
                CAPTURE_FACTS_DEVICE_READ_CHUNK_BYTES, remaining_ms
            )
        except TimeoutError:
            return b""
        except Exception as exc:
            raise CaptureFactsDeviceSessionError(
                "TRANSPORT_READ_FAILED", "transport.read", str(exc)
            ) from exc
        if chunk is None:
            return b""
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            raise CaptureFactsDeviceSessionError(
                "TRANSPORT_READ_INVALID",
                "transport.read",
                "返回值必须是 bytes-like 或 None",
            )
        return bytes(chunk)

    def _next_event(
        self, deadline: float, timeout_code: str, timeout_path: str
    ) -> _AckFrame | _RecordFrame:
        while True:
            if self.pending:
                return self.pending.popleft()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CaptureFactsDeviceSessionError(
                    timeout_code, timeout_path, "等待设备响应超时"
                )
            remaining_ms = max(1, math.ceil(remaining * 1000.0))
            chunk = self._read(remaining_ms)
            if chunk:
                self.pending.extend(self.decoder.feed(chunk))
                continue
            # transport 可立即返回空；短暂让出执行权，避免零数据忙轮询。
            time.sleep(min(0.001, max(remaining, 0.0)))

    def _wait_ack(
        self,
        command: int,
        expected_state: int | None,
        barrier: int,
        phase: str,
    ) -> _AckFrame:
        deadline = time.monotonic() + self.prepared.ack_timeout_ms / 1000.0
        while True:
            event = self._next_event(deadline, "ACK_TIMEOUT", phase)
            if isinstance(event, _RecordFrame):
                self.stale_records += 1
                disposition = (
                    "PRECOMMAND_RECORD"
                    if event.stream_offset < barrier
                    else "RECORD_WHILE_WAITING_ACK"
                )
                self._append_record(
                    event,
                    phase=phase,
                    accepted=False,
                    disposition=disposition,
                )
                continue
            if event.stream_offset < barrier:
                self._append_ack(
                    event,
                    phase=phase,
                    matched=False,
                    disposition="PRECOMMAND_ACK",
                )
                continue
            if event.command != command:
                self._append_ack(
                    event,
                    phase=phase,
                    matched=False,
                    disposition="UNRELATED_ACK",
                )
                continue
            if expected_state is not None and event.state != expected_state:
                self._append_ack(
                    event,
                    phase=phase,
                    matched=False,
                    disposition="STATE_MISMATCH",
                )
                raise CaptureFactsDeviceSessionError(
                    "ACK_STATE_MISMATCH",
                    phase,
                    f"命令 0x{command:02X} 期望 state={expected_state}，收到 {event.state}",
                )
            self._append_ack(
                event,
                phase=phase,
                matched=True,
                disposition="MATCHED",
            )
            return event

    def _wait_record(
        self, stage_id: int, barrier: int, phase: str
    ) -> CaptureFactsWireRecord:
        deadline = time.monotonic() + self.prepared.stage_timeout_ms / 1000.0
        while True:
            event = self._next_event(deadline, "STAGE_TIMEOUT", phase)
            if isinstance(event, _AckFrame):
                disposition = (
                    "PRECOMMAND_ACK"
                    if event.stream_offset < barrier
                    else "ACK_WHILE_WAITING_TCF1"
                )
                self._append_ack(
                    event,
                    phase=phase,
                    matched=False,
                    disposition=disposition,
                )
                continue

            record = event.record
            if event.stream_offset < barrier:
                disposition = "PRECOMMAND_RECORD"
            elif record.request_id != self.prepared.request_id:
                disposition = "STALE_REQUEST_ID"
            elif int(record.stage_id) != stage_id:
                disposition = "UNEXPECTED_STAGE"
            else:
                self._append_record(
                    event,
                    phase=phase,
                    accepted=True,
                    disposition="MATCHED",
                )
                self.accepted_records.append(record)
                return record
            self.stale_records += 1
            self._append_record(
                event,
                phase=phase,
                accepted=False,
                disposition=disposition,
            )

    def _mark_cleanup_attempt(self, key: str) -> dict[str, object]:
        cleanup: dict[str, object] = self.result["cleanup"]
        slot: dict[str, object] = cleanup[key]
        slot["attempts"] = int(slot["attempts"]) + 1
        cleanup["required"] = True
        cleanup["complete"] = False
        return slot

    def _disable_e9(self, *, fallback: bool) -> None:
        slot = self._mark_cleanup_attempt("e9_disable")
        state = "CLEANUP_DISABLE_E9" if fallback else "DISABLE_E9"
        barrier = self._send(
            state,
            "E9_DISABLE",
            CAPTURE_FACTS_E9_DISABLE_COMMAND,
            wait_for="ACK_E9_STATE_0",
            expected_ack_state=0,
            cleanup=fallback,
        )
        self._wait_ack(0xE9, 0, barrier, state)
        slot["acknowledged"] = True
        slot["last_error"] = None
        self.e9_disabled_confirmed = True

    def _exit_eb(self, *, fallback: bool) -> None:
        slot = self._mark_cleanup_attempt("eb_exit")
        state = "CLEANUP_EXIT_EB" if fallback else "EXIT_EB"
        barrier = self._send(
            state,
            "EB",
            CAPTURE_FACTS_EB_COMMAND,
            wait_for="ACK_EB",
            cleanup=fallback,
        )
        self._wait_ack(0xEB, None, barrier, state)
        slot["acknowledged"] = True
        slot["last_error"] = None
        self.eb_exit_confirmed = True

    def run(self) -> tuple[CaptureFactsWireRecord, ...]:
        barrier = self._send(
            "ENTER_AF",
            "AF",
            CAPTURE_FACTS_AF_COMMAND,
            wait_for="ACK_AF",
        )
        self._wait_ack(0xAF, None, barrier, "ENTER_AF")

        barrier = self._send(
            "ENABLE_E9",
            "E9_ENABLE",
            CAPTURE_FACTS_E9_ENABLE_COMMAND,
            wait_for="ACK_E9_STATE_1",
            expected_ack_state=1,
        )
        self._wait_ack(0xE9, 1, barrier, "ENABLE_E9")

        for stage_id, stage_name in enumerate(_STAGE_NAMES):
            state = f"CC_{stage_name}"
            command = build_capture_facts_cc_command(
                stage_id, self.prepared.request_id
            )
            barrier = self._send(
                state,
                state,
                command,
                wait_for=f"TCF1_{stage_name}",
            )
            # CC 明确不等待十字节 ACK；只有同 request_id、同阶段 TCF1 才推进。
            self._wait_record(stage_id, barrier, state)

        self._disable_e9(fallback=False)
        self._exit_eb(fallback=False)
        self.result["cleanup"]["complete"] = True
        self._set_state("SESSION_CLOSED")
        return tuple(self.accepted_records)

    def best_effort_cleanup(self) -> None:
        cleanup: dict[str, object] = self.result["cleanup"]
        cleanup["fallback_attempted"] = True
        for key, action, code in (
            ("e9_disable", self._disable_e9, "CLEANUP_E9_DISABLE_FAILED"),
            ("eb_exit", self._exit_eb, "CLEANUP_EB_EXIT_FAILED"),
        ):
            try:
                action(fallback=True)
            except CaptureFactsDeviceSessionError as exc:
                slot: dict[str, object] = cleanup[key]
                slot["last_error"] = {
                    "code": exc.code,
                    "path": exc.path,
                    "detail": exc.detail,
                }
                _append_issue(
                    self.result, code, exc.path, exc.detail, fatal=True
                )
            except Exception as exc:
                slot = cleanup[key]
                slot["last_error"] = {
                    "code": code,
                    "path": key,
                    "detail": str(exc),
                }
                _append_issue(
                    self.result, code, key, str(exc), fatal=True
                )
        cleanup["complete"] = (
            self.e9_disabled_confirmed and self.eb_exit_confirmed
        )

    def finish_diagnostics(self) -> None:
        if self.decoder.noise_bytes:
            _append_issue(
                self.result,
                "STREAM_NOISE_DROPPED",
                "transport.read",
                f"已丢弃 {self.decoder.noise_bytes} 字节噪声",
                fatal=False,
            )
        if self.decoder.buffered_bytes:
            _append_issue(
                self.result,
                "STREAM_PARTIAL_TAIL_IGNORED",
                "transport.read",
                f"会话结束时保留 {self.decoder.buffered_bytes} 字节不完整尾部",
                fatal=False,
            )
        if self.dropped_ack_events or self.dropped_record_events:
            _append_issue(
                self.result,
                "EVENT_LOG_TRUNCATED",
                "result",
                f"省略 ACK {self.dropped_ack_events} 条、TCF1 {self.dropped_record_events} 条",
                fatal=False,
            )

        safety: dict[str, object] = self.result["safety"]
        safety.update(
            {
                "zero_write": self.write_attempts == 0,
                "device_write_attempted": self.device_touched,
                "command_write_attempts": self.write_attempts,
                "command_write_count": self.write_count,
                "input_bytes": self.decoder.total_input_bytes,
                "input_within_limit": (
                    self.decoder.total_input_bytes
                    <= CAPTURE_FACTS_DEVICE_MAX_INPUT_BYTES
                ),
                "noise_bytes_discarded": self.decoder.noise_bytes,
                "stale_records_ignored": self.stale_records,
                "e9_disabled_confirmed": self.e9_disabled_confirmed,
                "eb_exit_confirmed": self.eb_exit_confirmed,
                "cleanup_complete": bool(
                    self.result["cleanup"]["complete"]
                ),
                "device_left_safe": (
                    not self.device_touched
                    or bool(self.result["cleanup"]["complete"])
                ),
            }
        )


def _capture_facts_summary(
    result: CaptureFactsImportResult,
) -> dict[str, object]:
    artifact = result.artifact
    artifact_summary: dict[str, object] | None = None
    if artifact is not None:
        built = artifact.adaptation.built
        bundle = None if built is None else built.bundle
        artifact_summary = {
            "schema_version": artifact.schema_version,
            "platform": artifact.platform,
            "request_id": artifact.request_id,
            "boot_session_id": artifact.boot_session_id.hex().upper(),
            "record_crc32s": [
                f"{value:08X}" for value in artifact.record_crc32s
            ],
            "adaptation_status": artifact.adaptation.status,
            "bundle": (
                None
                if bundle is None
                else {
                    "schema_version": bundle.schema_version,
                    "truth_group_id": bundle.truth_group_id,
                    "dataset_role": bundle.dataset_role.value,
                    "profile_hash": bundle.profile_hash,
                    "bundle_status": bundle.bundle_status.value,
                }
            ),
        }
    return {
        "status": result.status,
        "ready": result.ready,
        "issues": [
            {"code": item.code, "path": item.path, "detail": item.detail}
            for item in result.issues
        ],
        "record_count": len(result.records),
        "artifact": artifact_summary,
    }


def _apply_prepared(
    result: dict[str, Any], prepared: _PreparedRequest
) -> None:
    result["request_id"] = prepared.request_id
    result["timeouts"] = {
        "ack_timeout_ms": prepared.ack_timeout_ms,
        "stage_timeout_ms": prepared.stage_timeout_ms,
    }
    safety: dict[str, object] = result["safety"]
    safety["authorization_present"] = prepared.authorization_present
    safety["authorization_granted"] = prepared.authorization_granted


def plan_capture_facts_device_session(
    request: str | bytes | bytearray | Mapping[str, object],
) -> dict[str, Any]:
    """只读校验请求并返回精确命令计划；本函数没有 transport 参数且零写。"""

    result = _base_result(
        CAPTURE_FACTS_DEVICE_SESSION_PLAN_OPERATION, read_only=True
    )
    try:
        prepared = _prepare_request(request, execution=False)
        _apply_prepared(result, prepared)
        result["commands"] = _planned_commands(prepared.request_id)
        result["success"] = True
        result["status"] = "PLAN_READY_READ_ONLY"
        result["state"] = "PLAN_READY"
    except CaptureFactsDeviceSessionError as exc:
        result["status"] = "PLAN_REJECTED"
        result["state"] = "PLAN_REJECTED"
        _append_issue(result, exc.code, exc.path, exc.detail, fatal=True)
    except Exception as exc:
        result["status"] = "PLAN_REJECTED"
        result["state"] = "PLAN_REJECTED"
        _append_issue(
            result, "PLAN_INTERNAL_ERROR", "plan", str(exc), fatal=True
        )
    return result


def execute_capture_facts_device_session(
    request: str | bytes | bytearray | Mapping[str, object],
    transport: CaptureFactsDeviceTransport | None = None,
    *,
    ready_handler: Callable[[CaptureFactsImportResult], Mapping[str, object]] | None = None,
) -> dict[str, Any]:
    """经显式授权执行一个严格、独占的 S0/S1/S2 设备会话。"""

    result = _base_result(
        CAPTURE_FACTS_DEVICE_SESSION_EXECUTE_OPERATION, read_only=False
    )
    try:
        prepared = _prepare_request(request, execution=True)
        _apply_prepared(result, prepared)
    except CaptureFactsDeviceSessionError as exc:
        result["status"] = (
            "AUTHORIZATION_REFUSED"
            if exc.code in {"AUTHORIZATION_REQUIRED", "AUTHORIZATION_DENIED"}
            else "REQUEST_REJECTED"
        )
        result["state"] = "REFUSED_BEFORE_WRITE"
        _append_issue(result, exc.code, exc.path, exc.detail, fatal=True)
        return result
    except Exception as exc:
        result["status"] = "REQUEST_REJECTED"
        result["state"] = "REFUSED_BEFORE_WRITE"
        _append_issue(
            result, "REQUEST_INTERNAL_ERROR", "request", str(exc), fatal=True
        )
        return result

    if transport is None or not callable(getattr(transport, "write", None)) or not callable(
        getattr(transport, "read", None)
    ):
        result["status"] = "TRANSPORT_REJECTED"
        result["state"] = "REFUSED_BEFORE_WRITE"
        _append_issue(
            result,
            "TRANSPORT_REQUIRED",
            "transport",
            "必须注入 write(bytes) 与 read(max_bytes, timeout_ms)",
            fatal=True,
        )
        return result

    if not _SESSION_LOCK.acquire(blocking=False):
        result["status"] = "SESSION_BUSY"
        result["state"] = "REFUSED_BEFORE_WRITE"
        _append_issue(
            result,
            "SESSION_BUSY",
            "device_session",
            "同一进程已有 CaptureFacts 设备会话运行",
            fatal=True,
        )
        return result

    result["safety"]["single_session_lock_acquired"] = True
    runner = _SessionRunner(prepared, transport, result)
    runtime_error: CaptureFactsDeviceSessionError | None = None
    imported: CaptureFactsImportResult | None = None
    try:
        records = runner.run()
        try:
            imported = import_capture_facts_records(
                prepared.context,
                records,
                expected_request_id=prepared.request_id,
            )
        except Exception as exc:
            raise CaptureFactsDeviceSessionError(
                "STRICT_THREE_STAGE_MERGE_FAILED",
                "capture_facts",
                str(exc),
            ) from exc
        result["capture_facts"] = _capture_facts_summary(imported)
        result["safety"]["strict_three_stage_ready"] = imported.ready
        if imported.ready:
            result["success"] = True
            result["status"] = "READY"
            result["state"] = "COMPLETE"
        else:
            result["status"] = imported.status
            result["state"] = "STRICT_MERGE_BLOCKED"
            _append_issue(
                result,
                "STRICT_THREE_STAGE_BLOCKED",
                "capture_facts",
                "现有严格三段汇合拒绝本次设备事实",
                fatal=True,
            )
            for issue in imported.issues:
                _append_issue(
                    result, issue.code, issue.path, issue.detail, fatal=True
                )
    except CaptureFactsDeviceSessionError as exc:
        runtime_error = exc
        result["failed_state"] = result["state"]
        result["status"] = "SESSION_FAILED"
        _append_issue(result, exc.code, exc.path, exc.detail, fatal=True)
    except Exception as exc:
        runtime_error = CaptureFactsDeviceSessionError(
            "SESSION_INTERNAL_ERROR", str(result["state"]), str(exc)
        )
        result["failed_state"] = result["state"]
        result["status"] = "SESSION_FAILED"
        _append_issue(
            result,
            runtime_error.code,
            runtime_error.path,
            runtime_error.detail,
            fatal=True,
        )
    finally:
        if runtime_error is not None and runner.device_touched:
            # 任一运行期异常都再次独立尝试 E9 关闭与 EB 退出；两步互不短路。
            runner.best_effort_cleanup()
            result["state"] = (
                "FAILED_CLOSED"
                if result["cleanup"]["complete"]
                else "FAILED_CLEANUP_INCOMPLETE"
            )
        runner.finish_diagnostics()
        _SESSION_LOCK.release()
        result["safety"]["single_session_lock_released"] = True

    # 设备已经安全退出且三段严格汇合成功后，才允许责任层处理可选的原子入库。
    # 默认调用不传 handler，保持现有单组三段接口零数据库写入。
    if result.get("success") is True and imported is not None and ready_handler is not None:
        try:
            write_result = ready_handler(imported)
            if not isinstance(write_result, Mapping) or write_result.get("success") is not True:
                raise RuntimeError("原子入库责任层未返回 success=true")
            result["database_write"] = dict(write_result)
            result["production_database_written"] = bool(
                write_result.get("production_database_written")
            )
            if not result["production_database_written"]:
                raise RuntimeError("三段事实未写入显式调试会话")
        except Exception as exc:
            result["success"] = False
            result["status"] = "DATABASE_WRITE_FAILED"
            result["state"] = "FAILED_CLOSED_AFTER_CAPTURE"
            _append_issue(
                result, "DEBUG_SESSION_ATOMIC_WRITE_FAILED",
                "ready_handler", str(exc), fatal=True,
            )

    return result


class CaptureFactsDeviceSessionService:
    """可选的轻量门面；transport 仍由调用方创建并拥有。"""

    def __init__(self, transport: CaptureFactsDeviceTransport | None = None) -> None:
        self.transport = transport

    def plan(
        self, request: str | bytes | bytearray | Mapping[str, object]
    ) -> dict[str, Any]:
        return plan_capture_facts_device_session(request)

    def execute(
        self,
        request: str | bytes | bytearray | Mapping[str, object],
        transport: CaptureFactsDeviceTransport | None = None,
    ) -> dict[str, Any]:
        return execute_capture_facts_device_session(
            request, self.transport if transport is None else transport
        )


# 兼容调用方偏好的 build/run 动词，不引入第二套实现。
build_capture_facts_device_session_plan = plan_capture_facts_device_session
run_capture_facts_device_session = execute_capture_facts_device_session


__all__ = [
    "AF_COMMAND",
    "CAPTURE_FACTS_ACK_TIMEOUT_MAX_MS",
    "CAPTURE_FACTS_ACK_TIMEOUT_MIN_MS",
    "CAPTURE_FACTS_AF_COMMAND",
    "CAPTURE_FACTS_COMMAND_SIZE",
    "CAPTURE_FACTS_DEVICE_MAX_INPUT_BYTES",
    "CAPTURE_FACTS_DEVICE_MAX_REQUEST_BYTES",
    "CAPTURE_FACTS_DEVICE_READ_CHUNK_BYTES",
    "CAPTURE_FACTS_DEVICE_SESSION_CONFIRMATION",
    "CAPTURE_FACTS_DEVICE_SESSION_EXECUTE_OPERATION",
    "CAPTURE_FACTS_DEVICE_SESSION_PLAN_OPERATION",
    "CAPTURE_FACTS_DEVICE_SESSION_SCHEMA_VERSION",
    "CAPTURE_FACTS_E9_DISABLE_COMMAND",
    "CAPTURE_FACTS_E9_ENABLE_COMMAND",
    "CAPTURE_FACTS_E9_QUERY_COMMAND",
    "CAPTURE_FACTS_EB_COMMAND",
    "CAPTURE_FACTS_STAGE_TIMEOUT_MAX_MS",
    "CAPTURE_FACTS_STAGE_TIMEOUT_MIN_MS",
    "CaptureFactsDeviceSessionError",
    "CaptureFactsDeviceSessionService",
    "CaptureFactsDeviceTransport",
    "E9_DISABLE_COMMAND",
    "E9_ENABLE_COMMAND",
    "E9_QUERY_COMMAND",
    "EB_COMMAND",
    "build_capture_facts_cc_command",
    "build_capture_facts_device_session_plan",
    "build_capture_facts_e9_command",
    "execute_capture_facts_device_session",
    "plan_capture_facts_device_session",
    "run_capture_facts_device_session",
]
