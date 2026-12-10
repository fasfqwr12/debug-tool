/*
 * 弹道显示与击发策略模块。
 *
 * 本模块只消费已完成的弹道结果，将其映射到准星行列、能量状态和显示标志；
 * 不参与阻力、轨迹或归零计算，因此可以独立替换产品 UI 策略。
 */
#include "ballistics_internal.h"

/*
 * 将最终修正量转换为 HUD 决策。
 *
 * 约定：elevation_mil 和 windage_mil 已经是瞄准修正方向，而不是落点偏移方向。
 * 该约定在公共入口统一建立，避免设备弹道板和本地 C 的符号语义混用。
 */
void ballistics_policy_apply_hud(const ballistics_input_t *input,
                                 ballistics_output_t *output,
                                 float energy_j,
                                 float elevation_mil,
                                 float windage_mil)
{
    float min_energy = input->min_energy_j;
    float range = input->range_m;
    float zoom = input->zoom_x > 0.0f ? input->zoom_x : 10.0f;
    float min_range = input->reticle_min_range_m > 0.0f ? input->reticle_min_range_m : 100.0f;
    float max_range = input->reticle_max_range_m > 0.0f ? input->reticle_max_range_m : 1500.0f;
    float mil_per_row = input->reticle_mil_per_row_at_10x > 0.0f ?
        input->reticle_mil_per_row_at_10x : 1.28f;
    int32_t rows = input->reticle_rows > 0 ? input->reticle_rows : 17;
    int32_t max_cols = input->reticle_max_wind_cols > 0 ? input->reticle_max_wind_cols : 6;
    float target_width = input->target_width_m > 0.0f ? input->target_width_m : 0.0f;

    output->energy_j = energy_j;
    output->min_energy_j = min_energy;
    output->shot_margin_pct = 0.0f;
    output->target_angular_mil = range > 0.01f ? (target_width / range) * 1000.0f : 0.0f;

    /* 能量阈值关闭时不阻止射击；保留既有产品语义以兼容旧上位机。 */
    if (min_energy <= 0.0f) {
        output->shot_status = BALLISTICS_SHOT_OFF;
    } else if (energy_j <= 0.0f) {
        output->shot_status = BALLISTICS_SHOT_WAIT;
    } else {
        output->shot_margin_pct = ((energy_j - min_energy) / min_energy) * 100.0f;
        if (energy_j < min_energy) {
            output->shot_status = BALLISTICS_SHOT_NO_SHOT;
        } else if (output->shot_margin_pct < 18.0f) {
            output->shot_status = BALLISTICS_SHOT_MARGINAL;
        } else {
            output->shot_status = BALLISTICS_SHOT_VALID;
        }
    }

    /* 距离和准星行数是产品显示边界，与物理计算完全分离。 */
    output->hud_fault = BALLISTICS_HUD_FAULT_NONE;
    if (range < min_range || range > max_range) {
        output->hud_fault = BALLISTICS_HUD_FAULT_TOO_FAR;
    }

    output->reticle_raw_row = ballistics_math_absf(elevation_mil) * (zoom / 10.0f) / mil_per_row;
    if (output->hud_fault == BALLISTICS_HUD_FAULT_NONE &&
        output->reticle_raw_row > (float)(rows - 1) + 0.28f) {
        output->hud_fault = BALLISTICS_HUD_FAULT_ZOOM_OUT;
    }

    output->reticle_row = ballistics_math_round_i32(output->reticle_raw_row);
    if (output->reticle_row < 0) output->reticle_row = 0;
    if (output->reticle_row > rows - 1) output->reticle_row = rows - 1;

    output->reticle_col = ballistics_math_round_i32(ballistics_math_absf(windage_mil));
    if (output->reticle_col < 0) output->reticle_col = 0;
    if (output->reticle_col > max_cols) output->reticle_col = max_cols;
    output->reticle_side = windage_mil < 0.0f ? -1 : (windage_mil > 0.0f ? 1 : 0);

    output->show_x = (output->shot_status == BALLISTICS_SHOT_NO_SHOT ||
                      output->hud_fault == BALLISTICS_HUD_FAULT_TOO_FAR) ? 1 : 0;
    output->show_aim_dot = (output->hud_fault == BALLISTICS_HUD_FAULT_NONE) ? 1 : 0;
    output->can_shoot = (output->shot_status == BALLISTICS_SHOT_VALID ||
                         output->shot_status == BALLISTICS_SHOT_MARGINAL ||
                         output->shot_status == BALLISTICS_SHOT_OFF) &&
                        output->hud_fault == BALLISTICS_HUD_FAULT_NONE;

    output->reticle_flags = 0;
    if (output->show_x) output->reticle_flags |= BALLISTICS_RETICLE_SHOW_X;
    if (output->show_aim_dot) output->reticle_flags |= BALLISTICS_RETICLE_SHOW_AIM;
    if (output->can_shoot) output->reticle_flags |= BALLISTICS_RETICLE_CAN_SHOOT;

    /* 该坐标是现有显示标定公式，保留数值以保证旧 UI 的视觉兼容。 */
    output->reticle_x_pct = 50.0f;
    output->reticle_y_pct = 52.0f;
    if (rows > 1) {
        float y = 3.0f + (float)output->reticle_row * (94.0f / (float)(rows - 1));
        output->reticle_y_pct = 52.0f + y * 0.385f;
    }
    if (output->reticle_col > 0 && max_cols > 0) {
        float side = (float)output->reticle_side;
        float x = 50.0f + side * (8.8f + (float)(output->reticle_col - 1) * 7.05f);
        output->reticle_x_pct = 50.0f + (x - 50.0f) * 0.38f;
    }
}
