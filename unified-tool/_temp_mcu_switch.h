#ifndef __I2_DEBUG_SWITCH_H__
#define __I2_DEBUG_SWITCH_H__

/* 0: legacy control path; 1: sync/debug control path. */
#ifndef I2_CONTROL_SWITCH
#define I2_CONTROL_SWITCH 1
#endif

/* Production size switches. */
#ifndef I2_ENABLE_PRINTF_LOG
#define I2_ENABLE_PRINTF_LOG            0
#endif
#ifndef I2_ENABLE_MANUAL_DEBUG_CMD
#define I2_ENABLE_MANUAL_DEBUG_CMD      0
#endif
#ifndef I2_ENABLE_BIAS_TEMP_COMP
#define I2_ENABLE_BIAS_TEMP_COMP        1
#endif
#ifndef I2_BIAS_TEMP_LINEAR_MODE
#define I2_BIAS_TEMP_LINEAR_MODE        1
#endif
#ifndef I2_BIAS_LEGACY_BOOT_APD_COMP
#define I2_BIAS_LEGACY_BOOT_APD_COMP    0
#endif
#ifndef I2_BIAS_LEGACY_FINISH_DIST_COMP
#define I2_BIAS_LEGACY_FINISH_DIST_COMP 0
#endif

/* Lightweight APD/LD temperature-bias compensation.
 * temp is stored in 0.1 C; APD coeff is 0.1 feedback/PWM units per C.
 */
#ifndef I2_BIAS_STAGE_COUNT
#define I2_BIAS_STAGE_COUNT             3
#endif
#ifndef I2_BIAS_LINEAR_DEN_X10
#define I2_BIAS_LINEAR_DEN_X10          800
#endif
#ifndef I2_BIAS_LINEAR_LD_S0_PER80
#define I2_BIAS_LINEAR_LD_S0_PER80      (-10)
#endif
#ifndef I2_BIAS_LINEAR_LD_S1_PER80
#define I2_BIAS_LINEAR_LD_S1_PER80      (-10)
#endif
#ifndef I2_BIAS_LINEAR_LD_S2_PER80
#define I2_BIAS_LINEAR_LD_S2_PER80      140
#endif
#ifndef I2_BIAS_LINEAR_APD_S0_PER80
#define I2_BIAS_LINEAR_APD_S0_PER80     0
#endif
#ifndef I2_BIAS_LINEAR_APD_S1_PER80
#define I2_BIAS_LINEAR_APD_S1_PER80     0
#endif
#ifndef I2_BIAS_LINEAR_APD_S2_PER80
#define I2_BIAS_LINEAR_APD_S2_PER80     (-120)
#endif
#ifndef I2_BIAS_APD_COEFF_X10_PER_C
#define I2_BIAS_APD_COEFF_X10_PER_C     12
#endif
#ifndef I2_BIAS_TEMP_WARN_DELTA_X10
#define I2_BIAS_TEMP_WARN_DELTA_X10     50
#endif

#define I2_BIAS_STATUS_TEMP_WARN        (1u << 0)
#define I2_BIAS_STATUS_CAL_FALLBACK     (1u << 1)
#define I2_BIAS_STATUS_APD_LIMIT        (1u << 2)
#define I2_BIAS_STATUS_LD_LIMIT         (1u << 3)

/* Stage2 分段累加总上限。1000=10段, 1400=14段; peak_index>=700 时吃满当前上限。 */
#define I2_MEAS_STAGE2_MAX_ACC_TOTAL     1400
#define I2_MEAS_STAGE2_ACC_PER_SEG       100
#define I2_MEAS_STAGE2_MAX_SEG           ((I2_MEAS_STAGE2_MAX_ACC_TOTAL + I2_MEAS_STAGE2_ACC_PER_SEG - 1) / I2_MEAS_STAGE2_ACC_PER_SEG)
/* Stage2 扫频范围。正常远距先在 [LOW, HIGH] 内扫频, seg0 锁到的频率再回写给后续段。
 * 只改 I2_MEAS_STAGE2_FREQ_LOW 即可对比 2k/3k 下限对当前累加上限的影响。 */
