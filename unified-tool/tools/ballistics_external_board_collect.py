#!/usr/bin/env python3
"""通过现有上位机共用链路自动采集外部弹道板 52 点回归数据。

固定数据路径：unified-tool 8766 API -> BLE -> W515 -> N32 -> 外部弹道板。
脚本不会连接独立串口，不会升级或重启设备，也不会在单次失败后自动重发。
每条事务结束立即写入原始缓存、三方闭环 SQLite、JSON 进度和 CSV 回归表；
再次运行时按实际 52B 请求帧 SHA-256 断点续跑。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import ballistics_closure_db as closure_db
from core import ballistics_device_cache as device_cache
from tools.ballistics_modular_equivalence import build_quantised_cases


DEFAULT_API_BASE = "http://127.0.0.1:8766"
REPORT_DIR = ROOT / "data" / "ballistics_device_cache" / "collection_runs"
CSV_FIELDS = (
    "case_id", "coverage", "model", "range_m", "angle_deg",
    "head_wind_ms", "cross_wind_ms", "tx_sha256", "status",
    "chain_samples", "required_chain_samples", "record_id", "stage", "error",
    "device_h_mm", "device_v_mm", "device_x_px", "device_y_px",
    "legacy_h_mm", "legacy_v_mm", "legacy_x_px", "legacy_y_px",
    "modular_h_mm", "modular_v_mm", "modular_x_px", "modular_y_px",
    "delta_device_modular_h_mm", "delta_device_modular_v_mm",
    "delta_device_modular_x_px", "delta_device_modular_y_px",
    "direction_contract",
)


def _utc_now() -> str:
    """返回可审计 UTC 时间。"""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _run_id() -> str:
    """生成文件名安全的采集批次号。"""
    return datetime.now(timezone.utc).strftime("external_board_%Y%m%dT%H%M%S_%fZ")


def _safe_json(value: Any) -> Any:
    """递归转换为 JSON 可写值。"""
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _safe_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_safe_json(item) for item in value]
    return str(value)


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    """原子写进度，进程中断后保留上一条完整记录。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(
            json.dumps(_safe_json(payload), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, path)
    finally:
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass


def _write_csv_atomic(path: Path, rows: list[dict[str, Any]]) -> None:
    """写上位机和 Excel 都可直接查看的 UTF-8 BOM 回归表。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass


class ApiClient:
    """只调用 unified-tool 正式 /api/call 路由。"""

    def __init__(self, base_url: str, timeout: float) -> None:
        self.url = base_url.rstrip("/") + "/api/call"
        self.timeout = timeout

    def call(self, method: str, params: list[Any] | None = None, timeout: float | None = None) -> dict[str, Any]:
        body = json.dumps({"method": method, "params": params or []}).encode("utf-8")
        request = urllib.request.Request(
            self.url,
            data=body,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                value = json.loads(response.read().decode("utf-8", "replace"))
            return value if isinstance(value, dict) else {"success": False, "error": "API返回值不是对象"}
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")
            return {"success": False, "error": f"HTTP {exc.code}: {text[:500]}"}
        except Exception as exc:
            return {"success": False, "error": f"API调用失败: {exc}"}


def _preflight(client: ApiClient) -> dict[str, Any]:
    """确认共用 BLE 链路和代理空闲；不自动连接或重启。"""
    status = client.call("debug_get_status", [], timeout=8.0)
    if not status.get("connected"):
        return {"success": False, "error": "unified-tool 未连接设备", "status": status}
    name = str(status.get("name") or "")
    if status.get("type") != "ble" or "@ 115200" not in name:
        return {"success": False, "error": f"需要 BLE 115200 共用链路，当前为 {name or status.get('type')}", "status": status}
    if status.get("upgrade_exclusive_depth") or status.get("upgrade_proxy_active_local"):
        return {"success": False, "error": "升级/代理通道正在占用，未启动自动采集", "status": status}
    return {"success": True, "status": status}


def _field(result: Any, name: str) -> Any:
    """安全读取一侧结果字段。"""
    return result.get(name) if isinstance(result, Mapping) else None


def _table_row(case: Mapping[str, Any], status: str, *, record_id: str | None = None,
               stage: str | None = None, error: str | None = None,
               chain_samples: int = 0, closure: Any = None) -> dict[str, Any]:
    """把闭环案例压缩成一行可读回归表。"""
    wire = case.get("wire_input") if isinstance(case.get("wire_input"), Mapping) else {}
    bundle = closure if isinstance(closure, Mapping) else {}
    external = bundle.get("external_board") if isinstance(bundle.get("external_board"), Mapping) else {}
    samples = external.get("samples") if isinstance(external.get("samples"), list) else []
    device_result = samples[0].get("result") if samples and isinstance(samples[0], Mapping) else None
    legacy_rows = bundle.get("legacy_c") if isinstance(bundle.get("legacy_c"), list) else []
    modular_rows = bundle.get("local_c") if isinstance(bundle.get("local_c"), list) else []
    legacy_snapshot = legacy_rows[0].get("snapshot") if legacy_rows and isinstance(legacy_rows[0], Mapping) else {}
    modular_snapshot = modular_rows[0].get("snapshot") if modular_rows and isinstance(modular_rows[0], Mapping) else {}
    legacy_result = legacy_snapshot.get("result") if isinstance(legacy_snapshot, Mapping) else None
    modular_result = modular_snapshot.get("result") if isinstance(modular_snapshot, Mapping) else None
    comparison = bundle.get("comparison") if isinstance(bundle.get("comparison"), Mapping) else {}
    delta = comparison.get("external_minus_modular_c") if isinstance(comparison.get("external_minus_modular_c"), Mapping) else {}
    return {
        "case_id": case.get("id"), "coverage": case.get("coverage"),
        "model": wire.get("model"), "range_m": wire.get("range_m"),
        "angle_deg": wire.get("angle_deg"), "head_wind_ms": wire.get("head_wind_ms"),
        "cross_wind_ms": wire.get("cross_wind_ms"), "tx_sha256": case.get("tx_sha256"),
        "status": status, "chain_samples": chain_samples,
        "required_chain_samples": device_cache.REQUIRED_CHAIN_SAMPLES,
        "record_id": record_id, "stage": stage, "error": error,
        "device_h_mm": _field(device_result, "h_offset_mm"), "device_v_mm": _field(device_result, "v_offset_mm"),
        "device_x_px": _field(device_result, "x_offset_px"), "device_y_px": _field(device_result, "y_offset_px"),
        "legacy_h_mm": _field(legacy_result, "h_offset_mm"), "legacy_v_mm": _field(legacy_result, "v_offset_mm"),
        "legacy_x_px": _field(legacy_result, "x_offset_px"), "legacy_y_px": _field(legacy_result, "y_offset_px"),
        "modular_h_mm": _field(modular_result, "h_offset_mm"), "modular_v_mm": _field(modular_result, "v_offset_mm"),
        "modular_x_px": _field(modular_result, "x_offset_px"), "modular_y_px": _field(modular_result, "y_offset_px"),
        "delta_device_modular_h_mm": delta.get("h_offset_mm"),
        "delta_device_modular_v_mm": delta.get("v_offset_mm"),
        "delta_device_modular_x_px": delta.get("x_offset_px"),
        "delta_device_modular_y_px": delta.get("y_offset_px"),
        "direction_contract": "unverified",
    }


def _save_progress(report: dict[str, Any], json_path: Path, csv_path: Path) -> None:
    """每完成一条即保存本批次和 latest，支持异常中断后续跑。"""
    report["updated_at"] = _utc_now()
    _write_json_atomic(json_path, report)
    _write_json_atomic(REPORT_DIR / "latest.json", report)
    rows = report.get("rows") if isinstance(report.get("rows"), list) else []
    _write_csv_atomic(csv_path, rows)
    _write_csv_atomic(REPORT_DIR / "latest.csv", rows)


def collect(*, api_base: str = DEFAULT_API_BASE, samples_per_case: int = 1,
            limit: int | None = None, dry_run: bool = False, delay_s: float = 0.15,
            stop_after_failures: int = 3, timeout_s: float = 12.0) -> dict[str, Any]:
    """自动遍历缺失用例；缓存命中跳过，失败不在本轮重发。"""
    cases = build_quantised_cases()
    run_id = _run_id()
    json_path = REPORT_DIR / f"{run_id}.json"
    csv_path = REPORT_DIR / f"{run_id}.csv"
    report: dict[str, Any] = {
        "success": False, "run_id": run_id, "started_at": _utc_now(),
        "api_base": api_base, "dry_run": dry_run, "samples_per_case": samples_per_case,
        "limit": limit, "stop_after_failures": stop_after_failures,
        "contract": {
            "route": "unified-tool 8766 -> BLE 115200 -> W515 -> N32 -> external board",
            "case_key": "实际52字节请求帧SHA-256",
            "resume": "正式W515-N32链路样本达到目标数即跳过",
            "retry": "单次失败不自动重发；连续失败达到阈值停止",
            "direction_contract": "unverified",
        },
        "summary": {"total_cases": len(cases), "sampled": 0, "cached": 0, "failed": 0, "planned": 0, "remaining": 0},
        "rows": [],
    }
    client = ApiClient(api_base, timeout_s)
    if not dry_run:
        preflight = _preflight(client)
        report["preflight"] = preflight
        if not preflight.get("success"):
            report["error"] = preflight.get("error")
            report["finished_at"] = _utc_now()
            _save_progress(report, json_path, csv_path)
            return report

    request_count = 0
    consecutive_failures = 0
    stopped_reason = None
    for case in cases:
        resolved = device_cache.resolve_external_board(tx_hex=case["tx_hex"])
        chain_count = int(resolved.get("w515_n32_chain_sample_count") or 0)
        if chain_count >= samples_per_case:
            latest = resolved.get("latest_w515_n32_chain_sample")
            record_id = latest.get("record_id") if isinstance(latest, Mapping) else None
            ingested = closure_db.ingest_device_cache_record(record_id) if record_id else {"success": False}
            bundle = ingested.get("closure") if ingested.get("success") else None
            report["rows"].append(_table_row(case, "cached", record_id=record_id, chain_samples=chain_count, closure=bundle))
            report["summary"]["cached"] += 1
            continue
        if dry_run:
            report["rows"].append(_table_row(case, "planned", chain_samples=chain_count))
            report["summary"]["planned"] += 1
            continue
        if limit is not None and request_count >= limit:
            report["rows"].append(_table_row(case, "pending_limit", chain_samples=chain_count))
            report["summary"]["remaining"] += 1
            continue
        if stopped_reason:
            report["rows"].append(_table_row(case, "pending_stopped", error=stopped_reason, chain_samples=chain_count))
            report["summary"]["remaining"] += 1
            continue

        request_count += 1
        print(f"[{request_count:02d}] {case['id']} -> 外部板单次请求", flush=True)
        response = client.call("scope_ballistic_solve", [case["requested_params"], 2.0], timeout=timeout_s)
        cache_info = response.get("cache") if isinstance(response.get("cache"), Mapping) else {}
        record_id = cache_info.get("record_id")
        if not record_id:
            cached = device_cache.record_transaction(
                case["requested_params"], case["tx_hex"], response,
                source=device_cache.SOURCE_W515_N32,
            )
            record_id = cached.get("record_id")
        ingested = closure_db.ingest_device_cache_record(str(record_id)) if response.get("success") and record_id else {"success": False}
        bundle = ingested.get("closure") if ingested.get("success") else None
        resolved_after = device_cache.resolve_external_board(tx_hex=case["tx_hex"])
        chain_after = int(resolved_after.get("w515_n32_chain_sample_count") or 0)
        if response.get("success"):
            status = "sampled"
            report["summary"]["sampled"] += 1
            consecutive_failures = 0
            print(f"     OK record={record_id} chain_samples={chain_after}", flush=True)
        else:
            status = "failed"
            report["summary"]["failed"] += 1
            consecutive_failures += 1
            print(f"     FAIL stage={response.get('stage')} error={response.get('error')}", flush=True)
        report["rows"].append(_table_row(
            case, status, record_id=str(record_id or ""), stage=response.get("stage"),
            error=response.get("error"), chain_samples=chain_after, closure=bundle,
        ))
        _save_progress(report, json_path, csv_path)
        if consecutive_failures >= stop_after_failures:
            stopped_reason = f"连续{consecutive_failures}个设备请求失败，已停止发送"
            report["stopped_reason"] = stopped_reason
        if delay_s > 0:
            time.sleep(delay_s)

    report["request_count"] = request_count
    report["finished_at"] = _utc_now()
    report["success"] = report["summary"]["failed"] == 0 and report["summary"]["remaining"] == 0
    report["json_path"] = str(json_path)
    report["csv_path"] = str(csv_path)
    report["closure_summary"] = closure_db.summary()
    _save_progress(report, json_path, csv_path)
    return report


def main() -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-base", default=DEFAULT_API_BASE)
    parser.add_argument("--samples-per-case", type=int, default=1, help="每个52B用例需要的正式链路样本数")
    parser.add_argument("--limit", type=int, default=None, help="本次最多发送多少条；用于小批验证")
    parser.add_argument("--dry-run", action="store_true", help="只列出缓存命中和待采集项，不访问设备")
    parser.add_argument("--delay-ms", type=int, default=150, help="相邻事务之间的空闲间隔")
    parser.add_argument("--stop-after-failures", type=int, default=3, help="连续失败多少条后停止")
    parser.add_argument("--timeout-s", type=float, default=12.0)
    args = parser.parse_args()
    if args.samples_per_case < 1 or args.samples_per_case > 20:
        parser.error("--samples-per-case 必须为 1..20")
    if args.limit is not None and args.limit < 0:
        parser.error("--limit 不能为负数")
    result = collect(
        api_base=args.api_base, samples_per_case=args.samples_per_case, limit=args.limit,
        dry_run=args.dry_run, delay_s=max(0, args.delay_ms) / 1000.0,
        stop_after_failures=max(1, args.stop_after_failures), timeout_s=max(5.0, args.timeout_s),
    )
    print(json.dumps({
        "success": result.get("success"), "summary": result.get("summary"),
        "request_count": result.get("request_count", 0), "stopped_reason": result.get("stopped_reason"),
        "json_path": result.get("json_path"), "csv_path": result.get("csv_path"),
        "error": result.get("error"),
    }, ensure_ascii=False))
    return 0 if result.get("success") else 1


if __name__ == "__main__":
    raise SystemExit(main())
