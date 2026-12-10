#pragma once

#include <stdint.h>
#include <string.h>
#include "SP56622_API.h"

#define CmdPack_Mode

#if defined(CmdPack_Mode)
#if defined(CmdPk_Mavinlens)
#include "CmdFormat_Mavinlens.h"
#elif defined(CmdPk_iMeter)
#include "CmdFormat_iMeter.h"
#endif
#endif
#define CommandLine_Mode
//-----------------------------------------------------------------------------
// Threshold voltage of Battery grid
#define BatteryPower_FULL      3000 // 3V, 			adc_raw=4095*(3/3.3)
#define BatteryPower_MID       2750 // 2.75V-3.3V, 	adc_raw=4095*(2.75/3.3)
#define BatteryPower_LOW       2500 // 2.5V-2.75V,	adc_raw=4095*(2.5/3.3)
//-----------------------------------------------------------------------------
//structure "stSYS_STATUS" setting
#define SYS_STATUS_SIZE        sizeof(stSYS_STATUS)
#define SYS_STATUS_PreVer_SIZE sizeof(stSYS_STATUS_PreVer)

#define SYS_STATUS_HEADER     (uint16_t)0xFB05
#define SYS_STATUS_TAIL       (uint16_t)0xABCD
#define SYS_STATUS_FLASH_SIZE 6
//-----------------------------------------------------------------------------
//coefficient for converting meter to yard
#define M_TO_YD_coefficient   ((float)0.9144)
//-----------------------------------------------------------------------------
//Button debounce time
#define DEBOUNCE_TIME         200
//-----------------------------------------------------------------------------
typedef enum
{
    Yard, //Distance unit: Yard
    Meter //Distance unit: Meter
} euDistUnit;

typedef enum
{
    SingleMeasure = 0, //Single measurement
    ContMeasure        //Countinuous measurement
} euMeasureType;

#pragma pack(push, 1)
typedef struct
{
    uint16_t        Header;        //Pack header
    euDistUnit      DistUnit;      //Distance unit
    uint8_t         FWversion;     //Firmware version
    uint16_t        DistOffset;    //Distance offset
    uint16_t        Vbd_mv;        //SPAD Break down voltage(mV)
    uint8_t         SPAD_ctrl_row; //SPAD row control bit
    uint8_t         SPAD_ctrl_col; //SPAD column control bit
    uint8_t         LD5ns_setting; //LD4ns setting
    euLaserClass    LaserClass;    //Laser Class
    euRangeModeType RangMd;        //Range mode
    euMeasureType   MeasureType;   //Measure type
    uint16_t        Tail;          //Pack tail
} stSYS_STATUS_PreVer;
#pragma pack(pop)

#pragma pack(push, 1)
typedef struct
{
    uint16_t        Header;         //Pack header
    uint16_t        FWversion;      //Firmware version
    uint16_t        DistOffset;     //Distance offset
    uint16_t        DistOffset_CRD; //Distance offset for close range detection
    uint16_t        Vbd_mv;         //SPAD Break down voltage(mV)
    uint8_t         SPAD_ctrl_row;  //SPAD row control bit
    uint8_t         SPAD_ctrl_col;  //SPAD column control bit
    uint8_t         LD5ns_setting;  //LD5ns setting
    uint8_t         LD2ns_setting;  //LD2ns_setting
    uint16_t        VLD;            //VLD for normal state
    uint16_t        VLD_CRD;        //VLD for close range detection
    uint16_t        INF_tof0;       //
    uint16_t        INF_tof1;       //
    euLaserClass    LaserClass;     //Laser Class
    euDistUnit      DistUnit;       //Distance unit
    euRangeModeType RangMd;         //Range mode
    euMeasureType   MeasureType;    //Measure type
    euTargetMode    TargetMode;     //Target Mode
    uint16_t        Tail;           //Pack tail
} stSYS_STATUS;
#pragma pack(pop)

//-----------------------------------------------------------------------------
//stOperationContent(flow related)
typedef enum
{
    RangMenu = 0, //Select Ranging Menu
    CaliMenu      //Select Calibration Menu
} euFlow_Type;

typedef enum
{
    Idle_Sel = 0, //idle status
    ModeKey_Sel,  //Mode Key is pressed
    RangKey_Sel   //Range Key is pressed
} euKey_Sel;

typedef enum
{
    Action_Idle = 0, //idle status
    Action_menuDisp, //display information on LCD
    Action_Rang_x1,  //range time x1
    Action_Rang_xN   //range time xN
} euRangingAction;

