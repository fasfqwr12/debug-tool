"""统一 ToF 训练平台的 pywebview/HTTP 公开接口。"""

from __future__ import annotations

import json
import dataclasses
import enum
from importlib import import_module
from threading import Condition, Lock
from time import monotonic
from typing import Any, Mapping
from types import MappingProxyType

from core.tof_platform.synthetic_smoke_service import (
    run_synthetic_stp1,
    tof_platform_status as read_tof_platform_status,
)

from .base import WebApi


_CAPTURE_FACTS_DEVICE_SESSION_MODULE = (
    "core.tof_platform.capture_facts_device_session_service"
)


def _webview_json_value(value: Any) -> Any:
    """把回归结果中的 dataclass、枚举和只读映射转换为 WebView 可序列化值。"""

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, enum.Enum):
        return _webview_json_value(value.value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: _webview_json_value(getattr(value, field.name))
            for field in dataclasses.fields(value)
        }
    if isinstance(value, Mapping):
        return {str(key): _webview_json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_webview_json_value(item) for item in value]
    if isinstance(value, bytes):
        return value.hex().upper()
    if hasattr(value, "__fspath__"):
        return str(value)
    return str(value)
_CAPTURE_FACTS_DEVICE_SESSION_LOCK = Lock()
_CAPTURE_FACTS_DEVICE_SESSION_FIELDS = frozenset(
    {
        "schema_version",
        "profile_snapshot_json",
        "expected_profile_sha256",
        "expected_profile_crc32",
        "expected_profile_version",
        "capture_plan",
        "version_chain",
        "expected_request_id",
        "ack_timeout_ms",
        "stage_timeout_ms",
        "authorization",
    }
)
_CAPTURE_FACTS_DEVICE_AUTHORIZATION_FIELDS = frozenset(
    {"allow_device", "allow_command", "allow_capture", "confirmation"}
)
_CAPTURE_FACTS_DEVICE_CONFIRMATION = (
    "AUTHORIZE_CAPTURE_FACTS_DEVICE_SESSION"
)
_CAPTURE_FACTS_DEVICE_AF = bytes.fromhex(
    "AA EE AF 00 00 00 00 00 BB FF"
)
_CAPTURE_FACTS_DEVICE_EB = bytes.fromhex(
    "AA EE EB 00 00 00 00 00 BB FF"
)
_CAPTURE_FACTS_DEVICE_RX_BUFFER_LIMIT = 1 * 1024 * 1024
_CAPTURE_FACTS_DEVICE_ABSENT = object()
_S1_DEVICE_TRACE_MODULE = (
    "core.tof_platform.s1_device_cross_end_trace_service"
)
_S1_DEVICE_TRACE_CONFIRMATION = (
    "AUTHORIZE_I2_S1_DEVICE_CROSS_END_TRACE"
)


_WORKBENCH_FACT_ORDER = (
    "capture_scope",
    "training_scope",
    "input_integrity",
    "profile_parameters",
    "candidate_delta",
    "replay_result",
    "blockers",
)

_WORKBENCH_DOMAINS: tuple[dict[str, Any], ...] = (
    {
        "id": "capture-admission",
        "label": "采集/导入与数据准入",
        "operation": "capture-admission.read",
        "capture_scope": "同组原子 S0/S1/S2 FrameBundle、StageConfigSnapshot、VersionChain、Profile 身份和真值坐标；H0/H1 仅诊断。",
        "training_scope": "本域只做完整性、来源与 TRAIN/VALIDATE/FINAL_TEST 隔离准入，不在工作台训练算法。",
        "input_requirements": ["FrameBundle(S0/S1/S2)", "StageConfigSnapshot", "VersionChain", "Profile identity", "dataset_role + truth coordinate"],
        "profile_sections": ["STAGE_RUNTIME"],
        "delta_kind": "ADMISSION_ARTIFACT / 无算法参数 Delta",
        "replay_scope": "离线事务预演与 DataRouter 准入事实；不创建真实 T1。",
        "default_blockers": ["真实 T1 必须由获授权的新三段原子采集产生", "V1/F1 尚未执行"],
    },
    {
        "id": "near-field",
        "label": "盲区/近端保护",
        "operation": "near-field.read",
        "capture_scope": "近端边界、前盖/桌面、有效近目标和动态尾迹的 S0/S1/S2 样本。",
        "training_scope": "验证盲区、协议最小输出、物理 skip/delay、逻辑窗口与动态尾迹保护保持独立。",
        "input_requirements": ["T1 三段波形", "真实距离/姿态标签", "物理时序快照", "产品与 Profile 身份"],
        "profile_sections": ["STAGE_RUNTIME", "NEAR_FIELD"],
        "delta_kind": "NEAR_FIELD Delta",
        "replay_scope": "公共 NearFieldGuard 输出与保护原因；API 层不重判。",
        "default_blockers": ["等待已准入近端训练输入", "真实近端 T1/V1 覆盖未闭合"],
    },
    {
        "id": "signal-judge",
        "label": "信号判别",
        "operation": "signal-judge.read",
        "capture_scope": "有目标、无目标、弱信号、饱和、雨雾/前缀散射与干扰三段波形。",
        "training_scope": "固定消费 NearFieldGuard → WaveProcess → SignalJudge → EnvironmentGate；B/L 仅消费已判真候选。",
        "input_requirements": ["T1 三段波形与标签", "候选/特征有效位", "环境标签", "feature_schema_version"],
        "profile_sections": ["WAVE_PROCESS", "SIGNAL_JUDGE", "ENVIRONMENT", "STAGE_FEATURES"],
        "delta_kind": "SIGNAL_JUDGE / ENVIRONMENT Delta",
        "replay_scope": "公共判真状态、原因码与环境门；API 层不找峰、不判真。",
        "default_blockers": ["等待公共 C 候选特征和受控标签", "独立 V1 信号类别覆盖未闭合"],
    },
    {
        "id": "stage-policy",
        "label": "分段策略",
        "operation": "stage-policy.read",
        "capture_scope": "覆盖 ACCEPT/RETRY/跳段/NO_TARGET 的同组三段序列与五维策略输入。",
        "training_scope": "S0=ACCEPT/RETRY/GOTO_S1/GOTO_S2；S1=ACCEPT/RETRY/GOTO_S2；S2=ACCEPT/RETRY/NO_TARGET。",
        "input_requirements": ["判真后候选", "五维特征及有效位", "累加 Trace", "同组 S0→S1→S2 标签"],
        "profile_sections": ["STAGE_POLICY", "ACCUMULATION", "REFINE", "STAGE_FEATURES"],
        "delta_kind": "STAGE_POLICY STP1 Delta",
        "replay_scope": "公共 DLL RangeController Trace；强制采集仅显示 would_action。",
        "default_blockers": ["合成 STP1 不等于真实 T1/V1/F1", "候选 Delta 默认不可发布"],
    },
    {
        "id": "distance-model",
        "label": "精度拟合（普通/饱和）",
        "operation": "distance-model.read",
        "capture_scope": "按产品、S0/S1/S2、普通/饱和信号类采集独立距离与反射率矩阵。",
        "training_scope": "按 product_mode + stage_id + signal_class + feature_schema_version 路由后端拟合。",
        "input_requirements": ["T1 真值距离", "判真后模型特征", "普通/饱和标签", "独立 V1 距离矩阵"],
        "profile_sections": ["REFINE", "STAGE_FEATURES", "MODELS"],
        "delta_kind": "NORMAL / SATURATED MODEL Delta",
        "replay_scope": "分别呈现 model_coverage、distance_valid 与 output_range。",
        "default_blockers": ["等待普通/饱和训练矩阵", "真实普通/饱和 T1/V1 未汇合"],
    },
    {
        "id": "compensation",
        "label": "温度/电压补偿",
        "operation": "compensation.read",
        "capture_scope": "温度/电压网格下的三段波形、真值距离、实际温度与调频/调压现场量。",
        "training_scope": "仅由后端拟合温度/电压补偿及适用域；API 层不拼接公式。",
        "input_requirements": ["T1 温度/电压矩阵", "实际现场量", "距离模型身份", "独立 V1"],
        "profile_sections": ["STAGE_RUNTIME", "COMPENSATION"],
        "delta_kind": "COMPENSATION Delta",
        "replay_scope": "补偿前后后端回放事实、适用域与越界阻塞。",
        "default_blockers": ["等待基础模型身份和温压训练网格", "真实温度/电压覆盖与 V1 未完成"],
    },
    {
        "id": "regression-release",
        "label": "整体回归与发布",
        "operation": "regression-release.read",
        "capture_scope": "同身份 T1、独立 V1、授权 F1 与同组 S0→S1→S2 Trace。",
        "training_scope": "本域不训练；只检查冻结 Profile、Delta、公共 C 回放与资格链。",
        "input_requirements": ["冻结 Profile/Delta 身份", "T1/V1/F1 证据", "公共 DLL/固件版本链", "完整 Controller Trace"],
        "profile_sections": ["ALL FROZEN SECTIONS", "MODELS"],
        "delta_kind": "汇合后的只读候选 Delta 集",
        "replay_scope": "汇合后一次聚焦集成门；失败仅重跑失败影响面。",
        "default_blockers": ["WAIT_AUTH", "训练器缺口与真实 T1/V1/F1 尚未闭合", "设备/Flash/发布授权未提供"],
    },
)

