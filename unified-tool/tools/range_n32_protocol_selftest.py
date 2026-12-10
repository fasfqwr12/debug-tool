#!/usr/bin/env python3
"""Protocol-level self-test for qingmiao N32 rangefinder Boot upgrades.

Source class: protocol-derived
Truth source: MCU_Slave_Boot_N32/src/main.c and web_api/debug_api.py.

This does not touch hardware. It validates the host frame format, command
order, erase/write/verify/reset flow, range guards, final CRC32 semantics, and
512-byte packetization against a small in-memory Boot simulator.
"""

from __future__ import annotations

import argparse
import binascii
import json
from pathlib import Path


MAGIC = b"N32B"
APP_BASE = 0x08002000
APP_END = 0x0800F7FF
CONFIG_BASE = 0x0800F800
PAGE_SIZE = 0x800
DEFAULT_CHUNK = 512

CMD_HANDSHAKE = 0x31
CMD_ERASE = 0x33
CMD_WRITE = 0x34
CMD_VERIFY = 0x35
CMD_RESET = 0x36
CMD_ENTER_APP = 0x37

ST_OK = 0x00
ST_BAD_CMD = 0x01
ST_BAD_LEN = 0x02
ST_BAD_RANGE = 0x03
ST_BAD_CRC = 0x04
ST_FLASH_ERR = 0x05
ST_VERIFY_ERR = 0x06

DEFAULT_APP_HEX = (
    r"E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507"
    r"\MCU_Slave\Keil_project\output\SP56622-mMod-N32G430_v01p2.hex"
)


def crc16_modbus(data: bytes, crc: int = 0xFFFF) -> int:
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
            crc &= 0xFFFF
    return crc


def build_frame(cmd: int, payload: bytes = b"") -> bytes:
    if len(payload) > 0xFFFF:
        raise ValueError("payload too large")
    body = bytes([cmd & 0xFF]) + len(payload).to_bytes(2, "big") + payload
    crc = crc16_modbus(body)
    return b"\xAA" + body + crc.to_bytes(2, "big") + b"\x55"


def parse_frame(frame: bytes) -> tuple[int, bytes]:
    if len(frame) < 7 or frame[0] != 0xAA or frame[-1] != 0x55:
        raise ValueError("bad frame envelope")
    cmd = frame[1]
    length = int.from_bytes(frame[2:4], "big")
    if len(frame) != length + 7:
        raise ValueError("bad frame length")
    payload = frame[4 : 4 + length]
    crc_rx = int.from_bytes(frame[4 + length : 6 + length], "big")
    crc_calc = crc16_modbus(frame[1 : 4 + length])
    if crc_rx != crc_calc:
        raise ValueError(f"bad crc: rx=0x{crc_rx:04X} calc=0x{crc_calc:04X}")
    return cmd, payload


def parse_response(frame: bytes, expected_cmd: int) -> tuple[int, bytes]:
    cmd, payload = parse_frame(frame)
    if cmd != ((expected_cmd | 0x80) & 0xFF):
        raise ValueError(f"bad response cmd: 0x{cmd:02X}")
    if not payload:
        raise ValueError("empty response payload")
    return payload[0], payload[1:]


