/**
 * @file    upgrade_service.h
 * @brief   APP 端升级服务 — 处理上位机升级握手 + 跳转到 Bootloader
 * @note    来源: 三合仪/System/bootloader/upgrade_protocol.h
 *          改造: 地址从 flash_layout.h 获取，协议常量从 upgrade_protocol_def.h 获取
 */

#ifndef __UPGRADE_SERVICE_H
#define __UPGRADE_SERVICE_H

#include <stdint.h>
#include <stdbool.h>
#include "upgrade_protocol_def.h"
#include "flash_layout.h"

/*============================================================================
 * API
 *============================================================================*/

/** 初始化升级服务 */
void upgrade_service_init(void);

/** 接收一个字节 (UART 中断中调用)
 *  返回 true 表示该字节属于 Boot SDK 升级帧，调用方不要再交给其它协议解析。
 */
bool upgrade_service_rx_byte(uint8_t byte);

/** 当前是否正在接收 Boot SDK 升级帧 */
bool upgrade_service_rx_active(void);

/** 主循环中调用 (配合 rx_byte 做帧解析) */
void upgrade_service_process(void);

/** 整包处理 (USB CDC 等场景直接传入完整包) */
bool upgrade_service_process_packet(const uint8_t *data, uint16_t len);

/** 主动进入 Bootloader (设置 RAM 标志 → 重启) */
void upgrade_service_enter_bootloader(void);

/** 获取当前 APP 固件版本 */
uint32_t upgrade_service_get_version(void);

/** 获取当前 APP 固件大小 */
uint32_t upgrade_service_get_size(void);

#endif /* __UPGRADE_SERVICE_H */
