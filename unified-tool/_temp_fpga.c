#include "FPGA.h"
#include "I2_Debug_Switch.h"
#if I2_ENABLE_PRINTF_LOG
#include <stdio.h>
#endif
#include "perf_counter.h"

#ifdef USING_FPGA

#define __FPGA_SPI_BUS_MODE__ 0 //FPGA SPI����ģʽ //Э��: 0- �Ĵ���ģʽ(spi��չ�ӿ�); 1- ͨ��ģʽ(��׼spi�ӿ�)

#define FPGA_SPI_DEVICE_NAME FPGA_BUS_NAME  /* FPGA �豸���� */
static os_device_t *spi_dev_fpga = OS_NULL; /* FPGA �豸��� */
static FPGA_stream_snapshot_timing_t s_fpga_stream_timing;

#if I2_ENABLE_PRINTF_LOG
extern volatile os_uint8_t g_debug_log_on;
#define FPGA_LOG(...) do { if (g_debug_log_on) { printf(__VA_ARGS__); } } while (0)
#else
#define FPGA_LOG(...) ((void)0)
#endif

#if __FPGA_SPI_BUS_MODE__
#define FPGA_SPI_NSS_LOW  os_device_control(spi_dev_fpga, OS_SPI_NSS_LOW,  OS_NULL)
#define FPGA_SPI_NSS_HIGH os_device_control(spi_dev_fpga, OS_SPI_NSS_HIGH, OS_NULL)
#else
#define FPGA_SPI_NSS_LOW  os_spi_control_reg(FPGA_SPI_DEVICE_NAME, OS_SPI_NSS_LOW,  OS_NULL)
#define FPGA_SPI_NSS_HIGH os_spi_control_reg(FPGA_SPI_DEVICE_NAME, OS_SPI_NSS_HIGH, OS_NULL)
#endif

#ifndef FPGA_READ_TRACE_OPEN
#define FPGA_READ_TRACE_OPEN I2_FPGA_READ_TRACE_OPEN
#endif

/* Set to 0 to restore the old blocking wait behavior. */
#ifndef FPGA_READ_WAIT_TIMEOUT_MS
#define FPGA_READ_WAIT_TIMEOUT_MS I2_FPGA_READ_WAIT_TIMEOUT_MS
#endif

#ifndef FPGA_READ_WAIT_GUARD_LOOPS
#define FPGA_READ_WAIT_GUARD_LOOPS 3000000UL
#endif

/* 之前这里是 do{}while(0) 硬空跑, 导致 I2_FPGA_READ_TRACE_OPEN 完全失效.
 * 现在按 FPGA_READ_TRACE_OPEN 真分支, 让上层调试开关能实际打印日志. */
#if FPGA_READ_TRACE_OPEN
#define FPGA_READ_TRACE(...) FPGA_LOG(__VA_ARGS__)
#else
#define FPGA_READ_TRACE(...) do { } while (0)
#endif

#ifndef FPGA_STREAM_FAST_PATH
#define FPGA_STREAM_FAST_PATH I2_FPGA_STREAM_FAST_PATH
#endif

#ifndef FPGA_STREAM_TIMING_TRACE_OPEN
#define FPGA_STREAM_TIMING_TRACE_OPEN 0
#endif

/* 默认跟随 FPGA_READ_TRACE_OPEN, 便于一键打开 stream snapshot 字节级诊断. */
#ifndef FPGA_STREAM_DETAIL_TRACE_OPEN
#define FPGA_STREAM_DETAIL_TRACE_OPEN FPGA_READ_TRACE_OPEN
#endif

static os_uint8_t FPGA_is_trace_cmd(os_uint8_t byte)
{
#if FPGA_STREAM_FAST_PATH
    return ((byte == 0x55) || (byte == 0x58) || (byte == 0xF1));
#else
    return ((byte == 0x55) || (byte == 0x56) || (byte == 0x57) || (byte == 0x58) || (byte == 0xF1));
#endif
}

static os_uint8_t FPGA_wait_int1_high(const char *tag, os_uint16_t index)
{
#if FPGA_READ_WAIT_TIMEOUT_MS > 0
    int32_t start_ms = get_system_ms();
    os_uint32_t guard = 0;
    while(os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN) == 0)
    {
        int32_t now_ms = get_system_ms();
        guard++;
        if (((now_ms - start_ms) >= FPGA_READ_WAIT_TIMEOUT_MS) ||
            (guard >= FPGA_READ_WAIT_GUARD_LOOPS))
        {
            FPGA_READ_TRACE("[FPGA] wait_timeout tag=%s idx=%u ms=%d guard=%u int1=%u\r\n",
                            tag,
                            index,
                            (long)(now_ms - start_ms),
                            (unsigned long)guard,
                            os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
            return 0;
        }
    }
    return 1;
#else
    while(os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN) == 0);
    return 1;
#endif
}

/**
 *  �� �� �� : FPGA���ó�ʼ��
 *  ��    �� : ��
 *  �� �� ֵ : ��
 */
void FPGA_Configuration(void)
{
    spi_dev_fpga = os_device_find(FPGA_SPI_DEVICE_NAME);
    
    #if (!__FPGA_SPI_BUS_MODE__)
    spi_dev_fpga = spi_dev_fpga; //��������ʹ�üĴ���ģʽʱ���ֵĴ˱���δ��ʹ�õľ���
    #endif
    
    os_pin_mode(FPGA_HV_PIN,   OS_PIN_MODE_INPUT_OD,      OS_PIN_MODE_SPEED_50MHZ);
    os_pin_mode(FPGA_RES_PIN,  OS_PIN_MODE_OUTPUT_PULLUP, OS_PIN_MODE_SPEED_50MHZ);
    os_pin_mode(FPGA_INT1_PIN, OS_PIN_MODE_INPUT_PULLUP,  OS_PIN_MODE_SPEED_50MHZ);
    os_pin_mode(FPGA_INT2_PIN, OS_PIN_MODE_OUTPUT_PULLUP, OS_PIN_MODE_SPEED_50MHZ);
    
    os_pin_write_reg(FPGA_HV_PIN,   OS_PIN_HIGH);
    os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_LOW);
    
    FPGA_Hal_reset();
}
DEV_INIT_CALL(FPGA_Configuration);

