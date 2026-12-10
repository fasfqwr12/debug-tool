#ifndef __SERIAL_MEASURE_H__
#define __SERIAL_MEASURE_H__

#include "osconfig.h"

#ifdef USING_SERIAL_MEASURE

#include "os_serial.h"

//ָ���ܳ���
#define SERIAL_WORK_CMD_LEN 8  //����ָ���
#define SERIAL_USER_CMD_LEN 9  //�û�ָ���
#define SERIAL_DACQ_CMD_LEN 10 //���ݲɼ�ָ���
#define SERIAL_ID_CMD_LEN 32   //��Ʒ��ָ���
#define SERIAL_COMM_CMD_MAXLEN SERIAL_ID_CMD_LEN //ͨ��ָ����󳤶�

//ģ���ѯָ��BITλ
#define SERIAL_CMD_MODULE_COMM_STATE_BIT (1<<0) //ģ�鴮��ͨ��״̬��ѯ
#define SERIAL_CMD_MODULE_SOFT_INFO_BIT  (1<<1) //ģ������汾��ѯ
#define SERIAL_CMD_MODULE_RANGE_INFO_BIT (1<<2) //ģ������Ϣ��ѯ
#define SERIAL_CMD_MODULE_SOFT_INFO_BIT2  (1<<3) //ģ������汾��ѯ


//��������ָ��
#define SERIAL_CMD_BAUD_INFO_CTL            0x01 //���������ò�ѯָ��

#define SERIAL_CMD_INIT_DELAY_INFO_QUERY    0x3C //��ѯ��ʼ�ӳ�ʱ��
#define SERIAL_CMD_INIT_DELAY_INFO_REPLY    0x3D //�ظ���ѯ��ʼ�ӳ�ʱ��

#define SERIAL_CMD_MEASURE_DIST_SINGLE      0x88 //���β���
#define SERIAL_CMD_MEASURE_DIST_CONTINUOUS  0x89 //��������
#define SERIAL_CMD_MEASURE_DIST_CONT_STOP   0x8E //ֹͣ��������

#define SERIAL_CMD_ANGLE_SINGLE             0x8A //���νǶȲ���
#define SERIAL_CMD_ANGLE_CONTINUOUS         0x86 //�����ǶȲ���
#define SERIAL_CMD_ANGLE_CONT_STOP          0x87 //ֹͣ�����ǶȲ���

#define lASER_ENABLE          				0x90 //ֹͣ�����ǶȲ���

#define SERIAL_CMD_SYSTEM_HARDWARE_VERSION  0xB0 //ϵͳӲ���汾��ѯ
#define SERIAL_CMD_SYSTEM_SOFTWARE_VERSION  0xB1 //ϵͳ����汾��ѯ

#define SERIAL_CMD_MODULE_COMM_STATE_QUERY  0xC1 //ģ�鴮��ͨѶ״̬��ѯ
#define SERIAL_CMD_MODULE_SOFT_INFO_QUERY   0xC2 //ģ�������Ϣ��ѯ
#define SERIAL_CMD_MODULE_RANGE_INFO_QUERY  0xC3 //ģ������Ϣ��ѯ
#define SERIAL_CMD_MODULE_SOFT_INFO_QUERY2  0xC4 //ģ�������Ϣ��ѯ������
#define SERIAL_CMD_MODULE_CAL_INFO_QUERY    0xCE //ģ��궨��Ϣ��ѯ

#define SERIAL_CMD_MODULE_ID_INFO_SET       0xE1 //��Ʒ��д��
#define SERIAL_CMD_MODULE_ID_INFO_QUERY     0xE2 //TYPE_VERSION+��Ʒ�����

//F7 设备识别协议(GreenLaser 兼容): TX=AA EE F7 00 00 00 00 00 BB FF, RX=变长 53 字节
#define SERIAL_CMD_F7_DEVICE_INFO           0xF7 //GreenLaser兼容: 获取设备信息(48字节info+编译时间戳+指纹)

