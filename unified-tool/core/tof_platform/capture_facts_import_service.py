"""把三条 TCF1 记录失败关闭地汇合到现有冻结采集适配链。

本服务只处理内存中的 CaptureFacts Wire 记录。它不连接设备、不写数据库，也不
用 Profile 计划值填补现场 actual 事实。只有同一请求、同一启动会话且严格按
S0/S1/S2 连续出现的三段事实全部通过后，才调用 adapt_frozen_capture_cycle。
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from types import MappingProxyType
from typing import Iterable, Mapping, Sequence

from .capture_cycle_context import (
    CaptureCycleContext,
    CaptureCycleContextError,
    adapt_frozen_capture_cycle,
)
from .capture_facts_wire import (
    VALID_ACQUISITION_FLAGS,
    VALID_ACTUAL_ACCUMULATION,
    VALID_ACTUAL_FREQUENCY_HZ,
    VALID_APD_FEEDBACK_MV,
    VALID_BOOT_SESSION_ID,
    VALID_FIRMWARE_BUILD_HASH,
    VALID_FREQUENCY_CONTROL_CODE,
    VALID_LD_FEEDBACK_MV,
    VALID_PHYSICAL_BIN_OFFSET_Q16,
    VALID_REQUEST_ID,
    VALID_SAMPLE_WINDOW_START_BINS,
    VALID_STAGE_CONFIG_HASH,
    VALID_TEMPERATURE_MDEG_C,
    VALID_DELAY_Q16_BINS,
    CaptureFactsIncrementalParser,
    CaptureFactsMetadataLayout,
    CaptureFactsProductMode,
    CaptureFactsWaveformSemantics,
    CaptureFactsWireError,
    CaptureFactsWireRecord,
    encode_capture_facts_record,
)
from .frame_contract import DatasetRole, MetadataPrefixLayout, StageId, WaveformSemantics
from .profile_contract import ProductMode
from .slipway_capture_adapter import SlipwayAdaptationResult


CAPTURE_FACTS_READY = "READY"
CAPTURE_FACTS_BLOCKED = "BLOCKED_BY_CAPTURE_FACTS"
BLOCKED_BY_CAPTURE_FACTS = CAPTURE_FACTS_BLOCKED

# J58 exporter 冻结的两个诊断标志；其余位不能由上位机猜测。
J58_ACQUISITION_FLAG_RAIN_PATH = 1 << 0
J58_ACQUISITION_FLAG_ENCRYPTED_4N = 1 << 1
J58_ACQUISITION_FLAG_KNOWN_MASK = (
    J58_ACQUISITION_FLAG_RAIN_PATH | J58_ACQUISITION_FLAG_ENCRYPTED_4N
)

_COMMON_REQUIRED_BITS: tuple[tuple[int, str], ...] = (
    (VALID_ACTUAL_ACCUMULATION, "actual_accumulation"),
    (VALID_LD_FEEDBACK_MV, "actual_ld_feedback_mv"),
    (VALID_APD_FEEDBACK_MV, "actual_apd_feedback_mv"),
    (VALID_TEMPERATURE_MDEG_C, "temperature_mdeg_c"),
    (VALID_SAMPLE_WINDOW_START_BINS, "actual_window_bins"),
    (VALID_PHYSICAL_BIN_OFFSET_Q16, "actual_coordinate_offset_q16"),
    (VALID_DELAY_Q16_BINS, "actual_delay_q16"),
    (VALID_ACQUISITION_FLAGS, "acquisition_flags"),
    (VALID_STAGE_CONFIG_HASH, "stage_config_hash"),
    (VALID_REQUEST_ID, "request_id"),
    (VALID_FIRMWARE_BUILD_HASH, "firmware_build_hash"),
    (VALID_BOOT_SESSION_ID, "boot_session_id"),
)
_I2_REQUIRED_BITS: tuple[tuple[int, str], ...] = (
    (VALID_ACTUAL_FREQUENCY_HZ, "actual_frequency_hz"),
    (VALID_FREQUENCY_CONTROL_CODE, "actual_frequency_control_code"),
)
_J58_REQUIRED_BITS: tuple[tuple[int, str], ...] = (
)

_WIRE_TO_FRAME_SEMANTICS = {
    CaptureFactsWaveformSemantics.RAW_SUM: WaveformSemantics.RAW_SUM,
    CaptureFactsWaveformSemantics.PER_SHOT_AVERAGE: WaveformSemantics.PER_SHOT_AVERAGE,
    CaptureFactsWaveformSemantics.FPGA_SNAPSHOT: WaveformSemantics.FPGA_SNAPSHOT,
}
_WIRE_TO_FRAME_LAYOUT = {
    CaptureFactsMetadataLayout.NONE: MetadataPrefixLayout.NONE,
    CaptureFactsMetadataLayout.FREQ_CONTROL_AND_ACCUMULATION:
        MetadataPrefixLayout.FREQ_CONTROL_AND_ACCUMULATION,
}


@dataclass(frozen=True, slots=True)
class CaptureFactsImportIssue:
    """一个可直接用于补采或修复生产者的失败事实。"""

    code: str
    path: str
    detail: str


def _freeze_payload(value: Mapping[str, object]) -> Mapping[str, object]:
    result: dict[str, object] = {}
    for key, item in value.items():
        if isinstance(item, Mapping):
            result[str(key)] = _freeze_payload(item)
        elif isinstance(item, list):
            result[str(key)] = tuple(item)
        else:
            result[str(key)] = item
    return MappingProxyType(result)


@dataclass(frozen=True, slots=True)
class CaptureFactsImportArtifact:
    """成功汇合后的不可变 TCF1 证据和现有正式适配结果。"""

    schema_version: int
    product_mode: CaptureFactsProductMode
    request_id: int
    boot_session_id: bytes
    records: tuple[CaptureFactsWireRecord, ...]
    logical_waves_u16: tuple[tuple[int, ...], ...]
    stage_payloads: tuple[Mapping[str, object], ...]
    adaptation: SlipwayAdaptationResult

    def __post_init__(self) -> None:
        object.__setattr__(self, "product_mode", CaptureFactsProductMode(self.product_mode))
        object.__setattr__(self, "boot_session_id", bytes(self.boot_session_id))
        records = tuple(self.records)
        waves = tuple(tuple(wave) for wave in self.logical_waves_u16)
        payloads = tuple(_freeze_payload(payload) for payload in self.stage_payloads)
        if len(records) != 3 or tuple(record.stage_id.value for record in records) != (0, 1, 2):
            raise ValueError("artifact.records 必须严格为 S0/S1/S2")
        if len(waves) != 3 or len(payloads) != 3:
            raise ValueError("artifact 必须包含三段波形和三段载荷")
        if not isinstance(self.adaptation, SlipwayAdaptationResult) or not self.adaptation.ready:
            raise ValueError("artifact 只能承载 READY adaptation")
        object.__setattr__(self, "records", records)
        object.__setattr__(self, "logical_waves_u16", waves)
        object.__setattr__(self, "stage_payloads", payloads)

    @property
    def platform(self) -> str:
        return "i2" if self.product_mode is CaptureFactsProductMode.I2_FREQUENCY_TUNED else "J58"

    @property
    def record_crc32s(self) -> tuple[int, int, int]:
        return tuple(record.record_crc32 for record in self.records)  # type: ignore[return-value]

    @property
    def payloads_by_stage(self) -> Mapping[StageId, Mapping[str, object]]:
        return MappingProxyType(
            {StageId(index): payload for index, payload in enumerate(self.stage_payloads)}
        )


@dataclass(frozen=True, slots=True)
class CaptureFactsImportResult:
    """失败结果不含 artifact，确保不完整三段事实不会向后泄漏。"""

    status: str
    issues: tuple[CaptureFactsImportIssue, ...]
    records: tuple[CaptureFactsWireRecord, ...]
    artifact: CaptureFactsImportArtifact | None

    @property
    def ready(self) -> bool:
        return self.status == CAPTURE_FACTS_READY and self.artifact is not None

    @property
    def missing_fields(self) -> tuple[str, ...]:
        return tuple(issue.path for issue in self.issues if issue.code == "MISSING_FIELD")

    @property
    def adaptation(self) -> SlipwayAdaptationResult | None:
        return None if self.artifact is None else self.artifact.adaptation


def _add_issue(
    issues: list[CaptureFactsImportIssue], code: str, path: str, detail: str
) -> None:
    issues.append(CaptureFactsImportIssue(code=code, path=path, detail=detail))


def _blocked(
    issues: Sequence[CaptureFactsImportIssue],
    records: Sequence[CaptureFactsWireRecord] = (),
) -> CaptureFactsImportResult:
    unique: list[CaptureFactsImportIssue] = []
    seen: set[tuple[str, str, str]] = set()
    for issue in issues:
        key = (issue.code, issue.path, issue.detail)
        if key not in seen:
            seen.add(key)
            unique.append(issue)
    return CaptureFactsImportResult(
        status=CAPTURE_FACTS_BLOCKED,
        issues=tuple(unique),
        records=tuple(records),
        artifact=None,
    )


def _expected_product(context: CaptureCycleContext) -> CaptureFactsProductMode:
    if context.profile.product_mode is ProductMode.FREQUENCY_TUNED:
        return CaptureFactsProductMode.I2_FREQUENCY_TUNED
    if context.profile.product_mode is ProductMode.VOLTAGE_TUNED:
        return CaptureFactsProductMode.J58_VOLTAGE_TUNED
    raise ValueError(f"不支持 product_mode={context.profile.product_mode!r}")


def _next_capture_sequence(value: int) -> int:
    return 1 if value == 0xFFFFFFFF else value + 1


def _check_record_crc_identity(
    record: CaptureFactsWireRecord, path: str, issues: list[CaptureFactsImportIssue]
) -> None:
    """拒绝绕过 wire decoder 手工构造且 CRC 身份不匹配的 record。"""

    try:
        canonical = encode_capture_facts_record(record)
    except (CaptureFactsWireError, TypeError, ValueError) as exc:
        _add_issue(issues, "INVALID_RECORD", path, str(exc))
        return
    payload_crc = int.from_bytes(canonical[76:80], "little")
    header_crc = int.from_bytes(canonical[160:164], "little")
    record_crc = int.from_bytes(canonical[-4:], "little")
    if payload_crc != record.sample_payload_crc32:
        _add_issue(issues, "PAYLOAD_CRC_MISMATCH", path, "record 对象的 payload CRC 身份不一致")
    if header_crc != record.header_crc32:
        _add_issue(issues, "HEADER_CRC_MISMATCH", path, "record 对象的 header CRC 身份不一致")
    if record_crc != record.record_crc32:
        _add_issue(issues, "RECORD_CRC_MISMATCH", path, "record 对象的 record CRC 身份不一致")


def _require_valid_bits(
    record: CaptureFactsWireRecord,
    path: str,
    required: Sequence[tuple[int, str]],
    issues: list[CaptureFactsImportIssue],
) -> None:
    for bit, field_name in required:
        if not record.has(bit):
            _add_issue(
                issues, "MISSING_FIELD", f"{path}.{field_name}",
                "TCF1 valid_fields 未证明该现场事实",
            )


def _logical_wave(
    record: CaptureFactsWireRecord,
    path: str,
    issues: list[CaptureFactsImportIssue],
) -> tuple[int, ...]:
    samples = record.sample_words
    if record.product_mode is CaptureFactsProductMode.I2_FREQUENCY_TUNED:
        if record.metadata_layout is not CaptureFactsMetadataLayout.FREQ_CONTROL_AND_ACCUMULATION:
            _add_issue(issues, "INVALID_METADATA_LAYOUT", f"{path}.metadata_layout", "i2 必须显式声明两字前缀")
            return ()
        if record.metadata_prefix_words != 2 or len(samples) <= 2:
            _add_issue(issues, "INVALID_METADATA_PREFIX", f"{path}.sample_words", "i2 必须有 [控制码,实际累加] 两字前缀和逻辑波形")
            return ()
        if record.actual_frequency_control_code > 0xFFFF or samples[0] != record.actual_frequency_control_code:
            _add_issue(issues, "PREFIX_CONTROL_CODE_MISMATCH", f"{path}.sample_words[0]", "与同帧控制码事实不一致")
        if record.actual_accumulation > 0xFFFF or samples[1] != record.actual_accumulation:
            _add_issue(issues, "PREFIX_ACCUMULATION_MISMATCH", f"{path}.sample_words[1]", "与同帧实际累加事实不一致")
        # 只有明确布局和逐字相等后才把前缀从逻辑波形中剥离。
        return tuple(samples[2:])
    if record.metadata_layout is not CaptureFactsMetadataLayout.NONE or record.metadata_prefix_words != 0:
        _add_issue(issues, "INVALID_METADATA_LAYOUT", f"{path}.metadata_layout", "J58 只接受无元数据前缀的 FIFO 波形")
        return ()
    return tuple(samples)


def _u16be_b64(samples: Sequence[int]) -> str:
    raw = bytearray()
    for value in samples:
        raw.extend(int(value).to_bytes(2, "big", signed=False))
    return base64.b64encode(raw).decode("ascii")


def encode_u16be_b64(samples: Sequence[int]) -> str:
    """按现有数据库契约编码逻辑波形；供实时会话兼容映射复用。"""

    return _u16be_b64(samples)


def import_capture_facts_records(
    context: CaptureCycleContext,
    records: Sequence[CaptureFactsWireRecord],
    *,
    expected_request_id: int | None = None,
) -> CaptureFactsImportResult:
    """严格汇合 S0/S1/S2；任何问题都在调用正式适配器前返回。"""

    issues: list[CaptureFactsImportIssue] = []
    if not isinstance(context, CaptureCycleContext):
        _add_issue(issues, "INVALID_CONTEXT", "context", "必须是冻结 CaptureCycleContext")
        return _blocked(issues)
    if isinstance(records, (bytes, bytearray, memoryview, str)) or not isinstance(records, Sequence):
        _add_issue(issues, "INVALID_RECORDS", "records", "必须是三条已解码 record 的顺序集合")
        return _blocked(issues)
    items = tuple(records)
    if len(items) != 3:
        _add_issue(issues, "STAGE_COUNT_MISMATCH", "records", "必须恰好提供 S0、S1、S2 三条记录")
    valid_items = tuple(item for item in items if isinstance(item, CaptureFactsWireRecord))
    for index, item in enumerate(items):
        if not isinstance(item, CaptureFactsWireRecord):
            _add_issue(issues, "INVALID_RECORD", f"records[{index}]", "必须是 CaptureFactsWireRecord")
    if len(items) != 3 or len(valid_items) != 3:
        return _blocked(issues, valid_items)

    expected_product = _expected_product(context)
    required_bits = _COMMON_REQUIRED_BITS + (
        _I2_REQUIRED_BITS if expected_product is CaptureFactsProductMode.I2_FREQUENCY_TUNED
        else _J58_REQUIRED_BITS
    )
    logical_waves: list[tuple[int, ...]] = []

    for index, record in enumerate(valid_items):
        path = f"S{index}"
        _check_record_crc_identity(record, path, issues)
        if record.stage_id.value != index:
            _add_issue(issues, "STAGE_ORDER_MISMATCH", f"{path}.stage_id", f"期望 S{index}")
        if record.product_mode is not expected_product:
            _add_issue(issues, "PRODUCT_MODE_MISMATCH", f"{path}.product_mode", "与权威 Profile 不一致")
        _require_valid_bits(record, path, required_bits, issues)
        if record.actual_accumulation <= 0:
            _add_issue(issues, "INVALID_FIELD", f"{path}.actual_accumulation", "实际累加必须大于零")
        if expected_product is CaptureFactsProductMode.I2_FREQUENCY_TUNED:
            if record.waveform_semantics is not CaptureFactsWaveformSemantics.RAW_SUM:
                _add_issue(issues, "INVALID_SEMANTICS", f"{path}.waveform_semantics", "i2 生产采集只接受 RAW_SUM")
            if record.actual_frequency_hz <= 0:
                _add_issue(issues, "INVALID_FIELD", f"{path}.actual_frequency_hz", "实际物理频率必须大于零")
        else:
            if record.waveform_semantics is CaptureFactsWaveformSemantics.PER_SHOT_AVERAGE:
                _add_issue(issues, "INVALID_SEMANTICS", f"{path}.waveform_semantics", "J58 exporter 只定义 RAW_SUM 或 FPGA_SNAPSHOT")
            if record.acquisition_flags & ~J58_ACQUISITION_FLAG_KNOWN_MASK:
                _add_issue(issues, "UNKNOWN_ACQUISITION_FLAGS", f"{path}.acquisition_flags", "J58 含未冻结的诊断标志位")
            encrypted = bool(record.acquisition_flags & J58_ACQUISITION_FLAG_ENCRYPTED_4N)
            snapshot = record.waveform_semantics is CaptureFactsWaveformSemantics.FPGA_SNAPSHOT
            if encrypted != snapshot:
                _add_issue(issues, "SNAPSHOT_FLAG_MISMATCH", f"{path}.acquisition_flags", "ENCRYPTED_4N 必须与 FPGA_SNAPSHOT 同时出现")
        logical = _logical_wave(record, path, issues)
        logical_waves.append(logical)

        config = context.profile.stage_configs[index].stage_config
        if record.has(VALID_STAGE_CONFIG_HASH) and record.stage_config_hash_hex != config.stage_config_hash:
            _add_issue(issues, "STAGE_CONFIG_MISMATCH", f"{path}.stage_config_hash", "与权威 Profile 不一致")
        if record.has(VALID_FIRMWARE_BUILD_HASH) and record.firmware_build_hash_hex != context.version.build_hash:
            _add_issue(issues, "FIRMWARE_BUILD_MISMATCH", f"{path}.firmware_build_hash", "与冻结 VersionChain 不一致")
        if record.has(VALID_SAMPLE_WINDOW_START_BINS) and record.sample_window_start_bins != config.sample_window_start_bins:
            _add_issue(issues, "STAGE_CONFIG_MISMATCH", f"{path}.sample_window_start_bins", "与权威 StageConfig 不一致")
        if record.has(VALID_PHYSICAL_BIN_OFFSET_Q16) and record.physical_bin_offset_q16 != config.physical_bin_offset_q16:
            _add_issue(issues, "STAGE_CONFIG_MISMATCH", f"{path}.physical_bin_offset_q16", "与权威 StageConfig 不一致")
        if record.has(VALID_DELAY_Q16_BINS) and record.delay_q16_bins != config.delay_q16_bins:
            _add_issue(issues, "STAGE_CONFIG_MISMATCH", f"{path}.delay_q16_bins", "与权威 StageConfig 不一致")
        if logical and len(logical) != config.wave_sample_count:
            _add_issue(issues, "WAVE_COUNT_MISMATCH", f"{path}.sample_words", f"剥离后要求 {config.wave_sample_count} 点，实际 {len(logical)} 点")
        if record.has(VALID_TEMPERATURE_MDEG_C) and record.temperature_mdeg_c != context.temperature_millic:
            _add_issue(issues, "TEMPERATURE_MISMATCH", f"{path}.temperature_mdeg_c", "与冻结采集条件不一致")
        if (
            expected_product is CaptureFactsProductMode.I2_FREQUENCY_TUNED
            and record.has(VALID_ACTUAL_FREQUENCY_HZ)
        ):
            if config.frequency_low_hz is not None and record.actual_frequency_hz < config.frequency_low_hz:
                _add_issue(issues, "FREQUENCY_OUT_OF_STAGE_RANGE", f"{path}.actual_frequency_hz", "低于 StageConfig 下限")
            if config.frequency_high_hz is not None and record.actual_frequency_hz > config.frequency_high_hz:
                _add_issue(issues, "FREQUENCY_OUT_OF_STAGE_RANGE", f"{path}.actual_frequency_hz", "高于 StageConfig 上限")

        expected_semantics = _WIRE_TO_FRAME_SEMANTICS[record.waveform_semantics]
        expected_layout = _WIRE_TO_FRAME_LAYOUT[record.metadata_layout]
        if context.waveform_semantics is not expected_semantics:
            _add_issue(issues, "SEMANTICS_MISMATCH", f"{path}.waveform_semantics", "与冻结 CaptureCycleContext 不一致")
        if context.metadata_prefix_layout is not expected_layout:
            _add_issue(issues, "METADATA_LAYOUT_MISMATCH", f"{path}.metadata_layout", "与冻结 CaptureCycleContext 不一致")

    first = valid_items[0]
    if any(record.product_mode is not first.product_mode for record in valid_items[1:]):
        _add_issue(issues, "CROSS_STAGE_MISMATCH", "records.product_mode", "S0/S1/S2 产品模式不一致")
    if any(record.request_id != first.request_id for record in valid_items[1:]):
        _add_issue(issues, "CROSS_STAGE_MISMATCH", "records.request_id", "S0/S1/S2 必须属于同一请求")
    if first.request_id == 0:
        _add_issue(issues, "INVALID_FIELD", "S0.request_id", "汇合请求 ID 必须非零")
    if expected_request_id is not None:
        if isinstance(expected_request_id, bool) or not isinstance(expected_request_id, int) or not 1 <= expected_request_id <= 0xFFFFFFFF:
            _add_issue(issues, "INVALID_EXPECTATION", "expected_request_id", "必须位于 1..U32_MAX")
        elif any(record.request_id != expected_request_id for record in valid_items):
            _add_issue(issues, "REQUEST_ID_MISMATCH", "records.request_id", "与调用方冻结请求 ID 不一致")
    if any(record.boot_session_id != first.boot_session_id for record in valid_items[1:]):
        _add_issue(issues, "CROSS_STAGE_MISMATCH", "records.boot_session_id", "S0/S1/S2 启动会话不一致")
    if any(record.firmware_build_hash != first.firmware_build_hash for record in valid_items[1:]):
        _add_issue(issues, "CROSS_STAGE_MISMATCH", "records.firmware_build_hash", "S0/S1/S2 固件构建不一致")
    if any(record.waveform_semantics is not first.waveform_semantics for record in valid_items[1:]):
        _add_issue(issues, "CROSS_STAGE_MISMATCH", "records.waveform_semantics", "三段波形语义不一致")
    if any(record.metadata_layout is not first.metadata_layout for record in valid_items[1:]):
        _add_issue(issues, "CROSS_STAGE_MISMATCH", "records.metadata_layout", "三段元数据布局不一致")
    if valid_items[1].capture_sequence != _next_capture_sequence(valid_items[0].capture_sequence) or valid_items[2].capture_sequence != _next_capture_sequence(valid_items[1].capture_sequence):
        _add_issue(issues, "CAPTURE_SEQUENCE_GAP", "records.capture_sequence", "S0/S1/S2 必须是同一启动会话内连续序号")

    snapshot_present = any(
        record.waveform_semantics is CaptureFactsWaveformSemantics.FPGA_SNAPSHOT
        for record in valid_items
    )
    if snapshot_present and DatasetRole(context.group.dataset_role) is not DatasetRole.DIAGNOSTIC:
        _add_issue(issues, "J58_SNAPSHOT_DIAGNOSTIC_ONLY", "context.group.dataset_role", "J58 FPGA snapshot 只能进入 DIAGNOSTIC，不得进入训练、验证或正式测试")

    if issues:
        return _blocked(issues, valid_items)

    stage_payloads: dict[StageId, Mapping[str, object]] = {}
    frozen_payloads: list[Mapping[str, object]] = []
    for index, (record, logical) in enumerate(zip(valid_items, logical_waves, strict=True)):
        frame_semantics = _WIRE_TO_FRAME_SEMANTICS[record.waveform_semantics]
        frame_layout = _WIRE_TO_FRAME_LAYOUT[record.metadata_layout]
        payload: dict[str, object] = {
            "success": True,
            "actual_accumulation": record.actual_accumulation,
            # 六个正式编组事实全部来自对应 Wire 槽及其 valid 位；
            # 这里不读取 StageConfig 的设置值，也不为零值赋予“已证明”语义。
            "actual_ld_feedback_mv": record.ld_feedback_mv,
            "actual_apd_feedback_mv": record.apd_feedback_mv,
            "actual_window_bins": record.sample_window_start_bins,
            "actual_coordinate_offset_q16": record.physical_bin_offset_q16,
            "actual_delay_q16": record.delay_q16_bins,
            "acquisition_flags": record.acquisition_flags,
            "waveform_semantics": frame_semantics.value,
            "metadata_prefix_layout": frame_layout.value,
            # 现有适配器负责最终 StageCaptureFacts 构造；它会按同一显式布局
            # 再核对并剥离原始 i2 两字前缀，artifact 则只暴露 logical。
            "wave_format": "u16be_b64",
            "wave_b64": _u16be_b64(record.sample_words),
            "wave_count": len(logical),
            "acquisition_complete": True,
            "temperature_millic": record.temperature_mdeg_c,
            "labels": {
                "capture_facts_wire_sequence": str(record.capture_sequence),
                "capture_facts_request_id": str(record.request_id),
                "capture_facts_record_crc32": f"{record.record_crc32:08X}",
                "capture_facts_ld_feedback_mv": str(record.ld_feedback_mv) if record.has(VALID_LD_FEEDBACK_MV) else "",
                "capture_facts_apd_feedback_mv": str(record.apd_feedback_mv) if record.has(VALID_APD_FEEDBACK_MV) else "",
                "capture_facts_acquisition_flags": f"0x{record.acquisition_flags:08X}" if record.has(VALID_ACQUISITION_FLAGS) else "",
            },
        }
        if record.has(VALID_ACTUAL_FREQUENCY_HZ):
            payload["actual_frequency_hz"] = record.actual_frequency_hz
        if record.has(VALID_FREQUENCY_CONTROL_CODE):
            payload["actual_frequency_control_code"] = record.actual_frequency_control_code
        frozen = _freeze_payload(payload)
        stage_payloads[StageId(index)] = frozen
        frozen_payloads.append(frozen)

    # 这是唯一允许调用既有正式适配器的位置；上方任一事实问题都会提前返回。
    try:
        adaptation = adapt_frozen_capture_cycle(context, stage_payloads)
    except (CaptureCycleContextError, ValueError, TypeError) as exc:
        _add_issue(issues, "ADAPTER_REJECTED", "adapt_frozen_capture_cycle", str(exc))
        return _blocked(issues, valid_items)
    if not adaptation.ready:
        for issue in adaptation.issues:
            _add_issue(issues, issue.code, issue.path, issue.detail)
        if not issues:
            _add_issue(issues, "ADAPTER_REJECTED", "adapt_frozen_capture_cycle", adaptation.status)
        return _blocked(issues, valid_items)

    artifact = CaptureFactsImportArtifact(
        schema_version=1,
        product_mode=first.product_mode,
        request_id=first.request_id,
        boot_session_id=first.boot_session_id,
        records=valid_items,
        logical_waves_u16=tuple(logical_waves),
        stage_payloads=tuple(frozen_payloads),
        adaptation=adaptation,
    )
    return CaptureFactsImportResult(
        status=CAPTURE_FACTS_READY, issues=(), records=valid_items, artifact=artifact
    )


def import_capture_facts(
    context: CaptureCycleContext,
    records: Sequence[CaptureFactsWireRecord],
    *,
    expected_request_id: int | None = None,
) -> CaptureFactsImportResult:
    """公开短名称，语义与 import_capture_facts_records 完全相同。"""

    return import_capture_facts_records(
        context, records, expected_request_id=expected_request_id
    )


def import_capture_facts_wire(
    context: CaptureCycleContext,
    chunks: bytes | bytearray | memoryview | Iterable[bytes | bytearray | memoryview],
    *,
    expected_request_id: int | None = None,
) -> CaptureFactsImportResult:
    """增量解码一条内存字节流后执行同一严格三段汇合。"""

    parser = CaptureFactsIncrementalParser()
    records: list[CaptureFactsWireRecord] = []
    source = (chunks,) if isinstance(chunks, (bytes, bytearray, memoryview)) else chunks
    try:
        for chunk in source:
            records.extend(parser.feed(chunk))
        records.extend(parser.finalize())
    except (CaptureFactsWireError, TypeError) as exc:
        code = exc.code if isinstance(exc, CaptureFactsWireError) else "INVALID_WIRE_INPUT"
        return _blocked(
            (CaptureFactsImportIssue(code=code, path="wire", detail=str(exc)),),
            records,
        )
    return import_capture_facts_records(
        context, tuple(records), expected_request_id=expected_request_id
    )


class CaptureFactsImportService:
    """有状态增量入口；finalize 只执行一次且不持有外部资源。"""

    def __init__(
        self, context: CaptureCycleContext, *, expected_request_id: int | None = None
    ) -> None:
        if not isinstance(context, CaptureCycleContext):
            raise TypeError("context 必须是 CaptureCycleContext")
        self._context = context
        self._expected_request_id = expected_request_id
        self._parser = CaptureFactsIncrementalParser()
        self._records: list[CaptureFactsWireRecord] = []
        self._finished = False

    @property
    def records(self) -> tuple[CaptureFactsWireRecord, ...]:
        return tuple(self._records)

    def feed(self, chunk: bytes | bytearray | memoryview) -> tuple[CaptureFactsWireRecord, ...]:
        if self._finished:
            raise RuntimeError("CaptureFactsImportService 已 finalize")
        parsed = self._parser.feed(chunk)
        self._records.extend(parsed)
        return parsed

    def finalize(self) -> CaptureFactsImportResult:
        if self._finished:
            raise RuntimeError("CaptureFactsImportService 已 finalize")
        self._finished = True
        try:
            self._records.extend(self._parser.finalize())
        except CaptureFactsWireError as exc:
            return _blocked(
                (CaptureFactsImportIssue(exc.code, "wire", str(exc)),), self._records
            )
        return import_capture_facts_records(
            self._context,
            tuple(self._records),
            expected_request_id=self._expected_request_id,
        )


CaptureFactsWireImportService = CaptureFactsImportService


__all__ = [
    "BLOCKED_BY_CAPTURE_FACTS", "CAPTURE_FACTS_BLOCKED",
    "CAPTURE_FACTS_READY", "CaptureFactsImportArtifact",
    "CaptureFactsImportIssue", "CaptureFactsImportResult",
    "CaptureFactsImportService", "CaptureFactsWireImportService",
    "encode_u16be_b64",
    "J58_ACQUISITION_FLAG_ENCRYPTED_4N",
    "J58_ACQUISITION_FLAG_KNOWN_MASK",
    "J58_ACQUISITION_FLAG_RAIN_PATH", "import_capture_facts",
    "import_capture_facts_records", "import_capture_facts_wire",
]
