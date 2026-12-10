"""离线预演一笔新的强制 S0/S1/S2 原子采集事务。

本服务只把调用方显式提供的 Profile、采集计划、版本链和三段现场载荷送入
现有正式契约链。完整载荷仅写入自动清理的临时 SQLite，随后立即重载并由
DataRouter 复验；缺失任何现场 actual 字段时只返回补采问题，不构造 Bundle。
它不连接设备、不读取或写入正式数据库，也不把预演准入等级冒充真实 T1。
"""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Mapping

from .capture_bundle_builder import CaptureGroupFacts
from .capture_cycle_context import (
    CaptureCycleContextError,
    adapt_frozen_capture_cycle,
    freeze_capture_cycle,
)
from .capture_transaction_store import CaptureTransactionStore
from .data_router import route_bundle
from .frame_contract import (
    DatasetRole,
    MetadataPrefixLayout,
    StageId,
    VersionChain,
    WaveformSemantics,
)
from .profile_snapshot_io import (
    ProfileSnapshotError,
    import_profile_snapshot_content,
)


CAPTURE_PREVIEW_SCHEMA_VERSION = 1
CAPTURE_PREVIEW_OPERATION = "PREVIEW_CAPTURE_TRANSACTION_OFFLINE"
CAPTURE_PREVIEW_READY = "READY"
CAPTURE_PREVIEW_BLOCKED = "BLOCKED"

_TOP_LEVEL_FIELDS = frozenset(
    {
        "schema_version",
        "profile_snapshot_json",
        "expected_profile_sha256",
        "expected_profile_crc32",
        "expected_profile_version",
        "capture_plan",
        "version_chain",
        "stage_payloads",
        "training_item_id",
    }
)
_CAPTURE_PLAN_FIELDS = frozenset(
    {
        "experiment_id",
        "recipe_id",
        "truth_group_id",
        "repeat_id",
        "dataset_role",
        "hardware_param_set_id",
        "truth_mm",
        "reflectance_percent",
        "temperature_millic",
        "range_mode",
        "target_mode",
        "environment_mode",
        "waveform_semantics",
        "metadata_prefix_layout",
        "capture_id_prefix",
        "capture_sequence_start",
        "labels",
    }
)
_VERSION_FIELDS = frozenset(
    {
        "device_model",
        "mcu_uid",
        "hardware_version",
        "mcu_firmware_version",
        "fpga_version",
        "protocol_version",
        "host_version",
        "public_c_version",
        "build_hash",
    }
)
_STAGE_KEYS = ("S0", "S1", "S2")


