#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""deliver/i2_bias_range_tester 的协议层联调自检（无需真机）。

用一个假 serial 端口模拟固件应答，验证：
  帧构造 -> 下发 -> 应答切帧 -> 字段解析 -> 业务流程返回值
覆盖：0xCE 标定状态、FA 查询/设置、F8 暂存/查询/commit 全过程。
"""

from __future__ import annotations

import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL_DIR = os.path.join(os.path.dirname(HERE), "deliver", "i2_bias_range_tester")
sys.path.insert(0, TOOL_DIR)

import i2_bias_range_tester as tool  # noqa: E402


# ---------------------------------------------------------------------------
# 假串口：写进来什么，就按剧本回什么
# ---------------------------------------------------------------------------


def f8_reply(op: int, slot_ch: int, rc: int, pwm: int, fb: int, status: int = 0) -> bytes:
    buf = bytearray([0xAA, 0xFE, 0xF8, 8, op, slot_ch, rc,
                     (pwm >> 8) & 0xFF, pwm & 0xFF, (fb >> 8) & 0xFF, fb & 0xFF, status])
    x = 0
    for b in buf[2:12]:
        x ^= b
    return bytes(buf + bytes([x, 0xBB, 0xFF]))


def fa_reply(op: int, rc: int, value: int) -> bytes:
    buf = bytearray([0xAA, 0xFE, 0xFA, 4, op, rc, (value >> 8) & 0xFF, value & 0xFF])
    x = 0
    for b in buf[2:8]:
        x ^= b
    return bytes(buf + bytes([x, 0xBB, 0xFF]))


def cal_reply(state: int) -> bytes:
    buf = bytearray([0x55, 0xAA, 0xCE, state, 0xFF, 0xFF, 0xFF])
    return bytes(buf + bytes([sum(buf[2:7]) & 0xFF]))


class FakeSerial:
    """按请求自动回包的假串口。"""

    saved_max_range = 13000
    pending: dict = {}
    log: list = []

    def __init__(self, port=None, baudrate=115200, **kw):
        self.port = port
        self.baudrate = baudrate
        self.is_open = True
        self._rx = bytearray()

    # --- 供 SerialLink 调用的读写 ---
    def write(self, data: bytes) -> int:
        data = bytes(data)
        FakeSerial.log.append(data.hex().upper())
        self._rx.extend(self._respond(data))
        return len(data)

    def read(self, n: int = 1) -> bytes:
        if not self._rx:
            return b""
        chunk = bytes(self._rx[:n])
        del self._rx[:n]
        return chunk

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.is_open = False

    # --- 剧本 ---
    def _respond(self, req: bytes) -> bytes:
        if req[:3] == b"\x55\xAA\x66":
            buf = bytearray([0x55, 0xAA, 0x66, 0x01, 0xFF, 0xFF, 0x06])
            return bytes(buf + bytes([sum(buf[0:7]) & 0xFF]))
        if req[:3] == b"\x55\xAA\xCE":
            return cal_reply(0x03)          # 电压已标定 + 距离已标定
        if req[:3] == b"\xAA\xEE\xFA" and req[3] == 0x03:
            op = req[4]
            val = (req[5] << 8) | req[6]
            if op == tool.FA_QUERY:
                return fa_reply(op, 0, FakeSerial.saved_max_range)
            if op == tool.FA_SET:
                FakeSerial.saved_max_range = 13000 if val == 0 else val
                return fa_reply(op, 0, FakeSerial.saved_max_range)
            return fa_reply(op, 1, FakeSerial.saved_max_range)
        if req[:3] == b"\xAA\xEE\xF8":
            # F8 请求帧没有长度字节：AA EE F8 op slotCh vH vL xor BB FF
            op = req[3]
            sc = req[4]
            val = (req[5] << 8) | req[6]
            slot = (sc >> 4) & 0x0F
            ch = sc & 0x0F
            if op == tool.OP_STAGE:
                FakeSerial.pending[(slot, ch)] = val
                return f8_reply(op, sc, 0, val, 0)
            if op == tool.OP_QUERY:
                pwm = 1000 + slot * 10 + ch
                fb = 100 + slot + ch
                return f8_reply(op, sc, 0, pwm, fb)
            if op == tool.OP_CLEAR:
                FakeSerial.pending.clear()
                return f8_reply(op, sc, 0, 0, 0)
            if op == tool.OP_LIVE:
                return f8_reply(op, sc, 0, 118 if ch == 0 else 325, 22 if ch == 0 else 3)
            if op == tool.OP_TEMP_COMP:
                return f8_reply(op, sc, 0, 7, 1)
            if op == tool.OP_COMMIT:
                out = bytearray()
                out += f8_reply(op, sc, 0, 1, 0)                    # queued
                out += f8_reply(tool.OP_COMMIT_START, 0, 0, 0xC0DE, 0)
                for (s, c) in sorted(FakeSerial.pending):
                    out += f8_reply(tool.OP_SCAN_START, (s << 4) | c, 0,
                                    FakeSerial.pending[(s, c)], 0)
                    out += f8_reply(tool.OP_SCAN_POINT, (s << 4) | c, 0, 555, 90)
                    out += f8_reply(tool.OP_SCAN_DONE, (s << 4) | c, 0, 666, 91)
                out += f8_reply(op, 0, 0, 0, 0)                     # final
                FakeSerial.pending.clear()
                return bytes(out)
        return b""


def install_fake_serial() -> None:
    fake_mod = types.ModuleType("serial")
    fake_mod.Serial = FakeSerial  # type: ignore[attr-defined]
    ports_mod = types.ModuleType("serial.tools.list_ports")
    ports_mod.comports = lambda: []  # type: ignore[attr-defined]
    tools_mod = types.ModuleType("serial.tools")
    tools_mod.list_ports = ports_mod  # type: ignore[attr-defined]
    fake_mod.tools = tools_mod  # type: ignore[attr-defined]
    sys.modules["serial"] = fake_mod
    sys.modules["serial.tools"] = tools_mod
    sys.modules["serial.tools.list_ports"] = ports_mod


# ---------------------------------------------------------------------------
# 用例
# ---------------------------------------------------------------------------


def main() -> int:
    install_fake_serial()
    fails = 0

    def check(name, got, want):
        nonlocal fails
        ok = got == want
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {got!r}" + ("" if ok else f" != {want!r}"))
        if not ok:
            fails += 1

    logs: list = []
    link = tool.SerialLink(on_frame=lambda f: None, on_log=logs.append)
    link.open("COM_TEST", 115200)

    # 1) 标定状态
    frames, hit = link.transact(tool.build_cal_state_query(), lambda f: f.kind == "cal", 1.0)
    check("0xCE 命中", hit, True)
    check("0xCE state", frames[0].state if frames else None, 0x03)

    # 2) 限距查询
    frames, hit = link.transact(tool.build_fa(tool.FA_QUERY, 0),
                                lambda f: f.kind == "fa" and f.op == tool.FA_QUERY, 1.0)
    check("FA 查询 raw", frames[0].value if frames else None, 13000)

    # 3) 限距设置 1500m
    frames, hit = link.transact(tool.build_fa(tool.FA_SET, tool.meters_to_raw(1500)),
                                lambda f: f.kind == "fa" and f.op == tool.FA_SET, 1.0)
    check("FA 设置 raw", frames[0].value if frames else None, 15000)
    check("FA 设置米", tool.raw_to_meters(frames[0].value) if frames else None, 1500.0)

    # 4) 六次暂存
    for slot in range(3):
        for ch in (tool.CH_APD, tool.CH_LD):
            frames, hit = link.transact(
                tool.build_f8(tool.OP_STAGE, slot, ch, 110 + slot + ch),
                lambda f, s=slot, c=ch: (f.kind == "f8" and f.op == tool.OP_STAGE
                                         and f.slot == s and f.channel == c), 1.0)
            check(f"暂存 槽{slot} ch{ch} rc", frames[0].rc if frames else None, 0)

    # 5) commit 全过程
    frames, _ = link.transact(tool.build_f8(tool.OP_COMMIT, 0, 0, 0),
                              lambda f: (f.kind == "f8" and f.op == tool.OP_COMMIT
                                         and f.pwm == 0), 2.0)
    ops = [f.op for f in frames if f.kind == "f8"]
    check("commit 起始帧", tool.OP_COMMIT_START in ops, True)
    check("commit 扫描完成帧数", ops.count(tool.OP_SCAN_DONE), 6)
    check("commit 最终 rc", [f.rc for f in frames
                             if f.op == tool.OP_COMMIT and f.pwm == 0], [0])

    # 6) 读保存值
    frames, _ = link.transact(tool.build_f8(tool.OP_QUERY, 2, tool.CH_LD, 0),
                              lambda f: f.kind == "f8" and f.op == tool.OP_QUERY, 1.0)
    fr = frames[0]
    check("查询 pwm", fr.pwm, 1000 + 2 * 10 + 1)
    check("查询 fb", fr.fb, 100 + 2 + 1)

    # 7) 现场读数 / 温补
    frames, _ = link.transact(tool.build_f8(tool.OP_LIVE, 0, tool.CH_APD, 0),
                              lambda f: f.kind == "f8" and f.op == tool.OP_LIVE, 1.0)
    check("现场 APD/LD", (frames[0].pwm, frames[0].fb) if frames else None, (118, 22))

    # 8) 0x66 电压标定
    frames, hit = link.transact(tool.build_cal_vol(), lambda f: f.kind == "cal66", 1.0)
    check("0x66 命中", hit, True)
    check("0x66 state/cmd2", (frames[0].state, frames[0].value) if frames else None, (1, 6))

    # 9) TX 日志里应有可核对的十六进制
    check("TX 日志条数 > 10", len([x for x in logs if x.startswith("[TX]")]) > 10, True)

    link.close()
    print("联调自检：", "全部通过" if fails == 0 else f"{fails} 项失败")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
