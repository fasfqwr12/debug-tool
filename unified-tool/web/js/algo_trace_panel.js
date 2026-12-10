(function () {
    'use strict';

    const PANEL_ID = 'algo-trace-overlay';
    const POS_KEY = 'algo_trace_panel_pos_v2';
    const VISIBLE_KEY = 'algo_trace_panel_visible';
    const MAX_LOGS = 120;

    const STAGES = [
        { key: 'acquire', title: '1. 采集层', desc: '输入测距请求与当前 profile，输出原始波形与采集上下文。' },
        { key: 'preprocess', title: '2. 预处理层', desc: '确定有效窗口、估 baseline、噪声中位与噪声尺度。' },
        { key: 'detect', title: '3. 候选峰检测层', desc: '找主峰或多峰，决定当前是否存在可信候选目标。' },
        { key: 'refine', title: '4. 峰位精修层', desc: 'front / centroid / bipolar，得到更稳定的主峰位置与脉宽。' },
        { key: 'judge', title: '5. 评分判决层', desc: '用统一规则输出 snr、score、flags、reject_reason。' },
        { key: 'distance', title: '6. 距离解算层', desc: '输出 uncal_dist，再做标定/温漂/walk 等补偿。' },
        { key: 'status', title: '7. 状态决策层', desc: '统一产出 ok / weak / no_target / drift / saturate 等状态。' },
        { key: 'packet', title: '8. 协议封包层', desc: '把核心字段 + 波形发给上位机，供 UI 与数据库记录。' },
    ];

    function fmt(v, fallback = '--') {
        if (v === null || v === undefined || v === '') return fallback;
        return String(v);
    }

    function num(v, digits = 0, fallback = '--') {
        const n = Number(v);
        return Number.isFinite(n) ? n.toFixed(digits) : fallback;
    }

    const AlgoTracePanel = {
        _root: null,
        _visible: false,
        _drag: null,
        _shotSeq: 0,
        _data: null,
        _linkedSelection: null,
        _syncWithDebug: true,
        _syncRaf: 0,
        _pendingSelection: null,
        _replaySeq: 0,
        _replayInFlightDbId: null,

        _ensureDom() {
            if (this._root && document.body.contains(this._root)) return this._root;
            const root = document.createElement('div');
            root.id = PANEL_ID;
            root.style.cssText = [
                'position:fixed', 'z-index:1950', 'display:none',
                'left:738px', 'right:8px', 'top:86px',
                'width:auto', 'height:calc(100vh - 102px)',
                'min-width:480px', 'min-height:340px',
                'max-width:calc(100vw - 16px)', 'max-height:calc(100vh - 102px)',
                'resize:both', 'overflow:hidden',
                'background:rgba(10,14,20,0.97)',
                'border:1px solid rgba(78,203,255,0.28)',
                'border-radius:12px',
                'box-shadow:0 18px 48px rgba(0,0,0,0.55)',
                'color:#e7eef9',
                'font-size:12px',
                'display:none', 'flex-direction:column'
            ].join(';');

            root.innerHTML = `
                <div class="atp-head" style="display:flex; align-items:center; gap:10px; padding:8px 10px; cursor:move; background:rgba(78,203,255,0.08); border-bottom:1px solid rgba(78,203,255,0.18);">
                    <span style="font-weight:700;">算法跟踪</span>
                    <span id="atp-shot" style="opacity:.85;">shot --</span>
                    <span id="atp-summary" style="opacity:.72;">等待测距结果...</span>
                    <span id="atp-link" style="opacity:.64;">未联动</span>
                    <span id="atp-engine" style="opacity:.64;">映射回放</span>
                    <span style="margin-left:auto; display:flex; gap:6px;">
                        <button class="atp-btn" data-act="prev" title="联动上一条历史/实时记录">←</button>
                        <button class="atp-btn" data-act="next" title="联动下一条历史/实时记录">→</button>
                        <button class="atp-btn" data-act="sync" title="切换是否跟随调试测距选中项">联动</button>
                        <button class="atp-btn" data-act="reset-layout" title="恢复左右同屏布局">布局</button>
                        <button class="atp-btn" data-act="mock" title="注入一条示例数据看布局">示例</button>
                        <button class="atp-btn" data-act="clear" title="清空当前显示">清空</button>
                        <button class="atp-btn" data-act="hide" title="隐藏窗口">×</button>
                    </span>
                </div>
                <div class="atp-body">
                    <div id="atp-flow" class="atp-flow"></div>
                    <div class="atp-main-grid">
                        <div class="atp-left-grid">
                            <div class="atp-card">
                                <div class="atp-title">记录值 / 算法输出</div>
                                <div class="atp-compare-wrap">
                                <div id="atp-result"></div>
                                <div id="atp-pending"></div>
                                </div>
                            </div>
                        </div>
                        <div class="atp-card atp-log-card">
                            <div class="atp-title">串口式过程日志 <span id="atp-log-hint">映射回放 · 非 DLL</span></div>
                            <div id="atp-log" class="atp-log-strip"></div>
                        </div>
                    </div>
                </div>
            `;
            document.body.appendChild(root);
            this._root = root;
            this._applyDefaultLayout();
            this._injectStyles();
            this._bind(root);
            this._restorePosition();
            this._render();
            return root;
        },

        _injectStyles() {
            if (document.getElementById('algo-trace-style')) return;
            const style = document.createElement('style');
            style.id = 'algo-trace-style';
            style.textContent = `
                #${PANEL_ID} .atp-head {
                    min-width:0;
                }
                #${PANEL_ID} .atp-head > span {
                    min-width:0;
                    overflow:hidden;
                    text-overflow:ellipsis;
                    white-space:nowrap;
                }
                #${PANEL_ID} .atp-btn {
                    padding: 3px 9px;
                    border-radius: 5px;
                    border: 1px solid rgba(78,203,255,0.34);
                    background: rgba(78,203,255,0.08);
                    color: #e7eef9;
                    cursor: pointer;
                }
                #${PANEL_ID} .atp-btn:hover { background: rgba(78,203,255,0.16); }
                #${PANEL_ID} .atp-body {
                    padding: 8px 10px;
                    display:flex;
                    flex-direction:column;
                    gap:8px;
                    flex:1;
                    min-height:0;
                }
                #${PANEL_ID} .atp-flow {
                    display:grid;
                    grid-template-columns:repeat(4, minmax(0, 1fr));
                    gap:5px;
                }
                #${PANEL_ID} .atp-main-grid {
                    display:grid;
                    grid-template-columns:minmax(360px, 0.95fr) minmax(360px, 1.05fr);
                    gap:8px;
                    align-items:stretch;
                    flex:1;
                    min-height:0;
                }
                #${PANEL_ID} .atp-left-grid {
                    display:grid;
                    grid-template-columns:1fr;
                    gap:8px;
                    min-height:0;
                }
                #${PANEL_ID} .atp-compare-wrap {
                    display:grid;
                    grid-template-columns:1fr;
                    gap:7px;
                }
                #${PANEL_ID} .atp-card {
                    background: rgba(255,255,255,0.03);
                    border: 1px solid rgba(255,255,255,0.08);
                    border-radius: 6px;
                    padding: 6px 7px;
                    min-height: 0;
                    overflow: hidden;
                }
                #${PANEL_ID} .atp-left-grid .atp-card { overflow:auto; }
                #${PANEL_ID} .atp-log-card {
                    display:flex;
                    flex-direction:column;
                    min-height:0;
                }
                #${PANEL_ID} .atp-title {
                    font-weight: 700;
                    color: #76ddff;
                    margin-bottom: 5px;
                    font-size: 12px;
                }
                #${PANEL_ID} #atp-log-hint {
                    float:right;
                    color:#ffd166;
                    opacity:.78;
                    font-weight:500;
                    font-size:11px;
                }
                #${PANEL_ID} .atp-stage {
                    background: rgba(255,255,255,0.03);
                    border: 1px solid rgba(255,255,255,0.08);
                    border-radius: 6px;
                    padding: 5px 6px;
                    min-height: 44px;
                }
                #${PANEL_ID} .atp-stage.active { border-color: rgba(78,203,255,0.42); box-shadow: inset 0 0 0 1px rgba(78,203,255,0.14); }
                #${PANEL_ID} .atp-stage.pending { opacity: 0.62; }
                #${PANEL_ID} .atp-stage.ok { background: rgba(0,255,136,0.05); }
                #${PANEL_ID} .atp-stage.warn { background: rgba(255,184,77,0.08); }
                #${PANEL_ID} .atp-stage.fail { background: rgba(255,96,96,0.10); }
                #${PANEL_ID} .atp-stage-head { display:flex; align-items:center; justify-content:space-between; gap:6px; margin-bottom:2px; }
                #${PANEL_ID} .atp-stage-head strong {
                    min-width:0;
                    overflow:hidden;
                    text-overflow:ellipsis;
                    white-space:nowrap;
                }
                #${PANEL_ID} .atp-stage-summary {
                    line-height:1.2;
                    opacity:.9;
                    white-space:nowrap;
                    overflow:hidden;
                    text-overflow:ellipsis;
                }
                #${PANEL_ID} .atp-stage-desc {
                    margin-top:2px;
                    opacity:.55;
                    line-height:1.2;
                    display:-webkit-box;
                    -webkit-line-clamp:1;
                    -webkit-box-orient:vertical;
                    overflow:hidden;
                }
                #${PANEL_ID} .atp-stage-state {
                    font-size: 10px;
                    padding: 1px 5px;
                    border-radius: 999px;
                    border: 1px solid rgba(255,255,255,0.12);
                    opacity: .88;
                }
                #${PANEL_ID} .atp-kv-grid {
                    display:grid;
                    grid-template-columns: repeat(2, minmax(0, 1fr));
                    gap: 2px 7px;
                }
                #${PANEL_ID} .atp-compare {
                    display:grid;
                    grid-template-columns: minmax(100px, auto) 1fr 1fr;
                    gap: 2px 8px;
                    align-items:center;
                }
                #${PANEL_ID} .atp-compare-head {
                    font-weight:700;
                    color:#76ddff;
                    padding-bottom:4px;
                    border-bottom:1px solid rgba(255,255,255,0.08);
                    margin-bottom:2px;
                }
                #${PANEL_ID} .atp-compare-k,
                #${PANEL_ID} .atp-compare-v {
                    padding:1px 0;
                    border-bottom:1px dashed rgba(255,255,255,0.06);
                }
                #${PANEL_ID} .atp-compare-k { opacity:.66; }
                #${PANEL_ID} .atp-compare-v { font-family:Consolas, monospace; }
                #${PANEL_ID} .atp-compare-head.record,
                #${PANEL_ID} .atp-compare-v.record { color:#4ade80; }
                #${PANEL_ID} .atp-compare-head.trace,
                #${PANEL_ID} .atp-compare-v.trace { color:#60a5fa; }
                #${PANEL_ID} .atp-compare-v.diff { color:#ffd166; font-weight:700; }
                #${PANEL_ID} .atp-kv-grid-3 {
                    grid-template-columns: repeat(2, minmax(0, 1fr));
                }
                #${PANEL_ID} .atp-kv {
                    display:flex;
                    justify-content:space-between;
                    gap:8px;
                    padding:2px 0;
                    border-bottom: 1px dashed rgba(255,255,255,0.08);
                    min-width:0;
                }
                #${PANEL_ID} .atp-kv:last-child { border-bottom:none; }
                #${PANEL_ID} .atp-k {
                    opacity:.66;
                    min-width:0;
                    overflow:hidden;
                    text-overflow:ellipsis;
                    white-space:nowrap;
                }
                #${PANEL_ID} .atp-v {
                    text-align:right;
                    font-family:Consolas, monospace;
                    min-width:0;
                    overflow:hidden;
                    text-overflow:ellipsis;
                    white-space:nowrap;
                }
                #${PANEL_ID} .atp-log-strip {
                    flex:1;
                    min-height:0;
                    overflow:auto;
                    background: rgba(3,8,13,0.82);
                    border: 1px solid rgba(118,221,255,0.12);
                    border-radius: 7px;
                    padding: 7px 8px;
                    font-family: Consolas, "Courier New", monospace;
                    font-size: 11px;
                    line-height: 1.45;
                }
                #${PANEL_ID} .atp-log-line {
                    white-space:pre-wrap;
                    word-break:break-word;
                    color:#d9e8f5;
                    padding:2px 0;
                }
                #${PANEL_ID} .atp-log-line.block {
                    margin:0 0 7px;
                    padding:6px 7px;
                    border:1px solid rgba(255,255,255,0.07);
                    border-radius:5px;
                    background:rgba(255,255,255,0.025);
                }
                #${PANEL_ID} .atp-log-line.ok { color:#96f6bf; }
                #${PANEL_ID} .atp-log-line.warn,
                #${PANEL_ID} .atp-log-line.pending { color:#ffd166; }
                #${PANEL_ID} .atp-log-line.fail,
                #${PANEL_ID} .atp-log-line.error { color:#ff8f8f; }
                #${PANEL_ID} .atp-log-time { color:#8aa0b8; }
                #${PANEL_ID} .atp-log-stage { color:#76ddff; font-weight:700; }
                #${PANEL_ID} .atp-log-source {
                    color:#9aaabc;
                    display:block;
                    margin-bottom:5px;
                    padding-bottom:5px;
                    border-bottom:1px solid rgba(255,255,255,0.06);
                }
                #${PANEL_ID} .atp-log-raw {
                    margin:0;
                    white-space:pre-wrap;
                    word-break:break-word;
                    color:#d9e8f5;
                    font-family:Consolas, "Courier New", monospace;
                    font-size:11px;
                    line-height:1.45;
                }
                #${PANEL_ID} .atp-empty { opacity:.55; }
                @media (max-width: 1280px) {
                    #${PANEL_ID} .atp-main-grid { grid-template-columns:1fr; }
                    #${PANEL_ID} .atp-left-grid { grid-template-columns:1fr; }
                    #${PANEL_ID} .atp-kv-grid-3 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
                }
            `;
            document.head.appendChild(style);
        },

        _bind(root) {
            const head = root.querySelector('.atp-head');
            if (head) {
                head.addEventListener('mousedown', (e) => {
                    if (e.target && e.target.matches('button')) return;
                    const rect = root.getBoundingClientRect();
                    this._drag = { dx: e.clientX - rect.left, dy: e.clientY - rect.top };
                    document.addEventListener('mousemove', this._onDragMove);
                    document.addEventListener('mouseup', this._onDragEnd);
                });
            }
            root.addEventListener('click', (e) => {
                const act = e.target && e.target.getAttribute('data-act');
                if (!act) return;
                if (act === 'hide') this.hide();
                if (act === 'clear') this.clear();
                if (act === 'mock') this.ingestMeasure(this._mockResult());
                if (act === 'prev') this.navigateLinked(-1);
                if (act === 'next') this.navigateLinked(1);
                if (act === 'sync') this.toggleDebugSync();
                if (act === 'reset-layout') this._resetLayout();
            });
            window.addEventListener('debug-measure-selection-changed', (evt) => {
                if (!this._syncWithDebug) return;
                this.syncFromDebugSelection(evt && evt.detail);
            });
        },

        _onDragMove: (e) => {
            const self = window.AlgoTracePanel;
            if (!self || !self._drag || !self._root) return;
            self._root.style.left = `${e.clientX - self._drag.dx}px`;
            self._root.style.top = `${e.clientY - self._drag.dy}px`;
            self._root.style.right = 'auto';
        },

        _onDragEnd: () => {
            const self = window.AlgoTracePanel;
            if (!self) return;
            document.removeEventListener('mousemove', self._onDragMove);
            document.removeEventListener('mouseup', self._onDragEnd);
            self._drag = null;
            self._savePosition();
        },

        _savePosition() {
            if (!this._root) return;
            try {
                localStorage.setItem(POS_KEY, JSON.stringify({
                    left: this._root.style.left || '',
                    top: this._root.style.top || '',
                    right: this._root.style.right || ''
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
            let leftWidth;
            if (window.DebugMeasurePanel && window.DebugMeasurePanel._root) {
                const rect = window.DebugMeasurePanel._root.getBoundingClientRect();
                leftWidth = Math.round(rect.left + rect.width);
            } else if (vw >= 1500) {
                leftWidth = Math.min(760, Math.max(680, Math.floor(vw * 0.40)));
            } else {
                leftWidth = Math.max(460, Math.floor((vw - margin * 2 - gap) * 0.50));
            }
            const left = Math.min(vw - 500, Math.max(margin + 460, leftWidth + gap));
            this._root.style.left = left + 'px';
            this._root.style.right = margin + 'px';
            this._root.style.top = top + 'px';
            this._root.style.width = 'auto';
            this._root.style.height = Math.max(420, vh - top - 16) + 'px';
        },

        _resetLayout() {
            try { localStorage.removeItem(POS_KEY); } catch (e) {}
            this._applyDefaultLayout();
        },

        _restorePosition() {
            if (!this._root) return;
            try {
                const pos = JSON.parse(localStorage.getItem(POS_KEY) || 'null');
                if (!pos) return;
                const leftNum = parseInt(pos.left || '0', 10);
                const topNum = parseInt(pos.top || '0', 10);
                if (!Number.isFinite(leftNum) || !Number.isFinite(topNum)) return;
                if (leftNum < 0 || topNum < 0 || leftNum > window.innerWidth - 120 || topNum > window.innerHeight - 80) {
                    localStorage.removeItem(POS_KEY);
                    this._applyDefaultLayout();
                    return;
                }
                if (pos.left) this._root.style.left = pos.left;
                if (pos.top) this._root.style.top = pos.top;
                if (pos.right !== undefined) this._root.style.right = pos.right;
            } catch (e) {}
        },

        show() {
            const root = this._ensureDom();
            root.style.display = 'flex';
            this._visible = true;
            if (window.DebugWorkspaceLayout) window.DebugWorkspaceLayout.apply();
            try { localStorage.setItem(VISIBLE_KEY, '1'); } catch (e) {}
        },

        hide() {
            if (!this._root) return;
            this._root.style.display = 'none';
            this._visible = false;
            try { localStorage.setItem(VISIBLE_KEY, '0'); } catch (e) {}
        },

        toggle() {
            if (this._visible) this.hide();
            else this.show();
        },

        clear() {
            this._data = null;
            this._linkedSelection = null;
            this._render();
        },

        ingestMeasure(result) {
            if (!result || typeof result !== 'object') return;
            const dbId = this._extractPointDbId(result);
            if (dbId != null) {
                this._replayDbTrace({
                    historyMode: false,
                    activeIndex: 0,
                    total: 1,
                    point: result,
                    traceOnly: true,
                }, { preserveShot: false });
                return;
            }
            this._setDataFromPoint(result, { preserveShot: false });
        },

        ingestTrace(trace, rawResult) {
            const payload = (trace && typeof trace === 'object' && trace.trace) ? trace.trace : trace;
            if (!payload || typeof payload !== 'object') return;
            this._data = this._normalizeTrace(payload, rawResult);
            this._bindSelectionForTrace(this._data, rawResult);
            if (!this._visible) this.show();
            this._render();
        },

        syncFromDebugSelection(state) {
            if (!state || !state.point) return;
            const accum = state.accumSelection && Array.isArray(state.accumSelection.measureIds)
                ? {
                    enabled: !!state.accumSelection.enabled,
                    mode: state.accumSelection.mode || '',
                    count: Number(state.accumSelection.count || state.accumSelection.measureIds.length || 0),
                    measureIds: state.accumSelection.measureIds.map(Number).filter((v) => Number.isFinite(v) && v > 0),
                    filterMode: state.accumSelection.filterMode || 'raw',
                }
                : null;
            this._pendingSelection = {
                historyMode: !!state.historyMode,
                activeIndex: Number(state.activeIndex),
                total: Number(state.total || 0),
                point: state.point,
                accumSelection: accum && accum.enabled && accum.measureIds.length ? accum : null,
            };
            if (this._syncRaf) return;
            this._syncRaf = window.requestAnimationFrame(() => {
                this._syncRaf = 0;
                const next = this._pendingSelection;
                this._pendingSelection = null;
                if (!next || !next.point) return;
                this._linkedSelection = next;
                if (next.accumSelection && next.accumSelection.measureIds && next.accumSelection.measureIds.length) {
                    this._replayAccumTrace(next, { preserveShot: true });
                } else if (this._extractPointDbId(next.point) != null) {
                    this._replayDbTrace(next, { preserveShot: true });
                } else {
                    this._setDataFromPoint(next.point, { preserveShot: true });
                }
                this._renderLinkState();
            });
        },

        navigateLinked(delta) {
            if (!window.DebugMeasurePanel || typeof window.DebugMeasurePanel.shiftSelection !== 'function') return;
            window.DebugMeasurePanel.shiftSelection(Number(delta || 0));
        },

        toggleDebugSync() {
            this._syncWithDebug = !this._syncWithDebug;
            this._renderLinkState();
        },

        _setDataFromPoint(point, options = {}) {
            if (!point || typeof point !== 'object') return;
            if (!options.preserveShot) this._shotSeq += 1;
            this._data = this._buildTrace(point, options);
            if (!this._visible) this.show();
            this._render();
        },

        _extractPointDbId(point) {
            if (!point || typeof point !== 'object') return null;
            const candidates = [point.db_id, point.id, point.measure_id];
            for (const value of candidates) {
                const n = Number(value);
                if (Number.isFinite(n) && n > 0) return n;
            }
            return null;
        },

        _extractPointSourceTable(point) {
            if (!point || typeof point !== 'object') return '';
            const raw = String(point._db_table || point.db_table || point.source_table || point.__i2_source_table || '').trim();
            const table = raw.toLowerCase();
            if (table === 'range_snapshots' || table === 'range_snapshot' || table === 'snapshot') return 'range_snapshots';
            if (table === 'debug_measures' || table === 'debug_measure') return 'debug_measures';
            if (table === 'fast_range_records') return 'fast_range_records';
            const recordType = String(point.record_type || '').toLowerCase();
            const sourceTab = String(point.source_tab || '').toLowerCase();
            if (recordType === 'slipway_aaee' || recordType === 'slipway' || sourceTab === 'slipway') return 'range_snapshots';
            if (point.wave_b64 || Number(point.wave_count) > 0) return 'range_snapshots';
            return 'debug_measures';
        },

        async _replayDbTrace(selection, options = {}) {
            const point = selection && selection.point;
            const dbId = this._extractPointDbId(point);
            const sourceTable = this._extractPointSourceTable(point);
            const replayKey = `${sourceTable || 'auto'}:${dbId}`;
            if (dbId == null) {
                this._setDataFromPoint(point, options);
                return;
            }
            this._linkedSelection = selection;
            if (this._data && this._data.dbId === dbId && this._data.replayKey === replayKey && this._data.isDllTrace === true) {
                if (!this._visible) this.show();
                this._renderLinkState();
                return;
            }
            if (this._replayInFlightDbId === replayKey) return;

            const seq = ++this._replaySeq;
            this._replayInFlightDbId = replayKey;
            this._data = this._buildReplayPendingTrace(point, dbId, options, sourceTable);
            this._data.replayKey = replayKey;
            if (!this._visible) this.show();
            this._render();

            try {
                if (!window.API || typeof API.call !== 'function') throw new Error('API.call unavailable');
                const resp = await API.call('debug_db_replay', dbId, true, true, sourceTable);
                if (seq !== this._replaySeq) return;
                if (resp && resp.success && resp.trace) {
                    this.ingestTrace(resp.trace, point);
                    return;
                }
                const reason = (resp && (resp.error || resp.reason)) || 'debug_db_replay failed';
                this._setDataFromPoint(Object.assign({}, point, { replay_error: reason }), options);
            } catch (e) {
                if (seq !== this._replaySeq) return;
                this._setDataFromPoint(Object.assign({}, point, { replay_error: e && e.message ? e.message : String(e) }), options);
            } finally {
                if (seq === this._replaySeq) this._replayInFlightDbId = null;
            }
        },

        async _replayAccumTrace(selection, options = {}) {
            const accum = selection && selection.accumSelection;
            const ids = accum && Array.isArray(accum.measureIds)
                ? accum.measureIds.map(Number).filter((v) => Number.isFinite(v) && v > 0)
                : [];
            if (!ids.length) {
                this._replayDbTrace(selection, options);
                return;
            }
            const sourceTable = this._extractPointSourceTable(selection && selection.point);
            const key = `${sourceTable || 'auto'}:${ids.join(',')}`;
            this._linkedSelection = selection;
            if (this._data && this._data.meta && this._data.meta.accum_key === key && this._data.isDllTrace === true) {
                if (!this._visible) this.show();
                this._renderLinkState();
                return;
            }
            if (this._replayInFlightDbId === `accum:${key}`) return;

            const seq = ++this._replaySeq;
            this._replayInFlightDbId = `accum:${key}`;
            this._data = this._buildAccumReplayPendingTrace(selection, ids, options, sourceTable);
            if (!this._visible) this.show();
            this._render();

            try {
                if (!window.API || typeof API.call !== 'function') throw new Error('API.call unavailable');
                const resp = await API.call(
                    'debug_db_replay_accum',
                    ids,
                    true,
                    accum.filterMode || 'raw',
                    1.0,
                    sourceTable
                );
                if (seq !== this._replaySeq) return;
                if (resp && resp.success && resp.trace) {
                    const raw = Object.assign({}, selection.point || {}, resp.result || {}, {
                        accumSelection: accum,
                        accumulated_count: ids.length,
                        accumulated_measure_ids: ids,
                    });
                    this.ingestTrace(resp.trace, raw);
                    return;
                }
                const reason = (resp && (resp.error || resp.reason)) || 'debug_db_replay_accum failed';
                this._setDataFromPoint(Object.assign({}, selection.point, { replay_error: reason }), options);
            } catch (e) {
                if (seq !== this._replaySeq) return;
                this._setDataFromPoint(Object.assign({}, selection.point, { replay_error: e && e.message ? e.message : String(e) }), options);
            } finally {
                if (seq === this._replaySeq) this._replayInFlightDbId = null;
            }
        },

        _buildReplayPendingTrace(point, dbId, options = {}, sourceTable = '') {
            const base = this._buildTrace(point || {}, options);
            base.shotId = `db-${dbId}`;
            base.summary = `db-${dbId} ${sourceTable || 'auto'} 后端 i2 DLL 重算中...`;
            base.engine = 'replay_pending';
            base.sourceKind = 'debug_db_replay_pending';
            base.isDllTrace = false;
            base.dbId = dbId;
            base.logs = [
                { t_ms: 0, stage: 'REPLAY', level: 'pending', text: `debug_db_replay(db_id=${dbId}, include_wave=true, source_table=${sourceTable || 'auto'})` },
                { t_ms: 1, stage: 'DLL', level: 'pending', text: '等待后端加载 i2_wave_replay.dll 并返回 trace' },
            ];
            base.pending = Object.assign({}, base.pending || {}, {
                replay_status: '后端 i2 DLL 重算中',
                dll_entry: 'pending',
            });
            return base;
        },

        _buildAccumReplayPendingTrace(selection, ids, options = {}, sourceTable = '') {
            const point = (selection && selection.point) || {};
            const base = this._buildTrace(point || {}, options);
            const lastId = ids && ids.length ? ids[ids.length - 1] : '--';
            base.shotId = `accum-${ids.length}x-db-${lastId}`;
            base.summary = `累加 ${ids.length} 条 / ${sourceTable || 'auto'}，后端 i2 DLL 重算中...`;
            base.engine = 'replay_pending';
            base.sourceKind = 'debug_db_replay_accum_pending';
            base.isDllTrace = false;
            base.dbId = Number(lastId) || null;
            base.meta = Object.assign({}, base.meta || {}, {
                accumulated_count: ids.length,
                accumulated_measure_ids: ids,
                accum_key: `${sourceTable || 'auto'}:${ids.join(',')}`,
                source_table: sourceTable || 'auto',
            });
            base.logs = [
                { t_ms: 0, stage: 'ACCUM', level: 'pending', text: `debug_db_replay_accum(count=${ids.length}, source_table=${sourceTable || 'auto'}, ids=${ids.join(',')})` },
                { t_ms: 1, stage: 'DLL', level: 'pending', text: '等待后端把累加波形送入 i2_wave_replay.dll' },
            ];
            base.pending = Object.assign({}, base.pending || {}, {
                replay_status: `累加 ${ids.length} 条重算中`,
                dll_entry: 'pending',
            });
            return base;
        },

        _bindSelectionForTrace(data, rawResult) {
            if (!data) return;
            const accumCount = Number((data.meta && data.meta.accumulated_count) || (data.result && data.result.accumulated_count) || (rawResult && rawResult.accumulated_count));
            if (Number.isFinite(accumCount) && accumCount > 0 && rawResult && rawResult.accumSelection) {
                this._linkedSelection = {
                    historyMode: true,
                    activeIndex: 0,
                    total: 0,
                    point: rawResult,
                    accumSelection: rawResult.accumSelection,
                    traceOnly: true,
                };
                return;
            }
            const dbId = this._extractDbId(data, rawResult);
            if (dbId == null) {
                this._linkedSelection = rawResult ? {
                    historyMode: false,
                    activeIndex: 0,
                    total: 1,
                    point: rawResult,
                    traceOnly: true,
                } : null;
                return;
            }
            if (window.DebugMeasurePanel && typeof window.DebugMeasurePanel.findPointByDbId === 'function') {
                const found = window.DebugMeasurePanel.findPointByDbId(dbId);
                if (found && found.point) {
                    this._linkedSelection = found;
                    return;
                }
            }
            const point = rawResult || data.rawResult || data.result || {};
            if (point && typeof point === 'object') {
                if (point.db_id == null) point.db_id = dbId;
                this._linkedSelection = {
                    historyMode: false,
                    activeIndex: 0,
                    total: 1,
                    point,
                    traceOnly: true,
                };
            }
        },

        _extractDbId(data, rawResult) {
            const candidates = [
                rawResult && rawResult.db_id,
                data && data.dbId,
                data && data.result && data.result.db_id,
                data && data.rawResult && data.rawResult.db_id,
                data && data.meta && data.meta.db_id,
                data && data.pending && data.pending.db_id,
            ];
            if (data && Array.isArray(data.stagesList)) {
                data.stagesList.forEach((stage) => {
                    if (stage && stage.kv) candidates.push(stage.kv.db_id);
                });
            }
            for (const value of candidates) {
                const n = Number(value);
                if (Number.isFinite(n) && n > 0) return n;
            }
            return null;
        },

        _renderLinkState() {
            if (!this._root) return;
            const linkEl = this._root.querySelector('#atp-link');
            const syncBtn = this._root.querySelector('[data-act="sync"]');
            if (syncBtn) {
                syncBtn.style.background = this._syncWithDebug ? 'rgba(0,255,136,0.18)' : '';
                syncBtn.style.borderColor = this._syncWithDebug ? 'rgba(0,255,136,0.52)' : '';
                syncBtn.textContent = this._syncWithDebug ? '联动 ON' : '联动 OFF';
            }
            if (!linkEl) return;
            if (!this._linkedSelection || !this._linkedSelection.point) {
                linkEl.textContent = this._syncWithDebug ? '等待调试面板选中项' : '联动已暂停';
                return;
            }
            const p = this._linkedSelection.point || {};
            const idx = Number(this._linkedSelection.activeIndex || 0) + 1;
            const total = Number(this._linkedSelection.total || 0);
            const mode = this._linkedSelection.historyMode ? '历史' : '实时';
            const dbId = p.db_id != null ? `db#${p.db_id}` : 'db--';
            const accum = this._linkedSelection.accumSelection;
            if (accum && Array.isArray(accum.measureIds) && accum.measureIds.length) {
                const lastId = accum.measureIds[accum.measureIds.length - 1];
                linkEl.textContent = `${mode} ${idx}/${total} 累加${accum.measureIds.length}周期 → db#${lastId}`;
                return;
            }
            const suffix = this._linkedSelection.traceOnly ? ' trace-only' : '';
            linkEl.textContent = `${mode} ${idx}/${total} ${dbId}${suffix}`;
        },

        _normalizeTrace(trace, rawResult) {
            const stageList = Array.isArray(trace.stages) ? trace.stages.map((stage) => ({
                key: stage.key || '',
                title: stage.title || stage.key || '--',
                desc: stage.desc || '',
                state: stage.state || 'pending',
                summary: stage.summary || '--',
                kv: stage.kv || {},
            })) : [];
            const stageMap = {};
            stageList.forEach((stage) => {
                if (stage.key) stageMap[stage.key] = stage;
            });
            const rawEngine = String(trace.engine || trace.source_kind || trace.source || trace.mode || '').toLowerCase();
            const isDll = trace.is_dll === true || trace.isDllTrace === true || trace.isDll === true || rawEngine === 'dll' || rawEngine === 'c_dll' || rawEngine === 'dll_adapter' || rawEngine === 'c_dll_adapter' || rawEngine === 'i2_wave_replay_dll';
            const traceResult = Object.assign({}, rawResult || {}, trace.result || {});
            const dbId = this._firstFinite(traceResult.db_id, trace.meta && trace.meta.db_id, stageMap.packet && stageMap.packet.kv && stageMap.packet.kv.db_id);
            return {
                shotId: trace.shot_id || trace.shotId || `shot-${String(++this._shotSeq).padStart(4, '0')}`,
                traceId: trace.trace_id || trace.traceId || '',
                summary: trace.summary || '--',
                engine: trace.engine || trace.source_kind || trace.source || trace.mode || 'mapped',
                sourceKind: trace.source_kind || '',
                replayKey: trace.replay_key || trace.replayKey || `${trace.meta && trace.meta.source_table ? trace.meta.source_table : (traceResult.source_table || '')}:${dbId || ''}`,
                isDllTrace: isDll,
                algoName: trace.algo_name || trace.algoName || '',
                dllPath: trace.dll_path || trace.dllPath || '',
                dllEntry: trace.dll_entry || trace.dllEntry || '',
                dllVersion: trace.dll_version || trace.dllVersion || '',
                rawTraceText: trace.raw_trace_text || trace.rawTraceText || '',
                dbId,
                stages: stageMap,
                stagesList: stageList,
                logs: Array.isArray(trace.logs) ? trace.logs : [],
                result: traceResult,
                rawResult: rawResult || null,
                pending: trace.pending || {},
                meta: trace.meta || {},
            };
        },

        _firstFinite(...values) {
            for (const value of values) {
                const n = Number(value);
                if (Number.isFinite(n) && n > 0) return n;
            }
            return null;
        },

        _buildTrace(r, options = {}) {
            const ts = new Date();
            const anomaly = String(r.anomaly_code || (r.success ? 'ok' : 'fail'));
            const stageState = r.success ? 'ok' : 'fail';
            const shotId = r.db_id != null ? `db-${r.db_id}` : `shot-${String(this._shotSeq).padStart(4, '0')}`;
            const stagesList = [
                { key: 'acquire', title: STAGES[0].title, desc: STAGES[0].desc, state: 'ok', summary: `${fmt(r.measure_type || 'unknown')} / ${num(r.time_ms, 0)} ms`, kv: {
                    shot_id: shotId,
                    measure_type: r.measure_type || '--',
                    protocol_family: (r.wave_b64 || r.wave_count) ? 'wave / telemetry' : 'compact / result-only',
                    wave_count: r.wave_count ?? '--',
                    time_ms: `${num(r.time_ms, 0)} ms`,
                    raw_hex: r.raw_hex ? `${String(r.raw_hex).slice(0, 36)}...` : '--',
                } },
                { key: 'preprocess', title: STAGES[1].title, desc: STAGES[1].desc, state: 'warn', summary: `baseline=${fmt(r.baseline)}`, kv: {
                    baseline: fmt(r.baseline),
                    noise_max: fmt(r.noise_max ?? r.baseline),
                    noise_med: 'pending',
                    noise_mad: 'pending',
                } },
                { key: 'detect', title: STAGES[2].title, desc: STAGES[2].desc, state: stageState, summary: `front=${fmt(r.front_x10)} peak=${fmt(r.peak_val ?? r.amplitude)}`, kv: {
                    stage: fmt(r.stage),
                    front_x10: fmt(r.front_x10),
                    peak_pos: fmt(r.peak_pos ?? r.peak_index),
                    peak_val: fmt(r.peak_val ?? r.amplitude),
                } },
                { key: 'refine', title: STAGES[3].title, desc: STAGES[3].desc, state: 'warn', summary: `width=${fmt(r.pulse_width)}`, kv: {
                    pulse_width: fmt(r.pulse_width),
                    refine_method: 'front_window',
                } },
                { key: 'judge', title: STAGES[4].title, desc: STAGES[4].desc, state: 'pending', summary: 'score / snr / flags 预留', kv: {
                    quality: r.quality != null ? num(r.quality, 3) : num((Number(r.quality_x1000) || 0) / 1000, 3),
                    snr_q8: 'pending',
                    score: 'pending',
                    flags: 'pending',
                } },
                { key: 'distance', title: STAGES[5].title, desc: STAGES[5].desc, state: stageState, summary: `${num(r.distance ?? r.distance_mm ?? r.cal_dist_mm, 1)} mm`, kv: {
                    final_distance_mm: num(r.distance ?? r.distance_mm ?? r.cal_dist_mm, 1),
                    uncal_dist_mm: num(r.uncal_dist_mm, 1),
                } },
                { key: 'status', title: STAGES[6].title, desc: STAGES[6].desc, state: stageState, summary: anomaly, kv: {
                    anomaly_code: anomaly,
                    valid: r.success ? 'true' : 'false',
                    reason: r.error || (r.success ? '测距成功' : '待补充'),
                } },
                { key: 'packet', title: STAGES[7].title, desc: STAGES[7].desc, state: r.db_id ? 'ok' : 'warn', summary: r.db_id ? `db#${r.db_id}` : '未见 db_id', kv: {
                    db_id: fmt(r.db_id),
                    session_id: fmt(r.session_id),
                    project_name: fmt(r.project_name),
                    ws_pushed: 'weiying_i2_measure',
                    exportable: r.db_id ? 'yes' : 'pending',
                    ts: ts.toLocaleTimeString(),
                } },
            ];
            const stageMap = {};
            stagesList.forEach((stage) => { stageMap[stage.key] = stage; });

            const logs = [
                { t_ms: 0, stage: 'FRAME', level: 'info', text: `input measure_type=${fmt(r.measure_type || 'unknown')} wave_count=${fmt(r.wave_count)} stage=${fmt(r.stage)} acc=${fmt(r.acc_num ?? r.actual_seg_count)}` },
                { t_ms: 6, stage: 'PREP', level: 'warn', text: `mapped output baseline=${fmt(r.noise_max ?? r.baseline)} noise_med=pending noise_mad=pending` },
                { t_ms: 12, stage: 'CAND', level: r.success ? 'ok' : 'fail', text: `mapped output peak_idx=${fmt(r.peak_index ?? r.peak_pos)} front_x10=${fmt(r.front_x10)} amp=${fmt(r.peak_val ?? r.amplitude)}` },
                { t_ms: 18, stage: 'REFINE', level: 'info', text: `mapped output pulse_width=${fmt(r.pulse_width)} method=front_window` },
                { t_ms: 24, stage: 'SCORE', level: 'pending', text: 'pending output score/snr/flags/reject_reason must come from C module or DLL trace_sink' },
                { t_ms: 30, stage: 'DIST', level: r.success ? 'ok' : 'fail', text: `mapped output distance=${num(r.distance ?? r.distance_mm ?? r.cal_dist_mm, 1)}mm uncal=${num(r.uncal_dist_mm, 1)}mm` },
                { t_ms: 36, stage: 'DECIDE', level: r.success ? 'ok' : 'fail', text: `mapped output anomaly=${anomaly} success=${r.success ? 'true' : 'false'}` },
                { t_ms: 42, stage: 'PACK', level: r.db_id ? 'ok' : 'warn', text: `db_id=${fmt(r.db_id)} session=${fmt(r.session_id)} ws=weiying_i2_measure` },
            ].slice(-MAX_LOGS);

            return {
                shotId,
                summary: `${stagesList[5].kv.final_distance_mm} mm / ${anomaly} / ${fmt(r.measure_type || 'unknown')}`,
                stages: stageMap,
                stagesList,
                logs,
                engine: 'mapped',
                sourceKind: 'measure_mapping',
                isDllTrace: false,
                dbId: r.db_id != null ? Number(r.db_id) : null,
                rawResult: r,
                result: {
                    distance_mm: stagesList[5].kv.final_distance_mm,
                    uncal_dist_mm: num(r.uncal_dist_mm, 1),
                    stage: fmt(r.stage),
                    quality: stagesList[4].kv.quality,
                    amplitude: fmt(r.amplitude),
                    peak_index: fmt(r.peak_index),
                    baseline: fmt(r.baseline),
                    front_x10: fmt(r.front_x10),
                    pulse_width: fmt(r.pulse_width),
                    anomaly_code: anomaly,
                    db_id: fmt(r.db_id),
                    wave_count: fmt(r.wave_count),
                    time_ms: fmt(r.time_ms),
                },
                pending: {
                    dll_score: 'pending',
                    firmware_score: 'pending',
                    score_delta: 'pending',
                    final_flags: 'pending',
                    replay_status: 'pending',
                    export_batch: 'pending',
                }
            };
        },

        _render() {
            const root = this._ensureDom();
            const data = this._data;
            const shotEl = root.querySelector('#atp-shot');
            const summaryEl = root.querySelector('#atp-summary');
            const flowEl = root.querySelector('#atp-flow');
            const resultEl = root.querySelector('#atp-result');
            const pendingEl = root.querySelector('#atp-pending');
            const logEl = root.querySelector('#atp-log');
            const engineEl = root.querySelector('#atp-engine');

            if (!data) {
                this._renderLinkState();
                if (shotEl) shotEl.textContent = 'shot --';
                if (summaryEl) summaryEl.textContent = '等待测距结果...';
                if (engineEl) engineEl.textContent = '映射回放';
                if (flowEl) flowEl.innerHTML = STAGES.map(s => `
                    <div class="atp-stage pending">
                        <div class="atp-stage-head">
                            <strong>${s.title}</strong>
                            <span class="atp-stage-state">pending</span>
                        </div>
                        <div class="atp-stage-desc">${s.desc}</div>
                    </div>
                `).join('');
                if (resultEl) resultEl.innerHTML = `<div class="atp-empty">等待记录...</div>`;
                if (pendingEl) pendingEl.innerHTML = `<div class="atp-empty">选择历史/实时记录后，这里按对应字段对齐显示。</div>`;
                if (logEl) logEl.innerHTML = `<div class="atp-log-source">当前无 trace。接入 DLL 后这里应显示 C 算法逐阶段吐出的串口式日志。</div>`;
                return;
            }

            if (shotEl) shotEl.textContent = data.shotId;
            if (summaryEl) summaryEl.textContent = data.summary;
            const isDllTrace = data.isDllTrace === true;
            const engineLabel = this._engineLabel(data);
            if (engineEl) engineEl.textContent = engineLabel;
            const logHintEl = root.querySelector('#atp-log-hint');
            if (logHintEl) logHintEl.textContent = engineLabel;
            this._renderLinkState();
            const point = (this._linkedSelection && this._linkedSelection.point) ? this._linkedSelection.point : null;
            if (flowEl) {
                const renderStages = (Array.isArray(data.stagesList) && data.stagesList.length) ? data.stagesList : STAGES.map((s) => ({
                    key: s.key, title: s.title, desc: s.desc, state: 'pending', summary: '--', kv: {}
                }));
                flowEl.innerHTML = renderStages.map((st) => {
                    return `
                        <div class="atp-stage ${st.state || 'pending'} ${(st.state !== 'pending') ? 'active' : 'pending'}">
                            <div class="atp-stage-head">
                                <strong>${st.title || st.key}</strong>
                                <span class="atp-stage-state">${st.state || 'pending'}</span>
                            </div>
                            <div class="atp-stage-summary">${fmt(st.summary)}</div>
                            <div class="atp-stage-desc">${st.desc || ''}</div>
                        </div>
                    `;
                }).join('');
            }

            if (resultEl) {
                const compareRows = [
                    ['db_id', 'db_id', 'db_id'],
                    ['distance_mm', 'distance_mm', '校准距离 distance_mm'],
                    ['thr_mm', 'wave_est_dist_mm', '波形估距 wave_est_dist_mm'],
                    ['uncal_dist_mm', 'uncal_dist_mm', '未校距离 uncal_dist_mm'],
                    ['pulse_width', 'pulse_width', '脉宽 pulse_width'],
                    ['stage', 'stage', '阶段 stage'],
                    ['amplitude', 'amplitude', '幅值 amplitude'],
                    ['peak_index', 'peak_index', '峰位 peak_index'],
                    ['front_x10', 'front_x10', '前沿 front_x10'],
                    ['baseline', 'baseline', '底噪 baseline'],
                    ['quality_x1000', 'quality', '质量 quality'],
                    ['wave_count', 'wave_count', '波形点数 wave_count'],
                    ['time_ms', 'time_ms', '耗时 time_ms'],
                    ['anomaly_code', 'anomaly_code', '状态 anomaly_code'],
                ];
                const accumCount = Number((data.result && data.result.accumulated_count) || (data.meta && data.meta.accumulated_count));
                if (Number.isFinite(accumCount) && accumCount > 0) {
                    compareRows.splice(1, 0, ['__blank_accum_record', 'accumulated_count', '我们算法累加周期']);
                }
                resultEl.innerHTML = this._renderCompareGrid(point, data.result, compareRows, '记录值', data.isDllTrace ? 'C DLL重算值' : '映射值');
            }
            if (pendingEl) {
                pendingEl.innerHTML = this._renderCompareGrid(point, data.pending, [
                    ['stop_reason', 'dll_score', '评分 dll_score'],
                    ['actual_seg_count', 'firmware_score', '记录质量 firmware_score'],
                    ['drift', 'score_delta', '评分差 score_delta'],
                    ['peak_pos', 'final_flags', '最终标志 final_flags'],
                    ['peak_val', 'replay_status', '回放状态 replay_status'],
                    ['noise_max', 'export_batch', '算法版本 export_batch'],
                ], '固件/记录', data.isDllTrace ? '算法过程输出' : '算法重算预留');
            }
            if (logEl) {
                const source = isDllTrace
                    ? `source=${data.algoName || data.engine || 'C DLL'} / entry=${data.dllEntry || '--'}`
                    : 'source=measure result mapping / not C DLL';
                if (data.rawTraceText) {
                    logEl.innerHTML = `<div class="atp-log-source">${source}</div><pre class="atp-log-raw">${this._escapeHtml(data.rawTraceText)}</pre>`;
                } else {
                    const rows = Array.isArray(data.logs) ? data.logs : [];
                    logEl.innerHTML = `<div class="atp-log-source">${source}</div>` + rows.map((row, idx) => {
                        const ms = row.t_ms ?? row.ms ?? row.time_ms ?? (idx * 6);
                        const blockCls = row.format === 'block' ? ' block' : '';
                        return `<div class="atp-log-line ${row.level || 'info'}${blockCls}"><span class="atp-log-time">[${this._fmtLogTime(ms)}]</span> <span class="atp-log-stage">${fmt(row.stage)}</span>\n${fmt(row.text)}</div>`;
                    }).join('') + (rows.length ? '' : `<div class="atp-empty">等待 C DLL 中文日志...</div>`);
                }
                logEl.scrollTop = 0;
            }
        },

        _engineLabel(data) {
            const engine = String((data && data.engine) || '').toLowerCase();
            const sourceKind = String((data && data.sourceKind) || '').toLowerCase();
            if (engine === 'i2_wave_replay_dll' || sourceKind === 'i2_wave_replay_dll') return 'i2波形回放DLL';
            if (engine === 'dll_adapter' || sourceKind === 'c_dll_adapter') return 'C DLL适配重算';
            if (data && data.isDllTrace) return 'C DLL实跑';
            return '映射回放 · 非DLL';
        },

        _escapeHtml(value) {
            return String(value ?? '')
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;');
        },

        _renderCompareGrid(leftObj, rightObj, fieldPairs, leftTitle, rightTitle) {
            const html = [
                `<div class="atp-compare-head">字段</div>`,
                `<div class="atp-compare-head record">${leftTitle}</div>`,
                `<div class="atp-compare-head trace">${rightTitle}</div>`,
            ];
            (fieldPairs || []).forEach((pair) => {
                const leftKey = pair[0];
                const rightKey = pair[1];
                const label = pair[2] || leftKey;
                const leftText = this._fmtCompareValue(leftKey, leftObj ? leftObj[leftKey] : null);
                const rightText = this._fmtCompareValue(rightKey, rightObj ? rightObj[rightKey] : null);
                const diffCls = (leftText !== '--' && rightText !== '--' && leftText !== rightText) ? ' diff' : '';
                html.push(`<div class="atp-compare-k">${label}</div>`);
                html.push(`<div class="atp-compare-v record">${leftText}</div>`);
                html.push(`<div class="atp-compare-v trace${diffCls}">${rightText}</div>`);
            });
            return `<div class="atp-compare">${html.join('')}</div>`;
        },

        _fmtCompareValue(key, value) {
            if (value === null || value === undefined || value === '') return '--';
            if (key === 'quality_x1000') {
                const n = Number(value);
                return Number.isFinite(n) ? (n / 1000).toFixed(3) : String(value);
            }
            return String(value);
        },

        _fmtLogTime(value) {
            const n = Number(value);
            const ms = Number.isFinite(n) ? Math.max(0, Math.round(n)) : 0;
            const sec = Math.floor(ms / 1000);
            const rest = String(ms % 1000).padStart(3, '0');
            return `${String(sec).padStart(2, '0')}.${rest}`;
        },

        _mockResult() {
            return {
                success: true,
                measure_type: 'weiying_i2_compact',
                time_ms: 686,
                wave_count: 1000,
                cal_dist_raw: 0,
                uncal_dist_raw: 0,
                pulse_width: 3,
                stage: 1,
                front_x10: 30,
                amplitude: 1900,
                peak_index: 796,
                peak_val: 1900,
                baseline: 424,
                noise_max: 424,
                quality: 0.796,
                distance: 0.0,
                uncal_dist_mm: 0.0,
                anomaly_code: 'weak',
                db_id: 571,
                session_id: 22,
                project_name: 'auto',
                raw_hex: 'AA BB 22 ... BB AA'
            };
        },
    };

    window.AlgoTracePanel = AlgoTracePanel;
    document.addEventListener('DOMContentLoaded', () => {
        try {
            AlgoTracePanel._ensureDom();
            if (localStorage.getItem(VISIBLE_KEY) === '1') AlgoTracePanel.show();
            if (window.DebugMeasurePanel && typeof window.DebugMeasurePanel.getSelectionState === 'function') {
                AlgoTracePanel.syncFromDebugSelection(window.DebugMeasurePanel.getSelectionState());
            }
        } catch (e) {
            console.warn('[AlgoTracePanel] init failed:', e);
        }
    });
})();
