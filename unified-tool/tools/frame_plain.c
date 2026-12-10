/**
 * @file    frame.c
 * @brief   协议帧实现 — 解析 / 构建 / 发送
 *
 * 中文:
 * - 本文件负责协议帧的解析、回包构建与发送封装。
 * - 重构后整个项目中只有此文件调用 `frame_hw_send()`，其它模块只关心“回什么帧”。
 *
 * English:
 * - This file implements protocol framing: parse / build / send.
 * - After refactor, only this file calls `frame_hw_send()`.
 *
 * 帧格式 / Frame formats:
 * 1) 固定帧 Fixed (10B):
 *    `AA XX CMD D0 D1 D2 D3 XOR BB FF`
 *    XOR = CMD ^ D0 ^ D1 ^ D2 ^ D3
 *
 * 2) 变长帧 Variable:
 *    `AA XX CMD LEN DATA[0..LEN-1] XOR BB FF`
 *    XOR = CMD ^ LEN ^ DATA[0..LEN-1]
 *
 * 兼容提示 / Compatibility note:
 * - 历史协议里存在“AA EE + body + XOR + BB FF”的 legacy body 回包，
 *   这里也提供了封装 (protocol_reply_legacy_body)。
 *
 * @note 参考老代码: user/protocol/frame_builder.c + cmdanalyse.c 中的 send_byte 调用
 */


#include "frame.h"
#include <string.h>

/*============================================================================
 * XOR 校验
 *============================================================================*/

/**
 * @brief 计算 XOR 校验 / Calculate XOR checksum
 * @param data 输入数据 / input bytes
 * @param len  数据长度 / length
 * @return XOR value
 */
uint8_t frame_calc_xor(const uint8_t *data, uint16_t len)
{
    uint8_t xor_val = 0;
    for (uint16_t i = 0; i < len; i++) {
        xor_val ^= data[i];
    }
    return xor_val;
}

void frame_write_u16_be(uint8_t *buf, uint16_t value)
{
    buf[0] = (uint8_t)((value >> 8) & 0xFFu);
    buf[1] = (uint8_t)(value & 0xFFu);
}

void frame_write_u32_be(uint8_t *buf, uint32_t value)
{
    buf[0] = (uint8_t)((value >> 24) & 0xFFu);
    buf[1] = (uint8_t)((value >> 16) & 0xFFu);
    buf[2] = (uint8_t)((value >> 8) & 0xFFu);
    buf[3] = (uint8_t)(value & 0xFFu);
}

void frame_append_u16_be(uint8_t *payload, uint8_t *pos, uint16_t value)
{
    frame_write_u16_be(&payload[*pos], value);
    *pos = (uint8_t)(*pos + 2u);
}

void frame_append_s16_be(uint8_t *payload, uint8_t *pos, int16_t value)
{
    frame_write_u16_be(&payload[*pos], (uint16_t)value);
    *pos = (uint8_t)(*pos + 2u);
}

void frame_append_u32_be(uint8_t *payload, uint8_t *pos, uint32_t value)
{
    frame_write_u32_be(&payload[*pos], value);
    *pos = (uint8_t)(*pos + 4u);
}

uint32_t frame_read_u32_be(const uint8_t *buf)
{
    return ((uint32_t)buf[0] << 24)
         | ((uint32_t)buf[1] << 16)
         | ((uint32_t)buf[2] << 8)
         |  (uint32_t)buf[3];
}

/*============================================================================
 * 帧解析
 *============================================================================*/

/**
 * @brief 解析一帧数据 / Parse one received frame
 * @param rx_buf 接收缓冲区 / rx buffer
 * @param rx_len 接收长度 / rx length
 * @param frame  输出解析结果 / parsed output
 * @return 0=OK, -1=格式错误/长度不够, -2=XOR校验失败
 *
 * Notes:
 * - 仅做“帧层”校验，不校验 cmd 语义。
 * - 对固定帧，会把 D0..D3 同时写入 frame->payload，方便统一访问。
 */
