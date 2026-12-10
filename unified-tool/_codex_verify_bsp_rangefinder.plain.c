#include "bsp_rangefinder.h"
#include "param_management.h"
#include "drv_iic_sht40.h"
#include "drv_iic_bmp388.h"
#include "upgrade_service.h"
#include "upgrade_port_w515.h"
#include <stdio.h>
#include <string.h>

extern STATUS_KEY RANGE_key_state, MODE_key_state, UP_key_state, DOWN_key_state;
extern STATUS_KEY *KEY_LIST[4];
extern uint32_t power_count;

//present structure defines operation setting of range finder
//extern stOperationContent OperContent, *pOperCont = (stOperationContent *)&OperContent;

// static SystemConfig_t *g_data_manager = 0;
uint8_t ble_link_state = 0xff;

//Button debounce time
#define DEBOUNCE_TIME 1000
const uint8_t  PowerOff_Enable               = 0;
const uint32_t PowerOffTime_TH               = 15000;  //15s
const uint32_t LCDOffTime_TH                 = 600000; //10min
const uint32_t Handctrl_SystemTimerThreshold = 333;
LCD_STATE GUI_state = {0};
static LCD_STATE *gui_state = &GUI_state;
uint8_t run_mode = 0;//0 ����ģʽ 1 ��̨ģʽ
uint8_t flag_Measure = 0;
uint8_t add_vol,red_vol=0;
uint8_t m_yd_flag = 0;
static bool g_app_keep_ble_from_boot = false;

static void debug_uart1_log(const char *s)
{
    usart1_send_data((uint8_t *)s, (uint16_t)strlen(s));
}

void RangingMenuContentInit(void)
{
    // OperContent.AngleDispEn    = 0;        // �Ƕ���ʾʹ�ܱ�־��0-���ã�1-����
    // OperContent.AngleDisp      = 0;        // ��ǰ�Ƕ���ʾֵ
    // OperContent.DistanceDispEn = 0;        // ������ʾʹ�ܱ�־��0-���ã�1-����
    OperContent.DistanceDisp   = 0;        // ��ǰ������ʾֵ
    // OperContent.DistUnit       = Meter;    // ���뵥λ���ã�Meter-�ף�Yard-��
    // OperContent.UnitDisp       = UnitDisp_Meter;  // ��λ��ʾ״̬��UnitDisp_Meter-��ʾ�ף�UnitDisp_Yard-��ʾ��
    // OperContent.CrossDisp      = CD_OutsideRing;  // ʮ�ֹ����ʾģʽ��CD_OutsideRing-�⻷
    // OperContent.Key_Sel        = Idle_Sel; // ����ѡ��״̬��Idle_Sel-���У�RangKey_Sel-������ModeKey_Sel-ģʽ��
    // OperContent.RngAction      = Action_Idle;     // ��ද��״̬��Action_Idle-����
    // OperContent.LCD_State      = LcdState_REFRESH; // LCD��ʾ״̬��LcdState_REFRESH-��Ҫˢ��
    // OperContent.ModeState      = Mode_Idle;       // ģʽ״̬��Mode_Idle-����ģʽ
    // OperContent.backlight_mode = BACKLIGHT_RED;     //Ĭ�Ϻ�ɫ��
    // OperContent.brightness     = 1;                 //Ĭ��1%����
    
    BatteryState_Read();       // ��ȡ���״̬��Ϣ
}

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
//        delay_1ms(DEBOUNCE_TIME);
//        OperContent.Key_Sel = Idle_Sel;
//    }
//    else if (OperContent.Key_Sel == ModeKey_Sel)
//    {
//        while (MODE_KEY_STATUS() == PRESSED)
//        {
//        }
//        delay_1ms(DEBOUNCE_TIME);
//        OperContent.Key_Sel = Idle_Sel;
//    }  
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
    
    /** update unit setting **/
    if (pOC->DistUnit == Meter)
        pOC->UnitDisp = UnitDisp_Meter;
    else
        pOC->UnitDisp = UnitDisp_Yard;    
}

