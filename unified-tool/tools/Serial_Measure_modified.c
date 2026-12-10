#include "Serial_Measure.h"
#include "Params_Manage.h"
#include "ADC_Detection.h"
#include "Rx_HV.h"
#include "systick.h"
#include "string.h"
#include "Client_app.h"
#include "Measuring_F_FPGA.h"
#include "I2_Debug_Switch.h"

#ifdef USING_SERIAL_MEASURE

#define __SERIAL_MEASURE_USART_MODE__ 0 //���ڲ��� USARTģʽ //Э��: 0- �Ĵ���ģʽ(�Ĵ���ӳ��); 1- ͨ��ģʽ(��׼usart�ӿ�)

volatile _Serial_measure_protocol Serial_com_pro = {0};
static CONFIG_PARAMS *Serial_cal_par = OS_NULL;

#define SERIAL_MEASURE_USART_NAME SERIAL_MEASURE_BUS_NAME /* serial �豸���� */
static os_device_t *serial_dev_serial_measure = OS_NULL;  /* serial �豸��� */

#if __SERIAL_MEASURE_USART_MODE__
#define __serial_measure_com_read(n, i)  os_device_read(serial_dev_serial_measure, OS_NULL, n, i)
#define __serial_measure_com_write(n, i) os_device_write(serial_dev_serial_measure, OS_NULL, n, i)
#else
#define __serial_measure_com_read(n, i)  os_serial_read_reg(SERIAL_MEASURE_USART_NAME, n, i)
#define __serial_measure_com_write(n, i) os_serial_write_reg(SERIAL_MEASURE_USART_NAME, n, i)
#endif

static os_vuint8_t M_BrdId    = 0; //ģ��ID
static os_vuint8_t M_Baudrate = 0; //ģ�鲨����

#ifndef SERIAL_MEASURE_TRACE_OPEN
#define SERIAL_MEASURE_TRACE_OPEN I2_SERIAL_MEASURE_TRACE_OPEN
#endif
#define SERIAL_MEASURE_TRACE(...) do { } while (0)

/**
 *  �� �� �� : ���ڲ���ͨ�ų�ʼ��
 *  ��    �� : ��
 *  �� �� ֵ : ��
 */
void Serial_measure_com_Init(void)
{
    os_uint32_t baud_rate;
    
    serial_dev_serial_measure = os_device_find(SERIAL_MEASURE_USART_NAME);
    
    //�򿪴���DMA��������
    os_device_open(serial_dev_serial_measure, OS_SERIAL_FLAG_DMA_RX);
    
    load_config_params();
    Serial_cal_par = get_config_params();
    
    M_BrdId    = Serial_cal_par->Sys_Mode;
    M_Baudrate = Serial_cal_par->Serial_com_baud;
    
    switch(Serial_cal_par->Serial_com_baud)
    {
      #if 0//FAЭ��
        case 0x01:
            baud_rate = 1200;
            break;
        case 0x02:
            baud_rate = 2400;
            break;
        case 0x03:
            baud_rate = 9600;
            break;
        case 0x04:
            baud_rate = 19200;
            break;
        case 0x05:
            baud_rate = 38400;
            break;
        case 0x06:
            baud_rate = 115200;
            break;
        case 0x07:
            baud_rate = 921600;
            break;
        default:
            baud_rate = 115200;
            break;
      #else //55Э��
        case 0x01:
            baud_rate = 9600;
            break;
        case 0x02:
            baud_rate = 14400;
            break;
        case 0x03:
            baud_rate = 19200;
            break;
        case 0x04:
            baud_rate = 38400;
            break;
        case 0x05:
            baud_rate = 57600;
            break;
        case 0x06:
            baud_rate = 115200;
            break;
        case 0x07:
            baud_rate = 230400;
            break;
        default:
            baud_rate = 115200;
            break;
      #endif
    }
    os_device_control(serial_dev_serial_measure, OS_SERIAL_BAUDRATE_SET, &baud_rate); //��ʼ���ô��ڲ�����
}
DEV_INIT_CALL(Serial_measure_com_Init);

/**
 *  �� �� �� : ����������Э��
 *  ��    �� : (in) cmd ��������
 *  �� �� ֵ : ��
 */
void Baud_set_Protocol(os_uint32_t cmd)
{
    os_uint8_t baud_cmd = 0xFF;
    os_uint8_t buff[SERIAL_USER_CMD_LEN] = {0};
    os_uint32_t baud_rate;
    
    switch(cmd)
    {
        case SERIAL_CMD_MSGDATA_BAUD_1200:
            baud_rate = cmd*100;
            baud_cmd  = 0x01;
            break;
        case SERIAL_CMD_MSGDATA_BAUD_2400:
            baud_rate = cmd*100;
            baud_cmd  = 0x02;
            break;
        case SERIAL_CMD_MSGDATA_BAUD_9600:
            baud_rate = cmd*100;
            baud_cmd  = 0x03;
            break;
        case SERIAL_CMD_MSGDATA_BAUD_19200:
            baud_rate = cmd*100;
            baud_cmd  = 0x04;
            break;
        case SERIAL_CMD_MSGDATA_BAUD_38400:
            baud_rate = cmd*100;
            baud_cmd  = 0x05;
            break;
        case SERIAL_CMD_MSGDATA_BAUD_115200:
            baud_rate = cmd*100;
            baud_cmd  = 0x06;
            break;
        case SERIAL_CMD_MSGDATA_BAUD_921600:
            baud_rate = cmd*100;
            baud_cmd  = 0x07;
            break;
        default:
            baud_cmd = 0xFF;
            break;
    }
    
    if(baud_cmd != 0xFF)
    {
        Serial_cal_par->Serial_com_baud = baud_cmd;
        save_config_params(Serial_cal_par);
        
        Serial_cal_par->Serial_com_baud = 0;
        load_config_params();
        
        if(Serial_cal_par->Serial_com_baud == baud_cmd)
        {
            buff[4] = 0x00;
            buff[5] = 0x00;
        }
        else
        {
            buff[4] = 0xFF;
            buff[5] = 0xFF;
        }
    }
    else
    {
        buff[4] = 0xFF;
        buff[5] = 0xFF;
    }
    
    buff[0] = 0xFB;
    buff[1] = 0x07;
    buff[2] = M_BrdId;
    buff[3] = 0x04;
    buff[6] = (os_uint8_t)((SERIAL_CMD_MSGTYPE_BAUD_INFO_CTL & 0x00FF) >> 0);
    buff[7] = (os_uint8_t)((SERIAL_CMD_MSGTYPE_BAUD_INFO_CTL & 0xFF00) >> 8);
    buff[8] = (os_uint8_t)(buff[0] + buff[1] + buff[2] + buff[3]
                         + buff[4] + buff[5] + buff[6] + buff[7]);
    
    __serial_measure_com_write(buff, OS_OBJ_SIZE(buff));
    
    #if 0 // ������Ч/��λ��Ч
    if((buff[4] == 0x00) && (buff[5] == 0x00))
    {
        M_Baudrate = Serial_cal_par->Serial_com_baud;
        os_device_control(serial_dev_serial_measure, OS_SERIAL_BAUDRATE_SET, &baud_rate); //�������ô��ڲ�����
    }
    #else
    baud_rate = baud_rate;
    #endif
}

