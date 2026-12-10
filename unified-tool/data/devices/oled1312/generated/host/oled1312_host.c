/* ============================================================
 * oled1312_host.c —— 宿主端参考实现 + 场景自测（gcc 可编可跑）
 *
 * 实现文档第 5 章的驱动契约：line_set / selector_set / icon_set
 * 用生成出来的 UI_COMPS 表把「名字 → 掩码」翻成 48 字节显存。
 * ============================================================ */
#include <stdio.h>
#include <string.h>
#include <stdarg.h>
#include <stdlib.h>

#include "ui_page.h"
#include "ui_pages_table.h"
#include "oled1312_cfg.h"
#include "oled1312_drv.h"

/* ---------- 参数 ---------- */
typedef struct { const char *name; int val; } param_t;
static param_t s_params[] = {
    { "club_model", 0 }, { "mode", 0 }, { "ai_on", 0 }, { "brightness", 1 },
    { "unit_yd", 0 }, { "h_on", 0 }, { "dip", 0 }, { "battery", 3 },
    { "bt_on", 0 }, { "menu_idx", 0 },
};
#define NPARAM (int)(sizeof(s_params)/sizeof(s_params[0]))

int param_get(const char *name)
{
    for (int i = 0; i < NPARAM; i++) if (!strcmp(s_params[i].name, name)) return s_params[i].val;
    return 0;
}
int param_toggle(const char *name)
{
    for (int i = 0; i < NPARAM; i++) if (!strcmp(s_params[i].name, name)) {
        s_params[i].val = s_params[i].val ? 0 : 1;
        return s_params[i].val;
    }
    return 0;
}
static void param_set(const char *name, int v)
{
    for (int i = 0; i < NPARAM; i++) if (!strcmp(s_params[i].name, name)) { s_params[i].val = v; return; }
}

void ui_log(const char *fmt, ...)
{
    va_list ap; va_start(ap, fmt); vprintf(fmt, ap); va_end(ap); printf("\n");
}

/* ---------- 显存 ---------- */
static uint8_t s_fb[UI_FB_BYTES];
static uint8_t s_last[UI_FB_BYTES];
const uint8_t *oled1312_fb(void) { return s_fb; }

/* 每个组件当前状态：0 灭 / 1 亮 / 2 闪；文本留一份给调试 */
static uint8_t s_state[UI_COMP_N];
static uint8_t s_sel[UI_COMP_N];      /* Selector/Icon 当前档 */
static void sel_init(void) { for (uint16_t i = 0; i < UI_COMP_COUNT; i++) s_sel[i] = UI_COMPS[i].defSel; }
static char    s_text[UI_COMP_N][16];

static const ui_comp_t *find_comp(const char *name)
{
    for (uint16_t i = 0; i < UI_COMP_COUNT; i++)
        if (!strcmp(UI_COMPS[i].name, name)) return &UI_COMPS[i];
    return NULL;
}
static int idx_comp(const ui_comp_t *c) { return (int)(c - UI_COMPS); }

static void render(void)
{
    memset(s_fb, 0, sizeof(s_fb));
    for (uint16_t i = 0; i < UI_COMP_COUNT; i++) {
        if (s_state[i] == 0) continue;
        const ui_comp_t *c = &UI_COMPS[i];
        if (c->type == UI_T_GROUP) continue;         /* 组合由各行自己渲染 */
        const ui_mask_t *m = c->own;
        if (c->states && c->type == UI_T_SELECTOR) {
            uint8_t sel = s_sel[i];
            if (sel >= c->stateCount) sel = c->stateCount ? (uint8_t)(c->stateCount - 1) : 0;
            m = &c->states[sel];
        } else if (c->states && c->type == UI_T_ICON) {
            m = &c->states[0];                       /* Icon 只有「亮」一档 */
        }
        if (!m) continue;
        for (int b = 0; b < UI_FB_BYTES; b++) s_fb[b] |= m->fb[b];
    }
}

/* ---------- 驱动 API ---------- */
int line_set(const char *name, const char *val, uint8_t state, const char *unit)
{
    const ui_comp_t *c = find_comp(name);
    if (!c) return UI_ERR_NAME;
    (void)unit;                    /* 真机在这里做字模渲染；宿主只演示状态 */
    snprintf(s_text[idx_comp(c)], sizeof(s_text[0]), "%s", val ? val : "");
    s_state[idx_comp(c)] = (state <= 2) ? state : OLED_SHOW;
    render();
    return 0;
}

int selector_set(const char *name, const char *val, uint8_t state)
{
    const ui_comp_t *c = find_comp(name);
    if (!c) return UI_ERR_NAME;
    if (!(c->type == UI_T_SELECTOR || c->type == UI_T_ICON)) return UI_ERR_VALUE;
    if (val && val[0] >= '0' && val[0] <= '9') s_sel[idx_comp(c)] = (uint8_t)atoi(val);
    s_state[idx_comp(c)] = (state <= 2) ? state : OLED_SHOW;
    render();
    return 0;
}

int icon_set(const char *name, uint8_t on)
{
    const ui_comp_t *c = find_comp(name);
    if (!c) return UI_ERR_NAME;
    if (c->type != UI_T_ICON) return UI_ERR_VALUE;
    if (on == OLED_BLINK && !(c->blinkMs)) return UI_ERR_CAP;
    s_sel[idx_comp(c)] = on ? 1 : 0;     /* Icon：只想看状态，掩码固定用 states[0] */
    s_state[idx_comp(c)] = on;
    render();
    return 0;
}

