/**
  ************************************* Copyright ******************************
  *
  *                 (C) Copyright 2022,AGY,China, GCU.
  *                            All Rights Reserved
  *
  *                     By(AGY)
  *
  *
  * FileName   : singnal_process.c
  * Version    : v1.0
  * Author     : AGY
  * Date       : 2022-07-04
  * Description: ���ļ���Ҫ�漰�źŴ�����صĹ���ʵ�֣������źŲɼ���������������λ��Ȳ�����
  * Function List:
      1. combine_ruler: ���ڲ�ͬ���ȵĽ�ϼ��㡣
      2. wave_value_get: ���в��βɼ�������
      3. init_goertzel: ��ʼ�����ϵ����
      4. get_signal_max: ��ȡ�ź����ֵ��
      5. test_verification: ���ݸ������������źŲɼ�����������زο��ź���ز��źŵ���λ�
      6. phase_test: ���Ե�����ظ����ȡ�
      7. wave_value_get: ��ȡ�źŲ��Ρ�
      8. find_apd_vbr: ����APD��ѩ���������ܣ��Ļ�����ѹֵ��
  ******************************************************************************
 */

/* Includes ------------------------------------------------------------------*/
#include "singnal_process.h"
#include "si5351.h"
#include "algorithm.h"
#include "flash.h"
#include "systick.h"
#include "stdlib.h"
#include "adc.h"
#include "timer.h"
#include "hardware_manage.h"
#include "math.h"
#include "string.h"
#include "algorithm.h"
#include "dsp.h"

// ����Ҫ�����ĵ��������ڼ�����λ��صĲ���
#define  POINTS_TO_SAMPLE (NUMONE / 2)
#define  POINTSPAHSE  (360.0/(float)(NUMONE/2))


/*--   �ڲ�����������  ---*/

// ���ڴ洢����ֵ������ֵ�����飬�������ں������źŴ�����㣬�縵��Ҷ�任����ز���
s32 Sin_Buf[POINTS_TO_SAMPLE];
s32 Cos_Buf[POINTS_TO_SAMPLE];




// ���ڱ���Ƿ��ҵ��ڹ�·�����·��APD���·�Χ
u16 Apd_Vol; //�ֶ�����apd
u32 Errortime; //��ֹ���źż��
u16 ADC_ConvertedValuett[320]; //��ȡ�ź�
s16 adpcha;
float  Apd_coffe = 0.880;
u8 apdflag;
u8 fast_apd=0;
// ����ֹͣ��־����
u8 Runing_stop;

static s16 bestapd_cache[2] = {0};
static s16 vbrapd_cache[2] = {0};
static u8 fast_apd_cache[2] = {0};

static u8 apd_mode_index(u8 ld_mode)
{
    if (ld_mode == LD_POWER2)
        return LD_POWER2;
    return LD_POWER1;
}

void apd_store_current_mode(u8 ld_mode)
{
    u8 mode = apd_mode_index(ld_mode);
    bestapd_cache[mode] = ForecaseList.bestapd;
    vbrapd_cache[mode] = ForecaseList.vbrapd;
    fast_apd_cache[mode] = fast_apd;
}

void apd_select_mode(u8 ld_mode)
{
    u8 mode = apd_mode_index(ld_mode);
    ForecaseList.ld_mode = mode;
    if (bestapd_cache[mode] > 0)
        ForecaseList.bestapd = bestapd_cache[mode];
    if (vbrapd_cache[mode] > 0)
        ForecaseList.vbrapd = vbrapd_cache[mode];
    else
        ForecaseList.vbrapd = 0;
    fast_apd = fast_apd_cache[mode];
}

void apd_refresh_dual_cache(void)
{
    u8 request_mode = apd_mode_index(ForecaseList.ld_mode);

    bestapd_cache[LD_POWER1] = bestapd_cache[LD_POWER2] = 0;
    vbrapd_cache[LD_POWER1] = vbrapd_cache[LD_POWER2] = 0;
    fast_apd_cache[LD_POWER1] = fast_apd_cache[LD_POWER2] = 0;

    apd_select_mode(LD_POWER1);
    ForecaseList.vbrapd = 0;
    fast_apd = 0;
    ForecaseList.bestapd = find_apd_vbr(LD_POWER1,0);
    apd_store_current_mode(LD_POWER1);

    apd_select_mode(LD_POWER2);
    ForecaseList.vbrapd = 0;
    fast_apd = 0;
    ForecaseList.bestapd = find_apd_vbr(LD_POWER2,0);
    apd_store_current_mode(LD_POWER2);

    apd_select_mode(request_mode);
    hv_apd_adjust(APD_V);
}




/* -------------------------------- begin  -------------------------------- */
/**
  * @Name    combine_ruler
  * @brief   ��ͬ���ȵĽ�ϼ��㺯������������Ľ�С���ӳ��ȡ��ϴ���ӵ���λ����ͽ�С���ӵ���λ���룬��������յľ���ֵ��
  * @param   jing_length: [����/��] ��С���ӵĳ���
  *             cu_distance: [����/��] �ϴ���ӵ���λ����
  *             jing_distance: [����/��] ��С���ӵ���λ����
  * @retval  ���ؼ���õ������վ���ֵ
  * @author  AGY
  * @Data    2022-07-05
  * 1....
  * <modify staff>:
  * <data>        :
  * <description> :
  * 2....
 **/
/* -------------------------------- end -------------------------------- */
float combine_ruler(float jing_length, float cu_distance, float jing_distance)
{
    float dx, distance, differ_b;
    u16 period;
    period = 0;

    if (jing_length!= 0)
    {
        // ���ݽϴ���ӵ���λ����ͽ�С���ӵĳ��ȼ���������
        period = (u16)(cu_distance / jing_length);
        // ������������
        dx = cu_distance - ((period) * jing_length) - jing_distance;
        // �����ֵ����
        differ_b = dx / jing_length;

        // ���ݲ�ֵ�����������������Եõ���׼ȷ�ľ������
        if (differ_b < -0.5)
            period -= 1;
        if (differ_b > 0.5)
            period += 1;

        // �������յľ���ֵ������ת��Ϊ��10��ϸ�ߵ�ȫ��������ʽ
        distance = jing_distance + (period * jing_length);

//        if (Debug_Mode_Flag)
        {
            // �ڵ���ģʽ�����һЩ�м�����������ڲ鿴��������Ƿ���ȷ
            log(DEBUG_LEVEL, "�ֳ�����%0.3f\r", cu_distance - ((period) * jing_length));
            if (fabs(differ_b) < 0.5)
                log(DEBUG_LEVEL, "����  \r");
            if (differ_b < -0.5)
                log(DEBUG_LEVEL, "��1  \r");
            if (differ_b > 0.5)
                log(DEBUG_LEVEL, "��1  \r");
            // log(DEBUG_LEVEL,  "CU %f  bo=%f\r   dx=%f  period=%d   %0.3f\n",cu_distance,bo,dx,period,distance);
        }
    }

    if (distance < 0)
        distance = 0;

    return distance;
}




/* -------------------------------- begin  -------------------------------- */
/**
  * @Name    init_goertzel
  * @brief   ��ʼ��ϵ�����������ڳ�ʼ��Sin_Buf��Cos_Buf�����е����Һ�����ֵ����Щֵ�������ں������źŴ����㷨����Goertzel�㷨�ȡ�
  * @param   None
  * @retval
  * @author  AGY
  * @Data    2022-07-04
  * 1....
  * <modify staff>:
  * <data>        :
  * <description> :
  * 2....
 **/
/* -------------------------------- end -------------------------------- */
void init_goertzel(void)
{
    uint16_t i, n;
    n = 0;
    for (i = 0; i < POINTS_TO_SAMPLE; i++)
    {
        // ���ݽǶȼ�������ֵ��������1000.0���зŴ󣬿�����Ϊ�˺�������ľ��Ȼ򷽱㴦��
        Sin_Buf[i] = (int32_t)((sin((POINTSPAHSE * i / 360.0) * 3.1415926535897932384626433 * 2.0)) * 1000.0);
        // ͬ�����������ֵ���Ŵ�
        Cos_Buf[i] = (int32_t)((cos((POINTSPAHSE * i / 360.0) * 3.1415926535897932384626433 * 2.0)) * 1000.0);
        n++;
    }
}


