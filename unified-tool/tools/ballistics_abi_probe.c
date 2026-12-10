/*
 * 弹道公共 ABI 探针。
 *
 * 本文件仅用于桌面或交叉编译后的布局校验，不属于 MCU 运行时核心。它把 C 编译器
 * 看到的 sizeof/offsetof 输出给 ballistics_abi_check.py，与 Python ctypes 绑定对照。
 */
#include <stddef.h>
#include <stdio.h>

#include "ballistics_core.h"

#define BALLISTICS_PRINT_SIZE(type_name) \
    printf("sizeof.%s=%d\n", #type_name, (int)sizeof(type_name))
#define BALLISTICS_PRINT_OFFSET(type_name, field_name) \
    printf("offset.%s.%s=%d\n", #type_name, #field_name, \
           (int)offsetof(type_name, field_name))

int main(void)
{
    printf("abi_version=%d\n", BALLISTICS_ABI_VERSION);
    BALLISTICS_PRINT_SIZE(ballistics_input_t);
    BALLISTICS_PRINT_SIZE(ballistics_output_t);

    BALLISTICS_PRINT_OFFSET(ballistics_input_t, abi_size);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, bc);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, angle_deg);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, muzzle_velocity_ms);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, sight_height_mm);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, zero_range_m);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, altitude_m);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, temperature_c);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, humidity_pct);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, pressure_pa);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, head_wind_ms);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, cross_wind_ms);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, drag_model);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, range_m);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, focal_mm);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, pixel_um);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, detector_w);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, detector_h);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, display_w);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, display_h);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, bullet_weight_g);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, min_energy_j);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, zoom_x);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, target_width_m);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, reticle_min_range_m);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, reticle_max_range_m);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, reticle_mil_per_row_at_10x);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, reticle_rows);
    BALLISTICS_PRINT_OFFSET(ballistics_input_t, reticle_max_wind_cols);

    BALLISTICS_PRINT_OFFSET(ballistics_output_t, abi_size);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, result_flag);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, range_m);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, effective_range_m);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, time_s);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, final_velocity_ms);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, density_kg_m3);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, drop_m);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, zero_drop_m);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, vertical_correction_m);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, wind_drift_m);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, windage_correction_m);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, elevation_mil);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, windage_mil);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, elevation_moa);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, windage_moa);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, x_offset_px_f);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, y_offset_px_f);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, h_offset_mm);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, v_offset_mm);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, x_offset_px);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, y_offset_px);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, energy_j);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, min_energy_j);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, shot_margin_pct);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, target_angular_mil);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, reticle_raw_row);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, reticle_x_pct);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, reticle_y_pct);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, shot_status);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, hud_fault);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, reticle_row);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, reticle_col);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, reticle_side);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, show_x);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, show_aim_dot);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, can_shoot);
    BALLISTICS_PRINT_OFFSET(ballistics_output_t, reticle_flags);
    return 0;
}
