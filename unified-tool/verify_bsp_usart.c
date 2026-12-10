#include "bsp_usart.h"
#include <stdio.h>
#include "bsp_time.h"
#include <stddef.h>

//�������� print �ض�λ�Ĵ���
#define UART_PRINT  USART1
#define USART_EN    0  //�رյ��Դ�ӡ   

void dma_config(uint32_t com);
extern void delay_1ms(unsigned int n_ms);

/*!
    \brief      initialize the USART configuration of the COM
    \param[in]  none
    \param[out] none
    \retval     none
*/
void MCU_USART1_Init(void)  //TX��PA6 RX��PA7
{

    /* DMAʱ��ʹ�� */
	  rcu_periph_clock_enable(RCU_DMA0);
    rcu_periph_clock_enable(RCU_GPIOA);
    rcu_periph_clock_enable(RCU_USART1);
    /* ��ʼ��GPIO�ṹ�� */
    gpio_af_set(GPIOA, GPIO_AF_0, GPIO_PIN_4);  // ����PA4ΪUSART2_TX���ܣ����ù���10
    gpio_af_set(GPIOA, GPIO_AF_0, GPIO_PIN_5);   // ����PA5ΪUSART2_RX���ܣ����ù���8

    /* configure USART Tx as alternate function push-pull */
    gpio_mode_set(GPIOA, GPIO_MODE_AF, GPIO_PUPD_PULLUP, GPIO_PIN_4);  // ����PA4Ϊ����ģʽ������
    gpio_output_options_set(GPIOA, GPIO_OTYPE_PP, GPIO_OSPEED_10MHZ, GPIO_PIN_4);  // ���������10MHz�ٶ�
    
    /* configure USART Rx as alternate function push-pull */
    gpio_mode_set(GPIOA, GPIO_MODE_AF, GPIO_PUPD_PULLUP, GPIO_PIN_5);  // ����PA5Ϊ����ģʽ������
    gpio_output_options_set(GPIOA, GPIO_OTYPE_PP, GPIO_OSPEED_10MHZ, GPIO_PIN_5);  // ���������10MHz�ٶ�

    /* USART configuration */
    usart_deinit(USART1);                         // ��λUSART2�Ĵ���
    usart_word_length_set(USART1, USART_WL_8BIT); // ��������λΪ8λ
    usart_stop_bit_set(USART1, USART_STB_1BIT);   // ����ֹͣλΪ1λ
    usart_parity_config(USART1, USART_PM_NONE);   // ����żУ��
    usart_baudrate_set(USART1, 115200U);          // ���ò�����Ϊ115200
    usart_receive_config(USART1, USART_RECEIVE_ENABLE);  // ʹ�ܽ���
    usart_transmit_config(USART1, USART_TRANSMIT_ENABLE); // ʹ�ܷ���
    usart_enable(USART1);        // ʹ��USART1
		
		usart_dma_receive_config(USART1, USART_RECEIVE_DMA_ENABLE);
		dma_config(USART1);
    usart_flag_clear(USART1, USART_FLAG_IDLE);     // ���IDLE��־λ
    usart_interrupt_enable(USART1, USART_INT_IDLE); // ʹ��IDLE�ж�		
}


#include "fifo.h"
#include "modbus_iot.h"

#define USART2_RDATA_ADDRESS      ((uint32_t)&USART_RDATA(USART2))
#define USART1_RDATA_ADDRESS      ((uint32_t)&USART_RDATA(USART1))
#define USART2_DATA_LENTH       100
#define USART1_DATA_LENTH       100
uint8_t usart2_rxbuffer[USART2_DATA_LENTH];

uint8_t usart1_rxbuffer[USART1_DATA_LENTH];
uint8_t usart1_fifo_buffer[USART1_DATA_LENTH];
_fifo_t usart1_rx_fifo={0};

#define RANGE_PROXY_CMD_FRAME      0x7EU
#define RANGE_PROXY_RESP_FRAME     0xFEU
#define RANGE_PROXY_VERSION        0x01U
#define RANGE_PROXY_TARGET_RANGE   0x02U
#define RANGE_PROXY_CMD_START      0x01U
#define RANGE_PROXY_CMD_STOP       0x02U
#define RANGE_PROXY_CMD_STATUS     0x03U
#define RANGE_PROXY_CMD_KEEPALIVE  0x04U
#define RANGE_PROXY_STATE_NORMAL   0x00U
#define RANGE_PROXY_STATE_RANGE    0x02U
#define RANGE_PROXY_ERR_OK         0x00U
#define RANGE_PROXY_ERR_BAD_FRAME  0x01U
#define RANGE_PROXY_ERR_BAD_TARGET 0x02U
#define RANGE_PROXY_ERR_BUSY       0x03U
#define RANGE_PROXY_ERR_SESSION    0x04U
#define RANGE_PROXY_ERR_INACTIVE   0x05U
#define RANGE_PROXY_ERR_BAUD       0x06U

