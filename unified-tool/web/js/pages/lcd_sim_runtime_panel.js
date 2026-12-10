/* lcd_sim_runtime_panel.js — 把仿真按键面板挂到 lcd_simulator 页面
 * 依赖：js/lcd_sim_runtime.js（LCDSimRuntime）
 * 说明：不新建独立页面，只在现成的 LCD 仿真页加一块浮层面板
 */
(function () {
    'use strict';

    const PANEL_ID = 'simrt-panel';

    function buildPanel() {
        if (document.getElementById(PANEL_ID)) return true;
        const wrap = document.createElement('div');
        wrap.id = PANEL_ID;
        wrap.style.cssText = 'position:fixed;right:12px;bottom:12px;z-index:9999;background:#141420;' +
            'border:1px solid #2a2a3a;border-radius:8px;padding:10px;font-size:12px;color:#c9d1d9;width:260px;' +
            'box-shadow:0 6px 20px rgba(0,0,0,.4);';
        wrap.innerHTML = `
          <div style="font-weight:700;margin-bottom:6px;color:#00ff88;">仿真按键（4 键）</div>
          <div style="display:flex;gap:6px;margin-bottom:6px;">
            <button data-simkey="SHOT" style="flex:1">SHOT</button>
            <button data-simkey="MODE" style="flex:1">模式</button>
          </div>
          <div style="display:flex;gap:6px;margin-bottom:6px;">
            <button data-simkey="SLOPE" style="flex:1">坡度</button>
            <button data-simkey="AI" style="flex:1">AI</button>
          </div>
          <div style="display:flex;gap:6px;margin-bottom:6px;">
            <button data-simlong="SHOT" style="flex:1;font-size:11px">SHOT长按</button>
            <button data-simlong="MODE" style="flex:1;font-size:11px">模式长按</button>
          </div>
          <div id="simrt-params" style="margin:6px 0;font-family:monospace;font-size:11px;color:#4ade80;"></div>
          <div id="simrt-log" style="max-height:140px;overflow:auto;font-family:monospace;font-size:10px;
               color:#8b949e;border-top:1px solid #2a2a3a;padding-top:4px;"></div>`;
        document.body.appendChild(wrap);
        return true;
    }

    function start() {
        const R = window.LCDSimRuntime;
        if (!R) { console.warn('[simrt] LCDSimRuntime 未加载'); return; }
        buildPanel();

        const draw = () => {
            const p = document.getElementById('simrt-params');
            if (p) p.textContent = Object.keys(R.state.params).map(k => k + '=' + R.state.params[k]).join('  ');
            const l = document.getElementById('simrt-log');
            if (l) {
                l.innerHTML = R.state.log.slice(-14).map(x => '<div>' + x + '</div>').join('');
                l.scrollTop = l.scrollHeight;
            }
            try {
                if (window.LCDSimulator && window.LCDSimulator.updateFromBuffer) {
                    window.LCDSimulator.updateFromBuffer(Array.from(R.buildFrame()));
                }
            } catch (e) { /* 画布未就绪时忽略 */ }
        };

        const bind = () => {
            document.querySelectorAll('[data-simkey]').forEach(b => {
                if (b._simBound) return;
                b._simBound = true;
                b.addEventListener('click', () => { R.key(b.dataset.simkey); draw(); });
            });
            document.querySelectorAll('[data-simlong]').forEach(b => {
                if (b._simBound) return;
                b._simBound = true;
                b.addEventListener('click', () => { R.key(b.dataset.simlong, 'LONG2S'); draw(); });
            });
        };

        R.load()
            .then(() => { R.reset(); R.enterPage('CLIENT_FLAG'); bind(); draw(); console.log('[simrt] ready'); })
            .catch(e => {
                console.error('[simrt] load fail', e);
                const p = document.getElementById('simrt-params');
                if (p) p.textContent = '配置加载失败：' + e.message;
            });
    }

    window.SimRuntimePanel = { start: start };

    // 页面脚本可能早于容器注入，轮询等待
    let tries = 0;
    const timer = setInterval(() => {
        tries++;
        const host = document.getElementById('sim-lcd-canvas') || document.body;
        if (window.LCDSimRuntime && host && (tries > 3 || document.getElementById('simrt-panel') || tries >= 20)) {
            clearInterval(timer);
            start();
        }
        if (tries >= 40) clearInterval(timer);
    }, 250);
})();
