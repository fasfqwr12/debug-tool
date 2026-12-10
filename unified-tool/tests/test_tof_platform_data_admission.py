from __future__ import annotations

import zlib
from dataclasses import FrozenInstanceError, replace
from types import SimpleNamespace

import pytest

from core.tof_platform.data_admission import (
    AdmissionPurpose,
    AdmissionReason,
    DataGrade,
    admit_bundle,
)
from core.tof_platform.frame_contract import (
    FRAME_SCHEMA_VERSION,
    BundleStatus,
    DatasetRole,
    FrameBundleRecord,
    FrameEnvelopeRecord,
    MetadataPrefixLayout,
    SlotStatus,
    SourceKind,
    StageConfigRecord,
    StageId,
    StageSlot,
    VersionChain,
    WaveformSemantics,
)


HARDWARE_SET_HASH = "A" * 64
PROFILE_HASH = "B" * 64
BUILD_HASH = "C" * 64
PROFILE_VERSION = 7
CAPTURE_SEQUENCE_BY_STAGE = {
    StageId.S0: 101,
    StageId.S1: 4097,
    StageId.S2: 65539,
}


def _crc32_u16be(wave: list[int] | tuple[int, ...]) -> int:
    raw = b"".join(value.to_bytes(2, "big") for value in wave)
    return zlib.crc32(raw) & 0xFFFFFFFF


def _version() -> VersionChain:
    return VersionChain(
        device_model="i2-test",
        mcu_uid="mcu-001",
        hardware_version="hw-1",
        mcu_firmware_version="mcu-1",
        fpga_version="fpga-1",
        protocol_version="protocol-1",
        host_version="host-1",
        public_c_version="public-c-1",
        build_hash=BUILD_HASH,
    )


def _stage_config(stage: StageId, wave_count: int) -> StageConfigRecord:
    return StageConfigRecord(
        stage_id=stage,
        profile_version=PROFILE_VERSION,
        stage_config_hash=str(int(stage) + 1) * 64,
        tuning_mode="FREQUENCY",
        frequency_low_hz=90_000_000,
        frequency_high_hz=110_000_000,
        frequency_set_hz=100_000_000 + int(stage),
        frequency_set_control_code=100 + int(stage),
        ld_setpoint_mv=1200,
        apd_setpoint_mv=1800,
        tx_pulse_width_code=8,
        accumulation_budget=32,
        wave_sample_count=wave_count,
        sample_window_start_bins=0,
        physical_bin_offset_q16=0,
        delay_q16_bins=0,
        sample_period_ps=500,
    )


def _stage_config_shape_without_profile_version(stage: StageId, wave_count: int, *, profile_version: object = None, include_profile_version: bool = True) -> SimpleNamespace:
    values = {
        "stage_id": stage,
        "stage_config_hash": str(int(stage) + 1) * 64,
        "tuning_mode": "FREQUENCY",
        "frequency_low_hz": 90_000_000,
        "frequency_high_hz": 110_000_000,
        "frequency_set_hz": 100_000_000 + int(stage),
        "frequency_set_control_code": 100 + int(stage),
        "ld_setpoint_mv": 1200,
        "apd_setpoint_mv": 1800,
        "tx_pulse_width_code": 8,
        "accumulation_budget": 32,
        "wave_sample_count": wave_count,
        "sample_window_start_bins": 0,
        "physical_bin_offset_q16": 0,
        "delay_q16_bins": 0,
        "sample_period_ps": 500,
    }
    if include_profile_version:
        values["profile_version"] = profile_version
    return SimpleNamespace(**values)


