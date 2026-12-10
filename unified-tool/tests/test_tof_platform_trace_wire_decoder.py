"""Wire v2 纯 Python 解码器的聚焦协议测试。"""

from __future__ import annotations

import hashlib
import struct
import zlib

import pytest

from core.tof_platform.trace_wire_decoder_service import (
    TRACE_WIRE_ABI_VERSION,
    TRACE_WIRE_CONTROLLER_TRACE_SCHEMA_VERSION,
    TRACE_WIRE_HEADER_BYTES,
    TRACE_WIRE_LAYOUT_SIGNATURE_CRC32,
    TRACE_WIRE_MAGIC,
    TRACE_WIRE_SCHEMA_VERSION,
    TraceWireDecodeError,
    build_trace_wire_envelopes,
    decode_trace_wire_record,
)


CAPTURE_ID = "capture-portable-v2-0001"
SESSION_ID = "session-portable-v2-0001"
PROFILE_HASH = hashlib.sha256(b"profile-wire-v2").digest()
CAPTURE_HASH = hashlib.sha256(CAPTURE_ID.encode("utf-8")).digest()
SESSION_HASH = hashlib.sha256(SESSION_ID.encode("utf-8")).digest()
PRODUCER_HASH = hashlib.sha256(b"firmware-wire-v2").digest()
STAGE_CONFIG_HASH = hashlib.sha256(b"stage-config-wire-v2").digest()
MODULE_ORDER = (
    "FrameCanonicalizer",
    "NearFieldGuard",
    "WaveProcess",
    "SignalJudge",
    "EnvironmentGate",
    "TargetSelector",
    "DistanceSolver",
    "StagePolicy",
    "Compensation",
    "Controller",
)


def _section(section_id: int, payload: bytes | bytearray) -> bytes:
    return struct.pack("<HHI", section_id, 1, len(payload)) + bytes(payload)


def _candidate() -> bytes:
    candidate = bytearray(104)
    struct.pack_into("<HHH", candidate, 0, 7, 1, 1)
    struct.pack_into("<I", candidate, 8, 23)
    candidate[92:96] = bytes((3, 1, 0, 1))
    struct.pack_into("<II", candidate, 96, 0x55, 0xAA)
    assert len(candidate) == 104
    return bytes(candidate)


def _frame_payload() -> bytes:
    candidate = _candidate()

    frame = bytearray(96)
    frame[0:5] = bytes((0, 1, 1, 1, 1))
    struct.pack_into("<IIIII", frame, 8, 10, 0, 10, 4, 20_000_000)
    frame[60:92] = STAGE_CONFIG_HASH
    struct.pack_into("<I", frame, 92, 0x12345678)

    near = bytearray(108)
    near[0:8] = bytes((0, 1, 1, 1, 0, 0, 0, 1))
    near[76:108] = STAGE_CONFIG_HASH

    wave = bytearray(64)
    wave[4:10] = bytes((0, 1, 2, 1, 1, 1))
    struct.pack_into("<H", wave, 60, 1)
    wave = bytes(wave) + candidate
    assert len(wave) == 64 + 104

    signal = bytearray(12)
    signal[8:10] = bytes((1, 1))
    struct.pack_into("<H", signal, 10, 1)
    quality = bytearray(40)
    quality[0:3] = bytes((1, 0, 1))
    signal = bytes(signal) + bytes(quality)

    environment = bytearray(116)
    environment[0:9] = bytes((0, 1, 0, 1, 0, 0, 0, 0, 1))
    environment[84:116] = STAGE_CONFIG_HASH

    target = bytearray(12)
    target[8:10] = bytes((1, 1))
    struct.pack_into("<H", target, 10, 0)
    target = bytes(target) + candidate
    assert len(target) == 116

    distance = bytearray(48)
    distance[45:47] = bytes((1, 1))

    policy = bytearray(104)
    policy[0:13] = bytes((0, 0, 0, 1, 1, 1, 1, 0, 1, 0, 0, 1, 1))
    policy[48:55] = bytes((0, 1, 5, 5, 0, 0, 0))
    policy[96] = 5

    compensation = bytearray(20)

    controller = bytearray(104)
    struct.pack_into("<H", controller, 0, 1)
    controller[2:4] = bytes((0, 5))
    controller[72:77] = bytes((5, 2, 9, 5, 0))
    controller[83] = 1

    payload = b"".join(
        (
            _section(1, frame),
            _section(2, near),
            _section(3, wave),
            _section(4, signal),
            _section(5, environment),
            _section(6, target),
            _section(7, distance),
            _section(8, policy),
            _section(9, compensation),
            _section(10, controller),
        )
    )
    assert len(payload) == 868 + 144
    return payload


def _session_payload() -> bytes:
    result = bytearray(40)
    result[0:4] = bytes((1, 1, 1, 0))
    result[4:8] = bytes((1, 1, 1, 0))
    struct.pack_into("<III", result, 8, 7, 11, 2)
    struct.pack_into("<ii", result, 20, 1234, 1230)
    result[28:30] = bytes((1, 1))
    return _section(11, result)