typedef enum
{
    MenuSt_Idle_State = 0, //Idle status
    MenuSt_Unit_State,     //Unit selection status
    MenuSt_RangMd_State,   //Range mode selection status
    MenuSt_TargetMd_State, //Target mode selection status
    MenuSt_MeaType_State   //Measurement type selection status
} euMenuState;

typedef enum
{
    CaliSt_Idle = 0,          //Idle status
    CaliSt_SelfTest,          //Self Test status
    CaliSt_VbdScan,           //SPAD break down voltage scaning status
    CaliSt_TrigScan,          //trigger scaning status
    CaliSt_OpticalAxisAdjust, //Optical Axis Adjustment
    CaliSt_OpticalAlign,      //Optical alignment status
    CaliSt_ROI,               //ROI calibration
    CaliSt_DistanceOffset,    //Distance offset status
    CaliSt_LaserActivation,   //Laser activation status
    CaliSt_SPAD_CTRL_ROW,     //SPAD row ctrol status
    CaliSt_SPAD_CTRL_COL,     //SPAD column ctrol status
    CaliSt_Vex,               //Vex setting status
    CaliSt_VLD,               //VLD setting status
    CaliSt_Temp,              //Temperature measurement status
    CaliSt_Version,           //display version status
} euCalibrationState;

typedef enum
{
    Action_Main = 0,    //operated in Main menu
    Action_Sub,         //operated in Sub menu
    Action_ChangeValue, //change value
    Action_Update       //update setting
} euCalibrationAction;

typedef enum
{
    State_IDLE = 0,      //idle
    State_RNG,           //Ranging
    State_SLF,           //SelfTest
    State_OAA,           //Optical Axis Adjustment
    State_OAAen,         //Optical Axis Adjustment enabled
    State_OPA,           //Optical alignment
    State_VbdScan,       //break-down voltage scan
    State_ROI,           //ROI
    State_DistOffsetCal, //Distance offset calibration
    State_LAC,           //LaserActivation
    State_LACen,         //LaserActivation enable
    State_TrigScan,      //Trigger scan
    State_RST,           //Reset
    State_RNG_Completed  //Ranging completed
} euSP56622_State;

typedef enum
{
    LcdState_IDLE = 0,       //idle status
    LcdState_REFRESH,        //refresh status
    LcdState_REFRESH_highPri //refresh high priority status
} euLCD_State;

typedef struct
{
    euFlow_Type         Flow_Type;              //Operation flow
    uint8_t             Flow_Reset;             //flow reset status
    euKey_Sel           Key_Sel;                //key status
    euRangingAction     RngAction;              //Ranging sate in ranging
    euMenuState         MenuState;              //Menu sate in ranging
    euDistUnit          DistUnit;               //Distance unit
    euLaserClass        LaserClass;             //Laser class
    euRangeModeType     RangMd;                 //Range mode
    euMeasureType       MeasureType;            //Measurement type
    euCalibrationState  CaliState;              //Calibration state
    euCalibrationAction CaliAction;             //Calibration action
    euSP56622_State     SP56622_State;          //SP5662 operation status
    uint8_t             DistResetEn;            //Distance calibration rest enable
    uint8_t             flgRngCnt;              //Flag mode ranging counter
    euLCD_State         LCD_State;              //LCD operation status
    uint8_t             LaserActivationSetting; //Laser activation setting
    uint16_t            OAA_TimeInterval;       //Time interval of opticalAxisAdjustment
    uint16_t            OAA_vld;                //vld of opticalAxisAdjustment
    uint8_t             OPA_BlockBin;           //BlockBin of opticalAignment
    uint16_t            Bat_ADC_RawDat;         //ADC raw data of battery voltage
    uint16_t            Bat_Volt_mV;            //battery voltage(mV)
    euTargetMode        TargetMode;             //Target Mode
} stOperationContent;

//-----------------------------------------------------------------------------
//stDisplayContent(LCD display related)
#define MainSegmentChar_SIZE 5 //digit number of 7-segment
#define SubSegmentChar_SIZE  4 //digit number of 7-segment

typedef enum
{
    CD_ShowAll = 0, //Show all cross segment
    CD_OutsideRing, //Show outside ring cross segment
    CD_NoShow       //Disable all cross segment
} euCrossDisplay;

