/*
 * 外部弹道板兼容层。
 *
 * 本模块只在调用方明确选择 compatibility API 时，在本地 C 解算结果之上叠加
 * 已验证的残差 LUT。它不包含串口、BLE、文件、训练器或 MCU HAL，因此桌面 DLL
 * 与嵌入式工程可以直接共用。基础 ballistics_core_solve() 从不调用本模块。
 */
#include "ballistics_internal.h"

#include <math.h>
#include <stddef.h>

/* 与 ballistics_core.c 保持一致的输出单位换算，属于兼容层输出重组的一部分。 */
#define BALLISTICS_COMPAT_MIL_TO_MOA 3.43774677f

/* 将兼容状态按 ABI 尺寸安全初始化，允许旧调用方不请求详细信息。 */
static void ballistics_external_compat_init_info(ballistics_external_compat_info_t *info)
{
    if (info == NULL) {
        return;
    }
    if (info->abi_size < (int32_t)sizeof(ballistics_external_compat_info_t)) {
        return;
    }
    info->result_flag = BALLISTICS_EXTERNAL_COMPAT_PROFILE_UNAVAILABLE;
    info->profile_version = g_ballistics_external_compat_profile.profile_version;
    info->profile_crc32 = g_ballistics_external_compat_profile.profile_crc32;
    info->drag_model = 0;
    info->point_count = 0;
    info->flags = BALLISTICS_EXTERNAL_COMPAT_FLAG_NONE;
    info->residual_h_mm = 0.0f;
    info->residual_v_mm = 0.0f;
}

/* 依据 G1/G7 模型选择对应残差表；其他模型不做无证据的兼容推断。 */
static const ballistics_external_compat_point_t *ballistics_external_compat_points(
    int32_t drag_model,
    int32_t *point_count)
{
    if (point_count != NULL) {
        *point_count = 0;
    }
    if (drag_model == BALLISTICS_MODEL_G1) {
        if (point_count != NULL) {
            *point_count = g_ballistics_external_compat_profile.g1_point_count;
        }
        return g_ballistics_external_compat_profile.g1_points;
    }
    if (drag_model == BALLISTICS_MODEL_G7) {
        if (point_count != NULL) {
            *point_count = g_ballistics_external_compat_profile.g7_point_count;
        }
        return g_ballistics_external_compat_profile.g7_points;
    }
    return NULL;
}

/*
 * 在已验证距离端点之间做线性插值。
 *
 * 范围外不外推：调用方得到原始本地 C 结果和 RANGE_UNCOVERED 状态，避免少量
 * 训练数据被误用于不可证明的远距离区间。
 */
static int32_t ballistics_external_compat_interpolate(
    const ballistics_external_compat_point_t *points,
    int32_t point_count,
    float range_m,
    float *residual_h_mm,
    float *residual_v_mm)
{
    int32_t index;

    if (points == NULL || point_count < 2 || residual_h_mm == NULL || residual_v_mm == NULL) {
        return 0;
    }
    if (range_m < (float)points[0].range_m ||
        range_m > (float)points[point_count - 1].range_m) {
        return 0;
    }
    for (index = 0; index < point_count; ++index) {
        if (fabsf(range_m - (float)points[index].range_m) < 0.0001f) {
            *residual_h_mm = (float)points[index].residual_h_mm;
            *residual_v_mm = (float)points[index].residual_v_mm;
            return 1;
        }
        if (index > 0 && range_m < (float)points[index].range_m) {
            const ballistics_external_compat_point_t *left = &points[index - 1];
            const ballistics_external_compat_point_t *right = &points[index];
            float width = (float)(right->range_m - left->range_m);
            float fraction;

            if (width <= 0.0f) {
                return 0;
            }
            fraction = (range_m - (float)left->range_m) / width;
            *residual_h_mm = (float)left->residual_h_mm +
                ((float)right->residual_h_mm - (float)left->residual_h_mm) * fraction;
            *residual_v_mm = (float)left->residual_v_mm +
                ((float)right->residual_v_mm - (float)left->residual_v_mm) * fraction;
            return 1;
        }
    }
    return 0;
}

