/* ============================================================
 * ui_page.h —— 界面层接口（手写，不生成）
 *
 * 一个功能界面 = 一个 .c，实现一份 ui_page_ops_t 挂到页面表。
 * 页面之间不互相调用，只通过 page_goto()。
 * 应用层只按名字调用，不出现 SEG 号、掩码、档数（文档第 154 行）。
 * ============================================================ */
#ifndef UI_PAGE_H
#define UI_PAGE_H

#include <stdint.h>
#include "oled1312_drv.h"      /* line_set / selector_set / icon_set / OLED_* */
#include "oled1312_proto.h"    /* UI_N_<组件名> */

/* ---------- 按键 ---------- */
typedef enum {
    UI_KEY_SHOT = 0, UI_KEY_MODE, UI_KEY_DIP, UI_KEY_COUNT
} ui_key_t;

typedef enum { UI_EDGE_SHORT = 0, UI_EDGE_LONG2S, UI_EDGE_UP } ui_edge_t;

/* ---------- 事件 ---------- */
typedef enum { UI_EVT_MEAS = 0, UI_EVT_ANGLE, UI_EVT_COUNT } ui_evt_t;

typedef enum { UI_OK = 0, UI_FAIL } ui_evt_res_t;

typedef struct {
    ui_evt_t     id;
    ui_evt_res_t res;
    float        dist;      /* m */
    float        two_pt;    /* m */
    float        slope;     /* deg */
    float        h;         /* m，高差 */
    float        v;         /* m */
    uint8_t      club_status;   /* 组合档：2=仅主杆 4=主+备选 */
    int8_t       club_main;
    int8_t       club_alt;
} ui_event_t;

/* ---------- 页面 ops ---------- */
typedef struct {
    void (*enter)(void);
    void (*exit)(void);
    void (*key)(ui_key_t k, ui_edge_t e);
    void (*event)(const ui_event_t *e);
    void (*tick)(uint16_t ms);
} ui_page_ops_t;

typedef struct {
    const char       *id;
    const ui_page_ops_t *ops;
    uint8_t           level;
} ui_page_ent_t;

/* ---------- 框架提供的能力 ---------- */
void    page_goto(const char *page_id);   /* 跳页（内部走页面表） */
void    phase_set(uint8_t ph);            /* 设置本页阶段（0 起） */
uint8_t phase_get(void);
int     param_get(const char *name);      /* 全局参数（dip/bt_on/unit_yd/...） */
int     param_toggle(const char *name);
void    ui_log(const char *fmt, ...);
void    ui_meas_request(void);            /* 请框架发起一次测距，结果以 ui_event_t 回页 */

/* 组合件：一档 = 若干行开/关 + 箭头指向 */
int  group_set(const char *name, int value);

/* 单位：距离显示统一走这里（页面里不要自己乘系数） */
void ui_show_dist(const char *comp, float meters, uint8_t state);

#endif /* UI_PAGE_H */