def _frame(
    stage: StageId,
    *,
    capture_sequence: int | None = None,
    role: DatasetRole = DatasetRole.TRAIN,
    source_kind: SourceKind = SourceKind.SLIPWAY_LIVE,
    truth_group_id: str = "truth-group-1",
    hardware_param_set_id: str = HARDWARE_SET_HASH,
    profile_hash: str = PROFILE_HASH,
    version: VersionChain | None = None,
    waveform_semantics: WaveformSemantics = WaveformSemantics.RAW_SUM,
    wave_u16: list[int] | tuple[int, ...] | None = None,
    wave_crc32: int | None = None,
    labels: dict[str, str] | None = None,
) -> FrameEnvelopeRecord:
    wave = wave_u16 if wave_u16 is not None else [int(stage) + 1, 100, 200, 300]
    config = _stage_config(stage, len(wave))
    return FrameEnvelopeRecord(
        schema_version=FRAME_SCHEMA_VERSION,
        experiment_id="experiment-1",
        recipe_id="recipe-1",
        truth_group_id=truth_group_id,
        capture_id=f"capture-{stage.name.lower()}",
        capture_sequence=(
            CAPTURE_SEQUENCE_BY_STAGE[stage]
            if capture_sequence is None
            else capture_sequence
        ),
        repeat_id="repeat-1",
        dataset_role=role,
        source_kind=source_kind,
        hardware_param_set_id=hardware_param_set_id,
        profile_hash=profile_hash,
        version=version or _version(),
        stage_config=config,
        forced_stage=True,
        range_mode="FORCED_STAGE",
        target_mode="FIRST",
        environment_mode="NORMAL",
        waveform_semantics=waveform_semantics,
        metadata_prefix_layout=MetadataPrefixLayout.NONE,
        actual_accumulation=config.accumulation_budget,
        actual_frequency_hz=config.frequency_set_hz,
        actual_frequency_control_code=config.frequency_set_control_code,
        wave_u16=wave,
        wave_crc32=_crc32_u16be(wave) if wave_crc32 is None else wave_crc32,
        acquisition_complete=True,
        truth_mm=100_000,
        reflectance_percent=50.0,
        temperature_millic=25_000,
        labels=labels or {"scene": "SINGLE_TARGET"},
    )


def _bundle(
    *,
    role: DatasetRole = DatasetRole.TRAIN,
    source_kind: SourceKind | None = None,
) -> FrameBundleRecord:
    source = source_kind or (
        SourceKind.SYNTHETIC if role is DatasetRole.SYNTHETIC else SourceKind.SLIPWAY_LIVE
    )
    version = _version()
    slots = [
        StageSlot(
            stage_id=stage,
            status=SlotStatus.CAPTURED,
            frame=_frame(stage, role=role, source_kind=source, version=version),
        )
        for stage in StageId
    ]
    return FrameBundleRecord(
        schema_version=FRAME_SCHEMA_VERSION,
        experiment_id="experiment-1",
        truth_group_id="truth-group-1",
        repeat_id="repeat-1",
        dataset_role=role,
        hardware_param_set_id=HARDWARE_SET_HASH,
        profile_hash=PROFILE_HASH,
        bundle_status=BundleStatus.COMMITTED,
        slots=slots,
    )


def _replace_frame(
    bundle: FrameBundleRecord, stage: StageId, **changes: object
) -> FrameBundleRecord:
    slots: list[StageSlot] = []
    for slot in bundle.slots:
        if slot.stage_id == stage:
            assert slot.frame is not None
            slot = replace(slot, frame=replace(slot.frame, **changes))
        slots.append(slot)
    return replace(bundle, slots=slots)


def _assert_rejected(report, *reasons: AdmissionReason) -> None:
    assert report.accepted is False
    assert report.grade is DataGrade.REJECTED
    assert report.reason_codes == tuple(reason.value for reason in reasons)


def test_complete_synthetic_three_stage_bundle_is_admitted_for_control_only():
    report = admit_bundle(
        _bundle(role=DatasetRole.SYNTHETIC), AdmissionPurpose.SYNTHETIC_CONTROL
    )

    assert report.accepted is True
    assert report.grade is DataGrade.SYNTHETIC
    assert report.reason_codes == ()
    assert report.evidence_scope == "CONTROL_AND_INTERFACE_ONLY"


