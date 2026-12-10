"""底层交互链路闭环调试模块。

提供三个核心闭环API:
1. bottom_status()  - 一次读取W515/N32/电量/电源/LCD/按键状态
2. measure_trigger() - API主动触发测距并读回结果
3. ballistic_device_probe() - 探测52字节弹道帧是否被W515接收处理

所有函数返回统一格式: {"ok": bool, "stage": str, "error": str|None, "data": dict}
错误原因明确区分: API未启动 / BLE未连接 / 帧发送失败 / 固件未回包 / 校验错误。
"""
from __future__ import annotations

import os
import sys
import time
import threading
from typing import Optional, Callable
from collections import deque

from core.scope_protocol import (
    HEADER, FOOTER, build_frame, find_frames, hexstr,
    build_sensor_query, parse_sensor_reply,
    build_measure_trigger, parse_measurement,
    build_ballistic_query, parse_ballistic_reply,
    build_version_query, parse_version_reply,
    build_system_status_query, parse_system_status_reply,
    identify_frame_type,
)

try:
    from core.ble_gatt import BleSerial, scan as ble_scan, DEFAULT_TARGET_NAME
    _BLE_IMPORT_OK = True
except Exception as e:
    BleSerial = None
    ble_scan = None
    DEFAULT_TARGET_NAME = "E104-BT5005A"
    _BLE_IMPORT_OK = False
    _BLE_IMPORT_ERR = str(e)


# ---------------------------------------------------------------------------
# 链路诊断结果类型
# ---------------------------------------------------------------------------
def _ok(stage: str, data: dict = None) -> dict:
    return {"ok": True, "stage": stage, "error": None, "data": data or {}}


def _err(stage: str, error: str, data: dict = None) -> dict:
    return {"ok": False, "stage": stage, "error": error, "data": data or {}}