/* 将兼容后的 H/V 修正重新投影到 mil、像素和 HUD，避免输出字段彼此矛盾。 */
static void ballistics_external_compat_refresh_output(const ballistics_input_t *input,
                                                       ballistics_output_t *output,
                                                       float residual_h_mm,
                                                       float residual_v_mm)
{
    float range_safe_m = input->range_m > 0.01f ? input->range_m : 0.01f;
    float pixel_per_m = 0.0f;
    float elevation_mil;
    float windage_mil;

    output->windage_correction_m += residual_h_mm * 0.001f;
    output->vertical_correction_m += residual_v_mm * 0.001f;
    elevation_mil = atanf(output->vertical_correction_m / range_safe_m) * 1000.0f;
    windage_mil = atanf(output->windage_correction_m / range_safe_m) * 1000.0f;
    output->elevation_mil = elevation_mil;
    output->windage_mil = windage_mil;
    output->elevation_moa = elevation_mil * BALLISTICS_COMPAT_MIL_TO_MOA;
    output->windage_moa = windage_mil * BALLISTICS_COMPAT_MIL_TO_MOA;
    if (input->focal_mm > 0.0f && input->pixel_um > 0.0f) {
        pixel_per_m = (input->focal_mm * 1000.0f) / (input->pixel_um * range_safe_m);
    }
    output->x_offset_px_f = output->windage_correction_m * pixel_per_m;
    output->y_offset_px_f = -output->vertical_correction_m * pixel_per_m;
    output->h_offset_mm = ballistics_math_round_i32(output->windage_correction_m * 1000.0f);
    output->v_offset_mm = ballistics_math_round_i32(output->vertical_correction_m * 1000.0f);
    output->x_offset_px = ballistics_math_round_i32(output->x_offset_px_f);
    output->y_offset_px = ballistics_math_round_i32(output->y_offset_px_f);
    ballistics_policy_apply_hud(input, output, output->energy_j, elevation_mil, windage_mil);
}

/* 返回已激活兼容表标识，供上位机与固件日志进行同一版本核对。 */
BALLISTICS_API const char *ballistics_external_compat_profile_id(void)
{
    return g_ballistics_external_compat_profile.profile_id;
}

/*
 * 显式运行本地 C 加外部板兼容表。
 *
 * 函数先运行原始 C 核心；只有 profile 已启用且 G1/G7/距离均覆盖时，才修改输出
 * 的瞄准修正字段。任何兼容层失败都保留原始输出，便于上位机做安全回退和对比。
 */
BALLISTICS_API int32_t ballistics_external_compat_solve(
    const ballistics_input_t *input,
    ballistics_output_t *output,
    ballistics_external_compat_info_t *info)
{
    const ballistics_external_compat_point_t *points;
    float residual_h_mm;
    float residual_v_mm;
    int32_t point_count;
    int32_t core_result;

    if (input == NULL || output == NULL) {
        return BALLISTICS_EXTERNAL_COMPAT_INVALID;
    }
    if (info != NULL && info->abi_size < (int32_t)sizeof(ballistics_external_compat_info_t)) {
        return BALLISTICS_EXTERNAL_COMPAT_INVALID;
    }
    ballistics_external_compat_init_info(info);
    core_result = ballistics_core_solve(input, output);
    if (core_result != 1) {
        if (info != NULL) {
            info->result_flag = BALLISTICS_EXTERNAL_COMPAT_INVALID;
        }
        return BALLISTICS_EXTERNAL_COMPAT_INVALID;
    }
    if (g_ballistics_external_compat_profile.enabled == 0) {
        return BALLISTICS_EXTERNAL_COMPAT_PROFILE_UNAVAILABLE;
    }
    points = ballistics_external_compat_points(input->drag_model, &point_count);
    if (info != NULL) {
        info->drag_model = input->drag_model;
        info->point_count = point_count;
    }
    if (points == NULL || point_count < 2) {
        if (info != NULL) {
            info->flags |= BALLISTICS_EXTERNAL_COMPAT_FLAG_MODEL_UNCOVERED;
            info->result_flag = BALLISTICS_EXTERNAL_COMPAT_COVERAGE_UNAVAILABLE;
        }
        return BALLISTICS_EXTERNAL_COMPAT_COVERAGE_UNAVAILABLE;
    }
    if (!ballistics_external_compat_interpolate(points, point_count, input->range_m,
                                                &residual_h_mm, &residual_v_mm)) {
        if (info != NULL) {
            info->flags |= BALLISTICS_EXTERNAL_COMPAT_FLAG_RANGE_UNCOVERED;
            info->result_flag = BALLISTICS_EXTERNAL_COMPAT_COVERAGE_UNAVAILABLE;
        }
        return BALLISTICS_EXTERNAL_COMPAT_COVERAGE_UNAVAILABLE;
    }
    ballistics_external_compat_refresh_output(input, output, residual_h_mm, residual_v_mm);
    if (info != NULL) {
        info->residual_h_mm = residual_h_mm;
        info->residual_v_mm = residual_v_mm;
        info->result_flag = BALLISTICS_EXTERNAL_COMPAT_OK;
    }
    return BALLISTICS_EXTERNAL_COMPAT_OK;
}