#define RANGE_PROXY_NORMAL_UART1_BAUD 115200U
#define RANGE_PROXY_DEFAULT_BAUD      460800U
#define RANGE_PROXY_DEFAULT_IDLE_MS   60000U
#define RANGE_PROXY_DEFAULT_TOTAL_MS  300000U
#define RANGE_PROXY_CTRL_BUF_SIZE     80U
#define RANGE_PROXY_MIN_PAYLOAD       24U
#define RANGE_PROXY_RESP_PAYLOAD      26U

typedef struct {
    uint8_t cmd;
    uint32_t session_id;
    uint8_t target;
    uint8_t flags;
    uint32_t baud;
    uint32_t idle_ms;
    uint32_t total_ms;
} range_proxy_req_t;

static volatile uint8_t g_range_proxy_active = 0U;
static uint32_t g_range_proxy_session_id = 0U;
static uint32_t g_range_proxy_baud = RANGE_PROXY_DEFAULT_BAUD;
static uint32_t g_range_proxy_idle_ms = RANGE_PROXY_DEFAULT_IDLE_MS;
static uint32_t g_range_proxy_total_ms = RANGE_PROXY_DEFAULT_TOTAL_MS;
static uint32_t g_range_proxy_start_tick = 0U;
static uint32_t g_range_proxy_last_tick = 0U;
static uint8_t g_range_proxy_ctrl_buf[RANGE_PROXY_CTRL_BUF_SIZE];
static uint16_t g_range_proxy_ctrl_len = 0U;
static uint16_t g_range_proxy_ctrl_expected = 0U;

static uint32_t range_proxy_get_u32(const uint8_t *p)
{
    return (((uint32_t)p[0]) << 24) |
           (((uint32_t)p[1]) << 16) |
           (((uint32_t)p[2]) << 8)  |
           ((uint32_t)p[3]);
}

static void range_proxy_put_u32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)((v >> 24) & 0xFFU);
    p[1] = (uint8_t)((v >> 16) & 0xFFU);
    p[2] = (uint8_t)((v >> 8) & 0xFFU);
    p[3] = (uint8_t)(v & 0xFFU);
}

static uint16_t range_proxy_crc16(const uint8_t *data, uint16_t len)
{
    uint16_t crc = 0xFFFFU;

    for (uint16_t i = 0U; i < len; i++) {
        crc ^= data[i];
        for (uint8_t bit = 0U; bit < 8U; bit++) {
            if ((crc & 0x0001U) != 0U) {
                crc = (uint16_t)((crc >> 1) ^ 0xA001U);
            } else {
                crc = (uint16_t)(crc >> 1);
            }
        }
    }

    return crc;
}

static void range_proxy_usart2_send_byte(uint8_t data)
{
    usart_data_transmit(USART2, data);
    while (RESET == usart_flag_get(USART2, USART_FLAG_TBE)) {
    }
}

static void range_proxy_usart2_send_data(const uint8_t *data, uint16_t len)
{
    for (uint16_t i = 0U; i < len; i++) {
        range_proxy_usart2_send_byte(data[i]);
    }
}

static void range_proxy_ctrl_reset(void)
{
    g_range_proxy_ctrl_len = 0U;
    g_range_proxy_ctrl_expected = 0U;
}

static void range_proxy_ctrl_flush_to_uart1(void)
{
    for (uint16_t i = 0U; i < g_range_proxy_ctrl_len; i++) {
        usart1_send_byte(g_range_proxy_ctrl_buf[i]);
    }
    range_proxy_ctrl_reset();
}

static void range_proxy_reset_uart1_rx_path(void)
{
    fifo_register(&usart1_rx_fifo, usart1_fifo_buffer, USART1_DATA_LENTH, NULL, NULL);
    dma_channel_disable(DMA0, DMA_CH5);
    dma_flag_clear(DMA0, DMA_CH5, DMA_FLAG_FTF);
    dma_transfer_number_config(DMA0, DMA_CH5, USART1_DATA_LENTH);
    dma_channel_enable(DMA0, DMA_CH5);
}