def _record(
    *,
    record_type: int,
    stage_id: int,
    sequence: int,
    payload: bytes,
) -> bytes:
    header = bytearray(TRACE_WIRE_HEADER_BYTES)
    struct.pack_into("<IHHI", header, 0, TRACE_WIRE_MAGIC, TRACE_WIRE_SCHEMA_VERSION, TRACE_WIRE_HEADER_BYTES, TRACE_WIRE_HEADER_BYTES + len(payload))
    header[12:14] = bytes((record_type, stage_id))
    struct.pack_into("<H", header, 14, 10 if record_type == 1 else 1)
    struct.pack_into(
        "<IIIII",
        header,
        16,
        TRACE_WIRE_ABI_VERSION,
        TRACE_WIRE_CONTROLLER_TRACE_SCHEMA_VERSION,
        TRACE_WIRE_LAYOUT_SIGNATURE_CRC32,
        sequence,
        7,
    )
    header[36:68] = PROFILE_HASH
    if record_type == 1:
        header[68:100] = CAPTURE_HASH
    header[100:132] = SESSION_HASH
    header[132:164] = PRODUCER_HASH
    struct.pack_into("<I", header, 164, zlib.crc32(payload) & 0xFFFFFFFF)
    struct.pack_into("<II", header, 172, len(payload), 1)
    struct.pack_into("<I", header, 168, zlib.crc32(header) & 0xFFFFFFFF)
    return bytes(header) + payload


def _repair_crcs(record: bytearray) -> bytes:
    payload = record[TRACE_WIRE_HEADER_BYTES:]
    struct.pack_into("<I", record, 164, zlib.crc32(payload) & 0xFFFFFFFF)
    record[168:172] = b"\x00" * 4
    struct.pack_into(
        "<I",
        record,
        168,
        zlib.crc32(record[:TRACE_WIRE_HEADER_BYTES]) & 0xFFFFFFFF,
    )
    return bytes(record)


def test_wire_v2_c104_t116_decode_and_session_envelope() -> None:
    frame_record = _record(
        record_type=1, stage_id=0, sequence=1, payload=_frame_payload()
    )
    session_record = _record(
        record_type=2, stage_id=1, sequence=2, payload=_session_payload()
    )

    frame = decode_trace_wire_record(
        frame_record, capture_id=CAPTURE_ID, session_id=SESSION_ID
    )
    assert frame["header"]["payload_bytes"] == 868 + 144
    assert frame["header"]["record_bytes"] == 192 + 868 + 144
    assert tuple(frame["modules"]) == MODULE_ORDER
    assert len(frame["modules"]["WaveProcess"]["candidates"]) == 1
    assert (
        frame["modules"]["TargetSelector"]["result"]["candidate"]["candidate_id"]
        == 7
    )
    assert all(
        {"status", "reason"}.issubset(module)
        for module in frame["modules"].values()
    )
    assert {"action", "next_stage"}.issubset(
        frame["modules"]["StagePolicy"]
    )
    assert {"action", "next_stage"}.issubset(
        frame["modules"]["Controller"]
    )
    assert "session_result" not in frame
    assert "final_result" not in frame

    with pytest.raises(TraceWireDecodeError, match="SESSION_END"):
        build_trace_wire_envelopes(
            frame_records=(frame,), session_end=frame, build_id="FW-V2-EXPLICIT"
        )

    session_end = decode_trace_wire_record(session_record, session_id=SESSION_ID)
    envelopes = build_trace_wire_envelopes(
        frame_records=(frame,),
        session_end=session_end,
        build_id="FW-V2-EXPLICIT",
    )
    assert len(envelopes) == 1
    assert envelopes[0]["identity"] == {
        "frame_identity": f"{CAPTURE_ID}#1",
        "stage_id": 0,
        "profile_hash": PROFILE_HASH.hex().upper(),
        "profile_version": 7,
        "binary_sha256": PRODUCER_HASH.hex().upper(),
        "build_id": "FW-V2-EXPLICIT",
        "abi_version": TRACE_WIRE_ABI_VERSION,
        "trace_schema_version": 1,
    }
    assert envelopes[0]["final_result"]["session_result"]["distance_mm"] == 1230


def test_wire_v2_rejects_crc_identity_section_and_reserved_corruption() -> None:
    valid = _record(record_type=1, stage_id=0, sequence=1, payload=_frame_payload())

    bad_header_crc = bytearray(valid)
    bad_header_crc[168] ^= 0x01
    with pytest.raises(TraceWireDecodeError, match="header CRC32"):
        decode_trace_wire_record(bad_header_crc)

    bad_payload_crc = bytearray(valid)
    bad_payload_crc[-1] ^= 0x01
    with pytest.raises(TraceWireDecodeError, match="payload CRC32"):
        decode_trace_wire_record(bad_payload_crc)

    bad_section_id = bytearray(valid)
    struct.pack_into("<H", bad_section_id, TRACE_WIRE_HEADER_BYTES, 2)
    with pytest.raises(TraceWireDecodeError, match="section 顺序/id"):
        decode_trace_wire_record(_repair_crcs(bad_section_id))

    bad_reserved = bytearray(valid)
    bad_reserved[TRACE_WIRE_HEADER_BYTES + 8 + 5] = 1
    with pytest.raises(TraceWireDecodeError, match="保留字段"):
        decode_trace_wire_record(_repair_crcs(bad_reserved))

    with pytest.raises(TraceWireDecodeError, match="capture_id.*不一致"):
        decode_trace_wire_record(
            valid, capture_id="wrong-capture", session_id=SESSION_ID
        )
