"""ProfilePackage 到真实 ABI12 回放绑定的纵向 A/B 契约测试。

合成三帧只证明包身份、STP1 物化、公共策略动作和 Controller 消费路径，
不证明真实测距覆盖、精度、T1/V1/F1 或量产发布资格。
"""

from __future__ import annotations

import ctypes
import hashlib
import zlib
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping

import pytest

from core.tof_platform import abi12
from core.tof_platform.frame_contract import StageConfigRecord, StageId
from core.tof_platform.profile_binding import (
    BASE_PROFILE_MATERIALIZATION_KIND,
    BASE_PROFILE_SECTION_ID,
    ProfileBindingError,
    ReplayProfileBinding,
)
from core.tof_platform.profile_contract import (
    CanonicalBlock,
    ContractVersions,
    ProductMode,
    ProfileContent,
    ProfilePackage,
    StageProfileConfig,
)
from core.tof_platform.replay_service import (
    ReplayAdmission,
    ReplayOptions,
    ReplayRunResult,
    StageFrameSource,
    TofReplayService,
)
from tests.tof_platform_abi12_multiframe_fixtures import (
    Abi12MultiFrameFixture,
    MULTIFRAME_ACCUMULATIONS,
    build_multiframe_fixture,
)


REAL_PUBLIC_DLL = Path(
    "E:/tof/ruanjianshenzhenxuexi/tof-ranging-core/build/bin/tof_ranging_core.dll"
)
TOF_STAGE_ACTION_NONE = 0
TOF_STAGE_ACTION_GOTO_S1 = 5
TOF_STAGE_ACTION_GOTO_S2 = 6

_POLICY_PAYLOAD_FIELDS = (
    "policy_id",
    "policy_version",
    "feature_schema_version",
    "required_feature_mask",
    "optional_feature_mask",
    "strength_weight_q16",
    "snr_weight_q16",
    "width_weight_q16",
    "frequency_weight_q16",
    "stability_weight_q16",
    "bias_q16",
    "accept_threshold_q16",
    "s0_goto_s1_threshold_q16",
    "ambiguity_margin_q16",
)


@pytest.fixture(scope="module")
def runtime() -> abi12.Abi12Runtime:
    """加载精确真实 DLL；测试不连接设备、数据库或 Flash。"""

    if not REAL_PUBLIC_DLL.is_file():
        pytest.fail(f"ABI12 真实公共 DLL 不存在: {REAL_PUBLIC_DLL}", pytrace=False)
    digest = hashlib.sha256(REAL_PUBLIC_DLL.read_bytes()).hexdigest()
    return abi12.Abi12Runtime.load_for_testing(
        REAL_PUBLIC_DLL, expected_sha256=digest
    )


def _structure_bytes(value: ctypes.Structure) -> bytes:
    return ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))


def _payload_crc32(value: ctypes.Structure) -> int:
    return zlib.crc32(_structure_bytes(value)) & 0xFFFFFFFF


def _policy_payload(
    policy: abi12.TofStagePolicy,
) -> abi12.TofStagePolicyLinearV1Params:
    assert policy.parameters.payload
    return ctypes.cast(
        policy.parameters.payload,
        ctypes.POINTER(abi12.TofStagePolicyLinearV1Params),
    ).contents


def _fixture_snapshot(fixture: Abi12MultiFrameFixture) -> tuple[Any, ...]:
    """同时锁定原始 Profile、STP1、FrameBundle、帧头和样本。"""

    return (
        _structure_bytes(fixture.profile),
        tuple(
            _structure_bytes(payload)
            for payload in fixture.profile_fixture.policy_payloads
        ),
        tuple(_structure_bytes(bundle.bundle) for bundle in fixture.bundles),
        tuple(
            _structure_bytes(frame)
            for bundle in fixture.bundles
            for frame in bundle.waveform_fixture.frames
        ),
        tuple(
            tuple(int(value) for value in samples)
            for bundle in fixture.bundles
            for samples in bundle.waveform_fixture.samples
        ),
    )


