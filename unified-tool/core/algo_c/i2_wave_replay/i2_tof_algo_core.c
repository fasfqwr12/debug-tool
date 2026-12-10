#include "i2_tof_algo_core.h"

/*===========================================================================
 * SECTION A: 编译开关与常量定义
 *===========================================================================*/

/* --- A1: 编译开关 (MCU 固件 vs 上位机 DLL) --- */
#ifndef I2_TOF_ALGO_NO_TRACE_TEXT
#define I2_TOF_ALGO_NO_TRACE_TEXT 0  /* 1=禁用 trace 文本输出 (MCU), 0=保留 trace (上位机) */
#endif

#ifndef I2_TOF_ALGO_DISABLE_FILTERS
#define I2_TOF_ALGO_DISABLE_FILTERS 0  /* 1=禁用滤波器层 */
#endif

#ifndef I2_TOF_ALGO_DISABLE_NCC
#define I2_TOF_ALGO_DISABLE_NCC 0  /* 1=禁用 NCC 归一化互相关诊断 */
#endif

#ifndef I2_TOF_ALGO_DISABLE_TARGET_COMP
#define I2_TOF_ALGO_DISABLE_TARGET_COMP 0  /* 1=禁用目标补偿模型 */
#endif

#ifndef I2_TOF_ALGO_DISABLE_PICKOFF_DIAG
#define I2_TOF_ALGO_DISABLE_PICKOFF_DIAG 0  /* 1=禁用 pickoff 诊断 (CFD/质心) */
#endif

#ifndef I2_TOF_ALGO_DISABLE_POST_MATCH
#define I2_TOF_ALGO_DISABLE_POST_MATCH 0  /* 1=禁用后处理匹配精修 */
#endif

/* --- A2: PK 跟踪阶段权重 (pk_track_score) --- */
#define I2_PK_STAGE1_MAX_HITS 2  /* Stage1 最大命中次数 (2 次命中视为成熟) */
#define I2_PK_STAGE2_MAX_HITS 4  /* Stage2 最大命中次数 */
#define I2_PK_STAGE3_MAX_HITS 6  /* Stage3 最大命中次数 */
#define I2_PK_TRACK_MATCH_BIN_DEFAULT 3  /* 默认峰位匹配容差 (bin 数) */
#define I2_PK_TRACK_MATCH_BIN_RUNTIME 6  /* Runtime 模式峰位匹配容差 */

/* --- A3: 物理对齐常量 (i2_tof_physical_align_x10) --- */
#define I2_PHYS_ALIGN_K_X1000000 2143447740LL
#define I2_PHYS_ALIGN_FRONT_B_S0_MM -1902
#define I2_PHYS_ALIGN_FRONT_B_S1_MM -2259
#define I2_PHYS_ALIGN_FRONT_B_S2_MM -6321
#define I2_PHYS_ALIGN_PEAK_B_S0_MM -5591
#define I2_PHYS_ALIGN_PEAK_B_S1_MM -6389
#define I2_PHYS_ALIGN_PEAK_B_S2_MM -9829
#define I2_PHYS_ALIGN_POINT_PICKOFF 0  /* Pickoff 模式: pickoff_x10 */
#define I2_PHYS_ALIGN_POINT_FRONT 1   /* Pickoff 模式: front_x10 */
#define I2_PHYS_ALIGN_POINT_PEAK 2    /* Pickoff 模式: peak_x10 */
#define I2_PHYS_ALIGN_POINT_MODE I2_PHYS_ALIGN_POINT_FRONT

/* --- A4: PK 跟踪评分权重 (按成熟度分层) --- */
/* Stage1 权重 (早期, 2 次命中) */
#define I2_PK_W1_APPEAR 5      /* 出现率权重 */
#define I2_PK_W1_POS    5      /* 位置稳定性权重 */
#define I2_PK_W1_TREND  10     /* 趋势权重 */
#define I2_PK_W1_Z      35     /* Z 分数权重 */
#define I2_PK_W1_QUALITY 40    /* 质量权重 */
#define I2_PK_W1_SHAPE  0      /* 形状权重 */

/* Stage2 权重 (中期, 4 次命中) */
#define I2_PK_W2_APPEAR 5
#define I2_PK_W2_POS    5
#define I2_PK_W2_TREND  25
#define I2_PK_W2_Z      30
#define I2_PK_W2_QUALITY 30
#define I2_PK_W2_SHAPE  0

/* Stage3 权重 (成熟期, 6 次命中) */
#define I2_PK_W3_APPEAR 5
#define I2_PK_W3_POS    5
#define I2_PK_W3_TREND  30
#define I2_PK_W3_Z      30
#define I2_PK_W3_QUALITY 30
#define I2_PK_W3_SHAPE  0

/* Stage4 权重 (长期, >6 次命中) */
#define I2_PK_W4_APPEAR 5
#define I2_PK_W4_POS    5
#define I2_PK_W4_TREND  30
#define I2_PK_W4_Z      25
#define I2_PK_W4_QUALITY 35
#define I2_PK_W4_SHAPE  0

/* --- A5: PK 释放阈值 (通用) --- */
#define I2_PK_RELEASE_SCORE_MIN 70           /* 最低评分要求 */
#define I2_PK_RELEASE_GAP_MIN   10           /* 与次优峰的评分差 */
#define I2_PK_RELEASE_RATIO_MIN 110          /* 评分比例 (x100) */
#define I2_PK_RELEASE_HIT_MIN   5            /* 最少命中次数 */
#define I2_PK_RELEASE_HIT_RATE_MIN 60        /* 命中率 (x100) */
#define I2_PK_RELEASE_MARGIN_RATIO_MIN 105   /* 幅值比例 (x100) */
#define I2_PK_RELEASE_VALID_HIT_MIN 3        /* 有效命中次数 */
#define I2_PK_RELEASE_VALID_TAIL_MIN 3       /* 有效尾迹次数 */
#define I2_PK_RELEASE_HORIZONTAL_GAP_MIN 25  /* 水平间隔 */
#define I2_PK_RELEASE_STRONG_HORIZONTAL_GAP_MIN 40  /* 强水平间隔 */
#define I2_PK_RELEASE_MIN_SEG   4            /* 最少累加段数 */
#define I2_PK_RELEASE_WIDTH_X100_MAX 700     /* 最大脉宽 (x100) */
#define I2_PK_RELEASE_PROMINENCE_MIN 380     /* 最小突起度 */

/* --- A6: PK 快速释放阈值 (fast path, 2 段累加即可释放) --- */
#define I2_PK_FAST_RELEASE_MIN_SEG 2
#define I2_PK_FAST_RELEASE_VALID_HIT_MIN 2
#define I2_PK_FAST_RELEASE_HIT_RATE_MIN 70
#define I2_PK_FAST_RELEASE_HORIZONTAL_GAP_MIN 30
#define I2_PK_FAST_RELEASE_SCORE_MIN 40
#define I2_PK_FAST_RELEASE_Z_X100_MIN 850

/* --- A7: PK 晚期释放阈值 (late path, 8 段累加) --- */
#define I2_PK_LATE_RELEASE_MIN_SEG 8
#define I2_PK_LATE_RELEASE_HIT_MIN 8
#define I2_PK_LATE_RELEASE_TAIL_MIN 6
#define I2_PK_LATE_RELEASE_HIT_RATE_MIN 75
#define I2_PK_LATE_RELEASE_SCORE_MIN 63
#define I2_PK_LATE_RELEASE_Z_X100_MIN 440
#define I2_PK_LATE_RELEASE_PROMINENCE_MIN 500
#define I2_PK_LATE_RELEASE_HORIZONTAL_GAP_MIN 15
#define I2_PK_LEGACY_LATE_VALID_TAIL_MIN 5        /* Legacy 兼容: 有效尾迹 */
#define I2_PK_LEGACY_LATE_STRONG_HORIZONTAL_MIN 40 /* Legacy 兼容: 强水平间隔 */
#define I2_PK_LEGACY_LATE_STRONG_MARGIN_MIN 900   /* Legacy 兼容: 强幅值 */
#define I2_PK_LEGACY_LATE_STRONG_Z_X100_MIN 500   /* Legacy 兼容: 强 Z 分数 */

/* --- A8: PK Top4 释放阈值 (3K 频率 runtime 模式) --- */
#define I2_PK_TOP4_RELEASE_REAR_MIN_INDEX 80      /* 最小后端索引 */
#define I2_PK_TOP4_RELEASE_MIN_SEG_DEFAULT 7      /* 默认最少段数 */
#ifndef I2_PK_TOP4_RELEASE_MIN_SEG_3K
#define I2_PK_TOP4_RELEASE_MIN_SEG_3K 14          /* 3K 频率最少段数 */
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
#define I2_PK_TOP4_RELEASE_CURRENT_MARGIN_MIN 200   /* 当前帧幅值 */
#define I2_PK_TOP4_RELEASE_CURRENT_Z_X100_MIN 320  /* 当前帧 Z 分数 */
#define I2_PK_TOP4_AMBIG_MARGIN_RATIO_X100 105     /* 歧义幅值比例 */
#define I2_PK_TOP4_AMBIG_SCORE_GAP_MIN 20          /* 歧义评分差 */

/* --- A9: PK Runtime SUN 释放阈值 (强光场景) --- */
#define I2_PK_RUNTIME_SUN_HGAP_MIN 55
#define I2_PK_RUNTIME_SUN_RATIO_X100_MIN 145
#define I2_PK_RUNTIME_SUN_Z_X100_MIN 420
#define I2_PK_RUNTIME_SUN_PROM_MIN 180
#define I2_PK_RUNTIME_SUN_VTAIL_MIN 3
#define I2_PK_RUNTIME_SUN_HIT_MIN 6
#define I2_PK_RUNTIME_SUN_HIT_RATE_X100_MIN 60
#define I2_PK_RUNTIME_AIR_SAFE_RATIO_MIN_X100 170
#define I2_PK_RUNTIME_AIR_SAFE_RATIO_MAX_X100 600
#define I2_PK_RUNTIME_SUN_STRONG_HGAP_MIN 75
#define I2_PK_RUNTIME_SUN_STRONG_RATIO_X100_MIN 170
#define I2_PK_RUNTIME_SUN_STRONG_Z_X100_MIN 500
#define I2_PK_RUNTIME_SUN_STRONG_VTAIL_MIN 1
#define I2_PK_RUNTIME_FAR_REAR_IDX_MIN 720
#define I2_PK_RUNTIME_FAR_REAR_HGAP_MIN 70
#define I2_PK_RUNTIME_FAR_REAR_RATIO_X100_MIN 160
#define I2_PK_RUNTIME_FAR_REAR_Z_X100_MIN 500
#define I2_PK_RUNTIME_FAR_REAR_HIT_RATE_X100_MIN 75

/* --- A10: PK 3K 专项释放阈值 (3K 频率特化) --- */
#define I2_PK_3K_RELEASE_CLEAR_HORIZONTAL_MIN 40
#define I2_PK_3K_RELEASE_CLEAR_SCORE_GAP_MIN 6
#define I2_PK_3K_RELEASE_CLEAR_MARGIN_RATIO_X100 120
#define I2_PK_3K_RELEASE_CLEAR_HIT_RATE_MIN 40
#define I2_PK_3K_RELEASE_STABLE_VALID_TAIL_MIN 8
#define I2_PK_3K_RELEASE_STABLE_TAIL_MIN 10
#define I2_PK_3K_RELEASE_STABLE_HIT_MIN 10
#define I2_PK_3K_RELEASE_STABLE_HORIZONTAL_MIN 18
#define I2_PK_3K_RELEASE_STABLE_SCORE_GAP_MIN 6
#define I2_PK_3K_RELEASE_STABLE_MARGIN_RATIO_X100 120
#define I2_PK_3K_RELEASE_TRACK_SCORE_MIN 50
#define I2_PK_3K_FAR_REAR_IDX_MIN 720
#define I2_PK_3K_FAR_REAR_STABLE_Z_X100_MIN 360

/* --- A11: PK Runtime Current/Mature 释放阈值 --- */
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

/* --- A12: PK Runtime Tail CFAR 释放阈值 (尾部 CFAR 检测) --- */
#define I2_PK_RUNTIME_TAIL_CFAR_REAR_MIN_INDEX 80
#define I2_PK_RUNTIME_TAIL_CFAR_HGAP_MIN 55
#define I2_PK_RUNTIME_TAIL_CFAR_VALID_TAIL_MIN 5
#define I2_PK_RUNTIME_TAIL_CFAR_MARGIN_MIN 140
#define I2_PK_RUNTIME_TAIL_CFAR_Z_X100_MIN 400
#define I2_PK_RUNTIME_TAIL_CFAR_STRONG_MARGIN_HGAP_MIN 45
#define I2_PK_RUNTIME_TAIL_CFAR_STRONG_MARGIN_MIN 180
#define I2_PK_RUNTIME_TAIL_CFAR_MATURE_HGAP_MIN 41
#define I2_PK_RUNTIME_TAIL_CFAR_MATURE_VALID_TAIL_MIN 11
#define I2_PK_RUNTIME_TAIL_CFAR_MATURE_MARGIN_MIN 170
#define I2_PK_RUNTIME_TAIL_CFAR_MATURE_Z_X100_MIN 320
#define I2_PK_RUNTIME_TAIL_CFAR_MATURE_RATIO_RELIEF 75
#define I2_PK_RUNTIME_TAIL_CFAR_PROMINENCE_MIN 160
#define I2_PK_RUNTIME_TAIL_CFAR_SCORE_MIN 45
#define I2_PK_RUNTIME_TAIL_CFAR_HIT_RATE_MIN 35
#define I2_PK_RUNTIME_TAIL_CFAR_BASE_RATIO_X100 145
#define I2_PK_RUNTIME_TAIL_CFAR_Z_SOFT_X100 450
#define I2_PK_RUNTIME_TAIL_CFAR_HGAP_SOFT 55
#define I2_PK_RUNTIME_TAIL_CFAR_HIT_RATE_SOFT 60
#define I2_PK_RUNTIME_TAIL_CFAR_SCORE_GAP_SOFT 6
#define I2_PK_RUNTIME_TAIL_CFAR_FAR_REAR_IDX_MIN 720
#define I2_PK_RUNTIME_TAIL_CFAR_Z_PENALTY 10
#define I2_PK_RUNTIME_TAIL_CFAR_HGAP_PENALTY 10
#define I2_PK_RUNTIME_TAIL_CFAR_HIT_RATE_PENALTY 10
#define I2_PK_RUNTIME_TAIL_CFAR_SCORE_GAP_PENALTY 5
#define I2_PK_RUNTIME_TAIL_CFAR_FAR_REAR_PENALTY 25
#define I2_PK_RUNTIME_TAIL_CFAR_DIRECT_MARGIN_MIN 60
#define I2_PK_RUNTIME_TAIL_CFAR_DIRECT_Z_X100_MIN 380
#define I2_PK_RUNTIME_TAIL_CFAR_DIRECT_VALID_TAIL_MIN 3
#define I2_PK_RUNTIME_TAIL_CFAR_DIRECT_HIT_MIN 5

