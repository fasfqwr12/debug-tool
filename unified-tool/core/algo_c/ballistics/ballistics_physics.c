/*
 * 弹道物理计算模块。
 *
 * 本文件只处理大气、阻力、三自由度轨迹和归零角；不包含协议、GUI、BLE、
 * HAL 或动态内存，因此可由 Windows DLL 与 MCU 使用同一份源码编译。
 */
#include "ballistics_internal.h"

#include <math.h>
#include <stddef.h>

/*
 * G1/G7 阻力表按 0.025 Mach 采样、1e-4 量化。表驻留只读存储区，
 * 运行时仅做索引和线性插值，避免在 MCU 上引入 PCHIP 插值器。
 */
#define BALLISTICS_DRAG_CD_SCALE 0.0001f
#define BALLISTICS_DRAG_MACH_INV_STEP 40.0f
#define BALLISTICS_DRAG_CD_COUNT 201
#define BALLISTICS_DRAG_SI 0.00068422244f

/* 标准 G1 Cd 曲线的紧凑表，覆盖 Mach 0.0 至 5.0。 */
static const uint16_t ballistics_g1_cd_q4[BALLISTICS_DRAG_CD_COUNT] = {
    2629, 2594, 2558, 2523, 2487, 2450, 2413, 2378, 2344, 2311, 2278, 2246,
    2214, 2184, 2155, 2128, 2104, 2081, 2061, 2044, 2032, 2024, 2020, 2024,
    2034, 2052, 2082, 2120, 2165, 2230, 2313, 2417, 2546, 2706, 2901, 3136,
    3415, 3734, 4084, 4448, 4805, 5136, 5427, 5677, 5883, 6053, 6191, 6302,
    6393, 6463, 6518, 6559, 6589, 6610, 6621, 6624, 6625, 6619, 6607, 6592,
    6573, 6552, 6528, 6502, 6474, 6444, 6413, 6380, 6347, 6314, 6280, 6245,
    6210, 6175, 6141, 6106, 6072, 6037, 6003, 5968, 5934, 5900, 5867, 5835,
    5804, 5773, 5743, 5714, 5685, 5657, 5630, 5603, 5577, 5552, 5527, 5504,
    5481, 5459, 5438, 5417, 5397, 5378, 5360, 5342, 5325, 5309, 5293, 5278,
    5264, 5250, 5236, 5223, 5211, 5199, 5188, 5178, 5168, 5159, 5150, 5141,
    5133, 5125, 5118, 5111, 5105, 5099, 5094, 5089, 5084, 5079, 5075, 5071,
    5067, 5064, 5060, 5057, 5054, 5050, 5047, 5043, 5040, 5037, 5035, 5032,
    5030, 5028, 5026, 5024, 5022, 5020, 5019, 5017, 5016, 5014, 5013, 5011,
    5010, 5009, 5008, 5007, 5006, 5005, 5004, 5003, 5002, 5000, 4999, 4999,
    4998, 4997, 4997, 4997, 4996, 4996, 4996, 4995, 4995, 4995, 4994, 4994,
    4993, 4993, 4993, 4992, 4992, 4992, 4991, 4991, 4991, 4991, 4990, 4990,
    4990, 4990, 4990, 4989, 4989, 4989, 4988, 4988, 4988
};

