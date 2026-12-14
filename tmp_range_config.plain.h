/**
 * @file    range_config.h
 * @brief   测距配置 — 频率表·光速·尺子长度·校准补偿
 *          / Ranging configuration: freqs, light-speed, rulers, calibration compensation
 *
 * 中文:
 * - 替代老代码中的全局变量: Frequency[10], All_Speed, RULER_*_LENTH 宏, First_enter。
 * - 所有配置封装到 range_config_t 结构体，从 cal_data 加载后运行时计算尺子长度。
 *
 * English:
 * - Replaces legacy global variables/macros (Frequency[10], All_Speed, RULER_*_LENTH, First_enter).
 * - All configuration is stored in range_config_t; ruler lengths are computed at runtime from cal_data.
 *
 * 职责边界 / Ownership boundary:
 * - 本文件负责“基础量纲与物理配置”：
 *   频率表、尺子长度、光速、距离范围、以及与这些基础量直接相关的纯算法入口。
 * - 允许放这里的内容：DISTANCE_MIN/MAX、默认频率、尺子索引、range_config_t 结构与纯数学函数。
 * - 不应该放这里的内容：
 *   1) 主链路策略阈值（属于 profile.h / profile_strategy.h）
 *   2) 老算法/辅助模块门限（属于 measure_config.h）
 * - 以后像 DISTANCE_MIN/MAX 这类基础量纲配置只允许在本文件定义，不得在其他配置头重复定义。
 *
 * Mapping / 映射关系:
 * - FREQ_IDX_* (0..3) aligns with measure_core "channel" indices:
 *   0=160M, 1=159M, 2=134M, 3=129M.
 * - The names "160M/159M/..." are historical labels; actual default PLL values are not exactly those MHz.
 */
/* L3 Contract:
 * - 职责: 承载采样/测距/校准算法与流程编排。
 * - 输入/输出: 输入为采样数据与配置参数，输出为工作点/相位/距离等结果。
 * - 副作用: 通过 L2 触发硬件会话与参数更新。
 * - 依赖: hw_system_request 与相关算法子模块。 */


#ifndef __RANGE_CONFIG_H
#define __RANGE_CONFIG_H

#include <stdint.h>
#include <stdbool.h>
#include "pll_profile.h"

/*============================================================================
 * 常量
 *============================================================================*/
#define FREQ_COUNT          4       /* 中文: 4 个频率档位 / EN: 4 frequency slots */

/* 频率档位索引 (与 PLL ruler 对应) / Frequency indices (match PLL ruler) */
#define FREQ_IDX_160M       0       /* 精尺 (~0.750m) */
#define FREQ_IDX_159M       1
#define FREQ_IDX_134M       2
#define FREQ_IDX_129M       3       /* 粗尺 (~0.867m) */

/* 默认 PLL 输出频率 (Hz)
 * / Default PLL output frequencies (Hz)
 *
 * 中文:
 * - 由共享的 PLL profile 宏统一选择，确保算法侧频率语义与 Si5351 实际配置一致。
 * - 当前仅保留两组:
 *   1) unified 当前频率
 *   2) 30hmini 运行时低频组
 *
 * English:
 * - Selected from the shared PLL profile macros so the math side stays aligned
 *   with the actual Si5351 register tables.
 * - Only two profiles are kept now:
 *   1) current unified frequencies
 *   2) 30hmini runtime low-frequency set
 */
#if (PLL_PROFILE_SELECT == PLL_PROFILE_CURRENT)
#define PLL_RULE3_STATIC_TEST_OFF   0u
#define PLL_RULE3_STATIC_TEST_120M  120u
#define PLL_RULE3_STATIC_TEST_133M  133u
#define PLL_RULE3_STATIC_TEST_150M  150u
#define PLL_RULE3_STATIC_TEST_170M  170u
#define PLL_RULE3_STATIC_TEST_190M  190u

#ifndef PLL_RULE3_STATIC_TEST_SELECT
#define PLL_RULE3_STATIC_TEST_SELECT PLL_RULE3_STATIC_TEST_OFF
#endif

#define DEFAULT_FREQ_160M   195480000.0
#define DEFAULT_FREQ_159M   180800000.0
#define DEFAULT_FREQ_134M   178600000.0  /* aligned with 30hmini WRJK_PLL_10K register table output */
#if (PLL_RULE3_STATIC_TEST_SELECT == PLL_RULE3_STATIC_TEST_120M)
#define DEFAULT_FREQ_129M   120000000.0
#elif (PLL_RULE3_STATIC_TEST_SELECT == PLL_RULE3_STATIC_TEST_133M)
#define DEFAULT_FREQ_129M   133000000.0
#elif (PLL_RULE3_STATIC_TEST_SELECT == PLL_RULE3_STATIC_TEST_150M)
#define DEFAULT_FREQ_129M   150000000.0
#elif (PLL_RULE3_STATIC_TEST_SELECT == PLL_RULE3_STATIC_TEST_170M)
#define DEFAULT_FREQ_129M   170000000.0
#elif (PLL_RULE3_STATIC_TEST_SELECT == PLL_RULE3_STATIC_TEST_190M)
#define DEFAULT_FREQ_129M   190000000.0
#else
#define DEFAULT_FREQ_129M   176480000.0  /* aligned with 30hmini WRJK_PLL_10K register table output */
#endif
#elif (PLL_PROFILE_SELECT == PLL_PROFILE_30HMINI_RUNTIME)
#define DEFAULT_FREQ_160M   150800000.0
#define DEFAULT_FREQ_159M   143800000.0
#define DEFAULT_FREQ_134M   133800000.0
#define DEFAULT_FREQ_129M   133000000.0
#else
#error "Unsupported PLL_PROFILE_SELECT in range_config.h"
#endif

