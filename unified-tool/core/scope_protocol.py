"""J57AA 枪瞄协议编解码 (BLE 显示协议 V1.5 + 弹道解算模块 V1.0).

帧通用结构:
    FE FF FF FE | LEN | PARAMS... | SUM8 | EF FF FF EF
其中 LEN = len(PARAMS)，SUM8 = sum(PARAMS) & 0xFF。
多字节参数一律低字节在前 (little-endian)。
所有参数以正整数传送，需按各自缩放/偏移还原为实际值。
"""
from __future__ import annotations

import struct
from typing import Optional

HEADER = bytes([0xFE, 0xFF, 0xFF, 0xFE])
FOOTER = bytes([0xEF, 0xFF, 0xFF, 0xEF])


# ---------------------------------------------------------------------------
# 通用帧构造 / 解析
# ---------------------------------------------------------------------------
def build_frame(params: bytes) -> bytes:
    """params = 帧头/帧尾/长度/校验之外的参数区字节。"""
    params = bytes(params)
    checksum = sum(params) & 0xFF
    return HEADER + bytes([len(params)]) + params + bytes([checksum]) + FOOTER


def find_frames(buf: bytes) -> list[dict]:
    """从字节流中提取所有合法帧，返回 [{params, checksum_ok, raw}]。"""
    frames = []
    i = 0
    n = len(buf)
    while i < n:
        # 找帧头
        idx = buf.find(HEADER, i)
        if idx < 0:
            break
        if idx + 5 > n:
            break
        length = buf[idx + 4]
        total = 4 + 1 + length + 1 + 4  # header+len+params+sum+footer
        if idx + total > n:
            break
        if buf[idx + 5 + length + 1: idx + 5 + length + 1 + 4] != FOOTER:
            i = idx + 1
            continue
        params = buf[idx + 5: idx + 5 + length]
        recv_sum = buf[idx + 5 + length]
        calc_sum = sum(params) & 0xFF
        frames.append({
            "params": bytes(params),
            "length": length,
            "checksum_ok": recv_sum == calc_sum,
            "recv_sum": recv_sum,
            "calc_sum": calc_sum,
            "raw": bytes(buf[idx: idx + total]),
        })
        i = idx + total
    return frames


def hexstr(b: bytes) -> str:
    return " ".join(f"{x:02X}" for x in b)


# ---------------------------------------------------------------------------
# V1.5 — 传感器自动获取 (APP -> 瞄具 查询 / 瞄具 -> APP 回复)
# ---------------------------------------------------------------------------
def build_sensor_query() -> bytes:
    """自动获取查询: 参数类型=0x01(获取), 预留=0x00。"""
    return build_frame(bytes([0x01, 0x00]))


def parse_sensor_reply(params: bytes) -> Optional[dict]:
    """解析自动获取回复 (10 字节参数): 海拔/温度/湿度/气压。"""
    if len(params) < 10:
        return None
    altitude_raw = params[0] | (params[1] << 8)
    temp_raw = params[2] | (params[3] << 8)
    humid_raw = params[4] | (params[5] << 8)
    press_raw = params[6] | (params[7] << 8) | (params[8] << 16) | (params[9] << 24)
    data = {
        "altitude_m": altitude_raw / 10.0,        # 实际值 ×10
        "temperature_c": temp_raw - 100,           # 实际值 +100
        "humidity_pct": humid_raw / 10.0,          # 实际值 ×10
        "pressure_pa": press_raw,                  # 实际值
        "raw": {"altitude": altitude_raw, "temp": temp_raw,
                "humidity": humid_raw, "pressure": press_raw},
    }
    return data


# ---------------------------------------------------------------------------
# V1.5 — 测量结果 (瞄具 -> APP)
# ---------------------------------------------------------------------------
def parse_measurement(params: bytes) -> Optional[dict]:
    """解析测量结果 (>=23 字节参数)。"""
    if len(params) < 23:
        return None
    dist = struct.unpack_from("<I", params, 0)[0]
    battery = params[4]
    wind_corr = struct.unpack_from("<I", params, 5)[0]
    pitch_corr = params[9] | (params[10] << 8)
    # [11-12] 风偏咔哒  [13-14] 俯仰咔哒 (预留)
    drop_dist = struct.unpack_from("<I", params, 15)[0]
    vert_drop = struct.unpack_from("<I", params, 19)[0]
    data = {
        "distance_m": dist / 100.0,
        "battery": battery,
        "wind_correction_px": wind_corr - 32767,
        "pitch_correction_px": pitch_corr - 32767,
        "drop_distance_m": drop_dist / 100.0,
        "vertical_drop_m": vert_drop / 100.0,
        "raw_distance_x100": dist,
        "raw_battery": battery,
        "valid": dist not in (0, 0xFFFFFFFF) and dist < 2000000,
    }
    return data


