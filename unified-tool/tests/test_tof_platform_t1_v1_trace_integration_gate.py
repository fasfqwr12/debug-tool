"""T1/V1 数据资格与公共 DLL/固件 Trace 的唯一聚焦集成门。

本门复用既有真实公共 DLL 一键夹具，只验证本节点新增的软件链：DLL 自动
Trace envelope、T1/V1 资格隔离、跨端精确比较和上位机接线。复制出的固件
envelope 只验证比较器控制路径，不能冒充真实固件 Trace 或 F1 物理验收。
"""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from core.tof_platform.one_click_closure_request_service import (
    FIXED_PUBLIC_DLL_SHA256,
)
from tests.test_tof_platform_one_click_integration_gate import (
    _build_request,
)


ROOT = Path(__file__).resolve().parents[1]
FIRMWARE_SHA256 = "E" * 64
FIRMWARE_BUILD_ID = "FW-T1-V1-TRACE-GATE-1"
MODULE_ORDER = (
    "FrameCanonicalizer",
    "NearFieldGuard",
    "WaveProcess",
    "SignalJudge",
    "EnvironmentGate",
    "TargetSelector",
    "DistanceSolver",
    "StagePolicy",
    "Compensation",
    "Controller",
)
SAFETY_FALSE_FIELDS = (
    "command_sent",
    "device_connected",
    "slipway_moved",
    "capture_started",
    "production_database_written",
    "flash_written",
    "release_eligible",
)


def _json_call(function: Any, request: dict[str, Any]) -> dict[str, Any]:
    """公开 Web API 与页面一样只接收 JSON 文本。"""

    return function(
        None,
        json.dumps(request, ensure_ascii=False, separators=(",", ":")),
    )


def _assert_offline_safety(payload: dict[str, Any]) -> None:
    """离线门不得隐式连接设备、移动滑台、写库、写 Flash 或发布。"""

    for field in SAFETY_FALSE_FIELDS:
        assert payload.get(field) is False, f"{field} 未保持 false"


def _partition_manifest(
    source: dict[str, Any],
    *,
    role: str,
    suffix: str,
    mcu_uid: str,
    session_id: str,
    temperature_batch_id: str,
) -> dict[str, Any]:
    """从同一波形夹具生成角色在采集前冻结的独立三段事务。"""

    bundle = copy.deepcopy(source)
    truth_group_id = f"truth-t1-v1-{suffix}"
    repeat_id = f"repeat-t1-v1-{suffix}"
    bundle["dataset_role"] = role
    bundle["truth_group_id"] = truth_group_id
    bundle["repeat_id"] = repeat_id
    for index, slot in enumerate(bundle["slots"]):
        frame = slot["frame"]
        frame["dataset_role"] = role
        frame["truth_group_id"] = truth_group_id
        frame["repeat_id"] = repeat_id
        frame["capture_id"] = f"t1-v1-{suffix}-s{index}"
        frame["capture_sequence"] = 900 + index + (100 if role == "VALIDATE" else 0)
        frame["version"]["mcu_uid"] = mcu_uid
        frame["labels"].update(
            {
                "session_id": session_id,
                "temperature_batch_id": temperature_batch_id,
            }
        )
    return bundle


def _route_context(base: dict[str, Any], prefix: str) -> dict[str, Any]:
    context = copy.deepcopy(base)
    context["item_id"] = "UNIFIED_TOF_T1_V1_GATE_V1"
    context["manifest_id_prefix"] = prefix
    context["created_by"] = "pytest-t1-v1-trace-gate"
    return context


