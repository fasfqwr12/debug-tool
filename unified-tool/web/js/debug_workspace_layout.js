(function () {
    'use strict';

    const TOOLBAR_POS_KEY = 'toolbar_pos_v2';
    const DMP_POS_KEY = 'debug_measure_panel_pos_v2';
    const ATP_POS_KEY = 'algo_trace_panel_pos_v2';

    const Layout = {
        _applying: false,
        _bound: false,

        init() {
            if (this._bound) return;
            this._bound = true;
            this.resetSavedPositions();
            window.addEventListener('resize', () => this.applySoon());
            document.addEventListener('DOMContentLoaded', () => this.applySoon());
        },

        applySoon() {
            window.requestAnimationFrame(() => this.apply());
        },

        resetSavedPositions() {
            try {
                localStorage.removeItem('toolbar_pos');
                localStorage.removeItem(DMP_POS_KEY);
                localStorage.removeItem(ATP_POS_KEY);
            } catch (e) {}
        },

        apply() {
            if (this._applying) return;
            this._applying = true;
            try {
                const vw = Math.max(760, window.innerWidth || 1440);
                const vh = Math.max(560, window.innerHeight || 900);
                const margin = 8;
                const gap = 8;
                const top = 86;
                const bottom = 10;

                const toolbar = document.getElementById('device-toolbar');
                const dmp = window.DebugMeasurePanel && window.DebugMeasurePanel._root;
                const atp = window.AlgoTracePanel && window.AlgoTracePanel._root;

                const toolbarVisible = toolbar && toolbar.style.display !== 'none';
                const dmpVisible = dmp && dmp.style.display !== 'none';
                const atpVisible = atp && atp.style.display !== 'none';
                const toolbarManual = toolbarVisible && toolbar.dataset.manualSize === '1';

                if (vw >= 1280) {
                    const leftW = Math.max(520, Math.min(720, Math.floor(vw * 0.47)));
                    const rightX = margin + leftW + gap;
                    const rightW = vw - rightX - margin;
                    const toolbarH = (toolbarVisible && !toolbarManual) ? Math.min(210, Math.max(120, Math.floor(vh * 0.20))) : 0;
                    const algoTop = (toolbarVisible && !toolbarManual) ? top + toolbarH + gap : top;
                    const fullH = vh - top - bottom;

                    this._place(dmp, margin, top, leftW, fullH);
                    if (toolbarVisible && !toolbarManual) {
                        this._place(toolbar, rightX, top, rightW, toolbarH);
                        toolbar.classList.add('debug-workspace-toolbar');
                    } else if (toolbarVisible) {
                        toolbar.classList.add('debug-workspace-toolbar');
                    }
                    this._place(atp, rightX, algoTop, rightW, vh - algoTop - bottom);
                } else if (vw >= 980) {
                    const toolbarH = (toolbarVisible && !toolbarManual) ? 170 : 0;
                    const rowTop = (toolbarVisible && !toolbarManual) ? top + toolbarH + gap : top;
                    const colW = Math.floor((vw - margin * 2 - gap) / 2);

                    if (toolbarVisible && !toolbarManual) {
                        this._place(toolbar, margin, top, vw - margin * 2, toolbarH);
                        toolbar.classList.add('debug-workspace-toolbar');
                    } else if (toolbarVisible) {
                        toolbar.classList.add('debug-workspace-toolbar');
                    }
                    this._place(dmp, margin, rowTop, colW, vh - rowTop - bottom);
                    this._place(atp, margin + colW + gap, rowTop, vw - margin * 2 - colW - gap, vh - rowTop - bottom);
                } else {
                    const toolbarH = (toolbarVisible && !toolbarManual) ? 180 : 0;
                    const panelH = Math.max(260, Math.floor((vh - top - toolbarH - gap * 2 - bottom) / 2));
                    let y = top;
                    if (toolbarVisible && !toolbarManual) {
                        this._place(toolbar, margin, y, vw - margin * 2, toolbarH);
                        toolbar.classList.add('debug-workspace-toolbar');
                        y += toolbarH + gap;
                    } else if (toolbarVisible) {
                        toolbar.classList.add('debug-workspace-toolbar');
                    }
                    this._place(dmp, margin, y, vw - margin * 2, panelH);
                    y += panelH + gap;
                    this._place(atp, margin, y, vw - margin * 2, vh - y - bottom);
                }
            } finally {
                this._applying = false;
            }
        },

        _place(el, left, top, width, height) {
            if (!el || el.style.display === 'none') return;
            const minHeight = el.id === 'device-toolbar' ? 96 : 220;
            el.style.left = Math.round(left) + 'px';
            el.style.right = 'auto';
            el.style.top = Math.round(top) + 'px';
            el.style.width = Math.max(320, Math.round(width)) + 'px';
            el.style.height = Math.max(minHeight, Math.round(height)) + 'px';
            el.style.maxWidth = 'none';
            el.style.maxHeight = 'none';
            el.style.resize = el.id === 'device-toolbar' ? 'both' : 'none';
        },
    };

    window.DebugWorkspaceLayout = Layout;
    Layout.init();
})();
