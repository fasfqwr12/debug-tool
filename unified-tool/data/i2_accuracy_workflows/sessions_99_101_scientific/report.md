# i2 Accuracy Workflow Report

- db: `E:\phase1\debug_toll\unified-tool\data\i2_debug.db`
- data_dir: `E:\phase1\debug_toll\unified-tool\data`
- sessions: `99,101`
- target: ±300.0 mm
- workflow: DLL replay shared C core -> feature analysis -> grouped residual fitting -> validation

## Session Summary
- #99 J5A10-F-1200M-_CC3B0059_0xF11B_slipway_0mm-38m_step1m: snap=1540 truth=1520 range=0.0..38000.0 stage=1,2 target=80,90
- #101 J5A10-F-1200M_NOID_NOCRC_slipway_38m-0mm_step1m: snap=195 truth=190 range=0.0..38000.0 stage=3,1 target=10

## Best Runtime Model
- baseline/group: `firmware` / `stage_base_distance`; used=1640 train=1313 test=327
- all: n=1640 mae=102.157 p95=321.283 max=917.558 <=300=93.72%
- test: n=327 mae=98.246 p95=314.239 max=724.363 <=300=94.19%
- best candidate: `stage_ridge_all` 按阶段全特征ridge test=n=327 mae=98.246 p95=314.239 max=724.363 <=300=94.19%
- target p95 verdict: FAIL
- target strict verdict: FAIL

## Scientific Workflow
- `tof_principle`: distance = c * delta_t / 2; base_mm = offset[group] + slope[group] * raw_time_point
- `waveform_replay`: Replay raw waveforms through the same algorithm path and extract runtime variables.
- `variable_analysis`: Analyze residuals before selecting a compensation model.
- `model_selection`: Compare model families from simple to firmware-usable nonlinear forms.
- `strict_validation`: PASS only when validation max_abs <= target_mm

## Theory Variable Map
- stage: `stage` -> runtime group
- TX frequency: `freq_raw / freq_k` -> group + feature
- accumulation: `add_num_wave / acc_100` -> feature
- raw time point: `raw_point, front_x10, peak_index` -> base formula candidate
- base distance: `base_mm` -> base layer
- truth: `true_mm` -> supervision
- width: `pulse_width / width_100` -> range-walk feature
- amplitude: `peak_val / peak_val_k` -> range-walk feature
- signal: `signal_margin / signal_k` -> range-walk feature
- noise: `noise_max / noise_k` -> range-walk feature
- front-to-peak gap: `front_peak_gap_100` -> waveform-shape feature
- APD/LD voltage: `apd_vol, ld_vol` -> stage/electrical feature
- reflectance/target: `reflectance` -> analysis label only

## Base Formula Decision
- baseline: `firmware`
- applied: `False`
- formula: `base_mm = current algorithm/firmware baseline`
- conclusion: point-linear base is not proven; keep current baseline or fix raw_time_point extraction before firmware export

## TX Frequency Evidence
- conclusion: TX frequency must be modeled; freq_k is strongly correlated with residual in at least one stage/group
- by_group / S1 / 30-40m: freq_k corr=0.99074 abs=0.99074 n=318
- by_group / S1 / 20-30m: freq_k corr=0.9862 abs=0.9862 n=395
- by_group / S2 / 20-30m: freq_k corr=-0.82972 abs=0.82972 n=5
- by_group / S2 / 10-20m: freq_k corr=-0.77236 abs=0.77236 n=9
- by_group / S1 / 10-20m: freq_k corr=0.75951 abs=0.75951 n=422
- by_stage / S3: freq_k corr=-0.75525 abs=0.75525 n=130
- by_stage / S1: freq_k corr=0.72747 abs=0.72747 n=1368
- by_stage / S2: freq_k corr=-0.7195 abs=0.7195 n=142