def parse_response_ack(params: bytes) -> Optional[dict]:
    """解析通用 ACK 回复 (1 字节参数): 0x01=已接收/成功, 0x00=失败。"""
    if len(params) < 1:
        return None
    flag = params[0]
    return {
        "result_flag": flag,
        "ok": flag == 0x01,
        "status": "ok" if flag == 0x01 else "fail",
    }


# ---------------------------------------------------------------------------
# V1.0 — 弹道解算模块 (52 字节查询 / 23 字节回复)
# ---------------------------------------------------------------------------
BALLISTIC_MODELS = {"G1": 1, "G2": 2, "GA": 3, "G5": 5, "G6": 6, "G7": 7, "G8": 8, "GL": 9}
# 反向表只服务于协议回读。未知编号不能偷偷映射成 G1，
# 否则设备实际使用的阻力模型会被上位机错误地拿去做本地 C 对照。
BALLISTIC_MODEL_CODES = {value: key for key, value in BALLISTIC_MODELS.items()}


def build_ballistic_query(p: dict) -> bytes:
    """根据射击参数构造 52 字节弹道查询帧。

    p 字段(实际值): bc, angle_deg, velocity_ms, baseline_mm, zero_range_m,
    altitude_m, temp_c, humidity_pct, pressure_pa, head_wind_ms, cross_wind_ms,
    model(G1..), range_m, focal_mm, pixel_um, det_w, det_h, disp_w, disp_h
    """
    def u16(v):
        v = int(round(v)) & 0xFFFF
        return bytes([v & 0xFF, (v >> 8) & 0xFF])

    def u32(v):
        v = int(round(v)) & 0xFFFFFFFF
        return struct.pack("<I", v)

    params = bytearray()
    params += u16(p.get("bc", 0.5) * 1000)                       # [5-6]  弹道系数 ×1000
    params += u16(p.get("angle_deg", 0) + 90)                    # [7-8]  射角 +90
    params += u32(p.get("velocity_ms", 0) * 100)                 # [9-12] 初速 ×100
    params += u16(p.get("baseline_mm", 0))                       # [13-14] 基线高度
    params += u16(p.get("zero_range_m", 0))                      # [15-16] 零点距离
    params += u16(p.get("altitude_m", 0) * 10)                   # [17-18] 海拔 ×10
    params += u16(p.get("temp_c", 0) + 100)                      # [19-20] 气温 +100
    params += u16(p.get("humidity_pct", 0) * 10)                 # [21-22] 湿度 ×10
    params += u32(p.get("pressure_pa", 101325))                  # [23-26] 气压
    params += u16(p.get("head_wind_ms", 0) * 10 + 32767)         # [27-28] 纵风 ×10+32767
    params += u16(p.get("cross_wind_ms", 0) * 10 + 32767)        # [29-30] 横风 ×10+32767
    params += bytes([BALLISTIC_MODELS.get(str(p.get("model", "G1")).upper(), 1)])  # [31] 弹道模式
    params += u32(p.get("range_m", 0) * 100)                     # [32-35] 射程 ×100
    params += u16(p.get("focal_mm", 0))                          # [36-37] 镜头焦距
    params += bytes([int(round(p.get("pixel_um", 0) * 10)) & 0xFF])  # [38] 像素大小 ×10
    params += u16(p.get("det_w", 0))                             # [39-40] 探测器宽
    params += u16(p.get("det_h", 0))                             # [41-42] 探测器高
    params += u16(p.get("disp_w", 0))                            # [43-44] 显示器宽
    params += u16(p.get("disp_h", 0))                            # [45-46] 显示器高
    # 参数区应为 42 字节 ([5-46])，总帧 52 字节
    return build_frame(bytes(params))


