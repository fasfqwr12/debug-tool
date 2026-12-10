#include "bsp_bluetooth.h"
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

void BLE_USART2_Init(void)  //TX��PB10 RX��PA11  �����������Ƿ����DMA��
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
    usart_baudrate_set(USART2, 460800U);          // ���ò�����Ϊ460800
    usart_receive_config(USART2, USART_RECEIVE_ENABLE);  // ʹ�ܽ���
    usart_transmit_config(USART2, USART_TRANSMIT_ENABLE); // ʹ�ܷ���
    
    usart_enable(USART2);                         // ʹ��USART2
    
    //ʹ�ܽ����ж�
    usart_interrupt_enable(USART2, USART_INT_RBNE);

    /*wait IDLEF set and clear it*/
   while(RESET == usart_flag_get(USART2, USART_FLAG_IDLE)) {  // �ȴ�IDLE��־λ��λ
   }
    usart_flag_clear(USART2, USART_FLAG_IDLE);     // ���IDLE��־λ
    usart_interrupt_enable(USART2, USART_INT_IDLE); // ʹ��IDLE�ж�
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

/**
 * @brief ��ʼ������ģ���GPIO����
 * 
 * PA9->RTS����    ���
 * PB13->LINK����    ����
 * PA2->WAKE����    ���
 * Px->MOD����     �� Ӳ����Ҫȷ�� ��������WAKEΪMOD�ţ�WAKEӲ�������͵�ƽ�� �������Ų��䡣 ��
 * 
 */
void BLE_Init(void)
{
    // ��ʼ������ģ��
    rcu_periph_clock_enable(RCU_GPIOA);
    rcu_periph_clock_enable(RCU_GPIOB);

    gpio_mode_set(BLE_PORT_A, GPIO_MODE_OUTPUT, GPIO_PUPD_PULLUP, BLE_RTS_PIN);
    gpio_output_options_set(BLE_PORT_A, GPIO_OTYPE_PP, GPIO_OSPEED_166MHZ, BLE_RTS_PIN);

    // LINK��������Ϊ����
    //gpio_mode_set(BLE_PORT_A, GPIO_MODE_INPUT, GPIO_PUPD_NONE, BLE_LINK_PIN);
    // �Ƴ��������ŵ��������ѡ��
    
    // MOD��������Ϊ���
    gpio_mode_set(BLE_PORT_A, GPIO_MODE_OUTPUT, GPIO_PUPD_PULLUP, BLE_MOD_PIN);
    gpio_output_options_set(BLE_PORT_A, GPIO_OTYPE_PP, GPIO_OSPEED_166MHZ, BLE_MOD_PIN);
    
    // BLE_WAKE_HIGH;   // WAKE�ø�
    BLE_MOD_HIGH;    // MODE���ͣ���ʼΪ����ģʽ   
    
    //������λ (ʱ������ô���ģ�ʱ�򱣳�ʱ���ò��ܱ���ȷ��⵽���Լ��ܹ��ȶ�ʹ�õ�ʱ��)
    BLE_RTS_HIGH;
    BLE_RTS_LOW;
    delay_1ms(10);
    BLE_RTS_HIGH;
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




