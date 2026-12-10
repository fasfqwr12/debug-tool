"""CaptureFacts 真实设备会话的纯内存协议与失败关闭聚焦门。

本文件只注入 FakeTransport，并复用既有工作台的合成上下文与 TCF1 编码器。
FakeTransport 不导入串口实现，也不连接设备、数据库或网络；测试结果只能证明
设备会话控制、混合流解析和严格三段汇合，不能充当 T1/V1/F1 证据。
"""

from __future__ import annotations

import base64
import copy
import json
import threading
import time
from collections.abc import Callable, Mapping
from importlib import import_module
from pathlib import Path
from queue import Empty, Queue
from typing import Any

import pytest

from core.tof_platform.capture_facts_wire import encode_capture_facts_record
from core.tof_platform.capture_facts_workbench_service import (
    run_capture_facts_workbench_request,
)
from tests.test_tof_platform_capture_facts_workbench_gate import (
    CONTEXT_FIELDS,
    _synthetic_request,
)
from web_api import WebApi
from web_api import tof_platform_api


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEVICE_SESSION_MODULE = (
    "core.tof_platform.capture_facts_device_session_service"
)
DEVICE_SESSION_PLAN_PROVIDER = "plan_capture_facts_device_session"
DEVICE_SESSION_RUN_PROVIDER = "run_capture_facts_device_session"
AUTHORIZATION_CONFIRMATION = "AUTHORIZE_CAPTURE_FACTS_DEVICE_SESSION"

AF = bytes.fromhex("AA EE AF 00 00 00 00 00 BB FF")
E9_ENABLE = bytes.fromhex("AA EE E9 01 00 00 00 00 BB FF")
E9_DISABLE = bytes.fromhex("AA EE E9 00 00 00 00 00 BB FF")
E9_QUERY = bytes.fromhex("AA EE E9 02 00 00 00 00 BB FF")
EB = bytes.fromhex("AA EE EB 00 00 00 00 00 BB FF")
_OLD_STREAM_NOISE = b"\x13legacy-TC\x00" + bytes.fromhex(
    "AA EE A3 00 00 00 00 7F BB FF"
)
_CHUNK_PATTERN = (1, 2, 7, 3, 11, 4, 19, 5, 31)
_MISSING = object()


def _ack(command: int, state: int) -> bytes:
    """构造冻结的十字节 ACK；CC 刻意没有对应 ACK。"""

    return b"\xAA\xEE" + bytes((command,)) + bytes(4) + bytes((state,)) + b"\xBB\xFF"


def _cc(stage: int, request_id: int) -> bytes:
    """构造 AA EE CC stage request_id_be32 BB FF。"""

    return (
        b"\xAA\xEE\xCC"
        + bytes((stage,))
        + int(request_id).to_bytes(4, "big")
        + b"\xBB\xFF"
    )


def _split_arbitrarily(payload: bytes) -> tuple[bytes, ...]:
    """让 ACK、噪声、TCF1 magic/header/payload/CRC 均可能跨块。"""

    chunks: list[bytes] = []
    offset = 0
    pattern_index = 0
    while offset < len(payload):
        size = _CHUNK_PATTERN[pattern_index % len(_CHUNK_PATTERN)]
        chunks.append(payload[offset : offset + size])
        offset += size
        pattern_index += 1
    return tuple(chunks)