//�궨ָ��
#define SERIAL_CMD_SYSTEM_CALIBRATION_VOL   0x66 //����/���յ�ѹ�궨
#define SERIAL_CMD_SYSTEM_CALIBRATION_ANGLE 0x67 //�Ƕȱ궨
#define SERIAL_CMD_SYSTEM_CALIBRATION_DIST  0x68 //����궨

//����ģ������/��ѯָ��BITλ(�ɶ�������)
#define SERIAL_CMD_MODULE_BRDID_INFO_BIT    (1<<0) //ģ��BrdId����/��ѯ
#define SERIAL_CMD_MODULE_BAUD_INFO_BIT     (1<<1) //ģ�鲨��������/��ѯ
#define SERIAL55_CMD_MODULE_BAUD_INFO_BIT   (1<<2) //��׼ģ�鲨��������/��ѯ

//���ƿ���ָ��(�ɶ�������)
#define SERIAL_CMD_MSGCODE_MEASURE_DIST     0x01 //�������ָ��
#define SERIAL_CMD_MSGCODE_PARAMETER_SET    0x06 //��������ָ��
#define SERIAL_CMD_MSGCODE_PARAMETER_READ   0x08 //������ȡָ��
                                            
#define SERIAL_CMD_MSGTYPE_BRDID_INFO_CTL   0x00 //BrdId����/��ѯָ��
#define SERIAL_CMD_MSGTYPE_BAUD_INFO_CTL    0x01 //���������ò�ѯָ��
                                            
#define SERIAL_CMD_MSGDATA_BAUD_1200        12   //������: 1200bps
#define SERIAL_CMD_MSGDATA_BAUD_2400        24   //������: 2400bps
#define SERIAL_CMD_MSGDATA_BAUD_9600        96   //������: 9600bps
#define SERIAL_CMD_MSGDATA_BAUD_19200       192  //������: 19200bps
#define SERIAL_CMD_MSGDATA_BAUD_38400       384  //������: 38400bps
#define SERIAL_CMD_MSGDATA_BAUD_115200      1152 //������: 115200bps
#define SERIAL_CMD_MSGDATA_BAUD_921600      9216 //������: 921600bps
                                            
#define SERIAL_CMD_MSGTYPE_MDIST_SINGLE     0x01 //���β���
#define SERIAL_CMD_MSGTYPE_MDIST_CONTINUOUS 0x01 //��������
#define SERIAL_CMD_MSGTYPE_MDIST_CONT_STOP  0x00 //ֹͣ��������
                                            
#define SERIAL_CMD_MSGDATA_MDIST_SINGLE     0x01 //���β���
#define SERIAL_CMD_MSGDATA_MDIST_CONTINUOUS 0x00 //��������
#define SERIAL_CMD_MSGDATA_MDIST_CONT_STOP  0x00 //ֹͣ��������

typedef struct
{
    os_uint32_t serial_com_type        :1; //����Э������      //0- J5A-55; 1- J5Fa-H22
    os_uint32_t serial_com_lock        :1; //����ͨ��״̬��    //0- ����; 1- ����; (����ĳЩ����Э��ʱ����ʹ��)
    os_uint32_t version_info           :2; //�汾��Ϣ��ѯ����  //0- ��ʼ״̬; 1- Ӳ���汾��Ϣ; 2- ����汾��Ϣ; //(�ڲ�ָ��)
    os_uint32_t user_operation_order   :4; //�û���������      //0- ��ʼ״̬; 0001- ģ�鴮��ͨ��״̬��ѯ; 0010- ģ������汾��ѯ; 0100- ģ������Ϣ��ѯ; 10000- ģ������汾��ѯ������
    os_uint32_t user_param_set_order   :3; //ģ�������������  //0- ��ʼ״̬; 0001- ģ��BrdId����; 0010- ģ�鲨��������;0100- ��׼ģ�鲨��������
    os_uint32_t user_brdid_set_value   :8; //ģ��BrdId����ֵ   //0x00 <-> 0xfe
    os_uint32_t distance_measurement   :2; //�����������      //0- ��ʼ״̬; 1- ���β���; 2- ��������; 3- ֹͣ��������
    os_uint32_t angle_measurement      :2; //�ǶȲ�������       //0- ��ʼ״̬; 1- ���β���; 2- ��������; 3- ֹͣ��������
    os_uint32_t sys_calibration        :4; //ϵͳ��̨�궨����  //0- ��ʼ״̬; 1- ����/���յ�ѹ�궨; 2- �Ƕȱ궨; 3- ����궨; //0x00 <-> 0x0f
    os_uint32_t distance_cal_cmd       :4; //����궨������    //1- 6m; 2- 10m; 3- 35m; 4- 244.5m; 5- 598.5m; //0x00 <-> 0x0f
    os_uint32_t dist_measurement_mode  :2; //�������ģʽ����  //0- ��ʼ״̬; 1- ��ͨ�������; 2- ���ݲɼ�������� 3-΢Ӱ�������� 4-��������
    os_uint32_t dist_measurement_stage :3; //��������ֶ�����  //0x00 <-> 0x07
    /* 32bit */
    
    os_uint32_t baud_rate_set_value    :16; //���������ö����� //12- 1200bps; 24- 2400bps; 96- 9600bps; 192- 19200bps; 384- 38400bps; 1152- 115200bps; 9216- 921600bps; //0x00 <-> 0xffff
    os_uint32_t dist_measurement_count :16; //��������������� //0- ��ʼ״̬; 1- ���β���; 2- ��������; 3- ֹͣ��������
    /* 32bit */
    
    os_uint32_t parameter_query_order  :2;  //������Ϣ��ѯ���� //0- ��ʼ״̬; 0001- ģ��BrdId��ѯ; 0010- ģ�鲨���ʲ�ѯ;
    os_uint32_t calibration_info       :1;  //�궨��Ϣ��ѯ���� //0- ��ʼ״̬; 1- �궨��Ϣ;
    os_uint32_t identify_info          :1;  //��Ʒ����Ϣ��ѯ���� //0- ��ʼ״̬; 1- ��Ʒ����Ϣ;
    
    os_uint32_t init_delay_info        :1;  //�����ӳ���Ϣ��ѯ
	os_uint32_t measure_test		   :4; //���� 0-������� 1-����
}_Serial_measure_protocol;

extern volatile _Serial_measure_protocol Serial_com_pro;

/**
 *  �� �� �� : ����������Э��
 *  ��    �� : (in) cmd ��������
 *  �� �� ֵ : ��
 */
void Baud_set_Protocol(os_uint32_t cmd);

/**
 *  �� �� �� : ����������Э��
 *  ��    �� : (in) cmd ��������
 *  �� �� ֵ : ��
 */
void Baud_set_Protocol55(os_uint8_t cmd);

/**
 *  �� �� �� : Ӳ��/����汾��ϢЭ��
 *  ��    �� : (in) cmd  Э������
 *           : (in) data �汾����
 *  �� �� ֵ : ��
 */
void Hal_Soft_version_info_Protocol(os_uint8_t cmd, void *data);

/**
 *  �� �� �� : ����ͨ��״̬Ӧ��Э��
 *  ��    �� : (in) state Ӧ��״̬
 *  �� �� ֵ : ��
 */
void Serial_comm_status_reply_Protocol(os_uint8_t state);

/**
 *  �� �� �� : ����Э��(ģ����Ϣ��ѯ)
 *  ��    �� : (in) cmd   ��ѯ����
 *           : (in) info  ��Ϣ����
 *           : (in) state Э��״̬
 *  �� �� ֵ : ��
 */
void Serial_Module_Information_query_Protocol(os_uint8_t cmd, os_uint16_t info, os_uint8_t state);

