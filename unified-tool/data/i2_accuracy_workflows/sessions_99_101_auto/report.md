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
- all: n=1640 mae=86.569 p95=277.294 max=953.014 <=300=96.1%
- test: n=327 mae=79.483 p95=219.433 max=420.126 <=300=96.94%
- best candidate: `stage_ridge_all` 按阶段全特征ridge test=n=327 mae=79.483 p95=219.433 max=420.126 <=300=96.94%
- target p95 verdict: PASS
- target strict verdict: FAIL

## Runtime Ranking
1. `firmware` / `stage_base_distance` test=n=327 mae=79.483 p95=219.433 max=420.126 <=300=96.94% all=n=1640 mae=86.569 p95=277.294 max=953.014 <=300=96.1%
2. `firmware` / `stage_freq_base_distance` test=n=328 mae=84.822 p95=275.024 max=590.479 <=300=96.04% all=n=1640 mae=74.253 p95=230.756 max=872.7 <=300=97.26%
3. `firmware` / `stage` test=n=328 mae=192.195 p95=808.282 max=1151.95 <=300=84.15% all=n=1640 mae=188.556 p95=684.046 max=1262.101 <=300=82.2%
4. `firmware` / `stage_signal` test=n=328 mae=192.195 p95=808.282 max=1151.95 <=300=84.15% all=n=1640 mae=188.556 p95=684.046 max=1262.101 <=300=82.2%
5. `firmware` / `stage_freq` test=n=328 mae=168.369 p95=693.973 max=990.285 <=300=83.54% all=n=1640 mae=147.963 p95=615.326 max=990.285 <=300=86.77%
6. `firmware` / `stage_freq_signal` test=n=328 mae=168.369 p95=693.973 max=990.285 <=300=83.54% all=n=1640 mae=147.963 p95=615.326 max=990.285 <=300=86.77%
7. `firmware` / `stage_acc` test=n=328 mae=218.489 p95=758.03 max=4759.073 <=300=80.18% all=n=1640 mae=211.814 p95=713.848 max=9173.0 <=300=80.49%
8. `dll_raw` / `stage_freq_base_distance` test=n=180 mae=4721.693 p95=17214.187 max=59441.396 <=300=49.44% all=n=1710 mae=6694.906 p95=17650.611 max=59441.396 <=300=26.78%
9. `dll_est` / `stage_freq_base_distance` test=n=174 mae=5065.673 p95=16959.622 max=19221.367 <=300=47.7% all=n=1699 mae=6754.704 p95=17781.321 max=28142.184 <=300=25.01%
10. `dll_raw` / `stage_base_distance` test=n=224 mae=5752.088 p95=17749.245 max=74042.787 <=300=41.07% all=n=1710 mae=6598.277 p95=17712.426 max=74042.787 <=300=28.54%
11. `dll_est` / `stage_base_distance` test=n=228 mae=5705.976 p95=17680.535 max=20194.076 <=300=38.6% all=n=1699 mae=6665.767 p95=17702.228 max=28223.903 <=300=26.66%
12. `firmware` / `global` test=n=328 mae=519.692 p95=1132.416 max=5243.478 <=300=34.15% all=n=1640 mae=515.206 p95=1049.088 max=9165.535 <=300=33.54%
13. `dll_est` / `stage_acc` test=n=340 mae=5961.972 p95=16262.058 max=19691.667 <=300=27.35% all=n=1699 mae=6134.937 p95=16338.733 max=20877.6 <=300=26.96%
14. `dll_raw` / `stage_acc` test=n=342 mae=6135.15 p95=16552.865 max=18765.567 <=300=26.02% all=n=1710 mae=6179.843 p95=16558.986 max=19445.266 <=300=27.02%
15. `dll_est` / `stage_freq` test=n=340 mae=5921.719 p95=15821.19 max=18346.633 <=300=12.65% all=n=1699 mae=5901.647 p95=15650.49 max=18917.869 <=300=11.42%
16. `dll_est` / `stage_freq_signal` test=n=340 mae=5921.719 p95=15821.19 max=18346.633 <=300=12.65% all=n=1699 mae=5901.647 p95=15650.49 max=18917.869 <=300=11.42%
17. `dll_raw` / `stage_freq` test=n=342 mae=6016.621 p95=16014.687 max=19000.845 <=300=12.57% all=n=1710 mae=5883.175 p95=15747.776 max=19383.837 <=300=12.11%
18. `dll_raw` / `stage_freq_signal` test=n=342 mae=6016.621 p95=16014.687 max=19000.845 <=300=12.57% all=n=1710 mae=5883.175 p95=15747.776 max=19383.837 <=300=12.11%
19. `dll_raw` / `stage` test=n=342 mae=6573.996 p95=17493.663 max=44701.431 <=300=11.11% all=n=1710 mae=6758.855 p95=17250.208 max=44701.431 <=300=10.82%
20. `dll_raw` / `stage_signal` test=n=342 mae=6573.996 p95=17493.663 max=44701.431 <=300=11.11% all=n=1710 mae=6758.855 p95=17250.208 max=44701.431 <=300=10.82%

