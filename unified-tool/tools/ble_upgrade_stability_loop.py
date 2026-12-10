#!/usr/bin/env python3
"""BLE firmware upgrade stability loop via the local GreenLaser API.

Source class: project-owned
Truth source: web/pages/debug_pro.html upgrade flow + Boot SDK protocol frames.
Intended use: run repeatable APP->Boot->write->verify->APP closed-loop tests
without clicking the UI.
"""

from __future__ import annotations

import argparse
import binascii
import json
import struct
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


APP_MAGIC = 0xAA55AA55
BOOT_MAGIC = 0x87654321
META_OFFSET = 0x200
META_MAGIC = 0x4649524D
DEFAULT_API = "http://127.0.0.1:8766"
DEFAULT_MAC = "FE:DB:8F:F4:78:EC"
DEFAULT_FW = (
    r"E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507"
    r"\MCU_Master_W515PIQ6_APP\Template\Keil_Project\J57AA_APP.bin"
)


def now_ms() -> int:
    return int(time.time() * 1000)


def crc16_modbus(data: bytes) -> int:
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


def crc32(data: bytes) -> int:
    return binascii.crc32(data) & 0xFFFFFFFF


def build_packet(cmd: int, payload: bytes = b"") -> str:
    body = bytes([cmd & 0xFF, (len(payload) >> 8) & 0xFF, len(payload) & 0xFF]) + payload
    crc = crc16_modbus(body)
    frame = b"\xAA" + body + bytes([(crc >> 8) & 0xFF, crc & 0xFF, 0x55])
    return frame.hex().upper()


def parse_frame(hex_data: str | None) -> tuple[int | None, bytes]:
    if not hex_data:
        return None, b""
    try:
        data = bytes.fromhex(hex_data.replace(" ", ""))
    except ValueError:
        return None, b""
    pos = 0
    while pos < len(data):
        sof = data.find(b"\xAA", pos)
        if sof < 0 or len(data) - sof < 7:
            return None, b""
        cmd = data[sof + 1]
        length = (data[sof + 2] << 8) | data[sof + 3]
        total = 4 + length + 3
        if len(data) - sof < total:
            return None, b""
        frame = data[sof : sof + total]
        if frame[-1] == 0x55 and crc16_modbus(frame[1:-3]) == ((frame[-3] << 8) | frame[-2]):
            return cmd, frame[4 : 4 + length]
        pos = sof + 1
    return None, b""


def payload_magic(resp: dict[str, Any] | None) -> int | None:
    _, payload = parse_frame((resp or {}).get("data"))
    if len(payload) < 4:
        return None
    return int.from_bytes(payload[:4], "big")


def ack_error(resp: dict[str, Any] | None) -> int | None:
    _, payload = parse_frame((resp or {}).get("data"))
    return payload[0] if payload else None


def parse_info(resp: dict[str, Any] | None) -> dict[str, Any] | None:
    _, payload = parse_frame((resp or {}).get("data"))
    if len(payload) < 48:
        return None

    def u16le(offset: int) -> int:
        return payload[offset] | (payload[offset + 1] << 8)

    def u32le(offset: int) -> int:
        return (
            payload[offset]
            | (payload[offset + 1] << 8)
            | (payload[offset + 2] << 16)
            | (payload[offset + 3] << 24)
        ) & 0xFFFFFFFF

    model = payload[12:28].split(b"\x00", 1)[0].decode("ascii", errors="replace")
    return {
        "device_id": u32le(0),
        "hw_ver": u16le(4),
        "sw_ver": u16le(6),
        "boot_ver": u16le(8),
        "model_name": model,
        "flash_size": u32le(28),
        "app_start": u32le(32),
        "app_max_size": u32le(36),
        "app_size": u32le(40),
        "app_crc": u32le(44),
    }


def read_firmware_meta(firmware: bytes) -> dict[str, Any] | None:
    if len(firmware) < META_OFFSET + 64:
        return None
    block = firmware[META_OFFSET : META_OFFSET + 64]
    magic, version, hw_version, build_time = struct.unpack_from("<IIII", block, 0)
    if magic != META_MAGIC:
        return None
    model = firmware[META_OFFSET + 16 : META_OFFSET + 32].split(b"\x00", 1)[0]
    app_size, app_crc = struct.unpack_from("<II", block, 0x20)
    return {
        "magic": magic,
        "version": version,
        "hw_version": hw_version,
        "build_time": build_time,
        "model_name": model.decode("ascii", errors="replace") or "Unknown",
        "app_size": app_size,
        "app_crc": app_crc,
    }


