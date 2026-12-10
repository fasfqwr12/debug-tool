#include "MCU_HardwareConfig.h"
//=================================================================================================
uint32_t PageError = 0;

//=================================================================================================
//Hardware_Initial
//=================================================================================================
void MCU_Hardware_InitialSetting(void)
{
    GPIO_Init(); //intialize GPIO
    ADC_Init();  //intialize ADC
    TIM_Init();  //intialize Timer & PWM
    
    //The SPI speed must not exceed 3 MHz before SP56622_Initial_Config.
    MCU_SPI1_Init(SPI_PSC_32); //intialize SPI & set speed to 64MHz/32=2MHz
    //MCU_SPI2_Init(SPI_PSC_32);

    MCU_USART1_Init();         //intialize UART

    HV_EN_Config(0);
}
//=================================================================================================
// MCU_FLASH
//=================================================================================================
void MCU_FLASH_Lock(uint32_t act)
{
    if (act == FLASH_UNLOCK)
    {
        FLASH_Unlock();
        USART_Disable(USART1);
    }
    else if (act == FLASH_LOCK)
    {
        FLASH_Lock();
        USART_Enable(USART1);
    }
}
//=================================================================================================
void MCU_FLASH_Page_Clear(uint32_t page_address)
{
    FLASH_Flag_Status_Clear(FLASH_STS_CLRFLAG);
    PageError = FLASH_One_Page_Erase(page_address);
}
//=================================================================================================
void MCU_FLASH_WriteData(uint32_t address, uint32_t *data, size_t length)
{
    uint32_t u32_length = length / 4;
    if (length % 4)
        u32_length = length / 4 + 1;
    else
        u32_length = length / 4;
    uint32_t WriteFlashBuffer[u32_length];
    memcpy(WriteFlashBuffer, (uint8_t *)data, length);
    for (uint8_t u8Cnt = 0; u8Cnt < u32_length; u8Cnt++)
    {
        PageError = FLASH_Word_Program(address + u8Cnt * 4, WriteFlashBuffer[u8Cnt]);
    }
}
