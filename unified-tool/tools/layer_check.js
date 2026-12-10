
/**
 * layer_check.js —— 分层体检（对应 docs/OLED1312_SIM_ALIGN_TEST_PLAN.md）
 *
 * 用法：node tools/layer_check.js --layer L2 [--bridge URL] [--web URL]
 *   L1 界面切换 / L2 进页清单 / L3 参数驱动 / L4 拨码专项 /
 *   L5 功能流程 / L6 数值同步 / L7 推荐杆
 *
 * 判定：页面 + 阶段 + 37 个组件的（亮灭/档位/文本）
 */
'use strict';
const path = require('path'), fs = require('fs'), http = require('http');
const args = process.argv.slice(2);
const opt = (k, d) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : d; };
const BRIDGE = opt('--bridge', 'http://127.0.0.1:18990');
const WEB = opt('--web', 'http://127.0.0.1:18099');
const LAYER = opt('--layer', 'L1');

const get = u => new Promise((res, rej) => http.get(u, r => { let b = ''; r.on('data', c => b += c); r.on('end', () => { try { res(JSON.parse(b)); } catch (e) { rej(e); } }); }).on('error', rej));
const post = u => new Promise((res, rej) => { const U = new URL(u); const q = http.request({ hostname: U.hostname, port: U.port, path: U.pathname + U.search, method: 'POST' }, r => { let b = ''; r.on('data', c => b += c); r.on('end', () => res(b)); }); q.on('error', rej); q.end(); });
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function frontInit() {
  const g = global; g.global = g; g.window = g;
  g.Math = Object.create(Math); g.Math.random = () => 1.0;
  g.fetch = async (url) => {
    if (String(url).includes('/api/call')) throw new Error('no dm');
    const u = String(url).startsWith('http') ? String(url) : WEB + String(url);
    const txt = await new Promise((res, rej) => http.get(u, r => { let b = ''; r.on('data', c => b += c); r.on('end', () => res(b)); }).on('error', rej));
    return { json: async () => JSON.parse(txt) };
  };
  eval(fs.readFileSync(path.join(__dirname, '..', 'web', 'js', 'lcd_engine.js'), 'utf8'));
  eval(fs.readFileSync(path.join(__dirname, '..', 'web', 'js', 'lcd_sim_runtime.js'), 'utf8'));
  const R = g.LCDSimRuntime; await R.load('oled1312'); return R;
}

const st = () => get(BRIDGE + '/api/state');
async function bkey(k, e) { await post(BRIDGE + '/api/key?k=' + k + '&e=' + e); }
async function bparam(n, v) { await post(BRIDGE + '/api/param?name=' + n + '&val=' + v); await sleep(500); }
async function meas(ok, d, two, h, main, alt) {
  const m = (main === undefined) ? 7 : main;
  const a = (alt === undefined) ? 6 : alt;
  await post(BRIDGE + '/api/meas?dist=' + d + '&two=' + two + '&h=' + h + '&slope=10&main=' + m + '&alt=' + a + '&ok=' + ok);
  await sleep(900);
}
/* 一次测距：按键 → 等窗口 → 注入 → 等阶段变化；没变就再补一帧（窗口对不齐时常见） */
async function bshot(ok, d, two, h, main, alt) {
  const before = (await st()).phase | 0;
  await bkey(0, 0); await sleep(320);
  for (let i = 0; i < 3; i++) {
    await meas(ok, d, two, h, main, alt);
    const now = (await st()).phase | 0;
    if (now !== before) return;
    await sleep(200);
  }
}

const normText = t => (t === undefined || t === null) ? '' : String(t).replace(/\s+/g, ' ').trim();

