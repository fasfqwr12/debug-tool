"""权威 ProfileContent 的确定性 JSON 离线快照入口。

本模块只在内存中导出和导入 JSON 文本，不连接设备、不访问数据库，也不执行
Profile 发布或写入。导入端不信任快照携带的摘要：它会按当前正式契约逐层重建
参数块、三段 StageConfig 和模型绑定，再复算 SHA-256、CRC32、大小及版本链。
任何未知结构字段、重复 JSON 键、非法枚举或身份漂移都必须失败关闭。
"""

from __future__ import annotations

import json
from enum import Enum
from os import PathLike
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Mapping, TypeVar

from .frame_contract import StageConfigRecord, StageId
from .profile_contract import (
    CanonicalBlock,
    ContractVersions,
    ModelBinding,
    ModelRoute,
    ProductMode,
    ProfileContent,
    ProfileContractError,
    ProfileProvenanceScope,
    ProfileReleasePolicy,
    SignalClass,
    StageProfileConfig,
)


PROFILE_SNAPSHOT_KIND = "TOF_PROFILE_CONTENT"
PROFILE_SNAPSHOT_SCHEMA_VERSION = 1

# 非默认来源/发布策略在 ProfileContent 的 canonical 内容中使用这个保留块编码。
# 该值属于现有 profile_contract.py 的格式事实；导入时必须识别并还原显式枚举，
# 不能把保留块当成调用方可自由注册的普通全局参数块。
_PROFILE_ORIGIN_POLICY_SECTION_ID = "__PROFILE_ORIGIN_POLICY_V1__"

_SNAPSHOT_FIELDS = frozenset(
    {"snapshot_kind", "snapshot_schema_version", "identity", "profile"}
)
_IDENTITY_FIELDS = frozenset(
    {
        "snapshot_schema_version",
        "profile_version",
        "content_sha256",
        "content_crc32",
        "content_size_bytes",
        "versions",
    }
)
_PROFILE_FIELDS = frozenset(
    {
        "versions",
        "profile_version",
        "product_mode",
        "capability_mask",
        "stage_configs",
        "models",
        "global_blocks",
        "content_sha256",
        "content_crc32",
        "content_size_bytes",
    }
)
_VERSION_FIELDS = frozenset(
    {
        "package_schema_version",
        "abi_version",
        "profile_schema_version",
        "feature_schema_version",
        "trace_schema_version",
        "frame_schema_version",
    }
)
_STAGE_PROFILE_FIELDS = frozenset(
    {"stage_config", "enabled_feature_mask", "parameter_blocks"}
)
_STAGE_CONFIG_FIELDS = frozenset(
    {
        "stage_id",
        "stage_config_hash",
        "profile_version",
        "tuning_mode",
        "frequency_low_hz",
        "frequency_high_hz",
        "frequency_set_hz",
        "frequency_set_control_code",
        "ld_setpoint_mv",
        "apd_setpoint_mv",
        "tx_pulse_width_code",
        "accumulation_budget",
        "wave_sample_count",
        "sample_window_start_bins",
        "physical_bin_offset_q16",
        "delay_q16_bins",
        "sample_period_ps",
        "frequency_low_control_code",
        "frequency_high_control_code",
        "accumulation_lower",
        "threshold_judge_count",
        "pre_threshold_code",
        "stream_segment_accumulation",
        "stream_segment_count",
        "ld_applied_code",
        "apd_applied_code",
    }
)
_BLOCK_FIELDS = frozenset(
    {
        "section_id",
        "schema_version",
        "payload",
        "content_sha256",
        "content_crc32",
        "content_size_bytes",
    }
)
_MODEL_FIELDS = frozenset(
    {
        "route",
        "model_id",
        "model_version",
        "required_input_mask",
        "capability_mask",
        "parameters",
    }
)
_ROUTE_FIELDS = frozenset(
    {"product_mode", "stage_id", "signal_class", "feature_schema_version"}
)

_EnumT = TypeVar("_EnumT", bound=Enum)