def parse_intel_hex(path: Path) -> tuple[int, bytes, int, int]:
    data: dict[int, int] = {}
    upper = 0
    seg = 0
    min_addr: int | None = None
    max_addr = 0

    for lineno, raw in enumerate(path.read_text(encoding="ascii", errors="strict").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        if not line.startswith(":"):
            raise ValueError(f"{path}:{lineno}: not an Intel HEX record")
        rec = bytes.fromhex(line[1:])
        if len(rec) < 5:
            raise ValueError(f"{path}:{lineno}: short record")
        count = rec[0]
        offset = int.from_bytes(rec[1:3], "big")
        rectype = rec[3]
        payload = rec[4 : 4 + count]
        checksum = sum(rec) & 0xFF
        if checksum != 0:
            raise ValueError(f"{path}:{lineno}: checksum error")
        if rectype == 0x00:
            base = upper + seg + offset
            for i, byte in enumerate(payload):
                addr = base + i
                data[addr] = byte
                min_addr = addr if min_addr is None else min(min_addr, addr)
                max_addr = max(max_addr, addr)
        elif rectype == 0x01:
            break
        elif rectype == 0x02:
            seg = int.from_bytes(payload, "big") << 4
            upper = 0
        elif rectype == 0x04:
            upper = int.from_bytes(payload, "big") << 16
            seg = 0
        elif rectype in (0x03, 0x05):
            continue
        else:
            raise ValueError(f"{path}:{lineno}: unsupported record type 0x{rectype:02X}")

    if min_addr is None:
        raise ValueError("empty firmware")
    image = bytearray([0xFF]) * (max_addr - min_addr + 1)
    for addr, byte in data.items():
        image[addr - min_addr] = byte
    return min_addr, bytes(image), min_addr, max_addr


def load_firmware(path: Path, start_addr: int) -> tuple[int, bytes, int, int]:
    suffix = path.suffix.lower()
    if suffix == ".hex":
        return parse_intel_hex(path)
    if suffix == ".bin":
        payload = path.read_bytes()
        return start_addr, payload, start_addr, start_addr + len(payload) - 1
    raise ValueError("firmware must be .hex or .bin")


def range_ok(addr: int, length: int) -> bool:
    if length <= 0:
        return False
    if addr < APP_BASE or addr > APP_END:
        return False
    end = addr + length - 1
    return end >= addr and end <= APP_END


class N32BootSim:
    def __init__(self) -> None:
        self.flash = bytearray([0xFF]) * (APP_END - APP_BASE + 1)
        self.reset_called = False
        self.request_count = 0
        self.response_bytes = 0

    def _flash_slice(self, addr: int, length: int) -> slice:
        start = addr - APP_BASE
        return slice(start, start + length)

    def _response(self, cmd: int, status: int, payload: bytes = b"") -> bytes:
        frame = build_frame(cmd | 0x80, bytes([status & 0xFF]) + payload)
        self.response_bytes += len(frame)
        return frame

    def process(self, frame: bytes) -> bytes:
        self.request_count += 1
        try:
            cmd, payload = parse_frame(frame)
        except ValueError as exc:
            status = ST_BAD_CRC if "crc" in str(exc).lower() else ST_BAD_LEN
            return self._response(0x7F, status)

        if cmd == CMD_HANDSHAKE:
            if payload != MAGIC:
                return self._response(cmd, ST_BAD_LEN)
            info = (
                MAGIC
                + bytes([1])
                + APP_BASE.to_bytes(4, "big")
                + APP_END.to_bytes(4, "big")
                + PAGE_SIZE.to_bytes(2, "big")
                + bytes([1])
            )
            return self._response(cmd, ST_OK, info)

        if cmd == CMD_ERASE:
            if len(payload) != 14 or payload[:4] != MAGIC:
                return self._response(cmd, ST_BAD_LEN)
            addr = int.from_bytes(payload[4:8], "big")
            size = int.from_bytes(payload[8:12], "big")
            page = int.from_bytes(payload[12:14], "big")
            if page != PAGE_SIZE or addr % PAGE_SIZE or not range_ok(addr, size):
                return self._response(cmd, ST_BAD_RANGE)
            if addr + size > CONFIG_BASE:
                return self._response(cmd, ST_BAD_RANGE)
            self.flash[self._flash_slice(addr, size)] = b"\xFF" * size
            return self._response(cmd, ST_OK)

        if cmd == CMD_WRITE:
            if len(payload) < 8:
                return self._response(cmd, ST_BAD_LEN)
            addr = int.from_bytes(payload[:4], "big")
            data = payload[4:]
            if addr % 4 or len(data) % 4 or not range_ok(addr, len(data)):
                return self._response(cmd, ST_BAD_RANGE)
            target = self._flash_slice(addr, len(data))
            old = self.flash[target]
            if any((before & after) != after for before, after in zip(old, data)):
                return self._response(cmd, ST_FLASH_ERR)
            self.flash[target] = data
            return self._response(cmd, ST_OK)

        if cmd == CMD_VERIFY:
            if len(payload) != 16 or payload[:4] != MAGIC:
                return self._response(cmd, ST_BAD_LEN)
            addr = int.from_bytes(payload[4:8], "big")
            size = int.from_bytes(payload[8:12], "big")
            expect = int.from_bytes(payload[12:16], "big")
            if not range_ok(addr, size):
                return self._response(cmd, ST_BAD_RANGE)
            actual = binascii.crc32(self.flash[self._flash_slice(addr, size)]) & 0xFFFFFFFF
            return self._response(cmd, ST_OK if actual == expect else ST_VERIFY_ERR)

        if cmd in (CMD_RESET, CMD_ENTER_APP):
            if payload != MAGIC:
                return self._response(cmd, ST_BAD_LEN)
            self.reset_called = True
            return self._response(cmd, ST_OK)

        return self._response(cmd, ST_BAD_CMD)


def send_expect_ok(boot: N32BootSim, cmd: int, payload: bytes, tx_counter: dict[str, int]) -> bytes:
    request = build_frame(cmd, payload)
    tx_counter["request_bytes"] += len(request)
    response = boot.process(request)
    status, data = parse_response(response, cmd)
    if status != ST_OK:
        raise RuntimeError(f"cmd 0x{cmd:02X} failed: status=0x{status:02X}")
    return data


def run_one(firmware: bytes, start: int, chunk: int) -> dict[str, int | str | bool]:
    if not range_ok(start, len(firmware)):
        raise ValueError(f"firmware out of APP range: 0x{start:08X}+{len(firmware)}")
    erase_size = ((len(firmware) + PAGE_SIZE - 1) // PAGE_SIZE) * PAGE_SIZE
    if start + erase_size > CONFIG_BASE:
        raise ValueError(f"erase touches config page: 0x{start:08X}+{erase_size}")

    boot = N32BootSim()
    tx = {"request_bytes": 0}
    info = send_expect_ok(boot, CMD_HANDSHAKE, MAGIC, tx)
    if info[:4] != MAGIC:
        raise RuntimeError("handshake magic mismatch")

    erase_payload = MAGIC + start.to_bytes(4, "big") + erase_size.to_bytes(4, "big") + PAGE_SIZE.to_bytes(2, "big")
    send_expect_ok(boot, CMD_ERASE, erase_payload, tx)

    packets = 0
    written = 0
    for offset in range(0, len(firmware), chunk):
        data = firmware[offset : offset + chunk]
        write_data = data
        if len(write_data) % 4:
            write_data += b"\xFF" * (4 - (len(write_data) % 4))
        send_expect_ok(boot, CMD_WRITE, (start + offset).to_bytes(4, "big") + write_data, tx)
        packets += 1
        written += len(data)

    crc32 = binascii.crc32(firmware) & 0xFFFFFFFF
    verify_payload = MAGIC + start.to_bytes(4, "big") + len(firmware).to_bytes(4, "big") + crc32.to_bytes(4, "big")
    send_expect_ok(boot, CMD_VERIFY, verify_payload, tx)
    send_expect_ok(boot, CMD_ENTER_APP, MAGIC, tx)
    if not boot.reset_called:
        raise RuntimeError("reset/enter-app not called")

    return {
        "success": True,
        "firmware_bytes": len(firmware),
        "erase_size": erase_size,
        "packets": packets,
        "crc32": f"0x{crc32:08X}",
        "request_bytes": tx["request_bytes"],
        "response_bytes": boot.response_bytes,
        "frames": boot.request_count,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run N32 range Boot protocol self-test loops.")
    parser.add_argument("--firmware", default=DEFAULT_APP_HEX, help="range App .hex/.bin path")
    parser.add_argument("--start-addr", type=lambda value: int(value, 0), default=APP_BASE)
    parser.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK)
    parser.add_argument("--loops", type=int, default=5)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    fw_path = Path(args.firmware)
    start, firmware, min_addr, max_addr = load_firmware(fw_path, args.start_addr)
    if start != APP_BASE:
        raise ValueError(f"firmware start must be 0x{APP_BASE:08X}, got 0x{start:08X}")
    if min_addr < APP_BASE or max_addr > APP_END:
        raise ValueError(f"firmware address range invalid: 0x{min_addr:08X}-0x{max_addr:08X}")

    chunk = max(16, min(int(args.chunk_size), DEFAULT_CHUNK))
    chunk = max(16, (chunk // 4) * 4)
    loops = max(1, int(args.loops))
    results = []
    for index in range(1, loops + 1):
        result = run_one(firmware, start, chunk)
        result["loop"] = index
        results.append(result)
        print(json.dumps(result, ensure_ascii=False), flush=True)

    summary = {
        "success": all(item["success"] for item in results),
        "loops": loops,
        "firmware": str(fw_path),
        "address_range": f"0x{min_addr:08X}-0x{max_addr:08X}",
        "chunk_size": chunk,
        "firmware_bytes": len(firmware),
        "packets_per_loop": results[0]["packets"] if results else 0,
        "crc32": results[0]["crc32"] if results else "",
    }
    print("summary:", json.dumps(summary, ensure_ascii=False), flush=True)
    return 0 if summary["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
