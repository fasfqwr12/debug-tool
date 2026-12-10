"""历史 i2 数据只读准入服务的聚焦测试。"""

from __future__ import annotations

import base64
import sqlite3
from pathlib import Path

from core.tof_platform.data_ingress_service import (
    H1_DIAGNOSTIC_ONLY,
    INVENTORY_ROUTE_H1,
    INVENTORY_ROUTE_RECAPTURE,
    REASON_FORMAL_CONTRACT_FIELDS_MISSING,
    REASON_LEGACY_NON_ATOMIC_GROUPING,
    REASON_LEGACY_STAGE_SEQUENCE_INVALID,
    REASON_LEGACY_WAVEFORM_INVALID,
    RECAPTURE_ACTION_NEW_ATOMIC_GROUP,
    REJECT_STRUCTURAL,
    T1_READY,
    scan_i2_database,
)


def _make_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    connection.execute(
        """CREATE TABLE range_snapshots (
        id INTEGER PRIMARY KEY, session_id INTEGER, force_stage INTEGER,
        stage_cycle_index INTEGER, stage_cycle_count INTEGER, protocol_cycle TEXT,
        target_mm REAL, actual_pos_mm REAL, reflectance TEXT, sample_repeat INTEGER,
        wave_b64 TEXT, wave_count INTEGER, wave_format TEXT, add_num_wave INTEGER,
        mcu_uid TEXT, hardware_version TEXT, software_version TEXT,
        firmware_fingerprint TEXT)"""
    )
    wave = base64.b64encode(b"\x00\x01\x00\x02").decode("ascii")
    rows = []
    for index, stage in enumerate((0, 1, 2), start=1):
        rows.append((index, 7, stage, index, 3, "S0S1S2", 10000, 10000, "10", 1, wave, 2, "u16be_b64", 20, "--", None, None, "--"))
    # 第二个事务只有 S0；它必须成为独立 REJECT，不能从前一组借帧。
    rows.append((4, 7, 0, 1, 3, "S0S1S2", 12000, 12000, "10", 1, wave, 2, "u16be_b64", 20, "--", None, None, "--"))
    connection.executemany(
        "INSERT INTO range_snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows
    )
    connection.commit()
    connection.close()


def test_scan_is_read_only_and_never_fabricates_t1(tmp_path: Path) -> None:
    database = tmp_path / "fixture.db"
    _make_database(database)
    before = database.read_bytes()

    result = scan_i2_database(database)

    assert database.read_bytes() == before
    assert result["read_only"] is True
    assert result["database_written"] is False
    assert result["device_connected"] is False
    assert result["total_frames"] == 4
    assert result["three_stage_candidate_groups"] == 2
    assert result["classification_counts"] == {
        H1_DIAGNOSTIC_ONLY: 1, T1_READY: 0, REJECT_STRUCTURAL: 1
    }
    assert all(group["truth_group_id"] is None for group in result["groups"])
    assert all(group["routed_to_data_router"] is False for group in result["groups"])
    assert result["truthfulness"]["frame_bundle_fabricated"] is False
    assert result["truthfulness"]["legacy_range_snapshots_can_be_t1"] is False
    assert result["inventory_schema_version"] == 1
    assert result["filter_facets"]["session_ids"] == [7]
    assert result["filter_facets"]["classifications"] == [
        H1_DIAGNOSTIC_ONLY, REJECT_STRUCTURAL
    ]
    assert result["filter_facets"]["reflectances"] == ["10"]
    assert REASON_LEGACY_NON_ATOMIC_GROUPING in result["groups"][0]["reason_codes"]
    assert REASON_FORMAL_CONTRACT_FIELDS_MISSING in result["groups"][0]["reason_codes"]
    assert REASON_LEGACY_STAGE_SEQUENCE_INVALID in result["groups"][1]["reason_codes"]
    complete, incomplete = result["groups"]
    assert complete["inventory_id"] == complete["legacy_pair_id"]
    assert complete["condition"] == {
        "target_mm": 10000.0,
        "actual_pos_mm": 10000.0,
        "reflectance": "10",
        "sample_repeat": 1,
    }
    assert complete["inventory_route"] == INVENTORY_ROUTE_H1
    assert complete["diagnostic_replay_allowed"] is True
    assert incomplete["inventory_route"] == INVENTORY_ROUTE_RECAPTURE
    assert incomplete["diagnostic_replay_allowed"] is False
    assert all(group["training_allowed"] is False for group in result["groups"])
    assert all(group["recapture_required"] is True for group in result["groups"])
    assert all(
        group["recapture_action"] == RECAPTURE_ACTION_NEW_ATOMIC_GROUP
        for group in result["groups"]
    )


def test_structural_wave_error_is_rejected(tmp_path: Path) -> None:
    database = tmp_path / "bad_wave.db"
    _make_database(database)
    connection = sqlite3.connect(database)
    connection.execute("UPDATE range_snapshots SET wave_b64='not-base64' WHERE id=2")
    connection.commit()
    connection.close()

    result = scan_i2_database(database)
    complete = result["groups"][0]
    assert complete["classification"] == REJECT_STRUCTURAL
    assert REASON_LEGACY_WAVEFORM_INVALID in complete["reason_codes"]
    assert any("无法解码" in reason for reason in complete["reasons"])


def test_legacy_rows_with_formal_looking_fields_still_cannot_be_t1(
    tmp_path: Path,
) -> None:
    """字段看似齐全也不能替代 capture_groups 的原子提交证明。"""

    database = tmp_path / "formal_looking_legacy.db"
    _make_database(database)
    connection = sqlite3.connect(database)
    formal_fields = (
        "experiment_id", "truth_group_id", "hardware_param_set_id",
        "stage_config_hash", "waveform_semantics",
        "metadata_prefix_layout", "physical_bin_offset",
        "sample_window_start", "delay_bins", "feature_schema_version",
        "protocol_version", "build_hash",
    )
    for field in formal_fields:
        connection.execute(f'ALTER TABLE range_snapshots ADD COLUMN "{field}" TEXT')
        connection.execute(
            f'UPDATE range_snapshots SET "{field}"=? WHERE id <= 3',
            (f"value-{field}",),
        )
    connection.execute(
        "UPDATE range_snapshots SET mcu_uid='uid', hardware_version='hw', "
        "software_version='sw', firmware_fingerprint='fw' WHERE id <= 3"
    )
    connection.commit()
    connection.close()

    result = scan_i2_database(database)
    complete = result["groups"][0]

    assert complete["missing_fields"] == []
    assert complete["classification"] == H1_DIAGNOSTIC_ONLY
    assert complete["truth_group_id"] is None
    assert complete["reason_codes"] == [REASON_LEGACY_NON_ATOMIC_GROUPING]
    assert complete["training_allowed"] is False
    assert complete["recapture_required"] is True
    assert result["classification_counts"][T1_READY] == 0
