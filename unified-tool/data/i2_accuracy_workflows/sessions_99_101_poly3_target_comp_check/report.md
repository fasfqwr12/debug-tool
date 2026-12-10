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
- all: n=1640 mae=142.946 p95=393.769 max=1512.698 <=500=99.27%
- test: n=328 mae=148.133 p95=383.608 max=1512.698 <=500=98.78%
- best candidate: `stage_ridge_all` 按阶段全特征ridge test=n=328 mae=196.077 p95=812.318 max=1154.376 <=500=92.38%
- target p95 verdict: PASS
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
- by_stage / S3: freq_k corr=-0.75525 abs=0.75525 n=130
- by_group / S3: freq_k corr=-0.75525 abs=0.75525 n=130
- by_stage / S1: freq_k corr=0.72747 abs=0.72747 n=1368
- by_group / S1: freq_k corr=0.72747 abs=0.72747 n=1368
- by_stage / S2: freq_k corr=-0.7195 abs=0.7195 n=142
- by_group / S2: freq_k corr=-0.7195 abs=0.7195 n=142

## Strict Validation
- test: pass=324 fail=4 strict=FAIL metrics=n=328 mae=148.133 p95=383.608 max=1512.698 <=500=98.78%
- all: pass=1628 fail=12 strict=FAIL metrics=n=1640 mae=142.946 p95=393.769 max=1512.698 <=500=99.27%

## Model Family Evidence
- `stage_ridge_all` 按阶段全特征ridge: features=16 grouped=True test=n=328 mae=196.077 p95=812.318 max=1154.376 <=500=92.38%
- `stage_ridge_selected` 按阶段筛选ridge: features=9 grouped=True test=n=328 mae=198.9 p95=817.284 max=1172.726 <=500=92.99%
- `poly2_selected` 筛选+二次交叉: features=14 grouped=False test=n=328 mae=301.446 p95=869.962 max=1480.688 <=500=82.93%
- `ridge_selected` 相关性筛选ridge: features=9 grouped=False test=n=328 mae=516.824 p95=1222.296 max=3492.003 <=500=51.22%
- `linear_all` 全特征线性: features=16 grouped=False test=n=328 mae=517.376 p95=1176.809 max=3279.821 <=500=49.09%
- `ridge_all` 全特征ridge: features=16 grouped=False test=n=328 mae=517.376 p95=1176.81 max=3279.837 <=500=49.09%

## Next Model Plan
- Validate raw_time_point candidates per stage+TX-frequency before exporting base_mm = offset + slope*point.
- Add Spearman/monotonicity and binned residual plots for freq, distance, signal, width, and front_peak_gap.
- Compare piecewise stage+freq+distance models against stage_base_distance.
- Add firmware-usable LUT candidates by stage+freq+signal/width when residual curves are nonlinear.
- Treat tree/GBDT only as a rule-discovery pass, then convert useful splits into tables or piecewise formula.
- Do not declare firmware-ready until validation max_abs <= target and every failed waveform is explained.

## Runtime Ranking
1. `firmware` / `stage` test=n=328 mae=148.133 p95=383.608 max=1512.698 <=500=98.78% all=n=1640 mae=142.946 p95=393.769 max=1512.698 <=500=99.27%

## Diagnostic Ranking

## Correlation
- S1 n=1368: freq_k=0.72747, acc_100=-0.49355, noise_k=-0.49238, peak_val_k=-0.48118, signal_k=-0.47567, z_10=-0.3797
- S2 n=142: base_m=0.84844, freq_k=-0.7195, noise_k=0.39215, apd_100=0.3077, signal_k=-0.1655, width_100=0.10428
- S3 n=130: peak_bin_100=0.78379, raw_point_100=0.76143, front_bin_100=0.76143, base_m=0.76033, freq_k=-0.75525, z_10=-0.73405