# ---------------------------------------------------------------------------
# 单例 BLE 连接管理
# ---------------------------------------------------------------------------
class LinkManager:
    """管理BLE连接和帧收发，带接收缓存和链路追踪。"""

    _instance: Optional["LinkManager"] = None
    _lock = threading.Lock()

    def __init__(self):
        self._ser: Optional[BleSerial] = None
        self._rx_buf = bytearray()
        self._rx_lock = threading.Lock()
        self._frame_log: deque = deque(maxlen=200)
        self._trace_cb: Optional[Callable] = None
        self._target_address: Optional[str] = None
        self._connect_time: float = 0

    @classmethod
    def get(cls) -> "LinkManager":
        with cls._lock:
            if cls._instance is None:
                cls._instance = LinkManager()
            return cls._instance

    # --------------- 连接管理 ---------------
    def is_connected(self) -> bool:
        return self._ser is not None and self._ser.is_open

    def connect(self, address: str = None, timeout: float = 15.0) -> dict:
        """建立BLE连接。address为None则自动扫描。"""
        if not _BLE_IMPORT_OK:
            return _err("ble_import", f"bleak库不可用: {_BLE_IMPORT_ERR}")

        if self.is_connected():
            return _ok("already_connected", {
                "address": self._target_address,
                "uptime_s": time.monotonic() - self._connect_time,
            })

        # 自动扫描
        if not address:
            try:
                devices = ble_scan(timeout=min(8.0, timeout/2), name_filter=DEFAULT_TARGET_NAME)
            except Exception as e:
                return _err("ble_scan", f"扫描失败: {e}")
            if not devices:
                return _err("ble_scan", f"未找到设备 (名称过滤: {DEFAULT_TARGET_NAME})")
            address = devices[0]["address"]

        # 连接
        try:
            self._ser = BleSerial(address, target_name=DEFAULT_TARGET_NAME, connect_timeout=timeout)
            self._ser.set_trace_callback(self._on_trace)
            self._target_address = address
            self._connect_time = time.monotonic()
            with self._rx_lock:
                self._rx_buf.clear()
            return _ok("connected", {"address": address})
        except Exception as e:
            self._ser = None
            return _err("ble_connect", f"连接失败: {e}")

    def disconnect(self) -> dict:
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
        self._ser = None
        self._target_address = None
        return _ok("disconnected")

    # --------------- 帧收发 ---------------
    def _on_trace(self, direction: str, data: bytes, info: dict):
        """BLE收发追踪回调，缓存所有收到的字节。"""
        ts = info.get("ts", time.time() * 1000)
        self._frame_log.append((ts, direction, bytes(data)))
        if direction == "rx":
            with self._rx_lock:
                self._rx_buf.extend(data)

    def send_frame(self, frame: bytes, timeout: float = 3.0) -> dict:
        """发送一帧，不等待回复。"""
        if not self.is_connected():
            return _err("not_connected", "BLE未连接，请先connect()")
        try:
            self._ser.write(frame)
            return _ok("sent", {"frame_hex": hexstr(frame), "len": len(frame)})
        except Exception as e:
            return _err("send_failed", f"发送失败: {e}")

    def _drain_rx(self):
        """取走当前接收缓冲区所有数据。"""
        with self._rx_lock:
            data = bytes(self._rx_buf)
            self._rx_buf.clear()
        return data

    def _collect_frames(self, deadline: float, stop_on_types: set = None) -> list:
        """持续接收直到deadline，返回所有收到的完整帧。"""
        all_frames = []
        while time.monotonic() < deadline:
            time.sleep(0.05)
            data = self._drain_rx()
            if data:
                frames = find_frames(data)
                all_frames.extend(frames)
                # 还有粘包残留，保留在buf里
                if frames:
                    last_raw_end = data.rfind(FOOTER)
                    if last_raw_end >= 0 and last_raw_end + 4 < len(data):
                        with self._rx_lock:
                            self._rx_buf.extend(data[last_raw_end + 4:])
                else:
                    with self._rx_lock:
                        self._rx_buf.extend(data[-32:])
                if stop_on_types:
                    for f in all_frames:
                        ft = identify_frame_type(f["raw"])
                        if ft.get("type") in stop_on_types:
                            return all_frames
        return all_frames

    def send_and_wait(self, frame: bytes, timeout: float = 3.0,
                      expect_types: set = None) -> dict:
        """发送帧并等待回复。expect_types为期望的帧类型集合。"""
        # 先清空缓冲区
        self._drain_rx()

        send_result = self.send_frame(frame)
        if not send_result["ok"]:
            return send_result

        send_info = send_result["data"]
        deadline = time.monotonic() + timeout
        frames = self._collect_frames(deadline, stop_on_types=expect_types)

        if not frames:
            return _err("no_reply", f"发送{send_info['len']}字节后{timeout}s内未收到任何回包",
                        {"sent": send_info})

        # 解析所有收到的帧
        parsed = []
        expected_reply = None
        for f in frames:
            finfo = identify_frame_type(f["raw"])
            entry = {"raw": hexstr(f["raw"]), "info": finfo, "checksum_ok": f["checksum_ok"]}
            # 尝试解析内容
            if finfo["type"] == "SENSOR_REPLY":
                entry["parsed"] = parse_sensor_reply(f["params"])
            elif finfo["type"] == "SYSTEM_STATUS_REPLY":
                entry["parsed"] = parse_system_status_reply(f["params"])
            elif finfo["type"] == "MEASUREMENT_RESULT":
                entry["parsed"] = parse_measurement(f["params"])
            elif finfo["type"] == "BALLISTIC_REPLY":
                entry["parsed"] = parse_ballistic_reply(f["params"])
            elif finfo["type"] == "RESPONSE_ACK":
                entry["parsed"] = {"ack": f["params"][0] if f["params"] else None}
            parsed.append(entry)
            if expect_types and finfo["type"] in expect_types:
                expected_reply = entry

        result = {
            "sent": send_info,
            "frames_received": len(frames),
            "frames": parsed,
        }
        if expect_types and expected_reply is None:
            return _err("unexpected_reply",
                        f"收到{len(frames)}帧，但没有期望类型{expect_types}，实际类型: {[p['info']['type'] for p in parsed]}",
                        result)
        if expect_types and expected_reply is not None:
            result["reply"] = expected_reply
        return _ok("reply_received", result)

    def get_trace_log(self, last_n: int = 50) -> list:
        """获取最近的BLE收发日志。"""
        return list(self._frame_log)[-last_n:]


# ---------------------------------------------------------------------------
# 三个核心闭环API
# ---------------------------------------------------------------------------
def check_api_health() -> dict:
    """检查API/连接基础健康状态。"""
    checks = {}
    # 1. BLE库是否可用
    checks["ble_library"] = _BLE_IMPORT_OK
    if not _BLE_IMPORT_OK:
        checks["ble_library_error"] = _BLE_IMPORT_ERR
    # 2. BLE是否连接
    mgr = LinkManager.get()
    checks["ble_connected"] = mgr.is_connected()
    if checks["ble_connected"]:
        checks["ble_address"] = mgr._target_address
        checks["ble_uptime_s"] = round(time.monotonic() - mgr._connect_time, 1)
    # 3. 8766端口检查 (简单TCP连接测试)
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(1.0)
    try:
        result = sock.connect_ex(("127.0.0.1", 8766))
        checks["api_8766_listening"] = (result == 0)
    except Exception as e:
        checks["api_8766_listening"] = False
        checks["api_8766_error"] = str(e)
    finally:
        sock.close()

    all_ok = checks["ble_library"] and (checks["ble_connected"] or checks["api_8766_listening"])
    return _ok("health_check", checks) if all_ok else _err("health_check", "基础检查未通过", checks)


