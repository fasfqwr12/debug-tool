"""统一 ToF 强制 S0/S1/S2 采集事务的专用 SQLite 存储层。

本模块只保存已经形成正式 FrameBundleRecord 的三段事实。它不连接设备，不从
旧 range_snapshots 猜测 truth_group_id，也不补造缺失参数。组头与三帧必须在
同一个 SQLite 事务中提交；校验、写入或完整性检查任一失败都必须整组拒绝。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Mapping

from .data_admission import AdmissionPurpose, DataGrade, admit_bundle
from .frame_contract import (
    BundleStatus,
    DatasetRole,
    FrameBundleRecord,
    FrameEnvelopeRecord,
    MetadataPrefixLayout,
    SlotStatus,
    SourceKind,
    StageConfigRecord,
    StageId,
    StageSlot,
    VersionChain,
    WaveformSemantics,
)


CAPTURE_STORE_SCHEMA_VERSION = 1


class CaptureTransactionError(RuntimeError):
    """采集事务无法安全保存或恢复。"""


class CaptureTransactionValidationError(CaptureTransactionError):
    """输入三段事务不满足正式契约。"""


class CaptureTransactionIntegrityError(CaptureTransactionError):
    """数据库内容与提交时的确定性身份不一致。"""


class CaptureTransactionNotFoundError(CaptureTransactionError):
    """指定真值组不存在。"""


@dataclass(frozen=True)
class CaptureTransactionReceipt:
    """一次成功提交的最小可追溯回执。"""

    truth_group_id: str
    bundle_sha256: str
    frame_count: int
    purpose: AdmissionPurpose
    admission_grade: DataGrade


def _plain(value: object) -> object:
    """把不可变契约递归转换为可确定编码的纯 JSON 数据。"""

    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: _plain(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise CaptureTransactionValidationError(
        f"契约包含不可序列化类型：{type(value).__name__}"
    )


def _canonical_json(value: object) -> str:
    """固定键序、分隔符和 NaN 策略，保证重启前后身份一致。"""

    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def serialize_frame_bundle(bundle: FrameBundleRecord) -> tuple[str, str]:
    """公开确定性序列化入口，供现有调试会话保存同帧事务快照。"""

    if not isinstance(bundle, FrameBundleRecord):
        raise CaptureTransactionValidationError("bundle 必须是 FrameBundleRecord")
    manifest = _plain(bundle)
    canonical_json = _canonical_json(manifest)
    return canonical_json, _sha256_text(canonical_json)


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest().upper()


def _require_mapping(value: object, field: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise CaptureTransactionIntegrityError(f"{field} 不是对象")
    return value


def _require_list(value: object, field: str) -> list[object]:
    if not isinstance(value, list):
        raise CaptureTransactionIntegrityError(f"{field} 不是数组")
    return value


def _optional_int(value: object) -> int | None:
    return None if value is None else int(value)


_OPTIONAL_CAPTURE_FACT_FIELDS = frozenset((
    "actual_ld_feedback_mv",
    "actual_apd_feedback_mv",
    "actual_window_bins",
    "actual_coordinate_offset_q16",
    "actual_delay_q16",
    "acquisition_flags",
))


def _matches_persisted_manifest(stored: object, rebuilt: object) -> bool:
    """兼容旧 JSON 缺失新增 Optional 字段，同时继续拒绝其他内容漂移。"""

    if isinstance(stored, Mapping) and isinstance(rebuilt, Mapping):
        for key, rebuilt_value in rebuilt.items():
            if key not in stored:
                if key in _OPTIONAL_CAPTURE_FACT_FIELDS and rebuilt_value is None:
                    continue
                return False
            if not _matches_persisted_manifest(stored[key], rebuilt_value):
                return False
        return all(key in rebuilt for key in stored)
    if isinstance(stored, list) and isinstance(rebuilt, list):
        return len(stored) == len(rebuilt) and all(
            _matches_persisted_manifest(left, right)
            for left, right in zip(stored, rebuilt, strict=True)
        )
    return stored == rebuilt


def _version_from_plain(value: object) -> VersionChain:
    data = _require_mapping(value, "version")
    return VersionChain(
        device_model=str(data["device_model"]),
        mcu_uid=str(data["mcu_uid"]),
        hardware_version=str(data["hardware_version"]),
        mcu_firmware_version=str(data["mcu_firmware_version"]),
        fpga_version=str(data["fpga_version"]),
        protocol_version=str(data["protocol_version"]),
        host_version=str(data["host_version"]),
        public_c_version=str(data["public_c_version"]),
        build_hash=str(data["build_hash"]),
    )


def _stage_config_from_plain(value: object) -> StageConfigRecord:
    data = _require_mapping(value, "stage_config")
    return StageConfigRecord(
        stage_id=StageId(int(data["stage_id"])),
        stage_config_hash=str(data["stage_config_hash"]),
        profile_version=int(data["profile_version"]),
        tuning_mode=str(data["tuning_mode"]),
        frequency_low_hz=_optional_int(data["frequency_low_hz"]),
        frequency_high_hz=_optional_int(data["frequency_high_hz"]),
        frequency_set_hz=_optional_int(data["frequency_set_hz"]),
        frequency_set_control_code=_optional_int(data["frequency_set_control_code"]),
        ld_setpoint_mv=int(data["ld_setpoint_mv"]),
        apd_setpoint_mv=int(data["apd_setpoint_mv"]),
        tx_pulse_width_code=int(data["tx_pulse_width_code"]),
        accumulation_budget=int(data["accumulation_budget"]),
        wave_sample_count=int(data["wave_sample_count"]),
        sample_window_start_bins=int(data["sample_window_start_bins"]),
        physical_bin_offset_q16=int(data["physical_bin_offset_q16"]),
        delay_q16_bins=int(data["delay_q16_bins"]),
        sample_period_ps=int(data["sample_period_ps"]),
        frequency_low_control_code=int(data["frequency_low_control_code"]),
        frequency_high_control_code=int(data["frequency_high_control_code"]),
        accumulation_lower=int(data["accumulation_lower"]),
        threshold_judge_count=int(data["threshold_judge_count"]),
        pre_threshold_code=int(data["pre_threshold_code"]),
        stream_segment_accumulation=int(data["stream_segment_accumulation"]),
        stream_segment_count=int(data["stream_segment_count"]),
        ld_applied_code=int(data["ld_applied_code"]),
        apd_applied_code=int(data["apd_applied_code"]),
    )


def _frame_from_plain(value: object) -> FrameEnvelopeRecord:
    data = _require_mapping(value, "frame")
    labels = _require_mapping(data["labels"], "labels")
    wave = _require_list(data["wave_u16"], "wave_u16")
    reflectance = data["reflectance_percent"]
    return FrameEnvelopeRecord(
        schema_version=int(data["schema_version"]),
        experiment_id=str(data["experiment_id"]),
        recipe_id=str(data["recipe_id"]),
        truth_group_id=str(data["truth_group_id"]),
        capture_id=str(data["capture_id"]),
        capture_sequence=int(data["capture_sequence"]),
        repeat_id=str(data["repeat_id"]),
        dataset_role=DatasetRole(str(data["dataset_role"])),
        source_kind=SourceKind(str(data["source_kind"])),
        hardware_param_set_id=str(data["hardware_param_set_id"]),
        profile_hash=str(data["profile_hash"]),
        version=_version_from_plain(data["version"]),
        stage_config=_stage_config_from_plain(data["stage_config"]),
        forced_stage=bool(data["forced_stage"]),
        range_mode=str(data["range_mode"]),
        target_mode=str(data["target_mode"]),
        environment_mode=str(data["environment_mode"]),
        waveform_semantics=WaveformSemantics(str(data["waveform_semantics"])),
        metadata_prefix_layout=MetadataPrefixLayout(str(data["metadata_prefix_layout"])),
        actual_accumulation=int(data["actual_accumulation"]),
        actual_frequency_hz=_optional_int(data.get("actual_frequency_hz")),
        actual_frequency_control_code=_optional_int(data.get("actual_frequency_control_code")),
        wave_u16=tuple(int(item) for item in wave),
        wave_crc32=int(data["wave_crc32"]),
        acquisition_complete=bool(data["acquisition_complete"]),
        truth_mm=_optional_int(data["truth_mm"]),
        reflectance_percent=None if reflectance is None else float(reflectance),
        temperature_millic=_optional_int(data.get("temperature_millic")),
        labels={str(key): str(item) for key, item in labels.items()},
        # schema_version 保持不变；旧 JSON 没有这些采集事实时显式还原为 unknown。
        actual_ld_feedback_mv=_optional_int(data.get("actual_ld_feedback_mv")),
        actual_apd_feedback_mv=_optional_int(data.get("actual_apd_feedback_mv")),
        actual_window_bins=_optional_int(data.get("actual_window_bins")),
        actual_coordinate_offset_q16=_optional_int(data.get("actual_coordinate_offset_q16")),
        actual_delay_q16=_optional_int(data.get("actual_delay_q16")),
        acquisition_flags=_optional_int(data.get("acquisition_flags")),
    )


def _slot_from_plain(value: object) -> StageSlot:
    data = _require_mapping(value, "slot")
    frame = data["frame"]
    return StageSlot(
        stage_id=StageId(int(data["stage_id"])),
        status=SlotStatus(str(data["status"])),
        frame=None if frame is None else _frame_from_plain(frame),
        reason=None if data["reason"] is None else str(data["reason"]),
    )


def frame_bundle_from_manifest(value: object) -> FrameBundleRecord:
    """从公开 JSON manifest 重建强类型三段事务，不访问或修改数据库。"""

    data = _require_mapping(value, "bundle")
    slots = _require_list(data["slots"], "slots")
    return FrameBundleRecord(
        schema_version=int(data["schema_version"]),
        experiment_id=str(data["experiment_id"]),
        truth_group_id=str(data["truth_group_id"]),
        repeat_id=str(data["repeat_id"]),
        dataset_role=DatasetRole(str(data["dataset_role"])),
        hardware_param_set_id=str(data["hardware_param_set_id"]),
        profile_hash=str(data["profile_hash"]),
        bundle_status=BundleStatus(str(data["bundle_status"])),
        slots=tuple(_slot_from_plain(slot) for slot in slots),
        abort_reason=None if data["abort_reason"] is None else str(data["abort_reason"]),
    )


def _purpose_for_role(role: DatasetRole) -> AdmissionPurpose:
    return {
        DatasetRole.TRAIN: AdmissionPurpose.TRAIN,
        DatasetRole.VALIDATE: AdmissionPurpose.VALIDATE,
        DatasetRole.FINAL_TEST: AdmissionPurpose.FINAL_TEST,
        DatasetRole.DIAGNOSTIC: AdmissionPurpose.DIAGNOSTIC,
        DatasetRole.SYNTHETIC: AdmissionPurpose.SYNTHETIC_CONTROL,
    }[role]


def _validate_for_commit(bundle: FrameBundleRecord) -> tuple[AdmissionPurpose, DataGrade]:
    """事务层只接受完整强制三段，旧数据推断组必须停在诊断层。"""

    if not isinstance(bundle, FrameBundleRecord):
        raise CaptureTransactionValidationError("只接受 FrameBundleRecord")
    if bundle.bundle_status is not BundleStatus.COMMITTED:
        raise CaptureTransactionValidationError("只允许提交 COMMITTED 三段事务")
    if tuple(slot.stage_id for slot in bundle.slots) != tuple(StageId):
        raise CaptureTransactionValidationError("必须严格提供 S0、S1、S2 三个槽位")
    if any(slot.status is not SlotStatus.CAPTURED or slot.frame is None for slot in bundle.slots):
        raise CaptureTransactionValidationError("S0、S1、S2 必须全部真实采集")
    if any(not slot.frame.forced_stage for slot in bundle.slots if slot.frame is not None):
        raise CaptureTransactionValidationError("三帧必须声明为强制分段采集")
    purpose = _purpose_for_role(bundle.dataset_role)
    report = admit_bundle(bundle, purpose)
    if not report.accepted:
        raise CaptureTransactionValidationError(
            "数据准入拒绝：" + (",".join(report.reason_codes) or "UNKNOWN")
        )
    return purpose, report.grade


class CaptureTransactionStore:
    """一个文件对应一个专用三段事务仓，每次操作使用独立连接。"""

    def __init__(self, db_path: str | Path, *, timeout_seconds: float = 5.0) -> None:
        self.db_path = Path(db_path).expanduser()
        self.timeout_seconds = float(timeout_seconds)
        if self.db_path.exists() and self.db_path.is_dir():
            raise CaptureTransactionError("采集事务数据库路径不能是目录")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            str(self.db_path), timeout=self.timeout_seconds, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize_schema(self) -> None:
        connection = self._connect()
        try:
            names = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if "range_snapshots" in names and "capture_groups" not in names:
                raise CaptureTransactionError(
                    "拒绝向旧 range_snapshots 数据库静默加表；请使用专用事务库"
                )
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS capture_groups (
                    storage_schema_version INTEGER NOT NULL,
                    truth_group_id TEXT PRIMARY KEY,
                    experiment_id TEXT NOT NULL,
                    repeat_id TEXT NOT NULL,
                    dataset_role TEXT NOT NULL,
                    hardware_param_set_id TEXT NOT NULL,
                    profile_hash TEXT NOT NULL,
                    bundle_status TEXT NOT NULL,
                    slot_count INTEGER NOT NULL CHECK (slot_count = 3),
                    bundle_json TEXT NOT NULL,
                    bundle_sha256 TEXT NOT NULL,
                    created_at_utc TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS capture_frames (
                    truth_group_id TEXT NOT NULL,
                    stage_id INTEGER NOT NULL CHECK (stage_id BETWEEN 0 AND 2),
                    slot_status TEXT NOT NULL,
                    capture_id TEXT NOT NULL UNIQUE,
                    capture_sequence INTEGER NOT NULL,
                    stage_config_hash TEXT NOT NULL,
                    slot_json TEXT NOT NULL,
                    slot_sha256 TEXT NOT NULL,
                    PRIMARY KEY (truth_group_id, stage_id),
                    FOREIGN KEY (truth_group_id) REFERENCES capture_groups(truth_group_id)
                        ON DELETE RESTRICT
                );
                CREATE INDEX IF NOT EXISTS idx_capture_groups_experiment
                    ON capture_groups(experiment_id, dataset_role);
                """
            )
        finally:
            connection.close()

    def _insert_frame_row(
        self, connection: sqlite3.Connection, truth_group_id: str, slot: StageSlot
    ) -> None:
        """独立方法允许聚焦测试在中途注入故障并检查整组回滚。"""

        if slot.frame is None:
            raise CaptureTransactionValidationError("CAPTURED 槽位缺少 Frame")
        slot_json = _canonical_json(_plain(slot))
        connection.execute(
            """
            INSERT INTO capture_frames (
                truth_group_id, stage_id, slot_status, capture_id,
                capture_sequence, stage_config_hash, slot_json, slot_sha256
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                truth_group_id,
                int(slot.stage_id),
                slot.status.value,
                slot.frame.capture_id,
                slot.frame.capture_sequence,
                slot.frame.stage_config.stage_config_hash,
                slot_json,
                _sha256_text(slot_json),
            ),
        )

    def log_capture_group(self, bundle: FrameBundleRecord) -> CaptureTransactionReceipt:
        """原子提交组头和三帧，异常时数据库中不得留下半组。"""

        purpose, grade = _validate_for_commit(bundle)
        bundle_json = _canonical_json(_plain(bundle))
        bundle_sha256 = _sha256_text(bundle_json)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO capture_groups (
                    storage_schema_version, truth_group_id, experiment_id,
                    repeat_id, dataset_role, hardware_param_set_id,
                    profile_hash, bundle_status, slot_count, bundle_json,
                    bundle_sha256, created_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    CAPTURE_STORE_SCHEMA_VERSION,
                    bundle.truth_group_id,
                    bundle.experiment_id,
                    bundle.repeat_id,
                    bundle.dataset_role.value,
                    bundle.hardware_param_set_id,
                    bundle.profile_hash,
                    bundle.bundle_status.value,
                    len(bundle.slots),
                    bundle_json,
                    bundle_sha256,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            for slot in bundle.slots:
                self._insert_frame_row(connection, bundle.truth_group_id, slot)
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
        return CaptureTransactionReceipt(
            truth_group_id=bundle.truth_group_id,
            bundle_sha256=bundle_sha256,
            frame_count=3,
            purpose=purpose,
            admission_grade=grade,
        )

    @staticmethod
    def _decode_json(raw: object, field: str) -> Mapping[str, object]:
        if not isinstance(raw, str):
            raise CaptureTransactionIntegrityError(f"{field} 不是文本")
        try:
            value = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise CaptureTransactionIntegrityError(f"{field} 不是合法 JSON") from exc
        return _require_mapping(value, field)

    def load_capture_group(self, truth_group_id: str) -> FrameBundleRecord:
        """重启后重建契约，双份快照、哈希或索引列不一致即拒绝。"""

        connection = self._connect()
        try:
            group = connection.execute(
                "SELECT * FROM capture_groups WHERE truth_group_id = ?",
                (truth_group_id,),
            ).fetchone()
            if group is None:
                raise CaptureTransactionNotFoundError(truth_group_id)
            frame_rows = connection.execute(
                "SELECT * FROM capture_frames WHERE truth_group_id = ? ORDER BY stage_id",
                (truth_group_id,),
            ).fetchall()
        finally:
            connection.close()
        if int(group["storage_schema_version"]) != CAPTURE_STORE_SCHEMA_VERSION:
            raise CaptureTransactionIntegrityError("不支持的采集事务存储版本")
        bundle_json = str(group["bundle_json"])
        if _sha256_text(bundle_json) != str(group["bundle_sha256"]):
            raise CaptureTransactionIntegrityError("FrameBundle SHA-256 不匹配")
        if len(frame_rows) != 3 or tuple(int(row["stage_id"]) for row in frame_rows) != (0, 1, 2):
            raise CaptureTransactionIntegrityError("数据库中不是完整 S0/S1/S2 三帧")
        bundle_data = self._decode_json(bundle_json, "bundle_json")
        stored_slots = _require_list(bundle_data["slots"], "bundle slots")
        decoded_slots: list[Mapping[str, object]] = []
        for row in frame_rows:
            slot_json = str(row["slot_json"])
            if _sha256_text(slot_json) != str(row["slot_sha256"]):
                raise CaptureTransactionIntegrityError(
                    f"S{int(row['stage_id'])} 槽位 SHA-256 不匹配"
                )
            slot_data = self._decode_json(slot_json, "slot_json")
            frame_data = _require_mapping(slot_data["frame"], "slot frame")
            config_data = _require_mapping(frame_data["stage_config"], "stage_config")
            indexed = (
                int(slot_data["stage_id"]),
                str(slot_data["status"]),
                str(frame_data["capture_id"]),
                int(frame_data["capture_sequence"]),
                str(config_data["stage_config_hash"]),
            )
            row_identity = (
                int(row["stage_id"]),
                str(row["slot_status"]),
                str(row["capture_id"]),
                int(row["capture_sequence"]),
                str(row["stage_config_hash"]),
            )
            if indexed != row_identity:
                raise CaptureTransactionIntegrityError("帧索引列与槽位快照不一致")
            decoded_slots.append(slot_data)
        if decoded_slots != stored_slots:
            raise CaptureTransactionIntegrityError("组头快照与三帧快照不一致")
        try:
            bundle = frame_bundle_from_manifest(bundle_data)
            purpose, _grade = _validate_for_commit(bundle)
        except CaptureTransactionError:
            raise
        except Exception as exc:
            raise CaptureTransactionIntegrityError(
                f"无法按当前 FrameBundle 契约重建：{exc}"
            ) from exc
        if not _matches_persisted_manifest(bundle_data, _plain(bundle)):
            raise CaptureTransactionIntegrityError("重建后 FrameBundle 内容发生漂移")
        indexed_group = (
            str(group["truth_group_id"]), str(group["experiment_id"]),
            str(group["repeat_id"]), str(group["dataset_role"]),
            str(group["hardware_param_set_id"]), str(group["profile_hash"]),
            str(group["bundle_status"]), int(group["slot_count"]),
        )
        contract_group = (
            bundle.truth_group_id, bundle.experiment_id, bundle.repeat_id,
            bundle.dataset_role.value, bundle.hardware_param_set_id,
            bundle.profile_hash, bundle.bundle_status.value, len(bundle.slots),
        )
        if indexed_group != contract_group or purpose != _purpose_for_role(bundle.dataset_role):
            raise CaptureTransactionIntegrityError("组头索引列与 FrameBundle 不一致")
        return bundle

    def status(self) -> dict[str, object]:
        """供后续页面显示，只返回计数和安全边界，不读取波形。"""

        connection = self._connect()
        try:
            group_count = int(connection.execute("SELECT COUNT(*) FROM capture_groups").fetchone()[0])
            frame_count = int(connection.execute("SELECT COUNT(*) FROM capture_frames").fetchone()[0])
            role_counts = {
                str(row[0]): int(row[1])
                for row in connection.execute(
                    "SELECT dataset_role, COUNT(*) FROM capture_groups GROUP BY dataset_role"
                )
            }
        finally:
            connection.close()
        return {
            "storage_schema_version": CAPTURE_STORE_SCHEMA_VERSION,
            "database_path": str(self.db_path),
            "group_count": group_count,
            "frame_count": frame_count,
            "role_counts": role_counts,
            "device_connected": False,
            "legacy_rows_promoted": 0,
        }


__all__ = [
    "CAPTURE_STORE_SCHEMA_VERSION",
    "CaptureTransactionError",
    "CaptureTransactionIntegrityError",
    "CaptureTransactionNotFoundError",
    "CaptureTransactionReceipt",
    "CaptureTransactionStore",
    "CaptureTransactionValidationError",
    "frame_bundle_from_manifest",
    "serialize_frame_bundle",
]