/**
 *  �� �� �� : ����������Э��
 *  ��    �� : (in) cmd ��������
 *  �� �� ֵ : ��
 */
void Baud_set_Protocol55(os_uint8_t cmd)
{
    os_uint8_t baud_cmd = 0xff;
    os_uint8_t buff[8]  = {0};
    os_uint32_t baud_rate;
    
    switch(cmd)
    {
        case 0x01:
            baud_rate = 9600;
            baud_cmd  = cmd;
            break;
        case 0x02:
            baud_rate = 14400;
            baud_cmd  = cmd;
            break;
        case 0x03:
            baud_rate = 19200;
            baud_cmd  = cmd;
            break;
        case 0x04:
            baud_rate = 38400;
            baud_cmd  = cmd;
            break;
        case 0x05:
            baud_rate = 57600;
            baud_cmd  = cmd;
            break;
        case 0x06:
            baud_rate = 115200;
            baud_cmd  = cmd;
            break;
        case 0x07:
            baud_rate = 230400;
            baud_cmd  = cmd;
            break;
        default:
            baud_cmd = 0xff;
            break;
    }
    
    if(baud_cmd != 0xff)
    {
        Serial_cal_par->Serial_com_baud = baud_cmd;
        save_config_params(Serial_cal_par); //ϵͳ���ò�������
        
        Serial_cal_par->Serial_com_baud = 0;
        load_config_params(); //����ϵͳ���ò���
        
        if(Serial_cal_par->Serial_com_baud == baud_cmd)
        {
            buff[3] = 0x01;
        }
        else
        {
            buff[3] = 0x00;
        }
    }
    else
    {
        buff[3] = 0x00;
    }
    
    buff[0] = 0x55;
    buff[1] = 0xAA;
    buff[2] = 0x01;
    buff[4] = 0xFF;
    buff[5] = 0xFF;
    buff[6] = cmd;
    buff[7] = (os_uint8_t)(buff[0] + buff[1] + buff[2]
                         + buff[3] + buff[4] + buff[5] + buff[6]);
    
    __serial_measure_com_write(buff, OS_OBJ_SIZE(buff));
    
    if(buff[3] == 0x01)
    {
        M_Baudrate = Serial_cal_par->Serial_com_baud;
        os_device_control(serial_dev_serial_measure, OS_SERIAL_BAUDRATE_SET, &baud_rate); //�������ô��ڲ�����
    }
}

/**
 *  �� �� �� : Ӳ��/�����汾��ϢЭ��
 *  ��    �� : (in) cmd  Э������
 *           : (in) data �汾����
 *  �� �� ֵ : ��
 */
void Hal_Soft_version_info_Protocol(os_uint8_t cmd, void *data)
{
    os_uint8_t buff[SERIAL_WORK_CMD_LEN] = {0};
    
    if(cmd == 1)
    {
        os_uint8_t *str = (os_uint8_t *)data;
        
        buff[0] = str[0];
        buff[1] = str[1];
        buff[2] = str[2];
        buff[3] = str[3];
        buff[4] = str[4];
        buff[5] = str[5];
        buff[6] = str[6];
        buff[7] = str[7];
    }
    else if(cmd == 2)
    {
        os_uint16_t ver = *(os_uint16_t *)data;
        
        buff[0] = 0x55;
        buff[1] = 0xAA;
        buff[2] = SERIAL_CMD_SYSTEM_SOFTWARE_VERSION;
        buff[3] = 0x01;
        buff[4] = 0xFF;
        buff[5] = (os_uint8_t)((ver & 0xFF00) >> 8);
        buff[6] = (os_uint8_t)((ver & 0x00FF) >> 0);
        buff[7] = (os_uint8_t)(buff[0] + buff[1] + buff[2]
                             + buff[3] + buff[4] + buff[5] + buff[6]);
    }
    
    __serial_measure_com_write(buff, OS_OBJ_SIZE(buff));
}

/**
 *  �� �� �� : ����ͨ��״̬Ӧ��Э��
 *  ��    �� : (in) state Ӧ��״̬
 *  �� �� ֵ : ��
 */
void Serial_comm_status_reply_Protocol(os_uint8_t state)
{
    os_uint8_t buff[SERIAL_WORK_CMD_LEN] = {0};
    
    buff[0] = 0x55;
    buff[1] = 0xAA;
    buff[2] = SERIAL_CMD_MODULE_COMM_STATE_QUERY;
    buff[3] = state;
    buff[4] = 0xFF;
    buff[5] = 0xFF;
    buff[6] = 0xFF;
    buff[7] = (os_uint8_t)(buff[0] + buff[1] + buff[2]
                         + buff[3] + buff[4] + buff[5] + buff[6]);
    
    __serial_measure_com_write(buff, OS_OBJ_SIZE(buff));
}

/**
 *  �� �� �� : ����Э��(ģ����Ϣ��ѯ)
 *  ��    �� : (in) cmd   ��ѯ����
 *           : (in) info  ��Ϣ����
 *           : (in) state Э��״̬
 *  �� �� ֵ : ��
 */
void Serial_Module_Information_query_Protocol(os_uint8_t cmd, os_uint16_t info, os_uint8_t state)
{
    os_uint8_t buff[SERIAL_WORK_CMD_LEN] = {0};
    
    buff[0] = 0x55;
    buff[1] = 0xAA;
    buff[2] = cmd;
    buff[3] = state;
    buff[4] = 0xFF;
    buff[5] = (os_uint8_t)((info & 0xFF00) >> 8);
    buff[6] = (os_uint8_t)((info & 0x00FF) >> 0);
    buff[7] = (os_uint8_t)(buff[0] + buff[1] + buff[2]
                         + buff[3] + buff[4] + buff[5] + buff[6]);
    
    __serial_measure_com_write(buff, OS_OBJ_SIZE(buff));
}

/**
 *  �� �� �� : ����Э��(ģ����Ϣ��ѯ)
 *  ��    �� : (in) cmd   ��ѯ����
 *           : (in) info  ��Ϣ����
 *           : (in) state Э��״̬
 *  �� �� ֵ : ��
 */
void Serial_Module_Information_query_Protocol2(os_uint8_t cmd, os_uint32_t info, os_uint8_t state)
{
    os_uint8_t buff[SERIAL_WORK_CMD_LEN] = {0};
    
    buff[0] = 0x55;
    buff[1] = 0xAA;
    buff[2] = cmd;
    buff[3] = state;
    buff[4] = (os_uint8_t)((info & 0xFF0000) >> 16);
    buff[5] = (os_uint8_t)((info & 0x00FF00) >> 8);
    buff[6] = (os_uint8_t)((info & 0x0000FF) >> 0);
    buff[7] = (os_uint8_t)(buff[0] + buff[1] + buff[2]
                         + buff[3] + buff[4] + buff[5] + buff[6]);
    
    __serial_measure_com_write(buff, OS_OBJ_SIZE(buff));
}

