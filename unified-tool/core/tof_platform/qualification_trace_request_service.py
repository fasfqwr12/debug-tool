"""T1/V1 数据资格和跨端 Trace 比较的公开请求适配层。

本模块只把工作台 JSON 严格还原为现有强类型契约，再调用单一生产服务。
它不采集波形、不读取连接设备、不写数据库，也不在 Python 中实现测距算法。
"""

from __future__ import annotations

from typing import Any, Mapping

from .capture_transaction_store import frame_bundle_from_manifest
from .data_router import DataRouter, DataRouteResult, ManifestRouteContext
from .frame_contract import DatasetRole, FrameBundleRecord
from .profile_contract import ProfileContent
from .profile_snapshot_io import import_profile_snapshot_content
from .training_common import require_int, require_mapping, require_sha256, require_text


QUALIFICATION_TRACE_REQUEST_SCHEMA_VERSION = 1

_DATASET_REQUEST_FIELDS = frozenset(
    {
        "schema_version",
        "profile_snapshot_json",
        "profile_identity",
        "train",
        "validate",
        "must_pass_anchors",
    }
)
_PROFILE_IDENTITY_FIELDS = frozenset(
    {"content_sha256", "content_crc32", "profile_version"}
)
_DATASET_PARTITION_FIELDS = frozenset({"bundle_manifests", "route_context"})
_ROUTE_CONTEXT_FIELDS = frozenset(
    {
        "item_id",
        "manifest_id_prefix",
        "manifest_version",
        "recipe_version",
        "created_by",
        "created_at",
    }
)
_TRACE_REQUEST_FIELDS = frozenset(
    {"schema_version", "context", "dll_trace", "firmware_trace", "ignore_paths"}
)
_TRACE_CONTEXT_FIELDS = frozenset(
    {
        "schema_version",
        "frame_identity",
        "stage_id",
        "profile_hash",
        "profile_version",
        "public_dll_sha256",
        "firmware_sha256",
        "firmware_build_id",
        "abi_version",
        "trace_schema_version",
    }
)


class QualificationTraceRequestError(ValueError):
    """公开请求字段、数据身份或强类型重建不符合冻结契约。"""


def _exact(
    name: str, value: object, expected: frozenset[str]
) -> Mapping[str, Any]:
    """拒绝缺字段和未知字段，防止工作台与后端各自猜测默认语义。"""

    data = require_mapping(name, value)
    missing = tuple(sorted(expected - set(data)))
    extras = tuple(sorted(set(data) - expected))
    if missing or extras:
        raise QualificationTraceRequestError(
            f"{name} 字段不符合契约: missing={missing}, extras={extras}"
        )
    return data


def _sequence(name: str, value: object, *, minimum: int = 0) -> tuple[Any, ...]:
    """只接受 JSON 数组语义，不把文本或映射误当成对象序列。"""

    if not isinstance(value, (list, tuple)):
        raise QualificationTraceRequestError(f"{name} 必须是数组")
    result = tuple(value)
    if len(result) < minimum:
        raise QualificationTraceRequestError(
            f"{name} 至少需要 {minimum} 项，实际为 {len(result)}"
        )
    return result


def _load_profile(data: Mapping[str, Any]) -> ProfileContent:
    """使用快照内外三重身份还原权威 ProfileContent。"""

    identity = _exact(
        "profile_identity", data["profile_identity"], _PROFILE_IDENTITY_FIELDS
    )
    return import_profile_snapshot_content(
        require_text("profile_snapshot_json", data["profile_snapshot_json"]),
        expected_sha256=require_sha256(
            "profile_identity.content_sha256", identity["content_sha256"]
        ),
        expected_crc32=require_int(
            "profile_identity.content_crc32",
            identity["content_crc32"],
            minimum=0,
            maximum=0xFFFFFFFF,
        ),
        expected_profile_version=require_int(
            "profile_identity.profile_version",
            identity["profile_version"],
            minimum=1,
            maximum=0xFFFFFFFF,
        ),
    )


def _route_partition(
    name: str,
    value: object,
    *,
    expected_role: DatasetRole,
    profile: ProfileContent,
) -> tuple[tuple[FrameBundleRecord, ...], tuple[DataRouteResult, ...]]:
    """重建一组原子三段事务，并由现有 DataRouter 重新签发用途证据。"""

    partition = _exact(name, value, _DATASET_PARTITION_FIELDS)
    route_data = _exact(
        f"{name}.route_context",
        partition["route_context"],
        _ROUTE_CONTEXT_FIELDS,
    )
    manifests = _sequence(
        f"{name}.bundle_manifests", partition["bundle_manifests"], minimum=1
    )
    bundles: list[FrameBundleRecord] = []
    routes: list[DataRouteResult] = []
    item_id = require_text(f"{name}.route_context.item_id", route_data["item_id"])
    prefix = require_text(
        f"{name}.route_context.manifest_id_prefix",
        route_data["manifest_id_prefix"],
    )
    for index, manifest in enumerate(manifests):
        bundle = frame_bundle_from_manifest(manifest)
        if bundle.dataset_role is not expected_role:
            raise QualificationTraceRequestError(
                f"{name}.bundle_manifests[{index}] role={bundle.dataset_role.value}，"
                f"要求 {expected_role.value}"
            )
        context = ManifestRouteContext(
            manifest_id=(
                f"{prefix}:{expected_role.value}:{index:06d}:"
                f"{bundle.truth_group_id}:{bundle.repeat_id}"
            ),
            manifest_version=require_int(
                f"{name}.route_context.manifest_version",
                route_data["manifest_version"],
                minimum=1,
                maximum=0xFFFFFFFF,
            ),
            recipe_version=require_text(
                f"{name}.route_context.recipe_version",
                route_data["recipe_version"],
            ),
            created_by=require_text(
                f"{name}.route_context.created_by", route_data["created_by"]
            ),
            created_at=require_text(
                f"{name}.route_context.created_at", route_data["created_at"]
            ),
        )
        route = DataRouter(
            training_item=item_id,
            target_role=expected_role,
            manifest_context=context,
            acquisition_profile=profile,
        ).route(bundle)
        route.assert_integrity()
        bundles.append(bundle)
        routes.append(route)
    return tuple(bundles), tuple(routes)


