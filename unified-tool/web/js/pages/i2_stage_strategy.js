(function () {
    const state = {
        sessions: [],
        selected: new Set(),
        result: null,
        busy: false,
        bound: false,
    };

    function $(id) { return document.getElementById(id); }
    function num(v) {
        const n = Number(v);
        return Number.isFinite(n) ? n : NaN;
    }
    function fmt(v, digits = 0, fb = '--') {
        const n = Number(v);
        return Number.isFinite(n) ? n.toFixed(digits) : fb;
    }
    function esc(v) {
        return String(v ?? '').replace(/[&<>"']/g, ch => ({
            '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
        }[ch]));
    }
    function setStatus(text, kind = '') {
        const el = $('i2-ss-status');
        if (!el) return;
        el.textContent = text || '';
        el.className = 'i2-ss-status' + (kind ? ` ${kind}` : '');
    }
    function pill(label, status) {
        const cls = status === 'ok' ? 'ok' : (status === 'bad' ? 'bad' : 'warn');
        return `<span class="i2-ss-pill ${cls}">${esc(label)}</span>`;
    }
    function statusLabel(status) {
        if (status === 'ok') return '可用';
        if (status === 'warn') return '边界';
        if (status === 'bad') return '避开';
        if (status === 'thin') return '样本少';
        return '无样本';
    }
    function objVal(obj, key) {
        if (!obj) return undefined;
        return obj[key] ?? obj[String(key)];
    }
    function statusText(status) {
        if (status === 'ok') return 'OK';
        if (status === 'bad') return '异常';
        return '确认';
    }
    function missText(obj) {
        return `S0=${esc(objVal(obj, 0) || 0)} S1=${esc(objVal(obj, 1) || 0)} S2=${esc(objVal(obj, 2) || 0)}`;
    }
    function parseSessionIds() {
        const text = String($('i2-ss-session-ids')?.value || '');
        return Array.from(new Set(text.split(/[,\s，、;；]+/)
            .map(v => Number(v.trim()))
            .filter(v => Number.isFinite(v) && v > 0)
            .map(v => Math.round(v))));
    }
    function params() {
        return {
            sessionIds: parseSessionIds(),
            limitPerSession: Math.max(0, Math.round(num($('i2-ss-limit')?.value) || 0)),
            targetMm: Math.max(1, num($('i2-ss-target')?.value) || 500),
            coverM: Math.max(1, num($('i2-ss-cover')?.value) || 20),
            ampBin: Math.max(50, num($('i2-ss-amp-bin')?.value) || 500),
            minN: Math.max(1, Math.round(num($('i2-ss-min-n')?.value) || 2)),
            errorKey: $('i2-ss-error-key')?.value || 'base_error_mm',
            includeBlind: !!$('i2-ss-include-blind')?.checked,
            baseline: 'dll_uncal',
            physicalPoint: 'pickoff',
        };
    }
    function isSlipwaySession(item) {
        const snapshotCount = Number(item?.snapshot_count || item?.total || 0);
        if (!Number.isFinite(snapshotCount) || snapshotCount <= 0) return false;
        const category = String(item?.category || '').toLowerCase();
        const trialMode = String(item?.trial_mode || item?.trialMode || '').toLowerCase();
        const text = [item?.project_name, item?.projectName, item?.note, item?.remark, item?.name]
            .map(v => String(v || '').toLowerCase()).join(' ');
        return category === 'slipway' || trialMode === 'slipway' || text.includes('slipway') || text.includes('滑台');
    }
    function sessionTitle(s) {
        return s?.project_name || s?.note || `session ${s?.id ?? '?'}`;
    }
    function stageCell(stats, status) {
        if (!stats || !stats.n) return pill('无样本', 'warn');
        return [
            pill(statusLabel(status), status),
            `n=${esc(stats.n)} P95=${fmt(stats.p95, 0)} 过=${fmt(stats.pass_pct, 0)}%`,
            `信号=${fmt(stats.signal_med, 0)} 峰=${fmt(stats.peak_med, 0)}`,
        ].join('<br>');
    }

    async function loadSessions() {
        setStatus('正在读取滑台会话...');
        try {
            const res = await API.i2Accuracy.sessions(800);
            if (!res || !res.success) throw new Error((res && res.error) || '读取会话失败');
            state.sessions = (res.items || []).filter(isSlipwaySession)
                .sort((a, b) => Number(b.id) - Number(a.id));
            renderSessions();
            setStatus(`已加载 ${state.sessions.length} 个滑台会话`, 'good');
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), 'bad');
            renderSessions();
        }
    }

    function renderSessions() {
        const root = $('i2-ss-session-list');
        if (!root) return;
        if (!state.sessions.length) {
            root.innerHTML = '<div class="i2-ss-empty">没有滑台会话</div>';
            return;
        }
        root.innerHTML = state.sessions.slice(0, 300).map(s => {
            const id = Number(s.id);
            const active = state.selected.has(id);
            const count = Number(s.snapshot_count || s.count || 0);
            return `
              <label class="i2-ss-session ${active ? 'active' : ''}" data-session-id="${id}">
                <input type="checkbox" ${active ? 'checked' : ''}>
                <span>
                  <strong>#${id} ${esc(sessionTitle(s))}</strong>
                  <small>${esc(s.started_at || s.ended_at || '')}</small>
                </span>
                <span class="i2-ss-badge">${count}</span>
              </label>
            `;
        }).join('');
        root.querySelectorAll('.i2-ss-session').forEach(el => {
            el.addEventListener('change', () => {
                const id = Number(el.dataset.sessionId);
                if (el.querySelector('input')?.checked) state.selected.add(id);
                else state.selected.delete(id);
                $('i2-ss-session-ids').value = Array.from(state.selected).sort((a, b) => b - a).join(',');
                renderSessions();
            });
        });
    }

    function renderKpis() {
        const root = $('i2-ss-kpis');
        if (!root) return;
        const r = state.result || {};
        const meta = r.meta || {};
        const q = r.data_quality || {};
        const warnCount = (r.warnings || []).length;
        const rules = (r.device_rules || []).length;
        const bad = (r.bad_windows || []).length;
        const pointText = Number.isFinite(Number(q.complete_points))
            ? `${q.complete_points}/${q.point_groups || 0}`
            : '--';
        const waveText = Number.isFinite(Number(q.wave_present))
            ? `${q.wave_present}/${q.rows_loaded || q.rows_total || 0}`
            : fmt((r.compare || {}).used, 0);
        const kpis = [
            ['同点三段', pointText, (q.notes || []).slice(0, 1).join('') || '等待分析'],
            ['波形入库', waveText, `DLL used=${fmt((r.compare || {}).used, 0)}`],
            ['候选规则', fmt(rules, 0), '未下发'],
            ['坏窗口', fmt(bad, 0), 'S0/S1 signal'],
            ['告警', fmt(warnCount, 0), (r.warnings || []).slice(0, 1).join('') || '无'],
            ['DLL', String(r.version || meta.version || '--').replace(/^i2_wave_replay\.dll wrapper -> /, ''), meta.profile_id || '--'],
        ];
        root.innerHTML = kpis.map(([label, value, sub]) => `
          <div class="i2-ss-kpi">
            <label>${esc(label)}</label>
            <strong>${esc(value)}</strong>
            <label>${esc(sub)}</label>
          </div>
        `).join('');
    }

    function renderQualityTable() {
        const table = $('i2-ss-quality-table');
        if (!table) return;
        const q = state.result?.data_quality || {};
        const rows = [
            ['数据闭环', q.status || 'warn', (q.notes || ['未分析']).join('；')],
            ['入库波形', q.wave_missing ? 'bad' : (q.wave_present ? 'ok' : 'warn'), `${q.wave_present ?? 0}/${q.rows_loaded ?? q.rows_total ?? 0}, 缺=${q.wave_missing ?? 0}`],
            ['同点S0/S1/S2', q.incomplete_points ? 'bad' : (q.complete_points ? 'ok' : 'warn'), `${q.complete_points ?? 0}/${q.point_groups ?? 0}, 缺组=${q.incomplete_points ?? 0}`],
            ['采集顺序', q.unordered_points ? 'warn' : (q.ordered_points ? 'ok' : 'warn'), `${q.ordered_points ?? 0}/${q.point_groups ?? 0} 按 S0/S1/S2`],
            ['固件MISS', 'warn', missText(q.firmware_miss_counts)],
            ['DLL回放', q.replay_used ? 'ok' : 'bad', `used=${q.replay_used ?? 0}, replay_skip=${q.skipped_replay ?? 0}, baseline_skip=${q.skipped_no_baseline ?? 0}`],
        ];
        table.innerHTML = `
          <thead><tr><th>检查项</th><th>状态</th><th>结果</th></tr></thead>
          <tbody>
            ${rows.map(row => `
              <tr>
                <td>${esc(row[0])}</td>
                <td>${pill(statusText(row[1]), row[1])}</td>
                <td>${esc(row[2])}</td>
              </tr>
            `).join('')}
          </tbody>
        `;
    }

    function renderReflectanceTable() {
        const table = $('i2-ss-refl-table');
        if (!table) return;
        const rows = state.result?.data_quality?.reflectance_summary || [];
        table.innerHTML = `
          <thead><tr>
            <th>反射率</th><th>点组</th><th>完整</th><th>S0/S1/S2行数</th><th>固件MISS</th><th>距离范围</th>
          </tr></thead>
          <tbody>
            ${rows.map(r => {
                const complete = Number(r.complete_points || 0) === Number(r.points || 0);
                return `
                  <tr>
                    <td>R${esc(r.reflectance)}</td>
                    <td>${esc(r.points || 0)}</td>
                    <td>${pill(`${r.complete_points || 0}/${r.points || 0}`, complete ? 'ok' : 'bad')}</td>
                    <td>${missText(r.stage_counts)}</td>
                    <td>${missText(r.firmware_miss_counts)}</td>
                    <td>${fmt(num(r.distance_min_mm) / 1000, 1)}-${fmt(num(r.distance_max_mm) / 1000, 1)}m</td>
                  </tr>
                `;
            }).join('') || '<tr><td colspan="6">暂无反射率统计</td></tr>'}
          </tbody>
        `;
    }

    function renderStageTable() {
        const table = $('i2-ss-stage-table');
        if (!table) return;
        const rows = state.result?.stage_summary || [];
        table.innerHTML = `
          <thead><tr>
            <th>阶段</th><th>状态</th><th>n</th><th>P95</th><th>Max</th><th>通过率</th>
            <th>信号</th><th>峰值</th><th>噪声</th><th>频率</th><th>APD</th><th>LD</th>
          </tr></thead>
          <tbody>
            ${rows.map(r => `
              <tr>
                <td>S${esc(r.stage)}</td>
                <td>${pill(statusLabel(r.status), r.status)}</td>
                <td>${esc(r.n)}</td>
                <td>${fmt(r.p95, 0)}</td>
                <td>${fmt(r.max_abs, 0)}</td>
                <td>${fmt(r.pass_pct, 0)}%</td>
                <td>${fmt(r.signal_med, 0)}</td>
                <td>${fmt(r.peak_med, 0)}</td>
                <td>${fmt(r.noise_med, 0)}</td>
                <td>${fmt(r.freq_med, 0)}</td>
                <td>${fmt(r.apd_med, 0)}</td>
                <td>${fmt(r.ld_med, 0)}</td>
              </tr>
            `).join('') || '<tr><td colspan="12">暂无数据</td></tr>'}
          </tbody>
        `;
    }

    function renderLoopTable() {
        const table = $('i2-ss-loop-table');
        if (!table) return;
        const r = state.result || {};
        const q = r.data_quality || {};
        const exportState = (r.firmware_export || {}).c_block ? 'ready' : 'missing';
        const rows = [
            ['采集输入', q.status === 'ok' ? 'ok' : (q.status || 'warn'), `会话: ${((r.meta || {}).session_ids || []).join(',') || '--'}`],
            ['本地DLL回放', r.success ? 'ok' : 'bad', String(r.version || '--').replace(/^i2_wave_replay\.dll wrapper -> /, '')],
            ['S0/S1直算', (r.stage_summary || []).some(x => x.stage <= 1 && x.n) ? 'ok' : 'warn', 'DLL按force_stage直算, 不套S2累加拦截'],
            ['S2策略', (r.stage_summary || []).some(x => x.stage === 2 && x.n) ? 'ok' : 'warn', '作为接管/远距候选, 仍需固件策略确认'],
            ['候选推导', (r.device_rules || []).length ? 'ok' : 'warn', `候选规则 ${((r.device_rules || []).length)}, 未写固件`],
            ['设备下发', exportState === 'ready' && q.publishable ? 'warn' : 'bad', q.publishable ? '协议未确认, 先导出包' : '数据闭环未通过前不建议下发'],
        ];
        table.innerHTML = `
          <thead><tr><th>环节</th><th>状态</th><th>说明</th></tr></thead>
          <tbody>
            ${rows.map(row => `
              <tr>
                <td>${esc(row[0])}</td>
                <td>${pill(row[1] === 'ok' ? 'OK' : (row[1] === 'bad' ? '缺失' : '待确认'), row[1])}</td>
                <td>${esc(row[2])}</td>
              </tr>
            `).join('')}
          </tbody>
        `;
    }

    function renderDirectTable() {
        const table = $('i2-ss-direct-table');
        if (!table) return;
        const rows = state.result?.firmware_direct_analysis?.reflectance_stage || [];
        const shown = rows.filter(r => Number(r.stage) <= 1);
        table.innerHTML = `
          <thead><tr>
            <th>反射率</th><th>阶段</th><th>有效/总</th><th>MISS</th><th>系统偏差</th>
            <th>校正后P95</th><th>校正后通过</th><th>有效信号</th><th>MISS信号</th><th>有效距离</th>
          </tr></thead>
          <tbody>
            ${shown.map(r => {
                const corr = r.bias_corrected || {};
                return `
                  <tr>
                    <td>R${esc(r.reflectance)}</td>
                    <td>S${esc(r.stage)}</td>
                    <td>${esc(r.valid_n || 0)}/${esc(r.n || 0)}</td>
                    <td>${esc(r.miss_n || 0)}</td>
                    <td>${fmt(r.bias_median_mm, 0)}mm</td>
                    <td>${fmt(corr.p95, 0)}mm</td>
                    <td>${fmt(corr.pass_pct, 0)}%</td>
                    <td>${fmt(r.signal_min_valid, 0)}+</td>
                    <td>${fmt(r.signal_max_miss, 0)}</td>
                    <td>${fmt(num(r.max_dist_valid_mm) / 1000, 1)}m</td>
                  </tr>
                `;
            }).join('') || '<tr><td colspan="10">暂无直算覆盖统计</td></tr>'}
          </tbody>
        `;
    }

    function renderHandoffTable() {
        const table = $('i2-ss-handoff-table');
        if (!table) return;
        const rows = state.result?.firmware_direct_analysis?.handoff || [];
        table.innerHTML = `
          <thead><tr>
            <th>反射率</th><th>S0有效到</th><th>S0首MISS</th><th>S0有效信号</th><th>S0 MISS信号</th>
            <th>S1有效到</th><th>S1有效信号</th><th>候选建议</th>
          </tr></thead>
          <tbody>
            ${rows.map(r => `
              <tr>
                <td>R${esc(r.reflectance)}</td>
                <td>${fmt(num(r.s0_max_dist_valid_mm) / 1000, 1)}m</td>
                <td>${fmt(num(r.s0_min_dist_miss_mm) / 1000, 1)}m</td>
                <td>${fmt(r.s0_signal_min_valid, 0)}+</td>
                <td>${fmt(r.s0_signal_max_miss, 0)}</td>
                <td>${fmt(num(r.s1_max_dist_valid_mm) / 1000, 1)}m</td>
                <td>${fmt(r.s1_signal_min_valid, 0)}+</td>
                <td>${esc(r.advice || '')}</td>
              </tr>
            `).join('') || '<tr><td colspan="8">暂无接管候选</td></tr>'}
          </tbody>
        `;
    }

    function renderFreqTable() {
        const table = $('i2-ss-freq-table');
        if (!table) return;
        const rows = (state.result?.firmware_direct_analysis?.freq_windows || [])
            .filter(r => Number(r.stage) <= 1)
            .sort((a, b) => Number(a.stage) - Number(b.stage)
                || Number(a.reflectance) - Number(b.reflectance)
                || String(a.freq_bucket).localeCompare(String(b.freq_bucket)));
        table.innerHTML = `
          <thead><tr>
            <th>阶段</th><th>反射率</th><th>频率段</th><th>n</th><th>频率范围</th><th>距离范围</th>
            <th>信号</th><th>原始中位误差</th><th>残差P95</th><th>残差通过</th><th>结论</th>
          </tr></thead>
          <tbody>
            ${rows.map(r => {
                const raw = r.raw || {};
                const corr = r.bias_corrected || {};
                const n = Number(r.n || 0);
                const p95 = Number(corr.p95);
                const status = n < 2 ? 'warn' : (Number.isFinite(p95) && p95 <= 500 ? 'ok' : 'bad');
                const verdict = n < 2 ? '样本少' : (status === 'ok' ? '可补偿' : '需避开/补采');
                return `
                  <tr>
                    <td>S${esc(r.stage)}</td>
                    <td>R${esc(r.reflectance)}</td>
                    <td>${esc(r.freq_bucket)}</td>
                    <td>${esc(r.n)}</td>
                    <td>${fmt(r.freq_min, 0)}-${fmt(r.freq_max, 0)}</td>
                    <td>${fmt(num(r.dist_min_mm) / 1000, 1)}-${fmt(num(r.dist_max_mm) / 1000, 1)}m</td>
                    <td>${fmt(r.signal_med, 0)}</td>
                    <td>${fmt(raw.median, 0)}mm</td>
                    <td>${fmt(corr.p95, 0)}mm</td>
                    <td>${fmt(corr.pass_pct, 0)}%</td>
                    <td>${pill(verdict, status)}</td>
                  </tr>
                `;
            }).join('') || '<tr><td colspan="11">暂无频率窗口统计</td></tr>'}
          </tbody>
        `;
    }

    function renderCoverageTable() {
        const table = $('i2-ss-coverage-table');
        if (!table) return;
        const rows = state.result?.coverage || [];
        table.innerHTML = `
          <thead><tr>
            <th>反射率</th><th>距离段</th><th>S0</th><th>S1</th><th>S2</th><th>建议</th><th>依据</th>
          </tr></thead>
          <tbody>
            ${rows.map(r => {
                const stats = r.stage_stats || {};
                const status = r.stage_status || {};
                const rec = r.recommended_label || '补采';
                const cls = r.recommended_stage == null ? 'warn' : (r.recommended_stage <= 1 ? 'ok' : 'warn');
                return `
                  <tr>
                    <td>R${esc(r.reflectance)}</td>
                    <td>${esc(r.band)}</td>
                    <td>${stageCell(stats[0], status[0])}</td>
                    <td>${stageCell(stats[1], status[1])}</td>
                    <td>${stageCell(stats[2], status[2])}</td>
                    <td>${pill(rec, cls)}</td>
                    <td>${esc(r.reason)}</td>
                  </tr>
                `;
            }).join('') || '<tr><td colspan="7">暂无覆盖桶</td></tr>'}
          </tbody>
        `;
    }

    function renderBadTable() {
        const table = $('i2-ss-bad-table');
        if (!table) return;
        const rows = state.result?.bad_windows || [];
        table.innerHTML = `
          <thead><tr>
            <th>阶段</th><th>反射率</th><th>信号窗口</th><th>n</th><th>P95</th><th>通过率</th>
            <th>距离范围</th><th>峰值</th><th>噪声</th><th>建议</th>
          </tr></thead>
          <tbody>
            ${rows.map(r => {
                const s = r.stats || {};
                return `
                  <tr>
                    <td>S${esc(r.stage)}</td>
                    <td>R${esc(r.reflectance)}</td>
                    <td>${fmt(r.signal_lo, 0)}-${fmt(r.signal_hi, 0)}</td>
                    <td>${esc(s.n)}</td>
                    <td>${fmt(s.p95, 0)}</td>
                    <td>${fmt(s.pass_pct, 0)}%</td>
                    <td>${fmt(num(s.dist_min_mm) / 1000, 1)}-${fmt(num(s.dist_max_mm) / 1000, 1)}m</td>
                    <td>${fmt(s.peak_med, 0)}</td>
                    <td>${fmt(s.noise_med, 0)}</td>
                    <td>${pill(r.advice || '接管', r.status === 'thin' ? 'warn' : 'bad')}</td>
                  </tr>
                `;
            }).join('') || '<tr><td colspan="10">当前参数下未发现 S0/S1 坏信号窗口</td></tr>'}
          </tbody>
        `;
    }

    function stageMiniCell(item) {
        if (!item || !item.n) return pill('无', 'warn');
        const err = Number(item.abs_error_mm);
        const ok = Number.isFinite(err) && err <= (num($('i2-ss-target')?.value) || 500);
        return [
            pill(ok ? '准' : '偏', ok ? 'ok' : 'bad'),
            `id=${esc(item.id || '--')} err=${fmt(item.error_mm, 0)}`,
            `sig=${fmt(item.signal, 0)} peak=${fmt(item.peak_val, 0)}`,
            `f=${fmt(item.freq_raw, 0)} gate=${item.final_gate ? 'Y' : 'N'}`,
            `${esc(item.reject_reason || '')}`,
        ].join('<br>');
    }

    function renderPointTable() {
        const table = $('i2-ss-point-table');
        if (!table) return;
        const rows = state.result?.point_matrix || [];
        table.innerHTML = `
          <thead><tr>
            <th>反射率</th><th>距离</th><th>S0直算</th><th>S1直算</th><th>S2回放</th><th>候选</th><th>依据</th>
          </tr></thead>
          <tbody>
            ${rows.slice(0, 260).map(r => {
                const stages = r.stages || {};
                return `
                  <tr>
                    <td>R${esc(r.reflectance)}</td>
                    <td>${fmt(num(r.true_mm) / 1000, 1)}m</td>
                    <td>${stageMiniCell(stages['0'] || stages[0])}</td>
                    <td>${stageMiniCell(stages['1'] || stages[1])}</td>
                    <td>${stageMiniCell(stages['2'] || stages[2])}</td>
                    <td>${pill(r.recommended_label || '无', r.recommended_stage == null ? 'warn' : 'ok')}</td>
                    <td>${esc(r.reason || '')}</td>
                  </tr>
                `;
            }).join('') || '<tr><td colspan="7">暂无同点明细</td></tr>'}
          </tbody>
        `;
    }

    function renderExport() {
        const c = $('i2-ss-c-block');
        const j = $('i2-ss-json');
        const exp = state.result?.firmware_export || {};
        if (c) c.value = exp.c_block || '';
        if (j) {
            j.value = exp.json ? JSON.stringify(exp.json, null, 2) : '';
        }
    }

    function canvasCtx(id) {
        const canvas = $(id);
        if (!canvas) return null;
        const rect = canvas.getBoundingClientRect();
        const w = Math.max(280, Math.round(rect.width || canvas.clientWidth || 320));
        const h = Math.max(220, Math.round(rect.height || canvas.clientHeight || 240));
        const dpr = Math.max(1, window.devicePixelRatio || 1);
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
        const ctx = canvas.getContext('2d');
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, w, h);
        ctx.fillStyle = 'rgba(5, 12, 20, .72)';
        ctx.fillRect(0, 0, w, h);
        return { canvas, ctx, w, h };
    }

    function drawEmptyChart(id, text) {
        const c = canvasCtx(id);
        if (!c) return;
        const { ctx, w, h } = c;
        ctx.fillStyle = 'rgba(255,255,255,.56)';
        ctx.font = '12px "Microsoft YaHei", sans-serif';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText(text || '暂无图表数据', w / 2, h / 2);
    }

    function stageColor(stage, alpha = 1) {
        const colors = {
            0: [104, 230, 164],
            1: [255, 209, 102],
            2: [115, 182, 255],
            bad: [255, 125, 125],
            miss: [110, 122, 138],
        };
        const c = colors[stage] || colors.miss;
        return `rgba(${c[0]},${c[1]},${c[2]},${alpha})`;
    }

    function statusColor(status, alpha = 1) {
        if (status === 'ok') return `rgba(104,230,164,${alpha})`;
        if (status === 'bad') return `rgba(255,125,125,${alpha})`;
        if (status === 'warn') return `rgba(255,209,102,${alpha})`;
        return `rgba(110,122,138,${alpha})`;
    }

    function drawLegend(ctx, items, x, y) {
        ctx.font = '11px "Microsoft YaHei", sans-serif';
        ctx.textAlign = 'left';
        ctx.textBaseline = 'middle';
        let ox = x;
        items.forEach(item => {
            ctx.fillStyle = item.color;
            ctx.fillRect(ox, y - 5, 10, 10);
            ctx.fillStyle = 'rgba(255,255,255,.72)';
            ctx.fillText(item.label, ox + 14, y);
            ox += 14 + ctx.measureText(item.label).width + 14;
        });
    }

    function finiteValues(values) {
        return (values || []).map(Number).filter(Number.isFinite);
    }

    function renderCoverageChart() {
        const c = canvasCtx('i2-ss-chart-coverage');
        if (!c) return;
        const { ctx, w, h } = c;
        const rows = state.result?.firmware_direct_analysis?.reflectance_stage || [];
        if (!rows.length) {
            drawEmptyChart('i2-ss-chart-coverage', '先分析会话，再看覆盖热图');
            return;
        }
        const targetCoverMm = Math.max(1, num($('i2-ss-cover')?.value) || 20) * 1000;
        const refls = Array.from(new Set(rows.map(r => String(r.reflectance))))
            .sort((a, b) => Number(a) - Number(b));
        const stages = [0, 1, 2];
        const left = 42;
        const top = 42;
        const right = 10;
        const bottom = 34;
        const gridW = w - left - right;
        const gridH = h - top - bottom;
        const cellW = gridW / stages.length;
        const cellH = gridH / Math.max(1, refls.length);

        ctx.fillStyle = 'rgba(255,255,255,.86)';
        ctx.font = '12px "Microsoft YaHei", sans-serif';
        ctx.textAlign = 'left';
        ctx.fillText(`有效覆盖到 ${fmt(targetCoverMm / 1000, 0)}m 看绿, 半截/样本少看黄`, 10, 18);
        drawLegend(ctx, [
            { label: 'S0', color: stageColor(0, .95) },
            { label: 'S1', color: stageColor(1, .95) },
            { label: 'S2', color: stageColor(2, .95) },
        ], 10, 31);

        stages.forEach((st, i) => {
            ctx.fillStyle = 'rgba(255,255,255,.68)';
            ctx.font = '12px "Microsoft YaHei", sans-serif';
            ctx.textAlign = 'center';
            ctx.fillText(`S${st}`, left + i * cellW + cellW / 2, top - 8);
        });

        refls.forEach((refl, ri) => {
            const y = top + ri * cellH;
            ctx.fillStyle = 'rgba(255,255,255,.72)';
            ctx.font = '12px "Microsoft YaHei", sans-serif';
            ctx.textAlign = 'right';
            ctx.textBaseline = 'middle';
            ctx.fillText(`R${refl}`, left - 8, y + cellH / 2);
            stages.forEach((st, si) => {
                const r = rows.find(x => String(x.reflectance) === String(refl) && Number(x.stage) === st) || {};
                const n = Number(r.n || 0);
                const valid = Number(r.valid_n || 0);
                const miss = Number(r.miss_n || 0);
                const maxValid = Number(r.max_dist_valid_mm);
                const passPct = n > 0 ? valid / n : 0;
                let status = 'bad';
                if (!n) status = 'miss';
                else if (Number.isFinite(maxValid) && maxValid >= targetCoverMm && passPct >= .8) status = 'ok';
                else if (valid > 0) status = 'warn';
                const x = left + si * cellW;
                ctx.fillStyle = statusColor(status, status === 'miss' ? .20 : .34 + Math.min(.45, passPct * .45));
                ctx.fillRect(x + 2, y + 2, cellW - 4, cellH - 4);
                ctx.strokeStyle = 'rgba(255,255,255,.10)';
                ctx.strokeRect(x + 2, y + 2, cellW - 4, cellH - 4);

                ctx.fillStyle = 'rgba(255,255,255,.88)';
                ctx.font = 'bold 12px "Microsoft YaHei", sans-serif';
                ctx.textAlign = 'center';
                ctx.textBaseline = 'middle';
                const distText = Number.isFinite(maxValid) ? `${fmt(maxValid / 1000, 1)}m` : '--';
                ctx.fillText(`${valid}/${n}`, x + cellW / 2, y + cellH / 2 - 8);
                ctx.font = '11px "Microsoft YaHei", sans-serif';
                ctx.fillStyle = miss ? 'rgba(255,210,210,.82)' : 'rgba(255,255,255,.64)';
                ctx.fillText(`${distText}${miss ? ` miss${miss}` : ''}`, x + cellW / 2, y + cellH / 2 + 10);
            });
        });
    }

    function renderFrequencyChart() {
        const c = canvasCtx('i2-ss-chart-frequency');
        if (!c) return;
        const { ctx, w, h } = c;
        const direct = state.result?.firmware_direct_analysis || {};
        const pointRows = direct.point_rows || [];
        const target = Math.max(1, num($('i2-ss-target')?.value) || 500);
        const biasMap = {};
        (direct.reflectance_stage || []).forEach(r => {
            biasMap[`${r.reflectance}_${r.stage}`] = Number(r.bias_median_mm || 0);
        });
        const pts = [];
        pointRows.forEach(row => {
            const refl = String(row.reflectance);
            const stages = row.stages || {};
            [0, 1].forEach(st => {
                const s = stages[String(st)] || stages[st];
                const freq = Number(s?.freq_raw);
                const err = Number(s?.error_mm);
                if (!Number.isFinite(freq) || !Number.isFinite(err)) return;
                pts.push({
                    stage: st,
                    refl,
                    freq,
                    distM: Number(row.true_mm) / 1000,
                    residual: err - (biasMap[`${refl}_${st}`] || 0),
                });
            });
        });
        if (!pts.length) {
            drawEmptyChart('i2-ss-chart-frequency', '20m内没有可画的 S0/S1 频率点');
            return;
        }

        const left = 48;
        const right = 14;
        const top = 34;
        const bottom = 34;
        const plotW = w - left - right;
        const plotH = h - top - bottom;
        const freqs = finiteValues(pts.map(p => p.freq));
        const residuals = finiteValues(pts.map(p => p.residual));
        const minX = Math.min(...freqs);
        const maxX = Math.max(...freqs);
        const maxAbsY = Math.max(target, ...residuals.map(v => Math.abs(v))) * 1.18;
        const xScale = v => left + (maxX === minX ? .5 : (v - minX) / (maxX - minX)) * plotW;
        const yScale = v => top + (maxAbsY - v) / (maxAbsY * 2) * plotH;

        ctx.strokeStyle = 'rgba(255,255,255,.14)';
        ctx.lineWidth = 1;
        ctx.strokeRect(left, top, plotW, plotH);
        [-target, 0, target].forEach(v => {
            const y = yScale(v);
            ctx.strokeStyle = v === 0 ? 'rgba(255,255,255,.28)' : 'rgba(255,125,125,.45)';
            ctx.beginPath();
            ctx.moveTo(left, y);
            ctx.lineTo(left + plotW, y);
            ctx.stroke();
            ctx.fillStyle = v === 0 ? 'rgba(255,255,255,.60)' : 'rgba(255,180,180,.76)';
            ctx.font = '10px Consolas, monospace';
            ctx.textAlign = 'right';
            ctx.textBaseline = 'middle';
            ctx.fillText(`${v > 0 ? '+' : ''}${Math.round(v)}`, left - 4, y);
        });

        const ticks = 4;
        ctx.fillStyle = 'rgba(255,255,255,.64)';
        ctx.font = '10px Consolas, monospace';
        ctx.textAlign = 'center';
        for (let i = 0; i <= ticks; i++) {
            const v = minX + (maxX - minX) * i / ticks;
            const x = xScale(v);
            ctx.strokeStyle = 'rgba(255,255,255,.08)';
            ctx.beginPath();
            ctx.moveTo(x, top);
            ctx.lineTo(x, top + plotH);
            ctx.stroke();
            ctx.fillText(String(Math.round(v)), x, h - 12);
        }

        ctx.fillStyle = 'rgba(255,255,255,.86)';
        ctx.font = '12px "Microsoft YaHei", sans-serif';
        ctx.textAlign = 'left';
        ctx.fillText('x=频率 raw, y=按反射率+阶段扣掉系统偏差后的残差', 10, 18);
        drawLegend(ctx, [
            { label: 'S0', color: stageColor(0, .95) },
            { label: 'S1', color: stageColor(1, .95) },
        ], 10, 31);

        pts.forEach(p => {
            const x = xScale(p.freq);
            const y = yScale(p.residual);
            const out = Math.abs(p.residual) > target;
            ctx.fillStyle = out ? stageColor('bad', .85) : stageColor(p.stage, .88);
            ctx.beginPath();
            ctx.arc(x, y, out ? 4.2 : 3.2, 0, Math.PI * 2);
            ctx.fill();
            ctx.strokeStyle = stageColor(p.stage, .95);
            ctx.stroke();
        });
    }

    function renderHandoffChart() {
        const c = canvasCtx('i2-ss-chart-handoff');
        if (!c) return;
        const { ctx, w, h } = c;
        const rows = state.result?.firmware_direct_analysis?.point_rows || [];
        if (!rows.length) {
            drawEmptyChart('i2-ss-chart-handoff', '先分析会话，再看同点跳段');
            return;
        }
        const target = Math.max(1, num($('i2-ss-target')?.value) || 500);
        const coverM = Math.max(1, num($('i2-ss-cover')?.value) || 20);
        const refls = Array.from(new Set(rows.map(r => String(r.reflectance))))
            .sort((a, b) => Number(a) - Number(b));
        const left = 42;
        const right = 12;
        const top = 40;
        const bottom = 34;
        const plotW = w - left - right;
        const plotH = h - top - bottom;
        const laneH = plotH / Math.max(1, refls.length);
        const xScale = m => left + Math.max(0, Math.min(coverM, m)) / coverM * plotW;

        ctx.fillStyle = 'rgba(255,255,255,.86)';
        ctx.font = '12px "Microsoft YaHei", sans-serif';
        ctx.textAlign = 'left';
        ctx.fillText('同一距离三段直算: 点色=推荐阶段, 小格=各阶段是否达标', 10, 18);
        drawLegend(ctx, [
            { label: 'S0', color: stageColor(0, .95) },
            { label: 'S1', color: stageColor(1, .95) },
            { label: 'S2', color: stageColor(2, .95) },
            { label: 'MISS/超差', color: stageColor('bad', .90) },
        ], 10, 31);

        for (let i = 0; i <= coverM; i += 5) {
            const x = xScale(i);
            ctx.strokeStyle = 'rgba(255,255,255,.09)';
            ctx.beginPath();
            ctx.moveTo(x, top);
            ctx.lineTo(x, top + plotH);
            ctx.stroke();
            ctx.fillStyle = 'rgba(255,255,255,.62)';
            ctx.font = '10px Consolas, monospace';
            ctx.textAlign = 'center';
            ctx.fillText(`${i}m`, x, h - 12);
        }

        refls.forEach((refl, ri) => {
            const y0 = top + ri * laneH;
            const cy = y0 + laneH / 2;
            ctx.strokeStyle = 'rgba(255,255,255,.10)';
            ctx.beginPath();
            ctx.moveTo(left, y0);
            ctx.lineTo(left + plotW, y0);
            ctx.stroke();
            ctx.fillStyle = 'rgba(255,255,255,.72)';
            ctx.font = '12px "Microsoft YaHei", sans-serif';
            ctx.textAlign = 'right';
            ctx.textBaseline = 'middle';
            ctx.fillText(`R${refl}`, left - 8, cy);
        });

        rows.forEach(row => {
            const refl = String(row.reflectance);
            const ri = refls.indexOf(refl);
            if (ri < 0) return;
            const distM = Number(row.true_mm) / 1000;
            if (!Number.isFinite(distM) || distM > coverM + .001) return;
            const x = xScale(distM);
            const y = top + ri * laneH + laneH / 2;
            const stages = row.stages || {};
            [0, 1, 2].forEach((st, idx) => {
                const s = stages[String(st)] || stages[st] || {};
                const err = Number(s.error_mm);
                const ok = Number.isFinite(err) && Math.abs(err) <= target;
                ctx.fillStyle = ok ? stageColor(st, .90) : stageColor('bad', .70);
                ctx.fillRect(x - 7 + idx * 5, y + 8, 4, 7);
            });
            const rec = Number(row.recommended_stage);
            ctx.fillStyle = Number.isFinite(rec) ? stageColor(rec, .94) : stageColor('miss', .75);
            ctx.beginPath();
            ctx.arc(x, y, 4.6, 0, Math.PI * 2);
            ctx.fill();
            ctx.strokeStyle = 'rgba(255,255,255,.70)';
            ctx.stroke();
        });
    }

    function renderCharts() {
        renderCoverageChart();
        renderFrequencyChart();
        renderHandoffChart();
    }

    function renderAll() {
        renderKpis();
        renderQualityTable();
        renderReflectanceTable();
        renderStageTable();
        renderLoopTable();
        renderCharts();
        renderDirectTable();
        renderHandoffTable();
        renderFreqTable();
        renderCoverageTable();
        renderBadTable();
        renderPointTable();
        renderExport();
    }

    async function runAnalyze() {
        const p = params();
        if (!p.sessionIds.length) {
            setStatus('请先选择强制 S0/S1/S2 采集会话', 'bad');
            return;
        }
        if (state.busy) return;
        state.busy = true;
        const btn = $('i2-ss-run');
        if (btn) btn.disabled = true;
        setStatus('正在回放 DLL 并分析 S0/S1/S2 闭环...');
        try {
            const res = await API.i2StageStrategy.analyze(p);
            if (!res || !res.success) throw new Error((res && res.error) || '策略生成失败');
            state.result = res;
            renderAll();
            const warn = (res.warnings || []).length;
            const q = res.data_quality || {};
            setStatus(`完成: 点组=${q.complete_points || 0}/${q.point_groups || 0}, wave=${q.wave_present || 0}/${q.rows_loaded || 0}, rules=${(res.device_rules || []).length}, warnings=${warn}`, q.status === 'ok' ? 'good' : 'bad');
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), 'bad');
        } finally {
            state.busy = false;
            if (btn) btn.disabled = false;
        }
    }

    async function exportStrategy() {
        if (!state.result) {
            setStatus('请先生成策略再导出', 'bad');
            return;
        }
        const btn = $('i2-ss-export');
        if (btn) btn.disabled = true;
        setStatus('正在导出策略包...');
        try {
            const res = await API.i2StageStrategy.export({ strategy: state.result });
            if (!res || !res.success) throw new Error((res && res.error) || '导出失败');
            setStatus(`已导出: ${res.json_path || res.dir}`, 'good');
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), 'bad');
        } finally {
            if (btn) btn.disabled = false;
        }
    }

    async function sendRaw() {
        const hex = String($('i2-ss-raw-hex')?.value || '').trim();
        if (!hex) {
            setStatus('请先填写 raw hex', 'bad');
            return;
        }
        setStatus('正在原始下发...');
        try {
            const res = await API.i2StageStrategy.sendRaw(hex);
            if (!res || !res.success) throw new Error((res && res.error) || '下发失败');
            setStatus('raw hex 已发送，结果请看串口回包', 'good');
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), 'bad');
        }
    }

    async function copyJson() {
        const text = $('i2-ss-json')?.value || '';
        if (!text) {
            setStatus('没有 JSON 策略包', 'bad');
            return;
        }
        try {
            await navigator.clipboard.writeText(text);
            setStatus('JSON 已复制', 'good');
        } catch (e) {
            setStatus('浏览器不允许复制，可直接在文本框选取', 'bad');
        }
    }

    function bindEvents() {
        if (state.bound) return;
        state.bound = true;
        $('i2-ss-run')?.addEventListener('click', runAnalyze);
        $('i2-ss-export')?.addEventListener('click', exportStrategy);
        $('i2-ss-send-raw')?.addEventListener('click', sendRaw);
        $('i2-ss-copy-json')?.addEventListener('click', copyJson);
        $('i2-ss-latest')?.addEventListener('click', () => {
            const ids = state.sessions.slice(0, 6).map(s => Number(s.id)).filter(Boolean);
            state.selected = new Set(ids);
            $('i2-ss-session-ids').value = ids.join(',');
            renderSessions();
            setStatus(`已选最近 ${ids.length} 个滑台会话，点分析闭环开始回放`, 'good');
        });
        ['i2-ss-session-ids'].forEach(id => {
            $(id)?.addEventListener('change', () => {
                state.selected = new Set(parseSessionIds());
                renderSessions();
            });
        });
    }

    window.I2StageStrategyPage = {
        async init() {
            bindEvents();
            renderAll();
            await loadSessions();
        },
        destroy() {},
    };
})();
