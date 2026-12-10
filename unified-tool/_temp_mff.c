#include "Measuring_F_FPGA.h"
#include "Params_Manage.h"
#include "I2_Debug_Switch.h"
#if I2_ENABLE_PRINTF_LOG
#include <stdio.h>
#endif
#include <stdlib.h>
#include <string.h>
#include "ADC_Detection.h"
#include "perf_counter.h"

#if __TESTCFG_DATA_ACQ_EN__
#include "Serial_Measure.h"
#include "Data_Acquisition.h"
#endif

#ifndef MEAS_USE_SYNC_TOF_ALGO
#define MEAS_USE_SYNC_TOF_ALGO I2_MEAS_USE_SYNC_TOF_ALGO
#endif

#if MEAS_USE_SYNC_TOF_ALGO
#define I2_TOF_ALGO_NO_TRACE_TEXT 1
#define I2_TOF_ALGO_PROFILE_TIMING 0
#define I2_TOF_ALGO_DISABLE_FILTERS 0
#define I2_TOF_ALGO_DISABLE_NCC 0
#define I2_TOF_ALGO_DISABLE_TARGET_COMP 0
#define I2_TOF_ALGO_DISABLE_PICKOFF_DIAG 0
#define I2_TOF_ALGO_PROFILE_NOW_MS() get_system_ms()
#include "E:/phase1/debug_toll/unified-tool/core/algo_c/i2_wave_replay/i2_tof_algo_core.c"
#endif

#if defined(USING_FPGA) && defined(USING_FPGA_F)

#if I2_ENABLE_PRINTF_LOG
extern volatile os_uint8_t g_debug_log_on;
#define MEASURING_LOG(...) do { if (g_debug_log_on) { printf(__VA_ARGS__); } } while (0)
#else
#define MEASURING_LOG(...) ((void)0)
#endif
#define MEAS_TIME_LOG(...) MEASURING_LOG(__VA_ARGS__)

#if MEAS_USE_SYNC_TOF_ALGO
#ifndef MEAS_SYNC_TRACE_OPEN
#define MEAS_SYNC_TRACE_OPEN I2_MEAS_SYNC_TRACE_OPEN
#endif
#ifndef MEAS_STACK_TRACE_OPEN
#define MEAS_STACK_TRACE_OPEN I2_MEAS_STACK_TRACE_OPEN
#endif
#ifndef MEAS_STAGE01_PERF_TRACE_OPEN
#define MEAS_STAGE01_PERF_TRACE_OPEN I2_MEAS_STAGE01_PERF_TRACE_OPEN
#endif
#ifndef MEAS_PERF_TRACE_OPEN
#define MEAS_PERF_TRACE_OPEN I2_MEAS_PERF_TRACE_OPEN
#endif
#ifndef MEAS_STAGE2_TIME_TRACE_OPEN
#define MEAS_STAGE2_TIME_TRACE_OPEN I2_MEAS_STAGE2_TIME_TRACE_OPEN
#endif
#ifndef I2_MEAS_TIMING_PACKET_OPEN
#define I2_MEAS_TIMING_PACKET_OPEN 1
#endif
#ifndef MEAS_TIMING_PACKET_OPEN
#define MEAS_TIMING_PACKET_OPEN I2_MEAS_TIMING_PACKET_OPEN
#endif
#ifndef MEAS_FPGA_STREAM_PARAM_VERIFY_OPEN
#define MEAS_FPGA_STREAM_PARAM_VERIFY_OPEN I2_FPGA_STREAM_PARAM_VERIFY_OPEN
#endif
#ifndef MEAS_CAND_TRACE_OPEN
#define MEAS_CAND_TRACE_OPEN I2_MEAS_CAND_TRACE_OPEN
#endif
#ifndef MEAS_SYNC_SKIP_TOF_ALGO
#define MEAS_SYNC_SKIP_TOF_ALGO I2_MEAS_SYNC_SKIP_TOF_ALGO
#endif
/* S0/S1 保持固件原始计算，不走同步算法拦截；同步算法只保留给 S2。 */
#undef MEAS_STAGE0_SYNC_ALGO
#define MEAS_STAGE0_SYNC_ALGO 0
#ifndef MEAS_SYNC_STAGE0_COMMIT_ON_GATE
#define MEAS_SYNC_STAGE0_COMMIT_ON_GATE 1
#endif
#ifndef MEAS_SYNC_STAGE2_DIRECT
#define MEAS_SYNC_STAGE2_DIRECT 1
#endif
#ifndef MEAS_SYNC_STAGE2_FALLBACK_IN_LEGACY
#define MEAS_SYNC_STAGE2_FALLBACK_IN_LEGACY 0
#endif
#ifndef MEAS_SYNC_STAGE2_COMMIT_ON_ACCEPT_ONLY
#define MEAS_SYNC_STAGE2_COMMIT_ON_ACCEPT_ONLY 1
#endif
#ifndef MEAS_SYNC_STAGE2_OVERLAP
#define MEAS_SYNC_STAGE2_OVERLAP I2_MEAS_SYNC_STAGE2_OVERLAP
#endif
#ifndef MEAS_SYNC_STAGE2_USE_SEG_WRAPPER
#define MEAS_SYNC_STAGE2_USE_SEG_WRAPPER I2_MEAS_SYNC_STAGE2_USE_SEG_WRAPPER
#endif
#ifndef MEAS_SYNC_STAGE2_DELAY
#define MEAS_SYNC_STAGE2_DELAY I2_MEAS_SYNC_STAGE2_DELAY
#endif
#ifndef MEAS_SYNC_SEG_LIMIT_OVERRIDE
#define MEAS_SYNC_SEG_LIMIT_OVERRIDE I2_MEAS_SYNC_SEG_LIMIT_OVERRIDE
#endif
#ifndef MEAS_SYNC_ALGO_STATIC_CONTEXT
#define MEAS_SYNC_ALGO_STATIC_CONTEXT 0
#endif
#ifndef MEAS_STAGE2_STATIC_ALGO_IO
/* Move per-segment algorithm input/output records off stack, but keep the
 * monitor local so SRAM usage stays bounded on the 8KB part. */
#define MEAS_STAGE2_STATIC_ALGO_IO 1
#endif
#ifndef MEAS_STAGE2_FPGA_TIMING_ONLY
#define MEAS_STAGE2_FPGA_TIMING_ONLY I2_MEAS_STAGE2_FPGA_TIMING_ONLY
#endif
#ifndef MEAS_STAGE2_LEGACY_ONE
#define MEAS_STAGE2_LEGACY_ONE I2_MEAS_STAGE2_LEGACY_ONE
#endif
#ifndef MEAS_STAGE2_STREAM_SNAPSHOT
#define MEAS_STAGE2_STREAM_SNAPSHOT I2_MEAS_STAGE2_STREAM_SNAPSHOT
#endif
#ifndef MEAS_FORCE_STAGE2_FULL_RUN
#define MEAS_FORCE_STAGE2_FULL_RUN I2_MEAS_FORCE_STAGE2_FULL_RUN
#endif
#ifndef MEAS_LEGACY_CB_TRACE_OPEN
#define MEAS_LEGACY_CB_TRACE_OPEN I2_MEAS_LEGACY_CB_TRACE_OPEN
#endif
#ifndef MEAS_FORCE_FREQ_LOCK
#define MEAS_FORCE_FREQ_LOCK I2_MEAS_FORCE_FREQ_LOCK
#endif
#ifndef MEAS_FORCE_FREQ_VALUE
#define MEAS_FORCE_FREQ_VALUE I2_MEAS_FORCE_FREQ_VALUE
#endif
#ifndef MEAS_STAGE2_FREQ_LOW
#define MEAS_STAGE2_FREQ_LOW I2_MEAS_STAGE2_FREQ_LOW
#endif
#ifndef MEAS_STAGE2_FREQ_HIGH
#define MEAS_STAGE2_FREQ_HIGH I2_MEAS_STAGE2_FREQ_HIGH
#endif
#ifndef MEAS_STAGE2_MAX_ACC_TOTAL
#define MEAS_STAGE2_MAX_ACC_TOTAL I2_MEAS_STAGE2_MAX_ACC_TOTAL
#endif
#ifndef MEAS_PER_SEG_ACC
#define MEAS_PER_SEG_ACC I2_MEAS_STAGE2_ACC_PER_SEG
#endif
/* 之前这两条是 do{}while(0) 硬空跑, 让 I2_MEAS_SYNC_TRACE_OPEN /
 * I2_MEAS_LEGACY_CB_TRACE_OPEN 完全失效, 现在改成真按开关分支,
 * 否则 stream w0/w50/w500/w1000、algo_prof 等诊断永远不会出来. */
#if MEAS_SYNC_TRACE_OPEN
#define MEAS_SYNC_TRACE(...) MEASURING_LOG(__VA_ARGS__)
#else
#define MEAS_SYNC_TRACE(...) do { } while (0)
#endif
/* 细节日志 (FPGA 寄存器/seg 子状态/STREAM_TIMING 等), 默认关闭节省 ROM.
 * 生产排错用 MEAS_SYNC_TRACE 主线日志已够; 如要看寄存器写入细节,
 * 把 MEAS_SYNC_TRACE_DETAIL_OPEN 改成 MEAS_SYNC_TRACE_OPEN 即可. */
#ifndef MEAS_SYNC_TRACE_DETAIL_OPEN
#define MEAS_SYNC_TRACE_DETAIL_OPEN 0
#endif
#if MEAS_SYNC_TRACE_DETAIL_OPEN
#define MEAS_SYNC_TRACE_D(...) MEASURING_LOG(__VA_ARGS__)
#else
#define MEAS_SYNC_TRACE_D(...) do { } while (0)
#endif
#if MEAS_PERF_TRACE_OPEN
#define MEAS_PERF_TRACE(...) MEASURING_LOG(__VA_ARGS__)
#else
#define MEAS_PERF_TRACE(...) do { } while (0)
#endif
#if MEAS_STAGE01_PERF_TRACE_OPEN
#define MEAS_STAGE01_PERF_TRACE(...) MEASURING_LOG(__VA_ARGS__)
#else
#define MEAS_STAGE01_PERF_TRACE(...) do { } while (0)
#endif
#if MEAS_CAND_TRACE_OPEN
#define MEAS_CAND_TRACE(...) MEAS_TIME_LOG(__VA_ARGS__)
#else
#define MEAS_CAND_TRACE(...) do { } while (0)
#endif
#if MEAS_LEGACY_CB_TRACE_OPEN
#define MEAS_LEGACY_CB_TRACE(...) MEASURING_LOG(__VA_ARGS__)
#else
#define MEAS_LEGACY_CB_TRACE(...) do { } while (0)
#endif
#define MEAS_STACK_TRACE(...) do { } while (0)
#else
#define MEAS_SYNC_TRACE(...) do { } while (0)
#define MEAS_SYNC_TRACE_D(...) do { } while (0)
#define MEAS_PERF_TRACE(...) do { } while (0)
#define MEAS_STAGE01_PERF_TRACE(...) do { } while (0)
#define MEAS_CAND_TRACE(...) do { } while (0)
#define MEAS_LEGACY_CB_TRACE(...) do { } while (0)
#define MEAS_STACK_TRACE(...) do { } while (0)
#endif

#ifndef MEAS_TX_WIDTH_S0
#define MEAS_TX_WIDTH_S0 I2_MEAS_TX_WIDTH_S0
#endif
#ifndef MEAS_TX_WIDTH_S1
#define MEAS_TX_WIDTH_S1 I2_MEAS_TX_WIDTH_S1
#endif
#ifndef MEAS_TX_WIDTH_S2
#define MEAS_TX_WIDTH_S2 I2_MEAS_TX_WIDTH_S2
#endif
#ifndef MEAS_TX_WIDTH_FORCE_S2
#define MEAS_TX_WIDTH_FORCE_S2 I2_MEAS_TX_WIDTH_FORCE_S2
#endif
#ifndef MEAS_TX_WIDTH_MODE3_LOW_FREQ
#define MEAS_TX_WIDTH_MODE3_LOW_FREQ I2_MEAS_TX_WIDTH_MODE3_LOW_FREQ
#endif
#ifndef MEAS_TX_WIDTH_SEND_A5_ALL_STAGE
#define MEAS_TX_WIDTH_SEND_A5_ALL_STAGE I2_MEAS_TX_WIDTH_SEND_A5_ALL_STAGE
#endif
#define MEAS_TX_WIDTH_SHOULD_SEND_A5(stage_id) (MEAS_TX_WIDTH_SEND_A5_ALL_STAGE || ((stage_id) == 2))

#ifndef MEAS_LEGACY_FPGA_TRACE_OPEN
#define MEAS_LEGACY_FPGA_TRACE_OPEN I2_LEGACY_FPGA_TRACE_OPEN
#endif
#define MEAS_LEGACY_TRACE(...) do { } while (0)

#define __FIT_BUFF_DEFAULT(x1, x2, x3, x4, x5, n) \
n[0] = x1; \
n[1] = x2; \
n[2] = x3; \
n[3] = x4; \
n[4] = x5

/* Step B (微影 i2 RAM 紧缩): 静态接收缓冲, 替代 os_malloc.
 * 改完后整个项目无 os_malloc/os_free 调用, 链接器 GC 自动剔除
 * os_mem.o 及其 mem_addr[3600] bump 池, 释放 ~1.2KB ZI. */
static os_uint16_t s_meas_buff_static[MEAS_BUFF_SIZE];

/* ==================================================================
 * Step C (stage 2 自适应分段累加 + 三机制中途拦截) 调参
 * 目的: stage 2 复测从单次 acc=500 (250ms 盲等) 改为 100 一段累加,
 *       每段后做 (1) peak 漂移异常拦截 (2) 评分早退 (3) 上限保护.
 * ==================================================================
 */
#define MEAS_MAX_SEG          ((MEAS_STAGE2_MAX_ACC_TOTAL + MEAS_PER_SEG_ACC - 1) / MEAS_PER_SEG_ACC)
#define MEAS_STREAM_MAX_SEG   MEAS_MAX_SEG /* stream snapshot 调试段数上限，不扩大旧路径静态数组 */
#define MEAS_STREAM_META_WORDS 2
#define MEAS_STREAM_GOOD_CONF_X100 30
#define MEAS_STREAM_LOW_FREQ_THR 12000
#define MEAS_EARLY_STOP_THR   5000   /* 评分早退阈值: cur_peak.val - cur_noise_max */
#define MEAS_DRIFT_THR        3      /* peak 漂移阈值 (bin), 复用原双源验证 */
#define MEAS_STAGE2_ACCEPT_PEAK_DIV 100
#define MEAS_STAGE2_ACCEPT_FULL_PEAK 700
#define MEAS_STAGE2_ACCEPT_MIN_SEG 2
#define MEAS_STAGE_MIN_ACC 20      /* stage0/stage1 minimum accumulation for strong-signal stability */
#ifndef MEAS_STAGE2_SEARCH_START
#define MEAS_STAGE2_SEARCH_START I2_TOF_STAGE2_SEARCH_START
#endif
#ifndef MEAS_ALGO_VERSION_LOG_ONCE
#define MEAS_ALGO_VERSION_LOG_ONCE I2_MEAS_ALGO_VERSION_LOG_ONCE
#endif

/*
 * 第一阶段验证模式:
 * - 只在调试采集协议(mode == 3)下生效;
 * - 先把单枪累加上限控住, 让上位机/DLL/历史波形验证时输入更稳定;
 * - 后续算法验证成熟后, 再把共用C算法正式回灌固件主流程.
 */
#define MEAS_VALIDATE_MODE_ENABLE  1
#define MEAS_VALIDATE_ACC_MAX      100
#define MEAS_VALIDATE_SEG_LIMIT    MEAS_MAX_SEG
#define MEAS_DEBUG_FLAG_VALIDATE   0x01
#define MEAS_FORCE100_SEG_LIMIT    1

#define MEAS_STOP_REASON_NONE           0
#define MEAS_STOP_REASON_STAGE2_FULL    1
#define MEAS_STOP_REASON_STAGE2_EARLY   2
#define MEAS_STOP_REASON_STAGE2_DRIFT   3
#define MEAS_STOP_REASON_STAGE2_REJECT  4
#define MEAS_STOP_REASON_RANGE_LIMIT    5
#define MEAS_STOP_REASON_STATE_GUARD    6
#define MEAS_STOP_REASON_ACC_OVF_RISK   7
#define MEAS_STOP_REASON_STAGE2_FLOWMAX 8
#define MEAS_STATE_GUARD_MAX            12
#define MEAS_ACC_OVF_SAFE_LIMIT         60000U

#if MEAS_USE_SYNC_TOF_ALGO
#ifndef MEAS_FPGA_SEG_TIME_RECORD_OPEN
#define MEAS_FPGA_SEG_TIME_RECORD_OPEN (MEAS_SYNC_TRACE_OPEN || MEAS_STAGE2_TIME_TRACE_OPEN)
#endif
#if MEAS_FPGA_SEG_TIME_RECORD_OPEN
static int32_t s_meas_fpga_f1_ms[MEAS_MAX_SEG];
static int32_t s_meas_fpga_done_ms[MEAS_MAX_SEG];
#endif
static os_uint16_t s_meas_fpga_last_apd_v;
static os_uint16_t s_meas_fpga_last_ld_v;
static os_uint8_t s_meas_fpga_last_vbr_valid;
#if MEAS_SYNC_ALGO_STATIC_CONTEXT
static i2_tof_algo_out_t s_meas_sync_algo_out;
static i2_tof_accum_monitor_t s_meas_sync_monitor;
static i2_tof_accum_step_t s_meas_sync_step;
#elif MEAS_STAGE2_STATIC_ALGO_IO
static i2_tof_algo_out_t s_meas_stage2_algo_out;
static i2_tof_accum_step_t s_meas_stage2_step;
#endif
#ifndef MEAS_FPGA_PROBE_OPEN
#define MEAS_FPGA_PROBE_OPEN 0
#endif
#if MEAS_FPGA_PROBE_OPEN
static const os_uint16_t s_meas_probe_idx[] = {100, 200, 500, 800};
#endif

/* Pipeline overlap 回调包装: 在 wait_int1 期间跑上一段算法.
 * 结构体用于传递算法所需的参数到回调函数. */
typedef struct
{
    _Measure_parameter *measure_par;
    i2_tof_algo_out_t *algo_out;
    os_uint16_t wave_offset;
} meas_algo_cb_ctx_t;
#endif

/* refactor v1 (2026-05-16): Measured_part_one_seg 前向声明删除.
 * 该函数原为 wrapper 式单调 (启动 + 等 + 读 三合一),
 * 现 stage2 全部走 meas_fpga_segment_start / wait_read 分离接口,
 * 本函数不再被任何 active 路径调用, 实现下面 #if 0 屏蔽不编译. */

#if MEAS_USE_SYNC_TOF_ALGO
static void meas_fpga_segment_start(_Measure_parameter *meas_par, os_uint8_t seg_idx);
static os_uint16_t meas_fpga_segment_wait_read(_Measure_parameter *meas_par,
                                               os_uint8_t work_mode,
                                               os_uint8_t seg_idx);
#endif

extern os_vuint8_t System_status; //ϵͳ״̬: 0- Ϊ�����û�APP״̬; 1- ���к�̨APP״̬
extern os_vint16_t time_count;

extern os_int16_t LD_adj_value; //LD����ֵ
extern os_int16_t APD_adj_value; //APD����ֵ
extern os_int16_t Freq_adj_value; // Ƶ�ʵ���ֵ
extern os_uint8_t wave_print_flag; //���δ�ӡ��־
extern os_int16_t Acc_adj_value; //�ۼӵ���ֵ
extern void I2_Bias_UpdateByTemp(void);
extern os_int16_t I2_Bias_GetTempX10(void);
#if I2_ENABLE_BIAS_TEMP_COMP
extern os_uint16_t I2_Bias_GetApdSet(os_uint8_t stage, os_uint16_t cfg_set);
extern os_uint16_t I2_Bias_GetLdSet(os_uint8_t stage, os_uint16_t cfg_set);
#define MEAS_BIAS_APD(stage, set) I2_Bias_GetApdSet((stage), (set))
#define MEAS_BIAS_LD(stage, set)  I2_Bias_GetLdSet((stage), (set))
#else
#define MEAS_BIAS_APD(stage, set) (set)
#define MEAS_BIAS_LD(stage, set)  (set)
#endif

uint16_t temp_mcu_data=0;
uint16_t APD_vol_data=0;
uint16_t LD_vol_data=0;
uint16_t APD_PWM_data=0;

static os_uint8_t meas_is_validation_mode(void)
{
#if __TESTCFG_DATA_ACQ_EN__
    if (MEAS_VALIDATE_MODE_ENABLE && Serial_com_pro.dist_measurement_mode == 3)
    {
        return 1;
    }
#endif
    return 0;
}

static os_uint16_t meas_apply_acc_limit(os_uint16_t req_acc)
{
    if (meas_is_validation_mode() && req_acc > MEAS_VALIDATE_ACC_MAX)
    {
        return MEAS_VALIDATE_ACC_MAX;
    }
    return req_acc;
}

static os_uint8_t meas_get_seg_limit(void)
{
    if (MEAS_SYNC_SEG_LIMIT_OVERRIDE > 0)
    {
        return (MEAS_SYNC_SEG_LIMIT_OVERRIDE > MEAS_MAX_SEG) ? MEAS_MAX_SEG : MEAS_SYNC_SEG_LIMIT_OVERRIDE;
    }
    if (meas_is_validation_mode())
    {
        return MEAS_VALIDATE_SEG_LIMIT;
    }
    return MEAS_MAX_SEG;
}

static os_uint8_t meas_should_preserve_raw_wave(void)
{
#if __TESTCFG_DATA_ACQ_EN__
    if (Serial_com_pro.dist_measurement_mode == 3)
    {
        return 1;
    }
#endif
    return 0;
}

static os_uint8_t meas_is_force100_capture(void)
{
#if __TESTCFG_DATA_ACQ_EN__
    if (Serial_com_pro.dist_measurement_force100 != 0)
    {
        return 1;
    }
#endif
    return 0;
}

static os_uint8_t meas_is_force_stage_request(os_uint8_t stage)
{
#if __TESTCFG_DATA_ACQ_EN__
    if ((Serial_com_pro.dist_measurement_mode == 2) &&
        (Serial_com_pro.dist_measurement_force100 != 0) &&
        (Serial_com_pro.dist_measurement_stage == stage))
    {
        return 1;
    }
#endif
    return 0;
}

static os_uint16_t meas_peak_height_norm100(os_uint16_t peak_val,
                                            os_uint16_t noise_max,
                                            os_uint16_t acc)
{
    os_uint16_t height = 0;

    if (peak_val > noise_max)
    {
        height = (os_uint16_t)(peak_val - noise_max);
    }
    if (acc > 0)
    {
        os_uint32_t norm = ((os_uint32_t)height * 100U) / acc;
        return (norm > 65535U) ? 65535U : (os_uint16_t)norm;
    }
    return height;
}

#if MEAS_USE_SYNC_TOF_ALGO
static os_uint16_t meas_sync_algo_acc_total(os_uint8_t seg_idx)
{
    return (os_uint16_t)((seg_idx + 1) * MEAS_PER_SEG_ACC);
}

/* === 砍掉的 v8.69 极简化外壳 (mon decision 是唯一权威) ===
 * 以下 5 个 helper 在当前 stage2 stream_snapshot 主路径已不被调用,
 * MCU 完全按 step_p->decision == ACCEPT/REJECT 翻译, 不再 in_range / ovf_risk / min_accept_seg / flowmax 自己判.
 * 留作历史参考, 编译时跳过.
 */
#if 0  /* DEAD: replaced by mon decision in v8.69 极简化 */
static os_uint8_t meas_stage2_min_accept_seg_from_peak(int32_t peak_idx)
{
    /* v8.65 对齐: 按 peak_index 5 档阶梯, 跟 unified-tool 算法核 i2_runtime_min_seg_by_peak_idx 完全一致.
     *   peak_index <  100 ->  2 段
     *   peak_index <  300 ->  6 段
     *   peak_index <  500 ->  9 段
     *   peak_index <  800 -> 12 段
     *   peak_index >= 800 -> MEAS_MAX_SEG (累满)
     * 距离越远要求累更多段, 弱信号才有时间稳定下来. */
    os_uint8_t v;
    if (peak_idx < 0)
    {
        return MEAS_MAX_SEG;
    }
    if (peak_idx >= 800)
    {
        return MEAS_MAX_SEG;
    }
    if (peak_idx < 100)      v = 2;
    else if (peak_idx < 300) v = 6;
    else if (peak_idx < 500) v = 9;
    else                     v = 12;   /* 500..799 */
    if (v > MEAS_MAX_SEG)
    {
        v = MEAS_MAX_SEG;
    }
    return v;
}

static os_uint8_t meas_stage2_flow_max_seg(os_uint8_t min_accept_seg,
                                           os_uint8_t seg_limit)
{
    os_uint16_t max_seg;

    if (seg_limit == 0)
    {
        return 1;
    }
    if (min_accept_seg == 0)
    {
        min_accept_seg = 1;
    }

    max_seg = (os_uint16_t)min_accept_seg + 1U;
    if (max_seg > seg_limit)
    {
        max_seg = seg_limit;
    }
    return (os_uint8_t)max_seg;
}

static os_uint8_t meas_stage2_algo_result_in_range(const i2_tof_algo_out_t *algo_out)
{
    os_uint32_t cal_dist;

    if (algo_out == OS_NULL || !algo_out->final_gate)
    {
        return 0;
    }
    if (algo_out->cal_dist_mm <= 0)
    {
        return 0;
    }

    cal_dist = ((os_uint32_t)algo_out->cal_dist_mm + 50U) / 100U;
    return (cal_dist >= MINI_DIST && cal_dist <= MAX_DIST) ? 1 : 0;
}

static os_uint32_t meas_accum_predict_next_peak(int32_t peak_val,
                                                os_uint16_t acc_done,
                                                os_uint16_t next_acc)
{
    os_uint32_t peak_u;
    os_uint32_t per_acc;

    if (peak_val <= 0 || acc_done == 0 || next_acc == 0)
    {
        return 0;
    }

    peak_u = (os_uint32_t)peak_val;
    per_acc = (peak_u + acc_done - 1U) / acc_done;
    return peak_u + per_acc * (os_uint32_t)next_acc;
}