_WORKBENCH_PROVIDERS: dict[str, tuple[tuple[str, str, bool], ...]] = {
    "capture-admission": (
        ("core.tof_platform.capture_admission_workbench_service", "read_capture_admission_workbench", True),
        ("core.tof_platform.capture_contract_service", "capture_contract_status", False),
    ),
    "near-field": (
        ("core.tof_platform.training_workbench_service", "read_near_field_workbench", True),
    ),
    "signal-judge": (
        ("core.tof_platform.training_workbench_service", "read_signal_judge_workbench", True),
    ),
    "stage-policy": (
        ("core.tof_platform.stage_policy_workbench_service", "read_stage_policy_workbench", True),
        ("core.tof_platform.training_workbench_service", "read_stage_policy_workbench", True),
        ("core.tof_platform.synthetic_smoke_service", "tof_platform_status", False),
    ),
    "distance-model": (
        ("core.tof_platform.training_workbench_service", "read_distance_model_workbench", True),
    ),
    "compensation": (
        ("core.tof_platform.training_workbench_service", "read_compensation_workbench", True),
    ),
    "regression-release": (
        ("core.tof_platform.regression_release_workbench_service", "read_regression_release_workbench", True),
        ("core.tof_platform.training_workbench_service", "read_regression_release_workbench", True),
        ("core.tof_platform.software_closure_service", "read_software_closure_contract", True),
        ("core.tof_platform.synthetic_smoke_service", "tof_platform_status", False),
    ),
}

_WORKBENCH_DENIED_FLAGS = (
    "allow_device", "allow_command", "allow_slipway", "allow_capture",
    "allow_database_write", "allow_database_scan", "allow_training",
    "allow_regression", "allow_flash", "allow_release",
)


def _workbench_safety() -> dict[str, bool]:
    return {
        "read_only": True,
        "command_sent": False,
        "device_connected": False,
        "slipway_moved": False,
        "capture_started": False,
        "production_database_written": False,
        "flash_written": False,
        "training_started": False,
        "regression_started": False,
        "release_eligible": False,
    }


def _workbench_domain(domain_id: str) -> dict[str, Any] | None:
    return next((item for item in _WORKBENCH_DOMAINS if item["id"] == domain_id), None)


def _workbench_facts(spec: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "capture_scope": spec["capture_scope"],
        "training_scope": spec["training_scope"],
        "input_integrity": {
            "status": "AWAITING_PROVIDER_FACTS",
            "required": list(spec["input_requirements"]),
        },
        "profile_parameters": {
            "status": "PROFILE_IDENTITY_INJECTED_BY_UI_WHEN_BOUND",
            "sections": list(spec["profile_sections"]),
        },
        "candidate_delta": {"kind": spec["delta_kind"], "status": "NOT_AVAILABLE"},
        "replay_result": {"scope": spec["replay_scope"], "status": "NOT_RUN"},
        "blockers": list(spec["default_blockers"]),
    }


def _parse_workbench_request(request_json: str | None) -> dict[str, Any]:
    if request_json in (None, ""):
        return {}
    value = json.loads(request_json)
    if not isinstance(value, dict):
        raise ValueError("工作台请求根节点必须是对象")
    policy = value.get("execution_policy", {})
    if policy is not None and not isinstance(policy, dict):
        raise ValueError("execution_policy 必须是对象")
    denied = [name for name in _WORKBENCH_DENIED_FLAGS if bool((policy or {}).get(name))]
    if denied:
        raise ValueError("只读工作台拒绝执行权限：" + ", ".join(denied))
    return value


def tof_platform_workbench_manifest(self: Any) -> dict[str, Any]:
    """返回固定七域及安全门；不解析数据、不调用设备或数据库。"""

    return {
        "success": True,
        "schema_version": 1,
        "operation": "READ_TOF_WORKBENCH_MANIFEST",
        "status": "READY",
        "domain_order": [item["id"] for item in _WORKBENCH_DOMAINS],
        "fact_order": list(_WORKBENCH_FACT_ORDER),
        "domains": [{key: value for key, value in item.items()} for item in _WORKBENCH_DOMAINS],
        "authorization_gate": "WAIT_AUTH",
        **_workbench_safety(),
    }


def tof_platform_workbench_read(
    self: Any, domain_id: str, request_json: str | None = "{}"
) -> dict[str, Any]:
    """按 allowlist 转调七域只读服务；缺失服务稳定 fail closed。"""

    spec = _workbench_domain(str(domain_id or ""))
    if spec is None:
        return {
            "success": False,
            "schema_version": 2,
            "operation": "READ_TOF_WORKBENCH_DOMAIN",
            "domain_id": domain_id,
            "status": "BLOCKED",
            "service_available": False,
            "facts": {},
            "blockers": [{"code": "WORKBENCH_DOMAIN_NOT_ALLOWED", "detail": "domain_id 不在固定七域 allowlist"}],
            **_workbench_safety(),
        }

    try:
        request = _parse_workbench_request(request_json)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        return {
            "success": False,
            "schema_version": 1,
            "operation": spec["operation"],
            "domain_id": spec["id"],
            "status": "BLOCKED",
            "service_available": False,
            "facts": _workbench_facts(spec),
            "blockers": [{"code": "WORKBENCH_REQUEST_REJECTED", "detail": str(exc)}],
            **_workbench_safety(),
        }

    attempts: list[str] = []
    for module_name, function_name, accepts_request in _WORKBENCH_PROVIDERS[spec["id"]]:
        try:
            module = import_module(module_name)
            provider = getattr(module, function_name)
            if not callable(provider):
                raise AttributeError(f"{function_name} 不是可调用对象")
        except (ImportError, AttributeError) as exc:
            attempts.append(f"{module_name}.{function_name}: {exc}")
            continue

        try:
            payload = provider(request) if accepts_request else provider()
            if not isinstance(payload, dict):
                raise TypeError("工作台只读服务必须返回 dict")
            return {
                "success": payload.get("success", True) is not False,
                "schema_version": 1,
                "operation": spec["operation"],
                "domain_id": spec["id"],
                "status": payload.get("status", "READY"),
                "service_available": True,
                "provider": f"{module_name}.{function_name}",
                "facts": _workbench_facts(spec),
                "payload": payload,
                **_workbench_safety(),
            }
        except Exception as exc:
            return {
                "success": False,
                "schema_version": 1,
                "operation": spec["operation"],
                "domain_id": spec["id"],
                "status": "BLOCKED",
                "service_available": True,
                "provider": f"{module_name}.{function_name}",
                "facts": _workbench_facts(spec),
                "blockers": [{"code": "WORKBENCH_PROVIDER_FAILED", "detail": str(exc)}],
                **_workbench_safety(),
            }

    return {
        "success": False,
        "schema_version": 1,
        "operation": spec["operation"],
        "domain_id": spec["id"],
        "status": "SERVICE_NOT_AVAILABLE",
        "service_available": False,
        "expected_provider": _WORKBENCH_PROVIDERS[spec["id"]][0][0],
        "facts": _workbench_facts(spec),
        "blockers": [{"code": "SERVICE_NOT_AVAILABLE", "detail": "固定七域对应的只读 provider 不可导入"}],
        "provider_attempts": attempts,
        **_workbench_safety(),
    }


def tof_platform_training_contract(
    self: Any, domain_id: str
) -> dict[str, Any]:
    """读取四个离线训练域的输入模板；不启动训练或外部动作。"""

    try:
        module = import_module("core.tof_platform.training_execution_service")
        return module.read_training_contract(domain_id)
    except Exception as exc:
        return {
            "success": False,
            "operation": "READ_OFFLINE_TRAINING_CONTRACT",
            "domain_id": str(domain_id or ""),
            "status": "BLOCKED",
            "blockers": [{"code": "TRAINING_CONTRACT_FAILED", "detail": str(exc)}],
            **_workbench_safety(),
        }


def tof_platform_run_training(
    self: Any, domain_id: str, request_json: str
) -> dict[str, Any]:
    """执行白名单离线训练器；禁止把任意模块名或外部动作传入后端。"""

    try:
        request = (
            dict(request_json)
            if isinstance(request_json, Mapping)
            else json.loads(request_json)
        )
        if not isinstance(request, dict):
            raise ValueError("训练请求根节点必须是对象")
        module = import_module("core.tof_platform.training_execution_service")
        return module.run_offline_training(domain_id, request)
    except Exception as exc:
        return {
            "success": False,
            "operation": "RUN_OFFLINE_TOF_TRAINING",
            "domain_id": str(domain_id or ""),
            "status": "TRAINING_BLOCKED",
            "blockers": [{"code": "TRAINING_REQUEST_REJECTED", "detail": str(exc)}],
            "training_started": False,
            **_workbench_safety(),
        }


def tof_platform_one_click_closure_contract(self: Any) -> dict[str, Any]:
    """读取一键闭环固定 DTO 与 DLL 身份，不执行算法。"""

    try:
        module = import_module(
            "core.tof_platform.one_click_closure_request_service"
        )
        return module.read_one_click_closure_contract()
    except Exception as exc:
        return {
            "success": False,
            "operation": "READ_ONE_CLICK_TOF_CLOSURE_CONTRACT",
            "status": "BLOCKED",
            "blockers": [
                {"code": "ONE_CLICK_CONTRACT_FAILED", "detail": str(exc)}
            ],
            **_workbench_safety(),
        }


def tof_platform_one_click_closure(
    self: Any, request_json: str
) -> dict[str, Any]:
    """执行固定白名单软件闭环；不接受模块名、DLL 路径或设备命令。"""

    try:
        request = json.loads(request_json)
        if not isinstance(request, dict):
            raise ValueError("一键闭环请求根节点必须是对象")
        module = import_module(
            "core.tof_platform.one_click_closure_request_service"
        )
        result = module.run_one_click_closure_request(request)
        if not isinstance(result, dict):
            raise TypeError("一键闭环服务必须返回 dict")
        return result
    except Exception as exc:
        return {
            "success": False,
            "operation": "RUN_ONE_CLICK_TOF_SOFTWARE_CLOSURE",
            "status": "CLOSED_ON_FAILURE",
            "blockers": [
                {"code": "ONE_CLICK_CLOSURE_FAILED", "detail": str(exc)}
            ],
            "qualification": {
                "T1": "NOT_PROVEN", "V1": "NOT_RUN", "F1": "NOT_RUN"
            },
            **_workbench_safety(),
        }


