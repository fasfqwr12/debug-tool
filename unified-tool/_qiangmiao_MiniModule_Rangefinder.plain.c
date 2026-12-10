#include "MiniModule_Rangefinder.h"
#include "SP56622_API.h"
#include "SPI_API.h"
#include "modbus_iot.h"
#include "n32g430_it.h"
//=================================================================================================
//present structure defines SP56622 setting command, measured data, and calibration data
stSP56622_Parameter SP56622_PARM;

//present structure defines system setting value stored in flash memory.
stSYS_STATUS SYS_STATUS, *pSYS_STATUS = (stSYS_STATUS *)&SYS_STATUS;
//stSYS_STATUS									SYS_STATUS_check;
stSYS_STATUS_PreVer SYS_STATUS_PreVer, *pSYS_STATUS_PreVer = (stSYS_STATUS_PreVer *)&SYS_STATUS_PreVer;

//present structure defines operation setting of range finder
stOperationContent OperContent, *pOperCont = (stOperationContent *)&OperContent;

//present structure defines displaying content of LCD.
stDisplayContent DispContent, *pDispCont = (stDisplayContent *)&DispContent;

//present structure defines command information of UART.
extern stCmdLine_PARM CmdLine_PARM, *pCmdLine_PARM;
extern uint8_t        stamp_cnt;

extern uint8_t USART1_RX_flag;
#if defined(CmdPack_Mode)
extern stCmdPack_PARM CmdPack_PARM, *pCmdPack_PARM; //Command parameter
#endif

extern st_SPI              SPI2_structure;
extern uint8_t SerailPrintEn;
//=================================================================================================
#define RANGE_N32_BOOT_MAGIC 0x4E333242U

static void RangeN32_RequestBootloader(void)
{
    __disable_irq();
    RCC_APB1_Peripheral_Clock_Enable(RCC_APB1_PERIPH_PWR);
    PWR->CTRL |= PWR_CTRL_DBKP;
    RTC->BKP10R = RANGE_N32_BOOT_MAGIC;
    SerailPrintEn = 1;
    printf("BOOTREQ\r\n");
    while (RESET == USART_Flag_Status_Get(USART1, USART_FLAG_TXDE))
        ;
    while (RESET == USART_Flag_Status_Get(USART1, USART_FLAG_TXC))
        ;
    NVIC_SystemReset();
}

uint32_t          FlashBuffer[FlashBuffer_SIZE];       //for flash accessing
volatile uint8_t  MiniModule_SystemTimer_FLAG     = 0; //System timer (1000Hz)
volatile uint32_t MiniModule_SystemTimerCnt       = 0;
uint32_t          MiniModule_SystemTimerThreshold = 100;
uint32_t          LcdFlickerCnt                   = 0;
const uint32_t    PowerOffTime_TH                 = 15000;
uint32_t          PowerOffTime_Cnt                = 0;
uint8_t           DetailedInfoEn                  = 0;
uint8_t           DetailedFlowEn                  = 0;
uint8_t           PowerOff_Enable                 = 0;
uint16_t          ReportingTimerMax               = 1000;
uint16_t          ReportingTimerMin               = 100;
//=================================================================================================
//System startup & initialization section
//=================================================================================================
/*
Present function Initializes SPI Buffer, Variable "SYS_STATUS" and chip setting of SP56622.
*/
void MiniModule_PARM_Initialize(void)
{
    Buffer_Init();                                 //initialize spi buffer
    SystemStatusLoadFromMemory();                  //load system status from memory
    SP56622_PARM_Init(&SP56622_PARM, &SYS_STATUS); //initialize SP56622_PARM
    Cmd_Init();
}
//=================================================================================================
/*
Present function Initializes SP56622 hardware setting including 
laser voltage, chip ID, initial command, initial setting, self-test , trigSccan and break-down voltage.
*/
void MiniModule_SP56622_Initialize(void)
{
    uint8_t          Update_FlashMemory = 0, u8cnt;
    euEVKErrorStatus EVKErrorStatus;
    printf("Start to initialize.\n");
    MiniModule_SystemTimerCnt = 0;
    //
    /** set vld **/
    VLaser_Volt2PWM(SP56622_PARM.Status.Vld);

    /** check chipID before any cmd **/
    EVKErrorStatus = SP56622_CheckChipID();
    if (EVKErrorStatus != NONE)
    {
        EVK_Error_handler(EVKErrorStatus);
    }

    /** SP56622: intitalize cmd & initial config **/
    SP56622_cmdInitPARM(&SP56622_PARM);
    SP56622_Initial_Config(&SP56622_PARM);

    /** Accelerate the SPI speed **/
    //The SPI speed must not exceed 25 MHz after initial config
    MCU_SPI1_Init(SPI_PSC_4); //intialize SPI & set speed to 64MHz/4=16MHz

    /** SP56622: self test **/
    EVKErrorStatus = SP56622_SelfTest_Excute();
    if (EVKErrorStatus != NONE)
    {
        EVK_Error_handler(EVKErrorStatus);
    }

    /** Load parameter from memory **/
    SP56622_PARM_LoadFromSYS_STATUS(&SP56622_PARM, &SYS_STATUS);

    /** SP56622: check LD5ns_setting(trigScan) and intital config **/
    if (SP56622_PARM.Set.LD5ns_setting >= LD5ns_Num)
    {
        EVKErrorStatus = SP5662_TRIG_Scan_Proc();
        if (EVKErrorStatus == NONE)
        {
            Update_FlashMemory = 1;
        }
        else
        {
            EVK_Error_handler(EVKErrorStatus);
        }
    }
    else
    {
        printf("load from memory. LD5ns_setting=%d\n", SP56622_PARM.Set.LD5ns_setting);
        SP56622_cmdSet(&SP56622_PARM);
        SP56622_Initial_Config(&SP56622_PARM);
    }

    /** SP56622: check vbd **/
    ThermalResMeasure(&SP56622_PARM.Status.temp_NTC_RDat, &SP56622_PARM.Status.temp_NTC);
    if (!Vbd_Check(SP56622_PARM.Status.Vbd))
    {
        EVKErrorStatus = SP56622_VbdScan_Proc();
        if (EVKErrorStatus == NONE)
        {
            SYS_STATUS.Vbd_mv = SP56622_PARM.Status.Vbd;
            printf("End of Vbd Scan. Vbd=%d\r\n", SYS_STATUS.Vbd_mv);
            Update_FlashMemory = 1;
        }
        else
        {
            EVK_Error_handler(EVKErrorStatus);
        }
    }
    else
    {
        printf("load from memory. VBD=%d\n", SP56622_PARM.Status.Vbd);
        SP56622_PARM.Status.Vbd = SYS_STATUS.Vbd_mv;
        SP56622_VSPAD_calc(&SP56622_PARM);
        Vspad_Volt2PWM(SP56622_PARM.Status.Vspad);
        delay_ms(10);
    }

    /** update flash memory if necessary **/
    if (Update_FlashMemory)
    {
        SystemStatusSaveToMemory();
    }
    printf("End of initialization\n");
    printTimeConsumption();
}
//=================================================================================================
/*
Present function initializes LCD and measures battery voltage.
*/
void MiniModule_Peripheral_Initialize(void)
{
    /** LCD intial **/
    //LCD_Init();

    /** Battery Initialize **/
    BatteryState_Read();
}
//=================================================================================================
/*
Present function reads variable "SYS_STATUS" from flash.
*/
void SystemStatusLoadFromMemory(void)
{
    uint8_t u8Cnt = 0;

    /** load SYS_STATUS from flash **/
    for (u8Cnt = 0; u8Cnt < SYS_STATUS_SIZE; u8Cnt++)
    {
        FlashBuffer[u8Cnt] = *(uint32_t *)((uint32_t)(SYS_STATUS_Addr + u8Cnt * 4));
    }

    memcpy((uint8_t *)&SYS_STATUS, (uint8_t *)FlashBuffer, SYS_STATUS_SIZE);

    /** check STATUS**/
    if (!SYS_STATUS_Check(pSYS_STATUS))
    {
        SYS_STATUS_Init(pSYS_STATUS, version_Code);

        SystemStatusSaveToMemory();
    }
}
//=================================================================================================
/*
Present function saves variable "SYS_STATUS" to flash. 
*/
void SystemStatusSaveToMemory(void)
{
    SYS_STATUS.Header = SYS_STATUS_HEADER;
    SYS_STATUS.Tail   = SYS_STATUS_TAIL;

    MCU_FLASH_Lock(FLASH_UNLOCK);

    MCU_FLASH_Page_Clear(UserConfig_Addr);

    MCU_FLASH_WriteData(SYS_STATUS_Addr, (uint32_t *)&SYS_STATUS, SYS_STATUS_SIZE);

    MCU_FLASH_Lock(FLASH_LOCK);
}
//=================================================================================================
/*
Present function initializes parameter of SP56622".
*/
void SP56622_PARM_Init(stSP56622_Parameter *ptPARM, stSYS_STATUS *ptSYS_STATUS)
{
    ptPARM->Status.TDC_code2dist = 4.16378;
    ptPARM->Status.Vex           = 1000;
    ptPARM->Status.Vld           = 30000;

    ThermalResMeasure(&ptPARM->Status.temp_NTC_RDat, &ptPARM->Status.temp_NTC);

    SP56622_PARM_LoadFromSYS_STATUS(ptPARM, ptSYS_STATUS);
}
//=================================================================================================
/*
Present function initializes parameter of SP56622 by variable "SYS_STATUS".
*/
void SP56622_PARM_LoadFromSYS_STATUS(stSP56622_Parameter *ptPARM, stSYS_STATUS *ptSYS_STATUS)
{
    ptPARM->Set.LD5ns_setting = ptSYS_STATUS->LD5ns_setting;
    ptPARM->Set.SPAD_ctrl_row = ptSYS_STATUS->SPAD_ctrl_row;
    ptPARM->Set.SPAD_ctrl_col = ptSYS_STATUS->SPAD_ctrl_col;
    ptPARM->Status.Vbd        = ptSYS_STATUS->Vbd_mv;
}
//=================================================================================================
/*
Present function updates parameter of SP56622 by variable "SYS_STATUS".
*/
void SP56622_StatusParmUpdate(stSP56622_Parameter *stPARM, stSYS_STATUS *ptSTATUS)
{
    stPARM->Set.LD5ns_setting = ptSTATUS->LD5ns_setting;
    stPARM->Set.SPAD_ctrl_row = ptSTATUS->SPAD_ctrl_row;
    stPARM->Set.SPAD_ctrl_col = ptSTATUS->SPAD_ctrl_col;
}
//=================================================================================================
//Battery related section
//=================================================================================================
/*
Present function reads battery voltage and determines battery grid.
*/
void BatteryState_Read(void)
{
    BatteryMeasure(&OperContent.Bat_ADC_RawDat, &OperContent.Bat_Volt_mV);

    /** update to display **/
    if (OperContent.Bat_Volt_mV >= BatteryPower_FULL)
    {
        DispContent.BatState = Bat_Full;
    }
    else if ((OperContent.Bat_Volt_mV < BatteryPower_FULL) && (OperContent.Bat_Volt_mV >= BatteryPower_MID))
    {
        DispContent.BatState = Bat_Mid;
    }
    else if ((OperContent.Bat_Volt_mV < BatteryPower_MID) && (OperContent.Bat_Volt_mV >= BatteryPower_LOW))
    {
        DispContent.BatState = Bat_Low;
    }
    else
    {
        DispContent.BatState = Bat_Empty;
    }
}

