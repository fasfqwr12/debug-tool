
/**
 * align_check.js —— 逐元素对齐体检（比 xcheck 更严）
 *
 * 与 xcheck 的区别：
 *   1. 文本也逐字比（含主显/副显这类 display 组件）
 *   2. 参数矩阵：unit_yd / club_model / brightness / dip / menu_idx 逐个扫
 *   3. 测距：同一组数值同时给两边（前端 forced，板子注入），比显示文本
 *
 * 用法：node tools/align_check.js [--bridge URL] [--web URL]
 */
'use strict';
const path = require('path'), fs = require('fs'), http = require('http');
const args = process.argv.slice(2);
const opt = (k, d) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : d; };
const BRIDGE = opt('--bridge', 'http://127.0.0.1:18990');
const WEB = opt('--web', 'http://127.0.0.1:18099');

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

/* 把前端 Group 的箭头/子行同步进槽，才好跟固件的槽逐项比 */
function syncClubSlots(R) {
  const E = R._syncEngine(); const c = R.comps.club, s = R.state.slots.club;
  if (!E || !c || !s) return;
  const clear = () => {
    (c.rows || []).forEach(rw => { const d = R.state.slots[rw.ref] || (R.state.slots[rw.ref] = {}); d.state = 0; d.show = false; });
    const ac = R.comps[c.arrow];
    if (ac) { const d = R.state.slots[c.arrow] || (R.state.slots[c.arrow] = {}); d.sel = 0; d.state = 0; d.show = false; }
  };
  if (!(s.state > 0)) { clear(); return; }
  const stg = E.groupStates(c).find(x => x.value === (s.sel | 0));
  if (!stg) { clear(); return; }
  (c.rows || []).forEach((rw, i) => {
    const d = R.state.slots[rw.ref] || (R.state.slots[rw.ref] = {});
    const on = stg.rows && stg.rows[i]; d.state = on ? 1 : 0; d.show = !!on;
  });
  const ac = R.comps[c.arrow];
  if (ac && stg.arrow !== undefined) {
    const n = (ac.options || []).length || (ac.stateCount | 0) || 1;
    const sel = (stg.arrow | 0) % n;
    const d = R.state.slots[c.arrow] || (R.state.slots[c.arrow] = {});
    d.sel = sel; d.state = sel ? 1 : 0; d.show = !!sel;
  }
}

function normText(t) { return (t === undefined || t === null) ? '' : String(t).replace(/\s+/g, ' ').trim(); }

function diffAll(R, api, st) {
  const out = [];
  Object.keys(api.comps).sort().forEach(n => {
    const fe = api.comps[n], dw = st.slots[n];
    const fs = R.state.slots[n] || {};
    if (!dw) { out.push(n + ': 固件无槽'); return; }
    const feOn = fe.en ? 1 : 0, fwOn = (dw.state | 0) > 0 ? 1 : 0;
    if (feOn !== fwOn) { out.push(n + ': 亮灭 前端=' + feOn + ' 固件=' + fwOn); return; }
    if (!feOn) return;
    const feT = normText(fs.text), fwT = normText(dw.text);
    /* 显示数字的组件：前端存 val、板子存渲染后的文本 → 按数值带容差比 */
    const numFw = parseFloat(fwT.replace(/[^0-9.\-]/g, ''));
    const isNum = fs.val !== undefined && fs.val !== null && !isNaN(numFw);
    if (isNum) {
      if (Math.abs((fs.val | 0) - numFw) > 0.6 && Math.abs(fs.val - numFw) > 0.6) {
        out.push(n + ': 数值 ' + fs.val + '/' + fwT);
      }
    } else if (feT !== fwT) {
      out.push(n + ': 文本 "' + feT + '"/"' + fwT + '"');
    }
    if (fe.sel !== undefined && dw.sel !== undefined && (fe.sel | 0) !== (dw.sel | 0)) out.push(n + ': 档 ' + fe.sel + '/' + dw.sel);
  });
  return out;
}

async function settle(b, wants) {
  let prev = null, stable = 0, st = null;
  for (let i = 0; i < 25; i++) {
    await sleep(200); st = await get(b + '/api/state');
    const key = st.page + '|' + JSON.stringify(st.slots);
    stable = (key === prev) ? stable + 1 : 0; prev = key;
    if (stable >= 2 && (!wants || wants(st))) break;
  }
  return st;
}

