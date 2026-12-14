/*
 * 弹道数学工具模块。
 *
 * 该模块不依赖硬件、协议或上位机；只提供物理层和策略层共享的确定性基础运算。
 */
#include "ballistics_internal.h"

#include <math.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

/* 将浮点数限制在闭区间内，所有输入归一化统一走此函数。 */
float ballistics_math_clampf(float value, float lower, float upper)
{
    if (value < lower) return lower;
    if (value > upper) return upper;
    return value;
}

/* 返回浮点绝对值，避免策略层各自实现符号处理。 */
float ballistics_math_absf(float value)
{
    return value < 0.0f ? -value : value;
}

/* 按远离零点规则转换为 32 位整数，供像素与毫米偏移输出共用。 */
int32_t ballistics_math_round_i32(float value)
{
    if (value >= 0.0f) {
        return (int32_t)(value + 0.5f);
    }
    return (int32_t)(value - 0.5f);
}

/* 将角度单位从度转换为弧度，内部物理计算只使用弧度。 */
float ballistics_math_deg_to_rad(float degree)
{
    return degree * (float)(M_PI / 180.0);
}
