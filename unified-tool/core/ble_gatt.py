"""BLE GATT transport for E104-BT5005A style transparent modules.

The J57AA board uses a real BLE transparent-transmission module (E104-BT5005A),
NOT a classic-Bluetooth SPP virtual COM port. Windows therefore exposes it only
through GATT (service FFF0: FFF1 notify = RX, FFF2 write = TX, FFF3 write/notify).

This module wraps a bleak BLE client in a *pyserial-like* object (``BleSerial``)
so it can be dropped into ``serial_manager._serial`` and reuse the entire existing
debug + Boot-SDK upgrade pipeline unchanged (in_waiting / read / write / flush /
is_open / close / reset_input_buffer / reset_output_buffer / timeout).

A single background asyncio event loop thread owns all bleak calls; the rest of
the app interacts through the synchronous pyserial-like surface.
"""
from __future__ import annotations

import asyncio
import os
import threading
import time
import concurrent.futures
from collections import deque
from types import SimpleNamespace
from typing import Optional

from core.utils.logger import logger

try:
    from bleak import BleakScanner, BleakClient
    _BLEAK_OK = True
    _BLEAK_IMPORT_ERROR = ""
except Exception as _e:  # pragma: no cover - environment dependent
    BleakScanner = None
    BleakClient = None
    _BLEAK_OK = False
    _BLEAK_IMPORT_ERROR = str(_e)


# Nordic UART (NUS) is the other common transparent layout; we try FFF0 first,
# then NUS, then any service that exposes a notify + write pair.
_UART_SERVICE_CANDIDATES = [
    {
        "service": "0000fff0-0000-1000-8000-00805f9b34fb",
        "notify": ["0000fff1-0000-1000-8000-00805f9b34fb",
                   "0000fff3-0000-1000-8000-00805f9b34fb"],
        "write": ["0000fff2-0000-1000-8000-00805f9b34fb",
                  "0000fff3-0000-1000-8000-00805f9b34fb"],
    },
    {
        "service": "6e400001-b5a3-f393-e0a9-e50e24dcca9e",  # Nordic UART
        "notify": ["6e400003-b5a3-f393-e0a9-e50e24dcca9e"],
        "write": ["6e400002-b5a3-f393-e0a9-e50e24dcca9e"],
    },
]

DEFAULT_TARGET_NAME = "E104-BT5005A"
DEFAULT_TRANSPARENT_UART_BAUD = 115200


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, default))
    except Exception:
        value = default
    return max(minimum, min(maximum, value))


