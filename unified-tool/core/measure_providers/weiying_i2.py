from __future__ import annotations

import base64
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from core.utils.logger import logger


@dataclass
class WeiyingI2WaveConfig:
    handshake_hex: str = "AA EE AF 00 00 00 00 00 BB FF"
    poll_hex: str = ""
    disconnect_hex: str = ""
    timeout_ms: int = 1500
    handshake_timeout_ms: int = 500
    send_handshake: bool = True
    require_handshake_ack: bool = True
    stage: int = 0
    max_d_len: int = 2048
    # 现场联调口径: 协议距离字段当前需在既有基础上再放大 10 倍,
    # 即上位机按 raw * 10000 转成 mm.
    # docs/I2_PROTOCOL.md 早期写的"mm"已经过时, 实测固件源 (Measuring_MS1003.c
    # `results.Uncal_dist = res_buff / RES_Tref * 375`) 输出量级即 dm.
    distance_scale_mm: float = 100.0


@dataclass
class WeiyingI2CompactConfig:
    cmd_hex: str = "AA BB 02 00 00 00 00 00 BB AA"
    timeout_ms: int = 5000
    max_d_len: int = 2048
    # 精简长帧中的 dist / thr 同样按 raw * 10000 => mm.
    distance_scale_mm: float = 100.0


@dataclass
class WeiyingI2FastRangeConfig:
    cmd_hex: str = "55 AA 88 FF FF FF FF 84"
    timeout_ms: int = 2000
    max_d_len: int = 64
    # Firmware Serial_distance_Protocol55 sends Cal_dist raw units matching
    # the compact AA BB 22 distance field: raw * 100 mm.
    distance_scale_mm: float = 100.0


_MEASURE_LOCK = threading.Lock()
_I2_RING_MAX = 65536
_I2_TRACE_PREVIEW = 64


def _ring_append(ring: bytearray, data: bytes) -> None:
    if not data:
        return
    ring.extend(data)
    overflow = len(ring) - _I2_RING_MAX
    if overflow > 0:
        del ring[:overflow]


def _parse_hex_bytes(value: Any) -> bytes:
    if value is None:
        return b""
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    text = str(value).replace(" ", "").replace(",", "").replace("0x", "").replace("0X", "")
    if not text:
        return b""
    return bytes.fromhex(text)


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "y", "on", "enable", "enabled"):
        return True
    if text in ("0", "false", "no", "n", "off", "disable", "disabled"):
        return False
    return default


def _u16be(data: bytes, offset: int) -> int:
    return (data[offset] << 8) | data[offset + 1]


def _strip_wave_meta_words(wave, freq_raw: int = 0, add_num_wave: int = 0):
    if (
        isinstance(wave, list)
        and len(wave) > 2
        and int(freq_raw or 0) > 0
        and int(add_num_wave or 0) > 0
        and wave[0] == int(freq_raw)
        and wave[1] == int(add_num_wave)
    ):
        return wave[2:]
    return wave


def _wave_u16be_bytes(wave) -> bytes:
    if not wave:
        return b""
    return b"".join(int(max(0, min(65535, v))).to_bytes(2, "big") for v in wave)


def _hex_preview(data: bytes, limit: int = _I2_TRACE_PREVIEW) -> str:
    if not data:
        return ""
    shown = bytes(data[:limit]).hex(" ").upper()
    if len(data) > limit:
        shown += " ..."
    return shown


def _trace_compact_probe(buf: bytes, max_d_len: int, source: str) -> None:
    idx = bytes(buf).find(b"\xAA\xBB")
    if idx < 0:
        return
    view = bytes(buf[idx:])
    if len(view) < 3:
        logger.warning("[i2_trace] %s found_AABB but too short len=%d hex=%s", source, len(view), _hex_preview(view))
        return
    payload_or_type = view[2]
    msg = {
        "source": source,
        "len": len(view),
        "byte2": payload_or_type,
        "hex": _hex_preview(view),
    }
    if len(view) >= 38:
        try:
            d_len = _u16be(view, 36)
        except Exception:
            d_len = -1
        msg["d_len"] = d_len
        msg["expected_len"] = (40 + 2 * d_len) if d_len >= 0 else None
        msg["d_len_ok"] = (0 < d_len <= max_d_len)
    logger.debug("[i2_trace] compact_probe %s", msg)


def _build_poll(stage: int) -> bytes:
    return bytes((0xAA, 0xEE, 0xCC, stage & 0xFF, 0x00, 0x00, 0x00, 0x00, 0xBB, 0xFF))


def _find_ack(buf: bytearray, cmd: int) -> Optional[int]:
    pattern = bytes((0xAA, 0xEE, cmd & 0xFF))
    start = 0
    while True:
        idx = bytes(buf).find(pattern, start)
        if idx < 0:
            return None
        end = idx + 10
        if len(buf) < end:
            return None
        if buf[end - 2] == 0xBB and buf[end - 1] == 0xFF:
            return end
        start = idx + 1


def _extract_wave_frame(buf: bytearray, max_d_len: int) -> Optional[bytes]:
    while True:
        idx = bytes(buf).find(b"\xAA\xEE")
        if idx < 0:
            if len(buf) > 1:
                del buf[:-1]
            return None
        if idx > 0:
            del buf[:idx]
        if len(buf) < 14:
            return None
        d_len = _u16be(buf, 12)
        if d_len <= 0 or d_len > max_d_len:
            del buf[0]
            continue
        total_len = 16 + 2 * d_len
        if len(buf) < total_len:
            return None
        if buf[total_len - 2] != 0xBB or buf[total_len - 1] != 0xFF:
            del buf[0]
            continue
        frame = bytes(buf[:total_len])
        del buf[:total_len]
        return frame


def _parse_force_telemetry_frame(frame: bytes) -> Optional[Dict[str, Any]]:
    if len(frame) != 15 or frame[:5] != b"\xAA\xFE\xF8\x08\x09" or frame[13:] != b"\xBB\xFF":
        return None
    checksum = 0
    for value in frame[2:12]:
        checksum ^= value
    if checksum != frame[12]:
        return None
    slot_ch = frame[5]
    return {
        "stage_index": (slot_ch >> 4) & 0x0F,
        "channel": slot_ch & 0x0F,
        "value1": _u16be(frame, 7),
        "value2": _u16be(frame, 9),
    }


