"""CaptureFacts Wire v1（TCF1）的严格增量解码。

本模块逐字段实现共享 C99 线协议，不把字节流强转成本机结构体。TCF1 使用
164 字节小端固定头、U16 小端样本负载和 4 字节尾校验；样本载荷、固定头、
完整记录分别有独立 CRC-32/ISO-HDLC。解析只消费内存字节，不连接设备或数据库。
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Iterable, Mapping, Sequence


TCF1_MAGIC = b"TCF1"
TCF1_SCHEMA_VERSION = 1
TCF1_HEADER_SIZE = 164
TCF1_TRAILER_SIZE = 4
TCF1_MAX_SAMPLE_WORDS = 2702
TCF1_MAX_RECORD_SIZE = TCF1_HEADER_SIZE + TCF1_MAX_SAMPLE_WORDS * 2 + TCF1_TRAILER_SIZE

# 与 tof_capture_facts_wire.h 的冻结偏移逐项一致。
OFFSET_MAGIC = 0
OFFSET_SCHEMA = 4
OFFSET_HEADER_SIZE = 6
OFFSET_TOTAL_SIZE = 8
OFFSET_VALID_FIELDS = 12
OFFSET_CAPTURE_SEQUENCE = 16
OFFSET_REQUEST_ID = 20
OFFSET_PRODUCT_MODE = 24
OFFSET_STAGE_ID = 25
OFFSET_WAVEFORM_SEMANTICS = 26
OFFSET_METADATA_LAYOUT = 27
OFFSET_SAMPLE_WORD_COUNT = 28
OFFSET_METADATA_PREFIX_WORDS = 32
OFFSET_RESERVED = 34
OFFSET_ACTUAL_ACCUMULATION = 36
OFFSET_ACTUAL_FREQUENCY_HZ = 40
OFFSET_FREQUENCY_CONTROL_CODE = 44
OFFSET_LD_FEEDBACK_MV = 48
OFFSET_APD_FEEDBACK_MV = 52
OFFSET_TEMPERATURE_MDEG_C = 56
OFFSET_SAMPLE_WINDOW_START_BINS = 60
OFFSET_PHYSICAL_BIN_OFFSET_Q16 = 64
OFFSET_DELAY_Q16_BINS = 68
OFFSET_ACQUISITION_FLAGS = 72
OFFSET_SAMPLE_PAYLOAD_CRC32 = 76
OFFSET_STAGE_CONFIG_HASH = 80
OFFSET_FIRMWARE_BUILD_HASH = 112
OFFSET_BOOT_SESSION_ID = 144
OFFSET_HEADER_CRC32 = 160

VALID_STAGE = 1 << 0
VALID_SEMANTICS = 1 << 1
VALID_METADATA = 1 << 2
VALID_SAMPLE_WORDS = 1 << 3
VALID_SAMPLE_COUNT = 1 << 4
VALID_ACTUAL_ACCUMULATION = 1 << 5
VALID_ACTUAL_FREQUENCY_HZ = 1 << 6
VALID_FREQUENCY_CONTROL_CODE = 1 << 7
VALID_LD_FEEDBACK_MV = 1 << 8
VALID_APD_FEEDBACK_MV = 1 << 9
VALID_TEMPERATURE_MDEG_C = 1 << 10
VALID_SAMPLE_WINDOW_START_BINS = 1 << 11
VALID_PHYSICAL_BIN_OFFSET_Q16 = 1 << 12
VALID_DELAY_Q16_BINS = 1 << 13
VALID_ACQUISITION_FLAGS = 1 << 14
VALID_STAGE_CONFIG_HASH = 1 << 15
VALID_REQUEST_ID = 1 << 16
VALID_FIRMWARE_BUILD_HASH = 1 << 17
VALID_BOOT_SESSION_ID = 1 << 18
VALID_ACQUISITION_COMPLETE = 1 << 19
VALID_KNOWN_MASK = 0x000FFFFF
VALID_REQUIRED_MASK = 0x0008001F

# 与 C 头中的长名称同时导出，避免上层重复维护位值。
TOF_CAPTURE_FACTS_WIRE_VALID_STAGE = VALID_STAGE
TOF_CAPTURE_FACTS_WIRE_VALID_SEMANTICS = VALID_SEMANTICS
TOF_CAPTURE_FACTS_WIRE_VALID_METADATA = VALID_METADATA
TOF_CAPTURE_FACTS_WIRE_VALID_SAMPLE_WORDS = VALID_SAMPLE_WORDS
TOF_CAPTURE_FACTS_WIRE_VALID_SAMPLE_COUNT = VALID_SAMPLE_COUNT
TOF_CAPTURE_FACTS_WIRE_VALID_ACTUAL_ACC = VALID_ACTUAL_ACCUMULATION
TOF_CAPTURE_FACTS_WIRE_VALID_ACTUAL_HZ = VALID_ACTUAL_FREQUENCY_HZ
TOF_CAPTURE_FACTS_WIRE_VALID_CONTROL_CODE = VALID_FREQUENCY_CONTROL_CODE
TOF_CAPTURE_FACTS_WIRE_VALID_LD_FEEDBACK = VALID_LD_FEEDBACK_MV
TOF_CAPTURE_FACTS_WIRE_VALID_APD_FEEDBACK = VALID_APD_FEEDBACK_MV
TOF_CAPTURE_FACTS_WIRE_VALID_TEMPERATURE = VALID_TEMPERATURE_MDEG_C
TOF_CAPTURE_FACTS_WIRE_VALID_WINDOW = VALID_SAMPLE_WINDOW_START_BINS
TOF_CAPTURE_FACTS_WIRE_VALID_PHYSICAL_OFFSET = VALID_PHYSICAL_BIN_OFFSET_Q16
TOF_CAPTURE_FACTS_WIRE_VALID_DELAY = VALID_DELAY_Q16_BINS
TOF_CAPTURE_FACTS_WIRE_VALID_ACQUISITION_FLAGS = VALID_ACQUISITION_FLAGS
TOF_CAPTURE_FACTS_WIRE_VALID_STAGE_CONFIG_HASH = VALID_STAGE_CONFIG_HASH
TOF_CAPTURE_FACTS_WIRE_VALID_REQUEST_ID = VALID_REQUEST_ID
TOF_CAPTURE_FACTS_WIRE_VALID_FIRMWARE_HASH = VALID_FIRMWARE_BUILD_HASH
TOF_CAPTURE_FACTS_WIRE_VALID_BOOT_SESSION_ID = VALID_BOOT_SESSION_ID
TOF_CAPTURE_FACTS_WIRE_VALID_ACQUISITION_COMPLETE = VALID_ACQUISITION_COMPLETE
TOF_CAPTURE_FACTS_WIRE_VALID_KNOWN_MASK = VALID_KNOWN_MASK
TOF_CAPTURE_FACTS_WIRE_VALID_REQUIRED_MASK = VALID_REQUIRED_MASK


class CaptureFactsProductMode(IntEnum):
    I2_FREQUENCY_TUNED = 1
    J58_VOLTAGE_TUNED = 2


class CaptureFactsStageId(IntEnum):
    S0 = 0
    S1 = 1
    S2 = 2


class CaptureFactsWaveformSemantics(IntEnum):
    RAW_SUM = 1
    PER_SHOT_AVERAGE = 2
    FPGA_SNAPSHOT = 3


class CaptureFactsMetadataLayout(IntEnum):
    NONE = 0
    FREQ_CONTROL_AND_ACCUMULATION = 1


class CaptureFactsWireError(ValueError):
    """TCF1 布局、字段、长度或 CRC 失败；错误后不得使用该记录。"""

    def __init__(self, code: str, detail: str, *, offset: int = 0) -> None:
        super().__init__(f"{code}@{offset}: {detail}")
        self.code = code
        self.detail = detail
        self.offset = offset


def _crc32(raw: bytes | bytearray | memoryview) -> int:
    return zlib.crc32(raw) & 0xFFFFFFFF


def _u16(raw: bytes, offset: int) -> int:
    return struct.unpack_from("<H", raw, offset)[0]


def _u32(raw: bytes, offset: int) -> int:
    return struct.unpack_from("<I", raw, offset)[0]


def _i32(raw: bytes, offset: int) -> int:
    return struct.unpack_from("<i", raw, offset)[0]


def _require_plain_int(name: str, value: object, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise CaptureFactsWireError(
            "INVALID_FIELD", f"{name} 必须位于 {minimum}..{maximum}"
        )
    return value


def _identity_bytes(name: str, value: object, size: int) -> bytes:
    if isinstance(value, str):
        text = value.strip()
        if len(text) != size * 2:
            raise CaptureFactsWireError("INVALID_FIELD", f"{name} 十六进制长度错误")
        try:
            value = bytes.fromhex(text)
        except ValueError as exc:
            raise CaptureFactsWireError("INVALID_FIELD", f"{name} 不是十六进制") from exc
    if not isinstance(value, (bytes, bytearray, memoryview)) or len(value) != size:
        raise CaptureFactsWireError("INVALID_FIELD", f"{name} 必须是 {size} 字节")
    return bytes(value)


@dataclass(frozen=True, slots=True)
class CaptureFactsWireRecord:
    """通过全部线协议门禁后的不可变单段事实记录。"""

    schema_version: int
    total_size: int
    valid_fields: int
    capture_sequence: int
    request_id: int
    product_mode: CaptureFactsProductMode
    stage_id: CaptureFactsStageId
    waveform_semantics: CaptureFactsWaveformSemantics
    metadata_layout: CaptureFactsMetadataLayout
    sample_word_count: int
    metadata_prefix_words: int
    actual_accumulation: int
    actual_frequency_hz: int
    actual_frequency_control_code: int
    ld_feedback_mv: int
    apd_feedback_mv: int
    temperature_mdeg_c: int
    sample_window_start_bins: int
    physical_bin_offset_q16: int
    delay_q16_bins: int
    acquisition_flags: int
    stage_config_hash: bytes
    firmware_build_hash: bytes
    boot_session_id: bytes
    sample_words: tuple[int, ...]
    sample_payload_crc32: int
    header_crc32: int
    record_crc32: int

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "product_mode", CaptureFactsProductMode(self.product_mode))
            object.__setattr__(self, "stage_id", CaptureFactsStageId(self.stage_id))
            object.__setattr__(
                self, "waveform_semantics", CaptureFactsWaveformSemantics(self.waveform_semantics)
            )
            object.__setattr__(self, "metadata_layout", CaptureFactsMetadataLayout(self.metadata_layout))
        except (TypeError, ValueError) as exc:
            raise CaptureFactsWireError("INVALID_FIELD", f"非法枚举：{exc}") from exc
        object.__setattr__(self, "stage_config_hash", _identity_bytes("stage_config_hash", self.stage_config_hash, 32))
        object.__setattr__(self, "firmware_build_hash", _identity_bytes("firmware_build_hash", self.firmware_build_hash, 32))
        object.__setattr__(self, "boot_session_id", _identity_bytes("boot_session_id", self.boot_session_id, 16))
        samples = tuple(self.sample_words)
        for index, value in enumerate(samples):
            _require_plain_int(f"sample_words[{index}]", value, 0, 0xFFFF)
        object.__setattr__(self, "sample_words", samples)
        if self.schema_version != TCF1_SCHEMA_VERSION:
            raise CaptureFactsWireError("SCHEMA_MISMATCH", str(self.schema_version))
        if self.sample_word_count != len(samples) or not 1 <= len(samples) <= TCF1_MAX_SAMPLE_WORDS:
            raise CaptureFactsWireError("INVALID_SAMPLE_COUNT", str(self.sample_word_count))
        expected_size = TCF1_HEADER_SIZE + len(samples) * 2 + TCF1_TRAILER_SIZE
        if self.total_size != expected_size:
            raise CaptureFactsWireError("SIZE_MISMATCH", f"{self.total_size}!={expected_size}")
        _validate_scalar_contract(self)

    @property
    def stage_name(self) -> str:
        return self.stage_id.name

    @property
    def platform(self) -> str:
        return "i2" if self.product_mode is CaptureFactsProductMode.I2_FREQUENCY_TUNED else "J58"

    @property
    def payload_crc32(self) -> int:
        return self.sample_payload_crc32

    @property
    def stage_config_hash_hex(self) -> str:
        return self.stage_config_hash.hex().upper()

    @property
    def firmware_build_hash_hex(self) -> str:
        return self.firmware_build_hash.hex().upper()

    @property
    def boot_session_id_hex(self) -> str:
        return self.boot_session_id.hex().upper()

    @property
    def acquisition_complete(self) -> bool:
        return self.has(VALID_ACQUISITION_COMPLETE)

    def has(self, valid_bit: int) -> bool:
        return (self.valid_fields & valid_bit) != 0


CaptureFactsRecord = CaptureFactsWireRecord


_OPTIONAL_SCALARS = (
    (VALID_REQUEST_ID, "request_id"),
    (VALID_ACTUAL_ACCUMULATION, "actual_accumulation"),
    (VALID_ACTUAL_FREQUENCY_HZ, "actual_frequency_hz"),
    (VALID_FREQUENCY_CONTROL_CODE, "actual_frequency_control_code"),
    (VALID_LD_FEEDBACK_MV, "ld_feedback_mv"),
    (VALID_APD_FEEDBACK_MV, "apd_feedback_mv"),
    (VALID_TEMPERATURE_MDEG_C, "temperature_mdeg_c"),
    (VALID_SAMPLE_WINDOW_START_BINS, "sample_window_start_bins"),
    (VALID_PHYSICAL_BIN_OFFSET_Q16, "physical_bin_offset_q16"),
    (VALID_DELAY_Q16_BINS, "delay_q16_bins"),
    (VALID_ACQUISITION_FLAGS, "acquisition_flags"),
)


def _validate_scalar_contract(record: CaptureFactsWireRecord) -> None:
    if record.valid_fields & ~VALID_KNOWN_MASK:
        raise CaptureFactsWireError("UNKNOWN_VALID_FIELDS", f"0x{record.valid_fields:08X}")
    if record.valid_fields & VALID_REQUIRED_MASK != VALID_REQUIRED_MASK:
        raise CaptureFactsWireError("REQUIRED_FIELDS_MISSING", f"0x{record.valid_fields:08X}")
    _require_plain_int("capture_sequence", record.capture_sequence, 1, 0xFFFFFFFF)
    _require_plain_int("valid_fields", record.valid_fields, 0, 0xFFFFFFFF)
    for name in (
        "request_id", "actual_accumulation", "actual_frequency_hz",
        "actual_frequency_control_code", "ld_feedback_mv", "apd_feedback_mv",
        "acquisition_flags", "sample_payload_crc32", "header_crc32", "record_crc32",
    ):
        _require_plain_int(name, getattr(record, name), 0, 0xFFFFFFFF)
    for name in (
        "temperature_mdeg_c", "sample_window_start_bins",
        "physical_bin_offset_q16", "delay_q16_bins",
    ):
        _require_plain_int(name, getattr(record, name), -0x80000000, 0x7FFFFFFF)
    for bit, name in _OPTIONAL_SCALARS:
        if not record.has(bit) and getattr(record, name) != 0:
            raise CaptureFactsWireError("OPTIONAL_FIELD_NOT_ZERO", name)
    identities = (
        (VALID_STAGE_CONFIG_HASH, "stage_config_hash"),
        (VALID_FIRMWARE_BUILD_HASH, "firmware_build_hash"),
        (VALID_BOOT_SESSION_ID, "boot_session_id"),
    )
    for bit, name in identities:
        value = getattr(record, name)
        if record.has(bit):
            if not any(value):
                raise CaptureFactsWireError("IDENTITY_ALL_ZERO", name)
        elif any(value):
            raise CaptureFactsWireError("OPTIONAL_FIELD_NOT_ZERO", name)
    expected_prefix = (
        0 if record.metadata_layout is CaptureFactsMetadataLayout.NONE else 2
    )
    if record.metadata_prefix_words != expected_prefix:
        raise CaptureFactsWireError(
            "INVALID_METADATA_PREFIX",
            f"layout={record.metadata_layout.name},prefix={record.metadata_prefix_words}",
        )


def _parse_header(header: bytes, *, offset: int = 0) -> dict[str, object]:
    if len(header) != TCF1_HEADER_SIZE:
        raise CaptureFactsWireError("TRUNCATED_HEADER", str(len(header)), offset=offset)
    if header[:4] != TCF1_MAGIC:
        raise CaptureFactsWireError("BAD_MAGIC", repr(header[:4]), offset=offset)
    schema = _u16(header, OFFSET_SCHEMA)
    if schema != TCF1_SCHEMA_VERSION:
        raise CaptureFactsWireError("SCHEMA_MISMATCH", str(schema), offset=offset)
    header_size = _u16(header, OFFSET_HEADER_SIZE)
    if header_size != TCF1_HEADER_SIZE:
        raise CaptureFactsWireError("HEADER_SIZE_MISMATCH", str(header_size), offset=offset)
    declared_header_crc = _u32(header, OFFSET_HEADER_CRC32)
    actual_header_crc = _crc32(header[:OFFSET_HEADER_CRC32])
    if declared_header_crc != actual_header_crc:
        raise CaptureFactsWireError(
            "HEADER_CRC_MISMATCH",
            f"{declared_header_crc:08X}!={actual_header_crc:08X}",
            offset=offset,
        )
    sample_count = _u32(header, OFFSET_SAMPLE_WORD_COUNT)
    if not 1 <= sample_count <= TCF1_MAX_SAMPLE_WORDS:
        raise CaptureFactsWireError("INVALID_SAMPLE_COUNT", str(sample_count), offset=offset)
    total_size = _u32(header, OFFSET_TOTAL_SIZE)
    expected_size = TCF1_HEADER_SIZE + sample_count * 2 + TCF1_TRAILER_SIZE
    if total_size != expected_size or total_size > TCF1_MAX_RECORD_SIZE:
        raise CaptureFactsWireError(
            "SIZE_MISMATCH", f"{total_size}!={expected_size}", offset=offset
        )
    if _u16(header, OFFSET_RESERVED) != 0:
        raise CaptureFactsWireError("RESERVED_NOT_ZERO", "offset 34", offset=offset)
    try:
        product_mode = CaptureFactsProductMode(header[OFFSET_PRODUCT_MODE])
        stage_id = CaptureFactsStageId(header[OFFSET_STAGE_ID])
        semantics = CaptureFactsWaveformSemantics(header[OFFSET_WAVEFORM_SEMANTICS])
        metadata_layout = CaptureFactsMetadataLayout(header[OFFSET_METADATA_LAYOUT])
    except ValueError as exc:
        raise CaptureFactsWireError("INVALID_ENUM", str(exc), offset=offset) from exc
    return {
        "schema_version": schema,
        "total_size": total_size,
        "valid_fields": _u32(header, OFFSET_VALID_FIELDS),
        "capture_sequence": _u32(header, OFFSET_CAPTURE_SEQUENCE),
        "request_id": _u32(header, OFFSET_REQUEST_ID),
        "product_mode": product_mode,
        "stage_id": stage_id,
        "waveform_semantics": semantics,
        "metadata_layout": metadata_layout,
        "sample_word_count": sample_count,
        "metadata_prefix_words": _u16(header, OFFSET_METADATA_PREFIX_WORDS),
        "actual_accumulation": _u32(header, OFFSET_ACTUAL_ACCUMULATION),
        "actual_frequency_hz": _u32(header, OFFSET_ACTUAL_FREQUENCY_HZ),
        "actual_frequency_control_code": _u32(header, OFFSET_FREQUENCY_CONTROL_CODE),
        "ld_feedback_mv": _u32(header, OFFSET_LD_FEEDBACK_MV),
        "apd_feedback_mv": _u32(header, OFFSET_APD_FEEDBACK_MV),
        "temperature_mdeg_c": _i32(header, OFFSET_TEMPERATURE_MDEG_C),
        "sample_window_start_bins": _i32(header, OFFSET_SAMPLE_WINDOW_START_BINS),
        "physical_bin_offset_q16": _i32(header, OFFSET_PHYSICAL_BIN_OFFSET_Q16),
        "delay_q16_bins": _i32(header, OFFSET_DELAY_Q16_BINS),
        "acquisition_flags": _u32(header, OFFSET_ACQUISITION_FLAGS),
        "sample_payload_crc32": _u32(header, OFFSET_SAMPLE_PAYLOAD_CRC32),
        "stage_config_hash": header[OFFSET_STAGE_CONFIG_HASH:OFFSET_FIRMWARE_BUILD_HASH],
        "firmware_build_hash": header[OFFSET_FIRMWARE_BUILD_HASH:OFFSET_BOOT_SESSION_ID],
        "boot_session_id": header[OFFSET_BOOT_SESSION_ID:OFFSET_HEADER_CRC32],
        "header_crc32": declared_header_crc,
    }


def decode_capture_facts_record(raw: bytes | bytearray | memoryview) -> CaptureFactsWireRecord:
    """解码恰好一条记录；截断和尾随字节均失败关闭。"""

    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise TypeError("raw 必须是 bytes-like")
    data = bytes(raw)
    if len(data) < TCF1_HEADER_SIZE:
        raise CaptureFactsWireError("TRUNCATED_HEADER", str(len(data)))
    fields = _parse_header(data[:TCF1_HEADER_SIZE])
    total_size = int(fields["total_size"])
    if len(data) != total_size:
        code = "TRUNCATED_RECORD" if len(data) < total_size else "TRAILING_BYTES"
        raise CaptureFactsWireError(code, f"声明 {total_size}，收到 {len(data)}")
    payload_end = total_size - TCF1_TRAILER_SIZE
    payload = data[TCF1_HEADER_SIZE:payload_end]
    declared_payload_crc = int(fields["sample_payload_crc32"])
    actual_payload_crc = _crc32(payload)
    if declared_payload_crc != actual_payload_crc:
        raise CaptureFactsWireError(
            "PAYLOAD_CRC_MISMATCH",
            f"{declared_payload_crc:08X}!={actual_payload_crc:08X}",
        )
    declared_record_crc = _u32(data, payload_end)
    actual_record_crc = _crc32(data[:payload_end])
    if declared_record_crc != actual_record_crc:
        raise CaptureFactsWireError(
            "RECORD_CRC_MISMATCH",
            f"{declared_record_crc:08X}!={actual_record_crc:08X}",
        )
    sample_count = int(fields["sample_word_count"])
    samples = struct.unpack(f"<{sample_count}H", payload)
    return CaptureFactsWireRecord(
        **fields, sample_words=tuple(samples), record_crc32=declared_record_crc
    )


decode_tcf1_record = decode_capture_facts_record


@dataclass(slots=True)
class CaptureFactsIncrementalParser:
    """接受任意分块的 TCF1 流；首次错误后必须 reset 才能复用。"""

    _buffer: bytearray = field(default_factory=bytearray, init=False, repr=False)
    _stream_offset: int = field(default=0, init=False)
    _failed: bool = field(default=False, init=False, repr=False)

    @property
    def buffered_bytes(self) -> int:
        return len(self._buffer)

    @property
    def stream_offset(self) -> int:
        return self._stream_offset

    def reset(self) -> None:
        self._buffer.clear()
        self._stream_offset = 0
        self._failed = False

    def feed(self, chunk: bytes | bytearray | memoryview) -> tuple[CaptureFactsWireRecord, ...]:
        if self._failed:
            raise CaptureFactsWireError(
                "PARSER_FAILED", "请先 reset", offset=self._stream_offset
            )
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            raise TypeError("chunk 必须是 bytes-like")
        self._buffer.extend(chunk)
        result: list[CaptureFactsWireRecord] = []
        try:
            while len(self._buffer) >= TCF1_HEADER_SIZE:
                fields = _parse_header(
                    bytes(self._buffer[:TCF1_HEADER_SIZE]), offset=self._stream_offset
                )
                total_size = int(fields["total_size"])
                if len(self._buffer) < total_size:
                    break
                record = decode_capture_facts_record(bytes(self._buffer[:total_size]))
                del self._buffer[:total_size]
                self._stream_offset += total_size
                result.append(record)
        except CaptureFactsWireError as exc:
            self._failed = True
            if exc.offset == 0 and self._stream_offset:
                raise CaptureFactsWireError(exc.code, exc.detail, offset=self._stream_offset) from exc
            raise
        return tuple(result)

    def finalize(self) -> tuple[CaptureFactsWireRecord, ...]:
        records = self.feed(b"")
        if self._buffer:
            self._failed = True
            code = "TRUNCATED_HEADER" if len(self._buffer) < TCF1_HEADER_SIZE else "TRUNCATED_RECORD"
            raise CaptureFactsWireError(
                code, f"尾部剩余 {len(self._buffer)} 字节", offset=self._stream_offset
            )
        return records


TCF1IncrementalParser = CaptureFactsIncrementalParser
CaptureFactsWireParser = CaptureFactsIncrementalParser


def parse_capture_facts_wire(
    chunks: bytes | bytearray | memoryview | Iterable[bytes | bytearray | memoryview],
) -> tuple[CaptureFactsWireRecord, ...]:
    parser = CaptureFactsIncrementalParser()
    records: list[CaptureFactsWireRecord] = []
    source = (chunks,) if isinstance(chunks, (bytes, bytearray, memoryview)) else chunks
    for chunk in source:
        records.extend(parser.feed(chunk))
    records.extend(parser.finalize())
    return tuple(records)


parse_tcf1_stream = parse_capture_facts_wire


_ENCODE_FIELDS = frozenset(
    {
        "valid_fields", "capture_sequence", "request_id", "product_mode",
        "stage_id", "waveform_semantics", "metadata_layout",
        "metadata_prefix_words", "actual_accumulation", "actual_frequency_hz",
        "actual_frequency_control_code", "ld_feedback_mv", "apd_feedback_mv",
        "temperature_mdeg_c", "sample_window_start_bins",
        "physical_bin_offset_q16", "delay_q16_bins", "acquisition_flags",
        "stage_config_hash", "firmware_build_hash", "boot_session_id", "sample_words",
    }
)
_ENCODE_REQUIRED = frozenset(
    {
        "valid_fields", "capture_sequence", "product_mode", "stage_id",
        "waveform_semantics", "metadata_layout", "metadata_prefix_words", "sample_words",
    }
)


def encode_capture_facts_record(
    value: CaptureFactsWireRecord | Mapping[str, object],
    *,
    wire_sequence: int | None = None,
) -> bytes:
    """确定性编码离线记录；CRC 和总长度始终重新计算。"""

    if isinstance(value, CaptureFactsWireRecord):
        raw = {name: getattr(value, name) for name in _ENCODE_FIELDS}
    elif isinstance(value, Mapping):
        raw = dict(value)
    else:
        raise TypeError("value 必须是 CaptureFactsWireRecord 或 Mapping")
    if wire_sequence is not None:
        if "capture_sequence" in raw and raw["capture_sequence"] != wire_sequence:
            raise CaptureFactsWireError("INVALID_FIELD", "wire_sequence 与 capture_sequence 冲突")
        raw["capture_sequence"] = wire_sequence
    unknown = sorted(set(raw) - _ENCODE_FIELDS)
    missing = sorted(_ENCODE_REQUIRED - set(raw))
    if unknown:
        raise CaptureFactsWireError("UNKNOWN_FIELD", ",".join(unknown))
    if missing:
        raise CaptureFactsWireError("MISSING_FIELD", ",".join(missing))
    defaults: dict[str, object] = {
        "request_id": 0, "actual_accumulation": 0, "actual_frequency_hz": 0,
        "actual_frequency_control_code": 0, "ld_feedback_mv": 0,
        "apd_feedback_mv": 0, "temperature_mdeg_c": 0,
        "sample_window_start_bins": 0, "physical_bin_offset_q16": 0,
        "delay_q16_bins": 0, "acquisition_flags": 0,
        "stage_config_hash": bytes(32), "firmware_build_hash": bytes(32),
        "boot_session_id": bytes(16),
    }
    defaults.update(raw)
    samples = tuple(defaults["sample_words"])  # type: ignore[arg-type]
    for index, sample in enumerate(samples):
        _require_plain_int(f"sample_words[{index}]", sample, 0, 0xFFFF)
    if not 1 <= len(samples) <= TCF1_MAX_SAMPLE_WORDS:
        raise CaptureFactsWireError("INVALID_SAMPLE_COUNT", str(len(samples)))
    payload = struct.pack(f"<{len(samples)}H", *samples)
    total_size = TCF1_HEADER_SIZE + len(payload) + TCF1_TRAILER_SIZE
    header = bytearray(TCF1_HEADER_SIZE)
    header[:4] = TCF1_MAGIC
    struct.pack_into("<H", header, OFFSET_SCHEMA, TCF1_SCHEMA_VERSION)
    struct.pack_into("<H", header, OFFSET_HEADER_SIZE, TCF1_HEADER_SIZE)
    struct.pack_into("<I", header, OFFSET_TOTAL_SIZE, total_size)
    struct.pack_into("<I", header, OFFSET_VALID_FIELDS, int(defaults["valid_fields"]))
    struct.pack_into("<I", header, OFFSET_CAPTURE_SEQUENCE, int(defaults["capture_sequence"]))
    struct.pack_into("<I", header, OFFSET_REQUEST_ID, int(defaults["request_id"]))
    header[OFFSET_PRODUCT_MODE] = int(defaults["product_mode"])
    header[OFFSET_STAGE_ID] = int(defaults["stage_id"])
    header[OFFSET_WAVEFORM_SEMANTICS] = int(defaults["waveform_semantics"])
    header[OFFSET_METADATA_LAYOUT] = int(defaults["metadata_layout"])
    struct.pack_into("<I", header, OFFSET_SAMPLE_WORD_COUNT, len(samples))
    struct.pack_into("<H", header, OFFSET_METADATA_PREFIX_WORDS, int(defaults["metadata_prefix_words"]))
    struct.pack_into("<I", header, OFFSET_ACTUAL_ACCUMULATION, int(defaults["actual_accumulation"]))
    struct.pack_into("<I", header, OFFSET_ACTUAL_FREQUENCY_HZ, int(defaults["actual_frequency_hz"]))
    struct.pack_into("<I", header, OFFSET_FREQUENCY_CONTROL_CODE, int(defaults["actual_frequency_control_code"]))
    struct.pack_into("<I", header, OFFSET_LD_FEEDBACK_MV, int(defaults["ld_feedback_mv"]))
    struct.pack_into("<I", header, OFFSET_APD_FEEDBACK_MV, int(defaults["apd_feedback_mv"]))
    struct.pack_into("<i", header, OFFSET_TEMPERATURE_MDEG_C, int(defaults["temperature_mdeg_c"]))
    struct.pack_into("<i", header, OFFSET_SAMPLE_WINDOW_START_BINS, int(defaults["sample_window_start_bins"]))
    struct.pack_into("<i", header, OFFSET_PHYSICAL_BIN_OFFSET_Q16, int(defaults["physical_bin_offset_q16"]))
    struct.pack_into("<i", header, OFFSET_DELAY_Q16_BINS, int(defaults["delay_q16_bins"]))
    struct.pack_into("<I", header, OFFSET_ACQUISITION_FLAGS, int(defaults["acquisition_flags"]))
    struct.pack_into("<I", header, OFFSET_SAMPLE_PAYLOAD_CRC32, _crc32(payload))
    header[OFFSET_STAGE_CONFIG_HASH:OFFSET_FIRMWARE_BUILD_HASH] = _identity_bytes("stage_config_hash", defaults["stage_config_hash"], 32)
    header[OFFSET_FIRMWARE_BUILD_HASH:OFFSET_BOOT_SESSION_ID] = _identity_bytes("firmware_build_hash", defaults["firmware_build_hash"], 32)
    header[OFFSET_BOOT_SESSION_ID:OFFSET_HEADER_CRC32] = _identity_bytes("boot_session_id", defaults["boot_session_id"], 16)
    struct.pack_into("<I", header, OFFSET_HEADER_CRC32, _crc32(header[:OFFSET_HEADER_CRC32]))
    body = bytes(header) + payload
    encoded = body + struct.pack("<I", _crc32(body))
    decode_capture_facts_record(encoded)
    return encoded


encode_tcf1_record = encode_capture_facts_record


__all__ = [name for name in globals() if name.startswith("VALID_") or name.startswith("TOF_CAPTURE_FACTS_WIRE_VALID_")] + [
    "CaptureFactsIncrementalParser", "CaptureFactsMetadataLayout",
    "CaptureFactsProductMode", "CaptureFactsRecord", "CaptureFactsStageId",
    "CaptureFactsWaveformSemantics", "CaptureFactsWireError",
    "CaptureFactsWireParser", "CaptureFactsWireRecord",
    "TCF1_HEADER_SIZE", "TCF1_MAGIC", "TCF1_MAX_RECORD_SIZE",
    "TCF1_MAX_SAMPLE_WORDS", "TCF1_SCHEMA_VERSION", "TCF1_TRAILER_SIZE",
    "TCF1IncrementalParser", "decode_capture_facts_record", "decode_tcf1_record",
    "encode_capture_facts_record", "encode_tcf1_record",
    "parse_capture_facts_wire", "parse_tcf1_stream",
]