static os_uint8_t meas_accum_next_ovf_risk(int32_t peak_val,
                                           os_uint16_t acc_done,
                                           os_uint16_t next_acc)
{
    os_uint32_t pred;

    if (peak_val <= 0 || acc_done == 0 || next_acc == 0)
    {
        return 0;
    }
    if ((os_uint32_t)peak_val >= MEAS_ACC_OVF_SAFE_LIMIT)
    {
        return 1;
    }

    pred = meas_accum_predict_next_peak(peak_val, acc_done, next_acc);
    return (pred >= MEAS_ACC_OVF_SAFE_LIMIT) ? 1 : 0;
}

#endif  /* end DEAD code */
#if MEAS_STAGE2_TIME_TRACE_OPEN
static void meas_stage2_time_log(const char *tag,
                                 os_uint8_t actual,
                                 int32_t total_ms,
                                 int32_t last_algo_ms,
                                 os_uint16_t uncal,
                                 os_uint16_t peak,
                                 os_uint8_t stop)
{
    os_uint8_t i;
    os_uint8_t last = (actual > MEAS_MAX_SEG) ? MEAS_MAX_SEG : actual;
    int32_t acq_ms = 0;
    int32_t gap_ms = 0;

    for (i = 0; i < last; i++)
    {
        if (s_meas_fpga_f1_ms[i] != 0 && s_meas_fpga_done_ms[i] != 0)
        {
            acq_ms += s_meas_fpga_done_ms[i] - s_meas_fpga_f1_ms[i];
            if (i > 0)
            {
                gap_ms += s_meas_fpga_f1_ms[i] - s_meas_fpga_done_ms[i - 1];
            }
        }
    }

    MEAS_TIME_LOG("[TIME] stage2_%s segs=%u acc_total=%u total_ms=%d fpga_acq_ms=%d gap_ms=%d last_algo_ms=%d uncal=%u peak=%u stop=%u\r\n",
                  tag,
                  actual,
                  (os_uint16_t)(actual * MEAS_PER_SEG_ACC),
                  (long)total_ms,
                  (long)acq_ms,
                  (long)gap_ms,
                  (long)last_algo_ms,
                  uncal,
                  peak,
                  stop);
}

static void meas_stage2_stream_time_log(const char *tag,
                                        os_uint16_t freq_cfg,
                                        os_uint8_t actual,
                                        os_uint8_t seg_limit,
                                        os_uint16_t seg_acc,
                                        os_uint16_t acc_total,
                                        os_uint16_t theory_ms,
                                        int32_t run_ms,
                                        int32_t all_ms,
                                        int32_t pre_ms,
                                        int32_t bias_ms,
                                        int32_t idle_ms,
                                        int32_t regs_ms,
                                        int32_t verify_ms,
                                        const FPGA_stream_snapshot_timing_t *fpga_timing,
                                        int32_t algo_ms,
                                        int32_t final_algo_ms,
                                        int32_t end_ms,
                                        os_uint16_t uncal,
                                        os_uint16_t peak,
                                        os_uint8_t stop)
{
    os_uint16_t calls = 0;
    os_uint16_t last_freq = 0;
    os_uint16_t last_acc = 0;
    int32_t wait_ms = 0;
    int32_t dbg57_ms = 0;
    int32_t cmd56_ms = 0;
    int32_t read56_ms = 0;
    int32_t snap_ms = 0;

    if (fpga_timing != OS_NULL)
    {
        calls = fpga_timing->calls;
        last_freq = fpga_timing->last_freq;
        last_acc = fpga_timing->last_acc;
        wait_ms = fpga_timing->wait_ms;
        dbg57_ms = fpga_timing->dbg57_ms;
        cmd56_ms = fpga_timing->cmd56_ms;
        read56_ms = fpga_timing->read56_ms;
        snap_ms = fpga_timing->total_ms;
    }

    MEAS_TIME_LOG("[TIME] s2_%s f=%u/%u seg=%u/%u seg_acc=%u acc=%u copy=%u call=%u th=%u run=%d all=%d pre=%d bias=%d idle=%d regs=%d ver=%d wait=%d st57=%d c56=%d r56=%d snap=%d alg=%d fin=%d end=%d over=%d uncal=%u peak=%u stop=%u\r\n",
                  tag,
                  freq_cfg,
                  last_freq,
                  actual,
                  seg_limit,
                  seg_acc,
                  acc_total,
                  last_acc,
                  calls,
                  theory_ms,
                  (long)run_ms,
                  (long)all_ms,
                  (long)pre_ms,
                  (long)bias_ms,
                  (long)idle_ms,
                  (long)regs_ms,
                  (long)verify_ms,
                  (long)wait_ms,
                  (long)dbg57_ms,
                  (long)cmd56_ms,
                  (long)read56_ms,
                  (long)snap_ms,
                  (long)algo_ms,
                  (long)final_algo_ms,
                  (long)end_ms,
                  (long)(run_ms - (int32_t)theory_ms),
                  uncal,
                  peak,
                  stop);
}
#else
#define meas_stage2_time_log(tag, actual, total_ms, last_algo_ms, uncal, peak, stop) do { } while (0)
#define meas_stage2_stream_time_log(tag, freq_cfg, actual, seg_limit, seg_acc, acc_total, theory_ms, run_ms, all_ms, pre_ms, bias_ms, idle_ms, regs_ms, verify_ms, fpga_timing, algo_ms, final_algo_ms, end_ms, uncal, peak, stop) do { } while (0)
#endif

static void meas_trace_stack(const char *tag)
{
    MEAS_STACK_TRACE("[STACK] tag=%s msp=0x%08lx psp=0x%08lx\r\n",
                     tag,
                     (unsigned long)__get_MSP(),
                     (unsigned long)__get_PSP());
}

static void meas_sync_algo_set_runtime_context(_Measure_parameter *measure_par,
                                               os_uint16_t wave_offset)
{
    os_uint16_t freq_raw = 0;
    int32_t stage_id;

    if (measure_par == OS_NULL)
    {
        i2_tof_algo_set_runtime_context(0, 0);
        return;
    }

    stage_id = (int32_t)measure_par->measure_stage;
    if (wave_offset >= MEAS_STREAM_META_WORDS
        && measure_par->buff != OS_NULL
        && measure_par->get_num > 0)
    {
        freq_raw = measure_par->buff[0];
    }
    else if (measure_par->freq_ul != 0 && measure_par->freq_ul == measure_par->freq_ll)
    {
        freq_raw = measure_par->freq_ul;
    }
    else
    {
        freq_raw = measure_par->freq;
    }

    i2_tof_algo_set_runtime_context(stage_id, (int32_t)freq_raw);
}

static os_uint16_t meas_algo_mm_to_proto_dist(int32_t dist_mm)
{
    if (dist_mm <= 0)
    {
        return 0;
    }
    return (os_uint16_t)((dist_mm + 50) / 100);
}

static void meas_sync_algo_export_points(const i2_tof_algo_out_t *algo_out,
                                         os_uint16_t *debug_front_x10,
                                         os_uint16_t *debug_front_dist,
                                         os_uint16_t *debug_peak_x10,
                                         os_uint16_t *debug_peak_dist)
{
    if (algo_out == OS_NULL)
    {
        return;
    }
    if (debug_front_x10)
    {
        *debug_front_x10 = (os_uint16_t)((algo_out->front_x10 > 0) ? algo_out->front_x10 : 0);
    }
    if (debug_front_dist)
    {
        *debug_front_dist = meas_algo_mm_to_proto_dist(
            i2_tof_algo_physical_align_front_mm(algo_out->front_x10, algo_out->stage_id));
    }
    if (debug_peak_x10)
    {
        *debug_peak_x10 = (os_uint16_t)((algo_out->peak_x10 > 0) ? algo_out->peak_x10 : 0);
    }
    if (debug_peak_dist)
    {
        *debug_peak_dist = meas_algo_mm_to_proto_dist(
            i2_tof_algo_physical_align_peak_mm(algo_out->peak_x10, algo_out->stage_id));
    }
}

static os_uint8_t meas_wait_fpga_idle(const char *tag, os_uint8_t seg_idx)
{
    os_uint32_t guard = 0;

    MEAS_SYNC_TRACE_D("[SYNC] fpga_wait_enter tag=%s seg=%u int1=%u\r\n",
                    tag,
                    seg_idx,
                    FPGA_read_state());

    while (FPGA_read_state() == 1)
    {
        guard++;
        if (guard >= 1000000UL)
        {
            MEAS_SYNC_TRACE("[SYNC] fpga_wait_timeout tag=%s seg=%u guard=%u int1=%u\r\n",
                            tag,
                            seg_idx,
                            (unsigned long)guard,
                            FPGA_read_state());
            return 0;
        }
    }

    MEAS_SYNC_TRACE_D("[SYNC] fpga_wait_idle tag=%s seg=%u guard=%u int1=%u\r\n",
                    tag,
                    seg_idx,
                    (unsigned long)guard,
                    FPGA_read_state());
    return 1;
}

static os_uint8_t meas_run_sync_tof_algo(_Measure_parameter *measure_par,
                                         _Measur_res *results,
                                         float *peak_point,
                                         os_uint16_t *pulse_width,
                                         os_uint16_t *max_index,
                                         os_uint16_t *max_value,
                                         os_uint8_t *stop_reason,
                                         os_uint16_t *debug_peak_pos,
                                         os_uint16_t *debug_peak_val,
                                         os_uint16_t *debug_front_x10,
                                         os_uint16_t *debug_front_dist,
                                         os_uint16_t *debug_peak_x10,
                                         os_uint16_t *debug_peak_dist)
{
#if MEAS_SYNC_ALGO_STATIC_CONTEXT
    i2_tof_algo_out_t *algo_out_p = &s_meas_sync_algo_out;
#else
    i2_tof_algo_out_t algo_out;
    i2_tof_algo_out_t *algo_out_p = &algo_out;
#endif
    if (measure_par == NULL || measure_par->buff == NULL || results == NULL)
    {
        return 0;
    }

    memset(algo_out_p, 0, sizeof(*algo_out_p));
    os_uint16_t *algo_scratch = OS_NULL;
    os_uint16_t *algo_wave = measure_par->buff;
    os_uint16_t algo_scratch_count = 0;
    os_uint16_t algo_len = measure_par->get_num;
    os_uint16_t wave_offset = 0;

    if (measure_par->get_num > MEAS_STREAM_META_WORDS)
    {
        wave_offset = MEAS_STREAM_META_WORDS;
        algo_wave = measure_par->buff + wave_offset;
        algo_len = (os_uint16_t)(measure_par->get_num - wave_offset);
    }

    if (measure_par->get_num < MEAS_BUFF_SIZE)
    {
        algo_scratch = measure_par->buff + measure_par->get_num;
        algo_scratch_count = (os_uint16_t)(MEAS_BUFF_SIZE - measure_par->get_num);
    }

#if MEAS_SYNC_SKIP_TOF_ALGO
    MEAS_LEGACY_CB_TRACE("[SYNC] algo_skip_once stage=%u acc=%u n=%u scratch=%u raw0=%u raw1=%u\r\n",
                         measure_par->measure_stage,
                         measure_par->acc,
                         measure_par->get_num,
                         algo_scratch_count,
                         measure_par->buff[0],
                         measure_par->buff[1]);
    meas_trace_stack("algo_skip_once");
    (void)algo_out_p;
    (void)stop_reason;
    (void)peak_point;
    (void)pulse_width;
    (void)max_index;
    (void)max_value;
    (void)debug_peak_pos;
    (void)debug_peak_val;
    (void)debug_front_x10;
    (void)debug_front_dist;
    (void)debug_peak_x10;
    (void)debug_peak_dist;
    return 0;
#else
    /* scratch 由固件现有采集 buffer 的尾部空闲区传入，不新增整帧静态数组。
     * 当前 full-frame matched 需要 scratch >= get_num；不足时 core 会安全退回直通。
     * 下一步把 matched 改成流式小 scratch 后，就能真正复用这段尾部空间。 */
    MEAS_SYNC_TRACE("[SYNC] algo_once stage=%u acc=%u n=%u ofs=%u scratch=%u raw0=%u raw1=%u\r\n",
                    measure_par->measure_stage,
                    measure_par->acc,
                    algo_len,
                    wave_offset,
                    algo_scratch_count,
                    measure_par->buff[0],
                    measure_par->buff[1]);
    meas_sync_algo_set_runtime_context(measure_par, wave_offset);
    meas_trace_stack("algo_once_pre");
    i2_tof_algo_run_with_scratch(algo_wave,
                                 algo_len,
                                 algo_scratch,
                                 algo_scratch_count,
                                 algo_out_p);
    meas_trace_stack("algo_once_post");
    MEAS_SYNC_TRACE("[SYNC] algo_once_out gate=%d rej=%d peak=%d val=%d pick=%d width=%d score=%d cand=%d z=%d margin=%d thr=%d dist_mm=%d\r\n",
                    (int)algo_out_p->final_gate,
                    (int)algo_out_p->reject_reason,
                    (int)algo_out_p->peak_index,
                    (int)algo_out_p->peak_val,
                    (int)algo_out_p->pickoff_x10,
                    (int)algo_out_p->pulse_width,
                    (int)algo_out_p->score,
                    (int)algo_out_p->candidate_count,
                    (int)algo_out_p->z_like_x100,
                    (int)algo_out_p->signal_margin,
                    (int)algo_out_p->adaptive_thr,
                    (int)algo_out_p->uncal_dist_mm);

    if (debug_peak_pos) *debug_peak_pos = (os_uint16_t)algo_out_p->peak_index;
    if (debug_peak_val) *debug_peak_val = (os_uint16_t)algo_out_p->peak_val;
    meas_sync_algo_export_points(algo_out_p,
                                 debug_front_x10,
                                 debug_front_dist,
                                 debug_peak_x10,
                                 debug_peak_dist);

#if !MEAS_SYNC_STAGE0_COMMIT_ON_GATE
    if (max_index) *max_index = (os_uint16_t)algo_out_p->peak_index;
    if (max_value) *max_value = (os_uint16_t)algo_out_p->peak_val;
    if (pulse_width) *pulse_width = (os_uint16_t)algo_out_p->pulse_width;
    if (peak_point) *peak_point = ((float)algo_out_p->pickoff_x10) / 10.0f;
#endif

    if (!algo_out_p->final_gate)
    {
        results->Uncal_dist = 0;
        results->Cal_dist = 0;
#if !MEAS_SYNC_STAGE0_COMMIT_ON_GATE
        if (stop_reason) *stop_reason = MEAS_STOP_REASON_STAGE2_REJECT;
#endif
        return 1;
    }

    if (max_index) *max_index = (os_uint16_t)algo_out_p->peak_index;
    if (max_value) *max_value = (os_uint16_t)algo_out_p->peak_val;
    if (pulse_width) *pulse_width = (os_uint16_t)algo_out_p->pulse_width;
    if (peak_point) *peak_point = ((float)algo_out_p->pickoff_x10) / 10.0f;
    results->Uncal_dist = meas_algo_mm_to_proto_dist(algo_out_p->uncal_dist_mm);
    results->Cal_dist = meas_algo_mm_to_proto_dist(algo_out_p->cal_dist_mm);
    (void)stop_reason;
    return 1;
#endif
}

static void meas_sync_algo_apply_result(_Measure_parameter *measure_par,
                                        const i2_tof_algo_out_t *algo_out,
                                        _Measur_res *results,
                                        float *peak_point,
                                        os_uint16_t *pulse_width,
                                        os_uint16_t *max_index,
                                        os_uint16_t *max_value,
                                        os_uint16_t *debug_peak_pos,
                                        os_uint16_t *debug_peak_val,
                                        os_uint16_t *debug_front_x10,
                                        os_uint16_t *debug_front_dist,
                                        os_uint16_t *debug_peak_x10,
                                        os_uint16_t *debug_peak_dist)
{
    if (algo_out == OS_NULL || results == OS_NULL)
    {
        return;
    }

    if (max_index) *max_index = (os_uint16_t)algo_out->peak_index;
    if (max_value) *max_value = (os_uint16_t)algo_out->peak_val;
    if (debug_peak_pos) *debug_peak_pos = (os_uint16_t)algo_out->peak_index;
    if (debug_peak_val) *debug_peak_val = (os_uint16_t)algo_out->peak_val;
    meas_sync_algo_export_points(algo_out,
                                 debug_front_x10,
                                 debug_front_dist,
                                 debug_peak_x10,
                                 debug_peak_dist);
    if (pulse_width) *pulse_width = (os_uint16_t)algo_out->pulse_width;
    if (peak_point) *peak_point = ((float)algo_out->pickoff_x10) / 10.0f;

    if (algo_out->final_gate)
    {
        results->Uncal_dist = meas_algo_mm_to_proto_dist(algo_out->uncal_dist_mm);
        results->Cal_dist = meas_algo_mm_to_proto_dist(algo_out->cal_dist_mm);
    }
    else
    {
        results->Uncal_dist = 0;
        results->Cal_dist = 0;
    }
    (void)measure_par;
}

static void meas_sync_algo_run_with_offset(_Measure_parameter *measure_par,
                                           i2_tof_algo_out_t *algo_out,
                                           os_uint16_t wave_offset)
{
    os_uint16_t *algo_scratch = OS_NULL;
    os_uint16_t algo_scratch_count = 0;
    os_uint16_t algo_len;

    if (measure_par == OS_NULL || measure_par->buff == OS_NULL || algo_out == OS_NULL)
    {
        return;
    }
    if (wave_offset >= measure_par->get_num)
    {
        return;
    }

    algo_len = (os_uint16_t)(measure_par->get_num - wave_offset);
    memset(algo_out, 0, sizeof(*algo_out));
    if ((os_uint16_t)(wave_offset + algo_len) < MEAS_BUFF_SIZE)
    {
        algo_scratch = measure_par->buff + wave_offset + algo_len;
        algo_scratch_count = (os_uint16_t)(MEAS_BUFF_SIZE - wave_offset - algo_len);
    }

    meas_sync_algo_set_runtime_context(measure_par, wave_offset);
    meas_trace_stack("seg_algo_pre");
    i2_tof_algo_run_with_scratch(measure_par->buff + wave_offset,
                                 algo_len,
                                 algo_scratch,
                                 algo_scratch_count,
                                 algo_out);
    meas_trace_stack("seg_algo_post");
}

static void meas_sync_algo_run_current(_Measure_parameter *measure_par,
                                       i2_tof_algo_out_t *algo_out)
{
    meas_sync_algo_run_with_offset(measure_par, algo_out, 0);
}

static void meas_trace_candidates(const char *tag,
                                  os_uint8_t idx,
                                  os_uint16_t acc,
                                  const i2_tof_algo_out_t *algo_out,
                                  const i2_tof_accum_step_t *step)
{
#if MEAS_CAND_TRACE_OPEN
    int i;
    int cand_count;

    if (algo_out == OS_NULL)
    {
        return;
    }

    cand_count = (int)algo_out->candidate_count;
    if (cand_count < 0)
    {
        cand_count = 0;
    }
    if (cand_count > I2_TOF_MAX_CANDIDATES)
    {
        cand_count = I2_TOF_MAX_CANDIDATES;
    }

    MEAS_CAND_TRACE("[CAND] t=%s i=%u a=%u g=%d r=%d s=%d p=%d v=%d nz=%d md=%d m=%d th=%d z=%d sc=%d cf=%d mu=%d d=%d\r\n",
                    (tag != OS_NULL) ? tag : "seg",
                    idx,
                    acc,
                    (int)algo_out->final_gate,
                    (int)algo_out->reject_reason,
                    (int)algo_out->selected_candidate,
                    (int)algo_out->peak_index,
                    (int)algo_out->peak_val,
                    (int)algo_out->noise_max,
                    (int)algo_out->noise_med,
                    (int)algo_out->signal_margin,
                    (int)algo_out->adaptive_thr,
                    (int)algo_out->z_like_x100,
                    (int)algo_out->score,
                    (int)algo_out->confidence_x100,
                    (int)algo_out->multi_peak_ratio_x100,
                    (int)algo_out->uncal_dist_mm);

    for (i = 0; i < cand_count; i++)
    {
        MEAS_CAND_TRACE("[CANDS] i=%u n=%d c=%d p=%d v=%d sc=%d m=%d z=%d pr=%d w=%d a=%d mr=%d%s\r\n",
                        idx,
                        cand_count,
                        i,
                        (int)algo_out->cand_idx[i],
                        (int)algo_out->cand_val[i],
                        (int)algo_out->cand_score[i],
                        (int)algo_out->cand_margin[i],
                        (int)algo_out->cand_z_x100[i],
                        (int)algo_out->cand_prominence[i],
                        (int)algo_out->cand_width_x100[i],
                        (int)algo_out->cand_pk_amp[i],
                        (int)algo_out->cand_margin_ratio_x100[i],
                        (i == (int)algo_out->selected_candidate) ? " sel=1" : "");
    }

    if (step != OS_NULL)
    {
        MEAS_CAND_TRACE("[TRACK] i=%u dec=%d rs=%d st=%d dr=%d ds=%d b=%d/%d s=%d/%d gap=%d rt=%d amp=%d cs=%d tr=%d dm=%d zs=%d\r\n",
                        idx,
                        (int)step->decision,
                        (int)step->decision_reason,
                        (int)step->stable_count,
                        (int)step->drift_from_anchor,
                        (int)step->score_delta,
                        (int)step->pk_best_peak_idx,
                        (int)step->pk_best_score,
                        (int)step->pk_second_peak_idx,
                        (int)step->pk_second_score,
                        (int)step->pk_score_gap,
                        (int)step->pk_score_ratio_x100,
                        (int)step->amp_track_score,
                        (int)step->amp_score_consistency,
                        (int)step->amp_score_trend,
                        (int)step->amp_score_dominance,
                        (int)step->amp_score_z);
    }
#else
    (void)tag;
    (void)idx;
    (void)acc;
    (void)algo_out;
    (void)step;
#endif
}

static void meas_sync_algo_trace_profile(const char *tag)
{
#if I2_TOF_ALGO_PROFILE_TIMING
#if MEAS_LEGACY_CB_TRACE_OPEN
    i2_tof_algo_profile_t prof;

    /* 只在算法结束后打印一行汇总, 避免在算法内部串口输出影响分段耗时. */
    i2_tof_algo_profile_get(&prof);
    MEAS_LEGACY_CB_TRACE("[SYNC] algo_prof tag=%s total=%d setup=%d filter=%d coarse=%d noise=%d cand=%d refine=%d dist=%d gate=%d\r\n",
                         (tag != OS_NULL) ? tag : "null",
                         (long)prof.total_ms,
                         (long)prof.setup_ms,
                         (long)prof.filter_ms,
                         (long)prof.coarse_ms,
                         (long)prof.noise_ms,
                         (long)prof.candidate_ms,
                         (long)prof.refine_ms,
                         (long)prof.distance_ms,
                         (long)prof.gate_ms);
#else
    (void)tag;
#endif
#else
    (void)tag;
#endif
}

/* 流水重叠回调函数: 在 FPGA_wait_int1_high 期间跑上一段算法.
 * 参数 cb_arg 是 meas_algo_cb_ctx_t 指针, 包含 measure_par 和 algo_out.
 * 这里开启真实算法, 同时打印 algo_ms, 用于判断无硬件 FPU 时的算法耗时. */
static void meas_legacy_algo_callback(void *cb_arg)
{
    meas_algo_cb_ctx_t *ctx = (meas_algo_cb_ctx_t *)cb_arg;
    if (ctx != OS_NULL && ctx->measure_par != OS_NULL && ctx->algo_out != OS_NULL)
    {
        int32_t algo_t0;
        int32_t algo_t1;

        /* 步骤一: 开始日志不纳入 algo_ms, 避免串口输出污染算法本体计时. */
        MEAS_LEGACY_CB_TRACE("[SYNC] legacy_cb_run algo_on_prev_seg\r\n");

        /* 步骤二: 只把真实算法调用纳入 algo_ms, 分段耗时由 algo_prof 输出. */
        algo_t0 = get_system_ms();
        meas_sync_algo_run_with_offset(ctx->measure_par, ctx->algo_out, ctx->wave_offset);
        algo_t1 = get_system_ms();
        meas_sync_algo_trace_profile("legacy_cb");

        /* 步骤三: 打印算法总耗时和关键输出, 不使用浮点格式避免额外开销. */
        MEAS_LEGACY_CB_TRACE("[SYNC] legacy_cb_done algo_ms=%d dist=%d conf_x100=%d peak=%d score=%d\r\n",
                             (long)(algo_t1 - algo_t0),
                             ctx->algo_out->cal_dist_mm,
                             ctx->algo_out->confidence_x100,
                             ctx->algo_out->peak_index,
                             ctx->algo_out->score);
    }
}