/* v8.53: tail_cfar 路径必须 PK 跟踪槽 valid_hit_count >= 此值.
 * 数据驱动: 158 t49 / 175 t97 这两个 air FP 在 stop_step 时
 * pk_valid_hit_count = 3, 而 99% 真目标 TP 在 4+. 拦它们 + 损失 2 个真目标. */
#define I2_PK_RUNTIME_TAIL_CFAR_VALID_HIT_MIN 4

/* v8.54: mature track relief
 * 当 PK 跟踪槽长时间稳定 (valid_hit>=11), 且 margin ratio 和 z 达到弱阈值,
 * 即使 ramp 卡严格阈值, 也允许 release. 救 39 个弱目标 FN, air 危险=0.
 * 数据驱动: 158/175 air FP 的 valid_hit 都 <=3, vh>=11 air 极少出现.
 */
#define I2_PK_RUNTIME_TAIL_CFAR_MATURE_VH_MIN 11
#define I2_PK_RUNTIME_TAIL_CFAR_MATURE_RATIO_MIN_X100 110
#define I2_PK_RUNTIME_TAIL_CFAR_MATURE_Z_MIN_X100 480

/* v8.55: mid-mature relief
 * vh>=8 (部分稳定但没到 mature), 用更高 z 阈值补偿. 救 21 个 fn.
 */
#define I2_PK_RUNTIME_TAIL_CFAR_MID_VH_MIN 8
#define I2_PK_RUNTIME_TAIL_CFAR_MID_RATIO_MIN_X100 110
#define I2_PK_RUNTIME_TAIL_CFAR_MID_Z_MIN_X100 550
#define I2_PK_RUNTIME_TAIL_CFAR_DIRECT_HGAP_MIN 55
#define I2_PK_RUNTIME_TAIL_CFAR_DIRECT_SCORE_MIN 45
#define I2_PK_RUNTIME_TAIL_CFAR_DIRECT_BASE_RATIO_X100 130
#define I2_PK_RUNTIME_TAIL_CFAR_DIRECT_RATIO_STEP_X100 2
#define I2_PK_RUNTIME_TAIL_CFAR_DIRECT_MAX_RATIO_X100 180

/* v8.63 stack: 8D SPRT 之上叠加 cap-stage 硬门 (兜底 air FP). */
#define I2_PK_LATE_STAGE_SEG_MIN 11
#define I2_PK_LATE_STAGE_HARD_MARGIN_MIN 280
#define I2_PK_CAP10_STAGE_SEG 10
#define I2_PK_CAP10_HARD_MARGIN_MIN 220
#define I2_PK_CAP10_HARD_Z_X100_MIN 400

/* v8.86: 成熟期锁峰放行 (mature lock release).
 * 背景: 去掉固件外壳兜底 (满段 final_gate 自动放距离) 后, 弱真目标 (1256m,
 * score 在 45~50 徘徊) 不再被外壳救, 而 monitor 现有的 release 路径门槛偏高,
 * 这些 final_gate=1 + 峰位长期锁定 + score 成熟稳定的真目标会 continue 到底被拒.
 * 原则: 把外壳那条放行逻辑搬进算法 monitor 内部, 用横向证据严格筛.
 * 数据闭环结论 (s162/164 真目标 vs 全部对空 session 扫描):
 *   真目标到成熟期: final_gate=1, score>=45, stable_count>=6, z>=6.5, multi_peak<=80, 峰位锁定;
 *   对空即使 final_gate=1 也只是瞬时尖峰: score 高时 stable 低, stable 高时 score 已塌到<=10.
 *   四个条件同段共同满足时, 全部 15 个对空 session 零触发, s162/s164 真目标命中.
 * 阈值全部可手动微调 (留余量). */
#define I2_PK_MATURE_LOCK_SCORE_MIN        45   /* score 下限 */
#define I2_PK_MATURE_LOCK_STABLE_MIN        6   /* stable_count 下限 (峰位连续锁定段数) */
#define I2_PK_MATURE_LOCK_Z_X100_MIN      650   /* z_like_x100 下限 (尾噪相对高度) */
#define I2_PK_MATURE_LOCK_MULTI_MAX        80   /* multi_peak_ratio_x100 上限 (单峰主导) */
#define I2_PK_MATURE_LOCK_SEG_MIN           6   /* seg_count 下限 (成熟期, 防早段瞬时高分) */

/* --- A13: 质心与前沿恢复常量 --- */
/* v8.66: 质心代入前沿公式时减的固定偏移 (mm). 实测后调. */
#define I2_CENTROID_OFFSET_MM 3500
#define I2_CENTROID_PEAK_IDX_MIN 300
#define I2_CENTROID_PULSE_WIDTH_MAX 15
#define I2_CENTROID_STAGE_MIN 2

/* v8.65 规则1: peak_index 阶梯化最少累加段数. 越远要求累更多. */
#define I2_PK_MIN_SEG_BY_IDX_T1 100
#define I2_PK_MIN_SEG_BY_IDX_T2 300
#define I2_PK_MIN_SEG_BY_IDX_T3 500
#define I2_PK_MIN_SEG_BY_IDX_T4 800
#define I2_PK_MIN_SEG_BY_IDX_S1 2
#define I2_PK_MIN_SEG_BY_IDX_S2 6
#define I2_PK_MIN_SEG_BY_IDX_S3 9
#define I2_PK_MIN_SEG_BY_IDX_S4 12

/* v8.65 规则2: top1/top2 复合幅值倍数门 (x100). */
#define I2_PK_AMP_DOM_MIN_F_500 100
#define I2_PK_AMP_DOM_MIN_F_400 110
#define I2_PK_AMP_DOM_MIN_F_300 130
#define I2_PK_AMP_DOM_MIN_F_200 160
#define I2_PK_AMP_DOM_MIN_F_100 200
#define I2_PK_AMP_DOM_MIN_F_000 250
#define I2_PK_AMP_DOM_DIFF_F_400 130
#define I2_PK_AMP_DOM_DIFF_F_200 115
#define I2_PK_AMP_DOM_DIFF_F_100 105
#define I2_PK_AMP_DOM_DIFF_F_000 100

/* --- A14: PK Runtime Backed/Near 释放阈值 --- */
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
#define I2_PK_NEAR_RELEASE_END 80
#define I2_PK_NEAR_RELEASE_SCORE_MIN 82
#define I2_PK_NEAR_RELEASE_GAP_MIN 18
#define I2_PK_NEAR_RELEASE_RATIO_MIN 120
#define I2_PK_NEAR_RELEASE_MARGIN_RATIO_MIN 120
#define I2_PK_NEAR_RELEASE_HIT_MIN 6
#define I2_PK_NEAR_RELEASE_VALID_TAIL_MIN 4
#define I2_PK_NEAR_RELEASE_HORIZONTAL_MIN 35
#define I2_PK_NEAR_DIRECT_SCORE_MIN 96
#define I2_PK_NEAR_DIRECT_Z_X100_MIN 1000
#define I2_PK_NEAR_DIRECT_MULTI_MAX 45
#define I2_PK_NEAR_DIRECT_LOCK_MIN 4

/* --- A15: 搜索窗口与候选常量 --- */
#define I2_STAGE2_FRONT_PEAK_SCAN_START 3
#define I2_STAGE2_FRONT_PEAK_SCAN_END 7
#define I2_STAGE2_FRONT_RECOVER_SCAN_END 120
#define I2_STAGE2_FRONT_RECOVER_CONSEC 4
#define I2_STAGE2_FRONT_RECOVER_GUARD 4
#define I2_STAGE2_FRONT_RECOVER_MARGIN_MIN 8000
#define I2_STAGE2_FRONT_RECOVER_PEAK_MIN 60000
#define I2_STAGE2_FRONT_RECOVER_THR_MIN 40
#define I2_SHARED_NOISE_MEAN_START 1000
#define I2_SHARED_NOISE_MEAN_END 1150
#define I2_STAGE2_EDGE_CAND_SCAN_BACK 2
#define I2_STAGE2_EDGE_CAND_SCAN_FWD 2
#define I2_STAGE2_EDGE_CAND_MIN_MARGIN 80
#define I2_STAGE2_EDGE_CAND_DROP_MIN 60
#define I2_STAGE2_EDGE_CAND_EDGE_RATIO_X100 75

/* S2 搜索起始: FPGA delay=I2_STAGE2_DELAY_BINS(8) 已跳过物理 bin 0~7,
 * 算法看到的 idx 0 对应物理 bin 8, 不需要再额外跳;
 * 但保留少量头部忽略 (1 bin) 防止边界毛刺。 */
#define I2_TOF_STAGE2_SEARCH_START 1
#define I2_TOF_CANDIDATE_SCAN_START 1
#define I2_TOF_TARGET_MIN_INDEX 3
#define I2_TOF_FRONT_RISK_END 1   /* FPGA delay 已跳过物理 0~7, 算法 idx 0 即物理 8, 无 front-risk 区 */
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

/*===========================================================================
 * SECTION B: 全局状态与通用工具
 *===========================================================================*/

static int g_filter_mode = I2_FILTER_NONE;
static int32_t g_runtime_stage_id = 0;
static int32_t g_runtime_freq_raw = 0;
static int32_t g_runtime_pulse_width = 0;
static int32_t g_runtime_front_recover_idx = -1;
static int32_t g_runtime_front_peak_idx = -1;
static int32_t g_runtime_front_peak_margin = 0;
static int clamp_i32(int v, int lo, int hi);

#if !I2_TOF_ALGO_DISABLE_TARGET_COMP
/* I2_TARGET_COMP_BEGIN */
#define I2_TARGET_COMP_VERSION "s0freq-20260610-093900"
#define I2_TARGET_COMP_BASE "stage_point_linear"
#define I2_TARGET_COMP_MODEL "s0_freq_offset_stage_freq_2k_s0_only"
#define I2_TARGET_COMP_FEATURES "S0 table(stage+freq bucket) fixed offset; S1/S2 bypass"
#define I2_TARGET_COMP_HAS_RUNTIME 1
typedef struct {
    uint16_t freq_min_raw;
    uint16_t freq_max_raw;
    int16_t corr_mm;
    uint8_t fallback;
} i2_tof_target_s0freq_t;
static const i2_tof_target_s0freq_t g_i2_target_s0freq[] = {
    {2000, 4000, -539, 0}, /* S0|f2000-4000 S0|f2000-4000 n=15 train=10 */
    {4000, 6000, -432, 0}, /* S0|f4000-6000 S0|f4000-6000 n=8 train=7 */
    {6000, 8000, -288, 0}, /* S0|f6000-8000 S0|f6000-8000 n=10 train=10 */
    {8000, 10000, 100, 0}, /* S0|f8000-10000 S0|f8000-10000 n=8 train=7 */
    {10000, 12000, 200, 0}, /* S0|f10000-12000 S0|f10000-12000 n=29 train=28 */
    {12000, 14000, 0, 0}, /* S0|f12000-14000 S0|f12000-14000 n=7 train=7 */
    {14000, 16000, 1, 0}, /* S0|f14000-16000 s0_fallback n=1 train=1 */
    {0, 65535, -1, 1}, /* S0|fallback s0_fallback n=78 train=70 */
};
static const int32_t g_i2_target_s0freq_count = (int32_t)(sizeof(g_i2_target_s0freq) / sizeof(g_i2_target_s0freq[0]));

static const i2_tof_target_s0freq_t *i2_target_s0freq_find(int32_t freq_raw)
{
    const i2_tof_target_s0freq_t *fallback = 0;
    int32_t i;
    for (i = 0; i < g_i2_target_s0freq_count; ++i) {
        const i2_tof_target_s0freq_t *m = &g_i2_target_s0freq[i];
        if (m->fallback) { if (fallback == 0) fallback = m; continue; }
        if (freq_raw >= m->freq_min_raw && freq_raw < m->freq_max_raw) return m;
    }
    return fallback;
}

static int32_t i2_tof_target_comp_runtime_mm(const i2_tof_algo_out_t *out, int32_t base_mm, int32_t freq_raw)
{
    int32_t stage_id = out ? out->stage_id : 0;
    const i2_tof_target_s0freq_t *m;
    if (stage_id != 0) return base_mm;
    m = i2_target_s0freq_find(freq_raw);
    if (m == 0) return base_mm;
    return base_mm + (int32_t)m->corr_mm;
}
/* I2_TARGET_COMP_END */
#endif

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
    int use_centroid;
    if (out == NULL) return;
    /* v8.66: stage>=2 + peak_idx>=300 + pulse_width<15 + centroid_x10>0 -> 用质心 */
    use_centroid = (out->stage_id >= I2_CENTROID_STAGE_MIN
                    && out->peak_index >= I2_CENTROID_PEAK_IDX_MIN
                    && out->pulse_width > 0
                    && out->pulse_width < I2_CENTROID_PULSE_WIDTH_MAX
                    && out->peak_x10 > 0);
    if (use_centroid) {
        /* v8.67: 用峰值点 (peak_x10) 代入前沿公式, 减固定偏移. */
        phys_x10 = out->peak_x10;
        out->pickoff_method = 2; /* I2_PICKOFF_PEAK */
        out->uncal_dist_mm = i2_tof_algo_physical_align_mm(phys_x10, out->stage_id) - I2_CENTROID_OFFSET_MM;
        if (out->uncal_dist_mm < 0) out->uncal_dist_mm = 0;
    } else {
        phys_x10 = i2_tof_physical_align_x10(out);
        out->uncal_dist_mm = i2_tof_algo_physical_align_mm(phys_x10, out->stage_id);
    }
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

