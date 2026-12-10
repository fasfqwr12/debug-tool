window.RangeReportPage = {
    sessions: [],
    rows: [],
    report: null,
    lastExportPath: '',
    _bound: false,
    _generating: false,

    async init() {
        this.renderInitial();
        this.bindEvents();
        await this.refreshSessions();
    },

    bindEvents() {
        if (this._bound) return;
        this._bound = true;
        document.getElementById('rr-type')?.addEventListener('change', () => this.updateMeta());
        document.getElementById('rr-source')?.addEventListener('change', () => this.updateMeta());
        document.getElementById('rr-session')?.addEventListener('change', () => this.updateMeta());
        document.getElementById('rr-true-m')?.addEventListener('input', () => this.updateMeta());
        document.getElementById('rr-slipway-offset-m')?.addEventListener('input', () => this.updateMeta());
    },

    renderInitial() {
        const kpis = document.getElementById('rr-kpis');
        const groups = document.getElementById('rr-groups');
        const charts = document.getElementById('rr-charts');
        const points = document.getElementById('rr-points');
        if (kpis) kpis.innerHTML = '<div class="rr-empty" style="grid-column:1/-1;height:86px;">选择会话后点击生成</div>';
        if (groups) groups.innerHTML = '<div class="rr-empty">等待生成报告</div>';
        if (charts) charts.innerHTML = '<div class="rr-empty">等待生成报告</div>';
        if (points) points.innerHTML = '<div class="rr-empty">等待生成报告</div>';
        this.setExportPath('');
    },

    setExportPath(path) {
        this.lastExportPath = path || '';
        const btn = document.getElementById('rr-open-export');
        if (btn) btn.disabled = !this.lastExportPath;
    },

    setStatus(text, kind = '') {
        const el = document.getElementById('rr-status');
        if (!el) return;
        el.textContent = text || '';
        el.classList.toggle('bad', kind === 'bad');
        el.classList.toggle('good', kind === 'good');
    },

    escapeHtml(value) {
        return String(value ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    },

    num(value) {
        const n = Number(value);
        return Number.isFinite(n) ? n : NaN;
    },

    fmt(value, digits = 1) {
        const n = Number(value);
        return Number.isFinite(n) ? n.toFixed(digits) : '--';
    },

    pct(part, total, digits = 1) {
        return total > 0 ? (part * 100 / total).toFixed(digits) + '%' : '--';
    },

    selectedSession() {
        const sid = Number(document.getElementById('rr-session')?.value);
        return this.sessions.find(s => Number(s.id) === sid) || null;
    },

    async refreshSessions() {
        this.setStatus('正在读取会话...');
        try {
            const r = await API.call('debug_db_session_list', null, 300);
            if (!r || !r.success) throw new Error(r?.error || 'session_list failed');
            this.sessions = (r.sessions || []).filter(s => Number(s.count || 0) > 0);
            this.renderSessionOptions();
            this.updateMeta();
            this.setStatus(`已读取 ${this.sessions.length} 个会话`, 'good');
        } catch (e) {
            console.error('[RangeReport] refreshSessions failed', e);
            this.setStatus('读取会话失败: ' + (e.message || e), 'bad');
        }
    },

    renderSessionOptions() {
        const el = document.getElementById('rr-session');
        if (!el) return;
        if (!this.sessions.length) {
            el.innerHTML = '<option value="">暂无会话</option>';
            return;
        }
        el.innerHTML = this.sessions.map(s => {
            const count = Number(s.count || 0);
            const snap = Number(s.range_snapshot_count || 0);
            const fast = Number(s.fast_range_count || 0);
            const legacy = Number(s.legacy_count || 0);
            const label = `#${s.id} ${s.project_name || ''} | 总${count} 波形${snap} 快测${fast} 旧${legacy}`;
            return `<option value="${s.id}">${this.escapeHtml(label)}</option>`;
        }).join('');
    },

    updateMeta() {
        const meta = document.getElementById('rr-meta');
        if (!meta) return;
        const session = this.selectedSession();
        const type = document.getElementById('rr-type')?.value || 'auto';
        const source = document.getElementById('rr-source')?.value || 'all';
        const trueText = document.getElementById('rr-true-m')?.value || '';
        const parsed = this.resolveManualTrueMm(trueText);
        const slipwayOffsetMm = this.resolveManualTrueMm(document.getElementById('rr-slipway-offset-m')?.value || '');
        const auto = session ? this.parseTrueMmFromText(session.project_name || '') : NaN;
        const trueHint = Number.isFinite(parsed)
            ? `${this.fmt(parsed / 1000, 3)} m`
            : (Number.isFinite(auto) ? `项目名自动: ${this.fmt(auto / 1000, 3)} m` : '自动/未指定');
        const offsetHint = Number.isFinite(slipwayOffsetMm) ? `${this.fmt(slipwayOffsetMm / 1000, 3)} m` : '0 m';
        meta.textContent = `会话: ${session ? '#' + session.id + ' ' + (session.project_name || '') : '--'} | 类型: ${type} | 来源: ${source} | 真实距离: ${trueHint} | 滑台真实=滑台坐标+零点偏移(${offsetHint}) | 判定标准: <=400m +/-1m, >400m +/-0.3%d；对空时 MISS 或距离 0 为 OK。`;
    },

    async generate() {
        if (this._generating) return;
        const session = this.selectedSession();
        if (!session) {
            this.setStatus('请先选择会话', 'bad');
            return;
        }
        this._generating = true;
        const btn = document.getElementById('rr-generate');
        if (btn) btn.disabled = true;
        this.setStatus('正在生成报告...');
        try {
            const source = document.getElementById('rr-source')?.value || 'all';
            const type = document.getElementById('rr-type')?.value || 'auto';
            const manualTrueMm = this.resolveManualTrueMm(document.getElementById('rr-true-m')?.value || '');
            const slipwayOffsetMm = this.resolveManualTrueMm(document.getElementById('rr-slipway-offset-m')?.value || '');
            const payload = {
                session_id: Number(session.id),
                source,
                type,
                include_samples: true
            };
            if (Number.isFinite(manualTrueMm)) payload.true_mm = manualTrueMm;
            if (Number.isFinite(slipwayOffsetMm)) payload.slipway_offset_mm = slipwayOffsetMm;
            const r = await API.call('debug_db_range_report_generate', payload);
            if (!r || !r.success) throw new Error(r?.error || 'range report failed');
            const report = r.report || {};
            if (!report.session) report.session = session;
            this.rows = report.samples || [];
            this.report = report;
            this.setExportPath('');
            this.renderReport(report);
            this.setStatus(`完成: ${report.total} 条, OK ${report.ok}, MISS ${report.miss}, FAIL ${report.fail}`, 'good');
        } catch (e) {
            console.error('[RangeReport] generate failed', e);
            this.setStatus('生成失败: ' + (e.message || e), 'bad');
        } finally {
            this._generating = false;
            if (btn) btn.disabled = false;
        }
    },

    async loadRows(sessionId, source) {
        const out = [];
        const addRows = (items, table) => {
            for (const it of (items || [])) {
                out.push({ ...it, __table: table });
            }
        };
        const limit = 100000;
        if (source === 'all' || source === 'range_snapshot' || source === 'slipway') {
            const filters = { session_id: sessionId };
            if (source === 'range_snapshot') filters.source_tab = 'range_snapshot,forceStage,forceStage100';
            if (source === 'slipway') filters.source_tab = 'slipway';
            const r = await API.call('debug_db_query_range_snapshots', filters, limit, 0, false);
            if (!r || !r.success) throw new Error(r?.error || 'query_range_snapshots failed');
            addRows(r.items, 'range_snapshots');
        }
        if (source === 'all' || source === 'fast_range') {
            const r = await API.call('debug_db_query_fast_range', { session_id: sessionId }, limit, 0);
            if (!r || !r.success) throw new Error(r?.error || 'query_fast_range failed');
            addRows(r.items, 'fast_range_records');
        }
        if (source === 'all' || source === 'legacy') {
            const r = await API.call('debug_db_query', { session_id: sessionId }, limit, 0, 'id_desc', false);
            if (!r || !r.success) throw new Error(r?.error || 'query legacy failed');
            addRows(r.items, 'debug_measures');
        }
        out.sort((a, b) => this.num(a.ts) - this.num(b.ts));
        return out;
    },

    resolveManualTrueMm(text) {
        const raw = String(text || '').trim();
        if (!raw) return NaN;
        const m = raw.match(/(-?\d+(?:\.\d+)?)/);
        if (!m) return NaN;
        const n = Number(m[1]);
        if (!Number.isFinite(n)) return NaN;
        if (/mm/i.test(raw)) return n;
        return n * 1000;
    },

    parseTrueMmFromText(text) {
        const s = String(text || '').toLowerCase();
        const air = /(对空|空测|无目标|no\s*target|air)/i.test(s);
        if (air) return 0;
        const mmMatches = Array.from(s.matchAll(/(?:^|[^0-9.])(\d+(?:\.\d+)?)\s*mm(?:[^a-z0-9_]|$)/ig));
        if (mmMatches.length) return Number(mmMatches[mmMatches.length - 1][1]);
        const mMatches = Array.from(s.matchAll(/(?:^|[^0-9.])(\d+(?:\.\d+)?)\s*m(?:[^a-z0-9_]|$)/ig));
        if (mMatches.length) return Number(mMatches[mMatches.length - 1][1]) * 1000;
        return NaN;
    },

    rowSource(row) {
        if (row.__table === 'fast_range_records') return '快测';
        if (row.__table === 'debug_measures') return '旧波形';
        if (row.source_tab === 'slipway' || row.record_type === 'slipway') return '滑台';
        if (row.record_type === 'forceStage100' || row.source_tab === 'forceStage100') return 'AAEE100';
        return '测距+波形';
    },

    rowHit(row) {
        if (!this.rowSuccess(row)) return false;
        const status = String(row.status || '').toLowerCase();
        if (status === 'miss' || row.hit === false || row.hit === 0 || row.hit === '0') return false;
        if (status === 'hit' || row.hit === true || row.hit === 1 || row.hit === '1') {
            return this.distanceMm(row) > 0;
        }
        return this.distanceMm(row) > 0;
    },

    rowSuccess(row) {
        if (!row) return false;
        if (row.success === undefined || row.success === null || row.success === '') return true;
        const s = String(row.success).toLowerCase();
        return !(s === '0' || s === 'false' || s === 'fail' || s === 'failed');
    },

    distanceMm(row) {
        const d = this.num(row.distance_mm ?? row.distance ?? row.cal_dist_mm);
        if (!Number.isFinite(d)) return NaN;
        if (row.__table === 'debug_measures' && Math.abs(d) >= 1000000) return d / 100;
        return d;
    },

    rowTrueMm(row, ctx) {
        const actual = this.num(row.actual_pos_mm);
        if (Number.isFinite(actual) && actual >= 0) return actual;
        const target = this.num(row.target_mm);
        if (Number.isFinite(target) && target >= 0) return target;
        if (Number.isFinite(ctx.manualTrueMm)) return ctx.manualTrueMm;
        const noteTrue = this.parseTrueMmFromText([row.note, row.user_tag].filter(Boolean).join(' '));
        if (Number.isFinite(noteTrue)) return noteTrue;
        return this.parseTrueMmFromText(ctx.session?.project_name || '');
    },

    autoType(rows, ctx) {
        if (ctx.requestedType && ctx.requestedType !== 'auto') return ctx.requestedType;
        const name = String(ctx.session?.project_name || '').toLowerCase();
        if (/(对空|空测|无目标|air|no\s*target)/i.test(name)) return 'air';
        if (rows.some(r => r.source_tab === 'slipway' || r.record_type === 'slipway' || Number.isFinite(this.num(r.actual_pos_mm)))) return 'slipway';
        if (Number.isFinite(ctx.manualTrueMm) || Number.isFinite(this.parseTrueMmFromText(name))) return 'fixed';
        return 'stability';
    },

    toleranceMm(trueMm) {
        const t = Math.abs(Number(trueMm));
        if (!Number.isFinite(t)) return NaN;
        if (t === 0) return 1000;
        return t <= 400000 ? 1000 : t * 0.003;
    },

    buildReport(rows, ctx) {
        const type = this.autoType(rows, ctx);
        const samples = rows.map((row, index) => {
            const hit = this.rowHit(row);
            const dist = this.distanceMm(row);
            const trueMm = type === 'air' ? 0 : this.rowTrueMm(row, ctx);
            const tol = this.toleranceMm(trueMm);
            const err = hit && Number.isFinite(dist) && Number.isFinite(trueMm) && trueMm > 0 ? dist - trueMm : NaN;
            let verdict = 'fail';
            let reason = '';
            if (!this.rowSuccess(row)) {
                verdict = 'fail';
                reason = row.error_msg || '采集失败';
            } else if (type === 'air') {
                verdict = hit && dist > 0 ? 'fail' : 'ok';
                reason = verdict === 'ok' ? '对空未命中' : '对空乱显';
            } else if (!hit) {
                verdict = 'miss';
                reason = '未命中';
            } else if (Number.isFinite(err) && Number.isFinite(tol)) {
                verdict = Math.abs(err) <= tol ? 'ok' : 'fail';
                reason = verdict === 'ok' ? '误差合格' : '误差超限';
            } else {
                verdict = 'fail';
                reason = '缺少真实距离';
            }
            return {
                index: index + 1,
                id: row.id,
                table: row.__table,
                source: this.rowSource(row),
                ts: this.num(row.ts),
                hit,
                status: hit ? 'hit' : 'miss',
                distanceMm: dist,
                trueMm,
                toleranceMm: tol,
                errorMm: err,
                verdict,
                reason,
                stage: this.num(row.stage),
                peak: this.num(row.peak_val ?? row.amplitude),
                noise: this.num(row.noise_max ?? row.baseline),
                acc: this.num(row.add_num_wave),
                freq: this.num(row.freq_raw),
                apd: this.num(row.apd_vol),
                ld: this.num(row.ld_vol),
                note: row.note || row.user_tag || ''
            };
        });
        const total = samples.length;
        const ok = samples.filter(s => s.verdict === 'ok').length;
        const miss = samples.filter(s => s.verdict === 'miss').length;
        const fail = samples.filter(s => s.verdict === 'fail').length;
        const hits = samples.filter(s => s.hit).length;
        const errVals = samples.filter(s => Number.isFinite(s.errorMm)).map(s => s.errorMm);
        const distances = samples.filter(s => s.hit && Number.isFinite(s.distanceMm)).map(s => s.distanceMm);
        const groups = this.groupSamples(samples, type);
        return {
            ...ctx,
            type,
            samples,
            groups,
            total,
            ok,
            miss,
            fail,
            hits,
            hitRate: total ? hits / total : 0,
            passRate: total ? ok / total : 0,
            randomRate: type === 'air' && total ? fail / total : 0,
            mae: errVals.length ? errVals.reduce((a, b) => a + Math.abs(b), 0) / errVals.length : NaN,
            maxAbs: errVals.length ? Math.max(...errVals.map(v => Math.abs(v))) : NaN,
            std: distances.length > 1 ? this.std(distances) : NaN,
            range: distances.length ? Math.max(...distances) - Math.min(...distances) : NaN
        };
    },

    groupSamples(samples, type) {
        const map = new Map();
        for (const s of samples) {
            const keyMm = type === 'air' ? 0 : (Number.isFinite(s.trueMm) ? Math.round(s.trueMm) : -1);
            const key = String(keyMm);
            if (!map.has(key)) map.set(key, []);
            map.get(key).push(s);
        }
        return Array.from(map.entries()).map(([key, list]) => {
            const errs = list.filter(s => Number.isFinite(s.errorMm)).map(s => s.errorMm);
            const dists = list.filter(s => s.hit && Number.isFinite(s.distanceMm)).map(s => s.distanceMm);
            return {
                trueMm: Number(key),
                count: list.length,
                ok: list.filter(s => s.verdict === 'ok').length,
                miss: list.filter(s => s.verdict === 'miss').length,
                fail: list.filter(s => s.verdict === 'fail').length,
                hit: list.filter(s => s.hit).length,
                meanMm: dists.length ? dists.reduce((a, b) => a + b, 0) / dists.length : NaN,
                mae: errs.length ? errs.reduce((a, b) => a + Math.abs(b), 0) / errs.length : NaN,
                maxAbs: errs.length ? Math.max(...errs.map(v => Math.abs(v))) : NaN,
                range: dists.length ? Math.max(...dists) - Math.min(...dists) : NaN,
                std: dists.length > 1 ? this.std(dists) : NaN,
                tol: this.toleranceMm(Number(key))
            };
        }).sort((a, b) => a.trueMm - b.trueMm);
    },

    std(values) {
        const mean = values.reduce((a, b) => a + b, 0) / values.length;
        const variance = values.reduce((a, b) => a + Math.pow(b - mean, 2), 0) / values.length;
        return Math.sqrt(variance);
    },

    renderReport(report) {
        this.renderKpis(report);
        this.renderGroups(report);
        this.renderReflectanceCharts(report);
        this.renderPoints(report);
        const meta = document.getElementById('rr-meta');
        if (meta) {
            const offsetMm = Number(report.slipwayOffsetMm || 0);
            meta.textContent = `会话: #${report.session.id} ${report.session.project_name || ''} | 类型: ${report.type} | 来源: ${report.source} | 样本: ${report.total} | 滑台真实=滑台坐标+${this.fmt(offsetMm / 1000, 3)}m | 命中率 ${this.pct(report.hits, report.total)} | 合格率 ${this.pct(report.ok, report.total)}`;
        }
    },

    renderKpis(r) {
        const el = document.getElementById('rr-kpis');
        if (!el) return;
        const kpis = [
            ['总样本', r.total, `OK ${r.ok} / MISS ${r.miss} / FAIL ${r.fail}`],
            ['合格率', this.pct(r.ok, r.total), r.type === 'air' ? `乱显率 ${this.pct(r.fail, r.total)}` : `命中率 ${this.pct(r.hits, r.total)}`],
            ['MAE', Number.isFinite(r.mae) ? this.fmt(r.mae, 1) + ' mm' : '--', `最大误差 ${Number.isFinite(r.maxAbs) ? this.fmt(r.maxAbs, 1) + ' mm' : '--'}`],
            ['反射率', Number(r.reflectanceCount || 0), (r.reflectances || []).join(' / ') || '--'],
            ['滑台零点', this.fmt(Number(r.slipwayOffsetMm || 0) / 1000, 3) + ' m', '真实=滑台+零点'],
            ['稳定性', Number.isFinite(r.std) ? this.fmt(r.std, 1) + ' mm' : '--', `极差 ${Number.isFinite(r.range) ? this.fmt(r.range, 1) + ' mm' : '--'}`],
        ];
        el.innerHTML = kpis.map(k => `
            <div class="rr-kpi">
              <div class="label">${this.escapeHtml(k[0])}</div>
              <div class="value">${this.escapeHtml(k[1])}</div>
              <div class="hint">${this.escapeHtml(k[2])}</div>
            </div>
        `).join('');
    },

    renderGroups(r) {
        const el = document.getElementById('rr-groups');
        if (!el) return;
        if (!r.groups.length) {
            el.innerHTML = '<div class="rr-empty">暂无分组数据</div>';
            return;
        }
        const rows = r.groups.map(g => `
            <tr>
              <td>${g.trueMm <= 0 ? (r.type === 'air' ? '对空' : '--') : this.fmt(g.trueMm / 1000, 3)}</td>
              <td>${this.escapeHtml(g.reflectance || '--')}</td>
              <td>${g.count}</td>
              <td>${this.pct(g.ok, g.count)}</td>
              <td>${g.hit}</td>
              <td>${g.miss}</td>
              <td>${g.fail}</td>
              <td>${Number.isFinite(g.meanMm) ? this.fmt(g.meanMm / 1000, 3) : '--'}</td>
              <td>${Number.isFinite(g.mae) ? this.fmt(g.mae, 1) : '--'}</td>
              <td>${Number.isFinite(g.maxAbs) ? this.fmt(g.maxAbs, 1) : '--'}</td>
              <td>${Number.isFinite(g.std) ? this.fmt(g.std, 1) : '--'}</td>
              <td>${Number.isFinite(g.range) ? this.fmt(g.range, 1) : '--'}</td>
              <td>${Number.isFinite(g.tol) ? this.fmt(g.tol, 1) : '--'}</td>
            </tr>
        `).join('');
        el.innerHTML = `
            <table class="rr-table">
              <thead><tr><th>真实(m)</th><th>反射率</th><th>N</th><th>合格</th><th>命中</th><th>MISS</th><th>FAIL</th><th>均值(m)</th><th>MAE(mm)</th><th>Max(mm)</th><th>Std(mm)</th><th>极差(mm)</th><th>阈值(mm)</th></tr></thead>
              <tbody>${rows}</tbody>
            </table>`;
    },

    renderReflectanceCharts(r) {
        const el = document.getElementById('rr-charts');
        if (!el) return;
        const samples = (r.samples || []).filter(s =>
            Number.isFinite(s.trueMm) && s.trueMm > 0 &&
            Number.isFinite(s.errorMm) &&
            Number.isFinite(s.toleranceMm)
        );
        if (!samples.length) {
            el.innerHTML = '<div class="rr-empty">当前报告没有可绘制的真实距离误差数据</div>';
            return;
        }
        const buckets = new Map();
        for (const s of samples) {
            const key = String(s.reflectance || '未标注');
            if (!buckets.has(key)) buckets.set(key, []);
            buckets.get(key).push(s);
        }
        const charts = Array.from(buckets.entries())
            .sort((a, b) => this.reflectanceSortValue(a[0]) - this.reflectanceSortValue(b[0]))
            .map(([label, rows]) => this.renderReflectanceChart(label, rows));
        el.innerHTML = `<div class="rr-chart-list">${charts.join('')}</div>`;
    },

    reflectanceSortValue(label) {
        const m = String(label || '').match(/-?\d+(?:\.\d+)?/);
        if (m) return Number(m[0]);
        if (String(label || '').includes('对空')) return -1;
        if (!label || label === '未标注') return 9999;
        return 9000;
    },

    renderReflectanceChart(label, rows) {
        const w = 720;
        const h = 220;
        const padL = 50;
        const padR = 16;
        const padT = 12;
        const padB = 32;
        const xs = rows.map(s => Number(s.trueMm) / 1000);
        const ys = rows.map(s => Number(s.errorMm));
        const tols = rows.map(s => Math.abs(Number(s.toleranceMm)));
        let xMin = Math.min(...xs);
        let xMax = Math.max(...xs);
        if (xMin === xMax) {
            xMin -= 0.5;
            xMax += 0.5;
        }
        const yLimit = Math.max(1, ...ys.map(v => Math.abs(v)), ...tols) * 1.12;
        const xScale = x => padL + (x - xMin) * (w - padL - padR) / (xMax - xMin);
        const yScale = y => padT + (yLimit - y) * (h - padT - padB) / (yLimit * 2);
        const xTicks = this.chartTicks(xMin, xMax, 5);
        const yTicks = this.chartTicks(-yLimit, yLimit, 5);
        const points = rows.map(s => {
            const x = xScale(Number(s.trueMm) / 1000);
            const y = yScale(Number(s.errorMm));
            const cls = s.verdict === 'ok' ? 'ok-point' : (s.verdict === 'miss' ? 'miss-point' : 'fail-point');
            const title = `真实 ${this.fmt(Number(s.trueMm) / 1000, 3)}m / 误差 ${this.fmt(s.errorMm, 1)}mm / ${s.verdict}`;
            return `<circle class="${cls}" cx="${this.fmt(x, 2)}" cy="${this.fmt(y, 2)}" r="3.2" opacity="0.82"><title>${this.escapeHtml(title)}</title></circle>`;
        }).join('');
        const tolPath = rows
            .slice()
            .sort((a, b) => Number(a.trueMm) - Number(b.trueMm))
            .map((s, i) => `${i ? 'L' : 'M'}${this.fmt(xScale(Number(s.trueMm) / 1000), 2)},${this.fmt(yScale(Math.abs(Number(s.toleranceMm))), 2)}`)
            .join(' ');
        const negTolPath = rows
            .slice()
            .sort((a, b) => Number(a.trueMm) - Number(b.trueMm))
            .map((s, i) => `${i ? 'L' : 'M'}${this.fmt(xScale(Number(s.trueMm) / 1000), 2)},${this.fmt(yScale(-Math.abs(Number(s.toleranceMm))), 2)}`)
            .join(' ');
        const xAxisY = yScale(0);
        const grid = [
            ...xTicks.map(t => {
                const x = xScale(t);
                return `<line class="grid" x1="${this.fmt(x, 2)}" y1="${padT}" x2="${this.fmt(x, 2)}" y2="${h - padB}"></line><text x="${this.fmt(x, 2)}" y="${h - 10}" text-anchor="middle">${this.escapeHtml(this.fmt(t, xMax - xMin > 20 ? 0 : 1))}</text>`;
            }),
            ...yTicks.map(t => {
                const y = yScale(t);
                return `<line class="grid" x1="${padL}" y1="${this.fmt(y, 2)}" x2="${w - padR}" y2="${this.fmt(y, 2)}"></line><text x="${padL - 8}" y="${this.fmt(y + 3, 2)}" text-anchor="end">${this.escapeHtml(this.fmt(t, 0))}</text>`;
            })
        ].join('');
        const ok = rows.filter(s => s.verdict === 'ok').length;
        const fail = rows.filter(s => s.verdict === 'fail').length;
        const miss = rows.filter(s => s.verdict === 'miss').length;
        return `
          <div class="rr-chart">
            <div class="rr-chart-head">
              <span>${this.escapeHtml(label)}</span>
              <span class="sub">N ${rows.length} / OK ${ok} / MISS ${miss} / FAIL ${fail}</span>
            </div>
            <svg viewBox="0 0 ${w} ${h}" role="img" aria-label="${this.escapeHtml(label)} 误差图">
              ${grid}
              <line class="axis" x1="${padL}" y1="${padT}" x2="${padL}" y2="${h - padB}"></line>
              <line class="axis" x1="${padL}" y1="${h - padB}" x2="${w - padR}" y2="${h - padB}"></line>
              <line class="zero" x1="${padL}" y1="${this.fmt(xAxisY, 2)}" x2="${w - padR}" y2="${this.fmt(xAxisY, 2)}"></line>
              <path class="tol" d="${tolPath}" fill="none"></path>
              <path class="tol" d="${negTolPath}" fill="none"></path>
              ${points}
              <text x="${w - padR}" y="${padT + 10}" text-anchor="end">误差(mm)</text>
              <text x="${w - padR}" y="${h - 10}" text-anchor="end">真实距离(m)</text>
            </svg>
          </div>`;
    },

    chartTicks(min, max, count) {
        if (!Number.isFinite(min) || !Number.isFinite(max) || count <= 1) return [];
        if (min === max) return [min];
        const out = [];
        for (let i = 0; i < count; i++) out.push(min + (max - min) * i / (count - 1));
        return out;
    },

    renderPoints(r) {
        const el = document.getElementById('rr-points');
        if (!el) return;
        if (!r.samples.length) {
            el.innerHTML = '<div class="rr-empty">暂无样本</div>';
            return;
        }
        const rows = r.samples.map(s => {
            const cls = s.verdict === 'fail' ? 'bad' : (s.verdict === 'miss' ? 'warn' : '');
            const pillCls = s.verdict === 'ok' ? 'ok' : (s.verdict === 'miss' ? 'miss' : 'fail');
            return `
              <tr class="${cls}">
                <td>${s.index}</td>
                <td>${this.escapeHtml(s.source)}</td>
                <td><span class="rr-pill ${pillCls}">${s.verdict.toUpperCase()}</span></td>
                <td>${this.escapeHtml(s.reason)}</td>
                <td>${s.hit ? 'HIT' : 'MISS'}</td>
                <td>${this.escapeHtml(s.reflectance || '--')}</td>
                <td>${Number.isFinite(s.slipwayPosMm) ? this.fmt(s.slipwayPosMm, 1) : '--'}</td>
                <td>${Number.isFinite(s.slipwayOffsetMm) ? this.fmt(s.slipwayOffsetMm, 1) : '--'}</td>
                <td>${Number.isFinite(s.trueMm) && s.trueMm > 0 ? this.fmt(s.trueMm / 1000, 3) : (r.type === 'air' ? '对空' : '--')}</td>
                <td>${Number.isFinite(s.distanceMm) ? this.fmt(s.distanceMm / 1000, 3) : '--'}</td>
                <td>${Number.isFinite(s.errorMm) ? this.fmt(s.errorMm, 1) : '--'}</td>
                <td>${Number.isFinite(s.toleranceMm) ? this.fmt(s.toleranceMm, 1) : '--'}</td>
                <td>${Number.isFinite(s.stage) ? Math.round(s.stage) : '--'}</td>
                <td>${Number.isFinite(s.acc) ? Math.round(s.acc) : '--'}</td>
                <td>${Number.isFinite(s.peak) ? Math.round(s.peak) : '--'}</td>
                <td>${Number.isFinite(s.noise) ? Math.round(s.noise) : '--'}</td>
                <td>${Number.isFinite(s.apd) ? Math.round(s.apd) : '--'}</td>
                <td>${Number.isFinite(s.ld) ? Math.round(s.ld) : '--'}</td>
                <td>${this.escapeHtml(String(s.id || ''))}</td>
              </tr>`;
        }).join('');
        el.innerHTML = `
            <table class="rr-table">
              <thead><tr><th>#</th><th>来源</th><th>结论</th><th>原因</th><th>命中</th><th>反射率</th><th>滑台(mm)</th><th>偏移(mm)</th><th>真实(m)</th><th>测量(m)</th><th>误差(mm)</th><th>阈值(mm)</th><th>阶段</th><th>累加</th><th>峰值</th><th>噪声</th><th>APD</th><th>LD</th><th>ID</th></tr></thead>
              <tbody>${rows}</tbody>
            </table>`;
    },

    exportCsv() {
        if (!this.report || !this.report.samples) {
            this.setStatus('请先生成报告', 'bad');
            return;
        }
        const session = this.selectedSession() || this.report.session || {};
        const manualTrueMm = this.resolveManualTrueMm(document.getElementById('rr-true-m')?.value || '');
        const slipwayOffsetMm = this.resolveManualTrueMm(document.getElementById('rr-slipway-offset-m')?.value || '');
        const payload = {
            session_id: Number(session.id || this.report.session?.id),
            source: document.getElementById('rr-source')?.value || this.report.source || 'all',
            type: document.getElementById('rr-type')?.value || this.report.requestedType || 'auto'
        };
        if (Number.isFinite(manualTrueMm)) payload.true_mm = manualTrueMm;
        if (Number.isFinite(slipwayOffsetMm)) payload.slipway_offset_mm = slipwayOffsetMm;
        this.setStatus('正在导出 CSV + HTML...');
        API.call('debug_db_range_report_export_csv', payload)
            .then(r => {
                if (!r || !r.success) throw new Error(r?.error || 'export failed');
                this.setExportPath(r.html_path || r.path || '');
                this.setStatus(`已导出 CSV + 图表HTML: ${r.csv_path || r.path}${r.html_path ? ' / ' + r.html_path : ''}`, 'good');
            })
            .catch(e => {
                console.error('[RangeReport] export failed', e);
                this.setStatus('导出失败: ' + (e.message || e), 'bad');
            });
    },

    openExportLocation() {
        if (!this.lastExportPath) {
            this.setStatus('还没有导出的 CSV', 'bad');
            return;
        }
        this.setStatus('正在打开文件位置...');
        API.call('debug_open_path', { path: this.lastExportPath, select: true })
            .then(r => {
                if (!r || !r.success) throw new Error(r?.error || 'open path failed');
                this.setStatus(`已打开: ${r.opened || this.lastExportPath}`, 'good');
            })
            .catch(e => {
                console.error('[RangeReport] open export location failed', e);
                this.setStatus('打开位置失败: ' + (e.message || e), 'bad');
            });
    }
};