static os_uint8_t meas_run_sync_stage2_pipeline(_Measure_parameter *measure_par,
                                                _Measur_res *results,
                                                float *peak_point,
                                                os_uint16_t *pulse_width,
                                                os_uint16_t *max_index,
                                                os_uint16_t *max_value,
                                                os_uint8_t *stop_reason,
                                                os_uint8_t *actual_seg_count,
                                                os_uint16_t *debug_drift,
                                                os_uint16_t *debug_anchor_pos,
                                                os_uint16_t *debug_peak_pos,
                                                os_uint16_t *debug_peak_val,
                                                os_uint16_t *debug_front_x10,
                                                os_uint16_t *debug_front_dist,
                                                os_uint16_t *debug_peak_x10,
                                                os_uint16_t *debug_peak_dist,
                                                os_uint16_t *noise_max)
{
    os_uint16_t orig_acc;
    os_uint16_t fpga_state;
    os_uint8_t seg_idx;
    os_uint8_t seg_limit;
    os_uint8_t next_started = 0;
    int32_t stage2_t0;
    int32_t algo_t0;
    int32_t algo_t1;
    int32_t algo_ms = 0;
#if MEAS_SYNC_ALGO_STATIC_CONTEXT
    i2_tof_accum_monitor_t *monitor_p = &s_meas_sync_monitor;
    i2_tof_algo_out_t *algo_out_p = &s_meas_sync_algo_out;
    i2_tof_accum_step_t *step_p = &s_meas_sync_step;
#elif MEAS_STAGE2_STATIC_ALGO_IO
    i2_tof_accum_monitor_t monitor;
    i2_tof_accum_monitor_t *monitor_p = &monitor;
    i2_tof_algo_out_t *algo_out_p = &s_meas_stage2_algo_out;
    i2_tof_accum_step_t *step_p = &s_meas_stage2_step;
#else
    i2_tof_accum_monitor_t monitor;
    i2_tof_algo_out_t algo_out;
    i2_tof_accum_step_t step;
    i2_tof_accum_monitor_t *monitor_p = &monitor;
    i2_tof_algo_out_t *algo_out_p = &algo_out;
    i2_tof_accum_step_t *step_p = &step;
#endif

    if (measure_par == OS_NULL || measure_par->buff == OS_NULL || results == OS_NULL)
    {
        return 0;
    }

    orig_acc = measure_par->acc;
    seg_limit = meas_get_seg_limit();
    measure_par->acc = MEAS_PER_SEG_ACC;
    memset(measure_par->buff, 0, sizeof(os_uint16_t) * measure_par->get_num);
#if MEAS_FPGA_SEG_TIME_RECORD_OPEN
    memset(s_meas_fpga_f1_ms, 0, sizeof(s_meas_fpga_f1_ms));
    memset(s_meas_fpga_done_ms, 0, sizeof(s_meas_fpga_done_ms));
#endif
    s_meas_fpga_last_vbr_valid = 0;
    results->Uncal_dist = 0;
    i2_tof_accum_monitor_reset(monitor_p);
    stage2_t0 = get_system_ms();

    MEAS_SYNC_TRACE("[SYNC] stage2_start orig_acc=%u seg_acc=%u seg_limit=%u stage=%u delay=%u freq=%u get=%u validate=%u\r\n",
                    orig_acc,
                    measure_par->acc,
                    seg_limit,
                    measure_par->measure_stage,
                    measure_par->delay,
                    measure_par->freq,
                    measure_par->get_num,
                    meas_is_validation_mode());
    /* 启动 seg 0: start/wait_read 分离接口, MCU 可在算法跳动间插入启动下一段 */
    meas_fpga_segment_start(measure_par, 0);

    for (seg_idx = 0; seg_idx < seg_limit; seg_idx++)
    {
        /* Step 1/4: 等 INT1 + 读 1200 点波形. seg 0 走替换写入, seg>=1 走累加写入 */
        fpga_state = meas_fpga_segment_wait_read(measure_par, 0, seg_idx);
        if (actual_seg_count) *actual_seg_count = seg_idx + 1;
        MEAS_SYNC_TRACE("[SYNC] seg_read idx=%u fpga=%u raw0=%u raw1=%u\r\n",
                        seg_idx,
                        fpga_state,
                        measure_par->buff[0],
                        measure_par->buff[1]);

        /* ----------------------------------------------------------------
         * Step 1.5/4: seg 0 段间锁频 — 保证 5 段 FPGA 工作频率严格一致.
         *
         * 背景:
         *   FPGA 协议: F1 启动后, FPGA 内部按 [freq_ll, freq_ul] 范围扫频,
         *   找到回波最强的频率锁定, 然后用该频率累加 acc 次.
         *   每段读完末尾 FPGA_data_get() 内置 FPGA_Hal_reset(), FPGA 内部
         *   寄存器和状态机全清空, 下一段 F1 时会重新扫频, 可能锁到不同频率.
         *
         * 锁频做法:
         *   seg 0 读完后, buff[0] = FPGA 这次扫频锁定的工作频率 (raw freq).
         *   把这个值写回 measure_par->freq_ul 和 freq_ll, 二者相等
         *   → FPGA 下次扫频范围 [f, f] 没得扫, 直接锁定 f.
         *   后续 seg 1..4 调用 meas_fpga_segment_start() 时, 会用
         *   measure_par->freq_ul/freq_ll 写到 FPGA 寄存器 0xAC/0xAD,
         *   于是 5 段全部用同一频率累加, 数据格式严格一致, 算法可安全决策.
         *
         * 时序:
         *   T=0..3.3s:   seg 0 启动 (扫频范围 [MEAS_STAGE2_FREQ_LOW, MEAS_STAGE2_FREQ_HIGH]) → 锁定 f0
         *   T=3.3s:      seg 0 读完, buff[0] = f0, 此处把 freq_ul = freq_ll = f0
         *   T=3.3s..6.6: seg 1 启动 (扫频范围 [f0, f0]) → 锁定 f0
         *   T=6.6s..:    seg 2/3/4 同上
         *
         * 调用方约定:
         *   meas_run_sync_stage2_pipeline 入口被外层调用前会重置
         *   measure_par.freq_ul = MEAS_STAGE2_FREQ_HIGH, freq_ll = MEAS_STAGE2_FREQ_LOW (扫频范围),
         *   所以本次锁频改写不会影响下一次测距开始时的扫频范围.
         * ---------------------------------------------------------------- */
        if (seg_idx == 0)
        {
            /* 把 FPGA 锁定的频率压扁到单值, 后续段强制复用 */
            measure_par->freq_ul = measure_par->buff[0];
            measure_par->freq_ll = measure_par->buff[0];
            MEAS_SYNC_TRACE("[SYNC] stage2_freq_locked f=%u\r\n",
                            measure_par->buff[0]);
        }

        /* Step 2/4: pipeline 重叠分支 — 读完 seg N 立即启动 seg N+1.
         *   同时 MCU 正在跳动本循环后续的算法 + 决策逻辑, 于是
         *   "FPGA 采 N+1 " 与 "MCU 算 N" 并行 → accept/reject 时能丢弃 N+1 省一段.
         *   OVERLAP=0 时走下面 Step 4/4 中的串行 next 启动分支. */
        if (MEAS_SYNC_STAGE2_OVERLAP && ((seg_idx + 1) < seg_limit))
        {
            meas_fpga_segment_start(measure_par, seg_idx + 1);
            next_started = 1;
            MEAS_SYNC_TRACE("[SYNC] seg_next_started from=%u next=%u\r\n",
                            seg_idx,
                            (os_uint8_t)(seg_idx + 1));
        }
        else
        {
            next_started = 0;
        }

#if MEAS_SYNC_SKIP_TOF_ALGO
        {
            /* Step 3/4: observation-only branch. Scan peak/noise/drift and
             * print them, but do not let the algorithm decide stop/continue. */
            _Max_res seg_res = Maximum_search(measure_par->buff, MEAS_STAGE2_SEARCH_START, measure_par->get_num, 20);
            os_uint16_t cur_pos = seg_res.max.index;
            os_uint16_t cur_val = seg_res.max.value;
            os_uint16_t cur_noise_max = 0;
            os_uint16_t ni;

            for (ni = 200; ni < measure_par->get_num; ni++)
            {
                if ((ni + 20U < cur_pos) || (ni > cur_pos + 20U))
                {
                    if (measure_par->buff[ni] > cur_noise_max)
                    {
                        cur_noise_max = measure_par->buff[ni];
                    }
                }
            }

            if (seg_idx == 0)
            {
                if (debug_anchor_pos) *debug_anchor_pos = cur_pos;
                if (debug_drift) *debug_drift = 0;
            }
            else if (debug_anchor_pos && debug_drift)
            {
                os_uint16_t anchor = *debug_anchor_pos;
                *debug_drift = (cur_pos > anchor) ? (cur_pos - anchor) : (anchor - cur_pos);
            }

            if (max_index) *max_index = cur_pos;
            if (max_value) *max_value = cur_val;
            if (debug_peak_pos) *debug_peak_pos = cur_pos;
            if (debug_peak_val) *debug_peak_val = cur_val;
            if (noise_max) *noise_max = cur_noise_max;
            results->Uncal_dist = 0;

            MEAS_SYNC_TRACE("[SYNC] seg_algo_skip idx=%u acc_total=%u peak=%u val=%u noise=%u drift=%u\r\n",
                            seg_idx,
                            meas_sync_algo_acc_total(seg_idx),
                            cur_pos,
                            cur_val,
                            cur_noise_max,
                            debug_drift ? *debug_drift : 0);
            meas_trace_stack("seg_algo_skip");
        }
#else
        /* Step 3/4: full algorithm branch. Run algo on current accumulated
         * wave, update monitor state, then decide continue / accept / reject. */
        algo_t0 = get_system_ms();
        meas_sync_algo_run_current(measure_par, algo_out_p);
        algo_t1 = get_system_ms();
        algo_ms = algo_t1 - algo_t0;
        meas_sync_algo_trace_profile("seg_algo");
        i2_tof_accum_monitor_update(monitor_p,
                                    algo_out_p,
                                    seg_idx,
                                    meas_sync_algo_acc_total(seg_idx),
                                    step_p);
        MEAS_SYNC_TRACE("[SYNC] seg_algo idx=%u algo_ms=%d gate=%d rej=%d peak=%d val=%d score=%d cand=%d z=%d margin=%d thr=%d dist_mm=%d multi=%d\r\n",
                        seg_idx,
                        (long)algo_ms,
                        (int)algo_out_p->final_gate,
                        (int)algo_out_p->reject_reason,
                        (int)algo_out_p->peak_index,
                        (int)algo_out_p->peak_val,
                        (int)algo_out_p->score,
                        (int)algo_out_p->candidate_count,
                        (int)algo_out_p->z_like_x100,
                        (int)algo_out_p->signal_margin,
                        (int)algo_out_p->adaptive_thr,
                        (int)algo_out_p->uncal_dist_mm,
                        (int)algo_out_p->multi_peak_ratio_x100);
        MEAS_SYNC_TRACE("[SYNC] seg_monitor idx=%u decision=%d reason=%d stable=%d drift=%d score_delta=%d rej_code=%d\r\n",
                        seg_idx,
                        (int)step_p->decision,
                        (int)step_p->decision_reason,
                        (int)step_p->stable_count,
                        (int)step_p->drift_from_anchor,
                        (int)step_p->score_delta,
                        (int)step_p->reject_code);

#if !MEAS_SYNC_STAGE2_COMMIT_ON_ACCEPT_ONLY
        meas_sync_algo_apply_result(measure_par,
                                    algo_out_p,
                                    results,
                                    peak_point,
                                    pulse_width,
                                    max_index,
                                    max_value,
                                    debug_peak_pos,
                                    debug_peak_val,
                                    debug_front_x10,
                                    debug_front_dist,
                                    debug_peak_x10,
                                    debug_peak_dist);
#else
        if (debug_peak_pos) *debug_peak_pos = (os_uint16_t)algo_out_p->peak_index;
        if (debug_peak_val) *debug_peak_val = (os_uint16_t)algo_out_p->peak_val;
        meas_sync_algo_export_points(algo_out_p,
                                     debug_front_x10,
                                     debug_front_dist,
                                     debug_peak_x10,
                                     debug_peak_dist);
        if (max_index) *max_index = (os_uint16_t)algo_out_p->peak_index;
        if (max_value) *max_value = (os_uint16_t)algo_out_p->peak_val;
#endif
        if (debug_anchor_pos) *debug_anchor_pos = (os_uint16_t)monitor_p->anchor_peak_idx;
        if (debug_drift) *debug_drift = (os_uint16_t)(step_p->drift_from_anchor < 0 ? -step_p->drift_from_anchor : step_p->drift_from_anchor);
        if (noise_max) *noise_max = (os_uint16_t)algo_out_p->noise_max;

        /* v8.69: 极简化外壳 - mon 是唯一权威.
         * algo 核已经处理 in_range / saturation / 头部跳过.
         * MCU 这里只翻译 mon decision: ACCEPT 出距离, REJECT 拒绝, CONTINUE 继续累.
         * 16-bit 累加器溢出由 algo 核自己看 (波形已经饱和), 不再做 ovf_guard 旁路.
         */
        if (step_p->decision == I2_ACCUM_DECISION_ACCEPT)
        {
            if (stop_reason) *stop_reason = MEAS_STOP_REASON_STAGE2_EARLY;
            meas_sync_algo_apply_result(measure_par,
                                        algo_out_p,
                                        results,
                                        peak_point,
                                        pulse_width,
                                        max_index,
                                        max_value,
                                        debug_peak_pos,
                                        debug_peak_val,
                                        debug_front_x10,
                                        debug_front_dist,
                                        debug_peak_x10,
                                        debug_peak_dist);
            if (next_started)
            {
                MEAS_SYNC_TRACE("[SYNC] seg_accept_cancel_next idx=%u\r\n", seg_idx);
                FPGA_Hal_reset();
                next_started = 0;
            }
            MEAS_SYNC_TRACE("[SYNC] stage2_accept idx=%u actual=%u total_ms=%d last_algo_ms=%d uncal=%u peak=%u stop=%u\r\n",
                            seg_idx,
                            actual_seg_count ? *actual_seg_count : 0,
                            (long)(get_system_ms() - stage2_t0),
                            (long)algo_ms,
                            results->Uncal_dist,
                            meas_peak_height_norm100(debug_peak_val ? *debug_peak_val : 0,
                                                  noise_max ? *noise_max : 0,
                                                  meas_sync_algo_acc_total(seg_idx)),
                            stop_reason ? *stop_reason : 0);
            meas_stage2_time_log("accept",
                                 actual_seg_count ? *actual_seg_count : 0,
                                 get_system_ms() - stage2_t0,
                                 algo_ms,
                                 results->Uncal_dist,
                                 meas_peak_height_norm100(debug_peak_val ? *debug_peak_val : 0,
                                                       noise_max ? *noise_max : 0,
                                                       meas_sync_algo_acc_total(seg_idx)),
                                 stop_reason ? *stop_reason : 0);
            measure_par->acc = orig_acc;
            return 1;
        }
        if (step_p->decision == I2_ACCUM_DECISION_REJECT)
        {
            if (stop_reason) *stop_reason = MEAS_STOP_REASON_STAGE2_REJECT;
            results->Uncal_dist = 0;
            results->Cal_dist = 0;
            if (next_started)
            {
                MEAS_SYNC_TRACE("[SYNC] seg_reject_cancel_next idx=%u\r\n", seg_idx);
                FPGA_Hal_reset();
                next_started = 0;
            }
            MEAS_SYNC_TRACE("[SYNC] stage2_reject idx=%u actual=%u last_algo_ms=%d reason=%d\r\n",
                            seg_idx,
                            actual_seg_count ? *actual_seg_count : 0,
                            (long)algo_ms,
                            (int)step_p->decision_reason);
            measure_par->acc = orig_acc;
            return 1;
        }
#endif

        /* Step 4/4: OVERLAP=0 串行模式 — 算法决策后才启动 next.
         *   调试场景使用, 生产默认 OVERLAP=1 走上面 Step 2 重叠分支. */
        if ((!MEAS_SYNC_STAGE2_OVERLAP) && ((seg_idx + 1) < seg_limit))
        {
            meas_fpga_segment_start(measure_par, seg_idx + 1);
            MEAS_SYNC_TRACE("[SYNC] seg_next_started from=%u next=%u\r\n",
                            seg_idx,
                            (os_uint8_t)(seg_idx + 1));
        }
    }

    /* Step 4/4: no segment triggered early stop, so finish as full-run exit. */
    if (stop_reason && *stop_reason == MEAS_STOP_REASON_NONE)
    {
        *stop_reason = MEAS_STOP_REASON_STAGE2_FULL;
    }
    results->Uncal_dist = 0;
    results->Cal_dist = 0;
    measure_par->acc = orig_acc;
    MEAS_SYNC_TRACE("[SYNC] stage2_full actual=%u total_ms=%d last_algo_ms=%d uncal=%u peak=%u stop=%u\r\n",
                    actual_seg_count ? *actual_seg_count : 0,
                    (long)(get_system_ms() - stage2_t0),
                    (long)algo_ms,
                    results->Uncal_dist,
                    meas_peak_height_norm100(debug_peak_val ? *debug_peak_val : 0,
                                          noise_max ? *noise_max : 0,
                                          actual_seg_count ? (os_uint16_t)(*actual_seg_count * MEAS_PER_SEG_ACC) : 0),
                    stop_reason ? *stop_reason : 0);
    meas_stage2_time_log("full",
                         actual_seg_count ? *actual_seg_count : 0,
                         get_system_ms() - stage2_t0,
                         algo_ms,
                         results->Uncal_dist,
                         meas_peak_height_norm100(debug_peak_val ? *debug_peak_val : 0,
                                               noise_max ? *noise_max : 0,
                                               actual_seg_count ? (os_uint16_t)(*actual_seg_count * MEAS_PER_SEG_ACC) : 0),
                         stop_reason ? *stop_reason : 0);
    return 1;
}

static os_uint8_t meas_run_stage2_fpga_timing_only(_Measure_parameter *measure_par,
                                                   os_uint8_t *actual_seg_count)
{
    os_uint16_t orig_acc;
    os_uint16_t fpga_state;
    os_uint8_t seg_idx;
    os_uint8_t seg_limit;
    int32_t total_start_ms;
    int32_t total_done_ms;

    if (measure_par == OS_NULL || measure_par->buff == OS_NULL)
    {
        return 0;
    }

    /* Current stage2 execution order in this function:
     * 1. Save original stage2 acc, switch to segmented acc=100, clear buff,
     *    and reset result/monitor state.
     * 2. Acquire one segment at a time.
     *    - Current debug build: use Measured_part_one_seg() so one call does
     *      the whole segment start + wait + read flow.
     *    - Full pipeline build: start/wait/read can be split for overlap.
     * 3. After each segment, inspect the accumulated wave.
     *    - Current debug build: observation only, no accept/reject commit.
     *    - Full algorithm build: run algo + monitor and decide continue /
     *      accept / reject.
     * 4. If no early stop happens, exit through stage2_full.
     */
    orig_acc = measure_par->acc;
    seg_limit = meas_get_seg_limit();
    measure_par->acc = MEAS_PER_SEG_ACC;
    memset(measure_par->buff, 0, sizeof(os_uint16_t) * measure_par->get_num);
#if MEAS_FPGA_SEG_TIME_RECORD_OPEN
    memset(s_meas_fpga_f1_ms, 0, sizeof(s_meas_fpga_f1_ms));
    memset(s_meas_fpga_done_ms, 0, sizeof(s_meas_fpga_done_ms));
#endif

    total_start_ms = get_system_ms();
    MEAS_SYNC_TRACE("[SYNC] stage2_fpga_timing_start orig_acc=%u seg_acc=%u seg_limit=%u stage=%u delay=%u freq=%u get=%u t0_ms=%d\r\n",
                    orig_acc,
                    measure_par->acc,
                    seg_limit,
                    measure_par->measure_stage,
                    measure_par->delay,
                    measure_par->freq,
                    measure_par->get_num,
                    (long)total_start_ms);

    for (seg_idx = 0; seg_idx < seg_limit; seg_idx++)
    {
        meas_fpga_segment_start(measure_par, seg_idx);
        fpga_state = meas_fpga_segment_wait_read(measure_par, 0, seg_idx);
        if (actual_seg_count) *actual_seg_count = seg_idx + 1;
        MEAS_SYNC_TRACE("[SYNC] stage2_fpga_timing_seg idx=%u fpga=%u raw0=%u raw1=%u\r\n",
                        seg_idx,
                        fpga_state,
                        measure_par->buff[0],
                        measure_par->buff[1]);
    }

    measure_par->acc = orig_acc;
    total_done_ms = get_system_ms();
    MEAS_SYNC_TRACE("[SYNC] stage2_fpga_timing_done actual=%u total_ms=%d\r\n",
                    actual_seg_count ? *actual_seg_count : 0,
                    (long)(total_done_ms - total_start_ms));
    return 1;
}
#endif

/**
 *  �� �� �� : MCU��FpgaͨѶЭ��
 *  ��    �� : os_uint8_t addr �Ĵ�����ַ
 *          :  os_uint16_t reg �Ĵ���ֵ16λ
 
 */
void FPGA_Send_unsaturation_protocol(os_uint8_t addr, os_uint16_t reg)
{
	MEAS_SYNC_TRACE_D("[FPGA_REG] addr=0x%02x val=%u int1=%u\r\n",
                    addr,
                    reg,
                    FPGA_read_state());
	FPGA_send_byte(0xD0);
	FPGA_send_byte(addr);
	FPGA_send_byte(reg & 0xFF);
	FPGA_send_byte((reg >> 8) & 0xFF);
  FPGA_send_byte(0xDA);
	MEAS_SYNC_TRACE_D("[FPGA_REG] done addr=0x%02x val=%u int1=%u\r\n",
                    addr,
                    reg,
                    FPGA_read_state());
}

void calculate_fx(os_uint16_t meas_buff[], uint16_t  BUFF_SIZE, uint16_t max_pos) {
    // ���� meas_buff ������ fx
        
    double a[7]={0.137882,	0.167652,	0.206824,	0.245995,	0.250695,	0.180187,	0.070508};
	uint16_t i =0;
	if(max_pos<50)
		max_pos=50;
	
    for (i=max_pos-50; i < max_pos+50; i++) {
		
		if(i>=BUFF_SIZE) break;
		
        double fx = 0.0;
        
        // ������ʽ�е�ϵ���Ͷ�Ӧ����������
        for (uint16_t j = 0; j < 7; j++) {
            if ((i + j) < BUFF_SIZE) {
                fx += a[j] * meas_buff[i + j];
            }
        }

        // ���������洢�� meas_buff[i]
        meas_buff[i] = (os_uint16_t)fx;  // ת��Ϊ uint16_t ���ʹ洢
    }
}


/**
 *  �� �� �� : ����һ�ξ���
 *  ��    �� : (in) meas_par  �����������ýṹ
 *           : (in) work_mode FPGA����ģʽ //Э��: 0- ��ͨģʽ; 1- �����ݻ�ȡģʽ
 *  �� �� ֵ : �����ݻ�ȡģʽ�¿ɷ�������ֵ��λ
 */
os_uint16_t Measured_part_one(_Measure_parameter *meas_par, os_uint8_t work_mode)
{
    os_uint16_t Max_peak = 0;
    CONFIG_PARAMS *bias_cfg = get_config_params();
    os_uint16_t rx_set = (os_uint16_t)(MEAS_BIAS_APD(meas_par->measure_stage, meas_par->rx_pwm) + APD_adj_value);
    os_uint16_t tx_set = MEAS_BIAS_LD(meas_par->measure_stage, meas_par->tx_pwm);
//	float mcu_temp=0;
//	mcu_temp = read_temperature();
//	temp_mcu_data = mcu_temp;
//	//printf("mcu_temp %f\n",mcu_temp);
//	meas_par->rx_pwm += (mcu_temp -30)*1.2/1.1f;
//	if(meas_par->rx_pwm>240)
//		meas_par->rx_pwm = 240;
//	if(meas_par->rx_pwm<50)
//		meas_par->rx_pwm =50;
//	APD_PWM_data = meas_par->rx_pwm;
	//printf("LD_adj_value %d\n", LD_adj_value);
    if(meas_par->measure_stage != 2)
    {
        tx_set = (os_uint16_t)(tx_set + LD_adj_value);
    }
    APD_Vol_contr(rx_set);
	if(meas_par->measure_stage == 2)
	{
		DAC_Voltage_OutPut(tx_set);
	}
	else
	{
		DAC_Voltage_OutPut(tx_set);
	}
	
//	printf("rx_pwm %d\n", meas_par->rx_pwm);
    MEAS_LEGACY_TRACE("[LEGACY] meas_one_start stage=%u work=%u rx=%u tx=%u freq=%u acc=%u delay=%u get=%u txw=%u thr=%u range=%u-%u\r\n",
                      meas_par->measure_stage,
                      work_mode,
                      meas_par->rx_pwm,
                      meas_par->tx_pwm,
                      meas_par->freq,
                      meas_par->acc,
                      meas_par->delay,
                      meas_par->get_num,
                      meas_par->tx_width,
                      meas_par->pre_fpga_thr,
                      meas_par->freq_ll,
                      meas_par->freq_ul);
	if(meas_par->measure_stage == 1)
	{

		delay_ms(30);
	}
	else
	{
		delay_ms(15);
	}
	APD_vol_data=Get_APD_VBR(); 
	LD_vol_data=Get_LD_VBR(); 
    MEAS_SYNC_TRACE("[SYNC] bias_compare tag=one stage=%u rx_cfg=%u tx_cfg=%u rx_set=%u tx_set=%u apd_adj=%d ld_adj=%d apd_v=%u ld_v=%u cfg_apd=%u,%u,%u cfg_ld=%u,%u,%u\r\n",
                    meas_par->measure_stage,
                    meas_par->rx_pwm,
                    meas_par->tx_pwm,
                    rx_set,
                    tx_set,
                    (int)APD_adj_value,
                    (int)LD_adj_value,
                    APD_vol_data,
                    LD_vol_data,
                    bias_cfg->APD_Pwm[0],
                    bias_cfg->APD_Pwm[1],
                    bias_cfg->APD_Pwm[2],
                    bias_cfg->LD_Pwm[0],
                    bias_cfg->LD_Pwm[1],
                    bias_cfg->LD_Pwm[2]);
    MEAS_LEGACY_TRACE("[LEGACY] meas_one_bias stage=%u apd_v=%u ld_v=%u\r\n",
                      meas_par->measure_stage,
                      APD_vol_data,
                      LD_vol_data);
//	printf("APD_vol_data %d\n", APD_vol_data);
	FPGA_Hal_reset();
#if MEAS_USE_SYNC_TOF_ALGO
    if (!meas_wait_fpga_idle("one", 0))
        return 0;
#else
    while(FPGA_read_state() == 1);
#endif
    MEAS_LEGACY_TRACE("[LEGACY] fpga_idle stage=%u int1=%u\r\n",
                      meas_par->measure_stage,
                      FPGA_read_state());

    FPGA_Send_unsaturation_protocol(0xA1, meas_par->delay);
	
	FPGA_Send_unsaturation_protocol(0xA3, meas_par->freq);
	
    FPGA_Send_unsaturation_protocol(0xA4, meas_par->acc);
	if(MEAS_TX_WIDTH_SHOULD_SEND_A5(meas_par->measure_stage))
		FPGA_Send_unsaturation_protocol(0xA5, meas_par->tx_width);
	
    FPGA_Send_unsaturation_protocol(0xA7, meas_par->Thre_jude_num);//�ӳ�������
	FPGA_Send_unsaturation_protocol(0xA8, meas_par->pre_fpga_thr);//
	FPGA_Send_unsaturation_protocol(0xAb, 0);  
	FPGA_Send_unsaturation_protocol(0xAc, meas_par->freq_ul);//��Ƶ����
	FPGA_Send_unsaturation_protocol(0xAd, meas_par->freq_ll);//��Ƶ����
	FPGA_Send_unsaturation_protocol(0xB0, meas_par->acc_lower);//累加下限,FPGA 0xB0;0=不限,==acc=锁累加
	FPGA_Send_unsaturation_protocol(0xAf, 35000); //��Ƶ�ȴ�ʱ�䵥λ1/70M
    MEAS_LEGACY_TRACE("[LEGACY] fpga_regs stage=%u A1=%u A3=%u A4=%u A5=%u A7=%u A8=%u AC=%u AD=%u AF=35000\r\n",
                      meas_par->measure_stage,
                      meas_par->delay,
                      meas_par->freq,
                      meas_par->acc,
                      meas_par->tx_width,
                      meas_par->Thre_jude_num,
                      meas_par->pre_fpga_thr,
                      meas_par->freq_ul,
                      meas_par->freq_ll);
	
	//FPGA_Send_unsaturation_protocol(0xa0, 0x0001);
	
    FPGA_send_byte(0xF1); //��һ����
    MEAS_LEGACY_TRACE("[LEGACY] fpga_f1_sent stage=%u int1=%u\r\n",
                      meas_par->measure_stage,
                      FPGA_read_state());
    
    delay_ms(1);
#if MEAS_USE_SYNC_TOF_ALGO
    MEAS_SYNC_TRACE_D("[SYNC] meas_one_pre_get work=%u n=%u stage=%u\r\n",
                    work_mode, meas_par->get_num, meas_par->measure_stage);
#endif
    if(!work_mode)
				Max_peak = FPGA_data_get(meas_par->buff, meas_par->get_num);
    else
        Max_peak = FPGA_Multi_data_get(meas_par->buff, meas_par->get_num);
#if MEAS_USE_SYNC_TOF_ALGO
    MEAS_SYNC_TRACE_D("[SYNC] meas_one_post_get peak=%u b0=%u b1=%u\r\n",
                    Max_peak, meas_par->buff[0], meas_par->buff[1]);
#endif
    MEAS_LEGACY_TRACE("[LEGACY] meas_one_done stage=%u peak=%u raw0=%u raw1=%u raw2=%u raw10=%u raw100=%u raw1199=%u\r\n",
                      meas_par->measure_stage,
                      Max_peak,
                      meas_par->buff[0],
                      meas_par->buff[1],
                      meas_par->buff[2],
                      (meas_par->get_num > 10) ? meas_par->buff[10] : 0,
                      (meas_par->get_num > 100) ? meas_par->buff[100] : 0,
                      (meas_par->get_num > 1199) ? meas_par->buff[1199] : 0);
    return Max_peak;
}