//=================================================================================================
/*
Present function displays content of ranging-menu state and content of idle state.
*/
void Ranging_LCD_Display_Handler(void)
{
  //printf("dist:%d \r\n",Dist_data);
  OLED_Distance_Display(modbus_pack->Dist_data);
  //printf("ȫ��ִ��\r\n");
  //OLED_ON_ALL();
//    if (OperContent.LCD_State != LcdState_IDLE)
//    {
//        LCD_UPDATE();
//        OperContent.LCD_State      = LcdState_IDLE;
//        OperContent.DistanceDispEn = 0;
//        OperContent.GetDistFlag    = 0;
//    }
    
    //    else // ����ʱʮ�ֹ�겻��ʾ���ĵ�
    //    {
    //        if (OperContent.CrossDisp != CD_OutsideRing)
    //        {
    //            OperContent.CrossDisp = CD_OutsideRing;
    //            LCD_UPDATE();
    //        }
    //    }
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
            digital_display_clear();
            OperContent.UnitDisp  = UnitDisp_NoShow;
            OperContent.LCD_State = LcdState_REFRESH;
            PowerOffTime_Cnt      = 0;
            HOLD_Config(0);
            LCD_CS_Config(0);
//            delay_1ms(100);
        }
    }
}

void QMC6309_test(void)
{
    #if 1
    uint16_t qmc6309_state;                 // QMC6309������״̬
    float mag_offset[3] = {0};              // �¶���Ĵ�����ƫ��������

    // �ں��㷨��ʼ��
    fusion_ddp(&qmc6309_read_block, &qmc6309_write_reg);

    // ���Դ��룺���ô�����ƫ����
    // for(int8_t i = 0; i < 3; i++)
    // {
    //     main_par->Mag_Offset[i] = 0;
    // }
    // save_config_params(main_par);
    
    // QST�ںϳ�ʼ��
    qmc6309_state = QST_fusion_init(1, mag_offset);  // ʹ���¶���ı���

    // QST_fusion_enable(1);
    
    // �����ʼ��״̬
    switch (qmc6309_state)
    {
        case 0:
            printf("success\r\n");
            break;

        case 1:
            printf("get id fail\r\n");
            break;

        case 2:
            printf("other fail\r\n");
            break;
    }
    
    // IMU״̬����У׼
    // if(main_par->IMU_Param.IMU_State != 1)
    // {
    //   IMU_START = 0;
    //   correcting_imu();
    //   IMU_START = 1;
    // }
    // else
    // {
    //   IMU_START = 1;
    // }

    uint8_t flag;
    
    // cal_mag();

    
    // ������������
    uint8_t array[2] = {0xa2, 0xb2, 0xc2};
    
    #if 0
    // ����ѭ��
    while (1)
    {
        //vIMU_MC3416();
        //magnetic_angle = qmc6309_compass_task();
        //printf("�ų���: %.2f degrees\n", magnetic_angle);
        send_message(0xA1, array, 2);
        //init_sda_exit(SDA_MODE_EXTI);
        delay_1ms(10);
    }
    #endif
    #endif
}

void nvic_config(void)
{
//    nvic_irq_enable(TIMER5_IRQn, 0, 0);
//    nvic_irq_enable(USART2_IRQn, 1, 0);

    //�ж����ȼ��������
    nvic_irq_enable(TIMER5_IRQn, 2, 0);
    nvic_irq_enable(USART1_IRQn, 0, 0);
    //���������жϼ���
    nvic_irq_enable(USART2_IRQn, 1, 0);
}




// ... existing code above ...

// ���ļ�������Ӻ�������
uint8_t Soft_I2C_CheckDevice(uint8_t addr);
uint8_t check_crc(uint8_t *data, uint8_t len, uint8_t crc);

// ... existing code ...



// ���ļ�ĩβ��Ӻ���ʵ��
/**
 * @brief ���I2C�豸��⺯��
 * @param addr �豸��ַ
 * @return 0-�豸���ڣ�1-�豸������
 */
uint8_t Soft_I2C_CheckDevice(uint8_t addr)
{
    // ������Ҫ��������ʵ�����I2Cʵ������д�豸����߼�
    // ͨ����ͨ�������豸��ַ�����ACK��Ӧ���ж��豸�Ƿ����
    Soft_I2C_Start();
    uint8_t ack = 1;
    ack = Soft_I2C_WriteByte(addr);
    Soft_I2C_Stop();
    
    return (ack == 0) ? 0 : 1; // 0��ʾ�豸���ڣ�1��ʾ�豸������
}

/**
 * @brief CRC8У�麯��������SHT40��������
 * @param data ����ָ��
 * @param len ���ݳ���
 * @param crc ���յ���CRCֵ
 * @return 0-CRCУ��ɹ���1-CRCУ��ʧ��
 */
uint8_t check_crc(uint8_t *data, uint8_t len, uint8_t crc)
{
    // SHT40ʹ��CRC8����ʽ��x^8 + x^5 + x^4 + 1 (0x31)
    uint8_t crc_value = 0xFF; // ��ʼֵ
    const uint8_t polynomial = 0x31;
    
    for (uint8_t i = 0; i < len; i++) 
    {
        crc_value ^= data[i];
        for (uint8_t bit = 0; bit < 8; bit++) 
        {
            if (crc_value & 0x80) 
            {
                crc_value = (crc_value << 1) ^ polynomial;
            } 
            else 
            {
                crc_value = (crc_value << 1);
            }
        }
    }
    
    return (crc_value == crc) ? 0 : 1; // 0��ʾCRC��ȷ��1��ʾCRC����
}

