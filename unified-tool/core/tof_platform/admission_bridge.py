"""把内容寻址准入制品与 DatasetManifest schema v2 绑定成 Replay proof。

正式回放不再接受 ``AdmissionReport + FrameBundle`` 或调用方给出的裸哈希。
桥接层只接受完整 ``AdmissionArtifact`` 和 schema v2 的 ``DatasetManifest``，
复验两者自身内容身份、逐帧引用和准入角色后，才签发不可由普通构造器伪造的
``ReplayAdmission``。

这里的 v2 只表示 Replay proof 和 DatasetManifest 的格式 schema。
``DatasetManifest.manifest_version`` 是独立的业务修订号，只需满足 Manifest
契约中的正 U32 约束；桥接层不得把合法业务版本 1、3 等误判为旧 schema。
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Mapping

from .admission_artifact import (
    AdmissionArtifact,
    AdmissionArtifactError,
    _bundle_from_snapshot,
)
from .data_admission import AdmissionPurpose, AdmissionReport, DataGrade, admit_bundle
from .data_router import (
    DataRouterError,
    _content_sha256,
    admission_report_sha256,
)
from .dataset_manifest import (
    DATASET_MANIFEST_SCHEMA_VERSION,
    LEGACY_MANIFEST_V1_UNTRUSTED,
    DatasetManifest,
    DatasetManifestError,
)
from .frame_contract import DatasetRole, SourceKind, StageId
from .replay_service import (
    REPLAY_PROOF_SCHEMA_VERSION,
    ReplayAdmission,
    ReplayInputError,
    _ADMISSION_BRIDGE_ISSUER,
)


class AdmissionBridgeError(ReplayInputError):
    """Artifact、Manifest 与三段事务不能形成唯一 Replay proof。"""


REQUIRED_DATASET_MANIFEST_SCHEMA_VERSION = DATASET_MANIFEST_SCHEMA_VERSION
_STAGE_ORDER = (StageId.S0, StageId.S1, StageId.S2)
_CAPTURE_SEQUENCE_SEMANTICS = "FRAME_ENVELOPE_RECORDED_U32_BY_STAGE"
_EXPECTED_ROLE_BY_GRADE: Mapping[DataGrade, DatasetRole] = MappingProxyType(
    {
        DataGrade.H0: DatasetRole.DIAGNOSTIC,
        DataGrade.H1: DatasetRole.DIAGNOSTIC,
        DataGrade.T1: DatasetRole.TRAIN,
        DataGrade.V1: DatasetRole.VALIDATE,
        DataGrade.F1: DatasetRole.FINAL_TEST,
        DataGrade.SYNTHETIC: DatasetRole.SYNTHETIC,
    }
)
_EXPECTED_ROLE_BY_PURPOSE: Mapping[AdmissionPurpose, DatasetRole] = MappingProxyType(
    {
        AdmissionPurpose.TRAIN: DatasetRole.TRAIN,
        AdmissionPurpose.VALIDATE: DatasetRole.VALIDATE,
        AdmissionPurpose.FINAL_TEST: DatasetRole.FINAL_TEST,
        AdmissionPurpose.DIAGNOSTIC: DatasetRole.DIAGNOSTIC,
        AdmissionPurpose.SYNTHETIC_CONTROL: DatasetRole.SYNTHETIC,
    }
)
_PERFORMANCE_GRADES = frozenset((DataGrade.T1, DataGrade.V1, DataGrade.F1))


def _fail(code: str, detail: str) -> None:
    raise AdmissionBridgeError(f"{code}: {detail}")


def _ordered_artifact_frames(artifact: AdmissionArtifact) -> tuple[Any, ...]:
    """只接受完整且严格按 S0/S1/S2 排列的 Artifact 帧。"""

    frames = tuple(artifact.frames)
    try:
        stages = tuple(StageId(frame.stage_id) for frame in frames)
    except (AttributeError, TypeError, ValueError) as exc:
        raise AdmissionBridgeError(
            "ARTIFACT_STAGE_INVALID: Artifact 阶段不可解释"
        ) from exc
    if len(frames) != 3 or stages != _STAGE_ORDER:
        _fail(
            "ARTIFACT_STAGE_SET_INVALID",
            "正式回放 Artifact 必须且只能按 S0、S1、S2 保存三帧",
        )
    capture_ids = tuple(frame.capture_id for frame in frames)
    if any(not isinstance(value, str) or not value.strip() for value in capture_ids):
        _fail("CAPTURE_ID_INVALID", "Artifact 的 capture_id 均须为非空文本")
    if len(set(capture_ids)) != len(capture_ids):
        _fail("CAPTURE_ID_DUPLICATE", "Artifact 的三段 capture_id 必须互异")
    sequences = tuple(frame.capture_sequence for frame in frames)
    if any(
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= 0xFFFFFFFF
        for value in sequences
    ):
        _fail("CAPTURE_SEQUENCE_INVALID", "capture_sequence 必须位于 1..U32_MAX")
    if len(set(sequences)) != len(sequences):
        _fail("CAPTURE_SEQUENCE_DUPLICATE", "三段 capture_sequence 必须互异")
    return frames


def _artifact_session_id(frames: tuple[Any, ...]) -> str:
    """从已冻结帧标签提取唯一会话身份，禁止回放层临时生成。"""

    sessions = tuple(
        str(getattr(frame, "labels", {}).get("session_id", "")).strip()
        for frame in frames
    )
    if any(not value for value in sessions):
        _fail("SESSION_ID_MISSING", "正式回放三段帧均须携带非空 labels.session_id")
    if len(set(sessions)) != 1:
        _fail("SESSION_ID_MISMATCH", "正式回放三段帧必须属于同一个 session_id")
    return sessions[0]


def _artifact_identity(artifact: AdmissionArtifact) -> Mapping[str, Any]:
    return MappingProxyType(
        {
            "schema_version": int(artifact.schema_version),
            "canonical_sha256": artifact.canonical_sha256,
            "canonical_crc32": int(artifact.canonical_crc32),
            "canonical_size_bytes": int(artifact.canonical_size_bytes),
            "purpose": artifact.purpose.value,
            "grade": artifact.grade.value,
            "evidence_scope": artifact.evidence_scope,
            "experiment_id": artifact.experiment_id,
            "truth_group_id": artifact.truth_group_id,
            "repeat_id": artifact.repeat_id,
            "dataset_role": artifact.dataset_role.value,
            "profile_hash": artifact.profile_hash,
            "profile_version": int(artifact.profile_version),
            "capture_ids": tuple(artifact.capture_ids),
        }
    )


def _manifest_identity(manifest: DatasetManifest) -> Mapping[str, Any]:
    return MappingProxyType(
        {
            "schema_version": int(manifest.schema_version),
            "manifest_version": int(manifest.manifest_version),
            "manifest_id": manifest.manifest_id,
            "item_id": manifest.item_id,
            "recipe_version": manifest.recipe_version,
            "role": manifest.role.value,
            "canonical_sha256": manifest.canonical_sha256,
            "canonical_crc32": int(manifest.canonical_crc32),
            "canonical_size_bytes": int(manifest.canonical_size_bytes),
            "capture_ids": tuple(manifest.capture_ids),
            "truth_group_ids": tuple(manifest.truth_group_ids),
            "experiment_ids": tuple(manifest.experiment_ids),
        }
    )


def _verify_role_and_scope(
    artifact: AdmissionArtifact, manifest: DatasetManifest
) -> None:
    """等级、用途、源角色和证据范围只允许保持，不允许桥接时提升。"""

    expected_role = _EXPECTED_ROLE_BY_GRADE.get(artifact.grade)
    if expected_role is None:
        _fail("ADMISSION_GRADE_INVALID", f"不支持等级 {artifact.grade!r}")
    if artifact.dataset_role is not expected_role or manifest.role is not expected_role:
        _fail(
            "DATASET_ROLE_MISMATCH",
            "Artifact 等级、采集角色与 Manifest 角色不一致",
        )
    purpose_role = _EXPECTED_ROLE_BY_PURPOSE.get(artifact.purpose)
    if purpose_role is not None and purpose_role is not expected_role:
        _fail("PURPOSE_ROLE_MISMATCH", "准入用途不能映射到当前数据角色")

    synthetic = artifact.dataset_role is DatasetRole.SYNTHETIC or any(
        frame.source_kind is SourceKind.SYNTHETIC for frame in artifact.frames
    )
    if synthetic:
        if (
            artifact.grade is not DataGrade.SYNTHETIC
            or manifest.role is not DatasetRole.SYNTHETIC
            or artifact.evidence_scope != "CONTROL_AND_INTERFACE_ONLY"
        ):
            _fail(
                "SYNTHETIC_SCOPE_INVALID",
                "SYNTHETIC 只能标注 CONTROL_AND_INTERFACE_ONLY，不能映射 T1/V1/F1",
            )
    elif artifact.grade is DataGrade.SYNTHETIC:
        _fail("SYNTHETIC_IDENTITY_INVALID", "SYNTHETIC 等级必须绑定合成源")
    elif artifact.grade in _PERFORMANCE_GRADES and (
        artifact.evidence_scope != "ADMISSION_BOUND_REPLAY"
    ):
        _fail("EVIDENCE_SCOPE_INVALID", "产品数据的准入证据范围已失效")


def _verify_capture_references(
    artifact: AdmissionArtifact,
    manifest: DatasetManifest,
    frames: tuple[Any, ...],
) -> None:
    """逐帧绑定 Manifest 引用，拒绝只对上裸哈希或只对上 capture_id。"""

    references = tuple(manifest.captures)
    if len(references) != len(frames):
        _fail("MANIFEST_CAPTURE_SET_MISMATCH", "Manifest 必须恰好引用 Artifact 三帧")
    by_capture = {reference.capture_id: reference for reference in references}
    if len(by_capture) != len(references) or set(by_capture) != {
        frame.capture_id for frame in frames
    }:
        _fail("MANIFEST_CAPTURE_SET_MISMATCH", "Manifest capture 集合与 Artifact 不一致")

    try:
        snapshot_bundle = _bundle_from_snapshot(artifact)
        current_report = admit_bundle(snapshot_bundle, artifact.purpose)
        report_hash = admission_report_sha256(current_report)
        records = {
            slot.frame.capture_id: slot.frame
            for slot in snapshot_bundle.slots
            if slot.frame is not None
        }
    except (
        AdmissionArtifactError,
        DataRouterError,
        AttributeError,
        KeyError,
        TypeError,
        ValueError,
        OverflowError,
    ) as exc:
        raise AdmissionBridgeError(
            f"ARTIFACT_REPLAY_INVALID: 无法重建 Artifact 准入事实: {exc}"
        ) from exc

    for frame in frames:
        reference = by_capture[frame.capture_id]
        record = records.get(frame.capture_id)
        if record is None:
            _fail("ARTIFACT_CAPTURE_MISSING", f"缺少 {frame.capture_id} 的真实帧")
        try:
            source_hash = _content_sha256(record)
        except (DataRouterError, TypeError, ValueError) as exc:
            raise AdmissionBridgeError(
                f"ARTIFACT_CAPTURE_INVALID: {frame.capture_id} 无法形成内容身份"
            ) from exc
        if not reference.admitted or reference.reason_codes:
            _fail("MANIFEST_CAPTURE_REJECTED", f"{frame.capture_id} 未正式准入")
        if reference.admission_grade is not artifact.grade:
            _fail("MANIFEST_GRADE_MISMATCH", f"{frame.capture_id} 等级不一致")
        if reference.role is not manifest.role:
            _fail("MANIFEST_ROLE_MISMATCH", f"{frame.capture_id} 角色不一致")
        if (
            reference.truth_group_id != artifact.truth_group_id
            or reference.experiment_id != artifact.experiment_id
        ):
            _fail("MANIFEST_GROUP_MISMATCH", f"{frame.capture_id} 组身份不一致")
        if reference.source_sha256 != source_hash:
            _fail("MANIFEST_SOURCE_MISMATCH", f"{frame.capture_id} 内容引用不一致")
        if reference.stage_config_hash != frame.stage_config.stage_config_hash:
            _fail("MANIFEST_CONFIG_MISMATCH", f"{frame.capture_id} StageConfig 引用不一致")
        if reference.admission_report_sha256 != report_hash:
            _fail("MANIFEST_REPORT_MISMATCH", f"{frame.capture_id} 准入报告引用不一致")
        if (
            reference.admission_artifact_sha256 != artifact.canonical_sha256
            or reference.admission_artifact_crc32 != artifact.canonical_crc32
            or reference.admission_artifact_size_bytes
            != artifact.canonical_size_bytes
        ):
            _fail(
                "MANIFEST_ARTIFACT_MISMATCH",
                f"{frame.capture_id} 未绑定当前 AdmissionArtifact 完整身份",
            )


def _verify_components(
    artifact: object, manifest: object
) -> tuple[Mapping[str, Any], Mapping[str, Any], Mapping[str, Any]]:
    """完整复验两个真实对象，并返回可固化的三类身份。"""

    if type(artifact) is not AdmissionArtifact:
        _fail(
            "ADMISSION_ARTIFACT_REQUIRED",
            "必须提供完整 AdmissionArtifact；裸 SHA/映射/替代对象均不接受",
        )
    if (
        isinstance(manifest, Mapping)
        and type(manifest.get("schema_version")) is int
        and manifest.get("schema_version") == 1
    ):
        _fail(
            LEGACY_MANIFEST_V1_UNTRUSTED,
            "持久化 v1 不含 AdmissionArtifact 三元身份",
        )
    if type(manifest) is not DatasetManifest:
        _fail(
            "DATASET_MANIFEST_REQUIRED",
            "必须提供完整 DatasetManifest v2；裸 SHA/映射/替代对象均不接受",
        )
    try:
        artifact.verify_identity(
            artifact.canonical_sha256,
            artifact.canonical_crc32,
            artifact.canonical_size_bytes,
        )
        manifest.verify_identity(manifest.canonical_sha256, manifest.canonical_crc32)
    except (AdmissionArtifactError, DatasetManifestError) as exc:
        raise AdmissionBridgeError(f"PROOF_INTEGRITY_INVALID: {exc}") from exc

    if manifest.schema_version != REQUIRED_DATASET_MANIFEST_SCHEMA_VERSION:
        _fail(
            LEGACY_MANIFEST_V1_UNTRUSTED
            if manifest.schema_version == 1
            else "DATASET_MANIFEST_SCHEMA_V2_REQUIRED",
            "schema_version 必须为 "
            f"{REQUIRED_DATASET_MANIFEST_SCHEMA_VERSION}",
        )
    if artifact.accepted is not True or artifact.issues:
        _fail("INPUT_INCOMPLETE", "AdmissionArtifact 没有形成无拒绝项的通过结论")
    if artifact.grade is DataGrade.REJECTED:
        _fail("INPUT_INCOMPLETE", "REJECTED Artifact 不得进入回放")

    frames = _ordered_artifact_frames(artifact)
    session_id = _artifact_session_id(frames)
    _verify_role_and_scope(artifact, manifest)
    _verify_capture_references(artifact, manifest, frames)

    artifact_identity = _artifact_identity(artifact)
    manifest_identity = _manifest_identity(manifest)
    replay_identity: dict[str, Any] = dict(artifact.report_identity)
    replay_identity.update(
        {
            "stage_order": tuple(stage.name for stage in _STAGE_ORDER),
            "capture_id_by_stage": MappingProxyType(
                {int(stage): frame.capture_id for stage, frame in zip(_STAGE_ORDER, frames)}
            ),
            "capture_sequence": MappingProxyType(
                {
                    int(stage): (frame.capture_sequence,)
                    for stage, frame in zip(_STAGE_ORDER, frames)
                }
            ),
            "capture_sequence_semantics": _CAPTURE_SEQUENCE_SEMANTICS,
            "session_id": session_id,
            "evidence_scope": artifact.evidence_scope,
            "dataset_role": artifact.dataset_role.value,
            "replay_proof_schema_version": REPLAY_PROOF_SCHEMA_VERSION,
            "admission_artifact_sha256": artifact.canonical_sha256,
            "dataset_manifest_sha256": manifest.canonical_sha256,
            "dataset_manifest_schema_version": manifest.schema_version,
            "dataset_manifest_version": manifest.manifest_version,
        }
    )
    return artifact_identity, manifest_identity, MappingProxyType(replay_identity)


def build_replay_admission(
    admission_artifact: AdmissionArtifact,
    dataset_manifest: DatasetManifest,
) -> ReplayAdmission:
    """复验完整 Artifact + DatasetManifest v2 并签发正式 Replay proof。"""

    artifact_identity, manifest_identity, replay_identity = _verify_components(
        admission_artifact, dataset_manifest
    )
    return ReplayAdmission._from_verified_artifacts(
        accepted=True,
        level=admission_artifact.grade.value,
        reason_codes=(),
        identity=replay_identity,
        evidence_scope=admission_artifact.evidence_scope,
        admission_artifact=admission_artifact,
        dataset_manifest=dataset_manifest,
        admission_artifact_identity=artifact_identity,
        dataset_manifest_identity=manifest_identity,
        issuer=_ADMISSION_BRIDGE_ISSUER,
    )


def reverify_replay_admission(
    admission: ReplayAdmission,
) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    """真实后端每次运行前重新复验签发对象、对象引用和交叉内容身份。"""

    if type(admission) is not ReplayAdmission:
        _fail("ADMISSION_PROOF_REQUIRED", "admission 不是 ReplayAdmission")
    if admission._proof is not admission._verified_proof_token():
        _fail("ADMISSION_PROOF_REQUIRED", "正式回放缺少 Artifact/Manifest proof")
    if admission.replay_proof_schema_version != REPLAY_PROOF_SCHEMA_VERSION:
        _fail("REPLAY_PROOF_V2_REQUIRED", "Replay proof schema 必须为 v2")
    if admission.accepted is not True or admission.reason_codes:
        _fail("INPUT_INCOMPLETE", "ReplayAdmission 不是无拒绝项的通过结论")

    artifact = admission._admission_artifact
    manifest = admission._dataset_manifest
    if id(artifact) != admission._admission_artifact_object_id:
        _fail("ADMISSION_ARTIFACT_REPLACED", "签发后的 Artifact 对象被替换")
    if id(manifest) != admission._dataset_manifest_object_id:
        _fail("DATASET_MANIFEST_REPLACED", "签发后的 Manifest 对象被替换")

    artifact_identity, manifest_identity, replay_identity = _verify_components(
        artifact, manifest
    )
    if artifact_identity != admission.admission_artifact_identity:
        _fail("ADMISSION_ARTIFACT_IDENTITY_MISMATCH", "Artifact 身份与签发快照不一致")
    if manifest_identity != admission.dataset_manifest_identity:
        _fail("DATASET_MANIFEST_IDENTITY_MISMATCH", "Manifest 身份与签发快照不一致")
    if replay_identity != admission.identity:
        _fail("REPLAY_ADMISSION_IDENTITY_MISMATCH", "ReplayAdmission 身份已被替换或篡改")
    if admission.level != artifact.grade.value:
        _fail("ADMISSION_GRADE_MISMATCH", "ReplayAdmission 等级与 Artifact 不一致")
    if admission.evidence_scope != artifact.evidence_scope:
        _fail("EVIDENCE_SCOPE_MISMATCH", "ReplayAdmission 证据范围与 Artifact 不一致")
    return artifact_identity, manifest_identity


__all__ = [
    "AdmissionBridgeError",
    "REQUIRED_DATASET_MANIFEST_SCHEMA_VERSION",
    "build_replay_admission",
    "reverify_replay_admission",
]
