"""真实矩阵合同、三段会话、运行适配器和 Web API 的唯一 Fake 聚焦门。

本门只使用内存 TCF1、Fake DeviceHub、Fake serial_manager 和临时 SQLite。
它证明接口、动作顺序、三段原子入库和失败关闭，不连接真实设备、不写正式
数据库，也不构成 T1/V1/F1。
"""

from __future__ import annotations

import json
from collections import deque
from copy import deepcopy
from typing import Any

import core.device_hub as device_hub
import core.debug_db as debug_db
from core.tof_platform.capture_facts_device_session_service import (
    AF_COMMAND, E9_DISABLE_COMMAND, E9_ENABLE_COMMAND, E9_QUERY_COMMAND,
    EB_COMMAND, build_capture_facts_cc_command,
)
from core.tof_platform.capture_facts_wire import encode_capture_facts_record
from core.tof_platform.capture_matrix_capture_session_adapter import (
    MATRIX_DEVICE_AUTHORIZATION_CONFIRMATION,
    CaptureMatrixCaptureSessionAdapter,
)
from core.tof_platform.capture_matrix_runtime_adapters import (
    POSITION_MAPPED, DeviceHubRotaryReflectanceAdapter,
    DeviceHubSlipwayMotionAdapter,
)
from core.tof_platform.capture_matrix_session_service import (
    CAPTURE_MATRIX_SESSION_CONFIRMATION, plan_capture_matrix_session,
    run_capture_matrix_session, simulate_capture_matrix_session,
)
from tests.test_tof_platform_capture_facts_workbench_gate import (
    _synthetic_request,
)
from tests.test_tof_platform_slipway_capture_dry_run_service import _request
from web_api import tof_platform_api
from web_api.base import WebApi


def _ack(command: int, state: int) -> bytes:
    return b"\xAA\xEE" + bytes((command,)) + bytes(4) + bytes((state,)) + b"\xBB\xFF"


def _response(
    frame: bytes, records: dict[tuple[int, int], bytes],
    timeout_keys: set[tuple[int, int]], capture_enabled: bool,
) -> tuple[bytes, bool]:
    if frame == AF_COMMAND:
        return _ack(0xAF, 0), capture_enabled
    if frame == E9_ENABLE_COMMAND:
        return _ack(0xE9, 1), True
    if frame == E9_DISABLE_COMMAND:
        return _ack(0xE9, 0), False
    if frame == E9_QUERY_COMMAND:
        return _ack(0xE9, int(capture_enabled)), capture_enabled
    if frame == EB_COMMAND:
        return _ack(0xEB, 0), capture_enabled
    if len(frame) == 10 and frame[:3] == b"\xAA\xEE\xCC":
        stage = frame[3]
        request_id = int.from_bytes(frame[4:8], "big")
        assert frame == build_capture_facts_cc_command(stage, request_id)
        assert capture_enabled is True
        key = (request_id, stage)
        return (b"" if key in timeout_keys else records[key]), capture_enabled
    raise AssertionError(f"合同外设备命令: {frame.hex(' ')}")


class FakeTransport:
    def __init__(
        self, records: dict[tuple[int, int], bytes],
        *, timeout_keys: set[tuple[int, int]] | None = None,
    ) -> None:
        self.records = records
        self.timeout_keys = timeout_keys or set()
        self.writes: list[bytes] = []
        self.reads: deque[bytes] = deque()
        self.capture_enabled = False

    def write(self, data: bytes) -> int:
        frame = bytes(data)
        self.writes.append(frame)
        response, self.capture_enabled = _response(
            frame, self.records, self.timeout_keys, self.capture_enabled
        )
        if response:
            self.reads.append(response)
        return len(frame)

    def read(self, max_bytes: int, timeout_ms: int) -> bytes:
        del timeout_ms
        if not self.reads:
            return b""
        data = self.reads.popleft()
        if len(data) > max_bytes:
            self.reads.appendleft(data[max_bytes:])
            return data[:max_bytes]
        return data


