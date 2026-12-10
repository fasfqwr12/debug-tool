"""统一 ToF 的离线三段回放编排服务。

本模块只编排公共 C 已经定义的 Controller 状态和事件，不在 Python 中复制
找峰、判真、B/L、距离模型或跳段规则。调用方必须先完成数据准入，再提供
同一真值组内按阶段排好的显式帧序列；重试或继续累加没有后续帧时立即失败，
绝不从其他重复号、配置或真值组借帧。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, fields, is_dataclass
from enum import IntEnum
from types import MappingProxyType
from typing import Any, Mapping, Protocol, Sequence


REPLAY_PROOF_SCHEMA_VERSION = 2
NATIVE_PIPELINE_PROOF_SCHEMA_VERSION = 1
_VERIFIED_ADMISSION_PROOF = object()
_TEST_ADMISSION_PROOF = object()
_SYNTHETIC_FIXTURE_PROOF = object()
_ADMISSION_BRIDGE_ISSUER = object()
_NATIVE_PIPELINE_PROOF_ISSUER = object()
_NATIVE_PIPELINE_TERMINAL_ACCUM_ACTIONS = frozenset((2, 3))


def _freeze_admission_value(value: Any) -> Any:
    """递归冻结准入身份，阻止嵌套阶段映射在回放期间被篡改。"""

    if isinstance(value, Mapping):
        return MappingProxyType(
            {key: _freeze_admission_value(item) for key, item in value.items()}
        )
    if isinstance(value, (tuple, list)):
        return tuple(_freeze_admission_value(item) for item in value)
    return value


class ReplayError(RuntimeError):
    """离线回放无法继续时抛出的确定异常。"""


class ReplayInputError(ReplayError):
    """数据准入、帧路由或输入身份不满足契约。"""


class ReplayRuntimeError(ReplayError):
    """公共 DLL 返回非法状态、接口失败或不完整结果。"""


class NativePipelineProofError(ReplayRuntimeError):
    """native Pipeline proof 缺失、被篡改或不属于当前运行时。"""


class ControllerState(IntEnum):
    """与公共 C ABI 12 完全对应的控制器稳定状态。"""

    INIT = 0
    DISPATCH = 1
    STAGE_PREPARE = 2
    STAGE_ACQUIRE = 3
    STAGE_ANALYZE = 4
    STAGE_DECIDE = 5
    FINALIZE = 6
    DONE = 7


class ControllerEvent(IntEnum):
    """调用方可提交给公共 C Controller 的四种事件。"""

    ADVANCE = 0
    STAGE_PREPARED = 1
    FRAME_ACQUIRED = 2
    ANALYSIS_READY = 3


@dataclass(frozen=True)
class ControllerSnapshot:
    """每次 reset/step 后必须返回的最小公共控制器摘要。"""

    state: ControllerState
    current_stage: int
    flow: int = 0
    action: int = 0
    would_action: int = 0
    retry_count: int = 0
    trace_step_count: int = 0
    done: bool = False
    status: int = 0
    reason: int = 0
    result: Any = None


_NATIVE_PIPELINE_PROOF_DIGEST_FIELDS = (
    "schema_version",
    "dll_sha256",
    "stage_id",
    "execution_mode",
    "target_mode",
    "retry_count",
    "profile_hash",
    "profile_version",
    "canonical_frame_bytes",
    "canonical_frame_sha256",
    "sample_words_bytes",
    "sample_words_sha256",
    "sample_word_count",
    "input_accum_context_bytes",
    "input_accum_context_sha256",
    "environment_mask_present",
    "environment_mask_bytes",
    "environment_mask_sha256",
    "pipeline_output_bytes",
    "pipeline_output_sha256",
    "call_status",
    "effective_status",
    "pipeline_reason",
    "accumulation_updated",
    "accumulation_action",
    "accumulation_reason",
    "accumulation_step_index",
    "accumulation_total",
)


def _native_pipeline_sha256(value: bytes) -> str:
    """统一使用大写十六进制，避免同一内容出现大小写双身份。"""

    return hashlib.sha256(value).hexdigest().upper()


def _native_pipeline_proof_digest(values: Mapping[str, Any]) -> str:
    """按字段名和长度分帧，计算 proof 的确定性内容身份。"""

    digest = hashlib.sha256(b"TOF_NATIVE_PIPELINE_PROOF_V1\x00")
    for name in _NATIVE_PIPELINE_PROOF_DIGEST_FIELDS:
        value = values[name]
        if isinstance(value, bytes):
            payload = value
        elif isinstance(value, bool):
            payload = b"\x01" if value else b"\x00"
        elif isinstance(value, int):
            payload = str(value).encode("ascii")
        elif isinstance(value, str):
            payload = value.encode("ascii")
        else:
            raise NativePipelineProofError(
                f"NATIVE_PIPELINE_PROOF_INVALID: {name} 类型非法"
            )
        encoded_name = name.encode("ascii")
        digest.update(len(encoded_name).to_bytes(2, "big"))
        digest.update(encoded_name)
        digest.update(len(payload).to_bytes(8, "big"))
        digest.update(payload)
    return digest.hexdigest().upper()


@dataclass(frozen=True, init=False, eq=False)
class NativePipelineProof:
    """真实 ``Abi12Runtime.analyze_stage`` 出口签发的完整内容证明。

    proof 冻结标准帧的无地址头、全部 uint16 样本、调用前累加上下文、可选
    环境掩码和完整原生输出。结构自身只能检查内容完整性；是否确由某个具体
    Runtime 签发，必须再调用该实例的 ``verify_native_pipeline_proof``。
    """

    schema_version: int
    dll_sha256: str
    stage_id: int
    execution_mode: int
    target_mode: int
    retry_count: int
    profile_hash: str
    profile_version: int
    canonical_frame_bytes: bytes
    canonical_frame_sha256: str
    sample_words_bytes: bytes
    sample_words_sha256: str
    sample_word_count: int
    input_accum_context_bytes: bytes
    input_accum_context_sha256: str
    environment_mask_present: bool
    environment_mask_bytes: bytes
    environment_mask_sha256: str
    pipeline_output_bytes: bytes
    pipeline_output_sha256: str
    call_status: int
    effective_status: int
    pipeline_reason: int
    accumulation_updated: bool
    accumulation_action: int
    accumulation_reason: int
    accumulation_step_index: int
    accumulation_total: int
    proof_sha256: str
    _issuer: object

    @classmethod
    def _issue(cls, *, issuer: object, **facts: Any) -> "NativePipelineProof":
        """只供 ABI 出口使用；Runtime 还会登记返回对象的精确身份。"""

        if issuer is not _NATIVE_PIPELINE_PROOF_ISSUER:
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_PROOF_ISSUER_REQUIRED: 只能由 ABI12 出口签发"
            )
        values = dict(facts)
        values["schema_version"] = NATIVE_PIPELINE_PROOF_SCHEMA_VERSION
        for name in ("dll_sha256", "profile_hash"):
            value = values.get(name)
            if not isinstance(value, str):
                raise NativePipelineProofError(
                    f"NATIVE_PIPELINE_PROOF_INVALID: {name} 必须是 SHA-256 文本"
                )
            values[name] = value.strip().upper()
        for name in (
            "canonical_frame_bytes",
            "sample_words_bytes",
            "input_accum_context_bytes",
            "environment_mask_bytes",
            "pipeline_output_bytes",
        ):
            values[name] = bytes(values[name])
        values["canonical_frame_sha256"] = _native_pipeline_sha256(
            values["canonical_frame_bytes"]
        )
        values["sample_words_sha256"] = _native_pipeline_sha256(
            values["sample_words_bytes"]
        )
        values["input_accum_context_sha256"] = _native_pipeline_sha256(
            values["input_accum_context_bytes"]
        )
        values["environment_mask_sha256"] = _native_pipeline_sha256(
            values["environment_mask_bytes"]
        )
        values["pipeline_output_sha256"] = _native_pipeline_sha256(
            values["pipeline_output_bytes"]
        )
        values["proof_sha256"] = _native_pipeline_proof_digest(values)
        instance = object.__new__(cls)
        for name, value in values.items():
            object.__setattr__(instance, name, value)
        object.__setattr__(instance, "_issuer", issuer)
        instance.assert_integrity()
        return instance

    def assert_integrity(self) -> None:
        """复算所有内容摘要；此检查不替代 Runtime 的签发登记。"""

        if getattr(self, "_issuer", None) is not _NATIVE_PIPELINE_PROOF_ISSUER:
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_PROOF_INVALID: 缺少 native 出口签发标记"
            )
        if self.schema_version != NATIVE_PIPELINE_PROOF_SCHEMA_VERSION:
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_PROOF_SCHEMA_MISMATCH: proof schema 不兼容"
            )
        for name in ("dll_sha256", "profile_hash"):
            value = getattr(self, name)
            if (
                not isinstance(value, str)
                or len(value) != 64
                or any(char not in "0123456789ABCDEF" for char in value)
            ):
                raise NativePipelineProofError(
                    f"NATIVE_PIPELINE_PROOF_INVALID: {name} 不是规范 SHA-256"
                )
        byte_hashes = (
            ("canonical_frame_bytes", "canonical_frame_sha256"),
            ("sample_words_bytes", "sample_words_sha256"),
            ("input_accum_context_bytes", "input_accum_context_sha256"),
            ("environment_mask_bytes", "environment_mask_sha256"),
            ("pipeline_output_bytes", "pipeline_output_sha256"),
        )
        for bytes_name, hash_name in byte_hashes:
            payload = getattr(self, bytes_name)
            if type(payload) is not bytes:
                raise NativePipelineProofError(
                    f"NATIVE_PIPELINE_PROOF_INVALID: {bytes_name} 必须是冻结字节"
                )
            if _native_pipeline_sha256(payload) != getattr(self, hash_name):
                raise NativePipelineProofError(
                    f"NATIVE_PIPELINE_PROOF_TAMPERED: {bytes_name} 内容摘要失效"
                )
        if self.sample_word_count < 0 or len(self.sample_words_bytes) != (
            self.sample_word_count * 2
        ):
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_PROOF_INVALID: 标准帧样本数与字节长度不一致"
            )
        if bool(self.environment_mask_present) != bool(self.environment_mask_bytes):
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_PROOF_INVALID: 环境掩码存在位与内容不一致"
            )
        values = {
            name: getattr(self, name)
            for name in _NATIVE_PIPELINE_PROOF_DIGEST_FIELDS
        }
        if _native_pipeline_proof_digest(values) != self.proof_sha256:
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_PROOF_TAMPERED: proof 总摘要失效"
            )

    @property
    def successful(self) -> bool:
        """仅陈述原生调用和输出均成功，不推导测距性能。"""

        return self.effective_status == 0

    @property
    def is_terminal_frame(self) -> bool:
        """按 ABI12 原生累加动作判定 ACCEPT/REJECT_AT_CAP 终帧。"""

        return self.successful and (
            self.accumulation_updated
            and self.accumulation_action
            in _NATIVE_PIPELINE_TERMINAL_ACCUM_ACTIONS
        )

    @property
    def is_terminal_accumulation_frame(self) -> bool:
        """``is_terminal_frame`` 的显式累加语义别名。"""

        return self.is_terminal_frame


def _issue_native_pipeline_proof(**facts: Any) -> NativePipelineProof:
    """ABI12 模块使用的单一签发入口；来源真实性仍由 Runtime 登记。"""

    return NativePipelineProof._issue(
        issuer=_NATIVE_PIPELINE_PROOF_ISSUER, **facts
    )


@dataclass(frozen=True)
class PipelineSnapshot:
    """StagePipeline 调用后编排层允许读取的状态所有权字段。"""

    raw_output: Any
    accumulation_updated: bool
    next_accum_context: Any = None
    environment_mask: Any = None
    status: int = 0
    reason: int = 0
    native_pipeline_proof: NativePipelineProof | None = field(
        default=None, repr=False, compare=False
    )

    @property
    def native_proof(self) -> NativePipelineProof | None:
        """兼容简写；无 proof 的旧测试桩仍是普通 PipelineSnapshot。"""

        return self.native_pipeline_proof

    @property
    def is_terminal_frame(self) -> bool:
        """只转发已签发 proof 的原生累加终帧谓词。"""

        proof = self.native_pipeline_proof
        return proof is not None and proof.is_terminal_frame

    def assert_native_proof(self, runtime: Any) -> NativePipelineProof:
        """要求具体 Runtime 同时复验内容和精确签发对象身份。"""

        verifier = getattr(runtime, "verify_native_pipeline_proof", None)
        if not callable(verifier):
            raise NativePipelineProofError(
                "NATIVE_PIPELINE_PROOF_RUNTIME_REQUIRED: 缺少 ABI12 Runtime"
            )
        return verifier(self)


_FRAME_TRACE_MISSING = object()


def _frame_trace_path(value: Any, *path: str) -> Any:
    """只读取公共输出已有字段；缺失时不猜值也不执行任何算法。"""

    current = value
    for name in path:
        if isinstance(current, Mapping):
            current = current.get(name, _FRAME_TRACE_MISSING)
        else:
            current = getattr(current, name, _FRAME_TRACE_MISSING)
        if current is _FRAME_TRACE_MISSING:
            return _FRAME_TRACE_MISSING
    return current


def _frame_trace_first(value: Any, *paths: tuple[str, ...]) -> Any:
    """按公开结构优先级复制首个已有字段，不对字段间关系作推导。"""

    for path in paths:
        found = _frame_trace_path(value, *path)
        if found is not _FRAME_TRACE_MISSING:
            return found
    return _FRAME_TRACE_MISSING


def _frame_trace_int(value: Any) -> int | None:
    """把 ctypes/测试桩标量复制成 Python int；缺失或非标量安全留空。"""

    if value is _FRAME_TRACE_MISSING or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _frame_trace_bool(value: Any) -> bool | None:
    """复制公共布尔事实；缺失字段保持 None，不用其他字段反推。"""

    if value is _FRAME_TRACE_MISSING or value is None:
        return None
    try:
        return bool(value)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class ReplaySelectedTargetTrace:
    """Pipeline 已选目标的按值快照；不在 Python 中重新选择候选。"""

    valid: bool | None = None
    mode: int | None = None
    candidate_index: int | None = None
    candidate_id: int | None = None
    peak_index: int | None = None
    leading_edge_q16_bins: int | None = None
    physical_peak_q16_bins: int | None = None
    signal_state: int | None = None
    saturation_state: int | None = None


@dataclass(frozen=True)
class ReplayPolicyInputTrace:
    """公共 StagePolicyInput 的五维 Q16 特征及其有效位。"""

    feature_valid_mask: int | None = None
    strength_norm_q16: int | None = None
    snr_norm_q16: int | None = None
    width_energy_norm_q16: int | None = None
    frequency_raw: int | None = None
    stability_norm_q16: int | None = None


@dataclass(frozen=True)
class ReplayFrameTrace:
    """一次真实或测试 Pipeline 分析及其 Controller 回执的冻结事实。"""

    frame_index: int
    stage_id: int
    stage_frame_index: int
    capture_id: str
    capture_sequence: int
    native_pipeline_proof_sha256: str | None
    accumulation_step_index: int | None
    accumulation_total: int | None
    accumulation_action: int | None
    accumulation_reason: int | None
    candidate_count: int | None
    signal_state: int | None
    online_usable: bool | None
    selected_target: ReplaySelectedTargetTrace | None
    model_coverage: int | None
    raw_distance_mm: int | None
    solved_distance_mm: int | None
    policy_input: ReplayPolicyInputTrace | None
    controller_action: int
    controller_would_action: int
    controller_reason: int

    @property
    def frame_sequence(self) -> int:
        """兼容“帧序号”命名；与一基 Pipeline 分析序号相同。"""

        return self.frame_index

    @property
    def stage(self) -> int:
        """面向展示的阶段别名，值仍直接来自当前 Controller 阶段。"""

        return self.stage_id

    @property
    def native_proof_sha256(self) -> str | None:
        """native proof SHA 的简写别名。"""

        return self.native_pipeline_proof_sha256


def _replay_selected_target_trace(raw_output: Any) -> ReplaySelectedTargetTrace | None:
    """复制 StageAnalysis.selected_target；测试桩未提供时安全返回 None。"""

    selected = _frame_trace_first(
        raw_output,
        ("analysis", "selected_target"),
        ("selected_target",),
    )
    if selected is _FRAME_TRACE_MISSING or selected is None:
        return None
    candidate = _frame_trace_path(selected, "candidate")
    values = {
        "valid": _frame_trace_bool(_frame_trace_path(selected, "valid")),
        "mode": _frame_trace_int(_frame_trace_path(selected, "mode")),
        "candidate_index": _frame_trace_int(
            _frame_trace_path(selected, "candidate_index")
        ),
        "candidate_id": _frame_trace_int(
            _frame_trace_path(candidate, "candidate_id")
        ),
        "peak_index": _frame_trace_int(_frame_trace_path(candidate, "peak_index")),
        "leading_edge_q16_bins": _frame_trace_int(
            _frame_trace_path(candidate, "leading_edge_q16_bins")
        ),
        "physical_peak_q16_bins": _frame_trace_int(
            _frame_trace_path(candidate, "physical_peak_q16_bins")
        ),
        "signal_state": _frame_trace_int(
            _frame_trace_path(candidate, "signal_state")
        ),
        "saturation_state": _frame_trace_int(
            _frame_trace_path(candidate, "saturation_state")
        ),
    }
    if all(value is None for value in values.values()):
        return None
    return ReplaySelectedTargetTrace(**values)


def _replay_policy_input_trace(raw_output: Any) -> ReplayPolicyInputTrace | None:
    """复制公共策略输入，不归一化、补位或计算任何特征。"""

    policy_input = _frame_trace_first(
        raw_output,
        ("policy_input",),
        ("analysis", "policy_input"),
    )
    if policy_input is _FRAME_TRACE_MISSING or policy_input is None:
        return None
    names = (
        "feature_valid_mask",
        "strength_norm_q16",
        "snr_norm_q16",
        "width_energy_norm_q16",
        "frequency_raw",
        "stability_norm_q16",
    )
    values = {
        name: _frame_trace_int(_frame_trace_path(policy_input, name))
        for name in names
    }
    if all(value is None for value in values.values()):
        return None
    return ReplayPolicyInputTrace(**values)


def _build_replay_frame_trace(
    *,
    frame_index: int,
    stage_id: int,
    stage_frame_index: int,
    frame_identity: Mapping[str, Any],
    pipeline: PipelineSnapshot,
    controller: ControllerSnapshot,
) -> ReplayFrameTrace:
    """仅汇集本次公共输出和编排身份，不执行测距或策略推导。"""

    raw_output = pipeline.raw_output
    proof = pipeline.native_pipeline_proof
    proof_sha = getattr(proof, "proof_sha256", None) if proof is not None else None
    if not isinstance(proof_sha, str) or not proof_sha:
        proof_sha = None

    def copied_int(*paths: tuple[str, ...]) -> int | None:
        return _frame_trace_int(_frame_trace_first(raw_output, *paths))

    return ReplayFrameTrace(
        frame_index=int(frame_index),
        stage_id=int(stage_id),
        stage_frame_index=int(stage_frame_index),
        capture_id=str(frame_identity["capture_id"]),
        capture_sequence=int(frame_identity["capture_sequence"]),
        native_pipeline_proof_sha256=proof_sha,
        accumulation_step_index=copied_int(
            ("accum_step", "step_index"),
            ("accumulation_step_index",),
        ),
        accumulation_total=copied_int(
            ("accum_step", "accumulation_total"),
            ("accumulation_total",),
        ),
        accumulation_action=copied_int(
            ("accum_step", "action"),
            ("accumulation_action",),
        ),
        accumulation_reason=copied_int(
            ("accum_step", "reason"),
            ("accumulation_reason",),
        ),
        candidate_count=copied_int(
            ("analysis", "candidates", "count"),
            ("candidate_count",),
            ("candidate_quality_count",),
            ("accum_step", "candidate_count"),
        ),
        signal_state=copied_int(
            ("analysis", "signal_state"),
            ("policy_input", "signal_state"),
            ("signal_state",),
        ),
        online_usable=_frame_trace_bool(
            _frame_trace_first(
                raw_output,
                ("analysis", "online_usable"),
                ("policy_input", "online_usable"),
                ("online_usable",),
            )
        ),
        selected_target=_replay_selected_target_trace(raw_output),
        model_coverage=copied_int(
            ("analysis", "distance", "model_coverage"),
            ("policy_input", "model_coverage"),
            ("model_coverage",),
        ),
        raw_distance_mm=copied_int(
            ("analysis", "distance", "raw_distance_mm"),
            ("raw_distance_mm",),
        ),
        solved_distance_mm=copied_int(
            ("analysis", "distance", "solved_distance_mm"),
            ("solved_distance_mm",),
        ),
        policy_input=_replay_policy_input_trace(raw_output),
        controller_action=int(controller.action),
        controller_would_action=int(controller.would_action),
        controller_reason=int(controller.reason),
    )


@dataclass(frozen=True)
class ReplayAdmission:
    """数据准入桥交给回放服务的不可变双制品证明。"""

    accepted: bool
    level: str
    reason_codes: tuple[str, ...] = ()
    identity: Mapping[str, Any] = field(default_factory=dict)
    evidence_scope: str = ""
    admission_artifact_identity: Mapping[str, Any] = field(default_factory=dict)
    dataset_manifest_identity: Mapping[str, Any] = field(default_factory=dict)
    replay_proof_schema_version: int = 0
    _proof: object | None = field(default=None, init=False, repr=False, compare=False)
    _admission_artifact: Any = field(default=None, init=False, repr=False, compare=False)
    _dataset_manifest: Any = field(default=None, init=False, repr=False, compare=False)
    _admission_artifact_object_id: int = field(
        default=0, init=False, repr=False, compare=False
    )
    _dataset_manifest_object_id: int = field(
        default=0, init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        if not isinstance(self.accepted, bool):
            raise ReplayInputError("ADMISSION_INVALID: accepted 必须是布尔值")
        if not isinstance(self.level, str) or not self.level.strip():
            raise ReplayInputError("ADMISSION_INVALID: level 必须是非空文本")
        object.__setattr__(self, "reason_codes", tuple(self.reason_codes))
        object.__setattr__(self, "identity", _freeze_admission_value(self.identity))
        scope = self.evidence_scope or (
            "CONTROL_AND_INTERFACE_ONLY"
            if self.level.upper() == "SYNTHETIC"
            else "ADMISSION_BOUND_REPLAY"
        )
        if self.level.upper() == "SYNTHETIC" and scope != "CONTROL_AND_INTERFACE_ONLY":
            raise ReplayInputError(
                "SYNTHETIC_SCOPE_INVALID: SYNTHETIC 只能证明控制和接口"
            )
        if self.level.upper() in {"T1", "V1", "F1"} and (
            scope == "CONTROL_AND_INTERFACE_ONLY"
        ):
            raise ReplayInputError(
                "SYNTHETIC_SCOPE_INVALID: CONTROL_AND_INTERFACE_ONLY 不得映射 T1/V1/F1"
            )
        object.__setattr__(self, "evidence_scope", scope)
        object.__setattr__(
            self,
            "admission_artifact_identity",
            _freeze_admission_value(self.admission_artifact_identity),
        )
        object.__setattr__(
            self,
            "dataset_manifest_identity",
            _freeze_admission_value(self.dataset_manifest_identity),
        )

    @classmethod
    def _from_verified_artifacts(
        cls,
        *,
        accepted: bool,
        level: str,
        reason_codes: tuple[str, ...] = (),
        identity: Mapping[str, Any],
        evidence_scope: str,
        admission_artifact: Any,
        dataset_manifest: Any,
        admission_artifact_identity: Mapping[str, Any],
        dataset_manifest_identity: Mapping[str, Any],
        issuer: object,
    ) -> "ReplayAdmission":
        """仅由准入桥在双制品复验通过后签发生产回放结论。"""

        if issuer is not _ADMISSION_BRIDGE_ISSUER:
            raise ReplayInputError("ADMISSION_BRIDGE_ISSUER_INVALID")
        result = cls(
            accepted=accepted,
            level=level,
            reason_codes=reason_codes,
            identity=identity,
            evidence_scope=evidence_scope,
            admission_artifact_identity=admission_artifact_identity,
            dataset_manifest_identity=dataset_manifest_identity,
            replay_proof_schema_version=REPLAY_PROOF_SCHEMA_VERSION,
        )
        object.__setattr__(result, "_proof", _VERIFIED_ADMISSION_PROOF)
        object.__setattr__(result, "_admission_artifact", admission_artifact)
        object.__setattr__(result, "_dataset_manifest", dataset_manifest)
        object.__setattr__(
            result, "_admission_artifact_object_id", id(admission_artifact)
        )
        object.__setattr__(
            result, "_dataset_manifest_object_id", id(dataset_manifest)
        )
        return result

    @classmethod
    def _from_verified_report(
        cls,
        *,
        accepted: bool,
        level: str,
        reason_codes: tuple[str, ...] = (),
        identity: Mapping[str, Any],
    ) -> "ReplayAdmission":
        """仅保留历史 SYNTHETIC 真实 DLL 控制夹具，禁止形成性能 proof。"""

        if str(level).upper() != "SYNTHETIC":
            raise ReplayInputError(
                "ADMISSION_ARTIFACT_REQUIRED: 非合成回放必须绑定 Artifact + Manifest v2"
            )
        result = cls(
            accepted=accepted,
            level=level,
            reason_codes=reason_codes,
            identity=identity,
            evidence_scope="CONTROL_AND_INTERFACE_ONLY",
        )
        object.__setattr__(result, "_proof", _SYNTHETIC_FIXTURE_PROOF)
        return result

    @classmethod
    def _for_test(
        cls,
        *,
        accepted: bool,
        level: str,
        reason_codes: tuple[str, ...] = (),
        identity: Mapping[str, Any],
        evidence_scope: str = "",
    ) -> "ReplayAdmission":
        """仅供 fake backend 编排单测注入，不属于生产入口。"""

        normalized_level = str(level).upper()
        if normalized_level in {"T1", "V1", "F1"}:
            raise ReplayInputError(
                "TEST_EVIDENCE_GRADE_FORBIDDEN: fake backend 不得映射 T1/V1/F1"
            )
        if evidence_scope and evidence_scope != "CONTROL_AND_INTERFACE_ONLY":
            raise ReplayInputError(
                "TEST_EVIDENCE_SCOPE_INVALID: fake backend 只能证明控制和接口"
            )
        result = cls(
            accepted=accepted,
            level=level,
            reason_codes=reason_codes,
            identity=identity,
            evidence_scope="CONTROL_AND_INTERFACE_ONLY",
        )
        object.__setattr__(result, "_proof", _TEST_ADMISSION_PROOF)
        return result

    @staticmethod
    def _verified_proof_token() -> object:
        """只供桥接层核对生产 proof 类型，不暴露可构造数据。"""

        return _VERIFIED_ADMISSION_PROOF


@dataclass(frozen=True)
class ReplayOptions:
    """只包含会话编排参数，不包含任何可训练算法门限。"""

    execution_mode: int = 0
    forced_stage: int = 255
    target_mode: int = 0
    target_scope: int = 0
    timeout_ms: int = 10_000
    max_transitions: int = 64
    max_reprocess_per_frame: int = 1
    host_step_limit: int = 256
    verify_wire_chunk_equivalence: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.verify_wire_chunk_equivalence, bool):
            raise ReplayInputError("verify_wire_chunk_equivalence 必须是布尔值")
        if self.timeout_ms <= 0:
            raise ReplayInputError("timeout_ms 必须大于零")
        if self.max_transitions <= 0:
            raise ReplayInputError("max_transitions 必须大于零")
        if self.host_step_limit <= 0:
            raise ReplayInputError("host_step_limit 必须大于零")


@dataclass(frozen=True)
class ReplayWireFrameIdentity:
    """S1同帧比较从真实MCU FRAME头读取的一条物理采集身份。"""

    stage_id: int
    capture_sequence: int
    capture_id_sha256: bytes

    def __post_init__(self) -> None:
        if isinstance(self.stage_id, bool) or self.stage_id not in (0, 1, 2):
            raise ReplayInputError("S1 Wire stage_id 只能为0、1、2")
        if (
            isinstance(self.capture_sequence, bool)
            or not isinstance(self.capture_sequence, int)
            or not 0 < self.capture_sequence <= 0xFFFFFFFF
        ):
            raise ReplayInputError("S1 Wire capture_sequence 必须为正U32")
        digest = bytes(self.capture_id_sha256)
        if len(digest) != 32 or not any(digest):
            raise ReplayInputError("S1 Wire capture_id_sha256 必须为非零32字节摘要")
        object.__setattr__(self, "capture_id_sha256", digest)


@dataclass(frozen=True)
class ReplayWireIdentityOverride:
    """仅供S1把真实MCU物理身份复用到同波形DLL Wire，不改变算法输入。"""

    session_id_sha256: bytes
    frames: tuple[ReplayWireFrameIdentity, ...]

    def __post_init__(self) -> None:
        digest = bytes(self.session_id_sha256)
        if len(digest) != 32 or not any(digest):
            raise ReplayInputError("S1 Wire session_id_sha256 必须为非零32字节摘要")
        normalized_frames = tuple(self.frames)
        if not normalized_frames or not all(
            type(item) is ReplayWireFrameIdentity for item in normalized_frames
        ):
            raise ReplayInputError("S1 Wire frames 必须包含严格物理帧身份")
        object.__setattr__(self, "session_id_sha256", digest)
        object.__setattr__(self, "frames", normalized_frames)


@dataclass(frozen=True)
class ReplayRunResult:
    """一次回放的结构化结果；不会把合成数据升级成性能证据。"""

    runtime_identity: Mapping[str, Any]
    admission_level: str
    admission_identity: Mapping[str, Any]
    admission_artifact_identity: Mapping[str, Any]
    dataset_manifest_identity: Mapping[str, Any]
    profile_binding_identity: Mapping[str, Any]
    final_controller: ControllerSnapshot
    trace: Any
    consumed_frames: Mapping[int, int]
    pipeline_steps: int
    evidence_scope: str
    frame_traces: tuple[ReplayFrameTrace, ...] = ()
    dll_trace_envelopes: tuple[Mapping[str, Any], ...] = ()
    dll_trace_wire_frames: tuple[bytes, ...] = ()
    dll_trace_wire_session_end: bytes | None = None
    wire_transport_verification: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "runtime_identity", _freeze_admission_value(self.runtime_identity)
        )
        object.__setattr__(
            self, "admission_identity", _freeze_admission_value(self.admission_identity)
        )
        object.__setattr__(
            self,
            "admission_artifact_identity",
            _freeze_admission_value(self.admission_artifact_identity),
        )
        object.__setattr__(
            self,
            "dataset_manifest_identity",
            _freeze_admission_value(self.dataset_manifest_identity),
        )
        object.__setattr__(
            self,
            "profile_binding_identity",
            _freeze_admission_value(self.profile_binding_identity),
        )
        object.__setattr__(
            self, "consumed_frames", MappingProxyType(dict(self.consumed_frames))
        )
        frozen_frame_traces = tuple(self.frame_traces)
        if not all(isinstance(item, ReplayFrameTrace) for item in frozen_frame_traces):
            raise TypeError("frame_traces 只能包含 ReplayFrameTrace")
        object.__setattr__(self, "frame_traces", frozen_frame_traces)
        frozen_envelopes = tuple(
            _freeze_admission_value(item) for item in self.dll_trace_envelopes
        )
        if not all(isinstance(item, Mapping) for item in frozen_envelopes):
            raise TypeError("dll_trace_envelopes 只能包含标准 Trace 映射")
        object.__setattr__(self, "dll_trace_envelopes", frozen_envelopes)
        wire_frames = tuple(bytes(item) for item in self.dll_trace_wire_frames)
        if any(not item for item in wire_frames):
            raise TypeError("dll_trace_wire_frames 不能包含空记录")
        object.__setattr__(self, "dll_trace_wire_frames", wire_frames)
        if self.dll_trace_wire_session_end is not None:
            session_end = bytes(self.dll_trace_wire_session_end)
            if not session_end:
                raise TypeError("dll_trace_wire_session_end 不能是空记录")
            object.__setattr__(self, "dll_trace_wire_session_end", session_end)
        object.__setattr__(
            self,
            "wire_transport_verification",
            _freeze_admission_value(self.wire_transport_verification),
        )


class ReplayBackend(Protocol):
    """ABI 12 ctypes 适配器必须实现的最小高层接口。"""

    @property
    def identity(self) -> Mapping[str, Any]: ...

    def controller_reset(
        self, profile: Any, options: ReplayOptions
    ) -> tuple[Any, ControllerSnapshot]: ...

    def controller_step(
        self,
        controller: Any,
        event: ControllerEvent,
        elapsed_ms: int,
        *,
        frame: Any | None = None,
        pipeline: Any | None = None,
    ) -> ControllerSnapshot: ...

    def canonicalize(self, frame_record: Any) -> Any: ...

    def reset_accumulator(self, profile: Any, stage_id: int) -> Any: ...

    def analyze_stage(
        self,
        frame: Any,
        profile: Any,
        accum_context: Any,
        *,
        execution_mode: int,
        target_mode: int,
        retry_count: int,
        environment_mask: Any | None,
    ) -> PipelineSnapshot: ...

    def get_trace(self, controller: Any) -> Any: ...

    def encode_trace_wire_frame(self, **kwargs: Any) -> bytes: ...

    def encode_trace_wire_session_end(self, **kwargs: Any) -> bytes: ...


_TRANSACTION_IDENTITY_FIELDS = (
    "truth_group_id",
    "repeat_id",
    "session_id",
    "profile_hash",
    "profile_version",
    "hardware_param_set_id",
    "version",
)
_REQUIRED_FRAME_IDENTITY = (
    *_TRANSACTION_IDENTITY_FIELDS,
    "capture_id",
    "capture_sequence",
)
_IDENTITY_ALIASES = {
    "profile_hash": ("profile_hash", "profile_id", "profile"),
    "hardware_param_set_id": ("hardware_param_set_id", "hardware"),
    "version": ("version", "version_chain", "version_chain_id"),
}
_MISSING = object()


def _freeze_identity_value(value: Any) -> Any:
    """把帧身份转成不可变、可比较的值，避免回放期间身份被外部修改。"""

    if isinstance(value, Mapping):
        return tuple(
            sorted(
                (str(key), _freeze_identity_value(item))
                for key, item in value.items()
            )
        )
    if isinstance(value, (tuple, list)):
        return tuple(_freeze_identity_value(item) for item in value)
    if is_dataclass(value):
        return tuple(
            (item.name, _freeze_identity_value(getattr(value, item.name)))
            for item in fields(value)
        )
    if isinstance(value, (str, bytes, int, float, bool, type(None))):
        return value
    public = getattr(value, "__dict__", None)
    if isinstance(public, dict):
        return tuple(
            sorted(
                (str(key), _freeze_identity_value(item))
                for key, item in public.items()
                if not str(key).startswith("_")
            )
        )
    raise ReplayInputError("FRAME_IDENTITY_INVALID: 身份字段不可冻结")


def _identity_value(record: Any, canonical_name: str) -> Any:
    """从 identity 包装或兼容的帧字段读取一个完整事务身份字段。"""

    wrapped = record.get("identity") if isinstance(record, Mapping) else getattr(record, "identity", None)
    sources = (wrapped, record) if wrapped is not None else (record,)
    names = _IDENTITY_ALIASES.get(canonical_name, (canonical_name,))
    for source in sources:
        for name in names:
            value = source.get(name, _MISSING) if isinstance(source, Mapping) else getattr(source, name, _MISSING)
            if value is not _MISSING:
                return _freeze_identity_value(value)
    return _MISSING


def _frame_identity(record: Any) -> Mapping[str, Any]:
    values: dict[str, Any] = {}
    for name in _REQUIRED_FRAME_IDENTITY:
        value = _identity_value(record, name)
        if value is _MISSING or value == "":
            raise ReplayInputError(
                f"FRAME_IDENTITY_INCOMPLETE: 帧缺少 {name} 身份"
            )
        values[name] = value
    capture_id = values["capture_id"]
    if not isinstance(capture_id, str) or not capture_id.strip():
        raise ReplayInputError("FRAME_IDENTITY_INVALID: capture_id 必须为非空文本")
    sequence = values["capture_sequence"]
    if (
        not isinstance(sequence, int)
        or isinstance(sequence, bool)
        or not 1 <= sequence <= 0xFFFFFFFF
    ):
        raise ReplayInputError("FRAME_IDENTITY_INVALID: capture_sequence 必须位于 1..U32_MAX")
    profile_version = values["profile_version"]
    if (
        isinstance(profile_version, bool)
        or not isinstance(profile_version, int)
        or not 1 <= profile_version <= 0xFFFFFFFF
    ):
        raise ReplayInputError("FRAME_IDENTITY_INVALID: profile_version 必须位于 1..U32_MAX")
    session_id = values["session_id"]
    if not isinstance(session_id, str) or not session_id.strip():
        raise ReplayInputError("FRAME_IDENTITY_INVALID: session_id 必须为非空文本")
    return MappingProxyType(values)


def _admission_identity(admission: ReplayAdmission) -> Mapping[str, Any]:
    values: dict[str, Any] = {}
    for name in _TRANSACTION_IDENTITY_FIELDS:
        value = _identity_value(admission.identity, name)
        if value is _MISSING or value == "":
            raise ReplayInputError(
                f"INPUT_IDENTITY_INCOMPLETE: 准入身份缺少 {name}"
            )
        values[name] = value
    profile_version = values["profile_version"]
    if isinstance(profile_version, str) and profile_version.isdecimal():
        profile_version = int(profile_version)
    if (
        isinstance(profile_version, bool)
        or not isinstance(profile_version, int)
        or not 1 <= profile_version <= 0xFFFFFFFF
    ):
        raise ReplayInputError("INPUT_IDENTITY_INVALID: profile_version 必须位于 1..U32_MAX")
    values["profile_version"] = profile_version
    session_id = values["session_id"]
    if not isinstance(session_id, str) or not session_id.strip():
        raise ReplayInputError("INPUT_IDENTITY_INVALID: session_id 必须为非空文本")
    return MappingProxyType(values)


def _stage_identity_map(
    identity: Mapping[str, Any],
    field_name: str,
) -> Mapping[int, tuple[Any, ...]]:
    """读取按阶段组织的逐帧身份，拒绝标量兼容和隐式补段。"""

    raw = identity.get(field_name, _MISSING)
    if not isinstance(raw, Mapping):
        raise ReplayInputError(
            f"INPUT_IDENTITY_INCOMPLETE: {field_name} 必须是按阶段映射"
        )
    normalized: dict[int, tuple[Any, ...]] = {}
    for raw_stage, raw_values in raw.items():
        try:
            stage = int(raw_stage)
        except (TypeError, ValueError):
            raise ReplayInputError(f"INPUT_IDENTITY_INVALID: {field_name} 阶段无效") from None
        if stage not in (0, 1, 2) or stage in normalized:
            raise ReplayInputError(f"INPUT_IDENTITY_INVALID: {field_name} 阶段重复或越界")
        values = tuple(raw_values) if isinstance(raw_values, (tuple, list)) else (raw_values,)
        if not values:
            raise ReplayInputError(f"INPUT_IDENTITY_INVALID: {field_name} 阶段序列为空")
        normalized[stage] = values
    return MappingProxyType(normalized)


def _capture_sequences(identity: Mapping[str, Any]) -> Mapping[int, tuple[int, ...]]:
    raw = _stage_identity_map(identity, "capture_sequence")
    seen: set[int] = set()
    result: dict[int, tuple[int, ...]] = {}
    for stage, values in raw.items():
        normalized: list[int] = []
        for value in values:
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not 1 <= value <= 0xFFFFFFFF
            ):
                raise ReplayInputError("INPUT_IDENTITY_INVALID: capture_sequence 必须位于 1..U32_MAX")
            if value in seen:
                raise ReplayInputError("FRAME_REUSED: capture_sequence 不得跨帧重复")
            seen.add(value)
            normalized.append(value)
        result[stage] = tuple(normalized)
    return MappingProxyType(result)


def _capture_ids(identity: Mapping[str, Any]) -> Mapping[int, tuple[str, ...]]:
    raw = _stage_identity_map(identity, "capture_id_by_stage")
    seen: set[str] = set()
    result: dict[int, tuple[str, ...]] = {}
    for stage, values in raw.items():
        normalized: list[str] = []
        for value in values:
            if not isinstance(value, str) or not value.strip():
                raise ReplayInputError("INPUT_IDENTITY_INVALID: capture_id 必须为非空文本")
            if value in seen:
                raise ReplayInputError("FRAME_REUSED: capture_id 不得跨帧重复")
            seen.add(value)
            normalized.append(value)
        result[stage] = tuple(normalized)
    return MappingProxyType(result)


class StageFrameSource:
    """按阶段保存显式帧序列，并禁止回放时跨阶段或循环复用。"""

    def __init__(self, group_identity: str, frames: Mapping[int, Sequence[Any]]) -> None:
        if not group_identity:
            raise ReplayInputError("group_identity 不能为空")
        frozen: dict[int, tuple[Any, ...]] = {}
        identities: dict[int, tuple[Mapping[str, Any], ...]] = {}
        object_ids: set[int] = set()
        capture_ids: set[str] = set()
        capture_sequences: set[int] = set()
        common_identity: Mapping[str, Any] | None = None
        for raw_stage, records in frames.items():
            stage = int(raw_stage)
            if stage not in (0, 1, 2):
                raise ReplayInputError(f"非法阶段: {stage}")
            sequence = tuple(records)
            if not sequence:
                raise ReplayInputError(f"阶段 S{stage} 的显式帧序列为空")
            stage_identities: list[Mapping[str, Any]] = []
            for record in sequence:
                if id(record) in object_ids:
                    raise ReplayInputError("FRAME_REUSED: 同一帧对象不得重复进入帧源")
                object_ids.add(id(record))
                identity = _frame_identity(record)
                if identity["capture_id"] in capture_ids:
                    raise ReplayInputError("FRAME_REUSED: 同一 capture_id 不得重复进入帧源")
                if identity["capture_sequence"] in capture_sequences:
                    raise ReplayInputError("FRAME_REUSED: 同一 capture_sequence 不得重复进入帧源")
                capture_ids.add(identity["capture_id"])
                capture_sequences.add(identity["capture_sequence"])
                if identity["truth_group_id"] != group_identity:
                    raise ReplayInputError("CONFIG_MISMATCH: 帧身份与帧源真值组不一致")
                comparable = {
                    key: value
                    for key, value in identity.items()
                    if key in _TRANSACTION_IDENTITY_FIELDS
                }
                if common_identity is None:
                    common_identity = MappingProxyType(comparable)
                elif dict(common_identity) != comparable:
                    raise ReplayInputError("CONFIG_MISMATCH: 帧源事务身份不一致")
                stage_identities.append(identity)
            frozen[stage] = sequence
            identities[stage] = tuple(stage_identities)
        if common_identity is None:
            raise ReplayInputError("FRAME_IDENTITY_INCOMPLETE: 帧源没有完整事务身份")
        self._group_identity = group_identity
        self._frames = MappingProxyType(frozen)
        self._identities = MappingProxyType(identities)
        self._transaction_identity = common_identity
        self._cursor = {stage: 0 for stage in frozen}
        self._consumed_object_ids: set[int] = set()
        self._consumed_capture_ids: set[str] = set()

    @property
    def group_identity(self) -> str:
        return self._group_identity

    @property
    def transaction_identity(self) -> Mapping[str, Any]:
        return self._transaction_identity

    def take(self, stage_id: int) -> Any:
        """消费当前阶段下一帧；不存在时明确拒绝而不是借帧。"""

        stage = int(stage_id)
        sequence = self._frames.get(stage)
        index = self._cursor.get(stage, 0)
        if sequence is None or index >= len(sequence):
            raise ReplayInputError(
                f"DATA_MISSING: 真值组 {self._group_identity} 的 S{stage} "
                f"缺少第 {index + 1} 个显式采集帧"
            )
        record = sequence[index]
        object_id = id(record)
        if object_id in self._consumed_object_ids:
            raise ReplayInputError("FRAME_REUSED: 同一帧对象不得重复消费")
        current_identity = _frame_identity(record)
        if current_identity != self._identities[stage][index]:
            raise ReplayInputError("FRAME_IDENTITY_MUTATED: 帧身份在回放前发生变化")
        capture_id = current_identity["capture_id"]
        if capture_id in self._consumed_capture_ids:
            raise ReplayInputError("FRAME_REUSED: 同一 capture_id 不得重复消费")
        self._consumed_object_ids.add(object_id)
        self._consumed_capture_ids.add(capture_id)
        self._cursor[stage] = index + 1
        return record

    def frame_identity(self, stage_id: int, index: int) -> Mapping[str, Any]:
        stage = int(stage_id)
        try:
            return self._identities[stage][index]
        except (KeyError, IndexError):
            raise ReplayInputError("FRAME_IDENTITY_INVALID: 无法读取帧身份") from None

    def consumed(self) -> Mapping[int, int]:
        return MappingProxyType(dict(self._cursor))


class TofReplayService:
    """严格跟随公共 C 输出状态的一次完整离线测距会话。"""

    def __init__(self, backend: ReplayBackend) -> None:
        from .abi12 import Abi12Runtime

        if not isinstance(backend, Abi12Runtime):
            raise ReplayInputError(
                "PRODUCTION_BACKEND_REQUIRED: 正式回放只允许通过 Abi12Runtime"
            )
        self._backend = backend
        self._test_backend = False

    @classmethod
    def _for_test_backend(cls, backend: ReplayBackend) -> "TofReplayService":
        """仅供编排单测注入状态桩；生产代码不得调用。"""

        from .abi12 import Abi12Runtime

        if isinstance(backend, Abi12Runtime):
            raise ReplayInputError(
                "FAKE_BACKEND_REQUIRED: _for_test_backend 不得包装真实 Abi12Runtime"
            )
        instance = object.__new__(cls)
        instance._backend = backend
        instance._test_backend = True
        return instance

    def bind_profile_package(
        self,
        package: Any,
        acquisition_profile: Any,
    ) -> Any:
        """由真实候选包和采集基线生成受信任的 STP1 运行绑定。"""

        if self._test_backend:
            raise ReplayInputError("PRODUCTION_BACKEND_REQUIRED: 测试桩不能物化候选 Profile")
        from .profile_binding import bind_stage_policy_profile_package

        return bind_stage_policy_profile_package(
            self._backend,
            package,
            acquisition_profile,
        )

    def bind_candidate_profile_assembly(
        self,
        assembly: Any,
        acquisition_profile: Any,
        replay_admission_artifact: Any,
        replay_dataset_manifest: Any,
    ) -> Any:
        """把五类训练汇合候选绑定到原采集 Profile 和准入证据。"""

        if self._test_backend:
            raise ReplayInputError("PRODUCTION_BACKEND_REQUIRED: 测试桩不能物化候选 Profile")
        from .profile_binding import bind_candidate_profile_assembly

        return bind_candidate_profile_assembly(
            self._backend,
            assembly,
            acquisition_profile,
            replay_admission_artifact,
            replay_dataset_manifest,
        )

    @staticmethod
    def _check_snapshot(snapshot: ControllerSnapshot) -> None:
        try:
            state = ControllerState(snapshot.state)
        except (TypeError, ValueError):
            raise ReplayRuntimeError(
                f"公共 Controller 返回非法状态: {snapshot.state}"
            ) from None
        if snapshot.status != 0:
            raise ReplayRuntimeError(
                f"公共 Controller 失败: status={snapshot.status}, reason={snapshot.reason}"
            )
        if bool(snapshot.done) != (state is ControllerState.DONE):
            raise ReplayRuntimeError("STATE_DONE_MISMATCH: state 与 done 不一致")
        if snapshot.trace_step_count < 0:
            raise ReplayRuntimeError("TRACE_INVALID: step_count 不能为负数")
        if state in (ControllerState.STAGE_PREPARE, ControllerState.STAGE_ACQUIRE, ControllerState.STAGE_ANALYZE, ControllerState.STAGE_DECIDE) and int(snapshot.current_stage) not in (0, 1, 2):
            raise ReplayRuntimeError("STATE_INVALID: 阶段状态必须携带 S0/S1/S2")

    @staticmethod
    def _step(
        backend: ReplayBackend,
        controller: Any,
        snapshot: ControllerSnapshot,
        event: ControllerEvent,
        elapsed_ms: int,
        *,
        frame: Any | None = None,
        pipeline: Any | None = None,
    ) -> ControllerSnapshot:
        expected = {
            ControllerState.INIT: ControllerEvent.ADVANCE,
            ControllerState.DISPATCH: ControllerEvent.ADVANCE,
            ControllerState.STAGE_PREPARE: ControllerEvent.STAGE_PREPARED,
            ControllerState.STAGE_ACQUIRE: ControllerEvent.FRAME_ACQUIRED,
            ControllerState.STAGE_ANALYZE: ControllerEvent.ANALYSIS_READY,
            ControllerState.STAGE_DECIDE: ControllerEvent.ADVANCE,
            ControllerState.FINALIZE: ControllerEvent.ADVANCE,
        }.get(ControllerState(snapshot.state))
        if expected is None or expected is not event:
            raise ReplayRuntimeError(
                f"EVENT_STATE_MISMATCH: state={snapshot.state}, event={event}"
            )
        if event is ControllerEvent.FRAME_ACQUIRED and frame is None:
            raise ReplayRuntimeError("EVENT_INPUT_MISSING: FRAME_ACQUIRED 缺少帧")
        if event is ControllerEvent.ANALYSIS_READY and pipeline is None:
            raise ReplayRuntimeError("EVENT_INPUT_MISSING: ANALYSIS_READY 缺少分析输出")
        result = backend.controller_step(
            controller, event, elapsed_ms, frame=frame, pipeline=pipeline
        )
        TofReplayService._check_snapshot(result)
        return result

    def _check_trace(self, trace: Any, snapshot: ControllerSnapshot) -> None:
        if trace is None:
            raise ReplayRuntimeError("TRACE_INVALID: 公共 Controller 未返回 Trace")
        def get(name: str, default: Any = _MISSING) -> Any:
            if isinstance(trace, Mapping):
                return trace.get(name, default)
            return getattr(trace, name, default)
        structured = any(get(name) is not _MISSING for name in ("step_count", "capacity", "trace_schema_version"))
        if structured:
            step_count = get("step_count")
            capacity = get("capacity")
            schema = get("trace_schema_version")
            if _MISSING in (step_count, capacity, schema):
                raise ReplayRuntimeError("TRACE_INVALID: Trace schema/capacity/step_count 不完整")
            if int(step_count) < 0 or int(capacity) <= 0 or int(step_count) > int(capacity):
                raise ReplayRuntimeError("TRACE_INVALID: Trace step_count 超出 capacity")
            expected_schema = self._backend.identity.get("trace_schema_version")
            if expected_schema is not None and int(schema) != int(expected_schema):
                raise ReplayRuntimeError("TRACE_SCHEMA_MISMATCH: Trace schema 不匹配")
            expected_capacity = self._backend.identity.get("max_trace_steps")
            if expected_capacity is not None and int(capacity) != int(expected_capacity):
                raise ReplayRuntimeError("TRACE_CAPACITY_MISMATCH: Trace capacity 不匹配")
            if bool(get("overflowed", False)):
                raise ReplayRuntimeError("TRACE_INVALID: Trace 已溢出")
            if int(step_count) != int(snapshot.trace_step_count):
                raise ReplayRuntimeError("TRACE_STEP_COUNT_MISMATCH: Trace 与 Controller 不一致")
            struct_size = get("struct_size")
            if struct_size is not _MISSING and int(struct_size) <= 0:
                raise ReplayRuntimeError("TRACE_INVALID: struct_size 无效")
            return
        try:
            trace_length = len(trace)
        except TypeError:
            raise ReplayRuntimeError("TRACE_INVALID: Trace 不是可验收结构") from None
        if trace_length != int(snapshot.trace_step_count):
            raise ReplayRuntimeError("TRACE_STEP_COUNT_MISMATCH: Trace 与 Controller 不一致")

    def run(
        self,
        *,
        admission: ReplayAdmission,
        frame_source: StageFrameSource,
        profile: Any | None = None,
        profile_binding: Any | None = None,
        options: ReplayOptions | None = None,
        wire_identity_override: ReplayWireIdentityOverride | None = None,
    ) -> ReplayRunResult:
        """执行准入后的完整会话，算法动作只来自公共 C。"""

        if type(admission) is not ReplayAdmission:
            raise ReplayInputError("ADMISSION_PROOF_REQUIRED: admission 类型无效")
        if wire_identity_override is not None and (
            self._test_backend or type(wire_identity_override) is not ReplayWireIdentityOverride
        ):
            raise ReplayInputError(
                "S1_WIRE_IDENTITY_INVALID: 预计算身份只允许真实公共DLL严格入口"
            )
        if profile is not None and profile_binding is not None:
            raise ReplayInputError("PROFILE_INPUT_CONFLICT: profile 与 profile_binding 不能同时提供")
        if profile is None and profile_binding is None:
            raise ReplayInputError("PROFILE_INPUT_MISSING: 必须提供当前 Profile 或候选绑定")

        artifact_identity: Mapping[str, Any] = MappingProxyType({})
        manifest_identity: Mapping[str, Any] = MappingProxyType({})
        if self._test_backend:
            if admission._proof is not _TEST_ADMISSION_PROOF:
                raise ReplayInputError(
                    "TEST_ADMISSION_PROOF_REQUIRED: fake backend 只接受 _for_test proof"
                )
        else:
            if admission._proof is _VERIFIED_ADMISSION_PROOF:
                # 这是正式 run 的第一条信任边界；必须先复验，再触碰 Profile/DLL。
                from .admission_bridge import reverify_replay_admission

                artifact_identity, manifest_identity = reverify_replay_admission(
                    admission
                )
            elif (
                admission._proof is _SYNTHETIC_FIXTURE_PROOF
                and admission.level.upper() == "SYNTHETIC"
                and admission.evidence_scope == "CONTROL_AND_INTERFACE_ONLY"
            ):
                # 历史确定性夹具只保留接口/状态机回归资格，永不映射数据等级。
                artifact_identity = MappingProxyType(
                    {"status": "LEGACY_SYNTHETIC_FIXTURE_ONLY"}
                )
                manifest_identity = MappingProxyType(
                    {"status": "LEGACY_SYNTHETIC_FIXTURE_ONLY"}
                )
            else:
                raise ReplayInputError(
                    "ADMISSION_ARTIFACT_REQUIRED: 正式回放必须绑定 Artifact + Manifest v2"
                )

        active_profile = profile
        binding_identity: Mapping[str, Any] | None = None
        if profile_binding is not None:
            if self._test_backend:
                raise ReplayInputError("PRODUCTION_BACKEND_REQUIRED: 测试桩不能执行候选绑定")
            from .profile_binding import (
                CandidateProfileBinding,
                ProfileBindingError,
                ReplayProfileBinding,
            )

            if type(profile_binding) not in (
                ReplayProfileBinding,
                CandidateProfileBinding,
            ):
                raise ReplayInputError("PROFILE_BINDING_PROOF_REQUIRED")
            try:
                profile_binding.verify(self._backend)
            except ProfileBindingError as exc:
                raise ReplayInputError(f"PROFILE_BINDING_INVALID: {exc}") from exc
            # 后续每次 ABI 调用继续传 Binding，使候选运行图在调用前后都复验。
            active_profile = profile_binding
            binding_identity = profile_binding.identity

        if not admission.accepted:
            reasons = ",".join(admission.reason_codes) or "UNSPECIFIED"
            raise ReplayInputError(f"INPUT_INCOMPLETE: 数据未准入 ({reasons})")
        if admission.identity.get("truth_group_id") not in (
            None,
            frame_source.group_identity,
        ):
            raise ReplayInputError("CONFIG_MISMATCH: 准入身份与帧源真值组不一致")
        expected_identity = _admission_identity(admission)
        source_identity = frame_source.transaction_identity
        for name in _TRANSACTION_IDENTITY_FIELDS:
            source_value = source_identity[name]
            expected_value = expected_identity[name]
            if name == "profile_version":
                source_value = int(source_value)
                expected_value = int(expected_value)
            if source_value != expected_value:
                raise ReplayInputError(
                    f"CONFIG_MISMATCH: 准入身份与帧源 {name} 不一致"
                )
        expected_sequences = _capture_sequences(admission.identity)
        expected_capture_ids = _capture_ids(admission.identity)
        actual_sequences = {
            stage: tuple(identity["capture_sequence"] for identity in identities)
            for stage, identities in frame_source._identities.items()
        }
        actual_capture_ids = {
            stage: tuple(identity["capture_id"] for identity in identities)
            for stage, identities in frame_source._identities.items()
        }
        if dict(expected_sequences) != actual_sequences:
            raise ReplayInputError("CONFIG_MISMATCH: capture_sequence 与准入身份不一致")
        if dict(expected_capture_ids) != actual_capture_ids:
            raise ReplayInputError("CONFIG_MISMATCH: capture_id 与准入身份不一致")

        if not self._test_backend:
            profile_identity = self._backend.profile_identity(active_profile)
            if binding_identity is None:
                if profile_identity["profile_hash"].lower() != str(
                    expected_identity["profile_hash"]
                ).lower():
                    raise ReplayInputError("CONFIG_MISMATCH: 实际 Profile hash 与准入身份不一致")
                if int(profile_identity["profile_version"]) != int(
                    expected_identity["profile_version"]
                ):
                    raise ReplayInputError("CONFIG_MISMATCH: 实际 Profile version 与准入身份不一致")
                binding_identity = MappingProxyType(
                    {
                        "acquisition_profile_hash": str(expected_identity["profile_hash"]).upper(),
                        "acquisition_profile_version": int(expected_identity["profile_version"]),
                        "applied_profile_hash": str(expected_identity["profile_hash"]).upper(),
                        "applied_profile_version": int(expected_identity["profile_version"]),
                        "profile_package_sha256": None,
                        "profile_package_crc32": None,
                        "public_c_sha256": self._backend.identity.get("dll_sha256"),
                        "runtime_dll_sha256": self._backend.identity.get("dll_sha256"),
                    }
                )
            else:
                if str(binding_identity["acquisition_profile_hash"]).lower() != str(
                    expected_identity["profile_hash"]
                ).lower():
                    raise ReplayInputError("CONFIG_MISMATCH: 候选绑定的采集 Profile hash 不一致")
                if int(binding_identity["acquisition_profile_version"]) != int(
                    expected_identity["profile_version"]
                ):
                    raise ReplayInputError("CONFIG_MISMATCH: 候选绑定的采集 Profile version 不一致")
                if profile_identity["profile_hash"].lower() != str(
                    binding_identity["applied_profile_hash"]
                ).lower():
                    raise ReplayInputError("CONFIG_MISMATCH: 实际应用 Profile hash 与候选绑定不一致")
                if int(profile_identity["profile_version"]) != int(
                    binding_identity["applied_profile_version"]
                ):
                    raise ReplayInputError("CONFIG_MISMATCH: 实际应用 Profile version 与候选绑定不一致")
        elif binding_identity is None:
            binding_identity = MappingProxyType(
                {
                    "acquisition_profile_hash": str(expected_identity["profile_hash"]),
                    "acquisition_profile_version": int(expected_identity["profile_version"]),
                    "applied_profile_hash": str(expected_identity["profile_hash"]),
                    "applied_profile_version": int(expected_identity["profile_version"]),
                    "profile_package_sha256": None,
                    "profile_package_crc32": None,
                    "public_c_sha256": self._backend.identity.get("dll_sha256"),
                    "runtime_dll_sha256": self._backend.identity.get("dll_sha256"),
                }
            )

        active_options = options or ReplayOptions()
        controller, snapshot = self._backend.controller_reset(active_profile, active_options)
        self._check_snapshot(snapshot)

        elapsed_ms = 0
        host_steps = 0
        pipeline_steps = 0
        current_frame: Any | None = None
        current_frame_identity: Mapping[str, Any] | None = None
        current_stage_frame_index: int | None = None
        environment_mask: Any | None = None
        accum_contexts: dict[int, Any] = {}
        frame_traces: list[ReplayFrameTrace] = []
        trace_canonical_frames: list[Any] = []
        trace_frame_identities: list[Mapping[str, Any]] = []
        trace_pipelines: list[PipelineSnapshot] = []
        trace_decisions: list[ControllerSnapshot] = []
        trace_policy_decisions: list[Any] = []
        pending_frame_trace: tuple[
            int, int, int, Mapping[str, Any], Any, PipelineSnapshot
        ] | None = None

        while snapshot.state != ControllerState.DONE:
            host_steps += 1
            if host_steps > active_options.host_step_limit:
                raise ReplayRuntimeError("HOST_LOOP_LIMIT: 上位机编排步数超过限制")
            elapsed_ms += 1

            if snapshot.state in (
                ControllerState.INIT,
                ControllerState.DISPATCH,
                ControllerState.FINALIZE,
            ):
                snapshot = self._step(backend=self._backend, controller=controller, snapshot=snapshot, event=ControllerEvent.ADVANCE, elapsed_ms=elapsed_ms)
                continue

            if snapshot.state == ControllerState.STAGE_DECIDE:
                if pending_frame_trace is None:
                    raise ReplayRuntimeError(
                        "INTERNAL_STATE: STAGE_DECIDE 缺少对应的逐帧 Pipeline 事实"
                    )
                decision_snapshot = self._step(
                    backend=self._backend,
                    controller=controller,
                    snapshot=snapshot,
                    event=ControllerEvent.ADVANCE,
                    elapsed_ms=elapsed_ms,
                )
                (
                    trace_frame_index,
                    trace_stage,
                    trace_stage_frame_index,
                    trace_frame_identity,
                    trace_canonical_frame,
                    trace_pipeline,
                ) = pending_frame_trace
                policy_decision: Any | None = None
                if not self._test_backend:
                    # Controller 内部已经消费同一 PolicyInput；这里再次调用纯函数式
                    # 公共决策器只为取得完整分数/边界 Trace，并在 envelope 服务中与
                    # Controller 实际动作交叉核对，不在 Python 中重算策略。
                    policy_decision = self._backend.decide_stage(
                        trace_pipeline.raw_output.policy_input,
                        active_profile,
                        trace_stage,
                    )
                frame_traces.append(
                    _build_replay_frame_trace(
                        frame_index=trace_frame_index,
                        stage_id=trace_stage,
                        stage_frame_index=trace_stage_frame_index,
                        frame_identity=trace_frame_identity,
                        pipeline=trace_pipeline,
                        controller=decision_snapshot,
                    )
                )
                trace_pipelines.append(trace_pipeline)
                trace_canonical_frames.append(trace_canonical_frame)
                trace_frame_identities.append(trace_frame_identity)
                trace_decisions.append(decision_snapshot)
                trace_policy_decisions.append(policy_decision)
                pending_frame_trace = None
                snapshot = decision_snapshot
                continue

            if snapshot.state == ControllerState.STAGE_PREPARE:
                stage = int(snapshot.current_stage)
                accum_contexts[stage] = self._backend.reset_accumulator(active_profile, stage)
                current_frame = None
                current_frame_identity = None
                current_stage_frame_index = None
                environment_mask = None
                snapshot = self._step(backend=self._backend, controller=controller, snapshot=snapshot, event=ControllerEvent.STAGE_PREPARED, elapsed_ms=elapsed_ms)
                continue

            if snapshot.state == ControllerState.STAGE_ACQUIRE:
                stage = int(snapshot.current_stage)
                record = frame_source.take(stage)
                current_stage_frame_index = int(frame_source.consumed()[stage])
                current_frame_identity = frame_source.frame_identity(
                    stage, current_stage_frame_index - 1
                )
                current_frame = self._backend.canonicalize(record)
                environment_mask = None
                snapshot = self._step(backend=self._backend, controller=controller, snapshot=snapshot, event=ControllerEvent.FRAME_ACQUIRED, elapsed_ms=elapsed_ms, frame=current_frame)
                continue

            if snapshot.state == ControllerState.STAGE_ANALYZE:
                stage = int(snapshot.current_stage)
                if (
                    current_frame is None
                    or current_frame_identity is None
                    or current_stage_frame_index is None
                    or stage not in accum_contexts
                ):
                    raise ReplayRuntimeError(
                        "INTERNAL_STATE: ANALYZE 缺少当前标准帧或累加上下文"
                    )
                pipeline = self._backend.analyze_stage(
                    current_frame,
                    active_profile,
                    accum_contexts[stage],
                    execution_mode=active_options.execution_mode,
                    target_mode=active_options.target_mode,
                    retry_count=snapshot.retry_count,
                    environment_mask=environment_mask,
                )
                pipeline_steps += 1
                if pipeline.status != 0:
                    raise ReplayRuntimeError(
                        f"StagePipeline 失败: status={pipeline.status}, "
                        f"reason={pipeline.reason}"
                    )
                if pipeline.accumulation_updated:
                    if pipeline.next_accum_context is None:
                        raise ReplayRuntimeError(
                            "ACCUM_STATE_CONFLICT: 更新标志为真但没有下一上下文"
                        )
                    accum_contexts[stage] = pipeline.next_accum_context
                environment_mask = pipeline.environment_mask
                analysis_snapshot = self._step(backend=self._backend, controller=controller, snapshot=snapshot, event=ControllerEvent.ANALYSIS_READY, elapsed_ms=elapsed_ms, pipeline=pipeline.raw_output)
                if pending_frame_trace is not None:
                    raise ReplayRuntimeError(
                        "INTERNAL_STATE: 上一帧逐帧 Trace 尚未完成决策提交"
                    )
                pending_frame_trace = (
                    pipeline_steps,
                    stage,
                    current_stage_frame_index,
                    current_frame_identity,
                    current_frame,
                    pipeline,
                )
                snapshot = analysis_snapshot
                continue

            raise ReplayRuntimeError(f"未支持的公共 Controller 状态: {snapshot.state}")

        evidence_scope = admission.evidence_scope
        trace = self._backend.get_trace(controller)
        self._check_trace(trace, snapshot)
        dll_trace_envelopes: tuple[Mapping[str, Any], ...] = ()
        dll_trace_wire_frames: tuple[bytes, ...] = ()
        dll_trace_wire_session_end: bytes | None = None
        wire_transport_verification: Mapping[str, Any] = {
            "status": "NOT_RUN",
            "byte_equivalent": False,
            "maximum_chunk_bytes": 192,
            "frame_chunk_sizes": (),
            "session_chunk_sizes": (),
        }
        if not self._test_backend:
            # 生产 envelope 的唯一事实源改为公共 C portable Wire。Python 只
            # 校验、解码和展示，不能再从 ctypes 对象直接拼十模块业务字段。
            from .trace_wire_decoder_service import (
                build_trace_wire_envelopes,
                decode_trace_wire_record,
            )
            step_count = int(getattr(trace, "step_count", 0))
            if not (
                step_count
                == len(trace_canonical_frames)
                == len(trace_frame_identities)
                == len(trace_pipelines)
                == len(trace_policy_decisions)
            ):
                raise ReplayRuntimeError(
                    "TRACE_STEP_COUNT_MISMATCH: Wire 同帧事实数量与 Controller Trace 不一致"
                )
            if (
                wire_identity_override is not None
                and len(wire_identity_override.frames) != step_count
            ):
                raise ReplayRuntimeError(
                    "S1_WIRE_IDENTITY_COUNT_MISMATCH: MCU FRAME数量与DLL Trace不一致"
                )
            session_id = str(expected_identity["session_id"]).strip()
            encoded_frames: list[bytes] = []
            decoded_frames: list[Mapping[str, Any]] = []
            frame_chunk_sizes: list[tuple[int, ...]] = []
            for index, (
                canonical_frame,
                frame_identity,
                pipeline_snapshot,
                policy_decision,
            ) in enumerate(
                zip(
                    trace_canonical_frames,
                    trace_frame_identities,
                    trace_pipelines,
                    trace_policy_decisions,
                    strict=True,
                )
            ):
                controller_step = trace.steps[index]
                s1_identity = (
                    wire_identity_override.frames[index]
                    if wire_identity_override is not None
                    else None
                )
                if s1_identity is not None and s1_identity.stage_id != int(
                    canonical_frame.frame.stage_id
                ):
                    raise ReplayRuntimeError(
                        "S1_WIRE_IDENTITY_STAGE_MISMATCH: MCU与DLL逐帧阶段不一致"
                    )
                wire_sequence = (
                    s1_identity.capture_sequence
                    if s1_identity is not None
                    else int(frame_identity["capture_sequence"])
                )
                wire_record = self._backend.encode_trace_wire_frame(
                    frame_sequence=wire_sequence,
                    capture_id=str(frame_identity["capture_id"]),
                    session_id=session_id,
                    frame=canonical_frame,
                    pipeline=pipeline_snapshot,
                    policy_decision=policy_decision,
                    controller_step=controller_step,
                    capture_id_sha256=(
                        s1_identity.capture_id_sha256
                        if s1_identity is not None
                        else None
                    ),
                    session_id_sha256=(
                        wire_identity_override.session_id_sha256
                        if wire_identity_override is not None
                        else None
                    ),
                )
                encoded_frames.append(wire_record)
                if active_options.verify_wire_chunk_equivalence:
                    chunks = self._backend.encode_trace_wire_frame_chunks(
                        frame_sequence=wire_sequence,
                        capture_id=str(frame_identity["capture_id"]),
                        session_id=session_id,
                        frame=canonical_frame,
                        pipeline=pipeline_snapshot,
                        policy_decision=policy_decision,
                        controller_step=controller_step,
                        capture_id_sha256=(
                            s1_identity.capture_id_sha256
                            if s1_identity is not None
                            else None
                        ),
                        session_id_sha256=(
                            wire_identity_override.session_id_sha256
                            if wire_identity_override is not None
                            else None
                        ),
                    )
                    if b"".join(chunks) != wire_record:
                        raise ReplayRuntimeError(
                            "TRACE_WIRE_TRANSPORT_MISMATCH: FRAME 连续缓冲与 MCU 分块字节不一致"
                        )
                    frame_chunk_sizes.append(tuple(len(chunk) for chunk in chunks))
                decoded_frames.append(
                    decode_trace_wire_record(
                        wire_record,
                        capture_id=(
                            str(frame_identity["capture_id"])
                            if s1_identity is None
                            else None
                        ),
                        session_id=(
                            session_id if wire_identity_override is None else None
                        ),
                    )
                )
            dll_trace_wire_session_end = (
                self._backend.encode_trace_wire_session_end(
                    session_sequence=step_count,
                    session_id=session_id,
                    controller_state=int(snapshot.state),
                    profile=active_profile,
                    result=snapshot.result,
                    session_id_sha256=(
                        wire_identity_override.session_id_sha256
                        if wire_identity_override is not None
                        else None
                    ),
                )
            )
            session_chunk_sizes: tuple[int, ...] = ()
            if active_options.verify_wire_chunk_equivalence:
                session_chunks = self._backend.encode_trace_wire_session_end_chunks(
                    session_sequence=step_count,
                    session_id=session_id,
                    controller_state=int(snapshot.state),
                    profile=active_profile,
                    result=snapshot.result,
                    session_id_sha256=(
                        wire_identity_override.session_id_sha256
                        if wire_identity_override is not None
                        else None
                    ),
                )
                if b"".join(session_chunks) != dll_trace_wire_session_end:
                    raise ReplayRuntimeError(
                        "TRACE_WIRE_TRANSPORT_MISMATCH: SESSION_END 连续缓冲与 MCU 分块字节不一致"
                    )
                session_chunk_sizes = tuple(len(chunk) for chunk in session_chunks)
                wire_transport_verification = {
                    "status": "PASS",
                    "byte_equivalent": True,
                    "maximum_chunk_bytes": 192,
                    "frame_chunk_sizes": tuple(frame_chunk_sizes),
                    "session_chunk_sizes": session_chunk_sizes,
                }
            decoded_session_end = decode_trace_wire_record(
                dll_trace_wire_session_end,
                session_id=session_id if wire_identity_override is None else None,
            )
            dll_trace_wire_frames = tuple(encoded_frames)
            dll_trace_envelopes = build_trace_wire_envelopes(
                frame_records=tuple(decoded_frames),
                session_end=decoded_session_end,
                build_id=str(self._backend.identity["build_id"]),
            )
        return ReplayRunResult(
            runtime_identity=self._backend.identity,
            admission_level=admission.level,
            admission_identity=admission.identity,
            admission_artifact_identity=artifact_identity,
            dataset_manifest_identity=manifest_identity,
            profile_binding_identity=binding_identity,
            final_controller=snapshot,
            trace=trace,
            consumed_frames=frame_source.consumed(),
            pipeline_steps=pipeline_steps,
            evidence_scope=evidence_scope,
            frame_traces=tuple(frame_traces),
            dll_trace_envelopes=dll_trace_envelopes,
            dll_trace_wire_frames=dll_trace_wire_frames,
            dll_trace_wire_session_end=dll_trace_wire_session_end,
            wire_transport_verification=wire_transport_verification,
        )
