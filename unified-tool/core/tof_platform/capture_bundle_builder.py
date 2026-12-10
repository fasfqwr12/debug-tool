"""把显式 S0/S1/S2 采集事实构造成正式 FrameBundle。

本模块位于滑台或导入适配器与 CaptureTransactionStore 之间。它只负责契约
组装和一致性校验，不连接设备、不移动滑台，也不从波形或旧数据库行号猜测
频率、累加、StageConfig、真值、反射率或版本链。
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping, Sequence

from .capture_transaction_store import (
    CaptureTransactionReceipt,
    CaptureTransactionStore,
)
from .data_admission import AdmissionPurpose, AdmissionReport, admit_bundle
from .frame_contract import (
    FRAME_SCHEMA_VERSION,
    BundleStatus,
    DatasetRole,
    FrameBundleRecord,
    FrameEnvelopeRecord,
    MetadataPrefixLayout,
    SlotStatus,
    SourceKind,
    StageId,
    StageSlot,
    VersionChain,
    WaveformSemantics,
)
from .profile_contract import ProductMode, ProfileContent


class CaptureBundleBuildError(ValueError):
    """显式采集事实不能安全组成正式三段事务。"""


@dataclass(frozen=True)
class CaptureGroupFacts:
    """三段共用且必须在采集计划开始前冻结的身份。"""

    experiment_id: str
    recipe_id: str
    truth_group_id: str
    repeat_id: str
    dataset_role: DatasetRole
    hardware_param_set_id: str
    profile_hash: str


@dataclass(frozen=True)
class StageCaptureFacts:
    """一次强制分段采集的完整现场；所有物理字段均由调用方声明。"""

    stage_id: StageId
    capture_id: str
    capture_sequence: int
    source_kind: SourceKind
    version: VersionChain
    stage_config_hash: str
    profile_version: int
    forced_stage: bool
    range_mode: str
    target_mode: str
    environment_mode: str
    waveform_semantics: WaveformSemantics
    metadata_prefix_layout: MetadataPrefixLayout
    actual_accumulation: int
    actual_frequency_hz: int | None
    actual_frequency_control_code: int | None
    wave_u16: tuple[int, ...]
    wave_crc32: int
    acquisition_complete: bool
    truth_mm: int | None
    reflectance_percent: float | None
    temperature_millic: int | None
    labels: Mapping[str, str]
    # 实际反馈与坐标事实可缺失，以便旧数据显式保留 unknown；正式 DLL 编组会失败关闭。
    actual_ld_feedback_mv: int | None = None
    actual_apd_feedback_mv: int | None = None
    actual_window_bins: int | None = None
    actual_coordinate_offset_q16: int | None = None
    actual_delay_q16: int | None = None
    acquisition_flags: int | None = None

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "stage_id", StageId(self.stage_id))
            object.__setattr__(self, "source_kind", SourceKind(self.source_kind))
            object.__setattr__(
                self,
                "waveform_semantics",
                WaveformSemantics(self.waveform_semantics),
            )
            object.__setattr__(
                self,
                "metadata_prefix_layout",
                MetadataPrefixLayout(self.metadata_prefix_layout),
            )
        except (TypeError, ValueError) as exc:
            raise CaptureBundleBuildError(f"非法阶段采集枚举：{exc}") from exc
        if not isinstance(self.version, VersionChain):
            raise CaptureBundleBuildError("version 必须是完整 VersionChain")
        object.__setattr__(self, "wave_u16", tuple(self.wave_u16))
        object.__setattr__(self, "labels", MappingProxyType(dict(self.labels)))


@dataclass(frozen=True)
class BuiltCaptureTransaction:
    """构建结果同时保留正式 Bundle 与权威准入报告。"""

    bundle: FrameBundleRecord
    admission_report: AdmissionReport


@dataclass(frozen=True)
class StoredCaptureTransaction:
    """构建并原子保存后的结果，不含设备写入或发布语义。"""

    bundle: FrameBundleRecord
    admission_report: AdmissionReport
    storage_receipt: CaptureTransactionReceipt


def _purpose_for_role(role: DatasetRole) -> AdmissionPurpose:
    return {
        DatasetRole.TRAIN: AdmissionPurpose.TRAIN,
        DatasetRole.VALIDATE: AdmissionPurpose.VALIDATE,
        DatasetRole.FINAL_TEST: AdmissionPurpose.FINAL_TEST,
        DatasetRole.DIAGNOSTIC: AdmissionPurpose.DIAGNOSTIC,
        DatasetRole.SYNTHETIC: AdmissionPurpose.SYNTHETIC_CONTROL,
    }[role]


def _wave_crc32_u16be(samples: Sequence[int]) -> int:
    """CRC 字节序与现有数据准入门保持一致。"""

    raw = bytearray()
    for value in samples:
        if not isinstance(value, int) or isinstance(value, bool):
            raise CaptureBundleBuildError("wave_u16 只能包含整数 U16")
        if not 0 <= value <= 0xFFFF:
            raise CaptureBundleBuildError("wave_u16 数值超出 U16")
        raw.extend(value.to_bytes(2, "big", signed=False))
    return zlib.crc32(raw) & 0xFFFFFFFF


def _require_text(name: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CaptureBundleBuildError(f"{name} 不能为空")
    return value.strip()


def _validate_group(
    facts: CaptureGroupFacts,
    profile: ProfileContent,
) -> DatasetRole:
    if not isinstance(facts, CaptureGroupFacts):
        raise CaptureBundleBuildError("group 必须是 CaptureGroupFacts")
    if not isinstance(profile, ProfileContent):
        raise CaptureBundleBuildError("profile 必须是权威 ProfileContent")
    profile.assert_integrity()
    for name in ("experiment_id", "recipe_id", "truth_group_id", "repeat_id"):
        _require_text(name, getattr(facts, name))
    try:
        role = DatasetRole(facts.dataset_role)
    except (TypeError, ValueError) as exc:
        raise CaptureBundleBuildError("dataset_role 非法") from exc
    if facts.profile_hash.upper() != profile.content_sha256:
        raise CaptureBundleBuildError(
            "采集声明的 profile_hash 与权威 Profile 不一致"
        )
    return role


def _validate_cross_stage(stages: tuple[StageCaptureFacts, ...]) -> None:
    """三段必须来自同一现场，禁止跨版本、模式、真值或来源借帧。"""

    first = stages[0]
    if any(stage.version != first.version for stage in stages[1:]):
        raise CaptureBundleBuildError("S0/S1/S2 VersionChain 不一致")
    if any(stage.source_kind is not first.source_kind for stage in stages[1:]):
        raise CaptureBundleBuildError("S0/S1/S2 source_kind 不一致")
    for name in (
        "range_mode",
        "target_mode",
        "environment_mode",
        "truth_mm",
        "reflectance_percent",
        "temperature_millic",
    ):
        expected = getattr(first, name)
        if any(getattr(stage, name) != expected for stage in stages[1:]):
            raise CaptureBundleBuildError(f"S0/S1/S2 {name} 不一致")
    if len({stage.capture_id for stage in stages}) != 3:
        raise CaptureBundleBuildError("三段 capture_id 必须逐帧唯一")
    if len({stage.capture_sequence for stage in stages}) != 3:
        raise CaptureBundleBuildError("三段 capture_sequence 必须逐帧唯一")


def build_capture_bundle(
    group: CaptureGroupFacts,
    stage_facts: Sequence[StageCaptureFacts],
    profile: ProfileContent,
) -> BuiltCaptureTransaction:
    """用权威 Profile 的 StageConfig 组装并准入完整强制三段事务。"""

    role = _validate_group(group, profile)
    stages = tuple(stage_facts)
    if len(stages) != 3 or any(
        not isinstance(stage, StageCaptureFacts) for stage in stages
    ):
        raise CaptureBundleBuildError("必须提供三个 StageCaptureFacts")
    if tuple(stage.stage_id for stage in stages) != tuple(StageId):
        raise CaptureBundleBuildError("阶段必须严格按 S0、S1、S2 提供")
    _validate_cross_stage(stages)

    slots: list[StageSlot] = []
    for stage, profile_stage in zip(stages, profile.stage_configs, strict=True):
        config = profile_stage.stage_config
        if stage.stage_config_hash.upper() != config.stage_config_hash:
            raise CaptureBundleBuildError(
                f"S{int(stage.stage_id)} StageConfig hash 与权威 Profile 不一致"
            )
        if stage.profile_version != config.profile_version:
            raise CaptureBundleBuildError(
                f"S{int(stage.stage_id)} profile_version 与权威 Profile 不一致"
            )
        if not stage.forced_stage:
            raise CaptureBundleBuildError("三段必须都是强制分段采集")
        if not stage.acquisition_complete:
            raise CaptureBundleBuildError(
                f"S{int(stage.stage_id)} 采集不完整，整组不得提交"
            )
        if stage.waveform_semantics is WaveformSemantics.UNKNOWN:
            raise CaptureBundleBuildError("波形语义 UNKNOWN 不得进入正式事务")
        if stage.metadata_prefix_layout is MetadataPrefixLayout.UNKNOWN:
            raise CaptureBundleBuildError("波形前缀布局 UNKNOWN 不得进入正式事务")
        if len(stage.wave_u16) != config.wave_sample_count:
            raise CaptureBundleBuildError(
                f"S{int(stage.stage_id)} 波形点数与权威 StageConfig 不一致"
            )
        if _wave_crc32_u16be(stage.wave_u16) != stage.wave_crc32:
            raise CaptureBundleBuildError(
                f"S{int(stage.stage_id)} 波形 CRC32 不匹配"
            )
        # 调频产品可以由Hz轴或FPGA控制码轴工作；两轴均缺失才是不完整。
        # 具体使用哪一轴仍由公共C的STAGE_FEATURES.frequency_axis严格复验。
        if (
            profile.product_mode == ProductMode.FREQUENCY_TUNED
            and stage.actual_frequency_hz is None
            and stage.actual_frequency_control_code is None
        ):
            raise CaptureBundleBuildError(
                f"调频产品 S{int(stage.stage_id)} 必须提供实际Hz或频率控制码"
            )
        frame = FrameEnvelopeRecord(
            schema_version=FRAME_SCHEMA_VERSION,
            experiment_id=group.experiment_id,
            recipe_id=group.recipe_id,
            truth_group_id=group.truth_group_id,
            capture_id=stage.capture_id,
            capture_sequence=stage.capture_sequence,
            repeat_id=group.repeat_id,
            dataset_role=role,
            source_kind=stage.source_kind,
            hardware_param_set_id=group.hardware_param_set_id,
            profile_hash=profile.content_sha256,
            version=stage.version,
            stage_config=config,
            forced_stage=stage.forced_stage,
            range_mode=stage.range_mode,
            target_mode=stage.target_mode,
            environment_mode=stage.environment_mode,
            waveform_semantics=stage.waveform_semantics,
            metadata_prefix_layout=stage.metadata_prefix_layout,
            actual_accumulation=stage.actual_accumulation,
            actual_frequency_hz=stage.actual_frequency_hz,
            actual_frequency_control_code=stage.actual_frequency_control_code,
            wave_u16=stage.wave_u16,
            wave_crc32=stage.wave_crc32,
            acquisition_complete=stage.acquisition_complete,
            truth_mm=stage.truth_mm,
            reflectance_percent=stage.reflectance_percent,
            temperature_millic=stage.temperature_millic,
            labels=stage.labels,
            actual_ld_feedback_mv=stage.actual_ld_feedback_mv,
            actual_apd_feedback_mv=stage.actual_apd_feedback_mv,
            actual_window_bins=stage.actual_window_bins,
            actual_coordinate_offset_q16=stage.actual_coordinate_offset_q16,
            actual_delay_q16=stage.actual_delay_q16,
            acquisition_flags=stage.acquisition_flags,
        )
        slots.append(StageSlot(stage.stage_id, SlotStatus.CAPTURED, frame))

    bundle = FrameBundleRecord(
        schema_version=FRAME_SCHEMA_VERSION,
        experiment_id=group.experiment_id,
        truth_group_id=group.truth_group_id,
        repeat_id=group.repeat_id,
        dataset_role=role,
        hardware_param_set_id=group.hardware_param_set_id,
        profile_hash=profile.content_sha256,
        bundle_status=BundleStatus.COMMITTED,
        slots=tuple(slots),
    )
    report = admit_bundle(bundle, _purpose_for_role(role))
    if not report.accepted:
        raise CaptureBundleBuildError(
            "正式数据准入拒绝：" + (",".join(report.reason_codes) or "UNKNOWN")
        )
    return BuiltCaptureTransaction(bundle=bundle, admission_report=report)


def build_and_store_capture_group(
    group: CaptureGroupFacts,
    stage_facts: Sequence[StageCaptureFacts],
    profile: ProfileContent,
    store: CaptureTransactionStore,
) -> StoredCaptureTransaction:
    """构建后调用唯一原子入口；函数不提供设备或生产库默认路径。"""

    if not isinstance(store, CaptureTransactionStore):
        raise CaptureBundleBuildError("store 必须是 CaptureTransactionStore")
    built = build_capture_bundle(group, stage_facts, profile)
    receipt = store.log_capture_group(built.bundle)
    return StoredCaptureTransaction(
        bundle=built.bundle,
        admission_report=built.admission_report,
        storage_receipt=receipt,
    )


__all__ = [
    "BuiltCaptureTransaction",
    "CaptureBundleBuildError",
    "CaptureGroupFacts",
    "StageCaptureFacts",
    "StoredCaptureTransaction",
    "build_and_store_capture_group",
    "build_capture_bundle",
]