def _env_float(name: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(os.environ.get(name, default))
    except Exception:
        value = default
    return max(minimum, min(maximum, value))


def _env_bool(name: str, default: bool) -> bool:
    text = os.environ.get(name)
    if text is None:
        return bool(default)
    return text.strip().lower() not in ("0", "false", "no", "off")


def _exc_text(exc: BaseException | None) -> str:
    if exc is None:
        return ""
    text = str(exc).strip()
    if text:
        return text
    return f"{exc.__class__.__module__}.{exc.__class__.__name__}"


def _mac_to_int(address: str) -> Optional[int]:
    text = (address or "").replace(":", "").replace("-", "").strip()
    if len(text) != 12:
        return None
    try:
        return int(text, 16)
    except ValueError:
        return None


def _make_winrt_direct_device(address: str, name: Optional[str] = None):
    """Create a minimal BLEDevice carrying WinRT's bluetooth_address.

    Bleak's WinRT backend performs a scanner pass when given a plain string
    address. If Windows' advertisement watcher is stuck in ABORTED state, a
    known paired/cached address can still connect via
    BluetoothLEDevice.from_bluetooth_address_async() as long as Bleak receives a
    BLEDevice whose details contain bluetooth_address.
    """
    bdaddr = _mac_to_int(address)
    if bdaddr is None:
        return None
    try:
        from bleak.backends.device import BLEDevice
        from bleak.backends.winrt.scanner import RawAdvData
    except Exception:
        return None
    adv = SimpleNamespace(bluetooth_address=bdaddr)
    return BLEDevice(address.upper(), name or address.upper(), RawAdvData(adv, None))


def _make_scanner(callback=None):
    """Create a BLE scanner with active scan when the local Bleak supports it."""
    try:
        return BleakScanner(detection_callback=callback, scanning_mode="active")
    except TypeError:
        return BleakScanner(detection_callback=callback)

# Short-lived cache of BLEDevice objects discovered by scan(), keyed by upper MAC.
# Lets a connect immediately reuse a device handle from the preceding list scan
# instead of running a second (slow) discovery scan. Entries expire quickly.
_DEVICE_CACHE: dict = {}
_DEVICE_CACHE_TTL = 120.0  # seconds
_DEVICE_CACHE_LOCK = threading.Lock()
import time as _time_mod


def _cache_put(address: str, device) -> None:
    if address and device is not None:
        with _DEVICE_CACHE_LOCK:
            _DEVICE_CACHE[address.upper()] = (device, _time_mod.monotonic())


def _cache_get(address: str):
    if not address:
        return None
    key = address.upper()
    with _DEVICE_CACHE_LOCK:
        entry = _DEVICE_CACHE.get(key)
    if not entry:
        return None
    device, ts = entry
    if _time_mod.monotonic() - ts > _DEVICE_CACHE_TTL:
        with _DEVICE_CACHE_LOCK:
            _DEVICE_CACHE.pop(key, None)
        return None
    return device


def _cache_drop(address: str) -> None:
    """丢弃一次失败建链使用的旧句柄，避免后续反复命中坏缓存。"""
    if not address:
        return
    with _DEVICE_CACHE_LOCK:
        _DEVICE_CACHE.pop(address.upper(), None)


# Bleak 扫描和 GATT 建链都占用同一个 Windows 蓝牙适配器。部分适配器虽
# 然允许二者并发，但实际会显著拉长服务发现，甚至返回 Unreachable。所有
# 无线操作都在 _BleLoop 的同一事件循环执行，用一个 asyncio.Lock 串行化。
_RADIO_LOCK_STATE = {"loop": None, "lock": None}


def _radio_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    if _RADIO_LOCK_STATE.get("loop") is not loop:
        _RADIO_LOCK_STATE["loop"] = loop
        _RADIO_LOCK_STATE["lock"] = asyncio.Lock()
    return _RADIO_LOCK_STATE["lock"]


async def _discover_device(address: str, target_name: Optional[str],
                           timeout: float, allow_name_match: bool = False):
    """执行一次有界发现；显式地址存在时绝不按同名设备兜底。

    返回扫描得到的 BLEDevice，供 BleakClient 直接使用。这样不会把字符串
    地址再次交给 BleakClient 而触发隐式 discover，也不会误连另一块同名
    E104。仅在调用方没有提供地址时，才允许按名称匹配。
    """
    wanted = (address or "").strip().upper()
    name_filter = (target_name or "").strip().lower()
    found = {"device": None}
    found_event = asyncio.Event()

    def _on_advertisement(device, adv):
        device_address = (getattr(device, "address", "") or "").upper()
        advertised_name = (
            (getattr(adv, "local_name", None) if adv else None)
            or getattr(device, "name", None)
            or ""
        )
        address_match = bool(wanted and device_address == wanted)
        name_match = bool(
            not wanted and allow_name_match and name_filter
            and name_filter in advertised_name.lower()
        )
        if not (address_match or name_match):
            return
        found["device"] = device
        _cache_put(device_address, device)
        found_event.set()

    async with _radio_lock():
        scanner = _make_scanner(_on_advertisement)
        try:
            await scanner.start()
            try:
                await asyncio.wait_for(
                    found_event.wait(), timeout=max(0.05, float(timeout))
                )
            except asyncio.TimeoutError:
                pass
        finally:
            try:
                await scanner.stop()
            except Exception:
                pass
    return found["device"]


class _BleLoop:
    """Owns a dedicated asyncio event loop running in a daemon thread."""

    _instance: Optional["_BleLoop"] = None
    _lock = threading.Lock()

    def __init__(self):
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name="ble-loop", daemon=True)
        self._thread.start()

    def _run(self):
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    @classmethod
    def get(cls) -> "_BleLoop":
        with cls._lock:
            if cls._instance is None or not cls._instance._thread.is_alive():
                cls._instance = _BleLoop()
            return cls._instance

    def run(self, coro, timeout: Optional[float] = None):
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return fut.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            fut.cancel()
            raise TimeoutError(f"BLE操作超时({timeout:.1f}s)" if timeout else "BLE操作超时")