def _stage_config_record(
    fixture: Abi12MultiFrameFixture,
    stage: int,
    candidate_version: int,
) -> StageConfigRecord:
    config = fixture.profile.stage_configs[stage]
    return StageConfigRecord(
        stage_id=StageId(stage),
        stage_config_hash=bytes(config.stage_config_hash).hex(),
        profile_version=candidate_version,
        tuning_mode="FREQUENCY",
        frequency_low_hz=int(config.frequency_low_hz),
        frequency_high_hz=int(config.frequency_high_hz),
        frequency_set_hz=int(config.frequency_set_hz),
        frequency_set_control_code=int(config.frequency_set_control_code),
        ld_setpoint_mv=int(config.ld_setpoint_mv),
        apd_setpoint_mv=int(config.apd_setpoint_mv),
        tx_pulse_width_code=int(config.tx_pulse_width_code),
        accumulation_budget=int(config.accumulation_budget),
        wave_sample_count=int(config.wave_sample_count),
        sample_window_start_bins=int(config.sample_window_start_bins),
        physical_bin_offset_q16=int(config.physical_bin_offset_q16),
        delay_q16_bins=int(config.delay_q16_bins),
        sample_period_ps=int(config.sample_period_ps),
    )


def _build_candidate_package(
    runtime: abi12.Abi12Runtime,
    fixture: Abi12MultiFrameFixture,
    *,
    s0_score_q16: int,
    public_c_sha256: str | None = None,
    acquisition_profile_hash: str | None = None,
    acquisition_profile_version: int | None = None,
) -> ProfilePackage:
    """只发布 STP1 delta；所有物理采集字段逐项来自同一基线。"""

    acquisition_identity = runtime.profile_identity(fixture.profile_fixture)
    candidate_version = int(acquisition_identity["profile_version"]) + 1
    stages: list[StageProfileConfig] = []
    for stage in range(3):
        source = fixture.profile_fixture.policy_payloads[stage]
        values = {
            name: int(getattr(source, name)) for name in _POLICY_PAYLOAD_FIELDS
        }
        values.update(
            stage_id=stage,
            max_retries=int(fixture.profile.stage_policies[stage].max_retries),
            allowed_actions_mask=int(
                fixture.profile.stage_policies[stage].allowed_actions_mask
            ),
        )
        if stage == int(StageId.S0):
            # 真实 DLL 分数之上保留明确间隔，使同一输入落到 S0 低分直跳 S2。
            values["s0_goto_s1_threshold_q16"] = s0_score_q16 + 4096
            values["accept_threshold_q16"] = s0_score_q16 + 8192
        stages.append(
            StageProfileConfig(
                stage_config=_stage_config_record(
                    fixture, stage, candidate_version
                ),
                enabled_feature_mask=int(
                    fixture.profile.stage_feature_params[
                        stage
                    ].enabled_feature_mask
                ),
                parameter_blocks=(
                    CanonicalBlock(
                        section_id="STAGE_POLICY",
                        schema_version=1,
                        payload=values,
                    ),
                ),
            )
        )

    profile = ProfileContent(
        versions=ContractVersions(),
        profile_version=candidate_version,
        product_mode=ProductMode(int(fixture.profile.product_mode)),
        capability_mask=int(fixture.profile.capability_mask),
        stage_configs=tuple(stages),
        models=(),
        global_blocks=(
            CanonicalBlock(
                section_id=BASE_PROFILE_SECTION_ID,
                schema_version=1,
                payload={
                    "materialization_kind": BASE_PROFILE_MATERIALIZATION_KIND,
                    "acquisition_profile_hash": (
                        acquisition_profile_hash
                        or str(acquisition_identity["profile_hash"])
                    ),
                    "acquisition_profile_version": (
                        int(acquisition_profile_version)
                        if acquisition_profile_version is not None
                        else int(acquisition_identity["profile_version"])
                    ),
                },
            ),
        ),
    )
    return ProfilePackage(
        profile=profile,
        public_c_sha256=(
            public_c_sha256 or str(runtime.identity["dll_sha256"])
        ),
    )


