"""i2 实机三段波形与公共 C 的 S1 薄编排服务。

本模块只做四件事：发送现有 CC 强制分段命令、从同一串口拆出 AA BB
物理波形与 TFW2 记录、核对两者确属同一物理波形、调用现有公共 C 回放和
跨端比较器。它不找峰、不判真、不计算距离、不训练门限，也不写设备 Flash。
"""

from __future__ import annotations

import base64
import json
import zlib
from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime, timezone
from time import monotonic
from typing import Any, Mapping, Protocol

from core.measure_providers.weiying_i2 import (
    _extract_compact_frame,
    _parse_compact_frame,
)

from .abi12 import Abi12Runtime
from .admission_bridge import build_replay_admission
from .capture_cycle_context import CaptureCycleContext, adapt_frozen_capture_cycle
from .capture_facts_device_session_service import build_capture_facts_cc_command
from .capture_preview_service import (
    build_capture_cycle_context,
    import_capture_profile_snapshot,
)
from .data_router import DataRouter, ManifestRouteContext
from .frame_contract import DatasetRole, MetadataPrefixLayout, StageId
from .frame_marshalling import marshal_database_frame_bundle
from .one_click_closure_request_service import (
    FIXED_PUBLIC_DLL,
    FIXED_PUBLIC_DLL_SHA256,
)
from .replay_service import ReplayOptions, StageFrameSource, TofReplayService
from .runtime_profile_materializer import materialize_runtime_profile
from .s1_cross_end_trace_service import run_s1_cross_end_trace
from .trace_wire_decoder_service import decode_trace_wire_record

S1_DEVICE_TRACE_SCHEMA_VERSION = 1
S1_DEVICE_TRACE_OPERATION = "RUN_I2_S1_DEVICE_CROSS_END_TRACE"
S1_DEVICE_TRACE_CONFIRMATION = "AUTHORIZE_I2_S1_DEVICE_CROSS_END_TRACE"
_TFW2_MAGIC = b"TFW2"
_MAX_STREAM_BYTES = 1 * 1024 * 1024
_READ_CHUNK_BYTES = 4096
_FORCED_SHADOW_MODE = 1


class S1DeviceTraceError(RuntimeError):
    """设备流、同帧事实或公共 C 比较不能严格继续。"""


class S1DeviceTraceTransport(Protocol):
    """复用上位机唯一串口所需的最小同步合同。"""

    def write(self, data: bytes) -> int | None: ...

    def read(self, max_bytes: int, timeout_ms: int) -> bytes | None: ...


@dataclass(frozen=True, slots=True)
class S1StreamRecord:
    """混合串口中一条已经完整解码的业务记录。"""

    kind: str
    raw: bytes
    decoded: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class S1StageCapture:
    """某一强制阶段的一条波形和一个独立 TFW2 会话。"""

    stage_id: int
    compact_raw: bytes
    compact: Mapping[str, Any]
    wire_frame: bytes
    wire_frame_decoded: Mapping[str, Any]
    wire_session_end: bytes
    wire_session_decoded: Mapping[str, Any]


def _plain(value: Any) -> Any:
    """把结果对象收窄为 WebView 可序列化事实，不改变比较结论。"""

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, bytes):
        return value.hex().upper()
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if is_dataclass(value):
        return {item.name: _plain(getattr(value, item.name)) for item in fields(value)}
    return str(value)


