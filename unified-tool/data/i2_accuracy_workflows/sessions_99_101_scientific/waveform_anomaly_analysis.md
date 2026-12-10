# i2 Waveform Anomaly Analysis

- Input model run: `run_05_firmware_stage_base_distance.json`
- Records analyzed: `1640`; sessions `99,101`; target `±300mm`.
- Metrics CSV: `waveform_anomaly_metrics.csv`
- Representative waveform plots: `waveform_failed_examples.png`, `waveform_failed_examples_zoom.png`

## Class Summary

| class | n | wave_len | empty | clip65535 | low_snr_meta | multi_peak_wave | med_peak | med_noise | med_margin | med_width | med_z | max_fit_err |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| both_ok | 726 | [1000] | 0 | 0 | 334 | 0 | 30.0 | 28.0 | 13.0 | 515.5 | 8.0 | 293.447 |
| model_fixed | 811 | [1000, 1200] | 0 | 0 | 548 | 0 | 27.0 | 24.0 | 10.0 | 436.0 | 6.4 | 298.624 |
| model_hurt | 62 | [1000] | 0 | 0 | 46 | 0 | 27.0 | 23.0 | 10.0 | 498.5 | 6.4 | 737.663 |
| both_bad | 41 | [1000] | 0 | 0 | 35 | 0 | 26.0 | 23.0 | 9.0 | 526.0 | 3.2 | 917.558 |

## Top Failed Repeated Points

| session | point | stage | freq | n | model_hurt | both_bad | max_fit_err | med_peak/noise | med_width | flags |
|---:|---|---:|---|---:|---:|---:|---:|---|---:|---|
| 99 | 80靶 / 10m | S1 | 3-10k | 10 | 9 | 1 | 603.826 | 27.0/23.5 | 511.0 | low_snr_meta:8; ok_shape:2 |
| 99 | 90靶 / 10.500m | S1 | 3-10k | 10 | 10 | 0 | 427.766 | 27.0/21.5 | 479.0 | ok_shape:6; low_snr_meta:4 |
| 99 | 80靶 / 7.500m | S1 | 3-10k | 9 | 0 | 9 | 491.642 | 29.0/24.0 | 526.0 | low_snr_meta:7; ok_shape:2 |
| 99 | 80靶 / 10.500m | S1 | 3-10k | 6 | 6 | 0 | 506.232 | 28.0/22.5 | 503.5 | low_snr_meta:4; ok_shape:2 |
| 101 | 10靶 / 6m | S1 | 2k | 5 | 5 | 0 | 737.663 | 25.0/20.0 | 530.0 | low_snr_meta:4; ok_shape:1 |
| 101 | 10靶 / 3m | S1 | 3-10k | 5 | 5 | 0 | 724.363 | 23.0/21.0 | 471.0 | low_snr_meta:4; ok_shape:1 |
| 101 | 10靶 / 5m | S1 | 3-10k | 5 | 5 | 0 | 690.973 | 27.0/22.0 | 500.0 | low_snr_meta:3; ok_shape:2 |
| 101 | 10靶 / 4m | S1 | 3-10k | 5 | 5 | 0 | 623.784 | 28.0/27.0 | 487.0 | low_snr_meta:4; ok_shape:1 |
| 99 | 80靶 / 11m | S1 | 3-10k | 5 | 5 | 0 | 326.472 | 28.0/24.0 | 493.0 | low_snr_meta:4; ok_shape:1 |
| 99 | 80靶 / 6.500m | S2 | 3-10k | 4 | 0 | 4 | 569.641 | 26.0/21.5 | 564.0 | low_snr_meta:4 |
| 99 | 80靶 / 7m | S1 | 3-10k | 4 | 0 | 4 | 462.68 | 26.5/22.0 | 541.0 | ok_shape:2; low_snr_meta:2 |
| 99 | 80靶 / 7m | S2 | 3-10k | 3 | 1 | 2 | 600.004 | 26.0/24.0 | 552.0 | low_snr_meta:2; ok_shape:1 |
| 99 | 90靶 / 19m | S1 | 2k | 3 | 2 | 1 | 406.952 | 27.0/24.0 | 530.0 | low_snr_meta:3 |
| 99 | 80靶 / 8m | S1 | 3-10k | 3 | 0 | 3 | 337.142 | 28.0/24.0 | 512.0 | low_snr_meta:3 |
| 99 | 80靶 / 16.500m | S2 | 3-10k | 2 | 0 | 2 | 917.558 | 25.5/24.5 | 495.5 | low_snr_meta:2 |
| 99 | 80靶 / 11m | S2 | 3-10k | 2 | 2 | 0 | 600.264 | 27.0/23.0 | 498.0 | low_snr_meta:1; ok_shape:1 |
| 99 | 80靶 / 22m | S2 | 3-10k | 2 | 1 | 1 | 476.252 | 24.5/23.0 | 488.0 | low_snr_meta:2 |
| 99 | 80靶 / 15.500m | S2 | 3-10k | 1 | 0 | 1 | 650.457 | 26.0/26.0 | 472.0 | low_snr_meta:1 |
| 99 | 80靶 / 31.500m | S2 | 3-10k | 1 | 0 | 1 | 612.493 | 26.0/26.0 | 459.0 | low_snr_meta:1 |
| 99 | 80靶 / 16m | S2 | 3-10k | 1 | 0 | 1 | 598.123 | 26.0/22.0 | 469.0 | low_snr_meta:1 |

## Conclusion

- Wave data is present and decodes normally for all analyzed records; no missing waveform and no exact 65535 clipping was found in the fitted dataset.
- The failed records are not mainly transport/decoding failures. The dominant abnormality is weak/ambiguous algorithm metadata: failed classes have peak values close to noise, and many failures are `model_hurt`, meaning the raw firmware distance was already within ±300mm but residual compensation pushed it outside.
- Therefore the next fitting step should not be a point patch. It needs a confidence/shape-aware residual model using stage + TX frequency + raw/base distance + pulse width + signal/noise/z-like, with guards for low-SNR compensation.