def parse_ballistic_query(frame_or_params: bytes) -> Optional[dict]:
    """反解析 52 字节弹道查询，得到设备实际收到的量化参数。

    入参可以是完整帧（52 字节）或其 42 字节参数区。完整帧必须通过
    帧头、帧尾、长度与 SUM8 校验；返回值中的单位与
    :func:`build_ballistic_query` 的输入字段一致。

    这个函数用于把 UI 的浮点原值与线上的实际字节值分开：本地 C 对照
    必须使用本函数返回的值，而不能直接复用 UI 提交时尚未量化的参数。
    """
    if not isinstance(frame_or_params, (bytes, bytearray)):
        return None

    raw = bytes(frame_or_params)
    params = raw
    if raw.startswith(HEADER):
        frames = find_frames(raw)
        frame = next(
            (item for item in frames if item.get("length") == 42 and item.get("checksum_ok")),
            None,
        )
        if frame is None:
            return None
        params = frame["params"]

    if len(params) != 42:
        return None

    def u16(offset: int) -> int:
        return params[offset] | (params[offset + 1] << 8)

    def u32(offset: int) -> int:
        return struct.unpack_from("<I", params, offset)[0]

    model_code = params[26]
    model = BALLISTIC_MODEL_CODES.get(model_code)
    return {
        "bc": u16(0) / 1000.0,
        "angle_deg": float(u16(2) - 90),
        "velocity_ms": u32(4) / 100.0,
        "baseline_mm": float(u16(8)),
        "zero_range_m": float(u16(10)),
        "altitude_m": u16(12) / 10.0,
        "temp_c": float(u16(14) - 100),
        "humidity_pct": u16(16) / 10.0,
        "pressure_pa": float(u32(18)),
        "head_wind_ms": (u16(22) - 32767) / 10.0,
        "cross_wind_ms": (u16(24) - 32767) / 10.0,
        "model": model,
        "model_code": model_code,
        "range_m": u32(27) / 100.0,
        "focal_mm": float(u16(31)),
        "pixel_um": params[33] / 10.0,
        "det_w": u16(34),
        "det_h": u16(36),
        "disp_w": u16(38),
        "disp_h": u16(40),
        "raw": {
            "bc_x1000": u16(0),
            "angle_plus_90": u16(2),
            "velocity_x100": u32(4),
            "altitude_x10": u16(12),
            "humidity_x10": u16(16),
            "head_wind_x10_plus_32767": u16(22),
            "cross_wind_x10_plus_32767": u16(24),
            "range_x100": u32(27),
            "pixel_um_x10": params[33],
        },
    }


def parse_ballistic_reply(params: bytes) -> Optional[dict]:
    """解析弹道解算回复 (>=13 字节参数)。"""
    if len(params) < 13:
        return None
    result_flag = params[0]
    range_m = struct.unpack_from("<I", params, 1)[0]
    h_off = params[5] | (params[6] << 8)
    v_off = params[7] | (params[8] << 8)
    x_px = params[9] | (params[10] << 8)
    y_px = params[11] | (params[12] << 8)
    data = {
        "result_flag": result_flag,  # 0失败 1成功 2参数错误
        "range_m": range_m / 100.0,
        "h_offset_mm": h_off - 32767,
        "v_offset_mm": v_off - 32767,
        "x_offset_px": x_px - 32767,
        "y_offset_px": y_px - 32767,
    }
    return data


# ---------------------------------------------------------------------------
# V1.5 — 测距触发命令 (APP -> 瞄具)
# ---------------------------------------------------------------------------
def build_measure_trigger() -> bytes:
    """构造主动测距触发帧: 参数类型=0x02(触发测距), 预留=0x00。"""
    return build_frame(bytes([0x02, 0x00]))


def build_measure_stop() -> bytes:
    """构造停止测距帧: 参数类型=0x03, 预留=0x00。"""
    return build_frame(bytes([0x03, 0x00]))


# ---------------------------------------------------------------------------
# V1.5 — 设备型号查询 (APP -> 瞄具 / 瞄具 -> APP 回复)
# ---------------------------------------------------------------------------
def build_version_query() -> bytes:
    """构造设备型号/版本查询帧: 参数类型=0x04(查询型号), 预留=0x00。"""
    return build_frame(bytes([0x04, 0x00]))


def parse_version_reply(params: bytes) -> Optional[dict]:
    """解析型号回复: 首字节型号，后续字节为版本字符串。"""
    if len(params) < 1:
        return None
    model = params[0]
    version = params[1:].split(b"\x00", 1)[0].decode("utf-8", "replace")
    data = {
        "model": model,
        "version": version,
    }
    return data


def build_system_status_query() -> bytes:
    """构造主控系统状态查询帧: 参数类型=0x05, 预留=0x00。"""
    return build_frame(bytes([0x05, 0x00]))


def build_attitude_diag_query() -> bytes:
    """构造姿态诊断查询帧: 参数类型=0x06, 预留=0x00。"""
    return build_frame(bytes([0x06, 0x00]))


def build_attitude_cal_query() -> bytes:
    """构造姿态标定状态查询帧: 参数类型=0x07, 预留=0x00。"""
    return build_frame(bytes([0x07, 0x00]))





def build_resource_status_query() -> bytes:
    """构造主控资源状态查询帧: 参数类型=0x09, 预留=0x00。"""
    return build_frame(bytes([0x09, 0x00]))


def build_power_debug_query() -> bytes:
    """构造电源/ADC调试查询帧: 参数类型=0x0C, 预留=0x00。"""
    return build_frame(bytes([0x0C, 0x00]))


