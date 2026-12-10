#ifndef BALLISTICS_INTERNAL_H
#define BALLISTICS_INTERNAL_H

/*
 * 弹道核心私有契约。
 *
 * 本头文件只允许弹道组件内部的 C 文件包含。公共调用方只能包含
 * ballistics_core.h，从而避免桌面绑定、协议层或 MCU 工程依赖私有实现。
 */
#include "ballistics_core.h"

/* 解算时间步长，桌面 A/B 回归可通过编译宏覆盖；正式默认值保持 1 ms。 */
#ifndef BALLISTICS_DT_S
#define BALLISTICS_DT_S 0.001f
#endif

/* 积分器枚举只影响私有物理层，不属于对外 ABI。 */
#define BALLISTICS_INTEGRATOR_SEMI_IMPLICIT_EULER 0
#define BALLISTICS_INTEGRATOR_RK2_MIDPOINT 1
#ifndef BALLISTICS_INTEGRATOR
#define BALLISTICS_INTEGRATOR BALLISTICS_INTEGRATOR_SEMI_IMPLICIT_EULER
#endif
#if (BALLISTICS_INTEGRATOR != BALLISTICS_INTEGRATOR_SEMI_IMPLICIT_EULER) \
 && (BALLISTICS_INTEGRATOR != BALLISTICS_INTEGRATOR_RK2_MIDPOINT)
#error "Unsupported BALLISTICS_INTEGRATOR"
#endif

#define BALLISTICS_GRAVITY_MS2 9.80665f
#define BALLISTICS_R_AIR 287.05f
#define BALLISTICS_TRAJECTORY_MAX_TIME_S 20.0f
#define BALLISTICS_ZERO_ITERATIONS 28
#define BALLISTICS_SOUND_COEFFICIENT_MS 20.0467f

/* 大气状态由物理层一次生成，后续零位和目标解算共用，避免语义漂移。 */
typedef struct {
    float density_kg_m3;       /* 空气密度，单位 kg/m^3。 */
    float sound_speed_ms;      /* 当前温度下声速，单位 m/s。 */
} ballistics_environment_t;

/* 单次轨迹采样结果，坐标采用 X 前向、Y 向上、Z 横向的内部约定。 */
typedef struct {
    float y_m;                 /* 命中横向距离处的 Y 坐标，单位 m。 */
    float z_m;                 /* 命中横向距离处的 Z 坐标，单位 m。 */
    float time_s;              /* 飞行时间，单位 s。 */
    float velocity_ms;         /* 插值后的弹丸速度，单位 m/s。 */
} ballistics_trajectory_t;

/* 数学工具模块：无平台依赖，供物理层、策略层和公共编排层复用。 */
float ballistics_math_clampf(float value, float lower, float upper);
float ballistics_math_absf(float value);
int32_t ballistics_math_round_i32(float value);
float ballistics_math_deg_to_rad(float degree);

/* 物理模块：只处理大气、阻力、轨迹和归零，不处理显示或通信。 */
void ballistics_physics_make_environment(const ballistics_input_t *input,
                                         ballistics_environment_t *environment);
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
                                                 float *height_above_sight_m);
float ballistics_physics_solve_zero_angle(float zero_slant_range_m,
                                          float look_angle_rad,
                                          float muzzle_velocity_ms,
                                          float bc,
                                          int32_t model,
                                          const ballistics_environment_t *environment,
                                          float head_wind_ms,
                                          float cross_wind_ms,
                                          float sight_height_m);

/* 策略模块：把已完成的弹道结果映射为产品层 HUD，不反向参与物理解算。 */
void ballistics_policy_apply_hud(const ballistics_input_t *input,
                                 ballistics_output_t *output,
                                 float energy_j,
                                 float elevation_mil,
                                 float windage_mil);

/*
 * 外部板兼容表私有数据契约。
 *
 * 表项统一采用整数 mm，避免在 MCU 上引入训练框架、动态内存或文件 I/O；距离点
 * 按升序排列，兼容层只允许在已验证端点之间做分段线性插值。
 */
typedef struct {
    int32_t range_m;                     /* 残差锚点距离，单位 m。 */
    int32_t residual_h_mm;               /* 横向瞄准修正残差，单位 mm。 */
    int32_t residual_v_mm;               /* 纵向瞄准修正残差，单位 mm。 */
} ballistics_external_compat_point_t;

typedef struct {
    const char *profile_id;              /* 训练导出包的稳定标识。 */
    int32_t profile_version;             /* 训练/导出版本，0 表示未启用。 */
    uint32_t profile_crc32;              /* 生成器计算的表内容 CRC32。 */
    int32_t enabled;                     /* 非零时允许兼容入口使用该表。 */
    const ballistics_external_compat_point_t *g1_points;
    int32_t g1_point_count;
    const ballistics_external_compat_point_t *g7_points;
    int32_t g7_point_count;
} ballistics_external_compat_profile_t;

/* 由受控同步生成的 profile.c 定义；默认 profile 处于 disabled 状态。 */
extern const ballistics_external_compat_profile_t g_ballistics_external_compat_profile;

#endif /* BALLISTICS_INTERNAL_H */
