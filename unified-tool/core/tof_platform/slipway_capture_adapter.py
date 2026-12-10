"""把滑台强制 S0/S1/S2 载荷严格适配为正式三段采集事务。

适配器只接受协议或采集编排显式声明的事实，不比较波形前两个数值猜前缀，
也不把 freq_raw 冒充实际 Hz。契约缺失时返回 BLOCKED_BY_CONTRACT，并列出
补采字段；只有全部字段通过后才调用 capture_bundle_builder。
"""

from __future__ import annotations

import base64
import binascii
import math
import zlib
from dataclasses import dataclass
from typing import Mapping, Sequence

from .capture_bundle_builder import (
    BuiltCaptureTransaction,
    CaptureBundleBuildError,
    CaptureGroupFacts,
    StageCaptureFacts,
    build_capture_bundle,
)
from .frame_contract import (
    DatasetRole,
    MetadataPrefixLayout,
    SourceKind,
    StageId,
    VersionChain,
    WaveformSemantics,
)
from .profile_contract import ProductMode, ProfileContent


ADAPTER_READY = "READY"
ADAPTER_BLOCKED = "BLOCKED_BY_CONTRACT"


@dataclass(frozen=True)
class SlipwayContractIssue:
    """一个可直接显示并路由为补采任务的契约问题。"""

    code: str
    path: str
    detail: str


@dataclass(frozen=True)
class SlipwayAdaptationResult:
    """失败时 built 永远为空，禁止部分三段事务向后泄漏。"""

    status: str
    issues: tuple[SlipwayContractIssue, ...]
    built: BuiltCaptureTransaction | None

    @property
    def ready(self) -> bool:
        return self.status == ADAPTER_READY and self.built is not None

    @property
    def missing_fields(self) -> tuple[str, ...]:
        return tuple(
            issue.path for issue in self.issues if issue.code == "MISSING_FIELD"
        )


def _issue(
    issues: list[SlipwayContractIssue], code: str, path: str, detail: str
) -> None:
    issues.append(SlipwayContractIssue(code=code, path=path, detail=detail))


def _body(value: object, index: int, issues: list[SlipwayContractIssue]):
    if not isinstance(value, Mapping):
        _issue(issues, "INVALID_PAYLOAD", f"S{index}", "阶段载荷必须是对象")
        return None
    nested = value.get("result")
    if nested is not None:
        if not isinstance(nested, Mapping):
            _issue(issues, "INVALID_PAYLOAD", f"S{index}.result", "result 必须是对象")
            return None
        return nested
    return value


def _required(data: Mapping[str, object], key: str, path: str, issues):
    if key not in data or data[key] is None or (
        isinstance(data[key], str) and not data[key].strip()
    ):
        _issue(issues, "MISSING_FIELD", f"{path}.{key}", "必须由采集端显式提供")
        return None
    return data[key]


def _integer(value: object, path: str, issues, *, minimum=None, maximum=None):
    if isinstance(value, bool):
        _issue(issues, "INVALID_FIELD", path, "布尔值不能作为整数")
        return None
    try:
        result = int(value)
    except (TypeError, ValueError):
        _issue(issues, "INVALID_FIELD", path, "必须是整数")
        return None
    if minimum is not None and result < minimum:
        _issue(issues, "INVALID_FIELD", path, f"必须不小于 {minimum}")
        return None
    if maximum is not None and result > maximum:
        _issue(issues, "INVALID_FIELD", path, f"必须不大于 {maximum}")
        return None
    return result


def _number(value: object, path: str, issues, *, minimum=None, maximum=None):
    try:
        result = float(value)
    except (TypeError, ValueError):
        _issue(issues, "INVALID_FIELD", path, "必须是有限数值")
        return None
    if not math.isfinite(result):
        _issue(issues, "INVALID_FIELD", path, "必须是有限数值")
        return None
    if minimum is not None and result < minimum:
        _issue(issues, "INVALID_FIELD", path, f"必须不小于 {minimum}")
        return None
    if maximum is not None and result > maximum:
        _issue(issues, "INVALID_FIELD", path, f"必须不大于 {maximum}")
        return None
    return result


