#!/usr/bin/env python3
"""Legacy jswyll rangefinder IAP loop through main-controller BLE proxy.

Source class: project-owned
Truth source: docs/RANGEFINDER_UPGRADE_PROXY_FLOW.md + web_api/debug_api.py.

Important:
  This script is for the old weiyingi2/jswyll 5A A5 IAP only. The qiangmiao
  measurement board is MCU_Slave/N32G430 and currently has no independent Boot.
  It is disabled by default to avoid flashing the wrong protocol.

Legacy flow per loop:
  optional BLE connect -> upgrade_start -> proxy_start(UART1) ->
  range_iap_flash(jswyll 5A A5 protocol) -> proxy_stop -> upgrade_end.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


DEFAULT_API = "http://127.0.0.1:8766"
DEFAULT_FW = ""
APP_BASE = 0x08002000
APP_END = 0x0800FBFF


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
            return json.loads(resp.read().decode("utf-8", errors="replace"))


def parse_intel_hex(path: Path, app_base: int, app_end: int) -> tuple[bytes, int, int]:
    records: dict[int, int] = {}
    upper = 0
    min_addr: int | None = None
    max_addr: int | None = None
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        if not line.startswith(":"):
            raise ValueError(f"invalid HEX line: {line[:80]}")
        count = int(line[1:3], 16)
        addr16 = int(line[3:7], 16)
        rectype = int(line[7:9], 16)
        data = bytes.fromhex(line[9:9 + count * 2])
        checksum = int(line[9 + count * 2:11 + count * 2], 16)
        if ((count + (addr16 >> 8) + (addr16 & 0xFF) + rectype + sum(data) + checksum) & 0xFF) != 0:
            raise ValueError(f"HEX checksum failed: {line[:80]}")
        if rectype == 0x00:
            base = upper + addr16
            for i, byte_val in enumerate(data):
                addr = base + i
                if app_base <= addr <= app_end:
                    records[addr] = byte_val
                    min_addr = addr if min_addr is None else min(min_addr, addr)
                    max_addr = addr if max_addr is None else max(max_addr, addr)
        elif rectype == 0x01:
            break
        elif rectype == 0x02:
            if count != 2:
                raise ValueError("invalid HEX type 02")
            upper = int.from_bytes(data, "big") << 4
        elif rectype == 0x04:
            if count != 2:
                raise ValueError("invalid HEX type 04")
            upper = int.from_bytes(data, "big") << 16

    if min_addr is None or max_addr is None:
        raise ValueError(f"HEX has no data in app range 0x{app_base:08X}-0x{app_end:08X}")
    size = max_addr - min_addr + 1
    payload = bytearray([0xFF] * size)
    for addr, byte_val in records.items():
        payload[addr - min_addr] = byte_val
    return bytes(payload), min_addr, max_addr


def read_firmware(path: Path, app_base: int, app_end: int) -> tuple[bytes, int, int]:
    if not path.exists():
        raise FileNotFoundError(path)
    if path.suffix.lower() == ".hex":
        return parse_intel_hex(path, app_base, app_end)
    data = path.read_bytes()
    if not data:
        raise ValueError(f"firmware is empty: {path}")
    return data, app_base, app_base + len(data) - 1


def compact(result: dict[str, Any] | None) -> str:
    if not isinstance(result, dict):
        return str(result)
    keep = {
        "success": result.get("success"),
        "error": result.get("error"),
        "state": result.get("state"),
        "state_name": result.get("state_name"),
        "err_name": result.get("err_name"),
        "profile": result.get("profile"),
        "written": result.get("written"),
        "total": result.get("total"),
        "packets": result.get("packets"),
        "time": result.get("time"),
        "speed": result.get("speed"),
        "address": result.get("address"),
        "status_hex": result.get("status_hex"),
        "session_id": result.get("session_id"),
        "baud": result.get("baud"),
        "raw": result.get("raw"),
    }
    return json.dumps({k: v for k, v in keep.items() if v is not None}, ensure_ascii=False)


def require_ok(name: str, result: dict[str, Any]) -> None:
    if not isinstance(result, dict) or not result.get("success"):
        raise RuntimeError(f"{name} failed: {compact(result)}")


def run_loop(api: Api, args: argparse.Namespace, firmware: bytes, start_addr: int, index: int) -> dict[str, Any]:
    session = random.randint(1, 0x7FFFFFFF)
    params = ["range", args.proxy_baud, args.idle_ms, args.total_ms, session]
    result: dict[str, Any] = {"index": index, "session_id": session}
    proxy_started = False
    io_held = False

    print(f"\n[{index}/{args.loops}] session=0x{session:08X}", flush=True)
    try:
        st = api.call("debug_get_status", [], timeout=args.rpc_timeout)
        result["status"] = st
        print("  status:", compact(st), flush=True)
        if not st.get("connected"):
            raise RuntimeError("backend is not connected to BLE/serial")

        start_io = api.call("upgrade_start", [], timeout=args.rpc_timeout)
        result["upgrade_start"] = start_io
        require_ok("upgrade_start", start_io if isinstance(start_io, dict) else {"success": True})
        io_held = True

        proxy = api.call(
            "upgrade_proxy_start",
            params + [True, args.proxy_timeout_ms],
            timeout=max(args.rpc_timeout, args.proxy_timeout_ms / 1000 + 2),
        )
        result["proxy_start"] = proxy
        print("  proxy-start:", compact(proxy), flush=True)
        require_ok("proxy_start", proxy)
        proxy_started = True

        started = time.monotonic()
        flash = api.call(
            "range_iap_flash",
            [
                firmware.hex(),
                start_addr,
                args.profile,
                args.app_end,
                0x400,
                args.begin_timeout_ms,
                args.begin_interval_ms,
                args.begin_reply_wait_ms,
                args.sector_timeout_ms,
                not args.no_soft_reset,
                args.soft_reset_count,
                args.soft_reset_gap_ms,
                args.post_begin_settle_ms,
                args.write_chunk_size,
                args.write_chunk_gap_ms,
                args.rearrange_code,
            ],
            timeout=args.flash_timeout,
        )
        result["flash"] = flash
        print("  flash:", compact(flash), flush=True)
        require_ok("range_iap_flash", flash)
        result["elapsed_s"] = round(time.monotonic() - started, 3)
        result["success"] = True
        return result
    finally:
        if proxy_started or args.always_stop:
            try:
                stop = api.call("upgrade_proxy_stop", params, timeout=args.rpc_timeout)
                result["proxy_stop"] = stop
                print("  proxy-stop:", compact(stop), flush=True)
            except Exception as exc:
                result["proxy_stop_error"] = repr(exc)
                print(f"  proxy-stop-error: {exc!r}", flush=True)
        if io_held:
            try:
                end = api.call("upgrade_end", [], timeout=args.rpc_timeout)
                result["upgrade_end"] = end
            except Exception as exc:
                result["upgrade_end_error"] = repr(exc)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run legacy jswyll rangefinder IAP upgrades through BLE proxy.")
    parser.add_argument("--base", default=DEFAULT_API, help=f"API base URL, default {DEFAULT_API}")
    parser.add_argument("--firmware", default=DEFAULT_FW, help="legacy jswyll rangefinder .hex/.bin firmware")
    parser.add_argument("--allow-legacy-jswyll", action="store_true", help="explicitly enable old weiyingi2/jswyll protocol")
    parser.add_argument("--loops", type=int, default=5, help="closed-loop repeat count")
    parser.add_argument("--ble-mac", default="", help="optional BLE MAC/address to connect before loops")
    parser.add_argument("--disconnect-first", action="store_true", help="disconnect before BLE connect")
    parser.add_argument("--disconnect-after", action="store_true", help="disconnect after loops")
    parser.add_argument("--profile", choices=["20b", "17b", "auto"], default="20b", help="jswyll BEGIN profile")
    parser.add_argument("--app-base", type=lambda x: int(x, 0), default=APP_BASE)
    parser.add_argument("--app-end", type=lambda x: int(x, 0), default=APP_END)
    parser.add_argument("--proxy-baud", type=int, default=460800, help="main UART1 baud while proxying old range boot")
    parser.add_argument("--idle-ms", type=int, default=60000)
    parser.add_argument("--total-ms", type=int, default=300000)
    parser.add_argument("--proxy-timeout-ms", type=int, default=3000)
    parser.add_argument("--begin-timeout-ms", type=int, default=15000)
    parser.add_argument("--begin-interval-ms", type=int, default=150)
    parser.add_argument("--begin-reply-wait-ms", type=int, default=1200)
    parser.add_argument("--sector-timeout-ms", type=int, default=8000)
    parser.add_argument("--no-soft-reset", action="store_true", help="do not send app soft-reset before BEGIN flood")
    parser.add_argument("--soft-reset-count", type=int, default=2)
    parser.add_argument("--soft-reset-gap-ms", type=int, default=8)
    parser.add_argument("--post-begin-settle-ms", type=int, default=500)
    parser.add_argument("--write-chunk-size", type=int, default=160, help="split each 1041B PROGRAM frame into chunks")
    parser.add_argument("--write-chunk-gap-ms", type=int, default=0)
    parser.add_argument("--rearrange-code", type=lambda x: int(x, 0), default=0)
    parser.add_argument("--rpc-timeout", type=float, default=8.0)
    parser.add_argument("--connect-timeout", type=float, default=30.0)
    parser.add_argument("--flash-timeout", type=float, default=300.0)
    parser.add_argument("--always-stop", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not args.allow_legacy_jswyll:
        print(
            "disabled: qiangmiao measurement board is MCU_Slave/N32G430 and has no independent Boot yet; "
            "old weiyingi2/jswyll IAP is disabled by default.",
            file=sys.stderr,
        )
        return 2
    if not args.firmware:
        print("firmware is required when --allow-legacy-jswyll is used", file=sys.stderr)
        return 2
    firmware_path = Path(args.firmware)
    try:
        firmware, start_addr, max_addr = read_firmware(firmware_path, args.app_base, args.app_end)
    except Exception as exc:
        print(f"firmware load failed: {exc}", file=sys.stderr)
        return 2

    if start_addr != args.app_base:
        print(f"firmware start mismatch: 0x{start_addr:08X} != 0x{args.app_base:08X}", file=sys.stderr)
        return 2
    print(
        f"firmware: {firmware_path} start=0x{start_addr:08X} end=0x{max_addr:08X} "
        f"size={len(firmware)}B",
        flush=True,
    )

    api = Api(args.base)
    try:
        status = api.call("debug_get_status", [], timeout=args.rpc_timeout)
        print("backend:", json.dumps(status, ensure_ascii=False), flush=True)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"backend unavailable: {exc!r}", file=sys.stderr)
        return 3

    if args.ble_mac:
        if args.disconnect_first:
            try:
                disc = api.call("debug_disconnect", [], timeout=args.rpc_timeout)
                print("disconnect-first:", json.dumps(disc, ensure_ascii=False), flush=True)
                time.sleep(0.5)
            except Exception as exc:
                print(f"disconnect-first error: {exc!r}", flush=True)
        conn = api.call("debug_connect_ble", [args.ble_mac, None, True], timeout=args.connect_timeout)
        print("connect-ble:", json.dumps(conn, ensure_ascii=False), flush=True)
        if not conn.get("success"):
            return 4

    started = time.monotonic()
    results: list[dict[str, Any]] = []
    for index in range(1, args.loops + 1):
        try:
            results.append(run_loop(api, args, firmware, start_addr, index))
        except Exception as exc:
            print(f"loop {index} failed: {exc}", file=sys.stderr)
            results.append({"index": index, "success": False, "error": str(exc)})
            break
        if index < args.loops:
            time.sleep(0.8)

    if args.disconnect_after:
        try:
            disc = api.call("debug_disconnect", [], timeout=args.rpc_timeout)
            print("disconnect-after:", json.dumps(disc, ensure_ascii=False), flush=True)
        except Exception as exc:
            print(f"disconnect-after error: {exc!r}", flush=True)

    passed = sum(1 for item in results if item.get("success"))
    summary = {
        "success": passed == args.loops,
        "passed": passed,
        "loops": args.loops,
        "elapsed_s": round(time.monotonic() - started, 3),
    }
    print("\nsummary:", json.dumps(summary, ensure_ascii=False), flush=True)
    return 0 if summary["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
