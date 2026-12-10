"""
cli_i2_drive.py — 命令行驱动 unified-tool 的 i2 测距，协同上位机 UI 联调

用途
----
- 我（Cascade）从命令行驱动固件测距 / 联调 / 自动化扫窗口
- 后端会通过 ws_broadcast('weiying_i2_measure') 把每次结果推送给 UI 浮窗
- 用户开着桌面端浮窗就能实时看到我跑的每一次结果（distance/peak/baseline/wave...）

依赖
----
- unified-tool 后端在 http://127.0.0.1:8766 (默认)
- 已在 UI 里完成「串口连接 + 滑台测距源选择 = 微影i2完整波形」一次（本工具不重复做）
- 仅依赖 stdlib（urllib + json）

常用命令
--------
  # 单次测距 (打印关键字段)
  python -m tools.cli_i2_drive once

  # 连续测距 N 次, 间隔 ms
  python -m tools.cli_i2_drive loop --count 50 --interval 200

  # 拉一次结果并保存波形为 csv
  python -m tools.cli_i2_drive once --save-wave wave.csv

  # 检查后端是否在线 / 接口可用
  python -m tools.cli_i2_drive ping

  # 当前滑台位置
  python -m tools.cli_i2_drive pos

  # 移动滑台到 5000mm
  python -m tools.cli_i2_drive move --target 5000

  # 自动化扫窗口: 多个目标位置, 每个位置 N 次测距, 输出 CSV
  python -m tools.cli_i2_drive sweep --positions 1000,3000,5000,10000 --per 10 --out sweep.csv
"""

from __future__ import annotations

import argparse
import base64
import csv
import json
import struct
import sys
import time
import urllib.request
import urllib.error
from typing import Any, Dict, List, Optional


DEFAULT_BASE = "http://127.0.0.1:8766"
RPC_PATH = "/api/call"


# ---------------------------------------------------------------------------
# RPC layer
# ---------------------------------------------------------------------------


