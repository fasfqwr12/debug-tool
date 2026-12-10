"""统一 ToF 六环节训练依赖与插件契约。

本模块只冻结训练顺序、输入输出和实现状态，不复制公共 C 算法。现阶段
STP1 阶段策略训练器与整体公共 DLL 回放已有生产入口；其他训练器保留
稳定插件位并明确 IMPLEMENTATION_MISSING，禁止用占位结果伪造 Delta。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from importlib import import_module
from types import MappingProxyType
from typing import Any, Mapping


TRAINING_WORKFLOW_SCHEMA_VERSION = 1


class TrainingStepId(str, Enum):
    NEAR_FIELD = "near-field"
    SIGNAL_JUDGE = "signal-judge"
    STAGE_POLICY = "stage-policy"
    DISTANCE_MODEL = "distance-model"
    COMPENSATION = "compensation"
    REGRESSION_RELEASE = "regression-release"


class TrainingImplementation(str, Enum):
    IMPLEMENTED = "IMPLEMENTED"
    IMPLEMENTATION_MISSING = "IMPLEMENTATION_MISSING"


@dataclass(frozen=True, slots=True)
class TrainingStepContract:
    step_id: TrainingStepId
    label: str
    dependencies: tuple[TrainingStepId, ...]
    required_roles: tuple[str, ...]
    required_fields: tuple[str, ...]
    profile_sections: tuple[str, ...]
    delta_kind: str
    replay_gate: str
    implementation: TrainingImplementation
    implementation_ref: str

    def as_manifest(self) -> Mapping[str, Any]:
        return MappingProxyType(
            {
                "step_id": self.step_id.value,
                "label": self.label,
                "dependencies": tuple(item.value for item in self.dependencies),
                "required_roles": self.required_roles,
                "required_fields": self.required_fields,
                "profile_sections": self.profile_sections,
                "delta_kind": self.delta_kind,
                "replay_gate": self.replay_gate,
                "implementation": self.implementation.value,
                "implementation_ref": self.implementation_ref,
            }
        )


TRAINING_STEPS = (
    TrainingStepContract(
        TrainingStepId.NEAR_FIELD,
        "盲区/近端保护",
        (),
        ("TRAIN", "VALIDATE"),
        ("S0/S1/S2 wave", "truth_mm", "near-field scene label", "StageConfig", "Profile identity"),
        ("STAGE_RUNTIME", "NEAR_FIELD"),
        "NEAR_FIELD_DELTA",
        "NearFieldGuard replay + independent V1",
        TrainingImplementation.IMPLEMENTATION_MISSING,
        "core.tof_platform.near_field_training_service",
    ),
    TrainingStepContract(
        TrainingStepId.SIGNAL_JUDGE,
        "信号判别",
        (TrainingStepId.NEAR_FIELD,),
        ("TRAIN", "VALIDATE"),
        ("candidate features", "truth/noise/saturation/environment label", "feature_schema_version"),
        ("WAVE_PROCESS", "SIGNAL_JUDGE", "ENVIRONMENT", "STAGE_FEATURES"),
        "SIGNAL_JUDGE_ENVIRONMENT_DELTA",
        "SignalJudge + EnvironmentGate replay + independent V1",
        TrainingImplementation.IMPLEMENTATION_MISSING,
        "core.tof_platform.signal_judge_training_service",
    ),
    TrainingStepContract(
        TrainingStepId.STAGE_POLICY,
        "分段策略",
        (TrainingStepId.SIGNAL_JUDGE,),
        ("TRAIN", "VALIDATE"),
        ("native policy observations", "controlled labels", "five feature axes", "same-group S0/S1/S2"),
        ("STAGE_POLICY", "ACCUMULATION", "REFINE", "STAGE_FEATURES"),
        "STAGE_POLICY_STP1_DELTA",
        "public tof_decide_stage + RangeController replay",
        TrainingImplementation.IMPLEMENTED,
        "core.tof_platform.training_service.search_stage_policy",
    ),
    TrainingStepContract(
        TrainingStepId.DISTANCE_MODEL,
        "精度拟合（普通/饱和）",
        (TrainingStepId.STAGE_POLICY,),
        ("TRAIN", "VALIDATE"),
        ("truth_mm", "selected candidate", "normal/saturated class", "product/stage/model feature key"),
        ("REFINE", "STAGE_FEATURES", "MODELS"),
        "NORMAL_AND_SATURATED_MODEL_DELTA",
        "DistanceSolver coverage/valid/range + independent V1",
        TrainingImplementation.IMPLEMENTATION_MISSING,
        "core.tof_platform.distance_model_training_service",
    ),
    TrainingStepContract(
        TrainingStepId.COMPENSATION,
        "温度/电压补偿",
        (TrainingStepId.DISTANCE_MODEL,),
        ("TRAIN", "VALIDATE"),
        ("temperature/voltage grid", "base model identity", "base distance", "truth_mm"),
        ("STAGE_RUNTIME", "COMPENSATION"),
        "COMPENSATION_DELTA",
        "compensation domain replay + independent V1",
        TrainingImplementation.IMPLEMENTATION_MISSING,
        "core.tof_platform.compensation_training_service",
    ),
    TrainingStepContract(
        TrainingStepId.REGRESSION_RELEASE,
        "整体回归与发布",
        (TrainingStepId.COMPENSATION,),
        ("TRAIN", "VALIDATE", "FINAL_TEST"),
        ("frozen Profile/Delta", "AdmissionArtifact", "DatasetManifest v2", "cross-end Trace", "F1 authorization evidence"),
        ("ALL_FROZEN_SECTIONS", "MODELS"),
        "FROZEN_DELTA_SET",
        "complete S0/S1/S2 DLL replay + cross-end Trace + authorized F1",
        TrainingImplementation.IMPLEMENTED,
        "core.tof_platform.software_closure_service.run_admitted_software_replay",
    ),
)

_STEP_MAP = MappingProxyType({item.step_id: item for item in TRAINING_STEPS})

_PRODUCTION_RUNNERS = MappingProxyType(
    {
        TrainingStepId.NEAR_FIELD: (
            "core.tof_platform.near_field_training_service",
            "run_near_field_training",
        ),
        TrainingStepId.SIGNAL_JUDGE: (
            "core.tof_platform.signal_judge_training_service",
            "run_signal_judge_training",
        ),
        TrainingStepId.DISTANCE_MODEL: (
            "core.tof_platform.distance_model_training_service",
            "run_distance_model_training",
        ),
        TrainingStepId.COMPENSATION: (
            "core.tof_platform.compensation_training_service",
            "run_compensation_training",
        ),
    }
)


def _effective_implementation(
    contract: TrainingStepContract,
) -> TrainingImplementation:
    """按生产导出判断实现状态，避免模块落盘后文档常量仍显示缺失。"""

    if contract.implementation is TrainingImplementation.IMPLEMENTED:
        return TrainingImplementation.IMPLEMENTED
    target = _PRODUCTION_RUNNERS.get(contract.step_id)
    if target is None:
        return TrainingImplementation.IMPLEMENTATION_MISSING
    module_name, runner_name = target
    try:
        runner = getattr(import_module(module_name), runner_name)
    except (ImportError, AttributeError):
        return TrainingImplementation.IMPLEMENTATION_MISSING
    return (
        TrainingImplementation.IMPLEMENTED
        if callable(runner)
        else TrainingImplementation.IMPLEMENTATION_MISSING
    )


def _runtime_step_manifest(contract: TrainingStepContract) -> dict[str, Any]:
    """输出当前工作树真实能力，不把静态讨论状态冒充运行事实。"""

    manifest = dict(contract.as_manifest())
    manifest["implementation"] = _effective_implementation(contract).value
    return manifest


def training_workflow_manifest() -> dict[str, Any]:
    return {
        "schema_version": TRAINING_WORKFLOW_SCHEMA_VERSION,
        "step_order": [item.step_id.value for item in TRAINING_STEPS],
        "steps": [_runtime_step_manifest(item) for item in TRAINING_STEPS],
        "release_requirements": [
            "real T1 training evidence",
            "isolated V1 validation evidence",
            "cross-end Trace consistency",
            "authorized F1 system evidence",
        ],
    }


def read_training_workflow(
    request: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """只读计算缺口；JSON 声明不能转化为可信训练或发布证明。"""

    request = {} if request is None else request
    if not isinstance(request, Mapping):
        raise TypeError("request 必须是对象")
    roles = {str(value).upper() for value in request.get("dataset_roles", ())}
    sections = {str(value).upper() for value in request.get("profile_sections", ())}
    rows: list[dict[str, Any]] = []
    previous_unclosed: list[str] = []
    for contract in TRAINING_STEPS:
        implementation = _effective_implementation(contract)
        missing_roles = [role for role in contract.required_roles if role not in roles]
        missing_sections = [
            section
            for section in contract.profile_sections
            if section not in {"ALL_FROZEN_SECTIONS", "MODELS"}
            and section.upper() not in sections
        ]
        blockers: list[dict[str, str]] = []
        if implementation is TrainingImplementation.IMPLEMENTATION_MISSING:
            blockers.append(
                {"code": "IMPLEMENTATION_MISSING", "detail": contract.implementation_ref}
            )
        blockers.extend(
            {"code": "DATA_ROLE_MISSING", "detail": role} for role in missing_roles
        )
        blockers.extend(
            {"code": "PROFILE_SECTION_MISSING", "detail": section}
            for section in missing_sections
        )
        blockers.extend(
            {"code": "DEPENDENCY_BLOCKED", "detail": step_id}
            for step_id in previous_unclosed
        )
        if blockers:
            previous_unclosed.append(contract.step_id.value)
        if implementation is TrainingImplementation.IMPLEMENTATION_MISSING:
            status = "IMPLEMENTATION_MISSING"
        elif previous_unclosed and contract.step_id.value in previous_unclosed:
            status = "DEPENDENCY_OR_INPUT_BLOCKED"
        else:
            status = "READY_FOR_TYPED_SERVICE_CALL"
        rows.append(
            {
                **_runtime_step_manifest(contract),
                "status": status,
                "input_integrity": {
                    "declared_roles": sorted(roles),
                    "missing_roles": missing_roles,
                    "missing_profile_sections": missing_sections,
                    "required_fields": list(contract.required_fields),
                    "typed_evidence_verified": False,
                },
                "candidate_delta": {
                    "kind": contract.delta_kind,
                    "status": "NOT_GENERATED",
                },
                "replay_result": {"status": "NOT_RUN", "gate": contract.replay_gate},
                "blockers": blockers,
                "release_eligible": False,
            }
        )
    return {
        "success": True,
        "schema_version": TRAINING_WORKFLOW_SCHEMA_VERSION,
        "status": "WORKFLOW_BLOCKED_UNTIL_IMPLEMENTATIONS_AND_REAL_EVIDENCE",
        "workflow": training_workflow_manifest(),
        "steps": rows,
        "qualification": {"T1": "UNVERIFIED", "V1": "NOT_RUN", "F1": "NOT_RUN"},
        "release_eligible": False,
    }


def training_step_contract(step_id: str | TrainingStepId) -> TrainingStepContract:
    try:
        key = TrainingStepId(step_id)
    except (TypeError, ValueError) as exc:
        raise KeyError(f"未知训练步骤: {step_id}") from exc
    return _STEP_MAP[key]


__all__ = [
    "TRAINING_STEPS",
    "TRAINING_WORKFLOW_SCHEMA_VERSION",
    "TrainingImplementation",
    "TrainingStepContract",
    "TrainingStepId",
    "read_training_workflow",
    "training_step_contract",
    "training_workflow_manifest",
]
