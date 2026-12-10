from __future__ import annotations

import struct

from core.scope_protocol import parse_power_debug_reply


def _base_power_debug(length: int = 94) -> bytearray:
    params = bytearray(length)
    params[0] = 1
    struct.pack_into("<H", params, 1, 100)
    struct.pack_into("<H", params, 3, 200)
    struct.pack_into("<H", params, 5, 3700)
    params[7] = 3
    if length >= 36:
        struct.pack_into("<I", params, 24, 123)
    if length >= 75:
        params[74] = 30
    return params


def test_power_debug_old_94_bytes_remains_compatible():
    """旧固件恰好 94 字节时应正常解析，不能误报扩展截断。"""
    result = parse_power_debug_reply(bytes(_base_power_debug()))

    assert result is not None
    assert result["params_len"] == 94
    assert result["lcd_runtime"]["oled_display_count"] == 123
    assert result["ist3226_gpio_feedback_supported"] is False
    assert result["ist3226_extension_state"] == "absent"
    assert "ist3226_driver" not in result


def test_power_debug_partial_ist3226_extension_is_not_partially_trusted():
    """出现扩展前缀但不足 26 字节时，只保留原始值并标记截断。"""
    params = _base_power_debug(100)
    params[94:100] = bytes([1, 0x0F, 0x0D, 0, 0x34, 0x12])

    result = parse_power_debug_reply(bytes(params))

    assert result is not None
    assert result["ist3226_gpio_feedback_supported"] is False
    assert result["ist3226_extension_state"] == "truncated"
    assert result["ist3226_extension_received_bytes"] == 6
    assert result["ist3226_extension_expected_bytes"] == 26
    assert "ist3226_driver" not in result


def test_power_debug_parses_ist3226_v1_extension_by_frozen_offsets():
    params = _base_power_debug(120)
    params[94] = 1
    params[95] = 0x3F
    params[96] = 0x0D
    params[97] = 0x09
    struct.pack_into("<I", params, 98, 11)
    struct.pack_into("<I", params, 102, 22)
    struct.pack_into("<I", params, 106, 720)
    struct.pack_into("<I", params, 110, 3)
    struct.pack_into("<H", params, 114, 120)
    struct.pack_into("<H", params, 116, 120)
    params[118] = 0xA5
    params[119] = 0x0F

    result = parse_power_debug_reply(bytes(params))
    driver = result["ist3226_driver"]

    assert result["ist3226_extension_state"] == "supported"
    assert result["ist3226_gpio_feedback_supported"] is True
    assert driver["validity"] == {
        "gpio_latch_valid": True,
        "counters_valid": True,
        "last_frame_stats_valid": True,
        "crc8_valid": True,
        "gpio_input_level_valid": True,
        "gpio_output_mode_valid": True,
    }
    assert driver["mcu_gpio_output_latch"] == {
        "raw": 0x0D,
        "dispoff_pa15": True,
        "fr_pc5": False,
        "lp_pc4": True,
        "eio_pa7": True,
    }
    assert driver["fr_toggle_count"] == 11
    assert driver["lp_falling_edge_count"] == 22
    assert driver["data_bit_count"] == 720
    assert driver["frame_count"] == 3
    assert driver["last_frame_ones"] == 120
    assert driver["last_frame_zeros"] == 120
    assert driver["last_frame_crc8"] == 0xA5
    assert driver["mcu_gpio_input_level"] == {
        "raw": 0x09,
        "dispoff_pa15": True,
        "fr_pc5": False,
        "lp_pc4": False,
        "eio_pa7": True,
    }
    assert driver["mcu_gpio_output_mode"] == {
        "raw": 0x0F,
        "dispoff_pa15": True,
        "fr_pc5": True,
        "lp_pc4": True,
        "eio_pa7": True,
    }


def test_power_debug_old_v1_reserved_bytes_are_not_guessed_as_gpio():
    """旧 v1 未置 bit4/bit5 时，保留字节非零也必须保持 unknown。"""
    params = _base_power_debug(120)
    params[94] = 1
    params[95] = 0x0F
    params[96] = 0x0D
    params[97] = 0x0F
    params[119] = 0x0F

    driver = parse_power_debug_reply(bytes(params))["ist3226_driver"]

    assert driver["validity"]["gpio_input_level_valid"] is False
    assert driver["validity"]["gpio_output_mode_valid"] is False
    assert driver["mcu_gpio_input_level"] is None
    assert driver["mcu_gpio_output_mode"] is None


def test_power_debug_unknown_extension_version_keeps_raw_without_guessing():
    params = _base_power_debug(120)
    params[94] = 2
    params[95:120] = bytes(range(1, 26))

    result = parse_power_debug_reply(bytes(params))

    assert result["ist3226_extension_version"] == 2
    assert result["ist3226_extension_state"] == "unsupported_version"
    assert result["ist3226_gpio_feedback_supported"] is False
    assert len(result["ist3226_extension_raw_hex"].split()) == 26
    assert "ist3226_driver" not in result