/* 标准 G7 Cd 曲线采用与 G1 完全相同的量化与索引规则。 */
static const uint16_t ballistics_g7_cd_q4[BALLISTICS_DRAG_CD_COUNT] = {
    1198, 1198, 1197, 1197, 1196, 1195, 1194, 1193, 1193, 1194, 1194, 1194,
    1194, 1194, 1194, 1194, 1193, 1193, 1193, 1194, 1194, 1194, 1193, 1193,
    1194, 1195, 1197, 1199, 1202, 1207, 1215, 1226, 1242, 1266, 1306, 1368,
    1464, 1660, 2054, 2993, 3803, 4015, 4043, 4034, 4014, 3987, 3955, 3920,
    3884, 3847, 3810, 3771, 3732, 3694, 3657, 3618, 3580, 3544, 3508, 3474,
    3440, 3407, 3376, 3345, 3315, 3287, 3260, 3234, 3209, 3184, 3160, 3138,
    3117, 3097, 3078, 3060, 3042, 3026, 3010, 2995, 2980, 2965, 2951, 2937,
    2922, 2907, 2892, 2878, 2864, 2850, 2835, 2821, 2807, 2793, 2779, 2765,
    2752, 2739, 2725, 2711, 2697, 2683, 2670, 2657, 2643, 2629, 2615, 2601,
    2588, 2575, 2561, 2547, 2533, 2519, 2506, 2493, 2479, 2465, 2451, 2437,
    2424, 2410, 2396, 2382, 2368, 2354, 2340, 2327, 2313, 2299, 2285, 2272,
    2258, 2245, 2231, 2218, 2205, 2192, 2179, 2166, 2154, 2142, 2130, 2118,
    2106, 2094, 2083, 2071, 2060, 2049, 2038, 2028, 2017, 2006, 1996, 1985,
    1975, 1965, 1955, 1945, 1935, 1925, 1916, 1907, 1897, 1888, 1879, 1870,
    1861, 1852, 1843, 1835, 1826, 1818, 1810, 1801, 1793, 1785, 1777, 1769,
    1761, 1753, 1745, 1738, 1730, 1722, 1715, 1708, 1700, 1693, 1686, 1679,
    1672, 1665, 1658, 1651, 1645, 1638, 1631, 1625, 1618
};

/* 根据温度、气压、湿度和海拔估算空气密度，单位为 kg/m^3。 */
static float ballistics_physics_density(float pressure_pa,
                                        float temperature_c,
                                        float humidity_pct,
                                        float altitude_m)
{
    float temperature_k = temperature_c + 273.15f;
    float pressure = pressure_pa;
    float saturation_hpa;
    float vapor_pa;
    float dry_pa;

    if (temperature_k < 200.0f || temperature_k > 340.0f) {
        temperature_k = 288.15f;
    }
    if (pressure <= 1000.0f) {
        pressure = 101325.0f * powf(1.0f - (2.25577e-5f * altitude_m), 5.25588f);
    }

    humidity_pct = ballistics_math_clampf(humidity_pct, 0.0f, 100.0f);
    saturation_hpa = 6.1078f * powf(10.0f, (7.5f * temperature_c) / (237.3f + temperature_c));
    vapor_pa = saturation_hpa * 100.0f * (humidity_pct / 100.0f);
    vapor_pa = ballistics_math_clampf(vapor_pa, 0.0f, pressure * 0.2f);
    dry_pa = pressure - vapor_pa;
    return (dry_pa / (BALLISTICS_R_AIR * temperature_k)) +
           (vapor_pa / (461.495f * temperature_k));
}

/* 根据摄氏温度计算声速，异常温度回退到标准大气温度。 */
static float ballistics_physics_sound_speed(float temperature_c)
{
    float temperature_k = temperature_c + 273.15f;

    if (temperature_k < 200.0f || temperature_k > 340.0f) {
        temperature_k = 288.15f;
    }
    return BALLISTICS_SOUND_COEFFICIENT_MS * sqrtf(temperature_k);
}

/* 将紧凑阻力表插值为 Cd，输入 Mach 被限制到表的有效范围。 */
static float ballistics_physics_cd(const uint16_t *table, float mach)
{
    float table_position;
    float fraction;
    float left;
    float right;
    int32_t index;

    if (mach <= 0.0f) {
        return (float)table[0] * BALLISTICS_DRAG_CD_SCALE;
    }
    if (mach >= 5.0f) {
        return (float)table[BALLISTICS_DRAG_CD_COUNT - 1] * BALLISTICS_DRAG_CD_SCALE;
    }

    table_position = mach * BALLISTICS_DRAG_MACH_INV_STEP;
    index = (int32_t)table_position;
    fraction = table_position - (float)index;
    left = (float)table[index];
    right = (float)table[index + 1];
    return (left + (right - left) * fraction) * BALLISTICS_DRAG_CD_SCALE;
}