#define I2_MEAS_STAGE2_FREQ_LOW          2500
#define I2_MEAS_STAGE2_FREQ_HIGH         60000

/* TX pulse width sent to FPGA register 0xA5.
 * Stage naming is unified as S0/S1/S2:
 *   S0 -> measure_stage 0, S1 -> measure_stage 1, S2 -> measure_stage 2.
 * Default keeps the old behavior: S0/S1 narrow pulse=2, S2 wide pulse=21.
 */
#ifndef I2_MEAS_TX_WIDTH_S0
#define I2_MEAS_TX_WIDTH_S0              1
#endif
#ifndef I2_MEAS_TX_WIDTH_S2
#define I2_MEAS_TX_WIDTH_S2              21
#endif
#ifndef I2_MEAS_TX_WIDTH_S1
#define I2_MEAS_TX_WIDTH_S1              1
#endif
#ifndef I2_MEAS_TX_WIDTH_FORCE_S2
#define I2_MEAS_TX_WIDTH_FORCE_S2        I2_MEAS_TX_WIDTH_S2
#endif
#ifndef I2_MEAS_TX_WIDTH_MODE3_LOW_FREQ
#define I2_MEAS_TX_WIDTH_MODE3_LOW_FREQ  I2_MEAS_TX_WIDTH_S0
#endif
/* 1 sends FPGA 0xA5 for every stage so all stage width macros take effect.
 * Set to 0 to keep the old behavior: only S2 writes 0xA5. */
#ifndef I2_MEAS_TX_WIDTH_SEND_A5_ALL_STAGE
#define I2_MEAS_TX_WIDTH_SEND_A5_ALL_STAGE 1
#endif

#if I2_CONTROL_SWITCH
/* ============================================================================
 * Stage2 边采边算 pipeline + 段间锁频 (生产配置, 2026-05-16)
 *
 * 执行模型 (按时间顺序读):
 *   1. measured_distance() 走到 stage2, 调用 meas_run_sync_stage2_pipeline().
 *   2. stage2 主循环跑 I2_MEAS_STAGE2_MAX_SEG 段, 每段 acc = I2_MEAS_STAGE2_ACC_PER_SEG.
 *   3. seg 0: 配 APD/LD 高压, HV 稳定 delay, FPGA 全套寄存器 + F1, 死等 INT1.
 *      读完后 buff[0] = FPGA 这次扫频锁定的工作频率.
 *   4. seg 0 读完后, MCU 把 buff[0] 回写到 measure_par->freq_ul/freq_ll,
 *      把 FPGA 的扫频范围 [I2_MEAS_STAGE2_FREQ_HIGH, I2_MEAS_STAGE2_FREQ_LOW]
 *      压扁成单值, 强制后续段锁同一频率.
 *   5. seg N (N >= 1): 启动时 meas_fpga_segment_start 会把锁定频率写到 0xAC/0xAD,
 *      FPGA 没得扫直接锁定 → 段间数据格式严格一致, 可安全累加.
 *   6. pipeline 重叠 (overlap): 读完 seg N 立即启动 seg N+1, 同时 MCU 跑算法
 *      算 seg N. FPGA 采 N+1 与 MCU 算 N 并行 → 早停时 N+1 可直接 reset 丢弃.
 *   7. 算法 accept/reject 时 FPGA_Hal_reset() 取消 speculative N+1.
 *
 * 宏开关含义:
 *   I2_MEAS_USE_SYNC_TOF_ALGO        = 1: 走 sync 算法路径 (新 stage2 闭环).
 *   I2_MEAS_SYNC_TRACE_OPEN          = 0: 关闭 stage2 明细 trace, 只保留最终耗时汇总.
 *   I2_MEAS_CAND_TRACE_OPEN          = 0: 关闭候选峰/评分/track 明细, 节省 ROM.
 *   I2_MEAS_STACK_TRACE_OPEN         = 0: 关闭栈使用 trace (生产不需要).
 *   I2_FPGA_READ_TRACE_OPEN          = 0: 关闭逐次 FPGA 读写 trace, 避免扰动测距时序.
 *   I2_SERIAL_MEASURE_TRACE_OPEN     = 0: 关闭上位机串口 trace, 节省 ROM.
 *   I2_LEGACY_FPGA_TRACE_OPEN        = 0: 关老路径 trace.
 *   I2_FPGA_READ_WAIT_TIMEOUT_MS     = 500: 调试阶段避免 INT1 未拉高时死等.
 *   I2_MEAS_SYNC_SKIP_TOF_ALGO       = 0: 让算法真做 accept/reject 决策 (★ 关键).
 *   I2_MEAS_SYNC_STAGE2_OVERLAP      = 1: 开 pipeline 重叠 (★ 关键).
 *   I2_MEAS_SYNC_STAGE2_USE_SEG_WRAPPER = 0: 不走串行 wrapper, 用 start/wait_read 分离 (★ 关键).
 *   I2_MEAS_SYNC_STAGE2_DELAY        = 12: stage2 起始 delay 寄存器 0xA1 值.
 *   I2_MEAS_SYNC_SEG_LIMIT_OVERRIDE  = 0: 0 = 不强制段数, 用 I2_MEAS_STAGE2_MAX_SEG (★ 关键).
 *
 * 回退方法:
 *   把 4 个标星宏改回调试快照默认值 (SKIP=1, OVERLAP=0, WRAPPER=1, LIMIT=1),
 *   回到 "单段抓波形 + 算法只观察不决策" 调试模式. 备份: I2_Debug_Switch.h.bak_pipeline
 * ============================================================================ */