class CapturePreviewRequestError(ValueError):
    """离线预演请求本身不完整或含歧义。"""

    def __init__(self, code: str, path: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.path = path
        self.detail = detail


def _issue(code: str, path: str, detail: str) -> dict[str, str]:
    """问题对象使用稳定代码和字段路径，前端不得解析中文做路由。"""

    return {"code": code, "path": path, "detail": detail}


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """JSON 重复键会改变身份语义，因此在进入 Profile 复验前拒绝。"""

    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise CapturePreviewRequestError(
                "DUPLICATE_JSON_FIELD", key, "JSON 包含重复字段"
            )
        result[key] = value
    return result


def _load_request(source: str | bytes | bytearray | Mapping[str, object]) -> Mapping[str, object]:
    if isinstance(source, Mapping):
        return dict(source)
    if not isinstance(source, (str, bytes, bytearray)):
        raise CapturePreviewRequestError(
            "INVALID_REQUEST", "request", "请求必须是 JSON 文本或对象"
        )
    try:
        value = json.loads(source, object_pairs_hook=_unique_object)
    except CapturePreviewRequestError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CapturePreviewRequestError(
            "INVALID_JSON", "request", f"请求 JSON 无法解析：{exc}"
        ) from exc
    if not isinstance(value, Mapping):
        raise CapturePreviewRequestError(
            "INVALID_REQUEST", "request", "请求根节点必须是对象"
        )
    return value


def _exact_mapping(
    value: object, path: str, fields: frozenset[str]
) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise CapturePreviewRequestError(
            "INVALID_FIELD", path, "必须是对象"
        )
    if any(not isinstance(key, str) for key in value):
        raise CapturePreviewRequestError(
            "INVALID_FIELD", path, "对象字段名必须是文本"
        )
    missing = sorted(fields - set(value))
    if missing:
        raise CapturePreviewRequestError(
            "MISSING_FIELD", f"{path}.{missing[0]}", "必填字段缺失"
        )
    unknown = sorted(set(value) - fields)
    if unknown:
        raise CapturePreviewRequestError(
            "UNKNOWN_FIELD", f"{path}.{unknown[0]}", "包含未冻结字段"
        )
    return value


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CapturePreviewRequestError(
            "INVALID_FIELD", path, "必须是非空文本"
        )
    return value.strip()


def _integer(value: object, path: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CapturePreviewRequestError(
            "INVALID_FIELD", path, "必须是整数且不能是布尔值"
        )
    if minimum is not None and value < minimum:
        raise CapturePreviewRequestError(
            "INVALID_FIELD", path, f"必须不小于 {minimum}"
        )
    return value


def _sha256(value: object, path: str) -> str:
    normalized = _text(value, path).upper()
    if (
        len(normalized) != 64
        or any(ch not in "0123456789ABCDEF" for ch in normalized)
        or set(normalized) == {"0"}
    ):
        raise CapturePreviewRequestError(
            "INVALID_FIELD", path, "必须是非零 64 位十六进制 SHA-256"
        )
    return normalized


def _base_response(
    *, success: bool, status: str, issues: list[dict[str, str]]
) -> dict[str, Any]:
    """所有出口重复声明安全边界，异常路径也不能省略。"""

    return {
        "success": success,
        "schema_version": CAPTURE_PREVIEW_SCHEMA_VERSION,
        "operation": CAPTURE_PREVIEW_OPERATION,
        "status": status,
        "ready": status == CAPTURE_PREVIEW_READY,
        "issues": issues,
        "stage_results": [],
        "profile": None,
        "capture_plan": None,
        "temporary_store": {
            "created": False,
            "temporary_database_written": False,
            "database_deleted_after_preview": True,
            "group_count": 0,
            "frame_count": 0,
        },
        "data_router": {
            "executed": False,
            "integrity_verified": False,
            "accepted_count": 0,
            "rejected_count": 0,
        },
        "qualification": {
            "T1": "NOT_CREATED",
            "V1": "NOT_RUN",
            "F1": "NOT_RUN",
        },
        "device_connected": False,
        "capture_started": False,
        "production_database_written": False,
        "release_eligible": False,
    }


def _profile_summary(profile: object) -> dict[str, Any]:
    return {
        "content_sha256": profile.content_sha256,
        "content_crc32": profile.content_crc32,
        "profile_version": profile.profile_version,
        "product_mode": int(profile.product_mode),
        "stage_configs": [
            {
                "stage_id": int(item.stage_config.stage_id),
                "stage_name": item.stage_config.stage_id.name,
                "stage_config_hash": item.stage_config.stage_config_hash,
                "planned_accumulation": item.stage_config.accumulation_budget,
                "planned_frequency_hz": item.stage_config.frequency_set_hz,
                "wave_sample_count": item.stage_config.wave_sample_count,
            }
            for item in profile.stage_configs
        ],
    }


def _stage_results(
    issues: list[dict[str, str]], *, evaluated: bool
) -> list[dict[str, Any]]:
    """逐段状态只在适配器确实检查过该段后才允许显示 READY。"""

    results = []
    for stage in StageId:
        prefix = stage.name
        selected = [
            item
            for item in issues
            if item["path"] == prefix or item["path"].startswith(prefix + ".")
        ]
        results.append(
            {
                "stage_id": int(stage),
                "stage_name": prefix,
                "status": "READY" if evaluated and not selected else "BLOCKED",
                "issues": selected,
                "missing_fields": [
                    item["path"]
                    for item in selected
                    if item["code"] == "MISSING_FIELD"
                ],
            }
        )
    return results


def import_capture_profile_snapshot(request: Mapping[str, object]):
    """按预演服务的既有规则导入并复验权威 Profile 快照。"""

    return import_profile_snapshot_content(
        _text(request.get("profile_snapshot_json"), "profile_snapshot_json"),
        expected_sha256=_sha256(
            request.get("expected_profile_sha256"),
            "expected_profile_sha256",
        ),
        expected_crc32=_integer(
            request.get("expected_profile_crc32"),
            "expected_profile_crc32",
            minimum=0,
        ),
        expected_profile_version=_integer(
            request.get("expected_profile_version"),
            "expected_profile_version",
            minimum=1,
        ),
    )


def build_capture_cycle_context(
    request: Mapping[str, object],
    profile: object,
    *,
    allowed_roles: tuple[DatasetRole, ...] = (DatasetRole.TRAIN,),
):
    """从已复验 Profile、采集计划和版本链构造唯一冻结上下文。

    旧事务预演默认仍只允许 TRAIN。CaptureFacts 工作台可以显式传入更窄的
    角色白名单，例如合成仿真只允许 SYNTHETIC；调用方不得在采后改写角色。
    """

    plan = _exact_mapping(
        request.get("capture_plan"), "capture_plan", _CAPTURE_PLAN_FIELDS
    )
    version_data = _exact_mapping(
        request.get("version_chain"), "version_chain", _VERSION_FIELDS
    )
    try:
        role = DatasetRole(
            _text(plan["dataset_role"], "capture_plan.dataset_role").upper()
        )
    except ValueError as exc:
        raise CapturePreviewRequestError(
            "INVALID_FIELD",
            "capture_plan.dataset_role",
            "不是冻结的数据角色",
        ) from exc
    normalized_roles = tuple(DatasetRole(item) for item in allowed_roles)
    if role not in normalized_roles:
        raise CapturePreviewRequestError(
            "PREVIEW_ROLE_NOT_ALLOWED",
            "capture_plan.dataset_role",
            "允许角色为 " + ",".join(item.value for item in normalized_roles),
        )
    group = CaptureGroupFacts(
        experiment_id=_text(plan["experiment_id"], "capture_plan.experiment_id"),
        recipe_id=_text(plan["recipe_id"], "capture_plan.recipe_id"),
        truth_group_id=_text(
            plan["truth_group_id"], "capture_plan.truth_group_id"
        ),
        repeat_id=_text(plan["repeat_id"], "capture_plan.repeat_id"),
        dataset_role=role,
        hardware_param_set_id=_sha256(
            plan["hardware_param_set_id"],
            "capture_plan.hardware_param_set_id",
        ),
        profile_hash=profile.content_sha256,
    )
    version = VersionChain(
        **{
            name: (
                _sha256(version_data[name], f"version_chain.{name}")
                if name == "build_hash"
                else _text(version_data[name], f"version_chain.{name}")
            )
            for name in _VERSION_FIELDS
        }
    )
    labels = plan["labels"]
    if not isinstance(labels, Mapping):
        raise CapturePreviewRequestError(
            "INVALID_FIELD", "capture_plan.labels", "必须是键值对象"
        )
    context = freeze_capture_cycle(
        group,
        profile,
        version,
        truth_mm=_integer(plan["truth_mm"], "capture_plan.truth_mm", minimum=0),
        reflectance_percent=plan["reflectance_percent"],
        temperature_millic=_integer(
            plan["temperature_millic"], "capture_plan.temperature_millic"
        ),
        range_mode=_text(plan["range_mode"], "capture_plan.range_mode"),
        target_mode=_text(plan["target_mode"], "capture_plan.target_mode"),
        environment_mode=_text(
            plan["environment_mode"], "capture_plan.environment_mode"
        ),
        waveform_semantics=WaveformSemantics(
            _text(plan["waveform_semantics"], "capture_plan.waveform_semantics")
        ),
        metadata_prefix_layout=MetadataPrefixLayout(
            _text(
                plan["metadata_prefix_layout"],
                "capture_plan.metadata_prefix_layout",
            )
        ),
        capture_id_prefix=_text(
            plan["capture_id_prefix"], "capture_plan.capture_id_prefix"
        ),
        capture_sequence_start=_integer(
            plan["capture_sequence_start"],
            "capture_plan.capture_sequence_start",
            minimum=1,
        ),
        labels={str(key): str(value) for key, value in labels.items()},
    )
    return context


# 兼容已有模块内调用和可能存在的外部测试；新代码使用公开名称。
_capture_inputs = build_capture_cycle_context


def preview_capture_transaction(
    request_json: str | bytes | bytearray | Mapping[str, object],
) -> dict[str, Any]:
    """执行一次离线事务预演；READY 仍不等于真实 T1 或可发布参数。"""

    response = _base_response(
        success=False, status=CAPTURE_PREVIEW_BLOCKED, issues=[]
    )
    try:
        request = _exact_mapping(
            _load_request(request_json), "request", _TOP_LEVEL_FIELDS
        )
        if _integer(request["schema_version"], "schema_version", minimum=1) != 1:
            raise CapturePreviewRequestError(
                "SCHEMA_VERSION_UNSUPPORTED",
                "schema_version",
                "只支持 schema_version=1",
            )
        profile = import_capture_profile_snapshot(request)
        response["profile"] = _profile_summary(profile)
        context = build_capture_cycle_context(request, profile)
        training_item_id = _text(
            request["training_item_id"], "training_item_id"
        )
        response["capture_plan"] = {
            "experiment_id": context.group.experiment_id,
            "recipe_id": context.group.recipe_id,
            "truth_group_id": context.group.truth_group_id,
            "repeat_id": context.group.repeat_id,
            "dataset_role": DatasetRole(context.group.dataset_role).value,
            "hardware_param_set_id": context.group.hardware_param_set_id,
            "training_item_id": training_item_id,
            "stage_requests": [
                dict(context.request_metadata(stage)) for stage in StageId
            ],
        }
        payloads_value = request["stage_payloads"]
        if not isinstance(payloads_value, Mapping):
            raise CapturePreviewRequestError(
                "INVALID_FIELD", "stage_payloads", "必须是 S0/S1/S2 对象"
            )
        missing_stage = [key for key in _STAGE_KEYS if key not in payloads_value]
        if any(not isinstance(key, str) for key in payloads_value):
            raise CapturePreviewRequestError(
                "INVALID_FIELD", "stage_payloads", "阶段键必须是文本 S0/S1/S2"
            )
        unknown_stage = sorted(set(payloads_value) - set(_STAGE_KEYS))
        if missing_stage or unknown_stage:
            issues = [
                _issue(
                    "MISSING_STAGE_PAYLOAD", key, "必须显式提供该阶段载荷"
                )
                for key in missing_stage
            ] + [
                _issue("UNKNOWN_STAGE_PAYLOAD", str(key), "阶段键只能是 S0/S1/S2")
                for key in unknown_stage
            ]
            response["success"] = True
            response["issues"] = issues
            response["stage_results"] = _stage_results(issues, evaluated=False)
            return response
        stage_payloads: dict[StageId, Mapping[str, object]] = {}
        for stage, key in zip(StageId, _STAGE_KEYS, strict=True):
            value = payloads_value[key]
            if not isinstance(value, Mapping):
                raise CapturePreviewRequestError(
                    "INVALID_FIELD", key, "阶段载荷必须是对象"
                )
            stage_payloads[stage] = value
        adaptation = adapt_frozen_capture_cycle(context, stage_payloads)
        if not adaptation.ready or adaptation.built is None:
            issues = [
                _issue(item.code, item.path, item.detail)
                for item in adaptation.issues
            ]
            response["success"] = True
            response["issues"] = issues
            response["stage_results"] = _stage_results(issues, evaluated=True)
            return response

        built = adaptation.built
        temporary_path = ""
        temporary_root = ""
        store_status: dict[str, object] = {}
        with TemporaryDirectory(prefix="tof-capture-preview-") as directory:
            temporary_root = directory
            db_path = Path(directory) / "capture-preview.db"
            temporary_path = str(db_path)
            store = CaptureTransactionStore(db_path)
            receipt = store.log_capture_group(built.bundle)
            restored = CaptureTransactionStore(db_path).load_capture_group(
                built.bundle.truth_group_id
            )
            if restored != built.bundle:
                raise RuntimeError("临时事务重载后与原始 FrameBundle 不一致")
            store_status = store.status()
            routed = route_bundle(
                restored,
                {"item_id": training_item_id, "target_role": "TRAIN"},
                acquisition_profile=profile,
            )
            routed.assert_integrity()
            if len(routed.accepted) != 3 or routed.rejected:
                raise RuntimeError("DataRouter 未原子接受三段预演事务")
            route_summary = {
                "executed": True,
                "integrity_verified": True,
                "item_id": routed.item_id,
                "target_role": routed.target_role.value,
                "route_name": routed.route_name,
                "accepted_count": len(routed.accepted),
                "rejected_count": len(routed.rejected),
                "reason_codes": list(routed.reason_codes),
                "contract_admission_grade": routed.admission_report.grade.value,
                "admission_report_sha256": routed.admission_report_sha256,
                "evidence_scope": "PREVIEW_CONTRACT_ONLY",
                "real_t1_created": False,
            }
            receipt_summary = {
                "truth_group_id": receipt.truth_group_id,
                "bundle_sha256": receipt.bundle_sha256,
                "frame_count": receipt.frame_count,
                "contract_admission_grade": receipt.admission_grade.value,
                "evidence_scope": "PREVIEW_CONTRACT_ONLY",
            }
        database_deleted = not Path(temporary_path).exists()
        directory_deleted = not Path(temporary_root).exists()
        if not database_deleted or not directory_deleted:
            raise RuntimeError("临时预演数据库未按约束自动清理")

        response.update(
            {
                "success": True,
                "status": CAPTURE_PREVIEW_READY,
                "ready": True,
                "issues": [],
                "stage_results": _stage_results([], evaluated=True),
                "temporary_store": {
                    "created": True,
                    "temporary_database_written": True,
                    "database_path": temporary_path,
                    "database_deleted_after_preview": database_deleted,
                    "directory_deleted_after_preview": directory_deleted,
                    "group_count": store_status["group_count"],
                    "frame_count": store_status["frame_count"],
                    "receipt": receipt_summary,
                },
                "data_router": route_summary,
                "qualification": {
                    "T1": "PREVIEW_CONTRACT_ONLY",
                    "V1": "NOT_RUN",
                    "F1": "NOT_RUN",
                },
            }
        )
        return response
    except CapturePreviewRequestError as exc:
        response["issues"] = [_issue(exc.code, exc.path, exc.detail)]
    except ProfileSnapshotError as exc:
        response["issues"] = [
            _issue(
                "PROFILE_IDENTITY_INVALID",
                "profile_snapshot_json",
                str(exc),
            )
        ]
    except (CaptureCycleContextError, TypeError, ValueError) as exc:
        response["issues"] = [
            _issue("CAPTURE_CONTEXT_INVALID", "capture_plan", str(exc))
        ]
    except Exception as exc:
        response["issues"] = [
            _issue("PREVIEW_TRANSACTION_FAILED", "preview", str(exc))
        ]
    response["stage_results"] = _stage_results(
        response["issues"], evaluated=False
    )
    return response


__all__ = [
    "CAPTURE_PREVIEW_BLOCKED",
    "CAPTURE_PREVIEW_OPERATION",
    "CAPTURE_PREVIEW_READY",
    "CAPTURE_PREVIEW_SCHEMA_VERSION",
    "CapturePreviewRequestError",
    "build_capture_cycle_context",
    "import_capture_profile_snapshot",
    "preview_capture_transaction",
]