#if 0   /* refactor v1 (2026-05-16): 本函数不再被调用, 屏蔽不编译. 备份 .bak_refactor_v1 */
/**
 *  函 数 名 : Measured_part_one_seg  (Step C: 软分段累加版)
 *  描    述 : 类似 Measured_part_one, 但根据 seg_idx 决定行为:
 *             - seg_idx == 0: 走 FPGA_data_get  (替换接收, 等同 Measured_part_one)
 *             - seg_idx >= 1: 跳 HV 等稳延时, 走 FPGA_data_get_acc (累加接收)
 *             调用方需保证连续多次调用同一 stage 内 (measure_stage 不变),
 *             首次调用前 buff 已清零或先调 Measured_part_one 替换初值.
 *  参    数 : (in) meas_par   测量参数 (acc 应为单段累加次数, 如 100)
 *           : (in) work_mode  0/1 = single/multi data_get, 与 Measured_part_one 一致
 *           : (in) seg_idx    当前段索引 (0-based)
 *  返 回 值 : Max_peak (FPGA 内部状态)
 *  注    意 : work_mode==1 (multi) 累加分支当前未实现, 复用 single 累加路径.
 */
os_uint16_t Measured_part_one_seg(_Measure_parameter *meas_par,
                                  os_uint8_t work_mode,
                                  os_uint8_t seg_idx)
{
    os_uint16_t Max_peak = 0;

    APD_Vol_contr(meas_par->rx_pwm + APD_adj_value);
    if (meas_par->measure_stage == 2)
        DAC_Voltage_OutPut(MEAS_BIAS_LD(meas_par->measure_stage, meas_par->tx_pwm));
    else
        DAC_Voltage_OutPut(meas_par->tx_pwm + LD_adj_value);

    /* Step C: 仅第 1 段重等 HV, 后续段 HV 已稳, 跳 delay 省 ~15ms × (n-1) */
    if (seg_idx == 0)
    {
        if (meas_par->measure_stage == 1)
            delay_ms(30);
        else
            delay_ms(15);
    }

    APD_vol_data = Get_APD_VBR();
    LD_vol_data  = Get_LD_VBR();
    FPGA_Hal_reset();
#if MEAS_USE_SYNC_TOF_ALGO
    if (!meas_wait_fpga_idle("seg_legacy", seg_idx))
        return 0;
#else
    while (FPGA_read_state() == 1);
#endif

    FPGA_Send_unsaturation_protocol(0xA1, meas_par->delay);
    FPGA_Send_unsaturation_protocol(0xA3, meas_par->freq);
    FPGA_Send_unsaturation_protocol(0xA4, meas_par->acc);
    if (MEAS_TX_WIDTH_SHOULD_SEND_A5(meas_par->measure_stage))
        FPGA_Send_unsaturation_protocol(0xA5, meas_par->tx_width);
    FPGA_Send_unsaturation_protocol(0xA7, meas_par->Thre_jude_num);
    FPGA_Send_unsaturation_protocol(0xA8, meas_par->pre_fpga_thr);
    FPGA_Send_unsaturation_protocol(0xAb, 0);
    FPGA_Send_unsaturation_protocol(0xAc, meas_par->freq_ul);
    FPGA_Send_unsaturation_protocol(0xAd, meas_par->freq_ll);
    FPGA_Send_unsaturation_protocol(0xB0, meas_par->acc_lower);/* 累加下限,FPGA 0xB0;0=不限,==acc=锁累加 */
    FPGA_Send_unsaturation_protocol(0xAf, 35000);

    FPGA_send_byte(0xF1);
    delay_ms(1);

    /* Step C: 接收模式按段位置选择
     *   seg_idx == 0: 替换接收 (FPGA_data_get / FPGA_Multi_data_get)
     *   seg_idx >= 1: 累加接收 (FPGA_data_get_acc), 累加进同一 buff
     */
    if (seg_idx == 0)
    {
        if (!work_mode)
            Max_peak = FPGA_data_get(meas_par->buff, meas_par->get_num);
        else
            Max_peak = FPGA_Multi_data_get(meas_par->buff, meas_par->get_num);
    }
    else
    {
        Max_peak = FPGA_data_get_acc(meas_par->buff, meas_par->get_num);
    }

    return Max_peak;
}
#endif  /* refactor v1: Measured_part_one_seg 屏蔽闭合 */

#if MEAS_USE_SYNC_TOF_ALGO
static void meas_fpga_segment_start(_Measure_parameter *meas_par, os_uint8_t seg_idx)
{
    CONFIG_PARAMS *bias_cfg = get_config_params();
    os_uint16_t rx_set = (os_uint16_t)(MEAS_BIAS_APD(meas_par->measure_stage, meas_par->rx_pwm) + APD_adj_value);
    os_uint16_t tx_set = MEAS_BIAS_LD(meas_par->measure_stage, meas_par->tx_pwm);

    if (meas_par->measure_stage != 2)
    {
        tx_set = (os_uint16_t)(tx_set + LD_adj_value);
    }

    /* === 累加下限 / 锁频联动 (B+C 方案) ===
     *   1) 默认 acc_lower 已在 stage 初始化时赋 0, 这里再钳位一次, 防止野值
     *   2) 锁频路径: freq_ul == freq_ll 表示 MCU 主动锁频, 此时累加也锁死,
     *      把 acc_lower 设成等于 acc, FPGA 内 measure_stop 早停永远不命中
     *   3) acc_lower > acc 时也钳到 acc, 避免硬件被卡住 */
    if (meas_par->freq_ul != 0
        && meas_par->freq_ul == meas_par->freq_ll)
    {
        meas_par->acc_lower = meas_par->acc;
    }
    if (meas_par->acc_lower > meas_par->acc)
    {
        meas_par->acc_lower = meas_par->acc;
    }
    MEAS_SYNC_TRACE("[SYNC] fpga_start seg=%u stage=%u acc=%u delay=%u freq=%u txw=%u rx_set=%u tx_set=%u rx_cfg=%u tx_cfg=%u\r\n",
                    seg_idx,
                    meas_par->measure_stage,
                    meas_par->acc,
                    meas_par->delay,
                    meas_par->freq,
                    meas_par->tx_width,
                    rx_set,
                    tx_set,
                    meas_par->rx_pwm,
                    meas_par->tx_pwm);
    APD_Vol_contr(rx_set);
    MEAS_SYNC_TRACE_D("[SYNC] fpga_apd_done seg=%u apd_set=%u adj=%d\r\n",
                    seg_idx,
                    rx_set,
                    (int)APD_adj_value);
    if (meas_par->measure_stage == 2)
    {
        DAC_Voltage_OutPut(tx_set);
        MEAS_SYNC_TRACE_D("[SYNC] dac2_done s=%u tx=%u\r\n",
                        seg_idx,
                        tx_set);
    }
    else
    {
        DAC_Voltage_OutPut(tx_set);
        MEAS_SYNC_TRACE_D("[SYNC] fpga_dac_done seg=%u tx_set=%u stage=%u adj=%d\r\n",
                        seg_idx,
                        tx_set,
                        meas_par->measure_stage,
                        (int)LD_adj_value);
    }

    if (seg_idx == 0)
    {
        if (meas_par->measure_stage == 1)
            delay_ms(30);
        else
            delay_ms(15);
    }
    MEAS_SYNC_TRACE_D("[SYNC] fpga_bias_delay_done seg=%u stage=%u\r\n",
                    seg_idx,
                    meas_par->measure_stage);

    APD_vol_data = Get_APD_VBR();
    LD_vol_data  = Get_LD_VBR();
    s_meas_fpga_last_apd_v = APD_vol_data;
    s_meas_fpga_last_ld_v = LD_vol_data;
    s_meas_fpga_last_vbr_valid = 1;
    MEAS_SYNC_TRACE("[SYNC] bias_compare tag=seg idx=%u stage=%u rx_cfg=%u tx_cfg=%u rx_set=%u tx_set=%u apd_adj=%d ld_adj=%d apd_v=%u ld_v=%u cfg_apd=%u,%u,%u cfg_ld=%u,%u,%u\r\n",
                    seg_idx,
                    meas_par->measure_stage,
                    meas_par->rx_pwm,
                    meas_par->tx_pwm,
                    rx_set,
                    tx_set,
                    (int)APD_adj_value,
                    (int)LD_adj_value,
                    APD_vol_data,
                    LD_vol_data,
                    bias_cfg->APD_Pwm[0],
                    bias_cfg->APD_Pwm[1],
                    bias_cfg->APD_Pwm[2],
                    bias_cfg->LD_Pwm[0],
                    bias_cfg->LD_Pwm[1],
                    bias_cfg->LD_Pwm[2]);
    MEAS_SYNC_TRACE_D("[SYNC] fpga_vbr seg=%u apd_v=%u ld_v=%u\r\n",
                    seg_idx,
                    APD_vol_data,
                    LD_vol_data);
    FPGA_Hal_reset();
    MEAS_SYNC_TRACE_D("[SYNC] fpga_reset_done seg=%u\r\n", seg_idx);
    if (!meas_wait_fpga_idle("seg_start", seg_idx))
        return;
    MEAS_SYNC_TRACE_D("[SYNC] fpga_idle_done seg=%u\r\n", seg_idx);

    FPGA_Send_unsaturation_protocol(0xA1, meas_par->delay);
    MEAS_SYNC_TRACE_D("[SYNC] fpga_reg seg=%u addr=0xA1 val=%u\r\n", seg_idx, meas_par->delay);
    FPGA_Send_unsaturation_protocol(0xA3, meas_par->freq);
    MEAS_SYNC_TRACE_D("[SYNC] fpga_reg seg=%u addr=0xA3 val=%u\r\n", seg_idx, meas_par->freq);
    FPGA_Send_unsaturation_protocol(0xA4, meas_par->acc);
    MEAS_SYNC_TRACE_D("[SYNC] fpga_reg seg=%u addr=0xA4 val=%u\r\n", seg_idx, meas_par->acc);
    if (MEAS_TX_WIDTH_SHOULD_SEND_A5(meas_par->measure_stage))
    {
        FPGA_Send_unsaturation_protocol(0xA5, meas_par->tx_width);
        MEAS_SYNC_TRACE_D("[SYNC] fpga_reg seg=%u addr=0xA5 val=%u\r\n", seg_idx, meas_par->tx_width);
    }
    FPGA_Send_unsaturation_protocol(0xA7, meas_par->Thre_jude_num);
    MEAS_SYNC_TRACE_D("[SYNC] fpga_reg seg=%u addr=0xA7 val=%u\r\n", seg_idx, meas_par->Thre_jude_num);
    FPGA_Send_unsaturation_protocol(0xA8, meas_par->pre_fpga_thr);
    MEAS_SYNC_TRACE_D("[SYNC] fpga_reg seg=%u addr=0xA8 val=%u\r\n", seg_idx, meas_par->pre_fpga_thr);
    FPGA_Send_unsaturation_protocol(0xAb, 0);
    MEAS_SYNC_TRACE_D("[SYNC] fpga_reg seg=%u addr=0xAB val=0\r\n", seg_idx);
    FPGA_Send_unsaturation_protocol(0xAc, meas_par->freq_ul);
    MEAS_SYNC_TRACE_D("[SYNC] fpga_reg seg=%u addr=0xAC val=%u\r\n", seg_idx, meas_par->freq_ul);
    FPGA_Send_unsaturation_protocol(0xAd, meas_par->freq_ll);
    MEAS_SYNC_TRACE_D("[SYNC] fpga_reg seg=%u addr=0xAD val=%u\r\n", seg_idx, meas_par->freq_ll);
    FPGA_Send_unsaturation_protocol(0xB0, meas_par->acc_lower);/* 累加下限 */
    MEAS_SYNC_TRACE_D("[SYNC] fpga_reg seg=%u addr=0xB0 val=%u\r\n", seg_idx, meas_par->acc_lower);
    FPGA_Send_unsaturation_protocol(0xAf, 35000);
    MEAS_SYNC_TRACE_D("[SYNC] fpga_reg seg=%u addr=0xAF val=35000\r\n", seg_idx);

    FPGA_send_byte(0xF1);
#if MEAS_FPGA_SEG_TIME_RECORD_OPEN
    if (seg_idx < MEAS_MAX_SEG)
    {
        s_meas_fpga_f1_ms[seg_idx] = get_system_ms();
    }
#endif
    delay_ms(1);
    MEAS_SYNC_TRACE("[SYNC] fpga_f1_sent seg=%u rx_set=%u tx_set=%u apd_v=%u ld_v=%u f1_ms=%d period_ms=%d\r\n",
                    seg_idx,
                    rx_set,
                    tx_set,
                    APD_vol_data,
                    LD_vol_data,
                    (long)((seg_idx < MEAS_MAX_SEG) ? s_meas_fpga_f1_ms[seg_idx] : 0),
                    (long)((seg_idx > 0 && seg_idx < MEAS_MAX_SEG) ?
                           (s_meas_fpga_f1_ms[seg_idx] - s_meas_fpga_f1_ms[seg_idx - 1]) : 0));
}

static os_uint16_t meas_fpga_segment_wait_read(_Measure_parameter *meas_par,
                                               os_uint8_t work_mode,
                                               os_uint8_t seg_idx)
{
    os_uint16_t max_peak;
#if MEAS_FPGA_SEG_TIME_RECORD_OPEN
    int32_t done_ms;
    int32_t start_ms = (seg_idx < MEAS_MAX_SEG) ? s_meas_fpga_f1_ms[seg_idx] : 0;
#endif
#if MEAS_FPGA_PROBE_OPEN
    os_uint16_t probe_old[sizeof(s_meas_probe_idx) / sizeof(s_meas_probe_idx[0])];
    os_uint8_t probe_i;
    for (probe_i = 0; probe_i < (sizeof(s_meas_probe_idx) / sizeof(s_meas_probe_idx[0])); probe_i++)
    {
        os_uint16_t idx = s_meas_probe_idx[probe_i];
        probe_old[probe_i] = (idx < meas_par->get_num) ? meas_par->buff[idx] : 0;
    }
#endif

    if (seg_idx == 0)
    {
        if (!work_mode)
            max_peak = FPGA_data_get(meas_par->buff, meas_par->get_num);
        else
            max_peak = FPGA_Multi_data_get(meas_par->buff, meas_par->get_num);
    }
    else
    {
        max_peak = FPGA_data_get_acc(meas_par->buff, meas_par->get_num);
    }

#if MEAS_FPGA_SEG_TIME_RECORD_OPEN
    done_ms = get_system_ms();
    if (seg_idx < MEAS_MAX_SEG)
    {
        s_meas_fpga_done_ms[seg_idx] = done_ms;
    }
#endif
    MEAS_SYNC_TRACE("[SYNC] fpga_acq_time seg=%u acc=%u freq=%u f1_ms=%d done_ms=%d acq_ms=%d gap_after_prev_ms=%d raw0=%u raw1=%u peak=%u\r\n",
                    seg_idx,
                    meas_par->acc,
                    meas_par->freq,
                    (long)start_ms,
                    (long)done_ms,
                    (long)(done_ms - start_ms),
                    (long)((seg_idx > 0 && seg_idx < MEAS_MAX_SEG) ?
                           (start_ms - s_meas_fpga_done_ms[seg_idx - 1]) : 0),
                    meas_par->buff[0],
                    meas_par->buff[1],
                    max_peak);
#if MEAS_FPGA_PROBE_OPEN
    for (probe_i = 0; probe_i < (sizeof(s_meas_probe_idx) / sizeof(s_meas_probe_idx[0])); probe_i++)
    {
        os_uint16_t idx = s_meas_probe_idx[probe_i];
        os_uint16_t after = (idx < meas_par->get_num) ? meas_par->buff[idx] : 0;
        MEAS_SYNC_TRACE_D("[SYNC] fpga_probe seg=%u idx=%u old=%u after=%u delta=%u\r\n",
                        seg_idx,
                        idx,
                        probe_old[probe_i],
                        after,
                        (os_uint16_t)(after - probe_old[probe_i]));
    }
#endif
    return max_peak;
}
#endif

float pw_thr=0;

#if MEAS_TIMING_PACKET_OPEN && __TESTCFG_DATA_ACQ_EN__
typedef struct {
    os_uint8_t  valid;
    os_uint8_t  path;
    os_uint8_t  trans;
    os_uint8_t  stage;
    os_uint8_t  stop;
    os_uint8_t  segs;
    os_uint16_t total_ms;
    os_uint16_t s0_ms;
    os_uint16_t s1_ms;
    os_uint16_t s2_ms;
    os_uint16_t freq;
    os_uint16_t add;
} meas_timing_pending_t;

static meas_timing_pending_t s_meas_timing_pending;

static void meas_timing_store_pending(os_uint8_t path,
                                      os_uint8_t trans,
                                      os_uint8_t stage,
                                      os_uint8_t stop,
                                      os_uint8_t segs,
                                      os_uint16_t total_ms,
                                      os_uint16_t s0_ms,
                                      os_uint16_t s1_ms,
                                      os_uint16_t s2_ms,
                                      os_uint16_t freq,
                                      os_uint16_t add)
{
    s_meas_timing_pending.path = path;
    s_meas_timing_pending.trans = trans;
    s_meas_timing_pending.stage = stage;
    s_meas_timing_pending.stop = stop;
    s_meas_timing_pending.segs = segs;
    s_meas_timing_pending.total_ms = total_ms;
    s_meas_timing_pending.s0_ms = s0_ms;
    s_meas_timing_pending.s1_ms = s1_ms;
    s_meas_timing_pending.s2_ms = s2_ms;
    s_meas_timing_pending.freq = freq;
    s_meas_timing_pending.add = add;
    s_meas_timing_pending.valid = 1;
}

void meas_timing_flush_pending(void)
{
    if (s_meas_timing_pending.valid)
    {
        Measure_timing_transmit_weiying(s_meas_timing_pending.path,
                                        s_meas_timing_pending.trans,
                                        s_meas_timing_pending.stage,
                                        s_meas_timing_pending.stop,
                                        s_meas_timing_pending.segs,
                                        s_meas_timing_pending.total_ms,
                                        s_meas_timing_pending.s0_ms,
                                        s_meas_timing_pending.s1_ms,
                                        s_meas_timing_pending.s2_ms,
                                        s_meas_timing_pending.freq,
                                        s_meas_timing_pending.add);
        s_meas_timing_pending.valid = 0;
    }
}
#else
void meas_timing_flush_pending(void)
{
}
#endif

/* ============================================================================
 * 状态机类型定义 (refactor v2, 2026-05-16)
 * ============================================================================ */
/* 测量状态枚举：定义测距流程的所有状态 */
typedef enum {
    MEAS_ST_INIT         = 0,  /* 初始化状态：清零上下文，准备测量 */
    MEAS_ST_DISPATCH     = 1,  /* 分发状态：判断走哪个分支（force_stage2/mode3/stage0） */
    MEAS_ST_FORCE_STAGE2 = 2,  /* 强制 stage2 状态：测试协议直接进 stage2 pipeline */
    MEAS_ST_LEGACY_FORCE = 3,  /* 旧版强制 stage2：非 sync 兼容路径 */
    MEAS_ST_MODE3_SCAN   = 4,  /* mode3 扫描状态：纯调试采集模式 */
    MEAS_ST_STAGE0_RUN   = 5,  /* stage0 运行状态：首轮轻量探测 */
    MEAS_ST_STAGE0_DECIDE = 6, /* stage0 决策状态：判断是否升级到 stage1/stage2 */
    MEAS_ST_STAGE1_RUN   = 7,  /* stage1 运行状态：中距离复测 */
    MEAS_ST_STAGE2_RUN   = 8,  /* stage2 运行状态：pipeline 边采边算 + 锁频 */
    MEAS_ST_FINISH       = 9,  /* 收尾状态：APD/DAC 恢复 + 校准 + 越界保护 */
    MEAS_ST_DONE         = 10, /* 完成状态：退出循环，返回结果 */
} meas_state_t;

/* 测量上下文结构：封装所有局部变量，避免全局变量污染 */
typedef struct {
    os_uint8_t seg;                          /* 输入参数：测量模式（0=正常，1=校准等） */
    os_uint8_t stage;                        /* 当前测量阶段（0=stage0，1=stage1，2=stage2） */
    os_uint16_t num_start, num_end;          /* 波形搜索范围 */
    os_uint16_t max_index, max_value;        /* 主峰位置和幅值 */
    os_uint16_t pulse_width, max_buff;       /* 脉宽、最大缓冲值 */
    float peak_point, dis, soft_thr;         /* 峰位、距离、软阈值 */
    int sum;                                 /* 累加和 */
    float average;                           /* 平均值 */
    os_uint16_t buff_slop_end;               /* 缓冲区斜率结束位置 */
    os_uint16_t buff_last_pos;               /* 缓冲区最后位置 */
    os_int16_t freq_temp;                    /* 临时频率 */
    os_uint16_t add_num_wave;                /* 累加波数（等效累加次数） */
    os_uint16_t fpga_freq_lock;
    Edge buff_der_max;                       /* 缓冲区导数最大边缘 */
    os_uint16_t noise_max;                   /* 噪声最大值 */
    os_int16_t temp_cal_data;                /* 临时校准数据 */
    os_int16_t frequence_cal;                /* 频率校准值 */
    float result_temp;                       /* 临时结果 */
    os_uint8_t return_mode;                  /* 返回模式（近距跳过反射的不同策略） */
    os_uint8_t stop_reason;                  /* 停止原因（用于调试） */
    os_uint8_t actual_seg_count;             /* stage2 实际采集段数 */
    os_uint8_t algo_result_valid;            /* Cal_dist already comes from i2_tof_algo_core */
    os_uint16_t debug_drift;                 /* 调试：峰位漂移 */
    os_uint16_t debug_anchor_pos;            /* 调试：锚点位置 */
    os_uint16_t debug_peak_pos;              /* 调试：峰位 */
    os_uint16_t debug_peak_val;              /* 调试：峰值 */
    os_uint16_t debug_front_x10;             /* 调试：算法前沿 x10 */
    os_uint16_t debug_front_dist;            /* 调试：前沿物理对齐距离 raw*100mm */
    os_uint16_t debug_peak_x10;              /* 调试：算法峰值精修 x10 */
    os_uint16_t debug_peak_dist;             /* 调试：峰值物理对齐距离 raw*100mm */
    _Measure_parameter measure_par;          /* 测量参数结构（传给 FPGA） */
    _Acquisition_tab measure_acq_tab;        /* 采集表结构（传给上位机） */
    _Measur_res results;                     /* 测量结果结构 */
    _Max_res res_max, res_max2;              /* 最大值搜索结果 */
    os_uint16_t *meas_buff;                  /* 测量缓冲区指针（指向静态数组） */
    CONFIG_PARAMS *meas_cfgpar;              /* 配置参数指针 */
} meas_ctx_t;

/* 状态机 helper 函数声明 */
static void meas_st_init(os_uint8_t seg, meas_ctx_t *ctx);                    /* 初始化：清零上下文，设置默认值 */
static meas_state_t meas_st_dispatch(meas_ctx_t *ctx);                         /* 分发：判断走哪个分支 */
static void meas_st_force_stage2(meas_ctx_t *ctx);                             /* 强制 stage2：测试协议直接进 pipeline */
static void meas_st_legacy_force(meas_ctx_t *ctx);                             /* 旧版强制 stage2：非 sync 兼容 */
static meas_state_t meas_st_mode3_scan(meas_ctx_t *ctx);                       /* mode3 扫描：纯调试采集 */
static void meas_st_stage0_run(meas_ctx_t *ctx);                               /* stage0 运行：首轮轻量探测 */
static meas_state_t meas_st_stage0_decide(meas_ctx_t *ctx);                    /* stage0 决策：判断是否升级 */
static void meas_st_stage1_run(meas_ctx_t *ctx);                               /* stage1 运行：中距离复测 */
static void meas_st_stage2_run(meas_ctx_t *ctx);                               /* stage2 运行：pipeline 边采边算 */
static void meas_st_finish(meas_ctx_t *ctx);                                   /* 收尾：APD/DAC 恢复 + 校准 */
#if MEAS_USE_SYNC_TOF_ALGO && MEAS_STAGE2_STREAM_SNAPSHOT
static os_uint8_t meas_run_stage2_stream_snapshot(meas_ctx_t *ctx);
#endif

/* 初始化状态：清零上下文，设置默认值 */
static void meas_st_init(os_uint8_t seg, meas_ctx_t *ctx)
{
    memset(ctx, 0, sizeof(meas_ctx_t));    /* 清零整个上下文结构 */
    ctx->seg = seg;                        /* 保存输入参数：测量模式 */
    ctx->stage = 0;                        /* 默认从 stage0 开始 */
    ctx->meas_buff = s_meas_buff_static;   /* 指向静态测量缓冲区 */
    ctx->meas_cfgpar = get_config_params(); /* 获取配置参数指针 */
    memset(ctx->meas_buff, 0, sizeof(os_uint16_t)*MEAS_BUFF_SIZE); /* 清零缓冲区 */
    ctx->measure_par.pre_measure_en = 1;    /* 使能预测量 */
#if __TESTCFG_DATA_ACQ_EN__
    MEAS_SYNC_TRACE("[SYNC] measure_begin seg=%u mode=%u req_stage=%u validate=%u\r\n",
                    seg,
                    Serial_com_pro.dist_measurement_mode,
                    Serial_com_pro.dist_measurement_stage,
                    meas_is_validation_mode());
#else
    MEAS_SYNC_TRACE("[SYNC] measure_begin seg=%u validate=%u\r\n",
                    seg,
                    meas_is_validation_mode());
#endif
}

