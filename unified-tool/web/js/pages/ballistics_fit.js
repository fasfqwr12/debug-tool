(function () {
    'use strict';

    // 本页只读取三方闭环缓存；任何刷新都不会打开 BLE、W515、N32 或外部板串口。
    const state = { result: null, model: 'ALL', rowsCandidate: 'AUTO', requestSeq: 0 };
    const byId = (id) => document.getElementById(id);

    function text(value, fallback) {
        return value === null || value === undefined || value === '' ? (fallback || '--') : String(value);
    }

    function num(value, digits, suffix) {
        const number = Number(value);
        const decimals = Number.isFinite(Number(digits)) ? Number(digits) : 1;
        return Number.isFinite(number) ? number.toFixed(decimals) + (suffix || '') : '--';
    }

    function escapeHtml(value) {
        const map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
        return String(value === null || value === undefined ? '' : value).replace(/[&<>"']/g, (ch) => map[ch]);
    }

    function deepValue(source, keys) {
        let value = source;
        for (const key of keys) value = value && value[key];
        return value;
    }

    function errorClass(value) {
        const number = Number(value);
        if (!Number.isFinite(number)) return 'bbfit-muted';
        if (number <= 50) return 'bbfit-good';
        if (number <= 250) return 'bbfit-warn';
        return 'bbfit-bad';
    }

    function selectedCandidate(result) {
        const candidates = Array.isArray(result && result.candidate_summaries) ? result.candidate_summaries : [];
        const preferredId = result && result.recommended && result.recommended.candidate_id;
        const wanted = state.rowsCandidate === 'AUTO' ? preferredId : state.rowsCandidate;
        return candidates.find((candidate) => candidate.candidate_id === wanted) || candidates[0] || null;
    }

    function setBusy(busy, message) {
        const button = byId('bbfit-refresh');
        if (button) {
            button.disabled = Boolean(busy);
            button.textContent = busy ? '正在读取缓存…' : '刷新拟合评估';
        }
        const note = byId('bbfit-rows-note');
        if (note && message) note.textContent = message;
    }

    function renderBadges(result) {
        const readonly = byId('bbfit-readonly');
        const device = byId('bbfit-device');
        const readonlyOk = result && result.cache_only === true;
        const deviceOk = result && result.device_io_performed === false;
        if (readonly) {
            readonly.textContent = readonlyOk ? '缓存只读' : '缓存状态未知';
            readonly.className = 'bbfit-badge' + (readonlyOk ? '' : ' bad');
        }
        if (device) {
            device.textContent = deviceOk ? '未访问设备' : '设备 I/O 状态未知';
            device.className = 'bbfit-badge' + (deviceOk ? '' : ' bad');
        }
    }

    function populateCandidateSelect(result) {
        const select = byId('bbfit-candidate');
        if (!select) return;
        const previous = state.rowsCandidate;
        const candidates = Array.isArray(result && result.candidate_summaries) ? result.candidate_summaries : [];
        let html = '<option value="AUTO">推荐候选</option>';
        for (const candidate of candidates) {
            html += '<option value="' + escapeHtml(candidate.candidate_id) + '">' + escapeHtml(candidate.label || candidate.candidate_id) + '</option>';
        }
        select.innerHTML = html;
        const known = previous === 'AUTO' || candidates.some((candidate) => candidate.candidate_id === previous);
        state.rowsCandidate = known ? previous : 'AUTO';
        select.value = state.rowsCandidate;
    }

    function renderSummary(result) {
        const candidate = selectedCandidate(result);
        const recommended = (result && result.recommended) || {};
        byId('bbfit-recommended').textContent = text(recommended.label || (candidate && candidate.label));
        byId('bbfit-recommended-detail').textContent = text(recommended.reason, '没有可用建议');
        byId('bbfit-samples').textContent = text(result && result.sample_count);
        const models = Object.entries((result && result.by_model) || {}).map((item) => item[0] + ':' + item[1].sample_count).join('，');
        byId('bbfit-samples-detail').textContent = models || '没有已对齐样本';
        const loocvMean = deepValue(candidate, ['loocv', 'vector_error_mm', 'mean']);
        const loocvMax = deepValue(candidate, ['loocv', 'vector_error_mm', 'max']);
        const meanEl = byId('bbfit-loocv-mean');
        const maxEl = byId('bbfit-loocv-max');
        meanEl.textContent = num(loocvMean, 1, ' mm');
        meanEl.className = 'bbfit-card-value ' + errorClass(loocvMean);
        maxEl.textContent = num(loocvMax, 1, ' mm');
        maxEl.className = 'bbfit-card-value ' + errorClass(loocvMax);
        byId('bbfit-loocv-max-detail').textContent = deepValue(candidate, ['loocv', 'max_case_id']) ? '最差 Case ' + candidate.loocv.max_case_id : '--';
        const improvement = Number(recommended.improvement_vs_local_c_percent);
        const improvementEl = byId('bbfit-improvement');
        improvementEl.textContent = Number.isFinite(improvement) ? improvement.toFixed(1) + '%' : '--';
        improvementEl.className = 'bbfit-card-value ' + (improvement > 0 ? 'bbfit-good' : 'bbfit-muted');
    }

    function renderCandidates(result) {
        const body = byId('bbfit-candidates-body');
        const candidates = Array.isArray(result && result.candidate_summaries) ? result.candidate_summaries : [];
        const selected = selectedCandidate(result);
        byId('bbfit-candidate-note').textContent = candidates.length ? candidates.length + ' 个候选，当前逐例表：' + (selected ? selected.candidate_id : '--') : '--';
        if (!body) return;
        if (!candidates.length) {
            body.innerHTML = '<tr><td colspan="8" class="bbfit-empty">没有候选结果</td></tr>';
            return;
        }
        body.innerHTML = candidates.map((candidate) => {
            const train = deepValue(candidate, ['train', 'vector_error_mm', 'mean']);
            const mean = deepValue(candidate, ['loocv', 'vector_error_mm', 'mean']);
            const p95 = deepValue(candidate, ['loocv', 'vector_error_mm', 'p95']);
            const max = deepValue(candidate, ['loocv', 'vector_error_mm', 'max']);
            const flags = (candidate.flags || []).join(', ') || '—';
            return '<tr data-candidate="' + escapeHtml(candidate.candidate_id) + '" class="' + (selected && candidate.candidate_id === selected.candidate_id ? 'selected' : '') + '" title="切换逐例对比到此候选">' +
                '<td class="left">' + escapeHtml(candidate.label || candidate.candidate_id) + '</td>' +
                '<td>' + escapeHtml(candidate.complexity || '--') + '</td>' +
                '<td class="left">' + escapeHtml(candidate.mcu_cost || '--') + '</td>' +
                '<td class="' + errorClass(train) + '">' + num(train, 1) + '</td>' +
                '<td class="' + errorClass(mean) + '">' + num(mean, 1) + '</td>' +
                '<td class="' + errorClass(p95) + '">' + num(p95, 1) + '</td>' +
                '<td class="' + errorClass(max) + '">' + num(max, 1) + '</td>' +
                '<td class="left bbfit-muted">' + escapeHtml(flags) + '</td></tr>';
        }).join('');
        body.querySelectorAll('[data-candidate]').forEach((row) => row.addEventListener('click', () => {
            state.rowsCandidate = row.dataset.candidate || 'AUTO';
            const select = byId('bbfit-candidate');
            if (select) select.value = state.rowsCandidate;
            refresh();
        }));
    }

    function pair(value) {
        return num(value && value.h, 0) + '/' + num(value && value.v, 0);
    }

    function renderRows(result) {
        const body = byId('bbfit-rows-body');
        const rows = Array.isArray(result && result.rows) ? result.rows : [];
        const candidate = selectedCandidate(result);
        byId('bbfit-rows-title').textContent = candidate ? candidate.label + '（落点；右/上为正；误差 = 拟合落点 − 外板落点）' : '--';
        byId('bbfit-rows-note').textContent = rows.length ? '显示 ' + rows.length + ' 条 / 缓存样本 ' + (result.sample_count || 0) + ' 条' : '没有逐例数据';
        if (!body) return;
        if (!rows.length) {
            body.innerHTML = '<tr><td colspan="11" class="bbfit-empty">没有可显示的逐例数据</td></tr>';
            return;
        }
        body.innerHTML = rows.map((row) => {
            const fit = row.fit_error_mm || {};
            const flags = (row.coverage_flags || []).join(', ') || '—';
            const impact = row.impact_offset_mm || {};
            return '<tr><td>' + escapeHtml(row.case_id) + '</td><td>' + escapeHtml(row.model) + '</td><td>' + num(row.range_m, 0) + '</td><td>' + num(row.angle_deg, 1) + '</td><td>' + num(row.head_wind_ms, 1) + '/' + num(row.cross_wind_ms, 1) + '</td><td>' + pair(impact.external_board) + '</td><td>' + pair(impact.local_c) + '</td><td>' + pair(impact.prediction) + '</td><td class="' + errorClass(fit.vector) + '">' + num(fit.h, 0) + '/' + num(fit.v, 0) + '</td><td class="' + errorClass(fit.vector) + '">' + num(fit.vector, 1) + '</td><td class="left bbfit-muted">' + escapeHtml(flags) + '</td></tr>';
        }).join('');
    }

    function renderContract(result) {
        const contracts = (result && result.contracts) || {};
        const target = text(contracts.target, '外板是兼容目标，不是实弹真值。');
        const boundary = text(contracts.core_boundary, 'physics_core 不因兼容拟合直接改写。');
        byId('bbfit-contract').innerHTML = '<b>坐标：</b>落点 H 右正、V 上正；瞄准修正 = −落点。　<b>边界：</b>' + escapeHtml(target) + '　<b>算法边界：</b>' + escapeHtml(boundary);
    }

    function render(result) {
        renderBadges(result);
        populateCandidateSelect(result);
        renderSummary(result);
        renderCandidates(result);
        renderRows(result);
        renderContract(result);
    }

    async function refresh() {
        const seq = ++state.requestSeq;
        setBusy(true, '正在读取三方闭环缓存…');
        try {
            const options = { model: state.model, max_rows: 300 };
            if (state.rowsCandidate !== 'AUTO') options.rows_candidate = state.rowsCandidate;
            const result = await API.call('scope_ballistic_external_board_fit_run', options);
            if (seq !== state.requestSeq) return;
            if (!result || !result.success) throw new Error((result && result.error) || '拟合缓存接口未返回成功结果');
            state.result = result;
            render(result);
        } catch (error) {
            if (seq !== state.requestSeq) return;
            const message = error && error.message ? error.message : String(error);
            byId('bbfit-rows-note').textContent = '读取失败：' + message;
            byId('bbfit-candidates-body').innerHTML = '<tr><td colspan="8" class="bbfit-empty bbfit-bad">读取失败：' + escapeHtml(message) + '</td></tr>';
            byId('bbfit-rows-body').innerHTML = '<tr><td colspan="11" class="bbfit-empty bbfit-bad">没有显示任何设备结果；请检查上位机 API。</td></tr>';
        } finally {
            if (seq === state.requestSeq) setBusy(false);
        }
    }

    function bind() {
        byId('bbfit-refresh')?.addEventListener('click', refresh);
        byId('bbfit-model')?.addEventListener('change', (event) => { state.model = event.target.value || 'ALL'; state.rowsCandidate = 'AUTO'; refresh(); });
        byId('bbfit-candidate')?.addEventListener('change', (event) => { state.rowsCandidate = event.target.value || 'AUTO'; refresh(); });
    }

    window.BallisticsFitPage = {
        async init() {
            const model = byId('bbfit-model');
            if (model) model.value = state.model;
            bind();
            await refresh();
        },
        destroy() { state.requestSeq += 1; },
        refresh,
    };
})();
