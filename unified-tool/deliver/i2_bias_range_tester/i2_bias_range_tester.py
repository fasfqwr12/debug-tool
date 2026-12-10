#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
i2 电压标定 / 限距 测试工具（测试人员专用，单文件）

只做这几件事，其他一律不带：
  1) 三段电压标定  —— F8 命令：读保存值 / 写目标 VBR / 读现场电压温度
  2) 最大测量距离  —— FA 命令：查询 / 写入 / 恢复默认 1300m
  3) 一行设备状态  —— 电压是否已标定、距离是否已标定、当前限距

协议来源（固件侧与现有上位机侧都已逐字核对）：
  固件  components/device/Com_protocol/Serial_Measure/Serial_Measure.c
        components/device/Com_protocol/Params_Manage/Params_Manage.{c,h}
        components/external/soft_config.h
  上位机 web/js/device_toolbar.js   _i2BiasFrame() / _faRangeFrame()

帧格式（AA EE 帧均为 10 字节；XOR 覆盖 cmd 起的有效字节）：
  F8 请求 : AA EE F8 op slotCh vH vL xor BB FF
  F8 应答 : AA FE F8 08 op slotCh rc pwmH pwmL fbH fbL status xor BB FF   (15B)
  FA 请求 : AA EE FA 03 op vH vL xor BB FF
  FA 应答 : AA FE FA 04 op rc vH vL xor BB FF                             (11B)
  标定状态: 55 AA CE 00 FF FF FF CB -> 55 AA CE state FF infoH infoL sum  (8B)

用法：
  python i2_bias_range_tester.py              # 打开窗口
  python i2_bias_range_tester.py --port COM3  # 指定串口打开窗口
  python i2_bias_range_tester.py --selftest   # 只跑帧编解码自检
