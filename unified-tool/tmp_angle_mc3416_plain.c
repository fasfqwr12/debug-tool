#include "angle_mc3416.h"
#include <stddef.h>
#include <stdio.h>
#include <math.h>

//���궨�Ƕȵ�ʱ��ʹ�á�
//static CONFIG_PARAMS *mc3416_cal_par = OS_NULL;


 float s_now_pitch = 0; //��ǰ��ȡ�ĸ�����
#define Angle_Offset    1//���Ƕ�����
/**
 *  �� �� �� : MC3416���ó�ʼ��
 *  ��    �� : ��
 *  �� �� ֵ : ��
 */
void MC3416_Configuration(void)
{
    SCCB_Init();
}



/**
 *  �� �� �� : MC3416���ֽڶ�ȡ(I2C)
 *  ��    �� : (in) REG_Address ��ַ
 *  �� �� ֵ : ��
 */
static uint8_t MC3416_Single_Read(uint8_t REG_Address)
{
    uint8_t reg_data;
    
    reg_data=SCCB_ReadReg(MC3416_SLAVE_ADDRESS,REG_Address);

    return reg_data;
}

/**
 *  �� �� �� : MC3416���ֽ�д��(I2C)
 *  ��    �� : (in) REG_Address ��ַ
 *           : (in) REG_Data    ����
 *  �� �� ֵ : ��
 */
void MC3416_Single_Write(uint8_t REG_Address, uint8_t REG_Data)
{   
    SCCB_WriteReg(MC3416_SLAVE_ADDRESS,REG_Address,REG_Data);
}

/**
 *  �� �� �� : MC3416��ʼ��
 *  ��    �� : ��
 *  �� �� ֵ : ��
 */
void MC3416_Init(void)
{
    MC3416_Configuration();
    MC3416_Single_Write(0x07, 0x00);  // standby: allow all configuration registers to be written
    MC3416_MDELAY(2);
    MC3416_Single_Write(0x20, 0x01);  // +/-4g, reserved bits follow datasheet required values
    MC3416_Single_Write(0x08, 0x00);  // 128 Hz
    MC3416_Single_Write(0x09, 0x00);  // release motion block reset
    MC3416_Single_Write(0x07, 0x01);  // wake: continuous sampling
    MC3416_MDELAY(5);
}
//INIT_EXPORT(MC3416_Init, "A");

///**
// *  �� �� �� : �Ƕ�ģ��ͨ�Ų���
// *  ��    �� : ��
// *  �� �� ֵ : ͨ�Ž�� 0- ͨ������; 1- ͨ�Ŵ���
// */
//uint8_t MC3416_Angle_Test(void)
//{
//    uint8_t crc = 0;
//    
//    /* δ�ҵ����ʵ�У����, �˲���Ԥ����� */
//    
//    load_config_params();
//    mc3416_cal_par = get_config_params();
//    
//    return crc;
//}

/**
 *  �� �� �� : ��ȡMC3416��������
 *  ��    �� : ��
 *  �� �� ֵ : MC3416_XYZ_Axis_Data�ṹ�� X, Y, Z������
 */
MC3416_XYZ_Axis_Data MC3416_Read_XYZ_12bit(void)
{
    uint8_t  data_x_l, data_y_l, data_z_l;
    uint16_t data_x_h, data_y_h, data_z_h;
    MC3416_XYZ_Axis_Data XYZ_data;
    
    data_x_h = MC3416_Single_Read(0x0E) & 0x00ff;
    data_x_l = MC3416_Single_Read(0x0D);
    
    data_y_h = MC3416_Single_Read(0x10) & 0x00ff;
    data_y_l = MC3416_Single_Read(0x0F);
    
    data_z_h = MC3416_Single_Read(0x12) & 0x00ff;
    data_z_l = MC3416_Single_Read(0x11);
    
    XYZ_data.data_x = (data_x_h << 8) | data_x_l;
    XYZ_data.data_y = (data_y_h << 8) | data_y_l;
    XYZ_data.data_z = (data_z_h << 8) | data_z_l;
    
    return XYZ_data;
}

/**
 *  �� �� �� : �������˲���
 *  ��    �� : (in)     measure ���˲��Ĳ���ֵ
 *           : (in/out) x_last  ��һ�β���ֵ
 *           : (in/out) p_last  ��һ��Э����
 *  �� �� ֵ : ��
 */
static __inline float __kalman_fileter(float measure, float *x_last, float *p_last)
{
    float x_mid, p_mid, kg;
    float x_now, p_now;
    
    x_mid = *x_last;
    p_mid = *p_last + kal_Q;
    
    kg = p_mid / (p_mid + kal_R);
    x_now = x_mid + kg * (measure - x_mid);
    p_now = (1 - kg) * p_mid;
    
    *x_last = x_now;
    *p_last = p_now;
    
    return x_now;
}

/**
 *  �� �� �� : �Ƕȿ������˲���ȡ
 *  ��    �� : (in) pitch ������
 *  �� �� ֵ : ��
 */
