#include "i2_wave_replay.h"

/*
 * DLL wrapper only.
 *
 * The actual ToF algorithm lives in i2_tof_algo_core.c so the desktop DLL and
 * firmware can compile the same algorithm source. Keep these exported names
 * stable for Python/ctypes and the existing UI/debug database path.
 */

I2_API void i2_wave_replay_run(const uint16_t *wav, uint16_t n_bins, i2_wave_out_t *out)
{
    static uint16_t s_dll_scratch[I2_TOF_ALGO_SCRATCH_U16_COUNT];
    i2_tof_algo_run_with_scratch(wav,
                                 n_bins,
                                 s_dll_scratch,
                                 (uint16_t)I2_TOF_ALGO_SCRATCH_U16_COUNT,
                                 out);
}

I2_API int32_t i2_wave_replay_post_accept_refine(const uint16_t *wav, uint16_t n_bins, i2_wave_out_t *out)
{
    return i2_tof_algo_post_accept_refine(wav, n_bins, out);
}

I2_API int i2_wave_replay_out_size(void)
{
    return i2_tof_algo_out_size();
}

I2_API const char *i2_wave_replay_version(void)
{
    return "i2_wave_replay.dll wrapper -> " I2_TOF_ALGO_VERSION;
}

I2_API const char *i2_wave_replay_summary(void)
{
    return i2_tof_algo_summary();
}

I2_API const char *i2_wave_replay_build_stamp(void)
{
    return i2_tof_algo_build_stamp();
}

I2_API int32_t i2_wave_replay_abi_version(void)
{
    return i2_tof_algo_abi_version();
}

I2_API const char *i2_wave_replay_profile_id(void)
{
    return i2_tof_algo_profile_id();
}

I2_API const char *i2_wave_replay_validation_id(void)
{
    return i2_tof_algo_validation_id();
}

I2_API const char *i2_wave_replay_traceability(void)
{
    return i2_tof_algo_traceability();
}

I2_API const char *i2_wave_replay_last_trace(void)
{
    return i2_tof_algo_last_trace();
}

I2_API void i2_wave_replay_set_filter_mode(int32_t mode)
{
    i2_tof_algo_set_filter_mode(mode);
}

I2_API int32_t i2_wave_replay_get_filter_mode(void)
{
    return i2_tof_algo_get_filter_mode();
}

I2_API const char *i2_wave_replay_filter_mode_name(void)
{
    return i2_tof_algo_filter_mode_name();
}

I2_API void i2_wave_replay_set_runtime_context(int32_t stage_id, int32_t freq_raw)
{
    i2_tof_algo_set_runtime_context(stage_id, freq_raw);
}

I2_API int32_t i2_wave_replay_get_runtime_stage_id(void)
{
    return i2_tof_algo_get_runtime_stage_id();
}

I2_API int32_t i2_wave_replay_get_runtime_freq_raw(void)
{
    return i2_tof_algo_get_runtime_freq_raw();
}

I2_API void i2_wave_replay_set_runtime_pulse_width(int32_t pulse_width)
{
    i2_tof_algo_set_runtime_pulse_width(pulse_width);
}

I2_API int32_t i2_wave_replay_get_runtime_pulse_width(void)
{
    return i2_tof_algo_get_runtime_pulse_width();
}

I2_API void i2_wave_replay_accum_monitor_reset(i2_tof_accum_monitor_t *mon)
{
    i2_tof_accum_monitor_reset(mon);
}

I2_API void i2_wave_replay_accum_monitor_update(i2_tof_accum_monitor_t *mon,
                                                const i2_wave_out_t *cur,
                                                int32_t seg_idx,
                                                int32_t acc_total,
                                                i2_tof_accum_step_t *step)
{
    i2_tof_accum_monitor_update(mon, cur, seg_idx, acc_total, step);
}

I2_API int i2_wave_replay_accum_monitor_size(void)
{
    return (int)sizeof(i2_tof_accum_monitor_t);
}

I2_API int i2_wave_replay_accum_step_size(void)
{
    return (int)sizeof(i2_tof_accum_step_t);
}
