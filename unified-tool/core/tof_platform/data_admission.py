"""统一 ToF FrameBundle 的确定性数据准入与分级。"""

from __future__ import annotations

import zlib
from dataclasses import dataclass
from enum import Enum
from math import isfinite
from types import MappingProxyType
from typing import Mapping

from .frame_contract import (
    BundleStatus,
    DatasetRole,
    FrameBundleRecord,
    FrameEnvelopeRecord,
    MetadataPrefixLayout,
    SlotStatus,
    SourceKind,
    StageId,
    WaveformSemantics,
)


class AdmissionPurpose(str, Enum):
    """用途决定所需阶段和身份强度，不改变原始事实。"""

    FULL_SESSION_REPLAY = "FULL_SESSION_REPLAY"
    TRAIN = "TRAIN"
    VALIDATE = "VALIDATE"
    FINAL_TEST = "FINAL_TEST"
    DIAGNOSTIC = "DIAGNOSTIC"
    SYNTHETIC_CONTROL = "SYNTHETIC_CONTROL"
    NEAR_FIELD_SPECIAL = "NEAR_FIELD_SPECIAL"


class DataGrade(str, Enum):
    """等级针对当前用途，不是数据的永久全局属性。"""

    REJECTED = "REJECTED"
    H0 = "H0"
    H1 = "H1"
    T1 = "T1"
    V1 = "V1"
    F1 = "F1"
    SYNTHETIC = "SYNTHETIC"


class AdmissionReason(str, Enum):
    SCHEMA_MISMATCH = "SCHEMA_MISMATCH"
    IDENTITY_MISSING = "IDENTITY_MISSING"
    BUNDLE_NOT_COMMITTED = "BUNDLE_NOT_COMMITTED"
    STAGE_MISSING = "STAGE_MISSING"
    STAGE_NOT_CAPTURED = "STAGE_NOT_CAPTURED"
    EXPECTED_BLOCKED = "EXPECTED_BLOCKED"
    GROUP_MISMATCH = "GROUP_MISMATCH"
    REPEAT_MISMATCH = "REPEAT_MISMATCH"
    EXPERIMENT_MISMATCH = "EXPERIMENT_MISMATCH"
    DATASET_ROLE_MISMATCH = "DATASET_ROLE_MISMATCH"
    HARDWARE_SET_MISMATCH = "HARDWARE_SET_MISMATCH"
    PROFILE_MISMATCH = "PROFILE_MISMATCH"
    PROFILE_VERSION_MISSING = "PROFILE_VERSION_MISSING"
    PROFILE_VERSION_INVALID = "PROFILE_VERSION_INVALID"
    PROFILE_VERSION_MISMATCH = "PROFILE_VERSION_MISMATCH"
    CONFIG_MISMATCH = "CONFIG_MISMATCH"
    DEVICE_MISMATCH = "DEVICE_MISMATCH"
    VERSION_MISMATCH = "VERSION_MISMATCH"
    BUILD_MISMATCH = "BUILD_MISMATCH"
    CAPTURE_INCOMPLETE = "CAPTURE_INCOMPLETE"
    WAVEFORM_MISSING = "WAVEFORM_MISSING"
    WAVE_CRC_MISMATCH = "WAVE_CRC_MISMATCH"
    WAVE_SEMANTICS_UNKNOWN = "WAVE_SEMANTICS_UNKNOWN"
    METADATA_LAYOUT_UNKNOWN = "METADATA_LAYOUT_UNKNOWN"
    COORDINATES_MISSING = "COORDINATES_MISSING"
    CAPTURE_ID_MISMATCH = "CAPTURE_ID_MISMATCH"
    CAPTURE_SEQUENCE_MISSING = "CAPTURE_SEQUENCE_MISSING"
    CAPTURE_SEQUENCE_INVALID = "CAPTURE_SEQUENCE_INVALID"
    CAPTURE_SEQUENCE_DUPLICATE = "CAPTURE_SEQUENCE_DUPLICATE"
    TRUTH_MM_MISMATCH = "TRUTH_MM_MISMATCH"
    REFLECTANCE_MISMATCH = "REFLECTANCE_MISMATCH"
    TRAIN_VALIDATE_LEAKAGE = "TRAIN_VALIDATE_LEAKAGE"
    SYNTHETIC_PERFORMANCE_FORBIDDEN = "SYNTHETIC_PERFORMANCE_FORBIDDEN"


@dataclass(frozen=True)
class AdmissionIssue:
    """逐字段问题保留阶段和字段路径，供页面解释与补采路由。"""

    reason: AdmissionReason
    path: str
    detail: str