class ProfileSnapshotError(ProfileContractError):
    """离线快照不能按当前权威 Profile 契约无损解释。"""


def _canonical_json(value: object) -> str:
    """固定 UTF-8 语义、键序和分隔符，确保跨进程导出字节一致。"""

    def json_ready(item: Any) -> Any:
        """把只读 Mapping/tuple 转回等价 JSON 容器，不改变标量内容。"""

        if isinstance(item, Mapping):
            return {key: json_ready(child) for key, child in item.items()}
        if isinstance(item, (tuple, list)):
            return [json_ready(child) for child in item]
        if item is None or isinstance(item, (str, bool, int)):
            return item
        raise ProfileSnapshotError(
            f"不可序列化的 Profile JSON 类型: {type(item).__name__}"
        )

    return json.dumps(
        json_ready(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _reject_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """标准 json.loads 会覆盖同名键；权威导入必须在覆盖前拒绝。"""

    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ProfileSnapshotError(f"JSON 出现重复字段: {key}")
        result[key] = value
    return result


def _reject_float(token: str) -> Any:
    raise ProfileSnapshotError(f"Profile 快照禁止浮点数: {token}")


def _reject_constant(token: str) -> Any:
    raise ProfileSnapshotError(f"Profile 快照禁止非有限数: {token}")


def _source_text(
    source: str | bytes | bytearray | PathLike[str] | Mapping[str, Any],
) -> tuple[str, Mapping[str, Any] | None]:
    """把显式 JSON、路径或本模块导出结果统一为待复验文本。"""

    export_result: Mapping[str, Any] | None = None
    if isinstance(source, Mapping):
        expected_fields = {"canonical_json", "content_sha256", "identity"}
        actual_fields = set(source)
        if actual_fields != expected_fields:
            raise ProfileSnapshotError(
                "导出结果字段必须严格为 canonical_json、content_sha256、identity"
            )
        export_result = source
        text = source["canonical_json"]
        if not isinstance(text, str):
            raise ProfileSnapshotError("source.canonical_json 必须是字符串")
    elif isinstance(source, PathLike):
        try:
            text = Path(source).read_text(encoding="utf-8", errors="strict")
        except (OSError, UnicodeError) as exc:
            raise ProfileSnapshotError(f"无法读取 Profile 快照源: {exc}") from exc
    elif isinstance(source, str):
        # JSON 对象文本与路径的边界由首个非空字符明确区分，不扫描目录猜来源。
        if source.lstrip().startswith("{"):
            text = source
        else:
            try:
                text = Path(source).read_text(encoding="utf-8", errors="strict")
            except (OSError, UnicodeError) as exc:
                raise ProfileSnapshotError(f"无法读取 Profile 快照源: {exc}") from exc
    elif isinstance(source, (bytes, bytearray)):
        try:
            text = bytes(source).decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise ProfileSnapshotError("Profile 快照必须是 UTF-8 JSON") from exc
    else:
        raise ProfileSnapshotError(
            "source 必须是导出结果、JSON 文本、UTF-8 字节或路径"
        )
    if not text.strip():
        raise ProfileSnapshotError("Profile 快照不能为空")
    return text, export_result


def _decode_json(text: str) -> Any:
    """解码时保留重复键事实，并禁止非 Profile canonical 标量。"""

    try:
        return json.loads(
            text,
            object_pairs_hook=_reject_duplicate_pairs,
            parse_float=_reject_float,
            parse_constant=_reject_constant,
        )
    except ProfileSnapshotError:
        raise
    except json.JSONDecodeError as exc:
        raise ProfileSnapshotError(f"Profile 快照不是合法 JSON: {exc.msg}") from exc


def _sha256(value: Any, path: str) -> str:
    normalized = _text(value, path).upper()
    if (
        len(normalized) != 64
        or set(normalized) == {"0"}
        or any(character not in "0123456789ABCDEF" for character in normalized)
    ):
        raise ProfileSnapshotError(f"{path} 必须是非零 64 位十六进制 SHA-256")
    return normalized


def _deep_freeze(value: Any) -> Any:
    """返回端递归冻结字典和数组，避免导入后身份被原地改写。"""

    if type(value) is dict:
        return MappingProxyType(
            {key: _deep_freeze(item) for key, item in sorted(value.items())}
        )
    if type(value) is list:
        return tuple(_deep_freeze(item) for item in value)
    if value is None or isinstance(value, (str, bool, int)):
        return value
    raise ProfileSnapshotError(
        f"不可冻结的 Profile JSON 类型: {type(value).__name__}"
    )


def _exact_object(
    value: Any,
    path: str,
    expected_fields: frozenset[str],
) -> dict[str, Any]:
    """结构对象采用白名单字段；payload 自身由参数块 schema 负责解释。"""

    if type(value) is not dict:
        raise ProfileSnapshotError(f"{path} 必须是 JSON 对象")
    actual = set(value)
    unknown = tuple(sorted(actual - expected_fields))
    missing = tuple(sorted(expected_fields - actual))
    if unknown:
        raise ProfileSnapshotError(f"{path} 含未知字段: {', '.join(unknown)}")
    if missing:
        raise ProfileSnapshotError(f"{path} 缺少字段: {', '.join(missing)}")
    return value


def _array(value: Any, path: str) -> list[Any]:
    if type(value) is not list:
        raise ProfileSnapshotError(f"{path} 必须是 JSON 数组")
    return value


def _text(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProfileSnapshotError(f"{path} 必须是非空字符串")
    return value


def _integer(
    value: Any,
    path: str,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    """拒绝 bool 和字符串转整数，避免静默改变快照原义。"""

    if isinstance(value, bool) or not isinstance(value, int):
        raise ProfileSnapshotError(f"{path} 必须是整数")
    if minimum is not None and value < minimum:
        raise ProfileSnapshotError(f"{path} 小于允许下限 {minimum}")
    if maximum is not None and value > maximum:
        raise ProfileSnapshotError(f"{path} 大于允许上限 {maximum}")
    return value


def _u32(value: Any, path: str, *, positive: bool = False) -> int:
    return _integer(value, path, 1 if positive else 0, 0xFFFFFFFF)


def _i32(value: Any, path: str) -> int:
    return _integer(value, path, -(1 << 31), (1 << 31) - 1)


def _optional_u32(value: Any, path: str, *, positive: bool = False) -> int | None:
    if value is None:
        return None
    return _u32(value, path, positive=positive)


def _enum_from_int(
    enum_type: Callable[[int], _EnumT],
    value: Any,
    path: str,
) -> _EnumT:
    number = _integer(value, path)
    try:
        return enum_type(number)
    except ValueError as exc:
        raise ProfileSnapshotError(f"{path} 是未知枚举值: {number}") from exc


def _versions_from_manifest(value: Any) -> ContractVersions:
    data = _exact_object(value, "profile.versions", _VERSION_FIELDS)
    return ContractVersions(
        package_schema_version=_u32(
            data["package_schema_version"],
            "profile.versions.package_schema_version",
            positive=True,
        ),
        abi_version=_u32(
            data["abi_version"], "profile.versions.abi_version", positive=True
        ),
        profile_schema_version=_u32(
            data["profile_schema_version"],
            "profile.versions.profile_schema_version",
            positive=True,
        ),
        feature_schema_version=_u32(
            data["feature_schema_version"],
            "profile.versions.feature_schema_version",
            positive=True,
        ),
        trace_schema_version=_u32(
            data["trace_schema_version"],
            "profile.versions.trace_schema_version",
            positive=True,
        ),
        frame_schema_version=_u32(
            data["frame_schema_version"],
            "profile.versions.frame_schema_version",
            positive=True,
        ),
    )


def _block_from_manifest(value: Any, path: str) -> CanonicalBlock:
    """先重建内容，再用快照身份逐项复核，绝不把摘要写回新对象。"""

    data = _exact_object(value, path, _BLOCK_FIELDS)
    if type(data["payload"]) is not dict:
        raise ProfileSnapshotError(f"{path}.payload 必须是 JSON 对象")
    block = CanonicalBlock(
        section_id=_text(data["section_id"], f"{path}.section_id"),
        schema_version=_u32(
            data["schema_version"], f"{path}.schema_version", positive=True
        ),
        payload=data["payload"],
    )
    block.verify_identity(
        _text(data["content_sha256"], f"{path}.content_sha256"),
        _u32(data["content_crc32"], f"{path}.content_crc32"),
    )
    expected_size = _integer(
        data["content_size_bytes"],
        f"{path}.content_size_bytes",
        1,
        (1 << 63) - 1,
    )
    if expected_size != block.content_size_bytes:
        raise ProfileSnapshotError(f"{path} canonical 大小不匹配")
    return block


def _stage_config_from_manifest(value: Any, path: str) -> StageConfigRecord:
    data = _exact_object(value, path, _STAGE_CONFIG_FIELDS)
    return StageConfigRecord(
        stage_id=_enum_from_int(StageId, data["stage_id"], f"{path}.stage_id"),
        stage_config_hash=_text(
            data["stage_config_hash"], f"{path}.stage_config_hash"
        ),
        profile_version=_u32(
            data["profile_version"], f"{path}.profile_version", positive=True
        ),
        tuning_mode=_text(data["tuning_mode"], f"{path}.tuning_mode"),
        frequency_low_hz=_optional_u32(
            data["frequency_low_hz"], f"{path}.frequency_low_hz", positive=True
        ),
        frequency_high_hz=_optional_u32(
            data["frequency_high_hz"], f"{path}.frequency_high_hz", positive=True
        ),
        frequency_set_hz=_optional_u32(
            data["frequency_set_hz"], f"{path}.frequency_set_hz", positive=True
        ),
        frequency_set_control_code=(
            None
            if data["frequency_set_control_code"] is None
            else _integer(
                data["frequency_set_control_code"],
                f"{path}.frequency_set_control_code",
                0,
                0xFFFF,
            )
        ),
        ld_setpoint_mv=_u32(data["ld_setpoint_mv"], f"{path}.ld_setpoint_mv"),
        apd_setpoint_mv=_u32(
            data["apd_setpoint_mv"], f"{path}.apd_setpoint_mv"
        ),
        tx_pulse_width_code=_u32(
            data["tx_pulse_width_code"], f"{path}.tx_pulse_width_code"
        ),
        accumulation_budget=_u32(
            data["accumulation_budget"],
            f"{path}.accumulation_budget",
            positive=True,
        ),
        wave_sample_count=_u32(
            data["wave_sample_count"], f"{path}.wave_sample_count", positive=True
        ),
        sample_window_start_bins=_i32(
            data["sample_window_start_bins"], f"{path}.sample_window_start_bins"
        ),
        physical_bin_offset_q16=_i32(
            data["physical_bin_offset_q16"], f"{path}.physical_bin_offset_q16"
        ),
        delay_q16_bins=_i32(data["delay_q16_bins"], f"{path}.delay_q16_bins"),
        sample_period_ps=_u32(
            data["sample_period_ps"], f"{path}.sample_period_ps", positive=True
        ),
        frequency_low_control_code=_integer(
            data["frequency_low_control_code"], f"{path}.frequency_low_control_code", 0, 0xFFFF
        ),
        frequency_high_control_code=_integer(
            data["frequency_high_control_code"], f"{path}.frequency_high_control_code", 0, 0xFFFF
        ),
        accumulation_lower=_integer(
            data["accumulation_lower"], f"{path}.accumulation_lower", 0, 0xFFFF
        ),
        threshold_judge_count=_integer(
            data["threshold_judge_count"], f"{path}.threshold_judge_count", 0, 0xFFFF
        ),
        pre_threshold_code=_integer(
            data["pre_threshold_code"], f"{path}.pre_threshold_code", 0, 0xFFFF
        ),
        stream_segment_accumulation=_integer(
            data["stream_segment_accumulation"], f"{path}.stream_segment_accumulation", 0, 0xFFFF
        ),
        stream_segment_count=_integer(
            data["stream_segment_count"], f"{path}.stream_segment_count", 0, 0xFFFF
        ),
        ld_applied_code=_integer(
            data["ld_applied_code"], f"{path}.ld_applied_code", 0, 0xFFFF
        ),
        apd_applied_code=_integer(
            data["apd_applied_code"], f"{path}.apd_applied_code", 0, 0xFFFF
        ),
    )


def _stage_from_manifest(value: Any, index: int) -> StageProfileConfig:
    path = f"profile.stage_configs[{index}]"
    data = _exact_object(value, path, _STAGE_PROFILE_FIELDS)
    block_items = _array(data["parameter_blocks"], f"{path}.parameter_blocks")
    blocks = tuple(
        _block_from_manifest(item, f"{path}.parameter_blocks[{block_index}]")
        for block_index, item in enumerate(block_items)
    )
    return StageProfileConfig(
        stage_config=_stage_config_from_manifest(
            data["stage_config"], f"{path}.stage_config"
        ),
        enabled_feature_mask=_u32(
            data["enabled_feature_mask"], f"{path}.enabled_feature_mask"
        ),
        parameter_blocks=blocks,
    )


def _model_from_manifest(value: Any, index: int) -> ModelBinding:
    path = f"profile.models[{index}]"
    data = _exact_object(value, path, _MODEL_FIELDS)
    route_data = _exact_object(data["route"], f"{path}.route", _ROUTE_FIELDS)
    route = ModelRoute(
        product_mode=_enum_from_int(
            ProductMode, route_data["product_mode"], f"{path}.route.product_mode"
        ),
        stage_id=_enum_from_int(
            StageId, route_data["stage_id"], f"{path}.route.stage_id"
        ),
        signal_class=_enum_from_int(
            SignalClass,
            route_data["signal_class"],
            f"{path}.route.signal_class",
        ),
        feature_schema_version=_u32(
            route_data["feature_schema_version"],
            f"{path}.route.feature_schema_version",
            positive=True,
        ),
    )
    return ModelBinding(
        route=route,
        model_id=_u32(data["model_id"], f"{path}.model_id", positive=True),
        model_version=_u32(
            data["model_version"], f"{path}.model_version", positive=True
        ),
        required_input_mask=_u32(
            data["required_input_mask"], f"{path}.required_input_mask"
        ),
        capability_mask=_u32(
            data["capability_mask"], f"{path}.capability_mask"
        ),
        parameters=_block_from_manifest(data["parameters"], f"{path}.parameters"),
    )


def _origin_policy_from_blocks(
    blocks: tuple[CanonicalBlock, ...],
) -> tuple[
    tuple[CanonicalBlock, ...], ProfileProvenanceScope, ProfileReleasePolicy
]:
    """还原 ProfileContent 为非默认来源生成的保留 canonical 参数块。"""

    origin = tuple(
        block
        for block in blocks
        if block.section_id == _PROFILE_ORIGIN_POLICY_SECTION_ID
    )
    if not origin:
        return (
            blocks,
            ProfileProvenanceScope.REAL,
            ProfileReleasePolicy.EVIDENCE_GATED,
        )
    if len(origin) != 1:
        raise ProfileSnapshotError("Profile 出现重复来源/发布策略保留块")
    block = origin[0]
    if block.schema_version != 1:
        raise ProfileSnapshotError("Profile 来源/发布策略保留块 schema 必须为 1")
    expected = {"provenance_scope", "release_policy"}
    actual = set(block.payload)
    if actual != expected:
        unknown = tuple(sorted(actual - expected))
        missing = tuple(sorted(expected - actual))
        detail = []
        if unknown:
            detail.append("未知字段=" + ",".join(unknown))
        if missing:
            detail.append("缺少字段=" + ",".join(missing))
        raise ProfileSnapshotError("Profile 来源/发布策略保留块字段非法: " + "; ".join(detail))
    provenance_raw = _text(
        block.payload["provenance_scope"], "profile.provenance_scope"
    )
    release_raw = _text(block.payload["release_policy"], "profile.release_policy")
    try:
        provenance = ProfileProvenanceScope(provenance_raw)
        release = ProfileReleasePolicy(release_raw)
    except ValueError as exc:
        raise ProfileSnapshotError("Profile 来源或发布策略是未知枚举") from exc
    ordinary = tuple(item for item in blocks if item is not block)
    return ordinary, provenance, release


def _profile_from_manifest(value: Any) -> ProfileContent:
    data = _exact_object(value, "profile", _PROFILE_FIELDS)
    stages_raw = _array(data["stage_configs"], "profile.stage_configs")
    models_raw = _array(data["models"], "profile.models")
    globals_raw = _array(data["global_blocks"], "profile.global_blocks")

    stages = tuple(_stage_from_manifest(item, index) for index, item in enumerate(stages_raw))
    models = tuple(_model_from_manifest(item, index) for index, item in enumerate(models_raw))
    all_global_blocks = tuple(
        _block_from_manifest(item, f"profile.global_blocks[{index}]")
        for index, item in enumerate(globals_raw)
    )
    global_blocks, provenance, release = _origin_policy_from_blocks(all_global_blocks)

    profile = ProfileContent(
        versions=_versions_from_manifest(data["versions"]),
        profile_version=_u32(
            data["profile_version"], "profile.profile_version", positive=True
        ),
        product_mode=_enum_from_int(
            ProductMode, data["product_mode"], "profile.product_mode"
        ),
        capability_mask=_u32(data["capability_mask"], "profile.capability_mask"),
        stage_configs=stages,
        models=models,
        global_blocks=global_blocks,
        provenance_scope=provenance,
        release_policy=release,
    )

    # ProfileContent 会重新计算身份；这里比较快照声明值，任何内容或摘要篡改
    # 都不能通过。大小也单独复核，防止只校验两个摘要而遗漏截断事实。
    profile.verify_identity(
        _text(data["content_sha256"], "profile.content_sha256"),
        _u32(data["content_crc32"], "profile.content_crc32"),
    )
    expected_size = _integer(
        data["content_size_bytes"],
        "profile.content_size_bytes",
        1,
        (1 << 63) - 1,
    )
    if expected_size != profile.content_size_bytes:
        raise ProfileSnapshotError("Profile canonical 大小不匹配")
    profile.assert_integrity()
    return profile


def _identity_manifest(
    profile: ProfileContent,
    profile_manifest: Mapping[str, Any],
) -> dict[str, Any]:
    """集中生成快照身份，避免外层字段与 Profile 内容形成两套口径。"""

    return {
        "snapshot_schema_version": PROFILE_SNAPSHOT_SCHEMA_VERSION,
        "profile_version": profile.profile_version,
        "content_sha256": profile.content_sha256,
        "content_crc32": profile.content_crc32,
        "content_size_bytes": profile.content_size_bytes,
        "versions": profile_manifest["versions"],
    }


def _write_destination(destination: Any, canonical_json: str) -> None:
    """仅在调用方显式给出目标时写 UTF-8；失败必须向上传递明确错误。"""

    if isinstance(destination, (str, PathLike)):
        try:
            Path(destination).write_text(canonical_json, encoding="utf-8")
        except OSError as exc:
            raise ProfileSnapshotError(f"无法写入 Profile 快照目标: {exc}") from exc
        return
    writer = getattr(destination, "write", None)
    if not callable(writer):
        raise ProfileSnapshotError("destination 必须是路径或可写文本流")
    try:
        written = writer(canonical_json)
    except (OSError, TypeError, ValueError) as exc:
        raise ProfileSnapshotError(f"无法写入 Profile 快照目标: {exc}") from exc
    if written is not None and written != len(canonical_json):
        raise ProfileSnapshotError("Profile 快照目标发生短写")


def export_profile_snapshot(
    profile_content: ProfileContent,
    destination: Any | None = None,
) -> Mapping[str, Any]:
    """导出 canonical JSON，并返回 SHA-256 与深度只读身份。"""

    if not isinstance(profile_content, ProfileContent):
        raise ProfileSnapshotError("只能导出 ProfileContent")
    try:
        profile_content.assert_integrity()
        content = json.loads(profile_content.canonical_bytes().decode("utf-8"))
    except (ProfileContractError, UnicodeError, json.JSONDecodeError) as exc:
        raise ProfileSnapshotError(f"Profile 导出前完整性复验失败: {exc}") from exc
    if type(content) is not dict:
        raise ProfileSnapshotError("Profile canonical 内容不是 JSON 对象")
    manifest = {
        **content,
        "content_sha256": profile_content.content_sha256,
        "content_crc32": profile_content.content_crc32,
        "content_size_bytes": profile_content.content_size_bytes,
    }
    identity = _identity_manifest(profile_content, manifest)
    canonical_json = _canonical_json(
        {
            "snapshot_kind": PROFILE_SNAPSHOT_KIND,
            "snapshot_schema_version": PROFILE_SNAPSHOT_SCHEMA_VERSION,
            "identity": identity,
            "profile": manifest,
        }
    )
    if destination is not None:
        _write_destination(destination, canonical_json)
    return MappingProxyType(
        {
            "canonical_json": canonical_json,
            "content_sha256": profile_content.content_sha256,
            "identity": _deep_freeze(identity),
        }
    )


def _validated_profile_snapshot(
    source: str | bytes | bytearray | PathLike[str] | Mapping[str, Any],
    *,
    expected_sha256: str | None = None,
    expected_crc32: int | None = None,
    expected_profile_version: int | None = None,
    require_external_identity: bool = False,
) -> tuple[Mapping[str, Any], ProfileContent]:
    """执行唯一的快照解析、内容复算和内外身份交叉校验流水线。"""

    try:
        if require_external_identity and (
            expected_sha256 is None
            or expected_crc32 is None
            or expected_profile_version is None
        ):
            raise ProfileSnapshotError(
                "ProfileContent 导入必须同时提供外部期望 SHA-256、CRC32 和 ProfileVersion"
            )
        text, export_result = _source_text(source)
        root = _exact_object(_decode_json(text), "snapshot", _SNAPSHOT_FIELDS)
        if text != _canonical_json(root):
            raise ProfileSnapshotError("Profile 快照不是 canonical JSON")
        if root["snapshot_kind"] != PROFILE_SNAPSHOT_KIND:
            raise ProfileSnapshotError(
                f"未知 snapshot_kind: {root['snapshot_kind']!r}"
            )
        snapshot_version = _u32(
            root["snapshot_schema_version"],
            "snapshot.snapshot_schema_version",
            positive=True,
        )
        if snapshot_version != PROFILE_SNAPSHOT_SCHEMA_VERSION:
            raise ProfileSnapshotError(
                f"未知 Profile 快照 schema: {snapshot_version}"
            )
        profile = _profile_from_manifest(root["profile"])

        identity = _exact_object(root["identity"], "snapshot.identity", _IDENTITY_FIELDS)
        identity_schema = _u32(
            identity["snapshot_schema_version"],
            "snapshot.identity.snapshot_schema_version",
            positive=True,
        )
        if identity_schema != snapshot_version:
            raise ProfileSnapshotError("快照 schema 与 identity schema 不一致")
        if _u32(
            identity["profile_version"],
            "snapshot.identity.profile_version",
            positive=True,
        ) != profile.profile_version:
            raise ProfileSnapshotError("identity Profile version 不匹配")
        if _sha256(
            identity["content_sha256"], "snapshot.identity.content_sha256"
        ) != profile.content_sha256:
            raise ProfileSnapshotError("identity Profile SHA-256 不匹配")
        if _u32(
            identity["content_crc32"], "snapshot.identity.content_crc32"
        ) != profile.content_crc32:
            raise ProfileSnapshotError("identity Profile CRC32 不匹配")
        if _integer(
            identity["content_size_bytes"],
            "snapshot.identity.content_size_bytes",
            1,
            (1 << 63) - 1,
        ) != profile.content_size_bytes:
            raise ProfileSnapshotError("identity Profile 大小不匹配")
        identity_versions = _exact_object(
            identity["versions"], "snapshot.identity.versions", _VERSION_FIELDS
        )
        if identity_versions != root["profile"]["versions"]:
            raise ProfileSnapshotError("identity 版本链与 Profile 不一致")
        _versions_from_manifest(identity_versions)

        if expected_sha256 is not None:
            normalized = _sha256(expected_sha256, "expected_sha256")
            if normalized != profile.content_sha256:
                raise ProfileSnapshotError("外部期望 Profile SHA-256 不匹配")
        if expected_crc32 is not None:
            normalized_crc32 = _u32(expected_crc32, "expected_crc32")
            if normalized_crc32 != profile.content_crc32:
                raise ProfileSnapshotError("外部期望 Profile CRC32 不匹配")
        if expected_profile_version is not None:
            normalized_version = _u32(
                expected_profile_version,
                "expected_profile_version",
                positive=True,
            )
            if normalized_version != profile.profile_version:
                raise ProfileSnapshotError("外部期望 Profile version 不匹配")

        # 直接接收 export 结果时，映射中的快捷身份也必须与其 canonical_json
        # 交叉一致，禁止只替换返回映射的 SHA 或 identity 后继续导入。
        if export_result is not None:
            if _sha256(
                export_result["content_sha256"], "source.content_sha256"
            ) != profile.content_sha256:
                raise ProfileSnapshotError("导出结果 content_sha256 与 JSON 不一致")
            source_identity = export_result["identity"]
            if not isinstance(source_identity, Mapping):
                raise ProfileSnapshotError("source.identity 必须是只读身份映射")
            if _canonical_json(source_identity) != _canonical_json(identity):
                raise ProfileSnapshotError("导出结果 identity 与 JSON 不一致")
        return _deep_freeze(root), profile
    except ProfileSnapshotError:
        raise
    except (ProfileContractError, KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ProfileSnapshotError(f"Profile 快照复验失败: {exc}") from exc


def import_profile_snapshot(
    source: str | bytes | bytearray | PathLike[str] | Mapping[str, Any],
    *,
    expected_sha256: str | None = None,
    expected_crc32: int | None = None,
    expected_profile_version: int | None = None,
) -> Mapping[str, Any]:
    """严格导入快照并返回深度不可变字典。

    内嵌 schema、版本链、参数块和 Profile 身份无条件复验。expected_sha256
    用于阻止另一份自身合法的 Profile 整包替换当前配方指定的权威快照。
    """

    document, _ = _validated_profile_snapshot(
        source,
        expected_sha256=expected_sha256,
        expected_crc32=expected_crc32,
        expected_profile_version=expected_profile_version,
    )
    return document


def import_profile_snapshot_content(
    source: str | bytes | bytearray | PathLike[str] | Mapping[str, Any],
    *,
    expected_sha256: str,
    expected_crc32: int,
    expected_profile_version: int,
) -> ProfileContent:
    """把外部身份绑定且完整复验的快照还原为不可变 ProfileContent。

    三项外部期望身份均为必填项，防止调用方仅凭快照自带摘要把另一份自身
    合法的 Profile 当成当前权威内容。解析、版本链、参数块、摘要和导出映射
    交叉校验全部复用旧入口的唯一验证流水线，不提供跳过校验的构造分支。
    """

    _, profile = _validated_profile_snapshot(
        source,
        expected_sha256=expected_sha256,
        expected_crc32=expected_crc32,
        expected_profile_version=expected_profile_version,
        require_external_identity=True,
    )
    return profile


__all__ = [
    "PROFILE_SNAPSHOT_KIND",
    "PROFILE_SNAPSHOT_SCHEMA_VERSION",
    "ProfileSnapshotError",
    "export_profile_snapshot",
    "import_profile_snapshot",
    "import_profile_snapshot_content",
]
