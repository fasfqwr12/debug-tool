#include "Params_Manage.h"
#include "soft_config.h"
#include <stdio.h>
#include <string.h>

#ifdef USING_PARAMANAGE_PROTOCOL

#define FLASH_PARAMS_NAME "onchip_flash"    /* flash �豸���� */
static os_device_t *params_flash = OS_NULL; /* flash �豸��� */

#define Personal_Data ((volatile CONFIG_PARAMS *)(PARAMANAGE_FLASH_START_ADDR + PARAMANAGE_FLASH_OFFSET_ADDR))

static volatile CONFIG_PARAMS g_config_params = {0};

/**
 *  �� �� �� : FLASH���ó�ʼ��
 *  ��    �� : ��
 *  �� �� ֵ : ��
 */
void Params_Flash_Configuration(void)
{
    params_flash = os_device_find(FLASH_PARAMS_NAME);
}
DEV_INIT_CALL(Params_Flash_Configuration);

/**
 *  �� �� �� : ������ò����Ƿ���Ч
 *  ��    �� : ��
 *  �� �� ֵ : ����� 1/0
 */
int is_config_params_avaliable(void)
{
    return (g_config_params.Valid_Flag == 0xF1) ? (1) : (0);
}

/**
 *  �� �� �� : �������ò���
 *  ��    �� : ��
 *  �� �� ֵ : ��
 */
void load_config_params(void)
{     
    os_uint16_t Offset = 0;
    CONFIG_PARAMS data_buff;
    
    if(params_flash == OS_NULL)
    {
        return;
    }
    
    while((Personal_Data+Offset)->Valid_Flag == 0xF1)
    {
        Offset += 1;
    }
    
    if(Offset)
    {
        Offset = Offset-1;
    }
    
    os_device_read(params_flash, (os_uint32_t)(PARAMANAGE_FLASH_OFFSET_ADDR+Offset*sizeof(CONFIG_PARAMS)), &data_buff, sizeof(CONFIG_PARAMS));
    memcpy((void *)&g_config_params, &data_buff, sizeof(CONFIG_PARAMS)); //��������
}

/**
 *  �� �� �� : ��ȡ��������
 *  ��    �� : ��
 *  �� �� ֵ : CONFIG_PARAMS�ṹ��ָ��
 */
CONFIG_PARAMS *get_config_params(void)
{
    os_uint16_t __INIT_LD_PWM[3]  = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_LD_PWM__;
    os_uint16_t __INIT_APD_PWM[3] = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_APD_PWM__;
    os_int16_t __INIT_CAL_DIST[4] = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_CAL_DIST__;
    os_int16_t __INIT_CAL_DATA[4] = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_CAL_DATA__;
    char __INIT_ID_DATE[12]       = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_ID__;
    IMU_CONFIG_PARAMS __INIT_IMU_PARAM = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_IMU_PARAM__;
    
    if(g_config_params.Valid_Flag != 0xF1)
    {
        load_config_params();
        
        if(g_config_params.Valid_Flag != 0xF1)
        {
            g_config_params.Valid_Flag      = 0xF1;
            g_config_params.Unit            = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_UNIT__;
            g_config_params.Work_Mode       = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_WORK_MODE__;
            g_config_params.Sys_Mode        = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_SYS_MODE__;
            g_config_params.Brightness      = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_BRIGHTNESS__;
            g_config_params.Serial_com_baud = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_SERIAL_COM_BAUD__;
            g_config_params.Remote_match    = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_REMOTE_MATCH__;
            g_config_params.Cal_APD_Pwm     = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_CAL_APD_PWM__;
            g_config_params.Cal_dist_B1     = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_CAL_DIST_B1__;
            g_config_params.Cal_dist_B2     = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_CAL_DIST_B2__;
            g_config_params.Cal_dist_K1     = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_CAL_DIST_K1__;
            g_config_params.Cal_dist_K2     = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_CAL_DIST_K2__;
            g_config_params.Cal_APD_Temp    = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_CAL_APD_TEMP__;
            g_config_params.Cal_Angle       = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_CAL_ANGLE__;
            g_config_params.Cal_state       = __SOFTCFG_DEFAULT_PARAMANAGE_CONFIG_CAL_STATE__;
            g_config_params.IMU_Param       = __INIT_IMU_PARAM;
            memcpy((void *)&g_config_params.LD_Pwm[0],   &__INIT_LD_PWM[0],   sizeof(__INIT_LD_PWM));   //��������
            memcpy((void *)&g_config_params.APD_Pwm[0],  &__INIT_APD_PWM[0],  sizeof(__INIT_APD_PWM));  //��������
            memcpy((void *)&g_config_params.Cal_Dist[0], &__INIT_CAL_DIST[0], sizeof(__INIT_CAL_DIST)); //��������
            memcpy((void *)&g_config_params.Cal_Data[0], &__INIT_CAL_DATA[0], sizeof(__INIT_CAL_DATA)); //��������
            memcpy((void *)&g_config_params.IDentifyX[0],&__INIT_ID_DATE[0],  sizeof(__INIT_ID_DATE)); //��������
            
            save_config_params((CONFIG_PARAMS *)&g_config_params); //�������ò���
        }
    }
    
    return (CONFIG_PARAMS *)&g_config_params;
}

