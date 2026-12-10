"""Shared storage paths and retention helpers for i2 algorithm validation."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import time
import warnings
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence, Tuple


ROOT = Path(__file__).resolve().parent.parent
I2_ALGO_DATA_DIR = Path(
    os.environ.get("I2_ALGO_DATA_DIR", str(ROOT / "data" / "i2_algo_validation"))
).resolve()
PK_METRIC_DIR = I2_ALGO_DATA_DIR / "pk_metric"
PK_CACHE_DB = Path(os.environ.get("I2_ALGO_CACHE_DB", str(PK_METRIC_DIR / "pk_metric_cache.sqlite"))).resolve()
ALGO_REGISTRY_PATH = Path(
    os.environ.get("I2_ALGO_REGISTRY_PATH", str(I2_ALGO_DATA_DIR / "algo_registry.jsonl"))
).resolve()
DATASET_SNAPSHOT_DIR = I2_ALGO_DATA_DIR / "datasets"
DLL_SNAPSHOT_DIR = I2_ALGO_DATA_DIR / "dlls"
RERUN_DIR = I2_ALGO_DATA_DIR / "reruns"

RESULT_TABLES = (
    "pk_trial_results",
    "pk_top_results",
    "pk_step_results",
    "pk_candidate_results",
)


def ensure_storage_dirs() -> None:
    for path in (I2_ALGO_DATA_DIR, PK_METRIC_DIR, DATASET_SNAPSHOT_DIR, DLL_SNAPSHOT_DIR, RERUN_DIR):
        path.mkdir(parents=True, exist_ok=True)


def ensure_cache_schema(con: sqlite3.Connection) -> None:
    con.executescript(
        """
        create table if not exists pk_trial_groups (
            id integer primary key autoincrement,
            db_path text not null,
            session_id integer not null,
            seed integer not null,
            max_accum integer not null,
            trial integer not null,
            sample_n integer not null,
            row_count integer not null,
            row_indices_json text not null,
            used_refs text not null,
            created_at text not null,
            unique(db_path, session_id, seed, max_accum, trial, sample_n, row_count)
        );
        create index if not exists idx_pk_trial_groups_lookup
            on pk_trial_groups(db_path, session_id, seed, max_accum, trial, sample_n, row_count);

        create table if not exists pk_trial_groups_v2 (
            id integer primary key autoincrement,
            db_path text not null,
            session_id integer not null,
            seed integer not null,
            max_accum integer not null,
            trial integer not null,
            sample_n integer not null,
            row_count integer not null,
            sampler_version integer not null,
            row_indices_json text not null,
            used_refs text not null,
            created_at text not null,
            unique(db_path, session_id, seed, max_accum, trial, sample_n, row_count, sampler_version)
        );
        create index if not exists idx_pk_trial_groups_v2_lookup
            on pk_trial_groups_v2(db_path, session_id, seed, max_accum, trial, sample_n, row_count, sampler_version);

        create table if not exists pk_validation_runs (
            id integer primary key autoincrement,
            created_at text not null,
            db_path text not null,
            dll_path text not null,
            dll_version text not null,
            filter_mode integer not null,
            sessions_json text not null,
            trials integer not null,
            max_accum integer not null,
            seed integer not null,
            note text not null default ''
        );

        create table if not exists pk_run_manifests (
            run_id integer primary key,
            row_json text not null
        );

        create table if not exists pk_run_samples (
            run_id integer not null,
            session_id integer not null,
            trial integer not null,
            group_id integer not null,
            row_indices_json text not null default '',
            primary key(run_id, session_id, trial)
        );
        create index if not exists idx_pk_run_samples_group
            on pk_run_samples(group_id);

        create table if not exists pk_run_summaries (
            run_id integer not null,
            session_id integer not null,
            row_json text not null,
            primary key(run_id, session_id)
        );

        create table if not exists pk_trial_results (
            run_id integer not null,
            group_id integer not null,
            session_id integer not null,
            trial integer not null,
            decision text not null,
            success integer not null,
            stop_step integer not null,
            reason text not null,
            selected_peak integer not null,
            pk1_peak integer not null,
            pk1_score integer not null,
            pk2_peak integer not null,
            pk2_score integer not null,
            row_json text not null,
            primary key(run_id, group_id)
        );
        create index if not exists idx_pk_trial_results_session
            on pk_trial_results(run_id, session_id, success, decision);

        create table if not exists pk_top_results (
            run_id integer not null,
            group_id integer not null,
            rank integer not null,
            row_json text not null,
            primary key(run_id, group_id, rank)
        );

        create table if not exists pk_step_results (
            run_id integer not null,
            group_id integer not null,
            step_no integer not null,
            row_json text not null,
            primary key(run_id, group_id, step_no)
        );

        create table if not exists pk_candidate_results (
            run_id integer not null,
            group_id integer not null,
            step_no integer not null,
            candidate_order integer not null,
            row_json text not null,
            primary key(run_id, group_id, step_no, candidate_order)
        );
        """
    )
    con.commit()


def connect_cache(path: Path | str = PK_CACHE_DB) -> sqlite3.Connection:
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.execute("pragma journal_mode=wal")
    con.execute("pragma synchronous=normal")
    ensure_cache_schema(con)
    return con


def sha256_file(path: Path | str) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        while True:
            block = fh.read(4 * 1024 * 1024)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


_HEX_DIGITS = frozenset('0123456789abcdefABCDEF')


def _validate_archived_source(
    source: Path,
    directory: Path,
    suffix: str,
    label: str,
) -> str | None:
    '''校验内容寻址目录中的快速路径，禁止仅凭64位文件名信任对象。'''
    if source.parent != directory.resolve() or source.suffix.lower() != suffix:
        return None
    stem = source.stem
    if len(stem) != 64:
        return None
    if any(char not in _HEX_DIGITS for char in stem):
        raise RuntimeError(f'{label} snapshot has invalid content-addressed filename: {source}')
    declared = stem.lower()
    actual = sha256_file(source)
    if actual != declared:
        raise RuntimeError(
            f'{label} snapshot filename SHA-256 mismatch: '
            f'declared={declared} actual={actual} path={source}'
        )
    return actual


def _acquire_snapshot_lock(target: Path, timeout_seconds: float = 10.0) -> Tuple[int, Path]:
    '''用同目录独占锁串行化同一摘要对象的安装或修复。'''
    lock_path = target.with_name(f'.{target.name}.lock')
    deadline = time.monotonic() + max(0.1, float(timeout_seconds))
    while True:
        descriptor = -1
        try:
            descriptor = os.open(
                str(lock_path),
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
            )
            os.write(descriptor, f'pid={os.getpid()} time_ns={time.time_ns()}'.encode('ascii'))
            return descriptor, lock_path
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise RuntimeError(f'timed out waiting for snapshot lock: {lock_path}')
            time.sleep(0.02)
        except Exception:
            if descriptor >= 0:
                os.close(descriptor)
                lock_path.unlink(missing_ok=True)
            raise


def _release_snapshot_lock(descriptor: int, lock_path: Path) -> None:
    try:
        os.close(descriptor)
    finally:
        lock_path.unlink(missing_ok=True)


def _corrupt_snapshot_path(target: Path, actual_digest: str) -> Path:
    return target.with_name(
        f'.corrupt-{target.stem[:12]}-{actual_digest[:12]}-'
        f'{os.getpid()}-{time.time_ns():x}.bin'
    )


def _install_content_addressed_temp(
    temp: Path,
    target: Path,
    expected_digest: str,
    label: str,
) -> Path:
    '''安装已校验临时对象；损坏的同名对象先保留，再进行原子替换。'''
    expected = expected_digest.lower()
    temp_digest = sha256_file(temp)
    if temp_digest != expected:
        raise RuntimeError(
            f'{label} temporary snapshot SHA-256 mismatch: '
            f'expected={expected} actual={temp_digest} path={temp}'
        )

    descriptor, lock_path = _acquire_snapshot_lock(target)
    quarantine: Path | None = None
    try:
        if target.exists():
            actual = sha256_file(target)
            if actual == expected:
                return target
            quarantine = _corrupt_snapshot_path(target, actual)
            os.replace(target, quarantine)
            warnings.warn(
                f'{label} snapshot was corrupt and preserved at {quarantine}; '
                f'repairing {target}',
                RuntimeWarning,
                stacklevel=2,
            )

        try:
            os.replace(temp, target)
        except Exception:
            if quarantine is not None and quarantine.exists() and not target.exists():
                os.replace(quarantine, target)
            raise

        installed_digest = sha256_file(target)
        if installed_digest != expected:
            failed_copy = _corrupt_snapshot_path(target, installed_digest)
            os.replace(target, failed_copy)
            if quarantine is not None and quarantine.exists():
                os.replace(quarantine, target)
            raise RuntimeError(
                f'{label} installed snapshot SHA-256 mismatch: '
                f'expected={expected} actual={installed_digest} preserved={failed_copy}'
            )
        return target
    finally:
        temp.unlink(missing_ok=True)
        _release_snapshot_lock(descriptor, lock_path)


def ensure_dataset_snapshot(source_db: Path | str) -> Tuple[Path, str]:
    """Create a consistent, content-addressed SQLite snapshot."""
    ensure_storage_dirs()
    source = Path(source_db).resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    archived_digest = _validate_archived_source(
        source, DATASET_SNAPSHOT_DIR, '.sqlite', 'dataset'
    )
    if archived_digest is not None:
        return source, archived_digest

    temp = DATASET_SNAPSHOT_DIR / f".snapshot_{os.getpid()}_{time.time_ns()}.sqlite"
    src = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(str(temp))
    try:
        src.backup(dst)
        dst.commit()
    finally:
        dst.close()
        src.close()

    digest = sha256_file(temp)
    target = DATASET_SNAPSHOT_DIR / f"{digest}.sqlite"
    installed = _install_content_addressed_temp(temp, target, digest, 'dataset')
    return installed, digest


def ensure_dll_snapshot(source_dll: Path | str) -> Tuple[Path, str]:
    """Keep the exact validated DLL in a small content-addressed archive."""
    ensure_storage_dirs()
    source = Path(source_dll).resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    archived_digest = _validate_archived_source(source, DLL_SNAPSHOT_DIR, '.dll', 'DLL')
    if archived_digest is not None:
        return source, archived_digest
    digest = sha256_file(source)
    target = DLL_SNAPSHOT_DIR / f"{digest}.dll"
    temp = DLL_SNAPSHOT_DIR / f".{digest}.{os.getpid()}.{time.time_ns()}.tmp"
    try:
        shutil.copy2(source, temp)
        if sha256_file(temp) != digest:
            raise RuntimeError(f"DLL snapshot hash mismatch: {source}")
        installed = _install_content_addressed_temp(temp, target, digest, 'DLL')
        return installed, digest
    except Exception:
        temp.unlink(missing_ok=True)
        raise


def store_run_manifest(con: sqlite3.Connection, run_id: int, manifest: Dict[str, Any]) -> None:
    con.execute(
        "insert or replace into pk_run_manifests(run_id,row_json) values (?,?)",
        (int(run_id), json.dumps(manifest, ensure_ascii=False, separators=(",", ":"))),
    )
    con.commit()


def load_run_manifest(run_id: int, cache_db: Path | str = PK_CACHE_DB) -> Dict[str, Any] | None:
    con = sqlite3.connect(str(Path(cache_db).resolve()))
    try:
        ensure_cache_schema(con)
        row = con.execute("select row_json from pk_run_manifests where run_id=?", (int(run_id),)).fetchone()
        return json.loads(str(row[0])) if row else None
    finally:
        con.close()


def store_run_summaries(con: sqlite3.Connection, run_id: int, summaries: Sequence[Dict[str, Any]]) -> None:
    con.execute("delete from pk_run_summaries where run_id=?", (int(run_id),))
    for row in summaries:
        con.execute(
            "insert into pk_run_summaries(run_id,session_id,row_json) values (?,?,?)",
            (
                int(run_id),
                int(row.get("session") or row.get("session_id") or 0),
                json.dumps(dict(row), ensure_ascii=False, separators=(",", ":")),
            ),
        )
    con.commit()


def store_run_sample(
    con: sqlite3.Connection,
    run_id: int,
    session_id: int,
    trial: int,
    group_id: int,
    row_indices: Sequence[int] | None = None,
) -> None:
    """Map one run/trial to its fixed sample group with minimal duplication."""
    con.execute(
        "insert or replace into pk_run_samples "
        "(run_id,session_id,trial,group_id,row_indices_json) values (?,?,?,?,?)",
        (
            int(run_id),
            int(session_id),
            int(trial),
            int(group_id),
            json.dumps([int(x) for x in (row_indices or ())], separators=(",", ":"))
            if row_indices
            else "",
        ),
    )


def backfill_run_samples(cache_db: Path | str = PK_CACHE_DB) -> Dict[str, int]:
    """Recover compact run-to-index mappings before old trial rows are pruned."""
    con = connect_cache(cache_db)
    try:
        before = int(con.execute("select count(*) from pk_run_samples").fetchone()[0])
        con.execute(
            "insert or ignore into pk_run_samples(run_id,session_id,trial,group_id,row_indices_json) "
            "select run_id,session_id,trial,group_id,'' from pk_trial_results"
        )
        con.commit()
        after = int(con.execute("select count(*) from pk_run_samples").fetchone()[0])
        return {"before": before, "inserted": after - before, "after": after}
    finally:
        con.close()


def _summaries_from_trials(con: sqlite3.Connection, run_id: int) -> List[Dict[str, Any]]:
    rows = con.execute(
        "select session_id,decision,success,stop_step,reason,row_json "
        "from pk_trial_results where run_id=? order by session_id,trial",
        (int(run_id),),
    ).fetchall()
    grouped: Dict[int, List[sqlite3.Row | tuple]] = {}
    for row in rows:
        grouped.setdefault(int(row[0]), []).append(row)
    summaries: List[Dict[str, Any]] = []
    for session_id, items in sorted(grouped.items()):
        first = json.loads(str(items[0][5])) if items and items[0][5] else {}
        decisions = Counter(str(item[1]) for item in items)
        reasons = Counter(str(item[4]) for item in items)
        summaries.append(
            {
                "session": session_id,
                "label": first.get("label", ""),
                "expected": first.get("expected", ""),
                "trials": len(items),
                "success": sum(int(item[2]) for item in items),
                "success_rate": round(sum(int(item[2]) for item in items) / max(1, len(items)), 4),
                "accepts": decisions.get("accept", 0),
                "rejects": decisions.get("reject", 0),
                "avg_stop": round(sum(int(item[3]) for item in items) / max(1, len(items)), 3),
                "reason_counts": dict(reasons),
            }
        )
    return summaries


def backfill_cache_summaries(
    cache_db: Path | str = PK_CACHE_DB,
    registry_path: Path | str = ALGO_REGISTRY_PATH,
) -> Dict[str, int]:
    """Backfill compact summaries, preferring complete registry records."""
    con = connect_cache(cache_db)
    generated = 0
    imported = 0
    try:
        run_ids = [int(row[0]) for row in con.execute("select id from pk_validation_runs order by id")]
        for run_id in run_ids:
            if con.execute("select 1 from pk_run_summaries where run_id=? limit 1", (run_id,)).fetchone():
                continue
            summaries = _summaries_from_trials(con, run_id)
            if summaries:
                store_run_summaries(con, run_id, summaries)
                generated += 1

        registry = Path(registry_path)
        if registry.is_file():
            with registry.open("r", encoding="utf-8") as fh:
                for line in fh:
                    try:
                        item = json.loads(line)
                        run_id = int(item.get("cache_run_id") or 0)
                        summaries = item.get("summary") or []
                    except Exception:
                        continue
                    if run_id > 0 and summaries:
                        store_run_summaries(con, run_id, summaries)
                        imported += 1
        return {"generated_runs": generated, "registry_records": imported}
    finally:
        con.close()


def prune_cache_runs(
    run_ids: Iterable[int],
    cache_db: Path | str = PK_CACHE_DB,
    keep_trials: bool = False,
    vacuum_threshold_bytes: int = 64 * 1024 * 1024,
) -> Dict[str, Any]:
    ids = sorted({int(run_id) for run_id in run_ids if int(run_id) > 0})
    if not ids or not Path(cache_db).is_file():
        return {"success": True, "run_ids": ids, "deleted": {}}
    marks = ",".join("?" for _ in ids)
    tables = list(RESULT_TABLES[1:] if keep_trials else RESULT_TABLES)
    con = connect_cache(cache_db)
    deleted: Dict[str, int] = {}
    try:
        for table in tables:
            before = int(con.execute(f"select count(*) from {table} where run_id in ({marks})", ids).fetchone()[0])
            con.execute(f"delete from {table} where run_id in ({marks})", ids)
            deleted[table] = before
        con.commit()
        con.execute("pragma wal_checkpoint(truncate)")
        page_size = int(con.execute("pragma page_size").fetchone()[0])
        page_count_before = int(con.execute("pragma page_count").fetchone()[0])
        freelist_before = int(con.execute("pragma freelist_count").fetchone()[0])
        reclaimable_before = page_size * freelist_before
        vacuumed = False
        vacuum_error = ""
        if (
            reclaimable_before >= max(0, int(vacuum_threshold_bytes))
            and freelist_before * 5 >= max(1, page_count_before)
        ):
            try:
                con.execute("vacuum")
                con.execute("pragma wal_checkpoint(truncate)")
                vacuumed = True
            except Exception as exc:
                vacuum_error = str(exc)
        page_count_after = int(con.execute("pragma page_count").fetchone()[0])
        freelist_after = int(con.execute("pragma freelist_count").fetchone()[0])
        return {
            "success": True,
            "run_ids": ids,
            "keep_trials": bool(keep_trials),
            "deleted": deleted,
            "space_reclaim": {
                "page_size": page_size,
                "page_count_before": page_count_before,
                "freelist_pages_before": freelist_before,
                "reclaimable_bytes_before": reclaimable_before,
                "vacuumed": vacuumed,
                "vacuum_error": vacuum_error,
                "page_count_after": page_count_after,
                "freelist_pages_after": freelist_after,
            },
        }
    finally:
        con.close()
