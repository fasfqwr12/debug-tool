from __future__ import annotations

import copy
import json

import pytest

from core.tof_platform.frame_contract import StageConfigRecord, StageId
from core.tof_platform.profile_contract import (
    FEATURE_FREQUENCY_POSITION,
    FEATURE_SNR,
    FEATURE_STABILITY,
    FEATURE_STRENGTH,
    FEATURE_WIDTH_ENERGY,
    CanonicalBlock,
    ContractVersions,
    ModelBinding,
    ModelRoute,
    ProductMode,
    ProfileContent,
    ProfileProvenanceScope,
    ProfileReleasePolicy,
    SignalClass,
    StageProfileConfig,
)
from core.tof_platform.profile_snapshot_io import (
    PROFILE_SNAPSHOT_KIND,
    PROFILE_SNAPSHOT_SCHEMA_VERSION,
    ProfileSnapshotError,
    export_profile_snapshot,
    import_profile_snapshot,
)


PROFILE_VERSION = 23
FEATURE_MASK = (
    FEATURE_STRENGTH
    | FEATURE_SNR
    | FEATURE_WIDTH_ENERGY
    | FEATURE_FREQUENCY_POSITION
    | FEATURE_STABILITY
)


def _sha(value: int) -> str:
    return f"{value:064X}"


def _stage_config(stage: StageId) -> StageConfigRecord:
    """测试夹具完全在本文件构造，不借用 tests 包中的运行时夹具。"""

    return StageConfigRecord(
        stage_id=stage,
        stage_config_hash=_sha(100 + int(stage)),
        profile_version=PROFILE_VERSION,
        tuning_mode="FREQUENCY",
        frequency_low_hz=60_000_000,
        frequency_high_hz=80_000_000,
        frequency_set_hz=65_000_000 + int(stage) * 5_000_000,
        frequency_set_control_code=300 + int(stage),
        ld_setpoint_mv=10_000 + int(stage) * 1_000,
        apd_setpoint_mv=120_000 + int(stage) * 1_000,
        tx_pulse_width_code=10 + int(stage),
        accumulation_budget=16 + int(stage) * 8,
        wave_sample_count=64,
        sample_window_start_bins=24,
        physical_bin_offset_q16=int(stage) << 16,
        delay_q16_bins=int(stage) << 15,
        sample_period_ps=500,
    )


def _stage(stage: StageId, *, reverse_blocks: bool) -> StageProfileConfig:
    blocks = (
        CanonicalBlock(
            section_id="SIGNAL_JUDGE",
            schema_version=1,
            payload={
                "stage_id": int(stage),
                "normal_min_snr_q16": 3 << 16,
                "saturated_width_min_q16": 2 << 16,
            },
        ),
        CanonicalBlock(
            section_id="STAGE_POLICY",
            schema_version=1,
            payload={"stage_id": int(stage), "accept_threshold_q16": 65_536},
        ),
    )
    return StageProfileConfig(
        stage_config=_stage_config(stage),
        enabled_feature_mask=FEATURE_MASK,
        parameter_blocks=tuple(reversed(blocks)) if reverse_blocks else blocks,
    )


def _model(stage: StageId, signal_class: SignalClass) -> ModelBinding:
    saturated = signal_class is SignalClass.SATURATED_CALCULABLE
    return ModelBinding(
        route=ModelRoute(
            product_mode=ProductMode.FREQUENCY_TUNED,
            stage_id=stage,
            signal_class=signal_class,
        ),
        model_id=(2_000 if saturated else 1_000) + int(stage),
        model_version=2 if saturated else 1,
        required_input_mask=0x31 if saturated else 0x13,
        capability_mask=0x02 if saturated else 0x01,
        parameters=CanonicalBlock(
            section_id=(
                "SATURATED_DISTANCE_MODEL" if saturated else "NORMAL_DISTANCE_MODEL"
            ),
            schema_version=1,
            payload={
                "stage_id": int(stage),
                "offset_mm": 10 if saturated else 0,
                "slope_q16": 64_000 if saturated else 65_536,
            },
        ),
    )