// ��ȡ�ź����ֵ����
u16 get_signal_max(void)
{
    long long i;
    long long re, im, vre, vim; // �ֱ����ڼ�¼�����źź�ʵ���źŵ�ʵ�����鲿�������ں��������ӵ��źŴ����л��õ�
    u16 max_vol;      // ���ڴ洢�ҵ����ź����ֵ���������ջ᷵�����ֵ

    // 1����ʼ����������


    // ����¼ʵ�����鲿�ı�������ʼ��Ϊ0��Ϊ������ȷ��ֵ��׼��
    re = im = vre = vim = 0;

    // �����ȶ�������ز���
    // �������д���ԭ���������������DMA0��ͨ��0�Ĵ�����ɱ�־��Full Transfer Flag��
    // �Ͱ봫����ɱ�־��Half Transfer Flag������Ŀǰ��ע�͵��ˣ������ڵ��Թ����������������ʽ
    // dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_FTF);/*CLEAR Channel1 transfer complete flag*/
    // dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_HTF);
    // ����ͨ��ѭ���ȴ�DMA0��ͨ��0�Ĵ�����ɱ�־����λ����ȷ��ĳ�����ݴ�����ز������
    Errortime = 0;
    while (!dma_flag_get(DMA0, DMA_CH0, DMA_FLAG_FTF)) {
        // ������ִ��������Errortime����2000�����������´��������
        if (Errortime > 2000) {
            // ��������ֹͣ��־Ϊ1���������ڸ�֪�������ֳ���ֹͣ������в���
            Runing_stop = 1;
            // ���DMA0��ͨ��0�Ĵ�����ɱ�־��Full Transfer Flag��
            dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_FTF);
            // ���DMA0��ͨ��0�İ봫����ɱ�־��Half Transfer Flag��
            dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_HTF);
            // ���������ʾ��Ϣ
            log(RELEASE_LEVEL,  "error 11----- \n");
            // ����ԭ�������йر��豸��ز�������Ŀǰ��ע�͵��ˣ������ڵ��Թ������в�ͬ�����ʽ
            turn_off_machine();
        }

    }

    // �ٴ����DMA0��ͨ��0�Ĵ�����ɱ�־��Full Transfer Flag���Ͱ봫����ɱ�־��Half Transfer Flag��
    // ����Errortime����Ϊ0��������Ϊ��ȷ��������������֮ǰ״̬Ӱ��
    Errortime = 0;
    dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_FTF);
    dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_HTF);
    Errortime = 0;
    dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_FTF);
    dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_HTF);

    // �Բο��źźͻز��ź�ͬʱ�ɼ����֣����������ѭ�������о���ɼ�������������δ����չʾ��

    // Ѱ���ź����ֵ����
    max_vol = 0;
    // ͨ��ѭ�������ɼ������������ݵ㣨��numȷ��ѭ��������
    for (i = 0; i < IF_MAX_OUT/2; i += 1) {
        // �����ǰ�ɼ���������ֵ���ڵ�ǰ��¼�����ֵmax_vol
        if (ADC_ConvertedValue[i * 2 + 1] > max_vol) {
            // ��������ֵΪ��ǰ�ɼ���������ֵ
            max_vol = ADC_ConvertedValue[i * 2 + 1];
        }
    }

    log(DEBUG_LEVEL,  "max_vol %d \n",max_vol);
    // �����ҵ����ź����ֵ
    return max_vol;
}
#define PI 3.14159265358979323846
#define DEG_TO_RAD(x) ((x) * PI / 180.0)
#define RAD_TO_DEG(x) ((x) * 180.0 / PI)

// Function to unwrap phase angles
float* phase_unwrap(float phases[], int n, float* unwrapped_phases) {
    float prev = phases[0];
    unwrapped_phases[0] = phases[0];
    for (int i = 1; i < n; ++i) {
        float diff = phases[i] - prev;
        if (diff > 180) {
            // Jump from near +180 to near -180
            unwrapped_phases[i] = unwrapped_phases[i-1] + diff - 360;
        } else if (diff < -180) {
            // Jump from near -180 to near +180
            unwrapped_phases[i] = unwrapped_phases[i-1] + diff + 360;
        } else {
            unwrapped_phases[i] = unwrapped_phases[i-1] + diff;
        }
        prev = phases[i];
    }
    return unwrapped_phases;
}

// Function to calculate the quality of signal based on unwrapped phase
float calculate_signal_quality(float phases[], int n) {
    float max_phase = -INFINITY, min_phase = INFINITY;
    float unwrapped_phases[n];

    // Unwrap the phase angles
    phase_unwrap(phases, n, unwrapped_phases);

    // Calculate the maximum and minimum values after unwrapping
    for (int i = 0; i < n; ++i) {
        if (unwrapped_phases[i] > max_phase) max_phase = unwrapped_phases[i];
        if (unwrapped_phases[i] < min_phase) min_phase = unwrapped_phases[i];
    }

    // Calculate the range (max - min) as a measure of signal quality
    float range = max_phase - min_phase;

    // Optionally, you could also compute standard deviation or other statistics here

    return range;
}
/**
 * @brief �Ż�����λ������ - ����ԭʼ����
 */


// ���ݽṹ - ��Ӧԭʼ��pred_list
typedef struct {
    int ax;           // ��Ӧԭʼax
    float signal_quality;   // ��Ӧԭʼshake
    float distortion_std;   // ��Ӧԭʼshizhen
} prediction_result_t;

/**
 * @brief ��һ����λ��0-360�ȷ�Χ
 */
static inline float normalize_phase(float phase) {
    while (phase < 0.0f) phase += 360.0f;
    while (phase >= 360.0f) phase -= 360.0f;
    return phase;
}

/**
 * @brief �����׼��
 */
static float calculate_std_dev(const uint16_t* data, int size, float mean) {
    if (size <= 1) return 0.0f;

    float variance = 0.0f;
    for (int i = 0; i < size; i++) {
        float diff = (data[i] - mean)/mean;
//			log(INFO_LEVEL,"��ֵ%f\n",diff);
        variance += diff * diff;
    }

    return sqrtf(variance / (size - 1))*1000;
}

/**
 * @brief �Ż�����λ��������� - ��Ӧԭʼpredictiondistance����
 */
prediction_result_t optimized_prediction_distance(void) {
    prediction_result_t result = {0};

    // �������� - ��Ӧԭʼ����
    const int num_samples = IF_MAX_OUT;
    const int phase_samples = IF_MAX_OUT / NUMONE;
    const int half_samples = NUMONE / 2;

    long long real_part, imag_part;
    float phase[phase_samples];
    uint16_t max_wave_vol[phase_samples];
    uint16_t min_wave_vol[phase_samples];
    uint16_t diff_wave_vol[phase_samples];
    uint16_t temp_max, temp_min;
    uint32_t mean_max = 0, mean_min = 0;
    float max_vol = 0.0f;

    // DMA��ʼ�� - ��Ӧԭʼ����
    Errortime = 0;
    dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_FTF);
    dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_HTF);

    // ������ѭ�� - ��Ӧԭʼ�����߼�
    int n = 0;
    for (int i = 0; i < phase_samples; i++) {
        real_part = imag_part = 0;
        temp_max = 0;
        temp_min = 5000;

        // IQ��� - ��Ӧԭʼ�ڲ�ѭ��
        for (int j = 0; j < half_samples; j++) {
            uint16_t sample = ADC_ConvertedValue[n * 2 + 1];

            real_part += (long long)(Cos_Buf[j] * sample);
            imag_part += (long long)(Sin_Buf[j] * sample);

            // ���������Сֵ
            if (sample >= temp_max) {
                max_wave_vol[i] = temp_max = sample;
            }
            if (sample <= temp_min) {
                min_wave_vol[i] = temp_min = sample;
            }
            n++;
        }

        // �����ֵ���ۻ�
        diff_wave_vol[i] = max_wave_vol[i] - min_wave_vol[i];
        mean_max += temp_max;
        mean_min += temp_min;

        // ��λ���� - ��Ӧԭʼ����
        phase[i] = atan2f((float)imag_part, (float)real_part) * 180.0f / PI;
        phase[i] = normalize_phase(phase[i]);
    }

    // ����ƽ����ֵ - ��Ӧԭʼtemdifvol����
    uint16_t temp_diff_vol = (mean_max / phase_samples) - (mean_min / phase_samples);

    // �����׼�� - ����ԭʼ����ļ���
    float mean_diff = (float)temp_diff_vol;
    result.distortion_std = calculate_std_dev(diff_wave_vol, phase_samples, mean_diff);

    // Ѱ������ź�ֵ - ��Ӧԭʼ�ڶ���ѭ��
    for (int i = 0; i < IF_MAX_OUT / 2; i++) {
        uint16_t current_value = ADC_ConvertedValue[i * 2 + 1];
        if (current_value > max_vol) {
            max_vol = current_value;
        }
    }

    // �������ս�� - ��Ӧԭʼ����
    result.ax = (int)((max_vol - 2000) * 50);
    result.signal_quality = calculate_signal_quality(phase, phase_samples);

    // ��־��� - ��Ӧԭʼ����
   log(INFO_LEVEL, "result.ax %d quality%f   std%f\n", result.ax,result.signal_quality, result.distortion_std);

    return result;
}



u16  get_calculation_num(long long value, float shake,float std)
{

    u16 num = 50;
	if(std < 100)
	{
    if(shake <= 5)
    {
        if(value  >= 30000)
            num = 5;
        else if(value  >= 20000)
            num = 15;
        else if(value  >= 10000)
            num = 25;
        else
            num = 30;


    }
    else if(shake <= 20)
    {
        if(value  >= 10000)
            num = 45;
        else
            num = 55;
    }
    else
    {

        if(value  >= 10000)
            num = 60;
        else
            num = 65;
    }
	}
	else if(std < 200)
	{
		num = 150;
	}
	else if(std < 300)
	{
		num = 200;
	}
		else if(std >= 300)
	{
		num = 200;
	}



    return num;
}