def build_resource_setting(backlight_mode: int, brightness: int, shutdown_setting: int, save: bool = False) -> bytes:
    """构造主控资源设置帧: 0x0A + 背光模式 + 亮度 + 自动关机档 + 保存标志。"""
    bm = int(backlight_mode)
    br = int(brightness)
    sd = int(shutdown_setting)
    if not 0 <= bm <= 2:
        raise ValueError("backlight_mode must be 0(off), 1(red), or 2(green)")
    if not 0 <= br <= 99:
        raise ValueError("brightness must be 0..99")
    if not 0 <= sd <= 4:
        raise ValueError("shutdown_setting must be 0(off), 1(5m), 2(10m), 3(15m), 4(30m)")
    return build_frame(bytes([0x0A, bm, br, sd, 0x01 if save else 0x00]))


def build_lcd_test(mode: int) -> bytes:
    """构造显示测试控制帧。

    mode:
      0/1/2 = 组合恢复/全显/清屏
      3/4/5 = OLED 段屏全显/清屏/恢复
      6/7/8 = SSD1357 LCD 全显/清屏/恢复
      9/10/11 = OLED 原始 0xFF / 0xAA / 0x55 图案
      12 = OLED 业务段码 8888
      13 = OLED 业务段码 8888 + 单字节 bit reverse
    """
    m = int(mode)
    if not 0 <= m <= 20:
        raise ValueError("mode must be 0..20")
    return build_frame(bytes([0x0B, m]))


def build_attitude_cal_set(cal_angle_deg: float, coeffs: list[float], fit_enabled: bool) -> bytes:
    """构造姿态标定/拟合写入帧: 0x08 + fit flag + cal_angle + 4个拟合系数。"""
    coeff_list = list(coeffs or [])
    if len(coeff_list) != 4:
        raise ValueError("coeffs must contain exactly 4 floats")
    params = struct.pack(
        "<BBfffff",
        0x08,
        0x01 if fit_enabled else 0x00,
        float(cal_angle_deg),
        float(coeff_list[0]),
        float(coeff_list[1]),
        float(coeff_list[2]),
        float(coeff_list[3]),
    )
    return build_frame(params)


def _decode_s8(value: int) -> int:
    return value - 256 if value >= 128 else value


def parse_system_status_reply(params: bytes) -> Optional[dict]:
    """解析主控系统状态回复 (12 字节参数): 电池 + 倾角/横滚/航向。"""
    if len(params) < 12:
        return None
    battery_mv = params[1] | (params[2] << 8)
    imu_state_raw = params[5]
    pitch_x10 = struct.unpack_from("<h", params, 6)[0]
    roll_x10 = struct.unpack_from("<h", params, 8)[0]
    yaw_x10 = struct.unpack_from("<h", params, 10)[0]
    battery_state_map = {
        0: "empty",
        1: "low",
        2: "mid",
        3: "full",
        4: "hidden",
    }
    angle_source_map = {
        0: "unknown",
        1: "mc3416",
        2: "qmi8658",
        3: "qmi8658+qmc6309",
    }
    data = {
        "status_version": params[0],
        "battery_mv": battery_mv,
        "battery_v": battery_mv / 1000.0,
        "battery_state": params[3],
        "battery_state_text": battery_state_map.get(params[3], f"unknown:{params[3]}"),
        "angle_source": params[4],
        "angle_source_text": angle_source_map.get(params[4], f"unknown:{params[4]}"),
        "imu_state": _decode_s8(imu_state_raw),
        "imu_state_raw": imu_state_raw,
        "pitch_deg": pitch_x10 / 10.0,
        "roll_deg": roll_x10 / 10.0,
        "yaw_deg": yaw_x10 / 10.0,
        "raw": {
            "battery_mv": battery_mv,
            "pitch_x10": pitch_x10,
            "roll_x10": roll_x10,
            "yaw_x10": yaw_x10,
        },
    }
    return data





