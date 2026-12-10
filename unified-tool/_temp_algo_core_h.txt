#ifndef I2_TOF_ALGO_CORE_H
#define I2_TOF_ALGO_CORE_H

#include <stdint.h>

#define I2_TOF_ALGO_VERSION "i2_tof_algo_core v8.86-noshell-maturelock"
#define I2_TOF_ALGO_SUMMARY "auto-trained 8D + cap-gates: w=[1, 0, 10, 16, 41, 33, 40, 10]"
#define I2_TOF_ALGO_ABI_VERSION 3
#define I2_TOF_ALGO_BUILD_STAMP __DATE__ " " __TIME__
#define I2_TOF_ALGO_PROFILE_ID "852"
#define I2_TOF_ALGO_VALIDATION_ID "pending"
#define I2_TOF_ALGO_TRACEABILITY "profile=852;validation=pending;registry=E:/tof/validation_results/algo_registry.jsonl"

#define I2_TOF_MAX_CANDIDATES 4
#define I2_TOF_TRACK_COUNT 8

typedef struct {
    int32_t reject_code;
    int32_t stage_id;
    int32_t wave_count;
    int32_t baseline;
    int32_t noise_min;
    int32_t noise_max;
    int32_t peak_index;
    int32_t peak_val;
    int32_t amplitude;
    int32_t front_x10;
    int32_t pulse_width; 
    int32_t uncal_dist_mm;
    int32_t cal_dist_mm;
    int32_t score;
    int32_t snr_x100;
    int32_t drift;
    int32_t early_stop_idx;
    int32_t quality_x1000;
    int32_t noise_med;
    int32_t noise_mad;
    int32_t noise_sigma_x100;
    int32_t signal_margin;
    int32_t adaptive_thr;
    int32_t z_like_x100;
    int32_t signal_gate;
    int32_t shape_gate;
    int32_t final_gate;
    int32_t reject_reason;
    int32_t saturation;
    int32_t peak_x10;
    int32_t cfd_x10;
    int32_t centroid_x10;
    int32_t pickoff_x10;
    int32_t candidate_count;
    int32_t selected_candidate;
    int32_t candidate_score;
    int32_t candidate_prominence;
    int32_t candidate_width_x100;
    int32_t multi_peak_ratio_x100;
    int32_t confidence_x100;
    int32_t pickoff_method;
    int32_t ncc_x10000;
    int32_t cand_idx[I2_TOF_MAX_CANDIDATES];
    int32_t cand_val[I2_TOF_MAX_CANDIDATES];
    int32_t cand_margin[I2_TOF_MAX_CANDIDATES];
    int32_t cand_z_x100[I2_TOF_MAX_CANDIDATES];
    int32_t cand_prominence[I2_TOF_MAX_CANDIDATES];
    int32_t cand_width_x100[I2_TOF_MAX_CANDIDATES];
    int32_t cand_score[I2_TOF_MAX_CANDIDATES];
    int32_t cand_margin_ratio_x100[I2_TOF_MAX_CANDIDATES];
    int32_t cand_pk_amp[I2_TOF_MAX_CANDIDATES];
} i2_tof_algo_out_t;

enum {
    I2_ACCUM_DECISION_CONTINUE = 0,
    I2_ACCUM_DECISION_ACCEPT = 1,
    I2_ACCUM_DECISION_REJECT = 2
};

typedef struct {
    int32_t initialized;
    int32_t seg_count;
    int32_t anchor_peak_idx;
    int32_t last_peak_idx;
    int32_t stable_count;
    int32_t best_score;
    int32_t last_score;
    int32_t last_multi_peak_ratio_x100;
    int32_t reject_reason;
    int32_t lock_count;
    int32_t lock_last_peak_idx;
    int32_t amp_track_peak_idx;
    int32_t amp_track_age;
    int32_t amp_track_hit_count;
    int32_t amp_track_tail_count;
    int32_t amp_track_first_margin;
    int32_t amp_track_last_margin;
    int32_t amp_track_first_peak_val;
    int32_t amp_track_last_peak_val;
    int32_t amp_track_positive_growth;
    int32_t amp_track_negative_growth;
    int32_t amp_track_last_delta;
    int32_t amp_track_delta_sum;
    int32_t amp_track_delta_diff_sum;
    int32_t amp_score_consistency;
    int32_t amp_score_trend;
    int32_t amp_score_dominance;
    int32_t amp_score_z;
    int32_t amp_track_score;
    int32_t pk_peak_idx[I2_TOF_TRACK_COUNT];
    int32_t pk_peak_min[I2_TOF_TRACK_COUNT];
    int32_t pk_peak_max[I2_TOF_TRACK_COUNT];
    int32_t pk_age[I2_TOF_TRACK_COUNT];
    int32_t pk_hit_count[I2_TOF_TRACK_COUNT];
    int32_t pk_tail_count[I2_TOF_TRACK_COUNT];
    int32_t pk_first_margin[I2_TOF_TRACK_COUNT];
    int32_t pk_last_margin[I2_TOF_TRACK_COUNT];
    int32_t pk_first_peak_val[I2_TOF_TRACK_COUNT];
    int32_t pk_last_peak_val[I2_TOF_TRACK_COUNT];
    int32_t pk_positive_growth[I2_TOF_TRACK_COUNT];
    int32_t pk_valid_hit_count[I2_TOF_TRACK_COUNT];
    int32_t pk_valid_tail_count[I2_TOF_TRACK_COUNT];
    int32_t pk_last_delta[I2_TOF_TRACK_COUNT];
    int32_t pk_delta_sum[I2_TOF_TRACK_COUNT];
    int32_t pk_delta_diff_sum[I2_TOF_TRACK_COUNT];
    int32_t pk_last_z_x100[I2_TOF_TRACK_COUNT];
    int32_t pk_last_width_x100[I2_TOF_TRACK_COUNT];
    int32_t pk_last_prominence[I2_TOF_TRACK_COUNT];
    int32_t pk_quality_sum[I2_TOF_TRACK_COUNT];
    int32_t pk_last_quality[I2_TOF_TRACK_COUNT];
    int32_t pk_last_horizontal_gap[I2_TOF_TRACK_COUNT];
    int32_t pk_score[I2_TOF_TRACK_COUNT];
    int32_t pk_best_slot;
    int32_t pk_second_slot;
    int32_t pk_best_score;
    int32_t pk_second_score;
    int32_t pk_score_gap;
    int32_t pk_score_ratio_x100;
} i2_tof_accum_monitor_t;

