#!/usr/bin/env python3
"""生成外部弹道板缓存的只读算法裁决报告。

该命令只读取既有闭环 SQLite，并复用 ``core.ballistics_adjudication`` 这一
唯一裁决实现；不会访问 BLE/W515/N32/外部板，也不会刷新 RK4 参考缓存。
原始 TX/RX 与设备字段保持不改写，报告仅追加 65536 回绕恢复、统一瞄准
坐标、独立参考误差与赢家。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import ballistics_adjudication

REPORT_DIR = ROOT / "data" / "ballistics_closure" / "adjudication_reports"


def _utc_now() -> str:
    """返回报告生成时间，明确使用 UTC。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def audit() -> dict[str, Any]:
    """从唯一裁决内核读取摘要与全部案例，不触发设备或模型计算。"""
    summary_result = ballistics_adjudication.summary()
    listed = ballistics_adjudication.list_cases(limit=2000, offset=0)
    for result in (summary_result, listed):
        if not result.get("success"):
            return {
                "success": False, "cache_only": True, "device_io_performed": False,
                "error": result.get("error") or "裁决缓存读取失败",
            }
        if result.get("cache_only") is not True or result.get("device_io_performed") is not False:
            return {
                "success": False, "cache_only": True, "device_io_performed": False,
                "error": "只读安全契约缺失，拒绝生成报告",
            }
    return {
        "success": True,
        "cache_only": True,
        "device_io_performed": False,
        "created_at": _utc_now(),
        "database_path": summary_result.get("database_path"),
        "reference_method": summary_result.get("reference_method"),
        "contracts": summary_result.get("contracts") or {},
        "summary": summary_result.get("summary") or {},
        "rows": listed.get("rows") or [],
    }


def _csv_row(row: dict[str, Any]) -> dict[str, Any]:
    """把嵌套裁决记录展开为便于 Excel 分析的一一对应行。"""
    protocol = row.get("protocol") or {}
    aim = row.get("aim_correction_mm") or {}
    errors = row.get("errors_vs_rk4") or {}
    device = aim.get("external_board") or {}
    local = aim.get("local_c") or {}
    reference = aim.get("rk4_reference") or {}
    device_error = errors.get("external_board") or {}
    local_error = errors.get("local_c") or {}
    return {
        "case_id": row.get("case_id"), "tx_sha256": row.get("tx_sha256"),
        "cache_record_id": row.get("cache_record_id"), "model": row.get("model"),
        "range_m": row.get("range_m"), "angle_deg": row.get("angle_deg"),
        "head_wind_ms": row.get("head_wind_ms"), "cross_wind_ms": row.get("cross_wind_ms"),
        "device_v_raw_mm": protocol.get("device_v_raw_mm"),
        "device_y_raw_px": protocol.get("device_y_raw_px"),
        "device_v_wrap_count": protocol.get("v_wrap_count"),
        "device_v_unwrapped_mm": protocol.get("device_v_unwrapped_mm"),
        "device_aim_h_mm": device.get("h"), "device_aim_v_mm": device.get("v"),
        "local_c_h_mm": local.get("h"), "local_c_v_mm": local.get("v"),
        "rk4_h_mm": reference.get("h"), "rk4_v_mm": reference.get("v"),
        "local_c_error_mm": local_error.get("vector_mm"),
        "external_board_error_mm": device_error.get("vector_mm"),
        "winner": row.get("winner"), "winner_reason": row.get("winner_reason"),
        "local_c_source_hash": row.get("local_c_source_hash"),
        "local_c_version": row.get("local_c_version"),
        "reference_method": row.get("reference_method"),
        "truth_level": row.get("truth_level"),
    }


def write_report(report: dict[str, Any], output_dir: Path = REPORT_DIR) -> tuple[Path, Path]:
    """写入带时间戳的 JSON/CSV，并让 latest 指向同一份裁决内容。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("ballistics_adjudication_%Y%m%d_%H%M%S")
    json_path = output_dir / f"{stamp}.json"
    csv_path = output_dir / f"{stamp}.csv"
    json_text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    json_path.write_text(json_text, encoding="utf-8")
    (output_dir / "latest.json").write_text(json_text, encoding="utf-8")
    flattened = [_csv_row(row) for row in report.get("rows", [])]
    fields = list(flattened[0]) if flattened else []
    for target in (csv_path, output_dir / "latest.csv"):
        with target.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            if fields:
                writer.writeheader()
                writer.writerows(flattened)
    return json_path, csv_path


def main() -> int:
    """命令行入口；默认生成报告，``--no-write`` 仅打印摘要。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-write", action="store_true", help="只读计算并打印摘要，不生成文件")
    args = parser.parse_args()
    report = audit()
    if not report.get("success"):
        print(json.dumps(report, ensure_ascii=False))
        return 1
    json_path = csv_path = None
    if not args.no_write:
        json_path, csv_path = write_report(report)
    print(json.dumps({
        "success": True, "cache_only": True, "device_io_performed": False,
        "summary": report["summary"],
        "json_path": None if json_path is None else str(json_path),
        "csv_path": None if csv_path is None else str(csv_path),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
