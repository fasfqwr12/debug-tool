from __future__ import annotations

import web_api.debug_api as debug_api
from web_api.debug_api import DebugApiMixin


def _power_snapshot(count: int, fill: int, mode: int = 0, frame_len: int = 30,
                    driver: dict | None = None) -> dict:
    frame = bytes([fill] * 30)
    return {
        "success": True,
        "power_debug": {
            "oled_debug_mode": mode,
            "oled_debug_text": "normal" if mode == 0 else f"mode:{mode}",
            "lcd_runtime": {
                "oled_display_count": count,
                "last_display_len": frame_len,
                "last_display_buf_hex": " ".join(f"{item:02X}" for item in frame),
            },
            "ist3226_extension_state": "supported" if driver is not None else "absent",
            "ist3226_gpio_feedback_supported": driver is not None,
            "ist3226_driver": driver,
        },
        "tx": "TX",
        "rx": "RX",
    }


def _install_successful_sequence(monkeypatch):
    reads = iter(
        (
            _power_snapshot(100, 0x00, 0),
            _power_snapshot(101, 0xFF, 3),
            _power_snapshot(102, 0x55, 5),
            _power_snapshot(103, 0x00, 0),
        )
    )
    modes = []

    def fake_read(_self, _timeout):
        return next(reads)

    def fake_test(_self, mode, _timeout):
        modes.append(mode)
        return {
            "success": True,
            "resource_status": {"lcd_state": 1, "lcd_state_text": "refresh"},
            "tx": f"TX-{mode}",
            "rx": f"RX-{mode}",
        }

    monkeypatch.setattr(debug_api, "scope_read_power_debug", fake_read)
    monkeypatch.setattr(debug_api, "scope_lcd_test", fake_test)
    return modes


def _ble_api():
    api = object.__new__(DebugApiMixin)
    api._connection_type = "ble"
    return api


def test_lcd_driver_diagnostic_closes_ff_55_and_restores(monkeypatch):
    """正常序列必须逐帧验证 FF/55，并在 finally 中恢复 mode 0。"""
    modes = _install_successful_sequence(monkeypatch)
    api = _ble_api()

    result = api.scope_read_lcd_driver_diagnostic(0.3)
    diag = result["diagnostic"]

    assert result["success"] is True
    assert modes == [9, 11, 0]
    assert diag["controller_link_ok"] is True
    assert diag["ff_frame_ok"] is True
    assert diag["pattern_55_frame_ok"] is True
    assert diag["refresh_counter_ok"] is True
    assert diag["driver_software_ok"] is True
    assert diag["restored_to_normal"] is True
    assert diag["count_delta"] == 2


def test_lcd_driver_diagnostic_never_claims_physical_presence(monkeypatch):
    """软件链完全通过也不能把无回读的实体屏标记为正常或在线。"""
    _install_successful_sequence(monkeypatch)
    api = _ble_api()

    diag = api.scope_read_lcd_driver_diagnostic()["diagnostic"]

    assert diag["driver_software_ok"] is True
    assert diag["chip_id_supported"] is False
    assert diag["chip_id"] is None
    assert diag["presence_feedback_supported"] is False
    assert diag["physical_presence"] == "unknown"
    assert diag["physical_display_ok"] is None
    assert diag["shift_chain_readback_supported"] is False
    assert diag["lcd_voltage_feedback_supported"] is False


def test_lcd_driver_diagnostic_reports_frame_mismatch_without_transport_error(monkeypatch):
    """命令/回读成功但图案错误时，API 完成而软件驱动判定必须失败。"""
    reads = iter(
        (
            _power_snapshot(10, 0x00, 0),
            _power_snapshot(11, 0x00, 3),
            _power_snapshot(12, 0x55, 5),
            _power_snapshot(13, 0x00, 0),
        )
    )
    monkeypatch.setattr(debug_api, "scope_read_power_debug", lambda _self, _timeout: next(reads))
    monkeypatch.setattr(
        debug_api,
        "scope_lcd_test",
        lambda _self, mode, _timeout: {"success": True, "resource_status": {}, "tx": str(mode), "rx": "ok"},
    )

    result = _ble_api().scope_read_lcd_driver_diagnostic()

    assert result["success"] is True
    assert result["diagnostic"]["ff_frame_ok"] is False
    assert result["diagnostic"]["pattern_55_frame_ok"] is True
    assert result["diagnostic"]["driver_software_ok"] is False
    assert result["diagnostic"]["physical_presence"] == "unknown"


