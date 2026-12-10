/**
 * 界面库编辑器 —— 层级界面 + 动作注册 + 事件响应
 *
 * 数据：lcd/presets.json
 *   { presets:{}, pages:[], actions:[], events:[] }
 *   presets 段归「界面预设编辑器」所有，本页只读写 pages/actions/events 三段，
 *   保存时保留 presets 等未知顶层键，互不覆盖。
 *
 * 规则：
 *   动作 → UI变化 / 动作 → 事件 → UI变化
 *   事件不能再发事件
 */
window.UiLibEditor = {
    state: {
        deviceId: null,
        raw: {},          // 整个 presets.json
        pages: [],
        actions: [],
        events: [],
        components: {},
        presets: {},
        tab: 'pages',
        selPage: null,
        dirty: false
    },

    BINDS: ['SRC_NONE', 'SRC_DIST_LINE', 'SRC_DIST_SLOPE', 'SRC_ANGLE', 'SRC_SLOPE_H',
            'SRC_BAT_LEVEL', 'SRC_CLUB_MAIN', 'SRC_CLUB_ALT', 'SRC_CLUB_DIR', 'SRC_CLUB_ARROW', 'SRC_CLUB_BAR',
            'SRC_CFG_PLAYER', 'SRC_CFG_UNIT'],
    STATES: ['OFF', 'SHOW', 'BLINK', 'ALL'],
    OPS: ['SET', 'NEXT'],
    KEYS: ['KEY_SHOT', 'KEY_MODE', 'KEY_DIP'],
    SRCS: ['KEY', 'BAT', 'MEAS', 'TIMER', 'DIP', 'BLE'],
    SRCS_FULL: ['SRC_NONE', 'SRC_DIST_LINE', 'SRC_DIST_SLOPE', 'SRC_TWO_PT', 'SRC_ANGLE', 'SRC_SLOPE_H',
        'SRC_BAT_LEVEL', 'SRC_CLUB_MAIN', 'SRC_CLUB_ALT', 'SRC_CLUB_DIR', 'SRC_CFG_PLAYER', 'SRC_CFG_UNIT'],
    CONDS: ['ALWAYS', 'IDLE_ONLY', 'RESULT_ONLY', 'MEASURING_ONLY'],

    async init() {
        // 项目/屏幕上下文横幅（2026-12-05）：显示项目 | 屏 | 版本
        if (window.LcdProjectContext) { try { window.LcdProjectContext.autoMount('uilib-device'); } catch (e) {} }
        console.log('[UiLibEditor] init');
        this._mode = 'state';
        this.render();
        if (typeof DeviceConfigManager === 'undefined') { this.noDevice(); return; }
        await this.fillDevices();
        if (!this.state.deviceId) { this.noDevice(); return; }
        await this.loadAll();
        const cv = document.getElementById('uilib-screen');
        if (cv && !cv._uiBound) { cv._uiBound = 1; cv.addEventListener('click', e => this.onCanvasClick(e)); }
        this.setMode('state');
    },

    // 机型下拉：本页自带，不依赖别的页面先选过
    async fillDevices() {
        let list = [];
        try {
            if (typeof DeviceConfigManager.init === 'function') {
                try { await DeviceConfigManager.init(); } catch (e) { /* 已初始化 */ }
            }
            list = DeviceConfigManager.deviceList || [];
            if (!list.length && typeof DeviceConfigManager.listDevices === 'function') {
                const r = await DeviceConfigManager.listDevices();
                list = Array.isArray(r) ? r : (r?.devices || []);
            }
        } catch (e) {
            console.warn('[UiLibEditor] 机型列表加载失败', e);
        }
        this.state.deviceList = list;

        let cur = DeviceConfigManager.currentDevice || localStorage.getItem('dm_currentDevice') || null;
        if (!cur || !list.some(d => d.id === cur)) {
            const pref = list.find(d => /oled1312/i.test(d.id || '')) || list[0];
            cur = pref ? pref.id : null;
            if (cur) { try { await DeviceConfigManager.setCurrentDevice(cur); } catch (e) {} }
        }
        this.state.deviceId = cur;
        const sel = document.getElementById('uilib-device');
        if (sel) {
            sel.innerHTML = (this.state.deviceList || [])
                .map(d => `<option value="${d.id}"${d.id === cur ? ' selected' : ''}>${d.name || d.id}</option>`).join('');
            sel.onchange = async (e) => {
                try { await DeviceConfigManager.setCurrentDevice(e.target.value); } catch (err) {}
                this.state.deviceId = e.target.value;
                await this.loadAll();
            };
        }
    },

    // 等待上位机选定机型（首次进入时可能还没选）
    async waitDevice(tries = 40) {
        for (let i = 0; i < tries; i++) {
            const d = (typeof DeviceConfigManager !== 'undefined')
                ? (DeviceConfigManager.currentDevice || DeviceConfigManager.getCurrentDevice?.()) : null;
            if (d) { this.state.deviceId = d; return true; }
            await new Promise(r => setTimeout(r, 100));
        }
        return false;
    },

    noDevice() {
        const box = document.getElementById('uilib-detail');
        if (box) box.innerHTML = '<div class="uilib-empty">未选择机型<br><br>请在上方机型下拉里选 <b>OLED1312 圆屏</b>，再点右上「重新加载」</div>';
        const info = document.getElementById('uilib-prev-info');
        if (info) info.textContent = '未选择机型，无法预览';
    },

    async loadAll() {
        await this.loadComponents();
        await this.loadLib();
        this.render();
    },

    /* 硬刷新：丢掉 DeviceConfigManager 缓存和工程几何缓存，重读文件再画预览 */
    async hardRefresh() {
        if (!this.state.deviceId) { this.noDevice(); return; }
        this._pj = null; this._elemSeg = null; this._elemByName = null;
        const keepPage = this.state.selPage;
        try { if (DeviceConfigManager.cache) delete DeviceConfigManager.cache[this.state.deviceId]; } catch (e) { }
        await this.loadComponents(true);
        await this.ensureProject(true);
        await this.loadLib(true);
        if (keepPage && (this.state.pages || []).some(p => p.id === keepPage)) this.state.selPage = keepPage;
        this.state.dirty = false;
        this.render();
        this.renderPreview();
        const info = document.getElementById('uilib-prev-info');
        if (info && this._pj) {
            const n = (this._pj.elements || []).length;
            info.innerHTML += ` · 已重读工程 ${n} 元素`;
        }
    },

    // 有未保存改动时，保存按钮高亮（不弹阻塞对话框）
    markDirty() {
        this.state.dirty = true;
        const b = document.querySelector('button[onclick="UiLibEditor.save()"]');
        if (b) { b.style.borderColor = '#ffd93d'; b.style.color = '#ffd93d'; b.textContent = '保存 ●'; }
    },

    async loadComponents(force) {
        // 2026-12-05: 优先资源清单层。旧接口写死 components.json，
        // J51KX 只有 components_v3.json，会拿到 0 个组件。
        try {
            const dev = DeviceConfigManager.getCurrentDevice();
            if (dev) {
                const r = await fetch('/api/call', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ method: 'ui_resource_read', params: [dev, 'components'] })
                }).then(x => x.json());
                if (r && r.success && r.data) {
                    const c = (r.data.components !== undefined) ? r.data : { components: r.data };
                    this.state.components = c.components || {};
                    console.log('[UiLibEditor] 资源层组件:', Object.keys(this.state.components).length,
                        '来源:', r.sourcePath);
                    return;
                }
            }
        } catch (e) { /* 回退 */ }
        try {
            const d = await DeviceConfigManager.loadConfig('components', null, { useCache: !force });
            this.state.components = d?.components || {};
        } catch (e) {
            console.warn('[UiLibEditor] 组件加载失败', e);
            this.state.components = {};
        }
    },

    async loadLib(force) {
        // 2026-12-05: 页面/动作/事件的存放方式因项目而异。
        // J51KX 放在独立的 ui_pages.json / ui_actions.json / ui_events.json，
        // 而 presets.json 里没有 pages 字段，旧路径会显示 0 页。
        // 这里按资源清单逐个读取，缺哪个就用 presets 里的同名字段兜底。
        try {
            const dev = DeviceConfigManager.getCurrentDevice();
            const readRes = async (key) => {
                if (!dev) return null;
                try {
                    const r = await fetch('/api/call', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ method: 'ui_resource_read', params: [dev, key] })
                    }).then(x => x.json());
                    return (r && r.success) ? r : null;
                } catch (e) { return null; }
            };

            const presetsRes = await readRes('presets');
            const d0 = presetsRes && presetsRes.data
                ? presetsRes.data
                : await DeviceConfigManager.loadConfig('presets', null, { useCache: !force });
            const d = d0 ? JSON.parse(JSON.stringify(d0)) : {};
            this.state.raw = d;
            this.state.presets = d.presets || {};

            // 三个独立资源优先
            const pagesRes = await readRes('pages');
            const actionsRes = await readRes('actions');
            const eventsRes = await readRes('events');

            this.state.pages = (pagesRes && Array.isArray(pagesRes.data)) ? pagesRes.data
                : (pagesRes && pagesRes.data && pagesRes.data.pages) ? pagesRes.data.pages
                : (d.pages || []);
            this.state.actions = (actionsRes && Array.isArray(actionsRes.data)) ? actionsRes.data
                : (actionsRes && actionsRes.data && actionsRes.data.actions) ? actionsRes.data.actions
                : (d.actions || []);
            this.state.events = (eventsRes && Array.isArray(eventsRes.data)) ? eventsRes.data
                : (eventsRes && eventsRes.data && eventsRes.data.events) ? eventsRes.data.events
                : (d.events || []);
            this.state.params = d.params || [];
            console.log('[UiLibEditor] 资源层加载 - 页面:', this.state.pages.length,
                '动作:', this.state.actions.length, '事件:', this.state.events.length,
                '来源:', (pagesRes && pagesRes.sourcePath) || '(presets)');
            /* 服务端会按固定 schema 重建 pages，menu/isSetting/nav 这类新字段会丢，
               这里用静态原文件补回来（保存时原样写回） */
            try {
                const dev = DeviceConfigManager.currentDevice || 'oled1312';
                const resp = await fetch(`/data/devices/${dev}/lcd/presets.json?t=${Date.now()}`);
                if (resp.ok) {
                    const rawFile = await resp.json();
                    if (rawFile.nav) this.state.raw.nav = rawFile.nav;
                    (rawFile.pages || []).forEach(rp => {
                        const p = (this.state.pages || []).find(x => x.id === rp.id);
                        if (!p) return;
                        if (rp.isSetting !== undefined) p.isSetting = rp.isSetting;
                        if (rp.menu) p.menu = rp.menu;
                        if (rp.keymask) p.keymask = rp.keymask;
                    });
                }
            } catch (e2) { /* 静态文件不可用时忽略 */ }

            console.log('[UiLibEditor] 加载', this.state.pages.length, '界面',
                        this.state.actions.length, '动作', this.state.events.length, '事件');
        } catch (e) {
            console.warn('[UiLibEditor] 加载失败（可能首次创建）', e);
            this.state.raw = {};
        }
        if (!this.state.pages.length) this.state.pages = [];
        if (!this.state.actions.length) this.state.actions = [];
        if (!this.state.events.length) this.state.events = [];
        if (!this.state.params) this.state.params = [];
        this.state.selPage = this.state.pages[0]?.id || null;
    },

    async save() {
        try {
            const out = Object.assign({}, this.state.raw, {
                version: this.state.raw.version || '1.0',
                presets: this.state.presets,          // 保留预设段
                pages: this.state.pages,
                actions: this.state.actions,
                events: this.state.events,
                params: (this.state.raw && this.state.raw.params) || [],
                uiLibUpdatedAt: new Date().toISOString()
            });
            await DeviceConfigManager.saveConfig('presets', out);
            this.state.raw = out;
            this.state.dirty = false;
            const btn = document.querySelector('button[onclick="UiLibEditor.save()"]');
            if (btn) { btn.style.borderColor = ''; btn.style.color = ''; btn.textContent = '保存'; }
            this.toast('保存成功', 'ok');
            this.render();
        } catch (e) {
            console.error(e);
            this.toast('保存失败: ' + e.message, 'err');
        }
    },

    toast(msg, kind) {
        let t = document.getElementById('ui-lib-toast');
        if (!t) return;
        t.textContent = msg;
        t.className = 'uilib-toast show ' + (kind || '');
        clearTimeout(this._tt);
        this._tt = setTimeout(() => t.className = 'uilib-toast', 2000);
    },

    /* ================= 校验 ================= */
    validate() {
        const out = [];
        const pid = new Set(this.state.pages.map(p => p.id));
        const aid = new Set(this.state.actions.map(a => a.id));
        const eid = new Set(this.state.events.map(e => e.id));
        const cid = new Set(Object.keys(this.state.components));
        for (const p of this.state.pages) {
            if (p.parent && !pid.has(p.parent)) out.push([p.id, '父级不存在: ' + p.parent]);
            const bound = {};
            for (const l of p.loads || []) {
                if (!cid.has(l.comp)) out.push([p.id, '装载组件不存在: ' + l.comp]);
                /* 一组件只能绑一个参数，否则两个参数抢同一组件无法判断听谁的 */
                if (l.param) {
                    if (bound[l.comp] && bound[l.comp] !== l.param) out.push([p.id, `${l.comp} 同时绑了 ${bound[l.comp]} 和 ${l.param}（一个组件只能绑一个参数）`]);
                    bound[l.comp] = l.param;
                }
            }
            for (const oa of p.on_action || []) {
                if (!aid.has(oa.act)) out.push([p.id, '动作不存在: ' + oa.act]);
                if (oa.goto && !pid.has(oa.goto)) out.push([p.id, '跳转目标不存在: ' + oa.goto]);
                for (const u of oa.ui || []) { if (u.comp && u.comp.charAt(0) !== '@' && !cid.has(u.comp)) out.push([p.id, '效果组件不存在: ' + u.comp]); }
            }
            for (const oe of p.on_event || []) {
                if (!eid.has(oe.evt)) out.push([p.id, '事件不存在: ' + oe.evt]);
                for (const u of oe.ui || []) { if (u.comp && u.comp.charAt(0) !== '@' && !cid.has(u.comp)) out.push([p.id, '事件效果组件不存在: ' + u.comp]); }
            }
        }
        return out;
    },

    /* ================= 渲染 ================= */
    render() {
        this.renderTabs();
        if (this.state.tab === 'pages') {
            this.renderTree();
            this.renderPageDetail();
        } else if (this.state.tab === 'actions') {
            this.renderActions();
        } else if (this.state.tab === 'params') {
            this.renderParams();
        } else {
            this.renderEvents();
        }
        const badge = document.getElementById('uilib-count');
        if (badge) badge.textContent = `${this.state.pages.length} 界面 / ${this.state.actions.length} 动作 / ${this.state.events.length} 事件`;
        document.querySelectorAll('.uilib-tab').forEach(b =>
            b.classList.toggle('active', b.dataset.tab === this.state.tab));
        const p1 = document.getElementById('uilib-pane-pages');
        const p2 = document.getElementById('uilib-pane-actions');
        const p3 = document.getElementById('uilib-pane-events');
        if (p1) p1.style.display = this.state.tab === 'pages' ? '' : 'none';
        if (p2) p2.style.display = this.state.tab === 'actions' ? '' : 'none';
        if (p3) p3.style.display = this.state.tab === 'events' ? '' : 'none';
        const p4 = document.getElementById('uilib-pane-params');
        if (p4) p4.style.display = this.state.tab === 'params' ? '' : 'none';
        const pc = document.getElementById('uilib-previewcol');
        if (pc) pc.style.display = this.state.tab === 'pages' ? '' : 'none';
        if (this.state.tab === 'pages') this.renderPreview();
    },

    renderTabs() {
        const nav = document.getElementById('uilib-tabs');
        if (!nav || nav.dataset.bound) return;
        nav.dataset.bound = '1';
        nav.addEventListener('click', e => {
            const b = e.target.closest('.uilib-tab');
            if (!b) return;
            this.state.tab = b.dataset.tab;
            this.render();
        });
    },

    /* ----- 界面树 ----- */
    renderTree() {
        const box = document.getElementById('uilib-tree');
        if (!box) return;
        const pages = this.state.pages;
        const byParent = {};
        pages.forEach(p => { const k = p.parent || '__root'; (byParent[k] = byParent[k] || []).push(p); });
        let html = '';
        const walk = (parent, depth) => {
            (byParent[parent] || []).sort((a, b) => a.level - b.level).forEach(p => {
                const sel = this.state.selPage === p.id ? ' sel' : '';
                html += `<div class="uilib-node lv${p.level}${sel}" data-id="${p.id}" style="padding-left:${8 + depth * 16}px">
                    <span class="lvt">L${p.level}</span>
                    <span class="nmt">${p.id}</span>
                    <span class="nct">${(p.loads || []).length}件/${(p.on_action || []).length}动作</span>
                </div>`;
                walk(p.id, depth + 1);
            });
        };
        walk('__root', 0);
        box.innerHTML = html || '<div class="uilib-empty">还没有界面，点「新建界面」</div>';
        box.onclick = e => {
            const n = e.target.closest('.uilib-node');
            if (!n) return;
            this.state.selPage = n.dataset.id;
            this.render();
        };
    },

    page() { return this.state.pages.find(p => p.id === this.state.selPage) || null; },

    /* ----- 界面详情 ----- */
    renderPageDetail() {
        const box = document.getElementById('uilib-detail');
        if (!box) return;
        const p = this.page();
        if (!p) { box.innerHTML = '<div class="uilib-empty">左侧选一个界面</div>'; return; }
        const compOpts = (v) => Object.keys(this.state.components)
            .map(c => `<option${c === v ? ' selected' : ''}>${c}</option>`).join('');
        const opt = (arr, v) => arr.map(x => `<option${x === v ? ' selected' : ''}>${x}</option>`).join('');
        const pageOpts = (v) => '<option value="">（不跳转）</option>' +
            this.state.pages.map(q => `<option value="${q.id}"${q.id === v ? ' selected' : ''}>${q.id}</option>`).join('');
        const actOpts = (v) => this.state.actions.map(a => `<option${a.id === v ? ' selected' : ''}>${a.id}</option>`).join('');
        const evtOpts = (v) => this.state.events.map(a => `<option${a.id === v ? ' selected' : ''}>${a.id}</option>`).join('');

        let h = `<div class="uilib-hd">
            <b>${p.id}</b>
            <span class="uilib-lv">L${p.level}</span>
            <span class="uilib-note">${p.note || ''}</span>
        </div>`;

        /* 属性 */
        h += `<div class="uilib-card"><div class="uilib-ct">界面属性</div><div class="uilib-grid">
            <label>ID<input data-f="id" value="${p.id}"></label>
            <label>层级<select data-f="level">${[0, 1, 2, 3].map(v => `<option${v === p.level ? ' selected' : ''}>${v}</option>`).join('')}</select></label>
            <label>父级<select data-f="parent"><option value="">（无）</option>${this.state.pages.filter(q => q.id !== p.id).map(q => `<option value="${q.id}"${q.id === p.parent ? ' selected' : ''}>${q.id}</option>`).join('')}</select></label>
            <label>说明<input data-f="note" value="${p.note || ''}"></label>
        </div>
        <div class="uilib-ct" style="margin-top:8px">放行按键 keymask</div>
        <div class="uilib-keys">${this.KEYS.map(k => `<label class="uilib-chk"><input type="checkbox" data-k="${k}"${(p.keymask || []).includes(k) ? ' checked' : ''}>${k}</label>`).join('')}</div>
        </div>`;

        /* 装载组件 —— 勾选式 */
        const loaded = new Map((p.loads || []).map(l => [l.comp, l]));
        h += `<div class="uilib-card"><div class="uilib-ct">装载组件 <span class="uilib-tip">勾上即装载，取消即卸下</span>
            <span class="uilib-tools">
              <button class="uilib-btn sm" data-all="select">全选</button>
              <button class="uilib-btn sm" data-all="clear">清空</button>
              <button class="uilib-btn sm" data-all="invert">反选</button>
            </span>
            <span class="uilib-cnt">${(p.loads || []).length} / ${Object.keys(this.state.components).length}</span></div>
            ${(() => {
                const bs = (p.loads || []).filter(l => l.param);
                if (!bs.length) return `<div class="uilib-note" style="margin:2px 0 8px">参数 ↔ 组件：本页没有绑定（组件都不随参数变化）</div>`;
                /* 按参数分组：一个参数可同时改多个组件 */
                const grp = {};
                bs.forEach(l => { (grp[l.param] = grp[l.param] || []).push(l); });
                return Object.keys(grp).map(pk => {
                    const list = grp[pk];
                    const body = list.map(l => {
                        const mv = (l.map || []).map(v => v === null ? '熄' : v).join(',');
                        const read = l.map
                            ? `逐值取档 ${mv}`
                            : (l.when !== undefined && l.when !== null ? `=${l.when} 时点亮` : `非 0 时点亮`);
                        return `<tr><td>${l.comp}</td><td>${l.when !== undefined && l.when !== null ? l.when : '任意'}</td><td>${l.map ? mv : '—'}</td><td style="font-size:12px">${read}</td></tr>`;
                    }).join('');
                    return `<details style="margin:4px 0"${list.length === 1 ? '' : ' open'}>
                        <summary style="cursor:pointer;font-size:12px;color:#9ad"><b>@${pk}</b>（${list.length} 个组件）</summary>
                        <table class="uilib-tb" style="margin:4px 0 8px"><tr><th>组件</th><th>条件值</th><th>映射</th><th>读法</th></tr>${body}</table>
                      </details>`;
                }).join('');
            })()}
            <div class="uilib-ty">` +
            ['Line', 'Selector', 'Icon'].map(ty =>
                `<button class="uilib-btn sm" data-ty="${ty}">${ty === 'Line' ? '数字行' : ty === 'Selector' ? '选择器' : '图标'}</button>`
            ).join('') + `</div>
            <div class="uilib-cbs">` +
            Object.keys(this.state.components).map(c => {
                const on = loaded.has(c);
                return `<label class="uilib-cb${on ? ' on' : ''}"><input type="checkbox" data-comp="${c}"${on ? ' checked' : ''}>${c}</label>`;
            }).join('') + `</div>`;
        if ((p.loads || []).length) {
            h += `<table class="uilib-tb" style="margin-top:10px"><tr><th style="width:22%">已装载</th><th>数据源</th><th>参数绑定</th><th>条件值</th><th>映射</th><th>状态</th><th>档位 / 文本</th></tr>`;
            (p.loads || []).forEach((l, i) => {
                const cc = this.state.components[l.comp] || {};
                const dflt = this.compDefault(l.comp);
                let textCell;
                if (cc.type === 'Group') {
                    const sts = cc.states || [];
                    const curSel = (l.sel !== undefined && l.sel !== null) ? Number(l.sel) : Number(cc.default || 0);
                    textCell = `<select data-f="sel">`
                        + sts.map(x => `<option value="${x.value}"${curSel === x.value ? ' selected' : ''}>${x.note}（${x.value}）</option>`).join('') + `</select>`;
                } else if (cc.type === 'Selector') {
                    const keys = (cc.options || []).map(o => o.key);
                    const defKey = (typeof cc.default === 'number' && cc.options?.[cc.default]) ? cc.options[cc.default].key : (keys[0] || '');
                    const curSel = (l.sel !== undefined && l.sel !== null) ? Number(l.sel) : Number(cc.default || 0);
                    textCell = `<select data-f="sel">`
                        + (cc.options || []).map(o => `<option value="${o.value}"${curSel === o.value ? ' selected' : ''}>${o.key}（${o.value}）</option>`).join('') + `</select>`;
                } else if (cc.type === 'Line') {
                    textCell = `<input data-f="text" value="${l.text || ''}" placeholder="288.9 / 12.5° / 12.5m">`;
                } else {
                    textCell = `<span style="color:#5f6672">—</span>`;
                }
                h += `<tr data-i="${i}" data-t="load">
                    <td style="color:#7ee7a0;font-weight:600">${l.comp}<span style="color:#5f6672;font-weight:400;margin-left:6px">${cc.type || ''}</span></td>
                    <td><select data-f="bind">${opt(this.BINDS, l.bind || dflt.bind)}</select></td>
                    <td><select data-f="param"><option value="">（不绑）</option>${(this.state.params || []).map(x => `<option value="${x.id}"${l.param === x.id ? ' selected' : ''}>@${x.id}</option>`).join('')}</select></td>
                    <td><input data-f="when" style="width:52px" value="${l.when !== undefined && l.when !== null ? l.when : ''}" placeholder="任意"></td>
                    <td><input data-f="map" style="width:96px" value="${(l.map || []).map(v => v === null ? '熄' : v).join(',')}" placeholder="4,1,5,2"></td>
                    <td><select data-f="state">${this.stateOpts(l.comp, l.state)}</select></td>
                    <td>${textCell}</td></tr>`;
            });
            h += `</table>`;
        }
        h += `</div>`;

        /* 注册动作 */
        h += `<div class="uilib-card"><div class="uilib-ct">注册动作 <button class="uilib-btn sm" data-add="act">+ 添加</button></div>
        <div class="uilib-actlist">`;
        (p.on_action || []).forEach((oa, i) => {
            h += `<div class="uilib-actcard" data-i="${i}" data-t="act">
                <div class="uilib-acthead">
                    <select data-f="act">${actOpts(oa.act)}</select>
                    <span class="uilib-lbl">触发事件</span>
                    <select data-f="emit">${['（不触发）', ...this.state.events.map(e => e.id)].map(x => `<option value="${x === '（不触发）' ? '' : x}"${(oa.emit || '') === (x === '（不触发）' ? '' : x) ? ' selected' : ''}>${x}</option>`).join('')}</select>
                    <span class="uilib-lbl">跳转</span>
                    <select data-f="goto">${pageOpts(oa.goto || '')}</select>
                    <span style="flex:1"></span>
                    <button class="uilib-del" data-del="act" data-i="${i}">×</button>
                </div>
                <div class="uilib-actbody">${this.uiRows(oa, i, 'act')}</div>
            </div>`;
        });
        h += `</table></div>`;

        /* 事件响应 */
        h += `<div class="uilib-card"><div class="uilib-ct">响应事件 <button class="uilib-btn sm" data-add="evt">+ 添加</button></div>
        <div class="uilib-actlist">`;
        (p.on_event || []).forEach((oe, i) => {
            h += `<div class="uilib-actcard" data-i="${i}" data-t="evt">
                <div class="uilib-acthead">
                    <select data-f="evt">${evtOpts(oe.evt)}</select>
                    <span style="flex:1"></span>
                    <button class="uilib-del" data-del="evt" data-i="${i}">×</button>
                </div>
                <div class="uilib-actbody">${this.uiRows(oe, i, 'evt')}</div>
            </div>`;
        });
        h += `</div></div>`;

        /* 全局导航：哪个页面是设置页 + 超时，退出靠它回原页 */
        const nav = this.state.raw.nav || (this.state.raw.nav = { settingPage: 'PAGE_SETTING', timeoutMs: 8000, snapshot: 'loads' });
        h += `<div class="uilib-card"><div class="uilib-ct">导航 / 设置页</div><div class="uilib-grid">
            <label>设置页<select onchange="UiLibEditor.setNav('settingPage', this.value)">
              <option value="">（无）</option>
              ${this.state.pages.map(q => `<option value="${q.id}"${q.id === nav.settingPage ? ' selected' : ''}>${q.id}</option>`).join('')}
            </select></label>
            <label>超时(ms)<input onchange="UiLibEditor.setNav('timeoutMs', this.value)" value="${nav.timeoutMs || 8000}"></label>
            <label>现场快照<select onchange="UiLibEditor.setNav('snapshot', this.value)">
              <option value="loads"${nav.snapshot === 'loads' ? ' selected' : ''}>只存 loads（B）</option>
              <option value="all"${nav.snapshot === 'all' ? ' selected' : ''}>全量</option>
            </select></label>
            <label>本页是设置页<input type="checkbox" ${p.isSetting ? 'checked' : ''} onchange="UiLibEditor.setIsSetting(this.checked)"></label>
        </div></div>`;

        /* 分阶段（两点距这类多步界面） */
        if ((p.on_phase || []).length) {
            const phs = p.on_phase;
            h += `<div class="uilib-card"><div class="uilib-ct">分阶段 <span class="uilib-tip">进页从阶段 0 开始；动作行填「阶段」号只在该阶段生效</span></div>
              <table class="uilib-tb"><tr><th>阶段</th><th>名称</th><th>这一阶段的显示</th></tr>
              ${phs.map((x, i) => `<tr>
                <td>${x.ph | 0}</td>
                <td><input style="width:80px" value="${x.name || ''}" onchange="UiLibEditor.setPhaseName(${i},this.value)"></td>
                <td style="font-size:12px">${(x.ui || []).map(u => `${u.comp}:${u.eff}`).join('  ')}</td>
              </tr>`).join('')}
              </table>
              <div class="uilib-note" style="margin:2px 0">读法：${phs.map(x => `阶段${x.ph | 0}=${x.name || '?'}`).join(' → ')}，每测一次前进一阶段，最后点再按 SHOT 回到阶段 0。</div>
            </div>`;
        }

        /* 设置菜单：一屏固定菜单，项=参数 */
        if (p.isSetting) {
            const items = (p.menu && p.menu.items) || (p.menu = { items: [] }).items;
            h += `<div class="uilib-card"><div class="uilib-ct">设置菜单（${items.length} 项）</div>
              <table class="uilib-tb"><tr><th>#</th><th>项名</th><th>参数</th><th>值（逗号分隔）</th><th>看</th><th>显示组件</th><th>档位映射（来自装载表）</th><th></th></tr>
              ${items.map((it, i) => `<tr>
                <td>${i + 1}</td>
                <td><input style="width:64px" value="${it.name || ''}" onchange="UiLibEditor.setMenuItem(${i},'name',this.value)"></td>
                <td><select onchange="UiLibEditor.setMenuItem(${i},'param',this.value)">
                  <option value=""${!it.param ? ' selected' : ''}>（退出项）</option>
                  ${(this.state.raw.params || []).map(x => `<option value="${x.id}"${x.id === it.param ? ' selected' : ''}>${x.id}</option>`).join('')}
                </select></td>
                <td><input style="width:120px" value="${(it.values || []).join(',')}" onchange="UiLibEditor.setMenuItem(${i},'values',this.value)"></td>
                <td><b title="预览这一项" style="cursor:pointer" onclick="UiLibEditor.previewItem(${i})">👁</b></td>
                <td><select onchange="UiLibEditor.setMenuItem(${i},'view',this.value)">
                  ${[['main_display', '主显区文本'], ['player', 'player图标'], ['unit', 'unit图标'], ['', '（不显示）']].map(([v, t]) =>
                    `<option value="${v}"${((it.view && it.view.comp) || 'main_display') === v || (!it.view && v === 'main_display') ? ' selected' : ''}>${t}</option>`).join('')}
                </select></td>
                <td>${(it.view && it.view.mode === 'selector')
                    ? (() => {
                        const b = (p.loads || []).find(l => l.comp === it.view.comp && l.param === it.param && l.map);
                        return b ? `<span style="color:#7ee7a0">${b.map.map(v => v === null ? '熄' : v).join(',')}</span>`
                                 : '<span style="color:#ffb84d">未绑定→装载表加参数</span>';
                      })()
                    : '<span style="color:#5f6672">—</span>'}</td>
                <td><button class="uilib-del" onclick="UiLibEditor.delMenuItem(${i})">×</button></td>
              </tr>`).join('')}
              </table>
              <div class="uilib-note" style="margin:4px 0">${items.map((it, i) => `${i + 1}.${it.name || '?'}=${it.param || '退出'}[${(it.values || []).join('/')}]${it.view ? '→' + it.view.comp + (it.view.mode === 'selector' ? '[' + (it.view.map || []).join(',') + ']' : '(文本)') : ''}`).join('  ')}</div>
              <button class="uilib-btn sm" onclick="UiLibEditor.addMenuItem()">+ 加一项</button>
            </div>`;
        }

        h += `</div></div>`;

        box.innerHTML = h;
        this.bindDetail(box, p);
    },

    // 一行 = 一个组件变化；一个动作可挂多条
    uiRows(host, i, kind) {
        const list = host.ui || [];
        let h = '';
        if (!list.length) {
            h += `<div data-j="-1" class="uilib-effrow" style="display:flex;gap:4px;align-items:center;flex-wrap:wrap;margin:2px 0;">
                <select data-f="ucomp"><option value="">（不改）</option><optgroup label="改参数">${(this.state.params || []).map(x => `<option value="@${x.id}">@${x.id}</option>`).join('')}</optgroup><optgroup label="设置菜单"><option value="@menu">@menu（当前项）</option><option value="@menu_idx">@menu_idx（菜单行号）</option></optgroup>${Object.keys(this.state.components).map(c => `<option>${c}</option>`).join('')}</select>
                <span style="color:#5f6672">—</span></div>`;
        } else {
            list.forEach((u0, j) => {
                const u = this.normEff(u0);
                let whenSel = '';
                if (kind === 'evt') {
                    const ev = (this.state.events || []).find(x => x.id === host.evt);
                    let outs = (ev && ev.out) || [];
                    if (!outs.length) {   /* 旧事件 ID 已失效时，列出所有事件的字段 */
                        outs = [];
                        (this.state.events || []).forEach(x => (x.out || []).forEach(o => {
                            if (!outs.some(y => y.name === o.name)) outs.push(o);
                        }));
                    }
                    whenSel = `<select data-f="ufield" style="flex:0 0 96px"><option value="">（整条）</option>${
                        outs.map(o => `<option value="${o.name}"${o.name === u.field ? ' selected' : ''}>${o.name}${o.ok ? ' (ok)' : ''}</option>`).join('')}</select>
                        <select data-f="uwhen" style="flex:0 0 66px">${[['any','状态:总是'],['ok','成功'],['fail','失败']].map(([v,t]) => `<option value="${v}"${(u.when||'any')===v?' selected':''}>${t}</option>`).join('')}</select>
                        <select data-f="ucond" style="flex:0 0 84px" title="条件：参数为1才生效"><option value="">无条件</option>${
                          (this.state.params||[]).map(pp => `<option value="${pp.id}"${u.cond===pp.id?' selected':''}>若 ${pp.id}</option>`).join('')}</select>`;
                }
                h += `<div data-j="${j}" class="uilib-effrow" style="display:flex;gap:4px;align-items:center;flex-wrap:wrap;margin:2px 0;">
                    ${whenSel}
                    <select data-f="ucomp"><option value="">（不改）</option><optgroup label="改参数">${(this.state.params || []).map(x => `<option value="@${x.id}"${('@' + x.id) === u.comp ? ' selected' : ''}>@${x.id}</option>`).join('')}</optgroup><optgroup label="设置菜单"><option value="@menu"${'@menu' === u.comp ? ' selected' : ''}>@menu（当前项）</option><option value="@menu_idx"${'@menu_idx' === u.comp ? ' selected' : ''}>@menu_idx（菜单行号）</option></optgroup>${Object.keys(this.state.components).map(c => `<option${c === u.comp ? ' selected' : ''}>${c}</option>`).join('')}</select>
                    ${this.effCell(u.comp, u.eff)}
                    ${this.argCell(u.comp, u)}
                    ${this.seqCell(u.comp, u)}
                    ${this.targetCell(u.comp)}
                    ${kind === 'act' ? `<input data-f="uph" style="width:44px" value="${u.ph === undefined || u.ph === null ? '' : u.ph}" placeholder="阶段" title="只在这个阶段生效，空=任意阶段">` : ''}
                    ${kind === 'act' ? `<input data-f="urow" style="width:46px" value="${u.row !== undefined && u.row !== null ? u.row : ''}" placeholder="行" title="只有 menu_idx 等于这个值时才生效；空=任意行">` : ''}
                    <button class="uilib-del" data-del="ui" data-i="${i}" data-j="${j}">×</button></div>`;
            });
        }
        h += `<button class="uilib-btn sm" data-addui="${kind}" data-i="${i}" style="margin-top:2px;">+ 效果</button>`;
        return h;
    },

    /* ============ 效果（按组件类型） ============ */

    // 旧数据（state + op）→ 新数据（eff + arg）
    normEff(u) {
        if (!u || !u.comp) return u || {};
        if (!u.eff) {
            if (u.op === 'NEXT') { u.eff = 'NEXT'; u.arg = ''; }
            else { u.eff = 'STATE'; u.arg = u.state || 'SHOW'; }
            delete u.op; delete u.state;
        }
        return u;
    },

    // 每种组件能做什么
    effList(compName) {
        if (compName === '@menu') return [['CYCLE_VAL', '循环挡位'], ['SET_DEF', '恢复默认'], ['EXIT', '保存退出'], ['NEXT_ITEM', '下一项'], ['NEXT_VALUE', '下一值']];
        if (compName === '@menu_idx') return [['CYCLE', '循环行']];
        if (compName && compName.charAt(0) === '@') return [['CYCLE', '循环挡位'], ['TOGGLE', '翻转'], ['SET', '设为'], ['SET0', '设为 0'], ['SET1', '设为 1']];
        const c = this.state.components[compName] || {};
        if (!compName) return [];
        if (c.type === 'Line') return [['VALUE', '显示值'], ['TEXT', '显示文本'], ['NEXT', '循环切档'], ['OFF', '关闭'], ['BLINK', '闪烁'], ['STATE', '显示状态']];
        if (c.type === 'Selector') return [['NEXT', '循环切档'], ['SET', '选定档'], ['BLINK', '闪烁'], ['STATE', '显示状态']];
        return [['NEXT', '循环切档'], ['ON', '点亮'], ['OFF', '熄灭'], ['TOGGLE', '翻转'], ['BLINK', '闪烁'], ['STATE', '显示状态']];
    },

    defaultArg(compName, eff) {
        if (eff === 'VALUE') return this.SRCS_FULL[1] || 'SRC_DIST_LINE';
        if (eff === 'TEXT') return '';
        if (eff === 'SET') return (this.state.components[compName]?.options || [])[0]?.key || '';
        if (eff === 'STATE') return 'SHOW';
        if (eff === 'BLINK') return '';
        return '';
    },

    effCell(compName, eff) {
        if (!compName) return '<span style="color:#5f6672">—</span>';
        const list = this.effList(compName);
        return `<select data-f="ueff">${list.map(([k, n]) => `<option value="${k}"${k === (eff || list[0][0]) ? ' selected' : ''}>${n}</option>`).join('')}</select>`;
    },

    /* 循环挡位的「挡位序列」：值列表 = 循环到第几档就取第几个 */
    seqCell(compName, u) {
        if (!compName || compName.charAt(0) !== '@' || compName === '@menu' || compName === '@menu_idx') return '';
        const eff = (u && u.eff) || '';
        if (eff !== 'CYCLE') return '';
        const pk = compName.slice(1);
        const it = (this.state.raw && this.state.raw.pages || []).flatMap(x => (x.menu && x.menu.items) || []).find(i => i.param === pk);
        const seq = (u && u.seq) || (it && it.values) || [];
        return `<input data-f="useq" style="min-width:130px" value="${seq.join(',')}" placeholder="man,woman,manpro,womanpro" title="挡位序列：循环挡位依次取这些值，档数=个数">`;
    },

    /* 这个参数改到哪些组件（只读，从装载表反查） */
    targetCell(compName) {
        if (!compName || compName.charAt(0) !== '@') return '';
        if (compName === '@menu' || compName === '@menu_idx') return '';
        const pk = compName.slice(1);
        const hits = [];
        (this.state.pages || []).forEach(pg => (pg.loads || []).forEach(l => {
            if (l.param === pk && !hits.includes(l.comp)) hits.push(l.comp);
        }));
        if (!hits.length) {
            /* 没绑组件的参数：看它是不是设置菜单里的文本项 */
            let mv = null;
            (this.state.pages || []).forEach(pg => (pg.menu && pg.menu.items || []).forEach(it => {
                if (it.param === pk && it.view && it.view.comp) mv = it.view.comp;
            }));
            if (mv) return `<span style="color:#9ad;font-size:11px">→ ${mv}（菜单文本）</span>`;
            return '<span style="color:#ffb84d;font-size:11px">未绑定组件</span>';
        }
        return `<span style="color:#7ee7a0;font-size:11px">→ ${hits.join(',')}</span>`;
    },

    argCell(compName, u) {
        if (!compName) return '<span style="color:#5f6672">—</span>';
        if (compName.charAt(0) === '@') return `<span style="color:#5f6672;font-size:11px;">全局参数</span>`;
        if (u && u.field && (u.eff === 'VALUE' || u.eff === 'SET')) {
            return `<span class="uilib-tag" style="display:inline-block;padding:1px 6px;border:1px solid #4caf50;border-radius:3px;color:#4ade80;font-size:11px;">= ${u.field}（事件结果）</span>`;
        }
        const eff = u.eff || this.effList(compName)[0][0];
        if (eff === 'VALUE') {
            const list = this.SRCS_FULL.filter(x => x !== 'SRC_NONE');
            return `<select data-f="uarg">${list.map(x => `<option${x === u.arg ? ' selected' : ''}>${x}</option>`).join('')}</select>`;
        }
        if (eff === 'TEXT') {
            return `<input data-f="utext" value="${String(u.text || '').replace(/"/g, '&quot;')}" placeholder="如 12.5 / CAL" style="width:110px">`;
        }
        if (eff === 'SET') {
            const compDef = this.state.components[compName] || {};
            if (compDef.type === 'Group') {
                const sts = compDef.states || [];
                return `<select data-f="uarg">${sts.map(x => `<option value="${x.value}"${String(x.value) === String(u.arg) ? ' selected' : ''}>${x.note}（${x.value}）</option>`).join('')}</select>`;
            }
            const opts = (compDef.options || []);
            return `<select data-f="uarg">${opts.map(o => `<option value="${o.value}"${String(o.value) === String(u.arg) ? ' selected' : ''}>${o.key}（${o.value}）</option>`).join('')}</select>`;
        }
        if (eff === 'NEXT') {
            const isLine = (this.state.components[compName] || {}).type === 'Line';
            const cyc = Array.isArray(u.cycle) ? u.cycle : [];
            let h = '';
            if (isLine) {
                cyc.forEach((it, ci) => {
                    const kind = it.kind || 'text';
                    h += `<div data-cj="${ci}" class="uilib-cycrow">
                        <span class="uilib-cycno">${ci + 1}</span>
                        <select data-f="uckind"><option value="text"${kind === 'text' ? ' selected' : ''}>文本</option><option value="src"${kind === 'src' ? ' selected' : ''}>数据源</option><option value="blank"${kind === 'blank' ? ' selected' : ''}>空白</option></select>
                        ${kind === 'blank' ? '<span class="uilib-cycempty">全灭</span>'
                          : kind === 'src'
                          ? `<select data-f="ucval">${this.SRCS_FULL.filter(x => x !== 'SRC_NONE').map(x => `<option${x === it.v ? ' selected' : ''}>${x}</option>`).join('')}</select>`
                          : `<input data-f="ucval" value="${String(it.v || '').replace(/"/g, '&quot;')}" placeholder="12.5 / CAL">`}
                        <b class="uilib-cycdel" data-cycrem="${ci}">×</b></div>`;
                });
            } else {
                const isIcon = (this.state.components[compName] || {}).type === 'Icon';
                cyc.forEach((k, ci) => {
                    h += `<div data-cj="${ci}" class="uilib-cycrow">
                        <span class="uilib-cycno">${ci + 1}</span>
                        <select data-f="ucval">${(isIcon ? ['ON', 'OFF'] : [k]).map(x => `<option${x === k ? ' selected' : ''}>${x}</option>`).join('')}</select>
                        <b class="uilib-cycdel" data-cycrem="${ci}">×</b></div>`;
                });
            }
            if (!cyc.length) h += '<span class="uilib-cycempty">还没加档</span>';
            h += `<button class="uilib-btn sm" data-cycadd="${isLine ? 'line' : 'sel'}" style="margin-top:3px;">+ 添加档</button>`;
            return h;
        }
        if (eff === 'STATE') {
            return `<select data-f="uarg">${this.STATES.map(s => `<option${s === u.arg ? ' selected' : ''}>${s}${s === 'ALL' ? '（全显）' : ''}</option>`).join('')}</select>`;
        }
        return '<span style="color:#5f6672">—</span>';
    },

    bindDetail(box, p) {
        this._curPage = p;          /* 委托事件要用最新的页对象，不能闭包旧 p */
        const flag = () => { this.markDirty(); };

        box.querySelectorAll('[data-f]').forEach(el => {
            el.addEventListener('change', () => {
                const tr = el.closest('[data-t]') || el.closest('tr');
                const f = el.dataset.f;
                const val = el.value;
                if (!tr) {                       // 界面属性
                    if (f === 'id') { const old = p.id; p.id = val; this.state.selPage = val;
                        this.state.pages.forEach(q => { if (q.parent === old) q.parent = val; }); }
                    else if (f === 'level') p.level = parseInt(val, 10);
                    else if (f === 'parent') p.parent = val || null;
                    else p[f] = val;
                    flag(); this.render(); return;
                }
                const i = parseInt(tr.dataset.i, 10), t = tr.dataset.t;
                if (t === 'load') {
                    const l = p.loads[i];
                    if (f === 'comp') l.comp = val;
                    else if (f === 'bind') l.bind = val;
                    else if (f === 'param') { if (val) l.param = val; else { delete l.param; delete l.when; delete l.map; } }
                    else if (f === 'when') { if (val === '') delete l.when; else l.when = parseInt(val, 10) || 0; }
                    else if (f === 'map') {
                        if (!val.trim()) delete l.map;
                        else l.map = val.split(',').map(x => x.trim() === '熄' ? null : (parseInt(x, 10) || 0));
                    }
                    else if (f === 'state') l.state = val;
                    else l.text = val;
                } else if (t === 'prm') {
                    const pr = this.state.params[i];
                    if (f === 'pid') pr.id = val;
                    else if (f === 'ptype') pr.type = val;
                    else if (f === 'pdef') pr.default = parseInt(val, 10) || 0;
                    else if (f === 'pnote') pr.note = val;
                } else if (t === 'act') {
                    const oa = p.on_action[i];
                    if (f === 'act') oa.act = val;
                    else if (f === 'emit') oa.emit = val || null;
                    else if (f === 'goto') oa.goto = val || null;
                    else {
                        const jw = el.closest('[data-j]');
                        let j = jw ? parseInt(jw.dataset.j, 10) : 0;
                        if (j < 0) { oa.ui = [{}]; j = 0; }
                        if (!oa.ui || !oa.ui.length) oa.ui = [{}];
                        if (!oa.ui[j]) oa.ui[j] = {};
                        const u = oa.ui[j];
                        if (f === 'ucomp') {
                            if (!val) { oa.ui.splice(j, 1); }
                            else { u.comp = val; const d = this.effList(val)[0]; u.eff = d[0]; u.arg = this.defaultArg(val, d[0]); delete u.op; delete u.state; }
                        }
                        else if (f === 'ueff') {
                            u.eff = val; u.arg = this.defaultArg(u.comp, val);
                            if (val === 'NEXT' && !Array.isArray(u.cycle)) u.cycle = [];
                            /* 切到「循环挡位」时，挡位序列自动从菜单项带出来 */
                            if (val === 'CYCLE' && u.comp && u.comp.charAt(0) === '@') {
                                const pk = u.comp.slice(1);
                                const it = (this.state.pages || []).flatMap(x => (x.menu && x.menu.items) || []).find(i => i.param === pk);
                                if (it && it.values && it.values.length) { u.seq = it.values.slice(); u.arg = String(it.values.length); }
                            }
                        }
                        else if (f === 'uarg') u.arg = val;
                        else if (f === 'urow') { if (val === '') delete u.row; else u.row = parseInt(val, 10) || 0; }
                        else if (f === 'uph') { if (val === '') delete u.ph; else u.ph = parseInt(val, 10) || 0; }
                        else if (f === 'useq') {
                            const arr = val.split(',').map(x => x.trim()).filter(Boolean);
                            if (!arr.length) { delete u.seq; delete u.arg; }
                            else { u.seq = arr; u.arg = String(arr.length); }
                        }
                        else if (f === 'ufield') u.field = val;
                        else if (f === 'uwhen') u.when = val;
                        else if (f === 'ucond') u.cond = val;
                        else if (f === 'ucyc') {
                            const isLine = (this.state.components[u.comp] || {}).type === 'Line';
                            const parts = val.split(isLine ? ',' : '|').map(x => x.trim());
                            u.cycle = parts.filter(x => x !== '').map(x => {
                                if (!isLine) return x;
                                if (x === '_') return { kind: 'blank', v: '' };
                                if (x.charAt(0) === '@') return { kind: 'src', v: x.slice(1) };
                                return { kind: 'text', v: x };
                            });
                        }
                        else if (f === 'uckind' || f === 'ucval') {
                            const cj = el.closest('[data-cj]'); if (!cj) return;
                            const ci = parseInt(cj.dataset.cj, 10);
                            u.cycle = u.cycle || []; u.cycle[ci] = u.cycle[ci] || { kind: 'text', v: '' };
                            if (f === 'uckind') u.cycle[ci].kind = val; else u.cycle[ci].v = val;
                        }
                    }
                } else {
                    const oe = p.on_event[i];
                    if (f === 'evt') {
                        oe.evt = val;
                        const ev2 = (this.state.events || []).find(x => x.id === val);
                        const outs2 = (ev2 && ev2.out) || [];
                        const old2 = oe.ui || [];
                        oe.ui = outs2.map(o => {
                            const prev = old2.find(x => x && x.field === o.name) || {};
                            return { field: o.name, when: prev.when || 'ok', comp: prev.comp || '', eff: prev.eff || '', arg: prev.arg || '', text: prev.text || '' };
                        });
                        flag(); this.render(); return;
                    }
                    else {
                        const jw = el.closest('[data-j]');
                        let j = jw ? parseInt(jw.dataset.j, 10) : 0;
                        if (j < 0) { oe.ui = [{}]; j = 0; }
                        if (!oe.ui || !oe.ui.length) oe.ui = [{}];
                        if (!oe.ui[j]) oe.ui[j] = {};
                        const u = oe.ui[j];
                        if (f === 'ucomp') {
                            if (!val) { oe.ui.splice(j, 1); }
                            else { u.comp = val; const d = this.effList(val)[0]; u.eff = d[0]; u.arg = this.defaultArg(val, d[0]); delete u.op; delete u.state; }
                        }
                        else if (f === 'ueff') {
                            u.eff = val; u.arg = this.defaultArg(u.comp, val);
                            if (val === 'NEXT' && !Array.isArray(u.cycle)) u.cycle = [];
                            /* 切到「循环挡位」时，挡位序列自动从菜单项带出来 */
                            if (val === 'CYCLE' && u.comp && u.comp.charAt(0) === '@') {
                                const pk = u.comp.slice(1);
                                const it = (this.state.pages || []).flatMap(x => (x.menu && x.menu.items) || []).find(i => i.param === pk);
                                if (it && it.values && it.values.length) { u.seq = it.values.slice(); u.arg = String(it.values.length); }
                            }
                        }
                        else if (f === 'uarg') u.arg = val;
                        else if (f === 'urow') { if (val === '') delete u.row; else u.row = parseInt(val, 10) || 0; }
                        else if (f === 'uph') { if (val === '') delete u.ph; else u.ph = parseInt(val, 10) || 0; }
                        else if (f === 'useq') {
                            const arr = val.split(',').map(x => x.trim()).filter(Boolean);
                            if (!arr.length) { delete u.seq; delete u.arg; }
                            else { u.seq = arr; u.arg = String(arr.length); }
                        }
                        else if (f === 'ufield') u.field = val;
                        else if (f === 'uwhen') u.when = val;
                        else if (f === 'ucond') u.cond = val;
                        else if (f === 'ucyc') {
                            const isLine = (this.state.components[u.comp] || {}).type === 'Line';
                            const parts = val.split(isLine ? ',' : '|').map(x => x.trim());
                            u.cycle = parts.filter(x => x !== '').map(x => {
                                if (!isLine) return x;
                                if (x === '_') return { kind: 'blank', v: '' };
                                if (x.charAt(0) === '@') return { kind: 'src', v: x.slice(1) };
                                return { kind: 'text', v: x };
                            });
                        }
                        else if (f === 'uckind' || f === 'ucval') {
                            const cj = el.closest('[data-cj]'); if (!cj) return;
                            const ci = parseInt(cj.dataset.cj, 10);
                            u.cycle = u.cycle || []; u.cycle[ci] = u.cycle[ci] || { kind: 'text', v: '' };
                            if (f === 'uckind') u.cycle[ci].kind = val; else u.cycle[ci].v = val;
                        }
                    }
                }
                flag();
                this.render();          // 改了数据源/状态/档位 → 立刻重绘预览
            });
        });

        // 行内文本：边打字边刷新预览（不整页重绘，避免丢焦点）
        box.querySelectorAll('input[data-f="utext"]').forEach(el => {
            el.addEventListener('input', () => {
                const tr = el.closest('[data-t]') || el.closest('tr');
                if (!tr) return;
                const i = parseInt(tr.dataset.i, 10), t = tr.dataset.t;
                const host = t === 'act' ? p.on_action[i] : p.on_event[i];
                if (host?.ui?.[0]) host.ui[0].text = el.value;
                flag();
            });
        });
        // 档位：直接写 sel 数值（和组件选项同一套值，不再存文本）
        box.querySelectorAll('select[data-f="sel"]').forEach(el => {
            el.addEventListener('change', () => {
                const tr = el.closest('[data-t]') || el.closest('tr');
                if (!tr || tr.dataset.t !== 'load') return;
                const i = parseInt(tr.dataset.i, 10);
                if (p.loads[i]) { p.loads[i].sel = Number(el.value); delete p.loads[i].text; }
                flag();
                this.renderPreview();
            });
        });

        box.querySelectorAll('input[data-f="text"]').forEach(el => {
            el.addEventListener('input', () => {
                const tr = el.closest('[data-t]') || el.closest('tr');
                if (!tr || tr.dataset.t !== 'load') return;
                const i = parseInt(tr.dataset.i, 10);
                if (p.loads[i]) p.loads[i].text = el.value;
                flag();
                this.renderPreview();
            });
        });

        // 全选 / 清空 / 反选
        box.querySelectorAll('[data-all]').forEach(btn => {
            btn.addEventListener('click', () => {
                const names = Object.keys(this.state.components);
                const has = (n) => (p.loads || []).some(l => l.comp === n);
                if (btn.dataset.all === 'select') {
                    p.loads = p.loads || [];
                    names.forEach(n => { if (!has(n)) p.loads.push(Object.assign({ comp: n }, this.compDefault(n))); });
                } else if (btn.dataset.all === 'clear') {
                    p.loads = [];
                } else {
                    const old = new Map((p.loads || []).map(l => [l.comp, l]));
                    p.loads = names.filter(n => !old.has(n))
                        .map(n => Object.assign({ comp: n }, this.compDefault(n)));
                }
                flag(); this.render();
            });
        });

        // 按类型整组选中 / 取消
        box.querySelectorAll('[data-ty]').forEach(btn => {
            btn.addEventListener('click', () => {
                const ty = btn.dataset.ty;
                const of = Object.entries(this.state.components).filter(([, c]) => c.type === ty).map(([n]) => n);
                const allOn = of.length && of.every(n => (p.loads || []).some(l => l.comp === n));
                p.loads = p.loads || [];
                if (allOn) {
                    p.loads = p.loads.filter(l => !of.includes(l.comp));
                } else {
                    of.forEach(n => { if (!p.loads.some(l => l.comp === n)) p.loads.push(Object.assign({ comp: n }, this.compDefault(n))); });
                }
                flag(); this.render();
            });
        });

        box.querySelectorAll('[data-comp]').forEach(el => {
            el.addEventListener('change', () => {
                const name = el.dataset.comp;
                p.loads = p.loads || [];
                if (el.checked) {
                    if (!p.loads.some(l => l.comp === name)) p.loads.push(Object.assign({ comp: name }, this.compDefault(name)));
                } else {
                    p.loads = p.loads.filter(l => l.comp !== name);
                }
                flag(); this.render();
            });
        });

        box.querySelectorAll('[data-k]').forEach(el => {
            el.addEventListener('change', () => {
                p.keymask = p.keymask || [];
                const k = el.dataset.k;
                if (el.checked) { if (!p.keymask.includes(k)) p.keymask.push(k); }
                else p.keymask = p.keymask.filter(x => x !== k);
                flag(); this.render();
            });
        });

        box.querySelectorAll('[data-cycadd]').forEach(b => {
            b.addEventListener('click', () => {
                const row = b.closest('[data-j]'), tr = b.closest('[data-t]') || b.closest('tr');
                const i = parseInt(tr.dataset.i, 10), j = parseInt(row.dataset.j, 10);
                const host = tr.dataset.t === 'act' ? p.on_action[i] : p.on_event[i];
                const u = host.ui[j];
                if (b.dataset.cycadd === 'line') {
                    u.cycle = u.cycle || [];
                    u.cycle.push({ kind: 'text', v: '' });
                    flag(); this.render(); return;
                }
                const sel = row.querySelector('[data-f="ucycpick"]');
                if (!sel) return;
                u.cycle = u.cycle || [];
                u.cycle.push(sel.value);
                flag(); this.render();
            });
        });
        box.querySelectorAll('[data-cycrem]').forEach(b => {
            b.addEventListener('click', () => {
                const row = b.closest('[data-j]'), tr = b.closest('[data-t]') || b.closest('tr');
                const i = parseInt(tr.dataset.i, 10), j = parseInt(row.dataset.j, 10);
                const host = tr.dataset.t === 'act' ? p.on_action[i] : p.on_event[i];
                host.ui[j].cycle.splice(parseInt(b.dataset.cycrem, 10), 1);
                flag(); this.render();
            });
        });
        box.querySelectorAll('[data-addui]').forEach(b => {
            b.addEventListener('click', () => {
                const k = b.dataset.addui, idx = parseInt(b.dataset.i, 10);
                const host = k === 'act' ? p.on_action[idx] : p.on_event[idx];
                host.ui = (host.ui || []).filter(x => x && x.comp);
                host.ui.push({});
                flag(); this.render();
            });
        });
        if (!box._cycBound) {
            box._cycBound = true;
            box.addEventListener('click', (e) => {
                const addBtn = e.target.closest('[data-cycadd]');
                const delBtn = e.target.closest('[data-cycrem]');
                if (!addBtn && !delBtn) return;
                const card = (addBtn || delBtn).closest('[data-t]');
                const row = (addBtn || delBtn).closest('[data-j]');
                if (!card || !row) return;
                const i = parseInt(card.dataset.i, 10), j = parseInt(row.dataset.j, 10);
                const pg = this._curPage;
                const host = card.dataset.t === 'act' ? pg.on_action[i] : pg.on_event[i];
                if (!host) return;
                host.ui = host.ui || [];
                if (!host.ui[j]) return;      /* 这行还没选组件，先选组件 */
                const u = host.ui[j];
                u.cycle = Array.isArray(u.cycle) ? u.cycle : [];
                if (addBtn) {
                    const isLine = (this.state.components[u.comp] || {}).type === 'Line';
                    if (isLine) u.cycle.push({ kind: 'text', v: '' });
                    else {
                        const c0 = this.state.components[u.comp] || {};
                        if (c0.type === 'Icon') {
                            u.cycle.push(u.cycle.length % 2 === 0 ? 'ON' : 'OFF');
                        } else {
                            const next = (c0.options || []).map(o => o.key).find(k => !u.cycle.includes(k));
                            if (next) u.cycle.push(next);
                        }
                    }
                } else {
                    u.cycle.splice(parseInt(delBtn.dataset.cycrem, 10), 1);
                }
                flag(); this.render();
            });
        }

        box.querySelectorAll('[data-add]').forEach(b => {
            b.addEventListener('click', () => {
                const t = b.dataset.add;
                if (t === 'prm') { this.state.params = this.state.params || []; this.state.params.push({ id: 'p_new', type: 'bit', default: 0, note: '' }); }
                if (t === 'act') { p.on_action = p.on_action || []; p.on_action.push({ act: this.state.actions[0]?.id || '', goto: null, ui: [] }); }
                if (t === 'evt') { p.on_event = p.on_event || []; p.on_event.push({ evt: this.state.events[0]?.id || '', ui: [] }); }
                if (t === 'addui') {
                    const k = b.dataset.addui, idx = parseInt(b.dataset.i, 10);
                    const host = k === 'act' ? p.on_action[idx] : p.on_event[idx];
                    host.ui = (host.ui || []).filter(x => x && x.comp);
                    host.ui.push({});
                }
                flag(); this.render();
            });
        });

        box.querySelectorAll('[data-del]').forEach(b => {
            b.addEventListener('click', () => {
                const t = b.dataset.del, i = parseInt(b.dataset.i, 10);
                if (t === 'act') p.on_action.splice(i, 1);
                if (t === 'evt') p.on_event.splice(i, 1);
                if (t === 'prm') this.state.params.splice(i, 1);
                if (t === 'ui') {
                    const j = parseInt(b.dataset.j, 10);
                    const tr2 = b.closest('[data-t]') || b.closest('tr');
                    const host2 = tr2.dataset.t === 'act' ? p.on_action[i] : p.on_event[i];
                    host2.ui.splice(j, 1);
                }
                flag(); this.render();
            });
        });
    },

    /* ----- 动作库 ----- */
    renderActions() {
        const box = document.getElementById('uilib-pane-actions');
        if (!box) return;
        let h = `<div class="uilib-card"><div class="uilib-ct">动作库 <button class="uilib-btn sm" id="uilib-add-act">+ 新建动作</button></div>
        <table class="uilib-tb"><tr><th>ID</th><th>来源</th><th>键/参数</th><th>边沿</th><th>条件</th><th>发事件</th><th></th></tr>`;
        this.state.actions.forEach((a, i) => {
            h += `<tr data-i="${i}">
              <td><input data-f="id" value="${a.id}"></td>
              <td><select data-f="src">${this.SRCS.map(s => `<option${s === a.src ? ' selected' : ''}>${s}</option>`).join('')}</select></td>
              <td><input data-f="key" value="${a.key || ''}" placeholder="SHOT/ms/阈值"></td>
              <td><input data-f="edge" value="${a.edge || ''}" placeholder="SHORT/LONG2S"></td>
              <td><select data-f="cond">${this.CONDS.map(c => `<option${c === a.cond ? ' selected' : ''}>${c}</option>`).join('')}</select></td>
              <td><input data-f="emit" value="${(a.emit || []).join(',')}" placeholder="EVT_x"></td>
              <td><button class="uilib-del" data-i="${i}">×</button></td></tr>`;
        });
        h += `</table></div>`;
        box.innerHTML = h;
        box.querySelectorAll('tr[data-i] [data-f]').forEach(el => el.addEventListener('change', () => {
            const i = parseInt(el.closest('tr').dataset.i, 10), a = this.state.actions[i], f = el.dataset.f;
            if (f === 'emit') a.emit = el.value.split(',').map(s => s.trim()).filter(Boolean);
            else a[f] = el.value;
            this.state.dirty = true;
        }));
        box.querySelectorAll('.uilib-del').forEach(b => b.addEventListener('click', () => {
            this.state.actions.splice(parseInt(b.dataset.i, 10), 1); this.state.dirty = true; this.render();
        }));
        document.getElementById('uilib-add-act')?.addEventListener('click', () => {
            this.state.actions.push({ id: 'ACT_NEW_' + (this.state.actions.length + 1), src: 'KEY', key: 'SHOT', edge: 'SHORT', cond: 'ALWAYS', emit: [] });
            this.state.dirty = true; this.render();
        });
    },

    /* ----- 事件库 ----- */
    /* 参数 ↔ 界面 ↔ 组件 对应表：一行一个参数，列出它在哪些界面被谁用 */
    paramMatrix() {
        const bindMap = { SRC_CFG_PLAYER: 'club_model', SRC_CFG_UNIT: 'unit_yd' };
        const rows = [];
        (this.state.params || []).forEach(pr => {
            const hits = [];
            (this.state.pages || []).forEach(pg => {
                (pg.menu && pg.menu.items ? pg.menu.items : []).forEach(it => {
                    if (it.param !== pr.id) return;
                    const c = it.view ? it.view.comp : 'main_display';
                    hits.push(`${pg.id}·菜单→${c}`);
                });
                (pg.loads || []).forEach(l => {
                    if (l.param === pr.id) hits.push(`${pg.id}·绑定→${l.comp}`);
                    else if (bindMap[l.bind] === pr.id) hits.push(`${pg.id}·数据源→${l.comp}`);
                });
            });
            const uniq = Array.from(new Set(hits));
            rows.push(`<tr><td><b>${pr.id}</b></td><td>${pr.type || 'bit'}</td><td>${pr.default}</td><td>${uniq.length}</td><td style="font-size:12px">${uniq.join('　') || '<span style="opacity:.5">未被引用</span>'}</td></tr>`);
        });
        return `<div class="uilib-card"><div class="uilib-ct">参数对应总览（参数 → 界面 → 组件）</div>
          <table class="uilib-tb"><tr><th>参数</th><th>类型</th><th>默认</th><th>引用数</th><th>在哪些界面被谁用</th></tr>${rows.join('')}</table>
          <div class="uilib-note" style="margin:4px 0">来源：菜单项 view.comp + loads 的「参数绑定」列（+ 数据源 SRC_CFG_*）。</div></div>`;
    },

    renderParams() {
        const box = document.getElementById('uilib-pane-params');
        if (!box) return;
        let h = this.paramMatrix() + `<div class="uilib-card"><div class="uilib-ct">参数库（全局标志位 / 事件入参）
            <button class="uilib-btn sm" data-add="prm">+ 添加参数</button></div>
        <table class="uilib-tb"><tr><th>名称</th><th>分组</th><th>类型</th><th>默认</th><th>说明</th><th></th></tr>`;
        (this.state.params || []).forEach((pr, i) => {
            h += `<tr data-i="${i}" data-t="prm">
                <td><input data-f="pid" value="${pr.id || ''}" style="width:110px"></td>
                <td><select data-f="pgrp">${['测距', '显示', '系统'].map(g => `<option${g === (pr.group || '测距') ? ' selected' : ''}>${g}</option>`).join('')}</select></td>
                <td><select data-f="ptype">${['bit', 'i16'].map(t => `<option${t === pr.type ? ' selected' : ''}>${t}</option>`).join('')}</select></td>
                <td><input data-f="pdef" type="number" value="${pr.default ?? 0}" style="width:60px"></td>
                <td><input data-f="pnote" value="${pr.note || ''}"></td>
                <td><button class="uilib-del" data-del="prm" data-i="${i}">×</button></td></tr>`;
        });
        h += `</table>
        <div style="font-size:11px;color:#5f6672;margin-top:6px">
        动作可改（翻转/设 0/设 1），事件读它当入参：EVT_MEAS 读 mode / slope_on / ai_on。
        </div></div>`;
        box.innerHTML = h;
        this.bindParams(box);
    },

    bindParams(box) {
        box.querySelectorAll('[data-f]').forEach(el => {
            el.addEventListener('change', () => {
                const tr = el.closest('[data-t]');
                if (!tr || tr.dataset.t !== 'prm') return;
                const pr = this.state.params[parseInt(tr.dataset.i, 10)];
                const f = el.dataset.f, val = el.value;
                if (f === 'pid') pr.id = val;
                else if (f === 'pgrp') pr.group = val;
                else if (f === 'ptype') pr.type = val;
                else if (f === 'pdef') pr.default = parseInt(val, 10) || 0;
                else if (f === 'pnote') pr.note = val;
                this.markDirty();
            });
        });
        box.querySelectorAll('[data-del]').forEach(b => {
            b.addEventListener('click', () => {
                this.state.params.splice(parseInt(b.dataset.i, 10), 1);
                this.markDirty(); this.render();
            });
        });
        box.querySelectorAll('[data-add]').forEach(b => {
            b.addEventListener('click', () => {
                this.state.params = this.state.params || [];
                this.state.params.push({ id: 'p_new', group: '测距', type: 'bit', default: 0, note: '' });
                this.markDirty(); this.render();
            });
        });
    },

    renderEvents() {
        const box = document.getElementById('uilib-pane-events');
        if (!box) return;
        let h = `<div class="uilib-card"><div class="uilib-ct">事件库（只负责抛出结果，不碰组件）</div>`;
        (this.state.events || []).forEach((ev, i) => {
            h += `<div class="uilib-actcard" data-i="${i}" data-t="evtdef" style="margin-bottom:10px">
                <div class="uilib-acthead">
                    <input data-f="eid" value="${ev.id}" style="width:140px">
                    <span class="uilib-lbl">说明</span>
                    <input data-f="enote" value="${ev.note || ''}" style="flex:1">
                </div>
                <div style="display:flex;gap:16px;align-items:flex-start;flex-wrap:wrap">
                    <div style="min-width:220px">
                        <div class="uilib-lbl" style="margin:4px 0">入参</div>
                        <table class="uilib-tb"><tr><th>名称</th><th>来自参数</th></tr>
                        ${(ev.in || []).map((x, k) => `<tr data-i="${k}" data-t="evin">
                            <td><input data-f="inname" value="${x.name}" style="width:90px"></td>
                            <td><select data-f="infrom">${['(无)', ...(this.state.params || []).map(p => p.id)].map(p => `<option${(x.from || '(无)') === p ? ' selected' : ''}>${p}</option>`).join('')}</select></td></tr>`).join('')}
                        </table>
                    </div>
                    <div style="min-width:320px;flex:1">
                        <div class="uilib-lbl" style="margin:4px 0">结果参数表（status + value）</div>
                        <table class="uilib-tb"><tr><th>字段</th><th>status</th><th>单位</th></tr>
                        ${(ev.out || []).map((o, k) => `<tr data-i="${k}" data-t="evout">
                            <td><input data-f="outname" value="${o.name}" style="width:100px"></td>
                            <td><select data-f="outok"><option value="1"${o.ok ? ' selected' : ''}>有 ok</option><option value="0"${!o.ok ? ' selected' : ''}>无</option></select></td>
                            <td><input data-f="outunit" value="${o.unit || ''}" style="width:50px"></td></tr>`).join('')}
                        </table>
                    </div>
                </div>
                <div style="font-size:11px;color:#5f6672;margin-top:6px">
                    组件怎么变 → 到「界面 → 响应事件」里按字段绑定。
                </div>
            </div>`;
        });
        h += `</div>`;
        box.innerHTML = h;

        box.querySelectorAll('[data-f]').forEach(el => {
            el.addEventListener('change', () => {
                const tr = el.closest('[data-t]'), card = el.closest('[data-t="evtdef"]');
                if (!card) return;
                const ev = this.state.events[parseInt(card.dataset.i, 10)];
                const f = el.dataset.f, val = el.value;
                if (f === 'eid') ev.id = val;
                else if (f === 'enote') ev.note = val;
                else if (!tr) return;
                else if (tr.dataset.t === 'evin') {
                    const x = ev.in[parseInt(tr.dataset.i, 10)];
                    if (f === 'inname') x.name = val; else if (f === 'infrom') x.from = val;
                } else if (tr.dataset.t === 'evout') {
                    const o = ev.out[parseInt(tr.dataset.i, 10)];
                    if (f === 'outname') o.name = val;
                    else if (f === 'outok') o.ok = parseInt(val, 10);
                    else if (f === 'outunit') o.unit = val;
                }
                this.markDirty();
            });
        });
    },
    /* ================= 屏幕预览 ================= */
    _pj: null,
    _elemByName: null,
    _showDim: true,
    _forceAll: false,
    _prevToken: 0,
    _prevStage: 'menu',      /* menu=停留中 / exit=退出后（返回页） */
    setPrevStage(v) { this._prevStage = v; this.render(); this.renderPreview(); },

    toggleDim() { this._showDim = !this._showDim; this.renderPreview(); },

    // 全亮：不看组件档位，直接把屏上所有元素点亮（等于上电自检 187 段）
    toggleAll() {
        this._forceAll = !this._forceAll;   // 兼容旧调用

        const b = [...document.querySelectorAll('button')].find(x => x.textContent === '全亮');
        if (b) { b.style.borderColor = this._forceAll ? '#00ff88' : ''; b.style.color = this._forceAll ? '#00ff88' : ''; }
        this.renderPreview();
    },

    async ensureProject(force) {
        if (this._pj && !force) return this._pj;
        try {
            const d = await DeviceConfigManager.loadConfig('lcd', null, { useCache: false });
            this._pj = d;
            this._elemByName = {};
            (d.elements || []).forEach(e => { this._elemByName[e.name] = e; });
            console.log('[UiLibEditor] 工程加载:', (d.elements || []).length, '元素');
            this._elemSeg = this._buildElemSeg(d);
        } catch (e) {
            console.warn('[UiLibEditor] 工程加载失败', e);
        }
        return this._pj;
    },

    /* ---------- 统一引擎 ---------- */
    _buildElemSeg(d) {
        const map = {};
        const add = (n, v) => {
            if (!n || v === undefined || v === null) return;
            const x = parseInt(v, 10);
            if (isNaN(x)) return;
            (map[n] = map[n] || []);
            if (!map[n].includes(x)) map[n].push(x);
        };
        (d.elements || []).forEach(e => {
            if (!e || !e.segments) return;
            Object.keys(e.segments).forEach(k => {
                const v = e.segments[k];
                const seg = (v && typeof v === 'object') ? v.seg : v;
                if (seg === undefined) return;
                if (e.name) add(e.name, seg);
                const sub = ((v && typeof v === 'object' && v.name) ? v.name : k) || '';
                if (sub && e.name && sub !== e.name) add(sub, seg);
                const letter = String(sub).replace(/^[A-Za-z]+[-_ ]?/, '').toUpperCase();
                if (e.name && letter && letter.length <= 2) add(e.name + letter, seg);
            });
        });
        return map;
    },

    _engine() {
        if (!window.LCDEngine) return null;
        if (!this._elemSeg && this._pj) this._elemSeg = this._buildElemSeg(this._pj);
        const E = window.LCDEngine;
        E.setModel({
            components: this.state.components || {},
            pages: this.state.pages || [],
            params: (this.state.raw && this.state.raw.params) || [],
            elemSeg: this._elemSeg || {}
        });
        E.blinkPhase = 1;
        return E;
    },

    // 七段码字形：A 上 / B 右上 / C 右下 / D 下 / E 左下 / F 左上 / G 中
    SEG7: {
        '0': 'ABCDEF', '1': 'BC', '2': 'ABDEG', '3': 'ABCDG', '4': 'BCFG',
        '5': 'ACDFG', '6': 'ACDEFG', '7': 'ABC', '8': 'ABCDEFG', '9': 'ABCDFG',
        '-': 'G', ' ': ''
    },

    // 组件能力：caps 决定这个组件能选哪些状态（含 ALL=全显）
    stateOpts(compName, cur) {
        const c = this.state.components[compName] || {};
        const caps = ['OFF', 'SHOW'];      /* 只有两种：失能 / 使能点亮 */
        const want = cur || this.compDefault(compName).state || 'SHOW';
        const val = caps.includes(want) ? want : 'SHOW';
        const label = { OFF: '失能', SHOW: '使能点亮' };
        return caps.map(s => `<option value="${s}"${s === val ? ' selected' : ''}>${label[s] || s}</option>`).join('');
    },

    // 组件的默认设置（来自 components.json 的 defaults）
    compDefault(name) {
        const c = this.state.components[name] || {};
        return Object.assign({ bind: 'SRC_NONE', state: 'SHOW', text: '' }, c.defaults || {});
    },

    /* ============ 元素/段 条目 ============
       条目写法与组件编辑器一致：
         "S1"       整元素
         "S1/S1-3"  只点该元素里的 S1-3 这一段（光圈分 3 层）
    */
    _normEntries(arr) {
        return (arr || []).filter(x => typeof x === 'string' && x);
    },

    // 一个组件当前应点亮的条目（统一引擎；旧实现保留为 raw 兜底）
    compEntries(compName, load, all) {
        const E = this._engine();
        if (!E) return this._compEntriesRaw(compName, load, all);
        const c = this.state.components[compName];
        if (!c) return [];

        /* Line / Group 的预览高亮沿用旧实现（按「位」占位，含单位/符号），
           它们只影响编辑期看色块；真正的求值与帧一律走 LCDEngine */
        if (c.type === 'Line' || c.type === 'Group') return this._compEntriesRaw(compName, load, all);

        let state = load?.state || this.compDefault(compName).state || 'SHOW';
        if (state === 'ALL') all = true;
        if (!all && state === 'OFF') return [];

        const shown = (v) => E.entriesOf(compName, { show: true, state: 1, sel: v, text: '' }, { coarse: true });

        if (all) {
            const set = new Set();
            if (c.type === 'Selector') (c.options || []).forEach(o => shown(o.value).forEach(x => set.add(x)));
            else if (c.type === 'Group') E.groupStates(c).forEach(st => shown(st.value).forEach(x => set.add(x)));
            else E.entriesOf(compName, { show: true, state: 1 }, { coarse: true }).forEach(x => set.add(x));
            return [...set];
        }

        let sel;
        if (load && load.sel !== undefined && load.sel !== null && load.sel !== '') sel = Number(load.sel);
        else if (c.type === 'Group' && load && load.text) {
            const st0 = E.groupStates(c).find(x => x.note === load.text || String(x.value) === load.text);
            if (st0) sel = st0.value;
        } else if (c.type === 'Selector' && load && load.text) {
            const o = (c.options || []).find(x => x.key === load.text || String(x.value) === load.text);
            if (o) sel = o.value;
        }

        /* 预览用：默认档没有行时回落到第一个有行的档，避免看不到 */
        if (c.type === 'Group') {
            const sts = E.groupStates(c);
            let st = sts.find(x => x.value === (sel === undefined ? (typeof c.default === 'number' ? c.default : 0) : sel)) || sts[0];
            if (st && !(st.rows || []).some(Boolean)) {
                const any = sts.find(x => (x.rows || []).some(Boolean));
                if (any) st = any;
            }
            if (st) sel = st.value;
        }

        return E.entriesOf(compName, {
            show: true, state: 1, sel,
            text: (load && load.text !== undefined) ? load.text : ''
        }, { coarse: true });
    },

    // 旧实现（引擎缺失时兜底）
    _compEntriesRaw(compName, load, all) {
        const c = this.state.components[compName];
        if (!c) return [];
        const state = load?.state || this.compDefault(compName).state || 'SHOW';
        if (state === 'ALL') all = true;          // 全显：该组件所有覆盖元素都亮
        if (!all && state === 'OFF') return [];

        if (c.type === 'Icon') return this._normEntries(c.elements);

        if (c.type === 'Group') {
            const sts = c.states || [];
            if (all) {                                   // 全显：所有行 + 所有箭头
                const set2 = new Set();
                (c.rows || []).forEach(r => this.compEntries(r.ref, { state: 'ALL' }, true).forEach(e => set2.add(e)));
                const ac = this.state.components[c.arrow] || {};
                (ac.options || []).forEach(o => this._normEntries(o.elements).forEach(e => set2.add(e)));
                return [...set2];
            }
            let st = null;
            if (load && load.sel !== undefined && load.sel !== null && load.sel !== '') st = sts.find(x => x.value === Number(load.sel)) || null;
            if (!st && load && load.text) st = sts.find(x => x.note === load.text || String(x.value) === load.text) || null;
            if (!st) st = sts.find(x => x.value === (typeof c.default === 'number' ? c.default : 0)) || sts[0];
            if (!st) return [];
            /* 预览用：默认档是空档（NONE）时，回落到第一个有行的档，避免看不到 */
            if (!(st.rows || []).some(Boolean)) {
                const any = sts.find(x => (x.rows || []).some(Boolean));
                if (any) st = any;
            }
            const outG = [];
            (c.rows || []).forEach((r, i) => {
                if (!st.rows || !st.rows[i]) return;
                this.compEntries(r.ref, { state: 'SHOW', text: '' }, false).forEach(e => outG.push(e));
            });
            const ac = this.state.components[c.arrow] || {};
            const aopt = (ac.options || []).find(o => o.value === st.arrow);
            if (aopt) this._normEntries(aopt.elements).forEach(e => outG.push(e));
            return outG;
        }

        if (c.type === 'Selector') {
            const opts = c.options || [];
            if (all) {                                   // 组件全显：所有档位的并集 + 外框
                const set = new Set();
                opts.forEach(o => this._normEntries(o.elements).forEach(e => set.add(e)));
                this._normEntries(c.frame).forEach(e => set.add(e));
                return [...set];
            }
            let opt = null;
            if (load && load.sel !== undefined && load.sel !== null && load.sel !== '') opt = opts.find(o => o.value === Number(load.sel)) || null;
            if (!opt && load && load.text) opt = opts.find(o => o.key === load.text || String(o.value) === load.text) || null;
            if (!opt && typeof c.default === 'number') opt = opts[c.default] || null;
            if (!opt) opt = opts.find(o => (o.elements || []).length) || opts[0];
            return [...this._normEntries(opt?.elements), ...this._normEntries(c.frame)];
        }

        if (c.type === 'Line') {
            const digits = [...(c.digits || [])].sort((a, b) => b.position - a.position); // 左→右
            const n = digits.length;
            const out = [];
            const allUnits = c.units?.base ? Object.values(c.units.base).flat() : [];
            const allSyms = Object.values(c.symbols || {}).flat();

            if (all) {                                   // 组件全显：所有位 + 点 + 符号 + 所有单位
                digits.forEach(d => out.push({ entry: d.element, segs: null }));
                (c.dots || []).forEach(d => out.push({ entry: d.element, segs: null }));
                (c.minuses || []).forEach(d => out.push({ entry: d.element, segs: null }));
                this._normEntries(allUnits).forEach(e => out.push({ entry: e, segs: null }));
                this._normEntries(allSyms).forEach(e => out.push({ entry: e, segs: null }));
                return out.map(o => o.entry);
            }

            const text = String(load?.text || '');
            const toks = [];
            for (const ch of text) {
                if (/[0-9A-Za-z-]/.test(ch)) toks.push({ t: 'd', ch });
                else if (ch === '.') toks.push({ t: '.' });
            }
            const digitToks = toks.filter(x => x.t === 'd');

            if (!digitToks.length) {
                digits.forEach(d => out.push({ entry: d.element, segs: null }));   // 占位全亮
            } else {
                const m = digitToks.length;
                let k = 0, seen = 0;
                toks.forEach((tk, ti) => {
                    if (tk.t !== 'd') return;
                    const pos = n - m + k;
                    const dg = digits[pos];
                    if (dg) out.push({ entry: dg.element, segs: (this.SEG7[tk.ch] || '').split('').filter(Boolean) });
                    seen++;                                  // 从左数第几个数字（1 起）
                    const next = toks[ti + 1];
                    if (next && next.t === '.') {
                        // afterDigit = 从右数第 N 位之后（N-1 = 该位 position，物理位置固定，对不上就不亮）
                        const dt = (c.dots || []).find(x => x.afterDigit === dg.position + 1);
                        if (dt) out.push({ entry: dt.element, segs: null });
                    }
                    k++;
                });
            }
            // 后缀解析：m / yd / y / ° / o —— 不写就什么都不亮
            const low = text.toLowerCase();
            const units = c.units?.base || {};
            const degree = (c.symbols || {}).degree || [];
            if (/yd\s*$/.test(low) || /y\s*$/.test(low)) {
                this._normEntries(units.yd || units.m).forEach(e => out.push({ entry: e, segs: null }));
            } else if (/m\s*$/.test(low)) {
                this._normEntries(units.m || Object.values(units)[0]).forEach(e => out.push({ entry: e, segs: null }));
            } else if (!text) {
                this._normEntries(units.m || Object.values(units)[0]).forEach(e => out.push({ entry: e, segs: null }));
            }
            if (text.indexOf('°') >= 0 || /o\s*$/i.test(text)) {
                this._normEntries(degree).forEach(e => out.push({ entry: e, segs: null }));
            }
            return out.map(o => ({ entry: o.entry, segs: o.segs }));
        }

        return this._normEntries(c.elements);
    },

    // 画一个条目（整元素 / 元素段 / 段级过滤）
    _paintEntry(entry, mask, segFilter) {
        if (!entry) return;
        let elName = entry, onlySeg = null;
        const slash = entry.indexOf('/');
        if (slash > 0) { elName = entry.slice(0, slash); onlySeg = entry.slice(slash + 1); }
        const e = this._elemByName?.[elName];
        if (!e) return;
        const filter = segFilter ? new Set(segFilter.map(s => String(s).toUpperCase())) : null;
        for (const s of e.segments || []) {
            const sn = String(s.name || '').toUpperCase();
            if (onlySeg) { if (sn !== String(onlySeg).toUpperCase()) continue; }
            else if (filter && !filter.has(sn)) continue;
            const runs = s.pixelMask?.runs;
            if (!runs) continue;
            for (let i = 0; i + 1 < runs.length; i += 2) {
                const st = runs[i], len = runs[i + 1];
                for (let k = st; k < st + len; k++) mask[k] = 1;
            }
        }
    },

    /* ============ 点预览选组件 ============ */

    // 元素 → 组件 反查表（一个元素可能被多个组件共用）
    elemIndex() {
        if (this._elemIdx) return this._elemIdx;
        const idx = new Map();
        const add = (name, e) => {
            if (typeof e !== 'string' || !e) return;
            const base = e.split('/')[0];
            if (!idx.has(base)) idx.set(base, []);
            const arr = idx.get(base);
            if (!arr.includes(name)) arr.push(name);
        };
        for (const [name, c] of Object.entries(this.state.components)) {
            if (c.type === 'Icon') (c.elements || []).forEach(e => add(name, e));
            else if (c.type === 'Selector') {
                (c.options || []).forEach(o => (o.elements || []).forEach(e => add(name, e)));
                (c.frame || []).forEach(e => add(name, e));
            } else if (c.type === 'Line') {
                (c.digits || []).forEach(d => add(name, d.element));
                (c.dots || []).forEach(d => add(name, d.element));
                (c.minuses || []).forEach(d => add(name, d.element));
                Object.values(c.units?.base || {}).flat().forEach(e => add(name, e));
                Object.values(c.symbols || {}).flat().forEach(e => add(name, e));
            } else (c.elements || []).forEach(e => add(name, e));
        }
        this._elemIdx = idx;
        return idx;
    },

    // 工程像素坐标 → 元素名
    hitElement(sx, sy) {
        const W = this._pj?.imageWidth || 2400;
        const H = this._pj?.imageHeight || 2400;
        if (sx < 0 || sy < 0 || sx >= W || sy >= H) return null;
        const p = sy * W + sx;
        for (const e of (this._pj.elements || [])) {
            for (const s of e.segments || []) {
                const runs = s.pixelMask?.runs;
                if (!runs) continue;
                for (let i = 0; i + 1 < runs.length; i += 2) {
                    const st = runs[i], len = runs[i + 1];
                    if (p >= st && p < st + len) return e.name;
                }
            }
        }
        return null;
    },

    // 点击预览：命中元素 → 切换它所属组件的装载状态（反选）
    async onCanvasClick(ev) {
        const cv = document.getElementById('uilib-screen');
        const p = this.page();
        if (!cv || !p || !this._pj) return;
        const r = cv.getBoundingClientRect();
        const x = (ev.clientX - r.left) * (cv.width / r.width);
        const y = (ev.clientY - r.top) * (cv.height / r.height);
        const step = this._step || Math.max(1, Math.floor((this._pj.imageWidth || 2400) / cv.width));
        const el = this.hitElement(Math.floor(x * step), Math.floor(y * step));
        this.pickPop?.remove(); this.pickPop = null;
        if (!el) { this.toast?.('点到空白，这里没有元素'); return; }
        const comps = this.elemIndex().get(el) || [];
        if (!comps.length) { this.toast?.(`元素 ${el} 不属于任何组件`); return; }
        if (comps.length === 1) { this.toggleComp(comps[0]); return; }
        // 多个组件共用 → 让用户挑
        const box = document.createElement('div');
        box.className = 'uilib-pickpop';
        box.innerHTML = `<div class="hp-t">${el} 属于 ${comps.length} 个组件</div>`
            + comps.map(c => `<button data-pick="${c}">${c}</button>`).join('');
        document.querySelector('.uilib-previewcol')?.appendChild(box);
        box.querySelectorAll('[data-pick]').forEach(b => b.addEventListener('click', () => {
            this.toggleComp(b.dataset.pick); box.remove();
        }));
        this.pickPop = box;
    },

    // 勾上/取消某个组件
    toggleComp(name) {
        const p = this.page();
        if (!p) return;
        p.loads = p.loads || [];
        const has = p.loads.some(l => l.comp === name);
        if (has) p.loads = p.loads.filter(l => l.comp !== name);
        else p.loads.push(Object.assign({ comp: name }, this.compDefault(name)));
        this.markDirty();
        this.render();
        this.toast?.(`${name} ${has ? '已卸下' : '已装载'}`);
        const row = document.querySelector(`tr[data-t="load"]`);
        void row;
    },

    toast(msg) {
        this.toastEl?.remove();
        const d = document.createElement('div');
        d.className = 'uilib-toast';
        d.textContent = msg;
        document.querySelector('.uilib-previewcol')?.appendChild(d);
        this.toastEl = d;
        setTimeout(() => d.remove(), 1600);
    },

    /* ============ 预览三模式 ============ */
    setMode(m) {
        this._mode = m;
        ['state', 'screen'].forEach(x => {
            const b = document.getElementById('uilib-pv-' + x);
            if (b) { b.style.borderColor = (x === m) ? '#00ff88' : ''; b.style.color = (x === m) ? '#00ff88' : ''; }
        });
        this.renderPreview();
    },

    /* 跳到设置页的候选界面（MODE 长按 goto） */
    backPages(p) {
        if (!p) return [];
        const sid = ((this.state.raw && this.state.raw.nav) || {}).settingPage || p.id;
        return (this.state.pages || []).filter(q => q.id !== sid && (q.on_action || []).some(a => a.goto === sid));
    },

    returnPage(p) {
        const list = this.backPages(p);
        if (!list.length) return null;
        if (this._navBack) {
            const hit = list.find(q => q.id === this._navBack);
            if (hit) return hit;
        }
        return list[0];
    },

    setNavBack(id) { this._navBack = id; this.render(); this.renderPreview(); },

    /* 参数默认值表（编辑器里没有运行态，用 param.default） */
    paramMap() {
        const out = {};
        (((this.state.raw && this.state.raw.params) || this.state.params) || []).forEach(x => {
            out[x.id] = (typeof x.default === 'number') ? x.default : (x.default | 0);
        });
        return out;
    },

    /* 设置页预览：按菜单项合成一屏（其余组件全灭），避免 Line 空文本被画成 8888 */
    _previewLoads(p) {
        const loads = ((p && p.loads) || []).map(l => Object.assign({}, l));
        if (!p || !p.isSetting || !p.menu || !(p.menu.items || []).length) return loads;
        const items = p.menu.items;
        const idx = Math.min(Math.max(this._prevItem || 0, 0), items.length - 1);
        const it = items[idx] || items[0];
        const vals = it.values || [];
        const pv = (this.state.params || []).find(x => x.id === it.param) || {};
        let v = (pv.default | 0) || 0;
        if (v >= vals.length) v = 0;
        const view = it.view || { comp: 'main_display', mode: 'text' };
        loads.forEach(l => { l.state = 'OFF'; l.text = ''; l.sel = undefined; });
        /* 设置页常显：setup 字 + 横杠（其余保持你自己设的空白） */
        ['setup_bar', 'setup_text'].forEach(n => { const l0 = loads.find(x => x.comp === n); if (l0) l0.state = 'SHOW'; });
        const target = loads.find(l => l.comp === view.comp);
        if (target) {
            target.state = 'SHOW';
            if (view.mode === 'selector') target.sel = (view.map && view.map[v] !== undefined) ? view.map[v] : v;
            else target.text = (vals[v] !== undefined) ? String(vals[v]) : (it.name || '');
        }
        return loads;
    },

    previewItem(i) {
        this._prevItem = i;
        this.renderPreview();
        this.render();
    },

    async renderPreview() {
        const tok = ++this._prevToken;
        const _t0 = performance.now();
        const cv = document.getElementById('uilib-screen');
        if (!cv) return;
        let p = this.page();
        const stage = this._prevStage || 'menu';
        if (stage === 'exit' && p && p.isSetting) p = this.returnPage(p) || p;
        const nameEl = document.getElementById('uilib-prev-name');
        if (nameEl) nameEl.textContent = p ? (p.id + (stage === 'exit' ? '（退出后）' : '')) : '';
        const ctx = cv.getContext('2d');
        const dispW = cv.width, dispH = cv.height;
        // OOM 埋点: 本函数每次分配两块 W×H Uint8Array(2400×2400 ≈ 5.5MB/块),
        // 先记录"要画哪页/多大遮罩", 崩溃后据此判断是否预览分配压力。
        if (window.__diag) {
            window.__diag.counter('renderPreview');
            window.__diag.traceOp('ui.renderPreview', {
                page: p ? p.id : null, stage,
                disp: [dispW, dispH],
                maskBytes: (this._pj ? (this._pj.imageWidth || 2400) * (this._pj.imageHeight || 2400) : 0)
            });
        }
        await this.ensureProject();
        if (tok !== this._prevToken) return;
        if (!this._pj) return;

        const W = this._pj.imageWidth || 2400;
        const img = ctx.createImageData(dispW, dispH);
        const dat = img.data;
        const u32 = new Uint32Array(dat.buffer);
        u32.fill(0xff0c0707);                       // 背景 #07070c

        const total = W * (this._pj.imageHeight || 2400);
        const lit = new Uint8Array(total);
        const dim = this._showDim ? new Uint8Array(total) : null;
        const mode = this._mode || 'state';

        if (dim) (this._pj.elements || []).forEach(e => this._paintEntry(e.name, dim, null));

        const litNames = new Set();
        if (mode === 'screen') {
            (this._pj.elements || []).forEach(e => { litNames.add(e.name); this._paintEntry(e.name, lit, null); });
        } else {
            const backMode = (stage === 'exit' && this.page() && this.page().isSetting);
            if (backMode) {
                const E = this._engine();
                const pm = this.paramMap();
                if (E) {
                    const r = E.pageSlots(p.id, pm);
                    const slots = r.slots;
                    E.applyBinds(p, slots, pm, r.defText || {}, null);
                    Object.keys(slots).forEach(n => {
                        const sl = slots[n];
                        if (!sl || sl.show === false || !sl.state) return;
                        const its = this.compEntries(n, { state: sl.state, sel: sl.sel, text: sl.text }, false);
                        (its || []).forEach(it => {
                            if (typeof it === 'string') { litNames.add(it.split('/')[0]); this._paintEntry(it, lit, null); }
                            else { litNames.add(it.entry.split('/')[0]); this._paintEntry(it.entry, lit, it.segs); }
                        });
                    });
                }
            }
            for (const l of (backMode ? [] : this._previewLoads(p))) {
                const items = this.compEntries(l.comp, l, false);
                (items || []).forEach(it => {
                    if (typeof it === 'string') { litNames.add(it.split('/')[0]); this._paintEntry(it, lit, null); }
                    else { litNames.add(it.entry.split('/')[0]); this._paintEntry(it.entry, lit, it.segs); }
                });
            }
            /* 动作效果（如 SHOT → 光圈闪烁）：预览里也画出来，否则看不出按键会亮什么 */
            const actComps = [];
            for (const a of (p?.on_action || [])) {
                for (const u of (a.ui || [])) {
                    if (!u || !u.comp || u.comp.charAt(0) === '@') continue;
                    if (u.eff === 'OFF' || u.eff === 'CLEAR') continue;
                    const c2 = this.state.components[u.comp];
                    if (!c2 || !c2.caps) continue;
                    const load2 = { state: 'SHOW', text: '', sel: (u.arg !== undefined && u.arg !== '' && !isNaN(parseInt(u.arg, 10))) ? parseInt(u.arg, 10) : undefined };
                    const items2 = this.compEntries(u.comp, load2, false);
                    if (!items2 || !items2.length) continue;
                    if (!actComps.includes(u.comp)) actComps.push(u.comp);
                    items2.forEach(it => {
                        if (typeof it === 'string') { litNames.add(it.split('/')[0]); this._paintEntry(it, lit, null); }
                        else { litNames.add(it.entry.split('/')[0]); this._paintEntry(it.entry, lit, it.segs); }
                    });
                }
            }
            this._actComps = actComps;
        }

        const step = Math.max(1, Math.floor(W / dispW));
        this._step = step;
        const cx = dispW / 2, cy = dispH / 2, R = dispW / 2 - 1;
        const BRIGHT = (255 << 24) | (136 << 16) | (255 << 8) | 0;      // #00ff88
        const DIMC = (255 << 24) | (23 << 16) | (29 << 8) | 15;         // 暗绿 ≈ rgba(42,58,42,.4) 叠黑
        for (let y = 0; y < dispH; y++) {
            const row = y * step * W;
            for (let x = 0; x < dispW; x++) {
                const dx = x - cx + 0.5, dy = y - cy + 0.5;
                if (dx * dx + dy * dy > R * R) continue;
                const idx = row + x * step;
                const o = y * dispW + x;
                if (lit[idx]) u32[o] = BRIGHT;
                else if (dim && dim[idx]) u32[o] = DIMC;
            }
        }
        if (tok !== this._prevToken) return;
        ctx.putImageData(img, 0, 0);
        if (window.__diag) {
            window.__diag.traceOp('ui.renderPreview.done', {
                page: p ? p.id : null, mode,
                lit: litNames.size,
                ms: Math.round(performance.now() - _t0)
            });
        }

        const info = document.getElementById('uilib-prev-info');
        if (info) {
            const tag = mode === 'screen' ? '（整屏全亮）'
                : ((p && p.isSetting && p.menu && (p.menu.items || []).length)
                    ? `（设置页·预览第${Math.min(this._prevItem || 0, p.menu.items.length - 1) + 1}项 ${(p.menu.items[Math.min(this._prevItem || 0, p.menu.items.length - 1)] || {}).name || ''}）`
                    : '');
            info.innerHTML = p
                ? `装载 ${(p.loads || []).length} 个组件 · 点亮 ${litNames.size} / ${(this._pj.elements || []).length} 元素${tag}`
                : '未选界面';
        }
    },

    /* ----- 顶部按钮 ----- */
    /* ---------- 设置菜单 / 导航 ---------- */
    setNav(field, v) {
        const nav = this.state.raw.nav || (this.state.raw.nav = {});
        nav[field] = (field === 'timeoutMs') ? (parseInt(v, 10) || 8000) : v;
        this.markDirty();
        this.render();
    },

    setPhaseName(i, v) {
        const p = this.page();
        if (!p || !p.on_phase || !p.on_phase[i]) return;
        p.on_phase[i].name = v;
        this.renderDetail();
    },

    setIsSetting(on) {
        const p = this.page();
        if (!p) return;
        p.isSetting = !!on;
        if (on && !p.menu) p.menu = { items: [] };
        /* 勾上设置页时补齐默认四个 @menu 绑定，避免“动作没绑定” */
        if (on) {
            p.on_action = p.on_action || [];
            const has = (act) => p.on_action.some(oa => oa.act === act && (oa.ui || []).some(u => u.comp === '@menu'));
            [['ACT_KEY_MODE_SHORT', 'NEXT_ITEM'], ['ACT_KEY_SHOT_SHORT', 'NEXT_VALUE'],
             ['ACT_KEY_MODE_LONG2S', 'EXIT'], ['ACT_KEY_SHOT_LONG2S', 'DEFAULT']].forEach(([act, eff]) => {
                if (!has(act)) p.on_action.push({ act, goto: null, ui: [{ comp: '@menu', eff }] });
            });
        }
        this.markDirty();
        this.render();
    },

    setMenuItem(i, field, v) {
        const p = this.page();
        const it = p && p.menu && p.menu.items[i];
        if (!it) return;
        if (field === 'map') {
            if (!it.view) it.view = { comp: 'main_display', mode: 'text' };
            it.view.map = String(v).split(',').map(x => parseInt(x, 10)).filter(x => !isNaN(x));
        }
        else if (field === 'view') {
            if (!v) delete it.view;
            else if (v === 'player') it.view = { comp: 'player', mode: 'selector', map: [1, 2, 4, 5] };
            else if (v === 'unit') it.view = { comp: 'unit', mode: 'selector', map: [0, 1] };
            else it.view = { comp: 'main_display', mode: 'text' };
        }
        else if (field === 'values') it.values = String(v).split(',').map(x => x.trim()).filter(Boolean);
        else if (field === 'param') { it.param = v || null; if (!v) it.exit = true; else delete it.exit; }
        else it[field] = v;
        this.markDirty();
        this.render();
    },

    addMenuItem() {
        const p = this.page();
        if (!p) return;
        if (!p.menu) p.menu = { items: [] };
        p.menu.items.push({ param: null, name: 'NEW', values: [] });
        this.markDirty();
        this.render();
    },

    delMenuItem(i) {
        const p = this.page();
        if (!p || !p.menu) return;
        p.menu.items.splice(i, 1);
        this.markDirty();
        this.render();
    },

    addPage() {
        const id = 'PAGE_NEW_' + (this.state.pages.length + 1);
        this.state.pages.push({ id, level: 2, parent: this.state.selPage || null, keymask: [],
                                loads: [], on_action: [], on_event: [], note: '' });
        this.state.selPage = id;
        this.state.dirty = true;
        this.state.tab = 'pages';
        this.render();
    },

    delPage() {
        const p = this.page();
        if (!p) return;
        if (!confirm('删除界面 ' + p.id + '？')) return;
        this.state.pages = this.state.pages.filter(q => q.id !== p.id);
        this.state.pages.forEach(q => { if (q.parent === p.id) q.parent = null; });
        this.state.selPage = this.state.pages[0]?.id || null;
        this.state.dirty = true;
        this.render();
    },

    async reload() {
        if (!this.state.deviceId) { this.noDevice(); return; }
        this._pj = null; this._elemSeg = null; this._elemByName = null;
        try { if (DeviceConfigManager.cache) delete DeviceConfigManager.cache[this.state.deviceId]; } catch (e) { }
        await this.loadAll();
        this.state.dirty = false;
    },

    check() {
        const errs = this.validate();
        const box = document.getElementById('uilib-report');
        if (!box) return;
        if (!errs.length) { box.innerHTML = '<span class="ok">校验通过：引用、跳转、keymask 全部一致</span>'; return; }
        box.innerHTML = '<b class="err">' + errs.length + ' 项问题</b><br>' +
            errs.map(([p, m]) => `<span class="err">[${p}] ${m}</span>`).join('<br>');
    }
};