class S1MixedStreamDecoder:
    """从任意分块混合流中拆出 AA BB 波形和 TFW2 完整记录。

    串口噪声和十字节 ACK 可以穿插出现；只有完整业务记录才向上返回。末尾
    留有半条记录时由调用方失败关闭，绝不跨阶段拼接。
    """

    def __init__(self) -> None:
        self._buffer = bytearray()
        self.total_input_bytes = 0
        self.noise_bytes = 0

    @property
    def buffered_bytes(self) -> int:
        return len(self._buffer)

    def _drop_to_marker(self) -> bool:
        indexes = [
            index
            for index in (self._buffer.find(b"\xAA\xBB"), self._buffer.find(_TFW2_MAGIC))
            if index >= 0
        ]
        if indexes:
            drop = min(indexes)
            if drop:
                del self._buffer[:drop]
                self.noise_bytes += drop
                return True
            return False
        keep = 0
        for marker in (b"\xAA\xBB", _TFW2_MAGIC):
            for size in range(min(len(marker) - 1, len(self._buffer)), 0, -1):
                if self._buffer[-size:] == marker[:size]:
                    keep = max(keep, size)
                    break
        drop = len(self._buffer) - keep
        if drop:
            del self._buffer[:drop]
            self.noise_bytes += drop
        return False

    def feed(self, chunk: bytes | bytearray | memoryview) -> tuple[S1StreamRecord, ...]:
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            raise S1DeviceTraceError("串口read必须返回bytes-like")
        data = bytes(chunk)
        if self.total_input_bytes + len(data) > _MAX_STREAM_BYTES:
            raise S1DeviceTraceError("单阶段混合流超过1MiB上限")
        self._buffer.extend(data)
        self.total_input_bytes += len(data)
        records: list[S1StreamRecord] = []
        while self._buffer:
            if self._buffer.startswith(b"\xAA\xBB"):
                before = len(self._buffer)
                raw = _extract_compact_frame(self._buffer, max_d_len=2700)
                if raw is None:
                    if len(self._buffer) < before:
                        continue
                    break
                parsed = _parse_compact_frame(raw)
                if int(parsed.get("wave_count") or 0) <= 0 or not parsed.get("wave_b64"):
                    raise S1DeviceTraceError("S1只接受携带完整逻辑波形的AA BB帧")
                records.append(S1StreamRecord("COMPACT_WAVE", raw, parsed))
                continue
            if self._buffer.startswith(_TFW2_MAGIC):
                if len(self._buffer) < 12:
                    break
                total = int.from_bytes(self._buffer[8:12], "little")
                if total < 192 or total > _MAX_STREAM_BYTES:
                    raise S1DeviceTraceError(f"TFW2声明长度非法: {total}")
                if len(self._buffer) < total:
                    break
                raw = bytes(self._buffer[:total])
                del self._buffer[:total]
                decoded = decode_trace_wire_record(raw)
                records.append(S1StreamRecord(str(decoded["record_type"]), raw, decoded))
                continue
            if not self._drop_to_marker():
                break
        return tuple(records)


def _read_stage(
    transport: S1DeviceTraceTransport,
    *,
    stage_id: int,
    request_id: int,
    timeout_ms: int,
) -> S1StageCapture:
    """发送一次CC并等齐该阶段三类记录；重复或截断均失败关闭。"""

    bind_request_id = getattr(transport, "bind_expected_request_id", None)
    if callable(bind_request_id):
        bind_request_id(request_id)
    command = build_capture_facts_cc_command(stage_id, request_id)
    written = transport.write(command)
    if written not in (None, len(command)):
        raise S1DeviceTraceError(f"S{stage_id} CC命令未完整写入")
    decoder = S1MixedStreamDecoder()
    selected: dict[str, S1StreamRecord] = {}
    deadline = monotonic() + timeout_ms / 1000.0
    while monotonic() < deadline and len(selected) < 3:
        remaining_ms = max(1, int((deadline - monotonic()) * 1000))
        slice_ms = min(100, remaining_ms)
        chunk = transport.read(_READ_CHUNK_BYTES, slice_ms)
        if chunk:
            for record in decoder.feed(chunk):
                if record.kind not in {"COMPACT_WAVE", "FRAME", "SESSION_END"}:
                    continue
                if record.kind in selected:
                    raise S1DeviceTraceError(
                        f"S{stage_id} 同一CC返回多条{record.kind}，禁止猜配"
                    )
                selected[record.kind] = record
    missing = tuple(name for name in ("COMPACT_WAVE", "FRAME", "SESSION_END") if name not in selected)
    if missing:
        tail = f"，尾部残留{decoder.buffered_bytes}字节" if decoder.buffered_bytes else ""
        raise S1DeviceTraceError(f"S{stage_id} 未收齐{missing}{tail}")
    compact = selected["COMPACT_WAVE"]
    frame = selected["FRAME"]
    session = selected["SESSION_END"]
    return S1StageCapture(
        stage_id=stage_id,
        compact_raw=compact.raw,
        compact=compact.decoded,
        wire_frame=frame.raw,
        wire_frame_decoded=frame.decoded,
        wire_session_end=session.raw,
        wire_session_decoded=session.decoded,
    )


