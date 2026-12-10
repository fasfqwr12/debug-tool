/* ============================================================
 * ui_page_client_2pt.c —— 界面二 · 两点距（业务代码样板，一页一个 .c）
 *
 * 逻辑：
 *   阶段0 球位闪 → SHOT 测第一点 → 阶段1 旗位闪 → SHOT 测第二点 → 阶段2 出结果
 *   准星只在测距窗口内闪，出结果即灭
 *   dip=1 时副显区显示 ----（盖掉两点距结果）
 *   出结果后再按 SHOT = 重新开始
 *
 * 只调名字接口；单位换算走 ui_show_dist()，页面里不乘系数。
 * ============================================================ */
#include <stdio.h>
#include "ui_page.h"

/* 阶段号由框架保存：phase_get()/phase_set()，页面不自己存 */
static float   s_dist1;         /* 第一点距离（米） */
static uint8_t s_dip;           /* 拨码状态快照 */

/* ---------- 阶段显示 ---------- */
static void apply_phase(uint8_t ph)
{
    phase_set(ph);
    s_dip = (uint8_t)(param_get("dip") != 0);

    switch (ph) {
    case 0:
        icon_set(UI_N_GOLF_BALL, OLED_BLINK);
        icon_set(UI_N_GREEN, OLED_OFF);
        line_set(UI_N_MAIN_DISPLAY, "-- --", OLED_SHOW, "");
        break;
    case 1:
        icon_set(UI_N_GOLF_BALL, OLED_SHOW);
        icon_set(UI_N_GREEN, OLED_BLINK);
        break;
    case 2:
        icon_set(UI_N_GOLF_BALL, OLED_SHOW);
        icon_set(UI_N_GREEN, OLED_SHOW);
        break;
    default:
        break;
    }

    icon_set(UI_N_CROSSHAIR, OLED_OFF);
    icon_set(UI_N_AIM_FRAME, OLED_SHOW);

    /* 副显区：拨码打开时显示 ----，否则留给结果 */
    if (s_dip) {
        line_set(UI_N_SUB_DISPLAY, "----", OLED_SHOW, "");
        line_set(UI_N_SUB2_DISPLAY, "----", OLED_SHOW, "");
        icon_set(UI_N_AI_CLUB, OLED_SHOW);
        group_set(UI_N_CLUB, 1);                 /* 拨码打开：组合档1 */
    } else if (ph < 2) {
        line_set(UI_N_SUB_DISPLAY, "", OLED_OFF, "");
        line_set(UI_N_SUB2_DISPLAY, "", OLED_OFF, "");
        icon_set(UI_N_AI_CLUB, OLED_OFF);
        group_set(UI_N_CLUB, 0);                 /* 未测：组合收起 */
    }
    /* 阶段2 且 dip=0：副显区保持测量结果，不动 */
}

/* ---------- 生命周期 ---------- */
static void enter(void)
{
    s_dist1 = 0.0f;
    selector_set(UI_N_PLAYER, NULL, OLED_SHOW);
    selector_set(UI_N_UNIT, NULL, OLED_SHOW);
    selector_set(UI_N_BATTERY, NULL, OLED_SHOW);
    apply_phase(0);
}

static void exit_(void)
{
    /* 参数是全局的，退出不回滚；只有显示状态随页面走 */
}

/* ---------- 按键 ---------- */
static void key(ui_key_t k, ui_edge_t e)
{
    switch (k) {
    case UI_KEY_SHOT:
        if (e == UI_EDGE_SHORT || e == UI_EDGE_LONG2S) {
            if (phase_get() == 2) apply_phase(0);   /* 再测 = 重新开始 */
            icon_set(UI_N_CROSSHAIR, OLED_BLINK);   /* 测距中 */
            ui_meas_request();                      /* 框架负责出结果事件 */
        }
        break;

    case UI_KEY_MODE:
        if (e == UI_EDGE_SHORT)      page_goto("CLIENT_FLAG");
        else if (e == UI_EDGE_LONG2S) page_goto("PAGE_SETTING");
        break;

    case UI_KEY_DIP:
        if (e == UI_EDGE_SHORT) {
            param_toggle("dip");
            s_dip = (uint8_t)(param_get("dip") != 0);
            if (s_dip && phase_get() == 2) {
                line_set(UI_N_SUB_DISPLAY, "----", OLED_SHOW, "");
                line_set(UI_N_SUB2_DISPLAY, "----", OLED_SHOW, "");
                icon_set(UI_N_AI_CLUB, OLED_SHOW);
            } else if (!s_dip) {
                icon_set(UI_N_AI_CLUB, OLED_OFF);
                if (phase_get() < 2) {
                    line_set(UI_N_SUB_DISPLAY, "", OLED_OFF, "");
                    line_set(UI_N_SUB2_DISPLAY, "", OLED_OFF, "");
                }
            }
        } else if (e == UI_EDGE_LONG2S) {
            param_toggle("bt_on");
        }
        break;

    default:
        break;
    }
}

/* ---------- 事件 ---------- */
static void on_event(const ui_event_t *e)
{
    if (!e || e->id != UI_EVT_MEAS) return;

    icon_set(UI_N_CROSSHAIR, OLED_OFF);             /* 测距结束，准星灭 */

    if (e->res == UI_FAIL) {
        line_set(UI_N_MAIN_DISPLAY, "----", OLED_SHOW, "");
        return;
    }

    if (phase_get() == 0) {
        s_dist1 = e->dist;
        ui_show_dist(UI_N_MAIN_DISPLAY, e->dist, OLED_SHOW);
        apply_phase(1);
    } else if (phase_get() == 1) {
        ui_show_dist(UI_N_MAIN_DISPLAY, e->dist, OLED_SHOW);
        if (!param_get("dip")) {
            ui_show_dist(UI_N_SUB_DISPLAY, e->two_pt, OLED_SHOW);
            ui_show_dist(UI_N_SUB2_DISPLAY, e->h, OLED_SHOW);
            group_set(UI_N_CLUB, e->club_status);     /* 推荐杆组合 */
        }
        apply_phase(2);
    }
}

static void tick(uint16_t ms) { (void)ms; }

const ui_page_ops_t UI_OPS_CLIENT_2PT = {
    .enter = enter,
    .exit  = exit_,
    .key   = key,
    .event = on_event,
    .tick  = tick,
};
