from __future__ import annotations

import ctypes
import gc
from dataclasses import replace

import pytest

from core.tof_platform import abi12
from core.tof_platform.frame_contract import (
    FRAME_SCHEMA_VERSION,
    BundleStatus,
    DatasetRole,
    FrameBundleRecord,
    FrameEnvelopeRecord,
    MetadataPrefixLayout,
    SourceKind,
    StageConfigRecord,
    StageId,
    StageSlot,
    SlotStatus,
    VersionChain,
    WaveformSemantics,
)
from core.tof_platform.frame_marshalling import (
    FrameMarshallingError,
    marshal_database_frame_bundle,
    marshal_frame_bundle,
    stable_sha256,
)

HASH_A = "A" * 64
HASH_B = "B" * 64
HASH_C = "C" * 64
CAPTURE_SEQUENCES = {
    StageId.S0: 101,
    StageId.S1: 4097,
    StageId.S2: 65539,
}


def _version() -> VersionChain:
    return VersionChain("i2-test", "mcu-001", "hw-1", "mcu-1", "fpga-1", "protocol-1", "host-1", "public-c-1", HASH_C)


def _config(stage: StageId, *, voltage: bool = False) -> StageConfigRecord:
    return StageConfigRecord(
        stage_id=stage, stage_config_hash=str(int(stage) + 1) * 64,
        profile_version=17,
        tuning_mode="VOLTAGE" if voltage else "FREQUENCY",
        frequency_low_hz=None if voltage else 90_000_000 + int(stage),
        frequency_high_hz=None if voltage else 110_000_000 + int(stage),
        frequency_set_hz=None if voltage else 100_000_000 + int(stage),
        frequency_set_control_code=None if voltage else 100 + int(stage),
        ld_setpoint_mv=1200 + int(stage), apd_setpoint_mv=1800 + int(stage),
        tx_pulse_width_code=8 + int(stage), accumulation_budget=32 + int(stage),
        wave_sample_count=4, sample_window_start_bins=int(stage),
        physical_bin_offset_q16=16 * int(stage), delay_q16_bins=2 * int(stage), sample_period_ps=500,
    )


def _frame(stage: StageId, *, config: StageConfigRecord | None = None) -> FrameEnvelopeRecord:
    config = config or _config(stage)
    wave = (int(stage) + 1, 100, 200, 300)
    return FrameEnvelopeRecord(
        schema_version=FRAME_SCHEMA_VERSION, experiment_id="experiment-1", recipe_id="recipe-1",
        truth_group_id="truth-group-1", capture_id=f"capture-{int(stage)}",
        capture_sequence=CAPTURE_SEQUENCES[stage], repeat_id="repeat-1",
        dataset_role=DatasetRole.TRAIN, source_kind=SourceKind.DB_IMPORT,
        hardware_param_set_id=HASH_A, profile_hash=HASH_B, version=_version(), stage_config=config,
        forced_stage=True, range_mode="FORCED_STAGE", target_mode="FIRST", environment_mode="NORMAL",
        waveform_semantics=WaveformSemantics.RAW_SUM, metadata_prefix_layout=MetadataPrefixLayout.NONE,
        actual_accumulation=32 + int(stage), actual_frequency_hz=None if config.tuning_mode == "VOLTAGE" else 100_000_000 + int(stage),
        actual_frequency_control_code=None if config.tuning_mode == "VOLTAGE" else 100 + int(stage),
        wave_u16=wave, wave_crc32=0, acquisition_complete=True, truth_mm=100_000,
        reflectance_percent=50.0, temperature_millic=25_000, labels={"scene": "SINGLE_TARGET"},
    )


def _bundle(*, configs: dict[StageId, StageConfigRecord] | None = None) -> FrameBundleRecord:
    configs = configs or {}
    slots = tuple(StageSlot(stage, SlotStatus.CAPTURED, _frame(stage, config=configs.get(stage))) for stage in (StageId.S0, StageId.S1, StageId.S2))
    return FrameBundleRecord(
        schema_version=FRAME_SCHEMA_VERSION, experiment_id="experiment-1", truth_group_id="truth-group-1",
        repeat_id="repeat-1", dataset_role=DatasetRole.TRAIN, hardware_param_set_id=HASH_A,
        profile_hash=HASH_B, bundle_status=BundleStatus.COMMITTED, slots=slots,
    )