def _wave_words(compact: Mapping[str, Any]) -> tuple[int, ...]:
    encoded = compact.get("wave_b64")
    if not isinstance(encoded, str) or not encoded:
        raise S1DeviceTraceError("AA BB缺少wave_b64")
    raw = base64.b64decode(encoded, validate=True)
    if not raw or len(raw) % 2:
        raise S1DeviceTraceError("AA BB波形不是U16BE偶数字节")
    return tuple(int.from_bytes(raw[index:index + 2], "big") for index in range(0, len(raw), 2))


def _sample_crc32_le(words: tuple[int, ...]) -> int:
    """按固件TFW2约定的每个U16低字节、高字节顺序计算CRC。"""

    raw = b"".join(value.to_bytes(2, "little") for value in words)
    return zlib.crc32(raw) & 0xFFFFFFFF


def _verify_and_payload(
    context: CaptureCycleContext, capture: S1StageCapture
) -> tuple[dict[str, Any], dict[str, Any]]:
    """核对AA BB与TFW2同一波形，并生成唯一采集适配器载荷。"""

    stage = StageId(capture.stage_id)
    plan = context.stage_plan(stage)
    compact = capture.compact
    frame_header = capture.wire_frame_decoded["header"]
    session_header = capture.wire_session_decoded["header"]
    canonical = capture.wire_frame_decoded["modules"]["FrameCanonicalizer"]["frame"]
    words = _wave_words(compact)
    checks = {
        "compact_stage": int(compact.get("stage", -1)) == int(stage),
        "wire_stage": int(frame_header["stage_id"]) == int(stage),
        "canonical_stage": int(canonical["stage_id"]) == int(stage),
        "session_identity": frame_header["session_id_sha256"] == session_header["session_id_sha256"],
        "profile_identity": frame_header["profile_hash"] == context.profile.content_sha256,
        "profile_version": int(frame_header["profile_version"]) == int(plan.profile_version),
        "stage_config_hash": str(canonical["stage_config_hash"]).upper() == plan.stage_config_hash.upper(),
        "wave_count": int(canonical["wave_sample_count"]) == len(words),
        "sample_word_count": int(canonical["sample_word_count"]) == len(words),
        "actual_accumulation": int(canonical["actual_accumulation"]) == int(compact.get("add_num_wave") or 0),
        "sample_crc32": int(canonical["sample_crc32"]) == _sample_crc32_le(words),
    }
    if bool(canonical["frequency_control_code_valid"]):
        checks["frequency_control_code"] = (
            int(canonical["actual_frequency_control_code"])
            == int(compact.get("freq_raw") or -1)
        )
    failed = tuple(name for name, passed in checks.items() if not passed)
    if failed:
        raise S1DeviceTraceError(f"{stage.name} AA BB/TFW2同波形核对失败: {failed}")
    if context.metadata_prefix_layout is not MetadataPrefixLayout.NONE:
        raise S1DeviceTraceError(
            f"{stage.name} 当前AA BB已剥离两字元数据，冻结布局必须为NONE"
        )
    if int(canonical["temperature_mdeg_c"]) != int(context.temperature_millic):
        raise S1DeviceTraceError(f"{stage.name} 同帧温度与采集前冻结值不一致")

    payload = {
        **dict(context.request_metadata(stage)),
        "success": True,
        "actual_accumulation": int(canonical["actual_accumulation"]),
        "actual_frequency_hz": (
            int(canonical["actual_frequency_hz"]) if canonical["frequency_valid"] else None
        ),
        "actual_frequency_control_code": (
            int(canonical["actual_frequency_control_code"])
            if canonical["frequency_control_code_valid"]
            else None
        ),
        "add_num_wave": int(compact["add_num_wave"]),
        "freq_raw": int(compact["freq_raw"]),
        "wave_format": "u16be_b64",
        "wave_b64": str(compact["wave_b64"]),
        "wave_count": len(words),
        "actual_ld_feedback_mv": int(canonical["ld_feedback_mv"]),
        "actual_apd_feedback_mv": int(canonical["apd_feedback_mv"]),
        "actual_window_bins": int(canonical["sample_window_start_bins"]),
        "actual_coordinate_offset_q16": int(canonical["physical_bin_offset_q16"]),
        "actual_delay_q16": int(canonical["delay_q16_bins"]),
        "acquisition_flags": int(canonical["acquisition_flags"]),
        "acquisition_complete": True,
    }
    return payload, {
        "stage_id": int(stage),
        "wave_count": len(words),
        "actual_accumulation": int(canonical["actual_accumulation"]),
        "frequency_control_code": payload["actual_frequency_control_code"],
        "sample_crc32_le": f"{int(canonical['sample_crc32']):08X}",
        "checks": checks,
    }