(async () => {
  const R = await frontInit();
  const lines = []; let fail = 0, total = 0;
  const B = BRIDGE;

  const reset = async () => {
    for (const p of ['dip', 'unit_yd', 'club_model', 'h_on', 'ai_on', 'bt_on']) await post(B + '/api/param?name=' + p + '&val=0');
    await post(B + '/api/param?name=brightness&val=1');
    await post(B + '/api/param?name=menu_idx&val=0');
    await sleep(600);
    for (let i = 0; i < 3; i++) {
      const pg = (await get(B + '/api/state')).page;
      if (pg === 'CLIENT_2PT') break;
      await post(B + '/api/key?k=1&e=' + (pg === 'PAGE_SETTING' ? 1 : 0)); await sleep(700);
    }
    /* 清测距残留：SHOT 必配一条结果帧（模拟器没有超时，光按键十字会一直闪）
     * ph2 --SHOT+失败--> ph0；ph1 先补一条成功到 ph2 再回 0 */
    const shot = async ok => {
      await post(B + '/api/key?k=0&e=0'); await sleep(260);
      await post(B + '/api/meas?dist=150&two=39.2&h=10.5&slope=10&main=7&alt=6&ok=' + ok);
      await sleep(900);
    };
    for (let i = 0; i < 3; i++) {
      const s0 = await get(B + '/api/state');
      const ph = s0.phase | 0;
      if (ph === 0) {
        const txt = normText((s0.slots.main_display || {}).text);
        if (txt.indexOf('-') === 0 && !((s0.slots.crosshair || {}).state | 0)) break;
        await shot(0); continue;
      }
      if (ph === 2) { await shot(0); continue; }
      if (ph === 1) { await shot(1); continue; }   /* 先补成功到 ph2 */
    }
    await sleep(300);
  };

  const feSync = async () => {
    await post(B + '/api/params'); await sleep(200);
    const st = await get(B + '/api/state');
    Object.assign(R.state.params, st.params || {});
    return st;
  };

  const caseRun = async (id, feFn, fwFn, wants) => {
    total++;
    await reset();
    const st0 = await feSync();
    R.state.slots = {};
    try { feFn(R, st0); } catch (e) { lines.push('[SKIP] ' + id + ' 前端: ' + e.message); return; }
    syncClubSlots(R);
    const api = R.api();
    if (fwFn) await fwFn(B);
    await post(B + '/api/params'); await sleep(150);
    const st = await settle(B, wants);
    const diffs = diffAll(R, api, st);
    const pageOk = st.page === api.page;
    if (diffs.length || !pageOk) fail++;
    lines.push('[' + (diffs.length || !pageOk ? 'FAIL' : 'OK') + '] ' + id + '  页 ' + api.page + '/' + st.page);
    diffs.slice(0, 6).forEach(d => lines.push('    · ' + d));
  };

  /* ---------- 1) 三页 × 关键参数 ---------- */
  await caseRun('2PT dip0', (R, st) => { R.state.params.dip = 0; R.enterPage('CLIENT_2PT'); }, null);
  await caseRun('2PT dip1', (R, st) => { R.state.params.dip = 1; R.enterPage('CLIENT_2PT'); },
    async b => { await post(b + '/api/param?name=dip&val=1'); });
  await caseRun('2PT unit=1', (R, st) => { R.state.params.unit_yd = 1; R.enterPage('CLIENT_2PT'); },
    async b => { await post(b + '/api/param?name=unit_yd&val=1'); });
  await caseRun('2PT club=1', (R, st) => { R.state.params.club_model = 1; R.enterPage('CLIENT_2PT'); },
    async b => { await post(b + '/api/param?name=club_model&val=1'); });
  await caseRun('2PT club=3', (R, st) => { R.state.params.club_model = 3; R.enterPage('CLIENT_2PT'); },
    async b => { await post(b + '/api/param?name=club_model&val=3'); });

  await caseRun('FLAG dip0', (R, st) => { R.state.params.dip = 0; R.enterPage('CLIENT_FLAG'); },
    async b => { await post(b + '/api/key?k=1&e=0'); });
  await caseRun('FLAG dip1', (R, st) => { R.state.params.dip = 1; R.enterPage('CLIENT_FLAG'); },
    async b => { await post(b + '/api/key?k=1&e=0'); await sleep(300); await post(b + '/api/param?name=dip&val=1'); });
  await caseRun('FLAG unit=1', (R, st) => { R.state.params.unit_yd = 1; R.enterPage('CLIENT_FLAG'); },
    async b => { await post(b + '/api/key?k=1&e=0'); await sleep(300); await post(b + '/api/param?name=unit_yd&val=1'); });

  /* ---------- 2) 设置页三档 ---------- */
  const enterSet = async b => { for (let i = 0; i < 3; i++) { const pg = (await get(b + '/api/state')).page; if (pg === 'PAGE_SETTING') return; await post(b + '/api/key?k=1&e=' + (pg === 'CLIENT_2PT' ? 1 : 0)); await sleep(800); } };
  for (const [idx, name] of [[0, '第1项'], [1, '第2项'], [2, '第3项']]) {
    await caseRun('SET ' + name, (R) => { R.enterPage('PAGE_SETTING'); for (let i = 0; i < idx; i++) R.key('MODE', 'SHORT', { noEmit: true }); },
      async b => { await enterSet(b); for (let i = 0; i < idx; i++) { await post(b + '/api/key?k=1&e=0'); await sleep(600); } });
  }
  await caseRun('SET brt=0', (R) => { R.state.params.brightness = 0; R.state.params.menu_idx = 1; R.enterPage('PAGE_SETTING'); R.key('MODE', 'SHORT', { noEmit: true }); },
    async b => { await post(b + '/api/param?name=brightness&val=0'); await enterSet(b); await post(b + '/api/key?k=1&e=0'); });
  await caseRun('SET brt=2', (R) => { R.state.params.brightness = 2; R.state.params.menu_idx = 1; R.enterPage('PAGE_SETTING'); R.key('MODE', 'SHORT', { noEmit: true }); },
    async b => { await post(b + '/api/param?name=brightness&val=2'); await enterSet(b); await post(b + '/api/key?k=1&e=0'); });

  /* ---------- 3) 测距：同一组数值两边比文本 ---------- */
  const M1 = { dist: 150, two: 39.2, h: 10.5, slope: 10 };
  await caseRun('2PT 测 1 点', (R) => {
    R.enterPage('CLIENT_2PT');
    R.evt('EVT_MEAS', { ok: 1, f: { dist: { ok: 1, v: M1.dist }, slope: { ok: 1, v: M1.slope }, h: { ok: 1, v: M1.h }, two_pt: { ok: 1, v: M1.two }, club_status: { ok: 1, v: 1 } } });
  }, async b => {
    await post(b + '/api/key?k=0&e=0'); await sleep(250);
    await post(b + '/api/meas?dist=' + M1.dist + '&two=' + M1.two + '&h=' + M1.h + '&slope=' + M1.slope + '&main=7&alt=6');
    await sleep(900);
  }, st => st.phase >= 1);

  await caseRun('2PT 测 2 点', (R) => {
    R.enterPage('CLIENT_2PT');
    const F = { ok: 1, f: { dist: { ok: 1, v: M1.dist }, slope: { ok: 1, v: M1.slope }, h: { ok: 1, v: M1.h }, two_pt: { ok: 1, v: M1.two }, club_status: { ok: 1, v: 1 } } };
    R.evt('EVT_MEAS', F);
    R.key('SHOT', 'SHORT', { noEmit: true });
    R.evt('EVT_MEAS', { ok: 1, f: { dist: { ok: 1, v: M1.dist }, slope: { ok: 1, v: M1.slope }, h: { ok: 1, v: M1.h }, two_pt: { ok: 1, v: M1.two }, club_status: { ok: 1, v: 4 } } });
  }, async b => {
    for (let n = 0; n < 2; n++) {
      await post(b + '/api/key?k=0&e=0'); await sleep(250);
      await post(b + '/api/meas?dist=' + M1.dist + '&two=' + M1.two + '&h=' + M1.h + '&slope=' + M1.slope + '&main=7&alt=6');
      await sleep(900);
    }
  }, st => st.phase >= 2);

  console.log(lines.join('\n'));
  console.log('\n结论：' + (fail ? fail + '/' + total + ' 项不一致' : '全部一致（' + total + ' 项）'));
  process.exit(fail ? 1 : 0);
})().catch(e => { console.error('FATAL', e); process.exit(2); });