static void range_proxy_set_uart1_baud(uint32_t baud)
{
    while (RESET == usart_flag_get(USART1, USART_FLAG_TC)) {
    }
    dma_channel_disable(DMA0, DMA_CH5);
    usart_disable(USART1);
    usart_baudrate_set(USART1, baud);
    usart_enable(USART1);
    range_proxy_reset_uart1_rx_path();
}

static uint8_t range_proxy_decode_frame(const uint8_t *frame, uint16_t len, range_proxy_req_t *req)
{
    uint16_t payload_len;
    uint16_t total_len;
    const uint8_t *payload;
    uint16_t recv_crc;
    uint16_t calc_crc;

    if (frame == NULL || req == NULL || len < (7U + RANGE_PROXY_MIN_PAYLOAD)) {
        return 0U;
    }
    if (frame[0] != 0xAAU || frame[1] != RANGE_PROXY_CMD_FRAME || frame[len - 1U] != 0x55U) {
        return 0U;
    }

    payload_len = (uint16_t)((((uint16_t)frame[2]) << 8) | frame[3]);
    total_len = (uint16_t)(7U + payload_len);
    if (payload_len < RANGE_PROXY_MIN_PAYLOAD || total_len != len) {
        return 0U;
    }

    recv_crc = (uint16_t)((((uint16_t)frame[len - 3U]) << 8) | frame[len - 2U]);
    calc_crc = range_proxy_crc16(&frame[1], (uint16_t)(3U + payload_len));
    if (recv_crc != calc_crc) {
        return 0U;
    }

    payload = &frame[4];
    if (payload[0] != 'G' || payload[1] != 'L' || payload[2] != 'P' || payload[3] != 'X') {
        return 0U;
    }
    if (payload[4] != RANGE_PROXY_VERSION) {
        return 0U;
    }

    req->cmd = payload[5];
    req->session_id = range_proxy_get_u32(&payload[6]);
    req->target = payload[10];
    req->flags = payload[11];
    req->baud = range_proxy_get_u32(&payload[12]);
    req->idle_ms = range_proxy_get_u32(&payload[16]);
    req->total_ms = range_proxy_get_u32(&payload[20]);
    return 1U;
}

static void range_proxy_send_response(const range_proxy_req_t *req, uint8_t err)
{
    uint8_t frame[1U + 1U + 2U + RANGE_PROXY_RESP_PAYLOAD + 2U + 1U];
    uint8_t payload[RANGE_PROXY_RESP_PAYLOAD];
    uint16_t pos = 0U;
    uint16_t crc;
    uint32_t session = req ? req->session_id : g_range_proxy_session_id;
    uint8_t req_cmd = req ? req->cmd : RANGE_PROXY_CMD_STATUS;
    uint8_t state = g_range_proxy_active ? RANGE_PROXY_STATE_RANGE : RANGE_PROXY_STATE_NORMAL;
    uint8_t target = req ? req->target : RANGE_PROXY_TARGET_RANGE;

    payload[0] = 'G';
    payload[1] = 'L';
    payload[2] = 'P';
    payload[3] = 'X';
    payload[4] = RANGE_PROXY_VERSION;
    payload[5] = (uint8_t)(req_cmd | 0x80U);
    range_proxy_put_u32(&payload[6], session);
    payload[10] = state;
    payload[11] = err;
    payload[12] = target;
    payload[13] = req ? req->flags : 0U;
    range_proxy_put_u32(&payload[14], g_range_proxy_baud);
    range_proxy_put_u32(&payload[18], g_range_proxy_idle_ms);
    range_proxy_put_u32(&payload[22], g_range_proxy_total_ms);

    frame[pos++] = 0xAAU;
    frame[pos++] = RANGE_PROXY_RESP_FRAME;
    frame[pos++] = 0x00U;
    frame[pos++] = RANGE_PROXY_RESP_PAYLOAD;
    for (uint16_t i = 0U; i < RANGE_PROXY_RESP_PAYLOAD; i++) {
        frame[pos++] = payload[i];
    }
    crc = range_proxy_crc16(&frame[1], (uint16_t)(3U + RANGE_PROXY_RESP_PAYLOAD));
    frame[pos++] = (uint8_t)((crc >> 8) & 0xFFU);
    frame[pos++] = (uint8_t)(crc & 0xFFU);
    frame[pos++] = 0x55U;
    range_proxy_usart2_send_data(frame, pos);
}