def firmware_plan(firmware: bytes) -> dict[str, Any]:
    meta = read_firmware_meta(firmware)
    if (
        meta
        and 0 < meta["app_size"] <= len(firmware)
        and meta["app_size"] != 0xFFFFFFFF
        and meta["app_crc"] not in (0, 0xFFFFFFFF)
    ):
        payload = firmware[: meta["app_size"]]
        return {
            "source": "firmware-meta",
            "payload": payload,
            "size": len(payload),
            "verify_crc": crc32(payload),
            "mcu_crc": meta["app_crc"] & 0xFFFFFFFF,
            "version": meta["version"] & 0xFFFFFFFF,
            "meta": meta,
        }
    return {
        "source": "raw-calculated",
        "payload": firmware,
        "size": len(firmware),
        "verify_crc": crc32(firmware),
        "mcu_crc": crc32(firmware),
        "version": (meta or {}).get("version", 0) & 0xFFFFFFFF,
        "meta": meta,
    }


class Api:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    def call(self, method: str, params: list[Any] | None = None, timeout: float = 30.0) -> dict[str, Any]:
        body = json.dumps({"method": method, "params": params or []}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/call",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))


class UpgradeLoop:
    def __init__(self, api: Api, mac: str, plan: dict[str, Any], app_addr: int, quiet: bool = False):
        self.api = api
        self.mac = mac
        self.plan = plan
        self.app_addr = app_addr
        self.quiet = quiet

    def log(self, text: str) -> None:
        if not self.quiet:
            print(text, flush=True)

    def connect_ble(self) -> dict[str, Any]:
        return self.api.call("debug_connect_ble", [self.mac, None, True], timeout=20)

    def upgrade_start(self) -> None:
        self.api.call("upgrade_start", [], timeout=8)

    def send_wait(self, cmd: int, payload: bytes = b"", timeout_ms: int = 3000) -> dict[str, Any]:
        return self.api.call(
            "upgrade_send_and_wait",
            [build_packet(cmd, payload), timeout_ms],
            timeout=max(8, timeout_ms / 1000 + 8),
        )

    def probe_mode(self, expected: int | None = None, tries: int = 20, label: str = "probe") -> dict[str, Any]:
        attempts = []
        for idx in range(1, tries + 1):
            try:
                self.upgrade_start()
                resp = self.send_wait(0x01, bytes.fromhex("12345678"), timeout_ms=1400)
                magic = payload_magic(resp)
                attempt = {
                    "try": idx,
                    "success": bool(resp.get("success")),
                    "magic": f"0x{magic:08X}" if magic is not None else None,
                    "error": resp.get("error"),
                }
                attempts.append(attempt)
                self.log(f"    {label} {idx}: {attempt}")
                if magic is not None and (expected is None or magic == expected):
                    return {"success": True, "magic": magic, "tries": idx, "attempts": attempts}
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                attempts.append({"try": idx, "success": False, "error": str(exc)})
                self.log(f"    {label} {idx}: {exc}")

            if idx % 3 == 0:
                try:
                    self.connect_ble()
                    self.upgrade_start()
                except Exception as exc:  # noqa: BLE recovery diagnostics only.
                    attempts[-1]["reconnect_error"] = str(exc)
            time.sleep(0.45)

        return {"success": False, "magic": None, "tries": tries, "attempts": attempts}

    def require_ack0(self, name: str, resp: dict[str, Any]) -> None:
        err = ack_error(resp)
        if not resp.get("success") or err != 0:
            raise RuntimeError(f"{name} failed: success={resp.get('success')} err={err} resp={resp}")

    def write_and_verify(
        self,
        app_addr: int,
        chunk_size: int,
        delay_ms: int,
        pass_index: int,
        write_mode: str,
        status_window_packets: int,
    ) -> dict[str, Any]:
        payload = self.plan["payload"]
        size = self.plan["size"]
        verify_crc = self.plan["verify_crc"]
        mcu_crc = self.plan["mcu_crc"]
        version = self.plan["version"]

        pass_result: dict[str, Any] = {
            "pass": pass_index,
            "write_mode": write_mode,
            "chunk_size": chunk_size,
            "delay_ms": delay_ms,
        }

        erase_payload = struct.pack(">II", app_addr, size)
        erase = self.send_wait(0x04, erase_payload, timeout_ms=30000)
        pass_result["erase"] = erase
        self.require_ack0("erase", erase)

        self.log(
            f"  write pass {pass_index}: {size} bytes, "
            f"mode={write_mode}, chunk={chunk_size}, delay={delay_ms}ms"
        )
        write_started = time.monotonic()
        if write_mode == "acked":
            write = self.api.call(
                "upgrade_write_batch",
                [payload.hex(), app_addr, chunk_size],
                timeout=600,
            )
        else:
            write = self.api.call(
                "upgrade_write_batch_fast",
                [payload.hex(), app_addr, chunk_size, delay_ms, status_window_packets],
                timeout=1800,
            )
        pass_result["write"] = write
        if not write.get("success") or write.get("written") != size:
            raise RuntimeError(f"write failed: {write}")
        pass_result["write_wall_s"] = round(time.monotonic() - write_started, 3)

        verify_payload = struct.pack(">IIII", app_addr, size, verify_crc, version)
        verify = self.send_wait(0x06, verify_payload, timeout_ms=12000)
        pass_result["verify"] = verify
        verify_err = ack_error(verify)
        pass_result["verify_err"] = verify_err
        if not verify.get("success") or verify_err != 0:
            pass_result["success"] = False
            return pass_result

        info_after_resp = self.send_wait(0x02, b"", timeout_ms=5000)
        info_after = parse_info(info_after_resp)
        pass_result["info_after"] = info_after
        if not info_after:
            raise RuntimeError(f"get info after write failed: {info_after_resp}")
        if info_after["app_size"] != size or info_after["app_crc"] != mcu_crc:
            raise RuntimeError(
                "MCU metadata mismatch: "
                f"expected size={size} crc=0x{mcu_crc:08X}, "
                f"got size={info_after['app_size']} crc=0x{info_after['app_crc']:08X}"
            )

        pass_result["success"] = True
        return pass_result

    def one_round(
        self,
        index: int,
        total: int,
        chunk_size: int,
        delay_ms: int,
        verify_retries: int,
        retry_delay_ms: int,
        write_mode: str,
        retry_write_mode: str,
        status_window_packets: int,
    ) -> dict[str, Any]:
        start_ms = now_ms()
        round_result: dict[str, Any] = {"round": index, "started_at_ms": start_ms}
        payload = self.plan["payload"]
        size = self.plan["size"]
        verify_crc = self.plan["verify_crc"]
        mcu_crc = self.plan["mcu_crc"]
        version = self.plan["version"]

        self.log(f"\n=== Round {index}/{total} ===")
        self.connect_ble()
        initial = self.probe_mode(expected=None, tries=8, label="initial")
        round_result["initial_probe"] = initial
        if not initial["success"]:
            raise RuntimeError("initial handshake failed")

        if initial["magic"] == APP_MAGIC:
            self.log("  APP -> Boot")
            enter = self.send_wait(0x03, b"", timeout_ms=2500)
            round_result["enter_boot"] = enter
            self.require_ack0("enter boot", enter)
            boot_probe = self.probe_mode(expected=BOOT_MAGIC, tries=25, label="wait boot")
        elif initial["magic"] == BOOT_MAGIC:
            self.log("  already in Boot")
            boot_probe = initial
        else:
            raise RuntimeError(f"unknown magic: {initial['magic']!r}")
        round_result["boot_probe"] = boot_probe
        if not boot_probe["success"]:
            raise RuntimeError("boot handshake failed")

        info_before_resp = self.send_wait(0x02, b"", timeout_ms=5000)
        info_before = parse_info(info_before_resp)
        round_result["info_before"] = info_before
        if not info_before:
            raise RuntimeError(f"get info before write failed: {info_before_resp}")
        app_addr = info_before["app_start"] or self.app_addr
        if app_addr != self.app_addr:
            self.log(f"  app_start from Boot: 0x{app_addr:08X}")

        write_passes = []
        write_pass = self.write_and_verify(
            app_addr,
            chunk_size,
            delay_ms,
            pass_index=1,
            write_mode=write_mode,
            status_window_packets=status_window_packets,
        )
        write_passes.append(write_pass)
        for retry in range(1, verify_retries + 1):
            if write_pass.get("success"):
                break
            # A final CRC failure means the no-ACK stream likely overran the BLE UART path.
            # Re-erase and rewrite with either ACKs or a more conservative cadence.
            conservative_delay = max(delay_ms, retry_delay_ms)
            self.log(
                f"  verify err={write_pass.get('verify_err')}, "
                f"rewrite pass {retry + 1} with mode={retry_write_mode}, "
                f"delay={conservative_delay}ms"
            )
            write_pass = self.write_and_verify(
                app_addr,
                chunk_size,
                conservative_delay,
                pass_index=retry + 1,
                write_mode=retry_write_mode,
                status_window_packets=status_window_packets,
            )
            write_passes.append(write_pass)
        round_result["write_passes"] = write_passes
        if not write_pass.get("success"):
            raise RuntimeError(f"verify failed after {len(write_passes)} write pass(es): {write_pass}")

        write = write_pass["write"]
        round_result["write"] = write
        round_result["verify"] = write_pass["verify"]
        round_result["info_after"] = write_pass["info_after"]

        reset = self.send_wait(0x07, b"", timeout_ms=1500)
        round_result["reset"] = reset
        self.require_ack0("reset", reset)
        time.sleep(0.8)

        app_probe = self.probe_mode(expected=APP_MAGIC, tries=25, label="wait app")
        round_result["app_probe"] = app_probe
        if not app_probe["success"]:
            raise RuntimeError("APP did not respond after reset")

        status = self.api.call("debug_get_status", [], timeout=8)
        round_result["status_after"] = status
        round_result["elapsed_s"] = round((now_ms() - start_ms) / 1000.0, 3)
        round_result["success"] = True
        self.log(
            "  PASS "
            f"write={write.get('time')}s speed={write.get('speed')}KB/s "
            f"boot_try={boot_probe.get('tries')} app_try={app_probe.get('tries')}"
        )
        return round_result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default=DEFAULT_API, help="Local API base URL")
    parser.add_argument("--mac", default=DEFAULT_MAC, help="BLE MAC address")
    parser.add_argument("--firmware", default=DEFAULT_FW, help="APP .bin path")
    parser.add_argument("--app-addr", default="0x08008000", help="Fallback APP start address")
    parser.add_argument("--rounds", type=int, default=1, help="Closed-loop count")
    parser.add_argument("--chunk-size", type=int, default=40, help="Write chunk size")
    parser.add_argument("--delay-ms", type=int, default=15, help="Requested inter-packet delay")
    parser.add_argument("--verify-retries", type=int, default=1, help="Rewrite retry count on final CRC failure")
    parser.add_argument("--retry-delay-ms", type=int, default=10, help="Inter-packet delay for CRC-failure rewrite")
    parser.add_argument("--write-mode", choices=("fast", "acked"), default="fast", help="First write mode")
    parser.add_argument(
        "--status-window-packets",
        type=int,
        default=1,
        help="For fast BLE writes: 1=per-packet ACK, N=query Boot status every N packets, 0=final CRC only",
    )
    parser.add_argument(
        "--retry-write-mode",
        choices=("fast", "acked"),
        default="acked",
        help="Rewrite mode after final CRC failure",
    )
    parser.add_argument("--out", default="", help="Result JSON path")
    parser.add_argument("--quiet", action="store_true", help="Reduce console output")
    args = parser.parse_args()

    firmware_path = Path(args.firmware)
    firmware = firmware_path.read_bytes()
    plan = firmware_plan(firmware)
    app_addr = int(str(args.app_addr), 0)
    out_path = Path(args.out) if args.out else Path("logs") / (
        "ble_upgrade_loop_" + time.strftime("%Y%m%d-%H%M%S") + ".json"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)

    summary: dict[str, Any] = {
        "source_class": "project-owned",
        "api": args.api,
        "mac": args.mac,
        "firmware": str(firmware_path),
        "firmware_bytes": len(firmware),
        "plan": {
            "source": plan["source"],
            "size": plan["size"],
            "verify_crc": f"0x{plan['verify_crc']:08X}",
            "mcu_crc": f"0x{plan['mcu_crc']:08X}",
            "version": f"0x{plan['version']:08X}",
            "meta": plan["meta"],
        },
        "rounds_requested": args.rounds,
        "rounds": [],
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }

    print(
        f"Firmware {firmware_path} size={plan['size']} "
        f"verify=0x{plan['verify_crc']:08X} mcu=0x{plan['mcu_crc']:08X} "
        f"source={plan['source']}"
    )
    loop = UpgradeLoop(Api(args.api), args.mac, plan, app_addr, quiet=args.quiet)

    failures = 0
    for index in range(1, args.rounds + 1):
        try:
            result = loop.one_round(
                index,
                args.rounds,
                args.chunk_size,
                args.delay_ms,
                args.verify_retries,
                args.retry_delay_ms,
                args.write_mode,
                args.retry_write_mode,
                args.status_window_packets,
            )
        except Exception as exc:
            failures += 1
            result = {
                "round": index,
                "success": False,
                "error": str(exc),
                "elapsed_s": None,
            }
            print(f"  FAIL round {index}: {exc}", flush=True)
            try:
                result["status_after_error"] = loop.api.call("debug_get_status", [], timeout=8)
            except Exception as status_exc:
                result["status_error"] = str(status_exc)
        finally:
            try:
                loop.api.call("upgrade_end", [], timeout=8)
            except Exception:
                pass
        summary["rounds"].append(result)
        out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        if failures:
            break

    summary["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    summary["rounds_passed"] = sum(1 for item in summary["rounds"] if item.get("success"))
    summary["rounds_failed"] = failures
    summary["success"] = failures == 0 and summary["rounds_passed"] == args.rounds
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\nResult: {summary['rounds_passed']}/{args.rounds} passed")
    print(f"JSON: {out_path}")
    return 0 if summary["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
