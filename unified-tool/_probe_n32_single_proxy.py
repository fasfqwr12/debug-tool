#!/usr/bin/env python3
"""Minimal single-proxy N32 Boot probe.

Drives the backend API exactly like the UI flow but keeps the proxy ONCE:
- start proxy ONCE at 460800
- probe first (maybe already in Boot)
- if not, send N32 App enter-Boot protocol, wait 300ms CLIENT-SIDE
- probe again up to 4 retries
- stop proxy ONCE

Usage: python _probe_n32_single_proxy.py
"""
from __future__ import annotations
import json, sys, time, urllib.request, urllib.error

BASE = "http://127.0.0.1:8766"
BAUD = 460800
SESSION = 0x1234C0DE & 0xFFFFFFFF


def call(method: str, params: list | None = None, timeout: float = 15.0):
    body = json.dumps({"method": method, "params": params or []}).encode()
    req = urllib.request.Request(f"{BASE}/api/call", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        return {"success": False, "error": f"HTTP {e.code}: {e.read().decode('utf-8','replace')[:200]}"}


def tag(msg: str):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def compact(d: dict) -> dict:
    if not isinstance(d, dict):
        return {"_": d}
    keys = ["success", "error", "err_name", "status", "status_name", "mode",
            "active", "target", "session_id", "rx", "raw", "tx", "wait_ms",
            "bytes", "count", "command",
            "boot_version", "reported_app_base", "reported_app_end", "reported_page_size"]
    return {k: d.get(k) for k in keys if k in d and d.get(k) is not None}


def main() -> int:
    tag("== backend status ==")
    st = call("debug_get_status", [], 8)
    print(json.dumps({k: st.get(k) for k in
                      ["connected", "type", "name", "ble_alive",
                       "raw_debug_exclusive", "upgrade_exclusive_depth"]},
                     ensure_ascii=False, indent=2))
    if not st.get("connected"):
        tag("ERROR: backend not connected, abort")
        return 2

    tag("== hold IO ==")
    print(json.dumps(call("upgrade_start", [], 8), ensure_ascii=False))

    session = SESSION
    ok_probe = False
    try:
        tag(f"== proxy_start baud={BAUD} session=0x{session:08X} ==")
        r = call("upgrade_proxy_start",
                 ["range", BAUD, 60000, 300000, session, True, 3000], 8)
        print(json.dumps(compact(r), ensure_ascii=False))
        if not r.get("success"):
            tag(f"proxy_start FAILED: {r.get('error')}")
            return 3

        time.sleep(0.1)

        tag("== probe #1 (maybe already in Boot) ==")
        p1 = call("range_n32_boot_probe", [800], 6)
        print(json.dumps(compact(p1), ensure_ascii=False))
        if p1.get("success"):
            ok_probe = True
            tag(">>> N32 already in Boot, no enter-Boot protocol needed")

        if not ok_probe:
            tag("== send 0x38 enter-Boot protocol + 300ms CLIENT wait ==")
            enter_boot = call("range_n32_enter_boot",
                              [300], 6)
            print(json.dumps(compact(enter_boot), ensure_ascii=False))
            time.sleep(0.30)

            for i in range(1, 5):
                tag(f"== probe #{i+1} ==")
                p = call("range_n32_boot_probe",
                         [1200 if i == 1 else 800], 6)
                print(json.dumps(compact(p), ensure_ascii=False))
                if p.get("success"):
                    ok_probe = True
                    tag(f">>> Boot handshake OK on retry {i}")
                    break
                time.sleep(0.25)
    finally:
        tag("== proxy_stop ==")
        sp = call("upgrade_proxy_stop",
                  ["range", BAUD, 60000, 300000, session, 2000], 6)
        print(json.dumps(compact(sp), ensure_ascii=False))
        tag("== release IO ==")
        call("upgrade_end", [], 6)

    tag("=" * 50)
    tag(f"RESULT: {'OK' if ok_probe else 'FAIL'}")
    return 0 if ok_probe else 1


if __name__ == "__main__":
    sys.exit(main())
