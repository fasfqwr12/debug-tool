(function () {
    const state = {
        pool: null,
        algoMeta: null,
        running: false,
        taskId: null,
    };

    function $(id) { return document.getElementById(id); }
    function fmt(v, fb = '--') {
        if (v === null || v === undefined || v === '') return fb;
        return String(v);
    }
    function esc(v) {
        return fmt(v, '').replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
    }
    function setStatus(text, kind) {
        const el = $('at-status');
        if (!el) return;
        el.textContent = text || '';
        el.className = 'at-status ' + (kind === 'bad' ? 'bad' : (kind === 'good' ? 'good' : ''));
    }

    async function loadAlgo() {
        try {
            const s = await API.i2Algo.status();
            if (s && s.success) {
                state.algoMeta = s;
                const el = $('at-current-algo');
                if (el) {
                    el.textContent = `当前: ${(s.i2_version || '').replace(/^i2_wave_replay\.dll wrapper -> /, '')}`;
                    el.title = `${s.i2_version}\nhash=${s.i2_source_hash}`;
                }
            }
        } catch (e) { /* ignore */ }
    }

    async function loadDefault() {
        try {
            const r = await API.i2Algo.trainSuggestDefault();
            if (!r || !r.success) {
                setStatus(r && r.error || '加载默认失败', 'bad');
                return;
            }
            state.pool = r.pool;
            renderSlots();
            setStatus('已载入默认池（基于 default_full_set 的 16 套）', 'good');
        } catch (e) {
            setStatus(String(e), 'bad');
        }
    }

    function renderSlots() {
        if (!state.pool) {
            ['air', 'cover', 'target', 'slipway', 'mixed'].forEach(k => {
                const list = $(`at-list-${k}`);
                if (list) list.innerHTML = '<div class="empty">未载入数据</div>';
                const cnt = $(`at-count-${k}`);
                if (cnt) cnt.textContent = '0';
            });
            return;
        }
        const slots = state.pool.slots || {};
        ['air', 'cover', 'target', 'slipway', 'mixed'].forEach(k => {
            const items = slots[k] || [];
            const cnt = $(`at-count-${k}`);
            if (cnt) cnt.textContent = String(items.length);
            const list = $(`at-list-${k}`);
            if (!list) return;
            if (!items.length) {
                list.innerHTML = '<div class="empty">空</div>';
            } else {
                list.innerHTML = items.map(it => `<div class="item">
                    <span class="sid">s=${esc(it.session_id)}</span>
                    <span class="dist">${esc(it.distance || it.label || '')}</span>
                </div>`).join('');
            }
        });
        // settings
        const s = state.pool.settings || {};
        if (s.trials_per_session) $('at-trials').value = s.trials_per_session;
        if (s.max_accum_3k) $('at-cap-3k').value = s.max_accum_3k;
        if (s.max_accum_2k) $('at-cap-2k').value = s.max_accum_2k;
        if (s.seed) $('at-seed').value = s.seed;
        if (s.safety_margin != null) $('at-margin').value = s.safety_margin;
    }

    function getCurrentPool() {
        if (!state.pool) return null;
        return Object.assign({}, state.pool, {
            settings: {
                trials_per_session: parseInt($('at-trials').value || '500', 10),
                max_accum_3k: parseInt($('at-cap-3k').value || '14', 10),
                max_accum_2k: parseInt($('at-cap-2k').value || '10', 10),
                seed: parseInt($('at-seed').value || '20260515', 10),
                safety_margin: parseInt($('at-margin').value || '3', 10),
                preserve_old_baseline: true,
            },
        });
    }

    async function validatePool() {
        const pool = getCurrentPool();
        if (!pool) {
            setStatus('先载入数据池', 'bad');
            return;
        }
        const r = await API.i2Algo.trainPoolValidate(pool);
        if (!r || !r.success) {
            setStatus(r && r.error || '校验失败', 'bad');
            return;
        }
        if (r.valid) {
            setStatus(`✓ 校验通过${r.warnings.length ? '（警告: ' + r.warnings.join('; ') + '）' : ''}`, 'good');
        } else {
            setStatus(`✗ ${r.errors.join('; ')}`, 'bad');
        }
    }

    async function startTraining() {
        if (state.running) return;
        const pool = getCurrentPool();
        if (!pool) {
            setStatus('先载入数据池', 'bad');
            return;
        }
        // 校验
        const v = await API.i2Algo.trainPoolValidate(pool);
        if (!v || !v.success || !v.valid) {
            setStatus(`数据池不完整: ${(v && v.errors || []).join(';')}`, 'bad');
            return;
        }
        // 保存 pool
        const ps = await API.i2Algo.trainPoolSave('default_pool', pool);
        if (!ps || !ps.success) {
            setStatus(ps && ps.error || '保存 pool 失败', 'bad');
            return;
        }
        const label = prompt('给这次训练加个标签 (可空)', 'auto');
        if (label === null) return;
        const r = await API.i2Algo.trainStart('default_pool', label);
        if (!r || !r.success) {
            setStatus(r && r.error || '启动失败', 'bad');
            return;
        }
        await pollTask(r.task_id, '🤖 开始训练 (当前池)');
    }

    async function runOneshot() {
        if (state.running) return;
        const ok = window.confirm(
            '一键全自动闭环将:\n'
            + '  1. 自动从 i2_debug.db 抓所有可用 session\n'
            + '  2. 用智能分类 (用户标 > 自动指纹) 分到 5 槽 (air/cover/target/slipway/mixed)\n'
            + '  3. 滑台前盲区 (默认 < 2000mm) 自动剔除\n'
            + '  4. 跑 closure 提取 step 特征 → 8D 权重网格搜\n'
            + '  5. 老基线读 must_pass 用户标 (没标用 64-68 兜底)\n'
            + '  6. 安全门通过则写 .c → build → 归档\n'
            + '  7. 自动跑 i2 验证回归 (千分之四 FP 目标)\n\n'
            + '总耗时通常 1-5 分钟. 失败会回滚, 不影响当前 .c.\n确定继续吗?'
        );
        if (!ok) return;
        setStatus('正在启动一键闭环...', 'good');
        let r;
        try {
            r = await API.i2Algo.trainOneshot(null, '', '', 200);
        } catch (e) {
            setStatus(String(e), 'bad');
            return;
        }
        if (!r || !r.success) {
            setStatus((r && r.error) || '启动失败', 'bad');
            // pool_validate 失败时, 把池子展示出来让用户调
            if (r && r.pool) {
                state.pool = r.pool;
                renderSlots();
            }
            return;
        }
        // 自动展示一键池
        if (r.pool) {
            state.pool = r.pool;
            renderSlots();
        }
        setStatus(`一键闭环 task_id=${r.task_id} pool=${r.pool_id}`, 'good');
        await pollTask(r.task_id, '⚡ 一键全自动闭环');
    }

    async function pollTask(taskId, btnLabelOnDone) {
        state.running = true;
        state.taskId = taskId;
        $('at-progress-wrap').classList.remove('hidden');
        $('at-result').classList.remove('shown');
        $('at-log').innerHTML = '';
        $('at-progress-bar').style.width = '0%';
        $('at-train').disabled = true;
        $('at-oneshot').disabled = true;
        $('at-train').textContent = '⏳ 训练中...';
        $('at-oneshot').textContent = '⏳ 闭环中...';
        const startedAt = Date.now();

        let since = 0;
        while (true) {
            await new Promise(r => setTimeout(r, 800));
            try {
                const st = await API.i2Algo.trainStatus(taskId, since);
                if (!st || !st.success) {
                    setStatus(st && st.error || '查询状态失败', 'bad');
                    break;
                }
                const log = $('at-log');
                for (const ln of st.logs || []) {
                    const span = document.createElement('span');
                    span.className = `line ${ln.level}`;
                    span.textContent = `[${ln.t}] ${ln.msg}\n`;
                    log.appendChild(span);
                }
                log.scrollTop = log.scrollHeight;
                since = st.next_since || since;

                const stepIdx = st.step_idx || 0;
                const stepTotal = st.step_total || 6;
                const pct = Math.min(99, Math.round(100 * stepIdx / stepTotal));
                $('at-progress-bar').style.width = (st.state === 'done' ? 100 : pct) + '%';
                $('at-progress-info').textContent = `${st.state} · step ${stepIdx}/${stepTotal} (${st.step || ''})`;
                $('at-progress-elapsed').textContent = `已用 ${Math.round((Date.now() - startedAt) / 1000)}s`;

                if (st.state === 'done' || st.state === 'error' || st.state === 'rejected') {
                    showResult(st);
                    break;
                }
            } catch (e) {
                setStatus(String(e), 'bad');
                break;
            }
        }
        state.running = false;
        $('at-train').disabled = false;
        $('at-oneshot').disabled = false;
        $('at-train').textContent = '🤖 开始训练 (当前池)';
        $('at-oneshot').textContent = '⚡ 一键全自动闭环';
        await loadAlgo();
    }

    function showResult(st) {
        const r = st.result || {};
        const best = r.best || {};
        const stateText = {
            done: '✅ 训练成功，已写入 .c 并归档',
            rejected: '⚠ 安全门未通过，未接受新模型',
            error: '✗ 训练失败',
        }[st.state] || st.state;

        // 仿真层目标判断
        const tpRate = (best.target_pass_rate || 0) * 100;
        const airFp = best.air_fp;
        // air FP 仿真 trial 总数 (air + cover trials)
        const airTotal = (best.air_total) || (state.pool && (
            (state.pool.slots.air || []).reduce((a, _) => a + 1, 0) +
            (state.pool.slots.cover || []).reduce((a, _) => a + 1, 0)
        ) * (state.pool.settings.trials_per_session || 500)) || 1;
        const airRate = (airFp / airTotal) * 100;
        const airOk = airRate < 0.4;
        const oldOk = r.old_pass === r.old_total;

        const html = `
            <div style="margin-bottom:8px;font-weight:700;color:${st.state === 'done' ? '#68e6a4' : st.state === 'rejected' ? '#ffd166' : '#ff7d7d'};">${stateText}</div>
            ${best.weights ? `
                <div style="display:flex;gap:8px;margin-bottom:10px;flex-wrap:wrap;">
                    <div style="background:${airOk ? 'rgba(104,230,164,.15)' : 'rgba(255,125,125,.15)'};padding:6px 12px;border-radius:4px;border-left:3px solid ${airOk ? '#68e6a4' : '#ff7d7d'};">
                        <div style="font-size:11px;color:rgba(255,255,255,.6);">对空 FP (仿真)</div>
                        <div style="font-size:16px;font-weight:700;color:${airOk ? '#68e6a4' : '#ff7d7d'};">${airFp} (${airRate.toFixed(2)}%) ${airOk ? '✓' : '✗'}</div>
                        <div style="font-size:10px;color:rgba(255,255,255,.45);">目标 &lt; 0.4%</div>
                    </div>
                    <div style="background:rgba(121,184,255,.15);padding:6px 12px;border-radius:4px;border-left:3px solid #79b8ff;">
                        <div style="font-size:11px;color:rgba(255,255,255,.6);">真信号命中</div>
                        <div style="font-size:16px;font-weight:700;color:#79b8ff;">${tpRate.toFixed(1)}% (${best.target_pass}/${best.target_total})</div>
                        <div style="font-size:10px;color:rgba(255,255,255,.45);">越高越好</div>
                    </div>
                    <div style="background:${oldOk ? 'rgba(104,230,164,.15)' : 'rgba(255,125,125,.15)'};padding:6px 12px;border-radius:4px;border-left:3px solid ${oldOk ? '#68e6a4' : '#ff7d7d'};">
                        <div style="font-size:11px;color:rgba(255,255,255,.6);">老基线 64-68</div>
                        <div style="font-size:16px;font-weight:700;color:${oldOk ? '#68e6a4' : '#ff7d7d'};">${r.old_pass}/${r.old_total} ${oldOk ? '✓' : '✗'}</div>
                        <div style="font-size:10px;color:rgba(255,255,255,.45);">必须 100%</div>
                    </div>
                </div>
                <table>
                    <tr><th>weights</th><td class="num">[${(best.weights || []).join(', ')}]</td></tr>
                    <tr><th>滑台</th><td>${r.slip_msg || '未评估'}</td></tr>
                    <tr><th>归档 id</th><td class="num">${r.archive_id || '--'}</td></tr>
                </table>
                <details style="margin-top:8px;">
                    <summary style="cursor:pointer;color:rgba(255,255,255,.6);">T_per_seg 详情</summary>
                    <pre style="font-size:11px;background:rgba(0,0,0,.35);padding:6px;border-radius:3px;">${JSON.stringify(best.T_per_seg, null, 2)}</pre>
                </details>
                <div style="margin-top:8px;padding:8px;background:rgba(255,209,102,.10);border-radius:4px;font-size:11px;color:rgba(255,255,255,.7);">
                    💡 提示: 仿真和实测可能有差距 (mixed mode 抽样). 训练完请到 i2 验证台用 <b>seed=${state.pool && state.pool.settings.seed || 20260515}</b> + <b>mixed</b> 模式 + <b>500 trial</b> 复跑确认.
                </div>
                ${r.must_pass && r.must_pass.length ? `
                    <div style="margin-top:8px;padding:6px 8px;background:rgba(192,132,252,.10);border-radius:4px;font-size:11px;color:rgba(255,255,255,.7);">
                        🔒 必过基线 (must_pass): <b>${r.must_pass.join(', ')}</b>
                        ${r.blind_zone_mm ? ` · 滑台盲区 < <b>${r.blind_zone_mm}mm</b>` : ''}
                    </div>` : ''}
                ${r.validation ? `
                    <div style="margin-top:8px;padding:8px;background:${r.validation.fp_per_thousand <= 4 ? 'rgba(104,230,164,.10)' : 'rgba(255,125,125,.10)'};border-radius:4px;font-size:11px;color:rgba(255,255,255,.85);border-left:3px solid ${r.validation.fp_per_thousand <= 4 ? '#68e6a4' : '#ff7d7d'};">
                        🧪 自动回归验证: ${r.validation.sessions} sessions × ${r.validation.trial_total} trials
                        · FP=<b style="color:${r.validation.fp_per_thousand <= 4 ? '#68e6a4' : '#ff7d7d'};">${r.validation.false_accept} (${r.validation.fp_per_thousand}‰)</b>
                        · miss=${r.validation.false_reject}
                        ${r.validation.fp_per_thousand <= 4 ? '<b style="color:#68e6a4;">PASS</b>' : '<b style="color:#ff7d7d;">超 0.4% 目标</b>'}
                    </div>` : ''}
                <div style="margin-top:10px;">
                    <button id="at-goto-validate" class="at-btn" style="background:rgba(121,184,255,.18);border-color:#79b8ff;color:#bfe0ff;">📊 用这批数据去验证台分析样本</button>
                </div>
            ` : ''}
            ${st.error ? `<div style="color:#ff7d7d;">error: ${esc(st.error)}</div>` : ''}
        `;
        $('at-result-content').innerHTML = html;
        $('at-result').classList.add('shown');
        // 训练完一键带数据跳验证台: 把本次训练池的所有 session 写进验证台的选中存储, 再导航
        const gotoBtn = $('at-goto-validate');
        if (gotoBtn) {
            gotoBtn.addEventListener('click', () => {
                try {
                    const ids = [];
                    const slots = (state.pool && state.pool.slots) || {};
                    Object.keys(slots).forEach(k => (slots[k] || []).forEach(s => {
                        const id = Number(s.session_id || s.id);
                        if (id && ids.indexOf(id) < 0) ids.push(id);
                    }));
                    localStorage.setItem('i2_av_selected_sessions', JSON.stringify(ids));
                    // 传训练用的 seed, 让验证台默认用同 seed 复跑
                    const seed = (state.pool && state.pool.settings && state.pool.settings.seed) || 20260515;
                    localStorage.setItem('i2_av_preset_seed', String(seed));
                    if (typeof switchPage === 'function') switchPage('i2_algo_validation');
                    else if (window.App && App.navigate) App.navigate('i2_algo_validation');
                } catch (e) {
                    setStatus('跳转验证台失败: ' + e, 'bad');
                }
            });
        }
    }

    // ==== Session Picker (从 i2_debug.db 选 session 建池) ====
    const picker = {
        sessions: [],
        selected: new Set(),
        keyword: '',
        recentDays: 0,
    };

    // 把 session 的 started_at / ended_at 解析成毫秒时间戳 (支持 epoch 秒 / ISO 字符串)
    function sessionTimeMs(s) {
        const raw = s.started_at || s.ended_at || s.ts || null;
        if (raw == null || raw === '') return null;
        if (typeof raw === 'number') {
            return raw < 1e12 ? raw * 1000 : raw;
        }
        const t = Date.parse(String(raw).replace(' ', 'T'));
        return Number.isNaN(t) ? null : t;
    }

    function passRecentFilter(s) {
        const days = Number(picker.recentDays || 0);
        if (!days) return true;
        const t = sessionTimeMs(s);
        if (t == null) return true; // 无时间戳的不误杀
        return (Date.now() - t) <= days * 86400000;
    }

    async function openPicker() {
        $('at-picker').style.display = 'flex';
        if (!picker.sessions.length) {
            $('at-picker-list').innerHTML = '<div style="padding:12px;color:rgba(255,255,255,.5);">读取数据库 sessions...</div>';
            try {
                const r = await API.i2Algo.sessions(500);
                if (r && r.success) {
                    picker.sessions = r.items || [];
                } else {
                    setStatus((r && r.error) || '读取 session 失败', 'bad');
                }
            } catch (e) {
                setStatus(String(e), 'bad');
            }
        }
        renderPicker();
    }

    function closePicker() {
        $('at-picker').style.display = 'none';
    }

    function classifyScene(s) {
        const text = `${s.project_name || ''} ${s.note || ''}`.toLowerCase();
        if (/对空|\bair\b|notarget|no_target/.test(text)) return 'air';
        if (/倒扣|cover|盖板|desktop_cover/.test(text)) return 'cover';
        if (/滑台|slipway|s2_scan|s2 scan/.test(text)) return 'slipway';
        return 'target';
    }

    function renderPicker() {
        const kw = (picker.keyword || '').trim().toLowerCase();
        const list = $('at-picker-list');
        const filtered = picker.sessions.filter(s => {
            if (!passRecentFilter(s)) return false;
            if (!kw) return true;
            const txt = `${s.id} ${s.project_name || ''} ${s.note || ''} ${classifyScene(s)}`.toLowerCase();
            return txt.includes(kw);
        });
        const stats = `共 ${picker.sessions.length} 个 session, 过滤后 ${filtered.length} 个`;
        $('at-picker-stats').textContent = stats;
        $('at-picker-selected-count').textContent = picker.selected.size;
        list.innerHTML = filtered.map(s => {
            const cls = classifyScene(s);
            const checked = picker.selected.has(s.id) ? 'checked' : '';
            return `<div class="at-picker-row ${checked}" data-id="${s.id}">
                <input type="checkbox" ${checked ? 'checked' : ''} data-id="${s.id}">
                <span class="id">#${s.id}</span>
                <span class="scene-tag ${cls}">${cls}</span>
                <span class="name" title="${esc(s.project_name || '')}">${esc(s.project_name || '(无项目名)')}</span>
                <span class="count">${s.count || 0} 测量</span>
            </div>`;
        }).join('') || '<div style="padding:12px;color:rgba(255,255,255,.5);">无匹配 session</div>';

        list.querySelectorAll('.at-picker-row').forEach(row => {
            row.addEventListener('click', (ev) => {
                if (ev.target.tagName === 'INPUT') return;  // checkbox 自处理
                const id = Number(row.dataset.id);
                if (picker.selected.has(id)) picker.selected.delete(id);
                else picker.selected.add(id);
                renderPicker();
            });
        });
        list.querySelectorAll('input[type=checkbox]').forEach(cb => {
            cb.addEventListener('change', (ev) => {
                const id = Number(cb.dataset.id);
                if (cb.checked) picker.selected.add(id);
                else picker.selected.delete(id);
                renderPicker();
            });
        });
    }

    async function pickerConfirm() {
        if (!picker.selected.size) {
            setStatus('请至少勾选一个 session', 'bad');
            return;
        }
        const ids = Array.from(picker.selected);
        const trials = Number($('at-picker-trials').value || 200);
        try {
            const r = await API.i2Algo.trainPoolBuild(ids, '', trials);
            if (!r || !r.success) {
                setStatus((r && r.error) || '构建失败', 'bad');
                return;
            }
            state.pool = r.pool;
            // 把训练台底部 trials 输入也同步
            const inp = $('at-trials'); if (inp) inp.value = trials;
            renderSlots();
            closePicker();
            setStatus(`已用 ${ids.length} 个 session 建池 (air ${r.pool.slots.air.length} | cover ${r.pool.slots.cover.length} | target ${r.pool.slots.target.length} | slipway ${r.pool.slots.slipway.length})`, 'good');
        } catch (e) {
            setStatus(String(e), 'bad');
        }
    }

    window.AlgoTrainPage = {
        async init() {
            $('at-oneshot')?.addEventListener('click', runOneshot);
            $('at-load-default')?.addEventListener('click', loadDefault);
            $('at-pick-sessions')?.addEventListener('click', openPicker);
            $('at-validate')?.addEventListener('click', validatePool);
            $('at-train')?.addEventListener('click', startTraining);
            $('at-refresh')?.addEventListener('click', async () => {
                await loadAlgo();
                if (state.pool) renderSlots();
            });
            $('at-picker-close')?.addEventListener('click', closePicker);
            $('at-picker-confirm')?.addEventListener('click', pickerConfirm);
            $('at-picker-search')?.addEventListener('input', (ev) => {
                picker.keyword = ev.target.value || '';
                renderPicker();
            });
            $('at-picker-recent')?.addEventListener('change', (ev) => {
                picker.recentDays = Number(ev.target.value || 0);
                renderPicker();
            });
            $('at-picker-select-all')?.addEventListener('click', () => {
                const kw = (picker.keyword || '').trim().toLowerCase();
                const filtered = picker.sessions.filter(s => {
                    if (!passRecentFilter(s)) return false;
                    if (!kw) return true;
                    const txt = `${s.id} ${s.project_name || ''} ${s.note || ''} ${classifyScene(s)}`.toLowerCase();
                    return txt.includes(kw);
                });
                filtered.forEach(s => picker.selected.add(s.id));
                renderPicker();
            });
            $('at-picker-clear-all')?.addEventListener('click', () => {
                picker.selected.clear();
                renderPicker();
            });
            await loadAlgo();
            // 自动尝试加载默认池
            await loadDefault();
        },
        destroy() {}
    };
})();
