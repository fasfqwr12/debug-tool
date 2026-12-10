#include "USART_API.h`r`n`r`n#ifndef RANGE_UART1_BAUD`r`n#define RANGE_UART1_BAUD 460800U`r`n#endif`r`n`r`nuint8_t SerailPrintEn = 1;

uint8_t  USART1_RX_Flag = 0;
uint8_t  USART1_RX_BUF[USART_REC_LEN]; //���ջ�����
uint16_t USART1_RX_CNT = 0;            //���յ������ݳ���

uint8_t  USART2_RX_Flag = 0;
uint8_t  USART2_RX_BUF[USART_REC_LEN]; //���ջ�����
uint16_t USART2_RX_CNT = 0;            //���յ������ݳ���

// GPIO_UART1_TX : The GPIO interface is used to configure the USART1 Tx pin.
st_GPIO GPIO_UART1_TX = {
    .port                      = UART_TX_Port,
    .pin_define.Pin            = UART_TX_Pin,
    .pin_define.GPIO_Mode      = GPIO_MODE_AF_PP,
    .pin_define.GPIO_Pull      = NULL,
    .pin_define.GPIO_Slew_Rate = GPIO_SLEW_RATE_FAST,
    .pin_define.GPIO_Current   = GPIO_DS_4MA,
    .pin_define.GPIO_Alternate = UART_AF_N};
// GPIO_UART1_RX : The GPIO interface is used to configure the USART1 Rx pin.
st_GPIO GPIO_UART1_RX = {
    .port                      = UART_RX_Port,
    .pin_define.Pin            = UART_RX_Pin,
    .pin_define.GPIO_Mode      = GPIO_MODE_AF_PP,
    .pin_define.GPIO_Pull      = NULL,
    .pin_define.GPIO_Slew_Rate = GPIO_SLEW_RATE_FAST,
    .pin_define.GPIO_Current   = GPIO_DS_4MA,
    .pin_define.GPIO_Alternate = UART_AF_N};

// Ballistic_UART2_TX : The GPIO interface is used to configure the USART2 Tx pin.
st_GPIO Ballistic_UART2_TX = {
    .port                      = Ballistic_UART_TX_Port,
    .pin_define.Pin            = Ballistic_UART_TX_Pin,
    .pin_define.GPIO_Mode      = GPIO_MODE_AF_PP,
    .pin_define.GPIO_Pull      = NULL,
    .pin_define.GPIO_Slew_Rate = GPIO_SLEW_RATE_FAST,
    .pin_define.GPIO_Current   = GPIO_DS_4MA,
    .pin_define.GPIO_Alternate = Ballistic_UART_TX_AF_N};
// Ballistic_UART2_RX : The GPIO interface is used to configure the USART2 Rx pin.
st_GPIO Ballistic_UART2_RX = {
    .port                      = Ballistic_UART_RX_Port,
    .pin_define.Pin            = Ballistic_UART_RX_Pin,
    .pin_define.GPIO_Mode      = GPIO_MODE_AF_PP,
    .pin_define.GPIO_Pull      = NULL,
    .pin_define.GPIO_Slew_Rate = GPIO_SLEW_RATE_FAST,
    .pin_define.GPIO_Current   = GPIO_DS_4MA,
    .pin_define.GPIO_Alternate = Ballistic_UART_RX_AF_N};

//=================================================================================================
// UART1_structure : The UART interface is used to configure USART1 for communication with the host.
st_USART UART1_structure = {
             .module                   = USART1,
             .type.BaudRate            = RANGE_UART1_BAUD,
             .type.WordLength          = USART_WL_8B,
             .type.StopBits            = USART_STPB_1,
             .type.Parity              = USART_PE_NO,
             .type.Mode                = USART_MODE_RX | USART_MODE_TX,
             .type.HardwareFlowControl = USART_HFCTRL_NONE},
         *pUART1_structure = (st_USART *)&UART1_structure;

//=================================================================================================
// UART2_structure : The UART interface is used to configure USART2 for communication with the Ballistic.
st_USART UART2_structure = {
             .module                   = USART2,
             .type.BaudRate            = 115200,
             .type.WordLength          = USART_WL_8B,
             .type.StopBits            = USART_STPB_1,
             .type.Parity              = USART_PE_NO,
             .type.Mode                = USART_MODE_RX | USART_MODE_TX,
             .type.HardwareFlowControl = USART_HFCTRL_NONE},
         *pUART2_structure = (st_USART *)&UART2_structure;

