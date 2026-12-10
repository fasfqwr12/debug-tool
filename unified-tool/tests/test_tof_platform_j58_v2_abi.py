from __future__ import annotations

import ctypes
import shutil
import subprocess
from pathlib import Path

from core.tof_platform import abi12


PUBLIC_CORE_ROOT = Path("E:/tof/ruanjianshenzhenxuexi/tof-ranging-core")
PROFILE_HEADER = PUBLIC_CORE_ROOT / "include" / "tof_ranging_profile.h"

CONSTANTS = {
    "TOF_RANGING_ABI_VERSION": 12,
    "TOF_RANGING_PROFILE_SCHEMA_VERSION": 8,
    "TOF_RANGING_FEATURE_SCHEMA_VERSION": 7,
    "TOF_PARAMETER_SECTION_J58_V2_ENERGY6XFIT": 0x4A365846,
    "TOF_J58_V2_ENERGY6XFIT_PARAMS_SCHEMA_VERSION": 1,
    "TOF_DISTANCE_MODEL_J58_V2_ENERGY6XFIT": 2,
    "TOF_J58_V2_ENERGY6XFIT_MODEL_VERSION": 2,
    "TOF_J58_V2_WIDTH_CLASS_COUNT": 3,
    "TOF_J58_V2_COEFFICIENT_COUNT": 8,
    "TOF_J58_V2_COEFFICIENT_FORMAT_IEEE754_BINARY32": 1,
    "TOF_J58_V2_WIDTH_DIVISOR": 1000,
    "TOF_J58_V2_ROUNDING_BIAS_NUMERATOR": 4,
    "TOF_J58_V2_ROUNDING_BIAS_DENOMINATOR": 10,
    "TOF_J58_V2_OUTPUT_UNIT_MM": 100,
    "TOF_J58_V2_RESULT_MIN_EXCLUSIVE_X01M": 0,
    "TOF_J58_V2_RESULT_MAX_INCLUSIVE_X01M": 65535,
    "TOF_J58_V2_ENERGY6XFIT_REQUIRED_INPUT_MASK": (1 << 0) | (1 << 5),
    "TOF_PRODUCT_MODE_VOLTAGE_TUNED": 2,
    "TOF_SIGNAL_CLASS_NORMAL": 1,
    "TOF_SIGNAL_CLASS_SATURATED_CALCULABLE": 2,
}

FIELDS = (
    ("struct_size", ctypes.c_uint32),
    ("schema_version", ctypes.c_uint32),
    ("model_id", ctypes.c_uint32),
    ("model_version", ctypes.c_uint32),
    ("product_mode", ctypes.c_uint8),
    ("stage_id", ctypes.c_uint8),
    ("signal_class", ctypes.c_uint8),
    ("coefficient_format", ctypes.c_uint8),
    ("feature_schema_version", ctypes.c_uint32),
    ("pw_limit_bins", ctypes.c_uint32),
    ("pw_class_bins", ctypes.c_uint32),
    ("width_divisor", ctypes.c_uint32),
    ("rounding_bias_numerator", ctypes.c_uint32),
    ("rounding_bias_denominator", ctypes.c_uint32),
    ("output_unit_mm", ctypes.c_uint32),
    ("result_min_exclusive_x01m", ctypes.c_int32),
    ("result_max_inclusive_x01m", ctypes.c_int32),
    (
        "coefficient_f32_bits",
        (ctypes.c_uint32 * 8) * 3,
    ),
    ("reserved0", ctypes.c_uint32),
)

