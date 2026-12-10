"""微影 i2 COM 口完整波形手动测试。

用法:
    python -m tests.manual_i2_wave_com --port COM4

只做串口读写和协议解析, 不依赖 unified-tool 服务.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import serial

from core.measure_providers.weiying_i2 import _extract_wave_frame, _parse_wave_frame

HANDSHAKE = bytes.fromhex("AA EE AF 00 00 00 00 00 BB FF")
POLL_PREFIX = bytes.fromhex("AA EE CC")
POLL_SUFFIX = bytes.fromhex("00 00 00 00 BB FF")
DISCONNECT = bytes.fromhex("AA EE EB 00 00 00 00 00 BB FF")


def _hex(data: bytes, limit: int = 96) -> str:
    text = data[:limit].hex(" ").upper()
    if len(data) > limit:
        text += f" ... ({len(data)}B)"
    return text


def _read_until_ack(ser: serial.Serial, cmd: int, timeout_s: float) -> bytes:
    deadline = time.monotonic() + timeout_s
    buf = bytearray()
    pattern = bytes((0xAA, 0xEE, cmd & 0xFF))
    while time.monotonic() < deadline:
        n = ser.in_waiting
        chunk = ser.read(n or 1)
        if chunk:
            buf.extend(chunk)
            start = bytes(buf).find(pattern)
            if start >= 0 and len(buf) >= start + 10:
                frame = bytes(buf[start:start + 10])
                if frame[-2:] == b"\xBB\xFF":
                    return frame
    return bytes(buf)


def _read_wave_frame(ser: serial.Serial, timeout_s: float, max_d_len: int = 2048) -> tuple[bytes | None, bytes]:
    deadline = time.monotonic() + timeout_s
    buf = bytearray()
    while time.monotonic() < deadline:
        frame = _extract_wave_frame(buf, max_d_len)
        if frame:
            return frame, bytes(buf)
        n = ser.in_waiting
        chunk = ser.read(n or 1)
        if chunk:
            buf.extend(chunk)
    frame = _extract_wave_frame(buf, max_d_len)
    return frame, bytes(buf)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default="COM4")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--stage", type=lambda v: int(v, 0), default=0)
    parser.add_argument("--timeout", type=float, default=2.5)
    parser.add_argument("--no-disconnect", action="store_true")
    args = parser.parse_args()

    poll = POLL_PREFIX + bytes((args.stage & 0xFF,)) + POLL_SUFFIX
    print(f"OPEN {args.port} baud={args.baud}")
    with serial.Serial(args.port, args.baud, timeout=0.05, write_timeout=0.5) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        time.sleep(0.05)

        print("TX handshake:", _hex(HANDSHAKE))
        ser.write(HANDSHAKE)
        ack = _read_until_ack(ser, 0xAF, 0.8)
        print("RX handshake:", _hex(ack))
        if not (len(ack) >= 10 and ack[:3] == b"\xAA\xEE\xAF" and ack[-2:] == b"\xBB\xFF"):
            print("FAIL handshake ack invalid")
            return 2

        print("TX poll:", _hex(poll))
        start = time.monotonic()
        ser.write(poll)
        frame, remain = _read_wave_frame(ser, args.timeout)
        elapsed_ms = int((time.monotonic() - start) * 1000)
        if not frame:
            print(f"FAIL timeout, elapsed={elapsed_ms}ms, buffered={len(remain)}B")
            print("BUF:", _hex(remain, 160))
            return 3

        parsed = _parse_wave_frame(frame)
        print(f"OK frame={len(frame)}B elapsed={elapsed_ms}ms")
        print(
            "FIELDS",
            f"dist={parsed['distance_mm']}",
            f"uncal={parsed['uncal_dist_mm']}",
            f"width={parsed['pulse_width']}",
            f"stage={parsed['stage']}",
            f"front_x10={parsed['front_x10']}",
            f"wave_count={parsed['wave_count']}",
            f"amp={parsed['amplitude']}",
            f"peak={parsed['peak_index']}",
            f"quality_x1000={parsed['quality_x1000']}",
        )
        print("FRAME_HEAD:", _hex(frame, 64))

        if not args.no_disconnect:
            print("TX disconnect:", _hex(DISCONNECT))
            ser.write(DISCONNECT)
            disc = _read_until_ack(ser, 0xEB, 0.5)
            print("RX disconnect:", _hex(disc))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