//=================================================================================================
// USART1_TX_DMA : The DMA interface is used to manage the communication settings of DMA_CH4 for the USART1 TX function.
st_DMA USART1_TX_DMA = {
    .DMA_channel         = DMA_CH4,
    .type.PeriphAddr     = NULL,
    .type.Direction      = DMA_DIR_PERIPH_DST,
    .type.PeriphInc      = DMA_PERIPH_INC_MODE_DISABLE,
    .type.MemoryInc      = DMA_MEM_INC_MODE_ENABLE,
    .type.PeriphDataSize = DMA_PERIPH_DATA_WIDTH_BYTE,
    .type.MemDataSize    = DMA_MEM_DATA_WIDTH_BYTE,
    .type.CircularMode   = DMA_CIRCULAR_MODE_DISABLE,
    .type.Priority       = DMA_CH_PRIORITY_HIGHEST,
    .type.Mem2Mem        = DMA_MEM2MEM_DISABLE,
    .type.MemAddr        = NULL,
    .type.BufSize        = NULL,
    .TXCF_flag           = DMA_CH4_TXCF,
    .REMAP_define        = DMA_REMAP_USART1_TX};

//=================================================================================================
// USART2_TX_DMA : The DMA interface is used to manage the communication settings of DMA_CH5 for the USART2 TX function.
st_DMA USART2_TX_DMA = {
    .DMA_channel         = DMA_CH5,
    .type.PeriphAddr     = NULL,
    .type.Direction      = DMA_DIR_PERIPH_DST,
    .type.PeriphInc      = DMA_PERIPH_INC_MODE_DISABLE,
    .type.MemoryInc      = DMA_MEM_INC_MODE_ENABLE,
    .type.PeriphDataSize = DMA_PERIPH_DATA_WIDTH_BYTE,
    .type.MemDataSize    = DMA_MEM_DATA_WIDTH_BYTE,
    .type.CircularMode   = DMA_CIRCULAR_MODE_DISABLE,
    .type.Priority       = DMA_CH_PRIORITY_HIGHEST,
    .type.Mem2Mem        = DMA_MEM2MEM_DISABLE,
    .type.MemAddr        = NULL,
    .type.BufSize        = NULL,
    .TXCF_flag           = DMA_CH5_TXCF,
    .REMAP_define        = DMA_REMAP_USART2_TX};
//=================================================================================================
/**
*\*\name    MCU_USART1_Init
*\*\fun     Initialize USART1 with specified settings.
*\*\return  none
**/
void MCU_USART1_Init(void)
{
    NVIC_InitType NVIC_InitStructure;

    /* DMA clock enable */
    RCC_AHB_Peripheral_Clock_Enable(RCC_AHB_PERIPH_DMA);
    /* Enable GPIO clock */
    RCC_AHB_Peripheral_Clock_Enable(RCC_AHB_PERIPH_GPIOA);
    RCC_APB2_Peripheral_Clock_Enable(RCC_APB2_PERIPH_AFIO);
    /* Enable USARTy and USARTz Clock */
    RCC_APB2_Peripheral_Clock_Enable(RCC_APB2_PERIPH_USART1);

    /* Initialize GPIO_InitStructure */
    GPIO_Peripheral_Initialize(GPIO_UART1_TX.port, (GPIO_InitType *)&GPIO_UART1_TX.pin_define);
    GPIO_Peripheral_Initialize(GPIO_UART1_RX.port, (GPIO_InitType *)&GPIO_UART1_RX.pin_define);

    /* Configure USART1 */
    USART_Initializes(UART1_structure.module, (USART_InitType *)&UART1_structure.type);

    USART_Interrput_Enable(UART1_structure.module, USART_INT_RXDNE);
//    USART_Interrput_Enable(UART1_structure.module, USART_INT_IDLEF);

    /* Enable USART1 DMA Rx and TX request */
    USART_DMA_Transfer_Enable(UART1_structure.module, USART_DMAREQ_TX);
    UART1_structure.DMA_TX                  = (st_DMA *)&USART1_TX_DMA;
    UART1_structure.DMA_TX->type.PeriphAddr = (uint32_t)&UART1_structure.module->DAT;
    DMAx_Init(USART1_TX_DMA);

    /* Enable the USART Interrupt */
    NVIC_InitStructure.NVIC_IRQChannel                   = USART1_IRQn;
    NVIC_InitStructure.NVIC_IRQChannelPreemptionPriority = 1;
    NVIC_InitStructure.NVIC_IRQChannelSubPriority        = 0;
    NVIC_InitStructure.NVIC_IRQChannelCmd                = ENABLE;
    NVIC_Initializes(&NVIC_InitStructure);

    /* Enable the USART1 */
    USART_Enable(UART1_structure.module);
}

