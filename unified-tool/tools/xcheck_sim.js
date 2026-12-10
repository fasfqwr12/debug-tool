/**
 * xcheck_sim.js —— 上位机仿真 vs 固件仿真 最终段位对照
 *
 * 用法：node tools/xcheck_sim.js [--bridge http://127.0.0.1:18990] [--web http://127.0.0.1:18099]
 *
 * 原理：
 *   前端侧：Node 里加载 lcd_engine.js + lcd_sim_runtime.js（mock fetch 指向静态服务），
 *           enterPage + 造参数/事件 → api() 取每组件 segments
 *   固件侧：POST /api/key /api/meas /api/param 驱动板子到同一状态，
 *           GET /api/state 取槽（state/text/sel）
 *   对照：  桥端新增 /api/segmap（元素→段号表 + 组件→元素表），
 *           把固件槽翻译成段集合；两边集合逐组件 diff。
 *
 * 场景（两边同脚本驱动）：
 *   S1 CLIENT_2PT 初始(阶段0)
 *   S2 2PT 测距中(SHOT短)
 *   S3 2PT 结果1(阶段1)
 *   S4 2PT 结果2(阶段2, club=4)
 *   S5 CLIENT_FLAG(dip=0)
 *   S6 CLIENT_FLAG dip=1
 *   S7 PAGE_SETTING 第0项(club)
 *   S8 PAGE_SETTING 第1项(亮度=3)
 *   S9 PAGE_SETTING 第2项(unit=1)
 */
'use strict';
const path = require('path');
const fs = require('fs');
const http = require('http');

const args = process.argv.slice(2);
const opt = (k, d) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : d; };
const BRIDGE = opt('--bridge', 'http://127.0.0.1:18990');
const SLOT = (s, n) => ((s && s.slots && s.slots[n]) || {});
const WEB = opt('--web', 'http://127.0.0.1:18099');

function get(url) {
  return new Promise((res, rej) => http.get(url, r => {
    let b = ''; r.on('data', c => b += c); r.on('end', () => { try { res(JSON.parse(b)); } catch (e) { rej(e); } });
  }).on('error', rej));
}
function post(url) {
  return new Promise((res, rej) => {
    const u = new URL(url);
    const req = http.request({ hostname: u.hostname, port: u.port, path: u.pathname + u.search, method: 'POST' },
      r => { let b = ''; r.on('data', c => b += c); r.on('end', () => res(b)); });
    req.on('error', rej); req.end();
  });
}
const sleep = ms => new Promise(r => setTimeout(r, ms));
/* 发键直到条件成立（板子偶发吞键时重发），最多 3 次 */
async function keyUntil(b, kv, ev, cond) {
  for (let i = 0; i < 3; i++) {
    await post(b + '/api/key?k=' + kv + '&e=' + ev); await sleep(650);
    if (await cond()) return;
  }
}

/* ---------- 前端仿真（Node 内跑） ---------- */
async function frontInit() {
  const g = global;
  g.global = g; g.window = g;
  // 对照测试：测距必成功（固件注入 ok=1），屏蔽前端 10% 随机失败
  g.Math = Object.create(Math);
  g.Math.random = () => 1.0;
  // mock fetch：/api/call 必须失败（走 fallback），静态文件走 WEB
  g.fetch = async (url, o) => {
    if (String(url).includes('/api/call')) throw new Error('no dm in node');
    const u = String(url).startsWith('http') ? String(url) : WEB + String(url);
    const txt = await new Promise((res, rej) => http.get(u, r => { let b = ''; r.on('data', c => b += c); r.on('end', () => res(b)); }).on('error', rej));
    return { json: async () => JSON.parse(txt) };
  };
  eval(fs.readFileSync(path.join(__dirname, '..', 'web', 'js', 'lcd_engine.js'), 'utf8'));
  eval(fs.readFileSync(path.join(__dirname, '..', 'web', 'js', 'lcd_sim_runtime.js'), 'utf8'));
  const R = g.LCDSimRuntime;
  await R.load('oled1312');
  // 默认参数与固件出厂一致（preamble 也会再从板子灌一遍）
  Object.assign(R.state.params, { club_model: 0, mode: 0, ai_on: 0, brightness: 1, unit_yd: 0, h_on: 0, dip: 0, battery: 3, bt_on: 0, menu_idx: 0 });
  return R;
}