def tof_platform_qualify_t1_v1_datasets(
    self: Any, request_json: str
) -> dict[str, Any]:
    """离线审计 T1/V1 三段数据资格与隔离；不采集或写库。"""

    try:
        request = json.loads(request_json)
        if not isinstance(request, dict):
            raise ValueError("T1/V1 资格请求根节点必须是对象")
        module = import_module(
            "core.tof_platform.qualification_trace_request_service"
        )
        result = module.run_dataset_qualification_request(request)
        if not isinstance(result, dict):
            raise TypeError("T1/V1 资格服务必须返回 dict")
        return result
    except Exception as exc:
        return {
            "success": False,
            "schema_version": 1,
            "operation": "QUALIFY_T1_V1_DATASETS_OFFLINE",
            "status": "BLOCKED",
            "blockers": [
                {"code": "T1_V1_QUALIFICATION_FAILED", "detail": str(exc)}
            ],
            "qualification": {
                "T1": "NOT_PROVEN",
                "V1": "NOT_PROVEN",
                "F1": "NOT_RUN",
            },
            **_workbench_safety(),
        }


def tof_platform_import_real_t1_v1_evidence(
    self: Any, request_json: str
) -> dict[str, Any]:
    """按原始字节导入 TRAIN/T1 与独立 VALIDATE/V1 并离线复验。"""

    try:
        request = json.loads(request_json)
        if not isinstance(request, dict):
            raise ValueError("真实 T1/V1 证据导入请求根节点必须是对象")
        module = import_module(
            "core.tof_platform.real_evidence_import_service"
        )
        result = module.run_real_evidence_import_request(request)
        if not isinstance(result, dict):
            raise TypeError("真实证据离线导入服务必须返回 dict")
        return result
    except Exception as exc:
        safety = {
            "real_t1_identity_created": False,
            "real_v1_identity_created": False,
            "command_sent": False,
            "device_connected": False,
            "slipway_moved": False,
            "capture_started": False,
            "production_database_read": False,
            "production_database_written": False,
            "flash_written": False,
            "release_eligible": False,
        }
        return {
            "success": False,
            "operation": "IMPORT_AND_QUALIFY_REAL_T1_V1_EVIDENCE_OFFLINE",
            "status": "BLOCKED",
            "import_precheck": {
                "schema_version": 1,
                "status": "BLOCKED",
                "files": {},
                "profile": None,
                "group_counts": {"TRAIN": 0, "VALIDATE": 0},
                "split_isolation": {},
                "blockers": [
                    {
                        "code": "REAL_EVIDENCE_IMPORT_FAILED",
                        "detail": str(exc),
                    }
                ],
                "qualification_request_sha256": None,
                "safety": safety,
            },
            "qualification_request": None,
            "qualification_result": None,
            **safety,
        }


def tof_platform_compare_cross_end_traces(
    self: Any, request_json: str
) -> dict[str, Any]:
    """离线比较同帧公共 DLL 与固件 Trace；不读取连接设备。"""

    try:
        request = json.loads(request_json)
        if not isinstance(request, dict):
            raise ValueError("跨端 Trace 请求根节点必须是对象")
        module = import_module(
            "core.tof_platform.qualification_trace_request_service"
        )
        result = module.run_cross_end_trace_compare_request(request)
        if not isinstance(result, dict):
            raise TypeError("跨端 Trace 比较服务必须返回 dict")
        return result
    except Exception as exc:
        return {
            "success": False,
            "schema_version": 1,
            "operation": "COMPARE_CROSS_END_TRACES_OFFLINE",
            "status": "BLOCKED",
            "blockers": [
                {"code": "CROSS_END_TRACE_COMPARE_FAILED", "detail": str(exc)}
            ],
            "qualification": {"cross_end_trace": "NOT_RUN"},
            **_workbench_safety(),
        }


def tof_platform_status(self: Any) -> dict[str, Any]:
    """返回首屏状态；此入口不加载设备、不修改生产数据。"""

    try:
        return read_tof_platform_status()
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def tof_platform_run_synthetic_stp1(self: Any) -> dict[str, Any]:
    """运行不可发布的合成 STP1 纵向链。"""

    try:
        return run_synthetic_stp1()
    except Exception as exc:
        return {
            "success": False,
            "error": str(exc),
            "mode": "SYNTHETIC",
            "release_policy": "NEVER",
            "release_eligible": False,
            "qualification": {
                "T1": "NOT_RUN", "V1": "NOT_RUN", "F1": "NOT_RUN"
            },
        }


def tof_platform_scan_i2_data(
    self: Any, db_path: str | None = None
) -> dict[str, Any]:
    """只读扫描现有 i2 数据；不写数据库，也不连接设备。"""

    try:
        module = import_module(
            "core.tof_platform.data_ingress_service"
        )
        scan_i2_database = getattr(module, "scan_i2_database")
        if not callable(scan_i2_database):
            raise AttributeError("scan_i2_database 不是可调用对象")
    except (ImportError, AttributeError) as exc:
        return {
            "success": False,
            "error_code": "TOF_DATA_INGRESS_SERVICE_UNAVAILABLE",
            "error": (
                "i2 数据只读扫描服务尚未就绪："
                "core.tof_platform.data_ingress_service "
                "暂不可用或未公开 scan_i2_database。"
            ),
            "detail": str(exc),
            "operation": "SCAN_I2_DATABASE",
            "read_only": True,
            "database_written": False,
            "device_connected": False,
        }

    try:
        result = scan_i2_database(db_path=db_path)
        if not isinstance(result, dict):
            raise TypeError("scan_i2_database 必须返回可 JSON 序列化的 dict")
        return result
    except Exception as exc:
        return {
            "success": False,
            "error_code": "TOF_I2_DATABASE_SCAN_FAILED",
            "error": f"i2 数据库只读扫描失败：{exc}",
            "operation": "SCAN_I2_DATABASE",
            "requested_db_path": db_path,
            "read_only": True,
            "database_written": False,
            "device_connected": False,
        }


def tof_platform_build_stage_calibration_plan(
    self: Any, request_json: str
) -> dict[str, Any]:
    """生成01试验编排，不连接设备、不移动滑台。"""

    try:
        request = json.loads(request_json)
        module = import_module("core.tof_platform.stage_calibration_service")
        return module.build_stage_calibration_plan(request)
    except Exception as exc:
        return {
            "success": False,
            "operation": "BUILD_STAGE_CALIBRATION_PLAN",
            "status": "PLAN_BLOCKED",
            "error": str(exc),
            **_workbench_safety(),
        }


def tof_platform_diagnose_stage_calibration_history(
    self: Any, request_json: str
) -> dict[str, Any]:
    """以H1等级只读诊断历史三段配对数据。"""

    try:
        request = json.loads(request_json)
        module = import_module("core.tof_platform.stage_calibration_service")
        return module.diagnose_stage_calibration_history(request)
    except Exception as exc:
        return {
            "success": False,
            "operation": "DIAGNOSE_STAGE_CALIBRATION_HISTORY",
            "status": "H1_DIAGNOSTIC_BLOCKED",
            "error": str(exc),
            **_workbench_safety(),
        }


def _compact_stage_recursive_rows(value: Any) -> list[dict[str, Any]]:
    """保留页面绘图需要的递归路径摘要，丢弃逐模块 RangeTrace 大对象。"""

    if not isinstance(value, list):
        return []
    fields = (
        "truth_group_id", "repeat_id", "position_mm", "would_path",
        "stage_consumption", "controller_final_state",
    )
    return [
        {field: row.get(field) for field in fields if field in row}
        for row in value if isinstance(row, Mapping)
    ]


def _compact_stage_regression_result(result: dict[str, Any]) -> dict[str, Any]:
    """裁剪工作台不消费的逐帧模块详情；算法结果、证明计数和候选身份不变。"""

    compact = dict(result)
    common_source = compact.get("common_c")
    if isinstance(common_source, Mapping):
        common = dict(common_source)
        common.pop("frames", None)
        common["recursive_replay"] = _compact_stage_recursive_rows(
            common.get("recursive_replay")
        )
        validation_source = common.get("validation")
        if isinstance(validation_source, Mapping):
            validation = dict(validation_source)
            validation.pop("frames", None)
            validation["recursive_replay"] = _compact_stage_recursive_rows(
                validation.get("recursive_replay")
            )
            common["validation"] = validation
        common["compact_response"] = True
        compact["common_c"] = common
        compact["recursive_h1"] = list(common["recursive_replay"])
    legacy_source = compact.get("legacy_comparison")
    if isinstance(legacy_source, Mapping):
        legacy = dict(legacy_source)
        legacy["recursive_h1"] = _compact_stage_recursive_rows(
            legacy.get("recursive_h1")
        )
        compact["legacy_comparison"] = legacy
    compact["compact_response"] = True
    return compact


