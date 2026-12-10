/**
 * @file    cmd_system.c
 * @brief   系统类命令处理 — F7/F8/FC/B0
 *          / System commands: F7/F8/FC/B0
 *
 * 中文:
 * - 本文件实现系统级命令: 设备信息、心跳、重启、日志等级切换。
 * - 回复帧格式由 protocol/frame.c 统一封装，这里只负责拼 payload。
 *
 * English:
 * - Implements system-level commands: device info, heartbeat, reboot, and log level cycling.
 * - Frame packing is handled by protocol/frame.c; this module only builds payloads.
 * @note    F0/F6/AD/AE 激光命令已移至 cmd_laser.c
 */


#include "cmd_system.h"
#include "cmd_ids.h"
#include "frame.h"
#include "board.h"
#include "config.h"
#include "gl_log.h"
#include "profile.h"
#include "firmware_info.h"
#include "gd32f30x.h"
#include <string.h>

#if MODULE_LCD_ENABLE
#include "lcd.h"
#include "lcd_compat.h"
#include "control.h"
extern u8 Low_battery;
#endif

#if MODULE_ACCEL_ENABLE
#include "drv_mc3416.h"
#endif

static uint16_t cmd_status_q1000_clamp(float value)
{
    long scaled;

    if (value <= 0.0f) {
        return 0u;
    }

    scaled = (long)(value * 1000.0f + 0.5f);
    if (scaled < 0L) {
        return 0u;
    }
    if (scaled > 65535L) {
        return 65535u;
    }
    return (uint16_t)scaled;
}

static int16_t cmd_status_q10_clamp(float value)
{
    long scaled;

    scaled = (long)((value >= 0.0f) ? (value * 10.0f + 0.5f) : (value * 10.0f - 0.5f));
    if (scaled > 32767L) {
        return 32767;
    }
    if (scaled < -32768L) {
        return -32768;
    }
    return (int16_t)scaled;
}

/*============================================================================
 * 0xF7 — 设备信息查询
 *============================================================================*/
void cmd_device_info(const parsed_frame_t *frame)
{
    (void)frame;

    /* 对齐 legacy 固定帧协议: 48字节设备信息 (小端序) */
    /* English: 48-byte device info payload (little-endian), aligned with legacy protocol. */
    uint8_t info[48];
    uint32_t uid0 = *(volatile uint32_t *)0x1FFFF7E8;
    uint32_t uid1 = *(volatile uint32_t *)0x1FFFF7EC;
    uint32_t uid2 = *(volatile uint32_t *)0x1FFFF7F0;
    uint32_t did = uid0 ^ uid1 ^ uid2;
    uint32_t ver = fw_info_version();
    uint16_t hw = fw_info_hw_version();
    uint16_t sw = (uint16_t)(((ver >> 24) << 8) | ((ver >> 16) & 0xFF));
    uint16_t flash_kb = *(volatile uint16_t *)0x1FFFF7E0;
    uint32_t flash_sz = (uint32_t)flash_kb * 1024u;
    uint32_t app_addr = FL_APP_ADDR;
    uint32_t app_max = FL_APP_MAX_SIZE;
    uint32_t app_size = fw_info_app_size();
    uint32_t app_crc = fw_info_app_crc();

    memset(info, 0, sizeof(info));
    memcpy(&info[0], &did, 4);
    memcpy(&info[4], &hw, 2);
    memcpy(&info[6], &sw, 2);
    info[8] = 0x00;
    info[9] = 0x01;
    strncpy((char *)&info[12], PROFILE_MODEL_NAME, 16);
    memcpy(&info[28], &flash_sz, 4);
    memcpy(&info[32], &app_addr, 4);
    memcpy(&info[36], &app_max, 4);
    memcpy(&info[40], &app_size, 4);
    memcpy(&info[44], &app_crc, 4);

    frame_reply_variable(0xF7, info, sizeof(info));
}

/*============================================================================
 * 0xF8 — 心跳查询
 *============================================================================*/
void cmd_heartbeat(const parsed_frame_t *frame)
{
    (void)frame;
    frame_reply_fixed(0xF8, 0x00, 0x00, 0x00, 0x00);
}

/*============================================================================
 * 0xFC — 系统重启
 *============================================================================*/
void cmd_reboot(const parsed_frame_t *frame)
{
    (void)frame;
    frame_reply_fixed(0xFC, 0x00, 0x00, 0x00, 0x00);
    /* 延时让响应发出去 / Delay to allow reply to be transmitted */
    for (volatile uint32_t i = 0; i < 100000; i++);
    NVIC_SystemReset();
}

/*============================================================================
 * 0xB0 — 设置日志等级
 *============================================================================*/