def parse_resource_status_reply(params: bytes) -> Optional[dict]:
    """解析主控资源状态回复 (21 字节参数)。"""
    if len(params) < 21:
        return None
    shutdown_map = {
        0: {"label": "off", "minutes": 0},
        1: {"label": "5min", "minutes": 5},
        2: {"label": "10min", "minutes": 10},
        3: {"label": "15min", "minutes": 15},
        4: {"label": "30min", "minutes": 30},
    }
    backlight_map = {0: "off", 1: "red", 2: "green"}
    battery_map = {
        0: "empty / 仅外框",
        1: "low / 1格",
        2: "mid / 3格",
        3: "full / 4格",
        4: "hidden / 不显示",
    }
    lcd_state_map = {
        0: "idle",
        1: "refresh",
        2: "refresh-high-priority",
    }
    ranging_action_map = {
        0: "idle",
        1: "menu-display",
        2: "ranging",
    }
    flags = params[13]
    flags_text = []
    if flags & 0x01:
        flags_text.append("distance")
    if flags & 0x02:
        flags_text.append("angle")
    if flags & 0x04:
        flags_text.append("get-distance")
    return {
        "status_version": params[0],
        "backlight_mode": params[1],
        "backlight_text": backlight_map.get(params[1], f"unknown:{params[1]}"),
        "brightness": params[2],
        "shutdown_setting": params[3],
        "shutdown": shutdown_map.get(params[3], {"label": f"unknown:{params[3]}", "minutes": None}),
        "keys_raw": {"range": params[4], "up": params[5], "down": params[6]},
        "keys_events": {
            "range_short": bool(params[7]),
            "range_long": bool(params[8]),
            "up_short": bool(params[9]),
            "up_long": bool(params[10]),
            "down_short": bool(params[11]),
            "down_long": bool(params[12]),
        },
        "display_flags": {
            "distance_enabled": bool(flags & 0x01),
            "angle_enabled": bool(flags & 0x02),
            "get_distance_flag": bool(flags & 0x04),
        },
        "flags_raw": flags,
        "battery_state": params[14],
        "battery_state_text": battery_map.get(params[14], f"unknown:{params[14]}"),
        "lcd_state": params[15],
        "lcd_state_text": lcd_state_map.get(params[15], f"unknown:{params[15]}"),
        "ranging_action": params[16],
        "ranging_action_text": ranging_action_map.get(params[16], f"unknown:{params[16]}"),
        "flags_text": " / ".join(flags_text) if flags_text else "none",
        "power_count_ticks_10ms": struct.unpack_from("<I", params, 17)[0],
    }