// ... existing code below ...




//=================================================================================================
//Hardware_Initial
//=================================================================================================
void MCU_Hardware_InitialSetting(void)
{
//    systick_config();
    
    GPIO_Init();                    // ��ʼ��GPIO��������
    HOLD_Config(1);                 // ����HOLD����Ϊ�ߵ�ƽ�����ֵ�ع���
    delay_1ms(1000);    //����ѹ�ȶ����ԣ�
    
    nvic_config();      //�����Ҫȷ��������~��
    //MCU_USART1_Init();              // ��ʼ��USART1����ͨ��
    
//     /***************** ������������� *****************/
    ADC_Init();                     // ��ʼ��ADCģ��ת��������δ��֤��
//     /***************** ������������� *****************/
    OLED_Init();                    // OLED��ʾ����ʼ��
    
    TIMER5_Init();                     // ��ʱ����ʼ��
    LED_TIMER3();
    LED_RED_SetBrightness(1);
    LED_GREEN_SetBrightness(0);
    
    g_app_keep_ble_from_boot = upgrade_port_take_app_keep_ble_flag();
    BLE_USART2_Init();
    if (!g_app_keep_ble_from_boot)
    {
        BLE_Init();                     // ����ģ���ʼ��
    }
    
		MCU_USART1_Init();              // ��ʼ��USART1����ͨ��
    debug_uart1_log("\r\n[APP] usart1 pa4/pa5 ok\r\n");
    debug_uart1_log(g_app_keep_ble_from_boot ? "[APP] ble=keep\r\n" : "[APP] ble=init\r\n");
		
    // IIC_MC3416
    I2C_GPIO_Config();
    MC3416_Init();

//    while(1)
//    {
       MC3416_IMU_Task();
//        delay_1ms(500);
//    }
    printf("===========================================\r\n");
    
    //����оƬ��ֲ����֤�ɹ���
    QMI8658_IIC_Init();
    Angle_Test();
    
    // QMC6309 �شŴ�����
    bsp_i2c_init();
    qmc6309_init();
    printf("===========================================\r\n");
    QMC6309_test();
    printf("===========================================\r\n\r\n");
    
    #if 1
    //��ʪ�ȴ�����
    // ��ʼ�����I2C
    Soft_I2C_Init();
    delay_1ms(10);
    
    /* USER CODE BEGIN 1 */
    uint16_t num = 0;                   // ѭ��������
    uint8_t writeData[1] = {0xFD};      // SHT40д������ - �߾���ģʽ
    uint8_t readData[6] = {0};          // SHT40��ȡ���ݻ�����
    uint16_t Temp = 0, Humi = 0;        // �¶Ⱥ�ʪ��ԭʼֵ
    double Temperature = 0;             // �������¶�ֵ
    double Humidity = 0;                // ������ʪ��ֵ
    /* USER CODE END 1 */
    
    // ���ȼ��SHT40�Ƿ����
    if(Soft_I2C_CheckDevice(SHT40_ADDR << 1) == 0) 
    {
        printf("SHT40 �豸���ɹ�\r\n");
    } 
    else 
    {
        printf("SHT40 �豸δ�ҵ���ͨ��ʧ��\r\n");
    }
    delay_1ms(10);
    
    // ʹ�����I2C��SHT40���Ͳ�������
    if(Soft_I2C_Write(SHT40_ADDR<<1, writeData, 1) != 0) 
    {
        printf("SHT40 д����ʧ��\r\n");
//        while(1);
    }
    
    delay_1ms(10); // �ȴ�������ɶ�ȡ���� 10ms����
   
    // ʹ�����I2C��SHT40��ȡ��������
    if(Soft_I2C_Read(SHT40_ADDR<<1, readData, 6) != 0) 
    {
        printf("SHT40 ������ʧ��\r\n");
//        while(1);
    }
    
    // ��ӡԭʼ�������ڵ���
    printf("ԭʼ����: ");
    for(int i = 0; i < 6; i++) 
    {
        printf("%02X ", readData[i]);
    }
    printf("\r\n");
    
//     // ���CRCУ��   �� �����Ҫ���ݴ�С�˽���CRC-8У����㡣 ��
//     if(!check_crc(&readData[0], 2, readData[2]) || 
//        !check_crc(&readData[3], 2, readData[5])) 
//     {
//         printf("CRCУ��ʧ��\r\n");
//     }
//    
    // �����¶Ⱥ�ʪ��ֵ
    uint16_t temp_raw = (readData[0] << 8) | readData[1];
    uint16_t humi_raw = (readData[3] << 8) | readData[4];
//    
    Temperature = -45 + 175 * (temp_raw / 65535.0);
    Humidity = -6 + 125 * (humi_raw / 65535.0);
//    
    // ת��Ϊ������ʽ���Ŵ�10����
    Temp = (uint16_t)(Temperature * 10);
    Humi = (uint16_t)(Humidity * 10);
//    
    printf("SHT40 ���Խ��:\r\n");
    printf("�¶�: %.2f ���϶�\r\n", Temperature);
    printf("ʪ��: %.2f %%RH\r\n", Humidity);
//   delay_1ms(1000);
   #endif
    
    #if 1
    // BMP388 ѹ��������
    // /* USER CODE BEGIN 2 */
    /* ��ʼ��ѹ�������� */
    BMP388_I2C_GPIO_Config();
    delay_1ms(10);
    
    uint8_t u8RegData = 0;
    PRESS_EN_SENSOR_TYPY enPressureType;            // ѹ������������ö�ٱ���
    int32_t s32PressureVal = 0, s32TemperatureVal = 0, s32AltitudeVal = 0;  // ѹ�����¶ȡ�����ֵ����

    pressSensorInit(&enPressureType);               // ����ѹ����������ʼ������
    
    /* ��鴫�������� */
    if (PRESS_EN_SENSOR_TYPY_BMP388 == enPressureType)  // �ж��Ƿ�ΪBMP388������
    {
        printf("Pressure sensor is BMP388\n");      // ���������������Ϣ
    }
    else
    {
        printf("Pressure sensor NULL\n");           // ���������δʶ����Ϣ
    }
    
    printf("\r\n /-------------------------------------------------------------/\r\n ");  // ����ָ���

    /* ��ȡ���ִ�������WHO_AM_I�Ĵ��� */
    printf("\n\r who am I  \r\n");                  // �������
    
    /* ��ȡDF-BMP388��WHO_AM_I�Ĵ��� */
    u8RegData = BMP388_SCCB_ReadReg(0x76 << 1, BMP388_REG_ADD_WIA);
    printf("\n\r 77  DF-BMP388 WAI 0x%02x \r\n", u8RegData); // ����ֵ: 0x50 - ���DF-BMP388��IDֵ
    u8RegData = 0;                                  // ����Ĵ������ݱ���
    
    /* ��ȡW-BMP388��WHO_AM_I�Ĵ��� */
    u8RegData = BMP388_SCCB_ReadReg(0x77 << 1, BMP388_REG_ADD_WIA);
    printf("\n\r 76 W-BMP388 WAI 0x%02x \r\n", u8RegData); // ����ֵ: 0x50 - ���W-BMP388��IDֵ
    /* USER CODE END 2 */
    delay_1ms(500);

//    while(1)
    {
        /* USER CODE BEGIN 3 */
        /* ��ȡ���������� */
        pressSensorDataGet(&s32TemperatureVal, &s32PressureVal, &s32AltitudeVal);  // ��ȡ���������ݣ��¶ȡ�ѹ�������Σ�
        
        /* ��ӡ���������� */
        printf("\r\n Pressure: %.2f  Altitude: %.2f Temperature: %.1f\r\n",  // ��ʽ���������������
                (float)s32PressureVal /100,       // ѹ��ֵ����100ת��ΪhPa��λ
                (float)s32AltitudeVal / 100,       // ����ֵ����100ת��Ϊ�׵�λ
                (float)s32TemperatureVal / 100);   // �¶�ֵ����100ת��Ϊ���϶ȵ�λ
        
        /* ��ʱ200ms */
        delay_1ms(1000);                                 // ��ʱ200ms���������ݸ���Ƶ��
    }

    #endif
}


