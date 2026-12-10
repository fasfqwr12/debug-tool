# i2 Accuracy Workflow Report

- db: `E:\phase1\debug_toll\unified-tool\data\i2_debug.db`
- data_dir: `E:\phase1\debug_toll\unified-tool\data`
- sessions: `125`
- target: ±500.0 mm
- workflow: DLL replay shared C core -> feature analysis -> grouped residual fitting -> validation

## Session Summary
- #125 J5A10-F-1200M_NOID_NOCRC_slipway_38m-0mm_step1m: snap=60 truth=57 range=0.0..38000.0 stage=1,2,3 target=80,90,10

## Best Runtime Model
- baseline/group: `firmware` / `stage`; used=55 train=44 test=11
- all: n=55 mae=181.828 p95=788.525 max=1513.876 <=500=94.55%
- test: n=11 mae=383.444 p95=1513.876 max=1513.876 <=500=81.82%
- best candidate: `poly2_selected` 筛选+二次交叉 test=n=11 mae=117.831 p95=306.619 max=306.619 <=500=100.0%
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
- by_stage / S1: freq_k corr=0.92424 abs=0.92424 n=29
- by_group / S1: freq_k corr=0.92424 abs=0.92424 n=29
- by_stage / S2: freq_k corr=-0.89943 abs=0.89943 n=11
- by_group / S2: freq_k corr=-0.89943 abs=0.89943 n=11
- by_stage / S3: freq_k corr=-0.24277 abs=0.24277 n=15
- by_group / S3: freq_k corr=-0.24277 abs=0.24277 n=15

## Strict Validation
- test: pass=9 fail=2 strict=FAIL metrics=n=11 mae=383.444 p95=1513.876 max=1513.876 <=500=81.82%
- all: pass=52 fail=3 strict=FAIL metrics=n=55 mae=181.828 p95=788.525 max=1513.876 <=500=94.55%

## Model Family Evidence
- `poly2_selected` 筛选+二次交叉: features=14 grouped=False test=n=11 mae=117.831 p95=306.619 max=306.619 <=500=100.0%
- `stage_ridge_selected` 按阶段筛选ridge: features=9 grouped=True test=n=11 mae=175.199 p95=440.677 max=440.677 <=500=100.0%
- `stage_ridge_all` 按阶段全特征ridge: features=16 grouped=True test=n=11 mae=242.78 p95=1254.032 max=1254.032 <=500=90.91%
- `ridge_all` 全特征ridge: features=16 grouped=False test=n=11 mae=255.397 p95=1254.032 max=1254.032 <=500=90.91%
- `linear_all` 全特征线性: features=16 grouped=False test=n=11 mae=271.031 p95=1082.424 max=1082.424 <=500=90.91%
- `ridge_selected` 相关性筛选ridge: features=9 grouped=False test=n=11 mae=426.132 p95=944.016 max=944.016 <=500=72.73%

## Next Model Plan
- Validate raw_time_point candidates per stage+TX-frequency before exporting base_mm = offset + slope*point.
- Add Spearman/monotonicity and binned residual plots for freq, distance, signal, width, and front_peak_gap.
- Compare piecewise stage+freq+distance models against stage_base_distance.
- Add firmware-usable LUT candidates by stage+freq+signal/width when residual curves are nonlinear.
- Treat tree/GBDT only as a rule-discovery pass, then convert useful splits into tables or piecewise formula.
- Do not declare firmware-ready until validation max_abs <= target and every failed waveform is explained.

## Runtime Ranking
1. `firmware` / `stage` test=n=11 mae=383.444 p95=1513.876 max=1513.876 <=500=81.82% all=n=55 mae=181.828 p95=788.525 max=1513.876 <=500=94.55%

## Diagnostic Ranking

## Correlation
- S1 n=29: pulse_100=-0.92903, freq_k=0.92424, front_peak_gap_100=-0.73048, width_100=-0.65898, peak_val_k=0.59853, signal_k=0.59522
- S2 n=11: z_10=0.92182, pulse_100=-0.90599, freq_k=-0.89943, raw_point_100=0.86607, front_bin_100=0.86607, base_m=0.86468
- S3 n=15: z_10=-0.35576, raw_point_100=0.35541, front_bin_100=0.35541, base_m=0.35223, peak_bin_100=0.35135, pulse_100=0.3386