/**
 *  �� �� �� : ����Э��(ģ���Ʒ���ѯ)
 *           : (in) info  ��Ϣ����
 *  �� �� ֵ : ��
 */
void Serial_Module_ID_query_Protocol(os_uint8_t* info)
{
    os_uint8_t buff[34] = {0};
    os_uint16_t crc = 0;
    os_uint8_t i = 0;
    
    buff[0] = 0xCA;
    buff[1] = 0xCF;
    buff[2] = 30;
    buff[3] = 0xE2;
    
    crc = buff[3];
    for(i=0;i<26;i++)
    {
        buff[i+4] = info[i];
        crc += buff[i+3];
    }
    
    buff[30] = (crc>>8 & 0xff);
    buff[31] = (crc & 0xff);
    buff[32] = 0xFC;
    buff[33] = 0xAC;    
    
    __serial_measure_com_write(buff, OS_OBJ_SIZE(buff));
}

/*
 * F7 设备识别协议响应 (GreenLaser 兼容)
 *
 * 触发: 收到 AA EE F7 00 00 00 00 00 BB FF (10字节, 跟 CC 同帧头)
 * 响应: 53字节 AA EE F7 30 [48字节info] XOR BB FF
 *
 * 48字节info布局 (小端):
 *   [0..3]   device_id  = MCU UID 低32位 (硬件唯一序号)
 *   [4..5]   hw_version = __MODULE_RANGE_INFO__  (=1200)
 *   [6..7]   sw_version = __SOFT_VERSION_INFO__  (=2603)
 *   [8..9]   build_year = __DATE__ 解析 (例 2026)
 *   [10]     build_month (1~12)
 *   [11]     build_day (1~31)
 *   [12..27] model[16]  = __MODULE_ID_INFO__ ("J5A10-F-1200M-")
 *   [28]     build_hour (0~23)
 *   [29]     build_minute (0~59)
 *   [30]     build_second (0~59)
 *   [31]     reserved
 *   [32..35] app_start  = 0x08002000
 *   [36..39] sw_version2 = __SOFT_VERSION_INFO2__ (260301, 完整版本号)
 *   [40..41] fingerprint = get_version_information() (16位累加和指纹)
 *   [42..47] reserved (0)
 *
 * 编译时间戳保证: 每次编译 __DATE__/__TIME__ 都不同, info[8..11/28..30] 都会变化
 *                fingerprint 又是整个 ROM 累加和, 任何代码改动都会让它变
 *                双重保险, 一眼能区分出是哪一版固件
 */

/* 解析 __DATE__ "May 19 2026" 中的月份缩写 */
static os_uint8_t f7_build_month_from_date(const char *d)
{
    if(d[0]=='J' && d[1]=='a') return 1;
    if(d[0]=='F') return 2;
    if(d[0]=='M' && d[2]=='r') return 3;
    if(d[0]=='A' && d[1]=='p') return 4;
    if(d[0]=='M' && d[2]=='y') return 5;
    if(d[0]=='J' && d[2]=='n') return 6;
    if(d[0]=='J' && d[2]=='l') return 7;
    if(d[0]=='A') return 8;
    if(d[0]=='S') return 9;
    if(d[0]=='O') return 10;
    if(d[0]=='N') return 11;
    if(d[0]=='D') return 12;
    return 0;
}

void Serial_F7_Device_Info_Response(void)
{
    static const char build_date[] = __DATE__;
    static const char build_time[] = __TIME__;
    
    os_uint8_t b;
    os_uint8_t xor_val;
    os_uint8_t i;
    os_uint32_t did = *(volatile os_uint32_t *)0x1FFFF7AC;
    os_uint16_t fp = get_version_information();
    os_uint16_t build_year = (os_uint16_t)((build_date[7]-'0')*1000 + (build_date[8]-'0')*100 + (build_date[9]-'0')*10 + (build_date[10]-'0'));
    os_uint8_t build_month = f7_build_month_from_date(build_date);
    os_uint8_t build_day = 0;
    os_uint8_t hdr[4];
    os_uint8_t tail[3];
    
    if(build_date[4] >= '0' && build_date[4] <= '9')
        build_day = (os_uint8_t)(build_date[4] - '0');
    if(build_date[5] >= '0' && build_date[5] <= '9')
        build_day = build_day * 10 + (os_uint8_t)(build_date[5] - '0');
    
    /* 帧头: AA EE F7 30 */
    hdr[0] = 0xAA; hdr[1] = 0xEE; hdr[2] = 0xF7; hdr[3] = 48;
    __serial_measure_com_write(hdr, 4);
    
    xor_val = (os_uint8_t)(0xF7 ^ 48);
    
    /* 逐字节发 48 字节 info，同时算 XOR */
    #define F7_SEND_BYTE(val) do { b = (os_uint8_t)(val); __serial_measure_com_write(&b, 1); xor_val ^= b; } while(0)
    
    /* [0..3] device_id */
    F7_SEND_BYTE(did); F7_SEND_BYTE(did>>8); F7_SEND_BYTE(did>>16); F7_SEND_BYTE(did>>24);
    /* [4..5] hw_version */
    F7_SEND_BYTE(__MODULE_RANGE_INFO__ & 0xFF); F7_SEND_BYTE((__MODULE_RANGE_INFO__>>8) & 0xFF);
    /* [6..7] sw_version */
    F7_SEND_BYTE(__SOFT_VERSION_INFO__ & 0xFF); F7_SEND_BYTE((__SOFT_VERSION_INFO__>>8) & 0xFF);
    /* [8..9] build_year */
    F7_SEND_BYTE(build_year & 0xFF); F7_SEND_BYTE((build_year>>8) & 0xFF);
    /* [10] month, [11] day */
    F7_SEND_BYTE(build_month); F7_SEND_BYTE(build_day);
    /* [12..27] model 16字节 */
    {
        const char *m = __MODULE_ID_INFO__;
        for(i=0; i<16; i++) {
            F7_SEND_BYTE((i < sizeof(__MODULE_ID_INFO__)-1) ? m[i] : 0);
        }
    }
    /* [28] hour [29] min [30] sec [31] 0 */
    F7_SEND_BYTE((build_time[0]-'0')*10 + (build_time[1]-'0'));
    F7_SEND_BYTE((build_time[3]-'0')*10 + (build_time[4]-'0'));
    F7_SEND_BYTE((build_time[6]-'0')*10 + (build_time[7]-'0'));
    F7_SEND_BYTE(0);
    /* [32..35] app_start */
    F7_SEND_BYTE(0x00); F7_SEND_BYTE(0x20); F7_SEND_BYTE(0x00); F7_SEND_BYTE(0x08);
    /* [36..39] sw_version2 */
    F7_SEND_BYTE(__SOFT_VERSION_INFO2__ & 0xFF); F7_SEND_BYTE((__SOFT_VERSION_INFO2__>>8) & 0xFF);
    F7_SEND_BYTE((__SOFT_VERSION_INFO2__>>16) & 0xFF); F7_SEND_BYTE((__SOFT_VERSION_INFO2__>>24) & 0xFF);
    /* [40..41] fingerprint */
    F7_SEND_BYTE(fp & 0xFF); F7_SEND_BYTE((fp>>8) & 0xFF);
    /* [42..47] reserved */
    F7_SEND_BYTE(0); F7_SEND_BYTE(0); F7_SEND_BYTE(0); F7_SEND_BYTE(0); F7_SEND_BYTE(0); F7_SEND_BYTE(0);
    
    #undef F7_SEND_BYTE
    
    /* 帧尾: XOR BB FF */
    tail[0] = xor_val; tail[1] = 0xBB; tail[2] = 0xFF;
    __serial_measure_com_write(tail, 3);
}