def parse_power_debug_reply(params: bytes) -> Optional[dict]:
    """解析电源/ADC调试回复，并兼容可选的 IST3226 MCU 输出遥测。

    基础字段最短为 20 字节，当前旧固件常见长度为 94 字节。新固件可在
    offset 94 之后追加 26 字节 IST3226 v1 扩展。扩展只描述 MCU 侧 GPIO
    输出锁存和软件计数，不能作为屏幕在位、LCD 偏压或玻璃段响应证据。
    """
    if len(params) < 20:
        return None
    adc0_raw = struct.unpack_from("<H", params, 1)[0]
    adc1_raw = struct.unpack_from("<H", params, 3)[0]
    battery_mv = struct.unpack_from("<H", params, 5)[0]
    battery_state_map = {
        0: "empty",
        1: "low",
        2: "mid",
        3: "full",
        4: "hidden",
    }
    lcd_state_map = {
        0: "idle",
        1: "refresh",
        2: "refresh-high-priority",
    }
    debug_mode_map = {
        0: "normal",
        1: "code_DALL",
        2: "code_DOFF",
        3: "raw_0xFF",
        4: "pattern_0xAA",
        5: "pattern_0x55",
        6: "plain_8888",
        7: "distance_8888_bit_reverse",
        8: "distance_8888_decimal",
    }
    data = {
        "params_len": len(params),
        "debug_version": params[0],
        "adc_raw": {"adc0": adc0_raw, "battery": adc1_raw},
        "adc_voltage_mv": {
            "adc0": round(adc0_raw / 4095.0 * 3300.0, 2),
            "battery": battery_mv,
        },
        "battery_mv": battery_mv,
        "battery_v": battery_mv / 1000.0,
        "battery_state": params[7],
        "battery_state_text": battery_state_map.get(params[7], f"unknown:{params[7]}"),
        "lcd_state": params[8],
        "lcd_state_text": lcd_state_map.get(params[8], f"unknown:{params[8]}"),
        "oled_debug_mode": params[9],
        "oled_debug_text": debug_mode_map.get(params[9], f"unknown:{params[9]}"),
        "ranging_action": params[10],
        "shutdown_setting": params[11],
        "backlight_mode": params[12],
        "brightness": params[13],
        "power_count_ticks_10ms": struct.unpack_from("<I", params, 14)[0],
        "flags_raw": params[18],
        "reserved": params[19],
        "ist3226_gpio_feedback_supported": False,
        "ist3226_extension_state": "absent",
    }
    if len(params) >= 36:
        data["lcd_runtime"] = {
            "primary_logic_count": struct.unpack_from("<I", params, 20)[0],
            "oled_display_count": struct.unpack_from("<I", params, 24)[0],
            "ranging_lcd_handler_count": struct.unpack_from("<I", params, 28)[0],
            "last_distance_request": struct.unpack_from("<H", params, 32)[0],
            "primary_display_value": struct.unpack_from("<H", params, 34)[0],
        }
    if len(params) >= 44:
        data.setdefault("lcd_runtime", {}).update(
            {
                "run_mode": params[36],
                "lcd_update_count": struct.unpack_from("<I", params, 37)[0],
                "lcd_update_distance_value": struct.unpack_from("<H", params, 41)[0],
                "lcd_update_distance_enable": params[43],
            }
        )
    if len(params) >= 74:
        data.setdefault("lcd_runtime", {}).update(
            {
                "last_display_buf_hex": " ".join(f"{b:02X}" for b in params[44:74]),
                "last_display_len": params[74] if len(params) > 74 else None,
            }
        )
    if len(params) >= 94:
        data.setdefault("lcd_runtime", {}).update(
            {
                "lcd_driver_debug_mode": params[75],
                "lcd_driver_nonzero_count": struct.unpack_from("<H", params, 76)[0],
                "lcd_driver_buf_head_hex": " ".join(f"{b:02X}" for b in params[78:94]),
            }
        )

    # 旧版 power-debug 正好在 offset 94 结束，属于“未提供扩展”而非截断。
    # 只有已经出现扩展字节但不足 26 字节时，才报告 truncated。
    if 94 < len(params) < 120:
        data["ist3226_extension_state"] = "truncated"
        data["ist3226_extension_raw_hex"] = " ".join(
            f"{b:02X}" for b in params[94:]
        )
        data["ist3226_extension_received_bytes"] = len(params) - 94
        data["ist3226_extension_expected_bytes"] = 26
    elif len(params) >= 120:
        extension = params[94:120]
        extension_version = extension[0]
        data["ist3226_extension_version"] = extension_version
        data["ist3226_extension_raw_hex"] = " ".join(
            f"{b:02X}" for b in extension
        )
        if extension_version != 1:
            # 未知版本只保留原始字节，禁止猜测未来字段的含义。
            data["ist3226_extension_state"] = "unsupported_version"
        else:
            valid_flags = extension[1]
            latch_raw = extension[2]
            latch_valid = bool(valid_flags & 0x01)
            counters_valid = bool(valid_flags & 0x02)
            frame_stats_valid = bool(valid_flags & 0x04)
            crc8_valid = bool(valid_flags & 0x08)
            gpio_input_valid = bool(valid_flags & 0x10)
            gpio_mode_valid = bool(valid_flags & 0x20)
            gpio_input_raw = extension[3]
            gpio_mode_raw = extension[25]
            data["ist3226_extension_state"] = "supported"
            data["ist3226_gpio_feedback_supported"] = latch_valid
            data["ist3226_driver"] = {
                "version": extension_version,
                "valid_flags": valid_flags,
                "validity": {
                    "gpio_latch_valid": latch_valid,
                    "counters_valid": counters_valid,
                    "last_frame_stats_valid": frame_stats_valid,
                    "crc8_valid": crc8_valid,
                    "gpio_input_level_valid": gpio_input_valid,
                    "gpio_output_mode_valid": gpio_mode_valid,
                },
                "mcu_gpio_output_latch": {
                    "raw": latch_raw,
                    "dispoff_pa15": bool(latch_raw & 0x01),
                    "fr_pc5": bool(latch_raw & 0x02),
                    "lp_pc4": bool(latch_raw & 0x04),
                    "eio_pa7": bool(latch_raw & 0x08),
                },
                # 新字段必须由 valid_flags 显式授权；旧 v1 固件的保留字节
                # 即使非零也不得猜测为真实 GPIO 状态。
                "mcu_gpio_input_level": ({
                    "raw": gpio_input_raw,
                    "dispoff_pa15": bool(gpio_input_raw & 0x01),
                    "fr_pc5": bool(gpio_input_raw & 0x02),
                    "lp_pc4": bool(gpio_input_raw & 0x04),
                    "eio_pa7": bool(gpio_input_raw & 0x08),
                } if gpio_input_valid else None),
                "fr_toggle_count": struct.unpack_from("<I", extension, 4)[0],
                "lp_falling_edge_count": struct.unpack_from("<I", extension, 8)[0],
                "data_bit_count": struct.unpack_from("<I", extension, 12)[0],
                "frame_count": struct.unpack_from("<I", extension, 16)[0],
                "last_frame_ones": struct.unpack_from("<H", extension, 20)[0],
                "last_frame_zeros": struct.unpack_from("<H", extension, 22)[0],
                "last_frame_crc8": extension[24],
                "mcu_gpio_output_mode": ({
                    "raw": gpio_mode_raw,
                    "dispoff_pa15": bool(gpio_mode_raw & 0x01),
                    "fr_pc5": bool(gpio_mode_raw & 0x02),
                    "lp_pc4": bool(gpio_mode_raw & 0x04),
                    "eio_pa7": bool(gpio_mode_raw & 0x08),
                } if gpio_mode_valid else None),
            }
    return data


