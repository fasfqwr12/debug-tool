"""统一真实信号、饱和状态与环境疑似门限的确定性训练服务。

输入特征必须来自公共 WaveProcess，不允许上位机重新找峰。训练器按阶段搜索
z、局部/全局余量、脉宽和头尾保护门限；真实普通、饱和可算、饱和不可算与
环境疑似均属于信号证据，噪声属于拒绝证据。环境参数只负责疑似近端散射的
重采或后跳，不参与 B/L，也不改变候选原始波形。
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from . import abi12
from .frame_contract import StageId
from .profile_contract import CanonicalBlock
from .training_common import (
    TrainingDataError,
    TrainingDeltaArtifact,
    limited_product,
    ppm,
    ratio_ppm,
    require_bool,
    require_int,
    require_mapping,
    require_sequence,
    require_text,
    select_grid,
)
from .training_dataset_collection import parse_collection_bound_training_identity


SIGNAL_JUDGE_TRAINING_SCHEMA_VERSION = 1
_POSITIVE_LABELS = frozenset(
    {
        "REAL_NORMAL",
        "REAL_SATURATED_CALCULABLE",
        "REAL_SATURATED_UNCALCULABLE",
        "ENVIRONMENT_SUSPECTED",
    }
)
_KNOWN_LABELS = _POSITIVE_LABELS | {"NOISE"}


@dataclass(frozen=True, slots=True)
class SignalJudgeObservation:
    """公共候选特征与受控类别标签；真值只用于训练，不进入在线判断。"""

    stage_id: StageId
    label: str
    z_x100: int
    local_margin_adc: int
    global_margin_adc: int
    width_x100: int
    peak_index: int
    wave_sample_count: int
    saturation_observed: bool


def _observation(index: int, raw: Any) -> SignalJudgeObservation:
    item = require_mapping(f"observations[{index}]", raw)
    try:
        stage = StageId(
            require_int(
                f"observations[{index}].stage_id",
                item.get("stage_id"),
                minimum=0,
                maximum=2,
            )
        )
    except ValueError as exc:
        raise TrainingDataError(f"observations[{index}].stage_id 非法") from exc
    label = require_text(f"observations[{index}].label", item.get("label")).upper()
    if label not in _KNOWN_LABELS:
        raise TrainingDataError(
            f"observations[{index}].label 不在固定信号类别中: {label}"
        )
    wave_count = require_int(
        f"observations[{index}].wave_sample_count",
        item.get("wave_sample_count"),
        minimum=1,
        maximum=2700,
    )
    peak = require_int(
        f"observations[{index}].peak_index",
        item.get("peak_index"),
        minimum=0,
        maximum=wave_count - 1,
    )
    saturated = require_bool(
        f"observations[{index}].saturation_observed",
        item.get("saturation_observed"),
    )
    if label == "REAL_NORMAL" and saturated:
        raise TrainingDataError(f"observations[{index}] 普通信号不能声明饱和")
    if label.startswith("REAL_SATURATED") and not saturated:
        raise TrainingDataError(f"observations[{index}] 饱和类别必须声明饱和")
    return SignalJudgeObservation(
        stage_id=stage,
        label=label,
        z_x100=require_int(
            f"observations[{index}].z_x100",
            item.get("z_x100"),
            minimum=-0x80000000,
            maximum=0x7FFFFFFF,
        ),
        local_margin_adc=require_int(
            f"observations[{index}].local_margin_adc",
            item.get("local_margin_adc"),
            minimum=-0x8000,
            maximum=0x7FFF,
        ),
        global_margin_adc=require_int(
            f"observations[{index}].global_margin_adc",
            item.get("global_margin_adc"),
            minimum=-0x8000,
            maximum=0x7FFF,
        ),
        width_x100=require_int(
            f"observations[{index}].width_x100",
            item.get("width_x100"),
            minimum=0,
            maximum=0xFFFF,
        ),
        peak_index=peak,
        wave_sample_count=wave_count,
        saturation_observed=saturated,
    )


def _passes(row: SignalJudgeObservation, candidate: tuple[int, ...]) -> bool:
    """逐项等效现有 Legacy i2 Profile 门限，不在此计算质量分数。"""

    min_z, min_local, min_global, min_width, max_width, head_guard, tail_guard = candidate
    signal_gate = (
        row.z_x100 >= min_z
        and row.local_margin_adc >= min_local
        and row.global_margin_adc >= min_global
    )
    window_gate = (
        row.peak_index > head_guard
        and row.wave_sample_count > tail_guard
        and row.peak_index < row.wave_sample_count - tail_guard
    )
    width_gate = row.width_x100 >= min_width and (
        row.saturation_observed or row.width_x100 <= max_width
    )
    return signal_gate and window_gate and width_gate


def _candidate_axes(rows: tuple[SignalJudgeObservation, ...]) -> tuple[tuple[int, ...], ...]:
    positives = tuple(item for item in rows if item.label in _POSITIVE_LABELS)
    normal = tuple(item for item in positives if not item.saturation_observed)
    source_for_max = normal or positives
    z_values = select_grid(
        (0, *(item.z_x100 for item in rows), *(item.z_x100 + 1 for item in rows)),
        maximum_points=3,
    )
    local_values = select_grid(
        (0, *(max(0, item.local_margin_adc) for item in rows), *(max(0, item.local_margin_adc + 1) for item in rows)),
        maximum_points=3,
    )
    global_values = select_grid(
        (0, *(max(0, item.global_margin_adc) for item in rows), *(max(0, item.global_margin_adc + 1) for item in rows)),
        maximum_points=3,
    )
    min_width_values = select_grid(
        (0, *(item.width_x100 for item in rows), *(min(0xFFFF, item.width_x100 + 1) for item in rows)),
        maximum_points=3,
    )
    max_width_values = select_grid(
        (*(item.width_x100 for item in source_for_max), 0xFFFF), maximum_points=3
    )
    head_values = select_grid(
        (0, *(item.peak_index for item in rows)), maximum_points=3
    )
    tail_values = select_grid(
        (0, *(max(0, item.wave_sample_count - item.peak_index - 1) for item in rows)),
        maximum_points=3,
    )
    return (
        z_values,
        local_values,
        global_values,
        min_width_values,
        max_width_values,
        head_values,
        tail_values,
    )


def _train_signal_stage(
    stage: StageId,
    rows: tuple[SignalJudgeObservation, ...],
    constraints: Mapping[str, Any],
) -> tuple[CanonicalBlock, Mapping[str, Any]]:
    positives = tuple(item for item in rows if item.label in _POSITIVE_LABELS)
    noise = tuple(item for item in rows if item.label == "NOISE")
    if not positives or not noise:
        raise TrainingDataError(f"{stage.name} 必须同时覆盖真实候选和 NOISE")
    false_reject_limit = ppm(
        "constraints.real_false_reject_max_ppm",
        constraints.get("real_false_reject_max_ppm"),
        default=0,
    )
    false_accept_limit = ppm(
        "constraints.noise_false_accept_max_ppm",
        constraints.get("noise_false_accept_max_ppm"),
        default=0,
    )
    axes = _candidate_axes(rows)
    feasible: list[tuple[tuple[int, ...], Mapping[str, Any]]] = []
    candidate_count = 0
    for candidate in limited_product(*axes):
        if candidate[3] > candidate[4]:
            continue
        if candidate[5] > 0xFFFF or candidate[6] > 0xFFFF:
            continue
        candidate_count += 1
        rejected = sum(not _passes(item, candidate) for item in positives)
        accepted_noise = sum(_passes(item, candidate) for item in noise)
        false_reject_ppm = ratio_ppm(rejected, len(positives))
        false_accept_ppm = ratio_ppm(accepted_noise, len(noise))
        if (
            false_reject_ppm <= false_reject_limit
            and false_accept_ppm <= false_accept_limit
        ):
            class_counts = {
                label: sum(item.label == label for item in rows)
                for label in sorted(_KNOWN_LABELS)
            }
            feasible.append(
                (
                    candidate,
                    MappingProxyType(
                        {
                            "real_count": len(positives),
                            "noise_count": len(noise),
                            "real_false_rejected": rejected,
                            "noise_false_accepted": accepted_noise,
                            "real_false_reject_ppm": false_reject_ppm,
                            "noise_false_accept_ppm": false_accept_ppm,
                            "class_counts": MappingProxyType(class_counts),
                        }
                    ),
                )
            )
    if not feasible:
        raise TrainingDataError(
            f"{stage.name} 判真门限无可行解：信号与噪声不可分，需调整硬件并重采"
        )
    winner, metrics = min(
        feasible,
        key=lambda item: (
            item[1]["real_false_rejected"],
            item[1]["noise_false_accepted"],
            -item[0][0],
            -item[0][1],
            -item[0][2],
            -item[0][3],
            item[0][4],
            -item[0][5],
            -item[0][6],
        ),
    )
    min_z, min_local, min_global, min_width, max_width, head_guard, tail_guard = winner
    block = CanonicalBlock(
        section_id="SIGNAL_JUDGE",
        schema_version=1,
        payload={
            "stage_id": int(stage),
            "algorithm_id": abi12.TOF_SIGNAL_ALGORITHM_UNIFIED_THRESHOLD_V1,
            "algorithm_version": (
                abi12.TOF_UNIFIED_SIGNAL_THRESHOLD_ALGORITHM_VERSION
            ),
            "min_z_x100": max(0, min(0xFFFF, min_z)),
            "min_local_margin_adc": max(0, min(0xFFFF, min_local)),
            "min_global_margin_adc": max(0, min(0xFFFF, min_global)),
            "min_width_x100": min_width,
            "max_width_x100": max_width,
            "head_guard_bins": head_guard,
            "tail_guard_bins": tail_guard,
        },
    )
    return block, MappingProxyType(
        {**dict(metrics), "candidate_count": candidate_count}
    )


def _environment_block(
    stage: StageId,
    rows: tuple[SignalJudgeObservation, ...],
    request: Mapping[str, Any],
) -> CanonicalBlock:
    """环境样本存在时生成 ENV1 窗口；固定复核参数由试验配方显式给出。"""

    environment = tuple(item for item in rows if item.label == "ENVIRONMENT_SUSPECTED")
    config_root = request.get("environment_config", {})
    config_map = require_mapping("environment_config", config_root)
    raw = config_map.get(str(int(stage)), config_map.get(stage.name, {}))
    config = require_mapping(f"environment_config.{stage.name}", raw)
    enabled = bool(environment) or bool(config.get("enabled", False))
    if not enabled:
        return CanonicalBlock(
            section_id="ENVIRONMENT",
            schema_version=1,
            payload={"stage_id": int(stage), "capability_mask": abi12.TOF_ENV_CAPABILITY_NONE},
        )
    if not environment:
        raise TrainingDataError(f"{stage.name} 启用环境门但没有 ENVIRONMENT_SUSPECTED 样本")
    suspect_start = min(item.peak_index for item in environment)
    suspect_end = max(item.peak_index for item in environment) + 1
    wave_count = min(item.wave_sample_count for item in rows)
    unresolved_default = (
        abi12.TOF_ENV_ACTION_RETRY_STAGE
        if stage is StageId.S2
        else abi12.TOF_ENV_ACTION_NEXT_STAGE
    )
    unresolved = require_int(
        f"environment_config.{stage.name}.unresolved_action",
        config.get("unresolved_action", unresolved_default),
        minimum=0,
        maximum=0xFF,
    )
    if stage is StageId.S2 and unresolved == abi12.TOF_ENV_ACTION_NEXT_STAGE:
        raise TrainingDataError("S2 环境未决动作不能后跳")
    def value(name: str, default: int, maximum: int = 0xFFFFFFFF) -> int:
        return require_int(
            f"environment_config.{stage.name}.{name}",
            config.get(name, default),
            minimum=0,
            maximum=maximum,
        )
    recovery_end = value("recovery_scan_end_exclusive", wave_count)
    post_end = value("post_signal_scan_end_exclusive", wave_count)
    if recovery_end <= suspect_start or recovery_end > wave_count:
        raise TrainingDataError(f"{stage.name} 环境恢复窗口非法")
    if post_end < suspect_end or post_end > wave_count:
        raise TrainingDataError(f"{stage.name} 环境后信号窗口非法")
    return CanonicalBlock(
        section_id="ENVIRONMENT",
        schema_version=1,
        payload={
            "stage_id": int(stage),
            "capability_mask": abi12.TOF_ENV_CAPABILITY_PREFIX_SCATTER_V1,
            "algorithm_id": abi12.TOF_ENV_ALGORITHM_PREFIX_SCATTER_V1,
            "algorithm_version": abi12.TOF_ENV_ALGORITHM_PREFIX_SCATTER_VERSION,
            "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
            "unresolved_action": unresolved,
            "suspect_start": suspect_start,
            "suspect_end_exclusive": suspect_end,
            "recovery_scan_end_exclusive": recovery_end,
            "post_signal_scan_end_exclusive": post_end,
            "recovery_consecutive": value("recovery_consecutive", 3, 0xFFFF),
            "post_signal_consecutive": value("post_signal_consecutive", 3, 0xFFFF),
            "tail_guard_bins": value("tail_guard_bins", 3, 0xFFFF),
            "recovery_noise_multiplier_q16": value("recovery_noise_multiplier_q16", 2 << 16),
            "recovery_delta_min_q16": value("recovery_delta_min_q16", 1 << 16),
            "post_signal_noise_multiplier_q16": value("post_signal_noise_multiplier_q16", 2 << 16),
            "post_signal_delta_min_q16": value("post_signal_delta_min_q16", 1 << 16),
        },
    )


def read_signal_judge_training_contract() -> dict[str, Any]:
    return {
        "schema_version": SIGNAL_JUDGE_TRAINING_SCHEMA_VERSION,
        "domain_id": "signal-judge",
        "labels": sorted(_KNOWN_LABELS),
        "required_observation_fields": [
            "stage_id", "label", "z_x100", "local_margin_adc",
            "global_margin_adc", "width_x100", "peak_index",
            "wave_sample_count", "saturation_observed",
        ],
        "request_template": {
            "schema_version": 1,
            "dataset_role": "TRAIN",
            "identity": {
                "schema_version": 2,
                "profile_sha256": "A" * 64,
                "training_dataset_collection_sha256": "D" * 64,
                "admission_artifact_sha256s": ["B" * 64],
                "source_dataset_manifest_sha256s": ["C" * 64],
                "dataset_role": "TRAIN",
            },
            "training_dataset_collection": None,
            "observations": [],
            "constraints": {
                "real_false_reject_max_ppm": 0,
                "noise_false_accept_max_ppm": 0,
            },
            "environment_config": {},
        },
        "release_eligible": False,
    }


def run_signal_judge_training(request: Mapping[str, Any]) -> dict[str, Any]:
    try:
        request = require_mapping("request", request)
        require_int("schema_version", request.get("schema_version", 1), minimum=1, maximum=1)
        identity = parse_collection_bound_training_identity(request)
        observations = tuple(
            _observation(index, raw)
            for index, raw in enumerate(
                require_sequence("observations", request.get("observations"), minimum=6)
            )
        )
        constraints = require_mapping("constraints", request.get("constraints", {}))
        blocks = []
        metrics: dict[str, Any] = {}
        runtime_blockers: list[str] = []
        for stage in StageId:
            rows = tuple(item for item in observations if item.stage_id is stage)
            signal_block, stage_metrics = _train_signal_stage(stage, rows, constraints)
            blocks.extend((signal_block, _environment_block(stage, rows, request)))
            metrics[stage.name] = stage_metrics
            if any(item.label == "REAL_SATURATED_CALCULABLE" for item in rows):
                runtime_blockers.append(
                    f"{stage.name}_PUBLIC_C_SATURATED_CALCULABLE_SIGNAL_CLASSIFIER_MISSING"
                )
        artifact = TrainingDeltaArtifact(
            domain_id="signal-judge",
            delta_kind="SIGNAL_JUDGE_ENVIRONMENT_DELTA",
            identity=identity,
            parameter_blocks=tuple(blocks),
            model_deltas=(),
            metrics=MappingProxyType(metrics),
            runtime_compatible=not runtime_blockers,
            runtime_blockers=tuple(runtime_blockers),
        )
        return artifact.as_workbench_payload()
    except Exception as exc:
        return {
            "success": False,
            "status": "TRAINING_BLOCKED",
            "domain_id": "signal-judge",
            "blockers": [{"code": "SIGNAL_JUDGE_TRAINING_FAILED", "detail": str(exc)}],
            "release_eligible": False,
            "device_connected": False,
            "production_database_written": False,
            "flash_written": False,
        }


__all__ = [
    "SIGNAL_JUDGE_TRAINING_SCHEMA_VERSION",
    "SignalJudgeObservation",
    "read_signal_judge_training_contract",
    "run_signal_judge_training",
]