def rpc(method: str, *params: Any, base: str = DEFAULT_BASE, timeout: float = 8.0) -> Dict[str, Any]:
    payload = json.dumps({"method": method, "params": list(params)}).encode("utf-8")
    req = urllib.request.Request(
        base.rstrip("/") + RPC_PATH,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.URLError as exc:
        raise SystemExit(f"[rpc] 后端不可达: {base} ({exc})")
    try:
        return json.loads(body)
    except Exception as exc:
        raise SystemExit(f"[rpc] 返回非 JSON: {body[:200]}... ({exc})")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def fmt_metrics(result: Dict[str, Any]) -> str:
    if not result:
        return "(空结果)"
    if not result.get("success"):
        return f"FAIL  err={result.get('error')!r}  time={result.get('time_ms')}ms"
    parts = [
        f"dist={float(result.get('distance_mm') or result.get('distance') or 0):.1f}mm",
        f"uncal={float(result.get('uncal_dist_mm') or 0):.1f}mm",
        f"width={result.get('pulse_width')}",
        f"stage={result.get('stage')}",
        f"front_x10={result.get('front_x10')}",
        f"peak_idx={result.get('peak_index')}",
        f"amp={result.get('amplitude')}",
        f"baseline={result.get('baseline')}",
        f"q={(result.get('quality_x1000') or 0) / 1000:.2f}",
        f"npts={result.get('wave_count')}",
        f"t={result.get('time_ms')}ms",
    ]
    return "OK    " + "  ".join(parts)


def decode_wave(result: Dict[str, Any]) -> List[int]:
    b64 = result.get("wave_b64") or ""
    if not b64:
        return []
    raw = base64.b64decode(b64)
    n = len(raw) // 2
    return list(struct.unpack(f">{n}H", raw[: n * 2]))


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_ping(args: argparse.Namespace) -> int:
    base = args.base
    try:
        r = rpc("get_devices_list", base=base, timeout=3.0)
    except SystemExit as exc:
        print(exc)
        return 2
    summary = (
        f"keys={list(r.keys())}" if isinstance(r, dict)
        else f"len={len(r)}" if isinstance(r, list)
        else f"type={type(r).__name__}"
    )
    print(f"[ping] {base} 可达, RPC 返回 {summary}")
    return 0


def cmd_pos(args: argparse.Namespace) -> int:
    r = rpc("slipway_get_position", base=args.base)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0


def cmd_move(args: argparse.Namespace) -> int:
    r = rpc("slipway_move_to", int(args.target), None, None, base=args.base)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0


def cmd_once(args: argparse.Namespace) -> int:
    resp = rpc("slipway_measure_once", None, base=args.base)
    if not resp.get("success"):
        print(f"[once] RPC 失败: {resp}")
        return 2
    result = resp.get("result") or {}
    print(fmt_metrics(result))
    if args.save_wave and result.get("wave_b64"):
        wave = decode_wave(result)
        with open(args.save_wave, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["index", "adc"])
            for i, v in enumerate(wave):
                w.writerow([i, v])
        print(f"[once] 波形已保存到 {args.save_wave} ({len(wave)} 点)")
    if args.dump:
        clean = {k: v for k, v in result.items() if k not in {"wave_b64", "raw_hex"}}
        print(json.dumps(clean, ensure_ascii=False, indent=2))
    return 0 if result.get("success") else 1


def cmd_loop(args: argparse.Namespace) -> int:
    n = int(args.count)
    interval = max(0.0, int(args.interval) / 1000.0)
    ok = fail = 0
    t_start = time.time()
    for i in range(1, n + 1):
        try:
            resp = rpc("slipway_measure_once", None, base=args.base, timeout=8.0)
        except SystemExit as exc:
            print(exc)
            return 2
        result = (resp or {}).get("result") or {}
        ok += 1 if result.get("success") else 0
        fail += 0 if result.get("success") else 1
        elapsed = time.time() - t_start
        hz = (ok + fail) / max(0.001, elapsed)
        print(f"[{i:3d}/{n}] {fmt_metrics(result)}  | hz={hz:.2f} ok={ok} fail={fail}")
        if i < n and interval > 0:
            time.sleep(interval)
    return 0


def cmd_sweep(args: argparse.Namespace) -> int:
    positions = [int(s.strip()) for s in str(args.positions).split(",") if s.strip()]
    per = max(1, int(args.per))
    out_path = args.out
    interval = max(0.0, int(args.interval) / 1000.0)
    rows: List[Dict[str, Any]] = []
    for pos in positions:
        print(f"[sweep] move -> {pos} mm")
        rpc("slipway_move_to", int(pos), None, None, base=args.base)
        # 简单等待移动稳定; 用户可在 UI 看到滑台真实状态, 这里给个保守 1.5s
        time.sleep(max(0.5, float(args.settle)))
        for k in range(1, per + 1):
            resp = rpc("slipway_measure_once", None, base=args.base)
            r = (resp or {}).get("result") or {}
            row = {
                "position_mm": pos,
                "n": k,
                "success": r.get("success"),
                "distance_mm": r.get("distance_mm") or r.get("distance"),
                "uncal_dist_mm": r.get("uncal_dist_mm"),
                "pulse_width": r.get("pulse_width"),
                "stage": r.get("stage"),
                "front_x10": r.get("front_x10"),
                "peak_index": r.get("peak_index"),
                "amplitude": r.get("amplitude"),
                "baseline": r.get("baseline"),
                "quality_x1000": r.get("quality_x1000"),
                "time_ms": r.get("time_ms"),
                "error": r.get("error"),
            }
            rows.append(row)
            print(f"  {pos:>6} mm  [{k:>3}/{per}]  {fmt_metrics(r)}")
            if interval > 0:
                time.sleep(interval)
    if out_path:
        with open(out_path, "w", newline="", encoding="utf-8") as f:
            cols = list(rows[0].keys()) if rows else []
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow(r)
        print(f"[sweep] 写入 {out_path} ({len(rows)} 行)")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cli_i2_drive", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base", default=DEFAULT_BASE, help="后端地址 (默认 %(default)s)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("ping", help="探测后端可达")
    sp.set_defaults(func=cmd_ping)

    sp = sub.add_parser("pos", help="读取滑台位置")
    sp.set_defaults(func=cmd_pos)

    sp = sub.add_parser("move", help="移动滑台")
    sp.add_argument("--target", required=True, type=int)
    sp.set_defaults(func=cmd_move)

    sp = sub.add_parser("once", help="单次测距")
    sp.add_argument("--save-wave", default=None, help="把波形写到 csv")
    sp.add_argument("--dump", action="store_true", help="打印结果 JSON (不含 wave_b64/raw_hex)")
    sp.set_defaults(func=cmd_once)

    sp = sub.add_parser("loop", help="连续测距")
    sp.add_argument("--count", type=int, default=20)
    sp.add_argument("--interval", type=int, default=200, help="ms")
    sp.set_defaults(func=cmd_loop)

    sp = sub.add_parser("sweep", help="多位置自动扫描")
    sp.add_argument("--positions", required=True, help="逗号分隔, 例如 1000,3000,5000")
    sp.add_argument("--per", type=int, default=10)
    sp.add_argument("--interval", type=int, default=150, help="每点之间 ms")
    sp.add_argument("--settle", type=float, default=1.5, help="移动到位后稳定秒")
    sp.add_argument("--out", default=None, help="结果 csv 路径")
    sp.set_defaults(func=cmd_sweep)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
