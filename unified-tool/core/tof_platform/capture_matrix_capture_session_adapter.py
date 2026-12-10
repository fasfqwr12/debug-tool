"""Capture Matrix 到 CaptureFacts 三段设备会话的生产适配器。

矩阵服务把三个不同层次的事实放进每个 ``group_request``：

* ``preview_request_template``：dry-run 确定性生成的组身份、Profile 和采集配置；
* ``capture_session_template``：现场确认的 VersionChain 与设备会话超时；
* ``group_fact``：逐组独立确认的 truth 和温度，不从滑台计划位置推导。

``preflight_matrix`` 只生成并校验设备请求，不触碰 transport。真正 ``run`` 时
还必须提供滑台和转靶的物理回读，随后才允许调用 CaptureFacts 严格
S0/S1/S2 设备会话。适配器不创建、关闭或断开调用方拥有的串口。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from typing import Any

from .capture_facts_device_session_service import (
    CAPTURE_FACTS_DEVICE_SESSION_CONFIRMATION,
    CAPTURE_FACTS_DEVICE_SESSION_SCHEMA_VERSION,
    CaptureFactsDeviceTransport,
    execute_capture_facts_device_session,
    plan_capture_facts_device_session,
)


CAPTURE_MATRIX_CAPTURE_SESSION_ADAPTER_SCHEMA_VERSION = 1
MATRIX_DEVICE_AUTHORIZATION_CONFIRMATION = (
    CAPTURE_FACTS_DEVICE_SESSION_CONFIRMATION
)

_DEVICE_AUTHORIZATION_FIELDS = frozenset(
    {"allow_device", "allow_command", "allow_capture", "confirmation"}
)
_SESSION_TEMPLATE_FIELDS = frozenset(
    {
        "schema_version", "profile_snapshot_json",
        "expected_profile_sha256", "expected_profile_crc32",
        "expected_profile_version", "version_chain",
        "ack_timeout_ms", "stage_timeout_ms",
    }
)
_GROUP_FACT_FIELDS = frozenset(
    {
        "truth_group_id", "repeat_id", "truth_mm",
        "temperature_millic", "truth_source",
        "temperature_source",
    }
)
_PROFILE_FIELDS = (
    "profile_snapshot_json", "expected_profile_sha256",
    "expected_profile_crc32", "expected_profile_version",
)


class CaptureMatrixCaptureSessionAdapterError(RuntimeError):
    """携带稳定 code/path 的矩阵设备会话适配错误。"""

    def __init__(self, code: str, path: str, detail: str) -> None:
        super().__init__(f"{code}:{path}: {detail}")
        self.code = str(code)
        self.path = str(path)
        self.detail = str(detail)


def _issue(code: str, path: str, detail: str) -> dict[str, str]:
    return {"code": code, "path": path, "detail": detail}


def _mapping(value: object, path: str) -> dict[str, object]:
    if not isinstance(value, Mapping):
        raise CaptureMatrixCaptureSessionAdapterError(
            "INVALID_FIELD", path, "必须是对象"
        )
    return dict(value)


def _exact_mapping(
    value: object, path: str, fields: frozenset[str]
) -> dict[str, object]:
    result = _mapping(value, path)
    actual = set(result)
    if actual != set(fields):
        missing = sorted(set(fields) - actual)
        unknown = sorted(actual - set(fields))
        detail = (
            ("缺少 " + ",".join(missing)) if missing
            else ("包含未冻结字段 " + ",".join(unknown))
        )
        raise CaptureMatrixCaptureSessionAdapterError(
            "SCHEMA_MISMATCH", path, detail
        )
    return result


def _required(value: Mapping[str, object], name: str, path: str) -> object:
    if name not in value or value[name] is None:
        raise CaptureMatrixCaptureSessionAdapterError(
            "MISSING_FIELD", f"{path}.{name}", "必须显式提供且不能为 null"
        )
    return value[name]


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CaptureMatrixCaptureSessionAdapterError(
            "INVALID_FIELD", path, "必须是非空文本"
        )
    return value.strip()


def _validate_device_authorization(value: object) -> dict[str, object]:
    authorization = _exact_mapping(
        value, "device_session_authorization", _DEVICE_AUTHORIZATION_FIELDS
    )
    for name in ("allow_device", "allow_command", "allow_capture"):
        if authorization[name] is not True:
            raise CaptureMatrixCaptureSessionAdapterError(
                "DEVICE_AUTHORIZATION_DENIED",
                f"device_session_authorization.{name}",
                "矩阵外层授权通过后，服务端转换的三项设备授权必须为 true",
            )
    if authorization["confirmation"] != MATRIX_DEVICE_AUTHORIZATION_CONFIRMATION:
        raise CaptureMatrixCaptureSessionAdapterError(
            "DEVICE_AUTHORIZATION_DENIED",
            "device_session_authorization.confirmation",
            "确认文本不是 CaptureFacts 单组设备授权",
        )
    return authorization


def _failure(
    operation: str,
    error: CaptureMatrixCaptureSessionAdapterError,
    *,
    read_only: bool,
    context: Mapping[str, object] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": CAPTURE_MATRIX_CAPTURE_SESSION_ADAPTER_SCHEMA_VERSION,
        "operation": operation,
        "success": False,
        "status": "PLAN_REJECTED" if read_only else "REQUEST_REJECTED",
        "state": "PLAN_REJECTED" if read_only else "REFUSED_BEFORE_WRITE",
        "read_only": read_only,
        "records": [],
        "issues": [_issue(error.code, error.path, error.detail)],
        "matrix_group_context": None if context is None else dict(context),
        "command_sent": False,
        "capture_started": False,
        "production_database_written": False,
        "flash_written": False,
        "release_eligible": False,
    }


class CaptureMatrixCaptureSessionAdapter:
    """把矩阵组请求物化为严格 CaptureFacts 设备请求。"""

    def __init__(self, transport: CaptureFactsDeviceTransport) -> None:
        if not callable(getattr(transport, "write", None)) or not callable(
            getattr(transport, "read", None)
        ):
            raise CaptureMatrixCaptureSessionAdapterError(
                "TRANSPORT_REQUIRED", "transport",
                "必须注入调用方已管理生命周期的 write/read transport",
            )
        self._transport = transport

    @staticmethod
    def _basic_context(group: Mapping[str, object]) -> dict[str, object]:
        fact = group.get("group_fact")
        fact_map = dict(fact) if isinstance(fact, Mapping) else {}
        return {
            "debug_session_id": group.get("debug_session_id"),
            "truth_group_id": group.get("truth_group_id"),
            "repeat_id": group.get("repeat_id"),
            "expected_request_id": group.get("expected_request_id"),
            "planned_position_mm": group.get("planned_position_mm"),
            "actual_position_mm": group.get("actual_position_mm"),
            "truth_mm": fact_map.get("truth_mm"),
            "truth_source": fact_map.get("truth_source"),
            "temperature_millic": fact_map.get("temperature_millic"),
        }

    @staticmethod
    def _labels(
        base: object, group: Mapping[str, object], fact: Mapping[str, object],
        *, reflectance_source: str,
    ) -> dict[str, str]:
        labels = _mapping(base, "capture_plan.labels")
        result = {str(key): str(value) for key, value in labels.items()}
        result.update(
            {
                "truth_source": str(fact["truth_source"]),
                "temperature_source": str(fact["temperature_source"]),
                "planned_position_mm": str(group["planned_position_mm"]),
                "actual_position_mm": (
                    "PENDING_PREFLIGHT"
                    if group.get("actual_position_mm") is None
                    else str(group["actual_position_mm"])
                ),
                "reflectance_source": reflectance_source,
                "dry_run_package_id": str(group.get("dry_run_package_id")),
                "package_sha256": str(group.get("package_sha256")),
            }
        )
        return result

    def _device_request(
        self, group_request: Mapping[str, object], *, require_actual: bool
    ) -> tuple[dict[str, object], dict[str, object]]:
        group = _mapping(group_request, "group_request")
        truth_group_id = _text(
            _required(group, "truth_group_id", "group_request"),
            "group_request.truth_group_id",
        )
        repeat_id = _text(
            _required(group, "repeat_id", "group_request"),
            "group_request.repeat_id",
        )
        request_id = _required(group, "expected_request_id", "group_request")
        _required(group, "planned_position_mm", "group_request")
        if group.get("synthetic") is True:
            raise CaptureMatrixCaptureSessionAdapterError(
                "SYNTHETIC_NOT_ALLOWED", "group_request.synthetic",
                "正式设备适配器拒绝合成组",
            )

        preview = _mapping(
            _required(group, "preview_request_template", "group_request"),
            "preview_request_template",
        )
        template = _exact_mapping(
            _required(group, "capture_session_template", "group_request"),
            "capture_session_template", _SESSION_TEMPLATE_FIELDS,
        )
        fact = _exact_mapping(
            _required(group, "group_fact", "group_request"),
            "group_fact", _GROUP_FACT_FIELDS,
        )
        authorization = _validate_device_authorization(
            _required(group, "device_session_authorization", "group_request")
        )
        if template["schema_version"] != CAPTURE_FACTS_DEVICE_SESSION_SCHEMA_VERSION:
            raise CaptureMatrixCaptureSessionAdapterError(
                "SCHEMA_MISMATCH", "capture_session_template.schema_version",
                "模板版本与 CaptureFacts 设备服务不一致",
            )
        for name in _PROFILE_FIELDS:
            if preview.get(name) != template[name]:
                raise CaptureMatrixCaptureSessionAdapterError(
                    "PROFILE_TEMPLATE_MISMATCH", f"capture_session_template.{name}",
                    "现场模板与 dry-run Profile 身份不一致",
                )
        if fact["truth_group_id"] != truth_group_id:
            raise CaptureMatrixCaptureSessionAdapterError(
                "GROUP_ID_MISMATCH", "group_fact.truth_group_id",
                "逐组事实与矩阵组身份不同",
            )
        if fact["repeat_id"] != repeat_id:
            raise CaptureMatrixCaptureSessionAdapterError(
                "REPEAT_ID_MISMATCH", "group_fact.repeat_id",
                "逐组事实与矩阵重复号不同",
            )

        preview_plan = _mapping(preview.get("capture_plan"), "capture_plan")
        if preview_plan.get("truth_group_id") != truth_group_id:
            raise CaptureMatrixCaptureSessionAdapterError(
                "GROUP_ID_MISMATCH", "capture_plan.truth_group_id",
                "dry-run 模板与矩阵组身份不同",
            )
        if preview_plan.get("repeat_id") != repeat_id:
            raise CaptureMatrixCaptureSessionAdapterError(
                "REPEAT_ID_MISMATCH", "capture_plan.repeat_id",
                "dry-run 模板与矩阵重复号不同",
            )

        actual_position = group.get("actual_position_mm")
        actual_reflectance = group.get("actual_reflectance_percent")
        actual_fact = group.get("actual_reflectance_fact")
        if require_actual:
            if actual_position is None:
                raise CaptureMatrixCaptureSessionAdapterError(
                    "ACTUAL_POSITION_REQUIRED", "group_request.actual_position_mm",
                    "正式设备请求必须使用滑台物理回读",
                )
            if actual_reflectance is None or not isinstance(actual_fact, Mapping):
                raise CaptureMatrixCaptureSessionAdapterError(
                    "ACTUAL_REFLECTANCE_REQUIRED",
                    "group_request.actual_reflectance_fact",
                    "正式设备请求必须使用带来源的转靶实际回读",
                )
            if actual_fact.get("actual_percent") != actual_reflectance:
                raise CaptureMatrixCaptureSessionAdapterError(
                    "ACTUAL_REFLECTANCE_MISMATCH",
                    "group_request.actual_reflectance_fact.actual_percent",
                    "反射率数值与来源证据不一致",
                )
            reflectance = actual_reflectance
            reflectance_source = _text(
                actual_fact.get("source"),
                "group_request.actual_reflectance_fact.source",
            )
        else:
            reflectance = _required(
                group, "planned_reflectance_percent", "group_request"
            )
            reflectance_source = "PLANNED_PREFLIGHT_ONLY"

        capture_plan = deepcopy(preview_plan)
        capture_plan["truth_mm"] = fact["truth_mm"]
        capture_plan["temperature_millic"] = fact["temperature_millic"]
        capture_plan["reflectance_percent"] = reflectance
        capture_plan["labels"] = self._labels(
            preview_plan.get("labels"), group, fact,
            reflectance_source=reflectance_source,
        )
        request = {
            "schema_version": CAPTURE_FACTS_DEVICE_SESSION_SCHEMA_VERSION,
            "profile_snapshot_json": deepcopy(template["profile_snapshot_json"]),
            "expected_profile_sha256": deepcopy(template["expected_profile_sha256"]),
            "expected_profile_crc32": deepcopy(template["expected_profile_crc32"]),
            "expected_profile_version": deepcopy(template["expected_profile_version"]),
            "capture_plan": capture_plan,
            "version_chain": deepcopy(
                _mapping(template["version_chain"], "capture_session_template.version_chain")
            ),
            "expected_request_id": request_id,
            "ack_timeout_ms": template["ack_timeout_ms"],
            "stage_timeout_ms": template["stage_timeout_ms"],
        }
        if require_actual:
            request["authorization"] = authorization
        return request, self._basic_context(group)

    def plan(self, group_request: Mapping[str, object]) -> dict[str, Any]:
        """只读校验一个最终设备请求；不触碰 transport。"""

        try:
            request, context = self._device_request(
                group_request, require_actual=False
            )
        except CaptureMatrixCaptureSessionAdapterError as exc:
            group = group_request if isinstance(group_request, Mapping) else {}
            return _failure(
                "PLAN_CAPTURE_MATRIX_GROUP_DEVICE_SESSION", exc,
                read_only=True, context=self._basic_context(group),
            )
        result = dict(plan_capture_facts_device_session(request))
        result["matrix_group_context"] = context
        return result

    def preflight_matrix(
        self, group_requests: Iterable[Mapping[str, object]]
    ) -> dict[str, Any]:
        """整批只读预检组身份、request_id 和设备请求。"""

        if isinstance(group_requests, (str, bytes, bytearray, Mapping)):
            groups: list[Mapping[str, object]] = []
        else:
            try:
                groups = list(group_requests)
            except TypeError:
                groups = []
        if not groups:
            error = CaptureMatrixCaptureSessionAdapterError(
                "EMPTY_MATRIX", "group_requests", "至少需要一个组"
            )
            return {
                **_failure(
                    "PREFLIGHT_CAPTURE_MATRIX_DEVICE_SESSIONS", error,
                    read_only=True,
                ),
                "group_count": 0, "planned_group_count": 0,
                "group_plans": [], "transport_touched": False,
            }

        plans = [self.plan(group) for group in groups]
        issues: list[dict[str, str]] = []
        request_ids: dict[object, int] = {}
        group_keys: dict[tuple[object, object], int] = {}
        for index, group in enumerate(groups):
            request_id = group.get("expected_request_id")
            if (
                isinstance(request_id, bool) or not isinstance(request_id, int)
                or not 1 <= request_id <= 0xFFFFFFFF
            ):
                issues.append(_issue(
                    "INVALID_REQUEST_ID",
                    f"group_requests[{index}].expected_request_id",
                    "必须是非零 U32",
                ))
            elif request_id in request_ids:
                issues.append(_issue(
                    "DUPLICATE_REQUEST_ID",
                    f"group_requests[{index}].expected_request_id",
                    f"与 group_requests[{request_ids[request_id]}] 重复",
                ))
            else:
                request_ids[request_id] = index
            key = (group.get("truth_group_id"), group.get("repeat_id"))
            if key in group_keys:
                issues.append(_issue(
                    "DUPLICATE_GROUP_IDENTITY", f"group_requests[{index}]",
                    f"与 group_requests[{group_keys[key]}] 重复",
                ))
            else:
                group_keys[key] = index

        for index, plan in enumerate(plans):
            if plan.get("success") is True:
                continue
            for item in plan.get("issues") or []:
                if isinstance(item, Mapping):
                    issues.append(_issue(
                        str(item.get("code") or "GROUP_PLAN_REJECTED"),
                        f"group_requests[{index}].{item.get('path') or 'request'}",
                        str(item.get("detail") or plan.get("status")),
                    ))
        success = not issues and all(plan.get("success") is True for plan in plans)
        return {
            "schema_version": CAPTURE_MATRIX_CAPTURE_SESSION_ADAPTER_SCHEMA_VERSION,
            "operation": "PREFLIGHT_CAPTURE_MATRIX_DEVICE_SESSIONS",
            "success": success,
            "status": (
                "MATRIX_PREFLIGHT_READY" if success
                else "MATRIX_PREFLIGHT_REJECTED"
            ),
            "state": "PLAN_READY" if success else "PLAN_REJECTED",
            "read_only": True,
            "group_count": len(groups),
            "planned_group_count": sum(
                plan.get("success") is True for plan in plans
            ),
            "group_plans": plans,
            "issues": issues,
            "transport_touched": False,
        }

    def run(self, group_request: Mapping[str, object]) -> dict[str, Any]:
        """使用物理 actual 生成请求并执行严格 S0/S1/S2 会话。"""

        try:
            request, context = self._device_request(
                group_request, require_actual=True
            )
        except CaptureMatrixCaptureSessionAdapterError as exc:
            group = group_request if isinstance(group_request, Mapping) else {}
            return _failure(
                "EXECUTE_CAPTURE_MATRIX_GROUP_DEVICE_SESSION", exc,
                read_only=False, context=self._basic_context(group),
            )
        binder = getattr(self._transport, "bind_expected_request_id", None)
        if callable(binder):
            binder(int(request["expected_request_id"]))
        debug_session_id = group_request.get("debug_session_id")
        ready_handler = None
        if debug_session_id is not None:
            from .capture_facts_debug_snapshot_service import (
                persist_capture_facts_debug_group,
            )

            def ready_handler(imported: object) -> Mapping[str, object]:
                return persist_capture_facts_debug_group(
                    debug_session_id=debug_session_id,
                    imported=imported,
                    device_request=request,
                    matrix_group_request=group_request,
                )
        result = dict(execute_capture_facts_device_session(
            request, transport=self._transport, ready_handler=ready_handler
        ))
        result["matrix_group_context"] = context
        return result

    def cleanup(self) -> bool:
        """连接和回调生命周期属于 Web API；本层没有可关闭资源。"""

        return True


__all__ = [
    "CAPTURE_MATRIX_CAPTURE_SESSION_ADAPTER_SCHEMA_VERSION",
    "MATRIX_DEVICE_AUTHORIZATION_CONFIRMATION",
    "CaptureMatrixCaptureSessionAdapter",
    "CaptureMatrixCaptureSessionAdapterError",
]
