/* ============================================================
 * check_layers.js —— 分层依赖检查（越界即 FAIL）
 * 用法：node tools/check_layers.js <ui目录>
 * 规则见 docs/OLED1312_固件界面层_移植计划_v0.1.md 第 2 章
 * ============================================================ */
'use strict';
const fs = require('fs');
const path = require('path');

const root = process.argv[2] || process.cwd();
const RULES = [
    /* 任何 ui/ 文件都不许碰老 UI 与业务内部头 */
    { dir: '', forbid: ['Interface_Display.h', 'GUI_List.h', 'GUI_app.h', 'Client_app.h',
                        'Sys_app.h', 'Digital_Display.h', 'LCD.h'] },
    /* 页面层：只认契约头 */
    { dir: 'pages', forbid: ['meas_FPGA.h', 'meas_stub_internal.h', 'golf_recommend.c',
                             'param_store.h', 'oled1312_drv.c'] },
    /* 测距层：不许碰显示 */
    { dir: 'meas', forbid: ['ui_page.h', 'ui_drv.h', 'oled1312_cfg.h', 'oled1312_proto.h'] },
    /* 驱动层：不许碰页面与测距 */
    { dir: 'drv', forbid: ['ui_page.h', 'meas_api.h', 'golf_recommend.h'] }
];

function walk(dir, out) {
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
        const p = path.join(dir, e.name);
        if (e.isDirectory()) walk(p, out);
        else if (/\.(c|h)$/.test(e.name)) out.push(p);
    }
    return out;
}

const files = fs.existsSync(root) ? walk(root, []) : [];
const bad = [];
const includes = /#\s*include\s*[<"]([^>"]+)[>"]/g;

for (const f of files) {
    const rel = path.relative(root, f).replace(/\\/g, '/');
    const text = fs.readFileSync(f, 'utf8');
    let m;
    while ((m = includes.exec(text))) {
        const inc = m[1];
        for (const r of RULES) {
            if (r.dir && !rel.startsWith(r.dir + '/')) continue;
            if (r.forbid.includes(inc)) bad.push(`${rel} → ${inc}（违反 ${r.dir || 'ui/*'} 规则）`);
        }
    }
}

if (bad.length) {
    console.log('✗ 分层越界 ' + bad.length + ' 处：');
    bad.forEach(b => console.log('  ' + b));
    process.exit(1);
}
console.log(`✓ 分层检查通过（${files.length} 个文件，0 处越界）`);
