#include "bsp_bluetooth.h"

#include "product_config.h"
#include <string.h>    // ����ַ�������ͷ�ļ�
#include <stddef.h>   // ���NULL����ͷ�ļ�

volatile uint8_t usart2_rx_buffer[RX_BUFFER_SIZE];
volatile uint8_t usart2_tx_buffer[RX_BUFFER_SIZE];
volatile uint16_t usart2_rx_index = 0;
volatile uint8_t usart2_rx_complete = 0;
//͸��ģʽ��־λ
volatile uint16_t ble_usart2_rx_index = 0;
volatile uint8_t ble_usart2_rx_complete = 0;
volatile uint8_t ble_usart2_rx_length = 0;
//��������ģʽ�·�������ͺųɹ���־λ
volatile uint8_t ble_sight_model_sent_success = 0;

/*
 * BLE keep-link flag. Set by APP startup (Template/main.c) when RTC_BKP10 shows
 * an upgrade return (APP_MAGIC). When set, BLE_Init() skips the PA8 reset pulse
 * and ble_config_slave_mode() is skipped, so the live PC GATT link survives.
 * 0 = normal cold boot (full BLE init + AT slave config).
 */
volatile uint8_t g_ble_keep_link = 0;

static void BLE_USART2_InitWithBaud(uint32_t baudrate)  //TX��PB10 RX��PA11  �����������Ƿ����DMA��
{
    /* DMAʱ��ʹ�� */
    rcu_periph_clock_enable(RCU_GPIOB);
    rcu_periph_clock_enable(RCU_USART2);
    /* ��ʼ��GPIO�ṹ�� */
    gpio_af_set(GPIOB, GPIO_AF_7, GPIO_PIN_10);  // ����PC8ΪUSART2_TX���ܣ����ù���7
    gpio_af_set(GPIOB, GPIO_AF_7, GPIO_PIN_11);   // ����PA15ΪUSART2_RX���ܣ����ù���7

    /* configure USART Tx as alternate function push-pull */
    gpio_mode_set(GPIOB, GPIO_MODE_AF, GPIO_PUPD_PULLUP, GPIO_PIN_10);  // ����PB10Ϊ����ģʽ������
    gpio_output_options_set(GPIOB, GPIO_OTYPE_PP, GPIO_OSPEED_10MHZ, GPIO_PIN_10);  // ���������10MHz�ٶ�

    /* configure USART Rx as alternate function push-pull */
    gpio_mode_set(GPIOB, GPIO_MODE_AF, GPIO_PUPD_PULLUP, GPIO_PIN_11);  // ����PB11Ϊ����ģʽ������
    gpio_output_options_set(GPIOB, GPIO_OTYPE_PP, GPIO_OSPEED_10MHZ, GPIO_PIN_11);  // ���������10MHz�ٶ�

    /* USART configuration */
    usart_deinit(USART2);                         // ��λUSART2�Ĵ���
    usart_word_length_set(USART2, USART_WL_8BIT); // ��������λΪ8λ
    usart_stop_bit_set(USART2, USART_STB_1BIT);   // ����ֹͣλΪ1λ
    usart_parity_config(USART2, USART_PM_NONE);   // ����żУ��
    usart_baudrate_set(USART2, baudrate);
    usart_receive_config(USART2, USART_RECEIVE_ENABLE);  // ʹ�ܽ���
    usart_transmit_config(USART2, USART_TRANSMIT_ENABLE); // ʹ�ܷ���
    
    usart_enable(USART2);                         // ʹ��USART2
    
    //ʹ�ܽ����ж�
    usart_interrupt_enable(USART2, USART_INT_RBNE);

    /* Do not wait forever for IDLE before the BLE module sends any byte. */
    for (uint32_t idle_wait = 0U;
         idle_wait < 100000U && RESET == usart_flag_get(USART2, USART_FLAG_IDLE);
         idle_wait++) {
    }
    usart_flag_clear(USART2, USART_FLAG_IDLE);     // ���IDLE��־λ
    usart_interrupt_enable(USART2, USART_INT_IDLE); // ʹ��IDLE�ж�
}