def test_lcd_driver_diagnostic_restores_after_command_failure(monkeypatch):
    """测试命令即使超时，也必须继续尝试 mode 0 恢复并报告未闭环。"""
    reads = iter(
        (
            _power_snapshot(20, 0x00, 0),
            _power_snapshot(20, 0x00, 0),
            _power_snapshot(21, 0x55, 5),
            _power_snapshot(22, 0x00, 0),
        )
    )
    modes = []

    def fake_test(_self, mode, _timeout):
        modes.append(mode)
        if mode == 9:
            return {"success": False, "error": "响应超时"}
        return {"success": True, "resource_status": {}}

    monkeypatch.setattr(debug_api, "scope_read_power_debug", lambda _self, _timeout: next(reads))
    monkeypatch.setattr(debug_api, "scope_lcd_test", fake_test)

    result = _ble_api().scope_read_lcd_driver_diagnostic()

    assert modes == [9, 11, 0]
    assert result["success"] is False
    assert result["restore"]["attempted"] is True
    assert result["diagnostic"]["restored_to_normal"] is True
    assert result["diagnostic"]["driver_software_ok"] is False
    assert "响应超时" in result["error"]


def test_lcd_driver_diagnostic_is_exposed_on_runtime_mixin():
    assert callable(getattr(DebugApiMixin, "scope_read_lcd_driver_diagnostic", None))


def test_lcd_driver_diagnostic_rejects_non_ble_transport(monkeypatch):
    """正式屏幕诊断只能走 BLE -> W515，普通串口不得冒充闭环。"""
    called = []
    monkeypatch.setattr(
        debug_api,
        "scope_read_power_debug",
        lambda *_args: called.append("power-debug"),
    )
    api = object.__new__(DebugApiMixin)
    api._connection_type = "serial"

    result = api.scope_read_lcd_driver_diagnostic()

    assert result["success"] is False
    assert result["transport"] == "serial"
    assert result["transport_required"] == "ble"
    assert result["diagnostic"]["physical_presence"] == "unknown"
    assert "W515 蓝牙" in result["error"]
    assert called == []


def test_lcd_driver_diagnostic_polls_past_stale_async_snapshots(monkeypatch):
    """显示任务晚于命令 ACK 时，应跳过旧快照并取得目标状态。"""
    reads = iter(
        (
            _power_snapshot(100, 0x00, 0),
            _power_snapshot(100, 0x00, 0),
            _power_snapshot(101, 0xFF, 3),
            _power_snapshot(101, 0xFF, 3),
            _power_snapshot(102, 0x55, 5),
            _power_snapshot(102, 0x55, 5),
            _power_snapshot(103, 0x00, 0),
        )
    )
    modes = []

    monkeypatch.setattr(debug_api, "scope_read_power_debug", lambda _self, _timeout: next(reads))
    monkeypatch.setattr(
        debug_api,
        "scope_lcd_test",
        lambda _self, mode, _timeout: (
            modes.append(mode)
            or {"success": True, "resource_status": {}, "tx": str(mode), "rx": "ok"}
        ),
    )

    result = _ble_api().scope_read_lcd_driver_diagnostic(0.5)

    assert result["success"] is True
    assert modes == [9, 11, 0]
    assert result["steps"]["ff"]["read_attempts"] == 2
    assert result["steps"]["pattern_55"]["read_attempts"] == 2
    assert result["restore"]["read_attempts"] == 2
    assert result["diagnostic"]["refresh_counter_delta"] == 2


def _driver_telemetry(lp: int, bits: int, frames: int, ones: int, zeros: int,
                      fr: int = 0, fill: int = 0) -> dict:
    crc = 0
    for _ in range(30):
        crc ^= fill & 0xFF
        for _bit in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return {
        "validity": {
            "gpio_latch_valid": True,
            "counters_valid": True,
            "last_frame_stats_valid": True,
            "crc8_valid": True,
            "gpio_input_level_valid": True,
            "gpio_output_mode_valid": True,
        },
        "mcu_gpio_output_latch": {
            "raw": 0x09, "dispoff_pa15": True, "fr_pc5": False,
            "lp_pc4": False, "eio_pa7": True,
        },
        "mcu_gpio_input_level": {
            "raw": 0x09, "dispoff_pa15": True, "fr_pc5": False,
            "lp_pc4": False, "eio_pa7": True,
        },
        "mcu_gpio_output_mode": {
            "raw": 0x0F, "dispoff_pa15": True, "fr_pc5": True,
            "lp_pc4": True, "eio_pa7": True,
        },
        "fr_toggle_count": fr,
        "lp_falling_edge_count": lp,
        "data_bit_count": bits,
        "frame_count": frames,
        "last_frame_ones": ones,
        "last_frame_zeros": zeros,
        "last_frame_crc8": crc,
    }