#if MEAS_USE_SYNC_TOF_ALGO && MEAS_STAGE2_STREAM_SNAPSHOT
static os_uint8_t meas_run_stage2_stream_snapshot(meas_ctx_t *ctx)
{
    os_uint8_t idx;
    os_uint8_t seg_count;
    os_uint8_t done_by_monitor = 0;
    os_uint8_t force100_capture;
    os_uint16_t seg_acc;
    os_uint16_t total_acc;
    os_uint16_t send_words;
    os_uint16_t acc_log;
    os_uint16_t rx_set;
    os_uint16_t tx_set;
    os_uint16_t freq_cfg;
    os_uint16_t theory_ms;
    int32_t t0;
    int32_t t_start55 = 0;
    int32_t t_bias_done = 0;
    int32_t t_idle_done = 0;
    int32_t t_regs_done = 0;
    int32_t t_verify_done = 0;
    int32_t t_end0 = 0;
    int32_t t_done;
    int32_t last_algo_ms = 0;
    int32_t algo_total_ms = 0;
    int32_t final_algo_ms = 0;
    const char *time_tag = "reject";
#if MEAS_STAGE2_TIME_TRACE_OPEN
    FPGA_stream_snapshot_timing_t fpga_timing;
#endif
#if MEAS_ALGO_VERSION_LOG_ONCE
    static os_uint8_t s_algo_version_logged = 0;
#endif
#if MEAS_SYNC_ALGO_STATIC_CONTEXT
    i2_tof_accum_monitor_t *monitor_p = &s_meas_sync_monitor;
    i2_tof_algo_out_t *algo_out_p = &s_meas_sync_algo_out;
    i2_tof_accum_step_t *step_p = &s_meas_sync_step;
#elif MEAS_STAGE2_STATIC_ALGO_IO
    i2_tof_accum_monitor_t monitor;
    i2_tof_accum_monitor_t *monitor_p = &monitor;
    i2_tof_algo_out_t *algo_out_p = &s_meas_stage2_algo_out;
    i2_tof_accum_step_t *step_p = &s_meas_stage2_step;
#else
    i2_tof_accum_monitor_t monitor;
    i2_tof_algo_out_t algo_out;
    i2_tof_accum_step_t step;
    i2_tof_accum_monitor_t *monitor_p = &monitor;
    i2_tof_algo_out_t *algo_out_p = &algo_out;
    i2_tof_accum_step_t *step_p = &step;
#endif

    if (ctx == OS_NULL || ctx->measure_par.buff == OS_NULL)
    {
        return 0;
    }
    force100_capture = meas_is_force100_capture();
#if MEAS_STAGE2_TIME_TRACE_OPEN
    memset(&fpga_timing, 0, sizeof(fpga_timing));
#endif
#if MEAS_ALGO_VERSION_LOG_ONCE
    if (!s_algo_version_logged)
    {
        s_algo_version_logged = 1;
        MEAS_TIME_LOG("[ALGO] ver=%s build=%s abi=%d filter=%s\r\n",
                      i2_tof_algo_version(),
                      i2_tof_algo_build_stamp(),
                      (int)i2_tof_algo_abi_version(),
                      i2_tof_algo_filter_mode_name());
    }
#endif

    seg_count = force100_capture ? MEAS_FORCE100_SEG_LIMIT : meas_get_seg_limit();
    if (seg_count == 0)
    {
        seg_count = 1;
    }
    if (seg_count > MEAS_STREAM_MAX_SEG)
    {
        seg_count = MEAS_STREAM_MAX_SEG;
    }
    seg_acc = meas_apply_acc_limit(MEAS_PER_SEG_ACC);
    if (seg_acc == 0)
    {
        seg_acc = MEAS_PER_SEG_ACC;
    }
    total_acc = (os_uint16_t)(seg_acc * seg_count);
    send_words = (ctx->measure_par.get_num > MEAS_STREAM_META_WORDS)
                 ? (os_uint16_t)(ctx->measure_par.get_num - MEAS_STREAM_META_WORDS)
                 : 0;
    if (send_words == 0)
    {
        return 0;
    }

    ctx->measure_par.acc = total_acc;
    ctx->measure_par.acc_lower = total_acc;
    ctx->actual_seg_count = 0;
    ctx->stop_reason = MEAS_STOP_REASON_NONE;
    ctx->results.Uncal_dist = 0;
    ctx->add_num_wave = 0;
    memset(ctx->measure_par.buff, 0, sizeof(os_uint16_t) * ctx->measure_par.get_num);
#if MEAS_FPGA_SEG_TIME_RECORD_OPEN
    memset(s_meas_fpga_f1_ms, 0, sizeof(s_meas_fpga_f1_ms));
    memset(s_meas_fpga_done_ms, 0, sizeof(s_meas_fpga_done_ms));
#endif
    s_meas_fpga_last_vbr_valid = 0;
    i2_tof_accum_monitor_reset(monitor_p);
    memset(algo_out_p, 0, sizeof(*algo_out_p));
    memset(step_p, 0, sizeof(*step_p));
#if MEAS_STAGE2_TIME_TRACE_OPEN
    FPGA_stream_snapshot_timing_reset();
#endif
#if MEAS_FORCE_FREQ_LOCK
    ctx->measure_par.freq = MEAS_FORCE_FREQ_VALUE;
    ctx->measure_par.freq_ul = MEAS_FORCE_FREQ_VALUE;
    ctx->measure_par.freq_ll = MEAS_FORCE_FREQ_VALUE;
    ctx->fpga_freq_lock = MEAS_FORCE_FREQ_VALUE;
#endif
    freq_cfg = ctx->measure_par.freq;
    theory_ms = (freq_cfg != 0)
                ? (os_uint16_t)(((os_uint32_t)total_acc * 1000U) / freq_cfg)
                : 0;

    rx_set = (os_uint16_t)(MEAS_BIAS_APD(ctx->measure_par.measure_stage, ctx->measure_par.rx_pwm) + APD_adj_value);
    tx_set = MEAS_BIAS_LD(ctx->measure_par.measure_stage, ctx->measure_par.tx_pwm);
    t0 = get_system_ms();
    APD_Vol_contr(rx_set);
    DAC_Voltage_OutPut(tx_set);
    delay_ms(15);
    APD_vol_data = Get_APD_VBR();
    LD_vol_data = Get_LD_VBR();
    t_bias_done = get_system_ms();
    s_meas_fpga_last_apd_v = APD_vol_data;
    s_meas_fpga_last_ld_v = LD_vol_data;
    s_meas_fpga_last_vbr_valid = 1;

    FPGA_Hal_reset();
    if (!meas_wait_fpga_idle("stream_snapshot", 0))
    {
        ctx->stop_reason = MEAS_STOP_REASON_STAGE2_REJECT;
        t_done = get_system_ms();
        t_idle_done = t_done;
        meas_stage2_stream_time_log("reject",
                                    freq_cfg,
                                    0,
                                    seg_count,
                                    seg_acc,
                                    0,
                                    theory_ms,
                                    0,
                                    t_done - t0,
                                    0,
                                    t_bias_done - t0,
                                    t_idle_done - t_bias_done,
                                    0,
                                    0,
                                    OS_NULL,
                                    0,
                                    0,
                                    0,
                                    0,
                                    0,
                                    ctx->stop_reason);
        return 0;
    }
    t_idle_done = get_system_ms();

    FPGA_Send_unsaturation_protocol(0xA1, ctx->measure_par.delay);
    FPGA_Send_unsaturation_protocol(0xA3, ctx->measure_par.freq);
    FPGA_Send_unsaturation_protocol(0xA4, total_acc);
    FPGA_Send_unsaturation_protocol(0xA5, ctx->measure_par.tx_width);
    FPGA_Send_unsaturation_protocol(0xA7, ctx->measure_par.Thre_jude_num);
    FPGA_Send_unsaturation_protocol(0xA8, ctx->measure_par.pre_fpga_thr);
    FPGA_Send_unsaturation_protocol(0xAb, 0);
    FPGA_Send_unsaturation_protocol(0xAc, ctx->measure_par.freq_ul);
    FPGA_Send_unsaturation_protocol(0xAd, ctx->measure_par.freq_ll);
    FPGA_Send_unsaturation_protocol(0xB0, total_acc);
    FPGA_Send_unsaturation_protocol(0xAf, 35000);
    FPGA_Send_unsaturation_protocol(0xB1, 1);
    FPGA_Send_unsaturation_protocol(0xB2, seg_acc);
    FPGA_Send_unsaturation_protocol(0xB3, seg_count);
    FPGA_Send_unsaturation_protocol(0xB4, send_words);
    t_regs_done = get_system_ms();

#if MEAS_FPGA_STREAM_PARAM_VERIFY_OPEN
    if (!FPGA_stream_param_verify(total_acc, seg_acc, seg_count, send_words))
    {
        ctx->stop_reason = MEAS_STOP_REASON_STAGE2_REJECT;
        FPGA_Hal_reset();
        t_done = get_system_ms();
        t_verify_done = t_done;
        meas_stage2_stream_time_log("reject",
                                    freq_cfg,
                                    0,
                                    seg_count,
                                    seg_acc,
                                    0,
                                    theory_ms,
                                    0,
                                    t_done - t0,
                                    0,
                                    t_bias_done - t0,
                                    t_idle_done - t_bias_done,
                                    t_regs_done - t_idle_done,
                                    t_verify_done - t_regs_done,
                                    OS_NULL,
                                    0,
                                    0,
                                    0,
                                    0,
                                    0,
                                    ctx->stop_reason);
        return 0;
    }
#endif
    t_verify_done = get_system_ms();

    FPGA_send_byte(0x55);
    t_start55 = get_system_ms();

    for (idx = 0; idx < seg_count; idx++)
    {
        os_uint16_t snap_peak;
        os_uint16_t copy_acc;
        os_uint16_t expected_acc;
        int32_t algo_t0;
        int32_t algo_t1;

        snap_peak = FPGA_stream_snapshot_get_cb(ctx->measure_par.buff,
                                                ctx->measure_par.get_num,
                                                OS_NULL,
                                                 OS_NULL);
        if (snap_peak == 0)
        {
            break;
        }

        expected_acc = (os_uint16_t)(seg_acc * (os_uint16_t)(idx + 1));
        copy_acc = ctx->measure_par.buff[1];
        if (copy_acc != expected_acc)
        {
            MEAS_TIME_LOG("[SNAP] acc_mismatch idx=%u copy_acc=%u expect=%u\r\n",
                          idx,
                          copy_acc,
                          expected_acc);
            ctx->stop_reason = MEAS_STOP_REASON_STAGE2_REJECT;
            ctx->results.Uncal_dist = 0;
            done_by_monitor = 1;
            break;
        }

        ctx->actual_seg_count = (os_uint8_t)(idx + 1);
        ctx->fpga_freq_lock = ctx->measure_par.buff[0];
        ctx->measure_par.acc = copy_acc;
        ctx->add_num_wave = ctx->measure_par.acc;

        algo_t0 = get_system_ms();
        if (force100_capture)
        {
            algo_t1 = algo_t0;
            last_algo_ms = 0;
            memset(algo_out_p, 0, sizeof(*algo_out_p));
            memset(step_p, 0, sizeof(*step_p));
            algo_out_p->stage_id = ctx->measure_par.measure_stage;
            algo_out_p->peak_index = -1;
        }
        else
        {
            meas_sync_algo_run_with_offset(&ctx->measure_par, algo_out_p, MEAS_STREAM_META_WORDS);
            algo_t1 = get_system_ms();
            last_algo_ms = algo_t1 - algo_t0;
            algo_total_ms += last_algo_ms;
            meas_sync_algo_trace_profile("stream_seg");
            i2_tof_accum_monitor_update(monitor_p,
                                        algo_out_p,
                                        idx,
                                        ctx->measure_par.acc,
                                        step_p);
            meas_trace_candidates("stream_seg",
                                  idx,
                                  ctx->measure_par.acc,
                                  algo_out_p,
                                  step_p);
        }

        if (!force100_capture)
        {
            ctx->debug_drift = (os_uint16_t)(step_p->drift_from_anchor < 0
                               ? -step_p->drift_from_anchor
                               : step_p->drift_from_anchor);
            ctx->debug_anchor_pos = (os_uint16_t)monitor_p->anchor_peak_idx;
            ctx->debug_peak_pos = (os_uint16_t)algo_out_p->peak_index;
            ctx->debug_peak_val = (os_uint16_t)algo_out_p->peak_val;
            meas_sync_algo_export_points(algo_out_p,
                                         &ctx->debug_front_x10,
                                         &ctx->debug_front_dist,
                                         &ctx->debug_peak_x10,
                                         &ctx->debug_peak_dist);
            ctx->noise_max = (os_uint16_t)algo_out_p->noise_max;
            ctx->max_index = (os_uint16_t)algo_out_p->peak_index;
            ctx->max_value = (os_uint16_t)algo_out_p->peak_val;
        }

        if (force100_capture)
        {
            ctx->stop_reason = MEAS_STOP_REASON_STAGE2_FULL;
            done_by_monitor = 1;
            break;
        }
        /* v8.69: 极简化外壳 (stream_snapshot 分支) - mon 是唯一权威.
         * algo 核已经处理 in_range / saturation / 头部跳过.
         * 这里只翻译 mon decision: ACCEPT 出距离, REJECT 拒绝, CONTINUE 继续累.
         */
        if (force100_capture)
        {
            ctx->stop_reason = MEAS_STOP_REASON_STAGE2_FULL;
            done_by_monitor = 1;
            break;
        }
#if !MEAS_FORCE_STAGE2_FULL_RUN
        if (step_p->decision == I2_ACCUM_DECISION_ACCEPT)
        {
            ctx->stop_reason = MEAS_STOP_REASON_STAGE2_EARLY;
            meas_sync_algo_apply_result(&ctx->measure_par,
                                        algo_out_p,
                                        &ctx->results,
                                        &ctx->peak_point,
                                        &ctx->pulse_width,
                                        &ctx->max_index,
                                        &ctx->max_value,
                                        &ctx->debug_peak_pos,
                                        &ctx->debug_peak_val,
                                        &ctx->debug_front_x10,
                                        &ctx->debug_front_dist,
                                        &ctx->debug_peak_x10,
                                        &ctx->debug_peak_dist);
            MEAS_SYNC_TRACE("[SYNC] stream_accept idx=%u actual=%u peak=%d uncal=%u\r\n",
                            idx,
                            ctx->actual_seg_count,
                            (int)algo_out_p->peak_index,
                            ctx->results.Uncal_dist);
            done_by_monitor = 1;
            break;
        }
        else if (step_p->decision == I2_ACCUM_DECISION_REJECT)
        {
            ctx->stop_reason = MEAS_STOP_REASON_STAGE2_REJECT;
            ctx->results.Uncal_dist = 0;
            ctx->results.Cal_dist = 0;
            MEAS_SYNC_TRACE("[SYNC] stream_reject idx=%u actual=%u reason=%d\r\n",
                            idx,
                            ctx->actual_seg_count,
                            (int)step_p->decision_reason);
            done_by_monitor = 1;
            break;
        }
#endif
    }

    if (!done_by_monitor)
    {
        /* v8.86: 去掉外壳兜底放行. 原则: 除采集外, 判定只走算法 monitor 一条路.
         * 14 段 monitor 都没 ACCEPT (continue 到底) = monitor 没认 = REJECT.
         * 不再"再跑一次算法 + apply_result(final_gate)" 自己出距离 (那是外壳, 会放过
         * score 极低的对空 final_gate=1 帧, 导致乱显). force100 仍保持原样只记录不放. */
        if (ctx->actual_seg_count > 0 && !force100_capture)
        {
            ctx->add_num_wave = ctx->measure_par.acc;
        }
        ctx->stop_reason = MEAS_STOP_REASON_STAGE2_REJECT;
        ctx->results.Uncal_dist = 0;
        ctx->results.Cal_dist = 0;
    }

    t_end0 = get_system_ms();
    FPGA_Hal_reset();
    t_done = get_system_ms();
    acc_log = (ctx->add_num_wave != 0)
              ? ctx->add_num_wave
              : (os_uint16_t)(ctx->actual_seg_count * seg_acc);
    if (ctx->stop_reason == MEAS_STOP_REASON_STAGE2_EARLY)
    {
        time_tag = "accept";
    }
    else if (ctx->stop_reason == MEAS_STOP_REASON_STAGE2_FULL)
    {
        time_tag = "full";
    }
#if MEAS_STAGE2_TIME_TRACE_OPEN
    FPGA_stream_snapshot_timing_get(&fpga_timing);
#endif
    /* DEAD: ovf_guard / flowmax 分支已废 (v8.69 后 mon decision 是唯一路径).
     * 保留 stop_reason 枚举值是为了 ABI 兼容. */
    meas_stage2_stream_time_log(time_tag,
                                freq_cfg,
                                ctx->actual_seg_count,
                                seg_count,
                                seg_acc,
                                acc_log,
                                theory_ms,
                                (t_start55 != 0) ? (t_done - t_start55) : 0,
                                t_done - t0,
                                (t_start55 != 0) ? (t_start55 - t0) : 0,
                                t_bias_done - t0,
                                t_idle_done - t_bias_done,
                                t_regs_done - t_idle_done,
                                t_verify_done - t_regs_done,
#if MEAS_STAGE2_TIME_TRACE_OPEN
                                &fpga_timing,
#else
                                OS_NULL,
#endif
                                algo_total_ms,
                                final_algo_ms,
                                t_done - t_end0,
                                ctx->results.Uncal_dist,
                                meas_peak_height_norm100(ctx->debug_peak_val,
                                                      ctx->noise_max,
                                                      acc_log),
                                ctx->stop_reason);
    return (ctx->actual_seg_count > 0) ? 1 : 0;
}
#endif

/* 分发状态：判断走哪个分支（force_stage2/mode3/stage0） */
static meas_state_t meas_st_dispatch(meas_ctx_t *ctx)
{
#if __TESTCFG_DATA_ACQ_EN__ && MEAS_USE_SYNC_TOF_ALGO && MEAS_SYNC_STAGE2_DIRECT
    /* 测试协议：强制 stage2（sync direct 路径） */
    if (((Serial_com_pro.dist_measurement_mode == 2) ||
         (Serial_com_pro.dist_measurement_mode == 3)) &&
        (Serial_com_pro.dist_measurement_stage == 2))
    {
        MEAS_SYNC_TRACE("[STATE] dispatch->FORCE_STAGE2 mode=%u stage=%u\r\n",
                        Serial_com_pro.dist_measurement_mode,
                        Serial_com_pro.dist_measurement_stage);
        return MEAS_ST_FORCE_STAGE2;
    }
#endif
#if __TESTCFG_DATA_ACQ_EN__ && !MEAS_USE_SYNC_TOF_ALGO
    /* 测试协议：强制 stage2（旧版非 sync 路径） */
    if ((Serial_com_pro.dist_measurement_mode == 2) &&
        (Serial_com_pro.dist_measurement_stage == 2))
    {
        MEAS_SYNC_TRACE("[STATE] dispatch->LEGACY_FORCE mode=%u stage=%u\r\n",
                        Serial_com_pro.dist_measurement_mode,
                        Serial_com_pro.dist_measurement_stage);
        return MEAS_ST_LEGACY_FORCE;
    }
#endif
#if __TESTCFG_DATA_ACQ_EN__
    /* AA EE CC [0/1/2]: diagnostic forced-stage capture.  Stage0/1 must not
     * run the normal auto escalation path, otherwise jump-stage issues hide. */
    if ((Serial_com_pro.dist_measurement_mode == 2) &&
        (Serial_com_pro.dist_measurement_force100 != 0) &&
        (Serial_com_pro.dist_measurement_stage < 2))
    {
        ctx->stage = Serial_com_pro.dist_measurement_stage;
        MEAS_SYNC_TRACE("[STATE] dispatch->FORCE_STAGE%u\r\n", ctx->stage);
        return (ctx->stage == 1) ? MEAS_ST_STAGE1_RUN : MEAS_ST_STAGE0_RUN;
    }
    /* 测试协议：mode3 纯调试采集模式 */
    if (Serial_com_pro.dist_measurement_mode == 3)
    {
        MEAS_SYNC_TRACE("[STATE] dispatch->MODE3_SCAN\r\n");
        return MEAS_ST_MODE3_SCAN;
    }
#endif
    /* 默认路径：正常测量，从 stage0 开始 */
    MEAS_SYNC_TRACE("[STATE] dispatch->STAGE0_RUN\r\n");
    return MEAS_ST_STAGE0_RUN;
}