/**
 *  �� �� �� : ����byte
 *  ��    �� : (in) byte ���͵��ֽ�
 *  �� �� ֵ : ��
 */
void FPGA_send_byte(os_uint8_t byte)
{
    os_uint8_t trace_cmd = FPGA_is_trace_cmd(byte);
    if (trace_cmd)
    {
        FPGA_READ_TRACE("[FPGA] send_enter byte=0x%02x int1=%u int2=%u\r\n",
                        byte,
                        os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN),
                        os_pin_read_reg(FPGA_INT2_PIN, OS_PIN_READ_IN));
    }
    FPGA_SPI_NSS_LOW;
    if (trace_cmd)
    {
        FPGA_READ_TRACE("[FPGA] send_nss_low byte=0x%02x\r\n", byte);
    }
    __nop();
    
    #if __FPGA_SPI_BUS_MODE__
    os_device_write(spi_dev_fpga, OS_NULL, (const void *)&byte, 1);
    #else
    os_spi_write_reg(FPGA_SPI_DEVICE_NAME, byte);
    #endif
    if (trace_cmd)
    {
        FPGA_READ_TRACE("[FPGA] send_spi_done byte=0x%02x int1=%u\r\n",
                        byte,
                        os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
    }
    
    __nop();
    FPGA_SPI_NSS_HIGH;
    if (trace_cmd)
    {
        FPGA_READ_TRACE("[FPGA] send_nss_high byte=0x%02x int1=%u\r\n",
                        byte,
                        os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
    }
}

/**
 *  �� �� �� : ����byte
 *  ��    �� : (in) byte ���͵��ֽ�
 *  �� �� ֵ : ���յ��ֽ�
 */
os_uint8_t FPGA_read_byte(os_uint8_t byte)
{
    os_uint8_t recv;
    
    FPGA_SPI_NSS_LOW;
    __nop();
    
    #if __FPGA_SPI_BUS_MODE__
    os_device_read(spi_dev_fpga, byte, (void *)&recv, 1);
    #else
    recv = os_spi_read_reg(FPGA_SPI_DEVICE_NAME, byte);
    #endif
    
    __nop();
    FPGA_SPI_NSS_HIGH;
    
    return recv;
}

static os_uint8_t FPGA_read_byte_no_cs(os_uint8_t byte)
{
    os_uint8_t recv;

    #if __FPGA_SPI_BUS_MODE__
    os_device_read(spi_dev_fpga, byte, (void *)&recv, 1);
    #else
    recv = os_spi_read_reg(FPGA_SPI_DEVICE_NAME, byte);
    #endif

    return recv;
}

#if !FPGA_STREAM_FAST_PATH
static os_uint16_t FPGA_stream_debug_swap16(os_uint16_t val)
{
    return (os_uint16_t)((val << 8) | (val >> 8));
}

/* 函 数 名 : FPGA_stream_debug_read_words */
/* 描    述 : 发送 0x57 读取 FPGA 调试邮箱，任何采集阶段都可用于读取内部状态。 */
/* 参    数 : diag 保存 8 个 16 位调试字，低字节先读，高字节后读。 */
/* 返 回 值 : 1 表示读到 0xD1xx 魔数，0 表示当前 bitstream 未按调试协议返回。 */
static os_uint8_t FPGA_stream_debug_read_words(os_uint16_t diag[8])
{
    os_uint8_t di;
    os_uint8_t raw[16];

    /* Step A: 先发 0x57，让 FPGA 发送状态机切到调试邮箱数据源。 */
    FPGA_send_byte(0x57);
    /* Step B: 给 FPGA 若干系统时钟准备首个调试 word，避免首字节抢跑。 */
    delay_us(10);
    /* Step C: 固定读取 16 个字节，便于兼容命令事务吞掉首字节的情况。 */
    for (di = 0; di < 16; di++)
    {
        raw[di] = FPGA_read_byte(0x00);
    }
    /* Step D: 正常路径，调试魔数低字节 0x00、高字节 0xD1 都被 MCU 读到。 */
    if ((raw[0] == 0x00U) && (raw[1] == 0xD1U))
    {
        for (di = 0; di < 8; di++)
        {
            diag[di] = ((os_uint16_t)raw[di * 2U + 1U] << 8) | raw[di * 2U];
        }
    }
    /* Step E: 兼容路径，word0 低字节 0x00 在发送 0x57 命令时已被吐出。 */
    else if (raw[0] == 0xD1U)
    {
        diag[0] = 0xD100U;
        for (di = 1; di < 8; di++)
        {
            diag[di] = ((os_uint16_t)raw[di * 2U] << 8) | raw[di * 2U - 1U];
        }
    }
    /* Step F: 其它格式先按普通低高字节拼接，让后续日志保留原始异常形态。 */
    else
    {
        for (di = 0; di < 8; di++)
        {
            diag[di] = ((os_uint16_t)raw[di * 2U + 1U] << 8) | raw[di * 2U];
        }
    }
    return ((diag[0] & 0xFF00U) == 0xD100U);
}

/* 函 数 名 : FPGA_stream_param_read_words */
/* 描    述 : 发送 0x58 读取 FPGA 参数回显，确认 FPGA 当前参数与 MCU 下发值一致。 */
/* 参    数 : diag 保存 8 个 16 位参数字，word0 应为 0xE258。 */
/* 返 回 值 : 1 表示读到参数回显魔数，0 表示 FPGA 未支持或通信错位。 */
static os_uint8_t FPGA_stream_param_read_words(os_uint16_t diag[8])
{
    os_uint8_t di;
    os_uint8_t raw[16];

    /* Step A: 先发 0x58，让 FPGA 发送状态机切到参数回显数据源。 */
    FPGA_send_byte(0x58);
    /* Step B: 给 FPGA 准备首个参数 word，避免首字节抢跑。 */
    delay_us(10);
    /* Step C: 固定读取 16 个字节，便于处理首字节被命令事务消耗的情况。 */
    for (di = 0; di < 16; di++)
    {
        raw[di] = FPGA_read_byte(0x00);
    }
    /* Step D: 正常路径，低字节在前，高字节在后。 */
    if ((raw[0] == 0x58U) && (raw[1] == 0xE2U))
    {
        for (di = 0; di < 8; di++)
        {
            diag[di] = ((os_uint16_t)raw[di * 2U + 1U] << 8) | raw[di * 2U];
        }
    }
    /* Step E: 兼容路径，word0 低字节在发送 0x58 命令时已被 FPGA 吐出并被 MCU 忽略。 */
    else if (raw[0] == 0xE2U)
    {
        diag[0] = 0xE258U;
        for (di = 1; di < 8; di++)
        {
            diag[di] = ((os_uint16_t)raw[di * 2U] << 8) | raw[di * 2U - 1U];
        }
    }
    /* Step F: 其它格式先按普通低高字节拼接，保留日志用于定位。 */
    else
    {
        for (di = 0; di < 8; di++)
        {
            diag[di] = ((os_uint16_t)raw[di * 2U + 1U] << 8) | raw[di * 2U];
        }
    }
    return (diag[0] == 0xE258U);
}

/* 函 数 名 : FPGA_stream_param_verify */
/* 描    述 : 校验 FPGA 回显的 stream 关键参数，参数不一致时禁止启动采集。 */
/* 参    数 : total_acc 累加上限，seg_acc 每段累加，seg_count 段数，send_words 快照长度。 */
/* 返 回 值 : 1 表示参数闭环通过，0 表示参数不一致或 FPGA 未响应。 */
os_uint8_t FPGA_stream_param_verify(os_uint16_t total_acc,
                                    os_uint16_t seg_acc,
                                    os_uint16_t seg_count,
                                    os_uint16_t send_words)
{
    os_uint16_t diag[8] = {0};
    os_uint8_t ok;

    /* Step A: 读取 FPGA 当前持有的 stream 参数快照。 */
    ok = FPGA_stream_param_read_words(diag);
    FPGA_READ_TRACE("[FPGA_PARAM] magic=0x%04x A4=%u B0=%u B1=%u B2=%u B3=%u B4=%u meta=0x%04x ok=%u\r\n",
                    diag[0], diag[1], diag[2], diag[3],
                    diag[4], diag[5], diag[6], diag[7], ok);
    /* Step B: 逐项比较 MCU 期望值和 FPGA 回显值，保证双方协议闭环。 */
    if (!ok)
    {
        return 0;
    }
    if ((diag[1] != total_acc) || (diag[2] != total_acc) ||
        (diag[3] != 1U) || (diag[4] != seg_acc) ||
        (diag[5] != seg_count) || (diag[6] != send_words))
    {
        FPGA_READ_TRACE("[FPGA_PARAM] mismatch exp_A4=%u exp_B0=%u exp_B1=1 exp_B2=%u exp_B3=%u exp_B4=%u\r\n",
                        total_acc, total_acc, seg_acc, seg_count, send_words);
        return 0;
    }
    return 1;
}

/* 函 数 名 : FPGA_stream_debug_snapshot_ready */
/* 描    述 : 从调试 word4 中解析 snapshot_ready，区分“快照就绪”和“调试消息”。 */
/* 参    数 : diag 为 FPGA_stream_debug_read_words 读取到的 8 个调试 word。 */
/* 返 回 值 : 1 表示 MCU 可以继续发 0x56 读取 snapshot，0 表示只是一条调试消息。 */
static os_uint8_t FPGA_stream_debug_snapshot_ready(const os_uint16_t diag[8])
{
    /* word4 bit11 = snapshot_ready，对应 FPGA data_collect 的 ping/pong ready 合并值。 */
    return ((diag[4] & 0x0800U) != 0U);
}

/* 函 数 名 : FPGA_stream_debug_trace */
/* 描    述 : 打印 FPGA 调试邮箱内容，定位 start/laser/freq/data_collect/copy/ready。 */
/* 参    数 : tag 标识读取场景，diag 为 8 个调试 word。 */
/* 返 回 值 : 无。 */
static void FPGA_stream_debug_trace(const char *tag, const os_uint16_t diag[8])
{
    os_uint8_t ready = FPGA_stream_debug_snapshot_ready(diag);
    FPGA_READ_TRACE("[FPGA_ST] %s copy_acc=%u dcmark=0x%04x flags=0x%04x fcyc=%u seg=%u/%u acc8=%u reason=%u ready=%u\r\n",
                    tag,
                    diag[1],
                    diag[3],
                    diag[4],
                    diag[5],
                    (diag[6] >> 12) & 0x000FU,
                    (diag[6] >> 8) & 0x000FU,
                    diag[6] & 0x00FFU,
                    (diag[7] >> 12) & 0x000FU,
                    ready);
    FPGA_READ_TRACE("[FPGA] stream_debug_%s w0=0x%04x w1=0x%04x w2=0x%04x w3=0x%04x w4=0x%04x w5=0x%04x w6=0x%04x w7=0x%04x\r\n",
                    tag,
                    diag[0], diag[1], diag[2], diag[3],
                    diag[4], diag[5], diag[6], diag[7]);
    if ((diag[0] & 0xFF00U) == 0xD100U)
    {
        /* word2/3/5 为本轮 FPGA gate 诊断专用，保留短日志以降低 printf 栈压力。 */
        FPGA_READ_TRACE("[FPGA_DBG] tag=%s reason=%u dc=%u/%u add=%u lcnt=%u a7=%u dcmark=0x%04x flags=0x%04x fcyc=%u seg=%u/%u acc8=%u top=0x%04x ready=%u\r\n",
                        tag,
                        (diag[7] >> 12) & 0x000FU,
                        (diag[0] >> 4) & 0x000FU,
                        diag[0] & 0x000FU,
                        diag[1],
                        (diag[2] >> 8) & 0x00FFU,
                        diag[2] & 0x00FFU,
                        diag[3],
                        diag[4],
                        diag[5],
                        (diag[6] >> 12) & 0x000FU,
                        (diag[6] >> 8) & 0x000FU,
                        diag[6] & 0x00FFU,
                        diag[7],
                        ready);
    }
}
#endif

void FPGA_stream_snapshot_timing_reset(void)
{
    s_fpga_stream_timing.calls = 0;
    s_fpga_stream_timing.last_freq = 0;
    s_fpga_stream_timing.last_acc = 0;
    s_fpga_stream_timing.wait_ms = 0;
    s_fpga_stream_timing.dbg57_ms = 0;
    s_fpga_stream_timing.cmd56_ms = 0;
    s_fpga_stream_timing.read56_ms = 0;
    s_fpga_stream_timing.total_ms = 0;
}

void FPGA_stream_snapshot_timing_get(FPGA_stream_snapshot_timing_t *timing)
{
    if (timing != OS_NULL)
    {
        *timing = s_fpga_stream_timing;
    }
}

/**
 *  �� �� �� : FPGAӲ������
 *  ��    �� : ��
 *  �� �� ֵ : ��
 */
void FPGA_Hal_reset(void)
{
    FPGA_READ_TRACE("[FPGA] reset_enter int1=%u\r\n",
                    os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
    os_pin_write_reg(FPGA_RES_PIN, OS_PIN_LOW);
    delay_us(20);
    FPGA_READ_TRACE("[FPGA] reset_low int1=%u\r\n",
                    os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
    os_pin_write_reg(FPGA_RES_PIN, OS_PIN_HIGH);
    delay_us(20);
    FPGA_READ_TRACE("[FPGA] reset_high int1=%u\r\n",
                    os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
}


os_uint16_t FPGA_data_get(os_uint16_t *fpga_data_buf, os_uint16_t len)
{

    os_uint16_t i,stage = 0;
    os_uint16_t fpga_data_sum, fpga_data_8b, fpga_data_16b;
	
    FPGA_READ_TRACE("[FPGA] data_get_begin len=%u\r\n", len);
    FPGA_send_byte(0x55);
    FPGA_READ_TRACE("[FPGA] data_get_cmd_sent int1=%u\r\n",
                    os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
    if (!FPGA_wait_int1_high("data_get", 0))
    {
        FPGA_Hal_reset();
        return stage;
    }
    for(i=0; i<len; i++)
    {
        fpga_data_8b  = (os_uint16_t)FPGA_read_byte(0x00);
        fpga_data_16b = (os_uint16_t)FPGA_read_byte(0x00);
        fpga_data_sum = (fpga_data_16b << 8) + fpga_data_8b;
        fpga_data_buf[i] = fpga_data_sum;

    }
		//FPGA_send_byte(0x64); 
    os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_HIGH); 
    os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_LOW);

    FPGA_Hal_reset();
    FPGA_READ_TRACE("[FPGA] data_get_done len=%u raw0=%u raw1=%u\r\n",
                    len,
                    fpga_data_buf[0],
                    (len > 1) ? fpga_data_buf[1] : 0);
	
	return stage;
}

/* ----------------------------------------------------------------------------
 * Pipeline overlap version: run callback during wait_int1 idle gap.
 *   send 0x55 -> cb(arg) -> wait_int1 -> read 1200 word -> reset
 * cb == NULL falls back to plain FPGA_data_get behavior (1st seg).
 * --------------------------------------------------------------------------*/
os_uint16_t FPGA_data_get_cb(os_uint16_t *fpga_data_buf, os_uint16_t len,
                             void (*pre_wait_cb)(void *), void *cb_arg)
{
    os_uint16_t i, stage = 0;
    os_uint16_t fpga_data_sum, fpga_data_8b, fpga_data_16b;
    os_uint8_t head_bytes[8] = {0};

    FPGA_READ_TRACE("[FPGA] data_get_cb_begin len=%u cb=%u\r\n", len, (pre_wait_cb != 0));
    FPGA_send_byte(0x55);
    FPGA_READ_TRACE("[FPGA] data_get_cb_cmd_sent int1=%u\r\n",
                    os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
    if (pre_wait_cb)
    {
        FPGA_READ_TRACE("[FPGA] data_get_cb_pre_cb int1=%u\r\n",
                        os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
        pre_wait_cb(cb_arg);
        FPGA_READ_TRACE("[FPGA] data_get_cb_post_cb int1=%u\r\n",
                        os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
    }
    if (!FPGA_wait_int1_high("data_get_cb", 0))
    {
        FPGA_Hal_reset();
        return stage;
    }
    for (i = 0; i < len; i++)
    {
        fpga_data_8b  = (os_uint16_t)FPGA_read_byte(0x00);
        fpga_data_16b = (os_uint16_t)FPGA_read_byte(0x00);
        fpga_data_sum = (fpga_data_16b << 8) + fpga_data_8b;
        if (i < 4)
        {
            head_bytes[i * 2] = (os_uint8_t)fpga_data_8b;
            head_bytes[i * 2 + 1] = (os_uint8_t)fpga_data_16b;
        }
        fpga_data_buf[i] = fpga_data_sum;
    }
    os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_HIGH);
    os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_LOW);
    FPGA_Hal_reset();
    FPGA_READ_TRACE("[FPGA] data_get_cb_done len=%u raw0=%u raw1=%u\r\n",
                    len, fpga_data_buf[0],
                    (len > 1) ? fpga_data_buf[1] : 0);
    FPGA_READ_TRACE("[FPGA] data_get_cb_head %02x %02x %02x %02x %02x %02x %02x %02x\r\n",
                    head_bytes[0], head_bytes[1], head_bytes[2], head_bytes[3],
                    head_bytes[4], head_bytes[5], head_bytes[6], head_bytes[7]);
    return stage;
}

os_uint16_t FPGA_data_get_acc_cb(os_uint16_t *fpga_data_buf, os_uint16_t len,
                                 void (*pre_wait_cb)(void *), void *cb_arg)
{
    os_uint16_t i, stage = 0;
    os_uint16_t fpga_data_sum, fpga_data_8b, fpga_data_16b;
    os_uint8_t head_bytes[8] = {0};

    FPGA_READ_TRACE("[FPGA] data_get_acc_cb_begin len=%u cb=%u\r\n", len, (pre_wait_cb != 0));
    FPGA_send_byte(0x55);
    FPGA_READ_TRACE("[FPGA] data_get_acc_cb_cmd_sent int1=%u\r\n",
                    os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
    if (pre_wait_cb)
    {
        FPGA_READ_TRACE("[FPGA] data_get_acc_cb_pre_cb int1=%u\r\n",
                        os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
        pre_wait_cb(cb_arg);
        FPGA_READ_TRACE("[FPGA] data_get_acc_cb_post_cb int1=%u\r\n",
                        os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
    }
    if (!FPGA_wait_int1_high("data_get_acc_cb", 0))
    {
        FPGA_Hal_reset();
        return stage;
    }
    for (i = 0; i < len; i++)
    {
        fpga_data_8b  = (os_uint16_t)FPGA_read_byte(0x00);
        fpga_data_16b = (os_uint16_t)FPGA_read_byte(0x00);
        fpga_data_sum = (fpga_data_16b << 8) + fpga_data_8b;
        if (i < 4)
        {
            head_bytes[i * 2] = (os_uint8_t)fpga_data_8b;
            head_bytes[i * 2 + 1] = (os_uint8_t)fpga_data_16b;
        }
        if (i < 1)
            fpga_data_buf[i] = fpga_data_sum;   /* buff[0]=freq: 不累加, 直接覆盖 */
        else
            fpga_data_buf[i] += fpga_data_sum;  /* buff[1]=acc 累计, buff[2..1199]: 波形累加 */
    }
    os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_HIGH);
    os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_LOW);
    FPGA_Hal_reset();
    FPGA_READ_TRACE("[FPGA] data_get_acc_cb_done len=%u raw0=%u raw1=%u\r\n",
                    len, fpga_data_buf[0],
                    (len > 1) ? fpga_data_buf[1] : 0);
    FPGA_READ_TRACE("[FPGA] data_get_acc_cb_head %02x %02x %02x %02x %02x %02x %02x %02x\r\n",
                    head_bytes[0], head_bytes[1], head_bytes[2], head_bytes[3],
                    head_bytes[4], head_bytes[5], head_bytes[6], head_bytes[7]);
    return stage;
}

os_uint16_t FPGA_stream_snapshot_get_cb(os_uint16_t *fpga_data_buf, os_uint16_t len,
                                        void (*pre_wait_cb)(void *), void *cb_arg)
{
    os_uint16_t i, stage = 0;
    os_uint16_t fpga_data_sum, fpga_data_8b, fpga_data_16b;
    os_uint16_t diag[8] = {0};
    os_uint8_t head_bytes[8] = {0};
    int32_t ts_begin = get_system_ms();
    int32_t ts_after_cb;
    int32_t ts_after_wait;
    int32_t ts_after_debug;
    int32_t ts_after_cmd;
    int32_t ts_after_read;

#if FPGA_STREAM_DETAIL_TRACE_OPEN
    FPGA_READ_TRACE("[FPGA] stream_snapshot_begin len=%u cb=%u int1=%u\r\n",
                    len, (pre_wait_cb != 0),
                    os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
#endif
    if (pre_wait_cb)
    {
        pre_wait_cb(cb_arg);
    }
    ts_after_cb = get_system_ms();
    if (!FPGA_wait_int1_high("stream_snapshot", 0))
    {
        /* 诊断：如果 MCU 自身等待超时，仍主动读取一次 FPGA 调试邮箱。 */
        /* 诊断：这条路径用于兜底确认 FPGA 是否没有产生 mailbox 中断。 */
        FPGA_READ_TRACE("[FPGA] stream_timeout_diag_start\r\n");
#if !FPGA_STREAM_FAST_PATH
        (void)FPGA_stream_debug_read_words(diag);
        FPGA_stream_debug_trace("timeout", diag);
#endif
        s_fpga_stream_timing.wait_ms += get_system_ms() - ts_after_cb;
        s_fpga_stream_timing.total_ms += get_system_ms() - ts_begin;
        return stage;
    }
    ts_after_wait = get_system_ms();
#if FPGA_STREAM_FAST_PATH
    ts_after_debug = ts_after_wait;
#else
    /* 诊断：INT1 高后先读取 0x57 mailbox，区分 snapshot_ready 和 FPGA 内部告警。 */
    /* 诊断：只有 mailbox 明确显示 snapshot_ready=1，才继续发送 0x56 读取快照。 */
    if (!FPGA_stream_debug_read_words(diag))
    {
        FPGA_stream_debug_trace("bad_magic", diag);
        s_fpga_stream_timing.wait_ms += ts_after_wait - ts_after_cb;
        s_fpga_stream_timing.dbg57_ms += get_system_ms() - ts_after_wait;
        s_fpga_stream_timing.total_ms += get_system_ms() - ts_begin;
        return stage;
    }
    FPGA_READ_TRACE("[FPGA_ST] int1 copy_acc=%u dcmark=0x%04x flags=0x%04x fcyc=%u seg=%u/%u acc8=%u reason=%u ready=%u\r\n",
                    diag[1],
                    diag[3],
                    diag[4],
                    diag[5],
                    (diag[6] >> 12) & 0x000FU,
                    (diag[6] >> 8) & 0x000FU,
                    diag[6] & 0x00FFU,
                    (diag[7] >> 12) & 0x000FU,
                    FPGA_stream_debug_snapshot_ready(diag));
    if (!FPGA_stream_debug_snapshot_ready(diag))
    {
        FPGA_READ_TRACE("[FPGA] stream_mailbox_no_snapshot reason=%u int1=%u\r\n",
                        (diag[7] >> 12) & 0x000FU,
                        os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
        s_fpga_stream_timing.wait_ms += ts_after_wait - ts_after_cb;
        s_fpga_stream_timing.dbg57_ms += get_system_ms() - ts_after_wait;
        s_fpga_stream_timing.total_ms += get_system_ms() - ts_begin;
        return stage;
    }
    ts_after_debug = get_system_ms();
#endif
    /* 读快照前先发 0x56，通知 FPGA 从已就绪的双缓冲快照区开始吐数 */
    FPGA_send_byte(0x56);
    /* 给 FPGA 发送状态机预装首个 snapshot word，避免首字节抢跑错位 */
    delay_us(10);
#if FPGA_STREAM_DETAIL_TRACE_OPEN
    FPGA_READ_TRACE("[FPGA] stream_snapshot_read_req int1=%u\r\n",
                    os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
#endif
    ts_after_cmd = get_system_ms();
    /* 诊断版: 读完整 snapshot，同时只打印前 8 个 word，确保 FPGA 发送状态机退出。 */
    {
        os_uint16_t diag_n = (len > 8) ? 8 : len;
        os_uint16_t diag_words[8] = {0};
        FPGA_SPI_NSS_LOW;
        __nop();
        for (i = 0; i < len; i++)
        {
            fpga_data_8b  = (os_uint16_t)FPGA_read_byte_no_cs(0x00);
            fpga_data_16b = (os_uint16_t)FPGA_read_byte_no_cs(0x00);
            fpga_data_sum = (fpga_data_16b << 8) + fpga_data_8b;
            if (i < 4)
            {
                head_bytes[i * 2] = (os_uint8_t)fpga_data_8b;
                head_bytes[i * 2 + 1] = (os_uint8_t)fpga_data_16b;
            }
            if (i < diag_n)
            {
                diag_words[i] = fpga_data_sum;
            }
            fpga_data_buf[i] = fpga_data_sum;
        }
        __nop();
        FPGA_SPI_NSS_HIGH;
        ts_after_read = get_system_ms();
#if FPGA_STREAM_TIMING_TRACE_OPEN
        FPGA_READ_TRACE("[FPGA_TIMING] stream_snapshot cb=%d wait=%d dbg57=%d cmd56=%d read56=%d total=%d\r\n",
                        (long)(ts_after_cb - ts_begin),
                        (long)(ts_after_wait - ts_after_cb),
                        (long)(ts_after_debug - ts_after_wait),
                        (long)(ts_after_cmd - ts_after_debug),
                        (long)(ts_after_read - ts_after_cmd),
                        (long)(ts_after_read - ts_begin));
#endif
#if FPGA_STREAM_DETAIL_TRACE_OPEN
        FPGA_READ_TRACE("[FPGA] stream_snapshot_first8 n=%u w0=0x%04x w1=0x%04x w2=0x%04x w3=0x%04x w4=0x%04x w5=0x%04x w6=0x%04x w7=0x%04x\r\n",
                        diag_n,
                        diag_words[0], diag_words[1], diag_words[2], diag_words[3],
                        diag_words[4], diag_words[5], diag_words[6], diag_words[7]);
        FPGA_READ_TRACE("[FPGA] stream_snapshot_bytes b0=%02x b1=%02x b2=%02x b3=%02x b4=%02x b5=%02x b6=%02x b7=%02x\r\n",
                        head_bytes[0], head_bytes[1], head_bytes[2], head_bytes[3],
                        head_bytes[4], head_bytes[5], head_bytes[6], head_bytes[7]);
        FPGA_READ_TRACE("[FPGA] stream_snapshot_align cur0=0x%04x cur1=0x%04x cur2=0x%04x cur3=0x%04x drop1_0=0x%04x drop1_1=0x%04x drop1_2=0x%04x\r\n",
                        (os_uint16_t)(((os_uint16_t)head_bytes[1] << 8) | head_bytes[0]),
                        (os_uint16_t)(((os_uint16_t)head_bytes[3] << 8) | head_bytes[2]),
                        (os_uint16_t)(((os_uint16_t)head_bytes[5] << 8) | head_bytes[4]),
                        (os_uint16_t)(((os_uint16_t)head_bytes[7] << 8) | head_bytes[6]),
                        (os_uint16_t)(((os_uint16_t)head_bytes[2] << 8) | head_bytes[1]),
                        (os_uint16_t)(((os_uint16_t)head_bytes[4] << 8) | head_bytes[3]),
                        (os_uint16_t)(((os_uint16_t)head_bytes[6] << 8) | head_bytes[5]));
#endif
    }
    os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_HIGH);
    os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_LOW);
    s_fpga_stream_timing.calls++;
    s_fpga_stream_timing.last_freq = fpga_data_buf[0];
    s_fpga_stream_timing.last_acc = (len > 1) ? fpga_data_buf[1] : 0;
    s_fpga_stream_timing.wait_ms += ts_after_wait - ts_after_cb;
    s_fpga_stream_timing.dbg57_ms += ts_after_debug - ts_after_wait;
    s_fpga_stream_timing.cmd56_ms += ts_after_cmd - ts_after_debug;
    s_fpga_stream_timing.read56_ms += ts_after_read - ts_after_cmd;
    s_fpga_stream_timing.total_ms += ts_after_read - ts_begin;
#if FPGA_STREAM_DETAIL_TRACE_OPEN
    FPGA_READ_TRACE("[FPGA] stream_snapshot_done len=%u freq=0x%04x/%u acc=0x%04x/%u\r\n",
                    len, fpga_data_buf[0],
                    fpga_data_buf[0],
                    (len > 1) ? fpga_data_buf[1] : 0,
                    (len > 1) ? fpga_data_buf[1] : 0);
#endif
    return 1;
}

/**
 *  函 数 名 : FPGA_data_get_acc  (Step C: 累加模式接收)
 *  描    述 : 同 FPGA_data_get, 但每个 bin 累加进 fpga_data_buf[i] 而非替换.
 *             用于 stage 2 软分段累加: 多次调用此函数, 累加结果驻留同一 buff.
 *             调用方负责: 第 1 次调用前 memset(buf, 0) 或先调 FPGA_data_get 替换.
 *  参    数 : (out) fpga_data_buf 已存累加结果的缓冲区, 函数内 += 新一段
 *           : (in)  len           读取的数据长度 (bin 数)
 *  返 回 值 : stage (FPGA 内部状态字, 与 FPGA_data_get 一致语义)
 *  注    意 : 单 bin 累加结果不应超过 65535, 调用方需控制段数避免 uint16 溢出.
 */
os_uint16_t FPGA_data_get_acc(os_uint16_t *fpga_data_buf, os_uint16_t len)
{
    os_uint16_t i, stage = 0;
    os_uint16_t fpga_data_sum, fpga_data_8b, fpga_data_16b;

    FPGA_READ_TRACE("[FPGA] data_get_acc_begin len=%u\r\n", len);
    FPGA_send_byte(0x55);
    FPGA_READ_TRACE("[FPGA] data_get_acc_cmd_sent int1=%u\r\n",
                    os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
    if (!FPGA_wait_int1_high("data_get_acc", 0))
    {
        FPGA_Hal_reset();
        return stage;
    }
    for(i=0; i<len; i++)
    {
        fpga_data_8b  = (os_uint16_t)FPGA_read_byte(0x00);
        fpga_data_16b = (os_uint16_t)FPGA_read_byte(0x00);
        fpga_data_sum = (fpga_data_16b << 8) + fpga_data_8b;
        if (i < 1)
            fpga_data_buf[i] = fpga_data_sum;   /* buff[0]=freq: 不累加, 直接覆盖 */
        else
            fpga_data_buf[i] += fpga_data_sum;  /* buff[1]=acc 累计, buff[2..]: 波形累加 */
    }
    os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_HIGH);
    os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_LOW);

    FPGA_Hal_reset();
    FPGA_READ_TRACE("[FPGA] data_get_acc_done len=%u raw0=%u raw1=%u\r\n",
                    len,
                    fpga_data_buf[0],
                    (len > 1) ? fpga_data_buf[1] : 0);

    return stage;
}


/**
 *  �� �� �� : ���ݻ�ȡ(Ԥ���)
 *  ��    �� : (out) fpga_data_buf ��ȡ�����ݻ�����
 *           : (in)  len           ��ȡ�����ݳ���
 *  �� �� ֵ : ��
 */
os_uint8_t FPGA_data_get_pre(os_uint16_t *fpga_data_buf, os_uint16_t len)
{
    os_uint16_t i;
    os_uint16_t fpga_cmd;
    os_uint16_t fpga_data_sum, fpga_data_8b, fpga_data_16b;
    os_uint8_t ret;
    
    FPGA_send_byte(0x55);
    
    while(os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN) == 0);
    
    fpga_cmd = (os_uint16_t)FPGA_read_byte(0x00);
    os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_HIGH); 
    os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_LOW);
    
    if(fpga_cmd != 0x91)
    {
        for(i=0; i<len; i++)
        {
            fpga_data_8b  = (os_uint16_t)FPGA_read_byte(0x00);
            fpga_data_16b = (os_uint16_t)FPGA_read_byte(0x00);
            fpga_data_sum = (fpga_data_16b << 8) + fpga_data_8b;        
            fpga_data_buf[i] = fpga_data_sum;            
            os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_HIGH); 
            os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_LOW);            
        }
        ret = 0;
    }
    else
    {
        ret = 1;
    }    
    
    FPGA_Hal_reset();
    
    return ret;
}

