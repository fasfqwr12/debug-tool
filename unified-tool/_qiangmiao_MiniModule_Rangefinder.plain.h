#pragma once

#include "MiniModule_SystemConfig.h"

//* PCB option */
//PCB_005
//PCB_012
//PCB_014
//PCB_022
//PCB_024


//* Command Pack option"
//CmdPk_Mavinlens
//CmdPk_iMeter



#include "MiniModule_SystemConfig.h"
#include "SP56622_API.h"
//=================================================================================================

#define	version_Code	3500 //Firmware version code

//=================================================================================================
//paramter for OAA
#define	OAA_VLD_MAX		8000
#define	OAA_VLD_MIN		4200
#define	OAA_VLD_STP		200

//=================================================================================================
//Function definition
//=================================================================================================
//System startup & initialization section
void MiniModule_PARM_Initialize(void);
void MiniModule_SP56622_Initialize(void);
void MiniModule_Peripheral_Initialize(void);
void SystemStatusLoadFromMemory(void);
void SystemStatusSaveToMemory(void);



void SP56622_PARM_Init(stSP56622_Parameter* ptPARM, stSYS_STATUS *ptSYS_STATUS);
void SP56622_PARM_LoadFromSYS_STATUS(stSP56622_Parameter* ptPARM, stSYS_STATUS *ptSYS_STATUS);
void SP56622_StatusParmUpdate(stSP56622_Parameter *stPARM, stSYS_STATUS *ptSTATUS);

//-----------------------------------------------------------
//Battery related section
void BatteryState_Read(void);

//-----------------------------------------------------------
//Opertion Menu
void MiniModule_OperationMenu_MainLoop(void);

//-----------------------------------------------------------
//Ranging Menu
void RangingMenuContentInit(stOperationContent *pOC, stDisplayContent *pDC);
void MiniModule_RangingMenu_MainLoop(void);
void CommandLineFlow_Handler(void);
void Ranging_LCD_Display_Handler(void);
void ButtonDebounce_Handler(void);
void Ranging_ButtonFlow_Handler(void);
void Ranging_SP56622_State_Handler(void);
void Ranging_SettingUpdate(stOperationContent *pOC, stDisplayContent *pDC);
void RangingMenuDisplaySetting(stOperationContent *pOC, stDisplayContent *pDC);		
void PrintRangingMenuInfo(stOperationContent *pOC);
void RangingIdleDisplaySetting(stOperationContent *pOC, stDisplayContent *pDC);
void Unit_Rolling(stOperationContent *pOC);
void LaserClass_Rolling(stOperationContent *pOC);
void RangingMode_Rolling(stOperationContent *pOC);
void MeasureType_Rolling(stOperationContent *pOC);
void TargetMode_Rolling(stOperationContent *pOC);
void SYS_STATUS_To_OperContent(void);
void OperContent_To_SYS_STATUS(void);
uint16_t RangingAndDispSetting(void);

//-----------------------------------------------------------
//Calibration Menu
void CalibrationMenuContentInit(stOperationContent *ptOperCont, stDisplayContent *ptDispCont);
void MiniModule_CalibrationMenu_MainLoop(void);
void CalibrationButtonFlow_Handler(void);
void Calibration_ActionMain_Handler(void);
void Calibration_ActionSub_Handler(void);
void Calibration_ActionChangeValue_Handler(void);
void Calibration_ActionUpdate_Handler(void);
void CalibrationSP56622_State_Handler(void);
void PrintLcdInformationThroughUART(void);

//-----------------------------------------------------------
//Power-off section
void PowerOff_Handler(void);

//-----------------------------------------------------------
//Error handler section
void EVK_Error_handler(euEVKErrorStatus EVKErrorStatus);

//-----------------------------------------------------------
//print section
void printTimeConsumption(void);

uint8_t SubSegmentDisplayIndex(uint8_t LaserClass, uint8_t RangMode);
//End of File

