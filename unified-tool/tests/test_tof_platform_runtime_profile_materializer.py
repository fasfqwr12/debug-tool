"""ProfileContent 到 ABI12 RuntimeProfileHandle 的冻结物化契约测试。

本文件只消费正式 RuntimeProfile fixture helper，不复制任何默认 Profile 参数。
合成波形仅证明接口、生命周期和状态机控制，不构成 T1/V1/F1 性能证据。
"""

from __future__ import annotations

import ctypes
import gc
import hashlib
import zlib
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable

import pytest

from core.tof_platform import abi12
from core.tof_platform.profile_binding import runtime_profile_graph_sha256
from core.tof_platform.profile_contract import (
    CanonicalBlock,
    ProductMode,
    ProfileContent,
    ProfileContractError,
    SignalClass,
)
from core.tof_platform.profile_snapshot_io import (
    export_profile_snapshot,
    import_profile_snapshot_content,
)
from core.tof_platform.replay_service import (
    ControllerEvent,
    ControllerState,
    ReplayAdmission,
    ReplayOptions,
    StageFrameSource,
    TofReplayService,
)
from core.tof_platform.runtime_profile_materializer import (
    RuntimeProfileErrorCode,
    RuntimeProfileHandle,
    RuntimeProfileMaterializationError,
    materialize_runtime_profile,
)
from tests.tof_platform_abi12_fixtures import (
    build_frame_bundle_fixture,
    build_profile_fixture,
    build_waveform_fixture,
)
from tests.tof_platform_abi12_multiframe_fixtures import (
    MULTIFRAME_ACCUMULATIONS,
    build_multiframe_fixture,
)
from tests.tof_platform_runtime_profile_fixtures import (
    build_complete_profile_content_fixture,
)


REAL_PUBLIC_DLL = Path(
    "E:/tof/ruanjianshenzhenxuexi/tof-ranging-core/build/bin/tof_ranging_core.dll"
)


def _structure_bytes(value: ctypes.Structure) -> bytes:
    return ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))


def _payload_bytes(block: abi12.TofParameterBlock) -> bytes:
    size = int(block.payload_size)
    if size == 0:
        return b""
    assert block.payload, "非零 payload_size 必须对应有效指针"
    return ctypes.string_at(block.payload, size)


def _parameter_blocks(
    profile: abi12.TofRangingProfile,
) -> tuple[tuple[str, abi12.TofParameterBlock], ...]:
    rows: list[tuple[str, abi12.TofParameterBlock]] = []
    for stage in range(3):
        rows.append((f"stage_policies[{stage}]", profile.stage_policies[stage].parameters))
    rows.append(("wave_params", profile.wave_params.parameters))
    for name in (
        "signal_params",
        "accum_params",
        "refine_params",
        "environment_params",
    ):
        values = getattr(profile, name)
        for stage in range(3):
            rows.append((f"{name}[{stage}]", values[stage].parameters))
    for index in range(abi12.TOF_RANGING_MAX_MODEL_PROFILES):
        rows.append(
            (
                f"model_registry.items[{index}]",
                profile.model_registry.items[index].parameters,
            )
        )
    rows.append(("compensation_params", profile.compensation_params.parameters))
    return tuple(rows)


def _normalized_profile_bytes(profile: abi12.TofRangingProfile) -> bytes:
    copied = abi12.TofRangingProfile.from_buffer_copy(_structure_bytes(profile))
    copied.profile_hash[:] = bytes(32)
    for _, block in _parameter_blocks(copied):
        block.payload = None
    return _structure_bytes(copied)


def _assert_parameter_block_equivalent(
    actual: abi12.TofParameterBlock,
    expected: abi12.TofParameterBlock,
) -> None:
    for name in (
        "struct_size",
        "schema_version",
        "section_id",
        "payload_size",
        "payload_crc32",
    ):
        assert int(getattr(actual, name)) == int(getattr(expected, name)), name
    assert _payload_bytes(actual) == _payload_bytes(expected)


