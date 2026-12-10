/*
 * 自动生成的外部弹道板兼容 profile。
 *
 * 训练目标是复现已缓存的购买外板输出，不代表实弹真值；基础物理入口
 * ballistics_core_solve() 不会调用本文件。仅 ballistics_external_compat_solve()
 * 在调用方明确选择时读取此表。请勿手工编辑，修改后必须重新导出并验证。
 */
#include "ballistics_internal.h"

static const ballistics_external_compat_point_t g_external_board_compat_g1_points[] = {
    { 50, 0, 0 },
    { 100, 0, 1 },
    { 150, 0, 2 },
    { 200, 0, 1 },
    { 250, 0, -2 },
    { 300, 0, -14 },
    { 400, 0, -27 },
    { 500, 0, -57 },
    { 600, 0, -98 },
    { 700, 0, -154 },
    { 800, 0, -232 },
    { 900, 0, -303 },
    { 1000, 0, -407 },
    { 1200, 0, -648 },
    { 1400, 0, -971 },
    { 1600, 0, -1374 },
    { 1800, 0, -1864 },
    { 1900, 0, -2147 },
    { 1950, 0, -2290 },
    { 2000, 0, -2455 },
};

static const ballistics_external_compat_point_t g_external_board_compat_g7_points[] = {
    { 50, 0, 0 },
    { 100, 0, 1 },
    { 150, 0, 1 },
    { 200, 0, 1 },
    { 250, 0, -7 },
    { 300, 0, -26 },
    { 400, 0, -51 },
    { 500, 0, -104 },
    { 600, 0, -165 },
    { 700, 0, -237 },
    { 800, 0, -337 },
    { 900, 0, -445 },
    { 1000, 0, -592 },
    { 1200, 0, -947 },
    { 1400, 0, -1456 },
    { 1600, 0, -2142 },
    { 1800, 0, -3070 },
    { 1900, 0, -3648 },
    { 1950, 0, -3959 },
    { 2000, 0, -4305 },
};

/* 兼容 profile 元数据由导出器按量化表内容计算，供上位机和固件日志核对。 */
const ballistics_external_compat_profile_t g_ballistics_external_compat_profile = {
    "external_board_compat_v1_cd89f680ab63a83d",
    1,
    0x860FD400U,
    1,
    g_external_board_compat_g1_points,
    20,
    g_external_board_compat_g7_points,
    20
};
