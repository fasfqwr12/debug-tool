"""统一 ToF 工作台的离线 Profile 快照校验服务。

本服务只在内存中解析并复验快照。只有调用方同时提供外部保存的 SHA-256，
且它与快照递归重算后的 Profile 身份一致时，结果才可作为采集前冻结候选。
校验成功不会自动选择 Profile、连接设备、写数据库或提升发布资格。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .profile_snapshot_io import import_profile_snapshot


PROFILE_SNAPSHOT_VALIDATION_SCHEMA_VERSION = 1
_ORIGIN_POLICY_SECTION = "__PROFILE_ORIGIN_POLICY_V1__"


def _require_mapping(value: object, path: str) -> Mapping[str, Any]:
    """工作台摘要也采用失败关闭，不能靠空字典掩盖导入结构漂移。"""

    if not isinstance(value, Mapping):
        raise ValueError(f"{path} 必须是对象")
    return value


def _origin_policy(profile: Mapping[str, Any]) -> tuple[str, str]:
    """来源策略缺省为真实证据门；合成来源由保留内容块显式覆盖。"""

    provenance = "REAL"
    release_policy = "EVIDENCE_GATED"
    for item in profile.get("global_blocks", ()):
        block = _require_mapping(item, "profile.global_blocks[]")
        if block.get("section_id") != _ORIGIN_POLICY_SECTION:
            continue
        payload = _require_mapping(block.get("payload"), "origin_policy.payload")
        provenance = str(payload.get("provenance_scope", ""))
        release_policy = str(payload.get("release_policy", ""))
        if not provenance or not release_policy:
            raise ValueError("Profile 来源策略块字段不完整")
    return provenance, release_policy


def _stage_summary(item: object) -> dict[str, Any]:
    """把阶段配置压缩为可见事实，不复制大参数载荷。"""

    stage = _require_mapping(item, "profile.stage_configs[]")
    config = _require_mapping(stage.get("stage_config"), "stage_config")
    blocks = stage.get("parameter_blocks", ())
    if not isinstance(blocks, (tuple, list)):
        raise ValueError("stage.parameter_blocks 必须是数组")
    stage_id = int(config["stage_id"])
    return {
        "stage_id": stage_id,
        "stage_name": f"S{stage_id}",
        "stage_config_hash": str(config["stage_config_hash"]),
        "tuning_mode": str(config["tuning_mode"]),
        "frequency_set_hz": config.get("frequency_set_hz"),
        "frequency_set_control_code": config.get("frequency_set_control_code"),
        "ld_setpoint_mv": int(config["ld_setpoint_mv"]),
        "apd_setpoint_mv": int(config["apd_setpoint_mv"]),
        "tx_pulse_width_code": int(config["tx_pulse_width_code"]),
        "accumulation_budget": int(config["accumulation_budget"]),
        "wave_sample_count": int(config["wave_sample_count"]),
        "enabled_feature_mask": int(stage["enabled_feature_mask"]),
        "parameter_sections": [
            str(_require_mapping(block, "stage.parameter_blocks[]")["section_id"])
            for block in blocks
        ],
    }


def _model_summary(item: object) -> dict[str, Any]:
    """显示普通/饱和模型路由与内容身份，避免界面混用系数。"""

    model = _require_mapping(item, "profile.models[]")
    route = _require_mapping(model.get("route"), "model.route")
    parameters = _require_mapping(model.get("parameters"), "model.parameters")
    stage_id = int(route["stage_id"])
    signal_class = int(route["signal_class"])
    signal_names = {1: "NORMAL", 2: "SATURATED_CALCULABLE"}
    return {
        "product_mode": int(route["product_mode"]),
        "stage_id": stage_id,
        "stage_name": f"S{stage_id}",
        "signal_class": signal_names.get(signal_class, f"UNKNOWN_{signal_class}"),
        "feature_schema_version": int(route["feature_schema_version"]),
        "model_id": int(model["model_id"]),
        "model_version": int(model["model_version"]),
        "required_input_mask": int(model["required_input_mask"]),
        "capability_mask": int(model["capability_mask"]),
        "parameter_section": str(parameters["section_id"]),
        "parameter_sha256": str(parameters["content_sha256"]),
    }


def validate_profile_snapshot_payload(
    snapshot_json: str | bytes | bytearray,
    *,
    expected_sha256: str,
) -> dict[str, Any]:
    """严格复验快照并返回可供工作台展示的冻结候选摘要。"""

    if not isinstance(expected_sha256, str) or not expected_sha256.strip():
        raise ValueError("expected_sha256 必填；未绑定外部身份的快照不能冻结")
    document = import_profile_snapshot(
        snapshot_json,
        expected_sha256=expected_sha256,
    )
    root = _require_mapping(document, "snapshot")
    identity = _require_mapping(root.get("identity"), "snapshot.identity")
    profile = _require_mapping(root.get("profile"), "snapshot.profile")
    stages = profile.get("stage_configs", ())
    models = profile.get("models", ())
    if not isinstance(stages, (tuple, list)) or len(stages) != 3:
        raise ValueError("Profile 必须严格包含 S0/S1/S2 三段配置")
    if not isinstance(models, (tuple, list)):
        raise ValueError("Profile models 必须是数组")
    provenance, release_policy = _origin_policy(profile)
    return {
        "success": True,
        "schema_version": PROFILE_SNAPSHOT_VALIDATION_SCHEMA_VERSION,
        "operation": "VALIDATE_PROFILE_SNAPSHOT_IN_MEMORY",
        "status": "IDENTITY_BOUND_PROFILE_READY",
        "identity_bound": True,
        "eligible_for_capture_freeze": True,
        "selected_for_capture": False,
        "profile": {
            "content_sha256": str(identity["content_sha256"]),
            "content_crc32": int(identity["content_crc32"]),
            "content_size_bytes": int(identity["content_size_bytes"]),
            "profile_version": int(identity["profile_version"]),
            "product_mode": int(profile["product_mode"]),
            "capability_mask": int(profile["capability_mask"]),
            "provenance_scope": provenance,
            "release_policy": release_policy,
            "versions": dict(_require_mapping(identity["versions"], "identity.versions")),
            "stage_configs": [_stage_summary(item) for item in stages],
            "models": [_model_summary(item) for item in models],
        },
        "read_only": True,
        "device_connected": False,
        "capture_started": False,
        "database_written": False,
        "release_eligible": False,
        "qualification": {"T1": "NOT_CREATED", "V1": "NOT_RUN", "F1": "NOT_RUN"},
    }


__all__ = [
    "PROFILE_SNAPSHOT_VALIDATION_SCHEMA_VERSION",
    "validate_profile_snapshot_payload",
]