def _extract_i2_frame_with_telemetry(buf: bytearray, max_d_len: int, telemetry: Dict[str, Any]) -> Optional[bytes]:
    while True:
        idx = bytes(buf).find(b"\xAA\xFE\xF8\x08\x09")
        if idx < 0:
            break
        if idx > 0:
            del buf[:idx]
        if len(buf) < 15:
            return None
        frame = bytes(buf[:15])
        parsed = _parse_force_telemetry_frame(frame)
        if parsed is None:
            del buf[0]
            continue
        telemetry[parsed["channel"]] = parsed
        del buf[:15]
    return _extract_i2_frame(buf, max_d_len)


def _extract_i2_frame(buf: bytearray, max_d_len: int = 2048) -> Optional[bytes]:
    data = bytes(buf)
    compact_idx = data.find(b"\xAA\xBB")
    wave_idx = data.find(b"\xAA\xEE")

    if wave_idx >= 0 and (compact_idx < 0 or wave_idx < compact_idx):
        return _extract_wave_frame(buf, max_d_len)
    if compact_idx >= 0:
        return _extract_compact_frame(buf, max_d_len)
    if len(buf) > 1:
        del buf[:-1]
    return None


def _extract_compact_frame(buf: bytearray, max_d_len: int = 2048) -> Optional[bytes]:
    while True:
        idx = bytes(buf).find(b"\xAA\xBB")
        if idx < 0:
            if len(buf) > 1:
                del buf[:-1]
            return None
        if idx > 0:
            del buf[:idx]
        # 兼容五种版本:
        # 1) 老版 12B: AA BB 06 dist width stage 00 BB AA
        # 2) 纯 telemetry 版 38B: AA BB 1E ver ... BB AA
        # 3) telemetry + LD 版 40B: AA BB 20 ver ... ld_vol BB AA
        # 4) telemetry + wave 版: AA BB 22 ver ... d_len wave[] BB AA
        # 5) telemetry + LD + wave 版: AA BB 24 ver ... ld_vol d_len wave[] BB AA
        if len(buf) >= 12 and buf[2] == 0x06 and buf[10] == 0xBB and buf[11] == 0xAA:
            frame = bytes(buf[:12])
            del buf[:12]
            logger.debug("[i2_trace] compact_frame type=0x06 len=%d hex=%s", len(frame), _hex_preview(frame))
            return frame
        if len(buf) >= 38 and buf[2] == 0x1E and buf[36] == 0xBB and buf[37] == 0xAA:
            frame = bytes(buf[:38])
            del buf[:38]
            logger.debug("[i2_trace] compact_frame type=0x1E len=%d hex=%s", len(frame), _hex_preview(frame))
            return frame
        if len(buf) >= 40 and buf[2] == 0x20 and buf[38] == 0xBB and buf[39] == 0xAA:
            frame = bytes(buf[:40])
            del buf[:40]
            logger.debug(
                "[i2_trace] compact_frame type=0x20 len=%d ld=%d hex=%s",
                len(frame),
                _u16be(frame, 36),
                _hex_preview(frame),
            )
            return frame
        if len(buf) >= 40 and buf[2] in (0x22, 0x24, 0x26, 0x2A):
            frame_type = buf[2]
            if frame_type == 0x22:
                d_len_offset = 36
                wave_offset = 38
            elif frame_type == 0x24:
                d_len_offset = 38
                wave_offset = 40
            elif frame_type == 0x26:
                d_len_offset = 40
                wave_offset = 42
            else:
                d_len_offset = 44
                wave_offset = 46
            min_total_len = wave_offset + 2
            if len(buf) < min_total_len:
                return None
            d_len = _u16be(buf, d_len_offset)
            if d_len > max_d_len:
                logger.warning(
                    "[i2_trace] compact_bad_dlen len=%d payload_len=0x%02X d_len=%d max=%d hex=%s",
                    len(buf),
                    buf[2],
                    d_len,
                    max_d_len,
                    _hex_preview(bytes(buf)),
                )
                del buf[0]
                continue
            total_len = min_total_len + 2 * d_len
            if len(buf) < total_len:
                logger.debug(
                    "[i2_trace] compact_partial len=%d need=%d d_len=%d payload_len=0x%02X hex=%s",
                    len(buf),
                    total_len,
                    d_len,
                    buf[2],
                    _hex_preview(bytes(buf)),
                )
                return None
            if buf[total_len - 2] == 0xBB and buf[total_len - 1] == 0xAA:
                frame = bytes(buf[:total_len])
                del buf[:total_len]
                logger.debug(
                    "[i2_trace] compact_frame type=0x%02X len=%d d_len=%d stop=%d segs=%d peak=%d noise=%d",
                    frame[2],
                    len(frame),
                    d_len,
                    frame[14],
                    frame[15],
                    _u16be(frame, 22),
                    _u16be(frame, 26),
                )
                return frame
            logger.warning(
                "[i2_trace] compact_bad_tail len=%d need=%d tail=%s hex=%s",
                len(buf),
                total_len,
                bytes(buf[max(0, total_len - 4):min(len(buf), total_len)]).hex(" ").upper(),
                _hex_preview(bytes(buf)),
            )
        _trace_compact_probe(bytes(buf), max_d_len, "extract_return_none")
        return None


def _extract_fast_range_frame(buf: bytearray, max_d_len: int = 64) -> Optional[bytes]:
    while True:
        idx = bytes(buf).find(b"\x55\xAA")
        if idx < 0:
            if len(buf) > 1:
                del buf[:-1]
            return None
        if idx > 0:
            del buf[:idx]
        if len(buf) < 8:
            return None
        candidate = bytes(buf[:8])
        if candidate[2] != 0x88:
            del buf[0]
            continue
        checksum = sum(candidate[:7]) & 0xFF
        # Response is 55 AA 88 status FF dist_hi dist_lo checksum. The request
        # itself has status=FF, so requiring 0/1 avoids accepting a local echo.
        valid_status = candidate[3] in (0x00, 0x01)
        valid_mid = candidate[4] == 0xFF
        valid_checksum = candidate[7] == checksum
        valid_hit = candidate[3] == 0x01 and _u16be(candidate, 5) not in (0x0000, 0xFFFF)
        valid_miss = candidate[3] == 0x00 and _u16be(candidate, 5) == 0xFFFF
        if valid_status and valid_mid and valid_checksum and (valid_hit or valid_miss):
            del buf[:8]
            return candidate
        del buf[0]


