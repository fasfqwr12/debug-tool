#!/usr/bin/env python3
"""BLE-upgrade W515 APP through the unified-tool /api/call backend.

Source class: temporary-validation.
Truth source: web/pages/debug_pro.html main upgrade flow and web_api/debug_api.py
Boot SDK RPCs.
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


DEFAULT_API_BASE = "http://127.0.0.1:8766"
DEFAULT_BLE_ADDR = "FE:DB:8F:F4:78:EC"
DEFAULT_FW_PATH = Path(
    r"E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507"
    r"\MCU_Master_W515PIQ6_APP\Template\Keil_Project\J57AA_APP.bin"
)
BASE_URL = DEFAULT_API_BASE.rstrip("/") + "/api/call"
BLE_ADDR = DEFAULT_BLE_ADDR
FW_PATH = DEFAULT_FW_PATH

CMD_HANDSHAKE = 0x01
CMD_GET_INFO = 0x02
CMD_ENTER_UPGRADE = 0x03
CMD_ERASE = 0x04
CMD_VERIFY = 0x06
CMD_RESET = 0x07
CMD_GET_STATUS = 0x09

RESP_MAGIC_BOOT = 0x87654321
RESP_MAGIC_APP = 0xAA55AA55


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Upgrade W515 APP through unified-tool BLE OTA.")
    parser.add_argument("--api-base", default=DEFAULT_API_BASE, help="unified-tool API base, for example http://127.0.0.1:8766")
    parser.add_argument("--ble-mac", default=DEFAULT_BLE_ADDR, help="BLE MAC/address")
    parser.add_argument("--firmware", default=str(DEFAULT_FW_PATH), help="W515 APP firmware payload path")
    return parser.parse_args()


def call(method: str, args: list | None = None, timeout: int = 30) -> dict:
    body = json.dumps({"method": method, "params": args or []}).encode("utf-8")
    req = urllib.request.Request(
        BASE_URL,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except TimeoutError as exc:
        return {"success": False, "error": f"HTTP timeout: {exc}"}
    except urllib.error.HTTPError as exc:
        try:
            text = exc.read().decode("utf-8", "replace")
        except Exception:
            text = str(exc)
        return {"success": False, "error": f"HTTP {exc.code}: {text}"}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def boot_frame(cmd: int, payload: bytes = b"") -> str:
    body = bytes([cmd & 0xFF, (len(payload) >> 8) & 0xFF, len(payload) & 0xFF]) + payload
    crc = 0xFFFF
    for b in body:
        crc ^= b
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
            crc &= 0xFFFF
    return (b"\xAA" + body + bytes([(crc >> 8) & 0xFF, crc & 0xFF, 0x55])).hex().upper()


def send(cmd: int, payload: bytes = b"", timeout_ms: int = 3000) -> dict:
    return call("upgrade_send_and_wait", [boot_frame(cmd, payload), timeout_ms], timeout=max(10, timeout_ms // 1000 + 8))


def payload_bytes(resp: dict) -> bytes:
    data = str(resp.get("data") or "")
    if data:
        raw = bytes.fromhex(data)
        if len(raw) >= 7 and raw[0] == 0xAA:
            n = (raw[2] << 8) | raw[3]
            return raw[4:4 + n]
    text = str(resp.get("payload") or "")
    if isinstance(resp.get("payload"), list):
        return bytes(int(x) & 0xFF for x in resp["payload"])
    return b""


def parse_magic(resp: dict) -> int | None:
    p = payload_bytes(resp)
    if len(p) < 4:
        return None
    return int.from_bytes(p[:4], "big")


def parse_info(resp: dict) -> dict | None:
    p = payload_bytes(resp)
    if len(p) < 48:
        return None
    model = p[12:28].split(b"\x00", 1)[0].decode("ascii", "replace")
    return {
        "device_id": int.from_bytes(p[0:4], "little"),
        "hw_ver": int.from_bytes(p[4:6], "little"),
        "sw_ver": int.from_bytes(p[6:8], "little"),
        "boot_ver": int.from_bytes(p[8:10], "little"),
        "model": model or "Unknown",
        "flash_size": int.from_bytes(p[28:32], "little"),
        "app_start": int.from_bytes(p[32:36], "little"),
        "app_max_size": int.from_bytes(p[36:40], "little"),
        "app_size": int.from_bytes(p[40:44], "little"),
        "app_crc": int.from_bytes(p[44:48], "little"),
    }


def read_meta(fw: bytes) -> dict | None:
    off = 0x200
    if len(fw) < off + 64:
        return None
    meta = fw[off:off + 64]
    magic = struct.unpack_from("<I", meta, 0)[0]
    if magic != 0x4649524D:
        return None
    version = struct.unpack_from("<I", meta, 4)[0]
    model = meta[16:32].split(b"\x00", 1)[0].decode("ascii", "replace")
    app_size = struct.unpack_from("<I", meta, 0x20)[0]
    app_crc = struct.unpack_from("<I", meta, 0x24)[0]
    if not (0 < app_size <= len(fw)) or app_crc in (0, 0xFFFFFFFF):
        return None
    return {
        "version": version,
        "model": model,
        "app_size": app_size,
        "app_crc": app_crc,
    }


def main() -> int:
    global BASE_URL, BLE_ADDR, FW_PATH
    args = parse_args()
    BASE_URL = args.api_base.rstrip("/") + "/api/call"
    BLE_ADDR = args.ble_mac
    FW_PATH = Path(args.firmware)
    fw = FW_PATH.read_bytes()
    meta = read_meta(fw)
    if meta:
        verify_size = int(meta["app_size"])
        verify_crc = int(meta["app_crc"])
        version = int(meta["version"])
        payload = fw[:verify_size]
        source = "firmware-meta"
    else:
        verify_size = len(fw)
        verify_crc = binascii.crc32(fw) & 0xFFFFFFFF
        version = 0
        payload = fw
        source = "raw-crc32"

    print(f"[W515] api={BASE_URL}")
    print(f"[W515] ble={BLE_ADDR}")
    print(f"[W515] firmware={FW_PATH}")
    print(f"[W515] file={len(fw)}B payload={len(payload)}B verify={verify_size} crc=0x{verify_crc:08X} source={source}")

    cap = call("upgrade_api_capabilities", [], timeout=10)
    print("[API] capabilities:", json.dumps(cap, ensure_ascii=False))
    if not cap.get("success"):
        return 2

    status = call("debug_get_status", [], timeout=10)
    print("[BLE] status before:", json.dumps(status, ensure_ascii=False))
    if not (status.get("connected") and status.get("type") == "ble"):
        connected = False
        for attempt in range(1, 7):
            quick = attempt <= 3
            timeout_s = 35 if quick else 150
            conn = call("debug_connect_ble", [BLE_ADDR, None, quick], timeout=timeout_s)
            print(f"[BLE] connect {attempt}/6 quick={quick}:", json.dumps(conn, ensure_ascii=False))
            if conn.get("success"):
                connected = True
                break
            time.sleep(2.0)
        if not connected:
            return 3

    start = call("upgrade_start", [], timeout=10)
    print("[UP] hold:", json.dumps(start, ensure_ascii=False))
    if not start.get("success", True):
        return 4

    try:
        hs = send(CMD_HANDSHAKE, b"\x12\x34\x56\x78", 2500)
        print("[UP] handshake:", json.dumps(hs, ensure_ascii=False)[:800])
        if not hs.get("success"):
            return 5
        magic = parse_magic(hs)
        print(f"[UP] mode magic=0x{(magic or 0):08X}")

        if magic == RESP_MAGIC_APP:
            info_resp = send(CMD_GET_INFO, b"", 3000)
            info = parse_info(info_resp) or {}
            print("[UP] app info:", json.dumps(info, ensure_ascii=False))
            enter = send(CMD_ENTER_UPGRADE, b"", 500)
            print("[UP] enter boot:", json.dumps(enter, ensure_ascii=False)[:500])
            if not enter.get("success"):
                return 6

            # The fixed Boot supports a warm handoff and keeps the transparent
            # BLE link alive.  Older App/Boot pairs may reset the MCU instead,
            # so first give the live GATT link a short chance to return Boot's
            # magic.  Only tear it down when that live-link handoff fails.
            boot_ok = False
            for i in range(1, 9):
                time.sleep(0.25 if i <= 4 else 0.45)
                status = call("debug_get_status", [], timeout=10)
                if not (status.get("connected") and status.get("type") == "ble"):
                    print(f"[UP] live-link boot wait {i}/8: BLE disconnected")
                    break
                hs = send(CMD_HANDSHAKE, b"\x12\x34\x56\x78", 1000)
                magic = parse_magic(hs)
                print(
                    f"[UP] live-link boot wait {i}/8 "
                    f"success={hs.get('success')} magic=0x{(magic or 0):08X} "
                    f"err={hs.get('error','')}"
                )
                if magic == RESP_MAGIC_BOOT:
                    boot_ok = True
                    break
                # APP magic can be observed briefly before the acknowledged
                # transition completes.  It is never accepted as Boot.

            if not boot_ok:
                call("upgrade_end", [], timeout=10)
                disconnected = call("debug_disconnect", [], timeout=15)
                print(
                    "[BLE] live-link handoff failed; disconnect before Boot reconnect:",
                    json.dumps(disconnected, ensure_ascii=False),
                )
                time.sleep(0.8)

            for i in range(1, 31):
                if boot_ok:
                    break
                time.sleep(0.35 if i < 10 else 0.6)
                status = call("debug_get_status", [], timeout=10)
                if not (status.get("connected") and status.get("type") == "ble"):
                    quick = i <= 10
                    timeout_s = 25 if quick else 90
                    conn = call("debug_connect_ble", [BLE_ADDR, None, quick], timeout=timeout_s)
                    print(f"[BLE] boot reconnect {i}/30 quick={quick}:", json.dumps(conn, ensure_ascii=False))
                    if not conn.get("success"):
                        continue
                    start = call("upgrade_start", [], timeout=10)
                    print("[UP] boot hold:", json.dumps(start, ensure_ascii=False))
                    if not start.get("success", True):
                        continue

                hs = send(CMD_HANDSHAKE, b"\x12\x34\x56\x78", 1500)
                magic = parse_magic(hs)
                print(f"[UP] reconnect boot wait {i}/30 success={hs.get('success')} magic=0x{(magic or 0):08X} err={hs.get('error','')}")
                if magic == RESP_MAGIC_BOOT:
                    boot_ok = True
                    break
                # A connected-but-silent handle is stale as well.  Tear it down
                # so the next iteration performs a real scan/connect.
                call("upgrade_end", [], timeout=10)
                call("debug_disconnect", [], timeout=15)
            if not boot_ok:
                return 6
        elif magic != RESP_MAGIC_BOOT:
            print(f"[UP] unknown handshake magic: {magic}")
            return 7

        info_resp = send(CMD_GET_INFO, b"", 5000)
        info = parse_info(info_resp)
        print("[UP] boot info:", json.dumps(info, ensure_ascii=False))
        app_start = 0x08004000
        app_max = 108 * 1024
        if info:
            app_start = int(info.get("app_start") or app_start)
            if app_start == 0x08000000:
                app_start = 0x08004000
            app_max = int(info.get("app_max_size") or app_max)
        if verify_size > app_max:
            print(f"[ERR] firmware too large: {verify_size}>{app_max}")
            return 8

        erase_size = min(app_max, ((verify_size + 4095) // 4096) * 4096)
        erase_payload = app_start.to_bytes(4, "big") + erase_size.to_bytes(4, "big") + b"\x00"
        print(f"[UP] erase start=0x{app_start:08X} size={erase_size}")
        erase = send(CMD_ERASE, erase_payload, 120000)
        print("[UP] erase:", json.dumps(erase, ensure_ascii=False)[:1000])
        if not erase.get("success"):
            return 9

        fw_hex = payload.hex()
        print("[UP] write fast...")
        write = call("upgrade_write_batch_fast", [fw_hex, app_start, 224, 0, 6, 240], timeout=260)
        print("[UP] write:", json.dumps(write, ensure_ascii=False)[:1400])
        if not write.get("success"):
            print("[UP] write fast failed, fallback ACK conservative...")
            erase = send(CMD_ERASE, erase_payload, 120000)
            print("[UP] retry erase:", json.dumps(erase, ensure_ascii=False)[:800])
            if not erase.get("success"):
                return 10
            write = call("upgrade_write_batch_fast", [fw_hex, app_start, 112, 6, 1, 20], timeout=420)
            print("[UP] write fallback:", json.dumps(write, ensure_ascii=False)[:1400])
            if not write.get("success"):
                return 11

        time.sleep(0.35 if write.get("window_ack") and int(write.get("boot_written") or 0) == verify_size else 2.3)
        st = send(CMD_GET_STATUS, b"", 2000)
        print("[UP] pre-verify status:", json.dumps(st, ensure_ascii=False)[:800])

        verify_payload = (
            app_start.to_bytes(4, "big")
            + verify_size.to_bytes(4, "big")
            + verify_crc.to_bytes(4, "big")
            + version.to_bytes(4, "big")
        )
        print(f"[UP] verify start=0x{app_start:08X} size={verify_size} crc=0x{verify_crc:08X} version=0x{version:08X}")
        verify = send(CMD_VERIFY, verify_payload, 12000)
        print("[UP] verify:", json.dumps(verify, ensure_ascii=False)[:1400])
        if not verify.get("success"):
            print("[UP] verify failed, fallback re-erase/write ACK conservative...")
            erase = send(CMD_ERASE, erase_payload, 120000)
            print("[UP] fallback erase:", json.dumps(erase, ensure_ascii=False)[:800])
            if not erase.get("success"):
                return 12
            write = call("upgrade_write_batch_fast", [fw_hex, app_start, 112, 6, 1, 20], timeout=420)
            print("[UP] fallback write:", json.dumps(write, ensure_ascii=False)[:1400])
            if not write.get("success"):
                return 13
            verify = send(CMD_VERIFY, verify_payload, 12000)
            print("[UP] fallback verify:", json.dumps(verify, ensure_ascii=False)[:1400])
            if not verify.get("success"):
                return 14

        info_after = send(CMD_GET_INFO, b"", 3000)
        parsed_after = parse_info(info_after)
        print("[UP] info after:", json.dumps(parsed_after, ensure_ascii=False))
        if parsed_after:
            mcu_size = int(parsed_after.get("app_size") or 0)
            mcu_crc = int(parsed_after.get("app_crc") or 0)
            if mcu_size not in (0, 0xFFFFFFFF) and mcu_crc not in (0, 0xFFFFFFFF):
                if mcu_size != verify_size or mcu_crc != verify_crc:
                    print(f"[ERR] MCU checksum mismatch size={mcu_size} crc=0x{mcu_crc:08X}")
                    return 15

        reset = send(CMD_RESET, b"", 1000)
        print("[UP] reset:", json.dumps(reset, ensure_ascii=False)[:500])
        call("upgrade_end", [], timeout=10)
        print("[UP] released, waiting APP...")
        for i in range(1, 18):
            time.sleep(0.45)
            if i % 4 == 0:
                conn = call("debug_connect_ble", [BLE_ADDR, None, True], timeout=25)
                print("[BLE] app reconnect:", json.dumps(conn, ensure_ascii=False))
            try:
                call("upgrade_start", [], timeout=10)
                hs = send(CMD_HANDSHAKE, b"\x12\x34\x56\x78", 1500)
                call("upgrade_end", [], timeout=10)
            except Exception as exc:
                print(f"[UP] app wait {i}/17 exception={exc}")
                continue
            magic = parse_magic(hs)
            print(f"[UP] app wait {i}/17 success={hs.get('success')} magic=0x{(magic or 0):08X}")
            if magic == RESP_MAGIC_APP:
                print("[OK] W515 BLE upgrade complete and APP responded")
                return 0
        print("[WARN] verify/reset done, but APP handshake was not observed")
        return 16
    finally:
        call("upgrade_end", [], timeout=10)


if __name__ == "__main__":
    raise SystemExit(main())
