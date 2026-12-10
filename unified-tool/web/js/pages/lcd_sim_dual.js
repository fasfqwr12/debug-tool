/**
 * LCD 仿真（组件 × 寄存器）
 * 左：上位机组件状态（components_v3） -> 段名集合 -> 几何
 * 右：固件回传 48B 寄存器          -> 段名集合 -> 几何
 * 两边共用同一套段几何，任何一位差异肉眼可见。
 *
 * 框架约定：不自己找 currentDevice，统一走 LcdProjectContext + 资源层。
 */
window.LcdSimDual = {
    state: {
        deviceId: null,
        screen: null,
        segments: {},      // 段名 -> {kind, yIndex, pos, polys}
        segPath: {},       // 段名 -> SVG path d
        components: {},
        pages: [],
        idx: 0,
        fwOverride: null,  // Uint8Array(48)
        pBattery: 3,       // P_BATTERY 运行时电量 0~3（P1#8 实时量，G-3 默认 THREE） 或 null
        brightness: 3,     // 0-3，来自 spec.globalBehavior.defaultBrightness=0（仿真默认取3便于观察）
        slope: 'slopeOn',  // 设备硬件状态：坡度拨码开关 ON/OFF（不是按键）
        seg2bit: {},
        vb: 1300, pad: 20, scale: 1
    },

    async init() {
        if (window.LcdProjectContext) {
            try { window.LcdProjectContext.autoMount('sd-device-selector'); } catch (e) {}
        }
        // ★ 项目切换入口：必须用 DeviceConfigManager 的设备选择器，
        //   只挂上下文徽标是不够的（徽标只显示，不能切换）。
        await this._initDeviceSelector();
        this._bindUI();
        this._subscribe();
        await this._bootstrap();
    },

    async _initDeviceSelector() {
        try {
            if (typeof DeviceConfigManager === 'undefined') return;
            await DeviceConfigManager.init();
            if (typeof createDeviceSelector === 'function') {
                createDeviceSelector('sd-device-selector', {
                    onChange: (deviceId) => this._onDeviceChanged(deviceId),
                    showAdd: true,
                    showManage: true
                });
            }
            try {
                DeviceConfigManager.subscribe('device-changed', (e) => {
                    const d = (e && e.newDevice) || (DeviceConfigManager.getCurrentDevice && DeviceConfigManager.getCurrentDevice());
                    if (d) this._onDeviceChanged(d);
                });
            } catch (e) {}
        } catch (e) {}
    },

    async _onDeviceChanged(deviceId) {
        if (!deviceId || deviceId === this.state.deviceId) return;
        this.state.deviceId = deviceId;
        this.state.fwOverride = null;
        this._digitMapCache = null;
        if (window.LcdProjectContext) {
            try { await window.LcdProjectContext.resolve(deviceId, false); } catch (e) {}
        }
        await this._loadProject(deviceId);
    },

    _bindUI() {
        const $ = (id) => document.getElementById(id);
        $('sd-prev').hidden = $('sd-next').hidden = true;
        $('sd-prev').onclick = () => this.showScreen(this.state.idx - 1);
        $('sd-next').onclick = () => this.showScreen(this.state.idx + 1);
        $('sd-fw-apply').onclick = () => this.applyFwHex($('sd-fw-hex').value || '');
        $('sd-fw-from-left').onclick = () => this.fwFromLeft();
        $('sd-fw-corrupt').onclick = () => this.fwCorrupt();
        const rd = document.getElementById('sd-fw-read');
        if (rd) rd.onclick = () => this.fwReadFromDevice();

        /* ============================================================
         * 测距组输入（直注结果）
         *
         * 用户 2026-12-09：「测试用例测距组直接输入结果仿真不行吗」
         *              「我咋没看到仿真的距离的输入测距组的输入值呢」
         *
         * 界面测试不该为了凑出 135 去反推俯仰角——那是测几何不是测界面。
         * 这里把球距/旗距/两点距直接塞进 state.meas，左栏立刻按它重绘。
         * ============================================================ */
        const ma = document.getElementById('sd-meas-apply');
        if (ma) ma.onclick = () => {
            const g = (id) => {
                const el = document.getElementById(id);
                const v = el ? parseFloat(el.value) : NaN;
                return Number.isFinite(v) ? v : null;
            };
            this.state.meas = {
                distance:  g('sd-meas-ball'),
                pin:       g('sd-meas-pin'),
                twoPt:     g('sd-meas-twopt'),
                ok:        true,
                source:    'inject'
            };
            const note = document.getElementById('sd-meas-note');
            if (note) {
                note.textContent = `已注入 球${this.state.meas.distance ?? '—'} / 旗${this.state.meas.pin ?? '—'} / 两点${this.state.meas.twoPt ?? '—'}`;
                note.style.color = 'var(--accent, #4ade80)';
            }
            this.showScreen(this.state.idx);
        };
        const mf = document.getElementById('sd-meas-fail');
        if (mf) mf.onclick = () => {
            this.state.meas = { ok: false, source: 'inject' };
            const note = document.getElementById('sd-meas-note');
            if (note) { note.textContent = '已注入 测距失败'; note.style.color = '#f87171'; }
            this.showScreen(this.state.idx);
        };
        const mc = document.getElementById('sd-meas-clear');
        if (mc) mc.onclick = () => {
            this.state.meas = null;
            const note = document.getElementById('sd-meas-note');
            if (note) { note.textContent = '未注入'; note.style.color = 'var(--text-muted)'; }
            this.showScreen(this.state.idx);
        };
        const sl = document.getElementById('sd-slope');
        if (sl) sl.onchange = () => {
            this.state.slope = sl.value;
            this.showScreen(this.state.idx);
        };
        const bs = document.getElementById('sd-bright');
        if (bs) bs.onchange = () => {
            this.state.brightness = parseInt(bs.value, 10) || 0;
            this.showScreen(this.state.idx);
        };
        const bb = document.getElementById('sd-show-bbox');
        if (bb) bb.onchange = () => {
            this._bboxOn = bb.checked;
            this.showScreen(this.state.idx);
        };
    },

    _subscribe() {
        if (!window.LcdProjectContext) return;
        try {
            window.LcdProjectContext.onChange((s) => {
                if (s.deviceId && s.deviceId !== this.state.deviceId) {
                    this.state.deviceId = s.deviceId;
                    this._loadProject(s.deviceId);
                }
            });
        } catch (e) {}
    },

    async _bootstrap() {
        // 等 DeviceConfigManager 就绪（各页 init 时机不同）
        const dev = await this._waitDevice();
        if (dev) {
            this.state.deviceId = dev;
            try { await window.LcdProjectContext.resolve(dev, false); } catch (e) {}
            await this._loadProject(dev);
        } else {
            this._setInfo('未检测到当前项目');
        }
    },

    _waitDevice() {
        return new Promise((resolve) => {
            let n = 0;
            const tick = () => {
                try {
                    const dm = window.DeviceConfigManager;
                    const d = dm && dm.getCurrentDevice ? dm.getCurrentDevice() : null;
                    if (d) return resolve(d);
                } catch (e) {}
                if (++n < 25) setTimeout(tick, 300); else resolve(null);
            };
            tick();
        });
    },

    async _call(name, args) {
        // 桌面版：pywebview 注入的同步 API
        const api = window.pywebview && window.pywebview.api;
        if (api && typeof api[name] === 'function') {
            return await api[name].apply(api, args);
        }
        // 浏览器模式：走统一 /api/call 桥
        const body = JSON.stringify({ method: name, params: args || [] });
        const r = await fetch('/api/call', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body
        });
        if (!r.ok) throw new Error('HTTP ' + r.status + ' ' + name);
        const j = await r.json();
        if (!j || j.error) throw new Error((j && j.error) || ('API error ' + name));
        return j;
    },

    async _loadProject(deviceId) {
        try {
            this._setInfo('加载中… ' + deviceId);
            // 1) 屏绑定 -> 拿 screenId / version
            const pr = await this._call('project_resolve', [deviceId]);
            const slot = pr && pr.slots && pr.slots.main;
            if (!slot) { this._setInfo('该项目未声明屏幕绑定'); return; }

            // 2) 屏几何
            const geo = await this._call('screen_geometry',
                [{ screenId: slot.screenId, version: slot.version }]);
            if (!geo || !geo.success) {
                this._setInfo('屏几何加载失败: ' + ((geo && geo.error) || '未知'));
                return;
            }
            this.state.screen = geo.screen;
            this.state.segments = geo.segments || {};
            this.state.imgW = (geo.screen && geo.screen.imageWidth) || 2400;
            this.state.imgH = (geo.screen && geo.screen.imageHeight) || 2400;
            this._buildGeometry();
            // 后端给的 元素名->段名 映射优先（避免前端猜）
            if (geo.elem2seg && typeof geo.elem2seg === 'object') {
                this.state.elem2seg = Object.assign({}, geo.elem2seg);
            }

            // 3) 组件
            try {
                const comp = await this._call('ui_resource_read', [deviceId, 'components']);
                const cs = comp && (comp.data || comp.value);
                if (cs) {
                    // 资源层返回的 data 直接就是 组件id -> 组件 的字典（无外层 components）
                    this.state.components = (cs.components && typeof cs.components === 'object')
                        ? cs.components : cs;
                }
            } catch (e) {}

            // 4) 页面序列
            try {
                const pg = await this._call('ui_resource_read', [deviceId, 'pages']);
                const ps = pg && (pg.data || pg.value);
                if (ps) {
                    this.state.pages = Array.isArray(ps) ? ps : (ps.pages || []);
                }
            } catch (e) {}

            // 5) 产品定义（原文对照）
            try {
                const sp = await this._call('product_spec', ['p6_mode2']);
                if (sp && sp.success) {
                    this.state.spec = sp.data;
                    this.state.specMeta = { authority: sp.authority, sourceDoc: sp.sourceDoc };
                }
            } catch (e) {}

            // 5.5) 产品行为模型（ui_behavior.json：keyByState + variants + autoTransitions）
            //      与 UNDERSTAND_产品定义理解.html 内嵌 PT 同源；左栏操作按它驱动，
            //      不再用弱化的 on_action 一次性跳页。
            try {
                const bh = await this._call('ui_resource_read', [deviceId, 'behavior']);
                const b = bh && (bh.data || bh.value);
                if (b) {
                    this.state.behavior = b;
                    this.state.simState = 'power_off';
                    this.state.simSlope = true;
                    this._simSchedule();
                }
            } catch (e) {}

            this._renderScreenList();
            this._trail = []; this.state.fwOverride = null;
            this.showScreen(Math.max(0,this.state.pages.findIndex(p=>p.id.endsWith("power_off"))));
            this._setInfo(`${deviceId} ｜ ${slot.screenName || slot.screenId} @ ${slot.version} ｜ ` +
                          `${geo.count} 段`);
        } catch (e) {
            this._setInfo('加载异常: ' + (e && e.message ? e.message : e));
        }
    },

    _setInfo(t) {
        const el = document.getElementById('sd-screen-info');
        if (el) el.textContent = t;
    },

    // 玻璃坐标(mm) -> SVG
    _buildGeometry() {
        const st = this.state;
        const g = (st.screen && st.screen.panel && st.screen.panel.glass) || { cx: 289.742, cy: 265.03, r: 6.5 };
        const VB = st.vb, PAD = st.pad;
        const SCALE = (VB - PAD * 2) / (g.r * 2);
        st.scale = SCALE;
        const tx = (x) => PAD + (x - (g.cx - g.r)) * SCALE;
        const ty = (y) => VB - PAD - (y - (g.cy - g.r)) * SCALE;

        st.segPath = {};
        st.seg2bit = {};
        st.elem2seg = {};   // 元素语义名 -> 段名（如 reticle -> S9）
        for (const [name, v] of Object.entries(st.segments)) {
            let d = '';
            for (const poly of (v.polys || [])) {
                if (!poly || poly.length < 3) continue;
                d += 'M' + poly.map(p => tx(p[0]).toFixed(2) + ',' + ty(p[1]).toFixed(2)).join('L') + 'Z';
            }
            st.segPath[name] = d;
            if (typeof v.yIndex === 'number') st.seg2bit[name] = v.yIndex;
        }
        st.glassCircle = { cx: VB / 2, cy: VB / 2, r: (VB - PAD * 2) / 2 };
    },

    _renderScreenList() {
        const box = document.getElementById('sd-screens');
        if (!box) return;
        box.innerHTML = '';
        const list = this.state.pages.length ? this.state.pages : [];
        if (!list.length) {
            box.innerHTML = '<div style="padding:8px;font-size:12px;color:var(--text-muted)">该项目未定义页面序列</div>';
            return;
        }
        const groups = new Map();
        list.forEach((pg, i) => {
            const el = document.createElement('div');
            el.className = 'sd-scr';
            el.dataset.i = i;
            const nm = pg.name || pg.id || ('页面 ' + (i + 1));
            const id = pg.id || '';
            // 层级标记（照 xuRxuG ui_page.h：0=普通 1=子页 2=主业务页）
            const lv = pg.level || 0;
            const lvTag = lv === 2 ? 'L2·主' : (lv === 1 ? 'L1·子' : 'L0');
            const lvCls = lv === 2 ? 'lv2' : (lv === 1 ? 'lv1' : 'lv0');
            const persist = pg.persist ? ' <span class="ps" title="记忆上次工作页面">P</span>' : '';
            el.innerHTML = `<div>${nm} <span class="lvt ${lvCls}">${lvTag}</span>${persist}</div>` +
                           `<div class="id">${id}</div>`;
            el.onclick = () => { this._trail=[]; this.showScreen(i); this._log('调试定位（非设备操作）'); };
            const key=pg.source?.section || '其他';
            if (!groups.has(key)) { const g=document.createElement('details'); g.open=true; const h=document.createElement('summary'); h.textContent=({p2_power:'电源',p3_setting:'设置',p5_mode1:'模式一',p6_mode2:'模式二'})[key]||key; g.appendChild(h); groups.set(key,g); box.appendChild(g); }
            groups.get(key).appendChild(el);
        });
    },

    // 页面(ui_pages.json) 与 组件库(components_v3.json) 用的是两套 id，必须显式桥接。
    // 实测：页面引用 7 个 id，组件库里一个都没有（top_line vs line_top 等）。
    _aliasMap() {
        // 兼容旧数据（top_line/m2_ball_pin/ball_pin_arr…）。
        // 新数据由 gen_ui_pages_from_spec.py 生成，直接使用组件库 id，
        // 命中不了别名就走原值。
        return {
            'top_line': 'line_top',
            'bot_line': 'line_bot',
            'battery': 'sel_battery',
            'unit': 'sel_unit',
            'reticle': 'reticle_ring',
            // 旧名 m2_ball_pin 曾被错映射到 ico_ball_pin(箭头S2)，
            // 实际球图标是 ico_ball(S1)。保留正确映射，防止旧数据再踩。
            'm2_ball_pin': 'ico_ball',
            'ball_pin_arr': 'ico_ball_pin',
            'slope_line': 'slope_pct'
        };
    },

    _resolveCompId(ref) {
        const m = this._aliasMap();
        return m[ref] || ref;
    },

    // ---------- 段集合 ----------
    _bitsFromSegNames(names) {
        const buf = new Uint8Array(48);
        for (const n of names) {
            const y = this.state.seg2bit[n];
            if (y === undefined || y >= 384) continue;
            buf[y >> 3] |= (1 << (y & 7));
        }
        return buf;
    },

    _segNamesFromBits(buf) {
        const out = new Set();
        for (const [name, y] of Object.entries(this.state.seg2bit)) {
            if (y >= 384) continue;
            const b = y >> 3;
            if (b >= buf.length) continue;
            if ((buf[b] >> (y & 7)) & 1) out.add(name);
        }
        return out;
    },

    // 组件状态 -> 段名集合（复用既有语义：Line/Icon/Selector/Group）
    // pageState 支持两种形态：
    //   {compId: 'SHOW'}                                    (旧)
    //   [{comp:'top_line', state:'SHOW', text:'---'}, ...]  (ui_pages.json 的 loads)
    _litFromState(pageState) {
        const lit = new Set();
        const comps = this.state.components;
        let items = [];
        if (Array.isArray(pageState)) {
            items = pageState.map(x => ({ id: x.comp, state: x.state, text: x.text, bind: x.bind }));
        } else {
            items = Object.entries(pageState || {}).map(([k, v]) => ({ id: k, state: v, text: '' }));
        }
        for (const it of items) {
            const realId = this._resolveCompId(it.id);
            const c = comps[realId];
            if (!c) continue;
            // ★ 参数源绑定（参考固件 ui_src.c 的 LOADS.bind 机制）：
            //   bind='P_CHARGING' 时，组件亮灭由参数决定，不看 loads 里的 state。
            //   这样充电只影响闪电，不跳页、不打断操作。
            if (it.bind === 'P_CHARGING') {
                const on = !!this.state.charging;
                if (!on) continue;                    // 没充电：不点亮
                this._segsOfComponent(c, 'SHOW').forEach(s => lit.add(s));
                continue;
            }
            // ★ 充电电池绑定（关机页用）：只在充电时显示，档位=当前动画档
            if (it.bind === 'P_CHARGING_BATT') {
                if (!this.state.charging) continue;   // D-3：关机未充电全灭
                const lv = this.state.chargeBatt
                    ?? (typeof this.state.pBattery === 'number' ? this.state.pBattery : 3);
                this._segsOfComponent(c, lv).forEach(s => lit.add(s));
                continue;
            }
            // ★ 充电电池动画：sel_battery 在充电中按 chargeBatt 档位显示
            if ((it.id === 'sel_battery' || it.comp === 'sel_battery') && this.state.charging && this.state.chargeBatt) {
                this._segsOfComponent(c, this.state.chargeBatt).forEach(s => lit.add(s));
                continue;
            }
            // Line 组件优先用 text（页面给的是具体数字串）
            let stVal = it.state;
            if ((c.type === 'UI_T_LINE' || c.type === 'Line') && it.text !== undefined && it.text !== '') stVal = it.text;
            // ★ Selector 组件 text 当档位（如设置屏 sel_unit text='M' → 显示 M 档）
            //   参考固件 ui_src.c：档位与亮灭是两个维度，text 承载档位。
            if ((c.type === 'UI_T_SELECTOR' || c.type === 'Selector') && it.text && it.text !== '') stVal = it.text;
            // ★ Selector 无档位（SHOW/BLINK）时用运行时参数（参考固件 ui_set_param / P_BATTERY）
            if ((c.type === 'UI_T_SELECTOR' || c.type === 'Selector') && (stVal === 'SHOW' || stVal === 'BLINK')) {
                const rid = this._resolveCompId(it.id || it.comp);
                if (rid === 'sel_battery' && typeof this.state.pBattery === 'number') stVal = this.state.pBattery;
            }
            // ★ slot 渲染：unit='OFF' 表示单位段不亮（校准页无单位语义）
            if ((c.type === 'UI_T_SELECTOR' || c.type === 'Selector') && it.state === 'OFF') stVal = 'OFF';
            const segs = this._segsOfComponent(c, stVal);
            segs.forEach(s => lit.add(s));
        }
        // 归一化：把仍以"元素名"形式出现的项换成段名，保证能转成寄存器位
        const out = new Set();
        for (const s of lit) {
            if (this.state.seg2bit[s] !== undefined) { out.add(s); continue; }
            const m = this.state.elem2seg && this.state.elem2seg[s];
            if (m) out.add(m);
        }
        return out;
    },

    _segsOfComponent(c, stVal) {
        const out = [];
        const push = (arr) => { (arr || []).forEach(x => out.push(x)); };
        const t = c.type;
        if (t === 'UI_T_LINE' || t === 'Line') {
            // 数字行：'888' / '---' / '  1'
            const txt = String(stVal == null ? '' : stVal);
            const digits = c.digits || [];

            // ★ 右对齐：和固件 layout_digits() 一致
            //
            //   固件 jg02374_drv.c:
            //     L->pad = digitCount - L->nd;      ← 左边补空格
            //     ch = L->dg[L.drop + (b - L.pad)]  ← b>=pad 才开始画
            //   所以 "50" 在 3 位屏上占 D5 D6，不是 D4 D5。
            //
            //   仿真原来从 digits[0] 左对齐，双栏比对就报
            //   「左多 4A,4C,4D,4F,4G / 右多 5G,6A..6F」——
            //   那是比对器自己错位，不是固件画错。
            const pad = Math.max(0, digits.length - txt.length);
            for (let i = 0; i < digits.length && i < txt.length; i++) {
                const ch = txt[i];
                const el = digits[pad + i].element;
                if (ch === ' ') continue;
                if (ch === '-') { out.push(this._segOf(el, 'G')); continue; }
                const set = this._digitSegs(ch);
                set.forEach(s => out.push(this._segOf(el, s)));
            }
            return out.filter(Boolean);
        }
        if (t === 'UI_T_ICON' || t === 'Icon') {
            if (stVal === 'SHOW' || stVal === 'BLINK') push(c.elements);
            return out;
        }
        if (t === 'UI_T_SELECTOR' || t === 'Selector') {
            const opts = c.options || [];
            if (stVal === 'OFF') return out;   // ★ OFF = 整个组件不显示（含外框；校准页单位段）
            // state 只表达亮/灭/闪；档位要单独给（'Y' / 'THREE' / 索引）。
            // 页面只写 SHOW 时，用组件默认档（固件也是 defSel 决定上电档）。
            let key = stVal;
            if (key === 'SHOW' || key === 'BLINK' || key === '' || key == null) {
                key = (typeof c.default === 'number') ? c.default : (c.default != null ? c.default : 0);
            }
            const hit = opts.find(o => o.key === key || o.value === key || String(o.value) === String(key));
            // 用 frame 补充固定段（如 T1），任何档位都显示（与档位无关的常亮段）
            //   参考 oled1312 E_BATTERY_*（本屏 S20 不存在，故保留通用逻辑）
            if (stVal !== 'OFF') push(c.frame);
            if (hit) push(hit.elements);
            return out;
        }
        if (t === 'UI_T_GROUP' || t === 'Group') {
            (c.members || []).forEach(m => {
                const mc = this.state.components[m];
                if (mc) this._segsOfComponent(mc, stVal).forEach(x => out.push(x));
            });
            return out;
        }
        push(c.elements);
        return out;
    },

    _digitSegs(ch) {
        const M = { '0': 'ABCDEF', '1': 'BC', '2': 'ABDEG', '3': 'ABCDG', '4': 'BCFG',
                    '5': 'ACDFG', '6': 'ACDEFG', '7': 'ABC', '8': 'ABCDEFG', '9': 'ABCDFG',
                    '-': 'G', ' ': '',
                    // 设置页 SEt 需要（与 lcd_component_editor.js 字模一致）
                    'S': 'AFGCD', 's': 'AFGCD', 'E': 'ADEFG', 't': 'FEDG',
                    'A': 'ABCEFG', 'b': 'CDEFG', 'C': 'ADEF', 'd': 'BCDEG',
                    'F': 'AEFG', 'H': 'BCEFG', 'L': 'DEF', 'N': 'ABCEF',
                    'o': 'CDEG', 'U': 'BCDEF', 'P': 'ABEFG', 'i': 'C', 'u': 'CDEG',
                    'r': 'EG', 'g': 'ABCDEG', 'I': 'BC', 'y': 'BCDFG' };
        return (M[ch] || '').split('').filter(Boolean);
    },

    // 元素语义名 + 笔画 -> 段名（如 D1 + A -> 1A；ball + '' -> S1）
    _segOf(elemName, stroke) {
        const segs = this.state.segments;
        if (!stroke) {
            // 图标：组件 elements 存的是【元素语义名】(reticle/arrow_bp)，
            // 而 48B 缓冲只认【段名】(S9/S2)，必须转换，否则转位时丢失。
            if (segs[elemName]) return elemName;
            const mapped = this.state.elem2seg && this.state.elem2seg[elemName];
            if (mapped) return mapped;
            return elemName;
        }
        // 数字：需要 元素 -> 数字编号 映射
        const map = this._elemDigitMap();
        const num = map[elemName];
        if (num) {
            const cand = num + stroke;
            if (segs[cand]) return cand;
        }
        return null;
    },

    _elemDigitMap() {
        if (this._digitMapCache) return this._digitMapCache;
        const m = {};
        const comps = this.state.components;
        // Line 组件的 digits 顺序 = 数字编号
        for (const c of Object.values(comps)) {
            // 兼容固件枚举名 UI_T_LINE 与旧名 Line
            if (c.type !== 'UI_T_LINE' && c.type !== 'Line') continue;
            (c.digits || []).forEach(d => {
                const mm = /^D(\d+)$/.exec(d.element || '');
                if (mm) {
                    // D1..D3 -> 1..3 ; D4..D6 -> 4..6 ; D7..D8 -> 7..8
                    const n = parseInt(mm[1], 10);
                    m[d.element] = String(n);
                }
            });
        }
        this._digitMapCache = m;
        return m;
    },

    // ---------- 渲染 ----------
    _renderInto(svgEl, litSet, blink = new Set()) {
        if (!svgEl) return;
        const st = this.state;
        const c = st.glassCircle || { cx: 650, cy: 650, r: 630 };
        // 亮度 0-3 视觉差异（spec.p3_setting.brightness: 0=黑色屏不亮）
        const lv = typeof st.brightness === 'number' ? st.brightness : 3;
        const bg = ['#000000', '#1c1c1c', '#3a3a3a', '#ffffff'][lv] || '#ffffff';
        const litColor = ['#1a1a1a', '#3a3a3a', '#6a6a6a', '#111111'][lv] || '#111111';
        const dimColor = ['#0a0a0a', '#181818', '#2a2a2a', '#f0f0f0'][lv] || '#f0f0f0';
        let html = `<rect x="0" y="0" width="${st.vb}" height="${st.vb}" fill="${bg}"/>`;
        html += `<circle cx="${c.cx}" cy="${c.cy}" r="${c.r}" fill="none" stroke="#bbb" stroke-width="2"/>`;
        for (const [name, d] of Object.entries(st.segPath)) {
            if (litSet.has(name)) continue;
            html += `<path d="${d}" fill="${dimColor}"/>`;
        }
        for (const name of litSet) {
            if (!st.segPath[name]) continue;
            html += `<path d="${st.segPath[name]}" fill="${blink.has(name) ? '#2684ff' : litColor}"/>`;
        }
        // 组件框：把 components_v3 的 bbox（画布像素坐标）画到玻璃坐标系上
        if (svgEl.id === 'sd-stage-left' && this._bboxOn) {
            html += this._bboxOverlay();
        }
        svgEl.innerHTML = html;
    },

    // 画布像素坐标 -> 玻璃 mm -> SVG。需要 project 的 imageWidth/Height 与玻璃圆。
    _bboxOverlay() {
        const st = this.state;
        const comps = st.components || {};
        const items = Array.isArray(this._lastPageState)
            ? this._lastPageState : [];
        const used = new Set();
        for (const it of items) used.add(this._resolveCompId(it.comp));
        if (!used.size) return '';
        let out = '';
        const imgW = st.imgW || 2400, imgH = st.imgH || 2400;
        const g = (st.screen && st.screen.panel && st.screen.panel.glass) || null;
        if (!g) return '';
        // 画布像素 -> mm：屏可视区 13mm 对应 2400px（按 screen.panel.va_mm）
        const va = (st.screen.panel.va_mm) || [13, 13];
        const mmPerPxX = va[0] / imgW;
        const mmPerPxY = va[1] / imgH;
        const gx0 = g.cx - g.r, gy0 = g.cy - g.r;
        const VB = st.vb, PAD = st.pad, SCALE = st.scale;
        const tx = (mmx) => PAD + (mmx - gx0) * SCALE;
        const ty = (mmy) => VB - PAD - (mmy - gy0) * SCALE;
        for (const cid of used) {
            const c = comps[cid];
            if (!c || !c.bbox) continue;
            const b = c.bbox;
            // 像素 -> mm（原点在可视区左上，y 向下 -> 玻璃 y 向上）
            const x0 = gx0 + b.x * mmPerPxX;
            const x1 = gx0 + (b.x + b.w) * mmPerPxX;
            const yTop = gy0 + (imgH - b.y) * mmPerPxY;
            const yBot = gy0 + (imgH - (b.y + b.h)) * mmPerPxY;
            const sx = tx(x0), sy = ty(yTop);
            const w = tx(x1) - sx, h = ty(yBot) - sy;
            out += `<rect x="${sx.toFixed(1)}" y="${sy.toFixed(1)}" width="${w.toFixed(1)}" height="${h.toFixed(1)}" ` +
                   `fill="none" stroke="#2f81f7" stroke-width="1.5" stroke-dasharray="5 3" opacity="0.85"/>`;
            out += `<text x="${(sx + 3).toFixed(1)}" y="${(sy + 13).toFixed(1)}" ` +
                   `font-size="13" fill="#2f81f7" opacity="0.9">${cid}</text>`;
        }
        return out;
    },

    showScreen(i) {
        const st = this.state;
        const list = st.pages || [];
        if (!list.length) {
            st.idx = 0;
            this._renderInto(document.getElementById('sd-stage-left'), new Set());
            this._renderInto(document.getElementById('sd-stage-right'), new Set());
            return;
        }
        if (i !== st.idx) st.fwOverride = null;
        st.idx = Math.max(0, Math.min(list.length - 1, i));
        const pg = list[st.idx];
        const pageState = pg.loads || pg.init || pg.state || {};

        // ★ 结果态用注入的距离替换占位符（测距组回报，不是写死 888）
        const withMeas = this._applyMeas(pageState, pg.id);
        const lit = this._litFromState(withMeas);
        this._lastPageState = withMeas;
        const blink=this._litFromState(Array.isArray(pageState)?pageState.filter(x=>x.state==='BLINK'):{});
        this._renderInto(document.getElementById('sd-stage-left'), lit, blink);

        const buf = st.fwOverride || new Uint8Array(48);
        const fwSet = this._segNamesFromBits(buf);
        this._renderInto(document.getElementById('sd-stage-right'), fwSet);
        if(st.fwOverride) this._updateCompare(lit, fwSet, buf); else { const c=document.getElementById('sd-cmp'); c.className='sd-cmp'; c.textContent='等待当前状态的寄存器帧 · 未比对'; }

        const nm = document.getElementById('sd-scr-name');
        if (nm) nm.textContent = `L${pg.level ?? 0} · ${pg.source?.section || ""} ›  ${pg.name || pg.id || ''}`;
        document.querySelectorAll('.sd-scr').forEach(el => {
            el.classList.toggle('on', el.dataset.i === String(st.idx));
        });
        this._renderBackBtn(pg);
        const pv = document.getElementById('sd-prev'), nx = document.getElementById('sd-next');
        if (pv) pv.disabled = st.idx === 0;
        if (nx) nx.disabled = st.idx === list.length - 1;
        this._renderActions(pg);
        this._renderSpec(pg);
    },

    // 运行时参数叠加：测距距离（结果态）+ 设置项当前值（单位/亮度）
    //   产品定义：屏上显示的是运行时参数，不是页面里写死的占位值。
    //   单位设置屏显示当前单位（Y 或 M），亮度设置屏显示当前亮度值。
    _applyMeas(pageState, pageId) {
        let out = pageState;
        const pid = String(pageId || '');
        // ---- 设置屏：单位/亮度用运行时参数 ----
        const cur = this.state.simState;
        if (cur === 'set_unit_y' || cur === 'set_unit_m') {
            const unit = cur === 'set_unit_m' ? 'M' : 'Y';
            out = (Array.isArray(out) ? out : []).map(x => Object.assign({}, x));
            for (const it of out) {
                if (it.comp === 'sel_unit') { it.text = unit; it.state = 'SHOW'; }
                if (it.comp === 'line_top') { it.text = 'SEt'; }
            }
        } else if (cur && cur.startsWith('set_br_')) {
            const lv = cur.slice('set_br_'.length);   // 0..3
            out = (Array.isArray(out) ? out : []).map(x => Object.assign({}, x));
            for (const it of out) {
                if (it.comp === 'line_top') { it.text = 'SEt'; }
                if (it.comp === 'line_bot') { it.text = lv; }
            }
        }
        /* ============================================================
         * 测距组结果注入（按屏分派）
         *
         * 用户 2026-12-09：「测试用例测距组直接输入结果仿真不行吗」
         *              「我咋没看到仿真的距离的输入测距组的输入值呢」
         *
         * ========== 三屏显示哪个值 ==========
         *
         *   ball_display   下排 = 球距（示例 50）
         *   pin_display    下排 = 旗距（示例 120）
         *   ball_to_pin    上排 = 两点距（示例 135），下排清空
         *
         * 注意 Mode2 的球/旗是两次独立测量，不是 Mode1 的「上排直线/下排坡度」，
         * 所以这里按 pageId 分派，不能一股脑塞 line_top。
         * ============================================================ */
        const m = this.state.meas;
        if (!m) return out;

        out = (Array.isArray(out) ? out : []).map(x => Object.assign({}, x));

        // 测距失败：下排清空，只留图标（P4-2 不显示读数）
        if (m.ok === false) {
            for (const it of out) {
                if (it.comp === 'line_top') it.text = '---';
                if (it.comp === 'line_bot') it.text = '';
            }
            return out;
        }

        const fmt = (v) => this._fmtDistance(v);
        const setBot = (v) => {
            for (const it of out) if (it.comp === 'line_bot') it.text = fmt(v);
        };
        const setTop = (v) => {
            for (const it of out) if (it.comp === 'line_top') it.text = fmt(v);
        };
        const clearBot = () => {
            for (const it of out) if (it.comp === 'line_bot') it.text = '';
        };

        if (pid === 'm2_ball_display') {
            setBot(m.distance);
        } else if (pid === 'm2_pin_display') {
            setBot(m.pin != null ? m.pin : m.distance);
        } else if (pid === 'm2_ball_to_pin') {
            setTop(m.twoPt != null ? m.twoPt : m.distance);
            clearBot();
        } else if (pid === 'm2_pin_ready' || pid === 'm2_pin_measuring') {
            setBot(m.distance);          /* 下排保留球距 */
        } else if (/result|display/.test(pid)) {
            setTop(m.distance);
        }

        return out;      /* ★ 必须返回：漏了这行整个函数返回 undefined，左栏全黑 */
    },

    // 把 ui_pages 的 id 映射到 spec 的 screens[].id
    _specKeyOf(pageId) {
        if (!pageId) return '';
        return String(pageId).replace(/^m\d+_/, '');
    },

    _renderSpec(pg) {
        const box = document.getElementById('sd-spec');
        if (!box) return;
        const spec = this.state.spec;
        if (!spec || !spec.screens) {
            box.innerHTML = '<span style="color:var(--text-muted)">无产品定义数据</span>';
            return;
        }
        const key = this._specKeyOf(pg && pg.id);
        const hit = (spec.screens || []).find(s => s.id === key);
        if (!hit) {
            box.innerHTML = '<span style="color:var(--text-muted)">本页在 P6 定义中无对应条目：' +
                            (pg && pg.id) + '</span>';
            return;
        }
        const esc = (s) => String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
        const conf = hit.confidence || '';
        const badgeCls = conf === 'confirmed' ? 'ok' : (conf ? 'warn' : '');
        let h = '';
        h += `<div class="t">${esc(hit.cn || hit.en || '')} <span class="badge ${badgeCls}">${esc(conf || '未标注')}</span></div>`;
        h += `<div><span class="k">原文：</span><span class="v">${esc(hit.content || '')}</span></div>`;
        if (hit.trigger) h += `<div><span class="k">触发：</span><span class="v">${esc(hit.trigger)}</span></div>`;
        if (hit.duration) h += `<div><span class="k">停留：</span><span class="v">${esc(hit.duration)}</span></div>`;
        if (hit.note) h += `<div><span class="k">备注：</span><span class="v">${esc(hit.note)}</span></div>`;
        if (hit.verified) h += `<div><span class="k">核实：</span><span class="v">${esc(hit.verified)}</span></div>`;
        const src = hit.source || {};
        if (src.doc) h += `<div><span class="k">出处：</span><span class="v">${esc(src.doc)} ${esc(src.page || '')}</span></div>`;
        h += `<div style="margin-top:6px"><a href="/01_docs/spec/REVIEW_对照验收.html" target="_blank" ` +
             `style="color:#2f81f7;font-size:11px">打开完整对照验收页 →</a></div>`;
        box.innerHTML = h;
    },

    // ★ 页面编排里的动作/事件回放（此前完全没实现，只是静态翻页）
    // ★ 页面编排里的动作/事件回放（符合产品定义与 ui_pages.json）
    //   on_action: 按键 -> 跳页；on_event: 事件 -> 跳页（按时长自动推进）
    //   按键栏不再写死动作列表，全部由 ui_pages.json 的 on_action 动态生成；
    //   坡度拨码是独立硬件输入（不占按键），guard 边按当前坡度过滤。
    // ★ 真实按键驱动（产品行为模型 ui_behavior.json，与 UNDERSTAND 页同源）
    //   按键栏 = Shot（短/长 0.5s）+ Mode（短/长 2s）+ 坡度 toggle
    //   状态按 keyByState 转移；variants 处理坡度 ON/OFF；autoTransitions 自动超时
    // ★ 真实按键驱动（行为模型 ui_behavior.json）
    //   物理上永远只有 Shot + Mode 两颗键 + 坡度拨码。
    //   长短按靠按住时长区分：按住 <300ms 松手=短按；按住 ≥门限=长按。
    //   门限来自 ui_page.h 常量：Shot 长按 0.5s（进 Pin Seek）；Mode 长按 2s（进设置）。
    _renderActions(pg) {
        const box = document.getElementById('sd-actions');
        if (!box) return;
        box.innerHTML = '';
        const cur = this.state.simState || 'power_off';
        const slope = this.state.simSlope;
        const kb = this.state.behavior && this.state.behavior.keyByState;
        const makeKey = (label, press, release, longMs) => {
            const b = document.createElement('button');
            b.className = 'sd-btn';
            b.textContent = label;
            b.title = label;
            let t = null, longFired = false;
            const clear = () => { if (t) { clearTimeout(t); t = null; } };
            b.onmousedown = () => { longFired = false; clear(); t = setTimeout(() => { longFired = true; press(true); }, longMs); };
            b.onmouseup = () => { clear(); if (!longFired) release(); };
            b.onmouseleave = clear;
            b.ontouchstart = (e) => { e.preventDefault(); b.onmousedown(); };
            b.ontouchend = (e) => { e.preventDefault(); b.onmouseup(); };
            box.appendChild(b);
        };
        // Shot 键：短按=测距/开机/锁定，长按0.5s=Pin Seek
        makeKey('Shot ' + (cur === 'power_off' ? '开机' : '短按/长按0.5s'),
                () => this._simPress('shot.long'),
                () => this._simPress('shot.short'), 500);
        // Mode 键：短按=切模式/设置项，长按2s=进设置/保存
        makeKey('Mode ' + (cur === 'power_off' ? '(关机无操作)' : '短按/长按2s'),
                () => this._simPress('mode.long'),
                () => this._simPress('mode.short'), 2000);
        // 校准：模拟组合键「SHOT 按住 + 2 秒内 MODE 短按 3 次」（D-1 条款）
        const inCal = String(cur).startsWith('cal_');
        const cal = document.createElement('button');
        cal.className = 'sd-btn' + (inCal ? ' primary' : '');
        cal.textContent = inCal ? '🔧 校准中' : '🔧 校准';
        cal.title = '组合键：SHOT 按住 + MODE 三连 → 进校准；MODE 长按2s → 退出（D-1）';
        cal.onclick = () => this._simCal(inCal);
        box.appendChild(cal);

        // 充电：插入/拔出充电器（P1-7 + p2_charge，硬件事件不是按键）
        const chgOn = !!this.state.charging;
        const chg = document.createElement('button');
        chg.className = 'sd-btn' + (chgOn ? ' primary' : '');
        chg.textContent = chgOn ? '⚡ 充电中' : '⚡ 充电';
        chg.title = '参数 P_CHARGING：只影响闪电图标，不打断操作、不跳页（p2_charge）';
        chg.onclick = () => this._simCharge(!chgOn);
        box.appendChild(chg);

        // 坡度拨码：独立硬件输入，不是按键
        const sk = document.createElement('button');
        sk.className = 'sd-btn' + (slope ? ' primary' : '');
        sk.textContent = 'Slope ' + (slope ? 'ON' : 'OFF');
        sk.title = '坡度拨码：ON=坡度距离+百分比；OFF=不显示';
        sk.onclick = () => this._simPress('slope.toggle');
        box.appendChild(sk);
        // 状态显示
        const meta = this.state.behavior && this.state.behavior.stateMeta && this.state.behavior.stateMeta[cur];
        const name = meta && meta.name ? (' · ' + meta.name) : '';
        const st = document.getElementById('sd-sim-state');
        if (st) st.textContent = (cur === 'power_off' ? '关机' : cur) + name;
    },

    // 行为模型按键：keyByState 转移 + variants 坡度 + autoTransitions 超时
    _simPress(key) {
        const b = this.state.behavior;
        if (!b) return;
        const cur0 = this.state.simState || 'power_off';
        // ★ 校准菜单换项：MODE 短按 = phase+1（自环态，tag/hint 动态变，参考固件 phase_set）
        if (cur0 === 'cal_menu' && key === 'mode.short') { this._calMenuNext(); return; }
        // ★ 校准菜单进项：SHOT 短按按 phase 路由（参考固件 page_goto(PAGE_ID[phase])）
        //   phase 0..4 → cal_c0..cal_c4；phase 5（C5 走人）→ 直接退出整个校准
        if (cur0 === 'cal_menu' && key === 'shot.short') {
            const ph = ((this.state.calPhase || 0) % 6);
            this.state.simState = (ph === 5) ? 'm1_ready' : ('cal_c' + ph);
            this._simRender();
            return;
        }
        // ★ C0 调光轴：SHOT=+1 档 / MODE=-1 档（电压值变化，状态自环）
        if (cur0 === 'cal_c0') {
            const v = this.state.calC0mV || 128;
            if (key === 'shot.short')      this.state.calC0mV = Math.min(56, v + 1);
            else if (key === 'mode.short') this.state.calC0mV = Math.max(0, v - 1);
            else { /* 其他键走原逻辑 */ }
        }
        const cur = cur0;
        const slope = this.state.simSlope;
        if (key === 'slope.toggle') {
            this.state.simSlope = !slope;
            // m1 变体在 variants 里：切坡度时把当前 m1 状态重映射到 off/on 变体
            const vmap = b.variants || {};
            const curId = this.state.simState;
            for (const base of Object.keys(vmap)) {
                const v = vmap[base];
                if (v.slopeOn === curId) { this.state.simState = v.slopeOff; break; }
                if (v.slopeOff === curId) { this.state.simState = v.slopeOn; break; }
            }
            this._simRender();
            return;
        }
        // m1_off_* 复用 m1_* 的按键行（坡度只影响显示变体，不影响按键语义）
        let rowKey = cur;
        if (cur.indexOf('m1_off_') === 0) rowKey = cur.replace('m1_off_', 'm1_');
        const row = b.keyByState[rowKey];
        if (!row) return;
        let dst = row[key];
        if (!dst || dst === '-') return;
        const v = b.variants && b.variants[dst];
        if (v) dst = slope ? v.slopeOn : v.slopeOff;
        this.state.simState = dst;
        this._simRender();
    },

    // ===== 事件注入接口（⑦ 比对前提，对齐 ui_evt.json）=====
    //   injectEvents([{mask:'EV_MODE_SHORT'},...]) → 逐条驱动，记录 trace
    //   仿真只吃事件，不许直接指定亮哪段
    injectEvents(evts) {
        if (!Array.isArray(evts)) return { ok: false, error: '需要事件数组' };
        const trace = [];
        for (let i = 0; i < evts.length; i++) {
            const e = evts[i] || {};
            const before = { state: this.state.simState, charging: !!this.state.charging };
            // 事件名 → 仿真动作
            const mask = String(e.mask || '').replace(/^UI_EV_/, '');
            if (mask === 'SHOT_SHORT')      this._simPress('shot.short');
            else if (mask === 'SHOT_LONG')  this._simPress('shot.long');
            else if (mask === 'MODE_SHORT') this._simPress('mode.short');
            else if (mask === 'MODE_LONG')  this._simPress('mode.long');
            else if (mask === 'CAL_ENTER')  this._simCal(false);
            else if (mask === 'COMBO_EXIT') this._simCal(true);
            else if (mask === 'DIP_SHORT')  this._simPress('slope.toggle');
            else if (mask === 'CHARGE_IN')  this._simCharge(true);
            else if (mask === 'CHARGE_OUT') this._simCharge(false);
            else if (mask === 'MEAS_OK')    this._simMeasOk(e);
            else if (mask === 'MEAS_FAIL')  this._simMeasFail(e);
            else if (mask === 'FLAG_LOCK')  this._simMeasOk(e);
            // 参数源字段（与事件同拍生效）
            if (typeof e.charging === 'boolean') this.state.charging = e.charging;
            if (typeof e.slope === 'boolean')    this.state.simSlope = e.slope;
            this._simRender();
            const after = { state: this.state.simState, charging: !!this.state.charging };
            const lit = this._litFromState(this._currentLoads());
            trace.push({
                tick: e.tick != null ? e.tick : i,
                mask: e.mask || '',
                from: before.state, to: after.state,
                hitLayer: this._fgOf(after.state),
                action: before.state === after.state ? 'stay' : 'goto',
                charging: after.charging,
                litCount: lit.size,
                segs: [...lit].sort(),   // ★ 逐段明细（⑦ 逐拍比对需要）
                buf: Array.from(this._bitsFromSegNames([...lit]) || new Uint8Array(48)),
            });
        }
        this._lastTrace = trace;
        return { ok: true, trace, count: trace.length };
    },

    // ===== 测距组回报（注入距离，不是写死 888）=====
    //   产品定义要求屏上显示的是测距组返回的实际距离，
    //   仿真必须能注入 {distance, slopeDist, slopePct} 才能验「显示预期」。
    _simMeasOk(e) {
        const st = this.state;
        st.meas = {
            distance: (e && e.distance != null) ? Number(e.distance) : 123,
            slopeDist: (e && e.slopeDist != null) ? Number(e.slopeDist) : null,
            slopePct: (e && e.slopePct != null) ? Number(e.slopePct) : null,
        };
        // 当前态 → 结果态（按 behavior 的 autoTransitions 或命名约定）
        const cur = st.simState;
        const map = {
            'm1_measuring': 'm1_result', 'm1_off_measuring': 'm1_off_result',
            'ball_measuring': 'ball_display', 'pin_measuring': 'pin_display',
            'pinseek': 'm1_result',
        };
        if (map[cur]) { st.simState = map[cur]; this._simRender(); }
    },

    _simMeasFail() {
        const cur = this.state.simState;
        const map = { 'm1_measuring': 'm1_ready', 'm1_off_measuring': 'm1_off_ready',
                      'ball_measuring': 'ball_ready', 'pin_measuring': 'pin_ready' };
        if (map[cur]) { this.state.simState = map[cur]; this._simRender(); }
    },

    // 把注入的距离格式化成屏上文本（顶/底/坡度%）
    _fmtDistance(v) {
        if (v == null) return '';
        const n = Math.round(Number(v));
        return String(Math.min(999, Math.max(0, n))).padStart(3, ' ');
    },

    // 状态 → 层级（对齐 ui_layers.json 的 L0/L1/L2/L3 四层）
    //
    // ★ 2026-12-09 层级定案（D-5）：以前这里是 fg/prio 四层并列
    //   （FG_CAL / FG_SETTING / FG_OFF / FG_MODE），设置与模式是并列层——错的。
    //   现在是：
    //     L1 系统状态：FG_OFF 关机 / FG_BOOT 开机 / FG_CAL 校准（= 后台）
    //     L2 前台    ：WORK_SUB_SET 设置 / WORK_SUB_MODE 模式（互斥，设置优先）
    //     L3 模式    ：L3_MODE1 / L3_MODE2
    _fgOf(state) {
        const s = String(state || '');
        // L1 校准（= 后台）
        if (s.startsWith('cal_')) return { fg: 'FG_CAL', l2: null, l3: null, prio: 0 };
        // L1 关机
        if (s === 'power_off')    return { fg: 'FG_OFF', l2: null, l3: null, prio: 2 };
        // L2 设置（优先，与模式互斥）
        if (s.startsWith('set_')) return { fg: 'FG_BOOT', l2: 'WORK_SUB_SET', l3: null, prio: 1 };
        // L2 模式 → L3
        if (s.startsWith('m2_') || s === 'ball_ready' || s === 'ball_measuring'
            || s === 'ball_display' || s === 'pin_ready' || s === 'pin_measuring'
            || s === 'pin_display' || s === 'ball_to_pin' || s === 'mode_display') {
            return { fg: 'FG_BOOT', l2: 'WORK_SUB_MODE', l3: 'L3_MODE2', prio: 1 };
        }
        // 其余（m1_* / power_on_*）都算开机 + 模式 Mode1
        return { fg: 'FG_BOOT', l2: 'WORK_SUB_MODE', l3: 'L3_MODE1', prio: 1 };
    },

    // 当前状态的 loads（供 trace 统计点亮段数）
    _currentLoads() {
        const pg = (this.state.pages || []).find(p => p.id === this.state.simState);
        if (pg) return pg.loads || [];
        const slot = (this.state.behavior && this.state.behavior.slotByState || {})[this.state.simState];
        return slot ? Object.entries(slot).map(([comp, state]) => ({ comp, state })) : [];
    },

    // 导出 trace（JSONL，供 ⑦ 与固件逐拍比对）
    exportTrace() {
        const t = this._lastTrace || [];
        return t.map(x => JSON.stringify(x)).join('\n');
    },

    // ===== 统一验证接口（⑥⑦ 对接，2026-12-09）=====
    //   setParams({pBattery, pBrightness, charging, slope, calC0mV, calPhase})
    //     参数源统一入口——所有"非按键驱动的显示状态"都从这里改
    setParams(kv) {
        if (!kv || typeof kv !== 'object') return { ok: false, error: '需要参数对象' };
        const st = this.state;
        const touched = [];
        if (kv.pBattery != null)     { st.pBattery = Math.max(0, Math.min(3, Number(kv.pBattery)|0)); touched.push('pBattery'); }
        if (kv.pBrightness != null)  { st.brightness = Math.max(0, Math.min(3, Number(kv.pBrightness)|0)); touched.push('pBrightness'); }
        if (typeof kv.charging === 'boolean') { this._simCharge(kv.charging); touched.push('charging'); }
        if (typeof kv.slope === 'boolean')    { st.simSlope = kv.slope; touched.push('slope'); }
        if (kv.calC0mV != null)      { st.calC0mV = Math.max(0, Math.min(56, Number(kv.calC0mV)|0)); touched.push('calC0mV'); }
        if (kv.calPhase != null)     { st.calPhase = Math.max(0, Math.min(5, Number(kv.calPhase)|0)); touched.push('calPhase'); }
        if (kv.calValues && typeof kv.calValues === 'object') {
            // 六项校准显示值（对应 k3 Modbus 0x2020..0x202B 上位机写入）
            Object.assign(st, st.calValues || {}, kv.calValues);
            st.calValues = Object.assign(st.calValues || {}, kv.calValues);
            touched.push('calValues');
        }
        if (touched.length) this._simRender();
        return { ok: true, touched, state: this.state.simState };
    },

    //   getFrame() 当前帧三视图：亮段集合 + 48B 缓冲 + BLINK 集——⑦ 逐拍比对的唯一读出口
    getFrame() {
        const lit = [...this._litFromState(this._currentLoads())].sort();
        const buf = this._bitsFromSegNames(lit);
        const blink = [];
        const b = this.state.behavior || {};
        const slot = (b.slotByState || {})[this.state.simState];
        if (slot) for (const [k, v] of Object.entries(slot)) if (v === 'BLINK') blink.push(k);
        const pg = (this.state.pages || []).find(p => p.id === this.state.simState);
        if (pg) for (const it of (pg.loads || [])) if (it.state === 'BLINK') blink.push(it.comp);
        return {
            state: this.state.simState,
            fg: this._fgOf(this.state.simState),
            segs: lit, segCount: lit.length,
            buf: Array.from(buf || new Uint8Array(48)),
            blink, phase: this.state.calPhase || 0,
            charging: !!this.state.charging, slope: !!this.state.simSlope,
            pBattery: this.state.pBattery,
        };
    },

    // 校准菜单换项：MODE 短按 phase+1（C5 回 C0），参考固件 phase_set((phase+1)%6)
    _calMenuNext() {
        this.state.calPhase = (((this.state.calPhase || 0) + 1) % 6);
        this._simRender();
    },

    // 校准：组合键入口（D-1：SHOT 按住 + 2 秒内 MODE 三连）
    //   校准是独立前台层（P0），进入后 own 独占 MODE/SHOT，其他层收不到
    _simCal(enter) {
        if (enter) {
            this.state.simState = 'm1_ready';   // 退出回校准前工作页
        } else {
            this.state.simState = 'cal_menu';   // 进入校准菜单（2026-12-09 六项裁决）
            this.state.calPhase = 0;            // 从 C0 开始（参考固件首次进入从 C0）
        }
        this._simRender();
    },

    // 充电：参数源 P_CHARGING 开关（p2_charge）
    //   参照参考固件 ui_src.c：充电不是页面状态，是参数源；
    //   各页 LOADS 里 ico_bolt 绑定 P_CHARGING，只影响闪电，不打断操作、不跳页。
    _simCharge(on) {
        this.state.charging = !!on;
        // ★ 充电电池动画（P1-8 + D-2）：充电中电量格 EMPTY→ONE→TWO→THREE 循环，1 档/秒；
        //   拔出即停，回到当前真实电量。闪电 S12 与电池动画并存。
        if (on) {
            if (!this._chargeAnimFrom) this._chargeAnimFrom = this.state.simSlope ? 'THREE' : 'THREE';
            this._chargeLevel = 0;
            this._chargeAnimTimer = setInterval(() => {
                const seq = ['EMPTY', 'ONE', 'TWO', 'THREE'];
                this._chargeLevel = ((this._chargeLevel || 0) + 1) % 4;
                this.state.chargeBatt = seq[this._chargeLevel];
                this._simRender();
            }, 1000);
            this.state.chargeBatt = 'EMPTY';
        } else {
            if (this._chargeAnimTimer) { clearInterval(this._chargeAnimTimer); this._chargeAnimTimer = null; }
            this.state.chargeBatt = null;   // 回到真实电量（pBattery）
        }
        this._simRender();
    },

    // 自动超时：autoTransitions + @any_measure/@any_setting
    //
    // ========== 2026-12-09 D-6：Mode2 不是演示动画 ==========
    //   用户裁决「现在不是演示动画啊 不应该又2s 推进 测距有结果就推进啊」
    //           「就计算的时候停留1s 为了让看第二次的结果」
    //
    //   所以这里【不再有 mode_display 的 2000ms 硬编码】——
    //   那一行是演示节奏，真机上会让用户等 2 秒才看到下一屏，像卡住。
    //   现在 Mode2 的推进全部来自：
    //     · 按键（ui_pages.json 的 on_action）
    //     · 测距结果（ui_pages.json 的 on_event: MEAS_OK / MEAS_FAIL）
    //     · 唯一的时间停留 pin_display → ball_to_pin 1000ms（在 autoTransitions 里）
    //
    //   注意：m1_result / m1_off_result 的 3 秒返回仍保留——那是手册 §04
    //   明确写的「3 秒后返回待测距界面」，属于结果展示停留，不是演示动画。
    _simSchedule() {
        if (this._simTimer) clearTimeout(this._simTimer);
        const b = this.state.behavior;
        if (!b || !b.autoTransitions) return;
        const cur = this.state.simState || 'power_off';
        const isSetting = cur.indexOf('set_') === 0;
        // @any_measure 只覆盖正在测量的状态（产品定义 P2-4：8 秒无操作自动关机）
        const measuringStates = ['m1_measuring','m1_off_measuring','ball_measuring','pin_measuring','pinseek'];
        const isMeasure = measuringStates.indexOf(cur) >= 0;
        let delay = 0, to = null;
        // 仅保留手册明确写死的两处结果停留（P4「3 秒后返回待测距界面」）
        //   m1_result / m1_off_result 3s -> 就绪
        //   m1_off_measuring 700ms -> m1_off_result（坡度 OFF 与 ON 同节奏）
        // Mode2 的任何自动跳转都不在这里写死，全部走 autoTransitions（D-6）。
        if (cur === 'm1_result') { delay = 3000; to = 'm1_ready'; }
        else if (cur === 'm1_off_result') { delay = 3000; to = 'm1_off_ready'; }
        else if (cur === 'm1_off_measuring') { delay = 700; to = 'm1_off_result'; }
        for (const a of b.autoTransitions) {
            if (delay) break;
            if (a.from === cur) { delay = a.afterMs; to = a.to; break; }
            if (a.from === '@any_setting' && isSetting) { delay = a.afterMs; to = a.to; }
            if (a.from === '@any_measure' && isMeasure && !isSetting) { delay = a.afterMs; to = a.to; }
        }
        if (delay && to) {
            this._simTimer = setTimeout(() => {
                if (this.state.simState !== cur) return;
                this.state.simState = to;
                this._simRender();
            }, delay);
        }
    },

    // 行为状态 -> 左栏渲染：优先找 ui_pages 匹配页，找不到用 slotByState
    _simRender() {
        const cur = this.state.simState;
        const b = this.state.behavior;
        if (!b) return;
        this._simSchedule();
        // 映射到 ui_pages 页：★ 精确 id 匹配优先，name 模糊匹配只作兜底
        //   （之前 name 先匹配导致 m1_ready 抢到 m2_ball_ready——两个页 name 都含「就绪屏」，
        //    这就是"跳转乱象"的根源）
        const list = this.state.pages || [];
        const meta = b.stateMeta && b.stateMeta[cur];
        let pg = null, idx = -1;
        // ① 精确 id：simState 直接等于页 id，或加 m1_/m2_ 前缀后相等
        const byId = list.find(p => p.id === cur || p.id === 'm1_'+cur || p.id === 'm2_'+cur);
        if (byId) { idx = list.indexOf(byId); pg = byId; }
        // ② stateMeta 里登记了页 id（clause 关联时同步登记 pageId）
        if (!pg && meta && meta.pageId) {
            const byMeta = list.find(p => p.id === meta.pageId);
            if (byMeta) { idx = list.indexOf(byMeta); pg = byMeta; }
        }
        // ③ name 模糊兜底：要求 name 完全相等，杜绝「就绪屏」抢错
        if (!pg && meta && meta.name) {
            const byName = list.find(p => (p.name || '') === (meta.name || ''));
            if (byName) { idx = list.indexOf(byName); pg = byName; }
        }
        // 有匹配页：用页 loads 渲染（左栏与 ui_pages 一致）；否则用 PT slotByState
        let slotState = b.slotByState && b.slotByState[cur];
        const lit = new Set();
        const blink = new Set();
        if (pg) {
            this.state.idx = idx;
            this.showScreen(idx);
            return;
        }
        if (slotState) {
            // 直接用槽状态渲染（PT slotByState 是 {slot:state} 形态）
            // ★ 同步 _lastPageState：让 trace/测试与 DOM 读同一来源（校准态等无页面状态）
            // ★ 校准菜单页：tag/hint 随 calPhase 动态变（参考固件 phase_set + v_tag/v_hint）
            if (cur === 'cal_menu') {
                const TAGS = ['C0','C1','C2','C3','C4','C5'];
                const HINTS = ['Ld','APd','d15','ANg','UEr','oUt'];
                const ph = ((this.state.calPhase || 0) % 6 + 6) % 6;
                slotState = Object.assign({}, slotState, {
                    line_top: TAGS[ph],
                    line_bot: HINTS[ph],
                });
                this.state.calPhase = ph;
            }
            // ★ C0 调光轴：电压 mV 实时上屏（SHOT+/MODE- 后重渲染即变）
            if (cur === 'cal_c0') {
                const mv = String(this.state.calC0mV != null ? this.state.calC0mV : 28);
                slotState = Object.assign({}, slotState, { line_top: mv, line_bot: mv });
            }
            this._lastPageState = slotState;
            const lit2 = this._litFromState(slotState);
            lit2.forEach(s => lit.add(s));
            // 找 BLINK 槽
            for (const [k,v] of Object.entries(slotState)) {
                if (v === 'BLINK') {
                    const segs = this._litFromState({[k]:'SHOW'});
                    segs.forEach(s => blink.add(s));
                }
            }
        }
        const left = document.getElementById('sd-stage-left');
        if (left) this._renderInto(left, lit, blink);
        const right = document.getElementById('sd-stage-right');
        if (right) this._renderInto(right, lit, new Set());
        const info = document.getElementById('sd-screen-info');
        if (info) info.textContent = cur + (meta ? ' · ' + meta.name : '');
        const cmp = document.getElementById('sd-cmp');
        if (cmp) cmp.textContent = '行为模型状态：' + cur + '（左栏=PT slotByState）';
    },
    // page_back 语义（照 xuRxuG ui_page.h）：
    //   当前页 level>0 时，返回到 level<当前 的最近一页（子页返回父级）；
    //   level=0 的普通页不返回。
    _backTarget() {
        const list = this.state.pages || [];
        const cur = list[this.state.idx];
        if (!cur) return null;
        const lv = cur.level || 0;
        if (lv <= 0) return null;
        const history = this._trail || [];
        if(lv===2) return history.length ? history[0] : null;
        return history.length ? history[history.length-1] : null;
    },

    _renderBackBtn(pg) {
        const box = document.getElementById('sd-back-wrap');
        if (!box) return;
        const t = this._backTarget();
        if (t === null) { box.innerHTML = ''; return; }
        const list = this.state.pages || [];
        const b = document.createElement('button');
        b.className = 'sd-btn';
        b.textContent = '↩ 返回 ' + (list[t].name || list[t].id);
        b.title = 'level ' + (pg.level || 0) + ' -> level ' + (list[t].level || 0);
        b.onclick = () => { if(pg.level===2) this._trail=[]; else this._trail.pop(); this.showScreen(t); };
        box.innerHTML = '';
        box.appendChild(b);
    },

    _goto(targetId, input) {
        const list = this.state.pages || [];
        if (!targetId) { this._log('该动作无跳转（停留本页）'); return; }
        const i = list.findIndex(x => x.id === targetId);
        if (i < 0) { this._log('跳转目标不存在: ' + targetId); return; }
        this.state.fwOverride = null;   // 跳页后固件缓冲跟随左侧重新生成
        const from=list[this.state.idx]; if(i!==this.state.idx && !(from.level===1 && list[i].level===1)) (this._trail ||= []).push(this.state.idx);
        this.showScreen(i); this._log(from.id+' — '+(input||'事件')+' → '+targetId);
    },

    _log(msg) {
        const el = document.getElementById('sd-screen-info');
        if (el) el.textContent = msg;
    },

    _updateCompare(leftSet, fwSet, buf) {
        const box = document.getElementById('sd-cmp');
        if (!box) return;
        const onlyLeft = [...leftSet].filter(x => !fwSet.has(x)).sort();
        const onlyFw = [...fwSet].filter(x => !leftSet.has(x)).sort();
        const same = !onlyLeft.length && !onlyFw.length;
        let hex = '';
        for (let i = 0; i < buf.length; i++) hex += buf[i].toString(16).padStart(2, '0').toUpperCase() + ' ';
        box.className = 'sd-cmp ' + (same ? 'ok' : 'bad');
        const msg = same
            ? `帧比对一致（非真机验收）（${leftSet.size} 段点亮）  固件位：${hex.trim()}`
            : `FAIL · 左多[${onlyLeft.join(',') || '-'}]  右多[${onlyFw.join(',') || '-'}]  固件位：${hex.trim()}`;
        box.textContent = msg;
        // 单行省略后看不到全文，放 title 里悬停可看（不占布局，不会把按钮挤动）
        box.title = msg;
    },

    applyFwHex(hex) {
        const parts = String(hex).replace(/[,\s]+/g, ' ').trim().split(' ').filter(Boolean);
        const buf = new Uint8Array(48);
        let n = 0;
        for (let i = 0; i < parts.length && i < 48; i++) {
            const v = parseInt(parts[i], 16);
            if (isNaN(v)) continue;
            buf[i] = v; n++;
        }
        if (!n) {
            // 可能是带前缀/时间戳的日志行，交给后端解析
            this.fwParseText(hex);
            return;
        }
        this.state.fwOverride = buf;
        this.showScreen(this.state.idx);
    },

    fwFromLeft() {
        const st = this.state;
        const list = st.pages || [];
        const pg = list[st.idx] || {};
        const lit = this._litFromState(pg.loads || pg.init || pg.state || {});
        const buf = this._bitsFromSegNames(lit);
        st.fwOverride = buf;
        let hex = '';
        for (const b of buf) hex += b.toString(16).padStart(2, '0').toUpperCase() + ' ';
        const inp = document.getElementById('sd-fw-hex');
        if (inp) inp.value = hex.trim();
        this.showScreen(st.idx);
    },

    fwCorrupt() {
        const st = this.state;
        const list = st.pages || [];
        const pg = list[st.idx] || {};
        const lit = this._litFromState(pg.loads || pg.init || pg.state || {});
        const buf = this._bitsFromSegNames(lit);
        let done = false;
        for (let y = 0; y < 384 && !done; y++) {
            const b = y >> 3;
            if (b >= buf.length) break;
            if ((buf[b] >> (y & 7)) & 1) { buf[b] ^= (1 << (y & 7)); done = true; }
        }
        st.fwOverride = buf;
        let hex = '';
        for (const b of buf) hex += b.toString(16).padStart(2, '0').toUpperCase() + ' ';
        const inp = document.getElementById('sd-fw-hex');
        if (inp) inp.value = hex.trim();
        this.showScreen(st.idx);
    },

    // ★ L2 固件实时层：向固件请求 48B 段码缓冲
    async fwReadFromDevice() {
        const dev = this.state.deviceId;
        if (!dev) { this._log('未选择项目'); return; }
        const btn = document.getElementById('sd-fw-read');
        if (btn) { btn.disabled = true; btn.textContent = '⏳ 读取中…'; }
        try {
            const r = await this._call('lcd_reg_read', [dev, 1500, 48]);
            if (!r || !r.success) {
                const hint = (r && r.hint) ? ('\n' + r.hint) : '';
                this._log('读取失败：' + ((r && r.error) || '未知') + hint);
                return;
            }
            this.applyFwHex(r.regHex);
            this._log('已读取固件缓冲 ' + r.bytes + ' 字节');
        } catch (e) {
            this._log('读取异常：' + (e && e.message ? e.message : e));
        } finally {
            if (btn) { btn.disabled = false; btn.textContent = '📡 从固件读取'; }
        }
    },

    // 粘贴的文本可能是日志行，交给后端解析
    async fwParseText(text) {
        try {
            const r = await this._call('lcd_reg_parse', [text]);
            if (r && r.success) { this.applyFwHex(r.regHex); return true; }
            this._log('解析失败：' + ((r && r.error) || '未知'));
            return false;
        } catch (e) {
            this._log('解析异常：' + (e && e.message ? e.message : e));
            return false;
        }
    },

    destroy() {
        this.state.fwOverride = null;
    }
};