#include <limits.h>

/**
 * @brief ��� long long ����ԭʼ���ݵĵ������ڸ߶ȱ�׼���㷨
 *
 * @param data    long long ������������
 * @param period  һ�������ڵĲ���������
 * @param count   data �е���Ч����������
 * @return        ��һ����ı�׼�� ��1000
 */
float calculate_cycle_height_std_dev_ll(const long long *data, int period, int count)
{
    // �������
    if (data == NULL || period <= 0 || count < period * 2) {
        log(INFO_LEVEL, "[STD_DEV_LL] �����쳣: period=%d, count=%d\n", period, count);
        return 0.0f;
    }

    int cycle_cnt = count / period;
    if (cycle_cnt <= 1) {
        log(INFO_LEVEL, "[STD_DEV_LL] ����������: %d\n", cycle_cnt);
        return 0.0f;
    }

    uint64_t sum_h = 0ULL;            // ��h
    uint64_t sum_sq_h = 0ULL;         // ��h2

    for (int c = 0; c < cycle_cnt; ++c) {
        long long max_v = LLONG_MIN;
        long long min_v = LLONG_MAX;
        const long long *seg = &data[c * period];

        for (int i = 0; i < period; ++i) {
            long long v = seg[i];
            if (v > max_v) max_v = v;
            if (v < min_v) min_v = v;
        }

        uint64_t height = (uint64_t)(max_v - min_v); // ���θ߶ȣ���֤ 64 λ
        sum_h    += height;
        sum_sq_h += height * height; // ���� 128 λ��Χ���ɱ���������

        log(INFO_LEVEL, "[STD_DEV_LL] cycle %d  max=%lld  min=%lld  height=%u\n", c, max_v, min_v, height);
    }

    if (sum_h == 0) {
        log(INFO_LEVEL, "[STD_DEV_LL] ƽ���߶�Ϊ 0���޷���һ��\n");
        return 0.0f;
    }

    float mean = (float)sum_h / (float)cycle_cnt; // ��ֵ
    float var  = ((double)sum_sq_h - (double)mean * (double)sum_h) / (double)(cycle_cnt - 1); // ����
    if (var < 0) var = 0; // ��ֵ��ȫ

    float std_norm = sqrtf(var) * 1000.0f / mean; // ��һ����1000

    log(INFO_LEVEL, "[STD_DEV_LL] cycle_cnt=%d mean=%f variance=%f std=%f\n", cycle_cnt, mean, var, std_norm);
    return std_norm;
} 
// �������ܣ����ݸ�����ģʽ�����ں�ͨ���Ȳ����������źŲɼ�����������زο��ź���ز��źŵ���λ��
// ����˵����
// mode������ģʽ����ͬ��ֵ���ܶ�Ӧ��ͬ�Ĵ����߼�
// cycle��������ز���������ȷ���ɼ������Ȳ���
// channel��ͨ����Ϣ��������ѡ���ض����ź�Դ����·�����

float test_verification(u8 mode, u16 cycle, u16 channel,u8 cal)
{
    long long i;
    static long long num;    // �ܵĲɼ�����������ȷ������ѭ���ɼ����ݵĴ���
    long long re, im, vre, vim; // �ֱ����ڼ�¼�����źź�ʵ���źŵ�ʵ�����鲿���ں����źŴ�������л��õ�
    long long adc_nub; // ���ڶ�һ������������ݽ��м����������������ݲɼ��Ľ���
    u16 coff_time;    // ����ϵ����λ�ü�����������ĳ�����ݴ����ϵ��λ�ñ�ʶ�й�
    float ver_phase;  // �ο��źŵ���λ��ر��������ں����漰��λ����Ĳ���
    float signal_phase; // �ز��źŵ���λ��ر�����ͬ�����ں���λ��صĴ����߼�
    float difference; // ���ڴ洢�ο��ź���ز��źŵ���λ��������ջ᷵�ظ�ֵ
    static s16 apdvol; // ��̬�������������ڴ洢��APD��ĳ��������������ѩ���������ܣ���صĵ�ѹֵ

    long long nei[NUMONE]; // ���飬���ڴ洢�ɼ����ݵ��ۼӽ������ز�����������;�ں�����������
    long long hui[NUMONE]; // ����nei���飬������һ·���ݵ���ش���
		u32 hui32[NUMONE]; 
    long long neivalue; // ���ڴ洢nei���������ۼӺ��ƽ��ֵ����ش�����
    long long huivalue; // ���ڴ洢hui���������ۼӺ��ƽ��ֵ����ش�����
    u16 bestapd;
    long long ax;
    u8 arraynum;
    float shake;
		
    static prediction_result_t prediresult = {0};

    bestapd  = ForecaseList.bestapd;
    // 1����ʼ����������
    // ��nei��hui�����ǰNUMONE/2��Ԫ�س�ʼ��Ϊ0
    for (i = 0; i < NUMONE / 2; i++)
    {
        hui32[i] =nei[i] = hui[i] = 0;
    }

    // ���ģʽΪ1����ɼ���������ΪIF_MAX_OUT
    //num  = 30*IF_MAX_OUT;
    if (mode == 1)
        num = IF_MAX_OUT;
    adc_nub = coff_time = 0;
    // ����¼ʵ�����鲿�ı�������ʼ��Ϊ0��Ϊ������ȷ��ֵ��׼��
    re = im = vre = vim = 0;
    // �����Ԥ����صĵ�ѹ��Ϣ������ForecaseList��ؽṹ���Ա�����������ط����壩
    // log(DEBUG_LEVEL,  "��ѹ %d \n", ForecaseList.bestapd);

    // ����ͨ����Ϣ�����ض������������RULER_129Mͨ��Ϊ��
  //  num  = 10*IF_MAX_OUT; //����Ϊ�μ�ԭ��
    if (channel == RULER_129M)
    {
        adpcha = 0;

        if(cal != CALMODE)
        {
            apd_select_mode(LD_POWER1);
            hardware_control(LD_PW, ForecaseList.ld_mode);
            delay_1ms(5);
        }

        bestapd  = ForecaseList.bestapd;

        // ����Ԥ���б��е����APD��ѹֵ����APD��ѹ��������
        hv_apd_adjust(bestapd);
        delay_1ms(10);
        apdflag = 0;
        // ������Ե�ѹ��Ϣ
        // log(DEBUG_LEVEL,  "���Ե�ѹ %d \n", ForecaseList.bestapd);
        // ���ݻ�ȡ�����ź����ֵ���㲢����Ԥ�������ֵ�������ȥ2000������50�Ĳ������������ҵ���߼���أ�
				prediresult= optimized_prediction_distance();
				     log(INFO_LEVEL,  "--   ��ֵ%d  ���� %f  ���� %lld  std %f \n",
	                          prediresult.ax,   prediresult.signal_quality		,       num,  prediresult.distortion_std);
        ForecaseList.shake = shake = prediresult.signal_quality		;	
        ax =  ForecaseList.foreoutax =prediresult.ax;
        num  = get_calculation_num(ax,shake,prediresult.distortion_std) ;
        num  = num*IF_MAX_OUT;
			if(cal != CALMODE)
			{
         if(ForecaseList.foreoutax < 10000 ||prediresult.distortion_std>200 )
            //         if(1 )
    {
                ForecaseList.ld_mode = LD_POWER2;
                ForecaseList.bestapd = ForecaseList.bestapd_hh;
    }
        else
        {
            ForecaseList.ld_mode = LD_POWER1;
            ForecaseList.bestapd = ForecaseList.bestapd_ll;
        }
                hardware_control(LD_PW, ForecaseList.ld_mode);
                delay_1ms(5);
                bestapd  = ForecaseList.bestapd;
                hv_apd_adjust(bestapd);
                delay_1ms(10);
	}
         log(INFO_LEVEL,  "-- %d-��ѹ %d ��ֵ%lld  ���� %f  ���� %lld  --distortion_std   %f modeld%d\n",
	                       apdvol,  bestapd,  ax,   shake,       num,  prediresult.distortion_std,ForecaseList.ld_mode);
    }


    // ���ͨ����Ԥ�������ֵ��Ϣ
    // log(DEBUG_LEVEL,  "pinl %d  fuzhi %d", channel, ForecaseList.foreoutax);
    // ����Ԥ�������ֵ��һ�������ɼ�����




    // ���apdflagΪ1���������²���
    if (apdflag == 1)
    {
        // ���ʵ�ʵ�ѹֵ
        log(DEBUG_LEVEL,  "ʵ�ʵ�ѹ %d \n", apdvol);
        // ����ʵ�ʵ�ѹֵ�ٴν���APD��ѹ��������
        hv_apd_adjust(apdvol);
        // delay_1ms(5);
    }
    else if (channel != RULER_129M)
    {
        log(DEBUG_LEVEL,  "11 num %dʵ��fuzhi %d \n", num,ForecaseList.foreoutax);
        if(cal == CALMODE)
            num  = 10*IF_MAX_OUT;
        if(num ==  0)num  = 30*IF_MAX_OUT;
        if(ax < 6000)
            hv_apd_adjust(bestapd  );
        else
            hv_apd_adjust(bestapd);

        log(DEBUG_LEVEL,  "num %dʵ��fuzhi %d \n", num,ForecaseList.foreoutax);
    }


    // ���Ԥ�������ֵ����40000��ͨ��ΪRULER_129M������һϵ�и��ӵ�APD��ز���
    if (ax > 90000 && channel == RULER_129M&& cal!=CALMODE)
    {

        apdflag = 1;
        // �Ƚ�APD��ѹ����Ϊ350
        hv_apd_adjust(APD_V);
        delay_1ms(10);
        // ͨ������find_apd_vbr������ȡAPD�Ļ�����ѹֵ���������������������ҵ����أ�
        apdvol = find_apd_vbr(ForecaseList.ld_mode, 5);
        // ���ݻ�ȡ���Ļ�����ѹֵ�ٴε���APD��ѹ
        hv_apd_adjust(apdvol);
        // delay_1ms(40);
        // ���㲢����adpchaΪԤ��APD��ѹ��ʵ��APD��ѹ�Ĳ�ֵ����ֵ
        // ForecaseList.foreoutax = abs(ForecaseList.bestapd - apdvol) * 100;
        if(bestapd - apdvol < 0)
        {
            apdvol =bestapd;
            adpcha = 0;
        }
        else
        {
            adpcha = bestapd  *Coeff_list.apd2work/Apd_coffe-apdvol;
        }
        hv_apd_adjust(apdvol);
        adc_dma_mode_disable(ADC0);
        dma_channel_disable(SIGNAL_DMA, SIGNAL_DMA_CH);
        // �����ź�ADC�����庬����Ӳ����أ�
        adc_disable(SIGNAL_ADC);
				get_singnal_adc_config(APD_AD,FIND_APD_ADRESS);
        delay_1ms(10);
				
				prediresult= optimized_prediction_distance();
        ForecaseList.shake = shake = prediresult.signal_quality		;	
        ax =prediresult.ax;
        num  = get_calculation_num(ax,shake,prediresult.distortion_std) ;
        num  = num*IF_MAX_OUT;


        log(DEBUG_LEVEL,  "-- %d-��ѹ %d ��ֵ%lld  ���� %f  ���� %lld  distortion_std %f \n",apdvol,bestapd,ax,shake,num,prediresult.distortion_std);
        // ���ݲ�ֵ��С���в�ͬ���ӳٲ���
//        if (abs(bestapd - apdvol) > 30)
//        {
//          //  delay_1ms(30);
//        }
//        else
//        {
//            delay_1ms(abs(bestapd - apdvol));
//        }
        //	log(6,"ʱ��-----------------��\n");
//        // �����ź�ADC�����庬����Ӳ����أ�
//        adc_disable(SIGNAL_ADC);
//        // �����ź�ADC��DMAģʽ��ͬ����Ӳ����أ�
//        adc_dma_mode_disable(SIGNAL_ADC);
        // ��ȡ�ض�APD��ADC������Ϣ���������������������Ӳ����ַ����أ�
//       get_singnal_adc_config(APD_AD, FIND_APD_ADRESS);


    }


    Errortime = 0;
    // �����ȶ�������ز���
    // ���DMA0��ͨ��0�Ĵ�����ɱ�־��Full Transfer Flag���Ͱ봫����ɱ�־��Half Transfer Flag��
    dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_FTF);
    dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_HTF);
    // ����ͨ��ѭ���ȴ�DMA0��ͨ��0�Ĵ�����ɱ�־����λ����ȷ��ĳ�����ݴ�����ز������
//    while (!dma_flag_get(DMA0, DMA_CH0, DMA_FLAG_HTF))
//    {
//        // ������ִ��������Errortime����2000�����������´��������
//        if (Errortime > 2000)
//        {
//            Runing_stop = 1;
//            dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_FTF);
//            dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_HTF);
//            log(RELEASE_LEVEL,  "error 13----- \n");
//            // ����ԭ�������йر��豸��ز�������Ŀǰ��ע�͵��ˣ������ڵ��Թ������в�ͬ�����ʽ
//            turn_off_machine();
//        }
//    }

//    // �ٴ����DMA0��ͨ��0�Ĵ�����ɱ�־��Full Transfer Flag���Ͱ봫����ɱ�־��Half Transfer Flag��������Errortime����Ϊ0
//    Errortime = 0;
//    dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_FTF);
//    dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_HTF);


    // �Բο��źźͻز��ź�ͬʱ�ɼ�����

    // ��ʼ�����ڿ������������ı���
    arraynum = 0;
		  log(INFO_LEVEL,  "num %dʵ��fuzhi %d \n", num,ForecaseList.foreoutax);
    // 2�������ۼӲ�������
    for (i = 0; i < num; i += 2)
    {
        // ���ɼ����������ۼӵ�nei�����Ӧλ��
        nei[arraynum] += ADC_ConvertedValue[adc_nub];
        adc_nub += 1;
        // ����һ���ɼ����������ۼӵ�hui�����Ӧλ��
        hui[arraynum] += ADC_ConvertedValue[adc_nub];
        adc_nub += 1;
        arraynum++;
        // ��arraynum�ﵽNUMONE/2ʱ������Ϊ0��ʵ��ѭ����������
        if (arraynum == (NUMONE / 2))
            arraynum = 0;

        // ���¼��д��뱻ע�͵��ˣ�������֮ǰ���������źŴ����ʽ�ļ���
        // re += (long long)(Cos_Buf[coff_time] * ((s32)ADC_ConvertedValue[adc_nub]));
        // im += (long long)(Sin_Buf[coff_time] * ((s32)ADC_ConvertedValue[adc_nub++]));
        // vre += (long long)(Cos_Buf[coff_time] * ((s32)ADC_ConvertedValue[adc_nub]));
        // vim += (long long)(Sin_Buf[coff_time++] * ((s32)ADC_ConvertedValue[adc_nub++]));
        // log(DEBUG_LEVEL,  "re  %lld Cos_Buf[coff_time] %d  zhi%d \n", re, Cos_Buf[coff_time], (((u32)ADC_ConvertedValue[adc_nub]) & 0x0000ffff));

        // ��adc_nub�ﵽIF_MAX_OUTʱ���������²���
        if (adc_nub == IF_MAX_OUT)
        {
            // ѭ���ȴ�DMA0��ͨ��0�Ĵ�����ɱ�־����λ����ȷ��ĳ�����ݴ�����ز������
            while (!dma_flag_get(DMA0, DMA_CH0, DMA_FLAG_FTF))
            {
                // log(DEBUG_LEVEL,  "gougoug+++\n");
                if (Errortime > 2000)
                {
                    Runing_stop = 1;
                    log(RELEASE_LEVEL,  "error 6----- \n");
                    // ����ԭ�������йر��豸��ز�������Ŀǰ��ע�͵��ˣ������ڵ��Թ������в�ͬ�����ʽ
                    turn_off_machine();
                }
            }
            Errortime = 0;
            dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_FTF);
            dma_flag_clear(DMA0, DMA_CH0, DMA_FLAG_HTF);

            adc_nub = 0;
            coff_time = 0;
        }
    }
	
		
		
//		float std;
//		std  = calculate_cycle_height_std_dev_ll(hui,NUMONE,IF_MAX_OUT);
// log(1,  "stdwwww  %f \n",std);
    // �����ź�DMAͨ�������庬����Ӳ����أ�
    adc_dma_mode_disable(ADC0);
    dma_channel_disable(SIGNAL_DMA, SIGNAL_DMA_CH);
    // �����ź�ADC�����庬����Ӳ����أ�
    adc_disable(SIGNAL_ADC);


    huivalue = neivalue = 0;

    u16 max,temp;
    max= 0;
    max = hui[0] /(num/40);
    // ����nei��hui�������ݵ��ۼӺͣ����ֱ�洢��neivalue��huivalue������
    for (i = 0; i < (NUMONE / 2); i++)
    {
        temp = hui[i] /(num/40);
        if(temp >= max)
        {
            max  =temp;
        }
        neivalue += nei[i];
        huivalue += hui[i];
        // ���¼��д���������ź�ʵ�����鲿��صļ��㣬�����������λ������й�
        re += (long long)(Cos_Buf[i] * (nei[i]));
        im += (long long)(Sin_Buf[i] * (nei[i]));
        vre += (long long)(Cos_Buf[i] * (hui[i]));
        vim += (long long)(Sin_Buf[i] * (hui[i]));
        // log(DEBUG_LEVEL,  "%lld \n", hui[i]);
    }
