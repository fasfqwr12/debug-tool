"""统一工作台的 TCF1 严格导入与合成仿真入口。

两个公开函数都只处理调用方提供的内存数据。Profile、采集计划和版本链先通过
既有 CaptureCycleContext 入口冻结，TCF1 再经过同一个严格解码与三段汇合器。
本模块不连接设备、不写数据库，也不把 Profile 计划值补成现场 actual 事实。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import zlib
from collections.abc import Mapping, Sequence
from typing import Any

from .capture_cycle_context import CaptureCycleContextError
from .capture_facts_import_service import (
    CAPTURE_FACTS_BLOCKED,
    CAPTURE_FACTS_READY,
    CaptureFactsImportResult,
    import_capture_facts_wire,
)
from .capture_facts_wire import (
    VALID_ACQUISITION_FLAGS,
    VALID_ACTUAL_ACCUMULATION,
    VALID_ACTUAL_FREQUENCY_HZ,
    VALID_APD_FEEDBACK_MV,
    VALID_BOOT_SESSION_ID,
    VALID_DELAY_Q16_BINS,
    VALID_FIRMWARE_BUILD_HASH,
    VALID_FREQUENCY_CONTROL_CODE,
    VALID_LD_FEEDBACK_MV,
    VALID_METADATA,
    VALID_PHYSICAL_BIN_OFFSET_Q16,
    VALID_REQUEST_ID,
    VALID_SAMPLE_COUNT,
    VALID_SAMPLE_WINDOW_START_BINS,
    VALID_SAMPLE_WORDS,
    VALID_SEMANTICS,
    VALID_STAGE,
    VALID_STAGE_CONFIG_HASH,
    VALID_TEMPERATURE_MDEG_C,
    VALID_ACQUISITION_COMPLETE,
    CaptureFactsWireError,
    CaptureFactsWireRecord,
    encode_capture_facts_record,
)
from .capture_preview_service import (
    CapturePreviewRequestError,
    build_capture_cycle_context,
    import_capture_profile_snapshot,
)
from .frame_contract import DatasetRole
from .profile_snapshot_io import ProfileSnapshotError


CAPTURE_FACTS_WORKBENCH_SCHEMA_VERSION = 1
CAPTURE_FACTS_MAX_WIRE_BYTES = 16 * 1024 * 1024
CAPTURE_FACTS_IMPORT_OPERATION = "IMPORT_CAPTURE_FACTS_IN_MEMORY"
CAPTURE_FACTS_SIMULATION_OPERATION = "SIMULATE_CAPTURE_FACTS_IN_MEMORY"

_CONTEXT_FIELDS = frozenset(
    {
        "schema_version",
        "profile_snapshot_json",
        "expected_profile_sha256",
        "expected_profile_crc32",
        "expected_profile_version",
        "capture_plan",
        "version_chain",
        "expected_request_id",
    }
)
_IMPORT_FIELDS = _CONTEXT_FIELDS | {"wire_b64"}
_SIMULATION_FIELDS = _CONTEXT_FIELDS | {"synthetic_observations", "fault"}
_STAGE_KEYS = ("S0", "S1", "S2")

_OBSERVATION_FIELDS = frozenset(
    {
        "valid_fields",
        "capture_sequence",
        "request_id",
        "product_mode",
        "stage_id",
        "waveform_semantics",
        "metadata_layout",
        "metadata_prefix_words",
        "actual_accumulation",
        "actual_frequency_hz",
        "actual_frequency_control_code",
        "ld_feedback_mv",
        "apd_feedback_mv",
        "temperature_mdeg_c",
        "sample_window_start_bins",
        "physical_bin_offset_q16",
        "delay_q16_bins",
        "acquisition_flags",
        "stage_config_hash",
        "firmware_build_hash",
        "boot_session_id",
        "sample_words",
    }
)

_VALID_BITS = (
    (VALID_STAGE, "stage"),
    (VALID_SEMANTICS, "semantics"),
    (VALID_METADATA, "metadata"),
    (VALID_SAMPLE_WORDS, "sample_words"),
    (VALID_SAMPLE_COUNT, "sample_count"),
    (VALID_ACTUAL_ACCUMULATION, "actual_accumulation"),
    (VALID_ACTUAL_FREQUENCY_HZ, "actual_frequency_hz"),
    (VALID_FREQUENCY_CONTROL_CODE, "actual_frequency_control_code"),
    (VALID_LD_FEEDBACK_MV, "actual_ld_feedback_mv"),
    (VALID_APD_FEEDBACK_MV, "actual_apd_feedback_mv"),
    (VALID_TEMPERATURE_MDEG_C, "temperature_mdeg_c"),
    (VALID_SAMPLE_WINDOW_START_BINS, "actual_window_bins"),
    (VALID_PHYSICAL_BIN_OFFSET_Q16, "actual_coordinate_offset_q16"),
    (VALID_DELAY_Q16_BINS, "actual_delay_q16"),
    (VALID_ACQUISITION_FLAGS, "acquisition_flags"),
    (VALID_STAGE_CONFIG_HASH, "stage_config_hash"),
    (VALID_REQUEST_ID, "request_id"),
    (VALID_FIRMWARE_BUILD_HASH, "firmware_build_hash"),
    (VALID_BOOT_SESSION_ID, "boot_session_id"),
    (VALID_ACQUISITION_COMPLETE, "acquisition_complete"),
)
_DROP_FIELD_TO_BIT = {name: bit for bit, name in _VALID_BITS}
_DROP_FIELD_TO_WIRE_FIELD = {
    "actual_accumulation": "actual_accumulation",
    "actual_frequency_hz": "actual_frequency_hz",
    "actual_frequency_control_code": "actual_frequency_control_code",
    "actual_ld_feedback_mv": "ld_feedback_mv",
    "actual_apd_feedback_mv": "apd_feedback_mv",
    "temperature_mdeg_c": "temperature_mdeg_c",
    "actual_window_bins": "sample_window_start_bins",
    "actual_coordinate_offset_q16": "physical_bin_offset_q16",
    "actual_delay_q16": "delay_q16_bins",
    "acquisition_flags": "acquisition_flags",
    "request_id": "request_id",
    "stage_config_hash": "stage_config_hash",
    "firmware_build_hash": "firmware_build_hash",
    "boot_session_id": "boot_session_id",
}


class CaptureFactsWorkbenchRequestError(ValueError):
    """请求合同错误；code/path 可以直接显示在工作台问题栏。"""

    def __init__(self, code: str, path: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.path = path
        self.detail = detail


def _issue(code: str, path: str, detail: str) -> dict[str, str]:
    return {"code": code, "path": path, "detail": detail}


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise CaptureFactsWorkbenchRequestError(
                "DUPLICATE_JSON_FIELD", key, "JSON 包含重复字段"
            )
        result[key] = value
    return result


def _load_request(source: str | bytes | bytearray | Mapping[str, object]) -> dict[str, object]:
    if isinstance(source, Mapping):
        return dict(source)
    if not isinstance(source, (str, bytes, bytearray)):
        raise CaptureFactsWorkbenchRequestError(
            "INVALID_REQUEST", "request", "必须是 JSON 文本或对象"
        )
    try:
        value = json.loads(source, object_pairs_hook=_unique_object)
    except CaptureFactsWorkbenchRequestError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CaptureFactsWorkbenchRequestError(
            "INVALID_JSON", "request", f"JSON 无法解析：{exc}"
        ) from exc
    if not isinstance(value, Mapping):
        raise CaptureFactsWorkbenchRequestError(
            "INVALID_REQUEST", "request", "根节点必须是对象"
        )
    return dict(value)


def _exact(value: Mapping[str, object], fields: frozenset[str]) -> dict[str, object]:
    missing = sorted(fields - set(value))
    unknown = sorted(set(value) - fields)
    if missing:
        raise CaptureFactsWorkbenchRequestError(
            "MISSING_FIELD", missing[0], "必填字段缺失"
        )
    if unknown:
        raise CaptureFactsWorkbenchRequestError(
            "UNKNOWN_FIELD", unknown[0], "包含未冻结字段"
        )
    return dict(value)


def _plain_int(value: object, path: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise CaptureFactsWorkbenchRequestError(
            "INVALID_FIELD", path, f"必须位于 {minimum}..{maximum}"
        )
    return value


def _base_response(operation: str) -> dict[str, Any]:
    """异常和成功出口都显式重复不可变安全边界。"""

    return {
        "success": False,
        "schema_version": CAPTURE_FACTS_WORKBENCH_SCHEMA_VERSION,
        "operation": operation,
        "status": CAPTURE_FACTS_BLOCKED,
        "ready": False,
        "issues": [],
        "missing_fields": [],
        "records": [],
        "artifact": None,
        "wire": None,
        "provenance": "EXTERNAL_TCF1",
        "never_release": True,
        "qualification": {"T1": "NOT_CREATED", "V1": "NOT_RUN", "F1": "NOT_RUN"},
        "read_only": True,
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


def _decode_wire_b64(value: object) -> bytes:
    if not isinstance(value, str) or not value:
        raise CaptureFactsWorkbenchRequestError(
            "INVALID_FIELD", "wire_b64", "必须是非空标准 Base64"
        )
    # 编码文本先做上界门，避免在拒绝前分配远超 16 MiB 的输出缓冲。
    if len(value) > ((CAPTURE_FACTS_MAX_WIRE_BYTES + 2) // 3) * 4:
        raise CaptureFactsWorkbenchRequestError(
            "WIRE_TOO_LARGE", "wire_b64", "解码后不得超过 16 MiB"
        )
    try:
        raw = base64.b64decode(value.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error) as exc:
        raise CaptureFactsWorkbenchRequestError(
            "INVALID_BASE64", "wire_b64", "不是标准 Base64"
        ) from exc
    if not raw or len(raw) > CAPTURE_FACTS_MAX_WIRE_BYTES:
        raise CaptureFactsWorkbenchRequestError(
            "WIRE_SIZE_INVALID", "wire_b64", "解码长度必须位于 1..16 MiB"
        )
    return raw


def _record_summary(record: CaptureFactsWireRecord) -> dict[str, Any]:
    valid_names = [name for bit, name in _VALID_BITS if record.valid_fields & bit]
    missing_names = [name for bit, name in _VALID_BITS if not record.valid_fields & bit]
    return {
        "stage_id": int(record.stage_id),
        "stage_name": record.stage_name,
        "capture_sequence": record.capture_sequence,
        "request_id": record.request_id,
        "product_mode": int(record.product_mode),
        "waveform_semantics": record.waveform_semantics.name,
        "metadata_layout": record.metadata_layout.name,
        "valid_fields": f"0x{record.valid_fields:08X}",
        "valid_field_names": valid_names,
        "missing_valid_fields": missing_names,
        "sample_count": record.sample_word_count,
        "sample_payload_crc32": f"{record.sample_payload_crc32:08X}",
        "header_crc32": f"{record.header_crc32:08X}",
        "record_crc32": f"{record.record_crc32:08X}",
        "stage_config_hash": record.stage_config_hash_hex,
        "firmware_build_hash": record.firmware_build_hash_hex,
        "boot_session_id": record.boot_session_id_hex,
    }


def _logical_wave_crc32(samples: Sequence[int]) -> str:
    raw = b"".join(int(value).to_bytes(2, "big") for value in samples)
    return f"{zlib.crc32(raw) & 0xFFFFFFFF:08X}"


def _artifact_summary(result: CaptureFactsImportResult) -> dict[str, Any] | None:
    artifact = result.artifact
    if artifact is None:
        return None
    built = artifact.adaptation.built
    bundle = None if built is None else built.bundle
    return {
        "schema_version": artifact.schema_version,
        "platform": artifact.platform,
        "request_id": artifact.request_id,
        "boot_session_id": artifact.boot_session_id.hex().upper(),
        "logical_waves": [
            {"stage_name": f"S{index}", "sample_count": len(wave), "wave_crc32_u16be": _logical_wave_crc32(wave)}
            for index, wave in enumerate(artifact.logical_waves_u16)
        ],
        "adaptation_status": artifact.adaptation.status,
        "bundle": None if bundle is None else {
            "schema_version": bundle.schema_version,
            "truth_group_id": bundle.truth_group_id,
            "dataset_role": bundle.dataset_role.value,
            "profile_hash": bundle.profile_hash,
            "bundle_status": bundle.bundle_status.value,
            "captured_stage_count": sum(1 for slot in bundle.slots if slot.frame is not None),
        },
    }


def _apply_result(response: dict[str, Any], result: CaptureFactsImportResult, wire: bytes) -> dict[str, Any]:
    response["success"] = True
    response["status"] = result.status
    response["ready"] = result.ready
    response["issues"] = [
        _issue(item.code, item.path, item.detail) for item in result.issues
    ]
    response["missing_fields"] = list(result.missing_fields)
    response["records"] = [_record_summary(item) for item in result.records]
    response["artifact"] = _artifact_summary(result)
    response["wire"] = {
        "size_bytes": len(wire),
        "sha256": hashlib.sha256(wire).hexdigest().upper(),
        "record_count": len(result.records),
    }
    return response


def _prepare_context(request: dict[str, object], allowed_roles: tuple[DatasetRole, ...]):
    if _plain_int(request["schema_version"], "schema_version", 1, 1) != 1:
        raise AssertionError("unreachable")
    expected_request_id = _plain_int(
        request["expected_request_id"], "expected_request_id", 1, 0xFFFFFFFF
    )
    profile = import_capture_profile_snapshot(request)
    context = build_capture_cycle_context(
        request, profile, allowed_roles=allowed_roles
    )
    return context, expected_request_id


def run_capture_facts_workbench_request(
    request_json: str | bytes | bytearray | Mapping[str, object],
) -> dict[str, Any]:
    """严格导入外部 TCF1；READY 只代表软件事实链完整。"""

    response = _base_response(CAPTURE_FACTS_IMPORT_OPERATION)
    try:
        request = _exact(_load_request(request_json), _IMPORT_FIELDS)
        context, expected_request_id = _prepare_context(
            request,
            (DatasetRole.TRAIN, DatasetRole.VALIDATE, DatasetRole.FINAL_TEST, DatasetRole.DIAGNOSTIC, DatasetRole.SYNTHETIC),
        )
        raw = _decode_wire_b64(request["wire_b64"])
        result = import_capture_facts_wire(
            context, raw, expected_request_id=expected_request_id
        )
        return _apply_result(response, result, raw)
    except CaptureFactsWorkbenchRequestError as exc:
        response["issues"] = [_issue(exc.code, exc.path, exc.detail)]
    except CapturePreviewRequestError as exc:
        response["issues"] = [_issue(exc.code, exc.path, exc.detail)]
    except ProfileSnapshotError as exc:
        response["issues"] = [_issue("PROFILE_IDENTITY_INVALID", "profile_snapshot_json", str(exc))]
    except (CaptureCycleContextError, CaptureFactsWireError, TypeError, ValueError) as exc:
        code = exc.code if isinstance(exc, CaptureFactsWireError) else "CAPTURE_FACTS_REQUEST_INVALID"
        response["issues"] = [_issue(code, "request", str(exc))]
    except Exception as exc:
        response["issues"] = [_issue("CAPTURE_FACTS_IMPORT_FAILED", "import", str(exc))]
    response["missing_fields"] = [
        item["path"] for item in response["issues"] if item["code"] == "MISSING_FIELD"
    ]
    return response


def _synthetic_records(request: dict[str, object]) -> tuple[bytes, dict[str, object]]:
    observations = request["synthetic_observations"]
    if not isinstance(observations, Mapping) or set(observations) != set(_STAGE_KEYS):
        raise CaptureFactsWorkbenchRequestError(
            "INVALID_FIELD", "synthetic_observations", "必须严格包含 S0、S1、S2"
        )
    prepared: list[dict[str, object]] = []
    for index, key in enumerate(_STAGE_KEYS):
        value = observations[key]
        if not isinstance(value, Mapping):
            raise CaptureFactsWorkbenchRequestError(
                "INVALID_FIELD", f"synthetic_observations.{key}", "必须是对象"
            )
        item = _exact(dict(value), _OBSERVATION_FIELDS)
        if item["stage_id"] != index:
            raise CaptureFactsWorkbenchRequestError(
                "STAGE_ORDER_MISMATCH", f"synthetic_observations.{key}.stage_id", f"必须为 {index}"
            )
        samples = item["sample_words"]
        if isinstance(samples, (str, bytes, bytearray)) or not isinstance(samples, Sequence):
            raise CaptureFactsWorkbenchRequestError(
                "INVALID_FIELD", f"synthetic_observations.{key}.sample_words", "必须是显式 U16 数组"
            )
        item["sample_words"] = list(samples)
        prepared.append(item)

    fault_value = request["fault"]
    if isinstance(fault_value, str):
        fault = {"kind": fault_value}
    elif isinstance(fault_value, Mapping):
        fault = dict(fault_value)
    else:
        raise CaptureFactsWorkbenchRequestError("INVALID_FIELD", "fault", "必须是文本或对象")
    if set(fault) - {"kind", "stage", "field"}:
        raise CaptureFactsWorkbenchRequestError("UNKNOWN_FIELD", "fault", "只允许 kind/stage/field")
    kind = str(fault.get("kind", "none"))
    stage_name = str(fault.get("stage", "S0"))
    if stage_name not in _STAGE_KEYS:
        raise CaptureFactsWorkbenchRequestError("INVALID_FIELD", "fault.stage", "必须是 S0/S1/S2")
    stage_index = _STAGE_KEYS.index(stage_name)
    if kind == "drop_valid_bit":
        field = str(fault.get("field", "actual_ld_feedback_mv"))
        bit = _DROP_FIELD_TO_BIT.get(field)
        if bit is None:
            raise CaptureFactsWorkbenchRequestError("INVALID_FIELD", "fault.field", "不是可删除 valid 字段")
        prepared[stage_index]["valid_fields"] = int(prepared[stage_index]["valid_fields"]) & ~bit
        wire_field = _DROP_FIELD_TO_WIRE_FIELD.get(field)
        if wire_field:
            prepared[stage_index][wire_field] = (
                "0" * (64 if wire_field != "boot_session_id" else 32)
                if wire_field.endswith("hash") or wire_field == "boot_session_id"
                else 0
            )
    elif kind == "request_mismatch":
        prepared[stage_index]["request_id"] = (int(prepared[stage_index]["request_id"]) % 0xFFFFFFFF) + 1
    elif kind == "sequence_gap":
        prepared[stage_index]["capture_sequence"] = int(prepared[stage_index]["capture_sequence"]) + 7
    elif kind not in {"none", "corrupt_crc"}:
        raise CaptureFactsWorkbenchRequestError("INVALID_FIELD", "fault.kind", "不支持该故障")

    encoded = [bytearray(encode_capture_facts_record(item)) for item in prepared]
    if kind == "corrupt_crc":
        encoded[stage_index][-1] ^= 0x01
    return b"".join(bytes(item) for item in encoded), fault


def run_synthetic_capture_facts_workbench_request(
    request_json: str | bytes | bytearray | Mapping[str, object],
) -> dict[str, Any]:
    """生成显式合成 TCF1 后走正式导入链；结果永远不可发布。"""

    response = _base_response(CAPTURE_FACTS_SIMULATION_OPERATION)
    response["provenance"] = "SYNTHETIC_ONLY"
    try:
        request = _exact(_load_request(request_json), _SIMULATION_FIELDS)
        plan = request.get("capture_plan")
        if not isinstance(plan, Mapping) or plan.get("dataset_role") != DatasetRole.SYNTHETIC.value:
            raise CaptureFactsWorkbenchRequestError(
                "SYNTHETIC_ROLE_REQUIRED", "capture_plan.dataset_role", "合成仿真必须显式为 SYNTHETIC"
            )
        # 在编码前先复验上下文，避免无效 Profile 被包装成看似合法的 wire。
        _prepare_context(request, (DatasetRole.SYNTHETIC,))
        wire, fault = _synthetic_records(request)
        import_request = {key: request[key] for key in _CONTEXT_FIELDS}
        import_request["wire_b64"] = base64.b64encode(wire).decode("ascii")
        result = run_capture_facts_workbench_request(import_request)
        response.update(result)
        response["operation"] = CAPTURE_FACTS_SIMULATION_OPERATION
        response["provenance"] = "SYNTHETIC_ONLY"
        response["never_release"] = True
        response["wire_b64"] = import_request["wire_b64"]
        response["fault"] = fault
        response["qualification"] = {"T1": "NOT_CREATED", "V1": "NOT_RUN", "F1": "NOT_RUN"}
        response["release_eligible"] = False
        return response
    except CaptureFactsWorkbenchRequestError as exc:
        response["issues"] = [_issue(exc.code, exc.path, exc.detail)]
    except CapturePreviewRequestError as exc:
        response["issues"] = [_issue(exc.code, exc.path, exc.detail)]
    except ProfileSnapshotError as exc:
        response["issues"] = [_issue("PROFILE_IDENTITY_INVALID", "profile_snapshot_json", str(exc))]
    except (CaptureCycleContextError, CaptureFactsWireError, TypeError, ValueError) as exc:
        code = exc.code if isinstance(exc, CaptureFactsWireError) else "SYNTHETIC_CAPTURE_FACTS_INVALID"
        response["issues"] = [_issue(code, "synthetic_observations", str(exc))]
    except Exception as exc:
        response["issues"] = [_issue("CAPTURE_FACTS_SIMULATION_FAILED", "simulation", str(exc))]
    response["missing_fields"] = [
        item["path"] for item in response["issues"] if item["code"] == "MISSING_FIELD"
    ]
    return response


__all__ = [
    "CAPTURE_FACTS_IMPORT_OPERATION",
    "CAPTURE_FACTS_MAX_WIRE_BYTES",
    "CAPTURE_FACTS_SIMULATION_OPERATION",
    "CAPTURE_FACTS_WORKBENCH_SCHEMA_VERSION",
    "CaptureFactsWorkbenchRequestError",
    "run_capture_facts_workbench_request",
    "run_synthetic_capture_facts_workbench_request",
]
