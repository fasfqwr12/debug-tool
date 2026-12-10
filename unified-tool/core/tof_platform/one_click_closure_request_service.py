"""统一 ToF 一键软件闭环的公开 JSON 请求入口。

入口只接受外部身份绑定的 Profile 快照和完整三段 Bundle manifest；每个 Bundle
都会重新经过 DataRouter 生成独立 Artifact/Manifest。公共 DLL 路径和 SHA 在本
模块冻结，调用方不能替换动态库。整个入口不连接设备、不移动滑台、不写数据库。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from .abi12 import Abi12Runtime
from .capture_transaction_store import frame_bundle_from_manifest
from .data_router import DataRouter, ManifestRouteContext
from .frame_contract import FrameBundleRecord
from .one_click_closure_service import run_one_click_software_closure
from .profile_snapshot_io import import_profile_snapshot_content
from .replay_service import ReplayOptions
from .training_common import (
    require_int,
    require_mapping,
    require_sequence,
    require_sha256,
    require_text,
)


ONE_CLICK_REQUEST_SCHEMA_VERSION = 1
FIXED_PUBLIC_DLL = Path(
    "E:/tof/ruanjianshenzhenxuexi/tof-ranging-core/build/bin/"
    "tof_ranging_core.dll"
)
FIXED_PUBLIC_DLL_SHA256 = (
    "63BAC6E800EC197D06FB7730947FAE6DB911245E500366FC696AAC33807AF4E0"
)
_REQUEST_FIELDS = frozenset(
    {
        "schema_version",
        "profile_snapshot_json",
        "profile_identity",
        "bundle_manifests",
        "route_context",
        "training_requests",
        "stage_policy_labels",
        "stage_policy_search_spaces",
        "replay_selector",
        "replay_options",
    }
)
_ROUTE_FIELDS = frozenset(
    {
        "item_id",
        "manifest_id_prefix",
        "manifest_version",
        "recipe_version",
        "created_by",
        "created_at",
    }
)
_REPLAY_OPTION_FIELDS = frozenset(
    {
        "execution_mode", "forced_stage", "target_mode",
        "target_scope", "timeout_ms", "max_transitions",
        "max_reprocess_per_frame", "host_step_limit",
    }
)


class OneClickClosureRequestError(ValueError):
    """公开请求字段、身份或离线执行链不可信。"""


def _exact(name: str, value: Any, expected: frozenset[str]) -> Mapping[str, Any]:
    data = require_mapping(name, value)
    missing = tuple(sorted(expected - set(data)))
    extras = tuple(sorted(set(data) - expected))
    if missing or extras:
        raise OneClickClosureRequestError(
            f"{name} 字段不完整: missing={missing}, extras={extras}"
        )
    return data


def _replay_options(value: Any) -> ReplayOptions:
    if value is None:
        return ReplayOptions()
    data = require_mapping("replay_options", value)
    extras = tuple(sorted(set(data) - _REPLAY_OPTION_FIELDS))
    if extras:
        raise OneClickClosureRequestError(
            f"replay_options 含未知字段: {extras}"
        )
    defaults = ReplayOptions()
    return ReplayOptions(
        **{
            name: require_int(
                f"replay_options.{name}",
                data.get(name, getattr(defaults, name)),
                minimum=0,
                maximum=0xFFFFFFFF,
            )
            for name in _REPLAY_OPTION_FIELDS
        }
    )


def _select_replay(
    bundles: tuple[FrameBundleRecord, ...], routes: tuple[Any, ...], value: Any
) -> tuple[FrameBundleRecord, Any]:
    if value is None:
        return bundles[0], routes[0]
    selector = _exact(
        "replay_selector",
        value,
        frozenset({"truth_group_id", "repeat_id"}),
    )
    truth_group_id = require_text(
        "replay_selector.truth_group_id", selector["truth_group_id"]
    )
    repeat_id = require_text(
        "replay_selector.repeat_id", selector["repeat_id"]
    )
    matches = [
        (bundle, route)
        for bundle, route in zip(bundles, routes)
        if bundle.truth_group_id == truth_group_id and bundle.repeat_id == repeat_id
    ]
    if len(matches) != 1:
        raise OneClickClosureRequestError(
            "replay_selector 必须唯一命中一笔三段事务"
        )
    return matches[0]


def read_one_click_closure_contract() -> dict[str, Any]:
    """返回工作台请求 DTO 和冻结运行身份，不读取 DLL 或数据文件。"""

    return {
        "success": True,
        "schema_version": ONE_CLICK_REQUEST_SCHEMA_VERSION,
        "operation": "READ_ONE_CLICK_TOF_CLOSURE_CONTRACT",
        "required_top_level_fields": sorted(_REQUEST_FIELDS),
        "fixed_runtime": {
            "dll_path": str(FIXED_PUBLIC_DLL),
            "dll_sha256": FIXED_PUBLIC_DLL_SHA256,
            "caller_can_override": False,
        },
        "request_template": {
            "schema_version": 1,
            "profile_snapshot_json": "",
            "profile_identity": {
                "content_sha256": "A" * 64,
                "content_crc32": 0,
                "profile_version": 1,
            },
            "bundle_manifests": [],
            "route_context": {
                "item_id": "UNIFIED_TOF_ONE_CLICK_V1",
                "manifest_id_prefix": "TOF-CLOSURE",
                "manifest_version": 1,
                "recipe_version": "ONE_CLICK_V1",
                "created_by": "unified-tool",
                "created_at": "2026-07-29T00:00:00+08:00",
            },
            "training_requests": {
                "near-field": {"observations": []},
                "signal-judge": {"observations": []},
                "distance-model": {"observations": []},
                "compensation": {"observations": []},
            },
            "stage_policy_labels": [],
            "stage_policy_search_spaces": {},
            "replay_selector": None,
            "replay_options": None,
        },
        "safety": {
            "offline_only": True,
            "device_connected": False,
            "slipway_moved": False,
            "production_database_written": False,
            "flash_written": False,
        },
    }


def run_one_click_closure_request(request: Mapping[str, Any]) -> dict[str, Any]:
    """严格导入、重新路由并执行完整软件闭环。"""

    data = _exact("request", request, _REQUEST_FIELDS)
    require_int(
        "schema_version", data["schema_version"], minimum=1, maximum=1
    )
    identity = _exact(
        "profile_identity",
        data["profile_identity"],
        frozenset({"content_sha256", "content_crc32", "profile_version"}),
    )
    profile = import_profile_snapshot_content(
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
        ),
    )
    bundles = tuple(
        frame_bundle_from_manifest(item)
        for item in require_sequence(
            "bundle_manifests", data["bundle_manifests"], minimum=1
        )
    )
    route_context = _exact("route_context", data["route_context"], _ROUTE_FIELDS)
    item_id = require_text("route_context.item_id", route_context["item_id"])
    prefix = require_text(
        "route_context.manifest_id_prefix",
        route_context["manifest_id_prefix"],
    )
    routes = []
    for index, bundle in enumerate(bundles):
        context = ManifestRouteContext(
            manifest_id=f"{prefix}:{index:06d}:{bundle.truth_group_id}:{bundle.repeat_id}",
            manifest_version=require_int(
                "route_context.manifest_version",
                route_context["manifest_version"],
                minimum=1,
            ),
            recipe_version=require_text(
                "route_context.recipe_version", route_context["recipe_version"]
            ),
            created_by=require_text(
                "route_context.created_by", route_context["created_by"]
            ),
            created_at=require_text(
                "route_context.created_at", route_context["created_at"]
            ),
        )
        route = DataRouter(
            training_item=item_id,
            target_role=bundle.dataset_role,
            manifest_context=context,
            acquisition_profile=profile,
        ).route(bundle)
        route.assert_integrity()
        if route.rejected or len(route.accepted) != 3:
            raise OneClickClosureRequestError(
                f"bundle[{index}] DataRouter 拒绝: {route.reason_codes}"
            )
        routes.append(route)
    replay_bundle, replay_route = _select_replay(
        bundles, tuple(routes), data["replay_selector"]
    )
    runtime = Abi12Runtime.load(
        FIXED_PUBLIC_DLL, expected_sha256=FIXED_PUBLIC_DLL_SHA256
    )
    artifact = run_one_click_software_closure(
        runtime=runtime,
        acquisition_profile=profile,
        bundles=bundles,
        route_results=tuple(routes),
        training_requests=require_mapping(
            "training_requests", data["training_requests"]
        ),
        stage_policy_labels=tuple(require_sequence(
            "stage_policy_labels", data["stage_policy_labels"], minimum=1
        )),
        stage_policy_search_spaces=require_mapping(
            "stage_policy_search_spaces", data["stage_policy_search_spaces"]
        ),
        replay_bundle=replay_bundle,
        replay_route_result=replay_route,
        replay_options=_replay_options(data["replay_options"]),
    )
    payload = dict(artifact.as_workbench_payload())
    payload.update(
        {
            "operation": "RUN_ONE_CLICK_TOF_SOFTWARE_CLOSURE",
            "runtime_identity": dict(runtime.identity),
            "input_summary": {
                "bundle_count": len(bundles),
                "capture_count": sum(len(route.accepted) for route in routes),
                "truth_group_count": len({item.truth_group_id for item in bundles}),
                "profile_sha256": profile.content_sha256,
                "profile_version": profile.profile_version,
            },
        }
    )
    return payload


__all__ = [
    "FIXED_PUBLIC_DLL",
    "FIXED_PUBLIC_DLL_SHA256",
    "ONE_CLICK_REQUEST_SCHEMA_VERSION",
    "OneClickClosureRequestError",
    "read_one_click_closure_contract",
    "run_one_click_closure_request",
]