## Strict Validation
- test: pass=308 fail=19 strict=FAIL metrics=n=327 mae=98.246 p95=314.239 max=724.363 <=300=94.19%
- all: pass=1537 fail=103 strict=FAIL metrics=n=1640 mae=102.157 p95=321.283 max=917.558 <=300=93.72%

## Model Family Evidence
- `stage_ridge_all` 按阶段全特征ridge: features=16 grouped=True test=n=327 mae=98.246 p95=314.239 max=724.363 <=300=94.19%
- `stage_ridge_selected` 按阶段筛选ridge: features=9 grouped=True test=n=327 mae=98.49 p95=300.678 max=738.793 <=300=94.8%
- `poly2_selected` 筛选+二次交叉: features=14 grouped=False test=n=327 mae=318.17 p95=813.296 max=11206.797 <=300=59.94%
- `ridge_all` 全特征ridge: features=16 grouped=False test=n=327 mae=505.522 p95=1023.943 max=12293.385 <=300=34.56%
- `linear_all` 全特征线性: features=16 grouped=False test=n=327 mae=507.107 p95=1011.895 max=12289.851 <=300=35.78%
- `ridge_selected` 相关性筛选ridge: features=9 grouped=False test=n=327 mae=526.233 p95=1199.606 max=11524.138 <=300=34.25%

## Next Model Plan
- Validate raw_time_point candidates per stage+TX-frequency before exporting base_mm = offset + slope*point.
- Add Spearman/monotonicity and binned residual plots for freq, distance, signal, width, and front_peak_gap.
- Compare piecewise stage+freq+distance models against stage_base_distance.
- Add firmware-usable LUT candidates by stage+freq+signal/width when residual curves are nonlinear.
- Treat tree/GBDT only as a rule-discovery pass, then convert useful splits into tables or piecewise formula.
- Do not declare firmware-ready until validation max_abs <= target and every failed waveform is explained.

