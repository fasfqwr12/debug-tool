"""Recreate full PK evidence from a compact run manifest and fixed indices."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence, Tuple


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.i2_algo_storage import (  # noqa: E402
    PK_CACHE_DB,
    RERUN_DIR,
    connect_cache,
    sha256_file,
)
from scripts.tof_algo_pk_metric_closure import (  # noqa: E402
    RANDOM_MODE_CODES,
    RANDOM_SAMPLER_VERSION,
)


def _read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def _table_exists(con: sqlite3.Connection, table: str) -> bool:
    return con.execute(
        "select 1 from sqlite_master where type='table' and name=?",
        (str(table),),
    ).fetchone() is not None


def _load_manifest(con: sqlite3.Connection, run_id: int) -> Dict[str, Any]:
    if not _table_exists(con, "pk_run_manifests"):
        raise RuntimeError("cache has no pk_run_manifests table")
    row = con.execute(
        "select row_json from pk_run_manifests where run_id=?",
        (int(run_id),),
    ).fetchone()
    if row is None:
        raise RuntimeError(
            f"run {run_id} has no rerun manifest; historical run139 is retained as full evidence instead"
        )
    return dict(json.loads(str(row[0])))


def _load_summaries(con: sqlite3.Connection, run_id: int) -> List[Dict[str, Any]]:
    if not _table_exists(con, "pk_run_summaries"):
        return []
    return [
        dict(json.loads(str(row[0])))
        for row in con.execute(
            "select row_json from pk_run_summaries where run_id=? order by session_id",
            (int(run_id),),
        )
    ]


def _resolve_hashed_file(
    candidates: Iterable[str | Path | None],
    expected_sha256: str,
    label: str,
    allow_mismatch: bool,
) -> Tuple[Path, str, bool]:
    existing: List[Path] = []
    seen = set()
    for raw in candidates:
        if not raw:
            continue
        path = Path(str(raw)).resolve()
        key = str(path).casefold()
        if key in seen or not path.is_file():
            continue
        seen.add(key)
        existing.append(path)
        digest = sha256_file(path)
        if expected_sha256 and digest.lower() == expected_sha256.lower():
            return path, digest, True
    if allow_mismatch and existing:
        path = existing[0]
        return path, sha256_file(path), False
    if not existing:
        raise FileNotFoundError(f"{label} file is missing")
    actual = [(str(path), sha256_file(path)) for path in existing]
    raise RuntimeError(f"{label} SHA-256 mismatch: expected={expected_sha256} actual={actual}")


def _sample_rows(con: sqlite3.Connection, run_id: int) -> List[Tuple[int, int, int, str]]:
    if not _table_exists(con, "pk_run_samples"):
        raise RuntimeError("cache has no pk_run_samples table")
    return [
        (int(session_id), int(trial), int(group_id), str(indices_json or ""))
        for session_id, trial, group_id, indices_json in con.execute(
            "select session_id,trial,group_id,row_indices_json "
            "from pk_run_samples where run_id=? order by session_id,trial",
            (int(run_id),),
        )
    ]


def _chunks(values: Sequence[int], size: int = 500) -> Iterable[Sequence[int]]:
    for offset in range(0, len(values), size):
        yield values[offset : offset + size]


def _seed_fixed_groups(
    source_cache: Path,
    target_cache: Path,
    run_id: int,
    input_db: Path,
) -> Dict[str, Any]:
    with closing(_read_only(source_cache)) as src:
        mappings = _sample_rows(src, run_id)
        if not mappings:
            raise RuntimeError(f"run {run_id} has no fixed sample mappings")
        group_ids = sorted({group_id for _, _, group_id, _ in mappings if group_id > 0})
        rows: List[Tuple[Any, ...]] = []
        columns = [str(row[1]) for row in src.execute("pragma table_info(pk_trial_groups_v2)")]
        for chunk in _chunks(group_ids):
            marks = ",".join("?" for _ in chunk)
            rows.extend(src.execute(f"select * from pk_trial_groups_v2 where id in ({marks})", tuple(chunk)))
        found = {int(row[0]) for row in rows}
        missing = sorted(set(group_ids) - found)
        if missing:
            raise RuntimeError(f"run {run_id} references missing sample groups: {missing[:20]}")
        db_path_col = columns.index("db_path")
        normalized_rows = []
        for row in rows:
            values = list(row)
            values[db_path_col] = str(input_db.resolve())
            normalized_rows.append(tuple(values))

    dst = connect_cache(target_cache)
    try:
        if normalized_rows:
            marks = ",".join("?" for _ in columns)
            dst.executemany(
                f"insert or ignore into pk_trial_groups_v2 ({','.join(columns)}) values ({marks})",
                normalized_rows,
            )
        dst.commit()
    finally:
        dst.close()
    return {
        "sample_mappings": len(mappings),
        "referenced_groups": len(group_ids),
        "seeded_groups": len(normalized_rows),
        "direct_index_mappings": sum(1 for _, _, group_id, payload in mappings if group_id <= 0 and payload),
    }


def _resolved_indices(con: sqlite3.Connection, run_id: int) -> Dict[Tuple[int, int], List[int]]:
    result: Dict[Tuple[int, int], List[int]] = {}
    for session_id, trial, group_id, direct_json in _sample_rows(con, run_id):
        payload = direct_json
        if group_id > 0:
            row = con.execute(
                "select row_indices_json from pk_trial_groups_v2 where id=?",
                (int(group_id),),
            ).fetchone()
            if row is None:
                raise RuntimeError(f"missing group {group_id} for run {run_id}")
            payload = str(row[0])
        result[(session_id, trial)] = [int(x) for x in json.loads(payload or "[]")]
    return result


def _summary_signature(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    keys = (
        "session",
        "expected",
        "trials",
        "success",
        "success_rate",
        "accepts",
        "rejects",
        "avg_stop",
        "reason_counts",
    )
    return [
        {key: row.get(key) for key in keys}
        for row in sorted(rows, key=lambda item: int(item.get("session") or 0))
    ]


def _manifest_behavior_parameters(manifest: Dict[str, Any]) -> Dict[str, Any]:
    '''集中解析会影响固定重放行为的参数，防止新增字段只记录却未转发。'''
    return {
        'sessions': [int(value) for value in (manifest.get('sessions') or ())],
        'trials': int(manifest.get('trials') or 0),
        'max_accum': int(manifest.get('max_accum') or 0),
        'seed': int(manifest.get('seed') or 0),
        'random_mode': str(manifest.get('random_mode') or 'sample'),
        'top_n': int(manifest.get('top_n') or 5),
        'filter_mode': int(manifest.get('filter_mode') or 0),
        'no_stop': bool(manifest.get('no_stop')),
        'blind_zone_mm': int(manifest.get('blind_zone_mm') or 0),
        'stage2_delay_emulate_bins': int(
            manifest.get('stage2_delay_emulate_bins') or 0
        ),
    }


def rerun(args: argparse.Namespace) -> Dict[str, Any]:
    source_cache = Path(args.cache_db).resolve()
    if not source_cache.is_file():
        raise FileNotFoundError(source_cache)
    with closing(_read_only(source_cache)) as con:
        manifest = _load_manifest(con, int(args.run_id))
        original_summaries = _load_summaries(con, int(args.run_id))
        mapping_count = len(_sample_rows(con, int(args.run_id)))

    input_db, input_actual_sha, input_exact = _resolve_hashed_file(
        (manifest.get("input_db"), manifest.get("source_db")),
        str(manifest.get("input_sha256") or ""),
        "input database",
        bool(args.allow_hash_mismatch),
    )
    dll_path, dll_actual_sha, dll_exact = _resolve_hashed_file(
        (
            manifest.get("dll_path"),
            manifest.get("dll_source_path"),
            manifest.get("loaded_dll_path"),
        ),
        str(manifest.get("dll_sha256") or ""),
        "algorithm DLL",
        bool(args.allow_hash_mismatch),
    )

    behavior_parameters = _manifest_behavior_parameters(manifest)
    mode = str(behavior_parameters['random_mode'])
    current_sampler = int(RANDOM_SAMPLER_VERSION) * 10 + int(RANDOM_MODE_CODES.get(mode, 0))
    recorded_sampler = int(manifest.get("sampler_version") or 0)
    sampler_exact = current_sampler == recorded_sampler
    if not sampler_exact and not args.allow_sampler_mismatch:
        raise RuntimeError(
            f"sampler version mismatch: recorded={recorded_sampler}, current={current_sampler}"
        )

    expected_mapping_count = sum(int(row.get("trials") or 0) for row in original_summaries)
    if original_summaries and mapping_count != expected_mapping_count:
        raise RuntimeError(
            f"sample mapping count mismatch: mappings={mapping_count}, summaries={expected_mapping_count}"
        )

    stamp = time.strftime("%Y%m%d_%H%M%S")
    target = (
        Path(args.output_dir).resolve()
        if args.output_dir
        else (RERUN_DIR / f"run{int(args.run_id)}_{stamp}").resolve()
    )
    plan = {
        "source_run_id": int(args.run_id),
        "source_cache": str(source_cache),
        "target": str(target),
        "input_db": str(input_db),
        "input_sha256": input_actual_sha,
        "input_exact": input_exact,
        "dll_path": str(dll_path),
        "dll_sha256": dll_actual_sha,
        "dll_exact": dll_exact,
        "sampler_recorded": recorded_sampler,
        "sampler_current": current_sampler,
        "sampler_exact": sampler_exact,
        "sample_mappings": mapping_count,
        'behavior_parameters': behavior_parameters,
    }
    if args.dry_run:
        return {"success": True, "dry_run": True, **plan}

    target.mkdir(parents=True, exist_ok=False)
    cache_db = target / "rerun_cache.sqlite"
    output_dir = target / "evidence"
    output_dir.mkdir()
    registry_path = target / "algo_registry.jsonl"
    seeded = _seed_fixed_groups(source_cache, cache_db, int(args.run_id), input_db)

    command = [
        sys.executable,
        str(ROOT / "scripts" / "tof_algo_pk_metric_closure.py"),
        "--db",
        str(input_db),
        "--out-dir",
        str(output_dir),
        "--sessions",
        *[str(int(x)) for x in behavior_parameters['sessions']],
        "--trials",
        str(int(behavior_parameters['trials'])),
        "--max-accum",
        str(int(behavior_parameters['max_accum'])),
        "--seed",
        str(int(behavior_parameters['seed'])),
        "--random-mode",
        mode,
        "--top-n",
        str(int(behavior_parameters['top_n'])),
        "--filter-mode",
        str(int(behavior_parameters['filter_mode'])),
        "--dll",
        str(dll_path),
        "--cache-db",
        str(cache_db),
        "--no-input-snapshot",
        "--result-profile",
        "full",
        "--export-steps",
        "--export-candidates",
        "--note",
        f"rerun-of-run{int(args.run_id)}",
    ]
    if behavior_parameters['no_stop']:
        command.append("--no-stop")
    command.extend((
        '--blind-zone-mm',
        str(int(behavior_parameters['blind_zone_mm'])),
    ))
    command.extend((
        '--stage2-delay-emulate-bins',
        str(int(behavior_parameters['stage2_delay_emulate_bins'])),
    ))

    env = dict(os.environ)
    env["I2_ALGO_REGISTRY_PATH"] = str(registry_path)
    completed = subprocess.run(
        command,
        cwd=str(ROOT),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    (target / "stdout.log").write_text(completed.stdout or "", encoding="utf-8")
    (target / "stderr.log").write_text(completed.stderr or "", encoding="utf-8")
    if completed.returncode != 0:
        raise RuntimeError(
            f"rerun failed with exit code {completed.returncode}; see {target / 'stderr.log'}"
        )

    with closing(_read_only(cache_db)) as rerun_con:
        rerun_row = rerun_con.execute("select max(id) from pk_validation_runs").fetchone()
        rerun_run_id = int(rerun_row[0]) if rerun_row and rerun_row[0] is not None else 0
        rerun_summaries = _load_summaries(rerun_con, rerun_run_id)
        rerun_indices = _resolved_indices(rerun_con, rerun_run_id)
    with closing(_read_only(source_cache)) as source_con:
        original_indices = _resolved_indices(source_con, int(args.run_id))

    indices_match = original_indices == rerun_indices
    summaries_match = _summary_signature(original_summaries) == _summary_signature(rerun_summaries)
    result = {
        "success": bool(indices_match and (summaries_match or args.allow_summary_mismatch)),
        **plan,
        "seeded": seeded,
        "command": command,
        "returncode": completed.returncode,
        "rerun_cache_run_id": rerun_run_id,
        "indices_match": indices_match,
        "summaries_match": summaries_match,
        "original_summary": _summary_signature(original_summaries),
        "rerun_summary": _summary_signature(rerun_summaries),
    }
    (target / "rerun_verification.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    if not indices_match:
        raise RuntimeError(f"rerun indices differ; see {target / 'rerun_verification.json'}")
    if not summaries_match and not args.allow_summary_mismatch:
        raise RuntimeError(f"rerun summary differs; see {target / 'rerun_verification.json'}")
    return result


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--cache-db", default=str(PK_CACHE_DB))
    parser.add_argument("--output-dir", default="")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--allow-hash-mismatch", action="store_true")
    parser.add_argument("--allow-sampler-mismatch", action="store_true")
    parser.add_argument("--allow-summary-mismatch", action="store_true")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    try:
        result = rerun(parse_args(argv))
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("success") else 2


if __name__ == "__main__":
    raise SystemExit(main())
