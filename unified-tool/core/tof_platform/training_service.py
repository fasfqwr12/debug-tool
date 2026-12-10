"""统一 ToF 的确定性 STP1 阶段策略训练服务。

本模块只闭环一个受控纵向切片：消费真实公共 C StagePipeline 产生的
TofStagePolicyInput，使用独立显式标签评价有限整数 Q16 候选，调用真实
tof_decide_stage 取得动作，并生成不可变、不可发布的目标阶段 STP1 Delta。

它不训练波形处理、信号判定、拟合或补偿，不签发 T1/V1/F1 与 G0～G8
证据，也不连接设备、数据库或 Flash。旧 i2/J58 动作只能作为比较元数据，
绝不能成为训练标签。
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import zlib
from dataclasses import dataclass, field
from enum import Enum, IntEnum
from typing import Any, Mapping

from . import abi12
from .frame_contract import StageId
from .profile_binding import (
    bind_stage_policy_delta,
    runtime_profile_graph_sha256,
    stage_policy_runtime_sha256,
)
from .profile_contract import (
    FEATURE_FREQUENCY_POSITION,
    FEATURE_SNR,
    FEATURE_STABILITY,
    FEATURE_STRENGTH,
    FEATURE_WIDTH_ENERGY,
    KNOWN_FEATURE_MASK,
    Abi12BaselineIdentity,
    CanonicalBlock,
    ContractVersions,
    ProductMode,
    ProfileProvenanceScope,
    ProfileReleasePolicy,
    StagePolicyStp1DeltaPackage,
)


TRAINING_SERVICE_SCHEMA_VERSION = 1
STAGE_POLICY_PARAMETER_SCHEMA_VERSION = 1
STAGE_POLICY_PARAMETER_SECTION_ID = 0x53545031
STAGE_POLICY_ID_LINEAR_V1 = 1
STAGE_POLICY_VERSION_LINEAR_V1 = 1
Q16_ONE = 1 << 16
STP1_COMMON_REQUIRED_FEATURE_MASK = FEATURE_STRENGTH
MAX_STAGE_POLICY_SEARCH_CANDIDATES = 4096
STAGE_POLICY_COST_RECIPE_SCHEMA_VERSION = 1
SYNTHETIC_EVIDENCE_SCOPE = "SYNTHETIC"
SYNTHETIC_CLAIM_SCOPE = "CONTROL_AND_INTERFACE_ONLY"
H1_EVIDENCE_SCOPE = "H1_DIAGNOSTIC_ONLY"
H1_CLAIM_SCOPE = "DIAGNOSTIC_ONLY"
_ALLOWED_EVIDENCE_CLAIMS = frozenset(
    (
        (SYNTHETIC_EVIDENCE_SCOPE, SYNTHETIC_CLAIM_SCOPE),
        (H1_EVIDENCE_SCOPE, H1_CLAIM_SCOPE),
    )
)

_OBSERVATION_PROOF = object()
_POLICY_PAYLOAD_FIELDS = (
    "policy_id",
    "policy_version",
    "feature_schema_version",
    "required_feature_mask",
    "optional_feature_mask",
    "strength_weight_q16",
    "snr_weight_q16",
    "width_weight_q16",
    "frequency_weight_q16",
    "stability_weight_q16",
    "bias_q16",
    "accept_threshold_q16",
    "s0_goto_s1_threshold_q16",
    "ambiguity_margin_q16",
)


class TrainingReasonCode(str, Enum):
    """与现行训练规范第 21.9 节一致的顶层原因码。"""

    TRAIN_OK = "STP1_TRAIN_OK"
    INPUT_REJECTED = "STP1_INPUT_REJECTED"
    LABEL_REJECTED = "STP1_LABEL_REJECTED"
    CANDIDATE_REJECTED = "STP1_CANDIDATE_REJECTED"
    HARD_CONSTRAINT_FAILED = "STP1_HARD_CONSTRAINT_FAILED"
    MUST_PASS_FAILED = "STP1_MUST_PASS_FAILED"
    HARDWARE_GAP = "STP1_HARDWARE_GAP"
    NO_FEASIBLE_PROFILE = "STP1_NO_FEASIBLE_PROFILE"


class StagePolicyTrainingError(ValueError):
    """输入、标签或搜索空间不满足冻结契约时的 fail-closed 异常。"""

    def __init__(self, reason_code: TrainingReasonCode, detail: str) -> None:
        self.reason_code = TrainingReasonCode(reason_code)
        self.detail = str(detail)
        super().__init__(f"{self.reason_code.value}: {self.detail}")


class StagePolicyAction(IntEnum):
    """数值与公共 C 的 tof_stage_action_t 完全一致。"""

    NONE = 0
    ACCEPT = 1
    RETRY_S0 = 2
    RETRY_S1 = 3
    RETRY_S2 = 4
    GOTO_S1 = 5
    GOTO_S2 = 6
    NO_TARGET = 7
    ERROR = 255


class PolicyLabelKind(str, Enum):
    ACTION = "ACTION"
    HARDWARE_GAP = "HARDWARE_GAP"


class PolicyLabelSource(str, Enum):
    CONTROLLED_SCENE_FACTS = "CONTROLLED_SCENE_FACTS"


class TrainingStatus(str, Enum):
    SUCCESS = "SUCCESS"
    HARDWARE_GAP = "HARDWARE_GAP"
    NO_FEASIBLE_PROFILE = "NO_FEASIBLE_PROFILE"


def _validate_evidence_claim_scope(
    evidence_scope: str,
    claim_scope: str,
    reason_code: TrainingReasonCode,
) -> None:
    """只允许合成烟测或历史 H1 诊断，两者都不形成发布证据。"""

    if (evidence_scope, claim_scope) not in _ALLOWED_EVIDENCE_CLAIMS:
        raise _reject(
            reason_code,
            "STP1 只支持 SYNTHETIC/CONTROL_AND_INTERFACE_ONLY 或 "
            "H1_DIAGNOSTIC_ONLY/DIAGNOSTIC_ONLY",
        )


_LEGAL_ACTIONS: Mapping[StageId, frozenset[StagePolicyAction]] = {
    StageId.S0: frozenset(
        (
            StagePolicyAction.ACCEPT,
            StagePolicyAction.RETRY_S0,
            StagePolicyAction.GOTO_S1,
            StagePolicyAction.GOTO_S2,
        )
    ),
    StageId.S1: frozenset(
        (
            StagePolicyAction.ACCEPT,
            StagePolicyAction.RETRY_S1,
            StagePolicyAction.GOTO_S2,
        )
    ),
    StageId.S2: frozenset(
        (
            StagePolicyAction.ACCEPT,
            StagePolicyAction.RETRY_S2,
            StagePolicyAction.NO_TARGET,
        )
    ),
}

def _reject(reason: TrainingReasonCode, detail: str) -> StagePolicyTrainingError:
    return StagePolicyTrainingError(reason, detail)


def _require_text(name: str, value: Any, reason: TrainingReasonCode) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _reject(reason, f"{name} 不能为空")
    return value.strip()


def _require_int(
    name: str,
    value: Any,
    minimum: int,
    maximum: int,
    reason: TrainingReasonCode = TrainingReasonCode.CANDIDATE_REJECTED,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _reject(reason, f"{name} 必须是整数")
    if value < minimum or value > maximum:
        raise _reject(reason, f"{name} 超出 {minimum}..{maximum}")
    return value


def _normalize_sha256(
    name: str,
    value: Any,
    reason: TrainingReasonCode = TrainingReasonCode.INPUT_REJECTED,
) -> str:
    if not isinstance(value, str):
        raise _reject(reason, f"{name} 必须是 SHA-256 文本")
    normalized = value.strip().upper()
    if (
        len(normalized) != 64
        or set(normalized) == {"0"}
        or any(char not in "0123456789ABCDEF" for char in normalized)
    ):
        raise _reject(
            reason,
            f"{name} 必须是非零 64 位十六进制 SHA-256",
        )
    return normalized


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256_manifest(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest().upper()


@dataclass(frozen=True, slots=True)
class StagePolicyCostRecipe:
    """阶段动作成本的唯一版本化来源；标签只能声明与本配方一致的成本。"""

    recipe_id: str
    accept_cost: int
    retry_cost: int
    goto_s1_cost: int
    goto_s2_cost: int
    no_target_cost: int
    invalid_action_cost: int
    schema_version: int = STAGE_POLICY_COST_RECIPE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "recipe_id",
            _require_text(
                "cost_recipe.recipe_id",
                self.recipe_id,
                TrainingReasonCode.LABEL_REJECTED,
            ),
        )
        if self.schema_version != STAGE_POLICY_COST_RECIPE_SCHEMA_VERSION:
            raise _reject(
                TrainingReasonCode.LABEL_REJECTED,
                f"cost recipe schema 必须为 {STAGE_POLICY_COST_RECIPE_SCHEMA_VERSION}",
            )
        for name in (
            "accept_cost",
            "retry_cost",
            "goto_s1_cost",
            "goto_s2_cost",
            "no_target_cost",
            "invalid_action_cost",
        ):
            _require_int(
                f"cost_recipe.{name}",
                getattr(self, name),
                0,
                0x7FFFFFFF,
                TrainingReasonCode.LABEL_REJECTED,
            )

    def cost_for(self, action: StagePolicyAction) -> int:
        """按公共动作枚举返回唯一成本，不保留第二套隐藏映射。"""

        action = StagePolicyAction(action)
        if action is StagePolicyAction.ACCEPT:
            return self.accept_cost
        if action in (
            StagePolicyAction.RETRY_S0,
            StagePolicyAction.RETRY_S1,
            StagePolicyAction.RETRY_S2,
        ):
            return self.retry_cost
        if action is StagePolicyAction.GOTO_S1:
            return self.goto_s1_cost
        if action is StagePolicyAction.GOTO_S2:
            return self.goto_s2_cost
        if action is StagePolicyAction.NO_TARGET:
            return self.no_target_cost
        return self.invalid_action_cost

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            "schema_version": self.schema_version,
            "recipe_id": self.recipe_id,
            "accept_cost": self.accept_cost,
            "retry_cost": self.retry_cost,
            "goto_s1_cost": self.goto_s1_cost,
            "goto_s2_cost": self.goto_s2_cost,
            "no_target_cost": self.no_target_cost,
            "invalid_action_cost": self.invalid_action_cost,
        }

    @property
    def canonical_sha256(self) -> str:
        return _sha256_manifest(self.as_manifest())


DEFAULT_STAGE_POLICY_COST_RECIPE = StagePolicyCostRecipe(
    recipe_id="STP1_ACTION_COST_V1",
    accept_cost=0,
    retry_cost=1,
    goto_s1_cost=2,
    goto_s2_cost=3,
    no_target_cost=4,
    invalid_action_cost=0x7FFFFFFF,
)


def _structure_bytes(value: ctypes.Structure) -> bytes:
    return ctypes.string_at(ctypes.byref(value), ctypes.sizeof(value))


@dataclass(frozen=True, slots=True)
class ControlledPolicyFacts:
    """独立于旧策略输出的七项离线事实。"""

    near_guard_pass: bool
    signal_valid: bool
    target_identity_correct: bool
    model_covered: bool
    distance_quality_pass: bool
    repeat_stable: bool
    stage_cost: int

    def __post_init__(self) -> None:
        for name in (
            "near_guard_pass",
            "signal_valid",
            "target_identity_correct",
            "model_covered",
            "distance_quality_pass",
            "repeat_stable",
        ):
            if not isinstance(getattr(self, name), bool):
                raise _reject(
                    TrainingReasonCode.LABEL_REJECTED,
                    f"{name} 必须是显式布尔事实",
                )
        _require_int(
            "stage_cost",
            self.stage_cost,
            0,
            0x7FFFFFFF,
            TrainingReasonCode.LABEL_REJECTED,
        )

    @property
    def accepts_current_stage(self) -> bool:
        return all(
            (
                self.near_guard_pass,
                self.signal_valid,
                self.target_identity_correct,
                self.model_covered,
                self.distance_quality_pass,
                self.repeat_stable,
            )
        )

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            "near_guard_pass": self.near_guard_pass,
            "signal_valid": self.signal_valid,
            "target_identity_correct": self.target_identity_correct,
            "model_covered": self.model_covered,
            "distance_quality_pass": self.distance_quality_pass,
            "repeat_stable": self.repeat_stable,
            "stage_cost": self.stage_cost,
        }


@dataclass(frozen=True, slots=True)
class ExplicitStagePolicyLabel:
    """受控事实形成的标签；旧策略动作仅可保留为比较元数据。"""

    sample_id: str
    training_item_id: str
    recipe_sha256: str
    truth_group_id: str
    capture_id: str
    stage_id: StageId
    stage_config_hash: str
    observation_sha256: str
    native_pipeline_proof_sha256: str
    facts: ControlledPolicyFacts
    expected_action: StagePolicyAction | None = None
    kind: PolicyLabelKind = PolicyLabelKind.ACTION
    known_target: bool = True
    must_pass: bool = True
    source: PolicyLabelSource = PolicyLabelSource.CONTROLLED_SCENE_FACTS
    baseline_action_for_comparison: StagePolicyAction | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "sample_id",
            _require_text("sample_id", self.sample_id, TrainingReasonCode.LABEL_REJECTED),
        )
        for name in ("training_item_id", "truth_group_id", "capture_id"):
            object.__setattr__(
                self,
                name,
                _require_text(name, getattr(self, name), TrainingReasonCode.LABEL_REJECTED),
            )
        try:
            object.__setattr__(self, "stage_id", StageId(self.stage_id))
        except (TypeError, ValueError) as exc:
            raise _reject(TrainingReasonCode.LABEL_REJECTED, "标签 stage_id 非法") from exc
        for name in (
            "recipe_sha256",
            "stage_config_hash",
            "observation_sha256",
            "native_pipeline_proof_sha256",
        ):
            object.__setattr__(
                self,
                name,
                _normalize_sha256(
                    name, getattr(self, name), TrainingReasonCode.LABEL_REJECTED
                ),
            )
        if not isinstance(self.facts, ControlledPolicyFacts):
            raise _reject(
                TrainingReasonCode.LABEL_REJECTED,
                "facts 必须是 ControlledPolicyFacts",
            )
        try:
            object.__setattr__(self, "kind", PolicyLabelKind(self.kind))
            object.__setattr__(self, "source", PolicyLabelSource(self.source))
        except (TypeError, ValueError) as exc:
            raise _reject(
                TrainingReasonCode.LABEL_REJECTED,
                "标签来源必须是 CONTROLLED_SCENE_FACTS，禁止旧策略自标注",
            ) from exc
        if not isinstance(self.known_target, bool) or not isinstance(self.must_pass, bool):
            raise _reject(
                TrainingReasonCode.LABEL_REJECTED,
                "known_target 和 must_pass 必须是显式布尔值",
            )
        if self.baseline_action_for_comparison is not None:
            try:
                object.__setattr__(
                    self,
                    "baseline_action_for_comparison",
                    StagePolicyAction(self.baseline_action_for_comparison),
                )
            except (TypeError, ValueError) as exc:
                raise _reject(
                    TrainingReasonCode.LABEL_REJECTED,
                    "baseline_action_for_comparison 非法",
                ) from exc
        if self.kind is PolicyLabelKind.HARDWARE_GAP:
            if not self.known_target or self.expected_action is not None:
                raise _reject(
                    TrainingReasonCode.LABEL_REJECTED,
                    "HARDWARE_GAP 必须表示已知目标且不得伪装成在线动作",
                )
            if self.facts.accepts_current_stage:
                raise _reject(
                    TrainingReasonCode.LABEL_REJECTED,
                    "当前阶段已满足接受事实时不得标记 HARDWARE_GAP",
                )
            if not self.must_pass:
                raise _reject(
                    TrainingReasonCode.LABEL_REJECTED,
                    "HARDWARE_GAP 必须是 must-pass 硬缺口，不能由可选样本升级",
                )
            return
        if self.expected_action is None:
            raise _reject(
                TrainingReasonCode.LABEL_REJECTED,
                "ACTION 标签必须给出 expected_action",
            )
        try:
            action = StagePolicyAction(self.expected_action)
        except (TypeError, ValueError) as exc:
            raise _reject(
                TrainingReasonCode.LABEL_REJECTED,
                f"非法 expected_action: {self.expected_action}",
            ) from exc
        object.__setattr__(self, "expected_action", action)
        if action is StagePolicyAction.ACCEPT and not self.facts.accepts_current_stage:
            raise _reject(
                TrainingReasonCode.LABEL_REJECTED,
                "ACCEPT 标签必须同时满足近端、判真、身份、模型、精度和稳定事实",
            )
        if action is StagePolicyAction.NO_TARGET and self.known_target:
            raise _reject(
                TrainingReasonCode.LABEL_REJECTED,
                "已知目标失败必须标 HARDWARE_GAP，不能标 NO_TARGET",
            )

    def training_manifest(self) -> Mapping[str, Any]:
        """故意排除旧策略比较动作，防止它影响训练身份与结果。"""

        return {
            "sample_id": self.sample_id,
            "training_item_id": self.training_item_id,
            "recipe_sha256": self.recipe_sha256,
            "truth_group_id": self.truth_group_id,
            "capture_id": self.capture_id,
            "stage_id": int(self.stage_id),
            "stage_config_hash": self.stage_config_hash,
            "observation_sha256": self.observation_sha256,
            "native_pipeline_proof_sha256": self.native_pipeline_proof_sha256,
            "facts": self.facts.as_manifest(),
            "expected_action": (
                None if self.expected_action is None else int(self.expected_action)
            ),
            "kind": self.kind.value,
            "known_target": self.known_target,
            "must_pass": self.must_pass,
            "source": self.source.value,
        }


@dataclass(frozen=True, slots=True, init=False)
class NativePolicyObservation:
    """只能通过真实 StagePipeline 输出工厂创建的只读输入快照。"""

    sample_id: str
    training_item_id: str
    recipe_sha256: str
    truth_group_id: str
    capture_id: str
    stage_id: StageId
    stage_config_hash: str
    canonical_frame_sha256: str
    sample_words_sha256: str
    pipeline_output_sha256: str
    native_pipeline_proof_sha256: str
    policy_input_bytes: bytes
    policy_input_sha256: str
    public_c_sha256: str
    acquisition_profile_hash: str
    acquisition_profile_version: int
    observation_sha256: str
    _pipeline_snapshot: Any = field(repr=False, compare=False)
    _native_pipeline_proof: Any = field(repr=False, compare=False)
    _proof: object

    @classmethod
    def from_pipeline_snapshot(
        cls,
        sample_id: str,
        runtime: abi12.Abi12Runtime,
        acquisition_profile: Any,
        pipeline_snapshot: Any,
        *,
        training_item_id: str,
        recipe_sha256: str,
        truth_group_id: str,
        capture_id: str,
    ) -> "NativePolicyObservation":
        if type(runtime) is not abi12.Abi12Runtime:
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "runtime 必须是完成 ABI 握手的 Abi12Runtime",
            )
        try:
            native_proof = runtime.verify_native_pipeline_proof(
                pipeline_snapshot, profile=acquisition_profile
            )
        except Exception as exc:
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                f"native Pipeline proof 复验失败: {exc}",
            ) from exc
        if not native_proof.is_terminal_frame:
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "训练输入必须是公共 C 累加 ACCEPT/REJECT_AT_CAP 终帧",
            )
        frozen_output = abi12.TofStagePipelineOutput.from_buffer_copy(
            native_proof.pipeline_output_bytes
        )
        frozen_frame = abi12.TofStageFrame.from_buffer_copy(
            native_proof.canonical_frame_bytes
        )
        raw_output = getattr(pipeline_snapshot, "raw_output", None)
        if type(raw_output) is not abi12.TofStagePipelineOutput:
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "必须提供当前 Runtime 签发的完整 StagePipeline 输出",
            )
        raw = _structure_bytes(frozen_output.policy_input)
        copied = abi12.TofStagePolicyInput.from_buffer_copy(raw)
        if (
            int(copied.struct_size) != ctypes.sizeof(abi12.TofStagePolicyInput)
            or int(copied.abi_version) != abi12.TOF_RANGING_ABI_VERSION
            or int(copied.stage_id) not in (0, 1, 2)
        ):
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "公共 C policy_input 的结构、ABI 或阶段身份非法",
            )
        identity = runtime.profile_identity(acquisition_profile)
        stage_config_hash = bytes(frozen_frame.stage_config_hash).hex().upper()
        if not any(bytes(frozen_frame.stage_config_hash)):
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "标准帧缺少非零 StageConfig hash",
            )
        instance = object.__new__(cls)
        values = {
            "sample_id": _require_text(
                "sample_id", sample_id, TrainingReasonCode.INPUT_REJECTED
            ),
            "training_item_id": _require_text(
                "training_item_id",
                training_item_id,
                TrainingReasonCode.INPUT_REJECTED,
            ),
            "recipe_sha256": _normalize_sha256(
                "recipe_sha256", recipe_sha256
            ),
            "truth_group_id": _require_text(
                "truth_group_id", truth_group_id, TrainingReasonCode.INPUT_REJECTED
            ),
            "capture_id": _require_text(
                "capture_id", capture_id, TrainingReasonCode.INPUT_REJECTED
            ),
            "stage_id": StageId(int(copied.stage_id)),
            "stage_config_hash": stage_config_hash,
            "canonical_frame_sha256": native_proof.canonical_frame_sha256,
            "sample_words_sha256": native_proof.sample_words_sha256,
            "pipeline_output_sha256": native_proof.pipeline_output_sha256,
            "native_pipeline_proof_sha256": native_proof.proof_sha256,
            "policy_input_bytes": bytes(raw),
            "policy_input_sha256": hashlib.sha256(raw).hexdigest().upper(),
            "public_c_sha256": _normalize_sha256(
                "runtime.dll_sha256", runtime.identity["dll_sha256"]
            ),
            "acquisition_profile_hash": _normalize_sha256(
                "acquisition_profile_hash", identity["profile_hash"]
            ),
            "acquisition_profile_version": _require_int(
                "acquisition_profile_version",
                int(identity["profile_version"]),
                1,
                0xFFFFFFFF,
                TrainingReasonCode.INPUT_REJECTED,
            ),
            "_pipeline_snapshot": pipeline_snapshot,
            "_native_pipeline_proof": native_proof,
            "_proof": _OBSERVATION_PROOF,
        }
        values["observation_sha256"] = _sha256_manifest(
            cls._identity_manifest_from_values(values)
        )
        for name, value in values.items():
            object.__setattr__(instance, name, value)
        instance.assert_integrity()
        return instance

    @staticmethod
    def _identity_manifest_from_values(values: Mapping[str, Any]) -> Mapping[str, Any]:
        return {
            "sample_id": values["sample_id"],
            "training_item_id": values["training_item_id"],
            "recipe_sha256": values["recipe_sha256"],
            "truth_group_id": values["truth_group_id"],
            "capture_id": values["capture_id"],
            "stage_id": int(values["stage_id"]),
            "stage_config_hash": values["stage_config_hash"],
            "canonical_frame_sha256": values["canonical_frame_sha256"],
            "sample_words_sha256": values["sample_words_sha256"],
            "pipeline_output_sha256": values["pipeline_output_sha256"],
            "native_pipeline_proof_sha256": values["native_pipeline_proof_sha256"],
            "policy_input_sha256": values["policy_input_sha256"],
            "public_c_sha256": values["public_c_sha256"],
            "acquisition_profile_hash": values["acquisition_profile_hash"],
            "acquisition_profile_version": values["acquisition_profile_version"],
        }

    def identity_manifest(self) -> Mapping[str, Any]:
        return self._identity_manifest_from_values(
            {name: getattr(self, name) for name in (
                "sample_id",
                "training_item_id",
                "recipe_sha256",
                "truth_group_id",
                "capture_id",
                "stage_id",
                "stage_config_hash",
                "canonical_frame_sha256",
                "sample_words_sha256",
                "pipeline_output_sha256",
                "native_pipeline_proof_sha256",
                "policy_input_sha256",
                "public_c_sha256",
                "acquisition_profile_hash",
                "acquisition_profile_version",
            )}
        )

    def assert_integrity(self, runtime: abi12.Abi12Runtime | None = None) -> None:
        if self._proof is not _OBSERVATION_PROOF:
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "训练输入缺少公共 C 签发边界",
            )
        native_proof = self._native_pipeline_proof
        if (
            getattr(self._pipeline_snapshot, "native_pipeline_proof", None)
            is not native_proof
        ):
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "观察不再绑定原始 native PipelineSnapshot",
            )
        try:
            native_proof.assert_integrity()
        except Exception as exc:
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                f"native Pipeline proof 内容失效: {exc}",
            ) from exc
        if not native_proof.is_terminal_frame:
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "观察绑定的 native proof 不再是终帧",
            )
        if runtime is not None:
            try:
                verified = runtime.verify_native_pipeline_proof(self._pipeline_snapshot)
            except Exception as exc:
                raise _reject(
                    TrainingReasonCode.INPUT_REJECTED,
                    f"当前 Runtime 无法复验训练观察: {exc}",
                ) from exc
            if verified is not native_proof:
                raise _reject(
                    TrainingReasonCode.INPUT_REJECTED,
                    "当前 Runtime 复验结果未指向原始 native proof",
                )
        if len(self.policy_input_bytes) != ctypes.sizeof(abi12.TofStagePolicyInput):
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "policy_input 字节长度失效",
            )
        if hashlib.sha256(self.policy_input_bytes).hexdigest().upper() != self.policy_input_sha256:
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "policy_input 内容身份失效",
            )
        for name in (
            "recipe_sha256",
            "stage_config_hash",
            "canonical_frame_sha256",
            "sample_words_sha256",
            "pipeline_output_sha256",
            "native_pipeline_proof_sha256",
            "public_c_sha256",
            "acquisition_profile_hash",
            "observation_sha256",
        ):
            _normalize_sha256(name, getattr(self, name))
        if (
            native_proof.proof_sha256 != self.native_pipeline_proof_sha256
            or native_proof.canonical_frame_sha256 != self.canonical_frame_sha256
            or native_proof.sample_words_sha256 != self.sample_words_sha256
            or native_proof.pipeline_output_sha256 != self.pipeline_output_sha256
        ):
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "观察身份与 native proof 内容摘要不一致",
            )
        frozen_output = abi12.TofStagePipelineOutput.from_buffer_copy(
            native_proof.pipeline_output_bytes
        )
        frozen_frame = abi12.TofStageFrame.from_buffer_copy(
            native_proof.canonical_frame_bytes
        )
        if _structure_bytes(frozen_output.policy_input) != self.policy_input_bytes:
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "训练 policy_input 不再等于 native Pipeline 原生输出",
            )
        if bytes(frozen_frame.stage_config_hash).hex().upper() != self.stage_config_hash:
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "训练 StageConfig hash 不再等于 native 标准帧",
            )
        if (
            native_proof.dll_sha256 != self.public_c_sha256
            or native_proof.profile_hash != self.acquisition_profile_hash
            or native_proof.profile_version != self.acquisition_profile_version
            or native_proof.stage_id != int(self.stage_id)
        ):
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "训练观察的 DLL、Profile 或阶段身份与 native proof 不一致",
            )
        if _sha256_manifest(self.identity_manifest()) != self.observation_sha256:
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "observation 内容身份失效",
            )
        value = self.to_ctypes()
        if (
            int(value.struct_size) != ctypes.sizeof(abi12.TofStagePolicyInput)
            or int(value.abi_version) != abi12.TOF_RANGING_ABI_VERSION
            or int(value.stage_id) != int(self.stage_id)
        ):
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "policy_input 头与观察身份不一致",
            )

    @property
    def policy_input(self) -> abi12.TofStagePolicyInput:
        """每次返回独立值拷贝，调用方不能改写冻结字节。"""

        return self.to_ctypes()

    def to_ctypes(self) -> abi12.TofStagePolicyInput:
        return abi12.TofStagePolicyInput.from_buffer_copy(self.policy_input_bytes)


@dataclass(frozen=True, slots=True, order=True)
class StagePolicyLinearV1Candidate:
    """搜索空间中的完整整数 Q16 STP1 候选；禁止浮点隐式量化。"""

    required_feature_mask: int
    optional_feature_mask: int
    strength_weight_q16: int
    snr_weight_q16: int
    width_weight_q16: int
    frequency_weight_q16: int
    stability_weight_q16: int
    bias_q16: int
    accept_threshold_q16: int
    s0_goto_s1_threshold_q16: int
    ambiguity_margin_q16: int
    max_retries: int

    def __post_init__(self) -> None:
        for name in ("required_feature_mask", "optional_feature_mask"):
            _require_int(name, getattr(self, name), 0, 0xFFFFFFFF)
        for name in (
            "strength_weight_q16",
            "snr_weight_q16",
            "width_weight_q16",
            "frequency_weight_q16",
            "stability_weight_q16",
            "bias_q16",
            "accept_threshold_q16",
            "s0_goto_s1_threshold_q16",
        ):
            _require_int(name, getattr(self, name), -(1 << 31), (1 << 31) - 1)
        _require_int("ambiguity_margin_q16", self.ambiguity_margin_q16, 0, Q16_ONE)
        _require_int("max_retries", self.max_retries, 0, 0xFF)

    def parameter_tuple(self) -> tuple[int, ...]:
        return (
            self.required_feature_mask,
            self.optional_feature_mask,
            self.strength_weight_q16,
            self.snr_weight_q16,
            self.width_weight_q16,
            self.frequency_weight_q16,
            self.stability_weight_q16,
            self.bias_q16,
            self.accept_threshold_q16,
            self.s0_goto_s1_threshold_q16,
            self.ambiguity_margin_q16,
            self.max_retries,
        )

    @property
    def complexity(self) -> int:
        return sum(
            value != 0
            for value in (
                self.strength_weight_q16,
                self.snr_weight_q16,
                self.width_weight_q16,
                self.frequency_weight_q16,
                self.stability_weight_q16,
                self.bias_q16,
                self.ambiguity_margin_q16,
            )
        )


@dataclass(frozen=True, slots=True)
class DeterministicStagePolicySearchSpace:
    """进入搜索前按完整整数元组排序去重的有限候选集合。"""

    search_id: str
    candidates: tuple[StagePolicyLinearV1Candidate, ...]
    schema_version: int = TRAINING_SERVICE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "search_id",
            _require_text("search_id", self.search_id, TrainingReasonCode.CANDIDATE_REJECTED),
        )
        if self.schema_version != TRAINING_SERVICE_SCHEMA_VERSION:
            raise _reject(
                TrainingReasonCode.CANDIDATE_REJECTED,
                f"search schema 必须为 {TRAINING_SERVICE_SCHEMA_VERSION}",
            )
        if type(self.candidates) not in (tuple, list):
            raise _reject(
                TrainingReasonCode.CANDIDATE_REJECTED,
                "搜索空间必须是已物化的 tuple/list，禁止生成器或惰性迭代器",
            )
        if len(self.candidates) > MAX_STAGE_POLICY_SEARCH_CANDIDATES:
            raise _reject(
                TrainingReasonCode.CANDIDATE_REJECTED,
                f"搜索空间最多允许 {MAX_STAGE_POLICY_SEARCH_CANDIDATES} 个候选",
            )
        candidates = tuple(self.candidates)
        if any(not isinstance(item, StagePolicyLinearV1Candidate) for item in candidates):
            raise _reject(
                TrainingReasonCode.CANDIDATE_REJECTED,
                "搜索空间只能包含 StagePolicyLinearV1Candidate",
            )
        candidates = tuple(sorted(set(candidates), key=lambda item: item.parameter_tuple()))
        if not candidates:
            raise _reject(TrainingReasonCode.CANDIDATE_REJECTED, "搜索空间不能为空")
        object.__setattr__(self, "candidates", candidates)

    @property
    def canonical_sha256(self) -> str:
        return _sha256_manifest(
            {
                "schema_version": self.schema_version,
                "search_id": self.search_id,
                "candidates": [item.parameter_tuple() for item in self.candidates],
            }
        )


@dataclass(frozen=True, slots=True)
class StagePolicyTrainingRequest:
    """V1 只执行合成烟测或历史 H1 诊断，不接受伪 T1/V1 身份。"""

    training_item_id: str
    stage_id: StageId
    observations: tuple[NativePolicyObservation, ...]
    labels: tuple[ExplicitStagePolicyLabel, ...]
    search_space: DeterministicStagePolicySearchSpace
    cost_recipe: StagePolicyCostRecipe = DEFAULT_STAGE_POLICY_COST_RECIPE
    evidence_scope: str = SYNTHETIC_EVIDENCE_SCOPE
    claim_scope: str = SYNTHETIC_CLAIM_SCOPE

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "training_item_id",
            _require_text(
                "training_item_id",
                self.training_item_id,
                TrainingReasonCode.LABEL_REJECTED,
            ),
        )
        try:
            object.__setattr__(self, "stage_id", StageId(self.stage_id))
        except ValueError as exc:
            raise _reject(TrainingReasonCode.LABEL_REJECTED, "非法阶段") from exc
        _validate_evidence_claim_scope(
            self.evidence_scope,
            self.claim_scope,
            TrainingReasonCode.INPUT_REJECTED,
        )
        observations = tuple(self.observations)
        labels = tuple(self.labels)
        if not observations or any(
            not isinstance(item, NativePolicyObservation) for item in observations
        ):
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "至少需要一条 NativePolicyObservation",
            )
        if not labels or any(not isinstance(item, ExplicitStagePolicyLabel) for item in labels):
            raise _reject(
                TrainingReasonCode.LABEL_REJECTED,
                "每条观察必须有独立显式标签",
            )
        if not isinstance(self.search_space, DeterministicStagePolicySearchSpace):
            raise _reject(TrainingReasonCode.CANDIDATE_REJECTED, "search_space 类型错误")
        if not isinstance(self.cost_recipe, StagePolicyCostRecipe):
            raise _reject(
                TrainingReasonCode.LABEL_REJECTED,
                "cost_recipe 必须是版本化 StagePolicyCostRecipe",
            )
        recipe_sha256 = self.cost_recipe.canonical_sha256
        observation_ids = tuple(item.sample_id for item in observations)
        label_ids = tuple(item.sample_id for item in labels)
        if len(set(observation_ids)) != len(observation_ids):
            raise _reject(TrainingReasonCode.INPUT_REJECTED, "观察 sample_id 重复")
        if len(set(label_ids)) != len(label_ids):
            raise _reject(TrainingReasonCode.LABEL_REJECTED, "标签 sample_id 重复")
        if set(observation_ids) != set(label_ids):
            raise _reject(
                TrainingReasonCode.LABEL_REJECTED,
                "观察与显式标签必须一一对应",
            )
        if any(item.stage_id is not self.stage_id for item in observations):
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "训练请求不得混入其他阶段输入",
            )
        label_map = {item.sample_id: item for item in labels}
        seen_inputs: dict[str, ExplicitStagePolicyLabel] = {}
        for observation in observations:
            observation.assert_integrity()
            label = label_map[observation.sample_id]
            if observation.training_item_id != self.training_item_id:
                raise _reject(
                    TrainingReasonCode.INPUT_REJECTED,
                    f"{observation.sample_id} 的训练项身份与请求不一致",
                )
            if observation.recipe_sha256 != recipe_sha256:
                raise _reject(
                    TrainingReasonCode.INPUT_REJECTED,
                    f"{observation.sample_id} 的成本配方身份与请求不一致",
                )
            identity_pairs = (
                ("training_item_id", label.training_item_id, observation.training_item_id),
                ("recipe_sha256", label.recipe_sha256, observation.recipe_sha256),
                ("truth_group_id", label.truth_group_id, observation.truth_group_id),
                ("capture_id", label.capture_id, observation.capture_id),
                ("stage_id", label.stage_id, observation.stage_id),
                ("stage_config_hash", label.stage_config_hash, observation.stage_config_hash),
                ("observation_sha256", label.observation_sha256, observation.observation_sha256),
                (
                    "native_pipeline_proof_sha256",
                    label.native_pipeline_proof_sha256,
                    observation.native_pipeline_proof_sha256,
                ),
            )
            mismatched = tuple(
                name for name, label_value, observation_value in identity_pairs
                if label_value != observation_value
            )
            if mismatched:
                raise _reject(
                    TrainingReasonCode.LABEL_REJECTED,
                    f"{label.sample_id} 标签跨身份拼接: {', '.join(mismatched)}",
                )
            if label.training_item_id != self.training_item_id:
                raise _reject(
                    TrainingReasonCode.LABEL_REJECTED,
                    f"{label.sample_id} 的训练项身份与请求不一致",
                )
            if label.recipe_sha256 != recipe_sha256:
                raise _reject(
                    TrainingReasonCode.LABEL_REJECTED,
                    f"{label.sample_id} 的成本配方身份与请求不一致",
                )
            if (
                label.kind is PolicyLabelKind.ACTION
                and label.expected_action not in _LEGAL_ACTIONS[self.stage_id]
            ):
                raise _reject(
                    TrainingReasonCode.LABEL_REJECTED,
                    f"{self.stage_id.name} 不允许 {label.expected_action}",
                )
            if label.kind is PolicyLabelKind.ACTION and label.facts.stage_cost != (
                self.cost_recipe.cost_for(label.expected_action)
            ):
                raise _reject(
                    TrainingReasonCode.LABEL_REJECTED,
                    f"{label.sample_id} 的 stage_cost 与版本化成本配方不一致",
                )
            previous = seen_inputs.get(observation.policy_input_sha256)
            if previous is not None and (
                previous.kind != label.kind
                or previous.expected_action != label.expected_action
            ):
                raise _reject(
                    TrainingReasonCode.LABEL_REJECTED,
                    "相同公共 C 输入出现冲突标签",
                )
            seen_inputs[observation.policy_input_sha256] = label

        object.__setattr__(
            self,
            "observations",
            tuple(sorted(observations, key=lambda item: item.sample_id)),
        )
        object.__setattr__(
            self,
            "labels",
            tuple(sorted(labels, key=lambda item: item.sample_id)),
        )

    def assert_integrity(self) -> None:
        """训练执行前重跑全部绑定门禁，拒绝构造后的内存替换。"""

        self.__post_init__()


@dataclass(frozen=True, slots=True)
class NativeDecisionRecord:
    """一个候选在一条真实公共 C 输入上的原生决策摘要。"""

    sample_id: str
    expected_action: StagePolicyAction
    actual_action: StagePolicyAction
    status: int
    reason: int
    score_valid: bool
    score_q16: int
    boundary_q16: int
    score_margin_q16: int
    used_feature_mask: int
    missing_feature_mask: int
    label_match: bool
    must_pass: bool
    stage_cost: int

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            "sample_id": self.sample_id,
            "expected_action": int(self.expected_action),
            "actual_action": int(self.actual_action),
            "status": self.status,
            "reason": self.reason,
            "score_valid": self.score_valid,
            "score_q16": self.score_q16,
            "boundary_q16": self.boundary_q16,
            "score_margin_q16": self.score_margin_q16,
            "used_feature_mask": self.used_feature_mask,
            "missing_feature_mask": self.missing_feature_mask,
            "label_match": self.label_match,
            "must_pass": self.must_pass,
            "stage_cost": self.stage_cost,
        }


@dataclass(frozen=True, slots=True)
class StagePolicyCandidateEvaluation:
    """候选排序只使用冻结整数指标，禁止依赖线程顺序或浮点误差。"""

    candidate: StagePolicyLinearV1Candidate
    decisions: tuple[NativeDecisionRecord, ...]
    hard_failure_count: int
    must_pass_error_count: int
    label_error_count: int
    stage_cost: int
    complexity: int
    change_distance: int
    delta_package_sha256: str

    @property
    def feasible(self) -> bool:
        return (
            self.hard_failure_count == 0
            and self.must_pass_error_count == 0
            and self.label_error_count == 0
        )

    @property
    def rank_key(self) -> tuple[Any, ...]:
        return (
            self.hard_failure_count,
            self.must_pass_error_count,
            self.label_error_count,
            self.stage_cost,
            self.complexity,
            self.change_distance,
            self.candidate.parameter_tuple(),
        )

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            "candidate": self.candidate.parameter_tuple(),
            "decisions": [item.as_manifest() for item in self.decisions],
            "hard_failure_count": self.hard_failure_count,
            "must_pass_error_count": self.must_pass_error_count,
            "label_error_count": self.label_error_count,
            "stage_cost": self.stage_cost,
            "complexity": self.complexity,
            "change_distance": self.change_distance,
            "delta_package_sha256": self.delta_package_sha256,
        }


@dataclass(frozen=True, slots=True)
class StagePolicyTrainingResult:
    """训练结果明确区分成功、硬件缺口和无可行参数。"""

    status: TrainingStatus
    reason_code: TrainingReasonCode
    training_item_id: str
    stage_id: StageId
    evidence_scope: str
    claim_scope: str
    input_sha256: str
    search_space_sha256: str
    public_c_sha256: str
    acquisition_profile_hash: str
    ranked_candidates: tuple[StagePolicyCandidateEvaluation, ...]
    winner: StagePolicyCandidateEvaluation | None
    delta_package: StagePolicyStp1DeltaPackage | None
    result_sha256: str = field(init=False)

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "status", TrainingStatus(self.status))
            object.__setattr__(self, "reason_code", TrainingReasonCode(self.reason_code))
            object.__setattr__(self, "stage_id", StageId(self.stage_id))
        except (TypeError, ValueError) as exc:
            raise _reject(
                TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                "训练结果状态、原因码或阶段非法",
            ) from exc
        object.__setattr__(
            self,
            "training_item_id",
            _require_text(
                "training_item_id",
                self.training_item_id,
                TrainingReasonCode.HARD_CONSTRAINT_FAILED,
            ),
        )
        for name in (
            "input_sha256",
            "search_space_sha256",
            "public_c_sha256",
            "acquisition_profile_hash",
        ):
            object.__setattr__(
                self,
                name,
                _normalize_sha256(
                    name,
                    getattr(self, name),
                    TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                ),
            )
        ranked = tuple(self.ranked_candidates)
        object.__setattr__(self, "ranked_candidates", ranked)
        self._assert_content_integrity()
        object.__setattr__(self, "result_sha256", _sha256_manifest(self.as_manifest()))

    def _assert_content_integrity(self) -> None:
        """复验状态矩阵、候选汇总、winner 与合成包的完整绑定。"""

        _validate_evidence_claim_scope(
            self.evidence_scope,
            self.claim_scope,
            TrainingReasonCode.HARD_CONSTRAINT_FAILED,
        )
        expected_reason = {
            TrainingStatus.SUCCESS: TrainingReasonCode.TRAIN_OK,
            TrainingStatus.HARDWARE_GAP: TrainingReasonCode.HARDWARE_GAP,
            TrainingStatus.NO_FEASIBLE_PROFILE: TrainingReasonCode.NO_FEASIBLE_PROFILE,
        }[self.status]
        if self.reason_code is not expected_reason:
            raise _reject(
                TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                "训练结果 status 与 reason_code 不一致",
            )
        ranked = self.ranked_candidates
        if any(not isinstance(item, StagePolicyCandidateEvaluation) for item in ranked):
            raise _reject(
                TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                "ranked_candidates 含非法对象",
            )
        if ranked != tuple(sorted(ranked, key=lambda item: item.rank_key)):
            raise _reject(
                TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                "候选结果未按冻结规则排序",
            )
        if len({item.candidate for item in ranked}) != len(ranked):
            raise _reject(
                TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                "候选结果存在重复 canonical 参数元组",
            )
        for item in ranked:
            if not isinstance(item.candidate, StagePolicyLinearV1Candidate):
                raise _reject(
                    TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                    "候选评价缺少合法 STP1 参数",
                )
            decisions = tuple(item.decisions)
            if not decisions or any(not isinstance(record, NativeDecisionRecord) for record in decisions):
                raise _reject(
                    TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                    "候选评价缺少原生决策记录",
                )
            hard_failures = 0
            must_pass_errors = 0
            label_errors = 0
            stage_cost = 0
            for record in decisions:
                if not isinstance(record.expected_action, StagePolicyAction) or not isinstance(
                    record.actual_action, StagePolicyAction
                ):
                    raise _reject(
                        TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                        "原生决策记录动作类型非法",
                    )
                if type(record.label_match) is not bool or type(record.must_pass) is not bool:
                    raise _reject(
                        TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                        "原生决策标签状态必须是显式布尔值",
                    )
                hard_failed = (
                    type(record.status) is not int
                    or type(record.reason) is not int
                    or record.status != 0
                    or record.reason == 0
                    or record.actual_action not in _LEGAL_ACTIONS[self.stage_id]
                )
                hard_failures += int(hard_failed)
                expected_label_match = (
                    not hard_failed and record.actual_action is record.expected_action
                )
                if record.label_match is not expected_label_match:
                    raise _reject(
                        TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                        "原生决策 label_match 与动作事实不一致",
                    )
                label_error = not expected_label_match
                label_errors += int(label_error)
                must_pass_errors += int(label_error and record.must_pass)
                stage_cost += _require_int(
                    "decision.stage_cost",
                    record.stage_cost,
                    0,
                    0x7FFFFFFF,
                    TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                )
            if (
                item.hard_failure_count != hard_failures
                or item.must_pass_error_count != must_pass_errors
                or item.label_error_count != label_errors
                or item.stage_cost != stage_cost
                or item.complexity != item.candidate.complexity
            ):
                raise _reject(
                    TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                    "候选评价汇总与原生决策记录不一致",
                )
            _require_int(
                "change_distance",
                item.change_distance,
                0,
                0x7FFFFFFFFFFFFFFF,
                TrainingReasonCode.HARD_CONSTRAINT_FAILED,
            )
            _normalize_sha256(
                "delta_package_sha256",
                item.delta_package_sha256,
                TrainingReasonCode.HARD_CONSTRAINT_FAILED,
            )

        feasible = tuple(item for item in ranked if item.feasible)
        if self.status is TrainingStatus.SUCCESS:
            if not feasible or self.winner != feasible[0] or self.delta_package is None:
                raise _reject(
                    TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                    "成功结果必须绑定排序后的首个可行候选及其 delta",
                )
            try:
                self.delta_package.assert_integrity()
            except Exception as exc:
                raise _reject(
                    TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                    f"训练候选 delta 完整性失效: {exc}",
                ) from exc
            if (
                self.delta_package.canonical_sha256
                != self.winner.delta_package_sha256
                or self.delta_package.public_c_sha256 != self.public_c_sha256
                or self.delta_package.target_stage is not self.stage_id
                or self.delta_package.baseline.profile_hash
                != self.acquisition_profile_hash
                or dict(self.delta_package.replacement_stp1.payload)
                != _candidate_stp1_payload(self.stage_id, self.winner.candidate)
            ):
                raise _reject(
                    TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                    "winner、候选 delta、基线与公共 C 身份未闭合",
                )
            if (
                self.delta_package.provenance_scope
                is not ProfileProvenanceScope.SYNTHETIC
                or self.delta_package.release_policy is not ProfileReleasePolicy.NEVER
                or self.delta_package.release_eligible
            ):
                raise _reject(
                    TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                    "训练服务候选 delta 必须永久保持 SYNTHETIC provenance/NEVER；"
                    "H1 只改变诊断证据声明，不能升级发布来源",
                )
        elif self.winner is not None or self.delta_package is not None:
            raise _reject(
                TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                "非成功结果不得夹带 winner 或 STP1 delta",
            )
        elif self.status is TrainingStatus.HARDWARE_GAP and ranked:
            raise _reject(
                TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                "HARDWARE_GAP 不得夹带候选搜索诊断",
            )
        elif self.status is TrainingStatus.NO_FEASIBLE_PROFILE and (
            not ranked or feasible
        ):
            raise _reject(
                TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                "NO_FEASIBLE_PROFILE 必须有完整且全部不可行的候选诊断",
            )

    def assert_integrity(self) -> None:
        """公开复验入口：任何字段或嵌套包被改写后都必须失败。"""

        for name in (
            "input_sha256",
            "search_space_sha256",
            "public_c_sha256",
            "acquisition_profile_hash",
            "result_sha256",
        ):
            _normalize_sha256(
                name,
                getattr(self, name),
                TrainingReasonCode.HARD_CONSTRAINT_FAILED,
            )
        self._assert_content_integrity()
        if _sha256_manifest(self.as_manifest()) != self.result_sha256:
            raise _reject(
                TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                "训练结果内容身份失效",
            )

    def as_manifest(self) -> Mapping[str, Any]:
        return {
            "status": self.status.value,
            "reason_code": self.reason_code.value,
            "training_item_id": self.training_item_id,
            "stage_id": int(self.stage_id),
            "evidence_scope": self.evidence_scope,
            "claim_scope": self.claim_scope,
            "input_sha256": self.input_sha256,
            "search_space_sha256": self.search_space_sha256,
            "public_c_sha256": self.public_c_sha256,
            "acquisition_profile_hash": self.acquisition_profile_hash,
            "ranked_candidates": [item.as_manifest() for item in self.ranked_candidates],
            "winner": None if self.winner is None else self.winner.as_manifest(),
            "delta_package_sha256": (
                None
                if self.delta_package is None
                else self.delta_package.canonical_sha256
            ),
            "delta_package_crc32": (
                None
                if self.delta_package is None
                else self.delta_package.canonical_crc32
            ),
        }


def _policy_payload_from_baseline(
    policy: abi12.TofStagePolicy,
    stage: int,
) -> dict[str, int]:
    """读取并校验基线 STP1；训练器不接受悬空或损坏的旧载荷。"""

    if not policy.parameters.payload:
        raise _reject(
            TrainingReasonCode.INPUT_REJECTED,
            f"S{stage} 基线 STP1 payload 为空",
        )
    if (
        int(policy.parameters.section_id) != STAGE_POLICY_PARAMETER_SECTION_ID
        or int(policy.parameters.schema_version)
        != STAGE_POLICY_PARAMETER_SCHEMA_VERSION
        or int(policy.parameters.payload_size)
        != ctypes.sizeof(abi12.TofStagePolicyLinearV1Params)
    ):
        raise _reject(
            TrainingReasonCode.INPUT_REJECTED,
            f"S{stage} 基线 STP1 section、schema 或长度不匹配",
        )
    payload = ctypes.cast(
        policy.parameters.payload,
        ctypes.POINTER(abi12.TofStagePolicyLinearV1Params),
    ).contents
    raw = _structure_bytes(payload)
    if (zlib.crc32(raw) & 0xFFFFFFFF) != int(policy.parameters.payload_crc32):
        raise _reject(
            TrainingReasonCode.INPUT_REJECTED,
            f"S{stage} 基线 STP1 CRC 不匹配",
        )
    values = {name: int(getattr(payload, name)) for name in _POLICY_PAYLOAD_FIELDS}
    values.update(
        stage_id=stage,
        max_retries=int(policy.max_retries),
        allowed_actions_mask=int(policy.allowed_actions_mask),
    )
    return values


def _validate_candidate(
    candidate: StagePolicyLinearV1Candidate,
    *,
    stage_id: StageId,
    product_mode: ProductMode,
    enabled_feature_mask: int,
) -> None:
    """在调用公共 C 前按同一 STP1 schema 拒绝整个非法候选集合。"""

    required = candidate.required_feature_mask
    optional = candidate.optional_feature_mask
    declared = required | optional
    if (declared & ~KNOWN_FEATURE_MASK) or (required & optional):
        raise _reject(
            TrainingReasonCode.CANDIDATE_REJECTED,
            "特征位含未知位或 required/optional 重叠",
        )
    if required != STP1_COMMON_REQUIRED_FEATURE_MASK:
        raise _reject(
            TrainingReasonCode.CANDIDATE_REJECTED,
            "STP1 必需轴必须精确等于归一化净幅",
        )
    if required & FEATURE_FREQUENCY_POSITION:
        raise _reject(
            TrainingReasonCode.CANDIDATE_REJECTED,
            "频率只能是调频产品 optional 轴，不能成为必需轴",
        )
    if declared & ~enabled_feature_mask:
        raise _reject(
            TrainingReasonCode.CANDIDATE_REJECTED,
            "候选声明了基线 StageFeature 未启用的特征轴",
        )
    weighted_features = (
        (FEATURE_STRENGTH, candidate.strength_weight_q16),
        (FEATURE_SNR, candidate.snr_weight_q16),
        (FEATURE_WIDTH_ENERGY, candidate.width_weight_q16),
        (FEATURE_FREQUENCY_POSITION, candidate.frequency_weight_q16),
        (FEATURE_STABILITY, candidate.stability_weight_q16),
    )
    for feature, weight in weighted_features:
        if weight != 0 and not (declared & feature):
            raise _reject(
                TrainingReasonCode.CANDIDATE_REJECTED,
                "非零权重必须声明对应特征位",
            )
    if product_mode is ProductMode.VOLTAGE_TUNED and (
        declared & (FEATURE_FREQUENCY_POSITION | FEATURE_STABILITY)
        or candidate.frequency_weight_q16 != 0
        or candidate.stability_weight_q16 != 0
    ):
        raise _reject(
            TrainingReasonCode.CANDIDATE_REJECTED,
            "调压 V1 必须关闭频率轴，稳定度尚未成为调压闭合公共轴",
        )
    if stage_id is StageId.S0:
        if candidate.accept_threshold_q16 <= candidate.s0_goto_s1_threshold_q16:
            raise _reject(
                TrainingReasonCode.CANDIDATE_REJECTED,
                "S0 accept_threshold 必须大于 goto_s1_threshold",
            )
    elif candidate.s0_goto_s1_threshold_q16 != 0:
        raise _reject(
            TrainingReasonCode.CANDIDATE_REJECTED,
            "S1/S2 的 S0 分流门必须为零",
        )


def _candidate_stp1_payload(
    stage_id: StageId,
    candidate: StagePolicyLinearV1Candidate,
) -> dict[str, int]:
    """生成目标 72 字节 STP1 的逐字段载荷，不夹带策略外层字段。"""

    return {
        "policy_id": STAGE_POLICY_ID_LINEAR_V1,
        "policy_version": STAGE_POLICY_VERSION_LINEAR_V1,
        "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
        "stage_id": int(stage_id),
        "required_feature_mask": candidate.required_feature_mask,
        "optional_feature_mask": candidate.optional_feature_mask,
        "strength_weight_q16": candidate.strength_weight_q16,
        "snr_weight_q16": candidate.snr_weight_q16,
        "width_weight_q16": candidate.width_weight_q16,
        "frequency_weight_q16": candidate.frequency_weight_q16,
        "stability_weight_q16": candidate.stability_weight_q16,
        "bias_q16": candidate.bias_q16,
        "accept_threshold_q16": candidate.accept_threshold_q16,
        "s0_goto_s1_threshold_q16": candidate.s0_goto_s1_threshold_q16,
        "ambiguity_margin_q16": candidate.ambiguity_margin_q16,
    }


def build_stage_policy_candidate_delta(
    runtime: abi12.Abi12Runtime,
    acquisition_profile: Any,
    stage_id: StageId,
    candidate: StagePolicyLinearV1Candidate,
) -> StagePolicyStp1DeltaPackage:
    """构造只含目标阶段 72 字节 STP1 的不可发布内容寻址增量。"""

    if type(runtime) is not abi12.Abi12Runtime:
        raise _reject(TrainingReasonCode.INPUT_REJECTED, "runtime 类型错误")
    if not isinstance(candidate, StagePolicyLinearV1Candidate):
        raise _reject(TrainingReasonCode.CANDIDATE_REJECTED, "candidate 类型错误")
    stage_id = StageId(stage_id)
    baseline = runtime._unwrap_profile(acquisition_profile)
    acquisition_identity = runtime.profile_identity(acquisition_profile)
    acquisition_version = _require_int(
        "acquisition_profile_version",
        int(acquisition_identity["profile_version"]),
        1,
        0xFFFFFFFF,
        TrainingReasonCode.INPUT_REJECTED,
    )
    if acquisition_version == 0xFFFFFFFF:
        raise _reject(
            TrainingReasonCode.INPUT_REJECTED,
            "采集 Profile version 已无候选递增空间",
        )
    candidate_version = acquisition_version + 1
    try:
        product_mode = ProductMode(int(baseline.product_mode))
    except ValueError as exc:
        raise _reject(TrainingReasonCode.INPUT_REJECTED, "采集 Profile 产品模式非法") from exc
    enabled_mask = int(
        baseline.stage_feature_params[int(stage_id)].enabled_feature_mask
    )
    _validate_candidate(
        candidate,
        stage_id=stage_id,
        product_mode=product_mode,
        enabled_feature_mask=enabled_mask,
    )
    baseline_policy = baseline.stage_policies[int(stage_id)]
    _policy_payload_from_baseline(baseline_policy, int(stage_id))
    if candidate.max_retries != int(baseline_policy.max_retries):
        raise _reject(
            TrainingReasonCode.CANDIDATE_REJECTED,
            "STP1 V1 不得修改策略外层 max_retries",
        )
    package = StagePolicyStp1DeltaPackage(
        versions=ContractVersions(),
        baseline=Abi12BaselineIdentity(
            profile_hash=_normalize_sha256(
                "acquisition_profile_hash", acquisition_identity["profile_hash"]
            ),
            profile_version=acquisition_version,
            runtime_graph_sha256=runtime_profile_graph_sha256(baseline),
            target_policy_sha256=stage_policy_runtime_sha256(
                baseline, int(stage_id)
            ),
        ),
        target_stage=stage_id,
        applied_profile_version=candidate_version,
        replacement_stp1=CanonicalBlock(
            section_id="STAGE_POLICY",
            schema_version=STAGE_POLICY_PARAMETER_SCHEMA_VERSION,
            payload=_candidate_stp1_payload(stage_id, candidate),
        ),
        public_c_sha256=_normalize_sha256(
            "runtime.dll_sha256", runtime.identity["dll_sha256"]
        ),
        provenance_scope=ProfileProvenanceScope.SYNTHETIC,
        release_policy=ProfileReleasePolicy.NEVER,
    )
    package.assert_integrity()
    if package.release_eligible:
        raise _reject(
            TrainingReasonCode.HARD_CONSTRAINT_FAILED,
            "合成训练 delta 意外获得发布资格",
        )
    return package


def _baseline_parameter_tuple(
    baseline: abi12.TofRangingProfile,
    stage_id: StageId,
) -> tuple[int, ...]:
    """按候选字段顺序读取基线，用于确定性计算最小变更量。"""

    values = _policy_payload_from_baseline(
        baseline.stage_policies[int(stage_id)], int(stage_id)
    )
    return (
        values["required_feature_mask"],
        values["optional_feature_mask"],
        values["strength_weight_q16"],
        values["snr_weight_q16"],
        values["width_weight_q16"],
        values["frequency_weight_q16"],
        values["stability_weight_q16"],
        values["bias_q16"],
        values["accept_threshold_q16"],
        values["s0_goto_s1_threshold_q16"],
        values["ambiguity_margin_q16"],
        values["max_retries"],
    )


def _training_input_manifest(
    request: StagePolicyTrainingRequest,
) -> Mapping[str, Any]:
    """训练身份故意排除旧策略比较动作，避免复制 Legacy 行为。"""

    label_map = {item.sample_id: item for item in request.labels}
    return {
        "schema_version": TRAINING_SERVICE_SCHEMA_VERSION,
        "training_item_id": request.training_item_id,
        "stage_id": int(request.stage_id),
        "evidence_scope": request.evidence_scope,
        "claim_scope": request.claim_scope,
        "cost_recipe": request.cost_recipe.as_manifest(),
        "cost_recipe_sha256": request.cost_recipe.canonical_sha256,
        "samples": [
            {
                "sample_id": observation.sample_id,
                "policy_input_sha256": observation.policy_input_sha256,
                "public_c_sha256": observation.public_c_sha256,
                "acquisition_profile_hash": observation.acquisition_profile_hash,
                "acquisition_profile_version": (
                    observation.acquisition_profile_version
                ),
                "label": label_map[observation.sample_id].training_manifest(),
            }
            for observation in request.observations
        ],
    }


def _make_non_success_result(
    *,
    status: TrainingStatus,
    reason_code: TrainingReasonCode,
    request: StagePolicyTrainingRequest,
    input_sha256: str,
    public_c_sha256: str,
    acquisition_profile_hash: str,
    ranked_candidates: tuple[StagePolicyCandidateEvaluation, ...] = (),
) -> StagePolicyTrainingResult:
    """硬件缺口与无可行解共享无包出口，禁止偷偷选择最差候选。"""

    return StagePolicyTrainingResult(
        status=status,
        reason_code=reason_code,
        training_item_id=request.training_item_id,
        stage_id=request.stage_id,
        evidence_scope=request.evidence_scope,
        claim_scope=request.claim_scope,
        input_sha256=input_sha256,
        search_space_sha256=request.search_space.canonical_sha256,
        public_c_sha256=public_c_sha256,
        acquisition_profile_hash=acquisition_profile_hash,
        ranked_candidates=ranked_candidates,
        winner=None,
        delta_package=None,
    )


class DeterministicStagePolicyTrainer:
    """枚举有限 Q16 候选并通过真实公共 C 取得全部动作。"""

    def train(
        self,
        runtime: abi12.Abi12Runtime,
        acquisition_profile: Any,
        request: StagePolicyTrainingRequest,
    ) -> StagePolicyTrainingResult:
        """同一输入、标签、候选、基线和 DLL 必须得到字节一致结果。"""

        if type(runtime) is not abi12.Abi12Runtime:
            raise _reject(TrainingReasonCode.INPUT_REJECTED, "runtime 类型错误")
        if not isinstance(request, StagePolicyTrainingRequest):
            raise _reject(TrainingReasonCode.INPUT_REJECTED, "request 类型错误")
        request.assert_integrity()

        runtime_sha256 = _normalize_sha256(
            "runtime.dll_sha256", runtime.identity["dll_sha256"]
        )
        acquisition_identity = runtime.profile_identity(acquisition_profile)
        acquisition_hash = _normalize_sha256(
            "acquisition_profile_hash", acquisition_identity["profile_hash"]
        )
        acquisition_version = _require_int(
            "acquisition_profile_version",
            int(acquisition_identity["profile_version"]),
            1,
            0xFFFFFFFF,
            TrainingReasonCode.INPUT_REJECTED,
        )
        for observation in request.observations:
            observation.assert_integrity(runtime)
            if observation.public_c_sha256 != runtime_sha256:
                raise _reject(
                    TrainingReasonCode.INPUT_REJECTED,
                    f"{observation.sample_id} 的公共 C 身份不一致",
                )
            if (
                observation.acquisition_profile_hash != acquisition_hash
                or observation.acquisition_profile_version != acquisition_version
            ):
                raise _reject(
                    TrainingReasonCode.INPUT_REJECTED,
                    f"{observation.sample_id} 的采集 Profile 身份不一致",
                )

        baseline = runtime._unwrap_profile(acquisition_profile)
        try:
            product_mode = ProductMode(int(baseline.product_mode))
        except ValueError as exc:
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "采集 Profile 产品模式非法",
            ) from exc
        enabled_mask = int(
            baseline.stage_feature_params[int(request.stage_id)].enabled_feature_mask
        )
        if product_mode is ProductMode.VOLTAGE_TUNED and (
            enabled_mask & FEATURE_FREQUENCY_POSITION
        ):
            raise _reject(
                TrainingReasonCode.INPUT_REJECTED,
                "调压基线 StageFeature 未关闭频率有效轴",
            )
        for candidate in request.search_space.candidates:
            _validate_candidate(
                candidate,
                stage_id=request.stage_id,
                product_mode=product_mode,
                enabled_feature_mask=enabled_mask,
            )
            if candidate.max_retries != int(
                baseline.stage_policies[int(request.stage_id)].max_retries
            ):
                raise _reject(
                    TrainingReasonCode.CANDIDATE_REJECTED,
                    "STP1 V1 候选 max_retries 必须等于目标策略外层基线值",
                )
            for observation in request.observations:
                policy_input = observation.to_ctypes()
                if product_mode is ProductMode.VOLTAGE_TUNED and (
                    int(policy_input.feature_valid_mask) & FEATURE_FREQUENCY_POSITION
                    or int(policy_input.frequency_position_norm_q16) != 0
                ):
                    raise _reject(
                        TrainingReasonCode.INPUT_REJECTED,
                        f"{observation.sample_id} 的调压输入未同时清除频率有效位和值",
                    )
                # 缺少净幅是合法在线事实，由同一个公共 C 决策器走保守后跳，
                # 训练器不能在真实决策前把强制采集到的弱信号帧提前删除。

        input_sha256 = _sha256_manifest(_training_input_manifest(request))
        if any(
            label.kind is PolicyLabelKind.HARDWARE_GAP
            for label in request.labels
        ):
            result = _make_non_success_result(
                status=TrainingStatus.HARDWARE_GAP,
                reason_code=TrainingReasonCode.HARDWARE_GAP,
                request=request,
                input_sha256=input_sha256,
                public_c_sha256=runtime_sha256,
                acquisition_profile_hash=acquisition_hash,
            )
            result.assert_integrity()
            return result

        label_map = {item.sample_id: item for item in request.labels}
        baseline_tuple = _baseline_parameter_tuple(baseline, request.stage_id)
        delta_by_candidate: dict[
            StagePolicyLinearV1Candidate, StagePolicyStp1DeltaPackage
        ] = {}
        binding_by_candidate: dict[StagePolicyLinearV1Candidate, Any] = {}
        for candidate in request.search_space.candidates:
            delta = build_stage_policy_candidate_delta(
                runtime,
                acquisition_profile,
                request.stage_id,
                candidate,
            )
            binding = bind_stage_policy_delta(
                runtime, delta, acquisition_profile
            )
            binding.verify(runtime)
            delta_by_candidate[candidate] = delta
            binding_by_candidate[candidate] = binding

        evaluations: list[StagePolicyCandidateEvaluation] = []

        for candidate in request.search_space.candidates:
            delta = delta_by_candidate[candidate]
            binding = binding_by_candidate[candidate]
            policy = binding.ctypes_profile.stage_policies[int(request.stage_id)]
            if not policy.parameters.payload:
                raise _reject(
                    TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                    "候选 STP1 物化后载荷为空",
                )
            payload = ctypes.cast(
                policy.parameters.payload,
                ctypes.POINTER(abi12.TofStagePolicyLinearV1Params),
            ).contents
            policy_before = _structure_bytes(policy)
            payload_before = _structure_bytes(payload)
            records: list[NativeDecisionRecord] = []
            hard_failure_count = 0
            must_pass_error_count = 0
            label_error_count = 0
            total_stage_cost = 0

            for observation in request.observations:
                label = label_map[observation.sample_id]
                if label.expected_action is None:
                    raise _reject(
                        TrainingReasonCode.LABEL_REJECTED,
                        "ACTION 标签缺少 expected_action",
                    )
                policy_input = observation.to_ctypes()
                input_before = _structure_bytes(policy_input)
                decision = runtime.decide_stage(
                    policy_input, binding, int(request.stage_id)
                )
                if (
                    _structure_bytes(policy_input) != input_before
                    or _structure_bytes(policy) != policy_before
                    or _structure_bytes(payload) != payload_before
                ):
                    raise _reject(
                        TrainingReasonCode.HARD_CONSTRAINT_FAILED,
                        "真实 tof_decide_stage 改写了只读输入或策略",
                    )
                action_value = (
                    int(decision.would_action)
                    if bool(decision.shadow_only)
                    else int(decision.action)
                )
                try:
                    actual_action = StagePolicyAction(action_value)
                except ValueError:
                    actual_action = StagePolicyAction.ERROR
                status = int(decision.status)
                reason = int(decision.reason)
                hard_failed = (
                    status != 0
                    or reason == 0
                    or actual_action not in _LEGAL_ACTIONS[request.stage_id]
                )
                if hard_failed:
                    hard_failure_count += 1
                label_match = (
                    not hard_failed and actual_action is label.expected_action
                )
                if not label_match:
                    label_error_count += 1
                    if label.must_pass:
                        must_pass_error_count += 1
                action_cost = request.cost_recipe.cost_for(actual_action)
                total_stage_cost += action_cost
                records.append(
                    NativeDecisionRecord(
                        sample_id=observation.sample_id,
                        expected_action=label.expected_action,
                        actual_action=actual_action,
                        status=status,
                        reason=reason,
                        score_valid=bool(decision.score_valid),
                        score_q16=int(decision.score_q16),
                        boundary_q16=int(decision.decision_boundary_q16),
                        score_margin_q16=int(decision.score_margin_q16),
                        used_feature_mask=int(decision.used_feature_mask),
                        missing_feature_mask=int(decision.missing_feature_mask),
                        label_match=label_match,
                        must_pass=label.must_pass,
                        stage_cost=action_cost,
                    )
                )

            candidate_tuple = candidate.parameter_tuple()
            change_distance = sum(
                abs(left - right)
                for left, right in zip(candidate_tuple, baseline_tuple)
            )
            evaluation = StagePolicyCandidateEvaluation(
                candidate=candidate,
                decisions=tuple(records),
                hard_failure_count=hard_failure_count,
                must_pass_error_count=must_pass_error_count,
                label_error_count=label_error_count,
                stage_cost=total_stage_cost,
                complexity=candidate.complexity,
                change_distance=change_distance,
                delta_package_sha256=delta.canonical_sha256,
            )
            evaluations.append(evaluation)

        ranked = tuple(sorted(evaluations, key=lambda item: item.rank_key))
        feasible = tuple(item for item in ranked if item.feasible)
        if not feasible:
            result = _make_non_success_result(
                status=TrainingStatus.NO_FEASIBLE_PROFILE,
                reason_code=TrainingReasonCode.NO_FEASIBLE_PROFILE,
                request=request,
                input_sha256=input_sha256,
                public_c_sha256=runtime_sha256,
                acquisition_profile_hash=acquisition_hash,
                ranked_candidates=ranked,
            )
            result.assert_integrity()
            return result
        winner = feasible[0]
        result = StagePolicyTrainingResult(
            status=TrainingStatus.SUCCESS,
            reason_code=TrainingReasonCode.TRAIN_OK,
            training_item_id=request.training_item_id,
            stage_id=request.stage_id,
            evidence_scope=request.evidence_scope,
            claim_scope=request.claim_scope,
            input_sha256=input_sha256,
            search_space_sha256=request.search_space.canonical_sha256,
            public_c_sha256=runtime_sha256,
            acquisition_profile_hash=acquisition_hash,
            ranked_candidates=ranked,
            winner=winner,
            delta_package=delta_by_candidate[winner.candidate],
        )
        result.assert_integrity()
        return result


def search_stage_policy(
    runtime: abi12.Abi12Runtime,
    acquisition_profile: Any,
    request: StagePolicyTrainingRequest,
) -> StagePolicyTrainingResult:
    """便捷入口仍调用唯一 DeterministicStagePolicyTrainer。"""

    return DeterministicStagePolicyTrainer().train(
        runtime, acquisition_profile, request
    )


__all__ = [
    "TRAINING_SERVICE_SCHEMA_VERSION",
    "SYNTHETIC_EVIDENCE_SCOPE",
    "SYNTHETIC_CLAIM_SCOPE",
    "H1_EVIDENCE_SCOPE",
    "H1_CLAIM_SCOPE",
    "ControlledPolicyFacts",
    "DeterministicStagePolicySearchSpace",
    "DeterministicStagePolicyTrainer",
    "ExplicitStagePolicyLabel",
    "NativeDecisionRecord",
    "NativePolicyObservation",
    "PolicyLabelKind",
    "PolicyLabelSource",
    "StagePolicyAction",
    "StagePolicyCandidateEvaluation",
    "StagePolicyLinearV1Candidate",
    "StagePolicyTrainingError",
    "StagePolicyTrainingRequest",
    "StagePolicyTrainingResult",
    "TrainingReasonCode",
    "TrainingStatus",
    "build_stage_policy_candidate_delta",
    "search_stage_policy",
]
