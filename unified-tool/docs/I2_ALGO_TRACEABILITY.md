# I2 Algorithm Traceability

## Purpose

This project keeps algorithm identity and validation results traceable without putting large history tables into firmware.

The C/DLL algorithm exposes only small immutable metadata:

- `I2_TOF_ALGO_VERSION`
- `I2_TOF_ALGO_SUMMARY`
- `I2_TOF_ALGO_PROFILE_ID`
- `I2_TOF_ALGO_VALIDATION_ID`
- `I2_TOF_ALGO_TRACEABILITY`
- build stamp and ABI version

The PC side records complete closure results in:

```text
E:\phase1\debug_toll\unified-tool\data\i2_algo_validation\algo_registry.jsonl
```

Each JSONL row records the algorithm metadata, source hash, validation parameters, generated CSV/Markdown paths, and per-session pass/fail summary.

## Historical run139 Reference

```text
version                = i2_tof_algo_core v8.46-runtime-tail-cfar3
historical run         = run139
external profile id    = 846
archived DLL SHA-256   = dc8a759842d8958d0c412b20baa3e03409f587549353db42e5ed26fce679a8b3
registry               = E:\phase1\debug_toll\unified-tool\data\i2_algo_validation\algo_registry.jsonl
```

The original run139 DLL predates the final embedded traceability export: direct
inspection of that archived binary returns empty `profile_id`, `validation_id`,
and `traceability` strings. Its historical identity is therefore frozen by the
DLL SHA-256, build stamp, version string, immutable input SHA-256, exact 500
sample mappings, run139 cache record, and the external rerun manifest. Do not
describe those three fields as embedded in the original run139 DLL.

The source bundle hash after adding the traceability export layer is:

```text
2db8493d94553316834bdb033389fd98939123acf17b3b3747fa931859ef8ae5
```

This hash is computed over:

- `core/algo_c/i2_wave_replay/i2_tof_algo_core.c`
- `core/algo_c/i2_wave_replay/i2_tof_algo_core.h`
- `core/algo_c/i2_wave_replay/i2_wave_replay.c`
- `core/algo_c/i2_wave_replay/i2_wave_replay.h`

That later traceability-enabled source bundle is not byte-identical to the
original run139 DLL. It must be rebuilt and replayed before its result can be
claimed as a release result of its own. The current v8.86 development-line
run365 is also a separate baseline (`max_accum=12`, `seed=20260515`); its
session68 result is 97/100 and must not borrow the v8.46/run139 100/100 result.

## Commands

Read current DLL traceability:

```powershell
python -c "from core.algo_dll_runner import algo_dll_status; import json; print(json.dumps(algo_dll_status(), ensure_ascii=False, indent=2))"
```

Build and reload:

```powershell
python -c "from core.algo_dll_runner import build_i2_wave_replay_dll, algo_dll_reload; print(build_i2_wave_replay_dll()); print(algo_dll_reload())"
```

Run a closure. The runner appends a registry row automatically:

```powershell
python scripts\tof_algo_pk_metric_closure.py --sessions 64 65 66 67 68 129 150 152 153 154 158 159 161 162 173 175 --trials 100 --max-accum 14 --seed 20260527 --random-mode sample --top-n 8 --filter-mode 0 --export-steps --export-candidates --note v846-runtime-tail-cfar3-aligned-cap2k10-3k14
```

Routine iteration uses `--result-profile triage` or `train`: the cache keeps the
run manifest, exact sample-index mapping, and per-session summary. Full
trial/top/step/candidate evidence can be regenerated in an isolated folder:

```powershell
python scripts\tof_algo_pk_cache_rerun.py --run-id <RUN_ID>
```

Traceability-enabled historical sources may still name the old
`E:\tof\validation_results` location. That path is kept as a compatibility
junction to the canonical upper-computer data directory. This compatibility
does not fill the empty embedded fields of the original run139 DLL; its external
manifest and content hashes remain authoritative.

## Rules

- Do not store full validation tables in firmware.
- Update `I2_TOF_ALGO_PROFILE_ID` only when the scoring/profile changes meaningfully.
- Update `I2_TOF_ALGO_VALIDATION_ID` when a fixed closure run becomes the reference for that source.
- A smoke run in the registry proves the traceability path works, but it is not an acceptance result.
- Acceptance still requires the fixed validation set and the correct time-budget caps: 2k uses 10 segments, 3k uses 14 segments.
