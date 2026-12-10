"""滑台、多反射率与强制 S0/S1/S2 的矩阵采集编排核心。

计划入口只复用既有 dry-run 展开矩阵，不触碰硬件。仿真入口要求调用方为
每个真值组显式提供 synthetic actual。真实入口必须注入滑台、反射率和三段
会话适配器；计划位置不会被复制为现场 actual，任一事实缺失都会失败关闭。
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from threading import Lock
from typing import Any, Protocol, runtime_checkable

from .slipway_capture_dry_run_service import build_slipway_capture_dry_run_package


CAPTURE_MATRIX_SESSION_SCHEMA_VERSION = 1
CAPTURE_MATRIX_SESSION_CONFIRMATION = "AUTHORIZE_CAPTURE_MATRIX_SESSION"
REFLECTANCE_DEVICE_CONTROLLED = "DEVICE_CONTROLLED"
REFLECTANCE_MANUAL_CONFIRMATION = "MANUAL_CONFIRMATION"
REFLECTANCE_UNAVAILABLE = "UNAVAILABLE"

_STAGES = ("S0", "S1", "S2")
_RUN_LOCK = Lock()


@runtime_checkable
class SlipwayMotionAdapter(Protocol):
    """只暴露矩阵需要的机械滑台现场能力。"""

    def is_connected(self) -> bool: ...
    def move_absolute_mm(self, target_mm: float) -> bool | None: ...
    def wait_stable(self, timeout_ms: int) -> bool: ...
    def read_actual_position_mm(self) -> float: ...
    def stop(self) -> object: ...
    def cleanup(self) -> object: ...


@runtime_checkable
class ReflectanceAdapter(Protocol):
    """支持物理设备反馈或显式人工确认两种能力。"""

    def capability(self) -> str: ...
    def supports_target_percent(self, target_percent: float) -> bool: ...
    def set_target_percent(self, target_percent: float) -> bool | None: ...
    def wait_stable(self, timeout_ms: int) -> bool: ...
    def read_or_confirm_actual_percent(self) -> float: ...
    def last_actual_fact(self) -> Mapping[str, object] | None: ...
    def stop(self) -> object: ...
    def cleanup(self) -> object: ...


@runtime_checkable
class CaptureSessionAdapter(Protocol):
    """负责一个真值组内严格 S0/S1/S2 设备会话。"""

    def preflight_matrix(
        self, group_requests: list[Mapping[str, object]]
    ) -> Mapping[str, object]: ...
    def plan(self, group_request: Mapping[str, object]) -> Mapping[str, object]: ...
    def run(self, group_request: Mapping[str, object]) -> Mapping[str, object]: ...
    def cleanup(self) -> object: ...


class CaptureMatrixSessionError(RuntimeError):
    """带稳定代码和字段路径的矩阵编排错误。"""

    def __init__(self, code: str, path: str, detail: str) -> None:
        super().__init__(f"{code}:{path}: {detail}")
        self.code = str(code)
        self.path = str(path)
        self.detail = str(detail)


def _issue(code: str, path: str, detail: str) -> dict[str, str]:
    return {"code": code, "path": path, "detail": detail}


def _base(operation: str, *, read_only: bool, synthetic: bool) -> dict[str, Any]:
    """所有入口共用同一可展示、可恢复、失败关闭的结果结构。"""

    return {
        "success": False,
        "schema_version": CAPTURE_MATRIX_SESSION_SCHEMA_VERSION,
        "operation": operation,
        "status": "BLOCKED",
        "state": "NOT_RUN",
        "read_only": read_only,
        "synthetic": synthetic,
        "evidence_scope": "SYNTHETIC_ONLY" if synthetic else "PHYSICAL_OR_PLAN",
        "dry_run_package_id": None,
        "package_sha256": None,
        "group_count": 0,
        "group_cursor": 0,
        "completed_group_count": 0,
        "current_group": None,
        "truth_groups": [],
        "group_results": [],
        "issues": [],
        "failure": None,
        "cleanup": {"attempted": False, "complete": True, "steps": []},
        "resume": {"available": False, "group_index": 0},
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


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise CaptureMatrixSessionError("DUPLICATE_FIELD", key, "JSON 字段重复")
        result[key] = value
    return result


def _load(source: str | bytes | bytearray | Mapping[str, object]) -> dict[str, object]:
    if isinstance(source, Mapping):
        return dict(source)
    if not isinstance(source, (str, bytes, bytearray)):
        raise CaptureMatrixSessionError("INVALID_REQUEST", "request", "必须是 JSON 或对象")
    try:
        value = json.loads(source, object_pairs_hook=_unique_object)
    except CaptureMatrixSessionError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CaptureMatrixSessionError("INVALID_JSON", "request", str(exc)) from exc
    if not isinstance(value, dict):
        raise CaptureMatrixSessionError("INVALID_REQUEST", "request", "根节点必须是对象")
    return value


def _integer(value: object, path: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise CaptureMatrixSessionError("INVALID_FIELD", path, f"必须是 {minimum}..{maximum} 的整数")
    return value


def _number(value: object, path: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CaptureMatrixSessionError("INVALID_FIELD", path, "必须是有限数值")
    number = float(value)
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise CaptureMatrixSessionError("INVALID_FIELD", path, f"必须位于 {minimum}..{maximum}")
    return number


def _text(value: object, path: str) -> str:
    """现场身份与来源字段必须由调用方显式给出，禁止用空串占位。"""

    if not isinstance(value, str) or not value.strip():
        raise CaptureMatrixSessionError("INVALID_FIELD", path, "必须是非空文本")
    return value.strip()


def _mapping(value: object, path: str) -> dict[str, object]:
    if not isinstance(value, Mapping):
        raise CaptureMatrixSessionError("INVALID_FIELD", path, "必须是对象")
    return dict(value)


def _split(source: str | bytes | bytearray | Mapping[str, object]) -> tuple[dict[str, object], dict[str, object]]:
    """兼容直接 dry-run 请求和带执行参数的矩阵会话包装。"""

    raw = _load(source)
    if "dry_run_request" not in raw:
        return {
            "dry_run_request": raw,
            "debug_session_id": None,
            "resume_group_index": 0,
            "motion_timeout_ms": 30000,
            "reflectance_timeout_ms": 30000,
            "position_tolerance_mm": 1.0,
            "authorization": None,
            "simulation_actuals": None,
            "capture_session_template": None,
            "group_facts": None,
            "device_session_authorization": None,
        }, raw
    dry_run = raw.get("dry_run_request")
    if not isinstance(dry_run, Mapping):
        raise CaptureMatrixSessionError("INVALID_FIELD", "dry_run_request", "必须是对象")
    allowed = {
        "schema_version", "dry_run_request", "resume_group_index",
        "motion_timeout_ms", "reflectance_timeout_ms", "position_tolerance_mm",
        "authorization", "simulation_actuals",
        "capture_session_template", "group_facts",
        "device_session_authorization", "debug_session_id",
    }
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise CaptureMatrixSessionError("UNKNOWN_FIELD", unknown[0], "包含未冻结字段")
    if raw.get("schema_version") != 1:
        raise CaptureMatrixSessionError("SCHEMA_MISMATCH", "schema_version", "仅支持版本 1")
    wrapper = {
        "dry_run_request": dict(dry_run),
        "debug_session_id": raw.get("debug_session_id"),
        "resume_group_index": raw.get("resume_group_index", 0),
        "motion_timeout_ms": raw.get("motion_timeout_ms", 30000),
        "reflectance_timeout_ms": raw.get("reflectance_timeout_ms", 30000),
        "position_tolerance_mm": raw.get("position_tolerance_mm", 1.0),
        "authorization": raw.get("authorization"),
        "simulation_actuals": raw.get("simulation_actuals"),
        "capture_session_template": raw.get("capture_session_template"),
        "group_facts": raw.get("group_facts"),
        "device_session_authorization": raw.get("device_session_authorization"),
    }
    return wrapper, dict(dry_run)


def _prepare(source: str | bytes | bytearray | Mapping[str, object]) -> tuple[dict[str, object], dict[str, Any], list[dict[str, Any]]]:
    wrapper, dry_run_request = _split(source)
    wrapper["resume_group_index"] = _integer(wrapper["resume_group_index"], "resume_group_index", 0, 10000)
    wrapper["motion_timeout_ms"] = _integer(wrapper["motion_timeout_ms"], "motion_timeout_ms", 100, 600000)
    wrapper["reflectance_timeout_ms"] = _integer(wrapper["reflectance_timeout_ms"], "reflectance_timeout_ms", 100, 600000)
    wrapper["position_tolerance_mm"] = _number(wrapper["position_tolerance_mm"], "position_tolerance_mm", 0.0, 10000.0)
    package = build_slipway_capture_dry_run_package(dry_run_request)
    groups = package.get("truth_groups")
    if package.get("success") is not True or package.get("task_package_ready") is not True or not isinstance(groups, list) or not groups:
        detail = json.dumps(package.get("issues") or [], ensure_ascii=False)
        raise CaptureMatrixSessionError("DRY_RUN_PACKAGE_REJECTED", "dry_run_request", detail or "未形成真值组")
    if wrapper["resume_group_index"] > len(groups):
        raise CaptureMatrixSessionError("INVALID_FIELD", "resume_group_index", "恢复游标超过组数")
    return wrapper, package, groups


def _request_ids(package_sha256: str, groups: list[dict[str, Any]]) -> list[int]:
    used: set[int] = set()
    result: list[int] = []
    for index, group in enumerate(groups):
        seed = f"{package_sha256}:{group.get('truth_group_id')}:{index}".encode()
        value = int.from_bytes(hashlib.sha256(seed).digest()[:4], "big") or 1
        while value in used:
            value = 1 if value == 0xFFFFFFFF else value + 1
        used.add(value)
        result.append(value)
    return result


def _stage_plan(group: Mapping[str, object]) -> list[dict[str, object]]:
    stages = group.get("stages")
    if not isinstance(stages, list):
        return [{"stage_name": name, "status": "PLANNED"} for name in _STAGES]
    result: list[dict[str, object]] = []
    for index, raw in enumerate(stages):
        item = dict(raw) if isinstance(raw, Mapping) else {}
        item["stage_name"] = str(item.get("stage_name") or f"S{index}")
        item["status"] = "PLANNED"
        result.append(item)
    return result


def _public_group(group: Mapping[str, object], request_id: int, status: str) -> dict[str, Any]:
    """planned 与 actual 使用不同字段，默认 actual 明确为空。"""

    planned_position = group.get("planned_target_mm")
    return {
        "truth_group_id": group.get("truth_group_id"),
        "repeat_id": group.get("repeat_id"),
        "planned_target_mm": planned_position,
        "planned_position_mm": planned_position,
        "planned_reflectance_percent": group.get("planned_reflectance_percent"),
        "actual_position_mm": None,
        "actual_reflectance_percent": None,
        "actual_reflectance_semantics": None,
        "actual_reflectance_fact": None,
        "expected_request_id": request_id,
        "status": status,
        "complete": False,
        "trainable": False,
        "stages": _stage_plan(group),
        "issues": [],
    }


def _fill_plan(result: dict[str, Any], package: Mapping[str, object], groups: list[dict[str, Any]]) -> list[int]:
    request_ids = _request_ids(str(package.get("package_sha256") or ""), groups)
    plans = [_public_group(group, request_ids[index], "PLANNED") for index, group in enumerate(groups)]
    result.update({
        "dry_run_package_id": package.get("dry_run_package_id"),
        "package_sha256": package.get("package_sha256"),
        "group_count": len(groups),
        "task_package_ready": True,
        "matrix_summary": dict(package.get("matrix_summary") or {}),
        "truth_groups": plans,
        "current_group": plans[0] if plans else None,
    })
    return request_ids


def plan_capture_matrix_session(source: str | bytes | bytearray | Mapping[str, object]) -> dict[str, Any]:
    """只读展开矩阵、组身份和非零唯一 request_id。"""

    result = _base("PLAN_CAPTURE_MATRIX_SESSION_READ_ONLY", read_only=True, synthetic=False)
    try:
        wrapper, package, groups = _prepare(source)
        _fill_plan(result, package, groups)
        cursor = int(wrapper["resume_group_index"])
        result["group_cursor"] = cursor
        result["current_group"] = result["truth_groups"][cursor] if cursor < len(groups) else None
        result["resume"] = {"available": cursor < len(groups), "group_index": cursor}
        result["success"] = True
        result["status"] = "PLAN_READY"
        result["state"] = "PLAN_READY"
    except CaptureMatrixSessionError as exc:
        result["status"] = "PLAN_REJECTED"
        result["state"] = "PLAN_REJECTED"
        result["failure"] = _issue(exc.code, exc.path, exc.detail)
        result["issues"].append(result["failure"])
    except Exception as exc:
        result["status"] = "PLAN_REJECTED"
        result["state"] = "PLAN_REJECTED"
        result["failure"] = _issue("PLAN_INTERNAL_ERROR", "plan", str(exc))
        result["issues"].append(result["failure"])
    return result


def _authorization_granted(
    value: object, *, require_database_write: bool = False
) -> bool:
    """真实矩阵执行必须逐项满足授权，不能继承页面或单组会话状态。"""

    if not isinstance(value, Mapping):
        return False
    expected = {
        "allow_device", "allow_command", "allow_capture", "allow_slipway",
        "confirmation",
    }
    if require_database_write:
        expected.add("allow_database_write")
    required_flags = [
        "allow_device", "allow_command", "allow_capture", "allow_slipway",
    ]
    if require_database_write:
        required_flags.append("allow_database_write")
    return set(value) == expected and all(
        value.get(name) is True
        for name in required_flags
    ) and value.get("confirmation") == CAPTURE_MATRIX_SESSION_CONFIRMATION


def _require_method(owner: object, method_name: str, path: str) -> Any:
    method = getattr(owner, method_name, None)
    if not callable(method):
        raise CaptureMatrixSessionError(
            "ADAPTER_INCOMPLETE", f"{path}.{method_name}", "适配器方法缺失"
        )
    return method


def _validate_adapters(slipway: object, reflectance: object, capture: object) -> None:
    """执行前一次验证全部能力，避免移动后才发现后续接口不存在。"""

    for name in (
        "is_connected", "move_absolute_mm", "wait_stable",
        "read_actual_position_mm", "stop", "cleanup",
    ):
        _require_method(slipway, name, "slipway")
    for name in (
        "capability", "supports_target_percent", "set_target_percent",
        "wait_stable", "read_or_confirm_actual_percent",
        "last_actual_fact", "stop", "cleanup",
    ):
        _require_method(reflectance, name, "reflectance")
    for name in ("preflight_matrix", "plan", "run", "cleanup"):
        _require_method(capture, name, "capture_session")


_GROUP_FACT_FIELDS = frozenset(
    {
        "truth_group_id", "repeat_id", "truth_mm",
        "temperature_millic", "truth_source", "temperature_source",
    }
)


def _prepare_physical_context(
    wrapper: Mapping[str, object],
    package: Mapping[str, object],
    groups: list[dict[str, Any]],
    request_ids: list[int],
    start: int,
    reflectance: object,
    capture: object,
) -> tuple[dict[str, object], dict[tuple[str, str], dict[str, object]], list[dict[str, object]]]:
    """在任何机械或串口动作前冻结整批模板和逐组现场真值。

    planned_position 只用于滑台运动，truth_mm 只来自逐组事实表。二者即使数值
    相同也保持不同字段和来源，服务不会自动复制或推断坐标换算。
    """

    template = _mapping(wrapper.get("capture_session_template"), "capture_session_template")
    if not template:
        raise CaptureMatrixSessionError(
            "CAPTURE_SESSION_TEMPLATE_REQUIRED",
            "capture_session_template",
            "真实矩阵必须绑定 Profile、VersionChain、模式和超时模板",
        )
    device_authorization = _mapping(
        wrapper.get("device_session_authorization"),
        "device_session_authorization",
    )
    raw_facts = wrapper.get("group_facts")
    if not isinstance(raw_facts, list):
        raise CaptureMatrixSessionError(
            "GROUP_FACTS_REQUIRED", "group_facts", "必须是逐组事实数组"
        )

    facts: dict[tuple[str, str], dict[str, object]] = {}
    for index, raw in enumerate(raw_facts):
        fact = _mapping(raw, f"group_facts[{index}]")
        if set(fact) != set(_GROUP_FACT_FIELDS):
            missing = sorted(set(_GROUP_FACT_FIELDS) - set(fact))
            unknown = sorted(set(fact) - set(_GROUP_FACT_FIELDS))
            detail = (
                ("缺少 " + ",".join(missing)) if missing else
                ("包含未冻结字段 " + ",".join(unknown))
            )
            raise CaptureMatrixSessionError(
                "GROUP_FACT_SCHEMA_MISMATCH", f"group_facts[{index}]", detail
            )
        group_id = _text(fact["truth_group_id"], f"group_facts[{index}].truth_group_id")
        repeat_id = _text(fact["repeat_id"], f"group_facts[{index}].repeat_id")
        fact["truth_group_id"] = group_id
        fact["repeat_id"] = repeat_id
        fact["truth_mm"] = _integer(
            fact["truth_mm"], f"group_facts[{index}].truth_mm", 0, 10_000_000
        )
        fact["temperature_millic"] = _integer(
            fact["temperature_millic"],
            f"group_facts[{index}].temperature_millic",
            -100_000, 200_000,
        )
        fact["truth_source"] = _text(
            fact["truth_source"], f"group_facts[{index}].truth_source"
        )
        fact["temperature_source"] = _text(
            fact["temperature_source"],
            f"group_facts[{index}].temperature_source",
        )
        key = (group_id, repeat_id)
        if key in facts:
            raise CaptureMatrixSessionError(
                "GROUP_FACT_DUPLICATE", f"group_facts[{index}]",
                "truth_group_id + repeat_id 必须唯一",
            )
        facts[key] = fact

    expected_keys = {
        (str(group.get("truth_group_id")), str(group.get("repeat_id")))
        for group in groups
    }
    if set(facts) != expected_keys:
        missing = sorted(expected_keys - set(facts))
        extra = sorted(set(facts) - expected_keys)
        raise CaptureMatrixSessionError(
            "GROUP_FACT_COVERAGE_MISMATCH", "group_facts",
            f"缺少={missing}；多余={extra}",
        )

    preflight_requests: list[dict[str, object]] = []
    for index in range(start, len(groups)):
        group = groups[index]
        target = _number(
            group.get("planned_reflectance_percent"),
            f"truth_groups[{index}].planned_reflectance_percent",
            0.0, 100.0,
        )
        if reflectance.supports_target_percent(target) is not True:
            raise CaptureMatrixSessionError(
                "UNSUPPORTED_REFLECTANCE_TARGET",
                f"truth_groups[{index}].planned_reflectance_percent",
                f"当前物理转靶不支持 {target:g}%",
            )
        key = (str(group.get("truth_group_id")), str(group.get("repeat_id")))
        preflight_requests.append(
            _group_request(
                package, group, request_ids[index], None, None,
                synthetic=False, template=template, group_fact=facts[key],
                device_authorization=device_authorization,
                actual_reflectance_fact=None,
                debug_session_id=wrapper.get("debug_session_id"),
            )
        )
    preflight = capture.preflight_matrix(preflight_requests)
    if not isinstance(preflight, Mapping) or preflight.get("success") is not True:
        detail = (
            str(preflight.get("status") or preflight.get("failure") or preflight.get("issues"))
            if isinstance(preflight, Mapping) else "预检结果无效"
        )
        raise CaptureMatrixSessionError(
            "CAPTURE_MATRIX_PREFLIGHT_REJECTED",
            "capture_session.preflight_matrix", detail,
        )
    return template, facts, preflight_requests


def _stage_names(value: Mapping[str, object]) -> set[str]:
    """从适配器结果提取明确被接受的阶段，不从组计划补齐。"""

    candidates: list[object] = []
    for key in ("records", "stage_results", "stages"):
        item = value.get(key)
        if isinstance(item, list):
            candidates.extend(item)
        elif isinstance(item, Mapping):
            for name, stage in item.items():
                row = dict(stage) if isinstance(stage, Mapping) else {}
                row.setdefault("stage_name", name)
                candidates.append(row)
    facts = value.get("capture_facts")
    if isinstance(facts, Mapping) and isinstance(facts.get("records"), list):
        candidates.extend(facts["records"])
    names: set[str] = set()
    for item in candidates:
        if not isinstance(item, Mapping) or item.get("accepted") is False:
            continue
        raw = item.get("stage_name", item.get("stage_id"))
        if isinstance(raw, str) and raw.upper() in _STAGES:
            names.add(raw.upper())
        elif isinstance(raw, int) and 0 <= raw <= 2:
            names.add(f"S{raw}")
    return names


def _capture_result(value: object) -> tuple[dict[str, object], set[str]]:
    if not isinstance(value, Mapping):
        raise CaptureMatrixSessionError(
            "CAPTURE_RESULT_INVALID", "capture_session.run", "必须返回对象"
        )
    result = dict(value)
    if result.get("success") is not True:
        raise CaptureMatrixSessionError(
            "CAPTURE_SESSION_FAILED", "capture_session.run",
            str(result.get("status") or result.get("error") or "三段会话失败"),
        )
    names = _stage_names(result)
    if names != set(_STAGES):
        raise CaptureMatrixSessionError(
            "INCOMPLETE_STAGE_GROUP", "capture_session.run",
            "本组没有完整且被接受的 S0/S1/S2",
        )
    return result, names


def _cleanup(
    slipway: object, reflectance: object, capture: object,
    *, reflectance_touched: bool, slipway_touched: bool,
) -> dict[str, Any]:
    """每个清理动作独立尝试，一个失败不能阻止其余资源收口。"""

    result: dict[str, Any] = {"attempted": True, "complete": True, "steps": []}
    calls: list[tuple[str, object, str]] = [
        ("capture_session.cleanup", capture, "cleanup"),
    ]
    # stop 可能发送物理命令。只有本会话确实触发过相应动作才允许调用；
    # 静态预检失败时只能清本地事务状态，保证设备动作严格为零。
    if reflectance_touched:
        calls.append(("reflectance.stop", reflectance, "stop"))
    if slipway_touched:
        calls.append(("slipway.stop", slipway, "stop"))
    calls.extend(
        [
            ("reflectance.cleanup", reflectance, "cleanup"),
            ("slipway.cleanup", slipway, "cleanup"),
        ]
    )
    for label, owner, method_name in calls:
        step = {"step": label, "success": False, "detail": None}
        try:
            returned = getattr(owner, method_name)()
            if returned is False:
                raise RuntimeError("适配器明确返回 false")
            step["success"] = True
        except Exception as exc:
            result["complete"] = False
            step["detail"] = str(exc)
        result["steps"].append(step)
    return result


def _group_request(
    package: Mapping[str, object], group: Mapping[str, object], request_id: int,
    actual_position_mm: float | None, actual_reflectance_percent: float | None,
    *, synthetic: bool, template: Mapping[str, object] | None = None,
    group_fact: Mapping[str, object] | None = None,
    device_authorization: Mapping[str, object] | None = None,
    actual_reflectance_fact: Mapping[str, object] | None = None,
    debug_session_id: object = None,
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "dry_run_package_id": package.get("dry_run_package_id"),
        "package_sha256": package.get("package_sha256"),
        "truth_group_id": group.get("truth_group_id"),
        "repeat_id": group.get("repeat_id"),
        "expected_request_id": request_id,
        "debug_session_id": debug_session_id,
        "planned_position_mm": group.get("planned_target_mm"),
        "planned_reflectance_percent": group.get("planned_reflectance_percent"),
        "actual_position_mm": actual_position_mm,
        "actual_reflectance_percent": actual_reflectance_percent,
        "actual_reflectance_semantics": (
            actual_reflectance_fact.get("source")
            if isinstance(actual_reflectance_fact, Mapping) else None
        ),
        "actual_reflectance_fact": (
            dict(actual_reflectance_fact)
            if isinstance(actual_reflectance_fact, Mapping) else None
        ),
        "capture_session_template": (
            dict(template) if isinstance(template, Mapping) else None
        ),
        "group_fact": (dict(group_fact) if isinstance(group_fact, Mapping) else None),
        "device_session_authorization": (
            dict(device_authorization)
            if isinstance(device_authorization, Mapping) else None
        ),
        "preview_request_template": group.get("preview_request_template"),
        "dry_run_group": dict(group),
        "synthetic": synthetic,
    }


def _execute(
    wrapper: dict[str, object], package: dict[str, Any], groups: list[dict[str, Any]],
    slipway: object, reflectance: object, capture: object, *, synthetic: bool,
) -> dict[str, Any]:
    """逐组串行执行；一组失败后不再触发后续位置和设备动作。"""

    operation = "SIMULATE_CAPTURE_MATRIX_SESSION" if synthetic else "RUN_CAPTURE_MATRIX_SESSION"
    result = _base(operation, read_only=False, synthetic=synthetic)
    request_ids = _fill_plan(result, package, groups)
    start = int(wrapper["resume_group_index"])
    result.update({"group_cursor": start, "state": "RUNNING", "status": "RUNNING"})
    result["current_group"] = result["truth_groups"][start] if start < len(groups) else None
    acquired = synthetic or _RUN_LOCK.acquire(blocking=False)
    if not acquired:
        result.update({"status": "SESSION_BUSY", "state": "STOPPED"})
        result["failure"] = _issue("SESSION_BUSY", "matrix", "已有矩阵会话在执行")
        result["issues"].append(result["failure"])
        return result
    reflectance_touched = False
    slipway_touched = False
    template: dict[str, object] | None = None
    group_facts: dict[tuple[str, str], dict[str, object]] = {}
    try:
        _validate_adapters(slipway, reflectance, capture)
        capability = str(reflectance.capability()).upper()
        if capability not in {REFLECTANCE_DEVICE_CONTROLLED, REFLECTANCE_MANUAL_CONFIRMATION}:
            raise CaptureMatrixSessionError(
                "REFLECTANCE_UNAVAILABLE", "reflectance.capability",
                "既无物理反馈也无显式人工确认能力",
            )
        if not synthetic:
            template, group_facts, _ = _prepare_physical_context(
                wrapper, package, groups, request_ids, start, reflectance, capture
            )
            if slipway.is_connected() is not True:
                raise CaptureMatrixSessionError(
                    "SLIPWAY_NOT_CONNECTED", "slipway", "滑台未连接"
                )
        # 设备连接、命令发送和采集开始必须来自设备会话或 API transport 的
        # 实际 Trace，不能仅凭 "not synthetic" 预先置真。
        for index in range(start, len(groups)):
            group = groups[index]
            current = _public_group(group, request_ids[index], "RUNNING")
            result["current_group"] = current
            try:
                target_reflectance = _number(
                    group.get("planned_reflectance_percent"),
                    f"truth_groups[{index}].planned_reflectance_percent", 0.0, 100.0,
                )
                if capability == REFLECTANCE_DEVICE_CONTROLLED:
                    reflectance_touched = not synthetic
                    if reflectance.set_target_percent(target_reflectance) is False:
                        raise CaptureMatrixSessionError(
                            "REFLECTANCE_SET_FAILED", "reflectance.set_target_percent",
                            "反射率设备拒绝目标",
                        )
                    if reflectance.wait_stable(int(wrapper["reflectance_timeout_ms"])) is not True:
                        raise CaptureMatrixSessionError(
                            "REFLECTANCE_TIMEOUT", "reflectance.wait_stable", "反射率未稳定"
                        )
                actual_reflectance = _number(
                    reflectance.read_or_confirm_actual_percent(),
                    "reflectance.actual_percent", 0.0, 100.0,
                )
                current["actual_reflectance_percent"] = actual_reflectance
                raw_reflectance_fact = reflectance.last_actual_fact()
                if not isinstance(raw_reflectance_fact, Mapping):
                    raise CaptureMatrixSessionError(
                        "REFLECTANCE_ACTUAL_FACT_MISSING",
                        "reflectance.last_actual_fact",
                        "实际反射率必须携带反馈来源和证据",
                    )
                actual_reflectance_fact = dict(raw_reflectance_fact)
                fact_percent = _number(
                    actual_reflectance_fact.get("actual_percent"),
                    "reflectance.actual_fact.actual_percent", 0.0, 100.0,
                )
                if fact_percent != actual_reflectance:
                    raise CaptureMatrixSessionError(
                        "REFLECTANCE_ACTUAL_FACT_MISMATCH",
                        "reflectance.actual_fact.actual_percent",
                        "来源证据与实际反射率数值不一致",
                    )
                current["actual_reflectance_semantics"] = (
                    actual_reflectance_fact.get("source")
                )
                current["actual_reflectance_fact"] = actual_reflectance_fact

                target_position = _number(
                    group.get("planned_target_mm"),
                    f"truth_groups[{index}].planned_target_mm", 0.0, 10000000.0,
                )
                slipway_touched = not synthetic
                if slipway.move_absolute_mm(target_position) is False:
                    raise CaptureMatrixSessionError(
                        "SLIPWAY_MOVE_FAILED", "slipway.move_absolute_mm", "滑台拒绝目标"
                    )
                result["slipway_moved"] = not synthetic
                if slipway.wait_stable(int(wrapper["motion_timeout_ms"])) is not True:
                    raise CaptureMatrixSessionError(
                        "SLIPWAY_TIMEOUT", "slipway.wait_stable", "滑台未在期限内到位"
                    )
                actual_position = _number(
                    slipway.read_actual_position_mm(),
                    "slipway.actual_position_mm", 0.0, 10000000.0,
                )
                current["actual_position_mm"] = actual_position
                if abs(actual_position - target_position) > float(wrapper["position_tolerance_mm"]):
                    raise CaptureMatrixSessionError(
                        "SLIPWAY_POSITION_MISMATCH", "slipway.actual_position_mm",
                        "滑台回读与计划位置超过容差",
                    )

                fact_key = (
                    str(group.get("truth_group_id")),
                    str(group.get("repeat_id")),
                )
                request = _group_request(
                    package, group, request_ids[index], actual_position,
                    actual_reflectance, synthetic=synthetic, template=template,
                    group_fact=group_facts.get(fact_key),
                    device_authorization=(
                        wrapper.get("device_session_authorization")
                        if isinstance(wrapper.get("device_session_authorization"), Mapping)
                        else None
                    ),
                    actual_reflectance_fact=actual_reflectance_fact,
                    debug_session_id=wrapper.get("debug_session_id"),
                )
                plan = capture.plan(request)
                if not isinstance(plan, Mapping) or plan.get("success") is not True:
                    raise CaptureMatrixSessionError(
                        "CAPTURE_PLAN_REJECTED", "capture_session.plan",
                        str(plan.get("status") if isinstance(plan, Mapping) else "计划结果无效"),
                    )
                capture_result, names = _capture_result(capture.run(request))
                safety = capture_result.get("safety")
                safety_map = dict(safety) if isinstance(safety, Mapping) else {}
                result["command_sent"] = bool(
                    result["command_sent"]
                    or safety_map.get("device_write_attempted")
                    or safety_map.get("command_write_count")
                )
                result["capture_started"] = bool(
                    result["capture_started"]
                    or safety_map.get("capture_started")
                )
                result["production_database_written"] = bool(
                    result["production_database_written"]
                    or capture_result.get("production_database_written")
                )
                for stage in current["stages"]:
                    name = str(stage.get("stage_name"))
                    stage["status"] = (
                        "SYNTHETIC_COMPLETE" if synthetic else "RECEIVED"
                    ) if name in names else "MISSING"
                current.update({
                    "capture_result": capture_result,
                    "database_write": capture_result.get("database_write"),
                    "status": "COMPLETED",
                    "complete": True,
                    # 完成物理采集不等于已准入训练；只有后续 DataRouter 明确回填
                    # trainable=true 才可进入训练集。
                    "trainable": capture_result.get("trainable") is True,
                    "provenance": "SYNTHETIC_EXPLICIT_ACTUALS" if synthetic else "PHYSICAL_ADAPTERS",
                })
                result["group_results"].append(current)
                result["completed_group_count"] += 1
                result["group_cursor"] = index + 1
                result["current_group"] = current
            except CaptureMatrixSessionError as exc:
                current["status"] = "STOPPED"
                current["issues"].append(_issue(exc.code, exc.path, exc.detail))
                result["group_results"].append(current)
                result["group_cursor"] = index
                result["failure"] = _issue(exc.code, exc.path, exc.detail)
                result["issues"].append(result["failure"])
                result.update({"status": "STOPPED", "state": "STOPPED"})
                break
        if result["failure"] is None:
            result.update({"success": True, "status": "COMPLETED", "state": "COMPLETED"})
    except CaptureMatrixSessionError as exc:
        before_action = not reflectance_touched and not slipway_touched
        result.update({
            "status": "STOPPED_BEFORE_ACTION" if before_action else "STOPPED",
            "state": "STOPPED_BEFORE_ACTION" if before_action else "STOPPED",
        })
        result["failure"] = _issue(exc.code, exc.path, exc.detail)
        result["issues"].append(result["failure"])
    except Exception as exc:
        before_action = not reflectance_touched and not slipway_touched
        result.update({
            "status": "STOPPED_BEFORE_ACTION" if before_action else "STOPPED",
            "state": "STOPPED_BEFORE_ACTION" if before_action else "STOPPED",
        })
        result["failure"] = _issue("MATRIX_INTERNAL_ERROR", "matrix", str(exc))
        result["issues"].append(result["failure"])
    finally:
        result["cleanup"] = _cleanup(
            slipway, reflectance, capture,
            reflectance_touched=reflectance_touched,
            slipway_touched=slipway_touched,
        )
        if not synthetic:
            _RUN_LOCK.release()
    result["resume"] = {
        "available": result["status"] in {"STOPPED", "STOPPED_BEFORE_ACTION"}
        and result["group_cursor"] < result["group_count"],
        "group_index": result["group_cursor"],
    }
    if not result["cleanup"]["complete"]:
        result.update({"success": False, "status": "STOPPED_CLEANUP_INCOMPLETE", "state": "STOPPED"})
        issue = _issue("CLEANUP_INCOMPLETE", "cleanup", "一个或多个安全清理步骤失败")
        result["issues"].append(issue)
        result["failure"] = result["failure"] or issue
    return result


class _SyntheticSlipway:
    """只读取调用方显式提供的位置 actual，不从计划位置推导。"""

    def __init__(self, actuals: list[dict[str, object]]) -> None:
        self._actuals = actuals
        self._index = -1

    def is_connected(self) -> bool:
        return True

    def move_absolute_mm(self, target_mm: float) -> bool:
        self._index += 1
        return True

    def wait_stable(self, timeout_ms: int) -> bool:
        return True

    def read_actual_position_mm(self) -> float:
        return float(self._actuals[self._index]["actual_position_mm"])

    def stop(self) -> bool:
        return True

    def cleanup(self) -> bool:
        return True


class _SyntheticReflectance:
    """只读取调用方显式提供的反射率 actual。"""

    def __init__(self, actuals: list[dict[str, object]]) -> None:
        self._actuals = actuals
        self._index = -1

    def capability(self) -> str:
        return REFLECTANCE_DEVICE_CONTROLLED

    def supports_target_percent(self, target_percent: float) -> bool:
        return 0.0 <= float(target_percent) <= 100.0

    def set_target_percent(self, target_percent: float) -> bool:
        self._index += 1
        return True

    def wait_stable(self, timeout_ms: int) -> bool:
        return True

    def read_or_confirm_actual_percent(self) -> float:
        return float(self._actuals[self._index]["actual_reflectance_percent"])

    def last_actual_fact(self) -> Mapping[str, object]:
        actual = float(self._actuals[self._index]["actual_reflectance_percent"])
        return {
            "source": "SYNTHETIC_EXPLICIT_ACTUAL",
            "physical_feedback": "NONE",
            "optical_feedback": False,
            "actual_percent": actual,
        }

    def stop(self) -> bool:
        return True

    def cleanup(self) -> bool:
        return True


class _SyntheticCaptureSession:
    """按组返回调用方显式提供的三段结果。"""

    def __init__(self, actuals: list[dict[str, object]]) -> None:
        self._actuals = actuals
        self._index = 0

    def plan(self, group_request: Mapping[str, object]) -> dict[str, object]:
        return {"success": True, "status": "SYNTHETIC_PLAN_READY"}

    def preflight_matrix(
        self, group_requests: list[Mapping[str, object]]
    ) -> dict[str, object]:
        return {
            "success": bool(group_requests),
            "status": "SYNTHETIC_PREFLIGHT_READY",
            "group_count": len(group_requests),
        }

    def run(self, group_request: Mapping[str, object]) -> Mapping[str, object]:
        value = self._actuals[self._index]["capture_result"]
        self._index += 1
        return dict(value) if isinstance(value, Mapping) else {}

    def cleanup(self) -> bool:
        return True


def _simulation_actuals(value: object, groups: list[dict[str, Any]]) -> list[dict[str, object]]:
    """仿真 actual 必须与每个 dry-run 组逐项、逐身份对应。"""

    if not isinstance(value, list) or len(value) != len(groups):
        raise CaptureMatrixSessionError(
            "SIMULATION_ACTUALS_REQUIRED", "simulation_actuals",
            "必须为每个真值组显式提供一条 synthetic actual",
        )
    expected = {
        "truth_group_id", "actual_position_mm", "actual_reflectance_percent",
        "capture_result",
    }
    result: list[dict[str, object]] = []
    for index, raw in enumerate(value):
        if not isinstance(raw, Mapping) or set(raw) != expected:
            raise CaptureMatrixSessionError(
                "INVALID_SIMULATION_ACTUAL", f"simulation_actuals[{index}]",
                "字段必须精确包含组身份、两个 actual 和 capture_result",
            )
        group_id = str(groups[index].get("truth_group_id"))
        if raw.get("truth_group_id") != group_id:
            raise CaptureMatrixSessionError(
                "SIMULATION_GROUP_MISMATCH",
                f"simulation_actuals[{index}].truth_group_id",
                "synthetic actual 与 dry-run 组顺序或身份不一致",
            )
        item = dict(raw)
        item["actual_position_mm"] = _number(
            item["actual_position_mm"],
            f"simulation_actuals[{index}].actual_position_mm", 0.0, 10000000.0,
        )
        item["actual_reflectance_percent"] = _number(
            item["actual_reflectance_percent"],
            f"simulation_actuals[{index}].actual_reflectance_percent", 0.0, 100.0,
        )
        if not isinstance(item["capture_result"], Mapping):
            raise CaptureMatrixSessionError(
                "INVALID_SIMULATION_ACTUAL",
                f"simulation_actuals[{index}].capture_result",
                "必须是三段会话结果对象",
            )
        result.append(item)
    return result


def simulate_capture_matrix_session(
    source: str | bytes | bytearray | Mapping[str, object],
) -> dict[str, Any]:
    """使用显式 synthetic actual 走同一组级状态机，结果永不可发布。"""

    try:
        wrapper, package, groups = _prepare(source)
        actuals = _simulation_actuals(wrapper["simulation_actuals"], groups)
        start = int(wrapper["resume_group_index"])
        active_actuals = actuals[start:]
        return _execute(
            wrapper, package, groups,
            _SyntheticSlipway(active_actuals),
            _SyntheticReflectance(active_actuals),
            _SyntheticCaptureSession(active_actuals),
            synthetic=True,
        )
    except CaptureMatrixSessionError as exc:
        result = _base("SIMULATE_CAPTURE_MATRIX_SESSION", read_only=False, synthetic=True)
        result.update({"status": "SIMULATION_REJECTED", "state": "STOPPED"})
        result["failure"] = _issue(exc.code, exc.path, exc.detail)
        result["issues"].append(result["failure"])
        return result
    except Exception as exc:
        result = _base("SIMULATE_CAPTURE_MATRIX_SESSION", read_only=False, synthetic=True)
        result.update({"status": "SIMULATION_REJECTED", "state": "STOPPED"})
        result["failure"] = _issue("SIMULATION_INTERNAL_ERROR", "simulation", str(exc))
        result["issues"].append(result["failure"])
        return result


def run_capture_matrix_session(
    source: str | bytes | bytearray | Mapping[str, object],
    slipway: SlipwayMotionAdapter | None = None,
    reflectance: ReflectanceAdapter | None = None,
    capture_session: CaptureSessionAdapter | None = None,
) -> dict[str, Any]:
    """经矩阵级授权执行物理矩阵；缺适配器时在任何动作前关闭。"""

    try:
        wrapper, package, groups = _prepare(source)
        debug_session_requested = wrapper.get("debug_session_id") is not None
        if not _authorization_granted(
            wrapper["authorization"],
            require_database_write=debug_session_requested,
        ):
            raise CaptureMatrixSessionError(
                "AUTHORIZATION_REQUIRED", "authorization",
                (
                    "设备、命令、采集、滑台、数据库写入五项授权和固定确认文本必须全部满足"
                    if debug_session_requested
                    else "四项授权和固定确认文本必须全部满足"
                ),
            )
        debug_session_id = wrapper.get("debug_session_id")
        if debug_session_id is not None:
            try:
                debug_session_id = int(debug_session_id)
            except (TypeError, ValueError) as exc:
                raise CaptureMatrixSessionError(
                    "DEBUG_SESSION_INVALID", "debug_session_id",
                    "必须是已有活动调试会话的正整数 ID",
                ) from exc
            from core.debug_db import session_validate_capture_target

            session_gate = session_validate_capture_target(debug_session_id)
            if session_gate.get("success") is not True:
                raise CaptureMatrixSessionError(
                    str(session_gate.get("status") or "DEBUG_SESSION_REJECTED"),
                    "debug_session_id",
                    "真实采集只允许写入显式选择的活动调试会话",
                )
            wrapper["debug_session_id"] = debug_session_id
        if slipway is None or reflectance is None or capture_session is None:
            raise CaptureMatrixSessionError(
                "HARDWARE_ADAPTERS_REQUIRED", "adapters",
                "必须注入滑台、反射率和三段会话三个适配器",
            )
        return _execute(
            wrapper, package, groups, slipway, reflectance, capture_session,
            synthetic=False,
        )
    except CaptureMatrixSessionError as exc:
        result = _base("RUN_CAPTURE_MATRIX_SESSION", read_only=False, synthetic=False)
        result["status"] = (
            "WAIT_AUTH" if exc.code == "AUTHORIZATION_REQUIRED"
            else "STOPPED_BEFORE_ACTION"
        )
        result["state"] = result["status"]
        result["failure"] = _issue(exc.code, exc.path, exc.detail)
        result["issues"].append(result["failure"])
        return result
    except Exception as exc:
        result = _base("RUN_CAPTURE_MATRIX_SESSION", read_only=False, synthetic=False)
        result.update({"status": "STOPPED_BEFORE_ACTION", "state": "STOPPED_BEFORE_ACTION"})
        result["failure"] = _issue("RUN_INTERNAL_ERROR", "run", str(exc))
        result["issues"].append(result["failure"])
        return result


__all__ = [
    "CAPTURE_MATRIX_SESSION_CONFIRMATION",
    "CAPTURE_MATRIX_SESSION_SCHEMA_VERSION",
    "CaptureMatrixSessionError",
    "CaptureSessionAdapter",
    "ReflectanceAdapter",
    "SlipwayMotionAdapter",
    "plan_capture_matrix_session",
    "run_capture_matrix_session",
    "simulate_capture_matrix_session",
]