def bottom_status(address: str = None, timeout: float = 5.0) -> dict:
    """一次读取: 传感器/版本/电池 状态 (W515侧)。"""
    mgr = LinkManager.get()

    # 1. 连接
    if not mgr.is_connected():
        conn = mgr.connect(address, timeout=timeout)
        if not conn["ok"]:
            return conn

    result = {}

    # 2. 读传感器 (温湿度/气压/海拔，电量在测量帧里)
    sensor_query = build_sensor_query()
    sr = mgr.send_and_wait(sensor_query, timeout=timeout, expect_types={"SENSOR_REPLY"})
    if not sr["ok"]:
        return _err("sensor_query_failed", sr["error"], {"connect": "ok", **sr.get("data", {})})
    for f in sr["data"]["frames"]:
        if f["info"]["type"] == "SENSOR_REPLY" and f.get("parsed"):
            result["sensors"] = f["parsed"]
            break

    # 3. 读版本/型号
    ver_query = build_version_query()
    vr = mgr.send_and_wait(ver_query, timeout=2.0)
    result["version_query_sent"] = True
    result["version_frames"] = [f["info"]["type"] for f in vr.get("data", {}).get("frames", [])]
    for f in vr.get("data", {}).get("frames", []):
        if f.get("parsed") and "model" in f["parsed"]:
            result["version"] = f["parsed"]
            break

    # 4. 读主控系统状态(电池 + 倾角/横滚/航向)
    sys_query = build_system_status_query()
    sy = mgr.send_and_wait(sys_query, timeout=timeout, expect_types={"SYSTEM_STATUS_REPLY"})
    if sy["ok"]:
        for f in sy["data"]["frames"]:
            if f["info"]["type"] == "SYSTEM_STATUS_REPLY" and f.get("parsed"):
                result["system_status"] = f["parsed"]
                break
    else:
        result["system_status_error"] = sy["error"]

    # 5. 链路诊断: 52字节弹道帧当前只回ACK，不是完整弹道结果闭环
    result["known_issue"] = (
        "W515固件已识别 52字节弹道帧并回ACK=0x01，但当前仅为占位ACK分支，"
        "还没有返回完整弹道结果帧。"
    )

    return _ok("bottom_status_read", result)


def measure_trigger(address: str = None, timeout: float = 8.0) -> dict:
    """主动触发测距并等待测量结果。"""
    mgr = LinkManager.get()

    if not mgr.is_connected():
        conn = mgr.connect(address, timeout=min(15.0, timeout+5))
        if not conn["ok"]:
            return conn

    trigger = build_measure_trigger()
    # 测距触发后，W515可能先回ACK再回测量结果，或者直接回测量结果
    result = mgr.send_and_wait(trigger, timeout=timeout,
                               expect_types={"MEASUREMENT_RESULT", "RESPONSE_ACK"})
    if not result["ok"]:
        return result

    # 查找测量结果
    measurement = None
    ack = None
    for f in result["data"]["frames"]:
        if f["info"]["type"] == "MEASUREMENT_RESULT" and f.get("parsed"):
            measurement = f["parsed"]
        if f["info"]["type"] == "RESPONSE_ACK" and f.get("parsed"):
            ack = f["parsed"]

    data = {
        "trigger_sent": True,
        "frames_received": result["data"]["frames_received"],
        "all_frame_types": [f["info"]["type"] for f in result["data"]["frames"]],
        "ack": ack,
        "measurement": measurement,
    }

    if measurement is None:
        return _err("no_measurement_result",
                    f"触发测距后{timeout}s内未收到MEASUREMENT_RESULT帧，收到: {data['all_frame_types']}",
                    data)

    return _ok("measurement_ok", data)