class FakeSerialManager:
    """唯一串口管理器；响应通过唯一回调送给 API transport。"""

    def __init__(self, records: dict[tuple[int, int], bytes]) -> None:
        self.records = records
        self.timeout_keys: set[tuple[int, int]] = set()
        self.writes: list[bytes] = []
        self.callbacks: list[Any] = []
        self.capture_enabled = False
        self.reset_count = 0
        self._raw_debug_exclusive: object = "ORIGINAL"

    def is_connected(self) -> bool:
        return True

    def on_data(self, callback: Any) -> None:
        self.callbacks.append(callback)

    def off_data(self, callback: Any) -> None:
        self.callbacks.remove(callback)

    def reset_input_buffer(self) -> None:
        self.reset_count += 1

    def write(self, data: bytes) -> bool:
        frame = bytes(data)
        self.writes.append(frame)
        response, self.capture_enabled = _response(
            frame, self.records, self.timeout_keys, self.capture_enabled
        )
        if response:
            for callback in tuple(self.callbacks):
                callback(response)
        return True


class FakeSlipwayController:
    def __init__(self) -> None:
        self.is_connected = True
        self.calls: list[tuple[str, object | None]] = []
        self.position = 0.0
        self.disconnect_count = 0

    def move_to(self, target_mm: float) -> bool:
        self.calls.append(("move_to", target_mm))
        self.position = float(target_mm) - 0.25
        return True

    def get_position(self) -> float:
        self.calls.append(("get_position", None))
        return self.position

    def stop(self) -> bool:
        self.calls.append(("stop", None))
        return True

    def disconnect(self) -> None:
        self.disconnect_count += 1


class FakeRotaryController:
    REFLECTANCE_POSITIONS = {"10%": 1_250_000, "90%": 6_250_000}

    def __init__(self) -> None:
        self.is_connected = True
        self.calls: list[tuple[str, object | None]] = []
        self.pulse = 0
        self.disconnect_count = 0

    def move_to_reflectance(self, label: str) -> bool:
        self.calls.append(("move_to_reflectance", label))
        self.pulse = self.REFLECTANCE_POSITIONS[label]
        return True

    def get_position(self) -> int:
        self.calls.append(("get_position", None))
        return self.pulse

    def get_reflectance_from_position(self, pulse: int) -> str:
        self.calls.append(("get_reflectance_from_position", pulse))
        return min(
            self.REFLECTANCE_POSITIONS,
            key=lambda label: abs(self.REFLECTANCE_POSITIONS[label] - pulse),
        )

    def stop(self) -> bool:
        self.calls.append(("stop", None))
        return True

    def disconnect(self) -> None:
        self.disconnect_count += 1


class FakeHub:
    def __init__(self) -> None:
        self.slipway = FakeSlipwayController()
        self.rotary = FakeRotaryController()


def _dry_request(
    *, positions: list[int], reflectances: list[int], repeats: int = 1,
) -> dict[str, object]:
    request = _request()
    request["capture_matrix"] = {
        "positions_mm": positions,
        "reflectances_percent": reflectances,
        "repeats": repeats,
    }
    request["metadata_prefix_layout"] = (
        "FREQ_CONTROL_AND_ACCUMULATION"
    )
    return request


def _device_authorization() -> dict[str, object]:
    return {
        "allow_device": True, "allow_command": True,
        "allow_capture": True,
        "confirmation": MATRIX_DEVICE_AUTHORIZATION_CONFIRMATION,
    }


def _wrapper(
    request: dict[str, object], plan: dict[str, object],
    *, include_device_authorization: bool = True,
) -> dict[str, object]:
    groups = plan["truth_groups"]
    assert isinstance(groups, list)
    result: dict[str, object] = {
        "schema_version": 1,
        "dry_run_request": deepcopy(request),
        "resume_group_index": 0,
        "motion_timeout_ms": 30_000,
        "reflectance_timeout_ms": 30_000,
        "position_tolerance_mm": 1.0,
        "authorization": {
            "allow_device": True, "allow_command": True,
            "allow_capture": True, "allow_slipway": True,
            "confirmation": CAPTURE_MATRIX_SESSION_CONFIRMATION,
        },
        "simulation_actuals": None,
        "capture_session_template": {
            "schema_version": 1,
            "profile_snapshot_json": request["profile_snapshot_json"],
            "expected_profile_sha256": request["expected_profile_sha256"],
            "expected_profile_crc32": request["expected_profile_crc32"],
            "expected_profile_version": request["expected_profile_version"],
            "version_chain": deepcopy(request["version_chain_candidate"]),
            "ack_timeout_ms": 100,
            "stage_timeout_ms": 100,
        },
        "group_facts": [
            {
                "truth_group_id": group["truth_group_id"],
                "repeat_id": group["repeat_id"],
                # 显式真值故意不等于计划位置和滑台回读。
                "truth_mm": int(group["planned_position_mm"]) - 2,
                "temperature_millic": 25_000,
                "truth_source": "LASER_TRACKER_CONFIRMED",
                "temperature_source": "CHAMBER_SENSOR_CONFIRMED",
            }
            for group in groups
        ],
    }
    if include_device_authorization:
        result["device_session_authorization"] = _device_authorization()
    return result


