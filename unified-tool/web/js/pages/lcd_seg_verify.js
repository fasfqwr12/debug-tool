/**
 * lcd_seg_verify.js -- 屏段验收页
 *
 * 用途：证明"项目 → 屏幕版本 → 段 → 切图"这条链真的通了，而不只是画得像。
 * 依赖后端 screen_segment_render 合成 SVG，前端不自己画段。
 *
 * 验收动作：
 *   1. 选项目 → 顶部横幅显示 项目 | 屏 | 版本 | 段数
 *   2. 左侧点单段 → 画布只亮该段
 *   3. 「逐段扫一遍」→ 76 段逐个点亮，统计成功/失败
 *   4. 角色按钮 → 按 bindings.json 的角色取段集点亮（S9 圆 / S10 四臂）
 */
(function (global) {
    'use strict';

    var lit = new Set();
    var allSegs = [];

    function ctx() { return global.LcdProjectContext; }

    function info(msg) {
        var el = document.getElementById('sv-info');
        if (el) el.textContent = msg;
    }
    function msg(text, color) {
        var el = document.getElementById('sv-msg');
        if (el) { el.textContent = text; el.style.color = color || 'var(--text-muted)'; }
    }

    function render() {
        var c = ctx();
        if (!c) { info('LcdProjectContext 未加载'); return; }
        var ids = Array.from(lit);
        c.renderSegments(ids).then(function (res) {
            if (!res || res.success === false) {
                info('渲染失败: ' + ((res && res.error) || '未知'));
                return;
            }
            var stage = document.getElementById('sv-stage');
            if (stage) stage.innerHTML = res.svg || '';
            var bright = (res.svg || '').split('#00ff88').length - 1;
            info(
                '项目: ' + c.current().deviceId + '\n' +
                '屏: ' + res.screenId + ' @ ' + res.version + '\n' +
                '点亮: ' + (res.lit.length ? res.lit.join(', ') : '(无)') +
                '  形状数: ' + bright +
                (res.unknown && res.unknown.length ? '\n未知段: ' + res.unknown.join(', ') : '')
            );
        });
    }

    function buildList(segs) {
        var box = document.getElementById('sv-seglist');
        if (!box) return;
        box.innerHTML = '';
        allSegs = Object.keys(segs || {});
        var cnt = document.getElementById('sv-count');
        if (cnt) cnt.textContent = '(' + allSegs.length + ')';
        allSegs.forEach(function (name) {
            var d = document.createElement('div');
            d.className = 'sv-seg';
            d.textContent = name;
            d.dataset.seg = name;
            d.onclick = function () { toggle(name); };
            box.appendChild(d);
        });
    }

    function syncList() {
        document.querySelectorAll('#sv-seglist .sv-seg').forEach(function (el) {
            el.classList.toggle('on', lit.has(el.dataset.seg));
        });
    }

    function toggle(name) {
        if (lit.has(name)) lit.delete(name); else lit.add(name);
        syncList();
        render();
    }

    function clear() {
        lit.clear(); syncList(); render(); msg('');
    }

    function all() {
        lit = new Set(allSegs); syncList(); render();
        msg('已全选 ' + allSegs.length + ' 段', '#00ff88');
    }

    /** 逐段扫一遍：每段单独点亮，统计失败项 */
    function runSweep() {
        var c = ctx();
        if (!c || !allSegs.length) { msg('无段可扫', '#ff6b6b'); return; }
        var fails = [], i = 0;
        msg('扫描中 0/' + allSegs.length, '#ffd93d');
        function step() {
            if (i >= allSegs.length) {
                msg(fails.length
                    ? '扫描完成，失败 ' + fails.length + ': ' + fails.join(',')
                    : '扫描完成：' + allSegs.length + '/' + allSegs.length + ' 全部可单独点亮',
                    fails.length ? '#ff6b6b' : '#00ff88');
                info('逐段扫描结果\n成功: ' + (allSegs.length - fails.length) + '/' + allSegs.length +
                     (fails.length ? '\n失败: ' + fails.join(', ') : ''));
                return;
            }
            var name = allSegs[i++];
            c.renderSegments([name]).then(function (res) {
                var bright = res && res.svg ? (res.svg.split('#00ff88').length - 1) : 0;
                if (!res || !res.success || bright === 0) fails.push(name);
                msg('扫描中 ' + i + '/' + allSegs.length, '#ffd93d');
                setTimeout(step, 0);
            });
        }
        step();
    }

    function pickRole(role) {
        var c = ctx();
        var s = c && c.current();
        var segs = s && s.roles && s.roles[role] && s.roles[role].segments;
        if (!segs || !segs.length) { msg('项目未定义角色 ' + role, '#ffd93d'); return; }
        lit = new Set(segs);
        syncList();
        render();
        msg('角色 ' + role + ' → ' + segs.join(', '), '#00ff88');
    }

    function init() {
        var c = ctx();
        if (!c) { info('LcdProjectContext 未加载'); return; }
        c.mountBadge('sv-badge');

        // 跟随全局设备选择器
        var dev = null;
        try {
            dev = global.DeviceConfigManager && global.DeviceConfigManager.getCurrentDevice
                ? global.DeviceConfigManager.getCurrentDevice() : null;
        } catch (e) { /* 忽略 */ }
        if (!dev) { info('请先在顶部选择设备/项目'); return; }

        c.resolve(dev, true).then(function () {
            buildList(c.segments());
            render();
        });

        if (global.DeviceConfigManager && global.DeviceConfigManager.subscribe) {
            global.DeviceConfigManager.subscribe('device-changed', function () {
                var d = global.DeviceConfigManager.getCurrentDevice();
                if (!d || d === c.current().deviceId) return;
                lit.clear();
                c.resolve(d, true).then(function () {
                    buildList(c.segments());
                    render();
                });
            });
        }
    }

    global.SegVerify = {
        init: init,
        all: all,
        clear: clear,
        runSweep: runSweep,
        pickRole: pickRole
    };
    console.log('[SegVerify] installed');
})(window);