## Worst Fitted Records
- id=2124 S2.0 80靶 80靶 / 6m true=6000.0 fit=4486.124 err=-1513.876 freq=6932.0 sig=3131.0 apd=54.0 ld=None
- id=2152 S3.0 10靶 10靶 / 30m true=30000.0 fit=31352.495 err=1352.495 freq=15500.0 sig=12472.0 apd=138.0 ld=None
- id=2155 S3.0 10靶 10靶 / 24m true=24000.0 fit=24788.525 err=788.525 freq=13250.0 sig=15367.0 apd=138.0 ld=None
- id=2116 S1.0 80靶 80靶 / 22m true=22000.0 fit=21633.458 err=-366.542 freq=6625.0 sig=3062.0 apd=85.0 ld=None
- id=2132 S1.0 90靶 90靶 / 8m true=8000.0 fit=8345.798 err=345.798 freq=4875.0 sig=2800.0 apd=85.0 ld=None
- id=2154 S3.0 10靶 10靶 / 26m true=26000.0 fit=25699.809 err=-300.191 freq=15500.0 sig=25890.0 apd=138.0 ld=None
- id=2121 S2.0 80靶 80靶 / 12m true=12000.0 fit=11708.738 err=-291.262 freq=6744.0 sig=2678.0 apd=54.0 ld=None
- id=2134 S1.0 90靶 90靶 / 12m true=12000.0 fit=12287.814 err=287.814 freq=4000.0 sig=2840.0 apd=85.0 ld=None
- id=2133 S1.0 90靶 90靶 / 10m true=10000.0 fit=10287.503 err=287.503 freq=4500.0 sig=2630.0 apd=85.0 ld=None
- id=2146 S3.0 90靶 90靶 / 36m true=36000.0 fit=35727.271 err=-272.729 freq=15500.0 sig=14854.0 apd=138.0 ld=None
- id=2150 S3.0 10靶 10靶 / 34m true=34000.0 fit=33737.289 err=-262.711 freq=15500.0 sig=13089.0 apd=138.0 ld=None
- id=2145 S3.0 90靶 90靶 / 34m true=34000.0 fit=34262.647 err=262.647 freq=17750.0 sig=13906.0 apd=138.0 ld=None
- id=2165 S1.0 10靶 10靶 / 4m true=4000.0 fit=3800.057 err=-199.943 freq=4000.0 sig=2681.0 apd=85.0 ld=None
- id=2162 S1.0 10靶 10靶 / 10m true=10000.0 fit=10188.098 err=188.098 freq=2000.0 sig=1197.0 apd=85.0 ld=None
- id=2130 S1.0 90靶 90靶 / 4m true=4000.0 fit=3813.57 err=-186.43 freq=5625.0 sig=2918.0 apd=85.0 ld=None
- id=2109 S1.0 80靶 80靶 / 36m true=36000.0 fit=36185.907 err=185.907 freq=5937.0 sig=2775.0 apd=85.0 ld=None
- id=2139 S1.0 90靶 90靶 / 22m true=22000.0 fit=21826.096 err=-173.904 freq=2000.0 sig=2119.0 apd=85.0 ld=None
- id=2123 S2.0 80靶 80靶 / 8m true=8000.0 fit=7830.042 err=-169.958 freq=6878.0 sig=2771.0 apd=54.0 ld=None
- id=2131 S1.0 90靶 90靶 / 6m true=6000.0 fit=6156.456 err=156.456 freq=5250.0 sig=2933.0 apd=85.0 ld=None
- id=2151 S3.0 10靶 10靶 / 32m true=32000.0 fit=31846.766 err=-153.234 freq=15500.0 sig=13194.0 apd=138.0 ld=None
- id=2122 S2.0 80靶 80靶 / 10m true=10000.0 fit=9849.451 err=-150.549 freq=6798.0 sig=2861.0 apd=54.0 ld=None
- id=2126 S2.0 80靶 80靶 / 2m true=2000.0 fit=2139.649 err=139.649 freq=8007.0 sig=2698.0 apd=54.0 ld=None
- id=2147 S3.0 90靶 90靶 / 38m true=38000.0 fit=38122.635 err=122.635 freq=13250.0 sig=13381.0 apd=138.0 ld=None
- id=2113 S1.0 80靶 80靶 / 28m true=28000.0 fit=27893.61 err=-106.39 freq=6375.0 sig=2782.0 apd=85.0 ld=None
- id=2135 S1.0 90靶 90靶 / 14m true=14000.0 fit=14102.476 err=102.476 freq=3500.0 sig=2775.0 apd=85.0 ld=None
- id=2110 S1.0 80靶 80靶 / 34m true=34000.0 fit=34101.316 err=101.316 freq=6062.0 sig=2568.0 apd=85.0 ld=None
- id=2118 S2.0 80靶 80靶 / 18m true=18000.0 fit=18097.09 err=97.09 freq=6503.0 sig=3052.0 apd=54.0 ld=None
- id=2149 S3.0 10靶 10靶 / 36m true=36000.0 fit=36091.777 err=91.777 freq=15500.0 sig=12945.0 apd=138.0 ld=None
- id=2114 S1.0 80靶 80靶 / 26m true=26000.0 fit=25912.241 err=-87.759 freq=6437.0 sig=3099.0 apd=85.0 ld=None
- id=2136 S1.0 90靶 90靶 / 16m true=16000.0 fit=16084.064 err=84.064 freq=3000.0 sig=2826.0 apd=85.0 ld=None

## Closure Level
- Static/backend closure: completed by this script.
- UI closure: not run by this script.
- Live hardware closure: not run by this script.