## Diagnostic Ranking
1. `firmware` / `stage_distance` test=n=326 mae=79.919 p95=226.172 max=504.231 <=300=97.85% all=n=1640 mae=85.217 p95=269.644 max=817.216 <=300=96.28%
2. `firmware` / `stage_target` test=n=328 mae=123.602 p95=318.043 max=5406.304 <=300=93.29% all=n=1640 mae=108.456 p95=307.911 max=5406.304 <=300=94.21%
3. `firmware` / `target` test=n=328 mae=123.685 p95=361.226 max=979.054 <=300=90.55% all=n=1640 mae=125.039 p95=360.347 max=979.054 <=300=90.24%
4. `firmware` / `target_point` test=n=292 mae=500.973 p95=1044.899 max=2575.221 <=300=33.9% all=n=1640 mae=531.544 p95=1112.014 max=9280.574 <=300=33.35%
5. `firmware` / `stage_target_point` test=n=290 mae=493.101 p95=1052.411 max=2458.896 <=300=33.79% all=n=1640 mae=531.393 p95=1109.722 max=9281.017 <=300=33.29%
6. `dll_est` / `stage_distance` test=n=339 mae=1583.135 p95=4063.772 max=37121.951 <=300=23.3% all=n=1699 mae=1605.966 p95=4019.738 max=37121.951 <=300=23.31%
7. `dll_raw` / `stage_distance` test=n=340 mae=1588.228 p95=4384.68 max=15369.303 <=300=21.47% all=n=1710 mae=1620.397 p95=4152.766 max=28133.346 <=300=22.69%
8. `dll_raw` / `stage_target` test=n=342 mae=2826.612 p95=9214.637 max=47685.639 <=300=16.08% all=n=1710 mae=2693.747 p95=9095.687 max=47685.639 <=300=16.78%
9. `dll_est` / `stage_target` test=n=340 mae=2878.019 p95=8974.107 max=49757.951 <=300=15.0% all=n=1699 mae=2677.53 p95=9052.594 max=49757.951 <=300=16.95%
10. `dll_est` / `target` test=n=340 mae=4131.852 p95=9958.983 max=55457.958 <=300=5.88% all=n=1699 mae=3864.709 p95=10011.909 max=55457.958 <=300=6.77%
11. `dll_raw` / `target` test=n=342 mae=4052.413 p95=10003.623 max=41102.334 <=300=4.97% all=n=1710 mae=3874.819 p95=9886.902 max=41102.334 <=300=6.78%
12. `dll_raw` / `stage_target_point` test=n=302 mae=8078.015 p95=17839.127 max=27497.701 <=300=2.65% all=n=1710 mae=7429.643 p95=17839.127 max=27900.338 <=300=2.81%
13. `dll_raw` / `target_point` test=n=304 mae=8398.184 p95=18067.219 max=77949.812 <=300=1.97% all=n=1710 mae=7447.016 p95=17721.638 max=77949.812 <=300=2.75%
14. `dll_est` / `target_point` test=n=304 mae=8121.789 p95=18139.841 max=28490.493 <=300=1.97% all=n=1699 mae=7419.377 p95=17700.317 max=28490.493 <=300=2.88%
15. `dll_est` / `stage_target_point` test=n=301 mae=8117.227 p95=17883.155 max=20616.985 <=300=1.33% all=n=1699 mae=7440.29 p95=17862.711 max=27760.459 <=300=2.71%

## Correlation
- S1 n=1368: freq_k=0.72747, acc_100=-0.49355, noise_k=-0.49238, peak_val_k=-0.48118, signal_k=-0.47567, z_10=-0.3797
- S2 n=142: base_m=0.84844, freq_k=-0.7195, noise_k=0.39215, apd_100=0.3077, signal_k=-0.1655, width_100=0.10428
- S3 n=130: peak_bin_100=0.78379, front_bin_100=0.76143, base_m=0.76033, freq_k=-0.75525, z_10=-0.73405, pulse_100=-0.4834

