"""模块化前后弹道 C 核心的 52 点严格等价门禁。

本工具只在上位机本地加载两个 DLL：模块化前的历史产物与由当前模块源码
独立编译出的产物。它不会打开 BLE、串口、W515、N32 或外部弹道板。

每个用例先生成线上实际的 52 字节请求帧，再回读量化输入。两个 DLL 使用
的正是这份量化输入，而不是页面里可能尚未量化的浮点原值。
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import scope_protocol
from core.ballistics_runner import (
    BALLISTICS_CORE_SOURCES,
    BALLISTICS_GCC,
    BallisticsInput,
    BallisticsOutput,
    _make_input,
    ballistics_core_source_hash,
    ballistics_core_source_manifest,
)


# 这是模块化拆分前最后一份已定位的历史运行时产物；不能用更早的 v0.3
# 源码替代它，否则验证的是两个不同历史时期的算法而不是本次模块化改造。
LEGACY_SOURCE_DLL = ROOT / "core" / "algo_c" / "build" / "ballistics_core_runtime_1785309791514.dll"
VALIDATION_DIR = ROOT / "data" / "ballistics_validation"
ARTIFACT_DIR = VALIDATION_DIR / "artifacts"
REPORT_DIR = VALIDATION_DIR / "modular_equivalence"

DISTANCE_POINTS_M = (
    50, 100, 150, 200, 250, 300, 400, 500, 600, 700,
    800, 900, 1000, 1200, 1400, 1600, 1800, 1900, 1950, 2000,
)
MODEL_BC = {"G1": 0.480, "G7": 0.240}


def _utc_now() -> str:
    """返回可审计 UTC 时间，不依赖 Windows 本地时区。"""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _stamp() -> str:
    """生成只含文件名安全字符的报告时间戳。"""
    return datetime.now(timezone.utc).strftime("modular_equivalence_%Y%m%dT%H%M%S_%fZ")


def _sha256_bytes(value: bytes) -> str:
    """计算完整 SHA-256，作为二进制和协议帧的稳定身份。"""
    return hashlib.sha256(value).hexdigest()


def _file_sha256(path: Path) -> str:
    """流式计算文件哈希，避免把 DLL 大小误当成版本身份。"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_json(value: Any) -> Any:
    """将 ctypes 和非有限浮点安全转换为 JSON，保留报告可读性。"""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _safe_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_json(item) for item in value]
    return str(value)


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    """原子写报告，避免中断时让 latest.json 留下半截内容。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(json.dumps(_safe_json(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    finally:
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass


def _file_info(path: Path) -> dict[str, Any]:
    """输出归档文件的可重现身份信息。"""
    stat = path.stat()
    return {
        "path": str(path),
        "sha256": _file_sha256(path),
        "size_bytes": stat.st_size,
        "mtime_utc": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }


def _archive_binary(source: Path, prefix: str) -> dict[str, Any]:
    """按二进制哈希复制一次历史 DLL，后续运行复用归档而不依赖 build 临时文件。"""
    if not source.is_file():
        raise FileNotFoundError(f"缺少历史弹道 DLL: {source}")
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    source_info = _file_info(source)
    target = ARTIFACT_DIR / f"{prefix}_{source_info['sha256']}.dll"
    if target.exists():
        if _file_sha256(target) != source_info["sha256"]:
            raise RuntimeError(f"归档 DLL 哈希冲突，拒绝覆盖: {target}")
    else:
        shutil.copy2(source, target)
        if _file_sha256(target) != source_info["sha256"]:
            raise RuntimeError(f"归档 DLL 校验失败: {target}")
    return {"source": source_info, "artifact": _file_info(target)}


def archive_legacy_dll() -> dict[str, Any]:
    """固定并归档模块化前历史 DLL，供闭环数据库复用。"""
    return _archive_binary(LEGACY_SOURCE_DLL, "legacy_pre_modular")


def build_modular_dll_artifact() -> dict[str, Any]:
    """独立编译当前模块化源码，绝不覆盖正在被上位机使用的 ballistics_core.dll。"""
    if not BALLISTICS_GCC.is_file():
        raise FileNotFoundError(f"gcc not found: {BALLISTICS_GCC}")
    missing = [str(item) for item in BALLISTICS_CORE_SOURCES if not item.is_file()]
    if missing:
        raise FileNotFoundError(f"模块化 C 源文件缺失: {missing}")
    source_hash = ballistics_core_source_hash()
    if not source_hash:
        raise RuntimeError("无法计算模块化 C 源码哈希")
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    target = ARTIFACT_DIR / f"modular_current_{source_hash}.dll"
    command = [
        str(BALLISTICS_GCC), "-shared", "-std=c99", "-O2", "-Wall", "-Wextra",
        "-DBALLISTICS_DLL_EXPORTS", "-o", str(target),
        *[str(item) for item in BALLISTICS_CORE_SOURCES], "-lm",
    ]
    compiled = False
    compile_stdout = ""
    compile_stderr = ""
    if not target.is_file():
        temporary = target.with_name(f".{target.stem}.{os.getpid()}.tmp.dll")
        command[command.index(str(target))] = str(temporary)
        try:
            process = subprocess.run(command, cwd=str(ROOT), capture_output=True, text=True, timeout=30)
            compile_stdout, compile_stderr = process.stdout, process.stderr
            if process.returncode != 0 or not temporary.is_file():
                raise RuntimeError(f"模块化 C 独立编译失败: {compile_stderr.strip() or compile_stdout.strip()}")
            os.replace(temporary, target)
            compiled = True
        finally:
            try:
                if temporary.exists():
                    temporary.unlink()
            except OSError:
                pass
    return {
        "artifact": _file_info(target),
        "source_sha256": source_hash,
        "source_manifest": ballistics_core_source_manifest(),
        "compile_command": command,
        "compiled_this_run": compiled,
        "compile_stdout": compile_stdout,
        "compile_stderr": compile_stderr,
    }


def _configure_library(path: Path) -> Any:
    """绑定两个稳定 ABI 导出，避免把 DLL 名称或加载路径当作语义。"""
    lib = ctypes.CDLL(str(path.resolve()))
    lib.ballistics_core_version.restype = ctypes.c_char_p
    lib.ballistics_core_solve.argtypes = [ctypes.POINTER(BallisticsInput), ctypes.POINTER(BallisticsOutput)]
    lib.ballistics_core_solve.restype = ctypes.c_int32
    return lib


def _structure_values_and_raw(value: ctypes.Structure) -> tuple[dict[str, Any], dict[str, str], str]:
    """读取每一个 ABI 字段的值和原始字节；浮点严格按位而非容差比较。"""
    values: dict[str, Any] = {}
    raw_fields: dict[str, str] = {}
    address = ctypes.addressof(value)
    for name, field_type in value._fields_:
        field_size = ctypes.sizeof(field_type)
        field_offset = getattr(type(value), name).offset
        field_raw = ctypes.string_at(address + field_offset, field_size)
        raw_fields[name] = field_raw.hex().upper()
        item = getattr(value, name)
        values[name] = float(item) if field_type is ctypes.c_float else int(item)
    raw_all = ctypes.string_at(address, ctypes.sizeof(value))
    return values, raw_fields, _sha256_bytes(raw_all)


def _input_snapshot(value: BallisticsInput) -> dict[str, Any]:
    """记录 C 适配层最终输入，固定协议未承载字段的默认语义。"""
    values, raw_fields, raw_sha256 = _structure_values_and_raw(value)
    return {
        "abi_size": ctypes.sizeof(BallisticsInput),
        "values": values,
        "raw_fields": raw_fields,
        "raw_sha256": raw_sha256,
    }


def solve_dll_snapshot(dll_path: Path | str, wire_input: Mapping[str, Any]) -> dict[str, Any]:
    """以一条量化协议输入运行指定 DLL，并返回所有输出字段的严格快照。"""
    path = Path(dll_path)
    if not path.is_file():
        raise FileNotFoundError(f"弹道 DLL 不存在: {path}")
    lib = _configure_library(path)
    inp = _make_input(dict(wire_input))
    out = BallisticsOutput()
    out.abi_size = ctypes.sizeof(BallisticsOutput)
    return_code = int(lib.ballistics_core_solve(ctypes.byref(inp), ctypes.byref(out)))
    values, raw_fields, raw_sha256 = _structure_values_and_raw(out)
    version_raw = lib.ballistics_core_version()
    return {
        "dll": _file_info(path),
        "version": (version_raw or b"").decode("ascii", errors="replace"),
        "return_code": return_code,
        "success": return_code == 1,
        "input": _input_snapshot(inp),
        "result": values,
        "result_raw_fields": raw_fields,
        "result_raw_sha256": raw_sha256,
    }


def _base_params(model: str) -> dict[str, Any]:
    """所有 52 点共享的线上协议参数；只在用例处改变距离、倾角或风场。"""
    return {
        "model": model,
        "bc": MODEL_BC[model],
        "angle_deg": 0.0,
        "velocity_ms": 500.0,
        "baseline_mm": 80.0,
        "zero_range_m": 100.0,
        "altitude_m": 200.0,
        "temp_c": 25.0,
        "humidity_pct": 50.0,
        "pressure_pa": 100000.0,
        "head_wind_ms": 0.0,
        "cross_wind_ms": 0.0,
        "range_m": 600.0,
        "focal_mm": 50.0,
        "pixel_um": 12.0,
        "det_w": 640,
        "det_h": 480,
        "disp_w": 1024,
        "disp_h": 600,
    }


def build_cases() -> list[dict[str, Any]]:
    """固定构造 52 个互不重复的线上量化输入。

    每个 G1/G7 含 20 个 50--2000 m 距离点、3 个倾角点和 3 个风场点。
    用例定义只使用协议可表达的分辨率，实际唯一性还会在回读 52B 帧后验证。
    """
    cases: list[dict[str, Any]] = []
    for model in ("G1", "G7"):
        for range_m in DISTANCE_POINTS_M:
            params = _base_params(model)
            params["range_m"] = float(range_m)
            cases.append({
                "id": f"{model}-range-{range_m:04d}m",
                "coverage": "range_50_2000m",
                "params": params,
            })
        for angle_deg in (-20.0, 20.0, 35.0):
            params = _base_params(model)
            params["angle_deg"] = angle_deg
            cases.append({
                "id": f"{model}-angle-{angle_deg:+.0f}deg",
                "coverage": "inclination",
                "params": params,
            })
        for name, patch in (
            ("cross-minus-5", {"cross_wind_ms": -5.0}),
            ("cross-plus-5", {"cross_wind_ms": 5.0}),
            ("head-plus-5", {"head_wind_ms": 5.0}),
        ):
            params = _base_params(model)
            params.update(patch)
            cases.append({
                "id": f"{model}-wind-{name}",
                "coverage": "wind",
                "params": params,
            })
    return cases


def _quantise_case(case: Mapping[str, Any]) -> dict[str, Any]:
    """生成、校验并回读 52B 请求帧，作为三个计算侧唯一共用输入。"""
    params = dict(case["params"])
    tx = scope_protocol.build_ballistic_query(params)
    wire_input = scope_protocol.parse_ballistic_query(tx)
    if len(tx) != 52 or wire_input is None or not wire_input.get("model"):
        raise ValueError(f"{case['id']} 未生成有效 52B 弹道请求帧")
    if scope_protocol.build_ballistic_query(wire_input) != tx:
        raise ValueError(f"{case['id']} 的 52B 请求帧无法严格回读")
    return {
        "id": str(case["id"]),
        "coverage": str(case["coverage"]),
        "requested_params": params,
        "tx_hex": scope_protocol.hexstr(tx),
        "tx_sha256": _sha256_bytes(tx),
        "wire_input": wire_input,
    }


def build_quantised_cases() -> list[dict[str, Any]]:
    """构造并验证 52 个唯一线上用例，供离线门禁和实机采集共用。"""
    cases = [_quantise_case(item) for item in build_cases()]
    if len(cases) != 52:
        raise RuntimeError(f"固定用例数错误，期望52，实际{len(cases)}")
    hashes = [item["tx_sha256"] for item in cases]
    if len(set(hashes)) != len(hashes):
        raise RuntimeError("固定用例量化后存在重复 52B 请求帧")
    return cases


def _strict_differences(legacy: Mapping[str, Any], modular: Mapping[str, Any]) -> list[dict[str, Any]]:
    """比较返回码与输出 ABI 的每一字段，浮点以原始字节比较而不是设容差。"""
    differences: list[dict[str, Any]] = []
    if legacy.get("return_code") != modular.get("return_code"):
        differences.append({
            "field": "return_code",
            "legacy": legacy.get("return_code"),
            "modular": modular.get("return_code"),
        })
    legacy_raw = legacy.get("result_raw_fields") if isinstance(legacy.get("result_raw_fields"), Mapping) else {}
    modular_raw = modular.get("result_raw_fields") if isinstance(modular.get("result_raw_fields"), Mapping) else {}
    legacy_values = legacy.get("result") if isinstance(legacy.get("result"), Mapping) else {}
    modular_values = modular.get("result") if isinstance(modular.get("result"), Mapping) else {}
    for field, _field_type in BallisticsOutput._fields_:
        left_raw = legacy_raw.get(field)
        right_raw = modular_raw.get(field)
        if left_raw != right_raw:
            differences.append({
                "field": field,
                "legacy": legacy_values.get(field),
                "modular": modular_values.get(field),
                "legacy_raw_hex": left_raw,
                "modular_raw_hex": right_raw,
            })
    return differences


def run_equivalence(*, write_report: bool = True) -> dict[str, Any]:
    """执行完整 52 点门禁；任何差异都会被完整保存并令 success 为 False。"""
    started_at = _utc_now()
    try:
        cases = build_quantised_cases()
        hashes = [item["tx_sha256"] for item in cases]
        legacy_artifact = archive_legacy_dll()
        modular_artifact = build_modular_dll_artifact()
        legacy_path = Path(legacy_artifact["artifact"]["path"])
        modular_path = Path(modular_artifact["artifact"]["path"])
        rows = []
        for case in cases:
            legacy = solve_dll_snapshot(legacy_path, case["wire_input"])
            modular = solve_dll_snapshot(modular_path, case["wire_input"])
            differences = _strict_differences(legacy, modular)
            rows.append({
                **case,
                "legacy_c": legacy,
                "modular_c": modular,
                "differences": differences,
                "equal": not differences,
            })
        equal = sum(1 for row in rows if row["equal"])
        report: dict[str, Any] = {
            "success": equal == len(rows) == 52,
            "run_id": _stamp(),
            "started_at": started_at,
            "finished_at": _utc_now(),
            "contract": {
                "purpose": "模块化前C与模块化后C严格等价，不涉及外部弹道板实时请求",
                "case_key": "实际52字节请求帧SHA-256",
                "comparison": "返回码和BallisticsOutput所有字段按原始字节严格比较，浮点零容差",
                "matrix": "G1/G7: 20个50-2000m距离点 + 3个倾角点 + 3个风场点，共52点",
            },
            "artifacts": {
                "legacy_pre_modular": legacy_artifact,
                "modular_current": modular_artifact,
            },
            "summary": {
                "total": len(rows),
                "equal": equal,
                "different": len(rows) - equal,
                "unique_quantised_tx": len(set(hashes)),
                "coverage": {
                    "models": ["G1", "G7"],
                    "range_m": list(DISTANCE_POINTS_M),
                    "inclination_deg": [-20.0, 20.0, 35.0],
                    "wind_cases": ["cross-minus-5", "cross-plus-5", "head-plus-5"],
                },
            },
            "cases": rows,
        }
    except Exception as exc:
        report = {
            "success": False,
            "run_id": _stamp(),
            "started_at": started_at,
            "finished_at": _utc_now(),
            "error": str(exc),
        }
    if write_report:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        report_path = REPORT_DIR / f"{report['run_id']}.json"
        _write_json_atomic(report_path, report)
        _write_json_atomic(REPORT_DIR / "latest.json", report)
        report["report_path"] = str(report_path)
        report["latest_path"] = str(REPORT_DIR / "latest.json")
    return report


def main() -> int:
    """命令行入口，便于 CI 与上位机 API 复用同一门禁实现。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-write", action="store_true", help="不写 JSON 报告，仅输出结果")
    args = parser.parse_args()
    result = run_equivalence(write_report=not args.no_write)
    print(json.dumps(_safe_json(result), ensure_ascii=False))
    return 0 if result.get("success") else 1


if __name__ == "__main__":
    raise SystemExit(main())