def tof_platform_regress_stage_calibration_public_c(
    self: Any, request_json: str
) -> dict[str, Any]:
    """以完整同帧三段事务执行当前公共 C；缺任何权威事实即失败关闭。"""

    try:
        request = json.loads(request_json)
        compact_response = request.pop("compact_response", False) is True
        module = import_module("core.tof_platform.stage_calibration_service")
        result = module.regress_stage_calibration_public_c(request)
        normalized = _compact_stage_regression_result(result) if compact_response else result
        return _webview_json_value(normalized)
    except Exception as exc:
        return {
            "success": False,
            "operation": "REGRESS_STAGE_CALIBRATION_PUBLIC_C",
            "status": "PUBLIC_C_REGRESSION_BLOCKED",
            "error": str(exc),
            **_workbench_safety(),
        }


def tof_platform_read_public_stage_policy_source(
    self: Any, target: str = "i2"
) -> dict[str, Any]:
    """读取公共核心仓唯一Profile参数源，不从固件Provider反推当前值。"""

    try:
        module = import_module(
            "core.tof_platform.public_stage_policy_source_service"
        )
        result = module.read_public_stage_policy_source(target)
        if not isinstance(result, dict):
            raise TypeError("公共StagePolicy参数源服务必须返回dict")
        return result
    except Exception as exc:
        return {
            "success": False, "status": "PUBLIC_PROFILE_SOURCE_BLOCKED",
            "error": str(exc), "target": target, "gates": [],
            "read_only": True, "release_eligible": False,
            "flash_written": False,
        }


def tof_platform_commit_public_stage_policy_source(
    self: Any, request_json: str
) -> dict[str, Any]:
    """审核候选并以271/272复回归，通过后原子更新公共Profile参数源。"""

    try:
        module = import_module(
            "core.tof_platform.public_stage_policy_source_service"
        )
        result = module.commit_public_stage_policy_source(request_json)
        if not isinstance(result, dict):
            raise TypeError("公共StagePolicy审核更新服务必须返回dict")
        return result
    except Exception as exc:
        return {
            "success": False, "status": "PUBLIC_PROFILE_UPDATE_BLOCKED",
            "error": str(exc), "source_written": False,
            "release_eligible": False, "firmware_built": False,
            "device_connected": False, "flash_written": False,
        }


def tof_platform_capture_contract_status(self: Any) -> dict[str, Any]:
    """只读返回三段采集契约准备度；不连接设备或创建T1。"""

    try:
        module = import_module("core.tof_platform.capture_contract_service")
        read_status = getattr(module, "capture_contract_status")
        if not callable(read_status):
            raise AttributeError("capture_contract_status 不是可调用对象")
        result = read_status()
        if not isinstance(result, dict):
            raise TypeError("capture_contract_status 必须返回 dict")
        return result
    except Exception as exc:
        return {
            "success": False,
            "error_code": "TOF_CAPTURE_CONTRACT_STATUS_FAILED",
            "error": f"三段采集契约预检失败：{exc}",
            "operation": "CAPTURE_CONTRACT_PREFLIGHT",
            "read_only": True,
            "device_connected": False,
            "capture_started": False,
            "database_written": False,
            "release_eligible": False,
            "qualification": {"T1": "NOT_CREATED", "V1": "NOT_RUN", "F1": "NOT_RUN"},
        }


def tof_platform_validate_profile_snapshot(
    self: Any,
    snapshot_json: str,
    expected_sha256: str,
) -> dict[str, Any]:
    """在内存中复验离线 Profile；不保存文件、不选择设备配置。"""

    try:
        module = import_module("core.tof_platform.profile_snapshot_service")
        validate = getattr(module, "validate_profile_snapshot_payload")
        if not callable(validate):
            raise AttributeError("validate_profile_snapshot_payload 不是可调用对象")
        result = validate(snapshot_json, expected_sha256=expected_sha256)
        if not isinstance(result, dict):
            raise TypeError("Profile 校验服务必须返回 dict")
        return result
    except Exception as exc:
        return {
            "success": False,
            "error_code": "TOF_PROFILE_SNAPSHOT_VALIDATION_FAILED",
            "error": f"Profile 快照校验失败：{exc}",
            "operation": "VALIDATE_PROFILE_SNAPSHOT_IN_MEMORY",
            "identity_bound": False,
            "eligible_for_capture_freeze": False,
            "selected_for_capture": False,
            "read_only": True,
            "device_connected": False,
            "capture_started": False,
            "database_written": False,
            "release_eligible": False,
            "qualification": {"T1": "NOT_CREATED", "V1": "NOT_RUN", "F1": "NOT_RUN"},
        }


def tof_platform_build_firmware_profile_export(
    self: Any, request_json: str
) -> dict[str, Any]:
    """只在内存生成 i2/J58 Profile 的候选 C99 文件；不写固件或设备。"""

    try:
        module = import_module("core.tof_platform.firmware_profile_export_service")
        build_export = getattr(module, "build_firmware_profile_export")
        if not callable(build_export):
            raise AttributeError("build_firmware_profile_export 不是可调用对象")
        result = build_export(request_json)
        if not isinstance(result, dict):
            raise TypeError("固件 Profile 导出服务必须返回 dict")
        return result
    except Exception as exc:
        return {
            "success": False,
            "schema_version": 2,
            "operation": "BUILD_FIRMWARE_PROFILE_EXPORT_IN_MEMORY",
            "status": "BLOCKED",
            "error_code": "TOF_FIRMWARE_PROFILE_EXPORT_FAILED",
            "error": f"固件只读 Profile 候选包生成失败：{exc}",
            "files": [],
            "firmware_project_written": False,
            "device_connected": False,
            "slipway_moved": False,
            "capture_started": False,
            "production_database_written": False,
            "flash_written": False,
            "release_eligible": False,
            "qualification": {"T1": "NOT_RUN", "V1": "NOT_RUN", "F1": "NOT_RUN"},
        }


def tof_platform_preflight_firmware_profile_install(
    self: Any, request_json: str
) -> dict[str, Any]:
    """只读预检候选四件套和 Keil 工程；不创建目录、备份或源文件。"""

    try:
        module = import_module("core.tof_platform.firmware_profile_install_service")
        preflight = getattr(module, "preflight_firmware_profile_install")
        if not callable(preflight):
            raise AttributeError("preflight_firmware_profile_install 不是可调用对象")
        result = preflight(request_json)
        if not isinstance(result, dict):
            raise TypeError("固件 Profile 安装预检服务必须返回 dict")
        return result
    except Exception as exc:
        return {
            "success": False,
            "schema_version": 1,
            "operation": "PREFLIGHT_READ_ONLY_TOF_PROFILE_PROVIDER_INSTALL",
            "status": "BLOCKED",
            "error_code": "TOF_FIRMWARE_PROFILE_INSTALL_PREFLIGHT_FAILED",
            "error": f"固件只读 Profile 安装预检失败：{exc}",
            "install_plan_sha256": None,
            "project_file_modified": False,
            "firmware_files_written": False,
            "backup_created": False,
            "device_connected": False,
            "flash_written": False,
            "build_started": False,
            "qualification": {"T1": "NOT_RUN", "V1": "NOT_RUN", "F1": "NOT_RUN"},
        }


def tof_platform_install_firmware_profile_package(
    self: Any, request_json: str
) -> dict[str, Any]:
    """经独立授权后原子安装只读 Provider；不编译、不连接设备、不写 Flash。"""

    try:
        module = import_module("core.tof_platform.firmware_profile_install_service")
        install = getattr(module, "install_firmware_profile_package")
        if not callable(install):
            raise AttributeError("install_firmware_profile_package 不是可调用对象")
        result = install(request_json)
        if not isinstance(result, dict):
            raise TypeError("固件 Profile 安装服务必须返回 dict")
        return result
    except Exception as exc:
        return {
            "success": False,
            "schema_version": 1,
            "operation": "INSTALL_READ_ONLY_TOF_PROFILE_PROVIDER",
            "status": "BLOCKED",
            "error_code": "TOF_FIRMWARE_PROFILE_INSTALL_FAILED",
            "error": f"固件只读 Profile 安装失败：{exc}",
            "project_file_modified": False,
            "firmware_files_written": False,
            "backup_created": False,
            "rollback_performed": False,
            "device_connected": False,
            "flash_written": False,
            "build_started": False,
            "qualification": {"T1": "NOT_RUN", "V1": "NOT_RUN", "F1": "NOT_RUN"},
        }


