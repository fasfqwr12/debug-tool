#include "MCU_HardwareConfig.h"
#include "MiniModule_Rangefinder.h"
#include "n32G430.h"
//#include "TIM_ADC.h"
//int fputc(int ch, FILE* f)
//{
//  
//    USART_Data_Send(USART1, (uint8_t)ch);

//    while(USART_Flag_Status_Get(USART1, USART_FLAG_TXDE) == RESET);

//    return (ch);
//}
//=================================================================================================
extern stSP56622_Parameter SP56622_PARM;
int main(void)
{
    MCU_Hardware_InitialSetting();

    PowerCtrlPin_Config();

    MiniModule_PARM_Initialize();

    MiniModule_Peripheral_Initialize();

    MiniModule_SP56622_Initialize();

    //PowerCtrlPin_Config();
    //TIM_Init();
    //VLaser_Volt2PWM(50600);
   // HV_EN_Config(1);
    MiniModule_OperationMenu_MainLoop();
   
    //printf("OLE OLE~\r\n");
}
//=================================================================================================