def _profile(
    *,
    reverse_normalized_inputs: bool = False,
    synthetic: bool = False,
) -> ProfileContent:
    models = tuple(
        _model(stage, signal_class)
        for stage in StageId
        for signal_class in (
            SignalClass.NORMAL,
            SignalClass.SATURATED_CALCULABLE,
        )
    )
    return ProfileContent(
        versions=ContractVersions(),
        profile_version=PROFILE_VERSION,
        product_mode=ProductMode.FREQUENCY_TUNED,
        capability_mask=0x23,
        stage_configs=tuple(
            _stage(stage, reverse_blocks=reverse_normalized_inputs)
            for stage in StageId
        ),
        models=tuple(reversed(models)) if reverse_normalized_inputs else models,
        global_blocks=(
            CanonicalBlock(
                section_id="COMPENSATION",
                schema_version=1,
                payload={"algorithm_id": 1, "algorithm_version": 3},
            ),
        ),
        provenance_scope=(
            ProfileProvenanceScope.SYNTHETIC
            if synthetic
            else ProfileProvenanceScope.REAL
        ),
        release_policy=(
            ProfileReleasePolicy.NEVER
            if synthetic
            else ProfileReleasePolicy.EVIDENCE_GATED
        ),
    )


def _document(profile: ProfileContent | None = None) -> dict[str, object]:
    exported = export_profile_snapshot(profile or _profile())
    return json.loads(exported["canonical_json"])


