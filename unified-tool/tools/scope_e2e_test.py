"""E2E test of scope debug backend methods over BLE (real WebApi).

Usage: python tools/scope_e2e_test.py [MAC]
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from web_api.base import WebApi
from core.serial_manager import serial_manager

MAC = sys.argv[1] if len(sys.argv) > 1 else "FE:DB:8F:F4:78:EC"


def main():
    api = WebApi()
    print(f"=== 连接 BLE {MAC} ===")
    r = api.debug_connect_ble(MAC)
    print("  ", r)
    if not r.get("success"):
        return
    print("  is_connected:", serial_manager.is_connected())

    try:
        print("\n=== 读取传感器 ===")
        s = api.scope_read_sensor()
        print("  ", s)

        print("\n=== 弹道解算 (文档示例参数) ===")
        params = dict(bc=0.48, angle_deg=20, velocity_ms=500, baseline_mm=20, zero_range_m=100,
                      altitude_m=200, temp_c=25, humidity_pct=50, pressure_pa=100000,
                      head_wind_ms=-2, cross_wind_ms=1, model="G1", range_m=300,
                      focal_mm=50, pixel_um=12, det_w=640, det_h=480, disp_w=1024, disp_h=600)
        b = api.scope_ballistic_solve(params)
        print("  ", b)

        print("\n=== 监听测量结果 3s (不触发则超时, 正常) ===")
        m = api.scope_read_measurement(3.0)
        print("  ", m)
    finally:
        api.debug_disconnect()
        print("\n已断开")


if __name__ == "__main__":
    main()