@pytest.mark.parametrize(
    ("role", "purpose", "grade"),
    [
        (DatasetRole.TRAIN, AdmissionPurpose.TRAIN, DataGrade.T1),
        (DatasetRole.VALIDATE, AdmissionPurpose.VALIDATE, DataGrade.V1),
        (DatasetRole.FINAL_TEST, AdmissionPurpose.FINAL_TEST, DataGrade.F1),
    ],
    ids=["train-t1", "validate-v1", "final-test-f1"],
)
def test_complete_real_three_stage_bundle_gets_role_bound_grade(role, purpose, grade):
    report = admit_bundle(_bundle(role=role), purpose)

    assert report.accepted is True
    assert report.grade is grade
    assert report.reason_codes == ()
    assert report.evidence_scope == "ADMISSION_BOUND_REPLAY"


def test_three_stage_capture_ids_are_distinct_and_identity_traceable():
    report = admit_bundle(_bundle(), AdmissionPurpose.TRAIN)

    assert report.accepted is True
    capture_ids = report.identity["capture_ids"].split(",")
    assert capture_ids == ["capture-s0", "capture-s1", "capture-s2"]
    assert all(capture_ids)
    assert len(capture_ids) == len(set(capture_ids)) == 3
    assert dict(report.identity["capture_sequence"]) == {
        0: (101,),
        1: (4097,),
        2: (65539,),
    }
    assert report.identity["repeat_id"] == "repeat-1"
    assert report.identity["profile_hash"] == PROFILE_HASH
    assert report.identity["profile_version"] == str(PROFILE_VERSION)
    assert report.identity["hardware_param_set_id"] == HARDWARE_SET_HASH
    assert BUILD_HASH in report.identity["version"]


def test_duplicate_three_stage_capture_id_is_rejected():
    bundle = _replace_frame(_bundle(), StageId.S2, capture_id="capture-s1")

    _assert_rejected(
        admit_bundle(bundle, AdmissionPurpose.TRAIN),
        AdmissionReason.CAPTURE_ID_MISMATCH,
    )


def test_missing_required_capture_sequence_is_rejected():
    bundle = _bundle()
    frame = bundle.slot_map()[StageId.S1].frame
    assert frame is not None
    object.__delattr__(frame, "capture_sequence")

    report = admit_bundle(bundle, AdmissionPurpose.TRAIN)

    _assert_rejected(report, AdmissionReason.CAPTURE_SEQUENCE_MISSING)
    assert report.issues[0].path == "slots.S1.capture_sequence"


@pytest.mark.parametrize(
    "value",
    [0, -1, True, 1.5, "1", 0x100000000],
    ids=["zero", "negative", "bool", "float", "text", "u32-overflow"],
)
def test_required_capture_sequence_must_be_positive_u32(value):
    bundle = _bundle()
    frame = bundle.slot_map()[StageId.S1].frame
    assert frame is not None
    object.__setattr__(frame, "capture_sequence", value)

    report = admit_bundle(bundle, AdmissionPurpose.TRAIN)

    _assert_rejected(report, AdmissionReason.CAPTURE_SEQUENCE_INVALID)
    assert report.issues[0].path == "slots.S1.capture_sequence"


def test_required_capture_sequences_must_be_unique_per_frame():
    bundle = _bundle()
    s1 = bundle.slot_map()[StageId.S1].frame
    s2 = bundle.slot_map()[StageId.S2].frame
    assert s1 is not None and s2 is not None
    object.__setattr__(s2, "capture_sequence", s1.capture_sequence)

    report = admit_bundle(bundle, AdmissionPurpose.TRAIN)

    _assert_rejected(report, AdmissionReason.CAPTURE_SEQUENCE_DUPLICATE)
    assert report.issues[0].path == "capture_sequence"


def test_missing_stage_profile_version_is_rejected():
    bundle = _bundle()
    bundle = _replace_frame(
        bundle,
        StageId.S1,
        stage_config=_stage_config_shape_without_profile_version(
            StageId.S1, 4, include_profile_version=False
        ),
    )

    _assert_rejected(
        admit_bundle(bundle, AdmissionPurpose.TRAIN),
        AdmissionReason.PROFILE_VERSION_MISSING,
    )


@pytest.mark.parametrize("value", [0, -1, True, "7"], ids=["zero", "negative", "bool", "text"])
def test_invalid_stage_profile_version_is_rejected(value):
    bundle = _replace_frame(
        _bundle(),
        StageId.S1,
        stage_config=_stage_config_shape_without_profile_version(
            StageId.S1, 4, profile_version=value
        ),
    )

    _assert_rejected(
        admit_bundle(bundle, AdmissionPurpose.TRAIN),
        AdmissionReason.PROFILE_VERSION_INVALID,
    )


