#include "systick.h"
#include "Sys_APP.h"
#include "Client_app.h"
#include "Params_Manage.h"
#include <stdio.h>
#include "ADC_Detection.h"
#include "Measuring_F_FPGA.h"

/* ROM 紧缩: Keil Target 已勾 Use MicroLIB, 自带小 printf,
 * 不需要 __use_smaller_printf pragma (ARMCC 不识别该符号). */

static CONFIG_PARAMS *main_par = OS_NULL;

os_vuint8_t System_status    = 1; //ϵͳ״̬:     0- Ϊ�����û�APP״̬; 1- ���к�̨APP״̬
os_vuint8_t System_work_mode = 0; //ϵͳ����ģʽ: 0- ��ʱ����, 1- �������
os_vint16_t time_count = 875;
os_uint16_t Time = 0;
float mcu_temp=0;
extern os_int16_t LD_adj_value; //LD����ֵ
/* ʱ������ */
void time_task(void)
{
//    if( os_pin_read_reg(SYS_SHOT_CTRL_PIN,OS_PIN_READ_IN) )
    {
//        Time++;
//        if(Time==300)   //3���޲����Զ��ػ�
//        {
//            Low_power_control(OFF);
//        }
    }
    if(!System_work_mode)
    {
        os_cyc10_call();
		}
//    time_count = time_count + 10;
//		if(time_count > 675){
//				time_count = 675;
//		}
}

__asm void enableAllInt(void)
{
	CPSIE I
	BX    LR
}

/**
 *  �� �� �� : APD��ѹ ld��ѹ�ȶ�
 *  ��    �� : os_uint8_t vol Ŀ���ѹֵ
 */
uint8_t Vol_Stable(os_uint16_t init_LD_vol, os_uint16_t target_LD_vol)
{
	os_uint8_t stable_apd_num=0;
	os_uint8_t stable_ld_num=0;
	os_uint8_t find_num=0;
	os_uint8_t find_result=0;
	os_uint8_t find_apd_result=0;
	os_uint8_t find_ld_result=0;
	os_uint8_t stable_result=0;
	os_uint16_t apd_vol=0;
	os_uint16_t apd_vol_temp=0;
	float ld_vol=0;
	os_uint16_t ld_vol_temp=0;
	os_uint16_t LD_Vol_init_temp=0;
	
	LD_Vol_init_temp = init_LD_vol;
	ld_vol = Get_LD_VBR_f();
	//�����ȶ�ֵ��Ŀ��ֵһ��
	while(find_result<=0)
	{
		find_num++;
		if(ld_vol < target_LD_vol*0.1f)
		{
			init_LD_vol-=2;
			if(init_LD_vol>3000 || init_LD_vol<2450) break;
			DAC_Voltage_OutPut(init_LD_vol);
			//delay_us(500);
			delay_ms(3);
			ld_vol = Get_LD_VBR_f();
		}
		else if((ld_vol > target_LD_vol*0.1f))
		{
			init_LD_vol+=1;
			if(init_LD_vol>3000 || init_LD_vol<2450) break;
			DAC_Voltage_OutPut(init_LD_vol);
			//delay_us(500);
			delay_ms(3);
			ld_vol = Get_LD_VBR_f();
		}
		else
		{
			find_ld_result =1;
		}
		
		if(find_ld_result ==1)
		{
			find_result =1;
		}
		
		if(find_num>10) break;
	}

	LD_adj_value = init_LD_vol - LD_Vol_init_temp;

	if(LD_adj_value<-20)
	{
		LD_adj_value = -20;
	}
//	else if(LD_adj_value>2)
//	{
//		LD_adj_value = 2;
//	}
	//printf("find_num2 %d LD_adj_value %d ld_vol %f\n",find_num, LD_adj_value, ld_vol);
	return find_result;
}