def _records(plan: dict[str, object]) -> dict[tuple[int, int], bytes]:
    base = _synthetic_request()
    observations = base["synthetic_observations"]
    assert isinstance(observations, dict)
    result: dict[tuple[int, int], bytes] = {}
    for group in plan["truth_groups"]:
        request_id = int(group["expected_request_id"])
        for stage_id, stage_name in enumerate(("S0", "S1", "S2")):
            observation = deepcopy(observations[stage_name])
            observation["request_id"] = request_id
            observation["capture_sequence"] = int(
                group["stages"][stage_id]["capture_sequence"]
            )
            observation["temperature_mdeg_c"] = 25_000
            result[(request_id, stage_id)] = encode_capture_facts_record(
                observation
            )
    return result


def _adapters(hub: FakeHub, transport: FakeTransport):
    return (
        DeviceHubSlipwayMotionAdapter(hub),
        DeviceHubRotaryReflectanceAdapter(hub),
        CaptureMatrixCaptureSessionAdapter(transport),
    )


def _simulation_request(
    request: dict[str, object], plan: dict[str, object]
) -> dict[str, object]:
    wrapper = _wrapper(request, plan)
    wrapper["authorization"] = None
    wrapper["simulation_actuals"] = [
        {
            "truth_group_id": group["truth_group_id"],
            "actual_position_mm": group["planned_position_mm"],
            "actual_reflectance_percent": group["planned_reflectance_percent"],
            "capture_result": {
                "success": True,
                "records": [
                    {"stage_id": stage, "stage_name": f"S{stage}",
                     "accepted": True}
                    for stage in (0, 1, 2)
                ],
            },
        }
        for group in plan["truth_groups"]
    ]
    return wrapper


