"""微影 i2 COM 协议探测脚本。

用法:
    python -m tests.manual_i2_probe_com --port COM4
"""

from __future__ import annotations

import argparse
import time

import serial


def _hex(data: bytes, limit: int = 160) -> str:
    if not data:
        return ""
    text = data[:limit].hex(" ").upper()
    if len(data) > limit:
        text += f" ... ({len(data)}B)"
    return text


def _read_some(ser: serial.Serial, timeout_s: float) -> bytes:
    deadline = time.monotonic() + timeout_s
    buf = bytearray()
    while time.monotonic() < deadline:
        n = ser.in_waiting
        chunk = ser.read(n or 1)
        if chunk:
            buf.extend(chunk)
    return bytes(buf)


def _send_case(ser: serial.Serial, name: str, payload: bytes, wait_s: float) -> bytes:
    ser.reset_input_buffer()
    time.sleep(0.03)
    print(f"TX {name}: {_hex(payload)}")
    ser.write(payload)
    data = _read_some(ser, wait_s)
    print(f"RX {name}: {_hex(data)}")
    return data


def _checksum7(payload7: bytes) -> bytes:
    return bytes((sum(payload7) & 0xFF,))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default="COM4")
    parser.add_argument("--baud", type=int, default=115200)
    args = parser.parse_args()

    cases = []
    base = bytes.fromhex("55 AA 88 FF FF FF FF")
    cases.append(("55AA88 std guessed", base + _checksum7(base), 1.2))
    cases.append(("55AA88 old 84", bytes.fromhex("55 AA 88 FF FF FF FF 84"), 1.2))
    cases.append(("AAEEAF handshake", bytes.fromhex("AA EE AF 00 00 00 00 00 BB FF"), 1.0))
    cases.append(("AAEECC stage0", bytes.fromhex("AA EE CC 00 00 00 00 00 BB FF"), 2.5))
    cases.append(("AAEEAB time-acq", bytes.fromhex("AA EE AB 00 00 00 00 00 BB FF"), 1.0))

    print(f"OPEN {args.port} baud={args.baud}")
    with serial.Serial(args.port, args.baud, timeout=0.05, write_timeout=0.5) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        time.sleep(0.1)
        stale = _read_some(ser, 0.2)
        if stale:
            print("STALE:", _hex(stale))
        for item in cases:
            _send_case(ser, *item)
            time.sleep(0.2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