/* 强制 stage2 状态：测试协议直接进 stage2 pipeline */
static void meas_st_force_stage2(meas_ctx_t *ctx)
{
#if __TESTCFG_DATA_ACQ_EN__ && MEAS_USE_SYNC_TOF_ALGO && MEAS_SYNC_STAGE2_DIRECT
    ctx->stage = 2;                        /* 直接设置 stage=2 */
    MEAS_SYNC_TRACE("[SYNC] force_stage2_entry mode=%u req_stage=%u\r\n",
                    Serial_com_pro.dist_measurement_mode,
                    Serial_com_pro.dist_measurement_stage);
    /* 配置 stage2 参数 */
    ctx->measure_par.rx_pwm  = ctx->meas_cfgpar->APD_Pwm[2];  /* APD PWM */
    ctx->measure_par.tx_pwm  = ctx->meas_cfgpar->LD_Pwm[2];    /* LD PWM: calibrated far-distance setting */
    ctx->measure_par.freq    = 20000;                          /* 频率 */
    ctx->measure_par.delay   = MEAS_SYNC_STAGE2_DELAY;         /* 延迟 */
    ctx->measure_par.acc     = meas_apply_acc_limit(500);      /* 累加次数 */
    ctx->measure_par.acc_lower = 0;                            /* 累加下限默认 0=不限,B+C 方案 */
#if MEAS_STAGE2_STREAM_SNAPSHOT
    ctx->measure_par.get_num = 1202;                           /* stream: freq/acc + 1200 wave words */
#else
    ctx->measure_par.get_num = 1000;                           /* legacy F1/55 path */
#endif
    ctx->measure_par.buff    = ctx->meas_buff;                 /* 缓冲区 */
    ctx->measure_par.pre_fpga_thr = 130;                       /* FPGA 阈值 */
    ctx->measure_par.Thre_jude_num = 15;                       /* 判断阈值 */
    ctx->measure_par.delay_acc_max = 0;                        /* 延迟累加上限 */
    ctx->measure_par.delay_acc_min = 0;                        /* 延迟累加下限 */
    /* 强制 stage2 调试命令只验证固定 MEAS_FORCE_FREQ_VALUE 现场, 不走自适应扫频。 */
    ctx->measure_par.freq    = MEAS_FORCE_FREQ_VALUE;
    ctx->measure_par.freq_ul = MEAS_FORCE_FREQ_VALUE;          /* 频率上限 == 下限 = 锁频 */
    ctx->measure_par.freq_ll = MEAS_FORCE_FREQ_VALUE;
    ctx->measure_par.acc_lower = ctx->measure_par.acc;         /* 累加联动锁死 */
    ctx->fpga_freq_lock = MEAS_FORCE_FREQ_VALUE;
    MEAS_SYNC_TRACE("[SYNC] force_stage2_locked freq=%u entry_acc=%u\r\n",
                    (unsigned int)MEAS_FORCE_FREQ_VALUE,
                    ctx->measure_par.acc);
    ctx->measure_par.measure_stage = 2;                        /* 测量阶段 */
    ctx->measure_par.tx_width = MEAS_TX_WIDTH_FORCE_S2;         /* TX 脉宽 */
#if MEAS_STAGE2_STREAM_SNAPSHOT
    (void)meas_run_stage2_stream_snapshot(ctx);
    ctx->algo_result_valid = (ctx->results.Cal_dist > 0) ? 1 : 0;
#elif MEAS_STAGE2_LEGACY_ONE
#if MEAS_STAGE2_STREAM_SNAPSHOT
    {
        os_uint8_t lg_idx;
        os_uint8_t stream_seg_count = (I2_MEAS_FORCE_SEG > MEAS_STREAM_MAX_SEG) ? MEAS_STREAM_MAX_SEG : I2_MEAS_FORCE_SEG;
        os_uint16_t stream_seg_acc = meas_apply_acc_limit(I2_MEAS_FORCE_ACC);
        os_uint16_t stream_total_acc = stream_seg_acc * stream_seg_count;
        int32_t lg_total_t0 = get_system_ms();
        int32_t lg_total_t1;
        int32_t lg_t_dac;
        int32_t lg_t_reset;
        int32_t lg_t_regs;
        int32_t lg_t_start;
        i2_tof_algo_out_t algo_out;
        meas_algo_cb_ctx_t cb_ctx;

        ctx->measure_par.acc = stream_total_acc;
        ctx->measure_par.acc_lower = stream_total_acc;
        ctx->actual_seg_count = 0;
        cb_ctx.measure_par = &ctx->measure_par;
        cb_ctx.algo_out = &algo_out;
        cb_ctx.wave_offset = MEAS_STREAM_META_WORDS;
        memset(ctx->measure_par.buff, 0, sizeof(os_uint16_t) * ctx->measure_par.get_num);
        memset(&algo_out, 0, sizeof(algo_out));

        MEAS_SYNC_TRACE("[SYNC] force_stage2 route=stream_snapshot seg_acc=%u seg_count=%u total_acc=%u get=%u t0_ms=%d\r\n",
                        stream_seg_acc,
                        stream_seg_count,
                        stream_total_acc,
                        ctx->measure_par.get_num,
                        (long)lg_total_t0);

        MEAS_SYNC_TRACE("[SYNC] stream_bias_set rx=%u apd_adj=%d tx=%u ld_adj=%d int1=%u\r\n",
                        ctx->measure_par.rx_pwm,
                        (int)APD_adj_value,
                        ctx->measure_par.tx_pwm,
                        (int)LD_adj_value,
                        FPGA_read_state());
        APD_Vol_contr(MEAS_BIAS_APD(ctx->measure_par.measure_stage, ctx->measure_par.rx_pwm) + APD_adj_value);
        DAC_Voltage_OutPut(MEAS_BIAS_LD(ctx->measure_par.measure_stage, ctx->measure_par.tx_pwm));
        delay_ms(15);
        lg_t_dac = get_system_ms();
        APD_vol_data = Get_APD_VBR();
        LD_vol_data = Get_LD_VBR();
        MEAS_SYNC_TRACE_D("[SYNC] stream_bias_vbr apd_v=%u ld_v=%u dt=%d int1=%u\r\n",
                        APD_vol_data,
                        LD_vol_data,
                        (long)(lg_t_dac - lg_total_t0),
                        FPGA_read_state());

        MEAS_SYNC_TRACE("[SYNC] stream_before_reset int1=%u\r\n", FPGA_read_state());
        FPGA_Hal_reset();
        MEAS_SYNC_TRACE("[SYNC] stream_after_reset int1=%u\r\n", FPGA_read_state());
        if (!meas_wait_fpga_idle("stream_snapshot", 0))
        {
            MEAS_SYNC_TRACE("[SYNC] stream_idle_fail\r\n");
            return;
        }
        lg_t_reset = get_system_ms();

        FPGA_Send_unsaturation_protocol(0xA1, ctx->measure_par.delay);
        FPGA_Send_unsaturation_protocol(0xA3, ctx->measure_par.freq);
        FPGA_Send_unsaturation_protocol(0xA4, stream_total_acc);
        FPGA_Send_unsaturation_protocol(0xA5, ctx->measure_par.tx_width);
        FPGA_Send_unsaturation_protocol(0xA7, ctx->measure_par.Thre_jude_num);
        FPGA_Send_unsaturation_protocol(0xA8, ctx->measure_par.pre_fpga_thr);
        FPGA_Send_unsaturation_protocol(0xAb, 0);
        FPGA_Send_unsaturation_protocol(0xAc, ctx->measure_par.freq_ul);
        FPGA_Send_unsaturation_protocol(0xAd, ctx->measure_par.freq_ll);
        FPGA_Send_unsaturation_protocol(0xB0, stream_total_acc);
        FPGA_Send_unsaturation_protocol(0xAf, 35000);
        FPGA_Send_unsaturation_protocol(0xB1, 1);
        FPGA_Send_unsaturation_protocol(0xB2, stream_seg_acc);
        FPGA_Send_unsaturation_protocol(0xB3, stream_seg_count);
        FPGA_Send_unsaturation_protocol(0xB4, (os_uint16_t)(ctx->measure_par.get_num - MEAS_STREAM_META_WORDS));
        lg_t_regs = get_system_ms();

        MEAS_SYNC_TRACE("[SYNC] stream_regs A1=%u A3=%u A4=%u A5=%u A7=%u A8=%u AC=%u AD=%u B0=%u B1=1 B2=%u B3=%u B4=%u\r\n",
                        ctx->measure_par.delay,
                        ctx->measure_par.freq,
                        stream_total_acc,
                        ctx->measure_par.tx_width,
                        ctx->measure_par.Thre_jude_num,
                        ctx->measure_par.pre_fpga_thr,
                        ctx->measure_par.freq_ul,
                        ctx->measure_par.freq_ll,
                        stream_total_acc,
                        stream_seg_acc,
                        stream_seg_count,
                        (os_uint16_t)(ctx->measure_par.get_num - MEAS_STREAM_META_WORDS));

#if MEAS_FPGA_STREAM_PARAM_VERIFY_OPEN
        if (!FPGA_stream_param_verify(stream_total_acc,
                                      stream_seg_acc,
                                      stream_seg_count,
                                      (os_uint16_t)(ctx->measure_par.get_num - MEAS_STREAM_META_WORDS)))
        {
            /* Step C: 参数闭环失败时禁止发 0x55，防止 FPGA 按未知参数执行。 */
            /* Step C: 这里直接复位并退出，让日志保留 FPGA_PARAM 的回显差异。 */
            MEAS_SYNC_TRACE("[SYNC] stream_param_verify_fail int1=%u\r\n",
                            FPGA_read_state());
            FPGA_Hal_reset();
            return;
        }
#endif

        MEAS_SYNC_TRACE("[SYNC] stream_start55_before int1=%u\r\n", FPGA_read_state());
        FPGA_send_byte(0x55);
        MEAS_SYNC_TRACE("[SYNC] stream_start55_after int1=%u\r\n", FPGA_read_state());
        lg_t_start = get_system_ms();

        for (lg_idx = 0; lg_idx < stream_seg_count; lg_idx++)
        {
            int32_t lg_seg_t0 = get_system_ms();
            int32_t lg_seg_t1;
            int32_t lg_algo_t0;
            int32_t lg_algo_t1;
            os_uint16_t lg_peak;
            os_uint8_t lg_predict_good;

            lg_peak = FPGA_stream_snapshot_get_cb(ctx->measure_par.buff,
                                                  ctx->measure_par.get_num,
                                                  OS_NULL,
                                                  OS_NULL);
            lg_seg_t1 = get_system_ms();
            if (lg_peak == 0)
            {
                /* Step D: stream 快照失败只跳出本轮循环，最终由外层统一复位 FPGA。 */
                /* Step D: 这里不累加 actual_seg_count，避免无数据段被误认为有效段。 */
                MEAS_SYNC_TRACE("[SYNC] stream_seg_fail_break idx=%u int1=%u\r\n",
                                lg_idx,
                                FPGA_read_state());
                break;
            }
            ctx->actual_seg_count = lg_idx + 1;
            ctx->fpga_freq_lock = ctx->measure_par.buff[0];
            ctx->measure_par.acc = (ctx->measure_par.buff[1] != 0)
                                   ? ctx->measure_par.buff[1]
                                   : (os_uint16_t)(stream_seg_acc * ctx->actual_seg_count);
            ctx->add_num_wave = ctx->measure_par.acc;
            lg_algo_t0 = get_system_ms();
            meas_sync_algo_run_with_offset(&ctx->measure_par, &algo_out, MEAS_STREAM_META_WORDS);
            lg_algo_t1 = get_system_ms();
            meas_sync_algo_trace_profile("stream_predict");
            meas_sync_algo_apply_result(&ctx->measure_par,
                                        &algo_out,
                                        &ctx->results,
                                        &ctx->peak_point,
                                        &ctx->pulse_width,
                                        &ctx->max_index,
                                        &ctx->max_value,
                                        &ctx->debug_peak_pos,
                                        &ctx->debug_peak_val,
                                        &ctx->debug_front_x10,
                                        &ctx->debug_front_dist,
                                        &ctx->debug_peak_x10,
                                        &ctx->debug_peak_dist);
            ctx->debug_drift = (os_uint16_t)algo_out.drift;
            ctx->noise_max = (os_uint16_t)algo_out.noise_max;
            lg_predict_good = (algo_out.final_gate
                               && (algo_out.confidence_x100 >= MEAS_STREAM_GOOD_CONF_X100)
                               && (ctx->fpga_freq_lock >= MEAS_STREAM_LOW_FREQ_THR)) ? 1 : 0;
            if ((ctx->measure_par.buff[1] & 0xF000U) == 0xD000U)
            {
                MEAS_SYNC_TRACE("[FPGA_DBG] w1=0x%04x start=%u laser=%u wr=%u adc=%u st=%u clk=%u\r\n",
                                ctx->measure_par.buff[1],
                                (ctx->measure_par.buff[1] >> 11) & 1U,
                                (ctx->measure_par.buff[1] >> 10) & 1U,
                                (ctx->measure_par.buff[1] >> 9) & 1U,
                                (ctx->measure_par.buff[1] >> 8) & 1U,
                                (ctx->measure_par.buff[1] >> 3) & 0x1FU,
                                ctx->measure_par.buff[1] & 0x7U);
            }
            MEAS_SYNC_TRACE_D("[STREAM_TIMING] idx=%u wait_read_algo=%d algo_ms=%d total_from_start=%d freq=%u acc_eff=%u peak=%u good=%u gate=%d conf=%d score=%d w0=0x%04x/%u w1=0x%04x/%u w50=0x%04x/%u w100=0x%04x/%u w500=0x%04x/%u w1000=0x%04x/%u\r\n",
                            lg_idx,
                            (long)(lg_seg_t1 - lg_seg_t0),
                            (long)(lg_algo_t1 - lg_algo_t0),
                            (long)(lg_seg_t1 - lg_total_t0),
                            ctx->fpga_freq_lock,
                            ctx->measure_par.acc,
                            lg_peak,
                            lg_predict_good,
                            (int)algo_out.final_gate,
                            (int)algo_out.confidence_x100,
                            (int)algo_out.score,
                            (ctx->measure_par.get_num > MEAS_STREAM_META_WORDS) ? ctx->measure_par.buff[MEAS_STREAM_META_WORDS] : 0,
                            (ctx->measure_par.get_num > MEAS_STREAM_META_WORDS) ? ctx->measure_par.buff[MEAS_STREAM_META_WORDS] : 0,
                            (ctx->measure_par.get_num > MEAS_STREAM_META_WORDS + 1) ? ctx->measure_par.buff[MEAS_STREAM_META_WORDS + 1] : 0,
                            (ctx->measure_par.get_num > MEAS_STREAM_META_WORDS + 1) ? ctx->measure_par.buff[MEAS_STREAM_META_WORDS + 1] : 0,
                            (ctx->measure_par.get_num > MEAS_STREAM_META_WORDS + 50) ? ctx->measure_par.buff[MEAS_STREAM_META_WORDS + 50] : 0,
                            (ctx->measure_par.get_num > MEAS_STREAM_META_WORDS + 50) ? ctx->measure_par.buff[MEAS_STREAM_META_WORDS + 50] : 0,
                            (ctx->measure_par.get_num > MEAS_STREAM_META_WORDS + 100) ? ctx->measure_par.buff[MEAS_STREAM_META_WORDS + 100] : 0,
                            (ctx->measure_par.get_num > MEAS_STREAM_META_WORDS + 100) ? ctx->measure_par.buff[MEAS_STREAM_META_WORDS + 100] : 0,
                            (ctx->measure_par.get_num > MEAS_STREAM_META_WORDS + 500) ? ctx->measure_par.buff[MEAS_STREAM_META_WORDS + 500] : 0,
                            (ctx->measure_par.get_num > MEAS_STREAM_META_WORDS + 500) ? ctx->measure_par.buff[MEAS_STREAM_META_WORDS + 500] : 0,
                            (ctx->measure_par.get_num > MEAS_STREAM_META_WORDS + 1000) ? ctx->measure_par.buff[MEAS_STREAM_META_WORDS + 1000] : 0,
                            (ctx->measure_par.get_num > MEAS_STREAM_META_WORDS + 1000) ? ctx->measure_par.buff[MEAS_STREAM_META_WORDS + 1000] : 0);
            if (lg_predict_good)
            {
                ctx->stop_reason = MEAS_STOP_REASON_STAGE2_EARLY;
                break;
            }
        }

        if (ctx->actual_seg_count > 0)
        {
            int32_t final_algo_t0;
            int32_t final_algo_t1;

            MEAS_SYNC_TRACE("[SYNC] stream_final_algo segs=%u acc=%u\r\n",
                            ctx->actual_seg_count,
                            ctx->measure_par.acc);
            final_algo_t0 = get_system_ms();
            meas_sync_algo_run_with_offset(&ctx->measure_par, &algo_out, MEAS_STREAM_META_WORDS);
            final_algo_t1 = get_system_ms();
            meas_sync_algo_trace_profile("stream_final");
            meas_sync_algo_apply_result(&ctx->measure_par,
                                        &algo_out,
                                        &ctx->results,
                                        &ctx->peak_point,
                                        &ctx->pulse_width,
                                        &ctx->max_index,
                                        &ctx->max_value,
                                        &ctx->debug_peak_pos,
                                        &ctx->debug_peak_val,
                                        &ctx->debug_front_x10,
                                        &ctx->debug_front_dist,
                                        &ctx->debug_peak_x10,
                                        &ctx->debug_peak_dist);
            ctx->debug_drift = (os_uint16_t)algo_out.drift;
            ctx->noise_max = (os_uint16_t)algo_out.noise_max;
            ctx->add_num_wave = ctx->measure_par.acc;
            if (ctx->stop_reason != MEAS_STOP_REASON_STAGE2_EARLY)
            {
                ctx->stop_reason = algo_out.final_gate ? MEAS_STOP_REASON_STAGE2_FULL : MEAS_STOP_REASON_STAGE2_REJECT;
            }
            MEAS_SYNC_TRACE("[SYNC] stream_final_done algo_ms=%d dist=%d conf_x100=%d\r\n",
                            (long)(final_algo_t1 - final_algo_t0),
                            algo_out.cal_dist_mm,
                            algo_out.confidence_x100);
        }

        FPGA_Hal_reset();
        lg_total_t1 = get_system_ms();
        MEAS_PERF_TRACE("[PERF] stream_done cfg_acc=%u cfg_seg=%u cfg_total=%u segs=%u dac=%d rst=%d regs=%d start=%d total_ms=%d\r\n",
                        stream_seg_acc,
                        stream_seg_count,
                        stream_total_acc,
                        ctx->actual_seg_count,
                        (long)(lg_t_dac - lg_total_t0),
                        (long)(lg_t_reset - lg_t_dac),
                        (long)(lg_t_regs - lg_t_reset),
                        (long)(lg_t_start - lg_t_regs),
                        (long)(lg_total_t1 - lg_total_t0));
        return;
    }
#endif
    /* 流水重叠版本: 5 次循环, 第 2..5 段在 wait_int1 期间跑上一段算法.
     * 流程: 手动展开 Measured_part_one, 但用 FPGA_data_get_cb/acc_cb 版本.
     * - 第 1 段: 清空 buffer, FPGA_data_get_cb(cb=NULL)
     * - 第 2..5 段: 不清空 buffer, FPGA_data_get_acc_cb(cb=algo_callback)
     * - 每一段都按老接口 reset + 配寄存器 + F1 + 55 + 读数, 保证单段波形有效.
     * - 累加发生在 MCU 的 1200 点 buffer 中, 日志打印多个位置验证累加倍数. */
    {
        os_uint8_t lg_idx;
        int32_t lg_total_t0 = get_system_ms();
        int32_t lg_total_t1;
        os_uint16_t lg_freq_ul0 = ctx->measure_par.freq_ul;
        os_uint16_t lg_freq_ll0 = ctx->measure_par.freq_ll;
        os_uint16_t lg_freq_lock = 0;
        i2_tof_algo_out_t algo_out;  /* 局部变量减少静态数据段占用 */
        meas_algo_cb_ctx_t cb_ctx;
        ctx->measure_par.acc = meas_apply_acc_limit(I2_MEAS_FORCE_ACC);  /* 可调: 500=老方式, 100=分段 */
#if MEAS_FORCE_FREQ_LOCK
        /* 锁频时, acc_lower 跟随 acc 变化, 保持 lower==upper 的累加锁死语义 */
        ctx->measure_par.acc_lower = ctx->measure_par.acc;
#endif
        ctx->actual_seg_count = 0;
        cb_ctx.measure_par = &ctx->measure_par;
        cb_ctx.algo_out = &algo_out;
        cb_ctx.wave_offset = 0;
        MEAS_SYNC_TRACE("[SYNC] force_stage2 route=legacy_pipe acc=%u get=%u t0_ms=%d\r\n",
                        ctx->measure_par.acc,
                        ctx->measure_par.get_num,
                        (long)lg_total_t0);

        for (lg_idx = 0; lg_idx < I2_MEAS_FORCE_SEG; lg_idx++)
        {
            int32_t lg_seg_t0 = get_system_ms();
            int32_t lg_seg_t1;
            int32_t lg_t_dac, lg_t_reset, lg_t_regs, lg_t_f1;
            os_uint16_t lg_peak;
            os_uint16_t lg_pre0 = ctx->measure_par.buff[0];      /* 进入本段前的累加值 */
            os_uint16_t lg_pre1 = ctx->measure_par.buff[1];
            os_uint16_t lg_pre50 = ctx->measure_par.buff[50];    /* 中间点前值, 用于判断是否清零 */
            os_uint16_t lg_pre100 = ctx->measure_par.buff[100];  /* 典型波形点前值, 用于验证 += */
            os_uint16_t lg_pre500 = ctx->measure_par.buff[500];  /* 平台区前值, 用于观察累加趋势 */
            os_uint16_t lg_ac = ctx->measure_par.freq_ul;
            os_uint16_t lg_ad = ctx->measure_par.freq_ll;
            os_uint16_t lg_b0 = ctx->measure_par.acc_lower;
            os_uint16_t lg_seg_raw0;
            os_uint16_t lg_seg_raw1;

            /* 步骤一: 每段都恢复老接口完整前置流程, 防止 FPGA reset 后寄存器失效. */
            APD_Vol_contr(MEAS_BIAS_APD(ctx->measure_par.measure_stage, ctx->measure_par.rx_pwm) + APD_adj_value);
            DAC_Voltage_OutPut(MEAS_BIAS_LD(ctx->measure_par.measure_stage, ctx->measure_par.tx_pwm));
            delay_ms(15);  /* stage2 固定等待高压和激光电压稳定 */
            lg_t_dac = get_system_ms();

            /* 步骤二: 每段读取一次偏置电压, 方便后续和老接口日志对齐分析. */
            APD_vol_data = Get_APD_VBR();
            LD_vol_data = Get_LD_VBR();

            /* 步骤三: 每段 reset 后重新写 FPGA 寄存器, 与 Measured_part_one 保持一致. */
            FPGA_Hal_reset();
            if (!meas_wait_fpga_idle("legacy_pipe", 0))
            {
                MEAS_SYNC_TRACE("[SYNC] legacy_pipe_idle_fail idx=%u\r\n", lg_idx);
                break;
            }
            lg_t_reset = get_system_ms();

            /* 步骤四: 按老接口顺序下发采集参数, 确保每段都是有效 acc=100 波形. */
            FPGA_Send_unsaturation_protocol(0xA1, ctx->measure_par.delay);
            FPGA_Send_unsaturation_protocol(0xA3, ctx->measure_par.freq);
            FPGA_Send_unsaturation_protocol(0xA4, ctx->measure_par.acc);
            FPGA_Send_unsaturation_protocol(0xA5, ctx->measure_par.tx_width);
            FPGA_Send_unsaturation_protocol(0xA7, ctx->measure_par.Thre_jude_num);
            FPGA_Send_unsaturation_protocol(0xA8, ctx->measure_par.pre_fpga_thr);
            FPGA_Send_unsaturation_protocol(0xAb, 0);
            FPGA_Send_unsaturation_protocol(0xAc, ctx->measure_par.freq_ul);
            FPGA_Send_unsaturation_protocol(0xAd, ctx->measure_par.freq_ll);
            FPGA_Send_unsaturation_protocol(0xB0, ctx->measure_par.acc_lower);/* 累加下限 */
            FPGA_Send_unsaturation_protocol(0xAf, 35000);
            lg_t_regs = get_system_ms();
            MEAS_SYNC_TRACE("[SYNC] legacy_pipe_regs idx=%u A1=%u A3=%u A4=%u A5=%u A7=%u A8=%u AC=%u AD=%u B0=%u AF=35000\r\n",
                            lg_idx,
                            ctx->measure_par.delay,
                            ctx->measure_par.freq,
                            ctx->measure_par.acc,
                            ctx->measure_par.tx_width,
                            ctx->measure_par.Thre_jude_num,
                            ctx->measure_par.pre_fpga_thr,
                            lg_ac,
                            lg_ad,
                            lg_b0);

            /* 步骤五: F1 启动本段采集, 55 读数在下面的回调版函数内部发送. */
            FPGA_send_byte(0xF1);
            delay_ms(1);
            lg_t_f1 = get_system_ms();

            /* 数据读取: 第 1 段替换写, 第 2..5 段累加写 + 算法回调 */
            if (lg_idx == 0)
            {
                memset(ctx->measure_par.buff, 0, sizeof(os_uint16_t) * ctx->measure_par.get_num);
                lg_peak = FPGA_data_get_cb(ctx->measure_par.buff, ctx->measure_par.get_num,
                                           OS_NULL, OS_NULL);
            }
            else
            {
                lg_peak = FPGA_data_get_acc_cb(ctx->measure_par.buff, ctx->measure_par.get_num,
                                               meas_legacy_algo_callback, &cb_ctx);
            }

            lg_seg_t1 = get_system_ms();
            MEAS_SYNC_TRACE("[TIMING] idx=%u dac=%d rst=%d regs=%d f1=%d fpga_acc=%d spi_read=%d total=%d\r\n",
                            lg_idx,
                            (long)(lg_t_dac - lg_seg_t0),
                            (long)(lg_t_reset - lg_t_dac),
                            (long)(lg_t_regs - lg_t_reset),
                            (long)(lg_t_f1 - lg_t_regs),
                            (long)(lg_seg_t1 - lg_t_f1),
                            (long)(lg_seg_t1 - lg_t_f1),
                            (long)(lg_seg_t1 - lg_seg_t0));
            lg_seg_raw0 = (os_uint16_t)(ctx->measure_par.buff[0] - lg_pre0);
            lg_seg_raw1 = (os_uint16_t)(ctx->measure_par.buff[1] - lg_pre1);
            if (lg_idx == 0)
            {
                os_uint16_t lg_freq_raw = ctx->measure_par.buff[0];
                os_uint16_t lg_freq_swap = (os_uint16_t)((lg_freq_raw << 8) | (lg_freq_raw >> 8));
                if (lg_freq_raw >= lg_freq_ll0 && lg_freq_raw <= lg_freq_ul0)
                {
                    lg_freq_lock = lg_freq_raw;
                }
                else if (lg_freq_swap >= lg_freq_ll0 && lg_freq_swap <= lg_freq_ul0)
                {
                    lg_freq_lock = lg_freq_swap;
                }
                if (lg_freq_lock != 0)
                {
                    ctx->fpga_freq_lock = lg_freq_lock;
#if MEAS_FORCE_FREQ_LOCK
                    /* ★ 强制锁频时, 不让 seg 0 反算结果覆盖固定值, 保证 5 段全部用 MEAS_FORCE_FREQ_VALUE */
                    MEAS_SYNC_TRACE("[SYNC] force_freq_lock_keep val=%u (skip buff[0] override)\r\n",
                                    (unsigned int)MEAS_FORCE_FREQ_VALUE);
#else
                    ctx->measure_par.freq = lg_freq_lock;
                    /* 锁频严格相等: freq_ul == freq_ll 触发 FPGA freq_lock_eq, 跳过 15 轮二分扫频 */
                    ctx->measure_par.freq_ll = lg_freq_lock;
                    ctx->measure_par.freq_ul = lg_freq_lock;
                    /* 累加联动: 上下限相等, FPGA measure_stop 早停永远不命中, 严格按 acc 走 */
                    ctx->measure_par.acc_lower = ctx->measure_par.acc;
#endif
                }
                MEAS_SYNC_TRACE("[SYNC] legacy_pipe_freq_lock raw=%u swap=%u lock=%u range=%u-%u\r\n",
                                lg_freq_raw,
                                lg_freq_swap,
                                lg_freq_lock,
                                lg_freq_ll0,
                                lg_freq_ul0);
                /* === FPGA 频率执行确认 ===
                 * MCU 写下去的频率字 (measure_par.freq) vs FPGA 返回的频率字 (buff[0] swap)
                 * match=YES 说明 FPGA 实际跑的频率跟 MCU 设的一致 */
                {
                    os_uint16_t mcu_set = ctx->measure_par.freq;
                    os_uint16_t fpga_eff = (lg_freq_swap >= lg_freq_ll0 && lg_freq_swap <= lg_freq_ul0)
                                            ? lg_freq_swap
                                            : ((lg_freq_raw >= lg_freq_ll0 && lg_freq_raw <= lg_freq_ul0)
                                               ? lg_freq_raw : lg_freq_swap);
                    os_uint8_t  match = (mcu_set == fpga_eff) ? 1 : 0;
                    os_uint32_t laser_hz = (fpga_eff != 0) ? (70000000u / fpga_eff) : 0;
                    MEAS_SYNC_TRACE_D("[FPGA_FREQ] mcu_set=%u fpga_buff0=%u swap=%u eff=%u match=%s laser_hz=%u\r\n",
                                    mcu_set,
                                    lg_freq_raw,
                                    lg_freq_swap,
                                    fpga_eff,
                                    match ? "YES" : "NO",
                                    (unsigned long)laser_hz);
                }
            }
            ctx->actual_seg_count = lg_idx + 1;
            MEAS_SYNC_TRACE("[SYNC] legacy_pipe_seg idx=%u t0_ms=%d t1_ms=%d seg_ms=%d peak=%u seg0=%u seg1=%u raw0=%u raw1=%u raw10=%u raw50=%u raw100=%u raw500=%u raw800=%u raw1000=%u\r\n",
                            lg_idx,
                            (long)lg_seg_t0,
                            (long)lg_seg_t1,
                            (long)(lg_seg_t1 - lg_seg_t0),
                            lg_peak,
                            lg_seg_raw0,
                            lg_seg_raw1,
                            ctx->measure_par.buff[0],
                            ctx->measure_par.buff[1],
                            (ctx->measure_par.get_num > 10) ? ctx->measure_par.buff[10] : 0,
                            (ctx->measure_par.get_num > 50) ? ctx->measure_par.buff[50] : 0,
                            (ctx->measure_par.get_num > 100) ? ctx->measure_par.buff[100] : 0,
                            (ctx->measure_par.get_num > 500) ? ctx->measure_par.buff[500] : 0,
                            (ctx->measure_par.get_num > 800) ? ctx->measure_par.buff[800] : 0,
                            (ctx->measure_par.get_num > 1000) ? ctx->measure_par.buff[1000] : 0);
            /* 累加校验日志: pre 不是 0 且 after 增长, 就说明本段没有重新清 buffer.
             * raw0 可能超过 65535 后回绕, 所以更建议看 raw50/raw100/raw500 这些小幅点. */
            MEAS_SYNC_TRACE("[SYNC] legacy_pipe_acc_chk idx=%u pre0=%u aft0=%u pre50=%u aft50=%u pre100=%u aft100=%u pre500=%u aft500=%u\r\n",
                            lg_idx,
                            lg_pre0,
                            ctx->measure_par.buff[0],
                            lg_pre50,
                            (ctx->measure_par.get_num > 50) ? ctx->measure_par.buff[50] : 0,
                            lg_pre100,
                            (ctx->measure_par.get_num > 100) ? ctx->measure_par.buff[100] : 0,
                            lg_pre500,
                            (ctx->measure_par.get_num > 500) ? ctx->measure_par.buff[500] : 0);
        }

        /* 最后再跑一次算法处理完整累加数据 */
        if (ctx->actual_seg_count > 0)
        {
            int32_t final_algo_t0;
            int32_t final_algo_t1;

            /* 最终算法单独计时, 起始日志不计入算法本体耗时. */
            MEAS_SYNC_TRACE("[SYNC] legacy_pipe_final_algo segs=%u\r\n", ctx->actual_seg_count);
            final_algo_t0 = get_system_ms();
            meas_sync_algo_run_current(&ctx->measure_par, &algo_out);
            final_algo_t1 = get_system_ms();
            meas_sync_algo_trace_profile("legacy_final");
            /* 将最终算法结果回填到统一上下文, 后续 finish 才能封进 AA EE/AA BB 协议字段. */
            meas_sync_algo_apply_result(&ctx->measure_par,
                                        &algo_out,
                                        &ctx->results,
                                        &ctx->peak_point,
                                        &ctx->pulse_width,
                                        &ctx->max_index,
                                        &ctx->max_value,
                                        &ctx->debug_peak_pos,
                                        &ctx->debug_peak_val,
                                        &ctx->debug_front_x10,
                                        &ctx->debug_front_dist,
                                        &ctx->debug_peak_x10,
                                        &ctx->debug_peak_dist);
            ctx->debug_drift = (os_uint16_t)algo_out.drift;
            ctx->noise_max = (os_uint16_t)algo_out.noise_max;
            ctx->add_num_wave = ctx->actual_seg_count * ctx->measure_par.acc;
            ctx->stop_reason = algo_out.final_gate ? MEAS_STOP_REASON_STAGE2_FULL : MEAS_STOP_REASON_STAGE2_REJECT;
            MEAS_SYNC_TRACE("[SYNC] legacy_pipe_final_done algo_ms=%d dist=%d conf_x100=%d\r\n",
                            (long)(final_algo_t1 - final_algo_t0),
                            algo_out.cal_dist_mm,
                            algo_out.confidence_x100);
        }

        lg_total_t1 = get_system_ms();
        MEAS_SYNC_TRACE("[SYNC] legacy_pipe_done segs=%u total_ms=%d\r\n",
                        ctx->actual_seg_count,
                        (long)(lg_total_t1 - lg_total_t0));
    }
#elif MEAS_STAGE2_FPGA_TIMING_ONLY
    /* 终极隔离: 不走算法 pipeline, 只跑顺序 FPGA 采集 + 时序 trace.
     * 用于排除算法/处理逻辑, 验证 FPGA 采集闭环和速度本身. */
    MEAS_SYNC_TRACE("[SYNC] force_stage2 route=fpga_timing_only\r\n");
    meas_run_stage2_fpga_timing_only(&ctx->measure_par,
                                     &ctx->actual_seg_count);
    ctx->results.Uncal_dist = 0;        /* 无算法, 不出距离 */
    ctx->results.Cal_dist = 0;
#else
    /* 正常路径: 调用 stage2 pipeline 函数 (含算法决策 + overlap) */
    meas_run_sync_stage2_pipeline(&ctx->measure_par,
                                  &ctx->results,
                                  &ctx->peak_point,
                                  &ctx->pulse_width,
                                  &ctx->max_index,
                                  &ctx->max_value,
                                  &ctx->stop_reason,
                                  &ctx->actual_seg_count,
                                  &ctx->debug_drift,
                                  &ctx->debug_anchor_pos,
                                  &ctx->debug_peak_pos,
                                  &ctx->debug_peak_val,
                                  &ctx->debug_front_x10,
                                  &ctx->debug_front_dist,
                                  &ctx->debug_peak_x10,
                                  &ctx->debug_peak_dist,
                                  &ctx->noise_max);
#endif
#endif
}

