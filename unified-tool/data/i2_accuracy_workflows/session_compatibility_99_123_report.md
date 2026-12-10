# Session Compatibility Check: #99 fit vs #123 validation

## Conclusion
Same target/position is not compatible under the previously saved replay JSON feature contract. The raw database front/peak positions are stable, but the replay records used by the model mix two feature scales: session #99 has peak/front-like replay features around hundreds/thousands and add_num_wave near 1, while session #123 has firmware-scale peak/front around tens/hundreds and add_num_wave fixed at 20. This makes the #99-trained polynomial overfit one feature semantics and fail on #123.

## Per-session replay scale
|session|n|refs|stages|raw_error_mm|fit_error_mm|freq_raw|front_x10|peak_index|pulse_width|peak_val|signal_margin|noise_max|add_num_wave|
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
|99|1460|{'90': 710, '80': 750}|{1: 1318, 2: 142}|-142.81 / 630.60 / -1300.00..1400.00|-1.36 / 103.52 / -477.49..517.41|4525.87 / 1862.67 / 2000.00..7523.00|4101.44 / 3093.03 / 0.00..9961.00|411.93 / 309.14 / 0.00..998.00|483.81 / 52.81 / 384.00..616.00|217.78 / 392.41 / 0.00..1364.00|169.60 / 330.54 / 0.00..1196.00|58.96 / 71.90 / 20.00..267.00|2.76 / 3.57 / 1.00..10.00|
|123|168|{'90': 54, '80': 114}|{1: 97, 2: 71}|6.55 / 549.58 / -800.00..1400.00|259.61 / 401.13 / -1355.83..965.09|5857.83 / 1434.86 / 2125.00..8222.00|109.79 / 45.46 / 39.00..205.00|13.02 / 4.32 / 6.00..22.00|480.79 / 54.95 / 404.00..609.00|3131.24 / 236.81 / 2269.00..3742.00|2796.79 / 239.14 / 1942.00..3453.00|387.76 / 4.43 / 380.00..413.00|20.00 / 0.00 / 20.00..20.00|

## Same true/ref/stage mean absolute deltas
|feature|groups|mean_abs_delta|p90_abs_delta|max_abs_delta|
|---|---|---|---|---|
|base_mm|45|217.46|390.00|426.67|
|raw_error_mm|45|217.46|390.00|426.67|
|fit_error_mm|45|311.95|616.55|836.62|
|freq_raw|45|594.49|716.67|769.00|
|front_x10|45|4511.18|6353.30|7872.50|
|peak_index|45|450.77|633.40|787.00|
|pulse_width|45|4.10|9.77|32.27|
|peak_val|45|3063.38|3330.00|3597.00|
|signal_margin|45|2747.16|3004.67|3281.77|
|noise_max|45|358.17|367.90|373.83|
|add_num_wave|45|18.68|19.00|19.00|

## Stage disagreement by same true/ref
|true/ref|s99|s123|
|---|---|---|
|(7000, '80')|{2: 5, 1: 5}|{2: 3}|
|(8000, '80')|{1: 10}|{2: 3}|
|(9000, '80')|{1: 10}|{2: 3}|
|(10000, '80')|{1: 10}|{2: 3}|
|(11000, '80')|{1: 8, 2: 2}|{2: 3}|
|(12000, '80')|{1: 9, 2: 1}|{2: 3}|
|(13000, '80')|{1: 10}|{2: 3}|
|(14000, '80')|{1: 10}|{2: 3}|
|(15000, '80')|{1: 10}|{2: 3}|
|(16000, '80')|{1: 9, 2: 1}|{2: 3}|
|(17000, '80')|{1: 10}|{2: 3}|
|(18000, '80')|{1: 10}|{2: 3}|
|(19000, '80')|{1: 10}|{2: 3}|
|(20000, '80')|{1: 10}|{2: 3}|
|(21000, '80')|{1: 10}|{2: 3}|
|(22000, '80')|{1: 8, 2: 2}|{2: 3}|
|(23000, '80')|{1: 10}|{2: 3}|
|(30000, '80')|{1: 9, 2: 1}|{1: 3}|
|(34000, '80')|{1: 10}|{1: 2, 2: 1}|

## Worst #123 fitted records
|id|true|ref|stage|raw_err|fit_err|freq|front|peak|pulse|peak_val|add|
|---|---|---|---|---|---|---|---|---|---|---|---|
|2020|8000|80|2|0.0|-1355.8|6825|66|9|585|3742|20|
|2005|13000|80|2|100.0|965.1|6718|90|11|483|2982|20|
|2003|13000|80|2|100.0|965.1|6718|90|11|483|2927|20|
|1998|15000|80|2|100.0|953.3|6718|99|12|483|2269|20|
|2010|11000|80|2|200.0|892.9|6771|81|10|490|2884|20|
|2004|13000|80|2|100.0|885.8|6718|90|11|485|2881|20|
|2002|14000|80|2|0.0|868.0|6664|95|11|473|3048|20|
|2001|14000|80|2|0.0|868.0|6664|95|11|476|3009|20|
|2000|14000|80|2|0.0|868.0|6657|95|11|473|3169|20|
|1995|16000|80|2|0.0|868.0|6637|104|12|468|3052|20|
|1994|16000|80|2|0.0|868.0|6610|104|12|469|3161|20|
|1989|18000|80|2|0.0|868.0|6542|113|13|464|3220|20|
|2033|3000|80|2|1400.0|857.3|7577|49|8|606|3303|20|
|1997|15000|80|2|100.0|850.3|6664|99|12|483|2696|20|
|2034|3000|80|2|1400.0|826.3|7577|49|8|605|3314|20|
|2009|11000|80|2|100.0|825.6|6744|81|10|488|3427|20|
|2072|9000|90|1|100.0|799.9|4750|76|10|480|2915|20|
|2035|3000|80|2|1400.0|796.2|7577|49|8|604|3334|20|
|2011|11000|80|2|200.0|783.5|6771|82|10|493|2856|20|
|2070|8000|90|1|100.0|770.5|4875|71|9|454|3191|20|

## Action
Do not sync the #99-only model to C. First normalize feature extraction so fit and validation both use the same firmware-scale fields: freq_raw, front_x10, peak_pos/index, pulse_width, peak_val/signal, add_num_wave. Then refit with at least #99 + #123 or train #99 and validate #123 after identical replay semantics. Add a compatibility check before model ranking: same true/ref/stage cross-session feature deltas must be below configured thresholds, otherwise mark the dataset/model as incompatible.