class FakeTransport:
    """只在内存中按写入命令脚本化回送同步或异步任意分块流。"""

    def __init__(
        self,
        records: Mapping[int, bytes],
        *,
        delivery: str = "sync",
        timeout_stage: int | None = None,
    ) -> None:
        if delivery not in {"sync", "async"}:
            raise ValueError("delivery 必须是 sync 或 async")
        self.records = {int(stage): bytes(record) for stage, record in records.items()}
        self.delivery = delivery
        self.timeout_stage = timeout_stage
        self.writes: list[bytes] = []
        self.closed = False
        self.capture_enabled = False
        self._callbacks: list[Callable[[bytes], None]] = []
        self._queued: Queue[bytes] = Queue()
        self._workers: list[threading.Thread] = []

    def is_connected(self) -> bool:
        return not self.closed

    def on_data(self, callback: Callable[[bytes], None]) -> None:
        self._callbacks.append(callback)

    def off_data(self, callback: Callable[[bytes], None]) -> None:
        self._callbacks = [item for item in self._callbacks if item is not callback]

    def reset_input_buffer(self) -> None:
        """真实实现可在首条命令前清缓存；Fake 此时尚无待收字节。"""

    def flush(self) -> None:
        """兼容常见串口 transport；Fake 没有系统缓冲区。"""

    def write(self, data: bytes | bytearray | memoryview) -> int:
        frame = bytes(data)
        self.writes.append(frame)
        response = self._response_for(frame)
        if response:
            chunks = _split_arbitrarily(response)
            if self.delivery == "sync":
                self._deliver(chunks)
            else:
                worker = threading.Thread(
                    target=self._deliver_async,
                    args=(chunks,),
                    daemon=True,
                )
                self._workers.append(worker)
                worker.start()
        return len(frame)

    def read_chunk(self, timeout_ms: int = 0) -> bytes:
        timeout_seconds = max(0, int(timeout_ms)) / 1000.0
        try:
            return self._queued.get(timeout=timeout_seconds)
        except Empty:
            return b""

    def read(self, _size: int = 4096, timeout_ms: int = 0) -> bytes:
        return self.read_chunk(timeout_ms)

    def close(self) -> None:
        self.closed = True
        for worker in self._workers:
            if worker is not threading.current_thread():
                worker.join(timeout=0.2)

    def _deliver_async(self, chunks: tuple[bytes, ...]) -> None:
        # 只让出一个调度轮次，避免用长 sleep 人为吃掉阶段超时预算。
        time.sleep(0.001)
        self._deliver(chunks)

    def _deliver(self, chunks: tuple[bytes, ...]) -> None:
        for chunk in chunks:
            callbacks = tuple(self._callbacks)
            if callbacks:
                for callback in callbacks:
                    callback(chunk)
            else:
                self._queued.put(chunk)

    def _response_for(self, frame: bytes) -> bytes:
        if frame == AF:
            return _OLD_STREAM_NOISE + _ack(0xAF, 0)
        if len(frame) == 10 and frame[:3] == b"\xAA\xEE\xE9":
            mode = frame[3]
            expected = {0: E9_DISABLE, 1: E9_ENABLE, 2: E9_QUERY}.get(mode)
            assert expected is not None and frame == expected, (
                "E9 必须是冻结的 enable/disable/query 十字节命令"
            )
            if mode == 1:
                self.capture_enabled = True
            elif mode == 0:
                self.capture_enabled = False
            return _OLD_STREAM_NOISE + _ack(0xE9, int(self.capture_enabled))
        if len(frame) == 10 and frame[:3] == b"\xAA\xEE\xCC":
            stage = frame[3]
            request_id = int.from_bytes(frame[4:8], "big")
            assert frame == _cc(stage, request_id), (
                "CC 必须是 stage + request_id_be32 的冻结十字节命令"
            )
            assert self.capture_enabled, "E9 enable 成功前不得发送 CC"
            if stage == self.timeout_stage:
                return _OLD_STREAM_NOISE
            record = self.records.get(stage)
            assert record is not None, f"测试脚本没有 S{stage} TCF1"
            # CC 不回十字节 ACK，只在同一混合接收流中给出噪声和 TCF1。
            return _OLD_STREAM_NOISE + record
        if frame == EB:
            return _OLD_STREAM_NOISE + _ack(0xEB, 0)
        raise AssertionError(f"设备会话发送了合同外命令: {frame.hex(' ')}")


def _authorized() -> dict[str, object]:
    return {
        "allow_device": True,
        "allow_command": True,
        "allow_capture": True,
        "confirmation": AUTHORIZATION_CONFIRMATION,
    }


def _device_request(
    authorization: object = _MISSING,
) -> tuple[dict[str, object], dict[str, dict[str, object]]]:
    fixture = _synthetic_request()
    request = {
        name: copy.deepcopy(fixture[name])
        for name in CONTEXT_FIELDS
    }
    capture_plan = request["capture_plan"]
    assert isinstance(capture_plan, dict)
    # 设备会话只接受物理数据角色；本夹具仍仅是 DIAGNOSTIC 控制证据。
    capture_plan["dataset_role"] = "DIAGNOSTIC"
    request["ack_timeout_ms"] = 100
    request["stage_timeout_ms"] = 100
    if authorization is not _MISSING:
        request["authorization"] = copy.deepcopy(authorization)
    expected_fields = set(CONTEXT_FIELDS) | {"ack_timeout_ms", "stage_timeout_ms"}
    if authorization is not _MISSING:
        expected_fields.add("authorization")
    assert set(request) == expected_fields
    observations = copy.deepcopy(fixture["synthetic_observations"])
    assert isinstance(observations, dict)
    return request, observations


