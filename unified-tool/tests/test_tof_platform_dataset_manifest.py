from __future__ import annotations

import hashlib
import json
import zlib
from dataclasses import FrozenInstanceError

import pytest

from core.tof_platform.dataset_manifest import (
    DATASET_MANIFEST_SCHEMA_VERSION,
    LEGACY_MANIFEST_V1_UNTRUSTED,
    CaptureReference,
    DataGrade,
    DatasetManifest,
    DatasetManifestError,
    DatasetRole,
)


def _hash(character: str) -> str:
    return character * 64


def _capture(
    capture_id: str,
    *,
    experiment_id: str = "experiment-1",
    truth_group_id: str = "truth-group-1",
    role: DatasetRole | str = DatasetRole.TRAIN,
    grade: DataGrade | str = DataGrade.T1,
    admitted: bool = True,
    reason_codes: tuple[str, ...] | list[str] = (),
    source_character: str = "A",
    report_character: str = "C",
    artifact_character: str = "D",
    artifact_crc32: int = 0x12345678,
    artifact_size_bytes: int = 4096,
) -> CaptureReference:
    return CaptureReference(
        capture_id=capture_id,
        truth_group_id=truth_group_id,
        experiment_id=experiment_id,
        role=role,
        admission_grade=grade,
        admitted=admitted,
        source_sha256=_hash(source_character),
        stage_config_hash=_hash("B"),
        admission_report_sha256=_hash(report_character),
        admission_artifact_sha256=_hash(artifact_character),
        admission_artifact_crc32=artifact_crc32,
        admission_artifact_size_bytes=artifact_size_bytes,
        reason_codes=reason_codes,
    )


def _manifest(captures: object) -> DatasetManifest:
    return DatasetManifest(
        manifest_id="manifest-near-field-t1-v1",
        manifest_version=1,
        item_id="near-field",
        recipe_version="recipe-v3",
        role=DatasetRole.TRAIN,
        captures=captures,
        created_by="pytest",
        created_at="2026-07-27T12:00:00Z",
    )


