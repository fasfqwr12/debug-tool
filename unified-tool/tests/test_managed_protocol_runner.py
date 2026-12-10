"""
测试协议执行器：验证能加载 j5a10_f-1200m 协议配置并解析 AA BB 22

用法:
    python -m tests.test_managed_protocol_runner
"""

import sys
from pathlib import Path

# 允许直接运行
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.protocol.managed_protocol_runner import (
    _load_device_commands,
    _find_command_by_function,
    _build_request_frame,
    _align_response_frame,
    _parse_response_frame,
    _normalize_result
)
from core.measure_providers.weiying_i2 import (
    _extract_fast_range_frame,
    _parse_fast_range_frame,
)


def test_load_j5a10_f_1200m_commands():
    """测试加载 J5A10-F-1200M 协议配置"""
    commands = _load_device_commands("j5a10_f_1200m")
    assert commands is not None, "应该能加载 j5a10_f_1200m 协议配置"
    assert "commands" in commands, "应该有 commands 字段"
    print("✓ 加载 j5a10_f_1200m 协议配置成功")


def test_find_range_snapshot_command():
    """测试查找 range_snapshot 命令"""
    commands = _load_device_commands("j5a10_f_1200m")
    cmd = _find_command_by_function(commands, "range_snapshot")
    assert cmd is not None, "应该能找到 range_snapshot 命令"
    assert cmd.get("function") == "range_snapshot", "function 应该是 range_snapshot"
    assert cmd.get("record_table") == "range_snapshots", "record_table 应该是 range_snapshots"
    print("✓ 查找 range_snapshot 命令成功")


def test_build_request_frame():
    """测试构建请求帧"""
    commands = _load_device_commands("j5a10_f_1200m")
    cmd = _find_command_by_function(commands, "range_snapshot")
    request = _build_request_frame(cmd)
    assert request is not None, "应该能构建请求帧"
    # 验证 request_hex 被正确解析
    expected = bytes.fromhex("AA BB 02 00 00 00 00 00 BB AA".replace(" ", ""))
    assert request == expected, f"请求帧应该匹配: {request.hex()} == {expected.hex()}"
    print(f"✓ 构建请求帧成功: {request.hex()}")


def test_fast_range_frame_validation():
    """测试 55AA 快速测距命中/未命中合法帧，以及请求 echo 不会误判"""
    commands = _load_device_commands("j5a10_f_1200m")
    cmd = _find_command_by_function(commands, "fast_range")
    rf = cmd["response_frame"]

    hit = bytes.fromhex("55 AA 88 01 FF 00 18 9F")
    miss = bytes.fromhex("55 AA 88 00 FF FF FF 84")
    echo = bytes.fromhex("55 AA 88 FF FF FF FF 84")

    assert _align_response_frame(hit, rf) == hit
    assert _align_response_frame(miss, rf) == miss
    assert _align_response_frame(echo, rf, log_mismatch=False) == b""

    buf = bytearray(b"\x00noise" + hit)
    assert _extract_fast_range_frame(buf) == hit
    parsed_hit = _parse_fast_range_frame(hit, 100.0)
    assert parsed_hit["success"] is True
    assert parsed_hit["hit"] is True
    assert parsed_hit["distance_mm"] == 2400.0

    parsed_miss = _parse_fast_range_frame(miss, 100.0)
    assert parsed_miss["success"] is True
    assert parsed_miss["hit"] is False
    assert parsed_miss["status"] == "miss"
    assert parsed_miss["distance_mm"] is None

    buf = bytearray(echo)
    assert _extract_fast_range_frame(buf) is None
    print("✓ 快速测距帧校验/换算成功")


def test_fast_range_managed_normalize():
    """测试协议字典执行路径的 fast_range 归一化语义"""
    commands = _load_device_commands("j5a10_f_1200m")
    cmd = _find_command_by_function(commands, "fast_range")

    hit = bytes.fromhex("55 AA 88 01 FF 00 18 9F")
    parsed_hit = _parse_response_frame(hit, cmd)
    normalized_hit = _normalize_result(parsed_hit, cmd)
    assert normalized_hit["hit"] is True
    assert normalized_hit["status"] == "hit"
    assert normalized_hit["distance_mm"] == 2400

    miss = bytes.fromhex("55 AA 88 00 FF FF FF 84")
    parsed_miss = _parse_response_frame(miss, cmd)
    normalized_miss = _normalize_result(parsed_miss, cmd)
    assert normalized_miss["hit"] is False
    assert normalized_miss["status"] == "miss"
    assert normalized_miss["distance_mm"] is None
    print("✓ 快速测距协议字典归一化成功")


