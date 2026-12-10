from __future__ import annotations

import sqlite3
from dataclasses import replace

import pytest

from core.tof_platform.capture_transaction_store import (
    CaptureTransactionError,
    CaptureTransactionIntegrityError,
    CaptureTransactionStore,
    CaptureTransactionValidationError,
)
from core.tof_platform.data_admission import DataGrade
from core.tof_platform.data_router import route_bundle
from core.tof_platform.frame_contract import (
    MetadataPrefixLayout,
    SlotStatus,
    StageId,
    StageSlot,
    WaveformSemantics,
)
from tests.test_tof_platform_data_router import _bundle, _context, _profile


def _replace_stage_frame(bundle, stage: StageId, **changes: object):
    """只改指定阶段，保持其他两帧及外层组头不动。"""

    slots = []
    for slot in bundle.slots:
        if slot.stage_id is stage:
            assert slot.frame is not None
            slot = replace(slot, frame=replace(slot.frame, **changes))
        slots.append(slot)
    return replace(bundle, slots=tuple(slots))


def _table_counts(db_path) -> tuple[int, int]:
    connection = sqlite3.connect(db_path)
    try:
        groups = int(connection.execute("SELECT COUNT(*) FROM capture_groups").fetchone()[0])
        frames = int(connection.execute("SELECT COUNT(*) FROM capture_frames").fetchone()[0])
        return groups, frames
    finally:
        connection.close()


def test_commit_restart_load_and_existing_data_router_revalidation(tmp_path) -> None:
    """合法 TRAIN 三段重启后仍是同一契约，并能走现有 T1 路由。"""

    profile = _profile()
    bundle = _bundle(profile=profile)
    db_path = tmp_path / "capture_transactions.db"

    receipt = CaptureTransactionStore(db_path).log_capture_group(bundle)
    restored = CaptureTransactionStore(db_path).load_capture_group(
        bundle.truth_group_id
    )

    assert restored == bundle
    assert receipt.frame_count == 3
    assert receipt.admission_grade is DataGrade.T1
    assert _table_counts(db_path) == (1, 3)

    routed = route_bundle(
        restored,
        {"item_id": "signal-judge", "target_role": "TRAIN"},
        manifest_context=_context(),
        acquisition_profile=profile,
    )
    assert routed.reason_codes == ()
    assert len(routed.accepted) == 3
    assert routed.admission_report is not None
    assert routed.admission_report.grade is DataGrade.T1
    routed.assert_integrity()

    status = CaptureTransactionStore(db_path).status()
    assert status["group_count"] == 1
    assert status["frame_count"] == 3
    assert status["role_counts"] == {"TRAIN": 1}
    assert status["device_connected"] is False
    assert status["legacy_rows_promoted"] == 0


def test_mid_transaction_failure_rolls_back_group_and_first_frame(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S1 写入前注入异常，验证组头和已写 S0 都不会残留。"""

    store = CaptureTransactionStore(tmp_path / "rollback.db")
    original = store._insert_frame_row

    def fail_on_s1(connection, truth_group_id, slot):
        if slot.stage_id is StageId.S1:
            raise RuntimeError("injected S1 write failure")
        return original(connection, truth_group_id, slot)

    monkeypatch.setattr(store, "_insert_frame_row", fail_on_s1)
    with pytest.raises(RuntimeError, match="injected"):
        store.log_capture_group(_bundle(profile=_profile()))

    assert _table_counts(store.db_path) == (0, 0)


@pytest.mark.parametrize(
    "mutator,reason",
    [
        (
            lambda bundle: replace(bundle, slots=bundle.slots[:2]),
            "S0、S1、S2",
        ),
        (
            lambda bundle: _replace_stage_frame(
                bundle, StageId.S1, truth_group_id="foreign-truth-group"
            ),
            "GROUP_MISMATCH",
        ),
        (
            lambda bundle: _replace_stage_frame(
                bundle, StageId.S1, acquisition_complete=False
            ),
            "CAPTURE_INCOMPLETE",
        ),
        (
            lambda bundle: _replace_stage_frame(
                bundle,
                StageId.S1,
                waveform_semantics=WaveformSemantics.UNKNOWN,
            ),
            "WAVE_SEMANTICS_UNKNOWN",
        ),
        (
            lambda bundle: _replace_stage_frame(
                bundle,
                StageId.S1,
                metadata_prefix_layout=MetadataPrefixLayout.UNKNOWN,
            ),
            "METADATA_LAYOUT_UNKNOWN",
        ),
        (
            lambda bundle: _replace_stage_frame(
                bundle,
                StageId.S1,
                wave_crc32=(bundle.slots[1].frame.wave_crc32 + 1) & 0xFFFFFFFF,
            ),
            "WAVE_CRC_MISMATCH",
        ),
    ],
)
def test_invalid_or_incomplete_group_fails_closed_without_rows(
    tmp_path, mutator, reason: str
) -> None:
    """缺段、借帧、半帧、未知语义和坏 CRC 均不允许部分落库。"""

    store = CaptureTransactionStore(tmp_path / f"reject-{reason}.db")
    invalid = mutator(_bundle(profile=_profile()))

    with pytest.raises(CaptureTransactionValidationError, match=reason):
        store.log_capture_group(invalid)

    assert _table_counts(store.db_path) == (0, 0)


def test_frame_index_tamper_is_rejected_after_restart(tmp_path) -> None:
    """即使槽位 JSON 未改，索引列被人工改动也必须拒绝读取。"""

    db_path = tmp_path / "tampered.db"
    bundle = _bundle(profile=_profile())
    CaptureTransactionStore(db_path).log_capture_group(bundle)

    connection = sqlite3.connect(db_path)
    try:
        connection.execute(
            "UPDATE capture_frames SET capture_sequence = capture_sequence + 99 "
            "WHERE truth_group_id = ? AND stage_id = 1",
            (bundle.truth_group_id,),
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(CaptureTransactionIntegrityError, match="索引列"):
        CaptureTransactionStore(db_path).load_capture_group(bundle.truth_group_id)


def test_legacy_range_snapshot_database_is_never_silently_migrated(tmp_path) -> None:
    """本切片禁止修改既有 i2_debug.db；旧库必须显式换专用路径。"""

    db_path = tmp_path / "legacy-i2.db"
    connection = sqlite3.connect(db_path)
    try:
        connection.execute("CREATE TABLE range_snapshots (id INTEGER PRIMARY KEY)")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(CaptureTransactionError, match="拒绝向旧"):
        CaptureTransactionStore(db_path)

    connection = sqlite3.connect(db_path)
    try:
        names = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    finally:
        connection.close()
    assert "capture_groups" not in names
    assert "capture_frames" not in names