def _with_physical_change(
    package: ProfilePackage,
    field_name: str,
    value: int,
) -> ProfilePackage:
    stages = list(package.profile.stage_configs)
    stages[0] = replace(
        stages[0],
        stage_config=replace(
            stages[0].stage_config,
            **{field_name: value},
        ),
    )
    return ProfilePackage(
        profile=replace(package.profile, stage_configs=tuple(stages)),
        public_c_sha256=package.public_c_sha256,
    )


def _admission(
    records: Mapping[int, tuple[abi12.Abi12DatabaseStageFrame, ...]],
) -> ReplayAdmission:
    first = records[0][0]
    return ReplayAdmission._from_verified_report(
        accepted=True,
        level="SYNTHETIC",
        identity={
            "truth_group_id": first.truth_group_id,
            "repeat_id": first.repeat_id,
            "profile_hash": first.profile_hash,
            "profile_version": first.profile_version,
            "hardware_param_set_id": first.hardware_param_set_id,
            "version": first.version,
            "capture_id_by_stage": {
                stage: tuple(record.capture_id for record in stage_records)
                for stage, stage_records in records.items()
            },
            "capture_sequence": {
                stage: tuple(
                    record.capture_sequence for record in stage_records
                )
                for stage, stage_records in records.items()
            },
        },
    )


def _run_replay(
    service: TofReplayService,
    fixture: Abi12MultiFrameFixture,
    binding: ReplayProfileBinding | None = None,
) -> ReplayRunResult:
    records = fixture.stage_records()
    profile_input = (
        {"profile": fixture.profile_fixture}
        if binding is None
        else {"profile_binding": binding}
    )
    return service.run(
        admission=_admission(records),
        frame_source=StageFrameSource(fixture.group_identity, records),
        options=ReplayOptions(host_step_limit=256),
        **profile_input,
    )


def _third_s0_policy_input(
    runtime: abi12.Abi12Runtime,
    fixture: Abi12MultiFrameFixture,
) -> abi12.TofStagePolicyInput:
    """由真实 Canonicalizer + StagePipeline 取得 S0 第三帧事实。"""

    context = runtime.reset_accumulator(fixture.profile_fixture, int(StageId.S0))
    actual_accumulations: list[int] = []
    accumulation_actions: list[int] = []
    final_output: abi12.TofStagePipelineOutput | None = None
    for record in fixture.stage_records()[int(StageId.S0)]:
        canonical = runtime.canonicalize(record)
        actual_accumulations.append(int(canonical.frame.actual_accumulation))
        pipeline = runtime.analyze_stage(
            canonical,
            fixture.profile_fixture,
            context,
            execution_mode=0,
            target_mode=0,
            retry_count=0,
            environment_mask=None,
        )
        assert pipeline.status == 0
        final_output = pipeline.raw_output
        accumulation_actions.append(int(final_output.policy_input.accumulation_action))
        if pipeline.accumulation_updated:
            assert pipeline.next_accum_context is not None
            context = pipeline.next_accum_context

    assert tuple(actual_accumulations) == tuple(MULTIFRAME_ACCUMULATIONS) == (1, 2, 3)
    assert tuple(accumulation_actions) == (1, 1, 3)
    assert final_output is not None
    return abi12.TofStagePolicyInput.from_buffer_copy(
        _structure_bytes(final_output.policy_input)
    )


def _native_decide(
    runtime: abi12.Abi12Runtime,
    policy_input: abi12.TofStagePolicyInput,
    profile: Any,
    stage_id: int,
) -> abi12.TofStageDecision:
    """通过受控入口调用真实决策器，并证明输入和 Profile 均只读。"""

    raw_profile = runtime._unwrap_profile(profile)
    policy = raw_profile.stage_policies[stage_id]
    payload = _policy_payload(policy)
    input_before = _structure_bytes(policy_input)
    policy_before = _structure_bytes(policy)
    payload_before = _structure_bytes(payload)
    decision = runtime.decide_stage(policy_input, profile, stage_id)
    assert _structure_bytes(policy_input) == input_before
    assert _structure_bytes(policy) == policy_before
    assert _structure_bytes(payload) == payload_before
    return decision


