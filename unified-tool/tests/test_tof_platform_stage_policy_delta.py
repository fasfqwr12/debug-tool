"""单阶段 STP1 增量物化的身份、指针图和差异白名单契约测试。

这些合成测试只证明 ABI12 运行对象的继承与防篡改边界，不证明真实测距性能、
T1/V1 资格或量产发布能力。
"""

from __future__ import annotations

import ctypes
import hashlib
import zlib
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from core.tof_platform import abi12
from core.tof_platform.frame_contract import StageId
from core.tof_platform.profile_binding import (
    ProfileBindingError,
    bind_stage_policy_delta,
    runtime_profile_graph_sha256,
    stage_policy_runtime_sha256,
)
from core.tof_platform.profile_contract import (
    Abi12BaselineIdentity,
    CanonicalBlock,
    ContractVersions,
    ProfileContractError,
    ProfileProvenanceScope,
    ProfileReleasePolicy,
    ReleaseEligibilityError,
    StagePolicyStp1DeltaPackage,
)
from tests.tof_platform_abi12_multiframe_fixtures import build_multiframe_fixture


REAL_PUBLIC_DLL = Path(
    "E:/tof/ruanjianshenzhenxuexi/tof-ranging-core/build/bin/tof_ranging_core.dll"
)
_STP1_FIELDS = (
    "policy_id",
    "policy_version",
    "feature_schema_version",
    "stage_id",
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
    if not REAL_PUBLIC_DLL.is_file():
        pytest.fail(f"ABI12 真实公共 DLL 不存在: {REAL_PUBLIC_DLL}", pytrace=False)
    digest = hashlib.sha256(REAL_PUBLIC_DLL.read_bytes()).hexdigest()
    return abi12.Abi12Runtime.load_for_testing(
        REAL_PUBLIC_DLL, expected_sha256=digest
    )


def _structure_bytes(value: ctypes.Structure) -> bytes:
    return ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))


def _payload_bytes(block: abi12.TofParameterBlock) -> bytes:
    size = int(block.payload_size)
    if size == 0:
        return b""
    assert block.payload
    return ctypes.string_at(block.payload, size)


def _parameter_blocks(
    profile: abi12.TofRangingProfile,
) -> tuple[tuple[str, abi12.TofParameterBlock], ...]:
    rows: list[tuple[str, abi12.TofParameterBlock]] = []
    for stage in range(3):
        rows.append(
            (f"stage_policies[{stage}]", profile.stage_policies[stage].parameters)
        )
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
    for index in range(len(profile.model_registry.items)):
        rows.append(
            (
                f"model_registry.items[{index}]",
                profile.model_registry.items[index].parameters,
            )
        )
    rows.append(("compensation_params", profile.compensation_params.parameters))
    return tuple(rows)


def _block_snapshot(
    profile: abi12.TofRangingProfile,
) -> dict[str, tuple[bytes, int, bytes]]:
    return {
        path: (
            _structure_bytes(block),
            int(block.payload or 0),
            _payload_bytes(block),
        )
        for path, block in _parameter_blocks(profile)
    }


def _stp1_payload(
    profile: abi12.TofRangingProfile, stage: int
) -> abi12.TofStagePolicyLinearV1Params:
    pointer = profile.stage_policies[stage].parameters.payload
    assert pointer
    return ctypes.cast(
        pointer, ctypes.POINTER(abi12.TofStagePolicyLinearV1Params)
    ).contents


def _replacement_manifest(
    profile: abi12.TofRangingProfile, stage: int
) -> dict[str, int]:
    source = _stp1_payload(profile, stage)
    values = {name: int(getattr(source, name)) for name in _STP1_FIELDS}
    values["bias_q16"] += 257
    return values


def _different_sha256(value: str) -> str:
    replacement = "0" if value[0].upper() != "0" else "1"
    return replacement + value[1:]