//    if (channel != RULER_129M)
//        ForecaseList.foreoutax = (max - 2000) * 50;

    log(1,  "max %d \n",max);
    // ����nei��hui�������ݵ�ƽ��ֵ
    neivalue /= NUMONE / 2;
    huivalue /= NUMONE / 2;
    // log(DEBUG_LEVEL,  "neivalue %lld huivalue %lld \n ", neivalue, huivalue);
    for (i = 0; i < NUMONE / 2; i++)
    {
        // log(DEBUG_LEVEL,  "%lld \n", nei[i]);
    }

    // 3���������λ��ͷ�ֵ����
    // ���ݼ���õ���ʵ�����鲿����ο��źŵ���λ
    ver_phase = atan2((double)vim, (double)vre) * 180.0 / 3.1415926;
    // ���ݼ���õ���ʵ�����鲿����ز��źŵ���λ
    signal_phase = atan2((double)im, (double)re) * 180.0 / 3.1415926;

    // ����huivalue��neivalue�Ĵ�С��ϵȷ����λ��ļ��㷽ʽ
    if (huivalue < neivalue)
    {
        difference = signal_phase - ver_phase; //��λ��
        log(INFO_LEVEL,  "huivalue < neivalue  !!!\n");
    }
    else
    {
        difference = ver_phase - signal_phase; //��λ��
        log(INFO_LEVEL,  "huivalue > neivalue  \n");
    }

    // ȷ����λ����0��360��֮��
    if (difference < 0)
        difference = difference + 360.0;
    if (difference > 360)
        difference = difference - 360.0;
    log(INFO_LEVEL,  " ���� %d  ver_phase%f  signal_phase%f  difference %f\n",ForecaseList.ld_mode ,ver_phase,signal_phase,difference);
    // log(DEBUG_LEVEL,  "��λ1 %f  ��λ2 %f ��λ��Ϊ %f \n", ver_phase, signal_phase, difference);

    // ���ģʽΪ1���������²���������������ز��ź��������
    if (mode == 1)
    {
        log(DEBUG_LEVEL,  "�ز��ź�\n");
        for (i = 0; i < IF_MAX_OUT / 2; i++)
        {
            ADC_ConvertedValuett[i] = ADC_ConvertedValue[i * 2];
        }
        for (i = 0; i < IF_MAX_OUT / 2; i++)
        {
            log(DEBUG_LEVEL,  "%d \n", ADC_ConvertedValuett[i]);
        }

        for (i = 0; i < IF_MAX_OUT / 2; i++)
        {
            ADC_ConvertedValuett[i] = ADC_ConvertedValue[i * 2 + 1];
        }
        // log(DEBUG_LEVEL,  "�ز��ź�\n");
        for (i = 0; i < IF_MAX_OUT / 2; i++)
        {
            log(DEBUG_LEVEL,  "%d \n", ADC_ConvertedValuett[i]);
        }
    }

    return difference;
}

/**********************************************************************************************
 *���� �� ������int32_t My_Atan(long long x, long long y)
 *����    �ܡ����ж������ڵڼ�����  ���� ʵ�����鲿
 *���ӿڱ�������x ʵ��  y �鲿
 *���ڲ�����������
 *���� �� ֵ����z  ��Ӧ�ĽǶ�
 *��׫ д �ˡ���         ׫д���ڣ�  2021��1��4��
 *���� �� �ˡ���         �޸����ڣ�                �޸�ԭ��
 ***********************************************************************************************/
int32_t My_Atan(long long x, long long y)
{
    const u32 angle[] = {11520, 6801, 3593, 1824, 916, 458, 229, 115, 57, 29, 14, 7, 4, 2, 1};

    u8 j = 0;
    long long x_new, y_new;
    int32_t angleSum = 0;
    int32_t z;

    if(x<0)
    {
        if(y==0) {
            z=18000;
            return z;
        }
        x=0-x;/*?2,3??*/
        for(j = 0; j < 15; j++)
        {
            if(y > 0)
            {
                x_new = x + (y >> j);
                y_new = y - (x >> j);
                x = x_new;
                y = y_new;
                angleSum += angle[j];
            }
            else
            {
                x_new = x - (y >> j);
                y_new = y + (x >> j);
                x = x_new;
                y = y_new;
                angleSum -= angle[j];
            }
        }
        z =100*angleSum;
        z=18000-z/256;
        return z;
    }

    if(x==0)
    {
        if(y>0)	{
            z=9000;
            return z;
        }
        else		{
            z=27000;
            return z;
        }
    }

    else/*?1,4??*/
    {
        if(y==0) {
            z=0;
            return z;
        }
        for(j = 0; j < 15; j++)
        {
            if(y > 0)
            {
                x_new = x + (y >> j);
                y_new = y - (x >> j);
                x = x_new;
                y = y_new;
                angleSum += angle[j];
            }
            else
            {
                x_new = x - (y >> j);
                y_new = y + (x >> j);
                x = x_new;
                y = y_new;
                angleSum -= angle[j];
            }
        }
        z =100*angleSum;
        if(z>0) {
            z=z/256;
            return z;
        }
        z=36000+z/256;
        return z;
    }
}


/* -------------------------------- begin  -------------------------------- */
/**
  * @Name    phase_test
  * @brief   ���Ե�����ظ�����
  * @param   	channel         Ƶ�ʵ�ѡ��
							filter_times    ���ݸ���
							num             �ɼ�����
							out_ld_pw       �������
							mode            ģʽ���л�
  * @retval  ������ѵ���λֵ

  * @author  AGY
  * @Data    2022-07-04
  * 1. ...
  * <modify staff>:
  * <data>        :
  * <description> :
  * 2. ...
 **/
/* -------------------------------- end -------------------------------- */

