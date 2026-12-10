from __future__ import annotations

import zlib
from dataclasses import replace

import pytest

from core.tof_platform.capture_bundle_builder import (
    CaptureBundleBuildError,
    CaptureGroupFacts,
    StageCaptureFacts,
    build_and_store_capture_group,
    build_capture_bundle,
)
from core.tof_platform.capture_transaction_store import CaptureTransactionStore
from core.tof_platform.data_admission import DataGrade
from core.tof_platform.data_router import route_bundle
from core.tof_platform.frame_contract import (
    DatasetRole,
    MetadataPrefixLayout,
    SourceKind,
    StageId,
    VersionChain,
    WaveformSemantics,
)
from tests.test_tof_platform_data_router import (
    HARDWARE_SET_HASH,
    _context,
    _profile,
)


def _crc(wave: tuple[int, ...]) -> int:
    raw = b"".join(value.to_bytes(2, "big") for value in wave)
    return zlib.crc32(raw) & 0xFFFFFFFF


def _version() -> VersionChain:
    return VersionChain(
        device_model="i2-explicit",
        mcu_uid="mcu-explicit-001",
        hardware_version="hw-explicit-1",
        mcu_firmware_version="mcu-explicit-1",
        fpga_version="fpga-explicit-1",
        protocol_version="protocol-explicit-1",
        host_version="host-explicit-1",
        public_c_version="public-c-abi12",
        build_hash="D" * 64,
    )


def _group(profile) -> CaptureGroupFacts:
    return CaptureGroupFacts(
        experiment_id="experiment-explicit-001",
        recipe_id="recipe-explicit-001",
        truth_group_id="truth-explicit-001",
        repeat_id="repeat-explicit-001",
        dataset_role=DatasetRole.TRAIN,
        hardware_param_set_id=HARDWARE_SET_HASH,
        profile_hash=profile.content_sha256,
    )


def _stage_facts(profile) -> tuple[StageCaptureFacts, ...]:
    version = _version()
    facts = []
    for stage_profile in profile.stage_configs:
        config = stage_profile.stage_config
        stage = config.stage_id
        wave = (int(stage) + 1, 100, 200, 300)
        facts.append(
            StageCaptureFacts(
                stage_id=stage,
                capture_id=f"explicit-capture-{stage.name.lower()}",
                capture_sequence=501 + int(stage),
                source_kind=SourceKind.SLIPWAY_LIVE,
                version=version,
                stage_config_hash=config.stage_config_hash,
                profile_version=config.profile_version,
                forced_stage=True,
                range_mode="FORCED_STAGE",
                target_mode="B",
                environment_mode="NORMAL",
                waveform_semantics=WaveformSemantics.RAW_SUM,
                metadata_prefix_layout=MetadataPrefixLayout.NONE,
                actual_accumulation=config.accumulation_budget,
                actual_frequency_hz=config.frequency_set_hz,
                actual_frequency_control_code=config.frequency_set_control_code,
                wave_u16=wave,
                wave_crc32=_crc(wave),
                acquisition_complete=True,
                truth_mm=10_000,
                reflectance_percent=10.0,
                temperature_millic=25_000,
                labels={"scene": "SINGLE_TARGET", "stage": stage.name},
            )
        )
    return tuple(facts)


def test_explicit_three_stage_facts_build_store_reload_and_route(tmp_path) -> None:
    """显式滑台事实可形成原子 TRAIN 事务并进入现有 DataRouter。"""

    profile = _profile()
    store = CaptureTransactionStore(tmp_path / "explicit-captures.db")
    result = build_and_store_capture_group(
        _group(profile), _stage_facts(profile), profile, store
    )

    assert result.admission_report.grade is DataGrade.T1
    assert result.storage_receipt.frame_count == 3
    restored = CaptureTransactionStore(store.db_path).load_capture_group(
        result.bundle.truth_group_id
    )
    assert restored == result.bundle
    routed = route_bundle(
        restored,
        {"item_id": "signal-judge", "target_role": "TRAIN"},
        manifest_context=_context(recipe_version="recipe-explicit-001"),
        acquisition_profile=profile,
    )
    assert routed.reason_codes == ()
    assert len(routed.accepted) == 3
    routed.assert_integrity()


@pytest.mark.parametrize(
    "mutator,match",
    [
        (lambda facts: (facts[1], facts[0], facts[2]), "S0、S1、S2"),
        (
            lambda facts: (
                facts[0],
                replace(facts[1], stage_config_hash="E" * 64),
                facts[2],
            ),
            "StageConfig hash",
        ),
        (
            lambda facts: (
                facts[0],
                replace(facts[1], version=replace(facts[1].version, mcu_uid="other")),
                facts[2],
            ),
            "VersionChain",
        ),
        (
            lambda facts: (facts[0], replace(facts[1], truth_mm=10_001), facts[2]),
            "truth_mm",
        ),
        (
            lambda facts: (
                facts[0],
                replace(facts[1], reflectance_percent=50.0),
                facts[2],
            ),
            "reflectance_percent",
        ),
        (
            lambda facts: (
                facts[0],
                replace(facts[1], temperature_millic=26_000),
                facts[2],
            ),
            "temperature_millic",
        ),
        (
            lambda facts: (
                facts[0],
                replace(facts[1], waveform_semantics=WaveformSemantics.UNKNOWN),
                facts[2],
            ),
            "波形语义",
        ),
        (
            lambda facts: (
                facts[0],
                replace(facts[1], wave_crc32=(facts[1].wave_crc32 + 1) & 0xFFFFFFFF),
                facts[2],
            ),
            "CRC32",
        ),
        (
            lambda facts: (facts[0], replace(facts[1], forced_stage=False), facts[2]),
            "强制分段",
        ),
        (
            lambda facts: (
                facts[0],
                replace(facts[1], actual_frequency_hz=None),
                facts[2],
            ),
            "实际频率",
        ),
    ],
)
def test_incomplete_or_cross_group_facts_fail_before_storage(
    tmp_path, mutator, match: str
) -> None:
    """错序、借帧、现场漂移和未知语义均不得产生数据库行。"""

    profile = _profile()
    store = CaptureTransactionStore(tmp_path / f"reject-{match}.db")
    with pytest.raises(CaptureBundleBuildError, match=match):
        build_and_store_capture_group(
            _group(profile), mutator(_stage_facts(profile)), profile, store
        )
    assert store.status()["group_count"] == 0
    assert store.status()["frame_count"] == 0


def test_declared_profile_identity_must_match_authoritative_profile() -> None:
    """调用方不能用另一份 Profile hash 包装当前 StageConfig。"""

    profile = _profile()
    group = replace(_group(profile), profile_hash="F" * 64)
    with pytest.raises(CaptureBundleBuildError, match="profile_hash"):
        build_capture_bundle(group, _stage_facts(profile), profile)
