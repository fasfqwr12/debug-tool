'''统一ToF算法证据存储与固定重放的隔离故障回归。'''

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import i2_algo_storage as storage
from scripts import tof_algo_pk_cache_compact as compact_tool
from scripts import tof_algo_pk_cache_rerun as rerun_tool


PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def isolated_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    base = tmp_path / 'algo-store'
    monkeypatch.setattr(storage, 'I2_ALGO_DATA_DIR', base)
    monkeypatch.setattr(storage, 'PK_METRIC_DIR', base / 'pk_metric')
    monkeypatch.setattr(storage, 'PK_CACHE_DB', base / 'pk_metric' / 'cache.sqlite')
    monkeypatch.setattr(storage, 'ALGO_REGISTRY_PATH', base / 'registry.jsonl')
    monkeypatch.setattr(storage, 'DATASET_SNAPSHOT_DIR', base / 'datasets')
    monkeypatch.setattr(storage, 'DLL_SNAPSHOT_DIR', base / 'dlls')
    monkeypatch.setattr(storage, 'RERUN_DIR', base / 'reruns')
    storage.ensure_storage_dirs()
    return base


def _make_source_database(path: Path) -> None:
    con = sqlite3.connect(path)
    try:
        con.execute('create table samples(id integer primary key, value text not null)')
        con.execute('insert into samples(value) values (?)', ('fixed-input',))
        con.commit()
    finally:
        con.close()


def _insert_run(con: sqlite3.Connection, session_id: int = 64) -> int:
    cursor = con.execute(
        'insert into pk_validation_runs '
        '(created_at,db_path,dll_path,dll_version,filter_mode,sessions_json,'
        'trials,max_accum,seed,note) values (?,?,?,?,?,?,?,?,?,?)',
        (
            '2026-07-24 00:00:00',
            'input.sqlite',
            'algo.dll',
            'test',
            0,
            json.dumps([session_id]),
            1,
            2,
            1234,
            'isolated-test',
        ),
    )
    return int(cursor.lastrowid)


def test_corrupt_content_addressed_objects_are_not_reused(
    isolated_storage: Path,
    tmp_path: Path,
) -> None:
    source_db = tmp_path / 'source.sqlite'
    _make_source_database(source_db)
    dataset_path, dataset_digest = storage.ensure_dataset_snapshot(source_db)
    corrupt_dataset = b'corrupt-dataset-object'
    dataset_path.write_bytes(corrupt_dataset)

    with pytest.warns(RuntimeWarning, match='preserved'):
        repaired_path, repaired_digest = storage.ensure_dataset_snapshot(source_db)
    assert repaired_path == dataset_path
    assert repaired_digest == dataset_digest
    assert storage.sha256_file(repaired_path) == dataset_digest
    preserved_datasets = list(
        storage.DATASET_SNAPSHOT_DIR.glob(f'.corrupt-{dataset_digest[:12]}-*')
    )
    assert len(preserved_datasets) == 1
    assert preserved_datasets[0].read_bytes() == corrupt_dataset

    wrong_named_db = storage.DATASET_SNAPSHOT_DIR / (('0' * 64) + '.sqlite')
    shutil.copy2(source_db, wrong_named_db)
    wrong_named_bytes = wrong_named_db.read_bytes()
    with pytest.raises(RuntimeError, match='filename SHA-256 mismatch'):
        storage.ensure_dataset_snapshot(wrong_named_db)
    assert wrong_named_db.read_bytes() == wrong_named_bytes

    source_dll = tmp_path / 'algo.dll'
    source_dll.write_bytes(b'MZ-fixed-test-dll')
    dll_path, dll_digest = storage.ensure_dll_snapshot(source_dll)
    corrupt_dll = b'corrupt-dll-object'
    dll_path.write_bytes(corrupt_dll)
    with pytest.warns(RuntimeWarning, match='preserved'):
        repaired_dll, repaired_dll_digest = storage.ensure_dll_snapshot(source_dll)
    assert repaired_dll == dll_path
    assert repaired_dll_digest == dll_digest
    assert storage.sha256_file(repaired_dll) == dll_digest
    preserved_dlls = list(
        storage.DLL_SNAPSHOT_DIR.glob(f'.corrupt-{dll_digest[:12]}-*')
    )
    assert len(preserved_dlls) == 1
    assert preserved_dlls[0].read_bytes() == corrupt_dll

    wrong_named_dll = storage.DLL_SNAPSHOT_DIR / (('f' * 64) + '.dll')
    wrong_named_dll.write_bytes(b'MZ-wrong-name')
    with pytest.raises(RuntimeError, match='filename SHA-256 mismatch'):
        storage.ensure_dll_snapshot(wrong_named_dll)


