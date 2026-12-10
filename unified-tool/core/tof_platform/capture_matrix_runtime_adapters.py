"""Capture Matrix 对既有滑台与旋转反射靶的生产运行时适配器。

本模块只桥接已经由用户连接并归 ``DeviceHub`` 所有的控制器。导入模块和构造
适配器都不会解析 Hub、连接设备、发送命令或读取位置；只有协议动作方法才会
访问现场控制器。清理只清除本适配器的事务状态，绝不关闭共享 TCP 连接。

旋转反射靶没有光学反射率传感器。这里返回的 actual 来自“物理脉冲回读后按
控制器映射表换算出的标签”，其语义固定为 ``POSITION_MAPPED``，不能解释成
光学实测反射率。
"""

from __future__ import annotations

import asyncio
import inspect
import math
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from .capture_matrix_session_service import REFLECTANCE_DEVICE_CONTROLLED


POSITION_MAPPED = "POSITION_MAPPED"
"""反射率 actual 的固定来源：电机脉冲位置映射，不是光学传感器反馈。"""


class CaptureMatrixRuntimeAdapterError(RuntimeError):
    """携带稳定错误码、动作名和中文原因的运行时适配错误。"""

    def __init__(self, code: str, operation: str, detail: str) -> None:
        super().__init__(f"{code}:{operation}: {detail}")
        self.code = str(code)
        self.operation = str(operation)
        self.detail = str(detail)


HubProvider = Callable[[], object]
AsyncRunner = Callable[[Awaitable[object], float], object]


def _default_hub_provider() -> object:
    """仅在第一次现场动作发生时延迟加载正式 DeviceHub。"""

    from core.device_hub import get_device_hub

    return get_device_hub()


def _finite_number(value: object, operation: str, *, minimum: float = 0.0) -> float:
    """拒绝布尔值、NaN、无穷大和越界现场数值。"""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CaptureMatrixRuntimeAdapterError(
            "INVALID_DEVICE_VALUE", operation, "设备返回值不是有限数值"
        )
    number = float(value)
    if not math.isfinite(number) or number < minimum:
        raise CaptureMatrixRuntimeAdapterError(
            "INVALID_DEVICE_VALUE", operation, f"设备返回值越界: {value!r}"
        )
    return number