/**
 *  �� �� �� : ����Э��(ģ��BrdId����)
 *  ��    �� : (in) id ģ��ID
 *  �� �� ֵ : ��
 */
void Serial_Module_BrdId_Setting_Protocol(os_uint8_t id)
{
    os_uint8_t buff[SERIAL_USER_CMD_LEN] = {0};
    
    Serial_cal_par->Sys_Mode = id;
    save_config_params(Serial_cal_par);
    
    Serial_cal_par->Sys_Mode = 0;
    load_config_params();
    
    if(Serial_cal_par->Sys_Mode == id)
    {
        M_BrdId = Serial_cal_par->Sys_Mode;
        
        buff[4] = 0x00;
        buff[5] = 0x00;
    }
    else
    {
        buff[4] = 0xFF;
        buff[5] = 0xFF;
    }
    
    buff[0] = 0xFB;
    buff[1] = 0x07;
    buff[2] = M_BrdId;
    buff[3] = 0x04;
    buff[6] = (os_uint8_t)((SERIAL_CMD_MSGTYPE_BRDID_INFO_CTL & 0x00FF) >> 0);
    buff[7] = (os_uint8_t)((SERIAL_CMD_MSGTYPE_BRDID_INFO_CTL & 0xFF00) >> 8);
    buff[8] = (os_uint8_t)(buff[0] + buff[1] + buff[2] + buff[3]
                         + buff[4] + buff[5] + buff[6] + buff[7]);
    
    __serial_measure_com_write(buff, OS_OBJ_SIZE(buff));
}

/**
 *  �� �� �� : ����Э��(ģ�������Ϣ��ѯ)
 *  ��    �� : (in) type ��������
 *  �� �� ֵ : ��
 */
void Serial_Module_Parameter_info_query_Protocol(os_uint16_t type)
{
    os_uint8_t buff[SERIAL_USER_CMD_LEN] = {0};
    os_uint16_t value = 0;
    
    if(type == SERIAL_CMD_MSGTYPE_BRDID_INFO_CTL)
    {
        value = M_BrdId;
    }
    else if(type == SERIAL_CMD_MSGTYPE_BAUD_INFO_CTL)
    {
        switch(M_Baudrate)
        {
            case 0x01:
                value = SERIAL_CMD_MSGDATA_BAUD_1200;
                break;
            case 0x02:
                value = SERIAL_CMD_MSGDATA_BAUD_2400;
                break;
            case 0x03:
                value = SERIAL_CMD_MSGDATA_BAUD_9600;
                break;
            case 0x04:
                value = SERIAL_CMD_MSGDATA_BAUD_19200;
                break;
            case 0x05:
                value = SERIAL_CMD_MSGDATA_BAUD_38400;
                break;
            case 0x06:
                value = SERIAL_CMD_MSGDATA_BAUD_115200;
                break;
            case 0x07:
                value = SERIAL_CMD_MSGDATA_BAUD_921600;
                break;
            default:
                break;
        }
    }
    
    buff[0] = 0xFB;
    buff[1] = 0x09;
    buff[2] = M_BrdId;
    buff[3] = 0x04;
    buff[4] = (os_uint8_t)((type  & 0x00FF) >> 0);
    buff[5] = (os_uint8_t)((type  & 0xFF00) >> 8);
    buff[6] = (os_uint8_t)((value & 0x00FF) >> 0);
    buff[7] = (os_uint8_t)((value & 0xFF00) >> 8);
    buff[8] = (os_uint8_t)(buff[0] + buff[1] + buff[2] + buff[3]
                         + buff[4] + buff[5] + buff[6] + buff[7]);
    
    __serial_measure_com_write(buff, OS_OBJ_SIZE(buff));
}

/**
 *  �� �� �� : ����Э��(�������)
 *  ��    �� : (in) dist ��������
 *  �� �� ֵ : ��
 */
void Serial_distance_Protocol(os_uint16_t dist)
{
    os_uint8_t buff[SERIAL_USER_CMD_LEN] = {0};
    
    if(dist > 0)
    {
        buff[4] = 0x01;
        buff[5] = 0x00;
        buff[6] = (os_uint8_t)((dist & 0x00FF) >> 0);
        buff[7] = (os_uint8_t)((dist & 0xFF00) >> 8);
    }
    else
    {
        buff[4] = 0x00;
        buff[5] = 0x00;
        buff[6] = 0x00;
        buff[7] = 0x00;
    }
    
    buff[0] = 0xFB;
    buff[1] = 0x03;
    buff[2] = M_BrdId;
    buff[3] = 0x04;
    buff[8] = (os_uint8_t)(buff[0] + buff[1] + buff[2] + buff[3]
                         + buff[4] + buff[5] + buff[6] + buff[7]);
    
    __serial_measure_com_write(buff, OS_OBJ_SIZE(buff));
}

/**
 *  �� �� �� : ����Э��(�������)
 *  ��    �� : (in) cmd  ��������
 *           : (in) data ��������
 *  �� �� ֵ : ��
 */
void Serial_distance_Protocol55(os_uint8_t cmd, os_uint16_t data)
{
    os_uint8_t buff[8] = {0};
    
    if((cmd == 1) || (cmd == 2))
    {
        buff[2] = SERIAL_CMD_MEASURE_DIST_SINGLE;
        
        if(data > 0)
        {
            buff[3] = 0x01;
            buff[5] = (os_uint8_t)(data >> 8);
            buff[6] = (os_uint8_t) data;
        }
        else
        {
            buff[3] = 0x00;
            buff[5] = 0xFF;
            buff[6] = 0xFF;
        }
    }
    else if(cmd == 3)
    {
        buff[2] = SERIAL_CMD_MEASURE_DIST_CONT_STOP;
        buff[3] = 0x01;
        buff[5] = 0xFF;
        buff[6] = 0xFF;
    }
    
    buff[0] = 0x55;
    buff[1] = 0xAA;
    buff[4] = 0xFF;
    buff[7] = (os_uint8_t)(buff[0] + buff[1] + buff[2]
                         + buff[3] + buff[4] + buff[5] + buff[6]);
    
    __serial_measure_com_write(buff, OS_OBJ_SIZE(buff));
}


/**
 *  �� �� �� : ���ڱ궨Э��(��ѹ+����+�Ƕ�)
 *  ��    �� : (in) cmd1  У׼����
 *           : (in) cmd2  ��ӦУ׼������
 *           : (in) state У׼״̬
 *  �� �� ֵ : ��
 */