void BLE_USART2_Init(void)
{
    BLE_USART2_InitWithBaud(UPGRADE_BLE_BAUDRATE);
}

/**
 * @brief ͨ��USART2���͵����ֽ�
 * @param data: Ҫ���͵��ֽ�����
 */
void usart2_send_byte(uint8_t data)
{
    usart_data_transmit(USART2, data);
    while(RESET == usart_flag_get(USART2, USART_FLAG_TBE));
}

/**
 * @brief ͨ��USART2������������
 * @param data: Ҫ���͵���������ָ��
 * @param length: ���ݳ���
 */
void usart2_send_data(uint8_t *data, uint16_t length)
{
    for(uint16_t i = 0; i < length; i++)
    {
        usart2_send_byte(data[i]);
    }
}

static void ble_at_clear_rx(void)
{
    usart2_rx_index = 0;
    usart2_rx_complete = 0;
    memset((void *)usart2_rx_buffer, 0, RX_BUFFER_SIZE);
}

#if BLE_UPGRADE_USE_FAST_BAUD
static uint8_t ble_at_wait_ok(uint16_t wait_ms)
{
    while (wait_ms-- > 0U) {
        if (usart2_rx_complete && strstr((char *)usart2_rx_buffer, "+OK") != NULL) {
            return 1U;
        }
        delay_1ms(1);
    }
    return 0U;
}

static uint8_t ble_at_send_ok(const char *cmd, uint16_t wait_ms)
{
    ble_at_clear_rx();
    usart2_send_data((uint8_t *)cmd, (uint16_t)strlen(cmd));
    return ble_at_wait_ok(wait_ms);
}

static void ble_module_reset_delay(uint16_t low_ms, uint16_t ready_ms)
{
    BLE_RTS_HIGH;
    delay_1ms(5);
    BLE_RTS_LOW;
    delay_1ms(low_ms);
    BLE_RTS_HIGH;
    delay_1ms(ready_ms);
    ble_at_clear_rx();
}

static void ble_prepare_fast_baud(void)
{
    if (ble_at_send_ok("AT", 80U)) {
        return;
    }

    BLE_USART2_InitWithBaud(BLE_UPGRADE_BAUDRATE_NORMAL);
    delay_1ms(20);
    if (ble_at_send_ok("AT", 100U)) {
        (void)ble_at_send_ok("AT+BAUD=" BLE_E104_FAST_BAUD_AT_PARAM, 160U);
        ble_module_reset_delay(80U, 700U);
    }

    BLE_USART2_InitWithBaud(UPGRADE_BLE_BAUDRATE);
    delay_1ms(30);
    (void)ble_at_send_ok("AT", 100U);
}
#else
#define ble_prepare_fast_baud() ((void)0)
#endif

/**
 * @brief ��ʼ������ģ���GPIO����
 * 
 * PA9->RTS����    ���
 * PB13->LINK����    ����
 * PA2->WAKE����    ���
 * Px->MOD����     �� Ӳ����Ҫȷ�� ��������WAKEΪMOD�ţ�WAKEӲ�������͵�ƽ�� �������Ų��䡣 ��
 * 
 */
/* ===================================================================
 * BLE connection state poll
 * =================================================================== */

extern uint8_t ble_link_state;

void ble_health_poll(void)
{
    uint8_t link = BLE_LINK_READ;

    ble_link_state = link;
    if (link == 0U)
    {
        ble_sight_model_sent_success = 1U;
    }
    else
    {
        ble_sight_model_sent_success = 0U;
    }
}