PROBE_SOURCE = r"""
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

#include "tof_ranging_profile.h"

typedef struct tof_j58_v2_alignment_probe
{
    uint8_t prefix;
    tof_j58_v2_energy6xfit_params_t value;
} tof_j58_v2_alignment_probe_t;

#define PRINT_VALUE(name) \
    printf(#name "=%ld\n", (long)(name))
#define PRINT_OFFSET(field) \
    printf("offset." #field "=%lu\n", \
           (unsigned long)offsetof(tof_j58_v2_energy6xfit_params_t, field))

int main(void)
{
    PRINT_VALUE(TOF_RANGING_ABI_VERSION);
    PRINT_VALUE(TOF_RANGING_PROFILE_SCHEMA_VERSION);
    PRINT_VALUE(TOF_RANGING_FEATURE_SCHEMA_VERSION);
    PRINT_VALUE(TOF_PARAMETER_SECTION_J58_V2_ENERGY6XFIT);
    PRINT_VALUE(TOF_J58_V2_ENERGY6XFIT_PARAMS_SCHEMA_VERSION);
    PRINT_VALUE(TOF_DISTANCE_MODEL_J58_V2_ENERGY6XFIT);
    PRINT_VALUE(TOF_J58_V2_ENERGY6XFIT_MODEL_VERSION);
    PRINT_VALUE(TOF_J58_V2_WIDTH_CLASS_COUNT);
    PRINT_VALUE(TOF_J58_V2_COEFFICIENT_COUNT);
    PRINT_VALUE(TOF_J58_V2_COEFFICIENT_FORMAT_IEEE754_BINARY32);
    PRINT_VALUE(TOF_J58_V2_WIDTH_DIVISOR);
    PRINT_VALUE(TOF_J58_V2_ROUNDING_BIAS_NUMERATOR);
    PRINT_VALUE(TOF_J58_V2_ROUNDING_BIAS_DENOMINATOR);
    PRINT_VALUE(TOF_J58_V2_OUTPUT_UNIT_MM);
    PRINT_VALUE(TOF_J58_V2_RESULT_MIN_EXCLUSIVE_X01M);
    PRINT_VALUE(TOF_J58_V2_RESULT_MAX_INCLUSIVE_X01M);
    PRINT_VALUE(TOF_J58_V2_ENERGY6XFIT_REQUIRED_INPUT_MASK);
    PRINT_VALUE(TOF_PRODUCT_MODE_VOLTAGE_TUNED);
    PRINT_VALUE(TOF_SIGNAL_CLASS_NORMAL);
    PRINT_VALUE(TOF_SIGNAL_CLASS_SATURATED_CALCULABLE);

    printf("sizeof=%lu\n",
           (unsigned long)sizeof(tof_j58_v2_energy6xfit_params_t));
    printf("alignment=%lu\n",
           (unsigned long)offsetof(tof_j58_v2_alignment_probe_t, value));
    printf("coefficient.rows=%lu\n",
           (unsigned long)(
               sizeof(((tof_j58_v2_energy6xfit_params_t *)0)->coefficient_f32_bits) /
               sizeof(((tof_j58_v2_energy6xfit_params_t *)0)->coefficient_f32_bits[0])));
    printf("coefficient.columns=%lu\n",
           (unsigned long)(
               sizeof(((tof_j58_v2_energy6xfit_params_t *)0)->coefficient_f32_bits[0]) /
               sizeof(((tof_j58_v2_energy6xfit_params_t *)0)->coefficient_f32_bits[0][0])));
    printf("coefficient.element_size=%lu\n",
           (unsigned long)sizeof(
               ((tof_j58_v2_energy6xfit_params_t *)0)->coefficient_f32_bits[0][0]));

    PRINT_OFFSET(struct_size);
    PRINT_OFFSET(schema_version);
    PRINT_OFFSET(model_id);
    PRINT_OFFSET(model_version);
    PRINT_OFFSET(product_mode);
    PRINT_OFFSET(stage_id);
    PRINT_OFFSET(signal_class);
    PRINT_OFFSET(coefficient_format);
    PRINT_OFFSET(feature_schema_version);
    PRINT_OFFSET(pw_limit_bins);
    PRINT_OFFSET(pw_class_bins);
    PRINT_OFFSET(width_divisor);
    PRINT_OFFSET(rounding_bias_numerator);
    PRINT_OFFSET(rounding_bias_denominator);
    PRINT_OFFSET(output_unit_mm);
    PRINT_OFFSET(result_min_exclusive_x01m);
    PRINT_OFFSET(result_max_inclusive_x01m);
    PRINT_OFFSET(coefficient_f32_bits);
    PRINT_OFFSET(reserved0);
    return 0;
}
"""


def _run_c_probe(tmp_path: Path) -> dict[str, int]:
    assert PROFILE_HEADER.is_file(), f"正式 Profile 头文件不存在: {PROFILE_HEADER}"
    compiler = shutil.which("gcc")
    assert compiler is not None, "需要 MinGW GCC 编译正式 C sizeof/offsetof 探针"

    source = tmp_path / "j58_v2_abi_probe.c"
    executable = tmp_path / "j58_v2_abi_probe.exe"
    source.write_text(PROBE_SOURCE, encoding="utf-8")
    compile_result = subprocess.run(
        [
            compiler,
            "-std=c99",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            str(PROFILE_HEADER.parent),
            str(source),
            "-o",
            str(executable),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert compile_result.returncode == 0, compile_result.stdout + compile_result.stderr

    run_result = subprocess.run(
        [str(executable)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert run_result.returncode == 0, run_result.stdout + run_result.stderr
    return {
        key: int(value)
        for line in run_result.stdout.splitlines()
        for key, value in (line.split("=", 1),)
    }


def test_j58_v2_energy6xfit_constants_match_current_c_header(tmp_path: Path) -> None:
    probe = _run_c_probe(tmp_path)

    for name, expected in CONSTANTS.items():
        assert getattr(abi12, name) == expected
        assert probe[name] == expected

    assert abi12.TOF_PARAMETER_SECTION_J58_V2_ENERGY6XFIT.to_bytes(
        4, "big"
    ) == b"J6XF"


def test_j58_v2_energy6xfit_ctypes_matches_c_size_offsets_and_dimensions(
    tmp_path: Path,
) -> None:
    probe = _run_c_probe(tmp_path)
    structure = abi12.TofJ58V2Energy6xfitParams

    assert [name for name, _ in structure._fields_] == [name for name, _ in FIELDS]
    assert [field_type for _, field_type in structure._fields_] == [
        field_type for _, field_type in FIELDS
    ]
    assert ctypes.sizeof(structure) == probe["sizeof"] == 156
    assert ctypes.alignment(structure) == probe["alignment"] == 4
    assert abi12.EXPECTED_LAYOUTS[structure.__name__] == 156

    for field_name, _ in FIELDS:
        assert getattr(structure, field_name).offset == probe[f"offset.{field_name}"]

    matrix_type = dict(structure._fields_)["coefficient_f32_bits"]
    assert matrix_type._length_ == probe["coefficient.rows"] == 3
    assert matrix_type._type_._length_ == probe["coefficient.columns"] == 8
    assert matrix_type._type_._type_ is ctypes.c_uint32
    assert ctypes.sizeof(matrix_type._type_._type_) == probe["coefficient.element_size"] == 4