void Serial_calibration_Protocol(os_uint8_t cmd1, os_uint8_t cmd2, os_uint8_t state)
{
    os_uint8_t buff[SERIAL_WORK_CMD_LEN] = {0};
    
    buff[0] = 0x55;
    buff[1] = 0xAA;
    buff[2] = cmd1;
    buff[3] = state;
    buff[4] = 0xFF;
    buff[5] = 0xFF;
    buff[6] = cmd2;
    buff[7] = (os_uint8_t)(buff[0] + buff[1] + buff[2]
                         + buff[3] + buff[4] + buff[5] + buff[6]);
    
    __serial_measure_com_write(buff, OS_OBJ_SIZE(buff));
}

/**
 *  �� �� �� : ����Э��(��Ʒ�����á�240401133647��,��(24)-��-��-ʱ-��-��)
 *  ��    �� : (in) ��Ʒ��
 *  �� �� ֵ : ��
 */
void Serial_Module_Id_Setting_Protocol(os_uint8_t* date)
{
    os_uint8_t buff[SERIAL_USER_CMD_LEN] = {0};
    os_uint8_t i =0;
    os_uint16_t crc = 0;
    
    load_config_params();
    Serial_cal_par = get_config_params();
    
    for(i=0;i<12;i++)
    {
        Serial_cal_par->IDentifyX[i] = date[i]; 
    }
    save_config_params(Serial_cal_par);
    
    Serial_cal_par->IDentifyX[11] = 0;
    load_config_params();
    
    if(Serial_cal_par->IDentifyX[11] == date[11])
    {        
        buff[4] = 0x01;
    }
    else
    {
        buff[4] = 0x00;
    }
    
    buff[0] = 0xCA;
    buff[1] = 0xCF;
    buff[2] = 0x05;
    buff[3] = 0xE1;
    buff[5] = (crc>>8 & 0xFF);
    buff[6] = (crc & 0xFF);
    buff[7] = 0xFC;
    buff[8] = 0xAC;
    
    __serial_measure_com_write(buff, OS_OBJ_SIZE(buff));
}

/**
 *  �� �� �� : ����Э��(׼�����Э��)
 *  ��    �� : (in) cmd   �������Ϊ0x77��
 *  �� �� ֵ : ��
 */
void Serial_Module_Ready_Protocol(os_uint8_t cmd)
{
    os_uint8_t buff[SERIAL_WORK_CMD_LEN] = {0};
    
    buff[0] = 0x55;
    buff[1] = 0xAA;
    buff[2] = cmd;
    buff[3] = 0xFF;
    buff[4] = 0xFF;
    buff[5] = 0xFF;
    buff[6] = 0xFF;
    buff[7] = (os_uint8_t)(buff[0] + buff[1] + buff[2]
                         + buff[3] + buff[4] + buff[5] + buff[6]);
    
    __serial_measure_com_write(buff, OS_OBJ_SIZE(buff));
}
#include "stdio.h"
uint8_t Machine_Model_Verification(os_uint8_t Machine_Model[20])
{
	uint8_t status =0;
	char info[24] = __MODULE_ID_INFO2__;
	char model[13] = {0};//���������ͺ�
	char hw[6] = {0};//Ӳ���ͺ�
	char Machine_model[13] ={0};//����
	char Machine_hw[6] = {0};//Ӳ���ͺ�
	uint8_t i=0;
	for(i=0; i<13; i++)
	{
		model[i] = info[i];
		Machine_model[i] = Machine_Model[i];
	}
	for(i=0; i<6; i++)
	{
		hw[i] = info[i+14];
		Machine_hw[i] = Machine_Model[i+14];
	}
	
	status = strcmp(model, Machine_model);
	if(status ==0)
	{
		status = 0;
		status = strcmp(hw, Machine_hw);
		if(status == 0)
		{
			status = 0;
		}
		else
		{
			status = 0x0b;//Ӳ������
		}
	}
	else
	{
		status =0x0a;//���Ͳ���
	}
	
	return status;
}

void Serial_IAP(os_uint8_t status)
{
    os_uint8_t buff[8] = {0};
	uint16_t checksum = 0x01 + status+0x01;
    buff[0] = 0xa5;
    buff[1] = 0x5a;
    buff[2] = 0x08;
    buff[3] = 0x01;
    buff[4] = (os_uint8_t)(checksum);
    buff[5] = (os_uint8_t)(checksum>>8);
    buff[6] = 0x01;
    buff[7] = status;
    
    os_device_write(serial_dev_serial_measure, OS_NULL, buff, OS_OBJ_SIZE(buff));
}
os_int16_t LD_adj_value =0; //LD����ֵ
os_int16_t APD_adj_value =0; //APD����ֵ
os_int16_t Freq_adj_value =0; // Ƶ�ʵ���ֵ
os_uint8_t wave_print_flag=0; //���δ�ӡ��־
os_int16_t Acc_adj_value=0; //�ۼӴ�������ֵ

/**
 *  �� �� �� : LD��ѹ++
 *  ��    �� : os_uint8_t value ���ӵ�ֵ
 *  �� �� ֵ : ��
 */
void wave_print_switch(void)
{
	wave_print_flag =~wave_print_flag;
	if(wave_print_flag)
		printf("��ӡ����\n");
	else
		printf("�˳���ӡ����\n");
}

/**
 *  �� �� �� : LD��ѹ++
 *  ��    �� : os_uint8_t value ���ӵ�ֵ
 *  �� �� ֵ : ��
 */
void LD_ADD(os_uint8_t value)
{
	LD_adj_value += value;
	if(LD_adj_value<-2000 || LD_adj_value>500)
	{
		LD_adj_value =0;
	}
	printf("LD_adj_value %d\n", LD_adj_value);
}

/**
 *  �� �� �� : LD��ѹ--
 *  ��    �� : os_uint8_t value ���ٵ�ֵ
 *  �� �� ֵ : ��
 */
void LD_SUB(os_uint8_t value)
{
	LD_adj_value -= value;
	if(LD_adj_value<-2000 || LD_adj_value>500)
	{
		LD_adj_value =0;
	}
	printf("LD_adj_value %d\n", LD_adj_value);
}

/**
 *  �� �� �� : APD��ѹ++
 *  ��    �� : os_uint8_t value ���ӵ�ֵ
 *  �� �� ֵ : ��
 */
void APD_ADD(os_uint8_t value)
{
	APD_adj_value += value;
	if(APD_adj_value<-100 || APD_adj_value>300)
	{
		APD_adj_value =0;
	}
	printf("APD_adj_value %d\n", APD_adj_value);
}

/**
 *  �� �� �� : APD��ѹ--
 *  ��    �� : os_uint8_t value ���ٵ�ֵ
 *  �� �� ֵ : ��
 */
void APD_SUB(os_uint8_t value)
{
	APD_adj_value -= value;
	if(APD_adj_value<-100 || APD_adj_value>300)
	{
		APD_adj_value =0;
	}
	printf("APD_adj_value %d\n", APD_adj_value);
}

/**
 *  �� �� �� : Ƶ������
 *  ��    �� : os_uint16_t value ���ӵ�ֵ
 *  �� �� ֵ : ��
 */