/**
 *  �� �� �� : �����ݻ�ȡ
 *  ��    �� : (out) fpga_data_buf ��ȡ�����ݻ�����
 *           : (in)  len           ��ȡ�����ݳ���
 *  �� �� ֵ : ��ֵ��λ
 */
//os_uint16_t FPGA_Multi_data_get(os_uint16_t *fpga_data_buf, os_uint16_t len)
//{
//    os_uint16_t i, max_index=0;
//    os_uint16_t fpga_cmd;
//    os_uint16_t fpga_data_sum, fpga_data_8b, fpga_data_16b;
//    os_uint32_t max_value=0, t_max_value=0;
//    
//    FPGA_send_byte(0x5A);
//    
//    while(os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN) == 0);

//    fpga_cmd = (os_uint16_t)FPGA_read_byte(0x00);
//    os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_HIGH); 
//    os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_LOW);
//    for(i=0; i<len; i++)
//    {
//        while(os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN) == 0);        
//        
//        fpga_data_8b  = (os_uint16_t)FPGA_read_byte(0x00);
//        fpga_data_16b = (os_uint16_t)FPGA_read_byte(0x00);
//        fpga_data_sum = (fpga_data_16b << 8) + fpga_data_8b;
//        
//        fpga_data_buf[i] = fpga_data_sum;
//        
//        t_max_value = (os_uint32_t)(fpga_data_buf[i] * fpga_data_sum);
//        
//        if(max_value < t_max_value)
//        {
//            max_value = t_max_value;
//            max_index = i;
//        }
//        
//        os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_HIGH);
//        os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_LOW);

