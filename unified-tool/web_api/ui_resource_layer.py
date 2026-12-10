# -*- coding: utf-8 -*-
"""
ui_resource_layer.py -- LCD UI 资源隔离层（可独立测试）

背景（2026-12-05 实测）：
  后端 web_api/device_manager_api.pyc 里 CONFIG_TYPES 是【全局写死】映射:
      'components' -> 'lcd/components.json'
      'presets'    -> 'lcd/presets.json'
      'lcd'        -> 'lcd/project.json'
  这带来三个硬问题:
    1) 只认 components.json。j51kx_1500j 只有 components_v3.json -> 读不到, 组件全丢。
    2) 路径直接 _devices_dir/device_id/rel_path, 不校验 .. 穿越。
    3) 保存直接 write_text 覆盖, 无版本检查 -> 并发写丢数据, 无法无损合并。

本模块是替代方案的第一层: 每个设备在自己的 lcd/ 下用 ui_manifest.json
声明"逻辑资源 -> 文件 + JSON Pointer + 维护权", 由本模块统一解析与读写。

设计约束（对应委托文档 01_docs/lcd_ui_framework_handoff.md）:
  - 只读/生成物/可编辑 三档权限, 后端强制, 未知值拒绝。
  - 路径解析后必须仍在该设备 LCD 根内（含绝对路径与 .. 逃逸）。
  - 保存必须带 expected_revision, 冲突即拒绝, 不静默覆盖。
  - 写同目录临时文件 + os.replace 原子替换。
  - 单字段补丁: 只改 JSON Pointer 指向的字段, 保留兄弟字段与未知嵌套字段。

本模块不依赖 web 框架, 可直接 python 单测。
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MANIFEST_NAME = "ui_manifest.json"
SUPPORTED_SCHEMA = 1

ACCESS_READONLY = "readonly"
ACCESS_GENERATED = "generated-readonly"
ACCESS_EDITABLE = "editable"
VALID_ACCESS = {ACCESS_READONLY, ACCESS_GENERATED, ACCESS_EDITABLE}

# 与后端 CONFIG_TYPES 对齐的默认回退（仅在无清单时使用，且保持旧行为不扩大权限）
LEGACY_TYPES = {
    "info": "info.json",
    "lcd": "lcd/project.json",
    "lcd_mapping": "lcd/mapping.csv",
    "components": "lcd/components.json",
    "presets": "lcd/presets.json",
    "animations": "lcd/animations.json",
    "macros": "lcd/macros.json",
    "variables": "lcd/variables.json",
}


class UiResourceError(Exception):
    """资源层统一异常。code 供前端区分处理。"""

    def __init__(self, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra

    def to_dict(self) -> dict:
        d = {"success": False, "code": self.code, "error": self.message}
        d.update(self.extra)
        return d


@dataclass
class ResourceSpec:
    key: str
    file: str
    pointer: str = ""
    access: str = ACCESS_READONLY
    note: str = ""

    def validate(self) -> None:
        if self.access not in VALID_ACCESS:
            raise UiResourceError(
                "manifest_bad_access",
                f"资源 {self.key} 的 access 非法: {self.access!r}",
                allowed=sorted(VALID_ACCESS),
            )
        if not self.file or os.path.isabs(self.file):
            raise UiResourceError(
                "manifest_bad_file",
                f"资源 {self.key} 的 file 必须是设备内相对路径: {self.file!r}",
            )


@dataclass
class Manifest:
    device_id: str
    lcd_root: Path
    schema_version: int
    resources: dict[str, ResourceSpec] = field(default_factory=dict)
    source: str = "manifest"   # manifest | legacy

    def spec(self, key: str) -> ResourceSpec:
        if key not in self.resources:
            raise UiResourceError(
                "resource_not_declared",
                f"设备 {self.device_id} 未声明资源: {key}",
                declared=sorted(self.resources),
            )
        return self.resources[key]


# --------------------------------------------------------------------------
# JSON Pointer
# --------------------------------------------------------------------------
def _split_pointer(pointer: str) -> list[str]:
    if pointer in ("", "/"):
        return []
    if not pointer.startswith("/"):
        raise UiResourceError("bad_pointer", f"JSON Pointer 必须以 / 开头: {pointer!r}")
    parts = []
    for raw in pointer[1:].split("/"):
        parts.append(raw.replace("~1", "/").replace("~0", "~"))
    return parts


def pointer_get(doc: Any, pointer: str) -> Any:
    cur = doc
    for p in _split_pointer(pointer):
        if isinstance(cur, list):
            try:
                cur = cur[int(p)]
            except (ValueError, IndexError):
                raise UiResourceError("pointer_miss", f"指针不存在: {pointer}")
        elif isinstance(cur, dict):
            if p not in cur:
                raise UiResourceError("pointer_miss", f"指针不存在: {pointer}")
            cur = cur[p]
        else:
            raise UiResourceError("pointer_miss", f"指针无法下钻: {pointer}")
    return cur


def pointer_set(doc: Any, pointer: str, value: Any) -> Any:
    """在 doc 上就地设置 pointer 指向的字段，返回 doc。只改该字段。"""
    parts = _split_pointer(pointer)
    if not parts:
        return value
    cur = doc
    for p in parts[:-1]:
        if isinstance(cur, list):
            cur = cur[int(p)]
        else:
            if p not in cur or not isinstance(cur[p], (dict, list)):
                cur[p] = {}
            cur = cur[p]
    last = parts[-1]
    if isinstance(cur, list):
        cur[int(last)] = value
    else:
        cur[last] = value
    return doc


# --------------------------------------------------------------------------
# 清单加载
# --------------------------------------------------------------------------
def _safe_join(root: Path, rel: str) -> Path:
    """拼接并校验仍位于 root 内（防 .. 与绝对路径逃逸）。"""
    if not rel or os.path.isabs(rel):
        raise UiResourceError("bad_path", f"必须是相对路径: {rel!r}")
    root_r = root.resolve()
    target = (root_r / rel).resolve()
    try:
        target.relative_to(root_r)
    except ValueError:
        raise UiResourceError("path_escape", f"路径逃出项目根: {rel!r}")
    return target


def load_manifest(devices_dir: Path, device_id: str) -> Manifest:
    """读取设备的 ui_manifest.json；无清单时返回 legacy 映射（全部只读）。"""
    if not device_id or "/" in device_id or "\\" in device_id or device_id in (".", ".."):
        raise UiResourceError("bad_device", f"非法设备 ID: {device_id!r}")

    dev_root = (devices_dir / device_id).resolve()
    if not dev_root.is_dir():
        raise UiResourceError("device_not_found", f"设备目录不存在: {device_id}")

    lcd_root = dev_root / "lcd"
    manifest_path = lcd_root / MANIFEST_NAME

    if not manifest_path.is_file():
        res = {}
        for k, rel in LEGACY_TYPES.items():
            if (dev_root / rel).is_file():
                res[k] = ResourceSpec(key=k, file=rel, pointer="", access=ACCESS_READONLY)
        return Manifest(device_id=device_id, lcd_root=lcd_root,
                        schema_version=0, resources=res, source="legacy")

    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise UiResourceError("manifest_unreadable", f"清单无法解析: {exc}")

    ver = raw.get("schemaVersion")
    if ver != SUPPORTED_SCHEMA:
        raise UiResourceError(
            "manifest_version_unsupported",
            f"清单版本不支持: {ver!r}（本层支持 {SUPPORTED_SCHEMA}）",
        )

    res: dict[str, ResourceSpec] = {}
    for key, node in (raw.get("resources") or {}).items():
        if not isinstance(node, dict):
            raise UiResourceError("manifest_bad_node", f"资源 {key} 定义不是对象")
        spec = ResourceSpec(
            key=key,
            file=str(node.get("file", "")),
            pointer=str(node.get("pointer", "") or ""),
            access=str(node.get("access", ACCESS_READONLY)),
            note=str(node.get("note", "")),
        )
        spec.validate()
        res[key] = spec

    return Manifest(device_id=device_id, lcd_root=lcd_root,
                    schema_version=SUPPORTED_SCHEMA, resources=res, source="manifest")


# --------------------------------------------------------------------------
# 读
# --------------------------------------------------------------------------
def revision_of(path: Path) -> str:
    """物理文件版本：mtime_ns + size，足以发现外部改写。"""
    st = path.stat()
    return f"{st.st_mtime_ns:x}-{st.st_size:x}"


def read_resource(devices_dir: Path, device_id: str, key: str) -> dict:
    mf = load_manifest(devices_dir, device_id)
    spec = mf.spec(key)
    path = _safe_join(mf.lcd_root, spec.file)

    if not path.is_file():
        raise UiResourceError(
            "file_missing",
            f"资源 {key} 的文件不存在: {spec.file}",
            file=spec.file,
        )

    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        try:
            doc = json.loads(text)
        except Exception as exc:
            raise UiResourceError("json_invalid", f"{spec.file} 不是合法 JSON: {exc}")
        data = pointer_get(doc, spec.pointer) if spec.pointer else doc
    else:
        data = text

    return {
        "success": True,
        "deviceId": device_id,
        "key": key,
        "sourcePath": f"{device_id}/lcd/{spec.file}",
        "file": spec.file,
        "pointer": spec.pointer,
        "access": spec.access,
        "editable": spec.access == ACCESS_EDITABLE,
        "revision": revision_of(path),
        "manifestSource": mf.source,
        "data": data,
    }


# --------------------------------------------------------------------------
# 写
# --------------------------------------------------------------------------
def save_resource(devices_dir: Path, device_id: str, key: str,
                  patch: Any, expected_revision: str | None) -> dict:
    """保存单个逻辑资源。

    - 只允许 access == editable。
    - expected_revision 必须匹配当前物理文件，否则 revision_conflict。
    - 有 pointer 时只替换该字段，其余内容原样保留（无损）。
    - 同目录临时文件 + os.replace 原子替换。
    """
    mf = load_manifest(devices_dir, device_id)
    spec = mf.spec(key)

    if spec.access != ACCESS_EDITABLE:
        raise UiResourceError(
            "not_editable",
            f"资源 {key} 为 {spec.access}，不允许网页保存",
            access=spec.access,
        )

    path = _safe_join(mf.lcd_root, spec.file)
    if not path.is_file():
        raise UiResourceError("file_missing", f"文件不存在: {spec.file}", file=spec.file)

    cur_rev = revision_of(path)
    if expected_revision is not None and expected_revision != cur_rev:
        raise UiResourceError(
            "revision_conflict",
            "文件已被其他操作修改，请重新加载后再保存",
            currentRevision=cur_rev,
            expectedRevision=expected_revision,
        )

    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        try:
            doc = json.loads(text)
        except Exception as exc:
            raise UiResourceError("json_invalid", f"{spec.file} 不是合法 JSON: {exc}")
        new_doc = pointer_set(doc, spec.pointer, patch) if spec.pointer else patch
        content = json.dumps(new_doc, ensure_ascii=False, indent=2)
    else:
        content = patch if isinstance(patch, str) else str(patch)

    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".ui_save_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise

    return {
        "success": True,
        "deviceId": device_id,
        "key": key,
        "sourcePath": f"{device_id}/lcd/{spec.file}",
        "revision": revision_of(path),
    }


def list_resources(devices_dir: Path, device_id: str) -> dict:
    """列出设备声明的资源及可用性（不含数据本体，供列表页快速渲染）。"""
    mf = load_manifest(devices_dir, device_id)
    out = []
    for key, spec in sorted(mf.resources.items()):
        try:
            path = _safe_join(mf.lcd_root, spec.file)
            exists = path.is_file()
            size = path.stat().st_size if exists else 0
        except UiResourceError:
            exists, size = False, 0
        out.append({
            "key": key, "file": spec.file, "pointer": spec.pointer,
            "access": spec.access, "editable": spec.access == ACCESS_EDITABLE,
            "exists": exists, "bytes": size, "note": spec.note,
        })
    return {
        "success": True, "deviceId": device_id,
        "manifestSource": mf.source, "schemaVersion": mf.schema_version,
        "resources": out,
    }