def test_compaction_reads_committed_active_wal_without_mutating_source(
    tmp_path: Path,
) -> None:
    source = tmp_path / 'active-cache.sqlite'
    output = tmp_path / 'compact.sqlite'
    writer = sqlite3.connect(source)
    try:
        writer.execute('pragma journal_mode=wal').fetchone()
        storage.ensure_cache_schema(writer)
        writer.execute('pragma wal_checkpoint(truncate)').fetchone()
        writer.execute('pragma wal_autocheckpoint=0')
        run_id = _insert_run(writer)
        writer.execute(
            'insert into pk_run_manifests(run_id,row_json) values (?,?)',
            (run_id, json.dumps({'run_id': run_id}, separators=(',', ':'))),
        )
        writer.commit()

        wal = Path(str(source) + '-wal')
        assert wal.is_file() and wal.stat().st_size > 0
        immutable = sqlite3.connect(source.as_uri() + '?mode=ro&immutable=1', uri=True)
        try:
            assert immutable.execute('select count(*) from pk_validation_runs').fetchone()[0] == 0
        finally:
            immutable.close()

        source_hash_before = storage.sha256_file(source)
        wal_hash_before = storage.sha256_file(wal)
        result = compact_tool.compact_cache(source, output, [run_id], 0, None)
        assert storage.sha256_file(source) == source_hash_before
        assert storage.sha256_file(wal) == wal_hash_before
    finally:
        writer.close()

    check = sqlite3.connect(output)
    try:
        assert check.execute(
            'select count(*) from pk_validation_runs where id=?', (run_id,)
        ).fetchone()[0] == 1
        assert check.execute(
            'select count(*) from pk_run_manifests where run_id=?', (run_id,)
        ).fetchone()[0] == 1
    finally:
        check.close()
    assert result['stable_snapshot']['method'] == 'sqlite_backup_from_read_only_connection'
    assert result['source_wal_bytes_at_snapshot_start'] > 0
    assert not list(tmp_path.glob(f'.{output.name}.stable-source-*'))