void freqInc(os_uint16_t value)
{
	Freq_adj_value += value;
	if(Freq_adj_value<-5000 || Freq_adj_value>9000)
	{
		Freq_adj_value =0;
	}
	printf("Freq_adj_value %d\n", Freq_adj_value);
}

/**
 *  �� �� �� : Ƶ�ʼ�С
 *  ��    �� : os_uint16_t value ��С��ֵ
 *  �� �� ֵ : ��
 */
void freqDec(os_uint16_t value)
{
	Freq_adj_value -= value;
	if(Freq_adj_value<-5000 || Freq_adj_value>9000)
	{
		Freq_adj_value =0;
	}
	printf("Freq_adj_value %d\n", Freq_adj_value);
}

/**
 *  �� �� �� : �ۼӴ�������
 *  ��    �� : os_uint16_t value ���ӵ�ֵ
 *  �� �� ֵ : ��
 */
void Acc_Inc(os_uint16_t value)
{
	Acc_adj_value += value;
	if(Acc_adj_value<-200 || Acc_adj_value>1000)
	{
		Acc_adj_value =0;
	}
	printf("Acc_adj_value %d\n", Acc_adj_value);
}

/**
 *  �� �� �� : �ۼӴ�����С
 *  ��    �� : os_uint16_t value ��С��ֵ
 *  �� �� ֵ : ��
 */
void Acc_Dec(os_uint16_t value)
{
	Acc_adj_value -= value;
	if(Acc_adj_value<-200 || Acc_adj_value>1000)
	{
		Acc_adj_value =0;
	}
	printf("Acc_adj_value %d\n", Acc_adj_value);
}
/**
 *  �� �� �� : ���ڲ���ͨ��Э��
 *  ��    �� : ��
 *  �� �� ֵ : ��
 */