def test_cross_stage_profile_version_is_rejected():
    bundle = _replace_frame(
        _bundle(),
        StageId.S2,
        stage_config=_stage_config_shape_without_profile_version(
            StageId.S2, 4, profile_version=PROFILE_VERSION + 1
        ),
    )

    _assert_rejected(
        admit_bundle(bundle, AdmissionPurpose.TRAIN),
        AdmissionReason.PROFILE_VERSION_MISMATCH,
    )


@pytest.mark.parametrize(
    ("role", "purpose"),
    [
        (DatasetRole.TRAIN, AdmissionPurpose.TRAIN),
        (DatasetRole.VALIDATE, AdmissionPurpose.VALIDATE),
        (DatasetRole.FINAL_TEST, AdmissionPurpose.FINAL_TEST),
    ],
    ids=["train", "validate", "final-test"],
)
@pytest.mark.parametrize(
    "field",
    ["truth_mm", "reflectance_percent"],
    ids=["truth-mm", "reflectance-percent"],
)
def test_formal_training_validation_and_final_test_require_coordinate_truth(role, purpose, field):
    bundle = _replace_frame(_bundle(role=role), StageId.S1, **{field: None})

    report = admit_bundle(bundle, purpose)

    _assert_rejected(report, AdmissionReason.COORDINATES_MISSING)
    assert report.issues[0].path == f"slots.S1.{field}"


@pytest.mark.parametrize(
    ("field", "value"),
    [("truth_mm", -1), ("reflectance_percent", 100.1)],
    ids=["negative-truth-mm", "reflectance-over-100"],
)
def test_coordinate_truth_values_must_be_in_admission_range(field, value):
    bundle = _replace_frame(_bundle(), StageId.S0, **{field: value})

    report = admit_bundle(bundle, AdmissionPurpose.TRAIN)

    _assert_rejected(report, AdmissionReason.COORDINATES_MISSING)
    assert report.issues[0].path == f"slots.S0.{field}"


@pytest.mark.parametrize(
    ("role", "purpose"),
    [
        (DatasetRole.TRAIN, AdmissionPurpose.TRAIN),
        (DatasetRole.VALIDATE, AdmissionPurpose.VALIDATE),
        (DatasetRole.FINAL_TEST, AdmissionPurpose.FINAL_TEST),
    ],
    ids=["train-t1", "validate-v1", "final-test-f1"],
)
@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("truth_mm", 100_777, AdmissionReason.TRUTH_MM_MISMATCH),
        ("reflectance_percent", 51.0, AdmissionReason.REFLECTANCE_MISMATCH),
    ],
    ids=["truth-mm-drift", "reflectance-drift"],
)
def test_coordinate_evidence_must_not_drift_across_required_stages(
    role, purpose, field, value, reason
):
    bundle = _replace_frame(_bundle(role=role), StageId.S1, **{field: value})

    report = admit_bundle(bundle, purpose)

    _assert_rejected(report, reason)
    assert report.issues[0].path == f"slots.S1.{field}"


def test_missing_s2_is_rejected_without_borrowing_a_frame():
    bundle = _bundle()
    report = admit_bundle(replace(bundle, slots=bundle.slots[:2]), AdmissionPurpose.TRAIN)

    _assert_rejected(report, AdmissionReason.STAGE_MISSING)
    assert report.issues[0].path == "slots.S2"


def test_cross_truth_group_frame_is_rejected():
    bundle = _replace_frame(_bundle(), StageId.S2, truth_group_id="truth-group-other")

    _assert_rejected(admit_bundle(bundle, AdmissionPurpose.TRAIN), AdmissionReason.GROUP_MISMATCH)