## Runtime Ranking
1. `firmware` / `stage_base_distance` test=n=327 mae=98.246 p95=314.239 max=724.363 <=300=94.19% all=n=1640 mae=102.157 p95=321.283 max=917.558 <=300=93.72%
2. `stage_point_linear` / `stage_base_distance` test=n=327 mae=98.246 p95=314.239 max=724.363 <=300=94.19% all=n=1640 mae=102.157 p95=321.283 max=917.558 <=300=93.72%
3. `point_linear` / `stage_base_distance` test=n=327 mae=98.246 p95=314.239 max=724.363 <=300=94.19% all=n=1640 mae=102.157 p95=321.283 max=917.558 <=300=93.72%
4. `firmware` / `stage_freq_base_distance` test=n=328 mae=96.575 p95=317.618 max=738.305 <=300=93.6% all=n=1640 mae=89.128 p95=285.804 max=840.25 <=300=95.49%
5. `stage_point_linear` / `stage_freq_base_distance` test=n=328 mae=96.575 p95=317.618 max=738.305 <=300=93.6% all=n=1640 mae=89.128 p95=285.804 max=840.25 <=300=95.49%
6. `point_linear` / `stage_freq_base_distance` test=n=328 mae=96.575 p95=317.618 max=738.305 <=300=93.6% all=n=1640 mae=89.128 p95=285.804 max=840.25 <=300=95.49%
7. `firmware` / `stage_freq` test=n=328 mae=166.979 p95=705.772 max=991.356 <=300=83.54% all=n=1640 mae=147.185 p95=616.516 max=991.356 <=300=86.95%
8. `firmware` / `stage_freq_signal` test=n=328 mae=166.979 p95=705.772 max=991.356 <=300=83.54% all=n=1640 mae=147.185 p95=616.516 max=991.356 <=300=86.95%
9. `stage_point_linear` / `stage_freq` test=n=328 mae=166.979 p95=705.772 max=991.356 <=300=83.54% all=n=1640 mae=147.185 p95=616.516 max=991.356 <=300=86.95%
10. `stage_point_linear` / `stage_freq_signal` test=n=328 mae=166.979 p95=705.772 max=991.356 <=300=83.54% all=n=1640 mae=147.185 p95=616.516 max=991.356 <=300=86.95%
11. `point_linear` / `stage_freq` test=n=328 mae=166.979 p95=705.772 max=991.356 <=300=83.54% all=n=1640 mae=147.185 p95=616.516 max=991.356 <=300=86.95%
12. `point_linear` / `stage_freq_signal` test=n=328 mae=166.979 p95=705.772 max=991.356 <=300=83.54% all=n=1640 mae=147.185 p95=616.516 max=991.356 <=300=86.95%
13. `firmware` / `stage` test=n=328 mae=198.301 p95=814.604 max=1156.515 <=300=83.54% all=n=1640 mae=193.908 p95=666.195 max=1266.498 <=300=82.07%
14. `firmware` / `stage_signal` test=n=328 mae=198.301 p95=814.604 max=1156.515 <=300=83.54% all=n=1640 mae=193.908 p95=666.195 max=1266.498 <=300=82.07%
15. `stage_point_linear` / `stage` test=n=328 mae=198.301 p95=814.604 max=1156.515 <=300=83.54% all=n=1640 mae=193.908 p95=666.195 max=1266.498 <=300=82.07%
16. `stage_point_linear` / `stage_signal` test=n=328 mae=198.301 p95=814.604 max=1156.515 <=300=83.54% all=n=1640 mae=193.908 p95=666.195 max=1266.498 <=300=82.07%
17. `point_linear` / `stage` test=n=328 mae=198.301 p95=814.604 max=1156.515 <=300=83.54% all=n=1640 mae=193.908 p95=666.195 max=1266.498 <=300=82.07%
18. `point_linear` / `stage_signal` test=n=328 mae=198.301 p95=814.604 max=1156.515 <=300=83.54% all=n=1640 mae=193.908 p95=666.195 max=1266.498 <=300=82.07%
19. `firmware` / `stage_acc` test=n=328 mae=220.141 p95=752.414 max=5011.772 <=300=79.57% all=n=1640 mae=213.187 p95=709.823 max=9520.907 <=300=80.24%
20. `stage_point_linear` / `stage_acc` test=n=328 mae=220.141 p95=752.414 max=5011.772 <=300=79.57% all=n=1640 mae=213.187 p95=709.823 max=9520.907 <=300=80.24%

