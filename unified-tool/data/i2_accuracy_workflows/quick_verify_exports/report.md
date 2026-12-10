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
- baseline/group: `firmware` / `stage_base_distance`; used=25 train=21 test=4
- all: n=25 mae=40.204 p95=94.912 max=183.175 <=300=100.0%
- test: n=4 mae=92.011 p95=183.175 max=183.175 <=300=100.0%
- best candidate: `ridge_selected` 相关性筛选ridge test=n=4 mae=67.701 p95=142.889 max=142.889 <=300=100.0%
- target p95 verdict: PASS
- target strict verdict: PASS

## Runtime Ranking
1. `firmware` / `stage_base_distance` test=n=4 mae=92.011 p95=183.175 max=183.175 <=300=100.0% all=n=25 mae=40.204 p95=94.912 max=183.175 <=300=100.0%

## Diagnostic Ranking

## Correlation
- S1 n=25: freq_k=0.86695, base_m=-0.85509, reflectance_100=-0.85253, noise_k=-0.78741, peak_val_k=-0.38872, signal_k=-0.30654

## Worst Fitted Records
- id=1612 S1.0 90靶 90靶 / 37.500m true=37500.0 fit=37683.175 err=183.175 freq=2062.0 sig=6.0 apd=84.0 ld=None
- id=1608 S1.0 90靶 90靶 / 37.500m true=37500.0 fit=37594.912 err=94.912 freq=2062.0 sig=5.0 apd=84.0 ld=None
- id=1605 S1.0 90靶 90靶 / 37.500m true=37500.0 fit=37565.276 err=65.276 freq=2125.0 sig=8.0 apd=84.0 ld=None
- id=1610 S1.0 90靶 90靶 / 37.500m true=37500.0 fit=37560.805 err=60.805 freq=2125.0 sig=13.0 apd=84.0 ld=None
- id=1619 S1.0 90靶 90靶 / 38m true=38000.0 fit=37942.109 err=-57.891 freq=2062.0 sig=6.0 apd=84.0 ld=None
- id=1609 S1.0 90靶 90靶 / 37.500m true=37500.0 fit=37554.834 err=54.834 freq=2125.0 sig=9.0 apd=84.0 ld=None
- id=1618 S1.0 90靶 90靶 / 38m true=38000.0 fit=37949.994 err=-50.006 freq=2062.0 sig=6.0 apd=84.0 ld=None
- id=1617 S1.0 90靶 90靶 / 38m true=38000.0 fit=38036.62 err=36.62 freq=2062.0 sig=7.0 apd=84.0 ld=None
- id=1606 S1.0 90靶 90靶 / 37.500m true=37500.0 fit=37535.822 err=35.822 freq=2125.0 sig=12.0 apd=84.0 ld=None
- id=1613 S1.0 90靶 90靶 / 37.500m true=37500.0 fit=37465.656 err=-34.344 freq=2125.0 sig=8.0 apd=84.0 ld=None
- id=1889 S1.0 10靶 10靶 / 3m true=3000.0 fit=2966.015 err=-33.985 freq=4000.0 sig=8.0 apd=84.0 ld=None
- id=1623 S1.0 90靶 90靶 / 38m true=38000.0 fit=38033.309 err=33.309 freq=2007.0 sig=6.0 apd=84.0 ld=None
- id=1611 S1.0 90靶 90靶 / 37.500m true=37500.0 fit=37470.048 err=-29.952 freq=2125.0 sig=9.0 apd=84.0 ld=None
- id=1622 S1.0 90靶 90靶 / 38m true=38000.0 fit=37970.849 err=-29.151 freq=2015.0 sig=17.0 apd=84.0 ld=None
- id=1616 S1.0 90靶 90靶 / 38m true=38000.0 fit=37973.09 err=-26.91 freq=2015.0 sig=9.0 apd=84.0 ld=None
- id=1886 S1.0 10靶 10靶 / 3m true=3000.0 fit=3026.393 err=26.393 freq=4000.0 sig=3.0 apd=84.0 ld=None
- id=1607 S1.0 90靶 90靶 / 37.500m true=37500.0 fit=37473.617 err=-26.383 freq=2062.0 sig=7.0 apd=84.0 ld=None
- id=1620 S1.0 90靶 90靶 / 38m true=38000.0 fit=38024.36 err=24.36 freq=2007.0 sig=11.0 apd=84.0 ld=None
- id=1887 S1.0 10靶 10靶 / 3m true=3000.0 fit=2976.954 err=-23.046 freq=4125.0 sig=10.0 apd=84.0 ld=None
- id=1890 S1.0 10靶 10靶 / 3m true=3000.0 fit=3021.88 err=21.88 freq=4000.0 sig=2.0 apd=84.0 ld=None
- id=1614 S1.0 90靶 90靶 / 37.500m true=37500.0 fit=37478.591 err=-21.409 freq=2250.0 sig=9.0 apd=84.0 ld=None
- id=1624 S1.0 90靶 90靶 / 38m true=38000.0 fit=37986.63 err=-13.37 freq=2031.0 sig=10.0 apd=84.0 ld=None
- id=1615 S1.0 90靶 90靶 / 38m true=38000.0 fit=38010.773 err=10.773 freq=2015.0 sig=8.0 apd=84.0 ld=None
- id=1888 S1.0 10靶 10靶 / 3m true=3000.0 fit=3009.772 err=9.772 freq=4000.0 sig=6.0 apd=84.0 ld=None
- id=1621 S1.0 90靶 90靶 / 38m true=38000.0 fit=37999.273 err=-0.727 freq=2007.0 sig=9.0 apd=84.0 ld=None

## Closure Level
- Static/backend closure: completed by this script.
- UI closure: not run by this script.
- Live hardware closure: not run by this script.