"""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
import traceback
from typing import Callable, Dict, List, Optional, Tuple

APP_TITLE = "i2 电压标定 / 限距 测试工具"
APP_SUB = "三段 APD / LD 偏置电压 · 最大测量距离"

# ---------------------------------------------------------------------------
# 协议常量
# ---------------------------------------------------------------------------

CMD_F8 = 0xF8
CMD_FA = 0xFA
CMD_CAL_STATE = 0xCE
CMD_CAL_VOL = 0x66          # 固件 Cal_LD_APD_VBR()：一键电压标定（I2_FACTORY_BIAS_CAL_ENABLE 控制）

OP_STAGE = 0x01        # 暂存目标 VBR（RAM，不落盘）
OP_COMMIT = 0x02       # 统一 commit：扫描 PWM -> 写 Flash
OP_QUERY = 0x03        # 查保存值（pwm / fb）
OP_CLEAR = 0x05        # 清暂存
OP_LIVE = 0x06         # 现场 ADC / 温度（只读）
OP_TEMP_COMP = 0x0E    # 温补现场（只读）

OP_COMMIT_START = 0x80
OP_SCAN_START = 0x81
OP_SCAN_DONE = 0x82
OP_SCAN_POINT = 0x83

CH_APD = 0
CH_LD = 1

FA_SET = 0x01
FA_QUERY = 0x03

VBR_MIN = 1
VBR_MAX = 250              # 固件 I2_Bias_StageTargetVbr 上限
RANGE_RAW_DEFAULT = 13000  # 1300m

# soft_config.h 出厂默认（仅界面提示，不作为写入依据）
DEFAULT_LD_PWM = (2530, 2458, 2163)
DEFAULT_APD_PWM = (216, 216, 331)

# 电压标定目标值：固件 Sys_app.c 的 s_i2_bias_targets[]（Cal_LD_APD_VBR 取 min/max 中点）
#   slot0: APD 118~122 -> 120V, LD  9~11 -> 10V
#   slot1: APD 118~122 -> 120V, LD 24~26 -> 25V
#   slot2: APD 138~142 -> 140V, LD 78~82 -> 80V
# 扫描起点（固件内部）：APD 410/410/600，LD 2530/2420/2020
LD_WARN_V = 80          # LD 目标超过 80 V 给额外提示（固件标定表 LD 最高 82 V）
APD_WARN_V = 142        # APD 目标超过 142 V 给额外提示
DEFAULT_APD_VBR = (120, 120, 140)
DEFAULT_LD_VBR = (10, 25, 80)

# ---------------------------------------------------------------------------
# 本地记忆（下次打开还是上次那套：串口 / 6 个目标值 / 限距 / 窗口大小）
# ---------------------------------------------------------------------------

SETTINGS_NAME = "tool_settings.json"

DEFAULT_SETTINGS: Dict = {
    "port": "",
    "baud": 115200,
    "targets": {"apd": [None, None, None], "ld": [None, None, None]},
    "default_targets": {"apd": list(DEFAULT_APD_VBR), "ld": list(DEFAULT_LD_VBR)},
    "range_m": 1300,
    "confirm_write": True,
    "window": "1120x980",
    "updated": "",
}


def settings_path() -> str:
    """优先放程序同目录（EXE 绿色版）；目录不可写时退到 %APPDATA%。"""
    if getattr(sys, "frozen", False):
        here = os.path.dirname(os.path.abspath(sys.executable))
    else:
        here = os.path.dirname(os.path.abspath(__file__))
    try:
        if os.access(here, os.W_OK):
            return os.path.join(here, SETTINGS_NAME)
    except Exception:
        pass
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    folder = os.path.join(base, "i2_bias_range_tester")
    try:
        os.makedirs(folder, exist_ok=True)
    except Exception:
        pass
    return os.path.join(folder, SETTINGS_NAME)


def load_settings() -> Dict:
    data = json.loads(json.dumps(DEFAULT_SETTINGS))  # 深拷贝默认值
    try:
        with open(settings_path(), "r", encoding="utf-8") as fp:
            raw = json.load(fp)
    except Exception:
        return data
    if not isinstance(raw, dict):
        return data
    for key in ("port", "baud", "range_m", "confirm_write", "window", "updated"):
        if raw.get(key) not in (None, ""):
            data[key] = raw[key]
    for section in ("targets", "default_targets"):
        block = raw.get(section)
        if isinstance(block, dict):
            for ch in ("apd", "ld"):
                vals = block.get(ch)
                if isinstance(vals, list) and len(vals) == 3:
                    data[section][ch] = [int(v) if isinstance(v, (int, float)) and v else None
                                         for v in vals]
    return data


def save_settings(data: Dict) -> None:
    data["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        tmp = settings_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fp:
            json.dump(data, fp, ensure_ascii=False, indent=2)
        os.replace(tmp, settings_path())
    except Exception:
        pass


F8_RC_TEXT = {
    0x00: "OK",
    0x01: "参数错误",
    0x02: "扫描失败",
    0x03: "保存失败",
    0x04: "忙（正在测距）",
    0x05: "校验错",
    0x06: "无暂存",
}
FA_RC_TEXT = {
    0x00: "OK",
    0x01: "参数非法",
    0x02: "Flash 写入失败",
    0xFF: "校验错",
}

# ---------------------------------------------------------------------------
# 视觉规范（浅色卡片 + 深色顶栏/控制台）
# ---------------------------------------------------------------------------

C = {
    "page": "#F4F6FA",
    "card": "#FFFFFF",
    "row": "#FAFBFD",
    "head": "#FFFFFF",
    "border": "#E3E8F0",
    "line": "#CBD5E1",
    "text": "#111827",
    "muted": "#3D4A5C",
    "faint": "#546276",
    "accent": "#2563EB",
    "accent_d": "#1D4ED8",
    "accent_soft": "#EFF4FF",
    "ok_soft": "#EAF7EE",
    "ok": "#15803D",
    "err": "#DC2626",
    "warn": "#D97706",
    "console": "#FBFCFE",
    "console_tx": "#1D4ED8",
    "console_rx": "#546276",
    "console_ok": "#15803D",
    "console_err": "#DC2626",
    "console_fg": "#334155",
    "console_muted": "#546276",
}

F_TITLE = ("Microsoft YaHei UI", 13, "bold")
F_SUB = ("Microsoft YaHei UI", 9)
F_H2 = ("Microsoft YaHei UI", 11, "bold")
F_BODY = ("Microsoft YaHei UI", 10)
F_BODY_B = ("Microsoft YaHei UI", 10, "bold")
F_SMALL = ("Microsoft YaHei UI", 10)
F_SMALL_B = ("Microsoft YaHei UI", 10, "bold")
F_TINY = ("Microsoft YaHei UI", 10)
F_NUM = ("Consolas", 23, "bold")
F_MONO = ("Consolas", 11, "bold")
F_MONO_S = ("Consolas", 10)

TONES = {
    "idle": {"bg": "#E9EDF3", "fg": "#475569", "dot": "#94A3B8"},
    "ok": {"bg": "#E9F7EF", "fg": "#15803D", "dot": "#16A34A"},
    "bad": {"bg": "#FDECEC", "fg": "#B42318", "dot": "#DC2626"},
    "warn": {"bg": "#FEF6E7", "fg": "#92400E", "dot": "#D97706"},
    "info": {"bg": "#EAF1FE", "fg": "#1D4ED8", "dot": "#2563EB"},
}


class ToolError(Exception):
    pass


def _hi(v: int) -> int:
    return (max(0, min(0xFFFF, int(v))) >> 8) & 0xFF


def _lo(v: int) -> int:
    return max(0, min(0xFFFF, int(v))) & 0xFF


def signed16(v: int) -> int:
    v = int(v) & 0xFFFF
    return v - 0x10000 if v >= 0x8000 else v


def slot_ch(slot: int, channel: int) -> int:
    return ((int(slot) & 0x0F) << 4) | (int(channel) & 0x0F)


# ---------------------------------------------------------------------------
# 帧构造
# ---------------------------------------------------------------------------


def build_f8(op: int, slot: int, channel: int, value: int = 0) -> bytes:
    sc = slot_ch(slot, channel)
    hi, lo = _hi(value), _lo(value)
    x = (CMD_F8 ^ (op & 0xFF) ^ sc ^ hi ^ lo) & 0xFF
    return bytes([0xAA, 0xEE, CMD_F8, op & 0xFF, sc, hi, lo, x, 0xBB, 0xFF])


def build_fa(op: int, value: int = 0) -> bytes:
    hi, lo = _hi(value), _lo(value)
    x = (CMD_FA ^ 0x03 ^ (op & 0xFF) ^ hi ^ lo) & 0xFF
    return bytes([0xAA, 0xEE, CMD_FA, 0x03, op & 0xFF, hi, lo, x, 0xBB, 0xFF])


def build_cal_state_query() -> bytes:
    body = [0x55, 0xAA, CMD_CAL_STATE, 0x00, 0xFF, 0xFF, 0xFF]
    # 固件校验只累加 buff[2..6]（不含 55 AA 帧头），见 Serial_Measure.c com_mode==2 分支
    return bytes(body + [sum(body[2:7]) & 0xFF])


def build_cal_vol() -> bytes:
    """一键电压标定 0x66：55 AA 66 00 FF FF FF sum（sum 覆盖 [2..6]）。"""
    body = [0x55, 0xAA, CMD_CAL_VOL, 0x00, 0xFF, 0xFF, 0xFF]
    return bytes(body + [sum(body[2:7]) & 0xFF])


def meters_to_raw(meters: float) -> int:
    """米 -> 100mm 单位（0.2m -> 2，1300m -> 13000）。"""
    return int(round(float(meters) * 10.0))


def raw_to_meters(raw: int) -> float:
    return float(raw) / 10.0


# ---------------------------------------------------------------------------
# 应答解析
# ---------------------------------------------------------------------------


class Frame:
    __slots__ = ("kind", "raw", "op", "slot", "channel", "rc", "pwm", "fb",
                 "status", "value", "state")

    def __init__(self, kind: str, raw: bytes, **kw) -> None:
        self.kind = kind
        self.raw = raw
        for name in self.__slots__[2:]:
            setattr(self, name, kw.get(name))

    def hex(self) -> str:
        return " ".join(f"{b:02X}" for b in self.raw)


def _parse_f8(raw: bytes) -> Frame:
    sc = raw[5]
    return Frame("f8", raw, op=raw[4], slot=(sc >> 4) & 0x0F, channel=sc & 0x0F,
                 rc=raw[6], pwm=(raw[7] << 8) | raw[8], fb=(raw[9] << 8) | raw[10],
                 status=raw[11])


def _parse_fa(raw: bytes) -> Frame:
    return Frame("fa", raw, op=raw[4], rc=raw[5], value=(raw[6] << 8) | raw[7])


def _parse_cal(raw: bytes) -> Frame:
    return Frame("cal", raw, state=raw[3], value=(raw[5] << 8) | raw[6])


def extract_frames(buffer: bytearray) -> List[Frame]:
    """从字节流切出完整应答帧，不完整就留着等后续字节。"""
    frames: List[Frame] = []
    while True:
        if len(buffer) < 3:
            break
        if buffer[0] == 0xAA and buffer[1] == 0xFE:
            cmd = buffer[2]
            if cmd == CMD_F8:
                need, length_byte = 15, 8
            elif cmd == CMD_FA:
                need, length_byte = 11, 4
            else:
                del buffer[0]
                continue
            if len(buffer) < need:
                break
            raw = bytes(buffer[:need])
            ok = raw[need - 2] == 0xBB and raw[need - 1] == 0xFF and raw[3] == length_byte
            if ok:
                x = 0
                for b in raw[2:need - 3]:
                    x ^= b
                ok = x == raw[need - 3]
            if not ok:
                del buffer[0]
                continue
            frames.append(_parse_f8(raw) if cmd == CMD_F8 else _parse_fa(raw))
            del buffer[:need]
            continue
        if buffer[0] == 0x55 and buffer[1] == 0xAA:
            need = 8
            if len(buffer) < need:
                break
            raw = bytes(buffer[:need])
            cmd = raw[2]
            # 固件 Serial_Module_Information_query_Protocol / Serial_calibration_Protocol
            # 都是 buff[7] = sum(buff[0..6])（含 55 AA）；老文档里 0xCE 示例用的是 [2..6]，两种都收
            if (sum(raw[0:7]) & 0xFF) != raw[7] and (sum(raw[2:7]) & 0xFF) != raw[7]:
                del buffer[0]
                continue
            if cmd == CMD_CAL_VOL:
                frames.append(Frame("cal66", raw, state=raw[3], value=raw[6]))
            else:
                frames.append(_parse_cal(raw))
            del buffer[:need]
            continue
        del buffer[0]
    return frames


# ---------------------------------------------------------------------------
# 串口链路
# ---------------------------------------------------------------------------


class SerialLink:
    def __init__(self, on_frame: Callable[[Frame], None], on_log: Callable[[str], None]) -> None:
        self._on_frame = on_frame
        self._on_log = on_log
        self._ser = None
        self._reader: Optional[threading.Thread] = None
        self._alive = False
        self._lock = threading.Lock()
        self._rx = bytearray()
        self._collect: Optional[List[Frame]] = None
        self._want: Optional[Callable[[Frame], bool]] = None
        self._done = threading.Event()

    @property
    def is_open(self) -> bool:
        return bool(self._ser is not None and getattr(self._ser, "is_open", False))

    def open(self, port: str, baud: int) -> None:
        try:
            import serial
        except ImportError as exc:  # pragma: no cover
            raise ToolError("缺少 pyserial，请先执行：pip install pyserial") from exc
        self.close()
        try:
            self._ser = serial.Serial(port=port, baudrate=int(baud), bytesize=8,
                                      parity="N", stopbits=1, timeout=0.05,
                                      write_timeout=1.0)
        except Exception as exc:
            raise ToolError(f"打开 {port} 失败：{exc}") from exc
        self._alive = True
        self._rx.clear()
        self._reader = threading.Thread(target=self._read_loop, name="i2-rx", daemon=True)
        self._reader.start()
        self._on_log(f"[串口] 已打开 {port} @ {baud}")

    def close(self) -> None:
        self._alive = False
        reader, self._reader = self._reader, None
        if reader is not None and reader.is_alive():
            reader.join(timeout=0.6)
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
            self._on_log("[串口] 已关闭")
        self._ser = None

    def _read_loop(self) -> None:
        while self._alive and self._ser is not None:
            try:
                chunk = self._ser.read(64)
            except Exception as exc:
                if self._alive:
                    self._on_log(f"[串口] 读异常：{exc}")
                break
            if not chunk:
                continue
            with self._lock:
                self._rx.extend(chunk)
                frames = extract_frames(self._rx)
            for frame in frames:
                self._on_frame(frame)
                with self._lock:
                    if self._collect is not None:
                        self._collect.append(frame)
                        want = self._want
                    else:
                        want = None
                if want is not None and want(frame):
                    self._done.set()

    def send(self, payload: bytes) -> None:
        if not self.is_open:
            raise ToolError("串口未打开")
        with self._lock:
            ser = self._ser
        try:
            ser.write(payload)
            ser.flush()
        except Exception as exc:
            raise ToolError(f"写串口失败：{exc}") from exc
        self._on_log("[TX] " + " ".join(f"{b:02X}" for b in payload))

    def transact(self, payload: bytes, want: Callable[[Frame], bool],
                 timeout: float = 3.0) -> Tuple[List[Frame], bool]:
        with self._lock:
            self._collect = []
            self._want = want
            self._done.clear()
        try:
            self.send(payload)
            hit = self._done.wait(timeout)
            with self._lock:
                frames = list(self._collect or [])
        finally:
            with self._lock:
                self._collect = None
                self._want = None
        return frames, hit


# ---------------------------------------------------------------------------
# 自检（无需硬件）
# ---------------------------------------------------------------------------


def selftest() -> int:
    fails = 0

    def hx(data: bytes) -> str:
        return " ".join(f"{b:02X}" for b in data)

    def check(name: str, got, want) -> None:
        nonlocal fails
        if got != want:
            fails += 1
            print(f"FAIL {name}: got={got!r} want={want!r}")
        else:
            print(f"ok   {name}")

    check("FA 查询帧", hx(build_fa(FA_QUERY, 0)), "AA EE FA 03 03 00 00 FA BB FF")
    x = (0xFA ^ 0x03 ^ 0x01 ^ 0x32 ^ 0xC8) & 0xFF
    check("FA 设置 1300m", hx(build_fa(FA_SET, 13000)),
          f"AA EE FA 03 01 32 C8 {x:02X} BB FF")
    x = (0xF8 ^ 0x01 ^ 0x10 ^ 0x00 ^ 0x6E) & 0xFF
    check("F8 暂存 槽1 APD 110V", hx(build_f8(OP_STAGE, 1, CH_APD, 110)),
          f"AA EE F8 01 10 00 6E {x:02X} BB FF")
    x = (0xF8 ^ 0x03 ^ 0x21) & 0xFF
    check("F8 查询 槽2 LD", hx(build_f8(OP_QUERY, 2, CH_LD, 0)),
          f"AA EE F8 03 21 00 00 {x:02X} BB FF")
    check("标定状态查询帧", hx(build_cal_state_query()), "55 AA CE 00 FF FF FF CB")
    check("0x66 电压标定帧", hx(build_cal_vol()), "55 AA 66 00 FF FF FF 63")

    cal66 = bytearray([0x55, 0xAA, CMD_CAL_VOL, 0x01, 0xFF, 0xFF, 0x06])
    cal66.append(sum(cal66[0:7]) & 0xFF)      # 0x66 应答校验含 55 AA
    got = extract_frames(bytearray(cal66))
    check("0x66 解析", (got[0].kind, got[0].state, got[0].value) if got else None,
          ("cal66", 1, 6))

    f8_reply = bytearray([0xAA, 0xFE, CMD_F8, 8, OP_QUERY, 0x10, 0x00,
                          0x00, 0xD8, 0x00, 0x6E, 0x00])
    x = 0
    for b in f8_reply[2:12]:
        x ^= b
    f8_reply += bytes([x, 0xBB, 0xFF])
    got = extract_frames(bytearray(f8_reply))
    check("F8 应答帧数", len(got), 1)
    check("F8 pwm/fb", (got[0].pwm, got[0].fb) if got else None, (216, 110))
    check("F8 slot/ch", (got[0].slot, got[0].channel) if got else None, (1, 0))

    fa_reply = bytearray([0xAA, 0xFE, CMD_FA, 4, FA_QUERY, 0x00, 0x32, 0xC8])
    x = 0
    for b in fa_reply[2:8]:
        x ^= b
    fa_reply += bytes([x, 0xBB, 0xFF])
    got = extract_frames(bytearray(fa_reply))
    check("FA raw", got[0].value if got else None, 13000)
    check("FA 米", raw_to_meters(got[0].value) if got else None, 1300.0)

    cal = bytearray([0x55, 0xAA, CMD_CAL_STATE, 0x03, 0xFF, 0xFF, 0xFF])
    cal.append(sum(cal[2:7]) & 0xFF)
    got = extract_frames(bytearray(cal))
    check("标定状态字节", got[0].state if got else None, 0x03)

    noise = bytearray(b"\x00\x11" + f8_reply + b"\xAA\xFE\xF8")
    got = extract_frames(noise)
    check("噪声中切帧", len(got), 1)
    check("残帧保留", len(noise), 3)

    bad = bytearray(f8_reply)
    bad[-3] ^= 0xFF  # 破坏 XOR
    check("坏校验丢弃", len(extract_frames(bad)), 0)

    check("米->raw 0.2", meters_to_raw(0.2), 2)
    check("米->raw 2000", meters_to_raw(2000), 20000)
    print("自检结果：", "全部通过" if fails == 0 else f"{fails} 项失败")
    return 0 if fails == 0 else 1


# ---------------------------------------------------------------------------
# 界面小部件（不用 ttk 默认皮肤，全部自绘）
# ---------------------------------------------------------------------------


def _make_ui(tk, root):
    """构建返回 UI 原语，避免把 tk 常量散落到业务代码里。"""

    scale = 1.0
    try:
        dpi = root.winfo_fpixels("1i")
        scale = max(1.0, dpi / 96.0)
    except Exception:
        pass

    def px(v: float) -> int:
        return int(round(v * scale))

    class Chip(tk.Canvas):
        """圆角状态胶囊：一个圆点 + 一行文字。"""

        def __init__(self, parent, width=210, height=34, bg=C["page"], text="未读取"):
            super().__init__(parent, width=px(width), height=px(height),
                             bg=bg, highlightthickness=0, bd=0)
            # 注意：不要用 self._w / self._h，tkinter 内部已占用 _w（控件路径名）
            self._cw, self._ch, self._cbg = px(width), px(height), bg
            self.set(text, "idle")

        def _rr(self, x1, y1, x2, y2, r, **kw):
            for xa, ya in ((x1, y1), (x2 - 2 * r, y1), (x1, y2 - 2 * r), (x2 - 2 * r, y2 - 2 * r)):
                self.create_oval(xa, ya, xa + 2 * r, ya + 2 * r, **kw)
            self.create_rectangle(x1 + r, y1, x2 - r, y2, **kw)
            self.create_rectangle(x1, y1 + r, x2, y2 - r, **kw)

        def set(self, text: str, tone: str = "idle") -> None:
            pal = TONES.get(tone, TONES["idle"])
            self.delete("all")
            self.configure(bg=self._cbg)
            r = (self._ch - px(4)) // 2
            self._rr(px(1), px(1), self._cw - px(1), self._ch - px(1), r,
                     fill=pal["bg"], outline="")
            cy = self._ch / 2
            d = px(4)
            self.create_oval(px(14) - d, cy - d, px(14) + d, cy + d,
                             fill=pal["dot"], outline="")
            self.create_text(px(26), cy, text=text, anchor="w",
                             fill=pal["fg"], font=F_SMALL_B)

    class Bar(tk.Canvas):
        """6 段步进进度条。"""

        def __init__(self, parent, segments=6, height=10, bg=C["card"]):
            super().__init__(parent, height=px(height), bg=bg, highlightthickness=0, bd=0)
            self._seg, self._done, self._bg = segments, 0, bg
            self.bind("<Configure>", lambda e: self._draw())

        def set(self, done: int) -> None:
            self._done = max(0, min(self._seg, int(done)))
            self._draw()

        def _draw(self) -> None:
            self.delete("all")
            w = self.winfo_width()
            if w <= 1:
                return
            gap = px(6)
            seg_w = (w - gap * (self._seg - 1)) / self._seg
            h = self.winfo_height()
            for i in range(self._seg):
                x1 = i * (seg_w + gap)
                color = C["accent"] if i < self._done else "#E2E8F0"
                self.create_rectangle(x1, 0, x1 + seg_w, h, fill=color, outline="")

    def button(parent, text, command, kind="ghost", **kw):
        pal = {
            "primary": {"bg": C["accent"], "fg": "#FFFFFF", "hover": C["accent_d"],
                        "font": F_BODY_B},
            "success": {"bg": "#15803D", "fg": "#FFFFFF", "hover": "#166534", "font": F_BODY_B},
            "ghost": {"bg": C["card"], "fg": C["text"], "hover": "#EEF2F7", "font": F_BODY},
            "danger": {"bg": C["card"], "fg": "#B91C1C", "hover": "#FEF2F2", "font": F_BODY},
        }[kind]
        ring = 0 if kind in ("primary", "success") else 1
        b = tk.Button(parent, text=text, command=command, relief="flat", bd=0,
                      highlightthickness=ring,
                      highlightbackground="#DCE3ED", highlightcolor="#DCE3ED",
                      cursor="hand2", bg=pal["bg"], fg=pal["fg"],
                      disabledforeground=pal["fg"],
                      activebackground=pal["hover"], activeforeground=pal["fg"],
                      font=pal["font"], padx=px(14), pady=px(7), **kw)
        b._pal = pal          # 记住配色，供禁用态切换
        b._kind = kind

        def _enter(_e, btn=b, pal=pal):
            if str(btn["state"]) != "disabled":
                btn.configure(bg=pal["hover"])

        def _leave(_e, btn=b, pal=pal):
            if str(btn["state"]) != "disabled":
                btn.configure(bg=pal["bg"])

        b.bind("<Enter>", _enter)
        b.bind("<Leave>", _leave)
        return b

    # 禁用态：彩色按钮变浅底 + 深色字，白底按钮变浅灰，保证任何状态下都看得清
    DIS = {
        "primary": ("#C9D9F6", "#2B4A7D"),
        "success": ("#CBE7D3", "#2C5F3D"),
        "ghost": ("#F1F3F7", "#5B6675"),
        "danger": ("#F1F3F7", "#8A5555"),
    }

    def button_state(b, enabled: bool) -> None:
        pal = getattr(b, "_pal", None)
        if pal is None:
            b.configure(state="normal" if enabled else "disabled")
            return
        if enabled:
            b.configure(state="normal", bg=pal["bg"], fg=pal["fg"],
                        disabledforeground=pal["fg"], cursor="hand2")
        else:
            bg, fg = DIS.get(getattr(b, "_kind", "ghost"), DIS["ghost"])
            b.configure(state="disabled", bg=bg, fg=fg, disabledforeground=fg,
                        cursor="arrow")

    def card(parent, title: str, accent: str = C["accent"]):
        outer = tk.Frame(parent, bg=C["card"], highlightbackground=C["border"],
                         highlightthickness=1, bd=0)
        inner = tk.Frame(outer, bg=C["card"])
        inner.pack(fill="both", expand=True, padx=px(16), pady=px(12))
        head = tk.Frame(inner, bg=C["card"])
        head.pack(fill="x", pady=(0, px(8)))
        bar = tk.Frame(head, bg=accent, width=px(3), height=px(15))
        bar.pack(side="left", padx=(0, px(8)))
        bar.pack_propagate(False)
        tk.Label(head, text=title, bg=C["card"], fg=C["text"], font=F_H2).pack(side="left")
        tk.Frame(inner, bg=C["border"], height=1).pack(fill="x", pady=(0, px(10)))
        return outer, inner, head

    def entry(parent, var, width=7, bg=None):
        return tk.Entry(parent, textvariable=var, width=width, justify="center",
                        bg=bg or C["row"], fg=C["text"], font=F_MONO,
                        relief="flat", highlightthickness=1,
                        highlightbackground=C["line"], highlightcolor=C["accent"],
                        insertbackground=C["accent"])

    return px, Chip, Bar, button, card, entry, button_state


# ---------------------------------------------------------------------------
# 界面
# ---------------------------------------------------------------------------


def _dump_layout(root) -> None:
    """布局自检：打印控件几何，并标出溢出父容器的控件（GL_LAYOUT_DUMP=1 时用）。"""
    problems = []

    def walk(w, depth=0):
        try:
            x, y = w.winfo_x(), w.winfo_y()
            ww, wh = w.winfo_width(), w.winfo_height()
        except Exception:
            return
        text = ""
        try:
            text = str(w.cget("text"))[:22]
        except Exception:
            pass
        note = ""
        parent = w.master
        if parent is not None and parent is not root:
            try:
                ht = 0
                try:
                    ht = int(parent.cget("highlightthickness") or 0)
                except Exception:
                    ht = 0
                pw, ph = parent.winfo_width() - ht, parent.winfo_height() - ht
                if x + ww > pw + 2:
                    note += " H-OVERFLOW"
                if y + wh > ph + 2:
                    note += " V-OVERFLOW"
            except Exception:
                pass
        if note:
            problems.append(f"{w.winfo_class()} '{text}' {x},{y} {ww}x{wh}{note}")
        try:
            if w.winfo_class() in ("Button", "Label") and text:
                rw_ = w.winfo_reqwidth()
                if ww + 1 < rw_:
                    problems.append(f"TRUNC {w.winfo_class()} '{text}' w={ww} req={rw_}")
        except Exception:
            pass
        if note or depth <= 2:
            print(f"{'  ' * depth}{w.winfo_class()} '{text}' {x},{y} {ww}x{wh}{note}")
        for child in w.winfo_children():
            walk(child, depth + 1)

    walk(root)
    print("---- overflow ----")
    print("\n".join(problems) if problems else "none")


def run_gui(start_port: Optional[str] = None) -> int:
    import tkinter as tk
    from tkinter import messagebox

    try:  # 高 DPI 下保持清晰
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    try:
        import serial.tools.list_ports as list_ports
    except ImportError:  # pragma: no cover
        list_ports = None

    log_queue: "queue.Queue[str]" = queue.Queue()
    frame_queue: "queue.Queue[Frame]" = queue.Queue()
    pending: List[Frame] = []
    busy = {"on": False}

    settings = load_settings()

    root = tk.Tk()
    root.title(APP_TITLE)
    root.configure(bg=C["page"])
    screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
    want = str(settings.get("window") or "")
    if not want:
        want = f"{min(1120, screen_w - 60)}x{min(980, screen_h - 80)}"
    root.geometry(want)
    root.minsize(min(1040, screen_w - 40), 780)

    px, Chip, Bar, button, card, entry, button_state = _make_ui(tk, root)

    style = None
    try:
        from tkinter import ttk
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Brand.TCombobox", fieldbackground=C["row"], background=C["row"],
                        foreground=C["text"], arrowcolor=C["muted"],
                        bordercolor=C["line"], lightcolor=C["line"], darkcolor=C["line"],
                        padding=px(5), font=F_MONO_S)
        style.map("Brand.TCombobox", fieldbackground=[("readonly", C["row"])],
                  bordercolor=[("focus", C["accent"])])
    except Exception:
        ttk = None
        style = None

    link = SerialLink(on_frame=frame_queue.put, on_log=log_queue.put)

    # ---------------- 顶栏 ----------------
    header = tk.Frame(root, bg=C["head"], height=px(64))
    header.pack(fill="x")
    header.pack_propagate(False)
    hleft = tk.Frame(header, bg=C["head"])
    hleft.pack(side="left", padx=px(18), pady=px(11))
    mark = tk.Frame(hleft, bg=C["accent"], width=px(4), height=px(34))
    mark.pack(side="left", padx=(0, px(12)))
    mark.pack_propagate(False)
    htext = tk.Frame(hleft, bg=C["head"])
    htext.pack(side="left")
    tk.Label(htext, text=APP_TITLE, bg=C["head"], fg=C["text"], font=F_TITLE).pack(anchor="w")
    tk.Label(htext, text=APP_SUB, bg=C["head"], fg=C["muted"], font=F_SUB).pack(anchor="w")
    hright = tk.Frame(header, bg=C["head"])
    hright.pack(side="right", padx=px(18))
    tk.Label(hright, text="MCU 调试口 · 115200 8N1", bg=C["head"], fg=C["muted"],
             font=F_SMALL).pack(anchor="e")
    tk.Frame(header, bg=C["border"], height=1).pack(side="bottom", fill="x")

    # ---------------- 串口工具条 ----------------
    tbar_wrap = tk.Frame(root, bg=C["page"])
    tbar_wrap.pack(fill="x", padx=px(16), pady=(px(12), px(8)))
    tbar = tk.Frame(tbar_wrap, bg=C["card"], highlightbackground=C["border"],
                    highlightthickness=1)
    tbar.pack(fill="x")
    tinner = tk.Frame(tbar, bg=C["card"])
    tinner.pack(fill="x", padx=px(14), pady=px(8))

    tk.Label(tinner, text="串口", bg=C["card"], fg=C["muted"], font=F_SMALL).pack(side="left")
    port_var = tk.StringVar()
    port_label_to_dev: Dict[str, str] = {}
    port_info: Dict[str, str] = {}
    port_box = ttk.Combobox(tinner, textvariable=port_var, width=34, state="readonly",
                            style="Brand.TCombobox") if ttk else tk.Entry(
        tinner, textvariable=port_var, width=30)
    port_box.pack(side="left", padx=(px(6), px(14)))
    tk.Label(tinner, text="波特率", bg=C["card"], fg=C["muted"], font=F_SMALL).pack(side="left")
    baud_var = tk.StringVar(value="115200")
    if ttk:
        baud_box = ttk.Combobox(tinner, textvariable=baud_var, width=8,
                                state="readonly", style="Brand.TCombobox",
                                values=("9600", "19200", "38400", "57600", "115200",
                                        "230400", "460800", "921600"))
    else:  # pragma: no cover
        baud_box = tk.Entry(tinner, textvariable=baud_var, width=10)
    baud_box.pack(side="left", padx=(px(6), px(10)))

    conn_chip = Chip(tinner, width=176, height=32, bg=C["card"], text="未连接")
    conn_chip.pack(side="right", padx=(px(10), 0))
    open_btn = button(tinner, "打开串口", None, "primary")
    open_btn.pack(side="right")
    refresh_btn = button(tinner, "刷新", None, "ghost")
    refresh_btn.pack(side="right", padx=(px(8), 0))

    # ---------------- 状态胶囊行 ----------------
    srow_wrap = tk.Frame(root, bg=C["page"])
    srow_wrap.pack(fill="x", padx=px(16))
    srow = tk.Frame(srow_wrap, bg=C["page"])
    srow.pack(fill="x")
    volt_chip = Chip(srow, width=196, height=34, bg=C["page"], text="电压标定：未读取")
    volt_chip.pack(side="left")
    limit_chip = Chip(srow, width=214, height=34, bg=C["page"], text="当前限距：未读取")
    limit_chip.pack(side="left")
    tk.Label(srow, text="状态取自 0xCE 与 FA 查询", bg=C["page"], fg=C["muted"],
             font=F_SMALL).pack(side="right")

    # ---------------- 主体 ----------------
    body = tk.Frame(root, bg=C["page"])
    body.pack(fill="x", padx=px(16), pady=(px(10), 0))
    body.columnconfigure(0, weight=3, uniform="c")
    body.columnconfigure(1, weight=2, uniform="c")
    body.rowconfigure(0, weight=0)

    # ---- 左：三段电压标定 ----
    bias_outer, bias, bias_head = card(body, "三段电压标定")
    bias_outer.grid(row=0, column=0, sticky="nsew", padx=(0, px(12)))
    tk.Label(bias_head, text="填 1~250 V　·　读保存值取设备值", bg=C["card"],
             fg=C["muted"], font=F_SMALL).pack(side="right")

    table = tk.Frame(bias, bg=C["card"], highlightbackground=C["border"],
                     highlightthickness=1)
    table.pack(fill="x")

    # 分组标题带：左=可编辑目标值，右=只读设备当前值
    tk.Label(table, text="① 目标值（可改，写入用）", bg=C["row"], fg=C["text"],
             font=F_TINY, anchor="w", padx=px(8), pady=px(4)).grid(
        row=0, column=1, columnspan=2, sticky="ew")
    tk.Label(table, text="② 设备当前值（只读）", bg=C["accent_soft"], fg=C["accent_d"],
             font=F_SMALL_B, anchor="w", padx=px(8), pady=px(4)).grid(
        row=0, column=3, columnspan=2, sticky="ew")
    tk.Label(table, text="槽位", bg=C["row"], fg=C["muted"], font=F_TINY,
             anchor="w", padx=px(6), pady=px(4)).grid(row=0, column=0, sticky="ew")

    for col, text in ((1, "APD（V）"), (2, "LD（V）"), (3, "APD  pwm → VBR"), (4, "LD  pwm → VBR")):
        bg = C["accent_soft"] if col >= 3 else C["row"]
        tk.Label(table, text=text, bg=bg, fg=C["muted"], font=F_SMALL_B, anchor="w",
                 padx=px(8), pady=px(3)).grid(row=1, column=col, sticky="ew")
    tk.Label(table, text="", bg=C["row"]).grid(row=1, column=0, sticky="ew")
    tk.Frame(table, bg=C["border"], height=1).grid(row=2, column=0, columnspan=5, sticky="ew")
    table.columnconfigure(0, weight=0)
    table.columnconfigure(1, weight=0)
    table.columnconfigure(2, weight=0)
    table.columnconfigure(3, weight=1)
    table.columnconfigure(4, weight=1)

    apd_vars = [tk.StringVar() for _ in range(3)]
    ld_vars = [tk.StringVar() for _ in range(3)]
    saved_labels: List[Tuple[tk.Label, tk.Label]] = []
    ld_entries: List[tk.Widget] = []
    for slot in range(3):
        row_bg = C["row"] if slot % 2 == 0 else C["card"]
        cells = []
        for col in range(5):
            # 后两列是设备当前值，浅蓝底高亮，测试人员一眼能看到
            bg = C["accent_soft"] if col >= 3 else row_bg
            f = tk.Frame(table, bg=bg)
            f.grid(row=slot + 3, column=col, sticky="ew", pady=px(1))
            cells.append(f)
        tk.Label(cells[0], text=f"槽位 {slot}", bg=row_bg, fg=C["text"], font=F_BODY).pack(
            anchor="w", padx=px(6), pady=px(4))
        entry(cells[1], apd_vars[slot], width=5, bg=C["row"]).pack(
            side="left", padx=px(4), pady=px(3))
        w_ld = entry(cells[2], ld_vars[slot], width=5, bg=C["row"])
        w_ld.pack(side="left", padx=px(4), pady=px(3))
        ld_entries.append(w_ld)
        l_apd = tk.Label(cells[3], text="—", bg=C["accent_soft"], fg=C["accent_d"],
                         font=F_MONO, width=15, anchor="w")
        l_apd.pack(side="left", padx=px(4), pady=px(2))
        l_ld = tk.Label(cells[4], text="—", bg=C["accent_soft"], fg=C["accent_d"],
                        font=F_MONO, width=14, anchor="w")
        l_ld.pack(side="left", padx=px(4), pady=px(2))
        saved_labels.append((l_apd, l_ld))

    ld_warn_var = tk.StringVar(value="")
    ld_warn_lbl = tk.Label(bias, textvariable=ld_warn_var, bg=C["card"], fg=C["err"],
                           font=F_SMALL_B, anchor="w", justify="left",
                           wraplength=px(600))

    def check_limits(*_a) -> None:
        over = []
        for slot, var in enumerate(ld_vars):
            try:
                val = int(float(var.get().strip()))
            except Exception:
                continue
            if val > LD_WARN_V:
                over.append(f"LD 槽{slot} {val}V")
        for slot, var in enumerate(apd_vars):
            try:
                val = int(float(var.get().strip()))
            except Exception:
                continue
            if val > APD_WARN_V:
                over.append(f"APD 槽{slot} {val}V")
        if over:
            ld_warn_var.set("⚠ 超出常规上限：" + "、".join(over))
            if not ld_warn_lbl.winfo_ismapped():
                ld_warn_lbl.pack(anchor="w", pady=(px(2), 0))
        else:
            ld_warn_var.set("")
            if ld_warn_lbl.winfo_ismapped():
                ld_warn_lbl.pack_forget()

    for w in ld_entries:
        w.bind("<KeyRelease>", check_limits)
        w.bind("<FocusOut>", check_limits)

    device_summary_var = tk.StringVar(value="设备当前：未读取（点“读保存值”）")
    tk.Label(bias, textvariable=device_summary_var, bg=C["card"], fg=C["accent_d"],
             font=F_SMALL_B, anchor="w", justify="left",
             wraplength=px(600)).pack(anchor="w", pady=(px(6), px(2)))

    tk.Label(bias,
             text=(f"默认配方 APD {DEFAULT_APD_VBR[0]}/{DEFAULT_APD_VBR[1]}/{DEFAULT_APD_VBR[2]}"
                   f" ｜ LD {DEFAULT_LD_VBR[0]}/{DEFAULT_LD_VBR[1]}/{DEFAULT_LD_VBR[2]}"),
             bg=C["card"], fg=C["muted"], font=F_TINY).pack(anchor="w", pady=(px(4), px(6)))

    bias_row1 = tk.Frame(bias, bg=C["card"])
    bias_row1.pack(fill="x")
    btn_read_saved = button(bias_row1, "读保存值", None, "ghost", width=10)
    btn_read_saved.pack(side="left")
    btn_read_live = button(bias_row1, "读现场电压/温度", None, "ghost", width=15)
    btn_read_live.pack(side="left", padx=px(8))
    btn_clear = button(bias_row1, "清暂存", None, "danger", width=9)
    btn_clear.pack(side="left")
    btn_save_recipe = button(bias_row1, "存为默认配方", None, "ghost", width=12)
    btn_save_recipe.pack(side="left", padx=(px(8), 0))

    write_row = tk.Frame(bias, bg=C["card"])
    write_row.pack(fill="x", pady=(0, px(8)))
    btn_write_bias = button(write_row, "按上面 6 个目标值写入 Flash", None, "primary")
    btn_write_bias.pack(side="left", fill="x", expand=True)
    confirm_var = tk.BooleanVar(value=True)
    chk_confirm = tk.Checkbutton(
        write_row, text="弹窗确认", variable=confirm_var, bg=C["card"], fg=C["text"],
        activebackground=C["card"], activeforeground=C["text"], selectcolor=C["card"],
        font=F_SMALL, bd=0, highlightthickness=0, cursor="hand2")
    chk_confirm.pack(side="left", padx=(px(10), 0))

    bias_prog = Bar(bias, segments=6, height=10, bg=C["card"])
    bias_prog.pack(fill="x")
    bias_status_var = tk.StringVar(value="就绪")
    tk.Label(bias, textvariable=bias_status_var, bg=C["card"], fg=C["muted"],
             font=F_SMALL, wraplength=px(520), justify="left").pack(anchor="w", pady=(px(6), px(4)))

    tk.Frame(bias, bg=C["card"]).pack(fill="both", expand=True)   # 弹性空白，把读数条压到底部
    live_var = tk.StringVar(value="现场读数：未读取")
    live_box = tk.Frame(bias, bg=C["row"], highlightbackground=C["border"],
                        highlightthickness=1)
    live_box.pack(fill="x", pady=(px(4), 0))
    tk.Label(live_box, textvariable=live_var, bg=C["row"], fg=C["text"], font=F_MONO_S,
             anchor="w", justify="left", wraplength=px(560), padx=px(10),
             pady=px(8)).pack(fill="x")

    # ---- 右：限距 ----
    rng_outer, rng, rng_head = card(body, "最大测量距离", C["ok"])
    rng_outer.grid(row=0, column=1, sticky="nsew")
    tk.Label(rng_head, text="Max_Range", bg=C["card"], fg=C["muted"],
             font=F_SMALL).pack(side="right")

    tk.Label(rng, text="当前生效值", bg=C["card"], fg=C["muted"], font=F_SMALL).pack(anchor="w")
    range_now_var = tk.StringVar(value="—")
    val_row = tk.Frame(rng, bg=C["card"])
    val_row.pack(anchor="w", pady=(px(2), px(2)))
    range_now_lbl = tk.Label(val_row, textvariable=range_now_var, bg=C["card"],
                             fg=C["text"], font=F_NUM)
    range_now_lbl.pack(side="left")
    tk.Label(val_row, text="米", bg=C["card"], fg=C["muted"], font=F_BODY).pack(
        side="left", padx=(px(6), 0), pady=(px(9), 0))
    range_raw_var = tk.StringVar(value="raw —（单位 100mm）")
    tk.Label(rng, textvariable=range_raw_var, bg=C["card"], fg=C["muted"],
             font=F_TINY).pack(anchor="w", pady=(0, px(14)))

    tk.Label(rng, text="目标距离（米）", bg=C["card"], fg=C["muted"], font=F_SMALL).pack(anchor="w")
    range_in_var = tk.StringVar(value="1300")
    e_range = entry(rng, range_in_var, width=12, bg=C["row"])
    e_range.configure(font=("Consolas", 14, "bold"), justify="left")
    e_range.pack(anchor="w", pady=(px(4), px(2)), ipady=px(4), ipadx=px(4))
    tk.Label(rng, text="0.2 ~ 2000 米；填 0 = 恢复默认 1300 米", bg=C["card"],
             fg=C["muted"], font=F_TINY).pack(anchor="w", pady=(0, px(14)))

    btn_range_query = button(rng, "查询当前值", None, "ghost")
    btn_range_query.pack(fill="x")
    btn_range_write = button(rng, "写入 Flash", None, "primary")
    btn_range_write.pack(fill="x", pady=px(8))
    btn_range_default = button(rng, "恢复默认 1300 米", None, "ghost")
    btn_range_default.pack(fill="x")

    tk.Frame(rng, bg=C["card"]).pack(fill="both", expand=True)    # 弹性空白，把状态压到底部
    rng_status_var = tk.StringVar(value="就绪")
    tk.Label(rng, textvariable=rng_status_var, bg=C["card"], fg=C["muted"], font=F_SMALL,
             wraplength=px(320), justify="left").pack(anchor="w", pady=(px(6), 0))

    # ---------------- 扫描过程（commit 实时解析 0x81 / 0x83 / 0x82） ----------------
    scan_wrap = tk.Frame(root, bg=C["page"])
    scan_wrap.pack(fill="x", padx=px(16), pady=(px(10), 0))
    scan_outer, scan, scan_head = card(scan_wrap, "扫描过程（commit 实时）")
    scan_outer.pack(fill="x")
    tk.Label(scan_head, text="0x81 目标 → 0x83 扫描点 → 0x82 结果",
             bg=C["card"], fg=C["muted"], font=F_TINY).pack(side="right")

    scan_grid = tk.Frame(scan, bg=C["card"], highlightbackground=C["border"],
                         highlightthickness=1)
    scan_grid.pack(fill="x")
    span = 4
    for col, text in enumerate(("通道", "槽位 0", "槽位 1", "槽位 2")):
        tk.Label(scan_grid, text=text, bg=C["row"], fg=C["muted"], font=F_SMALL_B,
                 anchor="w", padx=px(6), pady=px(3)).grid(
            row=0, column=col, sticky="nsew")
    tk.Frame(scan_grid, bg=C["border"], height=1).grid(row=1, column=0, columnspan=span,
                                                       sticky="ew")
    scan_cells = {}
    for r, (ch, name) in enumerate(((CH_APD, "APD"), (CH_LD, "LD")), start=2):
        row_bg = C["row"] if ch == CH_APD else C["card"]
        tk.Label(scan_grid, text=name, bg=row_bg, fg=C["text"], font=F_SMALL_B,
                 anchor="w", padx=px(6), pady=px(3)).grid(row=r, column=0, sticky="nsew")
        for slot in range(3):
            lbl = tk.Label(scan_grid, text="—", bg=row_bg, fg=C["muted"], font=F_MONO_S,
                           anchor="w", padx=px(6), pady=px(3))
            lbl.grid(row=r, column=slot + 1, sticky="nsew")
            scan_cells[(slot, ch)] = {"lbl": lbl, "target": None, "bg": row_bg}
    scan_grid.columnconfigure(0, weight=0)
    for c in range(1, span):
        scan_grid.columnconfigure(c, weight=1, uniform="scan")

    def scan_reset() -> None:
        for cell in scan_cells.values():
            cell["target"] = None
            cell["lbl"].configure(text="—", fg=C["muted"])

    # ---------------- 日志（浅色） ----------------
    cons_wrap = tk.Frame(root, bg=C["page"])
    cons_wrap.pack(fill="both", expand=True, padx=px(16), pady=(px(12), px(16)))
    cons = tk.Frame(cons_wrap, bg=C["card"], highlightbackground=C["border"],
                    highlightthickness=1)
    cons.pack(fill="both", expand=True)
    cons_head = tk.Frame(cons, bg=C["card"])
    cons_head.pack(fill="x", padx=px(12), pady=(px(8), 0))
    cbar = tk.Frame(cons_head, bg=C["line"], width=px(3), height=px(12))
    cbar.pack(side="left", padx=(0, px(7)))
    cbar.pack_propagate(False)
    tk.Label(cons_head, text="操作日志", bg=C["card"], fg=C["muted"],
             font=F_SMALL_B).pack(side="left")
    clear_log_btn = tk.Button(cons_head, text="清空", command=None, relief="flat", bd=0,
                              bg=C["card"], fg=C["muted"], activebackground=C["row"],
                              activeforeground=C["text"], font=F_TINY, cursor="hand2",
                              padx=px(8), pady=px(2), highlightthickness=0)
    clear_log_btn.pack(side="right")
    tk.Frame(cons, bg=C["border"], height=1).pack(fill="x", pady=(px(6), 0))

    log_text = tk.Text(cons, height=(7 if screen_h >= 1000 else 4), wrap="none", bg=C["console"], fg=C["console_fg"],
                       insertbackground=C["accent"], font=F_MONO_S, relief="flat", bd=0,
                       padx=px(12), pady=px(6), highlightthickness=0)
    log_text.pack(fill="both", expand=True)
    log_text.tag_configure("ts", foreground=C["console_muted"])
    log_text.tag_configure("tx", foreground=C["console_tx"])
    log_text.tag_configure("rx", foreground=C["console_rx"])
    log_text.tag_configure("ok", foreground=C["console_ok"])
    log_text.tag_configure("err", foreground=C["console_err"])
    log_text.tag_configure("info", foreground=C["console_fg"])

    def log(text: str, tag: str = "") -> None:
        if not tag:
            if text.startswith("[TX]"):
                tag = "tx"
            elif text.startswith("[RX]"):
                tag = "rx"
            elif "[错误]" in text or "失败" in text:
                tag = "err"
            elif "成功" in text:
                tag = "ok"
            else:
                tag = "info"
        log_text.insert("end", time.strftime("%H:%M:%S "), "ts")
        log_text.insert("end", text + "\n", tag)
        log_text.see("end")
        if int(log_text.index("end-1c").split(".")[0]) > 1200:
            log_text.delete("1.0", "300.0")

    # ---------------- 公共 ----------------
    all_buttons = (btn_read_saved, btn_read_live, btn_clear, btn_write_bias,
                   btn_range_query, btn_range_write, btn_range_default)

    def set_buttons(enabled: bool) -> None:
        busy["on"] = not enabled
        for b in all_buttons:
            button_state(b, enabled)

    def require_link() -> None:
        if not link.is_open:
            raise ToolError("串口未打开：请先选串口并点“打开串口”")

    def drain(seconds: float) -> List[Frame]:
        """在界面线程里短暂等待，期间保持界面刷新；返回这期间收到的帧。"""
        got: List[Frame] = []
        end = time.time() + seconds
        while True:
            try:
                root.update()
            except Exception:
                pass
            while pending:
                got.append(pending.pop(0))
            if time.time() >= end:
                return got
            time.sleep(0.02)

    # ---------------- 状态查询 ----------------
    def query_cal_state() -> None:
        frames, _ = link.transact(build_cal_state_query(),
                                  lambda f: f.kind == "cal", timeout=1.5)
        cals = [f for f in frames if f.kind == "cal"]
        if not cals:
            volt_chip.set("电压标定：无应答", "bad")
            log("[状态] 0xCE 无应答（检查串口 / 波特率 / 接线）")
            return
        state = cals[0].state
        volt_ok = bool(state & 0x01)
        volt_chip.set(f"电压标定：{'已标定' if volt_ok else '未标定'}",
                      "ok" if volt_ok else "bad")
        # 本型号不使用距离标定，Cal_state bit1 只进日志，不上界面
        log(f"[状态] Cal_state=0x{state:02X} 电压={'已标定' if volt_ok else '未标定'}")

    def query_range(silent: bool = False) -> None:
        frames, _ = link.transact(build_fa(FA_QUERY, 0),
                                  lambda f: f.kind == "fa" and f.op == FA_QUERY, timeout=1.5)
        fas = [f for f in frames if f.kind == "fa" and f.op == FA_QUERY]
        if not fas:
            range_now_var.set("—")
            range_raw_var.set("raw —（无应答）")
            limit_chip.set("当前限距：无应答", "bad")
            if not silent:
                rng_status_var.set("查询无应答")
            log("[限距] 查询无应答")
            return
        fa = fas[0]
        meters = raw_to_meters(fa.value)
        range_now_var.set(f"{meters:.1f}")
        range_raw_var.set(f"raw {fa.value}（单位 100mm）")
        limit_chip.set(f"当前限距：{meters:.1f} m", "info")
        rng_status_var.set("查询成功")
        log(f"[限距] 当前 raw={fa.value} = {meters:.1f} 米")

    # ---------------- 读保存值 ----------------
    def read_saved_values(fill_empty_only: bool = False) -> None:
        require_link()
        set_buttons(False)
        bias_status_var.set("正在读取 6 个槽位保存值…")
        collected = {}
        try:
            for slot in range(3):
                for ch, name in ((CH_APD, "APD"), (CH_LD, "LD")):
                    frames, _ = link.transact(
                        build_f8(OP_QUERY, slot, ch, 0),
                        lambda f, s=slot, c=ch: (f.kind == "f8" and f.op == OP_QUERY
                                                 and f.slot == s and f.channel == c),
                        timeout=1.5)
                    got = [f for f in frames if f.kind == "f8" and f.op == OP_QUERY
                           and f.slot == slot and f.channel == ch]
                    lbl = saved_labels[slot][0 if ch == CH_APD else 1]
                    if not got:
                        lbl.configure(text="无应答", fg=C["err"])
                        log(f"[F8] 槽位{slot} {name} 查询无应答")
                        continue
                    fr = got[0]
                    collected[(slot, ch)] = fr.fb
                    lbl.configure(text=f"{fr.pwm} → {fr.fb}V", fg=C["accent_d"])
                    if VBR_MIN <= fr.fb <= VBR_MAX:   # 合法就填进目标框，省手输
                        var = (apd_vars if ch == CH_APD else ld_vars)[slot]
                        if not fill_empty_only or not var.get().strip():
                            var.set(str(fr.fb))
                    log(f"[F8] 槽位{slot} {name} 保存 pwm={fr.pwm} fb={fr.fb}V "
                        f"({F8_RC_TEXT.get(fr.rc, fr.rc)})")
            if collected:
                def _fmt(ch_):
                    return "/".join(str(collected.get((i_, ch_), "—")) for i_ in range(3))
                device_summary_var.set(
                    f"设备当前：APD {_fmt(CH_APD)} V  ｜  LD {_fmt(CH_LD)} V")
            try:
                check_limits()
            except Exception:
                pass
            bias_status_var.set("保存值读取完成" + ("（空框已按设备值填入）" if fill_empty_only else ""))
            persist()
        except ToolError as exc:
            bias_status_var.set(str(exc))
            log(f"[错误] {exc}")
        finally:
            set_buttons(True)

    # ---------------- 读现场 ----------------
    def read_live() -> None:
        require_link()
        set_buttons(False)
        bias_status_var.set("正在读取现场电压 / 温度…")
        try:
            out: List[str] = []

            def ask(op: int, sub: int) -> Optional["Frame"]:
                frs, _hit = link.transact(build_f8(op, 0, sub, 0),
                                          lambda f, o=op: f.kind == "f8" and f.op == o,
                                          timeout=1.5)
                got = [f for f in frs if f.kind == "f8" and f.op == op]
                return got[0] if got else None

            live = ask(OP_LIVE, CH_APD)
            if live:
                out.append(f"现场 APD {live.pwm}V ｜ LD {live.fb}V")
            temp = ask(OP_LIVE, CH_LD)
            if temp:
                out.append(f"温度 {temp.pwm / 10.0:.1f}℃ ｜ ΔT {signed16(temp.fb) / 10.0:+.1f}℃")
            comp = ask(OP_TEMP_COMP, 0x01)
            if comp:
                out.append(f"温补 ΔPWM {signed16(comp.pwm):+d}（标定标志 {comp.fb}）")
            boot = ask(OP_TEMP_COMP, 0x00)
            if boot:
                out.append(f"板温 {boot.pwm / 10.0:.1f}℃ / 校准 {boot.fb / 10.0:.1f}℃")
            live_var.set("现场：" + ("\n".join(out) if out else "无应答"))
            log(f"[F8] 现场：{' | '.join(out) if out else '无应答'}")
            bias_status_var.set("现场读取完成")
        except ToolError as exc:
            bias_status_var.set(str(exc))
            log(f"[错误] {exc}")
        finally:
            set_buttons(True)

    # ---------------- 写三段电压 ----------------
    def read_targets() -> List[Tuple[int, int, int]]:
        values: List[Tuple[int, int, int]] = []
        for slot in range(3):
            for var, name, ch in ((apd_vars[slot], "APD", CH_APD), (ld_vars[slot], "LD", CH_LD)):
                raw = var.get().strip()
                if not raw:
                    raise ToolError(f"槽位{slot} {name} 目标电压不能为空")
                try:
                    val = int(float(raw))
                except ValueError:
                    raise ToolError(f"槽位{slot} {name} 必须是整数")
                if not (VBR_MIN <= val <= VBR_MAX):
                    raise ToolError(f"槽位{slot} {name} 必须在 {VBR_MIN}~{VBR_MAX} V 之间")
                values.append((slot, ch, val))
        return values

    def save_recipe() -> None:
        try:
            targets = read_targets()
        except ToolError as exc:
            bias_status_var.set(str(exc))
            messagebox.showwarning("输入有误", str(exc), parent=root)
            return
        if not messagebox.askyesno(
                "存为默认配方",
                "把当前 6 个目标值存成本机默认配方？\n"
                "以后记忆被清空或换机器时，按这套值打开。", parent=root):
            return
        data = collect_settings()
        data["default_targets"] = {
            "apd": [v for (_s, ch, v) in targets if ch == CH_APD],
            "ld": [v for (_s, ch, v) in targets if ch == CH_LD],
        }
        save_settings(data)
        bias_status_var.set("已存为默认配方（下次打开自动带出）")
        log("[设置] 当前 6 个目标值已存为默认配方")

    def confirm_dialog(targets: dict) -> bool:
        """写入前确认：把 6 个目标电压用大字高亮列出来，让测试人员核对。"""
        dlg = tk.Toplevel(root)
        dlg.title("确认写入 Flash")
        dlg.configure(bg=C["page"])
        dlg.transient(root)
        dlg.resizable(False, False)
        try:
            dlg.grab_set()
        except Exception:
            pass

        box = tk.Frame(dlg, bg=C["card"], highlightbackground=C["border"],
                       highlightthickness=1)
        box.pack(fill="both", expand=True, padx=px(18), pady=px(18))

        tk.Label(box, text="请核对要写入的 6 个目标电压", bg=C["card"], fg=C["text"],
                 font=("Microsoft YaHei UI", 13, "bold")).pack(
            anchor="w", padx=px(16), pady=(px(14), px(2)))
        tk.Label(box, text="APD 三个槽先扫，再扫 LD 三个槽；写入期间不要测距、不要断电。",
                 bg=C["card"], fg=C["muted"], font=F_SMALL).pack(anchor="w", padx=px(16))

        grid = tk.Frame(box, bg=C["card"])
        grid.pack(fill="x", padx=px(16), pady=(px(12), px(4)))
        for col, head in enumerate(("槽位", "APD 目标", "LD 目标")):
            tk.Label(grid, text=head, bg=C["row"], fg=C["muted"], font=F_SMALL_B,
                     anchor="center", padx=px(8), pady=px(5)).grid(
                row=0, column=col, sticky="ew", padx=(0, px(6)))
        for slot in range(3):
            tk.Label(grid, text=f"槽位 {slot}", bg=C["row"] if slot % 2 == 0 else C["card"],
                     fg=C["text"], font=F_BODY, anchor="center", padx=px(8), pady=px(8)).grid(
                row=slot + 1, column=0, sticky="ew", padx=(0, px(6)), pady=(0, px(4)))
            for col, key in ((1, "apd"), (2, "ld")):
                cellbg = C["accent_soft"] if key == "apd" else C["ok_soft"]
                fg = C["accent_d"] if key == "apd" else C["ok"]
                cell = tk.Frame(grid, bg=cellbg)
                cell.grid(row=slot + 1, column=col, sticky="ew", padx=(0, px(6)),
                          pady=(0, px(4)))
                tk.Label(cell, text=f"{targets[key][slot]}", bg=cellbg, fg=fg,
                         font=("Consolas", 20, "bold"), anchor="center",
                         padx=px(14), pady=px(6)).pack(side="left", expand=True)
                tk.Label(cell, text="V", bg=cellbg, fg=fg, font=F_SMALL).pack(
                    side="left", padx=(0, px(10)))

        result = {"ok": False}

        def do_ok() -> None:
            result["ok"] = True
            dlg.destroy()

        btns = tk.Frame(box, bg=C["card"])
        btns.pack(fill="x", padx=px(16), pady=(px(8), px(14)))
        btn_ok = button(btns, "确认写入", do_ok, "primary", width=10)
        btn_ok.pack(side="right")
        btn_cancel = button(btns, "取消", dlg.destroy, "ghost", width=8)
        btn_cancel.pack(side="right", padx=(0, px(8)))

        dlg.update_idletasks()
        try:
            rx, ry = root.winfo_rootx(), root.winfo_rooty()
            rw, rh = root.winfo_width(), root.winfo_height()
            dw, dh = dlg.winfo_width(), dlg.winfo_height()
            dlg.geometry(f"+{rx + (rw - dw) // 2}+{ry + (rh - dh) // 2}")
        except Exception:
            pass
        dlg.protocol("WM_DELETE_WINDOW", dlg.destroy)
        dlg.wait_window()
        return result["ok"]

    def write_bias() -> None:
        require_link()
        try:
            targets = read_targets()
        except ToolError as exc:
            bias_status_var.set(str(exc))
            messagebox.showwarning("输入有误", str(exc), parent=root)
            return

        apd_v = [val for slot, ch, val in targets if ch == CH_APD]
        ld_v = [val for slot, ch, val in targets if ch == CH_LD]

        # LD > 80 V / APD > 142 V：先给一条醒目的二次确认（默认“否”）
        hot = []
        for slot, ch, val in targets:
            if ch == CH_LD and val > LD_WARN_V:
                hot.append(f"LD 槽{slot} = {val} V（上限 {LD_WARN_V} V）")
            elif ch == CH_APD and val > APD_WARN_V:
                hot.append(f"APD 槽{slot} = {val} V（上限 {APD_WARN_V} V）")
        if hot:
            msg = ("以下目标超出固件标定表的常规范围：\n\n  " + "\n  ".join(hot) +
                   "\n\n电压过高可能导致模块发热、损坏或测距异常。\n确定要继续写入吗？")
            if not messagebox.askyesno("超出常规电压范围", msg, parent=root,
                                       icon="warning", default="no"):
                return
        if confirm_var.get() and not confirm_dialog({"apd": apd_v, "ld": ld_v}):
            return

        set_buttons(False)
        bias_prog.set(0)
        scan_reset()
        scan_done = {"n": 0}
        try:
            for slot, channel, val in targets:
                label = f"槽位{slot} {'APD' if channel == CH_APD else 'LD'}"
                bias_status_var.set(f"正在暂存 {label} = {val} V …")
                frames, _ = link.transact(
                    build_f8(OP_STAGE, slot, channel, val),
                    lambda f, s=slot, c=channel: (f.kind == "f8" and f.op == OP_STAGE
                                                  and f.slot == s and f.channel == c),
                    timeout=2.0)
                reps = [f for f in frames if f.kind == "f8" and f.op == OP_STAGE
                        and f.slot == slot and f.channel == channel]
                if not reps:
                    raise ToolError(f"{label} 暂存无应答")
                if reps[0].rc != 0:
                    raise ToolError(f"{label} 暂存失败：{F8_RC_TEXT.get(reps[0].rc, reps[0].rc)}")
                log(f"[F8] 暂存 {label} = {val} V")

            bias_status_var.set("6 项已暂存，正在 commit（固件扫描 PWM，最长约 2 分钟）…")
            log("[F8] 发送 commit，等待固件进度帧…")
            link.send(build_f8(OP_COMMIT, 0, 0, 0))

            deadline = time.time() + 200.0
            final_rc: Optional[int] = None
            while time.time() < deadline:
                for fr in drain(0.3):
                    if fr.kind != "f8":
                        continue
                    if fr.op in (OP_SCAN_START, OP_SCAN_POINT, OP_SCAN_DONE):
                        cell = scan_cells.get((fr.slot, fr.channel))
                        if cell is not None:
                            if fr.op == OP_SCAN_START:
                                cell["target"] = fr.pwm
                                cell["lbl"].configure(
                                    text=f"目标 {fr.pwm}V …", fg=C["muted"])
                            elif fr.op == OP_SCAN_POINT:
                                tgt = cell["target"] if cell["target"] is not None else "?"
                                cell["lbl"].configure(
                                    text=f"目标 {tgt}V  pwm {fr.pwm}  fb {fr.fb}V",
                                    fg=C["text"])
                            else:
                                tgt = cell["target"] if cell["target"] is not None else "?"
                                ok = fr.rc == 0
                                cell["lbl"].configure(
                                    text=(f"目标 {tgt}V  pwm {fr.pwm}  fb {fr.fb}V  "
                                          f"{'OK' if ok else 'RC' + str(fr.rc)}"),
                                    fg=C["ok"] if ok else C["err"])
                    if fr.op == OP_COMMIT_START:
                        log(f"[F8] commit 已启动（pwm=0x{fr.pwm:04X}）")
                    elif fr.op == OP_SCAN_START:
                        log(f"[F8] 开始扫描 槽位{fr.slot} "
                            f"{'APD' if fr.channel == CH_APD else 'LD'} 目标 {fr.pwm}V")
                        bias_status_var.set(f"正在扫描 槽位{fr.slot} "
                                            f"{'APD' if fr.channel == CH_APD else 'LD'}"
                                            f"（目标 {fr.pwm} V）…")
                    elif fr.op == OP_SCAN_POINT:
                        bias_status_var.set(f"扫描中 槽位{fr.slot} pwm={fr.pwm} fb={fr.fb}")
                    elif fr.op == OP_SCAN_DONE:
                        scan_done["n"] += 1
                        bias_prog.set(scan_done["n"])
                        log(f"[F8] 扫描完成 槽位{fr.slot} "
                            f"{'APD' if fr.channel == CH_APD else 'LD'} pwm={fr.pwm} "
                            f"fb={fr.fb}V → {F8_RC_TEXT.get(fr.rc, fr.rc)}")
                    elif fr.op == OP_COMMIT and fr.pwm == 0:
                        final_rc = fr.rc
                        break
                if final_rc is not None:
                    break

            if final_rc is None:
                bias_status_var.set("commit 等待超时：固件可能仍在写 Flash，稍后点“读保存值”复核")
                log("[F8] commit 超时，未收到最终应答")
                return
            if final_rc == 0:
                bias_prog.set(6)
                bias_status_var.set("写入成功，正在自动复核保存值…")
                log("[F8] commit 成功，配置已写入 Flash")
                persist()
                read_saved_values()
            else:
                bias_status_var.set(f"commit 失败：{F8_RC_TEXT.get(final_rc, final_rc)}")
                log(f"[F8] commit 失败 rc={final_rc} {F8_RC_TEXT.get(final_rc, '')}")
        except ToolError as exc:
            bias_status_var.set(str(exc))
            log(f"[错误] {exc}")
        finally:
            set_buttons(True)

    # ---------------- 清暂存 ----------------
    def clear_staged() -> None:
        require_link()
        set_buttons(False)
        try:
            frames, _ = link.transact(build_f8(OP_CLEAR, 0, 0, 0),
                                      lambda f: f.kind == "f8" and f.op == OP_CLEAR, timeout=2.0)
            reps = [f for f in frames if f.kind == "f8" and f.op == OP_CLEAR]
            if reps and reps[0].rc == 0:
                bias_status_var.set("暂存已清除（Flash 里的旧值不变）")
                log("[F8] 暂存已清除")
            else:
                bias_status_var.set("清暂存失败：" +
                                    (F8_RC_TEXT.get(reps[0].rc, reps[0].rc) if reps else "无应答"))
        except ToolError as exc:
            bias_status_var.set(str(exc))
            log(f"[错误] {exc}")
        finally:
            set_buttons(True)

    # ---------------- 限距写入 ----------------
    def write_range(to_default: bool = False) -> None:
        require_link()
        if to_default:
            meters = 1300.0
        else:
            text = range_in_var.get().strip()
            if not text:
                messagebox.showwarning("输入有误", "请输入距离（0.2~2000 米，0=默认）", parent=root)
                return
            try:
                meters = float(text)
            except ValueError:
                messagebox.showwarning("输入有误", "距离必须是数字", parent=root)
                return
            if meters != 0 and not (0.2 <= meters <= 2000):
                messagebox.showwarning("输入有误", "距离必须在 0.2~2000 米之间（0=默认 1300 米）",
                                       parent=root)
                return

        raw = 0 if meters == 0 else meters_to_raw(meters)
        shown = "默认 1300 米" if raw == 0 else f"{meters:.1f} 米（raw={raw}）"
        if not messagebox.askyesno("确认写入",
                                   f"将把 Max_Range 写为 {shown} 并立即写入 Flash，是否继续？",
                                   parent=root):
            return

        set_buttons(False)
        rng_status_var.set("正在写入…")
        try:
            frames, _ = link.transact(build_fa(FA_SET, raw),
                                      lambda f: f.kind == "fa" and f.op == FA_SET, timeout=2.5)
            reps = [f for f in frames if f.kind == "fa" and f.op == FA_SET]
            if not reps:
                rng_status_var.set("写入无应答")
                log("[限距] 写入无应答")
                return
            fa = reps[0]
            if fa.rc == 0:
                meters_now = raw_to_meters(fa.value)
                range_now_var.set(f"{meters_now:.1f}")
                range_raw_var.set(f"raw {fa.value}（单位 100mm）")
                limit_chip.set(f"当前限距：{meters_now:.1f} m", "info")
                rng_status_var.set("写入成功")
                log(f"[限距] 写入成功，当前 raw={fa.value} = {meters_now:.1f} 米")
                persist()
            else:
                rng_status_var.set(f"写入失败：{FA_RC_TEXT.get(fa.rc, fa.rc)}")
                log(f"[限距] 写入失败 rc={fa.rc} {FA_RC_TEXT.get(fa.rc, '')}")
        except ToolError as exc:
            rng_status_var.set(str(exc))
            log(f"[错误] {exc}")
        finally:
            set_buttons(True)

    # ---------------- 开关串口 ----------------
    def toggle_port() -> None:
        if link.is_open:
            link.close()
            conn_chip.set("未连接", "idle")
            open_btn.configure(text="打开串口")
            set_buttons(False)
            volt_chip.set("电压标定：未读取", "idle")
            limit_chip.set("当前限距：未读取", "idle")
            return
        port = selected_port()
        if not port:
            messagebox.showwarning("没有串口", "没有可用串口，请检查 USB 转串口线后点“刷新”", parent=root)
            return
        try:
            baud = int(baud_var.get())
        except ValueError:
            messagebox.showwarning("波特率有误", "波特率必须是整数", parent=root)
            return
        dev_info = port_info.get(port, "")
        if dev_info and "—" in dev_info.split("VID:PID")[-1][:9]:
            log(f"[串口] 提示：{port} 不是 USB 串口，标定一般接 USB-TTL（CP210x/CH340）")
        try:
            link.open(port, baud)
        except ToolError as exc:
            conn_chip.set("未连接", "bad")
            messagebox.showerror("打开失败", str(exc), parent=root)
            log(f"[错误] {exc}")
            return
        conn_chip.set(f"已连接 {port}", "ok")
        open_btn.configure(text="关闭串口")
        set_buttons(True)
        persist()
        log("[串口] 开始自检：读标定状态 + 当前限距 + 保存值")
        try:
            query_cal_state()
            query_range(silent=True)
            read_saved_values(fill_empty_only=True)
        except ToolError as exc:
            log(f"[错误] {exc}")

    def port_desc(p) -> str:
        desc = (getattr(p, "description", "") or "").strip()
        if not desc or desc.upper().startswith("N/A"):
            desc = "未知设备"
        # 描述里常带 "(COM3)"，和前面的设备名重复，去掉
        if desc.endswith(f"({p.device})"):
            desc = desc[: -len(f"({p.device})")].strip()
        return desc

    def port_vidpid(p) -> str:
        vid, pid = getattr(p, "vid", None), getattr(p, "pid", None)
        return f"{vid:04X}:{pid:04X}" if vid and pid else "—"

    def port_extra(p) -> str:
        bits = []
        manu = (getattr(p, "manufacturer", "") or "").strip()
        if manu:
            bits.append(f"厂商 {manu}")
        bits.append(f"VID:PID {port_vidpid(p)}")
        sn = (getattr(p, "serial_number", "") or "").strip()
        if sn:
            bits.append(f"SN {sn}")
        return " ｜ ".join(bits)

    def selected_port() -> str:
        label = port_var.get().strip()
        return port_label_to_dev.get(label, label)

    tip = {"win": None}

    def hide_tip(*_a) -> None:
        if tip["win"] is not None:
            try:
                tip["win"].destroy()
            except Exception:
                pass
            tip["win"] = None

    def show_tip(text: str) -> None:
        hide_tip()
        win = tk.Toplevel(root)
        win.wm_overrideredirect(True)
        win.configure(bg=C["border"])
        tk.Label(win, text=text, bg="#FFFFFF", fg=C["text"], font=F_TINY,
                 justify="left", anchor="w", padx=px(8), pady=px(6)).pack(padx=1, pady=1)
        win.wm_geometry(f"+{root.winfo_pointerx() + 14}+{root.winfo_pointery() + 18}")
        tip["win"] = win

    def port_tip_text() -> str:
        if not port_info:
            return "未扫描到串口"
        lines = []
        for dev, extra in port_info.items():
            label = next((l for l, d in port_label_to_dev.items() if d == dev), dev)
            lines.append(f"{label}\n    {extra}")
        return "\n".join(lines)

    def update_port_detail(*_a) -> None:
        pass

    def refresh_ports() -> None:
        ports = list(list_ports.comports()) if list_ports else []
        # USB 转串口（有 VID）优先，蓝牙/主板口排后面，避免默认选到蓝牙口
        ports.sort(key=lambda p: (0 if getattr(p, "vid", None) else 1, p.device))
        port_label_to_dev.clear()
        port_info.clear()
        labels = []
        for p in ports:
            desc = port_desc(p)
            if len(desc) > 30:
                desc = desc[:29] + "…"
            label = f"{p.device} · {desc}"
            labels.append(label)
            port_label_to_dev[label] = p.device
            port_info[p.device] = port_extra(p)
        if ttk:
            port_box["values"] = labels
        want_dev = start_port or selected_port() or str(settings.get("port") or "")
        chosen = next((l for l, d in port_label_to_dev.items() if d == want_dev), None)
        if chosen is None and labels:
            chosen = labels[0]
        if chosen:
            port_var.set(chosen)
        update_port_detail()
        if ports:
            for p in ports:
                tag = "" if getattr(p, "vid", None) else "  (非 USB 口)"
                log(f"[串口] {p.device} · {port_desc(p)} · {port_extra(p)}{tag}")
        else:
            log("[串口] 未扫描到任何串口（检查 USB 转串口线与驱动）")

    # ---------------- 绑定 ----------------
    try:
        port_box.bind("<Enter>", lambda _e: show_tip(port_tip_text()))
        port_box.bind("<Leave>", lambda _e: hide_tip())
        port_box.bind("<<ComboboxSelected>>", lambda _e: hide_tip())
    except Exception:
        pass
    refresh_btn.configure(command=refresh_ports)
    open_btn.configure(command=toggle_port)
    btn_read_saved.configure(command=read_saved_values)
    btn_read_live.configure(command=read_live)
    btn_clear.configure(command=clear_staged)
    btn_save_recipe.configure(command=save_recipe)
    btn_write_bias.configure(command=write_bias)
    btn_range_query.configure(command=lambda: query_range(False))
    btn_range_write.configure(command=lambda: write_range(False))
    btn_range_default.configure(command=lambda: write_range(True))
    clear_log_btn.configure(command=lambda: log_text.delete("1.0", "end"))

    def pump() -> None:
        while True:
            try:
                pending.append(frame_queue.get_nowait())
            except queue.Empty:
                break
        if not busy["on"]:
            while pending:
                fr = pending.pop(0)
                if fr.kind == "f8" and fr.op == OP_SCAN_POINT:
                    continue
                log(f"[RX] {fr.hex()}")
        while True:
            try:
                log(log_queue.get_nowait())
            except queue.Empty:
                break
        root.after(80, pump)

    def on_close() -> None:
        try:
            persist()
        except Exception:
            pass
        try:
            link.close()
        finally:
            root.destroy()

    def apply_settings() -> None:
        saved_port = str(settings.get("port") or "")
        if saved_port:
            match = next((l for l, d in port_label_to_dev.items() if d == saved_port), None)
            port_var.set(match or saved_port)
        try:
            baud_var.set(str(int(settings.get("baud") or 115200)))
        except Exception:
            baud_var.set("115200")
        for ch, vars_ in (("apd", apd_vars), ("ld", ld_vars)):
            last = (settings.get("targets") or {}).get(ch) or []
            recipe = (settings.get("default_targets") or {}).get(ch) or []
            for i, var in enumerate(vars_):
                val = last[i] if i < len(last) and last[i] else (
                    recipe[i] if i < len(recipe) and recipe[i] else None)
                if val:
                    var.set(str(val))
        try:
            range_in_var.set(str(settings.get("range_m") or 1300))
        except Exception:
            range_in_var.set("1300")
        try:
            confirm_var.set(bool(settings.get("confirm_write", True)))
        except Exception:
            confirm_var.set(True)
        try:
            check_limits()             # 预填值也可能超限，启动时先校验一次
        except Exception:
            pass
        if not os.path.exists(settings_path()):
            root.after(200, persist)   # 等串口扫描完再落盘，首次即生成默认文件

    def _window_size() -> str:
        try:
            if root.winfo_width() >= 400 and root.winfo_height() >= 300:
                return f"{root.winfo_width()}x{root.winfo_height()}"
        except Exception:
            pass
        return str(settings.get("window") or "1080x800")

    def collect_settings() -> Dict:
        def grab(vars_):
            out = []
            for var in vars_:
                try:
                    out.append(int(float(var.get().strip())))
                except Exception:
                    out.append(None)
            return out

        try:
            range_m = float(range_in_var.get().strip())
        except Exception:
            range_m = 0
        return {
            "port": selected_port(),
            "baud": int(baud_var.get() or 115200) if str(baud_var.get()).isdigit() else 115200,
            "targets": {"apd": grab(apd_vars), "ld": grab(ld_vars)},
            "range_m": int(range_m) if float(range_m).is_integer() else range_m,
            "confirm_write": bool(confirm_var.get()),
            "default_targets": settings.get("default_targets", DEFAULT_SETTINGS["default_targets"]),
            "window": _window_size(),
            "updated": "",
        }

    def persist() -> None:
        try:
            save_settings(collect_settings())
        except Exception:
            pass

    root.protocol("WM_DELETE_WINDOW", on_close)
    apply_settings()
    set_buttons(False)
    conn_chip.set("未连接", "idle")
    refresh_ports()
    log(f"{APP_TITLE} 已启动")
    log("用法：打开串口 → 自动读状态 → 填目标值 → 写 Flash → 读保存值复核")
    root.after(80, pump)
    if os.environ.get("GL_LAYOUT_DUMP"):
        root.update_idletasks()
        root.update()
        print("FIELDS apd=%s ld=%s range=%s port=%s baud=%s" % (
            [v.get() for v in apd_vars], [v.get() for v in ld_vars],
            range_in_var.get(), port_var.get(), baud_var.get()))
        _dump_layout(root)
        root.destroy()
        return 0
    root.mainloop()
    return 0


def main(argv: List[str]) -> int:
    if "--selftest" in argv:
        return selftest()
    port = None
    if "--port" in argv:
        idx = argv.index("--port")
        if idx + 1 < len(argv):
            port = argv[idx + 1]
    try:
        return run_gui(port)
    except Exception:  # pragma: no cover
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
