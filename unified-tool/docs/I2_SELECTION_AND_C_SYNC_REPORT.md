# i2 Selection And C Sync Closure

Date: 2026-05-26

## Algorithm Version

- Core: `i2_tof_algo_core v8.30-top4-unified-amp`
- Summary: `filter=none default; physical front align; Top4 unified-amplitude runtime selection; 2k/3k mature release; legacy strong-late release; PK maturity=14; no ABI growth`
- ABI: `3`

## Peak Selection Mechanism

- Candidate comparison uses Top4 with unified amplitude/noise scale, so front-tail, rear target and noise candidates share one scoring口径.
- Runtime stage2 uses wider track matching and mature release gates. A rear candidate must win by horizontal Top4 contrast, repeated track hits, growth/margin and stable tail evidence.
- Front obstruction is not handled by simply deleting `idx <= 8`. The first fixed blind points are skipped, then front-tail candidates are only suppressed when they do not have enough unified margin/z/growth evidence.
- Air and desktop-cover cases are expected to exhaust accumulation and reject instead of early releasing a random front/tail peak.
- 3k forced-100 workflow uses 14 segments for equivalent time comparison; 2k uses 10 segments.

## Fixed Acceptance Set

Validation command:

```powershell
python scripts\tof_algo_pk_metric_closure.py --sessions 64 65 66 67 68 129 150 152 --trials 100 --max-accum 14 --seed 20260 --top-n 5 --export-steps --note final-selection-after-sync-contract
```

Result report: `E:\phase1\debug_toll\unified-tool\data\i2_algo_validation\pk_metric\pk_metric_closure_20260526_052414_run48.md`

| Session | Case | Expected | Result | Avg Stop |
| --- | --- | --- | --- | --- |
| 64 | 170m | accept | 100/100 | 1.00 |
| 65 | 570m | accept | 100/100 | 1.37 |
| 66 | 1400m | accept | 100/100 | 2.92 |
| 67 | air | reject | 100/100 | 14.00 |
| 68 | old 1250m | accept | 100/100 | 7.87 |
| 129 | desktop cover | reject | 100/100 | 8.00 |
| 150 | 3k forced-100 | accept | 100/100 | 14.00 |
| 152 | 2k forced-100 | accept | 100/100 | 7.83 |

Separate time-equivalent checks:

- 2k, 10 segments: `E:\phase1\debug_toll\unified-tool\data\i2_algo_validation\pk_metric\pk_metric_closure_20260526_052437_run49.md`, 100/100, avg stop 7.83.
- 3k, 14 segments: `E:\phase1\debug_toll\unified-tool\data\i2_algo_validation\pk_metric\pk_metric_closure_20260526_052437_run50.md`, 100/100, avg stop 14.00.

## C Sync Contract

Upper-computer fitting now exposes a fixed publication contract:

- `analysis_only`: analysis/validation only. Python-only output is not a final firmware/DLL algorithm.
- `standalone_export`: generated standalone C block exists, but it has not been written into `i2_tof_algo_core.c` and verified by DLL replay.
- `synced_to_core`: written into `i2_tof_algo_core.c`, DLL rebuilt/reloaded, and post-sync replay confirms C/Python correction delta `<= 1 mm`.

Publication requires:

```text
runtime inputs = stage_id + freq_raw + pulse_width
S2 policy      = bypass, correction_mm = 0
final formula  = final_mm = base_mm + correction_mm
C/Python delta = <= 1 mm by DLL replay
```

The status is returned in API fields:

- top-level `sync_state`, `sync_label`, `publishable`, `sync_contract`
- `firmware_export.sync_contract`
- `target_compensation.sync_contract`
- `apply_to_core.sync_contract` after writing the core C block

The UI displays the same contract in the sync panel and export preview.

## Verification

- `python -m py_compile web_api\slipway_api.py scripts\tof_algo_pk_metric_closure.py`
- `node --check web\js\pages\i2_accuracy_fit.js`
- `build_i2_wave_replay_dll()` passed and produced `core\algo_c\build\i2_wave_replay.dll`

DLL build warnings are existing unused-variable/function warnings in the algorithm C; no build errors.

## Next Fit Compensation Closure

For session `142`, run the accuracy workflow with the documented compensation variants from `docs\I2_STAGE_FREQ_RESIDUAL_COMPENSATION_NOTE.md`:

- S2 remains bypassed.
- S0/S1 compare `stage + freq_bin + pulse_width`.
- Compare correction clamps `±750 / ±900 / ±1200 mm`.
- Apply the selected model to core C only after Python metrics pass, then require post-sync DLL C/Python delta `<= 1 mm`.
