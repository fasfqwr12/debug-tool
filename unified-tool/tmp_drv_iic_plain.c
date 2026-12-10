#include "drv_iic.h"


void delay(void) 
{
    for (volatile int i = 0; i < 100; i++);
}

extern void delay_us(uint32_t count);

static void SCCB_Delay(void)
{
    delay_us(5);
}

void SCCB_SDA_IN(void)
{
    rcu_periph_clock_enable(RCU_GPIOC);
    
    gpio_mode_set(I2C_PORT, GPIO_MODE_INPUT, GPIO_PUPD_PULLUP, SDA_PIN);
}

void SCCB_SDA_OUT(void)
{
    rcu_periph_clock_enable(RCU_GPIOC);

    // ��Դ���Ƴ�ʼ��
    gpio_mode_set(I2C_PORT, GPIO_MODE_OUTPUT, GPIO_PUPD_PULLUP, SDA_PIN);
    gpio_output_options_set(I2C_PORT, GPIO_OTYPE_OD, GPIO_OSPEED_25MHZ, SDA_PIN);
    // gpio_bit_reset(I2C_PORT, SDA_PIN);
}

void I2C_GPIO_Config(void) 
{
    //=================================== MC3416 =====================================
    // ���� GPIO ʱ��
    rcu_periph_clock_enable(RCU_GPIOC);

    // ���� SCK ����    �����о͸�Ϊ���죬�����ٶ���߻��߽���~  ����֤�������Ļؿ�©�����
    gpio_mode_set(I2C_PORT, GPIO_MODE_OUTPUT, GPIO_PUPD_PULLUP, SCK_PIN);
    gpio_output_options_set(I2C_PORT, GPIO_OTYPE_OD, GPIO_OSPEED_25MHZ, SCK_PIN); 
    // gpio_init(I2C_PORT, GPIO_OTYPE_OD, GPIO_OSPEED_25MHZ, SCK_PIN);
    gpio_bit_set(I2C_PORT, SCK_PIN);

    // ���� SDA ����
    gpio_mode_set(I2C_PORT, GPIO_MODE_OUTPUT, GPIO_PUPD_PULLUP, SDA_PIN);
    gpio_output_options_set(I2C_PORT, GPIO_OTYPE_OD, GPIO_OSPEED_25MHZ, SDA_PIN);
    gpio_bit_set(I2C_PORT, SDA_PIN);
    //=================================== MC3416 =====================================
}
// INIT_EXPORT(I2C_GPIO_Config, "6");



//��ʼ��SCCB�ӿ�
void SCCB_Init(void)
{
    SCCB_Stop();
}

//SCCB��ʼ�ź�
//��ʱ��Ϊ�ߵ�ʱ��,�����ߵĸߵ���,ΪSCCB��ʼ�ź�
//�ڼ���״̬��,SDA��SCL��Ϊ�͵�ƽ
static void SCCB_Start(void)
{
    SCCB_SDA_1;     //�����߸ߵ�ƽ       
    SCCB_SCL_1;        //��ʱ���߸ߵ�ʱ���������ɸ�����
    SCCB_Delay();  
    SCCB_SDA_0;
    SCCB_Delay();     
    SCCB_SCL_0;        //�����߻ָ��͵�ƽ��������������Ҫ      
}

//SCCBֹͣ�ź�
//��ʱ��Ϊ�ߵ�ʱ��,�����ߵĵ͵���,ΪSCCBֹͣ�ź�
//����״����,SDA,SCL��Ϊ�ߵ�ƽ
static void SCCB_Stop(void)
{
    SCCB_SDA_0;
    SCCB_Delay();     
    SCCB_SCL_1;    
    SCCB_Delay(); 
    SCCB_SDA_1;    
    SCCB_Delay();
}  
//����NA�ź�
static void SCCB_No_Ack(void)
{
    SCCB_Delay();
    SCCB_SDA_1;    
    SCCB_SCL_1;    
    SCCB_Delay();
    SCCB_SCL_0;    
    SCCB_Delay();
    SCCB_SDA_0;    
    SCCB_Delay();
}
//SCCB,д��һ���ֽ�
//����ֵ:0,�ɹ�;1,ʧ��. 
static unsigned char SCCB_WR_Byte(unsigned char dat)
{
    unsigned char j,res;     
    for(j=0;j<8;j++) //ѭ��8�η�������
    {
        if(dat&0x80)SCCB_SDA_1;    
        else SCCB_SDA_0;
        dat<<=1;
        SCCB_Delay();
        SCCB_SCL_1;    
        SCCB_Delay();
        SCCB_SCL_0;           
    }             
    SCCB_SDA_IN();        //����SDAΪ���� 
    SCCB_Delay();
    SCCB_SCL_1;            //���յھ�λ,���ж��Ƿ��ͳɹ�
    SCCB_Delay();
    if(SCCB_READ_SDA)res=1;  //SDA=1����ʧ�ܣ�����1
    else res=0;         //SDA=0���ͳɹ�������0
    SCCB_SCL_0;         
    SCCB_SDA_OUT();        //����SDAΪ���    
    return res;  
}     
//SCCB ��ȡһ���ֽ�
//��SCL��������,��������
//����ֵ:����������
static unsigned char SCCB_RD_Byte(void)
{
    unsigned char temp=0,j;    
    SCCB_SDA_IN();        //����SDAΪ���� 

    for(j=8;j>0;j--)     //ѭ��8�ν�������
    {                   
        SCCB_Delay();
        SCCB_SCL_1;
        temp=temp<<1;
        if(SCCB_READ_SDA)temp++;   
        SCCB_Delay();
        SCCB_SCL_0;
    }    
    SCCB_SDA_OUT();        //����SDAΪ���    
    return temp;
}                                 




//����ֵ:0,�ɹ�;1,ʧ��.
unsigned char SCCB_WriteReg(unsigned char addr,unsigned short reg,unsigned char data)
{
    unsigned char res=0;
    SCCB_Start();                     //���SCCB����
    if(SCCB_WR_Byte(addr))res=1;    //д����ID      
       //if(SCCB_WR_Byte(reg>>8))res=1;    //д�Ĵ�����8λ��ַ
       if(SCCB_WR_Byte(reg))res=1;        //д�Ĵ�����8λ��ַ          
       if(SCCB_WR_Byte(data))res=1;     //д����     
      SCCB_Stop();      
      return    res;
}


//����ֵ:�����ļĴ���ֵ
unsigned char SCCB_ReadReg(unsigned char addr,unsigned short reg)
{
    volatile unsigned char val=0;
    
    SCCB_Start();                 //���SCCB����
    SCCB_WR_Byte(addr);    //д����ID
  //SCCB_WR_Byte(reg>>8);        //д�Ĵ�����8λ��ַ   
  SCCB_WR_Byte(reg);            //д�Ĵ�����8λ��ַ      
    //SCCB_Stop();
    //���üĴ�����ַ�󣬲��Ƕ�
    
    SCCB_Start();
    SCCB_WR_Byte(addr|0X01);//���Ͷ�����      
  val=SCCB_RD_Byte();             //��ȡ����
  SCCB_No_Ack();
  SCCB_Stop();
    
  return val;
}


