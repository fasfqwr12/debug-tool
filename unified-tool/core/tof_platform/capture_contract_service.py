"""统一 ToF 三段采集契约的只读状态服务。

服务只说明采集链已经实现到哪里、正式 T1 还缺哪些权威输入，不连接设备、
不生成 Profile、不写数据库，也不把 Profile 设定值伪装成现场实际观测值。
"""

from __future__ import annotations

from typing import Any

from .capture_cycle_context import (
    adapt_frozen_capture_cycle,
    bind_stage_payload,
    freeze_capture_cycle,
)
from .capture_transaction_store import CaptureTransactionStore
from .slipway_capture_adapter import adapt_slipway_stage_cycle
from .profile_snapshot_service import validate_profile_snapshot_payload


CAPTURE_CONTRACT_SCHEMA_VERSION = 1


def capture_contract_status() -> dict[str, Any]:
    """返回可供工作台显示的真实实现状态和正式采集阻塞项。"""

    implementation = {
        "freeze_before_s0": callable(freeze_capture_cycle),
        "bind_stage_result": callable(bind_stage_payload),
        "strict_three_stage_adapter": callable(adapt_slipway_stage_cycle),
        "frozen_cycle_adapter": callable(adapt_frozen_capture_cycle),
        "atomic_transaction_store": callable(
            getattr(CaptureTransactionStore, "log_capture_group", None)
        ),
        "profile_snapshot_validator": callable(validate_profile_snapshot_payload),
    }
    code_ready = all(implementation.values())
    blockers = [
        {
            "code": "AUTHORITATIVE_PROFILE_NOT_SELECTED",
            "detail": "离线 Profile 校验入口已就绪，但采集配方尚未选择并绑定一份外部 SHA 已复验的 Profile",
        },
        {
            "code": "DEVICE_VERSION_CHAIN_NOT_SYNCED",
            "detail": "尚未从真实 MCU/FPGA/协议同步完整 VersionChain",
        },
        {
            "code": "SLIPWAY_ACTUAL_OBSERVATIONS_NOT_BOUND",
            "detail": "现有 legacy_wave 尚未显式返回实际累加、实际频率Hz和完整采集身份",
        },
        {
            "code": "LIVE_CAPTURE_NOT_AUTHORIZED",
            "detail": "当前切片未获授权连接设备或执行真实三段采集",
        },
    ]
    flow = [
        {
            "step": 1,
            "name": "S0前冻结配方",
            "implementation": "READY" if implementation["freeze_before_s0"] else "MISSING",
            "runtime": "BLOCKED_BY_AUTHORITY",
            "output": "CaptureCycleContext + S0/S1/S2 CaptureStagePlan",
        },
        {
            "step": 2,
            "name": "强制采集S0/S1/S2",
            "implementation": "NOT_CONNECTED",
            "runtime": "NOT_RUN",
            "output": "三段实际观测载荷",
        },
        {
            "step": 3,
            "name": "绑定并严格适配",
            "implementation": "READY" if implementation["frozen_cycle_adapter"] else "MISSING",
            "runtime": "WAITING_FOR_PAYLOADS",
            "output": "FrameBundleRecord或逐字段补采清单",
        },
        {
            "step": 4,
            "name": "准入与原子保存",
            "implementation": "READY" if implementation["atomic_transaction_store"] else "MISSING",
            "runtime": "T1_NOT_CREATED",
            "output": "T1候选事务及准入报告",
        },
    ]
    return {
        "success": True,
        "schema_version": CAPTURE_CONTRACT_SCHEMA_VERSION,
        "operation": "CAPTURE_CONTRACT_PREFLIGHT",
        "status": "IMPLEMENTATION_READY_INPUTS_BLOCKED" if code_ready else "IMPLEMENTATION_INCOMPLETE",
        "implementation": implementation,
        "flow": flow,
        "frozen_before_s0_fields": [
            "experiment_id",
            "recipe_id",
            "truth_group_id",
            "repeat_id",
            "dataset_role",
            "hardware_param_set_id",
            "profile_hash",
            "VersionChain",
            "StageConfig[S0/S1/S2]",
            "truth_mm",
            "reflectance_percent",
            "temperature_millic",
            "range_mode/target_mode/environment_mode",
            "waveform_semantics",
            "metadata_prefix_layout",
        ],
        "required_actual_stage_fields": [
            "success",
            "actual_accumulation",
            "actual_frequency_hz（调频必填）",
            "actual_frequency_control_code或freq_raw",
            "wave_format=u16be_b64",
            "wave_b64",
            "wave_count",
            "acquisition_complete=true",
        ],
        "blockers": blockers,
        "read_only": True,
        "device_connected": False,
        "capture_started": False,
        "database_written": False,
        "release_eligible": False,
        "qualification": {"T1": "NOT_CREATED", "V1": "NOT_RUN", "F1": "NOT_RUN"},
    }


__all__ = ["CAPTURE_CONTRACT_SCHEMA_VERSION", "capture_contract_status"]
