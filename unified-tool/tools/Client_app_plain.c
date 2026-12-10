#include "Client_app.h"
#include <string.h>
#include <stdio.h>



extern os_vuint8_t System_status;    //ϵͳ״̬:     0- Ϊ�����û�APP״̬; 1- ���к�̨APP״̬
extern os_vuint8_t System_work_mode; //ϵͳ����ģʽ: 0- ��ʱ����, 1- �������

static CONFIG_PARAMS *sys_par = OS_NULL;

static volatile _Serial_measure_protocol *client_protocol = &Serial_com_pro;

/* ���ģʽ */
void dist_mode(void)
{
    _Measur_res res;
    
    res = measured_distance(0);
    if(client_protocol->dist_measurement_mode == 1)
    {
        if(client_protocol->serial_com_type)
            Serial_distance_Protocol(res.Cal_dist);
        else
            Serial_distance_Protocol55(client_protocol->distance_measurement, res.Cal_dist);
    }
}

/* �ͻ��������� */
void Client_application(void)
{
	//����׼��״̬
//	Serial_Module_Ready_Protocol(0x77);
//	Serial_Module_Ready_Protocol(0x77);
//	Serial_Module_Ready_Protocol(0x77);
		
    while(1)
    {
        System_status = 0;
        
        if(System_work_mode)
        {
            Serial_measure_com_Protocol();
        }
        
        //ϵͳ״̬��ѯ
        if(client_protocol->user_operation_order != 0)
        {
            if(client_protocol->user_operation_order & SERIAL_CMD_MODULE_COMM_STATE_BIT)
            {
                Serial_comm_status_reply_Protocol(1);
                
                client_protocol->user_operation_order &= (~SERIAL_CMD_MODULE_COMM_STATE_BIT);
            }
			
            if(client_protocol->user_operation_order & SERIAL_CMD_MODULE_SOFT_INFO_BIT)
            {
                Serial_Module_Information_query_Protocol(SERIAL_CMD_MODULE_SOFT_INFO_QUERY, __SOFT_VERSION_INFO__, 1);
                
                client_protocol->user_operation_order &= (~SERIAL_CMD_MODULE_SOFT_INFO_BIT);
            }
			
			if(client_protocol->user_operation_order & SERIAL_CMD_MODULE_SOFT_INFO_BIT2)
            {
                Serial_Module_Information_query_Protocol2(SERIAL_CMD_MODULE_SOFT_INFO_QUERY2, __SOFT_VERSION_INFO2__, 1);
                
                client_protocol->user_operation_order &= (~SERIAL_CMD_MODULE_SOFT_INFO_BIT2);
            }
            if(client_protocol->user_operation_order & SERIAL_CMD_MODULE_RANGE_INFO_BIT)
            {
                Serial_Module_Information_query_Protocol(SERIAL_CMD_MODULE_RANGE_INFO_QUERY, __MODULE_RANGE_INFO__, 1);
                
                client_protocol->user_operation_order &= (~SERIAL_CMD_MODULE_RANGE_INFO_BIT);
            }
        }
        
        //ģ���������
        if(client_protocol->user_param_set_order != 0)
        {
            if(client_protocol->user_param_set_order & SERIAL_CMD_MODULE_BRDID_INFO_BIT)
            {
                Serial_Module_BrdId_Setting_Protocol(client_protocol->user_brdid_set_value);
                
                client_protocol->user_param_set_order &= (~SERIAL_CMD_MODULE_BRDID_INFO_BIT);
            }
            if(client_protocol->user_param_set_order & SERIAL_CMD_MODULE_BAUD_INFO_BIT)
            {
                Baud_set_Protocol(client_protocol->baud_rate_set_value);
                
                client_protocol->user_param_set_order &= (~SERIAL_CMD_MODULE_BAUD_INFO_BIT);
            }
            if(client_protocol->user_param_set_order & SERIAL55_CMD_MODULE_BAUD_INFO_BIT)
            {
                Baud_set_Protocol55(client_protocol->baud_rate_set_value);
                
                client_protocol->user_param_set_order &= (~SERIAL55_CMD_MODULE_BAUD_INFO_BIT);
            }            
        }
        
        //ģ�������ѯ
        if(client_protocol->parameter_query_order != 0)
        {
            if(client_protocol->parameter_query_order & SERIAL_CMD_MODULE_BRDID_INFO_BIT)
            {
                Serial_Module_Parameter_info_query_Protocol(SERIAL_CMD_MSGTYPE_BRDID_INFO_CTL);
                
                client_protocol->parameter_query_order &= (~SERIAL_CMD_MODULE_BRDID_INFO_BIT);
            }
            if(client_protocol->parameter_query_order & SERIAL_CMD_MODULE_BAUD_INFO_BIT)
            {
                Serial_Module_Parameter_info_query_Protocol(SERIAL_CMD_MSGTYPE_BAUD_INFO_CTL);
                
                client_protocol->parameter_query_order &= (~SERIAL_CMD_MODULE_BAUD_INFO_BIT);
            }
        }
        
        //�궨��Ϣ��ѯ
        if(client_protocol->calibration_info != 0)
        {
            if(client_protocol->calibration_info)
            {
                load_config_params();
                sys_par = get_config_params();
                Serial_Module_Information_query_Protocol(SERIAL_CMD_MODULE_CAL_INFO_QUERY, __MODULE_CAL_INFO__, *(os_uint8_t *)&sys_par->Cal_state);
                
                client_protocol->calibration_info =0;
            }
        }
        
        //��ʼ���ӳ���Ϣ��ѯ
        if(client_protocol->init_delay_info != 0)
        {
            if(client_protocol->init_delay_info)
            {
                load_config_params();
                sys_par = get_config_params();
                
                sys_par->init_self_test = 1;
                save_config_params(sys_par);
                sys_par->init_self_test = 0;
                load_config_params();
                if(sys_par->init_self_test == 1)
                {
                    Serial_Module_Information_query_Protocol(SERIAL_CMD_INIT_DELAY_INFO_REPLY, __MODULE_INIT_DELAY_INFO__, OS_TRUE);
					delay_ms(10);
					printf("start\r\n");
					//�������
					__disable_irq();  // ����ʹ��������� �ر����ж�
					__set_FAULTMASK(1);	//�ر��ж�,ȷ����ת������ ��������ж�,������תʧ��
					NVIC_SystemReset();	
                }
                else
                {
                    Serial_Module_Information_query_Protocol(SERIAL_CMD_INIT_DELAY_INFO_REPLY, __MODULE_INIT_DELAY_INFO__, OS_FALSE);

                }
                
                client_protocol->init_delay_info = 0;
            }
        }
        
        
        //��Ʒ����Ϣ��ѯ
        if(client_protocol->identify_info != 0)
        {
            if(client_protocol->identify_info)
            {
                char info[26] = __MODULE_ID_INFO__;
                
                load_config_params();
                sys_par = get_config_params();                
                
                strncat(info, &sys_par->IDentifyX[0], 12); 
                
                Serial_Module_ID_query_Protocol((os_uint8_t*)info);
                
                client_protocol->identify_info =0;
            }
        }
        
        
        
        //�������
        if(client_protocol->distance_measurement != 0)
        {
            if(client_protocol->distance_measurement != 3)
            {
                dist_mode();
                
                if(client_protocol->dist_measurement_count != 0)
                    client_protocol->dist_measurement_count--;
            }
            
            if((client_protocol->distance_measurement != 2) && (client_protocol->dist_measurement_count == 0))
                client_protocol->distance_measurement = 0;
        }
        
        //�汾��Ϣ��ѯ | ϵͳ��̨�궨
        if((client_protocol->version_info != 0) || (client_protocol->sys_calibration != 0))
        {
            System_status = 1;
            os_extend_call();
        }
    }
}