//=================================================================================================
typedef struct
{
  uint8_t shot_key_up;
  uint8_t shot_key_down;
  uint8_t shot_key_short;
  uint8_t shot_key_long;
}SHOT_KEY;

// ����״̬����
#define KEY_UP          0       // �����ͷţ��ߵ�ƽ��
#define KEY_DOWN        1       // �������£��͵�ƽ��
#define DEBOUNCE_TICKS  3       // ����������ֵ (30ms)
#define LONG_PRESS_TICKS 200    // �����ж���ֵ (2000ms)

// ȫ��״̬����
static uint8_t s_key_last_state = KEY_UP;    // �ϴ��ȶ�״̬
static uint8_t s_key_current_state = KEY_UP; // ��ǰ�ȶ�״̬
static uint8_t s_key_raw;                    // ԭʼ����ֵ
static uint16_t s_debounce_counter = 0;      // ����������
static uint16_t s_press_duration = 0;        // �������¼�ʱ
SHOT_KEY shot_key_state;
void key_monitor(void)
{
  //printf("��ƽ:%d\r\n",GPIO_ReadInputDataBit(GPIOA,GPIO_PIN_3));
  // 1. ��������ԭʼ״̬������ʵ��Ӳ��������
    s_key_raw = GPIO_Input_Pin_Data_Get(GPIOB,GPIO_PIN_5);  // ��ȡGPIO״̬
    //printf("s_key_raw:%d\r\n",s_key_raw);
    // 2. ���������״̬�ȶ��ж���
    if (s_key_raw != s_key_current_state) {
        s_debounce_counter++;
        if (s_debounce_counter >= DEBOUNCE_TICKS) {
            s_key_current_state = s_key_raw;  // �����ȶ�״̬
            s_debounce_counter = 0;
        }
    } else {
        s_debounce_counter = 0;  // ״̬δ�仯ʱ���ü�����
    }
    
    // 3. ���ؼ��
    if (s_key_current_state != s_key_last_state) {
        // �½��ؼ�⣨���¶�����
        if (s_key_current_state == KEY_DOWN) {
            shot_key_state.shot_key_down=1;
            s_press_duration = 0;       // ���ó�����ʱ��
        }
        // �����ؼ�⣨�ͷŶ�����
        else {
            shot_key_state.shot_key_up=1;
            // �̰��ж����ͷ�ʱ������ʱ�䣩
            if (s_press_duration < LONG_PRESS_TICKS) {
                //handle_key_short_press();
                shot_key_state.shot_key_short=1;
            }
        }
        s_key_last_state = s_key_current_state;  // ������ʷ״̬
    }
    
    // 4. �������¼��
    if (s_key_current_state == KEY_DOWN) {
        s_press_duration++;
        
        // �����ж�
        if (s_press_duration == LONG_PRESS_TICKS) {
           // handle_key_long_press();  // ���������¼�
            //printf("��������,�����״�\r\n");
            shot_key_state.shot_key_long=1;
            //LIDAR_POWER_ON();
        }
    }
}
uint32_t count = 0;
uint16_t vtl = 7200;  //6200
uint8_t SPI2_TxBuffer[4] = {0X10,0X11,0X12,0X13}; 
uint8_t SPI2_RxBuffer[SPI_BUFFER_SIZE];
uint8_t TX_BUFFER[8] = {0x55,0xAA,0x88,0xFF,0xFF,0xFF,0xFF,0x84};
uint16_t dist;
/**
 * @brief  ִ�в��ƫ��У׼����
 * @return У׼���״̬��NONE��ʾ�ɹ���DistCal_ERROR��ʾʧ�ܣ�
 */
