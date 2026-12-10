(function () {
    // 距离桶 (m): 用真距 (m) 找最近桶
    const DIST_BUCKETS_M = [0.5, 1, 2, 3, 5, 8, 12, 20, 30, 50, 80, 120, 200];
    function distBucketIdx(true_mm) {
        const m = num(true_mm) / 1000;
        if (!Number.isFinite(m)) return -1;
        let best = 0, bestD = Infinity;
        for (let i = 0; i < DIST_BUCKETS_M.length; i++) {
            const d = Math.abs(DIST_BUCKETS_M[i] - m);
            if (d < bestD) { bestD = d; best = i; }
        }
        return best;
    }
    function distBucketLabel(idx) {
        const v = DIST_BUCKETS_M[idx];
        return v == null ? '?' : (v >= 1 ? `${v}m` : `${(v*100).toFixed(0)}cm`);
    }
    // 反射率桶: R10/R40/R80/R90 用来对齐低反、黑布、高反、白板采集
    const REFL_BUCKETS = [10, 40, 80, 90];
    function reflBucketIdx(reflectance) {
        const r = num(reflectance);
        if (!Number.isFinite(r)) return -1;
        let best = 0, bestD = Infinity;
        for (let i = 0; i < REFL_BUCKETS.length; i++) {
            const d = Math.abs(REFL_BUCKETS[i] - r);
            if (d < bestD) { bestD = d; best = i; }
        }
        return best;
    }
    function reflBucketLabel(idx) {
        const v = REFL_BUCKETS[idx];
        return v == null ? '?' : `R${v}`;
    }
    // 联合桶: dist_idx * REFL_BUCKETS.length + refl_idx
    function combinedBucketIdx(row) {
        const di = distBucketIdx(row.true_mm);
        const ri = reflBucketIdx(row.reflectance);
        if (di < 0 || ri < 0) return NaN;
        return di * REFL_BUCKETS.length + ri;
    }
    function combinedBucketLabel(idx) {
        if (!Number.isFinite(idx)) return '?';
        const i = Math.round(idx);
        const di = Math.floor(i / REFL_BUCKETS.length);
        const ri = i % REFL_BUCKETS.length;
        return `${distBucketLabel(di)} ${reflBucketLabel(ri)}`;
    }

    const AXES = {
        dist_refl_bucket: { label: '距离+反射率桶', unit: '', value: r => combinedBucketIdx(r), fmt: v => combinedBucketLabel(v), isCategorical: true },
        true_mm: { label: '距离', unit: 'm', value: r => num(r.true_mm) / 1000, fmt: v => fmt(v, 1) },
        stage: { label: '阶段', unit: '', value: r => stageValue(r), fmt: v => fmt(v, 0) },
        freq_raw: { label: '频率', unit: '', value: r => num(r.freq_raw), fmt: v => fmt(v, 0) },
        pulse_width: { label: '脉宽', unit: '', value: r => num(r.pulse_width), fmt: v => fmt(v, 0) },
        apd_vol: { label: 'APD', unit: '', value: r => num(r.apd_vol), fmt: v => fmt(v, 0) },
        ld_vol: { label: 'LD', unit: '', value: r => num(r.ld_vol), fmt: v => fmt(v, 0) },
        reflectance: { label: '反射率', unit: '', value: r => num(r.reflectance), fmt: v => fmt(v, 0) },
        peak_val: { label: '峰值', unit: '', value: r => num(r.peak_val), fmt: v => fmt(v, 0) },
        signal_norm100: { label: '信号差', unit: '', value: r => signalValue(r), fmt: v => fmt(v, 0) },
        noise_max: { label: '噪声', unit: '', value: r => num(r.noise_max), fmt: v => fmt(v, 0) },
        add_num_wave: { label: '累加', unit: '', value: r => num(r.add_num_wave), fmt: v => fmt(v, 0) },
        base_error_mm: { label: '物理误差', unit: 'mm', value: r => num(r.base_error_mm), fmt: v => fmt(v, 0), isError: true },
        dll_cal_error_mm: { label: '补偿误差', unit: 'mm', value: r => num(r.dll_cal_error_mm), fmt: v => fmt(v, 0), isError: true },
        firmware_error_mm: { label: '数据库误差', unit: 'mm', value: r => num(r.firmware_error_mm), fmt: v => fmt(v, 0), isError: true },
        residual_mm: { label: '残差', unit: 'mm', value: r => num(r.residual_mm), fmt: v => fmt(v, 0), isError: true },
    };

    const COLORS = ['#4cc9f0', '#68e6a4', '#ffd166', '#ff7d7d', '#b388ff', '#f78c6b', '#80cbc4', '#c3e88d', '#f4a261', '#90caf9'];

    const state = {
        sessions: [],
        selected: new Set(),
        result: null,
        hover: null,
        bound: false,
        busy: false,
    };

    function $(id) { return document.getElementById(id); }

    // 智能解析 session.project_name 抠模块身份
    function parseModuleUid(sess) {
        const name = String(sess?.project_name || sess?.note || '');
        // 1. 先匹配 CC3Bxxxx_0xYYYY 完整指纹
        const m = name.match(/CC3B[0-9A-Fa-f]{4}_0x[0-9A-Fa-f]+/);
        if (m) {
            const uid = m[0];
            // 短标签: name 里有 "N号" 就用它, 否则用 UID 后 4 位
            const num = name.match(/(\d+)\s*号/);
            const short = num ? `${num[1]}号` : uid.slice(-6);
            return { uid, short, full: uid };
        }
        // 2. NOID_NOCRC 模式 (没记录指纹) -> 用 session_id 当唯一身份
        if (/NOID|NOCRC/i.test(name)) {
            return { uid: `NOID-${sess?.id ?? '?'}`, short: `NOID#${sess?.id ?? '?'}`, full: 'NOID_NOCRC' };
        }
        // 3. 兜底用 session id
        return { uid: `s${sess?.id ?? '?'}`, short: `#${sess?.id ?? '?'}`, full: name.slice(0, 24) };
    }

    // 维护一个 session_id -> module 信息的映射 (state.sessions 重建后会更新)
    function moduleOf(sessId) {
        const sess = (state.sessions || []).find(s => Number(s?.id) === Number(sessId));
        return parseModuleUid(sess);
    }

    function num(v) {
        const n = Number(v);
        return Number.isFinite(n) ? n : NaN;
    }

    function stageValue(row) {
        const forced = num(row?.force_stage);
        if (Number.isFinite(forced)) return forced;
        const forced2 = num(row?.aaee_force_stage);
        if (Number.isFinite(forced2)) return forced2;
        return num(row?.stage);
    }

    function signalValue(row) {
        const sig = num(row?.signal_norm100);
        if (Number.isFinite(sig)) return sig;
        const peak = num(row?.peak_val);
        const noise = num(row?.noise_max);
        if (Number.isFinite(peak) && Number.isFinite(noise)) return Math.max(0, peak - noise);
        return peak;
    }

    function fmt(v, digits = 1, fb = '--') {
        const n = Number(v);
        return Number.isFinite(n) ? n.toFixed(digits) : fb;
    }

    function esc(v) {
        return String(v ?? '').replace(/[&<>"']/g, ch => ({
            '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
        }[ch]));
    }

    function setStatus(text, kind = '') {
        const el = $('i2-sc-status');
        if (!el) return;
        el.textContent = text || '';
        el.className = 'i2-sc-status' + (kind ? ` ${kind}` : '');
    }

    function parseSessionIds() {
        const text = String($('i2-sc-session-ids')?.value || '');
        const ids = text.split(/[,\s，、;；]+/)
            .map(v => Number(v.trim()))
            .filter(v => Number.isFinite(v) && v > 0);
        return Array.from(new Set(ids.map(v => Math.round(v))));
    }

    function selectedStages() {
        return Array.from(document.querySelectorAll('#i2-sc-stage-picks input[data-stage]:checked'))
            .map(el => Number(el.dataset.stage))
            .filter(v => Number.isFinite(v));
    }

    function selectedAxisKeys(rootId, fallback) {
        const axes = Array.from(document.querySelectorAll(`#${rootId} input[data-axis]:checked`))
            .map(el => el.dataset.axis)
            .filter(key => AXES[key]);
        return axes.length ? axes : fallback;
    }

    function selectedXAxes() {
        return selectedAxisKeys('i2-sc-x-axis-picks', ['true_mm']);
    }

    function selectedYAxes() {
        return selectedAxisKeys('i2-sc-y-axis-picks', [errorKey()]);
    }

    function errorKey() {
        return $('i2-sc-error-key')?.value || 'base_error_mm';
    }

    function errorLabel() {
        const el = $('i2-sc-error-key');
        return el?.selectedOptions?.[0]?.textContent || '误差';
    }

    function isSlipwaySession(item) {
        const snapshotCount = Number(item?.snapshot_count || item?.total || 0);
        if (!Number.isFinite(snapshotCount) || snapshotCount <= 0) return false;
        const category = String(item?.category || '').toLowerCase();
        const trialMode = String(item?.trial_mode || item?.trialMode || '').toLowerCase();
        const text = [
            item?.project_name,
            item?.projectName,
            item?.note,
            item?.remark,
            item?.name,
        ].map(v => String(v || '').toLowerCase()).join(' ');
        return category === 'slipway'
            || trialMode === 'slipway'
            || text.includes('slipway')
            || text.includes('滑台');
    }

    function yCap() {
        const raw = $('i2-sc-y-cap')?.value || 'auto';
        if (raw === 'all' || raw === 'auto') return raw;
        const n = Number(raw);
        return Number.isFinite(n) ? n : 'auto';
    }

    function currentRows() {
        const rows = ((state.result || {}).records || []).filter(Boolean);
        const stages = new Set(selectedStages());
        const hideHuge = !!$('i2-sc-hide-huge')?.checked;
        const key = errorKey();
        const reflFilter = String($('i2-sc-refl-filter')?.value || 'all').toLowerCase();
        const reflTarget = reflFilter === 'all' ? null : Number(reflFilter);
        return rows.filter(r => {
            if (!stages.has(Number(stageValue(r)))) return false;
            const err = num(r[key]);
            if (!Number.isFinite(err)) return false;
            if (hideHuge && Math.abs(err) > 10000) return false;
            // 反射率筛选: 选定值 -> 真值 ±10 算同桶 (跟最近桶匹配, R10/R30/R90 间距>=15)
            if (reflTarget !== null) {
                const rv = num(r.reflectance);
                if (!Number.isFinite(rv) || Math.abs(rv - reflTarget) > 10) return false;
            }
            return true;
        });
    }

    function metric(rows, key) {
        const vals = rows.map(r => Math.abs(num(r[key]))).filter(Number.isFinite).sort((a, b) => a - b);
        const signed = rows.map(r => num(r[key])).filter(Number.isFinite);
        if (!vals.length) return { n: 0, mae: NaN, p95: NaN, max: NaN, le500: NaN, mean: NaN };
        const p95 = vals[Math.min(vals.length - 1, Math.ceil(vals.length * 0.95) - 1)];
        return {
            n: vals.length,
            mae: vals.reduce((a, b) => a + b, 0) / vals.length,
            p95,
            max: vals[vals.length - 1],
            mean: signed.reduce((a, b) => a + b, 0) / signed.length,
            le500: vals.filter(v => v <= 500).length * 100 / vals.length,
        };
    }

    function groupKey(row) {
        const mode = $('i2-sc-color-by')?.value || 'session_stage';
        const st = stageValue(row);
        if (mode === 'stage') return `S${st}`;
        if (mode === 'session') return `#${row.session_id}`;
        if (mode === 'reflectance') return `R${row.reflectance ?? 'NA'}`;
        if (mode === 'apd_ld') return `APD${fmt(row.apd_vol, 0)}/LD${fmt(row.ld_vol, 0)}`;
        if (mode === 'module') {
            const m = moduleOf(row.session_id);
            return m.short;
        }
        if (mode === 'module_stage') {
            const m = moduleOf(row.session_id);
            return `${m.short} S${st}`;
        }
        return `#${row.session_id} S${st}`;
    }

    function renderKpis() {
        const rows = currentRows();
        const m = metric(rows, errorKey());
        const sessions = new Set(rows.map(r => r.session_id)).size;
        const moduleSet = new Set(rows.map(r => moduleOf(r.session_id).uid));
        const stages = Array.from(new Set(rows.map(r => `S${stageValue(r)}`))).join(',');
        const kpis = [
            ['样本', `${rows.length}`, `${sessions} 会话 / ${moduleSet.size} 模块 / ${stages || '--'}`],
            ['MAE', fmt(m.mae, 1), 'mm'],
            ['P95', fmt(m.p95, 1), 'mm'],
            ['最大', fmt(m.max, 1), 'mm'],
            ['≤500mm', Number.isFinite(m.le500) ? `${fmt(m.le500, 1)}%` : '--', errorLabel()],
        ];
        const el = $('i2-sc-kpis');
        if (!el) return;
        el.innerHTML = kpis.map(([label, value, sub]) => `
            <div class="i2-sc-kpi">
              <label>${esc(label)}</label>
              <strong>${esc(value)}</strong>
              <label>${esc(sub)}</label>
            </div>
        `).join('');
    }

    function renderSessions() {
        const root = $('i2-sc-session-list');
        if (!root) return;
        if (!state.sessions.length) {
            root.innerHTML = '<div class="i2-sc-empty">暂无滑台会话</div>';
            return;
        }
        root.innerHTML = state.sessions.map(s => {
            const id = Number(s.id);
            const active = state.selected.has(id);
            const name = s.project_name || s.note || `session ${id}`;
            const shift = Number(s.stage_shift ?? 0);
            return `
              <label class="i2-sc-session ${active ? 'active' : ''}">
                <input type="checkbox" data-session-id="${id}" ${active ? 'checked' : ''}>
                <span>
                  <strong>#${id} ${esc(name)}</strong>
                  <small>${esc(s.started_at || '')} / snapshots ${Number(s.snapshot_count || s.total || 0)}</small>
                </span>
                <em class="i2-sc-badge">${shift ? '1→0' : '0→0'}</em>
              </label>
            `;
        }).join('');
        root.querySelectorAll('input[data-session-id]').forEach(el => {
            el.addEventListener('change', () => {
                const id = Number(el.dataset.sessionId);
                if (el.checked) state.selected.add(id);
                else state.selected.delete(id);
                $('i2-sc-session-ids').value = Array.from(state.selected).sort((a, b) => a - b).join(',');
                renderSessions();
            });
        });
    }

    async function loadSessions() {
        try {
            const res = await API.i2Accuracy.sessions(300);
            const items = (res && res.items) || [];
            state.sessions = items.filter(isSlipwaySession);
            renderSessions();
            setStatus(`已读取 ${state.sessions.length} 个滑台会话，勾选后点刷新对比`, 'good');
        } catch (e) {
            setStatus(e.message || String(e), 'bad');
        }
    }

    async function runCompare() {
        if (state.busy) return;
        state.busy = true;
        const btn = $('i2-sc-load');
        if (btn) btn.disabled = true;
        const allowed = new Set(state.sessions.map(s => Number(s.id)).filter(Boolean));
        const ids = parseSessionIds().filter(id => allowed.has(id));
        if (!ids.length) {
            state.busy = false;
            if (btn) btn.disabled = false;
            setStatus('请选择滑台会话后再刷新对比', 'bad');
            return;
        }
        const input = $('i2-sc-session-ids');
        if (input) input.value = ids.join(',');
        state.selected = new Set(ids);
        renderSessions();
        setStatus('正在回放当前 DLL/C 算法...');
        try {
            const res = await API.i2Accuracy.stageCompare({
                sessionIds: ids,
                limitPerSession: Number($('i2-sc-limit')?.value || 0),
                baseline: 'dll_uncal',
                physicalPoint: 'pickoff',
                includeBlind: !!$('i2-sc-include-blind')?.checked,
                errorKey: errorKey(),
            });
            if (!res || !res.success) {
                setStatus((res && res.error) || '对比失败', 'bad');
                return;
            }
            state.result = res;
            mergeSessionMeta(res.sessions || []);
            renderAll();
            setStatus(`完成: loaded=${res.loaded}, used=${res.used}, replay_fail=${res.skipped_replay || 0}`, 'good');
        } catch (e) {
            setStatus(e.message || String(e), 'bad');
        } finally {
            state.busy = false;
            if (btn) btn.disabled = false;
        }
    }

    function mergeSessionMeta(items) {
        const map = new Map(state.sessions.map(s => [Number(s.id), s]));
        (items || []).forEach(s => {
            const id = Number(s.id);
            map.set(id, Object.assign({}, map.get(id) || {}, s));
        });
        state.sessions = Array.from(map.values()).sort((a, b) => Number(b.id) - Number(a.id));
        renderSessions();
    }

    function renderAll() {
        renderKpis();
        renderCharts();
        renderCorrelation();
        renderReplayMeta();
        renderSummaryTable();
        renderSameTable();
    }

    function renderCharts() {
        const root = $('i2-sc-chart-stack');
        if (!root) return;
        const xAxes = selectedXAxes();
        const yAxes = selectedYAxes();
        const pairs = [];
        xAxes.forEach(xAxis => {
            yAxes.forEach(yAxis => {
                if (xAxis !== yAxis) pairs.push({ xAxis, yAxis });
            });
        });
        root.innerHTML = pairs.map(({ xAxis, yAxis }) => `
            <div class="i2-sc-chart-card">
              <div class="i2-sc-chart-title">${esc(AXES[xAxis].label)} -> ${esc(AXES[yAxis].label)}</div>
              <canvas class="i2-sc-chart" data-x-axis="${xAxis}" data-y-axis="${yAxis}"></canvas>
            </div>
        `).join('') || '<div class="i2-sc-empty">请选择 X/Y 组合</div>';
        root.querySelectorAll('canvas[data-x-axis][data-y-axis]').forEach(canvas => drawScatter(canvas, canvas.dataset.xAxis, canvas.dataset.yAxis));
    }

    function drawScatter(canvas, xAxisKey, yAxisKey) {
        const xAxis = AXES[xAxisKey] || AXES.true_mm;
        const yAxis = AXES[yAxisKey] || AXES[errorKey()] || AXES.base_error_mm;
        const rows = currentRows().map(r => ({ row: r, x: xAxis.value(r), y: yAxis.value(r) }))
            .filter(p => Number.isFinite(p.x) && Number.isFinite(p.y));
        const rect = canvas.getBoundingClientRect();
        const dpr = window.devicePixelRatio || 1;
        const w = Math.max(420, Math.round(rect.width || 640));
        const h = Math.max(236, Math.round(rect.height || 260));
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
        const ctx = canvas.getContext('2d');
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, w, h);
        ctx.fillStyle = 'rgba(0,0,0,.18)';
        ctx.fillRect(0, 0, w, h);
        if (!rows.length) {
            ctx.fillStyle = 'rgba(255,255,255,.62)';
            ctx.fillText('暂无数据', 18, 24);
            return;
        }
        let xMin = Math.min(...rows.map(p => p.x));
        let xMax = Math.max(...rows.map(p => p.x));
        if (!Number.isFinite(xMin) || !Number.isFinite(xMax) || xMax <= xMin) {
            xMin -= 1;
            xMax += 1;
        }
        if (xAxis.isCategorical) {
            xMin = Math.floor(xMin) - 0.5;
            xMax = Math.ceil(xMax) + 0.5;
        }
        let yMin;
        let yMax;
        const isErrorAxis = !!yAxis.isError;
        if (isErrorAxis) {
            let yAbs;
            const cap = yCap();
            if (cap === 'all') {
                yAbs = Math.max(...rows.map(p => Math.abs(p.y)), 500);
            } else if (cap === 'auto') {
                yAbs = Math.min(Math.max(...rows.map(p => Math.abs(p.y)), 500), 3000);
            } else {
                yAbs = Number(cap);
            }
            yAbs = Math.max(10, Math.ceil(yAbs / 100) * 100);
            yMin = -yAbs;
            yMax = yAbs;
        } else {
            yMin = Math.min(...rows.map(p => p.y));
            yMax = Math.max(...rows.map(p => p.y));
            if (!Number.isFinite(yMin) || !Number.isFinite(yMax) || yMax <= yMin) {
                yMin -= 1;
                yMax += 1;
            }
            const pad = Math.max(1, Math.abs(yMax - yMin) * 0.08);
            yMin -= pad;
            yMax += pad;
        }
        const padL = 56, padR = 18, padT = 18, padB = xAxis.isCategorical ? 64 : 34;
        const plotW = Math.max(1, w - padL - padR);
        const plotH = Math.max(1, h - padT - padB);
        const xOf = x => padL + (x - xMin) / Math.max(1e-9, xMax - xMin) * plotW;
        const yOf = y => padT + (1 - (y - yMin) / Math.max(1e-9, yMax - yMin)) * plotH;
        const groups = Array.from(new Set(rows.map(p => groupKey(p.row))));
        const colorOf = key => COLORS[Math.max(0, groups.indexOf(key)) % COLORS.length];

        ctx.font = '11px sans-serif';
        ctx.lineWidth = 1;
        const yTicks = isErrorAxis ? [-500, 0, 500] : Array.from({ length: 5 }, (_, i) => yMin + (yMax - yMin) * i / 4);
        yTicks.forEach(v => {
            if (v < yMin || v > yMax) return;
            const y = yOf(v);
            ctx.strokeStyle = isErrorAxis && Math.abs(v) === 500 ? 'rgba(255,209,102,.4)' : 'rgba(255,255,255,.12)';
            ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(w - padR, y); ctx.stroke();
            ctx.fillStyle = 'rgba(255,255,255,.62)';
            ctx.textAlign = 'right';
            ctx.textBaseline = 'middle';
            ctx.fillText(isErrorAxis ? `${v > 0 ? '+' : ''}${v}` : yAxis.fmt(v), padL - 6, y);
        });
        if (xAxis.isCategorical) {
            // 离散桶: 每个出现过的 bucket index 各画一条 tick (旋转 label 防重叠)
            const buckets = Array.from(new Set(rows.map(p => Math.round(p.x)))).sort((a, b) => a - b);
            ctx.fillStyle = 'rgba(255,255,255,.62)';
            buckets.forEach(b => {
                const x = xOf(b);
                ctx.strokeStyle = 'rgba(255,255,255,.08)';
                ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, padT + plotH); ctx.stroke();
                ctx.save();
                ctx.translate(x, padT + plotH + 4);
                ctx.rotate(-Math.PI / 4);
                ctx.textAlign = 'right';
                ctx.textBaseline = 'middle';
                ctx.fillText(xAxis.fmt(b), 0, 0);
                ctx.restore();
            });
        } else {
            for (let i = 0; i <= 4; i++) {
                const x = padL + plotW * i / 4;
                const val = xMin + (xMax - xMin) * i / 4;
                ctx.strokeStyle = 'rgba(255,255,255,.08)';
                ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, padT + plotH); ctx.stroke();
                ctx.fillStyle = 'rgba(255,255,255,.62)';
                ctx.textAlign = 'center';
                ctx.textBaseline = 'top';
                ctx.fillText(xAxis.fmt(val), x, padT + plotH + 8);
            }
        }
        const isCat = !!xAxis.isCategorical;
        // jitter half-width: 桶宽的 35% (避免压到隔壁桶)
        const jitterHalf = isCat && rows.length > 1
            ? Math.max(2, Math.min(14, plotW / Math.max(1, (new Set(rows.map(p => Math.round(p.x)))).size) * 0.35))
            : 0;
        function jitterFor(row) {
            if (!jitterHalf) return 0;
            // 用 session_id + group 做稳定 hash, 保证同模块在同 bucket 落在同一相对位置
            const k = `${row.session_id || 0}|${groupKey(row)}`;
            let h = 0;
            for (let i = 0; i < k.length; i++) h = ((h << 5) - h + k.charCodeAt(i)) | 0;
            const t = ((h % 1000) + 1000) % 1000 / 1000;  // 0..1
            return (t - 0.5) * 2 * jitterHalf;
        }
        rows.forEach(p => {
            const x = xOf(p.x) + jitterFor(p.row);
            const y = yOf(p.y);
            if (y < padT - 8 || y > padT + plotH + 8) return;
            ctx.fillStyle = colorOf(groupKey(p.row));
            ctx.globalAlpha = 0.78;
            ctx.beginPath();
            ctx.arc(x, y, 3, 0, Math.PI * 2);
            ctx.fill();
        });
        ctx.globalAlpha = 1;
        const legend = groups.slice(0, 10);
        let lx = padL, ly = 8;
        ctx.textAlign = 'left';
        ctx.textBaseline = 'middle';
        legend.forEach(key => {
            ctx.fillStyle = colorOf(key);
            ctx.fillRect(lx, ly - 4, 8, 8);
            ctx.fillStyle = 'rgba(255,255,255,.72)';
            ctx.fillText(key, lx + 11, ly);
            lx += Math.min(128, 18 + key.length * 7);
            if (lx > w - 120) { lx = padL; ly += 14; }
        });
    }

    function pearson(xs, ys) {
        const pairs = xs.map((x, i) => [x, ys[i]]).filter(p => Number.isFinite(p[0]) && Number.isFinite(p[1]));
        if (pairs.length < 3) return NaN;
        const mx = pairs.reduce((a, p) => a + p[0], 0) / pairs.length;
        const my = pairs.reduce((a, p) => a + p[1], 0) / pairs.length;
        let nume = 0, dx = 0, dy = 0;
        pairs.forEach(([x, y]) => {
            const ax = x - mx;
            const ay = y - my;
            nume += ax * ay;
            dx += ax * ax;
            dy += ay * ay;
        });
        return dx > 0 && dy > 0 ? nume / Math.sqrt(dx * dy) : NaN;
    }

    function renderCorrelation() {
        const rows = currentRows();
        const key = errorKey();
        const items = Object.entries(AXES).map(([field, def]) => {
            const corr = pearson(rows.map(r => def.value(r)), rows.map(r => num(r[key])));
            return { field, label: def.label, corr, abs: Math.abs(corr) };
        }).filter(it => Number.isFinite(it.corr)).sort((a, b) => b.abs - a.abs);
        const root = $('i2-sc-corr');
        if (!root) return;
        if (!items.length) {
            root.innerHTML = '<div style="color:rgba(255,255,255,.55);font-size:12px;">暂无相关性</div>';
            return;
        }
        root.innerHTML = items.slice(0, 8).map(it => `
            <div class="i2-sc-corr-row">
              <span>${esc(it.label)}</span>
              <span class="i2-sc-corr-bar"><i style="width:${Math.min(100, it.abs * 100).toFixed(0)}%;background:${it.corr >= 0 ? '#4cc9f0' : '#ff7d7d'}"></i></span>
              <span>${fmt(it.corr, 2)}</span>
            </div>
        `).join('');
    }

    function renderReplayMeta() {
        const res = state.result || {};
        const meta = $('i2-sc-replay-meta');
        if (!meta) return;
        const ver = String(res.version || '').replace(/^i2_wave_replay\.dll wrapper -> /, '');
        const shifts = Object.entries(res.stage_shift_by_session || {}).map(([sid, shift]) => `#${sid}:${shift ? '1/2/3→0/1/2' : '0/1/2'}`);
        meta.innerHTML = `
            <div>DLL: ${esc(ver || '--')}</div>
            <div>物理点: ${esc(res.physical_point_label || '--')}</div>
            <div>K: 2143.447740 mm/point</div>
            <div>阶段: ${esc(shifts.join(' / ') || '--')}</div>
        `;
    }

    function renderSummaryTable() {
        const rows = ((state.result || {}).summary || []).filter(r => selectedStages().includes(Number(r.stage)));
        const table = $('i2-sc-summary-table');
        if (!table) return;
        table.innerHTML = `
          <thead><tr>
            <th>组</th><th>n</th><th>MAE</th><th>P95</th><th>Max</th><th>≤500</th>
            <th>频率</th><th>脉宽</th><th>APD</th><th>LD</th><th>距离</th><th>峰值</th><th>噪声</th>
          </tr></thead>
          <tbody>
            ${rows.map(r => {
                const m = r.base_error || {};
                return `<tr>
                  <td>#${esc(r.session_id)} S${esc(r.stage)} R${esc(r.reflectance)}</td>
                  <td>${esc(r.n)}</td>
                  <td>${fmt(m.mae, 1)}</td>
                  <td>${fmt(m.p95, 1)}</td>
                  <td>${fmt(m.max_abs, 1)}</td>
                  <td>${fmt(m.le500_pct, 1)}%</td>
                  <td>${fmt(r.freq_raw_med, 0)}</td>
                  <td>${fmt(r.pulse_width_med, 0)}</td>
                  <td>${fmt(r.apd_vol_med, 0)}</td>
                  <td>${fmt(r.ld_vol_med, 0)}</td>
                  <td>${fmt(num(r.true_mm_med) / 1000, 1)}m</td>
                  <td>${fmt(r.peak_val_med, 0)}</td>
                  <td>${fmt(r.noise_max_med, 0)}</td>
                </tr>`;
            }).join('') || '<tr><td colspan="13">暂无数据</td></tr>'}
          </tbody>
        `;
    }

    function renderSameTable() {
        const rows = ((state.result || {}).same_points || [])
            .filter(r => selectedStages().includes(Number(r.stage)))
            .slice(0, 80);
        const table = $('i2-sc-same-table');
        if (!table) return;
        table.innerHTML = `
          <thead><tr>
            <th>同点</th><th>会话</th><th>误差差</th><th>频率差</th><th>脉宽差</th><th>APD差</th><th>LD差</th><th>详情</th>
          </tr></thead>
          <tbody>
            ${rows.map(r => `
              <tr>
                <td>S${esc(r.stage)} R${esc(r.reflectance)} ${fmt(num(r.true_mm) / 1000, 1)}m</td>
                <td>${esc((r.sessions || []).map(s => '#' + s.session_id).join('/'))}</td>
                <td>${fmt(r.base_error_span, 1)}</td>
                <td>${fmt(r.freq_span, 0)}</td>
                <td>${fmt(r.pulse_span, 0)}</td>
                <td>${fmt(r.apd_span, 0)}</td>
                <td>${fmt(r.ld_span, 0)}</td>
                <td>${esc((r.sessions || []).map(s => `#${s.session_id}:e${fmt(s.base_error_med, 0)},f${fmt(s.freq_med, 0)},p${fmt(s.pulse_med, 0)},A${fmt(s.apd_med, 0)},L${fmt(s.ld_med, 0)}`).join(' | '))}</td>
              </tr>
            `).join('') || '<tr><td colspan="8">暂无跨会话同点</td></tr>'}
          </tbody>
        `;
    }

    function bindEvents() {
        if (state.bound) return;
        state.bound = true;
        // 强制默认 分组=module (避免 localStorage 残留旧选择)
        const colorBy = document.getElementById('i2-sc-color-by');
        if (colorBy && !colorBy.dataset.forcedDefault) {
            colorBy.dataset.forcedDefault = '1';
            // 用户没主动选过 → 强制 module
            try {
                if (!localStorage.getItem('i2_sc_color_by_user')) {
                    colorBy.value = 'module';
                }
            } catch (e) {}
            colorBy.addEventListener('change', () => {
                try { localStorage.setItem('i2_sc_color_by_user', '1'); } catch (e) {}
            });
        }
        $('i2-sc-load')?.addEventListener('click', runCompare);
        $('i2-sc-latest')?.addEventListener('click', () => {
            const ids = state.sessions.slice(0, 5).map(s => Number(s.id)).filter(Boolean);
            state.selected = new Set(ids);
            $('i2-sc-session-ids').value = ids.join(',');
            renderSessions();
            setStatus(`已选最近 ${ids.length} 个滑台会话，点刷新对比才开始回放`, 'good');
        });
        ['i2-sc-error-key', 'i2-sc-y-cap', 'i2-sc-hide-huge', 'i2-sc-color-by'].forEach(id => {
            const el = $(id);
            if (!el) return;
            el.addEventListener('change', renderAll);
        });
        const reflFilterEl = document.getElementById('i2-sc-refl-filter');
        if (reflFilterEl && !reflFilterEl.dataset.reflBound) {
            reflFilterEl.dataset.reflBound = '1';
            reflFilterEl.addEventListener('change', () => renderAll());
        }
        document.querySelectorAll('#i2-sc-stage-picks input, #i2-sc-x-axis-picks input, #i2-sc-y-axis-picks input').forEach(el => {
            el.addEventListener('change', renderAll);
        });
        window.addEventListener('resize', () => {
            if (document.getElementById('dynamic-i2_stage_compare')?.classList.contains('active')) {
                renderCharts();
            }
        });
    }

    window.I2StageComparePage = {
        async init() {
            bindEvents();
            await loadSessions();
            if (state.result) renderAll();
        },
        destroy() {},
    };
})();
