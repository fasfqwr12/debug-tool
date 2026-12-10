/**
 * @file oled1312_ids.h
 * @brief 组件编号（应用层唯一认的东西，自动生成，勿手改）
 * @note UI_ID_xxx 是组件（装配级），UI_EL_xxx 是元素（段级，见 seg_map.h）。
 *       页面用组件，组件用元素，别跨层。
 */
#ifndef OLED1312_IDS_H
#define OLED1312_IDS_H

typedef enum {
    UI_ID_AI_CLUB = 0,   /* AI 推荐杆图标 */
    UI_ID_AIM_FRAME = 1,   /* 瞄准外框 */
    UI_ID_AIM_POINT = 2,   /* 测距瞄准标志 */
    UI_ID_BATTERY = 3,   /* 电池：外壳 S20；一格=S19；两格=S18+S19；三格=S17+S18+S19 */
    UI_ID_BLUETOOTH = 4,   /* 蓝牙图标 */
    UI_ID_CADDY_MODE = 5,   /* caddy mode 文字 */
    UI_ID_CLUB = 6,   /* 组合：两行数码管 + 箭头 */
    UI_ID_CLUB_DIR = 7,   /* （旧）箭头，等价 club_arrow */
    UI_ID_CROSSHAIR = 8,   /* 十字准线（上下 S29/S27 + 左右 S28/S30） */
    UI_ID_E_TXT = 9,
    UI_ID_FRAME_GREEN = 10,   /* 横框中果岭标志 */
    UI_ID_FRAME_LEFT = 11,   /* 横框左边部分 */
    UI_ID_FRAME_RIGHT = 12,   /* 横框右边部分 */
    UI_ID_GOLF_BALL = 13,   /* 高尔夫球标志 */
    UI_ID_GREEN = 14,   /* 果岭图标 */
    UI_ID_LIGHT_RING = 15,   /* 装饰光圈三层：1 最外 / 3 最内；默认亮 3+2 两圈 */
    UI_ID_LOWER_CLUB = 16,   /* 下杆显示区（2 位 11 段，D11/D12） */
    UI_ID_M_TXT = 17,
    UI_ID_MAIN_DISPLAY = 18,   /* 主显示区（4 位 7 段，D5-D8，右1=最右位） */
    UI_ID_MAN_TEXT = 19,   /* man 文字 */
    UI_ID_MARK = 20,   /* 标记图标 */
    UI_ID_PLAYER = 21,   /* 人群四组：MAN / WOMAN / PRO / MAN PRO（wo 与 man 叠加成 woman，pro 与 man 叠加成 man pro） */
    UI_ID_PRESSURE = 22,   /* 压强图标 */
    UI_ID_PRO_TEXT = 23,   /* pro 文字 */
    UI_ID_RAIN_FOG = 24,   /* 雨雾图标 */
    UI_ID_RAIN_WATER = 25,   /* 水滴 */
    UI_ID_SETUP_BAR = 26,   /* 设置修饰横杠 */
    UI_ID_SETUP_TEXT = 27,   /* setup 文字 */
    UI_ID_SUB2_DISPLAY = 28,   /* 副2显示区（2 位，D9/D10，含度数符号 Q8、小数点 Q9） */
    UI_ID_SUB_DISPLAY = 29,   /* 副显示区（4 位 7 段，D1-D4，右1=最右位） */
    UI_ID_TEMPERATURE = 30,   /* 温度图标 */
    UI_ID_UNIT = 31,   /* 距离单位（M / Yd） */
    UI_ID_UPPER_CLUB = 32,   /* 上杆显示区（2 位 11 段，D13/D14） */
    UI_ID_W_TXT = 33,
    UI_ID_WIND = 34,
    UI_ID_WIND_UNIT = 35,   /* 风速单位（m/s / mph） */
    UI_ID_WO_TEXT = 36,   /* wo 文字 */
    UI_ID_COUNT = 37
} ui_comp_id_t;

extern const char *const UI_COMP_NAMES[UI_ID_COUNT];

#endif /* OLED1312_IDS_H */
