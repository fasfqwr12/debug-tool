# -*- coding: utf-8 -*-
"""
gen_ui_manifests.py -- 为已有设备生成 ui_manifest.json（不改动任何现有业务文件）

原则:
  - 只新增 lcd/ui_manifest.json，绝不改写 project.json / components*.json / presets.json。
  - 已存在清单时默认跳过（--force 才覆盖）。
  - 组件文件存在 components_v3.json 就优先用它（这是当前真实在用的那份），
    并在 note 里写明"后端 CONFIG_TYPES 仍指向 components.json"这个已知落差。
  - 生成物(段码工程/组件)一律 generated-readonly；页面类按人工维护处理。
  - 拿不准的一律只读，等人工确认后再改 access。

用法:
  python gen_ui_manifests.py --dry-run     # 只看会写什么
  python gen_ui_manifests.py               # 真正生成
  python gen_ui_manifests.py --force       # 覆盖已有清单
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
DEVICES = ROOT / "data" / "devices"

# 每台设备要纳管的逻辑资源：(key, 候选文件列表, pointer, access, note)
# 候选按优先级排列，取第一个存在的。
PLAN = {
    "j51kx_1500j": [
        ("geometry",   ["project.json"], "", "generated-readonly",
         "段码像素工程，由 build_elements.py 生成"),
        ("components", ["components_v3.json", "components.json"], "/components",
         "generated-readonly", "组件定义由 K3 侧 build_elements.py 生成"),
        ("pages",      ["ui_pages.json"], "/pages", "readonly", "界面页面，人工维护"),
        ("actions",    ["ui_actions.json"], "/actions", "readonly", "界面动作，人工维护"),
        ("events",     ["ui_events.json"], "/events", "readonly", "界面事件，人工维护"),
        ("presets",    ["presets.json"], "/presets", "readonly", "预设，人工维护"),
    ],
    "oled1312": [
        ("geometry",   ["project.json"], "", "generated-readonly", "段码像素工程"),
        ("components", ["components_v3.json", "components.json"], "/components",
         "readonly", "待确认组件真源后再决定是否可编辑"),
        ("presets",    ["presets.json"], "", "readonly",
         "OLED1312 的 pages 在 presets.json 内；另存在独立 ui_pages.json，真源待人工确认"),
        ("pages",      ["ui_pages.json"], "/pages", "readonly",
         "独立页面文件，与 presets.json 内的 pages 并存，真源待确认"),
        ("actions",    ["ui_actions.json"], "/actions", "readonly", "界面动作"),
        ("events",     ["ui_events.json"], "/events", "readonly", "界面事件"),
    ],
}


def build(dev: str, entries: list) -> dict:
    lcd = DEVICES / dev / "lcd"
    resources = {}
    skipped = []
    for key, candidates, pointer, access, note in entries:
        chosen = next((c for c in candidates if (lcd / c).is_file()), None)
        if chosen is None:
            skipped.append((key, candidates))
            continue
        node = {"file": chosen, "pointer": pointer, "access": access}
        if note:
            node["note"] = note
        if key == "components" and chosen == "components_v3.json":
            node["note"] = (note + "；后端 CONFIG_TYPES 仍写死 lcd/components.json，"
                                   "新资源层按本清单读 v3").strip("；")
        resources[key] = node
    return {
        "schemaVersion": 1,
        "deviceId": dev,
        "description": "LCD UI 资源清单：声明逻辑资源 -> 文件 + JSON Pointer + 维护权。"
                       "由 gen_ui_manifests.py 生成，可手工调整 access。",
        "resources": resources,
    }, skipped


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    rc = 0
    for dev, entries in PLAN.items():
        lcd = DEVICES / dev / "lcd"
        if not lcd.is_dir():
            print(f"[skip] {dev}: 无 lcd 目录")
            continue
        target = lcd / "ui_manifest.json"
        if target.exists() and not args.force:
            print(f"[skip] {dev}: 清单已存在（--force 可覆盖）")
            continue

        mf, skipped = build(dev, entries)
        print(f"\n=== {dev} ===")
        for k, v in mf["resources"].items():
            print(f"  {k:12} -> {v['file']:24} ptr={v['pointer'] or '(whole)':10} {v['access']}")
        for k, cands in skipped:
            print(f"  [缺] {k}: 候选都不存在 {cands}")

        if args.dry_run:
            print("  (dry-run，未写入)")
            continue
        target.write_text(json.dumps(mf, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"  已写 {target.relative_to(ROOT)}  {target.stat().st_size} bytes")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
