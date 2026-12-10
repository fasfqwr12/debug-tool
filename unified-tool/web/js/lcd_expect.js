/* =========================================================
 * lcd_expect.js —— 界面「期望状态」计算（界面编辑 / 仿真器共用）
 * 规则：全局参数只决定组件 使能 / 失能，不写值
 * 输出：{ page, params, comps: { 组件名: { en:bool, src:'装载'|'参数:xx'|'动作' } } }
 * ========================================================= */
(function (global) {
    const LCDExpect = {
        /* presets: 整份 presets.json；pageId: 界面 id；params: 当前全局参数 */
        build(presets, pageId, params) {
            const pg = (presets.pages || []).find(p => p.id === pageId);
            if (!pg) return null;
            const out = { page: pageId, params: Object.assign({}, params), comps: {}, rules: [] };

            /* 1) 装载：SHOW=使能，OFF=失能 */
            (pg.loads || []).forEach(l => {
                out.comps[l.comp] = { en: (l.state || 'SHOW') !== 'OFF', src: '装载' };
            });

            /* 2) 组件参数绑定（loads[].param）：when=点亮条件值，map[值]=档位（null=熄灭） */
            (pg.loads || []).forEach(l => {
                if (!l.param) return;
                const v = params[l.param];
                const on = (l.when === undefined || l.when === null)
                    ? (l.map ? true : !!v)
                    : (String(v) === String(l.when));
                const sel = l.map ? l.map[v] : undefined;
                const lit = on && sel !== null;
                out.comps[l.comp] = { en: !!lit, src: '参数:' + l.param };
            });

            out.rules = (pg.loads || []).filter(l => l.param).map(l => ({ param: l.param, when: l.when, n: 1 }));
            return out;
        },

        /* 对比：期望 vs 仿真实际，返回差异数组 */
        diff(expect, actual) {
            const out = [];
            Object.keys(expect.comps || {}).forEach(n => {
                const e = !!expect.comps[n].en;
                const a = !!(actual[n] && actual[n].en);
                if (e !== a) out.push({ comp: n, expect: e, actual: a, src: expect.comps[n].src });
            });
            Object.keys(actual || {}).forEach(n => {
                if (!expect.comps[n] && actual[n].en) out.push({ comp: n, expect: false, actual: true, src: '未在配置里' });
            });
            return out;
        }
    };
    global.LCDExpect = LCDExpect;
})(typeof window !== 'undefined' ? window : global);