def _replace_frame(bundle: FrameBundleRecord, stage: StageId, **changes: object) -> FrameBundleRecord:
    slots = []
    for slot in bundle.slots:
        if slot.stage_id == stage:
            assert slot.frame is not None
            slot = replace(slot, frame=replace(slot.frame, **changes))
        slots.append(slot)
    return replace(bundle, slots=tuple(slots))


def test_complete_bundle_maps_all_three_stages_and_selected_stage():
    bundle = _bundle()
    result = marshal_frame_bundle(bundle, StageId.S1)
    expected_sequences = [101, 4097, 65539]
    assert isinstance(result, abi12.Abi12DatabaseStageFrame)
    assert result.stage_id == 1 and result.bundle.committed == 1 and result.bundle.present_mask == 0x07
    assert [stage.source_frame.stage_id for stage in result.bundle.stages] == [0, 1, 2]
    assert [slot.frame.capture_sequence for slot in bundle.slots if slot.frame is not None] == expected_sequences
    assert [stage.provenance.capture_sequence for stage in result.bundle.stages] == expected_sequences
    assert result.capture_id == "capture-1"
    assert result.capture_sequence == CAPTURE_SEQUENCES[StageId.S1]


@pytest.mark.parametrize("requested_stage", (StageId.S0, StageId.S1, StageId.S2))
def test_requested_stage_keeps_real_capture_sequence_without_position_derivation(requested_stage):
    result = marshal_database_frame_bundle(_bundle(), requested_stage)
    assert [stage.provenance.capture_sequence for stage in result.bundle.stages] == [101, 4097, 65539]
    assert result.capture_sequence == CAPTURE_SEQUENCES[requested_stage]
    assert result.capture_id == f"capture-{int(requested_stage)}"


def test_each_stage_keeps_its_own_tuning_mode_and_config_hash():
    bundle = _bundle(configs={StageId.S0: _config(StageId.S0), StageId.S1: _config(StageId.S1, voltage=True), StageId.S2: _config(StageId.S2)})
    result = marshal_frame_bundle(bundle, StageId.S0)
    assert [stage.stage_config.tuning_mode for stage in result.bundle.stages] == [1, 2, 1]
    assert [bytes(stage.stage_config.stage_config_hash) for stage in result.bundle.stages] == [bytes.fromhex("1" * 64), bytes.fromhex("2" * 64), bytes.fromhex("3" * 64)]
    assert result.bundle.stages[1].source_frame.frequency_valid == 0


def test_identity_fields_use_stable_sha256_bytes():
    result = marshal_frame_bundle(_bundle(), StageId.S0)
    first = result.bundle.stages[0].identity
    assert bytes(first.capture_id) == stable_sha256("capture-0")
    assert bytes(result.bundle.truth_group_id) == stable_sha256("truth-group-1")
    assert bytes(first.capture_id) != b"capture-0"


def test_same_bundle_is_byte_deterministic_across_calls():
    left, right = marshal_frame_bundle(_bundle(), 0), marshal_frame_bundle(_bundle(), 0)
    assert left.bundle.frame_schema_version == right.bundle.frame_schema_version
    assert bytes(left.bundle.truth_group_id) == bytes(right.bundle.truth_group_id)
    assert bytes(left.bundle.hardware_param_set_id) == bytes(right.bundle.hardware_param_set_id)
    for left_stage, right_stage in zip(left.bundle.stages, right.bundle.stages):
        assert bytes(ctypes.string_at(ctypes.byref(left_stage.identity), ctypes.sizeof(left_stage.identity))) == bytes(ctypes.string_at(ctypes.byref(right_stage.identity), ctypes.sizeof(right_stage.identity)))
        assert bytes(ctypes.string_at(ctypes.byref(left_stage.provenance), ctypes.sizeof(left_stage.provenance))) == bytes(ctypes.string_at(ctypes.byref(right_stage.provenance), ctypes.sizeof(right_stage.provenance)))
        assert bytes(ctypes.string_at(ctypes.byref(left_stage.stage_config), ctypes.sizeof(left_stage.stage_config))) == bytes(ctypes.string_at(ctypes.byref(right_stage.stage_config), ctypes.sizeof(right_stage.stage_config)))
        assert left_stage.source_frame.stage_id == right_stage.source_frame.stage_id
        assert [left_stage.source_frame.sample_words[i] for i in range(4)] == [right_stage.source_frame.sample_words[i] for i in range(4)]


