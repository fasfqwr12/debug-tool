from __future__ import annotations

import base64
from copy import deepcopy

from core.tof_platform.frame_contract import (
    DatasetRole,
    MetadataPrefixLayout,
    StageId,
    WaveformSemantics,
)
from core.tof_platform.slipway_capture_adapter import (
    ADAPTER_BLOCKED,
    ADAPTER_READY,
    adapt_slipway_stage_cycle,
)
from tests.test_tof_platform_capture_bundle_builder import _group, _version
from tests.test_tof_platform_data_router import _profile


def _wave_b64(words: tuple[int, ...]) -> str:
    """协议波形固定按大端 U16 编码，测试不借用生产解码函数。"""

    raw = b"".join(value.to_bytes(2, "big") for value in words)
    return base64.b64encode(raw).decode("ascii")


def _complete_payloads(*, nested: bool = False):
    """构造同一真值组的完整 S0/S1/S2 强制采集载荷。"""

    profile = _profile()
    group = _group(profile)
    payloads = []
    for stage_profile in profile.stage_configs:
        config = stage_profile.stage_config
        stage = config.stage_id
        wave = (int(stage) + 1, 100, 200, 300)
        payload = {
            "success": True,
            "experiment_id": group.experiment_id,
            "recipe_id": group.recipe_id,
            "truth_group_id": group.truth_group_id,
            "repeat_id": group.repeat_id,
            "dataset_role": DatasetRole(group.dataset_role).value,
            "hardware_param_set_id": group.hardware_param_set_id,
            "profile_hash": group.profile_hash,
            "force_stage": int(stage),
            "stage_cycle_index": int(stage) + 1,
            "stage_cycle_count": 3,
            "protocol_cycle": "S0S1S2",
            "stage_config_hash": config.stage_config_hash,
            "profile_version": config.profile_version,
            "capture_id": f"slipway-capture-{stage.name.lower()}",
            "capture_sequence": 801 + int(stage),
            "actual_accumulation": config.accumulation_budget,
            "add_num_wave": config.accumulation_budget,
            "actual_frequency_hz": config.frequency_set_hz,
            "actual_frequency_control_code": config.frequency_set_control_code,
            "freq_raw": config.frequency_set_control_code,
            "waveform_semantics": WaveformSemantics.RAW_SUM.value,
            "metadata_prefix_layout": MetadataPrefixLayout.NONE.value,
            "wave_format": "u16be_b64",
            "wave_b64": _wave_b64(wave),
            "wave_count": len(wave),
            "truth_mm": 10_000,
            "reflectance_percent": 10.0,
            "temperature_millic": 25_000,
            "range_mode": "FORCED_STAGE",
            "target_mode": "B",
            "environment_mode": "NORMAL",
            "acquisition_complete": True,
            "labels": {"scene": "SINGLE_TARGET", "stage": stage.name},
        }
        payloads.append({"result": payload} if nested else payload)
    return profile, group, payloads


def test_complete_three_stage_cycle_builds_formal_bundle() -> None:
    """完整显式载荷可形成正式三段事务，不需要启发式补字段。"""

    profile, group, payloads = _complete_payloads()
    result = adapt_slipway_stage_cycle(payloads, group, profile, _version())

    assert result.status == ADAPTER_READY
    assert result.ready is True
    assert result.issues == ()
    assert result.built is not None
    assert tuple(slot.stage_id for slot in result.built.bundle.slots) == (
        StageId.S0,
        StageId.S1,
        StageId.S2,
    )
    assert result.built.bundle.truth_group_id == group.truth_group_id


def test_nested_protocol_result_is_accepted_without_changing_semantics() -> None:
    """兼容现有接口的 result 包装，但所有正式字段仍必须位于结果体内。"""

    profile, group, payloads = _complete_payloads(nested=True)
    result = adapt_slipway_stage_cycle(payloads, group, profile, _version())

    assert result.status == ADAPTER_READY
    assert result.built is not None
    assert result.built.bundle.slots[0].frame.wave_u16 == (1, 100, 200, 300)


