# i2 Accuracy Workflow Report

- db: `E:\phase1\debug_toll\unified-tool\data\i2_debug.db`
- data_dir: `E:\phase1\debug_toll\unified-tool\data`
- sessions: `123`
- target: ±500.0 mm
- workflow: DLL replay shared C core -> feature analysis -> grouped residual fitting -> validation

## Session Summary
- #123 J5A10-F-1200M-_CC3B0059_0x90F4_slipway_38m-0mm_step1m: snap=180 truth=174 range=0.0..38000.0 stage=1,2 target=80,90

## Best Runtime Model
- baseline/group: `firmware` / `stage`; used=168 train=135 test=33
- all: n=168 mae=51.101 p95=175.544 max=414.863 <=500=100.0%
- test: n=33 mae=60.832 p95=264.438 max=382.436 <=500=100.0%
- best candidate: `stage_ridge_all` 按阶段全特征ridge test=n=33 mae=82.283 p95=213.073 max=504.073 <=500=96.97%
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
- by_stage / S1: freq_k corr=0.92875 abs=0.92875 n=97
- by_group / S1: freq_k corr=0.92875 abs=0.92875 n=97
- by_stage / S2: freq_k corr=-0.88175 abs=0.88175 n=71
- by_group / S2: freq_k corr=-0.88175 abs=0.88175 n=71

## Strict Validation
- test: pass=33 fail=0 strict=PASS metrics=n=33 mae=60.832 p95=264.438 max=382.436 <=500=100.0%
- all: pass=168 fail=0 strict=PASS metrics=n=168 mae=51.101 p95=175.544 max=414.863 <=500=100.0%

## Model Family Evidence
- `stage_ridge_all` 按阶段全特征ridge: features=16 grouped=True test=n=33 mae=82.283 p95=213.073 max=504.073 <=500=96.97%
- `stage_ridge_selected` 按阶段筛选ridge: features=9 grouped=True test=n=33 mae=92.302 p95=313.542 max=371.645 <=500=100.0%
- `poly2_selected` 筛选+二次交叉: features=14 grouped=False test=n=33 mae=109.509 p95=454.11 max=497.015 <=500=100.0%
- `ridge_selected` 相关性筛选ridge: features=9 grouped=False test=n=33 mae=114.035 p95=324.011 max=461.449 <=500=100.0%
- `ridge_all` 全特征ridge: features=16 grouped=False test=n=33 mae=115.796 p95=367.376 max=374.258 <=500=100.0%
- `linear_all` 全特征线性: features=16 grouped=False test=n=33 mae=118.51 p95=361.053 max=387.249 <=500=100.0%

## Next Model Plan
- Validate raw_time_point candidates per stage+TX-frequency before exporting base_mm = offset + slope*point.
- Add Spearman/monotonicity and binned residual plots for freq, distance, signal, width, and front_peak_gap.
- Compare piecewise stage+freq+distance models against stage_base_distance.
- Add firmware-usable LUT candidates by stage+freq+signal/width when residual curves are nonlinear.
- Treat tree/GBDT only as a rule-discovery pass, then convert useful splits into tables or piecewise formula.
- Do not declare firmware-ready until validation max_abs <= target and every failed waveform is explained.

## Runtime Ranking
1. `firmware` / `stage` test=n=33 mae=60.832 p95=264.438 max=382.436 <=500=100.0% all=n=168 mae=51.101 p95=175.544 max=414.863 <=500=100.0%

## Diagnostic Ranking

## Correlation
- S1 n=97: freq_k=0.92875, pulse_100=-0.91456, front_peak_gap_100=-0.66667, base_m=0.66317, raw_point_100=0.64134, front_bin_100=0.64134
- S2 n=71: pulse_100=-0.91697, z_10=0.88483, freq_k=-0.88175, width_100=-0.84758, raw_point_100=0.84022, front_bin_100=0.84022