typedef struct {
    int32_t seg_idx;
    int32_t acc_total;
    int32_t decision;
    int32_t decision_reason;
    int32_t peak_idx;
    int32_t peak_val;
    int32_t front_x10;
    int32_t score;
    int32_t candidate_count;
    int32_t multi_peak_ratio_x100;
    int32_t drift_from_anchor;
    int32_t score_delta;
    int32_t stable_count;
    int32_t reject_code;
    int32_t amp_score_consistency;
    int32_t amp_score_trend;
    int32_t amp_score_dominance;
    int32_t amp_score_z;
    int32_t amp_track_score;
    int32_t pk_best_peak_idx;
    int32_t pk_best_score;
    int32_t pk_second_peak_idx;
    int32_t pk_second_score;
    int32_t pk_score_gap;
    int32_t pk_score_ratio_x100;
} i2_tof_accum_step_t;

#define I2_FILTER_NONE 0
#define I2_FILTER_FIRMWARE 1
#define I2_FILTER_FIR3 2
#define I2_FILTER_MATCHED 3

#define I2_TOF_ALGO_MAX_BINS 1600
#define I2_TOF_ALGO_SCRATCH_U16_COUNT I2_TOF_ALGO_MAX_BINS

/* S2 delay: MCU 通过 FPGA delay 寄存器跳过前 N 个 bin,
 * 避免调频时杂光导致频率选错; 同时跳过夹具峰区。
 * 算法距离计算时 front_x10/peak_x10 需补偿 N*10;
 * MCU 侧 I2_MEAS_SYNC_STAGE2_DELAY 应与此值保持一致。 */
#define I2_STAGE2_DELAY_BINS 8

void i2_tof_algo_run_with_scratch(const uint16_t *wav,
                                  uint16_t n_bins,
                                  uint16_t *scratch_u16,
                                  uint16_t scratch_u16_count,
                                  i2_tof_algo_out_t *out);
void i2_tof_algo_run(const uint16_t *wav, uint16_t n_bins, i2_tof_algo_out_t *out);
int32_t i2_tof_algo_post_accept_refine(const uint16_t *wav, uint16_t n_bins, i2_tof_algo_out_t *out);
void i2_tof_accum_monitor_reset(i2_tof_accum_monitor_t *mon);
void i2_tof_accum_monitor_update(i2_tof_accum_monitor_t *mon,
                                 const i2_tof_algo_out_t *cur,
                                 int32_t seg_idx,
                                 int32_t acc_total,
                                 i2_tof_accum_step_t *step);
int i2_tof_algo_out_size(void);
const char *i2_tof_algo_version(void);
const char *i2_tof_algo_summary(void);
const char *i2_tof_algo_build_stamp(void);
int32_t i2_tof_algo_abi_version(void);
const char *i2_tof_algo_profile_id(void);
const char *i2_tof_algo_validation_id(void);
const char *i2_tof_algo_traceability(void);
const char *i2_tof_algo_last_trace(void);
void i2_tof_algo_set_filter_mode(int32_t mode);
int32_t i2_tof_algo_get_filter_mode(void);
const char *i2_tof_algo_filter_mode_name(void);
void i2_tof_algo_set_runtime_context(int32_t stage_id, int32_t freq_raw);
int32_t i2_tof_algo_get_runtime_stage_id(void);
int32_t i2_tof_algo_get_runtime_freq_raw(void);
void i2_tof_algo_set_runtime_pulse_width(int32_t pulse_width);
int32_t i2_tof_algo_get_runtime_pulse_width(void);
int32_t i2_tof_algo_physical_align_front_mm(int32_t front_x10, int32_t stage_id);
int32_t i2_tof_algo_physical_align_peak_mm(int32_t peak_x10, int32_t stage_id);
int32_t i2_tof_algo_physical_align_mm(int32_t raw_x10, int32_t stage_id);
int32_t i2_tof_algo_apply_target_compensation_mm(const i2_tof_algo_out_t *out, int32_t base_mm, int32_t freq_raw);

#endif