def _encoded_records(
    observations: Mapping[str, Mapping[str, object]],
) -> dict[int, bytes]:
    return {
        stage: encode_capture_facts_record(observations[f"S{stage}"])
        for stage in range(3)
    }


def _run_device_session(
    request: Mapping[str, object], transport: FakeTransport
) -> dict[str, Any]:
    module = import_module(DEVICE_SESSION_MODULE)
    provider = getattr(module, DEVICE_SESSION_RUN_PROVIDER)
    assert callable(provider)
    result = provider(
        json.dumps(request, ensure_ascii=False, separators=(",", ":")),
        transport=transport,
    )
    assert isinstance(result, dict)
    return result


def _plan_device_session(request: Mapping[str, object]) -> dict[str, Any]:
    module = import_module(DEVICE_SESSION_MODULE)
    provider = getattr(module, DEVICE_SESSION_PLAN_PROVIDER)
    assert callable(provider)
    result = provider(
        json.dumps(request, ensure_ascii=False, separators=(",", ":"))
    )
    assert isinstance(result, dict)
    return result


def _essential_writes(writes: list[bytes]) -> list[bytes]:
    """E9 query 可用于状态确认，但不得改变核心事务顺序。"""

    allowed = {AF, E9_ENABLE, E9_DISABLE, E9_QUERY, EB}
    for frame in writes:
        if frame[:3] != b"\xAA\xEE\xCC":
            assert frame in allowed
        assert len(frame) == 10
    return [frame for frame in writes if frame != E9_QUERY]


def _assert_blocked(response: Mapping[str, object], marker: str) -> None:
    assert response.get("success") is False
    assert response.get("capture_facts") is None
    issues = response.get("issues")
    assert isinstance(issues, list) and issues
    rendered = " ".join(str(item) for item in issues).upper()
    assert marker.upper() in rendered


def _assert_failure_cleanup(transport: FakeTransport) -> None:
    writes = _essential_writes(transport.writes)
    assert E9_DISABLE in writes
    assert writes[-1] == EB
    assert writes.index(E9_DISABLE) < writes.index(EB)
    assert transport.capture_enabled is False


@pytest.mark.parametrize(
    "authorization",
    (
        _MISSING,
        {
            "allow_device": False,
            "allow_command": False,
            "allow_capture": False,
            "confirmation": "",
        },
        {
            "allow_device": True,
            "allow_command": True,
            "allow_capture": False,
            "confirmation": AUTHORIZATION_CONFIRMATION,
        },
        {
            "allow_device": True,
            "allow_command": True,
            "allow_capture": True,
            "confirmation": "AUTHORIZE_SOMETHING_ELSE",
        },
        {
            "allow_device": True,
            "allow_command": True,
            "confirmation": AUTHORIZATION_CONFIRMATION,
        },
        {
            "allow_device": True,
            "allow_command": True,
            "allow_capture": True,
            "confirmation": AUTHORIZATION_CONFIRMATION,
            "operator": "not-in-frozen-contract",
        },
        {
            "allow_device": 1,
            "allow_command": True,
            "allow_capture": True,
            "confirmation": AUTHORIZATION_CONFIRMATION,
        },
    ),
    ids=(
        "authorization-omitted",
        "all-false",
        "partial",
        "wrong-confirmation",
        "authorization-field-missing",
        "authorization-field-extra",
        "authorization-bool-not-exact",
    ),
)
def test_unauthorized_execute_performs_zero_transport_writes(
    authorization: object,
) -> None:
    request, observations = _device_request(authorization)
    transport = FakeTransport(_encoded_records(observations))

    response = _run_device_session(request, transport)

    _assert_blocked(response, "AUTH")
    assert transport.writes == []
    assert transport.capture_enabled is False


