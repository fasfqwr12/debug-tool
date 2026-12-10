"""把已冻结的统一 ToF Profile 导出为固件可编译的只读 C99 候选包。

导出器只接受同时通过外部 SHA-256、CRC32 和 ProfileVersion 校验的 Profile 快照，
并再次物化 ABI12 运行图。它不会复制桌面 ctypes 的原始结构体字节：MCU 和桌面
的指针宽度、对齐及 sizeof 可能不同。生成的 C99 文件逐字段重建结构体，并让
ParameterBlock 指向静态只读 payload 对象。

本服务只在内存返回候选文件、Manifest 和人工安装说明。它不写固件工程、不连接
设备、不移动滑台、不写正式数据库、不写 Flash，也不提升 T1/V1/F1 或发布资格。
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import tempfile
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import abi12
from .profile_contract import ProductMode, ProfileContent
from .profile_snapshot_io import import_profile_snapshot_content
from .runtime_profile_materializer import (
    _assert_public_i2_s1_identity,
    materialize_runtime_profile,
)


FIRMWARE_PROFILE_EXPORT_SCHEMA_VERSION = 2
FIRMWARE_PROFILE_EXPORT_GENERATOR_VERSION = "1.2.0"
FIRMWARE_PROFILE_DIAGNOSTIC_SCOPE = "H1_DIAGNOSTIC_ONLY"
FIRMWARE_PROFILE_INSTALL_SCOPE = "GIT_COPY_ONLY"
FIRMWARE_PROFILE_INSTALL_SCHEMA_VERSION = 1
FIRMWARE_PROFILE_REVIEW_DECISION = "APPROVED_FOR_READ_ONLY_FIRMWARE_PROVIDER"
FIRMWARE_PROFILE_REVIEW_CONFIRMATION = (
    "我已核对目标、Profile SHA-256、CRC32 和版本，并批准安装只读固件 Provider"
)


class FirmwareProfileExportError(ValueError):
    """Profile 身份、目标映射或无指针 C99 物化失败时的失败关闭错误。"""


@dataclass(frozen=True)
class _TargetSpec:
    """一个目标固件的产品模式、弱 Hook 覆盖符号和生成文件名。"""

    key: str
    label: str
    product_mode: ProductMode
    provider_symbol: str
    provider_header: str
    header_name: str
    source_name: str
    data_name: str
    manifest_name: str
    install_dir: str
    project_file: str
    project_source_path: str


@dataclass(frozen=True)
class _PayloadArtifact:
    """一个 ParameterBlock 的静态 C 载荷及其经运行图复验的身份。"""

    path: str
    symbol: str
    c_type: str
    section_id: int
    schema_version: int
    payload_size: int
    payload_crc32: int
    value: ctypes.Structure


@dataclass(frozen=True)
class _ReviewApproval:
    """人工审核记录；必须与请求及导入后的 Profile 三重身份完全一致。"""

    schema_version: int
    decision: str
    confirmation: str
    reviewer: str
    reviewed_at_utc: str
    profile_sha256: str
    profile_crc32: int
    profile_version: int


_TARGETS: dict[str, _TargetSpec] = {
    "i2": _TargetSpec(
        key="i2",
        label="i2 调频固件",
        product_mode=ProductMode.FREQUENCY_TUNED,
        provider_symbol="I2_TofPublicShadow_GetProfile",
        provider_header="I2_Tof_Public_Shadow_Hook.h",
        header_name="tof_ranging_profile_generated_i2.h",
        source_name="tof_ranging_profile_generated_i2.c",
        data_name="tof_ranging_profile_generated_i2_data.inc",
        manifest_name="tof_ranging_profile_generated_i2.manifest.json",
        install_dir=(
            "E:/tof/weiyingi2/MCU_研发_YUAN_F_9501-000-02171_MCU/"
            "components/Measuring/tof_ranging_profile_generated_i2"
        ),
        project_file=(
            "E:/tof/weiyingi2/MCU_研发_YUAN_F_9501-000-02171_MCU/"
            "bsp/GD32F150/project.uvprojx"
        ),
        project_source_path=(
            r"..\..\components\Measuring\tof_ranging_profile_generated_i2"
            r"\tof_ranging_profile_generated_i2.c"
        ),
    ),
    "j58": _TargetSpec(
        key="j58",
        label="J58 调压固件",
        product_mode=ProductMode.VOLTAGE_TUNED,
        provider_symbol="J58_TofPublicShadow_GetProfile",
        provider_header="J58_Tof_Public_Shadow_Hook.h",
        header_name="tof_ranging_profile_generated_j58.h",
        source_name="tof_ranging_profile_generated_j58.c",
        data_name="tof_ranging_profile_generated_j58_data.inc",
        manifest_name="tof_ranging_profile_generated_j58.manifest.json",
        install_dir=(
            "E:/tof/ruanjianshenzhenxuexi/J58C0/J51GE_DF_mcu_project_20240826/"
            "components/Measuring/tof_ranging_profile_generated_j58"
        ),
        project_file=(
            "E:/tof/ruanjianshenzhenxuexi/J58C0/J51GE_DF_mcu_project_20240826/"
            "Template/Keil_project/Project.uvprojx"
        ),
        project_source_path=(
            r"..\..\components\Measuring\tof_ranging_profile_generated_j58"
            r"\tof_ranging_profile_generated_j58.c"
        ),
    ),
}


# 公共 C typedef 映射。生成器按该映射输出具名 C99 初始化器，绝不把 ctypes 外层
# 的原始字节或指针数值写进 MCU 文件。
_C_STRUCT_NAMES: dict[type[ctypes.Structure], str] = {
    abi12.TofParameterBlock: "tof_parameter_block_t",
    abi12.TofStagePolicyLinearV1Params: "tof_stage_policy_linear_v1_params_t",
    abi12.TofStagePolicyIndependentGatesV1Params: (
        "tof_stage_policy_independent_gates_v1_params_t"
    ),
    abi12.TofStagePolicy: "tof_stage_policy_t",
    abi12.TofLegacyI2WaveParams: "tof_legacy_i2_wave_params_t",
    abi12.TofPublicWaveV1Params: "tof_public_wave_v1_params_t",
    abi12.TofWaveParams: "tof_wave_params_t",
    abi12.TofLegacyI2SignalParams: "tof_legacy_i2_signal_params_t",
    abi12.TofSignalParams: "tof_signal_params_t",
    abi12.TofLegacyI2AccumParams: "tof_legacy_i2_accum_params_t",
    abi12.TofAccumParams: "tof_accum_params_t",
    abi12.TofLegacyI2RefineParams: "tof_legacy_i2_refine_params_t",
    abi12.TofRefineParams: "tof_refine_params_t",
    abi12.TofStageConfigSnapshot: "tof_stage_config_snapshot_t",
    abi12.TofNearFieldParams: "tof_near_field_params_t",
    abi12.TofEnvironmentPrefixScatterParams: "tof_environment_prefix_scatter_params_t",
    abi12.TofEnvironmentParams: "tof_environment_params_t",
    abi12.TofDistanceRouteKey: "tof_distance_route_key_t",
    abi12.TofDistanceModelKey: "tof_distance_model_key_t",
    abi12.TofLegacyI2DistanceParams: "tof_legacy_i2_distance_params_t",
    abi12.TofPublicI2DistanceV1Params: "tof_public_i2_distance_v1_params_t",
    abi12.TofJ58V2Energy6xfitParams: "tof_j58_v2_energy6xfit_params_t",
    abi12.TofModelProfile: "tof_model_profile_t",
    abi12.TofStageFeatureParams: "tof_stage_feature_params_t",
    abi12.TofModelRegistry: "tof_model_registry_t",
    abi12.TofLegacyI2CompensationBucket: "tof_legacy_i2_compensation_bucket_t",
    abi12.TofLegacyI2CompensationParams: "tof_legacy_i2_compensation_params_t",
    abi12.TofExplicitPassthroughCompensationParams: "tof_explicit_passthrough_compensation_params_t",
    abi12.TofCompensationParams: "tof_compensation_params_t",
    abi12.TofRangingProfile: "tof_ranging_profile_t",
}


# section_id 唯一决定 ParameterBlock 指向哪种无指针 C 载荷。未知 section 不能
# 降级为裸字节数组，否则会重新引入 ABI、端序和字段语义漂移风险。
_PAYLOAD_TYPES: dict[int, tuple[str, type[ctypes.Structure]]] = {
    0x53545031: ("tof_stage_policy_linear_v1_params_t", abi12.TofStagePolicyLinearV1Params),
    0x53544732: (
        "tof_stage_policy_independent_gates_v1_params_t",
        abi12.TofStagePolicyIndependentGatesV1Params,
    ),
    0x49325756: ("tof_legacy_i2_wave_params_t", abi12.TofLegacyI2WaveParams),
    0x50575631: ("tof_public_wave_v1_params_t", abi12.TofPublicWaveV1Params),
    0x49325347: ("tof_legacy_i2_signal_params_t", abi12.TofLegacyI2SignalParams),
    0x55534731: ("tof_unified_signal_threshold_params_t", abi12.TofLegacyI2SignalParams),
    0x49324143: ("tof_legacy_i2_accum_params_t", abi12.TofLegacyI2AccumParams),
    0x49325246: ("tof_legacy_i2_refine_params_t", abi12.TofLegacyI2RefineParams),
    0x454E5631: ("tof_environment_prefix_scatter_params_t", abi12.TofEnvironmentPrefixScatterParams),
    0x49324453: ("tof_legacy_i2_distance_params_t", abi12.TofLegacyI2DistanceParams),
    0x50493231: ("tof_public_i2_distance_v1_params_t", abi12.TofPublicI2DistanceV1Params),
    0x4A365846: ("tof_j58_v2_energy6xfit_params_t", abi12.TofJ58V2Energy6xfitParams),
    0x49324350: ("tof_legacy_i2_compensation_params_t", abi12.TofLegacyI2CompensationParams),
    0x50544331: ("tof_explicit_passthrough_compensation_params_t", abi12.TofExplicitPassthroughCompensationParams),
}

_UNSIGNED_TYPES = {
    ctypes.c_ubyte, ctypes.c_uint8, ctypes.c_ushort, ctypes.c_uint16,
    ctypes.c_uint, ctypes.c_uint32, ctypes.c_ulong, ctypes.c_ulonglong,
    ctypes.c_uint64,
}
_SIGNED_TYPES = {
    ctypes.c_byte, ctypes.c_int8, ctypes.c_short, ctypes.c_int16,
    ctypes.c_int, ctypes.c_int32, ctypes.c_long, ctypes.c_longlong,
    ctypes.c_int64,
}


def _require_exact_mapping(value: object, path: str, fields: set[str]) -> Mapping[str, Any]:
    """发布请求拒绝未知字段，避免入口被悄悄扩展为文件或设备写操作。"""

    if not isinstance(value, Mapping):
        raise FirmwareProfileExportError(f"{path} 必须是对象")
    keys = set(value.keys())
    if keys != fields:
        unknown = sorted(str(item) for item in keys - fields)
        missing = sorted(fields - keys)
        detail: list[str] = []
        if unknown:
            detail.append("未知字段=" + ",".join(unknown))
        if missing:
            detail.append("缺少字段=" + ",".join(missing))
        raise FirmwareProfileExportError(f"{path} 字段不精确：{'；'.join(detail)}")
    return value


def _parse_request(source: str | bytes | bytearray | Mapping[str, Any]) -> Mapping[str, Any]:
    """解析唯一内存请求；不接受输出目录、设备地址或 Flash 操作字段。"""

    if isinstance(source, str):
        try:
            raw = json.loads(source)
        except json.JSONDecodeError as exc:
            raise FirmwareProfileExportError(f"请求 JSON 无法解析：{exc}") from exc
    elif isinstance(source, (bytes, bytearray)):
        try:
            raw = json.loads(bytes(source).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FirmwareProfileExportError(f"请求 JSON 无法解析：{exc}") from exc
    else:
        raw = source
    request = _require_exact_mapping(
        raw,
        "request",
        {
            "schema_version", "target", "profile_snapshot_json", "expected_sha256",
            "expected_crc32", "expected_profile_version", "review",
        },
    )
    if request["schema_version"] != FIRMWARE_PROFILE_EXPORT_SCHEMA_VERSION:
        raise FirmwareProfileExportError(
            f"request.schema_version 只支持 {FIRMWARE_PROFILE_EXPORT_SCHEMA_VERSION}"
        )
    if not isinstance(request["target"], str):
        raise FirmwareProfileExportError("request.target 必须是字符串")
    if not isinstance(request["profile_snapshot_json"], str):
        raise FirmwareProfileExportError("request.profile_snapshot_json 必须是 JSON 文本")
    if not isinstance(request["expected_sha256"], str) or not re.fullmatch(
        r"[0-9A-Fa-f]{64}", request["expected_sha256"]
    ):
        raise FirmwareProfileExportError("request.expected_sha256 必须是 64 位 SHA-256")
    for field in ("expected_crc32", "expected_profile_version"):
        value = request[field]
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise FirmwareProfileExportError(f"request.{field} 必须是非负整数")
    if request["expected_profile_version"] == 0:
        raise FirmwareProfileExportError("request.expected_profile_version 必须大于零")
    return request


def _parse_review(
    value: object,
    request: Mapping[str, Any],
) -> _ReviewApproval:
    """验证人工审核语句、审核人、时间及被审核 Profile 的完整身份。"""

    review = _require_exact_mapping(
        value,
        "request.review",
        {
            "schema_version", "decision", "confirmation", "reviewer",
            "reviewed_at_utc", "profile_sha256", "profile_crc32", "profile_version",
        },
    )
    if review["schema_version"] != FIRMWARE_PROFILE_INSTALL_SCHEMA_VERSION:
        raise FirmwareProfileExportError(
            f"request.review.schema_version 只支持 {FIRMWARE_PROFILE_INSTALL_SCHEMA_VERSION}"
        )
    if review["decision"] != FIRMWARE_PROFILE_REVIEW_DECISION:
        raise FirmwareProfileExportError("request.review.decision 未批准只读固件 Provider")
    if review["confirmation"] != FIRMWARE_PROFILE_REVIEW_CONFIRMATION:
        raise FirmwareProfileExportError("request.review.confirmation 与固定人工确认文本不一致")
    reviewer = review["reviewer"]
    if not isinstance(reviewer, str) or not reviewer.strip() or len(reviewer.strip()) > 128:
        raise FirmwareProfileExportError("request.review.reviewer 必须是 1 至 128 字符的审核人标识")
    reviewed_at = review["reviewed_at_utc"]
    if not isinstance(reviewed_at, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", reviewed_at
    ):
        raise FirmwareProfileExportError("request.review.reviewed_at_utc 必须是 UTC 秒级时间")
    try:
        parsed_time = datetime.fromisoformat(reviewed_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise FirmwareProfileExportError("request.review.reviewed_at_utc 不是有效时间") from exc
    if parsed_time.tzinfo != timezone.utc:
        raise FirmwareProfileExportError("request.review.reviewed_at_utc 必须使用 UTC")
    profile_sha256 = review["profile_sha256"]
    if not isinstance(profile_sha256, str) or not re.fullmatch(
        r"[0-9A-Fa-f]{64}", profile_sha256
    ):
        raise FirmwareProfileExportError("request.review.profile_sha256 必须是 64 位 SHA-256")
    for field in ("profile_crc32", "profile_version"):
        field_value = review[field]
        if isinstance(field_value, bool) or not isinstance(field_value, int) or field_value < 0:
            raise FirmwareProfileExportError(f"request.review.{field} 必须是非负整数")
    if review["profile_version"] == 0:
        raise FirmwareProfileExportError("request.review.profile_version 必须大于零")
    if profile_sha256.upper() != str(request["expected_sha256"]).upper():
        raise FirmwareProfileExportError("人工审核 SHA-256 与请求预期身份不一致")
    if review["profile_crc32"] != request["expected_crc32"]:
        raise FirmwareProfileExportError("人工审核 CRC32 与请求预期身份不一致")
    if review["profile_version"] != request["expected_profile_version"]:
        raise FirmwareProfileExportError("人工审核 ProfileVersion 与请求预期身份不一致")
    return _ReviewApproval(
        schema_version=int(review["schema_version"]),
        decision=str(review["decision"]),
        confirmation=str(review["confirmation"]),
        reviewer=reviewer.strip(),
        reviewed_at_utc=reviewed_at,
        profile_sha256=profile_sha256.upper(),
        profile_crc32=int(review["profile_crc32"]),
        profile_version=int(review["profile_version"]),
    )


def _target_spec(value: str) -> _TargetSpec:
    """目标不从 Profile 自动猜测，防止把调频包安装到调压固件或反向安装。"""

    try:
        return _TARGETS[value.strip().lower()]
    except KeyError as exc:
        raise FirmwareProfileExportError("target 只能是 i2 或 j58") from exc


def _iter_parameter_blocks(profile: abi12.TofRangingProfile) -> tuple[tuple[str, abi12.TofParameterBlock], ...]:
    """按公共运行图固定顺序枚举全部 ParameterBlock，路径与输出 C 字段一一对应。"""

    rows: list[tuple[str, abi12.TofParameterBlock]] = []
    for stage in range(3):
        rows.append((f"profile.stage_policies[{stage}].parameters", profile.stage_policies[stage].parameters))
    rows.append(("profile.wave_params.parameters", profile.wave_params.parameters))
    for name in ("signal_params", "accum_params", "refine_params", "environment_params"):
        values = getattr(profile, name)
        for stage in range(3):
            rows.append((f"profile.{name}[{stage}].parameters", values[stage].parameters))
    for index in range(abi12.TOF_RANGING_MAX_MODEL_PROFILES):
        rows.append((f"profile.model_registry.items[{index}].parameters", profile.model_registry.items[index].parameters))
    rows.append(("profile.compensation_params.parameters", profile.compensation_params.parameters))
    return tuple(rows)


def _payload_symbol(target: _TargetSpec, path: str) -> str:
    """把固定运行图路径变成唯一 C 标识符，不拼接任意调用方文本。"""

    suffix = re.sub(r"[^0-9A-Za-z_]", "_", path)
    suffix = re.sub(r"_+", "_", suffix).strip("_").lower()
    return f"s_tof_profile_{target.key}_{suffix}"


def _collect_payloads(target: _TargetSpec, profile: abi12.TofRangingProfile) -> dict[str, _PayloadArtifact]:
    """提取已物化且防篡改的无指针载荷，重新核对每块 CRC32。"""

    results: dict[str, _PayloadArtifact] = {}
    for path, block in _iter_parameter_blocks(profile):
        payload_size = int(block.payload_size)
        if payload_size == 0:
            if block.payload:
                raise FirmwareProfileExportError(f"{path} 是零长度载荷却有非空指针")
            continue
        if not block.payload:
            raise FirmwareProfileExportError(f"{path} 是非零长度载荷却没有指针")
        try:
            c_type, payload_type = _PAYLOAD_TYPES[int(block.section_id)]
        except KeyError as exc:
            raise FirmwareProfileExportError(
                f"{path} section=0x{int(block.section_id):08X} 没有固件 C99 映射"
            ) from exc
        if ctypes.sizeof(payload_type) != payload_size:
            raise FirmwareProfileExportError(
                f"{path} payload_size 与 {payload_type.__name__} ABI 长度不一致"
            )
        payload_bytes = ctypes.string_at(block.payload, payload_size)
        crc32 = zlib.crc32(payload_bytes) & 0xFFFFFFFF
        if crc32 != int(block.payload_crc32):
            raise FirmwareProfileExportError(f"{path} payload CRC32 与 ParameterBlock 不一致")
        results[path] = _PayloadArtifact(
            path=path,
            symbol=_payload_symbol(target, path),
            c_type=c_type,
            section_id=int(block.section_id),
            schema_version=int(block.schema_version),
            payload_size=payload_size,
            payload_crc32=crc32,
            value=payload_type.from_buffer_copy(payload_bytes),
        )
    return results


def _c_struct_name(ctype: type[ctypes.Structure], path: str) -> str:
    """查找公共 C typedef；没有精确映射时失败关闭，不猜测字段布局。"""

    try:
        return _C_STRUCT_NAMES[ctype]
    except KeyError as exc:
        raise FirmwareProfileExportError(
            f"{path} ctypes 类型 {ctype.__name__} 没有公共 C typedef 映射"
        ) from exc


def _is_array_type(ctype: object) -> bool:
    return isinstance(ctype, type) and issubclass(ctype, ctypes.Array)


def _is_structure_type(ctype: object) -> bool:
    return isinstance(ctype, type) and issubclass(ctype, ctypes.Structure)


def _scalar_literal(ctype: object, value: Any, path: str) -> str:
    """把固定宽度整数转换为 C99 常量；指针字段只能由专门分支处理。"""

    if ctype in _UNSIGNED_TYPES:
        number = int(value)
        if number < 0:
            raise FirmwareProfileExportError(f"{path} 无符号字段出现负数")
        if number > 0xFFFFFFFF:
            return f"0x{number:X}ULL"
        return f"0x{number:X}UL" if number > 65535 else f"{number}U"
    if ctype in _SIGNED_TYPES:
        return f"{int(value)}L"
    raise FirmwareProfileExportError(f"{path} 使用了不支持的 ctypes scalar 类型 {ctype}")


def _render_array(value: Any, ctype: type[ctypes.Array], path: str, level: int, payloads: Mapping[str, _PayloadArtifact]) -> str:
    """递归输出固定长度数组；标量数组保持紧凑，结构数组保留字段审阅性。"""

    element_type = ctype._type_
    length = ctype._length_
    if len(value) != length:
        raise FirmwareProfileExportError(f"{path} 数组长度漂移")
    if element_type in _UNSIGNED_TYPES or element_type in _SIGNED_TYPES:
        return "{ " + ", ".join(
            _scalar_literal(element_type, value[index], f"{path}[{index}]")
            for index in range(length)
        ) + " }"
    indent = "    " * level
    lines = ["{"]
    for index in range(length):
        rendered = _render_value(value[index], element_type, f"{path}[{index}]", level + 1, payloads)
        lines.append(f"{indent}    {rendered},")
    lines.append(f"{indent}}}")
    return "\n".join(lines)


def _render_parameter_block(value: abi12.TofParameterBlock, path: str, level: int, payloads: Mapping[str, _PayloadArtifact]) -> str:
    """用静态 payload 符号重建 ParameterBlock，绝不输出桌面 void 指针数值。"""

    indent = "    " * level
    artifact = payloads.get(path)
    if int(value.payload_size) == 0:
        if artifact is not None or value.payload:
            raise FirmwareProfileExportError(f"{path} 空 ParameterBlock 与 payload 索引不一致")
        struct_size = "0U" if int(value.struct_size) == 0 else "(uint32_t)sizeof(tof_parameter_block_t)"
        return "\n".join((
            "{",
            f"{indent}    .struct_size = {struct_size},",
            f"{indent}    .schema_version = {_scalar_literal(ctypes.c_uint32, value.schema_version, path + '.schema_version')},",
            f"{indent}    .section_id = {_scalar_literal(ctypes.c_uint32, value.section_id, path + '.section_id')},",
            f"{indent}    .payload_size = 0U,",
            f"{indent}    .payload_crc32 = 0U,",
            f"{indent}    .payload = (const void *)0,",
            f"{indent}}}",
        ))
    if artifact is None:
        raise FirmwareProfileExportError(f"{path} 缺少静态 payload artifact")
    if int(value.section_id) != artifact.section_id or int(value.payload_crc32) != artifact.payload_crc32:
        raise FirmwareProfileExportError(f"{path} ParameterBlock 身份在生成前漂移")
    return "\n".join((
        "{",
        f"{indent}    .struct_size = (uint32_t)sizeof(tof_parameter_block_t),",
        f"{indent}    .schema_version = {_scalar_literal(ctypes.c_uint32, value.schema_version, path + '.schema_version')},",
        f"{indent}    .section_id = {_scalar_literal(ctypes.c_uint32, value.section_id, path + '.section_id')},",
        f"{indent}    .payload_size = (uint32_t)sizeof({artifact.symbol}),",
        f"{indent}    .payload_crc32 = {_scalar_literal(ctypes.c_uint32, value.payload_crc32, path + '.payload_crc32')},",
        f"{indent}    .payload = (const void *)&{artifact.symbol},",
        f"{indent}}}",
    ))


def _render_value(value: Any, ctype: object, path: str, level: int, payloads: Mapping[str, _PayloadArtifact]) -> str:
    """递归生成具名 C99 初始化器，目标端重新计算每个非零 struct_size。"""

    if _is_array_type(ctype):
        return _render_array(value, ctype, path, level, payloads)
    if _is_structure_type(ctype):
        if ctype is abi12.TofParameterBlock:
            return _render_parameter_block(value, path, level, payloads)
        c_name = _c_struct_name(ctype, path)
        indent = "    " * level
        lines = ["{"]
        for field_name, field_type in ctype._fields_:
            field_value = getattr(value, field_name)
            field_path = f"{path}.{field_name}"
            if field_name == "struct_size" and int(field_value) != 0:
                rendered = f"(uint32_t)sizeof({c_name})"
            else:
                rendered = _render_value(field_value, field_type, field_path, level + 1, payloads)
            lines.append(f"{indent}    .{field_name} = {rendered},")
        lines.append(f"{indent}}}")
        return "\n".join(lines)
    return _scalar_literal(ctype, value, path)


def _stage_config_manifest_rows(
    profile: ProfileContent, runtime_profile: abi12.TofRangingProfile
) -> list[dict[str, Any]]:
    """冻结三段配置身份；空 hash、错阶段或错版本一律禁止生成固件包。"""

    rows: list[dict[str, Any]] = []
    for stage_id in range(3):
        stage = runtime_profile.stage_configs[stage_id]
        stage_hash = bytes(stage.stage_config_hash)
        if (
            int(stage.struct_size) != ctypes.sizeof(stage)
            or int(stage.schema_version) != abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION
            or int(stage.stage_id) != stage_id
            or int(stage.profile_version) != profile.profile_version
        ):
            raise FirmwareProfileExportError(
                f"stage_configs[{stage_id}] 布局、阶段或 ProfileVersion 不完整"
            )
        if not any(stage_hash):
            raise FirmwareProfileExportError(
                f"stage_configs[{stage_id}].stage_config_hash 不得为全零"
            )
        raw = ctypes.string_at(ctypes.addressof(stage), ctypes.sizeof(stage))
        rows.append(
            {
                "stage_id": stage_id,
                "profile_version": int(stage.profile_version),
                "stage_config_hash": stage_hash.hex().upper(),
                "stage_config_crc32": zlib.crc32(raw) & 0xFFFFFFFF,
                "schema_version": int(stage.schema_version),
                "struct_size_desktop": ctypes.sizeof(stage),
                "target_size_expression": "sizeof(tof_stage_config_snapshot_t)",
            }
        )
    return rows


def _c_u8_initializer(raw: bytes) -> str:
    """把摘要输出为固定长度只读 U8 初始化器，不经过字符串编码。"""

    return "{ " + ", ".join(f"0x{item:02X}U" for item in raw) + " }"


def _render_header(
    target: _TargetSpec,
    profile: ProfileContent,
    runtime_profile: abi12.TofRangingProfile,
) -> str:
    """生成目标专属头；同名强 provider 只覆盖对应 Shadow Hook 的弱空实现。"""

    guard = f"TOF_RANGING_PROFILE_GENERATED_{target.key.upper()}_H"
    macro = f"TOF_RANGING_PROFILE_GENERATED_TARGET_{target.key.upper()}"
    stage_rows = _stage_config_manifest_rows(profile, runtime_profile)
    return f'''/* @generated：统一 ToF 上位机生成，禁止手工修改参数。 */
/* 本头只声明只读 Provider 身份，不提供默认 Profile 或可写参数入口。 */
/* 输入 Profile SHA-256：{profile.content_sha256}。 */
/* 目标固件：{target.label}；候选只用于编译和 Shadow 准入，不写 Flash。 */
#ifndef {guard}
#define {guard}

/* 公共结构、固定宽度类型和版本常量必须来自同一 ABI12 头文件。 */
#include "tof_ranging_profile.h"

/* 目标宏阻止同一工程误装另一产品模式的生成包。 */
#define {macro} 1U
/* ProfileVersion、内容 CRC32 和 SHA-256 共同绑定审核对象。 */
#define TOF_RANGING_PROFILE_GENERATED_PROFILE_VERSION {profile.profile_version}U
#define TOF_RANGING_PROFILE_GENERATED_PROFILE_CRC32 {profile.content_crc32}UL
#define TOF_RANGING_PROFILE_GENERATED_PROFILE_SHA256_HEX "{profile.content_sha256}"
/* 三段配置 hash 不得为零；CRC32 绑定桌面物化快照，供 Manifest 追溯。 */
#define TOF_RANGING_PROFILE_GENERATED_S0_CONFIG_SHA256_HEX "{stage_rows[0]["stage_config_hash"]}"
#define TOF_RANGING_PROFILE_GENERATED_S1_CONFIG_SHA256_HEX "{stage_rows[1]["stage_config_hash"]}"
#define TOF_RANGING_PROFILE_GENERATED_S2_CONFIG_SHA256_HEX "{stage_rows[2]["stage_config_hash"]}"
#define TOF_RANGING_PROFILE_GENERATED_S0_CONFIG_CRC32 {stage_rows[0]["stage_config_crc32"]}UL
#define TOF_RANGING_PROFILE_GENERATED_S1_CONFIG_CRC32 {stage_rows[1]["stage_config_crc32"]}UL
#define TOF_RANGING_PROFILE_GENERATED_S2_CONFIG_CRC32 {stage_rows[2]["stage_config_crc32"]}UL

/* 返回静态只读候选；身份或字段自检失败时返回空指针并保持失败关闭。 */
const tof_ranging_profile_t *{target.provider_symbol}(void);
/* 只借用同一 Profile 内的 S0/S1/S2；非法阶段或 Profile 失效返回空指针。 */
const tof_stage_config_snapshot_t *{target.provider_symbol}StageConfig(uint8_t stage_id);
/* 以下身份接口只用于 Trace、人工核对和安装审计，不代表物理性能通过。 */
const char *{target.provider_symbol}Sha256(void);
uint32_t {target.provider_symbol}Version(void);
uint32_t {target.provider_symbol}ContentCrc32(void);

/* 结束头文件；生成包必须与同目录 C/INC/Manifest 成套安装。 */
#endif /* {guard} */
'''


def _render_data_include(target: _TargetSpec, profile: ProfileContent, runtime_profile: abi12.TofRangingProfile, payloads: Mapping[str, _PayloadArtifact]) -> str:
    """生成仅被同名 C 文件包含的静态数据图，所有 payload 均为 const。"""

    lines = [
        "/* @generated: 只读参数数据；不要手工编辑，也不要复制桌面指针。 */",
        f"/* target={target.key}; profile_sha256={profile.content_sha256}; profile_version={profile.profile_version} */",
        "",
    ]
    for artifact in payloads.values():
        rendered = _render_value(artifact.value, type(artifact.value), f"payload.{artifact.path}", 0, {})
        lines.extend((
            f"/* {artifact.path}: section=0x{artifact.section_id:08X}, schema={artifact.schema_version}, crc32={artifact.payload_crc32} */",
            f"static const {artifact.c_type} {artifact.symbol} =",
            f"{rendered};",
            "",
        ))
    profile_symbol = f"s_tof_ranging_profile_generated_{target.key}"
    rendered_profile = _render_value(runtime_profile, abi12.TofRangingProfile, "profile", 0, payloads)
    lines.extend((
        "/* 外层 Profile 只读；每个 ParameterBlock 都指向本文件内静态 payload。 */",
        f"static const tof_ranging_profile_t {profile_symbol} =",
        f"{rendered_profile};",
        "",
    ))
    return "\n".join(lines)


def _render_source(
    target: _TargetSpec,
    profile: ProfileContent,
    runtime_profile: abi12.TofRangingProfile,
) -> str:
    """生成唯一强 provider 定义；Shadow 默认关闭时不会改变旧测距业务链。"""

    profile_symbol = f"s_tof_ranging_profile_generated_{target.key}"
    profile_hash = _c_u8_initializer(bytes.fromhex(profile.content_sha256))
    stage_hashes = [
        _c_u8_initializer(bytes(runtime_profile.stage_configs[index].stage_config_hash))
        for index in range(3)
    ]
    return f'''/* @generated：统一 ToF 上位机生成，禁止手工修改参数或摘要。 */
/* 候选身份：SHA-256={profile.content_sha256}，version={profile.profile_version}。 */
/* 本文件只提供 const Profile；不写 Flash、不访问设备，也不持有可写状态。 */
/* 只有审核身份匹配的四件套进入 {target.label} 后，才覆盖弱空 Provider。 */
#include "{target.header_name}"

/* 数据文件只在本编译单元展开，ParameterBlock 指针始终指向静态只读对象。 */
#include "{target.data_name}"

/* 期望 Profile 摘要来自审核快照；运行时逐字节核对，禁止只比前缀。 */
static const uint8_t s_expected_profile_hash[TOF_RANGING_HASH_BYTES] = {profile_hash};
/* 每段使用独立配置摘要，防止 S0/S1/S2 被错序安装或局部替换。 */
static const uint8_t s_expected_stage_hash[3][TOF_RANGING_HASH_BYTES] =
{{
    {stage_hashes[0]},
    {stage_hashes[1]},
    {stage_hashes[2]}
}};

/* 二进制摘要不能按 C 字符串处理；固定比较完整 32 字节。 */
static uint8_t tof_generated_hash_equal(const uint8_t *left, const uint8_t *right)
{{
    uint32_t index;
    /* 空地址不能表示合法摘要，调用方必须失败关闭。 */
    if ((left == (const uint8_t *)0) || (right == (const uint8_t *)0))
    {{
        return 0U;
    }}
    /* 不提前接受共同前缀，任一字节不同都拒绝候选。 */
    for (index = 0U; index < TOF_RANGING_HASH_BYTES; ++index)
    {{
        if (left[index] != right[index])
        {{
            return 0U;
        }}
    }}
    /* 全长完全一致才允许继续公共 ProfileProvider 准入。 */
    return 1U;
}}

/* 本地自检只负责生成身份与布局；公共 ProfileProvider 继续复验全部参数块 CRC。 */
static uint8_t tof_generated_profile_identity_valid(void)
{{
    const tof_ranging_profile_t *profile = &{profile_symbol};
    uint32_t stage_id;
    /* 外层大小、schema、版本和产品模式任一漂移都返回不可用。 */
    if ((profile->struct_size != (uint32_t)sizeof(tof_ranging_profile_t)) ||
        (profile->schema_version != TOF_RANGING_PROFILE_SCHEMA_VERSION) ||
        (profile->profile_version != TOF_RANGING_PROFILE_GENERATED_PROFILE_VERSION) ||
        (profile->product_mode != (tof_product_mode_t){int(target.product_mode)}U))
    {{
        return 0U;
    }}
    /* 外层内容摘要必须与人工审核的 Profile 身份完全一致。 */
    if (tof_generated_hash_equal(profile->profile_hash, s_expected_profile_hash) == 0U)
    {{
        return 0U;
    }}
    /* 三段配置必须属于同一版本、正确阶段，并携带对应的非零审核摘要。 */
    for (stage_id = 0U; stage_id < 3U; ++stage_id)
    {{
        const tof_stage_config_snapshot_t *stage = &profile->stage_configs[stage_id];
        if ((stage->struct_size != (uint32_t)sizeof(tof_stage_config_snapshot_t)) ||
            (stage->schema_version != TOF_RANGING_PROFILE_SCHEMA_VERSION) ||
            (stage->stage_id != (tof_stage_id_t)stage_id) ||
            (stage->profile_version != profile->profile_version) ||
            (tof_generated_hash_equal(stage->stage_config_hash,
                                      s_expected_stage_hash[stage_id]) == 0U))
        {{
            return 0U;
        }}
    }}
    /* 自检通过只表示容器身份一致，不替代 T1/V1/F1 或真实测距验收。 */
    return 1U;
}}

/* 强符号覆盖 Shadow Hook 弱实现；自检失败时仍保持原有空 Provider 语义。 */
const tof_ranging_profile_t *{target.provider_symbol}(void)
{{
    if (tof_generated_profile_identity_valid() == 0U)
    {{
        return (const tof_ranging_profile_t *)0;
    }}
    /* 仅借用静态 const 对象，调用方不得修改或释放。 */
    return &{profile_symbol};
}}

/* 阶段读取必须从已通过同一外层自检的 Profile 派生，禁止平行配置源。 */
const tof_stage_config_snapshot_t *{target.provider_symbol}StageConfig(uint8_t stage_id)
{{
    const tof_ranging_profile_t *profile = {target.provider_symbol}();
    /* 非法阶段或外层身份失败都返回空指针，让公共 Runner 失败关闭。 */
    if ((profile == (const tof_ranging_profile_t *)0) || (stage_id >= 3U))
    {{
        return (const tof_stage_config_snapshot_t *)0;
    }}
    /* 返回值生命周期与静态只读 Profile 相同，不复制可写参数。 */
    return &profile->stage_configs[stage_id];
}}

/* SHA-256 文本只供 Trace 和安装核对，不作为跳段或距离算法输入。 */
const char *{target.provider_symbol}Sha256(void)
{{
    return TOF_RANGING_PROFILE_GENERATED_PROFILE_SHA256_HEX;
}}

/* 版本用于跨端身份追踪；是否可用仍必须调用 GetProfile 完整准入。 */
uint32_t {target.provider_symbol}Version(void)
{{
    return TOF_RANGING_PROFILE_GENERATED_PROFILE_VERSION;
}}

/* 内容 CRC32 绑定上位机规范化快照，不代替目标端 ParameterBlock CRC 校验。 */
uint32_t {target.provider_symbol}ContentCrc32(void)
{{
    return TOF_RANGING_PROFILE_GENERATED_PROFILE_CRC32;
}}
'''


def _file_record(relative_path: str, content: str) -> dict[str, Any]:
    """构造可下载、可核对而不落盘的文件记录。"""

    raw = content.encode("utf-8")
    return {
        "relative_path": relative_path,
        "content": content,
        "sha256": hashlib.sha256(raw).hexdigest().upper(),
        "size_bytes": len(raw),
    }


def _manifest(
    target: _TargetSpec,
    profile: ProfileContent,
    payloads: Mapping[str, _PayloadArtifact],
    source_files: list[dict[str, Any]],
    stage_rows: list[dict[str, Any]],
    review: _ReviewApproval,
) -> dict[str, Any]:
    """生成候选安装清单；明确区分源码生成、编译、烧录和物理验收。"""

    return {
        "schema_version": FIRMWARE_PROFILE_EXPORT_SCHEMA_VERSION,
        "kind": "UNIFIED_TOF_FIRMWARE_PROFILE_C99_CANDIDATE",
        "generator_version": FIRMWARE_PROFILE_EXPORT_GENERATOR_VERSION,
        "candidate_status": "H1_DIAGNOSTIC_GIT_COPY_ONLY_NOT_FLASHED",
        "evidence_scope": FIRMWARE_PROFILE_DIAGNOSTIC_SCOPE,
        "install_scope": FIRMWARE_PROFILE_INSTALL_SCOPE,
        "execution_mode": "PUBLIC_SHADOW",
        "release_policy": "NOT_RELEASE_ELIGIBLE",
        "flash_policy": "PROHIBITED",
        "target": {
            "key": target.key,
            "label": target.label,
            "product_mode": int(target.product_mode),
            "provider_symbol": target.provider_symbol,
            "stage_provider_symbol": target.provider_symbol + "StageConfig",
            "weak_provider_header": target.provider_header,
        },
        "review": {
            "schema_version": review.schema_version,
            "decision": review.decision,
            "confirmation": review.confirmation,
            "reviewer": review.reviewer,
            "reviewed_at_utc": review.reviewed_at_utc,
            "profile_sha256": review.profile_sha256,
            "profile_crc32": review.profile_crc32,
            "profile_version": review.profile_version,
        },
        "profile": {
            "content_sha256": profile.content_sha256,
            "content_crc32": profile.content_crc32,
            "profile_version": profile.profile_version,
            "product_mode": int(profile.product_mode),
            "abi_version": abi12.TOF_RANGING_ABI_VERSION,
            "profile_schema_version": abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION,
            "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
            "provenance_scope": profile.provenance_scope.value,
            "release_policy": profile.release_policy.value,
        },
        "stage_configs": stage_rows,
        "payloads": [
            {
                "path": item.path,
                "symbol": item.symbol,
                "c_type": item.c_type,
                "section_id": f"0x{item.section_id:08X}",
                "schema_version": item.schema_version,
                "desktop_payload_size": item.payload_size,
                "payload_crc32": item.payload_crc32,
                "target_size_expression": f"sizeof({item.symbol})",
            }
            for item in payloads.values()
        ],
        "files": [
            {
                "relative_path": item["relative_path"],
                "sha256": item["sha256"],
                "size_bytes": item["size_bytes"],
            }
            for item in source_files
        ],
        "manual_install_steps": [
            "把 .h、.c 和 _data.inc 放进目标固件 generated 目录；.inc 不能单独加入编译列表。",
            "只把同名 .c 加入对应 Keil target，并确认公共 tof_ranging_core 和 include 路径已经存在。",
            "同名强 provider 覆盖 Hook 的弱 GetProfile；一个 target 不得加入第二个同名 provider。",
            "保持 I2_TOF_PUBLIC_SHADOW_ENABLE/J58_TOF_PUBLIC_SHADOW_ENABLE 默认 0；打开前必须先编译和验证失败关闭。",
            "本包不是 Flash 参数包；不得据此发送设备写命令、写 Flash、烧录或宣布 T1/V1/F1 通过。",
        ],
        "integration": {
            "install_dir": target.install_dir,
            "project_file": target.project_file,
            "project_source_path": target.project_source_path,
            "project_file_modified": False,
            "shadow_hook_wiring_modified": False,
        },
        "safety": {
            "diagnostic_only": True,
            "git_copy_only": True,
            "shadow_only": True,
            "not_release_eligible": True,
            "flash_prohibited": True,
            "in_memory_generation": True,
            "firmware_project_written": False,
            "device_connected": False,
            "slipway_moved": False,
            "capture_started": False,
            "production_database_written": False,
            "flash_written": False,
            "release_eligible": False,
            "qualification": {"T1": "NOT_RUN", "V1": "NOT_RUN", "F1": "NOT_RUN"},
        },
    }


def build_firmware_profile_export(request_source: str | bytes | bytearray | Mapping[str, Any]) -> dict[str, Any]:
    """严格生成 i2 或 J58 的内存只读 C99 Profile 候选包。

    成功只说明同一外部身份快照可物化成 ABI12 运行图，并已转换为无指针、具名
    C99 初始化器。它不证明 ARM 编译、真实 CaptureSnapshot、固件 Trace、T1/V1/F1
    或物理测距性能已经通过。
    """

    request = _parse_request(request_source)
    review = _parse_review(request["review"], request)
    target = _target_spec(str(request["target"]))
    profile = import_profile_snapshot_content(
        request["profile_snapshot_json"],
        expected_sha256=str(request["expected_sha256"]),
        expected_crc32=int(request["expected_crc32"]),
        expected_profile_version=int(request["expected_profile_version"]),
    )
    if profile.product_mode is not target.product_mode:
        raise FirmwareProfileExportError(
            f"target={target.key} 只接受 {target.product_mode.name} Profile，当前为 {profile.product_mode.name}"
        )
    if (
        profile.provenance_scope.value != "SYNTHETIC"
        or profile.release_policy.value != "NEVER"
    ):
        raise FirmwareProfileExportError(
            "当前出口只接受H1诊断SYNTHETIC/NEVER候选，不接受量产Profile"
        )
    if (
        profile.content_sha256.upper() != review.profile_sha256
        or profile.content_crc32 != review.profile_crc32
        or profile.profile_version != review.profile_version
    ):
        raise FirmwareProfileExportError("导入后的完整 Profile 与人工审核身份不一致")

    handle = materialize_runtime_profile(profile)
    handle.assert_integrity()
    runtime_profile = handle.borrow_ctypes_profile()
    for stage in range(3):
        block = runtime_profile.stage_policies[stage].parameters
        if int(block.section_id) != abi12.TOF_PARAMETER_SECTION_STAGE_POLICY_INDEPENDENT_GATES_V1:
            raise FirmwareProfileExportError(
                f"S{stage}不是STG2独立门策略，拒绝生成候选C/H"
            )
    # 导出再次复核已物化运行图，禁止手改生成 .inc 绕过 PWV1 身份链。
    _assert_public_i2_s1_identity(runtime_profile)
    payloads = _collect_payloads(target, runtime_profile)
    if not payloads:
        raise FirmwareProfileExportError("物化运行图没有 ParameterBlock，拒绝生成空 Profile")

    stage_rows = _stage_config_manifest_rows(profile, runtime_profile)
    header = _render_header(target, profile, runtime_profile)
    data = _render_data_include(target, profile, runtime_profile, payloads)
    source = _render_source(target, profile, runtime_profile)
    files = [
        _file_record(target.header_name, header),
        _file_record(target.data_name, data),
        _file_record(target.source_name, source),
    ]
    manifest = _manifest(target, profile, payloads, files, stage_rows, review)
    manifest_text = json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    files.append(_file_record(target.manifest_name, manifest_text))

    return {
        "success": True,
        "schema_version": FIRMWARE_PROFILE_EXPORT_SCHEMA_VERSION,
        "operation": "BUILD_FIRMWARE_PROFILE_EXPORT_IN_MEMORY",
        "status": "H1_DIAGNOSTIC_GIT_COPY_ONLY_EXPORT_READY",
        "evidence_scope": FIRMWARE_PROFILE_DIAGNOSTIC_SCOPE,
        "install_scope": FIRMWARE_PROFILE_INSTALL_SCOPE,
        "execution_mode": "PUBLIC_SHADOW",
        "release_policy": "NOT_RELEASE_ELIGIBLE",
        "flash_policy": "PROHIBITED",
        "target": target.key,
        "target_label": target.label,
        "provider_symbol": target.provider_symbol,
        "stage_provider_symbol": target.provider_symbol + "StageConfig",
        "profile": {
            "content_sha256": profile.content_sha256,
            "content_crc32": profile.content_crc32,
            "profile_version": profile.profile_version,
            "product_mode": int(profile.product_mode),
            "runtime_profile_graph_sha256": handle.runtime_profile_graph_sha256,
            "provenance_scope": profile.provenance_scope.value,
            "release_policy": profile.release_policy.value,
        },
        "generator": {
            "version": FIRMWARE_PROFILE_EXPORT_GENERATOR_VERSION,
            "abi_version": abi12.TOF_RANGING_ABI_VERSION,
            "profile_schema_version": abi12.TOF_RANGING_PROFILE_SCHEMA_VERSION,
            "pointer_bytes_not_serialized": True,
            "target_compiler_sizeof_recomputed": True,
        },
        "files": files,
        "manifest": manifest,
        "payload_count": len(payloads),
        "stage_configs": stage_rows,
        "review": manifest["review"],
        "read_only": True,
        "firmware_project_written": False,
        "device_connected": False,
        "slipway_moved": False,
        "capture_started": False,
        "production_database_written": False,
        "flash_written": False,
        "release_eligible": False,
        "qualification": {"T1": "NOT_RUN", "V1": "NOT_RUN", "F1": "NOT_RUN"},
    }


__all__ = [
    "FIRMWARE_PROFILE_DIAGNOSTIC_SCOPE",
    "FIRMWARE_PROFILE_EXPORT_GENERATOR_VERSION",
    "FIRMWARE_PROFILE_EXPORT_SCHEMA_VERSION",
    "FIRMWARE_PROFILE_INSTALL_SCHEMA_VERSION",
    "FIRMWARE_PROFILE_INSTALL_SCOPE",
    "FIRMWARE_PROFILE_REVIEW_CONFIRMATION",
    "FIRMWARE_PROFILE_REVIEW_DECISION",
    "FirmwareProfileExportError",
    "build_firmware_profile_export",
]