// �������ܣ����ݸ�����ͨ�����˲��������ɼ�������������ʺ�ģʽ�Ȳ���������һϵ�в�������ȡ�������źŵ���λ���ݣ����շ����˲������λ���ݡ�
// ����˵����
// channel����ʾƵ�ʵ�ѡ�񣬿�������ȷ��Ҫ�ɼ����ź�Ƶ��������á�
// filter_times�����ݸ���������ָ���������ݴ�������˲��Ȳ������Ĵ�����
// num���ɼ�������ȷ��ÿ�βɼ��ź�ʱ�����ݵ�������
// out_ld_pw��������ʣ������뼤�ⷢ������Ӳ����������������йء�
// mode��ģʽ���л�����ͬ��ģʽ���ܶ�Ӧ��ͬ���źŴ����ʽ��������̡�
_Filter_Data_List phase_test(u8 channel, u16 filter_times, u64 num, u8 out_ld_pw, u8 mode)
{
    u16 n;
    _FrequencyData_List data;
    _Filter_Data_List   filter_data;
    // ���ڴ洢ÿ�λ�ȡ������λ���ݵ���ʱ���飬��СΪ30����ʼ��Ϊ0
    float phase_temp_array[30] = {0};

    // ���ģʽΪPHASE_FILTER�ҵ���ģʽ��־Ϊ1��������˲�ǰ����λ���ݸ�����Ϣ

    // 1����ʼ��ϵ��������PLL ADC���вɼ�����

    // ��ʼ�� _FrequencyData_List�ṹ���е�һЩ��Ա����Ϊ0����Щ�����������ڴ洢����λ��ص�����


    // ����Speed_optimize��ֵ�����Ƿ��������Ӳ����ص����ò��������������Ϊ���Ż����ܶ����е������ж�
    // ���Speed_optimizeΪ0�����������Ӳ�����ò�����Ŀǰ�ⲿ�ִ��뱻ע�͵��ˣ���������ע�������Ա����ԭ�����ܵĲ�����
    // if(Speed_optimize == 0)
    // {
    // �����ǰѡ���Ƶ����Ϣ���������ڵ��Ի���ʾ��ǰ����״̬��
    // log(DEBUG_LEVEL,  "pinlv  %d \n", channel);
    // �ر�PLL_LD���Ӳ�������庬����Ӳ�������أ����������໷��صļ���������֮����豸��
    // hardware_control(PLL_LD, OFF);
    // �ӳ�һ��ʱ�䣬������Ϊ�˵ȴ�Ӳ��״̬�ȶ�
    // delay_us(500);
    // ���ü����������
    // hardware_control(LD_PW, out_ld_pw);
    // ������⣨���庬����Ӳ�������أ�������ĳ�ּ��ⷢ���豸��
    // hardware_control(LD, 1);
    // �ٴο���PLL_LD���Ӳ��
    // hardware_control(PLL_LD, ON);
    // ���ó�����ز��������庬����Ӳ���Ĳ���������أ�����������ĳ�ֲ����߶Ȼ�Ƶ�ʵȣ�
    // ruler_set(channel);
    // ��ȡ�ض�APD��ADC������Ϣ���������������������Ӳ����ַ����أ�
    // get_singnal_adc_config(APD_AD, FIND_APD_ADRESS);
    // �ӳ�һ��ʱ�䣬������Ϊ�˵ȴ�ADC������Ч������Ӳ���������
    // delay_1ms(10);
    //}

    // 2�����м��㲿��

    // ѭ�����ж�����ݲɼ��ʹ��������ѭ��������filter_timesȷ��
    for (n = 0; n < filter_times; n++)
    {
        // ����һϵ��Ӳ�����ò�����������ע�͵�Ĳ������ƣ�������Ϊ��ÿ��ѭ������ȷ��Ӳ��������ȷ��״̬
        {
//					if(channel != RULER_129M)
//			 hv_apd_adjust(ForecaseList.bestapd+5);
            // �����ǰѡ���Ƶ����Ϣ���������ڵ��Ի���ʾ��ǰ����״̬��
            // log(DEBUG_LEVEL,  "pinlv  %d \n", channel);
            // �ر�PLL_LD���Ӳ�������庬����Ӳ�������أ����������໷��صļ���������֮����豸��
            hardware_control(PLL_LD, OFF);
            // �ӳ�һ��ʱ�䣬������Ϊ�˵ȴ�Ӳ��״̬�ȶ�
            delay_us(500);
            // ���ü����������
            if(channel != RULER_129M &&mode != CALMODE)
            {
//                if(ForecaseList.foreoutax <= 6000	&& ForecaseList.ld_mode != LD_POWER2)
//                { 
//								 	ForecaseList.ld_mode = LD_POWER2;
//                    hardware_control(LD_PW, ForecaseList.ld_mode);
//									delay_1ms(5);

//                }
//                else if(ForecaseList.foreoutax >6000)
//                {
//										ForecaseList.ld_mode = LD_POWER1;
//                    hardware_control(LD_PW, ForecaseList.ld_mode);
//										delay_1ms(5);
//                }
            }
						else if (mode == CALMODE)
						{
						
						hardware_control (LD_PW,ForecaseList.ld_mode);	
							delay_1ms(5);
						}
            else

            {

                hardware_control(LD_PW, ForecaseList.ld_mode);
                delay_1ms(5);
            }
            // ������⣨���庬����Ӳ�������أ�������ĳ�ּ��ⷢ���豸��
            // �ٴο���PLL_LD���Ӳ��
            hardware_control(PLL_LD, ON);
						adc_dma_mode_disable(ADC0);
						dma_channel_disable(SIGNAL_DMA, SIGNAL_DMA_CH);
						// �����ź�ADC�����庬����Ӳ����أ�
						adc_disable(SIGNAL_ADC);
            // ���ó�����ز��������庬����Ӳ���Ĳ���������أ�����������ĳ�ֲ����߶Ȼ�Ƶ�ʵȣ�
            ruler_set(channel);
            // ��ȡ�ض�APD��ADC������Ϣ���������������������Ӳ����ַ����أ�
            get_singnal_adc_config(APD_AD, FIND_APD_ADRESS);
            // �ӳ�һ��ʱ�䣬������Ϊ�˵ȴ�ADC������Ч������Ӳ���������
            delay_1ms(10);
        }

        // ��ȡ�������źŵ���λ�����ݣ��������test_verification����������ؼ��㣬�����ص���λ������ͬʱ����data.inphase0_4��data.differphase
							//log(RELEASE_LEVEL,"12221ForecaseList.bestapd  %d   mode ld  %d-\n",ForecaseList.bestapd,ForecaseList.ld_mode);

        data.inphase0_4 = data.differphase = test_verification(0, num, channel,mode);
							//log(RELEASE_LEVEL,"1331  ForecaseList.bestapd  %d   mode ld  %d-\n",ForecaseList.bestapd,ForecaseList.ld_mode);

        data.outAx = ForecaseList.foreoutax;
        // ��ÿ�μ���õ�����λ�������ۼӵ�Result�ṹ���е���Ӧ��Ա������


        // �����λ�ȡ������λ�����ݴ洢��phase_temp_array�����У����ں������˲�������
        phase_temp_array[n] = data.differphase;

        // �������ģʽ��־Ϊ1����������λ�ȡ������λ������
//        if (Debug_Mode_Flag)
        {
            log(DEBUG_LEVEL,  "%f\n", phase_temp_array[n]);
        }
    }


    // 3�������˲�����

    // ����phase_filte������phase_temp_array�����е���λ���ݽ����˲������������ز������˲����������ܵ��˲�ϵ����������6����ģʽ�Լ�������ز�����REAL�����庬�������phase_filte��������ȷ����
    // ���˲�����洢��filter_data�ṹ����
    {
        filter_data = phase_filte(phase_temp_array, filter_times, 6,REAL);
    }



    // ��data�ṹ���е�outAx��inax��Ա������ֵ����filter_data�ṹ���е���Ӧ��Ա���������庬������ݽṹ�嶨��ȷ��
    filter_data.ax = data.outAx;
    filter_data.inax = data.inax;

    // ���ؾ����˲�������filter_data�ṹ�壬���а������˲������λ�����Լ����������Ϣ
    return filter_data;
}