@pytest.mark.parametrize("mutation", ("missing-timeout", "unknown-field"))
def test_non_frozen_top_level_request_shape_performs_zero_writes(
    mutation: str,
) -> None:
    request, observations = _device_request(_authorized())
    if mutation == "missing-timeout":
        del request["stage_timeout_ms"]
    else:
        request["serial_port"] = "COM-must-not-be-opened"
    transport = FakeTransport(_encoded_records(observations))

    response = _run_device_session(request, transport)

    _assert_blocked(response, "FIELD")
    assert transport.writes == []
    assert transport.capture_enabled is False


@pytest.mark.parametrize(
    "authorization",
    (
        _MISSING,
        {
            "allow_device": False,
            "allow_command": False,
            "allow_capture": False,
            "confirmation": "",
        },
    ),
    ids=("authorization-omitted", "all-false"),
)
def test_read_only_plan_accepts_absent_or_false_authorization_without_writes(
    authorization: object,
) -> None:
    request, observations = _device_request(authorization)
    transport = FakeTransport(_encoded_records(observations))

    response = _plan_device_session(request)

    assert response["success"] is True
    assert response["status"] == "PLAN_READY_READ_ONLY"
    assert response["safety"]["read_only"] is True
    assert response["safety"]["zero_write"] is True
    assert response["safety"]["device_write_attempted"] is False
    assert response["safety"]["capture_started"] is False
    assert [item["name"] for item in response["commands"]] == [
        "AF",
        "E9_ENABLE",
        "CC_S0",
        "CC_S1",
        "CC_S2",
        "E9_DISABLE",
        "EB",
    ]
    assert transport.writes == []


@pytest.mark.parametrize("delivery", ("sync", "async"))
def test_authorized_session_joins_three_arbitrarily_chunked_mixed_streams(
    delivery: str,
) -> None:
    request, observations = _device_request(_authorized())
    records = _encoded_records(observations)
    transport = FakeTransport(records, delivery=delivery)
    request_id = int(request["expected_request_id"])

    response = _run_device_session(request, transport)

    assert response["success"] is True
    assert response["status"] == "READY"
    assert response["state"] == "COMPLETE"
    assert response["safety"]["strict_three_stage_ready"] is True
    capture_facts = response["capture_facts"]
    assert capture_facts["ready"] is True
    assert capture_facts["record_count"] == 3
    assert not any(item["fatal"] for item in response["issues"])
    assert any(
        item["code"] == "STREAM_NOISE_DROPPED"
        for item in response["issues"]
    )
    assert [item["stage_name"] for item in response["records"]] == [
        "S0",
        "S1",
        "S2",
    ]
    assert {int(item["request_id"]) for item in response["records"]} == {
        request_id
    }
    expected_import_request = {name: request[name] for name in CONTEXT_FIELDS}
    expected_import_request["wire_b64"] = base64.b64encode(
        b"".join(records[stage] for stage in range(3))
    ).decode("ascii")
    expected = run_capture_facts_workbench_request(expected_import_request)
    assert expected["ready"] is True
    actual_artifact = capture_facts["artifact"]
    expected_artifact = expected["artifact"]
    assert actual_artifact is not None
    assert expected_artifact is not None
    assert actual_artifact["request_id"] == expected_artifact["request_id"]
    assert actual_artifact["record_crc32s"] == [
        item["record_crc32"] for item in response["records"]
    ]
    for name, value in actual_artifact["bundle"].items():
        assert value == expected_artifact["bundle"][name]

    assert _essential_writes(transport.writes) == [
        AF,
        E9_ENABLE,
        _cc(0, request_id),
        _cc(1, request_id),
        _cc(2, request_id),
        E9_DISABLE,
        EB,
    ]
    assert transport.capture_enabled is False


def test_s1_timeout_still_disables_capture_and_exits_session() -> None:
    request, observations = _device_request(_authorized())
    request["stage_timeout_ms"] = 100
    request_id = int(request["expected_request_id"])
    transport = FakeTransport(_encoded_records(observations), timeout_stage=1)

    response = _run_device_session(request, transport)

    _assert_blocked(response, "TIMEOUT")
    assert _essential_writes(transport.writes) == [
        AF,
        E9_ENABLE,
        _cc(0, request_id),
        _cc(1, request_id),
        E9_DISABLE,
        EB,
    ]
    _assert_failure_cleanup(transport)