def scan(timeout: float = 8.0, name_filter: Optional[str] = None,
         resolve_names: bool = True,
         stop_addresses: Optional[list[str]] = None,
         minimum_scan: float = 0.25) -> list[dict]:
    """Scan for advertising BLE devices. Returns list of {address,name,rssi,uuids}.

    Many transparent modules (E104, HM-10 ...) don't put their name in every
    advertisement packet, so a quick scan often shows "(无名)". When
    ``resolve_names`` is set, devices still missing a name after the scan are
    briefly connected to read the GAP Device Name characteristic (0x2A00).
    """
    if not _BLEAK_OK:
        raise RuntimeError(f"bleak 不可用: {_BLEAK_IMPORT_ERROR}")

    DEVICE_NAME_CHAR = "00002a00-0000-1000-8000-00805f9b34fb"

    async def _scan():
        seen: dict[str, dict] = {}
        devs: dict[str, object] = {}
        targets = {
            str(addr).strip().upper()
            for addr in (stop_addresses or [])
            if str(addr).strip()
        }
        target_seen = asyncio.Event()

        def cb(device, adv):
            addr = device.address
            prev = seen.get(addr, {})
            # Name is sticky: once we ever see a non-empty name, keep it. Some
            # advertisement packets omit the name even when the device has one.
            adv_name = (adv.local_name if adv else None) or device.name or ""
            name = prev.get("name") or (adv_name.strip() if adv_name else "")
            rssi = adv.rssi if (adv and adv.rssi is not None) else prev.get("rssi", -999)
            uuids = set(prev.get("uuids", set())) | set((adv.service_uuids or []) if adv else [])
            seen[addr] = {"name": name, "rssi": rssi, "uuids": list(uuids)}
            devs[addr] = device
            _cache_put(addr, device)
            if addr.upper() in targets:
                target_seen.set()

        async with _radio_lock():
            scanner = _make_scanner(cb)
            started = time.monotonic()
            try:
                await scanner.start()
                deadline = started + max(0.05, float(timeout))
                while time.monotonic() < deadline:
                    elapsed = time.monotonic() - started
                    if target_seen.is_set() and elapsed >= max(0.0, float(minimum_scan)):
                        break
                    await asyncio.sleep(
                        min(0.05, max(0.01, deadline - time.monotonic()))
                    )
            finally:
                try:
                    await scanner.stop()
                except Exception:
                    pass

        transparent_svcs = {c["service"].lower() for c in _UART_SERVICE_CANDIDATES}

        def looks_transparent(info):
            return any(u and u.lower() in transparent_svcs for u in info.get("uuids", []))

        # Resolve names only for still-nameless devices that look like a
        # transparent UART module (advertise FFF0 / Nordic UART). This avoids
        # connecting to random phones/wearables, which is slow and may fail.
        if resolve_names:
            missing = [a for a, i in seen.items()
                       if not i.get("name") and looks_transparent(i)]
            missing.sort(key=lambda a: -(seen[a].get("rssi") or -999))

            async def _resolve_one(addr):
                dev = devs.get(addr)
                if dev is None:
                    return
                try:
                    async with BleakClient(dev, timeout=6.0) as c:
                        val = await asyncio.wait_for(
                            c.read_gatt_char(DEVICE_NAME_CHAR), timeout=4.0)
                        nm = bytes(val).split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
                        if nm:
                            seen[addr]["name"] = nm
                except Exception:
                    pass

            for addr in missing[:4]:
                try:
                    await asyncio.wait_for(_resolve_one(addr), timeout=8.0)
                except Exception:
                    pass

        rows = []
        for addr, info in seen.items():
            nm = info.get("name")
            if name_filter and not (nm and name_filter.lower() in nm.lower()):
                continue
            rows.append({"address": addr, "name": nm or "", "rssi": info.get("rssi", -999),
                         "uuids": info.get("uuids", []),
                         "transparent": looks_transparent(info)})
        # transparent-UART modules first, then by signal strength
        rows.sort(key=lambda r: (0 if r.get("transparent") else 1, -(r["rssi"] or -999)))
        return rows

    return _BleLoop.get().run(_scan(), timeout=timeout + 60.0)


# ---------------------------------------------------------------------------
# Streaming scan — used by the real-time device discovery modal
# ---------------------------------------------------------------------------
_scan_stream_state: dict = {}  # { "running": bool, "stop": threading.Event }