def _replace_stage_block(
    profile: ProfileContent,
    stage: int,
    section_id: str,
    transform: Any,
) -> ProfileContent:
    stage_profile = profile.stage_configs[stage]
    matches = tuple(
        index
        for index, block in enumerate(stage_profile.parameter_blocks)
        if block.section_id == section_id
    )
    assert len(matches) == 1, f"fixture 的 S{stage} 必须唯一提供 {section_id}"
    index = matches[0]
    blocks = list(stage_profile.parameter_blocks)
    blocks[index] = transform(blocks[index])
    stages = list(profile.stage_configs)
    stages[stage] = replace(stage_profile, parameter_blocks=tuple(blocks))
    return replace(profile, stage_configs=tuple(stages))


def _delete_stage_block(
    profile: ProfileContent, stage: int, section_id: str
) -> ProfileContent:
    stage_profile = profile.stage_configs[stage]
    stages = list(profile.stage_configs)
    stages[stage] = replace(
        stage_profile,
        parameter_blocks=tuple(
            block
            for block in stage_profile.parameter_blocks
            if block.section_id != section_id
        ),
    )
    return replace(profile, stage_configs=tuple(stages))


def _replace_global_block(
    profile: ProfileContent, section_id: str, transform: Any
) -> ProfileContent:
    matches = tuple(
        index for index, block in enumerate(profile.global_blocks)
        if block.section_id == section_id
    )
    assert len(matches) == 1, f"fixture 必须唯一提供 {section_id}"
    blocks = list(profile.global_blocks)
    blocks[matches[0]] = transform(blocks[matches[0]])
    return replace(profile, global_blocks=tuple(blocks))


def _replace_stage_wave_count(
    profile: ProfileContent, stage: int, wave_sample_count: int
) -> ProfileContent:
    stages = list(profile.stage_configs)
    current = stages[stage]
    stages[stage] = replace(
        current,
        stage_config=replace(
            current.stage_config, wave_sample_count=wave_sample_count
        ),
    )
    return replace(profile, stage_configs=tuple(stages))


def _replace_stage_config(
    profile: ProfileContent, stage: int, **changes: Any
) -> ProfileContent:
    """只替换指定段的权威 StageConfig，避免测试绕过内容摘要重算。"""

    stages = list(profile.stage_configs)
    current = stages[stage]
    stages[stage] = replace(
        current, stage_config=replace(current.stage_config, **changes)
    )
    return replace(profile, stage_configs=tuple(stages))


def _replace_compensation_bucket(
    block: CanonicalBlock, index: int, field: str, value: int
) -> CanonicalBlock:
    payload = dict(block.payload)
    buckets = [dict(bucket) for bucket in payload["buckets"]]
    buckets[index][field] = value
    payload["buckets"] = tuple(buckets)
    return replace(block, payload=payload)


def _with_payload_field(
    block: CanonicalBlock, name: str, value: Any
) -> CanonicalBlock:
    payload = dict(block.payload)
    payload[name] = value
    return replace(block, payload=payload)


def _without_payload_field(block: CanonicalBlock, name: str) -> CanonicalBlock:
    payload = dict(block.payload)
    del payload[name]
    return replace(block, payload=payload)


def _assert_materialization_error(
    profile: ProfileContent,
    code: RuntimeProfileErrorCode,
    path_fragment: str,
) -> RuntimeProfileMaterializationError:
    with pytest.raises(RuntimeProfileMaterializationError) as caught:
        materialize_runtime_profile(profile)
    error = caught.value
    assert error.code is code
    assert path_fragment in error.path
    assert error.detail
    assert str(error).startswith(f"{code.value}:")
    return error


@pytest.fixture(scope="module")
def runtime() -> abi12.Abi12Runtime:
    if not REAL_PUBLIC_DLL.is_file():
        pytest.fail(f"ABI12 真实公共 DLL 不存在: {REAL_PUBLIC_DLL}", pytrace=False)
    digest = hashlib.sha256(REAL_PUBLIC_DLL.read_bytes()).hexdigest()
    return abi12.Abi12Runtime.load(REAL_PUBLIC_DLL, expected_sha256=digest)


