/**
 * @file    upgrade_port_w515.c
 * @brief   BLE USART2 send path and RTC backup boot flag for W515 APP.
 */

#include "upgrade_port_w515.h"
#include "product_config.h"
#include "gd32w51x.h"
#include "gd32w51x_pmu.h"
#include "gd32w51x_rcu.h"
#include "gd32w51x_rtc.h"
#include "gd32w51x_usart.h"

static void upgrade_port_delay(volatile uint32_t cycles)
{
    while (cycles-- > 0U) {
        __NOP();
    }
}

void upgrade_hw_send(const uint8_t *data, uint16_t len)
{
    if (data == 0 || len == 0U) {
        return;
    }

    for (uint16_t i = 0; i < len; i++) {
        while (RESET == usart_flag_get(UPGRADE_BLE_USART, USART_FLAG_TBE)) {
        }
        usart_data_transmit(UPGRADE_BLE_USART, data[i]);
    }

    while (RESET == usart_flag_get(UPGRADE_BLE_USART, USART_FLAG_TC)) {
    }
}

bool upgrade_port_take_app_keep_ble_flag(void)
{
    rcu_periph_clock_enable(RCU_PMU);
    pmu_backup_write_enable();

    if (RTC_BKP10 == UPGRADE_W515_APP_MAGIC) {
        RTC_BKP10 = 0U;
        __DSB();
        __ISB();
        return true;
    }

    return false;
}

void upgrade_port_enter_bootloader(void)
{
    rcu_periph_clock_enable(RCU_PMU);
    pmu_backup_write_enable();
    RTC_BKP10 = UPGRADE_W515_BOOT_MAGIC;

    __DSB();
    __ISB();

    upgrade_port_delay(200000U);
    NVIC_SystemReset();
}

void upgrade_port_system_reset(void)
{
    upgrade_port_delay(100000U);
    NVIC_SystemReset();
}