euEVKErrorStatus SP56622_DistOffsetCalibration_Proc(void)
{
    const uint8_t totalMeas = 4;       // �ܹ���������
    uint8_t u8cnt, u8validCnt = 0;     // ��Ч��������ͳ��
    uint32_t distBuf = 0;              // ��Ч�����ۼ�ֵ

    /** �ڱ�׼����λ�ý��в��� **/
    printf("start distance calibration at %2fm\n", (float)DistCal_standardDist / 10);

    for(u8cnt = 0; u8cnt < totalMeas; u8cnt++)
    {
        // ִ��һ�β�ࣨ��ȷģʽ��BEST�ز���
        SP56622_Single_Measure_Execute(AccurateMd, class_na, 1, TgtMd_BEST);

        // ��������Ч
        if(SP56622_PARM.CalData.valid_num)
        {
            u8validCnt++;
            distBuf += SP56622_PARM.CalData.Echo_Data[0].Dist;  // �ۼӾ���
        }
    }

    /** У׼����ͳ�������ƫ�� **/
    if(u8validCnt == totalMeas)
    {
        // ƫ�� = ƽ���������� - ��׼����
        SYS_STATUS.DistOffset = distBuf / totalMeas - DistCal_standardDist;
        SYS_STATUS.DistOffset = 304;
        printf("SYS_STATUS.DistOffset:%d",SYS_STATUS.DistOffset);
        printf("distance calibration complete, offset=%dcm\n", SYS_STATUS.DistOffset);
        return NONE;
    }
    else
    {
        // ����ʧ�ܣ���Ч�������㣩
        printf("Error! distance calibration fail\n");
        return DistCal_ERROR;
    }
}
//Opertion Menu
//=================================================================================================
void MiniModule_OperationMenu_MainLoop(void)
{
    printf("Enter Operation Menu.\r\n");

    OperContent.Flow_Type  = RangMenu;
    OperContent.Flow_Reset = 1;
    //SP56622_OpticalAxisAdjustment_Execute(7, vtl);
    while (1)
    {
      #if 0
      if(count>99999)
      {
        count = 0;
        key_monitor();
        
        //dist = RangingAndDispSetting();
        SP56622_OpticalAlignment_Execute(EngMd_OpticalSpotFrame, 0, 0); //���ģʽ
        //SP56622_ReadFullHistogram(&SP56622_PARM);
        //delay_ms(1000);
        //printf("�����Ӳ���ֵ:%d \r\n",dist);
        
      }
      else
      {
        count++;
      }
      #endif
      #if 1
      if(count>99)
      {
        count = 0;
        key_monitor();
        //delay_ms(1000);
        //printf("�����Ӳ���ֵ:%d \r\n",dist);
      }
      else
      {
        count++;
      }
      #endif
      
      
//      if(shot_key_state.shot_key_short==1)
//      {
//        shot_key_state.shot_key_short=0;
//        vtl-=100;
//        SP56622_OpticalAxisAdjustment_Execute(8, vtl);
//        //modbus_data_tx(0x1020,588);
//        //printf("�����̰� vtl:%d\r\n",vtl);
//      }
      if(USART1_RX_flag==1)
      {
        USART1_RX_CNT=0;
        USART1_RX_flag=0;
        Measure_data_acquisition_com_Protocol();
      }
      
      switch(modbus_pack->Common_axis)
      {
        case 0://��ͨģʽ
          if(modbus_pack->Ranging_instruct==1)
          {
            modbus_pack->Ranging_instruct=0;
            //dist = 14425;
            dist = RangingAndDispSetting();
            
            if(dist<=60)
              dist=0;
            //printf("�����Ӳ���ֵ:%d \r\n",dist);
            // delay_ms(20);
            modbus_data_tx(0x1020,dist);
          }
          if(modbus_pack->Angle_instruct==1)
          {
            
          }
          if(modbus_pack->Transmit_resize==1)
          {
          
          }
          break;
//        case 1://ͬ��ģʽ
//          SP56622_OpticalAxisAdjustment_Execute(7, vtl);
//          if(modbus_pack->Common_addVol==1)
//          {
//            modbus_pack->Common_addVol=0;
//            vtl+=10;
//          }
//          if(modbus_pack->Common_redVol==1)
//          {
//            modbus_pack->Common_redVol=0;
//            vtl-=10;
//          }
//          delay_ms(100);
//          SP56622_OpticalAlignment_Execute(EngMd_OpticalSpotFrame, 0, 0); // ִ�й�ѧ��׼
//          break;
        case 1:
          if(modbus_pack->Ranging_instruct==1)
          {
            uint8_t EVKErrorStatus;
            EVKErrorStatus = SP56622_DistOffsetCalibration_Proc();
            if(EVKErrorStatus == NONE)
            {
              SystemStatusSaveToMemory();
            }
          }
          break;
      }
//      
//       dist = RangingAndDispSetting();
//       printf("�����Ӳ���ֵ:%d \r\n",dist);
//       delay_ms(2000);
       
//       uint8_t EVKErrorStatus;
//       
//       EVKErrorStatus = SP56622_DistOffsetCalibration_Proc();
//       if(EVKErrorStatus == NONE)
//       {
//         SystemStatusSaveToMemory();
//         printf("�궨�ɹ�\r\n");
//         while(1);
//       }
       //SP56622_OpticalAlignment_Execute(EngMd_OpticalSpotFrame, 0, 0); // ִ�й�ѧ��׼
       
       //SP56622_OpticalAxisAdjustment_Execute(7, vtl);
      
      //delay_ms(500);
      /** Command line flow handler **/
//        CommandLineFlow_Handler();
//        //printf("OperContent.Flow_Type: %d\r\n",OperContent.Flow_Type);
//        if (OperContent.Flow_Type == RangMenu)
//            MiniModule_RangingMenu_MainLoop();
//        else if (OperContent.Flow_Type == CaliMenu)
//            MiniModule_CalibrationMenu_MainLoop();
    }
}
//=================================================================================================
//Ranging Menu
//=================================================================================================
/*
Present function initializes variable of ranging-menu content.
*/
void RangingMenuContentInit(stOperationContent *pOC, stDisplayContent *pDC)
{
    uint8_t u8cnt;

    pOC->Flow_Type     = RangMenu;
    pOC->Key_Sel       = RangKey_Sel;
    pOC->RngAction     = Action_Idle;
    pOC->MenuState     = MenuSt_Idle_State;
    pOC->SP56622_State = State_IDLE;
    pOC->LCD_State     = LcdState_REFRESH;

    pDC->MainSegmentType      = Char;
    pDC->MainSegmentNum       = 0;
    pDC->MainSegPointEn       = 0;
    pDC->MainSegmentUnit      = UnitDisp_NoShow;
    pDC->MainSegmentState     = Symbol_Disply;
    pDC->MainSegmentFlickerEn = 0;
    for (u8cnt = 0; u8cnt < MainSegmentChar_SIZE; u8cnt++)
        pDC->MainSegmentChar[u8cnt] = ' ';

    pDC->SubSegmentType      = Char;
    pDC->SubSegmentNum       = 0;
    pDC->SubSegPointEn       = 0;
    pDC->SubSegmentState     = Symbol_Disply;
    pDC->SubSegmentFlickerEn = 0;
    for (u8cnt = 0; u8cnt < SubSegmentChar_SIZE; u8cnt++)
        pDC->SubSegmentChar[u8cnt] = ' ';
}
//=================================================================================================
/*
Present function executes main loop of ranging-menu.
*/
void MiniModule_RangingMenu_MainLoop(void)
{
    if (OperContent.Flow_Reset == 1)
    {
        OperContent.Flow_Reset = 0;
        printf("Enter Ranging Flow.\r\n");

        /** Ranging menu initialization **/
        SYS_STATUS_To_OperContent();
        RangingMenuContentInit(&OperContent, &DispContent);
        CmdLine_PARM.CmdType = CL_VOID;
    }

    if (1)
    {
        /** Command line flow handler **/
        CommandLineFlow_Handler();
       
        /** Button processing flow **/
        if (OperContent.Key_Sel == Idle_Sel)
        {
             
            /** Button processing flow **/
            //--Press Range Key
            if (CmdLine_PARM.CmdType == CL_RK)
            {
                PowerOffTime_Cnt      = 0;
                OperContent.LCD_State = LcdState_REFRESH;
                OperContent.Key_Sel   = RangKey_Sel;
                Ranging_ButtonFlow_Handler();
                CmdLine_PARM.CmdType = CL_VOID;
            }
            //--Press Mode_Key
            if (CmdLine_PARM.CmdType == CL_MK)
            {
                PowerOffTime_Cnt      = 0;
                OperContent.LCD_State = LcdState_REFRESH;
                OperContent.Key_Sel   = ModeKey_Sel;
                Ranging_ButtonFlow_Handler();
                CmdLine_PARM.CmdType = CL_VOID;
            }
        } //if (OperContent.Key_Sel==Idle_Sel)

        /** SP56622 Status handler **/
        Ranging_SP56622_State_Handler();

#if 0        
        /** LCD display handler **/
        Ranging_LCD_Display_Handler();
#endif

        /** Wait for counter after range **/
        if (OperContent.SP56622_State == State_RNG_Completed)
        {
            if (MiniModule_SystemTimerCnt < MiniModule_SystemTimerThreshold)
                OperContent.SP56622_State = State_IDLE;
            //printTimeConsumption();
        }
#if 0
        /** Flag-locking in single measurement **/
        if ((OperContent.Key_Sel == RangKey_Sel) && (OperContent.RangMd == FlagMd) && (OperContent.RngAction == Action_Rang_x1) && (OperContent.SP56622_State == State_IDLE))
        {
            if (RANGE_KEY_STATUS() == PRESSED)
            {
                OperContent.DistResetEn   = 0;
                OperContent.SP56622_State = State_RNG;
            }
            else
            {
                OperContent.Key_Sel     = Idle_Sel;
                OperContent.DistResetEn = 1;
            }
        }
#endif

        /** Continuous mode handler **/
        if ((OperContent.RngAction == Action_Rang_xN) && (OperContent.SP56622_State == State_IDLE))
        {
            OperContent.SP56622_State = State_RNG;
            if (OperContent.RangMd == FlagMd)
            {
                if (OperContent.flgRngCnt >= 4)
                { //for 4hz, user defined
                    OperContent.flgRngCnt   = 0;
                    OperContent.DistResetEn = 1;
                }
                else
                {
                    OperContent.flgRngCnt++;
                    OperContent.DistResetEn = 0;
                }
            }
        }
#if 0
        /** Button debounce handler **/
        if (OperContent.RngAction == Action_Rang_xN)
        {
            if ((MODE_KEY_STATUS() == RELEASE) && (RANGE_KEY_STATUS() == RELEASE))
            {
                OperContent.Key_Sel = Idle_Sel;
            }
        }
        else if ((OperContent.Key_Sel == RangKey_Sel) && (OperContent.SP56622_State == State_RNG_Completed) && (OperContent.RangMd == FlagMd) && (RANGE_KEY_STATUS() == PRESSED))
        {
            //avoid ButtonDebounce in flag locking mode
        }
        else if ((OperContent.SP56622_State == State_IDLE) || (OperContent.SP56622_State == State_RNG_Completed))
        {
            ButtonDebounce_Handler();
        }

        /** Power-off handler **/
        PowerOff_Handler();
#endif
    } //while(1)
}
//=================================================================================================
/*
Present function executes UART command line.
*/
void CommandLineFlow_Handler(void)
{
#if defined(CmdPack_Mode)
    if (CmdPack_PARM.NewCmd)
    {
        CmdPack_PARM.NewCmd  = 0;
        CmdLine_PARM.CmdType = CL_VOID; //disable CmdLine decode

        if (OperContent.Flow_Type == CaliMenu)
        {
            OperContent.Flow_Reset = 1;

            CmdLine_PARM.CmdType  = CL_VOID;
            OperContent.Flow_Type = RangMenu;
        }
        else if (OperContent.Flow_Type == RangMenu)
        {
            if (CmdPack_PARM.CmdPackType == CP_SingleMd)
            {
                OperContent.SP56622_State = State_RNG;
                OperContent.RngAction     = Action_Rang_x1;
            }
            else if (CmdPack_PARM.CmdPackType == CP_ContiMd)
            {
                OperContent.SP56622_State = State_RNG;
                OperContent.RngAction     = Action_Rang_xN;
            }
            else if (CmdPack_PARM.CmdPackType == CP_StandbyMd)
            {
               
                OperContent.SP56622_State = State_IDLE;
                OperContent.RngAction     = Action_Idle;

                CmdPack_PARM.RespPack.Dist   = 0;
                CmdPack_PARM.RespPack.Status = 1;

                CmdPack_Resp_Proc(pCmdPack_PARM);
                MCU_USARTxTX_Excute(CmdPack_PARM.RespPack.pbuffer, CmdPack_PARM.RespPack.bufsize);
            }
        }
    }
    if (CmdPack_PARM.CmdClass == CC_CmdPack)
        SerailPrintEn = 0;
    else if (CmdPack_PARM.CmdClass == CC_CmdLine)
        SerailPrintEn = 1;
#endif
    //-----------------------------------------------------
    if (CmdLine_PARM.CmdType == CL_RB)
    {
        if (OperContent.Flow_Type == RangMenu)
        {
            SYS_STATUS_To_OperContent();
            RangingMenuContentInit(pOperCont, pDispCont);
        }
        else
        {
            CalibrationMenuContentInit(pOperCont, pDispCont);
            OperContent.SP56622_State = State_RST;
        }
        DetailedInfoEn  = 0;
        PowerOff_Enable = 0;
        printf("Reset to initail State.\r\n");
        CmdLine_PARM.CmdType = CL_VOID;
    }
    else if (CmdLine_PARM.CmdType == CL_DI)
    {
        DetailedInfoEn = !DetailedInfoEn;
        if (DetailedInfoEn)
        {
            printf("Enable detialed information.\n");
        }
        else
        {
            printf("Disable detialed information.\n");
        }
        PowerOff_Enable      = 0;
        CmdLine_PARM.CmdType = CL_VOID;
    }
    else if (CmdLine_PARM.CmdType == CL_DF)
    {
        DetailedFlowEn = !DetailedFlowEn;
        if (DetailedFlowEn)
        {
            printf("Enable detialed flow.\n");
        }
        else
        {
            printf("Disable detialed flow.\n");
        }
        PowerOff_Enable      = 0;
        CmdLine_PARM.CmdType = CL_VOID;
    }
    else if (CmdLine_PARM.CmdType == CL_VQ)
    {
        printf("SP56622 EVK(version: %d)\r\n", version_Code);
        PowerOffTime_Cnt     = 0;
        CmdLine_PARM.CmdType = CL_VOID;
    }
    else if (CmdLine_PARM.CmdType == CL_PW)
    {
        PowerOffTime_Cnt = 0;
        if (PowerOff_Enable)
        {
            PowerOff_Enable = 0;
            printf("Disable automatic Power-Off mode\r\n");
        }
        else
        {
            PowerOff_Enable = 1;
            printf("Enable automatic Power-Off mode\r\n");
        }
        CmdLine_PARM.CmdType = CL_VOID;
    }
    else if (CmdLine_PARM.CmdType == CL_ME)
    {
        PowerOffTime_Cnt = 0;
        //printf("Header = %x\n", SYS_STATUS.Header);
        printf("DistUnit = %d", SYS_STATUS.DistUnit);
        if (SYS_STATUS.DistUnit == Yard)
        {
            printf("(Yard)\n");
        }
        else if (SYS_STATUS.DistUnit == Meter)
        {
            printf("(Meter)\n");
        }

        printf("DistOffset = %d\n", SYS_STATUS.DistOffset);
        printf("DistOffsetCRD = %d\n", SYS_STATUS.DistOffset_CRD);
        printf("Vbd_mv = %d\n", SYS_STATUS.Vbd_mv);
        printf("SPAD_ctrl_row = %d\n", SYS_STATUS.SPAD_ctrl_row);
        printf("SPAD_ctrl_col = %d\n", SYS_STATUS.SPAD_ctrl_col);
        printf("LD5ns_setting = %d\n", SYS_STATUS.LD5ns_setting);
        printf("LD2ns_setting = %d\n", SYS_STATUS.LD2ns_setting);
        printf("VLD = %d\n", SYS_STATUS.VLD);
        printf("VLD_CRD = %d\n", SYS_STATUS.VLD_CRD);
        printf("INF_tof0 = %d\n", SYS_STATUS.INF_tof0);
        printf("INF_tof1 = %d\n", SYS_STATUS.INF_tof1);

        printf("LaserClass = %d\n", SYS_STATUS.LaserClass);

        printf("RangMd = %d", SYS_STATUS.RangMd);
        if (SYS_STATUS.RangMd == SpeedMd)
        {
            printf("(SpeedMd)\n");
        }
        else if (SYS_STATUS.RangMd == AccurateMd)
        {
            printf("(AccurateMd)\n");
        }
        else if (SYS_STATUS.RangMd == FlagMd)
        {
            printf("(FlagMd)\n");
        }

        printf("MeasureType = %d", SYS_STATUS.MeasureType);
        if (SYS_STATUS.MeasureType == SingleMeasure)
        {
            printf("(SingleMeasure)\n");
        }
        else if (SYS_STATUS.MeasureType == ContMeasure)
        {
            printf("(ContMeasure)\n");
        }

        printf("TargetMode = %d", SYS_STATUS.TargetMode);
        if (SYS_STATUS.TargetMode == TgtMd_BEST)
        {
            printf("(BEST)\n");
        }
        else if (SYS_STATUS.TargetMode == TgtMd_FIRST)
        {
            printf("(FIRST)\n");
        }
        else if (SYS_STATUS.TargetMode == TgtMd_LAST)
        {
            printf("(LAST)\n");
        }

        //printf("Tail = %x\n", SYS_STATUS.Tail);
        CmdLine_PARM.CmdType = CL_VOID;
    }
    else if (CmdLine_PARM.CmdType == CL_EG)
    {
        PowerOffTime_Cnt       = 0;
        OperContent.Flow_Reset = 1;

        if (OperContent.Flow_Type == RangMenu)
            OperContent.Flow_Type = CaliMenu;
        else if (OperContent.Flow_Type == CaliMenu)
            OperContent.Flow_Type = RangMenu;

        if (OperContent.Flow_Type == RangMenu)
            printf("Change to Ranging Menu\n");
        else if (OperContent.Flow_Type == CaliMenu)
            printf("Change to Calibration Menu\n");

        CmdLine_PARM.CmdType = CL_VOID;
    }
}
//=================================================================================================
/*
Present function displays content of ranging-menu state and content of idle state.
*/
void Ranging_LCD_Display_Handler(void)
{
    if (OperContent.LCD_State != LcdState_IDLE)
    {
        if (OperContent.RngAction == Action_menuDisp)
        {
            RangingMenuDisplaySetting(pOperCont, pDispCont);
            PrintRangingMenuInfo(pOperCont);
        }
        else if (OperContent.RngAction == Action_Idle)
        {
            RangingIdleDisplaySetting(pOperCont, pDispCont);
            printf("Ready to range.\n");
        }
        //PrintLcdInformationThroughUART();
        //LCD_Display();
        OperContent.LCD_State = LcdState_IDLE;
    }
}
//=================================================================================================
/*
Present function executes button-debounce for range key and mode key.
*/
void ButtonDebounce_Handler(void)
{
    //    if (OperContent.Key_Sel == RangKey_Sel)
    //    {
    //        while (RANGE_KEY_STATUS() == PRESSED)
    //        {
    //        }
    //        delay_ms(DEBOUNCE_TIME);
    //        OperContent.Key_Sel = Idle_Sel;
    //    }
    //    else if (OperContent.Key_Sel == ModeKey_Sel)
    //    {
    //        while (MODE_KEY_STATUS() == PRESSED)
    //        {
    //        }
    //        delay_ms(DEBOUNCE_TIME);
    //        OperContent.Key_Sel = Idle_Sel;
    //    }
}
//=================================================================================================
/*
Present function executes processing flow of range key and mode key.
*/
void Ranging_ButtonFlow_Handler(void)
{
    /** handle botton **/
    if (OperContent.Key_Sel == ModeKey_Sel)
    {
        //printf("ModeKey_Sel\r\n");

        /** Check if the settings have changed; if so, update them in the memory. **/
        if (OperContent.RngAction == Action_menuDisp)
        {
            if (((OperContent.MenuState == MenuSt_Unit_State) && (OperContent.DistUnit != SYS_STATUS.DistUnit)) || ((OperContent.MenuState == MenuSt_RangMd_State) && (OperContent.RangMd != SYS_STATUS.RangMd)) || ((OperContent.MenuState == MenuSt_TargetMd_State) && (OperContent.TargetMode != SYS_STATUS.TargetMode))
                || ((OperContent.MenuState == MenuSt_MeaType_State) && (OperContent.MeasureType != SYS_STATUS.MeasureType)))
            {
                SYS_STATUS.DistUnit    = OperContent.DistUnit;
                SYS_STATUS.RangMd      = OperContent.RangMd;
                SYS_STATUS.TargetMode  = OperContent.TargetMode;
                SYS_STATUS.MeasureType = OperContent.MeasureType;
                SystemStatusSaveToMemory();
            }
        }

        if (OperContent.MenuState < MenuSt_MeaType_State)
        {
            OperContent.MenuState += 1;
            OperContent.RngAction  = Action_menuDisp;
        }
        else
        {
            OperContent.MenuState = MenuSt_Idle_State;
            OperContent.RngAction = Action_Idle;
            if (OperContent.MeasureType == ContMeasure)
            {
                stamp_cnt = 0; //reset stamp counter in print result
                Ranging_SettingUpdate(pOperCont, pDispCont);
                printf("Ready to range.\n");
            }
        }
    } //if (OperContent.Key_Sel==ModeKey_Sel)
    else if (OperContent.Key_Sel == RangKey_Sel)
    {
        //printf("RangKey_Sel\r\n");

        if ((OperContent.RngAction == Action_Idle) || (OperContent.RngAction == Action_Rang_x1))
        { //measure setting update
            OperContent.SP56622_State = State_RNG;
            Ranging_SettingUpdate(pOperCont, pDispCont);
        }
        else if (OperContent.RngAction == Action_menuDisp)
        { //change value in menu mode
            if (OperContent.MenuState == MenuSt_Unit_State)
                Unit_Rolling(pOperCont);
            else if (OperContent.MenuState == MenuSt_RangMd_State)
                RangingMode_Rolling(pOperCont);
            else if (OperContent.MenuState == MenuSt_MeaType_State)
                MeasureType_Rolling(pOperCont);
            else if (OperContent.MenuState == MenuSt_TargetMd_State)
                TargetMode_Rolling(pOperCont);
        }
    }
}
//=================================================================================================
/*
Present function executes ranging procedure.
*/
void Ranging_SP56622_State_Handler(void)
{
  
  //printf("Ranging_SP56622_State_Handler\r\n");
    if (OperContent.SP56622_State == State_RNG)
    {
        MiniModule_SystemTimerCnt = 0;
        PowerOffTime_Cnt          = 0;
        RangingAndDispSetting();
        OperContent.SP56622_State = State_RNG_Completed;
    }
}
//=================================================================================================
/*
Present function sets display content(pDC) and SystemTimerThreshold by operation content(pOC). 
*/
void Ranging_SettingUpdate(stOperationContent *pOC, stDisplayContent *pDC)
{
    pOC->DistResetEn = 1; //reset distance to display

    /** update measureType **/
    if (pOC->MeasureType == SingleMeasure)
        pOC->RngAction = Action_Rang_x1;
    else
        pOC->RngAction = Action_Rang_xN;

    /** update unit setting **/
    if (pOC->DistUnit == Meter)
        pDC->MainSegmentUnit = UnitDisp_Meter;
    else
        pDC->MainSegmentUnit = UnitDisp_Yard;

    /** ranging counter threshold setting **/
    if (pOC->RangMd == FlagMd)
        MiniModule_SystemTimerThreshold = ReportingTimerMax;
    else
        MiniModule_SystemTimerThreshold = ReportingTimerMax;

    //pDC->TargetMode=pOC->TargetMode;
}

