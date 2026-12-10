/* ============================================================
 * ui_page_dsl.js —— 界面样板 DSL（代码写界面，产物与 presets 同构）
 *
 * 设计原则：
 *   1) 一段代码 = 一个界面，顺序即执行顺序
 *   2) 产物结构与 presets.json 的 page 完全相同，引擎不用改
 *   3) 编辑器只读展示 + 调参，代码是唯一源
 *
 * 用法：
 *   Page('CLIENT_2PT', {level:2, parent:'PAGE_CLIENT', keys:'SHOT,MODE,DIP'})
 *     .load('main_display', SRC.DIST_LINE, {text:'-- --'})
 *     .phase(0, '测球位', s => s.blink('golf_ball'))
 *     .key('SHOT','SHORT', s => s.emit('EVT_MEAS'))
 *     .on('EVT_MEAS','ok', s => s.value('main_display','dist'))
 *     .act('MEAS_OK', s => s.steady('crosshair').nextPhase());
 * ============================================================ */
(function (global) {
    'use strict';

    /* ---------- 常量：写代码时有补全，不用记字符串 ---------- */
    const SRC = {
        NONE: 'SRC_NONE',
        DIST_LINE: 'SRC_DIST_LINE',     /* 直线距离 */
        DIST_SLOPE: 'SRC_DIST_SLOPE',   /* 斜距 */
        TWO_PT: 'SRC_TWO_PT',           /* 两点距 */
        ANGLE: 'SRC_ANGLE',
        SLOPE_H: 'SRC_SLOPE_H',
        BAT_LEVEL: 'SRC_BAT_LEVEL',
        CLUB_MAIN: 'SRC_CLUB_MAIN',
        CLUB_ALT: 'SRC_CLUB_ALT',
        CLUB_DIR: 'SRC_CLUB_DIR',
        CLUB_GROUP: 'SRC_CLUB_GROUP',
        CFG_PLAYER: 'SRC_CFG_PLAYER',
        CFG_UNIT: 'SRC_CFG_UNIT'
    };

    const KEY = { SHOT: 'SHOT', MODE: 'MODE', DIP: 'DIP' };
    const EDGE = { SHORT: 'SHORT', LONG2S: 'LONG2S', UP: 'UP' };
    const EVT = { MEAS: 'EVT_MEAS', ANGLE: 'EVT_ANGLE' };
    const ACT = {
        MEAS_OK: 'ACT_MEAS_OK',
        MEAS_FAIL: 'ACT_MEAS_FAIL',
        BAT_LOW: 'ACT_BAT_LOW',
        TIMER_500MS: 'ACT_TIMER_500MS',
        TIMER_8S: 'ACT_TIMER_8S'
    };
    const PAGE = {
        POWER_OFF: 'POWER_OFF', BOOT_ALL: 'BOOT_ALL', POWER_LOW: 'POWER_LOW',
        PAGE_CLIENT: 'PAGE_CLIENT', CLIENT_FLAG: 'CLIENT_FLAG', CLIENT_2PT: 'CLIENT_2PT',
        PAGE_SETTING: 'PAGE_SETTING', PAGE_CAL: 'PAGE_CAL', PAGE_CAL_MENU: 'PAGE_CAL_MENU'
    };

    /* ---------- 效果收集器：链式写法只在内存里攒数组 ---------- */
    class Sink {
        constructor(ctx) { this.ctx = ctx; }
        _push(comp, eff, extra) {
            const u = Object.assign({ comp: comp, eff: eff }, extra || {});
            if (this.ctx.when) u.when = this.ctx.when;
            if (this.ctx.ph !== undefined && this.ctx.ph !== null) u.ph = this.ctx.ph;
            if (this.ctx.condNot) u.cond_not = this.ctx.condNot;
            if (this.ctx.cond) u.cond = this.ctx.cond;
            this.ctx.ui.push(u);
            return this;
        }
        /* 作用域：影响后面所有效果（阶段号 / ok-fail / 条件参数） */
        at(ph) { this.ctx.ph = ph; return this; }
        when(w) { this.ctx.when = (w === 'any' ? null : w); return this; }
        unless(param) { this.ctx.condNot = param; return this; }
        onlyIf(param) { this.ctx.cond = param; return this; }

        blink(...comps) { comps.forEach(c => this._push(c, 'BLINK')); return this; }
        steady(...comps) { comps.forEach(c => this._push(c, 'ON')); return this; }
        off(...comps) { comps.forEach(c => this._push(c, 'OFF')); return this; }
        text(comp, t) { return this._push(comp, 'TEXT', { text: t }); }
        value(comp, field) { return this._push(comp, 'VALUE', { field: field }); }
        set(comp, field) { return this._push(comp, 'SET', { field: field }); }
        /* 参数动作 */
        toggle(param) { return this._push('@' + param, 'TOGGLE'); }
        cycle(param, seq) { return this._push('@' + param, 'CYCLE', seq ? { seq: seq, arg: String(seq.length) } : {}); }
        nextPhase() { return this._push('@phase', 'CYCLE'); }
        resetPhase(inThisPhase) { return this._push('@phase', 'SET0', { ph: inThisPhase }); }
        /* 动作级：不发效果，改的是动作本身的属性 */
        emit(id) { this.ctx.emit = id; return this; }
        goto(id) { this.ctx.goto = id; return this; }
        repeat(on) { this.ctx.repeat = (on === undefined ? true : !!on); return this; }
        onlyWhen(paramValueTruthy) { this.ctx.cond = paramValueTruthy; return this; }
        notWhen(paramValueTruthy) { this.ctx.condNot = paramValueTruthy; return this; }
    }

    class PageBuilder {
        constructor(id, opt) {
            opt = opt || {};
            this.page = {
                id: id,
                level: opt.level | 0,
                parent: opt.parent || null,
                keymask: (opt.keys || '').split(',').map(s => s.trim()).filter(Boolean).map(k => 'KEY_' + k),
                loads: [],
                on_phase: [],
                on_action: [],
                on_event: [],
                note: opt.note || ''
            };
            if (opt.blinkMs) this.page.blinkMs = opt.blinkMs | 0;
            if (opt.measureMs !== undefined) this.page.measureMs = opt.measureMs | 0;
        }

        /* 装载组件：bind=数据源，opt 里放 param/when/text/sel/state */
        load(comp, bind, opt) {
            opt = opt || {};
            const l = { comp: comp, bind: bind || SRC.NONE, state: opt.state || 'SHOW' };
            if (opt.text !== undefined) l.text = opt.text;
            if (opt.sel !== undefined) l.sel = opt.sel;
            if (opt.param) { l.param = opt.param; if (opt.when !== undefined) l.when = opt.when; }
            this.page.loads.push(l);
            return this;
        }

        /* 分阶段显示 */
        phase(ph, name, fn) {
            const ctx = { ui: [], ph: ph | 0 };
            fn(new Sink(ctx));
            this.page.on_phase.push({ ph: ph | 0, name: name || '', ui: ctx.ui });
            return this;
        }

        /* 按键动作：key('SHOT','SHORT', s => ...) → ACT_KEY_SHOT_SHORT */
        key(k, edge, fn) {
            return this._action('ACT_KEY_' + k + '_' + (edge || EDGE.SHORT), fn);
        }

        /* 事件驱动的动作：act('MEAS_OK', ...) 或 act(ACT.MEAS_OK, ...) */
        act(id, fn) { return this._action(id, fn); }

        _action(id, fn) {
            const ctx = { ui: [], emit: null, goto: null };
            if (fn) fn(new Sink(ctx));
            const a = { act: id, emit: ctx.emit, goto: ctx.goto, ui: ctx.ui };
            if (ctx.repeat) a.repeat = true;
            if (ctx.cond) a.cond = ctx.cond;
            this.page.on_action.push(a);
            return this;
        }

        /* 事件 → 显示：on('EVT_MEAS','ok', s => ...) */
        on(evtId, when, fn) {
            const ctx = { ui: [], when: (when && when !== 'any') ? when : null };
            fn(new Sink(ctx));
            this.page.on_event.push({ evt: evtId, ui: ctx.ui });
            return this;
        }

        /* 设置页菜单（三行固定菜单） */
        menu(items) {
            this.page.menu = { items: items || [] };
            this.page.isSetting = true;
            return this;
        }

        toPage() { return this.page; }
    }

    function Page(id, opt) { return new PageBuilder(id, opt); }

    /* ---------- C 导出：把一页翻译成 C 静态表 ---------- */
    const STATE_ENUM = { OFF: 'UI_OFF', SHOW: 'UI_SHOW', BLINK: 'UI_BLINK', ALL: 'UI_ALL' };
    const EFF_ENUM = {
        ON: 'UI_E_ON', OFF: 'UI_E_OFF', BLINK: 'UI_E_BLINK', TEXT: 'UI_E_TEXT',
        VALUE: 'UI_E_VALUE', SET: 'UI_E_SET', TOGGLE: 'UI_E_TOGGLE', STATE: 'UI_E_STATE'
    };
    const effC = u => EFF_ENUM[u.eff] || ('UI_E_' + u.eff);
    const cstr = s => '"' + String(s == null ? '' : s).replace(/"/g, '\\"') + '"';
    const cnum = v => (v === undefined || v === null || v === '') ? '0' : String(parseInt(v, 10) || 0);

    function pageToC(page) {
        const id = String(page.id).toUpperCase();
        const L = [];
        L.push('/* ===== ' + page.id + (page.note ? ' · ' + page.note : '') + ' ===== */');
        L.push('static const ui_load_t PG_' + id + '_loads[] = {');
        page.loads.forEach(l => L.push('    { ' + cstr(l.comp) + ', ' + cstr(l.bind) + ', ' +
            (STATE_ENUM[l.state] || 'UI_SHOW') + ', ' + cstr(l.text || '') + ', ' +
            cstr(l.param || '') + ', ' + cnum(l.when) + ', ' + cnum(l.sel) + ' },'));
        L.push('};');
        L.push('');
        L.push('static const ui_effect_t PG_' + id + '_phase0[] = {');
        (page.on_phase[0] ? page.on_phase[0].ui : []).forEach(u => L.push('    { ' + cstr(u.comp) + ', ' + effC(u) + ', ' + cstr(u.arg || '') + ', ' + cstr(u.text || '') + ', ' + cstr(u.field || '') + ' },'));
        L.push('};');
        L.push('');
        L.push('static const ui_action_t PG_' + id + '_actions[] = {');
        page.on_action.forEach(a => {
            L.push('    /* ' + a.act + (a.emit ? ' → ' + a.emit : '') + (a.goto ? ' → ' + a.goto : '') + ' */');
            L.push('    { ' + cstr(a.act) + ', ' + cstr(a.emit || '') + ', ' + cstr(a.goto || '') + ', ' +
                (a.ui && a.ui.length ? 'PG_' + id + '_act_' + a.act.toLowerCase().replace(/^act_/, '') : 'NULL') + ', ' +
                ((a.ui && a.ui.length) ? a.ui.length : 0) + ', ' + (a.repeat ? 1 : 0) + ' },');
        });
        L.push('};');
        L.push('');
        L.push('const ui_page_t UI_PAGE_' + id + ' = {');
        L.push('    ' + cstr(page.id) + ', ' + (page.level | 0) + ', ' + cstr(page.parent || '') + ',');
        L.push('    PG_' + id + '_loads, ' + page.loads.length + ',');
        L.push('    PG_' + id + '_actions, ' + page.on_action.length + ',');
        L.push('    ' + (page.blinkMs || 0) + ', ' + (page.measureMs || 0));
        L.push('};');
        return L.join('\n');
    }

    global.UIPageDsl = { Page: Page, SRC: SRC, KEY: KEY, EDGE: EDGE, EVT: EVT, ACT: ACT, PAGE: PAGE, pageToC: pageToC };
    /* 页面文件里直接写 Page(...) / SRC.DIST_LINE / ACT.MEAS_OK */
    global.Page = Page; global.SRC = SRC; global.EVT = EVT; global.ACT = ACT; global.PAGE = PAGE;

    /* ---------- 注册表：代码页覆盖 presets 里的同 id 页 ---------- */
    global.UIPages = global.UIPages || { pages: [] };
    global.UIPages.add = function (builder) {
        const p = builder && builder.toPage ? builder.toPage() : builder;
        const i = global.UIPages.pages.findIndex(x => x.id === p.id);
        if (i >= 0) global.UIPages.pages[i] = p; else global.UIPages.pages.push(p);
        return global.UIPages;
    };
    global.UIPages.applyTo = function (presets) {
        if (!presets || !presets.pages) return presets;
        global.UIPages.pages.forEach(p => {
            const i = presets.pages.findIndex(x => x.id === p.id);
            if (i >= 0) presets.pages[i] = p; else presets.pages.push(p);
        });
        return presets;
    };
})(typeof window !== 'undefined' ? window : globalThis);
