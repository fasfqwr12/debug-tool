#include "i2_tof_algo_core.h"

#include <stddef.h>
#include <string.h>

#ifndef I2_TOF_ALGO_NO_TRACE_TEXT
#define I2_TOF_ALGO_NO_TRACE_TEXT 0
#endif

#define I2_PK_STAGE1_MAX_HITS 2
#define I2_PK_STAGE2_MAX_HITS 4
#define I2_PK_STAGE3_MAX_HITS 6
#define I2_PK_TRACK_MATCH_BIN_DEFAULT 3
#define I2_PK_TRACK_MATCH_BIN_RUNTIME 6

#define I2_PHYS_ALIGN_K_X1000000 2143447740LL
#define I2_PHYS_ALIGN_FRONT_B_S0_MM -2566
#define I2_PHYS_ALIGN_FRONT_B_S1_MM -2575
#define I2_PHYS_ALIGN_FRONT_B_S2_MM -7171
#define I2_PHYS_ALIGN_PEAK_B_S0_MM -7040
#define I2_PHYS_ALIGN_PEAK_B_S1_MM -7505
#define I2_PHYS_ALIGN_PEAK_B_S2_MM -11930
#define I2_PHYS_ALIGN_POINT_PICKOFF 0
#define I2_PHYS_ALIGN_POINT_FRONT 1
#define I2_PHYS_ALIGN_POINT_PEAK 2
#define I2_PHYS_ALIGN_POINT_MODE I2_PHYS_ALIGN_POINT_FRONT

#define I2_PK_W1_APPEAR 5
#define I2_PK_W1_POS    5
#define I2_PK_W1_TREND  10
#define I2_PK_W1_Z      35
#define I2_PK_W1_QUALITY 40
#define I2_PK_W1_SHAPE  0

#define I2_PK_W2_APPEAR 5
#define I2_PK_W2_POS    5
#define I2_PK_W2_TREND  25
#define I2_PK_W2_Z      30
#define I2_PK_W2_QUALITY 30
#define I2_PK_W2_SHAPE  0

#define I2_PK_W3_APPEAR 5
#define I2_PK_W3_POS    5
#define I2_PK_W3_TREND  30
#define I2_PK_W3_Z      30
#define I2_PK_W3_QUALITY 30
#define I2_PK_W3_SHAPE  0

#define I2_PK_W4_APPEAR 5
#define I2_PK_W4_POS    5
#define I2_PK_W4_TREND  30
#define I2_PK_W4_Z      25
#define I2_PK_W4_QUALITY 35
#define I2_PK_W4_SHAPE  0

#define I2_PK_RELEASE_SCORE_MIN 70
#define I2_PK_RELEASE_GAP_MIN   10
#define I2_PK_RELEASE_RATIO_MIN 110
#define I2_PK_RELEASE_HIT_MIN   5
#define I2_PK_RELEASE_HIT_RATE_MIN 60
#define I2_PK_RELEASE_MARGIN_RATIO_MIN 105
#define I2_PK_RELEASE_VALID_HIT_MIN 3
#define I2_PK_RELEASE_VALID_TAIL_MIN 3
#define I2_PK_RELEASE_HORIZONTAL_GAP_MIN 25
#define I2_PK_RELEASE_STRONG_HORIZONTAL_GAP_MIN 40
#define I2_PK_RELEASE_MIN_SEG   4
#define I2_PK_RELEASE_WIDTH_X100_MAX 700
#define I2_PK_RELEASE_PROMINENCE_MIN 380
#define I2_PK_FAST_RELEASE_MIN_SEG 2
#define I2_PK_FAST_RELEASE_VALID_HIT_MIN 2
#define I2_PK_FAST_RELEASE_HIT_RATE_MIN 70
#define I2_PK_FAST_RELEASE_HORIZONTAL_GAP_MIN 30
#define I2_PK_FAST_RELEASE_SCORE_MIN 40
#define I2_PK_FAST_RELEASE_Z_X100_MIN 850
#define I2_PK_LATE_RELEASE_MIN_SEG 8
#define I2_PK_LATE_RELEASE_HIT_MIN 8
#define I2_PK_LATE_RELEASE_TAIL_MIN 6
#define I2_PK_LATE_RELEASE_HIT_RATE_MIN 75
#define I2_PK_LATE_RELEASE_SCORE_MIN 63
#define I2_PK_LATE_RELEASE_Z_X100_MIN 440
#define I2_PK_LATE_RELEASE_PROMINENCE_MIN 500
#define I2_PK_LATE_RELEASE_HORIZONTAL_GAP_MIN 15
#define I2_PK_LEGACY_LATE_VALID_TAIL_MIN 5
#define I2_PK_LEGACY_LATE_STRONG_HORIZONTAL_MIN 40
#define I2_PK_LEGACY_LATE_STRONG_MARGIN_MIN 900
#define I2_PK_LEGACY_LATE_STRONG_Z_X100_MIN 500
#define I2_PK_TOP4_RELEASE_REAR_MIN_INDEX 80
#define I2_PK_TOP4_RELEASE_MIN_SEG_DEFAULT 7
#ifndef I2_PK_TOP4_RELEASE_MIN_SEG_3K
#define I2_PK_TOP4_RELEASE_MIN_SEG_3K 14
#endif
#define I2_PK_TOP4_RELEASE_HIT_MIN 2
#define I2_PK_TOP4_RELEASE_HIT_RATE_MIN 35
#define I2_PK_TOP4_RELEASE_TAIL_MIN 1
#define I2_PK_TOP4_RELEASE_VALID_TAIL_MIN 0
#define I2_PK_TOP4_RELEASE_SCORE_MIN 45
#define I2_PK_TOP4_RELEASE_Z_X100_MIN 300
#define I2_PK_TOP4_RELEASE_PROMINENCE_MIN 120
#define I2_PK_TOP4_RELEASE_HORIZONTAL_MIN 35
#define I2_PK_TOP4_RELEASE_TRACK_GAP_MIN 0
#define I2_PK_TOP4_RELEASE_MARGIN_MIN 120
#define I2_PK_TOP4_RELEASE_CURRENT_MARGIN_MIN 160
#define I2_PK_TOP4_RELEASE_CURRENT_Z_X100_MIN 320
#define I2_PK_TOP4_AMBIG_MARGIN_RATIO_X100 105
#define I2_PK_TOP4_AMBIG_SCORE_GAP_MIN 20
#define I2_PK_RUNTIME_CURRENT_RELEASE_MIN_SEG 7
#ifndef I2_PK_RUNTIME_CURRENT_RELEASE_MIN_SEG_3K
#define I2_PK_RUNTIME_CURRENT_RELEASE_MIN_SEG_3K 14
#endif
#define I2_PK_RUNTIME_CURRENT_RELEASE_REAR_MIN_INDEX 80
#define I2_PK_RUNTIME_CURRENT_RELEASE_MARGIN_MIN 180
#define I2_PK_RUNTIME_CURRENT_RELEASE_Z_X100_MIN 500
#define I2_PK_RUNTIME_MATURE_RELEASE_MIN_SEG 7
#define I2_PK_RUNTIME_MATURE_RELEASE_REAR_MIN_INDEX 80
#define I2_PK_RUNTIME_MATURE_RELEASE_MARGIN_MIN 170
#define I2_PK_RUNTIME_MATURE_RELEASE_Z_X100_MIN 320
#define I2_PK_RUNTIME_MATURE_RELEASE_TRACK_MARGIN_MIN 800
#define I2_PK_RUNTIME_MATURE_RELEASE_TAIL_MIN 3
#define I2_PK_RUNTIME_MATURE_RELEASE_VALID_TAIL_MIN 3
#define I2_PK_RUNTIME_BACKED_RELEASE_MIN_SEG 10
#ifndef I2_PK_RUNTIME_BACKED_RELEASE_MIN_SEG_3K
#define I2_PK_RUNTIME_BACKED_RELEASE_MIN_SEG_3K 14
#endif
#define I2_PK_RUNTIME_BACKED_RELEASE_REAR_MIN_INDEX 80
#define I2_PK_RUNTIME_BACKED_RELEASE_MARGIN_MIN 170
#define I2_PK_RUNTIME_BACKED_RELEASE_Z_X100_MIN 270
#define I2_PK_RUNTIME_BACKED_RELEASE_TRACK_SCORE_MIN 50
#define I2_PK_RUNTIME_BACKED_RELEASE_TRACK_MARGIN_MIN 140
#define I2_PK_RUNTIME_BACKED_RELEASE_HIT_MIN 5
#define I2_PK_RUNTIME_BACKED_RELEASE_TAIL_MIN 5
#define I2_PK_RUNTIME_BACKED_RELEASE_GAP_ALLOW_NEG 15
#define I2_PK_RUNTIME_BACKED_RELEASE_HORIZONTAL_MIN 25
#define I2_PK_RUNTIME_BACKED_RELEASE_CLEAR_HORIZONTAL_MIN 25
#define I2_PK_RUNTIME_BACKED_RELEASE_CLEAR_MARGIN_MIN 170
#define I2_PK_RUNTIME_BACKED_RELEASE_CLEAR_Z_X100_MIN 360
#define I2_PK_RUNTIME_FRONT_TAIL_END 80
#define I2_PK_RUNTIME_FRONT_TAIL_Z_X100_MAX 150
#define I2_PK_RUNTIME_FRONT_TAIL_MARGIN_MAX 700

/* 只保留固定头部忽略点数。S2/最后一段忽略 0..8 共 9 点;
 * 之后不再把 0..100 当成 front-risk 特殊区。 */
#define I2_TOF_STAGE2_SEARCH_START 9
#define I2_TOF_CANDIDATE_SCAN_START 1
#define I2_TOF_TARGET_MIN_INDEX 3
#define I2_TOF_FRONT_RISK_END 9
#define I2_TOF_FRONT_ALT_SCORE_MIN 0
#define I2_TOF_FRONT_ALT_Z_X100_MIN 350
#define I2_TOF_FRONT_ALT_PROMINENCE_MIN 70
#define I2_POST_MATCHED_PEAK_MIN 400
#define I2_POST_MATCHED_RADIUS 8
#define I2_POST_MATCHED_MAX_DELTA 2

/* PK 轨迹成熟度按一次完整随机累加上限计分。
 * 这样对空里的“短期 5/5 连续假稳定”不会因为 tail/age=100% 被打成满分。 */
#define I2_PK_MATURITY_ACCUM_TOTAL 14

#if !I2_TOF_ALGO_NO_TRACE_TEXT
#include <stdio.h>
#include <stdlib.h>
#include <stdarg.h>
#endif

/*
 * i2_wave_replay.c
 *
 * 现状定位:
 * - 这是“微影 i2 波形回放”的单入口 C 实现, 供上位机通过 DLL 重放历史/实时波形。
 * - 当前版本的重点是先把 replay 跑通, 还没有完全拆成设计稿里的
 *   tof_prepare_frame / tof_estimate_noise / tof_score_signal / tof_decide_state
 *   等独立模块。
 *
 * 和设计稿的对应关系:
 * 1. 帧输入层         -> i2_wave_replay_run() 入口参数 wav/n_bins/out
 * 2. 滤波层           -> apply_filter_layer() / apply_fir3_filter() / apply_matched_filter()
 * 3. 搜索窗口准备层   -> 按阶段固定忽略头部点, 之后候选一视同仁
 * 4. 粗峰与预处理层   -> select_peak_idx() / baseline_like_provider() / noise_stats_excluding_peak()
 * 5. 候选峰检测层     -> detect_peak_candidates() / select_target_candidate()
 * 6. 峰位精修层       -> peak/front/CFD/centroid 四路 pickoff A/B 输出
 * 7. 距离解算层       -> pickoff_x10 -> uncal_dist_mm / cal_dist_mm
 * 8. 评分判决层       -> signal_margin / adaptive_thr / z_like / confidence / gate
 * 9. 状态决策层       -> reject_reason / reject_code / final_gate
 * 10. 协议封包层      -> 本文件不直接封包, 只把调试字段写入 i2_wave_out_t
 *
 * 注意:
 * - 这里的 out 既是算法结果, 也是给 Python / UI / DB 用的调试字段集合。
 * - 这份代码目前是“行业算法骨架 replay 内核”, 不以复刻固件为目标。
 */

static int g_filter_mode = I2_FILTER_NONE;
static int32_t g_runtime_stage_id = 0;
static int32_t g_runtime_freq_raw = 0;
static int32_t g_runtime_pulse_width = 0;
static int clamp_i32(int v, int lo, int hi);

/* I2_TARGET_COMP_BEGIN */
#define I2_TARGET_COMP_VERSION "nn-20260526-123426"
#define I2_TARGET_COMP_BASE "firmware"
#define I2_TARGET_COMP_MODEL "nn_mlp_stage_freq_freq_pulse_s0s1"
#define I2_TARGET_COMP_FEATURES "compact int16 nn(freq_k,pulse_100); stage+freq S0/S1 only; S2 bypass"
#define I2_TARGET_COMP_HAS_RUNTIME 1
#define I2_TARGET_COMP_NN_IN 2
#define I2_TARGET_COMP_NN_H1 12
#define I2_TARGET_COMP_NN_H2 6
#define I2_TARGET_COMP_NN_X_Q 100000
typedef struct {
    int8_t stage_id;
    uint16_t freq_min_raw;
    uint16_t freq_max_raw;
    int16_t clamp_min_mm;
    int16_t clamp_max_mm;
    uint16_t q_w0;
    uint16_t q_b0;
    uint16_t q_w1;
    uint16_t q_b1;
    uint16_t q_w2;
    uint16_t q_b2;
    int32_t mean_q[I2_TARGET_COMP_NN_IN];
    int32_t std_q[I2_TARGET_COMP_NN_IN];
    int16_t w0_q[I2_TARGET_COMP_NN_IN][I2_TARGET_COMP_NN_H1];
    int16_t b0_q[I2_TARGET_COMP_NN_H1];
    int16_t w1_q[I2_TARGET_COMP_NN_H1][I2_TARGET_COMP_NN_H2];
    int16_t b1_q[I2_TARGET_COMP_NN_H2];
    int16_t w2_q[I2_TARGET_COMP_NN_H2];
    int32_t b2_q;
} i2_tof_target_nn_stage_t;
static const i2_tof_target_nn_stage_t g_i2_target_nn[] = {
    {
        0, 0, 3000, -916, 500, 24739, 7398, 5034, 3083, 2992, 2463,
        {205434, 549241},
        {14739, 5490},
        {
        {-9347, -8718, 23101, 32699, 3684, -16786, -7231, -22237, -10814, -11457, 3865, 11859},
        {4645, 4723, 29017, -10662, -2307, -11117, 3189, -912, -4258, 670, -7901, -8168},
        },
        {-5466, 19400, 22491, -1187, -8552, 32699, 21239, 4398, -3814, -4643, -3979, -2359},
        {
        {999, 17031, -5611, -7491, 530, 1199},
        {-3050, 20045, -2482, -4754, -2165, 1883},
        {-2562, 7339, -3440, 110, 2764, 158},
        {-5271, 10046, -862, 1918, 1457, -2893},
        {-749, 4606, 1189, -2202, -2420, 657},
        {-2900, 27466, -2207, -5818, 3256, -542},
        {-5573, 30885, -5498, -8619, 2190, -1120},
        {2224, 4585, 481, -1, -2329, 684},
        {-1303, -923, -1826, 2212, -449, -1459},
        {311, 6066, -757, 1167, 1868, -639},
        {-2233, -555, 342, -2751, -2667, 860},
        {-3746, 32695, -7955, -10268, -1312, -1660},
        },
        {-1680, 32697, -9736, -8877, -604, -3242},
        {-1406, -32690, -4027, -7491, -11516, -2073},
        -32691
    }, /* S0|2k S0 freq=[0,3000) S0|2k n=181 train=145 clamp=[-916,500] */
    {
        0, 3000, 10000, -799, 1500, 1744, 1251, 1271, 4921, 1494, 4636,
        {519557, 475543},
        {106083, 64940},
        {
        {11443, -1953, 11055, -2871, -3577, -9366, 2611, -21052, -8624, 5485, -7567, 32685},
        {105, -23244, 582, -13020, 9781, -140, -14766, 2581, 7944, -14873, 5422, -1067},
        },
        {14788, 20817, -1884, -6120, -9099, 32683, 11925, 9361, 1808, 9829, -4801, -18409},
        {
        {-9683, 10511, 2146, -408, 5912, -613},
        {-9304, 6664, -3859, -134, -5271, 1594},
        {-13205, -2684, -802, 55, 6142, 710},
        {-3452, 5723, -223, 504, -2484, -1183},
        {-5308, 8192, 3517, -431, -1453, -1096},
        {11757, 1477, 3009, -954, 7654, 2216},
        {4918, -1990, -5999, -575, 4472, 2552},
        {-14192, 604, 1446, -177, -10185, 1530},
        {3238, -4295, -4976, 613, 3445, 539},
        {9084, -1058, -2337, 332, 3700, 661},
        {-1421, 4881, 1047, -571, -5456, -1070},
        {-32685, -73, 3848, -309, 1164, 581},
        },
        {32699, 6304, -2739, -537, 29646, 5300},
        {32688, -10462, -10179, -942, 9042, 2971},
        32697
    }, /* S0|3-10k S0 freq=[3000,10000) S0|3-10k n=292 train=234 clamp=[-799,1500] */
    {
        1, 3000, 10000, -963, 1243, 588, 2648, 1777, 7074, 1939, 5503,
        {618369, 673483},
        {54126, 103844},
        {
        {-109, 3385, -882, 1566, 244, 419, 133, -32654, -9835, -195, 2169, 3769},
        {418, -333, 450, 310, 3494, 3914, 170, 2487, -1196, 3115, 1238, -4404},
        },
        {-5109, -10455, 32690, 2764, -7000, 21475, 13950, -6730, -30688, 30559, -14723, -4419},
        {
        {745, 3812, -194, -2221, 268, 707},
        {3100, -4083, 1692, 239, -1525, 5117},
        {10264, 275, -1402, 964, 1333, -275},
        {-579, 1124, -283, 341, 542, 1369},
        {-1054, 5794, -121, -883, 1091, -2597},
        {-2268, 15491, -4378, -2346, 7551, -15290},
        {2277, 3483, -236, -1697, 2336, -1149},
        {23488, -6966, 243, -3250, -6864, -1096},
        {30080, -4047, -8391, 30434, -13572, -19350},
        {-5049, -11535, 3813, -32683, 1800, 14646},
        {8435, -3987, 225, 8509, -5097, 589},
        {-1297, 15925, -860, -4612, 1230, -3368},
        },
        {4594, 32699, -4763, -18783, 1350, -11023},
        {2844, -21334, 4565, -32685, -7121, 23685},
        -32698
    }, /* S1|3-10k S1 freq=[3000,10000) S1|3-10k n=36 train=29 clamp=[-963,1243] */
};
static const int32_t g_i2_target_nn_count = (int32_t)(sizeof(g_i2_target_nn) / sizeof(g_i2_target_nn[0]));

static float i2_target_nn_relu(float v) { return (v > 0.0f) ? v : 0.0f; }
static int32_t i2_target_nn_round_i32(float v) { return (int32_t)((v >= 0.0f) ? (v + 0.5f) : (v - 0.5f)); }
static float i2_target_nn_scaled(int32_t v, int32_t q) { return (float)v / (float)q; }
static float i2_target_nn_x(int32_t v) { return (float)v / (float)I2_TARGET_COMP_NN_X_Q; }

static const i2_tof_target_nn_stage_t *i2_target_nn_find_model(int32_t stage_id, int32_t freq_raw)
{
    int32_t i;
    for (i = 0; i < g_i2_target_nn_count; ++i) {
        if (g_i2_target_nn[i].stage_id == stage_id && freq_raw >= g_i2_target_nn[i].freq_min_raw && freq_raw < g_i2_target_nn[i].freq_max_raw) return &g_i2_target_nn[i];
    }
    return NULL;
}

static float i2_target_nn_eval_mm(const i2_tof_target_nn_stage_t *m, int32_t freq_raw, int32_t pulse_width)
{
    float x[I2_TARGET_COMP_NN_IN];
    float h1[I2_TARGET_COMP_NN_H1];
    float h2[I2_TARGET_COMP_NN_H2];
    float out;
    int32_t i;
    int32_t j;
    if (m == NULL) return 0.0f;
    x[0] = (((float)freq_raw / 1000.0f) - i2_target_nn_x(m->mean_q[0])) / i2_target_nn_x(m->std_q[0]);
    x[1] = (((float)pulse_width / 100.0f) - i2_target_nn_x(m->mean_q[1])) / i2_target_nn_x(m->std_q[1]);
    for (j = 0; j < I2_TARGET_COMP_NN_H1; ++j) {
        float sum = i2_target_nn_scaled(m->b0_q[j], m->q_b0);
        for (i = 0; i < I2_TARGET_COMP_NN_IN; ++i) sum += x[i] * i2_target_nn_scaled(m->w0_q[i][j], m->q_w0);
        h1[j] = i2_target_nn_relu(sum);
    }
    for (j = 0; j < I2_TARGET_COMP_NN_H2; ++j) {
        float sum = i2_target_nn_scaled(m->b1_q[j], m->q_b1);
        for (i = 0; i < I2_TARGET_COMP_NN_H1; ++i) sum += h1[i] * i2_target_nn_scaled(m->w1_q[i][j], m->q_w1);
        h2[j] = i2_target_nn_relu(sum);
    }
    out = i2_target_nn_scaled(m->b2_q, m->q_b2);
    for (i = 0; i < I2_TARGET_COMP_NN_H2; ++i) out += h2[i] * i2_target_nn_scaled(m->w2_q[i], m->q_w2);
    return out;
}

