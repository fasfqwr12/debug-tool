"""编译 C ABI 探针，并与上位机 ctypes 绑定及 DLL 导出符号做一致性校验。"""
from __future__ import annotations

import ctypes
import json
import subprocess
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.ballistics_runner import (  # noqa: E402
    BALLISTICS_BUILD_DIR,
    BALLISTICS_GCC,
    BALLISTICS_SOURCE_DIR,
    BallisticsInput,
    BallisticsOutput,
    build_ballistics_dll,
)


EXPECTED_ABI_VERSION = 2
PROBE_C = ROOT / "tools" / "ballistics_abi_probe.c"
PROBE_EXE = BALLISTICS_BUILD_DIR / "ballistics_abi_probe.exe"


def _parse_probe_output(text: str) -> dict[str, int]:
    """把 C 探针的 key=value 输出转换为数值字典。"""
    values: dict[str, int] = {}
    for raw_line in text.splitlines():
        key, separator, value = raw_line.strip().partition("=")
        if not separator:
            continue
        values[key] = int(value)
    return values


def _ctypes_layout(struct_type: type[ctypes.Structure], name: str) -> dict[str, int]:
    """生成 ctypes 视角的结构体尺寸和字段偏移。"""
    values = {f"sizeof.{name}": ctypes.sizeof(struct_type)}
    for field_name, _field_type in struct_type._fields_:
        values[f"offset.{name}.{field_name}"] = getattr(struct_type, field_name).offset
    return values


def _compile_probe() -> tuple[bool, dict[str, Any]]:
    """使用与 DLL 相同的 MinGW C99 编译器构建布局探针。"""
    if not BALLISTICS_GCC.is_file():
        return False, {"error": f"gcc not found: {BALLISTICS_GCC}"}
    if not PROBE_C.is_file():
        return False, {"error": f"probe source missing: {PROBE_C}"}
    BALLISTICS_BUILD_DIR.mkdir(parents=True, exist_ok=True)
    command = [
        str(BALLISTICS_GCC),
        "-std=c99",
        "-Wall",
        "-Wextra",
        "-I",
        str(BALLISTICS_SOURCE_DIR),
        "-o",
        str(PROBE_EXE),
        str(PROBE_C),
    ]
    process = subprocess.run(command, cwd=str(ROOT), capture_output=True, text=True, timeout=30)
    result = {
        "command": command,
        "returncode": process.returncode,
        "stdout": process.stdout,
        "stderr": process.stderr,
        "path": str(PROBE_EXE),
    }
    return process.returncode == 0, result


def _verify_exports(dll_path: Path) -> tuple[bool, dict[str, Any]]:
    """通过 ctypes 解析导出入口，确认旧上位机所需函数仍可绑定。"""
    try:
        library = ctypes.CDLL(str(dll_path))
        version_entry = getattr(library, "ballistics_core_version")
        solve_entry = getattr(library, "ballistics_core_solve")
        version_entry.restype = ctypes.c_char_p
        solve_entry.argtypes = [ctypes.POINTER(BallisticsInput), ctypes.POINTER(BallisticsOutput)]
        solve_entry.restype = ctypes.c_int32
        version = version_entry().decode("ascii", errors="replace")
        return True, {
            "dll": str(dll_path),
            "symbols": ["ballistics_core_version", "ballistics_core_solve"],
            "version": version,
        }
    except Exception as exc:  # pragma: no cover - 只在本机 DLL 绑定失败时执行
        return False, {"dll": str(dll_path), "error": str(exc)}


def run_check() -> dict[str, Any]:
    """执行 ABI 尺寸、字段偏移与导出函数三类兼容性校验。"""
    build = build_ballistics_dll()
    if not build.get("success"):
        return {"success": False, "stage": "dll_build", "build": build}

    compiled, compile_result = _compile_probe()
    if not compiled:
        return {"success": False, "stage": "probe_build", "build": build, "probe": compile_result}

    process = subprocess.run([str(PROBE_EXE)], cwd=str(ROOT), capture_output=True, text=True, timeout=15)
    if process.returncode != 0:
        return {
            "success": False,
            "stage": "probe_run",
            "build": build,
            "probe": compile_result,
            "returncode": process.returncode,
            "stdout": process.stdout,
            "stderr": process.stderr,
        }

    c_layout = _parse_probe_output(process.stdout)
    ctypes_layout = {}
    ctypes_layout.update(_ctypes_layout(BallisticsInput, "ballistics_input_t"))
    ctypes_layout.update(_ctypes_layout(BallisticsOutput, "ballistics_output_t"))
    expected_layout = {"abi_version": EXPECTED_ABI_VERSION, **ctypes_layout}
    mismatches = [
        {"key": key, "c": c_layout.get(key), "ctypes": expected_value}
        for key, expected_value in expected_layout.items()
        if c_layout.get(key) != expected_value
    ]

    exports_ok, exports = _verify_exports(Path(str(build["dll_path"])))
    return {
        "success": not mismatches and exports_ok,
        "build": build,
        "probe": {
            **compile_result,
            "stdout": process.stdout,
            "layout": c_layout,
        },
        "ctypes_layout": ctypes_layout,
        "mismatches": mismatches,
        "exports": exports,
    }


def main() -> int:
    result = run_check()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("success") else 1


if __name__ == "__main__":
    raise SystemExit(main())