def test_complete_frequency_profile_matches_existing_abi_fixture_field_by_field() -> None:
    content = build_complete_profile_content_fixture()
    handle = materialize_runtime_profile(content)
    actual = handle.ctypes_profile
    expected_fixture = build_profile_fixture()
    expected = expected_fixture.profile

    assert isinstance(handle, RuntimeProfileHandle)
    assert handle.profile_content is content
    assert handle.content_sha256 == content.content_sha256
    assert handle.content_crc32 == content.content_crc32
    assert handle.profile_version == content.profile_version
    assert bytes(actual.profile_hash).hex().upper() == content.content_sha256
    assert _normalized_profile_bytes(actual) == _normalized_profile_bytes(expected)

    actual_blocks = dict(_parameter_blocks(actual))
    expected_blocks = dict(_parameter_blocks(expected))
    assert actual_blocks.keys() == expected_blocks.keys()
    for path in actual_blocks:
        _assert_parameter_block_equivalent(actual_blocks[path], expected_blocks[path])
    handle.assert_integrity()


def test_frequency_profile_accepts_control_code_axis_without_fake_hz() -> None:
    """i2 控制码轴不得为了通过调频准入而伪造三项物理 Hz。"""

    content = build_complete_profile_content_fixture()
    for stage in range(3):
        content = _replace_stage_config(
            content,
            stage,
            frequency_low_hz=None,
            frequency_high_hz=None,
            frequency_set_hz=None,
        )

    handle = materialize_runtime_profile(content)
    runtime_profile = handle.ctypes_profile
    for stage in range(3):
        source = content.stage_configs[stage].stage_config
        target = runtime_profile.stage_configs[stage]
        assert int(target.frequency_valid) == 0
        assert int(target.frequency_low_hz) == 0
        assert int(target.frequency_high_hz) == 0
        assert int(target.frequency_set_hz) == 0
        assert int(target.frequency_control_code_valid) == 1
        assert int(target.frequency_set_control_code) == int(
            source.frequency_set_control_code
        )
    handle.assert_integrity()


def test_frequency_profile_rejects_partial_hz_group() -> None:
    content = _replace_stage_config(
        build_complete_profile_content_fixture(),
        0,
        frequency_high_hz=None,
    )

    error = _assert_materialization_error(
        content, RuntimeProfileErrorCode.FIELD_MISMATCH, "stage_configs[0]"
    )
    assert error.path.endswith(".frequency_hz")


def test_frequency_profile_rejects_stage_without_hz_or_control_code() -> None:
    content = _replace_stage_config(
        build_complete_profile_content_fixture(),
        0,
        frequency_low_hz=None,
        frequency_high_hz=None,
        frequency_set_hz=None,
        frequency_set_control_code=None,
    )

    error = _assert_materialization_error(
        content, RuntimeProfileErrorCode.INPUT_INCOMPLETE, "stage_configs[0]"
    )
    assert error.path.endswith(".frequency")


def test_omitted_compensation_materializes_complete_none_shell_without_payload() -> None:
    handle = materialize_runtime_profile(build_complete_profile_content_fixture())
    target = handle.ctypes_profile.compensation_params

    assert int(target.struct_size) == ctypes.sizeof(abi12.TofCompensationParams)
    assert int(target.schema_version) == abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
    assert int(target.product_mode) == abi12.TOF_PRODUCT_MODE_FREQUENCY_TUNED
    assert int(target.algorithm_id) == abi12.TOF_COMPENSATION_ALGORITHM_NONE
    assert int(target.algorithm_version) == 0
    assert _structure_bytes(target.parameters) == bytes(ctypes.sizeof(abi12.TofParameterBlock))


def test_complete_i2cp_materializes_formal_buckets_hashes_and_payload_bytes() -> None:
    handle = materialize_runtime_profile(
        build_complete_profile_content_fixture(include_i2_compensation=True)
    )
    target = handle.ctypes_profile.compensation_params
    block = target.parameters
    raw = _payload_bytes(block)
    payload = ctypes.cast(
        block.payload, ctypes.POINTER(abi12.TofLegacyI2CompensationParams)
    ).contents

    assert int(target.algorithm_id) == abi12.TOF_COMPENSATION_ALGORITHM_LEGACY_I2_S0_FREQ_OFFSET
    assert int(target.algorithm_version) == abi12.TOF_LEGACY_I2_COMPENSATION_ALGORITHM_VERSION
    assert int(block.section_id) == abi12.TOF_PARAMETER_SECTION_LEGACY_I2_COMPENSATION
    assert int(block.payload_size) == ctypes.sizeof(abi12.TofLegacyI2CompensationParams)
    assert int(block.payload_crc32) == zlib.crc32(raw) & 0xFFFFFFFF
    assert tuple(
        (int(row.lower_inclusive), int(row.upper_exclusive), int(row.correction_mm))
        for row in payload.buckets
    ) == (
        (2000, 4000, -539), (4000, 6000, -432), (6000, 8000, -288),
        (8000, 10000, 100), (10000, 12000, 200), (12000, 14000, 0),
        (14000, 16000, 1), (0, 0, -1),
    )
    assert int(payload.clamp_min_mm) == 0
    assert int(payload.clamp_max_mm) == 2_000_000
    assert bytes(payload.source_block_sha256).hex().upper() == (
        "401AAADA7DB703361124A046E1837FE8D81C4BACD9F82A87A0A920B1D1362708"
    )
    assert bytes(payload.parameter_set_sha256).hex().upper() == (
        "09116F3FED40B97D955DD29ADEDF360F399217BEF6651F5CAFFE5C1646EE99E2"
    )
    handle.assert_integrity()