static int32_t i2_tof_target_comp_runtime_mm(const i2_tof_algo_out_t *out, int32_t base_mm, int32_t freq_raw)
{
    int32_t stage_id = out ? out->stage_id : 0;
    int32_t pulse_width = g_runtime_pulse_width > 0 ? g_runtime_pulse_width : (out ? out->pulse_width : 0);
    const i2_tof_target_nn_stage_t *m = i2_target_nn_find_model(stage_id, freq_raw);
    int32_t corr;
    if (m == NULL) return base_mm;
    corr = i2_target_nn_round_i32(i2_target_nn_eval_mm(m, freq_raw, pulse_width));
    corr = clamp_i32(corr, m->clamp_min_mm, m->clamp_max_mm);
    return base_mm + corr;
}
/* I2_TARGET_COMP_END */

static int32_t div_round_i64(int64_t num, int32_t den)
{
    if (den <= 0) return 0;
    if (num >= 0) return (int32_t)((num + den / 2) / den);
    return (int32_t)(-(((-num) + den / 2) / den));
}

static int32_t i2_tof_front_stage_b_mm(int32_t stage_id)
{
    if (stage_id == 1) return I2_PHYS_ALIGN_FRONT_B_S1_MM;
    if (stage_id >= 2) return I2_PHYS_ALIGN_FRONT_B_S2_MM;
    return I2_PHYS_ALIGN_FRONT_B_S0_MM;
}

static int32_t i2_tof_peak_stage_b_mm(int32_t stage_id)
{
    if (stage_id == 1) return I2_PHYS_ALIGN_PEAK_B_S1_MM;
    if (stage_id >= 2) return I2_PHYS_ALIGN_PEAK_B_S2_MM;
    return I2_PHYS_ALIGN_PEAK_B_S0_MM;
}

static int32_t i2_tof_stage_b_mm(int32_t stage_id)
{
#if I2_PHYS_ALIGN_POINT_MODE == I2_PHYS_ALIGN_POINT_PEAK
    return i2_tof_peak_stage_b_mm(stage_id);
#else
    return i2_tof_front_stage_b_mm(stage_id);
#endif
}

static int32_t i2_tof_physical_align_x10(const i2_tof_algo_out_t *out)
{
    if (out == NULL) return 0;
#if I2_PHYS_ALIGN_POINT_MODE == I2_PHYS_ALIGN_POINT_FRONT
    return out->front_x10;
#elif I2_PHYS_ALIGN_POINT_MODE == I2_PHYS_ALIGN_POINT_PEAK
    return out->peak_x10;
#else
    return out->pickoff_x10;
#endif
}

static int32_t i2_tof_algo_physical_align_with_b_mm(int32_t raw_x10, int32_t b_mm)
{
    int64_t mm;
    if (raw_x10 <= 0) return 0;
    mm = ((int64_t)raw_x10 * I2_PHYS_ALIGN_K_X1000000 + 5000000LL) / 10000000LL;
    mm += b_mm;
    return clamp_i32((int32_t)mm, 0, 2000000);
}

int32_t i2_tof_algo_physical_align_front_mm(int32_t front_x10, int32_t stage_id)
{
    return i2_tof_algo_physical_align_with_b_mm(front_x10, i2_tof_front_stage_b_mm(stage_id));
}

int32_t i2_tof_algo_physical_align_peak_mm(int32_t peak_x10, int32_t stage_id)
{
    return i2_tof_algo_physical_align_with_b_mm(peak_x10, i2_tof_peak_stage_b_mm(stage_id));
}

int32_t i2_tof_algo_physical_align_mm(int32_t raw_x10, int32_t stage_id)
{
    return i2_tof_algo_physical_align_with_b_mm(raw_x10, i2_tof_stage_b_mm(stage_id));
}

int32_t i2_tof_algo_apply_target_compensation_mm(const i2_tof_algo_out_t *out, int32_t base_mm, int32_t freq_raw)
{
#ifdef I2_TARGET_COMP_HAS_RUNTIME
    return clamp_i32(i2_tof_target_comp_runtime_mm(out, base_mm, freq_raw), 0, 2000000);
#else
    (void)out;
    (void)freq_raw;
    return clamp_i32(base_mm, 0, 2000000);
#endif
}

static void i2_tof_algo_refresh_distance(i2_tof_algo_out_t *out)
{
    int32_t phys_x10;
    if (out == NULL) return;
    phys_x10 = i2_tof_physical_align_x10(out);
    out->uncal_dist_mm = i2_tof_algo_physical_align_mm(phys_x10, out->stage_id);
    out->cal_dist_mm = i2_tof_algo_apply_target_compensation_mm(out, out->uncal_dist_mm, g_runtime_freq_raw);
}

#if I2_TOF_ALGO_NO_TRACE_TEXT
#define trace_reset() ((void)0)
#define trace_append(...) ((void)0)
#else
/* 通用小工具: 整数夹紧。用于把质量分等派生量约束在固定范围内。 */
static char g_trace_buf[8192];
static size_t g_trace_len = 0;

static void trace_reset(void)
{
    g_trace_len = 0;
    g_trace_buf[0] = '\0';
}

static void trace_append(const char *fmt, ...)
{
    va_list ap;
    int written;
    size_t remain;

    if (fmt == NULL || g_trace_len >= sizeof(g_trace_buf) - 1) return;
    remain = sizeof(g_trace_buf) - g_trace_len;
    va_start(ap, fmt);
    written = vsnprintf(g_trace_buf + g_trace_len, remain, fmt, ap);
    va_end(ap);
    if (written < 0) return;
    if ((size_t)written >= remain) {
        g_trace_len = sizeof(g_trace_buf) - 1;
        g_trace_buf[g_trace_len] = '\0';
        return;
    }
    g_trace_len += (size_t)written;
}
#endif

#ifndef I2_TOF_ALGO_PROFILE_TIMING
#define I2_TOF_ALGO_PROFILE_TIMING 0
#endif

#if I2_TOF_ALGO_PROFILE_TIMING
#ifndef I2_TOF_ALGO_PROFILE_NOW_MS
#define I2_TOF_ALGO_PROFILE_NOW_MS() 0
#endif

typedef struct {
    int32_t setup_ms;
    int32_t filter_ms;
    int32_t coarse_ms;
    int32_t noise_ms;
    int32_t candidate_ms;
    int32_t refine_ms;
    int32_t distance_ms;
    int32_t gate_ms;
    int32_t total_ms;
} i2_tof_algo_profile_t;

static i2_tof_algo_profile_t g_i2_tof_algo_profile;

static void i2_tof_algo_profile_reset(void)
{
    memset(&g_i2_tof_algo_profile, 0, sizeof(g_i2_tof_algo_profile));
}

static void i2_tof_algo_profile_get(i2_tof_algo_profile_t *out)
{
    if (out != NULL)
    {
        *out = g_i2_tof_algo_profile;
    }
}

#define I2_TOF_ALGO_PROFILE_BEGIN(t0, mark) \
    do { \
        i2_tof_algo_profile_reset(); \
        (t0) = (int32_t)I2_TOF_ALGO_PROFILE_NOW_MS(); \
        (mark) = (t0); \
    } while (0)

#define I2_TOF_ALGO_PROFILE_MARK(field, mark) \
    do { \
        int32_t i2_prof_now = (int32_t)I2_TOF_ALGO_PROFILE_NOW_MS(); \
        g_i2_tof_algo_profile.field = i2_prof_now - (mark); \
        (mark) = i2_prof_now; \
    } while (0)

#define I2_TOF_ALGO_PROFILE_TOTAL(t0) \
    do { \
        g_i2_tof_algo_profile.total_ms = (int32_t)I2_TOF_ALGO_PROFILE_NOW_MS() - (t0); \
    } while (0)
#else
#define I2_TOF_ALGO_PROFILE_BEGIN(t0, mark) ((void)0)
#define I2_TOF_ALGO_PROFILE_MARK(field, mark) ((void)0)
#define I2_TOF_ALGO_PROFILE_TOTAL(t0) ((void)0)
#endif

