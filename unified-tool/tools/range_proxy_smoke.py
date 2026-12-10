#!/usr/bin/env python3
"""Rangefinder upgrade proxy smoke loop through the local GreenLaser API.

Source class: project-owned
Truth source: docs/RANGEFINDER_UPGRADE_PROXY_FLOW.md + web_api/debug_api.py.

This script verifies the main-controller UART2(BLE)<->UART1 rangefinder proxy
without clicking the UI. It does not flash the rangefinder yet; it proves the
transport state machine: status -> start -> keepalive/status -> stop.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
import urllib.error
import urllib.request
from typing import Any


DEFAULT_API = "http://127.0.0.1:8766"


class Api:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    def call(self, method: str, params: list[Any] | None = None, timeout: float = 10.0) -> dict[str, Any]:
        body = json.dumps({"method": method, "params": params or []}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/call",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))


def compact(result: dict[str, Any]) -> str:
    keep = {
        "success": result.get("success"),
        "error": result.get("error"),
        "session_id": result.get("session_id"),
        "state": result.get("state"),
        "active": result.get("active"),
        "target": result.get("target"),
        "baud": result.get("baud"),
        "idle_ms": result.get("idle_ms"),
        "total_ms": result.get("total_ms"),
        "elapsed_ms": result.get("elapsed_ms"),
        "idle_elapsed_ms": result.get("idle_elapsed_ms"),
        "raw": result.get("raw"),
    }
    return json.dumps({k: v for k, v in keep.items() if v is not None}, ensure_ascii=False)


def require_ok(name: str, result: dict[str, Any]) -> None:
    if not result.get("success"):
        raise RuntimeError(f"{name} failed: {compact(result)}")


def run_once(api: Api, args: argparse.Namespace, index: int) -> dict[str, Any]:
    session = (args.session or random.randint(1, 0x7FFFFFFF)) & 0xFFFFFFFF
    params = [args.target, args.baud, args.idle_ms, args.total_ms, session]
    started = False
    result: dict[str, Any] = {"index": index, "session_id": session}

    print(f"\n[{index}/{args.loops}] session=0x{session:08X}", flush=True)
    try:
        status0 = api.call("upgrade_proxy_status", params, timeout=args.rpc_timeout)
        result["status_before"] = status0
        print("  status-before:", compact(status0), flush=True)

        start_params = params + [args.force, args.timeout_ms]
        start = api.call("upgrade_proxy_start", start_params, timeout=max(args.rpc_timeout, args.timeout_ms / 1000 + 2))
        result["start"] = start
        print("  start:        ", compact(start), flush=True)
        require_ok("start", start)
        started = True

        for tick in range(args.keepalives):
            if tick:
                time.sleep(args.keepalive_interval_ms / 1000)
            keepalive = api.call("upgrade_proxy_keepalive", params, timeout=args.rpc_timeout)
            result.setdefault("keepalive", []).append(keepalive)
            print(f"  keepalive-{tick + 1}: ", compact(keepalive), flush=True)
            require_ok("keepalive", keepalive)

        status1 = api.call("upgrade_proxy_status", params, timeout=args.rpc_timeout)
        result["status_active"] = status1
        print("  status-active:", compact(status1), flush=True)
        require_ok("status-active", status1)
        if not status1.get("active"):
            raise RuntimeError(f"proxy did not stay active: {compact(status1)}")

        result["success"] = True
        return result
    finally:
        if started or args.always_stop:
            try:
                stop = api.call("upgrade_proxy_stop", params, timeout=args.rpc_timeout)
                result["stop"] = stop
                print("  stop:         ", compact(stop), flush=True)
            except Exception as exc:
                result["stop_error"] = repr(exc)
                print(f"  stop-error:   {exc!r}", flush=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Smoke-test main-controller rangefinder proxy API.")
    parser.add_argument("--base", default=DEFAULT_API, help=f"API base URL, default {DEFAULT_API}")
    parser.add_argument("--target", default="range", choices=["range", "main"], help="proxy target")
    parser.add_argument("--baud", type=int, default=460800, help="UART1 proxy baud")
    parser.add_argument("--idle-ms", type=int, default=60000, help="proxy idle timeout")
    parser.add_argument("--total-ms", type=int, default=300000, help="proxy total timeout")
    parser.add_argument("--session", type=lambda x: int(x, 0), default=0, help="fixed session id")
    parser.add_argument("--loops", type=int, default=1, help="repeat count")
    parser.add_argument("--keepalives", type=int, default=1, help="keepalive count inside each loop")
    parser.add_argument("--keepalive-interval-ms", type=int, default=200, help="delay between keepalives")
    parser.add_argument("--timeout-ms", type=int, default=3000, help="firmware response timeout in API")
    parser.add_argument("--rpc-timeout", type=float, default=8.0, help="HTTP RPC timeout in seconds")
    parser.add_argument("--force", action="store_true", help="force start even if a stale proxy session exists")
    parser.add_argument("--always-stop", action="store_true", help="send stop even if start failed")
    parser.add_argument("--ble-mac", default="", help="optional BLE MAC/address to connect before the loop")
    parser.add_argument("--disconnect-first", action="store_true", help="disconnect current serial/BLE before BLE connect")
    parser.add_argument("--disconnect-after", action="store_true", help="disconnect after all loops")
    parser.add_argument("--connect-timeout", type=float, default=30.0, help="BLE connect HTTP timeout in seconds")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    api = Api(args.base)
    started = time.monotonic()
    results: list[dict[str, Any]] = []

    try:
        status = api.call("debug_get_status", [], timeout=args.rpc_timeout)
        print("backend:", json.dumps(status, ensure_ascii=False), flush=True)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"backend unavailable: {exc!r}", file=sys.stderr)
        return 2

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
            print("BLE connect failed", file=sys.stderr)
            return 3

    for index in range(1, args.loops + 1):
        try:
            results.append(run_once(api, args, index))
        except Exception as exc:
            print(f"loop {index} failed: {exc}", file=sys.stderr)
            results.append({"index": index, "success": False, "error": str(exc)})
            break
        if index < args.loops:
            time.sleep(0.3)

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