@pytest.mark.parametrize(
    ("transform", "code"),
    (
        (lambda block: _replace_compensation_bucket(block, 0, "correction_mm", -538), RuntimeProfileErrorCode.FIELD_MISMATCH),
        (lambda block: _with_payload_field(block, "source_block_sha256", "A" * 64), RuntimeProfileErrorCode.IDENTITY_MISMATCH),
        (lambda block: _with_payload_field(block, "parameter_set_sha256", "B" * 64), RuntimeProfileErrorCode.IDENTITY_MISMATCH),
        (lambda block: _with_payload_field(block, "base_model_id", 99), RuntimeProfileErrorCode.FIELD_MISMATCH),
        (lambda block: _with_payload_field(block, "product_mode", int(ProductMode.VOLTAGE_TUNED)), RuntimeProfileErrorCode.FIELD_MISMATCH),
    ),
)
def test_i2cp_wrong_table_identity_or_model_fails_closed(
    transform: Any, code: RuntimeProfileErrorCode
) -> None:
    source = build_complete_profile_content_fixture(include_i2_compensation=True)
    profile = _replace_global_block(source, "COMPENSATION", transform)
    _assert_materialization_error(profile, code, "COMPENSATION")


@pytest.mark.parametrize("stage", (0, 1, 2))
@pytest.mark.parametrize("wave_sample_count", (1601, 2700))
def test_stage_wave_count_above_selected_i2wv_capacity_fails_before_native(
    stage: int, wave_sample_count: int
) -> None:
    profile = _replace_stage_wave_count(
        build_complete_profile_content_fixture(), stage, wave_sample_count
    )
    error = _assert_materialization_error(
        profile, RuntimeProfileErrorCode.VALUE_INVALID,
        f"stage_configs[{stage}].stage_config.wave_sample_count",
    )
    assert "Wave 算法容量" in error.detail


def test_selected_i2wv_exact_1600_sample_boundary_materializes() -> None:
    profile = build_complete_profile_content_fixture()
    for stage in range(3):
        profile = _replace_stage_wave_count(profile, stage, 1600)
    handle = materialize_runtime_profile(profile)
    assert tuple(int(row.wave_sample_count) for row in handle.ctypes_profile.stage_configs) == (1600, 1600, 1600)
    handle.assert_integrity()


def test_handle_exposes_frozen_content_and_runtime_identities() -> None:
    content = build_complete_profile_content_fixture()
    handle = materialize_runtime_profile(content)

    assert dict(handle.identity) == {
        "content_sha256": content.content_sha256,
        "content_crc32": content.content_crc32,
        "profile_version": content.profile_version,
        "runtime_profile_graph_sha256": handle.runtime_profile_graph_sha256,
    }
    assert handle.runtime_profile_graph_sha256 == runtime_profile_graph_sha256(
        handle.ctypes_profile
    )
    with pytest.raises(TypeError):
        handle.identity["profile_version"] = 0  # type: ignore[index]


def test_repeated_materialization_is_pointer_independent_and_deterministic() -> None:
    content = build_complete_profile_content_fixture()
    first = materialize_runtime_profile(content)
    second = materialize_runtime_profile(content)

    assert first is not second
    assert first.ctypes_profile is not second.ctypes_profile
    assert bytes(first.ctypes_profile.profile_hash) == bytes(second.ctypes_profile.profile_hash)
    assert first.content_sha256 == second.content_sha256
    assert first.runtime_profile_graph_sha256 == second.runtime_profile_graph_sha256
    assert first.identity == second.identity


