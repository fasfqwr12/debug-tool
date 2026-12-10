/**
 * @file oled1312_cfg.c
 * @brief 组件表实体（自动生成，勿手改）
 *
 * ========== 这一页在干什么 ==========
 *
 * 上位机的 components_v3.json 里，每个组件写的是「档位 → 元素清单」。
 * 本文件把它原样翻成 C 表：
 *     档0 = { UI_EL_S20 }                 电池壳
 *     档1 = { UI_EL_S20, UI_EL_S19 }      电池壳 + 一格
 *     档3 = { UI_EL_S20, UI_EL_S19, UI_EL_S18, UI_EL_S17 }
 *
 * 元素编号 UI_EL_xxx 在 oled1312_seg_map.h 里注册，本文件不出现段号。
 *
 * ========== 一个组件的注释长什么样 ==========
 *
 *   横线分隔
 *   battery · 电池：外壳 S20；一格=S19；两格=S18+S19
 *     类型：Selector    档数：4    闪烁：半周期 250ms
 *     常亮外壳：S20      ← 每一档都会带上的元素
 *   横线分隔
 *
 * 字段含义见 oled1312_cfg.h 的 ui_comp_t，这里只放数据，不放逻辑。
 */
#include "oled1312_cfg.h"

/* ----------------------------------------------------------------
 * ai_club · AI 推荐杆图标
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：Q7(ai推荐杆) */
static const uint8_t E_AI_CLUB_0[] = { UI_EL_Q7 };

