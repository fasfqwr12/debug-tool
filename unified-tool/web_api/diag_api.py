"""诊断上报补丁模块(2026-10-20): 前端 JS 错误/页面心跳 → logs/diag_events.log

混入 WebApi (经 web_api/__init__.py 的 patch 加载), 前端经 /api/call 调用:
  - js_error_report  {message, source, line, stack}
  - page_heartbeat   {page}
"""

from __future__ import annotations

import json
import os
import time


def _diag_events_path():
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    d = os.path.join(base, "logs")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "diag_events.log")


def _diag_event_write(kind: str, payload: dict) -> None:
    try:
        rec = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind}
        rec.update(payload or {})
        with open(_diag_events_path(), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def js_error_report(self, *args):
    """前端 window.onerror / unhandledrejection 上报 (兼容位置参数/字典参数)"""
    p = {}
    for a in args:
        if isinstance(a, dict):
            p = a
    p = p or {}
    _diag_event_write(
        "js_error",
        {
            "message": str(p.get("message", ""))[:500],
            "source": str(p.get("source", ""))[:200],
            "line": p.get("line"),
            "col": p.get("col"),
            "stack": str(p.get("stack", ""))[:2000],
            "page": str(p.get("page", ""))[:100],
        },
    )
    return {"success": True}


def diag_op_trace(self, *args):
    """前端关键操作埋点(2026-12-05): OOM 崩溃前的最后几个操作留痕

    与心跳的区别: 心跳是定时打点(60s), 这里是按操作即时落盘,
    崩溃后日志里最后一条 op 就是崩溃触发点。
    """
    p = {}
    for a in args:
        if isinstance(a, dict):
            p = a
    p = p or {}
    heap = p.get("heap") or {}
    _diag_event_write("op", {
        "page": str(p.get("page", ""))[:100],
        "op": str(p.get("op", ""))[:120],
        "seq": p.get("seq"),
        "detail": str(p.get("detail", ""))[:400],
        "heapMB": heap.get("usedMB"),
        "heapLimitMB": heap.get("limitMB"),
        "elapsedMs": p.get("elapsedMs"),
    })
    return {"success": True}


def page_heartbeat(self, *args):
    """页面存活心跳(编辑器等关键页定期打点, 带 JS 堆用量 + 上下文)

    2026-12-05: 原实现只落 page/heapMB/heapLimitMB, 崩前做过什么操作全部丢失,
    无法定位 OOM 触发点。改为保留前端上报的上下文(tag/op/seq/notes 等),
    并对未知字段做白名单式截断, 避免异常大对象撑爆日志。
    """
    p = {}
    for a in args:
        if isinstance(a, dict):
            p = a
    p = p or {}
    heap = p.get("heap") or {}
    rec = {
        "page": str(p.get("page", ""))[:100],
        "heapMB": heap.get("usedMB"),
        "heapLimitMB": heap.get("limitMB"),
    }
    # 前端附加上下文: 当前操作标签、页面内部计数、自定义备注
    for k in ("tag", "op", "seq", "notes", "ua", "sinceLoadS", "url"):
        if k in p and p[k] is not None:
            v = p[k]
            rec[k] = v if isinstance(v, (int, float)) else str(v)[:300]
    if isinstance(p.get("counters"), dict):
        rec["counters"] = {str(k)[:40]: v for k, v in list(p["counters"].items())[:20]
                           if isinstance(v, (int, float, str, bool)) or v is None}
    _diag_event_write("heartbeat", rec)
    return {"success": True}