@pytest.mark.parametrize(
    "section_id",
    (
        "STAGE_RUNTIME",
        "NEAR_FIELD",
        "STAGE_POLICY",
        "SIGNAL_JUDGE",
        "ACCUMULATION",
        "REFINE",
        "ENVIRONMENT",
        "STAGE_FEATURES",
    ),
)
def test_missing_required_stage_section_fails_closed(section_id: str) -> None:
    profile = _delete_stage_block(
        build_complete_profile_content_fixture(), 1, section_id
    )
    _assert_materialization_error(
        profile, RuntimeProfileErrorCode.INPUT_INCOMPLETE, "stage_configs[1]"
    )


def test_missing_required_global_wave_section_fails_closed() -> None:
    source = build_complete_profile_content_fixture()
    profile = replace(
        source,
        global_blocks=tuple(
            block for block in source.global_blocks if block.section_id != "WAVE_PROCESS"
        ),
    )
    _assert_materialization_error(
        profile, RuntimeProfileErrorCode.INPUT_INCOMPLETE, "global_blocks"
    )


def test_unknown_section_is_rejected_before_native_call() -> None:
    source = build_complete_profile_content_fixture()
    stage = source.stage_configs[0]
    unknown = CanonicalBlock(
        section_id="FUTURE_HIDDEN_DEFAULT", schema_version=1, payload={"value": 1}
    )
    stages = list(source.stage_configs)
    stages[0] = replace(stage, parameter_blocks=(*stage.parameter_blocks, unknown))
    profile = replace(source, stage_configs=tuple(stages))
    _assert_materialization_error(
        profile, RuntimeProfileErrorCode.SECTION_UNSUPPORTED, "stage_configs[0]"
    )


@pytest.mark.parametrize(
    ("transform", "field_fragment"),
    (
        (lambda block: _with_payload_field(block, "unknown_field", 1), "STAGE_POLICY"),
        (lambda block: _without_payload_field(block, "max_retries"), "STAGE_POLICY"),
    ),
)
def test_payload_unknown_or_missing_field_is_rejected(
    transform: Any, field_fragment: str
) -> None:
    profile = _replace_stage_block(
        build_complete_profile_content_fixture(), 0, "STAGE_POLICY", transform
    )
    _assert_materialization_error(
        profile, RuntimeProfileErrorCode.FIELD_MISMATCH, field_fragment
    )


def test_wrong_section_schema_is_rejected() -> None:
    profile = _replace_stage_block(
        build_complete_profile_content_fixture(),
        2,
        "SIGNAL_JUDGE",
        lambda block: replace(block, schema_version=2),
    )
    _assert_materialization_error(
        profile, RuntimeProfileErrorCode.FIELD_MISMATCH, "SIGNAL_JUDGE"
    )


def test_voltage_tuned_profile_with_frequency_axis_is_rejected() -> None:
    source = build_complete_profile_content_fixture(product_mode=ProductMode.VOLTAGE_TUNED)
    stage = source.stage_configs[0]
    bad_config = replace(
        stage.stage_config,
        frequency_low_hz=60_000_000,
        frequency_high_hz=80_000_000,
        frequency_set_hz=70_000_000,
        frequency_set_control_code=12_000,
    )
    with pytest.raises(ProfileContractError, match="调压 Profile 必须用 None 关闭配置频率轴"):
        replace(
            source,
            stage_configs=(replace(stage, stage_config=bad_config), *source.stage_configs[1:]),
        )


def test_keepalive_preserves_all_payload_pointers_after_gc() -> None:
    handle = materialize_runtime_profile(build_complete_profile_content_fixture())
    before = tuple(
        (path, int(block.payload or 0), _payload_bytes(block))
        for path, block in _parameter_blocks(handle.ctypes_profile)
        if int(block.payload_size)
    )
    assert before
    assert handle.keepalive

    gc.collect()
    gc.collect()

    after = tuple(
        (path, int(block.payload or 0), _payload_bytes(block))
        for path, block in _parameter_blocks(handle.ctypes_profile)
        if int(block.payload_size)
    )
    assert after == before
    handle.assert_integrity()