def test_lcd_driver_diagnostic_uses_optional_mcu_output_telemetry(monkeypatch):
    """新固件遥测应验证每步 240 bit 与 FF/55 末帧统计。"""
    reads = iter(
        (
            _power_snapshot(30, 0x00, 0, driver=_driver_telemetry(1000, 1000, 10, 0, 240, 100, 0x00)),
            _power_snapshot(31, 0xFF, 3, driver=_driver_telemetry(1240, 1240, 11, 240, 0, 101, 0xFF)),
            _power_snapshot(32, 0x55, 5, driver=_driver_telemetry(1480, 1480, 12, 120, 120, 102, 0x55)),
            _power_snapshot(33, 0x00, 0, driver=_driver_telemetry(1720, 1720, 13, 0, 240, 103, 0x00)),
        )
    )
    monkeypatch.setattr(debug_api, "scope_read_power_debug", lambda _self, _timeout: next(reads))
    monkeypatch.setattr(
        debug_api,
        "scope_lcd_test",
        lambda _self, mode, _timeout: {"success": True, "resource_status": {}, "tx": str(mode), "rx": "ok"},
    )

    result = _ble_api().scope_read_lcd_driver_diagnostic()
    diag = result["diagnostic"]

    assert result["success"] is True
    assert diag["driver_software_ok"] is True
    assert diag["mcu_output_telemetry_supported"] is True
    assert diag["mcu_output_counter_ok"] is True
    assert diag["mcu_last_frame_stats_ok"] is True
    assert diag["mcu_output_execution_ok"] is True
    assert diag["mcu_output_counter_deltas"]["ff"]["data_bit_count"] == 240
    assert diag["mcu_output_counter_deltas"]["pattern_55"]["frame_count"] == 1
    assert diag["mcu_output_counter_deltas"]["restore"]["data_bit_count"] == 240
    assert diag["mcu_fr_activity_ok"] is True
    assert diag["mcu_last_frame_crc8_ok"] is True
    assert diag["mcu_gpio_output_mode_ok"] is True
    assert diag["mcu_dispoff_level_ok"] is True
    assert diag["mcu_gpio_input_level"]["dispoff_pa15"] is True
    assert diag["physical_presence"] == "unknown"


def test_lcd_driver_diagnostic_fails_software_chain_on_bad_valid_telemetry(monkeypatch):
    """扩展声明统计有效却与 FF 帧矛盾时，软件输出链必须失败。"""
    reads = iter(
        (
            _power_snapshot(40, 0x00, 0, driver=_driver_telemetry(2000, 2000, 20, 0, 240, 200, 0x00)),
            _power_snapshot(41, 0xFF, 3, driver=_driver_telemetry(2240, 2240, 21, 120, 120, 201, 0xFF)),
            _power_snapshot(42, 0x55, 5, driver=_driver_telemetry(2480, 2480, 22, 120, 120, 202, 0x55)),
            _power_snapshot(43, 0x00, 0, driver=_driver_telemetry(2720, 2720, 23, 0, 240, 203, 0x00)),
        )
    )
    monkeypatch.setattr(debug_api, "scope_read_power_debug", lambda _self, _timeout: next(reads))
    monkeypatch.setattr(
        debug_api,
        "scope_lcd_test",
        lambda _self, mode, _timeout: {"success": True, "resource_status": {}, "tx": str(mode), "rx": "ok"},
    )

    result = _ble_api().scope_read_lcd_driver_diagnostic()

    assert result["success"] is True
    assert result["diagnostic"]["ff_last_frame_stats_ok"] is False
    assert result["diagnostic"]["mcu_output_execution_ok"] is False
    assert result["diagnostic"]["driver_software_ok"] is False
    assert result["diagnostic"]["physical_presence"] == "unknown"


def test_lcd_driver_diagnostic_fails_when_gpio_is_not_output(monkeypatch):
    """扩展声明方向有效时，四线中任一脚不是普通输出都必须显式失败。"""
    snapshots = []
    for count, fill, mode, lp, bits, frames, ones, zeros in (
        (50, 0x00, 0, 3000, 3000, 30, 0, 240),
        (51, 0xFF, 3, 3240, 3240, 31, 240, 0),
        (52, 0x55, 5, 3480, 3480, 32, 120, 120),
        (53, 0x00, 0, 3720, 3720, 33, 0, 240),
    ):
        driver = _driver_telemetry(lp, bits, frames, ones, zeros, count, fill)
        driver["mcu_gpio_output_mode"] = {
            "raw": 0x07, "dispoff_pa15": True, "fr_pc5": True,
            "lp_pc4": True, "eio_pa7": False,
        }
        snapshots.append(_power_snapshot(count, fill, mode, driver=driver))
    reads = iter(snapshots)
    monkeypatch.setattr(debug_api, "scope_read_power_debug", lambda _self, _timeout: next(reads))
    monkeypatch.setattr(
        debug_api, "scope_lcd_test",
        lambda _self, mode, _timeout: {"success": True, "resource_status": {}, "tx": str(mode), "rx": "ok"},
    )

    diag = _ble_api().scope_read_lcd_driver_diagnostic()["diagnostic"]

    assert diag["mcu_gpio_output_mode_ok"] is False
    assert diag["mcu_output_execution_ok"] is False
    assert diag["driver_software_ok"] is False
    assert diag["physical_presence"] == "unknown"