/*
 * 夹具峰尾迹拦截判断函数
 * 
 * 功能: 判断给定的峰位置是否落在夹具峰的尾迹屏蔽区内
 * 
 * 拦截逻辑:
 * - 如果 g_runtime_front_recover_idx < 0 → 无夹具峰，不拦截（返回 0）
 * - 如果 idx < I2_TOF_STAGE2_SEARCH_START → 太靠前，不拦截（返回 0）
 * - 如果 idx <= recover_idx + GUARD → 落在屏蔽区，拦截（返回 1）
 * - 否则 → 不拦截（返回 0）
 * 
 * 防护带 (I2_STAGE2_FRONT_RECOVER_GUARD):
 * - 在 recover_idx 后额外增加几个 bin 的防护带
 * - 防止真目标峰刚好在 recover_idx 附近被误判为杂光
 * - 典型值: 4 bin
 * 
 * 参数:
 *   idx - 待判断的峰位置
 * 
 * 返回: 1=被拦截（在杂光尾迹中），0=未被拦截
 */
static int i2_runtime_front_tail_blocked_idx(int idx)
{
    if (g_runtime_front_recover_idx < 0) return 0;
    if (idx < I2_TOF_STAGE2_SEARCH_START) return 0;
    return idx <= (g_runtime_front_recover_idx + I2_STAGE2_FRONT_RECOVER_GUARD);
}

static int i2_runtime_near_release_idx(int idx)
{
    return i2_runtime_stage2_mode()
        && idx >= I2_TOF_STAGE2_SEARCH_START
        && idx < I2_PK_NEAR_RELEASE_END;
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

static int i2_runtime_cfar_cap_seg(void)
{
    if (g_runtime_freq_raw >= 2800 && g_runtime_freq_raw <= 3200) {
        return 14;
    }
    return 10;
}

/* v8.65 规则1: 按 peak_index 决定最少累加段数 (上限不超过 cfar_cap). */
static int i2_runtime_min_seg_by_peak_idx(int peak_index)
{
    int cap = i2_runtime_cfar_cap_seg();
    int v;
    if (peak_index < I2_PK_MIN_SEG_BY_IDX_T1)      v = I2_PK_MIN_SEG_BY_IDX_S1;
    else if (peak_index < I2_PK_MIN_SEG_BY_IDX_T2) v = I2_PK_MIN_SEG_BY_IDX_S2;
    else if (peak_index < I2_PK_MIN_SEG_BY_IDX_T3) v = I2_PK_MIN_SEG_BY_IDX_S3;
    else if (peak_index < I2_PK_MIN_SEG_BY_IDX_T4) v = I2_PK_MIN_SEG_BY_IDX_S4;
    else v = cap;
    return v > cap ? cap : v;
}

/* v8.65 规则2: top1/top2 复合幅值倍数 (x100). 
 *   选中峰 (top1) 净幅 vs 远端候选 (top2) 净幅, 按位置差 + 最近位置加严. */
static int i2_runtime_required_amp_ratio_x100(int idx_top1, int idx_top2)
{
    int idx_min = idx_top1 < idx_top2 ? idx_top1 : idx_top2;
    int idx_diff = idx_top1 - idx_top2;
    int min_factor;
    int diff_factor;
    if (idx_diff < 0) idx_diff = -idx_diff;
    if (idx_min >= 500)      min_factor = I2_PK_AMP_DOM_MIN_F_500;
    else if (idx_min >= 400) min_factor = I2_PK_AMP_DOM_MIN_F_400;
    else if (idx_min >= 300) min_factor = I2_PK_AMP_DOM_MIN_F_300;
    else if (idx_min >= 200) min_factor = I2_PK_AMP_DOM_MIN_F_200;
    else if (idx_min >= 100) min_factor = I2_PK_AMP_DOM_MIN_F_100;
    else                     min_factor = I2_PK_AMP_DOM_MIN_F_000;
    if (idx_diff >= 400)      diff_factor = I2_PK_AMP_DOM_DIFF_F_400;
    else if (idx_diff >= 200) diff_factor = I2_PK_AMP_DOM_DIFF_F_200;
    else if (idx_diff >= 100) diff_factor = I2_PK_AMP_DOM_DIFF_F_100;
    else                      diff_factor = I2_PK_AMP_DOM_DIFF_F_000;
    return min_factor * diff_factor / 100;
}

/* v8.65: 检查选中峰是否满足按位置加严的幅值倍数门.
 *   返回 1 = 通过 (允许 release); 0 = 不通过 (拒绝 release). */
static int i2_runtime_amp_dominance_ok(const i2_tof_algo_out_t *cur)
{
    int sel_idx, sel_amp;
    int top2_idx = -1;
    int top2_amp = 0;
    int required_x100;
    int i;
    if (cur == NULL) return 1;
    sel_idx = cur->peak_index;
    sel_amp = 0;
    /* 找选中峰对应的 cand 净幅 (按 idx 最近匹配) */
    for (i = 0; i < I2_TOF_MAX_CANDIDATES; ++i) {
        int ci = cur->cand_idx[i];
        int d;
        if (ci <= 0) continue;
        d = ci - sel_idx;
        if (d < 0) d = -d;
        if (d <= 8) {
            if (cur->cand_pk_amp[i] > sel_amp) sel_amp = cur->cand_pk_amp[i];
        }
    }
    if (sel_amp <= 0) return 1; /* 找不到匹配, 不卡 */
    /* 找除选中外幅值最大的另一个候选 (top2) */
    for (i = 0; i < I2_TOF_MAX_CANDIDATES; ++i) {
        int ci = cur->cand_idx[i];
        int a = cur->cand_pk_amp[i];
        int d;
        if (ci <= 0) continue;
        d = ci - sel_idx;
        if (d < 0) d = -d;
        if (d <= 8) continue; /* 跟选中峰是同一个 (含双肩) */
        if (a > top2_amp) {
            top2_amp = a;
            top2_idx = ci;
        }
    }
    if (top2_idx < 0 || top2_amp <= 0) return 1; /* 单峰场景, 放行 */
    required_x100 = i2_runtime_required_amp_ratio_x100(sel_idx, top2_idx);
    /* 选中峰幅值 * 100 >= top2 * required_x100 */
    return (sel_amp * 100) >= (top2_amp * required_x100);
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
#if I2_TOF_ALGO_DISABLE_FILTERS
    (void)mode;
    return I2_FILTER_NONE;
#else
    switch (mode) {
    case I2_FILTER_NONE:
    case I2_FILTER_FIRMWARE:
    case I2_FILTER_FIR3:
    case I2_FILTER_MATCHED:
        return mode;
    default:
        return I2_FILTER_NONE;
    }
#endif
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

/*===========================================================================
 * SECTION C: 运行时上下文与滤波层
 *===========================================================================*/

static const uint16_t *apply_filter_layer(const uint16_t *wav, uint16_t *scratch, int n, int *out_mode, const char **out_note)
{
#if I2_TOF_ALGO_DISABLE_FILTERS
    (void)scratch;
    (void)n;
    if (out_mode) *out_mode = I2_FILTER_NONE;
    if (out_note) *out_note = "raw";
    return wav;
#else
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
#endif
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

static int shared_candidate_noise_mean_tail(const uint16_t *wav, int n)
{
    int i;
    int start = I2_SHARED_NOISE_MEAN_START;
    int end = I2_SHARED_NOISE_MEAN_END;
    int cnt = 0;
    int sum = 0;
    if (wav == NULL || n <= 0) return 0;
    if (start < 0) start = 0;
    if (end >= n) end = n - 1;
    if (start > end) return 0;
    for (i = start; i <= end; ++i) {
        int v;
        v = (int)wav[i];
        sum += v;
        cnt++;
    }
    return cnt > 0 ? (sum + cnt / 2) / cnt : 0;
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
/*===========================================================================
 * SECTION D: 预处理与候选峰检测
 *===========================================================================*/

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
#if I2_TOF_ALGO_DISABLE_NCC
    (void)wav;
    (void)n;
    (void)peak_idx;
    return 0;
#else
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
#endif
}

static int candidate_keep_score(int score, int idx);
static int candidate_coarse_keep_score(int score, int idx, int rough_margin);
static int i2_runtime_front_tail_blocked_idx(int idx);

static void fill_candidate_metrics(const uint16_t *wav, int n, int start, int baseline, int global_noise_med,
                                   i2_candidate_t *cand)
{
    int local_med = global_noise_med;
    int local_mad = 1;
    int local_sigma_x100 = 148;
    int cfar_k_x100 = 450;
    int ref_count;
    int local_thr;
    int local_margin;
    int local_z_x100;
    int width_x100;
    int score;
    if (wav == NULL || cand == NULL || cand->idx <= 0 || cand->idx >= n - 1) return;
#if I2_TOF_ALGO_NO_TRACE_TEXT
    ref_count = estimate_local_cfar_fast(wav, n, start, cand->idx, 6, 24, global_noise_med,
                                         &local_med, &local_mad, &local_sigma_x100);
#else
    ref_count = estimate_local_cfar_mad(wav, n, start, cand->idx, 6, 24, global_noise_med,
                                        &local_med, &local_mad, &local_sigma_x100);
#endif
    local_thr = local_med + (local_sigma_x100 * cfar_k_x100 + 5000) / 10000;
    if (local_thr < local_med + 6) local_thr = local_med + 6;
    if (local_thr < baseline + 6) local_thr = baseline + 6;
    local_margin = cand->val - local_med;
    if (local_margin < 0) local_margin = 0;
    local_z_x100 = (local_margin * 10000) / (local_sigma_x100 > 0 ? local_sigma_x100 : 100);
    width_x100 = estimate_candidate_width_x100(wav, n, cand->idx, baseline, cand->val);
    score = cand->prominence * 8;
    score += local_margin * 3;
    score += local_z_x100 / 2;
    if (cand->val >= local_thr) score += 500;
    else score -= (local_thr - cand->val) * 6;
    if (cand->prominence >= (local_thr - local_med) / 2) score += 250;
    else score -= ((local_thr - local_med) / 2 - cand->prominence) * 6;
    if (width_x100 >= 150 && width_x100 <= 900) score += 300;
    if (width_x100 > 0 && width_x100 < 120) score -= 250;
    if (width_x100 > 1000) score -= 200;
    if (cand->idx > start + 8 && cand->idx < n - 8) score += 50;
    cand->width_x100 = width_x100;
    cand->score = score;
    cand->local_med = local_med;
    cand->local_mad = local_mad;
    cand->local_sigma_x100 = local_sigma_x100;
    cand->local_thr = local_thr;
    cand->local_z_x100 = local_z_x100;
    cand->local_margin = local_margin;
    cand->cfar_k_x100 = cfar_k_x100;
    cand->ref_count = ref_count;
}

static int maybe_add_stage2_edge_candidate(const uint16_t *wav, int n, int start, int baseline, int global_noise_med,
                                           i2_candidate_t *out, int count, int max_count)
{
    int lo;
    int hi;
    int i;
    int best_idx = -1;
    int best_val = 0;
    int right_ref_idx;
    int drop;
    int margin;
    int local_min;
    i2_candidate_t cand;
    if (!i2_runtime_stage2_mode()) return count;
    if (wav == NULL || out == NULL || n <= start + 2 || max_count <= 0) return count;
    if (start <= I2_TOF_CANDIDATE_SCAN_START) return count;
    lo = start - I2_STAGE2_EDGE_CAND_SCAN_BACK;
    hi = start + I2_STAGE2_EDGE_CAND_SCAN_FWD;
    if (lo < I2_TOF_TARGET_MIN_INDEX) lo = I2_TOF_TARGET_MIN_INDEX;
    if (hi >= n - 1) hi = n - 2;
    for (i = lo; i <= hi; ++i) {
        int v = (int)wav[i];
        if (v > best_val) {
            best_val = v;
            best_idx = i;
        }
    }
    if (best_idx < 0) return count;
    margin = best_val - global_noise_med;
    if (margin < I2_STAGE2_EDGE_CAND_MIN_MARGIN) return count;
    if (best_idx < start - 1) return count;
    if (((int)wav[start] * 100) < best_val * I2_STAGE2_EDGE_CAND_EDGE_RATIO_X100) return count;
    if (start + 1 < n
        && ((int)wav[start + 1] * 100) < best_val * (I2_STAGE2_EDGE_CAND_EDGE_RATIO_X100 - 5)) {
        return count;
    }
    right_ref_idx = best_idx + 3;
    if (right_ref_idx >= n) right_ref_idx = n - 1;
    drop = best_val - (int)wav[right_ref_idx];
    if (drop < I2_STAGE2_EDGE_CAND_DROP_MIN) return count;
    if (i2_runtime_front_tail_blocked_idx(start)) return count;
    for (i = 0; i < count; ++i) {
        int d = out[i].idx - best_idx;
        if (d < 0) d = -d;
        if (d <= 1) return count;
    }
    local_min = best_val;
    lo = best_idx - 8;
    hi = best_idx + 8;
    if (lo < start) lo = start;
    if (hi >= n) hi = n - 1;
    for (i = lo; i <= hi; ++i) {
        int sample = (int)wav[i];
        if (sample < local_min) local_min = sample;
    }
    memset(&cand, 0, sizeof(cand));
    cand.idx = start;
    cand.val = (int)wav[start];
    cand.prominence = best_val - local_min;
    if (cand.prominence < drop) cand.prominence = drop;
    if (cand.prominence < 0) cand.prominence = 0;
    fill_candidate_metrics(wav, n, start, baseline, global_noise_med, &cand);
    cand.val = best_val;
    if (cand.local_margin < margin) cand.local_margin = margin;
    if (cand.score < 0) cand.score = 0;
    if (count < max_count) {
        out[count++] = cand;
    } else {
        int worst = 0;
        int keep_score = candidate_coarse_keep_score(cand.score, cand.idx, cand.local_margin);
        for (i = 1; i < max_count; ++i) {
            if (candidate_coarse_keep_score(out[i].score, out[i].idx, out[i].local_margin)
                < candidate_coarse_keep_score(out[worst].score, out[worst].idx, out[worst].local_margin)) worst = i;
        }
        if (keep_score > candidate_coarse_keep_score(out[worst].score, out[worst].idx, out[worst].local_margin)) {
            out[worst] = cand;
        }
    }
    return count;
}

/*
 * 候选峰检测函数 (CFAR/MAD 局部门限)
 * 
 * 功能: 在波形中检测所有可能的候选峰, 使用 CFAR/MAD 局部门限而非全局门限
 * 
 * 参数:
 *   wav - 输入波形数据
 *   n - 波形长度
 *   start - 搜索起始索引
 *   baseline - 基线估计
 *   global_noise_med - 全局噪声中位数
 *   out - 输出候选峰数组
 *   max_count - 最大候选峰数量
 * 
 * 返回: 检测到的候选峰数量
 * 
 * 分阶段位置: 第 5 阶段 - 候选峰检测层
 * 
 * 流程时序:
 *   1. 候选峰检测 (本函数) - 在整个搜索窗口内检测所有候选峰，包括夹具峰
 *   2. 候选峰选择 (select_target_candidate) - 从候选峰中选得分最高的（可能是夹具峰）
 *   3. Gate 判断 - stage2_front_block_risk 判断是否在夹具峰尾迹中，予以拦截
 * 
 * 关键点:
 *   - 本函数不区分夹具峰和真目标峰，所有局部极大值都会被检测为候选
 *   - 夹具峰的过滤在后续 gate 判断阶段通过 stage2_front_block_risk 实现
 *   - 如果夹具峰落在 idx 8~15（出了 3~7 扫描窗），estimate_stage2_front_recover_idx 返回 -1
 *     导致 stage2_front_block_risk=0，夹具峰不会被拦截，直接被选中出结果（欠屏蔽问题）
 */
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

        if (i2_runtime_front_tail_blocked_idx(i)) continue;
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
            int idx = cand.idx;

            if (i2_runtime_front_tail_blocked_idx(idx)) continue;
            fill_candidate_metrics(wav, n, start, baseline, global_noise_med, &cand);
            if (cand.prominence < 3 && cand.local_margin < 3) continue;
            out[write_count++] = cand;
        }
        count = write_count;
    }
    count = maybe_add_stage2_edge_candidate(wav, n, start, baseline, global_noise_med, out, count, max_count);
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

        if (i2_runtime_front_tail_blocked_idx(i)) continue;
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
    count = maybe_add_stage2_edge_candidate(wav, n, start, baseline, global_noise_med, out, count, max_count);
    return count;
#endif
}

