"""i2 固件与桌面公共 C 的同一物理帧 S1 Trace 编排。

本模块只复用现有 ReplayService、Wire v2 解码器和跨端比较器。它不找峰、
不判真、不计算距离、不决定阶段，也不建立第二套 Trace 或比较规则。
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from .cross_end_trace_compare_service import (
    CROSS_END_TRACE_CONTEXT_SCHEMA_VERSION,
    CrossEndTraceContext,
    compare_cross_end_traces,
)
from .replay_service import (
    ReplayRunResult,
    ReplayWireFrameIdentity,
    ReplayWireIdentityOverride,
)
from .trace_wire_decoder_service import (
    build_trace_wire_envelopes,
    decode_trace_wire_record,
)


class S1CrossEndTraceError(RuntimeError):
    """S1身份、Wire事务或同帧比较不能严格继续。"""


@dataclass(frozen=True)
class S1CrossEndTraceResult:
    """一次同帧S1编排结果；真实通过仍要求每帧mismatch_count为零。"""

    replay_result: ReplayRunResult
    firmware_trace_envelopes: tuple[Mapping[str, Any], ...]
    comparisons: tuple[Any, ...]

    @property
    def mismatch_count(self) -> int:
        """汇总现有比较器报告的差异数，不重新比较任何业务字段。"""

        return sum(len(item.mismatches) for item in self.comparisons)

    @property
    def passed(self) -> bool:
        """只有所有真实物理帧均存在且零差异时才通过。"""

        return bool(self.comparisons) and self.mismatch_count == 0


def _digest_bytes(name: str, value: object) -> bytes:
    """把Wire解码器的固定64位十六进制身份还原为32字节。"""

    if not isinstance(value, str):
        raise S1CrossEndTraceError(f"{name} 缺少SHA-256文本")
    normalized = value.strip().upper()
    if (
        len(normalized) != 64
        or any(ch not in "0123456789ABCDEF" for ch in normalized)
        or set(normalized) == {"0"}
    ):
        raise S1CrossEndTraceError(f"{name} 必须是非零SHA-256")
    return bytes.fromhex(normalized)


def run_s1_cross_end_trace(
    *,
    replay_service: Any,
    replay_kwargs: Mapping[str, Any],
    firmware_wire_frames: Sequence[bytes],
    firmware_wire_session_end: bytes,
    firmware_build_id: str,
) -> S1CrossEndTraceResult:
    """用同一原始波形重跑DLL，并逐帧调用现有跨端比较器。

    ``replay_kwargs`` 必须是调用现有 ``TofReplayService.run`` 的完整参数。
    本入口仅额外注入真实MCU Wire中的capture/session摘要和物理采集序号；
    DLL producer身份仍由DLL自身生成，因而两端二进制身份保持可审核。
    """

    if not isinstance(replay_kwargs, Mapping):
        raise S1CrossEndTraceError("replay_kwargs 必须是现有回放参数映射")
    if "wire_identity_override" in replay_kwargs:
        raise S1CrossEndTraceError("调用方不得绕过S1入口自行注入Wire身份")
    if not isinstance(firmware_build_id, str) or not firmware_build_id.strip():
        raise S1CrossEndTraceError("firmware_build_id 必须为非空构建身份")
    raw_frames = tuple(bytes(item) for item in firmware_wire_frames)
    if not raw_frames or any(not item for item in raw_frames):
        raise S1CrossEndTraceError("至少需要一条完整MCU FRAME Wire记录")
    if not isinstance(firmware_wire_session_end, (bytes, bytearray, memoryview)):
        raise S1CrossEndTraceError("必须提供完整MCU SESSION_END Wire记录")

    decoded_frames = tuple(decode_trace_wire_record(item) for item in raw_frames)
    decoded_session = decode_trace_wire_record(bytes(firmware_wire_session_end))
    if decoded_session.get("record_type") != "SESSION_END":
        raise S1CrossEndTraceError("固件会话终态记录不是SESSION_END")

    session_header = decoded_session["header"]
    session_digest = _digest_bytes(
        "firmware.session_id_sha256", session_header.get("session_id_sha256")
    )
    identities: list[ReplayWireFrameIdentity] = []
    for index, record in enumerate(decoded_frames):
        if record.get("record_type") != "FRAME":
            raise S1CrossEndTraceError(f"firmware_wire_frames[{index}] 不是FRAME")
        header = record["header"]
        if header.get("session_id_sha256") != session_header.get(
            "session_id_sha256"
        ):
            raise S1CrossEndTraceError("MCU FRAME与SESSION_END会话身份不一致")
        identities.append(
            ReplayWireFrameIdentity(
                stage_id=int(header["stage_id"]),
                capture_sequence=int(header["sequence"]),
                capture_id_sha256=_digest_bytes(
                    f"firmware.frame[{index}].capture_id_sha256",
                    header.get("capture_id_sha256"),
                ),
            )
        )

    override = ReplayWireIdentityOverride(
        session_id_sha256=session_digest, frames=tuple(identities)
    )
    replay_result = replay_service.run(
        **dict(replay_kwargs), wire_identity_override=override
    )
    dll_envelopes = tuple(replay_result.dll_trace_envelopes)
    firmware_envelopes = build_trace_wire_envelopes(
        frame_records=decoded_frames,
        session_end=decoded_session,
        build_id=firmware_build_id.strip(),
    )
    if len(dll_envelopes) != len(firmware_envelopes):
        raise S1CrossEndTraceError(
            "DLL与MCU Trace帧数不一致，禁止按较短一侧比较"
        )

    comparisons: list[Any] = []
    dll_sha = str(replay_result.runtime_identity["dll_sha256"]).upper()
    for index, (dll_trace, firmware_trace) in enumerate(
        zip(dll_envelopes, firmware_envelopes, strict=True)
    ):
        dll_identity = dll_trace["identity"]
        firmware_identity = firmware_trace["identity"]
        if dll_identity["frame_identity"] != firmware_identity["frame_identity"]:
            raise S1CrossEndTraceError(
                f"第{index + 1}帧物理身份不一致，禁止进入模块比较"
            )
        context = CrossEndTraceContext(
            schema_version=CROSS_END_TRACE_CONTEXT_SCHEMA_VERSION,
            frame_identity=str(firmware_identity["frame_identity"]),
            stage_id=int(firmware_identity["stage_id"]),
            profile_hash=str(firmware_identity["profile_hash"]),
            profile_version=int(firmware_identity["profile_version"]),
            public_dll_sha256=dll_sha,
            firmware_sha256=str(firmware_identity["binary_sha256"]),
            firmware_build_id=firmware_build_id.strip(),
            abi_version=int(firmware_identity["abi_version"]),
            trace_schema_version=int(firmware_identity["trace_schema_version"]),
        )
        comparisons.append(
            compare_cross_end_traces(
                dll_trace=dll_trace, firmware_trace=firmware_trace, context=context
            )
        )

    return S1CrossEndTraceResult(
        replay_result=replay_result,
        firmware_trace_envelopes=tuple(
            MappingProxyType(dict(item)) for item in firmware_envelopes
        ),
        comparisons=tuple(comparisons),
    )


__all__ = [
    "S1CrossEndTraceError",
    "S1CrossEndTraceResult",
    "run_s1_cross_end_trace",
]
