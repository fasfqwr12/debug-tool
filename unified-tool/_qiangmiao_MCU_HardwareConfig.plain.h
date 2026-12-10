#pragma once

#include <string.h>
#include <stdint.h>
#include <stdio.h>

#include "n32g430.h"
#include "SPI_API.h"
#include "USART_API.h"
#include "TIM_ADC.h"
#include "IO_Power.h"
#include "USART_API.h"
//-----------------------------------------------------------
//System parameter section
#define FlashBuffer_SIZE    33 //check buffer size
#define MainFlash_Addr      0x08000000
#define MainFlashTotalPages 32
#define PageSize            0x800U
#define UserConfig_Page     (MainFlashTotalPages - 1) //32
#define UserConfig_Addr     MainFlash_Addr + UserConfig_Page *PageSize
#define SYS_STATUS_Addr     UserConfig_Addr

typedef enum
{
    FLASH_UNLOCK = 0,
    FLASH_LOCK   = !FLASH_UNLOCK
} MCU_FLASH_LOCK_ACTION;

//=================================================================================================
//Hardware_Initial
void MCU_Hardware_InitialSetting(void);

// MCU_FLASH
void MCU_FLASH_Lock(uint32_t act);
void MCU_FLASH_Page_Clear(uint32_t page_address);
void MCU_FLASH_WriteData(uint32_t address, uint32_t *data, size_t length);
