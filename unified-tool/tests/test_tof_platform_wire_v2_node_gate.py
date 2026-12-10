"""统一 ToF Wire v2 大节点的唯一聚焦端到端门。

本门只使用合成控制夹具验证公共 C、DLL、纯 Python 解码、MCU 分块传输和
上位机只读入口的接口闭环。它不连接设备、不移动滑台、不读写正式数据库、
不烧录或写 Flash，也不得被解释为真实 T1/V1/F1 测距性能证据。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from core.tof_platform import abi12
from core.tof_platform.trace_wire_decoder_service import (
    TraceWireDecodeError,
    build_trace_wire_envelopes,
    decode_trace_wire_record,
)
from tests.tof_platform_abi12_multiframe_fixtures import (
    MULTIFRAME_SESSION_ID,
    replay_multiframe_with_real_dll,
)
from web_api.tof_platform_api import (
    tof_platform_import_real_t1_v1_evidence,
)


PUBLIC_DLL = Path(
    "E:/tof/ruanjianshenzhenxuexi/tof-ranging-core/build/bin/"
    "tof_ranging_core.dll"
)
TRAINING_HTML = Path(
    "E:/phase1/debug_toll/unified-tool/web/pages/tof_training_platform.html"
)
TRAINING_JS = Path(
    "E:/phase1/debug_toll/unified-tool/web/js/pages/tof_training_platform.js"
)
MODULE_ORDER = (
    "FrameCanonicalizer",
    "NearFieldGuard",
    "WaveProcess",
    "SignalJudge",
    "EnvironmentGate",
    "TargetSelector",
    "DistanceSolver",
    "StagePolicy",
    "Compensation",
    "Controller",
)
OFFLINE_FALSE_FIELDS = (
    "real_t1_identity_created",
    "real_v1_identity_created",
    "command_sent",
    "device_connected",
    "slipway_moved",
    "capture_started",
    "production_database_read",
    "production_database_written",
    "flash_written",
    "release_eligible",
)


def _load_runtime() -> abi12.Abi12Runtime:
    """按重建后真实 SHA 加载 DLL，并在算法调用前完成 Wire v2 握手。"""

    assert PUBLIC_DLL.is_file(), f"公共 DLL 尚未重建: {PUBLIC_DLL}"
    digest = hashlib.sha256(PUBLIC_DLL.read_bytes()).hexdigest().upper()
    runtime = abi12.Abi12Runtime.load_for_testing(
        PUBLIC_DLL,
        expected_sha256=digest,
    )
    wire = runtime.identity["wire"]
    assert wire["wire_schema_version"] == 2
    assert wire["header_bytes"] == 192
    assert wire["max_chunk_bytes"] == 192
    assert wire["frame_section_count"] == 10
    assert wire["session_section_count"] == 1
    assert wire["maximum_frame_record_bytes"] == 2212
    assert wire["session_record_bytes"] == 240
    assert wire["layout_signature_crc32"] == 1904112990
    return runtime


def test_wire_v2_public_c_replay_decoder_and_mcu_chunks_close() -> None:
    """同一次回放闭合公共 C 编码、纯解码、身份和 MCU 分块等价。"""

    runtime = _load_runtime()
    result = replay_multiframe_with_real_dll(
        runtime,
        verify_wire_chunk_equivalence=True,
    )

    assert result.admission_level == "SYNTHETIC"
    assert result.evidence_scope == "CONTROL_AND_INTERFACE_ONLY"
    assert result.admission_identity["session_id"] == MULTIFRAME_SESSION_ID
    assert result.final_controller.done is True
    assert result.final_controller.status == 0
    assert len(result.dll_trace_wire_frames) == len(result.frame_traces) > 0
    assert result.dll_trace_wire_session_end is not None

    transport = result.wire_transport_verification
    assert transport["status"] == "PASS"
    assert transport["byte_equivalent"] is True
    assert transport["maximum_chunk_bytes"] == 192
    all_chunk_sizes = tuple(
        size
        for frame_sizes in transport["frame_chunk_sizes"]
        for size in frame_sizes
    ) + tuple(transport["session_chunk_sizes"])
    assert all_chunk_sizes
    assert all(0 < size <= 192 for size in all_chunk_sizes)
    assert transport["session_chunk_sizes"] == (192, 48)

    decoded_frames = []
    for trace, record in zip(
        result.frame_traces,
        result.dll_trace_wire_frames,
        strict=True,
    ):
        decoded = decode_trace_wire_record(
            record,
            capture_id=trace.capture_id,
            session_id=MULTIFRAME_SESSION_ID,
        )
        header = decoded["header"]
        assert header["record_type"] == "FRAME"
        assert header["sequence"] == trace.capture_sequence
        assert header["stage_id"] == trace.stage_id
        assert header["producer_binary_sha256"] == runtime.sha256
        assert tuple(decoded["modules"]) == MODULE_ORDER
        assert "final_result" not in decoded
        assert all(
            {"status", "reason"}.issubset(decoded["modules"][name])
            for name in MODULE_ORDER
        )
        assert {"action", "next_stage"}.issubset(
            decoded["modules"]["StagePolicy"]
        )
        assert {"action", "next_stage"}.issubset(
            decoded["modules"]["Controller"]
        )
        decoded_frames.append(decoded)

    decoded_session = decode_trace_wire_record(
        result.dll_trace_wire_session_end,
        session_id=MULTIFRAME_SESSION_ID,
    )
    assert decoded_session["record_type"] == "SESSION_END"
    assert decoded_session["header"]["producer_binary_sha256"] == runtime.sha256
    envelopes = build_trace_wire_envelopes(
        frame_records=tuple(decoded_frames),
        session_end=decoded_session,
        build_id=runtime.identity["build_id"],
    )
    assert len(envelopes) == len(result.dll_trace_envelopes)
    assert all(
        envelope["identity"]["binary_sha256"] == runtime.sha256
        for envelope in envelopes
    )

    # 负测使用同一条真实 C 记录，不另造手写 Wire；任何篡改均须失败关闭。
    corrupted = bytearray(result.dll_trace_wire_frames[0])
    corrupted[-1] ^= 0x01
    with pytest.raises(TraceWireDecodeError, match="payload CRC32"):
        decode_trace_wire_record(corrupted)
    with pytest.raises(TraceWireDecodeError, match="session_id.*不一致"):
        decode_trace_wire_record(
            result.dll_trace_wire_frames[0],
            capture_id=result.frame_traces[0].capture_id,
            session_id="WRONG-SYNTHETIC-SESSION",
        )


def test_real_evidence_entry_and_ui_remain_offline_fail_closed() -> None:
    """无真实文件时入口保持 NOT_PROVEN，且所有硬件/写入安全位为假。"""

    result = tof_platform_import_real_t1_v1_evidence(object(), json.dumps({}))
    assert result["success"] is False
    assert result["status"] == "BLOCKED"
    assert result["operation"] == "IMPORT_AND_QUALIFY_REAL_T1_V1_EVIDENCE_OFFLINE"
    assert all(result[field] is False for field in OFFLINE_FALSE_FIELDS)
    precheck = result["import_precheck"]
    assert precheck["status"] == "BLOCKED"
    assert precheck["group_counts"] == {"TRAIN": 0, "VALIDATE": 0}
    assert precheck["blockers"]

    html = TRAINING_HTML.read_text(encoding="utf-8")
    script = TRAINING_JS.read_text(encoding="utf-8")
    assert 'id="tof-real-evidence-train-file"' in html
    assert 'id="tof-real-evidence-validate-file"' in html
    assert 'id="tof-run-real-evidence-import"' in html
    assert "importRealT1V1Evidence" in script
    assert "device_connected" in script
    assert "production_database_written" in script
    assert "flash_written" in script