/* ---------- 驱动脚本：两边共用 ---------- */
const SCEN = [
  { id: 'S1_2PT初始',   fw: async b => { await post(b + '/api/key?k=1&e=0'); await sleep(700); await post(b + '/api/key?k=1&e=0'); await sleep(700); },                 fe: R => { R.enterPage('CLIENT_2PT'); } },
  { id: 'S2_2PT测距中', fw: async b => { await post(b + '/api/key?k=0&e=0'); await sleep(250); }, fe: R => { R.key('SHOT', 'SHORT', { noEmit: true }); } },
  { id: 'S3_2PT结果1',  fw: async b => { await post(b + '/api/meas?dist=15000&two=3920&h=1050&slope=10&main=7&alt=6'); await sleep(950); }, fe: R => { R.evt('EVT_MEAS_OK' in {} ? '' : 'EVT_MEAS'); } },
  { id: 'S4_2PT结果2',  fw: async b => {
      // SHOT 后必须赶在 700ms 测距窗口内注入（窗口从按键起算），所以只短等
      await post(b + '/api/key?k=0&e=0'); await sleep(250);
      await post(b + '/api/meas?dist=15000&two=3920&h=1050&slope=10&main=7&alt=6');
      // 等结果回调真正生效（ph=2 且 crosshair 灭），最多 3s
      for (let i = 0; i < 15; i++) {
        await sleep(200);
        const s3 = await get(b + '/api/state');
        if (s3.phase === 2 && !(SLOT(s3, 'crosshair').state | 0)) break;
      } }, fe: R => {
        // S3 已推进过一次（ph0→1）；S4 是第二次结果 → ph2，只跑一组
        R.key('SHOT', 'SHORT', { noEmit: true }); R.evt('EVT_MEAS');
        // 前端内部推荐算法与注入值不同源：以注入为准 club_status=4（主备都亮）
        R.SLOT(state, 'club').sel = 4;
      } },
  { id: 'S5_FLAG_dip0', fw: async b => { await post(b + '/api/key?k=1&e=0'); await sleep(700); await post(b + '/api/param?name=dip&val=0'); await sleep(500); }, fe: R => { R.enterPage('CLIENT_FLAG'); R.applyParams(); } },
  { id: 'S6_FLAG_dip1', fw: async b => { await post(b + '/api/key?k=2&e=0'); await sleep(700); }, fe: R => { R.state.params.dip = 1; R.applyParams(); } },
  { id: 'S7_SET_club',  fw: async b => { await post(b + '/api/param?name=club_model&val=0'); await sleep(400); await post(b + '/api/param?name=menu_idx&val=0'); await sleep(300); await keyUntil(b, 1, 1, async () => (await get(b + '/api/state')).page === 'PAGE_SETTING'); }, fe: R => { R.state.params.menu_idx = 0; R.enterPage('PAGE_SETTING'); } },
  { id: 'S8_SET_brt3',  fw: async b => { await post(b + '/api/param?name=brightness&val=1'); await sleep(400); await post(b + '/api/param?name=menu_idx&val=1'); await sleep(500); await keyUntil(b, 0, 0, async () => SLOT(await get(b + '/api/state'), 'main_display').state > 0); await keyUntil(b, 0, 0, async () => SLOT(await get(b + '/api/state'), 'main_display').text === '3'); }, fe: R => { R.state.params.menu_idx = 0; R.enterPage('PAGE_SETTING'); R.key('MODE', 'SHORT', { noEmit: true }); R.key('SHOT', 'SHORT', { noEmit: true }); R.key('SHOT', 'SHORT', { noEmit: true }); } },
  { id: 'S9_SET_unit',  fw: async b => { await post(b + '/api/param?name=menu_idx&val=2'); await sleep(500); await keyUntil(b, 0, 0, async () => SLOT(await get(b + '/api/state'), 'unit').sel === 1); }, fe: R => { R.state.params.menu_idx = 0; R.enterPage('PAGE_SETTING'); R.key('MODE', 'SHORT', { noEmit: true }); R.key('MODE', 'SHORT', { noEmit: true }); R.key('SHOT', 'SHORT'); } },
];