def test_canonical_json_hashes_are_deterministic() -> None:
    admitted = _capture(
        "capture-2",
        truth_group_id="group-2",
        source_character="D",
        artifact_character="E",
    )
    rejected_left = _capture(
        "capture-1",
        admitted=False,
        grade=DataGrade.REJECTED,
        reason_codes=["VERSION_MISMATCH", "WAVE_CRC_MISMATCH"],
    )
    rejected_right = _capture(
        "capture-1",
        admitted=False,
        grade=DataGrade.REJECTED,
        reason_codes=["WAVE_CRC_MISMATCH", "VERSION_MISMATCH"],
    )

    left = _manifest([admitted, rejected_left])
    right = _manifest([rejected_right, admitted])

    assert left.canonical_bytes() == right.canonical_bytes()
    assert left.canonical_sha256 == right.canonical_sha256
    assert left.canonical_crc32 == right.canonical_crc32
    assert left.canonical_sha256 == hashlib.sha256(
        left.canonical_bytes()
    ).hexdigest().upper()
    assert left.canonical_crc32 == zlib.crc32(left.canonical_bytes()) & 0xFFFFFFFF
    assert left.canonical_json() == json.dumps(
        json.loads(left.canonical_json()),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def test_inputs_and_exported_values_are_defensively_frozen() -> None:
    reasons = ["VERSION_MISMATCH"]
    rejected = _capture(
        "capture-2",
        admitted=False,
        grade=DataGrade.REJECTED,
        reason_codes=reasons,
    )
    input_captures = [_capture("capture-1"), rejected]
    manifest = _manifest(input_captures)
    original_sha256 = manifest.canonical_sha256

    reasons.append("LATE_MUTATION")
    input_captures.clear()
    exported = manifest.as_manifest()
    exported["captures"][0]["capture_id"] = "export-mutation"

    assert manifest.capture_ids == ("capture-1", "capture-2")
    assert manifest.captures[1].reason_codes == ("VERSION_MISMATCH",)
    assert manifest.canonical_sha256 == original_sha256
    manifest.assert_integrity()
    with pytest.raises(FrozenInstanceError):
        manifest.manifest_id = "forbidden"  # type: ignore[misc]


def test_capture_order_is_normalized_and_duplicate_identity_is_rejected() -> None:
    manifest = _manifest(
        [
            _capture(
                "capture-z",
                experiment_id="experiment-2",
                truth_group_id="group-1",
                artifact_character="E",
            ),
            _capture(
                "capture-b",
                experiment_id="experiment-1",
                truth_group_id="group-2",
                artifact_character="F",
            ),
            _capture(
                "capture-a",
                experiment_id="experiment-1",
                truth_group_id="group-1",
            ),
        ]
    )

    assert manifest.capture_ids == ("capture-a", "capture-b", "capture-z")
    assert manifest.group_split_keys == (
        ("experiment-1", "group-1", "TRAIN"),
        ("experiment-1", "group-2", "TRAIN"),
        ("experiment-2", "group-1", "TRAIN"),
    )

    duplicate = _capture(
        "capture-a", experiment_id="experiment-other", truth_group_id="other"
    )
    with pytest.raises(DatasetManifestError, match="重复 capture_id"):
        _manifest([manifest.captures[0], duplicate])


@pytest.mark.parametrize("grade", [DataGrade.SYNTHETIC, DataGrade.H0, DataGrade.H1])
def test_diagnostic_or_synthetic_grade_cannot_upgrade_to_training(
    grade: DataGrade,
) -> None:
    with pytest.raises(DatasetManifestError, match="不得伪装"):
        _capture("capture-upgrade", grade=grade)


def test_role_identity_is_exact_and_illegal_or_empty_identity_is_rejected() -> None:
    with pytest.raises(DatasetManifestError, match="不得伪装"):
        _capture(
            "capture-cross-role", role=DatasetRole.VALIDATE, grade=DataGrade.T1
        )
    with pytest.raises(DatasetManifestError, match="非法 dataset role"):
        _capture("capture-illegal-role", role="T1")
    with pytest.raises(DatasetManifestError, match="truth_group_id 不能为空"):
        _capture("capture-empty-group", truth_group_id="   ")
    with pytest.raises(DatasetManifestError, match="manifest_id 不能为空"):
        DatasetManifest(
            manifest_id=" ",
            manifest_version=1,
            item_id="near-field",
            recipe_version="v1",
            role=DatasetRole.TRAIN,
            captures=(_capture("capture-1"),),
            created_by="pytest",
            created_at="2026-07-27T12:00:00Z",
        )


def test_round_trip_and_tamper_detection_cover_nested_capture_identity() -> None:
    manifest = _manifest([_capture("capture-1")])
    serialized = manifest.as_manifest()

    restored = DatasetManifest.from_manifest(serialized)
    assert restored == manifest
    restored.verify_identity(manifest.canonical_sha256, manifest.canonical_crc32)

    serialized["captures"][0]["truth_group_id"] = "tampered-group"
    with pytest.raises(DatasetManifestError, match="SHA-256 不匹配"):
        DatasetManifest.from_manifest(serialized)

    object.__setattr__(manifest.captures[0], "experiment_id", "tampered")
    with pytest.raises(DatasetManifestError, match="canonical 身份已失效"):
        manifest.assert_integrity()


def test_schema_v2_binds_every_capture_to_full_admission_artifact_identity() -> None:
    manifest = _manifest([_capture("capture-1")])
    reference = manifest.as_manifest()["captures"][0]

    assert manifest.schema_version == DATASET_MANIFEST_SCHEMA_VERSION == 2
    assert reference["admission_artifact_sha256"] == _hash("D")
    assert reference["admission_artifact_crc32"] == 0x12345678
    assert reference["admission_artifact_size_bytes"] == 4096


def test_persisted_v1_is_explicitly_rejected_without_field_inference() -> None:
    persisted_v1 = _manifest([_capture("capture-1")]).as_manifest()
    persisted_v1["schema_version"] = 1
    for name in (
        "admission_artifact_sha256",
        "admission_artifact_crc32",
        "admission_artifact_size_bytes",
    ):
        persisted_v1["captures"][0].pop(name)

    with pytest.raises(
        DatasetManifestError, match=f"^{LEGACY_MANIFEST_V1_UNTRUSTED}$"
    ):
        DatasetManifest.from_manifest(persisted_v1)


def test_one_truth_group_cannot_bind_multiple_admission_artifacts() -> None:
    with pytest.raises(DatasetManifestError, match="只能绑定一个"):
        _manifest(
            [
                _capture("capture-1", artifact_character="D"),
                _capture("capture-2", artifact_character="E"),
            ]
        )


@pytest.mark.parametrize(
    ("right_overrides", "expected_error"),
    [
        ({"artifact_crc32": 7}, "CRC32、size、组身份"),
        ({"artifact_size_bytes": 8192}, "CRC32、size、组身份"),
        ({"report_character": "E"}, "AdmissionReport 身份"),
        (
            {"experiment_id": "experiment-2", "truth_group_id": "group-2"},
            "CRC32、size、组身份",
        ),
    ],
)
def test_same_artifact_sha_requires_one_complete_identity(
    right_overrides: dict[str, object], expected_error: str
) -> None:
    with pytest.raises(DatasetManifestError, match=expected_error):
        _manifest(
            [
                _capture("capture-1"),
                _capture("capture-2", **right_overrides),
            ]
        )


@pytest.mark.parametrize(
    ("overrides", "expected_error"),
    [
        ({"artifact_crc32": -1}, "U32 范围"),
        ({"artifact_crc32": True}, "U32 范围"),
        ({"artifact_size_bytes": 0}, "正 U32"),
        ({"artifact_size_bytes": True}, "正 U32"),
    ],
)
def test_invalid_artifact_identity_fails_closed(
    overrides: dict[str, object], expected_error: str
) -> None:
    with pytest.raises(DatasetManifestError, match=expected_error):
        _capture("capture-invalid-artifact", **overrides)


def test_manifest_contains_only_references_and_admission_facts() -> None:
    serialized = _manifest([_capture("capture-1")]).as_manifest()
    reference = serialized["captures"][0]

    assert set(reference) == {
        "capture_id",
        "truth_group_id",
        "experiment_id",
        "role",
        "admission_grade",
        "admitted",
        "source_sha256",
        "stage_config_hash",
        "admission_report_sha256",
        "admission_artifact_sha256",
        "admission_artifact_crc32",
        "admission_artifact_size_bytes",
        "reason_codes",
    }
    assert "wave_u16" not in json.dumps(serialized, ensure_ascii=False)
    reference["wave_u16"] = [1, 2, 3]
    with pytest.raises(DatasetManifestError, match="未知字段 wave_u16"):
        DatasetManifest.from_manifest(serialized)