def _trace_stage_actions(result: ReplayRunResult, stage: StageId) -> tuple[int, ...]:
    return tuple(
        int(result.trace.steps[index].action)
        for index in range(int(result.trace.step_count))
        if int(result.trace.steps[index].stage_id) == int(stage)
    )


def _different_sha256(value: str) -> str:
    replacement = "0" if value[0].upper() != "0" else "1"
    return replacement + value[1:]


def test_profile_package_binding_changes_same_real_s0_input_and_controller_path(
    runtime: abi12.Abi12Runtime,
) -> None:
    fixture = build_multiframe_fixture()
    source_before = _fixture_snapshot(fixture)
    service = TofReplayService(runtime)

    # 这一个 policy_input 来自真实第三帧 Pipeline，随后原样交给 A/B 两个策略。
    policy_input = _third_s0_policy_input(runtime, fixture)
    policy_input_before = _structure_bytes(policy_input)
    baseline_decision = _native_decide(
        runtime,
        policy_input,
        fixture.profile_fixture,
        int(StageId.S0),
    )
    assert baseline_decision.status == 0
    assert baseline_decision.action == TOF_STAGE_ACTION_GOTO_S1
    assert baseline_decision.to_stage == int(StageId.S1)
    assert baseline_decision.score_valid == 1

    package = _build_candidate_package(
        runtime,
        fixture,
        s0_score_q16=int(baseline_decision.score_q16),
    )
    binding = service.bind_profile_package(package, fixture.profile_fixture)
    assert type(binding) is ReplayProfileBinding
    candidate_decision = _native_decide(
        runtime,
        policy_input,
        binding,
        int(StageId.S0),
    )

    assert _structure_bytes(policy_input) == policy_input_before
    assert candidate_decision.status == 0
    assert candidate_decision.action == TOF_STAGE_ACTION_GOTO_S2
    assert candidate_decision.to_stage == int(StageId.S2)
    assert candidate_decision.score_q16 == baseline_decision.score_q16
    assert candidate_decision.used_feature_mask == baseline_decision.used_feature_mask

    candidate_payload = _policy_payload(
        binding.ctypes_profile.stage_policies[int(StageId.S0)]
    )
    assert candidate_payload.s0_goto_s1_threshold_q16 > baseline_decision.score_q16
    baseline_crc = int(
        fixture.profile.stage_policies[int(StageId.S0)].parameters.payload_crc32
    )
    candidate_crc = int(
        binding.ctypes_profile.stage_policies[
            int(StageId.S0)
        ].parameters.payload_crc32
    )
    assert candidate_crc == _payload_crc32(candidate_payload)
    assert candidate_crc != baseline_crc
    assert int(fixture.profile.profile_version) == 17
    assert binding.applied_profile_version == package.profile_version == 18
    assert int(binding.ctypes_profile.profile_version) == 18
    assert all(
        int(config.profile_version) == 18
        for config in binding.ctypes_profile.stage_configs
    )

    baseline_result = _run_replay(service, fixture)
    candidate_result = _run_replay(service, fixture, binding)
    assert dict(baseline_result.consumed_frames) == {0: 3, 1: 3, 2: 3}
    assert dict(candidate_result.consumed_frames) == {0: 3, 1: 0, 2: 3}
    assert _trace_stage_actions(baseline_result, StageId.S0) == (
        TOF_STAGE_ACTION_NONE,
        TOF_STAGE_ACTION_NONE,
        TOF_STAGE_ACTION_GOTO_S1,
    )
    assert _trace_stage_actions(candidate_result, StageId.S0) == (
        TOF_STAGE_ACTION_NONE,
        TOF_STAGE_ACTION_NONE,
        TOF_STAGE_ACTION_GOTO_S2,
    )

    assert binding.package is package
    assert binding.profile_package_sha256 == package.canonical_sha256
    assert binding.profile_package_crc32 == package.canonical_crc32
    assert dict(candidate_result.profile_binding_identity) == dict(binding.identity)
    assert (
        candidate_result.profile_binding_identity["profile_package_sha256"]
        == package.canonical_sha256
    )
    assert (
        candidate_result.profile_binding_identity["profile_package_crc32"]
        == package.canonical_crc32
    )
    assert baseline_result.profile_binding_identity["profile_package_sha256"] is None
    assert _fixture_snapshot(fixture) == source_before


