#ifndef BSP_USART_H
#define BSP_USART_H

#include "gd32w51x.h"


void MCU_USART1_Init(void);
// ���ļ���ͷ��Ӻ�������
void usart1_send_byte(uint8_t data);
void usart1_send_data(uint8_t *data, uint16_t length);
uint8_t range_proxy_is_active(void);
void range_proxy_poll(void);
uint8_t range_proxy_uart2_rx_byte(uint8_t data);
uint8_t range_proxy_uart2_idle(void);
uint8_t range_proxy_uart2_frame(const uint8_t *data, uint16_t len);
uint8_t range_proxy_uart1_rx_packet(const uint8_t *data, uint16_t len);

#endif 

