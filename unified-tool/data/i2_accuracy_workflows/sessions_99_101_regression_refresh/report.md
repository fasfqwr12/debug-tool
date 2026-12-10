# i2 Accuracy Workflow Report

- db: `E:\phase1\debug_toll\unified-tool\data\i2_debug.db`
- data_dir: `E:\phase1\debug_toll\unified-tool\data`
- sessions: `99,101`
- target: ±500.0 mm
- workflow: DLL replay shared C core -> feature analysis -> grouped residual fitting -> validation

## Session Summary
- #99 J5A10-F-1200M-_CC3B0059_0xF11B_slipway_0mm-38m_step1m: snap=1540 truth=1520 range=0.0..38000.0 stage=1,2 target=80,90
- #101 J5A10-F-1200M_NOID_NOCRC_slipway_38m-0mm_step1m: snap=195 truth=190 range=0.0..38000.0 stage=3,1 target=10

## Best Runtime Model
- baseline/group: `firmware` / `stage`; used=1640 train=1312 test=328
- all: n=1640 mae=75.0 p95=205.049 max=480.293 <=500=100.0%
- test: n=328 mae=77.431 p95=219.617 max=370.306 <=500=100.0%
- best candidate: `stage_ridge_all` 按阶段全特征ridge test=n=328 mae=117.541 p95=325.126 max=443.827 <=500=100.0%
- target p95 verdict: PASS
- target strict verdict: PASS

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
- by_stage / S3: freq_k corr=-0.75525 abs=0.75525 n=130
- by_group / S3: freq_k corr=-0.75525 abs=0.75525 n=130
- by_stage / S1: freq_k corr=0.72747 abs=0.72747 n=1368
- by_group / S1: freq_k corr=0.72747 abs=0.72747 n=1368
- by_stage / S2: freq_k corr=-0.7195 abs=0.7195 n=142
- by_group / S2: freq_k corr=-0.7195 abs=0.7195 n=142

## Strict Validation
- test: pass=328 fail=0 strict=PASS metrics=n=328 mae=77.431 p95=219.617 max=370.306 <=500=100.0%
- all: pass=1640 fail=0 strict=PASS metrics=n=1640 mae=75.0 p95=205.049 max=480.293 <=500=100.0%

## Model Family Evidence
- `stage_ridge_all` 按阶段全特征ridge: features=16 grouped=True test=n=328 mae=117.541 p95=325.126 max=443.827 <=500=100.0%
- `stage_ridge_selected` 按阶段筛选ridge: features=9 grouped=True test=n=328 mae=198.9 p95=817.284 max=1172.726 <=500=92.99%
- `ridge_all` 全特征ridge: features=16 grouped=False test=n=328 mae=284.53 p95=781.316 max=1929.22 <=500=83.23%
- `linear_all` 全特征线性: features=16 grouped=False test=n=328 mae=284.534 p95=781.306 max=1929.232 <=500=83.23%
- `poly2_selected` 筛选+二次交叉: features=14 grouped=False test=n=328 mae=301.446 p95=869.962 max=1480.688 <=500=82.93%
- `ridge_selected` 相关性筛选ridge: features=9 grouped=False test=n=328 mae=516.824 p95=1222.296 max=3492.003 <=500=51.22%

## Next Model Plan
- Validate raw_time_point candidates per stage+TX-frequency before exporting base_mm = offset + slope*point.
- Add Spearman/monotonicity and binned residual plots for freq, distance, signal, width, and front_peak_gap.
- Compare piecewise stage+freq+distance models against stage_base_distance.
- Add firmware-usable LUT candidates by stage+freq+signal/width when residual curves are nonlinear.
- Treat tree/GBDT only as a rule-discovery pass, then convert useful splits into tables or piecewise formula.
- Do not declare firmware-ready until validation max_abs <= target and every failed waveform is explained.

## Runtime Ranking
1. `firmware` / `stage` test=n=328 mae=77.431 p95=219.617 max=370.306 <=500=100.0% all=n=1640 mae=75.0 p95=205.049 max=480.293 <=500=100.0%

## Diagnostic Ranking

## Correlation
- S1 n=1368: pulse_100=-0.93726, freq_k=0.72747, acc_100=-0.49355, noise_k=-0.49238, peak_val_k=-0.48118, signal_k=-0.47567
- S2 n=142: pulse_100=-0.90162, base_m=0.84844, freq_k=-0.7195, noise_k=0.39215, apd_100=0.3077, signal_k=-0.1655
- S3 n=130: peak_bin_100=0.78379, raw_point_100=0.76143, front_bin_100=0.76143, base_m=0.76033, freq_k=-0.75525, z_10=-0.73405