//=================================================================================================
/*
Present function sets LCD display content(pDC) in ranging menu procedure by operation content(pOC). 
*/
void RangingMenuDisplaySetting(stOperationContent *pOC, stDisplayContent *pDC)
{
    uint8_t       index                  = 0, u8cnt;
    const uint8_t RangingMenuDisp[12][5] = {
        {' ', ' ', ' ', ' ', UnitDisp_Meter }, //0, Unit=Yard
        {' ', ' ', ' ', ' ', UnitDisp_Yard  }, //1, Unit=Yard
        {5,   'P', 'E', 'd', UnitDisp_NoShow}, //2, SpeedMode
        {'A', 'C', 'C', 'U', UnitDisp_NoShow}, //3, AccuMode
        {'F', 'L', 'A', 'C', UnitDisp_NoShow}, //4, FlagMode
        {' ', ' ', 5,   1,   UnitDisp_NoShow}, //5, Single
        {' ', ' ', 'C', 0,   UnitDisp_NoShow}, //6, Cont
        {' ', 'b', 'E', 5,   UnitDisp_NoShow}, //7, BEST
        {' ', 'F', 'r', 5,   UnitDisp_NoShow}, //8,FIRST
        {' ', 'L', 'A', 5,   UnitDisp_NoShow}  //9,LAST
    };

    for (u8cnt = 0; u8cnt < SubSegmentChar_SIZE; u8cnt++)
        pDC->SubSegmentChar[u8cnt] = ' ';

    if (pOC->MenuState == MenuSt_Unit_State)
    {
        if (pOC->DistUnit == Meter)
        {
            index = 0;
        }
        else if (pOC->DistUnit == Yard)
        {
            index = 1;
        }
        else
        {
            return;
        }
    }
    else if (pOC->MenuState == MenuSt_RangMd_State)
    {
        if (pOC->RangMd == SpeedMd)
        {
            index = 2;
        }
        else if (pOC->RangMd == AccurateMd)
        {
            index = 3;
        }
        else if (pOC->RangMd == FlagMd)
        {
            index = 4;
        }
        else
        {
            return;
        }
    }
    else if (pOC->MenuState == MenuSt_MeaType_State)
    {
        if (pOC->MeasureType == SingleMeasure)
        {
            index = 5;
        }
        else if (pOC->MeasureType == ContMeasure)
        {
            index = 6;
        }
        else
        {
            return;
        }
    }
    else if (pOC->MenuState == MenuSt_TargetMd_State)
    {
        if (pOC->TargetMode == TgtMd_BEST)
        {
            index = 7;
        }
        else if (pOC->TargetMode == TgtMd_FIRST)
        {
            index = 8;
        }
        else if (pOC->TargetMode == TgtMd_LAST)
        {
            index = 9;
        }
        else
        {
            return;
        }
    }

    pDC->MainSegmentUnit    = RangingMenuDisp[index][4];
    pDC->MainSegmentChar[0] = RangingMenuDisp[index][3];
    pDC->MainSegmentChar[1] = RangingMenuDisp[index][2];
    pDC->MainSegmentChar[2] = RangingMenuDisp[index][1];
    pDC->MainSegmentChar[3] = RangingMenuDisp[index][0];

    if (MainSegmentChar_SIZE == 5)
        pDC->MainSegmentChar[4] = ' ';

    pDC->MainSegmentState = Symbol_Disply;
    pDC->CrossDisp        = CD_NoShow;
    pDC->MainSegmentType  = Char;
}
//=================================================================================================
/*
Present function prints ranging menu information by operation content(pOC).
*/
void PrintRangingMenuInfo(stOperationContent *pOC)
{
    printf("Menu State");
    if (pOC->MenuState == MenuSt_Unit_State)
    {
        printf(" Unit:");
        if (pOC->DistUnit == Meter)
        {
            printf(" Meter");
        }
        else if (pOC->DistUnit == Yard)
        {
            printf(" Yard");
        }
        else
        {
            return;
        }
    }
    else if (pOC->MenuState == MenuSt_RangMd_State)
    {
        printf(" RangMode:");
        if (pOC->RangMd == SpeedMd)
        {
            printf(" Speed");
        }
        else if (pOC->RangMd == AccurateMd)
        {
            printf(" Accurate");
        }
        else if (pOC->RangMd == FlagMd)
        {
            printf(" Flag");
        }
        else
        {
            return;
        }
    }
    else if (pOC->MenuState == MenuSt_MeaType_State)
    {
        printf(" MeasureType:");
        if (pOC->MeasureType == SingleMeasure)
        {
            printf(" SingleMeasure");
        }
        else if (pOC->MeasureType == ContMeasure)
        {
            printf(" ContinuousMeasure");
        }
        else
        {
            return;
        }
    }
    else if (pOC->MenuState == MenuSt_TargetMd_State)
    {
        printf(" TargetMode:");
        if (pOC->TargetMode == TgtMd_BEST)
        {
            printf(" BEST");
        }
        else if (pOC->TargetMode == TgtMd_FIRST)
        {
            printf(" FIRST");
        }
        else if (pOC->TargetMode == TgtMd_LAST)
        {
            printf(" LAST");
        }
        else
        {
            return;
        }
    }
    printf("\r\n");
}
//=================================================================================================
/*
Present function sets display content (pDC) in idle state.
*/
void RangingIdleDisplaySetting(stOperationContent *pOC, stDisplayContent *pDC)
{
    uint8_t u8cnt;

    pDC->MainSegmentType  = Char;
    pDC->MainSegmentUnit  = UnitDisp_NoShow;
    pDC->MainSegmentState = Symbol_Disply;
    for (u8cnt = 0; u8cnt < MainSegmentChar_SIZE; u8cnt++)
        pDC->MainSegmentChar[u8cnt] = ' ';

    pDC->SubSegmentType  = Char;
    pDC->SubSegmentState = Symbol_Disply;
    for (u8cnt = 0; u8cnt < SubSegmentChar_SIZE; u8cnt++)
        pDC->SubSegmentChar[u8cnt] = ' ';

    pDC->CrossDisp = CD_ShowAll;
}