int main(void)
{
    enableAllInt();
    nvic_vector_table_set(NVIC_VECTTAB_FLASH,0x2000);
    __enable_irq(); //����ж�����

    os_uint8_t Main_state = 0; //������״̬ //Э��: 0- �û�APP;
    
    _systick_thread_task = time_task;
    
    #if 0
    //�ر�perf_counter����Ӧ��ʱ, ʹ���Զ���;���ѭ����ʱ
    init_perf_counter_delay(false, 21);
    #endif
    
    //ȫӲ��&�豸������ʼ��
    disable_irq();
    bsp_init();
    enable_irq();
    
    //Ӳ�����
    os_hw_test_call();
    load_config_params();           //����ϵͳ���ò���
    main_par = get_config_params(); //��ȡϵͳ�������ýṹ���

    //Time = 0;             
	
	mcu_temp = read_temperature();
	//printf("mcu_temp %f\n", mcu_temp);
	//printf("APD_Pwm %d LD_Pwm %d\n", main_par->APD_Pwm[1] ,main_par->LD_Pwm[0]);
	if(mcu_temp<3)
	{
		main_par->APD_Pwm[1] += (mcu_temp -30)*1.2/1.1f;
		if(main_par->APD_Pwm[1]>240)
			main_par->APD_Pwm[1] = 240;
		if(main_par->APD_Pwm[1]<50)
			main_par->APD_Pwm[1] =50;
	}
	
	
    //��ǰ�򿪷���ͽ��յ�ѹ
    DAC_Voltage_OutPut(main_par->LD_Pwm[0]);
    APD_PWM_contr(main_par->APD_Pwm[1]);
	delay_ms(80);
    {
        os_uint16_t boot_apd_vbr = Get_APD_VBR();
        os_uint16_t boot_ld_vbr_x10 = (os_uint16_t)(Get_LD_VBR_f() * 10.0f);
        printf("[BOOT] bias ld_set=%u apd_set=%u apd_vbr=%u ld_vbr_x10=%u int1=%u\r\n",
               main_par->LD_Pwm[0],
               main_par->APD_Pwm[1],
               boot_apd_vbr,
               boot_ld_vbr_x10,
               FPGA_read_state());
    }
	FPGA_Hal_reset();
    printf("[BOOT] fpga_reset_done int1=%u\r\n", FPGA_read_state());
    {
        os_uint32_t fpga_init_guard = 0;
        while(FPGA_read_state() == 1 && fpga_init_guard < 1000000UL)
        {
            fpga_init_guard++;
        }
        printf("[BOOT] fpga_idle_wait guard=%lu int1=%u\r\n",
               (unsigned long)fpga_init_guard, FPGA_read_state());
    }
	FPGA_Send_unsaturation_protocol(0xa0, 0x0001);
	FPGA_Hal_reset();
//	DAC_Voltage_OutPut(main_par->LD_Pwm[2]);
//    APD_PWM_contr(APD_PWM2);
    //��200ms,����״β���������
    //��ѯ
//    if(main_par->init_self_test==1)
//    {
//        delay_ms(4000);
//        printf("�����Լ�,��300ms��ʱ\r\n");
//        delay_ms(1000);
//        printf("start\r\n");
//    }
	if(main_par->init_self_test==1)
	{
		//delay_ms(30);
		Vol_Stable(main_par->LD_Pwm[0], 310);
		DAC_Voltage_OutPut(main_par->LD_Pwm[0]);
		LD_adj_value =0;
		delay_ms(20);
		printf("end\r\n");
        
        main_par->init_self_test=0;
        save_config_params(main_par);
        main_par->init_self_test=1;
        load_config_params();
        if(main_par->init_self_test==1)
        printf("flash save error!\r\n");
	}
	else
	{
		//printf("%d\n", 0x1f);
		//delay_ms(30);
		Vol_Stable(main_par->LD_Pwm[0], 110);
		DAC_Voltage_OutPut(main_par->LD_Pwm[0] + LD_adj_value);
		delay_ms(20);
	}
    //printf("%d\n", 0x1f);
   
	//delay_ms(60);
     //APD_PWM_contr(main_par->APD_Pwm[1]);
    while(1)
    {
        static os_uint32_t hb_cnt = 0;
        hb_cnt++;
        if ((hb_cnt % 500000UL) == 0)
        {
            printf("[HB] alive cnt=%lu int1=%u\r\n",
                   (unsigned long)hb_cnt, FPGA_read_state());
        }
        switch(Main_state)
        {
            case 0:
                System_status = 0;
                Client_application(); //�û�APP
                break;
            default:
                break;
        }
    }
}