def test_declared_metadata_prefix_is_verified_then_removed() -> None:
    """协议明确声明前缀时，先核对控制码和累加，再剥离两个元数据字。"""

    profile, group, payloads = _complete_payloads()
    for index, payload in enumerate(payloads):
        wave = (index + 1, 100, 200, 300)
        words = (
            int(payload["actual_frequency_control_code"]),
            int(payload["actual_accumulation"]),
            *wave,
        )
        payload["metadata_prefix_layout"] = (
            MetadataPrefixLayout.FREQ_CONTROL_AND_ACCUMULATION.value
        )
        payload["wave_b64"] = _wave_b64(words)
        payload["wave_count"] = len(wave)

    result = adapt_slipway_stage_cycle(payloads, group, profile, _version())

    assert result.status == ADAPTER_READY
    assert result.built is not None
    assert result.built.bundle.slots[1].frame.wave_u16 == (2, 100, 200, 300)


def test_adapter_never_guesses_undeclared_prefix_from_values() -> None:
    """layout=NONE 时即使前两点恰好等于控制码和累加，也不得自动剥离。"""

    profile, group, payloads = _complete_payloads()
    payload = payloads[0]
    payload["wave_b64"] = _wave_b64(
        (
            int(payload["actual_frequency_control_code"]),
            int(payload["actual_accumulation"]),
            1,
            100,
            200,
            300,
        )
    )

    result = adapt_slipway_stage_cycle(payloads, group, profile, _version())

    assert result.status == ADAPTER_BLOCKED
    assert result.built is None
    assert any(issue.code == "WAVE_COUNT_MISMATCH" for issue in result.issues)


def test_legacy_wave_payload_is_diagnostic_only_and_lists_missing_contract() -> None:
    """旧接口有波形也不能伪装成 T1，必须返回明确补采字段。"""

    profile, group, complete = _complete_payloads()
    legacy = []
    for index, payload in enumerate(complete):
        legacy.append(
            {
                "success": True,
                "force_stage": index,
                "freq_raw": payload["freq_raw"],
                "add_num_wave": payload["add_num_wave"],
                "wave_format": payload["wave_format"],
                "wave_b64": payload["wave_b64"],
                "wave_count": payload["wave_count"],
                "truth_mm": payload["truth_mm"],
                "reflectance_percent": payload["reflectance_percent"],
            }
        )

    result = adapt_slipway_stage_cycle(legacy, group, profile, _version())

    assert result.status == ADAPTER_BLOCKED
    assert result.built is None
    assert "S0.experiment_id" in result.missing_fields
    assert "S0.stage_config_hash" in result.missing_fields
    assert "S0.actual_frequency_hz" in result.missing_fields
    assert "S0.waveform_semantics" in result.missing_fields
    assert "S0.metadata_prefix_layout" in result.missing_fields


def test_cross_stage_truth_mismatch_is_rejected_by_bundle_builder() -> None:
    """三个载荷字段各自完整，但跨阶段真值不一致仍不能组成一个训练组。"""

    profile, group, payloads = _complete_payloads()
    payloads = deepcopy(payloads)
    payloads[1]["truth_mm"] = 10_001

    result = adapt_slipway_stage_cycle(payloads, group, profile, _version())

    assert result.status == ADAPTER_BLOCKED
    assert result.built is None
    assert any(issue.code == "BUNDLE_BUILD_REJECTED" for issue in result.issues)


def test_frequency_tuned_capture_requires_actual_hz_not_only_control_code() -> None:
    """调频产品禁止把 freq_raw 控制码当成实际 Hz 坐标。"""

    profile, group, payloads = _complete_payloads()
    del payloads[2]["actual_frequency_hz"]

    result = adapt_slipway_stage_cycle(payloads, group, profile, _version())

    assert result.status == ADAPTER_BLOCKED
    assert result.built is None
    assert "S2.actual_frequency_hz" in result.missing_fields