//    }
//    
//    FPGA_Hal_reset();
//    
//    return max_index;
//}
os_uint16_t FPGA_Multi_data_get(os_uint16_t *fpga_data_buf, os_uint16_t len)
{
    os_uint16_t i, max_index=0;
    os_uint16_t fpga_data_sum, fpga_data_8b, fpga_data_16b;
    os_uint32_t max_value=0, t_max_value=0;
   
    FPGA_READ_TRACE("[FPGA] multi_get_begin len=%u\r\n", len);
    FPGA_send_byte(0x55);
    FPGA_READ_TRACE("[FPGA] multi_get_cmd_sent int1=%u\r\n",
                    os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN));
    
    for(i=0; i<len; i++)
    {
        if (!FPGA_wait_int1_high("multi_get", i))
        {
            FPGA_Hal_reset();
            return max_index;
        }
        
//        FPGA_send_byte(0x31);
        fpga_data_8b  = (os_uint16_t)FPGA_read_byte(0x00);
        fpga_data_16b = (os_uint16_t)FPGA_read_byte(0x00);
        fpga_data_sum = (fpga_data_16b << 8) + fpga_data_8b;
        
        fpga_data_buf[i] = fpga_data_sum;
        
        t_max_value = (os_uint32_t)(fpga_data_buf[i] * fpga_data_sum);
        
        if(max_value < t_max_value)
        {
            max_value = t_max_value;
            max_index = i;
        }
        
        os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_HIGH);
        os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_LOW);

    }
    
    FPGA_Hal_reset();
    FPGA_READ_TRACE("[FPGA] multi_get_done len=%u max=%u raw0=%u raw1=%u\r\n",
                    len,
                    max_index,
                    fpga_data_buf[0],
                    (len > 1) ? fpga_data_buf[1] : 0);
    
    return max_index;
}

