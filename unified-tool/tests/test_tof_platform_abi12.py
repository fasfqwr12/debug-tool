"""ABI 12 Python 绑定的独立握手与拒绝门禁。

版本、容量和关键布局常量来自公共 C 头文件及 legacy_i2_oracle 的
public_wave_adapter.py。Frame schema 不属于 tof_abi_info_t，因此它的负测
通过真实 DLL 的采集适配入口执行，不能在 Python 握手中伪造一个不存在的字段。
本文件只加载 DLL 和构造内存结构，不连接设备、数据库或 Flash。
"""

from __future__ import annotations

import ctypes
import hashlib
from pathlib import Path
from typing import Any, Callable

import pytest

from core.tof_platform import abi12


PUBLIC_CORE_ROOT = Path("E:/tof/ruanjianshenzhenxuexi/tof-ranging-core")
REAL_PUBLIC_DLL = PUBLIC_CORE_ROOT / "build" / "bin" / "tof_ranging_core.dll"

AUTHORITATIVE_VERSIONS = {
    "abi_version": 12,
    "profile_schema_version": 8,
    "feature_schema_version": 7,
    "trace_schema_version": 6,
}
AUTHORITATIVE_FRAME_SCHEMA_VERSION = 2
AUTHORITATIVE_CAPACITIES = {
    "max_samples": 2700,
    "max_candidates": 8,
    "max_trace_steps": 16,
    "max_accum_tracks": 8,
}
TOF_STATUS_ABI_MISMATCH = -12

# 这些结构跨越波形、Profile、Trace、控制器和唯一 StagePipeline 入口，属于
# 宿主分配错误时最可能造成越界或字段错读的关键布局。
CRITICAL_LAYOUTS = (
    ("sizeof_candidate", "TofCandidate", 116),
    ("sizeof_candidate_list", "TofCandidateList", 944),
    ("sizeof_stage_frame", "TofStageFrame", 112),
    ("sizeof_range_trace", "TofRangeTrace", 1872),
    ("sizeof_controller_context", "TofRangeControllerContext", 4768),
    ("sizeof_ranging_profile", "TofRangingProfile", 2496),
    ("sizeof_stage_pipeline_input", "TofStagePipelineInput", 40),
    ("sizeof_stage_pipeline_output", "TofStagePipelineOutput", 4096),
)

# 当前生产回放链的最小导出集合。测试会对运行时实际声明的每个必需导出逐个
# 删除并确认加载失败；该集合另外阻止生产绑定静默删除关键入口。
MINIMUM_REQUIRED_EXPORTS = frozenset(
    {
        "tof_get_abi_info",
        "tof_adapt_i2_frame",
        "tof_adapt_j58_frame",
        "tof_adapt_database_bundle_stage",
        "tof_canonicalize_frame",
        "tof_accum_reset",
        "tof_analyze_stage_frame",
        "tof_range_controller_reset",
        "tof_range_controller_step",
        "tof_range_controller_get_trace",
    }
)

ABI_INFO_SCALAR_FIELDS = (
    "abi_version",
    "profile_schema_version",
    "feature_schema_version",
    "trace_schema_version",
    "near_field_schema_version",
    "model_schema_version",
    "pointer_bits",
    "max_samples",
    "max_candidates",
    "max_trace_steps",
    "max_accum_tracks",
)
ABI_INFO_LAYOUT_FIELDS = (
    "sizeof_candidate",
    "sizeof_candidate_list",
    "sizeof_wave_features",
    "sizeof_candidate_quality",
    "sizeof_signal_params",
    "sizeof_near_field_params",
    "sizeof_near_field_result",
    "sizeof_environment_params",
    "sizeof_environment_result",
    "sizeof_distance_route_key",
    "sizeof_distance_model_key",
    "sizeof_model_profile",
    "sizeof_distance_result",
    "sizeof_stage_analysis",
    "sizeof_stage_decision",
    "sizeof_stage_policy_input",
    "sizeof_stage_policy",
    "sizeof_stage_policy_linear_v1_params",
    "sizeof_range_result",
    "sizeof_range_trace",
    "sizeof_accum_params",
    "sizeof_accum_observation",
    "sizeof_accum_track",
    "sizeof_accum_context",
    "sizeof_accum_step",
    "sizeof_refine_params",
    "sizeof_post_accept_refine_result",
    "sizeof_stage_config_snapshot",
    "sizeof_stage_frame",
    "sizeof_compensation_params",
    "sizeof_compensation_result",
    "sizeof_controller_config",
    "sizeof_controller_event",
    "sizeof_controller_output",
    "sizeof_controller_context",
    "sizeof_stage_feature_params",
    "sizeof_model_registry",
    "sizeof_ranging_profile",
    "sizeof_stage_pipeline_input",
    "sizeof_stage_pipeline_output",
)
ABI_INFO_FIELDS = ABI_INFO_SCALAR_FIELDS + ABI_INFO_LAYOUT_FIELDS