def run_dataset_qualification_request(request: Mapping[str, Any]) -> dict[str, Any]:
    """严格重建 TRAIN/T1 与 VALIDATE/V1 数据后执行资格和隔离审计。"""

    data = _exact("request", request, _DATASET_REQUEST_FIELDS)
    require_int(
        "schema_version",
        data["schema_version"],
        minimum=QUALIFICATION_TRACE_REQUEST_SCHEMA_VERSION,
        maximum=QUALIFICATION_TRACE_REQUEST_SCHEMA_VERSION,
    )
    profile = _load_profile(data)
    train_bundles, train_routes = _route_partition(
        "train", data["train"], expected_role=DatasetRole.TRAIN, profile=profile
    )
    validate_bundles, validate_routes = _route_partition(
        "validate",
        data["validate"],
        expected_role=DatasetRole.VALIDATE,
        profile=profile,
    )
    anchors = tuple(
        dict(require_mapping(f"must_pass_anchors[{index}]", item))
        for index, item in enumerate(
            _sequence("must_pass_anchors", data["must_pass_anchors"])
        )
    )

    from .dataset_qualification_service import qualify_t1_v1_datasets

    artifact = qualify_t1_v1_datasets(
        acquisition_profile=profile,
        train_bundles=train_bundles,
        train_route_results=train_routes,
        validate_bundles=validate_bundles,
        validate_route_results=validate_routes,
        must_pass_anchors=anchors,
    )
    artifact.assert_integrity()
    payload = dict(artifact.as_workbench_payload())
    payload.update(
        {
            "operation": "QUALIFY_T1_V1_DATASETS_OFFLINE",
            "device_connected": False,
            "slipway_moved": False,
            "capture_started": False,
            "production_database_written": False,
            "flash_written": False,
            "release_eligible": False,
        }
    )
    return payload


def _trace_context(value: object) -> Any:
    """构造跨端比较上下文；字段单位和版本身份均由名称显式表达。"""

    data = _exact("context", value, _TRACE_CONTEXT_FIELDS)
    from .cross_end_trace_compare_service import CrossEndTraceContext

    return CrossEndTraceContext(
        schema_version=require_int(
            "context.schema_version", data["schema_version"], minimum=1
        ),
        frame_identity=require_text(
            "context.frame_identity", data["frame_identity"]
        ),
        stage_id=require_int(
            "context.stage_id", data["stage_id"], minimum=0, maximum=2
        ),
        profile_hash=require_sha256(
            "context.profile_hash", data["profile_hash"]
        ),
        profile_version=require_int(
            "context.profile_version",
            data["profile_version"],
            minimum=1,
            maximum=0xFFFFFFFF,
        ),
        public_dll_sha256=require_sha256(
            "context.public_dll_sha256", data["public_dll_sha256"]
        ),
        firmware_sha256=require_sha256(
            "context.firmware_sha256", data["firmware_sha256"]
        ),
        firmware_build_id=require_text(
            "context.firmware_build_id", data["firmware_build_id"]
        ),
        abi_version=require_int(
            "context.abi_version", data["abi_version"], minimum=1
        ),
        trace_schema_version=require_int(
            "context.trace_schema_version",
            data["trace_schema_version"],
            minimum=1,
        ),
    )


def run_cross_end_trace_compare_request(
    request: Mapping[str, Any]
) -> dict[str, Any]:
    """严格导入两端结构化 Trace，并执行同帧逐字段精确比较。"""

    data = _exact("request", request, _TRACE_REQUEST_FIELDS)
    require_int(
        "schema_version",
        data["schema_version"],
        minimum=QUALIFICATION_TRACE_REQUEST_SCHEMA_VERSION,
        maximum=QUALIFICATION_TRACE_REQUEST_SCHEMA_VERSION,
    )
    dll_trace = dict(require_mapping("dll_trace", data["dll_trace"]))
    firmware_trace = dict(
        require_mapping("firmware_trace", data["firmware_trace"])
    )
    ignore_paths = tuple(
        require_text(f"ignore_paths[{index}]", item)
        for index, item in enumerate(_sequence("ignore_paths", data["ignore_paths"]))
    )
    if len(set(ignore_paths)) != len(ignore_paths):
        raise QualificationTraceRequestError("ignore_paths 不得包含重复路径")

    from .cross_end_trace_compare_service import compare_cross_end_traces

    artifact = compare_cross_end_traces(
        dll_trace=dll_trace,
        firmware_trace=firmware_trace,
        context=_trace_context(data["context"]),
        ignore_paths=ignore_paths,
    )
    artifact.assert_integrity()
    payload = dict(artifact.as_workbench_payload())
    payload.update(
        {
            "operation": "COMPARE_CROSS_END_TRACES_OFFLINE",
            "device_connected": False,
            "slipway_moved": False,
            "capture_started": False,
            "production_database_written": False,
            "flash_written": False,
            "release_eligible": False,
        }
    )
    return payload


__all__ = [
    "QUALIFICATION_TRACE_REQUEST_SCHEMA_VERSION",
    "QualificationTraceRequestError",
    "run_cross_end_trace_compare_request",
    "run_dataset_qualification_request",
]
