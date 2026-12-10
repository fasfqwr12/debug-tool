#!/usr/bin/env python3
"""Overlay selected source packages into a PyInstaller _internal directory."""

from __future__ import annotations

import fnmatch
import shutil
import sys
from pathlib import Path


EXCLUDE_NAMES = {"__pycache__"}
EXCLUDE_PATTERNS = ("*.pyc", "*.binbak", "*.bak*", "*.tmp", "*.plain.codex.*")


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _skip(path: Path, rel: Path) -> bool:
    if any(part in EXCLUDE_NAMES for part in rel.parts):
        return True
    return any(fnmatch.fnmatch(path.name, pattern) for pattern in EXCLUDE_PATTERNS)


def overlay_package(repo_root: Path, internal_root: Path, package: str) -> int:
    src_root = (repo_root / package).resolve()
    dst_root = (internal_root / package).resolve()
    internal_resolved = internal_root.resolve()

    if not src_root.is_dir():
        raise FileNotFoundError(f"source package missing: {src_root}")
    if not _is_relative_to(dst_root, internal_resolved):
        raise RuntimeError(f"refuse to write outside _internal: {dst_root}")

    if dst_root.exists():
        shutil.rmtree(dst_root)
    dst_root.mkdir(parents=True, exist_ok=True)

    copied = 0
    for src in src_root.rglob("*"):
        if not src.is_file():
            continue
        rel = src.relative_to(src_root)
        if _skip(src, rel):
            continue
        dst = dst_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied += 1
    return copied


def main(argv: list[str]) -> int:
    if len(argv) < 4:
        print("usage: package_source_overlay.py <repo_root> <dist/_internal> <package> [package...]", file=sys.stderr)
        return 2

    repo_root = Path(argv[1]).resolve()
    internal_root = Path(argv[2]).resolve()
    if not internal_root.is_dir():
        print(f"_internal directory missing: {internal_root}", file=sys.stderr)
        return 2

    ok = True
    for package in argv[3:]:
        try:
            copied = overlay_package(repo_root, internal_root, package)
            total = sum(1 for p in (internal_root / package).rglob("*") if p.is_file())
            print(f"  overlaid _internal\\{package}: copied={copied} total={total} files")
            ok = ok and copied > 0
        except Exception as exc:  # noqa: BLE001
            print(f"ERROR overlay {package}: {exc}", file=sys.stderr)
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
