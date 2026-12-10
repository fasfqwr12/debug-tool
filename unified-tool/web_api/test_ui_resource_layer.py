# -*- coding: utf-8 -*-
"""
test_ui_resource_layer.py -- ui_resource_layer 的隔离/无损/并发回归测试

全部在临时目录造数据，不碰真实设备工程。
运行: python web_api/test_ui_resource_layer.py
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from web_api.ui_resource_layer import (  # noqa: E402
    ACCESS_EDITABLE, ACCESS_GENERATED, ACCESS_READONLY,
    UiResourceError, load_manifest, read_resource, save_resource,
    list_resources, revision_of, pointer_get,
)

PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (f"  {detail}" if detail and not cond else ""))


def expect_error(name: str, code: str, fn) -> None:
    try:
        fn()
        check(name, False, f"未抛错，期望 {code}")
    except UiResourceError as e:
        check(name, e.code == code, f"实际 {e.code}")


def build_fixture(root: Path) -> Path:
    """造两个设备：A(有清单) / B(无清单，走 legacy)。"""
    dev = root / "devices"

    a = dev / "devA" / "lcd"
    a.mkdir(parents=True)
    (dev / "devA" / "info.json").write_text('{"deviceId":"devA"}', encoding="utf-8")
    # 组件与页面在同一文件的不同字段，用于验证无损保存
    (a / "ui.json").write_text(json.dumps({
        "meta": {"keep": "me"},
        "components": {"c1": {"type": "Icon", "elements": ["S1"]}},
        "pages": [
            {"id": "p1", "menu": {"items": [{"name": "x"}], "unknown": {"deep": 1}}},
            {"id": "p2", "note": "must survive"},
        ],
        "actions": [{"id": "a1"}],
        "unknownTop": {"nested": [1, 2, 3]},
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    # 生成物：只读
    (a / "project.json").write_text('{"elements":[]}', encoding="utf-8")
    (a / "ui_manifest.json").write_text(json.dumps({
        "schemaVersion": 1,
        "resources": {
            "components": {"file": "ui.json", "pointer": "/components", "access": "editable"},
            "pages":      {"file": "ui.json", "pointer": "/pages",      "access": "editable"},
            "geometry":   {"file": "project.json", "pointer": "",       "access": "generated-readonly"},
        },
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    b = dev / "devB" / "lcd"
    b.mkdir(parents=True)
    (dev / "devB" / "info.json").write_text('{"deviceId":"devB"}', encoding="utf-8")
    (b / "components.json").write_text('{"components":{"b1":{}}}', encoding="utf-8")
    return dev


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="uires_"))
    try:
        dev = build_fixture(tmp)

        print("\n== T1 清单与 legacy 加载 ==")
        mf_a = load_manifest(dev, "devA")
        check("devA 走清单", mf_a.source == "manifest" and len(mf_a.resources) == 3)
        mf_b = load_manifest(dev, "devB")
        check("devB 无清单时走 legacy 且全只读",
              mf_b.source == "legacy" and all(s.access == ACCESS_READONLY for s in mf_b.resources.values()))

        print("\n== T2 按 pointer 读取 ==")
        r = read_resource(dev, "devA", "components")
        check("只读到 /components 字段", list(r["data"].keys()) == ["c1"], str(r["data"].keys()))
        check("返回真实相对路径", r["sourcePath"] == "devA/lcd/ui.json", r["sourcePath"])
        check("editable 标记正确", r["editable"] is True)
        rg = read_resource(dev, "devA", "geometry")
        check("生成物不可编辑", rg["editable"] is False and rg["access"] == ACCESS_GENERATED)

        print("\n== T3 越权与逃逸必须拒绝 ==")
        expect_error("未知资源拒绝", "resource_not_declared",
                     lambda: read_resource(dev, "devA", "no_such_key"))
        expect_error("未知设备拒绝", "device_not_found",
                     lambda: read_resource(dev, "devZ", "components"))
        expect_error("非法设备 ID 拒绝", "bad_device",
                     lambda: read_resource(dev, "..", "components"))

        # 造一个带穿越清单的设备
        evil = dev / "devEvil" / "lcd"
        evil.mkdir(parents=True)
        (evil / "ui_manifest.json").write_text(json.dumps({
            "schemaVersion": 1,
            "resources": {"x": {"file": "../../devA/lcd/ui.json", "pointer": "", "access": "editable"}},
        }), encoding="utf-8")
        expect_error("清单 ../ 穿越拒绝", "path_escape",
                     lambda: read_resource(dev, "devEvil", "x"))

        evil2 = dev / "devEvil2" / "lcd"
        evil2.mkdir(parents=True)
        (evil2 / "ui_manifest.json").write_text(json.dumps({
            "schemaVersion": 1,
            "resources": {"x": {"file": str((dev / "devA" / "lcd" / "ui.json").resolve()), "pointer": "", "access": "editable"}},
        }), encoding="utf-8")
        expect_error("清单绝对路径拒绝", "manifest_bad_file",
                     lambda: read_resource(dev, "devEvil2", "x"))

        evil3 = dev / "devEvil3" / "lcd"
        evil3.mkdir(parents=True)
        (evil3 / "ui_manifest.json").write_text(json.dumps({
            "schemaVersion": 1, "resources": {"x": {"file": "ui.json", "pointer": "", "access": "god"}},
        }), encoding="utf-8")
        expect_error("非法 access 拒绝", "manifest_bad_access",
                     lambda: read_resource(dev, "devEvil3", "x"))

        evil4 = dev / "devEvil4" / "lcd"
        evil4.mkdir(parents=True)
        (evil4 / "ui_manifest.json").write_text(json.dumps({
            "schemaVersion": 99, "resources": {},
        }), encoding="utf-8")
        expect_error("未知清单版本拒绝", "manifest_version_unsupported",
                     lambda: read_resource(dev, "devEvil4", "x"))

        print("\n== T4 写生成物必须拒绝 ==")
        expect_error("generated-readonly 拒写", "not_editable",
                     lambda: save_resource(dev, "devA", "geometry", {"x": 1}, None))

        print("\n== T5 版本冲突 ==")
        ui = dev / "devA" / "lcd" / "ui.json"
        rev = revision_of(ui)
        # 外部先改一次
        doc = json.loads(ui.read_text(encoding="utf-8"))
        doc["meta"]["keep"] = "changed-by-other"
        ui.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        expect_error("陈旧 revision 拒绝", "revision_conflict",
                     lambda: save_resource(dev, "devA", "components", {"c9": {}}, rev))

        print("\n== T6 无损保存 ==")
        rev = revision_of(ui)
        before = json.loads(ui.read_text(encoding="utf-8"))
        res = save_resource(dev, "devA", "components", {"c2": {"type": "Line"}}, rev)
        check("保存返回新 revision", res["success"] and res["revision"] == revision_of(ui))
        after = json.loads(ui.read_text(encoding="utf-8"))
        check("目标字段已替换", after["components"] == {"c2": {"type": "Line"}}, str(after["components"]))
        check("兄弟资源 pages 保留", after["pages"] == before["pages"])
        check("actions 保留", after["actions"] == before["actions"])
        check("未知顶层字段保留", after["unknownTop"] == before["unknownTop"])
        check("meta 保留外部改动", after["meta"]["keep"] == "changed-by-other", after["meta"])
        check("嵌套未知字段保留", after["pages"][0]["menu"]["unknown"] == {"deep": 1})

        print("\n== T7 两设备互不串写 ==")
        bfile = dev / "devB" / "lcd" / "components.json"
        bhash = bfile.read_bytes()
        rev = revision_of(ui)
        save_resource(dev, "devA", "pages", [{"id": "pX"}], rev)
        check("devB 文件未被改动", bfile.read_bytes() == bhash)

        print("\n== T8 列表不返回业务数据 ==")
        lst = list_resources(dev, "devA")
        check("列表含 3 个资源", len(lst["resources"]) == 3)
        check("列表不含 data 字段", all("data" not in x for x in lst["resources"]))

        print("\n== T9 原子写入不残留临时文件 ==")
        left = [p.name for p in (dev / "devA" / "lcd").iterdir() if p.name.startswith(".ui_save_")]
        check("无临时文件残留", left == [], str(left))

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{'='*60}\n通过 {len(PASS)} / 失败 {len(FAIL)}")
    if FAIL:
        print("失败项:")
        for f in FAIL:
            print("  -", f)
        return 1
    print("[OK] 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