/**
 * @brief 实时读取环境传感器(SHT40温湿度 + BMP388气压/海拔), 返回实际值(未缩放).
 * @note  传感器在 MCU_Hardware_InitialSetting() 中已完成 GPIO/init, 这里仅触发一次采样读取.
 *        返回结构体字段为实际物理量: altitude(m) / temperature(℃) / humidity(%) / pressure(Pa)。
 *        send_scope_to_app_protocol() 内部再做 ×10/+100 等协议缩放。
 */
scope_to_app_protocol_ts read_env_sensors_now(void)
{
    scope_to_app_protocol_ts env;
    // 默认值(读取失败时回退): 0m / 0℃ / 0% / 标准大气压
    env.altitude = 0;
    env.temperature = 0;
    env.humidity = 0;
    env.pressure = 101325;

    /* ---- SHT40: 温度/湿度 ---- */
    {
        uint8_t writeData[1] = {0xFD};      // 高精度测量命令
        uint8_t readData[6] = {0};
        if (Soft_I2C_Write(SHT40_ADDR << 1, writeData, 1) == 0)
        {
            delay_1ms(10);                  // 等待转换完成
            if (Soft_I2C_Read(SHT40_ADDR << 1, readData, 6) == 0)
            {
                uint16_t temp_raw = (readData[0] << 8) | readData[1];
                uint16_t humi_raw = (readData[3] << 8) | readData[4];
                double Temperature = -45 + 175 * (temp_raw / 65535.0);
                double Humidity    = -6 + 125 * (humi_raw / 65535.0);
                if (Humidity < 0)   Humidity = 0;
                if (Humidity > 100) Humidity = 100;
                env.temperature = (int16_t)Temperature;     // ℃
                env.humidity    = (uint16_t)Humidity;       // %
            }
        }
    }

    /* ---- BMP388: 气压/海拔 ---- */
    {
        int32_t s32Temp = 0, s32Press = 0, s32Alti = 0;
        pressSensorDataGet(&s32Temp, &s32Press, &s32Alti);  // 温度×100 / 气压(Pa) / 海拔(m)×100
        if (s32Press > 0)
        {
            env.pressure = (uint32_t)s32Press;              // Pa
            env.altitude = (uint16_t)(s32Alti / 100);       // m
        }
    }

    return env;
}