## Worst Fitted Records
- id=523 S2.0 80靶 80靶 / 16.500m true=16500.0 fit=15546.986 err=-953.014 freq=5966.0 sig=7.0 apd=54.0 ld=None
- id=537 S2.0 80靶 80靶 / 15.500m true=15500.0 fit=14823.675 err=-676.325 freq=5952.0 sig=8.0 apd=54.0 ld=None
- id=220 S2.0 80靶 80靶 / 31.500m true=31500.0 fit=30829.032 err=-670.968 freq=5536.0 sig=8.0 apd=54.0 ld=None
- id=520 S2.0 80靶 80靶 / 16.500m true=16500.0 fit=15841.498 err=-658.502 freq=5966.0 sig=11.0 apd=54.0 ld=None
- id=530 S2.0 80靶 80靶 / 16m true=16000.0 fit=15367.453 err=-632.547 freq=5966.0 sig=11.0 apd=54.0 ld=None
- id=633 S2.0 80靶 80靶 / 11m true=11000.0 fit=10374.266 err=-625.734 freq=6073.0 sig=11.0 apd=54.0 ld=None
- id=653 S1.0 80靶 80靶 / 10m true=10000.0 fit=10602.838 err=602.838 freq=6375.0 sig=10.0 apd=84.0 ld=None
- id=714 S2.0 80靶 80靶 / 7m true=7000.0 fit=6399.321 err=-600.679 freq=6264.0 sig=11.0 apd=54.0 ld=None
- id=371 S2.0 80靶 80靶 / 24m true=24000.0 fit=23416.068 err=-583.932 freq=5751.0 sig=5.0 apd=54.0 ld=None
- id=715 S2.0 80靶 80靶 / 6.500m true=6500.0 fit=5930.8 err=-569.2 freq=6288.0 sig=11.0 apd=54.0 ld=None
- id=412 S2.0 80靶 80靶 / 22m true=22000.0 fit=21477.195 err=-522.805 freq=5805.0 sig=5.0 apd=54.0 ld=None
- id=584 S2.0 80靶 80靶 / 13.500m true=13500.0 fit=12987.882 err=-512.118 freq=6019.0 sig=8.0 apd=54.0 ld=None
- id=629 S2.0 80靶 80靶 / 11m true=11000.0 fit=10493.848 err=-506.152 freq=6073.0 sig=10.0 apd=54.0 ld=None
- id=650 S1.0 80靶 80靶 / 10m true=10000.0 fit=10494.145 err=494.145 freq=6375.0 sig=9.0 apd=84.0 ld=None
- id=635 S1.0 80靶 80靶 / 10.500m true=10500.0 fit=10992.939 err=492.939 freq=6375.0 sig=13.0 apd=84.0 ld=None
- id=652 S1.0 80靶 80靶 / 10m true=10000.0 fit=10491.28 err=491.28 freq=6375.0 sig=10.0 apd=84.0 ld=None
- id=648 S1.0 80靶 80靶 / 10m true=10000.0 fit=10485.476 err=485.476 freq=6312.0 sig=10.0 apd=84.0 ld=None
- id=250 S2.0 80靶 80靶 / 30m true=30000.0 fit=29518.932 err=-481.068 freq=5590.0 sig=7.0 apd=54.0 ld=None
- id=651 S1.0 80靶 80靶 / 10m true=10000.0 fit=10474.763 err=474.763 freq=6375.0 sig=12.0 apd=84.0 ld=None
- id=654 S1.0 80靶 80靶 / 10m true=10000.0 fit=10464.589 err=464.589 freq=6375.0 sig=7.0 apd=84.0 ld=None
- id=144 S2.0 80靶 80靶 / 35.500m true=35500.0 fit=35035.859 err=-464.141 freq=5536.0 sig=5.0 apd=54.0 ld=None
- id=645 S1.0 80靶 80靶 / 10m true=10000.0 fit=10456.587 err=456.587 freq=6312.0 sig=14.0 apd=84.0 ld=None
- id=588 S1.0 80靶 80靶 / 13m true=13000.0 fit=13431.618 err=431.618 freq=6281.0 sig=8.0 apd=84.0 ld=None
- id=706 S2.0 80靶 80靶 / 7m true=7000.0 fit=6579.874 err=-420.126 freq=6261.0 sig=11.0 apd=54.0 ld=None
- id=1146 S1.0 90靶 90靶 / 14.500m true=14500.0 fit=14081.612 err=-418.388 freq=3000.0 sig=11.0 apd=84.0 ld=None
- id=721 S2.0 80靶 80靶 / 6.500m true=6500.0 fit=6081.646 err=-418.354 freq=6277.0 sig=5.0 apd=54.0 ld=None
- id=710 S2.0 80靶 80靶 / 7m true=7000.0 fit=6586.31 err=-413.69 freq=6207.0 sig=16.0 apd=54.0 ld=None
- id=641 S1.0 80靶 80靶 / 10.500m true=10500.0 fit=10910.128 err=410.128 freq=6312.0 sig=10.0 apd=84.0 ld=None
- id=636 S1.0 80靶 80靶 / 10.500m true=10500.0 fit=10909.265 err=409.265 freq=6312.0 sig=11.0 apd=84.0 ld=None
- id=1069 S1.0 90靶 90靶 / 10.500m true=10500.0 fit=10095.871 err=-404.129 freq=3750.0 sig=10.0 apd=84.0 ld=None

## Closure Level
- Static/backend closure: completed by this script.
- UI closure: not run by this script.
- Live hardware closure: not run by this script.
