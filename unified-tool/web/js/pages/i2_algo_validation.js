(function () {
    const state = {
        sessions: [],
        selected: new Set(),
        result: null,
        activeFailure: null,
        activeDetail: null,
        activeStepIdx: null,
        activeSummarySessionId: null,
        waveViewport: { start: 0, end: 1200 },
        waveGeom: null,
        waveHoverX: null,
        waveInteract: null,
        waveBound: false,
        sampleFilter: 'fail',
        running: false,
        algoMeta: null,
        history: [],
        activeSnapId: null,
        archives: [],
        activeArchiveId: null,
        currentSourceHash: null,
        archiveBusy: false,
    };

    function $(id) { return document.getElementById(id); }

    function fmt(v, fallback = '--') {
        if (v === null || v === undefined || v === '') return fallback;
        return String(v);
    }

    function esc(v) {
        return fmt(v, '').replace(/[&<>"']/g, ch => ({
            '&': '&amp;',
            '<': '&lt;',
            '>': '&gt;',
            '"': '&quot;',
            "'": '&#39;',
        }[ch]));
    }

    function clsByRate(rate) {
        const n = Number(rate);
        if (!Number.isFinite(n)) return '';
        if (n >= 95) return 'i2-av-ok';
        if (n >= 70) return 'i2-av-warn';
        return 'i2-av-bad';
    }

    function setStatus(text, bad = false) {
        const el = $('i2-av-status');
        if (!el) return;
        el.textContent = text || '';
        el.className = 'i2-av-status ' + (bad ? 'i2-av-bad' : '');
    }

    function selectedIds() {
        return Array.from(state.selected).map(Number).filter(v => Number.isFinite(v) && v > 0);
    }

    function renderSelectedCount() {
        const el = $('i2-av-selected-count');
        if (el) el.textContent = `已选 ${selectedIds().length} 条`;
    }

    function renderAlgoBadge(meta) {
        const el = $('i2-av-algo-badge');
        if (!el) return;
        const m = meta || state.algoMeta || {};
        const version = fmt(m.algo_version || m.i2_version || m.dll_version, '未加载');
        const summary = fmt(m.algo_summary || m.i2_summary, '');
        const buildStamp = fmt(m.algo_build_stamp || m.i2_build_stamp || m.dll_build_stamp, '');
        const abiVersion = fmt(m.algo_abi_version || m.i2_abi_version || m.dll_abi_version, '');
        const filterText = fmt(m.algo_filter_mode ?? m.filter_mode, '0');
        const text = `算法版本: ${version}${buildStamp ? ` | build=${buildStamp}` : ''}${abiVersion ? ` | abi=${abiVersion}` : ''} | filter=${filterText}${summary ? ` | ${summary}` : ''}`;
        el.textContent = text;
        el.title = text;
    }

    async function loadAlgoStatus() {
        renderAlgoBadge(state.algoMeta);
        try {
            const res = await API.i2Algo.status();
            if (res && res.success) {
                state.algoMeta = {
                    algo_version: res.i2_version,
                    algo_summary: res.i2_summary,
                    algo_build_stamp: res.i2_build_stamp,
                    algo_abi_version: res.i2_abi_version,
                    algo_filter_mode: 0,
                };
                renderAlgoBadge(state.algoMeta);
            }
        } catch (e) {
            state.algoMeta = { algo_version: '读取失败', algo_summary: e && e.message ? e.message : String(e), algo_filter_mode: 0 };
            renderAlgoBadge(state.algoMeta);
        }
    }

    async function buildLatestAlgo() {
        if (state.running) {
            setStatus('验证运行中，稍后再编译', true);
            return;
        }
        const btn = $('i2-av-build');
        if (btn) btn.disabled = true;
        setStatus('正在编译最新算法 DLL...');
        try {
            const res = await API.i2Algo.build(true);
            if (!res || !res.success) {
                const msg = (res && (res.error || res.reason || res.stderr)) || '编译失败';
                throw new Error(String(msg).slice(0, 500));
            }
            const reload = res.reload || {};
            state.algoMeta = {
                algo_version: reload.version || reload.i2_version || (state.algoMeta || {}).algo_version,
                algo_summary: reload.summary || reload.i2_summary || (state.algoMeta || {}).algo_summary,
                algo_build_stamp: reload.build_stamp || reload.i2_build_stamp || (state.algoMeta || {}).algo_build_stamp,
                algo_abi_version: reload.abi_version || reload.i2_abi_version || (state.algoMeta || {}).algo_abi_version,
                algo_filter_mode: (state.algoMeta || {}).algo_filter_mode ?? 0,
            };
            renderAlgoBadge(state.algoMeta);
            await loadAlgoStatus();
            const version = (state.algoMeta && state.algoMeta.algo_version) || '最新算法';
            const archMsg = (res.archive && res.archive.success)
                ? (res.archive.reused ? '（已归档过，复用现有档）' : '（已自动归档为新版本）')
                : '';
            setStatus(`编译完成并已加载：${version}${archMsg}`);
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), true);
        } finally {
            if (btn) btn.disabled = false;
        }
    }

    const SELECTED_STORAGE_KEY = 'i2_av_selected_sessions';

    function saveSelected() {
        try {
            const ids = Array.from(state.selected);
            localStorage.setItem(SELECTED_STORAGE_KEY, JSON.stringify(ids));
        } catch (e) {}
    }

    function loadSelectedFromStorage() {
        try {
            const raw = localStorage.getItem(SELECTED_STORAGE_KEY);
            if (!raw) return null;
            const arr = JSON.parse(raw);
            if (!Array.isArray(arr)) return null;
            return new Set(arr.map(Number).filter(n => Number.isFinite(n) && n > 0));
        } catch (e) {
            return null;
        }
    }

    async function loadSessions() {
        setStatus('正在读取会话...');
        try {
            const res = await API.i2Algo.sessions(300);
            if (!res || !res.success) throw new Error((res && (res.error || res.reason)) || '读取会话失败');
            state.sessions = Array.isArray(res.items) ? res.items : [];
            if (!state.selected.size) {
                // 优先恢复上次选择
                const saved = loadSelectedFromStorage();
                if (saved && saved.size > 0) {
                    // 过滤掉已不存在的 session
                    const validIds = new Set(state.sessions.map(s => Number(s.id)));
                    saved.forEach(id => {
                        if (validIds.has(id)) state.selected.add(id);
                    });
                }
                // 仍然没有就用默认 (64-68)
                if (!state.selected.size) {
                    const preferred = state.sessions.filter(s => [64, 65, 66, 67, 68].includes(Number(s.id)));
                    const pick = preferred.length ? preferred : state.sessions.slice(0, 5);
                    pick.forEach(s => state.selected.add(Number(s.id)));
                }
            }
            renderSessions();
            renderSelectedCount();
            setStatus(`已读取 ${state.sessions.length} 个会话`);
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), true);
        }
    }

    const CAT_BG = {
        air: 'rgba(255, 99, 99, .10)',
        cover: 'rgba(255, 184, 108, .10)',
        target: 'rgba(56, 217, 150, .10)',
        slipway: 'rgba(121, 184, 255, .10)',
        mixed: 'rgba(192, 132, 252, .10)',
        unknown: 'rgba(255,255,255,.04)',
    };
    const CAT_BD = {
        air: '#ff7d7d', cover: '#ffb86c', target: '#38d996',
        slipway: '#79b8ff', mixed: '#c084fc', unknown: 'rgba(255,255,255,.18)',
    };
    const CAT_LBL = {
        air: '🔴对空', cover: '🟠倒扣', target: '🟢目标',
        slipway: '🔵滑台', mixed: '🟣混合', unknown: '未标',
    };
    const TRIAL_MODE_LBL = {
        single_shot: '单段', accum_mixed: '累加', accum_sweep: '滑窗', auto: '自动',
    };

    function renderSessions() {
        // 主页面: 摘要卡片 + 选中清单 (列出选了哪几条, 不再做大列表)
        const sum = $('i2-av-selected-summary');
        const root = $('i2-av-sessions');
        const selected = state.sessions.filter(s => state.selected.has(Number(s.id)));
        if (!selected.length) {
            if (sum) sum.innerHTML = '<span style="color:rgba(255,255,255,.45);">还没选会话, 点 "📑 选会话..." 打开大窗口挑数据</span>';
            if (root) root.innerHTML = '';
            renderSelectedCount();
            return;
        }
        // 摘要: 类别聚合
        const byCat = { air: [], cover: [], target: [], slipway: [], mixed: [], unknown: [] };
        let totalCount = 0;
        let mustPassCount = 0;
        let blindZoneCount = 0;
        for (const s of selected) {
            const cat = (s.label && s.label.category) || s.category || 'unknown';
            (byCat[cat] || byCat.unknown).push(s);
            totalCount += Number(s.count || 0);
            if (Number((s.label && s.label.must_pass) || s.must_pass || 0)) mustPassCount += 1;
            if (Number((s.label && s.label.blind_zone_mm) || s.blind_zone_mm || 0) > 0) blindZoneCount += 1;
        }
        const chips = [];
        for (const cat of ['air', 'cover', 'target', 'slipway', 'mixed', 'unknown']) {
            const arr = byCat[cat];
            if (!arr.length) continue;
            const ids = arr.map(s => `#${s.id}`).join(' ');
            chips.push(`<span style="display:inline-flex; align-items:center; gap:4px; padding:2px 8px; margin:2px; border:1px solid ${CAT_BD[cat]}; background:${CAT_BG[cat]}; border-radius:12px; font-size:11px;" title="${esc(ids)}"><b style="color:${CAT_BD[cat]};">${CAT_LBL[cat]}</b> × ${arr.length}</span>`);
        }
        const flags = [];
        if (mustPassCount) flags.push(`<span style="color:#c084fc; padding:0 4px;">🔒 ${mustPassCount} 必过</span>`);
        if (blindZoneCount) flags.push(`<span style="color:#79b8ff; padding:0 4px;">📏 ${blindZoneCount} 自定义盲区</span>`);
        if (sum) {
            sum.innerHTML = `
                <div style="display:flex; align-items:center; flex-wrap:wrap; gap:4px;">
                    <strong style="color:#f0e0ff;">已选 ${selected.length} 条</strong>
                    <span style="color:rgba(255,255,255,.55);">·</span>
                    ${chips.join('')}
                    ${flags.length ? '<span style="color:rgba(255,255,255,.55); margin:0 4px;">·</span>' + flags.join('') : ''}
                    <span style="color:rgba(255,255,255,.55); margin-left:auto;">总记录 ${totalCount}</span>
                </div>
            `;
        }
        // 选中清单: 每条一行 (紧凑 + 可点 ✕ 移出)
        if (root) {
            root.innerHTML = selected.map(s => {
                const id = Number(s.id);
                const label = s.label || {};
                const cat = label.category || s.category || 'unknown';
                const trial = label.trial_mode || s.trial_mode || 'auto';
                const exp = s.expected || (label.expected) || '';
                const must = Number(label.must_pass || s.must_pass || 0);
                const blind = Number(label.blind_zone_mm || s.blind_zone_mm || 0);
                return `
                    <div class="i2-av-session" style="border-left:3px solid ${CAT_BD[cat]}; background:${CAT_BG[cat]}; padding:4px 8px; display:flex; align-items:center; gap:6px;" title="${esc(s.project_name || s.scene || '')}">
                        <span style="color:${CAT_BD[cat]}; font-size:11px; min-width:42px;">${CAT_LBL[cat] || cat}</span>
                        <strong style="font-size:12px; min-width:50px;">#${id}</strong>
                        <span style="flex:1; font-size:11px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; color:rgba(255,255,255,.78);">${esc(s.project_name || s.scene || '--')}</span>
                        <small style="font-size:10px; color:rgba(255,255,255,.55);">${TRIAL_MODE_LBL[trial] || trial}${exp ? ' · ' + exp : ''}${must ? ' · 🔒' : ''}${blind > 0 ? ' · 📏' + blind : ''}</small>
                        <button class="i2-av-btn" data-remove-id="${id}" title="移出选择" style="font-size:11px; padding:1px 6px;">✕</button>
                    </div>
                `;
            }).join('');
            // 点 ✕ 移出
            root.querySelectorAll('button[data-remove-id]').forEach(btn => {
                btn.addEventListener('click', (ev) => {
                    ev.stopPropagation();
                    const id = Number(btn.dataset.removeId);
                    state.selected.delete(id);
                    saveSelected();
                    renderSessions();
                });
            });
        }
        renderSelectedCount();
    }

    // ---- 大弹窗 picker ----
    const picker = {
        text: '',
        cat: '',
        trialMode: '',
        mustPass: '',
        tempSelected: null,  // 进入弹窗时拷贝 state.selected, 取消则丢弃
    };

    function openPicker() {
        const overlay = $('i2-av-picker-overlay');
        if (!overlay) return;
        // 备份当前选择, 弹窗内改, 取消时回滚
        picker.tempSelected = new Set(state.selected);
        picker.text = '';
        picker.cat = '';
        picker.trialMode = '';
        picker.mustPass = '';
        const t = $('i2-av-picker-search'); if (t) t.value = '';
        const c = $('i2-av-picker-cat'); if (c) c.value = '';
        const m = $('i2-av-picker-trial-mode'); if (m) m.value = '';
        const mp = $('i2-av-picker-must'); if (mp) mp.value = '';
        overlay.style.display = 'flex';
        renderPickerList();
    }

    function closePicker(commit) {
        const overlay = $('i2-av-picker-overlay');
        if (!overlay) return;
        if (commit) {
            // 把 picker.tempSelected 复制回主 state
            state.selected = new Set(picker.tempSelected);
            saveSelected();
        }
        overlay.style.display = 'none';
        picker.tempSelected = null;
        renderSessions();
    }

    function pickerFiltered() {
        const text = String(picker.text || '').trim().toLowerCase();
        const cat = String(picker.cat || '').trim().toLowerCase();
        const tm = String(picker.trialMode || '').trim().toLowerCase();
        const mp = String(picker.mustPass || '').trim();
        return state.sessions.filter(s => {
            const c = ((s.label && s.label.category) || s.category || 'unknown').toLowerCase();
            if (cat && c !== cat) return false;
            const trial = ((s.label && s.label.trial_mode) || s.trial_mode || 'auto').toLowerCase();
            if (tm && trial !== tm) return false;
            const must = Number((s.label && s.label.must_pass) || s.must_pass || 0) ? 1 : 0;
            if (mp === '1' && must !== 1) return false;
            if (mp === '0' && must !== 0) return false;
            if (text) {
                const hay = `${s.id} ${s.project_name || ''} ${s.note || ''} ${s.scene || ''}`.toLowerCase();
                if (!hay.includes(text)) return false;
            }
            return true;
        });
    }

    function renderPickerList() {
        const list = $('i2-av-picker-list');
        if (!list) return;
        const all = state.sessions.length;
        const filtered = pickerFiltered();
        const stats = $('i2-av-picker-stats');
        if (stats) stats.textContent = `共 ${all} 条 · 当前筛选 ${filtered.length} 条`;
        const sel = $('i2-av-picker-selected');
        if (sel) sel.textContent = `已选 ${(picker.tempSelected || new Set()).size} 条`;
        if (!filtered.length) {
            list.innerHTML = '<div style="padding:24px; text-align:center; color:rgba(255,255,255,.4);">没有匹配的会话</div>';
            return;
        }
        list.innerHTML = `
            <table style="width:100%; border-collapse:collapse; font-size:12px;">
                <thead>
                    <tr style="position:sticky; top:0; background:rgba(0,0,0,.6); z-index:1;">
                        <th style="text-align:left; padding:6px 8px; width:36px;"><input type="checkbox" id="i2-av-picker-check-all"></th>
                        <th style="text-align:left; padding:6px 8px; width:60px;">id</th>
                        <th style="text-align:left; padding:6px 8px; width:30%;">项目</th>
                        <th style="text-align:left; padding:6px 8px; width:80px;">类别</th>
                        <th style="text-align:left; padding:6px 8px; width:90px;">trial 模式</th>
                        <th style="text-align:left; padding:6px 8px; width:60px;">期望</th>
                        <th style="text-align:left; padding:6px 8px; width:90px;">target_mm</th>
                        <th style="text-align:left; padding:6px 8px; width:60px;">必过</th>
                        <th style="text-align:left; padding:6px 8px; width:80px;">盲区</th>
                        <th style="text-align:left; padding:6px 8px; width:70px;">记录数</th>
                    </tr>
                </thead>
                <tbody>
                ${filtered.map(s => {
                    const id = Number(s.id);
                    const checked = (picker.tempSelected || new Set()).has(id) ? 'checked' : '';
                    const label = s.label || {};
                    const cat = label.category || s.category || 'unknown';
                    const trial = label.trial_mode || s.trial_mode || 'auto';
                    const exp = s.expected || (label.expected) || '';
                    const target = label.target_mm || s.target_mm || '';
                    const must = Number(label.must_pass || s.must_pass || 0);
                    const blind = Number(label.blind_zone_mm || s.blind_zone_mm || 0);
                    return `
                        <tr data-pick-id="${id}" style="border-left:3px solid ${CAT_BD[cat]}; background:${CAT_BG[cat]}; cursor:pointer;">
                            <td style="padding:6px 8px;"><input type="checkbox" class="i2-av-picker-row-chk" data-pick-id="${id}" ${checked}></td>
                            <td style="padding:6px 8px;">${id}</td>
                            <td style="padding:6px 8px;" title="${esc(s.note || '')}">${esc(s.project_name || s.scene || '--')}</td>
                            <td style="padding:6px 8px;"><b style="color:${CAT_BD[cat]};">${CAT_LBL[cat] || cat}</b></td>
                            <td style="padding:6px 8px;">${TRIAL_MODE_LBL[trial] || trial}</td>
                            <td style="padding:6px 8px; color:${exp === 'accept' ? '#68e6a4' : (exp === 'reject' ? '#ff7d7d' : 'rgba(255,255,255,.55)')};">${exp || '--'}</td>
                            <td style="padding:6px 8px;">${target ? target + 'mm' : '--'}</td>
                            <td style="padding:6px 8px;">${must ? '<span style="color:#c084fc;">🔒 必过</span>' : '<span style="color:rgba(255,255,255,.3);">--</span>'}</td>
                            <td style="padding:6px 8px;">${blind > 0 ? `<span style="color:#79b8ff;">&lt; ${blind}mm</span>` : '<span style="color:rgba(255,255,255,.3);">--</span>'}</td>
                            <td style="padding:6px 8px; color:rgba(255,255,255,.7);">${fmt(s.count, 0)}</td>
                        </tr>
                    `;
                }).join('')}
                </tbody>
            </table>
        `;
        // 全选当前筛选
        const checkAll = $('i2-av-picker-check-all');
        if (checkAll) {
            const allChecked = filtered.every(s => (picker.tempSelected || new Set()).has(Number(s.id)));
            checkAll.checked = allChecked && filtered.length > 0;
            checkAll.addEventListener('change', () => {
                const setOn = checkAll.checked;
                filtered.forEach(s => {
                    if (setOn) picker.tempSelected.add(Number(s.id));
                    else picker.tempSelected.delete(Number(s.id));
                });
                renderPickerList();
            });
        }
        // 行点击 = toggle
        list.querySelectorAll('tr[data-pick-id]').forEach(tr => {
            tr.addEventListener('click', (ev) => {
                if (ev.target.tagName === 'INPUT') return;
                const id = Number(tr.dataset.pickId);
                if (picker.tempSelected.has(id)) picker.tempSelected.delete(id);
                else picker.tempSelected.add(id);
                renderPickerList();
            });
        });
        list.querySelectorAll('input.i2-av-picker-row-chk').forEach(chk => {
            chk.addEventListener('change', (ev) => {
                ev.stopPropagation();
                const id = Number(chk.dataset.pickId);
                if (chk.checked) picker.tempSelected.add(id);
                else picker.tempSelected.delete(id);
                const sel = $('i2-av-picker-selected');
                if (sel) sel.textContent = `已选 ${picker.tempSelected.size} 条`;
            });
        });
    }

    async function runValidation() {
        const ids = selectedIds();
        if (!ids.length) {
            setStatus('请先选择会话', true);
            return;
        }
        const maxAccum = Number($('i2-av-max')?.value || 14);
        const randomCount = Number($('i2-av-random')?.value || 50);
        const seed = Number($('i2-av-seed')?.value || 20260515);
        const randomMode = String($('i2-av-random-mode')?.value || 'mixed');
        const mcuShellMode = !!($('i2-av-mcu-shell')?.checked);
        console.log('[i2_av] runValidation params:', { ids: ids.length, maxAccum, randomCount, seed, randomMode, mcuShellMode, raw_input: $('i2-av-random')?.value });
        state.running = true;
        const runBtn = $('i2-av-run');
        if (runBtn) runBtn.disabled = true;
        const shellTag = mcuShellMode ? '[MCU等价]' : '[算法理论]';
        setStatus(`${shellTag} 正在验证 ${ids.length} 条会话 × ${randomCount} trial，请求最多 ${maxAccum} 次；API 自动按频率裁剪 2k=10 / 3k=14... (异步)`);
        try {
            // 先尝试异步 start; 不可用回退同步
            const startResp = (typeof API.i2Algo.runStart === 'function')
                ? await API.i2Algo.runStart(ids, maxAccum, randomCount, seed, 1000, randomMode, 0, mcuShellMode)
                : null;
            let res;
            if (startResp && startResp.success && startResp.task_id) {
                res = await pollI2ValidationTask(startResp.task_id);
            } else {
                // 回退同步
                res = await API.i2Algo.run(ids, maxAccum, randomCount, seed, 1000, randomMode, 0, mcuShellMode);
            }
            if (!res || !res.success) throw new Error((res && (res.error || res.reason)) || '验证失败');
            state.result = res;
            state.algoMeta = {
                algo_version: res.algo_version || (state.algoMeta || {}).algo_version,
                algo_summary: res.algo_summary || (state.algoMeta || {}).algo_summary,
                algo_filter_mode: res.algo_filter_mode ?? res.filter_mode ?? (state.algoMeta || {}).algo_filter_mode,
            };
            renderAlgoBadge(state.algoMeta);
            state.activeFailure = null;
            state.activeDetail = null;
            state.activeStepIdx = null;
            const summary = Array.isArray(res.summary) ? res.summary : [];
            state.activeSummarySessionId = summary.length ? Number(summary[0].session_id) : null;
            chooseDefaultSampleFilterForActiveSession();
            renderResult();
            renderDetail(null);
            const insufficient = (summary || []).reduce((acc, r) => acc + Number(r.insufficient_accum_count || 0), 0);
            setStatus(`完成：算法失败 ${res.failure_total || 0} 个，累加不足 ${insufficient} 个，成功样本也可切换查看`);
            saveHistorySnapshot(res, { auto: true }).catch(() => {});
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), true);
        } finally {
            state.running = false;
            if (runBtn) runBtn.disabled = false;
        }
    }

    async function pollI2ValidationTask(taskId) {
        // 轮询直到 done/error.
        const t0 = Date.now();
        let last = '';
        // 显示进度条
        const progWrap = $('i2-av-progress-wrap');
        const progBar = $('i2-av-progress-bar');
        const progMsg = $('i2-av-progress-msg');
        const progElapsed = $('i2-av-progress-elapsed');
        if (progWrap) progWrap.style.display = 'block';
        if (progBar) progBar.style.width = '0%';
        try {
            while (true) {
                await new Promise(r => setTimeout(r, 800));
                let st;
                try {
                    st = await API.i2Algo.runStatus(taskId);
                } catch (e) {
                    continue;
                }
                if (!st || !st.success) {
                    throw new Error((st && st.error) || '查询任务失败');
                }
                const elapsed = ((Date.now() - t0) / 1000).toFixed(0);
                if (progElapsed) progElapsed.textContent = `${elapsed}s`;
                const prog = st.progress || {};
                const phase = prog.phase || st.state || '';
                // 进度条计算: session_idx / total_sessions, 在 session 内按 trial_idx 细分
                const sIdx = Number(prog.session_idx || 0);
                const sTot = Number(prog.total_sessions || 0);
                const tIdx = Number(prog.trial_idx || 0);
                const tTot = Number(prog.trials_in_session || 0);
                let pct = 0;
                if (sTot > 0) {
                    const sBase = ((Math.max(0, sIdx - 1)) / sTot) * 100;
                    const sStep = (1 / sTot) * 100;
                    const tFrac = tTot > 0 ? (tIdx / tTot) : 0;
                    pct = Math.min(99, sBase + sStep * tFrac);
                }
                if (progBar) progBar.style.width = pct.toFixed(1) + '%';
                let msg;
                if (st.state === 'queued') {
                    msg = `排队中`;
                } else if (st.state === 'running') {
                    if (phase === 'session_start') {
                        msg = `[${sIdx}/${sTot}] 开始 ${prog.scene || ('s' + prog.session_id)}`;
                    } else if (phase === 'trial') {
                        msg = `[${sIdx}/${sTot}] s${prog.session_id} trial ${tIdx}/${tTot} (累计 ${prog.trials_done_total || 0})`;
                    } else {
                        msg = `运行中: ${st.last_msg || ''}`;
                    }
                } else if (st.state === 'done') {
                    if (progBar) progBar.style.width = '100%';
                    if (progMsg) progMsg.textContent = `完成 (${elapsed}s)`;
                    setTimeout(() => { if (progWrap) progWrap.style.display = 'none'; }, 1500);
                    return st.result;
                } else if (st.state === 'error') {
                    if (progWrap) progWrap.style.display = 'none';
                    throw new Error(st.error || '任务失败');
                } else {
                    msg = `${st.state || ''}`;
                }
                if (progMsg) progMsg.textContent = msg;
                if (msg && msg !== last) {
                    setStatus(`[${elapsed}s] ${msg}`);
                    last = msg;
                }
            }
        } catch (e) {
            if (progWrap) progWrap.style.display = 'none';
            throw e;
        }
    }

    function renderResult() {
        const res = state.result || {};
        const meta = $('i2-av-result-meta');
        if (meta) {
            if (res.success) {
                const algoVersion = fmt(res.algo_version || res.dll_version);
                const algoSummary = fmt(res.algo_summary, '');
                const algoBuild = fmt(res.algo_build_stamp || res.dll_build_stamp, '');
                const algoAbi = fmt(res.algo_abi_version || res.dll_abi_version, '');
                const filterText = fmt(res.algo_filter_mode ?? res.filter_mode);
                meta.textContent = `已选${selectedIds().length}条，请求最多${res.max_accum}次，API按频率裁剪2k=10/3k=14，随机${res.random_count}次，模式=${fmt(res.random_mode)}，seed=${res.seed}，算法=${algoVersion}${algoBuild ? `，build=${algoBuild}` : ''}${algoAbi ? `，abi=${algoAbi}` : ''}，filter=${filterText}${algoSummary ? `，优化=${algoSummary}` : ''}`;
                meta.title = meta.textContent;
            } else {
                meta.textContent = '';
                meta.title = '';
            }
        }
        renderSummary(res.summary || []);
        normalizeSampleFilter();
        renderSamples();
    }

    function renderSummary(rows) {
        const body = $('i2-av-summary-body');
        if (!body) return;
        if (!rows.length) {
            body.innerHTML = '<tr><td colspan="6" class="i2-av-empty">没有结果</td></tr>';
            return;
        }
        body.innerHTML = rows.map(r => {
            const validCount = r.validatable_count ?? r.enough_count ?? r.trial_count;
            const validOk = r.validatable_success_count ?? r.enough_success_count ?? r.success_count;
            const validRate = r.validatable_success_rate ?? r.enough_success_rate ?? r.success_rate;
            const failCount = Number(r.failure_count ?? 0);
            const insufficient = Number(r.insufficient_accum_count ?? 0);
            const undecided = Number(r.undecided_count ?? 0);
            const falseAccept = Number(r.false_accept_count ?? 0);
            const falseReject = Number(r.false_reject_count ?? 0);
            const issueText = `败${failCount}/缺${insufficient}`;
            const capText = r.effective_max_accum ? `cap${fmt(r.effective_max_accum)}` : '';
            const label = r.label || {};
            const cat = label.category || r.category || 'unknown';
            // 类别 chip (用 emoji + 缩写, 紧凑)
            const CAT_CHIP = {
                air: '🔴空', cover: '🟠扣', target: '🟢标',
                slipway: '🔵滑', mixed: '🟣混', unknown: '⚪未',
            };
            const CAT_COLOR = {
                air: '#ff7d7d', cover: '#ffb86c', target: '#38d996',
                slipway: '#79b8ff', mixed: '#c084fc', unknown: 'rgba(255,255,255,.45)',
            };
            const catChip = `<span style="color:${CAT_COLOR[cat] || '#ccc'}; font-weight:700;" title="${esc(cat)}">${CAT_CHIP[cat] || cat}</span>`;
            const tagText = [
                label.category && label.category !== 'unknown' ? label.category : '',
                r.expected ? `期望:${r.expected}` : '',
                capText,
                r.session_freq_raw ? `${r.session_freq_raw}Hz` : '',
                r.expected_peak != null ? `目标峰:${r.expected_peak}` : '',
            ].filter(Boolean).join(' · ');
            const title = [
                `会话 ${fmt(r.session_id)} ${fmt(r.scene, '')}`,
                tagText,
                `原始=${fmt(r.raw_count)} 验证=${fmt(r.trial_count)}`,
                `可验证=${fmt(validOk)}/${fmt(validCount)} (${fmt(validRate)}%)`,
                `满次数=${fmt(r.enough_success_count)}/${fmt(r.enough_count)} (${fmt(r.enough_success_rate)}%)`,
                `累加不足=${fmt(insufficient)} 未决=${fmt(undecided)} 误接收=${fmt(falseAccept)} 误拒绝=${fmt(falseReject)} 失败信号=${fmt(r.failure_target_signal_count)}/${fmt(r.failure_count)}`,
            ].join('\n');
            return `
                <tr class="clickable ${Number(r.session_id) === Number(state.activeSummarySessionId) ? 'active' : ''}" data-summary-session-id="${fmt(r.session_id, '')}" title="${esc(title)}">
                    <td><span style="white-space:nowrap;">${catChip} ${fmt(r.session_id)}</span></td>
                    <td class="${clsByRate(validRate)}">${fmt(validOk)}/${fmt(validCount)} (${fmt(validRate)}%)</td>
                    <td><div class="clip" title="${esc(r.scene)}${tagText ? `\n${esc(tagText)}` : ''}">${esc(tagText || r.scene)}</div></td>
                    <td>${fmt(r.raw_count)}</td>
                    <td>${fmt(r.trial_count)}</td>
                    <td class="${failCount || insufficient || undecided ? 'i2-av-warn' : ''}">${issueText}</td>
                </tr>
            `;
        }).join('');
        body.querySelectorAll('tr[data-summary-session-id]').forEach(tr => {
            tr.addEventListener('click', () => {
                const sid = Number(tr.dataset.summarySessionId);
                if (!Number.isFinite(sid)) return;
                state.activeSummarySessionId = sid;
                state.activeFailure = null;
                state.activeDetail = null;
                state.activeStepIdx = null;
                chooseDefaultSampleFilterForActiveSession();
                renderSummary((state.result && state.result.summary) || []);
                renderSamples();
                renderDetail(null);
            });
        });
    }

    function activeSummaryRow() {
        const rows = (state.result && Array.isArray(state.result.summary)) ? state.result.summary : [];
        return rows.find(r => Number(r.session_id) === Number(state.activeSummarySessionId)) || rows[0] || null;
    }

    function currentSessionTrials() {
        const res = state.result || {};
        const all = Array.isArray(res.trials) ? res.trials : [];
        const active = activeSummaryRow();
        if (!active) return all;
        return all.filter(r => Number(r.session_id) === Number(active.session_id));
    }

    function currentSampleRows() {
        const all = currentSessionTrials();
        if (state.sampleFilter === 'insufficient') return all.filter(r => r.sample_status === 'insufficient_accum' || r.validation_excluded);
        if (state.sampleFilter === 'success') return all.filter(r => !!r.success);
        if (state.sampleFilter === 'all') return all;
        return all.filter(r => !r.success && !(r.sample_status === 'insufficient_accum' || r.validation_excluded));
    }

    function sampleCountsForActiveSession() {
        const all = currentSessionTrials();
        const fail = all.filter(r => !r.success && !(r.sample_status === 'insufficient_accum' || r.validation_excluded)).length;
        const insufficient = all.filter(r => r.sample_status === 'insufficient_accum' || r.validation_excluded).length;
        const success = all.filter(r => !!r.success).length;
        return { all, fail, insufficient, success };
    }

    function chooseDefaultSampleFilterForActiveSession() {
        const counts = sampleCountsForActiveSession();
        if (counts.fail > 0) state.sampleFilter = 'fail';
        else if (counts.insufficient > 0) state.sampleFilter = 'insufficient';
        else if (counts.success > 0) state.sampleFilter = 'success';
        else state.sampleFilter = 'all';
    }

    function normalizeSampleFilter() {
        const counts = sampleCountsForActiveSession();
        const failCount = counts.fail;
        const insufficientCount = counts.insufficient;
        const okCount = counts.success;
        if (state.sampleFilter === 'fail' && failCount === 0) {
            state.sampleFilter = okCount > 0 ? 'success' : (insufficientCount > 0 ? 'insufficient' : 'all');
        } else if (state.sampleFilter === 'success' && okCount === 0 && failCount > 0) {
            state.sampleFilter = 'fail';
        } else if (state.sampleFilter === 'insufficient' && insufficientCount === 0 && okCount > 0) {
            state.sampleFilter = 'success';
        }
    }

    function renderSamples() {
        normalizeSampleFilter();
        const rows = currentSampleRows();
        const active = activeSummaryRow();
        const counts = sampleCountsForActiveSession();
        const all = counts.all;
        const failCount = counts.fail;
        const insufficientCount = counts.insufficient;
        const okCount = counts.success;
        const activeEl = $('i2-av-active-session');
        if (activeEl) {
            activeEl.textContent = active ? `会话 ${fmt(active.session_id)} ${fmt(active.scene, '')}` : '未选会话';
        }
        const countEl = $('i2-av-sample-count');
        if (countEl) countEl.textContent = `当前 ${rows.length} 条，成功 ${okCount} 条，算法失败 ${failCount} 条，累加不足 ${insufficientCount} 条`;
        const filterLabels = {
            fail: `失败 ${failCount}`,
            insufficient: `累加不足 ${insufficientCount}`,
            success: `成功 ${okCount}`,
            all: `全部 ${all.length}`,
        };
        document.querySelectorAll('[data-sample-filter]').forEach(btn => {
            const key = btn.dataset.sampleFilter || 'fail';
            btn.classList.toggle('active', key === state.sampleFilter);
            btn.textContent = filterLabels[key] || key;
            btn.title = btn.textContent;
        });
        const body = $('i2-av-failure-body');
        if (!body) return;
        if (!rows.length) {
            body.innerHTML = '<tr><td colspan="6" class="i2-av-empty">暂无样本</td></tr>';
            return;
        }
        body.innerHTML = rows.map((r, idx) => {
            const target = r.target_signal_exists ? `有 z=${fmt(r.target_peak_z)}` : `无 z=${fmt(r.target_peak_z)}`;
            const excluded = r.sample_status === 'insufficient_accum' || r.validation_excluded;
            const active = state.activeFailure === r ? 'active' : '';
            const cap = r.effective_max_accum || (state.result || {}).max_accum;
            const reasonText = excluded ? `累加不足 ${fmt(r.steps)}/${fmt(cap)}` : fmt(r.decision_reason);
            const decisionText = `${fmt(r.expected)}/${excluded ? '不足' : fmt(r.decision)}`;
            const metricText = `${fmt(r.peak_index)}/${fmt(r.score)}`;
            // 数据ID: 单帧/最终波直接是这条记录的 db ref; 累加是起点->终点
            const isSingle = (r.trial_kind === '固件最终波' || r.trial_kind === '现场逐条');
            const idText = isSingle
                ? fmt(r.start_measure_id)
                : `${fmt(r.start_measure_id)}→${fmt(r.end_measure_id)} (${fmt(r.steps)}段)`;
            // 类型: 单段累加 / 固件最终波 / 现场单帧
            const kindMap = { '固件最终波': '最终波', '现场逐条': '单帧', '固件顺序': '单段累加', '随机组合': '单段累加', '随机抽样': '单段累加', '随机窗口': '单段累加', '随机起点': '单段累加', '滑窗': '滑窗累加' };
            const kindText = kindMap[r.trial_kind] || fmt(r.trial_kind);
            const rowTitle = [
                `场景=${fmt(r.scene, '')}`,
                `数据ID=${fmt(r.start_measure_id)}${isSingle ? '' : ' → ' + fmt(r.end_measure_id)}`,
                `类型=${fmt(r.trial_kind)} 次数=${fmt(r.steps)} cap=${fmt(cap)} freq=${fmt(r.session_freq_raw)}`,
                `期望=${fmt(r.expected)} 实际=${excluded ? 'insufficient' : fmt(r.decision)} 原因=${fmt(reasonText)}`,
                `距离=${fmt(r.algo_dist_mm)}mm 峰位=${fmt(r.peak_index)} 分数=${fmt(r.score)} 目标峰=${target}`,
            ].join('\n');
            return `
                <tr class="clickable ${active}" data-failure-idx="${idx}" title="${esc(rowTitle)}">
                    <td><div class="clip" title="${esc(idText)}">${esc(idText)}</div></td>
                    <td>${esc(kindText)}</td>
                    <td>${fmt(r.steps)}</td>
                    <td class="${excluded ? 'i2-av-warn' : (r.decision === r.expected ? 'i2-av-ok' : 'i2-av-bad')}">${decisionText}</td>
                    <td><div class="clip" title="${esc(reasonText)}">${esc(reasonText)}</div></td>
                    <td class="${r.target_signal_exists ? 'i2-av-warn' : ''}" title="${esc(target)}">${metricText}</td>
                </tr>
            `;
        }).join('');
        body.querySelectorAll('tr[data-failure-idx]').forEach(tr => {
            tr.addEventListener('click', () => {
                const idx = Number(tr.dataset.failureIdx);
                const item = rows[idx];
                loadDetail(item);
            });
        });
    }

    async function loadDetail(failure) {
        if (!failure) return;
        state.activeFailure = failure;
        renderSamples();
        setStatus(`正在读取样本：${failure.measure_ids.join(',')}`);
        // 自动切到 "波形" tab (用户点样本最可能想看波形)
        const waveBtn = document.querySelector('.i2-av-tab-btn[data-tab="wave"]');
        if (waveBtn) waveBtn.click();
        try {
            const res = await API.i2Algo.detail(failure.measure_ids, failure.expected_peak);
            if (!res || !res.success) throw new Error((res && (res.error || res.reason)) || '读取详情失败');
            state.activeDetail = res;
            state.activeStepIdx = res.best_step_idx || ((res.steps || []).length ? (res.steps || [])[res.steps.length - 1].idx : null);
            resetZoom(false);
            renderDetail(failure, res);
            setStatus(`详情已载入：${failure.measure_ids.length} 条累加`);
            if ($('i2-av-auto-trace')?.checked) pushTrace();
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), true);
        }
    }

    function renderDetail(failure, detail) {
        const kv = $('i2-av-detail-kv');
        const stepBody = $('i2-av-step-body');
        const pushBtn = $('i2-av-push-trace');
        if (pushBtn) pushBtn.disabled = !(failure && failure.measure_ids && failure.measure_ids.length);
        if (!failure || !detail) {
            if (kv) kv.innerHTML = '<div><label>状态</label><span>点击样本查看累加波形</span></div>';
            if (stepBody) stepBody.innerHTML = '<tr><td colspan="10" class="i2-av-empty">暂无详情</td></tr>';
            drawWave([], null, null, null);
            return;
        }
        const steps = detail.steps || [];
        const activeStep = steps.find(s => Number(s.idx) === Number(state.activeStepIdx)) || steps[steps.length - 1] || null;
        const activeWave = activeStep && activeStep.wave ? activeStep.wave : (detail.final_wave || []);
        const activeDiag = activeStep || {};
        const diag = detail.final_diag || {};
        const algoVersion = fmt(detail.algo_version || (state.result || {}).algo_version);
        const algoSummary = fmt(detail.algo_summary || (state.result || {}).algo_summary, '');
        const algoBuild = fmt(detail.algo_build_stamp || (state.result || {}).algo_build_stamp || (state.result || {}).dll_build_stamp, '');
        const algoAbi = fmt(detail.algo_abi_version || (state.result || {}).algo_abi_version || (state.result || {}).dll_abi_version, '');
        const algoFilter = fmt(detail.algo_filter_mode ?? detail.filter_mode ?? (state.result || {}).algo_filter_mode ?? (state.result || {}).filter_mode);
        if (kv) {
            // MCU 等价模式: 把每段决策路径打到 KV 里, 一眼看清是哪段哪条路径放行的
            const segLog = (failure && Array.isArray(failure.seg_log)) ? failure.seg_log : [];
            const mcuMode = !!(failure && failure.mcu_shell_mode);
            const mcuLine = mcuMode
                ? `<div class="full"><label>MCU路径</label><span title="stop=${esc(failure.mcu_stop_reason || '--')} path=${esc(failure.mcu_apply_path || '--')} dist=${fmt(failure.mcu_apply_dist_mm)}mm">外壳=${esc(failure.mcu_decision || '--')} 停止=${esc(failure.mcu_stop_reason || '--')} 放行路径=${esc(failure.mcu_apply_path || '--')} apply_dist=${fmt(failure.mcu_apply_dist_mm)}mm</span></div>`
                : '';
            const segLogLine = segLog.length
                ? `<div class="full"><label>逐段决策 (${segLog.length}段)</label><pre class="seg-log">${esc(segLog.map(s =>
                    `seg${String(s.seg).padStart(2,' ')}: ${(s.decision || '').padEnd(8)} ${(s.reason || '').padEnd(12)} fg=${s.final_gate ? 1 : 0} pk=${String(s.peak_idx ?? '-').padStart(4,' ')} cal=${String(s.cal_mm ?? 0).padStart(7,' ')}mm in_range=${s.in_range ? 'Y' : 'N'} min/flow=${fmt(s.min_seg)}/${fmt(s.flow_max_seg)} ovf=${s.ovf_risk ? 'Y' : 'N'}${s.mcu_path ? ' [' + s.mcu_path + ']' : ''}`
                  ).join('\n'))}</pre></div>`
                : '';
            kv.innerHTML = `
                <div class="wide"><label>场景</label><span title="${esc(failure.scene)}">${esc(failure.scene)}</span></div>
                <div><label>累加ID</label><span title="${esc(failure.measure_ids.join(','))}">${failure.measure_ids.length}条，${fmt(failure.start_measure_id)} 到 ${fmt(failure.end_measure_id)}</span></div>
                <div><label>样本结论</label><span>${fmt(failure.expected)} / <b class="${failure.decision === failure.expected ? 'i2-av-ok' : 'i2-av-bad'}">${fmt(failure.decision)}</b>，${failure.success ? '验证通过' : '验证未通过'}</span></div>
                <div><label>API口径</label><span>cap=${fmt(failure.effective_max_accum)}，freq=${fmt(failure.session_freq_raw)}，标签=${esc((failure.label && [failure.label.category, failure.label.trial_mode, failure.label.target_mm ? failure.label.target_mm + 'mm' : ''].filter(Boolean).join(' / ')) || '--')}</span></div>
                <div><label>结论原因</label><span title="${esc(failure.decision_reason || failure.reject_reason || '过程观察')}">${esc(failure.decision_reason || failure.reject_reason || '过程观察')}</span></div>
                <div><label>当前累加</label><span>第 ${fmt(activeStep && activeStep.idx)} 次，${activeStep && activeStep.idx === detail.best_step_idx ? '最好累加' : '可点击下表切换'}</span></div>
                <div><label>当前波形</label><span>目标 ${fmt(detail.expected_peak)}，峰 ${fmt(activeStep && activeStep.peak_index)}，z=${fmt(activeDiag.target_peak_z)}，${activeDiag.target_signal_exists ? '有信号' : '未确认'}</span></div>
                ${mcuLine}
                ${segLogLine}
                <div class="wide"><label>算法版本</label><span title="${esc(algoVersion)}">${esc(algoVersion)}${algoBuild ? `，build=${esc(algoBuild)}` : ''}${algoAbi ? `，abi=${esc(algoAbi)}` : ''}，filter=${esc(algoFilter)}</span></div>
                <div class="full"><label>优化摘要</label><span title="${esc(algoSummary)}">${esc(algoSummary || '--')}</span></div>
            `;
        }
        if (stepBody) {
            const fmtCand = (cands, slot) => {
                const c = (cands || []).find(x => Number(x.ci) === slot);
                if (!c || !Number.isFinite(Number(c.cand_idx)) || Number(c.cand_idx) <= 0) {
                    return `<td class="i2-av-cand empty">--</td>`;
                }
                const sel = c.selected ? ' selected' : '';
                const flag = c.selected ? '★ ' : '  ';
                const lines = [
                    `${flag}#${c.ci + 1}  idx=${fmt(c.cand_idx)}  amp=${fmt(c.cand_amp)}`,
                    `      score=${fmt(c.cand_score)}  z=${fmt(c.cand_z)}  prom=${fmt(c.cand_prominence)}`,
                    `      m=${fmt(c.cand_margin)}  m比=${fmt(c.cand_margin_ratio_x100)}%  w=${fmt(c.cand_width)}`,
                ].join('\n');
                return `<td class="i2-av-cand${sel}" title="ci=${c.ci} idx=${fmt(c.cand_idx)} val=${fmt(c.cand_val)} amp=${fmt(c.cand_amp)} margin=${fmt(c.cand_margin)} margin_ratio_x100=${fmt(c.cand_margin_ratio_x100)} z_x100=${fmt(c.cand_z_x100)} prom=${fmt(c.cand_prominence)} width_x100=${fmt(c.cand_width_x100)} score=${fmt(c.cand_score)}">${esc(lines)}</td>`;
            };
            stepBody.innerHTML = steps.length ? steps.map(s => `
                <tr class="clickable ${Number(s.idx) === Number(state.activeStepIdx) ? 'active' : ''}" data-step-idx="${fmt(s.idx)}">
                    <td>${fmt(s.idx)}</td><td>${fmt(s.measure_id)}</td>
                    <td class="${s.decision === 'accept' ? 'i2-av-ok' : (s.decision === 'reject' ? 'i2-av-bad' : 'i2-av-warn')}">${fmt(s.decision)}</td>
                    <td>${fmt(s.decision_reason)}</td><td>${fmt(s.algo_dist_mm)}</td><td>${fmt(s.peak_index)}</td>
                    <td>${fmt(s.score)}</td><td>${fmt(s.z_like)}</td><td>${fmt(s.stable_count)}</td><td>${fmt(s.target_peak_z)}</td>
                    ${fmtCand(s.candidates, 0)}${fmtCand(s.candidates, 1)}${fmtCand(s.candidates, 2)}${fmtCand(s.candidates, 3)}
                </tr>
            `).join('') : '<tr><td colspan="14" class="i2-av-empty">暂无步骤</td></tr>';
            stepBody.querySelectorAll('tr[data-step-idx]').forEach(tr => {
                tr.addEventListener('click', () => {
                    state.activeStepIdx = Number(tr.dataset.stepIdx);
                    renderDetail(state.activeFailure, state.activeDetail);
                    if ($('i2-av-auto-trace')?.checked) pushTrace();
                });
            });
        }
        drawWave(activeWave, detail.expected_peak, activeDiag.global_peak_bin, activeStep);
        const meta = $('i2-av-wave-meta');
        if (meta) meta.textContent = `当前显示：第 ${fmt(activeStep && activeStep.idx)} 次累加，${(activeWave || []).length} 点；目标峰 ${fmt(detail.expected_peak)}；全局峰 ${fmt(activeDiag.global_peak_bin)}；峰位 ${fmt(activeStep && activeStep.peak_index)}；距离 ${fmt(activeStep && activeStep.algo_dist_mm)}mm`;
    }

    function getActiveWave() {
        const detail = state.activeDetail || {};
        const steps = detail.steps || [];
        const activeStep = steps.find(s => Number(s.idx) === Number(state.activeStepIdx)) || steps[steps.length - 1] || null;
        return {
            wave: activeStep && activeStep.wave ? activeStep.wave : (detail.final_wave || []),
            expectedPeak: detail.expected_peak,
            globalPeak: activeStep ? activeStep.global_peak_bin : (detail.final_diag || {}).global_peak_bin,
            step: activeStep,
        };
    }

    function syncViewportInputs(wave) {
        const startEl = $('i2-av-wave-start');
        const endEl = $('i2-av-wave-end');
        const n = (wave || []).length || 1200;
        let start = Math.max(0, Math.min(n - 1, Number(state.waveViewport.start) || 0));
        let end = Math.max(start + 1, Math.min(n, Number(state.waveViewport.end) || n));
        state.waveViewport = { start, end };
        if (startEl) { startEl.max = String(Math.max(0, n - 1)); startEl.value = String(start); }
        if (endEl) { endEl.max = String(n); endEl.value = String(end); }
    }

    function setViewport(start, end) {
        const { wave } = getActiveWave();
        const n = (wave || []).length || 1;
        let ns = Math.max(0, Math.min(n - 1, Math.round(start)));
        let ne = Math.max(ns + 1, Math.min(n, Math.round(end)));
        state.waveViewport = { start: ns, end: ne };
        renderDetail(state.activeFailure, state.activeDetail);
    }

    function resetZoom(render = true) {
        const { wave } = getActiveWave();
        state.waveViewport = { start: 0, end: (wave || []).length || 1200 };
        if (render) renderDetail(state.activeFailure, state.activeDetail);
    }

    function zoomAround(center, half = 90) {
        const { wave } = getActiveWave();
        const n = (wave || []).length;
        const c = Number(center);
        if (!n || !Number.isFinite(c)) return;
        setViewport(Math.max(0, c - half), Math.min(n, c + half));
    }

    function zoomToBest() {
        const detail = state.activeDetail;
        if (!detail || !detail.best_step_idx) return;
        state.activeStepIdx = detail.best_step_idx;
        renderDetail(state.activeFailure, state.activeDetail);
        if ($('i2-av-auto-trace')?.checked) pushTrace();
    }

    function drawWave(wave, expectedPeak, globalPeak, step) {
        const canvas = $('i2-av-wave');
        if (!canvas) return;
        const rect = canvas.getBoundingClientRect();
        const dpr = window.devicePixelRatio || 1;
        const w = Math.max(300, Math.round(rect.width || 380));
        const h = Math.max(180, Math.round(rect.height || 220));
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
        const ctx = canvas.getContext('2d');
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, w, h);
        ctx.fillStyle = 'rgba(0,0,0,.18)';
        ctx.fillRect(0, 0, w, h);
        ctx.strokeStyle = 'rgba(255,255,255,.10)';
        ctx.lineWidth = 1;
        for (let i = 1; i < 4; i++) {
            const y = Math.round((h * i) / 4);
            ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
        }
        if (!wave || !wave.length) {
            ctx.fillStyle = 'rgba(255,255,255,.55)';
            ctx.fillText('暂无波形', w / 2 - 24, h / 2);
            return;
        }
        syncViewportInputs(wave);
        const start = state.waveViewport.start;
        const end = state.waveViewport.end;
        const slice = wave.slice(start, end);
        let min = Infinity, max = -Infinity;
        for (const v of slice) {
            const n = Number(v);
            if (n < min) min = n;
            if (n > max) max = n;
        }
        if (!Number.isFinite(min) || !Number.isFinite(max) || max <= min) {
            min = 0; max = 1;
        }
        const padL = 48, padR = 16, padT = 18, padB = 30;
        const plotW = Math.max(1, w - padL - padR);
        const plotH = Math.max(1, h - padT - padB);
        state.waveGeom = { padL, padR, padT, padB, plotW, plotH, start, end, sliceLen: slice.length };
        const xOf = i => padL + (i / Math.max(1, slice.length - 1)) * plotW;
        const yOf = v => padT + (1 - (Number(v) - min) / (max - min)) * plotH;
        ctx.strokeStyle = 'rgba(255,255,255,.10)';
        ctx.fillStyle = 'rgba(255,255,255,.58)';
        ctx.font = '11px sans-serif';
        ctx.textAlign = 'right';
        ctx.textBaseline = 'middle';
        for (let i = 0; i <= 5; i++) {
            const yv = min + (max - min) * i / 5;
            const y = yOf(yv);
            ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(w - padR, y); ctx.stroke();
            ctx.fillText(String(Math.round(yv)), padL - 5, y);
        }
        ctx.textAlign = 'center';
        ctx.textBaseline = 'top';
        for (let i = 0; i <= 6; i++) {
            const x = padL + plotW * i / 6;
            const idx = Math.round(start + (slice.length - 1) * i / 6);
            ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, padT + plotH); ctx.stroke();
            ctx.fillText(String(idx), x, padT + plotH + 6);
        }
        ctx.strokeStyle = '#4cc9f0';
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        for (let i = 0; i < slice.length; i++) {
            const x = xOf(i);
            const y = yOf(slice[i]);
            if (i === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
        }
        ctx.stroke();
        function marker(bin, color, label) {
            const b = Number(bin);
            if (!Number.isFinite(b) || b < start || b >= end) return;
            const x = xOf(b - start);
            ctx.strokeStyle = color;
            ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, padT + plotH); ctx.stroke();
            ctx.fillStyle = color;
            ctx.textAlign = 'left';
            ctx.textBaseline = 'top';
            ctx.fillText(label + ' ' + Math.round(b), Math.min(w - 90, x + 4), padT + 6);
        }
        marker(step && step.peak_index, '#ff7d7d', '算法峰');
        marker(expectedPeak, '#ffd166', '目标');
        marker(globalPeak, '#ff7d7d', '全局');

        // top4 候选峰：按 ci 配色，selected 实线粗，其它虚线细；并在波形上点出峰顶
        const candPalette = ['#7cf7c7', '#5fa8ff', '#c79bff', '#ff9e6b'];
        const cands = (step && Array.isArray(step.candidates)) ? step.candidates : [];
        for (const c of cands) {
            const b = Number(c && c.cand_idx);
            if (!Number.isFinite(b) || b <= 0 || b < start || b >= end) continue;
            const slot = Math.max(0, Math.min(3, Number(c.ci) || 0));
            const color = candPalette[slot];
            const x = xOf(b - start);
            ctx.save();
            ctx.strokeStyle = color;
            ctx.lineWidth = c.selected ? 1.6 : 1.0;
            if (!c.selected) ctx.setLineDash([4, 4]);
            ctx.beginPath();
            ctx.moveTo(x, padT);
            ctx.lineTo(x, padT + plotH);
            ctx.stroke();
            ctx.restore();
            // 峰顶圆点：优先用波形数据本身的 y，避免幅值轴差异
            const wIdx = b - start;
            const wVal = (wIdx >= 0 && wIdx < slice.length) ? Number(slice[wIdx]) : NaN;
            if (Number.isFinite(wVal)) {
                const y = yOf(wVal);
                ctx.beginPath();
                ctx.fillStyle = color;
                ctx.arc(x, y, c.selected ? 4 : 2.8, 0, Math.PI * 2);
                ctx.fill();
            }
            ctx.fillStyle = color;
            ctx.textAlign = 'left';
            ctx.textBaseline = 'top';
            const tag = (c.selected ? '★' : '') + `top${slot + 1} ${Math.round(b)}`;
            ctx.fillText(tag, Math.min(w - 90, x + 4), padT + 22 + slot * 12);
        }

        if (state.waveHoverX != null && state.waveGeom) {
            const rectNow = canvas.getBoundingClientRect();
            const hx = state.waveHoverX - rectNow.left;
            if (hx >= padL && hx <= padL + plotW) {
                const localIdx = Math.max(0, Math.min(slice.length - 1, Math.round(((hx - padL) / plotW) * (slice.length - 1))));
                const absIdx = start + localIdx;
                const val = slice[localIdx];
                const cx = xOf(localIdx);
                const cy = yOf(val);
                ctx.strokeStyle = 'rgba(255,255,255,.35)';
                ctx.setLineDash([3, 3]);
                ctx.beginPath(); ctx.moveTo(cx, padT); ctx.lineTo(cx, padT + plotH); ctx.moveTo(padL, cy); ctx.lineTo(padL + plotW, cy); ctx.stroke();
                ctx.setLineDash([]);
                const text = `idx=${absIdx} adc=${val}`;
                const tw = ctx.measureText(text).width + 10;
                let tx = cx + 8, ty = cy - 24;
                if (tx + tw > w - padR) tx = cx - tw - 8;
                if (ty < padT) ty = cy + 8;
                ctx.fillStyle = 'rgba(0,0,0,.78)';
                ctx.fillRect(tx, ty, tw, 20);
                ctx.strokeStyle = 'rgba(76,201,240,.7)';
                ctx.strokeRect(tx, ty, tw, 20);
                ctx.fillStyle = '#fff';
                ctx.textAlign = 'left';
                ctx.textBaseline = 'middle';
                ctx.fillText(text, tx + 5, ty + 10);
            }
        }

        const it = state.waveInteract;
        if (it && it.mode === 'box') {
            const rectNow = canvas.getBoundingClientRect();
            const x0 = Math.max(padL, Math.min(padL + plotW, it.startX - rectNow.left));
            const x1 = Math.max(padL, Math.min(padL + plotW, it.currentX - rectNow.left));
            const bx = Math.min(x0, x1);
            const bw = Math.abs(x1 - x0);
            ctx.fillStyle = 'rgba(255,209,102,.12)';
            ctx.fillRect(bx, padT, bw, plotH);
            ctx.strokeStyle = 'rgba(255,209,102,.9)';
            ctx.setLineDash([4, 3]);
            ctx.strokeRect(bx, padT, bw, plotH);
            ctx.setLineDash([]);
        }
    }

    function bindWaveControls() {
        if (state.waveBound) return;
        state.waveBound = true;
        const canvas = $('i2-av-wave');
        const startEl = $('i2-av-wave-start');
        const endEl = $('i2-av-wave-end');
        const pxToIndex = (clientX) => {
            const g = state.waveGeom;
            if (!g || !canvas) return null;
            const rect = canvas.getBoundingClientRect();
            const x = clientX - rect.left;
            const ratio = Math.max(0, Math.min(1, (x - g.padL) / g.plotW));
            return g.start + ratio * Math.max(1, g.sliceLen - 1);
        };
        const applyInputs = () => setViewport(Number(startEl?.value || 0), Number(endEl?.value || 1));
        startEl?.addEventListener('change', applyInputs);
        endEl?.addEventListener('change', applyInputs);
        $('i2-av-zoom-reset')?.addEventListener('click', () => resetZoom(true));
        $('i2-av-zoom-best')?.addEventListener('click', zoomToBest);
        $('i2-av-zoom-target')?.addEventListener('click', () => zoomAround((state.activeDetail || {}).expected_peak, 90));
        $('i2-av-zoom-peak')?.addEventListener('click', () => {
            const { step, globalPeak } = getActiveWave();
            zoomAround(step && Number.isFinite(Number(step.peak_index)) ? Number(step.peak_index) : globalPeak, 90);
        });
        if (!canvas) return;
        canvas.addEventListener('wheel', (e) => {
            const { wave } = getActiveWave();
            if (!wave || !wave.length || !state.waveGeom) return;
            e.preventDefault();
            const focus = pxToIndex(e.clientX);
            if (focus == null) return;
            const span = state.waveViewport.end - state.waveViewport.start;
            const factor = e.deltaY > 0 ? 1.25 : 0.8;
            const nextSpan = Math.max(8, Math.min(wave.length, Math.round(span * factor)));
            const leftRatio = (focus - state.waveViewport.start) / Math.max(1, span);
            let ns = Math.round(focus - leftRatio * nextSpan);
            let ne = ns + nextSpan;
            if (ns < 0) { ns = 0; ne = nextSpan; }
            if (ne > wave.length) { ne = wave.length; ns = Math.max(0, ne - nextSpan); }
            setViewport(ns, ne);
        }, { passive: false });
        canvas.addEventListener('mousedown', (e) => {
            if (e.button !== 0 || !state.waveGeom) return;
            state.waveInteract = {
                mode: e.shiftKey ? 'box' : 'pan',
                startX: e.clientX,
                currentX: e.clientX,
                vs0: state.waveViewport.start,
                ve0: state.waveViewport.end,
            };
            canvas.style.cursor = e.shiftKey ? 'crosshair' : 'grabbing';
            e.preventDefault();
        });
        window.addEventListener('mousemove', (e) => {
            state.waveHoverX = e.clientX;
            const it = state.waveInteract;
            const g = state.waveGeom;
            if (!it || !it.mode || !g) {
                if (state.activeDetail) renderDetail(state.activeFailure, state.activeDetail);
                return;
            }
            if (it.mode === 'pan') {
                const { wave } = getActiveWave();
                const dxPx = e.clientX - it.startX;
                const dxIdx = -Math.round((dxPx / g.plotW) * (it.ve0 - it.vs0));
                let ns = it.vs0 + dxIdx;
                let ne = it.ve0 + dxIdx;
                if (ns < 0) { ne -= ns; ns = 0; }
                if (ne > wave.length) { ns -= (ne - wave.length); ne = wave.length; }
                state.waveViewport = { start: Math.max(0, ns), end: Math.min(wave.length, ne) };
                renderDetail(state.activeFailure, state.activeDetail);
            } else {
                it.currentX = e.clientX;
                renderDetail(state.activeFailure, state.activeDetail);
            }
        });
        window.addEventListener('mouseup', (e) => {
            const it = state.waveInteract;
            if (!it || !it.mode) return;
            canvas.style.cursor = 'crosshair';
            if (it.mode === 'box') {
                const a = pxToIndex(it.startX);
                const b = pxToIndex(e.clientX);
                if (a != null && b != null && Math.abs(a - b) >= 4) {
                    state.waveInteract = null;
                    setViewport(Math.min(a, b), Math.max(a, b));
                    return;
                }
            }
            state.waveInteract = null;
            renderDetail(state.activeFailure, state.activeDetail);
        });
        canvas.addEventListener('mouseleave', () => {
            state.waveHoverX = null;
            renderDetail(state.activeFailure, state.activeDetail);
        });
        canvas.addEventListener('dblclick', () => resetZoom(true));
    }

    function bindHorizontalScroll() {
        document.querySelectorAll('.i2-av-hscroll').forEach(el => {
            if (el.dataset.dragBound === '1') return;
            el.dataset.dragBound = '1';
            const drag = { active: false, x: 0, left: 0, moved: false };
            el.addEventListener('mousedown', (e) => {
                if (e.button !== 0) return;
                drag.active = true;
                drag.x = e.clientX;
                drag.left = el.scrollLeft;
                drag.moved = false;
                el.classList.add('dragging');
            });
            window.addEventListener('mousemove', (e) => {
                if (!drag.active) return;
                const dx = e.clientX - drag.x;
                if (Math.abs(dx) > 3) drag.moved = true;
                el.scrollLeft = drag.left - dx;
                if (drag.moved) e.preventDefault();
            });
            window.addEventListener('mouseup', () => {
                if (!drag.active) return;
                drag.active = false;
                window.setTimeout(() => { drag.moved = false; }, 0);
                el.classList.remove('dragging');
            });
            el.addEventListener('click', (e) => {
                if (!drag.moved) return;
                e.preventDefault();
                e.stopPropagation();
            }, true);
        });
    }

    async function pushTrace() {
        const failure = state.activeFailure;
        if (!failure || !failure.measure_ids || !failure.measure_ids.length) return;
        try {
            const count = Math.max(1, Number(state.activeStepIdx || failure.measure_ids.length));
            const ids = failure.measure_ids.slice(0, Math.min(count, failure.measure_ids.length));
            const resp = await API.debugDb.replayAccum(ids, false, 'raw', 1.0);
            if (resp && resp.success && resp.trace && window.AlgoTracePanel && typeof window.AlgoTracePanel.ingestTrace === 'function') {
                const raw = Object.assign({}, failure, resp.result || {}, {
                    accumSelection: {
                        enabled: true,
                        mode: 'validation',
                        count: ids.length,
                        measureIds: ids,
                        filterMode: 'raw',
                    },
                    accumulated_count: ids.length,
                    accumulated_measure_ids: ids,
                });
                window.AlgoTracePanel.ingestTrace(resp.trace, raw);
            } else {
                await API.debugDb.replayAccum(ids, true, 'raw', 1.0);
            }
            setStatus(`已推送到算法跟踪：${ids.length} 条累加`);
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), true);
        }
    }

    // ----------- 历史版本快照（A+B 合体, 持久化） -----------
    function shortAlgoVer(version) {
        const s = String(version || '');
        // 截 v8.52-air-safe-ratio 这种
        const m = s.match(/v\d+(?:\.\d+)*[\w-]*/i);
        if (m) return m[0];
        if (s.length > 18) return s.slice(0, 16) + '…';
        return s || 'unknown';
    }

    function shortTimeLabel(savedAt) {
        const t = String(savedAt || '');
        // 输入是 "YYYY-MM-DD HH:MM:SS"，简化成 "MM-DD HH:MM"
        const m = t.match(/(\d{2,4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/);
        if (m) return `${m[2]}-${m[3]} ${m[4]}:${m[5]}`;
        return t;
    }

    function buildHistoryPayloadFromResult(res, extras = {}) {
        if (!res || typeof res !== 'object') return null;
        const sessionIds = Array.from(state.selected || []).map(Number).filter(v => Number.isFinite(v) && v > 0);
        return Object.assign({}, res, {
            // 不要让前端 saveAt 覆盖掉后端的 saved_at；这里只放运行时上下文
            session_ids: sessionIds,
            max_accum: Number($('i2-av-max')?.value || 14),
            random_count: Number($('i2-av-random')?.value || 50),
            random_mode: String($('i2-av-random-mode')?.value || 'mixed'),
            seed: Number($('i2-av-seed')?.value || 0),
            label: extras.label || res.label || '',
            pinned: !!(extras.pinned || res.pinned),
        });
    }

    async function saveHistorySnapshot(res, opts = {}) {
        if (!res || !res.success) return null;
        const payload = buildHistoryPayloadFromResult(res, opts);
        if (!payload) return null;
        const label = opts.auto ? '' : (opts.label || '');
        try {
            const resp = await API.i2Algo.historySave(payload, label);
            if (resp && resp.success) {
                state.activeSnapId = resp.item && resp.item.id;
                await loadHistory();
                return resp.item;
            }
            setStatus((resp && resp.error) || '保存历史失败', true);
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), true);
        }
        return null;
    }

    async function loadHistory() {
        try {
            const resp = await API.i2Algo.historyList(false, 200);
            if (resp && resp.success) {
                state.history = Array.isArray(resp.items) ? resp.items : [];
                renderHistoryBar();
            } else if (resp && resp.error) {
                setStatus(resp.error, true);
            }
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), true);
        }
    }

    function renderHistoryBar() {
        const chips = $('i2-av-history-chips');
        if (!chips) return;
        const items = (state.history || []).slice().sort((a, b) => {
            // pinned 在前；同 pinned 则按 saved_at 倒序
            if (!!a.pinned !== !!b.pinned) return a.pinned ? -1 : 1;
            return String(b.saved_at || '').localeCompare(String(a.saved_at || ''));
        });
        if (!items.length) {
            chips.innerHTML = '<span class="empty">暂无历史，运行验证后会自动保存</span>';
            return;
        }
        chips.innerHTML = items.map(it => {
            const ver = shortAlgoVer(it.algo_version);
            const time = shortTimeLabel(it.saved_at);
            const passed = (it.passed != null) ? it.passed : '?';
            const total = (it.total != null) ? it.total : '?';
            const rate = (it.rate != null) ? it.rate : '?';
            const labelExt = it.label ? ` · ${esc(it.label)}` : '';
            const tip = `算法: ${esc(it.algo_version || '')}\n构建: ${esc(it.algo_build_stamp || '')}\n摘要: ${esc(it.algo_summary || '')}\n保存: ${esc(it.saved_at || '')}\n会话: ${(it.session_ids || []).join(',')}\n通过: ${passed}/${total} (${rate}%)`;
            const cls = ['i2-av-chip'];
            if (it.pinned) cls.push('pinned');
            if (state.activeSnapId && state.activeSnapId === it.id) cls.push('active');
            const rateNum = Number(rate);
            let rateCls = '';
            if (Number.isFinite(rateNum)) {
                if (rateNum >= 95) rateCls = 'rate-good';
                else if (rateNum >= 70) rateCls = 'rate-warn';
                else rateCls = 'rate-bad';
            }
            return `<span class="${cls.join(' ')}" data-snap-id="${esc(it.id)}" title="${tip}">
                <span class="pin" data-act="pin" title="收藏/取消收藏">${it.pinned ? '★' : '☆'}</span>
                <span class="rate primary ${rateCls}">${rate}% <small>(${passed}/${total})</small></span>
                <span class="text">${esc(ver)} · ${esc(time)}</span>
                ${labelExt ? `<span class="text">${labelExt}</span>` : ''}
                <span class="close" data-act="del" title="删除">✕</span>
            </span>`;
        }).join('');
        chips.querySelectorAll('.i2-av-chip').forEach(chip => {
            const snapId = chip.dataset.snapId;
            chip.addEventListener('click', async (ev) => {
                const target = ev.target;
                const act = target && target.dataset && target.dataset.act;
                if (act === 'pin') {
                    ev.stopPropagation();
                    const it = (state.history || []).find(x => x.id === snapId);
                    await toggleHistoryPin(snapId, !(it && it.pinned));
                } else if (act === 'del') {
                    ev.stopPropagation();
                    if (!confirm('确认删除这条历史？')) return;
                    await deleteHistory(snapId);
                } else {
                    await activateHistory(snapId);
                }
            });
        });
    }

    async function toggleHistoryPin(snapId, pinned) {
        try {
            const labelInput = pinned ? prompt('给这条历史一个备注（可留空）', '') : null;
            const resp = await API.i2Algo.historyPin(snapId, pinned, labelInput);
            if (resp && resp.success) {
                await loadHistory();
            } else if (resp && resp.error) {
                setStatus(resp.error, true);
            }
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), true);
        }
    }

    async function deleteHistory(snapId) {
        try {
            const resp = await API.i2Algo.historyDelete(snapId);
            if (resp && resp.success) {
                if (state.activeSnapId === snapId) state.activeSnapId = null;
                await loadHistory();
            } else if (resp && resp.error) {
                setStatus(resp.error, true);
            }
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), true);
        }
    }

    async function activateHistory(snapId) {
        try {
            const resp = await API.i2Algo.historyGet(snapId);
            if (!resp || !resp.success) {
                setStatus((resp && resp.error) || '加载历史失败', true);
                return;
            }
            const payload = resp.payload || {};
            state.result = payload;
            state.algoMeta = {
                algo_version: payload.algo_version || (state.algoMeta || {}).algo_version,
                algo_summary: payload.algo_summary || (state.algoMeta || {}).algo_summary,
                algo_build_stamp: payload.algo_build_stamp,
                algo_abi_version: payload.algo_abi_version,
                algo_filter_mode: payload.algo_filter_mode ?? payload.filter_mode ?? (state.algoMeta || {}).algo_filter_mode,
            };
            state.activeFailure = null;
            state.activeDetail = null;
            state.activeStepIdx = null;
            state.activeSnapId = snapId;
            // 如果保存时记录了会话 ids，恢复勾选，方便用户基于历史 reproduce
            if (Array.isArray(payload.session_ids)) {
                state.selected.clear();
                payload.session_ids.forEach(id => state.selected.add(Number(id)));
                renderSessions();
                renderSelectedCount();
            }
            const summary = Array.isArray(payload.summary) ? payload.summary : [];
            state.activeSummarySessionId = summary.length ? Number(summary[0].session_id) : null;
            renderAlgoBadge(state.algoMeta);
            chooseDefaultSampleFilterForActiveSession();
            renderResult();
            renderDetail(null);
            renderHistoryBar();
            setStatus(`已切换历史：${shortAlgoVer(payload.algo_version)} · ${shortTimeLabel(payload.saved_at)}`);
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), true);
        }
    }

    function bindHistoryControls() {
        $('i2-av-history-refresh')?.addEventListener('click', () => loadHistory());
        $('i2-av-history-save-current')?.addEventListener('click', async () => {
            if (!state.result || !state.result.success) {
                setStatus('当前没有可标注的结果', true);
                return;
            }
            const label = prompt('给这次结果一个备注（如：v8.52 air-safe-ratio 全压住）', '');
            const item = await saveHistorySnapshot(state.result, { label, pinned: true });
            if (item) setStatus(`已收藏：${shortAlgoVer(item.algo_version)} · ${shortTimeLabel(item.saved_at)}`);
        });
        $('i2-av-history-toggle')?.addEventListener('click', () => {
            const bar = $('i2-av-history-bar');
            if (!bar) return;
            bar.classList.toggle('i2-av-history-collapsed');
        });
    }

    window.I2AlgoValidationPage = {
        async init() {
            $('i2-av-run')?.addEventListener('click', runValidation);
            // 训练台带过来的预设 seed: 应用一次后清掉, 让验证台默认用训练同 seed 复跑
            try {
                const presetSeed = localStorage.getItem('i2_av_preset_seed');
                if (presetSeed && $('i2-av-seed')) {
                    $('i2-av-seed').value = String(parseInt(presetSeed, 10) || presetSeed);
                    localStorage.removeItem('i2_av_preset_seed');
                }
            } catch (e) {}
            // tab 切换 (概览 / 波形 / 详情)
            document.querySelectorAll('.i2-av-tab-btn').forEach(btn => {
                btn.addEventListener('click', () => {
                    const tab = btn.dataset.tab;
                    document.querySelectorAll('.i2-av-tab-btn').forEach(b => b.classList.toggle('active', b === btn));
                    document.querySelectorAll('.i2-av-tab-pane').forEach(p => {
                        const isActive = p.dataset.tabPane === tab;
                        p.style.display = isActive ? 'flex' : 'none';
                        p.classList.toggle('active', isActive);
                    });
                    // 切到波形时强制 redraw (canvas 尺寸需要)
                    if (tab === 'wave' && state.activeFailure && state.activeDetail) {
                        setTimeout(() => renderDetail(state.activeFailure, state.activeDetail), 50);
                    }
                });
            });
            $('i2-av-build')?.addEventListener('click', buildLatestAlgo);
            $('i2-av-refresh')?.addEventListener('click', loadSessions);
            $('i2-av-select-recent')?.addEventListener('click', () => {
                state.selected.clear();
                state.sessions.slice(0, 5).forEach(s => state.selected.add(Number(s.id)));
                saveSelected();
                renderSessions();
                renderSelectedCount();
            });
            // 大弹窗 picker
            $('i2-av-pick-open')?.addEventListener('click', openPicker);
            // 样本详情面板已改 tab 模式, 不再需要关闭逻辑
            $('i2-av-picker-close')?.addEventListener('click', () => closePicker(false));
            $('i2-av-picker-cancel')?.addEventListener('click', () => closePicker(false));
            $('i2-av-picker-confirm')?.addEventListener('click', () => closePicker(true));
            // overlay 背景点击关闭
            $('i2-av-picker-overlay')?.addEventListener('click', (ev) => {
                if (ev.target.id === 'i2-av-picker-overlay') closePicker(false);
            });
            // 弹窗内筛选条
            $('i2-av-picker-search')?.addEventListener('input', (ev) => {
                picker.text = ev.target.value || '';
                renderPickerList();
            });
            $('i2-av-picker-cat')?.addEventListener('change', (ev) => {
                picker.cat = ev.target.value || '';
                renderPickerList();
            });
            $('i2-av-picker-trial-mode')?.addEventListener('change', (ev) => {
                picker.trialMode = ev.target.value || '';
                renderPickerList();
            });
            $('i2-av-picker-must')?.addEventListener('change', (ev) => {
                picker.mustPass = ev.target.value || '';
                renderPickerList();
            });
            $('i2-av-picker-select-filtered')?.addEventListener('click', () => {
                pickerFiltered().forEach(s => picker.tempSelected.add(Number(s.id)));
                renderPickerList();
            });
            $('i2-av-picker-clear-all')?.addEventListener('click', () => {
                picker.tempSelected.clear();
                renderPickerList();
            });
            $('i2-av-picker-invert')?.addEventListener('click', () => {
                pickerFiltered().forEach(s => {
                    const id = Number(s.id);
                    if (picker.tempSelected.has(id)) picker.tempSelected.delete(id);
                    else picker.tempSelected.add(id);
                });
                renderPickerList();
            });
            $('i2-av-push-trace')?.addEventListener('click', pushTrace);
            const segmentRoot = document.querySelector('.i2-av-segments');
            segmentRoot?.addEventListener('click', (ev) => {
                const btn = ev.target && ev.target.closest ? ev.target.closest('[data-sample-filter]') : null;
                if (!btn) return;
                state.sampleFilter = btn.dataset.sampleFilter || 'fail';
                renderSamples();
            });
            bindWaveControls();
            bindHorizontalScroll();
            bindHistoryControls();
            await loadAlgoStatus();
            await loadSessions();
            await loadHistory();
        },
        destroy() {}
    };
})();