def scan_streaming(on_device, on_done=None, timeout: float = 10.0,
                   name_filter: Optional[str] = None,
                   resolve_names: bool = False,
                   known_addresses: Optional[list[str]] = None) -> None:
    """Start a non-blocking BLE scan that calls *on_device(info)* for each
    advertisement received.  Runs in a daemon thread.  Call
    ``scan_stop()`` to abort early.

    *on_device* signature: ``(info: dict) -> None``
      info keys: address, name, rssi, uuids, transparent, new (bool)
    *on_done*   signature: ``(devices: list[dict]) -> None``  (called once at end)
    """
    if not _BLEAK_OK:
        raise RuntimeError(f"bleak 不可用: {_BLEAK_IMPORT_ERROR}")

    stop_event = threading.Event()
    _scan_stream_state["running"] = True
    _scan_stream_state["stop"] = stop_event

    def _thread():
        rows: list[dict] = []
        try:
            transparent_svcs = {c["service"].lower() for c in _UART_SERVICE_CANDIDATES}

            def _looks_transparent(info):
                return any(u and u.lower() in transparent_svcs for u in info.get("uuids", []))

            async def _run():
                seen: dict[str, dict] = {}
                devs: dict[str, object] = {}

                for known in known_addresses or []:
                    addr = (known or "").strip().upper()
                    if not addr:
                        continue
                    info = {
                        "address": addr,
                        "name": DEFAULT_TARGET_NAME,
                        "rssi": None,
                        "uuids": [],
                        "transparent": True,
                        "known": True,
                        "not_seen": True,
                        "new": True,
                    }
                    seen[addr] = {
                        "name": DEFAULT_TARGET_NAME,
                        "rssi": None,
                        "uuids": [],
                        "known": True,
                    }
                    try:
                        on_device(info)
                    except Exception:
                        pass

                def cb(device, adv):
                    if stop_event.is_set():
                        return
                    addr = device.address
                    is_new = addr not in seen
                    prev = seen.get(addr, {})
                    adv_name = (adv.local_name if adv else None) or device.name or ""
                    name = prev.get("name") or (adv_name.strip() if adv_name else "")
                    rssi = adv.rssi if (adv and adv.rssi is not None) else prev.get("rssi", -999)
                    uuids = list(set(prev.get("uuids", set())) | set((adv.service_uuids or []) if adv else []))
                    existing = seen.get(addr, {})
                    seen[addr] = {
                        "name": name,
                        "rssi": rssi,
                        "uuids": uuids,
                        "known": bool(existing.get("known")),
                    }
                    devs[addr] = device
                    _cache_put(addr, device)
                    info = {"address": addr, "name": name or "", "rssi": rssi,
                            "uuids": uuids, "transparent": _looks_transparent(seen[addr]),
                            "known": bool(seen[addr].get("known")),
                            "not_seen": False,
                            "new": is_new}
                    try:
                        on_device(info)
                    except Exception:
                        pass

                async with _radio_lock():
                    scanner = _make_scanner(cb)
                    try:
                        await scanner.start()
                        deadline = time.monotonic() + timeout
                        while time.monotonic() < deadline and not stop_event.is_set():
                            await asyncio.sleep(0.1)
                    finally:
                        try:
                            await scanner.stop()
                        except Exception:
                            pass

                if resolve_names:
                    DEVICE_NAME_CHAR = "00002a00-0000-1000-8000-00805f9b34fb"
                    missing = [a for a, i in seen.items()
                               if not i.get("name") and _looks_transparent(i)]
                    missing.sort(key=lambda a: -(seen[a].get("rssi") or -999))

                    async def _resolve_one(addr):
                        dev = devs.get(addr)
                        if dev is None:
                            return
                        try:
                            async with _radio_lock():
                                async with BleakClient(dev, timeout=4.0) as c:
                                    val = await asyncio.wait_for(
                                        c.read_gatt_char(DEVICE_NAME_CHAR), timeout=2.0)
                                nm = bytes(val).split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
                                if nm:
                                    seen[addr]["name"] = nm
                                    info = {"address": addr, "name": nm,
                                            "rssi": seen[addr].get("rssi", -999),
                                            "uuids": seen[addr].get("uuids", []),
                                            "transparent": _looks_transparent(seen[addr]),
                                            "known": bool(seen[addr].get("known")),
                                            "not_seen": False,
                                            "new": True}
                                    try:
                                        on_device(info)
                                    except Exception:
                                        pass
                        except Exception:
                            pass

                    for addr in missing[:2]:
                        try:
                            await asyncio.wait_for(_resolve_one(addr), timeout=4.0)
                        except Exception:
                            pass

                out = []
                for addr, info in seen.items():
                    if name_filter and not (info.get("name", "") and name_filter.lower() in info["name"].lower()):
                        continue
                    out.append({"address": addr, "name": info.get("name", ""),
                                "rssi": info.get("rssi", -999), "uuids": info.get("uuids", []),
                                "transparent": _looks_transparent(info),
                                "known": bool(info.get("known")),
                                "not_seen": bool(info.get("known") and addr not in devs)})
                out.sort(key=lambda r: (0 if r.get("transparent") else 1,
                                        0 if not r.get("not_seen") else 1,
                                        -(r["rssi"] if r["rssi"] is not None else -999)))
                return out

            try:
                rows = _BleLoop.get().run(_run(), timeout=timeout + 15.0) or []
            except Exception:
                pass
        finally:
            _scan_stream_state["running"] = False
            if on_done:
                try:
                    on_done(rows)
                except Exception:
                    pass

    t = threading.Thread(target=_thread, name="ble-scan-stream", daemon=True)
    t.start()


