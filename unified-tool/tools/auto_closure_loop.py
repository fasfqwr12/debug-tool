#!/usr/bin/env python3
"""自动化闭环调试（通过unified-tool HTTP API）。

闭环流程:
  1. 启动 unified-tool (8766端口) - 复用其BLE连接
  2. 连接BLE (debug_connect_ble)
  3. 可选: OTA升级(W515/N32)
  4. 等待重启
  5. 重连BLE
  6. 三项核心测试:
     - scope_read_sensor         读传感器(温/湿/压/海拔)
     - scope_ballistic_solve     发52字节弹道帧，验证固件是否识别
     - scope_trigger_measurement 主动触发测距，读测量结果
  7. 输出PASS/FAIL报告

使用:
  python tools/auto_closure_loop.py --skip-upgrade              # 只测链路
  python tools/auto_closure_loop.py --w515-default              # 升W515默认固件+测
  python tools/auto_closure_loop.py --w515-fw path/to.bin       # 升指定W515固件+测
  python tools/auto_closure_loop.py --n32-fw  path/to.bin       # 升N32固件+测
  python tools/auto_closure_loop.py -a XX:XX:XX:XX:XX:XX        # 指定BLE地址
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
_PROJ_ROOT = _SCRIPT_DIR.parent
if str(_PROJ_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJ_ROOT))

DEFAULT_API_URL = "http://127.0.0.1:8766"
DEFAULT_W515_FW = (
    r"E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507"
    r"\MCU_Master_W515PIQ6_APP\Template\Keil_Project\J57AA_APP.bin"
)
DEFAULT_BALLISTIC_PARAMS = {
    "bc": 0.3, "angle_deg": 0, "velocity_ms": 800,
    "baseline_mm": 40, "zero_range_m": 100,
    "altitude_m": 0, "temp_c": 25, "humidity_pct": 50,
    "pressure_pa": 101325, "head_wind_ms": 0, "cross_wind_ms": 0,
    "model": "G1", "range_m": 100,
    "focal_mm": 0, "pixel_um": 0,
    "det_w": 0, "det_h": 0, "disp_w": 0, "disp_h": 0,
}


class ApiClient:
    def __init__(self, base_url: str = DEFAULT_API_URL, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def port_open(self) -> bool:
        port = int(self.base_url.split(":")[-1])
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(1.0)
        try:
            return sock.connect_ex(("127.0.0.1", port)) == 0
        finally:
            sock.close()

    def call(self, method: str, params: list = None, timeout: float = None) -> dict:
        body = json.dumps({"method": method, "params": params or []}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/call",
            data=body,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        t = timeout if timeout is not None else self.timeout
        try:
            with urllib.request.urlopen(req, timeout=t) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            try:
                txt = e.read().decode("utf-8", "replace")
            except Exception:
                txt = str(e)
            return {"success": False, "error": f"HTTP {e.code}: {txt[:200]}"}
        except Exception as e:
            return {"success": False, "error": f"请求失败: {e}"}


def start_api_if_needed(api: ApiClient) -> dict:
    if api.port_open():
        return {"ok": True, "stage": "api_already_running"}
    print("[启动] 正在启动 unified-tool (new console)...")
    startup = _PROJ_ROOT / "start_desktop_debug.cmd"
    if not startup.exists():
        return {"ok": False, "stage": "api_start", "error": f"启动脚本不存在: {startup}"}
    try:
        subprocess.Popen(["cmd", "/c", str(startup)], cwd=str(_PROJ_ROOT),
                        creationflags=subprocess.CREATE_NEW_CONSOLE)
    except Exception as e:
        return {"ok": False, "stage": "api_start", "error": str(e)}
    for i in range(30):
        time.sleep(1.0)
        if api.port_open():
            return {"ok": True, "stage": "api_started", "wait_s": i + 1}
    return {"ok": False, "stage": "api_start", "error": "启动后30秒8766未监听"}


def connect_ble(api: ApiClient, address: str = None) -> dict:
    methods = []
    if address:
        methods.append(("debug_connect_ble", [address, None, True]))
        methods.append(("debug_connect_ble", [address]))
    methods.append(("debug_connect_ble", []))
    for m, p in methods:
        r = api.call(m, p, timeout=40)
        err = r.get("error", "")
        ok = bool(r.get("success"))
        print(f"    [connect] {m}(...) -> success={ok} err={str(err)[:200]}")
        if ok:
            return {"ok": True, "stage": f"ble_connected({m})", "data": r}
    return {"ok": False, "stage": "ble_connect",
            "error": f"BLE连接失败: {r.get('error','未知错误')}（请确认设备上电并在广播中，且未被其他蓝牙工具占用）", "last": r}


def try_upgrade(api: ApiClient, target: str, fw_path: Path) -> dict:
    fw_str = str(fw_path)
    if not fw_path.exists():
        return {"ok": False, "stage": "upgrade_prep", "error": f"固件不存在: {fw_path}"}
    if target == "w515":
        candidates = [
            ("upgrade_w515_app", [fw_str]),
            ("upgrade_main_app", [fw_str]),
            ("start_main_upgrade", [fw_str]),
            ("ble_ota_upgrade", [fw_str]),
        ]
        wait = 180
    else:
        candidates = [
            ("upgrade_n32_app", [fw_str]),
            ("upgrade_range_firmware", [fw_str]),
            ("range_n32_upgrade", [fw_str]),
        ]
        wait = 300
    last = None
    for m, p in candidates:
        print(f"  [升级{target}] 尝试 {m} ...")
        r = api.call(m, p, timeout=wait)
        if r.get("success"):
            return {"ok": True, "stage": f"{target}_upgraded({m})", "data": r}
        last = r
        print(f"    -> 失败: {str(r.get('error',''))[:120]}")
    return {"ok": False, "stage": f"{target}_upgrade", "error": str(last)[:300]}


def run_tests(api: ApiClient) -> dict:
    results = {}
    # Test 1: 读传感器
    print("  [测试1] scope_read_sensor ...")
    r = api.call("scope_read_sensor", [3.0], timeout=8)
    ok = bool(r.get("success"))
    sensor = r.get("sensor") if ok else None
    err = r.get("error") if not ok else None
    results["sensor"] = {"ok": ok, "data": sensor, "error": err, "raw": r}
    _mark(ok, f"传感器: {sensor}" if ok else f"失败: {err}")

    # Test 2: 弹道帧探测(52字节)
    print("  [测试2] scope_ballistic_solve (52字节弹道帧) ...")
    r = api.call("scope_ballistic_solve", [DEFAULT_BALLISTIC_PARAMS, 3.0], timeout=10)
    ok = bool(r.get("success"))
    result = r.get("result") if ok else None
    err = r.get("error") if not ok else None
    raw_rx = r.get("rx", "")
    results["ballistic"] = {"ok": ok, "data": result, "error": err,
                            "rx": raw_rx, "diagnosis": _diag_ballistic(ok, err, raw_rx)}
    _mark(ok, f"弹道: {result}" if ok else f"失败: {err}")

    # Test 3: 主动测距触发 — 先尝试scope_trigger_measurement，fallback到send_raw+read
    print("  [测试3] 主动测距触发 ...")
    r = api.call("scope_trigger_measurement", [8.0], timeout=15)
    used = "scope_trigger_measurement"
    if not r.get("success") and "not found" in str(r.get("error", "")).lower():
        print("    (scope_trigger_measurement 404, 降级到 send_raw+read_measurement)")
        used = "send_raw+read"
        trig = api.call("scope_send_raw", ["fefffffe02020002effffffe", 1.5], timeout=5)
        r = api.call("scope_read_measurement", [8.0], timeout=12)
        if not trig.get("success") and not r.get("success"):
            r = {"success": False, "error": f"发送触发帧失败: {trig.get('error','')}"}
    ok = bool(r.get("success"))
    meas = (r.get("measurement") or r.get("result")) if ok else None
    err = r.get("error") if not ok else None
    results["measure"] = {"ok": ok, "data": meas, "error": err, "via": used, "raw": r}
    _mark(ok, f"测距({used}): {meas}" if ok else f"失败: {err}")

    passed = sum(1 for v in results.values() if v["ok"])
    return {"passed": passed, "total": len(results),
            "all_pass": passed == len(results), "tests": results}


def _diag_ballistic(ok: bool, err: str, rx: str) -> str:
    if ok:
        return "固件已识别52字节帧并回复"
    if rx:
        return f"有回包但不是弹道解算回复(rx={rx[:60]})，检查firmware case 52处理"
    return "无回包：W515固件bsp_ble_protocol.c的identify_protocol_type()未添加case 52，帧被丢弃"


def _mark(ok: bool, msg: str):
    print(f"    {'✅' if ok else '❌'} {msg}")


def _finalize(report: dict, as_json: bool):
    ok = report.get("all_pass", False)
    print("\n" + "=" * 60)
    print(f" {'🎉 ALL PASS' if ok else '💔 FAIL'}  耗时 {report.get('elapsed_s',0):.1f}s")
    print("=" * 60)
    for step, s in report.get("steps", {}).items():
        m = "✅" if s.get("ok") else "❌"
        print(f"  {m} {step}: {s.get('stage','')} {s.get('error','')[:80]}")
    tests = report.get("tests", {}).get("tests", {})
    for tn, tr in tests.items():
        m = "✅" if tr.get("ok") else "❌"
        print(f"  {m} {tn}: {tr.get('error') or (tr.get('data') and 'OK') or ''}"[:100])
    if as_json:
        def _clean(o):
            try:
                json.dumps(o); return o
            except Exception:
                return str(o)
        def _c(o):
            if isinstance(o, dict): return {k: _c(v) for k, v in o.items()}
            if isinstance(o, list): return [_c(v) for v in o]
            return _clean(o)
        print(json.dumps(_c(report), indent=2, ensure_ascii=False, default=str))


def main():
    p = argparse.ArgumentParser(description="自动化闭环: OTA+链路测试(走unified-tool API)")
    p.add_argument("--api-url", default=DEFAULT_API_URL)
    p.add_argument("-a", "--address", help="BLE MAC地址")
    p.add_argument("--skip-upgrade", action="store_true")
    p.add_argument("--w515-fw", type=Path)
    p.add_argument("--n32-fw", type=Path)
    p.add_argument("--w515-default", action="store_true")
    p.add_argument("--wait", type=float, default=6.0, help="升级后等待重启秒数")
    p.add_argument("--json", action="store_true")
    args = p.parse_args()

    api = ApiClient(args.api_url)
    report = {"steps": {}, "tests": {}, "start_time": time.time()}
    overall = True

    # 1. 启动API
    print("=" * 60); print(" 自动化闭环开始"); print("=" * 60)
    r = start_api_if_needed(api)
    report["steps"]["api"] = r
    if not r["ok"]:
        print(f"❌ API: {r['error']}"); overall = False
        _finalize(report, args.json); return 1
    print(f"✅ API就绪: {args.api_url}")
    time.sleep(2)  # 等待web服务完全就绪

    # 2. 连接BLE
    r = connect_ble(api, args.address)
    report["steps"]["ble_connect"] = r
    if not r["ok"]:
        print(f"❌ BLE连接: {r['error']}"); overall = False
        _finalize(report, args.json); return 1
    print(f"✅ BLE已连接")

    # 3. 升级
    upgrade_target = None
    fw_path = None
    if not args.skip_upgrade:
        if args.w515_fw:
            upgrade_target, fw_path = "w515", args.w515_fw
        elif args.n32_fw:
            upgrade_target, fw_path = "n32", args.n32_fw
        elif args.w515_default:
            upgrade_target, fw_path = "w515", Path(DEFAULT_W515_FW)
        if upgrade_target:
            print(f"\n[升级] 开始{upgrade_target}升级: {fw_path}")
            r = try_upgrade(api, upgrade_target, fw_path)
            report["steps"][f"upgrade_{upgrade_target}"] = r
            if not r["ok"]:
                print(f"❌ 升级失败: {r['error']}"); overall = False
                _finalize(report, args.json); return 1
            print(f"✅ {upgrade_target}升级完成，等待重启 {args.wait}s ...")
            time.sleep(args.wait)
            # 重连
            r = connect_ble(api, args.address)
            report["steps"]["ble_reconnect"] = r
            if not r["ok"]:
                print(f"❌ 升级后重连失败: {r['error']}"); overall = False
                _finalize(report, args.json); return 1
            print("✅ BLE重连成功")
        else:
            print("⚠️  未指定固件，跳过升级 (--w515-fw/--n32-fw/--w515-default)")
    else:
        print("\n[跳过] --skip-upgrade")

    # 4. 测试
    print("\n" + "=" * 60); print(" 开始链路测试"); print("=" * 60)
    tr = run_tests(api)
    report["tests"] = tr
    if not tr["all_pass"]:
        overall = False

    report["all_pass"] = overall
    report["elapsed_s"] = time.time() - report["start_time"]
    _finalize(report, args.json)
    return 0 if overall else 2


if __name__ == "__main__":
    sys.exit(main())
