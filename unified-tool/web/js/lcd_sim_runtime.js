/* lcd_sim_runtime.js — 上位机仿真运行时
 * 职责：按键 → 动作 → 参数/事件 → 字段绑定 → slot → 48B 帧
 * 与工程同源：读 components.json / presets.json / project.json
 */
(function (global) {
    'use strict';

    /* 与固件 ui_page.h 一一对应，改一处必须两边一起改 */
    const M_TO_YD   = 1.0936133;   /* 米 → 码 */
    const YD_TOL    = 5;           /* 推荐杆目标容差 ±5 码 */
    const CLUB_NONE = 0, CLUB_MAIN = 2, CLUB_ALT = 3, CLUB_BOTH = 4;

    const LCDSimRuntime = {
        comps: {},      // name -> component
        pages: [],
        events: [],
        params: [],
        elems: {},      // 元素名 -> {seg:[...]}
        elemSeg: {},    // 元素名 -> 段号数组

        state: {
            page: null,
            params: {},     // id -> 0/1
            slots: {},      // comp -> {state, text, val, unit}
            log: []
        },

        /* 读工程配置：优先走后端 API（和界面编辑同一份），失败才用静态副本 */
        async _loadJson(deviceId, type, fallbackFile) {
            try {
                const r = await fetch('/api/call', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ method: 'dm_config_load', params: [deviceId, type] })
                });
                const j = await r.json();
                const d = j && (j.data !== undefined ? j.data : j.result);
                if (d && typeof d === 'object') return d;
            } catch (e) { /* 落到静态副本 */ }
            if (!fallbackFile) return null;
            const base = '/data/devices/' + deviceId + '/lcd';
            return (await fetch(`${base}/${fallbackFile}?t=${Date.now()}`)).json();
        },

        async load(deviceId) {
            deviceId = deviceId || 'oled1312';
            const c = await this._loadJson(deviceId, 'components', 'components.json') || {};
            const p = await this._loadJson(deviceId, 'presets', 'presets.json') || {};
            const j = await this._loadJson(deviceId, 'lcd', 'project.json') || {};
            /* 签名 = 组件 + 界面库 + 元素表，任一变化都算改配置 */
            this.sig = JSON.stringify(c) + '|' + JSON.stringify(p) + '|' + ((j.elements || []).length);
            this.comps = c.components || {};
            this.pages = p.pages || [];
            this.events = p.events || [];
            this.params = p.params || [];
            this._buildElemMap(j);
            return this;
        },

        _buildElemMap(j) {
            this.elemSeg = {};
            const addSeg = (name, val) => {
                if (!name || val === undefined || val === null) return;
                const n = parseInt(val, 10);
                if (isNaN(n)) return;
                const arr = this.elemSeg[name] || (this.elemSeg[name] = []);
                if (arr.indexOf(n) < 0) arr.push(n);
            };
            const push = (v, fallback) => {
                if (v === undefined || v === null) return;
                if (typeof v === 'number') return addSeg(fallback, v);
                if (typeof v !== 'object') return;
                const nm = v.name || fallback;
                if (v.seg !== undefined) addSeg(nm, v.seg);
                if (v.segs) [].concat(v.segs).forEach(x => addSeg(nm, x));
                if (v.segments && typeof v.segments === 'object') {
                    Object.keys(v.segments).forEach(key => push(v.segments[key], nm));
                }
                if (Array.isArray(v.elements)) v.elements.forEach(x => push(x, nm));
            };
            const takeEl = (e) => {
                if (!e) return;
                if (e.seg !== undefined) addSeg(e.name, e.seg);
                if (!e.segments || typeof e.segments !== 'object') return;
                Object.keys(e.segments).forEach(k => {
                    const v = e.segments[k];
                    const seg = (v && typeof v === 'object') ? v.seg : v;
                    if (seg === undefined) return;
                    if (e.name) addSeg(e.name, seg);                       /* 整个元素 */
                    const sub = ((v && typeof v === 'object' && v.name) ? v.name : k) || '';
                    if (sub && e.name && sub !== e.name) addSeg(sub, seg);   /* S24-2 → 325 */
                    const letter = String(sub).replace(/^[A-Za-z]+[-_ ]?/, '').toUpperCase() ||
                                   String(sub).toUpperCase();
                    if (e.name && letter && letter.length <= 2) {
                        addSeg(e.name + letter, seg);                      /* D8 + A → D8A */
                    }
                });
            };
            (j.elements || []).forEach(takeEl);
            (j.groups || []).forEach(g => (g.elements || []).forEach(takeEl));
        },

        /* 数字位：把 D8 + 字母（A..G）解析成段号 */
        _glyphSegs(elem, glyph) {
            const segs = [];
            if (!elem) return segs;
            const direct = this.elemSeg[elem] || [];
            Object.keys(this.elemSeg).forEach(k => {
                if (k.length !== elem.length + 1 || k.indexOf(elem) !== 0) return;
                const letter = k.charAt(k.length - 1).toUpperCase();
                if (glyph.indexOf(letter) >= 0) this.elemSeg[k].forEach(v => segs.push(v));
            });
            if (!segs.length && glyph) direct.forEach(v => segs.push(v));
            return segs;
        },

        /* ================= 对外 API（给界面编辑/外部对照用） ================= */
        /* 当前页实际使能情况 + 点亮元素 + 段号 */
        api() {
            const comps = {};
            Object.keys(this.state.slots).forEach(n => {
                const s = this.state.slots[n] || {};
                const c = this.comps[n] || {};
                const on = (s.show !== undefined) ? !!s.show : (s.state > 0);
                let els = [], segs = [];
                if (on) {
                    try {
                        els = this._compElements(c, Object.assign({}, s, { show: true })) || [];
                        const set = new Set();
                        els.forEach(e => {
                            if (typeof e === 'number') set.add(e);
                            else this._segsOf(e).forEach(x => set.add(x));
                        });
                        segs = [...set].sort((a, b) => a - b);
                    } catch (e) { /* 忽略 */ }
                }
                comps[n] = { en: on, state: s.state | 0, sel: s.sel, text: s.text || '', elements: els, segs };
            });
            return { page: (this.state.page || {}).id || '', params: Object.assign({}, this.state.params), comps };
        },

        /* 期望状态（需先加载 js/lcd_expect.js） */
        expect(pageId, params) {
            if (!global.LCDExpect) return null;
            return global.LCDExpect.build({ pages: this.pages, params: this.params }, pageId || (this.state.page || {}).id, params || this.state.params);
        },

        /* 差异：期望 vs 实际 */
        diff(pageId, params) {
            const ex = this.expect(pageId, params);
            const ac = this.api();
            if (!ex || !global.LCDExpect) return [];
            return global.LCDExpect.diff(ex, ac.comps);
        },

        /* ---------- 统一引擎：求值只走 LCDEngine ---------- */
        _model() {
            return { components: this.comps, pages: this.pages, params: this.params, elemSeg: this.elemSeg };
        },
        _syncEngine() {
            if (!global.LCDEngine) return null;
            global.LCDEngine.setModel(this._model());
            if (global.LCDEngine.blinkPhase === undefined) global.LCDEngine.blinkPhase = 1;   /* 默认亮相，页面可切分相 */
            return global.LCDEngine;
        },

        /* 组件里的元素名可能是 "S24" 或 "S24/S24-2"（斜杠后才是元素名） */
        _segsOf(name) {
            if (!name) return [];
            const parts = String(name).split('/');
            const real = parts[parts.length - 1].trim();
            return this.elemSeg[real] || this.elemSeg[name] || [];
        },

        /* 只看 presets 有没有变，变了返回 true */
        async changed(deviceId) {
            deviceId = deviceId || 'oled1312';
            const c = await this._loadJson(deviceId, 'components', 'components.json') || {};
            const p = await this._loadJson(deviceId, 'presets', 'presets.json') || {};
            const j = await this._loadJson(deviceId, 'lcd', 'project.json') || {};
            return (JSON.stringify(c) + '|' + JSON.stringify(p) + '|' + ((j.elements || []).length)) !== this.sig;
        },

        /* ---------- 状态 ---------- */
        reset() {
            this.state.params = {};
            this.params.forEach(p => this.state.params[p.id] = (p.type === 'i16' || p.type === 'u16')
                ? (parseInt(p.default, 10) || 0) : (p.default ? 1 : 0));
            this.state.slots = {};
            if (this.state.target === undefined) this.state.target = 150;
            if (this.state.level === undefined) this.state.level = 1;
            this.state.log = [];
            this.stopRepeat(true);
            this.state.repeat = null;
        },

        enterPage(id, fromKey) {
            const pg = this.pages.find(p => p.id === id);
            if (!pg) return null;
            /* 进设置页前：只记来页 id（+层级）和参数基线，退出按 id 重建 */
            if (pg.isSetting && this.state.page && !fromKey) {
                const E0 = this._syncEngine();
                if (E0) E0.navSave(this.state.page);
                /* 整屏快照：返回时把每个控件都恢复成离开时的样子 */
                this.state.snap = {
                    id: this.state.page.id,
                    phase: this.state.phase | 0,
                    slots: JSON.parse(JSON.stringify(this.state.slots || {}))
                };
                this.state.params0 = Object.assign({}, this.state.params);
                this._log(`进入设置：记住 ${this.state.page.id}(L${this.state.page.level | 0})`);
            }
            if (this.state.repeat) this.stopRepeat(true);   /* 换页即停连测 */
            /* 进设置页默认停在第一项「推荐杆」（menu.items[0]，与固件 enter 一致） */
            if (pg.isSetting) this.state.params.menu_idx = 0;
            this.state.page = pg;

            const E = this._syncEngine();
            if (E) {
                E.params = this.state.params;
                const r = E.pageSlots(id, this.state.params);
                this.state.slots = r.slots;
                this.defText = r.defText;
                /* 进页先按组件参数绑定铺一遍（动作只写参数，显示由绑定决定） */
                E.applyBinds(pg, this.state.slots, this.state.params, this.defText || {}, m => this._log(m));
                /* 分阶段页面（如两点距）：每次进页回到第 0 阶段 */
                this.state.phase = 0;
                this._applyPhase(pg);
                if (pg.isSetting) {
                    E.menuInit(pg, this.state.slots);
                    this._startMenuTimer();
                }
                this._log(`进入页面 ${id}`);
                return pg;
            }

            /* 1) 先按组件自身的默认值初始化（你设计里设的 defaults / default） */
            this.state.slots = {};
            Object.keys(this.comps).forEach(n => {
                const c = this.comps[n] || {};
                const d = c.defaults || {};
                /* 默认全灭：只有页面 loads 点到的组件才亮（避免“全显”） */
                const slot = { state: 0, show: false, text: d.text || '', bind: d.bind || 'SRC_NONE' };
                if (c.type === 'Selector') slot.sel = (typeof c.default === 'number') ? c.default : 0;
                this.state.slots[n] = slot;
            });

            /* 2) 再用页面 loads 覆盖（状态 / 文本 / 绑定源） */
            (pg.loads || []).forEach(l => {
                const s = this.state.slots[l.comp] || (this.state.slots[l.comp] = {});
                /* 带 param/when 的：进页就按参数判一次，state 只是没条件时的默认 */
                const hasCond = l.param && l.when !== undefined && l.when !== null;
                if (hasCond) {
                    const on = ((this.state.params[l.param] | 0) === (l.when | 0));
                    s.state = on ? 1 : 0; s.show = on; s.disabled = !on;
                } else if (l.state) {
                    const n2 = this._stCode(l.state); s.state = n2; s.show = n2 > 0; s.disabled = (n2 === 0);
                }
                if (l.text !== undefined) s.text = (E0 && E0._clipText) ? E0._clipText(l.comp, l.text) : l.text;
                /* 选择器/组合：档位统一走 sel（与组件选项同一套数值）；兼容旧的 text 名 */
                const cc0 = this.comps[l.comp] || {};
                if (l.sel !== undefined && l.sel !== null && l.sel !== '') {
                    s.sel = parseInt(l.sel, 10) || 0;
                } else if (l.text && Array.isArray(cc0.options)) {
                    const o = cc0.options.find(x => x.key === l.text || String(x.value) === String(l.text));
                    if (o) s.sel = o.value;
                } else if (l.text && cc0.type === 'Group' && Array.isArray(cc0.states)) {
                    const st2 = cc0.states.find(x => x.note === l.text || String(x.value) === String(l.text));
                    if (st2) s.sel = st2.value;
                }
                if (l.bind) s.bind = l.bind;
            });

            this.defText = {};
            Object.keys(this.state.slots).forEach(n => { this.defText[n] = this.state.slots[n].text || ''; });
            this._log(`进入页面 ${id}`);
            this.applyParams();          /* 3) 最后按全局参数决定哪些组件生效 */
            return pg;
        },

        _stCode(n) { return { OFF: 0, SHOW: 1, BLINK: 2, ALL: 3 }[n] || 0; },

        _log(s) { this.state.log.push(s); if (this.state.log.length > 200) this.state.log.shift(); },

        /* ---------- 参数 ---------- */
        toggleParam(id) {
            if (!(id in this.state.params)) return;
            this.state.params[id] = this.state.params[id] ? 0 : 1;
            this._log(`参数 ${id} = ${this.state.params[id]}`);
            this.applyParams();          /* 参数变化 → 重新绑定 */
        },

        /* ---------- 单位（m / yd 各自的值，谁当前就用谁） ---------- */
        _valU(m) {
            const uyd = (this.state.params.unit_yd | 0);
            const v = uyd ? (m * 1.0936133) : m;
            return Math.round(v * 10) / 10;
        },
        /* 单位一变：所有带原始值的槽按新单位重算显示值 */
        _reunit() {
            Object.keys(this.state.slots || {}).forEach(n => {
                const s = this.state.slots[n];
                if (s && s.raw !== undefined) s.val = this._valU(s.raw);
            });
        },

        /* ---------- 参数绑定（进页面 + 参数变化时执行） ---------- */
        /* 参数一变：只重跑组件绑定（loads[].param） */
        applyParams() {
            const pg = this.state.page;
            if (!pg) return;
            const E = this._syncEngine();
            if (!E) return;
            E.params = this.state.params;
            E.applyBinds(pg, this.state.slots, this.state.params, this.defText || {}, m => this._log(m));
            /* 设置页：参数一变要按菜单重画（固件那边就是这么做的），
             * 否则亮度/单位改了，主显和 unit 还停在旧值 */
            if (pg.isSetting && E.menuRender) {
                E.slots = this.state.slots;
                E.menuRender(pg, this.state.slots);
            }
        },

        /* ---------- 设置页菜单 ---------- */
        _menuOp(eff) {
            const E = this._syncEngine();
            const pg = this.state.page;
            if (!E || !pg || !pg.isSetting) return;
            E.params = this.state.params;
            if (eff === 'NEXT_ITEM') E.menuNextItem(pg, this.state.slots);
            else if (eff === 'NEXT_VALUE') {
                if (E.menuNextValue(pg, this.state.slots, this.state.params)) this._menuExit();
            } else if (eff === 'DEFAULT') {
                E.menuDefault(pg, this.state.slots, this.state.params, this.params);
            } else if (eff === 'EXIT') this._menuExit();
            this._startMenuTimer();
        },

        _menuExit() {
            const E = this._syncEngine();
            if (!E || !E.nav) return;
            const back = E.navRestore();          /* 只取回 id */
            const pg = this.pages.find(p => p.id === back);
            this._stopMenuTimer();
            if (!pg) { this._log('设置退出：无来页 id，忽略'); return; }
            /* 1) 按 id 重建该页 */
            const r = E.pageSlots(pg.id, this.state.params);
            this.state.slots = r.slots;
            this.defText = r.defText;
            this.state.page = pg;
            /* 2) 扫描停留期间变化的参数 */
            const changed = E.diffParams(this.state.params0, this.state.params)
                .filter(c => c.k !== 'menu_idx');      /* 行号是工具参数，不算变更 */
            this.state.changed = changed;
            /* 3) 先把整屏恢复成离开时的样子，再让“这次真改过的参数”重新绑定 */
            const snap = this.state.snap;
            if (snap && snap.id === pg.id) {
                const changedKeys = new Set(changed.map(c => c.k));
                const rebound = new Set((pg.loads || []).filter(l => l.param && changedKeys.has(l.param)).map(l => l.comp));
                Object.keys(snap.slots || {}).forEach(n => { this.state.slots[n] = Object.assign({}, snap.slots[n]); });
                this.state.phase = snap.phase | 0;
                if (rebound.size) {
                    const tmpPg = { loads: (pg.loads || []).filter(l => rebound.has(l.comp)) };
                    E.applyBinds(tmpPg, this.state.slots, this.state.params, this.defText || {}, m => this._log(m));
                }
                this._log(`还原现场：阶段${this.state.phase}，组件 ${Object.keys(snap.slots || {}).length} 个${rebound.size ? '，重绑 ' + [...rebound].join('/') : ''}`);
            } else {
                this.applyParams();
            }
            this._reunit();
            this._ensureBlink();
            this.state.snap = null;
            this.state.params0 = null;
            const txt = changed.length ? changed.map(c => `${c.k} ${c.from}→${c.to}`).join('，') : '无变化';
            this._log(`退出设置 → ${pg.id}（按 id 还原，变更 ${changed.length} 项：${txt}）`);
        },

        _startMenuTimer() {
            this._stopMenuTimer();
            const cfg = (this.raw && this.raw.nav) || {};
            const ms = cfg.timeoutMs || 8000;
            this.state.menuTimer = setTimeout(() => {
                if (this.state.page && this.state.page.isSetting) {
                    this._log(`设置超时 ${ms}ms → 自动退出`);
                    this._menuExit();
                    if (this.onUpdate) this.onUpdate();
                }
            }, ms);
        },

        _stopMenuTimer() {
            if (this.state.menuTimer) { clearTimeout(this.state.menuTimer); this.state.menuTimer = null; }
        },

        /* ---------- 按键 ---------- */
        key(k, kind, opts) {
            kind = (kind || 'SHORT').toUpperCase();
            opts = opts || {};
            if (kind === 'UP') this.stopRepeat();          /* 抬起先停连测 */
            const pg = this.state.page;
            if (!pg) return;
            if ((pg.keymask || []).length && !pg.keymask.includes('KEY_' + k)) {
                this._log(`按键 ${k} 未放行`);
                return;
            }
            (pg.on_action || []).forEach(a => {
                if (!this._matchKey(a.act, k, kind)) return;
                this._log(`动作 ${a.act}`);
                (a.ui || []).forEach(u => {
                    if (u.row !== undefined && u.row !== null && (u.row | 0) !== (this.state.params.menu_idx | 0)) return;
                    if (u.ph !== undefined && u.ph !== null && (u.ph | 0) !== (this.state.phase | 0)) return;
                    if (u.comp === '@phase' && this.state.repeat) return;   /* 连测不推进阶段 */
                    this._applyEffect(u, null);
                });
                if (a.emit && !opts.noEmit) {
                    /* 测距窗口：页面写 measureMs 时先亮/闪“测距中”，到点再出结果 */
                    const ms = (this.state.page && this.state.page.measureMs) | 0;
                    if (ms > 0) setTimeout(() => this.evt(a.emit), ms);
                    else this.evt(a.emit);
                }
                if (a.goto) this.enterPage(a.goto);
            });
        },

        /* 按下即发事件时可选延时（测距 0.5~1s） */
        pressedEmit(k, kind) {
            const pg = this.state.page;
            if (!pg) return null;
            const hit = (pg.on_action || []).find(a => this._matchKey(a.act, k, kind) && a.emit);
            return hit ? hit.emit : null;
        },

        /* 闪烁：有闪烁槽就开定时器翻相，半周期看页面 blinkMs */
        _ensureBlink() {
            if (typeof document === 'undefined') return;
            const need = Object.keys(this.state.slots || {}).some(n => {
                const s = this.state.slots[n]; return s && s.state === 2 && s.show !== false;
            });
            /* 半周期由页面 blinkMs 决定：blinkMs=100 → 亮100灭100=5Hz；200 → 亮200灭200 */
            const ms = (this.state.page && this.state.page.blinkMs) || 100;
            if (need && (this._blinkT && this._blinkMs !== ms)) {
                clearInterval(this._blinkT); this._blinkT = null;
            }
            if (need && !this._blinkT) {
                this._blinkMs = ms;
                this._blinkT = setInterval(() => {
                    const E = this._syncEngine();
                    if (E) E.blinkPhase = E.blinkPhase ? 0 : 1;
                    if (this.onUpdate) this.onUpdate();
                }, ms);
            } else if (!need && this._blinkT) {
                clearInterval(this._blinkT); this._blinkT = null;
                const E = this._syncEngine(); if (E) E.blinkPhase = 1;
                if (this.onUpdate) this.onUpdate();
            }
        },

        /* 按当前阶段铺一遍显示（球闪/旗闪/出结果） */
        _applyPhase(pg) {
            if (!pg) return;
            const list = (pg.on_phase || []).filter(x => (x.ph | 0) === (this.state.phase | 0));
            list.forEach(x => (x.ui || []).forEach(u => this._applyEffect(u, null, `阶段${this.state.phase}.${u.comp}`)));
            if (list.length) this._log(`阶段 ${this.state.phase}${list[0].name ? '：' + list[0].name : ''}`);
            this._ensureBlink();
        },

        _matchKey(actId, k, kind) {
            if (!actId) return false;
            if (actId === `ACT_KEY_${k}_${kind}`) return true;
            /* 长按别名：DSL 动作名写的是 LONG2S（2 秒），界面按钮只传 LONG —— 等价匹配，
             * 否则「模式长按进设置」在前端永远命中不了（固件那侧 edge=1 是通的） */
            if (kind === 'LONG' && actId === `ACT_KEY_${k}_LONG2S`) return true;
            return false;
        },

        /* ---------- 连续测量（长按进入、抬起停止） ---------- */
        startRepeat(k, kind, periodMs) {
            this.stopRepeat();
            const emit = this.pressedEmit(k, kind);
            if (!emit) return false;
            this.state.repeat = { k, kind, emit, timer: null };
            /* 首帧结果可能把闪烁关掉，这里按动作效果重新点亮 */
            const pg0 = this.state.page;
            const act0 = (pg0 && pg0.on_action || []).find(a => this._matchKey(a.act, k, kind));
            if (act0) (act0.ui || []).forEach(u => this._applyEffect(u, null));
            this._log(`连续测量：开始（每 ${periodMs}ms）`);
            const tick = () => {
                if (!this.state.repeat) return;
                this.evt(emit);
                if (this.onUpdate) this.onUpdate();
            };
            this.state.repeat.timer = setInterval(tick, periodMs);
            return true;
        },

        stopRepeat(silent) {
            const r = this.state.repeat;
            if (!r) return false;
            if (r.timer) clearInterval(r.timer);
            this.state.repeat = null;
            if (!silent) this._log('连续测量：停止');
            return true;
        },

        get repeating() { return !!(this.state && this.state.repeat); },

        /* ---------- 事件（随机结果） ---------- */
        evt(id, forced) {
            const def = this.events.find(e => e.id === id);
            if (!def) return null;
            /* forced：外部给定结果（对照/回放用）。
             * 语义是「覆盖测量值」——只盖 dist/slope/h/two_pt 这类实测字段，
             * 推荐杆仍由本地算法算，这样两边比的是算法而不是谁灌的数 */
            let res = this._randomResult(def);
            if (forced) {
                if (forced.ok !== undefined) res.ok = forced.ok;
                const ff = (forced && forced.f) || {};
                Object.keys(ff).forEach(k => {
                    res.f[k] = Object.assign({}, res.f[k] || {}, ff[k]);
                });
            }
            /* 两点距：第二次测距时按两次距离算（模拟器假设两点夹角 15°；真机由固件输出） */
            const pinTwo = !!(forced && forced.f && forced.f.two_pt);
            if (!pinTwo && id === 'EVT_MEAS' && res.ok && res.f && res.f.dist) {
                const d = res.f.dist.v;
                if ((this.state.phase | 0) === 0) this.state.pt1 = d;
                else if ((this.state.phase | 0) === 1) {
                    const d1 = (this.state.pt1 === undefined ? d : this.state.pt1);
                    const rad = 15 * Math.PI / 180;
                    const two = Math.sqrt(Math.max(0, d1 * d1 + d * d - 2 * d1 * d * Math.cos(rad)));
                    if (res.f.two_pt) { res.f.two_pt.ok = 1; res.f.two_pt.v = Math.round(two * 10) / 10; }
                    if (res.f.two_pt_h) { res.f.two_pt_h.ok = 1; res.f.two_pt_h.v = Math.round(Math.abs((res.f.h ? res.f.h.v : 0) * 0.1) * 10) / 10; }
                }
            }
            this._log(`事件 ${id} ok=${res.ok} ${JSON.stringify(res.f).slice(0, 80)}`);
            const pg = this.state.page;
            (pg && pg.on_event || []).forEach(oe => {
                if (oe.evt !== id) return;
                (oe.ui || []).forEach(u => {
                    /* 连续测量期间：事件里的 OFF（停闪）不生效，保持闪烁直到抬起 */
                    if (this.state.repeat && u.eff === 'OFF') { this._log('  · 连测中，跳过停闪'); return; }
                    if (this.state.repeat && u.comp === 'club') { this._log('  · 连测中，不更新球杆组合'); return; }
                    if (u.ph !== undefined && u.ph !== null && (u.ph | 0) !== (this.state.phase | 0)) return;
                    const st = (u.field === 'club_status' || u.field === 'dist' || u.field === 'slope' ||
                                u.field === 'h' || u.field === 'v' || u.field === 'angle' ||
                                u.field === 'two_pt' || u.field === 'two_pt_h')
                        ? (res.f[u.field] && res.f[u.field].ok ? 1 : 0) : res.ok;
                    const want = u.when || 'any';
                    if (want === 'ok' && !st) return;
                    if (want === 'fail' && st) return;
                    this._applyEffect(u, res, `事件 ${id}.${u.field || u.comp}`);
                });
            });
            /* 测距结果 → 页面动作（ACT_MEAS_OK / ACT_MEAS_FAIL），阶段推进靠它 */
            const actId = res.ok ? 'ACT_MEAS_OK' : 'ACT_MEAS_FAIL';
            const act = (pg && pg.on_action || []).find(a => a.act === actId);
            if (act) (act.ui || []).forEach(u => {
                if (u.row !== undefined && u.row !== null && (u.row | 0) !== (this.state.params.menu_idx | 0)) return;
                if (u.ph !== undefined && u.ph !== null && (u.ph | 0) !== (this.state.phase | 0)) return;
                if (u.comp === '@phase' && this.state.repeat) return;
                this._applyEffect(u, res, `动作 ${actId}`);
            });
            return res;
        },

        _randomResult(def) {
            const ok = Math.random() > 0.1;
            const f = {};
            (def.out || []).forEach(o => { f[o.name] = { ok: ok, v: 0 }; });
            if (def.id === 'EVT_MEAS') {
                /* 距离取面板设定值，推荐杆走 golf_recommend 真算法（不再随机） */
                /* 距离单位是米，推荐杆算法要「码」：与固件 target_yd = dist*1.0936133 同一口径，
                 * 否则同一距离两边推荐的杆会差一根 */
                const distM = this.state.target === undefined ? 150 : Math.round(this.state.target);   /* 米取整，与板子 /api/meas 同口径 */
                const target = Math.round(distM * M_TO_YD);
                /* 模型由全局参数 club_model 决定（0~3，四组球手模型） */
                const level = (this.state.params.club_model === undefined ? 1 : (this.state.params.club_model | 0));
                const R2 = global.GolfRecommend;
                const rec = R2 ? R2.recommend(target, level, YD_TOL) : null;
                if (f.dist) f.dist.v = distM;   /* 结果里的距离还是「米」，码数只给算法用 */
                const sl = Math.floor(Math.random() * 11) - 5;
                if (f.slope) f.slope.v = sl;
                /* 高差 = 距离 × tan(坡度)，坡度取 -5~+5° */
                if (f.h) f.h.v = Math.round(target * Math.tan(sl * Math.PI / 180) * 10) / 10;
                if (f.v) f.v.v = 0;
                /* 主杆 → 上行文本；备选 → 下行文本；两者都亮用档4，只有主杆用档2 */
                const cands = rec ? (rec.candidates || []) : [];
                const mainPanel = cands.length ? cands[0].panel : (rec ? rec.panel : -1);
                const altPanel = cands.length > 1 ? cands[1].panel : -1;
                if (f.club_main) { f.club_main.ok = mainPanel >= 0 ? 1 : 0; f.club_main.v = Math.max(0, mainPanel); }
                if (f.club_alt) { f.club_alt.ok = altPanel >= 0 ? 1 : 0; f.club_alt.v = Math.max(0, altPanel); }
                /* 杆名字符串：面板下标 → 屏上那个字（I7/W5），与固件 golf_club_label 同源 */
                const cMain = this.comps.upper_club || {};
                const cAlt = this.comps.lower_club || {};
                const nm = (comp, panel) => (panel >= 0 && Array.isArray(comp.texts) && comp.texts[panel] !== undefined)
                    ? String(comp.texts[panel]) : '';
                /* 文本落到哪一行由档位定：单杆走下行(3)时，下行写的是「选中的那根」（cands[0]） */
                let stClub = CLUB_MAIN;
                if (altPanel >= 0) {
                    /* 用归一化占比判定（合计 100%），不是原始绝对概率 */
                    const q0 = cands.length ? (cands[0].normalized | 0) : 0;
                    const q1 = cands.length > 1 ? (cands[1].normalized | 0) : -1;
                    const m0 = cands.length && R2 ? R2.meanOf(level, cands[0].club) : 0;
                    stClub = (q1 >= 0 && (q0 - q1) <= 100) ? CLUB_BOTH : ((m0 < target) ? CLUB_MAIN : CLUB_ALT);
                }
                f.club_main_name = { ok: (stClub === CLUB_ALT || mainPanel < 0) ? 0 : 1, v: nm(cMain, mainPanel) };
                f.club_alt_name = {
                    ok: (stClub === CLUB_ALT ? (mainPanel >= 0 ? 1 : 0) : (stClub === CLUB_BOTH && altPanel >= 0 ? 1 : 0)),
                    v: stClub === CLUB_ALT ? nm(cAlt, mainPanel) : nm(cAlt, altPanel)
                };
                /* 摆几行：前两名原始概率差 <=100‰（10 个点）→ 两行；否则只摆更近的那根，
                 * 行由「杆均值 vs 目标」定：杆短走上行(2)、杆长走下行(3)，与固件 golf_club_state 同规则 */
                if (f.club_status) f.club_status.v = stClub;
                if (rec) {
                    const top = (rec.candidates || []).slice(0, 3)
                        .map(c => `${c.name}${c.normalized}‰`).join(' ');
                    this._log(`推荐：${target}码 ${(global.GolfRecommend.LEVELS || [])[level] || level} → ${rec.name}`
                        + (rec.fallback ? '（越界兜底）' : '') + (top ? ' | ' + top : ''));
                }
            }
            if (def.id === 'EVT_ANGLE' && f.angle) {
                f.angle.v = Math.floor(Math.random() * 41) - 20;
            }
            return { ok: ok, f: f };
        },

        /* ---------- 效果 ---------- */
        _applyEffect(u, res, src) {
            if (!u || !u.comp) return;
            /* 参数类效果（@param）：动作直接写全局参数（CYCLE=循环预设挡位） */
            if (u.comp.charAt(0) === '@') {
                if (u.comp === '@menu') {
                    if (u.eff === 'CYCLE_VAL') { this._menuOp('NEXT_VALUE'); return; }
                    if (u.eff === 'SET_DEF') { this._menuOp('DEFAULT'); return; }
                    this._menuOp(u.eff); return;
                }
                if (u.comp === '@phase') {
                    const n = (this.state.page && this.state.page.on_phase || []).length || 3;
                    const v = this.state.phase | 0;
                    if (u.eff === 'SET' || u.eff === 'SET0') this.state.phase = parseInt(u.arg, 10) || 0;
                    else if (u.eff === 'CYCLE') this.state.phase = (v + 1) % n;
                    this._applyPhase(this.state.page);
                    return;
                }
                if (u.comp === '@menu_idx' && u.eff === 'CYCLE') {
                    const E = this._syncEngine();
                    if (E) E.menuCycleItem(this.state.page, this.state.slots);
                    return;
                }
                const pk = u.comp.slice(1);
                const pv = this.state.params[pk];
                if (u.eff === 'TOGGLE') { this.toggleParam(pk); return; }   /* toggleParam 内部已重跑绑定 */
                else if (u.eff === 'SET0') this.state.params[pk] = 0;
                else if (u.eff === 'SET1') this.state.params[pk] = 1;
                else if (u.eff === 'SET') this.state.params[pk] = (parseInt(u.arg, 10) || 0);
                else if (u.eff === 'CYCLE') {
                    const n = (u.seq && u.seq.length) ? u.seq.length
                        : ((u.arg !== undefined && u.arg !== '') ? (parseInt(u.arg, 10) || 2)
                        : ((this.params || []).find(x => x.id === pk)?.cycleN || 2));
                    this.state.params[pk] = ((pv | 0) + 1) % n;
                    const seqTxt = (u.seq && u.seq.length) ? ` [${u.seq.join('/')}]` : '';
                    this._log(`参数 ${pk}: ${pv}→${this.state.params[pk]}（循环 ${n} 档）${seqTxt}`);
                }
                /* 参数一变，绑了它的组件自己响应；设置页再按行号重排 */
                this.applyParams();
                this._reunit();
                const E1 = this._syncEngine();
                if (E1 && this.state.page && this.state.page.isSetting) E1.menuRender(this.state.page, this.state.slots);
                return;
            }
            const E = this._syncEngine();
            if (E) {
                E.applyEffect(u, res, src, {
                    slots: this.state.slots,
                    params: this.state.params,
                    defText: this.defText || {},
                    log: m => this._log(m)
                });
                /* 距离类字段统一存米值，显示按当前单位换算（m/yd 各一套） */
                if (u.eff === 'VALUE' && res && res.f && res.f[u.field] &&
                    ['dist', 'two_pt', 'h', 'v'].includes(u.field)) {
                    const s2 = this.state.slots[u.comp];
                    if (s2) {
                        s2.raw = res.f[u.field].v;
                        s2.val = this._valU(s2.raw);
                        /* 文本也按换算后的值重排（_clipText 负责位数+右对齐），
                         * 这样表里「前端文本」和板子一致：米制 5.0 / 码制 5.5 */
                        const c2 = this.comps[u.comp] || {};
                        const dg2 = c2.digitCount | 0;
                        if (dg2 > 0 && !Array.isArray(c2.texts)) {
                            s2.text = (dg2 <= 3) ? String(Math.round(s2.val))
                                                 : (Math.round(s2.val * 10) / 10).toFixed(1);
                        }
                    }
                }
                return;
            }
            /* 条件：全局参数为 0 时该效果不执行（坡度开关 / AI 开关） */
            if (u.cond && !this.state.params[u.cond]) { this._log(`  · ${u.comp} 跳过（${u.cond}=0）`); return; }
            if (Array.isArray(u.cond_all)) {
                const miss = u.cond_all.find(k => !this.state.params[k]);
                if (miss) { this._log(`  · ${u.comp} 跳过（${miss}=0）`); return; }
            }
            if (u.cond_not && this.state.params[u.cond_not]) { this._log(`  · ${u.comp} 跳过（${u.cond_not}=1）`); return; }
            const slot0 = this.state.slots[u.comp];
            if (slot0 && slot0.disabled && u.eff !== 'ON' && u.eff !== 'TOGGLE') {
                this._log(`  · ${u.comp} 失能，忽略 ${u.eff}`);
                return;
            }
            if (u.comp.charAt(0) === '@') {
                if (u.eff === 'TOGGLE') this.toggleParam(u.comp.slice(1));
                else if (u.eff === 'SET0') this.state.params[u.comp.slice(1)] = 0;
                else if (u.eff === 'SET1') this.state.params[u.comp.slice(1)] = 1;
                return;
            }
            const s = this.state.slots[u.comp] || (this.state.slots[u.comp] = {});
            switch (u.eff) {
                case 'VALUE': {
                    const fld = u.field && res && res.f[u.field];
                    const raw = fld ? fld.v : 0;
                    const comp = this.comps[u.comp] || {};
                    s.val = raw;
                    /* 组件带 texts（杆号表）：数值 → 文本，如 0 → 1W */
                    if (Array.isArray(comp.texts) && typeof raw === 'number' && comp.texts[raw] !== undefined) {
                        s.text = comp.texts[raw];
                    } else {
                        s.text = '';      /* 显示值时清掉旧文本，走数字渲染 */
                    }
                    s.state = 1; s.show = true;
                    break;
                }
                case 'TEXT': s.text = this._clipText ? this._clipText(u.comp, u.text || '') : (u.text || ''); s.state = 1; break;
                case 'NEXT': case 'SET': {
                    if (u.arg !== undefined && u.arg !== null && u.arg !== '') {
                        const num = parseInt(u.arg, 10);
                        if (!isNaN(num)) s.sel = num;
                        else {
                            const o = ((this.comps[u.comp] || {}).options || []).find(x => x.key === u.arg);
                            s.sel = o ? o.value : 0;
                        }
                    } else if (res && u.field && res.f[u.field]) {
                        s.sel = res.f[u.field].v;                     /* 事件字段 → 档位 */
                    } else {
                        s.sel = ((s.sel === undefined ? s.state : s.sel) | 0) + 1;
                    }
                    s.state = 1; s.show = true;
                    break;
                }
                case 'ON': s.state = 1; s.show = true; s.disabled = false;
                    if (s.val === undefined && s.text === '' && this.defText && this.defText[u.comp]) s.text = this.defText[u.comp];
                    break;
                case 'OFF': s.state = 0; s.show = false; s.disabled = true; s.val = undefined;   /* 失能：不亮，但档位保留，寄存器值不清 */ break;
                case 'TOGGLE': s.state = s.state ? 0 : 1; break;
                case 'BLINK': s.state = 2; break;
                case 'STATE': s.state = this._stCode(u.arg || 'SHOW'); break;
            }
            s.src = u.src || src || '';
            this._log(`  → ${u.comp} ${u.eff} state=${s.state}${s.sel !== undefined ? ' 档=' + s.sel : ''} val=${s.val !== undefined ? s.val : '-'}${s.src ? ' ← ' + s.src : ''}`);
        },

        /* ---------- slot → 48B 帧（统一引擎，唯一实现） ---------- */
        buildFrame() {
            const E = this._syncEngine();
            if (!E) throw new Error('缺少 lcd_engine.js');
            return E.renderFrame(this.state.slots);
        },

        /* 组合档位：autoStates=true 时按「行组合 × 箭头组件选项」实时生成，
           改 club_dir 的选项就自动同步，不用手改两遍 */
        _groupStates(c) {
            if (c.autoStates !== true && Array.isArray(c.states) && c.states.length) return c.states;
            const ac = this.comps[c.arrow] || { options: [] };
            const opts = (ac.options || []).filter(o => o.key !== 'NONE' || true);
            const combos = [
                { rows: [0, 0], name: 'NONE' },
                { rows: [1, 0], name: 'ROW1' },
                { rows: [0, 1], name: 'ROW2' },
                { rows: [1, 1], name: 'BOTH' }
            ];
            const out = [];
            combos.forEach(cb => {
                opts.forEach(o => {
                    if (!cb.rows[0] && !cb.rows[1] && o.value !== 0) return;   // 没行就没箭头
                    const barSel = (cb.rows[0] && cb.rows[1]) ? 3 : (cb.rows[1] ? 2 : (cb.rows[0] ? 1 : 0));
                    out.push({ value: out.length, note: cb.name + '_' + o.key, rows: cb.rows.slice(), arrow: o.value, bar: barSel });
                });
            });
            return out;
        },

        _compElements(c, s) {
            const E = this._syncEngine();
            if (E) {
                const name = this._nameOfComp(c);
                return name ? E.entriesOf(name, s || {}) : [];
            }
            return this._compElementsRaw(c, s);
        },

        _nameOfComp(c) {
            if (!this._compIndex) {
                this._compIndex = {};
                Object.keys(this.comps).forEach(n => { this._compIndex[n] = this.comps[n]; });
            }
            if (c && c.__n) return c.__n;
            for (const n in this.comps) if (this.comps[n] === c) return n;
            return null;
        },

        _compElementsRaw(c, s) {
            const out = [];
            if (c.type === 'Group') {
                const st = this._groupStates(c).find(x => x.value === (s.sel | 0)) || { rows: [0, 0], arrow: 0 };
                const out2 = [];
                (c.rows || []).forEach((r, i2) => {
                    if (!st.rows[i2]) return;
                    const cc = this.comps[r.ref];
                    if (!cc) return;
                    const cs = this.state.slots[r.ref] || {};
                    /* 行文本来自子组件 slot；空则用占位 88，保证预览能看到两行数码管 */
                    const txt = (cs.text && String(cs.text).trim()) ? cs.text : '88';
                    const child = Object.assign({}, cs, { show: true, state: 1, text: txt });
                    this._compElements(cc, child).forEach(x => out2.push(x));
                });
                const ac = this.comps[c.arrow];
                if (ac && st.arrow) {
                    this._compElements(ac, { show: true, state: 1, sel: st.arrow }).forEach(x => out2.push(x));
                }
                /* 球杆图标和箭头分开：杆跟着"哪一行亮"走 */
                const bc = this.comps[c.bar];
                const barSel = (st.bar !== undefined) ? st.bar
                    : ((st.rows && st.rows[0] && st.rows[1]) ? 3 : (st.rows && st.rows[1] ? 2 : (st.rows && st.rows[0] ? 1 : 0)));
                if (bc && barSel) {
                    this._compElements(bc, { show: true, state: 1, sel: barSel }).forEach(x => out2.push(x));
                }
                return out2;
            }
            const on = (s.show !== undefined) ? s.show : (s.state > 0);
            if (c.type === 'Icon') {
                if (on) (c.elements || []).forEach(e => out.push(e));
                return out;
            }
            if (c.type === 'Selector') {
                if (!on) return out;
                const idx0 = (s.sel !== undefined) ? (s.sel | 0)
                           : ((typeof c.default === 'number') ? (c.default | 0) : 0);   /* 没设档位 → 用组件默认档 */
                const opt = (c.options || []).find(o => o.value === idx0) ||
                            (c.options || [])[idx0 % Math.max(1, (c.options || []).length)];
                /* 外壳（frame）常亮 + 当前档位的元素 */
                (c.frame || []).forEach(e => out.push(e));
                if (opt) (opt.elements || []).forEach(e => out.push(e));
                return out;
            }
            if (c.type === 'Line') {
                if (!on) return out;
                if (!s.text && s.val === undefined) return out;   /* 只是点亮，没有值 → 不渲染数字 */
                const str = (s.text && s.text.length) ? s.text : String(Math.abs(s.val));
                const digits = (c.digits || []).slice().sort((a, b) => (a.position || 0) - (b.position || 0));
                const chars = str.replace(/[^0-9A-Za-z\-]/g, '').slice(-digits.length).split('');
                chars.forEach((ch, i2) => {
                    const d = digits[digits.length - chars.length + i2];
                    if (!d || !d.element) return;
                    this._glyphSegs(d.element, this._glyph(ch)).forEach(seg => out.push(seg));
                });
                return out;
            }
            return out;
        },

        _glyph(ch) {
            const t = {
                '0': 'ABCDEF', '1': 'BC', '2': 'ABDEG', '3': 'ABCDG', '4': 'BCFG',
                '5': 'ACDFG', '6': 'ACDEFG', '7': 'ABC', '8': 'ABCDEFG', '9': 'ABCDFG',
                '-': 'G', ' ': '',
                /* 11 段可显示字母 */
                'A': 'ABCEFG', 'b': 'CDEFG', 'B': 'CDEFG', 'C': 'ADEF', 'c': 'DEG',
                'd': 'BCDEG', 'D': 'BCDEG', 'E': 'ADEFG', 'F': 'AEFG', 'G': 'ACDEF',
                'H': 'BCEFG', 'h': 'CEFG', 'I': 'J', 'J': 'BCD', 'K': 'EFHK',
                'L': 'DEF', 'n': 'CEG', 'N': 'CEG', 'o': 'CDEG', 'O': 'ABCDEF',
                'P': 'ABEFG', 'q': 'ABCEFG', 'r': 'EG', 'S': 'ACDFG', 't': 'DEFG',
                'U': 'BCDEF', 'u': 'CDE', 'V': 'CDEF', 'y': 'BCDFG', 'Z': 'ABDE',
                /* 杆号里用到的字母 */
                'W': 'BCEFJK', 'w': 'BCEFJK', 'M': 'ABCEFHK', 'm': 'CEGH',
                'Y': 'BCFJK', 'T': 'AHJ', 'S': 'ACDFG', 'G': 'ACDEF',
                'i': 'J', 'l': 'DEF', 'J': 'BCD', 'K': 'EFHK', 'X': 'EFHK'
            };
            return t[ch] !== undefined ? t[ch] : (t[ch.toUpperCase()] || '');
        }
    };

    global.LCDSimRuntime = LCDSimRuntime;
})(window);
