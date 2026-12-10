"""生成滑台强制 S0/S1/S2 的离线采集任务包。

本模块位于试验矩阵与现有 legacy_wave 执行器之间，只生成命令意图和现场待
回填清单。计划位置、计划反射率和候选版本链都不是现场事实，因此不会写入
truth_mm、actual_pos_mm 或正式 VersionChain。模块不导入旧滑台大模块，不连接
串口、不移动滑台、不调用采集提供者，也不写任何数据库。
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Mapping

from .frame_contract import (
    DatasetRole,
    MetadataPrefixLayout,
    StageId,
    VersionChain,
    WaveformSemantics,
)
from .profile_contract import ProductMode
from .profile_snapshot_io import (
    ProfileSnapshotError,
    import_profile_snapshot_content,
)
from .slipway_stage_protocol import build_i2_stage_poll_hex


SLIPWAY_DRY_RUN_SCHEMA_VERSION = 1
SLIPWAY_DRY_RUN_OPERATION = "BUILD_SLIPWAY_S0S1S2_DRY_RUN_PACKAGE"
SLIPWAY_DRY_RUN_WAITING = "WAITING_FOR_ACTUALS"
SLIPWAY_DRY_RUN_BLOCKED = "BLOCKED"

_TOP_LEVEL_FIELDS = frozenset(
    {
        "schema_version",
        "profile_snapshot_json",
        "expected_profile_sha256",
        "expected_profile_crc32",
        "expected_profile_version",
        "experiment_id",
        "recipe_id",
        "dataset_role",
        "hardware_param_set_id",
        "training_item_id",
        "device_id",
        "version_chain_candidate",
        "capture_matrix",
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
_MATRIX_FIELDS = frozenset(
    {"positions_mm", "reflectances_percent", "repeats"}
)
_MAX_TRUTH_GROUPS = 10_000


class SlipwayDryRunRequestError(ValueError):
    """任务包请求无法被唯一解释。"""

    def __init__(self, code: str, path: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.path = path
        self.detail = detail


def _issue(code: str, path: str, detail: str) -> dict[str, str]:
    """稳定代码用于自动路由，中文只用于页面说明。"""

    return {"code": code, "path": path, "detail": detail}


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """重复 JSON 字段会破坏任务身份，必须在解析阶段拒绝。"""

    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise SlipwayDryRunRequestError(
                "DUPLICATE_JSON_FIELD", key, "JSON 包含重复字段"
            )
        result[key] = value
    return result


def _load_request(
    source: str | bytes | bytearray | Mapping[str, object],
) -> Mapping[str, object]:
    """同时支持 WebApi JSON 文本和后端直接对象调用。"""

    if isinstance(source, Mapping):
        return dict(source)
    if not isinstance(source, (str, bytes, bytearray)):
        raise SlipwayDryRunRequestError(
            "INVALID_REQUEST", "request", "请求必须是 JSON 文本或对象"
        )
    try:
        value = json.loads(source, object_pairs_hook=_unique_object)
    except SlipwayDryRunRequestError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SlipwayDryRunRequestError(
            "INVALID_JSON", "request", f"请求 JSON 无法解析：{exc}"
        ) from exc
    if not isinstance(value, Mapping):
        raise SlipwayDryRunRequestError(
            "INVALID_REQUEST", "request", "请求根节点必须是对象"
        )
    return value


def _exact_mapping(
    value: object, path: str, fields: frozenset[str]
) -> Mapping[str, object]:
    """对象字段必须完整且无扩展，避免两端各自猜默认值。"""

    if not isinstance(value, Mapping):
        raise SlipwayDryRunRequestError("INVALID_FIELD", path, "必须是对象")
    if any(not isinstance(key, str) for key in value):
        raise SlipwayDryRunRequestError(
            "INVALID_FIELD", path, "对象字段名必须是文本"
        )
    missing = sorted(fields - set(value))
    if missing:
        raise SlipwayDryRunRequestError(
            "MISSING_FIELD", f"{path}.{missing[0]}", "必填字段缺失"
        )
    unknown = sorted(set(value) - fields)
    if unknown:
        raise SlipwayDryRunRequestError(
            "UNKNOWN_FIELD", f"{path}.{unknown[0]}", "包含未冻结字段"
        )
    return value


def _text(value: object, path: str) -> str:
    """读取非空文本并统一去除首尾空白。"""

    if not isinstance(value, str) or not value.strip():
        raise SlipwayDryRunRequestError(
            "INVALID_FIELD", path, "必须是非空文本"
        )
    return value.strip()


def _integer(
    value: object,
    path: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    """布尔值不能借用 Python 的整数继承关系通过契约。"""

    if isinstance(value, bool) or not isinstance(value, int):
        raise SlipwayDryRunRequestError(
            "INVALID_FIELD", path, "必须是整数且不能是布尔值"
        )
    if minimum is not None and value < minimum:
        raise SlipwayDryRunRequestError(
            "INVALID_FIELD", path, f"必须不小于 {minimum}"
        )
    if maximum is not None and value > maximum:
        raise SlipwayDryRunRequestError(
            "INVALID_FIELD", path, f"必须不大于 {maximum}"
        )
    return value


def _number(
    value: object,
    path: str,
    *,
    minimum: float,
    maximum: float | None = None,
) -> int | float:
    """矩阵只接受有限数值，防止 NaN 破坏确定性身份。"""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SlipwayDryRunRequestError("INVALID_FIELD", path, "必须是有限数值")
    number = float(value)
    if not math.isfinite(number) or number < minimum:
        raise SlipwayDryRunRequestError("INVALID_FIELD", path, "数值越界")
    if maximum is not None and number > maximum:
        raise SlipwayDryRunRequestError("INVALID_FIELD", path, "数值越界")
    return int(number) if number.is_integer() else number


def _number_list(
    value: object,
    path: str,
    *,
    minimum: float,
    maximum: float | None = None,
) -> tuple[int | float, ...]:
    """保留调用方矩阵顺序，但拒绝同轴重复值造成重复任务。"""

    if not isinstance(value, list) or not value:
        raise SlipwayDryRunRequestError(
            "INVALID_FIELD", path, "必须是非空数值数组"
        )
    result = tuple(
        _number(item, f"{path}[{index}]", minimum=minimum, maximum=maximum)
        for index, item in enumerate(value)
    )
    if len(set(result)) != len(result):
        raise SlipwayDryRunRequestError(
            "DUPLICATE_MATRIX_VALUE", path, "矩阵值不得重复"
        )
    return result


def _sha256(value: object, path: str) -> str:
    """身份哈希统一为大写十六进制。"""

    normalized = _text(value, path).upper()
    if (
        len(normalized) != 64
        or any(ch not in "0123456789ABCDEF" for ch in normalized)
        or set(normalized) == {"0"}
    ):
        raise SlipwayDryRunRequestError(
            "INVALID_FIELD", path, "必须是非零 64 位十六进制 SHA-256"
        )
    return normalized


def _labels(value: object) -> dict[str, str]:
    """标签只允许文本键值，不能隐式序列化复杂对象。"""

    if not isinstance(value, Mapping):
        raise SlipwayDryRunRequestError("INVALID_FIELD", "labels", "必须是对象")
    result: dict[str, str] = {}
    for key, item in value.items():
        normalized_key = _text(key, "labels.key")
        if not isinstance(item, str):
            raise SlipwayDryRunRequestError(
                "INVALID_FIELD", f"labels.{normalized_key}", "标签值必须是文本"
            )
        result[normalized_key] = item
    return result


def _base_response(
    *, success: bool, status: str, issues: list[dict[str, str]]
) -> dict[str, Any]:
    """每个出口都重复声明无设备动作，异常路径也不能省略。"""

    return {
        "success": success,
        "schema_version": SLIPWAY_DRY_RUN_SCHEMA_VERSION,
        "operation": SLIPWAY_DRY_RUN_OPERATION,
        "status": status,
        "task_package_ready": False,
        "issues": issues,
        "dry_run_package_id": None,
        "profile": None,
        "version_chain_candidate": None,
        "matrix_summary": {
            "position_count": 0,
            "reflectance_count": 0,
            "repeat_count": 0,
            "truth_group_count": 0,
            "command_intent_count": 0,
        },
        "truth_groups": [],
        "preview_request_template_status": SLIPWAY_DRY_RUN_BLOCKED,
        "qualification": {
            "T1": "NOT_CREATED",
            "V1": "NOT_RUN",
            "F1": "NOT_RUN",
        },
        "command_sent": False,
        "device_connected": False,
        "slipway_moved": False,
        "capture_started": False,
        "production_database_written": False,
        "release_eligible": False,
    }


def _canonical_sha256(value: object) -> str:
    """任务包与组身份由规范 JSON 内容寻址。"""

    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def _candidate_version(value: object) -> tuple[VersionChain, dict[str, str]]:
    """校验候选版本链，但仍要求现场再次确认，不能当成实际版本。"""

    data = _exact_mapping(value, "version_chain_candidate", _VERSION_FIELDS)
    normalized = {
        name: _sha256(data[name], f"version_chain_candidate.{name}")
        if name == "build_hash"
        else _text(data[name], f"version_chain_candidate.{name}")
        for name in _VERSION_FIELDS
    }
    try:
        candidate = VersionChain(**normalized)
    except (TypeError, ValueError) as exc:
        raise SlipwayDryRunRequestError(
            "VERSION_CHAIN_CANDIDATE_INVALID",
            "version_chain_candidate",
            str(exc),
        ) from exc
    return candidate, normalized


def _pending_actual_fields(frequency_tuned: bool) -> list[str]:
    """列出单段进入第65节预演前必须由现场提供的事实。"""

    fields = [
        "success",
        "actual_accumulation",
        "wave_format",
        "wave_b64",
        "wave_count",
        "acquisition_complete",
    ]
    if frequency_tuned:
        fields[2:2] = [
            "actual_frequency_hz",
            "actual_frequency_control_code",
        ]
    return fields


def _preview_template(
    *,
    request: Mapping[str, object],
    profile: object,
    group_id: str,
    repeat_id: str,
    capture_prefix: str,
    capture_sequence_start: int,
    planned_target_mm: int | float,
    planned_reflectance: int | float,
    labels: Mapping[str, str],
    frequency_tuned: bool,
) -> dict[str, Any]:
    """模板与第65节请求一一对应，但故意保留空 actual，不能执行。"""

    stage_payloads: dict[str, dict[str, object]] = {}
    for stage_profile in profile.stage_configs:
        stage = stage_profile.stage_config.stage_id
        stage_payloads[stage.name] = {
            "success": None,
            "actual_accumulation": None,
            "add_num_wave": None,
            "actual_frequency_hz": None,
            "actual_frequency_control_code": None,
            "freq_raw": None,
            "wave_format": None,
            "wave_b64": None,
            "wave_count": None,
            "acquisition_complete": None,
            "labels": {"provider": "WAITING_FOR_ACTUALS"},
        }
    return {
        "schema_version": 1,
        "profile_snapshot_json": request["profile_snapshot_json"],
        "expected_profile_sha256": profile.content_sha256,
        "expected_profile_crc32": profile.content_crc32,
        "expected_profile_version": profile.profile_version,
        "capture_plan": {
            "experiment_id": request["experiment_id"],
            "recipe_id": request["recipe_id"],
            "truth_group_id": group_id,
            "repeat_id": repeat_id,
            "dataset_role": DatasetRole.TRAIN.value,
            "hardware_param_set_id": request["hardware_param_set_id"],
            "truth_mm": None,
            "reflectance_percent": None,
            "temperature_millic": None,
            "range_mode": request["range_mode"],
            "target_mode": request["target_mode"],
            "environment_mode": request["environment_mode"],
            "waveform_semantics": request["waveform_semantics"],
            "metadata_prefix_layout": request["metadata_prefix_layout"],
            "capture_id_prefix": capture_prefix,
            "capture_sequence_start": capture_sequence_start,
            "labels": {
                **labels,
                "planned_target_mm": str(planned_target_mm),
                "planned_reflectance_percent": str(planned_reflectance),
            },
        },
        "version_chain": None,
        "stage_payloads": stage_payloads,
        "training_item_id": request["training_item_id"],
    }


def build_slipway_capture_dry_run_package(
    request_source: str | bytes | bytearray | Mapping[str, object],
) -> dict[str, Any]:
    """把位置乘反射率乘重复矩阵展开成原子三段命令意图。"""

    response = _base_response(
        success=False, status=SLIPWAY_DRY_RUN_BLOCKED, issues=[]
    )
    try:
        request = _exact_mapping(
            _load_request(request_source), "request", _TOP_LEVEL_FIELDS
        )
        _integer(request["schema_version"], "schema_version", minimum=1, maximum=1)
        role = _text(request["dataset_role"], "dataset_role").upper()
        if role != DatasetRole.TRAIN.value:
            raise SlipwayDryRunRequestError(
                "DRY_RUN_ROLE_NOT_ALLOWED",
                "dataset_role",
                "任务包只允许 TRAIN 计划",
            )
        profile = import_profile_snapshot_content(
            request["profile_snapshot_json"],
            expected_sha256=_sha256(
                request["expected_profile_sha256"], "expected_profile_sha256"
            ),
            expected_crc32=_integer(
                request["expected_profile_crc32"],
                "expected_profile_crc32",
                minimum=0,
                maximum=0xFFFFFFFF,
            ),
            expected_profile_version=_integer(
                request["expected_profile_version"],
                "expected_profile_version",
                minimum=1,
                maximum=0xFFFFFFFF,
            ),
        )
        stage_order = tuple(
            item.stage_config.stage_id for item in profile.stage_configs
        )
        if stage_order != tuple(StageId):
            raise SlipwayDryRunRequestError(
                "PROFILE_STAGE_ORDER_INVALID",
                "profile_snapshot_json",
                "Profile 必须严格包含 S0、S1、S2",
            )
        _candidate, version_candidate = _candidate_version(
            request["version_chain_candidate"]
        )
        matrix = _exact_mapping(
            request["capture_matrix"], "capture_matrix", _MATRIX_FIELDS
        )
        positions = _number_list(
            matrix["positions_mm"], "capture_matrix.positions_mm", minimum=0
        )
        reflectances = _number_list(
            matrix["reflectances_percent"],
            "capture_matrix.reflectances_percent",
            minimum=0,
            maximum=100,
        )
        repeats = _integer(
            matrix["repeats"],
            "capture_matrix.repeats",
            minimum=1,
            maximum=1000,
        )
        group_count = len(positions) * len(reflectances) * repeats
        if group_count > _MAX_TRUTH_GROUPS:
            raise SlipwayDryRunRequestError(
                "CAPTURE_MATRIX_TOO_LARGE",
                "capture_matrix",
                f"真值组数量不得超过 {_MAX_TRUTH_GROUPS}",
            )
        sequence_start = _integer(
            request["capture_sequence_start"],
            "capture_sequence_start",
            minimum=1,
            maximum=0xFFFFFFFF,
        )
        if sequence_start + group_count * 3 - 1 > 0xFFFFFFFF:
            raise SlipwayDryRunRequestError(
                "CAPTURE_SEQUENCE_OVERFLOW",
                "capture_sequence_start",
                "展开矩阵后采集序号超过 U32",
            )
        experiment_id = _text(request["experiment_id"], "experiment_id")
        recipe_id = _text(request["recipe_id"], "recipe_id")
        hardware_id = _sha256(
            request["hardware_param_set_id"], "hardware_param_set_id"
        )
        training_item = _text(request["training_item_id"], "training_item_id")
        device_id = _text(request["device_id"], "device_id")
        capture_prefix = _text(request["capture_id_prefix"], "capture_id_prefix")
        range_mode = _text(request["range_mode"], "range_mode")
        target_mode = _text(request["target_mode"], "target_mode")
        environment_mode = _text(request["environment_mode"], "environment_mode")
        try:
            semantics = WaveformSemantics(
                _text(request["waveform_semantics"], "waveform_semantics").upper()
            )
            prefix_layout = MetadataPrefixLayout(
                _text(
                    request["metadata_prefix_layout"],
                    "metadata_prefix_layout",
                ).upper()
            )
        except ValueError as exc:
            raise SlipwayDryRunRequestError(
                "INVALID_FIELD", "waveform_contract", str(exc)
            ) from exc
        if (
            semantics is WaveformSemantics.UNKNOWN
            or prefix_layout is MetadataPrefixLayout.UNKNOWN
        ):
            raise SlipwayDryRunRequestError(
                "UNKNOWN_WAVEFORM_CONTRACT",
                "waveform_contract",
                "波形语义和前缀布局不得为 UNKNOWN",
            )
        labels = _labels(request["labels"])

        normalized_identity = {
            "profile_sha256": profile.content_sha256,
            "profile_crc32": profile.content_crc32,
            "profile_version": profile.profile_version,
            "experiment_id": experiment_id,
            "recipe_id": recipe_id,
            "hardware_param_set_id": hardware_id,
            "training_item_id": training_item,
            "device_id": device_id,
            "version_chain_candidate": version_candidate,
            "positions_mm": positions,
            "reflectances_percent": reflectances,
            "repeats": repeats,
            "range_mode": range_mode,
            "target_mode": target_mode,
            "environment_mode": environment_mode,
            "waveform_semantics": semantics.value,
            "metadata_prefix_layout": prefix_layout.value,
            "capture_id_prefix": capture_prefix,
            "capture_sequence_start": sequence_start,
            "labels": labels,
        }
        package_sha256 = _canonical_sha256(normalized_identity)
        package_id = f"DRYRUN-{package_sha256[:24]}"
        frequency_tuned = profile.product_mode == ProductMode.FREQUENCY_TUNED
        groups: list[dict[str, Any]] = []
        group_index = 0
        for position_index, planned_target in enumerate(positions):
            for reflectance_index, planned_reflectance in enumerate(reflectances):
                for repeat_index in range(repeats):
                    group_digest = _canonical_sha256(
                        {
                            "package_sha256": package_sha256,
                            "position_index": position_index,
                            "reflectance_index": reflectance_index,
                            "repeat_index": repeat_index,
                        }
                    )
                    truth_group_id = f"TG-{group_digest[:32]}"
                    repeat_id = f"R{repeat_index + 1:04d}"
                    group_prefix = f"{capture_prefix}-{group_index + 1:06d}"
                    group_sequence = sequence_start + group_index * 3
                    stages: list[dict[str, Any]] = []
                    for stage_profile in profile.stage_configs:
                        config = stage_profile.stage_config
                        stage = StageId(config.stage_id)
                        capture_id = f"{group_prefix}-{stage.name.lower()}"
                        params = {
                            "stage": int(stage),
                            "force_stage": int(stage),
                            "poll_hex": build_i2_stage_poll_hex(stage),
                            "source_tab": "slipway",
                            "debug_source": "slipway",
                            "protocol_cycle": "S0S1S2",
                            "stage_cycle_index": int(stage) + 1,
                            "stage_cycle_count": 3,
                            "sample_repeat": repeat_index + 1,
                            "truth_group_id": truth_group_id,
                            "capture_id": capture_id,
                            "capture_sequence": group_sequence + int(stage),
                            "stage_config_hash": config.stage_config_hash,
                            "profile_version": config.profile_version,
                            "planned_target_mm": planned_target,
                            "planned_reflectance_percent": planned_reflectance,
                        }
                        stages.append(
                            {
                                "stage_id": int(stage),
                                "stage_name": stage.name,
                                "capture_id": capture_id,
                                "capture_sequence": group_sequence + int(stage),
                                "planned_stage_config": {
                                    "stage_config_hash": config.stage_config_hash,
                                    "profile_version": config.profile_version,
                                    "planned_accumulation": config.accumulation_budget,
                                    "planned_frequency_hz": config.frequency_set_hz,
                                    "planned_frequency_control_code": (
                                        config.frequency_set_control_code
                                    ),
                                    "wave_sample_count": config.wave_sample_count,
                                },
                                "command_intent": {
                                    "device_id": device_id,
                                    "function": "legacy_wave",
                                    "params": params,
                                    "save_record": False,
                                },
                                "pending_actual_fields": _pending_actual_fields(
                                    frequency_tuned
                                ),
                                "command_sent": False,
                            }
                        )
                    group_labels = {
                        **labels,
                        "dry_run_package_id": package_id,
                        "matrix_position_index": str(position_index),
                        "matrix_reflectance_index": str(reflectance_index),
                        "matrix_repeat_index": str(repeat_index),
                    }
                    template_request = {
                        **request,
                        "experiment_id": experiment_id,
                        "recipe_id": recipe_id,
                        "hardware_param_set_id": hardware_id,
                        "training_item_id": training_item,
                        "range_mode": range_mode,
                        "target_mode": target_mode,
                        "environment_mode": environment_mode,
                        "waveform_semantics": semantics.value,
                        "metadata_prefix_layout": prefix_layout.value,
                    }
                    groups.append(
                        {
                            "truth_group_id": truth_group_id,
                            "planned_target_mm": planned_target,
                            "planned_reflectance_percent": planned_reflectance,
                            "repeat_id": repeat_id,
                            "field_confirmation_status": SLIPWAY_DRY_RUN_WAITING,
                            "pending_actual_fields": [
                                "actual_pos_mm",
                                "truth_mm",
                                "reflectance_percent_confirmation",
                                "temperature_millic",
                                "version_chain_confirmation",
                                "stage_config_confirmation",
                            ],
                            "stages": stages,
                            "preview_request_template_status": (
                                SLIPWAY_DRY_RUN_WAITING
                            ),
                            "preview_request_template_executable": False,
                            "preview_request_template": _preview_template(
                                request=template_request,
                                profile=profile,
                                group_id=truth_group_id,
                                repeat_id=repeat_id,
                                capture_prefix=group_prefix,
                                capture_sequence_start=group_sequence,
                                planned_target_mm=planned_target,
                                planned_reflectance=planned_reflectance,
                                labels=group_labels,
                                frequency_tuned=frequency_tuned,
                            ),
                        }
                    )
                    group_index += 1

        response.update(
            {
                "success": True,
                "status": SLIPWAY_DRY_RUN_WAITING,
                "task_package_ready": True,
                "dry_run_package_id": package_id,
                "package_sha256": package_sha256,
                "issues": [],
                "profile": {
                    "content_sha256": profile.content_sha256,
                    "content_crc32": profile.content_crc32,
                    "profile_version": profile.profile_version,
                    "product_mode": int(profile.product_mode),
                },
                "version_chain_candidate": {
                    "validated": True,
                    "actual_confirmation_required": True,
                    "value": version_candidate,
                },
                "matrix_summary": {
                    "position_count": len(positions),
                    "reflectance_count": len(reflectances),
                    "repeat_count": repeats,
                    "truth_group_count": len(groups),
                    "command_intent_count": len(groups) * 3,
                },
                "truth_groups": groups,
                "preview_request_template_status": SLIPWAY_DRY_RUN_WAITING,
            }
        )
        return response
    except SlipwayDryRunRequestError as exc:
        response["issues"] = [_issue(exc.code, exc.path, exc.detail)]
    except ProfileSnapshotError as exc:
        response["issues"] = [
            _issue("PROFILE_IDENTITY_INVALID", "profile_snapshot_json", str(exc))
        ]
    except (TypeError, ValueError, OverflowError) as exc:
        response["issues"] = [
            _issue("DRY_RUN_PACKAGE_INVALID", "request", str(exc))
        ]
    except Exception as exc:
        response["issues"] = [
            _issue("DRY_RUN_PACKAGE_FAILED", "dry_run", str(exc))
        ]
    return response


__all__ = [
    "SLIPWAY_DRY_RUN_BLOCKED",
    "SLIPWAY_DRY_RUN_OPERATION",
    "SLIPWAY_DRY_RUN_SCHEMA_VERSION",
    "SLIPWAY_DRY_RUN_WAITING",
    "SlipwayDryRunRequestError",
    "build_slipway_capture_dry_run_package",
]