def _delta(
    runtime: abi12.Abi12Runtime,
    fixture: Any,
    *,
    target_stage: StageId = StageId.S0,
    baseline_graph_sha256: str | None = None,
    target_policy_sha256: str | None = None,
    replacement_payload: dict[str, int] | None = None,
    provenance_scope: ProfileProvenanceScope = ProfileProvenanceScope.SYNTHETIC,
    release_policy: ProfileReleasePolicy = ProfileReleasePolicy.NEVER,
) -> StagePolicyStp1DeltaPackage:
    profile = fixture.profile
    identity = runtime.profile_identity(fixture.profile_fixture)
    stage = int(target_stage)
    baseline = Abi12BaselineIdentity(
        profile_hash=str(identity["profile_hash"]),
        profile_version=int(identity["profile_version"]),
        runtime_graph_sha256=(
            baseline_graph_sha256 or runtime_profile_graph_sha256(profile)
        ),
        target_policy_sha256=(
            target_policy_sha256 or stage_policy_runtime_sha256(profile, target_stage)
        ),
    )
    return StagePolicyStp1DeltaPackage(
        versions=ContractVersions(),
        baseline=baseline,
        target_stage=target_stage,
        applied_profile_version=int(identity["profile_version"]) + 1,
        replacement_stp1=CanonicalBlock(
            section_id="STAGE_POLICY",
            schema_version=1,
            payload=(
                replacement_payload
                if replacement_payload is not None
                else _replacement_manifest(profile, stage)
            ),
        ),
        public_c_sha256=str(runtime.identity["dll_sha256"]),
        provenance_scope=provenance_scope,
        release_policy=release_policy,
    )


def _byte_region(offset: int, size: int) -> set[int]:
    return set(range(offset, offset + size))


def _allowed_outer_diff(target_stage: int) -> set[int]:
    profile_type = abi12.TofRangingProfile
    config_type = abi12.TofStageConfigSnapshot
    policy_type = abi12.TofStagePolicy
    block_type = abi12.TofParameterBlock
    allowed = _byte_region(profile_type.profile_version.offset, ctypes.sizeof(ctypes.c_uint32))
    allowed |= _byte_region(profile_type.profile_hash.offset, 32)
    for stage in range(3):
        allowed |= _byte_region(
            profile_type.stage_configs.offset
            + stage * ctypes.sizeof(config_type)
            + config_type.profile_version.offset,
            ctypes.sizeof(ctypes.c_uint32),
        )
    block_base = (
        profile_type.stage_policies.offset
        + target_stage * ctypes.sizeof(policy_type)
        + policy_type.parameters.offset
    )
    allowed |= _byte_region(
        block_base + block_type.payload_crc32.offset,
        ctypes.sizeof(ctypes.c_uint32),
    )
    allowed |= _byte_region(
        block_base + block_type.payload.offset,
        ctypes.sizeof(ctypes.c_void_p),
    )
    return allowed


@pytest.mark.parametrize(
    ("provenance_scope", "release_policy"),
    (
        (ProfileProvenanceScope.REAL, ProfileReleasePolicy.NEVER),
        (
            ProfileProvenanceScope.SYNTHETIC,
            ProfileReleasePolicy.EVIDENCE_GATED,
        ),
    ),
    ids=("real-provenance", "evidence-gated-release"),
)
def test_delta_constructor_rejects_publishable_source_or_policy(
    runtime: abi12.Abi12Runtime,
    provenance_scope: ProfileProvenanceScope,
    release_policy: ProfileReleasePolicy,
) -> None:
    fixture = build_multiframe_fixture()

    with pytest.raises(
        ProfileContractError,
        match=r"永久限定为 SYNTHETIC/NEVER",
    ):
        _delta(
            runtime,
            fixture,
            provenance_scope=provenance_scope,
            release_policy=release_policy,
        )


@pytest.mark.parametrize(
    ("field_name", "publishable_value"),
    (
        ("provenance_scope", ProfileProvenanceScope.REAL),
        ("release_policy", ProfileReleasePolicy.EVIDENCE_GATED),
    ),
    ids=("copy-as-real", "copy-as-evidence-gated"),
)
def test_delta_copy_cannot_upgrade_source_or_release_policy(
    runtime: abi12.Abi12Runtime,
    field_name: str,
    publishable_value: ProfileProvenanceScope | ProfileReleasePolicy,
) -> None:
    fixture = build_multiframe_fixture()
    package = _delta(runtime, fixture)

    with pytest.raises(
        ProfileContractError,
        match=r"永久限定为 SYNTHETIC/NEVER",
    ):
        replace(package, **{field_name: publishable_value})