/**
 *  �� �� �� : ����Э��(ģ����Ϣ��ѯ)
 *  ��    �� : (in) cmd   ��ѯ����
 *           : (in) info  ��Ϣ����
 *           : (in) state Э��״̬
 *  �� �� ֵ : ��
 */
void Serial_Module_Information_query_Protocol2(os_uint8_t cmd, os_uint32_t info, os_uint8_t state);
/**
 *  �� �� �� : ����Э��(ģ���Ʒ���ѯ)
 *           : (in) info  ��Ϣ����
 *  �� �� ֵ : ��
 */
void Serial_Module_ID_query_Protocol(os_uint8_t* info);

/**
 *  函 数 名 : Serial_F7_Device_Info_Response
 *  描    述 : F7 协议(GreenLaser 兼容)设备识别响应
 *           : TX  AA EE F7 00 00 00 00 00 BB FF (10字节)
 *           : RX  AA EE F7 30 [48字节info] XOR BB FF (53字节)
 *           : 48字节info布局:
 *           :   [0..3]   device_id  (MCU UID 低32位, 唯一)
 *           :   [4..5]   hw_version (硬件版本=量程, 比如1200)
 *           :   [6..7]   sw_version (软件版本, __SOFT_VERSION_INFO__)
 *           :   [8..9]   build_year (编译年份)
 *           :   [10]     build_month (1~12)
 *           :   [11]     build_day (1~31)
 *           :   [12..27] model[16] (机型字符串, __MODULE_ID_INFO__)
 *           :   [28]     build_hour (0~23)
 *           :   [29]     build_minute (0~59)
 *           :   [30]     build_second (0~59)
 *           :   [31]     reserved
 *           :   [32..35] app_start (0x08002000)
 *           :   [36..39] app_size (实际编译大小, 由链接器填)
 *           :   [40..41] fingerprint (get_version_information(): 16位累加和)
 *           :   [42..47] reserved
 *  参    数 : 无
 *  返 回 值 : 无
 */
void Serial_F7_Device_Info_Response(void);

/**
 *  �� �� �� : ����Э��(ģ��ģ��BrdId����)
 *  ��    �� : (in) id ģ��ID
 *  �� �� ֵ : ��
 */
void Serial_Module_BrdId_Setting_Protocol(os_uint8_t id);

/**
 *  �� �� �� : ����Э��(ģ�������Ϣ��ѯ)
 *  ��    �� : (in) type ��������
 *  �� �� ֵ : ��
 */
void Serial_Module_Parameter_info_query_Protocol(os_uint16_t type);

/**
 *  �� �� �� : ����Э��(�������)
 *  ��    �� : (in) dist ��������
 *  �� �� ֵ : ��
 */
void Serial_distance_Protocol(os_uint16_t dist);

/**
 *  �� �� �� : ����Э��(�������)
 *  ��    �� : (in) cmd  ��������
 *           : (in) data ��������
 *  �� �� ֵ : ��
 */
void Serial_distance_Protocol55(os_uint8_t cmd, os_uint16_t data);

/**
 *  �� �� �� : ���ڱ궨Э��(��ѹ+����+�Ƕ�)
 *  ��    �� : (in) cmd1  У׼����
 *           : (in) cmd2  ��ӦУ׼������
 *           : (in) state У׼״̬
 *  �� �� ֵ : ��
 */
void Serial_calibration_Protocol(os_uint8_t cmd1, os_uint8_t cmd2, os_uint8_t state);

/**
 *  �� �� �� : ���ڲ���ͨ��Э��
 *  ��    �� : ��
 *  �� �� ֵ : ��
 */
void Serial_measure_com_Protocol(void);


/**
 *  �� �� �� : ����Э��(׼�����Э��)
 *  ��    �� : (in) cmd   �������Ϊ0x77��
 *  �� �� ֵ : ��
 */
void Serial_Module_Ready_Protocol(os_uint8_t cmd);

#endif /* end of USING_SERIAL_MEASURE */

#endif /* end of __SERIAL_MEASURE_H__ */