/**
 *  �� �� �� : �����ݻ�ȡ(Ԥ���)
 *  ��    �� : (out) fpga_data_buf ��ȡ�����ݻ�����
 *           : (in)  len           ��ȡ�����ݳ���
 *  �� �� ֵ : ��ֵ��λ
 */
os_uint16_t FPGA_Multi_data_get_pre(os_uint16_t *fpga_data_buf, os_uint16_t len)
{
    os_uint16_t i, max_index=0;
    os_uint16_t fpga_cmd;
    os_uint16_t fpga_data_sum, fpga_data_8b, fpga_data_16b;
    os_uint32_t max_value=0, t_max_value=0;
    
    FPGA_send_byte(0x8a);
    FPGA_send_byte(0x55);
    while(os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN) == 0); 
    for(i = 0; i< 2; i++)
    {
        fpga_data_8b  = (os_uint16_t)FPGA_read_byte(0x00);
        os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_HIGH); 
        os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_LOW);
        fpga_data_16b  = (os_uint16_t)FPGA_read_byte(0x00);
        os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_HIGH); 
        os_pin_write_reg(FPGA_INT2_PIN, OS_PIN_LOW);
        fpga_data_sum = (fpga_data_16b << 8) + fpga_data_8b;
        fpga_data_buf[i] = fpga_data_sum;
    }
    
    FPGA_Hal_reset();
    
    return fpga_data_sum;
}

