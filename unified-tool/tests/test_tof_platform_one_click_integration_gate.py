"""SW-M2.2-OnePass 唯一聚焦集成门。

本门只覆盖本节点新增的生产链：工作台 DOM/JS、Web API、公开 JSON 请求、
三段准入、四类训练、STP1、候选 Profile/Binding 与固定公共 DLL 回放。
它不扫描历史数据库，不连接设备，也不替代 T1/V1/F1。
"""

from __future__ import annotations

import dataclasses
import json
import shutil
import subprocess
import zlib
from enum import Enum
from pathlib import Path
from typing import Any, Mapping

from core.tof_platform import abi12
from core.tof_platform.capture_bundle_builder import (
    CaptureGroupFacts,
    StageCaptureFacts,
    build_capture_bundle,
)
from core.tof_platform.frame_contract import (
    DatasetRole,
    MetadataPrefixLayout,
    SourceKind,
    StageId,
    VersionChain,
    WaveformSemantics,
)
from core.tof_platform.frame_marshalling import marshal_database_frame_bundle
from core.tof_platform.one_click_closure_request_service import (
    FIXED_PUBLIC_DLL,
    FIXED_PUBLIC_DLL_SHA256,
)
from core.tof_platform.profile_contract import ProductMode, SignalClass
from core.tof_platform.profile_snapshot_io import export_profile_snapshot
from core.tof_platform.runtime_profile_materializer import materialize_runtime_profile
from core.tof_platform.training_service import StagePolicyAction
from core.tof_platform.training_service import STP1_COMMON_REQUIRED_FEATURE_MASK
from tests.tof_platform_runtime_profile_fixtures import (
    build_complete_profile_content_fixture,
)


ROOT = Path(__file__).resolve().parents[1]
_I2_NUMERATOR = 2_143_447_740
_I2_DENOMINATOR = 10_000_000
_I2_OFFSETS = (-1902, -2259, -6321)
_POLICY_FIELDS = (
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
    "max_retries",
)