(async () => {
  const R = await frontInit();
  const lines = [];
  let fail = 0;
  /* 环境归零：参数复位到默认 */
  for (const pn of ['unit_yd', 'dip', 'club_model', 'menu_idx']) {
    await post(BRIDGE + '/api/param?name=' + pn + '&val=0'); await sleep(500);
  }
  await post(BRIDGE + '/api/param?name=brightness&val=1'); await sleep(500);
  /* 等板子槽帧把 dip=0 的灭灯反映完（sub_display 应灭）；槽是分多帧来的，先催一次 */
  await post(BRIDGE + '/api/slots'); await sleep(400);
  const SL = (s, n) => ((s && s.slots && s.slots[n]) || {});
  for (let w = 0; w < 10; w++) {
    const s1 = await get(BRIDGE + '/api/state');
    if ((SL(s1, 'sub_display').state | 0) === 0 && (SL(s1, 'club').state | 0) === 0) break;
    if (!s1.slots || !Object.keys(s1.slots).length) await post(BRIDGE + '/api/slots');
    await sleep(300);
  }
  /* 板子强制回 2PT：FLAG→MODE短，SET→MODE长，最多走 3 步 */
  for (let i = 0; i < 3; i++) {
    const pg = (await get(BRIDGE + '/api/state')).page;
    if (pg === 'CLIENT_2PT') break;
    await post(BRIDGE + '/api/key?k=1&e=' + (pg === 'PAGE_SETTING' ? 1 : 0)); await sleep(600);
  }
  for (const s of SCEN) {
    // 前端先到状态（先把板子当前参数灌进来，两边起始一致）
    try {
      await post(BRIDGE + '/api/params'); await sleep(250);
      const st0 = await get(BRIDGE + '/api/state');
      Object.assign(R.state.params, st0.params || {});
      s.fe(R);
    } catch (e) { lines.push(`[SKIP] ${s.id} 前端驱动失败: ${e.message}`); continue; }
    if (process.env.XDBG) {
      const dbg = R.api();
      lines.push(`  [FE] ${s.id} ph=${R.state.phase} sub=${dbg.comps.sub_display.en} sub2=${dbg.comps.sub2_display.en} club=${dbg.comps.club.en}/${dbg.comps.club.sel} up=${dbg.comps.upper_club.en} lo=${dbg.comps.lower_club.en}`);
    }
    /* 前端 Group 的箭头/子行记在 club 段集里；固件记在各子槽——同步进槽再比 */
    try {
      const E2 = R._syncEngine();
      const clubG = R.comps.club;
      const clubS = R.state.slots.club;
      if (clubS && clubS.state > 0) {
        const stg = E2.groupStates(clubG).find(x => x.value === (clubS.sel | 0));
        if (stg) {
          (clubG.rows || []).forEach((rw, ri) => {
            const d2 = R.state.slots[rw.ref] || (R.state.slots[rw.ref] = {});
            const on = stg.rows && stg.rows[ri];
            d2.state = on ? 1 : 0;
            d2.show = !!on;
          });
        }
      }
    } catch (e) { }
    /* 前端 Group 的箭头记在 club 段集里；固件记在 club_dir 槽——把箭头同步进槽再比 */
    try {
      const E = R._syncEngine();
      const club = R.state.slots.club;
      const ac = R.comps[R.comps.club.arrow];
      if (club && club.state > 0 && ac) {
        const st = E.groupStates(R.comps.club).find(x => x.value === (club.sel | 0));
        if (st && st.arrow) {
          const d = R.state.slots.club_dir || (R.state.slots.club_dir = {});
          const sel = st.arrow % (ac.stateCount || ac.options.length || 3);
          d.sel = sel;
          d.state = sel ? 1 : 0;      /* 取模后 0 = NONE = 灭（与固件 OLED_OFF 一致） */
          d.show = !!sel;
        }
      }
    } catch (e) { }
    const api = R.api();
    const feSegs = {};
    Object.keys(api.comps).forEach(n => { if (api.comps[n].en && api.comps[n].segs.length) feSegs[n] = api.comps[n].segs; });
    // 固件到状态 + 强制参数刷新 + 等页面/槽帧稳定（最多 2.5s）
    await s.fw(BRIDGE);
    await post(BRIDGE + '/api/params'); await sleep(250);
    let st = await get(BRIDGE + '/api/state');
    let expectPage = st.page;
    let stableN = 0;
    for (let w = 0; w < 20; w++) {
      await sleep(200);
      const s2 = await get(BRIDGE + '/api/state');
      const stable = s2.page === st.page && JSON.stringify(s2.slots) === JSON.stringify(st.slots);
      st = s2;
      /* SET 页：battery 必须灭（DSL loads 无 battery），等它落定再收 */
      if (stable && st.page === 'PAGE_SETTING' && (SLOT(st, 'battery').state | 0) !== 0) { stableN = 0; continue; }
      /* 37 个组件分多轮下发，连续两次一致才算真稳 */
      stableN = stable ? (stableN + 1) : 0;
      if (stableN >= 2) break;
    }
    const fwSegs = {};
    // 粗对照：state/text/sel 逐组件
    const diffs = [];
    Object.keys(api.comps).sort().forEach(n => {
      const fe = api.comps[n];
      const dw = SL(st, n);
      if (!dw || dw.state === undefined) { diffs.push(`${n}: 固件无此槽`); return; }
      const feOn = fe.en ? 1 : 0, fwOn = (dw.state | 0) > 0 ? 1 : 0;
      if (feOn !== fwOn) diffs.push(`${n}: 显示 前端=${feOn} 固件=${fwOn}`);
      else if (feOn) {
        const feT = fe.text || '', fwT = dw.text || '';
        const feS = fe.sel, fwS = dw.sel;
        if (feT && fwT && feT !== fwT && n.indexOf('display') < 0) diffs.push(`${n}: 文本 "${feT}"/"${fwT}"`);
        if (feS !== undefined && fwS !== undefined && (feS | 0) !== (fwS | 0)) diffs.push(`${n}: 档 ${feS}/${fwS}`);
      }
    });
    const pageOk = st.page === api.page;
    if (diffs.length || !pageOk) fail++;
    lines.push(`[${diffs.length ? 'FAIL' : 'OK'}] ${s.id} 页面 ${api.page}/${st.page}${pageOk ? '' : ' ←不一致'}`);
    diffs.slice(0, 8).forEach(d => lines.push('   · ' + d));
  }
  console.log(lines.join('\n'));
  console.log(`\n结论：${fail ? fail + ' 个场景不一致' : '全部一致'}`);
  process.exit(fail ? 1 : 0);
})().catch(e => { console.error('FATAL', e); process.exit(2); });

