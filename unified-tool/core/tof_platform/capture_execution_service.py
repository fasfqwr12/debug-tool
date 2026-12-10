"""冻结三段采集到训练准入的唯一生产执行服务。

本模块不连接设备、不控制滑台，也不提供正式数据库默认路径。调用方必须
注入已经冻结的 CaptureCycleContext、显式 S0/S1/S2 现场载荷和专用事务库。
适配失败时不会构造 Bundle、写库或调用 DataRouter；适配成功后严格执行
原子保存、重载复验、TRAIN 路由和 Artifact/Manifest 完整性校验。
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from .capture_cycle_context import (
    CaptureCycleContext,
    CaptureCycleContextError,
    adapt_frozen_capture_cycle,
)
from .capture_transaction_store import (
    CaptureTransactionReceipt,
    CaptureTransactionStore,
)
from .data_router import (
    DataRouteResult,
    ManifestRouteContext,
    route_bundle,
)
from .frame_contract import DatasetRole, FrameBundleRecord, SlotStatus, StageId


CAPTURE_EXECUTION_SCHEMA_VERSION = 1
CAPTURE_EXECUTION_READY = "READY"
CAPTURE_EXECUTION_BLOCKED = "BLOCKED_BY_CONTRACT"


class CaptureExecutionError(RuntimeError):
    """执行期不变量失败；storage_committed 指明专用事务是否已经落盘。"""

    def __init__(self, detail: str, *, storage_committed: bool = False) -> None:
        self.detail = str(detail)
        self.storage_committed = bool(storage_committed)
        super().__init__(self.detail)


@dataclass(frozen=True, slots=True)
class CaptureExecutionIssue:
    """适配阶段的确定性阻塞原因；该类结果保证零写入。"""

    code: str
    path: str
    detail: str


@dataclass(frozen=True, slots=True)
class CaptureExecutionResult:
    """强类型执行结果；READY 时四类生产制品必须同时存在。"""

    status: str
    issues: tuple[CaptureExecutionIssue, ...]
    bundle: FrameBundleRecord | None = None
    storage_receipt: CaptureTransactionReceipt | None = None
    route_result: DataRouteResult | None = None
    store_status: Mapping[str, object] | None = None

    def __post_init__(self) -> None:
        issues = tuple(self.issues)
        object.__setattr__(self, "issues", issues)
        if self.store_status is not None:
            object.__setattr__(
                self, "store_status", MappingProxyType(dict(self.store_status))
            )
        if self.status == CAPTURE_EXECUTION_READY:
            if issues:
                raise CaptureExecutionError("READY 结果不得携带阻塞原因")
            if (
                type(self.bundle) is not FrameBundleRecord
                or self.storage_receipt is None
                or type(self.route_result) is not DataRouteResult
                or self.store_status is None
            ):
                raise CaptureExecutionError("READY 结果缺少 Bundle/Receipt/Route/Store 证明")
        elif self.status == CAPTURE_EXECUTION_BLOCKED:
            if not issues:
                raise CaptureExecutionError("BLOCKED 结果必须携带原因")
            if any(
                value is not None
                for value in (
                    self.bundle,
                    self.storage_receipt,
                    self.route_result,
                    self.store_status,
                )
            ):
                raise CaptureExecutionError("BLOCKED 结果不得夹带构造物或写入证明")
        else:
            raise CaptureExecutionError(f"非法执行状态: {self.status}")

    @property
    def ready(self) -> bool:
        return self.status == CAPTURE_EXECUTION_READY


def _normalize_training_item(value: object) -> Mapping[str, str]:
    """写库前冻结训练项，避免事后因角色或 item_id 错误留下无效事务。"""

    if isinstance(value, Mapping):
        item_id = value.get("item_id")
        target_role = value.get("target_role", DatasetRole.TRAIN.value)
    else:
        item_id = getattr(value, "item_id", None)
        target_role = getattr(value, "target_role", DatasetRole.TRAIN.value)
    if not isinstance(item_id, str) or not item_id.strip():
        raise CaptureExecutionError("training_item.item_id 不能为空")
    try:
        role = DatasetRole(target_role)
    except (TypeError, ValueError) as exc:
        raise CaptureExecutionError("training_item.target_role 非法") from exc
    if role is not DatasetRole.TRAIN:
        raise CaptureExecutionError("采集执行服务当前只接受 TRAIN 训练项")
    return MappingProxyType(
        {"item_id": item_id.strip(), "target_role": DatasetRole.TRAIN.value}
    )


def _normalize_manifest_context(
    value: ManifestRouteContext | Mapping[str, object],
    context: CaptureCycleContext,
) -> ManifestRouteContext:
    """在任何写入前构造并交叉检查 Manifest 外部身份。"""

    if type(value) is ManifestRouteContext:
        manifest = value
    elif isinstance(value, Mapping):
        try:
            manifest = ManifestRouteContext(**dict(value))
        except (TypeError, ValueError) as exc:
            raise CaptureExecutionError(f"manifest_context 无效: {exc}") from exc
    else:
        raise CaptureExecutionError("manifest_context 必须是 ManifestRouteContext 或完整映射")
    if manifest.recipe_version != context.group.recipe_id:
        raise CaptureExecutionError(
            "manifest_context.recipe_version 与冻结采集 recipe_id 不一致"
        )
    return manifest


def _verify_restored_bundle(
    expected: FrameBundleRecord, restored: FrameBundleRecord
) -> None:
    """数据库重启读取后必须仍是一组严格 S0/S1/S2 CAPTURED 帧。"""

    if restored != expected:
        raise CaptureExecutionError(
            "事务重载后与适配产生的 FrameBundle 不一致", storage_committed=True
        )
    slots = restored.slot_map()
    if tuple(slots) != tuple(StageId):
        raise CaptureExecutionError(
            "事务重载后阶段不再严格为 S0/S1/S2", storage_committed=True
        )
    for stage in StageId:
        slot = slots[stage]
        if slot.status is not SlotStatus.CAPTURED or slot.frame is None:
            raise CaptureExecutionError(
                f"事务重载后 {stage.name} 不是完整 CAPTURED 帧",
                storage_committed=True,
            )


def execute_frozen_capture_cycle(
    *,
    context: CaptureCycleContext,
    stage_payloads: Mapping[StageId | int, Mapping[str, object]],
    store: CaptureTransactionStore,
    training_item: object,
    manifest_context: ManifestRouteContext | Mapping[str, object],
) -> CaptureExecutionResult:
    """执行唯一三段生产链；所有外部依赖必须由调用方显式注入。"""

    if type(context) is not CaptureCycleContext:
        raise CaptureExecutionError("context 必须是精确 CaptureCycleContext")
    if type(store) is not CaptureTransactionStore:
        raise CaptureExecutionError("store 必须是调用方注入的专用 CaptureTransactionStore")
    if DatasetRole(context.group.dataset_role) is not DatasetRole.TRAIN:
        raise CaptureExecutionError("冻结采集上下文必须声明 TRAIN 数据角色")
    normalized_item = _normalize_training_item(training_item)
    normalized_manifest = _normalize_manifest_context(manifest_context, context)

    try:
        adaptation = adapt_frozen_capture_cycle(context, stage_payloads)
    except (CaptureCycleContextError, TypeError, ValueError) as exc:
        return CaptureExecutionResult(
            status=CAPTURE_EXECUTION_BLOCKED,
            issues=(
                CaptureExecutionIssue(
                    code="CAPTURE_CONTEXT_REJECTED",
                    path="stage_payloads",
                    detail=str(exc),
                ),
            ),
        )
    if not adaptation.ready or adaptation.built is None:
        return CaptureExecutionResult(
            status=CAPTURE_EXECUTION_BLOCKED,
            issues=tuple(
                CaptureExecutionIssue(item.code, item.path, item.detail)
                for item in adaptation.issues
            ),
        )

    bundle = adaptation.built.bundle
    try:
        receipt = store.log_capture_group(bundle)
        restored = store.load_capture_group(bundle.truth_group_id)
        _verify_restored_bundle(bundle, restored)
        routed = route_bundle(
            restored,
            normalized_item,
            DatasetRole.TRAIN,
            manifest_context=normalized_manifest,
            acquisition_profile=context.profile,
        )
        routed.assert_integrity()
        if (
            len(routed.accepted) != 3
            or routed.rejected
            or routed.admission_artifact is None
            or routed.dataset_manifest is None
        ):
            raise CaptureExecutionError(
                "DataRouter 未形成三帧 Artifact + Manifest v2 原子准入",
                storage_committed=True,
            )
        status = store.status()
    except CaptureExecutionError:
        raise
    except Exception as exc:
        raise CaptureExecutionError(
            f"采集事务已落盘但准入闭环失败: {exc}", storage_committed=True
        ) from exc

    return CaptureExecutionResult(
        status=CAPTURE_EXECUTION_READY,
        issues=(),
        bundle=restored,
        storage_receipt=receipt,
        route_result=routed,
        store_status=status,
    )


__all__ = [
    "CAPTURE_EXECUTION_BLOCKED",
    "CAPTURE_EXECUTION_READY",
    "CAPTURE_EXECUTION_SCHEMA_VERSION",
    "CaptureExecutionError",
    "CaptureExecutionIssue",
    "CaptureExecutionResult",
    "execute_frozen_capture_cycle",
]