/*
  ��Ҫ�����߼��������
*/
void primary_func_logic(void)
{
    // ��������־λ
    if(flag_Measure==1)
    {
        flag_Measure=0;  // ���������־

        // test_fal_flash_read_single_byte();
        modbus_data_tx(Raning_instruct,1);  // ���Ͳ��ָ��
        delay_1ms(1);  // ��ʱ1ms
        //�������Ͳ�����ݡ� ������Ҫ���� ��
        send_measurement_result_init_data();
    }
    
    //����
    // modbus_pack->Dist_data = 1000;
    // delay_1ms(100);

//    gui_state->dist_display = modbus_pack->Dist_data;  // ������ʾ��������
    gui_state->element_state.dist_display_state = 1;  // ���þ�����ʾ״̬
    gui_state->element_state.compass_display_state = 1;  // ����������ʾ״̬
    gui_state->element_state.angle_display_state = 1;  // ���ýǶ���ʾ״̬
    gui_state->element_state.horizontal_display_state = 1;  // ����ˮƽ������ʾ״̬

    if(OperContent.DistUnit & 0x01)  // ��鵥λ��־����/�룩
    {
        gui_state->element_state.m_yd_state = 0;  // ����Ϊ�׵�λ��ʾ
        gui_state->dist_display = modbus_pack->Dist_data;  // ������ʾ��������
        // printf("gui_state->dist_display:%d ��\r\n",gui_state->dist_display);
    }
    else
    {
        gui_state->element_state.m_yd_state = 1;  // ����Ϊ�׵�λ��ʾ
        gui_state->dist_display = M_Yd(modbus_pack->Dist_data);  // ������ʾ��������
        // printf("gui_state->dist_display:%d YD\r\n",gui_state->dist_display);
    }
    
    //printf("gui_state->dist_display:%d\r\n",gui_state->dist_display);
    primary_func_lcd(gui_state);  // ������Ҫ����LCD��ʾ
}

// ͨ�����߼��������
void common_axis_logic(void)
{
  static uint8_t first_ca=0;
  if(first_ca==0)
  {
    modbus_data_tx(Common_axis,1);
    first_ca=1;
  }
  if(add_vol==1)
  {
    add_vol=0;
    modbus_data_tx(Common_addVol,1);
  }
  if(red_vol==1)
  {
    red_vol=0;
    modbus_data_tx(Common_redVol,1);
  }
    common_axis_lcd(gui_state);
}

extern void Serial_measure_com1_Protocol(void);
extern volatile uint16_t adc_value[2]; // �洢ADCת����������飬2��ͨ��������[0]������ֵ��[1]�ǵ�����
void ble_detection(void);
void brigthness_swit(void);

