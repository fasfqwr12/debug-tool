#include "bsp_rangefinder.h"
#include "param_management.h"
#include "drv_iic_sht40.h"
#include "drv_iic_bmp388.h"
#include "upgrade_service.h"
#include "upgrade_port_w515.h"
#include "upgrade_proxy.h"
#include "product_config.h"
#include <stdio.h>
#include <string.h>

extern void feed_dog(void);
extern void delay_us(uint32_t count);

extern STATUS_KEY RANGE_key_state, MODE_key_state, UP_key_state, DOWN_key_state;
extern STATUS_KEY *KEY_LIST[4];
extern uint32_t power_count;

//present structure defines operation setting of range finder
//extern stOperationContent OperContent, *pOperCont = (stOperationContent *)&OperContent;

// static SystemConfig_t *g_data_manager = 0;
uint8_t ble_link_state = 0xff;

//Button debounce time
#define DEBOUNCE_TIME 1000
const uint8_t  PowerOff_Enable               = 0;
const uint32_t PowerOffTime_TH               = 15000;  //15s
const uint32_t LCDOffTime_TH                 = 600000; //10min
const uint32_t Handctrl_SystemTimerThreshold = 333;
LCD_STATE GUI_state = {0};
static LCD_STATE *gui_state = &GUI_state;
uint8_t run_mode = 0;//0 ����ģʽ 1 ��̨ģʽ
uint8_t flag_Measure = 0;
uint8_t add_vol,red_vol=0;
uint8_t m_yd_flag = 0;
static bool g_app_keep_ble_from_boot = false;
/* keep-BLE flag, owned by bsp_bluetooth.c, set by APP main.c from RTC_BKP10. */
extern volatile uint8_t g_ble_keep_link;

#ifndef APP_ENABLE_BLE_UART1_LOOPBACK_TEST
#define APP_ENABLE_BLE_UART1_LOOPBACK_TEST 0
#endif

#ifndef APP_BLE_RX_DISPATCH_IN_MAIN
#define APP_BLE_RX_DISPATCH_IN_MAIN 1
#endif

#if APP_ENABLE_BLE_UART1_LOOPBACK_TEST
#undef APP_ENABLE_SENSOR_UART1_DIAG
#define APP_ENABLE_SENSOR_UART1_DIAG 0
#endif

static void debug_uart1_log(const char *s)
{
#if APP_ENABLE_UART1_APP_LOG
    usart1_send_data((uint8_t *)s, (uint16_t)strlen(s));
#else
    (void)s;
#endif
}

uint8_t check_crc(uint8_t *data, uint8_t len, uint8_t crc);

#ifndef APP_ENABLE_SENSOR_UART1_DIAG
#define APP_ENABLE_SENSOR_UART1_DIAG 0
#endif

#ifndef APP_ENABLE_N32_BOOT_DIRECT_TEST
#define APP_ENABLE_N32_BOOT_DIRECT_TEST 0
#endif

#ifndef APP_ENABLE_UART1_U2RX_DIAG
#define APP_ENABLE_UART1_U2RX_DIAG 0
#endif

#ifndef APP_FORCE_USART1_RBNE_DEBUG
#define APP_FORCE_USART1_RBNE_DEBUG 0
#endif

volatile uint8_t g_n32_dbg_u2_rx_buf[64];
volatile uint16_t g_n32_dbg_u2_rx_len = 0;
volatile uint32_t g_n32_dbg_u2_rx_count = 0;
volatile uint8_t g_app_ble_cmd_snapshot_buf[64];
volatile uint16_t g_app_ble_cmd_snapshot_len = 0;
volatile uint32_t g_handctrl_loop_count = 0;
volatile uint32_t g_ble_detection_enter_count = 0;
volatile uint32_t g_ble_to_uart1_forward_count = 0;
volatile uint16_t g_ble_to_uart1_last_len = 0;
volatile uint32_t g_uart1_to_ble_forward_count = 0;
volatile uint16_t g_uart1_to_ble_last_len = 0;
volatile uint32_t g_app_ble_cmd_dispatch_count = 0;
volatile uint32_t g_app_ble_cmd_no_match_count = 0;
volatile uint8_t g_app_ble_cmd_last_id = 0;
volatile uint16_t g_app_ble_cmd_last_len = 0;
volatile uint32_t g_app_ble_cmd_f7_count = 0;
volatile uint32_t g_app_ble_cmd_w515_upgrade_count = 0;
volatile uint32_t g_app_ble_cmd_proxy_control_count = 0;
volatile uint32_t g_app_ble_cmd_proxy_data_count = 0;
volatile uint32_t g_app_ble_cmd_n32_direct_count = 0;
volatile uint32_t g_app_ble_cmd_scope_count = 0;
volatile uint32_t g_app_uart1_main_aa_tx_count = 0;
volatile uint32_t g_app_uart1_main_aa_tick = 0;

#if APP_ENABLE_N32_BOOT_DIRECT_TEST
volatile uint8_t g_n32_dbg_direct_tx_buf[64];
volatile uint16_t g_n32_dbg_direct_tx_len = 0;
volatile uint32_t g_n32_dbg_direct_tx_count = 0;

static bool is_n32_boot_debug_frame(const uint8_t *data, uint16_t len)
{
    return (len >= 7U &&
            data[0] == 0xAAU &&
            data[1] >= 0x31U &&
            data[1] <= 0x37U &&
            data[len - 1U] == 0x55U);
}
#endif

#define APP_BLE_CMD_NONE          0x00U
#define APP_BLE_CMD_F7_INFO       0xF7U
#define APP_BLE_CMD_W515_UPGRADE  0xA1U
#define APP_BLE_CMD_PROXY_CONTROL 0x7EU
#define APP_BLE_CMD_PROXY_DATA    0x7DU
#define APP_BLE_CMD_N32_DIRECT    0x31U
#define APP_BLE_CMD_SCOPE         0xFEU
#define APP_BLE_CMD_UNKNOWN       0xFFU

typedef bool (*app_ble_cmd_match_t)(const uint8_t *data, uint16_t len);
typedef void (*app_ble_cmd_handler_t)(const uint8_t *data, uint16_t len);

typedef struct {
    uint8_t id;
    app_ble_cmd_match_t match;
    app_ble_cmd_handler_t handler;
} app_ble_cmd_entry_t;

extern void app_ble_send_f7_device_info(void);

static bool app_ble_match_f7_info(const uint8_t *data, uint16_t len)
{
    static const uint8_t f7_cmd[] = {
        0xAAU, 0xEEU, 0xF7U, 0x00U, 0x00U,
        0x00U, 0x00U, 0xF7U, 0xBBU, 0xFFU
    };

    if (len != sizeof(f7_cmd)) {
        return false;
    }

    for (uint8_t i = 0U; i < sizeof(f7_cmd); i++) {
        if (i == 7U && data[i] == 0x00U) {
            continue;
        }
        if (data[i] != f7_cmd[i]) {
            return false;
        }
    }

    return true;
}

static void app_ble_handle_f7_info(const uint8_t *data, uint16_t len)
{
    (void)data;
    (void)len;
    g_app_ble_cmd_f7_count++;
    app_ble_send_f7_device_info();
}

static bool app_ble_match_w515_upgrade(const uint8_t *data, uint16_t len)
{
    if (upgrade_service_rx_active()) {
        return true;
    }

    return (len >= 2U &&
            data[0] == UPG_SOF &&
            data[1] >= UPG_CMD_HANDSHAKE &&
            data[1] <= UPG_CMD_GET_STATUS);
}

static void app_ble_handle_w515_upgrade(const uint8_t *data, uint16_t len)
{
    g_app_ble_cmd_w515_upgrade_count++;

    for (uint16_t i = 0U; i < len; i++) {
        (void)upgrade_service_rx_byte(data[i]);
        upgrade_service_process();
    }
}

static bool app_ble_match_proxy_control(const uint8_t *data, uint16_t len)
{
    uint16_t payload_len;
    uint16_t expected_len;

    if (len < 11U || data[0] != 0xAAU || data[1] != 0x7EU) {
        return false;
    }

    payload_len = ((uint16_t)data[2] << 8) | data[3];
    expected_len = (uint16_t)(4U + payload_len + 2U);
    if (payload_len < 5U || len < expected_len) {
        return false;
    }

    return (data[4] == 'G' &&
            data[5] == 'L' &&
            data[6] == 'P' &&
            data[7] == 'X');
}

static void app_ble_handle_proxy_control(const uint8_t *data, uint16_t len)
{
    g_app_ble_cmd_proxy_control_count++;
    (void)parse_ble_protocol(data, len);
}

static bool app_ble_match_proxy_data(const uint8_t *data, uint16_t len)
{
    (void)data;
    (void)len;
    return upgrade_proxy_is_active();
}

static void app_ble_handle_proxy_data(const uint8_t *data, uint16_t len)
{
    g_app_ble_cmd_proxy_data_count++;
    g_ble_to_uart1_last_len = len;
    g_ble_to_uart1_forward_count++;

    for (uint16_t i = 0U; i < len; i++) {
        (void)upgrade_proxy_rx_ble_byte(data[i]);
    }
}

#if APP_ENABLE_N32_BOOT_DIRECT_TEST
static bool app_ble_match_n32_direct(const uint8_t *data, uint16_t len)
{
    return is_n32_boot_debug_frame(data, len);
}

static void app_ble_handle_n32_direct(const uint8_t *data, uint16_t len)
{
    g_app_ble_cmd_n32_direct_count++;
    g_ble_to_uart1_last_len = len;
    g_ble_to_uart1_forward_count++;

    g_n32_dbg_direct_tx_len = (len < sizeof(g_n32_dbg_direct_tx_buf)) ?
                              len : sizeof(g_n32_dbg_direct_tx_buf);
    for (uint16_t i = 0U; i < g_n32_dbg_direct_tx_len; i++) {
        g_n32_dbg_direct_tx_buf[i] = data[i];
    }
    g_n32_dbg_direct_tx_count++;

    usart1_send_data((uint8_t *)data, len);
}
#endif

static bool app_ble_match_scope_protocol(const uint8_t *data, uint16_t len)
{
    return (len >= 11U &&
            data[0] == 0xFEU &&
            data[1] == 0xFFU &&
            data[2] == 0xFFU &&
            data[3] == 0xFEU);
}

