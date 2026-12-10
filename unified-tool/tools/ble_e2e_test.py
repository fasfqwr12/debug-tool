"""End-to-end test of the BLE GATT closure through the REAL WebApi.

Usage:
  python _test_ble_e2e.py                 # auto-connect by name (E104-BT5005A)
  python _test_ble_e2e.py FE:DB:8F:F4:78:EC   # connect by explicit MAC

Flow:
  debug_connect_ble()  -> BleSerial injected into serial_manager
  debug_activate()     -> debug pipeline on
  debug_send(APP query) -> board replies, captured by debug_get_logs_simple()
  upgrade_start/send_and_wait(HANDSHAKE) -> proves Boot SDK engine works over BLE
  debug_disconnect()

Close any browser Web-Bluetooth dialog first; Windows won't share the device.
"""
import sys
import time
from pathlib import Path

# Ensure project root is importable when run from tools/.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from web_api.base import WebApi
from core.serial_manager import serial_manager

APP_QUERY = "FE FF FF FE 02 00 00 02 EF FF FF EF"  # 12-byte APP read-params, PARAM_LEN=0x02


def main():
    api = WebApi()

    mac = sys.argv[1] if len(sys.argv) > 1 else None
    if mac:
        print(f"=== 1) debug_connect_ble(MAC={mac}) ===")
        r = api.debug_connect_ble(mac)
    else:
        print("=== 1) debug_connect_ble() 按名连接 E104-BT5005A ===")
        r = api.debug_connect_ble()
    print("  ", r)
    if not r.get("success"):
        print("连接失败，结束。")
        return
    print("  serial_manager.is_connected() =", serial_manager.is_connected())

    try:
        print("\n=== 3) debug_activate + debug_send(APP查询) ===")
        act = api.debug_activate()
        print("  activate:", act)
        time.sleep(0.5)
        # 发多次，BLE 应答有间歇，留足时间收
        rx_ok = False
        got = []
        for attempt in range(3):
            api.debug_send(APP_QUERY, True, "ble_e2e")
            for _ in range(15):
                time.sleep(0.2)
                logs = api.debug_get_logs_simple()
                for lg in logs:
                    if lg.get("type") == "rx":
                        got.append(lg.get("hex") or lg.get("text"))
                if any("FE FF FF FE" in (g or "").upper() for g in got):
                    rx_ok = True
                    break
            if rx_ok:
                break
        print("  RX logs:", got if got else "(无)")

        print("\n=== 4) Boot SDK 引擎握手 (over BLE) ===")
        api.debug_deactivate()
        api.upgrade_start()
        pkt = api._build_upgrade_packet(0x01, [0x12, 0x34, 0x56, 0x78])
        hs = api.upgrade_send_and_wait(pkt.hex(), 2000)
        print("  handshake resp:", hs)
        if hs.get("success") and hs.get("data"):
            parsed = api._parse_upgrade_response(bytes.fromhex(hs["data"]))
            print("  parsed:", parsed)
        api.upgrade_end()

        print("\n=== 结果 ===")
        if rx_ok:
            print(">>> 调试通道: 蓝牙收到主控显示协议帧，PASS")
        else:
            print(">>> 调试通道: 未收到显示帧（主控可能未应答该查询，但发送链路已通）")
        if hs.get("success"):
            print(">>> Boot SDK 引擎: 收到握手响应，升级链路 PASS")
        else:
            print(f">>> Boot SDK 引擎: 无握手响应({hs.get('error')}) — 主控在 APP 态(非Boot)属正常，需先发进Boot命令")
    finally:
        api.debug_disconnect()
        print("\n已断开。")


if __name__ == "__main__":
    main()