// �������ܣ�����APD��ѩ���������ܣ��Ļ�����ѹֵ
// ����˵����
// lightselect����������ѡ��ͬ�Ĺ���������������ã����庬�����������ļ�Ӳ�����ȷ����
// mode������ģʽ����ͬ��ֵ���ܶ�Ӧ��ͬ�Ĳ������̻������жϡ�
float s4bu;
float wenbu(void)
{
	float result;
	
	result =(s4bu /30.0f)*0.0045;
printf("s4bu %f\n",s4bu);
	return result;
}
u16 find_apd_vbr(u8 lightselect, u8 mode)
{

    u16 i, ax;
    // ���ڼ�¼��һ�κ͵�ǰ���ź����ֵ����ʼ��Ϊ0���ڲ��ҹ����л᲻�ϸ���
    static u16 last_max, curent_max;
    u16 maxapd, minapd;
    u16 apdvol;
    u16 time;
    u16 Overduetime = 0;
    u16 start;
    u16 tempapd;
    u16 time1=0;

    u16 time2=0;
    u16 data_min,data_max,tem_max;
    u16 error;
    u8 apd_mode;
    error =0;
    apd_mode = apd_mode_index(lightselect);
    apd_select_mode(apd_mode);
    // 1����ʼ������

    // ����APD��ѹ����С�����ֵ��Χ�������������Ʋ��ҵ�����

refind:
    error++;
    minapd = APD_V;
    maxapd = APD_V+600;
    time = 0;
    ax = 3300;
    // ��ʼ����APD��ѹֵΪ350����������ݲ��ҹ��̽��е���
    apdvol = minapd;

    curent_max = last_max = 0;
    hv_apd_adjust(apdvol);

    start = 0;
    if(mode==0)
    {
        if(fast_apd == 1)
        {
            apdvol =  ForecaseList.vbrapd-25;
            maxapd =apdvol+80;
        }
        //log(6,  " ��ʼForecaseList.vbrapd%d apdvol %d\n",ForecaseList.vbrapd,apdvol);
        data_min = 2150;
        data_max = 2800;

    }
    else if(mode==3)
    {
        data_min = 2550;
        data_max = 2800;
    }
    else if(mode==4)
    {


        data_min = 2550;
        data_max = 2800;
    }
    else if(mode==5)
    {



        data_min = 3100;
        data_max = 3450;
    }

    // 2���ر�PLL���رռ��⣬�����ѹ����

    // ���ݲ�ͬ��ģʽ���в�ͬ��Ӳ�����ò���
    if (mode == 0)
    {
        // �ر�PLL_LD���Ӳ�������庬����Ӳ�������أ����������໷��صļ���������֮����豸��
        hardware_control(PLL_LD, OFF);
        // ��ʼ��GPIO����������ã�����Ϊ�������ģʽ���ٶ�Ϊ50MHz�����������ŵ�ƽΪ�ߣ�ѡС���ʣ����庬������Ӳ�����ȷ����
        hardware_control(LD_PW, lightselect);
        log(RELEASE_LEVEL, "find_apd_vbr init mode=%d light=%d ld=%d pin=%d\n", mode, lightselect, ForecaseList.ld_mode, gpio_input_bit_get(LD_PWR_SELECT_PORT, LD_PWR_SELECT_PIN));
    }

    // ����ź������ֵ����80000��ģʽΪ3������modo == 3���ܱ�ʾ���źŲɼ��в���APD�Ҳ���Ҫ���³�ʼ���������
    if ( mode != 0)
    {
        // �رռ����������
        // hardware_control(LD_PW, 0);
        // �رռ��⣨���庬����Ӳ�������أ�������ĳ�ּ��ⷢ���豸��
        // hardware_control(LD, 0);
        // ����PLL_LD���Ӳ��
        // hardware_control(PLL_LD, ON);
        // ���ó�����ز��������庬����Ӳ���Ĳ���������أ�����������ĳ�ֲ����߶Ȼ�Ƶ�ʵȣ�
        // ruler_set(3);
        // ��ȡ�źŲ������ݣ����ﴫ��FIND_APD_ADRESS��Ϊ��ַ��ز�����ģʽΪWAVE_GET�����庬������wave_value_get��������ȷ����
        apd_find_adc_config(APD_AD,FIND_APD);
        dma_flag_clear(DMA1,DMA_CH4,DMA_FLAG_HTF);
        dma_flag_clear(DMA1,DMA_CH4,DMA_FLAG_FTF);
    }
    else if (mode == 0) // mode == 0��ʾ�����ź�APD�Ļ���������
    {
        // ���ü���������ʣ�����lightselect��ֵ��������
        hardware_control(LD_PW, lightselect);
        log(RELEASE_LEVEL, "find_apd_vbr kick mode=%d light=%d ld=%d pin=%d\n", mode, lightselect, ForecaseList.ld_mode, gpio_input_bit_get(LD_PWR_SELECT_PORT, LD_PWR_SELECT_PIN));
        // �رռ��⣨���庬����Ӳ�������أ�������ĳ�ּ��ⷢ���豸��
        // ����PLL_LD���Ӳ��
        hardware_control(PLL_LD, ON);
        // �ر�PLL_LD���Ӳ����������Ϊ�˽���ĳ���ض��ĳ�ʼ����״̬�л�������
        hardware_control(PLL_LD, OFF);
        // ��ʼ��GPIO����������ã�����Ϊ�������ģʽ���ٶ�Ϊ50MHz�����������ŵ�ƽΪ�ߣ�ѡС���ʣ����庬������Ӳ�����ȷ����
        hardware_control(LD_PW, lightselect);
        log(RELEASE_LEVEL, "find_apd_vbr arm mode=%d light=%d ld=%d pin=%d\n", mode, lightselect, ForecaseList.ld_mode, gpio_input_bit_get(LD_PWR_SELECT_PORT, LD_PWR_SELECT_PIN));
        // ��ȡ�źŲ������ݣ����ﴫ��FIND_APD_ADRESS��Ϊ��ַ��ز�����ģʽΪWAVE_GET�����庬������wave_value_get��������ȷ����
        apd_find_adc_config(APD_AD,FIND_APD);
        dma_flag_clear(DMA1,DMA_CH4,DMA_FLAG_HTF);
        dma_flag_clear(DMA1,DMA_CH4,DMA_FLAG_FTF);
    }

    // ���ݵ�ǰ��APD��ѹֵ���е���������������APD��ʵ�ʹ�����ѹ
    hv_apd_adjust(apdvol);

    // ���Speed_optimizeΪ0�����ܻ����һЩ�����������صĲ���������ruler_set(TSSTFR)��ע�͵��ˣ����Ӵ����߼��Ʋ�����������Ĳ�����


    // �ӳ�һ��ʱ�䣬������Ϊ�˵ȴ�Ӳ��״̬�ȶ���������ز������
    delay_us(5000);

    // 3����ʼ���Ҳ���

    // ˵��APD�ķ�ֵ�仯���ɣ�������Ϊ���ڲ��ҹ����и��ݷ�ֵ�仯��ȷ����ѵ�ѹֵ
    // APD�ķ�ֵ�仯��2000... 2000 3000 4000 4000 4000 2000���ӵͱ����ͻȻ����
    // ��¼�źű��͵�λ�ã�����ϵ���õ���ѵĵ�ѹ

    // �ڹ�·��0��ʼ��ͨ��ѭ�����ϵ���APD��ѹ������ź����ֵ��������ѵ�ѹֵ
    while (apdvol < maxapd)
    {

        Overduetime++;
        if(Overduetime > 500)
        {
            log(DEBUG_LEVEL,  " apd  ��ʱ\n");
            break;
        }
        // ���ݵ�ǰ��APD��ѹֵ���е���������������APD��ʵ�ʹ�����ѹ
        hv_apd_adjust(apdvol);
        dma_flag_clear(DMA1, DMA_CH4, DMA_FLAG_HTF);
        dma_flag_clear(DMA1, DMA_CH4, DMA_FLAG_FTF);
        Errortime = 0;
        // �ȴ�DMA1��ͨ��4�Ĵ�����ɱ�־����λ������������ڵȴ����ݴ�������Ա������ȡ�ź����ֵ�Ĳ���
        while (!dma_flag_get(DMA1, DMA_CH4, DMA_FLAG_FTF))
        {
            if (Errortime > 2000)
            {
                Runing_stop = 1;
                log(RELEASE_LEVEL,  "error 7----- \n");
                // ����ԭ�������йر��豸��ز�������Ŀǰ��ע�͵��ˣ������ڵ��Թ������в�ͬ�����ʽ
                turn_off_machine();
            }
        }

        // ���DMA1��ͨ��4�İ봫����ɱ�־�ʹ�����ɱ�־��������Ϊ��׼����һ�����ݴ������ز���
        dma_flag_clear(DMA1, DMA_CH4, DMA_FLAG_HTF);
        dma_flag_clear(DMA1, DMA_CH4, DMA_FLAG_FTF);

        // �ӳ�һ��ʱ�䣬������Ϊ�˵ȴ�Ӳ��״̬�ȶ���������ز������
        delay_us(1000);

        // �������д��뱻ע�͵��ˣ�ԭ�����������ڻ�ȡ�ź����ֵ����һ�ַ�ʽ��ͨ������find_max_all������
        // curent_max = find_max_all(ADC_ConvertedValue1, FIND_MAX_OUT, NUMONE);
        // ����ֱ�ӻ�ȡADC_ConvertedValue1����ĵ�һ��Ԫ����Ϊ��ǰ�ź����ֵ�ĳ�ʼֵ
        curent_max = ADC_ConvertedValue1[0];

        // ͨ��ѭ������ADC_ConvertedValue1���飬�ҵ����е����ֵ��Ϊ��ǰ�ź����ֵ
        for (i = 0; i < FIND_MAX_OUT; i++)
        {
            if (curent_max < ADC_ConvertedValue1[i])
            {
                curent_max = ADC_ConvertedValue1[i];
            }
        }

        // ������ڵ���ģʽ�������ǰ��APD��ѹֵ�Ͷ�Ӧ���ź����ֵ
//        if (Debug_Mode_Flag)
        {
            log(DEBUG_LEVEL,  " adp %d  max %d\n", apdvol, curent_max);
        }

        // �����ǰ�ź����ֵ����2200��APD��ѹ����360��ģʽ��Ϊ3��˵�����ܽӽ���ѵ�ѹֵ��������ص�������
        if(mode != 0)
        {
            if (curent_max > data_min &&   curent_max < data_max )
            {

                time1++;
                //	log(INFO_LEVEL, "mode %d adp %d  max %d\n", mode,apdvol, curent_max);
                if(time1 > 3 )
                {

                    apdvol = apdvol;
                    hv_apd_adjust(apdvol);
                    break;

                }
            }
            else
            {
                time1 = 0;

            }
            u16 temp;

            temp = data_min -800;
            if(temp <2150)
            {
                temp = 2150;
            }
            // �����ǰ�ź����ֵС��2100���Խϴ�Ĳ�����ÿ������3������APD��ѹֵ
            if (curent_max < 2100)
            {
                time1 = 0;

                apdvol = apdvol + 5;

            }
            else if (curent_max < temp )
            {
                time1 = 0;

                // �����ǰ�ź����ֵ���ڵ���2100���Խ�С�Ĳ�����ÿ������1������APD��ѹֵ

                apdvol = apdvol + 5;
            }
            else if (curent_max < data_min )
            {
                time1 = 0;

                // �����ǰ�ź����ֵ���ڵ���2100���Խ�С�Ĳ�����ÿ������1������APD��ѹֵ

                apdvol = apdvol + 1;
            }
            else if (curent_max > data_max -100)
            {
                time1 = 0;

                // �����ǰ�ź����ֵ���ڵ���2100���Խ�С�Ĳ�����ÿ������1������APD��ѹֵ
                apdvol = apdvol - 1;
            }
            else if (time1 != 0)
            {
                apdvol = apdvol;
            }
            else
            {
                time1 = 0;

                apdvol = apdvol +1;

            }
        }
        else
        {
            if (curent_max > data_min  )
            {


                time2++;
                tem_max = curent_max;
            }
            if (curent_max > data_min  && time2 > 2)
            {


                start = 1;
                //tem_max = curent_max;
            }

            if(start  == 1)
            {
//				  if(curent_max > data_min)
//                {
//					time1 = 0;
//					start = 0;
//				}
                if(curent_max < 2100)
                {
                    time1++;
                    if(time1 > 4)
                    {

                        fast_apd = 1;
                        ForecaseList.vbrapd =apdvol;
                        s16 tttt;
                        tttt = apdvol - Callisttemp.phase_cal_list[0].apdvol;
                        log(INFO_LEVEL,  "Vbr %d    Callisttemp.phase_cal_list[%d].apdvol %d\n", apdvol,apd_mode,Callisttemp.phase_cal_list[0].apdvol);
																		
											if(Coeff_list.apdwork < 0.5)  Coeff_list.apdwork = 0.83;
											s4bu = tttt;
                        if(tttt < 300)
                        {
                            ForecaseList.bestapd_ll = tempapd = Callisttemp.phase_cal_list[0].apdvol*Coeff_list.apdwork+tttt*0.988;
                            log(6,  "LL tempapd %d     %d   %f\n", tempapd,Callisttemp.phase_cal_list[0].apdvol,Coeff_list.apdwork);
                        }

                        else
                        {
                            ForecaseList.bestapd_ll = tempapd = apdvol * Coeff_list.apdwork;
                        }                        
                        // Calculate HH working point
                        s16 tttt_hh;
                        tttt_hh = apdvol - Callisttemp.phase_cal_list[1].apdvol;
                        if(tttt_hh < 300)
                        {
                            ForecaseList.bestapd_hh = tempapd = Callisttemp.phase_cal_list[1].apdvol*Coeff_list.apd2work+tttt_hh*0.988;
                            log(6,  "HH tempapd %d     %d   %f", tempapd,Callisttemp.phase_cal_list[1].apdvol,Coeff_list.apd2work);
                        }
                        else
                        {
                            ForecaseList.bestapd_hh = tempapd = apdvol * Coeff_list.apdwork;
                        }
                        // ���ݼ���õ�����ʱAPD��ѹֵ���е���������������APD��ʵ�ʹ�����ѹ
                        apdvol = ForecaseList.bestapd_ll;
                        log(INFO_LEVEL,  "Vbr %d\n", tempapd);
                        hv_apd_adjust(tempapd);
                        break;
                    }

                }
                else
                {
                    fast_apd = 0;
                    //		start =0;
                    time1 = 0;
                }

            }
            if ( start == 0)
            {



                if(fast_apd ==1)
                    apdvol = apdvol + 1;
                else
                    apdvol = apdvol + 4;
            }
            else
            {
                apdvol = apdvol + 1;
            }

        }








    }

    if(apdvol > maxapd-10  && error != 3)
    {

        fast_apd =0 ;
			hv_apd_adjust(APD_V); 
			delay_1ms(10);
			hv_apd_adjust(APD_V+2); 
			delay_1ms(10);
			
        goto refind;
    }

    log(INFO_LEVEL, "mode %d adp %d  max %d\n", mode,apdvol, curent_max);
    // ������ڵ���ģʽ��ģʽ��Ϊ3��ʹ��ForecaseList�е����APD��ѹֵ���е��������ظ�ֵ
    if (current_log_level  == 0 && mode!= 3)
    {
        apd_store_current_mode(apd_mode);
        hv_apd_adjust(ForecaseList.bestapd);
        return ForecaseList.bestapd;
    }
    else
    {
        // �������������������ʹ������ȷ����APD��ѹֵapdvol���е��������ظ�ֵ
        ForecaseList.bestapd = apdvol;
        apd_store_current_mode(apd_mode);
        hv_apd_adjust(apdvol);
        return apdvol;
    }
}