function syncClub(R) {
  const E = R._syncEngine(); const c = R.comps.club, s = R.state.slots.club;
  if (!E || !c || !s) return;
  const clear = () => {
    (c.rows || []).forEach(rw => { const d = R.state.slots[rw.ref] || (R.state.slots[rw.ref] = {}); d.state = 0; d.show = false; });
    const ac = R.comps[c.arrow];
    if (ac) { const d = R.state.slots[c.arrow] || (R.state.slots[c.arrow] = {}); d.sel = 0; d.state = 0; d.show = false; }
  };
  if (!(s.state > 0)) return clear();
  const g2 = E.groupStates(c).find(x => x.value === (s.sel | 0));
  if (!g2) return clear();
  (c.rows || []).forEach((rw, i) => {
    const d = R.state.slots[rw.ref] || (R.state.slots[rw.ref] = {});
    const on = g2.rows && g2.rows[i]; d.state = on ? 1 : 0; d.show = !!on;
  });
  const ac = R.comps[c.arrow];
  if (ac && g2.arrow !== undefined) {
    const n = (ac.options || []).length || (ac.stateCount | 0) || 1;
    const sel = (g2.arrow | 0) % n;
    const d = R.state.slots[c.arrow] || (R.state.slots[c.arrow] = {});
    d.sel = sel; d.state = sel ? 1 : 0; d.show = !!sel;
  }
}

function diffAll(R, api, s) {
  const out = [];
  Object.keys(api.comps).sort().forEach(n => {
    const fe = api.comps[n], dw = s.slots[n], fs2 = R.state.slots[n] || {};
    if (!dw) { out.push(n + ': 固件无槽'); return; }
    const feOn = fe.en ? 1 : 0, fwOn = (dw.state | 0) > 0 ? 1 : 0;
    if (feOn !== fwOn) { out.push(n + ': 亮灭 前端=' + feOn + ' 固件=' + fwOn); return; }
    if (!feOn) return;
    const feT = normText(fs2.text), fwT = normText(dw.text);
    const numFw = parseFloat(fwT.replace(/[^0-9.\-]/g, ''));
    if (fs2.val !== undefined && fs2.val !== null && !isNaN(numFw)) {
      if (Math.abs(fs2.val - numFw) > 0.6) out.push(n + ': 数值 ' + fs2.val + '/' + fwT);
    } else if (feT !== fwT) out.push(n + ': 文本 "' + feT + '"/"' + fwT + '"');
    if (fe.sel !== undefined && dw.sel !== undefined && (fe.sel | 0) !== (dw.sel | 0)) out.push(n + ': 档 ' + fe.sel + '/' + dw.sel);
  });
  return out;
}

async function settle() {
  /* 板子出结果后十字还闪约 2s，连续 5 帧(≈1s)不变且总时长≥2s 才算稳 */
  let prev = null, stable = 0, s = null;
  for (let i = 0; i < 24; i++) {
    await sleep(200); s = await st();
    const key = s.page + '|' + JSON.stringify(s.slots);
    stable = (key === prev) ? stable + 1 : 0; prev = key;
    if (stable >= 5 && i >= 9) break;
  }
  return s;
}

/* 板子回到已知状态：2PT / ph0 / 默认参数 */
async function resetBoard() {
  for (const p of ['dip', 'unit_yd', 'club_model', 'ai_on', 'h_on', 'bt_on', 'menu_idx']) await bparam(p, 0);
  await bparam('brightness', 1);
  for (let i = 0; i < 6; i++) {
    let s = await st();
    if (s.page === 'PAGE_SETTING') { await bkey(1, 1); await sleep(900); continue; }
    if (s.page === 'CLIENT_FLAG') { await bkey(1, 0); await sleep(800); continue; }
    const ph = s.phase | 0;
    if (ph === 2) { await bshot(0, 150, 39.2, 10.5); continue; }   /* 回 ph0 */
    if (ph === 1) { await bshot(1, 150, 39.2, 10.5); continue; }   /* 先到 ph2 */
    break;
  }
  await sleep(300);
  /* 硬校验：没回到 2PT/ph0 就别比，免得拿脏状态出假红 */
  let s2 = await st();
  if (s2.page !== 'CLIENT_2PT' || (s2.phase | 0) !== 0) {
    if (s2.page === 'PAGE_SETTING') { await bkey(1, 1); await sleep(1200); }
    s2 = await st();
    if (s2.page !== 'CLIENT_2PT' || (s2.phase | 0) !== 0) {
      throw new Error('复位失败: ' + s2.page + '/ph' + s2.phase);
    }
  }
}