def scan_stop() -> None:
    """Signal a running ``scan_streaming()`` to stop early."""
    ev = _scan_stream_state.get("stop")
    if ev:
        ev.set()
    _scan_stream_state["running"] = False


def scan_is_running() -> bool:
    return bool(_scan_stream_state.get("running"))


class BleSerial:
    """pyserial-like wrapper around a bleak BLE GATT transparent channel."""

    def __init__(self, address: str, target_name: Optional[str] = None,
                 connect_timeout: float = 20.0, write_uuid: Optional[str] = None,
                 quick: bool = False):
        if not _BLEAK_OK:
            raise RuntimeError(f"bleak 不可用: {_BLEAK_IMPORT_ERROR}")
        self._addr = address
        self._target_name = target_name
        self._quick_connect_only = bool(quick)
        self._preferred_write_uuid = (write_uuid or os.environ.get("GL_BLE_WRITE_UUID") or "").lower()
        self._loop = _BleLoop.get()
        self._client: Optional[BleakClient] = None
        self._notify_chars: list = []
        self._write_char = None
        self._write_response = False
        self._gatt_write_chunk: Optional[int] = None
        self._max_write_without_response_size: Optional[int] = None
        self._rx = deque()              # bytes chunks
        self._rx_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._is_open = False
        self._rx_bytes = 0
        self._tx_bytes = 0
        self._notify_count = 0
        self._last_rx_time = 0.0
        self._last_tx_time = 0.0
        self.timeout = 0.5              # pyserial compat; unused for reads here
        self._trace_callback = None       # callable(direction: str, data: bytes, info: dict) or None

        self._connect(connect_timeout)

    def _run_connect(self, coro, connect_timeout: float):
        # 外层只做死锁保险；真正的扫描与建链都有各自更短的有界超时。
        if self._quick_connect_only:
            outer_timeout = max(8.0, connect_timeout * 3 + 4.0)
        else:
            outer_timeout = max(20.0, connect_timeout * 2 + 8.0)
        return self._loop.run(coro, timeout=outer_timeout)

    # ---- connection -----------------------------------------------------
    def _connect(self, connect_timeout: float):
        scan_stop()

        async def _find_device(scan_timeout: Optional[float] = None):
            # 1) Reuse a device handle cached by a recent scan() (e.g. the UI's
            #    device-list scan). Avoids a second slow discovery scan.
            cached = _cache_get(self._addr) if self._addr else None
            if cached is not None:
                return cached
            dev = await _discover_device(
                self._addr,
                self._target_name,
                timeout=(scan_timeout if scan_timeout is not None else connect_timeout),
                allow_name_match=not bool(self._addr),
            )
            if dev is not None and not self._addr:
                self._addr = dev.address
            return dev

        async def _connect_once_unlocked(dev_or_addr, attempt_timeout: float):
            service_filter = {c["service"] for c in _UART_SERVICE_CANDIDATES}
            client = BleakClient(dev_or_addr, services=service_filter,
                                 timeout=max(1.0, float(attempt_timeout or 3.0)))
            # 连接超时也可能在 Windows 栈中留下半打开句柄；先挂到实例上，
            # 上层失败清理才能统一调用 disconnect，而不是等系统自行回收。
            self._client = client
            await asyncio.wait_for(
                client.connect(), timeout=max(1.0, float(attempt_timeout or 3.0))
            )

            # pick transparent service/characteristics
            notify_uuids: list[str] = []
            write_candidates: list[tuple[str, bool, list]] = []
            write_uuid = None
            self._write_response = False
            chosen = None
            svc_uuids = {s.uuid.lower() for s in client.services}
            for cand in _UART_SERVICE_CANDIDATES:
                if cand["service"].lower() in svc_uuids:
                    chosen = cand
                    break
            if chosen:
                for svc in client.services:
                    if svc.uuid.lower() != chosen["service"].lower():
                        continue
                    for ch in svc.characteristics:
                        u = ch.uuid.lower()
                        if u in [x.lower() for x in chosen["notify"]] and "notify" in ch.properties:
                            notify_uuids.append(ch.uuid)
                        if u in [x.lower() for x in chosen["write"]] and (
                                "write" in ch.properties or "write-without-response" in ch.properties):
                            write_candidates.append(
                                (ch.uuid, "write" in ch.properties, list(ch.properties)))
            else:
                for svc in client.services:
                    for ch in svc.characteristics:
                        if "notify" in ch.properties:
                            notify_uuids.append(ch.uuid)
                        if "write" in ch.properties or "write-without-response" in ch.properties:
                            write_candidates.append(
                                (ch.uuid, "write" in ch.properties, list(ch.properties)))

            if write_candidates:
                preferred = self._preferred_write_uuid
                # During OTA a lost GATT Write Command can leave Boot waiting
                # for bytes while the host waits for ACK. Prefer Write Request
                # by default; throughput tuning can opt back into write command
                # with GL_BLE_WRITE_RESPONSE=0 after the link is proven stable.
                prefer_response = _env_bool("GL_BLE_WRITE_RESPONSE", False)
                if preferred:
                    preferred_short = preferred.replace("-", "").lower()
                    for cand_uuid, cand_response, _props in write_candidates:
                        cand_norm = cand_uuid.replace("-", "").lower()
                        if preferred == cand_uuid.lower() or preferred_short in cand_norm:
                            write_uuid = cand_uuid
                            self._write_response = bool(cand_response and prefer_response)
                            break
                    if write_uuid is None:
                        logger.warning(f"[BLE] 指定写特征 {self._preferred_write_uuid} 不存在，使用默认候选")
                if write_uuid is None:
                    with_resp = [c for c in write_candidates if "write" in c[2]]
                    without_resp = [c for c in write_candidates if "write-without-response" in c[2]]
                    if prefer_response and with_resp:
                        write_uuid, _cand_response, _props = with_resp[0]
                        self._write_response = True
                    else:
                        write_uuid, _cand_response, _props = (without_resp[0] if without_resp else write_candidates[0])
                        self._write_response = False if "write-without-response" in _props else _cand_response

            if not notify_uuids or write_uuid is None:
                await client.disconnect()
                raise RuntimeError("未找到可用的 BLE 透传特征 (notify/write)")

            for nu in notify_uuids:
                try:
                    await client.start_notify(nu, self._on_notify)
                except Exception as e:
                    logger.warning(f"[BLE] 订阅 {nu} 失败: {e}")

            self._client = client
            self._notify_chars = notify_uuids
            self._write_char = write_uuid
            try:
                self._max_write_without_response_size = int(
                    getattr(client.services.get_characteristic(write_uuid),
                            "max_write_without_response_size", 0) or 0)
            except Exception:
                self._max_write_without_response_size = None
            self._is_open = True
            logger.info(f"[BLE] 已连接 {self._addr}  write={write_uuid} response={self._write_response} "
                        f"max_wwr={self._max_write_without_response_size} "
                        f"notify={notify_uuids} write_candidates={write_candidates}")

        async def _connect_once(dev_or_addr, attempt_timeout: float):
            # 扫描与建链共用适配器，必须等待后台扫描真正 stop 后再发现服务。
            async with _radio_lock():
                return await _connect_once_unlocked(dev_or_addr, attempt_timeout)

        async def _cleanup_after_failed_connect():
            if self._addr:
                _cache_drop(self._addr)
            try:
                if self._client is not None:
                    await self._client.disconnect()
            except Exception:
                pass
            self._client = None
            self._is_open = False

        async def _do():
            last_err = None
            quick_attempt_timeout = max(1.2, min(float(connect_timeout), 2.0))
            normal_attempt_timeout = max(3.0, min(float(connect_timeout), 8.0))

            # Fast path: when the UI already knows the MAC address, try a cached
            # WinRT device handle or direct WinRT address object before doing a
            # full advertisement scan. This avoids the common 10-20s Windows
            # scan wait when reconnecting to the same E104 module.
            fast_candidates = []
            cached = _cache_get(self._addr) if self._addr else None
            direct = _make_winrt_direct_device(self._addr, self._target_name) if self._addr else None
            # 这台 Windows 适配器在“刚结束扫描”后复用 advertisement 句柄时，
            # 首次 GATT 建链可能固定耗满超时；已知 MAC 的 WinRT 地址对象也是
            # BLEDevice，且实测热重连更快。因此 Windows 优先 direct；没有
            # WinRT 支持的平台才复用真实扫描句柄。
            if direct is not None:
                fast_candidates.append(("direct", direct))
            elif cached is not None:
                fast_candidates.append(("cache", cached))

            for label, candidate in fast_candidates:
                try:
                    logger.info(f"[BLE] 快速连接尝试: {label} {self._addr}")
                    await _connect_once(
                        candidate,
                        quick_attempt_timeout if self._quick_connect_only
                        else normal_attempt_timeout,
                    )
                    self._connect_strategy = label
                    return
                except Exception as e:
                    last_err = e
                    logger.warning(f"[BLE] 快速连接失败({label}): {_exc_text(e)}")
                    await _cleanup_after_failed_connect()

            if self._quick_connect_only:
                # 显式地址只做一次精确扫描，首个目标广播到达即停止；严禁
                # 用同名 E104 兜底，否则现场多板时可能连错设备。
                logger.info(f"[BLE] 精确地址扫描回退: {self._addr}")
                dev = await _find_device(scan_timeout=min(1.5, connect_timeout))
                if dev is None:
                    detail = _exc_text(last_err)
                    raise RuntimeError(
                        f"快速连接失败: {detail or '目标地址在1.5秒内未广播'}"
                    )
                try:
                    await _connect_once(dev, quick_attempt_timeout)
                    self._connect_strategy = "target_scan"
                    return
                except Exception as e:
                    await _cleanup_after_failed_connect()
                    raise RuntimeError(f"扫描到目标但建链失败: {_exc_text(e)}") from e

            dev = await _find_device()
            if dev is None:
                detail = _exc_text(last_err)
                raise RuntimeError(
                    f"未找到 BLE 设备（上电/广播/未被占用？）{(': ' + detail) if detail else ''}"
                )
            try:
                await _connect_once(dev, normal_attempt_timeout)
                self._connect_strategy = "scan"
                return
            except Exception as e:
                await _cleanup_after_failed_connect()
                raise RuntimeError(f"扫描到设备但建链失败: {_exc_text(e)}") from e

        started = time.monotonic()
        self._connect_strategy = "unknown"
        self._run_connect(_do(), connect_timeout)
        self._connect_elapsed_ms = int((time.monotonic() - started) * 1000)

    def _on_notify(self, _char, data: bytearray):
        with self._rx_lock:
            chunk = bytes(data)
            self._rx.append(chunk)
            self._rx_bytes += len(chunk)
            self._notify_count += 1
            self._last_rx_time = time.monotonic()
        self._fire_trace("rx", chunk, notify_count=self._notify_count)

    # ---- pyserial-like surface -----------------------------------------
    @property
    def is_open(self) -> bool:
        client = self._client
        if not self._is_open or client is None:
            return False
        try:
            if not bool(getattr(client, "is_connected", False)):
                self._is_open = False
                return False
        except Exception:
            self._is_open = False
            return False
        return True

    @property
    def in_waiting(self) -> int:
        with self._rx_lock:
            return sum(len(c) for c in self._rx)

    def read(self, size: int = 1) -> bytes:
        out = bytearray()
        with self._rx_lock:
            while self._rx and len(out) < size:
                chunk = self._rx[0]
                need = size - len(out)
                if len(chunk) <= need:
                    out.extend(chunk)
                    self._rx.popleft()
                else:
                    out.extend(chunk[:need])
                    self._rx[0] = chunk[need:]
        return bytes(out)

    def write(self, data: bytes) -> int:
        with self._write_lock:
            return self._write_locked(data)

    def _write_locked(self, data: bytes) -> int:
        if not self.is_open:
            raise RuntimeError("BLE 未连接")
        payload = bytes(data)
        # E104-BT5005A can report MTU-sized writes, but its UART bridge still
        # has finite buffering.  Use a conservative reliable baseline by
        # default; raise GL_BLE_GATT_CHUNK only after OTA completes repeatedly.
        reliable_write = _env_bool("GL_BLE_RELIABLE_WRITE", False)
        default_chunk = 20 if reliable_write else 244
        chunk = self._gatt_write_chunk or _env_int("GL_BLE_GATT_CHUNK", default_chunk, 20, 244)
        if os.environ.get("GL_BLE_GATT_SLICE_DELAY") is None:
            # The BLE module is a UART bridge. 244 bytes need about 21.2 ms to
            # drain at 115200 baud (10 bits/byte), so pace large GATT writes
            # without lowering the 244-byte MTU-sized chunks.
            uart_baud = _env_int(
                "GL_BLE_BRIDGE_UART_BAUD",
                DEFAULT_TRANSPARENT_UART_BAUD,
                9600,
                2000000,
            )
            # Keep the default fast: the module has buffering, and the N32 boot
            # protocol ACK/retry handles an occasional lost packet. If a unit is
            # marginal, raise GL_BLE_GATT_SLICE_GUARD_MS on that PC.
            drain_ratio = _env_float("GL_BLE_GATT_DRAIN_RATIO", 0.18, 0.0, 1.0)
            guard_ms = _env_float("GL_BLE_GATT_SLICE_GUARD_MS", 0.3, 0.0, 20.0)
            slice_delay = min(0.050, (chunk * 10.0 / float(uart_baud) * drain_ratio) + (guard_ms / 1000.0))
        else:
            slice_delay = _env_float(
                "GL_BLE_GATT_SLICE_DELAY",
                0.0,
                0.0,
                0.050,
            )
        trace_chunks = _env_bool("GL_BLE_TRACE_CHUNKS", False)

        async def _write_with_chunk(chunk_size: int):
            total_len = len(payload)
            for i in range(0, total_len, chunk_size):
                if self._client is None or not getattr(self._client, "is_connected", False):
                    self._is_open = False
                    raise RuntimeError("BLE 未连接")
                chunk_data = payload[i:i + chunk_size]
                if trace_chunks:
                    logger.info(f"[BLE] write chunk [{i}:{i+len(chunk_data)}] = {chunk_data.hex().upper()}")
                self._fire_trace(
                    "tx", chunk_data,
                    offset=i, total=total_len, chunk_size=chunk_size,
                    write_response=self._write_response,
                )
                await self._client.write_gatt_char(
                    self._write_char, chunk_data, response=self._write_response)
                if slice_delay > 0 and i + len(chunk_data) < total_len:
                    await asyncio.sleep(slice_delay)

        try:
            self._loop.run(_write_with_chunk(chunk), timeout=10.0)
            self._gatt_write_chunk = chunk
            self._tx_bytes += len(payload)
            self._last_tx_time = time.monotonic()
        except Exception as e:
            if chunk <= 20:
                self._is_open = False
                raise
            logger.warning(f"[BLE] GATT大分片{chunk}B写入失败，回退20B: {e}")
            try:
                self._loop.run(_write_with_chunk(20), timeout=10.0)
                self._gatt_write_chunk = 20
                self._tx_bytes += len(payload)
                self._last_tx_time = time.monotonic()
            except Exception:
                self._is_open = False
                raise
        return len(payload)

    def flush(self):
        return None

    def set_trace_callback(self, cb):
        self._trace_callback = cb

    def _fire_trace(self, direction: str, data: bytes, **extra):
        cb = self._trace_callback
        if cb is None:
            return
        try:
            info = dict(extra)
            info.setdefault("ts", time.time() * 1000)
            cb(direction, bytes(data), info)
        except Exception:
            pass

    def reset_input_buffer(self):
        with self._rx_lock:
            self._rx.clear()

    def reset_output_buffer(self):
        return None

    def close(self):
        self._is_open = False
        client = self._client
        self._client = None
        if client is not None:
            async def _c():
                try:
                    for nu in self._notify_chars:
                        try:
                            await client.stop_notify(nu)
                        except Exception:
                            pass
                    await client.disconnect()
                except Exception:
                    pass
            try:
                self._loop.run(_c(), timeout=10.0)
            except Exception:
                pass
        logger.info(f"[BLE] 已断开 {self._addr}")