def _qualification_request() -> dict[str, Any]:
    """构造同 experiment、但四个隔离维度完全独立的 TRAIN/V1 请求。"""

    base = _build_request()
    source = base["bundle_manifests"][0]
    train = _partition_manifest(
        source,
        role="TRAIN",
        suffix="train",
        mcu_uid="mcu-t1-v1-train",
        session_id="session-t1-v1-train",
        temperature_batch_id="temperature-batch-t1-v1-train",
    )
    validate = _partition_manifest(
        source,
        role="VALIDATE",
        suffix="validate",
        mcu_uid="mcu-t1-v1-validate",
        session_id="session-t1-v1-validate",
        temperature_batch_id="temperature-batch-t1-v1-validate",
    )
    # experiment_id 故意保持相同：它只用于汇总，不是强制隔离维度。
    assert train["experiment_id"] == validate["experiment_id"]
    return {
        "schema_version": 1,
        "profile_snapshot_json": base["profile_snapshot_json"],
        "profile_identity": copy.deepcopy(base["profile_identity"]),
        "train": {
            "bundle_manifests": [train],
            "route_context": _route_context(base["route_context"], "TOF-T1-GATE"),
        },
        "validate": {
            "bundle_manifests": [validate],
            "route_context": _route_context(base["route_context"], "TOF-V1-GATE"),
        },
        "must_pass_anchors": [
            {
                "anchor_id": "TRAIN-10P-10M",
                "dataset_role": "TRAIN",
                "truth_mm": 10_000,
                "reflectance_percent": 10.0,
                "minimum_group_count": 1,
            },
            {
                "anchor_id": "VALIDATE-10P-10M",
                "dataset_role": "VALIDATE",
                "truth_mm": 10_000,
                "reflectance_percent": 10.0,
                "minimum_group_count": 1,
            },
        ],
    }


def _introduce_split_leakage(
    request: dict[str, Any], dimension: str
) -> None:
    """只破坏一个隔离维度，其他数据资格事实保持不变。"""

    train = request["train"]["bundle_manifests"][0]
    validate = request["validate"]["bundle_manifests"][0]
    if dimension == "truth_group_id":
        validate["truth_group_id"] = train["truth_group_id"]
        for slot in validate["slots"]:
            slot["frame"]["truth_group_id"] = train["truth_group_id"]
        return
    if dimension == "session_id":
        value = train["slots"][0]["frame"]["labels"]["session_id"]
        for slot in validate["slots"]:
            slot["frame"]["labels"]["session_id"] = value
        return
    if dimension == "device_id":
        value = train["slots"][0]["frame"]["version"]["mcu_uid"]
        for slot in validate["slots"]:
            slot["frame"]["version"]["mcu_uid"] = value
        return
    if dimension == "temperature_batch_id":
        value = train["slots"][0]["frame"]["labels"]["temperature_batch_id"]
        for slot in validate["slots"]:
            slot["frame"]["labels"]["temperature_batch_id"] = value
        return
    raise AssertionError(f"未知隔离维度: {dimension}")


def _firmware_envelope(dll_envelope: dict[str, Any]) -> dict[str, Any]:
    """只替换固件二进制身份；十模块事实保持逐字段等效。"""

    firmware = copy.deepcopy(dll_envelope)
    firmware["identity"]["binary_sha256"] = FIRMWARE_SHA256
    firmware["identity"]["build_id"] = FIRMWARE_BUILD_ID
    return firmware


def _trace_request(
    dll_envelope: dict[str, Any], firmware_envelope: dict[str, Any]
) -> dict[str, Any]:
    identity = dll_envelope["identity"]
    return {
        "schema_version": 1,
        "context": {
            "schema_version": 1,
            "frame_identity": identity["frame_identity"],
            "stage_id": identity["stage_id"],
            "profile_hash": identity["profile_hash"],
            "profile_version": identity["profile_version"],
            "public_dll_sha256": FIXED_PUBLIC_DLL_SHA256,
            "firmware_sha256": FIRMWARE_SHA256,
            "firmware_build_id": FIRMWARE_BUILD_ID,
            "abi_version": identity["abi_version"],
            "trace_schema_version": identity["trace_schema_version"],
        },
        "dll_trace": copy.deepcopy(dll_envelope),
        "firmware_trace": copy.deepcopy(firmware_envelope),
        "ignore_paths": [],
    }


