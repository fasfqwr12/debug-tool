#ifndef BSP_RANGEFINDER_H
#define BSP_RANGEFINDER_H

#include "gd32w51x.h"
#include "param_management.h"
#include "bsp_key.h"
#include "bsp_bluetooth.h"
#include "bsp_ble_protocol.h"
#include "bsp_gpio.h"
#include "bsp_time.h"
#include "bsp_adc.h"
#include "bsp_bluetooth.h"
#include "bsp_usart.h"
#include "bsp_oled.h"
#include "bsp_spi.h"
#include "modbus_iot.h"
#include "systick.h"
#include "bsp_flash.h"
#include "bsp_data_manager.h"
#include "bsp_general.h"
#include "bsp_ble_protocol.h"
#include "drv_iic.h"
#include "drv_iic_qmc6309.h"
#include "angle_mc3416.h"
#include "qmi8658.h"
#include "qmc6309.h"
#include "fusion_apis.h"


/* USART config */
#define COMn                             1U
#define EVAL_COM0                        USART0
#define EVAL_COM0_CLK                    RCU_USART0

#define EVAL_COM0_TX_PIN                 GPIO_PIN_8
#define EVAL_COM0_RX_PIN                 GPIO_PIN_15

#define EVAL_COM0_GPIO_PORT              GPIOA
#define EVAL_COM0_GPIO_PORT1             GPIOC
#define EVAL_COM0_GPIO_CLK               RCU_GPIOA
#define EVAL_COM0_GPIO_CLK1               RCU_GPIOC
#define EVAL_COM0_TX_AF                  GPIO_AF_10
#define EVAL_COM0_RX_AF                  GPIO_AF_8
/* USART config end */

typedef struct 
{
    struct
    {
        uint8_t dist_display_state  :2;   //0:�ر� 1:��С�� 2:��С��
        uint8_t angle_display_state :2;   //0:�ر� 1:��С�� 2:��С��
        uint8_t m_yd_state :1;            //0:�� 1����
        uint8_t bat_state  :1;            //������ 0:�ر� 1:����
        uint8_t horizontal_display_state :1;  //ˮƽ���뿪�� 0�ر� 1��ʾ
        uint8_t compass_display_state :1;     //ָ���뿪�� 0�ر� 1��ʾ
    }element_state;

    uint16_t dist_display;
    uint16_t angle_display;
    uint16_t bat_display;
    uint16_t horizontal_display;           // ˮƽ������ʾֵ
    uint16_t compass_angle;                // ָ����ƫ���Ƕ�
    
}LCD_STATE;


void MCU_Hardware_InitialSetting(void);
void Handctrl_RangingMenu_MainLoop(void);
void bsp_RunPer10ms(void);
#endif