void Handctrl_RangingMenu_MainLoop(void)
{
    /** Ranging menu initialization **/
    RangingMenuContentInit();        // ��ʼ�����˵�����
    uint8_t MODE_key_count=0;        // MODE��������������������ģʽ�л�
    // g_data_manager = get_data_manager();  // ����ϵͳ����
    
    // ���������߼��������ȳ��Դ�flash���أ����ʧ�����ʼ��Ĭ�ϲ���
    if(param_manager_init() == -1)  // ��ʼ��Ĭ�ϲ�������
    {
        printf("param_manager_init() failed! Using default parameters.\r\n");
        // param_manager_init();  // ��ʼ��Ĭ�ϲ�������
        
        // g_param_config.backlight_mode = BACKLIGHT_RED;
        // g_param_config.brightness = 10;
//        ͬ����OperContent
        // param_sync_to_opercontent();
        // param_sync_to_opercontent();

        param_save_to_flash();  // ����Ĭ�ϲ�����flash

        param_manager_init();  // ��ʼ��Ĭ�ϲ�������    ����һ����¼���ǳ���д��ɹ�����ȡʧ�ܣ�����ͳɹ��� ���̺���û��������⡣��
    }

    // memset(&g_param_config, 0, sizeof(stParamConfig));
    // // memset(&OperContent, 0, sizeof(stOperationContent));
    // param_sync_to_config();  // ͬ��OperContent��g_param_config

#if 0
    // ��ӡ�ṹ������
    printf("=== g_param_config �ṹ������ ===\r\n");
    printf("DistUnit: %d\r\n", g_param_config.DistUnit);
    printf("UnitDisp: %d\r\n", g_param_config.UnitDisp);
    printf("CrossDisp: %d\r\n", g_param_config.CrossDisp);
    printf("ModeState: %d\r\n", g_param_config.ModeState);
    printf("backlight_mode: %d\r\n", g_param_config.backlight_mode);
    printf("brightness: %d\r\n", g_param_config.brightness);
    printf("=============================\r\n\r\n");

    // ��ӡ�ṹ������
    printf("=== OperContent �ṹ������ ===\r\n");
    printf("AngleDispEn: %d\r\n", OperContent.AngleDispEn);
    printf("AngleDisp: %d\r\n", OperContent.AngleDisp);
    printf("DistanceDispEn: %d\r\n", OperContent.DistanceDispEn);
    printf("DistanceDisp: %d\r\n", OperContent.DistanceDisp);
    printf("DistUnit: %d\r\n", OperContent.DistUnit);
    printf("UnitDisp: %d\r\n", OperContent.UnitDisp);
    printf("CrossDisp: %d\r\n", OperContent.CrossDisp);
    printf("Key_Sel: %d\r\n", OperContent.Key_Sel);
    printf("RngAction: %d\r\n", OperContent.RngAction);
    printf("LCD_State: %d\r\n", OperContent.LCD_State);
    printf("ModeState: %d\r\n", OperContent.ModeState);
    printf("backlight_mode: %d\r\n", OperContent.backlight_mode);
    printf("brightness: %d\r\n", OperContent.brightness);
    printf("=============================\r\n");
#endif
    
    // ����ʱ����Ӧ��flash�е���������  �����·�װһ��API�������жϿ���֮��flash��ȡ�����ݸ��µ������������У���Ӧ���������һ����ʼ��~  �ⲿ���п���Ҫ��������ͼ����
    backlight_control(OperContent.backlight_mode);
    
    //����͸��ģʽ����
    if (g_app_keep_ble_from_boot)
    {
        debug_uart1_log("[APP] ble=skip_at\r\n");
    }
    else
    {
        ble_config_slave_mode();        //�������յ����ݺ��ź�Ҳˢ�¹ػ�ʱ��
    }
    debug_uart1_log(run_mode == 0U ? "[APP] mode=independent\r\n" : "[APP] mode=background\r\n");

    while (1)                        // ��ѭ������������
    {
        upgrade_service_process();
			
			 Serial_measure_com1_Protocol(); //����1 ��ѭ��
			
        // �����������״̬
        ble_detection();
        
        // �������
        if(run_mode==0)              // ����ģʽ��0������ģʽ��1����̨ģʽ��
        {
            primary_func_logic();     // ִ����Ҫ�����߼�����
            
					
            if(RANGE_key_state.key_up==1)  // RANGE���ͷ��¼����
            {
                power_count=0;          // ���õ�Դ�����������ߣ�
                RANGE_key_state.key_up=0;    // �������״̬
                flag_Measure=1;         // ���ò�����־         //�� Ϊʲô��������֮���޷���ࣿ���ⲻ���� ��
            //    printf("RANG���������ش���!\r\n");
            }
            
            if(UP_key_state.key_short==1)    // UP���ͷ��¼����    �����л�
            {
                power_count=0;          // ���õ�Դ����
                UP_key_state.key_short=0;       // �������״̬
                // printf("UP�����̰�!\r\n");
                
                //�����л�
                brigthness_swit();
            }

						
            if(UP_key_state.key_long==1)    // UP�������¼����     �л���λ
            {
                power_count=0;          // ���õ�Դ����
                UP_key_state.key_long=0;       // �������״̬
                // g_data_manager->Unit = (~g_data_manager->Unit) & 0x01;  //��λ�л�
                OperContent.DistUnit = (~OperContent.DistUnit) & 0x01;  //��λ�л�
                // printf("UP������������!\r\n");
            }
            
            if(DOWN_key_state.key_up==1)  // DOWN���ͷ��¼����     �����л�
            {
                power_count=0;          // ���õ�Դ����
                DOWN_key_state.key_up=0;     // �������״̬
                // printf("DOWN���������ش���!\r\n");
                
                // �л�����ģʽ
                toggle_backlight_mode();
            }
        }
    }
}

