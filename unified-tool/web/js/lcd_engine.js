/**
 * LCD 统一求值引擎（上位机唯一实现）
 * -------------------------------------------------
 * 纯函数、无 DOM、无 jQuery，浏览器与 node 共用。
 *
 * 契约：
 *   输入  slot = { show, state, sel, text, val, bind, disabled }
 *   输出  段号数组 / 48 字节帧
 *
 * 三个视图（仿真器 / 界面编辑预览 / 组件编辑器预览）都只调这里，
 * 任何“配置 → 点亮”的规则只允许在本文件出现一次。
 */
(function (global) {
    'use strict';

    const ST = { OFF: 0, SHOW: 1, BLINK: 2, ALL: 3 };

    /* 七段/11 段字形：与硬件段名字母一致（D8+A → D8A） */
    const GLYPH = {
        '0': 'ABCDEF', '1': 'BC', '2': 'ABDEG', '3': 'ABCDG', '4': 'BCFG',
        '5': 'ACDFG', '6': 'ACDEFG', '7': 'ABC', '8': 'ABCDEFG', '9': 'ABCDFG',
        '-': 'G', ' ': '',
        /* 11 段可显示字母 */
        'A': 'ABCEFG', 'b': 'CDEFG', 'B': 'CDEFG', 'C': 'ADEF', 'c': 'DEG',
        'd': 'BCDEG', 'D': 'BCDEG', 'E': 'ADEFG', 'F': 'AEFG', 'G': 'ACDEF',
        'H': 'BCEFG', 'h': 'CEFG', 'I': 'J', 'J': 'BCD', 'K': 'EFHK',
        'L': 'DEF', 'n': 'CEG', 'N': 'CEG', 'o': 'CDEG', 'O': 'ABCDEF', 'Q': 'ABCDEF', 'R': 'EG',
        'P': 'ABEFG', 'q': 'ABCEFG', 'r': 'EG', 'S': 'ACDFG', 't': 'DEFG',
        'U': 'BCDEF', 'u': 'CDE', 'V': 'CDEF', 'y': 'BCDFG', 'Z': 'ABDE',
        /* 杆号里用到的字母 */
        'W': 'BCEFJK', 'w': 'BCEFJK', 'M': 'ABFH', 'm': 'CEGH',
        'Y': 'BCFJK', 'T': 'AHJ', 'i': 'J', 'l': 'DEF', 'X': 'EFHK'
    };

    const LCDEngine = {
        /* ---------------- 模型 ---------------- */
        /**
         * @param {{components:object, pages:array, params:array, elemSeg:object}} m
         */
        setModel(m) {
            this.m = m || { components: {}, pages: [], params: [], elemSeg: {} };
            return this.m;
        },

        model() { return this.m || this.setModel(null); },

        stCode(n) { return ST[n] !== undefined ? ST[n] : 0; },

        /* "S24/S24-2" → 段号数组；也接受纯元素名 */
        segsOf(name) {
            if (!name) return [];
            const parts = String(name).split('/');
            const real = parts[parts.length - 1].trim();
            const map = this.model().elemSeg || {};
            return map[real] || map[name] || [];
        },

        /* ---------------- 组合档位 ---------------- */
        /* autoStates=true → 行组合 × 箭头组件选项，实时生成，改 club_dir 就自动同步 */
        groupStates(comp) {
            if (comp.autoStates !== true && Array.isArray(comp.states) && comp.states.length) {
                return comp.states;
            }
            const ac = this.model().components[comp.arrow] || { options: [] };
            const opts = ac.options || [];
            const combos = [
                { rows: [0, 0], name: 'NONE' },
                { rows: [1, 0], name: 'ROW1' },
                { rows: [0, 1], name: 'ROW2' },
                { rows: [1, 1], name: 'BOTH' }
            ];
            const out = [];
            combos.forEach(cb => {
                opts.forEach(o => {
                    if (!cb.rows[0] && !cb.rows[1] && o.value !== 0) return;
                    const bar = (cb.rows[0] && cb.rows[1]) ? 3 : (cb.rows[1] ? 2 : (cb.rows[0] ? 1 : 0));
                    out.push({
                        value: out.length, note: cb.name + '_' + o.key,
                        rows: cb.rows.slice(), arrow: o.value, bar
                    });
                });
            });
            return out;
        },

        /* ---------------- 组件 → 条目 ---------------- */
        /**
         * 返回「元素名」或「段号」混合数组（与旧实现一致，便于视图直接用）
         * @param {string} name 组件名
         * @param {object} slot 运行槽
         */
        entriesOf(name, slot, opt) {
            opt = opt || {};
            const m = this.model();
            const c = m.components[name];
            if (!c) return [];
            const s = slot || {};
            const out = [];

            if (c.type === 'Group') {
                const st = this.groupStates(c).find(x => x.value === (s.sel | 0)) || { rows: [0, 0], arrow: 0 };
                (c.rows || []).forEach((r, i) => {
                    if (!st.rows || !st.rows[i]) return;
                    const cc = m.components[r.ref];
                    if (!cc) return;
                    const cs = (this.slots && this.slots[r.ref]) || {};
                    const txt = (cs.text && String(cs.text).trim()) ? cs.text : '88';
                    const child = Object.assign({}, cs, { show: true, state: 1, text: txt });
                    this.entriesOf(r.ref, child, opt).forEach(x => out.push(x));
                });
                const ac = m.components[c.arrow];
                if (ac && st.arrow) {
                    this.entriesOf(c.arrow, { show: true, state: 1, sel: st.arrow }, opt).forEach(x => out.push(x));
                }
                const bc = m.components[c.bar];
                const barSel = (st.bar !== undefined) ? st.bar
                    : ((st.rows && st.rows[0] && st.rows[1]) ? 3 : (st.rows && st.rows[1] ? 2 : (st.rows && st.rows[0] ? 1 : 0)));
                if (bc && barSel) {
                    this.entriesOf(c.bar, { show: true, state: 1, sel: barSel }, opt).forEach(x => out.push(x));
                }
                return out;
            }

            const on = (s.show !== undefined) ? s.show : (s.state > 0);

            if (c.type === 'Icon') {
                if (on) (c.elements || []).forEach(e => out.push(e));
                return out;
            }

            if (c.type === 'Selector') {
                if (!on) return out;
                const idx = (s.sel !== undefined) ? (s.sel | 0)
                    : ((typeof c.default === 'number') ? (c.default | 0) : 0);
                const opts = c.options || [];
                const opt = opts.find(o => o.value === idx) || opts[idx % Math.max(1, opts.length)];
                (c.frame || []).forEach(e => out.push(e));
                if (opt) (opt.elements || []).forEach(e => out.push(e));
                return out;
            }

            if (c.type === 'Line') {
                if (!on) return out;
                if (opt.coarse) {                       /* 粗粒度：只给「位」，不画字形 */
                    (c.digits || []).forEach(d => { if (d.element) out.push(d.element); });
                    return out;
                }
                if (!s.text && s.val === undefined) return out;
                const str = (s.text && s.text.length) ? s.text : String(Math.abs(s.val));
                const digits = (c.digits || []).slice().sort((a, b) => (a.position || 0) - (b.position || 0));
                const hasDot = str.indexOf('.') >= 0;
                const chars = str.replace(/[^0-9A-Za-z\-]/g, '').slice(-digits.length).split('');
                chars.forEach((ch, i) => {
                    const d = digits[digits.length - chars.length + i];
                    if (!d || !d.element) return;
                    const segs = this._glyphSegs7(d.element, ch);
                    segs.forEach(seg => out.push(seg));
                });
                /* 小数点：独立元素（components.json 的 dots），有 '.' 才亮 */
                if (hasDot) {
                    (c.dots || []).forEach(dt => {
                        if (!dt || !dt.element) return;
                        this.segsOf(dt.element).forEach(seg => out.push(seg));
                    });
                }
                return out;
            }
            return out;
        },

        /* 7 段位上的字母近似：固件 FONT7 里 G=0x3D、I=0x06、W=0x3E，
         * 这里用同一组笔画，保证两端点亮的段一模一样 */
        _glyphSegs7(elemName, ch) {
            const map = this.model().elemSeg || {};
            const pick = strokes => {
                const out = [];
                for (const st of strokes) {
                    const arr = map[elemName + st] || map[elemName + '-' + st];
                    if (arr) arr.forEach(x => out.push(x));
                }
                return out;
            };
            /* 先用真字形（11 段位能画 I=J、W=BCEFJK）；这一位没有那几段时，
             * 才退到 7 段近似（I→BC、W→BCDEF、G→ACDEF），与固件 font11/font7 同序 */
            const real = GLYPH[ch] !== undefined ? GLYPH[ch] : GLYPH[String(ch).toUpperCase()];
            let out = real === undefined ? [] : pick(real);
            if (out.length) return out;
            const SUB = { 'G': 'ACDEF', 'I': 'BC', 'W': 'BCDEF' };
            const sub = SUB[ch] || SUB[String(ch).toUpperCase()];
            return sub ? pick(sub) : [];
        },

        /* 某个数字元素按字符取段号；该位没有这根笔画时整位点亮（保底可见） */
        _glyphSegs(elemName, ch) {
            /* 先按原样查（b/r/t/o/n/u 等小写专用字形），再退回大写 */
            const k0 = String(ch);
            const strokes = (GLYPH[k0] !== undefined) ? GLYPH[k0] : GLYPH[k0.toUpperCase()];
            if (strokes === undefined) return [];
            const map = this.model().elemSeg || {};
            const out = [];
            for (const st of strokes) {
                const arr = map[elemName + st] || map[elemName + '-' + st];
                if (arr) arr.forEach(x => out.push(x));
            }
            if (!out.length) (map[elemName] || []).forEach(x => out.push(x));
            return out;
        },

        /* ---------------- 槽 → 48 字节帧 ---------------- */
        /* 被已生效的组合引用为「行」的组件，只能由组合绘制，不能单独上屏 */
        _groupOwned(active) {
            const m = this.model();
            const owned = new Set();
            Object.keys(active).forEach(n => {
                const c = m.components[n], s = active[n];
                if (!c || c.type !== 'Group' || !s) return;
                const on = (s.show !== undefined ? s.show : s.state > 0);
                if (!on) return;
                (c.rows || []).forEach(r => { if (r && r.ref) owned.add(r.ref); });
            });
            return owned;
        },

        renderFrame(slots) {
            const m = this.model();
            const buf = new Uint8Array(48);
            this.slots = slots || {};
            const owned = this._groupOwned(slots || {});
            Object.keys(slots || {}).forEach(name => {
                if (owned.has(name)) return;                 /* 行组件由组合负责，避免上一档残留 */
                const c = m.components[name], s = slots[name];
                if (!c || !s) return;
                if ((s.show !== undefined ? s.show : s.state > 0) === false) return;
                if (s.disabled) return;
                if (s.state === 2 && this.blinkPhase === 0) return;      /* 闪烁灭相 */
                const light = seg => { if (seg >= 0 && seg < 384) buf[seg >> 3] |= (1 << (seg & 7)); };
                this.entriesOf(name, s).forEach(en => {
                    if (typeof en === 'number') light(en);
                    else this.segsOf(en).forEach(light);
                });
            });
            return buf;
        },

        /* ---------------- 进页面：清空 + 静态初值 + 扫全局参数 ---------------- */
        /**
         * @returns {{slots:object, defText:object}}
         */
        /* Line 组件按 digitCount 截断：屏上就是这么多位，多写的字符板子会丢 */
        _clipText(name, text) {
            const m = this.model();
            const c = (m.components || {})[name] || {};
            const n = c.digitCount | 0;
            const s = (text === undefined || text === null) ? '' : String(text);
            /* Line：原样存。'.' 是独立的小数点元素，不占数字位；
             * 右对齐/丢高位在渲染时按「非点字符个数」算（见 entriesOf 的 Line 分支） */
            return s;
        },

        pageSlots(pageId, params) {
            const m = this.model();
            const pg = (m.pages || []).find(p => p.id === pageId);
            const slots = {};
            Object.keys(m.components).forEach(n => {
                const c = m.components[n] || {};
                const d = c.defaults || {};
                const slot = { state: 0, show: false, text: d.text || '', bind: d.bind || 'SRC_NONE' };
                if (c.type === 'Selector') slot.sel = (typeof c.default === 'number') ? c.default : 0;
                slots[n] = slot;
            });
            if (!pg) return { slots, defText: {} };

            (pg.loads || []).forEach(l => {
                const s = slots[l.comp] || (slots[l.comp] = {});
                /* loads 里写了 param/when 的：进页就按参数判一次亮灭，
                 * 不能只套 state（否则 dip=1 的「副显压 ----」在前端是灭的，板子是亮的） */
                const hasCond = l.param && l.when !== undefined && l.when !== null;
                if (hasCond) {
                    const on = ((params && (params[l.param] | 0)) === (l.when | 0));
                    s.state = on ? 1 : 0; s.show = on; s.disabled = !on;
                } else if (l.state) {
                    const n2 = this.stCode(l.state);
                    s.state = n2; s.show = n2 > 0; s.disabled = (n2 === 0);
                }
                if (l.text !== undefined) s.text = this._clipText(l.comp, l.text);
                const cc = m.components[l.comp] || {};
                if (l.sel !== undefined && l.sel !== null && l.sel !== '') {
                    s.sel = parseInt(l.sel, 10) || 0;
                } else if (l.text && Array.isArray(cc.options)) {
                    const o = cc.options.find(x => x.key === l.text || String(x.value) === String(l.text));
                    if (o) s.sel = o.value;
                } else if (l.text && cc.type === 'Group' && Array.isArray(cc.states)) {
                    const st2 = cc.states.find(x => x.note === l.text || String(x.value) === String(l.text));
                    if (st2) s.sel = st2.value;
                }
                if (l.bind) s.bind = l.bind;
            });

            const defText = {};
            Object.keys(slots).forEach(n => { defText[n] = slots[n].text || ''; });
            this.slots = slots;
            this.applyBinds(pg, slots, params || this.params || {}, defText, null);
            return { slots, defText };
        },

        /* 组合换档：先把各行子组件的内容清掉，避免上一档的数字残留 */
        clearGroupRows(name) {
            const m = this.model();
            const c = m.components[name];
            if (!c || c.type !== 'Group') return;
            (c.rows || []).forEach(r => {
                const s = (this.slots || {})[r.ref];
                if (!s) return;
                s.text = '';
                s.val = undefined;
                s.sel = 0;
            });
        },

        /* ---------------- 设置页菜单（一屏固定菜单） ---------------- */
        /* 设置页常显组件：setup 字 / 横杠 */
        menuAlways: ['setup_bar', 'setup_text'],

        menuItems(page) {
            return (page && page.menu && page.menu.items) || [];
        },

        menuInit(page, slots) {
            /* 行号也是全局参数 menu_idx（u8），进页从参数恢复 */
            const fromP = this.params ? (this.params.menu_idx | 0) : 0;
            this.menu = { pageId: page.id, idx: fromP };
            this.menuRender(page, slots);
        },

        /* 菜单只渲染「本项自己的显示」：主显区文本 或 指定组件的某个档位，
           其余菜单组件一律熄灭（设置页其它显示区空白） */
        menuRender(page, slots) {
            slots = slots || this.slots || {};
            const items = this.menuItems(page);
            if (!items.length || !this.menu) return;
            const it = items[this.menu.idx] || items[0];
            const v = this.params ? (this.params[it.param] | 0) : 0;

            /* 1) 清空所有菜单组件（只动本页装载的槽，避免影响其它页） */
            items.concat([{ view: { comp: 'main_display' } }],
                         items.filter(x => x.view && x.view.label).map(x => ({ view: x.view.label }))).forEach(x => {
                const n = x.view && x.view.comp;
                if (!n || !slots[n] || (this.menuAlways || []).includes(n)) return;
                const s0 = slots[n];
                s0.show = false;
                s0.state = 0;
                s0.text = '';
                s0.val = undefined;
                s0.disabled = true;
            });

            /* 2) 常显件：setup 字 + 横杠（原厂底纹） */
            (this.menuAlways || []).forEach(n => {
                const s2 = slots[n];
                if (!s2) return;
                s2.show = true; s2.state = 1; s2.disabled = false;
            });

            /* 3) 点亮本项 */
            const view = it.view || { comp: 'main_display', mode: 'text' };
            const s1 = slots[view.comp];
            if (!s1) return;
            s1.show = true;
            s1.state = 1;
            s1.disabled = false;
            if (view.mode === 'selector') {
                /* 档位映射只在装载表的参数绑定里写一份 */
                const b = (page.loads || []).find(l => l.comp === view.comp && l.param === it.param && l.map);
                const mp = b ? b.map : (view.map || null);
                s1.sel = (mp && mp[v] !== undefined && mp[v] !== null) ? mp[v] : v;
                s1.text = '';
            } else {
                /* 文本档显示 values[v]（brt1/brt2/brt3）：
                 * 参数是 0~2，屏上要打 brt1~brt3，两边同一套标签 */
                s1.text = (Array.isArray(it.values) && it.values[v] !== undefined) ? String(it.values[v]) : String(v);
            }
            /* 4) 附加标签：view.label 指定「另一块屏同时显示固定文字」，
             *    单位项就是这样：主显打 unit，unit 组件切 M/yd */
            if (view.label && view.label.comp && slots[view.label.comp]) {
                const sl = slots[view.label.comp];
                sl.show = true; sl.state = 1; sl.disabled = false;
                sl.text = view.label.text || '';
                sl.val = undefined;
            }
        },

        /* 行号循环：写全局参数 menu_idx（与 this.menu.idx 同步） */
        menuCycleItem(page, slots) {
            const items = this.menuItems(page);
            if (!items.length) return false;
            const n = items.length;
            const cur = this.params ? (this.params.menu_idx | 0) : this.menu.idx;
            const nxt = (cur + 1) % n;
            this.menu.idx = nxt;
            if (this.params) this.params.menu_idx = nxt;
            this.menuRender(page, slots);
            return true;
        },

        menuNextItem(page, slots) { return this.menuCycleItem(page, slots); },

        /* 返回 true 表示该项是「退出」 */
        menuNextValue(page, slots, params) {
            const items = this.menuItems(page);
            const it = items[this.menu.idx];
            if (!it) return false;
            if (it.exit) return true;
            const n = (it.values || []).length || 2;
            const cur = (params || {})[it.param] | 0;
            params[it.param] = (cur + 1) % n;
            this.menuRender(page, slots);
            return false;
        },

        menuDefault(page, slots, params, defs) {
            const items = this.menuItems(page);
            const it = items[this.menu.idx];
            if (!it || it.exit) return;
            const d = (defs || []).find(x => x.id === it.param);
            params[it.param] = d ? (d.default | 0) : 0;
            this.menuRender(page, slots);
        },

        /* ---------------- 返回现场（B 方案：只快照本页 loads） ---------------- */
        /* 只记 id：来页 + 层级，不存槽内容（退出按 id 重建） */
        navSave(page) {
            if (!page) return null;
            this.nav = { page: page.id, level: page.level | 0, idx: this.menu ? this.menu.idx : 0 };
            return this.nav;
        },

        navRestore() {
            const back = this.nav ? this.nav.page : null;
            this.nav = null;
            return back;
        },

        /* 参数变更扫描：from≠to 才算变 */
        diffParams(before, after) {
            const out = [];
            const a = after || {}, b = before || {};
            Object.keys(a).forEach(k => {
                if (String(b[k]) !== String(a[k])) out.push({ k: k, from: b[k], to: a[k] });
            });
            return out;
        },

        /* ---------------- 组件参数绑定（loads[].param / when / map） ----------------
           参数一变，绑了它的组件自己响应：when=点亮条件值，map[值]=档位（null=熄灭） */
        applyBinds(page, slots, params, defText, log) {
            if (!page || !slots) return 0;
            log = log || (() => {});
            let n = 0;
            /* 设置页：菜单里被当作「当前项视图」的组件只由 menuRender 决定亮灭，
             * 不能再按参数绑定点亮（否则 idx=0 时 unit/主显也会跟着亮，跟固件不一致） */
            const menuView = (page && page.isSetting && page.menu && page.menu.items)
                ? page.menu.items.map(x => x.view && x.view.comp).filter(Boolean) : [];
            (page.loads || []).forEach(l => {
                if (!l.param) return;
                if (menuView.indexOf(l.comp) >= 0) return;
                const s = slots[l.comp];
                if (!s) return;
                const raw = (params || {})[l.param];
                const v = (typeof raw === 'number') ? raw : (raw ? 1 : 0);
                const on = (l.when === undefined || l.when === null) ? (l.map ? true : !!v) : (v === (l.when | 0));
                const sel = l.map ? l.map[v] : undefined;
                const off = (sel === null) || !on;
                if (off) {
                    s.state = 0; s.show = false; s.disabled = true; s.text = '';
                    log(`  → ${l.comp} 熄灭 ← 参数 ${l.param}=${v}`);
                } else {
                    s.show = true; s.state = 1; s.disabled = false;
                    if (sel !== undefined && sel !== null) s.sel = sel;
                    else if (l.sel !== undefined) s.sel = l.sel;
                    if (l.text !== undefined && l.text !== '') s.text = this._clipText(l.comp, l.text);
                    log(`  → ${l.comp} 点亮${s.sel !== undefined ? ' 档=' + s.sel : ''}${s.text ? ' “' + s.text + '”' : ''} ← 参数 ${l.param}=${v}`);
                }
                n++;
            });
            return n;
        },


        /* ---------------- 单个效果 ---------------- */
        applyEffect(u, res, src, ctx) {
            if (!u || !u.comp) return;
            ctx = ctx || {};
            const slots = ctx.slots || this.slots || {};
            const params = ctx.params || {};
            const defText = ctx.defText || {};
            const log = ctx.log || (() => {});
            this.slots = slots;

            if (u.cond && !params[u.cond]) { log(`  · ${u.comp} 跳过（${u.cond}=0）`); return; }
            if (Array.isArray(u.cond_all)) {
                const miss = u.cond_all.find(k => !params[k]);
                if (miss) { log(`  · ${u.comp} 跳过（${miss}=0）`); return; }
            }
            if (u.cond_not && params[u.cond_not]) { log(`  · ${u.comp} 跳过（${u.cond_not}=1）`); return; }

            const m = this.model();
            const slot0 = slots[u.comp];
            if (slot0 && slot0.disabled && u.eff !== 'ON' && u.eff !== 'TOGGLE' && u.eff !== 'BLINK'
                && u.eff !== 'VALUE' && u.eff !== 'TEXT' && u.eff !== 'SET' && u.eff !== 'NEXT') {
                log(`  · ${u.comp} 失能，忽略 ${u.eff}`);
                return;
            }
            if (u.comp.charAt(0) === '@') return;      /* 参数动作由调用方处理 */

            const s = slots[u.comp] || (slots[u.comp] = {});
            switch (u.eff) {
                case 'VALUE': {
                    const fld = u.field && res && res.f && res.f[u.field];
                    const raw = fld ? fld.v : 0;
                    const comp = m.components[u.comp] || {};
                    const dg = comp.digitCount | 0;
                    s.val = raw;
                    if (Array.isArray(comp.texts) && typeof raw === 'number' && comp.texts[raw] !== undefined) {
                        s.text = comp.texts[raw];
                    } else if (dg > 0) {
                        /* 数字行：按位数排版（≤3 位取整，4 位留一位小数），
                         * 与固件 ui_show_dist 同一套口径，表格里两边文本才长得一样 */
                        const n2 = (dg <= 3) ? String(Math.round(raw)) : (Math.round(raw * 10) / 10).toFixed(1);
                        s.text = this._clipText(u.comp, n2);
                    } else {
                        s.text = '';
                    }
                    s.state = 1; s.show = true;
                    break;
                }
                case 'TEXT': s.text = u.text || ''; s.state = 1; s.show = true; break;
                case 'NEXT': case 'SET': {
                    this.clearGroupRows(u.comp);        /* 换档先清行，再落新档 */
                    if (u.arg !== undefined && u.arg !== null && u.arg !== '') {
                        const num = parseInt(u.arg, 10);
                        if (!isNaN(num)) s.sel = num;
                        else {
                            const o = ((m.components[u.comp] || {}).options || []).find(x => x.key === u.arg);
                            s.sel = o ? o.value : 0;
                        }
                    } else if (res && u.field && res.f && res.f[u.field]) {
                        s.sel = res.f[u.field].v;
                    } else {
                        s.sel = ((s.sel === undefined ? s.state : s.sel) | 0) + 1;
                    }
                    s.state = 1; s.show = true;
                    /* 组合件行文本：档位只管「哪几行亮」，行里写什么由 u.rows 给
                     * （推荐杆就是这么把 I7/6I 送到两行的） */
                    if (Array.isArray(u.rows)) {
                        const c2 = m.components[u.comp] || {};
                        const rowsCfg = c2.rows || [];
                        const stDef = (this.groupStates(c2) || []).find(x => x.value === (s.sel | 0));
                        u.rows.forEach((rw, i) => {
                            const row = rowsCfg[i];
                            if (!row || !rw) return;
                            if (!(stDef && stDef.rows && stDef.rows[i])) return;
                            const fld = res && res.f && res.f[rw.field];
                            const rs = slots[row.ref] || (slots[row.ref] = {});
                            if (fld && fld.ok && typeof fld.v === 'string') {
                                rs.text = fld.v;            /* 算法直接给名字（7I/6I） */
                            } else {
                                const panel = (fld && fld.ok) ? (fld.v | 0) : -1;
                                const tx = (m.components[row.ref] || {}).texts || [];
                                rs.text = (panel >= 0 && tx[panel] !== undefined) ? tx[panel] : '';
                            }
                            rs.state = 1; rs.show = true;
                        });
                        /* 箭头跟着档位走（与固件 group_set 同一条规则：越界取模） */
                        if (c2.arrow && stDef && stDef.arrow !== undefined) {
                            const ac = m.components[c2.arrow] || {};
                            const n = (ac.options || []).length || (ac.stateCount | 0) || 1;
                            const asel = (stDef.arrow | 0) % n;
                            const ars = slots[c2.arrow] || (slots[c2.arrow] = {});
                            ars.sel = asel; ars.state = asel ? 1 : 0; ars.show = !!asel;
                        }
                    }
                    break;
                }
                case 'ON':
                    s.state = 1; s.show = true; s.disabled = false;
                    if (s.val === undefined && s.text === '' && defText[u.comp]) s.text = defText[u.comp];
                    break;
                case 'OFF': s.state = 0; s.show = false; s.disabled = true; s.val = undefined; break;
                case 'TOGGLE': s.state = s.state ? 0 : 1; s.show = s.state > 0; break;
                case 'BLINK': s.state = 2; s.show = true; s.disabled = false; break;   /* 闪烁即点亮，失能也唤醒 */
                case 'STATE': s.state = this.stCode(u.arg || 'SHOW'); s.show = s.state > 0; break;
                case 'CLEAR': this.clearGroupRows(u.comp); s.text = ''; s.val = undefined; break;
            }
            s.src = u.src || src || '';
            log(`  → ${u.comp} ${u.eff} state=${s.state}${s.sel !== undefined ? ' 档=' + s.sel : ''} val=${s.val !== undefined ? s.val : '-'}${s.src ? ' ← ' + s.src : ''}`);
        },

        /* ---------------- 派生量（own / 各档掩码），改了配置现算 ---------------- */
        derive(name) {
            const m = this.model();
            const c = m.components[name];
            if (!c) return null;
            const states = [];
            const own = new Set();
            if (c.type === 'Selector') {
                (c.options || []).forEach(o => {
                    const set = new Set();
                    (c.frame || []).forEach(e => this.segsOf(e).forEach(s => set.add(s)));
                    (o.elements || []).forEach(e => this.segsOf(e).forEach(s => set.add(s)));
                    set.forEach(s => own.add(s));
                    states.push([...set].sort((a, b) => a - b));
                });
            } else if (c.type === 'Group') {
                this.groupStates(c).forEach(st => {
                    const set = new Set();
                    const save = this.slots;
                    this.slots = {};
                    const child = { show: true, state: 1, sel: st.value };
                    this.entriesOf(name, child).forEach(en => {
                        if (typeof en === 'number') set.add(en);
                        else this.segsOf(en).forEach(s => set.add(s));
                    });
                    this.slots = save;
                    set.forEach(s => own.add(s));
                    states.push([...set].sort((a, b) => a - b));
                });
            } else if (c.type === 'Icon') {
                const set = new Set();
                (c.elements || []).forEach(e => this.segsOf(e).forEach(s => set.add(s)));
                set.forEach(s => own.add(s));
                states.push([...set].sort((a, b) => a - b));
            } else if (c.type === 'Line') {
                const set = new Set();
                (c.digits || []).forEach(d => {
                    if (d.element) this.segsOf(d.element).forEach(s => set.add(s));
                });
                (c.dots || []).forEach(d => { if (d.element) this.segsOf(d.element).forEach(s => own.add(s)); });
                set.forEach(s => own.add(s));
                states.push([...set].sort((a, b) => a - b));
            }
            return { own: [...own].sort((a, b) => a - b), states };
        },

        /* own/states 转 48 字节掩码（导出 C 用） */
        toMask(segs) {
            const buf = new Uint8Array(48);
            (segs || []).forEach(s => { if (s >= 0 && s < 384) buf[s >> 3] |= (1 << (s & 7)); });
            return buf;
        }
    };

    global.LCDEngine = LCDEngine;
    if (typeof module !== 'undefined' && module.exports) module.exports = LCDEngine;
})(typeof globalThis !== 'undefined' ? globalThis : window);
