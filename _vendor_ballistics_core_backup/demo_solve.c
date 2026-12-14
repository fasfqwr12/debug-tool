// 最小可跑示例：不依赖上位机、不依赖 Python，直接调 C 核算一发。
// 编译（MinGW，64 位）：
//   gcc -O2 -I. -o demo_solve.exe demo_solve.c ballistics_core.c ballistics_physics.c ballistics_policy.c ballistics_math.c ballistics_external_compat.c ballistics_external_compat_profile.c
#include <stdio.h>
#include "ballistics_core.h"

int main(void) {
    ballistics_input_t in = {0};
    ballistics_output_t out = {0};
    in.abi_size = (int32_t)sizeof(in);
    out.abi_size = (int32_t)sizeof(out);

    in.bc = 0.48f;
    in.muzzle_velocity_ms = 850.0f;
    in.sight_height_mm = 20.0f;
    in.zero_range_m = 100.0f;
    in.range_m = 300.0f;
    in.altitude_m = 200.0f;
    in.temperature_c = 25.0f;
    in.humidity_pct = 50.0f;
    in.pressure_pa = 101325.0f;
    in.drag_model = BALLISTICS_MODEL_G7;

    in.bullet_weight_g = 4.0f;
    in.min_energy_j = 1000.0f;
    in.zoom_x = 10.0f;
    in.focal_mm = 50.0f;
    in.pixel_um = 12.0f;
    in.detector_w = 640;
    in.detector_h = 480;
    in.display_w = 1024;
    in.display_h = 600;
    in.target_width_m = 1.25f;
    in.reticle_min_range_m = 100.0f;
    in.reticle_max_range_m = 1500.0f;
    in.reticle_mil_per_row_at_10x = 1.28f;
    in.reticle_rows = 17;
    in.reticle_max_wind_cols = 6;

    int32_t rc = ballistics_core_solve(&in, &out);
    printf("version   : %s\n", ballistics_core_version());
    printf("abi_size  : in=%d out=%d rc=%d\n", (int)sizeof(in), (int)sizeof(out), (int)rc);
    printf("time_s    : %.5f\n", out.time_s);
    printf("final_v   : %.3f m/s\n", out.final_velocity_ms);
    printf("density   : %.5f kg/m3\n", out.density_kg_m3);
    printf("elevation : %.5f mil / %.5f moa\n", out.elevation_mil, out.elevation_moa);
    printf("windage   : %.5f mil\n", out.windage_mil);
    printf("energy    : %.3f J (margin %.3f%%)\n", out.energy_j, out.shot_margin_pct);
    printf("reticle   : raw=%.5f row=%d col=%d side=%d x=%.2f%% y=%.2f%%\n",
           out.reticle_raw_row, out.reticle_row, out.reticle_col, out.reticle_side,
           out.reticle_x_pct, out.reticle_y_pct);
    printf("status    : shot=%d hud_fault=%d can_shoot=%d flags=%d\n",
           out.shot_status, out.hud_fault, out.can_shoot, out.reticle_flags);
    return rc == 1 ? 0 : 1;
}