//=================================================================================================
/*
Present function adjusts unit state cyclically.
*/
void Unit_Rolling(stOperationContent *pOC)
{
    if (pOC->DistUnit < Meter)
        pOC->DistUnit++;
    else
        pOC->DistUnit = Yard;
}
//=================================================================================================
/*
Present function adjusts laser class cyclically.
*/
void LaserClass_Rolling(stOperationContent *pOC)
{
    pOC->LaserClass = class_na;
}
//=================================================================================================
/*
Present function adjusts ranging mode state cyclically.
*/
void RangingMode_Rolling(stOperationContent *pOC)
{
    if (pOC->RangMd < FlagMd)
        pOC->RangMd++;
    else
        pOC->RangMd = SpeedMd;
}
//=================================================================================================
/*
Present function adjusts Measure type cyclically.
*/
void MeasureType_Rolling(stOperationContent *pOC)
{
    if (pOC->MeasureType == SingleMeasure)
        pOC->MeasureType = ContMeasure;
    else
        pOC->MeasureType = SingleMeasure;
}
//=================================================================================================
/*
Present function adjusts Target Mode cyclically.
*/
void TargetMode_Rolling(stOperationContent *pOC)
{
    if (pOC->TargetMode < TgtMd_LAST)
        pOC->TargetMode++;
    else
        pOC->TargetMode = TgtMd_BEST;
}
//=================================================================================================
/*
Present function downloads structure "SYS_STATUS" to operation content.
*/
void SYS_STATUS_To_OperContent(void)
{
    OperContent.DistUnit    = SYS_STATUS.DistUnit;
    OperContent.LaserClass  = SYS_STATUS.LaserClass;
    OperContent.RangMd      = SYS_STATUS.RangMd;
    OperContent.MeasureType = SYS_STATUS.MeasureType;
    OperContent.TargetMode  = SYS_STATUS.TargetMode;
}
//=================================================================================================
/*
Present function uploads operation content to structure "SYS_STATUS".
*/
void OperContent_To_SYS_STATUS(void)
{
    SYS_STATUS.DistUnit    = OperContent.DistUnit;
    SYS_STATUS.LaserClass  = OperContent.LaserClass;
    SYS_STATUS.RangMd      = OperContent.RangMd;
    SYS_STATUS.MeasureType = OperContent.MeasureType;
    SYS_STATUS.TargetMode  = OperContent.TargetMode;
}
//=================================================================================================
/*
Present function executes battery measurement, ranging procedure and LCD display setting.
*/
uint16_t RangingAndDispSetting(void)
{
  #if 1
    uint32_t Dist  = 0;
    uint8_t  cnt   = 0;
    uint8_t  index = 0;

    const uint8_t TgtMd_List[3]    = {'b', 'F', 'L'};
    const uint8_t NoticeDisp[6][2] = {
        //index
        {' ', 5  }, //SpeedMd, 		0
        {' ', 5  }, //SpeedMd, 		1
        {' ', 'A'}, //AccurateMd, 2
        {' ', 'A'}, //AccurateMd, 3
        {' ', 'F'}, //FlagMd, 		4
        {' ', 'F'}  //FlagMd, 		5
    };

//    BatteryState_Read(); //battery measurement
    OperContent.LCD_State = LcdState_REFRESH; //refresh lcd after measurement

    //Dist = SP56622_Single_Measure_Execute(OperContent.RangMd, OperContent.LaserClass, OperContent.DistResetEn, OperContent.TargetMode) / 10; // to 0.1 meter
    Dist = SP56622_Single_Measure_Execute(
               AccurateMd,         // ���ģʽ
               OperContent.LaserClass,     // ����ȼ�
               1     // �Ƿ����þ���
               , TgtMd_FIRST) / 10; // ת��Ϊ0.1�׵�λ
    //printf("dist:%d\r\n",Dist);
    return Dist;
#endif
    
#if 0
    uint32_t Dist  = 0;
    uint8_t  cnt   = 0;
    uint8_t  index = 0;

    const uint8_t TgtMd_List[3]    = {'b', 'F', 'L'};
    const uint8_t NoticeDisp[6][2] = {
        //index
        {' ', 5  }, //SpeedMd, 		0
        {' ', 5  }, //SpeedMd, 		1
        {' ', 'A'}, //AccurateMd, 2
        {' ', 'A'}, //AccurateMd, 3
        {' ', 'F'}, //FlagMd, 		4
        {' ', 'F'}  //FlagMd, 		5
    };

//    BatteryState_Read(); //battery measurement

    OperContent.LCD_State = LcdState_REFRESH; //refresh lcd after measurement

    Dist = SP56622_Single_Measure_Execute(OperContent.RangMd, OperContent.LaserClass, OperContent.DistResetEn, OperContent.TargetMode) / 10; // to 0.1 meter
    printf("�ϲ����:%d\r\n",Dist);
#if defined(CmdPack_Mode)
    if (CmdPack_PARM.SendPack)
    {
        CmdPack_PARM.RespPack.Dist   = (uint16_t)Dist;
        CmdPack_PARM.RespPack.Status = 1; //Depend on measurement result

        CmdPack_Resp_Proc(pCmdPack_PARM);
        MCU_USARTxTX_Excute(CmdPack_PARM.RespPack.pbuffer, CmdPack_PARM.RespPack.bufsize);
    }
#endif

    /** meter/YD conversion **/
    if (DispContent.MainSegmentUnit == UnitDisp_Yard)
    {
        Dist = (unsigned int)((float)Dist / M_TO_YD_coefficient);
    }

//    index = SubSegmentDisplayIndex(OperContent.LaserClass, OperContent.RangMd);

    //DispContent.SubSegmentChar[SEG_NUMx0]		=TgtMd_List[OperContent.TargetMode];
    //DispContent.SubSegmentChar[SEG_NUMx1]		=NoticeDisp[index][1];
    //DispContent.SubSegmentChar[SEG_NUMx2]		=NoticeDisp[index][0];

#ifdef SEG_NUMx3BC
    DispContent.SubSegmentChar[SEG_NUMx3BC] = ' ';
#endif

#ifdef SEG_NUMx3
    DispContent.SubSegmentChar[SEG_NUMx3] = 'x';
#endif

    DispContent.SubSegmentType  = Char;
    DispContent.SubSegPointEn   = 0;
    DispContent.SubSegmentState = Symbol_Disply;

    DispContent.CrossDisp        = CD_ShowAll;
    DispContent.MainSegmentNum   = Dist;
    DispContent.MainSegmentType  = UnsignNumber;
    DispContent.MainSegmentState = Symbol_Disply;
    #endif
}
//=================================================================================================
/*
Present function calculates the SubSegment display setting at ranging
*/
uint8_t SubSegmentDisplayIndex(uint8_t LaserClass, uint8_t RangMode)
{
    /*
		lsrClass\RangMode			fast(0)	accu(1)	flag(2)
		class_na							0				2				4
	*/

    return RangMode * 2 + LaserClass;
}
//=================================================================================================
//Calibration Menu
//=================================================================================================
/*
Present function initializes content of calibration menu.
*/
void CalibrationMenuContentInit(stOperationContent *ptOperCont, stDisplayContent *ptDispCont)
{
    uint8_t u8cnt = 0;

    ptOperCont->Flow_Type              = CaliMenu;
    ptOperCont->CaliState              = CaliSt_Idle;
    ptOperCont->MenuState              = MenuSt_Idle_State;
    ptOperCont->LaserActivationSetting = 1;
    ptOperCont->OAA_TimeInterval       = 16;
    ptOperCont->OAA_vld                = OAA_VLD_MIN;
    ptOperCont->OPA_BlockBin           = 0;
    ptOperCont->SP56622_State          = State_IDLE;
    ptOperCont->LCD_State              = LcdState_REFRESH;
    ptOperCont->Key_Sel                = ModeKey_Sel;

    ptDispCont->MainSegmentType = UnsignNumber;
    ptDispCont->MainSegmentNum  = 0;
    for (u8cnt = 0; u8cnt < MainSegmentChar_SIZE; u8cnt++)
    {
        ptDispCont->MainSegmentChar[u8cnt] = ' ';
    }
    ptDispCont->MainSegmentUnit      = UnitDisp_Meter;
    ptDispCont->MainSegmentState     = Symbol_Disply;
    ptDispCont->MainSegmentFlickerEn = 0;
    ptDispCont->MainSegmentUnit      = UnitDisp_NoShow;
    ptDispCont->SubSegmentType       = Char;
    ptDispCont->SubSegmentNum        = 0;
    ptDispCont->SubSegmentChar[3]    = ' ';
    ptDispCont->SubSegmentChar[2]    = 'C';
    ptDispCont->SubSegmentChar[1]    = 'A';
    ptDispCont->SubSegmentChar[0]    = 'L';
    ptDispCont->SubSegmentState      = Symbol_Disply;
    ptDispCont->SubSegmentFlickerEn  = 0;

    ptDispCont->FlagState = Symbol_NoShow;
    ptDispCont->CrossDisp = CD_NoShow;
}
//=================================================================================================
/*
Present function executes main loop of calibration menu.
*/
void MiniModule_CalibrationMenu_MainLoop(void)
{
    if (OperContent.Flow_Reset == 1)
    {
        OperContent.Flow_Reset = 0;
        printf("Enter Calibration Flow.\n");

        /** Calibration menu initialization **/
        CalibrationMenuContentInit(pOperCont, pDispCont);
        CmdLine_PARM.CmdType = CL_VOID;
    }

    if (1)
    {
        /** Command line flow handler **/
        CommandLineFlow_Handler();

        /** Button processing flow **/
        if (OperContent.Key_Sel == Idle_Sel)
        {
            //--Press Range Key
            if (CmdLine_PARM.CmdType == CL_RK)
            {
                PowerOffTime_Cnt      = 0;
                OperContent.LCD_State = LcdState_REFRESH;
                OperContent.Key_Sel   = RangKey_Sel;
                CalibrationButtonFlow_Handler();
                CmdLine_PARM.CmdType = CL_VOID;

                BatteryState_Read(); //battery measurement
            } //Range key pressed

            //--Press Mode_Key
            if (CmdLine_PARM.CmdType == CL_MK)
            {
                PowerOffTime_Cnt      = 0;
                OperContent.LCD_State = LcdState_REFRESH;
                OperContent.Key_Sel   = ModeKey_Sel;
                CalibrationButtonFlow_Handler();
                CmdLine_PARM.CmdType = CL_VOID;

                BatteryState_Read(); //battery measurement

            } //Mode key pressed
        }

        /** SP56622 Status handler **/
        if (OperContent.LCD_State != LcdState_REFRESH_highPri)
        {
            CalibrationSP56622_State_Handler();
        }

        /** LCD Flicking handler **/
        if (((DispContent.MainSegmentFlickerEn) || (DispContent.SubSegmentFlickerEn)) && (LcdFlickerCnt > 500) && (OperContent.LCD_State == LcdState_IDLE))
        {
            if (DispContent.MainSegmentFlickerEn)
            {
                if (DispContent.MainSegmentState == Symbol_NoShow)
                    DispContent.MainSegmentState = Symbol_Disply;
                else
                    DispContent.MainSegmentState = Symbol_NoShow;
            }
            if (DispContent.SubSegmentFlickerEn)
            {
                if (DispContent.SubSegmentState == Symbol_NoShow)
                    DispContent.SubSegmentState = Symbol_Disply;
                else
                    DispContent.SubSegmentState = Symbol_NoShow;
            }

            OperContent.LCD_State = LcdState_REFRESH;
            //printf("flicering\r\n");
            LcdFlickerCnt         = 0;
        }

        /** LCD display handler **/
        if (OperContent.LCD_State != LcdState_IDLE)
        {
            //PrintLcdInformationThroughUART();
            //LCD_Display();
            OperContent.LCD_State = LcdState_IDLE;
        }

        /** Button debounce handler **/
        //        ButtonDebounce_Handler();

        /** Power-off handler **/
        //PowerOff_Handler();

    } //while(1)
}