## Worst Fitted Records
- id=385 S1.0 80靶 80靶 / 23m true=23000.0 fit=24512.698 err=1512.698 freq=6000.0 sig=0.0 apd=84.0 ld=None
- id=1146 S1.0 90靶 90靶 / 14.500m true=14500.0 fit=13783.568 err=-716.432 freq=3000.0 sig=11.0 apd=84.0 ld=None
- id=523 S2.0 80靶 80靶 / 16.500m true=16500.0 fit=15871.387 err=-628.613 freq=5966.0 sig=7.0 apd=54.0 ld=None
- id=648 S1.0 80靶 80靶 / 10m true=10000.0 fit=10599.016 err=599.016 freq=6312.0 sig=10.0 apd=84.0 ld=None
- id=520 S2.0 80靶 80靶 / 16.500m true=16500.0 fit=15909.58 err=-590.42 freq=5966.0 sig=11.0 apd=54.0 ld=None
- id=649 S1.0 80靶 80靶 / 10m true=10000.0 fit=10575.54 err=575.54 freq=6250.0 sig=3.0 apd=84.0 ld=None
- id=640 S1.0 80靶 80靶 / 10.500m true=10500.0 fit=11063.398 err=563.398 freq=6250.0 sig=9.0 apd=84.0 ld=None
- id=645 S1.0 80靶 80靶 / 10m true=10000.0 fit=10555.212 err=555.212 freq=6312.0 sig=14.0 apd=84.0 ld=None
- id=653 S1.0 80靶 80靶 / 10m true=10000.0 fit=10527.544 err=527.544 freq=6375.0 sig=10.0 apd=84.0 ld=None
- id=690 S1.0 80靶 80靶 / 8m true=8000.0 fit=8520.452 err=520.452 freq=6500.0 sig=11.0 apd=84.0 ld=None
- id=634 S1.0 80靶 80靶 / 11m true=11000.0 fit=11511.83 err=511.83 freq=6244.0 sig=15.0 apd=84.0 ld=None
- id=695 S1.0 80靶 80靶 / 7.500m true=7500.0 fit=8000.208 err=500.208 freq=6500.0 sig=9.0 apd=84.0 ld=None
- id=632 S1.0 80靶 80靶 / 11m true=11000.0 fit=11495.615 err=495.615 freq=6234.0 sig=9.0 apd=84.0 ld=None
- id=689 S1.0 80靶 80靶 / 8m true=8000.0 fit=8494.675 err=494.675 freq=6500.0 sig=11.0 apd=84.0 ld=None
- id=654 S1.0 80靶 80靶 / 10m true=10000.0 fit=10489.066 err=489.066 freq=6375.0 sig=7.0 apd=84.0 ld=None
- id=978 S1.0 90靶 90靶 / 6m true=6000.0 fit=6487.039 err=487.039 freq=4750.0 sig=4.0 apd=84.0 ld=None
- id=628 S1.0 80靶 80靶 / 11m true=11000.0 fit=11484.311 err=484.311 freq=6250.0 sig=11.0 apd=84.0 ld=None
- id=637 S1.0 80靶 80靶 / 10.500m true=10500.0 fit=10982.367 err=482.367 freq=6250.0 sig=7.0 apd=84.0 ld=None
- id=1237 S1.0 90靶 90靶 / 19m true=19000.0 fit=19477.836 err=477.836 freq=2003.0 sig=10.0 apd=84.0 ld=None
- id=633 S2.0 80靶 80靶 / 11m true=11000.0 fit=10522.235 err=-477.765 freq=6073.0 sig=11.0 apd=54.0 ld=None
- id=647 S1.0 80靶 80靶 / 10m true=10000.0 fit=10473.588 err=473.588 freq=6312.0 sig=10.0 apd=84.0 ld=None
- id=999 S1.0 90靶 90靶 / 7m true=7000.0 fit=7461.257 err=461.257 freq=4500.0 sig=9.0 apd=84.0 ld=None
- id=657 S1.0 80靶 80靶 / 9.500m true=9500.0 fit=9960.226 err=460.226 freq=6250.0 sig=2.0 apd=84.0 ld=None
- id=696 S1.0 80靶 80靶 / 7.500m true=7500.0 fit=7959.281 err=459.281 freq=6500.0 sig=12.0 apd=84.0 ld=None
- id=111 S1.0 80靶 80靶 / 37m true=37000.0 fit=36542.301 err=-457.699 freq=5781.0 sig=9.0 apd=84.0 ld=None
- id=636 S1.0 80靶 80靶 / 10.500m true=10500.0 fit=10955.35 err=455.35 freq=6312.0 sig=11.0 apd=84.0 ld=None
- id=992 S1.0 90靶 90靶 / 6.500m true=6500.0 fit=6953.409 err=453.409 freq=4625.0 sig=13.0 apd=84.0 ld=None
- id=985 S1.0 90靶 90靶 / 6.500m true=6500.0 fit=6952.474 err=452.474 freq=4500.0 sig=10.0 apd=84.0 ld=None
- id=967 S1.0 90靶 90靶 / 5.500m true=5500.0 fit=5948.402 err=448.402 freq=4750.0 sig=12.0 apd=84.0 ld=None
- id=680 S1.0 80靶 80靶 / 8.500m true=8500.0 fit=8947.241 err=447.241 freq=6468.0 sig=10.0 apd=84.0 ld=None

## Closure Level
- Static/backend closure: completed by this script.
- UI closure: not run by this script.
- Live hardware closure: not run by this script.