@pytest.mark.parametrize(
    ("field", "value", "reasons"),
    [
        (
            "version",
            replace(_version(), fpga_version="fpga-2"),
            (AdmissionReason.VERSION_MISMATCH,),
        ),
        (
            "version",
            replace(_version(), mcu_uid="mcu-002"),
            (AdmissionReason.VERSION_MISMATCH, AdmissionReason.DEVICE_MISMATCH),
        ),
        (
            "hardware_param_set_id",
            "D" * 64,
            (AdmissionReason.HARDWARE_SET_MISMATCH,),
        ),
        ("profile_hash", "E" * 64, (AdmissionReason.PROFILE_MISMATCH,)),
    ],
    ids=["version", "device", "hardware-set", "profile"],
)
def test_cross_stage_identity_mismatch_is_rejected(field, value, reasons):
    bundle = _replace_frame(_bundle(), StageId.S2, **{field: value})

    _assert_rejected(admit_bundle(bundle, AdmissionPurpose.TRAIN), *reasons)


def test_unknown_waveform_semantics_is_rejected():
    bundle = _replace_frame(
        _bundle(), StageId.S1, waveform_semantics=WaveformSemantics.UNKNOWN
    )

    _assert_rejected(
        admit_bundle(bundle, AdmissionPurpose.TRAIN),
        AdmissionReason.WAVE_SEMANTICS_UNKNOWN,
    )


def test_bad_wave_crc_is_rejected():
    bundle = _bundle()
    frame = bundle.slots[0].frame
    assert frame is not None
    bundle = _replace_frame(bundle, StageId.S0, wave_crc32=frame.wave_crc32 ^ 1)

    _assert_rejected(
        admit_bundle(bundle, AdmissionPurpose.TRAIN), AdmissionReason.WAVE_CRC_MISMATCH
    )


def test_expected_blocked_slot_cannot_enter_full_session_replay():
    bundle = _bundle()
    slots = list(bundle.slots)
    slots[2] = StageSlot(
        stage_id=StageId.S2,
        status=SlotStatus.EXPECTED_BLOCKED,
        frame=None,
        reason="NEAR_FIELD_GUARD",
    )
    report = admit_bundle(
        replace(bundle, slots=slots), AdmissionPurpose.FULL_SESSION_REPLAY
    )

    _assert_rejected(report, AdmissionReason.EXPECTED_BLOCKED)


@pytest.mark.parametrize(
    ("role", "wrong_purpose"),
    [
        (DatasetRole.TRAIN, AdmissionPurpose.VALIDATE),
        (DatasetRole.VALIDATE, AdmissionPurpose.TRAIN),
    ],
    ids=["train-as-v1", "v1-as-train"],
)
def test_train_and_v1_roles_cannot_contaminate_each_other(role, wrong_purpose):
    report = admit_bundle(_bundle(role=role), wrong_purpose)

    _assert_rejected(
        report,
        AdmissionReason.DATASET_ROLE_MISMATCH,
        AdmissionReason.TRAIN_VALIDATE_LEAKAGE,
    )


def test_contract_inputs_defensively_freeze_mutable_values():
    wave = [7, 8, 9, 10]
    labels = {"scene": "SINGLE_TARGET"}
    frame = _frame(StageId.S0, wave_u16=wave, labels=labels)
    slots = [StageSlot(StageId.S0, SlotStatus.CAPTURED, frame)]
    bundle = FrameBundleRecord(
        schema_version=FRAME_SCHEMA_VERSION,
        experiment_id="experiment-1",
        truth_group_id="truth-group-1",
        repeat_id="repeat-1",
        dataset_role=DatasetRole.TRAIN,
        hardware_param_set_id=HARDWARE_SET_HASH,
        profile_hash=PROFILE_HASH,
        bundle_status=BundleStatus.COMMITTED,
        slots=slots,
    )

    wave[0] = 999
    labels["scene"] = "AIR"
    slots.clear()

    assert frame.wave_u16 == (7, 8, 9, 10)
    assert dict(frame.labels) == {"scene": "SINGLE_TARGET"}
    assert len(bundle.slots) == 1
    with pytest.raises(FrozenInstanceError):
        frame.truth_group_id = "mutated"
    with pytest.raises(FrozenInstanceError):
        bundle.slots = ()
    with pytest.raises(TypeError):
        frame.labels["scene"] = "mutated"
