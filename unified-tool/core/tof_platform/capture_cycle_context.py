"""冻结一次滑台 S0/S1/S2 强制采集的宿主上下文。

本模块位于试验编排和真实采集提供者之间。它只记录上位机在发起采集前已经
知道且能够证明的事实，并把这些事实无损绑定到每段返回载荷；实际累加、实际
频率、波形和采集完成状态仍必须由采集端显式返回，禁止用 Profile 设定值冒充
现场观测值。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from .capture_bundle_builder import CaptureGroupFacts
from .frame_contract import (
    DatasetRole,
    MetadataPrefixLayout,
    StageId,
    VersionChain,
    WaveformSemantics,
)
from .profile_contract import ProfileContent
from .slipway_capture_adapter import (
    SlipwayAdaptationResult,
    adapt_slipway_stage_cycle,
)


class CaptureCycleContextError(ValueError):
    """采集前事实不完整，或采集返回值与冻结事实冲突。"""


def _text(name: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CaptureCycleContextError(f"{name} 不能为空")
    return value.strip()


def _hash_equal(left: object, right: object) -> bool:
    return isinstance(left, str) and isinstance(right, str) and left.upper() == right.upper()


@dataclass(frozen=True)
class CaptureStagePlan:
    """某一段在发起采集前冻结的请求身份；planned 字段不是现场实测值。"""

    stage_id: StageId
    capture_id: str
    capture_sequence: int
    stage_config_hash: str
    profile_version: int
    planned_accumulation: int
    planned_frequency_hz: int | None
    planned_frequency_control_code: int | None

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "stage_id", StageId(self.stage_id))
        except (TypeError, ValueError) as exc:
            raise CaptureCycleContextError("stage_id 非法") from exc
        object.__setattr__(self, "capture_id", _text("capture_id", self.capture_id))
        if isinstance(self.capture_sequence, bool) or not 1 <= self.capture_sequence <= 0xFFFFFFFF:
            raise CaptureCycleContextError("capture_sequence 必须位于 1..U32_MAX")
        if self.planned_accumulation <= 0:
            raise CaptureCycleContextError("planned_accumulation 必须大于零")


@dataclass(frozen=True)
class CaptureCycleContext:
    """同一真值、反射率和温度条件下的一次不可变三段采集事务。"""

    group: CaptureGroupFacts
    profile: ProfileContent
    version: VersionChain
    truth_mm: int
    reflectance_percent: float
    temperature_millic: int
    range_mode: str
    target_mode: str
    environment_mode: str
    waveform_semantics: WaveformSemantics
    metadata_prefix_layout: MetadataPrefixLayout
    stages: tuple[CaptureStagePlan, ...]
    labels: Mapping[str, str]

    def __post_init__(self) -> None:
        if not isinstance(self.group, CaptureGroupFacts):
            raise CaptureCycleContextError("group 必须是 CaptureGroupFacts")
        if not isinstance(self.profile, ProfileContent):
            raise CaptureCycleContextError("profile 必须是权威 ProfileContent")
        if not isinstance(self.version, VersionChain):
            raise CaptureCycleContextError("version 必须是完整 VersionChain")
        self.profile.assert_integrity()
        if not _hash_equal(self.group.profile_hash, self.profile.content_sha256):
            raise CaptureCycleContextError("group.profile_hash 与权威 Profile 不一致")
        try:
            DatasetRole(self.group.dataset_role)
            semantics = WaveformSemantics(self.waveform_semantics)
            layout = MetadataPrefixLayout(self.metadata_prefix_layout)
        except (TypeError, ValueError) as exc:
            raise CaptureCycleContextError(f"采集枚举非法：{exc}") from exc
        if semantics is WaveformSemantics.UNKNOWN:
            raise CaptureCycleContextError("waveform_semantics 不能为 UNKNOWN")
        if layout is MetadataPrefixLayout.UNKNOWN:
            raise CaptureCycleContextError("metadata_prefix_layout 不能为 UNKNOWN")
        object.__setattr__(self, "waveform_semantics", semantics)
        object.__setattr__(self, "metadata_prefix_layout", layout)
        if isinstance(self.truth_mm, bool) or not isinstance(self.truth_mm, int) or self.truth_mm < 0:
            raise CaptureCycleContextError("truth_mm 必须是非负整数")
        if (
            isinstance(self.reflectance_percent, bool)
            or not isinstance(self.reflectance_percent, (int, float))
            or not math.isfinite(float(self.reflectance_percent))
            or not 0.0 <= float(self.reflectance_percent) <= 100.0
        ):
            raise CaptureCycleContextError("reflectance_percent 必须位于 0..100")
        if isinstance(self.temperature_millic, bool) or not isinstance(self.temperature_millic, int):
            raise CaptureCycleContextError("temperature_millic 必须是整数")
        for name in ("range_mode", "target_mode", "environment_mode"):
            object.__setattr__(self, name, _text(name, getattr(self, name)))
        stages = tuple(self.stages)
        if tuple(item.stage_id for item in stages) != tuple(StageId):
            raise CaptureCycleContextError("stages 必须严格包含 S0、S1、S2")
        if len({item.capture_id for item in stages}) != 3:
            raise CaptureCycleContextError("三个 capture_id 必须唯一")
        if len({item.capture_sequence for item in stages}) != 3:
            raise CaptureCycleContextError("三个 capture_sequence 必须唯一")
        for item, stage_profile in zip(stages, self.profile.stage_configs, strict=True):
            config = stage_profile.stage_config
            if not _hash_equal(item.stage_config_hash, config.stage_config_hash):
                raise CaptureCycleContextError(f"{item.stage_id.name} StageConfig hash 不一致")
            if item.profile_version != config.profile_version:
                raise CaptureCycleContextError(f"{item.stage_id.name} profile_version 不一致")
            if item.planned_accumulation != config.accumulation_budget:
                raise CaptureCycleContextError(f"{item.stage_id.name} 计划累加与 Profile 不一致")
            if item.planned_frequency_hz != config.frequency_set_hz:
                raise CaptureCycleContextError(f"{item.stage_id.name} 计划频率与 Profile 不一致")
            if item.planned_frequency_control_code != config.frequency_set_control_code:
                raise CaptureCycleContextError(f"{item.stage_id.name} 计划频率控制码与 Profile 不一致")
        object.__setattr__(self, "stages", stages)
        if not isinstance(self.labels, Mapping):
            raise CaptureCycleContextError("labels 必须是键值对象")
        object.__setattr__(
            self,
            "labels",
            MappingProxyType({_text("label key", str(k)): str(v) for k, v in self.labels.items()}),
        )

    def stage_plan(self, stage_id: StageId | int) -> CaptureStagePlan:
        """按明确阶段取计划，不允许用数组越界或默认段掩盖调用错误。"""

        try:
            stage = StageId(stage_id)
        except (TypeError, ValueError) as exc:
            raise CaptureCycleContextError("stage_id 非法") from exc
        return self.stages[int(stage)]

    def request_metadata(self, stage_id: StageId | int) -> Mapping[str, object]:
        """供采集编排记录请求；planned 字段禁止改名为 actual。"""

        plan = self.stage_plan(stage_id)
        return MappingProxyType(
            {
                "experiment_id": self.group.experiment_id,
                "recipe_id": self.group.recipe_id,
                "truth_group_id": self.group.truth_group_id,
                "repeat_id": self.group.repeat_id,
                "dataset_role": DatasetRole(self.group.dataset_role).value,
                "hardware_param_set_id": self.group.hardware_param_set_id,
                "profile_hash": self.profile.content_sha256,
                "force_stage": int(plan.stage_id),
                "stage_cycle_index": int(plan.stage_id) + 1,
                "stage_cycle_count": 3,
                "protocol_cycle": "S0S1S2",
                "stage_config_hash": plan.stage_config_hash,
                "profile_version": plan.profile_version,
                "capture_id": plan.capture_id,
                "capture_sequence": plan.capture_sequence,
                "planned_accumulation": plan.planned_accumulation,
                "planned_frequency_hz": plan.planned_frequency_hz,
                "planned_frequency_control_code": plan.planned_frequency_control_code,
                "truth_mm": self.truth_mm,
                "reflectance_percent": float(self.reflectance_percent),
                "temperature_millic": self.temperature_millic,
                "range_mode": self.range_mode,
                "target_mode": self.target_mode,
                "environment_mode": self.environment_mode,
                "waveform_semantics": self.waveform_semantics.value,
                "metadata_prefix_layout": self.metadata_prefix_layout.value,
                "labels": dict(self.labels),
            }
        )


def freeze_capture_cycle(
    group: CaptureGroupFacts,
    profile: ProfileContent,
    version: VersionChain,
    *,
    truth_mm: int,
    reflectance_percent: float,
    temperature_millic: int,
    range_mode: str,
    target_mode: str,
    environment_mode: str,
    waveform_semantics: WaveformSemantics,
    metadata_prefix_layout: MetadataPrefixLayout,
    capture_id_prefix: str,
    capture_sequence_start: int,
    labels: Mapping[str, str] | None = None,
) -> CaptureCycleContext:
    """从权威 Profile 生成三段请求快照；不生成任何现场 actual 字段。"""

    prefix = _text("capture_id_prefix", capture_id_prefix)
    if isinstance(capture_sequence_start, bool) or not isinstance(capture_sequence_start, int):
        raise CaptureCycleContextError("capture_sequence_start 必须是整数")
    stages = []
    for stage_profile in profile.stage_configs:
        config = stage_profile.stage_config
        stage = config.stage_id
        stages.append(
            CaptureStagePlan(
                stage_id=stage,
                capture_id=f"{prefix}-{stage.name.lower()}",
                capture_sequence=capture_sequence_start + int(stage),
                stage_config_hash=config.stage_config_hash,
                profile_version=config.profile_version,
                planned_accumulation=config.accumulation_budget,
                planned_frequency_hz=config.frequency_set_hz,
                planned_frequency_control_code=config.frequency_set_control_code,
            )
        )
    return CaptureCycleContext(
        group=group,
        profile=profile,
        version=version,
        truth_mm=truth_mm,
        reflectance_percent=reflectance_percent,
        temperature_millic=temperature_millic,
        range_mode=range_mode,
        target_mode=target_mode,
        environment_mode=environment_mode,
        waveform_semantics=waveform_semantics,
        metadata_prefix_layout=metadata_prefix_layout,
        stages=tuple(stages),
        labels={} if labels is None else labels,
    )


def _same_frozen_value(key: str, left: object, right: object) -> bool:
    if key in {"hardware_param_set_id", "profile_hash", "stage_config_hash"}:
        return _hash_equal(left, right)
    return left == right


def bind_stage_payload(
    context: CaptureCycleContext,
    stage_id: StageId | int,
    raw_payload: Mapping[str, object],
) -> dict[str, object]:
    """把冻结事实绑定到一段返回载荷，冲突时立即失败且不修改原对象。"""

    if not isinstance(context, CaptureCycleContext):
        raise CaptureCycleContextError("context 类型错误")
    if not isinstance(raw_payload, Mapping):
        raise CaptureCycleContextError("raw_payload 必须是对象")
    stage = StageId(stage_id)
    wrapper = dict(raw_payload)
    nested = wrapper.get("result")
    if nested is not None:
        if not isinstance(nested, Mapping):
            raise CaptureCycleContextError("raw_payload.result 必须是对象")
        body = dict(nested)
    else:
        body = dict(raw_payload)
    frozen = dict(context.request_metadata(stage))
    frozen.pop("planned_accumulation")
    frozen.pop("planned_frequency_hz")
    frozen.pop("planned_frequency_control_code")
    frozen_labels = dict(frozen.pop("labels"))
    for key, value in frozen.items():
        if key in body and not _same_frozen_value(key, body[key], value):
            raise CaptureCycleContextError(
                f"{stage.name}.{key} 与采集前冻结事实冲突"
            )
        body[key] = value
    raw_labels = body.get("labels", {})
    if not isinstance(raw_labels, Mapping):
        raise CaptureCycleContextError(f"{stage.name}.labels 必须是键值对象")
    merged_labels = dict(frozen_labels)
    for key, value in raw_labels.items():
        key_text = str(key)
        value_text = str(value)
        if key_text in merged_labels and merged_labels[key_text] != value_text:
            raise CaptureCycleContextError(f"{stage.name}.labels.{key_text} 冲突")
        merged_labels[key_text] = value_text
    body["labels"] = merged_labels
    if nested is not None:
        wrapper["result"] = body
        return wrapper
    return body


def adapt_frozen_capture_cycle(
    context: CaptureCycleContext,
    stage_payloads: Mapping[StageId | int, Mapping[str, object]],
) -> SlipwayAdaptationResult:
    """按显式阶段键绑定三段结果，再交给唯一严格适配器。"""

    if not isinstance(stage_payloads, Mapping):
        raise CaptureCycleContextError("stage_payloads 必须是按阶段索引的对象")
    normalized: dict[StageId, Mapping[str, object]] = {}
    for key, value in stage_payloads.items():
        try:
            stage = StageId(key)
        except (TypeError, ValueError) as exc:
            raise CaptureCycleContextError(f"非法阶段键：{key}") from exc
        if stage in normalized:
            raise CaptureCycleContextError(f"阶段 {stage.name} 重复")
        normalized[stage] = value
    if set(normalized) != set(StageId):
        raise CaptureCycleContextError("必须显式提供 S0、S1、S2 三段载荷")
    bound = tuple(bind_stage_payload(context, stage, normalized[stage]) for stage in StageId)
    return adapt_slipway_stage_cycle(
        bound,
        context.group,
        context.profile,
        context.version,
    )


__all__ = [
    "CaptureCycleContext",
    "CaptureCycleContextError",
    "CaptureStagePlan",
    "adapt_frozen_capture_cycle",
    "bind_stage_payload",
    "freeze_capture_cycle",
]
