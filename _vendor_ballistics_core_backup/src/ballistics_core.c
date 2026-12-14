/*
 * 弹道公共入口与结果编排模块。
 *
 * 本文件只保留 ABI 校验、输入归一化后的调用编排和输出组装。阻力、轨迹与归零
 * 属于 ballistics_physics.c；准星及击发状态属于 ballistics_policy.c。这样桌面
 * DLL、MCU 固件和未来协议适配层可以共享一个领域核心而不复制算法。
 */
#include "ballistics_internal.h"

#include <math.h>
#include <stddef.h>

#define BALLISTICS_VERSION_BASE "ballistics_core v0.6 compact-g1-g7"
#if BALLISTICS_INTEGRATOR == BALLISTICS_INTEGRATOR_RK2_MIDPOINT
#define BALLISTICS_VERSION_TEXT BALLISTICS_VERSION_BASE "-rk2"
#else
#define BALLISTICS_VERSION_TEXT BALLISTICS_VERSION_BASE "-euler"
#endif

/* mil 与 MOA 的固定换算系数；该值是输出契约的一部分。 */
#define BALLISTICS_MIL_TO_MOA 3.43774677f

/*
 * 返回当前核心版本。版本只描述本地 C 核心，不代表外部弹道板或 N32 固件版本。
 */
BALLISTICS_API const char *ballistics_core_version(void)
{
    return BALLISTICS_VERSION_TEXT;
}

/*
 * 执行一次本地弹道解算。
 *
 * 输入和输出均由 abi_size 保护；调用方应传入自身实际结构体尺寸。函数返回 1
 * 表示完成，返回 2 表示空指针、ABI 尺寸或关键物理输入无效。输出的 correction
 * 字段均表示“瞄准修正”，而不是弹着点偏移；协议层如使用另一套符号，必须在协议
 * 适配层转换，不能由 GUI 或物理层猜测。
 */
BALLISTICS_API int32_t ballistics_core_solve(const ballistics_input_t *input,
                                             ballistics_output_t *output)
{
    ballistics_environment_t environment;
    ballistics_trajectory_t zero_trajectory;
    ballistics_trajectory_t target_trajectory;
    float look_angle_rad;
    float zero_range_m;
    float sight_height_m;
    float zero_launch_angle_rad;
    float launch_angle_rad;
    float range_safe_m;
    float target_forward_m;
    float target_forward_safe_m;
    float elevation_rad;
    float windage_rad;
    float vertical_correction_m;
    float windage_correction_m;
    float elevation_mil;
    float windage_mil;
    float pixel_per_m;
    float bullet_weight_kg;
    float energy_j;
    float ignored_height_m;

    if (input == NULL || output == NULL) {
        return 2;
    }
    if (input->abi_size < (int32_t)sizeof(ballistics_input_t) ||
        output->abi_size < (int32_t)sizeof(ballistics_output_t)) {
        return 2;
    }
    if (input->bc <= 0.0f || input->muzzle_velocity_ms <= 0.0f || input->range_m <= 0.0f) {
        output->result_flag = 2;
        return 2;
    }

    ballistics_physics_make_environment(input, &environment);
    look_angle_rad = ballistics_math_deg_to_rad(input->angle_deg);
    zero_range_m = input->zero_range_m > 0.0f ? input->zero_range_m : input->range_m;
    sight_height_m = input->sight_height_mm * 0.001f;

    /* 归零始终以水平视线建立，目标解算再叠加当前倾角。 */
    zero_launch_angle_rad = ballistics_physics_solve_zero_angle(
        zero_range_m, 0.0f, input->muzzle_velocity_ms, input->bc, input->drag_model,
        &environment, input->head_wind_ms, input->cross_wind_ms, sight_height_m);
    launch_angle_rad = look_angle_rad + zero_launch_angle_rad;

    ballistics_physics_height_above_sight_line(
        zero_range_m, 0.0f, zero_launch_angle_rad, input->muzzle_velocity_ms,
        input->bc, input->drag_model, &environment, input->head_wind_ms,
        input->cross_wind_ms, sight_height_m, &zero_trajectory, &ignored_height_m);
    ballistics_physics_height_above_sight_line(
        input->range_m, look_angle_rad, launch_angle_rad, input->muzzle_velocity_ms,
        input->bc, input->drag_model, &environment, input->head_wind_ms,
        input->cross_wind_ms, sight_height_m, &target_trajectory, &ignored_height_m);

    range_safe_m = input->range_m > 0.01f ? input->range_m : 0.01f;
    target_forward_m = input->range_m * cosf(look_angle_rad);
    target_forward_safe_m = target_forward_m > 0.01f ? target_forward_m : 0.01f;
    elevation_rad = look_angle_rad - atan2f(target_trajectory.y_m, target_forward_safe_m);
    windage_rad = -atan2f(target_trajectory.z_m, target_forward_safe_m);
    vertical_correction_m = tanf(elevation_rad) * range_safe_m;
    windage_correction_m = tanf(windage_rad) * range_safe_m;
    elevation_mil = elevation_rad * 1000.0f;
    windage_mil = windage_rad * 1000.0f;
    pixel_per_m = 0.0f;
    bullet_weight_kg = input->bullet_weight_g > 0.0f ? input->bullet_weight_g * 0.001f : 0.0f;
    energy_j = 0.5f * bullet_weight_kg * target_trajectory.velocity_ms *
               target_trajectory.velocity_ms;

    if (input->focal_mm > 0.0f && input->pixel_um > 0.0f) {
        pixel_per_m = (input->focal_mm * 1000.0f) / (input->pixel_um * range_safe_m);
    }

    /* 以下字段顺序与含义保持 ABI v2 不变，供旧上位机绑定继续读取。 */
    output->result_flag = 1;
    output->range_m = input->range_m;
    output->effective_range_m = input->range_m * cosf(look_angle_rad);
    output->time_s = target_trajectory.time_s;
    output->final_velocity_ms = target_trajectory.velocity_ms;
    output->density_kg_m3 = environment.density_kg_m3;
    output->drop_m = target_trajectory.y_m;
    output->zero_drop_m = zero_trajectory.y_m;
    output->vertical_correction_m = vertical_correction_m;
    output->wind_drift_m = target_trajectory.z_m;
    output->windage_correction_m = windage_correction_m;
    output->elevation_mil = elevation_mil;
    output->windage_mil = windage_mil;
    output->elevation_moa = elevation_mil * BALLISTICS_MIL_TO_MOA;
    output->windage_moa = windage_mil * BALLISTICS_MIL_TO_MOA;
    output->x_offset_px_f = windage_correction_m * pixel_per_m;
    output->y_offset_px_f = -vertical_correction_m * pixel_per_m;
    output->h_offset_mm = ballistics_math_round_i32(windage_correction_m * 1000.0f);
    output->v_offset_mm = ballistics_math_round_i32(vertical_correction_m * 1000.0f);
    output->x_offset_px = ballistics_math_round_i32(output->x_offset_px_f);
    output->y_offset_px = ballistics_math_round_i32(output->y_offset_px_f);

    ballistics_policy_apply_hud(input, output, energy_j, elevation_mil, windage_mil);
    return 1;
}