class _AuthoritativeAbiInfo(ctypes.Structure):
    """直接按 tof_abi_info_t 读取真实 DLL，避免先信任生产绑定布局。"""

    _fields_ = [(name, ctypes.c_uint32) for name in ABI_INFO_FIELDS]


class _FakeFunction:
    """允许生产绑定设置 argtypes/restype 的内存导出函数。"""

    def __init__(self, callback: Callable[..., Any] | None = None) -> None:
        self.argtypes: Any = None
        self.restype: Any = None
        self._callback = callback

    def __call__(self, *args: Any) -> Any:
        if self._callback is None:
            return 0
        return self._callback(*args)


class _FakeLibrary:
    """只替换 DLL 导出视图；文件身份仍由真实 DLL 路径和 SHA 校验。"""

    def __init__(
        self,
        info: abi12.TofAbiInfo,
        *,
        missing_export: str | None = None,
    ) -> None:
        self._info = _clone_structure(info)
        for name in abi12.Abi12Runtime.REQUIRED_EXPORTS:
            if name == missing_export:
                continue
            callback = self._write_abi_info if name == "tof_get_abi_info" else None
            setattr(self, name, _FakeFunction(callback))

    def _write_abi_info(self, output: Any) -> None:
        ctypes.memmove(
            output,
            ctypes.byref(self._info),
            ctypes.sizeof(self._info),
        )


def _clone_structure(value: Any) -> Any:
    clone = type(value)()
    ctypes.memmove(ctypes.byref(clone), ctypes.byref(value), ctypes.sizeof(value))
    return clone


def _to_binding_info(native: _AuthoritativeAbiInfo) -> abi12.TofAbiInfo:
    info = abi12.TofAbiInfo()
    for name in ABI_INFO_FIELDS:
        setattr(info, name, int(getattr(native, name)))
    return info


def _load_with_fake_info(
    dll_path: Path,
    dll_sha256: str,
    info: abi12.TofAbiInfo,
    *,
    missing_export: str | None = None,
) -> abi12.Abi12Runtime:
    library = _FakeLibrary(info, missing_export=missing_export)

    def loader(requested_path: str) -> _FakeLibrary:
        assert Path(requested_path) == dll_path
        return library

    return abi12.Abi12Runtime.load_for_testing(
        dll_path,
        expected_sha256=dll_sha256,
        loader=loader,
    )


@pytest.fixture(scope="module")
def real_dll_path() -> Path:
    if not REAL_PUBLIC_DLL.is_file():
        pytest.fail(f"ABI 12 真实公共 DLL 不存在: {REAL_PUBLIC_DLL}", pytrace=False)
    return REAL_PUBLIC_DLL.resolve()


@pytest.fixture(scope="module")
def real_dll_sha256(real_dll_path: Path) -> str:
    return hashlib.sha256(real_dll_path.read_bytes()).hexdigest().upper()


@pytest.fixture(scope="module")
def native_abi_info(real_dll_path: Path) -> _AuthoritativeAbiInfo:
    library = ctypes.CDLL(str(real_dll_path))
    function = library.tof_get_abi_info
    function.restype = None
    function.argtypes = [ctypes.POINTER(_AuthoritativeAbiInfo)]
    info = _AuthoritativeAbiInfo()
    function(ctypes.byref(info))
    return info


@pytest.fixture(scope="module")
def real_runtime(
    real_dll_path: Path,
    real_dll_sha256: str,
) -> abi12.Abi12Runtime:
    return abi12.Abi12Runtime.load_for_testing(
        real_dll_path,
        expected_sha256=real_dll_sha256,
    )


def test_binding_constants_match_public_headers() -> None:
    assert abi12.TOF_RANGING_ABI_VERSION == AUTHORITATIVE_VERSIONS["abi_version"]
    assert (
        abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
        == AUTHORITATIVE_VERSIONS["profile_schema_version"]
    )
    assert (
        abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION
        == AUTHORITATIVE_VERSIONS["feature_schema_version"]
    )
    assert (
        abi12.TOF_RANGING_TRACE_SCHEMA_VERSION
        == AUTHORITATIVE_VERSIONS["trace_schema_version"]
    )
    assert abi12.TOF_RANGING_FRAME_SCHEMA_VERSION == AUTHORITATIVE_FRAME_SCHEMA_VERSION
    assert abi12.TOF_RANGING_MAX_SAMPLES == AUTHORITATIVE_CAPACITIES["max_samples"]
    assert (
        abi12.TOF_RANGING_MAX_CANDIDATES
        == AUTHORITATIVE_CAPACITIES["max_candidates"]
    )
    assert (
        abi12.TOF_RANGING_MAX_TRACE_STEPS
        == AUTHORITATIVE_CAPACITIES["max_trace_steps"]
    )
    assert (
        abi12.TOF_RANGING_ACCUM_TRACK_COUNT
        == AUTHORITATIVE_CAPACITIES["max_accum_tracks"]
    )