static uint8_t range_proxy_baud_valid(uint32_t baud)
{
    return (baud >= 9600U && baud <= 921600U) ? 1U : 0U;
}

static void range_proxy_enter_normal(void)
{
    g_range_proxy_active = 0U;
    range_proxy_ctrl_reset();
    range_proxy_set_uart1_baud(RANGE_PROXY_NORMAL_UART1_BAUD);
}

static void range_proxy_touch(void)
{
    g_range_proxy_last_tick = Handctrl_SystemTimerCnt;
}

static void range_proxy_start(const range_proxy_req_t *req)
{
    uint32_t baud;

    if (req->target != RANGE_PROXY_TARGET_RANGE) {
        range_proxy_send_response(req, RANGE_PROXY_ERR_BAD_TARGET);
        return;
    }
    if (g_range_proxy_active && g_range_proxy_session_id != req->session_id && ((req->flags & 0x01U) == 0U)) {
        range_proxy_send_response(req, RANGE_PROXY_ERR_BUSY);
        return;
    }

    baud = req->baud ? req->baud : RANGE_PROXY_DEFAULT_BAUD;
    if (!range_proxy_baud_valid(baud)) {
        range_proxy_send_response(req, RANGE_PROXY_ERR_BAUD);
        return;
    }

    g_range_proxy_session_id = req->session_id;
    g_range_proxy_baud = baud;
    g_range_proxy_idle_ms = req->idle_ms ? req->idle_ms : RANGE_PROXY_DEFAULT_IDLE_MS;
    g_range_proxy_total_ms = req->total_ms ? req->total_ms : RANGE_PROXY_DEFAULT_TOTAL_MS;
    if (g_range_proxy_idle_ms < 1000U) {
        g_range_proxy_idle_ms = RANGE_PROXY_DEFAULT_IDLE_MS;
    }
    if (g_range_proxy_total_ms < g_range_proxy_idle_ms) {
        g_range_proxy_total_ms = RANGE_PROXY_DEFAULT_TOTAL_MS;
    }

    range_proxy_set_uart1_baud(g_range_proxy_baud);
    g_range_proxy_start_tick = Handctrl_SystemTimerCnt;
    g_range_proxy_last_tick = g_range_proxy_start_tick;
    g_range_proxy_active = 1U;
    range_proxy_ctrl_reset();
    range_proxy_send_response(req, RANGE_PROXY_ERR_OK);
}

static uint8_t range_proxy_process_request(const range_proxy_req_t *req)
{
    if (req->cmd == RANGE_PROXY_CMD_START) {
        range_proxy_start(req);
        return 1U;
    }

    if (req->cmd == RANGE_PROXY_CMD_STATUS) {
        range_proxy_send_response(req, RANGE_PROXY_ERR_OK);
        return 1U;
    }

    if (req->cmd == RANGE_PROXY_CMD_STOP) {
        if (g_range_proxy_active && req->session_id != g_range_proxy_session_id) {
            range_proxy_send_response(req, RANGE_PROXY_ERR_SESSION);
            return 1U;
        }
        range_proxy_enter_normal();
        range_proxy_send_response(req, RANGE_PROXY_ERR_OK);
        return 1U;
    }

    if (!g_range_proxy_active) {
        range_proxy_send_response(req, RANGE_PROXY_ERR_INACTIVE);
        return 1U;
    }

    if (req->session_id != g_range_proxy_session_id) {
        range_proxy_send_response(req, RANGE_PROXY_ERR_SESSION);
        return 1U;
    }

    if (req->cmd == RANGE_PROXY_CMD_KEEPALIVE) {
        range_proxy_touch();
        range_proxy_send_response(req, RANGE_PROXY_ERR_OK);
        return 1U;
    }

    range_proxy_send_response(req, RANGE_PROXY_ERR_BAD_FRAME);
    return 1U;
}

uint8_t range_proxy_is_active(void)
{
    return g_range_proxy_active;
}

void range_proxy_poll(void)
{
    uint32_t now = Handctrl_SystemTimerCnt;

    if (!g_range_proxy_active) {
        return;
    }

    if (((uint32_t)(now - g_range_proxy_last_tick) > g_range_proxy_idle_ms) ||
        ((uint32_t)(now - g_range_proxy_start_tick) > g_range_proxy_total_ms)) {
        range_proxy_enter_normal();
    }
}