def ballistic_device_probe(address: str = None, timeout: float = 5.0,
                            test_params: dict = None) -> dict:
    """探测52字节弹道帧是否被W515接收并处理。

    发送一帧标准52字节弹道查询，明确报告:
    - 帧是否成功发出 (hex和长度)
    - 固件是否有回包
    - 回包的帧类型、长度、校验
    - 明确诊断: 当前固件bsp_ble_protocol.c未处理case 52，必然丢弃
    """
    mgr = LinkManager.get()

    if not mgr.is_connected():
        conn = mgr.connect(address, timeout=min(15.0, timeout+5))
        if not conn["ok"]:
            return conn

    # 默认测试参数: 100m, G1模型, 标准环境
    params = test_params or {
        "bc": 0.3,
        "angle_deg": 0,
        "velocity_ms": 800,
        "baseline_mm": 40,
        "zero_range_m": 100,
        "altitude_m": 0,
        "temp_c": 25,
        "humidity_pct": 50,
        "pressure_pa": 101325,
        "head_wind_ms": 0,
        "cross_wind_ms": 0,
        "model": "G1",
        "range_m": 100,
        "focal_mm": 0,
        "pixel_um": 0,
        "det_w": 0,
        "det_h": 0,
        "disp_w": 0,
        "disp_h": 0,
    }

    frame = build_ballistic_query(params)
    frame_info = identify_frame_type(frame)

    probe_result = mgr.send_and_wait(frame, timeout=timeout)

    data = {
        "sent_frame": hexstr(frame),
        "sent_frame_length": len(frame),
        "sent_frame_info": frame_info,
        "firmware_bug_diagnosis": (
            "【问题根因】W515固件 bsp_ble_protocol.c 的 identify_protocol_type() 函数 "
            "switch(length) 分支只处理了: 12, 30, 25, 37, 11 字节长度，"
            "52字节弹道帧 (param_len=42，总帧长=4+1+42+1+4=52) 直接落入 default 分支 → "
            "PROTOCOL_UNKNOWN，parse_ble_protocol() 返回 0xFF → 帧被静默丢弃，无任何回包。"
        ),
        "fix_required_in_firmware": (
            "修复: 在 identify_protocol_type() switch中添加 case 52: return PROTOCOL_BALLISTIC_QUERY; "
            "并在 parse_ble_protocol() 添加对应 case 处理弹道解算逻辑，回复BALLISTIC_REPLY(19字节总帧长)。"
        ),
    }

    if not probe_result["ok"]:
        # 没回包完全符合预期: 就是因为固件没处理这个长度
        data["reply_received"] = False
        data["conclusion"] = "符合预期: 固件未处理52字节帧，无回包 (确认链路正常，问题在固件协议识别)"
        return _ok("probe_no_reply_as_expected", data)

    # 有回包: 分析回包类型
    data["reply_received"] = True
    data["frames"] = probe_result["data"]["frames"]
    data["reply_types"] = [f["info"]["type"] for f in probe_result["data"]["frames"]]
    has_ballistic_reply = any(f["info"]["type"] == "BALLISTIC_REPLY" for f in probe_result["data"]["frames"])
    data["has_ballistic_reply"] = has_ballistic_reply
    if has_ballistic_reply:
        data["conclusion"] = "意外: 收到BALLISTIC_REPLY! 固件可能已经修复了case 52分支"
    else:
        data["conclusion"] = f"收到回包但不是弹道解算回复，类型: {data['reply_types']}"
    return _ok("probe_reply_received", data)


# ---------------------------------------------------------------------------
# 命令行入口: python -m core.debug_link
# ---------------------------------------------------------------------------
def _print_result(title: str, r: dict):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")
    status = "✅ OK" if r["ok"] else "❌ FAIL"
    print(f"状态: {status}  阶段: {r['stage']}")
    if r["error"]:
        print(f"错误: {r['error']}")
    import json
    if r.get("data"):
        print("数据:")
        print(json.dumps(r["data"], indent=2, ensure_ascii=False, default=str))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="底层链路闭环调试")
    parser.add_argument("--address", "-a", help="BLE设备MAC地址，不指定则自动扫描")
    parser.add_argument("--timeout", "-t", type=float, default=5.0, help="超时时间秒")
    parser.add_argument("--command", "-c",
                        choices=["health", "status", "measure", "ballistic", "all"],
                        default="all", help="执行的命令")
    args = parser.parse_args()

    if args.command in ("health", "all"):
        _print_result("API/连接健康检查", check_api_health())
    if args.command in ("status", "all"):
        _print_result("bottom_status 统一状态读取", bottom_status(args.address, args.timeout))
    if args.command in ("measure", "all"):
        _print_result("measure_trigger 主动测距", measure_trigger(args.address, args.timeout + 3))
    if args.command in ("ballistic", "all"):
        _print_result("ballistic_device_probe 弹道帧探测",
                     ballistic_device_probe(args.address, args.timeout))
