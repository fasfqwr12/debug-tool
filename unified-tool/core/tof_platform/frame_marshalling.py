"""把已准入的三段 FrameBundle 严格编组为 ABI 12 数据库输入。

本模块只做宿主侧字段映射和生命周期管理，不找峰、不判真、不计算距离，
也不连接设备、烧录或写入数据库。所有身份字节均来自稳定 SHA-256；不能
由 ABI 12 表达的语义直接拒绝，避免把未知波形尺度伪装成可回放输入。
"""

from __future__ import annotations

import ctypes
import hashlib
import json
from typing import Any, Mapping

from . import abi12
from .frame_contract import (
    BundleStatus,
    FrameBundleRecord,
    FrameEnvelopeRecord,
    MetadataPrefixLayout,
    SlotStatus,
    StageId,
    WaveformSemantics,
)


class FrameMarshallingError(ValueError):
    """FrameBundle 无法无损表达为 ABI 12 输入时抛出的结构化错误。"""

    def __init__(
        self,
        detail: str,
        *,
        code: str = "FRAME_MARSHALLING_FAILED",
        stage_id: int | None = None,
        missing_fields: tuple[str, ...] = (),
    ) -> None:
        super().__init__(detail)
        self.code = code
        self.reason_code = code
        self.stage_id = stage_id
        self.missing_fields = tuple(missing_fields)
        self.detail = detail

    def to_dict(self) -> dict[str, Any]:
        """供上位机/API 原样返回，避免调用方解析异常文本。"""

        return {
            "status": "FAILED",
            "code": self.code,
            "stage_id": self.stage_id,
            "missing_fields": list(self.missing_fields),
            "detail": self.detail,
        }


_TUNING_MODE_VALUES = {"FREQUENCY": 1, "VOLTAGE": 2}
_SUPPORTED_WAVEFORM = WaveformSemantics.RAW_SUM
_SUPPORTED_METADATA = MetadataPrefixLayout.NONE
_ALL_STAGES_MASK = 0x07
_DATABASE_VALID_FIELDS = abi12.TOF_PROVENANCE_DATABASE_REQUIRED
_ADAPTER_VERSION = 1
_REQUIRED_CAPTURE_FACTS = (
    "actual_ld_feedback_mv",
    "actual_apd_feedback_mv",
    "actual_window_bins",
    "actual_coordinate_offset_q16",
    "actual_delay_q16",
    "acquisition_flags",
    "temperature_millic",
)


def _missing_capture_facts(
    frame: FrameEnvelopeRecord, names: tuple[str, ...]
) -> FrameMarshallingError:
    missing = tuple(name for name in names if getattr(frame, name) is None)
    return FrameMarshallingError(
        f"S{int(frame.stage_config.stage_id)} 缺少正式 DLL 编组所需实际采集事实: "
        + ",".join(missing),
        code="CAPTURE_FACTS_MISSING",
        stage_id=int(frame.stage_config.stage_id),
        missing_fields=missing,
    )


def _require_capture_facts(frame: FrameEnvelopeRecord) -> Mapping[str, int]:
    missing = tuple(name for name in _REQUIRED_CAPTURE_FACTS if getattr(frame, name) is None)
    if missing:
        raise _missing_capture_facts(frame, missing)
    facts = {name: getattr(frame, name) for name in _REQUIRED_CAPTURE_FACTS}
    # 前面的缺失门保证这里均为 int；再按 ABI 字段宽度关闭越界输入。
    _u32("actual_ld_feedback_mv", facts["actual_ld_feedback_mv"])
    _u32("actual_apd_feedback_mv", facts["actual_apd_feedback_mv"])
    _u32("acquisition_flags", facts["acquisition_flags"])
    _i32("actual_window_bins", facts["actual_window_bins"])
    _i32("actual_coordinate_offset_q16", facts["actual_coordinate_offset_q16"])
    _i32("actual_delay_q16", facts["actual_delay_q16"])
    _i32("temperature_millic", facts["temperature_millic"])
    return facts  # type: ignore[return-value]