uint8_t range_proxy_uart2_frame(const uint8_t *data, uint16_t len)
{
    range_proxy_req_t req;

    if (!range_proxy_decode_frame(data, len, &req)) {
        return 0U;
    }

    range_proxy_process_request(&req);
    return 1U;
}

uint8_t range_proxy_uart2_rx_byte(uint8_t data)
{
    range_proxy_req_t req;
    uint16_t payload_len;

    if (!g_range_proxy_active) {
        return 0U;
    }

    range_proxy_touch();

    if (g_range_proxy_ctrl_len == 0U) {
        if (data == 0xAAU) {
            g_range_proxy_ctrl_buf[g_range_proxy_ctrl_len++] = data;
        } else {
            usart1_send_byte(data);
        }
        return 1U;
    }

    if (g_range_proxy_ctrl_len >= RANGE_PROXY_CTRL_BUF_SIZE) {
        range_proxy_ctrl_flush_to_uart1();
        usart1_send_byte(data);
        return 1U;
    }

    g_range_proxy_ctrl_buf[g_range_proxy_ctrl_len++] = data;

    if (g_range_proxy_ctrl_len == 2U && data != RANGE_PROXY_CMD_FRAME) {
        range_proxy_ctrl_flush_to_uart1();
        return 1U;
    }

    if (g_range_proxy_ctrl_len == 4U) {
        payload_len = (uint16_t)((((uint16_t)g_range_proxy_ctrl_buf[2]) << 8) | g_range_proxy_ctrl_buf[3]);
        g_range_proxy_ctrl_expected = (uint16_t)(7U + payload_len);
        if (payload_len < RANGE_PROXY_MIN_PAYLOAD || g_range_proxy_ctrl_expected > RANGE_PROXY_CTRL_BUF_SIZE) {
            range_proxy_ctrl_flush_to_uart1();
            return 1U;
        }
    }

    if (g_range_proxy_ctrl_expected != 0U && g_range_proxy_ctrl_len >= g_range_proxy_ctrl_expected) {
        if (range_proxy_decode_frame(g_range_proxy_ctrl_buf, g_range_proxy_ctrl_len, &req)) {
            range_proxy_process_request(&req);
            range_proxy_ctrl_reset();
        } else {
            range_proxy_ctrl_flush_to_uart1();
        }
    }

    return 1U;
}

uint8_t range_proxy_uart2_idle(void)
{
    uint8_t was_proxy = (uint8_t)(g_range_proxy_active || (g_range_proxy_ctrl_len > 0U));

    if (g_range_proxy_ctrl_len > 0U) {
        range_proxy_ctrl_flush_to_uart1();
    }
    range_proxy_poll();
    return was_proxy;
}

uint8_t range_proxy_uart1_rx_packet(const uint8_t *data, uint16_t len)
{
    if (!g_range_proxy_active) {
        return 0U;
    }

    if (data != NULL && len > 0U) {
        range_proxy_usart2_send_data(data, len);
        range_proxy_touch();
    }

    return 1U;
}