void Serial_measure_com_Protocol(void)
{
    os_uint8_t  i = 0;
    os_uint8_t  rx_buff = 0;
    os_uint16_t msgType=0, msgData=0;
    os_uint32_t crc_sum = 0;
    static os_uint8_t byte = 0;
    static os_uint8_t com_mode = 0;
    static os_uint8_t byte_num = SERIAL_WORK_CMD_LEN;
    static os_uint8_t buff[SERIAL_COMM_CMD_MAXLEN] = {0};
	os_uint8_t buff_t[25]= {0}, num=0;
	os_uint8_t MM[20] ={0};
	os_uint8_t IAP_MM_status=0;//�����ͺ��Ƿ���ȷ
	os_uint16_t check_sum =0;
os_uint8_t buff_num=0;

    if(Serial_com_pro.serial_com_lock == 0)
    {
        if(__serial_measure_com_read(&rx_buff, 1) == 1)
        {
            if (rx_buff == 0x1C)
            {
				buff_num =__serial_measure_com_read(buff, 29);
				if(buff_num == 25)
				{
					 //if((buff[0] == 0x00)&&(buff[1] == 0xff)&&(buff[2] == 0x00)&&(buff[3] == 0x01) && (buff[4] == 0xfe))
					for(i=3; i<25; i++)
					{
						 check_sum += buff[i];
						
						//printf("%x\n", buff[i]);
					}
					//printf("%x %x\n", check_sum, (buff[1] + (buff[2]<<8)));
					if(check_sum == (buff[1] + (buff[2]<<8)))
					{
						 for(i=0; i<20; i++)
						 {
							 MM[i] = buff[5+i];
						 }
						IAP_MM_status = Machine_Model_Verification(MM);
						 
						if(IAP_MM_status == 0)
						{
							FPGA_Hal_reset();
							while(FPGA_read_state() == 1);
							FPGA_Send_unsaturation_protocol(0xA0, 0x00);
							FPGA_send_byte(0x64);
							FPGA_Hal_reset();
							
								  /* iap */
							fmc_program(0x06);
							Serial_IAP(IAP_MM_status);
							
			//                delay_ms(100);
							__disable_irq();  // ����ʹ��������� �ر����ж�
							__set_FAULTMASK(1);	//�ر��ж�,ȷ����ת������ ��������ж�,������תʧ��
							NVIC_SystemReset();	  //ϵͳ��λ,��λ��Ĭ�ϴ�MCU����ʼ��ַ��ʼ, Ҳ����BOOT����ʼ��ַ��ʼ, ��������ʹ�APP�ص���BOOT,�ٴ�BOOT��ת��APP��ʱ��, ��ջ�Ѿ������,Ҳ�Ͳ��ᷢ�����
						}
						else
						{
							Serial_IAP(IAP_MM_status);
						}
						
					}
					else
					{
						Serial_IAP(0x06);
					}
				}
            
            }
            if(rx_buff == 0xFA)
            {
                byte = 0;
                byte_num = SERIAL_USER_CMD_LEN;
                com_mode = 1;
                
                buff[byte] = rx_buff;
                byte++;
                
                //��ȡ���ݰ�ͷ&BrdId&���ݳ���
                for(i=byte; i<=3; i++)
                {
                    if(__serial_measure_com_read(&rx_buff, 1) == 1)
                    {
                        buff[byte] = rx_buff;
                        byte++;
                    }
                    else
                    {
                        byte = 0;
                        com_mode = 0;
                        break;
                    }
                }
                
                if(byte != 0)
                {
                    byte_num = 4 + buff[3] + 1;
                    
                    for(i=byte; i<byte_num; i++)
                    {
                        if(__serial_measure_com_read(&rx_buff, 1) == 1)
                        {
                            buff[byte] = rx_buff;
                            byte++;
                        }
                        else
                        {
                            byte = 0;
                            com_mode = 0;
                            break;
                        }
                    }
                }
            }
            else if(rx_buff == 0x55)
            {
                byte = 0;
                byte_num = SERIAL_WORK_CMD_LEN;
                com_mode = 2;
                
                buff[byte] = rx_buff;
                byte++;
                
                for(i=byte; i<byte_num; i++)
                {
                    if(__serial_measure_com_read(&rx_buff, 1) == 1)
                    {
                        buff[byte] = rx_buff;
                        byte++;
                    }
                    else
                    {
                        byte = 0;
                        com_mode = 0;
                        break;
                    }
                }
            }
            else if(rx_buff == 0xAA)
            {
                byte = 0;
                byte_num = SERIAL_DACQ_CMD_LEN;
                com_mode = 3;
                
                buff[byte] = rx_buff;
                byte++;
                
                for(i=byte; i<byte_num; i++)
                {
                    if(__serial_measure_com_read(&rx_buff, 1) == 1)
                    {
                        buff[byte] = rx_buff;
                        byte++;
                    }
                    else
                    {
                        byte = 0;
                        com_mode = 0;
                        break;
                    }
                }
            }
            else if(rx_buff == 0xCA)
            {
                byte = 0;
                byte_num = SERIAL_ID_CMD_LEN;
                com_mode = 4;
                
                buff[byte] = rx_buff;
                byte++;
                
                //��ȡ���ݰ�ͷ&BrdId&���ݳ���
                for(i=byte; i<=3; i++)
                {
                    if(__serial_measure_com_read(&rx_buff, 1) == 1)
                    {
                        buff[byte] = rx_buff;
                        byte++;
                    }
                    else
                    {
                        byte = 0;
                        com_mode = 0;
                        break;
                    }
                }
                
                if(byte != 0)
                {
                    byte_num = 4 + buff[2];
                    
                    for(i=byte; i<byte_num; i++)
                    {
                        if(__serial_measure_com_read(&rx_buff, 1) == 1)
                        {
                            buff[byte] = rx_buff;
                            byte++;
                        }
                        else
                        {
                            byte = 0;
                            com_mode = 0;
                            break;
                        }
                    }
                }
            }
        }
        
        if((byte == byte_num) && (com_mode != 0))
        {
            byte = 0;
            
            if((byte_num == (buff[3]+5)) && (com_mode == 1))
            {
                for(i=0; i<(buff[3]+4); i++)
                {
                    crc_sum += buff[i];
                }
                
                //У�����ݰ�ͷ&DrdId&У���
                if((buff[0] == 0xFA) && ((buff[2] == M_BrdId) || (buff[2] == 0xFF)) && (buff[byte_num-1] == (os_uint8_t)crc_sum))
                {
                    switch(buff[1])
                    {
                        case SERIAL_CMD_MSGCODE_MEASURE_DIST: //�������ָ��
                            msgType = (buff[5] << 8) + buff[4];
                            msgData = (buff[7] << 8) + buff[6];
                            Serial_com_pro.serial_com_type = 1;
                            
                            if((msgType == SERIAL_CMD_MSGTYPE_MDIST_SINGLE) && (msgData != 0x00)) //����/N�ξ������
                            {
                                Serial_com_pro.distance_measurement   = 1;
                                Serial_com_pro.dist_measurement_mode  = 1;
                                Serial_com_pro.dist_measurement_count = msgData;
                            }
                            else if((msgType == SERIAL_CMD_MSGTYPE_MDIST_CONTINUOUS) && (msgData == SERIAL_CMD_MSGDATA_MDIST_CONTINUOUS)) //�����������
                            {
                                Serial_com_pro.distance_measurement   = 2;
                                Serial_com_pro.dist_measurement_mode  = 1;
                                Serial_com_pro.dist_measurement_count = 0;
                            }
                            else if((msgType == SERIAL_CMD_MSGTYPE_MDIST_CONT_STOP) && (msgData == SERIAL_CMD_MSGDATA_MDIST_CONT_STOP)) //ֹͣ�����������
                            {
                                Serial_com_pro.distance_measurement   = 3;
                                Serial_com_pro.dist_measurement_mode  = 1;
                                Serial_com_pro.dist_measurement_count = 0;
                            }
                            break;
                        case SERIAL_CMD_MSGCODE_PARAMETER_SET: //ģ���������ָ��
                            msgType = (buff[5] << 8) + buff[4];
                            msgData = (buff[7] << 8) + buff[6];
                            
                            if(msgType == SERIAL_CMD_MSGTYPE_BRDID_INFO_CTL) //ģ��BrdId����
                            {
                                Serial_com_pro.user_param_set_order |= SERIAL_CMD_MODULE_BRDID_INFO_BIT;
                                Serial_com_pro.user_brdid_set_value = msgData;
                            }
                            else if(msgType == SERIAL_CMD_MSGTYPE_BAUD_INFO_CTL) //ģ�鲨��������
                            {
                                Serial_com_pro.user_param_set_order |= SERIAL_CMD_MODULE_BAUD_INFO_BIT;
                                Serial_com_pro.baud_rate_set_value = msgData;
                            }
                            break;
                        case SERIAL_CMD_MSGCODE_PARAMETER_READ: //ģ�������ѯָ��
                            msgType = (buff[5] << 8) + buff[4];
                            
                            if(msgType == SERIAL_CMD_MSGTYPE_BRDID_INFO_CTL) //ģ��BrdId��ѯ
                            {
                                Serial_com_pro.parameter_query_order |= SERIAL_CMD_MODULE_BRDID_INFO_BIT;
                            }
                            else if(msgType == SERIAL_CMD_MSGTYPE_BAUD_INFO_CTL) //ģ�鲨���ʲ�ѯ
                            {
                                Serial_com_pro.parameter_query_order |= SERIAL_CMD_MODULE_BAUD_INFO_BIT;
                            }
                            break;
                        default:
                            break;
                    }
                }
            }
            else if((byte_num == SERIAL_WORK_CMD_LEN) && (com_mode == 2))
            {
                crc_sum = buff[2] + buff[3] + buff[4] + buff[5] + buff[6];
                
                //У�����ݰ�ͷ&У���
                if((buff[0] == 0x55) && (buff[byte_num-1] == (os_uint8_t)crc_sum))
                {
                    switch(buff[2])
                    {
						case lASER_ENABLE:            //�������
                            Serial_com_pro.distance_measurement   = 1;
							Serial_com_pro.dist_measurement_mode  = 3;
							Serial_com_pro.dist_measurement_stage = 3;  
                            break;
                        case SERIAL_CMD_BAUD_INFO_CTL:            //����������
                            Serial_com_pro.user_param_set_order |= SERIAL55_CMD_MODULE_BAUD_INFO_BIT;
                            Serial_com_pro.baud_rate_set_value = buff[6];   
                            break;
                        case SERIAL_CMD_SYSTEM_HARDWARE_VERSION:  //ϵͳӲ���汾��Ϣ��ѯ
                            Serial_com_pro.version_info = 1;
                            break;
                        case SERIAL_CMD_SYSTEM_SOFTWARE_VERSION:  //ϵͳ�����汾��Ϣ��ѯ
                            Serial_com_pro.version_info = 2;
                            break;
                        case SERIAL_CMD_MODULE_COMM_STATE_QUERY:  //ģ�鴮��ͨѶ״̬��ѯ
                            Serial_com_pro.user_operation_order |= SERIAL_CMD_MODULE_COMM_STATE_BIT;
                            break;
                        case SERIAL_CMD_MODULE_SOFT_INFO_QUERY:   //ģ�������汾��ѯ
                            Serial_com_pro.user_operation_order |= SERIAL_CMD_MODULE_SOFT_INFO_BIT;
                            break;
						case SERIAL_CMD_MODULE_SOFT_INFO_QUERY2:   //ģ�������汾��ѯ������
                            Serial_com_pro.user_operation_order |= SERIAL_CMD_MODULE_SOFT_INFO_BIT2;
                            break;
                        case SERIAL_CMD_MODULE_RANGE_INFO_QUERY:  //ģ������Ϣ��ѯ
                            Serial_com_pro.user_operation_order |= SERIAL_CMD_MODULE_RANGE_INFO_BIT;
                            break;
                        case SERIAL_CMD_MODULE_CAL_INFO_QUERY:    //ģ��궨��Ϣ��ѯ
                            Serial_com_pro.calibration_info = 1;
                            break; 
                        case SERIAL_CMD_INIT_DELAY_INFO_QUERY:    //ģ�鿪ʼ��ʱ��Ϣ��ѯ
                            Serial_com_pro.init_delay_info = 1;
                            break;                        
                        case SERIAL_CMD_MEASURE_DIST_SINGLE: //���ξ������
                            Serial_com_pro.distance_measurement  = 1;
                            Serial_com_pro.dist_measurement_mode = 1;
                            Serial_com_pro.dist_measurement_count = 1;
                            Serial_com_pro.serial_com_type = 0;
                            break;
                        case SERIAL_CMD_MEASURE_DIST_CONTINUOUS: //�����������
                            Serial_com_pro.distance_measurement  = 2;
                            Serial_com_pro.dist_measurement_mode = 1;
                            Serial_com_pro.dist_measurement_count = 0;
                            Serial_com_pro.serial_com_type = 0;
                            break;
                        case SERIAL_CMD_MEASURE_DIST_CONT_STOP: //ֹͣ�����������
                            Serial_com_pro.distance_measurement  = 3;
                            Serial_com_pro.dist_measurement_mode = 1;
                            Serial_com_pro.dist_measurement_count = 0;
                            Serial_com_pro.serial_com_type = 0;
                            break;
                        case SERIAL_CMD_ANGLE_SINGLE: //���νǶȲ���
                            Serial_com_pro.angle_measurement = 1;
                            break;
                        case SERIAL_CMD_ANGLE_CONTINUOUS: //�����ǶȲ���
                            Serial_com_pro.angle_measurement = 2;
                            break;
                        case SERIAL_CMD_ANGLE_CONT_STOP: //ֹͣ�����ǶȲ���
                            Serial_com_pro.angle_measurement = 3;
                            break;
                        case SERIAL_CMD_SYSTEM_CALIBRATION_VOL:   //����/���յ�ѹ�궨
                            Serial_com_pro.sys_calibration = 1;
                            break;
                        case SERIAL_CMD_SYSTEM_CALIBRATION_ANGLE: //�Ƕȱ궨
                            Serial_com_pro.sys_calibration = 2;
                            break;
                        case SERIAL_CMD_SYSTEM_CALIBRATION_DIST:  //����궨
                            Serial_com_pro.sys_calibration  = 3;
                            Serial_com_pro.distance_cal_cmd = buff[6];
                            break;
                        default:
                            break;
                    }
                }
            }
            else if((byte_num == SERIAL_DACQ_CMD_LEN) && (com_mode == 3))
            {
                //У�����ݰ�ͷ&���ݰ�β
                if((buff[0] == 0xAA) && (buff[1] == 0xEE) && (buff[byte_num-2] == 0xBB) && (buff[byte_num-1] == 0xFF))
                {
                    SERIAL_MEASURE_TRACE("[PROTO] dacq_ok cmd=0x%02x stage=%u test=%u raw=%02x %02x %02x %02x tail=%02x %02x\r\n",
                                         buff[2],
                                         buff[3],
                                         buff[4],
                                         buff[0],
                                         buff[1],
                                         buff[2],
                                         buff[3],
                                         buff[byte_num-2],
                                         buff[byte_num-1]);
                    if(buff[2] == 0xCC) //���ξ������(���ݲɼ�ģʽ)
                    {
                        if (Serial_com_pro.distance_measurement != 0)
                        {
                            SERIAL_MEASURE_TRACE("[PROTO] measure_busy_ignore stage=%u distance=%u\r\n",
                                                 buff[3],
                                                 Serial_com_pro.distance_measurement);
                        }
                        else
                        {
                            Serial_com_pro.distance_measurement   = 1;
                            Serial_com_pro.dist_measurement_mode  = 2;
                            Serial_com_pro.dist_measurement_stage = buff[3];
                            SERIAL_MEASURE_TRACE("[PROTO] measure_req mode=%u stage=%u distance=%u\r\n",
                                                 Serial_com_pro.dist_measurement_mode,
                                                 Serial_com_pro.dist_measurement_stage,
                                                 Serial_com_pro.distance_measurement);
                        }
                    }
					switch(buff[2])
					{
						case 0x11: //LD++
						LD_ADD(buff[3]);
						break;
						case 0x12: //LD--
							LD_SUB(buff[3]);
							break;
						case 0x13: //APD++
							APD_ADD(buff[3]);
							break;
						case 0x14: //APD++
							APD_SUB(buff[3]);
							break;
						case 0x15: //Freq++
							freqInc(buff[3]);
							break;
						case 0x16: //Freq--
							freqDec(buff[3]);
							break;
						case 0x17: //Acc++
							Acc_Inc(buff[3]);
							break;
						case 0x18: //Acc--
							Acc_Dec(buff[3]);
							break;
						case 0x20: //���β��
							Serial_com_pro.distance_measurement   = 1;
							Serial_com_pro.dist_measurement_mode  = 2;
							Serial_com_pro.dist_measurement_stage = buff[3];
							Serial_com_pro.measure_test = buff[4];
							break;
						case 0x21: //���δ�ӡ�л�
							wave_print_switch();
							break;
						case 0xF7: //F7 设备识别(GreenLaser兼容)
							Serial_F7_Device_Info_Response();
							break;
						default:
							break; 
					}
                }
				else if((buff[0] == 0xAA) && (buff[1] == 0xBB) && (buff[byte_num-2] == 0xBB) && (buff[byte_num-1] == 0xAA))
				{
                    SERIAL_MEASURE_TRACE("[PROTO] dacq_weiying cmd=0x%02x stage=%u raw=%02x %02x tail=%02x %02x\r\n",
                                         buff[2],
                                         buff[3],
                                         buff[0],
                                         buff[1],
                                         buff[byte_num-2],
                                         buff[byte_num-1]);
					if(buff[2] == 0x01)
					{
						Serial_com_pro.distance_measurement   = 1;
                        Serial_com_pro.dist_measurement_mode  = 3;
                        /* 自定义调试协议: buff[3] 作为测量阶段, 上位机发 2 时直接进入 stage2 扩展回包. */
                        Serial_com_pro.dist_measurement_stage = buff[3];
					}
				}
                else
                {
                    SERIAL_MEASURE_TRACE("[PROTO] dacq_bad raw=%02x %02x %02x %02x tail=%02x %02x len=%u\r\n",
                                         buff[0],
                                         buff[1],
                                         buff[2],
                                         buff[3],
                                         buff[byte_num-2],
                                         buff[byte_num-1],
                                         byte_num);
                }
            }
            else if(com_mode == 4)
            {
                //У�����ݰ�ͷ&���ݰ�β
                if((buff[0] == 0xCA) && (buff[1] == 0xCF) && (buff[byte_num-2] == 0xFC) && (buff[byte_num-1] == 0xAC))
                {
                    if(buff[3] == SERIAL_CMD_MODULE_ID_INFO_SET) //д���Ʒ��
                    {
                        Serial_Module_Id_Setting_Protocol(&buff[4]);
                    }
                    else if(buff[3] == SERIAL_CMD_MODULE_ID_INFO_QUERY)//��ȡ��Ʒ��
                    {
                        Serial_com_pro.identify_info = 1;
                    }
                }
            }
            
            com_mode = 0;
        }
    }
    else
    {
        byte = 0;
        com_mode = 0;
    }
}
CYC10_INIT_CALL(Serial_measure_com_Protocol);

#endif /* end of USING_SERIAL_MEASURE */