int frame_parse(const uint8_t *rx_buf, uint16_t rx_len, parsed_frame_t *frame)
{
    if (rx_buf == NULL || frame == NULL || rx_len < 8) {
        return -1;
    }

    memset(frame, 0, sizeof(parsed_frame_t));

    /* 检查帧头 */
    if (rx_buf[0] != FRAME_HEAD1) return -1;
    if (rx_buf[1] != FRAME_HEAD2_CMD && rx_buf[1] != FRAME_HEAD2_RSP) return -1;

    /* 检查帧尾 */
    if (rx_buf[rx_len - 2] != FRAME_TAIL1 || rx_buf[rx_len - 1] != FRAME_TAIL2) return -1;

    /* 提取命令字节 */
    frame->cmd = rx_buf[2];

    /* 固定帧 (10字节): AA XX CMD D0 D1 D2 D3 XOR BB FF */
    if (rx_len == FRAME_FIXED_LEN) {
        frame->data[0] = rx_buf[3];
        frame->data[1] = rx_buf[4];
        frame->data[2] = rx_buf[5];
        frame->data[3] = rx_buf[6];
        frame->payload_len = 4;

        /* XOR = CMD ^ D0 ^ D1 ^ D2 ^ D3 */
        uint8_t calc_xor = frame_calc_xor(&rx_buf[2], 5);
        uint8_t recv_xor = rx_buf[7];
        frame->xor_ok = (calc_xor == recv_xor) ? 1 : 0;

        /* 也填充 payload 以统一访问 */
        memcpy(frame->payload, frame->data, 4);

        return frame->xor_ok ? 0 : -2;
    }

    /* 变长帧: AA XX CMD LEN DATA[0..N-1] XOR BB FF */
    if (rx_len >= 7) {
        uint8_t len = rx_buf[3];
        uint16_t expected_total = 4 + len + 3; /* head(2) + cmd(1) + len(1) + data(len) + xor(1) + tail(2) */

        if (rx_len < expected_total) return -1;
        if (len > FRAME_MAX_PAYLOAD) return -1;

        frame->payload_len = len;
        if (len > 0) {
            memcpy(frame->payload, &rx_buf[4], len);
        }
        /* 前4字节也填 data[] 便于简单命令访问 */
        for (int i = 0; i < 4 && i < len; i++) {
            frame->data[i] = rx_buf[4 + i];
        }

        /* XOR = CMD ^ LEN ^ DATA[0..N-1] */
        uint8_t calc_xor = frame_calc_xor(&rx_buf[2], 2 + len);
        uint8_t recv_xor = rx_buf[4 + len];
        frame->xor_ok = (calc_xor == recv_xor) ? 1 : 0;

        return frame->xor_ok ? 0 : -2;
    }

    return -1;
}

/*============================================================================
 * 帧构建 + 发送
 *============================================================================*/

/**
 * @brief 发送固定帧回包 / Reply fixed-length response frame
 * @param cmd 命令字 / command
 * @param d0..d3 4字节数据 / 4 data bytes
 */
void frame_reply_fixed(uint8_t cmd, uint8_t d0, uint8_t d1, uint8_t d2, uint8_t d3)
{
    uint8_t buf[FRAME_FIXED_LEN];

    buf[0] = FRAME_HEAD1;
    buf[1] = FRAME_HEAD2_RSP;
    buf[2] = cmd;
    buf[3] = d0;
    buf[4] = d1;
    buf[5] = d2;
    buf[6] = d3;
    buf[7] = cmd ^ d0 ^ d1 ^ d2 ^ d3;
    buf[8] = FRAME_TAIL1;
    buf[9] = FRAME_TAIL2;

    frame_hw_send(buf, FRAME_FIXED_LEN);
}

/**
 * @brief 发送变长帧回包 / Reply variable-length response frame
 * @param cmd 命令字 / command
 * @param payload 负载数据(可为NULL, 视 len) / payload bytes (may be NULL)
 * @param len 负载长度 / payload length
 *
 * Notes:
 * - 若 payload==NULL，则仍会发送 len 个 0 填充字节，保持帧长度一致。
 * - FRAME_MAX_PAYLOAD 上限在 frame.h 中定义。
 */
void frame_reply_variable(uint8_t cmd, const uint8_t *payload, uint8_t len)
{
    uint8_t buf[4 + FRAME_MAX_PAYLOAD + 3]; /* head(2)+cmd(1)+len(1)+data+xor(1)+tail(2) */
    uint16_t pos = 0;

    buf[pos++] = FRAME_HEAD1;
    buf[pos++] = FRAME_HEAD2_RSP;
    buf[pos++] = cmd;
    buf[pos++] = len;

    /* XOR 起始: CMD ^ LEN */
    uint8_t xor_val = cmd ^ len;

    for (uint8_t i = 0; i < len; i++) {
        uint8_t b = (payload != NULL) ? payload[i] : 0;
        buf[pos++] = b;
        xor_val ^= b;
    }

    buf[pos++] = xor_val;
    buf[pos++] = FRAME_TAIL1;
    buf[pos++] = FRAME_TAIL2;

    frame_hw_send(buf, pos);
}

/**
 * @brief 回一个固定帧错误码 / Reply a fixed error frame
 * @param cmd 对应命令字 / command
 * @param error_code 错误码 / error code
 */
void frame_reply_error(uint8_t cmd, uint8_t error_code)
{
    frame_reply_fixed(cmd, error_code, 0x00, 0x00, 0x00);
}

