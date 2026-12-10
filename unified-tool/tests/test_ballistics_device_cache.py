from __future__ import annotations

from core import ballistics_device_cache as cache
from core import scope_protocol as protocol


SAMPLE_TX = (
    "FE FF FF FE 2A E0 01 6E 00 50 C3 00 00 14 00 64 00 D0 07 7D 00 F4 01 "
    "A0 86 01 00 EB 7F 09 80 01 30 75 00 00 32 00 78 80 02 E0 01 00 04 58 02 4E EF FF FF EF"
)
SAMPLE_RX = "FE FF FF FE 0D 01 30 75 00 00 55 80 D2 7A 00 80 E8 7F AE EF FF FF EF"


def _use_isolated_cache(tmp_path, monkeypatch):
    """让缓存测试只写 pytest 临时目录，不污染真实设备历史记录。"""
    root = tmp_path / "ballistics_device_cache"
    monkeypatch.setattr(cache, "CACHE_DIR", root)
    monkeypatch.setattr(cache, "RECORDS_DIR", root / "records")
    monkeypatch.setattr(cache, "INDEX_PATH", root / "index.json")


def test_ballistic_query_roundtrip_returns_quantised_wire_input():
    """52B 查询必须按线上字节回读，不能把 UI 浮点值当成设备真实输入。"""
    tx = bytes.fromhex(SAMPLE_TX)
    parsed = protocol.parse_ballistic_query(tx)

    assert parsed is not None
    assert protocol.build_ballistic_query(parsed) == tx
    assert parsed["model"] == "G1"
    assert parsed["range_m"] == 300.0
    assert parsed["velocity_ms"] == 500.0
    assert parsed["angle_deg"] == 20.0
    assert parsed["raw"]["range_x100"] == 30000


def test_device_cache_preserves_serial_capture_and_terminal_failure(tmp_path, monkeypatch):
    """成功抓包与 N32 终态失败都要追加保存，且本地 C 只用线上量化输入。"""
    _use_isolated_cache(tmp_path, monkeypatch)

    imported = cache.import_serial_capture(SAMPLE_TX, SAMPLE_RX)
    assert imported["success"] is True
    first = cache.get_record(imported["record_id"])
    assert first["success"] is True
    record = first["record"]
    assert record["source"] == "user_provided_serial_capture"
    assert record["transaction"]["success"] is True
    assert record["device"]["result"] == {
        "result_flag": 1,
        "range_m": 300.0,
        "h_offset_mm": 86,
        "v_offset_mm": -1325,
        "x_offset_px": 1,
        "y_offset_px": -23,
    }
    assert record["wire"]["input"]["raw"]["velocity_x100"] == 50000
    assert record["wire"]["input"]["range_m"] == 300.0
    assert record["local"]["status"] == "ok"
    assert record["comparison"]["direction_contract"] == "unverified"
    assert record["comparison"]["judgment_allowed"] is False

    failed = cache.record_transaction(
        {"range_m": 300.0001},
        SAMPLE_TX,
        {
            "success": False,
            "stage": "ballistic_n32_board_timeout",
            "error": "N32已发出查询，但弹道板在1.8秒内没有返回任何字节",
            "proxy_status": 0x13,
            "proxy_status_name": "n32_board_timeout",
            "raw": "FE FF FF FE 01 13 13 EF FF FF EF",
        },
        source="upper_host_w515_n32_transaction",
    )
    assert failed["success"] is True
    second = cache.get_record(failed["record_id"])
    assert second["success"] is True
    failure_record = second["record"]
    assert failure_record["transaction"]["success"] is False
    assert failure_record["transaction"]["stage"] == "ballistic_n32_board_timeout"
    assert failure_record["transaction"]["proxy_status"] == 0x13
    assert failure_record["device"]["result"] is None
    assert failure_record["local"]["status"] == "ok"

    summary = cache.cache_summary()
    assert summary["count"] == 2
    assert summary["success_count"] == 1
    assert summary["failure_count"] == 1
    assert summary["latest"]["record_id"] == failed["record_id"]
    listed = cache.list_records(20)
    assert [item["record_id"] for item in listed["items"]] == [failed["record_id"], imported["record_id"]]
    # 列表一次返回外板结果摘要和帧长度；完整原始帧仍由 get_record 分层读取。
    assert listed["items"][0]["external_board_result"] is None
    assert listed["items"][0]["tx_byte_count"] == 52
    assert listed["items"][0]["rx_byte_count"] == 0
    assert listed["items"][1]["external_board_result"] == record["device"]["result"]
    assert listed["items"][1]["tx_byte_count"] == 52
    assert listed["items"][1]["rx_byte_count"] == 23