/**
 *  �� �� �� : �������ò���
 *  ��    �� : CONFIG_PARAMS�ṹ��ָ��
 *  �� �� ֵ : �����Ƿ�ɹ����� 0/-1
 */
int save_config_params(CONFIG_PARAMS *params)
{
    CONFIG_PARAMS config_params;
    os_device_flash_erase_t erase_data;
    os_uint32_t Offset = 0;
    
    if((params == OS_NULL) || (params_flash == OS_NULL))
    {
        return -1;
    }
    
    while((Personal_Data+Offset)->Valid_Flag == 0xF1)
    {
        Offset += 1;
        
        if(Offset > (PARAMANAGE_FLASH_PAGE_SIZE/sizeof(CONFIG_PARAMS)-1))
        { 
            Offset = 0;
            break;
        }
    }
    
    if(Offset == 0)
    {
        //����FLASH
        erase_data.offset = PARAMANAGE_FLASH_OFFSET_ADDR;
        erase_data.size   = PARAMANAGE_FLASH_PAGE_SIZE - 1;
        os_device_control(params_flash, OS_NULL, &erase_data);
    }
    
    memset(&config_params, 0, sizeof(CONFIG_PARAMS));      //�������
    memcpy(&config_params, params, sizeof(CONFIG_PARAMS)); //��������
    config_params.Valid_Flag = 0xF1;
    
    os_device_write(params_flash, (os_uint32_t)(PARAMANAGE_FLASH_OFFSET_ADDR+Offset*sizeof(CONFIG_PARAMS)), (os_uint32_t *)&config_params, sizeof(CONFIG_PARAMS));
    
    return 0;
}

/**
 *  �� �� �� : ��ȡ����汾��Ϣ
 *  ��    �� : ��
 *  �� �� ֵ : 16λ������汾��Ϣ����
 */
os_uint16_t get_version_information(void)
{
    int i;
    os_uint32_t addr;
    os_uint32_t ver = 0;
    
    addr = __MCU_FLASH_VER_ADRESS - __MCU_FLASH_START_ADDRESS;
    
    for(i=0; i<(addr/2); i++)
    {
        ver += *(os_uint16_t *)(__MCU_FLASH_START_ADDRESS + i*2);
    }
    
    return (os_uint16_t)ver;
}
void fmc_program(uint32_t status)
{
    /* unlock the flash program/erase controller */
    fmc_unlock();

    /* program flash */

        fmc_word_program(0x08001FF6U, (uint32_t)status);
        
        fmc_flag_clear(FMC_FLAG_END | FMC_FLAG_WPERR | FMC_FLAG_PGERR);
    
    /* lock the main FMC after the program operation */
    fmc_lock();
}

#endif /* end of USING_PARAMANAGE_PROTOCOL */
