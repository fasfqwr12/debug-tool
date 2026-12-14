#include <stdint.h>
#include <stdlib.h>
#include "dsp.h"
#include "ADC.h"
#include "math.h"
#include "flash.h"
#include "algorithm.h"
#include "hardware_manage.h"
#include "si5351.h"
#include "timer.h"
#include "KeyScan.h"


#define distance_max (40.00)
#define distance_min (0.05)
#ifdef Time_p
#endif







/*--   �ڲ�����������  ---*/
typedef struct
{
    float len;
    u16 pos;
    u8 max_frequency_position;
    u8 min_frequency_position;

} _Index;  //�����±��¼


 _Forecasedata ForecaseList;
_Error_List Error_List;
u8 First_enter;

float len1;
float len2;
float len3;
float len4;

/**********************************************************************************************
 *���� �� ������_Filter_Data_List calculate_result(double *Frequency,u8 FrequencyNum)
 *����    �ܡ���������
 *���ӿڱ�������*Frequency  Ƶ��  Frequency_Num Ƶ�ʵĸ���
 *���ڲ�����������
 *���� �� ֵ������
 *��׫ д �ˡ���         ׫д���ڣ�  2021��1��5��
 *���� �� �ˡ���         �޸����ڣ�                �޸�ԭ��
 ***********************************************************************************************/