## Worst Fitted Records
- id=283 S1.0 80靶 80靶 / 28.500m true=28500.0 fit=28019.707 err=-480.293 freq=5875.0 sig=0.0 apd=84.0 ld=None
- id=715 S2.0 80靶 80靶 / 6.500m true=6500.0 fit=6086.946 err=-413.054 freq=6288.0 sig=11.0 apd=54.0 ld=None
- id=1146 S1.0 90靶 90靶 / 14.500m true=14500.0 fit=14090.136 err=-409.864 freq=3000.0 sig=11.0 apd=84.0 ld=None
- id=714 S2.0 80靶 80靶 / 7m true=7000.0 fit=6624.789 err=-375.211 freq=6264.0 sig=11.0 apd=54.0 ld=None
- id=939 S1.0 90靶 90靶 / 4m true=4000.0 fit=3629.694 err=-370.306 freq=5000.0 sig=9.0 apd=84.0 ld=None
- id=751 S2.0 80靶 80靶 / 5m true=5000.0 fit=5348.551 err=348.551 freq=6395.0 sig=9.0 apd=54.0 ld=None
- id=147 S1.0 80靶 80靶 / 35m true=35000.0 fit=34651.797 err=-348.203 freq=5827.0 sig=8.0 apd=84.0 ld=None
- id=111 S1.0 80靶 80靶 / 37m true=37000.0 fit=36672.206 err=-327.794 freq=5781.0 sig=9.0 apd=84.0 ld=None
- id=458 S1.0 80靶 80靶 / 19.500m true=19500.0 fit=19188.318 err=-311.682 freq=6132.0 sig=14.0 apd=84.0 ld=None
- id=321 S1.0 80靶 80靶 / 26.500m true=26500.0 fit=26191.13 err=-308.87 freq=5992.0 sig=7.0 apd=84.0 ld=None
- id=106 S1.0 80靶 80靶 / 37m true=37000.0 fit=36693.051 err=-306.949 freq=5750.0 sig=9.0 apd=84.0 ld=None
- id=110 S1.0 80靶 80靶 / 37m true=37000.0 fit=36694.37 err=-305.63 freq=5750.0 sig=10.0 apd=84.0 ld=None
- id=367 S1.0 80靶 80靶 / 24m true=24000.0 fit=23702.041 err=-297.959 freq=5968.0 sig=9.0 apd=84.0 ld=None
- id=632 S1.0 80靶 80靶 / 11m true=11000.0 fit=11296.228 err=296.228 freq=6234.0 sig=9.0 apd=84.0 ld=None
- id=462 S1.0 80靶 80靶 / 19.500m true=19500.0 fit=19204.936 err=-295.064 freq=6140.0 sig=9.0 apd=84.0 ld=None
- id=1236 S1.0 90靶 90靶 / 19m true=19000.0 fit=19289.12 err=289.12 freq=2001.0 sig=2.0 apd=84.0 ld=None
- id=409 S2.0 80靶 80靶 / 22m true=22000.0 fit=22288.794 err=288.794 freq=5816.0 sig=11.0 apd=54.0 ld=None
- id=746 S2.0 80靶 80靶 / 5m true=5000.0 fit=5287.619 err=287.619 freq=6395.0 sig=9.0 apd=54.0 ld=None
- id=1007 S1.0 90靶 90靶 / 7.500m true=7500.0 fit=7787.174 err=287.174 freq=4375.0 sig=7.0 apd=84.0 ld=None
- id=244 S1.0 80靶 80靶 / 30.500m true=30500.0 fit=30214.951 err=-285.049 freq=5871.0 sig=20.0 apd=84.0 ld=None
- id=609 S1.0 80靶 80靶 / 12m true=12000.0 fit=11718.534 err=-281.466 freq=6250.0 sig=8.0 apd=84.0 ld=None
- id=595 S1.0 80靶 80靶 / 12.500m true=12500.0 fit=12218.566 err=-281.434 freq=6312.0 sig=10.0 apd=84.0 ld=None
- id=459 S1.0 80靶 80靶 / 19.500m true=19500.0 fit=19219.627 err=-280.373 freq=6117.0 sig=10.0 apd=84.0 ld=None
- id=747 S2.0 80靶 80靶 / 5m true=5000.0 fit=5273.264 err=273.264 freq=6395.0 sig=5.0 apd=54.0 ld=None
- id=1011 S1.0 90靶 90靶 / 7.500m true=7500.0 fit=7767.131 err=267.131 freq=4375.0 sig=3.0 apd=84.0 ld=None
- id=282 S1.0 80靶 80靶 / 28.500m true=28500.0 fit=28235.03 err=-264.97 freq=5875.0 sig=0.0 apd=84.0 ld=None
- id=500 S1.0 80靶 80靶 / 17.500m true=17500.0 fit=17238.105 err=-261.895 freq=6171.0 sig=6.0 apd=84.0 ld=None
- id=243 S1.0 80靶 80靶 / 30.500m true=30500.0 fit=30238.797 err=-261.203 freq=5843.0 sig=5.0 apd=84.0 ld=None
- id=1237 S1.0 90靶 90靶 / 19m true=19000.0 fit=19259.274 err=259.274 freq=2003.0 sig=10.0 apd=84.0 ld=None
- id=542 S1.0 80靶 80靶 / 15.500m true=15500.0 fit=15240.733 err=-259.267 freq=6125.0 sig=0.0 apd=84.0 ld=None

## Closure Level
- Static/backend closure: completed by this script.
- UI closure: not run by this script.
- Live hardware closure: not run by this script.