def _text(value: object, path: str, issues):
    if not isinstance(value, str) or not value.strip():
        _issue(issues, "INVALID_FIELD", path, "必须是非空文本")
        return None
    return value.strip()


def _enum(enum_type, value: object, path: str, issues):
    try:
        return enum_type(value)
    except (TypeError, ValueError):
        _issue(issues, "INVALID_FIELD", path, f"非法 {enum_type.__name__}")
        return None


def _decode_wave(
    data: Mapping[str, object],
    path: str,
    layout: MetadataPrefixLayout | None,
    accumulation: int | None,
    control_code: int | None,
    expected_samples: int,
    issues: list[SlipwayContractIssue],
):
    wave_format = _required(data, "wave_format", path, issues)
    if wave_format is not None and str(wave_format).lower() != "u16be_b64":
        _issue(issues, "WAVE_FORMAT_UNSUPPORTED", f"{path}.wave_format", "只接受 u16be_b64")
    encoded = _required(data, "wave_b64", path, issues)
    if not isinstance(encoded, str) or not encoded:
        return None
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        _issue(issues, "WAVE_DECODE_FAILED", f"{path}.wave_b64", "Base64 非法")
        return None
    if len(raw) == 0 or len(raw) % 2:
        _issue(issues, "WAVE_DECODE_FAILED", f"{path}.wave_b64", "字节数必须为非零偶数")
        return None
    words = tuple(int.from_bytes(raw[i:i + 2], "big") for i in range(0, len(raw), 2))
    if layout is MetadataPrefixLayout.FREQ_CONTROL_AND_ACCUMULATION:
        if len(words) < 3:
            _issue(issues, "WAVE_PREFIX_INVALID", f"{path}.wave_b64", "前缀后没有波形样本")
            return None
        if control_code is None or words[0] != control_code:
            _issue(issues, "WAVE_PREFIX_MISMATCH", f"{path}.wave_b64[0]", "频率控制码前缀不一致")
        if accumulation is None or words[1] != accumulation:
            _issue(issues, "WAVE_PREFIX_MISMATCH", f"{path}.wave_b64[1]", "累加前缀不一致")
        words = words[2:]
    elif layout is not MetadataPrefixLayout.NONE:
        return None
    declared_count = data.get("wave_count")
    if declared_count is not None:
        count = _integer(declared_count, f"{path}.wave_count", issues, minimum=1)
        if count is not None and count != len(words):
            _issue(issues, "WAVE_COUNT_MISMATCH", f"{path}.wave_count", "声明点数与前缀处理后的波形不一致")
    if len(words) != expected_samples:
        _issue(issues, "WAVE_COUNT_MISMATCH", f"{path}.wave_b64", f"权威 StageConfig 要求 {expected_samples} 点")
    return words


def _blocked(issues: list[SlipwayContractIssue]) -> SlipwayAdaptationResult:
    unique = []
    seen = set()
    for item in issues:
        key = (item.code, item.path, item.detail)
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return SlipwayAdaptationResult(ADAPTER_BLOCKED, tuple(unique), None)