static void app_ble_handle_scope_protocol(const uint8_t *data, uint16_t len)
{
    g_app_ble_cmd_scope_count++;
    (void)parse_ble_protocol(data, len);
}

static const app_ble_cmd_entry_t APP_BLE_CMD_TABLE[] = {
    {APP_BLE_CMD_F7_INFO,       app_ble_match_f7_info,       app_ble_handle_f7_info},
    {APP_BLE_CMD_W515_UPGRADE,  app_ble_match_w515_upgrade,  app_ble_handle_w515_upgrade},
    {APP_BLE_CMD_PROXY_CONTROL, app_ble_match_proxy_control, app_ble_handle_proxy_control},
    {APP_BLE_CMD_PROXY_DATA,    app_ble_match_proxy_data,    app_ble_handle_proxy_data},
#if APP_ENABLE_N32_BOOT_DIRECT_TEST
    {APP_BLE_CMD_N32_DIRECT,    app_ble_match_n32_direct,    app_ble_handle_n32_direct},
#endif
    {APP_BLE_CMD_SCOPE,         app_ble_match_scope_protocol, app_ble_handle_scope_protocol},
    {APP_BLE_CMD_NONE,          NULL,                         NULL}
};

static void app_ble_cmd_dispatch(const uint8_t *data, uint16_t len)
{
    g_app_ble_cmd_dispatch_count++;
    g_app_ble_cmd_last_len = len;
    g_app_ble_cmd_snapshot_len = (len < sizeof(g_app_ble_cmd_snapshot_buf)) ?
                                 len : sizeof(g_app_ble_cmd_snapshot_buf);
    for (uint16_t i = 0U; i < g_app_ble_cmd_snapshot_len; i++) {
        g_app_ble_cmd_snapshot_buf[i] = data[i];
    }

    for (uint8_t i = 0U; APP_BLE_CMD_TABLE[i].handler != NULL; i++) {
        if (APP_BLE_CMD_TABLE[i].match(data, len)) {
            g_app_ble_cmd_last_id = APP_BLE_CMD_TABLE[i].id;
            APP_BLE_CMD_TABLE[i].handler(data, len);
            return;
        }
    }

    g_app_ble_cmd_last_id = APP_BLE_CMD_UNKNOWN;
    g_app_ble_cmd_no_match_count++;
#if APP_ENABLE_BLE_UART1_LOOPBACK_TEST
    g_ble_to_uart1_last_len = len;
    g_ble_to_uart1_forward_count++;
    usart1_send_data((uint8_t *)data, len);
#endif
}

#if APP_ENABLE_SENSOR_UART1_DIAG
static void debug_uart1_hex8(uint8_t v)
{
    static const char hex[] = "0123456789ABCDEF";
    uint8_t out[2];
    out[0] = (uint8_t)hex[(v >> 4) & 0x0FU];
    out[1] = (uint8_t)hex[v & 0x0FU];
    usart1_send_data(out, 2U);
}

static void debug_uart1_u32(uint32_t v)
{
    char buf[11];
    uint8_t i = 0;
    if (v == 0U) {
        debug_uart1_log("0");
        return;
    }
    while (v != 0U && i < sizeof(buf)) {
        buf[i++] = (char)('0' + (v % 10U));
        v /= 10U;
    }
    while (i > 0U) {
        uint8_t ch = (uint8_t)buf[--i];
        usart1_send_data(&ch, 1U);
    }
}

static void debug_uart1_i32(int32_t v)
{
    if (v < 0) {
        debug_uart1_log("-");
        debug_uart1_u32((uint32_t)(-v));
    } else {
        debug_uart1_u32((uint32_t)v);
    }
}

static void debug_uart1_hex_bytes(const uint8_t *data, uint8_t len)
{
    for (uint8_t i = 0; i < len; i++) {
        if (i != 0U) {
            debug_uart1_log(" ");
        }
        debug_uart1_hex8(data[i]);
    }
}

static void diag_i2c_delay(void)
{
    delay_us(5);
}

static void diag_i2c_prepare(uint32_t scl_port, uint32_t scl_pin, uint32_t sda_port, uint32_t sda_pin)
{
    rcu_periph_clock_enable(RCU_GPIOA);
    rcu_periph_clock_enable(RCU_GPIOB);
    rcu_periph_clock_enable(RCU_GPIOC);
    gpio_mode_set(scl_port, GPIO_MODE_OUTPUT, GPIO_PUPD_PULLUP, scl_pin);
    gpio_output_options_set(scl_port, GPIO_OTYPE_OD, GPIO_OSPEED_25MHZ, scl_pin);
    gpio_mode_set(sda_port, GPIO_MODE_OUTPUT, GPIO_PUPD_PULLUP, sda_pin);
    gpio_output_options_set(sda_port, GPIO_OTYPE_OD, GPIO_OSPEED_25MHZ, sda_pin);
    gpio_bit_set(scl_port, scl_pin);
    gpio_bit_set(sda_port, sda_pin);
    diag_i2c_delay();
}

static void diag_i2c_sda_out(uint32_t sda_port, uint32_t sda_pin, uint8_t high)
{
    gpio_mode_set(sda_port, GPIO_MODE_OUTPUT, GPIO_PUPD_PULLUP, sda_pin);
    gpio_output_options_set(sda_port, GPIO_OTYPE_OD, GPIO_OSPEED_25MHZ, sda_pin);
    if (high) {
        gpio_bit_set(sda_port, sda_pin);
    } else {
        gpio_bit_reset(sda_port, sda_pin);
    }
}

static void diag_i2c_sda_in(uint32_t sda_port, uint32_t sda_pin)
{
    gpio_mode_set(sda_port, GPIO_MODE_INPUT, GPIO_PUPD_PULLUP, sda_pin);
}

static void diag_i2c_start(uint32_t scl_port, uint32_t scl_pin, uint32_t sda_port, uint32_t sda_pin)
{
    diag_i2c_sda_out(sda_port, sda_pin, 1U);
    gpio_bit_set(scl_port, scl_pin);
    diag_i2c_delay();
    diag_i2c_sda_out(sda_port, sda_pin, 0U);
    diag_i2c_delay();
    gpio_bit_reset(scl_port, scl_pin);
    diag_i2c_delay();
}

static void diag_i2c_stop(uint32_t scl_port, uint32_t scl_pin, uint32_t sda_port, uint32_t sda_pin)
{
    diag_i2c_sda_out(sda_port, sda_pin, 0U);
    diag_i2c_delay();
    gpio_bit_set(scl_port, scl_pin);
    diag_i2c_delay();
    diag_i2c_sda_out(sda_port, sda_pin, 1U);
    diag_i2c_delay();
}

static uint8_t diag_i2c_wait_ack(uint32_t scl_port, uint32_t scl_pin, uint32_t sda_port, uint32_t sda_pin)
{
    uint16_t timeout = 250U;

    diag_i2c_sda_in(sda_port, sda_pin);
    diag_i2c_delay();
    gpio_bit_set(scl_port, scl_pin);
    diag_i2c_delay();
    while (gpio_input_bit_get(sda_port, sda_pin)) {
        if (timeout-- == 0U) {
            gpio_bit_reset(scl_port, scl_pin);
            diag_i2c_sda_out(sda_port, sda_pin, 1U);
            return 0U;
        }
    }
    gpio_bit_reset(scl_port, scl_pin);
    diag_i2c_sda_out(sda_port, sda_pin, 1U);
    return 1U;
}

static uint8_t diag_i2c_write_byte(uint32_t scl_port, uint32_t scl_pin, uint32_t sda_port, uint32_t sda_pin, uint8_t data)
{
    for (uint8_t i = 0; i < 8U; i++) {
        diag_i2c_sda_out(sda_port, sda_pin, (data & 0x80U) ? 1U : 0U);
        data <<= 1;
        diag_i2c_delay();
        gpio_bit_set(scl_port, scl_pin);
        diag_i2c_delay();
        gpio_bit_reset(scl_port, scl_pin);
        diag_i2c_delay();
    }
    return diag_i2c_wait_ack(scl_port, scl_pin, sda_port, sda_pin);
}

static uint8_t diag_i2c_read_byte(uint32_t scl_port, uint32_t scl_pin, uint32_t sda_port, uint32_t sda_pin, uint8_t ack)
{
    uint8_t data = 0U;

    diag_i2c_sda_in(sda_port, sda_pin);
    for (uint8_t i = 0; i < 8U; i++) {
        data <<= 1;
        gpio_bit_set(scl_port, scl_pin);
        diag_i2c_delay();
        if (gpio_input_bit_get(sda_port, sda_pin)) {
            data |= 1U;
        }
        gpio_bit_reset(scl_port, scl_pin);
        diag_i2c_delay();
    }

    diag_i2c_sda_out(sda_port, sda_pin, ack ? 0U : 1U);
    diag_i2c_delay();
    gpio_bit_set(scl_port, scl_pin);
    diag_i2c_delay();
    gpio_bit_reset(scl_port, scl_pin);
    diag_i2c_delay();
    diag_i2c_sda_out(sda_port, sda_pin, 1U);
    return data;
}

static uint8_t diag_i2c_reg_read(uint32_t scl_port, uint32_t scl_pin,
                                 uint32_t sda_port, uint32_t sda_pin,
                                 uint8_t addr7, uint8_t reg,
                                 uint8_t *buf, uint8_t len)
{
    if (buf == NULL || len == 0U) {
        return 0U;
    }

    diag_i2c_prepare(scl_port, scl_pin, sda_port, sda_pin);
    diag_i2c_start(scl_port, scl_pin, sda_port, sda_pin);
    if (!diag_i2c_write_byte(scl_port, scl_pin, sda_port, sda_pin, (uint8_t)(addr7 << 1))) {
        diag_i2c_stop(scl_port, scl_pin, sda_port, sda_pin);
        return 0U;
    }
    if (!diag_i2c_write_byte(scl_port, scl_pin, sda_port, sda_pin, reg)) {
        diag_i2c_stop(scl_port, scl_pin, sda_port, sda_pin);
        return 0U;
    }

    diag_i2c_start(scl_port, scl_pin, sda_port, sda_pin);
    if (!diag_i2c_write_byte(scl_port, scl_pin, sda_port, sda_pin, (uint8_t)((addr7 << 1) | 1U))) {
        diag_i2c_stop(scl_port, scl_pin, sda_port, sda_pin);
        return 0U;
    }

    for (uint8_t i = 0; i < len; i++) {
        buf[i] = diag_i2c_read_byte(scl_port, scl_pin, sda_port, sda_pin, (i + 1U < len) ? 1U : 0U);
    }
    diag_i2c_stop(scl_port, scl_pin, sda_port, sda_pin);
    return 1U;
}

