#pragma once
#include <stdio.h>
#include "n32g430.h"
#include "DMA_API.h"
#include "IO_Power.h"

//=================================================================================================
#define ACCU(Cnt, Margin) (Cnt < Margin - 1 ? Cnt + 1 : 0)

#define USART_REC_LEN 1024                     //@ �����������ֽ���
extern uint8_t  USART1_RX_BUF[USART_REC_LEN]; //���ջ���
extern uint8_t  USART1_RX_Flag;               //
extern uint16_t USART1_RX_CNT;                //���յ������ݳ���

extern uint8_t  USART2_RX_BUF[USART_REC_LEN]; //���ջ���
extern uint8_t  USART2_RX_Flag;               //
extern uint16_t USART2_RX_CNT;                //���յ������ݳ���

typedef enum
{
    UCMDSTATE = 0,
    UPARMSTATE
} euUARTCmdState;

//USART interface
typedef struct
{
    USART_Module  *module; //USARTx address
    USART_InitType type;   //USART Init structure definition
    st_DMA        *DMA_TX; //USART TX DMA struct
    st_DMA        *DMA_RX; //USART RX DMA struct
} st_USART;

void MCU_USART1_Init(void);
void MCU_USARTxTX_Excute(uint8_t *buf, uint16_t bufsize);
void MCU_USARTxTRX_Wait(void);

void MCU_USART2_Init(void);
void MCU_USART2TX_Excute(uint8_t *buf, uint16_t bufsize);
void MCU_USART2TRX_Wait(void);
