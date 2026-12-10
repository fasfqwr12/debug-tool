/**
 * @file oled1312_cfg.h
 * @brief 组件表定义（自动生成，勿手改）
 *
 * ========== 组件 = 元素的组合 ==========
 *
 * 元素在最底层注册（oled1312_seg_map.h 的 UI_EL_xxx），
 * 这里只写「哪几个元素一起亮」：
 *
 *     档2 = { UI_EL_S18, UI_EL_S19 }
 *
 * 不出现段号，也不出现位图。
 *
 * ========== 四种类型 ==========
 *   UI_T_LINE      段码行：按位点亮，可带单位图标
 *   UI_T_SELECTOR  多档：电量、箭头
 *   UI_T_ICON      单图标
 *   UI_T_GROUP     组合件：几行子组件 + 箭头
 */
#ifndef OLED1312_CFG_H
#define OLED1312_CFG_H

#include <stdint.h>
#include <stddef.h>   /* NULL */
#include "oled1312_ids.h"
#include "oled1312_seg_map.h"

#define UI_FB_BYTES 48   /* 384 位，位号 = SEG 号 */

/** 组件类型 */
typedef enum {
    UI_T_LINE     = 0,  /* 段码行 */
    UI_T_SELECTOR = 1,  /* 多档选择 */
    UI_T_ICON     = 2,  /* 单图标 */
    UI_T_GROUP    = 3   /* 组合件 */
} ui_type_t;

/** 一个显示状态：一组元素编号（ui_elem_t） */
typedef struct {
    const uint8_t *elems;   /* ui_elem_t 数组 */
    uint8_t        count;   /* 元素个数 */
} ui_state_t;

/** 单位图标：单位名 → 元素编号（Line 用） */
typedef struct {
    const char *unit;   /* "m" / "yd" */
    uint8_t     elem;   /* ui_elem_t */
} ui_unit_t;

/** 组合件的一行：某个子组件开还是关 */
typedef struct {
    const char *row;    /* 子组件名 */
    uint8_t     on;
} ui_group_row_t;

/** 组合件的一档 */
typedef struct {
    uint8_t               value;
    const ui_group_row_t *rows;
    uint8_t               rowCount;
    int8_t                arrow;   /* -1=不指 */
} ui_group_state_t;

/** 一个组件（UI_COMPS[] 的一行） */
typedef struct {
    const char *name;        /* 组件名 = 协议字段名 */
    uint8_t     type;        /* ui_type_t */
    uint8_t     stateCount;
    uint16_t    blinkMs;     /* 闪烁半周期，0=不支持 */
    uint8_t     defSel;      /* 上电默认档 */
    const ui_state_t *states;      /* Selector/Icon 各档 */
    const ui_state_t *digits;      /* Line 各位 */
    uint8_t     digitCount;
    const ui_unit_t *units;        /* Line 单位图标 */
    uint8_t     unitCount;
    const ui_group_state_t *groups;/* Group 各档 */
    uint8_t     groupCount;
    const char *arrow;
    const ui_state_t *own;   /* 整块（自检） */
    const char *note;
} ui_comp_t;

extern const ui_comp_t UI_COMPS[];
extern const uint16_t  UI_COMP_COUNT;

#define UI_COMP_N 37

#endif /* OLED1312_CFG_H */