void BLE_Init(void)
{
    // ��ʼ������ģ��
    rcu_periph_clock_enable(RCU_GPIOA);
    rcu_periph_clock_enable(RCU_GPIOB);

    gpio_mode_set(BLE_PORT_A, GPIO_MODE_OUTPUT, GPIO_PUPD_PULLUP, BLE_RTS_PIN);
    gpio_output_options_set(BLE_PORT_A, GPIO_OTYPE_PP, GPIO_OSPEED_166MHZ, BLE_RTS_PIN);

    gpio_mode_set(BLE_PORT_A, GPIO_MODE_INPUT, GPIO_PUPD_PULLUP, BLE_LINK_PIN);

    /*
     * Reset E104 via PA8 only on a normal cold boot. When g_ble_keep_link is
     * set (APP was launched by Boot right after a successful upgrade, or any
     * path that must preserve the live PC BLE link), skip the reset pulse so
     * the existing GATT connection is not dropped.
     */
    if (!g_ble_keep_link) {
        BLE_RTS_HIGH;
        BLE_RTS_LOW;
        delay_1ms(10);
        BLE_RTS_HIGH;
    } else {
        BLE_RTS_HIGH;   // keep RTS idle-high, do not pulse reset
    }
}

/**
* @brief ��������Ϊ�ӻ�ģʽ���ȴ�����
* @return 0: �ɹ�, -1: ʧ��
* @note ִ�в���:
* 1. AT+ROLE=0 ѡ��ӻ�ģʽ
* 2. AT+ADV=1 ������ͨ�㲥ģʽ
* 3. �㲥��������Ϊ����
* 4. �ȴ��������ӣ���������͸��ģʽ
*/
int8_t ble_config_slave_mode(void)      // E104-BT5005A �������� ���������ƣ�   ��ͨ��ʧ�ܻ������ɶ�ʱ����Ҫ�������ôӻ�ģʽ�� ����ж�ʶ���Ƿ�һ�´��ڹ㲥ģʽ�� ֻҪ���ú��ˣ��´ο�������Ҫ���ã�Ĭ�Ͽ���Ҳ�ǹ㲥ģʽ���������������ڴ�����ģ� ��
{
    uint8_t retry_count = 0;
    uint8_t at_cmd[20];
    uint8_t response[32];

    if (g_ble_keep_link) {
        return 0;
    }

    ble_prepare_fast_baud();
    
    // ����1: ���ôӻ�ģʽ
    for (retry_count = 0; retry_count < 3; retry_count++) 
    {
        // ��ս��ջ�����
        usart2_rx_index = 0;
        usart2_rx_complete = 0;
        
        // ����AT+ROLE=0ָ��
        strcpy((char*)at_cmd, "AT+ROLE=0");
        usart2_send_data(at_cmd, strlen((char*)at_cmd));
        
        // �ȴ���Ӧ
        delay_1ms(20);
        
        // �����Ӧ
        if (usart2_rx_complete && strstr((char*)usart2_rx_buffer, "+OK") != NULL) 
        {
            //����֮����Ҫ��������ģ��
            BLE_RTS_HIGH;
            BLE_RTS_LOW;
            delay_1ms(20);  // ���ָ�λ�ź��㹻��ʱ��
            BLE_RTS_HIGH;
            delay_1ms(20);  // �ȴ�����ģ���������
            break; // ���óɹ�
        }
        
        if (retry_count == 2) 
        {
            return -1; // ����3�κ�ʧ��
        }
        delay_1ms(50);
    }
    
    // ����2: ������ͨ�㲥ģʽ
    for (retry_count = 0; retry_count < 3; retry_count++) 
    {
        // ��ս��ջ�����
        usart2_rx_index = 0;
        usart2_rx_complete = 0;
        
        // ����AT+ADV=1ָ��
        strcpy((char*)at_cmd, "AT+ADV=1");
        usart2_send_data(at_cmd, strlen((char*)at_cmd));
        
        // �ȴ���Ӧ
        delay_1ms(20);
        
        // �����Ӧ
        if (usart2_rx_complete && strstr((char*)usart2_rx_buffer, "+OK") != NULL) 
        {
            return 0;
//            break; // ���óɹ�
        }
        
        if (retry_count == 2) 
        {
            return -1; // ����3�κ�ʧ��
        }
        delay_1ms(50);
    }
    
    return 0;
}