def test_samples_are_u16_arrays_with_valid_pointers():
    result = marshal_frame_bundle(_bundle(), 2)
    for index, stage in enumerate(result.bundle.stages):
        pointer = stage.source_frame.sample_words
        assert bool(pointer) and stage.source_frame.sample_word_count == 4
        assert [pointer[offset] for offset in range(4)] == [index + 1, 100, 200, 300]
        assert ctypes.addressof(result.keepalive[index]) == ctypes.cast(pointer, ctypes.c_void_p).value


def test_keepalive_preserves_all_sample_storage_after_gc():
    result = marshal_frame_bundle(_bundle(), 0)
    pointers = [stage.source_frame.sample_words for stage in result.bundle.stages]
    gc.collect()
    assert [[pointer[index] for index in range(4)] for pointer in pointers] == [[1, 100, 200, 300], [2, 100, 200, 300], [3, 100, 200, 300]]


def test_database_alias_has_same_contract():
    result = marshal_database_frame_bundle(_bundle(), StageId.S2)
    assert result.stage_id == 2 and result.bundle.stages[2].source_frame.stage_id == 2


@pytest.mark.parametrize("stage_id", [-1, 3, 255, True, "S1"])
def test_invalid_requested_stage_is_rejected(stage_id):
    with pytest.raises((FrameMarshallingError, TypeError)):
        marshal_frame_bundle(_bundle(), stage_id)


def test_missing_stage_is_rejected():
    bundle = _bundle()
    with pytest.raises(FrameMarshallingError, match="完整包含"):
        marshal_frame_bundle(replace(bundle, slots=bundle.slots[:2]), 0)


def test_uncommitted_bundle_is_rejected():
    with pytest.raises(FrameMarshallingError, match="COMMITTED"):
        marshal_frame_bundle(replace(_bundle(), bundle_status=BundleStatus.INCOMPLETE), 0)


@pytest.mark.parametrize("field", ["waveform_semantics", "metadata_prefix_layout"])
def test_unsupported_wave_semantics_are_rejected(field):
    value = WaveformSemantics.PER_SHOT_AVERAGE if field == "waveform_semantics" else MetadataPrefixLayout.FREQ_CONTROL_AND_ACCUMULATION
    with pytest.raises(FrameMarshallingError, match="不支持"):
        marshal_frame_bundle(_replace_frame(_bundle(), StageId.S1, **{field: value}), 0)


def test_invalid_tuning_mode_is_rejected():
    config = _config(StageId.S1)
    object.__setattr__(config, "tuning_mode", "PWM")
    with pytest.raises(FrameMarshallingError, match="非法 tuning_mode"):
        marshal_frame_bundle(_replace_frame(_bundle(), StageId.S1, stage_config=config), 0)


def test_cross_stage_group_identity_is_rejected():
    with pytest.raises(FrameMarshallingError, match="truth_group_id"):
        marshal_frame_bundle(_replace_frame(_bundle(), StageId.S2, truth_group_id="other-group"), 0)


def test_incomplete_capture_is_rejected():
    with pytest.raises(FrameMarshallingError, match="采集未完成"):
        marshal_frame_bundle(_replace_frame(_bundle(), StageId.S0, acquisition_complete=False), 0)


def test_non_u16_sample_is_rejected_even_if_object_was_mutated():
    bundle = _bundle()
    frame = bundle.slots[0].frame
    assert frame is not None
    object.__setattr__(frame, "wave_u16", (True, 100, 200, 300))
    with pytest.raises(FrameMarshallingError, match="U16"):
        marshal_frame_bundle(bundle, 0)


def test_out_of_range_coordinate_is_rejected_even_if_contract_was_mutated():
    bundle = _bundle()
    frame = bundle.slots[0].frame
    assert frame is not None
    object.__setattr__(frame.stage_config, "delay_q16_bins", 1 << 31)
    with pytest.raises(FrameMarshallingError, match="I32"):
        marshal_frame_bundle(bundle, 0)


def test_frequency_stage_requires_complete_frequency_snapshot():
    bundle = _bundle()
    frame = bundle.slots[0].frame
    assert frame is not None
    object.__setattr__(frame, "actual_frequency_hz", None)
    with pytest.raises(FrameMarshallingError, match="实际频率字段不完整"):
        marshal_frame_bundle(bundle, 0)


def test_all_stage_pointers_are_distinct_and_keepalive_is_complete():
    result = marshal_frame_bundle(_bundle(), 0)
    addresses = [ctypes.cast(stage.source_frame.sample_words, ctypes.c_void_p).value for stage in result.bundle.stages]
    assert len(set(addresses)) == 3 and len(result.keepalive) == 3