def parse_attitude_diag_reply(params: bytes) -> Optional[dict]:
    """解析姿态诊断回复 (18/32 字节参数): MC3416/QMI8658/QMC6309 状态并列输出。"""
    if len(params) < 18:
        return None
    qmi_state_raw = params[3]
    flags = params[1]
    angle_source_map = {
        0: "unknown",
        1: "mc3416",
        2: "qmi8658",
        3: "qmi8658+qmc6309",
    }
    data = {
        "diag_version": params[0],
        "flags": flags,
        "flags_detail": {
            "qmi_ready": bool(flags & 0x01),
            "qmi_warming": bool(flags & 0x02),
            "qmi_error": bool(flags & 0x04),
            "qmc_valid": bool(flags & 0x08),
            "fit_enabled": bool(flags & 0x10),
            "active_qmi": bool(flags & 0x20),
            "active_mc3416": bool(flags & 0x40),
            "mc3416_sample_valid": bool(flags & 0x80),
        },
        "angle_source": params[2],
        "angle_source_text": angle_source_map.get(params[2], f"unknown:{params[2]}"),
        "qmi_state": _decode_s8(qmi_state_raw),
        "qmi_state_raw": qmi_state_raw,
        "mc_pitch_deg": struct.unpack_from("<h", params, 4)[0] / 10.0,
        "qmi_pitch_deg": struct.unpack_from("<h", params, 6)[0] / 10.0,
        "qmi_roll_deg": struct.unpack_from("<h", params, 8)[0] / 10.0,
        "qmi_yaw_deg": struct.unpack_from("<h", params, 10)[0] / 10.0,
        "qmi_corrected_pitch_deg": struct.unpack_from("<h", params, 12)[0] / 10.0,
        "qmc_heading_deg": struct.unpack_from("<h", params, 14)[0] / 10.0,
        "ahrs_state": params[16],
        "qmc_valid_raw": params[17],
    }
    if len(params) >= 32:
        data["mc_raw"] = {
            "x": struct.unpack_from("<h", params, 18)[0],
            "y": struct.unpack_from("<h", params, 20)[0],
            "z": struct.unpack_from("<h", params, 22)[0],
        }
        data["mc_roll_deg"] = struct.unpack_from("<h", params, 24)[0] / 10.0
        data["mc_g"] = {
            "x": struct.unpack_from("<h", params, 26)[0] / 1000.0,
            "y": struct.unpack_from("<h", params, 28)[0] / 1000.0,
            "z": struct.unpack_from("<h", params, 30)[0] / 1000.0,
        }
        data["mc3416"] = {
            "raw": data["mc_raw"],
            "g": data["mc_g"],
            "pitch_deg": data["mc_pitch_deg"],
            "roll_deg": data["mc_roll_deg"],
            "sample_valid": data["flags_detail"]["mc3416_sample_valid"],
        }
    if len(params) >= 70:
        data["qmi_acc_raw"] = {
            "x": struct.unpack_from("<h", params, 32)[0],
            "y": struct.unpack_from("<h", params, 34)[0],
            "z": struct.unpack_from("<h", params, 36)[0],
        }
        data["qmi_acc_g"] = {
            "x": struct.unpack_from("<h", params, 38)[0] / 1000.0,
            "y": struct.unpack_from("<h", params, 40)[0] / 1000.0,
            "z": struct.unpack_from("<h", params, 42)[0] / 1000.0,
        }
        data["qmi_acc_norm"] = {
            "x": struct.unpack_from("<h", params, 44)[0] / 1000.0,
            "y": struct.unpack_from("<h", params, 46)[0] / 1000.0,
            "z": struct.unpack_from("<h", params, 48)[0] / 1000.0,
        }
        data["qmi_acc_pitch_deg"] = struct.unpack_from("<h", params, 50)[0] / 10.0
        data["qmi_acc_roll_deg"] = struct.unpack_from("<h", params, 52)[0] / 10.0
        data["qmi_acc_sample_valid"] = bool(params[54])
        data["qmc_raw"] = {
            "x": struct.unpack_from("<h", params, 56)[0],
            "y": struct.unpack_from("<h", params, 58)[0],
            "z": struct.unpack_from("<h", params, 60)[0],
        }
        data["qmc_norm"] = {
            "x": struct.unpack_from("<h", params, 62)[0] / 1000.0,
            "y": struct.unpack_from("<h", params, 64)[0] / 1000.0,
            "z": struct.unpack_from("<h", params, 66)[0] / 1000.0,
        }
        data["qmc_heading_xy_deg"] = struct.unpack_from("<h", params, 68)[0] / 10.0
        data["qmi8658"] = {
            "fusion": {
                "pitch_deg": data["qmi_pitch_deg"],
                "roll_deg": data["qmi_roll_deg"],
                "yaw_deg": data["qmi_yaw_deg"],
                "corrected_pitch_deg": data["qmi_corrected_pitch_deg"],
            },
            "acc": {
                "raw": data["qmi_acc_raw"],
                "g": data["qmi_acc_g"],
                "norm": data["qmi_acc_norm"],
                "pitch_deg": data["qmi_acc_pitch_deg"],
                "roll_deg": data["qmi_acc_roll_deg"],
                "sample_valid": data["qmi_acc_sample_valid"],
            },
            "state": data["qmi_state"],
        }
        data["qmc6309"] = {
            "raw": data["qmc_raw"],
            "norm": data["qmc_norm"],
            "heading_existing_deg": data["qmc_heading_deg"],
            "heading_xy_deg": data["qmc_heading_xy_deg"],
            "sample_valid": bool(data["qmc_valid_raw"]),
        }
    return data

