// 诊断上报客户端(2026-10-20): 全局 JS 错误 → 后端 diag_events.log
// 崩溃溯源用: 窗口白屏/闪退时, 上次错误会留在后端日志里
// 2026-12-05 增强: OOM 定位。新增 op 埋点(按操作即时落盘)+ 心跳带上下文。
//   实测该实例 jsHeapSizeLimit 只有 160MB(见日志 heapLimitMB 字段),
//   所以堆用量必须带"当前在哪个页面/做了什么"才有意义。
(function () {
    'use strict';

    var PAGE = (location.pathname.split('/').pop() || 'index').replace(/\.html$/, '');
    var sent = 0;
    var opSeq = 0;
    var t0 = Date.now();
    var counters = Object.create(null);   // 页面自报计数(渲染次数/请求次数等)

    function heap() {
        try {
            if (performance.memory) {
                return {
                    usedMB: Math.round(performance.memory.usedJSHeapSize / 1048576),
                    limitMB: Math.round(performance.memory.jsHeapSizeLimit / 1048576)
                };
            }
        } catch (e) {}
        return null;
    }

    function post(kind, payload) {
        try {
            var data = Object.assign({ page: PAGE }, payload);
            var isHttp = location.protocol === 'http:' || location.protocol === 'https:';
            if (isHttp) {
                // op 埋点用 keepalive, 保证崩溃/关闭瞬间也能发出去
                return fetch(location.origin + '/api/call', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ method: kind, params: [data] }),
                    keepalive: true
                }).catch(function () {});
            } else if (window.pywebview && window.pywebview.api) {
                return window.pywebview.api[kind](data).catch(function () {});
            }
        } catch (e) { /* 上报本身绝不抛错 */ }
    }

    function report(kind, payload) {
        if (sent > 40) return;   // 防错误风暴(只限错误上报)
        sent++;
        post(kind, payload);
    }

    // ---- 操作埋点: 崩溃后日志里最后一条 op 就是触发点 ----
    function traceOp(op, detail) {
        opSeq++;
        var h = heap();
        post('diag_op_trace', {
            op: String(op || '') .slice(0, 120),
            seq: opSeq,
            detail: detail == null ? '' : (typeof detail === 'string' ? detail : JSON.stringify(detail)),
            heap: h,
            elapsedMs: Date.now() - t0,
            counters: counters
        });
    }

    window.__diag = {
        traceOp: traceOp,
        counter: function (k, n) {
            counters[String(k)] = (counters[String(k)] || 0) + (n == null ? 1 : n);
        },
        heap: heap,
        snapshot: function (tag) {
            traceOp('snapshot:' + (tag || ''), counters);
        }
    };

    window.addEventListener('error', function (ev) {
        report('js_error_report', {
            message: ev.message,
            source: ev.filename,
            line: ev.lineno,
            col: ev.colno,
            stack: ev.error && ev.error.stack ? String(ev.error.stack).slice(0, 2000) : ''
        });
    });

    window.addEventListener('unhandledrejection', function (ev) {
        var r = ev.reason;
        report('js_error_report', {
            message: 'unhandledrejection: ' + (r && r.message ? r.message : String(r)),
            stack: r && r.stack ? String(r.stack).slice(0, 2000) : ''
        });
    });

    // 心跳: 每 60s 打点, 服务进程死了/页面崩了 → 日志里心跳断流时间即事故时间
    // 带 JS 堆用量: OOM 崩溃前最后一次心跳给出堆数字, 直接定位泄漏
    setInterval(function () {
        post('page_heartbeat', {
            heap: heap(),
            sinceLoadS: Math.round((Date.now() - t0) / 1000),
            counters: counters
        });
    }, 60000);
    post('page_heartbeat', { heap: heap(), sinceLoadS: 0 });

    // 崩溃/关闭前尽力补一枪(不保证送达, 但与 op 埋点互为兜底)
    window.addEventListener('pagehide', function () {
        post('page_heartbeat', { tag: 'pagehide', heap: heap(), counters: counters });
    });

    console.log('[diag_client] installed, page=' + PAGE);
})();
