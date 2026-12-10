/**
 * DebugMeasurePanel
 * 调试测距实时浮窗面板（解析数据表 + ADC 波形）
 *
 * - 全局单例，DOM 在 body 末尾按需创建
 * - 不与滑台页布局耦合：浮窗 fixed 定位，可拖动、可关闭
 * - 数据来源：device_toolbar `📏 测距一次 / 连续` 或 slipway `测距一次` 调用 `ingestMeasure(r)`
 *
 * 公开方法:
 *   DebugMeasurePanel.toggle()
 *   DebugMeasurePanel.show()
 *   DebugMeasurePanel.hide()
 *   DebugMeasurePanel.ingestMeasure(result)   // 来自 slipway_measure_once 的 result 字段
 *   DebugMeasurePanel.clear()
 */
(function () {
    'use strict';

    console.log('[debug_measure_panel] build v2026-06-05-db-route-1', new Date().toISOString());

    const PANEL_ID = 'debug-measure-overlay';
    const MAX_POINTS = 200;
    const STORAGE_POS_KEY = 'debug_measure_panel_pos_v2';
    const STORAGE_VISIBLE_KEY = 'debug_measure_panel_visible';
    const STORAGE_STATE_KEY = 'debug_measure_panel_state_v1';
    const STORAGE_HISTORY_PAGE_SIZE_KEY = 'debug_measure_panel_history_page_size_v1';
    const STORAGE_RECORD_ENABLED_KEY = 'debug_measure_panel_record_enabled_v1';
    const STORAGE_SESSION_LABEL_KEY = 'debug_measure_panel_session_label_v1';
    const STORAGE_AAEE_BIAS_KEY = 'debug_measure_panel_aaee_bias_v1';

    const ANOMALY_LABEL = {
        ok: 'OK', normal: '正常', early_stop: '早退', weak: '弱',
        no_target: '无目标', drift: '漂移', saturate: '饱和', sparse: '稀疏',
        seg_limit: '累满', noise_only: '底噪', out_of_range: '量程外',
        uncal_zero: '未校准0', fail: '失败',
    };
    const ANOMALY_COLOR = {
        ok: 'transparent', normal: 'transparent', early_stop: 'rgba(0,255,136,0.06)',
        weak: 'rgba(255,220,0,0.10)',
        no_target: 'rgba(150,150,150,0.10)',
        drift: 'rgba(255,140,40,0.14)',
        saturate: 'rgba(255,80,80,0.18)',
        seg_limit: 'rgba(255,220,0,0.10)',
        noise_only: 'rgba(150,150,150,0.10)',
        out_of_range: 'rgba(120,120,120,0.10)',
        uncal_zero: 'rgba(120,120,120,0.10)',
        fail: 'rgba(255,80,80,0.20)',
        sparse: 'transparent',
    };

    const DebugMeasurePanel = {
        _points: [],
        _waveCache: new Map(),
        _activeIndex: -1,
        _chart: null,
        _root: null,
        _visible: false,
        _drag: null,
        // 项目 / 会话状态 (从后端 RPC 同步)
        _activeSession: null,            // {id, project_name, started_at, ...}
        _recentProjects: [],             // string[]
        // 历史模式: 关闭=实时 ingestMeasure, 开启=按筛选条件查 DB
        _historyMode: false,
        _historyPoints: [],              // 历史模式下的行 (来自 DB query)
        _historyTotal: 0,
        _historyOffset: 0,
        _historyPageSize: 100,
        _historyLoadSeq: 0,
        _historyLoading: false,
        _historyLoadTimer: null,
        _historyPendingOffset: null,
        _sessionFollowTimer: null,
        _historyAlgoBusy: false,
        _historyAlgoStatus: '',
        /* 同一记录的波形只允许一个在途请求，避免快速点选时重复读取和反复绘图。 */
        _waveLoadPromises: new Map(),
        // 筛选条件 (历史模式 + 实时模式都支持)
        _filter: {},                     // {anomaly:'normal,weak', dist_min, ...}
        _filterOpen: false,
        _syncAlgoTrace: true,
        _viewportUserLocked: false,
        _chartTab: 'single',
        _funcTab: 'fast_range',
        _funcStatus: {},
        _recordEnabled: false,
        _sessionLabelDraft: null,
        _recentIngestKeys: new Map(),
        _rangeLoopTimer: null,
        _rangeLoopStats: null,
        _rangeInFlight: false,
        _snapshotLoopTimer: null,
        _snapshotLoopStats: null,
        _snapshotLoopFunction: 'legacy_wave',
        _aaeeForceStage: 2,
        /* 手动偏压只保留在当前页面会话，避免刷新后继续使用旧温度点的PWM。 */
                 /* 手动偏压按设备缓存；实测值缓存为“上次读取”，刷新后仍需重新读硬件确认。 */
         _aaeeManualBias: {
            0: { enabled: false, apd: 0, ld: 0 },
            1: { enabled: false, apd: 0, ld: 0 },
            2: { enabled: false, apd: 0, ld: 0 },
        },
        _aaeeObservedBias: {},
        _snapshotInFlight: false,
        _accumEnabled: false,
        _accumSelectedKeys: new Set(),
        _accumMode: 'manual',
        _accumAutoRecentCount: 5,
        _restoredAnchorDbId: null,
        _distanceNoteSyncMap: new Map(),

        _parseDistancePointFromNote(note) {
            const text = String(note || '').trim();
            if (!text) return null;
            const m = text.match(/(?:^|\|\s*)距离\s*[:：]\s*(-?\d+(?:\.\d+)?)\s*mm(?:\s*\||$)/i);
            if (!m) return null;
            const v = Number(m[1]);
            return Number.isFinite(v) ? v : null;
        },

        _stripDistancePointFromNote(note) {
            const text = String(note || '').trim();
            if (!text) return '';
            return text
                .replace(/(?:^|\|\s*)距离\s*[:：]\s*-?\d+(?:\.\d+)?\s*mm(?=\s*\||$)/ig, '')
                .replace(/^\s*\|\s*|\s*\|\s*$/g, '')
                .replace(/\s*\|\s*\|\s*/g, ' | ')
                .trim();
        },

        _formatDistancePointNote(positionMm) {
            const n = Number(positionMm);
            return Number.isFinite(n) ? `距离: ${n.toFixed(3)} mm` : '';
        },

        _mergeDistancePointNote(note, positionMm) {
            const prefix = this._formatDistancePointNote(positionMm);
            const rest = this._stripDistancePointFromNote(note);
            if (!prefix) return rest;
            return rest ? `${prefix} | ${rest}` : prefix;
        },

        _fmtDistancePointMm(positionMm) {
            const n = Number(positionMm);
            return Number.isFinite(n) ? n.toFixed(3) : '--';
        },

        _extractDistancePointMm(pointLike) {
            if (!pointLike || typeof pointLike !== 'object') return null;
            const direct = Number(pointLike.position_mm);
            if (Number.isFinite(direct)) return direct;
            return this._parseDistancePointFromNote(pointLike.note);
        },

        _currentSlipwayPositionMm() {
            try {
                const n = Number(window.SlipwayPage && window.SlipwayPage.slipwayPos);
                return Number.isFinite(n) ? n : null;
            } catch (e) {
                return null;
            }
        },

        _syncDistancePointToDb(point) {
            try {
                if (!point || !point.db_id) return;
                const positionMm = this._extractDistancePointMm(point);
                if (!Number.isFinite(positionMm)) return;
                const mergedNote = this._mergeDistancePointNote(point.note, positionMm);
                const cacheKey = `${point.db_id}|${mergedNote}`;
                if (this._distanceNoteSyncMap.get(point.db_id) === cacheKey) return;
                this._distanceNoteSyncMap.set(point.db_id, cacheKey);
                API.call('debug_db_update', point.db_id, { note: mergedNote }).then((r) => {
                    if (!r || !r.success) {
                        this._distanceNoteSyncMap.delete(point.db_id);
                        return;
                    }
                    point.note = mergedNote;
                    point.position_mm = positionMm;
                }).catch(() => {
                    this._distanceNoteSyncMap.delete(point.db_id);
                });
            } catch (e) {}
        },

        // ==================== DOM ====================

        _ensureDom() {
            if (this._root && document.body.contains(this._root)) return this._root;
            const root = document.createElement('div');
            root.id = PANEL_ID;
            root.className = 'debug-measure-overlay';
            // 使浮窗使用 flex column 布局, 使表格能按面板高度自适应
            root.style.cssText = [
                'position:fixed', 'z-index:1900', 'display:none',
                'left:8px', 'right:auto', 'top:86px',
                'width:720px', 'height:calc(100vh - 102px)',
                'max-height:calc(100vh - 102px)', 'max-width:calc(100vw - 24px)',
                'min-width:460px', 'min-height:340px',
                'resize:both',
                'background:rgba(15,18,24,0.96)',
                'border:1px solid rgba(0,212,255,0.35)',
                'border-radius:10px',
                'box-shadow:0 12px 36px rgba(0,0,0,0.55)',
                'color:#e6f0ff',
                'font-size:12px',
                'overflow:hidden',
                'display:none',
                'flex-direction:column'
            ].join(';');

            root.innerHTML = `
                <div class="dmp-head" style="display:flex; align-items:center; gap:8px; padding:8px 10px; cursor:move; background:rgba(0,212,255,0.08); border-bottom:1px solid rgba(0,212,255,0.25); flex-wrap:wrap;">
                    <span style="font-weight:600;">🧪 调试测距实时</span>
                    <span id="dmp-stats" style="margin-left:8px; opacity:.85;">--</span>
                    <span style="margin-left:auto; display:flex; gap:6px; align-items:center;">
                        <button class="dmp-btn" data-act="toggle-filter" id="dmp-filter-btn" title="展开/收起筛选条件">🔍 筛选</button>
                        <button class="dmp-btn" data-act="toggle-history" id="dmp-history-btn" title="切换 实时/历史 数据模式">📜 历史</button>
                        <button class="dmp-btn" data-act="export" id="dmp-export-btn" title="导出当前筛选结果">📥 导出</button>
                        <button class="dmp-btn" data-act="reset-layout" title="恢复左右同屏布局">布局</button>
                        <button class="dmp-btn" data-act="follow" id="dmp-follow-btn" title="开启后, 每次新测距自动放大到回波峰值区域 (跳过 trigger 同步标记)">🔒 跟峰</button>
                        <button class="dmp-btn" data-act="clear" title="清空显示 (不删数据库)">🗑 清空</button>
                        <button class="dmp-btn" data-act="hide" title="隐藏面板（不会停止连续测距）">×</button>
                    </span>
                </div>
                <div id="dmp-session-bar" style="display:flex; align-items:center; gap:6px; padding:4px 10px; background:rgba(0,212,255,0.04); border-bottom:1px solid rgba(0,212,255,0.12); font-size:11px; white-space:nowrap; overflow:hidden;">
                    <span style="opacity:.7; flex-shrink:0;">📁</span>
                    <input id="dmp-project-input" list="dmp-project-list" placeholder="项目名" style="width:140px; flex-shrink:0;">
                    <datalist id="dmp-project-list"></datalist>
                    <select id="dmp-session-category" title="采集分类: 验证/训练优先读取这个标签" style="width:78px; flex-shrink:0;">
                        <option value="target">目标</option>
                        <option value="air">对空</option>
                        <option value="cover">倒扣</option>
                        <option value="slipway">滑台</option>
                        <option value="baseline">基线</option>
                        <option value="explore">探索</option>
                        <option value="unknown">未标</option>
                    </select>
                    <select id="dmp-session-expected" title="期望结果: accept=应该出距离, reject=应该不乱显" style="width:74px; flex-shrink:0;">
                        <option value="accept">accept</option>
                        <option value="reject">reject</option>
                        <option value="mixed">mixed</option>
                    </select>
                    <select id="dmp-session-trial-mode" title="采集方式/验证模式" style="width:104px; flex-shrink:0;">
                        <option value="accum_sweep">强制100</option>
                        <option value="single_shot">全流程/单帧</option>
                        <option value="accum_mixed">随机累加</option>
                        <option value="auto">自动</option>
                    </select>
                    <input id="dmp-session-target-mm" type="number" placeholder="目标mm" title="真实目标距离, 对空/倒扣可空" style="width:78px; flex-shrink:0;">
                    <button class="dmp-btn" data-act="session-start" id="dmp-session-start-btn" style="flex-shrink:0;">▶</button>
                    <button class="dmp-btn" data-act="session-end" id="dmp-session-end-btn" style="display:none; flex-shrink:0;">⏹</button>
                    <button class="dmp-btn" data-act="session-rename" id="dmp-session-rename-btn" title="修改当前会话名称" style="display:none; flex-shrink:0;">改名</button>
                    <button class="dmp-btn" data-act="session-list" title="会话列表" style="flex-shrink:0;">📂</button>
                    <span id="dmp-session-status" style="opacity:.85; flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis;">未开始会话</span>
                    <span id="dmp-anomaly-stats" style="opacity:.85; flex-shrink:0;"></span>
                </div>
                <div id="dmp-filter-bar" style="display:none; padding:4px 10px; background:rgba(255,255,255,0.02); border-bottom:1px solid rgba(255,255,255,0.06); font-size:11px;">
                    <div style="display:flex; flex-wrap:wrap; gap:8px; align-items:center;">
                        <label>范围:
                            <select id="dmp-flt-range">
                                <option value="">全部</option>
                                <option value="today">今天</option>
                                <option value="1h">近 1h</option>
                                <option value="10m">近 10min</option>
                            </select>
                        </label>
                        <label>异常:
                            <select id="dmp-flt-anomaly" multiple size="1" style="width:120px;">
                                <option value="ok">OK</option>
                                <option value="normal">normal</option>
                                <option value="early_stop">early_stop</option>
                                <option value="weak">weak</option>
                                <option value="no_target">no_target</option>
                                <option value="drift">drift</option>
                                <option value="saturate">saturate</option>
                                <option value="seg_limit">seg_limit</option>
                                <option value="out_of_range">out_of_range</option>
                                <option value="fail">fail</option>
                            </select>
                        </label>
                        <label>距离:
                            <input id="dmp-flt-dist-min" type="number" placeholder="min" style="width:64px;">
                            ~
                            <input id="dmp-flt-dist-max" type="number" placeholder="max" style="width:64px;">
                        </label>
                        <label>幅值:
                            <input id="dmp-flt-amp-min" type="number" placeholder="min" style="width:64px;">
                            ~
                            <input id="dmp-flt-amp-max" type="number" placeholder="max" style="width:64px;">
                        </label>
                        <label>ID:
                            <input id="dmp-flt-id-min" type="number" placeholder="min" style="width:64px;">
                            ~
                            <input id="dmp-flt-id-max" type="number" placeholder="max" style="width:64px;">
                        </label>
                        <label>设备ID:
                            <input id="dmp-flt-mcu-uid" type="text" placeholder="UID/未分类" style="width:92px;">
                        </label>
                        <label>机型:
                            <input id="dmp-flt-device-model" type="text" placeholder="机型/未分类" style="width:110px;">
                        </label>
                        <label>关键字:
                            <input id="dmp-flt-kw" type="text" placeholder="备注/tag" style="width:100px;">
                        </label>
                        <button class="dmp-btn" data-act="filter-apply">应用</button>
                        <button class="dmp-btn" data-act="filter-reset">重置</button>
                        <span id="dmp-filter-info" style="margin-left:auto; opacity:.7;"></span>
                    </div>
                </div>
                <div id="dmp-func-tabs" style="padding:4px 10px; background:rgba(255,255,255,0.02); border-bottom:1px solid rgba(255,255,255,0.06); display:flex; gap:4px;">
                    <button class="dmp-tab-btn active" data-act="func-tab" data-func-tab="fast_range" title="快速测距：先验证算法输出距离/稳定性/速度">快速测距</button>
                    <button class="dmp-tab-btn" data-act="func-tab" data-func-tab="range_snapshot" title="测距+采集波形：正常测距结束后回传本次现场">测距+采波形</button>
                    <button class="dmp-tab-btn" data-act="func-tab" data-func-tab="slipway" title="滑台测试：每个滑台测点一条测距记录">滑台测试</button>
                    <button class="dmp-tab-btn" data-act="func-tab" data-func-tab="slipway_aaee" title="滑台 AAEE 强制阶段：S0/S1/S2 完整波形记录">滑台AAEE</button>
                </div>
                <div id="dmp-func-controls" style="padding:6px 10px; background:rgba(0,0,0,0.12); border-bottom:1px solid rgba(255,255,255,0.06);"></div>
                <div style="padding:8px 10px; display:flex; flex-direction:column; gap:8px; flex:1; min-height:0;">
                    <div id="dmp-history-pager" class="dmp-history-pager" style="display:none;"></div>
                    <div id="dmp-table-wrap" style="min-height:120px; overflow:auto; border:1px solid rgba(255,255,255,0.06); border-radius:6px; flex:1 1 auto;"></div>
                    <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                        <span id="dmp-chart-title" style="font-weight:600;">📈 快速测距趋势</span>
                        <div class="dmp-tabs">
                            <button class="dmp-tab-btn active" data-act="tab-single">单波形</button>
                            <button class="dmp-tab-btn" data-act="tab-accum">累加分析</button>
                        </div>
                        <span id="dmp-accum-status" style="margin-left:auto; opacity:.72; font-size:11px;">单波形模式</span>
                    </div>
                    <div id="dmp-wave-tab-single" class="dmp-tab-panel active" style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                        <span style="opacity:.7;">起点</span>
                        <input id="dmp-wave-start" type="number" value="0" min="0" style="width:72px;">
                        <span style="opacity:.7;">终点</span>
                        <input id="dmp-wave-end" type="number" value="1000" min="1" style="width:72px;">
                        <button class="dmp-btn" data-act="zoom-peak" title="放大到 max(ADC) 附近 ±80 点">🔍 放大峰值</button>
                        <button class="dmp-btn" data-act="zoom-front" title="放大到协议 front 附近 ±80 点">🎯 放大前沿</button>
                        <button class="dmp-btn" data-act="zoom-reset" title="恢复全幅">↺ 重置</button>
                        <span style="margin-left:auto; opacity:.62; font-size:11px;">滚轮缩放 · 拖动平移 · Shift+拖 框选 · 双击复位</span>
                    </div>
                    <div id="dmp-wave-tab-accum" class="dmp-tab-panel" style="display:none; align-items:center; gap:8px; flex-wrap:wrap;">
                        <label style="display:flex; align-items:center; gap:5px;">
                            <input id="dmp-accum-enable" type="checkbox">
                            <span>启用累加</span>
                        </label>
                        <label style="display:flex; align-items:center; gap:5px;">
                            <span style="opacity:.78;">方式</span>
                            <select id="dmp-accum-mode" style="width:86px;">
                                <option value="manual">手动勾选</option>
                                <option value="auto">自动最近</option>
                            </select>
                        </label>
                        <label style="display:flex; align-items:center; gap:5px;">
                            <span style="opacity:.78;">条数</span>
                            <input id="dmp-accum-auto-count" type="number" min="1" max="500" step="1" value="5" list="dmp-accum-count-options" style="width:72px;">
                            <datalist id="dmp-accum-count-options">
                                <option value="2"></option>
                                <option value="3"></option>
                                <option value="4"></option>
                                <option value="5"></option>
                                <option value="6"></option>
                                <option value="8"></option>
                                <option value="10"></option>
                                <option value="20"></option>
                                <option value="50"></option>
                                <option value="100"></option>
                            </datalist>
                        </label>
                        <button class="dmp-btn" data-act="accum-clear">清空勾选</button>
                        <span id="dmp-accum-meta" style="opacity:.78;">请在表格里勾选要累加的记录</span>
                        <span style="margin-left:auto; opacity:.62; font-size:11px;">淡色=成员波形 · 亮色=累加结果</span>
                    </div>
                    <div style="position:relative;">
                        <canvas id="dmp-wave-chart" style="display:block; width:100%; height:190px; background:rgba(0,212,255,0.04); border-radius:6px; cursor:crosshair;"></canvas>
                    </div>
                    <div id="dmp-fields-legend" style="font-size:11px; opacity:.7; line-height:1.6;">
                        协议字段：<b>cal_dist</b> 校准距离 · <b>thr</b>（AA BB 22 当前固件沿用旧槽位，实测更接近未校准距离）/ <b>uncal_dist</b>（旧协议） · <b>pulse_width</b> 脉冲宽度 · <b>stage</b> 阶段 · <b>front_x10</b> 前沿×10（绿色虚线）· <b>front_dist</b> 前沿物理对齐距离 · <b>peak_x10</b> 峰值精修×10（蓝色虚线）· <b>peak_dist</b> 峰值物理对齐距离 ·
                        上位机派生：<b>amplitude/peak</b> ADC 最大值/位置（红点）· <b>baseline</b> 底噪（橙色虚线）· <b>quality</b> (peak−baseline)/peak
                    </div>
                </div>
            `;
            document.body.appendChild(root);
            this._root = root;
            this._applyDefaultLayout();
            this._injectStyles();
            this._bindHeader(root);
            this._bindButtons(root);
            this._bindDeviceHubStatus();
            this._restorePosition();
            this._restoreUiState();
            this._renderFuncControls();
            this._renderTable();
            return root;
        },

                _aaeeBiasDeviceKey() {
            try {
                return String(this._currentDeviceId() || 'default').trim() || 'default';
            } catch (e) {
                return 'default';
            }
        },

        _persistAaeeBiasState() {
            try {
                const raw = localStorage.getItem(STORAGE_AAEE_BIAS_KEY);
                const state = raw ? JSON.parse(raw) : {};
                const devices = state && state.devices && typeof state.devices === 'object' ? state.devices : {};
                devices[this._aaeeBiasDeviceKey()] = {
                    manual: this._aaeeManualBias,
                    observed: this._aaeeObservedBias,
                    saved_at: Date.now(),
                };
                localStorage.setItem(STORAGE_AAEE_BIAS_KEY, JSON.stringify({ version: 1, devices }));
            } catch (e) {}
        },

        _restoreAaeeBiasState() {
            try {
                const raw = localStorage.getItem(STORAGE_AAEE_BIAS_KEY);
                if (!raw) return;
                const state = JSON.parse(raw);
                const saved = state && state.devices && state.devices[this._aaeeBiasDeviceKey()];
                if (!saved || typeof saved !== 'object') return;
                const clamp = (value) => Math.max(0, Math.min(479, Number(value) || 0));
                [0, 1, 2].forEach((stage) => {
                    const item = saved.manual && saved.manual[stage] || {};
                    this._aaeeManualBias[stage] = {
                        enabled: !!item.enabled,
                        apd: clamp(item.apd),
                        ld: clamp(item.ld),
                    };
                });
                this._aaeeObservedBias = {};
                [0, 1, 2].forEach((stage) => {
                    const item = saved.observed && saved.observed[stage];
                    if (item && typeof item === 'object') {
                        this._aaeeObservedBias[stage] = { ...item, cached: true, apply_confirmed: false };
                    }
                });
            } catch (e) {}
        },

        _persistUiState() {
            try {
                const pts = this._historyMode ? this._historyPoints : this._points;
                const point = (this._activeIndex >= 0 && this._activeIndex < pts.length) ? pts[this._activeIndex] : null;
                const manualSelectedDbIds = Array.from(this._accumSelectedKeys)
                    .map((key) => {
                        const m = /^db:(\d+)$/.exec(String(key || ''));
                        return m ? Number(m[1]) : null;
                    })
                    .filter((v) => Number.isFinite(v) && v > 0);
                localStorage.setItem(STORAGE_STATE_KEY, JSON.stringify({
                    chartTab: this._chartTab,
                    funcTab: this._funcTab,
                    aaeeForceStage: this._aaeeForceStage,
                    accumEnabled: !!this._accumEnabled,
                    accumMode: this._accumMode,
                    accumAutoRecentCount: this._accumAutoRecentCount,
                    activeDbId: point && Number.isFinite(Number(point.db_id)) ? Number(point.db_id) : null,
                    manualSelectedDbIds,
                }));
            } catch (e) {}
        },

        _restoreUiState() {
             this._restoreAaeeBiasState();
            try {
                const raw = localStorage.getItem(STORAGE_STATE_KEY);
                if (!raw) return;
                const state = JSON.parse(raw);
                if (!state || typeof state !== 'object') return;
                this._chartTab = (state.chartTab === 'accum') ? 'accum' : 'single';
                this._funcTab = this._normalizeFuncTab(state.funcTab || this._funcTab);
                this._aaeeForceStage = this._normalizeAaeeForceStage(state.aaeeForceStage);
                this._accumEnabled = !!state.accumEnabled;
                this._accumMode = (state.accumMode === 'auto') ? 'auto' : 'manual';
                const n = Number(state.accumAutoRecentCount);
                this._accumAutoRecentCount = Number.isFinite(n) && n > 0 ? Math.round(n) : 5;
                this._restoredAnchorDbId = Number.isFinite(Number(state.activeDbId)) ? Number(state.activeDbId) : null;
                this._accumSelectedKeys.clear();
                const ids = Array.isArray(state.manualSelectedDbIds) ? state.manualSelectedDbIds : [];
                ids.forEach((id) => {
                const nId = Number(id);
                if (Number.isFinite(nId) && nId > 0) this._accumSelectedKeys.add(`db:${nId}`);
                });
            } catch (e) {}
            try {
                this._recordEnabled = localStorage.getItem(STORAGE_RECORD_ENABLED_KEY) === '1';
            } catch (e) {}
            try {
                this._historyPageSize = this._normalizeHistoryPageSize(localStorage.getItem(STORAGE_HISTORY_PAGE_SIZE_KEY));
            } catch (e) {}
        },

        _injectStyles() {
            if (document.getElementById('dmp-style')) return;
            const s = document.createElement('style');
            s.id = 'dmp-style';
            s.textContent = `
                #${PANEL_ID} .dmp-btn {
                    padding:3px 8px; font-size:12px; border-radius:4px;
                    border:1px solid rgba(0,212,255,0.4); background:rgba(0,212,255,0.08);
                    color:#e6f0ff; cursor:pointer;
                }
                #${PANEL_ID} .dmp-btn:hover { background:rgba(0,212,255,0.18); }
                #${PANEL_ID} .dmp-btn:disabled,
                #${PANEL_ID} .dmp-tab-btn:disabled {
                    opacity:.38; cursor:not-allowed; background:rgba(255,255,255,0.035);
                    border-color:rgba(255,255,255,0.12);
                }
                #${PANEL_ID} .dmp-btn:disabled:hover,
                #${PANEL_ID} .dmp-tab-btn:disabled:hover { background:rgba(255,255,255,0.035); }
                #${PANEL_ID} .dmp-btn.dmp-danger {
                    border-color:rgba(248,113,113,0.70); background:rgba(248,113,113,0.16);
                }
                #${PANEL_ID} input[type=number] {
                    background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.12);
                    color:#e6f0ff; padding:2px 6px; border-radius:4px;
                }
                #${PANEL_ID} table { width:100%; border-collapse:collapse; }
                #${PANEL_ID} thead th {
                    position:sticky; top:0; background:rgba(0,0,0,0.55);
                    text-align:left; padding:4px 6px; font-weight:600;
                    border-bottom:1px solid rgba(255,255,255,0.08);
                }
                #${PANEL_ID} table.dmp-slip-table .dmp-slip-freeze {
                    position:sticky; background:rgba(15,18,24,0.98);
                    min-width:82px; width:82px; box-shadow:1px 0 0 rgba(0,212,255,0.18);
                }
                #${PANEL_ID} table.dmp-slip-table th.dmp-slip-freeze {
                    top:0; z-index:8; background:rgba(0,20,28,0.98);
                }
                #${PANEL_ID} table.dmp-slip-table td.dmp-slip-freeze { z-index:4; }
                #${PANEL_ID} table.dmp-slip-table .dmp-slip-freeze-1 { left:0; }
                #${PANEL_ID} table.dmp-slip-table .dmp-slip-freeze-2 { left:82px; }
                #${PANEL_ID} table.dmp-slip-table .dmp-slip-freeze-3 { left:164px; }
                #${PANEL_ID} table.dmp-slip-table .dmp-slip-freeze-4 { left:246px; }
                #${PANEL_ID} tbody td {
                    padding:2px 6px; border-bottom:1px solid rgba(255,255,255,0.04);
                    white-space:nowrap; height:28px; max-height:28px; line-height:14px;
                    overflow:hidden; vertical-align:middle;
                }
                #${PANEL_ID} tbody tr {
                    cursor:pointer; height:28px; max-height:28px;
                    /* 性能: 跳过视口外行的布局/绘制, 长列表(数百行)滚动不卡.
                     * 行高固定 28px, intrinsic-size 让滚动条尺寸保持准确. */
                    content-visibility:auto;
                    contain-intrinsic-size:28px;
                }
                #${PANEL_ID} tbody tr:hover { background:rgba(0,212,255,0.06); }
                #${PANEL_ID} tbody tr.active { box-shadow: inset 0 0 0 2px rgba(0,255,136,0.45); }
                #${PANEL_ID} select, #${PANEL_ID} input[type=text] {
                    background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.12);
                    color:#e6f0ff; padding:2px 6px; border-radius:4px;
                }
                #${PANEL_ID} textarea {
                    background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.12);
                    color:#e6f0ff; padding:4px 6px; border-radius:4px;
                }
                #${PANEL_ID} .dmp-func-row {
                    display:flex; align-items:center; gap:7px; flex-wrap:nowrap; min-height:26px;
                }
                #${PANEL_ID} .dmp-func-row > * { flex-shrink:0; }
                #${PANEL_ID} .dmp-func-row + .dmp-func-row { margin-top:6px; }
                #${PANEL_ID} .dmp-func-label { opacity:.72; }
                #${PANEL_ID} .dmp-func-status {
                    margin-left:auto; opacity:.82; font-family:Consolas, monospace;
                    overflow:hidden; text-overflow:ellipsis; white-space:nowrap; max-width:260px;
                    min-width:0; flex:1 1 auto; text-align:right;
                }
                #${PANEL_ID} .dmp-aaee-row {
                    flex-wrap:wrap; row-gap:4px; align-content:center;
                }
                #${PANEL_ID} .dmp-aaee-row .dmp-func-status {
                    flex:1 1 220px; min-width:180px;
                }
                #${PANEL_ID} .dmp-func-card {
                    border:1px solid rgba(255,255,255,0.08); border-radius:6px;
                    padding:6px 8px; background:rgba(255,255,255,0.025);
                }
                #${PANEL_ID} .dmp-anomaly-pill {
                    display:inline-block; padding:1px 6px; border-radius:8px;
                    font-size:10px; font-weight:600;
                    background:rgba(255,255,255,0.10);
                }
                #${PANEL_ID} .dmp-row-btn {
                    padding:1px 5px; font-size:11px; border-radius:3px;
                    border:1px solid rgba(0,212,255,0.3); background:transparent;
                    color:#e6f0ff; cursor:pointer;
                }
                #${PANEL_ID} .dmp-row-btn:hover { background:rgba(0,212,255,0.15); }
                #${PANEL_ID} .dmp-row-btn:disabled {
                    opacity:.42; cursor:not-allowed; background:transparent;
                }
                #${PANEL_ID} .dmp-history-pager {
                    display:flex; align-items:center; gap:6px; flex-wrap:wrap;
                    padding:5px 7px; min-height:28px;
                    border:1px solid rgba(0,212,255,0.16); border-radius:6px;
                    background:rgba(0,212,255,0.055);
                    color:#dcecff; font-size:11px;
                    flex:0 0 auto;
                }
                #${PANEL_ID} .dmp-history-pager .dmp-history-meta {
                    font-family:Consolas, monospace; color:#8fdcff; font-weight:600;
                    white-space:nowrap;
                }
                #${PANEL_ID} .dmp-history-pager .dmp-history-loading {
                    color:#ffd24a; font-family:Consolas, monospace;
                }
                #${PANEL_ID} .dmp-history-pager .dmp-history-spacer { flex:1 1 auto; min-width:8px; }
                #${PANEL_ID} .dmp-history-pager input[type=number] { width:54px; }
                #${PANEL_ID} .dmp-history-pager select { width:64px; }
                #${PANEL_ID} .dmp-status-cell {
                    display:flex; flex-direction:column; justify-content:center;
                    min-height:24px; max-height:24px; overflow:hidden;
                }
                #${PANEL_ID} .dmp-cell-main { line-height:13px; height:13px; overflow:hidden; }
                #${PANEL_ID} .dmp-cell-algo {
                    margin-top:1px; color:#55b7ff; font-size:10px; line-height:10px;
                    height:10px; max-height:10px; overflow:hidden;
                    font-family:Consolas, monospace; white-space:nowrap;
                }
                #${PANEL_ID} .dmp-cell-algo.bad { color:#ff8a80; }
                #${PANEL_ID} .dmp-algo-score {
                    color:#ffd166; margin-left:4px; font-weight:700;
                }
                #${PANEL_ID} .dmp-algo-signal {
                    color:rgba(210,235,255,0.78); margin-left:4px;
                }
                #${PANEL_ID} .dmp-cell-delta { color:#ffd166; margin-left:4px; }
                #${PANEL_ID} .dmp-cell-delta.bad { color:#ff8a80; font-weight:700; }
                #${PANEL_ID} .dmp-tabs {
                    display:flex; align-items:center; gap:4px; padding:2px;
                    border:1px solid rgba(255,255,255,0.10); border-radius:7px;
                    background:rgba(255,255,255,0.03);
                }
                #${PANEL_ID} .dmp-tab-btn {
                    padding:3px 9px; font-size:12px; border-radius:5px;
                    border:1px solid transparent; background:transparent; color:#dce8ff; cursor:pointer;
                }
                #${PANEL_ID} .dmp-tab-btn.active {
                    background:rgba(0,212,255,0.16);
                    border-color:rgba(0,212,255,0.32);
                }
                .dmp-modal-bg {
                    position:fixed; inset:0; background:rgba(0,0,0,0.55); z-index:2100;
                    display:flex; align-items:center; justify-content:center;
                }
                .dmp-modal {
                    background:#1a2030; color:#e6f0ff; border:1px solid rgba(0,212,255,0.4);
                    border-radius:8px; min-width:380px; max-width:520px;
                    padding:14px 16px; font-size:13px;
                }
                .dmp-modal h3 { margin:0 0 8px; font-size:14px; color:#67d8ff; }
                .dmp-modal textarea {
                    width:100%; height:80px; resize:vertical;
                    background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.14);
                    color:#e6f0ff; padding:6px 8px; border-radius:4px; font-family:inherit;
                }
                .dmp-modal .row { display:flex; gap:8px; align-items:center; margin-top:8px; }
                .dmp-modal.dmp-aaee-modal {
                    width:min(760px, calc(100vw - 32px)); max-width:none; min-width:0;
                    max-height:calc(100vh - 32px); overflow:auto; box-sizing:border-box;
                }
                .dmp-aaee-modal .row { flex-wrap:wrap; }
                .dmp-aaee-modal .dmp-btn {
                    padding:3px 8px; font-size:12px; border-radius:4px;
                    border:1px solid rgba(0,212,255,0.4); background:rgba(0,212,255,0.08);
                    color:#e6f0ff; cursor:pointer; white-space:nowrap;
                }
                .dmp-aaee-modal .dmp-btn:hover { background:rgba(0,212,255,0.18); }
                .dmp-aaee-modal .dmp-btn:disabled { opacity:.4; cursor:not-allowed; }
                .dmp-aaee-modal input[type=number] {
                    width:74px; box-sizing:border-box; padding:3px 6px; border-radius:4px;
                    border:1px solid rgba(255,255,255,0.16); background:rgba(255,255,255,0.06);
                    color:#e6f0ff;
                }
                .dmp-aaee-modal table { width:100%; min-width:700px; border-collapse:collapse; }
                .dmp-aaee-modal th, .dmp-aaee-modal td {
                    padding:6px 7px; border-bottom:1px solid rgba(255,255,255,0.08);
                    text-align:left; vertical-align:middle; white-space:nowrap;
                }
                .dmp-aaee-modal th { color:#9edfff; background:#1a2030; }
                @media (max-width:700px) {
                    .dmp-modal.dmp-aaee-modal { width:calc(100vw - 16px); padding:10px; }
                }
                /* 会话/记录选中态: 整行染色 + 左侧绿条 + 字加亮 */
                .dmp-modal table tr { transition: background-color .12s; }
                .dmp-modal table tr:has(.dmp-session-chk:checked),
                .dmp-modal table tr:has(input[type="checkbox"]:checked) {
                    background: rgba(56, 217, 150, .14);
                    box-shadow: inset 4px 0 0 #38d996;
                }
                .dmp-modal table tr:has(.dmp-session-chk:checked) td,
                .dmp-modal table tr:has(input[type="checkbox"]:checked) td {
                    color: #d8f5e8;
                }
                .dmp-modal table tr:has(.dmp-session-chk:checked) td:first-child,
                .dmp-modal table tr:has(input[type="checkbox"]:checked) td:first-child {
                    padding-left: 12px;
                }
                .dmp-modal .dmp-session-chk,
                .dmp-modal input[type="checkbox"] {
                    width: 15px; height: 15px;
                    accent-color: #38d996;
                    cursor: pointer;
                }
                /* 类别 chip + 下拉(紧凑) */
                .dmp-cat-chip {
                    display: inline-block;
                    padding: 1px 6px;
                    border-radius: 3px;
                    font-size: 11px;
                    font-weight: 700;
                    white-space: nowrap;
                }
                .dmp-cat-select {
                    background: rgba(0,0,0,.32);
                    color: inherit;
                    border: 1px solid rgba(255,255,255,.16);
                    border-radius: 3px;
                    padding: 1px 4px;
                    font-size: 10px;
                    height: 20px;
                    cursor: pointer;
                }
                .dmp-cat-select:hover { border-color: rgba(56,217,150,.5); }
                .dmp-cat-select:focus { outline: 1px solid rgba(56,217,150,.6); }
                #${PANEL_ID} #dmp-session-bar select,
                #${PANEL_ID} #dmp-session-bar input[type="number"] {
                    background: rgba(0,0,0,.32);
                    color: #dce8ff;
                    border: 1px solid rgba(0,212,255,.22);
                    border-radius: 4px;
                    height: 24px;
                    padding: 1px 5px;
                    font-size: 11px;
                }
                #${PANEL_ID} #dmp-session-bar select:disabled,
                #${PANEL_ID} #dmp-session-bar input[type="number"]:disabled {
                    opacity: .72;
                }
            `;
            document.head.appendChild(s);
        },

        _bindHeader(root) {
            const head = root.querySelector('.dmp-head');
            if (!head) return;
            head.addEventListener('mousedown', (e) => {
                if (e.target && e.target.matches('button, input, select')) return;
                this._drag = {
                    startX: e.clientX,
                    startY: e.clientY,
                    rectLeft: root.offsetLeft,
                    rectTop: root.offsetTop
                };
                document.addEventListener('mousemove', this._onDragMove);
                document.addEventListener('mouseup', this._onDragUp);
                e.preventDefault();
            });
        },

        _onDragMove: function (e) {
            const self = window.DebugMeasurePanel;
            if (!self || !self._drag || !self._root) return;
            const dx = e.clientX - self._drag.startX;
            const dy = e.clientY - self._drag.startY;
            const left = Math.max(0, self._drag.rectLeft + dx);
            const top = Math.max(0, self._drag.rectTop + dy);
            self._root.style.left = left + 'px';
            self._root.style.top = top + 'px';
            self._root.style.right = 'auto';
        },

        _onDragUp: function () {
            const self = window.DebugMeasurePanel;
            if (!self) return;
            self._drag = null;
            document.removeEventListener('mousemove', self._onDragMove);
            document.removeEventListener('mouseup', self._onDragUp);
            try {
                localStorage.setItem(STORAGE_POS_KEY, JSON.stringify({
                    left: self._root.style.left,
                    top: self._root.style.top
                }));
            } catch (e) {}
        },

        _applyDefaultLayout() {
            if (!this._root) return;
            if (window.DebugWorkspaceLayout && typeof window.DebugWorkspaceLayout.apply === 'function' && !window.DebugWorkspaceLayout._applying) {
                window.DebugWorkspaceLayout.apply();
                return;
            }
            const vw = Math.max(900, window.innerWidth || 1440);
            const vh = Math.max(640, window.innerHeight || 900);
            const margin = 8;
            const gap = 10;
            const top = 86;
            let width;
            if (vw >= 1500) {
                width = Math.min(760, Math.max(680, Math.floor(vw * 0.40)));
            } else {
                width = Math.max(460, Math.floor((vw - margin * 2 - gap) * 0.50));
            }
            width = Math.min(width, vw - margin * 2);
            this._root.style.left = margin + 'px';
            this._root.style.right = 'auto';
            this._root.style.top = top + 'px';
            this._root.style.width = width + 'px';
            this._root.style.height = Math.max(420, vh - top - 16) + 'px';
        },

        _resetLayout() {
            try { localStorage.removeItem(STORAGE_POS_KEY); } catch (e) {}
            this._applyDefaultLayout();
            this._renderWaveform();
        },

        _restorePosition() {
            try {
                const raw = localStorage.getItem(STORAGE_POS_KEY);
                if (!raw) return;
                const pos = JSON.parse(raw);
                if (pos && pos.left) {
                    const leftNum = parseInt(pos.left, 10);
                    const topNum = parseInt(pos.top || '0', 10);
                    if (!Number.isFinite(leftNum) || !Number.isFinite(topNum)) return;
                    if (leftNum < 0 || topNum < 0 || leftNum > window.innerWidth - 120 || topNum > window.innerHeight - 80) {
                        localStorage.removeItem(STORAGE_POS_KEY);
                        this._applyDefaultLayout();
                        return;
                    }
                    this._root.style.left = pos.left;
                    this._root.style.top = pos.top;
                    this._root.style.right = 'auto';
                }
            } catch (e) {}
        },

        _bindButtons(root) {
            root.addEventListener('click', async (e) => {
                const btn = e.target.closest('[data-act]');
                if (!btn) return;
                if (btn.disabled) return;
                const act = btn.getAttribute('data-act');
                if (this._isDeviceAction(act)) {
                    const stoppingLoop = (act === 'func-measure-loop' && (this._rangeLoopTimer || this._rangeStreamPolling))
                        || ((act === 'func-snapshot-live-loop' || act === 'func-snapshot-aaee-loop') && this._snapshotLoopTimer);
                    if (!stoppingLoop && !(await this._requireSerialReady(this._deviceActionTab(act), btn.textContent || act))) return;
                }
                if (act === 'clear') this.clear();
                else if (act === 'hide') this.hide();
                else if (act === 'zoom-peak') this.zoomToPeak();
                else if (act === 'zoom-front') this.zoomToFront();
                else if (act === 'zoom-reset') this.resetZoom();
                else if (act === 'follow') this.toggleFollow();
                else if (act === 'toggle-filter') this._toggleFilterBar();
                else if (act === 'toggle-history') this._toggleHistoryMode();
                else if (act === 'export') this._exportNow();
                else if (act === 'reset-layout') this._resetLayout();
                else if (act === 'tab-single') this._setChartTab('single');
                else if (act === 'tab-accum') this._setChartTab('accum');
                else if (act === 'func-tab') this._setFuncTab(btn.getAttribute('data-func-tab'));
                else if (act === 'func-measure-once') await this._measureOnceFromPanel();
                else if (act === 'func-measure-loop') await this._toggleRangeLoop();
                else if (act === 'func-snapshot-once') await this._protocolOnceFromPanel('range_snapshot');
                else if (act === 'func-snapshot-live-loop') await this._toggleSnapshotLoop('range_snapshot');
                else if (act === 'func-snapshot-aaee-loop') await this._toggleSnapshotLoop('legacy_wave');
                else if (act === 'func-legacy-wave') await this._protocolOnceFromPanel('legacy_wave');
                else if (act === 'func-aaee-bias') this._openAaeeBiasModal();
                else if (act === 'func-query-history') this._queryPanelHistory();
                else if (act === 'func-open-protocol') this._openProtocolManager();
                else if (act === 'accum-clear') this._clearAccumSelection();
                else if (act === 'session-start') this._startSession();
                else if (act === 'session-end') this._endSession();
                else if (act === 'session-rename') this._renameSession(this._activeSession && this._activeSession.id, this._activeSession && this._activeSession.project_name);
                else if (act === 'session-list') this._openSessionListModal();
                else if (act === 'history-first') this._requestHistoryLoad(0);
                else if (act === 'history-prev') this._requestHistoryLoad(Math.max(0, this._historyOffset - this._historyPageSize));
                else if (act === 'history-next') this._requestHistoryLoad(this._historyOffset + this._historyPageSize);
                else if (act === 'history-last') this._requestHistoryLoad(this._historyLastOffset());
                else if (act === 'history-jump') this._jumpHistoryPage();
                else if (act === 'history-refresh') this._requestHistoryLoad(this._historyOffset);
                else if (act === 'history-sync-algo') this._syncHistoryAlgoResults();
                else if (act === 'filter-apply') this._applyFilter();
                else if (act === 'filter-reset') this._resetFilter();
                else if (act === 'note-row') {
                    const id = Number(btn.getAttribute('data-id'));
                    if (Number.isFinite(id)) this._openNoteModal(id, btn.getAttribute('data-table') || '');
                }
            });
            root.addEventListener('change', (e) => {
                const target = e.target;
                if (!target) return;
                if (target.id === 'dmp-history-page-size') {
                    this._setHistoryPageSize(target.value);
                } else if (target.id === 'dmp-record-save') {
                    this._recordEnabled = !!target.checked;
                    try { localStorage.setItem(STORAGE_RECORD_ENABLED_KEY, this._recordEnabled ? '1' : '0'); } catch (err) {}
                } else if (target.id === 'dmp-aaee-force-stage') {
                    const stage = this._normalizeAaeeForceStage(target.value);
                    this._aaeeForceStage = stage;
                    target.value = String(stage);
                    const badge = this._root && this._root.querySelector('#dmp-aaee-current-stage');
                    if (badge) this._updateAaeeStageBadge(stage);
                    this._persistUiState();
                } else if (target.id === 'dmp-session-category'
                    || target.id === 'dmp-session-expected'
                    || target.id === 'dmp-session-trial-mode'
                    || target.id === 'dmp-session-target-mm') {
                    if (target.id === 'dmp-session-category') this._applySessionCategoryDefaults(false);
                    this._persistSessionLabelDraft();
                    if (this._activeSession && this._activeSession.id) this._syncActiveSessionLabel();
                }
            });
            root.addEventListener('keydown', (e) => {
                const target = e.target;
                if (!target) return;
                if (target.id === 'dmp-history-page-input' && e.key === 'Enter') {
                    this._jumpHistoryPage(target.value);
                    e.preventDefault();
                }
            });
            // 项目输入框 enter 自动开会话
            const projectIn = root.querySelector('#dmp-project-input');
            if (projectIn) {
                projectIn.addEventListener('keydown', (e) => {
                    if (e.key === 'Enter') this._startSession();
                });
            }
            this._restoreSessionLabelDraft();
            const startEl = root.querySelector('#dmp-wave-start');
            const endEl = root.querySelector('#dmp-wave-end');
            if (startEl) startEl.addEventListener('input', () => {
                this._viewportUserLocked = true;
                this._renderWaveform();
            });
            if (endEl) endEl.addEventListener('input', () => {
                this._viewportUserLocked = true;
                this._renderWaveform();
            });
            const accumEl = root.querySelector('#dmp-accum-enable');
            if (accumEl) {
                accumEl.addEventListener('change', () => {
                    this._accumEnabled = !!accumEl.checked;
                    this._persistUiState();
                    this._renderTable();
                    this._renderAccumUi();
                    this._renderWaveform();
                    this._syncSelection();
                });
            }
            const accumModeEl = root.querySelector('#dmp-accum-mode');
            if (accumModeEl) {
                accumModeEl.addEventListener('change', () => {
                    const nextMode = String(accumModeEl.value || 'manual') === 'auto' ? 'auto' : 'manual';
                    const prevMode = this._accumMode;
                    this._accumMode = nextMode;
                    if (nextMode === 'auto') {
                        this._accumSelectedKeys.clear();
                        this._accumEnabled = true;
                        const pts = this._historyMode ? this._historyPoints : this._points.filter((p) => this._passFilter(p));
                        if (!(Number.isFinite(this._activeIndex) && this._activeIndex >= 0) && pts.length) {
                            const latest = pts[pts.length - 1];
                            const baseList = this._historyMode ? this._historyPoints : this._points;
                            this._activeIndex = Math.max(0, baseList.indexOf(latest));
                        }
                        this._getAutoAccumPoints(pts).forEach((item) => {
                            if (this._historyMode && item && !item.wave_b64 && item.db_id) this._lazyLoadWave(item);
                        });
                    } else if (prevMode === 'auto') {
                        this._accumSelectedKeys.clear();
                    }
                    this._persistUiState();
                    this._renderTable();
                    this._renderAccumUi();
                    this._renderWaveform();
                    this._syncSelection();
                });
            }
            const accumAutoCountEl = root.querySelector('#dmp-accum-auto-count');
            if (accumAutoCountEl) {
                const onAccumAutoCountChange = () => {
                    const next = Number(accumAutoCountEl.value);
                    this._accumAutoRecentCount = Number.isFinite(next) && next > 0 ? Math.min(500, Math.round(next)) : 5;
                    accumAutoCountEl.value = String(this._accumAutoRecentCount);
                    this._persistUiState();
                    this._renderTable();
                    this._renderAccumUi();
                    this._renderWaveform();
                    this._syncSelection();
                };
                accumAutoCountEl.addEventListener('change', onAccumAutoCountChange);
                accumAutoCountEl.addEventListener('input', () => {
                    const next = Number(accumAutoCountEl.value);
                    if (!Number.isFinite(next) || next <= 0) return;
                    this._accumAutoRecentCount = Math.min(500, Math.round(next));
                    this._persistUiState();
                    this._renderTable();
                    this._renderAccumUi();
                    this._renderWaveform();
                    this._syncSelection();
                });
            }

            // 跟峰状态恢复
            try {
                this._followPeak = localStorage.getItem('dmp_follow_peak') === '1';
            } catch (e) { this._followPeak = false; }
            this._syncFollowBtn();

            this._bindCanvasMouse(root);
            this._renderAccumUi();
        },

        toggleFollow() {
            this._followPeak = !this._followPeak;
            try { localStorage.setItem('dmp_follow_peak', this._followPeak ? '1' : '0'); } catch (e) {}
            this._syncFollowBtn();
            if (this._followPeak && !this._viewportUserLocked) this.zoomToPeak({ auto: true });
        },

        _syncFollowBtn() {
            const btn = document.getElementById('dmp-follow-btn');
            if (!btn) return;
            btn.style.background = this._followPeak ? 'rgba(0,255,136,0.22)' : '';
            btn.style.borderColor = this._followPeak ? 'rgba(0,255,136,0.7)' : '';
            btn.textContent = this._followPeak ? '🔒 跟峰 ON' : '🔒 跟峰';
        },

        _setChartTab(tab) {
            this._chartTab = (tab === 'accum') ? 'accum' : 'single';
            this._persistUiState();
            this._renderAccumUi();
            this._renderWaveform();
        },

        _setFuncTab(tab) {
            this._funcTab = this._normalizeFuncTab(tab);
            this._syncFuncTabs();
            this._persistUiState();
            this._renderFuncControls();
            // Performance: batch table + waveform into single rAF
            if (!this._tabRenderPending) {
                this._tabRenderPending = true;
                (window.requestAnimationFrame || window.setTimeout)(() => {
                    this._tabRenderPending = false;
                    this._renderTable();
                    this._renderWaveform();
                });
            }
        },

        _syncFuncTabs() {
            if (!this._root) return;
            const tabs = this._root.querySelectorAll('[data-func-tab]');
            tabs.forEach(btn => {
                btn.classList.toggle('active', btn.getAttribute('data-func-tab') === this._funcTab);
            });
        },

        _normalizeFuncTab(tab) {
            const raw = String(tab || '').trim();
            const t = raw.toLowerCase();
            if (!t || t === 'fast_range' || t === 'fast-range') return 'fast_range';
            if (t === 'slipway_aaee' || t === 'slipway-aaee' || t === 'slide_aaee'
                || t === 'aaee_stage0' || t === 'aaee-stage0'
                || t === 'i2_aaee_stage0' || t === 'i2-aaee-stage0') return 'slipway_aaee';
            if (t === 'slipway' || t === 'slide' || t === 'slipway_batch') return 'slipway';
            if (t === 'range_snapshot' || t === 'range_snapshots' || t === 'snapshot'
                || t === 'legacy' || t === 'legacy_wave' || t === 'wave'
                || t === 'forcestage' || t === 'forcestage100'
                || t === 'force_stage' || t === 'force_stage100'
                || t === 'force-stage' || t === 'force-stage100'
                || t.indexOf('snapshot') >= 0
                || t.indexOf('wave') >= 0
                || t.indexOf('forcestage') >= 0
                || t.indexOf('force_stage') >= 0
                || t.indexOf('force-stage') >= 0) return 'range_snapshot';
            return 'fast_range';
        },

        _pointFuncTab(p) {
            if (!p) return 'fast_range';
            if (p.func_tab) return this._normalizeFuncTab(p.func_tab);
            if (p.record_type === 'slipway_aaee' || p.function_name === 'i2_aaee_stage0'
                || p.protocol_profile_id === 'weiying_i2_aaee_stage0') return 'slipway_aaee';
            if (p.source_tab === 'slipway' || p.record_type === 'slipway') return 'slipway';
            if (p.wave_b64 || Number(p.wave_count) > 0) return 'range_snapshot';
            return 'fast_range';
        },

        _pointDbTable(p) {
            if (!p) return 'debug_measures';
            if (p._db_table) return p._db_table;
            if (p.db_table) return p.db_table;
            if (p.source_tab === 'slipway' || p.record_type === 'slipway' || p.record_type === 'slipway_aaee'
                || p.func_tab === 'slipway_aaee') return 'range_snapshots';
            if (p.source_tab === 'fast_range' || p.record_type === 'fast_range') return 'fast_range_records';
            const sourceTab = String(p.source_tab || '');
            const recordType = String(p.record_type || '');
            if (sourceTab === 'range_snapshot' || sourceTab === 'forceStage' || sourceTab === 'forceStage100' || sourceTab.startsWith('forceStageS')
                || recordType === 'range_snapshot' || recordType === 'forceStage' || recordType === 'forceStage100' || recordType.startsWith('forceStageS')
                || p.func_tab === 'range_snapshot') return 'range_snapshots';
            return 'debug_measures';
        },

        _currentDeviceId() {
            try {
                if (window.DeviceToolbar && typeof DeviceToolbar._currentProductDeviceId === 'function') {
                    const id = DeviceToolbar._currentProductDeviceId();
                    if (id) return id;
                }
            } catch (e) {}
            const selected = document.getElementById('toolbar-protocol-device-select')?.value;
            if (selected) return selected;
            return 'j5a10_f_1200m';
        },

        _isSerialReady() {
            try {
                return !!(window.DeviceHub && typeof DeviceHub.isSerialConnected === 'function' && DeviceHub.isSerialConnected());
            } catch (e) {
                return false;
            }
        },

        async _refreshSerialReady() {
            try {
                if (window.DeviceHub && typeof DeviceHub.refreshSerialReady === 'function') {
                    return !!(await DeviceHub.refreshSerialReady());
                }
                if (window.DeviceHub && typeof DeviceHub.refresh === 'function') {
                    await DeviceHub.refresh();
                }
            } catch (e) {
                console.warn('[dmp] serial status refresh failed:', e);
            }
            return this._isSerialReady();
        },

        _deviceActionTab(act) {
            const s = String(act || '');
            if (s.indexOf('snapshot') >= 0 || s.indexOf('legacy') >= 0) return 'range_snapshot';
            return 'fast_range';
        },

        _isDeviceAction(act) {
            return [
                'func-measure-once',
                'func-measure-loop',
                'func-snapshot-once',
                'func-snapshot-live-loop',
                'func-snapshot-aaee-loop',
                'func-legacy-wave',
                'func-device-info',
                'func-debug-send',
                'func-raw-param-send',
                'func-cal-raw-send',
            ].includes(String(act || ''));
        },

        _normalizeAaeeForceStage(v) {
            const n = Number(v);
            return (Number.isFinite(n) && n >= 0 && n <= 2) ? Math.round(n) : 2;
        },

        _readAaeeForceStage() {
            const el = this._root && this._root.querySelector('#dmp-aaee-force-stage');
            const stage = this._normalizeAaeeForceStage(el ? el.value : this._aaeeForceStage);
            this._aaeeForceStage = stage;
            this._persistUiState();
            return stage;
        },

        _readAaeeBiasPwm(stage = this._aaeeForceStage) {
            const s = this._normalizeAaeeForceStage(stage);
            const item = this._aaeeManualBias[s] || { enabled: false, apd: 0, ld: 0 };
            if (!item.enabled) return { apd: 0, ld: 0 };
            return {
                apd: Math.max(0, Math.min(479, Number(item.apd) || 0)),
                ld: Math.max(0, Math.min(479, Number(item.ld) || 0)),
            };
        },

        _hasFiniteNumber(value) {
            return value !== null && value !== undefined && value !== '' && Number.isFinite(Number(value));
        },

        _recordAaeeObservedResult(result, requestedStage, requestedBias) {
            const p = this._resultPayload(result);
            const stage = this._hasFiniteNumber(p.stage_index)
                ? this._normalizeAaeeForceStage(p.stage_index)
                : this._normalizeAaeeForceStage(requestedStage);
            const requestedApd = Number(requestedBias && requestedBias.apd) || 0;
            const requestedLd = Number(requestedBias && requestedBias.ld) || 0;
            const actualApdValid = this._hasFiniteNumber(p.applied_apd_pwm);
            const actualLdValid = this._hasFiniteNumber(p.applied_ld_pwm);
            const actualApd = actualApdValid ? Math.round(Number(p.applied_apd_pwm)) : null;
            const actualLd = actualLdValid ? Math.round(Number(p.applied_ld_pwm)) : null;
            const observed = {
                requested_apd_pwm: requestedApd,
                requested_ld_pwm: requestedLd,
                applied_apd_pwm: actualApd,
                applied_ld_pwm: actualLd,
                apd_vol: p.apd_vol,
                ld_vol: p.ld_vol,
                mcu_temp_x10: p.mcu_temp_x10,
                read_at: Date.now(),
                cached: false,
                telemetry_complete: !!p.telemetry_complete,
                apd_matched: actualApdValid && (requestedApd === 0 || requestedApd === actualApd),
                ld_matched: actualLdValid && (requestedLd === 0 || requestedLd === actualLd),
            };
            observed.apply_confirmed = observed.telemetry_complete
                && observed.apd_matched
                && observed.ld_matched;
            this._aaeeObservedBias[stage] = observed;
             this._persistAaeeBiasState();
            return { stage, payload: p, observed };
        },

        _aaeeStageState(stage) {
            const s = this._normalizeAaeeForceStage(stage);
            const configured = this._aaeeManualBias[s] || { enabled: false };
            const observed = this._aaeeObservedBias[s] || {};
            if (observed.cached) return { text: '上次读取', color: '#93c5fd' };
             if (observed.apply_confirmed) return { text: '固件已确认', color: '#34d399' };
            if (observed.telemetry_complete) return { text: 'PWM不一致', color: '#f87171' };
            if (configured.enabled) return { text: '手动值待验证', color: '#fbbf24' };
            return { text: '阶段默认', color: '#67d8ff' };
        },

        _updateAaeeStageBadge(stage = this._aaeeForceStage) {
            const s = this._normalizeAaeeForceStage(stage);
            const state = this._aaeeStageState(s);
            const badge = this._root && this._root.querySelector('#dmp-aaee-current-stage');
            if (!badge) return;
            badge.textContent = `当前：S${s} · ${state.text}`;
            badge.style.color = state.color;
        },

        _formatAaeeAppliedStatus(result, requestedStage, requestedBias) {
            const item = this._recordAaeeObservedResult(result, requestedStage, requestedBias);
            const observed = item.observed;
            const apd = this._hasFiniteNumber(observed.applied_apd_pwm) ? observed.applied_apd_pwm : '--';
            const ld = this._hasFiniteNumber(observed.applied_ld_pwm) ? observed.applied_ld_pwm : '--';
            const apdVol = this._hasFiniteNumber(observed.apd_vol) ? `${Math.round(Number(observed.apd_vol))}V` : '--';
            const ldVol = this._hasFiniteNumber(observed.ld_vol) ? `${Math.round(Number(observed.ld_vol))}V` : '--';
            const verdict = observed.apply_confirmed
                ? '固件已确认应用'
                : (observed.telemetry_complete ? 'PWM不一致' : '侧带不完整，未确认应用');
            return `AAEE S${item.stage} ${verdict} | APD ${apd}/${apdVol} LD ${ld}/${ldVol}`;
        },

        _formatStageLabel(point) {
            const p = point || {};
            const label = String(p.stage_label || '').trim();
            if (/^S[0-2]$/.test(label)) return label;
            const index = Number(p.stage_index);
            if (this._hasFiniteNumber(p.stage_index) && index >= 0 && index <= 2) return `S${Math.round(index)}`;
            const forced = Number(p.force_stage);
            if (this._hasFiniteNumber(p.force_stage) && forced >= 0 && forced <= 2) return `S${Math.round(forced)}`;
            const raw = Number(p.stage);
            if (this._hasFiniteNumber(p.stage) && raw >= 1 && raw <= 3) return `S${Math.round(raw - 1)}`;
            if (this._hasFiniteNumber(p.stage) && raw >= 0 && raw <= 2) return `S${Math.round(raw)}`;
            return '--';
        },

        _aaeePollHex(stage, bias = { apd: 0, ld: 0 }) {
            const s = this._normalizeAaeeForceStage(stage);
            const apd = Math.round(Number(bias.apd) || 0);
            const ld = Math.round(Number(bias.ld) || 0);
            const byte = (v) => Number(v & 0xFF).toString(16).padStart(2, '0').toUpperCase();
            return `AA EE CC ${byte(s)} ${byte(apd >> 8)} ${byte(apd)} ${byte(ld >> 8)} ${byte(ld)} BB FF`;
        },

        async _requireSerialReady(tab, actionName) {
            if (this._isSerialReady()) return true;
            if (await this._refreshSerialReady()) return true;
            const msg = `串口未连接，已阻止${actionName || '设备操作'}`;
            this._setFuncStatus(tab || this._funcTab, msg, 'err');
            try {
                if (window.Utils) Utils.toast('请先连接串口', 'warning');
            } catch (e) {}
            return false;
        },

        _stopDeviceLoops(reason) {
            let stopped = false;
            if (this._rangeLoopTimer) {
                clearTimeout(this._rangeLoopTimer);
                this._rangeLoopTimer = null;
                stopped = true;
            }
            if (this._rangeStreamPolling) {
                this._rangeStreamPolling = false;
                if (this._rangeStreamPollTimer) {
                    clearTimeout(this._rangeStreamPollTimer);
                    this._rangeStreamPollTimer = null;
                }
                // 后端如果还在跑就调一下 stop, 不阻塞
                try { API.call('range_continuous_stop'); } catch (e) {}
                stopped = true;
            }
            if (this._snapshotLoopTimer) {
                clearTimeout(this._snapshotLoopTimer);
                this._snapshotLoopTimer = null;
                stopped = true;
            }
            if (stopped) {
                this._setFuncStatus(this._funcTab, reason || '串口断开，连续操作已停止', 'err');
                this._renderFuncControls();
            }
        },

        _bindDeviceHubStatus() {
            if (this._deviceHubStatusBound) return;
            this._deviceHubStatusBound = true;
            this._deviceHubStatusHandler = () => {
                if (!this._isSerialReady()) this._stopDeviceLoops('串口断开，连续操作已停止');
                this._renderFuncControls();
            };
            const tryBind = () => {
                try {
                    if (!window.DeviceHub || typeof DeviceHub.onStatusChange !== 'function') return false;
                    DeviceHub.onStatusChange(this._deviceHubStatusHandler);
                    return true;
                } catch (e) {
                    return false;
                }
            };
            if (!tryBind()) setTimeout(tryBind, 800);
        },

        _readRecordEnabled() {
            const panelEl = this._root && this._root.querySelector('#dmp-record-save');
            if (panelEl) {
                this._recordEnabled = !!panelEl.checked;
                try { localStorage.setItem(STORAGE_RECORD_ENABLED_KEY, this._recordEnabled ? '1' : '0'); } catch (e) {}
                return this._recordEnabled;
            }
            const toolbarEl = document.getElementById('toolbar-record-enable');
            if (toolbarEl) {
                this._recordEnabled = !!toolbarEl.checked;
                try { localStorage.setItem(STORAGE_RECORD_ENABLED_KEY, this._recordEnabled ? '1' : '0'); } catch (e) {}
            }
            return !!this._recordEnabled;
        },

        _hasManualRecordSession() {
            const note = String((this._activeSession && this._activeSession.note) || '');
            return !!(this._activeSession && this._activeSession.id && note.indexOf('manual-debug-record') >= 0);
        },

        _defaultExpectedForCategory(category) {
            const cat = String(category || '').trim();
            if (cat === 'air' || cat === 'cover') return 'reject';
            if (cat === 'target' || cat === 'slipway' || cat === 'baseline') return 'accept';
            return 'mixed';
        },

        _readSessionLabelDraft() {
            if (!this._root) return {};
            const q = (sel) => this._root.querySelector(sel);
            const category = String((q('#dmp-session-category') && q('#dmp-session-category').value) || 'unknown').trim();
            const trialMode = String((q('#dmp-session-trial-mode') && q('#dmp-session-trial-mode').value) || 'auto').trim();
            const expected = String((q('#dmp-session-expected') && q('#dmp-session-expected').value) || this._defaultExpectedForCategory(category)).trim();
            const targetText = String((q('#dmp-session-target-mm') && q('#dmp-session-target-mm').value) || '').trim();
            const target = targetText === '' ? null : Number(targetText);
            return {
                category,
                trial_mode: trialMode,
                expected,
                target_mm: Number.isFinite(target) ? Math.round(target) : null,
                note: 'collection_label:v1',
            };
        },

        _writeSessionLabelDraftToUi(label) {
            if (!this._root) return;
            const data = label || {};
            const q = (sel) => this._root.querySelector(sel);
            const category = data.category || 'target';
            const expected = data.expected || this._defaultExpectedForCategory(category);
            const trialMode = data.trial_mode || 'accum_sweep';
            const target = data.target_mm;
            const catEl = q('#dmp-session-category');
            const expEl = q('#dmp-session-expected');
            const modeEl = q('#dmp-session-trial-mode');
            const targetEl = q('#dmp-session-target-mm');
            if (catEl) catEl.value = category;
            if (expEl) expEl.value = expected;
            if (modeEl) modeEl.value = trialMode;
            if (targetEl) targetEl.value = Number.isFinite(Number(target)) ? String(Math.round(Number(target))) : '';
        },

        _persistSessionLabelDraft() {
            const label = this._readSessionLabelDraft();
            this._sessionLabelDraft = label;
            try { localStorage.setItem(STORAGE_SESSION_LABEL_KEY, JSON.stringify(label)); } catch (e) {}
            return label;
        },

        _restoreSessionLabelDraft() {
            let label = null;
            try {
                label = JSON.parse(localStorage.getItem(STORAGE_SESSION_LABEL_KEY) || 'null');
            } catch (e) {
                label = null;
            }
            this._writeSessionLabelDraftToUi(label || { category: 'target', expected: 'accept', trial_mode: 'accum_sweep' });
            this._persistSessionLabelDraft();
        },

        _applySessionCategoryDefaults(onlyWhenAuto) {
            if (!this._root) return;
            const catEl = this._root.querySelector('#dmp-session-category');
            const expEl = this._root.querySelector('#dmp-session-expected');
            if (!catEl || !expEl) return;
            if (onlyWhenAuto && expEl.value && expEl.value !== 'mixed') return;
            expEl.value = this._defaultExpectedForCategory(catEl.value);
        },

        _labelToken(label) {
            const v = label || this._readSessionLabelDraft();
            const bits = [];
            if (v.category && v.category !== 'unknown') bits.push(v.category);
            if (v.expected && v.expected !== 'mixed') bits.push(v.expected);
            if (v.trial_mode && v.trial_mode !== 'auto') bits.push(v.trial_mode);
            if (Number.isFinite(Number(v.target_mm))) bits.push(String(Math.round(Number(v.target_mm))) + 'mm');
            return bits.length ? ' | label=' + bits.join(',') : '';
        },

        async _syncSessionLabel(sessionId, extraNote) {
            const sid = Number(sessionId);
            if (!Number.isFinite(sid) || sid <= 0) return null;
            const label = this._persistSessionLabelDraft();
            const note = [label.note || 'collection_label:v1', extraNote || ''].filter(Boolean).join(' ');
            try {
                return await API.call('debug_db_session_label_set', sid, label.category, label.trial_mode, label.expected, label.target_mm, note);
            } catch (e) {
                console.warn('[dmp] session label sync failed:', e);
                return null;
            }
        },

        async _syncActiveSessionLabel() {
            if (!this._activeSession || !this._activeSession.id) return null;
            return this._syncSessionLabel(this._activeSession.id, 'active-edit');
        },

        _autoProjectName(tab) {
            const funcTab = this._normalizeFuncTab(tab || this._funcTab);
            const deviceId = String(this._currentDeviceId() || 'device').trim() || 'device';
            const dt = new Date();
            const pad = (n) => String(n).padStart(2, '0');
            const ts = dt.getFullYear()
                + pad(dt.getMonth() + 1)
                + pad(dt.getDate())
                + '_'
                + pad(dt.getHours())
                + pad(dt.getMinutes())
                + pad(dt.getSeconds());
            return `${deviceId}_${funcTab}_${ts}`;
        },

        async _ensureManualRecordSession(tab) {
            if (this._hasManualRecordSession()) return Number(this._activeSession.id);
            const projectIn = this._root && this._root.querySelector('#dmp-project-input');
            const project = ((projectIn && projectIn.value) || '').trim() || this._autoProjectName(tab);
            const label = this._persistSessionLabelDraft();
            try {
                const r = await API.call('debug_db_session_start', project, 'manual-debug-record: 自动入库' + this._labelToken(label));
                if (!r || !r.success) {
                    this._setFuncStatus(tab || this._funcTab, '创建入库会话失败: ' + ((r && r.error) || 'unknown'), 'err');
                    return false;
                }
                const sid = Number(r.session_id || r.id);
                await this._syncSessionLabel(sid, 'auto-record');
                await this._refreshSessionStatus();
                this._setFuncStatus(tab || this._funcTab, '已自动开启入库会话 #' + (sid || ''), 'ok');
                return Number.isFinite(sid) && sid > 0 ? sid : true;
            } catch (e) {
                this._setFuncStatus(tab || this._funcTab, '创建入库会话异常: ' + (e && e.message ? e.message : e), 'err');
                return false;
            }
        },

        _readRangeIntervalMs() {
            const el = this._root && this._root.querySelector('#dmp-range-interval');
            const n = Number(el && el.value);
            const v = Number.isFinite(n) ? Math.max(50, Math.min(60000, Math.round(n))) : 200;
            try { localStorage.setItem('dmp_range_interval_ms', String(v)); } catch (e) {}
            if (el) el.value = String(v);
            return v;
        },

        _rangeIntervalValue() {
            try {
                const raw = Number(localStorage.getItem('dmp_range_interval_ms'));
                if (Number.isFinite(raw) && raw >= 50) return Math.round(raw);
            } catch (e) {}
            return 200;
        },

        _setFuncStatus(tab, text, kind = '') {
            const key = this._normalizeFuncTab(tab || this._funcTab);
            this._funcStatus[key] = String(text || '--');
            if (!this._root || key !== this._funcTab) return;
            const el = this._root.querySelector('#dmp-func-status');
            if (!el) return;
            el.textContent = this._funcStatus[key];
            el.style.color = kind === 'ok' ? '#34d399' : (kind === 'err' ? '#f87171' : '#dce8ff');
        },

        _renderFuncControls() {
            if (!this._root) return;
            this._syncFuncTabs();
            const wrap = this._root.querySelector('#dmp-func-controls');
            if (!wrap) return;
            const tab = this._normalizeFuncTab(this._funcTab);
            const status = this._escape(this._funcStatus[tab] || '--');
            const recordChecked = this._readRecordEnabled() ? ' checked' : '';
            const interval = this._rangeIntervalValue();
            const rangeRunning = !!(this._rangeLoopTimer || this._rangeStreamPolling);
            const rangeLoopText = rangeRunning ? '⏹ 停止' : '▶ 连续';
            const rangeLoopClass = rangeRunning ? ' dmp-danger' : '';
            const snapshotLiveLoopText = this._snapshotLoopTimer && this._snapshotLoopFunction === 'range_snapshot' ? '⏹ 停止' : '▶ 连续';
            const snapshotAaeeLoopText = this._snapshotLoopTimer && this._snapshotLoopFunction === 'legacy_wave' ? '⏹ 停止' : '▶ 连续';
            const snapshotLoopClass = this._snapshotLoopTimer ? ' dmp-danger' : '';
            const aaeeStage = this._normalizeAaeeForceStage(this._aaeeForceStage);
            const aaeeState = this._aaeeStageState(aaeeStage);
            const aaeeStageOptions = [0, 1, 2].map((s) => `<option value="${s}"${aaeeStage === s ? ' selected' : ''}>S${s}</option>`).join('');
            const serialReady = this._isSerialReady();
            const serialDisabled = serialReady ? '' : ' disabled';
            const serialHint = serialReady ? '' : '串口未连接，设备动作已禁用';
            const statusText = status === '--' && serialHint ? serialHint : status;
            if (tab === 'fast_range') {
                wrap.innerHTML = `
                    <div class="dmp-func-row">
                        <label><input id="dmp-record-save" type="checkbox"${recordChecked}> 记录入库</label>
                        <span class="dmp-func-label">间隔</span>
                        <input id="dmp-range-interval" type="number" value="${interval}" min="50" step="10" style="width:78px;">
                        <button class="dmp-btn" data-act="func-measure-once"${serialDisabled}>📏 测一次</button>
                        <button class="dmp-btn${rangeLoopClass}" id="dmp-range-loop-btn" data-act="func-measure-loop"${rangeRunning ? '' : serialDisabled}>${rangeLoopText}</button>
                        <button class="dmp-btn" data-act="func-query-history">📜 查记录</button>
                        <button class="dmp-btn" data-act="func-open-protocol">协议</button>
                        <span id="dmp-func-status" class="dmp-func-status">${statusText}</span>
                    </div>`;
            } else if (tab === 'range_snapshot') {
                wrap.innerHTML = `
                    <div class="dmp-func-row">
                        <label><input id="dmp-record-save" type="checkbox"${recordChecked}> 记录入库</label>
                        <span class="dmp-func-label">间隔</span>
                        <input id="dmp-range-interval" type="number" value="${interval}" min="200" step="100" style="width:72px;">
                        <button class="dmp-btn" data-act="func-snapshot-once"${serialDisabled}>📸 测距+采波形</button>
                        <button class="dmp-btn${snapshotLoopClass}" id="dmp-snapshot-live-loop-btn" data-act="func-snapshot-live-loop" title="连续执行正常测距+现场长帧"${this._snapshotLoopTimer ? '' : serialDisabled}>现场 ${snapshotLiveLoopText}</button>
                    </div>
                    <div class="dmp-func-row dmp-aaee-row">
                        <span class="dmp-func-label">当前强制段</span>
                        <select id="dmp-aaee-force-stage" title="AA EE CC 调试采波强制阶段">${aaeeStageOptions}</select>
                        <span id="dmp-aaee-current-stage" style="color:${aaeeState.color}; font-weight:600;">当前：S${aaeeStage} · ${aaeeState.text}</span>
                        <button class="dmp-btn" data-act="func-aaee-bias" title="读取S0/S1/S2实际PWM、电压和温度">⚙ 偏压窗口</button>
                        <button class="dmp-btn" data-act="func-legacy-wave" title="以当前强制段和该段手动PWM采1000点"${serialDisabled}>AAEE采波</button>
                        <button class="dmp-btn${snapshotLoopClass}" id="dmp-snapshot-aaee-loop-btn" data-act="func-snapshot-aaee-loop" title="连续执行当前AAEE强制段"${this._snapshotLoopTimer ? '' : serialDisabled}>AAEE ${snapshotAaeeLoopText}</button>
                        <button class="dmp-btn" data-act="func-query-history">📜 查波形</button>
                        <span id="dmp-func-status" class="dmp-func-status">${statusText}</span>
                    </div>`;
            } else if (tab === 'slipway' || tab === 'slipway_aaee') {
                wrap.innerHTML = `
                    <div class="dmp-func-row">
                        <span class="dmp-func-label" title="滑台测试每个测点自动写入 range_snapshots">${tab === 'slipway_aaee' ? 'AAEE stage0 自动入库' : '滑台自动入库'}</span>
                        <button class="dmp-btn" data-act="func-query-history">${tab === 'slipway_aaee' ? '查AAEE记录' : '查滑台记录'}</button>
                        <button class="dmp-btn" data-act="func-open-protocol">协议</button>
                        <span id="dmp-func-status" class="dmp-func-status">${statusText || (tab === 'slipway_aaee' ? '滑台页选择 AAEE 强制阶段后实时写入此 Tab' : '滑台页启动测试后实时写入此 Tab')}</span>
                    </div>`;
            } else if (tab === 'debug') {
                wrap.innerHTML = `
                    <div class="dmp-func-row">
                        <label><input id="dmp-debug-hex" type="checkbox" checked> HEX</label>
                        <input id="dmp-debug-payload" type="text" value="55 AA 88 01 FF 00 01 89" style="flex:1; min-width:220px;" placeholder="HEX 或 ASCII">
                        <button class="dmp-btn" data-act="func-debug-send"${serialDisabled}>发送</button>
                        <button class="dmp-btn" data-act="func-debug-clear">清状态</button>
                        <span id="dmp-func-status" class="dmp-func-status">${statusText}</span>
                    </div>`;
            } else if (tab === 'config') {
                wrap.innerHTML = `
                    <div class="dmp-func-row">
                        <span class="dmp-func-label">参数命令 HEX</span>
                        <input id="dmp-param-hex" type="text" style="flex:1; min-width:260px;" placeholder="从协议 Profile/参数表复制请求帧">
                        <button class="dmp-btn" data-act="func-raw-param-send"${serialDisabled}>发送</button>
                        <button class="dmp-btn" data-act="func-open-protocol">协议库</button>
                        <span id="dmp-func-status" class="dmp-func-status">${statusText}</span>
                    </div>
                    <div class="dmp-func-row dmp-func-card">参数 Tab 固定在浮窗内；具体参数项后续从 Profile 的 controls/operations 渲染，当前先支持原始 HEX 直发。</div>`;
            } else if (tab === 'calibration') {
                wrap.innerHTML = `
                    <div class="dmp-func-row">
                        <span class="dmp-func-label">校准 HEX</span>
                        <input id="dmp-cal-hex" type="text" style="flex:1; min-width:260px;" placeholder="例如校准点/距离命令，请从实机验证后的 Profile 复制">
                        <button class="dmp-btn" data-act="func-cal-raw-send"${serialDisabled}>发送</button>
                        <button class="dmp-btn" data-act="func-open-protocol">协议库</button>
                        <span id="dmp-func-status" class="dmp-func-status">${statusText}</span>
                    </div>
                    <div class="dmp-func-row dmp-func-card">校准 Tab 先不硬编码 0x66/0x67/0x68，避免未验证命令误写设备；确认 Profile 后自动展开为按钮。</div>`;
            } else {
                wrap.innerHTML = `
                    <div class="dmp-func-row">
                        <label><input id="dmp-record-save" type="checkbox"${recordChecked}> 记录入库</label>
                        <button class="dmp-btn" data-act="func-device-info"${serialDisabled}>🔎 查询信息</button>
                        <button class="dmp-btn" data-act="func-query-history">📜 历史信息</button>
                        <button class="dmp-btn" data-act="func-open-protocol">协议</button>
                        <span id="dmp-func-status" class="dmp-func-status">${statusText}</span>
                    </div>`;
            }
        },

        _resultPayload(r) {
            if (!r || typeof r !== 'object') return {};
            return (r.result && typeof r.result === 'object') ? r.result : r;
        },

        _isHitPoint(p) {
            if (!p || !p.success) return false;
            const dist = Number(p.distance_mm ?? p.distance ?? p.cal_dist_mm);
            if (p.hit === false || p.status === 'miss') return false;
            if (p.hit === true || p.status === 'hit') return Number.isFinite(dist) && dist > 0;
            return Number.isFinite(dist) && dist > 0;
        },

        _isMissPoint(p) {
            if (!p || !p.success) return false;
            return !this._isHitPoint(p);
        },

        _statusHtml(p) {
            if (this._isHitPoint(p)) return '<span style="color:#34d399;">OK</span>';
            if (this._isMissPoint(p)) return '<span style="color:#fbbf24;">MISS</span>';
            return '<span style="color:#f87171;">FAIL</span>';
        },

        _summarizeResult(r) {
            const p = this._resultPayload(r);
            const protocolOk = !!(r && r.success) && p.success !== false;
            const rawErr = (r && (r.error || r.message)) || p.error || p.message || '';
            const err = String(rawErr || '')
                .replace('快速测距未命中', '未命中')
                .replace('波形采集为空或未命中', '空波形/未命中');
            const dist = Number(p.distance_mm ?? p.distance ?? p.cal_dist_mm);
            const ms = Number(p.time_ms);
            const dbId = p.db_id || (r && r.db_id) || '';
            const hit = protocolOk && this._isHitPoint({ ...p, success: true });
            const parts = [hit ? 'OK' : (protocolOk ? 'MISS' : 'FAIL')];
            if (Number.isFinite(ms)) parts.push(Math.round(ms) + 'ms');
            if (hit) parts.push((dist / 1000).toFixed(3) + 'm');
            if (dbId) parts.push('db=' + dbId);
            if (protocolOk && !hit) parts.push('未命中');
            if (!protocolOk && err) parts.push(err);
            return parts.join(' ');
        },

        _maybeIngestResult(r, funcTab) {
            const p = this._resultPayload(r);
            if (!p || typeof p !== 'object') return;
            if (p.wave_b64 || p.distance_mm != null || p.distance != null || p.cal_dist_mm != null
                || p.raw_hex || p.raw_response || p.status || p.hit === false || p.error) {
                this.ingestMeasure({ ...p, func_tab: this._normalizeFuncTab(funcTab || this._funcTab) });
            }
        },

        async _measureOnceFromPanel(options = {}) {
            if (this._rangeInFlight) return null;
            if (!(await this._requireSerialReady('fast_range', '快速测距'))) return;
            this._rangeInFlight = true;
            this._setFuncStatus('fast_range', '测距中...');
            try {
                const params = (options && options.params && typeof options.params === 'object') ? options.params : {};
                const wantsRecord = this._readRecordEnabled();
                const saveRecord = wantsRecord ? await this._ensureManualRecordSession('fast_range') : false;
                const measure = {
                    ...params,
                    source_tab: 'fast_range',
                    func_tab: 'fast_range',
                    record_type: 'fast_range',
                    save_record: !!saveRecord,
                    record_enabled: !!saveRecord,
                };
                if (saveRecord) {
                    measure.session_id = saveRecord;
                    measure.debug_session_id = saveRecord;
                }
                const r = await API.slipway.measureOnce(measure);
                const p = this._resultPayload(r);
                const dist = Number(p.distance_mm ?? p.distance ?? p.cal_dist_mm);
                const protocolOk = !!(r && r.success) && p.success !== false;
                const hit = protocolOk && this._isHitPoint({ ...p, success: true });
                const text = this._summarizeResult(r);
                this._setFuncStatus('fast_range', text, hit ? 'ok' : (protocolOk ? '' : 'err'));
                this._maybeIngestResult(r, 'fast_range');
                return { result: r, text, hit, miss: protocolOk && !hit };
            } catch (e) {
                const text = '异常: ' + (e && e.message ? e.message : e);
                this._setFuncStatus('fast_range', text, 'err');
                return { result: null, text, hit: false, miss: false };
            } finally {
                this._rangeInFlight = false;
            }
        },

        async _toggleRangeLoop() {
            // 流式连续测距 (i2 0x89): MCU 自己按节奏推帧, 上位机轮询拿. 比定时器轮发命令快 10x+
            if (this._rangeStreamPolling) {
                this._stopRangeContinuousStream();
                return;
            }
            if (this._rangeLoopTimer) {
                clearTimeout(this._rangeLoopTimer);
                this._rangeLoopTimer = null;
                this._setFuncStatus('fast_range', '连续已停止');
                this._renderFuncControls();
                return;
            }
            if (!(await this._requireSerialReady('fast_range', '连续快速测距'))) return;
            // 优先尝试启动流式 0x89; 后端不支持就退回老的轮询
            this._startRangeContinuousStream();
        },

        async _startRangeContinuousStream() {
            try {
                const r = await API.call('range_continuous_start');
                if (!r || !r.success) {
                    // 后端没实现或失败 -> 退回老的死循环模式
                    this._setFuncStatus('fast_range', '流式启动失败, 退回轮询: ' + (r && r.error ? r.error : '未知'), 'warn');
                    this._startRangeLegacyLoop();
                    return;
                }
            } catch (e) {
                this._setFuncStatus('fast_range', '流式 RPC 异常, 退回轮询: ' + e, 'warn');
                this._startRangeLegacyLoop();
                return;
            }
            // 启动 polling 拉队列里的帧 (后端用 0x89 流式接收, 这里只 polling 取队列)
            this._rangeStreamPolling = true;
            this._rangeLoopStats = { ok: 0, fail: 0, startTs: Date.now(), frames: 0 };
            const POLL_MS = 100;        // 100ms 轮一次后端队列
            const tick = async () => {
                if (!this._rangeStreamPolling) return;
                try {
                    const st = await API.call('range_continuous_status', true);
                    const frames = (st && st.frames) || [];
                    let lastDist = null, lastHit = false;
                    for (const f of frames) {
                        // 复用 _maybeIngestResult: 喂给原来的入图/入库管线
                        this._maybeIngestResult({ success: true, result: f }, 'fast_range');
                        this._rangeLoopStats.frames += 1;
                        if (f && f.success && f.hit !== false && f.status !== 'miss') {
                            this._rangeLoopStats.ok += 1;
                            lastHit = true;
                            const d = Number(f.distance_mm ?? f.distance ?? f.cal_dist_mm);
                            if (Number.isFinite(d)) lastDist = d;
                        } else {
                            this._rangeLoopStats.fail += 1;
                        }
                    }
                    const stats = (st && st.stats) || {};
                    const elapsed = Math.max(0.001, (Date.now() - this._rangeLoopStats.startTs) / 1000);
                    const hz = (stats.hz != null) ? stats.hz : (this._rangeLoopStats.frames / elapsed);
                    const intervalMs = stats.rtt_ms_p50 || 0;
                    const tag = lastHit ? `OK ${lastDist != null ? lastDist.toFixed(0) + 'mm' : ''}` : '';
                    this._setFuncStatus('fast_range', `🌊 流式 Hz=${Number(hz).toFixed(2)} ok=${this._rangeLoopStats.ok} fail=${this._rangeLoopStats.fail} 帧间=${intervalMs}ms | ${tag}`, lastHit ? 'ok' : '');
                } catch (e) {
                    // 网络/RPC 出错: 短暂延后, 不停止
                    console.warn('range_continuous_status poll error:', e);
                }
                if (this._rangeStreamPolling) {
                    this._rangeStreamPollTimer = setTimeout(tick, POLL_MS);
                }
            };
            this._rangeStreamPollTimer = setTimeout(tick, 50);
            this._setFuncStatus('fast_range', '🌊 流式连续测距已启动 (固件按节奏推帧)');
            this._renderFuncControls();
        },

        async _stopRangeContinuousStream() {
            this._rangeStreamPolling = false;
            if (this._rangeStreamPollTimer) {
                clearTimeout(this._rangeStreamPollTimer);
                this._rangeStreamPollTimer = null;
            }
            try {
                const r = await API.call('range_continuous_stop');
                const stats = (r && r.stats) || {};
                this._setFuncStatus('fast_range', `🌊 已停止. 共 ${stats.frame_count || 0} 帧, ok=${stats.ok_count || 0} miss=${stats.miss_count || 0} hz=${stats.hz || 0}`);
            } catch (e) {
                this._setFuncStatus('fast_range', '停止异常: ' + e, 'warn');
            }
            this._renderFuncControls();
        },

        _startRangeLegacyLoop() {
            // 老的死循环: 每次发 55 AA 88 单次测距, 等响应后再发. 用于流式后端不可用时兜底.
            const interval = this._readRangeIntervalMs();
            const timeoutMs = Math.max(300, Math.min(1000, interval * 4));
            this._rangeLoopStats = { ok: 0, fail: 0, startTs: Date.now() };
            const tick = async () => {
                if (!this._rangeLoopTimer || this._rangeInFlight) return;
                const roundStart = Date.now();
                const once = await this._measureOnceFromPanel({ params: { timeout_ms: timeoutMs } });
                const roundMs = Date.now() - roundStart;
                if (!this._rangeLoopTimer) return;
                const text = (once && once.text) || this._funcStatus.fast_range || '';
                const hit = !!(once && once.hit);
                const miss = !!(once && once.miss) || text.startsWith('MISS');
                if (hit) this._rangeLoopStats.ok += 1;
                else this._rangeLoopStats.fail += 1;
                const elapsed = Math.max(0.001, (Date.now() - this._rangeLoopStats.startTs) / 1000);
                const hz = (this._rangeLoopStats.ok + this._rangeLoopStats.fail) / elapsed;
                // 自适应: 如果 RTT 比 interval 还快, 间隔 = max(interval, RTT*1.05); 否则 interval
                const adaptiveDelay = Math.max(interval, Math.round(roundMs * 1.05));
                this._setFuncStatus('fast_range', `🐢 轮询 Hz=${hz.toFixed(2)} ok=${this._rangeLoopStats.ok} fail=${this._rangeLoopStats.fail} RTT=${roundMs}ms | ${text}`, hit ? 'ok' : (miss ? '' : 'err'));
                if (this._rangeLoopTimer) {
                    this._rangeLoopTimer = setTimeout(tick, adaptiveDelay);
                }
            };
            this._rangeLoopTimer = setTimeout(tick, 10);
            this._setFuncStatus('fast_range', `🐢 轮询连续测距 (流式不可用) interval=${interval}ms timeout=${timeoutMs}ms`);
            this._renderFuncControls();
        },

        _openAaeeBiasModal() {
            const old = document.getElementById('dmp-aaee-bias-modal');
            if (old) old.remove();
            let editStage = this._normalizeAaeeForceStage(this._aaeeForceStage);
            const bg = document.createElement('div');
            bg.id = 'dmp-aaee-bias-modal';
            bg.className = 'dmp-modal-bg';
            bg.innerHTML = `<div class="dmp-modal dmp-aaee-modal"><h3>AAEE 强制偏压调试</h3><div style="opacity:.78; margin-bottom:8px;">“刷新默认”会以该段阶段默认PWM执行一次AAEE采波，实际PWM、反馈电压和温度来自本次固件F8侧带；它不是静态查询。保存手动值只作为下一次AAEE请求，不代表已在硬件生效。</div><div class="row"><b id="dmp-aaee-edit-stage">编辑段：S${editStage}</b><button class="dmp-btn" data-aaee-act="read-all">刷新三段默认</button><span id="dmp-aaee-bias-status" style="opacity:.75;"></span></div><div style="overflow:auto; max-height:330px;"><table style="width:100%; border-collapse:collapse;"><thead><tr><th>段</th><th>APD PWM / 反馈</th><th>LD PWM / 反馈</th><th>温度</th><th>操作</th></tr></thead><tbody id="dmp-aaee-bias-rows"></tbody></table></div><div class="row"><label>手动 APD PWM <input id="dmp-aaee-edit-apd" type="number" min="0" max="479" value="0" style="width:74px;"></label><label>手动 LD PWM <input id="dmp-aaee-edit-ld" type="number" min="0" max="479" value="0" style="width:74px;"></label><button class="dmp-btn" data-aaee-act="save">保存 S${editStage} 手动值</button><button class="dmp-btn" data-aaee-act="clear">清除 S${editStage} 手动值</button><button class="dmp-btn" data-aaee-act="close">关闭</button></div></div>`;
            document.body.appendChild(bg);
            const rows = bg.querySelector('#dmp-aaee-bias-rows');
            const status = bg.querySelector('#dmp-aaee-bias-status');
            const editLabel = bg.querySelector('#dmp-aaee-edit-stage');
            const apdInput = bg.querySelector('#dmp-aaee-edit-apd');
            const ldInput = bg.querySelector('#dmp-aaee-edit-ld');
            const saveBtn = bg.querySelector('[data-aaee-act="save"]');
            const clearBtn = bg.querySelector('[data-aaee-act="clear"]');
            const close = () => bg.remove();
            const valueText = (value) => this._hasFiniteNumber(value) ? String(Math.round(Number(value))) : '--';
            const tempText = (value) => this._hasFiniteNumber(value) ? `${(Number(value) / 10).toFixed(1)}℃` : '--';
            const setCurrentStage = (stage) => {
                const s = this._normalizeAaeeForceStage(stage);
                this._aaeeForceStage = s;
                const select = this._root && this._root.querySelector('#dmp-aaee-force-stage');
                if (select) select.value = String(s);
                this._persistUiState();
                this._updateAaeeStageBadge(s);
            };
            const syncEditor = (stage, useActual) => {
                editStage = this._normalizeAaeeForceStage(stage);
                const configured = this._aaeeManualBias[editStage] || { enabled: false, apd: 0, ld: 0 };
                const observed = this._aaeeObservedBias[editStage] || {};
                apdInput.value = useActual && this._hasFiniteNumber(observed.applied_apd_pwm) ? observed.applied_apd_pwm : (configured.enabled ? configured.apd : 0);
                ldInput.value = useActual && this._hasFiniteNumber(observed.applied_ld_pwm) ? observed.applied_ld_pwm : (configured.enabled ? configured.ld : 0);
                editLabel.textContent = `编辑段：S${editStage}`;
                saveBtn.textContent = `保存 S${editStage} 手动值`;
                clearBtn.textContent = `清除 S${editStage} 手动值`;
            };
            const renderRows = () => {
                rows.innerHTML = [0, 1, 2].map((stage) => {
                    const configured = this._aaeeManualBias[stage] || { enabled: false, apd: 0, ld: 0 };
                    const observed = this._aaeeObservedBias[stage] || {};
                    const requestApd = configured.enabled ? configured.apd : '默认';
                    const requestLd = configured.enabled ? configured.ld : '默认';
                    const active = stage === this._aaeeForceStage ? ' style="background:rgba(0,212,255,0.10);"' : '';
                    return `<tr data-stage="${stage}"${active}><td><b>S${stage}</b>${stage === this._aaeeForceStage ? ' 当前' : ''}</td><td>请求 ${requestApd}<br><span style="opacity:.75;">实际 ${valueText(observed.applied_apd_pwm)} / FB ${valueText(observed.apd_vol)}</span></td><td>请求 ${requestLd}<br><span style="opacity:.75;">实际 ${valueText(observed.applied_ld_pwm)} / FB ${valueText(observed.ld_vol)}</span></td><td>${tempText(observed.mcu_temp_x10)}</td><td><button class="dmp-btn" data-aaee-act="read" data-stage="${stage}">刷新默认</button> <button class="dmp-btn" data-aaee-act="verify" data-stage="${stage}">验证</button> <button class="dmp-btn" data-aaee-act="fill" data-stage="${stage}">带入</button></td></tr>`;
                }).join('');
            };
            const recordObserved = (stage, requested, result) => {
                const item = this._recordAaeeObservedResult(result, stage, requested);
                const actualStage = item.stage;
                const observed = item.observed;
                status.textContent = observed.apply_confirmed
                    ? `S${actualStage} 固件已确认应用`
                    : (observed.telemetry_complete ? `S${actualStage} PWM不一致` : `S${actualStage} 侧带不完整，未确认应用`);
                this._updateAaeeStageBadge(actualStage);
                renderRows();
            };
            const readStage = async (stage, useManual) => {
                const s = this._normalizeAaeeForceStage(stage);
                const requested = useManual ? this._readAaeeBiasPwm(s) : { apd: 0, ld: 0 };
                status.textContent = `读取 S${s}…`;
                const result = await this._protocolOnceFromPanel('legacy_wave', s, { useDefaultBias: !useManual });
                if (result) recordObserved(s, requested, result);
            };
            bg.addEventListener('click', async (event) => {
                const button = event.target.closest('[data-aaee-act]');
                if (!button) return;
                const action = button.dataset.aaeeAct;
                if (action === 'close') return close();
                if (action === 'read-all') {
                    button.disabled = true;
                    for (const stage of [0, 1, 2]) await readStage(stage, false);
                    button.disabled = false;
                    return;
                }
                const stage = this._normalizeAaeeForceStage(button.dataset.stage);
                if (action === 'read') return readStage(stage, false);
                if (action === 'verify') return readStage(stage, true);
                if (action === 'fill') {
                    const observed = this._aaeeObservedBias[stage] || {};
                    if (!this._hasFiniteNumber(observed.applied_apd_pwm) || !this._hasFiniteNumber(observed.applied_ld_pwm)) {
                        status.textContent = `请先读取或验证 S${stage}，再带入实际PWM`;
                        return;
                    }
                    setCurrentStage(stage);
                    syncEditor(stage, true);
                    renderRows();
                    status.textContent = `已带入 S${stage} 实际PWM，可修改后保存`;
                    return;
                }
                if (action === 'save') {
                     delete this._aaeeObservedBias[editStage];
                    const apd = Math.max(0, Math.min(479, Number(apdInput.value) || 0));
                    const ld = Math.max(0, Math.min(479, Number(ldInput.value) || 0));
                    this._aaeeManualBias[editStage] = { enabled: true, apd, ld };
                     this._persistAaeeBiasState();
                    setCurrentStage(editStage);
                    renderRows();
                    status.textContent = `S${editStage} 已保存待发请求；AAEE采波后以实际PWM确认`;
                    return;
                }
                if (action === 'clear') {
                     delete this._aaeeObservedBias[editStage];
                    this._aaeeManualBias[editStage] = { enabled: false, apd: 0, ld: 0 };
                     this._persistAaeeBiasState();
                    syncEditor(editStage, false);
                    renderRows();
                    status.textContent = `S${editStage} 已恢复默认PWM`;
                }
            });
            syncEditor(editStage, false);
            renderRows();
        },

        async _protocolOnceFromPanel(functionName, requestedStage = null, options = {}) {
            if (this._snapshotInFlight) return null;
            if (!(await this._requireSerialReady('range_snapshot', functionName || '协议采集'))) return null;
            this._snapshotInFlight = true;
            const deviceId = String(this._currentDeviceId() || 'j5a10_f_1200m').trim() || 'j5a10_f_1200m';
            const aaeeStage = functionName === 'legacy_wave' && requestedStage != null
                ? this._normalizeAaeeForceStage(requestedStage)
                : this._readAaeeForceStage();
            let aaeeBias;
            if (functionName === 'legacy_wave') {
                if (options.useDefaultBias || options.readOnly) {
                    aaeeBias = { apd: 0, ld: 0 };
                } else {
                    aaeeBias = this._readAaeeBiasPwm(aaeeStage);
                }
            } else {
                aaeeBias = { apd: 0, ld: 0 };
            }
            const params = functionName === 'legacy_wave'
                ? {
                    timeout_ms: 2500,
                    max_d_len: 4096,
                    poll_hex: this._aaeePollHex(aaeeStage, aaeeBias),
                    apd_pwm: aaeeBias.apd,
                    ld_pwm: aaeeBias.ld,
                    stage: aaeeStage,
                    force_stage: aaeeStage,
                    send_handshake: false,
                    require_handshake_ack: false,
                    note: `AAEE force_stage=S${aaeeStage} apd=${aaeeBias.apd} ld=${aaeeBias.ld}`,
                }
                : {};
            this._setFuncStatus('range_snapshot', `${functionName} 执行中...`);
            try {
                const wantsRecord = this._readRecordEnabled();
                const manualSession = wantsRecord ? await this._ensureManualRecordSession('range_snapshot') : false;
                const saveRecord = !!manualSession;
                const manualSessionId = Number(manualSession);
                if (saveRecord && Number.isFinite(manualSessionId) && manualSessionId > 0) {
                    params.session_id = manualSessionId;
                    params.debug_session_id = manualSessionId;
                    params.source_tab = 'range_snapshot';
                    params.func_tab = 'range_snapshot';
                    params.record_type = functionName === 'legacy_wave' ? 'forceStage100' : 'range_snapshot';
                }
                const r = await API.slipway.measureOnce({
                    ...params,
                    device_id: deviceId,
                    function: functionName,
                    source_tab: 'range_snapshot',
                    func_tab: 'range_snapshot',
                    record_type: functionName === 'legacy_wave' ? 'forceStage100' : 'range_snapshot',
                    save_record: saveRecord,
                    record_enabled: saveRecord,
                });
                const ok = !!(r && r.success) && this._resultPayload(r).success !== false;
                let summary = this._summarizeResult(r);
                if (functionName === 'legacy_wave' && r) {
                    summary = this._formatAaeeAppliedStatus(r, aaeeStage, aaeeBias);
                    const responseStage = this._hasFiniteNumber(this._resultPayload(r).stage_index)
                        ? this._resultPayload(r).stage_index
                        : aaeeStage;
                    this._updateAaeeStageBadge(responseStage);
                }
                this._setFuncStatus('range_snapshot', summary, ok ? 'ok' : 'err');
                this._maybeIngestResult(r, 'range_snapshot');
                return r;
            } catch (e) {
                this._setFuncStatus('range_snapshot', '异常: ' + (e && e.message ? e.message : e), 'err');
                return null;
            } finally {
                this._snapshotInFlight = false;
            }
        },

        async _toggleSnapshotLoop(functionName = 'legacy_wave') {
            if (this._snapshotLoopTimer) {
                clearTimeout(this._snapshotLoopTimer);
                this._snapshotLoopTimer = null;
                this._setFuncStatus('range_snapshot', '连续已停止');
                this._renderFuncControls();
                return;
            }
            if (!(await this._requireSerialReady('range_snapshot', '连续采波'))) return;
            this._snapshotLoopFunction = String(functionName || 'legacy_wave');
            const loopLabel = this._snapshotLoopFunction === 'range_snapshot' ? '现场长帧' : `AAEE S${this._readAaeeForceStage()}`;
            const interval = Math.max(200, this._readRangeIntervalMs());
            this._snapshotLoopStats = { ok: 0, fail: 0, startTs: Date.now(), lastRttMs: 0 };
            const tick = async () => {
                if (!this._snapshotLoopTimer || !this._visible) return;
                if (this._snapshotInFlight) {
                    this._snapshotLoopTimer = setTimeout(tick, interval);
                    return;
                }
                const loopFunction = this._snapshotLoopFunction || 'legacy_wave';
                const roundStart = Date.now();
                const r = await this._protocolOnceFromPanel(loopFunction);
                const roundMs = Date.now() - roundStart;
                if (!this._snapshotLoopTimer || !this._visible) return;
                const text = this._funcStatus.range_snapshot || '';
                const ok = !!(r && r.success) && this._resultPayload(r).success !== false;
                if (ok) this._snapshotLoopStats.ok += 1;
                else this._snapshotLoopStats.fail += 1;
                this._snapshotLoopStats.lastRttMs = roundMs;
                const elapsed = Math.max(0.001, (Date.now() - this._snapshotLoopStats.startTs) / 1000);
                const hz = (this._snapshotLoopStats.ok + this._snapshotLoopStats.fail) / elapsed;
                // 自适应: 等回包后立刻发, 间隔 = max(用户设的 interval, RTT*1.05).
                // 这样 RTT < interval 时按 interval 节奏, RTT > interval 时按 RTT 自然延后, 不会"死等"
                const adaptiveDelay = Math.max(interval, Math.round(roundMs * 1.05));
                this._setFuncStatus('range_snapshot', `${loopLabel} Hz=${hz.toFixed(2)} ok=${this._snapshotLoopStats.ok} fail=${this._snapshotLoopStats.fail} RTT=${roundMs}ms 间隔=${adaptiveDelay}ms | ${text}`, ok ? 'ok' : 'err');
                if (this._snapshotLoopTimer) {
                    this._snapshotLoopTimer = setTimeout(tick, adaptiveDelay);
                }
            };
            this._snapshotLoopTimer = setTimeout(tick, 10);
            this._setFuncStatus('range_snapshot', `${loopLabel} 连续采波中 interval≥${interval}ms (自适应 RTT)`);
            this._renderFuncControls();
        },

        async _queryPanelHistory() {
            if (!this._historyMode) this._toggleHistoryMode();
            else this._loadHistory(0);
            this._setFuncStatus(this._funcTab, '已切换/刷新历史模式');
        },

        _openProtocolManager() {
            if (window.App && typeof App.navigate === 'function') {
                App.navigate('protocol_manager');
                this._setFuncStatus(this._funcTab, '已打开协议管理');
            }
        },

        _renderAccumUi() {
            if (!this._root) return;
            const singleBtn = this._root.querySelector('[data-act="tab-single"]');
            const accumBtn = this._root.querySelector('[data-act="tab-accum"]');
            const singlePanel = this._root.querySelector('#dmp-wave-tab-single');
            const accumPanel = this._root.querySelector('#dmp-wave-tab-accum');
            const accumStatus = this._root.querySelector('#dmp-accum-status');
            const accumMeta = this._root.querySelector('#dmp-accum-meta');
            const accumEnable = this._root.querySelector('#dmp-accum-enable');
            const accumMode = this._root.querySelector('#dmp-accum-mode');
            const accumAutoCount = this._root.querySelector('#dmp-accum-auto-count');
            const chartTitle = this._root.querySelector('#dmp-chart-title');
            const fieldsLegend = this._root.querySelector('#dmp-fields-legend');
            const isFastTab = this._normalizeFuncTab(this._funcTab) === 'fast_range';
            if (chartTitle) chartTitle.textContent = isFastTab ? '📈 快速测距趋势' : '📈 ADC 波形';
            const isAccum = this._chartTab === 'accum';
            if (singleBtn) singleBtn.style.display = isFastTab ? 'none' : '';
            if (accumBtn) accumBtn.style.display = isFastTab ? 'none' : '';
            if (fieldsLegend) fieldsLegend.style.display = isFastTab ? 'none' : '';
            if (isFastTab) {
                if (singlePanel) singlePanel.style.display = 'none';
                if (accumPanel) accumPanel.style.display = 'none';
                if (accumStatus) accumStatus.textContent = '快速测距：显示最近距离趋势';
                return;
            }
            if (singleBtn) singleBtn.classList.toggle('active', !isAccum);
            if (accumBtn) accumBtn.classList.toggle('active', isAccum);
            if (singlePanel) singlePanel.style.display = isAccum ? 'none' : 'flex';
            if (accumPanel) accumPanel.style.display = isAccum ? 'flex' : 'none';
            if (accumEnable) accumEnable.checked = !!this._accumEnabled;
            if (accumMode) accumMode.value = this._accumMode;
            if (accumAutoCount) {
                accumAutoCount.value = String(this._accumAutoRecentCount);
                accumAutoCount.disabled = this._accumMode !== 'auto';
            }
            const acc = this._buildAccumWave();
            if (accumStatus) {
                const modeText = this._accumMode === 'auto' ? `自动最近 ${this._accumAutoRecentCount} 条` : '手动勾选';
                accumStatus.textContent = isAccum ? `累加模式 · ${modeText} · 已选 ${acc.selectedCount} 条 · 有效 ${acc.count} 条` : '单波形模式';
            }
            if (accumMeta) {
                if (!this._accumEnabled) {
                    accumMeta.textContent = this._accumMode === 'auto'
                        ? `关闭中 · 开启后自动取最近 ${this._accumAutoRecentCount} 条`
                        : '关闭中 · 请手动勾选要累加的记录';
                } else if (this._accumMode === 'auto') {
                    accumMeta.textContent = `自动累加最近 ${this._accumAutoRecentCount} 条 · 当前有效 ${acc.count} 条`;
                } else {
                    accumMeta.textContent = `手动累加已选 ${acc.selectedCount} 条 · 当前有效 ${acc.count} 条`;
                }
            }
        },

        // 选一个"对人眼有意义"的索引来跟峰:
        //   1) 优先用后端给的 peak_index, 前提是它不落在 trigger 区且 amp 显著
        //   2) 否则在 wave[TRIGGER_SKIP..] 里找一个 argmax (跳过 wave[0..1] 的同步标记)
        //   3) 找不到 (空波形) 返回 null
        _pickFollowIndex(point, wave) {
            const TRIGGER_SKIP = 2;
            if (!wave || !wave.length) return null;
            const peak = Number(point && point.peak_index);
            const amp = Number(point && point.amplitude);
            if (Number.isFinite(peak) && peak >= TRIGGER_SKIP && peak < wave.length
                && Number.isFinite(amp) && amp > 30) {
                return peak;
            }
            // 回退: 跳过 trigger 区找全局 argmax
            let mvIdx = TRIGGER_SKIP, mv = wave[TRIGGER_SKIP] ?? 0;
            for (let i = TRIGGER_SKIP + 1; i < wave.length; i++) {
                if (wave[i] > mv) { mv = wave[i]; mvIdx = i; }
            }
            return mvIdx;
        },

        _bindCanvasMouse(root) {
            const canvas = root.querySelector('#dmp-wave-chart');
            if (!canvas) return;
            this._interact = { mode: null, startX: 0, currentX: 0, vs0: 0, ve0: 0 };
            this._hoverX = null;

            const pxToIndex = (clientX) => {
                const g = this._geom;
                if (!g) return null;
                const rect = canvas.getBoundingClientRect();
                const x = clientX - rect.left;
                if (x < g.padL) return g.start;
                if (x > g.padL + g.plotW) return g.end - 1;
                const ratio = (x - g.padL) / g.plotW;
                return g.start + ratio * (g.sliceLen - 1);
            };

            canvas.addEventListener('wheel', (e) => {
                const g = this._geom;
                const wave = this._currentWave();
                if (!g || !wave.length) return;
                e.preventDefault();
                const focus = pxToIndex(e.clientX);
                if (focus == null) return;
                const factor = e.deltaY > 0 ? 1.25 : 0.8;  // 向下=缩小, 向上=放大
                const newSpan = Math.max(8, Math.min(wave.length, Math.round((g.end - g.start) * factor)));
                const leftRatio = (focus - g.start) / Math.max(1, g.end - g.start);
                let ns = Math.round(focus - leftRatio * newSpan);
                let ne = ns + newSpan;
                if (ns < 0) { ns = 0; ne = newSpan; }
                if (ne > wave.length) { ne = wave.length; ns = Math.max(0, ne - newSpan); }
                this._setViewport(ns, ne, { user: true });
            }, { passive: false });

            canvas.addEventListener('mousedown', (e) => {
                if (e.button !== 0) return;
                const g = this._geom;
                if (!g) return;
                this._interact = {
                    mode: e.shiftKey ? 'box' : 'pan',
                    startX: e.clientX,
                    currentX: e.clientX,
                    vs0: g.start,
                    ve0: g.end,
                };
                canvas.style.cursor = e.shiftKey ? 'crosshair' : 'grabbing';
                e.preventDefault();
            });

            window.addEventListener('mousemove', (e) => {
                const it = this._interact;
                const g = this._geom;
                if (!g) return;
                this._hoverX = e.clientX;
                if (!it || !it.mode) {
                    this._renderWaveform();
                    return;
                }
                if (it.mode === 'pan') {
                    const dxPx = e.clientX - it.startX;
                    const dxIdx = -Math.round((dxPx / g.plotW) * (it.ve0 - it.vs0));
                    const wave = this._currentWave();
                    let ns = it.vs0 + dxIdx;
                    let ne = it.ve0 + dxIdx;
                    if (ns < 0) { ne -= ns; ns = 0; }
                    if (ne > wave.length) { ns -= (ne - wave.length); ne = wave.length; }
                    this._setViewport(Math.max(0, ns), Math.min(wave.length, ne), { user: true });
                } else {
                    it.currentX = e.clientX;
                    this._renderWaveform();
                }
            });

            window.addEventListener('mouseup', (e) => {
                const it = this._interact;
                if (!it || !it.mode) return;
                canvas.style.cursor = 'crosshair';
                if (it.mode === 'box') {
                    const a = pxToIndex(it.startX);
                    const b = pxToIndex(e.clientX);
                    if (a != null && b != null) {
                        let ns = Math.round(Math.min(a, b));
                        let ne = Math.round(Math.max(a, b));
                        if (ne - ns >= 4) this._setViewport(ns, ne, { user: true });
                    }
                }
                this._interact = { mode: null, startX: 0, currentX: 0, vs0: 0, ve0: 0 };
                this._renderWaveform();
            });

            canvas.addEventListener('dblclick', () => this.resetZoom());

            canvas.addEventListener('mouseleave', () => {
                this._hoverX = null;
                this._renderWaveform();
            });
        },

        _setViewport(start, end, options = {}) {
            if (options.user) this._viewportUserLocked = true;
            const startEl = this._root && this._root.querySelector('#dmp-wave-start');
            const endEl = this._root && this._root.querySelector('#dmp-wave-end');
            if (startEl) startEl.value = String(start);
            if (endEl) endEl.value = String(end);
            this._renderWaveform();
        },

        // ==================== visibility ====================

        toggle() { this._visible ? this.hide() : this.show(); },

        show() {
            this._ensureDom();
            this._root.style.display = 'flex';   // 改 flex 让表格区能按面板高自适应
            this._visible = true;
            if (window.DebugWorkspaceLayout) window.DebugWorkspaceLayout.apply();
            try { localStorage.setItem(STORAGE_VISIBLE_KEY, '1'); } catch (e) {}
            this._syncToggleBtn();
            this._renderTable();
            this._renderWaveform();
            // 面板打开后拉会话状态 + 启动 5s 刷新制计时器
            this._refreshSessionStatus();
            if (!this._sessionTimer) {
                this._sessionTimer = setInterval(() => {
                    if (this._visible) this._refreshSessionStatus();
                }, 5000);
            }
        },

        /**
         * 供统一训练平台手动打开某个真实会话。
         * 这里只切换实时面板的查询上下文；不会创建会话、采集波形或修改数据库。
         */
        async openSession(sessionId, funcTab = 'range_snapshot', options = {}) {
            const id = Number(sessionId);
            if (!Number.isInteger(id) || id <= 0) {
                throw new Error('session_id 必须是正整数');
            }
            /*
             * 先冻结历史上下文，再创建/显示浮窗。否则 show() 会先渲染旧实时表，
             * 随后再渲染历史表，超宽表格会产生一次没有意义的主线程长任务。
             */
            this._historyMode = true;
            this._historyPoints = [];
            this._historyTotal = 0;
            this._activeIndex = -1;
            this._waveCache.clear();
            // 从训练台进入时只保留会话条件，避免旧距离/异常/设备筛选隐藏本次记录。
            this._filter = { session_id: id };
            this._ensureDom();
            this._funcTab = this._normalizeFuncTab(funcTab);
            this._syncFuncTabs();
            this._persistUiState();
            this._renderFuncControls();
            if (this._historyLoadTimer) clearTimeout(this._historyLoadTimer);
            this._historyLoadTimer = null;
            this._historyPendingOffset = null;
            this._historyOffset = 0;
            this._syncFilterUiFromState();
            this._renderFilterInfo();
            if (!this._filterOpen) this._toggleFilterBar();
            const historyButton = this._root && this._root.querySelector('#dmp-history-btn');
            if (historyButton) {
                historyButton.style.background = 'rgba(180,140,255,0.22)';
                historyButton.textContent = '📜 历史 ON';
            }
            this.show();
            await this._loadHistory(0);
            if (this._sessionFollowTimer) clearInterval(this._sessionFollowTimer);
            this._sessionFollowTimer = null;
            /* 历史预览默认是单次快照，避免每2秒把分页栏重新刷成“加载中”。
             * 只有自动实采明确传入 follow:true 时，才持续跟随正在写入的新会话。 */
            const follow = options && options.follow === true;
            if (follow) {
                this._sessionFollowTimer = setInterval(() => {
                    if (!this._visible || !this._historyMode || this._historyLoading) return;
                    if (Number(this._filter?.session_id) !== id || this._historyOffset !== 0) return;
                    this._loadHistory(0);
                }, 2000);
            }
            return { success: true, session_id: id, func_tab: this._funcTab, follow };
        },

        hide() {
            if (!this._root) return;
            this._stopDeviceLoops('面板隐藏，连续操作已停止');
            this._root.style.display = 'none';
            this._visible = false;
            if (this._sessionFollowTimer) clearInterval(this._sessionFollowTimer);
            this._sessionFollowTimer = null;
            try { localStorage.setItem(STORAGE_VISIBLE_KEY, '0'); } catch (e) {}
            this._syncToggleBtn();
        },

        _syncToggleBtn() {
            const btn = document.getElementById('toolbar-debug-panel-btn');
            if (!btn) return;
            btn.classList.toggle('active', this._visible);
            btn.style.background = this._visible ? 'rgba(0,255,136,0.18)' : '';
        },

        // ==================== anomaly classifier (mirror of debug_db._classify_anomaly) ====================

        _classifyAnomaly(p) {
            if (!p) return 'sparse';
            if (!p.success) return 'fail';
            if (!this._isHitPoint(p)) return 'no_target';
            const rc = p.reject_code;
            if (rc != null && Number.isFinite(rc)) {
                return ({
                    0x00: 'ok', 0x01: 'early_stop', 0x02: 'drift',
                    0x03: 'seg_limit', 0x04: 'noise_only', 0x05: 'out_of_range',
                    0x06: 'uncal_zero', 0x07: 'saturate',
                })[rc] || ('unknown_' + rc.toString(16));
            }
            const amp = +p.amplitude || 0;
            const base = +p.baseline || 0;
            const cal = +p.cal_dist_raw || 0;
            const stage = +p.stage || 0;
            if (base > 3500) return 'saturate';
            if (cal === 0 && amp < 30) return 'no_target';
            if (cal === 0 && stage >= 3) return 'drift';
            if (cal > 0 && amp < 50) return 'weak';
            if (cal > 0) return 'normal';
            return 'sparse';
        },

        // ==================== session / project ====================

        async _refreshSessionStatus() {
            try {
                const [act, recent, stats] = await Promise.all([
                    API.call('debug_db_session_active'),
                    API.call('debug_db_session_recent_projects', 10),
                    API.call('debug_db_stats'),
                ]);
                this._activeSession = (act && act.success && act.session) ? act.session : null;
                this._recentProjects = (recent && recent.success) ? (recent.projects || []) : [];
                this._renderSessionBar(stats);
            } catch (e) {
                console.warn('[dmp] refresh session failed:', e);
            }
        },

        _renderSessionBar(stats) {
            if (!this._root) return;
            const status = this._root.querySelector('#dmp-session-status');
            const startBtn = this._root.querySelector('#dmp-session-start-btn');
            const endBtn = this._root.querySelector('#dmp-session-end-btn');
            const renameBtn = this._root.querySelector('#dmp-session-rename-btn');
            const projectIn = this._root.querySelector('#dmp-project-input');
            const dl = this._root.querySelector('#dmp-project-list');
            const anomalyEl = this._root.querySelector('#dmp-anomaly-stats');
            const labelInputs = [
                '#dmp-session-category',
                '#dmp-session-expected',
                '#dmp-session-trial-mode',
                '#dmp-session-target-mm',
            ].map(sel => this._root.querySelector(sel)).filter(Boolean);

            if (this._activeSession) {
                const elapsed = Math.max(0, Math.floor(Date.now() / 1000 - this._activeSession.started_at));
                const mm = String(Math.floor(elapsed / 60)).padStart(2, '0');
                const ss = String(elapsed % 60).padStart(2, '0');
                status.innerHTML = '● 会话 #' + this._activeSession.id + ' <b>' + (this._activeSession.project_name || '') + '</b> ' + mm + ':' + ss;
                status.style.color = '#34d399';
                startBtn.style.display = 'none';
                endBtn.style.display = '';
                if (renameBtn) renameBtn.style.display = '';
                if (projectIn && !projectIn.value) projectIn.value = this._activeSession.project_name || '';
                projectIn.disabled = true;
                labelInputs.forEach(el => { el.disabled = false; });
            } else {
                status.textContent = '未开始会话 (勾选入库时按当前 Tab 自动命名)';
                status.style.color = '';
                startBtn.style.display = '';
                endBtn.style.display = 'none';
                if (renameBtn) renameBtn.style.display = 'none';
                projectIn.disabled = false;
                labelInputs.forEach(el => { el.disabled = false; });
            }
            if (dl) {
                dl.innerHTML = (this._recentProjects || []).map(p =>
                    '<option value="' + this._escape(p) + '">'
                ).join('');
            }
            if (anomalyEl && stats && stats.success) {
                anomalyEl.textContent = '总记录 ' + stats.measures + ' / 异常 ' + stats.anomaly + ' / 会话 ' + stats.sessions;
            }
        },

        _escape(s) {
            return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
                '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
            }[c]));
        },

        _numOrNull(value) {
            if (value === null || value === undefined || value === '') return null;
            const n = Number(value);
            return Number.isFinite(n) ? n : null;
        },

        _textOrEmpty(value) {
            return String(value == null ? '' : value).trim();
        },

        _isUnclassifiedValue(value) {
            const text = this._textOrEmpty(value).toLowerCase();
            return !text || text === '--' || text === 'none' || text === 'null'
                || text === 'unknown' || text === 'unknown_model' || text === 'noid'
                || text === '未分类' || text === '__unclassified__' || text === '__blank__';
        },

        _displayDeviceValue(value) {
            return this._isUnclassifiedValue(value) ? '未分类' : this._textOrEmpty(value);
        },

        _matchDeviceFilter(value, filterText) {
            const kw = this._textOrEmpty(filterText);
            if (!kw) return true;
            if (kw === '未分类' || kw === '__unclassified__') return this._isUnclassifiedValue(value);
            return this._textOrEmpty(value).toLowerCase().includes(kw.toLowerCase());
        },

        _signalNorm100Value(row) {
            if (!row) return NaN;
            const direct = this._numOrNull(row.signal_norm100 ?? row.peak_height_norm100 ?? row.signal_margin);
            const peak = this._numOrNull(row.peak_val ?? row.amplitude);
            const noise = this._numOrNull(row.noise_max ?? row.baseline);
            const add = this._numOrNull(row.add_num_wave);
            const table = String(row._db_table || row.db_table || '').trim();
            const isLegacy = table === 'debug_measures' || row.legacy_wave === true;
            let signal = null;
            if (direct !== null && direct > 0) {
                signal = direct;
                if (peak !== null && noise !== null && peak >= noise && Math.abs(direct - peak) <= 1) {
                    signal = Math.max(0, peak - noise);
                }
            } else if (peak !== null && noise !== null && (isLegacy || peak >= noise)) {
                signal = Math.max(0, peak - noise);
            } else if (peak !== null) {
                signal = peak;
            }
            if (signal === null) return NaN;
            if (add !== null && add > 0) return signal * 100.0 / add;
            return signal;
        },

        _mapDbRecordToPoint(it, dbTable, opts = {}) {
            const table = dbTable || it._db_table || it.db_table || '';
            const point = {
                seq: opts.seq ?? it.id,
                db_id: it.id != null ? Number(it.id) : (it.db_id != null ? Number(it.db_id) : null),
                _db_table: table,
                legacy_wave: table === 'debug_measures',
                project_name: it.project_name || '',
                ts: opts.ts ?? ((it.ts || 0) * 1000),
                success: !!it.success,
                hit: it.hit,
                status: it.status || null,
                status_byte: Number(it.status_byte),
                distance_mm: Number(it.distance_mm ?? it.distance ?? it.cal_dist_mm),
                cal_dist_raw: Number(it.cal_dist_raw),
                uncal_dist_mm: Number(it.uncal_dist_mm ?? it.uncal_distance_mm),
                uncal_dist_raw: Number(it.uncal_dist_raw),
                thr_mm: Number(it.thr_mm ?? it.uncal_dist_mm ?? it.uncal_distance_mm),
                thr_raw: Number(it.thr_raw ?? it.uncal_dist_raw),
                pulse_width: Number(it.pulse_width),
                stage: Number(it.stage),
                front_x10: Number(it.front_x10),
                front_dist_raw: Number(it.front_dist_raw),
                front_distance_mm: Number(it.front_distance_mm),
                peak_x10: Number(it.peak_x10),
                peak_dist_raw: Number(it.peak_dist_raw),
                peak_distance_mm: Number(it.peak_distance_mm),
                amplitude: Number(it.amplitude ?? it.signal_norm100 ?? it.peak_val),
                peak_index: Number(it.peak_index ?? it.peak_pos),
                baseline: Number(it.baseline ?? it.noise_max),
                wave_count: Number(it.wave_count),
                quality_x1000: Number(it.quality_x1000),
                dbg_ver: Number(it.dbg_ver),
                stop_reason: Number(it.stop_reason),
                actual_seg_count: Number(it.actual_seg_count ?? it.seg_count),
                drift: Number(it.drift),
                anchor_pos: Number(it.anchor_pos),
                peak_pos: Number(it.peak_pos ?? it.peak_index),
                peak_val: Number(it.peak_val ?? it.amplitude),
                noise_max: Number(it.noise_max ?? it.baseline),
                freq_raw: Number(it.freq_raw),
                add_num_wave: Number(it.add_num_wave),
                apd_vol: Number(it.apd_vol),
                ld_vol: Number(it.ld_vol),
                mcu_temp_x10: Number(it.mcu_temp_x10 ?? it.mcu_temp),
                time_ms: Number(it.time_ms ?? it.host_roundtrip_ms ?? it.firmware_measure_ms),
                measure_type: it.measure_type || '',
                source_tab: it.source_tab || '',
                record_type: it.record_type || '',
                function_name: it.function_name || '',
                device_model: it.device_model || '',
                mcu_uid: it.mcu_uid || it.device_id || '',
                firmware_fingerprint: it.firmware_fingerprint || '',
                app_crc: it.app_crc || '',
                reflectance: it.reflectance,
                target_mm: Number(it.target_mm),
                actual_pos_mm: Number(it.actual_pos_mm),
                error_mm: Number(it.error_mm),
                segment_idx: Number(it.segment_idx),
                sample: Number(it.sample),
                sample_count: Number(it.sample_count),
                func_tab: this._normalizeFuncTab(it.func_tab || it.record_type || it.function_name || it.source_tab || (it.wave_count ? 'range_snapshot' : 'fast_range')),
                protocol_profile_id: it.protocol_profile_id || '',
                anomaly_code: it.anomaly_code,
                user_tag: it.user_tag,
                note: it.note,
                wave_b64: opts.includeWave ? (it.wave_b64 || null) : (it.wave_b64 ? it.wave_b64 : null),
                raw_hex: it.raw_hex || it.raw_response || '',
                db_table: table,
            };
            point._db_table = this._pointDbTable(point);
            point.signal_norm100 = this._signalNorm100Value(point);
            return point;
        },

        _mergeDbRecordIntoPoint(point, item) {
            if (!point || !item) return;
            const mapped = this._mapDbRecordToPoint(item, point._db_table || item._db_table || item.db_table || '', {
                seq: point.seq,
                ts: point.ts,
                includeWave: true,
            });
            Object.assign(point, mapped);
            point.signal_norm100 = this._signalNorm100Value(point);
        },

        async _startSession() {
            const projectIn = this._root && this._root.querySelector('#dmp-project-input');
            const project = (projectIn && projectIn.value || '').trim();
            if (!project) {
                projectIn && projectIn.focus();
                alert('请先输入项目名');
                return;
            }
            try {
                const label = this._persistSessionLabelDraft();
                const r = await API.call('debug_db_session_start', project, 'manual-debug-record: 由调试浮窗手动开启' + this._labelToken(label));
                if (!r || !r.success) {
                    alert('开会话失败: ' + (r && r.error || 'unknown'));
                    return;
                }
                await this._syncSessionLabel(r.session_id || r.id, 'manual-start');
                await this._refreshSessionStatus();
            } catch (e) {
                alert('开会话异常: ' + e);
            }
        },

        async _endSession() {
            if (!this._activeSession) return;
            if (!confirm('结束当前会话 #' + this._activeSession.id + ' (' + this._activeSession.project_name + ')?')) return;
            try {
                await API.call('debug_db_session_end', this._activeSession.id);
                await this._refreshSessionStatus();
            } catch (e) {
                alert('结束会话异常: ' + e);
            }
        },

        async _renameSession(sessionId, currentName, onDone) {
            const sid = Number(sessionId);
            if (!Number.isFinite(sid) || sid <= 0) return;
            const nextName = prompt('修改会话名称', currentName || '');
            if (nextName === null) return;
            const name = nextName.trim();
            if (!name) {
                alert('会话名称不能为空');
                return;
            }
            if (name === (currentName || '').trim()) return;
            try {
                const r = await API.call('debug_db_session_update_project_name', sid, name);
                if (!r || !r.success) {
                    alert('改名失败: ' + (r && r.error || 'unknown'));
                    return;
                }
                if (this._activeSession && Number(this._activeSession.id) === sid) {
                    this._activeSession.project_name = name;
                    const projectIn = this._root && this._root.querySelector('#dmp-project-input');
                    if (projectIn) projectIn.value = name;
                }
                if (typeof onDone === 'function') onDone(name, r);
                await this._refreshSessionStatus();
            } catch (e) {
                alert('改名异常: ' + e);
            }
        },

        // ==================== filter ====================

        _toggleFilterBar() {
            this._filterOpen = !this._filterOpen;
            const bar = this._root && this._root.querySelector('#dmp-filter-bar');
            if (bar) bar.style.display = this._filterOpen ? '' : 'none';
        },

        _readFilterFromUI() {
            if (!this._root) return {};
            const q = (sel) => this._root.querySelector(sel);
            const num = (el) => {
                const v = el && el.value;
                if (v == null || v === '') return undefined;
                const n = Number(v);
                return Number.isFinite(n) ? n : undefined;
            };
            const sel = q('#dmp-flt-anomaly');
            const anomList = sel ? Array.from(sel.selectedOptions).map(o => o.value) : [];
            return {
                range: q('#dmp-flt-range') ? q('#dmp-flt-range').value : '',
                anomaly: anomList.length ? anomList.join(',') : '',
                dist_min: num(q('#dmp-flt-dist-min')),
                dist_max: num(q('#dmp-flt-dist-max')),
                amp_min: num(q('#dmp-flt-amp-min')),
                amp_max: num(q('#dmp-flt-amp-max')),
                id_min: num(q('#dmp-flt-id-min')),
                id_max: num(q('#dmp-flt-id-max')),
                mcu_uid: q('#dmp-flt-mcu-uid') ? q('#dmp-flt-mcu-uid').value.trim() : '',
                device_model: q('#dmp-flt-device-model') ? q('#dmp-flt-device-model').value.trim() : '',
                note_keyword: q('#dmp-flt-kw') ? q('#dmp-flt-kw').value : '',
            };
        },

        _syncFilterUiFromState() {
            if (!this._root) return;
            const f = this._filter || {};
            const setValue = (sel, value) => {
                const el = this._root.querySelector(sel);
                if (el) el.value = value == null ? '' : String(value);
            };
            setValue('#dmp-flt-range', f.range || '');
            setValue('#dmp-flt-dist-min', f.dist_min);
            setValue('#dmp-flt-dist-max', f.dist_max);
            setValue('#dmp-flt-amp-min', f.amp_min);
            setValue('#dmp-flt-amp-max', f.amp_max);
            setValue('#dmp-flt-id-min', f.id_min);
            setValue('#dmp-flt-id-max', f.id_max);
            setValue('#dmp-flt-mcu-uid', f.mcu_uid || '');
            setValue('#dmp-flt-device-model', f.device_model || '');
            setValue('#dmp-flt-kw', f.note_keyword || '');
            const anom = this._root.querySelector('#dmp-flt-anomaly');
            if (anom) {
                const selected = new Set(String(f.anomaly || '').split(',').filter(Boolean));
                Array.from(anom.options).forEach(o => { o.selected = selected.has(o.value); });
            }
        },

        _applyFilter() {
            this._filter = this._readFilterFromUI();
            this._renderFilterInfo();
            if (this._historyMode) {
                this._requestHistoryLoad(0);
            } else {
                this._renderTable();
                this._renderHistoryPager();
            }
        },

        _resetFilter() {
            if (!this._root) return;
            this._root.querySelectorAll('#dmp-filter-bar input, #dmp-filter-bar select').forEach((el) => {
                if (el.tagName === 'SELECT' && el.multiple) {
                    Array.from(el.options).forEach(o => o.selected = false);
                } else if (el.tagName === 'SELECT') {
                    el.value = '';
                } else {
                    el.value = '';
                }
            });
            this._filter = {};
            this._renderFilterInfo();
            if (this._historyMode) this._requestHistoryLoad(0);
            else this._renderTable();
        },

        _renderFilterInfo() {
            const info = this._root && this._root.querySelector('#dmp-filter-info');
            if (!info) return;
            const f = this._filter || {};
            const parts = [];
            if (f.range) parts.push('范围=' + f.range);
            if (f.anomaly) parts.push('异常=' + f.anomaly);
            if (f.dist_min != null) parts.push('距离≥' + f.dist_min);
            if (f.dist_max != null) parts.push('距离≤' + f.dist_max);
            if (f.amp_min != null) parts.push('幅值≥' + f.amp_min);
            if (f.amp_max != null) parts.push('幅值≤' + f.amp_max);
            if (f.id_min != null) parts.push('ID≥' + f.id_min);
            if (f.id_max != null) parts.push('ID≤' + f.id_max);
            if (f.session_id != null) parts.push('会话#' + f.session_id);
            if (f.mcu_uid) parts.push('设备ID=' + f.mcu_uid);
            if (f.device_model) parts.push('机型=' + f.device_model);
            if (f.note_keyword) parts.push('关键字=' + f.note_keyword);
            info.textContent = parts.length ? '已用 ' + parts.length + ' 个条件: ' + parts.join(', ') : '';
        },

        // 实时模式下用客户端过滤决定哪些点显示
        _passFilter(p) {
            const f = this._filter || {};
            if (f.anomaly) {
                const set = new Set(f.anomaly.split(','));
                if (!set.has(p.anomaly_code || 'sparse')) return false;
            }
            if (f.dist_min != null && !(p.distance_mm >= f.dist_min)) return false;
            if (f.dist_max != null && !(p.distance_mm <= f.dist_max)) return false;
            if (f.amp_min != null && !(p.amplitude >= f.amp_min)) return false;
            if (f.amp_max != null && !(p.amplitude <= f.amp_max)) return false;
            if (f.mcu_uid && !this._matchDeviceFilter(p.mcu_uid, f.mcu_uid)) return false;
            if (f.device_model && !this._matchDeviceFilter(p.device_model, f.device_model)) return false;
            if (f.note_keyword) {
                const kw = String(f.note_keyword).toLowerCase();
                const note = (p.note || '') + ' ' + (p.user_tag || '') + ' ' + (p.project_name || '')
                    + ' ' + (p.mcu_uid || '') + ' ' + (p.device_model || '');
                if (!note.toLowerCase().includes(kw)) return false;
            }
            return true;
        },

        // ==================== history mode ====================

        _normalizeHistoryPageSize(value) {
            const n = Number(value);
            if (!Number.isFinite(n)) return 50;
            if (n <= 50) return 50;
            return 100;
        },

        _historyPageCount() {
            const total = Math.max(0, Number(this._historyTotal) || 0);
            const pageSize = Math.max(1, Number(this._historyPageSize) || 100);
            return total ? Math.ceil(total / pageSize) : 0;
        },

        _historyLastOffset() {
            const pageCount = this._historyPageCount();
            const pageSize = Math.max(1, Number(this._historyPageSize) || 100);
            return pageCount > 0 ? (pageCount - 1) * pageSize : 0;
        },

        _setHistoryPageSize(value) {
            const next = this._normalizeHistoryPageSize(value);
            if (next === this._historyPageSize) return;
            this._historyPageSize = next;
            this._historyOffset = 0;
            try { localStorage.setItem(STORAGE_HISTORY_PAGE_SIZE_KEY, String(next)); } catch (e) {}
            if (this._historyMode) this._requestHistoryLoad(0);
            else this._renderHistoryPager();
        },

        _jumpHistoryPage(value) {
            const input = this._root && this._root.querySelector('#dmp-history-page-input');
            const raw = value != null ? value : (input && input.value);
            const pageNo = Math.max(1, Math.floor(Number(raw) || 1));
            const pageCount = this._historyPageCount();
            const clampedPage = pageCount ? Math.min(pageNo, pageCount) : 1;
            const pageSize = Math.max(1, Number(this._historyPageSize) || 100);
            this._requestHistoryLoad((clampedPage - 1) * pageSize);
        },

        _requestHistoryLoad(offset = 0, delayMs = 45) {
            const nextOffset = Math.max(0, Number.isFinite(Number(offset)) ? Math.floor(Number(offset)) : 0);
            this._historyLoadSeq += 1;  // immediately retire any in-flight page response
            this._historyPendingOffset = nextOffset;
            this._historyOffset = nextOffset;
            this._historyLoading = true;
            this._renderHistoryPager();
            if (this._historyLoadTimer) clearTimeout(this._historyLoadTimer);
            this._historyLoadTimer = setTimeout(() => {
                const pending = this._historyPendingOffset;
                this._historyLoadTimer = null;
                this._historyPendingOffset = null;
                this._loadHistory(pending);
            }, delayMs);
        },

        async _toggleHistoryMode() {
            this._historyMode = !this._historyMode;
            if (!this._historyMode && this._sessionFollowTimer) {
                clearInterval(this._sessionFollowTimer);
                this._sessionFollowTimer = null;
            }
            const btn = this._root && this._root.querySelector('#dmp-history-btn');
            if (btn) {
                btn.style.background = this._historyMode ? 'rgba(180,140,255,0.22)' : '';
                btn.textContent = this._historyMode ? '📜 历史 ON' : '📜 历史';
            }
            if (this._historyMode) {
                if (!Object.keys(this._filter || {}).length) this._toggleFilterBar();
                await this._loadHistory(0);
            } else {
                this._renderTable();
            }
        },

        async _loadHistory(offset = 0) {
            try {
                const loadSeq = ++this._historyLoadSeq;
                const nextOffset = Math.max(0, Number.isFinite(Number(offset)) ? Math.floor(Number(offset)) : 0);
                this._historyOffset = nextOffset;
                this._historyLoading = true;
                this._renderHistoryPager();
                const filters = { ...(this._filter || {}) };
                const tab = this._normalizeFuncTab(this._funcTab);
                let apiName = 'debug_db_query';
                let dbTable = 'debug_measures';
                let args = [filters, this._historyPageSize, this._historyOffset, 'id_desc', false];
                let fallbackLegacy = false;
                if (tab === 'slipway') {
                    filters.source_tab = 'slipway';
                    filters.record_type = 'slipway';
                    apiName = 'debug_db_query_range_snapshots';
                    dbTable = 'range_snapshots';
                    args = [filters, this._historyPageSize, this._historyOffset, false];
                    fallbackLegacy = true;
                } else if (tab === 'slipway_aaee') {
                    filters.source_tab = 'slipway';
                    filters.record_type = 'slipway_aaee';
                    apiName = 'debug_db_query_range_snapshots';
                    dbTable = 'range_snapshots';
                    args = [filters, this._historyPageSize, this._historyOffset, false];
                } else if (tab === 'fast_range') {
                    filters.source_tab = 'fast_range';
                    apiName = 'debug_db_query_fast_range';
                    dbTable = 'fast_range_records';
                    args = [filters, this._historyPageSize, this._historyOffset];
                } else if (tab === 'range_snapshot') {
                    filters.source_tab = 'range_snapshot,forceStage,forceStage100';
                    apiName = 'debug_db_query_range_snapshots';
                    dbTable = 'range_snapshots';
                    args = [filters, this._historyPageSize, this._historyOffset, false];
                    fallbackLegacy = true;
                }
                let r = await API.call(apiName, ...args);
                let effectiveTable = dbTable;
                if (fallbackLegacy && r && r.success && Number(r.total || 0) === 0 && filters.session_id != null) {
                    if (tab === 'slipway') {
                        const aaeeFilters = { ...(this._filter || {}), source_tab: 'slipway', record_type: 'slipway_aaee' };
                        const rr = await API.call('debug_db_query_range_snapshots', aaeeFilters, this._historyPageSize, this._historyOffset, false);
                        if (rr && rr.success && Number(rr.total || 0) > 0) {
                            r = rr;
                            effectiveTable = 'range_snapshots';
                            this._funcTab = 'slipway_aaee';
                            this._syncFuncTabs();
                            this._persistUiState();
                        }
                    } else {
                        const legacyFilters = { ...(this._filter || {}) };
                        r = await API.call('debug_db_query', legacyFilters, this._historyPageSize, this._historyOffset, 'id_desc', false);
                        effectiveTable = 'debug_measures';
                    }
                }
                if (loadSeq !== this._historyLoadSeq) return;
                if (!r || !r.success) {
                    this._historyLoading = false;
                    this._renderHistoryPager();
                    alert('查询历史失败: ' + (r && r.error || 'unknown'));
                    return;
                }
                const newPts = (r.items || []).map(it => this._mapDbRecordToPoint(it, effectiveTable, { includeWave: false }));
                this._historyPoints = newPts;
                this._activeIndex = -1;
                this._historyAlgoStatus = '';
                this._historyTotal = r.total || this._historyPoints.length;
                this._historyLoading = false;
                this._renderHistoryPager();
                const render = () => {
                    if (loadSeq !== this._historyLoadSeq) return;
                    this._renderTable();
                    const tableWrap = this._root && this._root.querySelector('#dmp-table-wrap');
                    if (tableWrap) tableWrap.scrollTop = 0;
                };
                if (typeof window !== 'undefined' && window.requestAnimationFrame) window.requestAnimationFrame(render);
                else render();
            } catch (e) {
                this._historyLoading = false;
                this._renderHistoryPager();
                alert('查询历史异常: ' + e);
            }
        },

        _renderHistoryPager() {
            const pager = this._root && this._root.querySelector('#dmp-history-pager');
            const info = this._root && this._root.querySelector('#dmp-filter-info');
            if (!this._historyMode) {
                if (pager) {
                    pager.style.display = 'none';
                    pager.innerHTML = '';
                }
                return;
            }
            const target = pager || info;
            if (!target) return;
            const total = Math.max(0, Number(this._historyTotal) || 0);
            const pageSize = Math.max(1, Number(this._historyPageSize) || 100);
            const offset = Math.max(0, Number(this._historyOffset) || 0);
            const pageNo = total ? Math.floor(offset / pageSize) + 1 : 0;
            const pageCount = total ? Math.ceil(total / pageSize) : 0;
            const shownFrom = total && this._historyPoints.length ? offset + 1 : 0;
            const shownTo = total && this._historyPoints.length ? Math.min(offset + this._historyPoints.length, total) : 0;
            const loading = !!this._historyLoading;
            const firstDisabled = (loading || offset <= 0) ? ' disabled' : '';
            const prevDisabled = (loading || offset <= 0) ? ' disabled' : '';
            const nextDisabled = (loading || offset + pageSize >= total) ? ' disabled' : '';
            const lastDisabled = (loading || offset + pageSize >= total) ? ' disabled' : '';
            const syncText = this._historyAlgoBusy ? '算法同步中...' : '同步算法结果';
            const syncDisabled = (this._historyAlgoBusy || loading) ? ' disabled' : '';
            const displayPageNo = pageNo || (loading ? Math.floor(offset / pageSize) + 1 : 0);
            const displayPageCount = pageCount || (loading ? '?' : 0);
            const rangeText = loading ? '加载中...' : (shownFrom + '-' + shownTo + ' / ' + total);
            const inputDisabled = loading ? ' disabled' : '';
            /* 滑台表接近40列，每页500会生成约2万个单元格；历史浏览固定为50/100行。 */
            const sizeOptions = [50, 100].map((n) =>
                '<option value="' + n + '"' + (n === pageSize ? ' selected' : '') + '>' + n + '</option>'
            ).join('');
            target.style.display = 'flex';
            target.innerHTML = ''
                + '<span class="dmp-history-meta">历史 第 ' + displayPageNo + '/' + displayPageCount + ' 页</span>'
                + '<span class="' + (loading ? 'dmp-history-loading' : '') + '">' + rangeText + '</span>'
                + '<label>每页 <select id="dmp-history-page-size"' + inputDisabled + '>' + sizeOptions + '</select></label>'
                + '<button class="dmp-row-btn" data-act="history-first" title="第一页"' + firstDisabled + '>|&lt;</button>'
                + '<button class="dmp-row-btn" data-act="history-prev" title="上一页"' + prevDisabled + '>&lt;</button>'
                + '<button class="dmp-row-btn" data-act="history-next" title="下一页"' + nextDisabled + '>&gt;</button>'
                + '<button class="dmp-row-btn" data-act="history-last" title="最后一页"' + lastDisabled + '>&gt;|</button>'
                + '<label>跳 <input id="dmp-history-page-input" type="number" min="1" max="' + Math.max(1, pageCount) + '" value="' + (displayPageNo || 1) + '"' + inputDisabled + '></label>'
                + '<button class="dmp-row-btn" data-act="history-jump"' + inputDisabled + '>GO</button>'
                + '<button class="dmp-row-btn" data-act="history-refresh"' + inputDisabled + '>刷新</button>'
                + '<span class="dmp-history-spacer"></span>'
                + '<span style="opacity:.68;">最新在上</span>'
                + '<button class="dmp-row-btn" data-act="history-sync-algo"' + syncDisabled + '>' + syncText + '</button>'
                + (this._historyAlgoStatus ? ' <span style="color:#55b7ff;">' + this._escape(this._historyAlgoStatus) + '</span>' : '');
        },

        _fmtCompareNum(v, d = 1) {
            const n = Number(v);
            return Number.isFinite(n) ? n.toFixed(d) : '--';
        },

        _fmtCompareInt(v) {
            const n = Number(v);
            return Number.isFinite(n) ? String(Math.round(n)) : '--';
        },

        _fmtCompareDelta(v, d = 1) {
            const n = Number(v);
            if (!Number.isFinite(n)) return '--';
            const sign = n > 0 ? '+' : '';
            return sign + n.toFixed(d);
        },

        _algoCell(mainHtml, algoText, deltaText, bad) {
            if (!algoText) return mainHtml;
            const delta = deltaText
                ? '<span class="dmp-cell-delta' + (bad ? ' bad' : '') + '">Δ' + this._escape(deltaText) + '</span>'
                : '';
            return '<div class="dmp-cell-main">' + mainHtml + '</div>'
                + '<div class="dmp-cell-algo">算 ' + this._escape(algoText) + delta + '</div>';
        },

        _fmtAlgoM(mm) {
            const n = Number(mm);
            return Number.isFinite(n) ? (n / 1000.0).toFixed(3) + 'm' : '';
        },

        _fmtAlgoGate(algo) {
            if (!algo) return '';
            const ok = !!algo.final_gate;
            const score = Number(algo.final_score);
            const processScore = Number(algo.dll_process_score);
            const sig = Number(algo.signal_margin);
            const z = Number(algo.z_like);
            const mad = Number(algo.noise_mad);
            const cand = Number(algo.candidate_count);
            const multi = Number(algo.multi_peak_ratio);
            const lowConf = ok && Number.isFinite(score) && score < 40;
            const label = ok ? (lowConf ? '算低信OK' : '算OK') : '算拒';
            const scoreText = Number.isFinite(score) ? Math.round(score) + '分' : '--分';
            const parts = [];
            if (Number.isFinite(processScore) && Math.round(processScore) !== Math.round(score)) {
                parts.push('过程=' + Math.round(processScore));
            }
            if (Number.isFinite(sig)) parts.push('S=' + Math.round(sig));
            if (Number.isFinite(z)) parts.push('z=' + z.toFixed(1));
            if (Number.isFinite(mad)) parts.push('mad=' + Math.round(mad));
            if (Number.isFinite(cand)) parts.push('cand=' + Math.round(cand));
            if (Number.isFinite(multi)) parts.push('multi=' + multi.toFixed(2));
            const reason = algo.reject_reason && algo.reject_reason !== 'ok' ? ' ' + algo.reject_reason : '';
            return '<div class="dmp-cell-algo' + ((!ok || lowConf) ? ' bad' : '') + '" title="OK/拒绝由 gate 决定；分数是置信解释，低分 OK 代表需要继续累加或人工关注">'
                + this._escape(label)
                + '<span class="dmp-algo-score">' + this._escape(scoreText) + '</span>'
                + (parts.length ? '<span class="dmp-algo-signal">' + this._escape(parts.join(' ')) + '</span>' : '')
                + (reason ? '<span class="dmp-algo-signal">' + this._escape(reason) + '</span>' : '')
                + '</div>';
        },

        async _syncHistoryAlgoResults() {
            if (!this._historyMode) {
                alert('请先打开历史模式，再同步算法结果');
                return;
            }
            if (this._historyAlgoBusy) return;
            const pageSize = Math.max(1, Number(this._historyPageSize) || 500);
            const offset = Math.max(0, Number(this._historyOffset) || 0);
            this._historyAlgoBusy = true;
            this._historyAlgoStatus = '当前页 matched 重算中';
            this._renderHistoryPager();
            try {
                const r = await API.call('debug_db_compare_batch', this._filter || {}, pageSize, offset, 'id_desc', [3]);
                if (!r || !r.success) {
                    this._historyAlgoStatus = '同步失败: ' + ((r && (r.error || r.reason)) || 'unknown');
                    return;
                }
                this._applyHistoryAlgoRows(r.rows || []);
                const summary = (r.summary || [])[0] || {};
                this._historyAlgoStatus = 'matched 已同步 ' + (r.rows || []).length
                    + ' 条，pass=' + this._fmtCompareNum(summary.pass_rate, 1) + '%，耗时 ' + this._fmtCompareNum(r.elapsed_ms, 1) + 'ms';
                this._renderTable();
            } catch (e) {
                this._historyAlgoStatus = '同步异常: ' + String(e);
            } finally {
                this._historyAlgoBusy = false;
                this._renderHistoryPager();
            }
        },

        _applyHistoryAlgoRows(rows) {
            const byId = new Map();
            (rows || []).forEach((row) => {
                const id = Number(row && row.db_id);
                if (Number.isFinite(id)) byId.set(id, row);
            });
            this._historyPoints.forEach((p) => {
                const row = byId.get(Number(p.db_id || p.seq));
                const run = row && row.runs && row.runs.matched;
                if (run) p._algoMatched = run;
            });
        },

        // ==================== export ====================

        _currentExportTarget() {
            const tab = this._normalizeFuncTab(this._funcTab);
            if (tab === 'fast_range') {
                return {
                    kind: 'fast_range',
                    title: '快速测距数据库',
                    defaultPrefix: 'fast_range',
                    formats: ['csv'],
                    note: 'CSV: 按数据库表格字段导出，含 raw_hex',
                    countApi: 'debug_db_query_fast_range',
                    countArgs: [(this._filter || {}), 1, 0],
                };
            }
            if (tab === 'slipway' || tab === 'slipway_aaee' || tab === 'range_snapshot') {
                const filters = { ...(this._filter || {}) };
                if (tab === 'slipway') {
                    filters.source_tab = 'slipway';
                    filters.record_type = 'slipway';
                } else if (tab === 'slipway_aaee') {
                    filters.source_tab = 'slipway';
                    filters.record_type = 'slipway_aaee';
                } else {
                    filters.source_tab = 'range_snapshot,forceStage,forceStage100';
                }
                return {
                    kind: 'range_snapshots',
                    title: tab === 'slipway_aaee' ? '滑台AAEE数据库' : (tab === 'slipway' ? '滑台数据库' : '现场长帧数据库'),
                    defaultPrefix: tab === 'slipway_aaee' ? 'slipway_aaee' : (tab === 'slipway' ? 'slipway' : 'range_snapshots'),
                    formats: ['csv', 'jsonl'],
                    note: 'CSV: 按数据库表格字段导出，含 wave_b64/raw_hex · JSONL: 含波形，仿真复盘用',
                    countApi: 'debug_db_query_range_snapshots',
                    countArgs: [filters, 1, 0, false],
                    filters,
                };
            }
            return {
                kind: 'debug_measures',
                title: '调试测距数据库',
                defaultPrefix: 'i2_debug',
                formats: ['csv', 'jsonl', 'zip'],
                note: 'CSV: 按数据库表格字段导出，含 wave_b64/raw_hex · JSONL/ZIP: 含波形，仿真复盘用',
                countApi: 'debug_db_query',
                countArgs: [(this._filter || {}), 1, 0, 'id_desc', false],
                filters: this._filter || {},
            };
        },

        _exportTimestamp() {
            const d = new Date();
            const pad = (n) => String(n).padStart(2, '0');
            return String(d.getFullYear())
                + pad(d.getMonth() + 1)
                + pad(d.getDate())
                + pad(d.getHours())
                + pad(d.getMinutes())
                + pad(d.getSeconds());
        },

        async _exportNow() {
            // 先查一下当前筛选下多少条, 带进 modal 让用户心里有数
            const target = this._currentExportTarget();
            let estCount = 0;
            try {
                const peek = await API.call(target.countApi, ...(target.countArgs || []));
                if (peek && peek.success) estCount = peek.total || 0;
            } catch (e) {}
            if (!estCount) {
                alert('当前筛选条件下没有数据, 不能导出');
                return;
            }
            const ts = this._exportTimestamp();
            const proj = (this._activeSession && this._activeSession.project_name) || 'all';
            const defaultName = target.defaultPrefix + '_' + proj + '_' + ts;
            const formatHtml = (target.formats || ['csv']).map((fmt, idx) => {
                const label = fmt === 'csv' ? 'CSV (Excel)' : (fmt === 'jsonl' ? 'JSONL (含波形)' : 'ZIP 打包');
                return '<label style="margin-right:8px;"><input type="radio" name="dmp-fmt" value="' + fmt + '"' + (idx === 0 ? ' checked' : '') + '> ' + label + '</label>';
            }).join('');

            const bg = document.createElement('div');
            bg.className = 'dmp-modal-bg';
            bg.innerHTML = (
                '<div class="dmp-modal" style="min-width:440px;">'
                + '<h3>📥 导出' + this._escape(target.title || '调试数据') + '</h3>'
                + '<div style="opacity:.8; margin-bottom:8px;">当前筛选匹配 <b>' + estCount + '</b> 条</div>'
                + '<div class="row"><span style="opacity:.7; min-width:48px;">格式:</span>'
                + formatHtml
                + '</div>'
                + '<div class="row"><span style="opacity:.7; min-width:48px;">文件名:</span>'
                + '  <input id="dmp-modal-fname" type="text" value="' + this._escape(defaultName) + '" style="flex:1;">'
                + '  <span id="dmp-modal-fext" style="opacity:.7;">.csv</span>'
                + '</div>'
                + '<div style="opacity:.62; margin-top:6px; font-size:11px;">'
                + '  ' + this._escape(target.note || '')
                + '</div>'
                + '<div class="row" style="justify-content:flex-end;">'
                + '  <button class="dmp-btn" data-modal-act="cancel">取消</button>'
                + '  <button class="dmp-btn" data-modal-act="go" style="background:rgba(0,255,136,0.18); border-color:rgba(0,255,136,0.5);">📥 导出</button>'
                + '</div>'
                + '</div>'
            );
            document.body.appendChild(bg);
            const fext = bg.querySelector('#dmp-modal-fext');
            bg.querySelectorAll('input[name="dmp-fmt"]').forEach(r => r.addEventListener('change', () => {
                fext.textContent = '.' + r.value;
            }));
            const close = () => bg.remove();
            bg.addEventListener('click', (e) => { if (e.target === bg) close(); });
            bg.querySelector('[data-modal-act="cancel"]').addEventListener('click', close);
            bg.querySelector('[data-modal-act="go"]').addEventListener('click', async () => {
                const fmt = bg.querySelector('input[name="dmp-fmt"]:checked').value;
                const fname = bg.querySelector('#dmp-modal-fname').value.trim() || defaultName;
                const filename = fname.endsWith('.' + fmt) ? fname : fname + '.' + fmt;
                try {
                    let r;
                    if (target.kind === 'fast_range') {
                        r = await API.call('debug_db_export_fast_range', (target.filters || this._filter || {}).session_id || null, filename, target.filters || this._filter || {});
                    } else if (target.kind === 'range_snapshots') {
                        r = await API.call('debug_db_export_range_snapshots', (target.filters || {}).session_id || null, filename, fmt, target.filters || {});
                    } else {
                        r = await API.call('debug_db_export', this._filter || {}, fmt, filename);
                    }
                    if (!r || !r.success) {
                        alert('导出失败: ' + (r && r.error || 'unknown'));
                        return;
                    }
                    close();
                    const sizeKb = (r.size_bytes / 1024).toFixed(1);
                    await this._offerOpenExportPath('导出成功 ✅\n路径: ' + r.path + '\n条数: ' + r.count + '\n大小: ' + sizeKb + ' KB', r.path);
                } catch (e) {
                    alert('导出异常: ' + e);
                }
            });
        },

        async _offerOpenExportPath(message, path) {
            const text = String(message || '');
            const p = String(path || '').trim();
            if (!p) {
                alert(text);
                return;
            }
            if (!confirm(text + '\n\n是否打开所在位置？')) return;
            try {
                const r = await API.call('debug_open_path', { path: p, select: true });
                if (!r || !r.success) alert('打开位置失败: ' + (r && r.error || 'unknown'));
            } catch (e) {
                alert('打开位置异常: ' + e);
            }
        },

        // ==================== session list modal ====================

        async _openSessionListModal() {
            let list = [];
            let classMap = {};   // sid -> {final_label, fingerprint, auto_label, user_label}
            try {
                const r = await API.call('debug_db_session_list', null, 100);
                if (r && r.success) list = r.sessions || [];
            } catch (e) {}
            // 拉取智能分类 (并行, 失败不阻塞列表)
            try {
                const cr = await API.call('debug_db_session_classify_all', 200);
                if (cr && cr.success) {
                    (cr.items || []).forEach(it => { classMap[Number(it.session_id)] = it; });
                }
            } catch (e) {}

            const fmtTs = (t) => {
                if (!t) return '--';
                const d = new Date(t * 1000);
                return d.toLocaleString().replace(/\//g, '-');
            };
            const dur = (s, e) => {
                if (!s) return '';
                const sec = Math.max(0, Math.floor((e || (Date.now() / 1000)) - s));
                const m = Math.floor(sec / 60), ss = sec % 60;
                return m + 'm ' + ss + 's';
            };
            // 类别 -> 颜色 (跟训练侧 air/cover/target/slipway 对齐)
            const CAT_COLOR = {
                air:     { bg:'rgba(255, 99, 99, .14)',  bd:'#ff7d7d', label:'对空',  txt:'#ffb3b3' },
                cover:   { bg:'rgba(255, 184, 108, .14)', bd:'#ffb86c', label:'倒扣',  txt:'#ffd1a0' },
                target:  { bg:'rgba(56, 217, 150, .14)',  bd:'#38d996', label:'目标',  txt:'#8df0c4' },
                slipway: { bg:'rgba(121, 184, 255, .14)', bd:'#79b8ff', label:'滑台',  txt:'#b0d4ff' },
                baseline:{ bg:'rgba(45, 212, 191, .14)',  bd:'#2dd4bf', label:'基线',  txt:'#99f6e4' },
                explore: { bg:'rgba(148, 163, 184, .14)', bd:'#94a3b8', label:'探索',  txt:'#cbd5e1' },
                mixed:   { bg:'rgba(192, 132, 252, .14)', bd:'#c084fc', label:'混合',  txt:'#dab8ff' },
                unknown: { bg:'transparent',              bd:'transparent', label:'未标', txt:'rgba(255,255,255,.6)' },
            };
            const TRIAL_MODE_LABEL = {
                'single_shot':  '单段判定',
                'accum_mixed':  '累加(混合)',
                'accum_sweep':  '累加(单帧重复)',
                'auto':          '自动',
            };
            const renderCatChip = (cat, fromUser, conf) => {
                const c = CAT_COLOR[cat] || CAT_COLOR.unknown;
                const star = fromUser ? '👤' : '🤖';
                const confTxt = conf > 0 ? ` ${Math.round(conf*100)}%` : '';
                return '<span class="dmp-cat-chip" style="background:' + c.bg + '; border:1px solid ' + c.bd + '; color:' + c.txt + ';" title="' + (fromUser ? '用户已标' : '自动识别') + confTxt + '">' + star + ' ' + c.label + '</span>';
            };
            const rows = list.map(s => {
                const live = s.ended_at ? '' : '<span style="color:#34d399;">●</span> ';
                const legacyCount = Number(s.legacy_count || 0);
                const snapCount = Number(s.range_snapshot_count || 0);
                const fastCount = Number(s.fast_range_count || 0);
                const infoCount = Number(s.device_info_count || 0);
                const slipwayCount = Number(s.slipway_count || 0);
                const slipwayAaeeCount = Number(s.slipway_aaee_count || 0);
                const sourceHint = '旧=' + legacyCount + ' / 波形=' + snapCount + ' / 滑台=' + slipwayCount + ' / 快测=' + fastCount + ' / 设备=' + infoCount;
                const modelLabel = this._displayDeviceValue(s.device_model);
                const uidLabel = this._displayDeviceValue(s.mcu_uid);
                const groupTitle = this._escape((s.device_models || []).join(', ') || modelLabel)
                    + ' / ' + this._escape((s.mcu_uids || []).join(', ') || uidLabel);
                // 智能分类
                const cls = classMap[Number(s.id)] || null;
                const fl = (cls && cls.final_label) || {};
                const fp = (cls && cls.fingerprint) || {};
                const cat = fl.category || 'unknown';
                const cc = CAT_COLOR[cat] || CAT_COLOR.unknown;
                const trialMode = fl.trial_mode || 'auto';
                const exp = fl.expected || 'mixed';
                const conf = Number(fl.confidence || 0);
                const fromUser = !!fl.from_user;
                const reasonText = (fl.reason || '') + (fp.row_count ? ' [' + fp.row_count + ' rows]' : '');
                // add_num 分布摘要 (取主导)
                let mainAddNum = '';
                if (fp.add_num_distribution) {
                    const entries = Object.entries(fp.add_num_distribution).sort((a,b)=>b[1]-a[1]);
                    if (entries.length) mainAddNum = entries[0][0] + '×' + entries[0][1];
                }
                const catOptions = ['unknown','air','cover','target','slipway','baseline','explore','mixed'].map(v =>
                    '<option value="' + v + '"' + (v===cat?' selected':'') + '>' + (CAT_COLOR[v]?.label || v) + '</option>'
                ).join('');
                const tmOptions = ['auto','single_shot','accum_mixed','accum_sweep'].map(v =>
                    '<option value="' + v + '"' + (v===trialMode?' selected':'') + '>' + (TRIAL_MODE_LABEL[v] || v) + '</option>'
                ).join('');
                const expOptions = ['mixed','accept','reject'].map(v =>
                    '<option value="' + v + '"' + (v===exp?' selected':'') + '>' + ({mixed:'混合',accept:'accept',reject:'reject'}[v] || v) + '</option>'
                ).join('');
                const targetVal = (fl.target_mm != null && fl.target_mm !== '') ? Number(fl.target_mm) : NaN;
                const targetText = Number.isFinite(targetVal) ? String(Math.round(targetVal)) : '';
                return (
                    '<tr data-id="' + s.id + '" data-count="' + (s.count || 0) + '" data-pname="' + this._escape(s.project_name) + '" data-model="' + this._escape(modelLabel) + '" data-uid="' + this._escape(uidLabel) + '" data-legacy-count="' + legacyCount + '" data-snapshot-count="' + snapCount + '" data-fast-count="' + fastCount + '" data-slipway-count="' + slipwayCount + '" data-slipway-aaee-count="' + slipwayAaeeCount + '" data-cat="' + cat + '" style="border-left:4px solid ' + cc.bd + '; background:' + cc.bg + ';">'
                    + '<td><input type="checkbox" class="dmp-session-chk" data-id="' + s.id + '"></td>'
                    + '<td>' + s.id + '</td>'
                    + '<td>' + live + this._escape(s.project_name || '') + '</td>'
                    + '<td title="' + groupTitle + '">' + this._escape(modelLabel) + '<div style="opacity:.55;font-size:10px;">' + this._escape(uidLabel) + '</div></td>'
                    + '<td title="' + this._escape(sourceHint) + '">' + (s.count || 0) + '<div style="opacity:.55;font-size:10px;">' + this._escape(sourceHint) + (mainAddNum ? ' / 累加=' + mainAddNum : '') + '</div></td>'
                    + '<td title="' + this._escape(reasonText) + '">'
                    +   renderCatChip(cat, fromUser, conf)
                    +   '<select class="dmp-cat-select" data-sid="' + s.id + '" data-field="category" style="display:block; margin-top:2px; font-size:10px; max-width:78px;">' + catOptions + '</select>'
                    + '</td>'
                    + '<td><select class="dmp-cat-select" data-sid="' + s.id + '" data-field="trial_mode" style="font-size:11px; max-width:108px;">' + tmOptions + '</select>'
                    +   '<select class="dmp-cat-select" data-sid="' + s.id + '" data-field="expected" style="display:block; margin-top:2px; font-size:10px; max-width:78px;">' + expOptions + '</select>'
                    +   '<input class="dmp-label-target" data-sid="' + s.id + '" type="number" placeholder="target mm" value="' + this._escape(targetText) + '" style="display:block; margin-top:2px; width:82px; font-size:10px; height:20px; background:rgba(0,0,0,.32); color:#e6f0ff; border:1px solid rgba(255,255,255,.16); border-radius:3px; padding:1px 4px;"></td>'
                    + '<td title="🔒 必过基线 + 滑台盲区. 训练 / 精度拟合都按此过滤.">'
                    +   '<label style="display:flex; align-items:center; gap:4px; font-size:11px; cursor:pointer;">'
                    +     '<input type="checkbox" class="dmp-must-pass" data-sid="' + s.id + '"' + (Number(fl.must_pass || 0) ? ' checked' : '') + ' style="margin:0;">'
                    +     '<span>必过</span>'
                    +   '</label>'
                    +   '<input type="number" class="dmp-blind-zone" data-sid="' + s.id + '" placeholder="盲区mm" value="' + (Number(fl.blind_zone_mm || 0) > 0 ? String(Number(fl.blind_zone_mm)) : '') + '" style="display:block; margin-top:3px; width:78px; font-size:10px; height:20px; background:rgba(0,0,0,.32); color:#e6f0ff; border:1px solid rgba(255,255,255,.16); border-radius:3px; padding:1px 4px;" title="留空=用默认 2000mm">'
                    + '</td>'
                    + '<td>' + fmtTs(s.started_at) + '</td>'
                    + '<td>' + dur(s.started_at, s.ended_at) + '</td>'
                    + '<td title="' + this._escape(s.note || '') + '">' + this._escape((s.note || '').slice(0, 30)) + '</td>'
                    + '<td style="white-space:nowrap;">'
                    + '<button class="dmp-row-btn" data-go="' + s.id + '">查看</button> '
                    + '<button class="dmp-row-btn" data-rename-session="' + s.id + '" data-pname="' + this._escape(s.project_name || '') + '">改名</button> '
                    + '<button class="dmp-row-btn" data-export-session="' + s.id + '">导出</button> '
                    + '<button class="dmp-row-btn" data-export-session-zip="' + s.id + '">ZIP</button> '
                    + '<button class="dmp-row-btn" data-delete-session="' + s.id + '" data-count="' + (s.count || 0) + '" data-pname="' + this._escape(s.project_name || '') + '" style="background:#dc2626; color:#ffffff; border-color:#ef4444; font-weight:700; box-shadow:0 0 0 1px rgba(255,255,255,0.08) inset;">删除</button>'
                    + '</td>'
                    + '</tr>'
                );
            }).join('');

            const bg = document.createElement('div');
            bg.className = 'dmp-modal-bg';
            bg.innerHTML = (
                '<div class="dmp-modal" style="min-width:1100px; max-width:96vw; max-height:88vh; display:flex; flex-direction:column;">'
                + '<h3>📂 会话列表 (最近 ' + list.length + ' 个)</h3>'
                + '<div style="opacity:.68; font-size:11px; margin:-2px 0 8px;">总记录 = 快速测距 + 测距采波形/强制stage + 滑台测试 + 设备信息。<b>类别/trial模式/期望/target_mm</b> 由采集前标签或用户手动覆盖，验证脚本优先读取；整行底色按类别染。</div>'
                + '<div class="row" style="margin:0 0 8px; gap:6px;">'
                + '  <span style="opacity:.72;">筛选</span>'
                + '  <input id="dmp-session-filter-uid" type="text" placeholder="设备ID/未分类" value="' + this._escape((this._filter && this._filter.mcu_uid) || '') + '" style="width:130px;">'
                + '  <input id="dmp-session-filter-model" type="text" placeholder="机型/未分类" value="' + this._escape((this._filter && this._filter.device_model) || '') + '" style="width:150px;">'
                + '  <select id="dmp-session-filter-cat" style="width:90px;">'
                + '    <option value="">全部类别</option>'
                + '    <option value="air">🔴 对空</option>'
                + '    <option value="cover">🟠 倒扣</option>'
                + '    <option value="target">🟢 目标</option>'
                + '    <option value="slipway">🔵 滑台</option>'
                + '    <option value="baseline">基线</option>'
                + '    <option value="explore">探索</option>'
                + '    <option value="mixed">🟣 混合</option>'
                + '    <option value="unknown">未标</option>'
                + '  </select>'
                + '  <button class="dmp-btn" data-modal-act="session-filter-clear">清空</button>'
                + '</div>'
                + '<div style="flex:1; overflow:auto; max-height:60vh; border:1px solid rgba(255,255,255,0.08); border-radius:4px;">'
                + (list.length
                    ? '<table style="width:100%; border-collapse:collapse; font-size:12px;">'
                      + '<thead><tr>'
                      + '<th style="text-align:left; padding:4px 6px; background:rgba(0,0,0,0.4);"><input type="checkbox" id="dmp-session-check-all"></th>'
                      + '<th style="text-align:left; padding:4px 6px; background:rgba(0,0,0,0.4);">id</th>'
                      + '<th style="text-align:left; padding:4px 6px; background:rgba(0,0,0,0.4);">项目</th>'
                      + '<th style="text-align:left; padding:4px 6px; background:rgba(0,0,0,0.4);">设备</th>'
                      + '<th style="text-align:left; padding:4px 6px; background:rgba(0,0,0,0.4);" title="快速测距 + 测距采波形/强制stage + 滑台测试 + 设备信息. 累加=主导累加段数×条数">总记录</th>'
                      + '<th style="text-align:left; padding:4px 6px; background:rgba(0,0,0,0.4);" title="🤖 自动识别 / 👤 用户已标. 下拉可覆盖. 鼠标悬停看识别原因.">类别</th>'
                      + '<th style="text-align:left; padding:4px 6px; background:rgba(0,0,0,0.4);" title="trial 模式 + 预期 (accept/reject)">trial模式</th>'
                      + '<th style="text-align:left; padding:4px 6px; background:rgba(0,0,0,0.4);" title="🔒 must_pass=1: 训练后必过基线 (取代老 64-68 hardcoded). 滑台盲区 mm 标过则只有 actual_pos_mm >= 此值的 row 进训练 / 精度.">训练用</th>'
                      + '<th style="text-align:left; padding:4px 6px; background:rgba(0,0,0,0.4);">开始</th>'
                      + '<th style="text-align:left; padding:4px 6px; background:rgba(0,0,0,0.4);">时长</th>'
                      + '<th style="text-align:left; padding:4px 6px; background:rgba(0,0,0,0.4);">备注</th>'
                      + '<th style="text-align:left; padding:4px 6px; background:rgba(0,0,0,0.4);">操作</th>'
                      + '</tr></thead><tbody>' + rows + '</tbody></table>'
                    : '<div style="padding:14px; opacity:.6; text-align:center;">还没有会话</div>'
                  )
                + '</div>'
                + '<div class="row" style="justify-content:space-between;">'
                + '  <div style="display:flex; gap:6px; flex-wrap:wrap;">'
                + '    <button class="dmp-btn" data-modal-act="import-session">导入ZIP/文件夹</button>'
                + '    <button class="dmp-btn" data-modal-act="select-all">全选</button>'
                + '    <button class="dmp-btn" data-modal-act="select-invert">反选</button>'
                + '    <button class="dmp-btn" data-modal-act="export-selected" style="background:rgba(0,255,136,0.14); border-color:rgba(0,255,136,0.45);">导出选中CSV</button>'
                + '    <button class="dmp-btn" data-modal-act="export-selected-zip">导出选中ZIP</button>'
                + '    <button class="dmp-btn" data-modal-act="open-export-dir">打开导出目录</button>'
                + '    <button class="dmp-btn dmp-danger" data-modal-act="delete-selected">删除选中</button>'
                + '  </div>'
                + '  <span style="flex:1;"></span>'
                + '  <button class="dmp-btn" data-modal-act="close">关闭</button>'
                + '</div>'
                + '</div>'
            );
            document.body.appendChild(bg);
            const close = () => bg.remove();
            bg.addEventListener('click', (e) => { if (e.target === bg) close(); });
            bg.querySelector('[data-modal-act="close"]').addEventListener('click', close);
            const openExportDirBtn = bg.querySelector('[data-modal-act="open-export-dir"]');
            if (openExportDirBtn) {
                openExportDirBtn.addEventListener('click', async () => {
                    try {
                        const r = await API.call('debug_open_path', { path: 'data/exports/i2_debug' });
                        if (!r || !r.success) alert('打开导出目录失败: ' + (r && r.error || 'unknown'));
                    } catch (e) {
                        alert('打开导出目录异常: ' + e);
                    }
                });
            }
            const sessionUidFilter = bg.querySelector('#dmp-session-filter-uid');
            const sessionModelFilter = bg.querySelector('#dmp-session-filter-model');
            const sessionCatFilter = bg.querySelector('#dmp-session-filter-cat');
            const applySessionFilters = () => {
                const uidText = sessionUidFilter ? sessionUidFilter.value : '';
                const modelText = sessionModelFilter ? sessionModelFilter.value : '';
                const catText = sessionCatFilter ? sessionCatFilter.value : '';
                bg.querySelectorAll('tbody tr[data-id]').forEach(tr => {
                    const uid = tr.getAttribute('data-uid') || '';
                    const model = tr.getAttribute('data-model') || '';
                    const cat = tr.getAttribute('data-cat') || 'unknown';
                    const ok = this._matchDeviceFilter(uid, uidText)
                        && this._matchDeviceFilter(model, modelText)
                        && (!catText || cat === catText);
                    tr.style.display = ok ? '' : 'none';
                });
            };
            if (sessionUidFilter) sessionUidFilter.addEventListener('input', applySessionFilters);
            if (sessionModelFilter) sessionModelFilter.addEventListener('input', applySessionFilters);
            if (sessionCatFilter) sessionCatFilter.addEventListener('change', applySessionFilters);
            const sessionFilterClear = bg.querySelector('[data-modal-act="session-filter-clear"]');
            if (sessionFilterClear) {
                sessionFilterClear.addEventListener('click', () => {
                    if (sessionUidFilter) sessionUidFilter.value = '';
                    if (sessionModelFilter) sessionModelFilter.value = '';
                    if (sessionCatFilter) sessionCatFilter.value = '';
                    applySessionFilters();
                });
            }
            applySessionFilters();
            // 类别/trial模式/预期 下拉变化 -> 调 API 写库
            bg.querySelectorAll('select.dmp-cat-select').forEach(sel => {
                sel.addEventListener('change', async () => {
                    const sid = Number(sel.getAttribute('data-sid'));
                    const field = sel.getAttribute('data-field');
                    const value = sel.value;
                    if (!sid || !field) return;
                    try {
                        const payload = { category: null, trial_mode: null, expected: null, target_mm: null, note: null };
                        payload[field] = value;
                        await API.call('debug_db_session_label_set', sid, payload.category, payload.trial_mode, payload.expected, payload.target_mm, payload.note);
                        // 更新行底色 (类别)
                        if (field === 'category') {
                            const tr = sel.closest('tr');
                            if (tr) {
                                const cc = ({
                                    air:     { bg:'rgba(255, 99, 99, .14)',  bd:'#ff7d7d' },
                                    cover:   { bg:'rgba(255, 184, 108, .14)', bd:'#ffb86c' },
                                    target:  { bg:'rgba(56, 217, 150, .14)',  bd:'#38d996' },
                                    slipway: { bg:'rgba(121, 184, 255, .14)', bd:'#79b8ff' },
                                    mixed:   { bg:'rgba(192, 132, 252, .14)', bd:'#c084fc' },
                                    unknown: { bg:'transparent',              bd:'transparent' },
                                })[value] || { bg:'transparent', bd:'transparent' };
                                tr.style.borderLeft = '4px solid ' + cc.bd;
                                tr.style.background = cc.bg;
                                tr.setAttribute('data-cat', value);
                                // 旧 chip 文字也更新一下 (这里偷懒, 不重新 render chip, 仅染色)
                                const chip = tr.querySelector('.dmp-cat-chip');
                                if (chip) {
                                    const labels = { air:'对空', cover:'倒扣', target:'目标', slipway:'滑台', mixed:'混合', unknown:'未标' };
                                    chip.innerHTML = '👤 ' + (labels[value] || value);
                                    chip.title = '用户已标';
                                }
                            }
                        }
                    } catch (err) {
                        console.error('label set failed', err);
                        alert('标签写入失败: ' + err);
                    }
                });
            });
            bg.querySelectorAll('input.dmp-label-target').forEach(inp => {
                inp.addEventListener('change', async () => {
                    const sid = Number(inp.getAttribute('data-sid'));
                    if (!sid) return;
                    try {
                        const raw = String(inp.value || '').trim();
                        await API.call('debug_db_session_label_set', sid, null, null, null, raw, null);
                    } catch (err) {
                        console.error('target label set failed', err);
                        alert('target_mm 写入失败: ' + err);
                    }
                });
            });
            // must_pass 复选框 -> 写库
            bg.querySelectorAll('input.dmp-must-pass').forEach(inp => {
                inp.addEventListener('change', async () => {
                    const sid = Number(inp.getAttribute('data-sid'));
                    if (!sid) return;
                    try {
                        await API.call('debug_db_session_label_set', sid, null, null, null, null, null,
                            inp.checked ? 1 : 0, null);
                    } catch (err) {
                        console.error('must_pass set failed', err);
                        alert('must_pass 写入失败: ' + err);
                        inp.checked = !inp.checked;
                    }
                });
            });
            // blind_zone_mm input -> 写库
            bg.querySelectorAll('input.dmp-blind-zone').forEach(inp => {
                inp.addEventListener('change', async () => {
                    const sid = Number(inp.getAttribute('data-sid'));
                    if (!sid) return;
                    try {
                        const raw = String(inp.value || '').trim();
                        const v = raw === '' ? 0 : Math.max(0, parseInt(raw, 10) || 0);
                        await API.call('debug_db_session_label_set', sid, null, null, null, null, null,
                            null, v);
                    } catch (err) {
                        console.error('blind_zone set failed', err);
                        alert('盲区 mm 写入失败: ' + err);
                    }
                });
            });
            const getSelectedSessionIds = () => Array.from(bg.querySelectorAll('.dmp-session-chk:checked'))
                .map(el => Number(el.getAttribute('data-id')))
                .filter(n => Number.isFinite(n) && n > 0);
            const getSelectedSessionRows = () => Array.from(bg.querySelectorAll('.dmp-session-chk:checked'))
                .map(el => el.closest('tr'))
                .filter(Boolean);
            const setAllSessionsChecked = (checked) => {
                bg.querySelectorAll('.dmp-session-chk').forEach(el => { el.checked = !!checked; });
                const all = bg.querySelector('#dmp-session-check-all');
                if (all) all.checked = !!checked;
            };
            const checkAll = bg.querySelector('#dmp-session-check-all');
            if (checkAll) checkAll.addEventListener('change', () => setAllSessionsChecked(!!checkAll.checked));
            const selectAllBtn = bg.querySelector('[data-modal-act="select-all"]');
            if (selectAllBtn) selectAllBtn.addEventListener('click', () => setAllSessionsChecked(true));
            const selectInvertBtn = bg.querySelector('[data-modal-act="select-invert"]');
            if (selectInvertBtn) {
                selectInvertBtn.addEventListener('click', () => {
                    bg.querySelectorAll('.dmp-session-chk').forEach(el => { el.checked = !el.checked; });
                    const all = bg.querySelector('#dmp-session-check-all');
                    if (all) all.checked = bg.querySelectorAll('.dmp-session-chk:not(:checked)').length === 0;
                });
            }
            const sessionCsvTarget = (tr) => {
                if (!tr) return null;
                const sid = Number(tr.getAttribute('data-id') || 0);
                const legacyCount = Number(tr.getAttribute('data-legacy-count') || 0);
                const snapCount = Number(tr.getAttribute('data-snapshot-count') || 0);
                const fastCount = Number(tr.getAttribute('data-fast-count') || 0);
                const slipwayCount = Number(tr.getAttribute('data-slipway-count') || 0);
                if (snapCount > 0 || slipwayCount > 0) {
                    return { api: 'debug_db_export_range_snapshots', filters: { session_id: sid }, prefix: 'range_snapshots_session_' + sid, label: '测距波形' };
                }
                if (legacyCount > 0) {
                    return { api: 'debug_db_export', filters: { session_id: sid }, prefix: 'i2_debug_session_' + sid, label: '调试测距' };
                }
                if (fastCount > 0) {
                    return { api: 'debug_db_export_fast_range', filters: { session_id: sid }, prefix: 'fast_range_session_' + sid, label: '快速测距' };
                }
                return null;
            };
            const exportSessionCsv = async (target, defaultName) => {
                if (!target) {
                    alert('这个会话没有可导出的测距明细');
                    return null;
                }
                const filename = (defaultName || target.prefix || 'session_export') + '.csv';
                if (target.api === 'debug_db_export_range_snapshots') {
                    return API.call('debug_db_export_range_snapshots', target.filters.session_id || null, filename, 'csv', target.filters);
                }
                if (target.api === 'debug_db_export_fast_range') {
                    return API.call('debug_db_export_fast_range', target.filters.session_id || null, filename, target.filters);
                }
                return API.call('debug_db_export', target.filters, 'csv', filename);
            };
            const exportSelectedBtn = bg.querySelector('[data-modal-act="export-selected"]');
            if (exportSelectedBtn) {
                exportSelectedBtn.addEventListener('click', async () => {
                    const ids = getSelectedSessionIds();
                    if (!ids.length) {
                        alert('请先勾选要导出的会话');
                        return;
                    }
                    const ts = this._exportTimestamp();
                    const rows = getSelectedSessionRows();
                    const hasSnapshots = rows.some(tr => Number(tr.getAttribute('data-snapshot-count') || 0) > 0 || Number(tr.getAttribute('data-slipway-count') || 0) > 0);
                    const hasLegacy = rows.some(tr => Number(tr.getAttribute('data-legacy-count') || 0) > 0);
                    const hasFast = rows.some(tr => Number(tr.getAttribute('data-fast-count') || 0) > 0);
                    let target = null;
                    if (hasSnapshots) target = { api: 'debug_db_export_range_snapshots', filters: { session_ids: ids }, prefix: 'range_snapshots_sessions_' + ids.length, label: '测距波形' };
                    else if (hasLegacy) target = { api: 'debug_db_export', filters: { session_ids: ids }, prefix: 'i2_debug_sessions_' + ids.length, label: '调试测距' };
                    else if (hasFast) target = { api: 'debug_db_export_fast_range', filters: { session_ids: ids }, prefix: 'fast_range_sessions_' + ids.length, label: '快速测距' };
                    if (!target) {
                        alert('选中的会话没有可导出的测距明细');
                        return;
                    }
                    const defaultName = target.prefix + '_' + ts + '.csv';
                    const filename = prompt('批量导出CSV文件名（含波形/raw字段）', defaultName);
                    if (filename === null) return;
                    try {
                        let r;
                        const outName = (filename || defaultName).trim();
                        if (target.api === 'debug_db_export_range_snapshots') {
                            r = await API.call('debug_db_export_range_snapshots', null, outName, 'csv', target.filters);
                        } else if (target.api === 'debug_db_export_fast_range') {
                            r = await API.call('debug_db_export_fast_range', null, outName, target.filters);
                        } else {
                            r = await API.call('debug_db_export', target.filters, 'csv', outName);
                        }
                        if (!r || !r.success) {
                            alert('批量CSV导出失败: ' + (r && r.error || 'unknown'));
                            return;
                        }
                        const sizeKb = (r.size_bytes / 1024).toFixed(1);
                        await this._offerOpenExportPath('批量CSV导出成功 ✅\n类型: ' + target.label + '\n路径: ' + r.path + '\n会话: ' + ids.length + '\n条数: ' + r.count + '\n大小: ' + sizeKb + ' KB', r.path);
                    } catch (e) {
                        alert('批量CSV导出异常: ' + e);
                    }
                });
            }
            const exportSelectedZipBtn = bg.querySelector('[data-modal-act="export-selected-zip"]');
            if (exportSelectedZipBtn) {
                exportSelectedZipBtn.addEventListener('click', async () => {
                    const ids = getSelectedSessionIds();
                    if (!ids.length) {
                        alert('请先勾选要导出的会话');
                        return;
                    }
                    const ts = this._exportTimestamp();
                    const defaultName = 'i2_sessions_' + ids.length + '_' + ts + '.zip';
                    const filename = prompt('批量导出备份ZIP文件名', defaultName);
                    if (filename === null) return;
                    try {
                        const r = await API.call('debug_db_sessions_export', ids, (filename || defaultName).trim());
                        if (!r || !r.success) {
                            alert('批量ZIP导出失败: ' + (r && r.error || 'unknown'));
                            return;
                        }
                        const sizeKb = (r.size_bytes / 1024).toFixed(1);
                        await this._offerOpenExportPath('批量ZIP导出成功 ✅\n路径: ' + r.path + '\n会话: ' + r.session_count + '\n条数: ' + r.count + '\n大小: ' + sizeKb + ' KB', r.path);
                    } catch (e) {
                        alert('批量ZIP导出异常: ' + e);
                    }
                });
            }
            const deleteSelectedBtn = bg.querySelector('[data-modal-act="delete-selected"]');
            if (deleteSelectedBtn) {
                deleteSelectedBtn.addEventListener('click', async () => {
                    const rows = getSelectedSessionRows();
                    const ids = rows
                        .map(tr => Number(tr.getAttribute('data-id')))
                        .filter(n => Number.isFinite(n) && n > 0);
                    if (!ids.length) {
                        alert('请先勾选要删除的会话');
                        return;
                    }
                    const totalCount = rows.reduce((sum, tr) => sum + Math.max(0, Number(tr.getAttribute('data-count') || 0)), 0);
                    const msg = '确认删除选中的 ' + ids.length + ' 个会话吗？\n'
                        + '会同步删除这些会话下约 ' + totalCount + ' 条波形/测距记录。\n'
                        + '建议重要数据先导出 ZIP 再删除。';
                    if (!confirm(msg)) return;
                    deleteSelectedBtn.disabled = true;
                    deleteSelectedBtn.textContent = '删除中...';
                    const failed = [];
                    let deleted = 0;
                    let deletedCount = 0;
                    try {
                        for (const sid of ids) {
                            const r = await API.call('debug_db_session_delete', sid);
                            if (!r || !r.success) {
                                failed.push('#' + sid + ': ' + (r && r.error || 'unknown'));
                                continue;
                            }
                            deleted += 1;
                            deletedCount += Number(r.count || 0);
                            const tr = bg.querySelector('tr[data-id="' + sid + '"]');
                            if (tr) tr.remove();
                        }
                        await this._refreshSessionStatus();
                        if (this._filter && ids.includes(Number(this._filter.session_id))) {
                            delete this._filter.session_id;
                            this._renderFilterInfo();
                            this._historyOffset = 0;
                            if (this._historyMode) await this._loadHistory();
                        }
                        const all = bg.querySelector('#dmp-session-check-all');
                        if (all) all.checked = false;
                        alert('删除完成\n成功会话: ' + deleted + '\n记录数: ' + deletedCount
                            + (failed.length ? '\n失败:\n' + failed.join('\n') : ''));
                    } catch (e) {
                        alert('批量删除异常: ' + e);
                    } finally {
                        deleteSelectedBtn.disabled = false;
                        deleteSelectedBtn.textContent = '删除选中';
                    }
                });
            }
            bg.querySelectorAll('[data-go]').forEach(b => b.addEventListener('click', () => {
                const sid = Number(b.getAttribute('data-go'));
                const tr = b.closest('tr');
                const legacyCount = Number(tr && tr.getAttribute('data-legacy-count') || 0);
                const snapCount = Number(tr && tr.getAttribute('data-snapshot-count') || 0);
                const fastCount = Number(tr && tr.getAttribute('data-fast-count') || 0);
                const slipwayCount = Number(tr && tr.getAttribute('data-slipway-count') || 0);
                const slipwayAaeeCount = Number(tr && tr.getAttribute('data-slipway-aaee-count') || 0);
                close();
                if (slipwayAaeeCount > 0) {
                    this._funcTab = 'slipway_aaee';
                    this._syncFuncTabs();
                    this._persistUiState();
                } else if (slipwayCount > 0) {
                    this._funcTab = 'slipway';
                    this._syncFuncTabs();
                    this._persistUiState();
                } else if (snapCount > 0 || legacyCount > 0) {
                    this._funcTab = 'range_snapshot';
                    this._syncFuncTabs();
                    this._persistUiState();
                } else if (fastCount > 0) {
                    this._funcTab = 'fast_range';
                    this._syncFuncTabs();
                    this._persistUiState();
                }
                // 切换到历史模式, 查看会话时不要继承旧的设备/异常筛选。
                this._filter = { session_id: sid };
                this._syncFilterUiFromState();
                this._renderFilterInfo();
                this._historyOffset = 0;
                if (!this._historyMode) this._toggleHistoryMode();
                else this._loadHistory();
            }));
            bg.querySelectorAll('[data-export-session]').forEach(b => b.addEventListener('click', async () => {
                const sid = Number(b.getAttribute('data-export-session'));
                const tr = b.closest('tr');
                const target = sessionCsvTarget(tr);
                const ts = this._exportTimestamp();
                try {
                    const r = await exportSessionCsv(target, (target && target.prefix ? target.prefix : ('session_' + sid)) + '_' + ts);
                    if (!r || !r.success) {
                        alert('会话CSV导出失败: ' + (r && r.error || 'unknown'));
                        return;
                    }
                    const sizeKb = (r.size_bytes / 1024).toFixed(1);
                    await this._offerOpenExportPath('会话CSV导出成功 ✅\n类型: ' + (target && target.label || '测距明细') + '\n路径: ' + r.path + '\n条数: ' + r.count + '\n大小: ' + sizeKb + ' KB', r.path);
                } catch (e) {
                    alert('会话CSV导出异常: ' + e);
                }
            }));
            bg.querySelectorAll('[data-export-session-zip]').forEach(b => b.addEventListener('click', async () => {
                const sid = Number(b.getAttribute('data-export-session-zip'));
                try {
                    const r = await API.call('debug_db_session_export', sid, null);
                    if (!r || !r.success) {
                        alert('会话ZIP导出失败: ' + (r && r.error || 'unknown'));
                        return;
                    }
                    const sizeKb = (r.size_bytes / 1024).toFixed(1);
                    await this._offerOpenExportPath('会话ZIP导出成功 ✅\n路径: ' + r.path + '\n条数: ' + r.count + '\n大小: ' + sizeKb + ' KB', r.path);
                } catch (e) {
                    alert('会话ZIP导出异常: ' + e);
                }
            }));
            bg.querySelectorAll('[data-rename-session]').forEach(b => b.addEventListener('click', async () => {
                const sid = Number(b.getAttribute('data-rename-session'));
                const oldName = b.getAttribute('data-pname') || '';
                await this._renameSession(sid, oldName, (name) => {
                    const tr = b.closest('tr');
                    if (tr) {
                        tr.setAttribute('data-pname', name);
                        const cells = tr.querySelectorAll('td');
                        if (cells[2]) {
                            const live = cells[2].querySelector('span') ? '<span style="color:#34d399;">●</span> ' : '';
                            cells[2].innerHTML = live + this._escape(name);
                        }
                    }
                    bg.querySelectorAll('[data-pname]').forEach(el => {
                        if (Number(el.getAttribute('data-rename-session') || el.getAttribute('data-delete-session') || 0) === sid) {
                            el.setAttribute('data-pname', name);
                        }
                    });
                });
            }));
            bg.querySelectorAll('[data-delete-session]').forEach(b => b.addEventListener('click', async () => {
                const sid = Number(b.getAttribute('data-delete-session'));
                const count = Number(b.getAttribute('data-count') || 0);
                const pname = b.getAttribute('data-pname') || '';
                const msg = '确认删除会话 #' + sid + ' [' + pname + '] 吗？\n'
                    + '会同步删除该会话下 ' + count + ' 条波形/测距记录。\n'
                    + '建议重要数据先导出 ZIP 再删除。';
                if (!confirm(msg)) return;
                try {
                    const r = await API.call('debug_db_session_delete', sid);
                    if (!r || !r.success) {
                        alert('会话删除失败: ' + (r && r.error || 'unknown'));
                        return;
                    }
                    const tr = b.closest('tr');
                    if (tr) tr.remove();
                    await this._refreshSessionStatus();
                    if (this._filter && Number(this._filter.session_id) === sid) {
                        delete this._filter.session_id;
                        this._renderFilterInfo();
                        this._historyOffset = 0;
                        if (this._historyMode) await this._loadHistory();
                    }
                    alert('已删除会话 #' + sid + '\n记录数: ' + (r.count || count));
                } catch (e) {
                    alert('会话删除异常: ' + e);
                }
            }));
            bg.querySelector('[data-modal-act="import-session"]').addEventListener('click', async () => {
                const zipPath = prompt('输入 ZIP 完整路径或文件夹路径\n支持: 单个 i2_session_*.zip / 批量 i2_sessions_*.zip / 包含多个 zip 的文件夹');
                if (!zipPath) return;
                const projectName = prompt('导入后的项目名（留空沿用原项目名）') || '';
                try {
                    const r = await API.call('debug_db_session_import', zipPath.trim(), projectName.trim() || null);
                    if (!r || !r.success) {
                        alert('会话导入失败: ' + (r && r.error || 'unknown'));
                        return;
                    }
                    const imported = r.imported || r.session_count || (r.session_id ? 1 : 0);
                    const firstId = r.session_id || (r.items && r.items[0] && r.items[0].session_id) || null;
                    alert('会话导入成功 ✅\n会话: ' + imported + '\n条数: ' + r.count + (firstId ? '\n首个新会话ID: ' + firstId : ''));
                    close();
                    await this._refreshSessionStatus();
                    if (firstId) {
                        this._filter = { ...(this._filter || {}), session_id: firstId };
                        this._renderFilterInfo();
                        this._historyOffset = 0;
                        if (!this._historyMode) this._toggleHistoryMode();
                        else this._loadHistory();
                    }
                } catch (e) {
                    alert('会话导入异常: ' + e);
                }
            });
        },

        // ==================== note modal ====================

        async _openNoteModal(measureId, dbTable = '') {
            let item = null;
            const table = String(dbTable || '').trim();
            try {
                const apiName = table === 'range_snapshots' ? 'debug_db_get_range_snapshot' : 'debug_db_get';
                const r = await API.call(apiName, measureId, false);
                if (r && r.success) item = r.item;
            } catch (e) {}
            if (!item) item = { id: measureId, note: '', user_tag: '', anomaly_code: '' };

            const bg = document.createElement('div');
            bg.className = 'dmp-modal-bg';
            bg.innerHTML = (
                '<div class="dmp-modal">'
                + '<h3>📝 备注 / 标签 — 记录 #' + item.id + '</h3>'
                + '<div style="opacity:.7; margin-bottom:6px;">自动分类: <b>' + (ANOMALY_LABEL[item.anomaly_code] || item.anomaly_code || '--') + '</b></div>'
                + '<div class="row"><span style="opacity:.7;">tag:</span>'
                + '  <button class="dmp-btn" data-tag="⭐">⭐</button>'
                + '  <button class="dmp-btn" data-tag="⚠️">⚠️</button>'
                + '  <button class="dmp-btn" data-tag="🚫">🚫</button>'
                + '  <input id="dmp-modal-tag" type="text" value="' + this._escape(item.user_tag || '') + '" style="width:120px;">'
                + '</div>'
                + '<div class="row" style="align-items:flex-start; flex-direction:column;"><span style="opacity:.7;">备注:</span>'
                + '<textarea id="dmp-modal-note">' + this._escape(item.note || '') + '</textarea>'
                + '</div>'
                + '<div class="row" style="justify-content:flex-end;">'
                + '  <button class="dmp-btn" data-modal-act="cancel">取消</button>'
                + '  <button class="dmp-btn" data-modal-act="save" style="background:rgba(0,255,136,0.18); border-color:rgba(0,255,136,0.5);">保存</button>'
                + '</div>'
                + '</div>'
            );
            document.body.appendChild(bg);
            const tagIn = bg.querySelector('#dmp-modal-tag');
            bg.querySelectorAll('[data-tag]').forEach(b => b.addEventListener('click', () => {
                tagIn.value = b.getAttribute('data-tag');
            }));
            const close = () => bg.remove();
            bg.addEventListener('click', (e) => { if (e.target === bg) close(); });
            bg.querySelector('[data-modal-act="cancel"]').addEventListener('click', close);
            bg.querySelector('[data-modal-act="save"]').addEventListener('click', async () => {
                const fields = {
                    user_tag: tagIn.value,
                    note: bg.querySelector('#dmp-modal-note').value,
                };
                try {
                    const apiName = table === 'range_snapshots' ? 'debug_db_update_range_snapshot' : 'debug_db_update';
                    const r = await API.call(apiName, item.id, fields);
                    if (!r || !r.success) {
                        alert('保存失败: ' + (r && r.error || 'unknown'));
                        return;
                    }
                    // 同步内存
                    const list = this._historyMode ? this._historyPoints : this._points;
                    const found = list.find(x => (x.db_id === item.id || x.seq === item.id) && (!table || x._db_table === table));
                    if (found) {
                        found.user_tag = fields.user_tag;
                        found.note = fields.note;
                    }
                    close();
                    this._renderTable();
                } catch (e) {
                    alert('保存异常: ' + e);
                }
            });
        },

        // ==================== data ingest ====================

        ingestMeasure(r) {
            if (!r) return;
            if (r._trace_replay_only || r.replay_only) return;
            // 600ms 指纹去重兜底：同一条 db_id 或 (距离, 耗时, 幅值) 短时间内不再重复入表
            try {
                const now = Date.now();
                const key = r.db_id != null
                    ? 'db:' + Number(r.db_id)
                    : 'k:' + [r.distance_mm ?? r.distance ?? r.cal_dist_mm,
                              r.time_ms,
                              r.amplitude,
                              r.wave_b64 ? r.wave_b64.length : 0].join('|');
                const cache = this._recentIngestKeys;
                if (cache) {
                    if (cache.has(key) && (now - cache.get(key)) < 600) {
                        return;
                    }
                    cache.set(key, now);
                    if (cache.size > 64) {
                        for (const [k, t] of cache) {
                            if (now - t > 5000) cache.delete(k);
                        }
                    }
                }
            } catch (e) {}
            const waveB64 = r.wave_b64 || r.waveB64 || null;
            const distanceValue = (r.distance_mm ?? r.distance ?? r.cal_dist_mm);
            const rawHit = r.hit;
            const hitValue = (rawHit === undefined || rawHit === null || rawHit === '')
                ? undefined
                : (rawHit === true || rawHit === 1 || rawHit === '1' || rawHit === 'true' || rawHit === 'hit');
            const point = {
                seq: this._points.length ? this._points[this._points.length - 1].seq + 1 : 1,
                ts: Date.now(),
                success: !!r.success,
                hit: hitValue,
                status: r.status || null,
                status_byte: Number(r.status_byte),
                distance_mm: distanceValue == null || distanceValue === '' ? NaN : Number(distanceValue),
                cal_dist_raw: Number(r.cal_dist_raw),
                uncal_dist_mm: Number(r.uncal_dist_mm),
                uncal_dist_raw: Number(r.uncal_dist_raw),
                thr_mm: Number(r.thr_mm),
                thr_raw: Number(r.thr_raw),
                pulse_width: Number(r.pulse_width),
                stage: Number(r.stage),
                front_x10: Number(r.front_x10),
                front_dist_raw: Number(r.front_dist_raw),
                front_distance_mm: Number(r.front_distance_mm),
                peak_x10: Number(r.peak_x10),
                peak_dist_raw: Number(r.peak_dist_raw),
                peak_distance_mm: Number(r.peak_distance_mm),
                amplitude: Number(r.amplitude),
                peak_index: Number(r.peak_index ?? r.peak_pos),
                baseline: Number(r.baseline),
                wave_count: Number(r.wave_count),
                quality_x1000: Number(r.quality_x1000),
                dbg_ver: Number(r.dbg_ver),
                stop_reason: Number(r.stop_reason),
                actual_seg_count: Number(r.actual_seg_count),
                drift: Number(r.drift),
                anchor_pos: Number(r.anchor_pos),
                peak_pos: Number(r.peak_pos),
                peak_val: Number(r.peak_val),
                signal_norm100: NaN,
                noise_max: Number(r.noise_max),
                freq_raw: Number(r.freq_raw),
                add_num_wave: Number(r.add_num_wave),
                apd_vol: Number(r.apd_vol),
                ld_vol: Number(r.ld_vol),
                mcu_temp_x10: Number(r.mcu_temp_x10),
                time_ms: Number(r.time_ms),
                measure_type: r.measure_type || '',
                source_tab: r.source_tab || r.sourceTab || '',
                record_type: r.record_type || r.recordType || '',
                function_name: r.function_name || r.function || '',
                device_model: r.device_model || '',
                mcu_uid: r.mcu_uid || r.device_id || '',
                firmware_fingerprint: r.firmware_fingerprint || r.app_crc || '',
                app_crc: r.app_crc || r.firmware_fingerprint || '',
                reflectance: r.reflectance,
                target_mm: Number(r.target_mm ?? r.target),
                actual_pos_mm: Number(r.actual_pos_mm ?? r.actual),
                error_mm: Number(r.error_mm ?? r.error),
                segment_idx: Number(r.segment_idx),
                sample: Number(r.sample),
                sample_count: Number(r.sample_count ?? r.samples),
                func_tab: this._normalizeFuncTab(r.func_tab || r.funcTab || r.record_type || r.recordType || r.function_name || r.function || (waveB64 ? 'range_snapshot' : 'fast_range')),
                protocol_profile_id: r.protocol_profile_id || r.protocolProfileId || '',
                wave_b64: waveB64,
                raw_hex: r.raw_hex || r.raw_response || '',
                anomaly_code: r.anomaly_code || null,        // 后端 hook 已写入
                user_tag: null,
                note: null,
                db_id: r.db_id != null ? Number(r.db_id) : null,
                db_table: r.db_table || r._db_table || '',
            };
            point._db_table = this._pointDbTable(point);
            point.signal_norm100 = this._signalNorm100Value(point);
            // 后端没给 anomaly 的话本地兜底分类 (理论上 hook 都会给)
            if (!point.anomaly_code) point.anomaly_code = this._classifyAnomaly(point);
            this._points.push(point);
            this._statsCacheLen = 0;  // invalidate stats cache
            if (this._points.length > MAX_POINTS) {
                const drop = this._points.shift();
                if (drop) this._waveCache.delete(drop.seq);
            }
            this._activeIndex = this._points.length - 1;
            if (!this._visible) {
                return;
            }
            this._ensureDom();
            this._renderStats();
            // Performance: debounce table render for rapid ingests
            if (!this._renderPending) {
                this._renderPending = true;
                (window.requestAnimationFrame || window.setTimeout)(() => {
                    this._renderPending = false;
                    this._renderTable();
                });
            }
            if (this._visible && point.db_id && !point.wave_b64) {
                this._lazyLoadWave(point);
            }
            this._syncSelection();
            const waveBeforeFollow = this._currentWave();
            if (!this._viewportUserLocked && !this._isViewportFullWave(waveBeforeFollow)) {
                this._viewportUserLocked = true;
            }
            if (this._followPeak && !this._viewportUserLocked) {
                const wave = waveBeforeFollow;
                const idx = this._pickFollowIndex(point, wave);
                if (idx != null) {
                    const half = 80;
                    const ns = Math.max(0, idx - half);
                    const ne = Math.min(wave.length, idx + half);
                    try {
                        console.log('[dmp follow] peak_index=%d amp=%d picker=%d viewport=[%d,%d]',
                            point.peak_index, point.amplitude, idx, ns, ne);
                    } catch (e) {}
                    this._setViewport(ns, ne, { auto: true });  // 内部已调 _renderWaveform
                    return;
                }
            }
            this._renderWaveform();
        },

        clear() {
            this._points = [];
            this._waveCache.clear();
            this._activeIndex = -1;
            this._accumSelectedKeys.clear();
            this._renderStats();
            this._renderTable();
            this._renderWaveform();
        },

        // ==================== render ====================

        _renderStats() {
            if (!this._root) return;
            const el = this._root.querySelector('#dmp-stats');
            if (!el) return;
            const pts = this._points;
            if (!pts.length) { el.textContent = '--'; return; }
            // Performance: cached counters instead of O(n) double-filter
            if (!this._statsCache || this._statsCacheLen !== pts.length) {
                let ok2 = 0, miss2 = 0;
                for (let i = 0; i < pts.length; i++) {
                    if (this._isHitPoint(pts[i])) ok2++;
                    else if (this._isMissPoint(pts[i])) miss2++;
                }
                this._statsCache = { ok: ok2, miss: miss2, fail: pts.length - ok2 - miss2 };
                this._statsCacheLen = pts.length;
            }
            const c = this._statsCache;
            const ok = c.ok, miss = c.miss, fail = c.fail;
            const last = pts[pts.length - 1];
            const lastM = this._fmtDistM(last.distance_mm, last);
            const lastMs = Number.isFinite(last.time_ms) ? Math.round(last.time_ms) : '--';
            const lastState = this._isHitPoint(last) ? 'OK' : (this._isMissPoint(last) ? 'MISS' : 'FAIL');
            el.textContent = `共 ${pts.length} 条 / OK ${ok} / MISS ${miss} / FAIL ${fail} | 最近 ${lastState} ${lastM} m @ ${lastMs} ms`;
        },

        _renderTable() {
            if (!this._root) return;
            const wrap = this._root.querySelector('#dmp-table-wrap');
            if (!wrap) return;
            const prevScrollTop = wrap.scrollTop || 0;
            this._tryRestoreActiveFromState();
            const funcTab = this._normalizeFuncTab(this._funcTab);
            // 数据源: 历史模式取 _historyPoints, 实时模式取 _points 并应用客户端过滤
            const allPts = this._historyMode ? this._historyPoints : this._points;
            // Performance: single-pass filter instead of two separate .filter() calls
            const pts = this._historyMode ? allPts : allPts.filter(p => this._passFilter(p) && this._pointFuncTab(p) === funcTab);
            const pts0 = pts;  // kept for empty-state logic below
            if (pts.length && !this._historyMode) {
                const activePoint = allPts[this._activeIndex] || null;
                if (!activePoint || this._pointFuncTab(activePoint) !== funcTab) {
                    const preferred = this._historyMode ? pts[0] : pts[pts.length - 1];
                    const nextIdx = allPts.indexOf(preferred);
                    if (nextIdx >= 0) this._activeIndex = nextIdx;
                }
            }

            if (!pts.length) {
                if (this._historyMode) {
                    wrap.innerHTML = '<div style="opacity:.62; padding:14px; text-align:center;">📜 历史模式 — 当前筛选无结果, 调整筛选条件后点 应用</div>';
                } else if (pts0.length) {
                    wrap.innerHTML = '<div style="opacity:.62; padding:14px; text-align:center;">当前 Tab 暂无数据；快速测距点“测一次/连续”，波形采集点“采波形/AA EE CC 波形”</div>';
                } else if (allPts.length) {
                    wrap.innerHTML = '<div style="opacity:.62; padding:14px; text-align:center;">当前筛选条件下没有数据 (内存中共 ' + allPts.length + ' 条)</div>';
                } else {
                    wrap.innerHTML = '<div style="opacity:.62; padding:14px; text-align:center;">暂无数据：快速测距先点 📏 测一次；波形采集先点 📸 采波形</div>';
                }
                return;
            }
            const fmt = (v, d = 1) => Number.isFinite(v) ? v.toFixed(d) : '--';
            const fmtInt = (v) => Number.isFinite(v) ? String(Math.round(v)) : '--';
            const autoKeys = new Set(this._getAutoAccumPoints(pts).map((p) => this._pointSelKey(p)));
            const displayPts = this._historyMode ? pts.slice() : pts.slice().reverse();
            // 性能: 预建 point->index 映射, 避免每行 allPts.indexOf(p) 的 O(n^2) 扫描
            const _idxMap = new Map();
            for (let _i = 0; _i < allPts.length; _i++) _idxMap.set(allPts[_i], _i);
            if (funcTab === 'fast_range') {
                const rows = displayPts.map((p) => {
                    const idx = _idxMap.has(p) ? _idxMap.get(p) : allPts.indexOf(p);
                    const cls = idx === this._activeIndex ? 'active' : '';
                    const time = new Date(p.ts).toLocaleTimeString();
                    const hit = this._isHitPoint(p);
                    const status = this._statusHtml(p);
                    const ano = p.anomaly_code || 'sparse';
                    const dbId = p.db_id || '';
                    return (
                        '<tr class="' + cls + '" data-idx="' + idx + '">' +
                        '<td>' + fmtInt(p.time_ms) + ' ms</td>' +
                        '<td>' + p.seq + '</td>' +
                        '<td>' + time + '</td>' +
                        '<td>' + status + '</td>' +
                        '<td><span class="dmp-anomaly-pill">' + (ANOMALY_LABEL[ano] || ano) + '</span></td>' +
                        '<td title="' + this._escape((hit ? this._fmtDistMm(p.distance_mm, p) : '--') + ' mm') + '">' + (hit ? this._fmtDistM(p.distance_mm, p) : '--') + '</td>' +
                        '<td>' + fmtInt(p.amplitude) + '</td>' +
                        '<td>' + (dbId || '--') + '</td>' +
                        '</tr>'
                    );
                });
                this._injectTableChunked(
                    wrap,
                    '<table>' +
                    '<thead><tr><th>耗时</th><th>#</th><th>时间</th><th>状态</th><th>分类</th><th>距离(m)</th><th>幅值</th><th>db</th></tr></thead>' +
                    '<tbody>',
                    rows,
                    '</tbody></table>',
                    () => this._renderAccumUi(),
                    prevScrollTop
                );
                return;
            }
            if (funcTab === 'slipway' || funcTab === 'slipway_aaee') {
                const rows = displayPts.map((p) => {
                    const idx = _idxMap.has(p) ? _idxMap.get(p) : allPts.indexOf(p);
                    const cls = idx === this._activeIndex ? 'active' : '';
                    const time = new Date(p.ts).toLocaleTimeString();
                    const status = this._statusHtml(p);
                    const ano = p.anomaly_code || 'sparse';
                    const anoLabel = ANOMALY_LABEL[ano] || ano;
                    const bgColor = ANOMALY_COLOR[ano] || 'transparent';
                    const tagEsc = this._escape(p.user_tag || '');
                    const noteEsc = this._escape(p.note || '');
                    const noteShort = noteEsc.length > 16 ? noteEsc.slice(0, 16) + '…' : noteEsc;
                    const projectName = this._escape(p.project_name || '');
                    const dbId = p.db_id || '';
                    const selected = this._isAccumSelected(p);
                    const checked = selected ? ' checked' : '';
                    const mark = this._accumMode === 'auto' && autoKeys.has(this._pointSelKey(p))
                        ? '<span title="自动最近累加成员" style="color:#ffd24a; font-size:10px;">A</span>'
                        : '';
                    const algo = p._algoMatched || null;
                    const algoGate = this._fmtAlgoGate(algo);
                    const statusCell = '<div class="dmp-status-cell"><div class="dmp-cell-main">' + status + '</div>' + (algoGate || '<div class="dmp-cell-algo"></div>') + '</div>';
                    const fwUncal = Number.isFinite(p.thr_mm) ? p.thr_mm : p.uncal_dist_mm;
                    const fwDistMm = this._normalizeDistanceMm(p.distance_mm, p);
                    const algoDistMm = algo ? Number(algo.wave_est_dist_mm) : NaN;
                    const distCell = this._algoCell(
                        this._fmtDistM(p.distance_mm, p),
                        algo ? this._fmtAlgoM(algo.wave_est_dist_mm) : '',
                        algo && Number.isFinite(algoDistMm) && Number.isFinite(fwDistMm)
                            ? this._fmtCompareDelta(algoDistMm - fwDistMm, 1) + 'mm'
                            : '',
                        algo && Math.abs(algoDistMm - fwDistMm) > 100
                    );
                    const uncalCell = this._algoCell(
                        this._fmtDistM(fwUncal, p),
                        algo ? this._fmtAlgoM(algo.wave_est_uncal_dist_mm) : '',
                        algo && Number.isFinite(Number(algo.dist_delta_mm)) ? this._fmtCompareDelta(algo.dist_delta_mm, 1) + 'mm' : '',
                        algo && Math.abs(Number(algo.dist_delta_mm)) > 100
                    );
                    const refl = p.reflectance == null || p.reflectance === '' ? '--' : this._escape(String(p.reflectance));
                    const target = Number.isFinite(p.target_mm) ? fmt(p.target_mm, 1) : '--';
                    const actual = Number.isFinite(p.actual_pos_mm) ? fmt(p.actual_pos_mm, 1) : '--';
                    const err = Number.isFinite(p.error_mm)
                        ? fmt(p.error_mm, 1)
                        : (Number.isFinite(this._normalizeDistanceMm(p.distance_mm, p)) && Number.isFinite(p.actual_pos_mm)
                            ? fmt(this._normalizeDistanceMm(p.distance_mm, p) - p.actual_pos_mm, 1)
                            : '--');
                    const sampleText = Number.isFinite(p.sample)
                        ? String(Math.round(p.sample)) + (Number.isFinite(p.sample_count) ? '/' + Math.round(p.sample_count) : '')
                        : (Number.isFinite(p.segment_idx) ? 'S' + Math.round(p.segment_idx) : '--');
                    const forceStageText = Number.isFinite(Number(p.force_stage)) ? 'S' + Math.round(Number(p.force_stage)) : '--';
                    return (
                        '<tr class="' + cls + '" data-idx="' + idx + '" style="background:' + bgColor + ';">' +
                        '<td>' + fmtInt(p.time_ms) + ' ms</td>' +
                        '<td><div style="display:flex; align-items:center; gap:4px;"><input type="checkbox" class="dmp-accum-chk" data-idx="' + idx + '"' + checked + '>' + mark + '</div></td>' +
                        '<td>' + p.seq + '</td>' +
                        '<td>' + time + '</td>' +
                        '<td>' + statusCell + '</td>' +
                        '<td><span class="dmp-anomaly-pill">' + anoLabel + '</span></td>' +
                        '<td class="dmp-slip-freeze dmp-slip-freeze-1">' + refl + '</td>' +
                        '<td class="dmp-slip-freeze dmp-slip-freeze-2">' + target + '</td>' +
                        '<td class="dmp-slip-freeze dmp-slip-freeze-3">' + actual + '</td>' +
                        '<td class="dmp-slip-freeze dmp-slip-freeze-4">' + err + '</td>' +
                        '<td>' + this._escape(sampleText) + '</td>' +
                        '<td title="' + this._escape(this._fmtDistMm(p.distance_mm, p) + ' mm') + '">' + distCell + '</td>' +
                        '<td title="' + this._escape(this._fmtDistMm(fwUncal, p) + ' mm') + '">' + uncalCell + '</td>' +
                        '<td>' + fmtInt(p.pulse_width) + '</td>' +
                        '<td>' + this._escape(this._formatStageLabel(p)) + '</td>' +
                        '<td>' + forceStageText + '</td>' +
                        '<td>' + fmtInt(p.amplitude) + '</td>' +
                        '<td>' + fmtInt(p.peak_index) + '</td>' +
                        '<td>' + fmtInt(p.front_x10) + '</td>' +
                        '<td title="front_dist_raw=' + fmtInt(p.front_dist_raw) + '">' + this._fmtDistM(p.front_distance_mm, p) + '</td>' +
                        '<td>' + fmtInt(p.peak_x10) + '</td>' +
                        '<td title="peak_dist_raw=' + fmtInt(p.peak_dist_raw) + '">' + this._fmtDistM(p.peak_distance_mm, p) + '</td>' +
                        '<td>' + fmt((p.quality_x1000 || 0) / 1000.0, 2) + '</td>' +
                        '<td>' + fmtInt(p.dbg_ver) + '</td>' +
                        '<td>' + fmtInt(p.stop_reason) + '</td>' +
                        '<td>' + fmtInt(p.actual_seg_count) + '</td>' +
                        '<td>' + fmtInt(p.drift) + '</td>' +
                        '<td>' + fmtInt(p.anchor_pos) + '</td>' +
                        '<td>' + fmtInt(p.peak_pos) + '</td>' +
                        '<td title="净峰@100: 等效100次累加净峰">' + fmtInt(p.signal_norm100) + '</td>' +
                        '<td>' + fmtInt(p.noise_max) + '</td>' +
                        '<td>' + fmtInt(p.freq_raw) + '</td>' +
                        '<td>' + fmtInt(p.add_num_wave) + '</td>' +
                        '<td>' + fmtInt(p.apd_vol) + '</td>' +
                        '<td>' + fmtInt(p.ld_vol) + '</td>' +
                        '<td>' + (Number.isFinite(p.mcu_temp_x10) ? fmt(p.mcu_temp_x10 / 10.0, 1) : '--') + '</td>' +
                        '<td>' + fmtInt(p.wave_count) + '</td>' +
                        '<td title="' + projectName + '">' + (projectName || '--') + '</td>' +
                        '<td title="' + noteEsc + '">' + (tagEsc ? tagEsc + ' ' : '') + noteShort + '</td>' +
                        '<td>' + (dbId ? '<button class="dmp-row-btn" data-act="note-row" data-id="' + dbId + '" data-table="' + this._escape(p._db_table || '') + '" title="编辑备注/tag">📝</button>' : '<span style="opacity:.4;">--</span>') + '</td>' +
                        '</tr>'
                    );
                });
                this._injectTableChunked(
                    wrap,
                    '<table class="dmp-slip-table">' +
                    '<thead>' +
                    '<tr>' +
                    '<th>耗时</th><th>累</th><th>#</th><th>时间</th><th>状态</th><th>异常</th>' +
                    '<th class="dmp-slip-freeze dmp-slip-freeze-1">反射率</th><th class="dmp-slip-freeze dmp-slip-freeze-2">目标(mm)</th><th class="dmp-slip-freeze dmp-slip-freeze-3">滑台(mm)</th><th class="dmp-slip-freeze dmp-slip-freeze-4">误差(mm)</th><th>样本</th>' +
                    '<th>距离(m)</th><th>thr/未校(m)</th>' +
                    '<th>宽度</th><th>阶段</th><th>强制段</th><th>幅值</th>' +
                    '<th>峰位</th><th>front×10</th><th>front距(m)</th><th>peak×10</th><th>peak距(m)</th>' +
                    '<th>质量</th><th>dbg</th><th>停因</th><th>段数</th>' +
                    '<th>漂移</th><th>首峰</th><th>终峰</th><th title="等效100次累加净峰">净峰@100</th>' +
                    '<th>噪声</th><th>频率</th><th>累加</th><th>APD</th><th>LD</th><th>温度</th>' +
                    '<th>点数</th>' +
                    '<th>会话</th>' +
                    '<th>备注</th><th>📝</th>' +
                    '</tr>' +
                    '</thead>' +
                    '<tbody>',
                    rows,
                    '</tbody></table>',
                    () => this._renderAccumUi(),
                    prevScrollTop
                );
                return;
            }
            const rows = displayPts.map((p) => {
                const idx = _idxMap.has(p) ? _idxMap.get(p) : allPts.indexOf(p);
                const cls = idx === this._activeIndex ? 'active' : '';
                const time = new Date(p.ts).toLocaleTimeString();
                const status = this._statusHtml(p);
                const ano = p.anomaly_code || 'sparse';
                const anoLabel = ANOMALY_LABEL[ano] || ano;
                const bgColor = ANOMALY_COLOR[ano] || 'transparent';
                const tagEsc = this._escape(p.user_tag || '');
                const noteEsc = this._escape(p.note || '');
                const noteShort = noteEsc.length > 16 ? noteEsc.slice(0, 16) + '…' : noteEsc;
                const projectName = this._escape(p.project_name || '');
                const dbId = p.db_id || '';
                const selected = this._isAccumSelected(p);
                const checked = selected ? ' checked' : '';
                const mark = this._accumMode === 'auto' && autoKeys.has(this._pointSelKey(p))
                    ? '<span title="自动最近累加成员" style="color:#ffd24a; font-size:10px;">A</span>'
                    : '';
                const algo = p._algoMatched || null;
                const algoGate = this._fmtAlgoGate(algo);
                const statusCell = '<div class="dmp-status-cell"><div class="dmp-cell-main">' + status + '</div>' + (algoGate || '<div class="dmp-cell-algo"></div>') + '</div>';
                const fwUncal = Number.isFinite(p.thr_mm) ? p.thr_mm : p.uncal_dist_mm;
                const fwDistMm = this._normalizeDistanceMm(p.distance_mm, p);
                const algoDistMm = algo ? Number(algo.wave_est_dist_mm) : NaN;
                const distCell = this._algoCell(
                    this._fmtDistM(p.distance_mm, p),
                    algo ? this._fmtAlgoM(algo.wave_est_dist_mm) : '',
                    algo && Number.isFinite(algoDistMm) && Number.isFinite(fwDistMm)
                        ? this._fmtCompareDelta(algoDistMm - fwDistMm, 1) + 'mm'
                        : '',
                    algo && Math.abs(algoDistMm - fwDistMm) > 100
                );
                const uncalCell = this._algoCell(
                    this._fmtDistM(fwUncal, p),
                    algo ? this._fmtAlgoM(algo.wave_est_uncal_dist_mm) : '',
                    algo && Number.isFinite(Number(algo.dist_delta_mm)) ? this._fmtCompareDelta(algo.dist_delta_mm, 1) + 'mm' : '',
                    algo && Math.abs(Number(algo.dist_delta_mm)) > 100
                );
                const forceStageText = Number.isFinite(Number(p.force_stage)) ? 'S' + Math.round(Number(p.force_stage)) : '--';
                return (
                    '<tr class="' + cls + '" data-idx="' + idx + '" style="background:' + bgColor + ';">' +
                    '<td>' + fmtInt(p.time_ms) + ' ms</td>' +
                    '<td><div style="display:flex; align-items:center; gap:4px;"><input type="checkbox" class="dmp-accum-chk" data-idx="' + idx + '"' + checked + '>' + mark + '</div></td>' +
                    '<td>' + p.seq + '</td>' +
                    '<td>' + time + '</td>' +
                    '<td>' + statusCell + '</td>' +
                    '<td><span class="dmp-anomaly-pill">' + anoLabel + '</span></td>' +
                    '<td title="' + this._escape(this._fmtDistMm(p.distance_mm, p) + ' mm') + '">' + distCell + '</td>' +
                    '<td title="' + this._escape(this._fmtDistMm(fwUncal, p) + ' mm') + '">' + uncalCell + '</td>' +
                    '<td>' + fmtInt(p.pulse_width) + '</td>' +
                    '<td>' + this._escape(this._formatStageLabel(p)) + '</td>' +
                    '<td>' + forceStageText + '</td>' +
                    '<td>' + fmtInt(p.amplitude) + '</td>' +
                    '<td>' + fmtInt(p.peak_index) + '</td>' +
                    '<td>' + fmtInt(p.front_x10) + '</td>' +
                    '<td title="front_dist_raw=' + fmtInt(p.front_dist_raw) + '">' + this._fmtDistM(p.front_distance_mm, p) + '</td>' +
                    '<td>' + fmtInt(p.peak_x10) + '</td>' +
                    '<td title="peak_dist_raw=' + fmtInt(p.peak_dist_raw) + '">' + this._fmtDistM(p.peak_distance_mm, p) + '</td>' +
                    '<td>' + fmt((p.quality_x1000 || 0) / 1000.0, 2) + '</td>' +
                    '<td>' + fmtInt(p.dbg_ver) + '</td>' +
                    '<td>' + fmtInt(p.stop_reason) + '</td>' +
                    '<td>' + fmtInt(p.actual_seg_count) + '</td>' +
                    '<td>' + fmtInt(p.drift) + '</td>' +
                    '<td>' + fmtInt(p.anchor_pos) + '</td>' +
                    '<td>' + fmtInt(p.peak_pos) + '</td>' +
                    '<td title="净峰@100: 等效100次累加净峰">' + fmtInt(p.signal_norm100) + '</td>' +
                    '<td>' + fmtInt(p.noise_max) + '</td>' +
                    '<td>' + fmtInt(p.freq_raw) + '</td>' +
                    '<td>' + fmtInt(p.add_num_wave) + '</td>' +
                    '<td>' + fmtInt(p.apd_vol) + '</td>' +
                    '<td>' + fmtInt(p.ld_vol) + '</td>' +
                    '<td>' + (Number.isFinite(p.mcu_temp_x10) ? fmt(p.mcu_temp_x10 / 10.0, 1) : '--') + '</td>' +
                    '<td>' + fmtInt(p.wave_count) + '</td>' +
                    '<td title="' + projectName + '">' + (projectName || '--') + '</td>' +
                    '<td title="' + noteEsc + '">' + (tagEsc ? tagEsc + ' ' : '') + noteShort + '</td>' +
                    '<td>' + (dbId ? '<button class="dmp-row-btn" data-act="note-row" data-id="' + dbId + '" data-table="' + this._escape(p._db_table || '') + '" title="编辑备注/tag">📝</button>' : '<span style="opacity:.4;">--</span>') + '</td>' +
                    '</tr>'
                );
            });
            this._injectTableChunked(
                wrap,
                '<table>' +
                '<thead>' +
                '<tr>' +
                '<th>耗时</th><th>累</th><th>#</th><th>时间</th><th>状态</th><th>异常</th>' +
                '<th>距离(m)</th><th>thr/未校(m)</th>' +
                '<th>宽度</th><th>阶段</th><th>强制段</th><th>幅值</th>' +
                '<th>峰位</th><th>front×10</th><th>front距(m)</th><th>peak×10</th><th>peak距(m)</th>' +
                '<th>质量</th><th>dbg</th><th>停因</th><th>段数</th>' +
                '<th>漂移</th><th>首峰</th><th>终峰</th><th title="等效100次累加净峰">净峰@100</th>' +
                '<th>噪声</th><th>频率</th><th>累加</th><th>APD</th><th>LD</th><th>温度</th>' +
                '<th>点数</th>' +
                '<th>会话</th>' +
                '<th>备注</th><th>📝</th>' +
                '</tr>' +
                '</thead>' +
                '<tbody>',
                rows,
                '</tbody></table>',
                () => this._renderAccumUi(),
                prevScrollTop
            );
        },

        // 性能: 分块注入表格行, 避免一次性 innerHTML 大表(500行×40列)同步阻塞 UI 线程造成卡死.
        // 先注入表头 + 首屏行(立即可见), 剩余行用 requestAnimationFrame 分批 append, 主线程每批之间让出.
        _injectTableChunked(wrap, openHtml, rowArr, closeHtml, onDone, prevScrollTop) {
            // 取消上一次未完成的分块渲染 (避免重复/竞态)
            this._renderToken = (this._renderToken || 0) + 1;
            const token = this._renderToken;
            const FIRST = 80;   // 首屏立即渲染行数
            const CHUNK = 120;  // 后续每帧追加行数
            wrap.innerHTML = openHtml + rowArr.slice(0, FIRST).join('') + closeHtml;
            const tbody = wrap.querySelector('tbody');
            if (typeof prevScrollTop === 'number') wrap.scrollTop = prevScrollTop;
            this._bindTableRows(wrap);
            if (typeof onDone === 'function') onDone();
            if (!tbody || rowArr.length <= FIRST) return;
            let pos = FIRST;
            const step = () => {
                if (token !== this._renderToken) return;       // 已被新渲染取代
                if (!tbody.isConnected) return;
                const next = rowArr.slice(pos, pos + CHUNK).join('');
                if (next) tbody.insertAdjacentHTML('beforeend', next);
                pos += CHUNK;
                if (pos < rowArr.length) {
                    (window.requestAnimationFrame || window.setTimeout)(step);
                }
            };
            (window.requestAnimationFrame || window.setTimeout)(step);
        },

        _bindTableRows(wrap) {
            if (!wrap || wrap._dmpRowsDelegated) return;
            wrap._dmpRowsDelegated = true;
            wrap.addEventListener('click', (e) => {
                const target = e.target;
                if (!target) return;
                if (target.closest('.dmp-accum-chk')) {
                    e.stopPropagation();
                    return;
                }
                if (target.closest('[data-act="note-row"]')) return;
                const tr = target.closest('tbody tr[data-idx]');
                if (!tr || !wrap.contains(tr)) return;
                const idx = Number(tr.getAttribute('data-idx'));
                if (Number.isFinite(idx)) this._setActive(idx);
            });
            wrap.addEventListener('change', (e) => {
                const target = e.target;
                const el = target && target.closest && target.closest('.dmp-accum-chk');
                if (!el || !wrap.contains(el)) return;
                const idx = Number(el.getAttribute('data-idx'));
                this._toggleAccumSelectedByIndex(idx, !!el.checked);
            });
        },

        _setActive(idx) {
            const pts = this._historyMode ? this._historyPoints : this._points;
            if (idx < 0 || idx >= pts.length) return;
            this._activeIndex = idx;
            const p = pts[idx];
            this._persistUiState();
            // 历史模式 且未加载波形 -> 异步拉取
            if (this._historyMode && p && !p.wave_b64 && p.db_id) {
                this._lazyLoadWave(p);
            }
            if (this._accumEnabled && this._accumMode === 'auto') {
                const autoPts = this._getAutoAccumPoints();
                autoPts.forEach((item) => {
                    if (this._historyMode && item && !item.wave_b64 && item.db_id) this._lazyLoadWave(item);
                });
            }
            const wave = this._currentWave();
            const startEl = this._root.querySelector('#dmp-wave-start');
            const endEl = this._root.querySelector('#dmp-wave-end');
            if (wave.length && startEl && endEl) {
                const prevStart = Number(startEl.value);
                const prevEnd = Number(endEl.value);
                const start = Number.isFinite(prevStart) ? Math.max(0, Math.min(wave.length - 1, Math.round(prevStart))) : 0;
                const end = Number.isFinite(prevEnd) ? Math.max(start + 1, Math.min(wave.length, Math.round(prevEnd))) : wave.length;
                startEl.value = String(start);
                endEl.value = String(end);
            }
            // Performance: avoid full table re-render on row click.
            // Only re-render if accum auto mode needs recalc.
            if (this._accumEnabled && this._accumMode === 'auto') {
                this._renderTable();
            } else {
                this._updateActiveRow();
            }
            this._renderWaveform();
            this._syncSelection();
        },

        _updateActiveRow() {
            if (!this._root) return false;
            const wrap = this._root.querySelector('#dmp-table-wrap');
            if (!wrap) return false;
            // Performance: toggle only the previously-active and newly-active rows
            // instead of scanning all rows with querySelectorAll
            const prev = wrap.querySelector('tbody tr.active[data-idx]');
            if (prev) prev.classList.remove('active');
            const next = wrap.querySelector(`tbody tr[data-idx="${this._activeIndex}"]`);
            if (next) { next.classList.add('active'); return true; }
            // Fallback: if targeted row not in DOM (chunked render), do full scan
            const rows = wrap.querySelectorAll('tbody tr[data-idx]');
            if (!rows.length) return false;
            let found = false;
            rows.forEach((tr) => {
                const active = Number(tr.getAttribute('data-idx')) === this._activeIndex;
                tr.classList.toggle('active', active);
                if (active) found = true;
            });
            return found;
        },

        getSelectionState() {
            const pts = this._historyMode ? this._historyPoints : this._points;
            const point = (this._activeIndex >= 0 && this._activeIndex < pts.length) ? pts[this._activeIndex] : null;
            const accumPts = this._getAccumSelectedPoints();
            const accumIds = accumPts
                .map(p => Number(p && p.db_id))
                .filter(v => Number.isFinite(v) && v > 0);
            return {
                historyMode: !!this._historyMode,
                activeIndex: this._activeIndex,
                total: pts.length,
                point: point || null,
                accumSelection: (this._accumEnabled && this._chartTab === 'accum' && accumIds.length)
                    ? {
                        enabled: true,
                        mode: this._accumMode,
                        count: accumIds.length,
                        measureIds: accumIds,
                        autoRecentCount: this._accumAutoRecentCount,
                        filterMode: 'raw',
                    }
                    : null,
            };
        },

        findPointByDbId(dbId) {
            const target = Number(dbId);
            if (!Number.isFinite(target)) return null;
            const activeList = this._historyMode ? this._historyPoints : this._points;
            const passiveList = this._historyMode ? this._points : this._historyPoints;
            const scan = (list, historyMode) => {
                if (!Array.isArray(list)) return null;
                const idx = list.findIndex(p => Number(p && p.db_id) === target);
                if (idx < 0) return null;
                return {
                    historyMode: !!historyMode,
                    activeIndex: idx,
                    total: list.length,
                    point: list[idx],
                };
            };
            return scan(activeList, this._historyMode) || scan(passiveList, !this._historyMode);
        },

        setActiveByDbId(dbId) {
            const found = this.findPointByDbId(dbId);
            if (!found) return false;
            if (found.historyMode !== this._historyMode) return false;
            this._setActive(found.activeIndex);
            this._restoredAnchorDbId = Number(dbId);
            return true;
        },

        setActiveByIndex(idx) {
            this._setActive(Number(idx));
        },

        _tryRestoreActiveFromState() {
            const target = Number(this._restoredAnchorDbId);
            if (!Number.isFinite(target) || target <= 0) return false;
            const pts = this._historyMode ? this._historyPoints : this._points;
            const idx = Array.isArray(pts) ? pts.findIndex((p) => Number(p && p.db_id) === target) : -1;
            if (idx < 0) return false;
            this._activeIndex = idx;
            this._restoredAnchorDbId = null;
            return true;
        },

        shiftSelection(delta) {
            const pts = this._historyMode ? this._historyPoints : this._points;
            if (!pts.length) return;
            const base = Number.isFinite(this._activeIndex) && this._activeIndex >= 0 ? this._activeIndex : 0;
            const next = Math.max(0, Math.min(pts.length - 1, base + Number(delta || 0)));
            this._setActive(next);
        },

        _syncSelection() {
            if (!this._syncAlgoTrace) return;
            if (!window.AlgoTracePanel || !window.AlgoTracePanel._visible || !window.AlgoTracePanel._syncWithDebug) return;
            const state = this.getSelectionState();
            try {
                window.dispatchEvent(new CustomEvent('debug-measure-selection-changed', {
                    detail: state,
                }));
            } catch (e) {}
        },

        async _lazyLoadWave(p) {
            if (p && p._db_table === 'fast_range_records') return;
            if (!p || !Number.isFinite(Number(p.db_id)) || p.wave_b64) return;
            const table = p._db_table === 'range_snapshots' ? 'range_snapshots' : 'debug_measures';
            const key = table + ':' + Number(p.db_id);
            if (this._waveLoadPromises.has(key)) return this._waveLoadPromises.get(key);
            const request = (async () => {
                try {
                    const apiName = table === 'range_snapshots' ? 'debug_db_get_range_snapshot' : 'debug_db_get';
                    const r = await API.call(apiName, p.db_id, true);
                    if (!r || !r.success || !r.item) return;
                    this._mergeDbRecordIntoPoint(p, r.item);
                    this._waveCache.delete(p.seq);  // 新波形到达后只解码一次
                    const current = this._currentPoint();
                    const stillActive = current === p || (current && Number(current.db_id) === Number(p.db_id));
                    if (!stillActive) return;       // 旧请求完成时不得覆盖新选中的图
                    this._updateActiveRow();
                    if (this._accumEnabled && this._accumMode === 'auto') this._renderTable();
                    this._renderAccumUi();
                    this._renderWaveform();
                } catch (e) {
                    console.warn('[dmp] lazy load wave failed:', e);
                } finally {
                    this._waveLoadPromises.delete(key);
                }
            })();
            this._waveLoadPromises.set(key, request);
            return request;
        },

        _pointSelKey(p) {
            if (!p) return '';
            if (p.db_id != null && Number.isFinite(Number(p.db_id))) return 'db:' + Number(p.db_id);
            return 'seq:' + Number(p.seq || 0);
        },

        _fmtDistMm(value, point = null) {
            const n = this._normalizeDistanceMm(value, point);
            return Number.isFinite(n) ? n.toFixed(1) : '--';
        },

        _fmtDistM(value, point = null) {
            const n = this._normalizeDistanceMm(value, point);
            return Number.isFinite(n) ? (n / 1000.0).toFixed(3) : '--';
        },

        _usesLegacyDistanceScale(point) {
            if (!point || typeof point !== 'object') return false;
            return point.legacy_wave === true
                || point._db_table === 'debug_measures'
                || point.db_table === 'debug_measures';
        },

        _normalizeDistanceMm(value, point = null) {
            const n = Number(value);
            if (!Number.isFinite(n)) return NaN;
            // 早期导入的 debug_measures 把 i2 距离按旧协议比例存大了 100 倍。
            // 新 range_snapshots/滑台数据的 1100m、1250m 本来就会超过 1e6 mm,
            // 所以只能按来源兼容，不能再按数值大小全局猜。
            return (this._usesLegacyDistanceScale(point) && Math.abs(n) >= 1000000) ? n / 100.0 : n;
        },

        _isAccumSelected(p) {
            if (this._accumMode === 'auto') {
                const pts = this._historyMode ? this._historyPoints : this._points.filter(item => this._passFilter(item));
                return this._getAutoAccumPoints(pts).some((item) => this._pointSelKey(item) === this._pointSelKey(p));
            }
            return this._accumSelectedKeys.has(this._pointSelKey(p));
        },

        _toggleAccumSelectedByIndex(idx, checked) {
            const pts = this._historyMode ? this._historyPoints : this._points;
            const p = (idx >= 0 && idx < pts.length) ? pts[idx] : null;
            if (!p) return;
            if (this._accumMode === 'auto') {
                this._accumMode = 'manual';
                this._accumSelectedKeys.clear();
                const autoPts = this._getAutoAccumPoints();
                autoPts.forEach((item) => {
                    const autoKey = this._pointSelKey(item);
                    if (autoKey) this._accumSelectedKeys.add(autoKey);
                });
            }
            const key = this._pointSelKey(p);
            if (!key) return;
            if (checked) {
                this._accumSelectedKeys.add(key);
                if (!p.wave_b64 && p.db_id) this._lazyLoadWave(p);
            } else {
                this._accumSelectedKeys.delete(key);
            }
            this._persistUiState();
            this._renderAccumUi();
            this._renderWaveform();
            this._syncSelection();
        },

        _clearAccumSelection() {
            this._accumSelectedKeys.clear();
            this._persistUiState();
            this._renderTable();
            this._renderAccumUi();
            this._renderWaveform();
            this._syncSelection();
        },

        _getAutoAccumPoints(sourcePts) {
            const pts = Array.isArray(sourcePts)
                ? sourcePts
                : (this._historyMode ? this._historyPoints : this._points.filter(p => this._passFilter(p)));
            const count = Math.max(1, Number(this._accumAutoRecentCount) || 1);
            const validPts = pts.filter((p) => p && (p.wave_b64 || p.db_id));
            if (!validPts.length) return [];
            const activePoint = (Number.isFinite(this._activeIndex) && this._activeIndex >= 0)
                ? ((this._historyMode ? this._historyPoints : this._points)[this._activeIndex] || null)
                : null;
            const activeKey = this._pointSelKey(activePoint);
            let endIdx = validPts.length - 1;
            if (activeKey) {
                const found = validPts.findIndex((p) => this._pointSelKey(p) === activeKey);
                if (found >= 0) endIdx = found;
            }
            const startIdx = Math.max(0, endIdx - count + 1);
            return validPts.slice(startIdx, endIdx + 1);
        },

        _getWaveForPoint(p) {
            if (!p || !p.wave_b64) return [];
            if (this._waveCache.has(p.seq)) return this._waveCache.get(p.seq);
            const wave = this._decodeWaveB64(p.wave_b64, p);
            this._waveCache.set(p.seq, wave);
            return wave;
        },

        _getAccumSelectedPoints() {
            const pts = this._historyMode ? this._historyPoints : this._points.filter(p => this._passFilter(p));
            if (this._accumMode === 'auto') return this._getAutoAccumPoints(pts);
            return pts.filter(p => this._accumSelectedKeys.has(this._pointSelKey(p)));
        },

        _buildAccumWave() {
            const pts = this._getAccumSelectedPoints();
            const waves = [];
            let maxLen = 0;
            for (const p of pts) {
                const w = this._getWaveForPoint(p);
                if (w && w.length) {
                    waves.push({ point: p, wave: w });
                    if (w.length > maxLen) maxLen = w.length;
                }
            }
            if (!maxLen || !waves.length) return { count: 0, selectedCount: pts.length, waves: [], sum: [] };
            const sum = new Array(maxLen).fill(0);
            for (const item of waves) {
                const w = item.wave;
                for (let i = 0; i < w.length; i++) sum[i] += Number(w[i]) || 0;
            }
            return { count: waves.length, selectedCount: pts.length, waves, sum };
        },

        _decodeWaveB64(b64, point = null) {
            if (!b64) return [];
            try {
                const binary = atob(String(b64));
                const count = Math.floor(binary.length / 2);
                const wave = new Array(count);
                for (let i = 0; i < count; i++) {
                    wave[i] = (binary.charCodeAt(i * 2) << 8) | binary.charCodeAt(i * 2 + 1);
                }
                const freqRaw = Number(point?.freq_raw);
                const addNumWave = Number(point?.add_num_wave);
                if (wave.length > 2 && Number.isFinite(freqRaw) && Number.isFinite(addNumWave)
                    && freqRaw > 0 && addNumWave > 0 && wave[0] === freqRaw && wave[1] === addNumWave) {
                    return wave.slice(2);
                }
                return wave;
            } catch (e) { return []; }
        },

        _currentWave() {
            if (this._chartTab === 'accum' && this._accumEnabled) {
                return this._buildAccumWave().sum || [];
            }
            const idx = this._activeIndex;
            const pts = this._historyMode ? this._historyPoints : this._points;
            if (idx < 0 || idx >= pts.length) return [];
            const p = pts[idx];
            return this._getWaveForPoint(p);
        },

        _currentPoint() {
            const pts = this._historyMode ? this._historyPoints : this._points;
            const idx = this._activeIndex;
            if (idx < 0 || idx >= pts.length) return null;
            return pts[idx] || null;
        },

        _isViewportFullWave(wave) {
            if (!wave || !wave.length || !this._root) return true;
            const startEl = this._root.querySelector('#dmp-wave-start');
            const endEl = this._root.querySelector('#dmp-wave-end');
            const start = Number(startEl?.value);
            const end = Number(endEl?.value);
            if (!Number.isFinite(start) || !Number.isFinite(end)) return true;
            return start <= 0 && end >= wave.length;
        },

        _renderFastRangeTrend(ctx, cssW, cssH) {
            const allPts = this._historyMode ? this._historyPoints : this._points.filter(p => this._passFilter(p));
            const pts = allPts.filter(p => this._pointFuncTab(p) === 'fast_range' && Number.isFinite(this._normalizeDistanceMm(p.distance_mm, p))).slice(-80);
            this._geom = null;
            if (!pts.length) {
                ctx.fillStyle = 'rgba(255,255,255,0.45)';
                ctx.font = '12px sans-serif';
                ctx.textAlign = 'center';
                ctx.fillText('暂无快速测距趋势数据', cssW / 2, cssH / 2);
                return;
            }
            const values = pts.map(p => this._normalizeDistanceMm(p.distance_mm, p) / 1000.0);
            let yMin = Math.min(...values);
            let yMax = Math.max(...values);
            if (yMin === yMax) { yMin -= 0.5; yMax += 0.5; }
            const pad = (yMax - yMin) * 0.12;
            yMin -= pad; yMax += pad;
            const padL = 48, padR = 18, padT = 16, padB = 30;
            const plotW = cssW - padL - padR;
            const plotH = cssH - padT - padB;
            const xToPx = (i) => padL + (pts.length <= 1 ? 0.5 : i / (pts.length - 1)) * plotW;
            const yToPx = (v) => padT + (1 - (v - yMin) / (yMax - yMin)) * plotH;
            ctx.strokeStyle = 'rgba(255,255,255,0.08)';
            ctx.lineWidth = 1;
            ctx.fillStyle = 'rgba(255,255,255,0.58)';
            ctx.font = '11px sans-serif';
            ctx.textAlign = 'right';
            ctx.textBaseline = 'middle';
            for (let t = 0; t <= 4; t++) {
                const yv = yMin + (yMax - yMin) * (t / 4);
                const yp = yToPx(yv);
                ctx.beginPath(); ctx.moveTo(padL, yp); ctx.lineTo(cssW - padR, yp); ctx.stroke();
                ctx.fillText(yv.toFixed(3), padL - 5, yp);
            }
            ctx.beginPath();
            values.forEach((v, i) => {
                const x = xToPx(i), y = yToPx(v);
                if (i === 0) ctx.moveTo(x, y);
                else ctx.lineTo(x, y);
            });
            ctx.strokeStyle = '#34d399';
            ctx.lineWidth = 1.8;
            ctx.stroke();
            const last = pts[pts.length - 1];
            const lx = xToPx(values.length - 1), ly = yToPx(values[values.length - 1]);
            ctx.fillStyle = '#ffd24a';
            ctx.beginPath(); ctx.arc(lx, ly, 4, 0, Math.PI * 2); ctx.fill();
            ctx.fillStyle = 'rgba(230,240,255,0.85)';
            ctx.textAlign = 'left';
            ctx.textBaseline = 'top';
            ctx.fillText('最近 ' + this._fmtDistM(last.distance_mm, last) + 'm / ' + (Number.isFinite(last.time_ms) ? Math.round(last.time_ms) + 'ms' : '--'), padL, 4);
            ctx.textAlign = 'center';
            ctx.textBaseline = 'top';
            ctx.fillStyle = 'rgba(255,255,255,0.50)';
            ctx.fillText('最近 ' + pts.length + ' 条快速测距', padL + plotW / 2, padT + plotH + 8);
        },

        _renderWaveform() {
            if (!this._root) return;
            const canvas = this._root.querySelector('#dmp-wave-chart');
            if (!canvas) return;
            this._renderAccumUi();
            // 重置 hi-DPI 缩放, 适配窗口
            const cssW = canvas.clientWidth || canvas.parentElement?.clientWidth || 660;
            const cssH = canvas.clientHeight || 240;
            const dpr = window.devicePixelRatio || 1;
            canvas.width = Math.floor(cssW * dpr);
            canvas.height = Math.floor(cssH * dpr);
            const ctx = canvas.getContext('2d');
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
            ctx.clearRect(0, 0, cssW, cssH);

            if (this._normalizeFuncTab(this._funcTab) === 'fast_range') {
                this._renderFastRangeTrend(ctx, cssW, cssH);
                return;
            }

            const wave = this._currentWave();
            if (!wave.length) {
                ctx.fillStyle = 'rgba(255,255,255,0.45)';
                ctx.font = '12px sans-serif';
                ctx.textAlign = 'center';
                ctx.fillText(this._chartTab === 'accum' ? '暂无可累加波形数据' : '暂无波形数据', cssW / 2, cssH / 2);
                return;
            }
            const startEl = this._root.querySelector('#dmp-wave-start');
            const endEl = this._root.querySelector('#dmp-wave-end');
            let start = Math.max(0, Math.min(wave.length - 1, Number(startEl?.value || 0) | 0));
            let end = Math.max(start + 1, Math.min(wave.length, Number(endEl?.value || wave.length) | 0));
            if (startEl) startEl.max = String(wave.length - 1);
            if (endEl) endEl.max = String(wave.length);
            const slice = wave.slice(start, end);
            const point = this._currentPoint();
            const accumInfo = this._buildAccumWave();
            const isAccumView = this._chartTab === 'accum' && this._accumEnabled && accumInfo.count > 0;
            const peakIndex = Number(point?.peak_index);
            const baseline = Number(point?.baseline);
            const frontIdx = Number.isFinite(Number(point?.front_x10)) ? Number(point.front_x10) / 10.0 : null;
            const peakX10Idx = Number.isFinite(Number(point?.peak_x10)) ? Number(point.peak_x10) / 10.0 : null;
            const pulseWidth = Number(point?.pulse_width);

            const padL = 46, padR = 16, padT = 14, padB = 28;
            const plotW = cssW - padL - padR;
            const plotH = cssH - padT - padB;
            if (plotW <= 0 || plotH <= 0) return;

            // 存几何到 this._geom 供鼠标交互使用
            this._geom = {
                cssW, cssH, padL, padR, padT, padB, plotW, plotH,
                start, end, sliceLen: slice.length
            };

            let yMin = Infinity, yMax = -Infinity;
            for (let i = 0; i < slice.length; i++) {
                if (slice[i] < yMin) yMin = slice[i];
                if (slice[i] > yMax) yMax = slice[i];
            }
            if (!isFinite(yMin) || !isFinite(yMax)) { yMin = 0; yMax = 1; }
            if (yMin === yMax) { yMax = yMin + 1; }
            const yPad = (yMax - yMin) * 0.08;
            yMin -= yPad; yMax += yPad;
            const xToPx = (i) => padL + (i / Math.max(1, slice.length - 1)) * plotW;
            const yToPx = (v) => padT + (1 - (v - yMin) / (yMax - yMin)) * plotH;

            // grid
            ctx.strokeStyle = 'rgba(255,255,255,0.06)';
            ctx.lineWidth = 1;
            ctx.fillStyle = 'rgba(255,255,255,0.55)';
            ctx.font = '11px sans-serif';
            ctx.textAlign = 'right';
            ctx.textBaseline = 'middle';
            const yTicks = 5;
            for (let t = 0; t <= yTicks; t++) {
                const yv = yMin + (yMax - yMin) * (t / yTicks);
                const yp = yToPx(yv);
                ctx.beginPath(); ctx.moveTo(padL, yp); ctx.lineTo(cssW - padR, yp); ctx.stroke();
                ctx.fillText(yv.toFixed(0), padL - 4, yp);
            }
            ctx.textAlign = 'center';
            ctx.textBaseline = 'top';
            const xTicks = 6;
            for (let t = 0; t <= xTicks; t++) {
                const ratio = t / xTicks;
                const xv = start + ratio * (slice.length - 1);
                const xp = padL + ratio * plotW;
                ctx.beginPath(); ctx.moveTo(xp, padT); ctx.lineTo(xp, padT + plotH); ctx.stroke();
                ctx.fillText(String(Math.round(xv)), xp, padT + plotH + 6);
            }

            // baseline (optional)
            if (!isAccumView && Number.isFinite(baseline)) {
                ctx.strokeStyle = 'rgba(255,180,32,0.55)';
                ctx.setLineDash([4, 4]);
                ctx.beginPath();
                const bp = yToPx(baseline);
                ctx.moveTo(padL, bp); ctx.lineTo(cssW - padR, bp); ctx.stroke();
                ctx.setLineDash([]);
                ctx.fillStyle = 'rgba(255,180,32,0.85)';
                ctx.textAlign = 'left';
                ctx.fillText('baseline ' + baseline.toFixed(0), padL + 4, bp - 8);
            }

            // ADC line + fill
            if (isAccumView) {
                for (const item of accumInfo.waves) {
                    const member = item.wave.slice(start, Math.min(end, item.wave.length));
                    if (!member.length) continue;
                    ctx.beginPath();
                    ctx.moveTo(xToPx(0), yToPx(member[0]));
                    for (let i = 1; i < member.length; i++) ctx.lineTo(xToPx(i), yToPx(member[i]));
                    ctx.strokeStyle = 'rgba(0,212,255,0.18)';
                    ctx.lineWidth = 1;
                    ctx.stroke();
                }
            }
            ctx.beginPath();
            ctx.moveTo(xToPx(0), yToPx(slice[0]));
            for (let i = 1; i < slice.length; i++) {
                ctx.lineTo(xToPx(i), yToPx(slice[i]));
            }
            ctx.strokeStyle = isAccumView ? '#ffd24a' : '#00d4ff';
            ctx.lineWidth = isAccumView ? 1.8 : 1.4;
            ctx.stroke();
            ctx.lineTo(xToPx(slice.length - 1), padT + plotH);
            ctx.lineTo(xToPx(0), padT + plotH);
            ctx.closePath();
            ctx.fillStyle = isAccumView ? 'rgba(255,210,74,0.10)' : 'rgba(0,212,255,0.10)';
            ctx.fill();

            // peak marker
            const accumPeak = isAccumView
                ? slice.reduce((best, v, i) => v > best.value ? { index: i, value: v } : best, { index: 0, value: slice[0] })
                : null;
            if ((isAccumView && accumPeak) || (!isAccumView && Number.isFinite(peakIndex) && peakIndex >= start && peakIndex < end)) {
                const localIdx = isAccumView ? accumPeak.index : (peakIndex - start);
                const px = xToPx(localIdx);
                const py = yToPx(slice[localIdx]);
                const absPeak = start + localIdx;
                ctx.fillStyle = isAccumView ? '#ffd24a' : '#ff5252';
                ctx.beginPath(); ctx.arc(px, py, 5, 0, Math.PI * 2); ctx.fill();
                ctx.fillStyle = isAccumView ? 'rgba(255,210,74,0.95)' : 'rgba(255,82,82,0.95)';
                ctx.textAlign = 'left';
                ctx.textBaseline = 'bottom';
                ctx.fillText(`${isAccumView ? 'acc peak' : 'peak'} ${absPeak} (${slice[localIdx]})`, Math.min(cssW - padR - 120, px + 8), py - 6);
            }

            // front_x10 marker (协议返回的前沿位置)
            if (!isAccumView && frontIdx != null && frontIdx >= start && frontIdx < end) {
                const localF = frontIdx - start;
                const fx = xToPx(localF);
                ctx.strokeStyle = 'rgba(52,211,153,0.85)';
                ctx.setLineDash([5, 4]);
                ctx.beginPath(); ctx.moveTo(fx, padT); ctx.lineTo(fx, padT + plotH); ctx.stroke();
                ctx.setLineDash([]);
                ctx.fillStyle = 'rgba(52,211,153,0.95)';
                ctx.textAlign = 'left';
                ctx.textBaseline = 'top';
                ctx.fillText(`front ${frontIdx.toFixed(1)}`, fx + 4, padT + 4);
            }

            if (!isAccumView && peakX10Idx != null && peakX10Idx >= start && peakX10Idx < end) {
                const localP = peakX10Idx - start;
                const px = xToPx(localP);
                ctx.strokeStyle = 'rgba(96,165,250,0.9)';
                ctx.setLineDash([3, 3]);
                ctx.beginPath(); ctx.moveTo(px, padT); ctx.lineTo(px, padT + plotH); ctx.stroke();
                ctx.setLineDash([]);
                ctx.fillStyle = 'rgba(96,165,250,0.95)';
                ctx.textAlign = 'left';
                ctx.textBaseline = 'top';
                ctx.fillText(`peak×10 ${peakX10Idx.toFixed(1)}`, px + 4, padT + 20);
            }

            // pulse_width marker, centered on peak when available. Width is in x100 sample units.
            if (!isAccumView && Number.isFinite(pulseWidth) && pulseWidth > 0 && Number.isFinite(peakIndex)) {
                const halfWidth = pulseWidth / 200.0;
                const leftIdx = peakIndex - halfWidth;
                const rightIdx = peakIndex + halfWidth;
                const visibleLeft = Math.max(leftIdx, start);
                const visibleRight = Math.min(rightIdx, end - 1);
                if (visibleRight > visibleLeft) {
                    const lx = xToPx(visibleLeft - start);
                    const rx = xToPx(visibleRight - start);
                    const y = padT + 18;
                    ctx.strokeStyle = 'rgba(255,212,0,0.72)';
                    ctx.lineWidth = 1;
                    ctx.beginPath();
                    ctx.moveTo(lx, y); ctx.lineTo(rx, y);
                    ctx.moveTo(lx, y - 4); ctx.lineTo(lx, y + 4);
                    ctx.moveTo(rx, y - 4); ctx.lineTo(rx, y + 4);
                    ctx.stroke();
                    ctx.fillStyle = 'rgba(255,212,0,0.92)';
                    ctx.textAlign = 'left';
                    ctx.textBaseline = 'bottom';
                    ctx.fillText(`width ${pulseWidth.toFixed(0)}`, Math.min(cssW - padR - 72, lx + 4), y - 5);
                }
            }

            // axes labels
            ctx.fillStyle = 'rgba(255,255,255,0.75)';
            ctx.textAlign = 'left';
            ctx.textBaseline = 'top';
            ctx.fillText(isAccumView ? `ADC(sum) x${accumInfo.count}` : 'ADC', 6, padT - 2);
            ctx.textAlign = 'right';
            ctx.textBaseline = 'bottom';
            ctx.fillText('采样点', cssW - 6, cssH - 6);

            // hover crosshair + tooltip
            if (this._hoverX != null) {
                const rect = canvas.getBoundingClientRect();
                const hx = this._hoverX - rect.left;
                if (hx >= padL && hx <= padL + plotW) {
                    const ratio = (hx - padL) / plotW;
                    const localIdx = Math.round(ratio * (slice.length - 1));
                    const val = slice[localIdx];
                    const absIdx = start + localIdx;
                    const cx = xToPx(localIdx);
                    const cy = yToPx(val);
                    ctx.strokeStyle = 'rgba(255,255,255,0.35)';
                    ctx.setLineDash([3, 3]);
                    ctx.beginPath();
                    ctx.moveTo(cx, padT); ctx.lineTo(cx, padT + plotH);
                    ctx.moveTo(padL, cy); ctx.lineTo(padL + plotW, cy);
                    ctx.stroke();
                    ctx.setLineDash([]);
                    ctx.fillStyle = '#ffffff';
                    ctx.beginPath(); ctx.arc(cx, cy, 3, 0, Math.PI * 2); ctx.fill();
                    const text = `idx=${absIdx}  adc=${val}`;
                    ctx.font = '11px sans-serif';
                    const tw = ctx.measureText(text).width + 10;
                    const th = 18;
                    let tx = cx + 8, ty = cy - th - 4;
                    if (tx + tw > cssW - padR) tx = cx - tw - 8;
                    if (ty < padT) ty = cy + 8;
                    ctx.fillStyle = 'rgba(0,0,0,0.78)';
                    ctx.fillRect(tx, ty, tw, th);
                    ctx.strokeStyle = 'rgba(0,212,255,0.6)';
                    ctx.strokeRect(tx, ty, tw, th);
                    ctx.fillStyle = '#e6f0ff';
                    ctx.textAlign = 'left';
                    ctx.textBaseline = 'middle';
                    ctx.fillText(text, tx + 5, ty + th / 2);
                }
            }

            // in-progress box zoom rectangle (shift+drag)
            const it = this._interact;
            if (it && it.mode === 'box') {
                const rect = canvas.getBoundingClientRect();
                const x0 = Math.max(padL, Math.min(padL + plotW, it.startX - rect.left));
                const x1 = Math.max(padL, Math.min(padL + plotW, it.currentX - rect.left));
                const bx = Math.min(x0, x1);
                const bw = Math.abs(x1 - x0);
                ctx.fillStyle = 'rgba(255,212,0,0.12)';
                ctx.fillRect(bx, padT, bw, plotH);
                ctx.strokeStyle = 'rgba(255,212,0,0.85)';
                ctx.setLineDash([4, 3]);
                ctx.strokeRect(bx, padT, bw, plotH);
                ctx.setLineDash([]);
            }
        },

        zoomToFront(options = {}) {
            const point = this._currentPoint();
            const frontIdx = Number(point?.front_x10) / 10.0;
            const wave = this._currentWave();
            if (!wave.length || !Number.isFinite(frontIdx)) return;
            const half = 80;
            const start = Math.max(0, Math.round(frontIdx - half));
            const end = Math.min(wave.length, Math.round(frontIdx + half));
            this._setViewport(start, end, { user: !options.auto });
        },

        zoomToPeak(options = {}) {
            const wave = this._currentWave();
            if (!wave.length || !this._root) return;
            const point = this._currentPoint();
            const peak = Number(point?.peak_index);
            if (!Number.isFinite(peak)) return;
            const half = 80;
            const start = Math.max(0, peak - half);
            const end = Math.min(wave.length, peak + half);
            const startEl = this._root.querySelector('#dmp-wave-start');
            const endEl = this._root.querySelector('#dmp-wave-end');
            if (!options.auto) this._viewportUserLocked = true;
            if (startEl) startEl.value = String(start);
            if (endEl) endEl.value = String(end);
            this._renderWaveform();
        },

        resetZoom() {
            this._viewportUserLocked = false;
            if (!this._root) return;
            const wave = this._currentWave();
            const startEl = this._root.querySelector('#dmp-wave-start');
            const endEl = this._root.querySelector('#dmp-wave-end');
            if (startEl) startEl.value = '0';
            if (endEl) endEl.value = String(wave.length || 1000);
            this._renderWaveform();
        }
    };

    window.DebugMeasurePanel = DebugMeasurePanel;

    // 初始 visible 状态恢复
    document.addEventListener('DOMContentLoaded', () => {
        try {
            if (localStorage.getItem(STORAGE_VISIBLE_KEY) === '1') {
                DebugMeasurePanel.show();
            } else {
                DebugMeasurePanel._ensureDom();
                DebugMeasurePanel._syncToggleBtn();
            }
        } catch (e) {}
    });
})();