class _DeviceHubAdapterBase:
    """共享惰性 Hub 解析、连接检查和带超时的异步调用规则。"""

    _controller_attribute = ""

    def __init__(
        self,
        hub_provider: HubProvider | object | None = None,
        *,
        operation_timeout_ms: int = 30000,
        async_runner: AsyncRunner | None = None,
    ) -> None:
        if isinstance(operation_timeout_ms, bool) or int(operation_timeout_ms) <= 0:
            raise ValueError("operation_timeout_ms 必须是正整数")
        # 这里只保存引用；禁止在构造阶段调用 provider 或读取控制器属性。
        self._hub_provider = hub_provider or _default_hub_provider
        self._operation_timeout_seconds = int(operation_timeout_ms) / 1000.0
        self._async_runner = async_runner

    def _hub(self) -> object:
        try:
            provider = self._hub_provider
            hub = provider() if callable(provider) else provider
        except Exception as exc:
            raise CaptureMatrixRuntimeAdapterError(
                "DEVICE_HUB_UNAVAILABLE", "hub.resolve", f"无法取得设备中心: {exc}"
            ) from exc
        if hub is None:
            raise CaptureMatrixRuntimeAdapterError(
                "DEVICE_HUB_UNAVAILABLE", "hub.resolve", "设备中心不存在"
            )
        return hub

    def _controller(self, *, require_connected: bool = True) -> object:
        hub = self._hub()
        controller = getattr(hub, self._controller_attribute, None)
        if controller is None:
            raise CaptureMatrixRuntimeAdapterError(
                "CONTROLLER_NOT_AVAILABLE",
                f"hub.{self._controller_attribute}",
                "设备尚未由现有上位机创建并连接",
            )
        if require_connected and getattr(controller, "is_connected", False) is not True:
            raise CaptureMatrixRuntimeAdapterError(
                "CONTROLLER_NOT_CONNECTED",
                f"hub.{self._controller_attribute}",
                "只允许复用已经连接的控制器",
            )
        return controller

    def _is_connected(self) -> bool:
        try:
            controller = self._controller(require_connected=False)
        except CaptureMatrixRuntimeAdapterError:
            return False
        return getattr(controller, "is_connected", False) is True

    @staticmethod
    async def _await_value(awaitable: Awaitable[object]) -> object:
        return await awaitable

    def _run_awaitable(self, awaitable: Awaitable[object], operation: str) -> object:
        """同步桥接协程；活动事件循环中没有 runner 时明确失败，绝不阻塞等待。"""

        try:
            if self._async_runner is not None:
                return self._async_runner(awaitable, self._operation_timeout_seconds)

            try:
                asyncio.get_running_loop()
            except RuntimeError:
                pass
            else:
                if inspect.iscoroutine(awaitable):
                    awaitable.close()
                raise CaptureMatrixRuntimeAdapterError(
                    "ASYNC_CONTEXT_UNSUPPORTED",
                    operation,
                    "当前线程已有运行中的事件循环，且未注入安全 async_runner",
                )

            return asyncio.run(
                asyncio.wait_for(
                    self._await_value(awaitable),
                    timeout=self._operation_timeout_seconds,
                )
            )
        except CaptureMatrixRuntimeAdapterError:
            raise
        except (asyncio.TimeoutError, TimeoutError) as exc:
            raise CaptureMatrixRuntimeAdapterError(
                "DEVICE_OPERATION_TIMEOUT", operation, "设备动作超过适配器超时"
            ) from exc
        except Exception as exc:
            raise CaptureMatrixRuntimeAdapterError(
                "DEVICE_OPERATION_FAILED", operation, f"设备动作异常: {exc}"
            ) from exc

    def _call(self, controller: object, method_name: str, *args: object) -> object:
        operation = f"{self._controller_attribute}.{method_name}"
        method = getattr(controller, method_name, None)
        if not callable(method):
            raise CaptureMatrixRuntimeAdapterError(
                "CONTROLLER_METHOD_MISSING", operation, "正式控制器缺少所需方法"
            )
        try:
            value = method(*args)
        except Exception as exc:
            raise CaptureMatrixRuntimeAdapterError(
                "DEVICE_OPERATION_FAILED", operation, f"调用设备动作失败: {exc}"
            ) from exc
        if inspect.isawaitable(value):
            return self._run_awaitable(value, operation)
        return value


class DeviceHubSlipwayMotionAdapter(_DeviceHubAdapterBase):
    """复用 ``hub.slipway`` 的 Capture Matrix 滑台生产适配器。"""

    _controller_attribute = "slipway"

    def __init__(
        self,
        hub_provider: HubProvider | object | None = None,
        *,
        operation_timeout_ms: int = 30000,
        async_runner: AsyncRunner | None = None,
    ) -> None:
        super().__init__(
            hub_provider,
            operation_timeout_ms=operation_timeout_ms,
            async_runner=async_runner,
        )
        self._move_verified = False
        self._last_target_mm: float | None = None

    def is_connected(self) -> bool:
        """只读控制器连接标志；不发网络探测命令。"""

        return self._is_connected()

    def move_absolute_mm(self, target_mm: float) -> bool:
        """执行绝对毫米移动；底层 ``move_to`` 成功已包含到位回读验证。"""

        target = _finite_number(target_mm, "slipway.move_absolute_mm")
        self._move_verified = False
        self._last_target_mm = target
        controller = self._controller()
        accepted = self._call(controller, "move_to", target) is True
        self._move_verified = accepted
        return accepted

    def wait_stable(self, timeout_ms: int) -> bool:
        """消费本次 ``move_to`` 的已验证事务标志，不读取位置缓存冒充事实。"""

        if isinstance(timeout_ms, bool) or int(timeout_ms) <= 0:
            raise CaptureMatrixRuntimeAdapterError(
                "INVALID_TIMEOUT", "slipway.wait_stable", "timeout_ms 必须大于零"
            )
        return self._move_verified

    def read_actual_position_mm(self) -> float:
        """强制调用现场 ``get_position``，绝不回填计划值或缓存值。"""

        controller = self._controller()
        actual = self._call(controller, "get_position")
        return _finite_number(actual, "slipway.read_actual_position_mm")

    def stop(self) -> bool:
        """只发停止运动；控制器不存在或已断开时视为没有待停动作。"""

        self._move_verified = False
        try:
            controller = self._controller(require_connected=False)
        except CaptureMatrixRuntimeAdapterError:
            return True
        if getattr(controller, "is_connected", False) is not True:
            return True
        return self._call(controller, "stop") is True

    def cleanup(self) -> bool:
        """只清除会话事务状态；不得调用 disconnect 或关闭共享 socket。"""

        self._move_verified = False
        self._last_target_mm = None
        return True


