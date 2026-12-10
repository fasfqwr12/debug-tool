"""i2 S1设备混合流薄编排器的唯一离线聚焦门。

夹具使用当前公共DLL生成TFW2，再把同一原始波形包装为现有AA BB紧凑帧。
它只证明串口分块、同波形核对和跨端比较接口，不冒充真实设备S1。
"""

from __future__ import annotations

import pytest

from core.tof_platform import abi12
from core.tof_platform.admission_bridge import build_replay_admission
from core.tof_platform.capture_bundle_builder import (
    CaptureGroupFacts, StageCaptureFacts, build_capture_bundle,
)
from core.tof_platform.capture_cycle_context import freeze_capture_cycle
from core.tof_platform.capture_transaction_store import frame_bundle_from_manifest
from core.tof_platform.data_router import DataRouter, ManifestRouteContext
from core.tof_platform.frame_contract import (
    DatasetRole, MetadataPrefixLayout, SourceKind, StageId, VersionChain,
    WaveformSemantics,
)
from core.tof_platform.frame_marshalling import marshal_database_frame_bundle
from core.tof_platform.one_click_closure_request_service import (
    FIXED_PUBLIC_DLL, FIXED_PUBLIC_DLL_SHA256,
)
from core.tof_platform.replay_service import ReplayOptions, StageFrameSource, TofReplayService
from core.tof_platform.runtime_profile_materializer import materialize_runtime_profile
from core.tof_platform.s1_device_cross_end_trace_service import (
    S1DeviceTraceError, S1MixedStreamDecoder, _verify_and_payload,
    run_s1_device_cross_end_trace, S1StageCapture,
)
from core.tof_platform.trace_wire_decoder_service import decode_trace_wire_record
from core.tof_platform.h1_i2_diagnostic_profile import (
    build_h1_i2_diagnostic_profile,
)


def _context_bundle_profile():
    profile = build_h1_i2_diagnostic_profile()
    version = VersionChain(
        device_model="i2-s1-gate", mcu_uid="mcu-s1-gate",
        hardware_version="hw-s1", mcu_firmware_version="fw-s1",
        fpga_version="fpga-s1", protocol_version="protocol-s1",
        host_version="host-s1", public_c_version="abi13",
        build_hash="D" * 64,
    )
    group = CaptureGroupFacts(
        experiment_id="s1-focused-gate", recipe_id="s1-v1",
        truth_group_id="s1-truth-group", repeat_id="repeat-1",
        dataset_role=DatasetRole.DIAGNOSTIC,
        hardware_param_set_id="A" * 64, profile_hash=profile.content_sha256,
    )
    facts = []
    for stage_profile in profile.stage_configs:
        config = stage_profile.stage_config
        stage = config.stage_id
        accumulation = min(3, config.accumulation_budget)
        samples = [20 * accumulation] * config.wave_sample_count
        center = min(config.wave_sample_count - 10, (50, 70, 90)[int(stage)])
        for offset, value in ((-2, 80), (-1, 150), (0, 190), (1, 150), (2, 80)):
            samples[center + offset] = value * accumulation
        wave = tuple(samples)
        facts.append(StageCaptureFacts(
            stage_id=stage, capture_id=f"s1-{stage.name.lower()}",
            capture_sequence=701 + int(stage), source_kind=SourceKind.SLIPWAY_LIVE,
            version=version, stage_config_hash=config.stage_config_hash,
            profile_version=config.profile_version, forced_stage=True,
            range_mode="FORCED_STAGE", target_mode="B",
            environment_mode="NORMAL", waveform_semantics=WaveformSemantics.RAW_SUM,
            metadata_prefix_layout=MetadataPrefixLayout.NONE,
            actual_accumulation=accumulation,
            actual_frequency_hz=config.frequency_set_hz,
            actual_frequency_control_code=config.frequency_set_control_code,
            wave_u16=wave,
            wave_crc32=__import__("zlib").crc32(
                b"".join(value.to_bytes(2, "big") for value in wave)
            ) & 0xFFFFFFFF,
            acquisition_complete=True, truth_mm=10_000,
            reflectance_percent=10.0, temperature_millic=25_000,
            labels={"session_id": "s1-focused-session"},
            actual_ld_feedback_mv=10_000, actual_apd_feedback_mv=120_000,
            actual_window_bins=config.sample_window_start_bins,
            actual_coordinate_offset_q16=config.physical_bin_offset_q16,
            actual_delay_q16=config.delay_q16_bins, acquisition_flags=1,
        ))
    bundle = build_capture_bundle(group, tuple(facts), profile).bundle
    context = freeze_capture_cycle(
        group, profile, version, truth_mm=10_000, reflectance_percent=10.0,
        temperature_millic=25_000, range_mode="FORCED_STAGE", target_mode="B",
        environment_mode="NORMAL", waveform_semantics=WaveformSemantics.RAW_SUM,
        metadata_prefix_layout=MetadataPrefixLayout.NONE,
        capture_id_prefix="s1", capture_sequence_start=701,
        labels={"session_id": "s1-focused-session"},
    )
    return context, bundle, profile


def _route(context, bundle):
    route = DataRouter(
        training_item="S1-OFFLINE-FOCUSED-GATE",
        target_role=bundle.dataset_role,
        manifest_context=ManifestRouteContext(
            manifest_id="S1-OFFLINE-FOCUSED-GATE", manifest_version=1,
            recipe_version=context.group.recipe_id, created_by="pytest",
            created_at="2026-08-09T00:00:00+08:00",
        ),
        acquisition_profile=context.profile,
    ).route(bundle)
    route.assert_integrity()
    assert not route.rejected and len(route.accepted) == 3
    return route


