#ifndef BALLISTICS_CORE_H
#define BALLISTICS_CORE_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(_WIN32) && defined(BALLISTICS_DLL_EXPORTS)
#define BALLISTICS_API __declspec(dllexport)
#else
#define BALLISTICS_API
#endif

/*
 * 公共 ABI 版本。v2 的结构体布局、枚举数值和导出函数必须保持稳定；新增字段
 * 只能追加在结构体尾部，并由 abi_size 判断旧调用方可提供的字段范围。
 */
#define BALLISTICS_ABI_VERSION 2

/*
 * 外部弹道板兼容层 ABI 版本。
 *
 * 它与本地物理核心 ABI 分离：ballistics_core_solve() 始终保持公开 G1/G7
 * 物理语义；兼容层只在调用方明确选择时，使用经过回归验证的小型残差表复现
 * 指定外部板的历史输出。这样训练结果不会静默改写基础物理模型。
 */
#define BALLISTICS_EXTERNAL_COMPAT_ABI_VERSION 1

/* 阻力模型编号；这些数值也是上位机配置和历史数据的一部分，禁止重新编号。 */
enum {
    BALLISTICS_MODEL_G1 = 1,
    BALLISTICS_MODEL_G2 = 2,
    BALLISTICS_MODEL_GA = 3,
    BALLISTICS_MODEL_G5 = 5,
    BALLISTICS_MODEL_G6 = 6,
    BALLISTICS_MODEL_G7 = 7,
    BALLISTICS_MODEL_G8 = 8,
    BALLISTICS_MODEL_GL = 9
};

/* 击发评估状态：WAIT 表示等待有效能量，OFF 表示未启用能量阈值。 */
enum {
    BALLISTICS_SHOT_WAIT = 0,
    BALLISTICS_SHOT_VALID = 1,
    BALLISTICS_SHOT_MARGINAL = 2,
    BALLISTICS_SHOT_NO_SHOT = 3,
    BALLISTICS_SHOT_OFF = 4
};

/* HUD 故障原因；PARAM 预留给产品层参数校验提示。 */
enum {
    BALLISTICS_HUD_FAULT_NONE = 0,
    BALLISTICS_HUD_FAULT_TOO_FAR = 1,
    BALLISTICS_HUD_FAULT_ZOOM_OUT = 2,
    BALLISTICS_HUD_FAULT_PARAM = 3
};

/* 准星显示位标志，可组合使用。 */
enum {
    BALLISTICS_RETICLE_SHOW_X = 1 << 0,
    BALLISTICS_RETICLE_SHOW_AIM = 1 << 1,
    BALLISTICS_RETICLE_CAN_SHOOT = 1 << 2
};

/*
 * 本地解算输入，ABI v2 固定字段顺序。
 *
 * 所有距离单位为 m，除 sight_height_mm、focal_mm、pixel_um 外；速度为 m/s；
 * 温度为摄氏度；气压为 Pa；湿度为百分比。angle_deg 向上为正；head_wind_ms
 * 为前向气流速度，cross_wind_ms 为横向气流速度，正方向必须由协议适配层统一。
 * 本结构不承载 UART/BLE 帧；外部弹道板协议由独立适配层负责。
 */