def test_abi_info_ctypes_shape_matches_public_header() -> None:
    assert ctypes.sizeof(_AuthoritativeAbiInfo) == 204
    assert ctypes.sizeof(abi12.TofAbiInfo) == 204
    assert tuple(name for name, _ in abi12.TofAbiInfo._fields_) == ABI_INFO_FIELDS


@pytest.mark.parametrize(
    ("field", "type_name", "expected_size"),
    CRITICAL_LAYOUTS,
    ids=[item[0] for item in CRITICAL_LAYOUTS],
)
def test_critical_ctypes_sizes_match_public_header(
    field: str,
    type_name: str,
    expected_size: int,
) -> None:
    del field
    assert ctypes.sizeof(getattr(abi12, type_name)) == expected_size


def test_real_dll_reports_authoritative_abi(
    native_abi_info: _AuthoritativeAbiInfo,
) -> None:
    expected = {
        **AUTHORITATIVE_VERSIONS,
        "near_field_schema_version": 1,
        "model_schema_version": 1,
        "pointer_bits": ctypes.sizeof(ctypes.c_void_p) * 8,
        **AUTHORITATIVE_CAPACITIES,
    }
    for field, value in expected.items():
        assert int(getattr(native_abi_info, field)) == value
    for field, _type_name, expected_size in CRITICAL_LAYOUTS:
        assert int(getattr(native_abi_info, field)) == expected_size


def test_real_dll_successful_handshake(
    real_runtime: abi12.Abi12Runtime,
    real_dll_path: Path,
    real_dll_sha256: str,
) -> None:
    identity = real_runtime.identity
    assert real_runtime.path == real_dll_path
    assert real_runtime.sha256 == real_dll_sha256
    assert identity["dll_path"] == str(real_dll_path)
    assert identity["dll_sha256"] == real_dll_sha256
    for field, value in AUTHORITATIVE_VERSIONS.items():
        assert identity[field] == value
    assert identity["frame_schema_version"] == AUTHORITATIVE_FRAME_SCHEMA_VERSION
    for field, value in AUTHORITATIVE_CAPACITIES.items():
        assert identity[field] == value
    for field, _type_name, expected_size in CRITICAL_LAYOUTS:
        assert identity["structure_sizes"][field] == expected_size


def test_wrong_sha256_is_rejected_before_dll_load(
    real_dll_path: Path,
    real_dll_sha256: str,
) -> None:
    replacement = "0" if real_dll_sha256[0] != "0" else "1"
    wrong_sha256 = replacement + real_dll_sha256[1:]
    loader_calls: list[str] = []

    def loader(path: str) -> Any:
        loader_calls.append(path)
        raise AssertionError("SHA 拒绝必须发生在加载 DLL 之前")

    with pytest.raises(abi12.Abi12IdentityError, match="SHA-256"):
        abi12.Abi12Runtime.load(
            real_dll_path,
            expected_sha256=wrong_sha256,
            loader=loader,
        )
    assert loader_calls == []


@pytest.mark.parametrize(
    ("field", "expected"),
    tuple(AUTHORITATIVE_VERSIONS.items()),
    ids=tuple(AUTHORITATIVE_VERSIONS),
)
def test_version_mismatch_is_rejected(
    field: str,
    expected: int,
    native_abi_info: _AuthoritativeAbiInfo,
    real_dll_path: Path,
    real_dll_sha256: str,
) -> None:
    bad_info = _to_binding_info(native_abi_info)
    assert int(getattr(bad_info, field)) == expected
    setattr(bad_info, field, expected + 1)

    with pytest.raises(abi12.Abi12IdentityError, match=field):
        _load_with_fake_info(real_dll_path, real_dll_sha256, bad_info)