u8  apd_test(u16 apdvol)
{

    u16 curent_max,i,j,sum;


    hardware_control(PLL_LD, OFF);
    // ��ʼ��GPIO����������ã�����Ϊ�������ģʽ���ٶ�Ϊ50MHz�����������ŵ�ƽΪ�ߣ�ѡС���ʣ����庬������Ӳ�����ȷ����
    gpio_init(LD_PWR_SELECT_PORT, GPIO_MODE_OUT_PP, GPIO_OSPEED_50MHZ, LD_PWR_SELECT_PIN);
    gpio_bit_set(LD_PWR_SELECT_PORT, LD_PWR_SELECT_PIN);

    // �رռ��⣨���庬����Ӳ�������أ�������ĳ�ּ��ⷢ���豸��
    // ����PLL_LD���Ӳ��
    hardware_control(PLL_LD, ON);
    // �ر�PLL_LD���Ӳ����������Ϊ�˽���ĳ���ض��ĳ�ʼ����״̬�л�������
    hardware_control(PLL_LD, OFF);
    // ��ʼ��GPIO����������ã�����Ϊ�������ģʽ���ٶ�Ϊ50MHz�����������ŵ�ƽΪ�ߣ�ѡС���ʣ����庬������Ӳ�����ȷ����
    gpio_init(LD_PWR_SELECT_PORT, GPIO_MODE_OUT_PP, GPIO_OSPEED_50MHZ, LD_PWR_SELECT_PIN);
    gpio_bit_set(LD_PWR_SELECT_PORT, LD_PWR_SELECT_PIN);
    // ��ȡ�źŲ������ݣ����ﴫ��FIND_APD_ADRESS��Ϊ��ַ��ز�����ģʽΪWAVE_GET�����庬������wave_value_get��������ȷ����
    apd_find_adc_config(APD_AD,FIND_APD);
    dma_flag_clear(DMA1,DMA_CH4,DMA_FLAG_HTF);
    dma_flag_clear(DMA1,DMA_CH4,DMA_FLAG_FTF);
    hv_apd_adjust(apdvol);
    delay_1ms(25);
    sum = 0;
    for(j = 0; j < 5; j++)
    {
        // ���ݵ�ǰ��APD��ѹֵ���е���������������APD��ʵ�ʹ�����ѹ


        dma_flag_clear(DMA1, DMA_CH4, DMA_FLAG_HTF);
        dma_flag_clear(DMA1, DMA_CH4, DMA_FLAG_FTF);
        Errortime = 0;
        // �ȴ�DMA1��ͨ��4�Ĵ�����ɱ�־����λ������������ڵȴ����ݴ�������Ա������ȡ�ź����ֵ�Ĳ���
        while (!dma_flag_get(DMA1, DMA_CH4, DMA_FLAG_FTF))
        {
            if (Errortime > 2000)
            {
                Runing_stop = 1;
                log(RELEASE_LEVEL,  "error 7----- \n");
                // ����ԭ�������йر��豸��ز�������Ŀǰ��ע�͵��ˣ������ڵ��Թ������в�ͬ�����ʽ
                turn_off_machine();
            }
        }

        // ���DMA1��ͨ��4�İ봫����ɱ�־�ʹ�����ɱ�־��������Ϊ��׼����һ�����ݴ������ز���
        dma_flag_clear(DMA1, DMA_CH4, DMA_FLAG_HTF);
        dma_flag_clear(DMA1, DMA_CH4, DMA_FLAG_FTF);

        // �ӳ�һ��ʱ�䣬������Ϊ�˵ȴ�Ӳ��״̬�ȶ���������ز������
        delay_us(1000);

        // �������д��뱻ע�͵��ˣ�ԭ�����������ڻ�ȡ�ź����ֵ����һ�ַ�ʽ��ͨ������find_max_all������
        // curent_max = find_max_all(ADC_ConvertedValue1, FIND_MAX_OUT, NUMONE);
        // ����ֱ�ӻ�ȡADC_ConvertedValue1����ĵ�һ��Ԫ����Ϊ��ǰ�ź����ֵ�ĳ�ʼֵ
        curent_max = ADC_ConvertedValue1[0];

        // ͨ��ѭ������ADC_ConvertedValue1���飬�ҵ����е����ֵ��Ϊ��ǰ�ź����ֵ
        for (i = 0; i < FIND_MAX_OUT; i++)
        {
            if (curent_max < ADC_ConvertedValue1[i])
            {
                curent_max = ADC_ConvertedValue1[i];
            }
        }
        //	log(6,  "curent_max%d apdvol %d\n",curent_max,apdvol);
        sum += curent_max;
    }


    sum /= 5;
    //	log(6,  "sum%d apdvol %d\n",sum,apdvol);
    if(sum >3900)
    {

        return 0;
    }
    else
    {
        return 1;

    }
}
extern int8_t si5351_init_t(si5351_i2c_write_t i2c_write_func);
// 3. ����Ӧ�����߼�������
/**
 * @brief Si5351AӦ������ʾ��
 * @details
 *   չʾ��γ�ʼ����������̬�ı�Ƶ�ʡ�
 */
void run_si5351_application(void) {
//    // ��ʼ������I2C GPIO (����ʵ��)
//    iic_init();

    // ʹ������I2C��������ʼ��si5351a����
    if (si5351_init_t(platform_i2c_write_impl) != 0) {
        // ������ϵͳ�д����ʼ��ʧ�ܵ����, �����ӡ��־����ѭ��
         log(ERROR, "Si5351A initialization failed!");
        while(1);
    }
//    
    // log(INFO, "Si5351A driver initialized successfully.");
    // log(INFO, "CLK1 is fixed at 200 kHz.");

    // ---- ������������ʱ��̬����Ƶ���� ----

    // ʾ��1: ����һ����ʼƵ��, ���� 10MHz
    uint32_t base_frequency = 120000000;
   


    // ʾ��2: ��������ѭ����ɨ��Ƶ��

        // �� 5MHz ɨ�赽 15MHz, ���� 1MHz
        //for (base_frequency = 110000000; base_frequency <= 199000000; base_frequency += 500000)           
					{
          
						
						         hardware_control(PLL_LD, ON);
						adc_dma_mode_disable(ADC0);
						dma_channel_disable(SIGNAL_DMA, SIGNAL_DMA_CH);
						// �����ź�ADC�����庬����Ӳ����أ�
						adc_disable(SIGNAL_ADC);
            // ���ó�����ز��������庬����Ӳ���Ĳ���������أ�����������ĳ�ֲ����߶Ȼ�Ƶ�ʵȣ�
           si5351_set_base_frequency(base_frequency);
            // ��ȡ�ض�APD��ADC������Ϣ���������������������Ӳ����ַ����أ�
            get_singnal_adc_config(APD_AD, FIND_APD_ADRESS);
            // �ӳ�һ��ʱ�䣬������Ϊ�˵ȴ�ADC������Ч������Ӳ���������
            delay_1ms(10);
        }

        // ��ȡ�������źŵ���λ�����ݣ��������test_verification����������ؼ��㣬�����ص���λ������ͬʱ����data.inphase0_4��data.differphase
         test_verification(0, 2000, 0,CALMODE);
				
				
				 log(INFO_LEVEL,  "base_frequency %dʵ��fuzhi %d \n", base_frequency,ForecaseList.foreoutax);
					

    
} 






