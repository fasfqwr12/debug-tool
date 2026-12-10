#ifndef __MEASURING_F_FPGA_H__
#define __MEASURING_F_FPGA_H__

#include "osconfig.h"

#if defined(USING_FPGA) && defined(USING_FPGA_F)

#include "os_def.h"
#include "os_mem.h"
#include "systick.h"
#include "Rx_HV.h"
#include "Tx_HV.h"
#include "Set_Thr.h"
#include "FPGA.h"
#include "general.h"
#include "sorting.h"
#include "filter.h"
#include "data_pro.h"
#include "test_config.h"
#include "dist_correction.h"
#include "Data_Acquisition.h"

#define APD_PWM0 60   //~55v
//#define APD_PWM1 200  //~115v
#define APD_PWM1 105    //����ߵ��� //165 //175  //~115v
#define APD_PWM2 120//240  //240//202  //~117v

#define LD_PWM0  2700 //~22v
#define LD_PWM1  2500//2051 //~114v
#define LD_PWM2  2320 //~117v 

#define MINI_DIST __TESTCFG_MIN_DIST__
#define MAX_DIST  __TESTCFG_MAX_DIST__

#define MEAS_DEBUG0 (1 << 0)
#define MEAS_DEBUG1 (1 << 1)
#define MEAS_DEBUG2 (1 << 2)
#define MEAS_DEBUG3 (1 << 3)
#define MEAS_DEBUGX (1 << 4)

#define MEAS_DEBUG_OPEN 0
#define MEASURING_DEBUG(n) ((MEAS_DEBUG_OPEN) & n)

#define MEAS_BUFF_SIZE 1202

#ifndef USING_DATA_ACQUISITION

typedef struct
{
    os_uint16_t dist;   //����
    os_uint16_t width;  //����
    os_uint16_t stage;  //�ֶ�
    os_uint16_t front;  //ǰ��
    os_uint16_t thr;    //�ż�
    os_uint8_t  dbg_ver;          //调试协议版本
    os_uint8_t  stop_reason;      //停止原因
    os_uint8_t  actual_seg_count; //实际累加段数
    os_uint8_t  reserved;         //保留
    os_uint16_t drift;            //峰位漂移
    os_uint16_t anchor_pos;       //首段峰位
    os_uint16_t peak_pos;         //最终峰位
    os_uint16_t peak_val;         //最终峰值
    os_uint16_t noise_max;        //最终噪声上界
    os_uint16_t freq_raw;         //原始频率字
    os_uint16_t add_num_wave;     //累加次数/波形等效倍数
    os_uint16_t apd_vol;          //APD采样值
    os_uint16_t ld_vol;           //LD采样值
    os_int16_t  mcu_temp_x10;     //MCU温度 x10
    os_uint16_t front_dist;       //前沿单独物理对齐距离(raw*100mm)
    os_uint16_t peak_x10;         //峰值精修位置 x10
    os_uint16_t peak_dist;        //峰值单独物理对齐距离(raw*100mm)
    os_uint16_t d_len;  //ԭʼ���ݳ���
    os_uint16_t *d_src; //ԭʼ���ݵ�ַ
}_Acquisition_tab;

#endif /* end of !(USING_DATA_ACQUISITION) */

typedef struct
{
    os_uint16_t rx_pwm;  //���ո�ѹPWMֵ
    os_uint16_t tx_pwm;  //�����ѹPWMֵ
    os_uint16_t freq;    //����Ƶ��
    os_uint16_t delay;   //��ʱ(���ݶ�ȡ��ʼλ��)
    os_uint16_t acc;     //�ۼӴ���(����, FPGA 0xA4)
	os_uint16_t acc_lower; //�ۼ�����, FPGA 0xB0; 0=����ʹ��(�м̳�����Ϊ); >0=ʵ��Ϊ�ۼ��±�����; ==acc=�ۼ�����
	os_uint16_t Thre_jude_num;		 //?????
    os_uint16_t get_num; //�ɼ����ݵ�����
    os_uint16_t *buff;   //�ɼ����ݵĻ�����
    os_uint16_t pre_fpga_thr;//Ԥ�����ֵ�ż�
    os_uint16_t pre_measure_en;//Ԥ���
    os_uint16_t pre_recev_none;//Ԥ��ݲ�������   
	os_uint16_t delay_acc_max;
	os_uint16_t delay_acc_min;
	os_uint16_t freq_ul;//����Ƶ������
	os_uint16_t freq_ll;//����Ƶ������
	os_uint8_t  measure_stage;//�����׶�
	os_uint8_t tx_width;//��������
}_Measure_parameter;

typedef struct
{
    os_uint8_t  mode;       //����ģʽ
    os_uint16_t Uncal_dist; //δ����ֵ
    os_uint16_t Cal_dist;   //У׼����ֵ
	os_uint16_t Freq;		//Ƶ��
}_Measur_res;

/**
 *  �� �� �� : ��������
 *  ��    �� : (in) seg ����ģʽ
 *  �� �� ֵ : _Measur_res�ṹ����
 */
_Measur_res measured_distance(os_uint8_t seg);

/**
 *  �� �� �� : MCU��FpgaͨѶЭ��
 *  ��    �� : os_uint8_t addr �Ĵ�����ַ
 *          :  os_uint16_t reg �Ĵ���ֵ16λ
 
 */
void FPGA_Send_unsaturation_protocol(os_uint8_t addr, os_uint16_t reg);

#endif /* end of USING_FPGA_F */

#endif /* end of __MEASURING_F_FPGA_H__ */
