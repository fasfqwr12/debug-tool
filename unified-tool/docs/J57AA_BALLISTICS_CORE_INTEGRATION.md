# J57AA Ballistics Core Integration

## Purpose

This module keeps the ballistics solver as a portable C99 core first, then wraps
the same complete source bundle for the desktop upper-computer DLL and a future
MCU port. The external ballistics board remains a separate third-party module.

## Files

- `core/algo_c/ballistics/ballistics_core.h`
- `core/algo_c/ballistics/ballistics_core.c`
- `core/algo_c/ballistics/ballistics_internal.h`
- `core/algo_c/ballistics/ballistics_math.c`
- `core/algo_c/ballistics/ballistics_physics.c`
- `core/algo_c/ballistics/ballistics_policy.c`
- `core/ballistics_runner.py`
- `core/scope_protocol.py`
- `core/ballistics_device_cache.py`
- `core/ballistics_external_board_model.py`
- `web_api/debug_api.py`
- `web/pages/scope_debug.html`

## WebApi

- `scope_ballistic_core_build()`
  Builds and reloads `core/algo_c/build/ballistics_core.dll`.

- `scope_ballistic_solve_local(params)`
  Runs local C ballistics solving through `ctypes`.

- `scope_ballistic_solve(params, timeout)`
  Executes one device-side query/reply transaction, clears the dedicated proxy,
  then appends a cache record. Cache failure is returned only as `cache_error`
  and cannot change the real device transaction result.

- `scope_ballistic_device_cache_summary/list/get(...)`
  Reads cached device evidence locally and never sends a command to W515, N32,
  or the external board. `import_serial_capture` is reserved for user-provided
  direct serial captures and is explicitly not a BLE/N32 closure record.

- `scope_ballistic_external_board_model_summary()`,
  `scope_ballistic_external_board_model_list(model)` and
  `scope_ballistic_external_board_model_predict(params)`
  expose a separate, data-driven black-box model for the purchased external
  board. Exact 52-byte configuration/range hits return an actual cached board
  result; only two measured distances with the same quantized configuration
  may be linearly interpolated. The model rejects changed BC, velocity, wind,
  angle or out-of-range distance rather than silently using local C or a
  fabricated physical formula. Both APIs are local-cache-only.

## Current Model

Version: `ballistics_core v0.6 compact-g1-g7-euler`, ABI v2.

The first version is a table-free 3DOF point-mass engineering skeleton:

- air density from pressure, temperature, humidity, altitude fallback
- G1/G7/etc model IDs with different drag-shape coefficients
- muzzle velocity, BC, zero range, sight height
- head/cross wind
- output in meters, mm, mil, MOA, and pixel offsets

The C ABI is verified by sizeof/offsetof and old exported symbols. Quick cached
reference regression is 15/15 OK; this validates the local C model only and
does not prove that the external device board is numerically aligned.

## Firmware Port Contract

Copy the complete source bundle into firmware:

- `ballistics_core.h`
- `ballistics_core.c`
- `ballistics_internal.h`
- `ballistics_math.c`
- `ballistics_physics.c`
- `ballistics_policy.c`

Call:

```c
ballistics_input_t in;
ballistics_output_t out;

in.abi_size = sizeof(in);
out.abi_size = sizeof(out);
/* fill input fields */
int32_t ret = ballistics_core_solve(&in, &out);
```

No Python, Windows DLL, dynamic allocation, file I/O, or OS dependency is used
inside the C core. Device-board cache records use the actual quantized 52-byte
query decoded by `parse_ballistic_query`; they retain device values unmodified.
Before a measured coordinate-direction contract is established, cache deltas are
evidence only and must not be used to negate either local-C or device values.