@pytest.mark.parametrize(
    ("field_name", "publishable_value"),
    (
        ("provenance_scope", ProfileProvenanceScope.REAL),
        ("release_policy", ProfileReleasePolicy.EVIDENCE_GATED),
    ),
    ids=("tamper-as-real", "tamper-as-evidence-gated"),
)
def test_delta_rejects_post_creation_source_field_tampering(
    runtime: abi12.Abi12Runtime,
    field_name: str,
    publishable_value: ProfileProvenanceScope | ProfileReleasePolicy,
) -> None:
    fixture = build_multiframe_fixture()
    package = _delta(runtime, fixture)
    object.__setattr__(package, field_name, publishable_value)

    assert package.release_eligible is False
    with pytest.raises(ReleaseEligibilityError, match="永久禁止直接发布"):
        package.assert_release_eligible()
    with pytest.raises(
        ProfileContractError,
        match="StagePolicyStp1DeltaPackage 身份已失效",
    ):
        package.assert_integrity()
    with pytest.raises(
        ProfileContractError,
        match="StagePolicyStp1DeltaPackage 身份已失效",
    ):
        bind_stage_policy_delta(runtime, package, fixture.profile_fixture)


def test_delta_is_synthetic_never_and_permanently_unreleasable(
    runtime: abi12.Abi12Runtime,
) -> None:
    fixture = build_multiframe_fixture()
    package = _delta(runtime, fixture)
    copied = replace(package)

    assert copied.canonical_sha256 == package.canonical_sha256
    assert copied.canonical_bytes() == package.canonical_bytes()
    for candidate in (package, copied):
        assert candidate.provenance_scope is ProfileProvenanceScope.SYNTHETIC
        assert candidate.release_policy is ProfileReleasePolicy.NEVER
        assert candidate.release_blockers == (
            "SYNTHETIC_PROVENANCE",
            "RELEASE_POLICY_NEVER",
        )
        assert candidate.release_eligible is False
        with pytest.raises(ReleaseEligibilityError, match="永久禁止直接发布"):
            candidate.assert_release_eligible()


def test_delta_rejects_wrong_baseline_runtime_graph(runtime: abi12.Abi12Runtime) -> None:
    fixture = build_multiframe_fixture()
    actual = runtime_profile_graph_sha256(fixture.profile)
    package = _delta(
        runtime,
        fixture,
        baseline_graph_sha256=_different_sha256(actual),
    )

    with pytest.raises(ProfileBindingError, match="BASELINE_RUNTIME_GRAPH_MISMATCH"):
        bind_stage_policy_delta(runtime, package, fixture.profile_fixture)


def test_delta_rejects_wrong_target_policy_preimage(runtime: abi12.Abi12Runtime) -> None:
    fixture = build_multiframe_fixture()
    actual = stage_policy_runtime_sha256(fixture.profile, StageId.S0)
    package = _delta(
        runtime,
        fixture,
        target_policy_sha256=_different_sha256(actual),
    )

    with pytest.raises(ProfileBindingError, match="BASELINE_TARGET_POLICY_MISMATCH"):
        bind_stage_policy_delta(runtime, package, fixture.profile_fixture)


def test_delta_rejects_outer_policy_fields_disguised_as_stp1(
    runtime: abi12.Abi12Runtime,
) -> None:
    fixture = build_multiframe_fixture()
    payload = _replacement_manifest(fixture.profile, int(StageId.S0))
    payload["max_retries"] = 2
    package = _delta(runtime, fixture, replacement_payload=payload)

    with pytest.raises(ProfileBindingError, match="DELTA_STP1_FIELDS_MISMATCH"):
        bind_stage_policy_delta(runtime, package, fixture.profile_fixture)


def test_delta_verify_rejects_non_target_pointer_substitution(
    runtime: abi12.Abi12Runtime,
) -> None:
    fixture = build_multiframe_fixture()
    binding = bind_stage_policy_delta(
        runtime, _delta(runtime, fixture), fixture.profile_fixture
    )
    block = binding.ctypes_profile.signal_params[1].parameters
    cloned = ctypes.create_string_buffer(_payload_bytes(block))
    block.payload = ctypes.cast(cloned, ctypes.c_void_p)

    with pytest.raises(ProfileBindingError, match="NON_TARGET_PARAMETER_BLOCK_CHANGED"):
        binding.verify(runtime)


def test_delta_verify_rejects_non_target_payload_tampering_even_with_crc(
    runtime: abi12.Abi12Runtime,
) -> None:
    fixture = build_multiframe_fixture()
    binding = bind_stage_policy_delta(
        runtime, _delta(runtime, fixture), fixture.profile_fixture
    )
    block = binding.ctypes_profile.signal_params[1].parameters
    payload = ctypes.cast(
        block.payload, ctypes.POINTER(abi12.TofLegacyI2SignalParams)
    ).contents
    payload.min_z_x100 += 1
    block.payload_crc32 = zlib.crc32(_structure_bytes(payload)) & 0xFFFFFFFF

    with pytest.raises(
        ProfileBindingError,
        match="BASELINE_RUNTIME_GRAPH_MISMATCH|BASELINE_PROFILE_MUTATED",
    ):
        binding.verify(runtime)