static int16_t diag_i2c_le16(const uint8_t *p)
{
    return (int16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static uint8_t diag_i2c_addr_ack(uint32_t scl_port, uint32_t scl_pin, uint32_t sda_port, uint32_t sda_pin, uint8_t addr8)
{
    uint8_t ack;

    diag_i2c_prepare(scl_port, scl_pin, sda_port, sda_pin);
    diag_i2c_start(scl_port, scl_pin, sda_port, sda_pin);
    ack = diag_i2c_write_byte(scl_port, scl_pin, sda_port, sda_pin, (uint8_t)(addr8 & 0xFEU));
    diag_i2c_stop(scl_port, scl_pin, sda_port, sda_pin);
    return ack;
}

static void debug_pin_scan_one(const char *name, uint32_t scl_port, uint32_t scl_pin, uint32_t sda_port, uint32_t sda_pin)
{
    uint8_t scl_idle;
    uint8_t sda_idle;

    diag_i2c_prepare(scl_port, scl_pin, sda_port, sda_pin);
    scl_idle = (uint8_t)(gpio_input_bit_get(scl_port, scl_pin) ? 1U : 0U);
    sda_idle = (uint8_t)(gpio_input_bit_get(sda_port, sda_pin) ? 1U : 0U);

    debug_uart1_log("[APP][PINSCAN] ");
    debug_uart1_log(name);
    debug_uart1_log(" idle=");
    debug_uart1_u32(scl_idle);
    debug_uart1_u32(sda_idle);
    debug_uart1_log(" bad_idle=");
    debug_uart1_u32((scl_idle && sda_idle) ? 0U : 1U);
    if (!(scl_idle && sda_idle)) {
        debug_uart1_log("\r\n");
        return;
    }
    debug_uart1_log(" 40=");
    debug_uart1_u32(diag_i2c_addr_ack(scl_port, scl_pin, sda_port, sda_pin, 0x80U));
    debug_uart1_log(" 44=");
    debug_uart1_u32(diag_i2c_addr_ack(scl_port, scl_pin, sda_port, sda_pin, 0x88U));
    debug_uart1_log(" 45=");
    debug_uart1_u32(diag_i2c_addr_ack(scl_port, scl_pin, sda_port, sda_pin, 0x8AU));
    debug_uart1_log(" 46=");
    debug_uart1_u32(diag_i2c_addr_ack(scl_port, scl_pin, sda_port, sda_pin, 0x8CU));
    debug_uart1_log(" 76=");
    debug_uart1_u32(diag_i2c_addr_ack(scl_port, scl_pin, sda_port, sda_pin, 0xECU));
    debug_uart1_log(" 77=");
    debug_uart1_u32(diag_i2c_addr_ack(scl_port, scl_pin, sda_port, sda_pin, 0xEEU));
    debug_uart1_log(" 6A=");
    debug_uart1_u32(diag_i2c_addr_ack(scl_port, scl_pin, sda_port, sda_pin, 0xD4U));
    debug_uart1_log(" 6B=");
    debug_uart1_u32(diag_i2c_addr_ack(scl_port, scl_pin, sda_port, sda_pin, 0xD6U));
    debug_uart1_log(" 0C=");
    debug_uart1_u32(diag_i2c_addr_ack(scl_port, scl_pin, sda_port, sda_pin, 0x18U));
    debug_uart1_log(" 7C=");
    debug_uart1_u32(diag_i2c_addr_ack(scl_port, scl_pin, sda_port, sda_pin, 0xF8U));
    debug_uart1_log(" 4C=");
    debug_uart1_u32(diag_i2c_addr_ack(scl_port, scl_pin, sda_port, sda_pin, 0x98U));
    debug_uart1_log("\r\n");
}

static void debug_sensor_pin_scan(void)
{
    debug_uart1_log("[APP][PINSCAN] ack:1=present 0=none bad_idle=1 means bus is held low\r\n");
    debug_pin_scan_one("PB15/PB14", GPIOB, GPIO_PIN_15, GPIOB, GPIO_PIN_14);
    debug_pin_scan_one("PB13/PA6", GPIOB, GPIO_PIN_13, GPIOA, GPIO_PIN_6);
    debug_pin_scan_one("PB13/PB14", GPIOB, GPIO_PIN_13, GPIOB, GPIO_PIN_14);
    debug_pin_scan_one("PC1/PC0", GPIOC, GPIO_PIN_1, GPIOC, GPIO_PIN_0);
    debug_pin_scan_one("PA1/PA0", GPIOA, GPIO_PIN_1, GPIOA, GPIO_PIN_0);
    debug_pin_scan_one("PA2/PA3", GPIOA, GPIO_PIN_2, GPIOA, GPIO_PIN_3);
    debug_pin_scan_one("PB8/PB9", GPIOB, GPIO_PIN_8, GPIOB, GPIO_PIN_9);
}

static void debug_sensor_values_once(void)
{
    uint8_t raw[14] = {0};
    uint8_t ok;

    uint8_t sht_cmd[1] = {0xFD};
    uint8_t sht_raw[6] = {0};
    uint8_t sht_wr = Soft_I2C_Write(SHT40_ADDR << 1, sht_cmd, 1);
    uint8_t sht_rd = 1U;
    uint8_t sht_crc_t = 1U;
    uint8_t sht_crc_h = 1U;
    int32_t sht_temp_x100 = 0;
    int32_t sht_humi_x100 = 0;
    if (sht_wr == 0U) {
        delay_1ms(10);
        sht_rd = Soft_I2C_Read(SHT40_ADDR << 1, sht_raw, 6);
        if (sht_rd == 0U) {
            sht_crc_t = check_crc(&sht_raw[0], 2, sht_raw[2]);
            sht_crc_h = check_crc(&sht_raw[3], 2, sht_raw[5]);
            if (sht_crc_t == 0U && sht_crc_h == 0U) {
                uint16_t temp_raw = ((uint16_t)sht_raw[0] << 8) | sht_raw[1];
                uint16_t humi_raw = ((uint16_t)sht_raw[3] << 8) | sht_raw[4];
                sht_temp_x100 = -4500 + (int32_t)(((uint32_t)17500U * temp_raw + 32767U) / 65535U);
                sht_humi_x100 = -600 + (int32_t)(((uint32_t)12500U * humi_raw + 32767U) / 65535U);
                if (sht_humi_x100 < 0) {
                    sht_humi_x100 = 0;
                } else if (sht_humi_x100 > 10000) {
                    sht_humi_x100 = 10000;
                }
            }
        }
    }
    debug_uart1_log("[APP][SENSORVAL] sht40 ok=");
    debug_uart1_u32((sht_wr == 0U && sht_rd == 0U && sht_crc_t == 0U && sht_crc_h == 0U) ? 1U : 0U);
    debug_uart1_log(" temp_x100=");
    debug_uart1_i32(sht_temp_x100);
    debug_uart1_log(" hum_x100=");
    debug_uart1_i32(sht_humi_x100);
    debug_uart1_log(" raw=");
    debug_uart1_hex_bytes(sht_raw, 6U);
    debug_uart1_log("\r\n");

    {
        int32_t bmp_temp = 0;
        int32_t bmp_press = 0;
        int32_t bmp_alti = 0;
        uint8_t bmp_wai = BMP388_SCCB_ReadReg(I2C_ADD_BMP388, BMP388_REG_ADD_WIA);
        for (uint8_t i = 0; i < 8U; i++) {
            pressSensorDataGet(&bmp_temp, &bmp_press, &bmp_alti);
            delay_1ms(20);
            feed_dog();
        }
        debug_uart1_log("[APP][SENSORVAL] bmp388 wai=0x");
        debug_uart1_hex8(bmp_wai);
        debug_uart1_log(" ok=");
        debug_uart1_u32((bmp_wai == BMP388_REG_VAL_WIA && bmp_press > 30000 && bmp_press < 120000) ? 1U : 0U);
        debug_uart1_log(" temp_x100=");
        debug_uart1_i32(bmp_temp);
        debug_uart1_log(" press_pa=");
        debug_uart1_i32(bmp_press);
        debug_uart1_log(" alt_x100=");
        debug_uart1_i32(bmp_alti);
        debug_uart1_log("\r\n");
    }

    memset(raw, 0, sizeof(raw));
    ok = diag_i2c_reg_read(GPIOC, GPIO_PIN_1, GPIOC, GPIO_PIN_0, 0x4CU, 0x05U, raw, 1U);
    debug_uart1_log("[APP][SENSORVAL] mc3416 dev_ok=");
    debug_uart1_u32(ok);
    debug_uart1_log(" devstat05=0x");
    debug_uart1_hex8(raw[0]);
    memset(raw, 0, sizeof(raw));
    ok = diag_i2c_reg_read(GPIOC, GPIO_PIN_1, GPIOC, GPIO_PIN_0, 0x4CU, 0x18U, raw, 1U);
    debug_uart1_log(" chipid18=0x");
    debug_uart1_hex8(raw[0]);
    debug_uart1_log(" chip_ok=");
    debug_uart1_u32(ok);
    memset(raw, 0, sizeof(raw));
    ok = diag_i2c_reg_read(GPIOC, GPIO_PIN_1, GPIOC, GPIO_PIN_0, 0x4CU, 0x13U, raw, 2U);
    debug_uart1_log(" status13=0x");
    debug_uart1_hex8(raw[0]);
    debug_uart1_log(" intr14=0x");
    debug_uart1_hex8(raw[1]);
    debug_uart1_log(" stat_ok=");
    debug_uart1_u32(ok);
    debug_uart1_log("\r\n");

    memset(raw, 0, sizeof(raw));
    ok = diag_i2c_reg_read(GPIOC, GPIO_PIN_1, GPIOC, GPIO_PIN_0, 0x4CU, 0x07U, raw, 3U);
    debug_uart1_log("[APP][SENSORVAL] mc3416 cfg_ok=");
    debug_uart1_u32(ok);
    debug_uart1_log(" mode07=0x");
    debug_uart1_hex8(raw[0]);
    debug_uart1_log(" sr08=0x");
    debug_uart1_hex8(raw[1]);
    debug_uart1_log(" motion09=0x");
    debug_uart1_hex8(raw[2]);
    memset(raw, 0, sizeof(raw));
    ok = diag_i2c_reg_read(GPIOC, GPIO_PIN_1, GPIOC, GPIO_PIN_0, 0x4CU, 0x20U, raw, 1U);
    debug_uart1_log(" range20=0x");
    debug_uart1_hex8(raw[0]);
    debug_uart1_log(" range_ok=");
    debug_uart1_u32(ok);
    debug_uart1_log("\r\n");

    memset(raw, 0, sizeof(raw));
    ok = diag_i2c_reg_read(GPIOC, GPIO_PIN_1, GPIOC, GPIO_PIN_0, 0x4CU, 0x0DU, raw, 6U);
    debug_uart1_log("[APP][SENSORVAL] mc3416 ok=");
    debug_uart1_u32(ok);
    debug_uart1_log(" raw_xyz=");
    debug_uart1_i32(ok ? diag_i2c_le16(&raw[0]) : 0);
    debug_uart1_log(",");
    debug_uart1_i32(ok ? diag_i2c_le16(&raw[2]) : 0);
    debug_uart1_log(",");
    debug_uart1_i32(ok ? diag_i2c_le16(&raw[4]) : 0);
    debug_uart1_log(" raw=");
    debug_uart1_hex_bytes(raw, 6U);
    debug_uart1_log("\r\n");

    memset(raw, 0, sizeof(raw));
    ok = diag_i2c_reg_read(GPIOA, GPIO_PIN_1, GPIOA, GPIO_PIN_0, 0x6BU, QMI8658_REGISTER_WHO_AM_I, raw, 1U);
    debug_uart1_log("[APP][SENSORVAL] qmi8658 id=0x");
    debug_uart1_hex8(raw[0]);
    debug_uart1_log(" id_ok=");
    debug_uart1_u32(ok);
    memset(raw, 0, sizeof(raw));
    ok = diag_i2c_reg_read(GPIOA, GPIO_PIN_1, GPIOA, GPIO_PIN_0, 0x6BU, QMI8658_REGISTER_TEMPERATURE_L, raw, 14U);
    debug_uart1_log(" data_ok=");
    debug_uart1_u32(ok);
    debug_uart1_log(" temp_x100=");
    debug_uart1_i32(ok ? (diag_i2c_le16(&raw[0]) * 100 / 256) : 0);
    debug_uart1_log(" acc=");
    debug_uart1_i32(ok ? diag_i2c_le16(&raw[2]) : 0);
    debug_uart1_log(",");
    debug_uart1_i32(ok ? diag_i2c_le16(&raw[4]) : 0);
    debug_uart1_log(",");
    debug_uart1_i32(ok ? diag_i2c_le16(&raw[6]) : 0);
    debug_uart1_log(" gyro=");
    debug_uart1_i32(ok ? diag_i2c_le16(&raw[8]) : 0);
    debug_uart1_log(",");
    debug_uart1_i32(ok ? diag_i2c_le16(&raw[10]) : 0);
    debug_uart1_log(",");
    debug_uart1_i32(ok ? diag_i2c_le16(&raw[12]) : 0);
    debug_uart1_log("\r\n");

    memset(raw, 0, sizeof(raw));
    ok = diag_i2c_reg_read(GPIOA, GPIO_PIN_2, GPIOA, GPIO_PIN_3, QMC6309_IIC_ADDR, QMC6309_CHIP_ID_REG, raw, 9U);
    debug_uart1_log("[APP][SENSORVAL] qmc6309 id=0x");
    debug_uart1_hex8(raw[0]);
    debug_uart1_log(" ok=");
    debug_uart1_u32(ok);
    debug_uart1_log(" status=0x");
    debug_uart1_hex8(raw[8]);
    debug_uart1_log(" raw_xyz=");
    debug_uart1_i32(ok ? diag_i2c_le16(&raw[1]) : 0);
    debug_uart1_log(",");
    debug_uart1_i32(ok ? diag_i2c_le16(&raw[3]) : 0);
    debug_uart1_log(",");
    debug_uart1_i32(ok ? diag_i2c_le16(&raw[5]) : 0);
    debug_uart1_log(" temp_raw=");
    debug_uart1_i32(ok ? diag_i2c_le16(&raw[7]) : 0);
    debug_uart1_log("\r\n");
}
#endif

static void debug_ble_uart2_log(const char *s)
{
#if APP_ENABLE_BLE_UART2_TX_DIAG
    usart2_send_data((uint8_t *)s, (uint16_t)strlen(s));
#else
    (void)s;
#endif
}

static void app_init_mark(const char *s)
{
    debug_uart1_log(s);
    feed_dog();
}

void RangingMenuContentInit(void)
{
    // OperContent.AngleDispEn    = 0;        // �Ƕ���ʾʹ�ܱ�־��0-���ã�1-����
    // OperContent.AngleDisp      = 0;        // ��ǰ�Ƕ���ʾֵ
    // OperContent.DistanceDispEn = 0;        // ������ʾʹ�ܱ�־��0-���ã�1-����
    OperContent.DistanceDisp   = 0;        // ��ǰ������ʾֵ
    // OperContent.DistUnit       = Meter;    // ���뵥λ���ã�Meter-�ף�Yard-��
    // OperContent.UnitDisp       = UnitDisp_Meter;  // ��λ��ʾ״̬��UnitDisp_Meter-��ʾ�ף�UnitDisp_Yard-��ʾ��
    // OperContent.CrossDisp      = CD_OutsideRing;  // ʮ�ֹ����ʾģʽ��CD_OutsideRing-�⻷
    // OperContent.Key_Sel        = Idle_Sel; // ����ѡ��״̬��Idle_Sel-���У�RangKey_Sel-������ModeKey_Sel-ģʽ��
    // OperContent.RngAction      = Action_Idle;     // ��ද��״̬��Action_Idle-����
    // OperContent.LCD_State      = LcdState_REFRESH; // LCD��ʾ״̬��LcdState_REFRESH-��Ҫˢ��
    // OperContent.ModeState      = Mode_Idle;       // ģʽ״̬��Mode_Idle-����ģʽ
    // OperContent.backlight_mode = BACKLIGHT_RED;     //Ĭ�Ϻ�ɫ��
    // OperContent.brightness     = 1;                 //Ĭ��1%����
    
    BatteryState_Read();       // ��ȡ���״̬��Ϣ
}

/*
Present function executes button-debounce for range key and mode key.
*/
void ButtonDebounce_Handler(void)
{
//    if (OperContent.Key_Sel == RangKey_Sel)
//    {
//        while (RANGE_KEY_STATUS() == PRESSED)
//        {
//        }
//        delay_1ms(DEBOUNCE_TIME);
//        OperContent.Key_Sel = Idle_Sel;
//    }
//    else if (OperContent.Key_Sel == ModeKey_Sel)
//    {
//        while (MODE_KEY_STATUS() == PRESSED)
//        {
//        }
//        delay_1ms(DEBOUNCE_TIME);
//        OperContent.Key_Sel = Idle_Sel;
//    }  
}

//=================================================================================================
/*
Present function adjusts unit state cyclically.
*/
void Unit_Rolling(stOperationContent *pOC)
{
    if (pOC->DistUnit < Meter)
        pOC->DistUnit++;
    else
        pOC->DistUnit = Yard;
    
    /** update unit setting **/
    if (pOC->DistUnit == Meter)
        pOC->UnitDisp = UnitDisp_Meter;
    else
        pOC->UnitDisp = UnitDisp_Yard;    
}

//=================================================================================================
/*
Present function displays content of ranging-menu state and content of idle state.
*/
void Ranging_LCD_Display_Handler(void)
{
  //printf("dist:%d \r\n",Dist_data);
  OLED_Distance_Display(modbus_pack->Dist_data);
  //printf("ȫ��ִ��\r\n");
  //OLED_ON_ALL();
//    if (OperContent.LCD_State != LcdState_IDLE)
//    {
//        LCD_UPDATE();
//        OperContent.LCD_State      = LcdState_IDLE;
//        OperContent.DistanceDispEn = 0;
//        OperContent.GetDistFlag    = 0;
//    }
    
    //    else // ����ʱʮ�ֹ�겻��ʾ���ĵ�
    //    {
    //        if (OperContent.CrossDisp != CD_OutsideRing)
    //        {
    //            OperContent.CrossDisp = CD_OutsideRing;
    //            LCD_UPDATE();
    //        }
    //    }
}

//=================================================================================================
//Power-off section
//=================================================================================================
/*
Present function executes Power-off operation
*/
void PowerOff_Handler(void)
{
    if (PowerOff_Enable)
    {
        if (PowerOffTime_Cnt > PowerOffTime_TH)
        {
            digital_display_clear();
            OperContent.UnitDisp  = UnitDisp_NoShow;
            OperContent.LCD_State = LcdState_REFRESH;
            PowerOffTime_Cnt      = 0;
            HOLD_Config(0);
            LCD_CS_Config(0);
//            delay_1ms(100);
        }
    }
}

void QMC6309_test(void)
{
    #if 1
    uint16_t qmc6309_state;                 // QMC6309������״̬
    float mag_offset[3] = {0};              // �¶���Ĵ�����ƫ��������

    // �ں��㷨��ʼ��
    fusion_ddp(&qmc6309_read_block, &qmc6309_write_reg);

    // ���Դ��룺���ô�����ƫ����
    // for(int8_t i = 0; i < 3; i++)
    // {
    //     main_par->Mag_Offset[i] = 0;
    // }
    // save_config_params(main_par);
    
    // QST�ںϳ�ʼ��
    qmc6309_state = QST_fusion_init(1, mag_offset);  // ʹ���¶���ı���

    // QST_fusion_enable(1);
    
    // �����ʼ��״̬
    switch (qmc6309_state)
    {
        case 0:
            printf("success\r\n");
            break;

        case 1:
            printf("get id fail\r\n");
            break;

        case 2:
            printf("other fail\r\n");
            break;
    }
    
    // IMU״̬����У׼
    // if(main_par->IMU_Param.IMU_State != 1)
    // {
    //   IMU_START = 0;
    //   correcting_imu();
    //   IMU_START = 1;
    // }
    // else
    // {
    //   IMU_START = 1;
    // }

    uint8_t flag;
    
    // cal_mag();

    
    // ������������
    uint8_t array[2] = {0xa2, 0xb2, 0xc2};
    
    #if 0
    // ����ѭ��
    while (1)
    {
        //vIMU_MC3416();
        //magnetic_angle = qmc6309_compass_task();
        //printf("�ų���: %.2f degrees\n", magnetic_angle);
        send_message(0xA1, array, 2);
        //init_sda_exit(SDA_MODE_EXTI);
        delay_1ms(10);
    }
    #endif
    #endif
}

void nvic_config(void)
{
//    nvic_irq_enable(TIMER5_IRQn, 0, 0);
//    nvic_irq_enable(USART2_IRQn, 1, 0);

    //�ж����ȼ��������
    nvic_irq_enable(TIMER5_IRQn, 2, 0);
    nvic_irq_enable(USART1_IRQn, 0, 0);
    //���������жϼ���
    nvic_irq_enable(USART2_IRQn, 1, 0);
}




// ... existing code above ...

// ���ļ�������Ӻ�������
uint8_t Soft_I2C_CheckDevice(uint8_t addr);
uint8_t check_crc(uint8_t *data, uint8_t len, uint8_t crc);

// ... existing code ...



// ���ļ�ĩβ��Ӻ���ʵ��
/**
 * @brief ���I2C�豸��⺯��
 * @param addr �豸��ַ
 * @return 0-�豸���ڣ�1-�豸������
 */
uint8_t Soft_I2C_CheckDevice(uint8_t addr)
{
    // ������Ҫ��������ʵ�����I2Cʵ������д�豸����߼�
    // ͨ����ͨ�������豸��ַ�����ACK��Ӧ���ж��豸�Ƿ����
    Soft_I2C_Start();
    uint8_t ack = 1;
    ack = Soft_I2C_WriteByte(addr);
    Soft_I2C_Stop();
    
    return (ack == 0) ? 0 : 1; // 0��ʾ�豸���ڣ�1��ʾ�豸������
}

/**
 * @brief CRC8У�麯��������SHT40��������
 * @param data ����ָ��
 * @param len ���ݳ���
 * @param crc ���յ���CRCֵ
 * @return 0-CRCУ��ɹ���1-CRCУ��ʧ��
 */
uint8_t check_crc(uint8_t *data, uint8_t len, uint8_t crc)
{
    // SHT40ʹ��CRC8����ʽ��x^8 + x^5 + x^4 + 1 (0x31)
    uint8_t crc_value = 0xFF; // ��ʼֵ
    const uint8_t polynomial = 0x31;
    
    for (uint8_t i = 0; i < len; i++) 
    {
        crc_value ^= data[i];
        for (uint8_t bit = 0; bit < 8; bit++) 
        {
            if (crc_value & 0x80) 
            {
                crc_value = (crc_value << 1) ^ polynomial;
            } 
            else 
            {
                crc_value = (crc_value << 1);
            }
        }
    }
    
    return (crc_value == crc) ? 0 : 1; // 0��ʾCRC��ȷ��1��ʾCRC����
}

// ... existing code below ...




//=================================================================================================
//Hardware_Initial
//=================================================================================================
void MCU_Hardware_InitialSetting(void)
{
//    systick_config();
    
    app_init_mark("[APP][INIT] gpio\r\n");
    GPIO_Init();                    // ��ʼ��GPIO��������
    HOLD_Config(1);                 // ����HOLD����Ϊ�ߵ�ƽ�����ֵ�ع���
    feed_dog();
    delay_1ms(1000);    //����ѹ�ȶ����ԣ�
    feed_dog();
    
    app_init_mark("[APP][INIT] core\r\n");
    nvic_config();      //�����Ҫȷ��������~��
    //MCU_USART1_Init();              // ��ʼ��USART1����ͨ��
    
//     /***************** ������������� *****************/
    ADC_Init();                     // ��ʼ��ADCģ��ת��������δ��֤��
//     /***************** ������������� *****************/
    OLED_Init();                    // OLED��ʾ����ʼ��
    
    TIMER5_Init();                     // ��ʱ����ʼ��
    LED_TIMER3();
    LED_RED_SetBrightness(1);
    LED_GREEN_SetBrightness(0);
    feed_dog();
    
    app_init_mark("[APP][INIT] ble\r\n");
    g_app_keep_ble_from_boot = (g_ble_keep_link != 0U);
    BLE_USART2_Init();
    BLE_Init();                     // ����ģ���ʼ��(�ڲ��� g_ble_keep_link �����Ƿ� reset E104)
    feed_dog();
    
    MCU_USART1_Init();              // ��ʼ��USART1����ͨ��
    debug_uart1_log("\r\n[APP] usart1 pa4/pa5 ok\r\n");
    debug_uart1_log(g_app_keep_ble_from_boot ? "[APP] ble=keep\r\n" : "[APP] ble=init\r\n");
#if APP_ENABLE_SENSOR_UART1_DIAG
    debug_sensor_pin_scan();
#endif
		
    // IIC_MC3416
    app_init_mark("[APP][INIT] mc3416\r\n");
    I2C_GPIO_Config();
    MC3416_Init();
    feed_dog();

//    while(1)
//    {
       MC3416_IMU_Task();
//        delay_1ms(500);
//    }
    feed_dog();
    printf("===========================================\r\n");
    
    //����оƬ��ֲ����֤�ɹ���
    app_init_mark("[APP][INIT] qmi8658\r\n");
    QMI8658_IIC_Init();
    feed_dog();
    Angle_Test();
    feed_dog();
    
    // QMC6309 �شŴ�����
    app_init_mark("[APP][INIT] qmc6309\r\n");
    bsp_i2c_init();
    qmc6309_init();
    feed_dog();
    printf("===========================================\r\n");
    QMC6309_test();
    feed_dog();
    printf("===========================================\r\n\r\n");
    
    #if 1
    //��ʪ�ȴ�����
    // ��ʼ�����I2C
    app_init_mark("[APP][INIT] sht40\r\n");
    Soft_I2C_Init();
    delay_1ms(10);
    feed_dog();
    
    /* USER CODE BEGIN 1 */
    uint16_t num = 0;                   // ѭ��������
    uint8_t writeData[1] = {0xFD};      // SHT40д������ - �߾���ģʽ
    uint8_t readData[6] = {0};          // SHT40��ȡ���ݻ�����
    uint16_t Temp = 0, Humi = 0;        // �¶Ⱥ�ʪ��ԭʼֵ
    double Temperature = 0;             // �������¶�ֵ
    double Humidity = 0;                // ������ʪ��ֵ
    /* USER CODE END 1 */
    
    // ���ȼ��SHT40�Ƿ����
    if(Soft_I2C_CheckDevice(SHT40_ADDR << 1) == 0) 
    {
        printf("SHT40 �豸���ɹ�\r\n");
    } 
    else 
    {
        printf("SHT40 �豸δ�ҵ���ͨ��ʧ��\r\n");
    }
    delay_1ms(10);
    feed_dog();
    
    // ʹ�����I2C��SHT40���Ͳ�������
    if(Soft_I2C_Write(SHT40_ADDR<<1, writeData, 1) != 0) 
    {
        printf("SHT40 д����ʧ��\r\n");
//        while(1);
    }
    
    delay_1ms(10); // �ȴ�������ɶ�ȡ���� 10ms����
    feed_dog();
   
    // ʹ�����I2C��SHT40��ȡ��������
    if(Soft_I2C_Read(SHT40_ADDR<<1, readData, 6) != 0) 
    {
        printf("SHT40 ������ʧ��\r\n");
//        while(1);
    }
    
    // ��ӡԭʼ�������ڵ���
    printf("ԭʼ����: ");
    for(int i = 0; i < 6; i++) 
    {
        printf("%02X ", readData[i]);
    }
    printf("\r\n");
    
//     // ���CRCУ��   �� �����Ҫ���ݴ�С�˽���CRC-8У����㡣 ��
//     if(!check_crc(&readData[0], 2, readData[2]) || 
//        !check_crc(&readData[3], 2, readData[5])) 
//     {
//         printf("CRCУ��ʧ��\r\n");
//     }
//    
    // �����¶Ⱥ�ʪ��ֵ
    uint16_t temp_raw = (readData[0] << 8) | readData[1];
    uint16_t humi_raw = (readData[3] << 8) | readData[4];
//    
    Temperature = -45 + 175 * (temp_raw / 65535.0);
    Humidity = -6 + 125 * (humi_raw / 65535.0);
//    
    // ת��Ϊ������ʽ���Ŵ�10����
    Temp = (uint16_t)(Temperature * 10);
    Humi = (uint16_t)(Humidity * 10);
//    
    printf("SHT40 ���Խ��:\r\n");
    printf("�¶�: %.2f ���϶�\r\n", Temperature);
    printf("ʪ��: %.2f %%RH\r\n", Humidity);
    feed_dog();
//   delay_1ms(1000);
   #endif
    
    #if 1
    // BMP388 ѹ��������
    // /* USER CODE BEGIN 2 */
    /* ��ʼ��ѹ�������� */
    app_init_mark("[APP][INIT] bmp388\r\n");
    BMP388_I2C_GPIO_Config();
    delay_1ms(10);
    feed_dog();
    
    uint8_t u8RegData = 0;
    PRESS_EN_SENSOR_TYPY enPressureType;            // ѹ������������ö�ٱ���
    int32_t s32PressureVal = 0, s32TemperatureVal = 0, s32AltitudeVal = 0;  // ѹ�����¶ȡ�����ֵ����

    pressSensorInit(&enPressureType);               // ����ѹ����������ʼ������
    feed_dog();
    
    /* ��鴫�������� */
    if (PRESS_EN_SENSOR_TYPY_BMP388 == enPressureType)  // �ж��Ƿ�ΪBMP388������
    {
        printf("Pressure sensor is BMP388\n");      // ���������������Ϣ
    }
    else
    {
        printf("Pressure sensor NULL\n");           // ���������δʶ����Ϣ
    }
    
    printf("\r\n /-------------------------------------------------------------/\r\n ");  // ����ָ���

    /* ��ȡ���ִ�������WHO_AM_I�Ĵ��� */
    printf("\n\r who am I  \r\n");                  // �������
    
    /* ��ȡDF-BMP388��WHO_AM_I�Ĵ��� */
    u8RegData = BMP388_SCCB_ReadReg(0x76 << 1, BMP388_REG_ADD_WIA);
    printf("\n\r 77  DF-BMP388 WAI 0x%02x \r\n", u8RegData); // ����ֵ: 0x50 - ���DF-BMP388��IDֵ
    u8RegData = 0;                                  // ����Ĵ������ݱ���
    
    /* ��ȡW-BMP388��WHO_AM_I�Ĵ��� */
    u8RegData = BMP388_SCCB_ReadReg(0x77 << 1, BMP388_REG_ADD_WIA);
    printf("\n\r 76 W-BMP388 WAI 0x%02x \r\n", u8RegData); // ����ֵ: 0x50 - ���W-BMP388��IDֵ
    /* USER CODE END 2 */
    delay_1ms(500);
    feed_dog();

//    while(1)
    {
        /* USER CODE BEGIN 3 */
        /* ��ȡ���������� */
    pressSensorDataGet(&s32TemperatureVal, &s32PressureVal, &s32AltitudeVal);  // ��ȡ���������ݣ��¶ȡ�ѹ�������Σ�
        
        /* ��ӡ���������� */
        printf("\r\n Pressure: %.2f  Altitude: %.2f Temperature: %.1f\r\n",  // ��ʽ���������������
                (float)s32PressureVal /100,       // ѹ��ֵ����100ת��ΪhPa��λ
                (float)s32AltitudeVal / 100,       // ����ֵ����100ת��Ϊ�׵�λ
                (float)s32TemperatureVal / 100);   // �¶�ֵ����100ת��Ϊ���϶ȵ�λ
        
        /* ��ʱ200ms */
        delay_1ms(1000);                                 // ��ʱ200ms���������ݸ���Ƶ��
        feed_dog();
    }

    #endif
#if APP_ENABLE_SENSOR_UART1_DIAG
    {
        uint8_t sht_cmd[1] = {0xFD};
        uint8_t sht_raw[6] = {0};
        uint8_t sht_present = Soft_I2C_CheckDevice(SHT40_ADDR << 1);
        uint8_t sht_wr = Soft_I2C_Write(SHT40_ADDR << 1, sht_cmd, 1);
        uint8_t sht_rd = 1U;
        uint8_t sht_crc_t = 1U;
        uint8_t sht_crc_h = 1U;
        if (sht_wr == 0U) {
            delay_1ms(10);
            sht_rd = Soft_I2C_Read(SHT40_ADDR << 1, sht_raw, 6);
            if (sht_rd == 0U) {
                sht_crc_t = check_crc(&sht_raw[0], 2, sht_raw[2]);
                sht_crc_h = check_crc(&sht_raw[3], 2, sht_raw[5]);
            }
        }
        debug_uart1_log("[APP][SENSOR] boot sht40 present=");
        debug_uart1_u32(sht_present);
        debug_uart1_log(" wr=");
        debug_uart1_u32(sht_wr);
        debug_uart1_log(" rd=");
        debug_uart1_u32(sht_rd);
        debug_uart1_log(" raw=");
        debug_uart1_hex_bytes(sht_raw, 6U);
        debug_uart1_log(" crc=");
        debug_uart1_u32(sht_crc_t);
        debug_uart1_log("/");
        debug_uart1_u32(sht_crc_h);
        debug_uart1_log("\r\n");

        u8RegData = BMP388_SCCB_ReadReg(0x76 << 1, BMP388_REG_ADD_WIA);
        debug_uart1_log("[APP][SENSOR] boot bmp388 wai76=0x");
        debug_uart1_hex8(u8RegData);
        u8RegData = BMP388_SCCB_ReadReg(0x77 << 1, BMP388_REG_ADD_WIA);
        debug_uart1_log(" wai77=0x");
        debug_uart1_hex8(u8RegData);
        u8RegData = BMP388_SCCB_ReadReg(I2C_ADD_BMP388, BMP388_REG_ADD_WIA);
        debug_uart1_log(" active=0x");
        debug_uart1_hex8(u8RegData);
        debug_uart1_log("\r\n");

        debug_sensor_values_once();
    }
#endif
    app_init_mark("[APP][INIT] done\r\n");
}


/**
 * @brief 实时读取环境传感器(SHT40温湿度 + BMP388气压/海拔), 返回实际值(未缩放).
 * @note  传感器在 MCU_Hardware_InitialSetting() 中已完成 GPIO/init, 这里仅触发一次采样读取.
 *        返回结构体字段为实际物理量: altitude(m) / temperature(℃) / humidity(%) / pressure(Pa)。
 *        send_scope_to_app_protocol() 内部再做 ×10/+100 等协议缩放。
 */
scope_to_app_protocol_ts read_env_sensors_now(void)
{
    scope_to_app_protocol_ts env;
    bool sht40_valid = false;
#if APP_ENABLE_SENSOR_UART1_DIAG
    static uint8_t sensor_read_diag_count = 0U;
    uint8_t diag_sht_wr = 1U;
    uint8_t diag_sht_rd = 1U;
    uint8_t diag_sht_crc_t = 1U;
    uint8_t diag_sht_crc_h = 1U;
    uint8_t diag_sht_raw[6] = {0};
    uint8_t diag_bmp_wai = 0U;
    int32_t diag_bmp_temp = 0;
    int32_t diag_bmp_press = 0;
    int32_t diag_bmp_alti = 0;
#endif
    // 默认值(读取失败时回退): 0m / 0℃ / 0% / 标准大气压
    env.altitude = 0;
    env.temperature = 0;
    env.humidity = 0;
    env.pressure = 101325;

    /* ---- SHT40: 温度/湿度 ---- */
    {
        uint8_t writeData[1] = {0xFD};      // 高精度测量命令
        uint8_t readData[6] = {0};
        uint8_t sht_wr = Soft_I2C_Write(SHT40_ADDR << 1, writeData, 1);
#if APP_ENABLE_SENSOR_UART1_DIAG
        diag_sht_wr = sht_wr;
#endif
        if (sht_wr == 0)
        {
            delay_1ms(10);                  // 等待转换完成
            uint8_t sht_rd = Soft_I2C_Read(SHT40_ADDR << 1, readData, 6);
#if APP_ENABLE_SENSOR_UART1_DIAG
            diag_sht_rd = sht_rd;
            memcpy(diag_sht_raw, readData, sizeof(diag_sht_raw));
#endif
            if (sht_rd == 0)
            {
                bool all_zero = true;
                bool all_ff = true;
                for (uint8_t i = 0; i < 6; i++) {
                    if (readData[i] != 0x00U) all_zero = false;
                    if (readData[i] != 0xFFU) all_ff = false;
                }

#if APP_ENABLE_SENSOR_UART1_DIAG
                diag_sht_crc_t = check_crc(&readData[0], 2, readData[2]);
                diag_sht_crc_h = check_crc(&readData[3], 2, readData[5]);
#endif
                if (!all_zero && !all_ff &&
                    check_crc(&readData[0], 2, readData[2]) == 0 &&
                    check_crc(&readData[3], 2, readData[5]) == 0)
                {
                    uint16_t temp_raw = (readData[0] << 8) | readData[1];
                    uint16_t humi_raw = (readData[3] << 8) | readData[4];
                    double Temperature = -45 + 175 * (temp_raw / 65535.0);
                    double Humidity    = -6 + 125 * (humi_raw / 65535.0);
                    if (Humidity < 0)   Humidity = 0;
                    if (Humidity > 100) Humidity = 100;
                    env.temperature = (int16_t)Temperature;     // ℃
                    env.humidity    = (uint16_t)Humidity;       // %
                    sht40_valid = true;
                }
            }
        }
    }

    /* ---- BMP388: 气压/海拔 ---- */
    {
        int32_t s32Temp = 0, s32Press = 0, s32Alti = 0;
#if APP_ENABLE_SENSOR_UART1_DIAG
        diag_bmp_wai = BMP388_SCCB_ReadReg(I2C_ADD_BMP388, BMP388_REG_ADD_WIA);
#endif
        pressSensorDataGet(&s32Temp, &s32Press, &s32Alti);  // 温度×100 / 气压(Pa) / 海拔(m)×100
#if APP_ENABLE_SENSOR_UART1_DIAG
        diag_bmp_temp = s32Temp;
        diag_bmp_press = s32Press;
        diag_bmp_alti = s32Alti;
#endif
        if (!sht40_valid && s32Temp > -4000 && s32Temp < 8500)
        {
            env.temperature = (int16_t)((s32Temp >= 0) ? ((s32Temp + 50) / 100) : ((s32Temp - 50) / 100));
        }
        if (s32Press > 30000 && s32Press < 120000)
        {
            env.pressure = (uint32_t)s32Press;              // Pa
            if (s32Alti > 0) {
                int32_t alti_m = s32Alti / 100;
                env.altitude = (uint16_t)((alti_m > 6553) ? 6553 : alti_m);  // m
            }
        }
    }

#if APP_ENABLE_SENSOR_UART1_DIAG
    if (sensor_read_diag_count < 16U) {
        debug_uart1_log("[APP][SENSOR] read sht_wr=");
        debug_uart1_u32(diag_sht_wr);
        debug_uart1_log(" rd=");
        debug_uart1_u32(diag_sht_rd);
        debug_uart1_log(" raw=");
        debug_uart1_hex_bytes(diag_sht_raw, 6U);
        debug_uart1_log(" crc=");
        debug_uart1_u32(diag_sht_crc_t);
        debug_uart1_log("/");
        debug_uart1_u32(diag_sht_crc_h);
        debug_uart1_log(" valid=");
        debug_uart1_u32(sht40_valid ? 1U : 0U);
        debug_uart1_log(" bmp_wai=0x");
        debug_uart1_hex8(diag_bmp_wai);
        debug_uart1_log(" t=");
        debug_uart1_i32(diag_bmp_temp);
        debug_uart1_log(" p=");
        debug_uart1_i32(diag_bmp_press);
        debug_uart1_log(" a=");
        debug_uart1_i32(diag_bmp_alti);
        debug_uart1_log(" env_t=");
        debug_uart1_i32((int32_t)env.temperature);
        debug_uart1_log(" env_h=");
        debug_uart1_u32((uint32_t)env.humidity);
        debug_uart1_log(" env_p=");
        debug_uart1_u32(env.pressure);
        debug_uart1_log("\r\n");
        sensor_read_diag_count++;
    }
#endif

    return env;
}


/*
  ��Ҫ�����߼��������
*/
void primary_func_logic(void)
{
    // ��������־λ
    if(flag_Measure==1)
    {
        flag_Measure=0;  // ���������־

        // test_fal_flash_read_single_byte();
        modbus_data_tx(Raning_instruct,1);  // ���Ͳ��ָ��
        delay_1ms(1);  // ��ʱ1ms
        //�������Ͳ�����ݡ� ������Ҫ���� ��
        send_measurement_result_init_data();
    }
    
    //����
    // modbus_pack->Dist_data = 1000;
    // delay_1ms(100);

//    gui_state->dist_display = modbus_pack->Dist_data;  // ������ʾ��������
    gui_state->element_state.dist_display_state = 1;  // ���þ�����ʾ״̬
    gui_state->element_state.compass_display_state = 1;  // ����������ʾ״̬
    gui_state->element_state.angle_display_state = 1;  // ���ýǶ���ʾ״̬
    gui_state->element_state.horizontal_display_state = 1;  // ����ˮƽ������ʾ״̬

    if(OperContent.DistUnit & 0x01)  // ��鵥λ��־����/�룩
    {
        gui_state->element_state.m_yd_state = 0;  // ����Ϊ�׵�λ��ʾ
        gui_state->dist_display = modbus_pack->Dist_data;  // ������ʾ��������
        // printf("gui_state->dist_display:%d ��\r\n",gui_state->dist_display);
    }
    else
    {
        gui_state->element_state.m_yd_state = 1;  // ����Ϊ�׵�λ��ʾ
        gui_state->dist_display = M_Yd(modbus_pack->Dist_data);  // ������ʾ��������
        // printf("gui_state->dist_display:%d YD\r\n",gui_state->dist_display);
    }
    
    //printf("gui_state->dist_display:%d\r\n",gui_state->dist_display);
    primary_func_lcd(gui_state);  // ������Ҫ����LCD��ʾ
}

// ͨ�����߼��������
void common_axis_logic(void)
{
  static uint8_t first_ca=0;
  if(first_ca==0)
  {
    modbus_data_tx(Common_axis,1);
    first_ca=1;
  }
  if(add_vol==1)
  {
    add_vol=0;
    modbus_data_tx(Common_addVol,1);
  }
  if(red_vol==1)
  {
    red_vol=0;
    modbus_data_tx(Common_redVol,1);
  }
    common_axis_lcd(gui_state);
}

extern void Serial_measure_com1_Protocol(void);
extern volatile uint16_t adc_value[2]; // �洢ADCת����������飬2��ͨ��������[0]������ֵ��[1]�ǵ�����
void ble_detection(void);
void brigthness_swit(void);

#ifndef APP_UART1_MAIN_AA_TEST
#define APP_UART1_MAIN_AA_TEST 0
#endif

#ifndef APP_UART1_MAIN_AA_PERIOD
#define APP_UART1_MAIN_AA_PERIOD 20000U
#endif

static void app_uart1_main_aa_test_process(void)
{
#if APP_UART1_MAIN_AA_TEST
    g_app_uart1_main_aa_tick++;
    if (g_app_uart1_main_aa_tick >= APP_UART1_MAIN_AA_PERIOD) {
        g_app_uart1_main_aa_tick = 0;
        usart1_send_byte(0xAAU);
        usart1_send_byte(0xAAU);
        g_app_uart1_main_aa_tx_count += 2U;
    }
#endif
}

void Handctrl_RangingMenu_MainLoop(void)
{
    /** Ranging menu initialization **/
    app_init_mark("[APP][MENU] enter\r\n");
    RangingMenuContentInit();        // ��ʼ�����˵�����
    app_init_mark("[APP][MENU] content\r\n");
    uint8_t MODE_key_count=0;        // MODE��������������������ģʽ�л�
    // g_data_manager = get_data_manager();  // ����ϵͳ����
    
    // ���������߼��������ȳ��Դ�flash���أ����ʧ�����ʼ��Ĭ�ϲ���
    app_init_mark("[APP][MENU] param\r\n");
    if(param_manager_init() == -1)  // ��ʼ��Ĭ�ϲ�������
    {
        printf("param_manager_init() failed! Using default parameters.\r\n");
        // param_manager_init();  // ��ʼ��Ĭ�ϲ�������
        
        // g_param_config.backlight_mode = BACKLIGHT_RED;
        // g_param_config.brightness = 10;
//        ͬ����OperContent
        // param_sync_to_opercontent();
        // param_sync_to_opercontent();

        param_save_to_flash();  // ����Ĭ�ϲ�����flash

        param_manager_init();  // ��ʼ��Ĭ�ϲ�������    ����һ����¼���ǳ���д��ɹ�����ȡʧ�ܣ�����ͳɹ��� ���̺���û��������⡣��
    }
    app_init_mark("[APP][MENU] param-ok\r\n");

    // memset(&g_param_config, 0, sizeof(stParamConfig));
    // // memset(&OperContent, 0, sizeof(stOperationContent));
    // param_sync_to_config();  // ͬ��OperContent��g_param_config

#if 0
    // ��ӡ�ṹ������
    printf("=== g_param_config �ṹ������ ===\r\n");
    printf("DistUnit: %d\r\n", g_param_config.DistUnit);
    printf("UnitDisp: %d\r\n", g_param_config.UnitDisp);
    printf("CrossDisp: %d\r\n", g_param_config.CrossDisp);
    printf("ModeState: %d\r\n", g_param_config.ModeState);
    printf("backlight_mode: %d\r\n", g_param_config.backlight_mode);
    printf("brightness: %d\r\n", g_param_config.brightness);
    printf("=============================\r\n\r\n");

    // ��ӡ�ṹ������
    printf("=== OperContent �ṹ������ ===\r\n");
    printf("AngleDispEn: %d\r\n", OperContent.AngleDispEn);
    printf("AngleDisp: %d\r\n", OperContent.AngleDisp);
    printf("DistanceDispEn: %d\r\n", OperContent.DistanceDispEn);
    printf("DistanceDisp: %d\r\n", OperContent.DistanceDisp);
    printf("DistUnit: %d\r\n", OperContent.DistUnit);
    printf("UnitDisp: %d\r\n", OperContent.UnitDisp);
    printf("CrossDisp: %d\r\n", OperContent.CrossDisp);
    printf("Key_Sel: %d\r\n", OperContent.Key_Sel);
    printf("RngAction: %d\r\n", OperContent.RngAction);
    printf("LCD_State: %d\r\n", OperContent.LCD_State);
    printf("ModeState: %d\r\n", OperContent.ModeState);
    printf("backlight_mode: %d\r\n", OperContent.backlight_mode);
    printf("brightness: %d\r\n", OperContent.brightness);
    printf("=============================\r\n");
#endif
    
    // ����ʱ����Ӧ��flash�е���������  �����·�װһ��API�������жϿ���֮��flash��ȡ�����ݸ��µ������������У���Ӧ���������һ����ʼ��~  �ⲿ���п���Ҫ��������ͼ����
    app_init_mark("[APP][MENU] backlight\r\n");
    backlight_control(OperContent.backlight_mode);
    app_init_mark("[APP][MENU] ble-transparent\r\n");
    
    /*
     * E104 mode and baud are persistent. Keep PA9 high for transparent mode
     * and do not re-enter AT configuration here; otherwise user/app frames can
     * be mixed with AT replies and the transparent channel stalls.
     */
    BLE_MOD_HIGH;
    debug_uart1_log("[APP] ble=skip_at\r\n");
    feed_dog();
    debug_uart1_log(run_mode == 0U ? "[APP] mode=independent\r\n" : "[APP] mode=background\r\n");

    while (1)                        // ��ѭ������������
    {
        g_handctrl_loop_count++;
        app_uart1_main_aa_test_process();
        upgrade_service_process();
			
			 Serial_measure_com1_Protocol(); //����1 ��ѭ��
			
        // �����������״̬
        ble_detection();
        
        // �������
        if(run_mode==0)              // ����ģʽ��0������ģʽ��1����̨ģʽ��
        {
            primary_func_logic();     // ִ����Ҫ�����߼�����
            
					
            if(RANGE_key_state.key_up==1)  // RANGE���ͷ��¼����
            {
                power_count=0;          // ���õ�Դ�����������ߣ�
                RANGE_key_state.key_up=0;    // �������״̬
                flag_Measure=1;         // ���ò�����־         //�� Ϊʲô��������֮���޷���ࣿ���ⲻ���� ��
            //    printf("RANG���������ش���!\r\n");
            }
            
            if(UP_key_state.key_short==1)    // UP���ͷ��¼����    �����л�
            {
                power_count=0;          // ���õ�Դ����
                UP_key_state.key_short=0;       // �������״̬
                // printf("UP�����̰�!\r\n");
                
                //�����л�
                brigthness_swit();
            }

						
            if(UP_key_state.key_long==1)    // UP�������¼����     �л���λ
            {
                power_count=0;          // ���õ�Դ����
                UP_key_state.key_long=0;       // �������״̬
                // g_data_manager->Unit = (~g_data_manager->Unit) & 0x01;  //��λ�л�
                OperContent.DistUnit = (~OperContent.DistUnit) & 0x01;  //��λ�л�
                // printf("UP������������!\r\n");
            }
            
            if(DOWN_key_state.key_up==1)  // DOWN���ͷ��¼����     �����л�
            {
                power_count=0;          // ���õ�Դ����
                DOWN_key_state.key_up=0;     // �������״̬
                // printf("DOWN���������ش���!\r\n");
                
                // �л�����ģʽ
                toggle_backlight_mode();
            }
        }
    }
}

void ble_detection(void)
{
    g_ble_detection_enter_count++;
    extern void ble_health_poll(void);
    ble_health_poll();

    // 代理模式超时检查和喂狗
    extern void upgrade_proxy_check_timeout(void);
    upgrade_proxy_check_timeout();
#if APP_FORCE_USART1_RBNE_DEBUG
    extern void debug_poll_usart1_n32_response(void);
    debug_poll_usart1_n32_response();
#endif
    feed_dog();

    // 处理 IDLE 中断接收的不定长帧（AA 7E 代理帧等）
    extern volatile uint8_t proxy_frame_ready;
    extern volatile uint16_t proxy_frame_len;
    extern uint8_t proxy_frame_buf[];
    extern volatile uint8_t uart1_loop_rx_ready;
    extern volatile uint16_t uart1_loop_rx_len;
    extern volatile uint8_t uart1_loop_rx_buf[];

    if (proxy_frame_ready == 1)
    {
        proxy_frame_ready = 0;

        g_n32_dbg_u2_rx_len = (proxy_frame_len < sizeof(g_n32_dbg_u2_rx_buf)) ?
                              proxy_frame_len : sizeof(g_n32_dbg_u2_rx_buf);
        for (uint16_t i = 0; i < g_n32_dbg_u2_rx_len; i++) {
            g_n32_dbg_u2_rx_buf[i] = proxy_frame_buf[i];
        }
        g_n32_dbg_u2_rx_count++;

#if APP_BLE_RX_DISPATCH_IN_MAIN
        app_ble_cmd_dispatch(proxy_frame_buf, proxy_frame_len);
        proxy_frame_len = 0;
#elif APP_ENABLE_BLE_UART1_LOOPBACK_TEST
        /*
         * Loopback test follows the normal project style: ISR only fills
         * proxy_frame_buf and sets proxy_frame_ready; main loop forwards it.
         */
        g_ble_to_uart1_last_len = proxy_frame_len;
        g_ble_to_uart1_forward_count++;
        usart1_send_data(proxy_frame_buf, proxy_frame_len);
        proxy_frame_len = 0;
#else
#if APP_ENABLE_UART1_U2RX_DIAG
        {
            // UART1 is shared with N32, keep this disabled during upgrade tests.
            extern void usart1_send_byte(uint8_t byte);
            const char *msg = "\r\n[U2RX-IDLE] ";
            while (*msg) usart1_send_byte(*msg++);

            static const char hex[] = "0123456789ABCDEF";
            uint16_t print_len = (proxy_frame_len < 64) ? proxy_frame_len : 64;
            for (uint16_t i = 0; i < print_len; i++) {
                usart1_send_byte(hex[proxy_frame_buf[i] >> 4]);
                usart1_send_byte(hex[proxy_frame_buf[i] & 0xF]);
                usart1_send_byte(' ');
            }
            if (proxy_frame_len > 64) {
                const char *more = "...";
                while (*more) usart1_send_byte(*more++);
            }
            usart1_send_byte('\r');
            usart1_send_byte('\n');
        }
#endif

        // 处理帧
#if APP_ENABLE_N32_BOOT_DIRECT_TEST
        if (is_n32_boot_debug_frame(proxy_frame_buf, proxy_frame_len)) {
            /*
             * Temporary N32 boot debug passthrough:
             * send AA 31..37 frames to UART1 even when proxy mode is not active.
             */
            g_n32_dbg_direct_tx_len = (proxy_frame_len < sizeof(g_n32_dbg_direct_tx_buf)) ?
                                      proxy_frame_len : sizeof(g_n32_dbg_direct_tx_buf);
            for (uint16_t i = 0; i < g_n32_dbg_direct_tx_len; i++) {
                g_n32_dbg_direct_tx_buf[i] = proxy_frame_buf[i];
            }
            g_n32_dbg_direct_tx_count++;
            usart1_send_data(proxy_frame_buf, proxy_frame_len);
        } else
#endif
        if (proxy_frame_len >= 11 && proxy_frame_buf[0] == 0xAA && proxy_frame_buf[1] == 0x7E) {
            (void)parse_ble_protocol(proxy_frame_buf, proxy_frame_len);
        } else if (upgrade_proxy_is_active()) {
            for (uint16_t i = 0; i < proxy_frame_len; i++) {
                (void)upgrade_proxy_rx_ble_byte(proxy_frame_buf[i]);
            }
        }

        proxy_frame_len = 0;  // 重置接收缓冲
#endif
    }

#if APP_ENABLE_BLE_UART1_LOOPBACK_TEST
    if (uart1_loop_rx_ready == 1U)
    {
        uint16_t len = uart1_loop_rx_len;
        uart1_loop_rx_ready = 0U;
        g_uart1_to_ble_last_len = len;
        g_uart1_to_ble_forward_count++;
        usart2_send_data((uint8_t *)uart1_loop_rx_buf, len);
        uart1_loop_rx_len = 0U;
    }
#endif

    if(ble_usart2_rx_complete == 1)
    {
        ble_usart2_rx_complete = 0;
        (void)parse_ble_protocol(usart2_rx_buffer, ble_usart2_rx_length);
        memset(usart2_rx_buffer, 0, sizeof(usart2_rx_buffer));
        ble_usart2_rx_index = 0;
        ble_usart2_rx_length = 0;
    }
#if 0

        if(ble_usart2_rx_complete == 1)     // �����������
        {
            ble_usart2_rx_complete = 0;
            
            // �������ݳ����Զ�����Э��
            uint8_t result = parse_ble_protocol(usart2_rx_buffer, ble_usart2_rx_length);
            // uint8_t result;
            
            // if (result == 0) 
            // {
            //     // �����ɹ�������ȷ�ϻظ�
            //     send_response_protocol(0x01); // ���ճɹ�
            // } 
            // else 
            // {
            //     // ����ʧ�ܣ����ʹ���ظ�
            //     send_response_protocol(0x00); // ����ʧ��
            //     // printf("Э�����ʧ�ܣ�������: %d\r\n", result);
            // }

            // ��ս��ջ�����
            memset(usart2_rx_buffer, 0, sizeof(usart2_rx_buffer));
            ble_usart2_rx_length = 0;
        }
            
#if 0
            // ���Է������� - ѭ���������Э��
            static uint32_t test_send_timer = 0;
            static uint8_t protocol_index = 0;
            // static void *protocol = NULL;

            delay_1ms(1000);

            // if (++test_send_timer >= 1000)  // ÿ1000��ѭ������һ��
            {
                test_send_timer = 0;
                
                switch (protocol_index)
                {
                    case 0:
                        // send_command_protocol(get_send_command_protocol_addr());
                        // protocol = get_scope_type_protocol_addr();
                        // usart2_send_data((uint8_t *)protocol, 11);
                        send_scope_type_init_data();
                        // printf("���ͷ���ָ��Э��\r\n");
                        break;
                    case 1:
                        // send_bluetooth_protocol(get_bluetooth_protocol_addr());
                        // protocol = get_default_scope_to_app_protocol();
                        // usart2_send_data((uint8_t *)protocol, 20);
                        send_scope_to_app_init_data();
                        // printf("��������Э��\r\n");
                        break;
                    case 2:
                        // send_firearm_config_protocol(get_firearm_config_protocol_addr());
                        // protocol = get_default_measurement_result_protocol();
                        // usart2_send_data((uint8_t *)protocol, 33);
                        send_measurement_result_init_data();
                        // printf("����ǹ֧����Э��\r\n");
                        break;
                    case 3:
                        send_response_protocol(0x01);   //���Э�������һ��Э���ƺ��г�ͻ����������11�ֽڡ�     
                        // printf("���ͻظ�Э��\r\n");
                        break;
                }
                
                protocol_index = (protocol_index + 1) % 4;  // ѭ���������Э��
            }
#endif
#endif
}

void brigthness_swit(void)      //��������������Ż� ����Ҫ�Ĳ���ȥ����~��
{
    if(OperContent.backlight_mode == BACKLIGHT_RED || OperContent.backlight_mode == BACKLIGHT_GREEN)
    {
        // ��������ѭ���л�
        static uint8_t brightness_level = 0; // ���ȵ�λ��0,1,2     �� ���У����Ǵ��ڿ���֮���ڵڶ����ȳ��ְ����²ŵ�������ȡ� ��
        static uint8_t initialized = 0;      // ��ʼ����־

        // OperContent.brightness += 10;
        
    //    printf("OperContent.brightness = %d\r\n", OperContent.brightness);
        
        // if(OperContent.brightness > 22)
        // {
        //     OperContent.brightness = 1;
        // }
        
        // �״�����ʱ�����ݵ�ǰ����ֵȷ����ʼ��λ
        if(!initialized)
        {
            initialized = 1;
            // ȷ����ǰ���ȶ�Ӧ�ĵ�λ
            if(OperContent.brightness <= 10) 
            {
                brightness_level = 0;  // �����ȵ�λ
            }
            else if(OperContent.brightness <= 20)
            {
                brightness_level = 1;  // �����ȵ�λ
            }
            else
            {
                brightness_level = 2;  // �����ȵ�λ
            }
        }

        brightness_level = (brightness_level + 1) % 3; // ѭ���л�0->1->2->0...
        
        // ���ö�Ӧ������ֵ
        switch(brightness_level)
        {
            case 0:
                OperContent.brightness = 1;  // �����ȵ�λ
                break;
            case 1:
                OperContent.brightness = 11;  // �����ȵ�λ
                break;
            case 2:
                OperContent.brightness = 21; // �����ȵ�λ
                break;
        }
        
        // Ӧ����������
        adjust_backlight_brightness();
        
//        printf("OperContent.brightness = %d (Level: %d)\r\n", OperContent.brightness, brightness_level);
    }
}