def _route_bundle(context: CaptureCycleContext, bundle: Any) -> Any:
    created = datetime.now(timezone.utc).isoformat()
    manifest = ManifestRouteContext(
        manifest_id=f"S1:{context.group.truth_group_id}:{context.group.repeat_id}",
        manifest_version=1,
        recipe_version=context.group.recipe_id,
        created_by="unified-tool-s1",
        created_at=created,
    )
    route = DataRouter(
        training_item="I2_S1_CROSS_END_TRACE",
        target_role=DatasetRole(context.group.dataset_role),
        manifest_context=manifest,
        acquisition_profile=context.profile,
    ).route(bundle)
    route.assert_integrity()
    if route.rejected or len(route.accepted) != 3:
        raise S1DeviceTraceError(f"实机三段Bundle准入失败: {route.routing_reason_codes}")
    return route


def run_s1_device_cross_end_trace(
    *,
    context: CaptureCycleContext,
    transport: S1DeviceTraceTransport,
    firmware_build_id: str,
    request_id: int,
    stage_timeout_ms: int,
) -> dict[str, Any]:
    """执行一次三段S1软件/设备闭环；不烧录、不写Flash、不发布Profile。"""

    if not isinstance(context, CaptureCycleContext):
        raise S1DeviceTraceError("context必须是CaptureCycleContext")
    if not isinstance(firmware_build_id, str) or not firmware_build_id.strip():
        raise S1DeviceTraceError("firmware_build_id不能为空")
    if not 1 <= int(request_id) <= 0xFFFFFFFF:
        raise S1DeviceTraceError("request_id必须是非零U32")
    if not 100 <= int(stage_timeout_ms) <= 120_000:
        raise S1DeviceTraceError("stage_timeout_ms超出100..120000")

    captures = tuple(
        _read_stage(
            transport,
            stage_id=int(stage),
            request_id=(int(request_id) + int(stage)) & 0xFFFFFFFF or 1,
            timeout_ms=int(stage_timeout_ms),
        )
        for stage in StageId
    )
    payloads: dict[StageId, Mapping[str, Any]] = {}
    physical_checks = []
    for stage, capture in zip(StageId, captures, strict=True):
        payload, summary = _verify_and_payload(context, capture)
        payloads[stage] = payload
        physical_checks.append(summary)
    adapted = adapt_frozen_capture_cycle(context, payloads)
    if not adapted.ready or adapted.built is None:
        issues = tuple(f"{item.code}:{item.path}:{item.detail}" for item in adapted.issues)
        raise S1DeviceTraceError(f"实机三段适配失败: {issues}")
    bundle = adapted.built.bundle
    route = _route_bundle(context, bundle)
    runtime = Abi12Runtime.load(FIXED_PUBLIC_DLL, expected_sha256=FIXED_PUBLIC_DLL_SHA256)
    runtime_profile = materialize_runtime_profile(context.profile)

    admission = build_replay_admission(
        route.admission_artifact, route.dataset_manifest
    )
    stage_results = []
    for stage, capture in zip(StageId, captures, strict=True):
        # 正式Admission描述完整三段事务，因此每次强制回放仍提供完整帧源；
        # Controller只会消费forced_stage对应的一帧，禁止用单段伪装完整事务。
        records = {
            int(source_stage): (
                marshal_database_frame_bundle(
                    bundle, source_stage, profile=runtime_profile, runtime=runtime
                ),
            )
            for source_stage in StageId
        }
        replay_service = TofReplayService(runtime)
        replay_kwargs = {
            "admission": admission,
            "frame_source": StageFrameSource(bundle.truth_group_id, records),
            "profile": runtime_profile,
            "options": ReplayOptions(
                execution_mode=_FORCED_SHADOW_MODE,
                forced_stage=int(stage),
                host_step_limit=64,
            ),
        }
        compared = run_s1_cross_end_trace(
            replay_service=replay_service,
            replay_kwargs=replay_kwargs,
            firmware_wire_frames=(capture.wire_frame,),
            firmware_wire_session_end=capture.wire_session_end,
            firmware_build_id=firmware_build_id.strip(),
        )
        stage_results.append(
            {
                "stage_id": int(stage),
                "passed": compared.passed,
                "mismatch_count": compared.mismatch_count,
                "comparisons": _plain(compared.comparisons),
                "runtime_identity": _plain(compared.replay_result.runtime_identity),
            }
        )
    mismatch_count = sum(int(item["mismatch_count"]) for item in stage_results)
    return {
        "success": mismatch_count == 0,
        "schema_version": S1_DEVICE_TRACE_SCHEMA_VERSION,
        "operation": S1_DEVICE_TRACE_OPERATION,
        "status": "S1_PASS" if mismatch_count == 0 else "S1_MISMATCH",
        "evidence_level": "S1_SHADOW_TRACE",
        "mismatch_count": mismatch_count,
        "stage_results": stage_results,
        "physical_wave_checks": physical_checks,
        "profile": {
            "sha256": context.profile.content_sha256,
            "version": context.profile.profile_version,
        },
        "firmware_build_id": firmware_build_id.strip(),
        "device_connected": True,
        "capture_started": True,
        "slipway_moved": False,
        "flash_written": False,
        "production_database_written": False,
        "release_eligible": False,
    }