## Worst Fitted Records
- id=2020 S2.0 80靶 80靶 / 8m true=8000.0 fit=7585.137 err=-414.863 freq=6825.0 sig=3453.0 apd=54.0 ld=None
- id=2024 S2.0 80靶 80靶 / 6m true=6000.0 fit=6382.436 err=382.436 freq=6985.0 sig=2505.0 apd=54.0 ld=None
- id=1940 S2.0 80靶 80靶 / 34m true=34000.0 fit=33735.562 err=-264.438 freq=6059.0 sig=2756.0 apd=54.0 ld=None
- id=2022 S2.0 80靶 80靶 / 7m true=7000.0 fit=7204.794 err=204.794 freq=6905.0 sig=2657.0 apd=54.0 ld=None
- id=2025 S2.0 80靶 80靶 / 6m true=6000.0 fit=6199.427 err=199.427 freq=6932.0 sig=2996.0 apd=54.0 ld=None
- id=2033 S2.0 80靶 80靶 / 3m true=3000.0 fit=2809.831 err=-190.169 freq=7577.0 sig=3008.0 apd=54.0 ld=None
- id=2034 S2.0 80靶 80靶 / 3m true=3000.0 fit=2815.396 err=-184.604 freq=7577.0 sig=3018.0 apd=54.0 ld=None
- id=2035 S2.0 80靶 80靶 / 3m true=3000.0 fit=2821.106 err=-178.894 freq=7577.0 sig=3034.0 apd=54.0 ld=None
- id=2029 S2.0 80靶 80靶 / 5m true=5000.0 fit=5175.544 err=175.544 freq=7147.0 sig=2671.0 apd=54.0 ld=None
- id=2007 S2.0 80靶 80靶 / 12m true=12000.0 fit=11842.634 err=-157.366 freq=6718.0 sig=2927.0 apd=55.0 ld=None
- id=2059 S1.0 90靶 90靶 / 4m true=4000.0 fit=3844.404 err=-155.596 freq=5687.0 sig=2559.0 apd=85.0 ld=None
- id=2016 S2.0 80靶 80靶 / 9m true=9000.0 fit=8847.739 err=-152.261 freq=6878.0 sig=2217.0 apd=54.0 ld=None
- id=2028 S2.0 80靶 80靶 / 5m true=5000.0 fit=5146.058 err=146.058 freq=7147.0 sig=2620.0 apd=54.0 ld=None
- id=2027 S2.0 80靶 80靶 / 5m true=5000.0 fit=5142.381 err=142.381 freq=7147.0 sig=2663.0 apd=54.0 ld=None
- id=2006 S2.0 80靶 80靶 / 12m true=12000.0 fit=11865.142 err=-134.858 freq=6718.0 sig=3070.0 apd=54.0 ld=None
- id=2008 S2.0 80靶 80靶 / 12m true=12000.0 fit=11869.863 err=-130.137 freq=6718.0 sig=3091.0 apd=54.0 ld=None
- id=2023 S2.0 80靶 80靶 / 7m true=7000.0 fit=7116.482 err=116.482 freq=6898.0 sig=2819.0 apd=54.0 ld=None
- id=2072 S1.0 90靶 90靶 / 9m true=9000.0 fit=9109.414 err=109.414 freq=4750.0 sig=2570.0 apd=85.0 ld=None
- id=1992 S2.0 80靶 80靶 / 17m true=17000.0 fit=17104.774 err=104.774 freq=6556.0 sig=2983.0 apd=54.0 ld=None
- id=1993 S2.0 80靶 80靶 / 17m true=17000.0 fit=17101.727 err=101.727 freq=6556.0 sig=3057.0 apd=54.0 ld=None
- id=1938 S1.0 80靶 80靶 / 35m true=35000.0 fit=34899.656 err=-100.344 freq=6359.0 sig=2783.0 apd=85.0 ld=None
- id=1939 S1.0 80靶 80靶 / 35m true=35000.0 fit=34900.321 err=-99.679 freq=6312.0 sig=3137.0 apd=85.0 ld=None
- id=2015 S2.0 80靶 80靶 / 9m true=9000.0 fit=8904.633 err=-95.367 freq=6825.0 sig=2942.0 apd=54.0 ld=None
- id=2039 S2.0 80靶 80靶 / 1m true=1000.0 fit=1093.18 err=93.18 freq=8222.0 sig=2999.0 apd=54.0 ld=None
- id=1989 S2.0 80靶 80靶 / 18m true=18000.0 fit=18092.615 err=92.615 freq=6542.0 sig=2912.0 apd=54.0 ld=None
- id=2057 S1.0 90靶 90靶 / 4m true=4000.0 fit=3909.035 err=-90.965 freq=5625.0 sig=2929.0 apd=85.0 ld=None
- id=1930 S1.0 80靶 80靶 / 38m true=38000.0 fit=38089.483 err=89.483 freq=6125.0 sig=2972.0 apd=85.0 ld=None
- id=2017 S2.0 80靶 80靶 / 9m true=9000.0 fit=8913.085 err=-86.915 freq=6825.0 sig=2991.0 apd=54.0 ld=None
- id=1928 S1.0 80靶 80靶 / 38m true=38000.0 fit=38084.279 err=84.279 freq=6125.0 sig=2977.0 apd=85.0 ld=None
- id=1948 S1.0 80靶 80靶 / 32m true=32000.0 fit=32082.567 err=82.567 freq=6437.0 sig=2742.0 apd=85.0 ld=None

## Closure Level
- Static/backend closure: completed by this script.
- UI closure: not run by this script.
- Live hardware closure: not run by this script.