def _median_int(values):
    if not values:
        return 0
    ordered = sorted(values)
    return int(ordered[len(ordered) // 2])


_TRIGGER_SKIP = 2          # wave[0..n-1] 视为 trigger / 同步标记, 不参与派生指标
_PEAK_WIN_HALF = 5         # 围绕固件 front 位置, 取 ±N 个采样点找真实峰
_ADC_FULL_SCALE = 4096     # 12-bit ADC, 用作 quality 分母


def _drain_serial_input(serial_manager: Any) -> None:
    """尽量清掉测距前的残留输入，避免把上一枪尾巴当成本次帧。"""
    ser = getattr(serial_manager, "ser", None)
    if ser is None:
        ser = getattr(serial_manager, "_ser", None)
    if ser is None:
        return
    try:
        if hasattr(ser, "reset_input_buffer"):
            ser.reset_input_buffer()
        elif hasattr(ser, "flushInput"):
            ser.flushInput()
    except Exception:
        pass


def _derive_wave_metrics(
    wave,
    front_x10: int,
    *,
    allow_global_peak_fallback: bool = True,
) -> Dict[str, Any]:
    raw_peak_value = max(wave) if wave else 0
    raw_peak_index = wave.index(raw_peak_value) if wave else -1
    fw_peak_idx = -1
    if front_x10 > 0:
        fw_peak_idx = int(round(front_x10 / 10.0))
    # wave[0] 常带 trigger 同步标记; 只有 front 基本落在起始点时才整体跳过 trigger 区重找。
    if 0 <= fw_peak_idx <= 1 and len(wave) > _TRIGGER_SKIP:
        body = wave[_TRIGGER_SKIP:]
        if body:
            mv = max(body)
            fw_peak_idx = body.index(mv) + _TRIGGER_SKIP

    if fw_peak_idx >= 0 and wave:
        lo = max(_TRIGGER_SKIP, fw_peak_idx - _PEAK_WIN_HALF)
        hi = min(len(wave), max(lo + 1, fw_peak_idx + _PEAK_WIN_HALF + 1))
        window = wave[lo:hi]
        amplitude = max(window) if window else 0
        peak_index = lo + window.index(amplitude) if window else fw_peak_idx
    else:
        amplitude = raw_peak_value
        peak_index = raw_peak_index

    # 某些 AA BB 22 帧里 front_x10 不是最终主峰位置，若窗口峰显著低于 trigger 区外全局峰，退回全局峰。
    if (
        allow_global_peak_fallback
        and raw_peak_index >= _TRIGGER_SKIP
        and raw_peak_value > 0
        and amplitude < raw_peak_value * 0.75
    ):
        amplitude = raw_peak_value
        peak_index = raw_peak_index

    if wave:
        tail_start = max(_TRIGGER_SKIP, peak_index + 30)
        tail = wave[tail_start:] if tail_start < len(wave) else wave[_TRIGGER_SKIP:]
        if not tail:
            tail = wave[_TRIGGER_SKIP:] or wave
        low_count = max(1, len(tail) // 5)
        baseline = _median_int(sorted(tail)[:low_count])
    else:
        baseline = 0

    signal = max(0, amplitude - baseline)
    quality_x1000 = max(0, min(1000, int(signal * 1000 / _ADC_FULL_SCALE))) if wave else 0
    return {
        "raw_peak_value": raw_peak_value,
        "raw_peak_index": raw_peak_index,
        "amplitude": amplitude,
        "peak_index": peak_index,
        "baseline": baseline,
        "quality_x1000": quality_x1000,
        "quality": quality_x1000 / 1000.0,
    }


def _parse_wave_frame(frame: bytes, distance_scale_mm: float = 100.0) -> Dict[str, Any]:
    d_len = _u16be(frame, 12)
    wave_bytes = frame[14:14 + 2 * d_len]
    wave = [_u16be(wave_bytes, i * 2) for i in range(d_len)]

    # ---- raw / firmware 字段 ----
    dist_raw = _u16be(frame, 2)
    uncal_raw = _u16be(frame, 10)
    pulse_width = _u16be(frame, 4)
    stage = _u16be(frame, 6)
    front_x10 = _u16be(frame, 8)

    metrics = _derive_wave_metrics(wave, front_x10, allow_global_peak_fallback=False)

    scale = float(distance_scale_mm) if distance_scale_mm else 1.0
    dist_mm = float(dist_raw) * scale
    uncal_mm = float(uncal_raw) * scale
    hit = bool(0 < dist_raw < 0xFFFF)
    status = "hit" if hit else "miss"
    dist_out_mm = dist_mm if hit else 0.0
    uncal_out_mm = uncal_mm if hit else 0.0
    return {
        "success": True,
        "hit": hit,
        "status": status,
        "distance_mm": dist_out_mm,
        "cal_dist_mm": dist_out_mm,
        "cal_dist_raw": dist_raw,
        "uncal_distance_mm": uncal_out_mm,
        "uncal_dist_mm": uncal_out_mm,
        "uncal_dist_raw": uncal_raw,
        "distance_scale_mm": scale,
        "pulse_width": pulse_width,
        "stage": stage,
        "stage_index": (stage - 1) if 1 <= stage <= 3 else None,
        "stage_label": f"S{stage - 1}" if 1 <= stage <= 3 else None,
        "front_x10": front_x10,
        "wave_count": d_len,
        "wave_format": "u16be_b64",
        "wave_b64": base64.b64encode(wave_bytes).decode("ascii"),
        "amplitude": metrics["amplitude"],            # 真实回波幅值 (峰窗内 max)
        "peak_index": metrics["peak_index"],          # 真实峰位 (基于 firmware front)
        "raw_amplitude": metrics["raw_peak_value"],   # 含 trigger 的全图最大值, 仅供调试
        "raw_peak_index": metrics["raw_peak_index"],
        "baseline": metrics["baseline"],
        "range_mm": abs(uncal_out_mm - dist_out_mm) if hit else 0.0,
        "quality_x1000": metrics["quality_x1000"],
        "quality": metrics["quality"],
        "stop_reason": 0 if hit else "miss",
        "raw_hex": frame.hex(" ").upper(),
    }


def _s16be(data: bytes, offset: int) -> int:
    value = _u16be(data, offset)
    return value - 0x10000 if value & 0x8000 else value


def _parse_compact_frame(frame: bytes, distance_scale_mm: float = 100.0) -> Dict[str, Any]:
    scale = float(distance_scale_mm) if distance_scale_mm else 1.0
    raw_hex = frame.hex(" ").upper()

    # 老版精简帧: AA BB 06 DIST_H DIST_L WIDTH_H WIDTH_L STAGE_H STAGE_L 00 BB AA
    if len(frame) == 12:
        dist_raw = _u16be(frame, 3)
        width = _u16be(frame, 5)
        stage = _u16be(frame, 7)
        dist_mm = float(dist_raw) * scale
        hit = bool(0 < dist_raw < 0xFFFF)
        status = "hit" if hit else "miss"
        dist_out_mm = dist_mm if hit else 0.0
        return {
            "success": True,
            "hit": hit,
            "status": status,
            "distance_mm": dist_out_mm,
            "cal_dist_mm": dist_out_mm,
            "cal_dist_raw": dist_raw,
            "uncal_distance_mm": dist_out_mm,
            "uncal_dist_mm": dist_out_mm,
            "uncal_dist_raw": dist_raw,
            "distance_scale_mm": scale,
            "pulse_width": width,
            "stage": stage,
            "front_x10": 0,
            "front_dist_raw": None,
            "front_distance_mm": None,
            "peak_x10": None,
            "peak_dist_raw": None,
            "peak_distance_mm": None,
            "wave_count": 0,
            "wave_format": None,
            "wave_b64": None,
            "amplitude": 0,
            "peak_index": -1,
            "baseline": 0,
            "range_mm": 0.0,
            "quality_x1000": 0,
            "quality": 0.0,
            "dbg_ver": 0,
            "stop_reason": 0 if hit else "miss",
            "actual_seg_count": 0,
            "drift": 0,
            "anchor_pos": 0,
            "peak_pos": 0,
            "peak_val": 0,
            "signal_norm100": 0,
            "peak_height_norm100": 0,
            "noise_max": 0,
            "freq_raw": 0,
            "add_num_wave": 0,
            "apd_vol": 0,
            "ld_vol": None,
            "ld_voltage": None,
            "mcu_temp_x10": 0,
            "raw_hex": raw_hex,
        }

    dbg_ver = frame[3]
    dist_raw = _u16be(frame, 4)
    width = _u16be(frame, 6)
    stage = _u16be(frame, 8)
    front_x10 = _u16be(frame, 10)
    thr_raw = _u16be(frame, 12)
    stop_reason = frame[14]
    actual_seg_count = frame[15]
    drift = _u16be(frame, 18)
    anchor_pos = _u16be(frame, 20)
    peak_pos = _u16be(frame, 22)
    peak_val = _u16be(frame, 24)
    signal_norm100 = peak_val if dbg_ver >= 2 else None
    noise_max = _u16be(frame, 26)
    freq_raw = _u16be(frame, 28)
    add_num_wave = _u16be(frame, 30)
    apd_vol = _u16be(frame, 32)
    mcu_temp_x10 = _s16be(frame, 34)
    frame_type = frame[2]
    has_ld = frame_type in (0x20, 0x24, 0x26, 0x2A) and len(frame) >= 40
    ld_vol = _u16be(frame, 36) if has_ld else None
    front_dist_raw = None
    peak_x10 = None
    peak_dist_raw = None
    if frame_type == 0x26 and len(frame) >= 42:
        front_dist_raw = _u16be(frame, 38)
    elif frame_type == 0x2A and len(frame) >= 46:
        front_dist_raw = _u16be(frame, 38)
        peak_x10 = _u16be(frame, 40)
        peak_dist_raw = _u16be(frame, 42)
    d_len = 0
    wave_bytes = b""
    wave = []
    raw_amplitude = 0
    raw_peak_index = -1

    dist_mm = float(dist_raw) * scale
    thr_mm = float(thr_raw) * scale
    hit = bool(0 < dist_raw < 0xFFFF)
    status = "hit" if hit else "miss"
    dist_out_mm = dist_mm if hit else 0.0
    thr_out_mm = thr_mm if hit else 0.0
    peak_index = peak_pos if peak_pos > 0 else (-1 if front_x10 <= 0 else int(round(front_x10 / 10.0)))
    if frame_type in (0x22, 0x24, 0x26, 0x2A):
        if frame_type == 0x22:
            d_len_offset = 36
            wave_offset = 38
            min_len = 40
        elif frame_type == 0x24:
            d_len_offset = 38
            wave_offset = 40
            min_len = 42
        elif frame_type == 0x26:
            d_len_offset = 40
            wave_offset = 42
            min_len = 44
        else:
            d_len_offset = 44
            wave_offset = 46
            min_len = 48
    else:
        d_len_offset = None
        wave_offset = None
        min_len = 0
    if d_len_offset is not None and len(frame) >= min_len:
        d_len = _u16be(frame, d_len_offset)
        if d_len > 0:
            wave_bytes = frame[wave_offset:wave_offset + 2 * d_len]
            wave = [_u16be(wave_bytes, i * 2) for i in range(d_len)]
            stripped_wave = _strip_wave_meta_words(wave, freq_raw, add_num_wave)
            if len(stripped_wave) != len(wave):
                wave = stripped_wave
                d_len = len(wave)
                wave_bytes = _wave_u16be_bytes(wave)

    if wave:
        metrics = _derive_wave_metrics(wave, front_x10)
        raw_amplitude = metrics["raw_peak_value"]
        raw_peak_index = metrics["raw_peak_index"]
        if peak_pos > 0 and peak_val > 0:
            amplitude = signal_norm100 if signal_norm100 is not None else peak_val
            peak_index = peak_pos
            baseline = noise_max if noise_max > 0 else metrics["baseline"]
            signal = signal_norm100 if signal_norm100 is not None else max(0, amplitude - baseline)
            quality_x1000 = max(0, min(1000, int(signal * 1000 / _ADC_FULL_SCALE)))
            quality = quality_x1000 / 1000.0
        else:
            amplitude = metrics["amplitude"]
            peak_index = metrics["peak_index"]
            baseline = metrics["baseline"]
            signal = signal_norm100 if (signal_norm100 is not None and signal_norm100 > 0) else max(0, amplitude - baseline)
            quality_x1000 = metrics["quality_x1000"]
            quality = metrics["quality"]
            if peak_pos <= 0:
                peak_pos = peak_index
            if peak_val <= 0:
                peak_val = amplitude
            if noise_max <= 0:
                noise_max = baseline
    else:
        signal = signal_norm100 if signal_norm100 is not None else max(0, peak_val - noise_max)
        amplitude = peak_val
        baseline = noise_max
        quality_x1000 = max(0, min(1000, int(signal * 1000 / _ADC_FULL_SCALE)))
        quality = quality_x1000 / 1000.0
    protocol_ok = bool(d_len > 0 or dist_raw > 0 or peak_val > 0 or noise_max > 0 or raw_hex)
    error = None if protocol_ok else "波形采集为空或未命中"
    signal_norm_out = signal_norm100 if (signal_norm100 is not None and signal_norm100 > 0) else signal

    return {
        "success": protocol_ok,
        "hit": hit,
        "status": status,
        "distance_mm": dist_out_mm,
        "cal_dist_mm": dist_out_mm,
        "cal_dist_raw": dist_raw,
        "uncal_distance_mm": thr_out_mm,
        "uncal_dist_mm": thr_out_mm,
        "uncal_dist_raw": thr_raw,
        "distance_scale_mm": scale,
        "pulse_width": width,
        "stage": stage,
        "front_x10": front_x10,
        "front_dist_raw": front_dist_raw,
        "front_distance_mm": float(front_dist_raw) * scale if front_dist_raw is not None else None,
        "peak_x10": peak_x10,
        "peak_dist_raw": peak_dist_raw,
        "peak_distance_mm": float(peak_dist_raw) * scale if peak_dist_raw is not None else None,
        "thr_mm": thr_out_mm,
        "thr_raw": thr_raw,
        "wave_count": d_len,
        "wave_format": "u16be_b64" if d_len > 0 else None,
        "wave_b64": base64.b64encode(wave_bytes).decode("ascii") if d_len > 0 else None,
        "amplitude": amplitude,
        "peak_index": peak_index,
        "raw_amplitude": raw_amplitude,
        "raw_peak_index": raw_peak_index,
        "baseline": baseline,
        "range_mm": None,
        "quality_x1000": quality_x1000,
        "quality": quality,
        "dbg_ver": dbg_ver,
        "stop_reason": stop_reason,
        "actual_seg_count": actual_seg_count,
        "drift": drift,
        "anchor_pos": anchor_pos,
        "peak_pos": peak_pos,
        "peak_val": peak_val,
        "signal_norm100": signal_norm_out,
        "peak_height_norm100": signal_norm_out,
        "signal_margin": signal,
        "noise_max": noise_max,
        "freq_raw": freq_raw,
        "add_num_wave": add_num_wave,
        "apd_vol": apd_vol,
        "ld_vol": ld_vol,
        "ld_voltage": ld_vol,
        "mcu_temp_x10": mcu_temp_x10,
        "raw_hex": raw_hex,
        "error": error,
    }


def _parse_i2_frame(frame: bytes, distance_scale_mm: float = 100.0) -> Dict[str, Any]:
    if len(frame) >= 3 and frame[0] == 0xAA and frame[1] == 0xEE:
        return _parse_wave_frame(frame, distance_scale_mm)
    return _parse_compact_frame(frame, distance_scale_mm)


def _parse_fast_range_frame(frame: bytes, distance_scale_mm: float = 100.0) -> Dict[str, Any]:
    scale = float(distance_scale_mm) if distance_scale_mm else 100.0
    status_byte = frame[3] if len(frame) > 3 else 0
    raw_dist = _u16be(frame, 5) if len(frame) >= 7 else 0
    checksum = sum(frame[:7]) & 0xFF if len(frame) >= 8 else None
    checksum_ok = bool(len(frame) >= 8 and frame[7] == checksum)
    hit = status_byte == 0x01 and 0 < raw_dist != 0xFFFF
    miss = status_byte == 0x00 and raw_dist == 0xFFFF
    distance_mm = float(raw_dist) * scale if hit else None
    status = "hit" if hit else ("miss" if miss else "invalid")
    return {
        "success": bool(checksum_ok and (hit or miss)),
        "hit": hit,
        "distance_mm": distance_mm,
        "cal_dist_mm": distance_mm,
        "cal_dist_raw": raw_dist,
        "uncal_distance_mm": distance_mm,
        "uncal_dist_mm": distance_mm,
        "uncal_dist_raw": raw_dist,
        "distance_scale_mm": scale,
        "distance_unit_mm": scale,
        "raw_distance_unit": "raw*100mm",
        "status": status,
        "status_byte": status_byte,
        "response_cmd": frame[2] if len(frame) > 2 else None,
        "checksum_ok": checksum_ok,
        "stop_reason": 0 if hit else "miss",
        "error": None if (checksum_ok and (hit or miss)) else "快速测距回包格式异常",
        "firmware_measure_ms": None,
        "wave_count": 0,
        "wave_format": None,
        "wave_b64": None,
        "raw_hex": frame.hex(" ").upper(),
    }


def _wait_frame_via_write_and_wait(serial_manager: Any, tx: bytes, timeout_s: float, max_d_len: int):
    fn = getattr(serial_manager, "write_and_wait", None)
    if not callable(fn):
        return None, None

    def _parse(data: bytes):
        buf = bytearray(data or b"")
        return _extract_i2_frame(buf, max_d_len)

    response = fn(tx, timeout=timeout_s, parse_func=_parse)
    if not response:
        return None, b""
    if isinstance(response, (bytes, bytearray)):
        raw = bytes(response)
    else:
        raw = bytes(response or b"")
    frame_buf = bytearray(raw)
    frame = _extract_i2_frame(frame_buf, max_d_len)
    if frame is not None:
        return frame, raw
    if raw:
        _trace_compact_probe(raw, max_d_len, "write_and_wait_no_frame")
    return None, raw


def _clear_serial_rx_buffer(serial_manager: Any) -> None:
    buf = getattr(serial_manager, "_rx_buffer", None)
    try:
        if isinstance(buf, bytearray):
            buf.clear()
        elif hasattr(buf, "clear"):
            buf.clear()
    except Exception:
        pass


def _wait_frame_via_rx_ring(serial_manager: Any, tx: bytes, timeout_s: float, max_d_len: int):
    buf = getattr(serial_manager, "_rx_buffer", None)
    if buf is None or not hasattr(buf, "__len__"):
        return None, None
    _clear_serial_rx_buffer(serial_manager)
    try:
        baseline_count = int(getattr(serial_manager, "_rx_count", 0) or 0)
    except Exception:
        baseline_count = 0
    ring = bytearray()
    if not serial_manager.write(tx):
        return None, b""

    deadline = time.monotonic() + timeout_s
    raw = b""
    while time.monotonic() < deadline:
        try:
            current_count = int(getattr(serial_manager, "_rx_count", baseline_count) or baseline_count)
            snapshot = bytes(buf)
        except Exception:
            current_count = baseline_count
            snapshot = b""

        delta = max(0, current_count - baseline_count)
        baseline_count = current_count
        if delta > 0 and snapshot:
            _ring_append(ring, snapshot[-min(delta, len(snapshot)):])
        elif snapshot and not ring:
            _ring_append(ring, snapshot)

        raw = bytes(ring)
        if ring:
            frame_buf = bytearray(ring)
            frame = _extract_i2_frame(frame_buf, max_d_len)
            if frame is not None:
                return frame, raw
        time.sleep(0.005)
    if raw:
        _trace_compact_probe(raw, max_d_len, "rx_ring_timeout")
    return None, raw


def _wait_frame_via_stream(
    serial_manager: Any,
    tx: bytes,
    *,
    timeout_s: float,
    max_d_len: int,
    extractor,
    handshake_tx: bytes = b"",
    handshake_cmd: Optional[int] = None,
    handshake_timeout_s: float = 0.0,
    require_handshake_ack: bool = False,
):
    """Wait for an i2 frame from the raw serial stream.

    The i2 firmware can interleave ASCII trace lines such as ``[SYNC]`` with
    binary frames. This listener keeps scanning the byte stream and lets the
    extractor discard leading noise until a complete frame is available.
    """
    buf = bytearray()
    frame_done = threading.Event()
    ack_done = threading.Event()
    state: Dict[str, Any] = {"frame": None, "error": ""}
    armed = False

    def _on_data(data):
        nonlocal armed
        if not armed:
            return
        try:
            if isinstance(data, str):
                chunk = data.encode("latin1", errors="ignore")
            else:
                chunk = bytes(data or b"")
            if not chunk:
                return
            _ring_append(buf, chunk)
            if handshake_cmd is not None:
                ack_end = _find_ack(buf, handshake_cmd)
                if ack_end is not None:
                    del buf[:ack_end]
                    ack_done.set()
            frame = extractor(buf, max_d_len)
            if frame is not None:
                state["frame"] = frame
                frame_done.set()
        except Exception as exc:
            state["error"] = str(exc)
            frame_done.set()

    try:
        serial_manager.on_data(_on_data)
        _drain_serial_input(serial_manager)
        time.sleep(0.03)
        buf.clear()
        armed = True

        if handshake_tx:
            if not serial_manager.write(handshake_tx):
                return None, b"", "握手发送失败"
            ack_timeout = max(0.05, float(handshake_timeout_s or 0.0))
            if not ack_done.wait(timeout=ack_timeout) and require_handshake_ack:
                return None, bytes(buf), "数据采集握手超时"
            buf.clear()

        if not serial_manager.write(tx):
            return None, bytes(buf), "测距命令发送失败"

        frame_done.wait(timeout=max(0.05, float(timeout_s or 0.0)))
        return state.get("frame"), bytes(buf), state.get("error") or ""
    finally:
        try:
            serial_manager.off_data(_on_data)
        except Exception:
            pass


def _measure_via_stream(
    serial_manager: Any,
    tx: bytes,
    *,
    timeout_ms: int,
    max_d_len: int,
    extractor,
    parser,
    measure_type: str,
    empty_request_error: str,
    timeout_error: str,
    handshake_tx: bytes = b"",
    handshake_cmd: Optional[int] = None,
    handshake_timeout_ms: int = 0,
    require_handshake_ack: bool = False,
) -> Dict[str, Any]:
    if not getattr(serial_manager, "is_connected", lambda: False)():
        return {"success": False, "distance_mm": 0.0, "time_ms": 0, "raw_hex": "", "error": "串口未连接", "measure_type": measure_type}
    start = time.monotonic()
    try:
        if not tx:
            return {"success": False, "distance_mm": 0.0, "time_ms": 0, "raw_hex": "", "error": empty_request_error, "measure_type": measure_type}
        timeout_s = max(0.05, int(timeout_ms or 0) / 1000.0)
        frame, raw, stream_error = _wait_frame_via_stream(
            serial_manager,
            tx,
            timeout_s=timeout_s,
            max_d_len=int(max_d_len or 2048),
            extractor=extractor,
            handshake_tx=handshake_tx,
            handshake_cmd=handshake_cmd,
            handshake_timeout_s=max(0.05, int(handshake_timeout_ms or 0) / 1000.0) if handshake_tx else 0.0,
            require_handshake_ack=require_handshake_ack,
        )
        time_ms = int((time.monotonic() - start) * 1000)
        if frame is not None:
            parsed = parser(frame)
            parsed_success = bool(parsed.get("success", True))
            parsed_error = parsed.get("error")
            parsed.update({"success": parsed_success, "time_ms": time_ms, "error": parsed_error, "measure_type": measure_type})
            return parsed
        raw = bytes(raw or b"")
        return {
            "success": False,
            "distance_mm": 0.0,
            "time_ms": time_ms,
            "raw_hex": raw[-256:].hex(" ").upper(),
            "error": stream_error or timeout_error,
            "measure_type": measure_type,
            "protocol_trace": _hex_preview(raw),
        }
    except Exception as exc:
        return {
            "success": False,
            "distance_mm": 0.0,
            "time_ms": int((time.monotonic() - start) * 1000),
            "raw_hex": "",
            "error": str(exc),
            "measure_type": measure_type,
        }


def weiying_i2_wave_measure_once(serial_manager, cfg: Optional[WeiyingI2WaveConfig] = None) -> Dict[str, Any]:
    cfg = cfg or WeiyingI2WaveConfig()

    with _MEASURE_LOCK:
        poll = _parse_hex_bytes(cfg.poll_hex) if cfg.poll_hex else _build_poll(int(cfg.stage or 0))
        telemetry = {}

        def _parse_force_result(frame):
            parsed = _parse_i2_frame(frame, float(cfg.distance_scale_mm or 100.0))
            apd = telemetry.get(0)
            ld = telemetry.get(1)
            temp = telemetry.get(2)
            parsed["stage_index"] = (parsed.get("stage", 0) - 1) if 1 <= int(parsed.get("stage", 0)) <= 3 else None
            parsed["stage_label"] = f"S{parsed['stage_index']}" if parsed["stage_index"] is not None else None
            parsed["applied_apd_pwm"] = apd["value1"] if apd else None
            parsed["apd_vol"] = apd["value2"] if apd else parsed.get("apd_vol")
            parsed["applied_ld_pwm"] = ld["value1"] if ld else None
            parsed["ld_vol"] = ld["value2"] if ld else parsed.get("ld_vol")
            parsed["ld_voltage"] = parsed["ld_vol"]
            parsed["mcu_temp_x10"] = _s16be(bytes((temp["value1"] >> 8, temp["value1"] & 0xFF)), 0) if temp else None
            parsed["telemetry_complete"] = bool(apd and ld and temp)
            return parsed

        return _measure_via_stream(
            serial_manager,
            poll,
            timeout_ms=int(cfg.timeout_ms or 1500),
            max_d_len=int(cfg.max_d_len or 2048),
            extractor=lambda buf, max_len: _extract_i2_frame_with_telemetry(buf, max_len, telemetry),
            parser=_parse_force_result,
            measure_type="weiying_i2_wave",
            empty_request_error="poll_hex 未配置",
            timeout_error=f"超时({cfg.timeout_ms}ms)未收到完整AA BB/AA EE i2帧",
            handshake_tx=_parse_hex_bytes(cfg.handshake_hex) if _as_bool(cfg.send_handshake, True) else b"",
            handshake_cmd=0xAF if _as_bool(cfg.send_handshake, True) else None,
            handshake_timeout_ms=int(cfg.handshake_timeout_ms or 500),
            require_handshake_ack=_as_bool(cfg.require_handshake_ack, True),
        )


def weiying_i2_compact_measure_once(serial_manager, cfg: Optional[WeiyingI2CompactConfig] = None) -> Dict[str, Any]:
    cfg = cfg or WeiyingI2CompactConfig()

    with _MEASURE_LOCK:
        return _measure_via_stream(
            serial_manager,
            _parse_hex_bytes(cfg.cmd_hex),
            timeout_ms=int(cfg.timeout_ms or 800),
            max_d_len=int(cfg.max_d_len or 2048),
            extractor=_extract_compact_frame,
            parser=lambda frame: _parse_compact_frame(frame, float(cfg.distance_scale_mm or 100.0)),
            measure_type="weiying_i2_compact",
            empty_request_error="cmd_hex 未配置",
            timeout_error=f"超时({cfg.timeout_ms}ms)未收到完整AA BB精简帧",
        )


def weiying_i2_fast_range_measure_once(serial_manager, cfg: Optional[WeiyingI2FastRangeConfig] = None) -> Dict[str, Any]:
    cfg = cfg or WeiyingI2FastRangeConfig()
    with _MEASURE_LOCK:
        return _measure_via_stream(
            serial_manager,
            _parse_hex_bytes(cfg.cmd_hex),
            timeout_ms=int(cfg.timeout_ms or 2000),
            max_d_len=int(cfg.max_d_len or 64),
            extractor=_extract_fast_range_frame,
            parser=lambda frame: _parse_fast_range_frame(frame, float(cfg.distance_scale_mm or 1.0)),
            measure_type="weiying_i2_fast_range",
            empty_request_error="cmd_hex 未配置",
            timeout_error=f"超时({cfg.timeout_ms}ms)未收到55 AA 88快速测距帧",
        )


# ---------------------------------------------------------------------------
# 流式连续测距 (i2 0x89 / 停止 0x8E)
# 固件命令:
#   START: 55 AA 89 FF FF FF FF 85
#   STOP:  55 AA 8E FF FF FF FF 8A
# 启动后 MCU 会按自己的节奏 (~10-30Hz) 持续推 55 AA 88 status FF dh dl chk 帧,
# 上位机不再发命令、只解析. 停止时发 0x8E, MCU 回 1 帧 0x8E 确认后不再推.
# ---------------------------------------------------------------------------

CONTINUOUS_MEASURE_START_HEX = "55 AA 89 FF FF FF FF 85"
CONTINUOUS_MEASURE_STOP_HEX  = "55 AA 8E FF FF FF FF 8A"


class WeiyingI2ContinuousMeasure:
    """0x89 流式连续测距控制器.

    用法:
        ctrl = WeiyingI2ContinuousMeasure(serial_manager,
                                          on_frame=lambda parsed: ...,
                                          distance_scale_mm=100.0)
        ctrl.start()
        ...
        ctrl.stop()
        stats = ctrl.get_stats()  # ok / fail / hz / last_dist 等
    """

    def __init__(self, serial_manager: Any, on_frame=None,
                 distance_scale_mm: float = 100.0,
                 max_buffer: int = 4096):
        self._sm = serial_manager
        self._on_frame = on_frame
        self._scale = float(distance_scale_mm or 100.0)
        self._buf = bytearray()
        self._max_buf = int(max_buffer)
        self._lock = threading.Lock()
        self._running = False
        self._stats = {
            "started_at": 0.0,
            "frame_count": 0,
            "ok_count": 0,
            "miss_count": 0,
            "last_distance_mm": 0.0,
            "last_status": None,
            "last_ts": 0.0,
            "rtt_ms_p50": 0,
        }
        self._frame_intervals = []   # 用于估算 Hz / RTT
        self._last_frame_ts = 0.0
        self._listener_attached = False

    def _on_data(self, *args) -> None:
        # 兼容两种 serial_manager 回调签名:
        #   旧: cb(data: bytes)
        #   新: cb(payload: dict, data: bytes)
        if len(args) == 1:
            data = args[0]
        elif len(args) >= 2:
            data = args[1]
        else:
            data = None
        if isinstance(data, dict):
            # serial_manager 直接把 payload dict 当 data 传 (有的实现)
            data = data.get("data") or data.get("raw") or b""
        if not data:
            return
        if not isinstance(data, (bytes, bytearray)):
            try:
                data = bytes(data)
            except Exception:
                return
        # 累计原始字节数 (诊断用)
        try:
            self._stats["rx_bytes"] = int(self._stats.get("rx_bytes") or 0) + len(data)
            # 头部 32 字节预览 (hex), 让 UI 能看
            if not self._stats.get("rx_first_hex"):
                self._stats["rx_first_hex"] = bytes(data[:32]).hex(" ").upper()
        except Exception:
            pass
        with self._lock:
            self._buf.extend(data)
            if len(self._buf) > self._max_buf:
                # 防止极端情况内存膨胀: 丢掉头部, 保留尾部 max_buf/2
                del self._buf[: len(self._buf) - self._max_buf // 2]
            # 抽帧
            while True:
                frame = _extract_fast_range_frame(self._buf, max_d_len=64)
                if frame is None:
                    break
                self._dispatch_frame(frame)

    def _dispatch_frame(self, frame: bytes) -> None:
        try:
            parsed = _parse_fast_range_frame(frame, self._scale)
        except Exception as exc:
            logger.warning(f"[i2-cont] parse error: {exc}")
            return
        now = time.monotonic()
        # 更新统计
        s = self._stats
        s["frame_count"] += 1
        if parsed.get("success"):
            s["ok_count"] += 1
        else:
            s["miss_count"] += 1
        dist = parsed.get("distance_mm")
        if dist is not None:
            s["last_distance_mm"] = float(dist)
        s["last_status"] = parsed.get("status")
        s["last_ts"] = now
        if self._last_frame_ts > 0:
            interval_ms = int((now - self._last_frame_ts) * 1000)
            self._frame_intervals.append(interval_ms)
            if len(self._frame_intervals) > 50:
                self._frame_intervals.pop(0)
            ordered = sorted(self._frame_intervals)
            s["rtt_ms_p50"] = ordered[len(ordered) // 2]
        self._last_frame_ts = now
        # 回调外面处理 (UI 渲染 / DB 入库 / 实时图表)
        if self._on_frame is not None:
            try:
                self._on_frame(parsed)
            except Exception as exc:
                logger.warning(f"[i2-cont] on_frame callback error: {exc}")

    def start(self) -> Dict[str, Any]:
        if self._running:
            return {"success": False, "error": "already running"}
        if not getattr(self._sm, "is_connected", lambda: False)():
            return {"success": False, "error": "串口未连接"}
        # 注册接收回调
        self._sm.on_data(self._on_data)
        self._listener_attached = True
        # 清掉旧残留, 防止上一次的尾巴掺进来
        try:
            _drain_serial_input(self._sm)
        except Exception:
            pass
        self._buf.clear()
        # 发 0x89 启动连续测距
        tx = _parse_hex_bytes(CONTINUOUS_MEASURE_START_HEX)
        if not self._sm.write(tx):
            try:
                self._sm.off_data(self._on_data)
            except Exception:
                pass
            self._listener_attached = False
            return {"success": False, "error": "0x89 命令发送失败"}
        self._running = True
        self._stats["started_at"] = time.monotonic()
        self._stats["frame_count"] = 0
        self._stats["ok_count"] = 0
        self._stats["miss_count"] = 0
        self._stats["rx_bytes"] = 0
        self._stats["rx_first_hex"] = ""
        self._stats["tx_start_hex"] = tx.hex(" ").upper()
        self._frame_intervals.clear()
        self._last_frame_ts = 0.0
        return {"success": True, "tx_hex": tx.hex(" ").upper()}

    def stop(self) -> Dict[str, Any]:
        if not self._running:
            return {"success": True, "stats": self.get_stats()}
        # 先发停止命令, 让 MCU 别再推
        tx = _parse_hex_bytes(CONTINUOUS_MEASURE_STOP_HEX)
        try:
            self._sm.write(tx)
        except Exception:
            pass
        # 留 80ms 让最后几帧到达
        time.sleep(0.08)
        # 摘掉监听
        if self._listener_attached:
            try:
                self._sm.off_data(self._on_data)
            except Exception:
                pass
            self._listener_attached = False
        self._running = False
        return {"success": True, "tx_hex": tx.hex(" ").upper(), "stats": self.get_stats()}

    def is_running(self) -> bool:
        return self._running

    def get_stats(self) -> Dict[str, Any]:
        s = dict(self._stats)
        elapsed = time.monotonic() - s["started_at"] if s["started_at"] > 0 else 0
        if elapsed > 0:
            s["hz"] = round(s["frame_count"] / elapsed, 2)
        else:
            s["hz"] = 0
        s["elapsed_s"] = round(elapsed, 2)
        s["running"] = self._running
        return s
