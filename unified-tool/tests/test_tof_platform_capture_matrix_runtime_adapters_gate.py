from __future__ import annotations

import asyncio

import pytest

from core.tof_platform.capture_matrix_runtime_adapters import (
    POSITION_MAPPED,
    CaptureMatrixRuntimeAdapterError,
    DeviceHubRotaryReflectanceAdapter,
    DeviceHubSlipwayMotionAdapter,
)
from core.tof_platform.capture_matrix_session_service import (
    REFLECTANCE_DEVICE_CONTROLLED,
)


class FakeSlipwayController:
    def __init__(self, *, connected: bool = True, position_mm: float = 1234.5) -> None:
        self.is_connected = connected
        self.position_mm = position_mm
        self.calls: list[tuple[str, object | None]] = []
        self.disconnect_count = 0

    async def move_to(self, target_mm: float) -> bool:
        self.calls.append(("move_to", target_mm))
        return True

    async def get_position(self) -> float:
        self.calls.append(("get_position", None))
        return self.position_mm

    async def stop(self) -> bool:
        self.calls.append(("stop", None))
        return True

    async def disconnect(self) -> None:
        self.disconnect_count += 1


class SlowSlipwayController(FakeSlipwayController):
    async def move_to(self, target_mm: float) -> bool:
        self.calls.append(("move_to", target_mm))
        await asyncio.sleep(0.05)
        return True


class FakeRotaryController:
    POSITIONS = {"10%": 1250000, "20%": 1875000}

    def __init__(self, *, connected: bool = True, pulse: float = 1250000) -> None:
        self.is_connected = connected
        self.pulse = pulse
        self.calls: list[tuple[str, object | None]] = []
        self.disconnect_count = 0

    async def move_to_reflectance(self, label: str) -> bool:
        self.calls.append(("move_to_reflectance", label))
        return label in self.POSITIONS

    async def get_position(self) -> float:
        self.calls.append(("get_position", None))
        return self.pulse

    def get_reflectance_from_position(self, pulse: int) -> str:
        self.calls.append(("get_reflectance_from_position", pulse))
        for label, expected in self.POSITIONS.items():
            if abs(pulse - expected) < 50000:
                return label
        return "未知"

    async def stop(self) -> bool:
        self.calls.append(("stop", None))
        return True

    async def disconnect(self) -> None:
        self.disconnect_count += 1


class FakeHub:
    def __init__(self, slipway: object, rotary: object) -> None:
        self.slipway = slipway
        self.rotary = rotary


class CountingProvider:
    def __init__(self, hub: FakeHub) -> None:
        self.hub = hub
        self.call_count = 0

    def __call__(self) -> FakeHub:
        self.call_count += 1
        return self.hub


def test_import_and_construction_have_zero_device_actions() -> None:
    slipway = FakeSlipwayController()
    rotary = FakeRotaryController()
    provider = CountingProvider(FakeHub(slipway, rotary))

    DeviceHubSlipwayMotionAdapter(provider)
    DeviceHubRotaryReflectanceAdapter(provider)

    assert provider.call_count == 0
    assert slipway.calls == []
    assert rotary.calls == []


def test_unconnected_controller_fails_closed_before_motion() -> None:
    slipway = FakeSlipwayController(connected=False)
    adapter = DeviceHubSlipwayMotionAdapter(
        CountingProvider(FakeHub(slipway, FakeRotaryController()))
    )

    assert adapter.is_connected() is False
    with pytest.raises(CaptureMatrixRuntimeAdapterError) as caught:
        adapter.move_absolute_mm(100.0)

    assert caught.value.code == "CONTROLLER_NOT_CONNECTED"
    assert slipway.calls == []


def test_actuals_come_from_physical_reads_and_rotary_is_position_mapped() -> None:
    slipway = FakeSlipwayController(position_mm=998.25)
    rotary = FakeRotaryController(pulse=1250000)
    hub = FakeHub(slipway, rotary)
    slipway_adapter = DeviceHubSlipwayMotionAdapter(hub)
    rotary_adapter = DeviceHubRotaryReflectanceAdapter(hub)

    assert slipway_adapter.move_absolute_mm(1000.0) is True
    assert slipway_adapter.wait_stable(1000) is True
    assert slipway_adapter.read_actual_position_mm() == 998.25
    assert ("get_position", None) in slipway.calls

    assert rotary_adapter.capability() == REFLECTANCE_DEVICE_CONTROLLED
    assert rotary_adapter.actual_semantics == POSITION_MAPPED
    assert rotary_adapter.optical_feedback is False
    assert rotary_adapter.set_target_percent(10.0) is True
    assert rotary_adapter.wait_stable(1000) is True
    assert rotary_adapter.read_or_confirm_actual_percent() == 10.0
    assert ("get_position", None) in rotary.calls
    assert rotary_adapter.last_actual_fact() == {
        "source": POSITION_MAPPED,
        "physical_feedback": "ROTARY_PULSE",
        "optical_feedback": False,
        "pulse": 1250000.0,
        "mapped_label": "10%",
        "actual_percent": 10.0,
        "target_percent": 10.0,
    }


def test_cleanup_never_disconnects_user_owned_shared_connection() -> None:
    slipway = FakeSlipwayController()
    rotary = FakeRotaryController()
    hub = FakeHub(slipway, rotary)
    slipway_adapter = DeviceHubSlipwayMotionAdapter(hub)
    rotary_adapter = DeviceHubRotaryReflectanceAdapter(hub)

    slipway_adapter.move_absolute_mm(10.0)
    rotary_adapter.set_target_percent(10.0)
    assert slipway_adapter.cleanup() is True
    assert rotary_adapter.cleanup() is True

    assert slipway.disconnect_count == 0
    assert rotary.disconnect_count == 0
    assert ("stop", None) not in slipway.calls
    assert ("stop", None) not in rotary.calls


def test_async_timeout_fails_closed_with_stable_code() -> None:
    slow = SlowSlipwayController()
    adapter = DeviceHubSlipwayMotionAdapter(
        FakeHub(slow, FakeRotaryController()), operation_timeout_ms=10
    )

    with pytest.raises(CaptureMatrixRuntimeAdapterError) as caught:
        adapter.move_absolute_mm(100.0)

    assert caught.value.code == "DEVICE_OPERATION_TIMEOUT"
    assert adapter.wait_stable(1000) is False


def test_running_event_loop_fails_instead_of_deadlocking() -> None:
    slipway = FakeSlipwayController()
    adapter = DeviceHubSlipwayMotionAdapter(
        FakeHub(slipway, FakeRotaryController())
    )

    async def invoke_sync_adapter() -> str:
        with pytest.raises(CaptureMatrixRuntimeAdapterError) as caught:
            adapter.move_absolute_mm(50.0)
        return caught.value.code

    assert asyncio.run(invoke_sync_adapter()) == "ASYNC_CONTEXT_UNSUPPORTED"
    assert adapter.wait_stable(1000) is False