/* 距离范围 / distance range */
#define DISTANCE_MIN        0.05f   /* 最小有效距离 (m) */
#define DISTANCE_MAX        150.0f  /* 最大量程 (m), 双收150m项目 */

/*============================================================================
 * 配置结构体 — 替代散落的全局变量和宏
 *============================================================================*/

typedef struct {
    /* PLL 频率表 (Hz) / PLL frequency table (Hz) */
    double  freq_hz[FREQ_COUNT];

    /* 尺子长度 (m) — 运行时由 light_speed / (2 * freq) 计算
     * / Ruler lengths (m), computed at runtime as light_speed/(2*freq) */
    double  ruler_len[FREQ_COUNT];

    /* 差频尺子长度 (兼容保留) / differential ruler (legacy compat) */
    double  ruler_diff_len;     /* c / (2 * ((f3-f4) - (f1-f2))) */
    double  ruler_beat_len;     /* c / (2 * 800000) 拍频尺子 */

    /* 两两差频组合尺子 (C(4,2)=6, 从粗到细排序)
     * / Pairwise differential rulers (sorted longest-first for coarse-to-fine chain) */
#define COMBIN_RULER_COUNT  6
    double  combin_ruler_len[COMBIN_RULER_COUNT];      /* 差频尺子长度 (m) */
    uint8_t combin_ruler_max_fi[COMBIN_RULER_COUNT];   /* 高频索引 */
    uint8_t combin_ruler_min_fi[COMBIN_RULER_COUNT];   /* 低频索引 */

    /* 光速 (m/s) — 从 cal_data 加载 / speed of light (m/s) loaded from cal_data */
    double  light_speed;

    /* 当前功率模式的 4 频率校准相位补偿 (°)
     * / Per-mode phase compensation for 4 freqs (degrees) */
    float   cal_phase[FREQ_COUNT];

    /* 光速校准系数 / speed calibration factors */
    float   speed_k;            /* k = standard / measured (默认 1.0) */
    float   speed_offset_m;     /* 残差补偿 (m, 默认 0.0)
                                 * 中文: 当前主流程通常通过 cal_data_get_speed_offset(...) 获取分段 offset；
                                 *       该字段保留用于兼容/离线算法或未来统一入口。
                                 * EN:   Main pipeline typically queries a piecewise offset from cal_data;
                                 *       this field is kept for compatibility/offline use. */

    /* 初始化标志 / initialized flag */
    bool    initialized;
} range_config_t;

/*============================================================================
 * API
 *============================================================================*/

/**
 * @brief 初始化测距配置 — 从 cal_data 加载光速/校准补偿，计算尺子长度
 * @param cfg       输出: 配置结构体
 * @param cal       输入: 校准数据 (从 cal_data_load 获取)
 * @param mode_idx  功率模式索引 (0=LL, 1=HH, ...) — 决定用哪组校准相位
 * @return 0=成功, -1=使用了默认值
 *         / 0=loaded from cal, -1=defaults used (cal missing or not loaded)
 */
struct cal_data_s;  /* 前向声明，避免循环包含 */
int range_config_init(range_config_t *cfg, const void *cal, uint8_t mode_idx);

/**
 * @brief 重新计算尺子长度 (光速变化后调用)
 * @param cfg   配置结构体
 */
void range_config_update_rulers(range_config_t *cfg);

/**
 * @brief 切换功率模式时更新校准相位
 * @param cfg       配置结构体
 * @param cal       校准数据
 * @param mode_idx  新的功率模式索引
 */
void range_config_set_mode(range_config_t *cfg, const void *cal, uint8_t mode_idx);

/**
 * @brief 用默认值初始化 (无 cal_data 时)
 * @param cfg   输出
 */
void range_config_set_defaults(range_config_t *cfg);

/*============================================================================
 * 纯算法函数 — 距离计算 (零硬件调用，可 PC 端测试)
 *============================================================================*/

/**
 * @brief 相位 → 单频距离
 * @param measured_phase  测量相位 (°)
 * @param cal_phase       校准补偿相位 (°)
 * @param ruler_len       尺子长度 (m)
 * @return 距离 (m)
 * @details
 * 中文: distance = normalize(measured_phase - cal_phase) / 360 * ruler_len
 * EN:   distance = normalize(measured_phase - cal_phase) / 360 * ruler_len
 */
float range_phase_to_distance(float measured_phase, float cal_phase, double ruler_len);

/**
 * @brief 粗精尺子组合
 * @param fine_ruler_len  精尺长度 (m)
 * @param coarse_dist     粗测距离 (m)
 * @param fine_dist       精测距离 (m)
 * @return 组合后距离 (m)
 */
float range_combine_ruler(float fine_ruler_len, float coarse_dist, float fine_dist);

/**
 * @brief 应用光速校准补偿
 * @param raw_distance    原始距离 (m)
 * @param speed_k         k 系数 (默认 1.0)
 * @param speed_offset    残差补偿 (m, 默认 0.0)
 * @return 校准后距离 (m)
 */
float range_apply_speed_correction(float raw_distance, float speed_k, float speed_offset);

/**
 * @brief 相位校正 (两频率相位差, 归一化到 0~360°)
 * @param phase1  频率1相位 (°)
 * @param phase2  频率2相位 (°)
 * @return 相位差 (0~360°)
 */
float range_phase_correct(float phase1, float phase2);

#endif /* __RANGE_CONFIG_H */