def test_bad_tcf1_crc_fails_closed_then_disables_and_exits() -> None:
    request, observations = _device_request(_authorized())
    records = _encoded_records(observations)
    corrupted = bytearray(records[1])
    corrupted[-1] ^= 0x01
    records[1] = bytes(corrupted)
    request_id = int(request["expected_request_id"])
    transport = FakeTransport(records, delivery="async")

    response = _run_device_session(request, transport)

    _assert_blocked(response, "CRC")
    assert _cc(2, request_id) not in transport.writes
    _assert_failure_cleanup(transport)


@pytest.mark.parametrize(
    ("fault", "disposition"),
    (("stage", "UNEXPECTED_STAGE"), ("request", "STALE_REQUEST_ID")),
)
def test_wrong_stage_or_request_id_never_enters_strict_three_stage_join(
    fault: str,
    disposition: str,
) -> None:
    request, observations = _device_request(_authorized())
    bad_s1 = copy.deepcopy(observations["S1"])
    if fault == "stage":
        bad_s1["stage_id"] = 2
    else:
        bad_s1["request_id"] = int(request["expected_request_id"]) + 1
    records = _encoded_records(observations)
    records[1] = encode_capture_facts_record(bad_s1)
    request_id = int(request["expected_request_id"])
    transport = FakeTransport(records)

    response = _run_device_session(request, transport)

    _assert_blocked(response, "TIMEOUT")
    assert any(
        item["accepted"] is False
        and item["disposition"] == disposition
        for item in response["records"]
    )
    assert _cc(2, request_id) not in transport.writes
    _assert_failure_cleanup(transport)


def test_api_and_js_bridge_exist_but_installing_them_sends_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service_imports: list[str] = []

    def forbidden_service_import(name: str) -> object:
        service_imports.append(name)
        raise AssertionError("安装/导入桥时不得加载或执行设备会话服务")

    monkeypatch.setattr(tof_platform_api, "import_module", forbidden_service_import)

    class ImportOnlyWebApi:
        pass

    tof_platform_api.install_tof_platform_api(ImportOnlyWebApi)

    assert service_imports == []
    assert callable(
        getattr(WebApi, "tof_platform_plan_capture_facts_device_session", None)
    )
    assert callable(
        getattr(WebApi, "tof_platform_run_capture_facts_device_session", None)
    )
    assert callable(
        getattr(
            ImportOnlyWebApi,
            "tof_platform_plan_capture_facts_device_session",
            None,
        )
    )
    assert callable(
        getattr(
            ImportOnlyWebApi,
            "tof_platform_run_capture_facts_device_session",
            None,
        )
    )
    assert "tof_platform_plan_capture_facts_device_session" in tof_platform_api.__all__
    assert "tof_platform_run_capture_facts_device_session" in tof_platform_api.__all__

    api_js = (REPOSITORY_ROOT / "web" / "js" / "api.js").read_text(
        encoding="utf-8"
    )
    assert "async planCaptureFactsDeviceSession(request = {})" in api_js
    assert (
        "API.call('tof_platform_plan_capture_facts_device_session', requestJson)"
        in api_js
    )
    assert "async runCaptureFactsDeviceSession(request = {})" in api_js
    assert (
        "API.call('tof_platform_run_capture_facts_device_session', requestJson)"
        in api_js
    )


def test_protocol_fixture_itself_uses_only_frozen_ten_byte_commands() -> None:
    """让命令合同变更在会话测试之外也得到直接、可读的失败。"""

    request_id = 0x01020304
    assert AF == b"\xAA\xEE\xAF\x00\x00\x00\x00\x00\xBB\xFF"
    assert E9_ENABLE == b"\xAA\xEE\xE9\x01\x00\x00\x00\x00\xBB\xFF"
    assert E9_DISABLE == b"\xAA\xEE\xE9\x00\x00\x00\x00\x00\xBB\xFF"
    assert E9_QUERY == b"\xAA\xEE\xE9\x02\x00\x00\x00\x00\xBB\xFF"
    assert _cc(2, request_id) == b"\xAA\xEE\xCC\x02\x01\x02\x03\x04\xBB\xFF"
    assert EB == b"\xAA\xEE\xEB\x00\x00\x00\x00\x00\xBB\xFF"
    assert _ack(0xE9, 1) == b"\xAA\xEE\xE9\x00\x00\x00\x00\x01\xBB\xFF"
