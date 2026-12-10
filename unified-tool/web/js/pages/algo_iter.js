(function () {
    const state = {
        testsets: [],
        selectedTestsetId: null,
        regressions: [],
        selectedRegId: null,
        regDetail: null,
        selectedClass: null,
        algoMeta: null,
        running: false,
    };
    const CLASSES = [
        { id: 'TP_ok', label: '✅ TP_ok (target 通过)', kind: 'tp' },
        { id: 'TN_ok', label: '✅ TN_ok (air/cover 通过)', kind: 'tp' },
        { id: 'FP_topset_indistinguishable', label: '🔥 FP_top close (可救)', kind: 'fp-action' },
        { id: 'FP_signal_present', label: '⚠ FP_signal_present (难救)', kind: 'acceptable' },
        { id: 'FN_signal_present_but_missed', label: '🎯 FN_signal_missed (可救)', kind: 'fn-action' },
        { id: 'FN_no_signal', label: '🟡 FN_no_signal (累加不够)', kind: 'acceptable' },
        { id: 'UNKNOWN', label: 'UNKNOWN', kind: 'acceptable' },
    ];

    function $(id) { return document.getElementById(id); }
    function fmt(v, fb = '--') {
        if (v === null || v === undefined || v === '') return fb;
        return String(v);
    }
    function esc(v) {
        return fmt(v, '').replace(/[&<>"']/g, ch => ({
            '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
        }[ch]));
    }
    function setStatus(text, kind) {
        const el = $('ai-status');
        if (!el) return;
        el.textContent = text || '';
        el.className = 'ai-status ' + (kind === 'bad' ? 'bad' : (kind === 'good' ? 'good' : ''));
    }
    function rateClass(n) {
        if (n >= 95) return 'good';
        if (n >= 70) return 'warn';
        return 'bad';
    }
    function shortVer(v) {
        return String(v || '').replace(/^i2_wave_replay\.dll wrapper -> /, '') || '-';
    }
    function shortHash(h) { return String(h || '').slice(0, 12); }

    async function loadAlgo() {
        try {
            const s = await API.i2Algo.status();
            if (s && s.success) {
                state.algoMeta = s;
                const el = $('ai-current-algo');
                if (el) {
                    el.textContent = `当前算法: ${shortVer(s.i2_version)}  hash=${shortHash(s.i2_source_hash)}`;
                    el.title = `${s.i2_version}\n${s.i2_summary}\nbuild: ${s.i2_build_stamp}\nhash: ${s.i2_source_hash}`;
                }
            }
        } catch (e) { /* ignore */ }
    }

    async function loadTestsets() {
        try {
            const r = await API.i2Algo.iterTestsetList();
            if (!r || !r.success) {
                setStatus(r && r.error || '加载测试集失败', 'bad');
                return;
            }
            state.testsets = r.items || [];
            if (!state.selectedTestsetId && state.testsets.length) {
                state.selectedTestsetId = state.testsets[0].id;
            }
            renderTestsets();
        } catch (e) { setStatus(String(e), 'bad'); }
    }

    function renderTestsets() {
        const list = $('ai-ts-list');
        if (!list) return;
        if (!state.testsets.length) {
            list.innerHTML = '<div class="ai-empty">无测试集</div>';
            return;
        }
        list.innerHTML = state.testsets.map(ts => `
            <div class="ai-ts ${state.selectedTestsetId === ts.id ? 'selected' : ''}" data-ts-id="${esc(ts.id)}">
                <div class="name">${esc(ts.name)} ${ts.preset ? '<span class="preset-tag">默认</span>' : ''}</div>
                <div class="desc">${esc(ts.description || '')}</div>
                <div class="meta">sessions=[${(ts.sessions || []).join(',')}] trials=${ts.trials} cap=${ts.max_accum} seed=${ts.seed}${ts.freq_split ? ' freq_split' : ''}</div>
            </div>
        `).join('');
        list.querySelectorAll('[data-ts-id]').forEach(el => {
            el.addEventListener('click', () => {
                state.selectedTestsetId = el.dataset.tsId;
                renderTestsets();
            });
        });
    }

    async function loadRegressions() {
        try {
            const r = await API.i2Algo.iterRegressionList();
            if (!r || !r.success) {
                setStatus(r && r.error || '加载回归列表失败', 'bad');
                return;
            }
            state.regressions = r.items || [];
            renderRegressions();
        } catch (e) { setStatus(String(e), 'bad'); }
    }

    function renderRegressions() {
        const list = $('ai-reg-list');
        if (!list) return;
        if (!state.regressions.length) {
            list.innerHTML = '<div class="ai-empty">还没有回归历史，点上方"▶ 跑当前选中的测试集"开始</div>';
            return;
        }
        list.innerHTML = state.regressions.map(r => {
            const sum = r.summary || {};
            const rate = sum.success_rate ?? 0;
            return `<div class="ai-reg ${state.selectedRegId === r.id ? 'selected' : ''}" data-reg-id="${esc(r.id)}">
                <div class="ver" title="${esc(r.algo_version || '')}\nhash=${esc(r.algo_source_hash || '')}">${esc(shortVer(r.algo_version))}</div>
                <div class="info">
                    <div>${esc(r.testset_name || '')} · ${esc(r.started_at || '')}</div>
                    <div style="color:rgba(255,255,255,.5);">总=${sum.total || 0} TP=${sum.TP_ok || 0} TN=${sum.TN_ok || 0} FP=${(sum.FP_signal_present || 0) + (sum.FP_topset_indistinguishable || 0)} FN=${(sum.FN_signal_present_but_missed || 0) + (sum.FN_no_signal || 0)}</div>
                </div>
                <div class="rate ${rateClass(rate)}">${rate}%</div>
            </div>`;
        }).join('');
        list.querySelectorAll('[data-reg-id]').forEach(el => {
            el.addEventListener('click', () => loadRegression(el.dataset.regId));
        });
    }

    async function loadRegression(runId) {
        if (!runId) return;
        setStatus('加载分诊报告...');
        try {
            const r = await API.i2Algo.iterRegressionGet(runId);
            if (!r || !r.success) {
                setStatus(r && r.error || '加载失败', 'bad');
                return;
            }
            state.selectedRegId = runId;
            state.regDetail = r;
            state.selectedClass = null;
            renderRegressions();
            renderRegDetail();
            setStatus('', 'good');
            const btn = $('ai-payload');
            if (btn) btn.disabled = false;
        } catch (e) { setStatus(String(e), 'bad'); }
    }

    function renderRegDetail() {
        const r = state.regDetail;
        if (!r) return;
        const meta = r.meta || {};
        const triage = r.triage || {};
        const sum = triage.summary || {};
        const cur = $('ai-cur-reg');
        if (cur) cur.textContent = `[${meta.id}]  ${shortVer((meta.algo || {}).version)}  ${meta.testset_name || ''}`;
        const line = $('ai-summary-line');
        if (line) {
            line.innerHTML = `
                <span><b>总样本</b> ${sum.total || 0}</span>
                <span style="color:#68e6a4;"><b>通过率</b> ${sum.success_rate || 0}%</span>
                <span style="color:#68e6a4;">TP ${sum.TP_ok || 0}</span>
                <span style="color:#68e6a4;">TN ${sum.TN_ok || 0}</span>
                <span style="color:#ff7d7d;"><b>FP_top close (可救)</b> ${sum.FP_topset_indistinguishable || 0}</span>
                <span style="color:#ffd166;"><b>FN_signal (可救)</b> ${sum.FN_signal_present_but_missed || 0}</span>
                <span style="color:rgba(255,255,255,.55);">FP_signal ${sum.FP_signal_present || 0} · FN_nosig ${sum.FN_no_signal || 0}</span>
            `;
        }
        const classes = $('ai-classes');
        if (classes) {
            classes.innerHTML = CLASSES.map(c => {
                const n = sum[c.id] || 0;
                return `<div class="ai-class ${c.kind} ${state.selectedClass === c.id ? 'selected' : ''}" data-cls="${c.id}">
                    <span class="label-text">${c.label}</span>
                    <span class="count">${n}</span>
                </div>`;
            }).join('');
            classes.querySelectorAll('[data-cls]').forEach(el => {
                el.addEventListener('click', () => {
                    state.selectedClass = el.dataset.cls;
                    renderRegDetail();
                    renderSamples();
                });
            });
        }
        const sess = triage.session_summary || [];
        const sessEl = $('ai-session-summary');
        if (sessEl) {
            if (!sess.length) {
                sessEl.innerHTML = '';
            } else {
                sessEl.innerHTML = `<table class="ai-samples-table">
                    <thead><tr><th>session</th><th>label</th><th>exp</th><th class="num">trials</th><th class="num">success%</th><th class="num">FP_top</th><th class="num">FN_sig</th></tr></thead>
                    <tbody>${sess.map(s => `<tr>
                        <td class="num">${esc(s.session)}</td>
                        <td>${esc(s.label || '')}</td>
                        <td>${esc(s.expected || '')}</td>
                        <td class="num">${esc(s.trials)}</td>
                        <td class="num" style="color:${s.success_rate >= 95 ? '#68e6a4' : (s.success_rate >= 70 ? '#ffd166' : '#ff7d7d')}">${esc(s.success_rate)}</td>
                        <td class="num" style="color:#ff7d7d;">${esc(s.FP_topset_indistinguishable || 0)}</td>
                        <td class="num" style="color:#ffd166;">${esc(s.FN_signal_present_but_missed || 0)}</td>
                    </tr>`).join('')}</tbody>
                </table>`;
            }
        }
        renderSamples();
    }

    function renderSamples() {
        const wrap = $('ai-samples');
        const title = $('ai-samples-title');
        if (!wrap) return;
        const cls = state.selectedClass;
        if (!cls) {
            wrap.innerHTML = '<div class="ai-empty">点左侧分类查看样本</div>';
            if (title) title.textContent = '';
            return;
        }
        const items = ((state.regDetail || {}).triage || {}).samples || {};
        const list = items[cls] || [];
        if (title) title.textContent = `${cls}, 共 ${list.length} 条`;
        if (!list.length) {
            wrap.innerHTML = `<div class="ai-empty">${cls} 类无样本</div>`;
            return;
        }
        wrap.innerHTML = `<table class="ai-samples-table">
            <thead><tr>
                <th>session</th><th>trial</th><th>exp</th><th>decision</th><th>reason</th>
                <th class="num">stop</th><th class="num">sel_peak</th><th class="num">sel_z</th>
                <th class="num">pk1_peak</th><th class="num">pk1_score</th><th class="num">pk1_z</th><th class="num">pk1_margin</th>
                <th class="num">pk2_peak</th><th class="num">pk2_score</th><th class="num">pk2_z</th>
                <th class="num">score_gap</th><th class="num">m_ratio</th><th class="num">z_ratio</th>
            </tr></thead>
            <tbody>${list.slice(0, 200).map(r => `<tr>
                <td class="num">${esc(r.session_id || r.session)}</td>
                <td class="num">${esc(r.trial)}</td>
                <td>${esc(r.expected)}</td>
                <td style="color:${r.decision === 'accept' ? '#68e6a4' : '#ff7d7d'}">${esc(r.decision)}</td>
                <td>${esc(r.reason)}</td>
                <td class="num">${esc(r.stop_step)}</td>
                <td class="num">${esc(r.selected_peak)}</td>
                <td class="num">${esc(r.selected_z)}</td>
                <td class="num">${esc(r.pk1_peak)}</td>
                <td class="num">${esc(r.pk1_score)}</td>
                <td class="num">${esc(r.pk1_z)}</td>
                <td class="num">${esc(r.pk1_margin)}</td>
                <td class="num">${esc(r.pk2_peak)}</td>
                <td class="num">${esc(r.pk2_score)}</td>
                <td class="num">${esc(r.pk2_z)}</td>
                <td class="num">${esc(r.score_gap)}</td>
                <td class="num">${esc(r.margin_ratio)}</td>
                <td class="num">${esc(r.z_ratio)}</td>
            </tr>`).join('')}</tbody>
        </table>${list.length > 200 ? `<div style="padding:8px;color:rgba(255,255,255,.45);">... 还有 ${list.length - 200} 个未显示</div>` : ''}`;
    }

    async function runRegression() {
        if (state.running) return;
        if (!state.selectedTestsetId) {
            setStatus('请先选测试集', 'bad');
            return;
        }
        const ts = state.testsets.find(t => t.id === state.selectedTestsetId);
        if (!ts) return;
        const note = prompt(`跑 [${ts.name}]，给这次回归加个备注（可空）：\n` +
            `sessions=[${(ts.sessions || []).join(',')}] trials=${ts.trials} cap=${ts.max_accum} seed=${ts.seed}\n\n` +
            `算法: ${shortVer((state.algoMeta || {}).i2_version)}`, '');
        if (note === null) return;
        state.running = true;
        const btn = $('ai-run');
        if (btn) { btn.disabled = true; btn.textContent = '⏳ 启动中...'; }
        setStatus('启动后台任务...', '');
        const startedClock = Date.now();
        const progress = $('ai-progress');
        const progressInfo = $('ai-progress-info');
        const progressLog = $('ai-progress-log');
        const progressBar = $('ai-progress-bar');
        const progressElapsed = $('ai-progress-elapsed');
        if (progress) progress.style.display = 'block';
        if (progressLog) progressLog.textContent = '';
        if (progressBar) progressBar.style.width = '0%';
        let runId = null;
        let since = 0;
        let pollTimer = null;
        try {
            const start = await API.i2Algo.iterRegressionStart(state.selectedTestsetId, note);
            if (!start || !start.success) {
                setStatus(start && start.error || '启动失败', 'bad');
                cleanupProgress();
                return;
            }
            runId = start.run_id;
            if (btn) btn.textContent = '⏳ 正在跑...';
            setStatus(`回归启动: ${runId}`, '');
            await new Promise((resolve) => {
                const poll = async () => {
                    try {
                        const st = await API.i2Algo.iterRegressionStatus(runId, since);
                        if (!st || !st.success) {
                            setStatus(st && st.error || '查询状态失败', 'bad');
                            return resolve();
                        }
                        // 增量日志
                        if (Array.isArray(st.logs) && st.logs.length && progressLog) {
                            for (const ln of st.logs) {
                                const color = ln.level === 'error' ? '#ff7d7d' : (ln.level === 'warn' ? '#ffd166' : 'rgba(255,255,255,.78)');
                                const span = document.createElement('span');
                                span.style.color = color;
                                span.textContent = `[${ln.t}] ${ln.msg}\n`;
                                progressLog.appendChild(span);
                            }
                            progressLog.scrollTop = progressLog.scrollHeight;
                        }
                        since = st.next_since || since;
                        // 进度条
                        const tDone = Number(st.trial_done || 0);
                        const tTotal = Number(st.trial_total || 0);
                        const subDone = Number(st.sub_runs_done || 0);
                        const subTotal = Number(st.sub_runs_total || 1);
                        let pct = 0;
                        if (tTotal > 0) pct = Math.min(99, Math.round(100 * tDone / tTotal));
                        else if (subTotal > 0) pct = Math.round(100 * subDone / subTotal);
                        if (st.state === 'triaging') pct = Math.max(pct, 95);
                        if (st.state === 'done') pct = 100;
                        if (progressBar) progressBar.style.width = pct + '%';
                        if (progressInfo) {
                            const stateText = {
                                'queued': '排队中',
                                'running': '跑闭环中',
                                'triaging': '分诊中',
                                'done': '完成 ✓',
                                'error': '失败 ✗',
                            }[st.state] || st.state;
                            progressInfo.textContent = `${stateText} · 子任务 ${subDone}/${subTotal}` +
                                (tTotal > 0 ? ` · trial 推进 ${tDone}/${tTotal}` : '') +
                                (st.last_session ? ` · 当前 session=${st.last_session}` : '');
                        }
                        if (progressElapsed) {
                            const sec = Math.round((Date.now() - startedClock) / 1000);
                            progressElapsed.textContent = `已用 ${sec}s`;
                        }
                        if (st.state === 'done' || st.state === 'error') {
                            return resolve();
                        }
                    } catch (e) {
                        setStatus(String(e), 'bad');
                        return resolve();
                    }
                    pollTimer = setTimeout(poll, 800);
                };
                poll();
            });
            // 完成后拉一次详情
            const detail = await API.i2Algo.iterRegressionGet(runId);
            if (detail && detail.success) {
                state.regDetail = detail;
                state.selectedRegId = runId;
                state.selectedClass = null;
                renderRegDetail();
                const btnPL = $('ai-payload');
                if (btnPL) btnPL.disabled = false;
            }
            await loadRegressions();
            const finalState = (state.regDetail && state.regDetail.meta) ? 'done' : 'error';
            if (finalState === 'done') {
                setStatus('回归完成', 'good');
            } else {
                setStatus('回归失败，看日志', 'bad');
            }
        } catch (e) {
            setStatus(String(e), 'bad');
        } finally {
            if (pollTimer) clearTimeout(pollTimer);
            state.running = false;
            if (btn) { btn.disabled = false; btn.textContent = '▶ 跑当前选中的测试集'; }
            // 进度面板留着供翻看
        }

        function cleanupProgress() {
            state.running = false;
            if (btn) { btn.disabled = false; btn.textContent = '▶ 跑当前选中的测试集'; }
        }
    }

    async function showAiPayload() {
        if (!state.selectedRegId) return;
        try {
            const r = await API.i2Algo.iterAiPayload(state.selectedRegId, 8);
            if (!r || !r.success) {
                setStatus(r && r.error || '生成失败', 'bad');
                return;
            }
            const md = r.markdown || '';
            const content = $('ai-modal-content');
            if (content) content.textContent = md;
            const info = $('ai-modal-info');
            if (info) info.textContent = `${r.run_id}  ·  ${md.length} 字符`;
            $('ai-modal').classList.add('open');
        } catch (e) {
            setStatus(String(e), 'bad');
        }
    }

    async function copyAiPayload() {
        const content = $('ai-modal-content');
        if (!content) return;
        try {
            await navigator.clipboard.writeText(content.textContent || '');
            setStatus('已复制到剪贴板，可以粘贴给 AI 让它分析', 'good');
        } catch (e) {
            // fallback
            const ta = document.createElement('textarea');
            ta.value = content.textContent || '';
            document.body.appendChild(ta);
            ta.select();
            document.execCommand('copy');
            document.body.removeChild(ta);
            setStatus('已复制 (fallback)', 'good');
        }
    }

    function closeModal() {
        $('ai-modal')?.classList.remove('open');
    }

    function _kd(ev) {
        if (ev.key === 'Escape') {
            const m = $('ai-modal');
            if (m && m.classList.contains('open')) closeModal();
        }
    }

    window.AlgoIterPage = {
        async init() {
            $('ai-refresh')?.addEventListener('click', async () => {
                await loadAlgo();
                await loadTestsets();
                await loadRegressions();
            });
            $('ai-run')?.addEventListener('click', runRegression);
            $('ai-payload')?.addEventListener('click', showAiPayload);
            $('ai-modal-close')?.addEventListener('click', closeModal);
            $('ai-modal-copy')?.addEventListener('click', copyAiPayload);
            $('ai-modal')?.addEventListener('click', (ev) => {
                if (ev.target && ev.target.id === 'ai-modal') closeModal();
            });
            document.addEventListener('keydown', _kd);
            await loadAlgo();
            await loadTestsets();
            await loadRegressions();
        },
        destroy() {
            document.removeEventListener('keydown', _kd);
        }
    };
})();