def test_outer_profile_tamper_is_rejected_by_method_and_ctypes_getter() -> None:
    handle = materialize_runtime_profile(build_complete_profile_content_fixture())
    raw = handle.ctypes_profile
    raw.capability_mask ^= 1

    with pytest.raises(RuntimeProfileMaterializationError) as caught:
        handle.assert_integrity()
    assert caught.value.code is RuntimeProfileErrorCode.RUNTIME_TAMPERED
    assert caught.value.path == "ctypes_profile"
    with pytest.raises(RuntimeProfileMaterializationError) as getter_error:
        _ = handle.ctypes_profile
    assert getter_error.value.code is RuntimeProfileErrorCode.RUNTIME_TAMPERED


def test_payload_tamper_is_rejected_by_method_and_ctypes_getter() -> None:
    handle = materialize_runtime_profile(build_complete_profile_content_fixture())
    raw = handle.ctypes_profile
    block = raw.stage_policies[0].parameters
    payload = ctypes.cast(
        block.payload, ctypes.POINTER(abi12.TofStagePolicyLinearV1Params)
    ).contents
    payload.bias_q16 ^= 1

    with pytest.raises(RuntimeProfileMaterializationError) as caught:
        handle.assert_integrity()
    assert caught.value.code is RuntimeProfileErrorCode.RUNTIME_TAMPERED
    assert caught.value.path == "parameters"
    with pytest.raises(RuntimeProfileMaterializationError):
        _ = handle.ctypes_profile


@pytest.mark.parametrize("tamper_target", ("outer", "payload"))
def test_cached_ctypes_alias_cannot_bypass_runtime_native_entry(
    runtime: abi12.Abi12Runtime, tamper_target: str
) -> None:
    handle = materialize_runtime_profile(build_complete_profile_content_fixture())
    raw = handle.ctypes_profile
    if tamper_target == "outer":
        raw.capability_mask ^= 1
        expected_path = "ctypes_profile"
    else:
        block = raw.stage_policies[0].parameters
        payload = ctypes.cast(
            block.payload, ctypes.POINTER(abi12.TofStagePolicyLinearV1Params)
        ).contents
        payload.bias_q16 ^= 1
        expected_path = "parameters"

    with pytest.raises(RuntimeProfileMaterializationError) as caught:
        runtime.controller_reset(raw, ReplayOptions())
    assert caught.value.code is RuntimeProfileErrorCode.RUNTIME_TAMPERED
    assert caught.value.path == expected_path


def test_production_runtime_hides_native_library_and_rejects_ownerless_profile(
    runtime: abi12.Abi12Runtime,
) -> None:
    handle = materialize_runtime_profile(build_complete_profile_content_fixture())
    ownerless = abi12.TofRangingProfile.from_buffer_copy(
        _structure_bytes(handle.ctypes_profile)
    )

    assert not hasattr(runtime, "lib")
    with pytest.raises(abi12.Abi12IdentityError, match="不公开原生库"):
        runtime.unsafe_test_library()
    with pytest.raises(TypeError, match="拒绝无所有者"):
        runtime.profile_identity(ownerless)


def _minimal_s0_policy_input() -> abi12.TofStagePolicyInput:
    """构造只用于 ABI 调用边界的最小输入，不表达性能标签。"""

    value = abi12.TofStagePolicyInput()
    value.struct_size = ctypes.sizeof(value)
    value.abi_version = abi12.TOF_RANGING_ABI_VERSION
    value.stage_id = 0
    value.execution_mode = 1
    value.accumulation_action = abi12.TOF_ACCUM_ACTION_REJECT_AT_CAP
    value.processing_complete = 1
    value.waveform_complete = 1
    value.feature_valid_mask = (1 << 0) | (1 << 1)
    value.strength_norm_q16 = 40_000
    value.snr_norm_q16 = 40_000
    return value


def test_controlled_decide_stage_keeps_handle_and_input_readonly(
    runtime: abi12.Abi12Runtime,
) -> None:
    handle = materialize_runtime_profile(build_complete_profile_content_fixture())
    policy_input = _minimal_s0_policy_input()
    before = _structure_bytes(policy_input)

    decision = runtime.decide_stage(policy_input, handle, 0)

    assert type(decision) is abi12.TofStageDecision
    assert _structure_bytes(policy_input) == before
    handle.assert_integrity()


