"""BLE 扫描和快速连接的主机侧回归测试。"""

from __future__ import annotations

import time
from types import SimpleNamespace

from core import ble_gatt


TARGET = "FE:DB:8F:F4:78:EC"
SAME_NAME_OTHER = "C1:1E:CA:7C:86:83"


class _FakeScanner:
    """启动时立即投递预置广播，模拟 Windows advertisement watcher。"""

    def __init__(self, callback, events):
        self._callback = callback
        self._events = list(events)
        self.stopped = False

    async def start(self):
        for address, name in self._events:
            device = SimpleNamespace(address=address, name=name)
            adv = SimpleNamespace(local_name=name, rssi=-45, service_uuids=[])
            self._callback(device, adv)

    async def stop(self):
        self.stopped = True


def _install_scanner(monkeypatch, events):
    made = []

    def _factory(callback=None):
        scanner = _FakeScanner(callback, events)
        made.append(scanner)
        return scanner

    monkeypatch.setattr(ble_gatt, "_make_scanner", _factory)
    return made


def test_target_scan_returns_early(monkeypatch):
    """目标首个广播到达后不应继续耗完整扫描超时。"""
    _install_scanner(monkeypatch, [(TARGET, "E104-BT5005A")])
    started = time.monotonic()
    rows = ble_gatt.scan(
        timeout=1.0,
        resolve_names=False,
        stop_addresses=[TARGET],
        minimum_scan=0.0,
    )
    elapsed = time.monotonic() - started

    assert elapsed < 0.5
    assert [row["address"] for row in rows] == [TARGET]


def test_explicit_address_never_accepts_same_name_device(monkeypatch):
    """现场多块 E104 时，显式 MAC 不能被同名设备替代。"""
    made = _install_scanner(
        monkeypatch,
        [
            (SAME_NAME_OTHER, "E104-BT5005A"),
            (TARGET, "E104-BT5005A"),
        ],
    )

    found = ble_gatt._BleLoop.get().run(
        ble_gatt._discover_device(
            TARGET,
            "E104-BT5005A",
            timeout=0.2,
            allow_name_match=True,
        ),
        timeout=1.0,
    )

    assert found.address == TARGET
    assert made and made[0].stopped is True


def test_explicit_address_missing_does_not_fall_back_by_name(monkeypatch):
    """目标不广播时必须明确失败，不能误连另一块同名 E104。"""
    _install_scanner(monkeypatch, [(SAME_NAME_OTHER, "E104-BT5005A")])

    found = ble_gatt._BleLoop.get().run(
        ble_gatt._discover_device(
            TARGET,
            "E104-BT5005A",
            timeout=0.03,
            allow_name_match=True,
        ),
        timeout=1.0,
    )

    assert found is None


def test_failed_handle_can_be_removed_from_cache():
    """失败句柄必须从缓存清除，下一次才能重新发现新句柄。"""
    fake = object()
    ble_gatt._cache_put(TARGET, fake)
    assert ble_gatt._cache_get(TARGET) is fake

    ble_gatt._cache_drop(TARGET)

    assert ble_gatt._cache_get(TARGET) is None