def stable_sha256(value: str) -> bytes:
    """按 UTF-8 字节计算稳定 SHA-256，禁止使用进程随机化的 hash。"""

    if not isinstance(value, str) or not value:
        raise FrameMarshallingError("SHA-256 输入必须是非空字符串")
    return hashlib.sha256(value.encode("utf-8")).digest()


def _canonical_sha256(value: Any) -> bytes:
    """对版本字段做排序后的 JSON 编码，保证跨进程和跨平台身份一致。"""

    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).digest()


def _sha256_hex(value: str, field: str) -> bytes:
    """把契约已经校验过的 SHA-256 文本身份转回 ABI 所需的 32 字节。"""

    if not isinstance(value, str) or len(value) != 64:
        raise FrameMarshallingError(f"{field} 必须是 64 位 SHA-256")
    try:
        result = bytes.fromhex(value)
    except ValueError as exc:
        raise FrameMarshallingError(f"{field} 不是十六进制 SHA-256") from exc
    if len(result) != 32 or not any(result):
        raise FrameMarshallingError(f"{field} 不能是全零身份")
    return result


def _u32(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFFFFFF:
        raise FrameMarshallingError(f"{name} 超出 U32 范围")
    return value


def _u16(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFF:
        raise FrameMarshallingError(f"{name} 超出 U16 范围")
    return value


def _i32(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not -(1 << 31) <= value < (1 << 31):
        raise FrameMarshallingError(f"{name} 超出 I32 范围")
    return value


def _set_digest(array: Any, digest: bytes, field: str) -> None:
    if len(digest) != 32:
        raise FrameMarshallingError(f"{field} 必须是 32 字节 SHA-256")
    array[:] = digest


def _version_digest(frame: FrameEnvelopeRecord) -> bytes:
    version = frame.version
    return _canonical_sha256({
        "device_model": version.device_model,
        "mcu_uid": version.mcu_uid,
        "hardware_version": version.hardware_version,
        "mcu_firmware_version": version.mcu_firmware_version,
        "fpga_version": version.fpga_version,
        "protocol_version": version.protocol_version,
        "host_version": version.host_version,
        "public_c_version": version.public_c_version,
        "build_hash": version.build_hash.upper(),
    })


def _version_identity(frame: FrameEnvelopeRecord) -> str:
    """生成与数据准入报告完全相同的版本链文本身份。"""

    version = frame.version
    return "|".join(
        (
            version.device_model,
            version.mcu_uid,
            version.hardware_version,
            version.mcu_firmware_version,
            version.fpga_version,
            version.protocol_version,
            version.host_version,
            version.public_c_version,
            version.build_hash,
        )
    )


def _device_digest(frame: FrameEnvelopeRecord) -> bytes:
    return _canonical_sha256({"device_model": frame.version.device_model, "mcu_uid": frame.version.mcu_uid})


def _version_number(value: str) -> int:
    """把文本版本映射为稳定 U32；非数字版本取 SHA-256 前四字节。"""

    if value.isdecimal():
        number = int(value)
        if number <= 0xFFFFFFFF:
            return number
    return int.from_bytes(stable_sha256(value)[:4], "big")


def _profile_frequency_axis(
    profile: Any | None,
    stage: StageId,
    runtime: abi12.Abi12Runtime | None,
) -> int | None:
    """读取已复验运行 Profile 的频率轴；没有 Profile 时不猜测语义。

    RuntimeProfileHandle 与候选 Binding 都通过同一个借用接口进入；候选
    Binding 必须拿当前 Runtime 复验证明后才允许暴露 ctypes Profile。这里
    不通过属性绕开证明，也不根据帧里恰好存在的字段猜轴。
    """

    if profile is None:
        return None
    raw_profile = profile
    borrower = getattr(profile, "borrow_ctypes_profile", None)
    if callable(borrower):
        if type(runtime) is not abi12.Abi12Runtime:
            raise FrameMarshallingError(
                "带所有权的运行 Profile 编组前必须提供当前 ABI12 Runtime",
                code="PROFILE_RUNTIME_REQUIRED",
                stage_id=int(stage),
            )
        raw_profile = borrower(runtime)
    elif not isinstance(profile, abi12.TofRangingProfile):
        candidate = getattr(profile, "profile", None)
        if isinstance(candidate, abi12.TofRangingProfile):
            raw_profile = candidate
    if not isinstance(raw_profile, abi12.TofRangingProfile):
        raise FrameMarshallingError("profile 必须提供 ABI12 TofRangingProfile")
    params = raw_profile.stage_feature_params[int(stage)]
    enabled = int(params.enabled_feature_mask)
    if not (enabled & abi12.TOF_STAGE_POLICY_FEATURE_FREQUENCY_POSITION):
        return abi12.TOF_STAGE_FREQUENCY_AXIS_NONE
    if int(params.algorithm_version) == 1:
        return abi12.TOF_STAGE_FREQUENCY_AXIS_HZ
    axis = int(params.frequency_axis)
    if axis not in (
        abi12.TOF_STAGE_FREQUENCY_AXIS_HZ,
        abi12.TOF_STAGE_FREQUENCY_AXIS_CONTROL_CODE,
    ):
        raise FrameMarshallingError(
            f"S{int(stage)} Profile 频率轴非法: {axis}",
            code="FREQUENCY_AXIS_INVALID",
            stage_id=int(stage),
        )
    return axis


def _validate_frequency_fields(
    frame: FrameEnvelopeRecord, selected_axis: int | None = None
) -> tuple[bool, bool, bool, bool]:
    """分别校验配置能力与本帧事实，禁止设置值和实测值相互顶替。"""

    config = frame.stage_config
    config_frequency = (config.frequency_low_hz, config.frequency_high_hz, config.frequency_set_hz)
    present = [value is not None for value in config_frequency]
    if any(present) and not all(present):
        raise FrameMarshallingError(f"S{int(config.stage_id)} 频率配置不完整")
    config_hz = all(present)
    config_code = config.frequency_set_control_code is not None
    frame_hz = frame.actual_frequency_hz is not None
    frame_code = frame.actual_frequency_control_code is not None
    if frame_code:
        _u16("actual_frequency_control_code", frame.actual_frequency_control_code)
    if config.tuning_mode.strip().upper() == "FREQUENCY":
        if selected_axis == abi12.TOF_STAGE_FREQUENCY_AXIS_HZ:
            if not (config_hz and frame_hz):
                raise _missing_capture_facts(frame, ("actual_frequency_hz",))
        elif selected_axis == abi12.TOF_STAGE_FREQUENCY_AXIS_CONTROL_CODE:
            if not (config_code and frame_code):
                raise _missing_capture_facts(
                    frame, ("actual_frequency_control_code",)
                )
        elif not ((config_hz and frame_hz) or (config_code and frame_code)):
            raise FrameMarshallingError(
                f"S{int(config.stage_id)} 调频阶段缺少可证明的同帧频率轴",
                code="FREQUENCY_AXIS_FACT_MISSING",
                stage_id=int(config.stage_id),
            )
        if selected_axis is None and (config_hz != frame_hz or config_code != frame_code):
            raise FrameMarshallingError(
                f"S{int(config.stage_id)} 单轴调频帧必须显式绑定运行 Profile",
                code="FREQUENCY_AXIS_CONTRACT_REQUIRED",
                stage_id=int(config.stage_id),
            )
    return config_hz, config_code, frame_hz, frame_code


def _validate_bundle(
    bundle: FrameBundleRecord,
    profile: Any | None,
    runtime: abi12.Abi12Runtime | None,
) -> Mapping[StageId, FrameEnvelopeRecord]:
    if not isinstance(bundle, FrameBundleRecord):
        raise TypeError("bundle 必须是 FrameBundleRecord")
    if bundle.schema_version != abi12.TOF_RANGING_FRAME_SCHEMA_VERSION:
        raise FrameMarshallingError("FrameBundle schema 与 ABI 12 不一致")
    if bundle.bundle_status is not BundleStatus.COMMITTED:
        raise FrameMarshallingError("只有 COMMITTED FrameBundle 才能编组")
    slots = bundle.slot_map()
    if set(slots) != {StageId.S0, StageId.S1, StageId.S2}:
        raise FrameMarshallingError("FrameBundle 必须完整包含 S0、S1、S2")
    frames: dict[StageId, FrameEnvelopeRecord] = {}
    first: FrameEnvelopeRecord | None = None
    for stage in (StageId.S0, StageId.S1, StageId.S2):
        slot = slots[stage]
        if slot.status is not SlotStatus.CAPTURED or slot.frame is None:
            raise FrameMarshallingError(f"S{int(stage)} 不是完整 CAPTURED 帧")
        frame = slot.frame
        if frame.schema_version != abi12.TOF_RANGING_FRAME_SCHEMA_VERSION:
            raise FrameMarshallingError(f"S{int(stage)} Frame schema 不一致")
        if frame.stage_config.stage_id != stage:
            raise FrameMarshallingError(f"S{int(stage)} StageConfig 阶段不一致")
        if not frame.acquisition_complete:
            raise FrameMarshallingError(f"S{int(stage)} 采集未完成")
        if frame.waveform_semantics is not _SUPPORTED_WAVEFORM:
            raise FrameMarshallingError(f"S{int(stage)} 不支持的 waveform_semantics: {frame.waveform_semantics.value}")
        if frame.metadata_prefix_layout is not _SUPPORTED_METADATA:
            raise FrameMarshallingError(f"S{int(stage)} 不支持的 metadata_prefix_layout: {frame.metadata_prefix_layout.value}")
        if frame.stage_config.tuning_mode.strip().upper() not in _TUNING_MODE_VALUES:
            raise FrameMarshallingError(f"S{int(stage)} 非法 tuning_mode: {frame.stage_config.tuning_mode}")
        _validate_frequency_fields(
            frame, _profile_frequency_axis(profile, stage, runtime)
        )
        _require_capture_facts(frame)
        _sha256_hex(frame.hardware_param_set_id, f"S{int(stage)} hardware_param_set_id")
        _sha256_hex(frame.stage_config.stage_config_hash, f"S{int(stage)} stage_config_hash")
        _sha256_hex(frame.version.build_hash, f"S{int(stage)} build_hash")
        _u32(f"S{int(stage)} actual_accumulation", frame.actual_accumulation)
        if frame.actual_accumulation == 0:
            raise FrameMarshallingError(f"S{int(stage)} actual_accumulation 必须大于零")
        _u32(f"S{int(stage)} capture_sequence", frame.capture_sequence)
        if frame.capture_sequence == 0:
            raise FrameMarshallingError(f"S{int(stage)} capture_sequence 必须大于零")
        if len(frame.wave_u16) != frame.stage_config.wave_sample_count:
            raise FrameMarshallingError(f"S{int(stage)} 波形点数与配置不一致")
        for index, sample in enumerate(frame.wave_u16):
            _u16(f"S{int(stage)} wave_u16[{index}]", sample)
        if first is None:
            first = frame
        else:
            if frame.version != first.version:
                raise FrameMarshallingError(f"S{int(stage)} 版本链与 S0 不一致")
        for name, expected in (("experiment_id", bundle.experiment_id), ("truth_group_id", bundle.truth_group_id), ("repeat_id", bundle.repeat_id), ("hardware_param_set_id", bundle.hardware_param_set_id), ("profile_hash", bundle.profile_hash)):
            if getattr(frame, name) != expected:
                raise FrameMarshallingError(f"S{int(stage)} {name} 与组不一致")
        frames[stage] = frame
    return frames


def _make_identity(frame: FrameEnvelopeRecord, bundle: FrameBundleRecord) -> abi12.TofFrameIdentity:
    identity = abi12.TofFrameIdentity()
    identity.struct_size = ctypes.sizeof(abi12.TofFrameIdentity)
    identity.frame_schema_version = abi12.TOF_RANGING_FRAME_SCHEMA_VERSION
    _set_digest(identity.capture_id, stable_sha256(frame.capture_id), "capture_id")
    _set_digest(identity.truth_group_id, stable_sha256(bundle.truth_group_id), "truth_group_id")
    _set_digest(identity.device_id, _device_digest(frame), "device_id")
    _set_digest(identity.version_chain_id, _version_digest(frame), "version_chain_id")
    _set_digest(identity.build_id, _sha256_hex(frame.version.build_hash, "build_hash"), "build_id")
    _set_digest(identity.hardware_param_set_id, _sha256_hex(bundle.hardware_param_set_id, "hardware_param_set_id"), "hardware_param_set_id")
    return identity


def _make_provenance(frame: FrameEnvelopeRecord) -> abi12.TofFrameProvenance:
    provenance = abi12.TofFrameProvenance()
    provenance.struct_size = ctypes.sizeof(abi12.TofFrameProvenance)
    provenance.frame_schema_version = abi12.TOF_RANGING_FRAME_SCHEMA_VERSION
    provenance.valid_fields = _DATABASE_VALID_FIELDS
    provenance.protocol_version = _version_number(frame.version.protocol_version)
    provenance.wave_format_version = abi12.TOF_RANGING_FRAME_SCHEMA_VERSION
    provenance.adapter_version = _ADAPTER_VERSION
    # 采集序号属于原始帧事实，禁止按阶段号或数组下标重新生成。
    provenance.capture_sequence = _u32("capture_sequence", frame.capture_sequence)
    provenance.acquisition_complete = 1
    return provenance


def _make_stage_config(
    frame: FrameEnvelopeRecord, selected_axis: int | None
) -> abi12.TofStageConfigSnapshot:
    config = frame.stage_config
    tuning = config.tuning_mode.strip().upper()
    frequency_present, control_present, _, _ = _validate_frequency_fields(
        frame, selected_axis
    )
    snapshot = abi12.TofStageConfigSnapshot()
    snapshot.struct_size = ctypes.sizeof(abi12.TofStageConfigSnapshot)
    # StageConfig 属于 Profile 9，而外层 Frame/Envelope 仍属于 Frame 2。
    snapshot.schema_version = abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
    snapshot.stage_id = int(config.stage_id)
    snapshot.tuning_mode = _TUNING_MODE_VALUES[tuning]
    snapshot.frequency_valid = int(frequency_present)
    snapshot.frequency_control_code_valid = int(control_present)
    snapshot.frequency_low_hz = _u32("frequency_low_hz", config.frequency_low_hz or 0)
    snapshot.frequency_high_hz = _u32("frequency_high_hz", config.frequency_high_hz or 0)
    snapshot.frequency_set_hz = _u32("frequency_set_hz", config.frequency_set_hz or 0)
    snapshot.frequency_set_control_code = _u32("frequency_set_control_code", config.frequency_set_control_code or 0)
    snapshot.ld_setpoint_mv = _u32("ld_setpoint_mv", config.ld_setpoint_mv)
    snapshot.apd_setpoint_mv = _u32("apd_setpoint_mv", config.apd_setpoint_mv)
    snapshot.tx_pulse_width_code = _u32("tx_pulse_width_code", config.tx_pulse_width_code)
    snapshot.accumulation_budget = _u32("accumulation_budget", config.accumulation_budget)
    snapshot.wave_sample_count = _u32("wave_sample_count", config.wave_sample_count)
    snapshot.sample_window_start_bins = _i32("sample_window_start_bins", config.sample_window_start_bins)
    snapshot.physical_bin_offset_q16 = _i32("physical_bin_offset_q16", config.physical_bin_offset_q16)
    snapshot.delay_q16_bins = _i32("delay_q16_bins", config.delay_q16_bins)
    snapshot.sample_period_ps = _u32("sample_period_ps", config.sample_period_ps)
    snapshot.profile_version = _u32("profile_version", config.profile_version)
    _set_digest(snapshot.stage_config_hash, _sha256_hex(config.stage_config_hash, "stage_config_hash"), "stage_config_hash")
    snapshot.frequency_low_control_code = _u32(
        "frequency_low_control_code", config.frequency_low_control_code
    )
    snapshot.frequency_high_control_code = _u32(
        "frequency_high_control_code", config.frequency_high_control_code
    )
    snapshot.accumulation_lower = _u32("accumulation_lower", config.accumulation_lower)
    snapshot.threshold_judge_count = _u32(
        "threshold_judge_count", config.threshold_judge_count
    )
    snapshot.pre_threshold_code = _u32("pre_threshold_code", config.pre_threshold_code)
    snapshot.stream_segment_accumulation = _u32(
        "stream_segment_accumulation", config.stream_segment_accumulation
    )
    snapshot.stream_segment_count = _u32("stream_segment_count", config.stream_segment_count)
    snapshot.ld_applied_code = _u32("ld_applied_code", config.ld_applied_code)
    snapshot.apd_applied_code = _u32("apd_applied_code", config.apd_applied_code)
    return snapshot


def _make_stage_frame(
    frame: FrameEnvelopeRecord, samples: Any, selected_axis: int | None
) -> abi12.TofStageFrame:
    config = frame.stage_config
    _, _, frequency_present, control_present = _validate_frequency_fields(
        frame, selected_axis
    )
    facts = _require_capture_facts(frame)
    source = abi12.TofStageFrame()
    source.struct_size = ctypes.sizeof(abi12.TofStageFrame)
    source.abi_version = abi12.TOF_RANGING_ABI_VERSION
    source.stage_id = int(config.stage_id)
    source.waveform_semantics = abi12.TOF_WAVEFORM_RAW_SUM
    source.metadata_layout = abi12.TOF_METADATA_NONE
    source.frequency_valid = int(frequency_present)
    source.frequency_control_code_valid = int(control_present)
    source.sample_words = ctypes.cast(samples, ctypes.POINTER(ctypes.c_uint16))
    source.sample_word_count = _u32("sample_word_count", len(frame.wave_u16))
    source.wave_sample_count = _u32("wave_sample_count", config.wave_sample_count)
    source.actual_accumulation = _u32("actual_accumulation", frame.actual_accumulation)
    source.actual_frequency_hz = _u32("actual_frequency_hz", frame.actual_frequency_hz or 0)
    source.actual_frequency_control_code = _u32("actual_frequency_control_code", frame.actual_frequency_control_code or 0)
    source.ld_feedback_mv = _u32("actual_ld_feedback_mv", facts["actual_ld_feedback_mv"])
    source.apd_feedback_mv = _u32("actual_apd_feedback_mv", facts["actual_apd_feedback_mv"])
    source.temperature_mdeg_c = _i32("temperature_millic", facts["temperature_millic"])
    source.sample_window_start_bins = _i32("actual_window_bins", facts["actual_window_bins"])
    source.physical_bin_offset_q16 = _i32("actual_coordinate_offset_q16", facts["actual_coordinate_offset_q16"])
    source.delay_q16_bins = _i32("actual_delay_q16", facts["actual_delay_q16"])
    source.acquisition_flags = _u32("acquisition_flags", facts["acquisition_flags"])
    _set_digest(source.stage_config_hash, _sha256_hex(config.stage_config_hash, "stage_config_hash"), "stage_config_hash")
    return source


def marshal_frame_bundle(
    bundle: FrameBundleRecord,
    stage_id: int | StageId,
    *,
    profile: Any | None = None,
    runtime: abi12.Abi12Runtime | None = None,
) -> abi12.Abi12DatabaseStageFrame:
    """严格生成绑定请求阶段的 ABI12 数据库三段输入。

    每个阶段独立编组自己的 StageConfig；因此 S0/S1/S2 可以拥有不同的
    tuning_mode、频率和采样窗口。返回值的 keepalive 同时持有三份样本数组，
    使 ABI 中的所有 sample_words 指针在整个调用生命周期内保持有效。
    """

    if isinstance(stage_id, bool):
        raise FrameMarshallingError("stage_id 不得是 bool")
    try:
        requested_stage = StageId(int(stage_id))
    except (TypeError, ValueError) as exc:
        raise FrameMarshallingError(f"非法 stage_id: {stage_id}") from exc
    frames = _validate_bundle(bundle, profile, runtime)
    raw_bundle = abi12.TofDbFrameBundle()
    raw_bundle.struct_size = ctypes.sizeof(abi12.TofDbFrameBundle)
    raw_bundle.frame_schema_version = abi12.TOF_RANGING_FRAME_SCHEMA_VERSION
    raw_bundle.committed = 1
    raw_bundle.present_mask = _ALL_STAGES_MASK
    _set_digest(raw_bundle.truth_group_id, stable_sha256(bundle.truth_group_id), "truth_group_id")
    _set_digest(raw_bundle.hardware_param_set_id, _sha256_hex(bundle.hardware_param_set_id, "hardware_param_set_id"), "hardware_param_set_id")
    keepalive: list[Any] = []
    for stage in (StageId.S0, StageId.S1, StageId.S2):
        frame = frames[stage]
        selected_axis = _profile_frequency_axis(profile, stage, runtime)
        sample_array_type = ctypes.c_uint16 * len(frame.wave_u16)
        samples = sample_array_type(*frame.wave_u16)
        keepalive.append(samples)
        adapter = abi12.TofAdapterFrameInput()
        adapter.struct_size = ctypes.sizeof(abi12.TofAdapterFrameInput)
        adapter.frame_schema_version = abi12.TOF_RANGING_FRAME_SCHEMA_VERSION
        adapter.identity = _make_identity(frame, bundle)
        adapter.provenance = _make_provenance(frame)
        adapter.stage_config = _make_stage_config(frame, selected_axis)
        adapter.source_frame = _make_stage_frame(frame, samples, selected_axis)
        raw_bundle.stages[int(stage)] = adapter
    requested_frame = frames[requested_stage]
    return abi12.Abi12DatabaseStageFrame(
        bundle=raw_bundle,
        stage_id=int(requested_stage),
        keepalive=tuple(keepalive),
        truth_group_id=bundle.truth_group_id,
        repeat_id=bundle.repeat_id,
        profile_hash=bundle.profile_hash,
        profile_version=requested_frame.stage_config.profile_version,
        hardware_param_set_id=bundle.hardware_param_set_id,
        version=_version_identity(requested_frame),
        capture_id=requested_frame.capture_id,
        capture_sequence=requested_frame.capture_sequence,
        session_id=str(requested_frame.labels.get("session_id", "")).strip(),
    )


def marshal_database_frame_bundle(
    bundle: FrameBundleRecord,
    stage_id: int | StageId,
    *,
    profile: Any | None = None,
    runtime: abi12.Abi12Runtime | None = None,
) -> abi12.Abi12DatabaseStageFrame:
    """语义明确的别名，供数据库回放调用方使用。"""

    return marshal_frame_bundle(
        bundle, stage_id, profile=profile, runtime=runtime
    )


__all__ = ["FrameMarshallingError", "stable_sha256", "marshal_frame_bundle", "marshal_database_frame_bundle"]