class DeviceHubRotaryReflectanceAdapter(_DeviceHubAdapterBase):
    """旋转反射靶生产适配器，actual 语义固定为位置映射。

    ``DEVICE_CONTROLLED`` 仅表示机械转靶可受控且有物理脉冲回读；它不表示存在
    光学反射率传感器。调用方可通过 ``actual_semantics`` 和 ``last_actual_fact``
    保存这一来源事实。
    """

    _controller_attribute = "rotary"
    actual_semantics = POSITION_MAPPED
    optical_feedback = False

    def __init__(
        self,
        hub_provider: HubProvider | object | None = None,
        *,
        operation_timeout_ms: int = 30000,
        async_runner: AsyncRunner | None = None,
    ) -> None:
        super().__init__(
            hub_provider,
            operation_timeout_ms=operation_timeout_ms,
            async_runner=async_runner,
        )
        self._move_verified = False
        self._target_percent: float | None = None
        self._last_actual_fact: dict[str, object] | None = None

    def capability(self) -> str:
        """声明机械设备受控；actual 的细分语义见 ``POSITION_MAPPED``。"""

        return REFLECTANCE_DEVICE_CONTROLLED

    @staticmethod
    def _position_mapping(controller: object) -> Mapping[str, object]:
        """读取控制器静态档位表，不发送运动或位置查询命令。"""

        for name in ("REFLECTANCE_POSITIONS", "POSITIONS"):
            value = getattr(controller, name, None)
            if isinstance(value, Mapping):
                return value
        return {}

    def supports_target_percent(self, target_percent: float) -> bool:
        """动作前只读确认物理转靶是否存在对应百分比档位。"""

        _target, label = self._target_label(target_percent)
        controller = self._controller()
        return label in self._position_mapping(controller)

    @staticmethod
    def _target_label(target_percent: float) -> tuple[float, str]:
        target = _finite_number(
            target_percent, "reflectance.set_target_percent", minimum=0.0
        )
        if target > 100.0 or not target.is_integer():
            raise CaptureMatrixRuntimeAdapterError(
                "UNSUPPORTED_REFLECTANCE_TARGET",
                "reflectance.set_target_percent",
                "转靶只接受映射表中的整数百分比标签",
            )
        return target, f"{int(target)}%"

    def set_target_percent(self, target_percent: float) -> bool:
        """按百分比标签驱动转靶，成功仅代表底层运动与脉冲到位验证通过。"""

        target, label = self._target_label(target_percent)
        self._move_verified = False
        self._target_percent = target
        self._last_actual_fact = None
        controller = self._controller()
        if label not in self._position_mapping(controller):
            raise CaptureMatrixRuntimeAdapterError(
                "UNSUPPORTED_REFLECTANCE_TARGET",
                "reflectance.set_target_percent",
                f"物理转靶没有 {label} 档位",
            )
        accepted = self._call(controller, "move_to_reflectance", label) is True
        self._move_verified = accepted
        return accepted

    def wait_stable(self, timeout_ms: int) -> bool:
        """使用本次转靶动作的底层到位验证结果，不读取反射率标签缓存。"""

        if isinstance(timeout_ms, bool) or int(timeout_ms) <= 0:
            raise CaptureMatrixRuntimeAdapterError(
                "INVALID_TIMEOUT", "reflectance.wait_stable", "timeout_ms 必须大于零"
            )
        return self._move_verified

    @staticmethod
    def _percent_from_label(label: object) -> float:
        if not isinstance(label, str) or not label.endswith("%"):
            raise CaptureMatrixRuntimeAdapterError(
                "REFLECTANCE_POSITION_UNMAPPED",
                "reflectance.read_actual",
                f"脉冲位置无法映射到反射率标签: {label!r}",
            )
        try:
            value = float(label[:-1])
        except ValueError as exc:
            raise CaptureMatrixRuntimeAdapterError(
                "REFLECTANCE_POSITION_UNMAPPED",
                "reflectance.read_actual",
                f"反射率标签格式错误: {label!r}",
            ) from exc
        if not math.isfinite(value) or not 0.0 <= value <= 100.0:
            raise CaptureMatrixRuntimeAdapterError(
                "REFLECTANCE_POSITION_UNMAPPED",
                "reflectance.read_actual",
                f"反射率标签越界: {label!r}",
            )
        return value

    def read_or_confirm_actual_percent(self) -> float:
        """读取物理脉冲并映射标签；结果不是光学实测反射率。"""

        controller = self._controller()
        pulse = _finite_number(
            self._call(controller, "get_position"),
            "reflectance.read_actual_pulse",
        )
        mapper = getattr(controller, "get_reflectance_from_position", None)
        if not callable(mapper):
            raise CaptureMatrixRuntimeAdapterError(
                "CONTROLLER_METHOD_MISSING",
                "rotary.get_reflectance_from_position",
                "正式转靶控制器缺少位置映射方法",
            )
        try:
            label = mapper(int(round(pulse)))
        except Exception as exc:
            raise CaptureMatrixRuntimeAdapterError(
                "REFLECTANCE_MAPPING_FAILED",
                "rotary.get_reflectance_from_position",
                f"脉冲位置映射失败: {exc}",
            ) from exc
        actual = self._percent_from_label(label)
        if self._target_percent is not None and actual != self._target_percent:
            raise CaptureMatrixRuntimeAdapterError(
                "REFLECTANCE_POSITION_MISMATCH",
                "reflectance.read_actual",
                f"位置映射为 {actual:g}%，目标为 {self._target_percent:g}%",
            )
        self._last_actual_fact = {
            "source": POSITION_MAPPED,
            "physical_feedback": "ROTARY_PULSE",
            "optical_feedback": False,
            "pulse": pulse,
            "mapped_label": label,
            "actual_percent": actual,
            "target_percent": self._target_percent,
        }
        return actual

    def last_actual_fact(self) -> Mapping[str, object] | None:
        """返回位置映射证据副本，防止调用方修改适配器内部状态。"""

        return dict(self._last_actual_fact) if self._last_actual_fact is not None else None

    def stop(self) -> bool:
        """只停止转靶运动；绝不调用继承的 disconnect 关闭共享 socket。"""

        self._move_verified = False
        try:
            controller = self._controller(require_connected=False)
        except CaptureMatrixRuntimeAdapterError:
            return True
        if getattr(controller, "is_connected", False) is not True:
            return True
        return self._call(controller, "stop") is True

    def cleanup(self) -> bool:
        """只清本组目标和 actual 证据；共享控制器及连接继续归用户所有。"""

        self._move_verified = False
        self._target_percent = None
        self._last_actual_fact = None
        return True


__all__ = [
    "CaptureMatrixRuntimeAdapterError",
    "DeviceHubRotaryReflectanceAdapter",
    "DeviceHubSlipwayMotionAdapter",
    "POSITION_MAPPED",
]