def _compact(stage, frame):
    words = tuple(frame.wave_u16)
    raw = bytearray(42 + 2 * len(words))
    raw[:3] = b"\xAA\xBB\x24"
    raw[3] = 3
    raw[8:10] = int(stage).to_bytes(2, "big")
    raw[14] = 0
    raw[15] = 1
    raw[28:30] = int(frame.actual_frequency_control_code or 0).to_bytes(2, "big")
    raw[30:32] = int(frame.actual_accumulation).to_bytes(2, "big")
    raw[32:34] = min(0xFFFF, int(frame.actual_apd_feedback_mv or 0)).to_bytes(2, "big")
    raw[34:36] = int(frame.temperature_millic or 0).to_bytes(2, "big", signed=True)
    raw[36:38] = int(frame.actual_ld_feedback_mv or 0).to_bytes(2, "big")
    raw[38:40] = len(words).to_bytes(2, "big")
    offset = 40
    for word in words:
        raw[offset:offset + 2] = int(word).to_bytes(2, "big")
        offset += 2
    raw[-2:] = b"\xBB\xAA"
    return bytes(raw)


def _streams(context, bundle, profile):
    runtime = abi12.Abi12Runtime.load(
        FIXED_PUBLIC_DLL, expected_sha256=FIXED_PUBLIC_DLL_SHA256
    )
    handle = materialize_runtime_profile(profile)
    route = _route(context, bundle)
    admission = build_replay_admission(route.admission_artifact, route.dataset_manifest)
    streams = {}
    for stage in StageId:
        records = {
            int(item): (marshal_database_frame_bundle(
                bundle, item, profile=handle, runtime=runtime
            ),) for item in StageId
        }
        result = TofReplayService(runtime).run(
            admission=admission,
            frame_source=StageFrameSource(bundle.truth_group_id, records),
            profile=handle,
            options=ReplayOptions(execution_mode=1, forced_stage=int(stage), host_step_limit=64),
        )
        assert len(result.dll_trace_wire_frames) == 1
        assert result.dll_trace_wire_session_end is not None
        frame = bundle.slot_map()[stage].frame
        assert frame is not None
        # 故意让三类记录乱序，并穿插十字节ACK噪声。
        streams[int(stage)] = (
            result.dll_trace_wire_session_end
            + b"\xAA\xEE\xCC\x00\x00\x00\x00\x00\xBB\xFF"
            + _compact(stage, frame)
            + result.dll_trace_wire_frames[0]
        )
    return runtime, streams


class _ChunkedTransport:
    def __init__(self, streams):
        self.streams = streams
        self.request_id = 0
        self.buffer = bytearray()
        self.chunk = 37

    def bind_expected_request_id(self, value):
        self.request_id = int(value)
        self.buffer.clear()

    def write(self, data):
        stage = int(data[3])
        assert int.from_bytes(data[4:8], "big") == self.request_id
        self.buffer[:] = self.streams[stage]
        return len(data)

    def read(self, max_bytes, timeout_ms):
        if not self.buffer:
            return b""
        count = min(max_bytes, self.chunk, len(self.buffer))
        raw = bytes(self.buffer[:count])
        del self.buffer[:count]
        return raw


def test_s1_device_three_stage_same_wave_public_c_comparison_passes():
    context, bundle, profile = _context_bundle_profile()
    runtime, streams = _streams(context, bundle, profile)
    result = run_s1_device_cross_end_trace(
        context=context, transport=_ChunkedTransport(streams),
        firmware_build_id=str(runtime.identity["build_id"]),
        request_id=9001, stage_timeout_ms=5000,
    )
    assert result["status"] == "S1_PASS"
    assert result["mismatch_count"] == 0
    assert [item["stage_id"] for item in result["stage_results"]] == [0, 1, 2]
    assert all(item["passed"] for item in result["stage_results"])
    assert all(all(item["checks"].values()) for item in result["physical_wave_checks"])


def test_mixed_stream_decoder_keeps_truncated_tail_and_rejects_corrupt_tfw2():
    context, bundle, profile = _context_bundle_profile()
    _runtime, streams = _streams(context, bundle, profile)
    decoder = S1MixedStreamDecoder()
    partial = streams[0][:-7]
    records = decoder.feed(partial)
    assert {item.kind for item in records} == {"COMPACT_WAVE", "SESSION_END"}
    assert decoder.buffered_bytes > 0
    bad = bytearray(streams[0])
    bad[-1] ^= 1
    with pytest.raises(Exception, match="CRC32"):
        S1MixedStreamDecoder().feed(bad)


def test_same_wave_crc_mismatch_fails_closed():
    context, bundle, profile = _context_bundle_profile()
    _runtime, streams = _streams(context, bundle, profile)
    decoder = S1MixedStreamDecoder()
    records = decoder.feed(streams[0])
    selected = {item.kind: item for item in records}
    compact = dict(selected["COMPACT_WAVE"].decoded)
    raw = bytearray(__import__("base64").b64decode(compact["wave_b64"]))
    raw[-1] ^= 1
    compact["wave_b64"] = __import__("base64").b64encode(raw).decode("ascii")
    capture = S1StageCapture(
        0, selected["COMPACT_WAVE"].raw, compact,
        selected["FRAME"].raw, selected["FRAME"].decoded,
        selected["SESSION_END"].raw, selected["SESSION_END"].decoded,
    )
    with pytest.raises(S1DeviceTraceError, match="sample_crc32"):
        _verify_and_payload(context, capture)