def test_controlled_decide_stage_rejects_tampered_handle_before_native(
    runtime: abi12.Abi12Runtime,
) -> None:
    handle = materialize_runtime_profile(build_complete_profile_content_fixture())
    raw = handle.ctypes_profile
    payload = ctypes.cast(
        raw.stage_policies[0].parameters.payload,
        ctypes.POINTER(abi12.TofStagePolicyLinearV1Params),
    ).contents
    payload.bias_q16 ^= 1

    with pytest.raises(RuntimeProfileMaterializationError) as caught:
        runtime.decide_stage(_minimal_s0_policy_input(), raw, 0)
    assert caught.value.code is RuntimeProfileErrorCode.RUNTIME_TAMPERED
    assert caught.value.path == "parameters"


def test_controller_session_revalidates_handle_before_each_native_step(
    runtime: abi12.Abi12Runtime,
) -> None:
    handle = materialize_runtime_profile(build_complete_profile_content_fixture())
    session, reset = runtime.controller_reset(handle, ReplayOptions())
    assert reset.status == 0
    raw = handle.ctypes_profile
    raw.capability_mask ^= 1

    with pytest.raises(RuntimeProfileMaterializationError) as caught:
        runtime.controller_step(session, ControllerEvent.ADVANCE, 0)
    assert caught.value.code is RuntimeProfileErrorCode.RUNTIME_TAMPERED
    assert caught.value.path == "ctypes_profile"


def test_all_handle_identity_getters_fail_closed_after_tamper() -> None:
    handle = materialize_runtime_profile(build_complete_profile_content_fixture())
    raw = handle.ctypes_profile
    raw.capability_mask ^= 1

    for name in (
        "profile_content",
        "keepalive",
        "content_sha256",
        "content_crc32",
        "profile_version",
        "runtime_profile_graph_sha256",
        "identity",
    ):
        with pytest.raises(RuntimeProfileMaterializationError) as caught:
            getattr(handle, name)
        assert caught.value.code is RuntimeProfileErrorCode.RUNTIME_TAMPERED


def test_snapshot_round_trip_rematerializes_same_two_layer_identity() -> None:
    original = build_complete_profile_content_fixture()
    before = materialize_runtime_profile(original)
    exported = export_profile_snapshot(original)
    restored = import_profile_snapshot_content(
        exported,
        expected_sha256=original.content_sha256,
        expected_crc32=original.content_crc32,
        expected_profile_version=original.profile_version,
    )
    after = materialize_runtime_profile(restored)

    assert restored is not original
    assert restored.content_sha256 == original.content_sha256
    assert restored.content_crc32 == original.content_crc32
    assert after.content_sha256 == before.content_sha256
    assert after.runtime_profile_graph_sha256 == before.runtime_profile_graph_sha256
    assert after.identity == before.identity


def test_j58_materializes_s0_s1_s2_normal_and_saturated_six_routes() -> None:
    content = build_complete_profile_content_fixture(product_mode=ProductMode.VOLTAGE_TUNED)
    handle = materialize_runtime_profile(content)
    profile = handle.ctypes_profile

    assert int(profile.product_mode) == abi12.TOF_PRODUCT_MODE_VOLTAGE_TUNED
    assert int(profile.model_registry.count) == 6
    routes: dict[tuple[int, int], abi12.TofModelProfile] = {}
    for index in range(int(profile.model_registry.count)):
        model = profile.model_registry.items[index]
        key = model.model_key
        routes[(int(key.stage_id), int(key.signal_class))] = model
    assert set(routes) == {
        (stage, signal_class)
        for stage in range(3)
        for signal_class in (
            int(SignalClass.NORMAL),
            int(SignalClass.SATURATED_CALCULABLE),
        )
    }

    for (stage, signal_class), model in routes.items():
        key = model.model_key
        assert int(key.product_mode) == abi12.TOF_PRODUCT_MODE_VOLTAGE_TUNED
        assert int(key.model_id) == abi12.TOF_DISTANCE_MODEL_J58_V2_ENERGY6XFIT
        assert int(key.model_version) == abi12.TOF_J58_V2_ENERGY6XFIT_MODEL_VERSION
        assert int(model.required_input_mask) == abi12.TOF_J58_V2_ENERGY6XFIT_REQUIRED_INPUT_MASK
        assert int(model.parameters.section_id) == abi12.TOF_PARAMETER_SECTION_J58_V2_ENERGY6XFIT
        payload = ctypes.cast(
            model.parameters.payload,
            ctypes.POINTER(abi12.TofJ58V2Energy6xfitParams),
        ).contents
        assert int(payload.stage_id) == stage
        assert int(payload.signal_class) == signal_class
        assert int(payload.product_mode) == abi12.TOF_PRODUCT_MODE_VOLTAGE_TUNED
        assert int(payload.coefficient_format) == abi12.TOF_J58_V2_COEFFICIENT_FORMAT_IEEE754_BINARY32
    handle.assert_integrity()


