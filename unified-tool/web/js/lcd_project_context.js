/**
 * lcd_project_context.js -- LCD 项目/屏幕上下文（前端唯一入口）
 *
 * 解决的问题（2026-12-05）：
 *   六个 LCD 页面各自调 DeviceConfigManager.loadConfig(type)，
 *   隐式依赖全局 currentDevice，没有任何页面知道"我属于哪个项目、用的哪块屏"。
 *   于是切页不显示屏版本、换屏无提示、同屏多项目无法区分。
 *
 * 本模块提供：
 *   LcdProjectContext.resolve(deviceId)  解析项目 → 屏 ID/版本/角色/段索引
 *   LcdProjectContext.current()          当前上下文快照
 *   LcdProjectContext.onChange(fn)       上下文变化订阅（切项目/切页时刷新标题）
 *   LcdProjectContext.mountBadge(el)     把"项目 | 屏 | 版本"挂到页面顶部
 *   LcdProjectContext.renderSegments()   用后端合成 SVG 做逐段点亮预览
 *
 * 原则：只读。不写任何配置文件；保存仍走既有编辑器自己的路径。
 * 未绑定屏幕时明确显示"未绑定"，不静默套用其他机型。
 */
(function (global) {
    'use strict';

    var API = '/api/call';

    function call(method, params) {
        return fetch(API, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ method: method, params: params || [] })
        }).then(function (r) { return r.json(); });
    }

    var state = {
        deviceId: null,
        resolved: null,      // project_resolve 结果
        segments: null,      // screen_segments 结果
        loading: false,
        error: null,
        seq: 0               // 会话代号：旧响应不得覆盖新会话
    };
    var listeners = [];

    function emit() {
        listeners.forEach(function (fn) {
            try { fn(snapshot()); } catch (e) { /* 订阅方异常不影响其他订阅 */ }
        });
    }

    function snapshot() {
        var r = state.resolved;
        var slot = r && r.slots && r.slots.main;
        return {
            deviceId: state.deviceId,
            bound: !!(r && r.bound),
            screenId: slot ? slot.screenId : null,
            version: slot ? slot.version : null,
            screenName: slot ? slot.screenName : null,
            segCount: slot && slot.counts ? slot.counts.segments : null,
            status: slot ? slot.status : null,
            roles: slot ? slot.roles : null,
            problems: r ? r.problems : [],
            loading: state.loading,
            error: state.error
        };
    }

    /**
     * 解析项目。切项目时递增 seq，晚到的旧响应被丢弃。
     * @param {string} deviceId
     * @param {boolean} withSegments 是否同时拉段索引（列表页不需要）
     */
    function resolve(deviceId, withSegments) {
        var mySeq = ++state.seq;
        state.deviceId = deviceId;
        state.loading = true;
        state.error = null;
        state.segments = null;
        // ★ 2026-12-05 修复切屏错配：deviceId 已换新，但 resolved 仍是上一块屏的结果，
        //   快照会短暂出现"设备=j51kx_1500j / 屏=oled1312(187段)"的错配，
        //   页面据此渲染就显示成上一块屏。这里必须先清空，等新响应回来再填。
        state.resolved = null;
        emit();

        return call('project_resolve', [deviceId]).then(function (res) {
            if (mySeq !== state.seq) return snapshot();   // 已切到别的项目，丢弃
            if (!res || res.success === false) {
                state.error = (res && res.error) || '项目解析失败';
                state.resolved = null;
                state.loading = false;
                emit();
                return snapshot();
            }
            state.resolved = res;
            if (!withSegments) {
                state.loading = false;
                emit();
                return snapshot();
            }
            return call('screen_segments', [deviceId, 'main']).then(function (seg) {
                if (mySeq !== state.seq) return snapshot();
                if (seg && seg.success) state.segments = seg.segments;
                else state.error = (seg && seg.error) || '段索引加载失败';
                state.loading = false;
                emit();
                return snapshot();
            });
        }).catch(function (e) {
            if (mySeq !== state.seq) return snapshot();
            state.error = String(e && e.message ? e.message : e);
            state.loading = false;
            emit();
            return snapshot();
        });
    }

    function onChange(fn) {
        listeners.push(fn);
        if (state.resolved || state.deviceId) {
            try { fn(snapshot()); } catch (e) { /* 忽略 */ }
        }
        return function () {
            var i = listeners.indexOf(fn);
            if (i >= 0) listeners.splice(i, 1);
        };
    }

    function badgeText(s) {
        if (!s.deviceId) return '未选择项目';
        if (s.loading) return s.deviceId + ' · 解析中…';
        if (s.error) return s.deviceId + ' · 错误: ' + s.error;
        if (!s.bound) {
            return s.deviceId + ' · 未绑定屏幕' +
                (s.problems && s.problems.length ? '（' + s.problems[0] + '）' : '');
        }
        return s.deviceId + ' ｜ ' + (s.screenName || s.screenId) +
            ' @ ' + s.version + ' ｜ ' + (s.segCount || '?') + ' 段 ｜ ' + (s.status || '');
    }

    /**
     * 在指定容器挂一条上下文横幅。返回 unsubscribe。
     * 找不到容器时静默跳过（不阻断页面初始化）。
     */
    function mountBadge(elOrId, opts) {
        opts = opts || {};
        var el = typeof elOrId === 'string' ? document.getElementById(elOrId) : elOrId;
        if (!el) return function () {};
        el.className = 'lcd-ctx-badge';
        // ★ 2026-12-05 修复"组件切换下拉框消失"：
        //   上一版为了让徽标不被压成窄条，写了 flex:0 0 100%，结果徽标在
        //   .comp-toolbar（flex 行）里独占 1024px，把后面的
        //   #comp-device-selector / 生成代码 / 保存 一起推到 x>1300 的可视区外，
        //   同时把标题 h1 压到 19px 变成竖排。
        //   正确做法：徽标按内容自适应、可收缩、必要时在自身内部换行，
        //   绝不参与"占满整行"的宽度竞争。
        // ★ 2026-12-05 二次修复（段码页被压成竖排）：
        //   上一版 white-space:normal + overflow-wrap:anywhere + min-width:0，
        //   徽标插进段码页左侧 280px 窄栏后每字都可断行，
        //   实测宽 22px / 高 860px，成了竖排单列。
        //   改为【单行 + 省略号】：绝不换行，空间不够就截断，高度恒定。
        el.style.cssText = [
            'display:flex', 'align-items:center', 'gap:8px',
            'flex:0 1 auto', 'width:auto', 'max-width:100%', 'min-width:0',
            'box-sizing:border-box', 'overflow:hidden',
            'padding:5px 8px', 'margin:0 8px 0 0', 'border-radius:4px',
            'font-size:12px', 'font-family:Consolas,monospace',
            'background:var(--input-bg,#1b1b1b)', 'color:var(--text-muted,#aaa)',
            'border:1px solid var(--border-color,#333)',
            'white-space:nowrap'
        ].join(';');

        return onChange(function (s) {
            var color = s.error ? '#ff6b6b'
                : (!s.bound ? '#ffd93d'
                    : (s.loading ? '#888' : '#00ff88'));
            el.innerHTML = '';
            var dot = document.createElement('span');
            dot.textContent = '●';
            dot.style.color = color;
            var txt = document.createElement('span');
            txt.textContent = badgeText(s);
            txt.style.cssText = 'min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap';
            dot.style.flex = '0 0 auto';
            el.appendChild(dot);
            el.appendChild(txt);
            if (s.roles && Object.keys(s.roles).length) {
                var r = document.createElement('span');
                r.style.opacity = '0.7';
                r.textContent = '｜角色 ' + Object.keys(s.roles).length + ' 个';
                el.appendChild(r);
            }
            if (opts.extra) {
                var ex = document.createElement('span');
                ex.style.opacity = '0.6';
                ex.textContent = '｜' + opts.extra(s);
                el.appendChild(ex);
            }
        });
    }

    /**
     * 逐段点亮预览：把 SVG 插进容器。
     * @param {string[]} segIds
     * @returns {Promise<{ok:boolean, unknown:string[]}>}
     */
    function renderSegments(segIds) {
        if (!state.deviceId) return Promise.resolve({ ok: false, unknown: [], error: '未选择项目' });
        return call('screen_segment_render', [state.deviceId, segIds || [], 'main'])
            .then(function (res) {
                return res;
            });
    }


    /**
     * 自动在页面容器顶部插入一条上下文横幅（编辑器通用）。
     * 找不到容器时静默跳过，不影响原页面初始化。
     * @param {string} anchorId 目标容器 id（横幅插到它前面）
     * @returns {function} unsubscribe
     */
    function autoMount(anchorId) {
        var anchor = document.getElementById(anchorId);
        if (!anchor || !anchor.parentNode) return function () {};
        // ★ 2026-12-05 修复跨页残留：
        //   原实现用固定 id 'lcd-ctx-auto-badge' 全局复用同一个节点。
        //   但本应用是"多页共存的动态 section"（切页只切 display，不销毁旧页），
        //   于是第二个页面 autoMount 时会抓到上一页那个仍在 DOM 里的徽标，
        //   导致徽标留在旧页面里、当前页看不到（实测段码页/组件页 badgeInOwnPage=false）。
        //   改为按锚点作用域查找/创建：只在 anchor 所属页面内复用，绝不跨页。
        var scope = null;
        var n = anchor;
        while (n && n !== document.body) {
            if (n.classList && n.classList.contains('page')) { scope = n; break; }
            n = n.parentNode;
        }
        if (!scope) scope = anchor.parentNode;
        var el = null;
        var existing = scope.querySelectorAll('.lcd-ctx-badge');
        for (var i = 0; i < existing.length; i++) {
            if (existing[i].id === 'lcd-ctx-auto-badge') { el = existing[i]; break; }
        }
        if (!el) {
            el = document.createElement('div');
            el.id = 'lcd-ctx-auto-badge';
            anchor.parentNode.insertBefore(el, anchor);
        }
        // 清掉其他页面遗留的同 id 徽标，避免 id 重复 + 跨页显示
        var stale = document.querySelectorAll('#lcd-ctx-auto-badge');
        for (var k = 0; k < stale.length; k++) {
            if (stale[k] !== el && !scope.contains(stale[k])) {
                if (stale[k].parentNode) stale[k].parentNode.removeChild(stale[k]);
            }
        }
        var un = mountBadge(el);

        // 首次挂载时主动解析当前设备。
        // 注意：各页面 init 的时机不同，DeviceConfigManager 可能还没 ready，
        // 这里轮询等待（最多约 6s），避免横幅长期空白。
        function tryResolve(attempt) {
            try {
                var dm = global.DeviceConfigManager;
                var dev = dm && dm.getCurrentDevice ? dm.getCurrentDevice() : null;
                if (dev) {
                    if (state.deviceId !== dev) resolve(dev, false);
                    if (dm.subscribe && !el._ctxSub) {
                        el._ctxSub = true;
                        dm.subscribe('device-changed', function () {
                            var d = dm.getCurrentDevice();
                            if (d && d !== state.deviceId) resolve(d, false);
                        });
                    }
                    return;
                }
            } catch (e) { /* 忽略 */ }
            if ((attempt || 0) < 20) {
                setTimeout(function () { tryResolve((attempt || 0) + 1); }, 300);
            }
        }
        tryResolve(0);
        return un;
    }

    function current() { return snapshot(); }
    function segments() { return state.segments; }

    global.LcdProjectContext = {
        resolve: resolve,
        current: current,
        onChange: onChange,
        mountBadge: mountBadge,
        autoMount: autoMount,
        renderSegments: renderSegments,
        segments: segments
    };

    console.log('[LcdProjectContext] installed');
})(window);