/* 旧版强制 stage2：非 sync 兼容路径 */
static void meas_st_legacy_force(meas_ctx_t *ctx)
{
#if __TESTCFG_DATA_ACQ_EN__ && !MEAS_USE_SYNC_TOF_ALGO
    ctx->stage = 2;                        /* 设置 stage=2 */
    MEAS_LEGACY_TRACE("[LEGACY] force_stage2_legacy mode=%u req_stage=%u\r\n",
                      Serial_com_pro.dist_measurement_mode,
                      Serial_com_pro.dist_measurement_stage);
#endif
}

/* mode3 扫描状态：纯调试采集模式 */
static meas_state_t meas_st_mode3_scan(meas_ctx_t *ctx)
{
#if __TESTCFG_DATA_ACQ_EN__
    if (Serial_com_pro.dist_measurement_mode == 3)
    {
        ctx->stage = Serial_com_pro.dist_measurement_stage;
        if (ctx->stage == 3)
        {
            ctx->stage = 2; /* Compatibility: old commands used 3 for the far stage. */
        }
        if (ctx->stage == 2)
        {
            /* 配置 mode3 参数（低频采集） */
            ctx->measure_par.rx_pwm  = ctx->meas_cfgpar->APD_Pwm[0];  /* APD PWM */
            ctx->measure_par.tx_pwm  = ctx->meas_cfgpar->LD_Pwm[2];    /* LD PWM: calibrated far-distance setting */
            ctx->measure_par.freq    = 1000;                           /* 低频 */
            ctx->measure_par.delay   = 0;                              /* 无延迟 */
            ctx->measure_par.acc     = meas_apply_acc_limit(300);      /* 累加次数 */
            ctx->measure_par.acc_lower = 0;                            /* 累加下限默认 0=不限 */
            ctx->measure_par.get_num = 1000;                           /* 采样点数 */
            ctx->measure_par.buff    = ctx->meas_buff;                 /* 缓冲区 */
            ctx->measure_par.pre_fpga_thr = 200;                       /* FPGA 阈值 */
            ctx->measure_par.Thre_jude_num  = 15;                      /* 判断阈值 */
            ctx->measure_par.delay_acc_max = 0;                        /* 延迟累加上限 */
            ctx->measure_par.delay_acc_min = 0;                        /* 延迟累加下限 */
            ctx->measure_par.freq_ul = 1000;                           /* 频率上限 */
            ctx->measure_par.freq_ll = 1000;                           /* 频率下限 */
            ctx->measure_par.measure_stage = 2;                        /* 测量阶段 */
            ctx->measure_par.tx_width = MEAS_TX_WIDTH_MODE3_LOW_FREQ;  /* TX 脉宽 */
            Measured_part_one(&ctx->measure_par, 0);                   /* 执行采集 */
            ctx->results.Cal_dist = 0;                                 /* 调试模式不计算距离 */
            return MEAS_ST_DONE;                                       /* 直接完成 */
        }
    }
#endif
    return MEAS_ST_STAGE0_RUN;      /* 非 mode3，走正常 stage0 路径 */
}

/* stage0 运行状态：首轮轻量探测（至少累加 20 次，避免强信号过早停） */
static void meas_st_stage0_run(meas_ctx_t *ctx)
{
    int32_t buff_der[110];
#if MEAS_STAGE01_PERF_TRACE_OPEN
    int32_t s0_t0 = get_system_ms();
    int32_t s0_t_fpga;
    int32_t s0_t_post;
    int32_t s0_t_algo = s0_t0;
#endif

    /* 配置 stage0 参数（轻量探测） */
    ctx->measure_par.rx_pwm  = ctx->meas_cfgpar->APD_Pwm[0];  /* APD PWM */
    ctx->measure_par.tx_pwm  = ctx->meas_cfgpar->LD_Pwm[0];   /* LD PWM */
    ctx->measure_par.freq    = 2000;                           /* 从最低频开始扫频 */
    ctx->measure_par.delay   = 0;                              /* 无延迟 */
    ctx->measure_par.acc     = meas_apply_acc_limit(MEAS_STAGE_MIN_ACC); /* 少量累加 */
    ctx->measure_par.acc_lower = ctx->measure_par.acc;          /* 强信号也至少累加 20 次 */
    ctx->measure_par.get_num = 1000;                           /* 采样点数 */
    ctx->measure_par.buff    = ctx->meas_buff;                 /* 缓冲区 */
    ctx->measure_par.pre_fpga_thr = 130;                       /* FPGA 阈值 */
    ctx->measure_par.Thre_jude_num  = 50;                      /* 判断阈值 */
    ctx->measure_par.delay_acc_max = 0;                        /* 延迟累加上限 */
    ctx->measure_par.delay_acc_min = 0;                        /* 延迟累加下限 */
    ctx->measure_par.freq_ul = 60000;                          /* 频率上限 */
    ctx->measure_par.freq_ll = 2000;                           /* 频率下限 */
    ctx->measure_par.measure_stage = 0;                        /* 测量阶段 */
    ctx->measure_par.tx_width = MEAS_TX_WIDTH_S0;              /* TX 脉宽 */
    Measured_part_one(&ctx->measure_par, 0);                   /* 执行采集 */
#if MEAS_STAGE01_PERF_TRACE_OPEN
    s0_t_fpga = get_system_ms();
#endif

    /* 提取累加波数 */
    if(ctx->measure_par.buff[1] == 0)
        ctx->add_num_wave = 1;
    else
        ctx->add_num_wave = ctx->measure_par.buff[1];

    /* 计算噪声统计（后 50 个点） */
    for(int i = 950; i < ctx->measure_par.get_num; i++){
        ctx->sum += ctx->measure_par.buff[i];
        if (ctx->measure_par.buff[i] > ctx->max_buff){
            ctx->max_buff = ctx->measure_par.buff[i];
        }
    }
    ctx->average = (float)ctx->sum / 100;                       /* 平均噪声 */
    ctx->soft_thr = 20 * ctx->add_num_wave + ctx->max_buff;     /* 软阈值 */

    /* 主峰搜索 */
    ctx->num_start = 2;
    ctx->num_end   = ctx->measure_par.get_num;
    ctx->res_max = Maximum_search(ctx->measure_par.buff, ctx->num_start, ctx->num_end, 20);
    ctx->max_index = ctx->res_max.max.index;
    ctx->max_value = ctx->res_max.max.value;

    /* 边缘检测 + 峰位计算 */
    ctx->buff_slop_end = buff_to_buff_der(ctx->meas_buff, buff_der, ctx->max_index, ctx->num_end);
    ctx->buff_der_max = Get_Maximum_Rising_Edge_Slope(buff_der, ctx->max_index, ctx->buff_slop_end, 8);
    ctx->peak_point = ctx->buff_der_max.Edge_front - 51 + ctx->max_index;
    ctx->pulse_width  = (ctx->buff_der_max.Edge_back - ctx->buff_der_max.Edge_front) * 100;

    /* 距离计算（原始未校准） */
    ctx->dis = ((ctx->peak_point + ctx->measure_par.delay) * 2141.535f - 4780.52f) / 100.0f + 0.5f;

    /* 频率校准 */
    ctx->freq_temp = ctx->measure_par.buff[0] - ctx->meas_cfgpar->Cal_Freq;
    if(ctx->freq_temp <= 1000)
        ctx->freq_temp = 1000;
    else if(ctx->freq_temp > 15000)
        ctx->freq_temp = 15000;
    /* measure_result_cal removed: calibration no longer used */
    //ctx->dis = measure_result_cal(ctx->dis, ctx->freq_temp);
#if MEAS_STAGE01_PERF_TRACE_OPEN
    s0_t_post = get_system_ms();
#endif

#if MEAS_STAGE01_PERF_TRACE_OPEN
    s0_t_algo = get_system_ms();
    MEAS_STAGE01_PERF_TRACE("[T01] s0 t=%d f=%d p=%d a=%d\r\n",
                    (long)(s0_t_algo - s0_t0),
                    (long)(s0_t_fpga - s0_t0),
                    (long)(s0_t_post - s0_t_fpga),
                    (long)(s0_t_algo - s0_t_post));
#endif
}

/* stage0 决策状态：判断是否升级到 stage1/stage2 */
static meas_state_t meas_st_stage0_decide(meas_ctx_t *ctx)
{
#if MEAS_STAGE01_PERF_TRACE_OPEN
    int32_t s0_decide_t0 = get_system_ms();
    int32_t s0_decide_t1;
#endif
    meas_state_t next_state;
    os_uint8_t force_stage0 = meas_is_force_stage_request(0);

    /* 判断 1：阈值异常 → 升级 stage1 */
    if(!force_stage0 && (ctx->measure_par.buff[0] < 5000 && 
         ((ctx->max_value <  (80 * ctx->add_num_wave + ctx->max_buff))&&(ctx->max_value >  (7* ctx->add_num_wave + ctx->max_buff))) && ctx->seg == 0))
    {
        ctx->stage = 1;
        MEAS_SYNC_TRACE("[SYNC] stage_switch 0_to_1 reason=thr raw0=%u max=%u add=%u pre=%u\r\n",
                        ctx->measure_par.buff[0],
                        ctx->max_value,
                        ctx->add_num_wave,
                        ctx->measure_par.pre_fpga_thr);
    }
    /* 判断 2：频率过高 → 升级 stage1 */
    else if(!force_stage0 && ((ctx->measure_par.buff[0] - ctx->meas_cfgpar->Cal_Freq >= 6000&&ctx->measure_par.buff[0] - ctx->meas_cfgpar->Cal_Freq <= 8000 )&& (ctx->max_value <  (80 * ctx->add_num_wave + ctx->max_buff))&& ctx->seg == 0))
    {
        ctx->stage = 1;
        MEAS_SYNC_TRACE("[SYNC] stage_switch 0_to_1 reason=freq raw0=%u cal=%u\r\n",
                        ctx->measure_par.buff[0],
                        ctx->meas_cfgpar->Cal_Freq);
    }
    else
    {
        /* 判断 3：近距 + 低频 → 升级 stage1（跳过近端反射） */
        if(!force_stage0 && ctx->dis <= 20)
        {
            if(ctx->measure_par.buff[0] <= ctx->measure_par.freq_ll)
            {
                /* 找到波形下降沿位置作为延迟 */
                for(uint8_t i = ctx->max_index + 1; i < 50; i++)
                {
                    if(ctx->measure_par.buff[i+1] - ctx->measure_par.buff[i] >= 0)
                    {
                        ctx->buff_last_pos = i - 1;
                        break;
                    }
                }
                ctx->measure_par.delay = ctx->buff_last_pos;
                ctx->stage = 2;
                ctx->return_mode = 1;
                MEAS_SYNC_TRACE("[SYNC] stage_switch 0_to_1 reason=near_lowfreq delay=%u max=%u dis=%d\r\n",
                                ctx->measure_par.delay,
                                ctx->max_index,
                                (int)ctx->dis);
            }
            else
            {
                /* 检查是否有第二峰（近距多径反射） */
                ctx->res_max2 = Maximum_search(ctx->measure_par.buff, ctx->max_index + 8, ctx->num_end, 20);
                if(ctx->res_max2.max.value >   (10 * ctx->add_num_wave + ctx->max_buff))
                {
                    for(uint8_t i = ctx->max_index + 1; i < 59; i++)
                    {
                        if(ctx->measure_par.buff[i+1] - ctx->measure_par.buff[i] >= 0)
                        {
                            ctx->buff_last_pos = i - 1;
                            break;
                        }
                    }
                    ctx->measure_par.delay = ctx->buff_last_pos;
                    ctx->stage = 0;
                    ctx->return_mode = 2;
                    MEAS_SYNC_TRACE("[SYNC] stage_switch 0_to_1 reason=near_second_peak delay=%u max2=%u val2=%u\r\n",
                                    ctx->measure_par.delay,
                                    ctx->res_max2.max.index,
                                    ctx->res_max2.max.value);
                }
                else
                {
                    ctx->stage = 2;
                    ctx->return_mode = 2;
                }

            }
        }
        /* 判断 4：弱信号 + 低频 → 升级 stage1 */
        else if(!force_stage0 && ctx->measure_par.buff[0] <= ctx->measure_par.freq_ll && ctx->max_value <  (5 * ctx->add_num_wave + ctx->max_buff))
        {
            ctx->stage = 2;
            ctx->return_mode = 3;
            ctx->measure_par.delay = 8;
            MEAS_SYNC_TRACE("[SYNC] stage_switch 0_to_1 reason=weak_lowfreq delay=%u raw0=%u max=%u soft=%d\r\n",
                            ctx->measure_par.delay,
                            ctx->measure_par.buff[0],
                            ctx->max_value,
                            (int)ctx->soft_thr);
        }
        /* stage0 有效：保留结果 */
        if(ctx->stage == 0)
        {
            if(ctx->max_value >= ctx->soft_thr && ctx->max_index < 325)
            {
                pw_thr = (ctx->max_value * 0.6065f) + (ctx->measure_par.buff[999] * 0.3935f);
                ctx->results.mode = 1;
                if(ctx->peak_point <= 1)
                    ctx->dis = 0;
                else
                    ctx->dis = ((ctx->peak_point + ctx->measure_par.delay) * 2141.535f - 4780.52f) / 100.0f + 0.5f;
                ctx->results.Uncal_dist = ctx->dis;
                if(ctx->results.Uncal_dist <= 5)
                    ctx->results.Uncal_dist = 0;
#if MEAS_USE_SYNC_TOF_ALGO && MEAS_STAGE0_SYNC_ALGO
                if(ctx->seg == 0 && ctx->results.Uncal_dist > 0)
                {
                    _Measur_res algo_results = {0};
                    float algo_peak_point = ctx->peak_point;
                    os_uint16_t algo_pulse_width = ctx->pulse_width;
                    os_uint16_t algo_max_index = ctx->max_index;
                    os_uint16_t algo_max_value = ctx->max_value;
                    os_uint16_t algo_debug_peak_pos = ctx->debug_peak_pos;
                    os_uint16_t algo_debug_peak_val = ctx->debug_peak_val;
                    os_uint16_t algo_debug_front_x10 = ctx->debug_front_x10;
                    os_uint16_t algo_debug_front_dist = ctx->debug_front_dist;
                    os_uint16_t algo_debug_peak_x10 = ctx->debug_peak_x10;
                    os_uint16_t algo_debug_peak_dist = ctx->debug_peak_dist;

                    MEAS_SYNC_TRACE("[SYNC] stage0_exit_algo_call maxidx=%u maxval=%u legacy_uncal=%u\r\n",
                                    ctx->max_index,
                                    ctx->max_value,
                                    ctx->results.Uncal_dist);
                    if(meas_run_sync_tof_algo(&ctx->measure_par,
                                              &algo_results,
                                              &algo_peak_point,
                                              &algo_pulse_width,
                                              &algo_max_index,
                                              &algo_max_value,
                                              &ctx->stop_reason,
                                              &algo_debug_peak_pos,
                                              &algo_debug_peak_val,
                                              &algo_debug_front_x10,
                                              &algo_debug_front_dist,
                                              &algo_debug_peak_x10,
                                              &algo_debug_peak_dist)
                       && algo_results.Cal_dist > 0)
                    {
                        ctx->results = algo_results;
                        ctx->peak_point = algo_peak_point;
                        ctx->pulse_width = algo_pulse_width;
                        ctx->max_index = algo_max_index;
                        ctx->max_value = algo_max_value;
                        ctx->debug_peak_pos = algo_debug_peak_pos;
                        ctx->debug_peak_val = algo_debug_peak_val;
                        ctx->debug_front_x10 = algo_debug_front_x10;
                        ctx->debug_front_dist = algo_debug_front_dist;
                        ctx->debug_peak_x10 = algo_debug_peak_x10;
                        ctx->debug_peak_dist = algo_debug_peak_dist;
                        ctx->algo_result_valid = 1;
                        ctx->dis = ctx->results.Uncal_dist;
                    }
                    else
                    {
                        ctx->algo_result_valid = 0;
                    }
                }
#endif
            }
            else
            {
                ctx->results.Uncal_dist = 0;
            }
        }
        if(!force_stage0 && ctx->stage == 0 && ctx->results.Uncal_dist == 0)
        {
            ctx->stage = 1;
            MEAS_SYNC_TRACE("[SYNC] stage_switch 0_to_1 reason=s0_miss_fallback raw0=%u max=%u soft=%d\r\n",
                            ctx->measure_par.buff[0],
                            ctx->max_value,
                            (int)ctx->soft_thr);
        }
    }
    MEAS_SYNC_TRACE("[STATE] stage0_decide stage=%u\r\n", ctx->stage);
    if (ctx->stage == 1)      next_state = MEAS_ST_STAGE1_RUN;
    else if (ctx->stage == 2) next_state = MEAS_ST_STAGE2_RUN;
    else                      next_state = MEAS_ST_FINISH;
#if MEAS_STAGE01_PERF_TRACE_OPEN
    s0_decide_t1 = get_system_ms();
    MEAS_STAGE01_PERF_TRACE("[T01] s0d t=%d st=%u n=%d\r\n",
                    (long)(s0_decide_t1 - s0_decide_t0),
                    ctx->stage,
                    (int)next_state);
#endif
    return next_state;
}

/* stage1 运行状态：中距离复测（更严格的阈值判断） */
static void meas_st_stage1_run(meas_ctx_t *ctx)
{
    int32_t buff_der[110];
    if(ctx->stage == 1)
    {
        os_uint16_t legacy_uncal_stage1 = 0;
        float legacy_peak_point_stage1 = 0.0f;
        os_uint16_t legacy_pulse_width_stage1 = 0;
        os_uint16_t legacy_max_index_stage1 = 0;
        os_uint16_t legacy_max_value_stage1 = 0;
#if MEAS_STAGE01_PERF_TRACE_OPEN
        int32_t s1_t0 = get_system_ms();
        int32_t s1_t_fpga;
        int32_t s1_t_post;
        int32_t s1_t_algo = s1_t0;
#endif

        /* 重置 stage0 累加残留（ctx 持久化变量，必须显式清零） */
        ctx->sum = 0;
        ctx->max_buff = 0;

        /* 配置 stage1 参数（中距离复测） */
        ctx->measure_par.rx_pwm  = ctx->meas_cfgpar->APD_Pwm[1];  /* APD PWM */
        ctx->measure_par.tx_pwm  = ctx->meas_cfgpar->LD_Pwm[1];   /* LD PWM */
        ctx->measure_par.freq    = 1000;                           /* 从最低频开始扫频 */
        ctx->measure_par.delay   = 0;                              /* 无延迟 */
        ctx->measure_par.acc     = meas_apply_acc_limit(MEAS_STAGE_MIN_ACC); /* 累加次数 */
        ctx->measure_par.acc_lower = ctx->measure_par.acc;          /* 强信号也至少累加 20 次 */
        ctx->measure_par.get_num = 1000;                           /* 采样点数 */
        ctx->measure_par.buff    = ctx->meas_buff;                 /* 缓冲区 */
        ctx->measure_par.pre_fpga_thr = 140;                       /* FPGA 阈值（更严格） */
        ctx->measure_par.Thre_jude_num  = 50;                       /* 舍弃前 50 个脉冲 */
        ctx->measure_par.delay_acc_max = 0;                        /* 延迟累加上限 */
        ctx->measure_par.delay_acc_min = 0;                        /* 延迟累加下限 */
        ctx->measure_par.freq_ul = 60000;                          /* 频率上限 */
        ctx->measure_par.freq_ll = 1000;                           /* 频率下限 */
        ctx->measure_par.measure_stage = 1;                        /* 测量阶段 */
        ctx->measure_par.tx_width = MEAS_TX_WIDTH_S1;              /* TX 脉宽 */
        Measured_part_one(&ctx->measure_par, 0);                   /* 执行采集 */
#if MEAS_STAGE01_PERF_TRACE_OPEN
        s1_t_fpga = get_system_ms();
#endif

        /* 提取累加波数 */
        if(ctx->measure_par.buff[1] == 0)
            ctx->add_num_wave = 1;
        else
            ctx->add_num_wave = ctx->measure_par.buff[1];

        /* 计算噪声统计 */
        for(int i = 950; i < ctx->measure_par.get_num; i++){
            ctx->sum += ctx->measure_par.buff[i];
            if (ctx->measure_par.buff[i] > ctx->max_buff){
                ctx->max_buff = ctx->measure_par.buff[i];
            }
        }
        ctx->average = (float)ctx->sum / 100;                       /* 平均噪声 */
        ctx->num_start = 2;
        ctx->soft_thr = 30 * ctx->add_num_wave + ctx->max_buff;     /* 软阈值 */
        ctx->num_end   = ctx->measure_par.get_num;

        /* 主峰搜索 */
        ctx->res_max = Maximum_search(ctx->measure_par.buff, ctx->num_start, ctx->num_end, 20);
        ctx->max_index = ctx->res_max.max.index;
        ctx->max_value = ctx->res_max.max.value;

        /* 强信号路径 */
        if(ctx->max_value >= ctx->soft_thr && ctx->max_index < 325)
        {
            pw_thr = (ctx->max_value * 0.6065f) + (ctx->measure_par.buff[999] * 0.3935f);
            ctx->buff_slop_end = buff_to_buff_der(ctx->meas_buff, buff_der, ctx->max_index, ctx->num_end);
            ctx->buff_der_max = Get_Maximum_Rising_Edge_Slope(buff_der, ctx->max_index, ctx->buff_slop_end, 8);
            ctx->peak_point = ctx->buff_der_max.Edge_front - 51 + ctx->max_index;
            ctx->pulse_width  = (ctx->buff_der_max.Edge_back - ctx->buff_der_max.Edge_front) * 100;
            if(ctx->peak_point <= 1)
                ctx->dis = 0;
            else
                ctx->dis = ((ctx->peak_point + ctx->measure_par.delay) * 2141.535f - 4780.52f) / 100.0f + 0.5f;
            ctx->results.Uncal_dist = ctx->dis;
            if(ctx->results.Uncal_dist <= 5)
                ctx->results.Uncal_dist = 0;
        }
        /* 弱信号路径（更软的阈值） */
        else
        {
            os_uint16_t acc_sqrt = 0;
            while ((os_uint32_t)(acc_sqrt + 1U) * (os_uint32_t)(acc_sqrt + 1U) <= ctx->measure_par.buff[1])
            {
                acc_sqrt++;
            }
            ctx->soft_thr = acc_sqrt * 10 + ctx->max_buff;
            pw_thr = ctx->soft_thr;
            ctx->buff_slop_end = buff_to_buff_der(ctx->meas_buff, buff_der, ctx->max_index, ctx->num_end);
            ctx->buff_der_max = Get_Maximum_Rising_Edge_Slope(buff_der, ctx->max_index, ctx->buff_slop_end, 8);
            ctx->peak_point = ctx->buff_der_max.Edge_front - 51 + ctx->max_index;
            ctx->pulse_width  = (ctx->buff_der_max.Edge_back - ctx->buff_der_max.Edge_front) * 100;
            if(ctx->max_value > pw_thr)
            {
                if(ctx->peak_point <= 1)
                    ctx->results.Uncal_dist = 0;
                else
                    ctx->results.Uncal_dist = ((ctx->peak_point + ctx->measure_par.delay) * 2141.535f - 4780.52f) / 100.0f + 0.5f;
            }
        }
#if MEAS_STAGE01_PERF_TRACE_OPEN
        s1_t_post = get_system_ms();
#endif
#if MEAS_USE_SYNC_TOF_ALGO && MEAS_STAGE0_SYNC_ALGO
        legacy_uncal_stage1 = ctx->results.Uncal_dist;
        legacy_peak_point_stage1 = ctx->peak_point;
        legacy_pulse_width_stage1 = ctx->pulse_width;
        legacy_max_index_stage1 = ctx->max_index;
        legacy_max_value_stage1 = ctx->max_value;

        if (ctx->seg == 0 && legacy_uncal_stage1 > 0 && !meas_is_force_stage_request(1))
        {
            _Measur_res algo_results = {0};
            float algo_peak_point = ctx->peak_point;
            os_uint16_t algo_pulse_width = ctx->pulse_width;
            os_uint16_t algo_max_index = ctx->max_index;
            os_uint16_t algo_max_value = ctx->max_value;
            os_uint16_t algo_debug_peak_pos = ctx->debug_peak_pos;
            os_uint16_t algo_debug_peak_val = ctx->debug_peak_val;
            os_uint16_t algo_debug_front_x10 = ctx->debug_front_x10;
            os_uint16_t algo_debug_front_dist = ctx->debug_front_dist;
            os_uint16_t algo_debug_peak_x10 = ctx->debug_peak_x10;
            os_uint16_t algo_debug_peak_dist = ctx->debug_peak_dist;

            MEAS_SYNC_TRACE("[SYNC] stage1_exit_algo_call maxidx=%u maxval=%u legacy_uncal=%u\r\n",
                            ctx->max_index,
                            ctx->max_value,
                            legacy_uncal_stage1);
            if (meas_run_sync_tof_algo(&ctx->measure_par,
                                       &algo_results,
                                       &algo_peak_point,
                                       &algo_pulse_width,
                                       &algo_max_index,
                                       &algo_max_value,
                                       &ctx->stop_reason,
                                       &algo_debug_peak_pos,
                                       &algo_debug_peak_val,
                                       &algo_debug_front_x10,
                                       &algo_debug_front_dist,
                                       &algo_debug_peak_x10,
                                       &algo_debug_peak_dist)
                && algo_results.Cal_dist > 0)
            {
                ctx->results = algo_results;
                ctx->peak_point = algo_peak_point;
                ctx->pulse_width = algo_pulse_width;
                ctx->max_index = algo_max_index;
                ctx->max_value = algo_max_value;
                ctx->debug_peak_pos = algo_debug_peak_pos;
                ctx->debug_peak_val = algo_debug_peak_val;
                ctx->debug_front_x10 = algo_debug_front_x10;
                ctx->debug_front_dist = algo_debug_front_dist;
                ctx->debug_peak_x10 = algo_debug_peak_x10;
                ctx->debug_peak_dist = algo_debug_peak_dist;
                ctx->algo_result_valid = 1;
                ctx->dis = ctx->results.Uncal_dist;
            }
            else
            {
                ctx->algo_result_valid = 0;
                ctx->results.Uncal_dist = legacy_uncal_stage1;
                ctx->results.Cal_dist = 0;
                ctx->peak_point = legacy_peak_point_stage1;
                ctx->pulse_width = legacy_pulse_width_stage1;
                ctx->max_index = legacy_max_index_stage1;
                ctx->max_value = legacy_max_value_stage1;
            }
        }
        else
        {
            ctx->algo_result_valid = 0;
        }
#endif
#if MEAS_STAGE01_PERF_TRACE_OPEN
        s1_t_algo = get_system_ms();
        MEAS_STAGE01_PERF_TRACE("[T01] s1 t=%d f=%d p=%d a=%d\r\n",
                        (long)(s1_t_algo - s1_t0),
                        (long)(s1_t_fpga - s1_t0),
                        (long)(s1_t_post - s1_t_fpga),
                        (long)(s1_t_algo - s1_t_post));
#endif
        MEAS_SYNC_TRACE("[STATE] stage1_done stage=%u uncal=%u\r\n", ctx->stage, ctx->results.Uncal_dist);
    }
}

