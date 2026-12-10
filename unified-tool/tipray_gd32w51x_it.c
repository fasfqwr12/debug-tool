/*!
    \file    gd32w51x_it.c
    \brief   interrupt service routines

    \version 2025-01-23, V1.4.0, firmware for GD32W51x
*/

/*
    Copyright (c) 2025, GigaDevice Semiconductor Inc.

    Redistribution and use in source and binary forms, with or without modification, 
are permitted provided that the following conditions are met:

    1. Redistributions of source code must retain the above copyright notice, this 
       list of conditions and the following disclaimer.
    2. Redistributions in binary form must reproduce the above copyright notice, 
       this list of conditions and the following disclaimer in the documentation 
       and/or other materials provided with the distribution.
    3. Neither the name of the copyright holder nor the names of its contributors 
       may be used to endorse or promote products derived from this software without 
       specific prior written permission.

    THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" 
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED 
WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. 
IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, 
INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT 
NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR 
PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, 
WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) 
ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY 
OF SUCH DAMAGE.
*/

#include "gd32w51x_it.h"
#include "bsp_bluetooth.h"
#include "bsp_usart.h"
#include "systick.h"
#include <string.h>

extern uint8_t ble_link_state;

/*!
    \brief      this function handles NMI exception
    \param[in]  none
    \param[out] none
    \retval     none
*/
void NMI_Handler(void)
{
    /* if NMI exception occurs, go to infinite loop */
    while(1) {
    }
}

/*!
    \brief      this function handles HardFault exception
    \param[in]  none
    \param[out] none
    \retval     none
*/
void HardFault_Handler(void)
{
    /* if Hard Fault exception occurs, go to infinite loop */
    while(1){
    }
}

/*!
    \brief      this function handles MemManage exception
    \param[in]  none
    \param[out] none
    \retval     none
*/
void MemManage_Handler(void)
{
    /* if Memory Manage exception occurs, go to infinite loop */
    while(1){
    }
}

/*!
    \brief      this function handles BusFault exception
    \param[in]  none
    \param[out] none
    \retval     none
*/
void BusFault_Handler(void)
{
    /* if Bus Fault exception occurs, go to infinite loop */
    while(1){
    }
}

/*!
    \brief      this function handles UsageFault exception
    \param[in]  none
    \param[out] none
    \retval     none
*/
void UsageFault_Handler(void)
{
    /* if Usage Fault exception occurs, go to infinite loop */
    while(1){
    }
}

/*!
    \brief      this function handles SVC exception
    \param[in]  none
    \param[out] none
    \retval     none
*/
void SVC_Handler(void)
{
    /* if SVC exception occurs, go to infinite loop */
    while(1) {
    }
}

/*!
    \brief      this function handles DebugMon exception
    \param[in]  none
    \param[out] none
    \retval     none
*/
void DebugMon_Handler(void)
{
    /* if DebugMon exception occurs, go to infinite loop */
    while(1) {
    }
}

/*!
    \brief      this function handles PendSV exception
    \param[in]  none
    \param[out] none
    \retval     none
*/
void PendSV_Handler(void)
{
    /* if PendSV exception occurs, go to infinite loop */
    while(1) {
    }
}

/*!
    \brief      this function handles FPU exception
    \param[in]  none
    \param[out] none
    \retval     none
*/
void FPU_IRQHandler(void)
{
    /* if FPU exception occurs, go to infinite loop */
    while(1) {
    }
}

/*!
    \brief      this function handles SysTick exception
    \param[in]  none
    \param[out] none
    \retval     none
*/
void SysTick_Handler(void)
{
//    delay_decrement();
}

/*!
    \brief      This function handles TIMER5 interrupt request.
    \param[in]  none
    \param[out] none
    \retval     none
*/

extern void feed_dog(void);

void TIMER5_IRQHandler(void)
{
    static uint8_t s_count = 0;  // ��̬������������10ms��ʱ
    
    if(SET == timer_interrupt_flag_get(TIMER5, TIMER_INT_UP))   //1ms�ж�
    {
        Handctrl_SystemTimerCnt++;  // �ֱ�����ϵͳ��ʱ����������
        PowerOffTime_Cnt++;         // �ػ�ʱ���������
        
        if (++s_count >= 10)        // ÿ10���жϣ�10ms��ִ��һ��
        {
            s_count = 0;            // ���ü�����
            bsp_RunPer10ms();       // ����10ms���ڴ��������λ��bsp.c��
					  feed_dog();
        }

        /* clear channel 0 interrupt bit */
        timer_interrupt_flag_clear(TIMER5, TIMER_INT_UP);
    }
}


unsigned char boot_cmd_buf[50];
volatile unsigned long recv_cmd_lenth=0;
volatile unsigned char recv_cmd_idle=0;