/**
 * @brief 直接发送原始字节流 / Send raw bytes
 * @note 这是最低层封装，调用者需自行保证格式。
 */
void protocol_send_raw(const uint8_t *data, uint16_t len)
{
    frame_hw_send(data, len);
}

/**
 * @brief Legacy: 发送 body，并按“body XOR + tail”补齐 / Legacy body reply helper
 * @param body body bytes (not including header/xor/tail)
 * @param len body length
 *
 * 格式 / Format:
 * `AA EE [body...] XOR BB FF`
 * XOR = XOR(body bytes) only.
 */
void protocol_reply_legacy_body(const uint8_t *body, uint8_t len)
{
    uint8_t header[2] = {0xAA, 0xEE};
    uint8_t tail[3];
    uint8_t xor_val = 0;
    uint8_t i;

    protocol_send_raw(header, sizeof(header));
    protocol_send_raw(body, len);

    for (i = 0; i < len; i++) {
        xor_val ^= body[i];
    }

    tail[0] = xor_val;
    tail[1] = FRAME_TAIL1;
    tail[2] = FRAME_TAIL2;
    protocol_send_raw(tail, sizeof(tail));
}

/**
 * @brief 回一个 (status + u32) 的固定响应 / Reply fixed frame with status + u32
 * @param cmd 命令字 / command
 * @param status 状态码 / status
 * @param value 32-bit值(大端拆分) / 32-bit value (serialized big-endian)
 */
void protocol_reply_status_u32(uint8_t cmd, uint8_t status, int32_t value)
{
    uint8_t response[10];

    response[0] = FRAME_HEAD1;
    response[1] = FRAME_HEAD2_RSP;
    response[2] = cmd;
    response[3] = status;
    response[4] = (uint8_t)((value >> 24) & 0xFF);
    response[5] = (uint8_t)((value >> 16) & 0xFF);
    response[6] = (uint8_t)((value >> 8) & 0xFF);
    response[7] = (uint8_t)(value & 0xFF);
    response[8] = FRAME_TAIL1;
    response[9] = FRAME_TAIL2;

    protocol_send_raw(response, sizeof(response));
}

/**
 * @brief 回波形数据: status + 两路 u16 序列 / Reply wave data: status + 2x u16 streams
 * @param cmd 命令字 / command
 * @param status 状态码 / status
 * @param first  第一通道数组 / first channel
 * @param second 第二通道数组 / second channel
 * @param count  点数 / sample count
 *
 * 格式 / Format:
 * - header: `AA EF cmd lenL lenH status`
 * - payload: first[0..count-1] as little-endian u16, then second[0..count-1] little-endian u16
 * - tail: `XOR BB FF`
 *
 * 注意 / Notes:
 * - 这里的 u16 按小端发送(低字节在前)，这是历史上位机解析习惯。
 * - len 是 16-bit：`1 + count*4` (status + 2 channels * count * 2B)。
 */
void protocol_reply_wave_u16x2(uint8_t cmd, uint8_t status,
                               const uint16_t *first, const uint16_t *second,
                               uint16_t count)
{
    uint16_t payload_len = (uint16_t)(1u + count * 4u);
    uint8_t len_l = (uint8_t)(payload_len & 0xFFu);
    uint8_t len_h = (uint8_t)((payload_len >> 8) & 0xFFu);
    uint8_t header[6];
    uint8_t tail[3];
    uint8_t xor_val;
    uint16_t i;

    header[0] = FRAME_HEAD1;
    header[1] = FRAME_HEAD2_RSP;
    header[2] = cmd;
    header[3] = len_l;
    header[4] = len_h;
    header[5] = status;
    xor_val = (uint8_t)(cmd ^ len_l ^ len_h ^ status);

    protocol_send_raw(header, sizeof(header));

    for (i = 0; i < count; i++) {
        uint8_t pair[2];
        pair[0] = (uint8_t)(first[i] & 0xFFu);
        pair[1] = (uint8_t)((first[i] >> 8) & 0xFFu);
        xor_val ^= pair[0] ^ pair[1];
        protocol_send_raw(pair, sizeof(pair));
    }

    for (i = 0; i < count; i++) {
        uint8_t pair[2];
        pair[0] = (uint8_t)(second[i] & 0xFFu);
        pair[1] = (uint8_t)((second[i] >> 8) & 0xFFu);
        xor_val ^= pair[0] ^ pair[1];
        protocol_send_raw(pair, sizeof(pair));
    }

    tail[0] = xor_val;
    tail[1] = FRAME_TAIL1;
    tail[2] = FRAME_TAIL2;
    protocol_send_raw(tail, sizeof(tail));
}