_Filter_Data_List calculate_result(double *Frequency,u8 FrequencyNum,u8 mode)
{

    static _Index combin_ruler_index[20]; // ���ڼ�¼���ݵ�λ��
    static _Index frequency_index[10];//��¼Ƶ�����õ�λ��
    static double  temp_frequency[10];//��double *Frequency��ֵ  ��ֹ�ı�ԭ���ݵ�λ��

    /*���н�ϵĳ��ӵ�����  ����  ��λ  һ�������ڵľ���   �������Ľ��*/
    static float combin_ruler_len[20];
    static float combin_ruler_phase[20];
    static float combin_ruler_distance[20];
    static float final_combin_ruler_distance[20];
    static float combin_ruler_result[20];

		u8 wenbumode;
    /*��С���ӵ�  ����  ��λ  һ�������ڵľ���   �������Ľ��*/
    static float initial_ruler_len[12] = {0.0};
    static float initial_ruler_phase[12] = {0.0};
    static float initial_ruler_distance[12] = {0.0};
    static float initial_ruler_result[12] = {0.0};

    /*������ģʽ�µ�  ����  ��λ  һ�������ڵľ���   �������Ľ��*/
    static float short_distance_ruler_len[12]= {0.0};
    static float short_distance_ruler_phase[12]= {0.0};
    static float short_distance_ruler_distance[12]= {0.0};
    static float short_distance_ruler_result[12]= {0.0};
    static float lastttre;

    static float lastresultdis,lastlenpshae,lastlenpshae1;
    static u64 lastax,lastinax;
    static u64 lastax11,lastinax11;
    s16 i,j,n,m,p,t;//��¼����������λ��
    u16 combin_ruler_result_pos; //��¼���λ��
    u16 last_combin_ruler_result_pos; //��¼�ϴν��λ��
    u16 combin_ruler_distance_pos;//��¼��ϸ������ӽ������λ��
    u8 data_instability;//���ݲ�����
    u8 abnormal_error;//�쳣����
    u8 short_ruler_position; //�������������ѡ������ģʽ�ĳ���
    u16 numphaseall;
    static u8 baiozhun =0;
    u16 poweradjust;
    float len_temp_buffer;  //������ʱ�洢��
    float pos_temp_buffer;  //λ����ʱ�洢��
    float tempphasee,tempphasee1;
    static u16 initial_ruler_num;  //Ƶ�ʵĸ���  ��С���ӵĸ���
    static u16 combin_ruler_result_num;//���п�����ϵĳ��Ӿ���������
    static u8 tol_ruler_num; //���п�����ϵ�����
    //�Ƿ��ǵ�һ�ν���
    float compare_result;  //�쳣�ж�
    float max_frequency_position;//λ��
    float min_frequency_position;
    float minimum_threshold; //�쳣��С�ż�
    float filter_distance;//�����ڶ��ѳ���  �˲���Ľ��
    float final_result;//���յĽ��
    float shake_num;
    float offfce;
    float shake1;
    float adjustcan;
    float diffwave;
    static float lastresult;

    static float currtspeed;
    static float cankaorelust=555;
    u64 resultax;

    _FrequencyData_List fdatalist;
    _Filter_Data_List  filterdata;//�źŲɼ�
    u8 pinlvnum;
    float cal_phase;

    u8 modefilter;
    float sumshake;
    u8 calpos=0;
    u64 phasenum;
    _Filter_Data_List filter_data;//�������

    combin_ruler_result_pos = 0; //��ʼ��
    abnormal_error =0;
    Error_List.wave_shake_error=Error_List.wave_abnormal_error \
                                =Error_List.short_dis_error=Error_List.logical_error= \
                                        Error_List.signal_weak= Error_List.error =  \
                                                Error_List.temperature_high =  \
                                                        Error_List.temperature_low = 0;
//    Emit_time=Key_num = 0;
    diffwave = n = 0;
    initial_ruler_num = FrequencyNum;
    /*  ��λУ׼ �� ���»�ȡ У׼��λ*/

    /*  ��һ�ν��� ��ʼ�� У׼ֵ ��  ���ӵĸ��� ������ĸ���   */
    if(First_enter == 0 )
    {
        for(i = 0 ; i < FrequencyNum; i++)
        {
            temp_frequency[i] = Frequency[i];
        }

        combin_ruler_result_num = 0;
        tol_ruler_num = 0;
        First_enter = 1;


        /*  -----  �����ںϳ��ӵĸ���-----------*/
        //0.5*(n(n +1))
        //������ϵĳ��Ӹ���  1 2 6 24 120   1*2*3*4*5*6

        j = 1;
        for(i = 1; i < FrequencyNum + 1; i++)
        {
            tol_ruler_num += i;
            {
                log(DEBUG_LEVEL,  "jΪ %d \r\n",j);
            }

            combin_ruler_result_num += j;
            j = i*j;

        }
        {
            log(DEBUG_LEVEL,  "��ϸ���Ϊ%d \r\n",tol_ruler_num);
        }

        combin_ruler_result_num -= 1;

        {
            log(DEBUG_LEVEL,  "���ӦΪ%d \r\n",combin_ruler_result_num);
        }
        /*  --------------��¼ԭʼ���ݵ�λ��--------------- */
        for(i = 0; i < FrequencyNum; i++)
        {
            frequency_index[i].len = temp_frequency[i];
            frequency_index[i].pos = i;

            {
                log(DEBUG_LEVEL,  "��%d��Ƶ��Ϊ%f\r\n",frequency_index[i].pos,frequency_index[i].len);
            }

        }
        /*------------- Ƶ������  �Ӵ�С  ����¼ÿ��λ�ñ任 -------------- */
        for(i = 0; i < FrequencyNum; i++)
        {
            for(j = 0; j < FrequencyNum - 1 - i ; j++  )
            {
                if(frequency_index[j].len  < frequency_index[j+1].len  )
                {


                    pos_temp_buffer = frequency_index[j].pos;
                    len_temp_buffer = frequency_index[j].len;
                    frequency_index[j].pos = frequency_index[j+1].pos ;

                    frequency_index[j].len = frequency_index[j+1].len ;
                    frequency_index[j+1].pos = pos_temp_buffer;
                    frequency_index[j+1].len = len_temp_buffer;
                }

            }
        }
        /*------------- Ƶ�ʸ�ֵ  �Ӵ�С ------ */
        for(i = 0; i < FrequencyNum; i++)
        {
            temp_frequency[i] = frequency_index[i].len ;
            {
                log(DEBUG_LEVEL,  "������%d��Ƶ��Ϊ%f\r\n",i+1,temp_frequency[i]);
            }

        }

        /*  -----  ��С���ӵĳ��� -----------*/
        if(fabs(All_Speed - LIGHT_SPEED) <1000000 )
        {
            currtspeed =  All_Speed;
        }
        else
        {
            currtspeed=  LIGHT_SPEED;
        }
        n = 0;
        for(i = 0; i < FrequencyNum; i++)
        {
            if(fabs(All_Speed - LIGHT_SPEED) < 1000000  )
            {
                initial_ruler_len[n] =  All_Speed/(temp_frequency[i] *2.0);
            }
            else
            {
                initial_ruler_len[n] =  LIGHT_SPEED/(temp_frequency[i] *2.0);
            }


            {
                log(DEBUG_LEVEL,  "��%d ��С���ӵĳ���Ϊ%f\r\n",i+1,initial_ruler_len[n]);
            }

            n++;
        }

        /*  -----  ������ϳ��ӵĳ��� -----------*/
        n = 0;
        for(i = 0; i < FrequencyNum; i++ )
        {
            for(j = i+1; j <= FrequencyNum ; j++  )
            {
                combin_ruler_index[n].len =  currtspeed/((temp_frequency[i] - temp_frequency[j])*2.0);
                combin_ruler_index[n].pos = n;
                combin_ruler_index[n].max_frequency_position = i;
                combin_ruler_index[n].min_frequency_position = j;
                combin_ruler_len[n] =	combin_ruler_index[n].len;
                {
                    log(DEBUG_LEVEL,  "��%d �� ��ϳ��ӵĳ���Ϊ%f  %d - %d \r\n",n+1,combin_ruler_len[n],i,j);
                }

                n++;
            }
        }


        /* --------- ������ϳ��ӳ�������   �Ӵ�С  ����¼  ���ĸ�Ƶ�ʼ��ĸ� -----   */
        for(i = 0; i < tol_ruler_num; i++)
        {
            for(j = 0; j < tol_ruler_num - 1 - i ; j++  )
            {
                if(combin_ruler_index[j].len < combin_ruler_index[j+1].len )
                {
                    max_frequency_position = combin_ruler_index[j].max_frequency_position;
                    min_frequency_position = combin_ruler_index[j].min_frequency_position;
                    pos_temp_buffer = combin_ruler_index[j].pos;
                    len_temp_buffer = combin_ruler_index[j].len;
                    combin_ruler_index[j].pos = combin_ruler_index[j+1].pos ;
                    combin_ruler_index[j].max_frequency_position = combin_ruler_index[j+1].max_frequency_position;
                    combin_ruler_index[j].min_frequency_position = combin_ruler_index[j+1].min_frequency_position;
                    combin_ruler_index[j].len = combin_ruler_index[j+1].len ;
                    combin_ruler_index[j+1].pos = pos_temp_buffer;
                    combin_ruler_index[j+1].len = len_temp_buffer;
                    combin_ruler_index[j+1].max_frequency_position = max_frequency_position;
                    combin_ruler_index[j+1].min_frequency_position = min_frequency_position;

                }
            }
        }
        /* --------- ��ֵ  ���г��� �Ӵ�С  ------------*/
        for(i = 0; i < tol_ruler_num; i++)
        {
            combin_ruler_len[i] = combin_ruler_index[i].len;
            {
                log(DEBUG_LEVEL,  "��%d �� Ϊ%f \r\n",i,combin_ruler_index[i].len);
            }

        }

        /* --------- �� ���г����� ��ѡ  ��������ӵĳ���    short_ruler_position�Ƕ�Ӧ�ĳ��� -----   */
        short_ruler_position = 0;
        n = 1;
        for(i = 0; i < FrequencyNum; i++ )
        {
            short_distance_ruler_len[i] = combin_ruler_index[short_ruler_position].len;

            {
                log(DEBUG_LEVEL,  "������ĳ���Ϊ%f \r\n",short_distance_ruler_len[i]);
            }

            short_ruler_position +=n;
            n=4 ;

        }

    }


    abnormal_error =0;

//log(DEBUG_LEVEL,  "��ʼ452\n");
ceshi:
    Error_List.temperature_high=Error_List.temperature_low=Error_List.wave_shake_error=Error_List.error=Error_List.wave_abnormal_error=Error_List.short_dis_error=Error_List.logical_error = 0;

    //log(DEBUG_LEVEL,  "��ʼ4452\n");
    data_instability =0;
    /*-------  �쳣�ж� --------------*/
    {
        log(DEBUG_LEVEL,  "\r\n �������Ϊ%d \r\n\r\n",abnormal_error);
    }





    if(abnormal_error > 12)
    {

//		    log(DEBUG_LEVEL,  "***\n");
        if(ForecaseList.foreoutax < 500 )
        {
            Error_List.signal_weak = 1;
        }
        abnormal_error = 0;
        Error_List.error = 1;
        filter_data.d_value = 0;
        filter_data.filter_pass_num = 0;
        filter_data.result = 0;
        filter_data.error =2;
        filter_data.energy_level = 0;
//
        {
            log(DEBUG_LEVEL,  "64ggg-525--\n");
        }
//        printf("------ceju.err %d  ceju.restlt %f  ceju.signal %d \n",filter_data.error,filter_data.result,filter_data.energy_level);
        return filter_data;

    }

    /*-------  ��ֵ�쳣�ж� --------------*/


    u16 apd_t;




     hv_apd_adjust(APD_V);
     delay_1ms(10);
     ForecaseList.bestapd = find_apd_vbr(0,0);
     baiozhun =0;




    i = FrequencyNum - 1 ;
    n = FrequencyNum - 1;
    p = 0;
    sumshake =  0;
    /*-------  ԭʼ������λ�Ĳɼ�  --------------*/
    ForecaseList.foreoutax =0;
    pinlvnum = initial_ruler_num;
    while(i >= 0)
    {

        poweradjust = 0;





        u16 cyclce;
        poweradjust = 0;


        cyclce = 15;


        filterdata =	phase_test(frequency_index[n].pos,1,cyclce,poweradjust,mode);


			wenbumode = ForecaseList.ld_mode;
        switch(frequency_index[n].pos)
        {
        case RULER_129M:
//		log(DEBUG_LEVEL,  "������ʼ\n");
            cal_phase = Callisttemp.phase_cal_list[	ForecaseList.ld_mode].cal_phase_129M;



            break;
        case RULER_134M:

            cal_phase = Callisttemp.phase_cal_list[	ForecaseList.ld_mode].cal_phase_134M;

            break;
        case RULER_159M:

            cal_phase = Callisttemp.phase_cal_list[	ForecaseList.ld_mode].cal_phase_159M;

            // log(DEBUG_LEVEL,  "���� %d   %f\n",RULER_159M,Callisttemp.phase_cal_list[calpos].cal_phase_159M);


            break;
        case RULER_160M:


            cal_phase = Callisttemp.phase_cal_list[	ForecaseList.ld_mode].cal_phase_160M;


            // log(DEBUG_LEVEL,  "���� %d   %f\n",RULER_160M,Callisttemp.phase_cal_list[calpos].cal_phase_160M);

            break;
        }





#ifdef Time_p
        log(DEBUG_LEVEL,  "---��ʼ�ɼ� %d\n",Systime);
#endif
        sumshake += ForecaseList.shake;






        if(frequency_index[n].pos == RULER_160M)
        {
            diffwave = filterdata.d_value;
        }
        fdatalist.differphase =filterdata.result;

        if(fdatalist.differphase == 0   )
        {
            abnormal_error += 4;
            if(1) {
//                    log(DEBUG_LEVEL,  "��77��1");
            }
            baiozhun =0;

//                goto ceshi;

        }
        if(n == 3)
        {
            resultax = filterdata.ax;
            lastax = filterdata.ax;
            lastinax = filterdata.inax;

        }
        if(n == 2)
        {

            lastax11 = filterdata.ax;
            lastinax11 = filterdata.inax;

        }

//						log(DEBUG_LEVEL,  "11111\n");
        if(fdatalist.differphase < 0) fdatalist.differphase += 360.0;
        if(fdatalist.differphase > 360)  fdatalist.differphase  -= 360.0;

        if(cal_phase < 0) cal_phase+= 360.0;
        if(cal_phase > 360)  cal_phase  -= 360.0;
        initial_ruler_phase[n]  = fdatalist.differphase+cal_phase ;
        if(initial_ruler_phase[n] < 0)  initial_ruler_phase[n]  += 360.0;
        if(initial_ruler_phase[n] > 360)  initial_ruler_phase[n]  -= 360.0;


        {
            log(INFO_LEVEL,  "��%d�� ��λΪ%f У׼��λ%f ��ֵ %d  \n",frequency_index[n].pos,fdatalist.differphase,cal_phase,filterdata.ax);
        }
        n--;
        i--;
//						n++;
//            i++;
    }

    numphaseall = p;
//	log(6,"ʱ��-----------------��\n");
    if((initial_ruler_phase[0]>355||initial_ruler_phase[0]<5)&&(initial_ruler_phase[1]>355||initial_ruler_phase[1]<5)&&(initial_ruler_phase[2]>355||initial_ruler_phase[2]<5)&&(initial_ruler_phase[3]>355||initial_ruler_phase[3]<5))
    {
        filter_data.d_value = 0;
        filter_data.filter_pass_num = 0;
        filter_data.result = 0;
        Error_List.error = 1;
        filter_data.d_value = 0;
        filter_data.filter_pass_num = 0;
        filter_data.result = 0;
        filter_data.error =Over_Range;
        filter_data.energy_level = 0;

        {
            log(DEBUG_LEVEL,  "64ggg-111--\n");
        }
        //  printf("------ceju.err %d  ceju.restlt %f  ceju.signal %d \n",filter_data.error,filter_data.result,filter_data.energy_level);

        return filter_data;
    }
    n = 0;
    for(i = 0; i < FrequencyNum; i++ )
    {

        initial_ruler_distance[i] = count_distance(phase_correct(initial_ruler_phase[i],0),initial_ruler_len[i]);
    }
    hv_apd_adjust(ForecaseList.bestapd);
    hardware_control(LD_PW,0);
    close_ld();
    hardware_control(PLL_LD,OFF);
    adc_disable(SIGNAL_ADC);
    dma_channel_disable(SIGNAL_DMA, SIGNAL_DMA_CH);


    gpio_init(LD_PWR_SELECT_PORT, GPIO_MODE_OUT_PP, GPIO_OSPEED_50MHZ, LD_PWR_SELECT_PIN);
    gpio_bit_set(LD_PWR_SELECT_PORT,LD_PWR_SELECT_PIN);//ѡС����
    /*-------  ������ģʽ ������� --------------*/
    short_ruler_position = 0;

    n = 1;

    for(i = 0; i < FrequencyNum; i++ )
    {
        short_distance_ruler_phase[i] = phase_correct(initial_ruler_phase[combin_ruler_index[short_ruler_position].max_frequency_position],initial_ruler_phase[combin_ruler_index[short_ruler_position].min_frequency_position]);
        if(short_distance_ruler_phase[0] > 345)
        {
            short_distance_ruler_phase[0] = 0;
        }
        short_distance_ruler_distance[i]  =  count_distance(short_distance_ruler_phase[i],short_distance_ruler_len[i]);

        {
//        log(DEBUG_LEVEL,  "��%d�� %f -  ��%d�� %f  %f  -  %f  ������ģʽ��� ����Ϊ%f ǰ����ֱ�Ϊ%f \r\n",combin_ruler_index[short_ruler_position].max_frequency_position,temp_frequency[combin_ruler_index[short_ruler_position].max_frequency_position],combin_ruler_index[short_ruler_position].min_frequency_position,temp_frequency[combin_ruler_index[short_ruler_position].min_frequency_position],initial_ruler_phase[combin_ruler_index[short_ruler_position].max_frequency_position],initial_ruler_phase[combin_ruler_index[short_ruler_position].min_frequency_position],short_distance_ruler_len[n],short_distance_ruler_distance[n]);
            //         log(DEBUG_LEVEL,  " ����Ϊ%f \r\n",short_distance_ruler_distance[i]);

        }


        short_ruler_position +=n;
        n=4 ;

    }


    /*-------  ������ģʽ�� �������վ��� --------------*/
    n = 0;
    short_distance_ruler_result[0] = short_distance_ruler_distance[0];
    {
        log(DEBUG_LEVEL,  "����ֱ�Ϊ%f  ����Ϊ%f �������Ϊ %f \r\n",short_distance_ruler_result[0],short_distance_ruler_len[0],short_distance_ruler_distance[0]);
    }

    for(i = 1; i < FrequencyNum ; i++)
    {

        short_distance_ruler_result[i]  =  combine_ruler(short_distance_ruler_len[i],short_distance_ruler_result[n],short_distance_ruler_distance[i]);
        //

        {

            log(DEBUG_LEVEL,  "����ֱ�Ϊ%f  ����Ϊ%f �������Ϊ %f \r\n",short_distance_ruler_result[i],short_distance_ruler_len[i],short_distance_ruler_distance[i]);
        }

        n++;

    }
    /*------- �����߼��ж�  --------------*/

    n = FrequencyNum;
    i = 2;
    //	log(DEBUG_LEVEL,  "��ʼ�ж� \n");

    while(n >= 1)
    {
        filter_data= phase_filte(short_distance_ruler_distance,n,(float)i,REAL);
        compare_result = filter_data.result;
        {
            //      log(DEBUG_LEVEL,  "����Ϊ%f   ͨ�� %d \r\n",compare_result,filter_data.filter_pass_num);
        }


        {
            //   log(DEBUG_LEVEL,  "1����Ϊ%d  ���Ϊ %f \r\n", Filter_Pass_Number,compare_result);
        }

        if(n == FrequencyNum )
        {
            minimum_threshold = 0;
            if(filter_data.filter_pass_num == n && compare_result <short_distance_ruler_len[n-1]*2&& compare_result >minimum_threshold)
            {
                goto Run;
            }
        }
        else if(n > 1 && n < FrequencyNum)
        {
            minimum_threshold = short_distance_ruler_len[n+1];
            if(filter_data.filter_pass_num == n && compare_result <short_distance_ruler_len[n-1]*1.4&& compare_result >minimum_threshold*0.78)
            {
                goto Run;
            }
            if(fabs(short_distance_ruler_len[0]-short_distance_ruler_len[2]) < 5)
            {
                goto Run;
            }
        }
        else
        {

            if(short_distance_ruler_len[0] >25&&   ForecaseList.foreoutax <30000 )
            {

                goto Run;

            }

            /*   �쳣�� + 1    */

            abnormal_error = abnormal_error + 4;
            Error_List.logical_error = 1;
            {
                log(DEBUG_LEVEL,  "�ز�2");
            }
            baiozhun =0;

            goto ceshi;

        }



        n--;
        i = i+2;
    }
Run:
    /*--------  �������� ------*/

    {
        /*  ���г��� һ�������ڵľ���  */
        n = 0;
        for(i = 0; i < FrequencyNum; i++ )
        {
            for(j = i+1; j <= FrequencyNum ; j++  )
            {
                combin_ruler_phase[n] = phase_correct(initial_ruler_phase[combin_ruler_index[n].max_frequency_position],initial_ruler_phase[combin_ruler_index[n].min_frequency_position]);
                if(combin_ruler_phase[0] > 350)
                {
                    combin_ruler_phase[0] = 0;
                }
                combin_ruler_distance[n]  =  count_distance(combin_ruler_phase[n],combin_ruler_len[n]);

                {
                    //log(DEBUG_LEVEL,  "��λΪ%f \n", combin_ruler_phase[n]);
                }

                n++;
            }
        }
        /*  �Ӵ�С��ֵ���г���  һ�������ڵľ���  */
        for(i = 0; i < tol_ruler_num; i++ )
        {
            final_combin_ruler_distance[i] = combin_ruler_distance[i];
            {
                //     log(DEBUG_LEVEL,  "jing���ӳ���Ϊ%f  \r\n",final_combin_ruler_distance[i]);
            }
        }


        /*  �ȸ����ĳ���һ����ʼֵ  Ȼ����� �־��߽�� */
        combin_ruler_result[0] =  combin_ruler_distance[0];
        j = 1;
        t =0;
        combin_ruler_distance_pos = 0;
        last_combin_ruler_result_pos = 0;
        combin_ruler_result_pos =0;
        log(DEBUG_LEVEL,  "chuang chi %f jieguo %f\n",combin_ruler_len[0], combin_ruler_result[0]);

        for(i = 2; i < FrequencyNum ; i++) //6��ѭ��  2,3,4,5
        {
            t++;//1,2,3,4

            combin_ruler_distance_pos += t; //1,3,6,10

            for(p = 1; p <= i; p++ )//1+2+3+4+5   2
            {
                {
                    //    log(DEBUG_LEVEL,  "pΪ %d \r\n",p);
                }

                for(m = 1; m <= j; m++) //  2
                {
                    {
                        //     log(DEBUG_LEVEL,  "mΪ %d \r\n",m);
                    }

                    combin_ruler_result_pos++;

                    combin_ruler_result[combin_ruler_result_pos] =  combine_ruler\
                            (     combin_ruler_len[combin_ruler_distance_pos-1 + p],\
                                  combin_ruler_result[last_combin_ruler_result_pos -1 + m],\
                                  final_combin_ruler_distance[combin_ruler_distance_pos-1 + p]);
                    if(combin_ruler_result[combin_ruler_result_pos] > distance_max+10)combin_ruler_result[combin_ruler_result_pos] = 0;
                    else if(combin_ruler_result[combin_ruler_result_pos] <  0)combin_ruler_result[combin_ruler_result_pos] = 0;
                    {
                        //log(DEBUG_LEVEL,  "dangqian %d  �ϴ� %d\n",combin_ruler_result_pos,last_combin_ruler_result_pos -1 + m);
                        //      log(DEBUG_LEVEL,  "�ֳ߽��%f  �ֳ�Ϊ%f   ����Ϊ���%f ����Ϊ%f \r\n\n",\
                        combin_ruler_result[last_combin_ruler_result_pos -1 + m],\
                        combin_ruler_len[last_combin_ruler_result_pos -1 + m],\
                        final_combin_ruler_distance[combin_ruler_distance_pos-1 + p],\
                        combin_ruler_len[combin_ruler_distance_pos-1 + p]);
                        log(DEBUG_LEVEL,  "chuang chi %f jieguo %f\n",combin_ruler_len[combin_ruler_distance_pos-1 + p], combin_ruler_result[combin_ruler_result_pos]);
                    }

                    //log(DEBUG_LEVEL,  "���д���Ϊ%d \r\n",combin_ruler_result_pos);
                }
            }

            /* ��һ��ѭ��    last_combin_ruler_result_pos = 0   j = 1    */
            last_combin_ruler_result_pos  += j;//1,3,10
            j = i*j;//2,6,24
            {
//            log(DEBUG_LEVEL,  "j wΪ%d \r\n",j);
//            log(DEBUG_LEVEL,  "\r\n");
            }

        }

        /* �����ڶ��� ����  �˲�  */
        if(ForecaseList.foreoutax >10000)
        {
            shake_num = 3;
        }
        else
        {
            shake_num = 5;
        }
        // shake_num = 5;
        //	Debug_Mode_Flag = 1;

        tempphasee1 = initial_ruler_phase[0]-initial_ruler_phase[2];
        if(tempphasee1 > 360.0) tempphasee1 -= 360.0;
        if(tempphasee1 < 0.0)tempphasee1 += 360.0;
        tempphasee=initial_ruler_phase[1]-initial_ruler_phase[3];
        if(tempphasee > 360.0) tempphasee -= 360.0;
        if(tempphasee < 0.0)tempphasee += 360.0;

        tempphasee = tempphasee-tempphasee1;
        if(tempphasee > 360.0) tempphasee -= 360.0;
        if(tempphasee < 0.0)tempphasee += 360.0;

//            combin_ruler_result[combin_ruler_result_num] =combine_ruler(RULER_4M_LENTH,combin_ruler_result[0],tempphasee/360.0*RULER_4M_LENTH);
//            if(combin_ruler_result[combin_ruler_result_num] > 155)
//            {
//                combin_ruler_result[combin_ruler_result_num] = 0;
//            }
				
				
        filter_data = phase_filte(&combin_ruler_result[0],combin_ruler_result_num,shake_num,SELFADAPTION);
        filter_distance = filter_data.result;








        {
            log(DEBUG_LEVEL,  "��%d  ͨ��%d��  ���Ϊ%f \r\n",combin_ruler_result_num,filter_data.filter_pass_num,filter_distance);
        }
        if(ForecaseList.shake  >3)
        {
            offfce = 1.5;
        }
        else
        {
            offfce = 1;
        }
        shake1 = filter_data.d_value;
//log(DEBUG_LEVEL,  "moshi %d  bo %f \n",ForecaseList.calmode,sumshake);
        if((4>= filter_data.filter_pass_num&&filter_data.d_value >  (0.2+filter_distance/6.0f)*offfce&&filter_distance > 30)||(5>= filter_data.filter_pass_num&&filter_data.d_value >(0.2+filter_distance/7.0f)*offfce&&filter_distance > 30)\
                ||(4>= filter_data.filter_pass_num&&filter_data.d_value > ( 0.2+filter_distance/8.0f)*offfce&&filter_distance >=6&&filter_distance <=30)\
                ||(5>= filter_data.filter_pass_num&&filter_data.d_value >(0.2+filter_distance/9.0f)*offfce&&filter_distance >=6\
                   &&filter_distance >=6&&filter_distance <=30) )
        {
            {
                log(DEBUG_LEVEL,  "����89865 combin_ruler_result_num%d   filter_distance %f  filter_data.d_value %f\n",combin_ruler_result_num,filter_distance,filter_data.d_value);
            }

            abnormal_error = abnormal_error + 4;
            data_instability = 1;
            Error_List.wave_shake_error = 1;
            {
                log(DEBUG_LEVEL,  "�ز�3");
            }
            baiozhun =0;

#include "RTE_Components.h"             // Component selection
            goto ceshi;

        }
        n = 0;
        //Debug_Mode_Flag = 0;
        for(i = 0; i < initial_ruler_num ; i++)
        {

            initial_ruler_result[n]  =  combine_ruler(initial_ruler_len[n],filter_distance,initial_ruler_distance[n]);
            {
//                if(i == 0)  log(DEBUG_LEVEL,  "У׼�ķ�ֵ%d \n",callist.phase_cal_list[ForecaseList.calmode].apdvol);
//                if(i == 1)  log(DEBUG_LEVEL,  "У׼�ķ�ֵ%d \n",callist.phase_cal_list[ForecaseList.calmode].differ0_8_0_4_159m);
//                if(i == 2)  log(DEBUG_LEVEL,  "У׼�ķ�ֵ%d \n",callist.phase_cal_list[ForecaseList.calmode].differ0_8_0_4_129m);
//                if(i == 3)  log(DEBUG_LEVEL,  "У׼�ķ�ֵ%d \n",callist.phase_cal_list[ForecaseList.calmode].differ0_8_0_4);
                log(DEBUG_LEVEL,  "���� ����Ϊ %f ��ʼ��λΪ %f  ��ʼ����Ϊ%f   \r\n",initial_ruler_len[n],initial_ruler_phase[n],initial_ruler_distance[n]);
            }
            n++;

        }


        initial_ruler_result[4] = 	initial_ruler_result[1] ;
        initial_ruler_result[5] = 	initial_ruler_result[1] ;



        if(ForecaseList.shake  > 3)
        {
            offfce = 1.2;
        }
        else
        {
            offfce = 1;
        }
        {
					
					
 len1 = initial_ruler_result[0];
 len2= initial_ruler_result[1];
 len3= initial_ruler_result[2];
 len4= initial_ruler_result[3];
            filter_data	= phase_filte(initial_ruler_result,4,0.002*offfce,REAL);
            final_result = (initial_ruler_result[1]+initial_ruler_result[2]+initial_ruler_result[3])/3.0;
            log(INFO_LEVEL,"0 final_result  %f \n",final_result);
        }

        if(abs(adpcha )> 0)
				{
          //  final_result = (initial_ruler_result[0]+initial_ruler_result[1])/2.0- adpcha/40*0.001;
						final_result = (initial_ruler_result[0]+initial_ruler_result[1]+initial_ruler_result[2]+initial_ruler_result[3])/4.0+adpcha*Coeff_list.apdcoeff*0.001;
					
					 log(DEBUG_LEVEL,  "adpcha*Coeff_list.apdcoeff %f\n",adpcha*Coeff_list.apdcoeff);
				}
//////			else if(adpcha != 0 )
//                final_result = (initial_ruler_result[1]+initial_ruler_result[2]+initial_ruler_result[3]+initial_ruler_result[0])/4.0-0.001;
//            if(adpcha != 0)
//            {
//                if(adpcha > 80)adpcha = 80;
//                final_result = (initial_ruler_result[1]+initial_ruler_result[2]+initial_ruler_result[3]+initial_ruler_result[2])/4.0+Coeff_list.apdcoeff*adpcha/1000.0;
//                log(INFO_LEVEL,  "Coeff_list.apdcoeff %f *adpcha %d\n",Coeff_list.apdcoeff,adpcha);
//            }
        else
            final_result = (initial_ruler_result[0]+initial_ruler_result[1]+initial_ruler_result[2]+initial_ruler_result[3])/4.0;
        {
            {
//                    if(fabs(final_result -filter_data.result)<0.003)
//                    {
//                        filter_data.result=final_result = (final_result+filter_data.result)/2.0;
//                    }
//                    else
                {
                    final_result = final_result;
                }
                if(ForecaseList.shake  > 3)
                {
                    offfce = 1.5;
                }
                else
                {
                    offfce = 1;
                }
                adjustcan= ForecaseList.shake;
                if(adjustcan>3)
                {
                    adjustcan = 3;
                }
                if((((filter_data.d_value >((0.030+(adjustcan/360.0*1)))*offfce) )&& mode != CALMODE  )||(shake1 >=15 && filter_data.d_value  >0.018 ))
                {
                    {
                        log(DEBUG_LEVEL,  "�ز�4");
                    }
                    abnormal_error = abnormal_error + 4;
                    data_instability = 1;
                    Error_List.wave_abnormal_error = 1;

                    baiozhun =0;
                    goto ceshi;
                }
                else if( filter_data.d_value >= 0.008*offfce && (1.2+final_result/2500.0)*offfce > filter_data.d_value)
                {
                    final_result = final_result;
                }
            }

        }
//


        //log(DEBUG_LEVEL,  "ph4_8m  %f   ph4_8m2 % f  ph0_8m   %f   ph0_8m1  %f\n",ph4_8m,ph4_8m1,ph0_8m,ph0_8m1);

        filter_data.result =filter_data.result ;
        final_result = final_result;
        lastresult = final_result;




        lastresultdis = final_result;
        lastlenpshae = initial_ruler_phase[3];
        lastlenpshae1 = initial_ruler_phase[2];


        filter_data.ax = ForecaseList.foreoutax;
        filter_data.data1 = initial_ruler_result[0];
        filter_data.data2 = initial_ruler_result[1];
        filter_data.data3 = initial_ruler_result[2];
        filter_data.data4 = initial_ruler_result[3];
 log(INFO_LEVEL,"  %f \n %f \n %f \n %f \n", initial_ruler_result[0], initial_ruler_result[1], initial_ruler_result[2], initial_ruler_result[3]);

        log(INFO_LEVEL,"1 final_result  %f \n",final_result);
        /* �ȶ�����  */


    }