void dma_config(uint32_t com)
{
		dma_single_data_parameter_struct dma_init_struct;
       
    if(USART1 == com){
			 rcu_periph_clock_enable(RCU_DMA0);
				
			fifo_register(&usart1_rx_fifo, usart1_fifo_buffer, USART1_DATA_LENTH, NULL, NULL);
			
			/* initialize DMA0 channel5 */
			dma_deinit(DMA0, DMA_CH5);
			dma_single_data_para_struct_init(&dma_init_struct);
			dma_init_struct.periph_addr = (uint32_t)USART1_RDATA_ADDRESS;
			dma_init_struct.periph_inc = DMA_PERIPH_INCREASE_DISABLE;
			dma_init_struct.memory0_addr = (uint32_t)usart1_rxbuffer;
			dma_init_struct.memory_inc = DMA_MEMORY_INCREASE_ENABLE;
			dma_init_struct.periph_memory_width = DMA_MEMORY_WIDTH_8BIT;
			dma_init_struct.circular_mode = DMA_CIRCULAR_MODE_DISABLE;
			dma_init_struct.direction = DMA_PERIPH_TO_MEMORY;
			dma_init_struct.number = USART1_DATA_LENTH;
			dma_init_struct.priority = DMA_PRIORITY_ULTRA_HIGH;
			dma_single_data_mode_init(DMA0, DMA_CH5, &dma_init_struct);
			
			/* select DMA channel peripheral */
			dma_channel_subperipheral_select(DMA0, DMA_CH5, DMA_SUBPERI4);
			
			/* enable DMA channel1 */
			dma_channel_enable(DMA0, DMA_CH5);			
			
			/* USART DMA enable for reception */
			usart_dma_receive_config(USART1, USART_RECEIVE_DMA_ENABLE);
			
			dma_flag_clear(DMA0, DMA_CH5, DMA_FLAG_FTF);
    }    
    else if(USART2 == com){
			 rcu_periph_clock_enable(RCU_DMA0);
				
			/* initialize DMA0 channel1 */
			dma_deinit(DMA0, DMA_CH1);
			dma_single_data_para_struct_init(&dma_init_struct);
			dma_init_struct.periph_addr = (uint32_t)USART2_RDATA_ADDRESS;
			dma_init_struct.periph_inc = DMA_PERIPH_INCREASE_DISABLE;
			dma_init_struct.memory0_addr = (uint32_t)usart2_rxbuffer;
			dma_init_struct.memory_inc = DMA_MEMORY_INCREASE_ENABLE;
			dma_init_struct.periph_memory_width = DMA_MEMORY_WIDTH_8BIT;
			dma_init_struct.circular_mode = DMA_CIRCULAR_MODE_DISABLE;
			dma_init_struct.direction = DMA_PERIPH_TO_MEMORY;
			dma_init_struct.number = USART2_DATA_LENTH;
			dma_init_struct.priority = DMA_PRIORITY_ULTRA_HIGH;
			dma_single_data_mode_init(DMA0, DMA_CH1, &dma_init_struct);
			
			/* select DMA channel peripheral */
			dma_channel_subperipheral_select(DMA0, DMA_CH1, DMA_SUBPERI4);
			
			/* USART DMA enable for reception */
			usart_dma_receive_config(USART2, USART_RECEIVE_DMA_ENABLE);
			/* enable DMA channel1 */
			dma_channel_enable(DMA0, DMA_CH1);
    				
			dma_flag_clear(DMA0, DMA_CH1, DMA_FLAG_FTF);
    }
		
}

extern void check_boot_cmd(void);
volatile unsigned int uart1_rx_lenth=0;

//����ͨ�Ŵ����жϴ������
void USART1_IRQHandler(void)
{
    // �����жϴ������⵽���߿��У�
    if (usart_interrupt_flag_get(USART1, USART_INT_FLAG_IDLE) != RESET)
    {
         uint8_t proxy_active = 0U;
         uint8_t proxy_rx_copy[USART1_DATA_LENTH];
         usart_interrupt_flag_clear(USART1,USART_INT_FLAG_IDLE); // ��������жϱ�־
         usart_data_receive(USART1);
			
         uart1_rx_lenth= USART1_DATA_LENTH - (dma_transfer_number_get(DMA0,DMA_CH5));

         proxy_active = range_proxy_is_active();
         if(proxy_active && (uart1_rx_lenth > USART1_DATA_LENTH))
         {
             uart1_rx_lenth = USART1_DATA_LENTH;
         }
         if(proxy_active && (uart1_rx_lenth > 0))
         {
             for(uint16_t i = 0; i < uart1_rx_lenth; i++)
             {
                 proxy_rx_copy[i] = usart1_rxbuffer[i];
             }
         }
			
         dma_channel_disable(DMA0,DMA_CH5);
				 dma_flag_clear(DMA0, DMA_CH5, DMA_FLAG_FTF);
         dma_transfer_number_config(DMA0,DMA_CH5,USART1_DATA_LENTH);
         dma_channel_enable(DMA0,DMA_CH5);

         if(proxy_active)
         {
             range_proxy_uart1_rx_packet((const uint8_t *)&(proxy_rx_copy[0]), uart1_rx_lenth);
         }
			   else if((usart1_rx_fifo.buf_size>0)&&(uart1_rx_lenth>0))
			   {
			       fifo_write(&usart1_rx_fifo, (const unsigned char *)&(usart1_rxbuffer[0]), uart1_rx_lenth); //�����յ�������ת�浽fifo��������
			   }
    }
}



#define __serial_measure_com1_read(n, i)  fifo_read(&usart1_rx_fifo, n, i) 
#define __serial_measure_com1_write(n, i) usart1_send_byte(n,i)