typedef struct {
    int32_t abi_size;                    /* 调用方实际传入的结构体字节数。 */
    float bc;                            /* 弹道系数 BC，无量纲，必须大于 0。 */
    float angle_deg;                     /* 目标视线倾角，向上为正，单位度。 */
    float muzzle_velocity_ms;            /* 初速，单位 m/s。 */
    float sight_height_mm;               /* 瞄具相对枪口高度，单位 mm。 */
    float zero_range_m;                  /* 水平归零距离，单位 m；非正数时回退目标距离。 */
    float altitude_m;                    /* 海拔，单位 m。 */
    float temperature_c;                 /* 环境温度，单位摄氏度。 */
    float humidity_pct;                  /* 相对湿度，范围 0..100，单位百分比。 */
    float pressure_pa;                   /* 气压，单位 Pa；非正时由海拔估算。 */
    float head_wind_ms;                  /* 前向风速，单位 m/s，正方向见协议适配层契约。 */
    float cross_wind_ms;                 /* 横向风速，单位 m/s，正方向见协议适配层契约。 */
    int32_t drag_model;                  /* 阻力模型，使用 BALLISTICS_MODEL_* 枚举。 */
    float range_m;                       /* 目标斜距，单位 m，必须大于 0。 */
    float focal_mm;                      /* 成像焦距，单位 mm；非正时像素偏移输出为 0。 */
    float pixel_um;                      /* 探测器像元尺寸，单位 um；非正时像素偏移输出为 0。 */
    int32_t detector_w;                  /* 探测器宽度，单位像素，保留给显示适配。 */
    int32_t detector_h;                  /* 探测器高度，单位像素，保留给显示适配。 */
    int32_t display_w;                   /* 显示宽度，单位像素，保留给显示适配。 */
    int32_t display_h;                   /* 显示高度，单位像素，保留给显示适配。 */
    float bullet_weight_g;               /* 弹头质量，单位 g，用于末端能量。 */
    float min_energy_j;                  /* 最低击发能量阈值，单位 J；非正时关闭阈值。 */
    float zoom_x;                        /* 当前倍率，非正时按 10 倍处理。 */
    float target_width_m;                /* 目标真实宽度，单位 m；用于角宽显示。 */
    float reticle_min_range_m;           /* 准星允许最小距离，单位 m。 */
    float reticle_max_range_m;           /* 准星允许最大距离，单位 m。 */
    float reticle_mil_per_row_at_10x;    /* 10 倍下每个准星行对应的 mil。 */
    int32_t reticle_rows;                /* 准星可用行数。 */
    int32_t reticle_max_wind_cols;       /* 横向风偏最大列数。 */
} ballistics_input_t;

/*
 * 本地解算输出，ABI v2 固定字段顺序。
 *
 * vertical_correction_m、windage_correction_m、elevation_mil 和 windage_mil
 * 均是“瞄准修正”而不是“弹着点偏移”。内部坐标 X 前向、Y 向上、Z 横向；因此
 * drop_m / wind_drift_m 是轨迹位置，而 correction 字段是用于瞄准的反向量。
 * 外部弹道板若返回落点偏移，必须在协议适配层换算后才可与这些字段比较。
 */
typedef struct {
    int32_t abi_size;                    /* 调用方可接收的结构体字节数。 */
    int32_t result_flag;                 /* 1 成功，2 参数或 ABI 无效。 */
    float range_m;                       /* 输入目标斜距回显，单位 m。 */
    float effective_range_m;             /* 前向投影距离，单位 m。 */
    float time_s;                        /* 飞行时间，单位 s。 */
    float final_velocity_ms;             /* 目标处速度，单位 m/s。 */
    float density_kg_m3;                 /* 解算使用的空气密度，单位 kg/m^3。 */
    float drop_m;                        /* 目标处轨迹 Y 坐标，向上为正，单位 m。 */
    float zero_drop_m;                   /* 归零距离处轨迹 Y 坐标，单位 m。 */
    float vertical_correction_m;         /* 纵向瞄准修正，单位 m。 */
    float wind_drift_m;                  /* 目标处轨迹 Z 坐标，单位 m。 */
    float windage_correction_m;          /* 横向瞄准修正，单位 m。 */
    float elevation_mil;                 /* 纵向瞄准修正，单位 mil。 */
    float windage_mil;                   /* 横向瞄准修正，单位 mil。 */
    float elevation_moa;                 /* 纵向瞄准修正，单位 MOA。 */
    float windage_moa;                   /* 横向瞄准修正，单位 MOA。 */
    float x_offset_px_f;                 /* 横向显示偏移，单位像素，可带小数。 */
    float y_offset_px_f;                 /* 纵向显示偏移，单位像素，可带小数。 */
    int32_t h_offset_mm;                 /* 横向瞄准修正，单位 mm，四舍五入。 */
    int32_t v_offset_mm;                 /* 纵向瞄准修正，单位 mm，四舍五入。 */
    int32_t x_offset_px;                 /* 横向显示偏移，单位像素，四舍五入。 */
    int32_t y_offset_px;                 /* 纵向显示偏移，单位像素，四舍五入。 */
    float energy_j;                      /* 目标处动能，单位 J。 */
    float min_energy_j;                  /* 生效的最低动能阈值，单位 J。 */
    float shot_margin_pct;               /* 高于最低动能的余量，单位百分比。 */
    float target_angular_mil;            /* 目标角宽，单位 mil。 */
    float reticle_raw_row;               /* 未夹紧的准星行号。 */
    float reticle_x_pct;                 /* 准星横向显示坐标，单位百分比。 */
    float reticle_y_pct;                 /* 准星纵向显示坐标，单位百分比。 */
    int32_t shot_status;                 /* 使用 BALLISTICS_SHOT_* 枚举。 */
    int32_t hud_fault;                   /* 使用 BALLISTICS_HUD_FAULT_* 枚举。 */
    int32_t reticle_row;                 /* 已夹紧的准星行号。 */
    int32_t reticle_col;                 /* 已夹紧的准星列号。 */
    int32_t reticle_side;                /* 横向方向：负、零、正分别为 -1、0、1。 */
    int32_t show_x;                      /* 非零时显示禁止击发标记。 */
    int32_t show_aim_dot;                /* 非零时显示瞄准点。 */
    int32_t can_shoot;                   /* 非零时允许击发。 */
    int32_t reticle_flags;               /* BALLISTICS_RETICLE_* 位组合。 */
} ballistics_output_t;