def test_capture_matrix_production_focused_gate(monkeypatch, tmp_path) -> None:
    # 计划和显式合成路径仍保持零设备动作与不可发布。
    dry = _dry_request(positions=[10_000, 20_000], reflectances=[10])
    plan = plan_capture_matrix_session(dry)
    assert plan["success"] is True
    assert plan["group_count"] == 2
    request_ids = {g["expected_request_id"] for g in plan["truth_groups"]}
    assert len(request_ids) == 2 and 0 not in request_ids
    simulated = simulate_capture_matrix_session(_simulation_request(dry, plan))
    assert simulated["success"] is True
    assert simulated["command_sent"] is False
    assert simulated["slipway_moved"] is False
    assert all(not group["trainable"] for group in simulated["group_results"])

    # 缺逐组温度事实时，转靶、滑台、串口和 stop 均为零动作。
    missing = _wrapper(dry, plan)
    missing["group_facts"][0].pop("temperature_millic")
    missing_hub = FakeHub()
    missing_transport = FakeTransport(_records(plan))
    missing_result = run_capture_matrix_session(
        missing, *_adapters(missing_hub, missing_transport)
    )
    assert missing_result["status"] == "STOPPED_BEFORE_ACTION"
    assert missing_transport.writes == []
    assert missing_hub.slipway.calls == []
    assert missing_hub.rotary.calls == []

    # 50% 不在正式物理档位表中，必须在第一条运动命令前拒绝。
    unsupported_dry = _dry_request(positions=[10_000], reflectances=[10, 50])
    unsupported_plan = plan_capture_matrix_session(unsupported_dry)
    unsupported = _wrapper(unsupported_dry, unsupported_plan)
    unsupported_hub = FakeHub()
    unsupported_transport = FakeTransport(_records(unsupported_plan))
    unsupported_result = run_capture_matrix_session(
        unsupported, *_adapters(unsupported_hub, unsupported_transport)
    )
    assert unsupported_result["failure"]["code"] == (
        "UNSUPPORTED_REFLECTANCE_TARGET"
    )
    assert unsupported_transport.writes == []
    assert unsupported_hub.slipway.calls == []
    assert unsupported_hub.rotary.calls == []

    # 完整 Fake 物理请求逐组严格 S0/S1/S2，三类距离事实互不冒充。
    complete_hub = FakeHub()
    complete_transport = FakeTransport(_records(plan))
    complete = run_capture_matrix_session(
        _wrapper(dry, plan), *_adapters(complete_hub, complete_transport)
    )
    assert complete["success"] is True
    assert complete["completed_group_count"] == 2
    assert complete["command_sent"] is True
    assert complete["capture_started"] is True
    assert complete["production_database_written"] is False
    assert complete["flash_written"] is False
    for group in complete["group_results"]:
        assert [r["stage_name"] for r in group["capture_result"]["records"]] == [
            "S0", "S1", "S2"
        ]
        fact = group["actual_reflectance_fact"]
        assert fact["source"] == POSITION_MAPPED
        assert fact["physical_feedback"] == "ROTARY_PULSE"
        assert fact["optical_feedback"] is False
        context = group["capture_result"]["matrix_group_context"]
        assert len({
            context["planned_position_mm"], context["actual_position_mm"],
            context["truth_mm"],
        }) == 3
        assert group["trainable"] is False
    assert complete_hub.slipway.disconnect_count == 0
    assert complete_hub.rotary.disconnect_count == 0

    # 第二组 S1 超时后停止后续组并返回第二组恢复游标。
    failure_dry = _dry_request(
        positions=[10_000, 20_000, 30_000], reflectances=[10]
    )
    failure_plan = plan_capture_matrix_session(failure_dry)
    second_id = int(failure_plan["truth_groups"][1]["expected_request_id"])
    failure_transport = FakeTransport(
        _records(failure_plan), timeout_keys={(second_id, 1)}
    )
    failure_hub = FakeHub()
    failed = run_capture_matrix_session(
        _wrapper(failure_dry, failure_plan),
        *_adapters(failure_hub, failure_transport),
    )
    assert failed["success"] is False
    assert failed["completed_group_count"] == 1
    assert failed["resume"] == {"available": True, "group_index": 1}
    assert len([c for c in failure_hub.slipway.calls if c[0] == "move_to"]) == 2
    third_id = int(failure_plan["truth_groups"][2]["expected_request_id"])
    assert not any(
        len(frame) == 10 and frame[:3] == b"\xAA\xEE\xCC"
        and int.from_bytes(frame[4:8], "big") == third_id
        for frame in failure_transport.writes
    )

    # Web API 使用同一个 serial_manager、同一个回调，并在结束后恢复独占状态。
    api_hub = FakeHub()
    api_manager = FakeSerialManager(_records(plan))
    monkeypatch.setattr(device_hub, "get_device_hub", lambda: api_hub)
    monkeypatch.setattr(
        tof_platform_api, "_capture_facts_serial_manager",
        lambda: api_manager,
    )
    api_request = _wrapper(
        dry, plan, include_device_authorization=False
    )
    monkeypatch.setattr(debug_db, "_DB_PATH", tmp_path / "tof_focus.db")
    monkeypatch.setattr(debug_db, "_SCHEMA_INITED", False)
    monkeypatch.setattr(debug_db, "_ACTIVE_SESSION_ID", None)
    debug_session_id = int(
        debug_db.session_start("tof-capture-focus")["session_id"]
    )
    api_request["debug_session_id"] = debug_session_id
    api_request["authorization"]["allow_database_write"] = True
    api_result = tof_platform_api.tof_platform_run_capture_matrix_session(
        None, json.dumps(api_request)
    )
    assert api_result["success"] is True
    assert api_result["device_connected"] is True
    assert api_result["command_sent"] is True
    assert api_result["capture_started"] is True
    assert api_result["production_database_written"] is True
    assert all(
        group["database_write"]["production_database_written"] is True
        for group in api_result["group_results"]
    )
    snapshots = debug_db.query_range_snapshots(
        {"session_id": debug_session_id}, 100, 0, True
    )
    assert snapshots["success"] is True
    assert snapshots["total"] == 6
    grouped_stages: dict[str, set[int]] = {}
    for row in snapshots["items"]:
        assert row["record_type"] == "slipway_aaee"
        assert row["source_tab"] == "slipway"
        assert row["wave_format"] == "u16be_b64"
        assert row["wave_b64"]
        grouped_stages.setdefault(str(row["user_tag"]), set()).add(
            int(row["force_stage"])
        )
    assert len(grouped_stages) == 2
    assert all(stages == {0, 1, 2} for stages in grouped_stages.values())
    assert api_manager.callbacks == []
    assert api_manager._raw_debug_exclusive == "ORIGINAL"
    assert api_hub.slipway.disconnect_count == 0
    assert api_hub.rotary.disconnect_count == 0
    assert hasattr(WebApi, "tof_platform_run_capture_matrix_session")
