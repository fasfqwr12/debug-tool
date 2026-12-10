"""S0/S1/S2 盲区与近端保护参数的确定性离线训练服务。

训练器不重新处理原始波形，而是消费公共 NearFieldGuard 可复算的前峰、恢复点
和受控场景标签。搜索目标首先满足干扰必须被完整保护、有效近目标不得被掩码，
然后选择最短静态窗口、最小尾迹保护和最严格前峰门限。输出字段与现有
NEAR_FIELD Profile section 完全同形，可直接进入候选 Profile。
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from .frame_contract import StageId
from .profile_contract import CanonicalBlock
from .training_common import (
    TrainingDataError,
    TrainingDeltaArtifact,
    limited_product,
    ppm,
    ratio_ppm,
    require_int,
    require_mapping,
    require_sequence,
    require_text,
    select_grid,
)
from .training_dataset_collection import parse_collection_bound_training_identity


NEAR_FIELD_TRAINING_SCHEMA_VERSION = 1
_INTERFERENCE = "INTERFERENCE"
_VALID_TARGET = "VALID_TARGET"


@dataclass(frozen=True, slots=True)
class NearFieldObservation:
    """一个阶段的一条公共特征与受控标签，不携带在线不可得真值变量。"""

    stage_id: StageId
    sample_class: str
    wave_sample_count: int
    signal_peak_index: int
    interference_end_exclusive: int
    front_margin_q16: int
    front_peak_q16: int
    recovery_index: int | None
    max_recovery_noise_multiplier_q16: int
    max_recovery_delta_min_q16: int


def _observation(index: int, raw: Any) -> NearFieldObservation:
    """把上位机观测转为严格结构，字段缺失时不猜默认物理事实。"""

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
    sample_class = require_text(
        f"observations[{index}].sample_class", item.get("sample_class")
    ).upper()
    if sample_class not in {_INTERFERENCE, _VALID_TARGET}:
        raise TrainingDataError(
            f"observations[{index}].sample_class 只允许 {_INTERFERENCE}/{_VALID_TARGET}"
        )
    count = require_int(
        f"observations[{index}].wave_sample_count",
        item.get("wave_sample_count"),
        minimum=1,
        maximum=2700,
    )
    peak = require_int(
        f"observations[{index}].signal_peak_index",
        item.get("signal_peak_index"),
        minimum=0,
        maximum=count - 1,
    )
    interference_end = require_int(
        f"observations[{index}].interference_end_exclusive",
        item.get("interference_end_exclusive", 0),
        minimum=0,
        maximum=count,
    )
    if sample_class == _INTERFERENCE and interference_end <= 0:
        raise TrainingDataError(
            f"observations[{index}] INTERFERENCE 必须提供正的 interference_end_exclusive"
        )
    recovery_raw = item.get("recovery_index")
    recovery = (
        None
        if recovery_raw is None
        else require_int(
            f"observations[{index}].recovery_index",
            recovery_raw,
            minimum=0,
            maximum=count - 1,
        )
    )
    return NearFieldObservation(
        stage_id=stage,
        sample_class=sample_class,
        wave_sample_count=count,
        signal_peak_index=peak,
        interference_end_exclusive=interference_end,
        front_margin_q16=require_int(
            f"observations[{index}].front_margin_q16",
            item.get("front_margin_q16"),
            minimum=0,
            maximum=0xFFFFFFFF,
        ),
        front_peak_q16=require_int(
            f"observations[{index}].front_peak_q16",
            item.get("front_peak_q16"),
            minimum=0,
            maximum=0xFFFFFFFF,
        ),
        recovery_index=recovery,
        max_recovery_noise_multiplier_q16=require_int(
            f"observations[{index}].max_recovery_noise_multiplier_q16",
            item.get("max_recovery_noise_multiplier_q16", 0),
            minimum=0,
            maximum=0xFFFFFFFF,
        ),
        max_recovery_delta_min_q16=require_int(
            f"observations[{index}].max_recovery_delta_min_q16",
            item.get("max_recovery_delta_min_q16", 0),
            minimum=0,
            maximum=0xFFFFFFFF,
        ),
    )


def _stage_window(
    stage: StageId, request: Mapping[str, Any], wave_count: int
) -> Mapping[str, int]:
    """读取调用方冻结的物理搜索窗口，训练器只优化门限与保护边界。"""

    windows = require_mapping("stage_windows", request.get("stage_windows"))
    raw = windows.get(str(int(stage)), windows.get(stage.name))
    item = require_mapping(f"stage_windows.{stage.name}", raw)
    result = {
        "baseline_start": require_int(
            "baseline_start", item.get("baseline_start"), minimum=0, maximum=wave_count - 1
        ),
        "baseline_end_exclusive": require_int(
            "baseline_end_exclusive", item.get("baseline_end_exclusive"), minimum=1, maximum=wave_count
        ),
        "front_scan_start": require_int(
            "front_scan_start", item.get("front_scan_start"), minimum=0, maximum=wave_count - 1
        ),
        "front_scan_end_exclusive": require_int(
            "front_scan_end_exclusive", item.get("front_scan_end_exclusive"), minimum=1, maximum=wave_count
        ),
        "recovery_scan_end_exclusive": require_int(
            "recovery_scan_end_exclusive", item.get("recovery_scan_end_exclusive"), minimum=1, maximum=wave_count
        ),
        "max_tail_guard_bins": require_int(
            "max_tail_guard_bins", item.get("max_tail_guard_bins"), minimum=0, maximum=0xFFFF
        ),
        "recovery_consecutive": require_int(
            "recovery_consecutive", item.get("recovery_consecutive"), minimum=1, maximum=0xFFFF
        ),
    }
    if result["baseline_start"] >= result["baseline_end_exclusive"]:
        raise TrainingDataError(f"{stage.name} 基线窗口为空")
    if result["front_scan_start"] >= result["front_scan_end_exclusive"]:
        raise TrainingDataError(f"{stage.name} 前峰窗口为空")
    if result["recovery_scan_end_exclusive"] <= result["front_scan_start"]:
        raise TrainingDataError(f"{stage.name} 恢复窗口未覆盖前峰窗口之后")
    return MappingProxyType(result)


def _mask_end(
    observation: NearFieldObservation, candidate: tuple[int, ...]
) -> int:
    """按公共 NearFieldGuard 的静态与动态保护语义回放候选参数。"""

    static_end, dynamic, margin_min, peak_min, noise_multiplier, delta_min, tail_guard = candidate
    end = static_end
    if (
        dynamic
        and observation.recovery_index is not None
        and observation.front_margin_q16 >= margin_min
        and observation.front_peak_q16 >= peak_min
        and noise_multiplier <= observation.max_recovery_noise_multiplier_q16
        and delta_min <= observation.max_recovery_delta_min_q16
    ):
        end = max(
            end,
            min(observation.wave_sample_count, observation.recovery_index + tail_guard),
        )
    return end


def _train_stage(
    stage: StageId,
    rows: tuple[NearFieldObservation, ...],
    request: Mapping[str, Any],
) -> tuple[CanonicalBlock, Mapping[str, Any]]:
    """在本段全部硬约束内选择最小保护候选。"""

    interference = tuple(item for item in rows if item.sample_class == _INTERFERENCE)
    valid = tuple(item for item in rows if item.sample_class == _VALID_TARGET)
    if not interference or not valid:
        raise TrainingDataError(f"{stage.name} 必须同时覆盖 INTERFERENCE 和 VALID_TARGET")
    wave_counts = {item.wave_sample_count for item in rows}
    if len(wave_counts) != 1:
        raise TrainingDataError(f"{stage.name} wave_sample_count 不一致")
    wave_count = next(iter(wave_counts))
    window = _stage_window(stage, request, wave_count)
    constraints = require_mapping("constraints", request.get("constraints", {}))
    miss_limit = ppm(
        "constraints.interference_miss_max_ppm",
        constraints.get("interference_miss_max_ppm"),
        default=0,
    )
    false_block_limit = ppm(
        "constraints.valid_false_block_max_ppm",
        constraints.get("valid_false_block_max_ppm"),
        default=0,
    )

    static_values = select_grid(
        (
            0,
            *(item.interference_end_exclusive for item in interference),
            *(item.signal_peak_index for item in valid),
        ),
        maximum_points=6,
    )
    margin_values = select_grid(
        (
            0,
            *(item.front_margin_q16 for item in rows),
            *(min(0xFFFFFFFF, item.front_margin_q16 + 1) for item in rows),
        ),
        maximum_points=4,
    )
    peak_values = select_grid(
        (
            0,
            *(item.front_peak_q16 for item in rows),
            *(min(0xFFFFFFFF, item.front_peak_q16 + 1) for item in rows),
        ),
        maximum_points=4,
    )
    noise_values = select_grid(
        (0, *(item.max_recovery_noise_multiplier_q16 for item in rows)),
        maximum_points=3,
    )
    delta_values = select_grid(
        (0, *(item.max_recovery_delta_min_q16 for item in rows)),
        maximum_points=3,
    )
    needed_tail = max(
        0,
        max(
            item.interference_end_exclusive
            - (item.recovery_index or item.interference_end_exclusive)
            for item in interference
        ),
    )
    tail_values = select_grid(
        (
            0,
            min(window["max_tail_guard_bins"], needed_tail),
            window["max_tail_guard_bins"],
        ),
        maximum_points=3,
    )
    candidates = [
        (static_end, 0, 0, 0, 0, 0, 0) for static_end in static_values
    ]
    candidates.extend(
        (static_end, 1, margin, peak, noise, delta, tail)
        for static_end, margin, peak, noise, delta, tail in limited_product(
            static_values,
            margin_values,
            peak_values,
            noise_values,
            delta_values,
            tail_values,
        )
    )

    feasible: list[tuple[tuple[int, ...], Mapping[str, int]]] = []
    for candidate in candidates:
        missed = sum(
            _mask_end(item, candidate) < item.interference_end_exclusive
            for item in interference
        )
        false_blocked = sum(
            item.signal_peak_index < _mask_end(item, candidate) for item in valid
        )
        miss_ppm = ratio_ppm(missed, len(interference))
        false_block_ppm = ratio_ppm(false_blocked, len(valid))
        if miss_ppm <= miss_limit and false_block_ppm <= false_block_limit:
            feasible.append(
                (
                    candidate,
                    MappingProxyType(
                        {
                            "interference_count": len(interference),
                            "valid_target_count": len(valid),
                            "interference_missed": missed,
                            "valid_false_blocked": false_blocked,
                            "interference_miss_ppm": miss_ppm,
                            "valid_false_block_ppm": false_block_ppm,
                        }
                    ),
                )
            )
    if not feasible:
        raise TrainingDataError(
            f"{stage.name} 无可行保护参数：必须调整硬件或采样窗口并重新采集"
        )
    winner, metrics = min(
        feasible,
        key=lambda item: (
            item[1]["valid_false_blocked"],
            item[1]["interference_missed"],
            item[0][0],
            item[0][1],
            item[0][6],
            -item[0][2],
            -item[0][3],
            item[0][4],
            item[0][5],
        ),
    )
    static_end, dynamic, margin, peak, noise, delta, tail = winner
    block = CanonicalBlock(
        section_id="NEAR_FIELD",
        schema_version=1,
        payload={
            "stage_id": int(stage),
            "dynamic_front_enabled": bool(dynamic),
            "static_mask_end_exclusive": static_end,
            "baseline_start": window["baseline_start"],
            "baseline_end_exclusive": window["baseline_end_exclusive"],
            "front_scan_start": window["front_scan_start"],
            "front_scan_end_exclusive": window["front_scan_end_exclusive"],
            "recovery_scan_end_exclusive": window["recovery_scan_end_exclusive"],
            "recovery_consecutive": window["recovery_consecutive"],
            "tail_guard_bins": tail,
            "front_margin_min_q16": margin,
            "front_peak_min_q16": peak,
            "recovery_noise_multiplier_q16": noise,
            "recovery_delta_min_q16": delta,
        },
    )
    return block, MappingProxyType(
        {**dict(metrics), "candidate_count": len(candidates)}
    )


def read_near_field_training_contract() -> dict[str, Any]:
    """返回上位机可直接编辑的请求骨架，不读取任何外部状态。"""

    return {
        "schema_version": NEAR_FIELD_TRAINING_SCHEMA_VERSION,
        "domain_id": "near-field",
        "required_labels": [_INTERFERENCE, _VALID_TARGET],
        "required_identity": [
            "profile_sha256",
            "admission_artifact_sha256",
            "dataset_manifest_sha256",
        ],
        "required_observation_fields": [
            "stage_id",
            "sample_class",
            "wave_sample_count",
            "signal_peak_index",
            "interference_end_exclusive",
            "front_margin_q16",
            "front_peak_q16",
            "recovery_index",
            "max_recovery_noise_multiplier_q16",
            "max_recovery_delta_min_q16",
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
            "stage_windows": {
                str(stage): {
                    "baseline_start": 0,
                    "baseline_end_exclusive": 16,
                    "front_scan_start": 0,
                    "front_scan_end_exclusive": 64,
                    "recovery_scan_end_exclusive": 128,
                    "recovery_consecutive": 3,
                    "max_tail_guard_bins": 16,
                }
                for stage in range(3)
            },
            "constraints": {
                "interference_miss_max_ppm": 0,
                "valid_false_block_max_ppm": 0,
            },
        },
        "release_eligible": False,
    }


def run_near_field_training(request: Mapping[str, Any]) -> dict[str, Any]:
    """训练三个阶段并返回内容寻址 Delta；任一阶段失败则整体不生成候选。"""

    try:
        request = require_mapping("request", request)
        require_int(
            "schema_version",
            request.get("schema_version", 1),
            minimum=1,
            maximum=1,
        )
        identity = parse_collection_bound_training_identity(request)
        observations = tuple(
            _observation(index, raw)
            for index, raw in enumerate(
                require_sequence(
                    "observations", request.get("observations"), minimum=6
                )
            )
        )
        blocks = []
        metrics: dict[str, Any] = {}
        for stage in StageId:
            block, stage_metrics = _train_stage(
                stage,
                tuple(item for item in observations if item.stage_id is stage),
                request,
            )
            blocks.append(block)
            metrics[stage.name] = stage_metrics
        artifact = TrainingDeltaArtifact(
            domain_id="near-field",
            delta_kind="NEAR_FIELD_DELTA",
            identity=identity,
            parameter_blocks=tuple(blocks),
            model_deltas=(),
            metrics=MappingProxyType(metrics),
            runtime_compatible=True,
        )
        return artifact.as_workbench_payload()
    except Exception as exc:
        return {
            "success": False,
            "status": "TRAINING_BLOCKED",
            "domain_id": "near-field",
            "blockers": [
                {"code": "NEAR_FIELD_TRAINING_FAILED", "detail": str(exc)}
            ],
            "release_eligible": False,
            "device_connected": False,
            "production_database_written": False,
            "flash_written": False,
        }


__all__ = [
    "NEAR_FIELD_TRAINING_SCHEMA_VERSION",
    "NearFieldObservation",
    "read_near_field_training_contract",
    "run_near_field_training",
]