//        if(data_instability ==1)
//        {
//            final_result= 0;
//        }
    final_result = final_result;//- 0.00003*adpcha;
//		if(adpcha > 30 )final_result = final_result -0.0018;
//		else if(adpcha > 100 )final_result = final_result -0.0028;

    final_result = final_result ;//- adpcha;

    if(Speed_L.dlist.num == 2)
    {

        if( abs(Speed_L.dlist.inaccuracy_dis[2]-Speed_L.dlist.inaccuracy_dis[1])<=2)
        {
            if(final_result*1000 <= 5000   )
            {
                final_result = final_result-((5000-final_result*1000)*(Speed_L.dlist.inaccuracy_dis[1])/(Speed_L.dlist.actual_dis[1]-5000))/1000.0;
            }
            else
            {

                final_result = final_result+((final_result*1000-5000)*(Speed_L.dlist.inaccuracy_dis[1])/(Speed_L.dlist.actual_dis[1]-5000))/1000.0;

            }

        }
        else
        {
            if(final_result*1000 <= 5000   )
            {
                final_result = final_result-((5000-final_result*1000)*(Speed_L.dlist.inaccuracy_dis[1])/(Speed_L.dlist.actual_dis[1]-5000))/1000.0;
            }
            else if(final_result*1000 <= Speed_L.dlist.actual_dis[1]    )
            {

                final_result = final_result+((final_result*1000-5000)*(Speed_L.dlist.inaccuracy_dis[1])/(Speed_L.dlist.actual_dis[1]-5000))/1000.0;

            }
            else	if(final_result*1000 >= Speed_L.dlist.actual_dis[1] && final_result*1000   )
            {
                final_result =final_result+(((final_result*1000-((Speed_L.dlist.actual_dis[1])))/(Speed_L.dlist.actual_dis[2]-Speed_L.dlist.actual_dis[1]))*\
                                            ((Speed_L.dlist.inaccuracy_dis[2]-Speed_L.dlist.inaccuracy_dis[1])/2.5)+Speed_L.dlist.inaccuracy_dis[1])/1000.0;

            }
            else	if(final_result*1000 >= Speed_L.dlist.actual_dis[2] && final_result*1000   )
            {
                final_result =final_result+(((25000-((Speed_L.dlist.actual_dis[1])))/(Speed_L.dlist.actual_dis[2]-Speed_L.dlist.actual_dis[1]))*\
                                            ((Speed_L.dlist.inaccuracy_dis[2]-Speed_L.dlist.inaccuracy_dis[1])/2.5)+(Speed_L.dlist.inaccuracy_dis[1]))/1000.0;

            }

        }
//            log(INFO_LEVEL, "3 final_result %f \n",final_result );
//						if(final_result*1000 <= 5000   )
//            {
//                final_result = final_result-((5-final_result)*(Speed_L.dlist.inaccuracy_dis[1])/Speed_L.dlist.actual_dis[1]);
//            }
//            else if(final_result*1000 >= 5000  &&final_result*1000 <= Speed_L.dlist.actual_dis[1] )
//            {
//                final_result = final_result+((final_result-5)*Speed_L.dlist.inaccuracy_dis[1]/Speed_L.dlist.actual_dis[1]);
//            }
//            else if(final_result*1000 >= Speed_L.dlist.actual_dis[1] && final_result*1000 <= (Speed_L.dlist.actual_dis[2]+10000) && Speed_L.dlist.inaccuracy_dis[2]-Speed_L.dlist.inaccuracy_dis[1]<=2 &&Speed_L.dlist.actual_dis[2]!=Speed_L.dlist.actual_dis[1])
//            {
//                log(INFO_LEVEL,  "f1 %f  final_result %f   %d  %f\n",final_result,(final_result-((Speed_L.dlist.actual_dis[1]/1000.0f))),Speed_L.dlist.inaccuracy_dis[2]-Speed_L.dlist.inaccuracy_dis[1],Speed_L.dlist.inaccuracy_dis[1]/1000.0f);
//                final_result =final_result+(((final_result-((Speed_L.dlist.actual_dis[1]/1000.0f)))/(Speed_L.dlist.actual_dis[2]-Speed_L.dlist.actual_dis[1]))*\
//                                            (Speed_L.dlist.inaccuracy_dis[2]-Speed_L.dlist.inaccuracy_dis[1])+(Speed_L.dlist.inaccuracy_dis[1]/1000.0));
//            }
//            else if(final_result*1000 >= Speed_L.dlist.actual_dis[1] && final_result*1000 <= (Speed_L.dlist.actual_dis[2]) && Speed_L.dlist.inaccuracy_dis[2]-Speed_L.dlist.inaccuracy_dis[1]>2&&Speed_L.dlist.actual_dis[2]!=Speed_L.dlist.actual_dis[1] )
//            {
//                log(INFO_LEVEL,  "f1%f final_result %f   %d  %f\n",final_result,(final_result-((Speed_L.dlist.actual_dis[1]/1000.0f))),Speed_L.dlist.inaccuracy_dis[2]-Speed_L.dlist.inaccuracy_dis[1],Speed_L.dlist.inaccuracy_dis[1]/1000.0f);
//                final_result =final_result+(((final_result-((Speed_L.dlist.actual_dis[1]/1000.0f)))/(Speed_L.dlist.actual_dis[2]-Speed_L.dlist.actual_dis[1]))*\
//                                            (Speed_L.dlist.inaccuracy_dis[2]-Speed_L.dlist.inaccuracy_dis[1])+(Speed_L.dlist.inaccuracy_dis[1]/1000.0));
//            }
//            else if(final_result*1000 >= Speed_L.dlist.actual_dis[2] && final_result*1000 <= (Speed_L.dlist.actual_dis[2]+10000) && Speed_L.dlist.inaccuracy_dis[2]-Speed_L.dlist.inaccuracy_dis[1]>2&&Speed_L.dlist.actual_dis[2]!=Speed_L.dlist.actual_dis[1] )
//            {
//                log(INFO_LEVEL,  "f1%f final_result %f   %d  %f\n",final_result,(25-((Speed_L.dlist.actual_dis[1]/1000.0f))),Speed_L.dlist.inaccuracy_dis[2]-Speed_L.dlist.inaccuracy_dis[1],Speed_L.dlist.inaccuracy_dis[1]/1000.0f);
//                final_result =final_result+(((25-((Speed_L.dlist.actual_dis[1]/1000.0f)))/(Speed_L.dlist.actual_dis[2]-Speed_L.dlist.actual_dis[1]))*\
//                                            (Speed_L.dlist.inaccuracy_dis[2]-Speed_L.dlist.inaccuracy_dis[1])+(Speed_L.dlist.inaccuracy_dis[1]/1000.0));
//            }
    }
    log(INFO_LEVEL, "4 final_result %f \n",final_result );


    if(ForecaseList.foreoutax  < 90000)
    {

        //if((s32)(ForecaseList.bestapd/Apd_coffe) -(s32)(Callisttemp.phase_cal_list[0].apdvol) >0)
//			final_result =  final_result - abs((s32)(ForecaseList.bestapd/Apd_coffe -Callisttemp.phase_cal_list[0].apdvol))/0.988/120.0*0.002;
//
        //      log(INFO_LEVEL,  "cha  %f\n",abs((s32)(ForecaseList.bestapd -Callisttemp.phase_cal_list[0].apdvol*Apd_coffe))/0.988);

    }

    filter_data.result  = final_result;