void MCU_USART2_Init(void)
{
    NVIC_InitType NVIC_InitStructure;

    /* DMA clock enable */
    RCC_AHB_Peripheral_Clock_Enable(RCC_AHB_PERIPH_DMA);
    /* Enable GPIO clock */
    RCC_AHB_Peripheral_Clock_Enable(RCC_AHB_PERIPH_GPIOB);
    RCC_APB2_Peripheral_Clock_Enable(RCC_APB2_PERIPH_AFIO);
    /* Enable USART Clock */
    RCC_APB1_Peripheral_Clock_Enable(RCC_APB1_PERIPH_USART2);

    /* Initialize GPIO_InitStructure */
    GPIO_Peripheral_Initialize(Ballistic_UART2_TX.port, (GPIO_InitType *)&Ballistic_UART2_TX.pin_define);
    GPIO_Peripheral_Initialize(Ballistic_UART2_RX.port, (GPIO_InitType *)&Ballistic_UART2_RX.pin_define);

    /* Configure USART2 */
    USART_Initializes(UART2_structure.module, (USART_InitType *)&UART2_structure.type);

    USART_Interrput_Enable(UART2_structure.module, USART_INT_RXDNE);
    USART_Interrput_Enable(UART2_structure.module, USART_INT_IDLEF);

    /* Enable USART2 DMA Rx and TX request */
    USART_DMA_Transfer_Enable(UART2_structure.module, USART_DMAREQ_TX);
    UART2_structure.DMA_TX                  = (st_DMA *)&USART2_TX_DMA;
    UART2_structure.DMA_TX->type.PeriphAddr = (uint32_t)&UART2_structure.module->DAT;
    DMAx_Init(USART2_TX_DMA);

    /* Enable the USART Interrupt */
    NVIC_InitStructure.NVIC_IRQChannel                   = USART2_IRQn;
    NVIC_InitStructure.NVIC_IRQChannelPreemptionPriority = 2;
    NVIC_InitStructure.NVIC_IRQChannelSubPriority        = 0;
    NVIC_InitStructure.NVIC_IRQChannelCmd                = ENABLE;
    NVIC_Initializes(&NVIC_InitStructure);

    /* Enable the USART2 */
    USART_Enable(UART2_structure.module);
}

//=================================================================================================
/**
*\*\name    MCU_USARTxTX_Excute
*\*\fun     Executes a DMA transfer for the UART1.
*\*\param   buf: Pointer to the buffer containing the data to be transferred.
*\*\param   bufsize: Size of the buffer.
*\*\return  none
**/
void MCU_USARTxTX_Excute(uint8_t *buf, uint16_t bufsize)
{
    // Disable the DMA channel
    pUART1_structure->DMA_TX->DMA_channel->CHCFG &= DMA_CHANNEL_DISABLE;

    // Configure the DMA memory address to the specified buffer
    pUART1_structure->DMA_TX->DMA_channel->MADDR = (uint32_t)buf;
    // Set the buffer size for the DMA transfer
    pUART1_structure->DMA_TX->DMA_channel->TXNUM = bufsize;

    // Clear any pending DMA interrupt flags
    DMA->INTCLR = pUART1_structure->DMA_TX->TXCF_flag;

    // Enable the DMA channel to start the transfer
    pUART1_structure->DMA_TX->DMA_channel->CHCFG |= DMA_CHANNEL_ENABLE;
}

void MCU_USART2TX_Excute(uint8_t *buf, uint16_t bufsize)
{
    // Disable the DMA channel
    pUART2_structure->DMA_TX->DMA_channel->CHCFG &= DMA_CHANNEL_DISABLE;

    // Configure the DMA memory address to the specified buffer
    pUART2_structure->DMA_TX->DMA_channel->MADDR = (uint32_t)buf;
    // Set the buffer size for the DMA transfer
    pUART2_structure->DMA_TX->DMA_channel->TXNUM = bufsize;

    // Clear any pending DMA interrupt flags
    DMA->INTCLR = pUART2_structure->DMA_TX->TXCF_flag;

    // Enable the DMA channel to start the transfer
    pUART2_structure->DMA_TX->DMA_channel->CHCFG |= DMA_CHANNEL_ENABLE;
}

//=================================================================================================
/**
*\*\name    MCU_USARTxTRX_Wait
*\*\fun     Waits until the DMA transfer for UART1 is complete.
*\*\return  none
**/
void MCU_USARTxTRX_Wait(void)
{
    // Waiting for the USART & DMA transfer to complete
    while (RESET == DMA_Flag_Status_Get(DMA, pUART1_structure->DMA_TX->TXCF_flag))
        ;
    while (RESET == USART_Flag_Status_Get(UART1_structure.module, USART_FLAG_TXDE))
        ;
}

void MCU_USART2TRX_Wait(void)
{
    // Waiting for the USART & DMA transfer to complete
    while (RESET == DMA_Flag_Status_Get(DMA, pUART2_structure->DMA_TX->TXCF_flag))
        ;
    while (RESET == USART_Flag_Status_Get(UART2_structure.module, USART_FLAG_TXDE))
        ;
}
//=================================================================================================
int fputc(int ch, FILE *f)
{
    if (SerailPrintEn)
    {
        USART_Data_Send(UART1_structure.module, (uint8_t)ch);
        while (RESET == USART_Flag_Status_Get(UART1_structure.module, USART_FLAG_TXDE))  
            ;
    }
    return ch;
}

