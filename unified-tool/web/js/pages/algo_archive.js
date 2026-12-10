(function () {
    const state = {
        archives: [],
        activeArchiveId: null,
        currentSourceHash: null,
        workingPresent: false,
        archiveDir: '',
        busy: false,
        validationHistory: [],   // 全量验证历史 (按 algo_version 索引)
        validationByVersion: {}, // {algo_version: [snap...]}
        expandedHistoryId: null, // 哪个 archive 卡片当前展开了验证历史
    };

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
        const el = $('aa-status');
        if (!el) return;
        el.textContent = text || '';
        el.className = 'aa-status ' + (kind === 'bad' ? 'bad' : (kind === 'good' ? 'good' : ''));
    }

    function shortVer(version) {
        const s = String(version || '').replace(/^i2_wave_replay\.dll wrapper -> /, '');
        return s || 'unknown';
    }
    function shortTime(t) {
        const m = String(t || '').match(/(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(:\d{2})?/);
        if (!m) return t || '';
        return `${m[1].slice(2)}-${m[2]}-${m[3]} ${m[4]}:${m[5]}`;
    }
    function shortHash(h, n = 12) {
        return String(h || '').slice(0, n);
    }

    async function load() {
        setStatus('正在加载归档列表...');
        try {
            const resp = await API.i2Algo.archiveList();
            if (!resp || !resp.success) {
                setStatus((resp && resp.error) || '加载失败', 'bad');
                return;
            }
            state.archives = Array.isArray(resp.items) ? resp.items : [];
            state.activeArchiveId = resp.active_archive_id || null;
            state.currentSourceHash = resp.current_source_hash || null;
            state.workingPresent = !!resp.working_present;
            state.archiveDir = resp.archive_dir || '';
            await loadValidationHistory();
            render();
            setStatus(`已加载 ${state.archives.length} 个归档`, 'good');
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), 'bad');
        }
    }

    async function loadValidationHistory() {
        try {
            const resp = await API.i2Algo.historyList(false, 500);
            const items = (resp && resp.success && Array.isArray(resp.items)) ? resp.items : [];
            state.validationHistory = items;
            // 按 algo_version 分组
            const map = {};
            for (const it of items) {
                const ver = String(it.algo_version || '').trim();
                if (!ver) continue;
                if (!map[ver]) map[ver] = [];
                map[ver].push(it);
            }
            state.validationByVersion = map;
        } catch (e) {
            console.warn('loadValidationHistory failed:', e);
            state.validationHistory = [];
            state.validationByVersion = {};
        }
    }

    function render() {
        renderStatus();
        renderGrid();
    }

    function renderStatus() {
        const items = state.archives || [];
        const active = items.find(it => it.id === state.activeArchiveId);
        const matchCount = items.filter(it => it.matches_current_source).length;
        const aActive = $('aa-stat-active');
        if (aActive) {
            if (active) {
                aActive.textContent = shortVer(active.version);
                aActive.className = 'v good';
            } else if (state.currentSourceHash) {
                aActive.textContent = '工作版本（未指向具体归档）';
                aActive.className = 'v muted';
            } else {
                aActive.textContent = '--';
                aActive.className = 'v muted';
            }
        }
        const aHash = $('aa-stat-hash');
        if (aHash) {
            aHash.textContent = state.currentSourceHash ? shortHash(state.currentSourceHash, 16) + '...' : '--';
            aHash.title = state.currentSourceHash || '';
        }
        const aCount = $('aa-stat-count');
        if (aCount) {
            aCount.textContent = `${items.length} 个${matchCount ? `（其中 ${matchCount} 个与当前源码一致）` : ''}`;
        }
        const aValidated = $('aa-stat-validated');
        if (aValidated) {
            const versionsValidated = Object.keys(state.validationByVersion || {}).length;
            const totalSnaps = (state.validationHistory || []).length;
            aValidated.textContent = versionsValidated > 0
                ? `${versionsValidated} 个版本 · 共 ${totalSnaps} 次快照`
                : '0';
            aValidated.className = 'v ' + (versionsValidated > 0 ? 'good' : 'muted');
        }
        const aWork = $('aa-stat-working');
        if (aWork) {
            aWork.textContent = state.workingPresent ? '存在（可一键恢复）' : '无';
            aWork.className = 'v ' + (state.workingPresent ? 'warn' : 'muted');
        }
        const restoreBtn = $('aa-restore-working');
        if (restoreBtn) restoreBtn.disabled = !state.workingPresent;
    }

    function renderGrid() {
        const grid = $('aa-grid');
        if (!grid) return;
        const items = (state.archives || []).slice().sort((a, b) => {
            // pinned 最前；同 pinned 按 saved_at 倒序
            if (!!a.pinned !== !!b.pinned) return a.pinned ? -1 : 1;
            return String(b.saved_at || '').localeCompare(String(a.saved_at || ''));
        });
        if (!items.length) {
            grid.innerHTML = `<div class="aa-empty">
                还没有任何归档。<br>
                点上方"📦 归档当前版本"立即把当前算法存为第一档；之后每次点"编译最新算法"都会自动归档。
            </div>`;
            return;
        }
        grid.innerHTML = items.map(it => renderCard(it)).join('');
        grid.querySelectorAll('[data-archive-id]').forEach(card => {
            const id = card.dataset.archiveId;
            card.querySelector('[data-act="activate"]')?.addEventListener('click', () => activate(id));
            card.querySelector('[data-act="pin"]')?.addEventListener('click', (ev) => { ev.stopPropagation(); togglePin(id); });
            card.querySelector('[data-act="rename"]')?.addEventListener('click', () => editLabel(id));
            card.querySelector('[data-act="note"]')?.addEventListener('click', () => editNote(id));
            card.querySelector('[data-act="delete"]')?.addEventListener('click', () => del(id));
            card.querySelector('[data-act="export"]')?.addEventListener('click', () => exportArchive(id));
            card.querySelector('[data-act="open-dir"]')?.addEventListener('click', () => openDir(id));
            card.querySelector('[data-act="diff-current"]')?.addEventListener('click', () => openDiff(id, 'current'));
            // 验证历史: 折叠/展开
            card.querySelector('[data-act="toggle-history"]')?.addEventListener('click', (ev) => {
                ev.stopPropagation();
                state.expandedHistoryId = state.expandedHistoryId === id ? null : id;
                render();
            });
            // 验证历史面板内的操作
            card.querySelector('[data-act="goto-validation"]')?.addEventListener('click', (ev) => {
                ev.stopPropagation();
                if (window.AlgoArchiveGotoValidation) {
                    window.AlgoArchiveGotoValidation();
                } else if (window.location && typeof window.location.hash !== 'undefined') {
                    // 试图触发主导航 (主框架监听 hash 切换)
                    window.dispatchEvent(new CustomEvent('app-goto-page', { detail: { page: 'i2_algo_validation' } }));
                }
            });
            card.querySelectorAll('[data-act="history-load"]').forEach(btn => {
                btn.addEventListener('click', async (ev) => {
                    ev.stopPropagation();
                    const snapId = btn.dataset.snapId;
                    if (!snapId) return;
                    setStatus(`加载快照 ${snapId} ...`);
                    try {
                        const r = await API.i2Algo.historyGet(snapId);
                        if (r && r.success) {
                            // 把 payload 缓存到 sessionStorage, 让验证台启动时读
                            try { sessionStorage.setItem('i2_av_load_snap', JSON.stringify(r.item || r.payload || r)); } catch (e) {}
                            setStatus(`快照已暂存. 切到 i2 算法验证台 → 点 "📂 历史" 即可查看`, 'good');
                            window.dispatchEvent(new CustomEvent('app-goto-page', { detail: { page: 'i2_algo_validation' } }));
                        } else {
                            setStatus((r && r.error) || '加载失败', 'bad');
                        }
                    } catch (e) {
                        setStatus(String(e), 'bad');
                    }
                });
            });
            card.querySelectorAll('[data-act="history-pin"]').forEach(btn => {
                btn.addEventListener('click', async (ev) => {
                    ev.stopPropagation();
                    const snapId = btn.dataset.snapId;
                    if (!snapId) return;
                    const snap = state.validationHistory.find(x => x.id === snapId);
                    const newPinned = !(snap && snap.pinned);
                    try {
                        const r = await API.i2Algo.historyPin(snapId, newPinned);
                        if (r && r.success) {
                            await loadValidationHistory();
                            render();
                        } else {
                            setStatus((r && r.error) || '操作失败', 'bad');
                        }
                    } catch (e) {
                        setStatus(String(e), 'bad');
                    }
                });
            });
            card.querySelectorAll('[data-act="history-del"]').forEach(btn => {
                btn.addEventListener('click', async (ev) => {
                    ev.stopPropagation();
                    const snapId = btn.dataset.snapId;
                    if (!snapId) return;
                    if (!confirm(`删除验证快照 ${snapId}? 不可恢复.`)) return;
                    try {
                        const r = await API.i2Algo.historyDelete(snapId);
                        if (r && r.success) {
                            await loadValidationHistory();
                            render();
                            setStatus(`已删除 ${snapId}`, 'good');
                        } else {
                            setStatus((r && r.error) || '删除失败', 'bad');
                        }
                    } catch (e) {
                        setStatus(String(e), 'bad');
                    }
                });
            });
        });
    }

    function renderCard(it) {
        const ver = shortVer(it.version);
        const isActive = state.activeArchiveId === it.id;
        const cls = ['aa-card'];
        if (isActive) cls.push('active');
        if (it.matches_current_source) cls.push('matches');
        const tags = [];
        if (isActive) tags.push('<span class="aa-tag active">当前活动</span>');
        if (it.matches_current_source) tags.push('<span class="aa-tag matches">与当前源码一致</span>');
        tags.push(`<span class="aa-tag ${it.dll_present === false ? 'dll-missing' : 'dll-ok'}">${it.dll_present === false ? '⚠ DLL 缺失' : '🟢 DLL 就绪'}</span>`);
        if (it.auto) tags.push('<span class="aa-tag auto">auto</span>');
        if (it.abi_version) tags.push(`<span class="aa-tag">abi=${esc(it.abi_version)}</span>`);
        // 该版本的验证历史快照
        const vHistory = state.validationByVersion[String(it.version || '')] || [];
        const vCount = vHistory.length;
        let vBest = null;
        let vWorst = null;
        for (const v of vHistory) {
            const r = Number(v.rate || 0);
            if (vBest === null || r > vBest) vBest = r;
            if (vWorst === null || r < vWorst) vWorst = r;
        }
        if (vCount > 0) {
            const rateText = vCount === 1 ? `${vBest}%` : `${vWorst}~${vBest}%`;
            tags.push(`<span class="aa-tag" style="background:rgba(192,132,252,.15); border-color:rgba(192,132,252,.55); color:#c084fc;">🧪 ${vCount} 次验证 · ${rateText}</span>`);
        }
        const expanded = state.expandedHistoryId === it.id;
        return `
        <div class="${cls.join(' ')}" data-archive-id="${esc(it.id)}">
          <div class="aa-card-head">
            <div class="ver" title="${esc(it.version || '')}">${esc(ver)}</div>
            <span class="pin ${it.pinned ? 'on' : ''}" data-act="pin" title="收藏/取消收藏">${it.pinned ? '★' : '☆'}</span>
          </div>
          <div class="aa-badges">${tags.join('')}</div>
          ${it.label ? `<div style="color:#ffd166;font-weight:600;font-size:12px;">${esc(it.label)}</div>` : ''}
          <div class="aa-summary" title="${esc(it.summary || '')}">${esc(it.summary || '（无摘要）')}</div>
          ${it.note ? `<div style="font-size:11px;color:rgba(255,255,255,.6);border-left:2px solid rgba(120,200,255,.35);padding-left:6px;">${esc(it.note)}</div>` : ''}
          <div class="aa-meta">
            <span><b>归档时间</b><br>${esc(shortTime(it.saved_at))}</span>
            <span><b>build_stamp</b><br>${esc(it.build_stamp || '--')}</span>
            <span><b>id</b><br>${esc(it.id)}</span>
            <span><b>source_hash</b><br>${esc(shortHash(it.source_hash))}…</span>
            ${it.profile_id ? `<span><b>profile</b><br>${esc(it.profile_id)}</span>` : ''}
            ${it.validation_id ? `<span><b>validation</b><br>${esc(it.validation_id)}</span>` : ''}
          </div>
          <div class="aa-card-actions">
            <button class="aa-btn primary" data-act="activate" ${isActive ? 'disabled' : ''} title="临时切换：把这一档的源码 (.c .h) + DLL 还原到工作目录并 reload。会自动备份当前。">${isActive ? '已激活' : '🔄 切换到此版本'}</button>
            <button class="aa-btn" data-act="diff-current" ${isActive ? 'disabled' : ''} title="对比这一档与当前工作版本">🔬 与当前 Diff</button>
            <button class="aa-btn ${expanded ? 'primary' : ''}" data-act="toggle-history" title="该版本的验证历史快照 (折叠/展开)">🧪 验证历史 ${vCount ? `(${vCount})` : ''}</button>
            <button class="aa-btn" data-act="export" title="导出这一档的源码 + DLL 到任意目录">📤 导出</button>
            <button class="aa-btn" data-act="open-dir" title="在文件管理器里打开这一档的归档目录">📁 目录</button>
            <button class="aa-btn" data-act="rename" title="改标签">🏷</button>
            <button class="aa-btn" data-act="note" title="改备注">✏</button>
            <button class="aa-btn danger" data-act="delete" ${isActive ? 'disabled' : ''} title="${isActive ? '当前活动档不能删' : '永久删除这一档'}">🗑</button>
          </div>
          ${expanded ? renderHistoryPanel(it, vHistory) : ''}
        </div>
        `;
    }

    function renderHistoryPanel(archiveItem, history) {
        if (!history || !history.length) {
            return `
            <div class="aa-history-panel" style="margin-top:8px; padding:10px; background:rgba(0,0,0,.35); border:1px solid rgba(192,132,252,.30); border-radius:4px;">
                <div style="color:rgba(255,255,255,.55); font-size:12px; text-align:center;">
                    该版本还没有验证记录. 切到此版本后, 在 i2 算法验证台 "运行验证" 后会自动保存快照.
                </div>
            </div>
            `;
        }
        // 按时间倒序
        const sorted = [...history].sort((a, b) => String(b.saved_at || '').localeCompare(String(a.saved_at || '')));
        return `
        <div class="aa-history-panel" style="margin-top:8px; padding:10px; background:rgba(0,0,0,.35); border:1px solid rgba(192,132,252,.30); border-radius:4px;">
            <div style="display:flex; align-items:center; gap:8px; margin-bottom:8px;">
                <strong style="color:#c084fc; font-size:12px;">🧪 ${sorted.length} 次验证 (该 algo 版本)</strong>
                <span style="flex:1;"></span>
                <button class="aa-btn" data-act="goto-validation" style="font-size:11px;" title="切到 i2 算法验证台">↗ 打开验证台</button>
            </div>
            <table style="width:100%; border-collapse:collapse; font-size:11px;">
                <thead>
                    <tr style="color:rgba(255,255,255,.55); border-bottom:1px solid rgba(255,255,255,.10);">
                        <th style="text-align:left; padding:4px;">时间</th>
                        <th style="text-align:left; padding:4px;">标签</th>
                        <th style="text-align:left; padding:4px;">通过率</th>
                        <th style="text-align:left; padding:4px;">trial</th>
                        <th style="text-align:left; padding:4px;">失败</th>
                        <th style="text-align:left; padding:4px;">配置</th>
                        <th style="text-align:left; padding:4px;">操作</th>
                    </tr>
                </thead>
                <tbody>
                ${sorted.map(h => {
                    const rate = Number(h.rate || 0);
                    const rateColor = rate >= 99.6 ? '#68e6a4' : (rate >= 95 ? '#79b8ff' : (rate >= 80 ? '#ffd166' : '#ff7d7d'));
                    const cfg = [
                        h.max_accum ? `cap${h.max_accum}` : '',
                        h.random_count ? `${h.random_count}试` : '',
                        h.random_mode || '',
                    ].filter(Boolean).join(' ');
                    return `
                    <tr style="border-bottom:1px solid rgba(255,255,255,.05);">
                        <td style="padding:4px;">${esc(shortTime(h.saved_at))} ${h.pinned ? '<span style="color:#ffd166;">★</span>' : ''}</td>
                        <td style="padding:4px; color:#ffd166;">${esc(h.label || '--')}</td>
                        <td style="padding:4px; color:${rateColor}; font-weight:600;">${rate.toFixed(1)}%</td>
                        <td style="padding:4px; color:rgba(255,255,255,.7);">${esc(h.trial_total || h.total || '--')}</td>
                        <td style="padding:4px; color:${(h.failure_total || 0) > 0 ? '#ff7d7d' : 'rgba(255,255,255,.55)'};">${esc(h.failure_total || 0)}</td>
                        <td style="padding:4px; color:rgba(255,255,255,.55); font-size:10px;">${esc(cfg)} seed=${esc(h.seed)}</td>
                        <td style="padding:4px;">
                            <button class="aa-btn" data-act="history-load" data-snap-id="${esc(h.id)}" style="font-size:11px; padding:2px 8px;" title="加载此快照到验证台">↻ 加载</button>
                            <button class="aa-btn" data-act="history-pin" data-snap-id="${esc(h.id)}" style="font-size:11px; padding:2px 6px;" title="${h.pinned ? '取消收藏' : '收藏'}">${h.pinned ? '★' : '☆'}</button>
                            <button class="aa-btn danger" data-act="history-del" data-snap-id="${esc(h.id)}" style="font-size:11px; padding:2px 6px;" title="删除此快照">✕</button>
                        </td>
                    </tr>
                    `;
                }).join('')}
                </tbody>
            </table>
        </div>
        `;
    }

    async function saveCurrent() {
        if (state.busy) return;
        const label = prompt('给这一档算法加个标签（如：v8.52 air-safe-ratio 全压住，可留空）', '');
        const note = label !== null ? (prompt('补充说明（可留空）', '') || '') : '';
        if (label === null) return; // 用户取消第一个 prompt
        state.busy = true;
        setStatus('正在归档当前版本...');
        try {
            const resp = await API.i2Algo.archiveSaveCurrent(label || '', note);
            if (!resp || !resp.success) {
                setStatus((resp && resp.error) || '归档失败', 'bad');
                return;
            }
            await load();
            const v = shortVer(resp.item && resp.item.version);
            if (resp.reused) setStatus(`同 source_hash 已归档过，已更新备注：${v}`, 'good');
            else setStatus(`已归档：${v}`, 'good');
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), 'bad');
        } finally {
            state.busy = false;
        }
    }

    async function activate(id) {
        if (state.busy) return;
        const it = (state.archives || []).find(x => x.id === id);
        if (!it) return;
        if (it.dll_present === false) {
            if (!confirm('这一档没有 DLL 文件，切换后需要重新编译，确定继续？')) return;
        }
        if (!confirm(`切换到归档 ${shortVer(it.version)}（${id}）？\n切换前会自动备份当前为工作版本（可一键恢复）。`)) return;
        state.busy = true;
        setStatus(`正在切换到 ${shortVer(it.version)}...`);
        try {
            const resp = await API.i2Algo.archiveActivate(id);
            if (!resp || !resp.success) {
                setStatus((resp && resp.error) || '切换失败', 'bad');
                return;
            }
            await load();
            const reloadVer = (resp.reload && resp.reload.version) || it.version;
            setStatus(`已切换：${shortVer(reloadVer)}`, 'good');
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), 'bad');
        } finally {
            state.busy = false;
        }
    }

    async function restoreWorking() {
        if (state.busy || !state.workingPresent) return;
        if (!confirm('恢复成切换前的工作版本？\n（会覆盖当前正在使用的源码 + DLL，恢复后工作版本备份会清除）')) return;
        state.busy = true;
        setStatus('正在恢复工作版本...');
        try {
            const resp = await API.i2Algo.archiveRestoreWorking();
            if (!resp || !resp.success) {
                setStatus((resp && resp.error) || '恢复失败', 'bad');
                return;
            }
            await load();
            const v = (resp.reload && resp.reload.version) || '工作版本';
            setStatus(`已恢复：${shortVer(v)}`, 'good');
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), 'bad');
        } finally {
            state.busy = false;
        }
    }

    async function togglePin(id) {
        const it = (state.archives || []).find(x => x.id === id);
        if (!it) return;
        const next = !it.pinned;
        try {
            let label = null;
            if (next) {
                label = prompt('给这一档加个收藏备注（可留空）', it.label || '');
                if (label === null) return; // 取消
            }
            const resp = await API.i2Algo.archiveUpdateMeta(id, { pinned: next, label });
            if (!resp || !resp.success) {
                setStatus((resp && resp.error) || '操作失败', 'bad');
                return;
            }
            await load();
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), 'bad');
        }
    }

    async function editLabel(id) {
        const it = (state.archives || []).find(x => x.id === id);
        if (!it) return;
        const label = prompt('修改标签（留空清除标签）', it.label || '');
        if (label === null) return;
        try {
            const resp = await API.i2Algo.archiveUpdateMeta(id, { label });
            if (!resp || !resp.success) {
                setStatus((resp && resp.error) || '保存失败', 'bad');
                return;
            }
            await load();
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), 'bad');
        }
    }

    async function editNote(id) {
        const it = (state.archives || []).find(x => x.id === id);
        if (!it) return;
        const note = prompt('修改备注（留空清除备注）', it.note || '');
        if (note === null) return;
        try {
            const resp = await API.i2Algo.archiveUpdateMeta(id, { note });
            if (!resp || !resp.success) {
                setStatus((resp && resp.error) || '保存失败', 'bad');
                return;
            }
            await load();
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), 'bad');
        }
    }

    async function del(id) {
        const it = (state.archives || []).find(x => x.id === id);
        if (!it) return;
        if (!confirm(`永久删除归档 ${shortVer(it.version)}？\n此操作不可恢复。`)) return;
        try {
            const resp = await API.i2Algo.archiveDelete(id);
            if (!resp || !resp.success) {
                setStatus((resp && resp.error) || '删除失败', 'bad');
                return;
            }
            await load();
            setStatus(`已删除：${shortVer(it.version)}`, 'good');
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), 'bad');
        }
    }

    async function exportArchive(id) {
        const it = (state.archives || []).find(x => x.id === id);
        if (!it) return;
        const dest = prompt(
            `导出 ${shortVer(it.version)} 到目录\n（留空 = 默认 data/algo_archive/exports/${id}）`,
            ''
        );
        if (dest === null) return;
        const includeDll = confirm('要不要同时导出 DLL？\n确定 = 包含 DLL（推荐）\n取消 = 只导出 .c .h 源码');
        try {
            const resp = await API.i2Algo.archiveExport(id, dest || null, includeDll);
            if (!resp || !resp.success) {
                setStatus((resp && resp.error) || '导出失败', 'bad');
                return;
            }
            setStatus(`已导出 ${(resp.copied || []).length} 个文件 → ${resp.dest_dir}`, 'good');
            // 自动打开目录方便查看
            if (resp.dest_dir) {
                try {
                    await API.i2Algo.archiveOpenDir(); // 打开根目录的语义不太对, 这里直接 try 打开导出路径
                } catch (e) { /* ignore */ }
            }
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), 'bad');
        }
    }

    async function openDir(id) {
        try {
            const resp = await API.i2Algo.archiveOpenDir(id);
            if (!resp || !resp.success) {
                setStatus((resp && resp.error) || '打开失败', 'bad');
                return;
            }
            setStatus(`已打开：${resp.path}`, 'good');
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), 'bad');
        }
    }

    // ---------- Diff ----------
    function escDiff(s) {
        return String(s).replace(/[&<>]/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[ch]));
    }

    function renderDiffLines(diffText) {
        if (!diffText) return '<div class="empty">无差异</div>';
        const lines = diffText.split('\n');
        const out = [];
        for (let i = 0; i < lines.length; i++) {
            const ln = lines[i];
            if (i === lines.length - 1 && ln === '') break; // 末尾空行
            let cls = 'ln-ctx';
            if (ln.startsWith('+++') || ln.startsWith('---')) cls = 'ln-meta';
            else if (ln.startsWith('@@')) cls = 'ln-hunk';
            else if (ln.startsWith('+')) cls = 'ln-add';
            else if (ln.startsWith('-')) cls = 'ln-rm';
            out.push(`<span class="ln ${cls}">${escDiff(ln) || '&nbsp;'}</span>`);
        }
        return `<pre>${out.join('')}</pre>`;
    }

    function pickArchiveForDiff(promptText, defaultId = '') {
        const items = state.archives || [];
        if (!items.length) return null;
        const choices = ['current', ...items.map(it => it.id)];
        const list = items.map((it, i) => `${i + 1}. ${shortVer(it.version)} (${it.id})`).join('\n');
        const ans = prompt(
            `${promptText}\n\n输入版本 id 或序号 (1-${items.length})，或输入 'current' 表示当前工作版本：\n\n${list}`,
            defaultId
        );
        if (ans === null) return null;
        const trimmed = ans.trim();
        if (!trimmed) return null;
        if (trimmed.toLowerCase() === 'current') return 'current';
        const num = Number(trimmed);
        if (Number.isFinite(num) && num >= 1 && num <= items.length) {
            return items[num - 1].id;
        }
        if (choices.includes(trimmed)) return trimmed;
        alert(`无效的版本：${trimmed}`);
        return null;
    }

    async function openDiffAny() {
        const left = pickArchiveForDiff('选择"左侧"版本（旧）');
        if (!left) return;
        const right = pickArchiveForDiff('选择"右侧"版本（新）', 'current');
        if (!right) return;
        await openDiff(left, right);
    }

    async function openDiff(left, right) {
        setStatus(`正在生成 diff: ${left} vs ${right}...`);
        try {
            const resp = await API.i2Algo.archiveDiff(left, right, null, 5);
            if (!resp || !resp.success) {
                setStatus((resp && resp.error) || 'diff 失败', 'bad');
                return;
            }
            showDiffModal(resp);
            setStatus('', 'good');
        } catch (e) {
            setStatus(e && e.message ? e.message : String(e), 'bad');
        }
    }

    function showDiffModal(diffResult) {
        const mask = $('aa-diff-mask');
        if (!mask) return;
        const head = $('aa-diff-vs');
        const summary = $('aa-diff-summary');
        const filesEl = $('aa-diff-files');
        const paneEl = $('aa-diff-pane');
        const left = diffResult.left || {};
        const right = diffResult.right || {};
        if (head) head.textContent = `${left.label || left.id || '?'}  ⟶  ${right.label || right.id || '?'}`;
        const sum = diffResult.summary || {};
        if (summary) {
            summary.innerHTML = `
                <span class="pill">📁 ${esc(sum.files || 0)} 个文件</span>
                <span class="pill">✏ 改动文件 <b>${esc(sum.changed_files || 0)}</b></span>
                <span class="pill">+ <span class="add">${esc(sum.added || 0)}</span></span>
                <span class="pill">- <span class="rm">${esc(sum.removed || 0)}</span></span>
                <span class="pill" style="opacity:.6;">context = ${esc(diffResult.context || 3)} 行</span>
            `;
        }
        const items = diffResult.items || [];
        // 文件列表：改动的优先排序
        const sorted = items.slice().sort((a, b) => {
            if (a.identical !== b.identical) return a.identical ? 1 : -1;
            return (b.added + b.removed) - (a.added + a.removed);
        });
        if (filesEl) {
            filesEl.innerHTML = sorted.map((it, idx) => `
                <div class="aa-diff-file ${it.identical ? 'identical' : ''} ${idx === 0 ? 'active' : ''}" data-name="${esc(it.name)}">
                    <span class="name">${esc(it.name)}</span>
                    <span class="stat">${it.identical ? '一致' : `<span class="add">+${it.added}</span> <span class="rm">−${it.removed}</span>`}</span>
                </div>
            `).join('');
            filesEl.querySelectorAll('[data-name]').forEach(el => {
                el.addEventListener('click', () => {
                    filesEl.querySelectorAll('[data-name]').forEach(x => x.classList.remove('active'));
                    el.classList.add('active');
                    const name = el.dataset.name;
                    const it = items.find(x => x.name === name);
                    if (it) renderActiveDiff(paneEl, it);
                });
            });
        }
        if (paneEl) renderActiveDiff(paneEl, sorted[0] || items[0] || null);
        mask.classList.add('open');
    }

    function renderActiveDiff(paneEl, item) {
        if (!paneEl) return;
        if (!item) {
            paneEl.innerHTML = '<div class="empty">没有文件可对比</div>';
            return;
        }
        if (item.identical) {
            paneEl.innerHTML = `<div class="empty">✅ ${esc(item.name)} 完全一致</div>`;
            return;
        }
        paneEl.innerHTML = renderDiffLines(item.diff);
    }

    function closeDiff() {
        const mask = $('aa-diff-mask');
        if (mask) mask.classList.remove('open');
    }

    window.AlgoArchivePage = {
        async init() {
            $('aa-refresh')?.addEventListener('click', load);
            $('aa-save-current')?.addEventListener('click', saveCurrent);
            $('aa-restore-working')?.addEventListener('click', restoreWorking);
            $('aa-diff-any')?.addEventListener('click', openDiffAny);
            $('aa-diff-close')?.addEventListener('click', closeDiff);
            $('aa-diff-mask')?.addEventListener('click', (ev) => {
                if (ev.target && ev.target.id === 'aa-diff-mask') closeDiff();
            });
            document.addEventListener('keydown', _diffKeydownHandler);
            $('aa-open-root')?.addEventListener('click', async () => {
                try {
                    const resp = await API.i2Algo.archiveOpenDir();
                    if (!resp || !resp.success) {
                        setStatus((resp && resp.error) || '打开失败', 'bad');
                        return;
                    }
                    setStatus(`已打开：${resp.path}`, 'good');
                } catch (e) {
                    setStatus(e && e.message ? e.message : String(e), 'bad');
                }
            });
            await load();
        },
        destroy() {
            document.removeEventListener('keydown', _diffKeydownHandler);
        }
    };

    function _diffKeydownHandler(ev) {
        if (ev.key === 'Escape') {
            const mask = $('aa-diff-mask');
            if (mask && mask.classList.contains('open')) closeDiff();
        }
    }
})();
