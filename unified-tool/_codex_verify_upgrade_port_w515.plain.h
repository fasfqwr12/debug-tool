/**
 * @file    upgrade_port_w515.h
 * @brief   J57AA W515 APP-side Boot SDK hardware port.
 */

#ifndef __UPGRADE_PORT_W515_H
#define __UPGRADE_PORT_W515_H

#include <stdbool.h>
#include <stdint.h>

void upgrade_hw_send(const uint8_t *data, uint16_t len);
bool upgrade_port_take_app_keep_ble_flag(void);
void upgrade_port_enter_bootloader(void);
void upgrade_port_system_reset(void);

#endif /* __UPGRADE_PORT_W515_H */
