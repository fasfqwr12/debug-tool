#ifndef I2_WAVE_REPLAY_H
#define I2_WAVE_REPLAY_H

#include "i2_tof_algo_core.h"

#ifdef _WIN32
#define I2_API __declspec(dllexport)
#else
#define I2_API __attribute__((visibility("default")))
#endif

typedef i2_tof_algo_out_t i2_wave_out_t;

I2_API void i2_wave_replay_run(const uint16_t *wav, uint16_t n_bins, i2_wave_out_t *out);
I2_API int32_t i2_wave_replay_post_accept_refine(const uint16_t *wav, uint16_t n_bins, i2_wave_out_t *out);
I2_API int i2_wave_replay_out_size(void);
I2_API const char *i2_wave_replay_version(void);
I2_API const char *i2_wave_replay_summary(void);
I2_API const char *i2_wave_replay_build_stamp(void);
I2_API int32_t i2_wave_replay_abi_version(void);
I2_API const char *i2_wave_replay_profile_id(void);
I2_API const char *i2_wave_replay_validation_id(void);
I2_API const char *i2_wave_replay_traceability(void);
I2_API const char *i2_wave_replay_last_trace(void);
I2_API void i2_wave_replay_set_filter_mode(int32_t mode);
I2_API int32_t i2_wave_replay_get_filter_mode(void);
I2_API const char *i2_wave_replay_filter_mode_name(void);
I2_API void i2_wave_replay_set_runtime_context(int32_t stage_id, int32_t freq_raw);
I2_API int32_t i2_wave_replay_get_runtime_stage_id(void);
I2_API int32_t i2_wave_replay_get_runtime_freq_raw(void);
I2_API void i2_wave_replay_set_runtime_pulse_width(int32_t pulse_width);
I2_API int32_t i2_wave_replay_get_runtime_pulse_width(void);
I2_API void i2_wave_replay_accum_monitor_reset(i2_tof_accum_monitor_t *mon);
I2_API void i2_wave_replay_accum_monitor_update(i2_tof_accum_monitor_t *mon,
                                                const i2_wave_out_t *cur,
                                                int32_t seg_idx,
                                                int32_t acc_total,
                                                i2_tof_accum_step_t *step);
I2_API int i2_wave_replay_accum_monitor_size(void);
I2_API int i2_wave_replay_accum_step_size(void);

#endif