def _retarget_multiframe_fixture_to_handle(
    handle: RuntimeProfileHandle,
) -> Any:
    baseline = build_profile_fixture()
    baseline.profile = handle.ctypes_profile
    return build_multiframe_fixture(baseline)


def _admission_for_multiframe(fixture: Any) -> ReplayAdmission:
    records = fixture.stage_records()
    capture_ids = {
        stage: tuple(record.capture_id for record in stage_records)
        for stage, stage_records in records.items()
    }
    sequences = {
        stage: tuple(record.capture_sequence for record in stage_records)
        for stage, stage_records in records.items()
    }
    first = records[0][0]
    return ReplayAdmission._from_verified_report(
        accepted=True,
        level="SYNTHETIC",
        identity={
            "truth_group_id": fixture.group_identity,
            "repeat_id": first.repeat_id,
            "profile_hash": bytes(fixture.profile.profile_hash).hex(),
            "profile_version": int(fixture.profile.profile_version),
            "hardware_param_set_id": first.hardware_param_set_id,
            "version": first.version,
            "capture_id_by_stage": capture_ids,
            "capture_sequence": sequences,
        },
    )


def test_real_dll_controller_reset_and_one_stage_pipeline(
    runtime: abi12.Abi12Runtime,
) -> None:
    handle = materialize_runtime_profile(build_complete_profile_content_fixture())
    session, controller = runtime.controller_reset(handle, ReplayOptions())
    assert controller.status == 0
    assert controller.state is ControllerState.INIT
    assert session.profile is handle.ctypes_profile

    profile_fixture = build_profile_fixture()
    profile_fixture.profile = handle.ctypes_profile
    wave_fixture = build_waveform_fixture(profile_fixture)
    frame_bundle = build_frame_bundle_fixture(profile_fixture, wave_fixture)
    canonical = runtime.canonicalize(frame_bundle.database_stage(0))
    accumulator = runtime.reset_accumulator(handle, 0)
    pipeline = runtime.analyze_stage(
        canonical,
        handle,
        accumulator,
        execution_mode=0,
        target_mode=abi12.TOF_TARGET_BEST,
        retry_count=0,
        environment_mask=None,
    )
    assert pipeline.status == 0
    assert int(pipeline.raw_output.stage_id) == 0
    assert bytes(pipeline.raw_output.profile_hash).hex().upper() == handle.content_sha256
    assert int(pipeline.raw_output.profile_version) == handle.profile_version
    handle.assert_integrity()


def test_real_dll_complete_s0_s1_s2_recursive_replay(
    runtime: abi12.Abi12Runtime,
) -> None:
    # 三帧夹具只验证累加封顶后的跨段递归，不测试额外同段重采；
    # 重试预算必须在权威 ProfileContent 中冻结，禁止事后篡改 Handle。
    handle = materialize_runtime_profile(
        build_complete_profile_content_fixture(max_retries=0)
    )
    fixture = _retarget_multiframe_fixture_to_handle(handle)
    records = fixture.stage_records()
    result = TofReplayService(runtime).run(
        admission=_admission_for_multiframe(fixture),
        frame_source=StageFrameSource(fixture.group_identity, records),
        profile=handle,
        options=ReplayOptions(host_step_limit=256),
    )

    assert result.final_controller.status == 0
    assert result.final_controller.done is True
    assert result.final_controller.state is ControllerState.DONE
    assert dict(result.consumed_frames) == {0: 3, 1: 3, 2: 3}
    assert result.pipeline_steps == 9
    assert tuple(MULTIFRAME_ACCUMULATIONS) == (1, 2, 3)
    assert result.evidence_scope == "CONTROL_AND_INTERFACE_ONLY"
    handle.assert_integrity()