/* 外部板兼容层返回码；基础解算成功不代表兼容表一定覆盖当前条件。 */
enum {
    BALLISTICS_EXTERNAL_COMPAT_OK = 1,
    BALLISTICS_EXTERNAL_COMPAT_INVALID = 2,
    BALLISTICS_EXTERNAL_COMPAT_PROFILE_UNAVAILABLE = 3,
    BALLISTICS_EXTERNAL_COMPAT_COVERAGE_UNAVAILABLE = 4
};

/* 兼容层状态标志；调用方应记录它而不是把外推结果误当成已验证结果。 */
enum {
    BALLISTICS_EXTERNAL_COMPAT_FLAG_NONE = 0,
    BALLISTICS_EXTERNAL_COMPAT_FLAG_MODEL_UNCOVERED = 1 << 0,
    BALLISTICS_EXTERNAL_COMPAT_FLAG_RANGE_UNCOVERED = 1 << 1
};

/*
 * 外部弹道板兼容层状态。
 *
 * residual_h_mm / residual_v_mm 是实际叠加到本地 C "瞄准修正"上的残差，
 * 单位 mm；不是外板原始落点偏移。abi_size 允许以后只在结构末尾追加字段。
 */
typedef struct {
    int32_t abi_size;                    /* 调用方可接收的结构体字节数。 */
    int32_t result_flag;                 /* 使用 BALLISTICS_EXTERNAL_COMPAT_* 返回码。 */
    int32_t profile_version;             /* 已激活兼容表的版本；0 表示未配置。 */
    uint32_t profile_crc32;              /* 已激活兼容表内容 CRC32。 */
    int32_t drag_model;                  /* 本次查表使用的 BALLISTICS_MODEL_*。 */
    int32_t point_count;                 /* 当前模型残差表的有效点数。 */
    int32_t flags;                       /* BALLISTICS_EXTERNAL_COMPAT_FLAG_* 位组合。 */
    float residual_h_mm;                 /* 横向瞄准修正残差，单位 mm。 */
    float residual_v_mm;                 /* 纵向瞄准修正残差，单位 mm。 */
} ballistics_external_compat_info_t;

/* 获取本地 C 核心版本；不会返回外部弹道板或 N32 固件版本。 */
BALLISTICS_API const char *ballistics_core_version(void);
/* 执行一次本地解算；返回 1 成功，返回 2 表示参数或 ABI 不兼容。 */
BALLISTICS_API int32_t ballistics_core_solve(const ballistics_input_t *input,
                                             ballistics_output_t *output);

/* 返回当前激活的外部板兼容表标识；未同步训练表时返回稳定的 disabled 标识。 */
BALLISTICS_API const char *ballistics_external_compat_profile_id(void);
/*
 * 明确执行“本地 C + 外部板兼容表”解算。
 *
 * 该入口永远不会改写 ballistics_core_solve() 的物理输出。若表未配置、模型或
 * 射程未覆盖，output 保留本地 C 解算结果，返回相应状态码并在 info 中说明原因。
 */
BALLISTICS_API int32_t ballistics_external_compat_solve(
    const ballistics_input_t *input,
    ballistics_output_t *output,
    ballistics_external_compat_info_t *info);

#ifdef __cplusplus
}
#endif

#endif /* BALLISTICS_CORE_H */
