"""统一 ToF 四类离线训练器的白名单执行入口。

上位机只认识训练域和 JSON 对象，不允许了解各算法内部 dataclass，也不允许
按前端传入的模块名动态导入任意代码。本模块将四个训练域固定映射到生产训练
服务，统一返回可序列化结果和安全边界；设备、滑台、正式数据库、Flash 与
发布动作始终关闭。
"""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from enum import Enum
from importlib import import_module
from types import MappingProxyType
from typing import Any, Callable, Mapping


TRAINING_EXECUTION_SCHEMA_VERSION = 1


class TrainingExecutionError(ValueError):
    """训练域、请求或生产训练器不满足统一执行契约。"""


_TRAINING_SERVICES = MappingProxyType(
    {
        "near-field": (
            "core.tof_platform.near_field_training_service",
            "read_near_field_training_contract",
            "run_near_field_training",
        ),
        "signal-judge": (
            "core.tof_platform.signal_judge_training_service",
            "read_signal_judge_training_contract",
            "run_signal_judge_training",
        ),
        "distance-model": (
            "core.tof_platform.distance_model_training_service",
            "read_distance_model_training_contract",
            "run_distance_model_training",
        ),
        "compensation": (
            "core.tof_platform.compensation_training_service",
            "read_compensation_training_contract",
            "run_compensation_training",
        ),
    }
)


def _safety(*, training_started: bool) -> dict[str, bool]:
    """统一声明离线训练边界，防止算法成功被误写成设备发布成功。"""

    return {
        "offline_only": True,
        "training_started": training_started,
        "command_sent": False,
        "device_connected": False,
        "slipway_moved": False,
        "capture_started": False,
        "production_database_written": False,
        "flash_written": False,
        "release_eligible": False,
    }


def _plain(value: Any) -> Any:
    """递归转换强类型结果；不修改参数、指标或候选 Delta 的语义。"""

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Enum):
        return value.value
    as_payload = getattr(value, "as_workbench_payload", None)
    if callable(as_payload):
        return _plain(as_payload())
    as_manifest = getattr(value, "as_manifest", None)
    if callable(as_manifest):
        return _plain(as_manifest())
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list, set, frozenset)):
        return [_plain(item) for item in value]
    if is_dataclass(value):
        return _plain(asdict(value))
    raise TrainingExecutionError(
        f"训练器返回不可序列化类型: {type(value).__name__}"
    )


def _service(domain_id: str) -> tuple[str, Callable[..., Any], Callable[..., Any]]:
    """按固定域解析生产服务；调用者不能注入模块名或函数名。"""

    key = str(domain_id or "").strip()
    spec = _TRAINING_SERVICES.get(key)
    if spec is None:
        raise TrainingExecutionError(f"不支持的训练域: {domain_id}")
    module_name, contract_name, runner_name = spec
    try:
        module = import_module(module_name)
        contract_reader = getattr(module, contract_name)
        runner = getattr(module, runner_name)
    except (ImportError, AttributeError) as exc:
        raise TrainingExecutionError(
            f"TRAINING_IMPLEMENTATION_MISSING: {module_name}.{runner_name}: {exc}"
        ) from exc
    if not callable(contract_reader) or not callable(runner):
        raise TrainingExecutionError(
            f"TRAINING_IMPLEMENTATION_INVALID: {module_name} 导出不可调用"
        )
    return key, contract_reader, runner


def read_training_contract(domain_id: str) -> dict[str, Any]:
    """读取某训练域输入模板和输出契约；不启动训练。"""

    try:
        key, contract_reader, _runner = _service(domain_id)
        contract = _plain(contract_reader())
        if not isinstance(contract, dict):
            raise TrainingExecutionError("训练契约必须可转换为对象")
        return {
            "success": True,
            "schema_version": TRAINING_EXECUTION_SCHEMA_VERSION,
            "operation": "READ_OFFLINE_TRAINING_CONTRACT",
            "domain_id": key,
            "status": "READY",
            "contract": contract,
            **_safety(training_started=False),
        }
    except Exception as exc:
        return {
            "success": False,
            "schema_version": TRAINING_EXECUTION_SCHEMA_VERSION,
            "operation": "READ_OFFLINE_TRAINING_CONTRACT",
            "domain_id": str(domain_id or ""),
            "status": "BLOCKED",
            "blockers": [
                {"code": "TRAINING_CONTRACT_UNAVAILABLE", "detail": str(exc)}
            ],
            **_safety(training_started=False),
        }


def run_offline_training(
    domain_id: str, request: Mapping[str, Any]
) -> dict[str, Any]:
    """执行一个已准入训练请求；失败也保留稳定域和安全状态。"""

    key = str(domain_id or "").strip()
    try:
        if not isinstance(request, Mapping):
            raise TrainingExecutionError("训练请求根节点必须是对象")
        key, _contract_reader, runner = _service(key)
        result = _plain(runner(dict(request)))
        if not isinstance(result, dict):
            raise TrainingExecutionError("训练结果必须可转换为对象")
        success = result.get("success", True) is not False
        return {
            "success": success,
            "schema_version": TRAINING_EXECUTION_SCHEMA_VERSION,
            "operation": "RUN_OFFLINE_TOF_TRAINING",
            "domain_id": key,
            "status": result.get(
                "status", "TRAINING_COMPLETE" if success else "TRAINING_BLOCKED"
            ),
            "result": result,
            "qualification": {"T1": "UNVERIFIED", "V1": "NOT_RUN", "F1": "NOT_RUN"},
            **_safety(training_started=True),
        }
    except Exception as exc:
        return {
            "success": False,
            "schema_version": TRAINING_EXECUTION_SCHEMA_VERSION,
            "operation": "RUN_OFFLINE_TOF_TRAINING",
            "domain_id": key,
            "status": "TRAINING_BLOCKED",
            "blockers": [
                {"code": "OFFLINE_TRAINING_FAILED", "detail": str(exc)}
            ],
            "qualification": {"T1": "UNVERIFIED", "V1": "NOT_RUN", "F1": "NOT_RUN"},
            **_safety(training_started=True),
        }


__all__ = [
    "TRAINING_EXECUTION_SCHEMA_VERSION",
    "TrainingExecutionError",
    "read_training_contract",
    "run_offline_training",
]