## Diagnostic Ranking
1. `firmware` / `stage_distance` test=n=326 mae=96.004 p95=272.842 max=687.072 <=300=95.71% all=n=1640 mae=101.851 p95=324.344 max=754.858 <=300=94.15%
2. `stage_point_linear` / `stage_distance` test=n=326 mae=96.004 p95=272.842 max=687.072 <=300=95.71% all=n=1640 mae=101.851 p95=324.344 max=754.858 <=300=94.15%
3. `point_linear` / `stage_distance` test=n=326 mae=96.004 p95=272.842 max=687.072 <=300=95.71% all=n=1640 mae=101.851 p95=324.344 max=754.858 <=300=94.15%
4. `firmware` / `stage_target` test=n=328 mae=123.617 p95=317.804 max=5407.725 <=300=93.29% all=n=1640 mae=108.46 p95=307.912 max=5407.725 <=300=94.21%
5. `stage_point_linear` / `stage_target` test=n=328 mae=123.617 p95=317.804 max=5407.725 <=300=93.29% all=n=1640 mae=108.46 p95=307.912 max=5407.725 <=300=94.21%
6. `point_linear` / `stage_target` test=n=328 mae=123.617 p95=317.804 max=5407.725 <=300=93.29% all=n=1640 mae=108.46 p95=307.912 max=5407.725 <=300=94.21%
7. `firmware` / `target` test=n=328 mae=123.68 p95=361.226 max=979.052 <=300=90.55% all=n=1640 mae=125.031 p95=360.349 max=979.052 <=300=90.24%
8. `stage_point_linear` / `target` test=n=328 mae=123.68 p95=361.226 max=979.052 <=300=90.55% all=n=1640 mae=125.031 p95=360.349 max=979.052 <=300=90.24%
9. `point_linear` / `target` test=n=328 mae=123.68 p95=361.226 max=979.052 <=300=90.55% all=n=1640 mae=125.031 p95=360.349 max=979.052 <=300=90.24%
10. `firmware` / `target_point` test=n=292 mae=498.152 p95=1075.441 max=3091.345 <=300=34.25% all=n=1640 mae=522.321 p95=1146.493 max=9588.7 <=300=33.78%
11. `stage_point_linear` / `target_point` test=n=292 mae=498.152 p95=1075.441 max=3091.345 <=300=34.25% all=n=1640 mae=522.321 p95=1146.493 max=9588.7 <=300=33.78%
12. `point_linear` / `target_point` test=n=292 mae=498.152 p95=1075.441 max=3091.345 <=300=34.25% all=n=1640 mae=522.321 p95=1146.493 max=9588.7 <=300=33.78%
13. `firmware` / `stage_target_point` test=n=290 mae=490.265 p95=1081.835 max=2971.128 <=300=33.45% all=n=1640 mae=521.681 p95=1136.446 max=9594.475 <=300=33.66%
14. `stage_point_linear` / `stage_target_point` test=n=290 mae=490.265 p95=1081.835 max=2971.128 <=300=33.45% all=n=1640 mae=521.681 p95=1136.446 max=9594.475 <=300=33.66%
15. `point_linear` / `stage_target_point` test=n=290 mae=490.265 p95=1081.835 max=2971.128 <=300=33.45% all=n=1640 mae=521.681 p95=1136.446 max=9594.475 <=300=33.66%

## Correlation
- S1 n=1368: freq_k=0.72747, acc_100=-0.49355, noise_k=-0.49238, peak_val_k=-0.48118, signal_k=-0.47567, z_10=-0.3797
- S2 n=142: base_m=0.84844, freq_k=-0.7195, noise_k=0.39215, apd_100=0.3077, signal_k=-0.1655, width_100=0.10428
- S3 n=130: peak_bin_100=0.78379, raw_point_100=0.76143, front_bin_100=0.76143, base_m=0.76033, freq_k=-0.75525, z_10=-0.73405