//        if(	filter_data.result< 1)
//        {
//            filter_data.result = filter_data.result-0.001;
//        }
    if(	filter_data.result< 5 &&filter_data.result> 2)
    {
        filter_data.result = filter_data.result +0.001;
    }
    if(	filter_data.result<4 &&filter_data.result> 2)
    {
        filter_data.result = filter_data.result +0.0015;
    }

    if(	filter_data.result<20 &&filter_data.result> 10)
    {
        filter_data.result = filter_data.result -0.001;
    }
    if(mode != CALMODE )
    {
        if(final_result > distance_max)
        {
        }
        else if(final_result <= distance_max * 0.2)
        {
            final_result =	  stable_algorithm(final_result,0,distance_max * 0.2,0.000,0.0045,0.4);

        }
        else if(final_result <= distance_max * 0.5)
        {
            final_result =	  stable_algorithm(final_result,distance_max * 0.2,distance_max * 0.5,0.000,0.006,0.4);

        }
        else if(final_result <= distance_max )
        {
            final_result =	 stable_algorithm(final_result,	distance_max * 0.5,distance_max,0.000,0.009,0.4);

        }
    }
    //  filter_data.result = final_result+0.071;
    if(final_result > distance_max  || final_result < distance_min)
    {
        final_result = 0;
        Error_List.short_dis_error = 1;

    }
    filter_data.result = final_result;
    log(INFO_LEVEL,"2 final_result  %f \n",final_result);
