# -*- coding: utf-8 -*-
"""
ui_resource_api.py -- 把 ui_resource_layer 挂到 /api/call

提供四个方法（前端经 /api/call 调用，params 为数组，按位置展开）:
  ui_resource_list(device_id)                          -> 资源清单（不含数据）
  ui_resource_read(device_id, key)                     -> 数据 + 真实路径 + revision
  ui_resource_save(device_id, key, patch, expected)    -> 原子保存，带版本校验
  ui_manifest_check(device_id)                         -> 清单自检（给排查用）

加载方式与 web_api/diag_api.py 一致（混入 WebApi）。
注意: 本模块不替代旧 dm_config_load；旧接口保持原样，避免影响未迁移页面。
"""
from __future__ import annotations

import logging
from pathlib import Path

from web_api.ui_resource_layer import (
    UiResourceError, list_resources, read_resource, save_resource,
)

logger = logging.getLogger(__name__)


def _devices_dir() -> Path:
    """与 device_manager_api 一致：web_api/ 的上一级 / data / devices"""
    base = Path(__file__).resolve().parent.parent
    return base / "data" / "devices"


def _pick_dict(args) -> dict:
    for a in args:
        if isinstance(a, dict):
            return a
    return {}


class UiResourceApiMixin:
    """LCD UI 资源隔离接口。"""

    def ui_resource_list(self, device_id: str = "", *args):
        try:
            return list_resources(_devices_dir(), device_id)
        except UiResourceError as e:
            logger.info("ui_resource_list 拒绝: %s", e.message)
            return e.to_dict()
        except Exception as e:  # noqa: BLE001
            logger.error("ui_resource_list 失败: %s", e)
            return {"success": False, "code": "internal", "error": str(e)}

    def ui_resource_read(self, device_id: str = "", key: str = "", *args):
        try:
            return read_resource(_devices_dir(), device_id, key)
        except UiResourceError as e:
            logger.info("ui_resource_read 拒绝: %s", e.message)
            return e.to_dict()
        except Exception as e:  # noqa: BLE001
            logger.error("ui_resource_read 失败: %s", e)
            return {"success": False, "code": "internal", "error": str(e)}

    def ui_resource_save(self, *args):
        # 允许两种调用: (device, key, patch, expected) 或 ({device,key,patch,expected})
        if args and isinstance(args[0], dict):
            d = args[0]
            device_id = d.get("deviceId", "")
            key = d.get("key", "")
            patch = d.get("patch")
            expected = d.get("expectedRevision")
        else:
            device_id = args[0] if len(args) > 0 else ""
            key = args[1] if len(args) > 1 else ""
            patch = args[2] if len(args) > 2 else None
            expected = args[3] if len(args) > 3 else None
        try:
            return save_resource(_devices_dir(), device_id, key, patch, expected)
        except UiResourceError as e:
            logger.info("ui_resource_save 拒绝: %s", e.message)
            return e.to_dict()
        except Exception as e:  # noqa: BLE001
            logger.error("ui_resource_save 失败: %s", e)
            return {"success": False, "code": "internal", "error": str(e)}

    def ui_manifest_check(self, device_id: str = "", *args):
        """自检：清单能否加载、每个资源文件是否存在、权限是否合规。"""
        try:
            lst = list_resources(_devices_dir(), device_id)
        except UiResourceError as e:
            return e.to_dict()
        problems = []
        for r in lst["resources"]:
            if not r["exists"]:
                problems.append(f"{r['key']}: 文件缺失 {r['file']}")
            if r["access"] == "editable" and not r["exists"]:
                problems.append(f"{r['key']}: 声明可编辑但文件不存在")
        lst["problems"] = problems
        lst["ok"] = not problems
        return lst