def run_s1_device_cross_end_trace_request(
    request: str | Mapping[str, Any], transport: S1DeviceTraceTransport
) -> dict[str, Any]:
    """公开请求适配：导入权威Profile并冻结采集上下文后执行。"""

    data = json.loads(request) if isinstance(request, str) else dict(request)
    profile = import_capture_profile_snapshot(data)
    context = build_capture_cycle_context(
        data,
        profile,
        allowed_roles=(
            DatasetRole.TRAIN,
            DatasetRole.VALIDATE,
            DatasetRole.FINAL_TEST,
            DatasetRole.DIAGNOSTIC,
        ),
    )
    return run_s1_device_cross_end_trace(
        context=context,
        transport=transport,
        firmware_build_id=str(data.get("firmware_build_id") or ""),
        request_id=int(data.get("expected_request_id") or 0),
        stage_timeout_ms=int(data.get("stage_timeout_ms") or 0),
    )


__all__ = [
    "S1_DEVICE_TRACE_CONFIRMATION",
    "S1_DEVICE_TRACE_OPERATION",
    "S1_DEVICE_TRACE_SCHEMA_VERSION",
    "S1DeviceTraceError",
    "S1MixedStreamDecoder",
    "S1StageCapture",
    "S1StreamRecord",
    "run_s1_device_cross_end_trace",
    "run_s1_device_cross_end_trace_request",
]