def _json(document: object) -> str:
    return json.dumps(
        document,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def test_deterministic_round_trip_preserves_three_stages_blocks_and_two_model_classes() -> None:
    first = _profile()
    equivalent = _profile(reverse_normalized_inputs=True)

    first_export = export_profile_snapshot(first)
    equivalent_export = export_profile_snapshot(equivalent)
    first_json = first_export["canonical_json"]
    equivalent_json = equivalent_export["canonical_json"]
    loaded = import_profile_snapshot(
        first_json.encode("utf-8"),
        expected_sha256=first.content_sha256,
        expected_crc32=first.content_crc32,
        expected_profile_version=first.profile_version,
    )

    assert first_json == equivalent_json
    assert first_json == _json(json.loads(first_json))
    assert json.loads(first_json)["snapshot_kind"] == PROFILE_SNAPSHOT_KIND
    assert (
        json.loads(first_json)["snapshot_schema_version"]
        == PROFILE_SNAPSHOT_SCHEMA_VERSION
    )
    profile = loaded["profile"]
    assert profile["content_sha256"] == first.content_sha256
    assert profile["content_crc32"] == first.content_crc32
    assert profile["content_size_bytes"] == first.content_size_bytes
    assert tuple(stage["stage_config"]["stage_id"] for stage in profile["stage_configs"]) == tuple(int(stage) for stage in StageId)
    assert all(len(stage["parameter_blocks"]) == 2 for stage in profile["stage_configs"])
    assert {
        (model["route"]["stage_id"], model["route"]["signal_class"])
        for model in profile["models"]
    } == {
        (int(stage), int(signal_class))
        for stage in StageId
        for signal_class in (
            SignalClass.NORMAL,
            SignalClass.SATURATED_CALCULABLE,
        )
    }
    assert import_profile_snapshot(first_export) == loaded


def test_non_default_origin_policy_round_trips_through_reserved_canonical_block() -> None:
    source = _profile(synthetic=True)

    exported = export_profile_snapshot(source)
    loaded = import_profile_snapshot(exported)

    origin_blocks = tuple(
        block
        for block in loaded["profile"]["global_blocks"]
        if block["section_id"] == "__PROFILE_ORIGIN_POLICY_V1__"
    )
    assert len(origin_blocks) == 1
    assert origin_blocks[0]["payload"]["provenance_scope"] == ProfileProvenanceScope.SYNTHETIC.value
    assert origin_blocks[0]["payload"]["release_policy"] == ProfileReleasePolicy.NEVER.value
    assert loaded["profile"]["content_sha256"] == source.content_sha256
    assert import_profile_snapshot(exported) == loaded


@pytest.mark.parametrize(
    ("mutate", "message"),
    (
        (
            lambda doc: doc["profile"].__setitem__("unknown_field", 1),
            "未知字段",
        ),
        (
            lambda doc: doc["profile"]["stage_configs"][0][
                "stage_config"
            ].__setitem__("legacy_guess", 1),
            "未知字段",
        ),
        (
            lambda doc: doc["profile"].__setitem__("product_mode", 99),
            "未知枚举值",
        ),
        (
            lambda doc: doc["profile"]["models"][0]["route"].__setitem__(
                "signal_class", 99
            ),
            "未知枚举值",
        ),
    ),
    ids=("profile-field", "stage-field", "product-enum", "signal-enum"),
)
def test_unknown_fields_and_enums_fail_closed(mutate, message: str) -> None:
    document = _document()
    mutate(document)

    with pytest.raises(ProfileSnapshotError, match=message):
        import_profile_snapshot(_json(document))


def test_duplicate_json_key_and_duplicate_model_route_fail_closed() -> None:
    duplicate_key = (
        '{"snapshot_kind":"TOF_PROFILE_CONTENT",'
        '"snapshot_kind":"TOF_PROFILE_CONTENT",'
        '"snapshot_schema_version":1,"profile":{}}'
    )
    with pytest.raises(ProfileSnapshotError, match="重复字段"):
        import_profile_snapshot(duplicate_key)

    document = _document()
    document["profile"]["models"].append(
        copy.deepcopy(document["profile"]["models"][0])
    )
    with pytest.raises(ProfileSnapshotError, match="同一四维请求路由"):
        import_profile_snapshot(_json(document))


@pytest.mark.parametrize(
    ("mutate", "message"),
    (
        (
            lambda doc: doc["profile"].__setitem__("content_sha256", "F" * 64),
            "SHA-256 不匹配",
        ),
        (
            lambda doc: doc["profile"]["models"][0]["parameters"].__setitem__(
                "content_crc32",
                doc["profile"]["models"][0]["parameters"]["content_crc32"] ^ 1,
            ),
            "参数块 CRC32 不匹配",
        ),
        (
            lambda doc: doc["profile"]["models"][0]["parameters"][
                "payload"
            ].__setitem__("slope_q16", 1),
            "参数块 canonical SHA-256 不匹配",
        ),
        (
            lambda doc: doc["profile"]["versions"].__setitem__("abi_version", 11),
            "abi_version 必须为 12",
        ),
        (
            lambda doc: doc["profile"].__setitem__(
                "content_size_bytes", doc["profile"]["content_size_bytes"] + 1
            ),
            "canonical 大小不匹配",
        ),
    ),
    ids=("profile-sha", "block-crc", "block-content", "abi-version", "size"),
)
def test_embedded_content_and_version_identity_tampering_fails_closed(
    mutate,
    message: str,
) -> None:
    document = _document()
    mutate(document)

    with pytest.raises(ProfileSnapshotError, match=message):
        import_profile_snapshot(_json(document))


@pytest.mark.parametrize("identity", ("sha256", "crc32", "profile_version"))
def test_external_authoritative_identity_prevents_whole_snapshot_substitution(
    identity: str,
) -> None:
    profile = _profile()
    kwargs = {
        "expected_sha256": profile.content_sha256,
        "expected_crc32": profile.content_crc32,
        "expected_profile_version": profile.profile_version,
    }
    if identity == "sha256":
        kwargs["expected_sha256"] = "E" * 64
    elif identity == "crc32":
        kwargs["expected_crc32"] = profile.content_crc32 ^ 1
    else:
        kwargs["expected_profile_version"] = profile.profile_version + 1

    with pytest.raises(ProfileSnapshotError, match="外部期望 Profile"):
        import_profile_snapshot(export_profile_snapshot(profile), **kwargs)