def test_rerun_forwards_nonzero_stage2_delay_to_command_and_result(
    isolated_storage: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_db = tmp_path / 'input.sqlite'
    input_db.write_bytes(b'fixed-input-db')
    dll_path = tmp_path / 'algo.dll'
    dll_path.write_bytes(b'MZ-fixed-rerun-dll')
    source_cache = tmp_path / 'source-cache.sqlite'
    summary = {
        'session': 64,
        'expected': 'accept',
        'trials': 1,
        'success': 1,
        'success_rate': 1.0,
        'accepts': 1,
        'rejects': 0,
        'avg_stop': 1.0,
        'reason_counts': {'accepted': 1},
    }
    con = storage.connect_cache(source_cache)
    try:
        run_id = _insert_run(con)
        manifest = {
            'run_id': run_id,
            'input_db': str(input_db),
            'source_db': str(input_db),
            'input_sha256': storage.sha256_file(input_db),
            'dll_path': str(dll_path),
            'dll_source_path': str(dll_path),
            'loaded_dll_path': str(dll_path),
            'dll_sha256': storage.sha256_file(dll_path),
            'sessions': [64],
            'trials': 1,
            'max_accum': 2,
            'seed': 1234,
            'random_mode': 'sample',
            'sampler_version': int(rerun_tool.RANDOM_SAMPLER_VERSION) * 10,
            'top_n': 5,
            'filter_mode': 0,
            'no_stop': True,
            'blind_zone_mm': 321,
            'stage2_delay_emulate_bins': 7,
        }
        storage.store_run_manifest(con, run_id, manifest)
        storage.store_run_summaries(con, run_id, [summary])
        storage.store_run_sample(con, run_id, 64, 0, 0, [2, 4])
        con.commit()
    finally:
        con.close()

    captured: dict[str, object] = {}

    def fake_subprocess_run(command: list[str], **_kwargs: object) -> SimpleNamespace:
        captured['command'] = list(command)
        rerun_cache = Path(command[command.index('--cache-db') + 1])
        rerun_con = storage.connect_cache(rerun_cache)
        try:
            rerun_run_id = _insert_run(rerun_con)
            storage.store_run_summaries(rerun_con, rerun_run_id, [summary])
            storage.store_run_sample(rerun_con, rerun_run_id, 64, 0, 0, [2, 4])
            rerun_con.commit()
        finally:
            rerun_con.close()
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    monkeypatch.setattr(rerun_tool.subprocess, 'run', fake_subprocess_run)
    args = argparse.Namespace(
        cache_db=str(source_cache),
        run_id=run_id,
        allow_hash_mismatch=False,
        allow_sampler_mismatch=False,
        allow_summary_mismatch=False,
        output_dir=str(tmp_path / 'rerun-output'),
        dry_run=False,
    )
    result = rerun_tool.rerun(args)
    command = list(captured['command'])
    assert command[command.index('--stage2-delay-emulate-bins') + 1] == '7'
    assert command[command.index('--blind-zone-mm') + 1] == '321'
    assert '--no-stop' in command
    assert result['command'] == command
    assert result['behavior_parameters']['stage2_delay_emulate_bins'] == 7
    assert result['indices_match'] is True
    assert result['summaries_match'] is True


def _cache_run_counts(cache_db: Path, run_id: int) -> dict[str, int]:
    tables = (
        'pk_run_manifests',
        'pk_run_samples',
        'pk_run_summaries',
        'pk_trial_results',
        'pk_top_results',
        'pk_step_results',
        'pk_candidate_results',
    )
    con = sqlite3.connect(cache_db)
    try:
        return {
            table: int(con.execute(
                f'select count(*) from {table} where run_id=?',
                (int(run_id),),
            ).fetchone()[0])
            for table in tables
        }
    finally:
        con.close()


def test_three_profiles_and_nonzero_delay_real_subprocess(tmp_path: Path) -> None:
    formal_db = PROJECT_ROOT / 'data' / 'i2_debug.db'
    formal_dll = PROJECT_ROOT / 'core' / 'algo_c' / 'build' / 'i2_wave_replay.dll'
    cache_db = tmp_path / 'profile-cache.sqlite'
    algo_data = tmp_path / 'algo-data'
    registry = tmp_path / 'algo-registry.jsonl'
    env = dict(os.environ)
    env['I2_ALGO_DATA_DIR'] = str(algo_data)
    env['I2_ALGO_REGISTRY_PATH'] = str(registry)
    run_ids: dict[str, int] = {}
    output_counts: dict[str, int] = {}

    for profile in ('triage', 'train', 'full'):
        output_dir = tmp_path / f'output-{profile}'
        command = [
            sys.executable,
            str(PROJECT_ROOT / 'scripts' / 'tof_algo_pk_metric_closure.py'),
            '--db',
            str(formal_db),
            '--out-dir',
            str(output_dir),
            '--sessions',
            '64',
            '--trials',
            '1',
            '--max-accum',
            '1',
            '--seed',
            '20260724',
            '--random-mode',
            'sample',
            '--top-n',
            '4',
            '--filter-mode',
            '0',
            '--dll',
            str(formal_dll),
            '--cache-db',
            str(cache_db),
            '--result-profile',
            profile,
            '--note',
            f'g0-host-{profile}',
        ]
        if profile == 'full':
            command.extend((
                '--stage2-delay-emulate-bins',
                '3',
                '--export-steps',
                '--export-candidates',
            ))
        completed = subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            env=env,
            text=True,
            capture_output=True,
            timeout=120,
            check=False,
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        con = sqlite3.connect(cache_db)
        try:
            run_ids[profile] = int(
                con.execute('select max(id) from pk_validation_runs').fetchone()[0]
            )
        finally:
            con.close()
        output_counts[profile] = len(list(output_dir.glob('*')))

    counts = {
        profile: _cache_run_counts(cache_db, run_id)
        for profile, run_id in run_ids.items()
    }
    assert counts['triage']['pk_trial_results'] == 1
    assert counts['triage']['pk_top_results'] == 0
    assert counts['triage']['pk_step_results'] == 0
    assert counts['triage']['pk_candidate_results'] == 0
    assert counts['train']['pk_trial_results'] == 1
    assert counts['train']['pk_top_results'] == 0
    assert counts['train']['pk_step_results'] == 1
    assert counts['train']['pk_candidate_results'] == 0
    assert counts['full']['pk_trial_results'] == 1
    assert counts['full']['pk_top_results'] == 4
    assert counts['full']['pk_step_results'] == 1
    assert counts['full']['pk_candidate_results'] == 4
    for profile in ('triage', 'train', 'full'):
        assert counts[profile]['pk_run_manifests'] == 1
        assert counts[profile]['pk_run_samples'] == 1
        assert counts[profile]['pk_run_summaries'] == 1

    rerun_output = tmp_path / 'nonzero-delay-rerun'
    rerun_command = [
        sys.executable,
        str(PROJECT_ROOT / 'scripts' / 'tof_algo_pk_cache_rerun.py'),
        '--run-id',
        str(run_ids['full']),
        '--cache-db',
        str(cache_db),
        '--output-dir',
        str(rerun_output),
    ]
    rerun_completed = subprocess.run(
        rerun_command,
        cwd=PROJECT_ROOT,
        env=env,
        text=True,
        capture_output=True,
        timeout=120,
        check=False,
    )
    assert rerun_completed.returncode == 0, rerun_completed.stdout + rerun_completed.stderr
    verification = json.loads(
        (rerun_output / 'rerun_verification.json').read_text(encoding='utf-8')
    )
    child_command = list(verification['command'])
    delay_index = child_command.index('--stage2-delay-emulate-bins')
    assert child_command[delay_index + 1] == '3'
    assert verification['input_exact'] is True
    assert verification['dll_exact'] is True
    assert verification['sampler_exact'] is True
    assert verification['indices_match'] is True
    assert verification['summaries_match'] is True
    print('G0_PROFILE_INTEGRATION ' + json.dumps({
        'run_ids': run_ids,
        'counts': counts,
        'output_counts': output_counts,
        'stage2_delay_emulate_bins': child_command[delay_index + 1],
        'input_exact': verification['input_exact'],
        'dll_exact': verification['dll_exact'],
        'sampler_exact': verification['sampler_exact'],
        'indices_match': verification['indices_match'],
        'summaries_match': verification['summaries_match'],
    }, ensure_ascii=False, separators=(',', ':')))


def test_run365_full_rerun(tmp_path: Path) -> None:
    formal_cache = (
        PROJECT_ROOT / 'data' / 'i2_algo_validation' / 'pk_metric' / 'pk_metric_cache.sqlite'
    )
    output_dir = tmp_path / 'run365-rerun'
    command = [
        sys.executable,
        str(PROJECT_ROOT / 'scripts' / 'tof_algo_pk_cache_rerun.py'),
        '--run-id',
        '365',
        '--cache-db',
        str(formal_cache),
        '--output-dir',
        str(output_dir),
    ]
    completed = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        text=True,
        capture_output=True,
        timeout=600,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    verification = json.loads(
        (output_dir / 'rerun_verification.json').read_text(encoding='utf-8')
    )
    assert verification['success'] is True
    assert verification['input_exact'] is True
    assert verification['dll_exact'] is True
    assert verification['sampler_exact'] is True
    assert verification['sample_mappings'] == 400
    assert verification['indices_match'] is True
    assert verification['summaries_match'] is True
    print('G0_RUN365_RERUN ' + json.dumps({
        'source_run_id': verification['source_run_id'],
        'sample_mappings': verification['sample_mappings'],
        'input_exact': verification['input_exact'],
        'dll_exact': verification['dll_exact'],
        'sampler_exact': verification['sampler_exact'],
        'indices_match': verification['indices_match'],
        'summaries_match': verification['summaries_match'],
        'original_summary': verification['original_summary'],
        'rerun_summary': verification['rerun_summary'],
    }, ensure_ascii=False, separators=(',', ':')))