/* 非标准 G1/G7 模型沿用旧版本近似系数，避免本次模块化改变其既有行为。 */
static float ballistics_physics_legacy_shape(int32_t model)
{
    switch (model) {
    case BALLISTICS_MODEL_G7: return 0.5975f;
    case BALLISTICS_MODEL_G2: return 1.10f;
    case BALLISTICS_MODEL_G5: return 0.95f;
    case BALLISTICS_MODEL_G6: return 0.88f;
    case BALLISTICS_MODEL_G8: return 0.82f;
    case BALLISTICS_MODEL_GA: return 1.02f;
    case BALLISTICS_MODEL_GL: return 0.70f;
    case BALLISTICS_MODEL_G1:
    default: return 1.1275f;
    }
}

/* 计算当前相对气流速度对应的阻力加速度标量，单位为 m/s^2。 */
static float ballistics_physics_drag_acceleration(float speed_ms,
                                                   float bc,
                                                   int32_t model,
                                                   const ballistics_environment_t *environment)
{
    float bc_safe = ballistics_math_clampf(bc, 0.05f, 2.50f);
    float density_ratio = environment->density_kg_m3 / 1.225f;
    float speed = ballistics_math_absf(speed_ms);
    float mach = speed / ballistics_math_clampf(environment->sound_speed_ms, 250.0f, 380.0f);

    /* G1/G7 使用标准紧凑 Cd 表；常数由标准英制方程换算至 SI。 */
    if (model == BALLISTICS_MODEL_G1) {
        return density_ratio * ballistics_physics_cd(ballistics_g1_cd_q4, mach) *
               BALLISTICS_DRAG_SI * speed * speed / bc_safe;
    }
    if (model == BALLISTICS_MODEL_G7) {
        return density_ratio * ballistics_physics_cd(ballistics_g7_cd_q4, mach) *
               BALLISTICS_DRAG_SI * speed * speed / bc_safe;
    }

    /* 其余阻力模型保留原经验近似，兼容当前输入枚举。 */
    {
        float transonic = 1.0f + 0.22f * expf(-((mach - 1.05f) * (mach - 1.05f)) / 0.045f);
        return density_ratio * ballistics_physics_legacy_shape(model) * transonic *
               0.00034f * speed * speed / bc_safe;
    }
}

/* 将相对气流阻力和重力拆成三个方向的加速度。 */
static void ballistics_physics_acceleration(float vx,
                                            float vy,
                                            float vz,
                                            float bc,
                                            int32_t model,
                                            const ballistics_environment_t *environment,
                                            float head_wind_ms,
                                            float cross_wind_ms,
                                            float *out_ax,
                                            float *out_ay,
                                            float *out_az)
{
    float relative_vx = vx - head_wind_ms;
    float relative_vy = vy;
    float relative_vz = vz - cross_wind_ms;
    float relative_speed = sqrtf(relative_vx * relative_vx + relative_vy * relative_vy +
                                 relative_vz * relative_vz);
    float drag = ballistics_physics_drag_acceleration(relative_speed, bc, model, environment);
    float inverse_speed = relative_speed > 0.001f ? (1.0f / relative_speed) : 0.0f;

    *out_ax = -drag * relative_vx * inverse_speed;
    *out_ay = -BALLISTICS_GRAVITY_MS2 - drag * relative_vy * inverse_speed;
    *out_az = -drag * relative_vz * inverse_speed;
}

/*
 * 从枪口积分到给定前向距离，并在最后一步用线性插值落到精确距离。
 * 默认使用半隐式 Euler；桌面回归可用编译宏切换为中点 RK2，不改公共 ABI。
 */
