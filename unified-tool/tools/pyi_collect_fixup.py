# -*- coding: utf-8 -*-
"""PyInstaller COLLECT 兜底补全.

本机环境 (疑似 Tipray DLP/AV 拦截 PyInstaller 批量 .dll/.pyd 写入) 下, PyInstaller 的
COLLECT 阶段会"成功完成"却只建了空目录骨架, 把 Python 运行时 (python312.dll / *.pyd /
base_library.zip / numpy / PyQt6 ...) 整批漏拷, 导致打出来的 exe 一启动就报
"Failed to load Python DLL"。

本脚本解析 build/<name>/COLLECT-00.toc, 把其中 BINARY / EXTENSION / DATA 条目按 TOC 记录
的源路径直接拷到 dist/<name>/_internal, 补齐 COLLECT 漏掉的文件。已存在且大小一致的跳过。

用法:
    python tools/pyi_collect_fixup.py <COLLECT-00.toc> <dist/_internal 目录>
"""
import os
import re
import sys
import shutil
import zipfile

TUPLE_RE = re.compile(
    r"\(\s*'((?:[^'\\]|\\.)*)'\s*,\s*'((?:[^'\\]|\\.)*)'\s*,\s*'([A-Z_]+)'\s*\)"
)


def _unescape(text):
    if "\\" not in text:
        return text
    try:
        return text.encode("utf-8").decode("unicode_escape")
    except Exception:
        return text


def _base_library_has_encodings(path):
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
    except Exception as exc:  # noqa: BLE001
        print("  BAD base_library.zip: %s" % exc)
        return False
    return "encodings/__init__.pyc" in names or "encodings/__init__.py" in names


def fixup(toc_path, dest_internal):
    raw = open(toc_path, encoding="utf-8", errors="replace").read()
    entries = TUPLE_RE.findall(raw)
    copied = already = missing = errs = 0
    by_type = {}
    for dest_rel, src_path, typ in entries:
        by_type[typ] = by_type.get(typ, 0) + 1
        if typ not in ("BINARY", "EXTENSION", "DATA"):
            continue
        dr = _unescape(dest_rel)
        sp = _unescape(src_path)
        if not sp or not os.path.isfile(sp):
            missing += 1
            continue
        dst = os.path.join(dest_internal, dr)
        try:
            if os.path.isfile(dst) and os.path.getsize(dst) == os.path.getsize(sp):
                already += 1
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(sp, dst)
            copied += 1
        except Exception as exc:  # noqa: BLE001
            errs += 1
            if errs <= 10:
                print("  ERR %s <- %s : %s" % (dr, sp, exc))
    print("TOC entries: %d  types=%s" % (len(entries), by_type))
    print("copied=%d already=%d missing_src=%d errs=%d" % (copied, already, missing, errs))
    # 关键运行时文件校验
    must = ["python312.dll", "base_library.zip"]
    ok = True
    for m in must:
        present = os.path.isfile(os.path.join(dest_internal, m))
        print("  %s %s" % ("OK " if present else "MISSING", m))
        ok = ok and present
    base_zip = os.path.join(dest_internal, "base_library.zip")
    if os.path.isfile(base_zip):
        encodings_ok = _base_library_has_encodings(base_zip)
        print("  %s base_library.zip contains encodings" % ("OK " if encodings_ok else "MISSING"))
        ok = ok and encodings_ok
    if not ok:
        print("FATAL: core runtime still missing or corrupt after fixup")
        return 2
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(1)
    sys.exit(fixup(sys.argv[1], sys.argv[2]))