//���������жϴ������
void USART2_IRQHandler(void)        //����������Ҫ����DMA���з��ͺͽ���ʹ�á���Ŀǰ����ɲ�Ʒ���ܣ������ٸĽ�����
{
    // �����жϴ���
    if (usart_interrupt_flag_get(USART2, USART_INT_FLAG_RBNE) != RESET)
    {
        // ��ȡ���յ�������
        uint8_t received_data = usart_data_receive(USART2);

        if(range_proxy_uart2_rx_byte(received_data))
        {
            return;
        }
        	
			
			  boot_cmd_buf[recv_cmd_lenth++]=received_data;
			  if(recv_cmd_lenth>=50)
				recv_cmd_lenth=0;
				
			
        if(ble_link_state != 0)     //����δ���ӣ�δ����͸��ģʽ
        {
            //����ģʽ�����͸��ģʽ�µı�־λ
            ble_usart2_rx_index = 0;
            ble_usart2_rx_complete = 0;
            
            // ������յ����ֽ�   ��ֹ���������
            if (usart2_rx_index < RX_BUFFER_SIZE)
            {
                // ���������������绻�з����ض��ַ���
                if (received_data == '\n' || received_data == '\r' || received_data == 0x0A)
                {
                    usart2_rx_complete = 1;     //���������־λ�������ݴ����������
                }
                else
                {
                    usart2_rx_buffer[usart2_rx_index++] = received_data;
                }
            }
            else
            {
                // �������������������
                usart2_rx_index = 0;
            }
        }
        else        //�������ӣ�͸��ģʽ
        {
            //͸��ģʽ���������ģʽ�µı�־λ
            usart2_rx_index = 0;
            usart2_rx_complete = 0;
            
            // ������յ����ֽ�  ��ֹ���������
            if (ble_usart2_rx_index < RX_BUFFER_SIZE)   
            {
                // �洢���յ�������
                usart2_rx_buffer[ble_usart2_rx_index++] = received_data;
            }
            else
            {
                // �������������������
                ble_usart2_rx_index = 0;
            }
        }
    }
    
    // �����жϴ������⵽���߿��У�- ��Ҫ�޸Ĳ���
    if (usart_interrupt_flag_get(USART2, USART_INT_FLAG_IDLE) != RESET)
    {
        usart_interrupt_flag_clear(USART2, USART_INT_FLAG_IDLE); // ��������жϱ�־

        if(range_proxy_uart2_idle())
        {
            return;
        }
        
			  recv_cmd_idle=1;
			
        if(ble_link_state == 0)     // �������ӣ�͸��ģʽ
        {
            // ����Ƿ���յ���Ч����
            if(ble_usart2_rx_index > 0)
            {
                // ������ݰ�������
                if(ble_usart2_rx_index >= 5) 
                {
                    // ���֡ͷ (0xFE 0xFF 0xFF 0xFE)
                    if (usart2_rx_buffer[0] == 0xFE && 
                        usart2_rx_buffer[1] == 0xFF && 
                        usart2_rx_buffer[2] == 0xFF && 
                        usart2_rx_buffer[3] == 0xFE) 
                    {
                        // ��ȡ��������
                        uint8_t param_length = usart2_rx_buffer[4];
                        
                        // �����������ݰ����ȣ�֡ͷ4 + ��������1 + ���� + У���1 + ֡β4
                        uint8_t total_length = 4 + 1 + param_length + 1 + 4;
                        
                        // ������ݰ������Ƿ�ƥ��
                        if(ble_usart2_rx_index == total_length)
                        {
                            // ���֡β (0xEF 0xFF 0xFF 0xEF)
                            if (usart2_rx_buffer[total_length - 4] == 0xEF && 
                                usart2_rx_buffer[total_length - 3] == 0xFF && 
                                usart2_rx_buffer[total_length - 2] == 0xFF && 
                                usart2_rx_buffer[total_length - 1] == 0xEF) 
                            {
                                ble_usart2_rx_complete = 1; // ���յ����������ݰ�
                                ble_usart2_rx_length = ble_usart2_rx_index;
                            }
                        }
                    }
                }

                if(range_proxy_uart2_frame((const uint8_t *)usart2_rx_buffer, ble_usart2_rx_index))
                {
                    memset((void *)usart2_rx_buffer, 0, sizeof(usart2_rx_buffer));
                    ble_usart2_rx_length = 0;
                    ble_usart2_rx_complete = 0;
                }
                
                // �������ݰ��Ƿ������������ý�������׼��������һ֡
                ble_usart2_rx_index = 0;
            }
        }
        else        // ����ģʽ
        {
            // �����������δ������ɱ�־����������ɱ�־
            if(usart2_rx_index > 0 && !usart2_rx_complete)
            {
                usart2_rx_complete = 1;
            }
            usart2_rx_index = 0; // ��������׼��������һ֡
        }
    }
}