/* stage2 运行状态：pipeline 边采边算 + 段间锁频 */
static void meas_st_stage2_run(meas_ctx_t *ctx)
{
    if(ctx->stage == 2)
    {
        /* 配置 stage2 参数（远距精测，pipeline 模式） */
        ctx->measure_par.rx_pwm  = ctx->meas_cfgpar->APD_Pwm[2];  /* APD PWM */
        ctx->measure_par.tx_pwm  = ctx->meas_cfgpar->LD_Pwm[2];    /* LD PWM: calibrated far-distance setting */
        ctx->measure_par.freq    = MEAS_STAGE2_FREQ_LOW;          /* 从最低频开始扫频 */
        ctx->measure_par.delay   = MEAS_SYNC_STAGE2_DELAY;         /* 延迟（近距跳过反射） */
        ctx->measure_par.acc     = meas_apply_acc_limit(500);      /* 大量累加 */
        ctx->measure_par.acc_lower = 0;                            /* 累加下限默认 0=不限 */
#if MEAS_STAGE2_STREAM_SNAPSHOT
        ctx->measure_par.get_num = 1202;                           /* stream: freq/acc + 1200 wave words */
#else
        ctx->measure_par.get_num = 1000;                           /* legacy F1/55 path */
#endif
        ctx->measure_par.buff    = ctx->meas_buff;                 /* 缓冲区 */
        ctx->measure_par.pre_fpga_thr = 130;                       /* FPGA 阈值 */
        ctx->measure_par.Thre_jude_num  = 15;                      /* 判断阈值 */
        ctx->measure_par.delay_acc_max = 0;                        /* 延迟累加上限 */
        ctx->measure_par.delay_acc_min = 0;                        /* 延迟累加下限 */
        ctx->measure_par.freq_ul = MEAS_STAGE2_FREQ_HIGH;          /* 频率上限 */
        ctx->measure_par.freq_ll = MEAS_STAGE2_FREQ_LOW;           /* 频率下限 */
        ctx->measure_par.measure_stage = 2;                        /* 测量阶段 */
        ctx->measure_par.tx_width = MEAS_TX_WIDTH_S2;              /* TX 脉宽（宽脉宽） */
        MEAS_LEGACY_TRACE("[LEGACY] stage2_enter mode=%u req_stage=%u rx=%u tx=%u freq=%u acc=%u delay=%u get=%u txw=%u\r\n",
                          Serial_com_pro.dist_measurement_mode,
                          Serial_com_pro.dist_measurement_stage,
                          ctx->measure_par.rx_pwm,
                          ctx->measure_par.tx_pwm,
                          ctx->measure_par.freq,
                          ctx->measure_par.acc,
                          ctx->measure_par.delay,
                          ctx->measure_par.get_num,
                          ctx->measure_par.tx_width);
#if MEAS_USE_SYNC_TOF_ALGO && MEAS_SYNC_STAGE2_DIRECT
#if MEAS_STAGE2_STREAM_SNAPSHOT
        /* FPGA stream mode: one 0x55 start, then repeated 0x56 cumulative snapshots. */
        (void)meas_run_stage2_stream_snapshot(ctx);
#else
        /* 调用 stage2 pipeline 函数（边采边算 + 段间锁频） */
        meas_run_sync_stage2_pipeline(&ctx->measure_par,
                                      &ctx->results,
                                      &ctx->peak_point,
                                      &ctx->pulse_width,
                                      &ctx->max_index,
                                      &ctx->max_value,
                                      &ctx->stop_reason,
                                      &ctx->actual_seg_count,
                                      &ctx->debug_drift,
                                      &ctx->debug_anchor_pos,
                                      &ctx->debug_peak_pos,
                                      &ctx->debug_peak_val,
                                      &ctx->debug_front_x10,
                                      &ctx->debug_front_dist,
                                      &ctx->debug_peak_x10,
                                      &ctx->debug_peak_dist,
                                      &ctx->noise_max);
        MEAS_SYNC_TRACE("[SYNC] stage2_done stage=%u uncal=%u stop=%u segs=%u\r\n",
                        ctx->stage, ctx->results.Uncal_dist, ctx->stop_reason, ctx->actual_seg_count);
#endif
        ctx->algo_result_valid = (ctx->seg == 0 && ctx->results.Cal_dist > 0) ? 1 : 0;
#else
        /* 旧版路径：单次盲采 */
        Measured_part_one(&ctx->measure_par, 0);
#endif
    }
}

static void meas_st_finish(meas_ctx_t *ctx)
{
    os_uint16_t freq_raw = (ctx->fpga_freq_lock != 0) ? ctx->fpga_freq_lock : ctx->measure_par.buff[0];
    os_uint16_t final_apd_v = APD_vol_data;
    os_uint16_t final_ld_v = LD_vol_data;
    os_uint16_t final_rx_set = (os_uint16_t)(MEAS_BIAS_APD(ctx->measure_par.measure_stage, ctx->measure_par.rx_pwm) + APD_adj_value);
    os_uint16_t final_tx_set = MEAS_BIAS_LD(ctx->measure_par.measure_stage, ctx->measure_par.tx_pwm);
    os_uint16_t final_peak_height = 0;
    os_uint8_t final_seg_idx = 0;
    os_uint8_t apply_legacy_finish_comp = 1;

    if (ctx->measure_par.measure_stage != 2)
    {
        final_tx_set = (os_uint16_t)(final_tx_set + LD_adj_value);
    }

#if MEAS_USE_SYNC_TOF_ALGO
    if (ctx->measure_par.measure_stage == 2 && ctx->actual_seg_count > 0)
    {
        final_seg_idx = (os_uint8_t)(ctx->actual_seg_count - 1);
        if (final_seg_idx < MEAS_MAX_SEG && s_meas_fpga_last_vbr_valid)
        {
            final_apd_v = s_meas_fpga_last_apd_v;
            final_ld_v = s_meas_fpga_last_ld_v;
        }
    }
#endif

    /* 恢复默认工作点 */
    APD_Vol_contr(MEAS_BIAS_APD(1, ctx->meas_cfgpar->APD_Pwm[1]));   /* APD 电压恢复 */
    time_count = 0;                                /* 清零时间计数 */
    DAC_Voltage_OutPut(MEAS_BIAS_LD(0, ctx->meas_cfgpar->LD_Pwm[0]) + LD_adj_value); /* LD DAC 恢复 */

    /* 校准模式（seg=1）：保存校准参数 */
    if(ctx->seg == 1)
    {
        ctx->temp_cal_data = freq_raw - ctx->meas_cfgpar->Cal_Freq;
        /* ctx->ld_cal_data = ctx->measure_par.buff[1] - ctx->meas_cfgpar->LD_Cal;  LD_Cal 字段不存在，已移除 */
        ctx->frequence_cal = ctx->temp_cal_data;
        if(ctx->frequence_cal <= 1000)
            ctx->frequence_cal = 1000;
        else if(ctx->frequence_cal > 15000)
            ctx->frequence_cal = 15000;
        /* measure_result_cal removed: calibration no longer used */
        ctx->results.Cal_dist = ctx->results.Uncal_dist;
        if(ctx->results.Cal_dist < 100)
            ctx->results.Cal_dist = 0;
        /* LD_Calibration_Save(ctx->ld_cal_data);  函数不存在，已移除 */
        /* ctx->meas_cfgpar->LD_Cal = ctx->ld_cal_data;  字段不存在，已移除 */
        ctx->meas_cfgpar->Cal_Freq = ctx->temp_cal_data;
    }
    /* 共享算法结果：Cal_dist 已经是 i2_tof_algo_core 的 stage-aware 补偿输出 */
    else if(ctx->algo_result_valid)
    {
        apply_legacy_finish_comp = 0;
    }
    /* 正常模式（seg=0）：应用校准 + 越界保护 */
    else
    {
        ctx->temp_cal_data = freq_raw - ctx->meas_cfgpar->Cal_Freq;
        ctx->frequence_cal = ctx->temp_cal_data;
        if(ctx->frequence_cal <= 1000)
            ctx->frequence_cal = 1000;
        else if(ctx->frequence_cal > 15000)
            ctx->frequence_cal = 15000;
        /* measure_result_cal removed: calibration no longer used */
        ctx->results.Cal_dist = ctx->results.Uncal_dist;
        if(ctx->results.Cal_dist <= 20)
            ctx->results.Cal_dist = 0;              /* 近距越界清零 */
    }

    I2_Bias_UpdateByTemp();
#if I2_BIAS_LEGACY_FINISH_DIST_COMP
    if(apply_legacy_finish_comp)
    {
        /* 温度/APD 补偿 */
        if(I2_Bias_GetTempX10() > 400)
            ctx->results.Cal_dist -= 3.0f;
        if(final_apd_v < 135)
            ctx->results.Cal_dist -= 4.0f;
        if(ctx->stage <= 1 && ctx->max_value > 195 * ctx->add_num_wave)
            ctx->results.Cal_dist += 3.0f;
    }
#else
    (void)apply_legacy_finish_comp;
#endif
    if(ctx->results.Cal_dist > 0)
        ctx->results.Cal_dist = ctx->results.Cal_dist;
    if((ctx->results.Cal_dist < MINI_DIST) || (ctx->results.Cal_dist > MAX_DIST))
    {
        if (ctx->results.Cal_dist != 0)
        {
            ctx->stop_reason = MEAS_STOP_REASON_RANGE_LIMIT;
        }
        ctx->results.Cal_dist = 0;
    }
    final_peak_height = meas_peak_height_norm100(ctx->debug_peak_val,
                                                 ctx->noise_max,
                                                 ctx->add_num_wave);
    ctx->measure_acq_tab.dist  = ctx->results.Cal_dist;
    ctx->measure_acq_tab.front = (ctx->debug_front_x10 != 0)
                                 ? ctx->debug_front_x10
                                 : (os_uint16_t)(ctx->peak_point * 10);
    ctx->measure_acq_tab.stage = ctx->measure_par.measure_stage;
    ctx->measure_acq_tab.width = ctx->pulse_width;
    ctx->measure_acq_tab.thr   = ctx->results.Uncal_dist;
    ctx->measure_acq_tab.dbg_ver = 2;
    ctx->measure_acq_tab.stop_reason = ctx->stop_reason;
    ctx->measure_acq_tab.actual_seg_count = ctx->actual_seg_count;
    ctx->measure_acq_tab.reserved = meas_is_validation_mode() ? MEAS_DEBUG_FLAG_VALIDATE : 0;
    ctx->measure_acq_tab.drift = ctx->debug_drift;
    ctx->measure_acq_tab.anchor_pos = ctx->debug_anchor_pos;
    ctx->measure_acq_tab.peak_pos = ctx->debug_peak_pos;
    ctx->measure_acq_tab.peak_val = final_peak_height;
    ctx->measure_acq_tab.noise_max = ctx->noise_max;
    ctx->measure_acq_tab.freq_raw = freq_raw;
    ctx->measure_acq_tab.add_num_wave = ctx->add_num_wave;
    ctx->measure_acq_tab.apd_vol = final_apd_v;
    ctx->measure_acq_tab.ld_vol = final_ld_v;
    ctx->measure_acq_tab.mcu_temp_x10 = I2_Bias_GetTempX10();
    ctx->measure_acq_tab.front_dist = ctx->debug_front_dist;
    ctx->measure_acq_tab.peak_x10 = (ctx->debug_peak_x10 != 0)
                                    ? ctx->debug_peak_x10
                                    : (os_uint16_t)(ctx->peak_point * 10);
    ctx->measure_acq_tab.peak_dist = ctx->debug_peak_dist;
    if (ctx->measure_par.get_num > MEAS_STREAM_META_WORDS)
    {
        ctx->measure_acq_tab.d_len = (os_uint16_t)(ctx->measure_par.get_num - MEAS_STREAM_META_WORDS);
        ctx->measure_acq_tab.d_src = ctx->measure_par.buff + MEAS_STREAM_META_WORDS;
    }
    else
    {
        ctx->measure_acq_tab.d_len = ctx->measure_par.get_num;
        ctx->measure_acq_tab.d_src = ctx->measure_par.buff;
    }
    ctx->results.Freq = freq_raw;
    MEAS_LEGACY_TRACE("[LEGACY] measure_final cal=%u uncal=%u out_stage=%u internal_stage=%u max_idx=%u max_val=%u stop=%u freq=%u add=%u width=%u front=%u raw0=%u raw1=%u\r\n",
                      ctx->results.Cal_dist,
                      ctx->results.Uncal_dist,
                      ctx->measure_acq_tab.stage,
                      ctx->measure_par.measure_stage,
                      ctx->max_index,
                      ctx->max_value,
                      ctx->measure_acq_tab.stop_reason,
                      ctx->measure_acq_tab.freq_raw,
                      ctx->measure_acq_tab.add_num_wave,
                      ctx->measure_acq_tab.width,
                      ctx->measure_acq_tab.front,
                      ctx->measure_par.buff[0],
                      ctx->measure_par.buff[1]);
    MEAS_SYNC_TRACE("[SYNC] measure_final cal=%u uncal=%u stage=%u stop=%u segs=%u drift=%u peak=%u val=%u noise=%u freq=%u add=%u width=%u front=%u rx_set=%u tx_set=%u apd_v=%u ld_v=%u v_seg=%u reserved=%u\r\n",
                    ctx->results.Cal_dist,
                    ctx->results.Uncal_dist,
                    ctx->measure_acq_tab.stage,
                    ctx->measure_acq_tab.stop_reason,
                    ctx->measure_acq_tab.actual_seg_count,
                    ctx->measure_acq_tab.drift,
                    ctx->measure_acq_tab.peak_pos,
                    ctx->measure_acq_tab.peak_val,
                    ctx->measure_acq_tab.noise_max,
                    ctx->measure_acq_tab.freq_raw,
                    ctx->measure_acq_tab.add_num_wave,
                    ctx->measure_acq_tab.width,
                    ctx->measure_acq_tab.front,
                    final_rx_set,
                    final_tx_set,
                    final_apd_v,
                    final_ld_v,
                    final_seg_idx,
                    ctx->measure_acq_tab.reserved);
#if __TESTCFG_DATA_ACQ_EN__
#include "Serial_Measure.h"
    if(Serial_com_pro.dist_measurement_mode == 2)
    {
        if (Serial_com_pro.dist_measurement_force100 != 0)
        {
            Measure_data_transmit_weiying(&ctx->measure_acq_tab);
        }
        else
        {
            Measure_data_transmit_Protocol(&ctx->measure_acq_tab);
        }
    }
    if(Serial_com_pro.dist_measurement_mode == 3)
    {
        Measure_data_transmit_weiying(&ctx->measure_acq_tab);
    }
    if((Serial_com_pro.dist_measurement_mode == 1) &&
       (Serial_com_pro.dist_measurement_snapshot != 0))
    {
        Measure_data_transmit_weiying(&ctx->measure_acq_tab);
        Serial_com_pro.dist_measurement_snapshot = 0;
    }
#endif
    delay_ms(20);
    MEAS_SYNC_TRACE("[STATE] finish_done uncal=%u cal=%u\r\n",
                    ctx->results.Uncal_dist, ctx->results.Cal_dist);
#if __TESTCFG_DATA_ACQ_EN__
    Serial_com_pro.dist_measurement_force100 = 0;
#endif
}

/* 测距主函数：状态机调度器（50 行骨架） */
_Measur_res measured_distance(os_uint8_t seg)
{
    static meas_ctx_t ctx;         /* 每次 meas_st_init 清零，避免主测距上下文压栈 */
    meas_state_t st;               /* 当前状态 */
    os_uint8_t state_guard = 0;
#if MEAS_TIMING_PACKET_OPEN
    os_uint32_t timing_t0 = get_system_ms();
    os_uint32_t timing_t1;
    os_uint32_t timing_stage_t0;
    os_uint16_t timing_s0_ms = 0;
    os_uint16_t timing_s1_ms = 0;
    os_uint16_t timing_s2_ms = 0;
    os_uint8_t timing_path = 0;
    os_uint8_t timing_trans = 0;
    os_uint8_t timing_emit = 0;
    os_uint8_t timing_store_only = 0;
#endif

    meas_st_init(seg, &ctx);       /* 初始化上下文 */
#if MEAS_TIMING_PACKET_OPEN && __TESTCFG_DATA_ACQ_EN__
    timing_store_only = ((Serial_com_pro.dist_measurement_mode == 1) &&
                         (Serial_com_pro.dist_measurement_snapshot == 0) &&
                         (Serial_com_pro.distance_measurement != 0)) ? 1 : 0;
    timing_emit = ((Serial_com_pro.dist_measurement_mode == 2) ||
                   (Serial_com_pro.dist_measurement_mode == 3) ||
                   (Serial_com_pro.dist_measurement_snapshot != 0) ||
                   (Serial_com_pro.distance_measurement != 0)) ? 1 : 0;
#endif
    st = MEAS_ST_DISPATCH;         /* 从分发状态开始 */

    /* 状态机主循环：直到 DONE 状态退出 */
    while (st != MEAS_ST_DONE)
    {
        state_guard++;
        if (state_guard > MEAS_STATE_GUARD_MAX)
        {
            ctx.stop_reason = MEAS_STOP_REASON_STATE_GUARD;
            ctx.results.Uncal_dist = 0;
            ctx.results.Cal_dist = 0;
            MEAS_SYNC_TRACE("[STATE] guard_break st=%d stage=%u guard=%u\r\n",
                            (int)st,
                            ctx.stage,
                            state_guard);
            st = MEAS_ST_FINISH;
        }
        MEAS_SYNC_TRACE("[STATE] enter st=%d stage=%u\r\n", (int)st, ctx.stage);
        switch (st)
        {
        case MEAS_ST_DISPATCH:                 /* 分发：判断走哪个分支 */
            st = meas_st_dispatch(&ctx);
            break;
        case MEAS_ST_FORCE_STAGE2:             /* 强制 stage2：测试协议 */
#if MEAS_TIMING_PACKET_OPEN
            timing_path |= 0x04;
            timing_trans |= 0x20;
            timing_stage_t0 = get_system_ms();
#endif
            meas_st_force_stage2(&ctx);
#if MEAS_TIMING_PACKET_OPEN
            timing_s2_ms += (os_uint16_t)(get_system_ms() - timing_stage_t0);
#endif
            st = MEAS_ST_FINISH;
            break;
        case MEAS_ST_LEGACY_FORCE:             /* 旧版强制 stage2 */
            meas_st_legacy_force(&ctx);
            st = MEAS_ST_STAGE2_RUN;
            break;
        case MEAS_ST_MODE3_SCAN:               /* mode3 扫描：纯调试采集 */
            st = meas_st_mode3_scan(&ctx);
            break;
        case MEAS_ST_STAGE0_RUN:               /* stage0 运行：首轮轻量探测 */
#if MEAS_TIMING_PACKET_OPEN
            timing_path |= 0x01;
            timing_stage_t0 = get_system_ms();
#endif
            meas_st_stage0_run(&ctx);
#if MEAS_TIMING_PACKET_OPEN
            timing_s0_ms += (os_uint16_t)(get_system_ms() - timing_stage_t0);
#endif
            st = MEAS_ST_STAGE0_DECIDE;
            break;
        case MEAS_ST_STAGE0_DECIDE:            /* stage0 决策：判断是否升级 */
            st = meas_st_stage0_decide(&ctx);
#if MEAS_TIMING_PACKET_OPEN
            if (st == MEAS_ST_STAGE1_RUN)
                timing_trans |= 0x01;
            else if (st == MEAS_ST_STAGE2_RUN)
                timing_trans |= 0x02;
            else if (st == MEAS_ST_FINISH)
                timing_trans |= 0x08;
#endif
            break;
        case MEAS_ST_STAGE1_RUN:               /* stage1 运行：中距离复测 */
#if MEAS_TIMING_PACKET_OPEN
            timing_path |= 0x02;
            timing_stage_t0 = get_system_ms();
#endif
            meas_st_stage1_run(&ctx);
#if MEAS_TIMING_PACKET_OPEN
            timing_s1_ms += (os_uint16_t)(get_system_ms() - timing_stage_t0);
#endif
            st = (meas_is_force_stage_request(1) || (ctx.results.Uncal_dist > 0)) ? MEAS_ST_FINISH : MEAS_ST_STAGE2_RUN;
#if MEAS_TIMING_PACKET_OPEN
            if (st == MEAS_ST_STAGE2_RUN)
                timing_trans |= 0x04;
            else
                timing_trans |= 0x10;
#endif
            break;
        case MEAS_ST_STAGE2_RUN:               /* stage2 运行：pipeline 边采边算 */
#if MEAS_TIMING_PACKET_OPEN
            timing_path |= 0x04;
            timing_stage_t0 = get_system_ms();
#endif
            meas_st_stage2_run(&ctx);
#if MEAS_TIMING_PACKET_OPEN
            timing_s2_ms += (os_uint16_t)(get_system_ms() - timing_stage_t0);
#endif
            st = MEAS_ST_FINISH;
            break;
        case MEAS_ST_FINISH:                   /* 收尾：APD/DAC 恢复 + 校准 */
            meas_st_finish(&ctx);
            st = MEAS_ST_DONE;
            break;
        default:                               /* 异常状态：直接退出 */
            MEAS_SYNC_TRACE("[STATE] default_branch_unexpected st=%d\r\n", (int)st);
            st = MEAS_ST_DONE;
            break;
        }
    }

#if MEAS_TIMING_PACKET_OPEN && __TESTCFG_DATA_ACQ_EN__
    timing_t1 = get_system_ms();
    if (timing_emit)
    {
        if (timing_store_only)
        {
            meas_timing_store_pending(timing_path,
                                      timing_trans,
                                      ctx.measure_par.measure_stage,
                                      ctx.stop_reason,
                                      ctx.actual_seg_count,
                                      (os_uint16_t)(timing_t1 - timing_t0),
                                      timing_s0_ms,
                                      timing_s1_ms,
                                      timing_s2_ms,
                                      ctx.results.Freq,
                                      ctx.add_num_wave);
        }
        else
        {
            Measure_timing_transmit_weiying(timing_path,
                                            timing_trans,
                                            ctx.measure_par.measure_stage,
                                            ctx.stop_reason,
                                            ctx.actual_seg_count,
                                            (os_uint16_t)(timing_t1 - timing_t0),
                                            timing_s0_ms,
                                            timing_s1_ms,
                                            timing_s2_ms,
                                            ctx.results.Freq,
                                            ctx.add_num_wave);
        }
    }
#endif
    return ctx.results;            /* 返回测量结果 */
}

#endif /* end of USING_FPGA_F */
