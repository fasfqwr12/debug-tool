/* ============================================================
 * oled1312_drv.h —— 驱动层 API（文档第 5 章契约）
 * 应用层只用这三个 set + tick/flush，永不出现 SEG 号。
 * ============================================================ */
#ifndef OLED1312_DRV_H
#define OLED1312_DRV_H

#include <stdint.h>

#define OLED_OFF   0
#define OLED_SHOW  1
#define OLED_BLINK 2

/* 返回值 */
#define UI_OK_0        0
#define UI_ERR_NAME   -1
#define UI_ERR_VALUE  -2
#define UI_ERR_CAP    -3

int  line_set    (const char *name, const char *val, uint8_t state, const char *unit);
int  selector_set(const char *name, const char *val, uint8_t state);
int  icon_set    (const char *name, uint8_t on);

void oled1312_tick(uint16_t ms);
int  oled1312_flush(void);              /* 脏才送屏，1=送了 */

const uint8_t *oled1312_fb(void);       /* 当前 48 字节显存（调试/回传用） */

#endif /* OLED1312_DRV_H */