@dataclass(frozen=True)
class AdmissionReport:
    """accepted 为真才允许回放；等级不能由调用方手工提升。"""

    accepted: bool
    grade: DataGrade
    purpose: AdmissionPurpose
    issues: tuple[AdmissionIssue, ...]
    identity: Mapping[str, object]
    evidence_scope: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "issues", tuple(self.issues))
        object.__setattr__(self, "identity", MappingProxyType(dict(self.identity)))

    @property
    def reason_codes(self) -> tuple[str, ...]:
        return tuple(issue.reason.value for issue in self.issues)


def _issue(issues: list[AdmissionIssue], reason: AdmissionReason, path: str, detail: str) -> None:
    issues.append(AdmissionIssue(reason=reason, path=path, detail=detail))


def _required_stages(purpose: AdmissionPurpose) -> tuple[StageId, ...]:
    if purpose is AdmissionPurpose.NEAR_FIELD_SPECIAL:
        return ()
    return (StageId.S0, StageId.S1, StageId.S2)


def _expected_role(purpose: AdmissionPurpose) -> DatasetRole | None:
    return {
        AdmissionPurpose.TRAIN: DatasetRole.TRAIN,
        AdmissionPurpose.VALIDATE: DatasetRole.VALIDATE,
        AdmissionPurpose.FINAL_TEST: DatasetRole.FINAL_TEST,
        AdmissionPurpose.SYNTHETIC_CONTROL: DatasetRole.SYNTHETIC,
    }.get(purpose)


def _check_frame_crc(frame: FrameEnvelopeRecord) -> bool:
    raw = bytearray()
    for value in frame.wave_u16:
        raw.extend(value.to_bytes(2, "big", signed=False))
    return (zlib.crc32(raw) & 0xFFFFFFFF) == frame.wave_crc32


def _same_version(left: FrameEnvelopeRecord, right: FrameEnvelopeRecord) -> bool:
    return left.version == right.version


def _requires_coordinate_evidence(purpose: AdmissionPurpose) -> bool:
    return purpose in (
        AdmissionPurpose.TRAIN,
        AdmissionPurpose.VALIDATE,
        AdmissionPurpose.FINAL_TEST,
    )


def _version_identity(frame: FrameEnvelopeRecord | None) -> str:
    if frame is None:
        return ""
    version = frame.version
    return "|".join(
        (
            version.device_model,
            version.mcu_uid,
            version.hardware_version,
            version.mcu_firmware_version,
            version.fpga_version,
            version.protocol_version,
            version.host_version,
            version.public_c_version,
            version.build_hash,
        )
    )


def _profile_version(frame: FrameEnvelopeRecord) -> object:
    return getattr(frame.stage_config, "profile_version", None)