void MC3416_Angle_Kalman_Fileter_Get(float pitch)
{
    uint8_t i = 0;
    
    static uint8_t KmInit = 0;
    static float x_last[MC3416_MAX_FILNUM] = {0};
    static float p_last[MC3416_MAX_FILNUM] = {0};
    
    if(KmInit == 0)
    {
        KmInit = 1;
        
        for(i=0; i<MC3416_MAX_FILNUM; i++)
        {
            x_last[i] = pitch;
            p_last[i] = kal_Q;
        }
        
        s_now_pitch = pitch;
    }
    else
    {
        for(i=0; i<MC3416_MAX_FILNUM; i++)
        {
            pitch = __kalman_fileter(pitch, &x_last[i], &p_last[i]);
        }
        
        s_now_pitch = pitch;
//        printf("Pitch = %f\r\n", s_now_pitch);
    }
}

/**
 *  �� �� �� : �Ƕ����ڲ���
 *  ��    �� : ��
 *  �� �� ֵ : ��
 */
void MC3416_IMU_Task(void)
{
    float X, Y, Z;
    float Pitch = 0.0;
    MC3416_XYZ_Axis_Data XYZ_Data = {0};
    static int8_t first_flag=0;
    
    if(first_flag==0)
    {
        for(uint16_t i=0;i<300;i++)
        {
            XYZ_Data = MC3416_Read_XYZ_12bit();
        }
        first_flag++;        
    }
    XYZ_Data = MC3416_Read_XYZ_12bit();
    //�������ٶ�g=9.8m/s
    X = (float)(XYZ_Data.data_x * 9.8) / 16384;
    Y = (float)(XYZ_Data.data_y * 9.8) / 16384;
    Z = (float)(XYZ_Data.data_z * 9.8) / 16384;
    X = X;
    Y = Y;
    Z = Z;
    
    //��ʽ: =atan2(x,y)*180/3.14159265
    Pitch = (float)((atan2(mc3416_atan2_x, mc3416_atan2_y) * 180) / 3.14159265) + mc3416_offset; //������
//    
  printf("X     = %f\r\n", X);
  printf("Y     = %f\r\n", Y);
  printf("Z     = %f\r\n", Z);
  printf("Pitch = %f\r\n", Pitch);
    
    MC3416_Angle_Kalman_Fileter_Get(Pitch);
}
//CYCLE_INIT_CALL(IMU_Task);

/**
 *  �� �� �� : ��ȡ�Ƕ�
 *  ��    �� : ��
 *  �� �� ֵ : _Angle_res�ṹ��
 */
_Angle_res Get_MC3416_Angle(void)
{
    _Angle_res angle_res = {0};
    angle_res.C_angle  = s_now_pitch;
    angle_res.uC_angle = s_now_pitch;
    //���궨�Ƕȵ�ʱ��ʹ�á�
//    angle_res.C_angle  = s_now_pitch - (mc3416_cal_par->Cal_Angle);
    
    //���궨�Ƕȵ�ʱ��ʹ�á�
//    if(isnan(mc3416_cal_par->Cal_Angle))
//      angle_res.C_angle = s_now_pitch;
    
    return angle_res;
}

/**
 *  �� �� �� : �Ƕ�����
 *  ��    �� : (in) angle  �Ƕ�ֵ
 *           : (in) offset ���ƫ��ֵ
 *           : (in) diff   ��ֵϵ��
 *  �� �� ֵ : ������Ƕ�ֵ
 */
float Angle_Correction(float angle, float offset, float diff)
{
    float res, t_angle, t_offset;
    
    if(offset == 0.0f)
    {
        return angle;
    }
    
    if(offset > 0.0f)
    {
        //���Ƕ�����
        if(angle < -1.0)
        {
            t_angle = ((0-(angle)) / diff); //��ȡ����Ӧ�Ƕ����ֵ
            
            t_offset = offset;
            
            //�������Ƕ����ֵ
            if(t_angle > t_offset)
            {
                t_angle = t_offset;
            }
            
            res = angle + (t_angle);
        }
        else
        {
            res = angle;
        }
    }
    else
    {
        //���Ƕ�����
        if(angle > 1.0f)
        {
            t_angle = (angle / diff); //��ȡ����Ӧ�Ƕ����ֵ
            
            t_offset = 0 - (offset);
            
            //�������Ƕ����ֵ
            if(t_angle > t_offset)
            {
                t_angle = t_offset;
            }
            
            res = angle - (t_angle);
        }
        else
        {
            res = angle;
        }
    }
    
    return res;
}

void vIMU_app(void *pvParameters) {
    

// GUI_ID = SCENE_OFF;
//    GUI_state.angle=1;
//    GUI_state.state.bat_state  = 1; 
    for (;;) {

//        taskENTER_CRITICAL();
        MC3416_IMU_Task();
//        taskEXIT_CRITICAL();
////        printf("d\r\n");
////        delay_us(30000);
////        printf("d\r\n");
////        delay_us(30000);
////        printf("dd\r\n");
////        delay_us(30000);
//        vTaskDelay(30);
        
    }
}