def tof_platform_preview_capture_transaction(
    self: Any, request_json: str
) -> dict[str, Any]:
    """离线预演新三段事务；只允许临时库且不连接设备。"""

    try:
        module = import_module("core.tof_platform.capture_preview_service")
        preview = getattr(module, "preview_capture_transaction")
        if not callable(preview):
            raise AttributeError("preview_capture_transaction 不是可调用对象")
        result = preview(request_json)
        if not isinstance(result, dict):
            raise TypeError("三段事务预演服务必须返回 dict")
        return result
    except Exception as exc:
        return {
            "success": False,
            "schema_version": 1,
            "operation": "PREVIEW_CAPTURE_TRANSACTION_OFFLINE",
            "status": "BLOCKED",
            "ready": False,
            "issues": [
                {
                    "code": "TOF_CAPTURE_PREVIEW_FAILED",
                    "path": "preview",
                    "detail": str(exc),
                }
            ],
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


def tof_platform_build_slipway_capture_dry_run_package(
    self: Any, request_json: str
) -> dict[str, Any]:
    """生成滑台三段离线任务包；不发命令、不移动滑台、不写数据库。"""

    try:
        module = import_module(
            "core.tof_platform.slipway_capture_dry_run_service"
        )
        build_package = getattr(
            module, "build_slipway_capture_dry_run_package"
        )
        if not callable(build_package):
            raise AttributeError(
                "build_slipway_capture_dry_run_package 不是可调用对象"
            )
        result = build_package(request_json)
        if not isinstance(result, dict):
            raise TypeError("滑台 dry-run 服务必须返回 dict")
        return result
    except Exception as exc:
        return {
            "success": False,
            "schema_version": 1,
            "operation": "BUILD_SLIPWAY_S0S1S2_DRY_RUN_PACKAGE",
            "status": "BLOCKED",
            "task_package_ready": False,
            "issues": [
                {
                    "code": "TOF_SLIPWAY_DRY_RUN_FAILED",
                    "path": "dry_run",
                    "detail": str(exc),
                }
            ],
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
            "preview_request_template_status": "BLOCKED",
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


def _run_capture_matrix_bridge(
    request_json: str,
    *,
    provider_name: str,
    operation: str,
) -> dict[str, Any]:
    """调用矩阵编排核心；API 层不补造 actual，也不隐式绑定硬件。"""

    provider_path = (
        "core.tof_platform.capture_matrix_session_service."
        f"{provider_name}"
    )
    try:
        module = import_module(
            "core.tof_platform.capture_matrix_session_service"
        )
        provider = getattr(module, provider_name)
        if not callable(provider):
            raise AttributeError(f"{provider_name} 不是可调用对象")
        # 真实 run 故意不注入未经证明的旧运行时对象；核心会在动作前返回
        # HARDWARE_ADAPTERS_REQUIRED，避免把标签字段当滑台或反射率反馈。
        result = provider(request_json)
        if not isinstance(result, dict):
            raise TypeError("矩阵编排服务必须返回 dict")
        return result
    except Exception as exc:
        return {
            "success": False,
            "schema_version": 1,
            "operation": operation,
            "status": "BLOCKED",
            "state": "STOPPED_BEFORE_ACTION",
            "issues": [
                {
                    "code": "CAPTURE_MATRIX_BRIDGE_FAILED",
                    "path": provider_path,
                    "detail": str(exc),
                }
            ],
            "failure": {
                "code": "CAPTURE_MATRIX_BRIDGE_FAILED",
                "path": provider_path,
                "detail": str(exc),
            },
            "group_count": 0,
            "group_cursor": 0,
            "completed_group_count": 0,
            "truth_groups": [],
            "group_results": [],
            "command_sent": False,
            "device_connected": False,
            "slipway_moved": False,
            "capture_started": False,
            "production_database_written": False,
            "flash_written": False,
            "release_eligible": False,
        }


def tof_platform_plan_capture_matrix_session(
    self: Any, request_json: str
) -> dict[str, Any]:
    """只读展开位置×反射率×重复×三段矩阵，零设备动作。"""

    return _run_capture_matrix_bridge(
        request_json,
        provider_name="plan_capture_matrix_session",
        operation="PLAN_CAPTURE_MATRIX_SESSION_READ_ONLY",
    )


def tof_platform_simulate_capture_matrix_session(
    self: Any, request_json: str
) -> dict[str, Any]:
    """用显式 synthetic actual 运行组级状态机；结果永不可发布。"""

    return _run_capture_matrix_bridge(
        request_json,
        provider_name="simulate_capture_matrix_session",
        operation="SIMULATE_CAPTURE_MATRIX_SESSION",
    )


def tof_platform_run_capture_matrix_session(
    self: Any, request_json: str
) -> dict[str, Any]:
    """经矩阵独立授权复用现有滑台、转靶和唯一串口执行整批。"""

    provider_path = (
        "core.tof_platform.capture_matrix_session_service."
        "run_capture_matrix_session"
    )
    transport: _CaptureFactsSerialManagerTransport | None = None
    manager: Any = None
    previous_exclusive: Any = _CAPTURE_FACTS_DEVICE_ABSENT
    restore_required = False
    lock_acquired = False
    result: dict[str, Any] | None = None
    failure: tuple[str, str, str] | None = None
    try:
        request = json.loads(request_json)
        if not isinstance(request, dict):
            raise ValueError("矩阵请求根节点必须是对象")
        raw_debug_session_id = request.get(
            "debug_session_id", request.get("session_id")
        )
        try:
            debug_session_id = int(raw_debug_session_id)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "真实矩阵必须显式绑定当前活动 debug_session_id"
            ) from exc
        if debug_session_id <= 0:
            raise ValueError(
                "真实矩阵必须显式绑定当前活动 debug_session_id"
            )
        authorization = request.get("authorization")
        if not isinstance(authorization, Mapping) or authorization.get(
            "allow_database_write"
        ) is not True:
            raise ValueError("真实矩阵写入当前会话需要 allow_database_write=true")
        if (
            request.get("session_id") not in (None, "")
            and int(request["session_id"]) != debug_session_id
        ):
            raise ValueError("session_id 与 debug_session_id 不一致")
        from core.debug_db import session_validate_capture_target

        session_gate = session_validate_capture_target(debug_session_id)
        if session_gate.get("success") is not True:
            raise ValueError(
                "调试会话不可写："
                + str(session_gate.get("status") or "SESSION_REJECTED")
            )
        request.pop("session_id", None)
        request["debug_session_id"] = debug_session_id

        matrix_module = import_module(
            "core.tof_platform.capture_matrix_session_service"
        )
        provider = getattr(matrix_module, "run_capture_matrix_session")
        if not callable(provider):
            raise AttributeError("run_capture_matrix_session 不是可调用对象")

        # 先让核心严格解析 JSON、dry-run 包和矩阵独立授权。缺授权或合同错误
        # 时直接返回，尚未取得串口、滑台或转靶对象。只有缺适配器这一预期
        # 结果才允许进入生产接线。
        validation = provider(request)
        validation_failure = (
            validation.get("failure") if isinstance(validation, Mapping) else None
        )
        if not (
            isinstance(validation_failure, Mapping)
            and validation_failure.get("code") == "HARDWARE_ADAPTERS_REQUIRED"
        ):
            if not isinstance(validation, dict):
                raise TypeError("矩阵核心预检必须返回 dict")
            return validation

        # 这是服务端在矩阵独立授权已经通过后做的显式权限降维，不读取或
        # 继承页面上的单组授权状态。
        request["device_session_authorization"] = {
            "allow_device": True,
            "allow_command": True,
            "allow_capture": True,
            "confirmation": _CAPTURE_FACTS_DEVICE_CONFIRMATION,
        }

        if not _CAPTURE_FACTS_DEVICE_SESSION_LOCK.acquire(blocking=False):
            failure = (
                "CAPTURE_MATRIX_DEVICE_SESSION_BUSY",
                "serial_manager",
                "已有单组或矩阵 CaptureFacts 设备会话占用全局串口",
            )
        else:
            lock_acquired = True
            manager = _capture_facts_serial_manager()
            transport = _CaptureFactsSerialManagerTransport(manager, 1)
            if not transport.is_connected():
                failure = (
                    "CAPTURE_MATRIX_SERIAL_NOT_CONNECTED",
                    "serial_manager",
                    "必须复用已连接的全局 serial_manager；API 不会建立连接",
                )
            else:
                previous_exclusive = getattr(
                    manager, "_raw_debug_exclusive",
                    _CAPTURE_FACTS_DEVICE_ABSENT,
                )
                restore_required = True
                setattr(manager, "_raw_debug_exclusive", True)
                runtime_module = import_module(
                    "core.tof_platform.capture_matrix_runtime_adapters"
                )
                capture_module = import_module(
                    "core.tof_platform."
                    "capture_matrix_capture_session_adapter"
                )
                slipway = runtime_module.DeviceHubSlipwayMotionAdapter()
                reflectance = (
                    runtime_module.DeviceHubRotaryReflectanceAdapter()
                )
                capture = capture_module.CaptureMatrixCaptureSessionAdapter(
                    transport
                )
                provider_result = provider(
                    request, slipway, reflectance, capture
                )
                if not isinstance(provider_result, dict):
                    raise TypeError("矩阵执行服务必须返回 dict")
                result = provider_result
                # transport 是串口实际动作的最终事实源；只允许把 false 提升为
                # 已发生，绝不覆盖核心已经记录的失败状态。
                result["device_connected"] = bool(
                    result.get("device_connected")
                    or transport.device_connected
                )
                result["command_sent"] = bool(
                    result.get("command_sent") or transport.command_sent
                )
                result["capture_started"] = bool(
                    result.get("capture_started")
                    or transport.capture_started
                )
    except Exception as exc:
        failure = (
            "CAPTURE_MATRIX_DEVICE_BRIDGE_FAILED",
            provider_path,
            str(exc),
        )
    finally:
        if transport is not None:
            try:
                transport.close()
            except Exception as exc:
                failure = (
                    "CAPTURE_MATRIX_SERIAL_CALLBACK_RESTORE_FAILED",
                    "serial_manager.off_data",
                    str(exc),
                )
                result = None
        if restore_required:
            try:
                if previous_exclusive is _CAPTURE_FACTS_DEVICE_ABSENT:
                    if hasattr(manager, "_raw_debug_exclusive"):
                        delattr(manager, "_raw_debug_exclusive")
                else:
                    setattr(
                        manager, "_raw_debug_exclusive", previous_exclusive
                    )
            except Exception as exc:
                failure = (
                    "CAPTURE_MATRIX_RAW_EXCLUSIVE_RESTORE_FAILED",
                    "serial_manager._raw_debug_exclusive",
                    str(exc),
                )
                result = None
        if lock_acquired:
            _CAPTURE_FACTS_DEVICE_SESSION_LOCK.release()

    if failure is not None:
        return {
            "success": False,
            "schema_version": 1,
            "operation": "RUN_CAPTURE_MATRIX_SESSION",
            "status": "STOPPED_BEFORE_ACTION",
            "state": "STOPPED_BEFORE_ACTION",
            "issues": [
                {"code": failure[0], "path": failure[1],
                 "detail": failure[2]}
            ],
            "failure": {
                "code": failure[0], "path": failure[1],
                "detail": failure[2],
            },
            "group_count": 0,
            "group_cursor": 0,
            "completed_group_count": 0,
            "truth_groups": [],
            "group_results": [],
            "command_sent": bool(transport and transport.command_sent),
            "device_connected": bool(
                transport and transport.device_connected
            ),
            "slipway_moved": False,
            "capture_started": bool(
                transport and transport.capture_started
            ),
            "production_database_written": False,
            "flash_written": False,
            "training_started": False,
            "regression_started": False,
            "release_eligible": False,
        }
    if result is None:
        return {
            "success": False, "schema_version": 1,
            "operation": "RUN_CAPTURE_MATRIX_SESSION",
            "status": "STOPPED_BEFORE_ACTION",
            "state": "STOPPED_BEFORE_ACTION",
            "issues": [{
                "code": "CAPTURE_MATRIX_NO_RESULT",
                "path": provider_path, "detail": "矩阵执行没有返回结果",
            }],
            "failure": {
                "code": "CAPTURE_MATRIX_NO_RESULT",
                "path": provider_path, "detail": "矩阵执行没有返回结果",
            },
            "command_sent": False, "device_connected": False,
            "slipway_moved": False, "capture_started": False,
            "production_database_written": False,
            "flash_written": False, "release_eligible": False,
        }
    return result


def _run_capture_facts_bridge(
    request_json: str,
    *,
    provider_name: str,
    operation: str,
) -> dict[str, Any]:
    """透传 CaptureFacts 请求；核心未就绪或执行异常时统一失败关闭。"""

    provider_path = (
        "core.tof_platform.capture_facts_workbench_service."
        f"{provider_name}"
    )
    try:
        module = import_module(
            "core.tof_platform.capture_facts_workbench_service"
        )
        provider = getattr(module, provider_name)
        if not callable(provider):
            raise AttributeError(f"{provider_name} 不是可调用对象")
        result = provider(request_json)
        if not isinstance(result, dict):
            raise TypeError("CaptureFacts 工作台服务必须返回 dict")
        return result
    except Exception as exc:
        return {
            "success": False,
            "schema_version": 1,
            "operation": operation,
            "status": "BLOCKED_BY_CAPTURE_FACTS",
            "issues": [
                {
                    "code": "BLOCKED_BY_CAPTURE_FACTS",
                    "path": provider_path,
                    "detail": str(exc),
                }
            ],
            **_workbench_safety(),
        }


def tof_platform_import_capture_facts(
    self: Any, request_json: str
) -> dict[str, Any]:
    """导入同一采集事务的 CaptureFacts；API 层不改写核心事实。"""

    return _run_capture_facts_bridge(
        request_json,
        provider_name="run_capture_facts_workbench_request",
        operation="IMPORT_CAPTURE_FACTS",
    )


def tof_platform_run_capture_facts_simulation(
    self: Any, request_json: str
) -> dict[str, Any]:
    """运行不可发布的 CaptureFacts 合成工作台请求。"""

    return _run_capture_facts_bridge(
        request_json,
        provider_name="run_synthetic_capture_facts_workbench_request",
        operation="RUN_CAPTURE_FACTS_SIMULATION",
    )


class _CaptureFactsDeviceRequestError(ValueError):
    """设备会话 WebApi 前置安全门错误。"""

    def __init__(self, code: str, path: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.path = path
        self.detail = detail


def _device_session_unique_object(
    pairs: list[tuple[str, object]],
) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _CaptureFactsDeviceRequestError(
                "DUPLICATE_JSON_FIELD", key, "JSON 包含重复字段"
            )
        result[key] = value
    return result


def _authorized_device_session_request(request_json: str) -> dict[str, object]:
    """只验证执行授权与外层形状，不补字段、不改写核心请求。"""

    if not isinstance(request_json, str):
        raise _CaptureFactsDeviceRequestError(
            "INVALID_DEVICE_SESSION_REQUEST",
            "request",
            "设备会话请求必须是 JSON 文本",
        )
    try:
        request = json.loads(
            request_json, object_pairs_hook=_device_session_unique_object
        )
    except _CaptureFactsDeviceRequestError:
        raise
    except json.JSONDecodeError as exc:
        raise _CaptureFactsDeviceRequestError(
            "INVALID_DEVICE_SESSION_JSON",
            "request",
            f"JSON 无法解析：{exc}",
        ) from exc
    if not isinstance(request, dict):
        raise _CaptureFactsDeviceRequestError(
            "INVALID_DEVICE_SESSION_REQUEST",
            "request",
            "设备会话请求根节点必须是对象",
        )

    missing = sorted(_CAPTURE_FACTS_DEVICE_SESSION_FIELDS - set(request))
    unknown = sorted(set(request) - _CAPTURE_FACTS_DEVICE_SESSION_FIELDS)
    if missing:
        raise _CaptureFactsDeviceRequestError(
            "MISSING_DEVICE_SESSION_FIELD", missing[0], "必填字段缺失"
        )
    if unknown:
        raise _CaptureFactsDeviceRequestError(
            "UNKNOWN_DEVICE_SESSION_FIELD", unknown[0], "包含未冻结字段"
        )

    authorization = request["authorization"]
    if not isinstance(authorization, dict):
        raise _CaptureFactsDeviceRequestError(
            "DEVICE_SESSION_AUTHORIZATION_REQUIRED",
            "authorization",
            "执行授权必须是对象",
        )
    missing_auth = sorted(
        _CAPTURE_FACTS_DEVICE_AUTHORIZATION_FIELDS - set(authorization)
    )
    unknown_auth = sorted(
        set(authorization) - _CAPTURE_FACTS_DEVICE_AUTHORIZATION_FIELDS
    )
    if missing_auth or unknown_auth:
        path = missing_auth[0] if missing_auth else unknown_auth[0]
        raise _CaptureFactsDeviceRequestError(
            "DEVICE_SESSION_AUTHORIZATION_REQUIRED",
            f"authorization.{path}",
            "授权字段必须严格匹配冻结合同",
        )
    for name in ("allow_device", "allow_command", "allow_capture"):
        if type(authorization[name]) is not bool or not authorization[name]:
            raise _CaptureFactsDeviceRequestError(
                "DEVICE_SESSION_AUTHORIZATION_REQUIRED",
                f"authorization.{name}",
                "设备执行要求三个授权布尔值均严格为 true",
            )
    if authorization["confirmation"] != _CAPTURE_FACTS_DEVICE_CONFIRMATION:
        raise _CaptureFactsDeviceRequestError(
            "DEVICE_SESSION_AUTHORIZATION_REQUIRED",
            "authorization.confirmation",
            "确认串与冻结设备采集授权不匹配",
        )

    request_id = request["expected_request_id"]
    if (
        isinstance(request_id, bool)
        or not isinstance(request_id, int)
        or not 1 <= request_id <= 0xFFFFFFFF
    ):
        raise _CaptureFactsDeviceRequestError(
            "INVALID_DEVICE_SESSION_REQUEST_ID",
            "expected_request_id",
            "必须是 1..0xFFFFFFFF 的 U32",
        )
    return request


class _CaptureFactsSerialManagerTransport:
    """把唯一 serial_manager 收窄成核心设备会话所需的五个方法。"""

    def __init__(self, manager: Any, expected_request_id: int) -> None:
        self._manager = manager
        self._expected_request_id = expected_request_id
        self.command_sent = False
        self.device_connected = False
        self.capture_started = False
        self._rx_condition = Condition()
        self._rx_buffer = bytearray()
        self._rx_failure: RuntimeError | None = None
        self._collector_registered = False
        self._closed = False

    def is_connected(self) -> bool:
        connected = bool(self._manager.is_connected())
        self.device_connected = self.device_connected or connected
        return connected

    def bind_expected_request_id(self, expected_request_id: int) -> None:
        """组间重绑唯一 request_id，并丢弃上一组残留输入。"""

        if (
            isinstance(expected_request_id, bool)
            or not isinstance(expected_request_id, int)
            or not 1 <= expected_request_id <= 0xFFFFFFFF
        ):
            raise ValueError("expected_request_id 必须是非零 U32")
        self._expected_request_id = expected_request_id
        # 延迟到首组真正 run 才注册回调和清输入。整批静态 preflight 失败时，
        # serial_manager 除只读连接检查外没有回调、清缓冲或写命令动作。
        if self._collector_registered:
            self.reset_input_buffer()
        else:
            self.start()

    def _validate_command(self, payload: bytes) -> None:
        if payload in (
            _CAPTURE_FACTS_DEVICE_AF,
            _CAPTURE_FACTS_DEVICE_EB,
        ):
            return
        if (
            len(payload) == 10
            and payload[:3] == b"\xAA\xEE\xE9"
            and payload[3] in (0, 1, 2)
            and payload[4:8] == b"\x00\x00\x00\x00"
            and payload[8:] == b"\xBB\xFF"
        ):
            return
        if (
            len(payload) == 10
            and payload[:3] == b"\xAA\xEE\xCC"
            and payload[3] in (0, 1, 2)
            and int.from_bytes(payload[4:8], "big")
            == self._expected_request_id
            and payload[8:] == b"\xBB\xFF"
        ):
            return
        raise ValueError(
            "CaptureFacts 设备会话拒绝冻结合同之外的串口命令"
        )

    def write(self, data: bytes | bytearray | memoryview) -> Any:
        payload = bytes(data)
        self._validate_command(payload)
        # write 抛错时字节仍可能已部分离开驱动，因此按保守口径记录已发送。
        self.command_sent = True
        if payload[:3] == b"\xAA\xEE\xCC":
            self.capture_started = True
        written = self._manager.write(payload)
        # 现有 serial_manager 使用 bool，核心 transport 使用字节数或 None。
        if type(written) is bool:
            return len(payload) if written else 0
        return written

    def on_data(self, callback: Any) -> Any:
        return self._manager.on_data(callback)

    def off_data(self, callback: Any) -> Any:
        return self._manager.off_data(callback)

    def reset_input_buffer(self) -> Any:
        result = self._manager.reset_input_buffer()
        with self._rx_condition:
            self._rx_buffer.clear()
            self._rx_failure = None
        return result

    def _on_data(self, data: Any, *args: Any) -> None:
        try:
            payload = bytes(data)
        except (TypeError, ValueError) as exc:
            with self._rx_condition:
                self._rx_failure = RuntimeError(
                    f"serial_manager 回调不是字节流：{exc}"
                )
                self._rx_condition.notify_all()
            return
        if not payload:
            return
        with self._rx_condition:
            if self._closed:
                return
            if (
                len(self._rx_buffer) + len(payload)
                > _CAPTURE_FACTS_DEVICE_RX_BUFFER_LIMIT
            ):
                self._rx_buffer.clear()
                self._rx_failure = RuntimeError(
                    "CaptureFacts 串口回调缓冲超过 1 MiB 安全上限"
                )
            else:
                self._rx_buffer.extend(payload)
            self._rx_condition.notify_all()

    def start(self) -> None:
        """在第一条命令前清空旧输入并注册本会话字节收集器。"""

        if self._collector_registered:
            raise RuntimeError("CaptureFacts 串口收集器已注册")
        self.reset_input_buffer()
        with self._rx_condition:
            self._closed = False
        self.on_data(self._on_data)
        self._collector_registered = True

    def read(self, max_bytes: int, timeout_ms: int) -> bytes:
        """以回调缓冲兼容核心同步 read 合同，不读取第二个串口实例。"""

        if (
            isinstance(max_bytes, bool)
            or not isinstance(max_bytes, int)
            or max_bytes <= 0
        ):
            raise ValueError("max_bytes 必须是正整数")
        if (
            isinstance(timeout_ms, bool)
            or not isinstance(timeout_ms, int)
            or timeout_ms < 0
        ):
            raise ValueError("timeout_ms 必须是非负整数")
        deadline = monotonic() + timeout_ms / 1000.0
        with self._rx_condition:
            while not self._rx_buffer:
                if self._rx_failure is not None:
                    failure = self._rx_failure
                    self._rx_failure = None
                    raise failure
                if self._closed:
                    raise RuntimeError("CaptureFacts 串口收集器已关闭")
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return b""
                self._rx_condition.wait(remaining)
            count = min(max_bytes, len(self._rx_buffer))
            chunk = bytes(self._rx_buffer[:count])
            del self._rx_buffer[:count]
            return chunk

    def close(self) -> None:
        """注销本会话回调；不关闭或断开调用方拥有的设备连接。"""

        with self._rx_condition:
            self._closed = True
            self._rx_buffer.clear()
            self._rx_condition.notify_all()
        if self._collector_registered:
            try:
                self.off_data(self._on_data)
            finally:
                self._collector_registered = False


def _capture_facts_device_provider(provider_name: str) -> Any:
    module = import_module(_CAPTURE_FACTS_DEVICE_SESSION_MODULE)
    provider = getattr(module, provider_name)
    if not callable(provider):
        raise AttributeError(f"{provider_name} 不是可调用对象")
    return provider


def _capture_facts_serial_manager() -> Any:
    module = import_module("core.serial_manager")
    manager = getattr(module, "serial_manager")
    if manager is None:
        raise RuntimeError("全局 serial_manager 不可用")
    return manager


def _device_session_blocked(
    *,
    operation: str,
    code: str,
    path: str,
    detail: str,
    read_only: bool,
    authorization_granted: bool = False,
    transport: _CaptureFactsSerialManagerTransport | None = None,
) -> dict[str, Any]:
    """异常出口显式给全安全位，且不把异常伪装成设备事实。"""

    return {
        "success": False,
        "schema_version": 1,
        "operation": operation,
        "status": "BLOCKED",
        "ready": False,
        "issues": [{"code": code, "path": path, "detail": detail}],
        "never_release": True,
        "qualification": {
            "T1": "NOT_CREATED",
            "V1": "NOT_RUN",
            "F1": "NOT_RUN",
        },
        "read_only": read_only,
        "authorization_granted": authorization_granted,
        "command_sent": bool(transport and transport.command_sent),
        "device_connected": bool(transport and transport.device_connected),
        "device_connection_created": False,
        "slipway_moved": False,
        "capture_started": bool(transport and transport.capture_started),
        "production_database_read": False,
        "production_database_written": False,
        "flash_written": False,
        "training_started": False,
        "regression_started": False,
        "release_eligible": False,
    }


def tof_platform_plan_capture_facts_device_session(
    self: Any, request_json: str
) -> dict[str, Any]:
    """只读生成设备会话计划；不解析/补写授权，也不触碰串口。"""

    try:
        provider = _capture_facts_device_provider(
            "plan_capture_facts_device_session"
        )
        result = provider(request_json)
        if not isinstance(result, dict):
            raise TypeError("CaptureFacts 设备会话计划服务必须返回 dict")
        return result
    except Exception as exc:
        return _device_session_blocked(
            operation="PLAN_CAPTURE_FACTS_DEVICE_SESSION",
            code="CAPTURE_FACTS_DEVICE_PLAN_FAILED",
            path=(
                f"{_CAPTURE_FACTS_DEVICE_SESSION_MODULE}."
                "plan_capture_facts_device_session"
            ),
            detail=str(exc),
            read_only=True,
        )


def tof_platform_run_capture_facts_device_session(
    self: Any, request_json: str
) -> dict[str, Any]:
    """经严格授权复用当前串口执行设备会话；从不建立新连接。"""

    try:
        request = _authorized_device_session_request(request_json)
    except _CaptureFactsDeviceRequestError as exc:
        return _device_session_blocked(
            operation="RUN_CAPTURE_FACTS_DEVICE_SESSION",
            code=exc.code,
            path=exc.path,
            detail=exc.detail,
            read_only=False,
        )

    if not _CAPTURE_FACTS_DEVICE_SESSION_LOCK.acquire(blocking=False):
        return _device_session_blocked(
            operation="RUN_CAPTURE_FACTS_DEVICE_SESSION",
            code="CAPTURE_FACTS_DEVICE_SESSION_BUSY",
            path="serial_manager",
            detail="已有 CaptureFacts 设备会话占用全局串口",
            read_only=False,
            authorization_granted=True,
        )

    transport: _CaptureFactsSerialManagerTransport | None = None
    manager: Any = None
    previous_exclusive: Any = _CAPTURE_FACTS_DEVICE_ABSENT
    restore_required = False
    result: dict[str, Any] | None = None
    failure: tuple[str, str, str] | None = None
    try:
        provider = _capture_facts_device_provider(
            "run_capture_facts_device_session"
        )
        manager = _capture_facts_serial_manager()
        transport = _CaptureFactsSerialManagerTransport(
            manager, int(request["expected_request_id"])
        )
        if not transport.is_connected():
            raise _CaptureFactsDeviceRequestError(
                "CAPTURE_FACTS_DEVICE_NOT_CONNECTED",
                "serial_manager",
                "必须复用已连接的全局 serial_manager；API 不会建立连接",
            )
        previous_exclusive = getattr(
            manager, "_raw_debug_exclusive", _CAPTURE_FACTS_DEVICE_ABSENT
        )
        restore_required = True
        setattr(manager, "_raw_debug_exclusive", True)
        transport.start()
        provider_result = provider(request_json, transport=transport)
        if not isinstance(provider_result, dict):
            raise TypeError("CaptureFacts 设备会话执行服务必须返回 dict")
        result = provider_result
    except _CaptureFactsDeviceRequestError as exc:
        failure = (exc.code, exc.path, exc.detail)
    except Exception as exc:
        failure = (
            "CAPTURE_FACTS_DEVICE_RUN_FAILED",
            f"{_CAPTURE_FACTS_DEVICE_SESSION_MODULE}.run_capture_facts_device_session",
            str(exc),
        )
    finally:
        if transport is not None:
            try:
                transport.close()
            except Exception as exc:
                failure = (
                    "CAPTURE_FACTS_SERIAL_CALLBACK_RESTORE_FAILED",
                    "serial_manager.off_data",
                    str(exc),
                )
                result = None
        if restore_required:
            try:
                if previous_exclusive is _CAPTURE_FACTS_DEVICE_ABSENT:
                    if hasattr(manager, "_raw_debug_exclusive"):
                        delattr(manager, "_raw_debug_exclusive")
                else:
                    setattr(
                        manager, "_raw_debug_exclusive", previous_exclusive
                    )
            except Exception as exc:
                failure = (
                    "CAPTURE_FACTS_RAW_EXCLUSIVE_RESTORE_FAILED",
                    "serial_manager._raw_debug_exclusive",
                    str(exc),
                )
                result = None
        _CAPTURE_FACTS_DEVICE_SESSION_LOCK.release()

    if failure is not None:
        return _device_session_blocked(
            operation="RUN_CAPTURE_FACTS_DEVICE_SESSION",
            code=failure[0],
            path=failure[1],
            detail=failure[2],
            read_only=False,
            authorization_granted=True,
            transport=transport,
        )
    if result is None:
        return _device_session_blocked(
            operation="RUN_CAPTURE_FACTS_DEVICE_SESSION",
            code="CAPTURE_FACTS_DEVICE_RUN_FAILED",
            path="device_session",
            detail="设备会话没有返回结构化结果",
            read_only=False,
            authorization_granted=True,
            transport=transport,
        )
    return result


def tof_platform_run_s1_device_cross_end_trace(
    self: Any, request_json: str
) -> dict[str, Any]:
    """经一次显式授权复用当前串口执行i2三段S1同帧比较。

    本入口不建立连接、不烧录、不移动滑台、不写Flash；固件必须已经是调用方
    明确烧录的S1专用镜像。请求中的Profile、StageConfig和版本链仍由核心服务
    严格复验，API层不补造现场事实。
    """

    transport: _CaptureFactsSerialManagerTransport | None = None
    manager: Any = None
    previous_exclusive: Any = _CAPTURE_FACTS_DEVICE_ABSENT
    restore_required = False
    lock_acquired = False
    try:
        request = json.loads(request_json)
        if not isinstance(request, Mapping):
            raise ValueError("请求根节点必须是对象")
        authorization = request.get("authorization")
        if not isinstance(authorization, Mapping) or (
            authorization.get("allow_device") is not True
            or authorization.get("allow_command") is not True
            or authorization.get("allow_capture") is not True
            or authorization.get("confirmation")
            != _S1_DEVICE_TRACE_CONFIRMATION
        ):
            raise ValueError("缺少本次S1设备同帧比较的完整显式授权")
        request_id = request.get("expected_request_id")
        if (
            isinstance(request_id, bool)
            or not isinstance(request_id, int)
            or not 1 <= request_id <= 0xFFFFFFFF - 2
        ):
            raise ValueError("expected_request_id必须位于1..U32_MAX-2")
        firmware_build_id = request.get("firmware_build_id")
        if not isinstance(firmware_build_id, str) or not firmware_build_id.strip():
            raise ValueError("firmware_build_id不能为空")
        if not _CAPTURE_FACTS_DEVICE_SESSION_LOCK.acquire(blocking=False):
            return _device_session_blocked(
                operation="RUN_I2_S1_DEVICE_CROSS_END_TRACE",
                code="S1_DEVICE_SESSION_BUSY",
                path="serial_manager",
                detail="已有ToF设备会话占用全局串口",
                read_only=False,
                authorization_granted=True,
            )
        lock_acquired = True
        manager = _capture_facts_serial_manager()
        transport = _CaptureFactsSerialManagerTransport(manager, request_id)
        if not transport.is_connected():
            raise RuntimeError("必须复用已连接的全局serial_manager")
        previous_exclusive = getattr(
            manager, "_raw_debug_exclusive", _CAPTURE_FACTS_DEVICE_ABSENT
        )
        restore_required = True
        setattr(manager, "_raw_debug_exclusive", True)
        transport.start()
        provider = getattr(
            import_module(_S1_DEVICE_TRACE_MODULE),
            "run_s1_device_cross_end_trace_request",
        )
        result = provider(request, transport)
        if not isinstance(result, dict):
            raise TypeError("S1设备同帧服务必须返回dict")
        return result
    except Exception as exc:
        return _device_session_blocked(
            operation="RUN_I2_S1_DEVICE_CROSS_END_TRACE",
            code="S1_DEVICE_CROSS_END_TRACE_FAILED",
            path=_S1_DEVICE_TRACE_MODULE,
            detail=str(exc),
            read_only=False,
            authorization_granted=bool(transport),
            transport=transport,
        )
    finally:
        if transport is not None:
            try:
                transport.close()
            except Exception:
                pass
        if restore_required:
            if previous_exclusive is _CAPTURE_FACTS_DEVICE_ABSENT:
                if hasattr(manager, "_raw_debug_exclusive"):
                    delattr(manager, "_raw_debug_exclusive")
            else:
                setattr(manager, "_raw_debug_exclusive", previous_exclusive)
        if lock_acquired:
            _CAPTURE_FACTS_DEVICE_SESSION_LOCK.release()


def install_tof_platform_api(cls: type = WebApi) -> None:
    """把公开方法挂到真实 WebApi 类，供两种前端桥接共同调用。"""

    setattr(cls, "tof_platform_status", tof_platform_status)
    setattr(cls, "tof_platform_run_synthetic_stp1", tof_platform_run_synthetic_stp1)
    setattr(cls, "tof_platform_scan_i2_data", tof_platform_scan_i2_data)
    setattr(
        cls,
        "tof_platform_build_stage_calibration_plan",
        tof_platform_build_stage_calibration_plan,
    )
    setattr(
        cls,
        "tof_platform_diagnose_stage_calibration_history",
        tof_platform_diagnose_stage_calibration_history,
    )
    setattr(
        cls,
        "tof_platform_regress_stage_calibration_public_c",
        tof_platform_regress_stage_calibration_public_c,
    )
    setattr(
        cls, "tof_platform_read_public_stage_policy_source",
        tof_platform_read_public_stage_policy_source,
    )
    setattr(
        cls, "tof_platform_commit_public_stage_policy_source",
        tof_platform_commit_public_stage_policy_source,
    )
    setattr(cls, "tof_platform_capture_contract_status", tof_platform_capture_contract_status)
    setattr(cls, "tof_platform_validate_profile_snapshot", tof_platform_validate_profile_snapshot)
    setattr(
        cls,
        "tof_platform_build_firmware_profile_export",
        tof_platform_build_firmware_profile_export,
    )
    setattr(
        cls,
        "tof_platform_preflight_firmware_profile_install",
        tof_platform_preflight_firmware_profile_install,
    )
    setattr(
        cls,
        "tof_platform_install_firmware_profile_package",
        tof_platform_install_firmware_profile_package,
    )
    setattr(cls, "tof_platform_workbench_manifest", tof_platform_workbench_manifest)
    setattr(cls, "tof_platform_workbench_read", tof_platform_workbench_read)
    setattr(cls, "tof_platform_training_contract", tof_platform_training_contract)
    setattr(cls, "tof_platform_run_training", tof_platform_run_training)
    setattr(
        cls,
        "tof_platform_one_click_closure_contract",
        tof_platform_one_click_closure_contract,
    )
    setattr(
        cls, "tof_platform_one_click_closure", tof_platform_one_click_closure
    )
    setattr(
        cls,
        "tof_platform_qualify_t1_v1_datasets",
        tof_platform_qualify_t1_v1_datasets,
    )
    setattr(
        cls,
        "tof_platform_import_real_t1_v1_evidence",
        tof_platform_import_real_t1_v1_evidence,
    )
    setattr(
        cls,
        "tof_platform_compare_cross_end_traces",
        tof_platform_compare_cross_end_traces,
    )
    setattr(
        cls,
        "tof_platform_preview_capture_transaction",
        tof_platform_preview_capture_transaction,
    )
    setattr(
        cls,
        "tof_platform_build_slipway_capture_dry_run_package",
        tof_platform_build_slipway_capture_dry_run_package,
    )
    setattr(
        cls,
        "tof_platform_plan_capture_matrix_session",
        tof_platform_plan_capture_matrix_session,
    )
    setattr(
        cls,
        "tof_platform_simulate_capture_matrix_session",
        tof_platform_simulate_capture_matrix_session,
    )
    setattr(
        cls,
        "tof_platform_run_capture_matrix_session",
        tof_platform_run_capture_matrix_session,
    )
    setattr(
        cls,
        "tof_platform_import_capture_facts",
        tof_platform_import_capture_facts,
    )
    setattr(
        cls,
        "tof_platform_run_capture_facts_simulation",
        tof_platform_run_capture_facts_simulation,
    )
    setattr(
        cls,
        "tof_platform_plan_capture_facts_device_session",
        tof_platform_plan_capture_facts_device_session,
    )
    setattr(
        cls,
        "tof_platform_run_capture_facts_device_session",
        tof_platform_run_capture_facts_device_session,
    )
    setattr(
        cls,
        "tof_platform_run_s1_device_cross_end_trace",
        tof_platform_run_s1_device_cross_end_trace,
    )


install_tof_platform_api()


__all__ = [
    "install_tof_platform_api",
    "tof_platform_build_slipway_capture_dry_run_package",
    "tof_platform_plan_capture_matrix_session",
    "tof_platform_simulate_capture_matrix_session",
    "tof_platform_run_capture_matrix_session",
    "tof_platform_capture_contract_status",
    "tof_platform_import_capture_facts",
    "tof_platform_plan_capture_facts_device_session",
    "tof_platform_run_capture_facts_device_session",
    "tof_platform_run_s1_device_cross_end_trace",
    "tof_platform_run_capture_facts_simulation",
    "tof_platform_run_synthetic_stp1",
    "tof_platform_scan_i2_data",
    "tof_platform_build_stage_calibration_plan",
    "tof_platform_diagnose_stage_calibration_history",
    "tof_platform_regress_stage_calibration_public_c",
    "tof_platform_read_public_stage_policy_source",
    "tof_platform_commit_public_stage_policy_source",
    "tof_platform_status",
    "tof_platform_preview_capture_transaction",
    "tof_platform_validate_profile_snapshot",
    "tof_platform_build_firmware_profile_export",
    "tof_platform_preflight_firmware_profile_install",
    "tof_platform_install_firmware_profile_package",
    "tof_platform_workbench_manifest",
    "tof_platform_workbench_read",
    "tof_platform_training_contract",
    "tof_platform_run_training",
    "tof_platform_one_click_closure_contract",
    "tof_platform_one_click_closure",
    "tof_platform_qualify_t1_v1_datasets",
    "tof_platform_import_real_t1_v1_evidence",
    "tof_platform_compare_cross_end_traces",
]