def _valid_profile_version(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def admit_bundle(bundle: FrameBundleRecord, purpose: AdmissionPurpose) -> AdmissionReport:
    """按固定门序校验；绝不填默认值、借帧或提升历史数据等级。"""

    purpose = AdmissionPurpose(purpose)
    issues: list[AdmissionIssue] = []
    captured_frames = tuple(
        slot.frame
        for slot in bundle.slots
        if slot.status is SlotStatus.CAPTURED and slot.frame is not None
    )
    identity: dict[str, object] = {
        "experiment_id": bundle.experiment_id,
        "truth_group_id": bundle.truth_group_id,
        "capture_ids": ",".join(frame.capture_id for frame in captured_frames),
        "capture_sequence": MappingProxyType({}),
        "repeat_id": bundle.repeat_id,
        "hardware_param_set_id": bundle.hardware_param_set_id,
        "profile_hash": bundle.profile_hash,
        "profile_version": "",
        "version": _version_identity(captured_frames[0] if captured_frames else None),
    }

    if bundle.bundle_status is not BundleStatus.COMMITTED:
        _issue(issues, AdmissionReason.BUNDLE_NOT_COMMITTED, "bundle_status", bundle.bundle_status.value)

    expected_role = _expected_role(purpose)
    if expected_role is not None and bundle.dataset_role is not expected_role:
        _issue(issues, AdmissionReason.DATASET_ROLE_MISMATCH, "dataset_role", f"需要 {expected_role.value}")
        if {bundle.dataset_role, expected_role} & {DatasetRole.TRAIN, DatasetRole.VALIDATE, DatasetRole.FINAL_TEST}:
            _issue(issues, AdmissionReason.TRAIN_VALIDATE_LEAKAGE, "dataset_role", "训练、独立验证和最终测试不得互借")

    slots = bundle.slot_map()
    required = _required_stages(purpose)
    for stage in required:
        slot = slots.get(stage)
        if slot is None:
            _issue(issues, AdmissionReason.STAGE_MISSING, f"slots.S{int(stage)}", "缺少显式阶段槽位")
        elif slot.status is SlotStatus.EXPECTED_BLOCKED:
            _issue(issues, AdmissionReason.EXPECTED_BLOCKED, f"slots.S{int(stage)}", slot.reason or "保护阻止")
        elif slot.status is not SlotStatus.CAPTURED:
            _issue(issues, AdmissionReason.STAGE_NOT_CAPTURED, f"slots.S{int(stage)}", slot.status.value)

    frames = list(captured_frames)
    first = frames[0] if frames else None
    required_stage_frames = [
        (stage, slots[stage].frame)
        for stage in required
        if stage in slots
        and slots[stage].status is SlotStatus.CAPTURED
        and slots[stage].frame is not None
    ]
    required_frames = [frame for _, frame in required_stage_frames]
    capture_ids = [frame.capture_id for frame in required_frames]
    if any(not capture_id.strip() for capture_id in capture_ids):
        _issue(issues, AdmissionReason.IDENTITY_MISSING, "capture_ids", "三段采集身份不能为空")
    if len(capture_ids) != len(set(capture_ids)):
        _issue(issues, AdmissionReason.CAPTURE_ID_MISMATCH, "capture_ids", "三段 capture_id 必须互异")

    capture_sequences: list[tuple[StageId, int]] = []
    for stage, frame in required_stage_frames:
        value = getattr(frame, "capture_sequence", None)
        path = f"slots.S{int(stage)}.capture_sequence"
        if value is None:
            _issue(issues, AdmissionReason.CAPTURE_SEQUENCE_MISSING, path, "所需帧必须携带真实采集序号")
        elif (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not 1 <= value <= 0xFFFFFFFF
        ):
            _issue(issues, AdmissionReason.CAPTURE_SEQUENCE_INVALID, path, "采集序号必须位于 1..U32_MAX")
        else:
            capture_sequences.append((stage, value))
    sequence_values = [value for _, value in capture_sequences]
    if len(sequence_values) != len(set(sequence_values)):
        _issue(issues, AdmissionReason.CAPTURE_SEQUENCE_DUPLICATE, "capture_sequence", "所需帧 capture_sequence 必须逐帧唯一")
    identity["capture_sequence"] = MappingProxyType(
        {int(stage): (value,) for stage, value in capture_sequences}
    )

    for slot in bundle.slots:
        frame = slot.frame
        if frame is None:
            continue
        path = f"slots.S{int(slot.stage_id)}"
        if not frame.acquisition_complete:
            _issue(issues, AdmissionReason.CAPTURE_INCOMPLETE, f"{path}.acquisition_complete", "半帧或取消帧")
        if frame.experiment_id != bundle.experiment_id:
            _issue(issues, AdmissionReason.EXPERIMENT_MISMATCH, f"{path}.experiment_id", "组内试验身份不一致")
        if frame.truth_group_id != bundle.truth_group_id:
            _issue(issues, AdmissionReason.GROUP_MISMATCH, f"{path}.truth_group_id", "禁止跨真值组借帧")
        if frame.repeat_id != bundle.repeat_id:
            _issue(issues, AdmissionReason.REPEAT_MISMATCH, f"{path}.repeat_id", "禁止跨重复号借帧")
        if frame.dataset_role is not bundle.dataset_role:
            _issue(issues, AdmissionReason.DATASET_ROLE_MISMATCH, f"{path}.dataset_role", "组内用途不一致")
        if frame.hardware_param_set_id != bundle.hardware_param_set_id:
            _issue(issues, AdmissionReason.HARDWARE_SET_MISMATCH, f"{path}.hardware_param_set_id", "硬件工作点不一致")
        if frame.profile_hash != bundle.profile_hash:
            _issue(issues, AdmissionReason.PROFILE_MISMATCH, f"{path}.profile_hash", "Profile 身份不一致")
        profile_version = _profile_version(frame)
        if profile_version is None:
            _issue(issues, AdmissionReason.PROFILE_VERSION_MISSING, f"{path}.stage_config.profile_version", "阶段配置必须带非零 Profile 版本")
        elif not _valid_profile_version(profile_version):
            _issue(issues, AdmissionReason.PROFILE_VERSION_INVALID, f"{path}.stage_config.profile_version", "Profile 版本必须是大于零的整数")
        elif not identity["profile_version"]:
            identity["profile_version"] = str(profile_version)
        elif identity["profile_version"] != str(profile_version):
            _issue(issues, AdmissionReason.PROFILE_VERSION_MISMATCH, f"{path}.stage_config.profile_version", "三段 Profile 版本必须一致")
        if _requires_coordinate_evidence(purpose):
            if frame.truth_mm is None or not isinstance(frame.truth_mm, int) or frame.truth_mm < 0:
                _issue(issues, AdmissionReason.COORDINATES_MISSING, f"{path}.truth_mm", "训练、验证和最终测试必须有有效距离真值")
            if (
                frame.reflectance_percent is None
                or not isinstance(frame.reflectance_percent, (int, float))
                or not isfinite(float(frame.reflectance_percent))
                or not 0.0 <= float(frame.reflectance_percent) <= 100.0
            ):
                _issue(issues, AdmissionReason.COORDINATES_MISSING, f"{path}.reflectance_percent", "训练、验证和最终测试必须有 0..100% 反射率真值")
        if frame.waveform_semantics is WaveformSemantics.UNKNOWN:
            _issue(issues, AdmissionReason.WAVE_SEMANTICS_UNKNOWN, f"{path}.waveform_semantics", "禁止按数值猜尺度")
        if frame.metadata_prefix_layout is MetadataPrefixLayout.UNKNOWN:
            _issue(issues, AdmissionReason.METADATA_LAYOUT_UNKNOWN, f"{path}.metadata_prefix_layout", "禁止启发式剥离前缀")
        if not _check_frame_crc(frame):
            _issue(issues, AdmissionReason.WAVE_CRC_MISMATCH, f"{path}.wave_crc32", "波形内容 CRC 不匹配")
        if first is not None:
            if not _same_version(first, frame):
                _issue(issues, AdmissionReason.VERSION_MISMATCH, f"{path}.version", "完整版本链必须一致")
            if first.version.build_hash != frame.version.build_hash:
                _issue(issues, AdmissionReason.BUILD_MISMATCH, f"{path}.version.build_hash", "构建身份必须一致")
            if first.version.mcu_uid != frame.version.mcu_uid:
                _issue(issues, AdmissionReason.DEVICE_MISMATCH, f"{path}.version.mcu_uid", "设备必须一致")

    if _requires_coordinate_evidence(purpose) and required_stage_frames:
        reference_stage, reference = required_stage_frames[0]
        reference_truth_valid = (
            reference.truth_mm is not None
            and isinstance(reference.truth_mm, int)
            and reference.truth_mm >= 0
        )
        reference_reflectance_valid = (
            reference.reflectance_percent is not None
            and isinstance(reference.reflectance_percent, (int, float))
            and isfinite(float(reference.reflectance_percent))
            and 0.0 <= float(reference.reflectance_percent) <= 100.0
        )
        for stage, frame in required_stage_frames[1:]:
            truth_valid = (
                frame.truth_mm is not None
                and isinstance(frame.truth_mm, int)
                and frame.truth_mm >= 0
            )
            if reference_truth_valid and truth_valid and frame.truth_mm != reference.truth_mm:
                _issue(
                    issues,
                    AdmissionReason.TRUTH_MM_MISMATCH,
                    f"slots.S{int(stage)}.truth_mm",
                    f"S{int(reference_stage)}={reference.truth_mm}, S{int(stage)}={frame.truth_mm}",
                )
            reflectance_valid = (
                frame.reflectance_percent is not None
                and isinstance(frame.reflectance_percent, (int, float))
                and isfinite(float(frame.reflectance_percent))
                and 0.0 <= float(frame.reflectance_percent) <= 100.0
            )
            if (
                reference_reflectance_valid
                and reflectance_valid
                and frame.reflectance_percent != reference.reflectance_percent
            ):
                _issue(
                    issues,
                    AdmissionReason.REFLECTANCE_MISMATCH,
                    f"slots.S{int(stage)}.reflectance_percent",
                    f"S{int(reference_stage)}={reference.reflectance_percent}, S{int(stage)}={frame.reflectance_percent}",
                )

    synthetic = bundle.dataset_role is DatasetRole.SYNTHETIC or any(
        frame.source_kind is SourceKind.SYNTHETIC for frame in frames
    )
    if synthetic and purpose not in (AdmissionPurpose.SYNTHETIC_CONTROL, AdmissionPurpose.DIAGNOSTIC, AdmissionPurpose.FULL_SESSION_REPLAY):
        _issue(issues, AdmissionReason.SYNTHETIC_PERFORMANCE_FORBIDDEN, "source_kind", "合成数据只能证明控制和接口")

    accepted = not issues
    if not accepted:
        grade = DataGrade.REJECTED
    elif synthetic:
        grade = DataGrade.SYNTHETIC
    elif purpose is AdmissionPurpose.TRAIN:
        grade = DataGrade.T1
    elif purpose is AdmissionPurpose.VALIDATE:
        grade = DataGrade.V1
    elif purpose is AdmissionPurpose.FINAL_TEST:
        grade = DataGrade.F1
    elif purpose is AdmissionPurpose.DIAGNOSTIC:
        grade = DataGrade.H1
    else:
        grade = DataGrade.H1

    return AdmissionReport(
        accepted=accepted,
        grade=grade,
        purpose=purpose,
        issues=tuple(issues),
        identity=identity,
        evidence_scope="CONTROL_AND_INTERFACE_ONLY" if synthetic else "ADMISSION_BOUND_REPLAY",
    )
