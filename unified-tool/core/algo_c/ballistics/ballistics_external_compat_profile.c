/*
 * 默认外部板兼容表。
 *
 * 这个文件是受控同步目标：训练结果先在 data/ 下生成并通过 52 条 C 回归，随后
 * 才允许上位机将生成包替换到这里。默认禁用保证新 SDK 不会改变原物理核心行为。
 */
#include "ballistics_internal.h"

#include <stddef.h>

const ballistics_external_compat_profile_t g_ballistics_external_compat_profile = {
    "external_board_compat_unconfigured", /* profile_id */
    0,                                     /* profile_version */
    0U,                                    /* profile_crc32 */
    0,                                     /* enabled */
    NULL,                                  /* g1_points */
    0,                                     /* g1_point_count */
    NULL,                                  /* g7_points */
    0                                      /* g7_point_count */
};
