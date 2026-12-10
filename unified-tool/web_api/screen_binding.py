# -*- coding: utf-8 -*-
"""
screen_binding.py -- 项目 ⇄ 屏幕版本 绑定层（只读索引，不搬文件）

解决的问题（2026-12-05 现状核对）：
  现有六个 LCD 页面全部通过 DeviceConfigManager.loadConfig(type) 读配置，
  隐式依赖全局 currentDevice，没有任何页面显式声明"我属于哪个项目、
  用的是哪块屏的哪个版本"。屏幕资产又散落在项目自己的 lcd/ 目录里，
  导致：
    - 同屏多项目必须复制整套资产；
    - 换屏没有兼容性检查；
    - 仿真无法说明"我现在回放的是哪版屏"。

本模块提供唯一入口：
  resolve_project(device_id)  -> 项目绑定的屏 ID/版本 + 项目 UI 资源 + 校验结果

绑定文件：data/devices/<deviceId>/lcd/screen_binding.json
  {
    "schemaVersion": 1,
    "slots": {
      "main": {"screenId": "jg02374_01", "version": "1.0.0",
               "driverProfile": null}
    }
  }
  未提供绑定时返回 unbound，调用方必须显式处理，不得静默套用其他机型。

设计约束（对应 01_docs/lcd_ui_integration_rules.md）：
  - 只读：本模块不写任何文件。
  - 屏库与项目根分别校验边界，不允许用 ../ 互指。
  - 项目 UI 资源仍由 ui_resource_layer 负责，本模块只做绑定与校验。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from web_api.ui_resource_layer import (
    UiResourceError, list_resources, load_manifest,
)

BINDING_NAME = "screen_binding.json"
SCREEN_MANIFEST = "screen.json"
SUPPORTED_BINDING_SCHEMA = 1


def _devices_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "data" / "devices"


def _library_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "data" / "screen_library"


def _safe_child(root: Path, *parts: str) -> Path:
    """拼接并确保结果仍在 root 内。"""
    root_r = root.resolve()
    target = root_r
    for p in parts:
        if not p or p in (".", "..") or "/" in p or "\\" in p:
            raise UiResourceError("bad_path", f"非法路径片段: {p!r}")
        target = target / p
    target = target.resolve()
    try:
        target.relative_to(root_r)
    except ValueError:
        raise UiResourceError("path_escape", f"路径逃出根目录: {parts}")
    return target


def load_binding(device_id: str) -> dict:
    """读取项目绑定；不存在返回 unbound（不报错，由调用方决定如何处理）。"""
    dev_root = _safe_child(_devices_dir(), device_id)
    if not dev_root.is_dir():
        raise UiResourceError("device_not_found", f"设备目录不存在: {device_id}")

    path = dev_root / "lcd" / BINDING_NAME
    if not path.is_file():
        return {"bound": False, "reason": "no_binding_file", "deviceId": device_id,
                "expectedFile": f"data/devices/{device_id}/lcd/{BINDING_NAME}"}

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise UiResourceError("binding_unreadable", f"绑定文件无法解析: {exc}")

    ver = raw.get("schemaVersion")
    if ver != SUPPORTED_BINDING_SCHEMA:
        raise UiResourceError(
            "binding_version_unsupported",
            f"绑定 schemaVersion 不支持: {ver!r}（支持 {SUPPORTED_BINDING_SCHEMA}）",
        )
    return {"bound": True, "deviceId": device_id, "raw": raw}


def load_screen(screen_id: str, version: str) -> dict:
    """从屏库加载指定屏版本，返回 manifest + segments 索引。"""
    sdir = _safe_child(_library_dir(), screen_id, version)
    mf = sdir / SCREEN_MANIFEST
    if not mf.is_file():
        raise UiResourceError(
            "screen_not_found",
            f"屏库中不存在 {screen_id}@{version}",
            expected=str(mf),
        )
    try:
        manifest = json.loads(mf.read_text(encoding="utf-8"))
    except Exception as exc:
        raise UiResourceError("screen_manifest_invalid", f"屏清单无法解析: {exc}")

    seg_file = manifest.get("files", {}).get("segments")
    if not seg_file:
        raise UiResourceError("screen_manifest_invalid", "屏清单缺少 files.segments")
    sp = _safe_child(sdir, seg_file)
    if not sp.is_file():
        raise UiResourceError("screen_segments_missing", f"段定义缺失: {seg_file}")

    segments = json.loads(sp.read_text(encoding="utf-8"))
    return {"manifest": manifest, "segments": segments, "dir": str(sdir)}


def _roles_from_project(device_id: str) -> dict:
    """读取项目声明的语义角色（bindings.json），可选。"""
    dev_root = _safe_child(_devices_dir(), device_id)
    p = dev_root / "lcd" / "bindings.json"
    if not p.is_file():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return raw.get("roles") or {}


def resolve_project(device_id: str) -> dict:
    """项目解析主入口：项目 → 屏绑定 → 屏资产 → 项目 UI 资源 + 兼容性校验。"""
    binding = load_binding(device_id)

    # 项目 UI 资源（复用资源层；无清单时走 legacy，全只读）
    try:
        ui = list_resources(_devices_dir(), device_id)
    except UiResourceError as e:
        ui = {"success": False, "code": e.code, "error": e.message, "resources": []}

    result: dict[str, Any] = {
        "success": True,
        "deviceId": device_id,
        "bound": binding["bound"],
        "projectUi": {
            "manifestSource": ui.get("manifestSource"),
            "resources": ui.get("resources", []),
        },
        "slots": {},
        "problems": [],
    }

    if not binding["bound"]:
        result["problems"].append(
            f"项目未声明屏幕绑定（缺少 lcd/{BINDING_NAME}）"
        )
        result["reason"] = binding.get("reason")
        result["expectedFile"] = binding.get("expectedFile")
        return result

    slots = (binding["raw"].get("slots") or {})
    roles = _roles_from_project(device_id)

    for slot_name, slot in slots.items():
        if not isinstance(slot, dict):
            result["problems"].append(f"槽位 {slot_name} 定义非法")
            continue
        sid = slot.get("screenId")
        sver = slot.get("version")
        if not sid or not sver:
            result["problems"].append(f"槽位 {slot_name} 缺少 screenId/version")
            continue
        try:
            screen = load_screen(sid, sver)
        except UiResourceError as e:
            result["problems"].append(f"槽位 {slot_name}: {e.message}")
            continue

        segs = screen["segments"]
        seg_ids = set(segs)
        # 角色 → 段 的兼容性检查
        missing = []
        for role, spec in (roles.get(slot_name) or {}).items():
            for seg in (spec.get("segments") or []):
                if seg not in seg_ids:
                    missing.append(f"{role}→{seg}")

        result["slots"][slot_name] = {
            "screenId": sid,
            "version": sver,
            "driverProfile": slot.get("driverProfile"),
            "screenName": screen["manifest"].get("name"),
            "panel": screen["manifest"].get("panel"),
            "counts": screen["manifest"].get("counts"),
            "hashes": screen["manifest"].get("hashes"),
            "status": screen["manifest"].get("status"),
            "roles": roles.get(slot_name) or {},
            "missingSegments": missing,
        }
        if missing:
            result["problems"].append(
                f"槽位 {slot_name} 角色引用了屏上不存在的段: {missing[:8]}"
            )

    return result


def segment_map(device_id: str, slot: str = "main") -> dict:
    """返回 段ID → 几何/电极 的完整索引，供仿真逐段点亮使用。"""
    binding = load_binding(device_id)
    if not binding["bound"]:
        raise UiResourceError(
            "not_bound", f"项目 {device_id} 未绑定屏幕，无法获取段表"
        )
    slot_def = (binding["raw"].get("slots") or {}).get(slot)
    if not slot_def:
        raise UiResourceError("slot_missing", f"项目 {device_id} 没有槽位 {slot}")
    screen = load_screen(slot_def["screenId"], slot_def["version"])
    return {
        "success": True,
        "deviceId": device_id,
        "slot": slot,
        "screenId": slot_def["screenId"],
        "version": slot_def["version"],
        "segments": screen["segments"],
        "manifest": screen["manifest"],
    }
