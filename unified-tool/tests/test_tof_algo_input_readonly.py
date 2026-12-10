from __future__ import annotations

import base64
import hashlib
import sqlite3
from pathlib import Path

import pytest

from scripts import tof_algo_pk_metric_closure as closure


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_legacy_input(path: Path, with_labels: bool = False) -> None:
    con = sqlite3.connect(path)
    try:
        con.executescript(
            """
            create table debug_sessions (
                id integer primary key,
                project_name text not null,
                note text,
                started_at real not null,
                ended_at real,
                operator text
            );
            create table debug_measures (
                id integer primary key,
                session_id integer not null,
                ts real not null,
                wave_b64 text,
                pulse_width integer,
                stage integer,
                wave_count integer,
                peak_index integer,
                note text,
                user_tag text
            );
            insert into debug_sessions(id, project_name, note, started_at)
            values (66, '1400', 'legacy input', 1.0);
            """
        )
        wave = base64.b64encode(b"\x00\x01\x00\x02").decode("ascii")
        con.execute(
            "insert into debug_measures values (2760,66,2.0,?,428,2,1200,653,null,null)",
            (wave,),
        )
        if with_labels:
            con.executescript(
                """
                create table session_user_labels (
                    session_id integer primary key,
                    category text,
                    trial_mode text,
                    expected text,
                    target_mm integer,
                    note text,
                    updated_at text
                );
                insert into session_user_labels
                values (66, 'weak', 'accum_mixed', 'accept', 1400000, 'guard', 'now');
                """
            )
        con.commit()
    finally:
        con.close()


@pytest.mark.parametrize("with_labels", [False, True])
def test_legacy_input_loading_is_byte_stable(tmp_path: Path, with_labels: bool) -> None:
    db = tmp_path / "legacy.sqlite"
    _make_legacy_input(db, with_labels=with_labels)
    before_hash = _sha256(db)
    before_size = db.stat().st_size

    meta = closure._load_session_meta(db, 66)
    rows = closure._load_session_rows(db, 66)

    assert meta["project_name"] == "1400"
    assert meta.get("user_expected") == ("accept" if with_labels else None)
    assert len(rows) == 1
    assert rows[0]["measure_ref"] == "dm:2760"
    assert _sha256(db) == before_hash
    assert db.stat().st_size == before_size
    con = sqlite3.connect(db)
    try:
        tables = {row[0] for row in con.execute("select name from sqlite_master where type='table'")}
    finally:
        con.close()
    assert ("session_user_labels" in tables) is with_labels


def test_input_connection_rejects_writes(tmp_path: Path) -> None:
    db = tmp_path / "legacy.sqlite"
    _make_legacy_input(db)
    con = closure._connect_input_read_only(db)
    try:
        with pytest.raises(sqlite3.OperationalError):
            con.execute("create table forbidden_write(id integer)")
    finally:
        con.close()


def test_input_identity_guard_rejects_changed_bytes(tmp_path: Path) -> None:
    db = tmp_path / "legacy.sqlite"
    _make_legacy_input(db)
    expected = _sha256(db)
    assert closure._verify_input_identity(db, expected) == expected

    con = sqlite3.connect(db)
    try:
        con.execute("create table unexpected_mutation(id integer)")
        con.commit()
    finally:
        con.close()
    with pytest.raises(RuntimeError, match="input SHA-256 changed"):
        closure._verify_input_identity(db, expected)