int group_set(const char *name, int value)
{
    const ui_comp_t *c = find_comp(name);
    if (!c) return UI_ERR_NAME;
    if (c->type != UI_T_GROUP) return UI_ERR_VALUE;
    const ui_group_state_t *st = NULL;
    for (uint8_t i = 0; i < c->groupCount; i++) if (c->groups[i].value == value) st = &c->groups[i];
    if (!st) return UI_ERR_VALUE;
    for (uint8_t i = 0; i < st->rowCount; i++) {
        const char *row = st->rows[i].row;
        if (st->rows[i].on) line_set(row, NULL, OLED_SHOW, "");
        else                line_set(row, "", OLED_OFF, "");
    }
    if (st->arrow >= 0 && c->arrow && c->arrow[0]) {
        char buf[8]; snprintf(buf, sizeof(buf), "%d", st->arrow);
        selector_set(c->arrow, buf, OLED_SHOW);
    }
    return 0;
}

void oled1312_tick(uint16_t ms) { (void)ms; }

int oled1312_flush(void)
{
    if (!memcmp(s_fb, s_last, sizeof(s_fb))) return 0;
    memcpy(s_last, s_fb, sizeof(s_fb));
    return 1;
}

/* ---------- 框架：页面表 / 阶段 / 单位 ---------- */
static const ui_page_ent_t *s_page;
static uint8_t s_phase;

static const ui_page_ent_t *find_page(const char *id)
{
    for (uint16_t i = 0; i < UI_PAGE_COUNT; i++)
        if (!strcmp(UI_PAGES[i].id, id)) return &UI_PAGES[i];
    return NULL;
}

void page_goto(const char *page_id)
{
    const ui_page_ent_t *p = find_page(page_id);
    if (!p) { ui_log("跳页失败 %s", page_id); return; }
    if (s_page && s_page->ops->exit) s_page->ops->exit();
    s_page = p;
    s_phase = 0;
    ui_log("→ 进入 %s", p->id);
    if (p->ops->enter) p->ops->enter();
}

void phase_set(uint8_t ph) { s_phase = ph; }
uint8_t phase_get(void)    { return s_phase; }

/* 单位：米 → 当前单位文本（页面里不乘系数） */
void ui_show_dist(const char *comp, float meters, uint8_t state)
{
    char buf[16];
    if (param_get("unit_yd")) snprintf(buf, sizeof(buf), "%.1f", meters * 1.0936133f);
    else                      snprintf(buf, sizeof(buf), "%.1f", meters);
    line_set(comp, buf, state, param_get("unit_yd") ? "yd" : "m");
}

/* ---------- 测试用：发起测距（真机由业务层回调） ---------- */
static ui_event_t s_pending;
static int s_has_pending;

void ui_meas_request(void)
{
    /* 宿主里直接把“待发事件”准备好，主循环里投递 */
    s_pending = (ui_event_t){ .id = UI_EVT_MEAS, .res = UI_OK,
        .dist = 150.0f, .two_pt = 39.2f, .slope = 1.0f, .h = 10.5f, .v = 0.0f,
        .club_status = 4, .club_main = 8, .club_alt = 7 };
    s_has_pending = 1;
}

static void pump(void)
{
    if (!s_has_pending) return;
    s_has_pending = 0;
    if (s_page && s_page->ops->event) s_page->ops->event(&s_pending);
}

/* ---------- 自测场景 ---------- */
static void dump(const char *tag)
{
    render();
    printf("%-22s phase=%u  fb=", tag, s_phase);
    for (int i = 0; i < UI_FB_BYTES; i++) printf("%02x", s_fb[i]);
    int lit = 0;
    for (int i = 0; i < UI_FB_BYTES * 8; i++) if (s_fb[i >> 3] >> (i & 7) & 1) lit++;
    printf("  (%d 段)", lit);
    const char *keys[] = { "main_display", "sub_display", "sub2_display" };
    for (int k = 0; k < 3; k++) {
        const ui_comp_t *c = find_comp(keys[k]);
        if (c && s_text[idx_comp(c)][0]) printf("  %s=%s", keys[k], s_text[idx_comp(c)]);
    }
    const char *dbg[] = { "crosshair", "aim_frame", "golf_ball", "green", "upper_club" };
    for (int k = 0; k < 5; k++) {
        const ui_comp_t *c = find_comp(dbg[k]);
        if (c) printf("  %s=%u/%u", dbg[k], s_state[idx_comp(c)], s_sel[idx_comp(c)]);
    }
    printf("\n");
}

int main(void)
{
    sel_init();
    page_goto("CLIENT_2PT");
    dump("进页");

    s_page->ops->key(UI_KEY_SHOT, UI_EDGE_SHORT);
    dump("SHOT(测距中)");
    pump();
    dump("测完第一点");

    s_page->ops->key(UI_KEY_SHOT, UI_EDGE_SHORT);
    pump();
    dump("测完第二点");

    s_page->ops->key(UI_KEY_DIP, UI_EDGE_SHORT);
    dump("dip=1");

    s_page->ops->key(UI_KEY_DIP, UI_EDGE_SHORT);
    param_set("unit_yd", 1);
    s_page->ops->key(UI_KEY_SHOT, UI_EDGE_SHORT);
    pump();
    s_page->ops->key(UI_KEY_SHOT, UI_EDGE_SHORT);
    pump();
    dump("yd 单位重测");

    return 0;
}