/**
 *  �� �� �� : FPGA��ѹ����
 *  ��    �� : (in) vol ��ѹ״̬
 *  �� �� ֵ : ��
 */
void FPGA_Vol_control(os_uint8_t vol)
{
    if(vol)
    {
        os_pin_mode(FPGA_HV_PIN, OS_PIN_MODE_OUTPUT_NOPULL, OS_PIN_MODE_SPEED_50MHZ);
        os_pin_write_reg(FPGA_HV_PIN, OS_PIN_LOW);
    }
    else
    {
        os_pin_mode(FPGA_HV_PIN, OS_PIN_MODE_INPUT_OD, OS_PIN_MODE_SPEED_50MHZ);
        os_pin_write_reg(FPGA_HV_PIN, OS_PIN_HIGH);
    }
}

/**
 *  �� �� �� : ��ȡFPGA�ж�״̬
 *  ��    �� : ��
 *  �� �� ֵ : ��ƽ״̬
 */
os_uint8_t FPGA_read_state(void)
{
    os_uint8_t state;
    
    state = os_pin_read_reg(FPGA_INT1_PIN, OS_PIN_READ_IN);
    
    return state;
}

/**
 *  �� �� �� : FPGA���Ƽ���
 *  ��    �� : (in) ctl ����״̬
 *  �� �� ֵ : ��
 */
void FPGA_control_laser(os_uint8_t ctl)
{
    if(ctl)
    {
        FPGA_send_byte(0x63);
    }
    else
    {
        FPGA_send_byte(0x64);
    }
}

#endif /* end of USING_FPGA */