//				if(	filter_data.result< 1)
//        {
//            filter_data.result = filter_data.result -0.003;
//        }
//				else if(	filter_data.result< 2)
//        {
//            filter_data.result = filter_data.result -0.002;
//        }



extern u16 Ld_Vol ;
    //
    {
        log(1,  " \r\n���� %f У׼apd  %d ",
            filter_data.d_value,Callisttemp.phase_cal_list[calpos].apdvol
           );
        log(1,"��ֵ%lld   �ڹ�·%d  ���·%d ld %d   ds  %.3f  \r\n",  filter_data.ax,ForecaseList.bestapd,ForecaseList.bestapd,Ld_Vol,filter_data.result);
    }


    lastttre = final_result;


//        if(cankaorelust <distance_max &&fabs(cankaorelust-final_result)>10 &&Continuous_ranging ==1)
//        {
//            cankaorelust = final_result;
//            goto ceshi;

//        }
//
		//温度补偿
		extern float wenbu();
		log(6,"wenbumode %d  %f\n",wenbumode, wenbu());
		if(wenbumode == 0)
		{
		final_result =filter_data.result =  (filter_data.result *0.3+(initial_ruler_result[1]+initial_ruler_result[2]+initial_ruler_result[3])*0.7/3)+wenbu();
		}
		log(6,"jieguo  %f\n",final_result);
//		{
//			if(wenbu()<0.0)
//			{
//			final_result =filter_data.result =  filter_data.result +wenbu();
//			}
//				
//		}
    if(filter_data.ax<5000)
        filter_data.energy_level =  0;
    else if(filter_data.ax<7000)
        filter_data.energy_level =  1;
    else if(filter_data.ax<10000)
        filter_data.energy_level =  2;
    else if(filter_data.ax<200000)
        filter_data.energy_level =  3;


    filter_data.error = 0;
    if(Error_List.wave_shake_error == 1 ||Error_List.logical_error ==1 )
    {
        filter_data.error = Calculation_Error;
    }

    else if(Error_List.short_dis_error == 1)
    {
        filter_data.error = Over_Range;
    }
    else if(Error_List.signal_weak == 1 || Error_List.error == 1)
    {
        filter_data.error = Weak_Sigle;
    }
    cankaorelust = final_result;

    return filter_data;
}

