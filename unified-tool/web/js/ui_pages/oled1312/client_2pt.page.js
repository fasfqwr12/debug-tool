/* ============================================================
 * client_2pt.page.js —— 界面二 · 两点距（代码样板）
 *
 * 这段代码就是这一页的全部定义：装载 → 阶段 → 按键 → 事件。
 * 产物结构与 presets.json 的 page 完全一致，引擎不用改。
 * 组件名来自 components_v3.json，生成器会校验。
 * ============================================================ */
UIPages.add(
    Page('CLIENT_2PT', {
        level: 2, parent: PAGE.PAGE_CLIENT,
        keys: 'SHOT,MODE,DIP',
        blinkMs: 100,          /* 5Hz = 亮灭各 100ms（文档第 48 行） */
        measureMs: 700,        /* 测距窗口 */
        note: '界面二 · 两点距（球位→旗位，两段测）'
    })

    /* ---------- 装载组件 ---------- */
    .load('main_display', SRC.DIST_LINE, { text: '-- --' })
    .load('sub_display', SRC.TWO_PT, { state: 'OFF', param: 'dip', when: 1, text: '----' })
    .load('sub2_display', SRC.SLOPE_H, { state: 'OFF', param: 'dip', when: 1, text: '----' })
    .load('golf_ball', SRC.NONE, { state: 'BLINK' })
    .load('green', SRC.NONE, { state: 'OFF' })
    .load('player', SRC.CFG_PLAYER, { sel: 5 })
    .load('battery', SRC.BAT_LEVEL)
    .load('unit', SRC.CFG_UNIT)
    .load('aim_frame', SRC.NONE)
    .load('club', SRC.CLUB_GROUP, { state: 'OFF', sel: 1, param: 'dip', when: 1 })
    .load('ai_club', SRC.NONE, { state: 'OFF', param: 'dip', when: 1 })
    .load('crosshair', SRC.NONE, { state: 'OFF', text: '' })

    /* ---------- 三个阶段 ---------- */
    .phase(0, '测球位', s => s
        .blink('golf_ball').off('green')
        .text('main_display', '-- --')
        .off('sub_display', 'sub2_display', 'crosshair')
        .steady('aim_frame'))

    .phase(1, '测旗位', s => s
        .steady('golf_ball').blink('green')
        .off('sub_display', 'sub2_display', 'crosshair')
        .steady('aim_frame'))

    .phase(2, '出结果', s => s
        .steady('golf_ball', 'green', 'sub_display', 'sub2_display')
        .off('crosshair').steady('aim_frame'))

    /* ---------- 按键 ---------- */
    .key('SHOT', 'SHORT', s => s
        .emit(EVT.MEAS)
        .resetPhase(2)          /* 出结果后再测 = 重新开始 */
        .blink('crosshair'))    /* 测距中 */

    .key('SHOT', 'LONG2S', s => s.emit(EVT.MEAS).repeat().blink('crosshair'))
    .key('SHOT', 'UP', s => s)

    .key('MODE', 'SHORT', s => s.goto(PAGE.CLIENT_FLAG))
    .key('MODE', 'LONG2S', s => s.goto(PAGE.PAGE_SETTING))

    .key('DIP', 'SHORT', s => s.toggle('dip'))
    .key('DIP', 'LONG2S', s => s.toggle('bt_on'))

    /* ---------- 测距结果 → 显示 ---------- */
    .act(ACT.MEAS_OK, s => s.off('crosshair').nextPhase())
    .act(ACT.MEAS_FAIL, s => s.off('crosshair').text('main_display', '----'))

    .on(EVT.MEAS, 'ok', s => s
        .at(0).value('main_display', 'dist')
        .at(1).value('main_display', 'dist')
        .unless('dip').value('sub_display', 'two_pt')
        .value('sub2_display', 'h')
        .set('club', 'club_status'))
);