static int candidate_selection_score(const i2_candidate_t *cand)
{
    int score;
    if (cand == NULL) return -2147483647;
    if (cand->idx <= 2) return -2147483647;
    if (i2_runtime_front_tail_blocked_idx(cand->idx)) return -2147483647;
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
    if (i2_runtime_front_tail_blocked_idx(idx)) return -2147483647;
    (void)idx;
    return score;
}

static int candidate_coarse_keep_score(int score, int idx, int rough_margin)
{
    if (idx <= 2) return -2147483647;
    if (i2_runtime_front_tail_blocked_idx(idx)) return -2147483647;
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

static void fill_candidate_debug_out(i2_tof_algo_out_t *out, const i2_candidate_t *cands, int count, int shared_noise_ref)
{
    int i;
    int noise_ref;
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
    noise_ref = shared_noise_ref > 0 ? shared_noise_ref : out->noise_med;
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

static int i2_pk_net_peak_height_from_track(const i2_tof_accum_monitor_t *mon, int slot)
{
    if (mon == NULL || slot < 0 || slot >= I2_TOF_TRACK_COUNT) return 0;
    return mon->pk_last_margin[slot] > 0 ? mon->pk_last_margin[slot] : 0;
}

static int i2_pk_net_peak_ratio_x100(const i2_tof_accum_monitor_t *mon, int selected_slot, int other_slot)
{
    int selected_height = i2_pk_net_peak_height_from_track(mon, selected_slot);
    int other_height = i2_pk_net_peak_height_from_track(mon, other_slot);
    if (other_height > 0) return (selected_height * 100) / other_height;
    return selected_height > 0 ? 999 : 0;
}

static int i2_cur_net_peak_height(const i2_tof_algo_out_t *cur)
{
    int h;
    if (cur == NULL) return 0;
    if (cur->selected_candidate >= 0 && cur->selected_candidate < I2_TOF_MAX_CANDIDATES) {
        h = cur->cand_pk_amp[cur->selected_candidate];
        if (h > 0) return h;
    }
    h = cur->peak_val - cur->noise_max;
    return h > 0 ? h : 0;
}

/* --- A16: SPRT 评分权重与阈值 (v8.57 自适应释放评分) --- */
/* v8.57: 自适应 SPRT 释放评分 (OR 旁路).
 * 5 维特征加权 + 按段动态阈值, 训练自 v8.55 cache (1200 trials, 8504 segs).
 * 替代 v8.54/v8.55 的 piecewise relief 思路, 用统一评分 + seg-adaptive 阈值.
 */
#define I2_RELEASE_W1 1  /* f1 空间分离 (amp_ratio - 100%), 0..200 */
#define I2_RELEASE_W2 0  /* f2 z 显著 (z*100 - 300), 0..700 */
#define I2_RELEASE_W3 10   /* f3 跟踪 score 差, 0..30 */
#define I2_RELEASE_W4 16   /* f4 水平分离质量, 0..100 */
#define I2_RELEASE_W5 41  /* f5 时间稳定 (PK1 stability), 0..100 */
/* v8.63: 加 3 维, air vs 真信号在这 3 维上分离最干净 */
#define I2_RELEASE_W6 33   /* f6 cur 帧净幅 (cur_net_height clip 200..600), 0..400 */
#define I2_RELEASE_W7 40   /* f7 PK 槽 valid_tail_count clip 0..14, 0..14 */
#define I2_RELEASE_W8 10   /* f8 seg_count clip 1..14, 0..14 */

/* T_per_seg[seg] (1-indexed), 训练自 air_max+2; 留 margin 防越界 */
static const int I2_SPRT_T_PER_SEG[15] = {
    0,
    72, 73, 75, 76, 89, 98, 96, 101, 101, 99, 92, 96, 101, 101
};

/*
 * SPRT 证据计算函数 (v8.57 自适应释放评分)
 * 
 * 功能: 计算 8 维特征的加权证据得分 (0-100), 用于判断是否应该释放累加结果
 * 
 * 参数:
 *   cur - 当前帧算法输出
 *   mon - 累加监视器状态
 *   selected_slot - 选中的 PK 跟踪槽
 * 
 * 返回: 证据得分 (0-100), 越高越可能是真目标
 * 
 * 特征权重:
 *   f1: 空间分离 (amp_ratio - 100%)
 *   f2: Z 显著 (z*100 - 300)
 *   f3: 跟踪 score 差
 *   f4: 水平分离质量
 *   f5: 时间稳定 (PK1 stability)
 *   f6: 当前帧净幅
 *   f7: PK 槽 valid_tail_count
 *   f8: seg_count
 */
static int i2_sprt_evidence_x100(const i2_tof_algo_out_t *cur,
                                  const i2_tof_accum_monitor_t *mon,
                                  int selected_slot)
{
    int amp1 = 0, amp2_far = 0, amp1_idx = 0;
    int f1, f2, f3, f4, f5, f6, f7, f8;
    int e;
    int i;
    if (cur == NULL) return 0;

    /* 1) 找净幅 top1 + 远端 top2 (合并同峰双肩 idx<=8) */
    for (i = 0; i < I2_TOF_MAX_CANDIDATES; ++i) {
        int a = cur->cand_pk_amp[i];
        int idx = cur->cand_idx[i];
        if (idx <= 0) continue;
        if (a > amp1) {
            amp1 = a;
            amp1_idx = idx;
        }
    }
    for (i = 0; i < I2_TOF_MAX_CANDIDATES; ++i) {
        int a = cur->cand_pk_amp[i];
        int idx = cur->cand_idx[i];
        int d;
        if (idx <= 0 || a >= amp1) continue;
        d = idx - amp1_idx;
        if (d < 0) d = -d;
        if (d <= 8) continue;
        if (a > amp2_far) amp2_far = a;
    }

    /* f1: 空间分离 = (amp1 / amp2_far - 1) * 100, clip [0..200] */
    if (amp2_far > 0) {
        f1 = (amp1 * 100 / amp2_far) - 100;
        if (f1 < 0) f1 = 0;
        if (f1 > 200) f1 = 200;
    } else {
        f1 = 200;  /* 唯一峰, 满分 */
    }

    /* f2: z 显著 = z_x100 - 300, clip [0..700] */
    f2 = cur->z_like_x100 - 300;
    if (f2 < 0) f2 = 0;
    if (f2 > 700) f2 = 700;

    /* f3 / f4 / f5: 从 mon 拿 (cur 没有这些累计字段) */
    if (mon == NULL || selected_slot < 0 || selected_slot >= I2_TOF_TRACK_COUNT) {
        f3 = 0; f4 = 0; f5 = 0; f7 = 0;
    } else {
        int second = 0;
        int s;
        for (s = 0; s < I2_TOF_TRACK_COUNT; ++s) {
            if (s == selected_slot) continue;
            if (mon->pk_peak_idx[s] < I2_TOF_TARGET_MIN_INDEX) continue;
            if (mon->pk_score[s] > second) second = mon->pk_score[s];
        }
        f3 = mon->pk_score[selected_slot] - second;
        if (f3 < 0) f3 = 0;
        if (f3 > 30) f3 = 30;

        f4 = mon->pk_last_horizontal_gap[selected_slot];
        if (f4 < 0) f4 = 0;
        if (f4 > 100) f4 = 100;

        if (mon->seg_count > 0) {
            f5 = mon->pk_valid_hit_count[selected_slot] * 100 / mon->seg_count;
            if (f5 < 0) f5 = 0;
            if (f5 > 100) f5 = 100;
        } else {
            f5 = 0;
        }

        /* v8.63 f7: PK 槽 valid_tail_count, 真目标尾部稳定积累 */
        f7 = mon->pk_valid_tail_count[selected_slot];
        if (f7 < 0) f7 = 0;
        if (f7 > 14) f7 = 14;
    }

    /* v8.63 f6: cur 帧净幅, clip 到 [200, 600] 再减 200 -> 0..400 */
    {
        int net = i2_cur_net_peak_height(cur);
        if (net < 200) f6 = 0;
        else if (net > 600) f6 = 400;
        else f6 = net - 200;
    }

    /* v8.63 f8: seg_count itself (mon 携带), clip [1..14] */
    if (mon != NULL) {
        f8 = mon->seg_count + 1;
        if (f8 < 1) f8 = 1;
        if (f8 > 14) f8 = 14;
    } else {
        f8 = 1;
    }

    /* evidence = sum(w_i * f_i / SCALE_i), 8 维, 全整数 */
    e = (I2_RELEASE_W1 * f1) / 200
      + (I2_RELEASE_W2 * f2) / 700
      + (I2_RELEASE_W3 * f3) / 30
      + (I2_RELEASE_W4 * f4) / 100
      + (I2_RELEASE_W5 * f5) / 100
      + (I2_RELEASE_W6 * f6) / 400
      + (I2_RELEASE_W7 * f7) / 14
      + (I2_RELEASE_W8 * f8) / 14;
    if (e < 0) e = 0;
    if (e > 100) e = 100;
    return e;
}

/* 综合: 评分 >= T_per_seg(seg) 视为可释放 */
static int i2_sprt_release_ok(const i2_tof_algo_out_t *cur,
                              const i2_tof_accum_monitor_t *mon,
                              int selected_slot,
                              int seg_count)
{
    int T;
    int evidence;
    if (seg_count <= 0 || seg_count > 14) return 0;
    T = I2_SPRT_T_PER_SEG[seg_count];
    evidence = i2_sprt_evidence_x100(cur, mon, selected_slot);
    return evidence >= T;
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

/*===========================================================================
 * SECTION E: 峰评分、PK跟踪与释放判定
 *===========================================================================*/

/*
 * PK 跟踪评分函数
 * 
 * 功能: 计算单个峰跟踪槽的综合评分, 用于判断峰的稳定性和质量
 * 
 * 参数:
 *   age - 跟踪槽年龄 (总段数)
 *   hits - 命中次数
 *   tail - 尾迹计数
 *   first_margin - 首次幅值
 *   last_margin - 最近幅值
 *   positive_growth - 正增长次数
 *   delta_sum - 增量总和
 *   delta_diff_sum - 增量差分总和
 *   peak_min - 峰值最小值
 *   peak_max - 峰值最大值
 *   z_x100 - Z 分数 (x100)
 *   width_x100 - 脉宽 (x100)
 *   prominence - 突起度
 *   quality_sum - 质量总和
 * 
 * 返回: 综合评分 (0-100)
 */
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
    if (i2_runtime_front_tail_blocked_idx(cur->cand_idx[ci])) return 0;
    amp = cur->cand_pk_amp[ci] > 0 ? cur->cand_pk_amp[ci] : 0;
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
    if (i2_runtime_front_tail_blocked_idx(cur->cand_idx[ci])) return 0;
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
static int i2_runtime_air_safe_ratio_floor_x100(int seg_count);
static int i2_runtime_3k_release_evidence_ok(const i2_tof_accum_monitor_t *mon,
                                             int slot,
                                             int score_gap,
                                             int margin_ratio_x100);

static int pk_top4_horizontal_winner_ok(int margin_ratio_x100, int score_gap)
{
    if (margin_ratio_x100 > 0
        && margin_ratio_x100 < I2_PK_TOP4_AMBIG_MARGIN_RATIO_X100
        && score_gap < I2_PK_TOP4_AMBIG_SCORE_GAP_MIN) {
        return 0;
    }
    return 1;
}

static int pk_runtime_release_evidence_ok(const i2_tof_accum_monitor_t *mon,
                                          int slot,
                                          int score_gap,
                                          int margin_ratio_x100)
{
    int strong_horizontal;
    int stable_horizontal;
    int far_rear_risk;
    int hit_rate_x100;
    if (!i2_runtime_stage2_mode()) return 1;
    if (mon == NULL || slot < 0 || slot >= I2_TOF_TRACK_COUNT) return 0;
    if (mon->pk_peak_idx[slot] < I2_PK_TOP4_RELEASE_REAR_MIN_INDEX) return 0;
    if (margin_ratio_x100 < i2_runtime_air_safe_ratio_floor_x100(mon->seg_count + 1)) return 0;

    hit_rate_x100 = (mon->seg_count + 1) > 0
                  ? (mon->pk_hit_count[slot] * 100) / (mon->seg_count + 1)
                  : 0;
    far_rear_risk = mon->pk_peak_idx[slot] >= I2_PK_RUNTIME_FAR_REAR_IDX_MIN;

    /* !!! 判断关键点: strong_horizontal - 强光水平间隔判断 !!! */
    strong_horizontal = mon->pk_last_horizontal_gap[slot] >= I2_PK_RUNTIME_SUN_STRONG_HGAP_MIN
                     && margin_ratio_x100 >= I2_PK_RUNTIME_SUN_STRONG_RATIO_X100_MIN
                     && mon->pk_last_z_x100[slot] >= I2_PK_RUNTIME_SUN_STRONG_Z_X100_MIN
                     && mon->pk_valid_tail_count[slot] >= I2_PK_RUNTIME_SUN_STRONG_VTAIL_MIN;

    /* !!! 判断关键点: stable_horizontal - 稳定水平间隔判断 !!! */
    stable_horizontal = mon->pk_last_horizontal_gap[slot] >= I2_PK_RUNTIME_SUN_HGAP_MIN
                     && margin_ratio_x100 >= I2_PK_RUNTIME_SUN_RATIO_X100_MIN
                     && mon->pk_last_z_x100[slot] >= I2_PK_RUNTIME_SUN_Z_X100_MIN
                     && mon->pk_last_prominence[slot] >= I2_PK_RUNTIME_SUN_PROM_MIN
                     && mon->pk_valid_tail_count[slot] >= I2_PK_RUNTIME_SUN_VTAIL_MIN
                     && mon->pk_hit_count[slot] >= I2_PK_RUNTIME_SUN_HIT_MIN
                     && hit_rate_x100 >= I2_PK_RUNTIME_SUN_HIT_RATE_X100_MIN;

    if (far_rear_risk) {
        strong_horizontal = strong_horizontal
                         && mon->pk_last_horizontal_gap[slot] >= I2_PK_RUNTIME_FAR_REAR_HGAP_MIN
                         && margin_ratio_x100 >= I2_PK_RUNTIME_FAR_REAR_RATIO_X100_MIN
                         && mon->pk_last_z_x100[slot] >= I2_PK_RUNTIME_FAR_REAR_Z_X100_MIN
                         && hit_rate_x100 >= I2_PK_RUNTIME_FAR_REAR_HIT_RATE_X100_MIN;
        stable_horizontal = stable_horizontal
                          && mon->pk_last_horizontal_gap[slot] >= I2_PK_RUNTIME_FAR_REAR_HGAP_MIN
                          && margin_ratio_x100 >= I2_PK_RUNTIME_FAR_REAR_RATIO_X100_MIN
                          && mon->pk_last_z_x100[slot] >= I2_PK_RUNTIME_FAR_REAR_Z_X100_MIN
                          && hit_rate_x100 >= I2_PK_RUNTIME_FAR_REAR_HIT_RATE_X100_MIN;
    }

    return (score_gap >= I2_PK_TOP4_RELEASE_TRACK_GAP_MIN)
        && (strong_horizontal || stable_horizontal);
}

static int pk_runtime_current_selected_release_ok(const i2_tof_accum_monitor_t *mon,
                                                  const i2_tof_algo_out_t *cur,
                                                  int seg_count)
{
    int s;
    int selected_slot = -1;
    int best_d = 999999;
    int best_other_score = 0;
    int best_other_margin = 0;
    int score_gap;
    int margin_ratio_x100;
    int cur_net_height;
    if (mon == NULL || cur == NULL) return 0;
    if (seg_count < i2_runtime_current_release_min_seg()) return 0;
    if (cur->peak_index < I2_PK_RUNTIME_CURRENT_RELEASE_REAR_MIN_INDEX) return 0;
    cur_net_height = i2_cur_net_peak_height(cur);
    if (cur_net_height < I2_PK_RUNTIME_CURRENT_RELEASE_MARGIN_MIN) return 0;
    if (cur->z_like_x100 < I2_PK_RUNTIME_CURRENT_RELEASE_Z_X100_MIN) return 0;

    for (s = 0; s < I2_TOF_TRACK_COUNT; ++s) {
        int d;
        if (mon->pk_peak_idx[s] < I2_PK_RUNTIME_CURRENT_RELEASE_REAR_MIN_INDEX) continue;
        d = cur->peak_index - mon->pk_peak_idx[s];
        if (d < 0) d = -d;
        if (d <= i2_pk_track_match_bin() && d < best_d) {
            selected_slot = s;
            best_d = d;
        }
    }
    if (selected_slot < 0) return 0;

    for (s = 0; s < I2_TOF_TRACK_COUNT; ++s) {
        if (s == selected_slot || mon->pk_peak_idx[s] < I2_TOF_TARGET_MIN_INDEX) continue;
        if (mon->pk_score[s] > best_other_score) best_other_score = mon->pk_score[s];
        if (mon->pk_last_margin[s] > best_other_margin) best_other_margin = mon->pk_last_margin[s];
    }

    score_gap = mon->pk_score[selected_slot] - best_other_score;
    if (score_gap < 0) score_gap = 0;
    margin_ratio_x100 = best_other_margin > 0
                      ? (i2_pk_net_peak_height_from_track(mon, selected_slot) * 100) / best_other_margin
                      : (i2_pk_net_peak_height_from_track(mon, selected_slot) > 0 ? 999 : 0);
    return pk_runtime_release_evidence_ok(mon, selected_slot, score_gap, margin_ratio_x100)
        && i2_runtime_3k_release_evidence_ok(mon, selected_slot, score_gap, margin_ratio_x100);
}

static int pk_runtime_mature_selected_release_ok(const i2_tof_accum_monitor_t *mon,
                                                 const i2_tof_algo_out_t *cur,
                                                 int seg_count)
{
    int s;
    int cur_net_height;
    if (mon == NULL || cur == NULL) return 0;
    if (seg_count < i2_runtime_current_release_min_seg()) return 0;
    if (cur->peak_index < I2_PK_RUNTIME_MATURE_RELEASE_REAR_MIN_INDEX) return 0;
    cur_net_height = i2_cur_net_peak_height(cur);
    if (cur_net_height < I2_PK_RUNTIME_MATURE_RELEASE_MARGIN_MIN) return 0;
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
        if (i2_runtime_stage2_mode()) {
            int j;
            int score_gap = 999;
            int margin_ratio_x100 = i2_pk_net_peak_height_from_track(mon, s) > 0 ? 999 : 0;
            for (j = 0; j < I2_TOF_TRACK_COUNT; ++j) {
                if (j == s || mon->pk_peak_idx[j] < I2_TOF_TARGET_MIN_INDEX) continue;
                if (mon->pk_score[j] > 0) {
                    int gap = mon->pk_score[s] - mon->pk_score[j];
                    if (gap < 0) gap = 0;
                    if (gap < score_gap) score_gap = gap;
                }
                if (i2_pk_net_peak_height_from_track(mon, j) > 0) {
                    int ratio = i2_pk_net_peak_ratio_x100(mon, s, j);
                    if (ratio < margin_ratio_x100) margin_ratio_x100 = ratio;
                }
            }
            if (!pk_runtime_release_evidence_ok(mon, s, score_gap, margin_ratio_x100)) {
                continue;
            }
            if (!i2_runtime_3k_release_evidence_ok(mon, s, score_gap, margin_ratio_x100)) continue;
        }
        return 1;
    }
    return 0;
}

static int pk_runtime_tail_cfar_required_ratio_x100(const i2_tof_accum_monitor_t *mon,
                                                    int slot,
                                                    int score_gap,
                                                    int hit_rate_x100)
{
    int req = I2_PK_RUNTIME_TAIL_CFAR_BASE_RATIO_X100;
    if (mon == NULL || slot < 0 || slot >= I2_TOF_TRACK_COUNT) return 999;
    if (mon->pk_last_z_x100[slot] < I2_PK_RUNTIME_TAIL_CFAR_Z_SOFT_X100) {
        req += I2_PK_RUNTIME_TAIL_CFAR_Z_PENALTY;
    }
    if (mon->pk_last_horizontal_gap[slot] < I2_PK_RUNTIME_TAIL_CFAR_HGAP_SOFT) {
        req += I2_PK_RUNTIME_TAIL_CFAR_HGAP_PENALTY;
    }
    if (hit_rate_x100 < I2_PK_RUNTIME_TAIL_CFAR_HIT_RATE_SOFT) {
        req += I2_PK_RUNTIME_TAIL_CFAR_HIT_RATE_PENALTY;
    }
    if (score_gap < I2_PK_RUNTIME_TAIL_CFAR_SCORE_GAP_SOFT) {
        req += I2_PK_RUNTIME_TAIL_CFAR_SCORE_GAP_PENALTY;
    }
    if (mon->pk_peak_idx[slot] >= I2_PK_RUNTIME_TAIL_CFAR_FAR_REAR_IDX_MIN) {
        req += I2_PK_RUNTIME_TAIL_CFAR_FAR_REAR_PENALTY;
    }
    return req;
}

static int pk_runtime_tail_cfar_direct_ratio_x100(int seg_count)
{
    int cap = i2_runtime_cfar_cap_seg();
    int missing;
    int req = I2_PK_RUNTIME_TAIL_CFAR_DIRECT_BASE_RATIO_X100;
    if (seg_count <= 0) seg_count = 1;
    missing = cap - seg_count;
    if (missing > 0) {
        req += missing * I2_PK_RUNTIME_TAIL_CFAR_DIRECT_RATIO_STEP_X100;
    }
    if (req > I2_PK_RUNTIME_TAIL_CFAR_DIRECT_MAX_RATIO_X100) {
        req = I2_PK_RUNTIME_TAIL_CFAR_DIRECT_MAX_RATIO_X100;
    }
    return req;
}

static int i2_runtime_air_safe_ratio_floor_x100(int seg_count)
{
    int cap = i2_runtime_cfar_cap_seg();
    int missing;
    int span = I2_PK_RUNTIME_AIR_SAFE_RATIO_MAX_X100 - I2_PK_RUNTIME_AIR_SAFE_RATIO_MIN_X100;
    int req = I2_PK_RUNTIME_AIR_SAFE_RATIO_MIN_X100;
    if (seg_count <= 0) seg_count = 1;
    if (cap <= 1 || seg_count >= cap) {
        return req;
    }
    missing = cap - seg_count;
    req += (span * missing + (cap - 2) / 2) / (cap - 1);
    return req;
}

static int pk_runtime_tail_cfar_selected_release_ok(const i2_tof_accum_monitor_t *mon,
                                                    const i2_tof_algo_out_t *cur,
                                                    int seg_count)
{
    int s;
    int selected_slot = -1;
    int best_d = 999999;
    int best_selected_score = -1;
    int best_other_score = 0;
    int ratio_other_slot = -1;
    int score_gap;
    int margin_ratio_x100;
    int hit_rate_x100;
    int required_ratio_x100;
    int normal_shape_ok;
    int strong_margin_shape_ok;
    int mature_shape_ok;
    int direct_evidence_ok;
    int cur_net_height;
    if (mon == NULL || cur == NULL) return 0;
    if (!i2_runtime_stage2_mode()) return 0;
    if (seg_count <= 0) seg_count = 1;
    if (cur->stage_id < 2) return 0;
    if (cur->peak_index < I2_PK_RUNTIME_TAIL_CFAR_REAR_MIN_INDEX) return 0;
    /* v8.63 stack: cap-stage 硬门 */
    if (seg_count >= I2_PK_LATE_STAGE_SEG_MIN
        && i2_cur_net_peak_height(cur) < I2_PK_LATE_STAGE_HARD_MARGIN_MIN) return 0;
    if (seg_count == I2_PK_CAP10_STAGE_SEG
        && (i2_cur_net_peak_height(cur) < I2_PK_CAP10_HARD_MARGIN_MIN
            || cur->z_like_x100 < I2_PK_CAP10_HARD_Z_X100_MIN)) return 0;

    for (s = 0; s < I2_TOF_TRACK_COUNT; ++s) {
        int d;
        if (mon->pk_peak_idx[s] < I2_PK_RUNTIME_TAIL_CFAR_REAR_MIN_INDEX) continue;
        d = cur->peak_index - mon->pk_peak_idx[s];
        if (d < 0) d = -d;
        if (d <= i2_pk_track_match_bin()
            && (mon->pk_score[s] > best_selected_score
                || (mon->pk_score[s] == best_selected_score && d < best_d))) {
            selected_slot = s;
            best_selected_score = mon->pk_score[s];
            best_d = d;
        }
    }
    if (selected_slot < 0) return 0;
    cur_net_height = i2_cur_net_peak_height(cur);

    for (s = 0; s < I2_TOF_TRACK_COUNT; ++s) {
        if (s == selected_slot || mon->pk_peak_idx[s] < I2_TOF_TARGET_MIN_INDEX) continue;
        if (mon->pk_score[s] > best_other_score) best_other_score = mon->pk_score[s];
    }
    score_gap = mon->pk_score[selected_slot] - best_other_score;
    if (score_gap < 0) score_gap = 0;
    if (mon->pk_second_slot >= 0
        && mon->pk_second_slot != selected_slot
        && mon->pk_peak_idx[mon->pk_second_slot] >= I2_TOF_TARGET_MIN_INDEX) {
        ratio_other_slot = mon->pk_second_slot;
    } else if (mon->pk_best_slot >= 0
               && mon->pk_best_slot != selected_slot
               && mon->pk_peak_idx[mon->pk_best_slot] >= I2_TOF_TARGET_MIN_INDEX) {
        ratio_other_slot = mon->pk_best_slot;
    }
    margin_ratio_x100 = ratio_other_slot >= 0
                      ? i2_pk_net_peak_ratio_x100(mon, selected_slot, ratio_other_slot)
                      : (i2_pk_net_peak_height_from_track(mon, selected_slot) > 0 ? 999 : 0);
    hit_rate_x100 = (mon->pk_hit_count[selected_slot] * 100) / seg_count;
    if (hit_rate_x100 < I2_PK_RUNTIME_TAIL_CFAR_HIT_RATE_MIN) return 0;
    /* v8.53 pre-gate: PK 跟踪槽必须有足够的"有效命中段数",
     * 158/175 air FP 在 stop_step 时 valid_hit_count=3, 真目标 99% 在 4+. */
    if (mon->pk_valid_hit_count[selected_slot] < I2_PK_RUNTIME_TAIL_CFAR_VALID_HIT_MIN) return 0;
    if (margin_ratio_x100 < i2_runtime_air_safe_ratio_floor_x100(seg_count)) {
        /* v8.54 mature track relief: vh>=11 长时间稳定时, 放宽 ramp 严格阈值. */
        int relief_ok = (mon->pk_valid_hit_count[selected_slot] >= I2_PK_RUNTIME_TAIL_CFAR_MATURE_VH_MIN
                         && margin_ratio_x100 >= I2_PK_RUNTIME_TAIL_CFAR_MATURE_RATIO_MIN_X100
                         && cur->z_like_x100 >= I2_PK_RUNTIME_TAIL_CFAR_MATURE_Z_MIN_X100);
        /* v8.55 mid-mature relief: vh>=8 + 更高 z 补偿. */
        if (!relief_ok) {
            relief_ok = (mon->pk_valid_hit_count[selected_slot] >= I2_PK_RUNTIME_TAIL_CFAR_MID_VH_MIN
                         && margin_ratio_x100 >= I2_PK_RUNTIME_TAIL_CFAR_MID_RATIO_MIN_X100
                         && cur->z_like_x100 >= I2_PK_RUNTIME_TAIL_CFAR_MID_Z_MIN_X100);
        }
        if (!relief_ok) return 0;
    }

    direct_evidence_ok = cur_net_height >= I2_PK_RUNTIME_TAIL_CFAR_DIRECT_MARGIN_MIN
                      && mon->pk_last_margin[selected_slot] >= I2_PK_RUNTIME_TAIL_CFAR_DIRECT_MARGIN_MIN
                      && cur->z_like_x100 >= I2_PK_RUNTIME_TAIL_CFAR_DIRECT_Z_X100_MIN
                      && mon->pk_last_z_x100[selected_slot] >= I2_PK_RUNTIME_TAIL_CFAR_DIRECT_Z_X100_MIN
                      && mon->pk_valid_tail_count[selected_slot] >= I2_PK_RUNTIME_TAIL_CFAR_DIRECT_VALID_TAIL_MIN
                      && mon->pk_hit_count[selected_slot] >= I2_PK_RUNTIME_TAIL_CFAR_DIRECT_HIT_MIN
                      && mon->pk_last_horizontal_gap[selected_slot] >= I2_PK_RUNTIME_TAIL_CFAR_DIRECT_HGAP_MIN
                      && mon->pk_score[selected_slot] >= I2_PK_RUNTIME_TAIL_CFAR_DIRECT_SCORE_MIN
                      && margin_ratio_x100 >= pk_runtime_tail_cfar_direct_ratio_x100(seg_count);
    if (direct_evidence_ok) return 1;

    normal_shape_ok = mon->pk_last_horizontal_gap[selected_slot] >= I2_PK_RUNTIME_TAIL_CFAR_HGAP_MIN
                   && mon->pk_valid_tail_count[selected_slot] >= I2_PK_RUNTIME_TAIL_CFAR_VALID_TAIL_MIN
                   && cur_net_height >= I2_PK_RUNTIME_TAIL_CFAR_MARGIN_MIN
                   && cur->z_like_x100 >= I2_PK_RUNTIME_TAIL_CFAR_Z_X100_MIN;
    strong_margin_shape_ok = mon->pk_last_horizontal_gap[selected_slot] >= I2_PK_RUNTIME_TAIL_CFAR_STRONG_MARGIN_HGAP_MIN
                          && mon->pk_valid_tail_count[selected_slot] >= I2_PK_RUNTIME_TAIL_CFAR_VALID_TAIL_MIN
                          && cur_net_height >= I2_PK_RUNTIME_TAIL_CFAR_STRONG_MARGIN_MIN
                          && cur->z_like_x100 >= I2_PK_RUNTIME_TAIL_CFAR_Z_X100_MIN;
    mature_shape_ok = mon->pk_last_horizontal_gap[selected_slot] >= I2_PK_RUNTIME_TAIL_CFAR_MATURE_HGAP_MIN
                   && mon->pk_valid_tail_count[selected_slot] >= I2_PK_RUNTIME_TAIL_CFAR_MATURE_VALID_TAIL_MIN
                   && cur_net_height >= I2_PK_RUNTIME_TAIL_CFAR_MATURE_MARGIN_MIN
                   && cur->z_like_x100 >= I2_PK_RUNTIME_TAIL_CFAR_MATURE_Z_X100_MIN;
    if (!normal_shape_ok && !strong_margin_shape_ok && !mature_shape_ok) return 0;
    if (mon->pk_last_prominence[selected_slot] < I2_PK_RUNTIME_TAIL_CFAR_PROMINENCE_MIN) return 0;
    if (mon->pk_score[selected_slot] < I2_PK_RUNTIME_TAIL_CFAR_SCORE_MIN) return 0;

    required_ratio_x100 = pk_runtime_tail_cfar_required_ratio_x100(mon,
                                                                   selected_slot,
                                                                   score_gap,
                                                                   hit_rate_x100);
    if (mature_shape_ok) {
        required_ratio_x100 -= I2_PK_RUNTIME_TAIL_CFAR_MATURE_RATIO_RELIEF;
        if (required_ratio_x100 < 0) required_ratio_x100 = 0;
    }
    return margin_ratio_x100 >= required_ratio_x100;
}

/*
 * 夹具峰（杂光）结束位置估计函数
 * 
 * 功能: 在 Stage2 模式下检测夹具/反射杯等近端杂光峰的结束位置，用于屏蔽杂光干扰
 * 
 * 背景:
 * - 夹具/反射杯等杂光会在波形近端 (idx 3~7) 产生强峰
 * - 如果不屏蔽，候选峰检测会选中杂光峰，导致近距误测
 * - 需要估计杂光结束位置，之后的所有峰被判定为"在杂光尾迹中"，予以拦截
 * 
 * S2 delay 的影响:
 * - MCU 通过 FPGA delay=I2_STAGE2_DELAY_BINS(8) 跳过前 8 bin
 * - 物理位置 idx 0~7 的杂光已被 FPGA 跳过，不在波形中
 * - 算法看到的 idx 0 对应物理 bin 8
 * - 因此夹具峰扫描窗口 (3~7) 在 delay=8 后不再有效
 * - 但如果 delay=0 或夹具峰偏移到 idx 8~15，仍需要检测
 * 
 * 扫描策略 (两步):
 * 1. 第一步: 在 idx 3~7 范围内找最大值作为夹具峰 (peak_idx)
 * 2. 第二步: 从 peak_idx+1 扫描到 scan_end(120)，找杂光结束位置 (recover_idx)
 * 
 * 杂光结束判断 (当前实现 - 条件A):
 * - 波形下降到 recover_thr (baseline + 6σ) 以下连续 4 点 → 认为已降到底噪
 * - 此时返回第一个连续点的位置作为 recover_idx
 * 
 * 失败模式 - 过屏蔽 (已确认):
 * - 场景: 夹具峰与真目标峰低端相连，谷底未降到底噪
 * - 结果: 条件A 永远不满足，recover_idx 被推到 scan_end(120)
 * - 后果: 真目标峰 (idx 30~60) 落入屏蔽区，被误判为杂光拦截
 * 
 * 失败模式 - 欠屏蔽 (边界推测):
 * - 场景: 夹具峰落在 idx 8~15 (出了 3~7 扫描窗)
 * - 结果: peak_idx=-1，函数直接返回 -1，g_runtime_front_recover_idx=-1
 * - 后果: 没有任何屏蔽，杂光峰被选中出近读数
 * 
 * 参数:
 *   wav - 输入波形
 *   n - 波形长度
 *   baseline - 基线估计
 *   noise_sigma_x100 - 噪声标准差 (x100)
 *   out_peak_idx - 输出夹具峰位置
 *   out_peak_margin - 输出夹具峰幅值
 * 
 * 返回: 杂光结束位置 (recover_idx)，-1 表示无杂光或检测失败
 */
static int estimate_stage2_front_recover_idx(const uint16_t *wav, int n, int baseline, int noise_sigma_x100,
                                             int *out_peak_idx, int *out_peak_margin)
{
    /* S2 delay 补偿: FPGA delay=8 跳过了物理 bin 0~7,
     * 算法看到的 idx 0 对应物理 bin 8, 夹具峰 (物理 3~7) 已不在波形中。
     * 如果 delay>=8, 扫描窗口 3~7 无意义, 直接返回 -1 (无夹具峰)。
     * 如果 delay<8, 保留原扫描逻辑。 */
    int start = I2_STAGE2_FRONT_PEAK_SCAN_START;
    int end = I2_STAGE2_FRONT_PEAK_SCAN_END;
    int scan_end = I2_STAGE2_FRONT_RECOVER_SCAN_END;
    int peak_idx = -1;
    int peak_val = 0;
    int peak_margin;
    int recover_thr;
    int consec = 0;
    int i;

    if (out_peak_idx) *out_peak_idx = -1;
    if (out_peak_margin) *out_peak_margin = 0;
    if (!i2_runtime_stage2_mode() || wav == NULL || n <= start + 2) return -1;
    /* S2 delay 跳过了前 I2_STAGE2_DELAY_BINS 个 bin, 夹具峰已不在波形中 */
    if (I2_STAGE2_DELAY_BINS > end) return -1;
    if (end >= n) end = n - 2;
    if (scan_end >= n) scan_end = n - 2;

    for (i = start; i <= end; ++i) {
        int v = (int)wav[i];
        if (v > peak_val) {
            peak_val = v;
            peak_idx = i;
        }
    }
    if (peak_idx < 0) return -1;
    peak_margin = peak_val - baseline;
    if (peak_margin < 0) peak_margin = 0;
    if (out_peak_idx) *out_peak_idx = peak_idx;
    if (out_peak_margin) *out_peak_margin = peak_margin;
    if (peak_margin < I2_STAGE2_FRONT_RECOVER_MARGIN_MIN
        && peak_val < I2_STAGE2_FRONT_RECOVER_PEAK_MIN) {
        return -1;
    }

    recover_thr = baseline + (noise_sigma_x100 * 6 + 99) / 100;
    if (recover_thr < baseline + I2_STAGE2_FRONT_RECOVER_THR_MIN) {
        recover_thr = baseline + I2_STAGE2_FRONT_RECOVER_THR_MIN;
    }
    for (i = peak_idx + 1; i <= scan_end; ++i) {
        if ((int)wav[i] <= recover_thr) {
            consec++;
            if (consec >= I2_STAGE2_FRONT_RECOVER_CONSEC) {
                return i - I2_STAGE2_FRONT_RECOVER_CONSEC + 1;
            }
        } else {
            consec = 0;
        }
    }
    return scan_end;
}

static int i2_runtime_3k_release_evidence_ok(const i2_tof_accum_monitor_t *mon,
                                             int slot,
                                             int score_gap,
                                             int margin_ratio_x100)
{
    int clear_horizontal;
    int stable_track;
    int far_rear_peak;
    int seg_count;
    int hit_rate_x100;
    if (g_runtime_freq_raw < 2800 || g_runtime_freq_raw > 3200) return 1;
    if (mon == NULL || slot < 0 || slot >= I2_TOF_TRACK_COUNT) return 0;

    far_rear_peak = mon->pk_peak_idx[slot] >= I2_PK_3K_FAR_REAR_IDX_MIN;
    seg_count = mon->seg_count + 1;
    if (seg_count <= 0) seg_count = 1;
    hit_rate_x100 = (mon->pk_hit_count[slot] * 100) / seg_count;
    clear_horizontal = mon->pk_last_horizontal_gap[slot] >= I2_PK_3K_RELEASE_CLEAR_HORIZONTAL_MIN
                    && score_gap >= I2_PK_3K_RELEASE_CLEAR_SCORE_GAP_MIN
                    && margin_ratio_x100 >= I2_PK_3K_RELEASE_CLEAR_MARGIN_RATIO_X100
                    && hit_rate_x100 >= I2_PK_3K_RELEASE_CLEAR_HIT_RATE_MIN
                    && !far_rear_peak;
    stable_track = mon->pk_score[slot] >= I2_PK_3K_RELEASE_TRACK_SCORE_MIN
                && mon->pk_hit_count[slot] >= I2_PK_3K_RELEASE_STABLE_HIT_MIN
                && mon->pk_tail_count[slot] >= I2_PK_3K_RELEASE_STABLE_TAIL_MIN
                && mon->pk_valid_tail_count[slot] >= I2_PK_3K_RELEASE_STABLE_VALID_TAIL_MIN
                && mon->pk_last_horizontal_gap[slot] >= I2_PK_3K_RELEASE_STABLE_HORIZONTAL_MIN
                && score_gap >= I2_PK_3K_RELEASE_STABLE_SCORE_GAP_MIN
                && margin_ratio_x100 >= I2_PK_3K_RELEASE_STABLE_MARGIN_RATIO_X100
                && (!far_rear_peak || mon->pk_last_z_x100[slot] >= I2_PK_3K_FAR_REAR_STABLE_Z_X100_MIN);
    return clear_horizontal || stable_track;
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
    int selected_slot = -1;
    int best_other_margin = 0;
    int clear_current;
    int cur_net_height;
    if (mon == NULL || cur == NULL) return 0;
    if (seg_count < i2_runtime_backed_release_min_seg()) return 0;
    if (cur->peak_index < I2_PK_RUNTIME_BACKED_RELEASE_REAR_MIN_INDEX) return 0;
    cur_net_height = i2_cur_net_peak_height(cur);
    if (cur_net_height < I2_PK_RUNTIME_BACKED_RELEASE_MARGIN_MIN) return 0;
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
                selected_slot = s;
            }
        } else if (mon->pk_score[s] > best_other_score) {
            best_other_score = mon->pk_score[s];
            if (mon->pk_last_margin[s] > best_other_margin) best_other_margin = mon->pk_last_margin[s];
        } else if (mon->pk_last_margin[s] > best_other_margin) {
            best_other_margin = mon->pk_last_margin[s];
        }
    }

    clear_current = cur_net_height >= I2_PK_RUNTIME_BACKED_RELEASE_CLEAR_MARGIN_MIN
                 && cur->z_like_x100 >= I2_PK_RUNTIME_BACKED_RELEASE_CLEAR_Z_X100_MIN
                 && selected_horizontal >= I2_PK_RUNTIME_BACKED_RELEASE_CLEAR_HORIZONTAL_MIN;
    if (selected_margin < cur_net_height) selected_margin = cur_net_height;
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
    {
        int score_gap = selected_score - best_other_score;
        int margin_ratio_x100 = best_other_margin > 0 ? (selected_margin * 100) / best_other_margin
                                                      : (selected_margin > 0 ? 999 : 0);
        if (score_gap < 0) score_gap = 0;
        if (!pk_runtime_release_evidence_ok(mon, selected_slot, score_gap, margin_ratio_x100)) return 0;
    }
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
    sel_amp = cur->cand_pk_amp[ci] > 0 ? cur->cand_pk_amp[ci] : 0;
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
        amp = cur->cand_pk_amp[cj] > 0 ? cur->cand_pk_amp[cj] : 0;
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
                && i2_cur_net_peak_height(cur) >= 100))) {
        selected_valid_idx = cur->peak_index;
    }
    for (ci = 0; ci < cur->candidate_count && ci < I2_TOF_MAX_CANDIDATES; ++ci) {
        int idx = cur->cand_idx[ci];
        int raw = cur->cand_score[ci];
        int amp = top4_runtime_mode
                ? (cur->cand_pk_amp[ci] > 0 ? cur->cand_pk_amp[ci] : 0)
                : (cur->cand_pk_amp[ci] > 0 ? cur->cand_pk_amp[ci] : cur->cand_margin[ci]);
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
        int margin = top4_runtime_mode
                   ? (cur->cand_pk_amp[ci] > 0 ? cur->cand_pk_amp[ci] : 0)
                   : (cur->cand_pk_amp[ci] > 0 ? cur->cand_pk_amp[ci] : cur->cand_margin[ci]);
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
            if (!valid_hit && horizontal_gap >= 70 && margin >= 200 && z >= 420) {
                valid_hit = 1;
            }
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
    if (i2_runtime_front_tail_blocked_idx(cand->idx)) return -2147483647;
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

/*
 * 候选峰选择函数
 * 
 * 功能: 从候选峰数组中选择得分最高的峰作为目标峰
 * 
 * 分阶段位置: 第 5 阶段 - 候选峰检测层（选择子阶段）
 * 
 * 流程时序:
 *   1. 候选峰检测 (detect_peak_candidates) - 检测所有候选峰，包括夹具峰
 *   2. 候选峰选择 (本函数) - 从候选峰中选得分最高的（可能是夹具峰）
 *   3. Gate 判断 - stage2_front_block_risk 判断是否在夹具峰尾迹中，予以拦截
 * 
 * 评分逻辑:
 *   - Stage2 模式: 使用 candidate_runtime_selection_score（含夹具峰尾迹惩罚）
 *   - 非 Stage2 模式: 使用 candidate_selection_score（常规评分）
 *   - candidate_runtime_selection_score 内部调用 i2_runtime_front_tail_blocked_idx
 *     对落在夹具峰尾迹中的候选峰给予 -2147483647 极低分数（相当于在候选选择阶段就拦截）
 * 
 * 关键点:
 *   - Stage2 模式下，夹具峰在候选选择阶段就会被 i2_runtime_front_tail_blocked_idx 拦截
 *   - 但如果夹具峰落在 idx 8~15（出了 3~7 扫描窗），estimate_stage2_front_recover_idx 返回 -1
 *     导致 i2_runtime_front_tail_blocked_idx 返回 0，夹具峰不会被拦截
 *   - 非 Stage2 模式下，夹具峰可能被选中，然后在 gate 判断阶段被拦截
 * 
 * 参数:
 *   cands - 候选峰数组
 *   count - 候选峰数量
 * 
 * 返回: 选中的候选峰索引，-1 表示无有效候选
 */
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

/*===========================================================================
 * SECTION F: 算法主入口
 *===========================================================================*/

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
    int front_recover_idx = -1;
    int front_peak_probe_idx = -1;
    int front_peak_probe_margin = 0;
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
    int candidate_shared_noise_ref = 0;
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
    g_runtime_front_recover_idx = -1;
    g_runtime_front_peak_idx = -1;
    g_runtime_front_peak_margin = 0;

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
     * 只做固定头部忽略: S2/最后一段忽略前8点, 其它阶段保持最小头部忽略。
     * 忽略点之后所有候选一视同仁, 不再有前100点弱化/后峰优先。 */
    runtime_stage_id = clamp_i32(g_runtime_stage_id, 0, 2);
    search_start = (runtime_stage_id >= 2) ? I2_TOF_STAGE2_SEARCH_START : I2_TOF_CANDIDATE_SCAN_START;
    if (search_start < I2_TOF_CANDIDATE_SCAN_START) search_start = I2_TOF_CANDIDATE_SCAN_START;
    if (search_start >= n) search_start = (n > I2_TOF_TARGET_MIN_INDEX ? I2_TOF_TARGET_MIN_INDEX : 0);
    stat_start = search_start;
    /* v8.71: 砍掉 v8.69 的头部饱和跳过. 累加多段后头部连续饱和会把真目标位置
     * 当成"肩膀"整块跳过, 反而看不见真目标. 回到 v8.68 的固定 8-bin 头部忽略.
     * shape_gate 已经在 v8.70 saturation 时放宽 pulse_width, 累加饱和的真目标
     * 直接通过, 不需要再"跳过头部". */
    trace_append("搜索窗口: stage=S%d search_start=%d stat_start=%d note=固定头部忽略, 不跳饱和\n",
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
    front_recover_idx = estimate_stage2_front_recover_idx(work_wav, n, baseline, noise_sigma_x100,
                                                          &front_peak_probe_idx, &front_peak_probe_margin);
    g_runtime_front_recover_idx = front_recover_idx;
    g_runtime_front_peak_idx = front_peak_probe_idx;
    g_runtime_front_peak_margin = front_peak_probe_margin;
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
        "底噪估计: coarse_peak_idx=%d coarse_peak_val=%d baseline=%d noise_min=%d noise_max=%d noise_med=%d noise_mad=%d noise_sigma_x100=%d signal=%d signal_margin=%d adaptive_thr=%d z_like_x100=%d saturation=%d front_peak=%d front_margin=%d front_recover=%d\n",
        coarse_peak_idx, coarse_peak_val,
        baseline, noise_min, noise_max, noise_med, noise_mad, noise_sigma_x100, signal, signal_margin, adaptive_thr, z_like_x100, saturation,
        front_peak_probe_idx, front_peak_probe_margin, front_recover_idx
    );
    I2_TOF_ALGO_PROFILE_MARK(noise_ms, profile_mark);

    /* 6. 候选峰检测层:
     * 
     * 分阶段处理流程 (夹具峰拦截的时序):
     * 
     *   步骤 1: 候选峰检测 (detect_peak_candidates)
     *   └─ 在整个搜索窗口内检测所有局部极大值作为候选峰
     *   └─ 不区分夹具峰和真目标峰，所有峰都会被检测
     *   └─ 例如: idx 3 的夹具峰、idx 50 的真目标峰都会被检测到
     * 
     *   步骤 2: 候选峰选择 (select_target_candidate)
     *   └─ 从候选峰中选择得分最高的峰作为目标峰
     *   └─ Stage2 模式: 使用 candidate_runtime_selection_score
     *     ├─ 内部调用 i2_runtime_front_tail_blocked_idx
     *     ├─ 对落在夹具峰尾迹中的候选峰给予极低分数 (-2147483647)
     *     └─ 相当于在候选选择阶段就拦截夹具峰
     *   └─ 非 Stage2 模式: 使用常规评分，不区分夹具峰
     *   └─ 如果夹具峰是最高峰且未被拦截，会被选中
     * 
     *   步骤 3: Gate 判断 (后续阶段)
     *   └─ stage2_front_block_risk 判断选中峰是否在夹具峰尾迹中
     *   └─ 如果被拦截 → range_gate=0 → final_gate=0 → reject_reason=8
     *   └─ 这是第二道防线，防止 Stage2 模式下候选选择阶段漏掉的夹具峰
     * 
     * 关键问题:
     * - 如果夹具峰落在 idx 8~15（出了 3~7 扫描窗），estimate_stage2_front_recover_idx 返回 -1
     * - 导致 i2_runtime_front_tail_blocked_idx 返回 0，候选选择阶段不拦截
     * - 非 Stage2 模式下，候选选择阶段也不拦截
     * - 最终在 gate 判断阶段也没有拦截（因为 front_recover_idx=-1）
     * - 结果: 夹具峰被选中出近读数（欠屏蔽问题）
     * 
     * 行业化路径不直接信任 argmax, 而是先找局部峰候选, 再从候选里选目标峰。
     * adaptive_thr 保留为全局背景诊断; 真正入选门槛由每个候选自己的 CFAR/MAD 局部门限决定。 */
    candidate_thr = noise_med + adaptive_thr;
    candidate_count = detect_peak_candidates(work_wav, n, search_start, baseline, noise_med, candidates, I2_TOF_MAX_CANDIDATES);
    candidate_shared_noise_ref = shared_candidate_noise_mean_tail(work_wav, n);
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
        trace_append("候选峰检测(CFAR/MAD)\n");
        trace_append("  汇总: count=%d global_diag_thr=%d shared_tail_mean=%d selected=%d multi_ratio_x100=%d\n",
            candidate_count, candidate_thr, candidate_shared_noise_ref, selected_candidate, multi_peak_ratio_x100);
        {
            int _ci_;
            for (_ci_ = 0; _ci_ < I2_TOF_MAX_CANDIDATES; ++_ci_) {
                int _idx_ = (_ci_ < candidate_count) ? candidates[_ci_].idx : -1;
                if (_idx_ <= 0) {
                    trace_append("  候选[%d] (空)\n", _ci_);
                } else {
                    int _selflag_ = (_ci_ == selected_candidate) ? 1 : 0;
                    trace_append("  候选[%d]%s idx=%d val=%d amp=%d prom=%d width_x100=%d z_x100=%d score=%d margin=%d mratio=%d\n",
                        _ci_, _selflag_ ? "*" : " ",
                        _idx_, candidates[_ci_].val,
                        candidates[_ci_].val - (candidate_shared_noise_ref > 0 ? candidate_shared_noise_ref : out->noise_med),
                        candidates[_ci_].prominence, candidates[_ci_].width_x100,
                        candidates[_ci_].local_z_x100,
                        candidate_selection_score(&candidates[_ci_]),
                        candidates[_ci_].local_margin,
                        (candidates[_ci_].local_thr > candidates[_ci_].local_med)
                            ? (candidates[_ci_].local_margin * 100) / (candidates[_ci_].local_thr - candidates[_ci_].local_med)
                            : 0);
                }
            }
        }
        trace_append("  选中: peak_idx=%d peak_val=%d prom=%d width_x100=%d score=%d second_score=%d\n",
            peak_idx, peak_val, selected_prominence, selected_width_x100,
            candidate_selection_score(&candidates[selected_candidate]), second_candidate_score);
        trace_append("  top2: idx=%d margin=%d z_x100=%d prom=%d\n",
            second_candidate_idx, second_candidate_margin, second_candidate_z_x100, second_candidate_prominence);
        trace_append("  局部门限: local_med=%d local_mad=%d local_sigma_x100=%d local_thr=%d local_margin=%d local_z_x100=%d cfar_k_x100=%d ref_count=%d\n",
            selected_local_med, selected_local_mad, selected_local_sigma_x100, selected_local_thr,
            selected_local_margin, selected_local_z_x100, selected_cfar_k_x100, selected_ref_count);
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
#if I2_TOF_ALGO_DISABLE_PICKOFF_DIAG
        cfd_x10 = 0;
        centroid_x10 = 0;
#else
        cfd_x10 = estimate_threshold_crossing_x10(work_wav, n, peak_idx, shape_baseline, peak_val, 50);
        centroid_x10 = estimate_centroid_x10(work_wav, n, peak_idx, shape_baseline, peak_val);
#endif
        out->pulse_width = estimate_width(work_wav, n, peak_idx, shape_baseline, peak_val);
        /* S2 delay 补偿: FPGA delay 跳过前 I2_STAGE2_DELAY_BINS 个 bin,
         * front_x10/peak_x10 需要加 delay*10 才能得到真实物理位置 */
        if (runtime_stage_id >= 2 && I2_STAGE2_DELAY_BINS > 0) {
            out->front_x10 += I2_STAGE2_DELAY_BINS * 10;
            peak_x10 += I2_STAGE2_DELAY_BINS * 10;
            if (cfd_x10 > 0) cfd_x10 += I2_STAGE2_DELAY_BINS * 10;
            if (centroid_x10 > 0) centroid_x10 += I2_STAGE2_DELAY_BINS * 10;
        }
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
    fill_candidate_debug_out(out, candidates, candidate_count, candidate_shared_noise_ref);
    out->pickoff_method = pickoff_method;
    /*
     * NCC 诊断维度 (P0 第一阶段, 暂不计入 confidence):
     * 在原始未滤波 wav 上对 selected_candidate 的峰位做 11-tap 模板归一化互相关。
     * 用 raw wav 而不是 work_wav 是为了避免 matched filter 自卷积导致 NCC 偏高。
     * MCU 端纯 int32 实现, Flash ~210 B / 栈 < 40 B / ~50 cycle, 不占静态/堆。
     */
    out->ncc_x10000 = (selected_candidate >= 0)
                      ? compute_local_ncc_x10000(wav, n, peak_idx)
                      : 0;
    trace_append(
        "峰位精修: shape_baseline=%d peak_x10=%d front_x10=%d cfd_x10=%d centroid_x10=%d pickoff=front/%d pulse_width=%d quality_x1000=%d ncc_x10000=%d\n",
        shape_baseline, peak_x10, out->front_x10, cfd_x10, centroid_x10, pickoff_x10, out->pulse_width, out->quality_x1000, out->ncc_x10000
    );
    I2_TOF_ALGO_PROFILE_MARK(refine_ms, profile_mark);

    /* 8. 距离解算层:
     * 第一步先物理对齐: S0/S1/S2 共用 K, 每阶段只用不同 b。
     * 第二步再按上位机推送的目标残差补偿块修正。
     * S2 delay 补偿已在 front_x10/peak_x10 上直接加偏移, 此处无需额外处理。 */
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
    /* !!! 判断关键点: signal_gate - 信号门限判断 !!! */
    signal_gate = selected_candidate >= 0 && peak_val >= selected_local_thr && selected_local_z_x100 >= selected_cfar_k_x100;
    /* v8.70: 饱和时不卡 pulse_width 上限. 近距离强反射累加会撑到 1000+ 半高宽, 健康场景. */
    /* !!! 判断关键点: shape_gate - 形状门限判断 !!! */
    shape_gate = selected_candidate >= 0
              && out->pulse_width >= 180
              && (saturation || out->pulse_width <= 800)
              && peak_idx > 2 && peak_idx < n - 3
              && out->pickoff_x10 > 0;
    /* !!! 判断关键点: competition_gate - 多峰竞争门限判断 !!! */
    competition_gate = selected_candidate >= 0
                       && (candidate_count <= 1 || multi_peak_ratio_x100 <= 88);
    near_field_risk = 0;
    near_xtalk_risk = 0;
    /* !!! 判断关键点: stage2_front_block_risk - 夹具峰尾迹拦截判断 !!! */
    /* 调用 i2_runtime_front_tail_blocked_idx 判断选中峰是否落在夹具峰尾迹屏蔽区内
     * 如果被拦截（risk=1），后续 range_gate 会被置 0，final_gate 失败，reject_reason=8 */
    stage2_front_block_risk = selected_candidate >= 0 && i2_runtime_front_tail_blocked_idx(peak_idx);
    near_field_z_gate = selected_candidate >= 0
                        && ((out->stage_id >= 2 && selected_local_z_x100 >= (selected_cfar_k_x100 * 2))
                            || (out->stage_id < 2 && selected_local_z_x100 >= selected_cfar_k_x100));
    /* 只做输出量程检查; 不再按 idx<100 单独分近场/远场。 */
    /* !!! 判断关键点: normal_range_gate - 量程门限判断 !!! */
    normal_range_gate = selected_candidate >= 0
                        && peak_idx >= I2_TOF_TARGET_MIN_INDEX
                        && out->uncal_dist_mm >= 0
                        && out->uncal_dist_mm <= 2000000;
    near_field_gate = 0;
    /* !!! 判断关键点: range_gate - 量程门限判断（含夹具峰拦截） !!! */
    /* 如果 stage2_front_block_risk=1（选中峰在夹具峰尾迹中），range_gate 强制为 0 */
    range_gate = normal_range_gate && !stage2_front_block_risk;
    /* !!! 判断关键点: final_gate - 最终综合门限判断 !!! */
    final_gate = signal_gate && shape_gate && range_gate;

    /* 10. 状态决策层:
     * 把最终是否通过、拒绝原因和对外 reject_code 统一写入 out。 */
    /* !!! 判断关键点: reject_reason - 拒绝原因判断 !!! */
    if (selected_candidate < 0) {
        reject_reason = 6;      /* no target candidate */
    } else if (peak_idx <= 2 || peak_idx >= n - 3) {
        reject_reason = 3;      /* window invalid */
    } else if (stage2_front_block_risk) {
        /* 夹具峰尾迹拦截: 选中峰落在杂光恢复点之前，判定为杂光干扰 */
        reject_reason = 8;      /* front-cover tail before noise-floor recovery */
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
#if I2_TOF_ALGO_DISABLE_PICKOFF_DIAG
    cfd_x10 = 0;
    centroid_x10 = 0;
#else
    cfd_x10 = estimate_threshold_crossing_x10(wav, n, peak_idx, shape_baseline, peak_val, 50);
    centroid_x10 = estimate_centroid_x10(wav, n, peak_idx, shape_baseline, peak_val);
#endif
    out->pulse_width = estimate_width(wav, n, peak_idx, shape_baseline, peak_val);
    /* S2 delay 补偿: 同主入口, front_x10/peak_x10 加 delay 偏移 */
    if (out->stage_id >= 2 && I2_STAGE2_DELAY_BINS > 0) {
        out->front_x10 += I2_STAGE2_DELAY_BINS * 10;
        peak_x10 += I2_STAGE2_DELAY_BINS * 10;
        if (cfd_x10 > 0) cfd_x10 += I2_STAGE2_DELAY_BINS * 10;
        if (centroid_x10 > 0) centroid_x10 += I2_STAGE2_DELAY_BINS * 10;
    }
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
    out->ncc_x10000 = compute_local_ncc_x10000(wav, n, peak_idx);
    i2_tof_algo_refresh_distance(out);
    return delta;
}

/*===========================================================================
 * SECTION G: 累加监视器与公共API
 *===========================================================================*/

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
    int pk_runtime_tail_cfar_release_ok = 0;
    int current_near_release = 0;
    int current_near_direct_ok = 1;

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
        int pk_near_release = 0;
        int pk_near_evidence_ok = 1;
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
            pk_margin_ratio_x100 = i2_pk_net_peak_ratio_x100(mon, pk_slot, mon->pk_second_slot);
        } else {
            pk_margin_ratio_x100 = i2_pk_net_peak_height_from_track(mon, pk_slot) > 0 ? 999 : 0;
        }
        pk_near_release = i2_runtime_near_release_idx(mon->pk_peak_idx[pk_slot]);
        pk_near_evidence_ok = !pk_near_release
                            || (mon->pk_score[pk_slot] >= I2_PK_NEAR_RELEASE_SCORE_MIN
                                && pk_score_gap >= I2_PK_NEAR_RELEASE_GAP_MIN
                                && pk_score_ratio_x100 >= I2_PK_NEAR_RELEASE_RATIO_MIN
                                && pk_margin_ratio_x100 >= I2_PK_NEAR_RELEASE_MARGIN_RATIO_MIN
                                && mon->pk_hit_count[pk_slot] >= I2_PK_NEAR_RELEASE_HIT_MIN
                                && mon->pk_valid_tail_count[pk_slot] >= I2_PK_NEAR_RELEASE_VALID_TAIL_MIN
                                && mon->pk_last_horizontal_gap[pk_slot] >= I2_PK_NEAR_RELEASE_HORIZONTAL_MIN);
        /* !!! 判断关键点: pk_release_ok - PK 标准释放判断 !!! */
        pk_release_ok = cur->final_gate
                      && selected_near_pk
                      && pk_near_evidence_ok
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
        /* !!! 判断关键点: pk_fast_release_ok - PK 快速释放判断 !!! */
        pk_fast_release_ok = cur->final_gate
                          && selected_near_pk
                          && pk_near_evidence_ok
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
                           && i2_cur_net_peak_height(cur) >= I2_PK_TOP4_RELEASE_CURRENT_MARGIN_MIN
                           && cur->z_like_x100 >= I2_PK_TOP4_RELEASE_CURRENT_Z_X100_MIN
                           /* v8.63 stack: cap-stage 硬门 */
                           && (pk_seg_count < I2_PK_LATE_STAGE_SEG_MIN
                               || i2_cur_net_peak_height(cur) >= I2_PK_LATE_STAGE_HARD_MARGIN_MIN)
                           && (pk_seg_count != I2_PK_CAP10_STAGE_SEG
                               || (i2_cur_net_peak_height(cur) >= I2_PK_CAP10_HARD_MARGIN_MIN
                                   && cur->z_like_x100 >= I2_PK_CAP10_HARD_Z_X100_MIN))
                           && pk_top4_horizontal_winner_ok(pk_margin_ratio_x100, pk_score_gap)
                           && pk_score_gap >= I2_PK_TOP4_RELEASE_TRACK_GAP_MIN
                           && pk_runtime_release_evidence_ok(mon, pk_slot, pk_score_gap, pk_margin_ratio_x100)
                           && i2_runtime_3k_release_evidence_ok(mon, pk_slot, pk_score_gap, pk_margin_ratio_x100);
    }
    pk_runtime_current_release_ok = g_runtime_freq_raw > 0
                                  && (g_runtime_freq_raw < 2800 || g_runtime_freq_raw > 3200)
                                  && cur->stage_id >= 2
                                  && cur->final_gate
                                  && pk_runtime_current_selected_release_ok(mon, cur, mon->seg_count + 1);
    pk_runtime_backed_release_ok = g_runtime_freq_raw > 0
                                 && (g_runtime_freq_raw < 2800 || g_runtime_freq_raw > 3200)
                                 && cur->stage_id >= 2
                                 && pk_runtime_backed_selected_release_ok(mon, cur, mon->seg_count + 1);
    pk_runtime_mature_release_ok = g_runtime_freq_raw > 0
                                 && (g_runtime_freq_raw < 2800 || g_runtime_freq_raw > 3200)
                                 && cur->stage_id >= 2
                                 && pk_runtime_mature_selected_release_ok(mon, cur, mon->seg_count + 1);
    pk_runtime_tail_cfar_release_ok = g_runtime_freq_raw > 0
                                    && cur->stage_id >= 2
                                    && pk_runtime_tail_cfar_selected_release_ok(mon, cur, mon->seg_count + 1);
    /* v8.64: tail_cfar 出口必须再过 SPRT 评分校验 (8D evidence >= T_per_seg).
     * SPRT 是数据驱动学出的统一门, 用来兜住传统硬阈值放过的边缘 air. */
    if (pk_runtime_tail_cfar_release_ok
        && mon->pk_best_slot >= 0
        && mon->pk_valid_hit_count[mon->pk_best_slot] >= I2_PK_RUNTIME_TAIL_CFAR_VALID_HIT_MIN) {
        if (!i2_sprt_release_ok(cur, mon, mon->pk_best_slot, mon->seg_count + 1)) {
            pk_runtime_tail_cfar_release_ok = 0;
        }
    }
    /* v8.57: SPRT 评分 OR 旁路 (作为 tail_cfar 的额外救援) */
    if (!pk_runtime_tail_cfar_release_ok
        && g_runtime_freq_raw > 0
        && cur->stage_id >= 2
        && mon->pk_best_slot >= 0
        && mon->pk_valid_hit_count[mon->pk_best_slot] >= I2_PK_RUNTIME_TAIL_CFAR_VALID_HIT_MIN
        /* v8.63 stack: cap-stage 硬门也卡 SPRT bypass */
        && ((mon->seg_count + 1) < I2_PK_LATE_STAGE_SEG_MIN
            || i2_cur_net_peak_height(cur) >= I2_PK_LATE_STAGE_HARD_MARGIN_MIN)
        && ((mon->seg_count + 1) != I2_PK_CAP10_STAGE_SEG
            || (i2_cur_net_peak_height(cur) >= I2_PK_CAP10_HARD_MARGIN_MIN
                && cur->z_like_x100 >= I2_PK_CAP10_HARD_Z_X100_MIN))) {
        pk_runtime_tail_cfar_release_ok = i2_sprt_release_ok(cur, mon, mon->pk_best_slot, mon->seg_count + 1);
    }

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
    current_near_release = i2_runtime_near_release_idx(cur->peak_index);
    /* v8.65 pre-gate: 两条数据驱动门, 在所有 release 路径之前预筛. */
    int v865_min_seg_required = i2_runtime_min_seg_by_peak_idx(cur->peak_index);
    int v865_min_seg_ok = (mon->seg_count >= v865_min_seg_required);
    int v865_amp_dom_ok = i2_runtime_amp_dominance_ok(cur);
    int v865_pregate_ok = v865_min_seg_ok && v865_amp_dom_ok;

    /* v8.86: 成熟期锁峰放行 (替代被删的固件外壳兜底).
     * final_gate=1 + 峰位长锁(stable) + score成熟 + z高 + 单峰主导, 同段共同满足.
     * 横向证据组合, 对空过不去 (高分时 stable 不够, stable 够时分已塌), 弱真目标能救. */
    int mature_lock_release_ok = cur->final_gate
                              && cur->peak_index >= I2_TOF_TARGET_MIN_INDEX
                              && mon->seg_count >= I2_PK_MATURE_LOCK_SEG_MIN
                              && cur->score >= I2_PK_MATURE_LOCK_SCORE_MIN
                              && mon->stable_count >= I2_PK_MATURE_LOCK_STABLE_MIN
                              && cur->z_like_x100 >= I2_PK_MATURE_LOCK_Z_X100_MIN
                              && cur->multi_peak_ratio_x100 <= I2_PK_MATURE_LOCK_MULTI_MAX;

    current_near_direct_ok = !current_near_release
                          || (mon->lock_count >= I2_PK_NEAR_DIRECT_LOCK_MIN
                              && cur->score >= I2_PK_NEAR_DIRECT_SCORE_MIN
                              && cur->z_like_x100 >= I2_PK_NEAR_DIRECT_Z_X100_MIN
                              && cur->multi_peak_ratio_x100 <= I2_PK_NEAR_DIRECT_MULTI_MAX);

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
    if (v865_pregate_ok
               && cur->final_gate
               && current_near_direct_ok
               && mon->seg_count == 1
               && cur->score >= 95
               && cur->z_like_x100 >= 1200
               && cur->signal_margin >= cur->adaptive_thr * 3
               && cur->multi_peak_ratio_x100 <= 60) {
        /* !!! 判断关键点: decision - 累加决策判断 (ACCEPT) !!! */
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 3;
    } else if (v865_pregate_ok
               && cur->final_gate
               && current_near_direct_ok
               && cur->score >= 90
               && mon->seg_count >= 2
               && cur->multi_peak_ratio_x100 <= 60) {
        /* !!! 判断关键点: decision - 累加决策判断 (ACCEPT) !!! */
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 2;
    } else if (v865_pregate_ok && pk_fast_release_ok) {
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 10;
    } else if (v865_pregate_ok && pk_release_ok) {
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 9;
    } else if (v865_pregate_ok && pk_late_release_ok) {
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 11;
    } else if (v865_pregate_ok && pk_top4_release_ok) {
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 12;
    } else if (v865_pregate_ok && pk_runtime_tail_cfar_release_ok) {
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 15;
    } else if (v865_pregate_ok && pk_runtime_current_release_ok) {
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 13;
    } else if (v865_pregate_ok && pk_runtime_backed_release_ok) {
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 14;
    } else if (v865_pregate_ok && pk_runtime_mature_release_ok) {
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 14;
    } else if (v865_pregate_ok && mature_lock_release_ok) {
        /* v8.86: 成熟期锁峰放行 (替代固件外壳兜底). */
        decision = I2_ACCUM_DECISION_ACCEPT;
        reason = 16;
    } else {
        /* !!! 判断关键点: decision - 累加决策判断 (CONTINUE) !!! */
        decision = I2_ACCUM_DECISION_CONTINUE;
        reason = 0;
    }

    /* === MCU 等价: in_range guard ===
     * mon 给 ACCEPT 时, 距离必须落在 [200mm, 1299900mm] 协议合法范围内.
     * 否则降级为 REJECT (reason=99 range_invalid). 这样外壳就不需要 meas_stage2_algo_result_in_range,
     * 算法核单点决定 "出不出距离".
     */
    if (decision == I2_ACCUM_DECISION_ACCEPT) {
        if (cur->cal_dist_mm < 200 || cur->cal_dist_mm > 1299900) {  /* v8.82: 1500m->1300m 回滚, 跟 MCU 协议合法范围一致 */
            /* !!! 判断关键点: decision - 累加决策判断 (REJECT - 距离越界) !!! */
            decision = I2_ACCUM_DECISION_REJECT;
            reason = 99;
        }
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

const char *i2_tof_algo_profile_id(void)
{
    return I2_TOF_ALGO_PROFILE_ID;
}

const char *i2_tof_algo_validation_id(void)
{
    return I2_TOF_ALGO_VALIDATION_ID;
}

const char *i2_tof_algo_traceability(void)
{
    return I2_TOF_ALGO_TRACEABILITY;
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