def adapt_slipway_stage_cycle(
    payloads: Sequence[Mapping[str, object]],
    group: CaptureGroupFacts,
    profile: ProfileContent,
    version: VersionChain,
) -> SlipwayAdaptationResult:
    """严格适配同一真值组的 S0/S1/S2；缺字段时只返回补采清单。"""

    issues: list[SlipwayContractIssue] = []
    if not isinstance(group, CaptureGroupFacts):
        _issue(issues, "INVALID_GROUP", "group", "必须是 CaptureGroupFacts")
    if not isinstance(profile, ProfileContent):
        _issue(issues, "INVALID_PROFILE", "profile", "必须是权威 ProfileContent")
    if not isinstance(version, VersionChain):
        _issue(issues, "MISSING_FIELD", "version", "必须显式提供完整 VersionChain")
    items = tuple(payloads) if isinstance(payloads, Sequence) else ()
    if len(items) != 3:
        _issue(issues, "STAGE_COUNT_MISMATCH", "payloads", "必须恰好提供 S0、S1、S2")
    if issues:
        return _blocked(issues)

    stage_facts = []
    identity_fields = (
        "experiment_id", "recipe_id", "truth_group_id", "repeat_id",
        "hardware_param_set_id", "profile_hash",
    )
    expected_identity = {
        name: str(getattr(group, name)) for name in identity_fields
    }
    expected_identity["dataset_role"] = DatasetRole(group.dataset_role).value

    for stage_index, raw_payload in enumerate(items):
        path = f"S{stage_index}"
        data = _body(raw_payload, stage_index, issues)
        if data is None:
            continue
        if data.get("success") is not True:
            _issue(issues, "CAPTURE_FAILED", f"{path}.success", "阶段采集没有成功")
        for name, expected in expected_identity.items():
            value = _required(data, name, path, issues)
            if value is not None:
                actual = str(value).strip()
                if name in ("profile_hash", "hardware_param_set_id"):
                    actual, expected = actual.upper(), expected.upper()
                if actual != expected:
                    _issue(issues, "IDENTITY_MISMATCH", f"{path}.{name}", "与组头身份不一致")
        forced_stage = _integer(_required(data, "force_stage", path, issues), f"{path}.force_stage", issues, minimum=0, maximum=2)
        if forced_stage is not None and forced_stage != stage_index:
            _issue(issues, "STAGE_ORDER_MISMATCH", f"{path}.force_stage", f"期望 S{stage_index}")
        cycle_index = _integer(_required(data, "stage_cycle_index", path, issues), f"{path}.stage_cycle_index", issues, minimum=1, maximum=3)
        if cycle_index is not None and cycle_index != stage_index + 1:
            _issue(issues, "STAGE_ORDER_MISMATCH", f"{path}.stage_cycle_index", "三段周期顺序不一致")
        cycle_count = _integer(_required(data, "stage_cycle_count", path, issues), f"{path}.stage_cycle_count", issues, minimum=3, maximum=3)
        cycle = _text(_required(data, "protocol_cycle", path, issues), f"{path}.protocol_cycle", issues)
        if cycle is not None and "".join(ch for ch in cycle.upper() if ch.isalnum()) != "S0S1S2":
            _issue(issues, "STAGE_CYCLE_MISMATCH", f"{path}.protocol_cycle", "必须声明 S0S1S2")

        config = profile.stage_configs[stage_index].stage_config
        config_hash = _text(_required(data, "stage_config_hash", path, issues), f"{path}.stage_config_hash", issues)
        if config_hash is not None and config_hash.upper() != config.stage_config_hash:
            _issue(issues, "STAGE_CONFIG_MISMATCH", f"{path}.stage_config_hash", "与权威 Profile 不一致")
        profile_version = _integer(_required(data, "profile_version", path, issues), f"{path}.profile_version", issues, minimum=1)
        if profile_version is not None and profile_version != config.profile_version:
            _issue(issues, "STAGE_CONFIG_MISMATCH", f"{path}.profile_version", "与权威 Profile 不一致")

        capture_id = _text(_required(data, "capture_id", path, issues), f"{path}.capture_id", issues)
        capture_sequence = _integer(_required(data, "capture_sequence", path, issues), f"{path}.capture_sequence", issues, minimum=1, maximum=0xFFFFFFFF)
        accumulation = _integer(_required(data, "actual_accumulation", path, issues), f"{path}.actual_accumulation", issues, minimum=1)
        if data.get("add_num_wave") is not None:
            add_raw = _integer(data.get("add_num_wave"), f"{path}.add_num_wave", issues, minimum=1)
            if add_raw is not None and accumulation is not None and add_raw != accumulation:
                _issue(issues, "ACCUMULATION_MISMATCH", f"{path}.add_num_wave", "与显式实际累加不一致")
        control_source = data.get("actual_frequency_control_code", data.get("freq_raw"))
        control_code = None if control_source is None else _integer(control_source, f"{path}.actual_frequency_control_code", issues, minimum=0, maximum=0xFFFF)
        if data.get("actual_frequency_control_code") is not None and data.get("freq_raw") is not None:
            raw_code = _integer(data.get("freq_raw"), f"{path}.freq_raw", issues, minimum=0, maximum=0xFFFF)
            if raw_code is not None and control_code is not None and raw_code != control_code:
                _issue(issues, "FREQUENCY_CONTROL_MISMATCH", f"{path}.freq_raw", "与显式控制码不一致")
        frequency_hz = None
        if profile.product_mode == ProductMode.FREQUENCY_TUNED:
            if data.get("actual_frequency_hz") is not None:
                frequency_hz = _integer(data.get("actual_frequency_hz"), f"{path}.actual_frequency_hz", issues, minimum=1)
            if frequency_hz is None and control_source is None:
                _issue(issues, "MISSING_FIELD", f"{path}.frequency_axis", "调频采集必须提供实际Hz或控制码")
        elif data.get("actual_frequency_hz") is not None:
            frequency_hz = _integer(data.get("actual_frequency_hz"), f"{path}.actual_frequency_hz", issues, minimum=1)
        actual_ld_feedback_mv = _integer(
            _required(data, "actual_ld_feedback_mv", path, issues),
            f"{path}.actual_ld_feedback_mv", issues, minimum=0, maximum=0xFFFFFFFF,
        )
        actual_apd_feedback_mv = _integer(
            _required(data, "actual_apd_feedback_mv", path, issues),
            f"{path}.actual_apd_feedback_mv", issues, minimum=0, maximum=0xFFFFFFFF,
        )
        actual_window_bins = _integer(
            _required(data, "actual_window_bins", path, issues),
            f"{path}.actual_window_bins", issues, minimum=-(1 << 31), maximum=(1 << 31) - 1,
        )
        actual_coordinate_offset_q16 = _integer(
            _required(data, "actual_coordinate_offset_q16", path, issues),
            f"{path}.actual_coordinate_offset_q16", issues, minimum=-(1 << 31), maximum=(1 << 31) - 1,
        )
        actual_delay_q16 = _integer(
            _required(data, "actual_delay_q16", path, issues),
            f"{path}.actual_delay_q16", issues, minimum=-(1 << 31), maximum=(1 << 31) - 1,
        )
        # flags 是采集事务返回的位图，force_stage 只描述编排意图，两者绝不互相推导。
        acquisition_flags = _integer(
            _required(data, "acquisition_flags", path, issues),
            f"{path}.acquisition_flags", issues, minimum=0, maximum=0xFFFFFFFF,
        )

        semantics = _enum(WaveformSemantics, _required(data, "waveform_semantics", path, issues), f"{path}.waveform_semantics", issues)
        layout = _enum(MetadataPrefixLayout, _required(data, "metadata_prefix_layout", path, issues), f"{path}.metadata_prefix_layout", issues)
        if semantics is WaveformSemantics.UNKNOWN:
            _issue(issues, "UNKNOWN_SEMANTICS", f"{path}.waveform_semantics", "禁止猜测波形尺度")
        if layout is MetadataPrefixLayout.UNKNOWN:
            _issue(issues, "UNKNOWN_PREFIX", f"{path}.metadata_prefix_layout", "禁止启发式剥离前缀")
        wave = _decode_wave(data, path, layout, accumulation, control_code, config.wave_sample_count, issues)

        truth_mm = _integer(_required(data, "truth_mm", path, issues), f"{path}.truth_mm", issues, minimum=0)
        reflectance = _number(_required(data, "reflectance_percent", path, issues), f"{path}.reflectance_percent", issues, minimum=0, maximum=100)
        temperature = _integer(_required(data, "temperature_millic", path, issues), f"{path}.temperature_millic", issues)
        range_mode = _text(_required(data, "range_mode", path, issues), f"{path}.range_mode", issues)
        target_mode = _text(_required(data, "target_mode", path, issues), f"{path}.target_mode", issues)
        environment_mode = _text(_required(data, "environment_mode", path, issues), f"{path}.environment_mode", issues)
        acquisition_complete = data.get("acquisition_complete")
        if acquisition_complete is not True:
            code = "MISSING_FIELD" if "acquisition_complete" not in data else "CAPTURE_INCOMPLETE"
            _issue(issues, code, f"{path}.acquisition_complete", "必须显式为 true")
        labels = data.get("labels", {})
        if not isinstance(labels, Mapping):
            _issue(issues, "INVALID_FIELD", f"{path}.labels", "必须是键值对象")
            labels = {}
        if any(value is None for value in (
            capture_id, capture_sequence, accumulation, config_hash, profile_version,
            semantics, layout, wave, truth_mm, reflectance, temperature, range_mode,
            target_mode, environment_mode, actual_ld_feedback_mv,
            actual_apd_feedback_mv, actual_window_bins,
            actual_coordinate_offset_q16, actual_delay_q16, acquisition_flags,
        )):
            continue
        stage_facts.append(StageCaptureFacts(
            stage_id=StageId(stage_index), capture_id=capture_id,
            capture_sequence=capture_sequence, source_kind=SourceKind.SLIPWAY_LIVE,
            version=version, stage_config_hash=config_hash,
            profile_version=profile_version, forced_stage=True,
            range_mode=range_mode, target_mode=target_mode,
            environment_mode=environment_mode, waveform_semantics=semantics,
            # _decode_wave 已核对并剥离 i2 的[频率控制码,实际累加]前缀；
            # 进入标准 FrameEnvelope 的 wave_u16 只剩逻辑波形，因此布局必须
            # 固定为 NONE。控制码和累加仍由上方两个独立同帧字段完整保留。
            metadata_prefix_layout=MetadataPrefixLayout.NONE,
            actual_accumulation=accumulation,
            actual_frequency_hz=frequency_hz,
            actual_frequency_control_code=control_code, wave_u16=wave,
            wave_crc32=zlib.crc32(b"".join(value.to_bytes(2, "big") for value in wave)) & 0xFFFFFFFF,
            acquisition_complete=True, truth_mm=truth_mm,
            reflectance_percent=reflectance, temperature_millic=temperature,
            labels={str(key): str(value) for key, value in labels.items()},
            actual_ld_feedback_mv=actual_ld_feedback_mv,
            actual_apd_feedback_mv=actual_apd_feedback_mv,
            actual_window_bins=actual_window_bins,
            actual_coordinate_offset_q16=actual_coordinate_offset_q16,
            actual_delay_q16=actual_delay_q16,
            acquisition_flags=acquisition_flags,
        ))

    if issues or len(stage_facts) != 3:
        return _blocked(issues)
    try:
        built = build_capture_bundle(group, tuple(stage_facts), profile)
    except (CaptureBundleBuildError, ValueError) as exc:
        _issue(issues, "BUNDLE_BUILD_REJECTED", "bundle", str(exc))
        return _blocked(issues)
    return SlipwayAdaptationResult(ADAPTER_READY, (), built)


__all__ = [
    "ADAPTER_BLOCKED", "ADAPTER_READY", "SlipwayAdaptationResult",
    "SlipwayContractIssue", "adapt_slipway_stage_cycle",
]