#define I2_MEAS_USE_SYNC_TOF_ALGO        1
#define I2_MEAS_SYNC_TRACE_OPEN          0
#define I2_MEAS_PERF_TRACE_OPEN          0
#define I2_MEAS_STAGE01_PERF_TRACE_OPEN  0   /* 生产关闭 S0/S1 耗时日志, 避免拉入 printf */
#define I2_MEAS_CAND_TRACE_OPEN          0   /* 1 = 临时打印每段候选峰/评分/跨段track */
#define I2_MEAS_STAGE2_TIME_TRACE_OPEN   1   /* 1 = 打开 S2 耗时明细(段级FPGA+算法+总), 额外 ~112B RAM */
#define I2_FPGA_STREAM_PARAM_VERIFY_OPEN 0
#define I2_FPGA_STREAM_FAST_PATH         1
#define I2_MEAS_ALGO_VERSION_LOG_ONCE    0   /* 1 = 上电后打印一次算法版本; 生产默认关闭节省 ROM */
#define I2_MEAS_STACK_TRACE_OPEN         0
#define I2_FPGA_READ_TRACE_OPEN          0
#define I2_SERIAL_MEASURE_TRACE_OPEN     0
#define I2_LEGACY_FPGA_TRACE_OPEN        0
#define I2_FPGA_READ_WAIT_TIMEOUT_MS     500
#define I2_MEAS_SYNC_SKIP_TOF_ALGO       0   /* 0 = 启用算法 accept/reject 决策 */
#define I2_MEAS_STAGE0_SYNC_ALGO         1   /* 1 = S0/S1 also use shared i2_tof_algo_core result when gate passes */
#define I2_MEAS_SYNC_STAGE2_OVERLAP      1   /* 1 = 开 pipeline */
#define I2_MEAS_SYNC_STAGE2_USE_SEG_WRAPPER 0 /* 0 = 不走 wrapper, 用 start/wait_read */
#define I2_MEAS_SYNC_STAGE2_DELAY        I2_STAGE2_DELAY_BINS  /* 与 i2_tof_algo_core.h 保持一致, 改一处全局同步 */
#define I2_MEAS_SYNC_SEG_LIMIT_OVERRIDE  0   /* 0 = 跑满 I2_MEAS_STAGE2_MAX_SEG 段 */
#define I2_MEAS_LEGACY_CB_TRACE_OPEN     0   /* 0 = 屏蔽 legacy_pipe 算法回调日志, 用于测真实段耗时 */

