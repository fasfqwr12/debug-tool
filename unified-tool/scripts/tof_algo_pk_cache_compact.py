"""Compact the i2 PK metric cache while preserving reproducible baselines.

The compact cache keeps run metadata, rerun manifests, fixed sampling indices,
and per-session summaries for every run. Trial/top/step/candidate evidence is
retained only for explicitly selected irreplaceable baselines. The source
database is never modified.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.i2_algo_storage import PK_CACHE_DB  # noqa: E402


DEFAULT_CACHE_DB = PK_CACHE_DB
INDEX_RESULT_TABLES = (
    "pk_trial_groups",
    "pk_trial_groups_v2",
    "pk_validation_runs",
    "pk_run_manifests",
    "pk_run_samples",
    "pk_run_summaries",
)
DETAIL_TABLES = (
    "pk_trial_results",
    "pk_top_results",
    "pk_step_results",
    "pk_candidate_results",
)
EXPECTED_TABLES = set(INDEX_RESULT_TABLES + DETAIL_TABLES)


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _read_only_uri(path: Path, immutable: bool = True) -> str:
    query = '?mode=ro'
    if immutable:
        query += '&immutable=1'
    return path.resolve().as_uri() + query


def _connect_read_only(path: Path, immutable: bool = True) -> sqlite3.Connection:
    return sqlite3.connect(_read_only_uri(path, immutable=immutable), uri=True)


def _remove_sqlite_family(path: Path) -> None:
    '''删除本轮生成的临时稳定快照及其旁路文件，不触碰正式源缓存。'''
    for candidate in (path, Path(str(path) + '-wal'), Path(str(path) + '-shm')):
        candidate.unlink(missing_ok=True)


def _create_stable_snapshot(source: Path, snapshot: Path) -> Dict[str, Any]:
    '''通过SQLite只读backup捕获包含已提交WAL事务的一致视图。'''
    if snapshot.exists():
        raise FileExistsError(snapshot)
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    src: sqlite3.Connection | None = None
    dst: sqlite3.Connection | None = None
    try:
        try:
            src = _connect_read_only(source, immutable=False)
            src.execute('pragma query_only=on')
            dst = sqlite3.connect(str(snapshot))
            src.backup(dst)
            dst.commit()
        finally:
            if dst is not None:
                dst.close()
            if src is not None:
                src.close()
    except Exception:
        _remove_sqlite_family(snapshot)
        raise

    try:
        with closing(_connect_read_only(snapshot)) as check_con:
            quick_check = str(check_con.execute('pragma quick_check').fetchone()[0])
    except Exception:
        _remove_sqlite_family(snapshot)
        raise
    if quick_check != 'ok':
        _remove_sqlite_family(snapshot)
        raise RuntimeError(f'stable source snapshot quick_check failed: {quick_check}')
    return {
        'method': 'sqlite_backup_from_read_only_connection',
        'bytes': snapshot.stat().st_size,
        'quick_check': quick_check,
    }


def _table_names(con: sqlite3.Connection) -> List[str]:
    return [
        str(row[0])
        for row in con.execute(
            "select name from sqlite_master "
            "where type='table' and name not like 'sqlite_%' order by name"
        )
    ]


def _primary_key_columns(con: sqlite3.Connection, table: str) -> List[str]:
    rows = list(con.execute(f"pragma table_info({_quote_ident(table)})"))
    return [str(row[1]) for row in sorted(rows, key=lambda row: int(row[5])) if int(row[5]) > 0]


def _table_digest(
    con: sqlite3.Connection,
    table: str,
    where_sql: str = "",
    params: Sequence[Any] = (),
) -> str:
    pk_cols = _primary_key_columns(con, table)
    order_sql = ",".join(_quote_ident(col) for col in pk_cols) if pk_cols else "rowid"
    sql = f"select * from {_quote_ident(table)}"
    if where_sql:
        sql += " where " + where_sql
    sql += " order by " + order_sql
    digest = hashlib.sha256()
    for row in con.execute(sql, tuple(params)):
        payload = json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        digest.update(len(payload).to_bytes(8, "little"))
        digest.update(payload)
    return digest.hexdigest()


def _count_rows(
    con: sqlite3.Connection,
    table: str,
    where_sql: str = "",
    params: Sequence[Any] = (),
) -> int:
    sql = f"select count(*) from {_quote_ident(table)}"
    if where_sql:
        sql += " where " + where_sql
    return int(con.execute(sql, tuple(params)).fetchone()[0])


def _sequences(con: sqlite3.Connection) -> Dict[str, int]:
    return {str(name): int(seq) for name, seq in con.execute("select name,seq from sqlite_sequence")}


def _set_sequences(con: sqlite3.Connection, sequences: Dict[str, int]) -> None:
    con.execute('delete from sqlite_sequence')
    for name, seq in sequences.items():
        con.execute(
            'insert into sqlite_sequence(name,seq) values (?,?)',
            (str(name), int(seq)),
        )


def _copy_schema(dst: sqlite3.Connection) -> None:
    table_rows = list(
        dst.execute(
            "select name,sql from src.sqlite_master "
            "where type='table' and name not like 'sqlite_%' order by name"
        )
    )
    actual = {str(name) for name, _ in table_rows}
    if actual != EXPECTED_TABLES:
        missing = sorted(EXPECTED_TABLES - actual)
        extra = sorted(actual - EXPECTED_TABLES)
        raise RuntimeError(f"unexpected schema: missing={missing}, extra={extra}")
    for _, sql in table_rows:
        dst.execute(str(sql))


def _copy_indexes(dst: sqlite3.Connection) -> None:
    for _, sql in dst.execute(
        "select name,sql from src.sqlite_master "
        "where type='index' and sql is not null order by name"
    ):
        dst.execute(str(sql))


def _copy_rows(dst: sqlite3.Connection, detailed_runs: Sequence[int]) -> None:
    for table in INDEX_RESULT_TABLES:
        print(f"copying {table} ...", flush=True)
        qtable = _quote_ident(table)
        dst.execute(f"insert into {qtable} select * from src.{qtable}")
        dst.commit()

    marks = ",".join("?" for _ in detailed_runs)
    for table in DETAIL_TABLES:
        print(f"copying {table} for runs {list(detailed_runs)} ...", flush=True)
        qtable = _quote_ident(table)
        dst.execute(
            f"insert into {qtable} select * from src.{qtable} where run_id in ({marks})",
            tuple(int(run_id) for run_id in detailed_runs),
        )
        dst.commit()


def _verify(
    source: Path,
    output: Path,
    detailed_runs: Sequence[int],
) -> Tuple[Dict[str, Any], Dict[str, str]]:
    where = "run_id in (" + ",".join("?" for _ in detailed_runs) + ")"
    params = tuple(int(run_id) for run_id in detailed_runs)
    counts: Dict[str, Any] = {}
    digests: Dict[str, str] = {}
    with closing(_connect_read_only(source)) as src, closing(_connect_read_only(output)) as dst:
        if _table_names(src) != _table_names(dst):
            raise RuntimeError("source and compact table sets differ")
        if _sequences(src) != _sequences(dst):
            raise RuntimeError(f"sqlite_sequence differs: src={_sequences(src)} dst={_sequences(dst)}")

        for table in INDEX_RESULT_TABLES:
            src_count = _count_rows(src, table)
            dst_count = _count_rows(dst, table)
            counts[table] = {"source": src_count, "compact": dst_count}
            if src_count != dst_count:
                raise RuntimeError(f"row count differs for {table}: {src_count} != {dst_count}")
            print(f"hashing retained table {table} ...", flush=True)
            src_hash = _table_digest(src, table)
            dst_hash = _table_digest(dst, table)
            if src_hash != dst_hash:
                raise RuntimeError(f"digest differs for {table}")
            digests[table] = dst_hash

        for table in DETAIL_TABLES:
            src_count = _count_rows(src, table, where, params)
            dst_count = _count_rows(dst, table)
            counts[table] = {
                "source": _count_rows(src, table),
                "retained": src_count,
                "compact": dst_count,
            }
            if src_count != dst_count:
                raise RuntimeError(f"retained row count differs for {table}: {src_count} != {dst_count}")
            print(f"hashing retained details {table} ...", flush=True)
            src_hash = _table_digest(src, table, where, params)
            dst_hash = _table_digest(dst, table)
            if src_hash != dst_hash:
                raise RuntimeError(f"digest differs for retained {table}")
            digests[table] = dst_hash

        integrity = str(dst.execute("pragma integrity_check").fetchone()[0])
        if integrity != "ok":
            raise RuntimeError(f"compact integrity_check failed: {integrity}")
        counts["integrity_check"] = integrity
    return counts, digests


def _compact_stable_cache(
    source: Path,
    output: Path,
    keep_runs: Iterable[int],
    keep_latest: int,
    manifest_path: Path | None,
    stable_source: Path,
    stable_info: Dict[str, Any],
    source_file_bytes: int,
    source_wal_bytes: int,
) -> Dict[str, Any]:
    source = source.resolve()
    output = output.resolve()
    if source == output:
        raise ValueError("source and output must differ")
    if not source.is_file():
        raise FileNotFoundError(source)
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)

    with closing(_connect_read_only(stable_source)) as src:
        latest = [
            int(row[0])
            for row in src.execute(
                "select id from pk_validation_runs order by id desc limit ?",
                (max(0, int(keep_latest)),),
            )
        ]
        requested = {int(run_id) for run_id in keep_runs}
        available = {
            int(row[0])
            for row in src.execute(
                "select id from pk_validation_runs where id in ("
                + ",".join("?" for _ in requested)
                + ")",
                tuple(sorted(requested)),
            )
        } if requested else set()
        missing = sorted(requested - available)
        if missing:
            raise ValueError(f"requested runs not found: {missing}")
        detailed_runs = sorted(available | set(latest))
        if not detailed_runs:
            raise ValueError("at least one detailed run must be retained")
        source_sequences = _sequences(src)
        page_size = int(src.execute("pragma page_size").fetchone()[0])
        user_version = int(src.execute("pragma user_version").fetchone()[0])
        application_id = int(src.execute("pragma application_id").fetchone()[0])

    started = time.time()
    dst: sqlite3.Connection | None = None
    try:
        dst = sqlite3.connect(str(output), uri=True)
        dst.execute(f"pragma page_size={page_size}")
        dst.execute("pragma journal_mode=off")
        dst.execute("pragma synchronous=off")
        dst.execute("pragma temp_store=file")
        dst.execute("pragma cache_size=-65536")
        dst.execute("attach database ? as src", (_read_only_uri(stable_source),))
        _copy_schema(dst)
        _copy_rows(dst, detailed_runs)
        _copy_indexes(dst)
        _set_sequences(dst, source_sequences)
        dst.execute(f"pragma user_version={user_version}")
        dst.execute(f"pragma application_id={application_id}")
        dst.commit()
        dst.execute("detach database src")
        dst.execute("pragma journal_mode=delete")
        dst.execute("pragma synchronous=normal")
        dst.close()
        dst = None

        counts, digests = _verify(stable_source, output, detailed_runs)
        result: Dict[str, Any] = {
            "schema": 1,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "source": str(source),
            "output": str(output),
            "source_bytes": int(stable_info['bytes']),
            "source_file_bytes": int(source_file_bytes),
            "source_wal_bytes_at_snapshot_start": int(source_wal_bytes),
            "stable_snapshot": dict(stable_info),
            "compact_bytes": output.stat().st_size,
            "saved_bytes": int(stable_info['bytes']) - output.stat().st_size,
            "detailed_runs": detailed_runs,
            "policy": {
                "all_run_metadata": True,
                "all_sampling_groups": True,
                "all_run_manifests": True,
                "all_run_sample_indices": True,
                "all_run_summaries": True,
                "trial_top_step_candidate_only_for_selected_runs": True,
            },
            "sequences": source_sequences,
            "counts": counts,
            "digests": digests,
            "elapsed_seconds": round(time.time() - started, 3),
        }
        if manifest_path is not None:
            manifest_path = manifest_path.resolve()
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text(
                json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            result["manifest"] = str(manifest_path)
        return result
    except Exception:
        if dst is not None:
            dst.close()
        if output.exists():
            output.unlink()
        raise


def compact_cache(
    source: Path,
    output: Path,
    keep_runs: Iterable[int],
    keep_latest: int,
    manifest_path: Path | None,
) -> Dict[str, Any]:
    source = source.resolve()
    output = output.resolve()
    if source == output:
        raise ValueError('source and output must differ')
    if not source.is_file():
        raise FileNotFoundError(source)
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)

    source_wal = Path(str(source) + '-wal')
    source_file_bytes = source.stat().st_size
    source_wal_bytes = source_wal.stat().st_size if source_wal.is_file() else 0
    stable_source = output.with_name(
        f'.{output.name}.stable-source-{os.getpid()}-{time.time_ns()}.sqlite'
    )
    stable_info = _create_stable_snapshot(source, stable_source)
    try:
        return _compact_stable_cache(
            source,
            output,
            keep_runs,
            keep_latest,
            manifest_path,
            stable_source,
            stable_info,
            source_file_bytes,
            source_wal_bytes,
        )
    finally:
        _remove_sqlite_family(stable_source)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=str(DEFAULT_CACHE_DB))
    parser.add_argument("--output", required=True)
    parser.add_argument("--keep-runs", nargs="+", type=int, default=[139])
    parser.add_argument("--keep-latest", type=int, default=0)
    parser.add_argument("--manifest", default="")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        result = compact_cache(
            Path(args.source),
            Path(args.output),
            args.keep_runs,
            args.keep_latest,
            Path(args.manifest) if args.manifest else None,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