typedef enum
{
    UnsignNumber = 0, //Display content is unsigned number
    SignNumber,       //Display content is sign number
    Char              //Display content is character
} euSegmentType;      //7-segment type

typedef enum
{
    Bat_Empty = 0, //Battery grid is empty
    Bat_Low,       //Battery grid is low
    Bat_Mid,       //Battery grid is middle
    Bat_Full,      //Battery grid is full
    Bat_NoShow     //disable battery segment
} euBatteryDisplay;

typedef enum
{
    Symbol_NoShow = 0, //Disable all segment
    Symbol_Disply,     //Display
    Symbol_Flicker     //Flicking display
} euSymbolyState;

typedef enum
{
    UnitDisp_Meter = 0, //Unit segment is meter
    UnitDisp_Yard,      //Unit segment is yard
    UnitDisp_NoShow     //Disable unit segment
} euUnitDisplay;

typedef struct
{
    euSegmentType  MainSegmentType;                       //Display content type of Main 7-segment
    int32_t        MainSegmentNum;                        //Display number of Main 7-segment
    uint8_t        MainSegmentChar[MainSegmentChar_SIZE]; //Display array of 	Main 7-segment
    uint8_t        MainSegPointEn;                        //Point enable of Main 7-segment
    euUnitDisplay  MainSegmentUnit;                       //Unit of Main 7-segment
    euSymbolyState MainSegmentState;                      //display status of Main 7-segment
    uint8_t        MainSegmentFlickerEn;                  //Flick enable of Main 7-segment

    euSegmentType  SubSegmentType;                      //Display content type of Sub 7-segment
    int32_t        SubSegmentNum;                       //Display number of Sub 7-segment
    uint8_t        SubSegmentChar[SubSegmentChar_SIZE]; //Display array of Sub 7-segment
    uint8_t        SubSegPointEn;                       //Point enable of Sub 7-segment
    euSymbolyState SubSegmentState;                     //display status of Sub 7-segment
    uint8_t        SubSegmentFlickerEn;                 //Flick enable of Sub 7-segment

    euBatteryDisplay BatState;  //Battery display status
    euSymbolyState   FlagState; //Flag segment status
    euCrossDisplay   CrossDisp; //Cross display status
} stDisplayContent;

//-----------------------------------------------------------------------------
#define MAIN_SEG_GROUP   0  //Main segment group number
#define SUB_SEG_GROUP    1  //Sub segment group number
#define DisplayChar_SIZE 26 //display character list size

uint8_t LCD_SEG_DisplayCharQuery(char symbol);

void    SYS_STATUS_Init(stSYS_STATUS *pSS, uint16_t Version_Code);
uint8_t SYS_STATUS_Check(stSYS_STATUS *pSS);
uint8_t SYS_STATUS_PreVer_Check(stSYS_STATUS_PreVer *pSSPV);
void    SYS_STATUS_VersionMigration(stSYS_STATUS_PreVer *pSSPV, stSYS_STATUS *pSS, uint16_t Version_Code);

//-----------------------------------------------------------------------------
//command-line interface setction

//#define CommandLine_StringAnalysis
//NewLine(\n) =LF =10 ='\x0a'
//Return(\r)  =CR =13 ='\x0d'

#define NewLine        0x0a
#define CarriageReturn 0x0d

#define CmdList_NUM       12
#define CmdLineQueue_SIZE 10
#define Cmd_Char_NUM      2

typedef struct CmdNode
{
    uint8_t         Dat;
    uint8_t         Index;
    struct CmdNode *prev;
    struct CmdNode *next;
} stCmdLineQueue;

typedef enum
{
    CL_RK = 0,
    CL_MK,
    CL_RP,
    CL_RR,
    CL_RB,
    CL_DI,
    CL_DF,
    CL_VQ,
    CL_PW,
    CL_ME,
    CL_EG,
    CL_VOID
} euCmdType;

typedef struct
{
    uint8_t   CmdReg[Cmd_Char_NUM];
    euCmdType CmdType;
    uint8_t   NewCmd;
} stCmdLine_PARM;

void CmdLine_Init(void);
void CmdLineQueue_Init(void);
void CmdLine_PARM_Init(stCmdLine_PARM *pCL);
void CmdType_Determine(stCmdLine_PARM *pCL);
void CmdType_Dump(stCmdLine_PARM *pCL);

//command interface setction
void Cmd_Init(void);
void USART_Reception_Callback(uint8_t Rx);
//End of File