static void ballistics_physics_trace(float range_m,
                                     float launch_angle_rad,
                                     float muzzle_velocity_ms,
                                     float bc,
                                     int32_t model,
                                     const ballistics_environment_t *environment,
                                     float head_wind_ms,
                                     float cross_wind_ms,
                                     float start_y_m,
                                     ballistics_trajectory_t *out_trajectory)
{
    float x = 0.0f;
    float y = start_y_m;
    float z = 0.0f;
    float initial_speed = ballistics_math_clampf(muzzle_velocity_ms, 30.0f, 1600.0f);
    float vx = initial_speed * cosf(launch_angle_rad);
    float vy = initial_speed * sinf(launch_angle_rad);
    float vz = 0.0f;
    float time_s = 0.0f;
    float last_x = 0.0f;
    /* 保持旧版首步插值基线，避免模块拆分改变历史计算语义。 */
    float last_y = 0.0f;
    float last_z = 0.0f;
    float last_vx = vx;
    float last_vy = vy;
    float last_vz = vz;

    if (range_m <= 0.0f) {
        out_trajectory->y_m = start_y_m;
        out_trajectory->z_m = 0.0f;
        out_trajectory->time_s = 0.0f;
        out_trajectory->velocity_ms = initial_speed;
        return;
    }

    while (x < range_m && time_s < BALLISTICS_TRAJECTORY_MAX_TIME_S && vx > 0.1f) {
        float ax;
        float ay;
        float az;

        last_x = x;
        last_y = y;
        last_z = z;
        last_vx = vx;
        last_vy = vy;
        last_vz = vz;
        ballistics_physics_acceleration(vx, vy, vz, bc, model, environment,
                                        head_wind_ms, cross_wind_ms, &ax, &ay, &az);

#if BALLISTICS_INTEGRATOR == BALLISTICS_INTEGRATOR_RK2_MIDPOINT
        {
            float mid_vx = vx + ax * (0.5f * BALLISTICS_DT_S);
            float mid_vy = vy + ay * (0.5f * BALLISTICS_DT_S);
            float mid_vz = vz + az * (0.5f * BALLISTICS_DT_S);
            float mid_ax;
            float mid_ay;
            float mid_az;

            ballistics_physics_acceleration(mid_vx, mid_vy, mid_vz, bc, model, environment,
                                            head_wind_ms, cross_wind_ms,
                                            &mid_ax, &mid_ay, &mid_az);
            vx += mid_ax * BALLISTICS_DT_S;
            vy += mid_ay * BALLISTICS_DT_S;
            vz += mid_az * BALLISTICS_DT_S;
            x += mid_vx * BALLISTICS_DT_S;
            y += mid_vy * BALLISTICS_DT_S;
            z += mid_vz * BALLISTICS_DT_S;
        }
#else
        /* 保持旧版半隐式 Euler 更新顺序，确保默认运行结果可回归。 */
        vx += ax * BALLISTICS_DT_S;
        vy += ay * BALLISTICS_DT_S;
        vz += az * BALLISTICS_DT_S;
        x += vx * BALLISTICS_DT_S;
        y += vy * BALLISTICS_DT_S;
        z += vz * BALLISTICS_DT_S;
#endif
        time_s += BALLISTICS_DT_S;
    }

    if (x > last_x) {
        float factor = ballistics_math_clampf((range_m - last_x) / (x - last_x), 0.0f, 1.0f);
        float interpolated_vx = last_vx + (vx - last_vx) * factor;
        float interpolated_vy = last_vy + (vy - last_vy) * factor;
        float interpolated_vz = last_vz + (vz - last_vz) * factor;

        out_trajectory->y_m = last_y + (y - last_y) * factor;
        out_trajectory->z_m = last_z + (z - last_z) * factor;
        out_trajectory->time_s = (time_s - BALLISTICS_DT_S) + BALLISTICS_DT_S * factor;
        out_trajectory->velocity_ms = sqrtf(interpolated_vx * interpolated_vx +
                                             interpolated_vy * interpolated_vy +
                                             interpolated_vz * interpolated_vz);
    } else {
        out_trajectory->y_m = y;
        out_trajectory->z_m = z;
        out_trajectory->time_s = time_s;
        out_trajectory->velocity_ms = sqrtf(vx * vx + vy * vy + vz * vz);
    }
}

/* 从公共输入生成一次解算共用的大气状态。 */
void ballistics_physics_make_environment(const ballistics_input_t *input,
                                         ballistics_environment_t *environment)
{
    environment->density_kg_m3 = ballistics_physics_density(input->pressure_pa,
                                                             input->temperature_c,
                                                             input->humidity_pct,
                                                             input->altitude_m);
    environment->sound_speed_ms = ballistics_physics_sound_speed(input->temperature_c);
}

/*
 * 返回弹道相对瞄准线的高度。
 * 斜距和视线角先转换为前向距离与目标高度，内部轨迹保持统一坐标定义。
 */