void ble_detection(void)
{
    // ״̬�������ʼ������
        static uint8_t init_state = 0;           // ��ʼ��״̬��0-�ȴ����ͣ�1-�ȴ�ȷ�ϣ�2-��ʼ�����
        static uint32_t init_retry_timer = 0;    // �ط���ʱ��
        static uint8_t retry_count = 0;          // ���Դ���

	  ble_link_state = BLE_LINK_READ;  
	
    if(ble_link_state==0)
    {
        // ������������״̬
        BLE_MOD_HIGH;       // ����͸��ģʽ   
        
        switch(init_state)
        {
            case 0: // �ȴ���������ͺ�         [ �Ͽ�����֮���Ƿ�Ҫ���·��ͣ� ]
                if(ble_sight_model_sent_success == 0)
                {
                    // ��������ͺ�
                    send_scope_type_init_data();
                    init_state = 1; // ����ȴ�ȷ��״̬
                    init_retry_timer = 0;
                    retry_count = 0;
                }
                break;
                
            case 1: // �ȴ�ȷ�ϻظ�
                // ����Ƿ��յ��ظ�
                if(ble_usart2_rx_complete == 1)
                {
                    ble_usart2_rx_complete = 0;
                    
                    if(ble_usart2_rx_length == PROTOCOL_RESPONSE)
                    {
                        // ����Э�飬����Ƿ�Ϊȷ�ϻظ�
                        uint8_t result = parse_ble_protocol(usart2_rx_buffer, ble_usart2_rx_length);
                        
                        if(result == 0) // ����0��ʾ�ɹ�ȷ��
                        {
                            // ��ʼ����ɣ���������ͨ��ģʽ
                            init_state = 2;
                            ble_sight_model_sent_success = 1;
                            // printf("����ͺŷ���ȷ�ϳɹ�\r\n");
                        }
                    }
                    
                    // ��ս��ջ�����
                    memset(usart2_rx_buffer, 0, sizeof(usart2_rx_buffer));
                    ble_usart2_rx_length = 0;
                }
                
                // ��ʱ�ط����ƣ�ÿ2���ط�һ�Σ��������5�Σ�
                init_retry_timer++;
                // usart1_send_byte(init_retry_timer);
                if(init_retry_timer >= 40000) // Լ2��
                {
                    init_retry_timer = 0;
                    retry_count++;
                    
                    if(retry_count < 5)
                    {
                        // ���·�������ͺ�
                        send_scope_type_init_data();
                        // printf("�ط�����ͺţ����Դ���: %d\r\n", retry_count);
                        // usart1_send_byte(retry_count);
                    }
                    else
                    {
                        // ���Դ������ޣ�ǿ�ƽ�������ģʽ
                        init_state = 2;
                        ble_sight_model_sent_success = 1;
                        // usart1_send_byte(0xFF);
                    }
                }
                break;
                
            case 2: // ����ͨ��ģʽ
                if(ble_usart2_rx_complete == 1)
                {
                    ble_usart2_rx_complete = 0;
                    
                    // ��������Э��
                    uint8_t result = parse_ble_protocol(usart2_rx_buffer, ble_usart2_rx_length);
                    
                    // ��ս��ջ�����
                    memset(usart2_rx_buffer, 0, sizeof(usart2_rx_buffer));
                    ble_usart2_rx_length = 0;
                }
                break;
        }
#if 0

        if(ble_usart2_rx_complete == 1)     // �����������
        {
            ble_usart2_rx_complete = 0;
            
            // �������ݳ����Զ�����Э��
            uint8_t result = parse_ble_protocol(usart2_rx_buffer, ble_usart2_rx_length);
            // uint8_t result;
            
            // if (result == 0) 
            // {
            //     // �����ɹ�������ȷ�ϻظ�
            //     send_response_protocol(0x01); // ���ճɹ�
            // } 
            // else 
            // {
            //     // ����ʧ�ܣ����ʹ���ظ�
            //     send_response_protocol(0x00); // ����ʧ��
            //     // printf("Э�����ʧ�ܣ�������: %d\r\n", result);
            // }

            // ��ս��ջ�����
            memset(usart2_rx_buffer, 0, sizeof(usart2_rx_buffer));
            ble_usart2_rx_length = 0;
        }
            
#if 0
            // ���Է������� - ѭ���������Э��
            static uint32_t test_send_timer = 0;
            static uint8_t protocol_index = 0;
            // static void *protocol = NULL;

            delay_1ms(1000);

            // if (++test_send_timer >= 1000)  // ÿ1000��ѭ������һ��
            {
                test_send_timer = 0;
                
                switch (protocol_index)
                {
                    case 0:
                        // send_command_protocol(get_send_command_protocol_addr());
                        // protocol = get_scope_type_protocol_addr();
                        // usart2_send_data((uint8_t *)protocol, 11);
                        send_scope_type_init_data();
                        // printf("���ͷ���ָ��Э��\r\n");
                        break;
                    case 1:
                        // send_bluetooth_protocol(get_bluetooth_protocol_addr());
                        // protocol = get_default_scope_to_app_protocol();
                        // usart2_send_data((uint8_t *)protocol, 20);
                        send_scope_to_app_init_data();
                        // printf("��������Э��\r\n");
                        break;
                    case 2:
                        // send_firearm_config_protocol(get_firearm_config_protocol_addr());
                        // protocol = get_default_measurement_result_protocol();
                        // usart2_send_data((uint8_t *)protocol, 33);
                        send_measurement_result_init_data();
                        // printf("����ǹ֧����Э��\r\n");
                        break;
                    case 3:
                        send_response_protocol(0x01);   //���Э�������һ��Э���ƺ��г�ͻ����������11�ֽڡ�     
                        // printf("���ͻظ�Э��\r\n");
                        break;
                }
                
                protocol_index = (protocol_index + 1) % 4;  // ѭ���������Э��
            }
#endif
#endif
        }
        else
        {
            BLE_MOD_LOW;    //�Ͽ�����֮�󣬹ر�͸��ģʽ��������ͨģʽ�������ٴ�͸��ģʽ��
//            printf("����δ����!\r\n");
            init_state = 0;
            ble_sight_model_sent_success = 0; init_retry_timer=0; retry_count=0;
        }
}