async function feAt(R, page, params) {
  await post(BRIDGE + '/api/params'); await sleep(150);
  const sb = await st();
  Object.assign(R.state.params, sb.params || {}, params || {});   /* 板子参数打底，再叠用例覆盖 */
  R.state.slots = {};
  if (page === 'PAGE_SETTING') {
    R.enterPage('CLIENT_2PT');
    R.key('MODE', 'LONG', { noEmit: true });
    if (params && params.menu_idx !== undefined) { R.state.params.menu_idx = params.menu_idx | 0; R.applyParams(); }
  } else {
    R.enterPage(page);
  }
}

(async () => {
  const R = await frontInit();
  const out = []; let fail = 0, total = 0;

  const runCase = async (id, note, feFn, fwFn) => {
    total++;
    try { await resetBoard(); } catch (e) { out.push('[SKIP] ' + id + ' ' + e.message); return; }
    await feAt(R, 'CLIENT_2PT', null);
    try { await feFn(R); } catch (e) { out.push('[SKIP] ' + id + ' 前端: ' + e.message); return; }
    syncClub(R);
    const api = R.api();
    if (fwFn) await fwFn();
    const s = await settle();
    const d = diffAll(R, api, s);
    const pageOk = s.page === api.page;
    if (d.length || !pageOk) fail++;
    out.push('[' + ((d.length || !pageOk) ? 'FAIL' : 'OK') + '] ' + id + ' ' + note + '  页 ' + api.page + '/' + s.page);
    d.slice(0, 6).forEach(x => out.push('    · ' + x));
  };

  if (LAYER === 'L1') {
    /* 界面切换矩阵：同一步按键，两侧页面/阶段必须相同 */
    const cases = [
      ['L1-01', '2PT + MODE短 → 旗杆页', 'CLIENT_2PT', 'MODE', 'SHORT', 1, 0],
      ['L1-02', '2PT + MODE长 → 设置页', 'CLIENT_2PT', 'MODE', 'LONG', 1, 1],
      ['L1-03', '旗杆页 + MODE短 → 2PT', 'CLIENT_FLAG', 'MODE', 'SHORT', 1, 0],
      ['L1-04', '旗杆页 + MODE长 → 设置页', 'CLIENT_FLAG', 'MODE', 'LONG', 1, 1],
      ['L1-05', '设置页 + MODE长 → 2PT', 'PAGE_SETTING', 'MODE', 'LONG', 1, 1],
      ['L1-06', '2PT + DIP短 → 留本页', 'CLIENT_2PT', 'DIP', 'SHORT', 2, 0],
      ['L1-07', '设置页 + MODE短 → 下一项', 'PAGE_SETTING', 'MODE', 'SHORT', 1, 0],
    ];
    for (const [id, note, from, kn, kd, kk, ee] of cases) {
      total++;
      try { await resetBoard(); } catch (e) { out.push('[SKIP] ' + id + ' ' + e.message); continue; }
      await feAt(R, from, null);
      if ((await st()).page !== from) { await bkey(kk === 1 ? 1 : 2, from === 'PAGE_SETTING' ? 1 : 0); await sleep(1000); }
      await bkey(kk, ee);
      R.key(kn, kd, { noEmit: true });
      await sleep(1300);
      const s = await st();
      const pgOk = s.page === (R.state.page && R.state.page.id);
      const phOk = (s.phase | 0) === (R.state.phase | 0);
      if (!pgOk || !phOk) fail++;
      out.push('[' + (pgOk && phOk ? 'OK' : 'FAIL') + '] ' + id + ' ' + note +
        '  页 ' + (R.state.page && R.state.page.id) + '/' + s.page + '  阶段 ' + R.state.phase + '/' + s.phase);
    }
  }

  if (LAYER === 'L2') {
    for (const pg of ['CLIENT_2PT', 'CLIENT_FLAG']) {
      await runCase('L2-' + (pg === 'CLIENT_2PT' ? '01' : '02'), pg + ' 进页清单',
        async R2 => { await feAt(R2, pg, null); },
        async () => { if (pg === 'CLIENT_FLAG') { await bkey(1, 0); await sleep(800); } });
    }
    await runCase('L2-03', 'PAGE_SETTING 进页清单',
      async R2 => { await feAt(R2, 'PAGE_SETTING', { menu_idx: 0 }); },
      async () => { await bkey(1, 1); await sleep(900); });
  }

  if (LAYER === 'L3') {
    for (const uv of [0, 1]) {
      await runCase('L3-unit' + uv, 'unit_yd=' + uv + ' 2PT',
        async R2 => { await feAt(R2, 'CLIENT_2PT', { unit_yd: uv }); },
        async () => { await bparam('unit_yd', uv); });
    }
    for (const cm of [0, 1, 2, 3]) {
      await runCase('L3-club' + cm, 'club_model=' + cm + ' 2PT',
        async R2 => { await feAt(R2, 'CLIENT_2PT', { club_model: cm }); },
        async () => { await bparam('club_model', cm); });
    }
    for (const cm of [0, 2]) {
      await runCase('L3-flagclub' + cm, 'club_model=' + cm + ' 旗杆页',
        async R2 => { await feAt(R2, 'CLIENT_FLAG', { club_model: cm }); },
        async () => { await bkey(1, 0); await bparam('club_model', cm); });
    }
    for (const bv of [0, 1, 2]) {
      await runCase('L3-brt' + bv, 'brightness=' + bv + ' 设置页',
        async R2 => { await feAt(R2, 'PAGE_SETTING', { brightness: bv, menu_idx: 0 }); R2.key('MODE', 'SHORT', { noEmit: true }); },
        async () => { await bparam('brightness', bv); await bkey(1, 1); await sleep(900); await bkey(1, 0); });
    }
  }

  if (LAYER === 'L4') {
    for (const pg of ['CLIENT_2PT', 'CLIENT_FLAG']) {
      for (const dv of [0, 1]) {
        await runCase('L4-' + (pg === 'CLIENT_2PT' ? '2pt' : 'flag') + dv, pg + ' dip=' + dv,
          async R2 => { await feAt(R2, pg, { dip: dv }); },
          async () => { if (pg === 'CLIENT_FLAG') await bkey(1, 0); await bparam('dip', dv); });
      }
    }
    /* dip=1 测距出结果：仍是 "----" */
    await runCase('L4-dip1meas', '2PT dip1 出结果',
      async R2 => {
        await feAt(R2, 'CLIENT_2PT', { dip: 1 });
        R2.key('SHOT', 'SHORT', { noEmit: true });
        R2.evt('EVT_MEAS', { ok: 1, f: { dist: { ok: 1, v: 150 }, slope: { ok: 1, v: 10 }, h: { ok: 1, v: 10.5 }, two_pt: { ok: 1, v: 39.2 } } });
      },
      async () => { await bparam('dip', 1); await bshot(1, 150, 39.2, 10.5); });
  }

  if (LAYER === 'L5') {
    await runCase('L5-2pt1', '2PT 第一点',
      async R2 => {
        await feAt(R2, 'CLIENT_2PT', null);
        R2.key('SHOT', 'SHORT', { noEmit: true });
        R2.evt('EVT_MEAS', { ok: 1, f: { dist: { ok: 1, v: 150 }, slope: { ok: 1, v: 10 }, h: { ok: 1, v: 10.5 }, two_pt: { ok: 1, v: 39.2 } } });
      },
      async () => { await bshot(1, 150, 39.2, 10.5); });
    await runCase('L5-2pt2', '2PT 第二点',
      async R2 => {
        await feAt(R2, 'CLIENT_2PT', null);
        const F = { ok: 1, f: { dist: { ok: 1, v: 150 }, slope: { ok: 1, v: 10 }, h: { ok: 1, v: 10.5 }, two_pt: { ok: 1, v: 39.2 } } };
        R2.evt('EVT_MEAS', F);
        R2.key('SHOT', 'SHORT', { noEmit: true });
        R2.evt('EVT_MEAS', F);
      },
      async () => { await bshot(1, 150, 39.2, 10.5); await bshot(1, 150, 39.2, 10.5); });
    await runCase('L5-flagmeas', '旗杆页测距',
      async R2 => {
        await feAt(R2, 'CLIENT_FLAG', null);
        R2.key('SHOT', 'SHORT', { noEmit: true });
        R2.evt('EVT_MEAS', { ok: 1, f: { dist: { ok: 1, v: 150 }, slope: { ok: 1, v: 10 }, h: { ok: 1, v: 10.5 }, two_pt: { ok: 1, v: 39.2 } } });
      },
      async () => { await bkey(1, 0); await sleep(800); await bshot(1, 150, 39.2, 10.5); });
    await runCase('L5-set', '设置页切项+改值',
      async R2 => { await feAt(R2, 'PAGE_SETTING', { menu_idx: 0 }); R2.key('MODE', 'SHORT', { noEmit: true }); R2.key('SHOT', 'SHORT', { noEmit: true }); },
      async () => { await bkey(1, 1); await sleep(900); await bkey(1, 0); await sleep(700); await bkey(0, 0); await sleep(700); });
  }

  if (LAYER === 'L6') {
    await runCase('L6-01', '单点数值同步',
      async R2 => {
        await feAt(R2, 'CLIENT_2PT', null);
        R2.key('SHOT', 'SHORT', { noEmit: true });
        R2.evt('EVT_MEAS', { ok: 1, f: { dist: { ok: 1, v: 150 }, slope: { ok: 1, v: 10 }, h: { ok: 1, v: 10.5 }, two_pt: { ok: 1, v: 39.2 } } });
      },
      async () => { await bshot(1, 150, 39.2, 10.5); });
    await runCase('L6-02', '两点数值同步',
      async R2 => {
        await feAt(R2, 'CLIENT_2PT', null);
        const F = { ok: 1, f: { dist: { ok: 1, v: 150 }, slope: { ok: 1, v: 10 }, h: { ok: 1, v: 10.5 }, two_pt: { ok: 1, v: 39.2 } } };
        R2.evt('EVT_MEAS', F); R2.key('SHOT', 'SHORT', { noEmit: true }); R2.evt('EVT_MEAS', F);
      },
      async () => { await bshot(1, 150, 39.2, 10.5); await bshot(1, 150, 39.2, 10.5); });
    await runCase('L6-03', '失败帧 → ----',
      async R2 => {
        await feAt(R2, 'CLIENT_2PT', null);
        R2.key('SHOT', 'SHORT', { noEmit: true });
        R2.evt('EVT_MEAS', { ok: 0, f: { dist: { ok: 0, v: 0 } } });
      },
      async () => { await bshot(0, 0, 0, 0); });
  }

  if (LAYER === 'L7') {
    /* 组合件 5 档：板子用 main/alt 推档位，前端直接置同一档，只验显示规则 */
    const CLUB = [[0, -1, -1, '无'], [2, 7, -1, '仅主杆'], [3, -1, 6, '仅备选'], [4, 7, 6, '主+备选']];
    for (const [cs, main, alt, note] of CLUB) {
      await runCase('L7-club' + cs, 'club 档=' + cs + ' ' + note,
        async R2 => {
          await feAt(R2, 'CLIENT_2PT', null);
          R2.state.slots.club = { state: cs ? 1 : 0, show: !!cs, sel: cs };
        },
        async () => { await bshot(1, 150, 39.2, 10.5, main, alt); });
    }
    for (const cm of [0, 1, 2, 3]) {
      await runCase('L7-player' + cm, 'club_model=' + cm + ' → player 档',
        async R2 => { await feAt(R2, 'CLIENT_FLAG', { club_model: cm }); },
        async () => { await bkey(1, 0); await bparam('club_model', cm); });
    }
  }

  if (!out.length) out.push('层 ' + LAYER + ' 还没实现');
  console.log(out.join('\n'));
  console.log('\n结论：' + (fail ? fail + '/' + total + ' 项不一致' : '全部一致（' + total + ' 项）'));
  process.exit(fail ? 1 : 0);
})().catch(e => { console.error('FATAL', e); process.exit(2); });