@pytest.mark.parametrize(
    "version_field",
    ("input", "identity", "provenance"),
)
def test_real_dll_rejects_frame_schema_version_mismatch(
    version_field: str,
    real_runtime: abi12.Abi12Runtime,
) -> None:
    frame_input = abi12.TofAdapterFrameInput()
    frame_input.struct_size = ctypes.sizeof(abi12.TofAdapterFrameInput)
    frame_input.frame_schema_version = AUTHORITATIVE_FRAME_SCHEMA_VERSION
    frame_input.identity.struct_size = ctypes.sizeof(abi12.TofFrameIdentity)
    frame_input.identity.frame_schema_version = AUTHORITATIVE_FRAME_SCHEMA_VERSION
    frame_input.provenance.struct_size = ctypes.sizeof(abi12.TofFrameProvenance)
    frame_input.provenance.frame_schema_version = AUTHORITATIVE_FRAME_SCHEMA_VERSION

    if version_field == "input":
        frame_input.frame_schema_version += 1
    elif version_field == "identity":
        frame_input.identity.frame_schema_version += 1
    else:
        frame_input.provenance.frame_schema_version += 1

    envelope = abi12.TofFrameEnvelope()
    ctypes.memset(ctypes.byref(envelope), 0xA5, ctypes.sizeof(envelope))
    input_before = ctypes.string_at(ctypes.byref(frame_input), ctypes.sizeof(frame_input))

    status = int(
        real_runtime.unsafe_test_library().tof_adapt_i2_frame(
            ctypes.byref(frame_input),
            ctypes.byref(envelope),
        )
    )

    assert status == TOF_STATUS_ABI_MISMATCH
    assert ctypes.string_at(ctypes.byref(frame_input), ctypes.sizeof(frame_input)) == input_before
    assert ctypes.string_at(ctypes.byref(envelope), ctypes.sizeof(envelope)) == bytes(
        ctypes.sizeof(envelope)
    )


def test_required_export_list_contains_public_production_chain() -> None:
    assert MINIMUM_REQUIRED_EXPORTS <= set(abi12.Abi12Runtime.REQUIRED_EXPORTS)


@pytest.mark.parametrize(
    "missing_export",
    tuple(abi12.Abi12Runtime.REQUIRED_EXPORTS),
)
def test_missing_required_export_is_rejected(
    missing_export: str,
    native_abi_info: _AuthoritativeAbiInfo,
    real_dll_path: Path,
    real_dll_sha256: str,
) -> None:
    valid_info = _to_binding_info(native_abi_info)

    with pytest.raises(abi12.Abi12ExportError, match=missing_export):
        _load_with_fake_info(
            real_dll_path,
            real_dll_sha256,
            valid_info,
            missing_export=missing_export,
        )


def test_pointer_bits_mismatch_is_rejected(
    native_abi_info: _AuthoritativeAbiInfo,
    real_dll_path: Path,
    real_dll_sha256: str,
) -> None:
    bad_info = _to_binding_info(native_abi_info)
    host_pointer_bits = ctypes.sizeof(ctypes.c_void_p) * 8
    assert int(bad_info.pointer_bits) == host_pointer_bits
    bad_info.pointer_bits = 32 if host_pointer_bits != 32 else 64

    with pytest.raises(abi12.Abi12IdentityError, match="pointer_bits"):
        _load_with_fake_info(real_dll_path, real_dll_sha256, bad_info)


@pytest.mark.parametrize(
    ("field", "expected"),
    tuple(AUTHORITATIVE_CAPACITIES.items()),
    ids=tuple(AUTHORITATIVE_CAPACITIES),
)
def test_capacity_mismatch_is_rejected(
    field: str,
    expected: int,
    native_abi_info: _AuthoritativeAbiInfo,
    real_dll_path: Path,
    real_dll_sha256: str,
) -> None:
    bad_info = _to_binding_info(native_abi_info)
    assert int(getattr(bad_info, field)) == expected
    setattr(bad_info, field, expected + 1)

    with pytest.raises(abi12.Abi12IdentityError, match=field):
        _load_with_fake_info(real_dll_path, real_dll_sha256, bad_info)


@pytest.mark.parametrize(
    ("field", "type_name", "expected_size"),
    CRITICAL_LAYOUTS,
    ids=[item[0] for item in CRITICAL_LAYOUTS],
)
def test_critical_ctypes_size_mismatch_is_rejected(
    field: str,
    type_name: str,
    expected_size: int,
    native_abi_info: _AuthoritativeAbiInfo,
    real_dll_path: Path,
    real_dll_sha256: str,
) -> None:
    bad_info = _to_binding_info(native_abi_info)
    assert ctypes.sizeof(getattr(abi12, type_name)) == expected_size
    assert int(getattr(bad_info, field)) == expected_size
    setattr(bad_info, field, expected_size + ctypes.sizeof(ctypes.c_uint32))

    with pytest.raises(abi12.Abi12IdentityError, match=field):
        _load_with_fake_info(real_dll_path, real_dll_sha256, bad_info)