void brigthness_swit(void)      //��������������Ż� ����Ҫ�Ĳ���ȥ����~��
{
    if(OperContent.backlight_mode == BACKLIGHT_RED || OperContent.backlight_mode == BACKLIGHT_GREEN)
    {
        // ��������ѭ���л�
        static uint8_t brightness_level = 0; // ���ȵ�λ��0,1,2     �� ���У����Ǵ��ڿ���֮���ڵڶ����ȳ��ְ����²ŵ�������ȡ� ��
        static uint8_t initialized = 0;      // ��ʼ����־

        // OperContent.brightness += 10;
        
    //    printf("OperContent.brightness = %d\r\n", OperContent.brightness);
        
        // if(OperContent.brightness > 22)
        // {
        //     OperContent.brightness = 1;
        // }
        
        // �״�����ʱ�����ݵ�ǰ����ֵȷ����ʼ��λ
        if(!initialized)
        {
            initialized = 1;
            // ȷ����ǰ���ȶ�Ӧ�ĵ�λ
            if(OperContent.brightness <= 10) 
            {
                brightness_level = 0;  // �����ȵ�λ
            }
            else if(OperContent.brightness <= 20)
            {
                brightness_level = 1;  // �����ȵ�λ
            }
            else
            {
                brightness_level = 2;  // �����ȵ�λ
            }
        }

        brightness_level = (brightness_level + 1) % 3; // ѭ���л�0->1->2->0...
        
        // ���ö�Ӧ������ֵ
        switch(brightness_level)
        {
            case 0:
                OperContent.brightness = 1;  // �����ȵ�λ
                break;
            case 1:
                OperContent.brightness = 11;  // �����ȵ�λ
                break;
            case 2:
                OperContent.brightness = 21; // �����ȵ�λ
                break;
        }
        
        // Ӧ����������
        adjust_backlight_brightness();
        
//        printf("OperContent.brightness = %d (Level: %d)\r\n", OperContent.brightness, brightness_level);
    }
}