static int clamp_i32(int v, int lo, int hi)
{
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static int i2_runtime_stage2_mode(void)
{
    return (g_runtime_freq_raw > 0 && g_runtime_stage_id >= 2);
}

static int i2_pk_track_match_bin(void)
{
    return i2_runtime_stage2_mode() ? I2_PK_TRACK_MATCH_BIN_RUNTIME : I2_PK_TRACK_MATCH_BIN_DEFAULT;
}

static int i2_runtime_top4_release_min_seg(void)
{
    if (g_runtime_freq_raw >= 2800 && g_runtime_freq_raw <= 3200) {
        return I2_PK_TOP4_RELEASE_MIN_SEG_3K;
    }
    return I2_PK_TOP4_RELEASE_MIN_SEG_DEFAULT;
}

static int i2_runtime_current_release_min_seg(void)
{
    if (g_runtime_freq_raw >= 2800 && g_runtime_freq_raw <= 3200) {
        return I2_PK_RUNTIME_CURRENT_RELEASE_MIN_SEG_3K;
    }
    return I2_PK_RUNTIME_CURRENT_RELEASE_MIN_SEG;
}

static int i2_runtime_backed_release_min_seg(void)
{
    if (g_runtime_freq_raw >= 2800 && g_runtime_freq_raw <= 3200) {
        return I2_PK_RUNTIME_BACKED_RELEASE_MIN_SEG_3K;
    }
    return I2_PK_RUNTIME_BACKED_RELEASE_MIN_SEG;
}

static int i2_runtime_front_tail_risk(int idx, int margin, int z_x100, int width_x100)
{
    if (!i2_runtime_stage2_mode()) return 0;
    if (idx < I2_TOF_STAGE2_SEARCH_START || idx >= I2_PK_RUNTIME_FRONT_TAIL_END) return 0;
    if (width_x100 <= 0) return 1;
    if (z_x100 < I2_PK_RUNTIME_FRONT_TAIL_Z_X100_MAX
        && margin < I2_PK_RUNTIME_FRONT_TAIL_MARGIN_MAX) return 1;
    return 0;
}

static const char *filter_mode_name(int mode)
{
    switch (mode) {
    case I2_FILTER_FIRMWARE:
        return "firmware";
    case I2_FILTER_FIR3:
        return "fir3";
    case I2_FILTER_MATCHED:
        return "matched";
    case I2_FILTER_NONE:
    default:
        return "none";
    }
}

static int normalize_filter_mode(int mode)
{
    switch (mode) {
    case I2_FILTER_NONE:
    case I2_FILTER_FIRMWARE:
    case I2_FILTER_FIR3:
    case I2_FILTER_MATCHED:
        return mode;
    default:
        return I2_FILTER_NONE;
    }
}

static uint16_t clamp_u16_from_i32(int v)
{
    if (v < 0) return 0;
    if (v > 65535) return 65535;
    return (uint16_t)v;
}

typedef struct {
    int idx;
    int val;
    int prominence;
    int width_x100;
    int score;
    int local_med;
    int local_mad;
    int local_sigma_x100;
    int local_thr;
    int local_z_x100;
    int local_margin;
    int cfar_k_x100;
    int ref_count;
} i2_candidate_t;

enum {
    I2_PICKOFF_FRONT = 1,
    I2_PICKOFF_PEAK = 2,
    I2_PICKOFF_CFD = 3,
    I2_PICKOFF_CENTROID = 4
};

/*
 * 轻量 3 点 FIR 平滑:
 * - 核: [1 2 1] / 4
 * - 目的: 先压掉单点毛刺, 同时尽量少改变脉冲前沿形状
 * - 当前是“滤波层”的第一个落地实现, 便于后续替换成固件口径或匹配滤波
 */
static void apply_fir3_filter(const uint16_t *src, uint16_t *dst, int n)
{
    int i;
    if (src == NULL || dst == NULL || n <= 0) return;
    if (n == 1) {
        dst[0] = src[0];
        return;
    }
    dst[0] = clamp_u16_from_i32(((int)src[0] * 3 + (int)src[1] + 2) / 4);
    for (i = 1; i < n - 1; ++i) {
        int v = (int)src[i - 1] + ((int)src[i] * 2) + (int)src[i + 1];
        dst[i] = clamp_u16_from_i32((v + 2) / 4);
    }
    dst[n - 1] = clamp_u16_from_i32(((int)src[n - 2] + (int)src[n - 1] * 3 + 2) / 4);
}

/*
 * 脉冲模板相关 / matched filter:
 * - 用零均值脉冲模板和输入局部去均值后做相关, 不是普通平滑。
 * - 第一版曾把相关结果直接映射成新波形, 会在边界处制造强响应并破坏前沿几何。
 * - 现在采用“原始波形 + 正相关增强”: 保留原 ADC 形态, 只给像目标脉冲的局部形态加权。
 * - 这样 MCU 端仍是 11 tap 整数卷积, 无浮点, 也便于和 none/fir3 做闭环 A/B。
 */
static uint16_t matched_filter_sample(const uint16_t *src, int n, int i)
{
    static const int kernel[] = {-3, -2, -1, 1, 4, 6, 4, 1, -1, -2, -3};
    static const int radius = 5;
    long long acc = 0;
    int mean = 0;
    int cnt = 0;
    int k;

    if (src == NULL || n <= 0 || i < 0 || i >= n) return 0;

    for (k = -radius; k <= radius; ++k) {
        int j = i + k;
        if (j < 0 || j >= n) continue;
        mean += (int)src[j];
        cnt++;
    }
    if (cnt > 0) mean = mean / cnt;
    for (k = -radius; k <= radius; ++k) {
        int j = i + k;
        int w = kernel[k + radius];
        if (j < 0 || j >= n) continue;
        acc += (long long)((int)src[j] - mean) * (long long)w;
    }
    return clamp_u16_from_i32((int)src[i] + clamp_i32((int)(acc / 24), 0, 4096));
}

static int matched_filter_response_i32(const uint16_t *src, int n, int i)
{
    static const int kernel[] = {-3, -2, -1, 1, 4, 6, 4, 1, -1, -2, -3};
    static const int radius = 5;
    long long acc = 0;
    int mean = 0;
    int cnt = 0;
    int k;

    if (src == NULL || n <= 0 || i < 0 || i >= n) return -2147483647;

    for (k = -radius; k <= radius; ++k) {
        int j = i + k;
        if (j < 0 || j >= n) continue;
        mean += (int)src[j];
        cnt++;
    }
    if (cnt <= 0) return -2147483647;
    mean = mean / cnt;

    for (k = -radius; k <= radius; ++k) {
        int j = i + k;
        int w = kernel[k + radius];
        if (j < 0 || j >= n) continue;
        acc += (long long)((int)src[j] - mean) * (long long)w;
    }
    return (int)(acc / 24);
}

static int post_match_refine_peak_idx(const uint16_t *src, int n, int peak_idx, int *out_delta)
{
    int lo;
    int hi;
    int i;
    int best_idx;
    int best_response;
    int best_val;
    int delta;

    if (out_delta) *out_delta = 0;
    if (src == NULL || n <= 0 || peak_idx < 0 || peak_idx >= n) return peak_idx;

    lo = peak_idx - I2_POST_MATCHED_RADIUS;
    hi = peak_idx + I2_POST_MATCHED_RADIUS;
    if (lo < 0) lo = 0;
    if (hi >= n) hi = n - 1;

    best_idx = peak_idx;
    best_response = matched_filter_response_i32(src, n, peak_idx);
    best_val = (int)src[peak_idx];
    for (i = lo; i <= hi; ++i) {
        int response = matched_filter_response_i32(src, n, i);
        int val = (int)src[i];
        if (response > best_response || (response == best_response && val > best_val)) {
            best_response = response;
            best_val = val;
            best_idx = i;
        }
    }

    delta = best_idx - peak_idx;
    if (delta > I2_POST_MATCHED_MAX_DELTA || delta < -I2_POST_MATCHED_MAX_DELTA) {
        return peak_idx;
    }
    if (out_delta) *out_delta = delta;
    return best_idx;
}

static void apply_matched_filter(const uint16_t *src, uint16_t *dst, int n)
{
    int i;
    if (src == NULL || dst == NULL || n <= 0) return;
    for (i = 0; i < n; ++i) {
        dst[i] = matched_filter_sample(src, n, i);
    }
}

#if I2_TOF_ALGO_NO_TRACE_TEXT
static int apply_matched_filter_inplace(uint16_t *wav, uint16_t *scratch, int scratch_count, int n)
{
    static const int radius = 5;
    static const int delay_count = 6;
    int i;
    int flush_start;

    if (wav == NULL || scratch == NULL || scratch_count < delay_count || n <= 0) return 0;

    for (i = 0; i < n; ++i) {
        scratch[i % delay_count] = matched_filter_sample(wav, n, i);
        if (i >= radius) {
            int out_idx = i - radius;
            wav[out_idx] = scratch[out_idx % delay_count];
        }
    }

    flush_start = n - radius;
    if (flush_start < 0) flush_start = 0;
    for (i = flush_start; i < n; ++i) {
        wav[i] = scratch[i % delay_count];
    }
    return 1;
}
#endif

/*
 * 滤波层总入口:
 * - none:     直通原始波形, 用于保持旧 replay 口径
 * - firmware: 预留给固件同口径滤波, 当前先直通
 * - fir3:     使用 3 点 FIR [1 2 1] / 4
 * - matched:  使用脉冲模板相关, 作为当前默认行业化前处理
 */
static const uint16_t *apply_filter_layer(const uint16_t *wav, uint16_t *scratch, int n, int *out_mode, const char **out_note)
{
    int mode = normalize_filter_mode(g_filter_mode);
    if (out_mode) *out_mode = mode;
    if (out_note) *out_note = "";
    if (wav == NULL || n <= 0) return wav;

    switch (mode) {
    case I2_FILTER_NONE:
#if I2_TOF_ALGO_NO_TRACE_TEXT
        if (out_note) *out_note = "raw";
#else
        if (out_note) *out_note = "直通原始波形";
#endif
        return wav;
    case I2_FILTER_FIRMWARE:
#if I2_TOF_ALGO_NO_TRACE_TEXT
        if (out_note) *out_note = "firmware reserved";
#else
        if (out_note) *out_note = "固件滤波接口已预留，当前先直通";
#endif
        return wav;
    case I2_FILTER_FIR3:
        if (scratch == NULL) {
#if I2_TOF_ALGO_NO_TRACE_TEXT
            if (out_note) *out_note = "fir3 no scratch";
#else
            if (out_note) *out_note = "fir3 无临时缓冲，退回直通";
#endif
            return wav;
        }
        apply_fir3_filter(wav, scratch, n);
#if I2_TOF_ALGO_NO_TRACE_TEXT
        if (out_note) *out_note = "fir3";
#else
        if (out_note) *out_note = "3 点 FIR [1 2 1] / 4";
#endif
        return scratch;
    case I2_FILTER_MATCHED:
        if (scratch == NULL) {
#if I2_TOF_ALGO_NO_TRACE_TEXT
            if (out_note) *out_note = "matched no scratch";
#else
            if (out_note) *out_note = "matched 无临时缓冲，退回直通";
#endif
            return wav;
        }
        if (scratch != NULL) {
#if I2_TOF_ALGO_NO_TRACE_TEXT
            if (n > 0 && scratch < wav + n && scratch + 6 > wav) {
                if (out_note) *out_note = "matched scratch overlap";
                return wav;
            }
            if (apply_matched_filter_inplace((uint16_t *)wav, scratch, 6, n)) {
                if (out_note) *out_note = "matched inplace small scratch";
                return wav;
            }
#endif
        }
        apply_matched_filter(wav, scratch, n);
#if I2_TOF_ALGO_NO_TRACE_TEXT
        if (out_note) *out_note = "matched";
#else
        if (out_note) *out_note = "11 点零均值模板正相关增强 matched filter";
#endif
        return scratch;
    default:
#if I2_TOF_ALGO_NO_TRACE_TEXT
        if (out_note) *out_note = "unknown";
#else
        if (out_note) *out_note = "未知模式，退回直通";
#endif
        return wav;
    }
}

static int mean_u16(const uint16_t *wav, int start, int end)
{
    long long sum = 0;
    int n = 0;
    int i;
    for (i = start; i < end; ++i) {
        sum += wav[i];
        n++;
    }
    return n > 0 ? (int)(sum / n) : 0;
}

/* 基础统计: 求一个窗口里的最小/最大 ADC。 */
static void minmax_u16(const uint16_t *wav, int start, int end, int *out_min, int *out_max)
{
    int mn = 65535;
    int mx = 0;
    int i;
    for (i = start; i < end; ++i) {
        int v = (int)wav[i];
        if (v < mn) mn = v;
        if (v > mx) mx = v;
    }
    if (start >= end) {
        mn = 0;
        mx = 0;
    }
    *out_min = mn;
    *out_max = mx;
}

/*
 * 预处理层辅助:
 * 在整段波形中估计“非目标区域”的 min/max。
 * 这里会跳过主峰附近的 guard 窗口, 尽量避免把目标峰当成背景噪声统计进去。
 */
static void minmax_excluding_peak(const uint16_t *wav, int n, int start_idx, int peak_idx, int guard, int *out_min, int *out_max)
{
    int mn = 65535;
    int mx = 0;
    int count = 0;
    int i;
    int lo = peak_idx - guard;
    int hi = peak_idx + guard;
    int start = start_idx > 0 ? start_idx : (n > 2 ? 2 : 0);
    for (i = start; i < n; ++i) {
        int v;
        if (i >= lo && i <= hi) continue;
        v = (int)wav[i];
        if (v == 0) continue;
        if (v < mn) mn = v;
        if (v > mx) mx = v;
        count++;
    }
    if (count == 0) {
        minmax_u16(wav, start, n, &mn, &mx);
    }
    *out_min = mn;
    *out_max = mx;
}

static int cmp_int(const void *a, const void *b)
{
    int ia = *(const int *)a;
    int ib = *(const int *)b;
    return (ia > ib) - (ia < ib);
}

static void sort_ints(int *values, int n)
{
#if I2_TOF_ALGO_NO_TRACE_TEXT
    int i;
    for (i = 1; i < n; ++i) {
        int v = values[i];
        int j = i - 1;
        while (j >= 0 && values[j] > v) {
            values[j + 1] = values[j];
            j--;
        }
        values[j + 1] = v;
    }
#else
    qsort(values, (size_t)n, sizeof(int), cmp_int);
#endif
}

/* 排序后中位数。当前噪声统计用 median/MAD 而不是简单平均值。 */
static int median_sorted(const int *values, int n)
{
    if (n <= 0) return 0;
    return values[n / 2];
}

/*
 * 预处理层核心之一:
 * 从“排除主峰后的背景区域”估计 noise_med / noise_mad / noise_sigma_x100。
 *
 * 说明:
 * - med: 背景中位数, 用来估计底噪中心。
 * - mad: median absolute deviation, 对尖峰和离群点更稳。
 * - sigma_x100: 用 MAD 近似 sigma, 给后面的 adaptive_thr / z_like 用。
 */
static int noise_stats_excluding_peak(const uint16_t *wav, int n, int start_idx, int peak_idx, int guard,
                                      int *out_med, int *out_mad, int *out_sigma_x100)
{
    int lo = peak_idx - guard;
    int hi = peak_idx + guard;
    int start = start_idx > 0 ? start_idx : (n > 2 ? 2 : 0);
    int i;
    int count;
    int nonzero_count = 0;
    int total_count = 0;
    int include_zero;
    int used;
    int med;
    int mad;
#if I2_TOF_ALGO_NO_TRACE_TEXT
    int tmp[160];
#else
    int *tmp;
    int *dev;
#endif

    for (i = start; i < n; ++i) {
        if (i >= lo && i <= hi) continue;
        total_count++;
        if ((int)wav[i] != 0) nonzero_count++;
    }
    include_zero = nonzero_count < 16;
    count = include_zero ? total_count : nonzero_count;
    if (count <= 0) {
        *out_med = 0;
        *out_mad = 0;
        *out_sigma_x100 = 100;
        return 0;
    }

#if I2_TOF_ALGO_NO_TRACE_TEXT
    if (count > (int)(sizeof(tmp) / sizeof(tmp[0]))) {
        count = (int)(sizeof(tmp) / sizeof(tmp[0]));
    }
#else
    tmp = (int *)malloc((size_t)count * sizeof(int));
    dev = (int *)malloc((size_t)count * sizeof(int));
    if (tmp == NULL || dev == NULL) {
        if (tmp) free(tmp);
        if (dev) free(dev);
        *out_med = mean_u16(wav, start, n);
        *out_mad = 1;
        *out_sigma_x100 = 100;
        return count;
    }
#endif

    used = 0;
    for (i = start; i < n; ++i) {
        int v = (int)wav[i];
        if (i >= lo && i <= hi) continue;
        if (!include_zero && v == 0) continue;
        if (used < count) tmp[used++] = v;
    }
    if (used <= 0) {
#if !I2_TOF_ALGO_NO_TRACE_TEXT
        free(tmp);
        free(dev);
#endif
        *out_med = 0;
        *out_mad = 0;
        *out_sigma_x100 = 100;
        return 0;
    }

    sort_ints(tmp, used);
    med = median_sorted(tmp, used);
#if I2_TOF_ALGO_NO_TRACE_TEXT
    for (i = 0; i < used; ++i) {
        int d = tmp[i] - med;
        tmp[i] = d < 0 ? -d : d;
    }
    sort_ints(tmp, used);
    mad = median_sorted(tmp, used);
#else
    for (i = 0; i < used; ++i) {
        int d = tmp[i] - med;
        dev[i] = d < 0 ? -d : d;
    }
    sort_ints(dev, used);
    mad = median_sorted(dev, used);
#endif

    *out_med = med;
    *out_mad = mad;
    *out_sigma_x100 = mad > 0 ? (mad * 148) : 100;
    if (*out_sigma_x100 < 100) *out_sigma_x100 = 100;
#if !I2_TOF_ALGO_NO_TRACE_TEXT
    free(tmp);
    free(dev);
#endif
    return used;
}

/*
 * 预处理层辅助:
 * 用 provider 风格的尾部低分位估计 baseline。
 * 这里不是严格噪声模型, 而是更接近“上位机/固件调试口径”的基线近似。
 */
static int baseline_like_provider(const uint16_t *wav, int n, int peak_idx)
{
    int tail_start = peak_idx + 30;
    int start = tail_start > 2 ? tail_start : 2;
    int tail_n;
    int low_count;
    int i;
#if I2_TOF_ALGO_NO_TRACE_TEXT
    int tmp[160];
#else
    int *tmp;
#endif
    int baseline;

    if (start >= n) start = (n > 2) ? 2 : 0;
    tail_n = n - start;
    if (tail_n <= 0) return 0;

#if I2_TOF_ALGO_NO_TRACE_TEXT
    if (tail_n > (int)(sizeof(tmp) / sizeof(tmp[0]))) {
        tail_n = (int)(sizeof(tmp) / sizeof(tmp[0]));
    }
#else
    tmp = (int *)malloc((size_t)tail_n * sizeof(int));
    if (tmp == NULL) return mean_u16(wav, start, n);
#endif
    for (i = 0; i < tail_n; ++i) {
        tmp[i] = (int)wav[start + i];
    }
    sort_ints(tmp, tail_n);
    low_count = tail_n / 5;
    if (low_count < 1) low_count = 1;
    baseline = tmp[low_count / 2];
#if !I2_TOF_ALGO_NO_TRACE_TEXT
    free(tmp);
#endif
    return baseline;
}

/*
 * 峰位精修层:
 * 在主峰左侧找半高阈值穿越点, 输出 front_x10。
 * 单位是 0.1 bin, 方便后面距离解算比整数峰位更细。
 */
static int estimate_front_x10(const uint16_t *wav, int n, int peak_idx, int baseline, int peak_val)
{
    int half = baseline + (peak_val - baseline) / 2;
    int i;
    for (i = peak_idx; i > 0; --i) {
        int v0 = (int)wav[i - 1];
        int v1 = (int)wav[i];
        if (v0 <= half && v1 >= half) {
            int den = v1 - v0;
            int frac_x10 = 0;
            if (den > 0) {
                frac_x10 = ((half - v0) * 10) / den;
            }
            return (i - 1) * 10 + frac_x10;
        }
    }
    (void)n;
    return peak_idx * 10;
}

static int estimate_threshold_crossing_x10(const uint16_t *wav, int n, int peak_idx, int baseline, int peak_val, int frac_x100)
{
    int thr = baseline + ((peak_val - baseline) * frac_x100) / 100;
    int i;
    if (frac_x100 <= 0) return peak_idx * 10;
    if (frac_x100 >= 100) return peak_idx * 10;
    for (i = peak_idx; i > 0; --i) {
        int v0 = (int)wav[i - 1];
        int v1 = (int)wav[i];
        if (v0 <= thr && v1 >= thr) {
            int den = v1 - v0;
            int frac = 0;
            if (den > 0) frac = ((thr - v0) * 10) / den;
            return (i - 1) * 10 + frac;
        }
    }
    (void)n;
    return peak_idx * 10;
}

static int estimate_peak_parabolic_x10(const uint16_t *wav, int n, int peak_idx)
{
    int ym;
    int y0;
    int yp;
    int den;
    int offset_x10;
    if (wav == NULL || peak_idx <= 0 || peak_idx >= n - 1) return peak_idx * 10;
    ym = (int)wav[peak_idx - 1];
    y0 = (int)wav[peak_idx];
    yp = (int)wav[peak_idx + 1];
    den = ym - (2 * y0) + yp;
    if (den == 0) return peak_idx * 10;
    offset_x10 = ((ym - yp) * 5) / den;
    offset_x10 = clamp_i32(offset_x10, -5, 5);
    return peak_idx * 10 + offset_x10;
}

static int estimate_centroid_x10(const uint16_t *wav, int n, int peak_idx, int baseline, int peak_val)
{
    int thr = baseline + (peak_val - baseline) / 4;
    int left = peak_idx;
    int right = peak_idx;
    long long weighted = 0;
    long long sum = 0;
    int i;

    while (left > 0 && peak_idx - left < 8 && (int)wav[left - 1] > thr) left--;
    while (right + 1 < n && right - peak_idx < 8 && (int)wav[right + 1] > thr) right++;
    for (i = left; i <= right; ++i) {
        int w = (int)wav[i] - baseline;
        if (w < 0) w = 0;
        weighted += (long long)i * (long long)w;
        sum += w;
    }
    if (sum <= 0) return peak_idx * 10;
    return (int)((weighted * 10 + (sum / 2)) / sum);
}

/*
 * 峰位精修层辅助:
 * 在主峰左右局部窗口内估计更贴近峰底的 pedestal。
 * 目的不是重新做全局 baseline, 而是为了 front/width 计算时减少长尾或台阶的影响。
 */
static int estimate_local_pedestal(const uint16_t *wav, int n, int peak_idx, int baseline, int peak_val)
{
    int left_start = peak_idx - 24;
    int left_end = peak_idx - 4;
    int right_start = peak_idx + 4;
    int right_end = peak_idx + 24;
    int left_min = peak_val;
    int right_min = peak_val;
    int i;
    int pedestal;

    if (left_start < 0) left_start = 0;
    if (left_end < left_start) left_end = left_start;
    if (right_start < 0) right_start = 0;
    if (right_end > n) right_end = n;

    for (i = left_start; i < left_end; ++i) {
        int v = (int)wav[i];
        if (v < left_min) left_min = v;
    }
    for (i = right_start; i < right_end; ++i) {
        int v = (int)wav[i];
        if (v < right_min) right_min = v;
    }
    if (left_min == peak_val && right_min == peak_val) return baseline;
    if (left_min == peak_val) left_min = right_min;
    if (right_min == peak_val) right_min = left_min;

    pedestal = (left_min > right_min) ? left_min : right_min;
    if (pedestal < baseline) pedestal = baseline;
    if (pedestal >= peak_val) pedestal = peak_val - 1;
    if (pedestal < 0) pedestal = 0;
    return pedestal;
}

/*
 * 峰位精修层:
 * 按半高宽估计 pulse_width。
 * 返回值放大 100 倍, 即 1.00 bin => 100, 便于在整数结构体里传递。
 */
static int estimate_width(const uint16_t *wav, int n, int peak_idx, int baseline, int peak_val)
{
    int half = baseline + (peak_val - baseline) / 2;
    int left = peak_idx;
    int right = peak_idx;
    int lx_x100;
    int rx_x100;
    while (left > 0 && (int)wav[left] > half) {
        left--;
    }
    while (right + 1 < n && (int)wav[right] > half) {
        right++;
    }
    if (right <= left) return 0;
    lx_x100 = left * 100;
    if (left + 1 < n && wav[left + 1] != wav[left]) {
        lx_x100 = left * 100 + ((half - (int)wav[left]) * 100) / ((int)wav[left + 1] - (int)wav[left]);
    }
    rx_x100 = right * 100;
    if (right > 0 && wav[right] != wav[right - 1]) {
        rx_x100 = (right - 1) * 100 + ((half - (int)wav[right - 1]) * 100) / ((int)wav[right] - (int)wav[right - 1]);
    }
    if (rx_x100 <= lx_x100) return 0;
    return rx_x100 - lx_x100;
}

/*
 * 候选峰检测层:
 * 当前实现先用“搜索窗口内全局最大值”作为目标峰。
 * 这还是简化版; 设计稿目标是后续演进到 candidate list + select_target_peak。
 */
static int select_peak_idx(const uint16_t *wav, int n, int start)
{
    int i;
    int peak_idx = start;
    int peak_val = -1;
    if (start < 0) start = 0;
    if (start >= n) start = (n > 2 ? 2 : 0);
    peak_idx = start;
    for (i = start; i < n; ++i) {
        int v = (int)wav[i];
        if (v > peak_val) {
            peak_val = v;
            peak_idx = i;
        }
    }
    return peak_idx;
}

static int estimate_candidate_width_x100(const uint16_t *wav, int n, int peak_idx, int floor, int peak_val)
{
    int half = floor + (peak_val - floor) / 2;
    int left = peak_idx;
    int right = peak_idx;
    while (left > 0 && (int)wav[left] > half) left--;
    while (right + 1 < n && (int)wav[right] > half) right++;
    if (right <= left) return 0;
    return (right - left) * 100;
}

/*
 * 局部 CFAR/MAD 噪声估计:
 * - CUT 是当前候选峰;
 * - guard 窗保护目标峰及主瓣, 防止把目标能量算进背景;
 * - ref 窗只取左右邻域背景, median/MAD 抗离群毛刺。
 *
 * MCU 可落地性:
 * - 参考样本数量固定小窗口, 整数排序;
 * - sigma_x100 = 1.48 * MAD * 100, 全程无浮点。
 */
#if I2_TOF_ALGO_NO_TRACE_TEXT
static int estimate_local_cfar_fast(const uint16_t *wav, int n, int start, int peak_idx,
                                    int guard, int ref, int fallback_med,
                                    int *out_med, int *out_mad, int *out_sigma_x100)
{
    int used = 0;
    int sum = 0;
    int avg;
    int mad_sum = 0;
    int mad;
    int i;
    int left0 = peak_idx - guard - ref;
    int left1 = peak_idx - guard - 1;
    int right0 = peak_idx + guard + 1;
    int right1 = peak_idx + guard + ref;

    if (left0 < start) left0 = start;
    if (right1 >= n) right1 = n - 1;

    /* 固件快速路径: 只统计均值和平均绝对差, 避免每个局部峰排序两次. */
    for (i = left0; i <= left1; ++i) {
        int v;
        if (i < start || i < 0 || i >= n) continue;
        v = (int)wav[i];
        if (v == 0) continue;
        sum += v;
        used++;
    }
    for (i = right0; i <= right1; ++i) {
        int v;
        if (i < start || i < 0 || i >= n) continue;
        v = (int)wav[i];
        if (v == 0) continue;
        sum += v;
        used++;
    }

    if (used < 8) {
        *out_med = fallback_med;
        *out_mad = 1;
        *out_sigma_x100 = 148;
        return used;
    }

    avg = (sum + used / 2) / used;

    /* 第二遍只做绝对偏差求和, 比 sort_ints(samples, used) 更适合无 FPU 小 MCU. */
    for (i = left0; i <= left1; ++i) {
        int v;
        int d;
        if (i < start || i < 0 || i >= n) continue;
        v = (int)wav[i];
        if (v == 0) continue;
        d = v - avg;
        mad_sum += (d < 0) ? -d : d;
    }
    for (i = right0; i <= right1; ++i) {
        int v;
        int d;
        if (i < start || i < 0 || i >= n) continue;
        v = (int)wav[i];
        if (v == 0) continue;
        d = v - avg;
        mad_sum += (d < 0) ? -d : d;
    }

    mad = (mad_sum + used / 2) / used;
    if (mad < 1) mad = 1;

    *out_med = avg;
    *out_mad = mad;
    *out_sigma_x100 = mad * 125;
    if (*out_sigma_x100 < 100) *out_sigma_x100 = 100;
    return used;
}
#endif

static int estimate_local_cfar_mad(const uint16_t *wav, int n, int start, int peak_idx,
                                   int guard, int ref, int fallback_med,
                                   int *out_med, int *out_mad, int *out_sigma_x100)
{
    int samples[80];
    int used = 0;
    int med;
    int mad;
    int i;
    int left0 = peak_idx - guard - ref;
    int left1 = peak_idx - guard - 1;
    int right0 = peak_idx + guard + 1;
    int right1 = peak_idx + guard + ref;

    if (left0 < start) left0 = start;
    if (right1 >= n) right1 = n - 1;

    for (i = left0; i <= left1 && used < (int)(sizeof(samples) / sizeof(samples[0])); ++i) {
        int v;
        if (i < start || i < 0 || i >= n) continue;
        v = (int)wav[i];
        if (v == 0) continue;
        samples[used++] = v;
    }
    for (i = right0; i <= right1 && used < (int)(sizeof(samples) / sizeof(samples[0])); ++i) {
        int v;
        if (i < start || i < 0 || i >= n) continue;
        v = (int)wav[i];
        if (v == 0) continue;
        samples[used++] = v;
    }

    if (used < 8) {
        *out_med = fallback_med;
        *out_mad = 1;
        *out_sigma_x100 = 148;
        return used;
    }

    sort_ints(samples, used);
    med = median_sorted(samples, used);
    for (i = 0; i < used; ++i) {
        int d = samples[i] - med;
        samples[i] = d < 0 ? -d : d;
    }
    sort_ints(samples, used);
    mad = median_sorted(samples, used);
    if (mad < 1) mad = 1;

    *out_med = med;
    *out_mad = mad;
    *out_sigma_x100 = mad * 148;
    if (*out_sigma_x100 < 100) *out_sigma_x100 = 100;
    return used;
}

/*
 * 11-tap 零均值脉冲模板 (与 apply_matched_filter 内核同构):
 *   t = {-3,-2,-1, 1, 4, 6, 4, 1,-1,-2,-3}
 *   sum(t)   = 0
 *   sum(t^2) = 98
 * 用作候选峰位的归一化互相关 (NCC) 模板。模板以 int8_t 常量保存,
 * Flash 占用 11 字节, RAM 占用 0。
 */
#if !I2_TOF_ALGO_NO_TRACE_TEXT
static const signed char k_ncc_template[11] = {-3,-2,-1, 1, 4, 6, 4, 1,-1,-2,-3};
#define I2_NCC_TEMPLATE_HALF 5
#define I2_NCC_TEMPLATE_LEN 11
#define I2_NCC_TEMPLATE_SQ_SUM 98

/*
 * 整数平方根 (Newton 位逼近)。
 * MCU Cortex-M3 无硬件 sqrt, 此实现纯 int32, ~30 cycle/调用, 单调可移植。
 */
static int isqrt_u32(unsigned int v)
{
    unsigned int r = 0;
    unsigned int bit = 1U << 30;
    while (bit > v) bit >>= 2;
    while (bit) {
        if (v >= r + bit) {
            v -= r + bit;
            r = (r >> 1) + bit;
        } else {
            r >>= 1;
        }
        bit >>= 2;
    }
    return (int)r;
}

/*
 * 候选峰位的归一化互相关 (NCC) 分值, 单位 1/10000 ( 0..10000 对应 NCC 0..1 )。
 *
 * 设计:
 * - 11 个 sample 取 peak_idx 左右各 5 bin, 与零均值模板 k_ncc_template 比较;
 * - 信号去均值: x = wav[i] - local_mean (窗口内 11 点均值);
 * - 模板已经零均值, 故 NCC = sum(x*t) / sqrt(sum(x^2) * sum(t^2));
 * - 累加波形峰值可达 ~1800 (9 段累加), 直接乘平方会接近 int32 上限,
 *   故 x 先 >>2 缩到 ±450, 平方累加 * 98 ≤ 220M 安全在 int32 内;
 * - 全程整数, 不调用 double/float, MCU 友好;
 * - 仅在被选中候选峰位计算一次, 算力 ~50 cycle, 内存零静态零堆。
 *
 * 资源开销 (MCU GD32F150 估算):
 *   Flash: ~120 B 函数代码 + 11 B 模板 + ~80 B isqrt_u32 = ~210 B
 *   RAM:   栈帧 < 40 B, 零静态零堆
 *   算力:  每候选 ~50 cycle (72 MHz ≈ 0.7 µs), 8 候选 ≈ 5.6 µs
 */
static int compute_local_ncc_x10000(const uint16_t *wav, int n, int peak_idx)
{
    int sum = 0;
    int mean;
    int sum_xt = 0;
    int sum_xx = 0;
    int k;
    unsigned int denom_sq;
    int denom;
    int ncc;

    if (wav == NULL || n <= 0) return 0;
    if (peak_idx < I2_NCC_TEMPLATE_HALF) return 0;
    if (peak_idx + I2_NCC_TEMPLATE_HALF >= n) return 0;

    for (k = -I2_NCC_TEMPLATE_HALF; k <= I2_NCC_TEMPLATE_HALF; ++k) {
        sum += (int)wav[peak_idx + k];
    }
    mean = sum / I2_NCC_TEMPLATE_LEN;

    for (k = -I2_NCC_TEMPLATE_HALF; k <= I2_NCC_TEMPLATE_HALF; ++k) {
        int x = ((int)wav[peak_idx + k] - mean) >> 2;
        int t = (int)k_ncc_template[k + I2_NCC_TEMPLATE_HALF];
        sum_xt += x * t;
        sum_xx += x * x;
    }
    if (sum_xx <= 0) return 0;
    if (sum_xt <= 0) return 0;

    denom_sq = (unsigned int)sum_xx * (unsigned int)I2_NCC_TEMPLATE_SQ_SUM;
    denom = isqrt_u32(denom_sq);
    if (denom <= 0) return 0;
    ncc = (sum_xt * 10000) / denom;
    if (ncc < 0) return 0;
    if (ncc > 10000) ncc = 10000;
    return ncc;
}
#endif

static int candidate_keep_score(int score, int idx);
static int candidate_coarse_keep_score(int score, int idx, int rough_margin);

static int detect_peak_candidates(const uint16_t *wav, int n, int start, int baseline, int global_noise_med,
                                  i2_candidate_t *out, int max_count)
{
    int count = 0;
    int i;
    if (wav == NULL || out == NULL || max_count <= 0 || n <= 2) return 0;
    if (start < 1) start = 1;
#if I2_TOF_ALGO_NO_TRACE_TEXT
    /* 固件快速路径:
     * 第一遍只做局部极大值粗筛, 保留粗分最高的前几个候选峰。
     * 这样局部噪声估计只会对少量候选执行, 不再对整帧所有小峰反复扫描。 */
    for (i = start; i < n - 1; ++i) {
        int v = (int)wav[i];
        int left = (int)wav[i - 1];
        int right = (int)wav[i + 1];
        int lo = i - 8;
        int hi = i + 8;
        int local_min = v;
        int j;
        int prominence;
        int rough_margin;
        int coarse_score;
        int slot = count;

        /* 非局部峰直接跳过, 平台点也跳过, 避免把平坦噪声当候选。 */
        if (v < left || v < right) continue;
        if (v == left && v == right) continue;
        if (lo < start) lo = start;
        if (hi >= n) hi = n - 1;

        /* 只用 17 点小窗口估粗突出度, 成本固定且远低于每峰 CFAR。 */
        for (j = lo; j <= hi; ++j) {
            int sample = (int)wav[j];
            if (sample < local_min) local_min = sample;
        }
        prominence = v - local_min;
        rough_margin = v - global_noise_med;
        if (rough_margin < 0) rough_margin = 0;
        if (prominence < 3 && rough_margin < 3) continue;

        /* 粗分只用于前四个筛选, 精确分仍在第二遍按原公式计算。 */
        coarse_score = prominence * 8 + rough_margin * 3;
        if (i > start + 8 && i < n - 8) coarse_score += 50;

        /* 保留粗分最高的 max_count 个峰。 */
        if (count >= max_count) {
            int worst = 0;
            int k;
            int keep_score = candidate_coarse_keep_score(coarse_score, i, rough_margin);
            for (k = 1; k < max_count; ++k) {
                if (candidate_coarse_keep_score(out[k].score, out[k].idx, out[k].local_margin)
                    < candidate_coarse_keep_score(out[worst].score, out[worst].idx, out[worst].local_margin)) worst = k;
            }
            if (keep_score <= candidate_coarse_keep_score(out[worst].score, out[worst].idx, out[worst].local_margin)) {
                while (i + 1 < n && (int)wav[i + 1] <= v) {
                    i++;
                    v = (int)wav[i];
                }
                continue;
            }
            slot = worst;
        }

        out[slot].idx = i;
        out[slot].val = v;
        out[slot].prominence = prominence;
        out[slot].width_x100 = 0;
        out[slot].score = coarse_score;
        out[slot].local_med = global_noise_med;
        out[slot].local_mad = 1;
        out[slot].local_sigma_x100 = 148;
        out[slot].local_thr = global_noise_med + 6;
        out[slot].local_z_x100 = 0;
        out[slot].local_margin = rough_margin;
        out[slot].cfar_k_x100 = 450;
        out[slot].ref_count = 0;
        if (count < max_count) count++;

        while (i + 1 < n && (int)wav[i + 1] <= v) {
            i++;
            v = (int)wav[i];
        }
    }

    /* 第二遍只对前几个粗候选做局部 CFAR、半高宽和最终评分。 */
    {
        int read_idx;
        int write_count = 0;
        for (read_idx = 0; read_idx < count; ++read_idx) {
            i2_candidate_t cand = out[read_idx];
            int local_med = global_noise_med;
            int local_mad = 1;
            int local_sigma_x100 = 148;
            int cfar_k_x100 = 450;
            int local_thr;
            int local_z_x100;
            int local_margin;
            int width_x100;
            int score;
            int ref_count;
            int idx = cand.idx;
            int v = cand.val;
            int prominence = cand.prominence;

            ref_count = estimate_local_cfar_fast(wav, n, start, idx, 6, 24, global_noise_med,
                                                 &local_med, &local_mad, &local_sigma_x100);
            local_thr = local_med + (local_sigma_x100 * cfar_k_x100 + 5000) / 10000;
            if (local_thr < local_med + 6) local_thr = local_med + 6;
            if (local_thr < baseline + 6) local_thr = baseline + 6;
            local_margin = v - local_med;
            if (local_margin < 0) local_margin = 0;
            local_z_x100 = (local_margin * 10000) / (local_sigma_x100 > 0 ? local_sigma_x100 : 100);
            if (prominence < 3 && local_margin < 3) continue;

            width_x100 = estimate_candidate_width_x100(wav, n, idx, baseline, v);
            score = prominence * 8;
            score += local_margin * 3;
            score += local_z_x100 / 2;
            if (v >= local_thr) score += 500;
            else score -= (local_thr - v) * 6;
            if (prominence >= (local_thr - local_med) / 2) score += 250;
            else score -= ((local_thr - local_med) / 2 - prominence) * 6;
            if (width_x100 >= 150 && width_x100 <= 900) score += 300;
            if (width_x100 > 0 && width_x100 < 120) score -= 250;
            if (width_x100 > 1000) score -= 200;
            if (idx > start + 8 && idx < n - 8) score += 50;

            cand.width_x100 = width_x100;
            cand.score = score;
            cand.local_med = local_med;
            cand.local_mad = local_mad;
            cand.local_sigma_x100 = local_sigma_x100;
            cand.local_thr = local_thr;
            cand.local_z_x100 = local_z_x100;
            cand.local_margin = local_margin;
            cand.cfar_k_x100 = cfar_k_x100;
            cand.ref_count = ref_count;
            out[write_count++] = cand;
        }
        count = write_count;
    }
    return count;
#else
    for (i = start; i < n - 1; ++i) {
        int v = (int)wav[i];
        int left = (int)wav[i - 1];
        int right = (int)wav[i + 1];
        int lo = i - 8;
        int hi = i + 8;
        int local_min = v;
        int j;
        int prominence;
        int width_x100;
        int score;
        int local_med = global_noise_med;
        int local_mad = 1;
        int local_sigma_x100 = 148;
        int local_thr;
        int local_z_x100;
        int local_margin;
        int cfar_k_x100 = 450;
        int ref_count;

        if (v < left || v < right) continue;
        if (v == left && v == right) continue;
        if (lo < start) lo = start;
        if (hi >= n) hi = n - 1;
        for (j = lo; j <= hi; ++j) {
            int sample = (int)wav[j];
            if (sample < local_min) local_min = sample;
        }
        prominence = v - local_min;

#if I2_TOF_ALGO_NO_TRACE_TEXT
        ref_count = estimate_local_cfar_fast(wav, n, start, i, 6, 24, global_noise_med,
                                             &local_med, &local_mad, &local_sigma_x100);
#else
        ref_count = estimate_local_cfar_mad(wav, n, start, i, 6, 24, global_noise_med,
                                            &local_med, &local_mad, &local_sigma_x100);
#endif
        local_thr = local_med + (local_sigma_x100 * cfar_k_x100 + 5000) / 10000;
        if (local_thr < local_med + 6) local_thr = local_med + 6;
        if (local_thr < baseline + 6) local_thr = baseline + 6;
        local_margin = v - local_med;
        if (local_margin < 0) local_margin = 0;
        local_z_x100 = (local_margin * 10000) / (local_sigma_x100 > 0 ? local_sigma_x100 : 100);

        if (prominence < 3 && local_margin < 3) continue;
        width_x100 = estimate_candidate_width_x100(wav, n, i, baseline, v);
        score = prominence * 8;
        score += local_margin * 3;
        score += local_z_x100 / 2;
        if (v >= local_thr) score += 500;
        else score -= (local_thr - v) * 6;
        if (prominence >= (local_thr - local_med) / 2) score += 250;
        else score -= ((local_thr - local_med) / 2 - prominence) * 6;
        if (width_x100 >= 150 && width_x100 <= 900) score += 300;
        if (width_x100 > 0 && width_x100 < 120) score -= 250;
        if (width_x100 > 1000) score -= 200;
        if (i > start + 8 && i < n - 8) score += 50;
        {
            int slot = count;
            if (count >= max_count) {
                int worst = 0;
                int k;
                int keep_score = candidate_keep_score(score, i);
                for (k = 1; k < max_count; ++k) {
                    if (candidate_keep_score(out[k].score, out[k].idx) < candidate_keep_score(out[worst].score, out[worst].idx)) worst = k;
                }
                if (keep_score <= candidate_keep_score(out[worst].score, out[worst].idx)) {
                    while (i + 1 < n && (int)wav[i + 1] <= v) {
                        if ((int)wav[i + 1] > v) break;
                        i++;
                        v = (int)wav[i];
                    }
                    continue;
                }
                slot = worst;
            }
            out[slot].idx = i;
            out[slot].val = v;
            out[slot].prominence = prominence;
            out[slot].width_x100 = width_x100;
            out[slot].score = score;
            out[slot].local_med = local_med;
            out[slot].local_mad = local_mad;
            out[slot].local_sigma_x100 = local_sigma_x100;
            out[slot].local_thr = local_thr;
            out[slot].local_z_x100 = local_z_x100;
            out[slot].local_margin = local_margin;
            out[slot].cfar_k_x100 = cfar_k_x100;
            out[slot].ref_count = ref_count;
            if (count < max_count) count++;
        }
        while (i + 1 < n && (int)wav[i + 1] <= v) {
            if ((int)wav[i + 1] > v) break;
            i++;
            v = (int)wav[i];
        }
    }
    return count;
#endif
}

static int candidate_selection_score(const i2_candidate_t *cand)
{
    int score;
    if (cand == NULL) return -2147483647;
    if (cand->idx <= 2) return -2147483647;
    score = cand->score;
    if (cand->width_x100 < 120 || cand->width_x100 > 1000) score -= 4000;
    if (i2_runtime_front_tail_risk(cand->idx, cand->local_margin, cand->local_z_x100, cand->width_x100)) {
        score -= 5000;
    }
    return score;
}

static int candidate_keep_score(int score, int idx)
{
    if (idx <= 2) return -2147483647;
    (void)idx;
    return score;
}

static int candidate_coarse_keep_score(int score, int idx, int rough_margin)
{
    if (idx <= 2) return -2147483647;
    if (i2_runtime_stage2_mode()) {
        if (rough_margin <= 0) {
            score -= 12000;
        } else {
            score += rough_margin * 6;
        }
        if (idx < I2_PK_RUNTIME_FRONT_TAIL_END && rough_margin < 80) {
            score -= 3000;
        }
    }
    return score;
}

static void fill_candidate_debug_out(i2_tof_algo_out_t *out, const i2_candidate_t *cands, int count)
{
    int i;
    int noise_ref = 0;
    if (out == NULL) return;
    for (i = 0; i < I2_TOF_MAX_CANDIDATES; ++i) {
        out->cand_idx[i] = -1;
        out->cand_val[i] = 0;
        out->cand_margin[i] = 0;
        out->cand_z_x100[i] = 0;
        out->cand_prominence[i] = 0;
        out->cand_width_x100[i] = 0;
        out->cand_score[i] = 0;
        out->cand_margin_ratio_x100[i] = 0;
        out->cand_pk_amp[i] = 0;
    }
    if (cands == NULL || count <= 0) return;
    if (count > I2_TOF_MAX_CANDIDATES) count = I2_TOF_MAX_CANDIDATES;
    noise_ref = cands[0].local_med;
    for (i = 1; i < count; ++i) {
        if (cands[i].local_med < noise_ref) noise_ref = cands[i].local_med;
    }
    for (i = 0; i < count; ++i) {
        out->cand_idx[i] = cands[i].idx;
        out->cand_val[i] = cands[i].val;
        out->cand_margin[i] = cands[i].local_margin;
        out->cand_z_x100[i] = cands[i].local_z_x100;
        out->cand_prominence[i] = cands[i].prominence;
        out->cand_width_x100[i] = cands[i].width_x100;
        out->cand_score[i] = candidate_selection_score(&cands[i]);
        out->cand_margin_ratio_x100[i] = (cands[i].local_thr > cands[i].local_med)
                                       ? (cands[i].local_margin * 100) / (cands[i].local_thr - cands[i].local_med)
                                       : 0;
        out->cand_pk_amp[i] = cands[i].val - noise_ref;
        if (out->cand_pk_amp[i] < 0) out->cand_pk_amp[i] = 0;
    }
}

static int candidate_second_best_score(const i2_candidate_t *cands, int count, int selected)
{
    int best = 0;
    int i;
    if (cands == NULL || count <= 1) return 0;
    for (i = 0; i < count; ++i) {
        int score;
        if (i == selected) continue;
        score = candidate_selection_score(&cands[i]);
        if (score > best) best = score;
    }
    return best;
}

static int pk_track_score(int age, int hits, int tail, int first_margin, int last_margin,
                          int positive_growth, int delta_sum, int delta_diff_sum,
                          int peak_min, int peak_max, int z_x100, int width_x100, int prominence,
                          int quality_sum)
{
    int hit_rate;
    int tail_rate;
    int appear_rate;
    int drift = peak_max - peak_min;
    int pos_rate;
    int growth_rate;
    int uniform_rate;
    int trend_rate;
    int start_rate;
    int pos_stability;
    int z_rate;
    int quality_rate;
    int shape_rate = 0;
    int prom_rate;
    int appear_weight;
    int pos_weight;
    int trend_weight;
    int z_weight;
    int quality_weight;
    int shape_weight;
    int score;

    if (age <= 0 || hits <= 0) return 0;
    (void)age;
    hit_rate = clamp_i32((hits * 100) / I2_PK_MATURITY_ACCUM_TOTAL, 0, 100);
    tail_rate = clamp_i32((tail * 100) / I2_PK_MATURITY_ACCUM_TOTAL, 0, 100);
    appear_rate = (hit_rate * 45 + tail_rate * 55) / 100;
    pos_stability = 100 - clamp_i32(drift * 18, 0, 100);
    pos_rate = hits > 1 ? clamp_i32((positive_growth * 100) / (hits - 1), 0, 100) : 0;
    growth_rate = first_margin > 0 ? clamp_i32(((last_margin - first_margin) * 100) / first_margin, 0, 100) : 0;
    if (delta_sum > 0) {
        uniform_rate = 100 - clamp_i32((delta_diff_sum * 100) / delta_sum, 0, 100);
    } else if (hits <= 2) {
        uniform_rate = 50;
    } else {
        uniform_rate = 0;
    }
    if (first_margin <= 700) {
        start_rate = 100;
    } else if (first_margin >= 2200) {
        start_rate = 0;
    } else {
        start_rate = ((2200 - first_margin) * 100) / 1500;
    }
    trend_rate = (growth_rate * 30 + pos_rate * 25 + uniform_rate * 15 + start_rate * 30) / 100;
    z_rate = clamp_i32(z_x100 / 8, 0, 100);
    quality_rate = hits > 0 ? clamp_i32(quality_sum / hits, 0, 100) : 0;
    prom_rate = clamp_i32(prominence / 10, 0, 100);
    quality_rate = (quality_rate * 55 + prom_rate * 45) / 100;
    if (width_x100 >= 180 && width_x100 <= 800) shape_rate += 60;
    else if (width_x100 >= 120 && width_x100 <= 1000) shape_rate += 35;
    if (prominence > 0) shape_rate += 40;
    if (shape_rate > 100) shape_rate = 100;

    if (hits <= I2_PK_STAGE1_MAX_HITS) {
        appear_weight = I2_PK_W1_APPEAR;
        pos_weight = I2_PK_W1_POS;
        trend_weight = I2_PK_W1_TREND;
        z_weight = I2_PK_W1_Z;
        quality_weight = I2_PK_W1_QUALITY;
        shape_weight = I2_PK_W1_SHAPE;
    } else if (hits <= I2_PK_STAGE2_MAX_HITS) {
        appear_weight = I2_PK_W2_APPEAR;
        pos_weight = I2_PK_W2_POS;
        trend_weight = I2_PK_W2_TREND;
        z_weight = I2_PK_W2_Z;
        quality_weight = I2_PK_W2_QUALITY;
        shape_weight = I2_PK_W2_SHAPE;
    } else if (hits <= I2_PK_STAGE3_MAX_HITS) {
        appear_weight = I2_PK_W3_APPEAR;
        pos_weight = I2_PK_W3_POS;
        trend_weight = I2_PK_W3_TREND;
        z_weight = I2_PK_W3_Z;
        quality_weight = I2_PK_W3_QUALITY;
        shape_weight = I2_PK_W3_SHAPE;
    } else {
        appear_weight = I2_PK_W4_APPEAR;
        pos_weight = I2_PK_W4_POS;
        trend_weight = I2_PK_W4_TREND;
        z_weight = I2_PK_W4_Z;
        quality_weight = I2_PK_W4_QUALITY;
        shape_weight = I2_PK_W4_SHAPE;
    }

    score = appear_rate * appear_weight
          + pos_stability * pos_weight
          + trend_rate * trend_weight
          + z_rate * z_weight
          + quality_rate * quality_weight
          + shape_rate * shape_weight;
    return clamp_i32(score / 100, 0, 100);
}

static int pk_track_trend_rate(int hits, int first_margin, int last_margin,
                               int positive_growth, int delta_sum, int delta_diff_sum)
{
    int growth_rate;
    int pos_rate;
    int uniform_rate;
    if (hits <= 0) return 0;
    pos_rate = hits > 1 ? clamp_i32((positive_growth * 100) / (hits - 1), 0, 100) : 0;
    growth_rate = first_margin > 0 ? clamp_i32(((last_margin - first_margin) * 100) / first_margin, 0, 100) : 0;
    if (delta_sum > 0) {
        uniform_rate = 100 - clamp_i32((delta_diff_sum * 100) / delta_sum, 0, 100);
    } else if (hits <= 2) {
        uniform_rate = 50;
    } else {
        uniform_rate = 0;
    }
    return (growth_rate * 45 + pos_rate * 35 + uniform_rate * 20) / 100;
}

static int pk_track_quality_rate(const i2_tof_accum_monitor_t *mon, int slot)
{
    int hits;
    if (mon == NULL || slot < 0 || slot >= I2_TOF_TRACK_COUNT) return 0;
    hits = mon->pk_hit_count[slot];
    if (hits <= 0) return 0;
    return clamp_i32(mon->pk_quality_sum[slot] / hits, 0, 100);
}

static int adaptive_margin_quality_score(int ratio_x100)
{
    if (ratio_x100 <= 0) return 0;
    if (ratio_x100 < 80) return clamp_i32(ratio_x100 / 8, 0, 10);
    if (ratio_x100 < 100) return 10 + ((ratio_x100 - 80) * 15) / 20;
    if (ratio_x100 < 120) return 25 + ((ratio_x100 - 100) * 25) / 20;
    if (ratio_x100 < 150) return 50 + ((ratio_x100 - 120) * 30) / 30;
    if (ratio_x100 < 180) return 80 + ((ratio_x100 - 150) * 15) / 30;
    if (ratio_x100 < 240) return 95 + ((ratio_x100 - 180) * 5) / 60;
    return 100;
}

static int candidate_frame_pk_score(const i2_tof_algo_out_t *cur, int ci,
                                    int max_amp, int max_z, int max_prom, int max_raw)
{
    int amp;
    int z;
    int prom;
    int raw;
    int score = 0;
    if (cur == NULL || ci < 0 || ci >= I2_TOF_MAX_CANDIDATES) return 0;
    amp = cur->cand_pk_amp[ci] > 0 ? cur->cand_pk_amp[ci] : cur->cand_margin[ci];
    z = cur->cand_z_x100[ci] > 0 ? cur->cand_z_x100[ci] : 0;
    prom = cur->cand_prominence[ci] > 0 ? cur->cand_prominence[ci] : 0;
    raw = cur->cand_score[ci] > 0 ? cur->cand_score[ci] : 0;
    (void)raw;
    (void)max_raw;
    if (max_amp > 0) score += (amp * 45) / max_amp;
    if (max_z > 0) score += (z * 40) / max_z;
    if (max_prom > 0) score += (prom * 15) / max_prom;
    if (i2_runtime_front_tail_risk(cur->cand_idx[ci], amp, z, cur->cand_width_x100[ci])) {
        score = score > 25 ? 25 : score;
    }
    return clamp_i32(score, 0, 100);
}

static int candidate_frame_pk_score_legacy(const i2_tof_algo_out_t *cur, int ci,
                                           int max_amp, int max_z, int max_prom, int max_raw)
{
    int amp;
    int z;
    int prom;
    int raw;
    int score = 0;
    if (cur == NULL || ci < 0 || ci >= I2_TOF_MAX_CANDIDATES) return 0;
    amp = cur->cand_pk_amp[ci] > 0 ? cur->cand_pk_amp[ci] : cur->cand_margin[ci];
    z = cur->cand_z_x100[ci] > 0 ? cur->cand_z_x100[ci] : 0;
    prom = cur->cand_prominence[ci] > 0 ? cur->cand_prominence[ci] : 0;
    raw = cur->cand_score[ci] > 0 ? cur->cand_score[ci] : 0;
    if (max_amp > 0) score += (amp * 10) / max_amp;
    if (max_z > 0) score += (z * 25) / max_z;
    if (max_prom > 0) score += (prom * 30) / max_prom;
    if (max_raw > 0) score += (raw * 35) / max_raw;
    return clamp_i32(score, 0, 100);
}

static int candidate_track_quality_from_top4(int frame_quality, int top4_quality)
{
    if (top4_quality >= 85) {
        return clamp_i32((frame_quality * 35 + top4_quality * 65) / 100, 0, 100);
    }
    return clamp_i32((frame_quality * 45 + top4_quality * 55) / 100, 0, 100);
}

static int candidate_top4_competition_score(const i2_tof_algo_out_t *cur, int ci);

static int pk_top4_horizontal_winner_ok(int margin_ratio_x100, int score_gap)
{
    if (margin_ratio_x100 > 0
        && margin_ratio_x100 < I2_PK_TOP4_AMBIG_MARGIN_RATIO_X100
        && score_gap < I2_PK_TOP4_AMBIG_SCORE_GAP_MIN) {
        return 0;
    }
    return 1;
}

static int pk_runtime_mature_selected_release_ok(const i2_tof_accum_monitor_t *mon,
                                                 const i2_tof_algo_out_t *cur,
                                                 int seg_count)
{
    int s;
    if (mon == NULL || cur == NULL) return 0;
    if (seg_count < i2_runtime_current_release_min_seg()) return 0;
    if (cur->peak_index < I2_PK_RUNTIME_MATURE_RELEASE_REAR_MIN_INDEX) return 0;
    if (cur->signal_margin < I2_PK_RUNTIME_MATURE_RELEASE_MARGIN_MIN) return 0;
    if (cur->z_like_x100 < I2_PK_RUNTIME_MATURE_RELEASE_Z_X100_MIN) return 0;
    for (s = 0; s < I2_TOF_TRACK_COUNT; ++s) {
        int d;
        if (mon->pk_peak_idx[s] < I2_PK_RUNTIME_MATURE_RELEASE_REAR_MIN_INDEX) continue;
        d = cur->peak_index - mon->pk_peak_idx[s];
        if (d < 0) d = -d;
        if (d > i2_pk_track_match_bin()) continue;
        if (mon->pk_last_margin[s] < I2_PK_RUNTIME_MATURE_RELEASE_TRACK_MARGIN_MIN) continue;
        if (mon->pk_tail_count[s] < I2_PK_RUNTIME_MATURE_RELEASE_TAIL_MIN) continue;
        if (mon->pk_valid_tail_count[s] < I2_PK_RUNTIME_MATURE_RELEASE_VALID_TAIL_MIN) continue;
        return 1;
    }
    return 0;
}

static int pk_runtime_backed_selected_release_ok(const i2_tof_accum_monitor_t *mon,
                                                 const i2_tof_algo_out_t *cur,
                                                 int seg_count)
{
    int s;
    int ci;
    int best_other_score = 0;
    int selected_score = 0;
    int selected_margin = 0;
    int selected_hit = 0;
    int selected_tail = 0;
    int selected_horizontal = 0;
    int clear_current;
    if (mon == NULL || cur == NULL) return 0;
    if (seg_count < i2_runtime_backed_release_min_seg()) return 0;
    if (cur->peak_index < I2_PK_RUNTIME_BACKED_RELEASE_REAR_MIN_INDEX) return 0;
    if (cur->signal_margin < I2_PK_RUNTIME_BACKED_RELEASE_MARGIN_MIN) return 0;
    if (cur->z_like_x100 < I2_PK_RUNTIME_BACKED_RELEASE_Z_X100_MIN) return 0;

    for (ci = 0; ci < cur->candidate_count && ci < I2_TOF_MAX_CANDIDATES; ++ci) {
        int d;
        if (cur->cand_idx[ci] < I2_TOF_TARGET_MIN_INDEX) continue;
        d = cur->peak_index - cur->cand_idx[ci];
        if (d < 0) d = -d;
        if (d <= i2_pk_track_match_bin()) {
            int horizontal = candidate_top4_competition_score(cur, ci);
            if (horizontal > selected_horizontal) selected_horizontal = horizontal;
        }
    }

    for (s = 0; s < I2_TOF_TRACK_COUNT; ++s) {
        int d;
        if (mon->pk_peak_idx[s] < I2_PK_RUNTIME_BACKED_RELEASE_REAR_MIN_INDEX) continue;
        d = cur->peak_index - mon->pk_peak_idx[s];
        if (d < 0) d = -d;
        if (d <= i2_pk_track_match_bin()) {
            if (mon->pk_score[s] > selected_score) {
                selected_score = mon->pk_score[s];
                selected_margin = mon->pk_last_margin[s];
                selected_hit = mon->pk_hit_count[s];
                selected_tail = mon->pk_tail_count[s];
            }
        } else if (mon->pk_score[s] > best_other_score) {
            best_other_score = mon->pk_score[s];
        }
    }

    clear_current = cur->signal_margin >= I2_PK_RUNTIME_BACKED_RELEASE_CLEAR_MARGIN_MIN
                 && cur->z_like_x100 >= I2_PK_RUNTIME_BACKED_RELEASE_CLEAR_Z_X100_MIN
                 && selected_horizontal >= I2_PK_RUNTIME_BACKED_RELEASE_CLEAR_HORIZONTAL_MIN;
    if (selected_margin < cur->signal_margin) selected_margin = cur->signal_margin;
    if (selected_margin < I2_PK_RUNTIME_BACKED_RELEASE_TRACK_MARGIN_MIN) return 0;
    if (!clear_current) {
        if (selected_score < I2_PK_RUNTIME_BACKED_RELEASE_TRACK_SCORE_MIN) return 0;
        if (selected_hit < I2_PK_RUNTIME_BACKED_RELEASE_HIT_MIN) return 0;
        if (selected_tail < I2_PK_RUNTIME_BACKED_RELEASE_TAIL_MIN) return 0;
    }
    if (selected_horizontal < I2_PK_RUNTIME_BACKED_RELEASE_HORIZONTAL_MIN && !clear_current) {
        return 0;
    }
    if (selected_score + I2_PK_RUNTIME_BACKED_RELEASE_GAP_ALLOW_NEG < best_other_score) return 0;
    return 1;
}

static int candidate_top4_competition_score(const i2_tof_algo_out_t *cur, int ci)
{
    int idx;
    int sel_raw;
    int sel_amp;
    int sel_z;
    int sel_prom;
    int rival_raw = 0;
    int rival_amp = 0;
    int rival_z = 0;
    int rival_prom = 0;
    int cj;
    int raw_score = 0;
    int amp_score;
    int z_score;
    int prom_score;
    if (cur == NULL || ci < 0 || ci >= I2_TOF_MAX_CANDIDATES) return 0;
    idx = cur->cand_idx[ci];
    if (idx < I2_TOF_TARGET_MIN_INDEX) return 0;
    sel_raw = cur->cand_score[ci] > 0 ? cur->cand_score[ci] : 0;
    sel_amp = cur->cand_pk_amp[ci] > 0 ? cur->cand_pk_amp[ci] : cur->cand_margin[ci];
    sel_z = cur->cand_z_x100[ci] > 0 ? cur->cand_z_x100[ci] : 0;
    sel_prom = cur->cand_prominence[ci] > 0 ? cur->cand_prominence[ci] : 0;
    if (sel_amp < 0) sel_amp = 0;

    for (cj = 0; cj < cur->candidate_count && cj < I2_TOF_MAX_CANDIDATES; ++cj) {
        int d;
        int amp;
        int raw;
        if (cj == ci) continue;
        if (cur->cand_idx[cj] < I2_TOF_TARGET_MIN_INDEX) continue;
        d = cur->cand_idx[cj] - idx;
        if (d < 0) d = -d;
        if (d <= i2_pk_track_match_bin()) continue;
        amp = cur->cand_pk_amp[cj] > 0 ? cur->cand_pk_amp[cj] : cur->cand_margin[cj];
        raw = cur->cand_score[cj] > 0 ? cur->cand_score[cj] : 0;
        if (amp < 0) amp = 0;
        if (raw > rival_raw) rival_raw = raw;
        if (amp > rival_amp) rival_amp = amp;
        if (cur->cand_z_x100[cj] > rival_z) rival_z = cur->cand_z_x100[cj];
        if (cur->cand_prominence[cj] > rival_prom) rival_prom = cur->cand_prominence[cj];
    }

    if (rival_raw <= 0 && rival_amp <= 0 && rival_z <= 0 && rival_prom <= 0) return 100;
    if (i2_runtime_front_tail_risk(idx, sel_amp, sel_z, cur->cand_width_x100[ci])) return 0;
    (void)sel_raw;
    (void)raw_score;
    (void)rival_raw;
    amp_score = adaptive_margin_quality_score(rival_amp > 0 ? (sel_amp * 100) / rival_amp : (sel_amp > 0 ? 240 : 0));
    z_score = adaptive_margin_quality_score(rival_z > 0 ? (sel_z * 100) / rival_z : (sel_z > 0 ? 240 : 0));
    prom_score = adaptive_margin_quality_score(rival_prom > 0 ? (sel_prom * 100) / rival_prom : (sel_prom > 0 ? 240 : 0));
    return clamp_i32((amp_score * 50 + z_score * 35 + prom_score * 15) / 100, 0, 100);
}

static void pk_track_clear(i2_tof_accum_monitor_t *mon, int slot)
{
    if (mon == NULL || slot < 0 || slot >= I2_TOF_TRACK_COUNT) return;
    mon->pk_peak_idx[slot] = -1;
    mon->pk_peak_min[slot] = 0;
    mon->pk_peak_max[slot] = 0;
    mon->pk_age[slot] = 0;
    mon->pk_hit_count[slot] = 0;
    mon->pk_tail_count[slot] = 0;
    mon->pk_first_margin[slot] = 0;
    mon->pk_last_margin[slot] = 0;
    mon->pk_first_peak_val[slot] = 0;
    mon->pk_last_peak_val[slot] = 0;
    mon->pk_positive_growth[slot] = 0;
    mon->pk_valid_hit_count[slot] = 0;
    mon->pk_valid_tail_count[slot] = 0;
    mon->pk_last_delta[slot] = 0;
    mon->pk_delta_sum[slot] = 0;
    mon->pk_delta_diff_sum[slot] = 0;
    mon->pk_last_z_x100[slot] = 0;
    mon->pk_last_width_x100[slot] = 0;
    mon->pk_last_prominence[slot] = 0;
    mon->pk_quality_sum[slot] = 0;
    mon->pk_last_quality[slot] = 0;
    mon->pk_last_horizontal_gap[slot] = 0;
    mon->pk_score[slot] = 0;
}

static void pk_track_start(i2_tof_accum_monitor_t *mon, int slot, int idx, int val, int margin,
                           int z_x100, int width_x100, int prominence, int quality,
                           int valid_hit, int horizontal_gap)
{
    if (mon == NULL || slot < 0 || slot >= I2_TOF_TRACK_COUNT) return;
    mon->pk_peak_idx[slot] = idx;
    mon->pk_peak_min[slot] = idx;
    mon->pk_peak_max[slot] = idx;
    mon->pk_age[slot] = 1;
    mon->pk_hit_count[slot] = 1;
    mon->pk_tail_count[slot] = 1;
    mon->pk_first_margin[slot] = margin;
    mon->pk_last_margin[slot] = margin;
    mon->pk_first_peak_val[slot] = val;
    mon->pk_last_peak_val[slot] = val;
    mon->pk_positive_growth[slot] = 0;
    mon->pk_valid_hit_count[slot] = valid_hit ? 1 : 0;
    mon->pk_valid_tail_count[slot] = valid_hit ? 1 : 0;
    mon->pk_last_delta[slot] = 0;
    mon->pk_delta_sum[slot] = 0;
    mon->pk_delta_diff_sum[slot] = 0;
    mon->pk_last_z_x100[slot] = z_x100;
    mon->pk_last_width_x100[slot] = width_x100;
    mon->pk_last_prominence[slot] = prominence;
    mon->pk_last_quality[slot] = clamp_i32(quality, 0, 100);
    mon->pk_quality_sum[slot] = mon->pk_last_quality[slot];
    mon->pk_last_horizontal_gap[slot] = horizontal_gap;
    mon->pk_score[slot] = pk_track_score(mon->pk_age[slot], mon->pk_hit_count[slot],
                                         mon->pk_tail_count[slot], mon->pk_first_margin[slot],
                                         mon->pk_last_margin[slot], mon->pk_positive_growth[slot],
                                         mon->pk_delta_sum[slot], mon->pk_delta_diff_sum[slot],
                                         mon->pk_peak_min[slot], mon->pk_peak_max[slot],
                                         mon->pk_last_z_x100[slot], mon->pk_last_width_x100[slot],
                                         mon->pk_last_prominence[slot], mon->pk_quality_sum[slot]);
}

static void pk_track_hit(i2_tof_accum_monitor_t *mon, int slot, int idx, int val, int margin,
                         int z_x100, int width_x100, int prominence, int quality,
                         int valid_hit, int horizontal_gap)
{
    int delta;
    int delta_diff;
    if (mon == NULL || slot < 0 || slot >= I2_TOF_TRACK_COUNT) return;
    delta = margin - mon->pk_last_margin[slot];
    delta_diff = delta - mon->pk_last_delta[slot];
    if (delta_diff < 0) delta_diff = -delta_diff;
    if (mon->pk_age[slot] < 1000) mon->pk_age[slot] += 1;
    if (mon->pk_hit_count[slot] < 1000) mon->pk_hit_count[slot] += 1;
    if (mon->pk_tail_count[slot] < 1000) mon->pk_tail_count[slot] += 1;
    if (idx < mon->pk_peak_min[slot]) mon->pk_peak_min[slot] = idx;
    if (idx > mon->pk_peak_max[slot]) mon->pk_peak_max[slot] = idx;
    if (delta > 0) {
        mon->pk_positive_growth[slot] += 1;
        mon->pk_delta_sum[slot] += delta;
    }
    if (valid_hit) {
        mon->pk_valid_hit_count[slot] += 1;
        mon->pk_valid_tail_count[slot] += 1;
    } else {
        mon->pk_valid_tail_count[slot] = 0;
    }
    if (mon->pk_hit_count[slot] > 2) mon->pk_delta_diff_sum[slot] += delta_diff;
    mon->pk_last_delta[slot] = delta;
    mon->pk_last_margin[slot] = margin;
    mon->pk_last_peak_val[slot] = val;
    mon->pk_peak_idx[slot] = idx;
    mon->pk_last_z_x100[slot] = z_x100;
    mon->pk_last_width_x100[slot] = width_x100;
    mon->pk_last_prominence[slot] = prominence;
    mon->pk_last_quality[slot] = clamp_i32(quality, 0, 100);
    mon->pk_quality_sum[slot] += mon->pk_last_quality[slot];
    mon->pk_last_horizontal_gap[slot] = horizontal_gap;
    mon->pk_score[slot] = pk_track_score(mon->pk_age[slot], mon->pk_hit_count[slot],
                                         mon->pk_tail_count[slot], mon->pk_first_margin[slot],
                                         mon->pk_last_margin[slot], mon->pk_positive_growth[slot],
                                         mon->pk_delta_sum[slot], mon->pk_delta_diff_sum[slot],
                                         mon->pk_peak_min[slot], mon->pk_peak_max[slot],
                                         mon->pk_last_z_x100[slot], mon->pk_last_width_x100[slot],
                                         mon->pk_last_prominence[slot], mon->pk_quality_sum[slot]);
}

static int pk_replace_cost(const i2_tof_accum_monitor_t *mon, int slot)
{
    int cost;
    if (mon == NULL || slot < 0 || slot >= I2_TOF_TRACK_COUNT) return 2147483647;
    if (mon->pk_peak_idx[slot] < 0) return -100000;
    cost = mon->pk_score[slot] * 3
         + mon->pk_hit_count[slot] * 8
         + mon->pk_tail_count[slot] * 12
         + mon->pk_age[slot] * 2;
    return cost;
}

static void pk_tracks_update(i2_tof_accum_monitor_t *mon, const i2_tof_algo_out_t *cur)
{
    int hit[I2_TOF_TRACK_COUNT];
    int ci;
    int s;
    int best = -1;
    int second = -1;
    int max_amp = 0;
    int max_z = 0;
    int max_prom = 0;
    int max_raw = 0;
    int selected_valid_idx = -1;
    int top4_runtime_mode;

    if (mon == NULL || cur == NULL) return;
    top4_runtime_mode = (g_runtime_freq_raw > 0 && cur->stage_id >= 2);
    for (s = 0; s < I2_TOF_TRACK_COUNT; ++s) hit[s] = 0;
    if (cur->peak_index >= I2_TOF_TARGET_MIN_INDEX
        && (cur->final_gate
            || (top4_runtime_mode
                && cur->peak_index >= I2_PK_TOP4_RELEASE_REAR_MIN_INDEX
                && cur->z_like_x100 >= I2_PK_TOP4_RELEASE_Z_X100_MIN
                && cur->candidate_prominence >= 120
                && cur->signal_margin >= 100))) {
        selected_valid_idx = cur->peak_index;
    }
    for (ci = 0; ci < cur->candidate_count && ci < I2_TOF_MAX_CANDIDATES; ++ci) {
        int idx = cur->cand_idx[ci];
        int raw = cur->cand_score[ci];
        int amp = cur->cand_pk_amp[ci] > 0 ? cur->cand_pk_amp[ci] : cur->cand_margin[ci];
        int z = cur->cand_z_x100[ci];
        int prom = cur->cand_prominence[ci];
        if (idx < I2_TOF_TARGET_MIN_INDEX || amp <= 0) continue;
        if (!top4_runtime_mode && raw <= 0) continue;
        if (amp > max_amp) max_amp = amp;
        if (z > max_z) max_z = z;
        if (prom > max_prom) max_prom = prom;
        if (raw > max_raw) max_raw = raw;
    }
    for (ci = 0; ci < cur->candidate_count && ci < I2_TOF_MAX_CANDIDATES; ++ci) {
        int idx = cur->cand_idx[ci];
        int margin = cur->cand_pk_amp[ci] > 0 ? cur->cand_pk_amp[ci] : cur->cand_margin[ci];
        int val = cur->cand_val[ci];
        int z = cur->cand_z_x100[ci];
        int width = cur->cand_width_x100[ci];
        int prom = cur->cand_prominence[ci];
        int frame_quality = top4_runtime_mode
                          ? candidate_frame_pk_score(cur, ci, max_amp, max_z, max_prom, max_raw)
                          : candidate_frame_pk_score_legacy(cur, ci, max_amp, max_z, max_prom, max_raw);
        int quality;
        int valid_hit = 0;
        int horizontal_gap = 0;
        int slot = -1;
        int empty = -1;
        int worst = 0;
        int worst_cost = 2147483647;
        int d_best = 999999;
        if (idx < I2_TOF_TARGET_MIN_INDEX || margin <= 0) continue;
        if (!top4_runtime_mode && cur->cand_score[ci] <= 0) continue;
        if (selected_valid_idx >= 0) {
            int d_valid = idx - selected_valid_idx;
            if (d_valid < 0) d_valid = -d_valid;
            valid_hit = d_valid <= i2_pk_track_match_bin();
        }
        if (top4_runtime_mode) {
            horizontal_gap = candidate_top4_competition_score(cur, ci);
            quality = candidate_track_quality_from_top4(frame_quality, horizontal_gap);
        } else {
            int second_quality = 0;
            int cj;
            quality = frame_quality;
            for (cj = 0; cj < cur->candidate_count && cj < I2_TOF_MAX_CANDIDATES; ++cj) {
                int d_c;
                int q2;
                if (cj == ci) continue;
                if (cur->cand_idx[cj] <= 24 || cur->cand_score[cj] <= 0) continue;
                d_c = cur->cand_idx[cj] - idx;
                if (d_c < 0) d_c = -d_c;
                if (d_c <= i2_pk_track_match_bin()) continue;
                q2 = candidate_frame_pk_score_legacy(cur, cj, max_amp, max_z, max_prom, max_raw);
                if (q2 > second_quality) second_quality = q2;
            }
            horizontal_gap = quality - second_quality;
        }
        for (s = 0; s < I2_TOF_TRACK_COUNT; ++s) {
            int d;
            int cost;
            if (mon->pk_peak_idx[s] < 0) {
                if (empty < 0) empty = s;
                continue;
            }
            d = idx - mon->pk_peak_idx[s];
            if (d < 0) d = -d;
            if (d <= i2_pk_track_match_bin() && d < d_best) {
                d_best = d;
                slot = s;
            }
            cost = pk_replace_cost(mon, s);
            if (cost < worst_cost) {
                worst_cost = cost;
                worst = s;
            }
        }
        if (slot >= 0) {
            pk_track_hit(mon, slot, idx, val, margin, z, width, prom, quality, valid_hit, horizontal_gap);
            hit[slot] = 1;
        } else {
            slot = empty >= 0 ? empty : worst;
            pk_track_start(mon, slot, idx, val, margin, z, width, prom, quality, valid_hit, horizontal_gap);
            hit[slot] = 1;
        }
    }
    for (s = 0; s < I2_TOF_TRACK_COUNT; ++s) {
        if (mon->pk_peak_idx[s] >= 0 && !hit[s]) {
            if (mon->pk_age[s] < 1000) mon->pk_age[s] += 1;
            mon->pk_tail_count[s] = 0;
            mon->pk_valid_tail_count[s] = 0;
            mon->pk_score[s] = pk_track_score(mon->pk_age[s], mon->pk_hit_count[s],
                                              mon->pk_tail_count[s], mon->pk_first_margin[s],
                                              mon->pk_last_margin[s], mon->pk_positive_growth[s],
                                              mon->pk_delta_sum[s], mon->pk_delta_diff_sum[s],
                                              mon->pk_peak_min[s], mon->pk_peak_max[s],
                                              mon->pk_last_z_x100[s], mon->pk_last_width_x100[s],
                                              mon->pk_last_prominence[s], mon->pk_quality_sum[s]);
        }
    }
    for (s = 0; s < I2_TOF_TRACK_COUNT; ++s) {
        if (mon->pk_peak_idx[s] < 0) continue;
        if (mon->pk_hit_count[s] < I2_PK_RELEASE_HIT_MIN && mon->pk_tail_count[s] == 0) continue;
        if (best < 0 || mon->pk_score[s] > mon->pk_score[best]) {
            second = best;
            best = s;
        } else if (second < 0 || mon->pk_score[s] > mon->pk_score[second]) {
            second = s;
        }
    }
    mon->pk_best_slot = best;
    mon->pk_second_slot = second;
    mon->pk_best_score = best >= 0 ? mon->pk_score[best] : 0;
    mon->pk_second_score = second >= 0 ? mon->pk_score[second] : 0;
    mon->pk_score_gap = mon->pk_best_score - mon->pk_second_score;
    if (mon->pk_score_gap < 0) mon->pk_score_gap = 0;
    mon->pk_score_ratio_x100 = mon->pk_second_score > 0
                             ? (mon->pk_best_score * 100) / mon->pk_second_score
                             : (mon->pk_best_score > 0 ? 999 : 0);
}

static int candidate_second_best_margin_ratio_x100(const i2_candidate_t *cands, int count, int selected,
                                                   int min_bin_gap, int virtual_margin,
                                                   int *out_second_idx,
                                                   int *out_second_margin, int *out_second_z_x100,
                                                   int *out_second_prominence)
{
    int i;
    int best_margin = 0;
    int best_idx = -1;
    int selected_margin;
    int selected_idx;
    int noise_ref;
    if (out_second_idx) *out_second_idx = -1;
    if (out_second_margin) *out_second_margin = 0;
    if (out_second_z_x100) *out_second_z_x100 = 0;
    if (out_second_prominence) *out_second_prominence = 0;
    if (cands == NULL || selected < 0 || selected >= count) return 100;
    noise_ref = cands[0].local_med;
    for (i = 1; i < count; ++i) {
        if (cands[i].local_med < noise_ref) noise_ref = cands[i].local_med;
    }
    selected_margin = cands[selected].val - noise_ref;
    if (selected_margin < 0) selected_margin = 0;
    selected_idx = cands[selected].idx;
    if (selected_margin <= 0) return 200;
    for (i = 0; i < count; ++i) {
        int d;
        int pk_margin;
        if (i == selected) continue;
        d = cands[i].idx - selected_idx;
        if (d < 0) d = -d;
        if (d <= min_bin_gap) continue;
        pk_margin = cands[i].val - noise_ref;
        if (pk_margin < 0) pk_margin = 0;
        if (pk_margin > best_margin) {
            best_margin = pk_margin;
            best_idx = i;
        } else if (pk_margin == best_margin && best_idx >= 0
                   && cands[i].local_z_x100 > cands[best_idx].local_z_x100) {
            best_idx = i;
        }
    }
    if (best_idx < 0) {
        best_margin = virtual_margin > 0 ? virtual_margin : 1;
        if (out_second_idx) *out_second_idx = -2;
        if (out_second_margin) *out_second_margin = best_margin;
        if (out_second_z_x100) *out_second_z_x100 = 0;
        if (out_second_prominence) *out_second_prominence = 0;
        return (best_margin * 100) / selected_margin;
    }
    if (virtual_margin > best_margin) {
        best_margin = virtual_margin;
        if (out_second_idx) *out_second_idx = -2;
        if (out_second_margin) *out_second_margin = best_margin;
        if (out_second_z_x100) *out_second_z_x100 = 0;
        if (out_second_prominence) *out_second_prominence = 0;
        return (best_margin * 100) / selected_margin;
    }
    if (out_second_idx) *out_second_idx = cands[best_idx].idx;
    if (out_second_margin) *out_second_margin = best_margin;
    if (out_second_z_x100) *out_second_z_x100 = cands[best_idx].local_z_x100;
    if (out_second_prominence) *out_second_prominence = cands[best_idx].prominence;
    return (best_margin * 100) / selected_margin;
}

static int candidate_runtime_selection_score(const i2_candidate_t *cand, int common_noise)
{
    int common_margin;
    int score;
    if (cand == NULL) return -2147483647;
    if (cand->idx < I2_TOF_TARGET_MIN_INDEX) return -2147483647;
    common_margin = cand->val - common_noise;
    if (common_margin < 0) common_margin = 0;
    score = common_margin * 32
          + cand->prominence * 2
          + cand->local_z_x100 / 8;
    if (cand->local_margin <= 0) score -= 2000;
    if (i2_runtime_front_tail_risk(cand->idx, common_margin, cand->local_z_x100, cand->width_x100)) {
        score -= 5000;
    }
    return score;
}

static int select_target_candidate(const i2_candidate_t *cands, int count)
{
    int best_idx = -1;
    int best_score = -2147483647;
    int runtime_mode = i2_runtime_stage2_mode();
    int common_noise = 0;
    int i;
    if (cands == NULL || count <= 0) return -1;
    if (runtime_mode) {
        common_noise = cands[0].local_med;
        for (i = 1; i < count; ++i) {
            if (cands[i].local_med < common_noise) common_noise = cands[i].local_med;
        }
    }
    for (i = 0; i < count; ++i) {
        int score = runtime_mode
                  ? candidate_runtime_selection_score(&cands[i], common_noise)
                  : candidate_selection_score(&cands[i]);
        if (cands[i].idx < I2_TOF_TARGET_MIN_INDEX) continue;
        if (score > best_score) {
            best_score = score;
            best_idx = i;
        } else if (score == best_score && best_idx >= 0 && cands[i].val > cands[best_idx].val) {
            best_idx = i;
        }
    }
    return best_idx;
}

/*
 * 单入口 replay 核心。
 *
 * 输入:
 * - wav/n_bins: 一枪真实波形
 * - out: 输出结构, 同时承载结果字段和调试字段
 *
 * 当前执行顺序:
 * 1) 帧输入层: 基本合法性检查
 * 2) 滤波层: 原始波形 -> work_wav
 * 3) 搜索窗口准备层: 按阶段固定忽略头部点
 * 4) 粗峰与预处理层: coarse peak -> baseline / noise_med / adaptive_thr
 * 5) 候选峰检测层: local peaks -> target peak
 * 6) 峰位精修层: front_x10 / pulse_width
 * 7) 距离解算层: front_x10 -> uncal_dist_mm / cal_dist_mm
 * 8) 评分判决层: adaptive_thr / z_like / score / gate
 * 9) 状态决策层: reject_reason / reject_code / final_gate
 */
void i2_tof_algo_run_with_scratch(const uint16_t *wav,
                                  uint16_t n_bins,
                                  uint16_t *scratch_u16,
                                  uint16_t scratch_u16_count,
                                  i2_tof_algo_out_t *out)
{
    int n = (int)n_bins;
    int search_start;
    int stat_start;
    int filter_mode;
    int coarse_peak_idx = 0;
    int coarse_peak_val = 0;
    int peak_idx = 0;
    int peak_val = 0;
    int baseline;
    int noise_min;
    int noise_max;
    int amplitude;
    int signal;
    int score;
    int noise_med;
    int noise_mad;
    int noise_sigma_x100;
    int signal_margin;
    int adaptive_thr;
    int z_like_x100;
    int signal_gate;
    int shape_gate;
    int competition_gate;
    int range_gate;
    int near_field_risk;
    int near_xtalk_risk;
    int stage2_front_block_risk;
    int near_field_z_gate;
    int near_field_gate;
    int normal_range_gate;
    int final_gate;
    int reject_reason;
    int saturation;
    int shape_baseline;
    int runtime_stage_id;
    int candidate_thr;
    int candidate_count;
    int selected_candidate;
    int selected_score = 0;
    int selected_prominence = 0;
    int selected_width_x100 = 0;
    int second_candidate_score = 0;
    int selected_local_med = 0;
    int selected_local_mad = 0;
    int selected_local_sigma_x100 = 100;
    int selected_local_thr = 0;
    int selected_local_z_x100 = 0;
    int selected_local_margin = 0;
    int selected_ref_count = 0;
    int selected_cfar_k_x100 = 0;
    int multi_peak_ratio_x100 = 0;
    int second_candidate_idx = -1;
    int second_candidate_margin = 0;
    int second_candidate_z_x100 = 0;
    int second_candidate_prominence = 0;
    int peak_x10 = 0;
    int cfd_x10 = 0;
    int centroid_x10 = 0;
    int pickoff_x10 = 0;
    int pickoff_method = I2_PICKOFF_FRONT;
    int confidence_x100 = 0;
    const char *filter_note;
    const uint16_t *work_wav = wav;
    uint16_t *filter_scratch = scratch_u16;
    i2_candidate_t candidates[I2_TOF_MAX_CANDIDATES];
#if I2_TOF_ALGO_PROFILE_TIMING
    int32_t profile_t0 = 0;
    int32_t profile_mark = 0;
#endif

    I2_TOF_ALGO_PROFILE_BEGIN(profile_t0, profile_mark);
    trace_reset();
    trace_append("[C CORE] i2_tof_algo_run 开始\n");
    trace_append("输入: n_bins=%d\n", n);

    if (out == NULL) return;
    memset(out, 0, sizeof(*out));
    out->reject_code = 90;

    if (wav == NULL || n <= 0) {
        trace_append("中止: wav为空或n<=0\n");
        return;
    }
    if (n > I2_TOF_ALGO_MAX_BINS) n = I2_TOF_ALGO_MAX_BINS;
    if (filter_scratch != NULL) {
#if I2_TOF_ALGO_NO_TRACE_TEXT
        if (normalize_filter_mode(g_filter_mode) == I2_FILTER_MATCHED) {
            if (scratch_u16_count < 6) filter_scratch = NULL;
        } else if (scratch_u16_count < (uint16_t)n) {
            filter_scratch = NULL;
        }
#else
        if (scratch_u16_count < (uint16_t)n) filter_scratch = NULL;
#endif
    }
    trace_append("帧输入: used_n_bins=%d\n", n);
    I2_TOF_ALGO_PROFILE_MARK(setup_ms, profile_mark);

    /* 2. 滤波层:
     * 默认先保持旧 replay 行为不变; 若切到 fir3 / matched, work_wav 将指向滤波后的临时缓冲。 */
    work_wav = apply_filter_layer(wav, filter_scratch, n, &filter_mode, &filter_note);
    trace_append("滤波层: mode=%s note=%s\n", filter_mode_name(filter_mode), filter_note ? filter_note : "");
    I2_TOF_ALGO_PROFILE_MARK(filter_ms, profile_mark);

    /* 3. 搜索窗口准备层:
     * 只做固定头部忽略: S2/最后一段忽略前9点, 其它阶段保持最小头部忽略。
     * 忽略点之后所有候选一视同仁, 不再有前100点弱化/后峰优先。 */
    runtime_stage_id = clamp_i32(g_runtime_stage_id, 0, 2);
    search_start = (runtime_stage_id >= 2) ? I2_TOF_STAGE2_SEARCH_START : I2_TOF_CANDIDATE_SCAN_START;
    if (search_start < I2_TOF_CANDIDATE_SCAN_START) search_start = I2_TOF_CANDIDATE_SCAN_START;
    if (search_start >= n) search_start = (n > I2_TOF_TARGET_MIN_INDEX ? I2_TOF_TARGET_MIN_INDEX : 0);
    stat_start = search_start;
    trace_append("搜索窗口: stage=S%d search_start=%d stat_start=%d note=仅忽略前N点; 不再使用前100风险区\n",
                 runtime_stage_id, search_start, stat_start);

    /* 4. 预处理层粗入口:
     * 先用 coarse peak 估背景噪声与门限, 给后面的候选峰检测提供阈值。 */
    coarse_peak_idx = select_peak_idx(work_wav, n, stat_start);
    coarse_peak_val = (coarse_peak_idx >= 0 && coarse_peak_idx < n) ? (int)work_wav[coarse_peak_idx] : 0;
    I2_TOF_ALGO_PROFILE_MARK(coarse_ms, profile_mark);

    /* 5. 预处理层:
     * 估计 baseline、背景噪声中心/尺度, 以及排除主峰后的 min/max。 */
    baseline = baseline_like_provider(work_wav, n, coarse_peak_idx);
    noise_stats_excluding_peak(work_wav, n, stat_start, coarse_peak_idx, 64, &noise_med, &noise_mad, &noise_sigma_x100);
    minmax_excluding_peak(work_wav, n, stat_start, coarse_peak_idx, 64, &noise_min, &noise_max);
    amplitude = peak_val;
    signal = coarse_peak_val - baseline;
    if (signal < 0) signal = 0;
    signal_margin = coarse_peak_val - noise_med;
    if (signal_margin < 0) signal_margin = 0;
    adaptive_thr = (noise_sigma_x100 * 6 + 99) / 100;
    if (adaptive_thr < 30) adaptive_thr = 30;
    if (adaptive_thr < (noise_max - noise_med) * 2) adaptive_thr = (noise_max - noise_med) * 2;
    z_like_x100 = (signal_margin * 10000) / (noise_sigma_x100 > 0 ? noise_sigma_x100 : 100);
    saturation = coarse_peak_val >= 195;
    trace_append(
        "底噪估计: coarse_peak_idx=%d coarse_peak_val=%d baseline=%d noise_min=%d noise_max=%d noise_med=%d noise_mad=%d noise_sigma_x100=%d signal=%d signal_margin=%d adaptive_thr=%d z_like_x100=%d saturation=%d\n",
        coarse_peak_idx, coarse_peak_val,
        baseline, noise_min, noise_max, noise_med, noise_mad, noise_sigma_x100, signal, signal_margin, adaptive_thr, z_like_x100, saturation
    );
    I2_TOF_ALGO_PROFILE_MARK(noise_ms, profile_mark);

    /* 6. 候选峰检测层:
     * 行业化路径不直接信任 argmax, 而是先找局部峰候选, 再从候选里选目标峰。
     * adaptive_thr 保留为全局背景诊断; 真正入选门槛由每个候选自己的 CFAR/MAD 局部门限决定。 */
    candidate_thr = noise_med + adaptive_thr;
    candidate_count = detect_peak_candidates(work_wav, n, search_start, baseline, noise_med, candidates, I2_TOF_MAX_CANDIDATES);
    selected_candidate = select_target_candidate(candidates, candidate_count);
    if (selected_candidate >= 0) {
        peak_idx = candidates[selected_candidate].idx;
        peak_val = candidates[selected_candidate].val;
        selected_score = candidates[selected_candidate].score;
        selected_prominence = candidates[selected_candidate].prominence;
        selected_width_x100 = candidates[selected_candidate].width_x100;
        selected_local_med = candidates[selected_candidate].local_med;
        selected_local_mad = candidates[selected_candidate].local_mad;
        selected_local_sigma_x100 = candidates[selected_candidate].local_sigma_x100;
        selected_local_thr = candidates[selected_candidate].local_thr;
        selected_local_z_x100 = candidates[selected_candidate].local_z_x100;
        selected_local_margin = candidates[selected_candidate].local_margin;
        selected_ref_count = candidates[selected_candidate].ref_count;
        selected_cfar_k_x100 = candidates[selected_candidate].cfar_k_x100;
        second_candidate_score = candidate_second_best_score(candidates, candidate_count, selected_candidate);
        multi_peak_ratio_x100 = candidate_second_best_margin_ratio_x100(candidates,
                                                                         candidate_count,
                                                                         selected_candidate,
                                                                         3,
                                                                         selected_local_thr - selected_local_med,
                                                                         &second_candidate_idx,
                                                                         &second_candidate_margin,
                                                                         &second_candidate_z_x100,
                                                                         &second_candidate_prominence);
        trace_append(
        "候选峰检测(CFAR/MAD): count=%d global_diag_thr=%d selected=%d peak_idx=%d peak_val=%d prom=%d width_x100=%d score=%d second_score=%d top2_idx=%d top2_margin=%d top2_z_x100=%d top2_prom=%d multi_ratio_x100=%d local_med=%d local_mad=%d local_sigma_x100=%d local_thr=%d local_margin=%d local_z_x100=%d cfar_k_x100=%d ref_count=%d\n",
        candidate_count, candidate_thr, selected_candidate, peak_idx, peak_val,
            selected_prominence, selected_width_x100, candidate_selection_score(&candidates[selected_candidate]), second_candidate_score,
            second_candidate_idx, second_candidate_margin, second_candidate_z_x100, second_candidate_prominence, multi_peak_ratio_x100,
        selected_local_med, selected_local_mad, selected_local_sigma_x100, selected_local_thr,
        selected_local_margin, selected_local_z_x100, selected_cfar_k_x100, selected_ref_count
    );
    } else {
        peak_idx = 0;
        peak_val = 0;
        trace_append(
            "候选峰检测(CFAR/MAD): count=0 global_diag_thr=%d no_target=1 coarse_peak_idx=%d coarse_peak_val=%d\n",
            candidate_thr, coarse_peak_idx, coarse_peak_val
        );
    }
    I2_TOF_ALGO_PROFILE_MARK(candidate_ms, profile_mark);

    amplitude = peak_val;
    signal = amplitude - baseline;
    if (signal < 0) signal = 0;
    signal_margin = peak_val - noise_med;
    if (signal_margin < 0) signal_margin = 0;
    z_like_x100 = selected_candidate >= 0 ? selected_local_z_x100 : (signal_margin * 10000) / (noise_sigma_x100 > 0 ? noise_sigma_x100 : 100);
    saturation = peak_val >= 195;

    /* 7. 峰位精修层:
     * 用局部 pedestal 做半高前沿和半高宽, 减少尾巴/平台对几何量的影响。 */
    out->wave_count = n;
    out->baseline = baseline;
    out->noise_min = noise_min;
    out->noise_max = noise_max;
    out->peak_index = peak_idx;
    out->peak_val = peak_val;
    out->amplitude = amplitude;
    if (selected_candidate >= 0) {
        shape_baseline = estimate_local_pedestal(work_wav, n, peak_idx, baseline, peak_val);
        peak_x10 = estimate_peak_parabolic_x10(work_wav, n, peak_idx);
        out->front_x10 = estimate_front_x10(work_wav, n, peak_idx, shape_baseline, peak_val);
        cfd_x10 = estimate_threshold_crossing_x10(work_wav, n, peak_idx, shape_baseline, peak_val, 50);
        centroid_x10 = estimate_centroid_x10(work_wav, n, peak_idx, shape_baseline, peak_val);
        out->pulse_width = estimate_width(work_wav, n, peak_idx, shape_baseline, peak_val);
    } else {
        shape_baseline = baseline;
        peak_x10 = 0;
        out->front_x10 = 0;
        cfd_x10 = 0;
        centroid_x10 = 0;
        out->pulse_width = 0;
    }
    out->stage_id = runtime_stage_id;
    if (peak_x10 > 0) {
        pickoff_x10 = peak_x10;
        pickoff_method = I2_PICKOFF_PEAK;
    } else {
        pickoff_x10 = out->front_x10;
        pickoff_method = I2_PICKOFF_FRONT;
    }
    out->drift = 0;
    out->early_stop_idx = peak_idx;
    out->quality_x1000 = clamp_i32(signal * 1000 / 255, 0, 1000);
    out->snr_x100 = z_like_x100;
    out->noise_med = noise_med;
    out->noise_mad = noise_mad;
    out->noise_sigma_x100 = noise_sigma_x100;
    out->signal_margin = signal_margin;
    out->adaptive_thr = selected_candidate >= 0 ? (selected_local_thr - selected_local_med) : adaptive_thr;
    out->z_like_x100 = z_like_x100;
    out->saturation = saturation;
    out->peak_x10 = peak_x10;
    out->cfd_x10 = cfd_x10;
    out->centroid_x10 = centroid_x10;
    out->pickoff_x10 = pickoff_x10;
    out->candidate_count = candidate_count;
    out->selected_candidate = selected_candidate;
    out->candidate_score = selected_score;
    out->candidate_prominence = selected_prominence;
    out->candidate_width_x100 = selected_width_x100;
    out->multi_peak_ratio_x100 = multi_peak_ratio_x100;
    fill_candidate_debug_out(out, candidates, candidate_count);
    out->pickoff_method = pickoff_method;
    /*
     * NCC 诊断维度 (P0 第一阶段, 暂不计入 confidence):
     * 在原始未滤波 wav 上对 selected_candidate 的峰位做 11-tap 模板归一化互相关。
     * 用 raw wav 而不是 work_wav 是为了避免 matched filter 自卷积导致 NCC 偏高。
     * MCU 端纯 int32 实现, Flash ~210 B / 栈 < 40 B / ~50 cycle, 不占静态/堆。
     */
#if !I2_TOF_ALGO_NO_TRACE_TEXT
    out->ncc_x10000 = (selected_candidate >= 0)
                      ? compute_local_ncc_x10000(wav, n, peak_idx)
                      : 0;
#else
    out->ncc_x10000 = 0;
#endif
    trace_append(
        "峰位精修: shape_baseline=%d peak_x10=%d front_x10=%d cfd_x10=%d centroid_x10=%d pickoff=front/%d pulse_width=%d quality_x1000=%d ncc_x10000=%d\n",
        shape_baseline, peak_x10, out->front_x10, cfd_x10, centroid_x10, pickoff_x10, out->pulse_width, out->quality_x1000, out->ncc_x10000
    );
    I2_TOF_ALGO_PROFILE_MARK(refine_ms, profile_mark);

    /* 8. 距离解算层:
     * 第一步先物理对齐: S0/S1/S2 共用 K, 每阶段只用不同 b。
     * 第二步再按上位机推送的目标残差补偿块修正。 */
    {
        int32_t phys_x10 = i2_tof_physical_align_x10(out);
#if I2_TOF_ALGO_NO_TRACE_TEXT
        i2_tof_algo_refresh_distance(out);
#else
        double peak_point = ((double)phys_x10) / 10.0;
        double b_mm = (double)i2_tof_stage_b_mm(out->stage_id);
        double mm = b_mm + peak_point * 2143.447740;
        int32_t pulse_width_for_comp;
        i2_tof_algo_refresh_distance(out);
        pulse_width_for_comp = g_runtime_pulse_width > 0 ? g_runtime_pulse_width : out->pulse_width;
        trace_append("物理对齐: phys_x10=%d mode=%d raw_point=%.3f stage=S%d K=2143.447740 b=%.0f base_mm=%.3f\n",
                     phys_x10, I2_PHYS_ALIGN_POINT_MODE, peak_point, out->stage_id, b_mm, mm);
        trace_append("目标补偿: freq=%d pulse=%d correction=%dmm cal_dist_mm=%d\n",
                     g_runtime_freq_raw, pulse_width_for_comp, out->cal_dist_mm - out->uncal_dist_mm, out->cal_dist_mm);
#endif
    }
    I2_TOF_ALGO_PROFILE_MARK(distance_ms, profile_mark);

    /* 9. 评分判决层:
     * signal_gate 看候选峰自己的 CFAR/MAD 局部门限;
     * shape_gate 看脉宽、窗口位置、pickoff 是否合理;
     * competition_gate 只描述 top1/top2 是否足够分离, 不再作为一票否决;
     * normal_range_gate 看估距是否落在常规输出量程内;
     * near_field_gate 允许早峰作为近距候选通过, 但把它标记为 near/xtalk 风险,
     * 后续由分段累加稳定性或开机串扰模板进一步确认。
     *
     * 面向累加波形的关键点:
     * - 真目标随累加应在同一 bin 附近稳定增强, 主峰优势应逐步拉开;
     * - 如果 top1/top2 分数接近, 行业语义是 multi-return / ambiguous return:
     *   降低 confidence, 但不能直接砍掉后峰;
     * - 单帧 replay 还没有 W100/W200 趋势, 这里只做当前累计快照的多峰惩罚,
     *   未来用 stable_valid 在分段累加中确认。 */
    signal_gate = selected_candidate >= 0 && peak_val >= selected_local_thr && selected_local_z_x100 >= selected_cfar_k_x100;
    shape_gate = selected_candidate >= 0 && out->pulse_width >= 180 && out->pulse_width <= 800 && peak_idx > 2 && peak_idx < n - 3 && out->pickoff_x10 > 0;
    competition_gate = selected_candidate >= 0
                       && (candidate_count <= 1 || multi_peak_ratio_x100 <= 88);
    near_field_risk = 0;
    near_xtalk_risk = 0;
    stage2_front_block_risk = 0;
    near_field_z_gate = selected_candidate >= 0
                        && ((out->stage_id >= 2 && selected_local_z_x100 >= (selected_cfar_k_x100 * 2))
                            || (out->stage_id < 2 && selected_local_z_x100 >= selected_cfar_k_x100));
    /* 只做输出量程检查; 不再按 idx<100 单独分近场/远场。 */
    normal_range_gate = selected_candidate >= 0
                        && peak_idx >= I2_TOF_TARGET_MIN_INDEX
                        && out->uncal_dist_mm >= 0
                        && out->uncal_dist_mm <= 2000000;
    near_field_gate = 0;
    range_gate = normal_range_gate;
    final_gate = signal_gate && shape_gate && range_gate;

    /* 10. 状态决策层:
     * 把最终是否通过、拒绝原因和对外 reject_code 统一写入 out。 */
    if (selected_candidate < 0) {
        reject_reason = 6;      /* no target candidate */
    } else if (peak_idx <= 2 || peak_idx >= n - 3) {
        reject_reason = 3;      /* window invalid */
    } else if (!shape_gate) {
        reject_reason = 5;      /* shape invalid */
    } else if (!range_gate) {
        reject_reason = 8;      /* distance out of valid output range */
    } else if (!signal_gate) {
        reject_reason = 4;      /* signal/noise gate fail */
    } else {
        reject_reason = 0;
    }
    {
        int local_thr_delta = selected_candidate >= 0 ? (selected_local_thr - selected_local_med) : adaptive_thr;
        int snr_score = clamp_i32((z_like_x100 - 450) / 20, 0, 40);
        int margin_score = local_thr_delta > 0 ? clamp_i32((selected_local_margin * 25) / (local_thr_delta * 3), 0, 25) : 0;
        int prominence_score = local_thr_delta > 0 ? clamp_i32((selected_prominence * 15) / (local_thr_delta * 2), 0, 15) : 0;
        int width_score = 0;
        int competition_penalty = 0;
        int shape_penalty = 0;
        if (candidate_count > 1) {
            if (multi_peak_ratio_x100 <= 50) {
                competition_penalty = 0;
            } else if (multi_peak_ratio_x100 <= 70) {
                competition_penalty = 10;
            } else if (multi_peak_ratio_x100 <= 85) {
                competition_penalty = 25;
            } else if (multi_peak_ratio_x100 <= 95) {
                competition_penalty = 40;
            } else {
                competition_penalty = 55;
            }
            if (candidate_count >= 4) competition_penalty += 5;
        }
        if (out->pulse_width >= 180 && out->pulse_width <= 800) {
            width_score = 15;
        } else if (out->pulse_width >= 120 && out->pulse_width <= 1000) {
            width_score = 7;
        } else {
            shape_penalty += 20;
        }
        if (selected_candidate < 0) {
            confidence_x100 = 0;
        } else {
            confidence_x100 = 10 + snr_score + margin_score + prominence_score + width_score - competition_penalty - shape_penalty;
            if (saturation && out->pulse_width > 900) confidence_x100 -= 15;
            confidence_x100 = clamp_i32(confidence_x100, 0, 100);
        }
    }
    score = confidence_x100;
    if (!shape_gate && score > 35) score = 35;
    if (!signal_gate && score > 35) score = 35;
    if (!range_gate && score > 25) score = 25;
    if (near_xtalk_risk && score > 85) score = 85;
    if (stage2_front_block_risk && score > 20) score = 20;
    if (selected_candidate < 0) score = 0;
    out->confidence_x100 = score;
    trace_append(
        "可信判决: signal_gate=%d shape_gate=%d competition_gate=%d normal_range_gate=%d near_field_gate=%d near_field_z_gate=%d range_gate=%d final_gate=%d reject_reason=%d confidence_x100=%d multi_ratio_x100=%d dist_mm=%d near_field_risk=%d near_xtalk_risk=%d stage2_front_block=%d 判据=局部CFAR+形态+多峰竞争+近距/串扰风险评分\n",
        signal_gate, shape_gate, competition_gate, normal_range_gate, near_field_gate, near_field_z_gate, range_gate, final_gate, reject_reason, score, multi_peak_ratio_x100, out->uncal_dist_mm, near_field_risk, near_xtalk_risk, stage2_front_block_risk
    );

    out->signal_gate = signal_gate;
    out->shape_gate = shape_gate;
    out->final_gate = final_gate;
    out->reject_reason = reject_reason;
    out->score = score;
    out->reject_code = final_gate ? 0 : reject_reason;
    trace_append(
        "输出: reject_code=%d cal_dist_mm=%d stage_id=%d early_stop_idx=%d\n",
        out->reject_code, out->cal_dist_mm, out->stage_id, out->early_stop_idx
    );
    trace_append("[C CORE] i2_tof_algo_run 结束\n");
    I2_TOF_ALGO_PROFILE_MARK(gate_ms, profile_mark);
    I2_TOF_ALGO_PROFILE_TOTAL(profile_t0);
}

void i2_tof_algo_run(const uint16_t *wav, uint16_t n_bins, i2_tof_algo_out_t *out)
{
    i2_tof_algo_run_with_scratch(wav, n_bins, NULL, 0, out);
}

int32_t i2_tof_algo_post_accept_refine(const uint16_t *wav, uint16_t n_bins, i2_tof_algo_out_t *out)
{
    int n = (int)n_bins;
    int peak_idx;
    int refined_peak_idx;
    int peak_val;
    int signal;
    int shape_baseline;
    int peak_x10;
    int cfd_x10;
    int centroid_x10;
    int pickoff_x10;
    int pickoff_method;
    int delta = 0;

    if (wav == NULL || out == NULL || n <= 0) return 0;
    if (n > I2_TOF_ALGO_MAX_BINS) n = I2_TOF_ALGO_MAX_BINS;
    if (out->peak_val <= I2_POST_MATCHED_PEAK_MIN) return 0;

    peak_idx = (int)out->peak_index;
    if (peak_idx < 0 || peak_idx >= n) return 0;

    refined_peak_idx = post_match_refine_peak_idx(wav, n, peak_idx, &delta);
    if (refined_peak_idx == peak_idx) return 0;

    peak_idx = refined_peak_idx;
    peak_val = (int)wav[peak_idx];
    signal = peak_val - out->baseline;
    if (signal < 0) signal = 0;

    shape_baseline = estimate_local_pedestal(wav, n, peak_idx, out->baseline, peak_val);
    peak_x10 = estimate_peak_parabolic_x10(wav, n, peak_idx);
    out->front_x10 = estimate_front_x10(wav, n, peak_idx, shape_baseline, peak_val);
    cfd_x10 = estimate_threshold_crossing_x10(wav, n, peak_idx, shape_baseline, peak_val, 50);
    centroid_x10 = estimate_centroid_x10(wav, n, peak_idx, shape_baseline, peak_val);
    out->pulse_width = estimate_width(wav, n, peak_idx, shape_baseline, peak_val);
    if (peak_x10 > 0) {
        pickoff_x10 = peak_x10;
        pickoff_method = I2_PICKOFF_PEAK;
    } else {
        pickoff_x10 = out->front_x10;
        pickoff_method = I2_PICKOFF_FRONT;
    }

    out->peak_index = peak_idx;
    out->peak_val = peak_val;
    out->amplitude = peak_val;
    out->early_stop_idx = peak_idx;
    out->quality_x1000 = clamp_i32(signal * 1000 / 255, 0, 1000);
    out->signal_margin = peak_val - out->noise_med;
    if (out->signal_margin < 0) out->signal_margin = 0;
    out->snr_x100 = (out->signal_margin * 10000) / (out->noise_sigma_x100 > 0 ? out->noise_sigma_x100 : 100);
    out->z_like_x100 = out->snr_x100;
    out->saturation = peak_val >= 195;
    out->peak_x10 = peak_x10;
    out->cfd_x10 = cfd_x10;
    out->centroid_x10 = centroid_x10;
    out->pickoff_x10 = pickoff_x10;
    out->pickoff_method = pickoff_method;
#if !I2_TOF_ALGO_NO_TRACE_TEXT
    out->ncc_x10000 = compute_local_ncc_x10000(wav, n, peak_idx);
#endif
    i2_tof_algo_refresh_distance(out);
    return delta;
}

void i2_tof_accum_monitor_reset(i2_tof_accum_monitor_t *mon)
{
    int i;
    if (mon == NULL) return;
    memset(mon, 0, sizeof(*mon));
    mon->anchor_peak_idx = -1;
    mon->last_peak_idx = -1;
    mon->lock_count = 0;
    mon->lock_last_peak_idx = -1;
    mon->amp_track_peak_idx = -1;
    mon->amp_track_age = 0;
    mon->amp_track_hit_count = 0;
    mon->amp_track_tail_count = 0;
    mon->amp_track_first_margin = 0;
    mon->amp_track_last_margin = 0;
    mon->amp_track_first_peak_val = 0;
    mon->amp_track_last_peak_val = 0;
    mon->amp_track_positive_growth = 0;
    mon->amp_track_negative_growth = 0;
    mon->amp_track_last_delta = 0;
    mon->amp_track_delta_sum = 0;
    mon->amp_track_delta_diff_sum = 0;
    mon->amp_score_consistency = 0;
    mon->amp_score_trend = 0;
    mon->amp_score_dominance = 0;
    mon->amp_score_z = 0;
    mon->amp_track_score = 0;
    mon->pk_best_slot = -1;
    mon->pk_second_slot = -1;
    for (i = 0; i < I2_TOF_TRACK_COUNT; ++i) {
        pk_track_clear(mon, i);
    }
}

void i2_tof_accum_monitor_update(i2_tof_accum_monitor_t *mon,
                                 const i2_tof_algo_out_t *cur,
                                 int32_t seg_idx,
                                 int32_t acc_total,
                                 i2_tof_accum_step_t *step)
{
    int drift = 0;
    int score_delta = 0;
    int decision = I2_ACCUM_DECISION_CONTINUE;
    int reason = 0;
    int valid_snapshot;
    int amp_release_ok = 0;
    int amp_track_score = 0;
    int strong_relative_ok = 0;
    int pk_release_ok = 0;
    int pk_fast_release_ok = 0;
    int pk_late_release_ok = 0;
    int pk_top4_release_ok = 0;
    int pk_runtime_current_release_ok = 0;
    int pk_runtime_backed_release_ok = 0;
    int pk_runtime_mature_release_ok = 0;

    if (step != NULL) memset(step, 0, sizeof(*step));
    if (mon == NULL || cur == NULL) return;
    pk_tracks_update(mon, cur);

    /*
     * valid_snapshot 软化:
     * 原条件 final_gate && score>=35 在 1250m 现场太严, 弱目标 score 在 10~30
     * 之间徘徊但峰位 583/584 已经锁住, anchor 一直建不起来。新条件保留 score 35
     * 主入口的同时, 允许"final_gate=True + signal_margin>=adaptive_thr + z_like>=4.0"
     * 这种已经合理的弱信号建立 anchor。final_gate=False 完全不进, 对空场景零污染。
     */
    valid_snapshot = cur->final_gate
                  && cur->peak_index > 2
                  && (cur->score >= 35
                      || (cur->signal_margin >= cur->adaptive_thr
                          && cur->z_like_x100 >= 400));

    /*
     * lock_count 跟踪 (与 valid_snapshot 独立):
     * 只要 final_gate=True 且峰位与上一段漂移 <= 3 bin, lock_count 就 +1。
     * 这条通道不看 score, 用来描述"峰位跨段持续锁定"这个核心特征。
     * final_gate=False 时立刻清零 (对空/无目标自然失锁)。
     */
    if (cur->final_gate && cur->peak_index > 2) {
        if (mon->lock_last_peak_idx < 0) {
            mon->lock_count = 1;
        } else {
            int d_lock = cur->peak_index - mon->lock_last_peak_idx;
            if (d_lock < 0) d_lock = -d_lock;
            if (d_lock <= i2_pk_track_match_bin()) {
                if (mon->lock_count < 1000) mon->lock_count += 1;
            } else {
                mon->lock_count = 1;
            }
        }
        mon->lock_last_peak_idx = cur->peak_index;
    } else {
        mon->lock_count = 0;
        mon->lock_last_peak_idx = -1;
    }

    /*
     * 幅值/概率轨迹:
     * 只用当前 selected peak 的整数指标, 不引入候选数组状态。
     * 目标是描述“同一距离峰反复出现, 且 margin/peak_val 随累加稳定抬升”。
     */
    if (cur->final_gate && cur->peak_index >= I2_TOF_TARGET_MIN_INDEX && cur->signal_margin > 0) {
        int same_track = 0;
        if (mon->amp_track_peak_idx >= 0) {
            int d_amp = cur->peak_index - mon->amp_track_peak_idx;
            if (d_amp < 0) d_amp = -d_amp;
            same_track = d_amp <= i2_pk_track_match_bin();
        }
        if (mon->amp_track_peak_idx < 0 || !same_track) {
            mon->amp_track_peak_idx = cur->peak_index;
            mon->amp_track_age = 1;
            mon->amp_track_hit_count = 1;
            mon->amp_track_tail_count = 1;
            mon->amp_track_first_margin = cur->signal_margin;
            mon->amp_track_last_margin = cur->signal_margin;
            mon->amp_track_first_peak_val = cur->peak_val;
            mon->amp_track_last_peak_val = cur->peak_val;
            mon->amp_track_positive_growth = 0;
            mon->amp_track_negative_growth = 0;
            mon->amp_track_last_delta = 0;
            mon->amp_track_delta_sum = 0;
            mon->amp_track_delta_diff_sum = 0;
            mon->amp_score_consistency = 0;
            mon->amp_score_trend = 0;
            mon->amp_score_dominance = 0;
            mon->amp_score_z = 0;
            mon->amp_track_score = 0;
        } else {
            int margin_delta = cur->signal_margin - mon->amp_track_last_margin;
            int delta_diff = margin_delta - mon->amp_track_last_delta;
            if (delta_diff < 0) delta_diff = -delta_diff;
            mon->amp_track_age += 1;
            mon->amp_track_hit_count += 1;
            mon->amp_track_tail_count += 1;
            if (margin_delta > 0) mon->amp_track_positive_growth += 1;
            else if (margin_delta < -20) mon->amp_track_negative_growth += 1;
            if (mon->amp_track_hit_count > 2) mon->amp_track_delta_diff_sum += delta_diff;
            if (margin_delta > 0) mon->amp_track_delta_sum += margin_delta;
            mon->amp_track_last_delta = margin_delta;
            mon->amp_track_last_margin = cur->signal_margin;
            mon->amp_track_last_peak_val = cur->peak_val;
            mon->amp_track_peak_idx = cur->peak_index;
        }
    } else {
        if (mon->amp_track_age < 1000) mon->amp_track_age += 1;
        mon->amp_track_tail_count = 0;
    }

    {
        int margin_gain = mon->amp_track_last_margin - mon->amp_track_first_margin;
        int hit_rate = mon->amp_track_age > 0 ? clamp_i32((mon->amp_track_hit_count * 100) / mon->amp_track_age, 0, 100) : 0;
        int tail_rate = mon->amp_track_age > 0 ? clamp_i32((mon->amp_track_tail_count * 100) / mon->amp_track_age, 0, 100) : 0;
        int positive_rate = mon->amp_track_hit_count > 1 ? clamp_i32((mon->amp_track_positive_growth * 100) / (mon->amp_track_hit_count - 1), 0, 100) : 0;
        int growth_rate = mon->amp_track_first_margin > 0 ? clamp_i32((margin_gain * 100) / mon->amp_track_first_margin, 0, 100) : 0;
        int dominance_rate = 100 - clamp_i32(cur->multi_peak_ratio_x100, 0, 100);
        int z_rate = clamp_i32(cur->z_like_x100 / 8, 0, 100);
        int uniform_rate = 0;
        int consistency_rate = (hit_rate * 70 + tail_rate * 30) / 100;
        int trend_rate;
        if (mon->amp_track_delta_sum > 0) {
            uniform_rate = 100 - clamp_i32((mon->amp_track_delta_diff_sum * 100) / mon->amp_track_delta_sum, 0, 100);
        } else if (mon->amp_track_hit_count <= 2) {
            uniform_rate = 50;
        }
        trend_rate = (growth_rate * 45 + positive_rate * 35 + uniform_rate * 20) / 100;
        mon->amp_score_consistency = clamp_i32(consistency_rate, 0, 100);
        mon->amp_score_trend = clamp_i32(trend_rate, 0, 100);
        mon->amp_score_dominance = clamp_i32(dominance_rate, 0, 100);
        mon->amp_score_z = clamp_i32(z_rate, 0, 100);
        amp_track_score =
              (mon->amp_score_consistency * 30)
            + (mon->amp_score_trend * 40)
            + (mon->amp_score_dominance * 25)
            + (mon->amp_score_z * 5);
        amp_track_score = clamp_i32(amp_track_score / 100, 0, 100);
        mon->amp_track_score = amp_track_score;
        amp_release_ok = cur->final_gate
                        && mon->amp_track_age >= 7
                        && mon->amp_track_hit_count >= 5
                        && mon->amp_track_tail_count >= 4
                        && mon->amp_track_score >= 72
                        && mon->amp_score_dominance >= 28
                        && mon->amp_score_z >= 75;
    }
    (void)amp_release_ok;
    strong_relative_ok = cur->final_gate
                      && mon->seg_count >= 8
                      && cur->score >= 60
                      && cur->z_like_x100 >= 680
                      && cur->multi_peak_ratio_x100 <= 45;
    (void)strong_relative_ok;
    if (mon->pk_best_slot >= 0) {
        int pk_slot = mon->pk_best_slot;
        int s;
        int d_pk;
        int selected_near_pk;
        int pk_margin_ratio_x100 = 0;
        int pk_score_gap = 999;
        int pk_score_ratio_x100 = 999;
        int pk_seg_count = mon->seg_count + 1;
        int pk_hit_rate_x100 = 0;
        if (cur->peak_index >= I2_TOF_TARGET_MIN_INDEX) {
            int best_near_score = -1;
            for (s = 0; s < I2_TOF_TRACK_COUNT; ++s) {
                int d_sel;
                if (mon->pk_peak_idx[s] < 0) continue;
                d_sel = cur->peak_index - mon->pk_peak_idx[s];
                if (d_sel < 0) d_sel = -d_sel;
                if (d_sel <= i2_pk_track_match_bin() && mon->pk_score[s] > best_near_score) {
                    best_near_score = mon->pk_score[s];
                    pk_slot = s;
                }
            }
        }
        d_pk = cur->peak_index - mon->pk_peak_idx[pk_slot];
        if (d_pk < 0) d_pk = -d_pk;
        selected_near_pk = d_pk <= i2_pk_track_match_bin();
        if (pk_seg_count > 0) {
            pk_hit_rate_x100 = (mon->pk_hit_count[pk_slot] * 100) / pk_seg_count;
        }
        for (s = 0; s < I2_TOF_TRACK_COUNT; ++s) {
            if (s == pk_slot || mon->pk_peak_idx[s] < I2_TOF_TARGET_MIN_INDEX) continue;
            if (mon->pk_score[s] > 0) {
                int gap = mon->pk_score[pk_slot] - mon->pk_score[s];
                int ratio = (mon->pk_score[pk_slot] * 100) / mon->pk_score[s];
                if (gap < 0) gap = 0;
                if (gap < pk_score_gap) pk_score_gap = gap;
                if (ratio < pk_score_ratio_x100) pk_score_ratio_x100 = ratio;
            }
        }
        if (mon->pk_second_slot >= 0
            && mon->pk_peak_idx[mon->pk_second_slot] >= I2_TOF_TARGET_MIN_INDEX
            && mon->pk_last_margin[mon->pk_second_slot] > 0) {
            pk_margin_ratio_x100 = (mon->pk_last_margin[pk_slot] * 100)
                                 / mon->pk_last_margin[mon->pk_second_slot];
        } else {
            pk_margin_ratio_x100 = mon->pk_last_margin[pk_slot] > 0 ? 999 : 0;
        }
        pk_release_ok = cur->final_gate
                      && selected_near_pk
                      && mon->seg_count >= I2_PK_RELEASE_MIN_SEG
                      && mon->pk_peak_idx[pk_slot] >= I2_TOF_TARGET_MIN_INDEX
                      && cur->score > 0
                      && (g_runtime_freq_raw > 0
                          || mon->pk_valid_tail_count[pk_slot] >= I2_PK_RELEASE_VALID_TAIL_MIN)
                      && mon->pk_last_width_x100[pk_slot] <= I2_PK_RELEASE_WIDTH_X100_MAX
                      && mon->pk_last_prominence[pk_slot] >= I2_PK_RELEASE_PROMINENCE_MIN
                      && (mon->pk_valid_hit_count[pk_slot] >= I2_PK_RELEASE_VALID_HIT_MIN
                          || (mon->pk_valid_tail_count[pk_slot] >= I2_PK_RELEASE_VALID_TAIL_MIN
                              && mon->pk_last_horizontal_gap[pk_slot] >= I2_PK_RELEASE_STRONG_HORIZONTAL_GAP_MIN))
                      && mon->pk_hit_count[pk_slot] >= I2_PK_RELEASE_HIT_MIN
                      && pk_hit_rate_x100 >= I2_PK_RELEASE_HIT_RATE_MIN
                      && mon->pk_tail_count[pk_slot] >= I2_PK_RELEASE_VALID_HIT_MIN
                      && mon->pk_last_horizontal_gap[pk_slot] >= I2_PK_RELEASE_HORIZONTAL_GAP_MIN
                      && mon->pk_score[pk_slot] >= I2_PK_RELEASE_SCORE_MIN
                      && pk_score_gap >= I2_PK_RELEASE_GAP_MIN
                      && pk_score_ratio_x100 >= I2_PK_RELEASE_RATIO_MIN
                      && pk_margin_ratio_x100 >= I2_PK_RELEASE_MARGIN_RATIO_MIN;
        pk_fast_release_ok = cur->final_gate
                          && selected_near_pk
                          && mon->seg_count >= I2_PK_FAST_RELEASE_MIN_SEG
                          && mon->pk_peak_idx[pk_slot] >= I2_TOF_TARGET_MIN_INDEX
                          && cur->score >= I2_PK_FAST_RELEASE_SCORE_MIN
                          && cur->z_like_x100 >= I2_PK_FAST_RELEASE_Z_X100_MIN
                          && mon->pk_last_width_x100[pk_slot] <= I2_PK_RELEASE_WIDTH_X100_MAX
                          && mon->pk_last_prominence[pk_slot] >= I2_PK_RELEASE_PROMINENCE_MIN
                          && mon->pk_valid_hit_count[pk_slot] >= I2_PK_FAST_RELEASE_VALID_HIT_MIN
                          && mon->pk_valid_tail_count[pk_slot] >= I2_PK_FAST_RELEASE_VALID_HIT_MIN
                          && pk_hit_rate_x100 >= I2_PK_FAST_RELEASE_HIT_RATE_MIN
                          && mon->pk_last_horizontal_gap[pk_slot] >= I2_PK_FAST_RELEASE_HORIZONTAL_GAP_MIN;
        pk_late_release_ok = selected_near_pk
                           && g_runtime_freq_raw <= 0
                           && mon->seg_count >= I2_PK_LATE_RELEASE_MIN_SEG
                           && mon->pk_peak_idx[pk_slot] >= I2_TOF_TARGET_MIN_INDEX
                           && (mon->pk_valid_tail_count[pk_slot] >= I2_PK_LEGACY_LATE_VALID_TAIL_MIN
                               || (mon->pk_last_horizontal_gap[pk_slot] >= I2_PK_LEGACY_LATE_STRONG_HORIZONTAL_MIN
                                   && mon->pk_last_margin[pk_slot] >= I2_PK_LEGACY_LATE_STRONG_MARGIN_MIN
                                   && mon->pk_last_z_x100[pk_slot] >= I2_PK_LEGACY_LATE_STRONG_Z_X100_MIN))
                           && mon->pk_hit_count[pk_slot] >= I2_PK_LATE_RELEASE_HIT_MIN
                           && pk_hit_rate_x100 >= I2_PK_LATE_RELEASE_HIT_RATE_MIN
                           && mon->pk_tail_count[pk_slot] >= I2_PK_LATE_RELEASE_TAIL_MIN
                           && mon->pk_score[pk_slot] >= I2_PK_LATE_RELEASE_SCORE_MIN
                           && mon->pk_last_z_x100[pk_slot] >= I2_PK_LATE_RELEASE_Z_X100_MIN
                           && mon->pk_last_prominence[pk_slot] >= I2_PK_LATE_RELEASE_PROMINENCE_MIN
                           && mon->pk_last_width_x100[pk_slot] <= I2_PK_RELEASE_WIDTH_X100_MAX
                           && mon->pk_last_horizontal_gap[pk_slot] >= I2_PK_LATE_RELEASE_HORIZONTAL_GAP_MIN;
        pk_top4_release_ok = selected_near_pk
                           && g_runtime_freq_raw > 0
                           && cur->stage_id >= 2
                           && pk_seg_count >= i2_runtime_top4_release_min_seg()
                           && mon->pk_peak_idx[pk_slot] >= I2_PK_TOP4_RELEASE_REAR_MIN_INDEX
                           && mon->pk_hit_count[pk_slot] >= I2_PK_TOP4_RELEASE_HIT_MIN
                           && pk_hit_rate_x100 >= I2_PK_TOP4_RELEASE_HIT_RATE_MIN
                           && mon->pk_tail_count[pk_slot] >= I2_PK_TOP4_RELEASE_TAIL_MIN
                           && mon->pk_valid_tail_count[pk_slot] >= I2_PK_TOP4_RELEASE_VALID_TAIL_MIN
                           && mon->pk_score[pk_slot] >= I2_PK_TOP4_RELEASE_SCORE_MIN
                           && mon->pk_last_z_x100[pk_slot] >= I2_PK_TOP4_RELEASE_Z_X100_MIN
                           && mon->pk_last_prominence[pk_slot] >= I2_PK_TOP4_RELEASE_PROMINENCE_MIN
                           && mon->pk_last_margin[pk_slot] >= I2_PK_TOP4_RELEASE_MARGIN_MIN
                           && mon->pk_last_horizontal_gap[pk_slot] >= I2_PK_TOP4_RELEASE_HORIZONTAL_MIN
                           && cur->signal_margin >= I2_PK_TOP4_RELEASE_CURRENT_MARGIN_MIN
                           && cur->z_like_x100 >= I2_PK_TOP4_RELEASE_CURRENT_Z_X100_MIN
                           && pk_top4_horizontal_winner_ok(pk_margin_ratio_x100, pk_score_gap)
                           && pk_score_gap >= I2_PK_TOP4_RELEASE_TRACK_GAP_MIN;
    }
    pk_runtime_current_release_ok = g_runtime_freq_raw > 0
                                  && cur->stage_id >= 2
                                  && cur->final_gate
                                  && (mon->seg_count + 1) >= i2_runtime_current_release_min_seg()
                                  && cur->peak_index >= I2_PK_RUNTIME_CURRENT_RELEASE_REAR_MIN_INDEX
                                  && cur->signal_margin >= I2_PK_RUNTIME_CURRENT_RELEASE_MARGIN_MIN
                                  && cur->z_like_x100 >= I2_PK_RUNTIME_CURRENT_RELEASE_Z_X100_MIN;
    pk_runtime_backed_release_ok = g_runtime_freq_raw > 0
                                 && cur->stage_id >= 2
                                 && pk_runtime_backed_selected_release_ok(mon, cur, mon->seg_count + 1);
    pk_runtime_mature_release_ok = g_runtime_freq_raw > 0
                                 && cur->stage_id >= 2
                                 && pk_runtime_mature_selected_release_ok(mon, cur, mon->seg_count + 1);

    if (!mon->initialized) {
        mon->initialized = 1;
        mon->seg_count = 0;
        mon->anchor_peak_idx = valid_snapshot ? cur->peak_index : -1;
        mon->last_peak_idx = valid_snapshot ? cur->peak_index : -1;
        mon->best_score = cur->score;
        mon->last_score = cur->score;
        mon->last_multi_peak_ratio_x100 = cur->multi_peak_ratio_x100;
        mon->stable_count = valid_snapshot ? 1 : 0;
    } else {
        score_delta = cur->score - mon->last_score;
        if (valid_snapshot) {
            if (mon->anchor_peak_idx < 0) {
                mon->anchor_peak_idx = cur->peak_index;
                mon->last_peak_idx = cur->peak_index;
                mon->stable_count = 1;
            } else {
                int d_last = cur->peak_index - mon->last_peak_idx;
                int d_anchor = cur->peak_index - mon->anchor_peak_idx;
                if (d_last < 0) d_last = -d_last;
                if (d_anchor < 0) d_anchor = -d_anchor;
                drift = d_anchor;
                /* score_delta 容忍度由 -15 放宽到 -25:
                 * 弱目标累加过程中 score 抖动 ±20 是常态, 不应把稳定锁峰打回。*/
                if (d_last <= 3 && score_delta >= -25) {
                    mon->stable_count += 1;
                } else if (mon->stable_count > 0) {
                    mon->stable_count -= 1;
                }
                mon->last_peak_idx = cur->peak_index;
            }
        } else {
            if (mon->anchor_peak_idx >= 0) {
                int d_anchor = cur->peak_index - mon->anchor_peak_idx;
                if (d_anchor < 0) d_anchor = -d_anchor;
                drift = d_anchor;
            }
            if (mon->stable_count > 0) mon->stable_count -= 1;
        }
        if (cur->score > mon->best_score) mon->best_score = cur->score;
        mon->last_score = cur->score;
        mon->last_multi_peak_ratio_x100 = cur->multi_peak_ratio_x100;
    }
    mon->seg_count += 1;

    /*
     * 累加监视器只允许“提前接受”，不做“提前拒绝”。
     *
     * 现场 1250mm 数据里，第 2 段累加曾短暂抓到 1173/1179 一类远端假峰，
     * 单帧算法给出 reject_code=8(range invalid)。旧逻辑在 seg_count>=2 且尚未建立
     * 稳定锚点时直接 REJECT，导致目标峰 583/584 后续已经稳定也没有机会继续累加。
     *
     * reject_code=6(no target candidate) 同理也不能在累加早期作为终态。真正的“无目标”
     * 应由外层达到最大累加次数后仍未 ACCEPT 来判断；这里保留 continue，让后续波形有机会
     * 把弱目标/被竞争峰盖住的目标累出来。
     */
    if (cur->final_gate
               && mon->seg_count == 1
               && cur->score >= 95
               && cur->z_like_x100 >= 1200
               && cur->signal_margin >= cur->adaptive_thr * 3
               && cur->multi_peak_ratio_x100 <= 60) {
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 3;
    } else if (cur->final_gate
               && cur->score >= 90
               && mon->seg_count >= 2
               && cur->multi_peak_ratio_x100 <= 60) {
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 2;
    } else if (pk_fast_release_ok) {
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 10;
    } else if (pk_release_ok) {
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 9;
    } else if (pk_late_release_ok) {
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 11;
    } else if (pk_top4_release_ok) {
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 12;
    } else if (pk_runtime_current_release_ok) {
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 13;
    } else if (pk_runtime_backed_release_ok) {
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 14;
    } else if (pk_runtime_mature_release_ok) {
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 14;
    } else {
        decision = I2_ACCUM_DECISION_CONTINUE;
        reason = 0;
    }

    mon->reject_reason = reason;
    if (step != NULL) {
        step->seg_idx = seg_idx;
        step->acc_total = acc_total;
        step->decision = decision;
        step->decision_reason = reason;
        step->peak_idx = cur->peak_index;
        step->peak_val = cur->peak_val;
        step->front_x10 = cur->front_x10;
        step->score = cur->score;
        step->candidate_count = cur->candidate_count;
        step->multi_peak_ratio_x100 = cur->multi_peak_ratio_x100;
        step->drift_from_anchor = drift;
        step->score_delta = score_delta;
        step->stable_count = mon->stable_count;
        step->reject_code = cur->reject_code;
        step->amp_score_consistency = mon->amp_score_consistency;
        step->amp_score_trend = mon->amp_score_trend;
        step->amp_score_dominance = mon->amp_score_dominance;
        step->amp_score_z = mon->amp_score_z;
        step->amp_track_score = mon->amp_track_score;
        step->pk_best_peak_idx = mon->pk_best_slot >= 0 ? mon->pk_peak_idx[mon->pk_best_slot] : -1;
        step->pk_best_score = mon->pk_best_score;
        step->pk_second_peak_idx = mon->pk_second_slot >= 0 ? mon->pk_peak_idx[mon->pk_second_slot] : -1;
        step->pk_second_score = mon->pk_second_score;
        step->pk_score_gap = mon->pk_score_gap;
        step->pk_score_ratio_x100 = mon->pk_score_ratio_x100;
    }
}

int i2_tof_algo_out_size(void)
{
    return (int)sizeof(i2_tof_algo_out_t);
}

const char *i2_tof_algo_version(void)
{
    return I2_TOF_ALGO_VERSION;
}

const char *i2_tof_algo_summary(void)
{
    return I2_TOF_ALGO_SUMMARY;
}

const char *i2_tof_algo_build_stamp(void)
{
    return I2_TOF_ALGO_BUILD_STAMP;
}

int32_t i2_tof_algo_abi_version(void)
{
    return (int32_t)I2_TOF_ALGO_ABI_VERSION;
}

const char *i2_tof_algo_last_trace(void)
{
#if I2_TOF_ALGO_NO_TRACE_TEXT
    return "";
#else
    return g_trace_buf;
#endif
}

void i2_tof_algo_set_filter_mode(int32_t mode)
{
    g_filter_mode = normalize_filter_mode((int)mode);
}

int32_t i2_tof_algo_get_filter_mode(void)
{
    return (int32_t)normalize_filter_mode(g_filter_mode);
}

const char *i2_tof_algo_filter_mode_name(void)
{
    return filter_mode_name(g_filter_mode);
}

void i2_tof_algo_set_runtime_context(int32_t stage_id, int32_t freq_raw)
{
    g_runtime_stage_id = stage_id;
    g_runtime_freq_raw = freq_raw;
    g_runtime_pulse_width = 0;
}

int32_t i2_tof_algo_get_runtime_stage_id(void)
{
    return g_runtime_stage_id;
}

int32_t i2_tof_algo_get_runtime_freq_raw(void)
{
    return g_runtime_freq_raw;
}

void i2_tof_algo_set_runtime_pulse_width(int32_t pulse_width)
{
    g_runtime_pulse_width = (pulse_width > 0) ? pulse_width : 0;
}

int32_t i2_tof_algo_get_runtime_pulse_width(void)
{
    return g_runtime_pulse_width;
}