void ballistics_physics_height_above_sight_line(float slant_range_m,
                                                 float look_angle_rad,
                                                 float launch_angle_rad,
                                                 float muzzle_velocity_ms,
                                                 float bc,
                                                 int32_t model,
                                                 const ballistics_environment_t *environment,
                                                 float head_wind_ms,
                                                 float cross_wind_ms,
                                                 float sight_height_m,
                                                 ballistics_trajectory_t *trajectory,
                                                 float *height_above_sight_m)
{
    float forward_range_m = slant_range_m * cosf(look_angle_rad);
    float sight_y_m = slant_range_m * sinf(look_angle_rad);
    ballistics_trajectory_t local_trajectory;

    ballistics_physics_trace(forward_range_m, launch_angle_rad, muzzle_velocity_ms,
                             bc, model, environment, head_wind_ms, cross_wind_ms,
                             -sight_height_m, &local_trajectory);
    if (trajectory != NULL) {
        *trajectory = local_trajectory;
    }
    if (height_above_sight_m != NULL) {
        *height_above_sight_m = local_trajectory.y_m - sight_y_m;
    }
}

/*
 * 以二分法求归零发射角。若物理范围内未能形成异号区间，保留旧版重力近似回退，
 * 防止异常输入使公共 API 无结果返回。
 */
float ballistics_physics_solve_zero_angle(float zero_slant_range_m,
                                          float look_angle_rad,
                                          float muzzle_velocity_ms,
                                          float bc,
                                          int32_t model,
                                          const ballistics_environment_t *environment,
                                          float head_wind_ms,
                                          float cross_wind_ms,
                                          float sight_height_m)
{
    float low = look_angle_rad - 0.20f;
    float high = look_angle_rad + 0.20f;
    float low_height;
    float high_height;
    int32_t iteration;

    ballistics_physics_height_above_sight_line(zero_slant_range_m, look_angle_rad, low,
                                                muzzle_velocity_ms, bc, model, environment,
                                                head_wind_ms, cross_wind_ms, sight_height_m,
                                                NULL, &low_height);
    ballistics_physics_height_above_sight_line(zero_slant_range_m, look_angle_rad, high,
                                                muzzle_velocity_ms, bc, model, environment,
                                                head_wind_ms, cross_wind_ms, sight_height_m,
                                                NULL, &high_height);

    for (iteration = 0; iteration < 8 && low_height * high_height > 0.0f; ++iteration) {
        low -= 0.20f;
        high += 0.20f;
        ballistics_physics_height_above_sight_line(zero_slant_range_m, look_angle_rad, low,
                                                    muzzle_velocity_ms, bc, model, environment,
                                                    head_wind_ms, cross_wind_ms, sight_height_m,
                                                    NULL, &low_height);
        ballistics_physics_height_above_sight_line(zero_slant_range_m, look_angle_rad, high,
                                                    muzzle_velocity_ms, bc, model, environment,
                                                    head_wind_ms, cross_wind_ms, sight_height_m,
                                                    NULL, &high_height);
    }

    if (low_height * high_height > 0.0f) {
        float zero_forward_m = ballistics_math_clampf(zero_slant_range_m * cosf(look_angle_rad),
                                                       0.01f, zero_slant_range_m);
        float zero_time_s = zero_forward_m /
                            ballistics_math_clampf(muzzle_velocity_ms, 30.0f, 1600.0f);
        float gravity_hold = 0.5f * BALLISTICS_GRAVITY_MS2 * zero_time_s * zero_time_s /
                             zero_forward_m;
        return look_angle_rad + gravity_hold + sight_height_m / zero_forward_m;
    }

    for (iteration = 0; iteration < BALLISTICS_ZERO_ITERATIONS; ++iteration) {
        float middle = 0.5f * (low + high);
        float middle_height;

        ballistics_physics_height_above_sight_line(zero_slant_range_m, look_angle_rad, middle,
                                                    muzzle_velocity_ms, bc, model, environment,
                                                    head_wind_ms, cross_wind_ms, sight_height_m,
                                                    NULL, &middle_height);
        if (low_height * middle_height <= 0.0f) {
            high = middle;
            high_height = middle_height;
        } else {
            low = middle;
            low_height = middle_height;
        }
    }
    return 0.5f * (low + high);
}