def parse_attitude_cal_reply(params: bytes) -> Optional[dict]:
    """解析姿态标定状态回复 (24 字节参数)。"""
    if len(params) < 24:
        return None
    data = {
        "diag_version": params[0],
        "valid_flag": params[1],
        "fit_enabled": bool(params[2]),
        "fit_flag_raw": params[2],
        "qmi_state": _decode_s8(params[3]),
        "qmi_state_raw": params[3],
        "cal_angle_deg": struct.unpack_from("<f", params, 4)[0],
        "coeffs": [
            struct.unpack_from("<f", params, 8)[0],
            struct.unpack_from("<f", params, 12)[0],
            struct.unpack_from("<f", params, 16)[0],
            struct.unpack_from("<f", params, 20)[0],
        ],
    }
    return data


# ---------------------------------------------------------------------------
# 帧识别工具 - 用于链路诊断
# ---------------------------------------------------------------------------
def identify_frame_type(raw_frame: bytes) -> dict:
    """识别帧类型和长度，用于诊断为什么帧没被处理。"""
    if len(raw_frame) < 12:
        return {"type": "TOO_SHORT", "length": len(raw_frame)}
    if raw_frame[:4] != HEADER:
        return {"type": "BAD_HEADER", "length": len(raw_frame), "header": raw_frame[:4].hex()}
    if raw_frame[-4:] != FOOTER:
        return {"type": "BAD_FOOTER", "length": len(raw_frame), "footer": raw_frame[-4:].hex()}
    param_len = raw_frame[4]
    expected_total = 4 + 1 + param_len + 1 + 4
    info = {
        "length": len(raw_frame),
        "param_length": param_len,
        "expected_total": expected_total,
        "checksum_ok": (sum(raw_frame[5:5+param_len]) & 0xFF) == raw_frame[5+param_len],
    }
    if param_len == 2:
        cmd = raw_frame[5]
        cmd_map = {
            0x01: "SENSOR_QUERY",
            0x02: "MEASURE_TRIGGER",
            0x03: "MEASURE_STOP",
            0x04: "VERSION_QUERY",
            0x05: "SYSTEM_STATUS_QUERY",
            0x06: "ATTITUDE_DIAG_QUERY",
            0x07: "ATTITUDE_CAL_QUERY",
            0x09: "RESOURCE_STATUS_QUERY",
        }
        info["type"] = cmd_map.get(cmd, f"APP_CMD_{cmd:02X}")
    elif param_len == 5:
        info["type"] = "RESOURCE_SETTING"
    elif param_len == 22:
        info["type"] = "ATTITUDE_CAL_SET"
    elif param_len == 1:
        info["type"] = "RESPONSE_ACK"
    elif param_len == 10:
        info["type"] = "SENSOR_REPLY"
    elif param_len == 12:
        info["type"] = "SYSTEM_STATUS_REPLY"
    elif param_len == 18:
        info["type"] = "ATTITUDE_DIAG_REPLY"
    elif param_len == 32:
        info["type"] = "ATTITUDE_DIAG_REPLY_V2"
    elif param_len == 24:
        info["type"] = "ATTITUDE_CAL_REPLY"
    elif param_len == 21:
        info["type"] = "RESOURCE_STATUS_REPLY"
    elif param_len == 23:
        info["type"] = "MEASUREMENT_RESULT"
    elif param_len == 42:
        info["type"] = "BALLISTIC_QUERY(52B_TOTAL)"
    elif param_len == 13:
        info["type"] = "BALLISTIC_REPLY"
    elif param_len == 20:
        info["type"] = "CUSTOM_CONFIG(30B)"
    elif param_len == 15:
        info["type"] = "APP_SETTING(25B)"
    elif param_len == 27:
        info["type"] = "FIREARM_CONFIG(37B)"
    else:
        info["type"] = f"UNKNOWN_PARAM_LEN_{param_len}"
    return info