/* ★★★ 调试: 写死固定频率, 跳过 seg 0 自适应扫频 ===
 *   1 = force_stage2 入口直接把 freq_ul/freq_ll/freq 设成 I2_MEAS_FORCE_FREQ_VALUE,
 *       acc_lower 也联动到 acc, 跨次频率永远一致, 方便调试比对.
 *   0 = 默认, seg 0 走 [I2_MEAS_STAGE2_FREQ_HIGH, I2_MEAS_STAGE2_FREQ_LOW] 自适应扫频. */
#define I2_MEAS_FORCE_FREQ_LOCK          0
#define I2_MEAS_FORCE_FREQ_VALUE         I2_MEAS_STAGE2_FREQ_LOW
#define I2_MEAS_FORCE_ACC                I2_MEAS_STAGE2_ACC_PER_SEG
#define I2_MEAS_FORCE_SEG                I2_MEAS_STAGE2_MAX_SEG
/* ★ 终极隔离: 1 = stage2 完全跳过算法 + pipeline + Maximum_search,
 *   只跑顺序 FPGA 采集 (meas_run_stage2_fpga_timing_only),
 *   用于排除算法/处理逻辑, 验证 FPGA 采集闭环和速度本身.
 *   开启后 force_stage2 路径不会调用任何 i2_tof_algo_* 函数.
 *   优先级: LEGACY_ONE > FPGA_TIMING_ONLY > sync_pipeline */
#define I2_MEAS_STAGE2_FPGA_TIMING_ONLY  0
/* ★★ 老接口直调: 1 = force_stage2 直接调 wugai 老函数 Measured_part_one
 *   (单段全套老流程, acc=500). 用于对比新分段方案与老单段方案的耗时和 buff 内容.
 *   注意: acc 走原始 500, 不分段, 用单段 raw 采集闭环. */
#define I2_MEAS_STAGE2_LEGACY_ONE        0
#define I2_MEAS_STAGE2_STREAM_SNAPSHOT   1
/* 测试开关: 1 = stage2 stream snapshot 忽略算法 accept/reject 早退,
 * 强制读满 MEAS_MAX_SEG 段; 若 FPGA snapshot 本身失败仍会停, 用于验证 0x56/0x57 闭环. */
#define I2_MEAS_FORCE_STAGE2_FULL_RUN    0
#else
#define I2_MEAS_USE_SYNC_TOF_ALGO        0
#define I2_MEAS_SYNC_TRACE_OPEN          0
#define I2_MEAS_CAND_TRACE_OPEN          0
#define I2_MEAS_ALGO_VERSION_LOG_ONCE    0
#define I2_MEAS_STACK_TRACE_OPEN         0
#define I2_FPGA_READ_TRACE_OPEN          1
#define I2_SERIAL_MEASURE_TRACE_OPEN     0
#define I2_LEGACY_FPGA_TRACE_OPEN        1
#define I2_FPGA_READ_WAIT_TIMEOUT_MS     0
#define I2_MEAS_SYNC_SKIP_TOF_ALGO       0
#define I2_MEAS_STAGE0_SYNC_ALGO         0
#define I2_MEAS_SYNC_STAGE2_OVERLAP      0
#define I2_MEAS_SYNC_STAGE2_USE_SEG_WRAPPER 0
#define I2_MEAS_SYNC_STAGE2_DELAY        12
#define I2_MEAS_SYNC_SEG_LIMIT_OVERRIDE  0
#define I2_MEAS_STAGE2_FPGA_TIMING_ONLY  0
#define I2_MEAS_STAGE2_LEGACY_ONE        0
#define I2_MEAS_STAGE2_STREAM_SNAPSHOT   0
#define I2_MEAS_FORCE_FREQ_LOCK          0
#define I2_MEAS_FORCE_FREQ_VALUE         I2_MEAS_STAGE2_FREQ_LOW
#define I2_MEAS_FORCE_STAGE2_FULL_RUN    0
#endif

#endif