@pytest.mark.parametrize(
    ("field_name", "delta"),
    (
        ("ld_setpoint_mv", 1),
        ("accumulation_budget", 1),
        ("delay_q16_bins", 1 << 16),
    ),
)
def test_candidate_physical_parameter_change_is_rejected(
    runtime: abi12.Abi12Runtime,
    field_name: str,
    delta: int,
) -> None:
    fixture = build_multiframe_fixture()
    source_before = _fixture_snapshot(fixture)
    package = _build_candidate_package(runtime, fixture, s0_score_q16=0)
    current = getattr(package.profile.stage_configs[0].stage_config, field_name)
    changed = _with_physical_change(package, field_name, int(current) + delta)

    with pytest.raises(ProfileBindingError, match="ACQUISITION_PROFILE_INCOMPATIBLE"):
        TofReplayService(runtime).bind_profile_package(
            changed, fixture.profile_fixture
        )
    assert _fixture_snapshot(fixture) == source_before


@pytest.mark.parametrize(
    ("identity_kind", "expected_error"),
    (
        ("public-c", "public_c_sha256"),
        ("acquisition-hash", "采集 Profile hash"),
        ("acquisition-version", "采集 Profile version"),
    ),
)
def test_candidate_identity_error_is_rejected(
    runtime: abi12.Abi12Runtime,
    identity_kind: str,
    expected_error: str,
) -> None:
    fixture = build_multiframe_fixture()
    source_before = _fixture_snapshot(fixture)
    acquisition = runtime.profile_identity(fixture.profile_fixture)
    overrides: dict[str, Any] = {}
    if identity_kind == "public-c":
        overrides["public_c_sha256"] = _different_sha256(
            str(runtime.identity["dll_sha256"])
        )
    elif identity_kind == "acquisition-hash":
        overrides["acquisition_profile_hash"] = _different_sha256(
            str(acquisition["profile_hash"])
        )
    else:
        overrides["acquisition_profile_version"] = int(
            acquisition["profile_version"]
        ) + 1
    package = _build_candidate_package(
        runtime,
        fixture,
        s0_score_q16=0,
        **overrides,
    )

    with pytest.raises(ProfileBindingError, match=expected_error):
        TofReplayService(runtime).bind_profile_package(
            package, fixture.profile_fixture
        )
    assert _fixture_snapshot(fixture) == source_before


@pytest.mark.parametrize(
    ("refresh_crc", "expected_error"),
    (
        (False, "payload CRC 已失效"),
        (True, "accept_threshold_q16 与 ProfilePackage 不一致"),
    ),
)
def test_bound_native_stp1_payload_tampering_is_rejected(
    runtime: abi12.Abi12Runtime,
    refresh_crc: bool,
    expected_error: str,
) -> None:
    fixture = build_multiframe_fixture()
    source_before = _fixture_snapshot(fixture)
    package = _build_candidate_package(runtime, fixture, s0_score_q16=0)
    binding = TofReplayService(runtime).bind_profile_package(
        package, fixture.profile_fixture
    )
    policy = binding.ctypes_profile.stage_policies[int(StageId.S0)]
    payload = _policy_payload(policy)
    payload.accept_threshold_q16 += 1
    if refresh_crc:
        # 即使攻击者同步重算 CRC，包内 canonical 字段身份仍会阻止执行。
        policy.parameters.payload_crc32 = _payload_crc32(payload)

    package.assert_integrity()
    with pytest.raises(ProfileBindingError, match=expected_error):
        binding.verify(runtime)
    assert _fixture_snapshot(fixture) == source_before
