#ifndef BSP_BLUETOOTH_H
#define BSP_BLUETOOTH_H

#include "gd32w51x.h"
#include "gd32w51x_gpio.h"
#include "bsp_usart.h"
#include "bsp_time.h"
#include "systick.h"

#define RX_BUFFER_SIZE 60
extern volatile uint8_t usart2_rx_buffer[RX_BUFFER_SIZE];
extern volatile uint8_t usart2_tx_buffer[RX_BUFFER_SIZE];
extern volatile uint16_t usart2_rx_index;
extern volatile uint8_t usart2_rx_complete;

//͸��ģʽ��־λ
extern volatile uint16_t ble_usart2_rx_index;
extern volatile uint8_t ble_usart2_rx_complete;
extern volatile uint8_t ble_usart2_rx_length;

//��������ģʽ�·�������ͺųɹ���־λ
extern volatile uint8_t ble_sight_model_sent_success;

#define BLE_PORT_A GPIOA
#define BLE_PORT_B GPIOB

#define BLE_LINK_PIN GPIO_PIN_9      //PA9 ��ԭ��ͼ��BT_LINK��
#define BLE_MOD_PIN GPIO_PIN_9      //PA9 ��ԭ��ͼ��BT_WAKE��
#define BLE_RTS_PIN GPIO_PIN_8      //PA8

//�궨���װ
#define BLE_RTS_HIGH    gpio_bit_set(BLE_PORT_A, BLE_RTS_PIN)
#define BLE_RTS_LOW     gpio_bit_reset(BLE_PORT_A, BLE_RTS_PIN)

#define BLE_MOD_HIGH    gpio_bit_set(BLE_PORT_A, BLE_MOD_PIN)
#define BLE_MOD_LOW     gpio_bit_reset(BLE_PORT_A, BLE_MOD_PIN)  

#define BLE_LINK_READ   0  //gpio_input_bit_get(BLE_PORT_A, BLE_LINK_PIN)
   

/* FUNCTION DELACLARATION */


void BLE_USART2_Init(void);
void usart2_send_byte(uint8_t data);
void usart2_send_data(uint8_t *data, uint16_t length);

//��ʼ��USART2Ϊ����ģ��ͨ�Žӿ�
void BLE_USART2_Init(void);

//��������
void BLE_Init(void);

/**
* @brief ��������Ϊ�ӻ�ģʽ���ȴ�����
* @return 0: �ɹ�, -1: ʧ��
* @note ִ�в���:
* 1. AT+ROLE=0 ѡ��ӻ�ģʽ
* 2. AT+ADV=1 ������ͨ�㲥ģʽ
* 3. �㲥��������Ϊ����
* 4. �ȴ��������ӣ���������͸��ģʽ
*/
int8_t ble_config_slave_mode(void);

/* FUNCTION DELACLARATION END */

#endif