def _alternate_sha(value: str) -> str:
    return ("A" if value != "A" * 64 else "B") * 64


def test_t1_v1_and_cross_end_trace_focused_integration_gate() -> None:
    """一次运行覆盖生产 DLL、资格隔离、Trace 精确比较和页面接线。"""

    from web_api import tof_platform_api

    html_path = ROOT / "web/pages/tof_training_platform.html"
    page_js = ROOT / "web/js/pages/tof_training_platform.js"
    api_js = ROOT / "web/js/api.js"
    html = html_path.read_text(encoding="utf-8")
    script = page_js.read_text(encoding="utf-8")
    api_script = api_js.read_text(encoding="utf-8")
    for element_id in (
        "tof-dataset-qualification-file",
        "tof-run-dataset-qualification",
        "tof-dataset-qualification-request",
        "tof-dataset-qualification-status",
        "tof-dataset-qualification-result",
        "tof-dll-trace-envelope-select",
        "tof-firmware-sha256",
        "tof-firmware-build-id",
        "tof-firmware-trace-file",
        "tof-use-auto-cross-end-trace",
        "tof-cross-end-trace-identity",
        "tof-cross-end-trace-blockers",
        "tof-cross-end-trace-request",
        "tof-run-cross-end-trace",
        "tof-cross-end-trace-status",
        "tof-cross-end-trace-result",
    ):
        assert f'id="{element_id}"' in html
        assert element_id in script
    assert "qualifyT1V1Datasets" in api_script
    assert "compareCrossEndTraces" in api_script
    assert "dll_trace_envelopes" in script
    assert "AUTO_PAIR_BLOCKED" in script

    node = shutil.which("node")
    assert node, "聚焦门缺少 Node.js，无法验证上位机脚本"
    for target in (page_js, api_js):
        checked = subprocess.run(
            [node, "--check", str(target)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert checked.returncode == 0, checked.stderr or checked.stdout

    # 真实固定公共 DLL 必须通过一键生产链自动给出逐帧十模块 envelope。
    one_click = _json_call(
        tof_platform_api.tof_platform_one_click_closure, _build_request()
    )
    assert one_click.get("success") is True, json.dumps(
        one_click, ensure_ascii=False, indent=2
    )
    replay = one_click["recursive_replay"]
    envelopes = replay.get("dll_trace_envelopes")
    assert isinstance(envelopes, list) and envelopes
    assert len(envelopes) == len(replay["frame_traces"])
    assert len(envelopes) == replay["trace"]["step_count"]
    for envelope in envelopes:
        assert envelope["schema_version"] == 1
        assert tuple(envelope["modules"]) == MODULE_ORDER
        assert set(envelope["identity"]) == {
            "frame_identity",
            "stage_id",
            "profile_hash",
            "profile_version",
            "binary_sha256",
            "build_id",
            "abi_version",
            "trace_schema_version",
        }
        assert envelope["identity"]["binary_sha256"] == FIXED_PUBLIC_DLL_SHA256
    _assert_offline_safety(one_click)

    # 合法 TRAIN/T1 与独立 VALIDATE/V1 只签发“数据可用”资格。
    qualification_request = _qualification_request()
    qualification = _json_call(
        tof_platform_api.tof_platform_qualify_t1_v1_datasets,
        qualification_request,
    )
    assert qualification.get("success") is True, json.dumps(
        qualification, ensure_ascii=False, indent=2
    )
    assert qualification["status"] == "T1_V1_QUALIFIED"
    assert qualification["qualification"] == {
        "T1": "DATA_QUALIFIED",
        "V1": "DATA_QUALIFIED",
        "F1": "NOT_RUN",
    }
    experiment_split = qualification["split_isolation"]["experiment_id"]
    assert experiment_split["overlap"]
    for coverage in qualification["must_pass_coverage"]:
        assert coverage["data_coverage"] == "COVERED"
        assert coverage["algorithm_pass"] == "NOT_EVALUATED"
    _assert_offline_safety(qualification)

    # 四个冻结隔离维度任一泄漏都必须失败；experiment_id 不在此列表。
    for dimension in (
        "truth_group_id",
        "session_id",
        "device_id",
        "temperature_batch_id",
    ):
        leaking = _qualification_request()
        _introduce_split_leakage(leaking, dimension)
        blocked = _json_call(
            tof_platform_api.tof_platform_qualify_t1_v1_datasets, leaking
        )
        assert blocked.get("success") is False
        assert blocked.get("status") == "BLOCKED"
        assert any(
            item.get("code") == "TRAIN_VALIDATE_LEAKAGE"
            and item.get("field") == dimension
            for item in blocked.get("blockers", [])
        )
        _assert_offline_safety(blocked)

    # 复制 DLL 事实并只换固件身份，证明精确比较的 PASS 控制路径。
    dll_envelope = copy.deepcopy(envelopes[0])
    firmware_envelope = _firmware_envelope(dll_envelope)
    trace_request = _trace_request(dll_envelope, firmware_envelope)
    matched = _json_call(
        tof_platform_api.tof_platform_compare_cross_end_traces,
        trace_request,
    )
    assert matched.get("success") is True, json.dumps(
        matched, ensure_ascii=False, indent=2
    )
    assert matched["status"] == "CROSS_END_TRACE_MATCH"
    assert matched["mismatch_count"] == 0
    assert matched["first_mismatch_module"] is None
    assert [item["module"] for item in matched["module_results"]] == list(
        MODULE_ORDER
    )
    _assert_offline_safety(matched)

    # SignalJudge 单字段变化必须把首错精确定位到 SignalJudge。
    mismatched_request = copy.deepcopy(trace_request)
    signal = mismatched_request["firmware_trace"]["modules"]["SignalJudge"]
    signal["status"] = int(signal["status"]) + 1
    mismatched = _json_call(
        tof_platform_api.tof_platform_compare_cross_end_traces,
        mismatched_request,
    )
    assert mismatched.get("success") is False
    assert mismatched["status"] == "CROSS_END_TRACE_MISMATCH"
    assert mismatched["first_mismatch_module"] == "SignalJudge"
    assert mismatched["mismatch_count"] == 1
    _assert_offline_safety(mismatched)

    # 身份/schema 冲突必须在模块内容比较前拒绝，不能降级成普通 mismatch。
    identity_conflicts: list[dict[str, Any]] = []
    conflict = copy.deepcopy(trace_request)
    conflict["firmware_trace"]["identity"]["frame_identity"] += "-DIFF"
    identity_conflicts.append(conflict)
    conflict = copy.deepcopy(trace_request)
    current = conflict["firmware_trace"]["identity"]["profile_hash"]
    conflict["firmware_trace"]["identity"]["profile_hash"] = _alternate_sha(current)
    identity_conflicts.append(conflict)
    conflict = copy.deepcopy(trace_request)
    conflict["firmware_trace"]["schema_version"] += 1
    identity_conflicts.append(conflict)
    conflict = copy.deepcopy(trace_request)
    current = conflict["dll_trace"]["identity"]["binary_sha256"]
    conflict["dll_trace"]["identity"]["binary_sha256"] = _alternate_sha(current)
    identity_conflicts.append(conflict)
    conflict = copy.deepcopy(trace_request)
    current = conflict["firmware_trace"]["identity"]["binary_sha256"]
    conflict["firmware_trace"]["identity"]["binary_sha256"] = _alternate_sha(current)
    identity_conflicts.append(conflict)

    for conflict in identity_conflicts:
        blocked = _json_call(
            tof_platform_api.tof_platform_compare_cross_end_traces, conflict
        )
        assert blocked.get("success") is False
        assert blocked.get("status") == "BLOCKED"
        assert blocked.get("qualification", {}).get("cross_end_trace") == "NOT_RUN"
        assert "mismatch_count" not in blocked
        _assert_offline_safety(blocked)