def _plain(value: Any) -> Any:
    """把强类型事务转换为公开 JSON manifest，不改写任何现场字段。"""

    if isinstance(value, Enum):
        return value.value
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {field.name: _plain(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"不可序列化的门禁夹具类型: {type(value).__name__}")


def _crc32_u16be(samples: tuple[int, ...]) -> int:
    raw = b"".join(int(value).to_bytes(2, "big") for value in samples)
    return zlib.crc32(raw) & 0xFFFFFFFF


def _round_away(numerator: int, denominator: int) -> int:
    sign = -1 if numerator < 0 else 1
    quotient, remainder = divmod(abs(numerator), denominator)
    if remainder * 2 >= denominator:
        quotient += 1
    return sign * quotient


def _legacy_i2_rows(capture_ids: tuple[str, str, str]) -> list[dict[str, Any]]:
    """构造可精确回归到现行 v886 数学身份的整数观测。

    先用密集横坐标形成整数毫米值，再用总和为零的成对微调消除量化斜率
    偏差；微调只属于合成门夹具，不冒充真实精度样本。
    """

    count = 300
    step = 150
    xs = [100 + step * index for index in range(count)]
    base = [(x * _I2_NUMERATOR + _I2_DENOMINATOR // 2) // _I2_DENOMINATOR for x in xs]
    sx = sum(xs)
    sy = sum(base)
    sxx = sum(x * x for x in xs)
    sxy = sum(x * y for x, y in zip(xs, base, strict=True))
    denominator = count * sxx - sx * sx
    slope_numerator = count * sxy - sx * sy

    center = _round_away(
        _I2_NUMERATOR * denominator - slope_numerator * _I2_DENOMINATOR,
        count * _I2_DENOMINATOR,
    )
    selected_t = None
    center_step = _round_away(center, step)
    for delta in range(-100, 101):
        candidate_t = (center_step + delta) * step
        if _round_away(
            (slope_numerator + count * candidate_t) * _I2_DENOMINATOR,
            denominator,
        ) == _I2_NUMERATOR:
            selected_t = candidate_t
            break
    assert selected_t is not None, "无法构造 v886 等效整数拟合夹具"

    adjustments = [0] * count
    span = xs[-1] - xs[0]
    quotient, remainder = divmod(selected_t, span)
    adjustments[-1] += quotient
    adjustments[0] -= quotient
    adjacent = remainder // step
    adjustments[1] += adjacent
    adjustments[0] -= adjacent
    assert sum(adjustments) == 0
    assert sum(x * value for x, value in zip(xs, adjustments, strict=True)) == selected_t

    adjusted = [value + delta for value, delta in zip(base, adjustments, strict=True)]
    adjusted_sy = sum(adjusted)
    adjusted_sxy = sum(x * y for x, y in zip(xs, adjusted, strict=True))
    fitted_slope_numerator = count * adjusted_sxy - sx * adjusted_sy
    assert _round_away(
        fitted_slope_numerator * _I2_DENOMINATOR, denominator
    ) == _I2_NUMERATOR
    intercept = _round_away(
        adjusted_sy * denominator - fitted_slope_numerator * sx,
        count * denominator,
    )
    if intercept:
        adjusted = [value - intercept for value in adjusted]

    rows: list[dict[str, Any]] = []
    for stage in StageId:
        for raw_x10, base_truth in zip(xs, adjusted, strict=True):
            truth = base_truth + _I2_OFFSETS[int(stage)]
            assert 0 <= truth <= 10_000_000
            rows.append(
                {
                    "capture_id": capture_ids[int(stage)],
                    "product_mode": ProductMode.FREQUENCY_TUNED.name,
                    "stage_id": int(stage),
                    "signal_class": SignalClass.NORMAL.name,
                    "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
                    "raw_x10": raw_x10,
                    "truth_mm": truth,
                }
            )
    return rows


def _build_request() -> dict[str, Any]:
    profile = build_complete_profile_content_fixture(
        max_retries=0, include_i2_compensation=True
    )
    profile.assert_integrity()
    version = VersionChain(
        device_model="i2-one-click-gate",
        mcu_uid="mcu-one-click-gate",
        hardware_version="hw-gate-1",
        mcu_firmware_version="mcu-gate-1",
        fpga_version="fpga-gate-1",
        protocol_version="protocol-gate-1",
        host_version="host-gate-1",
        public_c_version="public-c-abi12",
        build_hash="D" * 64,
    )
    group = CaptureGroupFacts(
        experiment_id="one-click-gate",
        recipe_id="one-click-gate-v1",
        truth_group_id="truth-one-click-gate",
        repeat_id="repeat-one-click-gate",
        dataset_role=DatasetRole.TRAIN,
        hardware_param_set_id="A" * 64,
        profile_hash=profile.content_sha256,
    )
    stage_facts = []
    for stage_profile in profile.stage_configs:
        config = stage_profile.stage_config
        stage = config.stage_id
        count = config.wave_sample_count
        # 公共累加器的终帧上限由 ACCUMULATION.max_total_accumulation=3 冻结；
        # StageConfig.accumulation_budget=8 是硬件预算，不等同于本帧累计总量。
        accumulation = min(3, config.accumulation_budget)
        center = min(count - 10, (50, 70, 90)[int(stage)])
        samples = [20 * accumulation] * count
        for offset, value in ((-4, 35), (-3, 60), (-2, 110), (-1, 170), (0, 190), (1, 170), (2, 110), (3, 60), (4, 35)):
            samples[center + offset] = value * accumulation
        wave = tuple(samples)
        stage_facts.append(
            StageCaptureFacts(
                stage_id=stage,
                capture_id=f"one-click-capture-{stage.name.lower()}",
                capture_sequence=701 + int(stage),
                source_kind=SourceKind.SLIPWAY_LIVE,
                version=version,
                stage_config_hash=config.stage_config_hash,
                profile_version=config.profile_version,
                forced_stage=True,
                range_mode="FORCED_STAGE",
                target_mode="B",
                environment_mode="NORMAL",
                waveform_semantics=WaveformSemantics.RAW_SUM,
                metadata_prefix_layout=MetadataPrefixLayout.NONE,
                actual_accumulation=accumulation,
                actual_frequency_hz=config.frequency_set_hz,
                actual_frequency_control_code=config.frequency_set_control_code,
                wave_u16=wave,
                wave_crc32=_crc32_u16be(wave),
                acquisition_complete=True,
                truth_mm=10_000,
                reflectance_percent=10.0,
                temperature_millic=25_000,
                labels={
                    "scene": "SINGLE_TARGET",
                    "stage": stage.name,
                    # 三段原子采集必须共享同一会话身份，供正式回放准入核验。
                    "session_id": "one-click-session-v1",
                },
            )
        )
    bundle = build_capture_bundle(group, tuple(stage_facts), profile).bundle
    capture_ids = tuple(
        bundle.slot_map()[stage].frame.capture_id  # type: ignore[union-attr]
        for stage in StageId
    )

    near_rows = []
    signal_rows = []
    compensation_rows = []
    for stage in StageId:
        capture_id = capture_ids[int(stage)]
        count = profile.stage_configs[int(stage)].stage_config.wave_sample_count
        peak = min(count - 10, (50, 70, 90)[int(stage)])
        common_near = {
            "capture_id": capture_id, "stage_id": int(stage),
            "wave_sample_count": count, "front_margin_q16": 0,
            "front_peak_q16": 0, "recovery_index": None,
            "max_recovery_noise_multiplier_q16": 0,
            "max_recovery_delta_min_q16": 0,
        }
        near_rows.extend(
            (
                {**common_near, "sample_class": "INTERFERENCE", "signal_peak_index": 5, "interference_end_exclusive": 10},
                {**common_near, "sample_class": "VALID_TARGET", "signal_peak_index": peak, "interference_end_exclusive": 0},
            )
        )
        signal_rows.extend(
            (
                {"capture_id": capture_id, "stage_id": int(stage), "label": "REAL_NORMAL", "z_x100": 1000, "local_margin_adc": 20, "global_margin_adc": 20, "width_x100": 300, "peak_index": peak, "wave_sample_count": count, "saturation_observed": False},
                {"capture_id": capture_id, "stage_id": int(stage), "label": "NOISE", "z_x100": -100, "local_margin_adc": 0, "global_margin_adc": 0, "width_x100": 50, "peak_index": peak, "wave_sample_count": count, "saturation_observed": False},
            )
        )
        for temperature, voltage in ((10_000, 1000), (20_000, 1000), (10_000, 1100)):
            compensation_rows.append(
                {
                    "capture_id": capture_id,
                    "product_mode": ProductMode.FREQUENCY_TUNED.name,
                    "stage_id": int(stage),
                    "signal_class": SignalClass.NORMAL.name,
                    "feature_schema_version": abi12.TOF_RANGING_FEATURE_SCHEMA_VERSION,
                    "base_model_id": abi12.TOF_DISTANCE_MODEL_LEGACY_I2_BASE,
                    "base_model_version": abi12.TOF_LEGACY_I2_DISTANCE_MODEL_VERSION,
                    "base_distance_mm": 100_000,
                    "truth_mm": 100_000,
                    "temperature_millic": temperature,
                    "voltage_mv": voltage,
                }
            )

    runtime = abi12.Abi12Runtime.load(
        FIXED_PUBLIC_DLL, expected_sha256=FIXED_PUBLIC_DLL_SHA256
    )
    handle = materialize_runtime_profile(profile)
    labels = []
    search_spaces: dict[str, Any] = {}
    all_true = {
        "near_guard_pass": True, "signal_valid": True,
        "target_identity_correct": True, "model_covered": True,
        "distance_quality_pass": True, "repeat_stable": True,
    }
    for stage in StageId:
        raw = marshal_database_frame_bundle(bundle, stage)
        canonical = runtime.canonicalize(raw)
        accumulator = runtime.reset_accumulator(handle, int(stage))
        pipeline = runtime.analyze_stage(
            canonical, handle, accumulator, execution_mode=0, target_mode=0,
            retry_count=0, environment_mask=None,
        )
        assert pipeline.is_terminal_frame, f"{stage.name} 集成夹具不是累加终帧"
        decision = runtime.decide_stage(
            pipeline.raw_output.policy_input, handle, int(stage)
        )
        action = StagePolicyAction(int(decision.action)).name
        labels.append(
            {
                "truth_group_id": bundle.truth_group_id,
                "capture_id": capture_ids[int(stage)],
                "stage_id": stage.name, "kind": "ACTION",
                "expected_action": action, "facts": all_true,
                "known_target": action != StagePolicyAction.NO_TARGET.name,
                "must_pass": True,
                "baseline_action_for_comparison": action,
            }
        )
        block = next(
            item for item in profile.stage_configs[int(stage)].parameter_blocks
            if item.section_id == "STAGE_POLICY"
        )
        candidate = {name: int(block.payload[name]) for name in _POLICY_FIELDS}
        candidate["required_feature_mask"] = STP1_COMMON_REQUIRED_FEATURE_MASK
        candidate["optional_feature_mask"] &= ~STP1_COMMON_REQUIRED_FEATURE_MASK
        search_spaces[stage.name] = {
            "search_id": f"ONE_CLICK_{stage.name}_V1",
            "candidates": [candidate],
        }

    exported = export_profile_snapshot(profile)
    identity = dict(exported["identity"])
    return {
        "schema_version": 1,
        "profile_snapshot_json": exported["canonical_json"],
        "profile_identity": {
            "content_sha256": identity["content_sha256"],
            "content_crc32": identity["content_crc32"],
            "profile_version": identity["profile_version"],
        },
        "bundle_manifests": [_plain(bundle)],
        "route_context": {
            "item_id": "UNIFIED_TOF_ONE_CLICK_V1",
            "manifest_id_prefix": "TOF-CLOSURE-GATE",
            "manifest_version": 1, "recipe_version": "one-click-gate-v1",
            "created_by": "pytest-integration-gate",
            "created_at": "2026-07-29T12:00:00+08:00",
        },
        "training_requests": {
            "near-field": {
                "schema_version": 1, "observations": near_rows,
                "stage_windows": {
                    str(int(stage)): {
                        "baseline_start": 0, "baseline_end_exclusive": 16,
                        "front_scan_start": 0,
                        "front_scan_end_exclusive": min(100, profile.stage_configs[int(stage)].stage_config.wave_sample_count),
                        "recovery_scan_end_exclusive": profile.stage_configs[int(stage)].stage_config.wave_sample_count,
                        "recovery_consecutive": 3, "max_tail_guard_bins": 16,
                    } for stage in StageId
                },
                "constraints": {"interference_miss_max_ppm": 0, "valid_false_block_max_ppm": 0},
            },
            "signal-judge": {
                "schema_version": 1, "observations": signal_rows,
                "constraints": {"real_false_reject_max_ppm": 0, "noise_false_accept_max_ppm": 0},
                "environment_config": {},
            },
            "distance-model": {
                "schema_version": 1, "observations": _legacy_i2_rows(capture_ids),
                "constraints": {"max_mae_mm": 10_000_000, "max_abs_error_mm": 10_000_000},
            },
            "compensation": {
                "schema_version": 1, "observations": compensation_rows,
                "constraints": {"max_mae_mm": 0, "max_abs_error_mm": 0},
            },
        },
        "stage_policy_labels": labels,
        "stage_policy_search_spaces": search_spaces,
        "replay_selector": None,
        "replay_options": {"host_step_limit": 256},
    }


def test_sw_m22_one_pass_integration_gate() -> None:
    """一次验证完整新增链，失败由同一结果集中返回。"""

    html_path = ROOT / "web/pages/tof_training_platform.html"
    page_js = ROOT / "web/js/pages/tof_training_platform.js"
    api_js = ROOT / "web/js/api.js"
    html = html_path.read_text(encoding="utf-8")
    script = page_js.read_text(encoding="utf-8")
    api_script = api_js.read_text(encoding="utf-8")
    for element_id in (
        "tof-one-click-package-file", "tof-load-one-click-contract",
        "tof-assemble-one-click-request", "tof-run-one-click-closure",
        "tof-one-click-request", "tof-one-click-status",
        "tof-one-click-summary", "tof-one-click-blockers",
        "tof-one-click-result",
    ):
        assert f'id="{element_id}"' in html
        assert element_id in script
    assert "oneClickClosureContract" in api_script
    assert "runOneClickClosure" in api_script
    assert "profile_binding_identity" in script
    assert "trace.steps" in script

    node = shutil.which("node")
    assert node, "聚焦门缺少 Node.js，无法验证页面脚本语法"
    for target in (page_js, api_js):
        checked = subprocess.run(
            [node, "--check", str(target)], capture_output=True, text=True, check=False
        )
        assert checked.returncode == 0, checked.stderr or checked.stdout

    from web_api import tof_platform_api

    contract = tof_platform_api.tof_platform_one_click_closure_contract(None)
    assert contract["success"] is True
    assert contract["fixed_runtime"]["caller_can_override"] is False
    assert contract["fixed_runtime"]["dll_sha256"] == FIXED_PUBLIC_DLL_SHA256

    request = _build_request()
    response = tof_platform_api.tof_platform_one_click_closure(
        None, json.dumps(request, ensure_ascii=False, separators=(",", ":"))
    )
    assert response.get("success") is True, json.dumps(response, ensure_ascii=False, indent=2)
    assert response.get("status") == "ONE_CLICK_SOFTWARE_CLOSURE_READY"
    assert response.get("release_eligible") is False
    assert response.get("runtime_identity", {}).get("dll_sha256") == FIXED_PUBLIC_DLL_SHA256
    assert response.get("training_dataset")
    assert response.get("candidate_profile")
    assert response.get("profile_binding")
    replay = response.get("recursive_replay", {})
    assert replay.get("status") == "SOFTWARE_REPLAY_READY"
    assert replay.get("controller", {}).get("done") is True
    assert replay.get("trace", {}).get("step_count", 0) > 0
    assert response.get("command_sent") is False
    assert response.get("device_connected") is False
    assert response.get("slipway_moved") is False
    assert response.get("production_database_written") is False
    assert response.get("flash_written") is False
