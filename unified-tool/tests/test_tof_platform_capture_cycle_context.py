from __future__ import annotations

import base64
from copy import deepcopy

import pytest

from core.tof_platform.capture_cycle_context import (
    CaptureCycleContextError,
    adapt_frozen_capture_cycle,
    bind_stage_payload,
    freeze_capture_cycle,
)
from core.tof_platform.frame_contract import (
    MetadataPrefixLayout,
    StageId,
    WaveformSemantics,
)
from core.tof_platform.slipway_capture_adapter import (
    ADAPTER_BLOCKED,
    ADAPTER_READY,
)
from tests.test_tof_platform_capture_bundle_builder import _group, _version
from tests.test_tof_platform_data_router import _profile


def _wave_b64(words: tuple[int, ...]) -> str:
    raw = b"".join(value.to_bytes(2, "big") for value in words)
    return base64.b64encode(raw).decode("ascii")


def _context():
    profile = _profile()
    return freeze_capture_cycle(
        _group(profile),
        profile,
        _version(),
        truth_mm=10_000,
        reflectance_percent=10.0,
        temperature_millic=25_000,
        range_mode="FORCED_STAGE",
        target_mode="B",
        environment_mode="NORMAL",
        waveform_semantics=WaveformSemantics.RAW_SUM,
        metadata_prefix_layout=MetadataPrefixLayout.NONE,
        capture_id_prefix="cycle-0001",
        capture_sequence_start=901,
        labels={"scene": "SINGLE_TARGET", "matrix": "10pct"},
    )


def _raw_stage(context, stage: StageId) -> dict[str, object]:
    config = context.profile.stage_configs[int(stage)].stage_config
    wave = (int(stage) + 1, 100, 200, 300)
    return {
        "success": True,
        "actual_accumulation": config.accumulation_budget,
        "add_num_wave": config.accumulation_budget,
        "actual_frequency_hz": config.frequency_set_hz,
        "actual_frequency_control_code": config.frequency_set_control_code,
        "freq_raw": config.frequency_set_control_code,
        "wave_format": "u16be_b64",
        "wave_b64": _wave_b64(wave),
        "wave_count": len(wave),
        "acquisition_complete": True,
        "labels": {"provider": "fixture"},
    }


def test_freeze_builds_three_explicit_requests_without_actual_fields() -> None:
    """采集前快照包含身份和planned值，但不伪造任何现场actual值。"""

    context = _context()
    request = context.request_metadata(StageId.S1)

    assert tuple(item.stage_id for item in context.stages) == tuple(StageId)
    assert request["force_stage"] == 1
    assert request["stage_cycle_index"] == 2
    assert request["protocol_cycle"] == "S0S1S2"
    assert request["planned_accumulation"] > 0
    assert "actual_accumulation" not in request
    assert "actual_frequency_hz" not in request


def test_full_observations_reach_formal_adapter_and_t1_contract() -> None:
    """完整现场观测经冻结上下文绑定后可走通严格三段构建链。"""

    context = _context()
    result = adapt_frozen_capture_cycle(
        context,
        {stage: _raw_stage(context, stage) for stage in StageId},
    )

    assert result.status == ADAPTER_READY
    assert result.built is not None
    assert result.built.bundle.truth_group_id == context.group.truth_group_id
    assert result.built.bundle.slots[2].frame.labels["provider"] == "fixture"


def test_nested_provider_result_is_bound_without_mutating_input() -> None:
    """兼容现有result包装，原始返回对象保持不变。"""

    context = _context()
    raw = {"transport": "serial", "result": _raw_stage(context, StageId.S0)}
    original = deepcopy(raw)
    bound = bind_stage_payload(context, StageId.S0, raw)

    assert raw == original
    assert bound["transport"] == "serial"
    assert bound["result"]["experiment_id"] == context.group.experiment_id
    assert bound["result"]["labels"]["provider"] == "fixture"


def test_legacy_observation_stays_blocked_instead_of_fabricating_actuals() -> None:
    """旧返回只有add_num_wave/freq_raw时仍列出补采字段，不能伪装正式T1。"""

    context = _context()
    payloads = {}
    for stage in StageId:
        raw = _raw_stage(context, stage)
        raw.pop("actual_accumulation")
        raw.pop("actual_frequency_hz")
        raw.pop("actual_frequency_control_code")
        payloads[stage] = raw

    result = adapt_frozen_capture_cycle(context, payloads)

    assert result.status == ADAPTER_BLOCKED
    assert result.built is None
    assert "S0.actual_accumulation" in result.missing_fields
    assert "S0.actual_frequency_hz" in result.missing_fields


@pytest.mark.parametrize(
    "key,bad_value",
    [
        ("truth_group_id", "foreign-group"),
        ("force_stage", 2),
        ("stage_config_hash", "E" * 64),
        ("truth_mm", 10_001),
    ],
)
def test_provider_cannot_override_frozen_identity(key: str, bad_value: object) -> None:
    """设备或旧接口回显与采集计划冲突时，在调用适配器前失败关闭。"""

    context = _context()
    raw = _raw_stage(context, StageId.S0)
    raw[key] = bad_value

    with pytest.raises(CaptureCycleContextError, match="冲突"):
        bind_stage_payload(context, StageId.S0, raw)


def test_stage_mapping_requires_all_three_explicit_keys() -> None:
    """禁止按数组位置猜缺失阶段，也禁止跨条件补帧。"""

    context = _context()
    with pytest.raises(CaptureCycleContextError, match="S0、S1、S2"):
        adapt_frozen_capture_cycle(
            context,
            {StageId.S0: _raw_stage(context, StageId.S0)},
        )


def test_context_rejects_profile_identity_drift() -> None:
    """冻结时即绑定权威Profile，不能用另一份hash包装当前StageConfig。"""

    profile = _profile()
    bad_group = deepcopy(_group(profile))
    object.__setattr__(bad_group, "profile_hash", "F" * 64)
    with pytest.raises(CaptureCycleContextError, match="profile_hash"):
        freeze_capture_cycle(
            bad_group,
            profile,
            _version(),
            truth_mm=10_000,
            reflectance_percent=10.0,
            temperature_millic=25_000,
            range_mode="FORCED_STAGE",
            target_mode="B",
            environment_mode="NORMAL",
            waveform_semantics=WaveformSemantics.RAW_SUM,
            metadata_prefix_layout=MetadataPrefixLayout.NONE,
            capture_id_prefix="bad",
            capture_sequence_start=1001,
        )