static const ui_state_t S_AI_CLUB[] = {
    { E_AI_CLUB_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_AI_CLUB_ALL[] = { UI_EL_Q7 };
static const ui_state_t O_AI_CLUB = { E_AI_CLUB_ALL, 1 };

/* ----------------------------------------------------------------
 * aim_frame · 瞄准外框
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：S26(瞄准外框) */
static const uint8_t E_AIM_FRAME_0[] = { UI_EL_S26 };

static const ui_state_t S_AIM_FRAME[] = {
    { E_AIM_FRAME_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_AIM_FRAME_ALL[] = { UI_EL_S26 };
static const ui_state_t O_AIM_FRAME = { E_AIM_FRAME_ALL, 1 };

/* ----------------------------------------------------------------
 * aim_point · 测距瞄准标志
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：S25(测距瞄准测距标志) */
static const uint8_t E_AIM_POINT_0[] = { UI_EL_S25 };

static const ui_state_t S_AIM_POINT[] = {
    { E_AIM_POINT_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_AIM_POINT_ALL[] = { UI_EL_S25 };
static const ui_state_t O_AIM_POINT = { E_AIM_POINT_ALL, 1 };

/* ----------------------------------------------------------------
 * battery · 电池：外壳 S20；一格=S19；两格=S18+S19；三格=S17+S18+S19
 *   类型：Selector    档数：4    闪烁：半周期 250ms
 *   常亮外壳：S20
 * ---------------------------------------------------------------- */
/* 档 0 EMPTY：S20(电池外壳) */
static const uint8_t E_BATTERY_0[] = { UI_EL_S20 };
/* 档 1 ONE：S20(电池外壳) + S19(电池的第一格) */
static const uint8_t E_BATTERY_1[] = { UI_EL_S20, UI_EL_S19 };
/* 档 2 TWO：S20(电池外壳) + S19(电池的第一格) + S18(电池的第二格) */
static const uint8_t E_BATTERY_2[] = { UI_EL_S20, UI_EL_S19, UI_EL_S18 };
/* 档 3 THREE：S20(电池外壳) + S19(电池的第一格) + S18(电池的第二格) + S17(电池第三格) */
static const uint8_t E_BATTERY_3[] = { UI_EL_S20, UI_EL_S19, UI_EL_S18, UI_EL_S17 };

static const ui_state_t S_BATTERY[] = {
    { E_BATTERY_0, 1 },   /* EMPTY */
    { E_BATTERY_1, 2 },   /* ONE */
    { E_BATTERY_2, 3 },   /* TWO */
    { E_BATTERY_3, 4 },   /* THREE */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_BATTERY_ALL[] = { UI_EL_S20, UI_EL_S19, UI_EL_S18, UI_EL_S17 };
static const ui_state_t O_BATTERY = { E_BATTERY_ALL, 4 };

/* ----------------------------------------------------------------
 * bluetooth · 蓝牙图标
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：Q1(蓝牙) */
static const uint8_t E_BLUETOOTH_0[] = { UI_EL_Q1 };

static const ui_state_t S_BLUETOOTH[] = {
    { E_BLUETOOTH_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_BLUETOOTH_ALL[] = { UI_EL_Q1 };
static const ui_state_t O_BLUETOOTH = { E_BLUETOOTH_ALL, 1 };

/* ----------------------------------------------------------------
 * caddy_mode · caddy mode 文字
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：S40(caddymode 文字) */
static const uint8_t E_CADDY_MODE_0[] = { UI_EL_S40 };

static const ui_state_t S_CADDY_MODE[] = {
    { E_CADDY_MODE_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_CADDY_MODE_ALL[] = { UI_EL_S40 };
static const ui_state_t O_CADDY_MODE = { E_CADDY_MODE_ALL, 1 };

/* ----------------------------------------------------------------
 * club · 组合：两行数码管 + 箭头
 *   类型：Group    档数：5
 * ---------------------------------------------------------------- */
/* 档 0（NONE）：upper_club=灭 lower_club=灭，箭头=0 */
static const ui_group_row_t GR_CLUB_0[] = {
    { "upper_club", 0 },
    { "lower_club", 0 },
};
/* 档 1（STATE1）：upper_club=灭 lower_club=灭，箭头=4 */
static const ui_group_row_t GR_CLUB_1[] = {
    { "upper_club", 0 },
    { "lower_club", 0 },
};
/* 档 2（STATE2）：upper_club=亮 lower_club=灭，箭头=1 */
static const ui_group_row_t GR_CLUB_2[] = {
    { "upper_club", 1 },
    { "lower_club", 0 },
};
/* 档 3（STATE3）：upper_club=灭 lower_club=亮，箭头=2 */
static const ui_group_row_t GR_CLUB_3[] = {
    { "upper_club", 0 },
    { "lower_club", 1 },
};
/* 档 4（STATE4）：upper_club=亮 lower_club=亮，箭头=3 */
static const ui_group_row_t GR_CLUB_4[] = {
    { "upper_club", 1 },
    { "lower_club", 1 },
};

static const ui_group_state_t G_CLUB[] = {
    { 0, GR_CLUB_0, 2, 0 },
    { 1, GR_CLUB_1, 2, 4 },
    { 2, GR_CLUB_2, 2, 1 },
    { 3, GR_CLUB_3, 2, 2 },
    { 4, GR_CLUB_4, 2, 3 },
};
/* 组合件不自己画，交给子行 */
static const uint8_t E_CLUB_ALL[] = { 0 };
static const ui_state_t O_CLUB = { E_CLUB_ALL, 0 };

/* ----------------------------------------------------------------
 * club_dir · （旧）箭头，等价 club_arrow
 *   类型：Selector    档数：5    闪烁：半周期 500ms
 * ---------------------------------------------------------------- */
/* 档 0 NONE：全灭 */
static const uint8_t E_CLUB_DIR_0[] = { 0 };
/* 档 1 UP：S24/S24(上箭头+球杆) + S24/S24-2(上箭头+球杆) */
static const uint8_t E_CLUB_DIR_1[] = { UI_EL_S24__S24, UI_EL_S24__S24_2 };
/* 档 2 DOWN：S22(下箭头+球杆) */
static const uint8_t E_CLUB_DIR_2[] = { UI_EL_S22 };
/* 档 3 BOTH：S24(上箭头+球杆) + S24/S24-2(上箭头+球杆) + S22/S22(下箭头+球杆) + S22/S22-2(下箭头+球杆) */
static const uint8_t E_CLUB_DIR_3[] = { UI_EL_S24, UI_EL_S24__S24_2, UI_EL_S22__S22, UI_EL_S22__S22_2 };
/* 档 4 POLE：S24/S24-2(上箭头+球杆) */
static const uint8_t E_CLUB_DIR_4[] = { UI_EL_S24__S24_2 };

static const ui_state_t S_CLUB_DIR[] = {
    { E_CLUB_DIR_0, 0 },   /* NONE */
    { E_CLUB_DIR_1, 2 },   /* UP */
    { E_CLUB_DIR_2, 1 },   /* DOWN */
    { E_CLUB_DIR_3, 4 },   /* BOTH */
    { E_CLUB_DIR_4, 1 },   /* POLE */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_CLUB_DIR_ALL[] = { UI_EL_S24__S24, UI_EL_S24__S24_2, UI_EL_S22, UI_EL_S24, UI_EL_S22__S22, UI_EL_S22__S22_2 };
static const ui_state_t O_CLUB_DIR = { E_CLUB_DIR_ALL, 6 };

/* ----------------------------------------------------------------
 * crosshair · 十字准线（上下 S29/S27 + 左右 S28/S30）
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：S27(竖向下边准线) + S28(横向准线左边) + S29(竖向上边准线) + S30(横向准线右边) */
static const uint8_t E_CROSSHAIR_0[] = { UI_EL_S27, UI_EL_S28, UI_EL_S29, UI_EL_S30 };

static const ui_state_t S_CROSSHAIR[] = {
    { E_CROSSHAIR_0, 4 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_CROSSHAIR_ALL[] = { UI_EL_S27, UI_EL_S28, UI_EL_S29, UI_EL_S30 };
static const ui_state_t O_CROSSHAIR = { E_CROSSHAIR_ALL, 4 };

/* ----------------------------------------------------------------
 * e_txt · (无说明)
 *   类型：Icon    档数：1    闪烁：半周期 100ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：S16(e模式文字图标反正) */
static const uint8_t E_E_TXT_0[] = { UI_EL_S16 };

static const ui_state_t S_E_TXT[] = {
    { E_E_TXT_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_E_TXT_ALL[] = { UI_EL_S16 };
static const ui_state_t O_E_TXT = { E_E_TXT_ALL, 1 };

/* ----------------------------------------------------------------
 * frame_green · 横框中果岭标志
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：S36(横框中的果岭标志) */
static const uint8_t E_FRAME_GREEN_0[] = { UI_EL_S36 };

static const ui_state_t S_FRAME_GREEN[] = {
    { E_FRAME_GREEN_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_FRAME_GREEN_ALL[] = { UI_EL_S36 };
static const ui_state_t O_FRAME_GREEN = { E_FRAME_GREEN_ALL, 1 };

/* ----------------------------------------------------------------
 * frame_left · 横框左边部分
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：S39(横框左部分) */
static const uint8_t E_FRAME_LEFT_0[] = { UI_EL_S39 };

static const ui_state_t S_FRAME_LEFT[] = {
    { E_FRAME_LEFT_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_FRAME_LEFT_ALL[] = { UI_EL_S39 };
static const ui_state_t O_FRAME_LEFT = { E_FRAME_LEFT_ALL, 1 };

/* ----------------------------------------------------------------
 * frame_right · 横框右边部分
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：S37(横框右边部分) */
static const uint8_t E_FRAME_RIGHT_0[] = { UI_EL_S37 };

static const ui_state_t S_FRAME_RIGHT[] = {
    { E_FRAME_RIGHT_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_FRAME_RIGHT_ALL[] = { UI_EL_S37 };
static const ui_state_t O_FRAME_RIGHT = { E_FRAME_RIGHT_ALL, 1 };

/* ----------------------------------------------------------------
 * golf_ball · 高尔夫球标志
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：S38(高尔夫球标志) */
static const uint8_t E_GOLF_BALL_0[] = { UI_EL_S38 };

static const ui_state_t S_GOLF_BALL[] = {
    { E_GOLF_BALL_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_GOLF_BALL_ALL[] = { UI_EL_S38 };
static const ui_state_t O_GOLF_BALL = { E_GOLF_BALL_ALL, 1 };

/* ----------------------------------------------------------------
 * green · 果岭图标
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：Q6(果岭) */
static const uint8_t E_GREEN_0[] = { UI_EL_Q6 };

static const ui_state_t S_GREEN[] = {
    { E_GREEN_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_GREEN_ALL[] = { UI_EL_Q6 };
static const ui_state_t O_GREEN = { E_GREEN_ALL, 1 };

/* ----------------------------------------------------------------
 * light_ring · 装饰光圈三层：1 最外 / 3 最内；默认亮 3+2 两圈
 *   类型：Selector    档数：6    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 NONE：全灭 */
static const uint8_t E_LIGHT_RING_0[] = { 0 };
/* 档 1 RING3：S1/S1-3(装饰光圈方位180° 分为三层 1 是最外  3是最内 2 是中间) + S2/S2-3(你说的方位都没问题) + S3/S3-3(你说的方位都没问题) + S4/S4-3(你说的方位都没问题) + S5/S5-3(你说的方位都没问题) + S6/S6-3(你说的方位都没问题) + S7/S7-3(你说的方位都没问题) + S8/S8-3(你说的方位都没问题) */
static const uint8_t E_LIGHT_RING_1[] = { UI_EL_S1__S1_3, UI_EL_S2__S2_3, UI_EL_S3__S3_3, UI_EL_S4__S4_3, UI_EL_S5__S5_3, UI_EL_S6__S6_3, UI_EL_S7__S7_3, UI_EL_S8__S8_3 };
/* 档 2 RING2：S1/S1-2(装饰光圈方位180° 分为三层 1 是最外  3是最内 2 是中间) + S2/S2-2(你说的方位都没问题) + S3/S3-2(你说的方位都没问题) + S4/S4-2(你说的方位都没问题) + S5/S5-2(你说的方位都没问题) + S6/S6-2(你说的方位都没问题) + S7/S7-2(你说的方位都没问题) + S8/S8-2(你说的方位都没问题) */
static const uint8_t E_LIGHT_RING_2[] = { UI_EL_S1__S1_2, UI_EL_S2__S2_2, UI_EL_S3__S3_2, UI_EL_S4__S4_2, UI_EL_S5__S5_2, UI_EL_S6__S6_2, UI_EL_S7__S7_2, UI_EL_S8__S8_2 };
/* 档 3 RING1：S1/S1-1(装饰光圈方位180° 分为三层 1 是最外  3是最内 2 是中间) + S2/S2-1(你说的方位都没问题) + S3/S3-1(你说的方位都没问题) + S4/S4-1(你说的方位都没问题) + S5/S5-1(你说的方位都没问题) + S6/S6-1(你说的方位都没问题) + S7/S7-1(你说的方位都没问题) + S8/S8-1(你说的方位都没问题) */
static const uint8_t E_LIGHT_RING_3[] = { UI_EL_S1__S1_1, UI_EL_S2__S2_1, UI_EL_S3__S3_1, UI_EL_S4__S4_1, UI_EL_S5__S5_1, UI_EL_S6__S6_1, UI_EL_S7__S7_1, UI_EL_S8__S8_1 };
/* 档 4 RING32：S1/S1-3(装饰光圈方位180° 分为三层 1 是最外  3是最内 2 是中间) + S2/S2-3(你说的方位都没问题) + S3/S3-3(你说的方位都没问题) + S4/S4-3(你说的方位都没问题) + S5/S5-3(你说的方位都没问题) + S6/S6-3(你说的方位都没问题) + S7/S7-3(你说的方位都没问题) + S8/S8-3(你说的方位都没问题) + S1/S1-2(装饰光圈方位180° 分为三层 1 是最外  3是最内 2 是中间) + S2/S2-2(你说的方位都没问题) + S3/S3-2(你说的方位都没问题) + S4/S4-2(你说的方位都没问题) + S5/S5-2(你说的方位都没问题) + S6/S6-2(你说的方位都没问题) + S7/S7-2(你说的方位都没问题) + S8/S8-2(你说的方位都没问题) */
static const uint8_t E_LIGHT_RING_4[] = { UI_EL_S1__S1_3, UI_EL_S2__S2_3, UI_EL_S3__S3_3, UI_EL_S4__S4_3, UI_EL_S5__S5_3, UI_EL_S6__S6_3, UI_EL_S7__S7_3, UI_EL_S8__S8_3, UI_EL_S1__S1_2, UI_EL_S2__S2_2, UI_EL_S3__S3_2, UI_EL_S4__S4_2, UI_EL_S5__S5_2, UI_EL_S6__S6_2, UI_EL_S7__S7_2, UI_EL_S8__S8_2 };
/* 档 5 RING12：S1/S1-1(装饰光圈方位180° 分为三层 1 是最外  3是最内 2 是中间) + S2/S2-1(你说的方位都没问题) + S3/S3-1(你说的方位都没问题) + S4/S4-1(你说的方位都没问题) + S5/S5-1(你说的方位都没问题) + S6/S6-1(你说的方位都没问题) + S7/S7-1(你说的方位都没问题) + S8/S8-1(你说的方位都没问题) + S1/S1-2(装饰光圈方位180° 分为三层 1 是最外  3是最内 2 是中间) + S2/S2-2(你说的方位都没问题) + S3/S3-2(你说的方位都没问题) + S4/S4-2(你说的方位都没问题) + S5/S5-2(你说的方位都没问题) + S6/S6-2(你说的方位都没问题) + S7/S7-2(你说的方位都没问题) + S8/S8-2(你说的方位都没问题) */
static const uint8_t E_LIGHT_RING_5[] = { UI_EL_S1__S1_1, UI_EL_S2__S2_1, UI_EL_S3__S3_1, UI_EL_S4__S4_1, UI_EL_S5__S5_1, UI_EL_S6__S6_1, UI_EL_S7__S7_1, UI_EL_S8__S8_1, UI_EL_S1__S1_2, UI_EL_S2__S2_2, UI_EL_S3__S3_2, UI_EL_S4__S4_2, UI_EL_S5__S5_2, UI_EL_S6__S6_2, UI_EL_S7__S7_2, UI_EL_S8__S8_2 };

static const ui_state_t S_LIGHT_RING[] = {
    { E_LIGHT_RING_0, 0 },   /* NONE */
    { E_LIGHT_RING_1, 8 },   /* RING3 */
    { E_LIGHT_RING_2, 8 },   /* RING2 */
    { E_LIGHT_RING_3, 8 },   /* RING1 */
    { E_LIGHT_RING_4, 16 },   /* RING32 */
    { E_LIGHT_RING_5, 16 },   /* RING12 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_LIGHT_RING_ALL[] = { UI_EL_S1__S1_3, UI_EL_S2__S2_3, UI_EL_S3__S3_3, UI_EL_S4__S4_3, UI_EL_S5__S5_3, UI_EL_S6__S6_3, UI_EL_S7__S7_3, UI_EL_S8__S8_3, UI_EL_S1__S1_2, UI_EL_S2__S2_2, UI_EL_S3__S3_2, UI_EL_S4__S4_2, UI_EL_S5__S5_2, UI_EL_S6__S6_2, UI_EL_S7__S7_2, UI_EL_S8__S8_2, UI_EL_S1__S1_1, UI_EL_S2__S2_1, UI_EL_S3__S3_1, UI_EL_S4__S4_1, UI_EL_S5__S5_1, UI_EL_S6__S6_1, UI_EL_S7__S7_1, UI_EL_S8__S8_1 };
static const ui_state_t O_LIGHT_RING = { E_LIGHT_RING_ALL, 24 };

/* ----------------------------------------------------------------
 * lower_club · 下杆显示区（2 位 11 段，D11/D12）
 *   类型：Line    档数：2    闪烁：半周期 500ms
 * ---------------------------------------------------------------- */
/* 各位（从左到右） */
/* 第 1 位 = D12（下杆显示区右2） */
static const uint8_t E_LOWER_CLUB_D0[] = { UI_EL_D12 };
/* 第 2 位 = D11（下杆显示区右1） */
static const uint8_t E_LOWER_CLUB_D1[] = { UI_EL_D11 };
static const ui_state_t D_LOWER_CLUB[] = {
    { E_LOWER_CLUB_D0, 1 },
    { E_LOWER_CLUB_D1, 1 },
};
/* 单位图标 */
static const ui_unit_t U_LOWER_CLUB[] = {
};
/* 整块：所有位 + 所有单位图标 */
static const uint8_t E_LOWER_CLUB_ALL[] = { UI_EL_D12, UI_EL_D11 };
static const ui_state_t O_LOWER_CLUB = { E_LOWER_CLUB_ALL, 2 };

/* ----------------------------------------------------------------
 * m_txt · (无说明)
 *   类型：Icon    档数：1    闪烁：半周期 100ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：S14(M表示模式？文字图标反正) */
static const uint8_t E_M_TXT_0[] = { UI_EL_S14 };

static const ui_state_t S_M_TXT[] = {
    { E_M_TXT_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_M_TXT_ALL[] = { UI_EL_S14 };
static const ui_state_t O_M_TXT = { E_M_TXT_ALL, 1 };

/* ----------------------------------------------------------------
 * main_display · 主显示区（4 位 7 段，D5-D8，右1=最右位）
 *   类型：Line    档数：4    闪烁：半周期 500ms
 * ---------------------------------------------------------------- */
/* 各位（从左到右） */
/* 第 1 位 = D8（主显示区右4） */
static const uint8_t E_MAIN_DISPLAY_D0[] = { UI_EL_D8 };
/* 第 2 位 = D7（主显示区右3） */
static const uint8_t E_MAIN_DISPLAY_D1[] = { UI_EL_D7 };
/* 第 3 位 = D6（主显示区右2） */
static const uint8_t E_MAIN_DISPLAY_D2[] = { UI_EL_D6 };
/* 第 4 位 = D5（主显示区右1） */
static const uint8_t E_MAIN_DISPLAY_D3[] = { UI_EL_D5 };
static const ui_state_t D_MAIN_DISPLAY[] = {
    { E_MAIN_DISPLAY_D0, 1 },
    { E_MAIN_DISPLAY_D1, 1 },
    { E_MAIN_DISPLAY_D2, 1 },
    { E_MAIN_DISPLAY_D3, 1 },
};
/* 单位图标 */
static const ui_unit_t U_MAIN_DISPLAY[] = {
};
/* 整块：所有位 + 所有单位图标 */
static const uint8_t E_MAIN_DISPLAY_ALL[] = { UI_EL_D8, UI_EL_D7, UI_EL_D6, UI_EL_D5 };
static const ui_state_t O_MAIN_DISPLAY = { E_MAIN_DISPLAY_ALL, 4 };

/* ----------------------------------------------------------------
 * man_text · man 文字
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：S34(man) */
static const uint8_t E_MAN_TEXT_0[] = { UI_EL_S34 };

static const ui_state_t S_MAN_TEXT[] = {
    { E_MAN_TEXT_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_MAN_TEXT_ALL[] = { UI_EL_S34 };
static const ui_state_t O_MAN_TEXT = { E_MAN_TEXT_ALL, 1 };

/* ----------------------------------------------------------------
 * mark · 标记图标
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：Q5(标记) */
static const uint8_t E_MARK_0[] = { UI_EL_Q5 };

static const ui_state_t S_MARK[] = {
    { E_MARK_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_MARK_ALL[] = { UI_EL_Q5 };
static const ui_state_t O_MARK = { E_MARK_ALL, 1 };

/* ----------------------------------------------------------------
 * player · 人群四组：MAN / WOMAN / PRO / MAN PRO（wo 与 man 叠加成 woman，pro 与 man 叠加成 man pro）
 *   类型：Selector    档数：6    闪烁：半周期 500ms
 * ---------------------------------------------------------------- */
/* 档 0 HIDDEN：全灭 */
static const uint8_t E_PLAYER_0[] = { 0 };
/* 档 1 MAN：S34(man) */
static const uint8_t E_PLAYER_1[] = { UI_EL_S34 };
/* 档 2 WOMAN：S35(wo) + S34(man) */
static const uint8_t E_PLAYER_2[] = { UI_EL_S35, UI_EL_S34 };
/* 档 3 PRO：S33(pro文字) */
static const uint8_t E_PLAYER_3[] = { UI_EL_S33 };
/* 档 4 MAN_PRO：S34(man) + S33(pro文字) */
static const uint8_t E_PLAYER_4[] = { UI_EL_S34, UI_EL_S33 };
/* 档 5 WOMAN_PRO：S35(wo) + S34(man) + S33(pro文字) */
static const uint8_t E_PLAYER_5[] = { UI_EL_S35, UI_EL_S34, UI_EL_S33 };

static const ui_state_t S_PLAYER[] = {
    { E_PLAYER_0, 0 },   /* HIDDEN */
    { E_PLAYER_1, 1 },   /* MAN */
    { E_PLAYER_2, 2 },   /* WOMAN */
    { E_PLAYER_3, 1 },   /* PRO */
    { E_PLAYER_4, 2 },   /* MAN_PRO */
    { E_PLAYER_5, 3 },   /* WOMAN_PRO */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_PLAYER_ALL[] = { UI_EL_S34, UI_EL_S35, UI_EL_S33 };
static const ui_state_t O_PLAYER = { E_PLAYER_ALL, 3 };

/* ----------------------------------------------------------------
 * pressure · 压强图标
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：Q4(压强) */
static const uint8_t E_PRESSURE_0[] = { UI_EL_Q4 };

static const ui_state_t S_PRESSURE[] = {
    { E_PRESSURE_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_PRESSURE_ALL[] = { UI_EL_Q4 };
static const ui_state_t O_PRESSURE = { E_PRESSURE_ALL, 1 };

/* ----------------------------------------------------------------
 * pro_text · pro 文字
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：S33(pro文字) */
static const uint8_t E_PRO_TEXT_0[] = { UI_EL_S33 };

static const ui_state_t S_PRO_TEXT[] = {
    { E_PRO_TEXT_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_PRO_TEXT_ALL[] = { UI_EL_S33 };
static const ui_state_t O_PRO_TEXT = { E_PRO_TEXT_ALL, 1 };

/* ----------------------------------------------------------------
 * rain_fog · 雨雾图标
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：Q13(雨雾图标) */
static const uint8_t E_RAIN_FOG_0[] = { UI_EL_Q13 };

static const ui_state_t S_RAIN_FOG[] = {
    { E_RAIN_FOG_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_RAIN_FOG_ALL[] = { UI_EL_Q13 };
static const ui_state_t O_RAIN_FOG = { E_RAIN_FOG_ALL, 1 };

/* ----------------------------------------------------------------
 * rain_water · 水滴
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：Q2(水滴) */
static const uint8_t E_RAIN_WATER_0[] = { UI_EL_Q2 };

static const ui_state_t S_RAIN_WATER[] = {
    { E_RAIN_WATER_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_RAIN_WATER_ALL[] = { UI_EL_Q2 };
static const ui_state_t O_RAIN_WATER = { E_RAIN_WATER_ALL, 1 };

/* ----------------------------------------------------------------
 * setup_bar · 设置修饰横杠
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：S31(设置修饰横杠) */
static const uint8_t E_SETUP_BAR_0[] = { UI_EL_S31 };

static const ui_state_t S_SETUP_BAR[] = {
    { E_SETUP_BAR_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_SETUP_BAR_ALL[] = { UI_EL_S31 };
static const ui_state_t O_SETUP_BAR = { E_SETUP_BAR_ALL, 1 };

/* ----------------------------------------------------------------
 * setup_text · setup 文字
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：S32(setup文字) */
static const uint8_t E_SETUP_TEXT_0[] = { UI_EL_S32 };

static const ui_state_t S_SETUP_TEXT[] = {
    { E_SETUP_TEXT_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_SETUP_TEXT_ALL[] = { UI_EL_S32 };
static const ui_state_t O_SETUP_TEXT = { E_SETUP_TEXT_ALL, 1 };

/* ----------------------------------------------------------------
 * sub2_display · 副2显示区（2 位，D9/D10，含度数符号 Q8、小数点 Q9）
 *   类型：Line    档数：2    闪烁：半周期 500ms
 * ---------------------------------------------------------------- */
/* 各位（从左到右） */
/* 第 1 位 = D10（副2显示区右2） */
static const uint8_t E_SUB2_DISPLAY_D0[] = { UI_EL_D10 };
/* 第 2 位 = D9（副2显示区右1） */
static const uint8_t E_SUB2_DISPLAY_D1[] = { UI_EL_D9 };
static const ui_state_t D_SUB2_DISPLAY[] = {
    { E_SUB2_DISPLAY_D0, 1 },
    { E_SUB2_DISPLAY_D1, 1 },
};
/* 单位图标 */
static const ui_unit_t U_SUB2_DISPLAY[] = {
};
/* 整块：所有位 + 所有单位图标 */
static const uint8_t E_SUB2_DISPLAY_ALL[] = { UI_EL_D10, UI_EL_D9 };
static const ui_state_t O_SUB2_DISPLAY = { E_SUB2_DISPLAY_ALL, 2 };

/* ----------------------------------------------------------------
 * sub_display · 副显示区（4 位 7 段，D1-D4，右1=最右位）
 *   类型：Line    档数：4    闪烁：半周期 500ms
 * ---------------------------------------------------------------- */
/* 各位（从左到右） */
/* 第 1 位 = D4（副显示区右4） */
static const uint8_t E_SUB_DISPLAY_D0[] = { UI_EL_D4 };
/* 第 2 位 = D3（副显示区右3） */
static const uint8_t E_SUB_DISPLAY_D1[] = { UI_EL_D3 };
/* 第 3 位 = D2（副显示区右2） */
static const uint8_t E_SUB_DISPLAY_D2[] = { UI_EL_D2 };
/* 第 4 位 = D1（副显示区右1） */
static const uint8_t E_SUB_DISPLAY_D3[] = { UI_EL_D1 };
static const ui_state_t D_SUB_DISPLAY[] = {
    { E_SUB_DISPLAY_D0, 1 },
    { E_SUB_DISPLAY_D1, 1 },
    { E_SUB_DISPLAY_D2, 1 },
    { E_SUB_DISPLAY_D3, 1 },
};
/* 单位图标 */
static const ui_unit_t U_SUB_DISPLAY[] = {
};
/* 整块：所有位 + 所有单位图标 */
static const uint8_t E_SUB_DISPLAY_ALL[] = { UI_EL_D4, UI_EL_D3, UI_EL_D2, UI_EL_D1 };
static const ui_state_t O_SUB_DISPLAY = { E_SUB_DISPLAY_ALL, 4 };

/* ----------------------------------------------------------------
 * temperature · 温度图标
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：Q3(温度) */
static const uint8_t E_TEMPERATURE_0[] = { UI_EL_Q3 };

static const ui_state_t S_TEMPERATURE[] = {
    { E_TEMPERATURE_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_TEMPERATURE_ALL[] = { UI_EL_Q3 };
static const ui_state_t O_TEMPERATURE = { E_TEMPERATURE_ALL, 1 };

/* ----------------------------------------------------------------
 * unit · 距离单位（M / Yd）
 *   类型：Selector    档数：2    闪烁：半周期 500ms
 * ---------------------------------------------------------------- */
/* 档 0 M：S13(M 单位文字) */
static const uint8_t E_UNIT_0[] = { UI_EL_S13 };
/* 档 1 YD：S12(Yd 单位文字) */
static const uint8_t E_UNIT_1[] = { UI_EL_S12 };

static const ui_state_t S_UNIT[] = {
    { E_UNIT_0, 1 },   /* M */
    { E_UNIT_1, 1 },   /* YD */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_UNIT_ALL[] = { UI_EL_S13, UI_EL_S12 };
static const ui_state_t O_UNIT = { E_UNIT_ALL, 2 };

/* ----------------------------------------------------------------
 * upper_club · 上杆显示区（2 位 11 段，D13/D14）
 *   类型：Line    档数：2    闪烁：半周期 500ms
 * ---------------------------------------------------------------- */
/* 各位（从左到右） */
/* 第 1 位 = D14（上杆显示区右2） */
static const uint8_t E_UPPER_CLUB_D0[] = { UI_EL_D14 };
/* 第 2 位 = D13（上杆显示区右1） */
static const uint8_t E_UPPER_CLUB_D1[] = { UI_EL_D13 };
static const ui_state_t D_UPPER_CLUB[] = {
    { E_UPPER_CLUB_D0, 1 },
    { E_UPPER_CLUB_D1, 1 },
};
/* 单位图标 */
static const ui_unit_t U_UPPER_CLUB[] = {
};
/* 整块：所有位 + 所有单位图标 */
static const uint8_t E_UPPER_CLUB_ALL[] = { UI_EL_D14, UI_EL_D13 };
static const ui_state_t O_UPPER_CLUB = { E_UPPER_CLUB_ALL, 2 };

/* ----------------------------------------------------------------
 * w_txt · (无说明)
 *   类型：Icon    档数：1    闪烁：半周期 100ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：S15(w模式文字图标反正) */
static const uint8_t E_W_TXT_0[] = { UI_EL_S15 };

static const ui_state_t S_W_TXT[] = {
    { E_W_TXT_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_W_TXT_ALL[] = { UI_EL_S15 };
static const ui_state_t O_W_TXT = { E_W_TXT_ALL, 1 };

/* ----------------------------------------------------------------
 * wind · (无说明)
 *   类型：Icon    档数：1    闪烁：半周期 100ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：S11(风速标识) */
static const uint8_t E_WIND_0[] = { UI_EL_S11 };

static const ui_state_t S_WIND[] = {
    { E_WIND_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_WIND_ALL[] = { UI_EL_S11 };
static const ui_state_t O_WIND = { E_WIND_ALL, 1 };

/* ----------------------------------------------------------------
 * wind_unit · 风速单位（m/s / mph）
 *   类型：Selector    档数：2    闪烁：半周期 500ms
 * ---------------------------------------------------------------- */
/* 档 0 MS：S9(风速相关的单位m/s 单位文字) */
static const uint8_t E_WIND_UNIT_0[] = { UI_EL_S9 };
/* 档 1 MPH：S10(风速相关的单位mph 单位文字) */
static const uint8_t E_WIND_UNIT_1[] = { UI_EL_S10 };

static const ui_state_t S_WIND_UNIT[] = {
    { E_WIND_UNIT_0, 1 },   /* MS */
    { E_WIND_UNIT_1, 1 },   /* MPH */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_WIND_UNIT_ALL[] = { UI_EL_S9, UI_EL_S10 };
static const ui_state_t O_WIND_UNIT = { E_WIND_UNIT_ALL, 2 };

/* ----------------------------------------------------------------
 * wo_text · wo 文字
 *   类型：Icon    档数：1    闪烁：半周期 300ms
 * ---------------------------------------------------------------- */
/* 档 0 亮：S35(wo) */
static const uint8_t E_WO_TEXT_0[] = { UI_EL_S35 };

static const ui_state_t S_WO_TEXT[] = {
    { E_WO_TEXT_0, 1 },   /* 亮 */
};
/* 整块：各档并集，自检用 */
static const uint8_t E_WO_TEXT_ALL[] = { UI_EL_S35 };
static const ui_state_t O_WO_TEXT = { E_WO_TEXT_ALL, 1 };

/* ========== 组件表本体（顺序 = UI_ID_xxx） ========== */
const ui_comp_t UI_COMPS[] = {
    /* ai_club · AI 推荐杆图标 */
    { "ai_club", UI_T_ICON, 1, 300, 0, S_AI_CLUB, NULL, 0, NULL, 0, NULL, 0, NULL, &O_AI_CLUB, "AI" },
    /* aim_frame · 瞄准外框 */
    { "aim_frame", UI_T_ICON, 1, 300, 0, S_AIM_FRAME, NULL, 0, NULL, 0, NULL, 0, NULL, &O_AIM_FRAME, "" },
    /* aim_point · 测距瞄准标志 */
    { "aim_point", UI_T_ICON, 1, 300, 0, S_AIM_POINT, NULL, 0, NULL, 0, NULL, 0, NULL, &O_AIM_POINT, "" },
    /* battery · 电池：外壳 S20；一格=S19；两格=S18+S19；三格=S17+S18+S19 */
    { "battery", UI_T_SELECTOR, 4, 250, 3, S_BATTERY, NULL, 0, NULL, 0, NULL, 0, NULL, &O_BATTERY, "S20=S19=S18+S19=S17+S18+S19" },
    /* bluetooth · 蓝牙图标 */
    { "bluetooth", UI_T_ICON, 1, 300, 0, S_BLUETOOTH, NULL, 0, NULL, 0, NULL, 0, NULL, &O_BLUETOOTH, "" },
    /* caddy_mode · caddy mode 文字 */
    { "caddy_mode", UI_T_ICON, 1, 300, 0, S_CADDY_MODE, NULL, 0, NULL, 0, NULL, 0, NULL, &O_CADDY_MODE, "caddy mode" },
    /* club · 组合：两行数码管 + 箭头 */
    { "club", UI_T_GROUP, 5, 0, 0, NULL, NULL, 0, NULL, 0, G_CLUB, 5, "club_dir", &O_CLUB, "+" },
    /* club_dir · （旧）箭头，等价 club_arrow */
    { "club_dir", UI_T_SELECTOR, 5, 500, 0, S_CLUB_DIR, NULL, 0, NULL, 0, NULL, 0, NULL, &O_CLUB_DIR, "club_arrow" },
    /* crosshair · 十字准线（上下 S29/S27 + 左右 S28/S30） */
    { "crosshair", UI_T_ICON, 1, 300, 0, S_CROSSHAIR, NULL, 0, NULL, 0, NULL, 0, NULL, &O_CROSSHAIR, "S29/S27 +  S28/S30" },
    /* e_txt · (无说明) */
    { "e_txt", UI_T_ICON, 1, 100, 0, S_E_TXT, NULL, 0, NULL, 0, NULL, 0, NULL, &O_E_TXT, "" },
    /* frame_green · 横框中果岭标志 */
    { "frame_green", UI_T_ICON, 1, 300, 0, S_FRAME_GREEN, NULL, 0, NULL, 0, NULL, 0, NULL, &O_FRAME_GREEN, "" },
    /* frame_left · 横框左边部分 */
    { "frame_left", UI_T_ICON, 1, 300, 0, S_FRAME_LEFT, NULL, 0, NULL, 0, NULL, 0, NULL, &O_FRAME_LEFT, "" },
    /* frame_right · 横框右边部分 */
    { "frame_right", UI_T_ICON, 1, 300, 0, S_FRAME_RIGHT, NULL, 0, NULL, 0, NULL, 0, NULL, &O_FRAME_RIGHT, "" },
    /* golf_ball · 高尔夫球标志 */
    { "golf_ball", UI_T_ICON, 1, 300, 0, S_GOLF_BALL, NULL, 0, NULL, 0, NULL, 0, NULL, &O_GOLF_BALL, "" },
    /* green · 果岭图标 */
    { "green", UI_T_ICON, 1, 300, 0, S_GREEN, NULL, 0, NULL, 0, NULL, 0, NULL, &O_GREEN, "" },
    /* light_ring · 装饰光圈三层：1 最外 / 3 最内；默认亮 3+2 两圈 */
    { "light_ring", UI_T_SELECTOR, 6, 300, 4, S_LIGHT_RING, NULL, 0, NULL, 0, NULL, 0, NULL, &O_LIGHT_RING, "1  / 3  3+2" },
    /* lower_club · 下杆显示区（2 位 11 段，D11/D12） */
    { "lower_club", UI_T_LINE, 2, 500, 0, NULL, D_LOWER_CLUB, 2, U_LOWER_CLUB, 0, NULL, 0, NULL, &O_LOWER_CLUB, "2  11 D11/D12" },
    /* m_txt · (无说明) */
    { "m_txt", UI_T_ICON, 1, 100, 0, S_M_TXT, NULL, 0, NULL, 0, NULL, 0, NULL, &O_M_TXT, "" },
    /* main_display · 主显示区（4 位 7 段，D5-D8，右1=最右位） */
    { "main_display", UI_T_LINE, 4, 500, 0, NULL, D_MAIN_DISPLAY, 4, U_MAIN_DISPLAY, 0, NULL, 0, NULL, &O_MAIN_DISPLAY, "4  7 D5-D81=" },
    /* man_text · man 文字 */
    { "man_text", UI_T_ICON, 1, 300, 0, S_MAN_TEXT, NULL, 0, NULL, 0, NULL, 0, NULL, &O_MAN_TEXT, "man" },
    /* mark · 标记图标 */
    { "mark", UI_T_ICON, 1, 300, 0, S_MARK, NULL, 0, NULL, 0, NULL, 0, NULL, &O_MARK, "" },
    /* player · 人群四组：MAN / WOMAN / PRO / MAN PRO（wo 与 man 叠加成 woman，pro 与 man 叠加成 man pro） */
    { "player", UI_T_SELECTOR, 6, 500, 5, S_PLAYER, NULL, 0, NULL, 0, NULL, 0, NULL, &O_PLAYER, "MAN / WOMAN / PRO / MAN PROwo  man  womanpro  man  man pro" },
    /* pressure · 压强图标 */
    { "pressure", UI_T_ICON, 1, 300, 0, S_PRESSURE, NULL, 0, NULL, 0, NULL, 0, NULL, &O_PRESSURE, "" },
    /* pro_text · pro 文字 */
    { "pro_text", UI_T_ICON, 1, 300, 0, S_PRO_TEXT, NULL, 0, NULL, 0, NULL, 0, NULL, &O_PRO_TEXT, "pro" },
    /* rain_fog · 雨雾图标 */
    { "rain_fog", UI_T_ICON, 1, 300, 0, S_RAIN_FOG, NULL, 0, NULL, 0, NULL, 0, NULL, &O_RAIN_FOG, "" },
    /* rain_water · 水滴 */
    { "rain_water", UI_T_ICON, 1, 300, 0, S_RAIN_WATER, NULL, 0, NULL, 0, NULL, 0, NULL, &O_RAIN_WATER, "" },
    /* setup_bar · 设置修饰横杠 */
    { "setup_bar", UI_T_ICON, 1, 300, 0, S_SETUP_BAR, NULL, 0, NULL, 0, NULL, 0, NULL, &O_SETUP_BAR, "" },
    /* setup_text · setup 文字 */
    { "setup_text", UI_T_ICON, 1, 300, 0, S_SETUP_TEXT, NULL, 0, NULL, 0, NULL, 0, NULL, &O_SETUP_TEXT, "setup" },
    /* sub2_display · 副2显示区（2 位，D9/D10，含度数符号 Q8、小数点 Q9） */
    { "sub2_display", UI_T_LINE, 2, 500, 0, NULL, D_SUB2_DISPLAY, 2, U_SUB2_DISPLAY, 0, NULL, 0, NULL, &O_SUB2_DISPLAY, "22 D9/D10 Q8 Q9" },
    /* sub_display · 副显示区（4 位 7 段，D1-D4，右1=最右位） */
    { "sub_display", UI_T_LINE, 4, 500, 0, NULL, D_SUB_DISPLAY, 4, U_SUB_DISPLAY, 0, NULL, 0, NULL, &O_SUB_DISPLAY, "4  7 D1-D41=" },
    /* temperature · 温度图标 */
    { "temperature", UI_T_ICON, 1, 300, 0, S_TEMPERATURE, NULL, 0, NULL, 0, NULL, 0, NULL, &O_TEMPERATURE, "" },
    /* unit · 距离单位（M / Yd） */
    { "unit", UI_T_SELECTOR, 2, 500, 0, S_UNIT, NULL, 0, NULL, 0, NULL, 0, NULL, &O_UNIT, "M / Yd" },
    /* upper_club · 上杆显示区（2 位 11 段，D13/D14） */
    { "upper_club", UI_T_LINE, 2, 500, 0, NULL, D_UPPER_CLUB, 2, U_UPPER_CLUB, 0, NULL, 0, NULL, &O_UPPER_CLUB, "2  11 D13/D14" },
    /* w_txt · (无说明) */
    { "w_txt", UI_T_ICON, 1, 100, 0, S_W_TXT, NULL, 0, NULL, 0, NULL, 0, NULL, &O_W_TXT, "" },
    /* wind · (无说明) */
    { "wind", UI_T_ICON, 1, 100, 0, S_WIND, NULL, 0, NULL, 0, NULL, 0, NULL, &O_WIND, "" },
    /* wind_unit · 风速单位（m/s / mph） */
    { "wind_unit", UI_T_SELECTOR, 2, 500, 0, S_WIND_UNIT, NULL, 0, NULL, 0, NULL, 0, NULL, &O_WIND_UNIT, "m/s / mph" },
    /* wo_text · wo 文字 */
    { "wo_text", UI_T_ICON, 1, 300, 0, S_WO_TEXT, NULL, 0, NULL, 0, NULL, 0, NULL, &O_WO_TEXT, "wo" },
};

const uint16_t UI_COMP_COUNT = sizeof(UI_COMPS) / sizeof(UI_COMPS[0]);

const char *const UI_COMP_NAMES[UI_ID_COUNT] = {
    "ai_club",
    "aim_frame",
    "aim_point",
    "battery",
    "bluetooth",
    "caddy_mode",
    "club",
    "club_dir",
    "crosshair",
    "e_txt",
    "frame_green",
    "frame_left",
    "frame_right",
    "golf_ball",
    "green",
    "light_ring",
    "lower_club",
    "m_txt",
    "main_display",
    "man_text",
    "mark",
    "player",
    "pressure",
    "pro_text",
    "rain_fog",
    "rain_water",
    "setup_bar",
    "setup_text",
    "sub2_display",
    "sub_display",
    "temperature",
    "unit",
    "upper_club",
    "w_txt",
    "wind",
    "wind_unit",
    "wo_text",
};
