# -*- coding: utf-8 -*-
"""
screen_binding_api.py -- 项目 ⇄ 屏幕绑定 的 /api/call 接口

提供：
  project_resolve(device_id)           项目解析：绑定屏、版本、角色、兼容性问题
  screen_segments(device_id, slot)     段索引（段ID → 几何/电极/掩膜）
  screen_segment_render(device_id, seg_ids, slot)
                                       把指定段集合合成为 SVG（逐段点亮验收用）
  screen_list()                        屏库清单

渲染只做几何合成，不做驱动编码；驱动回放需另有已核对的映射与黄金缓冲。
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from web_api.screen_binding import (
    _library_dir, load_screen, resolve_project, segment_map,
)
from web_api.ui_resource_layer import UiResourceError

logger = logging.getLogger(__name__)


def _svg_from_segments(segments: dict, lit: list[str], manifest: dict) -> str:
    """把若干段的掩膜合成一个 SVG。只用于几何级验收。"""
    glass = (manifest.get("panel") or {}).get("glass") or {}
    # 用所有段 bbox 求总范围；缺 bbox 时退回玻璃圆
    xs, ys = [], []
    for name, s in segments.items():
        for m in (s.get("masks") or []):
            b = m.get("bbox")
            if b and len(b) >= 4:
                xs += [b[0], b[2]]
                ys += [b[1], b[3]]
    if not xs and glass:
        cx, cy, r = glass.get("cx"), glass.get("cy"), glass.get("r")
        xs, ys = [cx - r, cx + r], [cy - r, cy + r]
    if not xs:
        xs, ys = [0, 1], [0, 1]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    pad = max(x1 - x0, y1 - y0) * 0.04 or 1
    x0, x1, y0, y1 = x0 - pad, x1 + pad, y0 - pad, y1 + pad
    w, h = x1 - x0, y1 - y0

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x0:.4f} {y0:.4f} {w:.4f} {h:.4f}" '
        f'width="600" height="{max(1, round(600*h/w))}">',
        f'<rect x="{x0:.4f}" y="{y0:.4f}" width="{w:.4f}" height="{h:.4f}" fill="#111"/>',
    ]
    # 暗轮廓
    for name, s in segments.items():
        if name in lit:
            continue
        for m in (s.get("masks") or []):
            for poly in (m.get("polys") or []):
                pts = " ".join(f"{p[0]:.4f},{p[1]:.4f}" for p in poly)
                parts.append(f'<polygon points="{pts}" fill="#1e2a1e"/>')
    # 点亮
    for name in lit:
        s = segments.get(name)
        if not s:
            continue
        for m in (s.get("masks") or []):
            for poly in (m.get("polys") or []):
                pts = " ".join(f"{p[0]:.4f},{p[1]:.4f}" for p in poly)
                parts.append(f'<polygon points="{pts}" fill="#00ff88"/>')
    parts.append("</svg>")
    return "".join(parts)


class ScreenBindingApiMixin:

    def project_resolve(self, device_id: str = "", *args):
        try:
            return resolve_project(device_id)
        except UiResourceError as e:
            return e.to_dict()
        except Exception as e:  # noqa: BLE001
            logger.error("project_resolve 失败: %s", e)
            return {"success": False, "code": "internal", "error": str(e)}

    def screen_segments(self, device_id: str = "", slot: str = "main", *args):
        try:
            r = segment_map(device_id, slot)
            # 不返回 masks 主体，避免一次传几十 MB
            light = {k: {kk: vv for kk, vv in v.items() if kk != "masks"}
                     for k, v in r["segments"].items()}
            r["segments"] = light
            r["hasMasks"] = True
            return r
        except UiResourceError as e:
            return e.to_dict()
        except Exception as e:  # noqa: BLE001
            logger.error("screen_segments 失败: %s", e)
            return {"success": False, "code": "internal", "error": str(e)}

    def screen_segment_render(self, *args):
        """参数: (device_id, [段ID...], slot) 或 dict"""
        if args and isinstance(args[0], dict):
            d = args[0]
            device_id = d.get("deviceId", "")
            lit = d.get("segments") or []
            slot = d.get("slot", "main")
        else:
            device_id = args[0] if len(args) > 0 else ""
            lit = args[1] if len(args) > 1 else []
            slot = args[2] if len(args) > 2 else "main"
        try:
            r = segment_map(device_id, slot)
            segs = r["segments"]
            unknown = [s for s in lit if s not in segs]
            svg = _svg_from_segments(segs, [s for s in lit if s in segs], r["manifest"])
            return {
                "success": True, "deviceId": device_id, "slot": slot,
                "screenId": r["screenId"], "version": r["version"],
                "lit": [s for s in lit if s in segs],
                "unknown": unknown,
                "svg": svg,
            }
        except UiResourceError as e:
            return e.to_dict()
        except Exception as e:  # noqa: BLE001
            logger.error("screen_segment_render 失败: %s", e)
            return {"success": False, "code": "internal", "error": str(e)}

    def screen_list(self, *args):
        try:
            root = _library_dir()
            out = []
            if root.is_dir():
                for sid_dir in sorted(root.iterdir()):
                    if not sid_dir.is_dir():
                        continue
                    for ver_dir in sorted(sid_dir.iterdir()):
                        mf = ver_dir / "screen.json"
                        if not mf.is_file():
                            continue
                        try:
                            m = json.loads(mf.read_text(encoding="utf-8"))
                        except Exception:
                            continue
                        out.append({
                            "screenId": m.get("screenId"), "version": m.get("version"),
                            "name": m.get("name"), "status": m.get("status"),
                            "counts": m.get("counts"), "panel": m.get("panel"),
                        })
            return {"success": True, "screens": out}
        except Exception as e:  # noqa: BLE001
            return {"success": False, "code": "internal", "error": str(e)}

    # ---- 2026-12-05 新增：给「LCD 仿真(组件×寄存器)」页提供屏库几何 ----
    # screen_segments 会剥掉 masks（避免单次传几十 MB），但仿真页必须拿到
    # 多边形几何才能按真实段码渲染。这里按 screenId+version 直接读屏库，
    # 并支持只取指定段，避免一次把 128 KB+ 全塞给前端。
    def screen_geometry(self, screen_id="", version: str = "", segments=None, *args):
        """返回 {screen, segments:{段名: {kind,yIndex,pos,polys}}}

        兼容两种调用：
          screen_geometry({"screenId":..,"version":..})   # 前端按 dict 传
          screen_geometry("jg02374_01", "1.0.0")          # 按位置传
        """
        try:
            import json as _json
            from pathlib import Path as _P

            if isinstance(screen_id, dict):
                d = screen_id
                screen_id = d.get("screenId") or d.get("screen_id") or ""
                version = d.get("version") or ""
                if segments is None:
                    segments = d.get("segments")

            root = _P(__file__).resolve().parent.parent / "data" / "screen_library"
            sid = str(screen_id or "").strip()
            ver = str(version or "").strip()
            if not sid:
                return {"success": False, "code": "bad_args", "error": "缺少 screenId"}
            sdir = root / sid
            if not sdir.is_dir():
                return {"success": False, "code": "not_found",
                        "error": f"屏库无此屏: {sid}", "available": sorted(
                            [d.name for d in root.iterdir() if d.is_dir()]) if root.is_dir() else []}
            if not ver:
                vs = sorted([d.name for d in sdir.iterdir() if d.is_dir()])
                if not vs:
                    return {"success": False, "code": "not_found", "error": "屏无版本目录"}
                ver = vs[-1]
            vdir = sdir / ver
            if not vdir.is_dir():
                return {"success": False, "code": "not_found", "error": f"屏版本不存在: {sid}@{ver}"}

            screen = {}
            sf = vdir / "screen.json"
            if sf.exists():
                screen = _json.loads(sf.read_text(encoding="utf-8"))

            segs = {}
            gf = vdir / "segments.json"
            if gf.exists():
                raw = _json.loads(gf.read_text(encoding="utf-8"))
                want = set(segments) if segments else None
                for name, v in raw.items():
                    if want is not None and name not in want:
                        continue
                    item = {"kind": v.get("kind"),
                            "yIndex": (v.get("glass") or {}).get("yIndex"),
                            "pos": v.get("pos")}
                    masks = v.get("masks") or []
                    polys = []
                    for m in masks:
                        for poly in (m.get("polys") or []):
                            if len(poly) >= 3:
                                polys.append(poly)
                    item["polys"] = polys
                    item["nShapes"] = len(polys)
                    segs[name] = item
            # 元素语义名 -> 段名 的反向映射。
            # 组件 components_v3 的 elements 存的是元素名(reticle/arrow_bp)，
            # 而 48B 寄存器缓冲只认段名(S9/S2)。这里按「项目」建立映射，
            # 前端不需要自己猜。
            elem2seg = {}
            try:
                proj_file = None
                for dev in (root.parent / "devices").iterdir():
                    if not dev.is_dir():
                        continue
                    cand = dev / "lcd" / "screen_binding.json"
                    if not cand.exists():
                        continue
                    b = _json.loads(cand.read_text(encoding="utf-8"))
                    slots = b.get("slots") or {}
                    for sv in slots.values():
                        if sv.get("screenId") == sid:
                            pf = dev / "lcd" / "project.json"
                            if pf.exists():
                                proj_file = pf
                            break
                    if proj_file:
                        break
                if proj_file:
                    pj = _json.loads(proj_file.read_text(encoding="utf-8"))
                    segno2elem = {}
                    for el in pj.get("elements", []):
                        for sg in el.get("segments", []):
                            if isinstance(sg.get("seg"), int):
                                segno2elem[sg["seg"]] = el.get("name")
                    for name, item in segs.items():
                        y = item.get("yIndex")
                        if isinstance(y, int) and y in segno2elem:
                            elem2seg.setdefault(segno2elem[y], name)
            except Exception:
                pass

            return {"success": True, "screenId": sid, "version": ver,
                    "screen": screen, "segments": segs, "count": len(segs),
                    "elem2seg": elem2seg}
        except Exception as e:  # noqa: BLE001
            return {"success": False, "code": "internal", "error": str(e)}

    # ---- 2026-12-05 新增：产品定义（供仿真页做「原文 ⇄ 仿真」对照）----
    def product_spec(self, mode: str = "", *args):
        """返回项目产品定义。mode 可选 p6_mode2 / p5_mode1 / 全部。

        数据来源：<repo>/01_docs/spec/spec_mode2.json（由 extract_spec.py 生成，勿手改）
        """
        try:
            import json as _json
            from pathlib import Path as _P
            if isinstance(mode, dict):
                mode = mode.get("mode") or ""
            mode = str(mode or "").strip()

            root = _P(__file__).resolve().parent.parent
            cands = []
            # 1) 显式环境变量优先（项目文档不在上位机目录内时用）
            env_dir = os.environ.get("GL_DOCS_ROOT", "").strip()
            if env_dir:
                cands.append(_P(env_dir) / "spec" / "spec_mode2.json")
                cands.append(_P(env_dir) / "01_docs" / "spec" / "spec_mode2.json")
            # 2) 上位机自身目录及其上两级
            cands += [
                root / "01_docs" / "spec" / "spec_mode2.json",
                root.parent / "01_docs" / "spec" / "spec_mode2.json",
                root.parent.parent / "01_docs" / "spec" / "spec_mode2.json",
            ]
            # 3) 配置文件中登记的文档根
            try:
                cfg = root / "data" / "docs_root.json"
                if cfg.exists():
                    dr = _json.loads(cfg.read_text(encoding="utf-8")).get("docsRoot")
                    if dr:
                        cands.append(_P(dr) / "01_docs" / "spec" / "spec_mode2.json")
                        cands.append(_P(dr) / "spec" / "spec_mode2.json")
            except Exception:
                pass
            spec_path = next((c for c in cands if c.exists()), None)
            if spec_path is None:
                return {"success": False, "code": "not_found",
                        "error": "未找到 spec_mode2.json", "tried": [str(c) for c in cands]}

            doc = _json.loads(spec_path.read_text(encoding="utf-8"))
            if mode:
                part = doc.get(mode)
                if part is None:
                    return {"success": False, "code": "not_found", "error": f"无此段: {mode}"}
                return {"success": True, "mode": mode, "data": part,
                        "sourcePath": str(spec_path),
                        "authority": doc.get("authority"), "sourceDoc": doc.get("sourceDoc")}
            return {"success": True, "data": doc, "sourcePath": str(spec_path)}
        except Exception as e:  # noqa: BLE001
            return {"success": False, "code": "internal", "error": str(e)}

    # ---- 2026-12-05 新增：L2 固件实时层 ----
    # 协议里目前没有「读 LCD 段码缓冲」的命令（只有激光/测量/版本），
    # 所以这里不写死命令码，而是：
    #   1) lcd_reg_read  按配置的请求帧发送，收满 48 字节即返回
    #   2) lcd_reg_parse 把任意 hex/ASCII 解析成 48 字节段码缓冲
    # 请求帧从 devices/<id>/lcd/reg_read.json 读取（可改，不改代码）。
    def lcd_reg_read(self, device_id="", timeout_ms=1500, expect_bytes=48, *args):
        """向固件发送读段码缓冲请求，返回 48 字节。"""
        try:
            import json as _json
            from pathlib import Path as _P
            if isinstance(device_id, dict):
                d = device_id
                device_id = d.get("deviceId") or ""
                timeout_ms = d.get("timeoutMs", timeout_ms)
                expect_bytes = d.get("expectBytes", expect_bytes)
            dev = str(device_id or "").strip()
            if not dev:
                return {"success": False, "code": "bad_args", "error": "缺少 deviceId"}

            root = _P(__file__).resolve().parent.parent
            dev_dir = root / "data" / "devices" / dev / "lcd"
            cfg_path = dev_dir / "reg_read.json"
            if not cfg_path.exists():
                return {"success": False, "code": "no_config",
                        "error": "该项目未配置寄存器读取帧",
                        "hint": "在 data/devices/%s/lcd/reg_read.json 里写 {\"requestHex\":\"...\"}" % dev,
                        "configPath": str(cfg_path)}

            cfg = _json.loads(cfg_path.read_text(encoding="utf-8"))
            req_hex = str(cfg.get("requestHex") or "").replace(" ", "")
            if not req_hex:
                return {"success": False, "code": "bad_config", "error": "requestHex 为空"}

            # 用通用串口通道发送并收数据
            from web_api.debug_api import DebugApiMixin  # noqa: F401
            import time as _t

            send = getattr(self, "debug_send", None)
            if not callable(send):
                return {"success": False, "code": "no_transport", "error": "串口发送不可用"}

            # 收数据靠串口回调
            from core.serial_manager import serial_manager
            if not serial_manager.is_connected():
                return {"success": False, "code": "not_connected", "error": "串口未连接"}

            buf = bytearray()
            lock = __import__("threading").Lock()

            def _on_data(data):
                with lock:
                    buf.extend(data)

            serial_manager.on_data(_on_data)
            try:
                r = send(req_hex, True, "lcd_reg_read")
                deadline = _t.monotonic() + max(0.2, float(timeout_ms) / 1000.0)
                while _t.monotonic() < deadline:
                    _t.sleep(0.02)
                    with lock:
                        if len(buf) >= int(expect_bytes):
                            break
                with lock:
                    got = bytes(buf)
            finally:
                try:
                    serial_manager.off_data(_on_data)
                except Exception:
                    pass

            if len(got) < int(expect_bytes):
                return {"success": False, "code": "short_read",
                        "error": "收到 %d 字节，不足 %d" % (len(got), expect_bytes),
                        "rxHex": got.hex(" ").upper(),
                        "sendResult": r}
            reg = got[:int(expect_bytes)]
            return {"success": True, "regHex": reg.hex(" ").upper(),
                    "bytes": len(reg), "rxHex": got.hex(" ").upper()}
        except Exception as e:  # noqa: BLE001
            return {"success": False, "code": "internal", "error": str(e)}

    def lcd_reg_parse(self, text="", *args):
        """把固件回传的文本/hex 解析成 48 字节段码缓冲。

        支持：
          "AA EE 01 02 ..."        纯 hex
          "RX: AAEE0102"           带前缀
          "[12:00:01] AA EE ..."   带时间戳日志行
        """
        try:
            import re as _re
            if isinstance(text, dict):
                text = text.get("text") or text.get("hex") or ""
            s = str(text or "")
            # ★ 先剥掉时间戳/日志前缀，否则 "[12:00:01] ..." 里的 12/00/01
            #   会被当成前 3 个 hex 字节，整帧错位（实测过）。
            # 只剥「明确的」时间/日期形态，不能宽泛匹配，否则纯 hex 开头的
            # "00000000..." 会被当成日期前缀吃掉（实测丢了 8 个字符）。
            # 顺序很重要：先剥「日期+时间」整体，再剥裸时间。
            s = _re.sub(r"\[?\d{4}[-/]\d{2}[-/]\d{2}[ T]\d{2}:\d{2}:\d{2}(\.\d+)?\]?", " ", s)
            s = _re.sub(r"\[?\d{1,2}:\d{2}:\d{2}(\.\d+)?\]?", " ", s)
            s = _re.sub(r"(?i)\b(?:rx|tx|recv|send|read|got)\s*[:=]", " ", s)
            # 抓连续 hex（2位一组）
            tokens = _re.findall(r"\b[0-9A-Fa-f]{2}\b", s)
            if len(tokens) < 48:
                # 紧凑格式（无空格）：先把非 hex 去掉，再按 2 位切。
                # 注意此时 s 已剥过时间戳/RX 前缀，避免把 12 00 01 混进来。
                compact = _re.sub(r"[^0-9A-Fa-f]", "", s)
                # 只取偶数长度部分，防止末尾单个字符被凑成字节
                compact = compact[: (len(compact) // 2) * 2]
                if len(compact) >= 96:
                    tokens = [compact[i:i + 2] for i in range(0, 96, 2)]
            if len(tokens) < 48:
                return {"success": False, "code": "short",
                        "error": "只解析到 %d 字节，需要 48" % len(tokens)}
            reg = bytes(int(t, 16) for t in tokens[:48])
            return {"success": True, "regHex": reg.hex(" ").upper(), "bytes": 48,
                    "extraTokens": max(0, len(tokens) - 48)}
        except Exception as e:  # noqa: BLE001
            return {"success": False, "code": "internal", "error": str(e)}