def test_parse_response_frame():
    """测试解析 AA BB 22 响应帧"""
    commands = _load_device_commands("j5a10_f_1200m")
    cmd = _find_command_by_function(commands, "range_snapshot")

    # 构造一个模拟的 AA BB 22 响应帧
    # 简化版：只包含前面几个字段，wave_count 设为 0 避免解析波形
    mock_response = bytes.fromhex(
        "AA BB 22"  # header + type
        "01"        # dbg_ver (offset 3)
        "00 64"     # distance_raw = 100 (offset 4)
        "00 32"     # pulse_width = 50 (offset 6)
        "00 01"     # stage = 1 (offset 8)
        "00 0A"     # front_x10 = 10 (offset 10)
        "00 5A"     # uncal_raw = 90 (offset 12)
        "00"        # stop_reason (offset 14)
        "05"        # actual_seg_count = 5 (offset 15)
        "00 00"     # reserved (offset 16)
        "00 00"     # drift (offset 18)
        "00 00"     # anchor_pos (offset 20)
        "00 00"     # peak_pos (offset 22)
        "00 00"     # peak_val (offset 24)
        "00 00"     # noise_max (offset 26)
        "2B 58"     # freq_raw = 11000 (offset 28)
        "01 F4"     # add_num_wave = 500 (offset 30)
        "00 7B"     # apd_vol = 123 (offset 32)
        "01 40"     # mcu_temp_x10 = 320 (offset 34)
        "00 00"     # wave_count = 0 (offset 36, 设为 0 避免解析波形)
        "BB AA"     # tail
    )

    parsed = _parse_response_frame(mock_response, cmd)

    assert parsed is not None, "应该能解析响应帧"
    assert parsed.get("distance_raw") == 100, f"distance_raw 应该是 100, 实际 {parsed.get('distance_raw')}"
    assert parsed.get("pulse_width") == 50, f"pulse_width 应该是 50, 实际 {parsed.get('pulse_width')}"
    assert parsed.get("freq_raw") == 11096, f"freq_raw 应该是 11096, 实际 {parsed.get('freq_raw')}"
    assert parsed.get("add_num_wave") == 500, f"add_num_wave 应该是 500, 实际 {parsed.get('add_num_wave')}"
    assert parsed.get("wave_count") == 0, f"wave_count 应该是 0, 实际 {parsed.get('wave_count')}"

    print(f"✓ 解析响应帧成功: {parsed}")


def test_normalize_result():
    """测试归一化结果"""
    commands = _load_device_commands("j5a10_f_1200m")
    cmd = _find_command_by_function(commands, "range_snapshot")

    parsed = {
        "distance_raw": 100,
        "uncal_raw": 90,
        "freq_raw": 11000,
        "add_num_wave": 500
    }

    normalized = _normalize_result(parsed, cmd)

    assert normalized is not None, "应该能归一化"
    assert normalized.get("record_type") == "range_snapshot", "record_type 应该是 range_snapshot"
    assert normalized.get("distance_mm") == 100.0 * 100.0, f"distance_mm 应该是 10000.0, 实际 {normalized.get('distance_mm')}"
    assert normalized.get("uncal_distance_mm") == 90.0 * 100.0, f"uncal_distance_mm 应该是 9000.0, 实际 {normalized.get('uncal_distance_mm')}"
    assert normalized.get("wave_format") == "u16be_b64", "wave_format 应该是 u16be_b64"

    print(f"✓ 归一化结果成功: {normalized}")


if __name__ == "__main__":
    print("开始测试协议执行器...")

    try:
        test_load_j5a10_f_1200m_commands()
        test_find_range_snapshot_command()
        test_build_request_frame()
        test_fast_range_frame_validation()
        test_fast_range_managed_normalize()
        test_parse_response_frame()
        test_normalize_result()

        print("\n✅ 所有测试通过！")
    except AssertionError as e:
        print(f"\n❌ 测试失败: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"\n❌ 测试异常: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