#define SERIAL_WORK_CMD0_LEN  8

void Serial_measure_com1_Protocol(void)
{

    uint8_t  i = 0;
    uint8_t  rx_buff = 0;
    uint32_t crc_sum=0, crc_src=0;
    static uint8_t byte = 0;
    static uint8_t com_mode = 0;
    static uint8_t byte_num = 8;
    static uint8_t buff[20] = {0};
    int state_save = 0xff;

    range_proxy_poll();
    if(range_proxy_is_active())
    {
        return;
    }
    
		
    if(__serial_measure_com1_read(&rx_buff, 1) == 1)
    {		
            if(rx_buff == 0x01)
            {
                byte = 0;
                byte_num = SERIAL_WORK_CMD0_LEN;
                com_mode = 1; //������Э��
                						   							
                buff[byte] = rx_buff;
                byte++;               						 
							
                for(i=byte; i<byte_num; i++)
                {
                    if(__serial_measure_com1_read(&rx_buff, 1) == 1)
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
        
				
        if((byte == byte_num) && (com_mode != 0))
        {
            byte = 0;
            			  								
            if((byte_num == SERIAL_WORK_CMD0_LEN) && (com_mode == 1))
            {
							  extern uint16_t CRC16_Modbus(uint8_t *_pBuf, uint16_t _usLen);
							  uint16_t usAddress,data;
							
							  crc_sum = ((uint16_t)buff[6] << 8) | ((uint16_t) buff[7]);
                usAddress =((uint16_t)buff[2]<< 8) | (buff[3]);
							  data = ((uint16_t)buff[4] << 8) | ((uint16_t) buff[5]);
							
                //У�����ݰ�ͷ&У���
                if((buff[0] == 0x01) && (buff[1] == 0x06) && (CRC16_Modbus(buff, 6)== (uint16_t)crc_sum))
                {
									switch(usAddress)
									{
										case 0x1020:    // ֱ�߲�������
											// �洢�������ݵ��ṹ��
											modbus_pack->Dist_data = data;
											//OLED_Distance_Display(Dist_data);
											printf("��ַ0x1010��Ӧ ��������Ϊ%d\r\n", data);
											break;
											
										case 0x1021:    // �Ƕ�����
											// �洢�Ƕ����ݵ��ṹ��
											modbus_pack->Angle_data = data;
											//printf("��ַ0x1011��Ӧ ��������Ϊ%#x\r\n", data);
											break;
											
										case 0x1022:    // ��������
											// �洢�����������ݵ��ṹ��
											modbus_pack->Trajectory_cal = data;
											//printf("��ַ0x1012��Ӧ ��������Ϊ%#x\r\n", data);
											break;
									}
                }
            }

          }
            
          com_mode = 0;
        

					check_boot_cmd();  //����Ƿ�����������
}



// ���ļ�ĩβ��Ӻ���ʵ��
/**
 * @brief ͨ��USART2���͵����ֽ�
 * @param data: Ҫ���͵��ֽ�����
 */
void usart1_send_byte(uint8_t data)
{
    usart_data_transmit(USART1, data);
    while(RESET == usart_flag_get(USART1, USART_FLAG_TBE));
}

/**
 * @brief ͨ��USART1������������
 * @param data: Ҫ���͵���������ָ��
 * @param length: ���ݳ���
 */
void usart1_send_data(uint8_t *data, uint16_t length)
{
    for(uint16_t i = 0; i < length; i++)
    {
        usart1_send_byte(data[i]);
    }
}
  
#ifdef GD_ECLIPSE_GCC
/* retarget the C library printf function to the USART, in Eclipse GCC environment */
int __io_putchar(int ch)
{
    usart_data_transmit(USART2, (uint8_t) ch );
    while(RESET == usart_flag_get(USART2, USART_FLAG_TBE));
    return ch;
}
#else
/* retarget the C library printf function to the USART */
int fputc(int ch, FILE *f)
{

#if USART_EN
    usart_data_transmit(UART_PRINT, (uint8_t)ch);
    while(RESET == usart_flag_get(UART_PRINT, USART_FLAG_TBE));
#endif

	
//    usart_data_transmit(USART2, (uint8_t) ch );
//    while(RESET == usart_flag_get(USART2, USART_FLAG_TBE));
//    return ch;	
	
    return ch;
}
#endif /* GD_ECLIPSE_GCC */








