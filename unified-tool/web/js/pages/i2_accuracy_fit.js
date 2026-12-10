(function () {
    const CACHE_KEY = 'i2_accuracy_fit_last_result_v3_phys_front';

    const state = {
        sessions: [],
        selected: new Set(),
        validationSelected: new Set(),
        extraDistanceBySession: {},
        result: null,
        modelResult: null,
        activeRecord: null,
        activeDetail: null,
        waveViewport: null,
        waveHoverX: null,
        activeTab: 'workflow',
        running: false,
        lastFitParams: null,
        lastSyncParams: null,
        lastAutoParams: null,
        autoWorkflow: null,
        recordPage: 1,
        recordPageSize: 100,
        reportPage: 1,
        reportPageSize: 80,
        recordSortSource: null,
        recordSortCache: null,
        compPreviewRows: [],
        errorChartFilterKey: null,
        errorChartLegendHits: [],
        cacheMeta: null,
    };
    let autoProgressTimer = null;

    function $(id) { return document.getElementById(id); }

    function fmt(v, fallback = '--') {
        if (v === null || v === undefined || v === '') return fallback;
        return String(v);
    }

    function fmtNum(v, digits = 1, fallback = '--') {
        const n = Number(v);
        if (!Number.isFinite(n)) return fallback;
        return n.toFixed(digits);
    }

    function physKText(base) {
        const k = Number((base || {}).k_mm_per_point || (((base || {}).confirmation || {}).k_mm_per_point));
        return Number.isFinite(k) ? fmtNum(k, 6) : '2143.447740';
    }

    function escapeHtml(text) {
        return String(text ?? '').replace(/[&<>"']/g, ch => ({
            '&': '&amp;',
            '<': '&lt;',
            '>': '&gt;',
            '"': '&quot;',
            "'": '&#39;',
        }[ch]));
    }

    function parseNum(id, fallback = null) {
        const el = $(id);
        if (!el) return fallback;
        const text = String(el.value || '').trim();
        if (!text) return fallback;
        const n = Number(text);
        return Number.isFinite(n) ? n : fallback;
    }

    function setStatus(text, bad = false) {
        const el = $('i2-af-status');
        if (!el) return;
        el.textContent = text || '';
        el.className = 'i2-af-status' + (bad ? ' bad' : '');
    }

    function autoCandidateCount(params) {
        const listLen = (value, fallback = 1) => Array.isArray(value) && value.length ? uniq(value).length : fallback;
        const modes = listLen(params && params.groupModes);
        const presets = listLen(params && params.modelPresets);
        const baselines = listLen(params && params.baselines);
        const ridges = listLen(params && params.ridgeValues);
        const featureSets = listLen(params && params.featureSets);
        const s2Policies = listLen(params && params.s2Policies);
        return Math.max(1, modes * presets * baselines * ridges * featureSets * s2Policies);
    }

    function setAutoProgress(active, text = '', pct = 0) {
        const wrap = $('i2-af-auto-progress');
        const label = $('i2-af-auto-progress-text');
        const bar = $('i2-af-auto-progress-bar');
        if (!wrap || !label || !bar) return;
        if (!active) {
            wrap.hidden = true;
            label.textContent = '';
            bar.style.width = '0%';
            return;
        }
        wrap.hidden = false;
        label.textContent = text || '计算中...';
        bar.style.width = `${Math.max(0, Math.min(100, Number(pct) || 0))}%`;
    }

    function startAutoProgress(useBest, params) {
        if (autoProgressTimer) {
            clearInterval(autoProgressTimer);
            autoProgressTimer = null;
        }
        const total = autoCandidateCount(params);
        const started = Date.now();
        setAutoProgress(true, useBest ? `候选 0/${total}` : '当前模型计算中', 4);
        autoProgressTimer = setInterval(() => {
            const elapsed = Math.max(0, (Date.now() - started) / 1000);
            if (!useBest) {
                const pct = Math.min(90, 8 + elapsed * 10);
                setAutoProgress(true, '当前模型计算中', pct);
                return;
            }
            const guessedDone = Math.min(total - 1, Math.floor(elapsed / 0.9));
            const pct = Math.min(92, 6 + (guessedDone / Math.max(1, total)) * 86);
            setAutoProgress(true, `候选 ${guessedDone}/${total}`, pct);
        }, 350);
    }

    function finishAutoProgress(ok, text = '') {
        if (autoProgressTimer) {
            clearInterval(autoProgressTimer);
            autoProgressTimer = null;
        }
        if (!ok) {
            setAutoProgress(false);
            return;
        }
        setAutoProgress(true, text || '完成', 100);
        setTimeout(() => setAutoProgress(false), 900);
    }

    function hasUsableModel(res) {
        const groups = ((res || {}).target_compensation || {}).groups || [];
        return Boolean(res && res.success && Array.isArray(groups) && groups.length);
    }

    function sourceModelResult() {
        if (hasUsableModel(state.modelResult)) return state.modelResult;
        if (hasUsableModel(state.result)) return state.result;
        return null;
    }

    function syncContractOf(obj) {
        const root = obj || state.result || {};
        return root.sync_contract || ((root.firmware_export || {}).sync_contract) || ((root.target_compensation || {}).sync_contract) || null;
    }

    function syncClass(contract) {
        const stateName = String((contract || {}).state || '').toLowerCase();
        if (stateName === 'synced_to_core') return 'i2-af-ok';
        if (stateName === 'standalone_export') return 'i2-af-warn';
        if (stateName === 'analysis_only') return 'i2-af-bad';
        return 'i2-af-status';
    }

    function syncLabel(contract) {
        if (!contract) return '同步状态未知';
        return contract.label || contract.state || '--';
    }

    function pulseCurveSanityOf(obj) {
        const root = obj || state.result || {};
        return root.pulse_curve_sanity
            || ((root.fit_safety_guard || {}).pulse_curve_sanity)
            || (((root.auto_workflow || {}).best_summary || {}).pulse_curve_sanity)
            || (((root.firmware_export || {}).fit_safety_guard || {}).pulse_curve_sanity)
            || null;
    }

    function fitSafetyGuardOf(obj) {
        const root = obj || state.result || {};
        const contract = syncContractOf(root) || {};
        const guard = root.fit_safety_guard || {};
        const curve = pulseCurveSanityOf(root) || {};
        const reasons = Array.isArray(guard.reasons) ? guard.reasons : [];
        return {
            ...guard,
            sync_allowed: guard.sync_allowed ?? !(root.sync_blocked || contract.sync_blocked || Number(curve.penalty || 0)),
            reasons,
            pulse_curve_sanity: curve,
        };
    }

    function syncBlockReasonOf(obj) {
        const root = obj || state.result || {};
        const guard = fitSafetyGuardOf(root);
        const contract = syncContractOf(root) || {};
        const reasons = Array.isArray(guard.reasons) ? guard.reasons.filter(Boolean) : [];
        if (reasons.length) return reasons.join('；');
        return root.sync_reason || contract.reason || '';
    }

    function cloneForCache(obj, compact = false) {
        if (!obj) return null;
        const copy = JSON.parse(JSON.stringify(obj));
        const limit = compact ? 2000 : 20000; // 极大放宽点数截断限制，保证误差散点全量呈现不裁切
        if (Array.isArray(copy.records) && copy.records.length > limit) {
            copy.records = copy.records.slice(0, limit);
            copy.records_returned = copy.records.length;
            copy.cache_compacted = true;
        }
        if (Array.isArray(copy.plot_records) && copy.plot_records.length > limit) {
            copy.plot_records = copy.plot_records.slice(0, limit);
            copy.cache_compacted = true;
        }
        return copy;
    }

    function cachePayload(label, compact = false) {
        const model = sourceModelResult();
        return {
            version: 3,
            savedAt: new Date().toISOString(),
            label: label || '当前结果',
            selectedIds: selectedIds(),
            validationIds: Array.from(state.validationSelected).map(Number).filter(v => Number.isFinite(v) && v > 0),
            extraDistanceBySession: JSON.parse(JSON.stringify(state.extraDistanceBySession || {})),
            activeTab: state.activeTab,
            result: cloneForCache(state.result, compact),
            modelResult: cloneForCache(model, compact),
            lastFitParams: state.lastFitParams ? JSON.parse(JSON.stringify(state.lastFitParams)) : null,
            lastSyncParams: state.lastSyncParams ? JSON.parse(JSON.stringify(state.lastSyncParams)) : null,
            lastAutoParams: state.lastAutoParams ? JSON.parse(JSON.stringify(state.lastAutoParams)) : null,
            autoWorkflow: state.autoWorkflow ? JSON.parse(JSON.stringify(state.autoWorkflow)) : null,
        };
    }

    function saveCache(label) {
        try {
            const payload = cachePayload(label, false);
            localStorage.setItem(CACHE_KEY, JSON.stringify(payload));
            state.cacheMeta = { savedAt: payload.savedAt, label: payload.label, compacted: false };
            return true;
        } catch (err) {
            try {
                const payload = cachePayload(label, true);
                localStorage.setItem(CACHE_KEY, JSON.stringify(payload));
                state.cacheMeta = { savedAt: payload.savedAt, label: payload.label, compacted: true };
                return true;
            } catch (err2) {
                state.cacheMeta = null;
                console.warn('保存i2拟合缓存失败:', err2);
                return false;
            }
        }
    }

    function migrateFitParams(params) {
        if (!params || typeof params !== 'object') return params;
        const out = { ...params };
        if (!out.baseline || out.baseline === 'dll_uncal') out.baseline = 'stage_point_linear';
        if (!out.physicalPoint && !out.physical_point && !out.physicalPointMode && !out.physical_point_mode) {
            out.physicalPoint = 'front';
        }
        if (out.physicalPoint === 'pickoff') out.physicalPoint = 'front';
        if (out.physical_point === 'pickoff') out.physical_point = 'front';
        if (out.physicalPointMode === 'pickoff') out.physicalPointMode = 'front';
        if (out.physical_point_mode === 'pickoff') out.physical_point_mode = 'front';
        return out;
    }

    function isLegacyDllUncalCache(payload) {
        const result = (payload && payload.result) || {};
        const params = (payload && (payload.lastFitParams || payload.lastSyncParams || payload.lastAutoParams)) || {};
        return String(result.baseline || params.baseline || '').trim() === 'dll_uncal';
    }

    function setInputValue(id, value) {
        const el = $(id);
        if (!el || value === undefined || value === null || value === '') return;
        el.value = String(value);
    }

    function setCheckedFeatures(values) {
        const picked = new Set((values || []).map(v => String(v).trim().toLowerCase()).filter(Boolean));
        document.querySelectorAll('#i2-af-feature-picks input[data-feature]').forEach(el => {
            el.checked = picked.size ? picked.has(String(el.dataset.feature || '').trim().toLowerCase()) : ['freq', 'pulse'].includes(String(el.dataset.feature || '').trim().toLowerCase());
        });
    }

    function annotatedSessionIds(scope = 'train') {
        const source = scope === 'validation' ? state.validationSelected : state.selected;
        return Array.from(source).map(Number).filter(id => {
            const ann = state.extraDistanceBySession[String(id)] || {};
            return ann.enabled && String(ann.trueDistance || '').trim();
        });
    }

    function normalSessionIds(scope = 'train') {
        const source = scope === 'validation' ? state.validationSelected : state.selected;
        return Array.from(source).map(Number).filter(id => {
            const ann = state.extraDistanceBySession[String(id)] || {};
            return Number.isFinite(id) && id > 0 && !ann.enabled;
        });
    }

    function parseExtraDistanceSessions(scope = 'train') {
        return annotatedSessionIds(scope).map(id => {
            const ann = state.extraDistanceBySession[String(id)] || {};
            return {
                session_id: id,
                true_distance: Number(ann.trueDistance),
                true_unit: ann.unit || 'mm',
                source_table: ann.sourceTable || 'debug_measures',
                stage: ann.stage === '' || ann.stage === undefined ? null : ann.stage,
                include_failed: Boolean(ann.includeFailed),
            };
        }).filter(item => Number.isFinite(item.true_distance) && item.true_distance > 0);
    }

    function applyExtraDistanceSessions(value) {
        if (!Array.isArray(value)) return;
        value.forEach(item => {
            let parts = null;
            if (typeof item === 'string') {
                parts = item.replace(/；/g, ',').replace(/;/g, ',').split(',').map(v => v.trim()).filter(Boolean);
                item = {
                    session_id: parts[0],
                    true_distance: parts[1],
                    source_table: parts[2],
                    stage: parts[3],
                };
            }
            if (!item || typeof item !== 'object') return;
            const id = Number(item.sessionId ?? item.session_id ?? item.id);
            if (!Number.isFinite(id) || id <= 0) return;
            let rawDist = item.trueDistance ?? item.true_distance ?? item.trueMm ?? item.true_mm ?? item.distance ?? '';
            let unit = item.trueUnit ?? item.true_unit ?? item.unit ?? 'mm';
            const m = String(rawDist || '').trim().match(/^([0-9.]+)\s*(m|mm)?$/i);
            if (m) {
                rawDist = m[1];
                if (m[2]) unit = m[2].toLowerCase();
            }
            let stage = item.stage ?? item.stageId ?? item.stage_id ?? '';
            if (String(stage).toLowerCase().startsWith('s')) stage = String(stage).slice(1);
            state.extraDistanceBySession[String(id)] = {
                enabled: true,
                trueDistance: String(rawDist || ''),
                unit: unit || 'mm',
                sourceTable: item.sourceTable ?? item.source_table ?? item.table ?? item.source ?? 'debug_measures',
                stage: stage === null || stage === undefined ? '' : String(stage),
                includeFailed: Boolean(item.includeFailed ?? item.include_failed),
            };
        });
    }

    function extraDistanceHint() {
        const count = parseExtraDistanceSessions('train').length;
        return count ? `；单点标注 ${count} 个` : '';
    }

    function selectedFeatures() {
        return Array.from(document.querySelectorAll('#i2-af-feature-picks input[data-feature]:checked'))
            .map(el => String(el.dataset.feature || '').trim())
            .filter(Boolean);
    }

    function pulsePenaltyValue(fallback = 500) {
        return Math.max(1, Math.min(5000, parseNum('i2-af-pulse-penalty', fallback) || fallback));
    }

    function updateStrategyHint() {
        const hintEl = $('i2-af-strategy-hint');
        if (!hintEl) return;
        const preset = $('i2-af-model-preset')?.value || 'poly3_stage';
        const selected = selectedFeatures();
        const pulsePenalty = pulsePenaltyValue();
        
        const fpSet = new Set(selected);
        const runtimeExportable = selected.length > 0 && selected.every(name => name === 'freq' || name === 'pulse');
        const stageExportablePreset = ['linear_stage', 'poly2_stage', 'poly3_stage', 'inverse_stage', 'exp_stage', 'nn_mlp_stage', 'context_pulse_stage', 's0_freq_offset'].includes(preset);

        if (preset === 'xy_surface_center_stage' || preset === 'xy_surface_center') {
            hintEl.innerHTML = `XY曲面5000中心：x=(freq-5000)/1000，y=(pulse-500)/100，含 x²/x³/y²/xy；脉宽压制=${fmtNum(pulsePenalty, 0)}`;
            hintEl.style.color = '#68e6a4';
        } else if (preset === 'xy_surface_direct_stage' || preset === 'xy_surface_direct') {
            hintEl.innerHTML = `XY曲面直接：x=freq/1000，y=pulse/100，含 x²/x³/y²/xy；不做5000/500中心化；脉宽压制=${fmtNum(pulsePenalty, 0)}`;
            hintEl.style.color = '#68e6a4';
        } else if (preset === 'freq_dom_5000_stage' || preset === 'freq_dom_5000') {
            hintEl.innerHTML = `频率主导5000：先拟合频率大趋势，再用脉宽微调剩余误差；脉宽压制=${fmtNum(pulsePenalty, 0)}`;
            hintEl.style.color = '#68e6a4';
        } else if (preset === 'context_pulse_stage') {
            hintEl.innerHTML = `上下文+脉宽残差：按 stage+2k频率+5m基准距离分桶，pulse 只拟合同桶剩余误差；脉宽压制=${fmtNum(pulsePenalty, 0)}；可同步C`;
            hintEl.style.color = '#68e6a4';
        } else if (preset === 's0_freq_offset') {
            hintEl.innerHTML = 'S0频率固定偏移：只训练 S0 的频率桶 residual，小 int16 表同步C；S1/S2 correction=0；不使用脉宽';
            hintEl.style.color = '#68e6a4';
        } else if (stageExportablePreset) {
            if (selected.length === 0) {
                hintEl.innerHTML = '请至少勾选一个特征；当前拟合器会严格按勾选参数拟合';
                hintEl.style.color = '#ff7d7d';
            } else {
                const modelName = preset === 'nn_mlp_stage' ? '神经网络按阶段' : preset === 'exp_stage' ? '指数按阶段' : preset === 'inverse_stage' ? '反函数按阶段' : preset === 'poly3_stage' ? '三次按阶段' : preset === 'poly2_stage' ? '二次按阶段' : '线性按阶段';
                const s2Policy = $('i2-af-s2-policy')?.value || 'compensate';
                const s2Text = s2Policy === 's0_only'
                    ? '只补S0，S1/S2旁路'
                    : (s2Policy === 'bypass' ? 'S0/S1补偿，S2旁路' : 'S0/S1/S2 独立补偿');
                hintEl.innerHTML = runtimeExportable
                    ? `${modelName}：运行时输入按勾选 [${selected.join(', ')}]，输出 correction_mm，${s2Text}；脉宽压制=${fmtNum(pulsePenalty, 0)}；可同步C`
                    : `${modelName}：严格按你勾选的 [${selected.join(', ')}] 拟合；脉宽压制=${fmtNum(pulsePenalty, 0)}；同步C仅支持由 freq/pulse 组成的运行时项`;
                hintEl.style.color = runtimeExportable ? '#68e6a4' : '#ffd166';
            }
        } else if (preset === 'linear_stage' || preset === 'linear') {
            if (selected.length === 0) {
                hintEl.innerHTML = '线性模式下请至少勾选一个特征参数';
                hintEl.style.color = '#ff7d7d';
            } else {
                hintEl.innerHTML = `线性拟合激活：将严格只根据你选择的 [${selected.join(', ')}] 参数做一阶公式拟合；全局模式只分析不同步C`;
                hintEl.style.color = '#68e6a4';
            }
        } else {
            hintEl.innerHTML = `自选模式：将对 [${selected.join(', ')}] 特征拟合 ${preset} 模型 (只做分析，不直接同步C)`;
            hintEl.style.color = 'rgba(255,255,255,.62)';
        }
    }

    function applyParamsToControls(params) {
        const p = params || {};
        setInputValue('i2-af-manual-true', p.manualTrue ?? p.manual_true);
        setInputValue('i2-af-true-unit', p.trueUnit ?? p.true_unit);
        setInputValue('i2-af-limit', p.limitPerSession ?? p.limit_per_session);
        applyExtraDistanceSessions(p.extraDistanceSessions ?? p.extra_distance_sessions ?? p.extraSessions ?? p.extra_sessions ?? []);
        setInputValue('i2-af-train', p.trainRatio ?? p.train_ratio);
        setInputValue('i2-af-filter', p.filterMode ?? p.filter_mode);
        setInputValue('i2-af-ridge', p.ridge);
        setInputValue('i2-af-pulse-penalty', p.pulsePenalty ?? p.pulse_penalty);
        setInputValue('i2-af-baseline', p.baseline);
        setInputValue('i2-af-physical-point', p.physicalPoint ?? p.physical_point ?? p.physicalPointMode ?? p.physical_point_mode);
        setInputValue('i2-af-group', p.groupMode ?? p.group_mode);
        setInputValue('i2-af-min-group', p.minGroupTrain ?? p.min_group_train);
        setInputValue('i2-af-target', p.targetMm ?? p.target_mm);
        setInputValue('i2-af-slipway-offset', p.slipwayOffset ?? p.slipway_offset);
        setInputValue('i2-af-max-correction', p.maxCorrectionMm ?? p.max_correction_mm);
        setInputValue('i2-af-s2-policy', p.s2Policy ?? p.s2_policy);
        setInputValue('i2-af-model-preset', p.modelPreset ?? p.model_preset);
        setCheckedFeatures(p.selectedFeatures ?? p.selected_features);
    }

    function loadCachedResult(showStatus = false) {
        let payload = null;
        try {
            payload = JSON.parse(localStorage.getItem(CACHE_KEY) || 'null');
        } catch (err) {
            payload = null;
        }
        if (!payload || payload.version !== 3) {
            if (showStatus) setStatus('没有可恢复的拟合缓存', true);
            return false;
        }
        const legacyDllUncal = isLegacyDllUncalCache(payload);
        state.result = legacyDllUncal ? null : (payload.result || null);
        state.modelResult = legacyDllUncal ? null : (payload.modelResult || (hasUsableModel(payload.result) ? payload.result : null));
        state.lastFitParams = migrateFitParams(payload.lastFitParams || null);
        state.lastSyncParams = migrateFitParams(payload.lastSyncParams || state.lastFitParams || null);
        state.lastAutoParams = migrateFitParams(payload.lastAutoParams || null);
        state.autoWorkflow = legacyDllUncal ? null : (payload.autoWorkflow || ((payload.result || {}).auto_workflow) || null);
        state.cacheMeta = { savedAt: payload.savedAt, label: payload.label, compacted: Boolean(payload.compacted) };
        if (Array.isArray(payload.selectedIds) && payload.selectedIds.length) {
            state.selected = new Set(payload.selectedIds.map(Number).filter(v => Number.isFinite(v) && v > 0));
        }
        if (Array.isArray(payload.validationIds)) {
            state.validationSelected = new Set(payload.validationIds.map(Number).filter(v => Number.isFinite(v) && v > 0));
        }
        if (payload.extraDistanceBySession && typeof payload.extraDistanceBySession === 'object') {
            state.extraDistanceBySession = payload.extraDistanceBySession;
        }
        if (payload.activeTab) state.activeTab = payload.activeTab;
        applyParamsToControls(state.lastFitParams || state.lastSyncParams || {});
        state.activeRecord = null;
        state.activeDetail = null;
        state.waveViewport = null;
        state.recordPage = 1;
        state.reportPage = 1;
        state.recordSortSource = null;
        state.recordSortCache = null;
        if (state.sessions.length) renderSessions();
        renderAll();
        if (document.querySelector('[data-i2-af-tab]')) setActiveTab(state.activeTab);
        if (showStatus) {
            const modelText = hasUsableModel(state.modelResult) ? '模型可验证/同步' : '无可用模型';
            setStatus(legacyDllUncal
                ? '旧 DLL uncal 缓存已作废，请重新点击回放拟合'
                : `已恢复上次结果: ${fmt(payload.savedAt)}，${modelText}`);
        }
        return true;
    }

    function clearCachedResult() {
        try {
            localStorage.removeItem(CACHE_KEY);
        } catch (err) {}
        state.cacheMeta = null;
        setStatus('已清除本页缓存');
    }

    function selectedIds() {
        return Array.from(state.selected).map(Number).filter(v => Number.isFinite(v) && v > 0);
    }

    function clearAllSelected() {
        state.selected.clear();
        state.validationSelected.clear();
        state.extraDistanceBySession = {};
        saveCache('全部清空');
        renderSessions();
        renderSelectedCount();
        setStatus('已清空所有选中 (训练/验证/单点标注)');
    }

    function trainingSessionIds() {
        return normalSessionIds('train');
    }

    function validationIds() {
        return normalSessionIds('validation');
    }

    function hasTrainInput() {
        return trainingSessionIds().length > 0 || parseExtraDistanceSessions('train').length > 0;
    }

    function hasValidationInput() {
        return validationIds().length > 0 || parseExtraDistanceSessions('validation').length > 0;
    }

    function errClass(v) {
        const n = Math.abs(Number(v));
        if (!Number.isFinite(n)) return '';
        if (n <= 30) return 'i2-af-ok';
        if (n <= 80) return 'i2-af-warn';
        return 'i2-af-bad';
    }

    function uniq(arr) {
        return Array.from(new Set((arr || []).filter(v => v !== null && v !== undefined && v !== '')));
    }

    function clampInt(value, min, max, fallback) {
        const n = Math.round(Number(value));
        if (!Number.isFinite(n)) return fallback;
        return Math.max(min, Math.min(max, n));
    }

    function renderPager(root, prefix, page, pageSize, total, onChange) {
        if (!root) return;
        const safeTotal = Math.max(0, Number(total) || 0);
        const sizeOptions = [50, 100, 200, 500];
        const safeSize = sizeOptions.includes(Number(pageSize)) ? Number(pageSize) : 100;
        const pages = Math.max(1, Math.ceil(safeTotal / safeSize));
        const safePage = clampInt(page, 1, pages, 1);
        const start = safeTotal ? (safePage - 1) * safeSize + 1 : 0;
        const end = Math.min(safeTotal, safePage * safeSize);
        root.innerHTML = `
            <span>${escapeHtml(prefix)} ${start}-${end}/${safeTotal}</span>
            <button type="button" data-page="first" ${safePage <= 1 ? 'disabled' : ''}>|&lt;</button>
            <button type="button" data-page="prev" ${safePage <= 1 ? 'disabled' : ''}>&lt;</button>
            <span>第</span>
            <input type="number" min="1" max="${pages}" value="${safePage}" data-page-input="1">
            <span>/ ${pages} 页</span>
            <button type="button" data-page="next" ${safePage >= pages ? 'disabled' : ''}>&gt;</button>
            <button type="button" data-page="last" ${safePage >= pages ? 'disabled' : ''}>&gt;|</button>
            <select data-size="1">
                ${sizeOptions.map(v => `<option value="${v}" ${v === safeSize ? 'selected' : ''}>${v}/页</option>`).join('')}
            </select>
        `;
        root.querySelectorAll('button[data-page]').forEach(btn => {
            btn.addEventListener('click', () => {
                const action = btn.dataset.page;
                const next = action === 'first' ? 1 : action === 'prev' ? safePage - 1 : action === 'next' ? safePage + 1 : pages;
                onChange({ page: clampInt(next, 1, pages, safePage), pageSize: safeSize });
            });
        });
        const input = root.querySelector('[data-page-input]');
        if (input) {
            const commit = () => onChange({ page: clampInt(input.value, 1, pages, safePage), pageSize: safeSize });
            input.addEventListener('change', commit);
            input.addEventListener('keydown', e => {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    commit();
                }
            });
        }
        const select = root.querySelector('[data-size]');
        if (select) {
            select.addEventListener('change', () => {
                const newSize = clampInt(select.value, 50, 500, safeSize);
                const firstIdx = safeTotal ? (safePage - 1) * safeSize : 0;
                const newPage = Math.floor(firstIdx / newSize) + 1;
                onChange({ page: newPage, pageSize: newSize });
            });
        }
    }

    function brief(value, max = 120) {
        if (value === null || value === undefined || value === '') return '--';
        let text;
        if (typeof value === 'string') text = value;
        else {
            try { text = JSON.stringify(value); }
            catch (_e) { text = String(value); }
        }
        if (text.length > max) return text.slice(0, max - 1) + '…';
        return text;
    }

    function renderSelectedCount() {
        const el = $('i2-af-selected-count');
        if (el) el.textContent = `训练 ${selectedIds().length} / 单点 ${parseExtraDistanceSessions('train').length} / 验证 ${validationIds().length}`;
    }

    function setActiveTab(tab) {
        state.activeTab = tab || 'workflow';
        document.querySelectorAll('[data-i2-af-tab]').forEach(btn => {
            btn.classList.toggle('active', btn.dataset.i2AfTab === state.activeTab);
        });
        document.querySelectorAll('[data-i2-af-pane]').forEach(pane => {
            pane.classList.toggle('active', pane.dataset.i2AfPane === state.activeTab);
        });
        if (state.activeTab === 'errorchart') {
            setTimeout(renderErrorChart, 0);
        }
        if (state.activeTab === 'records') {
            setTimeout(renderRecords, 0);
        }
        if (state.activeTab === 'comp') {
            setTimeout(renderCompPreview, 0);
        }
        if (state.activeTab === 'auto') {
            setTimeout(renderAutoRuns, 0);
        }
    }

    function bindTabs() {
        document.querySelectorAll('[data-i2-af-tab]').forEach(btn => {
            btn.addEventListener('click', () => setActiveTab(btn.dataset.i2AfTab));
        });
        setActiveTab(state.activeTab);
    }

    async function loadSessions() {
        setStatus('正在读取会话...');
        try {
            const res = await API.i2Accuracy.sessions(300);
            if (!res || !res.success) throw new Error((res && (res.error || res.reason)) || '读取失败');
            state.sessions = Array.isArray(res.items) ? res.items : [];
            // v8.74-fix: 剔除已删除的会话 (localStorage 里幽灵 id)
            const existIds = new Set(state.sessions.map(s => Number(s.id)));
            const ghostsTrain = Array.from(state.selected).filter(id => !existIds.has(Number(id)));
            const ghostsVal = Array.from(state.validationSelected).filter(id => !existIds.has(Number(id)));
            ghostsTrain.forEach(id => state.selected.delete(id));
            ghostsVal.forEach(id => state.validationSelected.delete(id));
            const ghostAnn = Object.keys(state.extraDistanceBySession || {})
                .filter(k => !existIds.has(Number(k)));
            ghostAnn.forEach(k => { delete state.extraDistanceBySession[k]; });
            if (ghostsTrain.length || ghostsVal.length || ghostAnn.length) {
                console.info('[i2_af] 清理幽灵 id:', { train: ghostsTrain, val: ghostsVal, ann: ghostAnn });
                saveCache('清理幽灵');
            }
            if (!state.selected.size) {
                state.sessions
                    .filter(s => Number(s.snapshot_count || 0) > 0)
                    .slice(0, 5)
                    .forEach(s => state.selected.add(Number(s.id)));
            }
            renderSessions();
            const ghostMsg = (ghostsTrain.length + ghostsVal.length) ? `（清理 ${ghostsTrain.length + ghostsVal.length} 个幽灵）` : '';
            setStatus(`已读取 ${state.sessions.length} 个会话${ghostMsg}`);
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), true);
        }
    }

    function renderSessions() {
        const root = $('i2-af-sessions');
        if (!root) return;
        if (!state.sessions.length) {
            root.innerHTML = '<div class="i2-af-empty">没有会话</div>';
            renderSelectedCount();
            return;
        }
        root.innerHTML = state.sessions.map(s => {
            const id = Number(s.id);
            const key = String(id);
            const ann = state.extraDistanceBySession[key] || {};
            const trainChecked = state.selected.has(id) ? 'checked' : '';
            const validationChecked = state.validationSelected.has(id) ? 'checked' : '';
            const disabled = Number(s.snapshot_count || 0) <= 0 ? 'disabled' : '';
            const markChecked = ann.enabled ? 'checked' : '';
            const annOpen = ann.enabled;
            // 选中态 class: 训(绿)/验(黄)/单点标注(蓝框)
            const cls = ['i2-af-session'];
            if (state.selected.has(id)) cls.push('is-train');
            if (state.validationSelected.has(id)) cls.push('is-val');
            if (ann.enabled) cls.push('is-marked');
            return `
                <div class="${cls.join(' ')}" data-session-id="${id}">
                    <span class="i2-af-session-checks">
                        <span title="用于拟合训练"><input type="checkbox" data-session-id="${id}" data-role="train" ${trainChecked} ${disabled}>训</span>
                        <span title="只带入当前模型做外部验证，不参与训练"><input type="checkbox" data-session-id="${id}" data-role="validation" ${validationChecked} ${disabled}>验</span>
                    </span>
                    <span class="i2-af-session-body">
                        <strong>#${id} ${fmt(s.project_name || s.scene)}</strong>
                        <small title="${fmt(s.note, '')}">${fmt(s.note, '')}</small>
                    </span>
                    <span class="i2-af-pill">${fmt(s.snapshot_count, 0)}</span>
                    <div class="i2-af-session-extra">
                        <label class="mark" title="单点/远距合集需要勾选并标注真实距离；滑台集合不用勾">
                            <input type="checkbox" data-extra-session-id="${id}" data-extra-field="enabled" ${markChecked}>单点标注
                        </label>
                        <input type="number" step="0.001" placeholder="真实距离" value="${escapeHtml(ann.trueDistance || '')}" data-extra-session-id="${id}" data-extra-field="trueDistance" ${annOpen ? '' : 'disabled'}>
                        <select data-extra-session-id="${id}" data-extra-field="unit" ${annOpen ? '' : 'disabled'}>
                            <option value="mm" ${(ann.unit || 'mm') === 'mm' ? 'selected' : ''}>mm</option>
                            <option value="m" ${(ann.unit || 'mm') === 'm' ? 'selected' : ''}>m</option>
                        </select>
                        <select data-extra-session-id="${id}" data-extra-field="sourceTable" ${annOpen ? '' : 'disabled'}>
                            <option value="debug_measures" ${(ann.sourceTable || 'debug_measures') === 'debug_measures' ? 'selected' : ''}>debug</option>
                            <option value="range_snapshots" ${(ann.sourceTable || '') === 'range_snapshots' ? 'selected' : ''}>滑台表</option>
                            <option value="auto" ${(ann.sourceTable || '') === 'auto' ? 'selected' : ''}>auto</option>
                        </select>
                        <select data-extra-session-id="${id}" data-extra-field="stage" ${annOpen ? '' : 'disabled'}>
                            <option value="" ${ann.stage === '' || ann.stage === undefined ? 'selected' : ''}>stage</option>
                            <option value="0" ${String(ann.stage) === '0' ? 'selected' : ''}>S0</option>
                            <option value="1" ${String(ann.stage) === '1' ? 'selected' : ''}>S1</option>
                            <option value="2" ${String(ann.stage) === '2' ? 'selected' : ''}>S2</option>
                        </select>
                    </div>
                </div>
            `;
        }).join('');
        root.querySelectorAll('input[data-session-id]').forEach(el => {
            el.addEventListener('change', () => {
                const id = Number(el.dataset.sessionId);
                const role = el.dataset.role || 'train';
                if (role === 'validation') {
                    if (el.checked) {
                        state.validationSelected.add(id);
                        state.selected.delete(id);
                    } else {
                        state.validationSelected.delete(id);
                    }
                } else {
                    if (el.checked) {
                        state.selected.add(id);
                        state.validationSelected.delete(id);
                    } else {
                        state.selected.delete(id);
                    }
                }
                renderSessions();
                renderSelectedCount();
                saveCache('选择会话');
            });
        });
        root.querySelectorAll('[data-extra-session-id]').forEach(el => {
            const commit = () => {
                const id = String(el.dataset.extraSessionId || '');
                const field = el.dataset.extraField || '';
                const ann = state.extraDistanceBySession[id] || {
                    enabled: false,
                    trueDistance: '',
                    unit: 'mm',
                    sourceTable: 'debug_measures',
                    stage: '',
                    includeFailed: false,
                };
                if (field === 'enabled') ann.enabled = Boolean(el.checked);
                else ann[field] = el.value;
                state.extraDistanceBySession[id] = ann;
                renderSelectedCount();
                saveCache('标注会话');
                if (field === 'enabled') renderSessions();
            };
            el.addEventListener(el.type === 'number' ? 'input' : 'change', commit);
        });
        renderSelectedCount();
    }

    function metricLine(title, raw, fit) {
        const r = raw || {};
        const f = fit || {};
        const rawMae = Number(r.mae);
        const fitMae = Number(f.mae);
        const delta = Number.isFinite(rawMae) && Number.isFinite(fitMae) ? rawMae - fitMae : null;
        const cls = delta !== null && delta >= 0 ? 'i2-af-ok' : 'i2-af-warn';
        return `
            <div class="i2-af-metric">
                <label>${title}</label>
                <strong class="${cls}">${fmtNum(f.mae, 2)}</strong>
                <span>原MAE ${fmtNum(r.mae, 2)} / 改善 ${delta === null ? '--' : fmtNum(delta, 2)} mm</span>
                <span>fit max ${fmtNum(f.max_abs, 2)} / p95 ${fmtNum(f.p95, 2)} / n=${fmt(f.count, 0)}</span>
            </div>
        `;
    }

    function metricPctForTarget(metrics, target) {
        const m = metrics || {};
        const t = Math.abs(Number(target) || 500);
        if (t <= 30) return Number(m.le30_pct);
        if (t <= 50) return Number(m.le50_pct);
        if (t <= 100) return Number(m.le100_pct);
        if (t <= 200) return Number(m.le200_pct);
        if (t <= 300) return Number(m.le300_pct);
        return Number(m.le500_pct);
    }

    function targetMetricLine(res) {
        const auto = (res && res.auto_workflow) || {};
        const summary = auto.best_summary || {};
        const target = Number(auto.target_mm ?? parseNum('i2-af-target', 500));
        const metrics = res.metrics || {};
        const allFit = metrics.all_fit || {};
        const testFit = metrics.test_fit || {};
        const externalFit = metrics.external_fit || {};
        const maxAbs = Number(allFit.max_abs);
        const p95 = Number(allFit.p95);
        const testMaxAbs = Number(testFit.max_abs);
        const testP95 = Number(testFit.p95);
        const externalMaxAbs = Number(externalFit.max_abs);
        const externalP95 = Number(externalFit.p95);
        const hasExternal = Number(externalFit.count) > 0;
        const inTargetPct = metricPctForTarget(allFit, target);
        const strictPass = Boolean(summary.strict_pass_all ?? (Number.isFinite(maxAbs) && Number.isFinite(target) && maxAbs <= target));
        const testStrictPass = Boolean(summary.strict_pass_test ?? (Number.isFinite(testMaxAbs) && Number.isFinite(target) && testMaxAbs <= target));
        const externalStrictPass = Boolean(summary.strict_pass_external ?? (!hasExternal || (Number.isFinite(externalMaxAbs) && Number.isFinite(target) && externalMaxAbs <= target)));
        const p95Pass = Boolean(summary.p95_pass_all ?? (Number.isFinite(p95) && Number.isFinite(target) && p95 <= target));
        return `
            <div class="i2-af-metric">
                <label>全量100%目标 ±${fmtNum(target, 0)}mm</label>
                <strong class="${strictPass ? 'i2-af-ok' : 'i2-af-bad'}">${strictPass ? 'PASS' : 'FAIL'}</strong>
                <span>all max ${fmtNum(maxAbs, 2)} / p95 ${fmtNum(p95, 2)} / <=目标 ${fmtNum(inTargetPct, 2)}%</span>
                <span>test max ${fmtNum(testMaxAbs, 2)} / p95 ${fmtNum(testP95, 2)} · test ${testStrictPass ? 'PASS' : 'FAIL'} · p95 ${p95Pass ? 'PASS' : 'FAIL'}</span>
                <span>external ${hasExternal ? `${externalStrictPass ? 'PASS' : 'FAIL'} max ${fmtNum(externalMaxAbs, 2)} / p95 ${fmtNum(externalP95, 2)}` : '未选择外部验证集'}</span>
                <span>${fmt(summary.model_preset || res.model_preset)} · ${fmt(summary.baseline || res.baseline)}/${fmt(summary.group_mode || res.group_mode)}</span>
            </div>
        `;
    }

    function renderMetrics() {
        const root = $('i2-af-metrics');
        if (!root) return;
        const res = state.result;
        if (!res || !res.success) {
            root.innerHTML = `
                <div class="i2-af-metric"><label>状态</label><strong>未拟合</strong><span>选择会话后点击回放拟合</span></div>
                <div class="i2-af-metric"><label>输入</label><strong>raw wave</strong><span>当前使用 range_snapshots.wave_b64</span></div>
                <div class="i2-af-metric"><label>算法</label><strong>同一核</strong><span>每段复用 i2_tof_algo_core</span></div>
                <div class="i2-af-metric"><label>模型</label><strong>残差</strong><span>true - algo 的线性修正</span></div>
            `;
            return;
        }
        const m = res.metrics || {};
        root.innerHTML = [
            metricLine('全部样本 MAE', m.all_raw, m.all_fit),
            metricLine('训练集 MAE', m.train_raw, m.train_fit),
            metricLine('测试集 MAE', m.test_raw, m.test_fit),
            metricLine('外部验证 MAE', m.external_raw, m.external_fit),
            targetMetricLine(res),
            `
            <div class="i2-af-metric">
                <label>样本</label>
                <strong>${fmt(res.used ?? res.records_used, 0)}/${fmt(res.loaded_total ?? res.loaded, 0)}</strong>
                <span>train ${fmt(res.train_count, 0)} / test ${fmt(res.test_count, 0)} / 显示 ${fmt(res.records_returned ?? ((res.records || []).length), 0)}</span>
                <span>无真值 ${fmt(res.skipped_no_truth, 0)} / 无基准 ${fmt(res.skipped_no_baseline, 0)} / 回放失败 ${fmt(res.skipped_replay, 0)}</span>
            </div>
            `,
            `
            <div class="i2-af-metric">
                <label>模型</label>
                <strong>${fmt(res.baseline_label || res.baseline)}</strong>
                <span>模型 ${fmt(res.model_preset)} / ${fmt(res.group_mode)} / 模型数 ${fmt((res.groups || []).length, 0)} / C=${res.model_exportable ? 'YES' : 'NO'}</span>
                <span>建模最少样本 ${fmt(res.min_model_train ?? res.min_group_train, 0)} / 每会话 ${res.limit_all_sessions ? '全部' : fmt(res.limit_per_session, 0)}</span>
            </div>
            `
        ].join('');
    }

    function renderTerms() {
        const body = $('i2-af-term-body');
        const meta = $('i2-af-fit-meta');
        const formulaBox = $('i2-af-formula-box');
        if (!body) return;
        const groups = (state.result && state.result.groups) || [];
        const fallbackTerms = (state.result && state.result.model_terms) || [];
        const formula = (state.result && state.result.formula) || {};
        if (meta) {
            const r = state.result || {};
            meta.textContent = r.success ? `${fmt(r.algo_version || r.dll_version)} | ${fmt(r.baseline_label || r.baseline)} | ${fmt(r.group_mode)} | used=${fmt(r.used)}` : '';
        }
        if (formulaBox) {
            if (state.result && state.result.success) {
                formulaBox.innerHTML = `
                    <strong>${escapeHtml(formula.prediction || 'fit_mm = baseline_mm + correction_mm')}</strong><br>
                    ${escapeHtml(formula.target || 'residual_mm = true_mm - baseline_mm')}<br>
                    ${escapeHtml(formula.correction_template || '')}<br>
                    global: ${escapeHtml(formula.global_formula_text || '')}
                `;
            } else {
                formulaBox.textContent = '暂无公式';
            }
        }
        if (!groups.length && !fallbackTerms.length) {
            body.innerHTML = '<tr><td colspan="5" class="i2-af-empty">暂无结果</td></tr>';
            return;
        }
        if (!groups.length) {
            body.innerHTML = fallbackTerms.map(t => `
                <tr>
                    <td>全局</td>
                    <td>${fmt(t.label)}</td>
                    <td class="${Number(t.coef) >= 0 ? 'i2-af-ok' : 'i2-af-warn'}">${fmtNum(t.coef, 6)}</td>
                    <td>${fmt(t.name)}</td>
                    <td>${fmt(t.expr)}</td>
                </tr>
            `).join('');
            return;
        }
        body.innerHTML = groups.map(g => {
            const terms = Array.isArray(g.terms) ? g.terms : [];
            const header = `
                <tr>
                    <td colspan="5" class="i2-af-group-row">
                        ${fmt(g.label)} · n=${fmt(g.count, 0)} · MAE ${fmtNum((g.raw || {}).mae, 2)} -> ${fmtNum((g.fit || {}).mae, 2)} · ${fmt(g.source)}
                    </td>
                </tr>
            `;
            return header + terms.map(t => `
                <tr>
                    <td>${fmt(g.label)}</td>
                    <td>${fmt(t.label)}</td>
                    <td class="${Number(t.coef) >= 0 ? 'i2-af-ok' : 'i2-af-warn'}">${fmtNum(t.coef, 6)}</td>
                    <td>${fmt(t.name)}</td>
                    <td>${fmt(t.expr)}</td>
                </tr>
            `).join('');
        }).join('');
    }

    function compPreviewGroups() {
        const res = state.result || {};
        const groups = (res.groups || ((res.target_compensation || {}).groups) || ((res.formula || {}).groups) || [])
            .filter(g => g && typeof g === 'object');
        return groups.length ? groups : [];
    }

    function syncCompPreviewGroupOptions(groups) {
        const select = $('i2-af-comp-group');
        if (!select) return null;
        const items = groups || compPreviewGroups();
        const prev = select.value;
        const sig = items.map(g => `${g.key || 'all'}:${g.label || ''}:${g.source || ''}`).join('|');
        if (select.dataset.sig !== sig) {
            select.innerHTML = items.map((g, idx) => {
                const key = String(g.key ?? (idx === 0 ? 'all' : idx));
                const label = `${g.label || key}${g.source ? ' / ' + g.source : ''}`;
                return `<option value="${escapeHtml(key)}">${escapeHtml(label)}</option>`;
            }).join('');
            select.dataset.sig = sig;
        }
        if (prev && Array.from(select.options).some(o => o.value === prev)) select.value = prev;
        return items.find(g => String(g.key ?? 'all') === select.value) || items[0] || null;
    }

    function compModeDefaults() {
        const mode = $('i2-af-comp-mode')?.value || 'pulse';
        if (mode === 'freq') {
            setInputValue('i2-af-comp-fixed-pulse', 50);
            setInputValue('i2-af-comp-start', 1000);
            setInputValue('i2-af-comp-end', 10000);
            setInputValue('i2-af-comp-step', 500);
        } else {
            setInputValue('i2-af-comp-fixed-freq', 2000);
            setInputValue('i2-af-comp-start', 400);
            setInputValue('i2-af-comp-end', 600);
            setInputValue('i2-af-comp-step', 20);
        }
    }

    function compSafeInv(v) {
        const n = Number(v);
        return Number.isFinite(n) && Math.abs(n) >= 1e-9 ? 1.0 / n : 0.0;
    }

    function compExpNegApprox(v) {
        const x = Number(v);
        if (!Number.isFinite(x) || x <= 0) return 1.0;
        if (x >= 40) return 0.0;
        const base = 1.0 + x / 32.0;
        let out = 1.0;
        for (let i = 0; i < 32; i++) out /= base;
        return out;
    }

    function compFeatureMap(freqRaw, pulseWidth) {
        const freq = Number(freqRaw);
        const pulse = Number(pulseWidth);
        const f = Number.isFinite(freq) ? freq : 0;
        const p = Number.isFinite(pulse) ? pulse : 0;
        return {
            bias: 1.0,
            base_m: 0.0,
            raw_point_100: 0.0,
            freq_k: f / 1000.0,
            dfreq5000_k: (f - 5000.0) / 1000.0,
            pulse_100: p / 100.0,
            dpulse500_100: (p - 500.0) / 100.0,
            dfreq_k: f / 1000.0,
            dpulse_100: p / 100.0,
            front_bin_100: 0.0,
            peak_bin_100: 0.0,
            front_peak_gap_100: 0.0,
            peak_val_k: 0.0,
            signal_k: 0.0,
            noise_k: 0.0,
            z_10: 0.0,
            acc_100: 0.0,
            apd_100: 0.0,
            ld_100: 0.0,
            width_100: p / 100.0,
        };
    }

    function compFeatureValue(name, features) {
        const key = String(name || '').trim();
        if (!key) return 0.0;
        if (Object.prototype.hasOwnProperty.call(features, key)) return Number(features[key]) || 0.0;
        if (key === 'base_m_sq') return Math.pow(compFeatureValue('base_m', features), 2);
        if (key === 'freq_k_sq') return Math.pow(compFeatureValue('freq_k', features), 2);
        if (key === 'dfreq5000_k_sq') return Math.pow(compFeatureValue('dfreq5000_k', features), 2);
        if (key === 'dfreq5000_x_pulse') return compFeatureValue('dfreq5000_k', features) * compFeatureValue('pulse_100', features);
        if (key === 'dpulse500_100_sq') return Math.pow(compFeatureValue('dpulse500_100', features), 2);
        if (key === 'dfreq5000_x_dpulse500') return compFeatureValue('dfreq5000_k', features) * compFeatureValue('dpulse500_100', features);
        if (key === 'dfreq_k_sq') return Math.pow(compFeatureValue('dfreq_k', features), 2);
        if (key === 'dpulse_100_sq') return Math.pow(compFeatureValue('dpulse_100', features), 2);
        if (key === 'dfreq_x_dpulse') return compFeatureValue('dfreq_k', features) * compFeatureValue('dpulse_100', features);
        if (key === 'base_m_x_freq_k') return compFeatureValue('base_m', features) * compFeatureValue('freq_k', features);
        if (key === 'peak_bin_x_width') return compFeatureValue('peak_bin_100', features) * compFeatureValue('width_100', features);
        if (key === 'signal_x_noise') return compFeatureValue('signal_k', features) * compFeatureValue('noise_k', features);
        if (key === 'inv_freq_k' || key === 'freq_k_inv') return compSafeInv(compFeatureValue('freq_k', features));
        if (key === 'inv_pulse_100' || key === 'pulse_100_inv') return compSafeInv(compFeatureValue('pulse_100', features));
        if (key === 'exp_neg_freq_k') return compExpNegApprox(compFeatureValue('freq_k', features));
        if (key === 'exp_neg_pulse_100') return compExpNegApprox(compFeatureValue('pulse_100', features));
        if (key.includes('*') || key.includes('^')) {
            return key.split('*').reduce((acc, part) => {
                const text = part.trim();
                if (!text) return acc;
                const pieces = text.split('^');
                const base = pieces[0].trim();
                const power = pieces.length > 1 ? Math.max(1, Number(pieces[1]) || 1) : 1;
                return acc * Math.pow(compFeatureValue(base, features), power);
            }, 1.0);
        }
        return 0.0;
    }

    function compRawCorrection(group, freqRaw, pulseWidth) {
        const terms = Array.isArray((group || {}).terms) ? group.terms : [];
        if (!terms.length) return 0.0;
        const features = compFeatureMap(freqRaw, pulseWidth);
        return terms.reduce((sum, t) => {
            const coef = Number(t && t.coef);
            return sum + (Number.isFinite(coef) ? coef : 0.0) * compFeatureValue(t && t.name, features);
        }, 0.0);
    }

    function compClamp(group, value) {
        let out = Number(value);
        const lo = Number((group || {}).clamp_min_mm);
        const hi = Number((group || {}).clamp_max_mm);
        if (Number.isFinite(lo) && out < lo) out = lo;
        if (Number.isFinite(hi) && out > hi) out = hi;
        return out;
    }

    function renderCompPreview() {
        const body = $('i2-af-comp-body');
        const meta = $('i2-af-comp-meta');
        if (!body) return;
        const groups = compPreviewGroups();
        const group = syncCompPreviewGroupOptions(groups);
        if (!group) {
            state.compPreviewRows = [];
            body.innerHTML = '<tr><td colspan="6" class="i2-af-empty">暂无补偿模型；先回放拟合</td></tr>';
            if (meta) meta.textContent = '';
            return;
        }
        const mode = $('i2-af-comp-mode')?.value || 'pulse';
        const fixedFreq = parseNum('i2-af-comp-fixed-freq', 2000) || 2000;
        const fixedPulse = parseNum('i2-af-comp-fixed-pulse', 50) || 50;
        let start = parseNum('i2-af-comp-start', mode === 'freq' ? 1000 : 400);
        let end = parseNum('i2-af-comp-end', mode === 'freq' ? 10000 : 600);
        let step = Math.abs(parseNum('i2-af-comp-step', mode === 'freq' ? 500 : 20) || 1);
        if (!Number.isFinite(start)) start = mode === 'freq' ? 1000 : 400;
        if (!Number.isFinite(end)) end = mode === 'freq' ? 10000 : 600;
        if (end < start) [start, end] = [end, start];
        const maxRows = 240;
        const rows = [];
        for (let v = start, i = 0; v <= end + step * 0.0001 && i < maxRows; v += step, i++) {
            const freq = mode === 'freq' ? v : fixedFreq;
            const pulse = mode === 'pulse' ? v : fixedPulse;
            const raw = compRawCorrection(group, freq, pulse);
            const actual = compClamp(group, raw);
            rows.push({
                variable: v,
                freq,
                pulse,
                raw,
                actual,
                clamp: `${fmtNum(group.clamp_min_mm, 0)} ~ ${fmtNum(group.clamp_max_mm, 0)}`,
            });
        }
        state.compPreviewRows = rows;
        body.innerHTML = rows.map(r => `
            <tr>
                <td>${fmtNum(r.variable, Math.abs(r.variable) >= 1000 ? 0 : 1)}</td>
                <td>${fmtNum(r.freq, 0)}</td>
                <td>${fmtNum(r.pulse, 1)}</td>
                <td class="${Number(r.raw) >= 0 ? 'i2-af-ok' : 'i2-af-warn'}">${fmtNum(r.raw, 3)}</td>
                <td class="${Number(r.actual) >= 0 ? 'i2-af-ok' : 'i2-af-warn'}">${fmtNum(r.actual, 3)}</td>
                <td>${escapeHtml(r.clamp)}</td>
            </tr>
        `).join('') || '<tr><td colspan="6" class="i2-af-empty">没有生成表格</td></tr>';
        if (meta) {
            const modeText = mode === 'freq' ? `脉宽=${fmtNum(fixedPulse, 1)}，扫频率` : `频率=${fmtNum(fixedFreq, 0)}，扫脉宽`;
            const anchorWarn = ((group.terms || []).some(t => ['dfreq_k', 'dpulse_100', 'dfreq_k_sq', 'dpulse_100_sq', 'dfreq_x_dpulse'].includes(String(t.name || ''))))
                ? '；10m锚点项按0锚点估算'
                : '';
            meta.textContent = `${modeText}；${fmt(group.label || group.key)}；n=${fmt(group.count, 0)}${anchorWarn}`;
        }
    }

    async function copyCompPreview() {
        const rows = state.compPreviewRows || [];
        if (!rows.length) {
            setStatus('没有可复制的补偿表', true);
            return;
        }
        const text = [
            ['variable', 'freq', 'pulse', 'raw_correction_mm', 'actual_correction_mm', 'clamp'].join('\t'),
            ...rows.map(r => [r.variable, r.freq, r.pulse, r.raw, r.actual, r.clamp].map(v => String(v ?? '')).join('\t')),
        ].join('\n');
        try {
            await navigator.clipboard.writeText(text);
            setStatus('补偿值表已复制');
        } catch (err) {
            window.prompt('复制补偿值表', text);
        }
    }

    function autoRunRows(colspan = 5) {
        const auto = currentAutoWorkflow();
        const runs = (auto && auto.runs) || [];
        if (!runs.length) return '';
        const target = Number(auto.target_mm || 500);
        const selectedIdx = Number.isFinite(Number(auto.selected_index)) ? Number(auto.selected_index) : 0;
        const header = `
            <tr><td colspan="${colspan}" class="i2-af-group-row">
                一键搜索候选排序 · 当前查看 #${Math.max(1, selectedIdx + 1)} · 目标±${fmtNum(target, 0)}mm · ${escapeHtml(auto.strict_requirement || 'max_abs <= target')} · ${escapeHtml(auto.rank_rule || '')}
            </td></tr>`;
        const rows = runs.slice(0, 8).map((r, idx) => {
            const test = r.test_fit || {};
            const all = r.all_fit || {};
            const strictAll = !!r.strict_pass_all;
            const strictTest = !!r.strict_pass_test;
            const strict = strictAll && strictTest;
            const adopted = idx === selectedIdx;
            const note = adopted
                ? '当前查看'
                : (strict ? '候选PASS' : '失败候选，不会同步C');
            return `
                <tr>
                    <td>#${idx + 1}</td>
                    <td class="${strict ? 'i2-af-ok' : 'i2-af-bad'}">${strict ? 'PASS' : 'FAIL'} · ${escapeHtml(note)}</td>
                    <td>${escapeHtml((r.model_preset || '--') + ' · ' + (r.baseline || '--') + '/' + (r.group_mode || '--'))} · ${escapeHtml(r.s2_policy || '--')} · [${escapeHtml((r.selected_features || []).join(',') || '--')}] · ridge=${fmtNum(r.ridge, 6)} · C=${r.model_exportable ? 'YES' : 'NO'}</td>
                    <td>all max=${fmtNum(all.max_abs, 2)} p95=${fmtNum(all.p95, 2)} · test max=${fmtNum(test.max_abs, 2)} p95=${fmtNum(test.p95, 2)}</td>
                    <td colspan="${Math.max(1, colspan - 4)}">all<=目标=${fmtNum(metricPctForTarget(all, target), 2)}% test<=目标=${fmtNum(metricPctForTarget(test, target), 2)}% · used=${fmt(r.used, 0)} train=${fmt(r.train_count, 0)} test=${fmt(r.test_count, 0)} best=${escapeHtml(r.best_candidate || '--')}</td>
                </tr>`;
        }).join('');
        const more = runs.length > 8
            ? `<tr><td colspan="${colspan}" class="i2-af-empty">仅显示前 8 个模型搜索结果，完整排序看“模型”页。</td></tr>`
            : '';
        return header + rows + more;
    }

    function currentAutoWorkflow() {
        return state.autoWorkflow || ((state.result || {}).auto_workflow) || null;
    }

    function autoRunWorkflowParams(run) {
        const base = state.lastAutoParams || currentBestWorkflowParams();
        const baseline = run.baseline || base.baseline || 'dll_uncal';
        const groupMode = run.group_mode || run.groupMode || base.groupMode || 'stage';
        const modelPreset = run.model_preset || run.modelPreset || base.modelPreset || 'poly3_stage';
        const ridge = run.ridge ?? base.ridge ?? parseNum('i2-af-ridge', 0.000001);
        const pulsePenalty = run.pulse_penalty ?? run.pulsePenalty ?? base.pulsePenalty ?? pulsePenaltyValue();
        const s2Policy = run.s2_policy || run.s2Policy || base.s2Policy || 'compensate';
        return {
            ...base,
            baseline,
            baselines: [baseline],
            groupMode,
            groupModes: [groupMode],
            modelPreset,
            modelPresets: [modelPreset],
            ridge,
            ridgeValues: [ridge],
            pulsePenalty,
            s2Policy,
            s2Policies: [s2Policy],
            selectedFeatures: base.selectedFeatures || ['freq', 'pulse'],
            firmwareBest: false,
        };
    }

    function renderAutoRuns() {
        const body = $('i2-af-auto-runs-body');
        const meta = $('i2-af-auto-runs-meta');
        if (!body) return;
        const auto = currentAutoWorkflow();
        const runs = (auto && Array.isArray(auto.runs)) ? auto.runs : [];
        if (!runs.length) {
            body.innerHTML = '<tr><td colspan="8" class="i2-af-empty">先点一键最优，跑完后这里可以切换候选。</td></tr>';
            if (meta) meta.textContent = '';
            return;
        }
        const target = Number(auto.target_mm || parseNum('i2-af-target', 500));
        const selectedIdx = Number.isFinite(Number(auto.selected_index)) ? Number(auto.selected_index) : 0;
        if (meta) {
            meta.textContent = `候选 ${runs.length} 个 · 目标±${fmtNum(target, 0)}mm · 当前 #${Math.min(runs.length, Math.max(1, selectedIdx + 1))}`;
        }
        body.innerHTML = runs.map((r, idx) => {
            const all = r.all_fit || {};
            const test = r.test_fit || {};
            const strict = Boolean(r.strict_pass_all && r.strict_pass_test && r.strict_pass_external);
            const selected = idx === selectedIdx;
            const statusCls = strict ? 'i2-af-ok' : 'i2-af-bad';
            const exportText = r.model_exportable ? 'YES' : 'NO';
            const curve = r.pulse_curve_sanity || {};
            const curveCls = Number(curve.penalty || 0) ? 'i2-af-warn' : 'i2-af-status';
            return `
                <tr class="${selected ? 'i2-af-selected-row' : ''}">
                    <td>#${idx + 1}</td>
                    <td class="${statusCls}">${strict ? 'PASS' : 'FAIL'}</td>
                    <td>${escapeHtml(r.model_preset || '--')}<br><span class="i2-af-status">${escapeHtml(r.s2_policy || '--')} · ridge=${fmtNum(r.ridge, 6)} · penalty=${fmtNum(r.pulse_penalty, 0)}</span><br><span class="${curveCls}">curve=${fmtNum(curve.max_swing_mm, 0)}mm</span></td>
                    <td>${escapeHtml(r.baseline || '--')}<br>${escapeHtml(r.group_mode || '--')}</td>
                    <td>MAE=${fmtNum(all.mae, 2)}<br>p95=${fmtNum(all.p95, 2)} max=${fmtNum(all.max_abs, 2)}</td>
                    <td>MAE=${fmtNum(test.mae, 2)}<br>p95=${fmtNum(test.p95, 2)} max=${fmtNum(test.max_abs, 2)}</td>
                    <td class="${r.model_exportable ? 'i2-af-ok' : 'i2-af-warn'}">${exportText}</td>
                    <td><button class="i2-af-mini-btn" type="button" data-auto-run="${idx}" ${selected || state.running ? 'disabled' : ''}>${selected ? '当前' : '查看'}</button></td>
                </tr>
            `;
        }).join('');
        body.querySelectorAll('button[data-auto-run]').forEach(btn => {
            btn.addEventListener('click', () => switchAutoRunCandidate(Number(btn.dataset.autoRun)));
        });
    }

    function metricSummaryText(m) {
        const mm = m || {};
        if (!Number(mm.count)) return 'n=0 / MAE -- / max --';
        return `n=${fmt(mm.count, 0)} / MAE=${fmtNum(mm.mae, 2)}mm / p95=${fmtNum(mm.p95, 2)}mm / max=${fmtNum(mm.max_abs, 2)}mm`;
    }

    function cTargetText(c) {
        const t = c || {};
        const parts = [];
        if (t.file) parts.push(t.file);
        if (t.replace) parts.push(t.replace);
        if (t.functions) parts.push(t.functions);
        if (t.model) parts.push(`model=${t.model}`);
        return parts.length ? parts.join(' | ') : '--';
    }

    function renderPipelineSummary() {
        const box = $('i2-af-pipeline-box');
        const body = $('i2-af-pipeline-body');
        const pipe = (state.result && state.result.pipeline_summary) || null;
        if (!box || !body) return;
        if (!pipe || !Array.isArray(pipe.steps) || !pipe.steps.length) {
            box.textContent = '暂无流水线结果；先回放拟合。';
            body.innerHTML = '<tr><td colspan="5" class="i2-af-empty">暂无流水线结果</td></tr>';
            return;
        }
        const physical = pipe.physical_alignment || (state.result && state.result.physical_alignment) || {};
        const currentFormula = pipe.current_formula_alignment || {};
        const core = pipe.core_physical_alignment || {};
        const compare = pipe.core_compare || {};
        const front = (physical.front || core.front || {}).b_stage_mm || {};
        const peak = (physical.peak || core.peak || {}).b_stage_mm || {};
        const currentB = currentFormula.b_stage_mm || {};
        const apply = pipe.apply_to_core || (state.result && (state.result.apply_to_core || state.result.physical_alignment_apply)) || {};
        const compareCls = compare.matched ? 'i2-af-ok' : 'i2-af-warn';
        box.innerHTML = `
            <strong>算法步骤位置</strong><br>
            0 原始固件/DB距离只做基线对比；1 物理对齐是独立算法步骤；2 残差拟合只补 ${escapeHtml(((state.result || {}).selected_features || []).join(', ') || 'freq/pulse')} 等特征残差；3 同步C可分别替换物理对齐宏或目标补偿函数。<br>
            页面当前公式: ${escapeHtml(currentFormula.point_macro || currentFormula.point_mode || pipe.selected_physical_point || '--')} K=${fmtNum(currentFormula.k_mm_per_point, 6)} b=[${escapeHtml(currentB['0'] ?? '--')},${escapeHtml(currentB['1'] ?? '--')},${escapeHtml(currentB['2'] ?? '--')}]。<br>
            当前C宏: ${escapeHtml(core.point_macro || '--')} K=${fmtNum(core.k_mm_per_point, 6)}；front=[${escapeHtml(front['0'] ?? '--')},${escapeHtml(front['1'] ?? '--')},${escapeHtml(front['2'] ?? '--')}] peak=[${escapeHtml(peak['0'] ?? '--')},${escapeHtml(peak['1'] ?? '--')},${escapeHtml(peak['2'] ?? '--')}]。<br>
            <strong class="${compareCls}">页面公式 vs C: ${compare.matched ? '已对齐' : '未对齐'} ${compare.mismatches && compare.mismatches.length ? '(' + escapeHtml(compare.mismatches.join(', ')) + ')' : ''}</strong>；同步状态：${apply.applied ? (apply.changed ? '已写入C' : 'C已一致') : '未同步'}。
        `;
        body.innerHTML = pipe.steps.map(step => {
            const imp = step.improve_from_prev_mae;
            const outText = `${metricSummaryText(step.metrics)}${Number.isFinite(Number(imp)) ? `；较上步改善 ${fmtNum(imp, 2)}mm` : ''}`;
            const cls = step.can_push_to_c ? 'i2-af-ok' : '';
            return `
                <tr>
                    <td><strong>${escapeHtml(step.title || step.key || '--')}</strong></td>
                    <td>${escapeHtml(step.input || '--')}</td>
                    <td><code>${escapeHtml(step.formula || '--')}</code></td>
                    <td class="${errClass((step.metrics || {}).max_abs)}">${escapeHtml(outText)}</td>
                    <td class="${cls}">${escapeHtml(cTargetText(step.c_target))}${step.can_push_to_c ? '<br><strong>可推送替换</strong>' : ''}</td>
                </tr>
            `;
        }).join('');
    }

    function renderWorkflow() {
        renderPipelineSummary();
        const body = $('i2-af-workflow-body');
        const meta = $('i2-af-workflow-meta');
        if (!body) return;
        const rows = (state.result && state.result.workflow) || [];
        if (meta) {
            meta.textContent = state.result && state.result.success
                ? `used=${fmt(state.result.used)} / train=${fmt(state.result.train_count)} / test=${fmt(state.result.test_count)}`
                : '';
        }
        const autoRows = autoRunRows(5);
        if (!rows.length) {
            body.innerHTML = autoRows || '<tr><td colspan="5" class="i2-af-empty">暂无结果</td></tr>';
            return;
        }
        body.innerHTML = autoRows + rows.map(r => `
            <tr>
                <td>${escapeHtml(r.step || '--')}</td>
                <td>${escapeHtml(r.status || '--')}</td>
                <td>${escapeHtml(r.input || '--')}</td>
                <td>${escapeHtml(r.output || '--')}</td>
                <td title="${escapeHtml(brief(r.evidence, 800))}">${escapeHtml(brief(r.evidence, 150))}</td>
            </tr>
        `).join('');
    }

    function stageFormulaLines(k, bStage, rawExpr, name) {
        const kk = Number(k);
        const kText = Number.isFinite(kk) ? kk.toFixed(6) : '2143.447740';
        const b = bStage || {};
        const rows = ['0', '1', '2'].map(st => {
            const bv = b[st];
            const bNum = Number(bv);
            const bText = Number.isFinite(bNum) ? (bNum >= 0 ? `+ ${bNum}` : `- ${Math.abs(bNum)}`) : '+ b_stage';
            return `<div><strong>${escapeHtml(name)} S${st}</strong>: distance_mm = ${kText} * (${escapeHtml(rawExpr)}) ${bText}</div>`;
        });
        return rows.join('');
    }

    function baseFormulaStageB(base) {
        const stages = (base || {}).stages || {};
        const out = {};
        ['0', '1', '2'].forEach(st => {
            const line = stages[st] || {};
            if (line.offset_mm !== undefined && line.offset_mm !== null) out[st] = Math.round(Number(line.offset_mm));
        });
        return out;
    }

    function renderPhysAlign() {
        const regBody = $('i2-af-physalign-reg-body');
        const errBody = $('i2-af-physalign-err-body');
        const corrBody = $('i2-af-physalign-corr-body');
        const meta = $('i2-af-physalign-meta');
        const formulaBox = $('i2-af-physalign-formula');
        if (!regBody || !errBody || !corrBody) return;

        const base = (state.result && state.result.base_formula) || {};
        const confirm = base.confirmation || base.reference || {};
        const kText = physKText(base);
        if (meta) {
            meta.textContent = base.applied
                ? `K=${kText} mm/pt；${base.point_source || base.physical_point_mode || 'raw_point'}；S0/S1/S2共用K，只分阶段求b`
                : `未启用物理对齐；已确认K=${kText} mm/pt`;
        }
        if (formulaBox) {
            const far = confirm.far_point || {};
            const s3 = confirm.s2_near_far_fit || confirm.s3_near_far_fit || {};
            const physical = (state.result && state.result.physical_alignment) || ((state.result && state.result.pipeline_summary) || {}).physical_alignment || null;
            if (physical) {
                const fb = ((physical.front || {}).b_stage_mm) || {};
                const pb = ((physical.peak || {}).b_stage_mm) || {};
                const pk = physical.k_mm_per_point || kText;
                formulaBox.innerHTML = `
                    <strong>物理对齐最终公式：front 和 peak 两套同时保留</strong><br>
                    <strong>当前最终 cal_dist 使用</strong>: ${escapeHtml(physical.point_macro || physical.point_mode || '--')}；K=${fmtNum(pk, 6)} mm/point。<br>
                    <div style="margin-top:6px;color:#68e6a4;">前沿 front 公式:</div>
                    ${stageFormulaLines(pk, fb, 'front_x10 / 10', 'front')}
                    <div style="margin-top:6px;color:#7cc7ff;">峰值 peak 公式:</div>
                    ${stageFormulaLines(pk, pb, 'peak_x10 / 10', 'peak')}
                    <div style="margin-top:6px;">C替换点: I2_PHYS_ALIGN_K_X1000000 / I2_PHYS_ALIGN_FRONT_B_S*_MM / I2_PHYS_ALIGN_PEAK_B_S*_MM / I2_PHYS_ALIGN_POINT_MODE。</div>
                `;
            } else {
                const bStage = baseFormulaStageB(base);
                const pointMode = String(base.physical_point_mode || base.point_mode || (state.result || {}).physical_point || $('i2-af-physical-point')?.value || 'front');
                const rawExpr = pointMode === 'peak' ? 'peak_x10 / 10' : pointMode === 'pickoff' ? 'pickoff_x10 / 10' : 'front_x10 / 10';
                formulaBox.innerHTML = `
                    <strong>物理对齐最终公式</strong><br>
                    K = ${escapeHtml(kText)} mm/point；raw_point = ${escapeHtml(rawExpr)}；b_stage = mean(true_mm - K * raw_point)。<br>
                    ${stageFormulaLines(kText, bStage, rawExpr, pointMode)}
                    <div style="margin-top:6px;">S0/S1/S2只允许 b 不同，freq/pulse 不进入这一层。确认依据：${escapeHtml(confirm.confirmed_by || 'S2滑台近点 + #128远点1256m')}；远点 true=${fmtNum(far.true_m, 1)}m，raw_point均值=${fmtNum(far.raw_point_avg, 2)}。</div>
                `;
            }
        }

        const globalLine = base.global || {};
        const stages = base.stages || {};
        const keys = Object.keys(stages).sort((a,b) => Number(a)-Number(b));
        const displayKeys = keys.length ? keys : (base.applied && Object.keys(globalLine).length ? ['global'] : []);

        // 1. 物理点线对齐表格
        if (!base.applied || !displayKeys.length) {
            regBody.innerHTML = `<tr><td colspan="6" class="i2-af-empty">暂无物理对齐结果；请切换 baseline = stage_point_linear 或 point_linear 拟合后查看</td></tr>`;
        } else {
            regBody.innerHTML = displayKeys.map(k => {
                const info = k === 'global' ? globalLine : (stages[k] || {});
                const label = k === 'global' ? '全局' : `S${escapeHtml(k)}`;
                return `
                    <tr>
                        <td>${label}</td>
                        <td>${fmtNum(info.slope_mm_per_point || base.k_mm_per_point, 6)}</td>
                        <td>${fmtNum(info.offset_mm, 2)}</td>
                        <td class="${Number(info.corr) >= 0.99 ? 'i2-af-ok' : 'i2-af-warn'}">${fmtNum(info.corr, 6)}</td>
                        <td>${fmt(info.count, 0)}</td>
                        <td>${fmtNum(info.true_min_mm, 0)} .. ${fmtNum(info.true_max_mm, 0)} mm</td>
                    </tr>
                `;
            }).join('');
        }

        // 2. 纯物理 Residual 误差表格
        const groups = (state.result && state.result.groups) || [];
        if (!groups.length) {
            errBody.innerHTML = `<tr><td colspan="6" class="i2-af-empty">暂无数据</td></tr>`;
        } else {
            errBody.innerHTML = groups.map(g => {
                const raw = g.raw || {};
                const fit = g.fit || {};
                const imp = g.improve_mae ?? (Number(raw.mae) - Number(fit.mae));
                return `
                    <tr>
                        <td>S${escapeHtml(g.key || g.stage_id || '--')}</td>
                        <td>${fmt(g.count || g.train_count, 0)}</td>
                        <td>${fmtNum(raw.mae, 2)} mm</td>
                        <td>${fmtNum(fit.mae, 2)} mm</td>
                        <td class="${Number(imp) >= 0 ? 'i2-af-ok' : 'i2-af-warn'}">${fmtNum(imp, 2)} mm</td>
                        <td class="${errClass(fit.max_abs)}">${fmtNum(fit.max_abs, 2)} mm</td>
                    </tr>
                `;
            }).join('');
        }

        // 3. 扣除 Offset 后的残差 Pearson 相关系数与推荐策略
        const analysis = (state.result && state.result.feature_analysis) || {};
        const featGroups = analysis.by_stage || [];
        if (!featGroups.length) {
            corrBody.innerHTML = `<tr><td colspan="4" class="i2-af-empty">暂无相关性结果</td></tr>`;
        } else {
            corrBody.innerHTML = featGroups.map(g => {
                const features = g.top || g.features || [];
                const fFreq = features.find(f => (f.name || '').includes('freq'));
                const fPulse = features.find(f => (f.name || '').includes('pulse'));
                const freqCorr = fFreq ? Number(fFreq.corr) : 0.0;
                const pulseCorr = fPulse ? Number(fPulse.corr) : 0.0;
                
                let recommendation = '直接不拟合 (设特征补偿为0)';
                let recClass = '';
                if (Math.abs(freqCorr) >= 0.7 || Math.abs(pulseCorr) >= 0.7) {
                    recommendation = '强关联：推荐低阶线性 freq/pulse 残差残差拟合';
                    recClass = 'i2-af-ok';
                } else if (Math.abs(freqCorr) >= 0.4 || Math.abs(pulseCorr) >= 0.4) {
                    recommendation = '中关联：建议仅用 freq 单变量残差残差拟合';
                    recClass = 'i2-af-warn';
                }
                
                return `
                    <tr>
                        <td>S${escapeHtml(g.label || g.key || '--')}</td>
                        <td class="${Math.abs(freqCorr) >= 0.7 ? 'i2-af-ok' : 'i2-af-status'}">${fmtNum(freqCorr, 4)}</td>
                        <td class="${Math.abs(pulseCorr) >= 0.7 ? 'i2-af-ok' : 'i2-af-status'}">${fmtNum(pulseCorr, 4)}</td>
                        <td class="${recClass}"><strong>${escapeHtml(recommendation)}</strong></td>
                    </tr>
                `;
            }).join('');
        }
    }

    function renderSync() {
        const box = $('i2-af-sync-box');
        const body = $('i2-af-sync-body');
        const meta = $('i2-af-sync-meta');
        const sync = (state.result && state.result.sync_check) || null;
        const apply = (state.result && state.result.apply_to_core) || null;
        const verify = (state.result && state.result.dll_verification) || null;
        const physApply = (state.result && state.result.physical_alignment_apply) || null;
        const physical = (state.result && state.result.physical_alignment) || ((state.result && state.result.pipeline_summary) || {}).physical_alignment || null;
        const contract = syncContractOf(state.result) || (((state.result || {}).pipeline_summary || {}).sync_contract) || null;
        if (meta) meta.textContent = contract ? `${syncLabel(contract)} · ${contract.publishable ? '可发布' : '不可发布'}` : verify ? fmt(verify.verified_level) : sync ? fmt(sync.verified_level) : (physApply || apply || physical) ? 'C同步/替换点状态' : '';
        if (box) {
            if (!sync && !apply && !verify && !physApply && !physical && !contract) {
                box.textContent = '暂无同步结果';
            } else {
                const algo = (sync && sync.algo) || {};
                const sample = (sync && sync.sample_replay) || {};
                const pa = physApply || apply || {};
                const vm = (verify && verify.dll_metrics) || {};
                const pm = (verify && verify.python_metrics) || {};
                const cd = (verify && verify.correction_delta) || {};
                const front = ((physical || {}).front || {}).b_stage_mm || {};
                const peak = ((physical || {}).peak || {}).b_stage_mm || {};
                const k = (physical || {}).k_mm_per_point;
                const curve = pulseCurveSanityOf(state.result) || {};
                const guard = fitSafetyGuardOf(state.result);
                const limitedGroups = Array.isArray(curve.limited_groups) ? curve.limited_groups.length : 0;
                const blockReason = syncBlockReasonOf(state.result);
                box.innerHTML = `
                    ${contract ? `<strong class="${syncClass(contract)}">模型同步契约: ${escapeHtml(syncLabel(contract))}</strong><br>
                    发布=${contract.publishable ? 'YES' : 'NO'}；允许同步=${guard.sync_allowed ? 'YES' : 'NO'}；C/Python阈值≤${fmtNum(contract.c_delta_threshold_mm, 1)}mm；运行时输入=${escapeHtml((contract.runtime_inputs || []).join(', '))}；${escapeHtml(contract.final_formula || '')}<br>` : ''}
                    ${curve ? `<strong class="${Number(curve.penalty || 0) ? 'i2-af-bad' : limitedGroups ? 'i2-af-warn' : 'i2-af-ok'}">脉宽曲线限制</strong>: 3000Hz pulse 400-600 swing=${fmtNum(curve.max_swing_mm, 1)}mm / ≤${fmtNum(curve.threshold_mm, 0)}mm${limitedGroups ? `；limited=${limitedGroups}组` : ''}<br>` : ''}
                    ${blockReason ? `<span class="i2-af-bad">限制原因: ${escapeHtml(blockReason)}</span><br>` : ''}
                    ${pa.applied ? `<strong class="${pa.applied ? 'i2-af-ok' : 'i2-af-bad'}">核心C同步: ${pa.changed ? '已写入' : '已一致'}</strong><br>
                    target=${escapeHtml(pa.target_file || '--')}<br>` : ''}
                    ${physical ? `<strong>物理对齐C替换点</strong><br>
                    K=${fmtNum(k, 6)}；POINT_MODE=${escapeHtml((physical || {}).point_macro || '--')}<br>
                    front: I2_PHYS_ALIGN_FRONT_B_S0/S1/S2 = ${escapeHtml(front['0'] ?? '--')}, ${escapeHtml(front['1'] ?? '--')}, ${escapeHtml(front['2'] ?? '--')}<br>
                    peak: I2_PHYS_ALIGN_PEAK_B_S0/S1/S2 = ${escapeHtml(peak['0'] ?? '--')}, ${escapeHtml(peak['1'] ?? '--')}, ${escapeHtml(peak['2'] ?? '--')}<br>
                    函数: i2_tof_algo_physical_align_front_mm / peak_mm；最终距离由 i2_tof_algo_physical_align_mm + POINT_MODE 决定。<br>` : ''}
                    ${apply && !physical ? `<strong class="${apply.applied ? 'i2-af-ok' : 'i2-af-bad'}">目标补偿C同步: ${apply.applied ? (apply.changed ? '已写入' : '已一致') : '未写入'}</strong><br>
                    target=${escapeHtml(apply.target_file || '--')}<br>
                    ${apply.reason ? `reason=${escapeHtml(apply.reason)}<br>` : ''}` : ''}
                    ${verify ? `<strong class="${verify.success && verify.strict_pass && verify.correction_match ? 'i2-af-ok' : verify.success ? 'i2-af-warn' : 'i2-af-bad'}">同步后DLL回放验证: ${verify.success && verify.strict_pass && verify.correction_match ? 'PASS' : verify.success ? 'WARN' : 'FAIL'}</strong><br>
                    DLL最终误差: n=${fmt(vm.count, 0)} MAE=${fmtNum(vm.mae, 2)}mm max=${fmtNum(vm.max_abs, 2)}mm p95=${fmtNum(vm.p95, 2)}mm；目标±${fmtNum(verify.target_mm, 0)}mm<br>
                    C/Python补偿差: n=${fmt(cd.count, 0)} meanAbs=${fmtNum(cd.mean_abs_mm, 3)}mm maxAbs=${fmtNum(cd.max_abs_mm, 3)}mm；阈值≤${fmtNum(cd.pass_threshold_mm, 1)}mm<br>
                    Python拟合误差: MAE=${fmtNum(pm.mae, 2)}mm max=${fmtNum(pm.max_abs, 2)}mm<br>
                    ${verify.error ? `error=${escapeHtml(verify.error)}<br>` : ''}` : ''}
                    <strong>${escapeHtml((sync && sync.input_contract) || '')}</strong><br>
                    ${escapeHtml((sync && sync.firmware_contract) || '')}<br>
                    ${escapeHtml((sync && sync.wrapper_contract) || '')}<br>
                    algo=${escapeHtml(algo.algo_version || '--')} build=${escapeHtml(algo.algo_build_stamp || '--')} abi=${escapeHtml(algo.algo_abi_version || '--')} filter=${escapeHtml(algo.algo_filter_mode ?? '--')}<br>
                    sample #${escapeHtml(sample.db_id || '--')} elapsed=${escapeHtml(sample.elapsed_ms || '--')}ms dll=${escapeHtml(sample.dll_path || '--')}
                `;
            }
        }
        if (!body) return;
        const delta = (sync && sync.field_delta) || {};
        const rows = Object.keys(delta).map(k => {
            const r = delta[k] || {};
            return { key: k, count: r.count, mean: r.mean, max_abs: r.max_abs };
        });
        if (verify) {
            const vm = verify.dll_metrics || {};
            const rm = verify.raw_metrics || {};
            const pm = verify.python_metrics || {};
            const cd = verify.correction_delta || {};
            rows.push({ key: '同步后DLL最终误差', count: vm.count, mean: vm.mean, max_abs: vm.max_abs });
            rows.push({ key: '同步后DLL基线误差', count: rm.count, mean: rm.mean, max_abs: rm.max_abs });
            rows.push({ key: 'Python拟合误差', count: pm.count, mean: pm.mean, max_abs: pm.max_abs });
            rows.push({ key: 'DLL补偿-Python补偿', count: cd.count, mean: cd.mean_abs_mm, max_abs: cd.max_abs_mm });
        }
        if (!rows.length) {
            body.innerHTML = '<tr><td colspan="4" class="i2-af-empty">暂无结果</td></tr>';
            return;
        }
        body.innerHTML = rows.map(r => {
            return `
                <tr>
                    <td>${escapeHtml(r.key)}</td>
                    <td>${fmt(r.count, 0)}</td>
                    <td>${fmtNum(r.mean, 4)}</td>
                    <td class="${errClass(r.max_abs)}">${fmtNum(r.max_abs, 4)}</td>
                </tr>
            `;
        }).join('');
    }


    function renderCoreSyncStatus(res) {
        const src = $('i2-af-core-src');
        const dst = $('i2-af-core-dst');
        const root = $('i2-af-fw-root');
        const status = $('i2-af-core-status');
        if (!res || !res.success) {
            if (status) status.innerHTML = `<span class="i2-af-bad">${escapeHtml((res && res.error) || '读取同步状态失败')}</span>`;
            return;
        }
        if (src) src.textContent = res.source_path || '--';
        if (dst) dst.textContent = res.target_path || '--';
        if (root && !root.value) root.value = res.firmware_root || '';
        if (status) {
            const ok = res.same_hash && res.include_local && !res.include_external;
            const hashText = res.same_hash ? '源码一致' : '源码未同步';
            const includeText = res.include_local && !res.include_external ? 'include本地' : 'include需检查';
            status.innerHTML = `<span class="${ok ? 'i2-af-ok' : 'i2-af-warn'}">${escapeHtml(hashText)} / ${escapeHtml(includeText)}</span>`
                + `；源=${res.source_exists ? '存在' : '缺失'}；目标=${res.target_exists ? '存在' : '缺失'}`;
        }
    }

    async function refreshCoreSyncStatus() {
        try {
            const res = await API.i2Accuracy.coreSyncStatus();
            renderCoreSyncStatus(res);
            return res;
        } catch (err) {
            renderCoreSyncStatus({ success: false, error: err.message || String(err) });
            return null;
        }
    }


    async function pickCoreSyncRoot() {
        const btn = $('i2-af-core-pick-root');
        try {
            if (btn) btn.disabled = true;
            const res = await API.i2Accuracy.coreSyncSelectFirmwareRoot();
            renderCoreSyncStatus(res);
            setStatus(res && res.success ? '已选择固件目录' : `选择失败: ${(res && res.error) || ''}`);
        } catch (err) {
            setStatus(`选择失败: ${err.message || err}`);
        } finally {
            if (btn) btn.disabled = false;
        }
    }

    async function pickCoreSyncTargetFile() {
        const btn = $('i2-af-core-pick-file');
        try {
            if (btn) btn.disabled = true;
            const res = await API.i2Accuracy.coreSyncSelectTargetFile();
            renderCoreSyncStatus(res);
            setStatus(res && res.success ? '已选择目标 C 文件' : `选择失败: ${(res && res.error) || ''}`);
        } catch (err) {
            setStatus(`选择失败: ${err.message || err}`);
        } finally {
            if (btn) btn.disabled = false;
        }
    }

    async function saveCoreSyncRoot() {
        const root = ($('i2-af-fw-root')?.value || '').trim();
        const btn = $('i2-af-core-set-root');
        try {
            if (btn) btn.disabled = true;
            const res = await API.i2Accuracy.coreSyncSetFirmwareRoot(root);
            renderCoreSyncStatus(res);
            setStatus(res.success ? '固件同步路径已保存' : `保存失败: ${res.error || ''}`);
        } catch (err) {
            setStatus(`保存失败: ${err.message || err}`);
        } finally {
            if (btn) btn.disabled = false;
        }
    }

    async function syncCoreToFirmware() {
        const root = ($('i2-af-fw-root')?.value || '').trim();
        const btn = $('i2-af-core-sync');
        try {
            if (btn) btn.disabled = true;
            setStatus('正在同步算法 core 到固件...');
            const res = await API.i2Accuracy.coreSyncToFirmware(root || null);
            renderCoreSyncStatus(res);
            setStatus(res.success && res.same_hash ? '算法 core 已同步到固件' : `同步失败: ${res.error || '状态未一致'}`);
        } catch (err) {
            setStatus(`同步失败: ${err.message || err}`);
        } finally {
            if (btn) btn.disabled = false;
        }
    }

    function renderFeatureAnalysis() {
        const body = $('i2-af-feature-body');
        const meta = $('i2-af-feature-meta');
        if (!body) return;
        const analysis = (state.result && state.result.feature_analysis) || {};
        const groups = analysis.by_stage || [];
        if (meta) meta.textContent = analysis.target || '';
        if (!groups.length) {
            body.innerHTML = '<tr><td colspan="6" class="i2-af-empty">暂无结果</td></tr>';
            return;
        }
        body.innerHTML = groups.map(g => {
            const header = `
                <tr>
                    <td colspan="6" class="i2-af-group-row">${escapeHtml(g.label || g.key || '--')} · n=${fmt(g.count, 0)}</td>
                </tr>
            `;
            const rows = (g.top || g.features || []).slice(0, 10).map(f => `
                <tr>
                    <td>${escapeHtml(g.label || g.key || '--')}</td>
                    <td>${escapeHtml(f.label || f.name || '--')}</td>
                    <td class="${Number(f.corr) >= 0 ? 'i2-af-ok' : 'i2-af-warn'}">${fmtNum(f.corr, 4)}</td>
                    <td>${fmtNum(f.mean, 4)}</td>
                    <td>${fmtNum(f.std, 4)}</td>
                    <td>${escapeHtml(f.expr || f.name || '')}</td>
                </tr>
            `).join('');
            return header + rows;
        }).join('');
    }

    function renderModelCandidates() {
        const body = $('i2-af-model-body');
        const meta = $('i2-af-model-meta');
        if (!body) return;
        const rows = (state.result && state.result.model_candidates) || [];
        const autoRows = autoRunRows(7);
        if (meta) meta.textContent = autoRows ? '先按100%目标排序，再列当前模型内部候选' : (rows.length ? `按测试集 MAE 排序，第一行是当前推荐候选` : '');
        if (!rows.length) {
            body.innerHTML = autoRows || '<tr><td colspan="7" class="i2-af-empty">暂无结果</td></tr>';
            return;
        }
        body.innerHTML = autoRows + rows.map((m, idx) => {
            const all = m.all || {};
            const test = m.test || {};
            const cls = idx === 0 ? 'i2-af-ok' : errClass(test.mae);
            return `
                <tr>
                    <td class="${cls}">${escapeHtml(m.label || m.key || '--')}</td>
                    <td>${fmt(m.feature_count, 0)}</td>
                    <td>${fmtNum(all.mae, 2)}</td>
                    <td class="${errClass(test.mae)}">${fmtNum(test.mae, 2)}</td>
                    <td>${fmtNum(test.p95, 2)}</td>
                    <td>${fmtNum(test.max_abs, 2)}</td>
                    <td>${m.grouped ? '按阶段/分组系数' : '全局系数'} · ${escapeHtml((m.feature_names || []).slice(0, 8).join(', '))}</td>
                </tr>
            `;
        }).join('');
    }

    function renderExportPreview() {
        const box = $('i2-af-export-box');
        const body = $('i2-af-export-body');
        const meta = $('i2-af-export-meta');
        const exp = (state.result && state.result.firmware_export) || null;
        const contract = syncContractOf(state.result) || (exp && exp.sync_contract) || null;
        if (meta) meta.textContent = exp ? `${syncLabel(contract)} · ${fmt(exp.recommended_model)}` : '';
        if (box) {
            if (!exp) {
                box.textContent = '暂无导出预览';
            } else {
                const base = exp.base_formula || {};
                const curve = pulseCurveSanityOf(state.result) || {};
                const guard = fitSafetyGuardOf(state.result);
                const blockReason = syncBlockReasonOf(state.result);
                const limitedGroups = Array.isArray(curve.limited_groups) ? curve.limited_groups.length : 0;
                const globalLine = base.global || {};
                const baseText = base.applied
                    ? `base=${fmtNum(globalLine.offset_mm, 4)} + ${fmtNum(globalLine.slope_mm_per_point, 6)}*raw_point (${escapeHtml(base.mode || '')})`
                    : `base=${escapeHtml(exp.baseline || '--')}`;
                box.innerHTML = `
                    ${contract ? `<strong class="${syncClass(contract)}">${escapeHtml(syncLabel(contract))}</strong><br>
                    发布=${contract.publishable ? 'YES' : 'NO'}；允许同步=${guard.sync_allowed ? 'YES' : 'NO'}；S2=${escapeHtml(contract.s2_policy || '--')}；最终=${escapeHtml(contract.final_formula || '--')}<br>` : ''}
                    <strong class="${Number(curve.penalty || 0) ? 'i2-af-bad' : limitedGroups ? 'i2-af-warn' : 'i2-af-ok'}">pulse曲线</strong>: 3000Hz pulse 400-600 swing=${fmtNum(curve.max_swing_mm, 1)}mm / ≤${fmtNum(curve.threshold_mm, 0)}mm${limitedGroups ? `；limited=${limitedGroups}组` : ''}<br>
                    ${blockReason ? `<span class="i2-af-bad">限制原因: ${escapeHtml(blockReason)}</span><br>` : ''}
                    <strong>${escapeHtml(exp.c_runtime_shape || '')}</strong><br>
                    ${baseText} · model=${escapeHtml(exp.recommended_model || '--')}<br>
                    feature_order=${escapeHtml((exp.feature_order || []).join(', '))}<br>
                    ${(exp.notes || []).map(n => escapeHtml(n)).join('<br>')}
                    ${exp.c_code ? `<pre style="white-space:pre-wrap;margin-top:8px;max-height:220px;overflow:auto;">${escapeHtml(exp.c_code)}</pre>` : ''}
                `;
            }
        }
        if (!body) return;
        const groups = (exp && exp.groups) || [];
        if (!groups.length) {
            body.innerHTML = '<tr><td colspan="4" class="i2-af-empty">暂无结果</td></tr>';
            return;
        }
        body.innerHTML = groups.map(g => {
            const terms = g.terms || [];
            return terms.map(t => `
                <tr>
                    <td>${escapeHtml(g.label || g.key || '--')}</td>
                    <td>${escapeHtml(g.source || '--')}</td>
                    <td>${escapeHtml(t.name || '--')}</td>
                    <td>${fmtNum(t.coef, 8)}</td>
                </tr>
            `).join('');
        }).join('');
    }

    function recordStageOf(rec) {
        const vals = [
            rec?.request_stage,
            rec?.force_stage,
            rec?.aaee_force_stage,
            rec?.runtime_stage,
            rec?.stage,
            rec?.fw_stage
        ];
        for (const v of vals) {
            const n = Number(v);
            if (Number.isFinite(n) && n >= 0 && n <= 2) return Math.round(n);
        }
        return null;
    }

    function stageLabelOf(rec) {
        const st = recordStageOf(rec);
        return st === null ? 'S?' : `S${st}`;
    }

    function stageTraceText(rec) {
        const req = recordStageOf({ request_stage: rec?.request_stage, force_stage: rec?.force_stage, aaee_force_stage: rec?.aaee_force_stage });
        const run = recordStageOf({ runtime_stage: rec?.runtime_stage });
        const fw = recordStageOf({ stage: rec?.fw_stage ?? rec?.stage });
        const path = rec?.algo_path ? ` / ${rec.algo_path}` : '';
        return `分析${stageLabelOf(rec)} / 请求${req === null ? '--' : `S${req}`} / DLL${run === null ? '--' : `S${run}`} / 设备${fw === null ? '--' : `S${fw}`}${path}`;
    }

    function chartGroupKey(rec, mode) {
        const stage = stageLabelOf(rec);
        const refl = rec.reflectance !== null && rec.reflectance !== undefined && rec.reflectance !== '' ? `${rec.reflectance}靶` : '未知靶';
        const trueMm = Number(rec.true_mm);
        const freq = Number(rec.freq_raw);
        const pulse = Number(rec.pulse_width);
        const peak = Number(rec.peak_index ?? rec.peak_pos);
        const front = Number(rec.front_x10) / 10.0;
        const signal = Number(rec.signal_norm100);
        const noise = Number(rec.noise_max ?? rec.noise_med);
        const acc = Number(rec.add_num_wave ?? rec.actual_seg_count);
        if (mode === 'reflectance') return refl;
        if (mode === 'stage_reflectance') return `${stage}/${refl}`;
        if (mode === 'distance') {
            if (!Number.isFinite(trueMm)) return '距离?';
            const b = Math.floor(Math.max(0, trueMm) / 10000) * 10;
            return `${b}-${b + 10}m`;
        }
        if (mode === 'freq') {
            if (!Number.isFinite(freq) || freq <= 0) return 'freq?';
            if (freq < 3000) return '2k';
            if (freq < 10000) return '3-10k';
            return '>=10k';
        }
        if (mode === 'freq_fine') {
            if (!Number.isFinite(freq) || freq <= 0) return 'freq?';
            const start = Math.floor(freq / 500) * 500;
            return `${start}-${start + 499}`;
        }
        if (mode === 'pulse') {
            if (!Number.isFinite(pulse) || pulse <= 0) return 'pulse?';
            const start = Math.floor(pulse / 100) * 100;
            return `${start}-${start + 99}`;
        }
        if (mode === 'signal') {
            if (!Number.isFinite(signal)) return 'signal?';
            const start = Math.floor(signal / 100) * 100;
            return `${start}-${start + 99}`;
        }
        if (mode === 'noise') {
            if (!Number.isFinite(noise)) return 'noise?';
            const start = Math.floor(noise / 100) * 100;
            return `${start}-${start + 99}`;
        }
        if (mode === 'peak') {
            if (!Number.isFinite(peak)) return 'peak?';
            const start = Math.floor(peak / 100) * 100;
            return `${start}-${start + 99}`;
        }
        if (mode === 'front') {
            if (!Number.isFinite(front)) return 'front?';
            const start = Math.floor(front / 100) * 100;
            return `${start}-${start + 99}`;
        }
        if (mode === 'acc') {
            if (!Number.isFinite(acc)) return 'acc?';
            const start = Math.floor(acc / 100) * 100;
            return `${start}-${start + 99}`;
        }
        if (mode === 'split') return rec.split === 'train' ? '训练集' : '验证集';
        return stage;
    }

    function errorChartAxisMode() {
        return $('i2-af-error-x')?.value || 'true_mm';
    }

    function errorChartAxisLabel(mode) {
        const key = String(mode || 'true_mm');
        if (key === 'base_mm') return 'base_mm';
        if (key === 'freq_raw') return 'freq_raw';
        if (key === 'freq_delta_5000') return 'freq_raw - 5000';
        if (key === 'pulse_width') return 'pulse_width';
        if (key === 'raw_point') return 'raw_point';
        if (key === 'front_point') return 'front_x10 / 10';
        if (key === 'peak_index') return 'peak_index';
        if (key === 'peak_val') return 'peak_val';
        if (key === 'signal_norm100') return 'signal_norm100';
        if (key === 'noise') return 'noise';
        if (key === 'add_num_wave') return 'add_num_wave';
        return 'true_mm';
    }

    function errorChartAxisValue(rec, mode) {
        const key = String(mode || 'true_mm');
        if (key === 'base_mm') return firstFinite(rec && rec.base_mm, rec && rec.algo_mm, rec && rec.dll_uncal_mm);
        if (key === 'freq_raw') return firstFinite(rec && rec.freq_raw);
        if (key === 'freq_delta_5000') {
            const freq = firstFinite(rec && rec.freq_raw);
            return Number.isFinite(freq) ? freq - 5000 : null;
        }
        if (key === 'pulse_width') return firstFinite(rec && rec.pulse_width);
        if (key === 'raw_point') return firstFinite(rec && rec.raw_point);
        if (key === 'front_point') {
            const frontX10 = firstFinite(rec && rec.front_x10);
            return Number.isFinite(frontX10) ? frontX10 / 10.0 : null;
        }
        if (key === 'peak_index') return firstFinite(rec && rec.peak_index, rec && rec.peak_pos);
        if (key === 'peak_val') return firstFinite(rec && rec.peak_val);
        if (key === 'signal_norm100') return firstFinite(rec && rec.signal_norm100, rec && rec.signal_margin);
        if (key === 'noise') return firstFinite(rec && rec.noise_max, rec && rec.noise_med);
        if (key === 'add_num_wave') return firstFinite(rec && rec.add_num_wave, rec && rec.actual_seg_count);
        return firstFinite(rec && rec.true_mm);
    }

    function errorChartAxisTickLabel(mode, value) {
        const key = String(mode || 'true_mm');
        const n = Number(value);
        if (!Number.isFinite(n)) return '--';
        if (key === 'true_mm' || key === 'base_mm') {
            return `${fmtNum(n / 1000.0, Math.abs(n) >= 10000 ? 0 : 1)}m`;
        }
        if (key === 'freq_delta_5000') {
            return fmtNum(n, Math.abs(n) >= 1000 ? 0 : 1);
        }
        if (key === 'freq_raw' || key === 'pulse_width' || key === 'raw_point' || key === 'peak_index' || key === 'peak_val' || key === 'signal_norm100' || key === 'noise' || key === 'add_num_wave' || key === 'front_point') {
            return fmtNum(n, Math.abs(n) >= 1000 ? 0 : 1);
        }
        return fmtNum(n, 0);
    }

    function firstFinite(...values) {
        for (const value of values) {
            if (value === null || value === undefined || value === '') continue;
            const n = Number(value);
            if (Number.isFinite(n)) return n;
        }
        return null;
    }

    function errorFromDistance(rec, ...distanceKeys) {
        const trueMm = Number(rec && rec.true_mm);
        if (!Number.isFinite(trueMm)) return null;
        for (const key of distanceKeys) {
            if (!rec || rec[key] === null || rec[key] === undefined || rec[key] === '') continue;
            const dist = Number(rec && rec[key]);
            if (Number.isFinite(dist)) return dist - trueMm;
        }
        return null;
    }

    function firmwareErrorOf(rec) {
        return firstFinite(
            rec && rec.firmware_error_mm,
            errorFromDistance(rec, 'firmware_mm', 'distance_mm', 'uncal_distance_mm'),
            rec && rec.raw_error_mm
        );
    }

    function baseErrorOf(rec) {
        return firstFinite(
            rec && rec.base_error_mm,
            rec && rec.raw_error_mm,
            errorFromDistance(rec, 'base_mm', 'algo_mm')
        );
    }

    function fitErrorOf(rec) {
        return firstFinite(rec && rec.fit_error_mm, errorFromDistance(rec, 'fit_mm', 'target_comp_mm'));
    }

    function nnErrorOf(rec) {
        const modelFamily = String(((state.result || {}).formula || {}).model_family || (state.result || {}).model_preset || '').toLowerCase();
        return firstFinite(
            rec && rec.nn_error_mm,
            rec && rec.nn_fit_error_mm,
            modelFamily.includes('nn') ? fitErrorOf(rec) : null
        );
    }

    function validationErrorOf(rec) {
        if (!rec) return null;
        const validationOnly = Boolean((state.result || {}).validation_only);
        const isValidation = validationOnly || rec.validation_set || rec.target_comp_source === 'validation' || rec.split === 'external';
        return isValidation ? fitErrorOf(rec) : null;
    }

    function currentErrorView() {
        return $('i2-af-error-view')?.value || 'flow_compare';
    }

    function hasValidationRecords(records) {
        return (records || []).some(r => Number.isFinite(validationErrorOf(r)));
    }

    function hasNnRecords(records) {
        return (records || []).some(r => Number.isFinite(nnErrorOf(r)));
    }

    function flowSeriesKeys(records, view = currentErrorView()) {
        if (view !== 'flow_compare') return [view];
        const keys = ['raw', 'base', 'fit'];
        if (hasNnRecords(records)) keys.push('nn');
        if (hasValidationRecords(records)) keys.push('validation');
        return keys;
    }

    function baseFormulaText() {
        const base = (state.result && state.result.base_formula) || {};
        if (base.applied) {
            if (base.slope_locked || base.shared_k) {
                return `base_mm = b_stage_mm + ${physKText(base)} * raw_point; b_stage_mm = mean(true_mm - ${physKText(base)} * raw_point)`;
            }
            return base.formula || 'base_mm = offset[group] + slope[group] * raw_point';
        }
        return 'base_mm = selected baseline; stage_point_linear uses fixed K + per-stage b';
    }

    function fitFormulaText() {
        const formula = ((state.result || {}).formula) || {};
        return formula.correction_template || 'correction_mm = model(selected_features)';
    }

    function textFromHtml(html) {
        return String(html || '').replace(/<br\s*\/?>/gi, '\n').replace(/<[^>]+>/g, '').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&').trim();
    }

    function physicalFormulaHtmlForErrorChart() {
        const physical = (state.result && state.result.physical_alignment) || ((state.result && state.result.pipeline_summary) || {}).physical_alignment || null;
        const base = (state.result && state.result.base_formula) || {};
        if (physical) {
            const fb = ((physical.front || {}).b_stage_mm) || {};
            const pb = ((physical.peak || {}).b_stage_mm) || {};
            const k = physical.k_mm_per_point || physKText(base);
            return [
                `<strong>front</strong>`,
                stageFormulaLines(k, fb, 'front_x10 / 10', 'front'),
                `<strong>peak</strong>`,
                stageFormulaLines(k, pb, 'peak_x10 / 10', 'peak'),
                `<div>final cal_dist: ${escapeHtml(physical.point_macro || physical.point_mode || '--')}</div>`,
            ].join('');
        }
        const pointMode = String(base.physical_point_mode || base.point_mode || (state.result || {}).physical_point || $('i2-af-physical-point')?.value || 'front');
        const rawExpr = pointMode === 'peak' ? 'peak_x10 / 10' : pointMode === 'pickoff' ? 'pickoff_x10 / 10' : 'front_x10 / 10';
        return stageFormulaLines(physKText(base), baseFormulaStageB(base), rawExpr, pointMode);
    }

    function pipelineStepMetric(key) {
        const steps = (((state.result || {}).pipeline_summary || {}).steps) || [];
        const aliases = { base: 'physical_align', fit: 'residual_fit' };
        const wanted = aliases[key] || key;
        const step = steps.find(s => s.key === wanted || s.key === key) || null;
        return step ? step.metrics : null;
    }

    function selectedFlowStep(view = currentErrorView()) {
        if (view === 'flow_compare') return 'all';
        return view || 'all';
    }

    function flowStepDefs() {
        const featureText = fmt(((state.result || {}).selected_features || []).join(', '), '') || selectedFeatures().join(', ') || '当前勾选特征';
        const groupText = fmt(((state.result || {}).analysis_group_mode || (state.result || {}).group_mode || $('i2-af-group')?.value), '--');
        return {
            raw: {
                key: 'raw',
                title: '1 历史固件对照',
                input: 'firmware_mm / distance_mm, true_mm',
                formula: 'firmware_error_mm = firmware_mm - true_mm',
                output: 'firmware_mm, firmware_error_mm',
                color: '#ff7d7d',
                value: firmwareErrorOf,
                marker: 'circle',
            },
            base: {
                key: 'base',
                title: '2 物理对齐',
                input: `front_x10/peak_x10, stage, group=${groupText}, true_mm`,
                formula: 'base_mm = b_stage + K * raw_point；base_error_mm = base_mm - true_mm',
                output: 'base_mm, base_error_mm',
                color: '#ffd166',
                value: baseErrorOf,
                marker: 'diamond',
            },
            fit: {
                key: 'fit',
                title: '3 参数拟合',
                input: `base_mm + features(${featureText}), true_mm`,
                formula: 'correction_mm = model(features); fit_mm = base_mm + correction_mm; fit_error_mm = fit_mm - true_mm',
                output: 'fit_mm, fit_error_mm',
                color: '#4cc9f0',
                value: fitErrorOf,
                marker: 'square',
            },
            nn: {
                key: 'nn',
                title: '3b 神经网络',
                input: `base_mm + features(${featureText}), true_mm`,
                formula: 'nn_correction_mm = MLP(features); nn_fit_mm = base_mm + nn_correction_mm; nn_error_mm = nn_fit_mm - true_mm',
                output: 'nn_fit_mm, nn_error_mm',
                color: '#b388ff',
                value: nnErrorOf,
                marker: 'triangle',
            },
            validation: {
                key: 'validation',
                title: '4 带入验证',
                input: '冻结后的 base/correction 公式 + 验证样本 true_mm',
                formula: 'validated_mm = frozen_formula(inputs); validation_error_mm = validated_mm - true_mm',
                output: 'fit_mm, fit_error_mm, validation_set=true',
                color: '#68e6a4',
                value: validationErrorOf,
                marker: 'triangle',
            },
        };
    }

    function buildFormulaModalHtml(key, defs) {
        const pipe = (state.result && state.result.pipeline_summary) || {};
        const alignment = pipe.current_formula_alignment || pipe.core_physical_alignment || (state.result && state.result.physical_alignment) || {};
        const core = pipe.core_physical_alignment || {};
        
        const frontB = (alignment.front && alignment.front.b_stage_mm) || (core.front && core.front.b_stage_mm) || {};
        const peakB = (alignment.peak && alignment.peak.b_stage_mm) || (core.peak && core.peak.b_stage_mm) || {};
        const k = alignment.k_mm_per_point || core.k_mm_per_point || 2143.447740;
        const pointMode = alignment.point_macro || core.point_macro || 'I2_PHYS_ALIGN_POINT_FRONT';
        
        const featureText = fmt(((state.result || {}).selected_features || []).join(', '), '') || selectedFeatures().join(', ') || '当前勾选特征';
        const groupText = fmt(((state.result || {}).analysis_group_mode || (state.result || {}).group_mode || $('i2-af-group')?.value), '--');
        const d = defs[key] || defs.fit;
        
        let html = '';
        
        if (key === 'all') {
            // Card 1: 历史固件对照
            html += `
                <div class="i2-af-formula-card" style="border-left: 4px solid #ff7d7d;">
                    <h4>0 历史固件/数据库距离对照</h4>
                    <p style="margin:4px 0;"><strong>输入</strong>: <code class="i2-af-formula-code">firmware_mm / distance_mm, true_mm</code></p>
                    <p style="margin:4px 0;"><strong>公式</strong>: <code class="i2-af-formula-code">firmware_error_mm = firmware_mm - true_mm</code></p>
                    <p style="font-size:11px;color:rgba(255,255,255,.5);margin:4px 0 0 0;">* 只做对照；目标补偿训练默认使用 DLL uncal 物理base，不使用已补偿 cal 距离。</p>
                </div>
            `;
            
            // Card 2: 物理对齐
            html += buildPhysicalCardHtml(k, frontB, peakB, pointMode);
            
            // Card 3: 残差拟合
            html += buildTargetCompCardHtml(featureText, groupText);
            
            return html;
        }
        
        if (key === 'raw') {
            html += `
                <div class="i2-af-formula-card" style="border-left: 4px solid #ff7d7d;height:100%;">
                    <h4>0 历史固件/数据库距离对照</h4>
                    <p style="margin:8px 0;"><strong>输入</strong>: <code class="i2-af-formula-code">firmware_mm / distance_mm, true_mm</code></p>
                    <p style="margin:8px 0;"><strong>误差公式</strong>: <code class="i2-af-formula-code">firmware_error_mm = firmware_mm - true_mm</code></p>
                    <p style="font-size:12px;color:rgba(255,255,255,.5);margin:16px 0 0 0;">这是历史固件输出对照，不作为目标补偿训练基准。</p>
                </div>
            `;
            return html;
        }
        
        if (key === 'base') {
            return buildPhysicalCardHtml(k, frontB, peakB, pointMode);
        }
        
        if (key === 'fit' || key === 'nn' || key === 'validation') {
            return buildTargetCompCardHtml(featureText, groupText, key);
        }
        
        return `<div>暂无该步骤详情</div>`;
    }

    function buildPhysicalCardHtml(k, frontB, peakB, pointMode) {
        return `
            <div class="i2-af-formula-card" style="border-left: 4px solid #ffd166;">
                <h4>1 物理对齐 (共享K，S0/S1/S2只分阶段求b)</h4>
                <p style="margin:5px 0;"><strong>共享斜率 K</strong>: <code class="i2-af-formula-code">${k.toFixed(6)} mm/point</code> (C宏: <code class="i2-af-formula-code">I2_PHYS_ALIGN_K_X1000000 = ${Math.round(k*1000000)}LL</code>)</p>
                <p style="margin:5px 0;"><strong>C 最终输出选择宏 (POINT_MODE)</strong>: <code class="i2-af-formula-code">${pointMode}</code></p>
                
                <table class="i2-af-formula-table">
                    <thead>
                        <tr>
                            <th style="width:12%">阶段 (Stage)</th>
                            <th style="width:38%">前沿 (Front) 最终物理距离公式</th>
                            <th style="width:12%">前沿 b 宏值</th>
                            <th style="width:38%">峰值 (Peak) 最终物理距离公式</th>
                            <th style="width:12%">峰值 b 宏值</th>
                        </tr>
                    </thead>
                    <tbody>
                        <tr>
                            <td><strong>S0</strong> (近点)</td>
                            <td><code class="i2-af-formula-code">distance_mm = ${k.toFixed(6)} * (front_x10/10) ${fmtBOffset(frontB['0'])}</code></td>
                            <td><code class="i2-af-formula-code">${frontB['0'] ?? '--'}</code></td>
                            <td><code class="i2-af-formula-code">distance_mm = ${k.toFixed(6)} * (peak_x10/10) ${fmtBOffset(peakB['0'])}</code></td>
                            <td><code class="i2-af-formula-code">${peakB['0'] ?? '--'}</code></td>
                        </tr>
                        <tr>
                            <td><strong>S1</strong> (中点)</td>
                            <td><code class="i2-af-formula-code">distance_mm = ${k.toFixed(6)} * (front_x10/10) ${fmtBOffset(frontB['1'])}</code></td>
                            <td><code class="i2-af-formula-code">${frontB['1'] ?? '--'}</code></td>
                            <td><code class="i2-af-formula-code">distance_mm = ${k.toFixed(6)} * (peak_x10/10) ${fmtBOffset(peakB['1'])}</code></td>
                            <td><code class="i2-af-formula-code">${peakB['1'] ?? '--'}</code></td>
                        </tr>
                        <tr>
                            <td><strong>S2</strong> (远点)</td>
                            <td><code class="i2-af-formula-code">distance_mm = ${k.toFixed(6)} * (front_x10/10) ${fmtBOffset(frontB['2'])}</code></td>
                            <td><code class="i2-af-formula-code">${frontB['2'] ?? '--'}</code></td>
                            <td><code class="i2-af-formula-code">distance_mm = ${k.toFixed(6)} * (peak_x10/10) ${fmtBOffset(peakB['2'])}</code></td>
                            <td><code class="i2-af-formula-code">${peakB['2'] ?? '--'}</code></td>
                        </tr>
                    </tbody>
                </table>
                <p style="margin-top: 8px; font-size: 11px; color: rgba(255,255,255,.5);">* 固件/回放中前沿和峰值双物理测距同时输出(分别通过 front_dist / peak_dist)，主测距 cal_dist_mm 由 POINT_MODE 宏控制切换。</p>
            </div>
        `;
    }

    function buildTargetCompCardHtml(featureText, groupText, key = 'fit') {
        const formula = ((state.result || {}).formula) || {};
        const groups = (state.result && state.result.groups) || [];
        const candidates = (state.result && state.result.model_candidates) || [];
        const bestPreset = candidates.length ? candidates[0].label : '无';
        const isNn = key === 'nn';
        const isVal = key === 'validation';
        
        let html = `
            <div class="i2-af-formula-card" style="border-left: 4px solid #4cc9f0;">
                <h4>2 残差补偿 / 目标拟合 (当前模式: ${isNn ? 'MLP神经网络' : isVal ? '冻结验证' : '线性/多项式拟合'})</h4>
                <p style="margin:4px 0;"><strong>输入特征</strong>: <code class="i2-af-formula-code">${featureText}</code></p>
                <p style="margin:4px 0;"><strong>拟合分组</strong>: <code class="i2-af-formula-code">${groupText}</code></p>
                <p style="margin:4px 0;"><strong>理论残差</strong>: <code class="i2-af-formula-code">residual_mm = true_mm - base_mm</code>；<strong>补偿后输出</strong>: <code class="i2-af-formula-code">fit_mm = base_mm + correction_mm</code></p>
        `;
        
        if (isNn) {
            html += `
                <p style="margin:8px 0;"><strong>神经网络拟合公式</strong>: <code class="i2-af-formula-code">correction_mm = MLP_Neural_Network(freq, pulse)</code></p>
                <p style="font-size:11px;color:rgba(255,255,255,.5);">神经网络模型直接由 DLL 进行权重矩阵前向计算；当前模型推荐拟合器: <code class="i2-af-formula-code">${escapeHtml(bestPreset)}</code></p>
            `;
        } else if (groups.length) {
            html += groups.map(g => {
                const terms = Array.isArray(g.terms) ? g.terms : [];
                return `
                    <div style="margin-top: 10px; font-weight: bold; color: rgba(255,255,255,.85); font-size:12px;">【${escapeHtml(g.label)}】(样本点数 n=${g.count}) correction_mm = </div>
                    <table class="i2-af-formula-table" style="margin-bottom:12px;">
                        <thead>
                            <tr>
                                <th style="width: 25%">特征参数 (Feature)</th>
                                <th style="width: 25%">拟合系数 (Coefficient)</th>
                                <th>C编译替换表达式 (C-Compiled Expression)</th>
                            </tr>
                        </thead>
                        <tbody>
                            ${terms.map(t => `
                                <tr>
                                    <td><strong>${escapeHtml(t.label)}</strong></td>
                                    <td><code class="i2-af-formula-code">${Number(t.coef).toFixed(6)}</code></td>
                                    <td><code class="i2-af-formula-code">${escapeHtml(t.expr)}</code></td>
                                </tr>
                            `).join('')}
                        </tbody>
                    </table>
                `;
            }).join('');
        } else {
            html += `<p style="margin:8px 0;">当前基准模型下无拟合策略或暂未完成拟合。请点击【回放拟合】计算补偿参数表。</p>`;
        }
        html += `</div>`;
        return html;
    }

    function fmtBOffset(val) {
        const n = Number(val);
        if (!Number.isFinite(n)) return '+ b_stage';
        return n >= 0 ? `+ ${n}` : `- ${Math.abs(n)}`;
    }

    function setFormulaModal(title, html) {
        const modal = $('i2-af-formula-modal');
        const titleEl = $('i2-af-formula-modal-title');
        const body = $('i2-af-formula-modal-body');
        if (titleEl) titleEl.textContent = title || '公式详情';
        if (body) body.innerHTML = html || '--';
        if (modal) modal.classList.add('active');
    }

    function renderFlowSummary(records) {
        const root = $('i2-af-flow-summary');
        const defs = flowStepDefs();
        const view = currentErrorView();
        const active = selectedFlowStep(view);
        const keys = ['raw', 'base', 'fit'];
        if (hasNnRecords(records)) keys.push('nn');
        if (hasValidationRecords(records)) keys.push('validation');
        if (root) {
            root.innerHTML = keys.map(key => {
                const d = defs[key];
                const m = pipelineStepMetric(key) || flowMetrics(records || [], d.value);
                const isActive = active === 'all' || active === key;
                return `
                    <div class="i2-af-flow-step ${isActive ? 'active' : ''}" data-flow-step="${escapeHtml(key)}" style="border-color:${isActive ? d.color : 'rgba(255,255,255,.08)'}">
                        <strong>${escapeHtml(d.title)}</strong>
                        <code>${escapeHtml(d.output || d.formula || '')}</code>
                        <em>n=${fmt((m || {}).count, 0)} MAE=${fmtNum((m || {}).mae, 2)} max=${fmtNum((m || {}).max_abs ?? (m || {}).maxAbs, 2)}</em>
                    </div>
                `;
            }).join('');
            bindFlowSummary();
        }
        const detailKey = active === 'all' ? 'base' : active;
        const detail = defs[detailKey] || defs.fit;
        const compactEl = $('i2-af-flow-formula-compact-text');
        const expandBtn = $('i2-af-formula-expand');
        const formulaText = buildFormulaModalHtml(detailKey, defs);
        const titleText = active === 'all' ? '全流程算法参数详情' : `${detail.title || detailKey}·详细公式参数`;
        if (compactEl) {
            if (active === 'all') {
                compactEl.textContent = '【全流程模式】已加载：原始固件基准 ➔ 物理分段K/b对齐 ➔ 残差特征补偿 ➔ 固件同步。点击右侧查看';
            } else if (detailKey === 'base') {
                const pipe = (state.result && state.result.pipeline_summary) || {};
                const ali = pipe.current_formula_alignment || pipe.core_physical_alignment || {};
                const fb = (ali.front || {}).b_stage_mm || {};
                compactEl.innerHTML = `<strong>物理对齐</strong>: distance = ${ali.k_mm_per_point ? ali.k_mm_per_point.toFixed(6) : '2143.447740'} * (pt/10) + b_stage (S0=${fb['0'] ?? '--'} S1=${fb['1'] ?? '--'} S2=${fb['2'] ?? '--'})`;
            } else {
                compactEl.textContent = `公式: ${detail.formula ? textFromHtml(detail.formula.split('；')[0]) : '--'}`;
            }
        }
        if (expandBtn) {
            expandBtn.onclick = () => setFormulaModal(titleText, formulaText);
        }
        const inputEl = $('i2-af-flow-input');
        const formulaEl = $('i2-af-flow-formula');
        const outputEl = $('i2-af-flow-output');
        if (inputEl) inputEl.textContent = active === 'all' ? 'firmware/base/fit/validation 全流程输入' : detail.input;
        if (formulaEl) {
            formulaEl.textContent = formulaText;
        }
        if (outputEl) {
            const available = records ? (records || []).filter(r => Number.isFinite(detail.value(r))).length : 0;
            outputEl.textContent = active === 'all' ? 'raw_error_mm / base_error_mm / fit_error_mm / validation_error_mm' : `${detail.output}; n=${available}`;
        }
    }

    function flowMetrics(records, valueFn) {
        const vals = (records || []).map(valueFn).filter(Number.isFinite);
        if (!vals.length) return { count: 0, mae: null, p95: null, maxAbs: null };
        const absVals = vals.map(v => Math.abs(v)).sort((a, b) => a - b);
        const mae = absVals.reduce((sum, v) => sum + v, 0) / absVals.length;
        const p95 = absVals[Math.min(absVals.length - 1, Math.floor((absVals.length - 1) * 0.95))];
        return { count: vals.length, mae, p95, maxAbs: absVals[absVals.length - 1] };
    }

    function drawFlowPoint(ctx, x, y, color, marker, alpha = 0.9) {
        ctx.save();
        ctx.globalAlpha = alpha;
        ctx.fillStyle = color;
        ctx.strokeStyle = color;
        if (marker === 'circle') {
            ctx.beginPath(); ctx.arc(x, y, 3.8, 0, Math.PI * 2); ctx.stroke();
        } else if (marker === 'diamond') {
            ctx.beginPath();
            ctx.moveTo(x, y - 4);
            ctx.lineTo(x + 4, y);
            ctx.lineTo(x, y + 4);
            ctx.lineTo(x - 4, y);
            ctx.closePath();
            ctx.fill();
        } else if (marker === 'triangle') {
            ctx.beginPath();
            ctx.moveTo(x, y - 4);
            ctx.lineTo(x + 4, y + 3);
            ctx.lineTo(x - 4, y + 3);
            ctx.closePath();
            ctx.fill();
        } else {
            ctx.fillRect(x - 3, y - 3, 6, 6);
        }
        ctx.restore();
    }

    function allErrorChartRecords() {
        return ((state.result && state.result.plot_records) || (state.result && state.result.records) || [])
            .filter(r => Number.isFinite(Number(r.true_mm)) && (
                Number.isFinite(firmwareErrorOf(r)) ||
                Number.isFinite(baseErrorOf(r)) ||
                Number.isFinite(fitErrorOf(r)) ||
                Number.isFinite(nnErrorOf(r)) ||
                Number.isFinite(validationErrorOf(r))
            ));
    }

    function renderErrorChart() {
        const canvas = $('i2-af-error-chart');
        const meta = $('i2-af-error-meta');
        if (!canvas) return;
        const allRecords = allErrorChartRecords();
        renderFlowSummary(allRecords);
        const rect = canvas.getBoundingClientRect();
        const dpr = window.devicePixelRatio || 1;
        const w = Math.max(420, Math.round(rect.width || 640));
        const h = Math.max(320, Math.round(rect.height || 360));
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
        const ctx = canvas.getContext('2d');
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, w, h);
        ctx.fillStyle = 'rgba(0,0,0,.18)';
        ctx.fillRect(0, 0, w, h);
        if (!allRecords.length) {
            state.errorChartLegendHits = [];
            if (meta) meta.textContent = '';
            ctx.fillStyle = 'rgba(255,255,255,.62)';
            ctx.fillText('暂无误差数据', 20, 28);
            return;
        }

        const stageFilter = $('i2-af-error-stage-filter')?.value || 'all';
        let activeRecords = allRecords;
        if (stageFilter !== 'all') {
            const stNum = Number(stageFilter.replace('S', ''));
            activeRecords = allRecords.filter(r => recordStageOf(r) === stNum);
        }

        const mode = $('i2-af-error-group')?.value || 'stage';
        const xMode = errorChartAxisMode();
        const colors = ['#4cc9f0', '#68e6a4', '#ffd166', '#ff7d7d', '#b388ff', '#f78c6b', '#80cbc4', '#c3e88d'];
        const groups = uniq(activeRecords.map(r => chartGroupKey(r, mode)));
        if (state.errorChartFilterKey && !groups.includes(state.errorChartFilterKey)) {
            state.errorChartFilterKey = null;
        }
        const filterKey = state.errorChartFilterKey;
        const records = (filterKey ? activeRecords.filter(r => chartGroupKey(r, mode) === filterKey) : activeRecords)
            .filter(r => Number.isFinite(errorChartAxisValue(r, xMode)));
        if (!records.length) {
            state.errorChartLegendHits = [];
            if (meta) meta.textContent = `n=0 / ${activeRecords.length} group=${filterKey || '--'} x=${errorChartAxisLabel(xMode)} step=${currentErrorView()}`;
            ctx.fillStyle = 'rgba(255,255,255,.62)';
            ctx.fillText('当前图例筛选无数据', 20, 28);
            return;
        }
        const colorOf = key => colors[Math.max(0, groups.indexOf(key)) % colors.length];
        const xs = records.map(r => Number(errorChartAxisValue(r, xMode)));
        const view = currentErrorView();
        const defs = flowStepDefs();
        const seriesKeys = flowSeriesKeys(records, view);
        const series = seriesKeys.map(k => defs[k]).filter(Boolean);
        renderFlowSummary(records);
        const allYs = [];
        records.forEach(r => {
            series.forEach(s => {
                const val = s.value(r);
                if (Number.isFinite(val)) allYs.push(val);
            });
        });
        const target = Math.abs(parseNum('i2-af-target', 500) || 500);
        let xMin = Math.min(...xs), xMax = Math.max(...xs);
        let yAbs = Math.max(target, ...allYs.map(v => Math.abs(v)).filter(Number.isFinite));
        if (view !== 'flow_compare') yAbs = Math.min(Math.max(target, yAbs), Math.max(target * 1.8, target + 180));
        if (!Number.isFinite(xMin) || !Number.isFinite(xMax) || xMax <= xMin) {
            xMin = 0; xMax = Math.max(1, xMax || 1);
        }
        yAbs = Math.max(1, Math.ceil(yAbs / 100) * 100);
        const padL = 58, padR = 18, padT = 24, padB = 38;
        const plotW = Math.max(1, w - padL - padR);
        const plotH = Math.max(1, h - padT - padB);
        const xOf = x => padL + (Number(x) - xMin) / Math.max(1, xMax - xMin) * plotW;
        const yOf = y => padT + (1 - (Number(y) + yAbs) / (2 * yAbs)) * plotH;
        ctx.font = '11px sans-serif';
        ctx.lineWidth = 1;
        ctx.strokeStyle = 'rgba(255,255,255,.12)';
        ctx.fillStyle = 'rgba(255,255,255,.62)';
        ctx.textAlign = 'right';
        ctx.textBaseline = 'middle';
        [-target, 0, target].forEach(v => {
            if (Math.abs(v) > yAbs) return;
            const y = yOf(v);
            ctx.strokeStyle = v === 0 ? 'rgba(255,255,255,.28)' : 'rgba(255,209,102,.38)';
            ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(w - padR, y); ctx.stroke();
            ctx.fillText(`${v > 0 ? '+' : ''}${Math.round(v)}`, padL - 6, y);
        });
        const refLine = xMode === 'freq_delta_5000' ? 0 : (xMode === 'freq_raw' ? 5000 : null);
        if (Number.isFinite(refLine) && refLine >= xMin && refLine <= xMax) {
            const x = xOf(refLine);
            ctx.strokeStyle = 'rgba(255,209,102,.38)';
            ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, padT + plotH); ctx.stroke();
        }
        for (let i = 0; i <= 4; i++) {
            const x = padL + plotW * i / 4;
            const val = xMin + (xMax - xMin) * i / 4;
            ctx.strokeStyle = 'rgba(255,255,255,.08)';
            ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, padT + plotH); ctx.stroke();
            ctx.fillStyle = 'rgba(255,255,255,.62)';
            ctx.textAlign = 'center';
            ctx.textBaseline = 'top';
            ctx.fillText(errorChartAxisTickLabel(xMode, val), x, padT + plotH + 8);
        }
        records.forEach(r => {
            const key = chartGroupKey(r, mode);
            const color = colorOf(key);
            const x = xOf(errorChartAxisValue(r, xMode));
            const points = series.map((s, idx) => {
                const val = s.value(r);
                return Number.isFinite(val) ? { s, val, y: yOf(val), x: x + (idx - (series.length - 1) / 2) * 4 } : null;
            }).filter(Boolean);
            if (view === 'flow_compare' && points.length > 1) {
                ctx.save();
                ctx.globalAlpha = 0.22;
                ctx.strokeStyle = color;
                ctx.beginPath();
                points.forEach((p, idx) => {
                    if (idx === 0) ctx.moveTo(p.x, p.y);
                    else ctx.lineTo(p.x, p.y);
                });
                ctx.stroke();
                ctx.restore();
            }
            points.forEach(p => {
                const pointColor = view === 'flow_compare' ? p.s.color : color;
                drawFlowPoint(ctx, p.x, p.y, pointColor, p.s.marker, view === 'flow_compare' ? 0.82 : 0.92);
            });

            if (state.activeRecord && Number(state.activeRecord.id) === Number(r.id)) {
                const activeSeries = view === 'flow_compare' ? (points.find(p => p.s.key === 'fit') || points[points.length - 1]) : points[0];
                if (activeSeries) {
                    ctx.save();
                    ctx.strokeStyle = '#ffffff';
                    ctx.lineWidth = 2.5;
                    ctx.beginPath(); ctx.arc(activeSeries.x, activeSeries.y, 7, 0, Math.PI * 2); ctx.stroke();
                    ctx.strokeStyle = '#ffd166';
                    ctx.lineWidth = 1.2;
                    ctx.beginPath(); ctx.arc(activeSeries.x, activeSeries.y, 10, 0, Math.PI * 2); ctx.stroke();
                    ctx.restore();
                }
            }
        });
        ctx.globalAlpha = 1;
        ctx.textAlign = 'left';
        ctx.textBaseline = 'top';
        state.errorChartLegendHits = [];

        const flowLegendX = Math.max(padL, w - padR - 290);
        series.forEach((s, i) => {
            drawFlowPoint(ctx, flowLegendX + i * 72, 16, s.color, s.marker, 0.95);
            ctx.fillStyle = 'rgba(255,255,255,.72)';
            ctx.fillText(s.title.replace(/^\d+b?\s*/, '').slice(0, 6), flowLegendX + i * 72 + 8, 9);
        });

        const legendSpacing = Math.max(54, Math.min(88, Math.floor((w - padL - 10) / Math.max(1, groups.slice(0, 8).length))));
        groups.slice(0, 8).forEach((g, i) => {
            const x = padL + i * legendSpacing;
            const y = 5;
            const active = !filterKey || filterKey === g;
            state.errorChartLegendHits.push({ key: g, x: x - 5, y: 0, w: legendSpacing - 8, h: 20 });
            ctx.globalAlpha = active ? 1 : 0.35;
            ctx.fillStyle = colorOf(g);
            ctx.fillRect(x, y + 3, 10, 10);
            if (filterKey === g) {
                ctx.strokeStyle = 'rgba(255,255,255,.78)';
                ctx.strokeRect(x - 2, y + 1, 14, 14);
            }
            ctx.fillStyle = 'rgba(255,255,255,.72)';
            ctx.fillText(String(g).slice(0, 10), x + 14, y);
        });
        ctx.globalAlpha = 1;
        if (meta) {
            const selected = filterKey ? ` selected=${filterKey}` : ' selected=全部';
            if (view === 'flow_compare') {
                const rawM = flowMetrics(records, firmwareErrorOf);
                const baseM = flowMetrics(records, baseErrorOf);
                const fitM = flowMetrics(records, fitErrorOf);
                const nnM = flowMetrics(records, nnErrorOf);
                const valM = flowMetrics(records, validationErrorOf);
                const nnText = nnM.count ? ` nnMax=${fmtNum(nnM.maxAbs, 1)}` : '';
                meta.textContent = `n=${records.length}/${activeRecords.length} group=${groups.length}${selected} x=${errorChartAxisLabel(xMode)} step=全流程 rawMax=${fmtNum(rawM.maxAbs, 1)} baseMax=${fmtNum(baseM.maxAbs, 1)} fitMax=${fmtNum(fitM.maxAbs, 1)}${nnText} valMax=${fmtNum(valM.maxAbs, 1)} y=±${fmtNum(yAbs, 0)}`;
            } else {
                const def = defs[view] || defs.fit;
                const m = flowMetrics(records, def.value);
                const pass = Number.isFinite(m.count) && m.count ? records.map(def.value).filter(v => Number.isFinite(v) && Math.abs(v) <= target).length : 0;
                const pct = m.count ? pass * 100 / m.count : null;
                meta.textContent = `n=${m.count}/${records.length} group=${groups.length}${selected} x=${errorChartAxisLabel(xMode)} step=${def.title} MAE=${fmtNum(m.mae, 2)} p95=${fmtNum(m.p95, 2)} max=${fmtNum(m.maxAbs, 1)} <=目标=${fmtNum(pct, 1)}% y=±${fmtNum(yAbs, 0)}`;
            }
        }
    }

    function reportRowItems(sectionName, rows) {
        return (rows || []).map(r => ({ sectionName, row: r }));
    }

    function reportRows(items) {
        return (items || []).map(item => {
            const sectionName = item.sectionName;
            const r = item.row || {};
            const raw = r.raw || {};
            const fit = r.fit || {};
            const improve = Number(r.improve_mae);
            return `
                <tr>
                    <td>${fmt(sectionName)}</td>
                    <td>${fmt(r.label || r.key)}</td>
                    <td>${fmt(r.count, 0)}</td>
                    <td>${fmt(r.train_count, 0)}/${fmt(r.test_count, 0)}</td>
                    <td>${fmtNum(raw.mae, 2)}</td>
                    <td class="${errClass(fit.mae)}">${fmtNum(fit.mae, 2)}</td>
                    <td class="${Number.isFinite(improve) && improve >= 0 ? 'i2-af-ok' : 'i2-af-warn'}">${Number.isFinite(improve) ? fmtNum(improve, 2) : '--'}</td>
                    <td>${fmtNum(fit.p95, 2)}</td>
                    <td>${fmtNum(fit.le50_pct, 1)}%</td>
                    <td>${fmtNum(fit.max_abs, 2)}</td>
                </tr>
            `;
        }).join('');
    }

    function renderReport() {
        const body = $('i2-af-report-body');
        const meta = $('i2-af-report-meta');
        if (!body) return;
        const report = (state.result && state.result.accuracy_report) || null;
        if (!report) {
            body.innerHTML = '<tr><td colspan="10" class="i2-af-empty">暂无结果</td></tr>';
            if (meta) meta.textContent = '';
            return;
        }
        const rows = []
            .concat(reportRowItems('会话', report.by_session))
            .concat(reportRowItems('靶子', report.by_target))
            .concat(reportRowItems('靶子+真值', report.by_target_point))
            .concat(reportRowItems('阶段', report.by_stage))
            .concat(reportRowItems('阶段+靶子', report.by_stage_target))
            .concat(reportRowItems('阶段+靶子+真值', report.by_stage_target_point))
            .concat(reportRowItems('频率', report.by_freq))
            .concat(reportRowItems('阶段+频率', report.by_stage_freq))
            .concat(reportRowItems('距离', report.by_distance))
            .concat(reportRowItems('模型', report.by_group))
            .concat(reportRowItems('训练/验证', report.by_split));
        const total = rows.length;
        const pages = Math.max(1, Math.ceil(total / state.reportPageSize));
        state.reportPage = clampInt(state.reportPage, 1, pages, 1);
        if (meta) {
            const overall = report.overall || {};
            renderPager(
                meta,
                `raw ${fmtNum((overall.raw || {}).mae, 2)} -> fit ${fmtNum((overall.fit || {}).mae, 2)}mm`,
                state.reportPage,
                state.reportPageSize,
                total,
                next => {
                    state.reportPage = next.page;
                    state.reportPageSize = next.pageSize;
                    renderReport();
                }
            );
        }
        const start = (state.reportPage - 1) * state.reportPageSize;
        const visible = rows.slice(start, start + state.reportPageSize);
        body.innerHTML = reportRows(visible) || '<tr><td colspan="10" class="i2-af-empty">暂无结果</td></tr>';
    }

    function renderRecords() {
        const body = $('i2-af-record-body');
        const count = $('i2-af-record-count');
        if (!body) return;
        const records = (state.result && state.result.records) || [];
        const total = records.length;
        if (!records.length) {
            if (count) count.innerHTML = '';
            body.innerHTML = '<tr><td colspan="17" class="i2-af-empty">暂无结果</td></tr>';
            return;
        }
        let sorted = state.recordSortCache;
        if (state.recordSortSource !== records || !Array.isArray(sorted)) {
            sorted = records.slice().sort((a, b) => Math.abs(Number(b.fit_error_mm || 0)) - Math.abs(Number(a.fit_error_mm || 0)));
            state.recordSortSource = records;
            state.recordSortCache = sorted;
        }
        const pages = Math.max(1, Math.ceil(total / state.recordPageSize));
        state.recordPage = clampInt(state.recordPage, 1, pages, 1);
        if (count) {
            renderPager(
                count,
                '按拟合误差排序',
                state.recordPage,
                state.recordPageSize,
                total,
                next => {
                    state.recordPage = next.page;
                    state.recordPageSize = next.pageSize;
                    renderRecords();
                }
            );
        }
        const start = (state.recordPage - 1) * state.recordPageSize;
        const visible = sorted.slice(start, start + state.recordPageSize);
        body.innerHTML = visible.map((r, idx) => `
            <tr class="clickable ${state.activeRecord && Number(state.activeRecord.id) === Number(r.id) ? 'active' : ''}" data-rec-idx="${idx}">
                <td>${fmt(r.id)}</td>
                <td>${fmt(r.group_label || r.group_key)}</td>
                <td>${fmtNum(r.true_mm, 1)}</td>
                <td>${fmtNum(r.base_mm ?? r.algo_mm, 1)}</td>
                <td class="${errClass(r.raw_error_mm)}">${fmtNum(r.raw_error_mm, 1)}</td>
                <td>${fmtNum(r.fit_mm, 1)}</td>
                <td class="${errClass(r.fit_error_mm)}">${fmtNum(r.fit_error_mm, 1)}</td>
                <td>${fmtNum(r.freq_raw, 0)}</td>
                <td>${fmtNum(r.front_x10, 0)}</td>
                <td>${fmtNum(r.pulse_width, 0)}</td>
                <td>${fmtNum(r.peak_index, 0)}</td>
                <td>${fmtNum(r.signal_margin, 0)}</td>
                <td>${fmtNum(r.noise_max ?? r.noise_med, 0)}</td>
                <td>${fmtNum(r.apd_vol, 0)}</td>
                <td>${fmtNum(r.ld_vol, 0)}</td>
                <td>${fmtNum(r.add_num_wave, 0)}</td>
                <td>${fmt(r.split)}</td>
            </tr>
        `).join('');
        body.querySelectorAll('tr[data-rec-idx]').forEach(tr => {
            tr.addEventListener('click', () => {
                const idx = Number(tr.dataset.recIdx);
                const rec = visible[idx];
                loadDetail(rec);
            });
        });
    }

    function renderAll() {
        renderWorkflow();
        renderPhysAlign();
        renderSync();
        renderMetrics();
        renderFeatureAnalysis();
        renderModelCandidates();
        renderExportPreview();
        renderTerms();
        renderCompPreview();
        renderAutoRuns();
        renderReport();
        if (state.activeTab === 'errorchart') renderErrorChart();
        if (state.activeTab === 'records') renderRecords();
        if (state.activeTab === 'physalign') renderPhysAlign();
    }

    async function runFit() {
        if (!hasTrainInput()) {
            setStatus('请先选择滑台集合，或勾选单点标注并填写真实距离', true);
            return;
        }
        state.running = true;
        const btn = $('i2-af-run');
        if (btn) btn.disabled = true;
        setStatus('正在回放波形并拟合...');
        try {
            const res = await API.i2Accuracy.workflow(currentWorkflowParams());
            if (!res || !res.success) throw new Error((res && (res.error || res.reason)) || '拟合失败');
            state.result = res;
            state.activeRecord = null;
            state.activeDetail = null;
            state.waveViewport = null;
            state.recordPage = 1;
            state.reportPage = 1;
            state.recordSortSource = null;
            state.recordSortCache = null;
            state.autoWorkflow = null;
            state.lastAutoParams = null;
            state.lastFitParams = currentWorkflowParams();
            state.lastSyncParams = state.lastFitParams;
            state.modelResult = res;
            renderAll();
            saveCache('回放拟合');
            const allRaw = (res.metrics || {}).all_raw || {};
            const allFit = (res.metrics || {}).all_fit || {};
            const warning = (res.warnings || [])[0];
            const contract = syncContractOf(res);
            setStatus(`完成: used=${res.used}, MAE ${fmtNum(allRaw.mae, 2)} -> ${fmtNum(allFit.mae, 2)} mm；${syncLabel(contract)}${warning ? '；' + warning : ''}`, !!warning || ((contract || {}).state === 'analysis_only'));
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), true);
        } finally {
            state.running = false;
            if (btn) btn.disabled = false;
        }
    }

    function currentWorkflowParams() {
        return {
            sessionIds: trainingSessionIds(),
            validationSessionIds: validationIds(),
            manualTrue: parseNum('i2-af-manual-true', null),
            trueUnit: $('i2-af-true-unit')?.value || 'mm',
            limitPerSession: parseNum('i2-af-limit', 0),
            extraDistanceSessions: parseExtraDistanceSessions('train'),
            trainRatio: parseNum('i2-af-train', 0.8),
            seed: 20260521,
            filterMode: parseNum('i2-af-filter', 0),
            ridge: parseNum('i2-af-ridge', 0.000001),
            pulsePenalty: pulsePenaltyValue(),
            baseline: $('i2-af-baseline')?.value || 'stage_point_linear',
            physicalPoint: $('i2-af-physical-point')?.value || 'front',
            groupMode: $('i2-af-group')?.value || 'stage',
            minGroupTrain: parseNum('i2-af-min-group', 6),
            targetMm: parseNum('i2-af-target', 500),
            slipwayOffset: parseNum('i2-af-slipway-offset', 0) || 0,
            maxCorrectionMm: parseNum('i2-af-max-correction', 0) || 0,
            s2Policy: $('i2-af-s2-policy')?.value || 'compensate',
            modelPreset: $('i2-af-model-preset')?.value || 'poly3_stage',
            selectedFeatures: selectedFeatures(),
        };
    }

    function currentAutoWorkflowParams(forceFirmwareStage = false) {
        const baseline = forceFirmwareStage ? 'dll_uncal' : ($('i2-af-baseline')?.value || 'stage_point_linear');
        const groupMode = forceFirmwareStage ? 'stage' : ($('i2-af-group')?.value || 'stage');
        const modelPreset = $('i2-af-model-preset')?.value || 'poly3_stage';
        const features = selectedFeatures();
        return {
            sessionIds: trainingSessionIds(),
            validationSessionIds: validationIds(),
            manualTrue: parseNum('i2-af-manual-true', null),
            trueUnit: $('i2-af-true-unit')?.value || 'mm',
            limitPerSession: parseNum('i2-af-limit', 0),
            extraDistanceSessions: parseExtraDistanceSessions('train'),
            trainRatio: parseNum('i2-af-train', 0.8),
            seed: 20260521,
            filterMode: parseNum('i2-af-filter', 0),
            ridge: parseNum('i2-af-ridge', 0.000001),
            ridgeValues: [parseNum('i2-af-ridge', 0.000001)],
            pulsePenalty: pulsePenaltyValue(),
            baseline,
            baselines: [baseline],
            physicalPoint: $('i2-af-physical-point')?.value || 'front',
            groupMode,
            groupModes: [groupMode],
            targetMm: parseNum('i2-af-target', 500),
            slipwayOffset: parseNum('i2-af-slipway-offset', 0) || 0,
            maxCorrectionMm: parseNum('i2-af-max-correction', 0) || 0,
            s2Policy: $('i2-af-s2-policy')?.value || 'compensate',
            minGroupTrain: parseNum('i2-af-min-group', 6),
            modelPreset,
            selectedFeatures: features,
        };
    }

    function currentBestWorkflowParams() {
        const params = currentAutoWorkflowParams(false);
        const includeMlp = Boolean($('i2-af-best-include-mlp')?.checked);
        const modelPresets = ['s0_freq_offset', 'context_pulse_stage', 'linear_stage', 'poly2_stage', 'poly3_stage', 'inverse_stage', 'exp_stage'];
        if (includeMlp) modelPresets.push('nn_mlp_stage');
        return {
            ...params,
            baseline: params.baseline || 'stage_point_linear',
            baselines: [params.baseline || 'stage_point_linear'],
            groupModes: ['stage_freq2k_base5m', 'stage', 'stage_freq_2k', 'stage_freq_1k'],
            selectedFeatures: ['freq', 'pulse'],
            featureSets: [['freq'], ['freq', 'pulse']],
            modelPresets,
            s2Policy: $('i2-af-s2-policy')?.value || 'compensate',
            s2Policies: ['s0_only', 'bypass', 'compensate'],
            firmwareBest: true,
            fastBest: !includeMlp,
        };
    }

    function setBusy(disabled) {
        [
            'i2-af-auto-best',
            'i2-af-auto',
            'i2-af-run',
            'i2-af-validate-model',
            'i2-af-apply-phys',
            'i2-af-apply-core',
            'i2-af-refresh',
            'i2-af-restore',
            'i2-af-clear-cache',
            'i2-af-best-include-mlp',
        ].forEach(id => {
            const el = $(id);
            if (el) el.disabled = Boolean(disabled);
        });
    }

    function currentResultStrictPass(target, result = state.result) {
        const res = result || {};
        const summary = ((res.auto_workflow || {}).best_summary) || {};
        if (summary && Object.keys(summary).length) {
            return Boolean(summary.strict_pass_all && summary.strict_pass_test && summary.strict_pass_external);
        }
        const metrics = res.metrics || {};
        const allMax = Number((metrics.all_fit || {}).max_abs);
        const testMax = Number((metrics.test_fit || {}).max_abs);
        const external = metrics.external_fit || {};
        const externalMax = Number(external.max_abs);
        const hasExternal = Number(external.count) > 0;
        const t = Math.abs(Number(target) || 500);
        return Number.isFinite(allMax) && allMax <= t
            && (!Number.isFinite(testMax) || testMax <= t)
            && (!hasExternal || (Number.isFinite(externalMax) && externalMax <= t));
    }

    async function validateCurrentModel() {
        const useValidation = hasValidationInput();
        const ids = useValidation ? validationIds() : trainingSessionIds();
        const extras = useValidation ? parseExtraDistanceSessions('validation') : parseExtraDistanceSessions('train');
        if (!ids.length && !extras.length) {
            setStatus('请先在会话列表勾选“验”，或选择/标注要带入验证的会话', true);
            return;
        }
        const model = sourceModelResult();
        if (!hasUsableModel(model)) {
            setStatus('没有可带入验证的模型；请先一键拟合或恢复上次结果', true);
            return;
        }
        if (!hasUsableModel(state.modelResult)) state.modelResult = model;
        const params = state.lastSyncParams || state.lastFitParams || currentWorkflowParams();
        const btn = $('i2-af-validate-model');
        setBusy(true);
        if (btn) btn.disabled = true;
        setStatus('正在把当前模型带入选中会话验证，不重新拟合...');
        try {
            const res = await API.i2Accuracy.validateFormula({
                ...params,
                sessionIds: ids,
                manualTrue: parseNum('i2-af-manual-true', params.manualTrue ?? params.manual_true ?? null),
                trueUnit: $('i2-af-true-unit')?.value || params.trueUnit || params.true_unit || 'mm',
                limitPerSession: parseNum('i2-af-limit', params.limitPerSession ?? params.limit_per_session ?? 0),
                extraDistanceSessions: extras,
                filterMode: parseNum('i2-af-filter', params.filterMode ?? params.filter_mode ?? 0),
                targetMm: parseNum('i2-af-target', params.targetMm ?? params.target_mm ?? 500),
                slipwayOffset: parseNum('i2-af-slipway-offset', params.slipwayOffset ?? params.slipway_offset ?? 0) || 0,
                maxCorrectionMm: parseNum('i2-af-max-correction', params.maxCorrectionMm ?? params.max_correction_mm ?? 0) || 0,
                s2Policy: $('i2-af-s2-policy')?.value || params.s2Policy || params.s2_policy || 'compensate',
                target_compensation: model.target_compensation,
                firmware_export: model.firmware_export,
                base_formula: model.base_formula || (model.formula || {}).base_formula,
                source_model_saved_at: (state.cacheMeta || {}).savedAt,
            });
            if (!res || !res.success) throw new Error((res && (res.error || res.reason)) || '带入验证失败');
            state.result = res;
            state.activeRecord = null;
            state.activeDetail = null;
            state.waveViewport = null;
            state.recordPage = 1;
            state.reportPage = 1;
            state.recordSortSource = null;
            state.recordSortCache = null;
            renderAll();
            saveCache('带入模型验证');
            const fit = ((res.metrics || {}).all_fit) || {};
            const target = parseNum('i2-af-target', 500);
            const pass = Number(fit.max_abs) <= target;
            setStatus(`验证完成: n=${fmt(fit.count, 0)} all max=${fmtNum(fit.max_abs, 2)}mm <=±${fmtNum(target, 0)} ${pass ? 'PASS' : 'FAIL'}`, !pass);
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), true);
        } finally {
            setBusy(false);
        }
    }

    async function applyPhysicalAlignmentToCore() {
        const params = state.lastSyncParams || state.lastFitParams || currentWorkflowParams();
        const baseFormula = (state.result && (state.result.base_formula || ((state.result.formula || {}).base_formula))) || null;
        if (!hasTrainInput()) {
            setStatus('请先选择滑台集合，或勾选单点标注并填写真实距离', true);
            return;
        }
        const btn = $('i2-af-apply-phys');
        const runBtn = $('i2-af-run');
        const autoBtn = $('i2-af-auto');
        const bestBtn = $('i2-af-auto-best');
        if (btn) btn.disabled = true;
        if (runBtn) runBtn.disabled = true;
        if (autoBtn) autoBtn.disabled = true;
        if (bestBtn) bestBtn.disabled = true;
        setStatus('正在同步物理对齐 K/b 到 i2_tof_algo_core.c...');
        try {
            const res = await API.i2Accuracy.applyPhysicalAlignmentToCore({
                ...params,
                physicalPoint: $('i2-af-physical-point')?.value || params.physicalPoint || params.physical_point || 'front',
                s2Policy: $('i2-af-s2-policy')?.value || params.s2Policy || params.s2_policy || 'compensate',
                extraDistanceSessions: parseExtraDistanceSessions('train'),
                base_formula: baseFormula,
                front_base_formula: state.result && state.result.front_base_formula,
                peak_base_formula: state.result && state.result.peak_base_formula,
                used: state.result && state.result.used,
                metrics: state.result && state.result.metrics,
            });
            if (!res || !res.success) throw new Error((res && (res.error || res.reason)) || '同步物理对齐失败');
            if (state.result) {
                state.result.base_formula = res.base_formula || state.result.base_formula;
                state.result.physical_alignment_apply = res.apply_to_core || null;
                state.result.physical_alignment = res.physical_alignment || null;
                state.result.pipeline_summary = res.pipeline_summary || state.result.pipeline_summary || null;
                state.result.front_base_formula = res.front_base_formula || state.result.front_base_formula || null;
                state.result.peak_base_formula = res.peak_base_formula || state.result.peak_base_formula || null;
            } else {
                state.result = res;
            }
            renderAll();
            saveCache('同步物理对齐');
            const a = res.physical_alignment || {};
            const fb = ((a.front || {}).b_stage_mm) || {};
            const pb = ((a.peak || {}).b_stage_mm) || {};
            const dllText = (res.apply_to_core || {}).dll_reloaded ? 'DLL已重载' : (res.apply_to_core || {}).dll_built ? 'DLL已编译' : 'DLL未重建';
            setStatus(`物理对齐${res.changed ? '已写回' : '无需改动'}: final=${a.point_mode || '--'} K=${fmtNum(a.k_mm_per_point, 6)} front=[${fmt(fb['0'])},${fmt(fb['1'])},${fmt(fb['2'])}] peak=[${fmt(pb['0'])},${fmt(pb['1'])},${fmt(pb['2'])}]；${dllText}`);
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), true);
        } finally {
            if (btn) btn.disabled = false;
            if (runBtn) runBtn.disabled = false;
            if (autoBtn) autoBtn.disabled = false;
            if (bestBtn) bestBtn.disabled = false;
        }
    }

    async function applyFormulaToCore() {
        const params = state.lastSyncParams || null;
        const model = sourceModelResult();
        if (!model || !model.success || !params) {
            setStatus('请先点击一键拟合或回放拟合，生成当前拟合结果后再同步C', true);
            return;
        }
        if (!((model.firmware_export || {}).c_block)) {
            setStatus('当前拟合结果没有可同步的C导出块，请重新一键拟合', true);
            return;
        }
        const target = parseNum('i2-af-target', 500);
        const guard = fitSafetyGuardOf(model);
        if (guard && guard.sync_allowed === false) {
            const reason = syncBlockReasonOf(model) || '拟合结果未通过误差目标或脉宽曲线限制';
            setStatus(`当前拟合结果不允许同步C: ${reason}`, true);
            return;
        }
        if (!currentResultStrictPass(target, model)) {
            setStatus(`当前拟合结果未达到全量/测试集/外部验证100%目标±${target}mm，不允许同步C`, true);
            return;
        }
        if (!params.sessionIds.length) {
            setStatus('请先选择含波形的会话', true);
            return;
        }
        const baseline = String(params.baseline || '').trim();
        const groupMode = String(params.groupMode || params.group_mode || '').trim();
        const runtimeGroups = ['stage', 'stage_freq', 'stage_freq_2k', 'stage_freq2k_base5m', 'stage_freq_1k', 'stage_freq_500'];
        if (!['dll_uncal', 'dll_raw', 'stage_point_linear'].includes(baseline) || !runtimeGroups.includes(groupMode)) {
            setStatus(`当前结果不能同步C: 必须是 dll_uncal/dll_raw/stage_point_linear + stage/频率分段，当前是 ${baseline || '--'}/${groupMode || '--'}`, true);
            return;
        }
        const btn = $('i2-af-apply-core');
        const runBtn = $('i2-af-run');
        const autoBtn = $('i2-af-auto');
        const bestBtn = $('i2-af-auto-best');
        if (btn) btn.disabled = true;
        if (runBtn) runBtn.disabled = true;
        if (autoBtn) autoBtn.disabled = true;
        if (bestBtn) bestBtn.disabled = true;
        setStatus('正在把当前拟合结果同步到 i2_tof_algo_core.c...');
        try {
            const res = await API.i2Accuracy.applyFormulaToCore({
                ...params,
                used: state.result && state.result.used,
                metrics: state.result && state.result.metrics,
                target_compensation: model.target_compensation,
                firmware_export: model.firmware_export,
                workflow: state.result && state.result.workflow,
                warnings: state.result && state.result.warnings,
                pulse_curve_sanity: model.pulse_curve_sanity || (state.result && state.result.pulse_curve_sanity),
                fit_safety_guard: model.fit_safety_guard || (state.result && state.result.fit_safety_guard),
            });
            if (!res || !res.success) throw new Error((res && (res.error || res.reason)) || '写回失败');
            if (state.result && Array.isArray(res.workflow)) {
                state.result.workflow = res.workflow;
            }
            if (model && res.firmware_export) {
                model.firmware_export = res.firmware_export;
                model.target_compensation = res.target_compensation || model.target_compensation;
                model.apply_to_core = res.apply_to_core || model.apply_to_core;
                model.dll_build = res.dll_build || model.dll_build;
                model.dll_verification = res.dll_verification || model.dll_verification;
            }
            if (state.result) {
                state.result.apply_to_core = res.apply_to_core || state.result.apply_to_core;
                state.result.dll_build = res.dll_build || state.result.dll_build;
                state.result.dll_verification = res.dll_verification || state.result.dll_verification;
                state.result.sync_contract = res.sync_contract || state.result.sync_contract;
                state.result.sync_state = res.sync_state || state.result.sync_state;
                state.result.sync_label = res.sync_label || state.result.sync_label;
                state.result.publishable = res.publishable ?? state.result.publishable;
                state.result.firmware_export = res.firmware_export || state.result.firmware_export;
                state.result.target_compensation = res.target_compensation || state.result.target_compensation;
            }
            renderAll();
            saveCache('同步C');
            const fit = ((res.metrics || {}).all_fit) || {};
            const apply = res.apply_to_core || {};
            const verify = res.dll_verification || {};
            const dllMetric = verify.dll_metrics || {};
            const corrDelta = verify.correction_delta || {};
            const dllText = apply.dll_reloaded ? 'DLL已重载' : apply.dll_built ? 'DLL已编译' : 'DLL未重建';
            const contract = syncContractOf(res);
            const verifyText = verify.success
                ? `DLL验证${verify.strict_pass && verify.correction_match ? 'PASS' : 'WARN'} max=${fmtNum(dllMetric.max_abs, 2)}mm corrΔ=${fmtNum(corrDelta.max_abs_mm, 3)}mm`
                : `DLL验证失败: ${verify.error || '未执行'}`;
            setStatus(`${res.changed ? '已写回' : '无需改动'}: ${dllText}; ${syncLabel(contract)}; fit max=${fmtNum(fit.max_abs, 2)}mm; ${verifyText}`, !((contract || {}).publishable));
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), true);
        } finally {
            if (btn) btn.disabled = false;
            if (runBtn) runBtn.disabled = false;
            if (autoBtn) autoBtn.disabled = false;
            if (bestBtn) bestBtn.disabled = false;
        }
    }

    async function runAutoWorkflow(useBest = false) {
        if (!hasTrainInput()) {
            setStatus('请先选择滑台集合，或勾选单点标注并填写真实距离', true);
            return;
        }
        state.running = true;
        const btn = $(useBest ? 'i2-af-auto-best' : 'i2-af-auto');
        const runBtn = $('i2-af-run');
        const otherAutoBtn = $(useBest ? 'i2-af-auto' : 'i2-af-auto-best');
        if (btn) btn.disabled = true;
        if (runBtn) runBtn.disabled = true;
        if (otherAutoBtn) otherAutoBtn.disabled = true;
        const target = parseNum('i2-af-target', 500);
        const pickedModel = $('i2-af-model-preset')?.value || 'poly3_stage';
        const pickedGroup = $('i2-af-group')?.value || 'stage';
        const autoParams = useBest ? currentBestWorkflowParams() : currentAutoWorkflowParams(false);
        const candidateCount = autoCandidateCount(autoParams);
        setStatus(useBest
            ? `正在一键找最优: 快速扫描${candidateCount}个可同步C候选，目标±${target}mm...`
            : `正在按当前选择一键拟合: ${pickedGroup}/${pickedModel}，目标±${target}mm...`);
        startAutoProgress(useBest, autoParams);
        try {
            const res = await API.i2Accuracy.autoWorkflow(autoParams);
            if (!res || !res.success) throw new Error((res && (res.error || res.reason)) || '一键搜索失败');
            const autoWorkflow = res.auto_workflow || null;
            if (autoWorkflow) {
                autoWorkflow.selected_index = 0;
                autoWorkflow.original_best_summary = autoWorkflow.original_best_summary || autoWorkflow.best_summary || null;
                res.auto_workflow = autoWorkflow;
            }
            state.result = res;
            state.activeRecord = null;
            state.activeDetail = null;
            state.waveViewport = null;
            state.recordPage = 1;
            state.reportPage = 1;
            state.recordSortSource = null;
            state.recordSortCache = null;
            const summary = ((res.auto_workflow || {}).best_summary) || {};
            state.lastAutoParams = autoParams;
            state.autoWorkflow = autoWorkflow;
            state.lastFitParams = autoParams;
            state.lastSyncParams = {
                ...autoParams,
                baseline: summary.baseline || res.baseline || autoParams.baseline,
                groupMode: summary.group_mode || res.group_mode || autoParams.groupMode,
                modelPreset: summary.model_preset || res.model_preset || autoParams.modelPreset,
                selectedFeatures: (Array.isArray(summary.selected_features) && summary.selected_features.length)
                    ? summary.selected_features
                    : (useBest ? ['freq', 'pulse'] : autoParams.selectedFeatures),
                s2Policy: summary.s2_policy || res.s2_policy || autoParams.s2Policy || 'compensate',
                s2Policies: [summary.s2_policy || res.s2_policy || autoParams.s2Policy || 'compensate'],
                ridge: summary.ridge ?? autoParams.ridge,
                pulsePenalty: summary.pulse_penalty ?? res.pulse_penalty ?? autoParams.pulsePenalty,
            };
            state.modelResult = res;
            if (useBest) state.activeTab = 'auto';
            renderAll();
            if (useBest) setActiveTab('auto');
            saveCache(useBest ? '一键最优' : '一键拟合');
            const all = summary.all_fit || {};
            const test = summary.test_fit || {};
            const strict = summary.strict_pass_all && summary.strict_pass_test ? '全量/测试100%通过' : '100%未过';
            const syncText = res.model_exportable ? '可点同步C' : '当前模型仅分析/验证，不同步C';
            finishAutoProgress(true, `完成 ${candidateCount}/${candidateCount}`);
            setStatus(`完成: ${strict}; 当前采用=${fmt(summary.model_preset || res.model_preset)} · ${fmt(summary.baseline)}/${fmt(summary.group_mode)} · ${fmt(summary.s2_policy || res.s2_policy)} all max=${fmtNum(all.max_abs, 2)}mm test max=${fmtNum(test.max_abs, 2)}mm；${syncText}`, !(summary.strict_pass_all && summary.strict_pass_test));
        } catch (e) {
            finishAutoProgress(false);
            setStatus(e && e.message ? e.message : String(e), true);
        } finally {
            state.running = false;
            if (btn) btn.disabled = false;
            if (runBtn) runBtn.disabled = false;
            if (otherAutoBtn) otherAutoBtn.disabled = false;
        }
    }

    async function switchAutoRunCandidate(index) {
        const auto = currentAutoWorkflow();
        const runs = (auto && Array.isArray(auto.runs)) ? auto.runs : [];
        const idx = Math.max(0, Math.min(runs.length - 1, Number(index) || 0));
        const run = runs[idx];
        if (!run) {
            setStatus('没有这个一键最优候选', true);
            return;
        }
        const params = autoRunWorkflowParams(run);
        state.running = true;
        setBusy(true);
        startAutoProgress(false, params);
        setStatus(`正在查看候选 #${idx + 1}: ${fmt(run.model_preset)} / ${fmt(run.group_mode)}...`);
        try {
            const res = await API.i2Accuracy.workflow(params);
            if (!res || !res.success) throw new Error((res && (res.error || res.reason)) || '候选拟合失败');
            const preservedAuto = JSON.parse(JSON.stringify(auto || {}));
            preservedAuto.selected_index = idx;
            preservedAuto.selected_summary = run;
            preservedAuto.original_best_summary = preservedAuto.original_best_summary || preservedAuto.best_summary || (runs[0] || null);
            preservedAuto.best_summary = run;
            res.auto_workflow = preservedAuto;
            state.result = res;
            state.modelResult = res;
            state.autoWorkflow = preservedAuto;
            state.lastFitParams = params;
            state.lastSyncParams = params;
            state.activeRecord = null;
            state.activeDetail = null;
            state.waveViewport = null;
            state.recordPage = 1;
            state.reportPage = 1;
            state.recordSortSource = null;
            state.recordSortCache = null;
            state.activeTab = 'auto';
            renderAll();
            setActiveTab('auto');
            saveCache(`一键最优候选 #${idx + 1}`);
            const all = (res.metrics || {}).all_fit || {};
            const test = (res.metrics || {}).test_fit || {};
            finishAutoProgress(true, `候选 #${idx + 1} 完成`);
            setStatus(`已切换候选 #${idx + 1}: ${fmt(run.model_preset)} · ${fmt(run.group_mode)} all max=${fmtNum(all.max_abs, 2)}mm test max=${fmtNum(test.max_abs, 2)}mm；${res.model_exportable ? '可同步C' : '不可同步C'}`, !res.model_exportable);
        } catch (e) {
            finishAutoProgress(false);
            setStatus(e && e.message ? e.message : String(e), true);
        } finally {
            state.running = false;
            setBusy(false);
            renderAutoRuns();
        }
    }

    async function loadDetail(rec) {
        if (!rec) return;
        state.activeRecord = rec;
        state.activeDetail = null;
        state.waveViewport = null;
        if (state.activeTab === 'records') renderRecords();
        renderDetail();
        try {
            const res = await API.i2Accuracy.detail(
                rec.id,
                parseNum('i2-af-manual-true', null),
                $('i2-af-true-unit')?.value || 'mm',
                parseNum('i2-af-filter', 0),
                rec.source_table || 'range_snapshots'
            );
            if (!res || !res.success) throw new Error((res && (res.error || res.reason)) || '读取详情失败');
            state.activeDetail = res;
            renderDetail();
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), true);
        }
    }

    function renderDetail() {
        const kv = $('i2-af-detail-kv');
        const meta = $('i2-af-wave-meta');
        const rec = state.activeRecord;
        const detail = state.activeDetail || {};
        const out = detail.output || {};
        if (!rec) {
            if (kv) kv.innerHTML = '<div><label>状态</label><span>点击样本记录查看</span></div>';
            if (meta) meta.textContent = '';
            drawWave([]);
            return;
        }
        if (kv) {
            const baseFormula = (state.result && state.result.base_formula) || {};
            const recStage = recordStageOf(rec);
            const stageLine = (baseFormula.stages || {})[recStage] || { slope_mm_per_point: Number(physKText(baseFormula)), offset_mm: 0.0 };
            const pointMode = String(baseFormula.physical_point_mode || rec.physical_point_mode || (state.result && state.result.physical_point) || $('i2-af-physical-point')?.value || 'front');
            const recPoint = Number(rec.raw_point);
            const frontPt = Number(out.front_x10 ?? rec.front_x10 ?? 0.0) / 10.0;
            const peakX10 = Number(out.peak_x10 ?? rec.peak_x10);
            const peakPt = Number.isFinite(peakX10) ? peakX10 / 10.0 : Number(out.peak_index ?? rec.peak_index ?? rec.fw_peak_index ?? 0.0);
            const pt = Number.isFinite(recPoint) ? recPoint : (pointMode === 'peak' ? peakPt : frontPt);
            const pointLabel = pointMode === 'peak' ? '峰值' : pointMode === 'pickoff' ? 'pickoff' : '前沿';
            
            const baseCalcText = baseFormula.applied
                ? `base = ${fmtNum(stageLine.offset_mm, 1)} + ${fmtNum(stageLine.slope_mm_per_point, 3)} * ${fmtNum(pt, 2)}pt = <strong>${fmtNum(rec.base_mm, 1)}mm</strong>`
                : `使用固件: base = ${fmtNum(rec.base_mm ?? rec.algo_mm, 1)} mm`;

            const fitCalcText = Number(rec.fit_correction_mm)
                ? `correction = <strong>${fmtNum(rec.fit_correction_mm, 1)}mm</strong> (基于已选特征线性微调)`
                : `未应用参数拟合`;

            kv.innerHTML = `
                <div><label>样本ID</label><span>#${fmt(rec.id)} / 会话 ${fmt(rec.session_id)} / ${escapeHtml(stageTraceText(rec))}</span></div>
                <div><label>采集路由</label><span>${escapeHtml(rec.record_type || '--')} / ${escapeHtml(rec.function_name || '--')} / ${escapeHtml(rec.protocol_cycle || '--')} idx=${fmt(rec.stage_cycle_index)}/${fmt(rec.stage_cycle_count)}</span></div>
                <div><label>物理对准过程</label><span style="background:rgba(255,209,102,.08);padding:4px 6px;border-radius:4px;font-size:11px;color:#ffd166;">${baseCalcText}</span></div>
                <div><label>参数修正过程</label><span style="background:rgba(104,230,164,.08);padding:4px 6px;border-radius:4px;font-size:11px;color:#68e6a4;">${fitCalcText}</span></div>
                <hr style="border:none;border-top:1px solid rgba(255,255,255,.08);margin:8px 0;">
                <div><label>距离对照</label><span>物理 base ${fmtNum(rec.base_mm ?? rec.algo_mm, 1)} / 拟合 fit ${fmtNum(rec.fit_mm, 1)} / 真实 true ${fmtNum(rec.true_mm, 1)} mm</span></div>
                <div><label>残差跟踪</label><span>物理残差 ${fmtNum(rec.raw_error_mm, 1)} mm &rarr; 最终误差 <strong class="${Math.abs(rec.fit_error_mm) <= parseNum('i2-af-target', 500) ? 'i2-af-ok' : 'i2-af-warn'}">${fmtNum(rec.fit_error_mm, 1)} mm</strong></span></div>
                <div><label>算法输入</label><span>${pointLabel} raw_point ${fmtNum(pt, 2)} pt / 前沿 ${fmtNum(frontPt, 2)} / 峰位 ${fmtNum(peakPt, 2)} / 峰高 ${fmt(out.peak_val ?? rec.peak_val)}</span></div>
                <div><label>温宽采样</label><span>频率 freq ${fmt(rec.freq_raw)} Hz / 脉宽 pw ${fmt(rec.pulse_width)} pt / 累加 acc ${fmt(rec.add_num_wave)} 次</span></div>
                <div><label>系统电压</label><span>APD ${fmt(rec.apd_vol)} V / LD ${fmt(rec.ld_vol)} V</span></div>
                <div><label>固件输出</label><span>fw_dist ${fmtNum(rec.firmware_mm, 1)} / dll_est ${fmtNum(rec.dll_est_mm, 1)}</span></div>
            `;
        }
        const wave = detail.wave || [];
        if (meta) meta.textContent = wave.length ? `${wave.length} 点，峰=${fmt(out.peak_index ?? rec.peak_index)}，signal=${fmt(out.signal_margin ?? rec.signal_margin)}，z=${fmt(out.z_like ?? rec.z_like)}` : '正在读取波形...';
        drawWave(wave, Number(out.peak_index ?? rec.peak_index));
    }

    function resetWaveZoom() {
        state.waveViewport = null;
        renderDetail();
    }

    function drawWave(wave, peakIndex) {
        const canvas = $('i2-af-wave');
        if (!canvas) return;
        const rect = canvas.getBoundingClientRect();
        const dpr = window.devicePixelRatio || 1;
        const w = Math.max(300, Math.round(rect.width || 360));
        const h = Math.max(220, Math.round(rect.height || 260));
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
            const y = Math.round(h * i / 4);
            ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
        }
        if (!wave || !wave.length) {
            ctx.fillStyle = 'rgba(255,255,255,.58)';
            ctx.fillText('暂无波形', w / 2 - 24, h / 2);
            return;
        }
        if (!state.waveViewport) state.waveViewport = { start: 0, end: wave.length };
        let start = Math.max(0, Math.min(wave.length - 1, Math.round(state.waveViewport.start || 0)));
        let end = Math.max(start + 1, Math.min(wave.length, Math.round(state.waveViewport.end || wave.length)));
        state.waveViewport = { start, end };
        const slice = wave.slice(start, end);
        let min = Infinity, max = -Infinity;
        for (const v of slice) {
            const n = Number(v);
            if (n < min) min = n;
            if (n > max) max = n;
        }
        if (!Number.isFinite(min) || !Number.isFinite(max) || max <= min) {
            min = 0;
            max = 1;
        }
        const padL = 44, padR = 14, padT = 14, padB = 26;
        const plotW = Math.max(1, w - padL - padR);
        const plotH = Math.max(1, h - padT - padB);
        const xOf = i => padL + i / Math.max(1, slice.length - 1) * plotW;
        const yOf = v => padT + (1 - (Number(v) - min) / (max - min)) * plotH;
        ctx.font = '11px sans-serif';
        ctx.fillStyle = 'rgba(255,255,255,.58)';
        ctx.textAlign = 'right';
        ctx.textBaseline = 'middle';
        for (let i = 0; i <= 4; i++) {
            const val = min + (max - min) * i / 4;
            const y = yOf(val);
            ctx.strokeStyle = 'rgba(255,255,255,.10)';
            ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(w - padR, y); ctx.stroke();
            ctx.fillText(String(Math.round(val)), padL - 5, y);
        }
        ctx.textAlign = 'center';
        ctx.textBaseline = 'top';
        for (let i = 0; i <= 5; i++) {
            const x = padL + plotW * i / 5;
            const idx = Math.round(start + (slice.length - 1) * i / 5);
            ctx.strokeStyle = 'rgba(255,255,255,.08)';
            ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, padT + plotH); ctx.stroke();
            ctx.fillText(String(idx), x, padT + plotH + 5);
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

        const p = Number(peakIndex);
        if (Number.isFinite(p) && p >= start && p < end) {
            const x = xOf(p - start);
            ctx.strokeStyle = '#ffd166';
            ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, padT + plotH); ctx.stroke();
            ctx.fillStyle = '#ffd166';
            ctx.textAlign = 'left';
            ctx.fillText(`peak ${Math.round(p)}`, Math.min(w - 80, x + 4), padT + 5);
        }
        if (state.waveHoverX !== null) {
            const rectNow = canvas.getBoundingClientRect();
            const hx = state.waveHoverX - rectNow.left;
            if (hx >= padL && hx <= padL + plotW) {
                const local = Math.max(0, Math.min(slice.length - 1, Math.round((hx - padL) / plotW * (slice.length - 1))));
                const idx = start + local;
                const val = slice[local];
                const cx = xOf(local);
                const cy = yOf(val);
                ctx.strokeStyle = 'rgba(255,255,255,.35)';
                ctx.setLineDash([3, 3]);
                ctx.beginPath(); ctx.moveTo(cx, padT); ctx.lineTo(cx, padT + plotH); ctx.stroke();
                ctx.setLineDash([]);
                const text = `idx=${idx} adc=${val}`;
                const tw = ctx.measureText(text).width + 10;
                let tx = cx + 8;
                if (tx + tw > w - padR) tx = cx - tw - 8;
                const ty = Math.max(padT, cy - 24);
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
    }

    function bindWave() {
        const canvas = $('i2-af-wave');
        if (!canvas) return;
        canvas.addEventListener('wheel', (e) => {
            const detail = state.activeDetail || {};
            const wave = detail.wave || [];
            if (!wave.length) return;
            e.preventDefault();
            const rect = canvas.getBoundingClientRect();
            const x = e.clientX - rect.left;
            const padL = 44, padR = 14;
            const plotW = Math.max(1, rect.width - padL - padR);
            const vp = state.waveViewport || { start: 0, end: wave.length };
            const ratio = Math.max(0, Math.min(1, (x - padL) / plotW));
            const center = vp.start + ratio * (vp.end - vp.start);
            const factor = e.deltaY > 0 ? 1.25 : 0.8;
            const span = Math.max(8, Math.min(wave.length, Math.round((vp.end - vp.start) * factor)));
            let start = Math.round(center - span * ratio);
            let end = start + span;
            if (start < 0) { end -= start; start = 0; }
            if (end > wave.length) { start -= end - wave.length; end = wave.length; }
            state.waveViewport = { start: Math.max(0, start), end: Math.min(wave.length, end) };
            renderDetail();
        }, { passive: false });
        canvas.addEventListener('mousemove', (e) => {
            state.waveHoverX = e.clientX;
            renderDetail();
        });
        canvas.addEventListener('mouseleave', () => {
            state.waveHoverX = null;
            renderDetail();
        });
        canvas.addEventListener('dblclick', resetWaveZoom);
    }

    function bindErrorChart() {
        const canvas = $('i2-af-error-chart');
        if (!canvas || canvas._i2AfBound) return;
        canvas._i2AfBound = true;
        canvas.addEventListener('click', (e) => {
            const rect = canvas.getBoundingClientRect();
            const x = e.clientX - rect.left;
            const y = e.clientY - rect.top;
            const hit = (state.errorChartLegendHits || []).find(item =>
                x >= item.x && x <= item.x + item.w && y >= item.y && y <= item.y + item.h
            );
            if (hit) {
                state.errorChartFilterKey = state.errorChartFilterKey === hit.key ? null : hit.key;
                renderErrorChart();
                return;
            }

            // 没点中图例，寻找最近的散点数据
            const allRecords = allErrorChartRecords();
            if (!allRecords.length) return;
            const stageFilter = $('i2-af-error-stage-filter')?.value || 'all';
            let activeRecords = allRecords;
            if (stageFilter !== 'all') {
                const stNum = Number(stageFilter.replace('S', ''));
                activeRecords = allRecords.filter(r => recordStageOf(r) === stNum);
            }
            const mode = $('i2-af-error-group')?.value || 'stage';
            const xMode = errorChartAxisMode();
            const filterKey = state.errorChartFilterKey;
            const records = (filterKey ? activeRecords.filter(r => chartGroupKey(r, mode) === filterKey) : activeRecords)
                .filter(r => Number.isFinite(errorChartAxisValue(r, xMode)));
            if (!records.length) return;

            const padL = 58, padR = 18, padT = 24, padB = 38;
            const plotW = Math.max(1, rect.width - padL - padR);
            const plotH = Math.max(1, rect.height - padT - padB);
            const xs = records.map(r => Number(errorChartAxisValue(r, xMode)));
            const xMin = Math.min(...xs), xMax = Math.max(...xs);
            const view = currentErrorView();
            const defs = flowStepDefs();
            const seriesKeys = flowSeriesKeys(records, view);
            const series = seriesKeys.map(k => defs[k]).filter(Boolean);
            const allYs = [];
            records.forEach(r => series.forEach(s => {
                const val = s.value(r);
                if (Number.isFinite(val)) allYs.push(val);
            }));
            const target = Math.abs(parseNum('i2-af-target', 500) || 500);
            let yAbs = Math.max(target, ...allYs.map(v => Math.abs(v)).filter(Number.isFinite));
            if (view !== 'flow_compare') yAbs = Math.min(Math.max(target, yAbs), Math.max(target * 1.8, target + 180));
            yAbs = Math.max(1, Math.ceil(yAbs / 100) * 100);
            const xOf = value => padL + (Number(value) - xMin) / Math.max(1, xMax - xMin) * plotW;
            const yOf = errVal => padT + (1 - (Number(errVal) + yAbs) / (2 * yAbs)) * plotH;

            let minD = 18; // 18像素命中范围
            let bestRec = null;
            records.forEach(r => {
                const baseX = xOf(errorChartAxisValue(r, xMode));
                series.forEach((s, idx) => {
                    const val = s.value(r);
                    if (!Number.isFinite(val)) return;
                    const px = baseX + (idx - (series.length - 1) / 2) * 4;
                    const py = yOf(val);
                    const d = Math.sqrt((x - px)**2 + (y - py)**2);
                    if (d < minD) {
                        minD = d;
                        bestRec = r;
                    }
                });
            });
            if (bestRec) {
                loadDetail(bestRec);
            }
        });
        canvas.addEventListener('mousemove', (e) => {
            const rect = canvas.getBoundingClientRect();
            const x = e.clientX - rect.left;
            const y = e.clientY - rect.top;
            const hit = (state.errorChartLegendHits || []).some(item =>
                x >= item.x && x <= item.x + item.w && y >= item.y && y <= item.y + item.h
            );
            canvas.style.cursor = hit ? 'pointer' : '';
        });
        canvas.addEventListener('mouseleave', () => {
            canvas.style.cursor = '';
        });
    }

    function bindFormulaModal() {
        const modal = $('i2-af-formula-modal');
        const close = $('i2-af-formula-close');
        const pushPhys = $('i2-af-modal-push-phys');
        const pushFit = $('i2-af-modal-push-fit');
        if (close && !close._i2AfBound) {
            close._i2AfBound = true;
            close.addEventListener('click', () => modal && modal.classList.remove('active'));
        }
        if (modal && !modal._i2AfBound) {
            modal._i2AfBound = true;
            modal.addEventListener('click', e => {
                if (e.target === modal) modal.classList.remove('active');
            });
        }
        if (pushPhys && !pushPhys._i2AfBound) {
            pushPhys._i2AfBound = true;
            pushPhys.addEventListener('click', async () => {
                const ok = window.confirm('确认把弹窗里看到的物理对齐 K / front_b / peak_b 推送写入 i2_tof_algo_core.c 并自动重编译/热重载 DLL?');
                if (!ok) return;
                pushPhys.disabled = true;
                pushFit && (pushFit.disabled = true);
                try {
                    await applyPhysicalAlignmentToCore();
                } finally {
                    pushPhys.disabled = false;
                    pushFit && (pushFit.disabled = false);
                    if (modal) modal.classList.remove('active');
                }
            });
        }
        if (pushFit && !pushFit._i2AfBound) {
            pushFit._i2AfBound = true;
            pushFit.addEventListener('click', async () => {
                const ok = window.confirm('确认把当前残差拟合系数推送写入 i2_tof_algo_core.c (要求当前拟合 PASS 全量目标)?');
                if (!ok) return;
                pushFit.disabled = true;
                pushPhys && (pushPhys.disabled = true);
                try {
                    await applyFormulaToCore();
                } finally {
                    pushFit.disabled = false;
                    pushPhys && (pushPhys.disabled = false);
                    if (modal) modal.classList.remove('active');
                }
            });
        }
    }

    function bindFlowSummary() {
        document.querySelectorAll('#i2-af-flow-summary [data-flow-step]').forEach(el => {
            if (el._i2AfBound) return;
            el._i2AfBound = true;
            el.addEventListener('click', () => {
                const select = $('i2-af-error-view');
                if (select) select.value = el.dataset.flowStep || 'flow_compare';
                renderErrorChart();
            });
        });
    }

    window.I2AccuracyFitPage = {
        async init() {
            $('i2-af-auto-best')?.addEventListener('click', () => runAutoWorkflow(true));
            $('i2-af-auto')?.addEventListener('click', () => runAutoWorkflow(false));
            $('i2-af-run')?.addEventListener('click', runFit);
            $('i2-af-validate-model')?.addEventListener('click', validateCurrentModel);
            $('i2-af-apply-phys')?.addEventListener('click', applyPhysicalAlignmentToCore);
            $('i2-af-apply-core')?.addEventListener('click', applyFormulaToCore);
            $('i2-af-refresh')?.addEventListener('click', loadSessions);
            $('i2-af-restore')?.addEventListener('click', () => loadCachedResult(true));
            $('i2-af-clear-cache')?.addEventListener('click', clearCachedResult);
            $('i2-af-zoom-reset')?.addEventListener('click', resetWaveZoom);
            $('i2-af-error-x')?.addEventListener('change', renderErrorChart);
            $('i2-af-error-group')?.addEventListener('change', () => {
                state.errorChartFilterKey = null;
                renderErrorChart();
            });
            $('i2-af-error-stage-filter')?.addEventListener('change', () => {
                state.errorChartFilterKey = null;
                renderErrorChart();
            });
            $('i2-af-error-view')?.addEventListener('change', renderErrorChart);
            $('i2-af-comp-group')?.addEventListener('change', renderCompPreview);
            $('i2-af-comp-mode')?.addEventListener('change', () => {
                compModeDefaults();
                renderCompPreview();
            });
            ['i2-af-comp-fixed-freq', 'i2-af-comp-fixed-pulse', 'i2-af-comp-start', 'i2-af-comp-end', 'i2-af-comp-step'].forEach(id => {
                $(id)?.addEventListener('input', renderCompPreview);
                $(id)?.addEventListener('change', renderCompPreview);
            });
            $('i2-af-comp-copy')?.addEventListener('click', copyCompPreview);
            $('i2-af-core-refresh')?.addEventListener('click', refreshCoreSyncStatus);
            $('i2-af-core-pick-root')?.addEventListener('click', pickCoreSyncRoot);
            $('i2-af-core-pick-file')?.addEventListener('click', pickCoreSyncTargetFile);
            $('i2-af-core-set-root')?.addEventListener('click', saveCoreSyncRoot);
            $('i2-af-core-sync')?.addEventListener('click', syncCoreToFirmware);
            
            // 绑定拟合策略自适应高亮提示
            $('i2-af-model-preset')?.addEventListener('change', updateStrategyHint);
            $('i2-af-pulse-penalty')?.addEventListener('input', updateStrategyHint);
            $('i2-af-pulse-penalty')?.addEventListener('change', updateStrategyHint);
            document.querySelectorAll('#i2-af-feature-picks input[data-feature]').forEach(el => {
                el.addEventListener('change', updateStrategyHint);
            });
            updateStrategyHint();

            bindTabs();
        const clearBtn = document.getElementById('i2-af-clear-selected');
        if (clearBtn) clearBtn.addEventListener('click', () => {
            if (confirm('确定要清空所有选中(训练/验证/单点标注)?')) clearAllSelected();
        });
            bindWave();
            bindErrorChart();
            bindFlowSummary();
            bindFormulaModal();
            renderMetrics();
            refreshCoreSyncStatus();
            const restored = loadCachedResult(false);
            await loadSessions();
            if (restored) {
                renderAll();
                const modelText = hasUsableModel(state.modelResult) ? '模型可验证/同步' : '无可用模型';
                setStatus(`已恢复上次结果: ${fmt((state.cacheMeta || {}).savedAt)}，${modelText}`);
            }
        },
        destroy() {}
    };
})();