//=================================================================================================
/*
Present function executes calibration flow.
*/
void CalibrationButtonFlow_Handler(void)
{
    /** handle botton **/
    if (OperContent.Key_Sel == ModeKey_Sel)
    {
        if (OperContent.CaliAction == Action_Main)
        {
            if (OperContent.SP56622_State == State_OAAen)
            {
                HV_EN_Config(1);
                delay_ms(10);
            }

            if (OperContent.SP56622_State != State_IDLE)
            {
                OperContent.SP56622_State = State_RST;
            }

            if (OperContent.CaliState < CaliSt_Version)
                OperContent.CaliState += 1;
            else
                OperContent.CaliState = 1;
        }
        else if (OperContent.CaliAction == Action_Sub)
        {
            OperContent.CaliAction = Action_Main;
        }
        else if (OperContent.CaliAction == Action_ChangeValue)
        {
            OperContent.CaliAction = Action_ChangeValue;
        }
        else
        {
            OperContent.CaliAction = Action_Main;
        }
    }
    else if (OperContent.Key_Sel == RangKey_Sel)
    {
        if (OperContent.CaliAction == Action_Main)
        {
            OperContent.CaliAction = Action_Sub;
        }
        else if (OperContent.CaliAction == Action_Sub)
        {
            OperContent.CaliAction = Action_ChangeValue;
        }
        else if (OperContent.CaliAction == Action_ChangeValue)
        {
            OperContent.CaliAction = Action_Update;
        }
        else
        {
            OperContent.CaliAction = Action_Main;
        }
    }

    /** handle Operation state **/
    Calibration_ActionUpdate_Handler();
    Calibration_ActionChangeValue_Handler();
    Calibration_ActionSub_Handler();
    Calibration_ActionMain_Handler();

    /** re-enable display when flickering  **/
    if (DispContent.MainSegmentFlickerEn)
        DispContent.MainSegmentState = Symbol_Disply;
    if (DispContent.SubSegmentFlickerEn)
        DispContent.SubSegmentState = Symbol_Disply;

    LcdFlickerCnt = 0;
}
//=================================================================================================
/*
Present function executes main-menu procedure of calibratin flow.
*/
void Calibration_ActionMain_Handler(void)
{
    //display content of main 7-segment
    const uint8_t CaliSubSegMentDisp[15][3] = {
        {'C', 'A', 'L'}, //Prompt to enter calibration flow
        {5,   'L', 'F'}, //selft test
        {'U', 'b', 'd'}, //Vbd setting
        {7,   'r', 9  }, //Trig setting
        {0,   'A', 'A'}, //optical axis adjustment
        {0,   'P', 'A'}, //optical alignment
        {'r', 0,   1  }, //ROI
        {'d', 5,   0  }, //distance offset calibration
        {'L', 5,   'A'}, //laser acativation
        {5,   'P', 'r'}, //spad row control
        {5,   'P', 'C'}, //spad column control
        {'U', 'E', 'H'}, //Vex setting
        {'U', 'L', 'd'}, //Vld setting
        {'C', 'E', 'L'}, //temperature measurement
        {'E', 'n', 6  }, //engineering mode
    };

    if (OperContent.CaliAction == Action_Main)
    {
        DispContent.SubSegmentChar[2] = CaliSubSegMentDisp[OperContent.CaliState][0];
        DispContent.SubSegmentChar[1] = CaliSubSegMentDisp[OperContent.CaliState][1];
        DispContent.SubSegmentChar[0] = CaliSubSegMentDisp[OperContent.CaliState][2];
        DispContent.MainSegmentState  = Symbol_Disply;
        DispContent.CrossDisp         = CD_NoShow;

        DispContent.MainSegmentFlickerEn = 0;
        DispContent.SubSegmentFlickerEn  = 0;
        printf("Menu ");
        if (OperContent.CaliState == CaliSt_SelfTest)
        {
            OperContent.SP56622_State = State_SLF;
            printf("SelfTest");
        }
        else if (OperContent.CaliState == CaliSt_VbdScan)
        {
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = SP56622_PARM.Status.Vbd / 100;
            printf("VbdScan: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_TrigScan)
        {
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = SP56622_PARM.Set.LD5ns_setting;
            printf("TrigScan: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_OpticalAxisAdjust)
        {
            OperContent.SP56622_State   = State_OAA;
            DispContent.MainSegmentType = UnsignNumber;
            //DispContent.MainSegmentNum	=OperContent.OAA_TimeInterval;
            DispContent.MainSegmentNum  = OperContent.OAA_vld;
            DispContent.CrossDisp       = CD_ShowAll;
            printf("OpticalAxisAjustment: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_OpticalAlign)
        {
            OperContent.SP56622_State   = State_OPA;
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = OperContent.OPA_BlockBin;
            DispContent.CrossDisp       = CD_ShowAll;
            printf("OpticalAlignment: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_ROI)
        {
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = 0;
            DispContent.CrossDisp       = CD_ShowAll;
            printf("ROI");
        }
        else if (OperContent.CaliState == CaliSt_DistanceOffset)
        {
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = SYS_STATUS.DistOffset;
            printf("Distance Offset: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_LaserActivation)
        {
            OperContent.SP56622_State   = State_LAC;
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = OperContent.LaserActivationSetting;
            DispContent.CrossDisp       = CD_ShowAll;
            printf("LaserActivation: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_SPAD_CTRL_ROW)
        {
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = SYS_STATUS.SPAD_ctrl_row;
            printf("SPAD_CTRL_ROW: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_SPAD_CTRL_COL)
        {
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = SYS_STATUS.SPAD_ctrl_col;
            printf("SPAD_CTRL_COL: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_Vex)
        {
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = SP56622_PARM.Status.Vex / 100;
            printf("Vex: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_VLD)
        {
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = SP56622_PARM.Status.Vld / 100;
            printf("VLD: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_Temp)
        {
            DispContent.MainSegmentType = SignNumber;
            DispContent.MainSegmentNum  = SP56622_PARM.Status.temp_NTC - 2730;
            printf("Temp: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_Version)
        {
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = version_Code;
            printf("vesrion: %d", DispContent.MainSegmentNum);
        }

        printf("\r\n");
    }
}

//=================================================================================================
/*
Present function executes sub-menu precedure of calibratin flow.
*/
void Calibration_ActionSub_Handler(void)
{
#define LAC_Num 5
    const uint8_t LaserActiveSettingArray[LAC_Num] = {1, 10, 20, 30, 40};
    uint8_t       u8idx;

    if (OperContent.CaliAction == Action_Sub)
    {
        static int32_t tempValue;
        tempValue = DispContent.MainSegmentNum;

        printf("subMenu ");
        if (OperContent.CaliState == CaliSt_VbdScan)
        {
            OperContent.SP56622_State   = State_VbdScan;
            OperContent.CaliAction      = Action_Update;
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = 0;
            DispContent.CrossDisp       = CD_ShowAll;
            OperContent.LCD_State       = LcdState_REFRESH_highPri;
            printf("Excute VbdScan");
        }
        else if (OperContent.CaliState == CaliSt_TrigScan)
        {
            OperContent.SP56622_State   = State_TrigScan;
            OperContent.CaliAction      = Action_Update;
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = 0;
            DispContent.CrossDisp       = CD_ShowAll;
            OperContent.LCD_State       = LcdState_REFRESH_highPri;
            printf("Excute TrigScan");
        }
        else if (OperContent.CaliState == CaliSt_ROI)
        {
            OperContent.SP56622_State = State_ROI;
            DispContent.CrossDisp     = CD_ShowAll;
        }
        else if (OperContent.CaliState == CaliSt_DistanceOffset)
        {
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = DistCal_standardDist / 10;
            DispContent.MainSegmentUnit = UnitDisp_Meter;
            DispContent.CrossDisp       = CD_ShowAll;
            printf("Distance Offset calibration at 10m");
        }
        else if (OperContent.CaliState == CaliSt_OpticalAxisAdjust)
        {
            //if (DispContent.MainSegmentNum>8) OperContent.OAA_TimeInterval/=2;
            //else OperContent.OAA_TimeInterval=128;

            if (DispContent.MainSegmentNum < OAA_VLD_MAX)
                OperContent.OAA_vld += OAA_VLD_STP;
            else
                OperContent.OAA_vld = OAA_VLD_MIN;

            OperContent.CaliAction = Action_Main;
            //printf("OpticalAxisAdjustment: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_OpticalAlign)
        {
            if (DispContent.MainSegmentNum < 250)
                OperContent.OPA_BlockBin += 50;
            else
                OperContent.OPA_BlockBin = 0;

            OperContent.CaliAction = Action_Main;
            //printf("OpticalAxisAdjustment: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_LaserActivation)
        {
            for (u8idx = 0; u8idx < LAC_Num; u8idx++)
            {
                if (DispContent.MainSegmentNum == LaserActiveSettingArray[u8idx])
                {
                    break;
                }
            }
            if (u8idx < LAC_Num - 1)
            {
                u8idx++;
            }
            else
            {
                u8idx = 0;
            }
            OperContent.LaserActivationSetting = LaserActiveSettingArray[u8idx];

            OperContent.CaliAction = Action_Main;
            //printf("LaserActivation: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_SPAD_CTRL_ROW)
        {
            OperContent.CaliAction           = Action_ChangeValue;
            DispContent.MainSegmentFlickerEn = Symbol_Flicker;
            printf("SPAD_CTRL_ROW: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_SPAD_CTRL_COL)
        {
            OperContent.CaliAction           = Action_ChangeValue;
            DispContent.MainSegmentFlickerEn = Symbol_Flicker;
            printf("SPAD_CTRL_COL: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_Vex)
        {
            OperContent.CaliAction           = Action_ChangeValue;
            DispContent.MainSegmentFlickerEn = 1;
            printf("entering revise value, Vex: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_VLD)
        {
            OperContent.CaliAction           = Action_ChangeValue;
            DispContent.MainSegmentFlickerEn = 1;
            printf("entering revise value, VLD: %d", DispContent.MainSegmentNum);
        }
        else
        {
            OperContent.CaliAction = Action_Main;
        }
        printf("\r\n");
    }
}
//=================================================================================================
/*
Present function changes setting value of calibration flow.
*/
void Calibration_ActionChangeValue_Handler(void)
{
    const uint16_t vexMax = 5000, vexMin = 1000;
    //6bit row,  4bit col, 6 spad pattern
    //const uint8_t SPADrowSettingArray[6] = {0b00111111, 0b00011111, 0b00111110, 0b00001111, 0b00011110, 0b00111100};
    //const uint8_t SPADcolSettingArray[6] = {0b00001111, 0b00000111, 0b00001110, 0b00000011, 0b00000110, 0b00001100};
    const uint8_t SPADrowSettingArray[6] = {0x3F, 0x1F, 0x3E, 0x0F, 0x1E, 0x3C};
    const uint8_t SPADcolSettingArray[6] = {0x0F, 0x07, 0x0E, 0x003, 0x06, 0x0C};
    uint8_t       u8idx;

    if (OperContent.CaliAction == Action_ChangeValue)
    {
        printf("changeMenu ");
        if (OperContent.CaliState == CaliSt_DistanceOffset)
        {
            OperContent.SP56622_State   = State_DistOffsetCal;
            OperContent.CaliAction      = Action_Update;
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = 0;
            DispContent.MainSegmentUnit = UnitDisp_NoShow;
            OperContent.LCD_State       = LcdState_REFRESH_highPri;
            printf("execute Distance Offset calibration at 10m");
        }
        else if (OperContent.CaliState == CaliSt_SPAD_CTRL_ROW)
        {
            for (u8idx = 0; u8idx < 6; u8idx++)
            {
                if (DispContent.MainSegmentNum == SPADrowSettingArray[u8idx])
                {
                    break;
                }
            }
            if (u8idx < 5)
            {
                u8idx++;
            }
            else
            {
                u8idx = 0;
            }
            DispContent.MainSegmentNum = SPADrowSettingArray[u8idx];
            printf("SPAD_CTRL_ROW: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_SPAD_CTRL_COL)
        {
            for (u8idx = 0; u8idx < 6; u8idx++)
            {
                if (DispContent.MainSegmentNum == SPADcolSettingArray[u8idx])
                {
                    break;
                }
            }
            if (u8idx < 5)
            {
                u8idx++;
            }
            else
            {
                u8idx = 0;
            }
            DispContent.MainSegmentNum = SPADcolSettingArray[u8idx];
            printf("SPAD_CTRL_COL: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_Vex)
        {
            if (DispContent.MainSegmentNum < vexMax / 100)
            {
                DispContent.MainSegmentNum += 1;
            }
            else
            {
                DispContent.MainSegmentNum = vexMin / 100;
            }
            printf("Vex: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_VLD)
        {
            if (DispContent.MainSegmentNum < VLASER_MAXIMUM / 100)
            {
                DispContent.MainSegmentNum += 10;
            }
            else
            {
                DispContent.MainSegmentNum = 5000 / 100;
            }
            printf("VLD: %d", DispContent.MainSegmentNum);
        }
        else
        {
            OperContent.CaliAction = Action_Main;
        }
        printf("\r\n");
    }
}
//=================================================================================================
/*
Present function updates setting value of calibration flow.
*/
void Calibration_ActionUpdate_Handler(void)
{
    if (OperContent.CaliAction == Action_Update)
    {
        printf("updateMenu ");
        if (OperContent.CaliState == CaliSt_SPAD_CTRL_ROW)
        {
            SP56622_PARM.Set.SPAD_ctrl_row = DispContent.MainSegmentNum;
            SYS_STATUS.SPAD_ctrl_row       = SP56622_PARM.Set.SPAD_ctrl_row;
            SystemStatusSaveToMemory();
            printf("SPAD_CTRL_ROW: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_SPAD_CTRL_COL)
        {
            SP56622_PARM.Set.SPAD_ctrl_col = DispContent.MainSegmentNum;
            SYS_STATUS.SPAD_ctrl_col       = SP56622_PARM.Set.SPAD_ctrl_col;
            SystemStatusSaveToMemory();
            printf("SPAD_CTRL_COL: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_Vex)
        {
            SP56622_PARM.Status.Vex = DispContent.MainSegmentNum * 100;
            printf("Vex: %d", DispContent.MainSegmentNum);
        }
        else if (OperContent.CaliState == CaliSt_VLD)
        {
            SP56622_PARM.Status.Vld = DispContent.MainSegmentNum * 100;
            VLaser_Volt2PWM(SP56622_PARM.Status.Vld);
            printf("VLD: %d", DispContent.MainSegmentNum);
        }
        OperContent.CaliAction           = Action_Main;
        DispContent.MainSegmentFlickerEn = 0;
        printf("\r\n");
    }
}
//=================================================================================================
/*
Present function drives SP56622 and sets LCD contents of calibration flow.
*/
void CalibrationSP56622_State_Handler(void)
{
    euEVKErrorStatus EVKErrorStatus = NONE;

    if (OperContent.SP56622_State == State_SLF)
    {
        DispContent.MainSegmentType = Char;
        EVKErrorStatus              = SP56622_SelfTest_Excute();
        if (EVKErrorStatus == NONE)
        {
            DispContent.MainSegmentChar[4] = ' ';
            DispContent.MainSegmentChar[3] = 'P';
            DispContent.MainSegmentChar[2] = 'A';
            DispContent.MainSegmentChar[1] = 5;
            DispContent.MainSegmentChar[0] = 5;
        }
        else
        {
            EVK_Error_handler(EVKErrorStatus);
        }

        OperContent.SP56622_State = State_IDLE;
        OperContent.LCD_State     = LcdState_REFRESH;
    }
    else if (OperContent.SP56622_State == State_OAA)
    {
        SP56622_OpticalAxisAdjustment_Execute(OperContent.OAA_TimeInterval, OperContent.OAA_vld);
        OperContent.SP56622_State = State_OAAen;
    }
    else if (OperContent.SP56622_State == State_OPA)
    {
        OperContent.OPA_BlockBin = DispContent.MainSegmentNum;
        SP56622_OpticalAlignment_Execute(EngMd_OpticalSpotFrame, 0, OperContent.OPA_BlockBin);
    }
    else if (OperContent.SP56622_State == State_VbdScan)
    {
        MiniModule_SystemTimerCnt = 0;
        EVKErrorStatus            = SP56622_VbdScan_Proc();
        if (EVKErrorStatus == NONE)
        {
            SystemStatusSaveToMemory();
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = SP56622_PARM.Status.Vbd / 100;
            printTimeConsumption();
        }
        else
        {
            EVK_Error_handler(EVKErrorStatus);
        }

        OperContent.SP56622_State = State_IDLE;
        OperContent.LCD_State     = LcdState_REFRESH;
    }
    else if (OperContent.SP56622_State == State_ROI)
    {
        MiniModule_SystemTimerCnt = 0;
        EVKErrorStatus            = SP56622_ROI_calibration_Execute();

        printTimeConsumption();
        OperContent.SP56622_State = State_IDLE;
        OperContent.LCD_State     = LcdState_REFRESH;
    }
    else if (OperContent.SP56622_State == State_DistOffsetCal)
    {
        MiniModule_SystemTimerCnt = 0;
        EVKErrorStatus            = SP56622_DistOffsetCalibration_Proc();
        if (EVKErrorStatus == NONE)
        {
            SystemStatusSaveToMemory();
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = SYS_STATUS.DistOffset;
        }
        else
        {
            EVK_Error_handler(EVKErrorStatus);
        }

        OperContent.SP56622_State = State_IDLE;
        OperContent.LCD_State     = LcdState_REFRESH;
        printTimeConsumption();
    }
    else if (OperContent.SP56622_State == State_LAC)
    {
        SP56622_LaserActivationExcute(OperContent.LaserActivationSetting);
        OperContent.SP56622_State = State_LACen;
    }
    else if (OperContent.SP56622_State == State_TrigScan)
    {
        MiniModule_SystemTimerCnt = 0;
        EVKErrorStatus            = SP5662_TRIG_Scan_Proc();
        if (EVKErrorStatus == NONE)
        {
            SystemStatusSaveToMemory();
            DispContent.MainSegmentType = UnsignNumber;
            DispContent.MainSegmentNum  = SYS_STATUS.LD5ns_setting;
            printTimeConsumption();
        }
        else
        {
            EVK_Error_handler(EVKErrorStatus);
        }

        OperContent.SP56622_State = State_IDLE;
        OperContent.LCD_State     = LcdState_REFRESH;
    }
    else if (OperContent.SP56622_State == State_RST)
    {
        SP56622_Initial_Config(&SP56622_PARM);
        HV_EN_Config(1);
        OperContent.SP56622_State = State_IDLE;
    }
}
//=================================================================================================
/*
Present function prints information showed on LCD through UART.
*/
void PrintLcdInformationThroughUART(void)
{
    uint8_t u8cnt;
    if (DispContent.MainSegmentType == UnsignNumber || DispContent.MainSegmentType == SignNumber)
    {
        printf("MainSegment: %d", DispContent.MainSegmentNum);
    }
    if (DispContent.MainSegmentType == Char)
    {
        printf("MainSegment: ");

        for (u8cnt = 0; u8cnt < MainSegmentChar_SIZE; u8cnt++)
        {
            if (DispContent.MainSegmentChar[MainSegmentChar_SIZE - 1 - u8cnt] < 10)
                printf("%d", DispContent.MainSegmentChar[MainSegmentChar_SIZE - 1 - u8cnt]);
            else
                printf("%c", DispContent.MainSegmentChar[MainSegmentChar_SIZE - 1 - u8cnt]);
        }
    }
    if (DispContent.MainSegmentFlickerEn)
    {
        printf(", state=%d", DispContent.MainSegmentState);
    }
    if (DispContent.SubSegmentType == UnsignNumber || DispContent.SubSegmentType == UnsignNumber == SignNumber)
    {
        printf(", SubSegment: %d", DispContent.SubSegmentNum);
    }
    if (DispContent.SubSegmentType == Char)
    {
        printf(", SubSegment: ");
        for (u8cnt = 0; u8cnt < SubSegmentChar_SIZE; u8cnt++)
        {
            if (DispContent.SubSegmentChar[SubSegmentChar_SIZE - 1 - u8cnt] < 10)
                printf("%d", DispContent.SubSegmentChar[SubSegmentChar_SIZE - 1 - u8cnt]);
            else
                printf("%c", DispContent.SubSegmentChar[SubSegmentChar_SIZE - 1 - u8cnt]);
        }
        printf("");
    }
    printf("\n");
    if (DispContent.SubSegmentFlickerEn)
    {
        printf(", state=%d\r\n", DispContent.SubSegmentState);
    }
}
//=================================================================================================
//Power-off section
//=================================================================================================
/*
Present function executes Power-off operation
*/
void PowerOff_Handler(void)
{
    if (PowerOff_Enable)
    {
        if (PowerOffTime_Cnt > PowerOffTime_TH)
        {
            printf("Idle time %ds. Power off.\n", PowerOffTime_Cnt / 1000);
            PowerOffTime_Cnt = 0;
            //            HOLD_Config(0);
            //            delay_ms(100);
        }
    }
}
//=================================================================================================
//Error handler section
//=================================================================================================
/*
Present function handle the error message of SP56622
*/
void EVK_Error_handler(euEVKErrorStatus EVKErrorStatus)
{
    if (EVKErrorStatus != NONE)
    {
        /** display Err at main segement of LCD **/
        DispContent.MainSegmentType    = Char;
        DispContent.MainSegmentChar[4] = ' ';
        DispContent.MainSegmentChar[3] = ' ';
        DispContent.MainSegmentChar[2] = 'E';
        DispContent.MainSegmentChar[1] = 'r';
        DispContent.MainSegmentChar[0] = 'r';
        DispContent.MainSegmentUnit    = UnitDisp_NoShow;
        DispContent.MainSegmentState   = Symbol_Disply;
        DispContent.MainSegmentUnit    = UnitDisp_NoShow;
        DispContent.SubSegmentType     = Char;

        /** set subsegment of LCD **/
        DispContent.SubSegmentState     = Symbol_Disply;
        DispContent.SubSegmentFlickerEn = 0;
        DispContent.FlagState           = Symbol_NoShow;
        DispContent.CrossDisp           = CD_ShowAll;

        if (EVKErrorStatus == CHIP_ID_ERROR)
        {
            //display C10
            DispContent.SubSegmentNum     = 0;
            DispContent.SubSegmentChar[3] = ' ';
            DispContent.SubSegmentChar[2] = 'C';
            DispContent.SubSegmentChar[1] = 1;
            DispContent.SubSegmentChar[0] = 0;
            //LCD_Display();

            /** print error message of chipID **/
            while (1)
            {
                MiniModule_SystemTimerCnt = 0;
                printf("chip ID error. SPI_buffer: ");
                for (uint8_t u8cnt = 0; u8cnt < 9; u8cnt++)
                {
                    printf("%d ", SP56622_PARM.CalData.spi_buffer0[u8cnt]);
                }
                printf("\n");
                while (MiniModule_SystemTimerCnt < 2000)
                {
                };
            }
        }
        else if (EVKErrorStatus == SelfTest_ERROR)
        {
            //display 5LF
            DispContent.SubSegmentNum     = 0;
            DispContent.SubSegmentChar[3] = ' ';
            DispContent.SubSegmentChar[2] = 5;
            DispContent.SubSegmentChar[1] = 'L';
            DispContent.SubSegmentChar[0] = 'F';
            //LCD_Display();

            /** print error message of self-test **/
            while (1)
            {
                MiniModule_SystemTimerCnt = 0;
                printf("self test error. SPI_buffer: ");
                for (uint8_t u8cnt = 0; u8cnt < SPI_BUFFER_D_SIZE; u8cnt++)
                {
                    printf("%d ", SP56622_PARM.CalData.spi_buffer0[u8cnt]);
                }
                printf("\n");
                while (MiniModule_SystemTimerCnt < 2000)
                {
                };
            }
        }
        else if (EVKErrorStatus == VBDscan_ERROR)
        {
            //display Ubd
            DispContent.SubSegmentNum     = 0;
            DispContent.SubSegmentChar[3] = ' ';
            DispContent.SubSegmentChar[2] = 'U';
            DispContent.SubSegmentChar[1] = 'b';
            DispContent.SubSegmentChar[0] = 'd';
            //LCD_Display();

            /** print error message of Vbd **/
            printf("Vbd Scan error. Vbd out of range=%d.\n", SP56622_PARM.CalData.peak_loc[0]);
        }
        else if (EVKErrorStatus == DistCal_ERROR)
        {
            printf("Error! Distance calibration fail\n");
        }
        else if (EVKErrorStatus == TRIGscan_ERROR)
        {
            //display 7r9
            DispContent.SubSegmentNum     = 0;
            DispContent.SubSegmentChar[3] = ' ';
            DispContent.SubSegmentChar[2] = 7;
            DispContent.SubSegmentChar[1] = 'r';
            DispContent.SubSegmentChar[0] = 9;
            //LCD_Display();

            /** print error message of trigScan **/
            while (1)
            {
                MiniModule_SystemTimerCnt = 0;
                printf("Trig Scan error. ");
                if (SP56622_PARM.CalData.peak_loc[0] == 0)
                {
                    printf("No pulse received. Edge=0\n");
                }
                else
                {
                    printf("Beyond the tolerable range.\n");
                }
                while (MiniModule_SystemTimerCnt < 2000)
                {
                };
            }
        }
    }
}
//=================================================================================================
//print section
//=================================================================================================
void printTimeConsumption(void)
{
    printf("Time consumption=%dms\n", MiniModule_SystemTimerCnt);
}