extern uint8_t g_log_level;

void cmd_log_level(const parsed_frame_t *frame)
{
    uint8_t has_explicit_level = 0u;

    /* 兼容旧行为:
     * - 空参数/全 0 请求: 继续按旧协议循环切档。
     * - data[0]!=0 或其余字节非 0: 显式设置到 data[0]（限制在 0~4）。 */
    if (frame != NULL) {
        if (frame->data[0] != 0u ||
            frame->data[1] != 0u ||
            frame->data[2] != 0u ||
            frame->data[3] != 0u) {
            has_explicit_level = 1u;
        }
    }

    if (has_explicit_level) {
        g_log_level = frame->data[0];
        if (g_log_level > 4u) {
            g_log_level = 4u;
        }
    } else {
        /* 循环切换: 0→1→2→3→4→0 (对齐原代码 cmd_set_log_level) */
        /* English: cycles log level 0->1->2->3->4->0 (legacy-compatible). */
        g_log_level = (g_log_level + 1) % 5;
    }
    frame_reply_fixed(0xB0, g_log_level, 0x00, 0x00, 0x00);
}

/*============================================================================
 * 0xED — 轻量系统状态查询
 * payload:
 * - [0] version
 * - [1..2] battery_v_x1000 (BE)
 * - [3] battery_state
 * - [4] low_battery
 * - [5] mc3416_error
 * - [6..7] pitch_x10 (BE, signed)
 * - [8..9] roll_x10  (BE, signed)
 *============================================================================*/
void cmd_system_status(const parsed_frame_t *frame)
{
    uint8_t payload[10];
    uint16_t battery_raw = 0u;
    uint16_t battery_q1000 = 0u;
    float battery_v = 0.0f;
    float battery_cached_v = 0.0f;
    uint8_t battery_state = 0u;
    uint8_t low_battery = 0u;
    uint8_t mc_error = 0xFFu;
    uint8_t mc_last_id = 0u;
    int16_t pitch_x10 = 0;
    int16_t roll_x10 = 0;
    long pitch_abs_x10 = 0;
    long roll_abs_x10 = 0;

    (void)frame;
    memset(payload, 0, sizeof(payload));

#if MODULE_LCD_ENABLE
    battery_cached_v = Vcc_bat;
    battery_raw = bat_check_raw();
    battery_v = (float)battery_raw * 3.37f / 4096.0f;
    battery_state = Lcd.battery_state;
    low_battery = Low_battery;
#endif

#if MODULE_ACCEL_ENABLE
    {
        mc3416_angle_t angle = drv_mc3416_get_angle();
        mc_error = angle.error;
        mc_last_id = drv_mc3416_get_last_id();
        if (mc_error == 0u) {
            pitch_x10 = cmd_status_q10_clamp(angle.pitch);
            roll_x10 = cmd_status_q10_clamp(angle.roll);
        }
    }
#endif

    payload[0] = 0x01u;
    battery_q1000 = cmd_status_q1000_clamp(battery_v);
    frame_write_u16_be(&payload[1], battery_q1000);
    payload[3] = battery_state;
    payload[4] = low_battery;
    payload[5] = mc_error;
    frame_write_u16_be(&payload[6], (uint16_t)pitch_x10);
    frame_write_u16_be(&payload[8], (uint16_t)roll_x10);

    frame_reply_variable(CMD_SYSTEM_STATUS, payload, sizeof(payload));

    pitch_abs_x10 = (pitch_x10 < 0) ? -(long)pitch_x10 : (long)pitch_x10;
    roll_abs_x10 = (roll_x10 < 0) ? -(long)roll_x10 : (long)roll_x10;
    GL_LOGS("[STATUS] bat=%u.%03uV level=%u low=%u pitch=%s%ld.%01ld roll=%s%ld.%01ld mcerr=%u",
            (unsigned)(battery_q1000 / 1000u),
            (unsigned)(battery_q1000 % 1000u),
            (unsigned)battery_state,
            (unsigned)low_battery,
            (pitch_x10 < 0) ? "-" : "",
            pitch_abs_x10 / 10L,
            pitch_abs_x10 % 10L,
            (roll_x10 < 0) ? "-" : "",
            roll_abs_x10 / 10L,
            roll_abs_x10 % 10L,
            (unsigned)mc_error);
    GL_LOGS("[STATUSDBG] bat_raw=%u bat_cache=%u.%03uV mcid=0x%02X",
            (unsigned)battery_raw,
            (unsigned)cmd_status_q1000_clamp(battery_cached_v) / 1000u,
            (unsigned)cmd_status_q1000_clamp(battery_cached_v) % 1000u,
            (unsigned)mc_last_id);
}