def test_delta_verify_rejects_target_outer_change_outside_whitelist(
    runtime: abi12.Abi12Runtime,
) -> None:
    fixture = build_multiframe_fixture()
    binding = bind_stage_policy_delta(
        runtime, _delta(runtime, fixture), fixture.profile_fixture
    )
    binding.ctypes_profile.stage_policies[int(StageId.S0)].max_retries += 1

    with pytest.raises(ProfileBindingError, match="DELTA_OUTER_DIFF_OUTSIDE_WHITELIST"):
        binding.verify(runtime)


def test_delta_verify_rejects_target_payload_tampering_with_refreshed_crc(
    runtime: abi12.Abi12Runtime,
) -> None:
    fixture = build_multiframe_fixture()
    binding = bind_stage_policy_delta(
        runtime, _delta(runtime, fixture), fixture.profile_fixture
    )
    policy = binding.ctypes_profile.stage_policies[int(StageId.S0)]
    payload = _stp1_payload(binding.ctypes_profile, int(StageId.S0))
    payload.accept_threshold_q16 += 1
    policy.parameters.payload_crc32 = zlib.crc32(_structure_bytes(payload)) & 0xFFFFFFFF

    with pytest.raises(ProfileBindingError, match="DELTA_STP1_CONTENT_MISMATCH"):
        binding.verify(runtime)


def test_runtime_graph_identity_erases_payload_addresses(
    runtime: abi12.Abi12Runtime,
) -> None:
    fixture = build_multiframe_fixture()
    source = fixture.profile
    cloned = abi12.TofRangingProfile.from_buffer_copy(_structure_bytes(source))
    keepalive: list[Any] = []
    for (_, source_block), (_, cloned_block) in zip(
        _parameter_blocks(source), _parameter_blocks(cloned)
    ):
        raw = _payload_bytes(source_block)
        if not raw:
            continue
        buffer = ctypes.create_string_buffer(raw)
        keepalive.append(buffer)
        cloned_block.payload = ctypes.cast(buffer, ctypes.c_void_p)

    assert any(
        int(left.payload or 0) != int(right.payload or 0)
        for (_, left), (_, right) in zip(
            _parameter_blocks(source), _parameter_blocks(cloned)
        )
        if int(left.payload_size) > 0
    )
    assert runtime_profile_graph_sha256(cloned) == runtime_profile_graph_sha256(source)
    assert keepalive


@pytest.mark.parametrize("target_stage", (StageId.S0, StageId.S1, StageId.S2))
def test_delta_changes_only_target_stp1_and_identity_exceptions(
    runtime: abi12.Abi12Runtime,
    target_stage: StageId,
) -> None:
    fixture = build_multiframe_fixture()
    baseline = fixture.profile
    baseline_outer = _structure_bytes(baseline)
    baseline_blocks = _block_snapshot(baseline)
    package = _delta(runtime, fixture, target_stage=target_stage)
    binding = bind_stage_policy_delta(runtime, package, fixture.profile_fixture)
    candidate = binding.ctypes_profile
    candidate_outer = _structure_bytes(candidate)
    candidate_blocks = _block_snapshot(candidate)

    changed = {
        index
        for index, (left, right) in enumerate(zip(baseline_outer, candidate_outer))
        if left != right
    }
    assert changed
    assert changed <= _allowed_outer_diff(int(target_stage))
    assert tuple(int(item.profile_version) for item in candidate.stage_configs) == (
        package.applied_profile_version,
        package.applied_profile_version,
        package.applied_profile_version,
    )

    target_path = f"stage_policies[{int(target_stage)}]"
    for path, before in baseline_blocks.items():
        after = candidate_blocks[path]
        if path == target_path:
            assert after[1] != before[1]
            assert after[2] != before[2]
        else:
            assert after == before, path

    assert _structure_bytes(baseline) == baseline_outer
    assert _block_snapshot(baseline) == baseline_blocks
    assert runtime_profile_graph_sha256(candidate) == binding.applied_profile_hash
    assert bytes(candidate.profile_hash).hex().upper() == binding.applied_profile_hash
    assert binding.delta_package_sha256 == package.canonical_sha256
    assert binding.profile_package_sha256 is None
    binding.verify(runtime)