## Worst Fitted Records
- id=523 S2.0 80靶 80靶 / 16.500m true=16500.0 fit=15582.442 err=-917.558 freq=5966.0 sig=7.0 apd=54.0 ld=None
- id=1874 S1.0 10靶 10靶 / 6m true=6000.0 fit=6737.663 err=737.663 freq=2125.0 sig=8.0 apd=84.0 ld=None
- id=1890 S1.0 10靶 10靶 / 3m true=3000.0 fit=3724.363 err=724.363 freq=4000.0 sig=2.0 apd=84.0 ld=None
- id=1886 S1.0 10靶 10靶 / 3m true=3000.0 fit=3712.202 err=712.202 freq=4000.0 sig=3.0 apd=84.0 ld=None
- id=1876 S1.0 10靶 10靶 / 5m true=5000.0 fit=5690.973 err=690.973 freq=3000.0 sig=10.0 apd=84.0 ld=None
- id=1888 S1.0 10靶 10靶 / 3m true=3000.0 fit=3685.727 err=685.727 freq=4000.0 sig=6.0 apd=84.0 ld=None
- id=537 S2.0 80靶 80靶 / 15.500m true=15500.0 fit=14849.543 err=-650.457 freq=5952.0 sig=8.0 apd=54.0 ld=None
- id=1872 S1.0 10靶 10靶 / 6m true=6000.0 fit=6642.101 err=642.101 freq=2125.0 sig=11.0 apd=84.0 ld=None
- id=1884 S1.0 10靶 10靶 / 4m true=4000.0 fit=4623.784 err=623.784 freq=3500.0 sig=11.0 apd=84.0 ld=None
- id=1881 S1.0 10靶 10靶 / 4m true=4000.0 fit=4623.138 err=623.138 freq=3500.0 sig=11.0 apd=84.0 ld=None
- id=520 S2.0 80靶 80靶 / 16.500m true=16500.0 fit=15886.428 err=-613.572 freq=5966.0 sig=11.0 apd=54.0 ld=None
- id=220 S2.0 80靶 80靶 / 31.500m true=31500.0 fit=30887.507 err=-612.493 freq=5536.0 sig=8.0 apd=54.0 ld=None
- id=653 S1.0 80靶 80靶 / 10m true=10000.0 fit=10603.826 err=603.826 freq=6375.0 sig=10.0 apd=84.0 ld=None
- id=633 S2.0 80靶 80靶 / 11m true=11000.0 fit=10399.736 err=-600.264 freq=6073.0 sig=11.0 apd=54.0 ld=None
- id=714 S2.0 80靶 80靶 / 7m true=7000.0 fit=6399.996 err=-600.004 freq=6264.0 sig=11.0 apd=54.0 ld=None
- id=530 S2.0 80靶 80靶 / 16m true=16000.0 fit=15401.877 err=-598.123 freq=5966.0 sig=11.0 apd=54.0 ld=None
- id=1879 S1.0 10靶 10靶 / 5m true=5000.0 fit=5597.564 err=597.564 freq=3000.0 sig=10.0 apd=84.0 ld=None
- id=1877 S1.0 10靶 10靶 / 5m true=5000.0 fit=5595.711 err=595.711 freq=3000.0 sig=10.0 apd=84.0 ld=None
- id=1871 S1.0 10靶 10靶 / 6m true=6000.0 fit=6585.048 err=585.048 freq=2250.0 sig=7.0 apd=84.0 ld=None
- id=1878 S1.0 10靶 10靶 / 5m true=5000.0 fit=5578.457 err=578.457 freq=3000.0 sig=10.0 apd=84.0 ld=None
- id=1882 S1.0 10靶 10靶 / 4m true=4000.0 fit=4574.192 err=574.192 freq=3500.0 sig=12.0 apd=84.0 ld=None
- id=1889 S1.0 10靶 10靶 / 3m true=3000.0 fit=3570.714 err=570.714 freq=4000.0 sig=8.0 apd=84.0 ld=None
- id=1873 S1.0 10靶 10靶 / 6m true=6000.0 fit=6569.931 err=569.931 freq=2125.0 sig=9.0 apd=84.0 ld=None
- id=715 S2.0 80靶 80靶 / 6.500m true=6500.0 fit=5930.359 err=-569.641 freq=6288.0 sig=11.0 apd=54.0 ld=None
- id=1880 S1.0 10靶 10靶 / 5m true=5000.0 fit=5568.566 err=568.566 freq=3000.0 sig=10.0 apd=85.0 ld=None
- id=1875 S1.0 10靶 10靶 / 6m true=6000.0 fit=6552.707 err=552.707 freq=2125.0 sig=3.0 apd=84.0 ld=None
- id=1887 S1.0 10靶 10靶 / 3m true=3000.0 fit=3550.763 err=550.763 freq=4125.0 sig=10.0 apd=84.0 ld=None
- id=1883 S1.0 10靶 10靶 / 4m true=4000.0 fit=4540.485 err=540.485 freq=3500.0 sig=10.0 apd=84.0 ld=None
- id=371 S2.0 80靶 80靶 / 24m true=24000.0 fit=23470.143 err=-529.857 freq=5751.0 sig=5.0 apd=54.0 ld=None
- id=635 S1.0 80靶 80靶 / 10.500m true=10500.0 fit=11006.232 err=506.232 freq=6375.0 sig=13.0 apd=84.0 ld=None

## Closure Level
- Static/backend closure: completed by this script.
- UI closure: not run by this script.
- Live hardware closure: not run by this script.
