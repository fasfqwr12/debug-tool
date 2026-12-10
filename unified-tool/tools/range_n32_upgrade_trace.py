#!/usr/bin/env python3
"""Closed-loop traced upgrade for qingmiao N32 rangefinder Boot.

Source class: project-owned
Truth source: docs/RANGEFINDER_UPGRADE_PROXY_FLOW.md + web_api/debug_api.py.

This script drives the same backend APIs as the UI, but records each stage:
backend status, proxy start, App->Boot command, Boot probe, erase/write/CRC,
Boot enter-app, proxy stop, and upgrade_end cleanup.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import json
import random
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any


DEFAULT_API = "http://127.0.0.1:8766"
DEFAULT_FW = (
    r"E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507"
    r"\MCU_Slave\Keil_project\output\SP56622-mMod-N32G430_v01p2.hex"
)
DEFAULT_OUT_DIR = r"E:\phase1\debug_toll\unified-tool\data\range_n32_upgrade_traces"

APP_BASE = 0x08002000
APP_END = 0x0800F7FF
BOOT_BAUD = 460800
APP_BAUDS = (460800,)


class Api:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    def call(self, method: str, params: list[Any] | None = None, timeout: float = 30.0) -> dict[str, Any]:
        body = json.dumps({"method": method, "params": params or []}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/call",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            decoded = resp.read().decode("utf-8", errors="replace")
        data = json.loads(decoded)
        return data if isinstance(data, dict) else {"success": False, "error": f"bad api result: {data!r}"}


class Trace:
    def __init__(self, out_dir: Path, prefix: str) -> None:
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.jsonl_path = out_dir / f"{prefix}_{stamp}.jsonl"
        self.summary_path = out_dir / f"{prefix}_{stamp}_summary.json"
        self.csv_path = out_dir / f"{prefix}_{stamp}_summary.csv"
        self.started = time.monotonic()
        self.rows: list[dict[str, Any]] = []

    def emit(self, loop: int, stage: str, ok: bool | None = None, **data: Any) -> None:
        rec = {
            "ts": round(time.time(), 3),
            "elapsed_s": round(time.monotonic() - self.started, 3),
            "loop": loop,
            "stage": stage,
        }
        if ok is not None:
            rec["ok"] = bool(ok)
        rec.update(data)
        self.rows.append(rec)
        with self.jsonl_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        status = "OK" if ok is True else ("FAIL" if ok is False else "..")
        msg = data.get("error") or data.get("state") or data.get("detail") or ""
        print(f"[{status}] loop={loop} {stage} {msg}".rstrip(), flush=True)

    def write_summary(self, summary: dict[str, Any]) -> None:
        summary = dict(summary)
        summary["jsonl"] = str(self.jsonl_path)
        summary["csv"] = str(self.csv_path)
        self.summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        fields = [
            "loop",
            "success",
            "failed_stage",
            "error",
            "firmware_bytes",
            "packets",
            "crc32",
            "time",
            "speed",
        ]
        with self.csv_path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            for row in summary.get("loops_detail", []):
                writer.writerow({k: row.get(k, "") for k in fields})


def compact(result: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(result, dict):
        return {"value": result}
    keys = [
        "success",
        "error",
        "state",
        "state_name",
        "status",
        "status_name",
        "mode",
        "active",
        "target",
        "baud",
        "session_id",
        "written",
        "total",
        "packets",
        "packet_index",
        "address",
        "crc",
        "crc32",
        "time",
        "elapsed_s",
        "speed",
        "app_base",
        "app_end",
        "reported_app_base",
        "reported_app_end",
        "reported_page_size",
        "boot_version",
    ]
    return {k: result.get(k) for k in keys if result.get(k) is not None}


def parse_intel_hex(path: Path, app_base: int, app_end: int) -> tuple[int, bytes, int, int]:
    data: dict[int, int] = {}
    upper = 0
    seg = 0
    min_addr: int | None = None
    max_addr: int | None = None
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
        if (sum(rec) & 0xFF) != 0:
            raise ValueError(f"{path}:{lineno}: checksum error")
        if rectype == 0x00:
            base = upper + seg + offset
            for i, byte in enumerate(payload):
                addr = base + i
                if app_base <= addr <= app_end:
                    data[addr] = byte
                    min_addr = addr if min_addr is None else min(min_addr, addr)
                    max_addr = addr if max_addr is None else max(max_addr, addr)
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
    if min_addr is None or max_addr is None:
        raise ValueError(f"{path}: no data in 0x{app_base:08X}-0x{app_end:08X}")
    image = bytearray([0xFF]) * (max_addr - min_addr + 1)
    for addr, byte in data.items():
        image[addr - min_addr] = byte
    return min_addr, bytes(image), min_addr, max_addr


def load_firmware(path: Path, app_base: int, app_end: int, bin_start: int) -> tuple[int, bytes, int, int]:
    if not path.exists():
        raise FileNotFoundError(path)
    suffix = path.suffix.lower()
    if suffix == ".hex":
        start, payload, min_addr, max_addr = parse_intel_hex(path, app_base, app_end)
    elif suffix == ".bin":
        payload = path.read_bytes()
        if not payload:
            raise ValueError(f"{path}: empty firmware")
        start = bin_start
        min_addr = start
        max_addr = start + len(payload) - 1
    else:
        raise ValueError("firmware must be .hex or .bin")
    if start != app_base:
        raise ValueError(f"range App start must be 0x{app_base:08X}, got 0x{start:08X}")
    if max_addr > app_end:
        raise ValueError(f"range App exceeds app end: 0x{max_addr:08X} > 0x{app_end:08X}")
    return start, payload, min_addr, max_addr


def call_step(
    api: Api,
    trace: Trace,
    loop: int,
    stage: str,
    method: str,
    params: list[Any] | None = None,
    timeout: float = 30.0,
    require_success: bool = True,
) -> dict[str, Any]:
    t0 = time.monotonic()
    try:
        result = api.call(method, params, timeout=timeout)
    except Exception as exc:
        elapsed = round(time.monotonic() - t0, 3)
        trace.emit(loop, stage, False, method=method, elapsed_s=elapsed, error=repr(exc))
        raise
    elapsed = round(time.monotonic() - t0, 3)
    ok = bool(result.get("success")) if "success" in result else True
    trace.emit(loop, stage, ok, method=method, elapsed_s=elapsed, **compact(result))
    if require_success and not ok:
        raise RuntimeError(result.get("error") or f"{stage} failed")
    return result


def start_proxy(api: Api, trace: Trace, loop: int, baud: int, session: int, args: argparse.Namespace, label: str) -> dict[str, Any]:
    params = ["range", baud, args.idle_ms, args.total_ms, session, True, args.proxy_timeout_ms]
    return call_step(
        api,
        trace,
        loop,
        label,
        "upgrade_proxy_start",
        params,
        timeout=max(args.rpc_timeout, args.proxy_timeout_ms / 1000 + 2),
    )


def stop_proxy(api: Api, trace: Trace, loop: int, baud: int, session: int, args: argparse.Namespace, label: str) -> dict[str, Any]:
    params = ["range", baud, args.idle_ms, args.total_ms, session, args.proxy_timeout_ms]
    return call_step(
        api,
        trace,
        loop,
        label,
        "upgrade_proxy_stop",
        params,
        timeout=max(args.rpc_timeout, args.proxy_timeout_ms / 1000 + 2),
        require_success=False,
    )


def progress_poller(api: Api, trace: Trace, loop: int, future: concurrent.futures.Future, args: argparse.Namespace) -> None:
    last_key: tuple[Any, ...] | None = None
    while not future.done():
        time.sleep(args.progress_interval_ms / 1000)
        try:
            progress = api.call("upgrade_write_progress", [], timeout=args.rpc_timeout)
        except Exception as exc:
            trace.emit(loop, "progress_poll", None, error=repr(exc))
            continue
        key = (
            progress.get("state"),
            progress.get("written"),
            progress.get("total"),
            progress.get("packet_index"),
            progress.get("address"),
        )
        if key == last_key:
            continue
        last_key = key
        trace.emit(loop, "progress", None, **compact(progress))


def ensure_boot(api: Api, trace: Trace, loop: int, session: int, args: argparse.Namespace) -> bool:
    proxy_active = False
    try:
        start_proxy(api, trace, loop, args.boot_baud, session, args, "proxy_start_boot_probe")
        proxy_active = True
        time.sleep(args.settle_ms / 1000)
        probe = call_step(
            api,
            trace,
            loop,
            "boot_probe_initial",
            "range_n32_boot_probe",
            [args.boot_probe_ms],
            timeout=max(args.rpc_timeout, args.boot_probe_ms / 1000 + 2),
            require_success=False,
        )
        if probe.get("success"):
            return True
    finally:
        if proxy_active:
            stop_proxy(api, trace, loop, args.boot_baud, session, args, "proxy_stop_boot_probe")

    app_bauds = []
    for baud in [args.app_baud, *args.app_bauds]:
        baud_i = int(baud)
        if baud_i > 0 and baud_i not in app_bauds:
            app_bauds.append(baud_i)

    for baud in app_bauds:
        start_proxy(api, trace, loop, baud, session, args, f"proxy_start_app_{baud}")
        try:
            call_step(
                api,
                trace,
                loop,
                f"enter_boot_038_{baud}",
                "range_n32_enter_boot",
                [args.after_enter_ms],
                timeout=args.rpc_timeout,
            )
            time.sleep(args.after_enter_ms / 1000)
        finally:
            stop_proxy(api, trace, loop, baud, session, args, f"proxy_stop_app_{baud}")

        time.sleep(args.after_proxy_stop_ms / 1000)
        start_proxy(api, trace, loop, args.boot_baud, session, args, f"proxy_start_boot_after_{baud}")
        try:
            time.sleep(args.settle_ms / 1000)
            probe = call_step(
                api,
                trace,
                loop,
                f"boot_probe_after_{baud}",
                "range_n32_boot_probe",
                [args.boot_probe_ms],
                timeout=max(args.rpc_timeout, args.boot_probe_ms / 1000 + 2),
                require_success=False,
            )
            if probe.get("success"):
                return True
        finally:
            stop_proxy(api, trace, loop, args.boot_baud, session, args, f"proxy_stop_boot_after_{baud}")

    return False


def flash_in_boot(api: Api, trace: Trace, loop: int, firmware: bytes, start_addr: int, args: argparse.Namespace) -> dict[str, Any]:
    session = random.randint(1, 0x7FFFFFFF)
    start_proxy(api, trace, loop, args.boot_baud, session, args, "proxy_start_flash")
    try:
        firmware_hex = firmware.hex()
        params = [
            firmware_hex,
            start_addr,
            args.app_end,
            args.chunk_size,
            True,
            args.boot_probe_ms,
            args.erase_timeout_ms,
            args.write_timeout_ms,
            args.verify_timeout_ms,
            not args.no_reset_after,
        ]
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(api.call, "range_n32_boot_flash", params, args.flash_timeout)
            progress_poller(api, trace, loop, future, args)
            result = future.result(timeout=1)
        trace.emit(loop, "flash_result", bool(result.get("success")), **compact(result))
        if not result.get("success"):
            raise RuntimeError(result.get("error") or "flash failed")
        return result
    finally:
        stop_proxy(api, trace, loop, args.boot_baud, session, args, "proxy_stop_flash")


def run_loop(api: Api, trace: Trace, loop: int, firmware: bytes, start_addr: int, args: argparse.Namespace) -> dict[str, Any]:
    detail: dict[str, Any] = {"loop": loop, "success": False}
    io_held = False
    session = random.randint(1, 0x7FFFFFFF)
    try:
        call_step(api, trace, loop, "backend_status", "debug_get_status", [], timeout=args.rpc_timeout, require_success=False)
        call_step(api, trace, loop, "upgrade_start", "upgrade_start", [], timeout=args.rpc_timeout, require_success=False)
        io_held = True

        if not ensure_boot(api, trace, loop, session, args):
            raise RuntimeError("range N32 Boot not detected after initial probe and 0x38 enter-Boot attempts")

        if args.probe_only:
            detail.update({"success": True, "time": 0, "speed": 0})
            return detail

        result = flash_in_boot(api, trace, loop, firmware, start_addr, args)
        detail.update(compact(result))
        detail["success"] = True
        return detail
    except Exception as exc:
        detail["failed_stage"] = trace.rows[-1]["stage"] if trace.rows else "unknown"
        detail["error"] = str(exc)
        trace.emit(loop, "loop_failed", False, error=str(exc), failed_stage=detail["failed_stage"])
        return detail
    finally:
        if io_held:
            call_step(api, trace, loop, "upgrade_end", "upgrade_end", [], timeout=args.rpc_timeout, require_success=False)
        if loop < args.loops:
            time.sleep(args.loop_gap_ms / 1000)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Trace qingmiao N32 rangefinder upgrade loop through backend API.")
    parser.add_argument("--base", default=DEFAULT_API)
    parser.add_argument("--firmware", default=DEFAULT_FW)
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    parser.add_argument("--loops", type=int, default=1)
    parser.add_argument("--probe-only", action="store_true", help="only prove proxy + Boot handshake, do not flash")
    parser.add_argument("--ble-mac", default="", help="optional BLE MAC/address to connect before loops")
    parser.add_argument("--ble-name", default="E104-BT5005A", help="BLE advertised name to scan/connect when MAC changes")
    parser.add_argument("--no-ble-connect", action="store_true", help="reuse the current backend connection")
    parser.add_argument("--ble-quick", action="store_true", help="use direct cached MAC connection; only useful for stable addresses")
    parser.add_argument("--disconnect-first", action="store_true")
    parser.add_argument("--disconnect-after", action="store_true")
    parser.add_argument("--app-base", type=lambda x: int(x, 0), default=APP_BASE)
    parser.add_argument("--app-end", type=lambda x: int(x, 0), default=APP_END)
    parser.add_argument("--bin-start", type=lambda x: int(x, 0), default=APP_BASE)
    parser.add_argument("--boot-baud", type=int, default=BOOT_BAUD)
    parser.add_argument("--app-baud", type=int, default=460800)
    parser.add_argument("--app-bauds", type=int, nargs="*", default=list(APP_BAUDS))
    parser.add_argument("--chunk-size", type=int, default=512)
    parser.add_argument("--no-reset-after", action="store_true")
    parser.add_argument("--idle-ms", type=int, default=60000)
    parser.add_argument("--total-ms", type=int, default=300000)
    parser.add_argument("--proxy-timeout-ms", type=int, default=3000)
    parser.add_argument("--boot-probe-ms", type=int, default=1200)
    parser.add_argument("--erase-timeout-ms", type=int, default=8000)
    parser.add_argument("--write-timeout-ms", type=int, default=2500)
    parser.add_argument("--verify-timeout-ms", type=int, default=12000)
    parser.add_argument("--settle-ms", type=int, default=100)
    parser.add_argument("--after-enter-ms", type=int, default=220)
    parser.add_argument("--after-proxy-stop-ms", type=int, default=100)
    parser.add_argument("--loop-gap-ms", type=int, default=1500)
    parser.add_argument("--progress-interval-ms", type=int, default=200)
    parser.add_argument("--rpc-timeout", type=float, default=8.0)
    parser.add_argument("--connect-timeout", type=float, default=30.0)
    parser.add_argument("--flash-timeout", type=float, default=420.0)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    trace = Trace(Path(args.out_dir), "range_n32_upgrade_trace")
    api = Api(args.base)

    try:
        start_addr, firmware, min_addr, max_addr = load_firmware(
            Path(args.firmware), args.app_base, args.app_end, args.bin_start
        )
    except Exception as exc:
        trace.emit(0, "firmware_load", False, firmware=args.firmware, error=str(exc))
        return 2
    trace.emit(
        0,
        "firmware_load",
        True,
        firmware=args.firmware,
        start_addr=f"0x{start_addr:08X}",
        min_addr=f"0x{min_addr:08X}",
        max_addr=f"0x{max_addr:08X}",
        firmware_bytes=len(firmware),
    )

    if args.disconnect_first:
        call_step(api, trace, 0, "disconnect_first", "debug_disconnect", [], timeout=args.rpc_timeout, require_success=False)
        time.sleep(0.5)
    if not args.no_ble_connect:
        call_step(
            api,
            trace,
            0,
            "connect_ble",
            "debug_connect_ble",
            [args.ble_mac or None, args.ble_name or None, bool(args.ble_quick and args.ble_mac)],
            timeout=args.connect_timeout,
        )

    loops_detail = []
    for loop in range(1, args.loops + 1):
        loops_detail.append(run_loop(api, trace, loop, firmware, start_addr, args))
        if not loops_detail[-1].get("success"):
            break

    if args.disconnect_after:
        call_step(api, trace, 0, "disconnect_after", "debug_disconnect", [], timeout=args.rpc_timeout, require_success=False)

    passed = sum(1 for row in loops_detail if row.get("success"))
    summary = {
        "success": passed == args.loops,
        "passed": passed,
        "loops": args.loops,
        "firmware": args.firmware,
        "firmware_bytes": len(firmware),
        "loops_detail": loops_detail,
    }
    trace.write_summary(summary)
    print("\nsummary:", json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    print(f"trace_jsonl: {trace.jsonl_path}", flush=True)
    print(f"summary_json: {trace.summary_path}", flush=True)
    print(f"summary_csv:  {trace.csv_path}", flush=True)
    return 0 if summary["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
