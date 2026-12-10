"""外部弹道板兼容拟合：固定读缓存，不接触真实链路。"""
from __future__ import annotations

from pathlib import Path

from core import ballistics_external_board_fit as fit
from core import ballistics_runner
from web_api.debug_api import DebugApiMixin


def _candidate(result: dict, candidate_id: str) -> dict:
    return next(item for item in result["candidate_summaries"] if item["candidate_id"] == candidate_id)


def test_fit_uses_52_case_cache_and_keeps_physical_core_boundary():
    result = fit.evaluate()

    assert result["success"] is True
    assert result["cache_only"] is True
    assert result["device_io_performed"] is False
    assert result["sample_count"] == 52
    assert result["recommended"]["candidate_id"] in {"residual_range_lut", "residual_context_lut", "affine_by_model"}
    assert "physics_core" in result["contracts"]["core_boundary"]
    assert len(result["rows"]) == 52
    for row in result["rows"]:
        impact = row["impact_offset_mm"]
        assert impact["external_board"] == row["external_board_mm"]
        assert impact["local_c"] == row["local_c_mm"]
        assert impact["prediction"] == row["prediction_mm"]
        assert row["legacy_mm_fields_semantics"] == "impact_offset_mm"


def test_profile_points_invert_impact_residual_for_legacy_aim_correction_abi():
    samples, _meta = fit._extract_samples()
    sample = next(item for item in samples if item.model == "G1" and item.range_m == 300.0)
    point = next(item for item in fit._profile_points(samples)["G1"] if item["range_m"] == 300)

    assert point["residual_h_mm"] == fit._round_i32(-sample.residual_h)
    assert point["residual_v_mm"] == fit._round_i32(-sample.residual_v)


def test_fit_samples_are_one_to_one_with_adjudicated_impact_offsets():
    """拟合输入必须逐条读取落点字段，不能退回旧瞄准修正口径。"""
    samples, meta = fit._extract_samples()
    adjudicated = fit.ballistics_adjudication.list_cases(limit=2000)
    rows_by_id = {row["case_id"]: row for row in adjudicated["rows"]}

    assert meta["source_total"] == 52
    assert len(samples) == 52
    for sample in samples:
        impact = rows_by_id[sample.case_id]["impact_offset_mm"]
        assert sample.external_h == impact["external_board"]["h"]
        assert sample.external_v == impact["external_board"]["v"]
        assert sample.local_h == impact["local_c"]["h"]
        assert sample.local_v == impact["local_c"]["v"]
        assert sample.rk4_h == impact["rk4_reference"]["h"]
        assert sample.rk4_v == impact["rk4_reference"]["v"]


def test_profile_converts_impact_residual_to_aim_correction_residual():
    """C 兼容入口叠加在瞄准修正上，因此导出表必须把落点残差反号。"""
    def sample(case_id: int, model: str, distance: float, external_h: float, external_v: float) -> fit.FitSample:
        return fit.FitSample(
            case_id=case_id, tx_sha256=f"case-{case_id}", model=model, range_m=distance,
            angle_deg=0.0, head_wind_ms=0.0, cross_wind_ms=0.0,
            external_h=external_h, external_v=external_v,
            local_h=10.0, local_v=-20.0, rk4_h=None, rk4_v=None, wire_input={},
        )

    samples = [
        sample(1, "G1", 100.0, 40.0, -70.0),
        sample(2, "G1", 200.0, 50.0, -80.0),
        sample(3, "G7", 100.0, 40.0, -70.0),
        sample(4, "G7", 200.0, 50.0, -80.0),
    ]
    points = fit._profile_points(samples)

    for model in ("G1", "G7"):
        # 100m 落点残差为 (+30,-50)，写给瞄准修正入口应为 (-30,+50)。
        assert points[model][0]["residual_h_mm"] == -30
        assert points[model][0]["residual_v_mm"] == 50
        # 200m 落点残差为 (+40,-60)，同样逐轴取反一次。
        assert points[model][1]["residual_h_mm"] == -40
        assert points[model][1]["residual_v_mm"] == 60


def test_range_lut_reproduces_cached_external_board_better_than_raw_local_c():
    result = fit.evaluate()
    raw = _candidate(result, "local_c_raw")
    lut = _candidate(result, "residual_range_lut")

    assert lut["train"]["vector_error_mm"]["mean"] < raw["train"]["vector_error_mm"]["mean"]
    assert lut["loocv"]["vector_error_mm"]["mean"] < raw["loocv"]["vector_error_mm"]["mean"]


def test_fit_api_exposes_readonly_contract_and_model_filter():
    api = object.__new__(DebugApiMixin)
    result = api.scope_ballistic_external_board_fit_run({"model": "G1", "max_rows": 300})

    assert result["success"] is True
    assert result["cache_only"] is True
    assert result["device_io_performed"] is False
    assert result["sample_count"] == 26
    assert all(row["model"] == "G1" for row in result["rows"])


def test_fit_page_assets_are_present_in_editable_and_runtime_trees():
    root = Path(__file__).resolve().parents[1]
    for relative in (
        "web/pages/ballistics_fit.html",
        "web/js/pages/ballistics_fit.js",
        "runtime/web/pages/ballistics_fit.html",
        "runtime/web/js/pages/ballistics_fit.js",
    ):
        assert (root / relative).is_file(), relative
    assert "window.BallisticsFitPage" in (root / "web/js/pages/ballistics_fit.js").read_text(encoding="utf-8")


def test_exported_c_profile_is_immutable_and_validated_against_all_52_cache_cases(tmp_path):
    """训练导出必须先落在制品目录，并由临时 DLL 证明不改变基础 C。"""
    exported = fit.export_profile(export_root=tmp_path)

    assert exported["success"] is True
    assert exported["sdk_sync_performed"] is False
    assert exported["device_io_performed"] is False
    assert exported["training_sample_count"] == 52
    assert exported["coverage"]["G1"]["point_count"] == 20
    assert exported["coverage"]["G7"]["point_count"] == 20
    assert Path(exported["artifact"]["profile_c"]).is_file()
    assert Path(exported["artifact"]["manifest"]).is_file()

    verified = fit.verify_profile(exported["profile_id"], export_root=tmp_path)

    assert verified["success"] is True
    assert verified["verified"] is True
    assert verified["case_count"] == 52
    assert verified["gates"]["base_solver_52_case_byte_equal"]["passed"] is True
    assert verified["gates"]["profile_identity"]["passed"] is True
    assert verified["gates"]["compat_execution_and_coverage"]["passed"] is True
    assert verified["gates"]["compat_semantic_output"]["passed"] is True
    assert verified["gates"]["compatibility_improves_cached_external_target"]["passed"] is True
    assert verified["compatibility_error_mm"]["mean"] < verified["local_c_error_mm"]["mean"]
    assert Path(verified["report_path"]).is_file()


def test_sync_requires_explicit_confirmation_and_default_sdk_remains_unchanged(tmp_path):
    """用户没有明确确认时，API 不得覆盖 SDK 的默认 profile 文件。"""
    exported = fit.export_profile(export_root=tmp_path)
    source_before = ballistics_runner.BALLISTICS_EXTERNAL_COMPAT_PROFILE_C.read_bytes()

    denied = fit.sync_profile_to_sdk(exported["profile_id"], confirmed=False, export_root=tmp_path)

    assert denied["success"] is False
    assert denied["synced_to_sdk"] is False
    assert denied["workspace_write_performed"] is False
    assert ballistics_runner.BALLISTICS_EXTERNAL_COMPAT_PROFILE_C.read_bytes() == source_before


def test_confirmed_sync_can_be_proven_in_an_isolated_sdk_target_without_touching_default_sdk(tmp_path):
    """确认同步会先复验，并只替换唯一 profile 目标；本测试不碰真实 SDK 文件。"""
    exported = fit.export_profile(export_root=tmp_path)
    source_before = ballistics_runner.BALLISTICS_EXTERNAL_COMPAT_PROFILE_C.read_bytes()
    isolated_target = tmp_path / "isolated_sdk" / "ballistics_external_compat_profile.c"

    synced = fit.sync_profile_to_sdk(
        exported["profile_id"],
        confirmed=True,
        export_root=tmp_path,
        target_path=isolated_target,
    )

    assert synced["success"] is True
    assert synced["synced_to_sdk"] is True
    assert synced["firmware_updated"] is False
    assert synced["device_io_performed"] is False
    assert isolated_target.is_file()
    assert synced["sdk_profile_sha256"] == exported["artifact"]["profile_c_sha256"]
    assert synced["verification"]["verified"] is True
    assert ballistics_runner.BALLISTICS_EXTERNAL_COMPAT_PROFILE_C.read_bytes() == source_before


def test_fit_api_exposes_profile_lifecycle_without_device_io():
    """上位机 API 必须把导出、验证和 SDK 同步分成三个受控动作。"""
    for name in (
        "scope_ballistic_external_board_fit_export_profile",
        "scope_ballistic_external_board_fit_verify_profile",
        "scope_ballistic_external_board_fit_sync_profile",
    ):
        assert callable(getattr(DebugApiMixin, name, None)), name

    api = object.__new__(DebugApiMixin)
    missing = api.scope_ballistic_external_board_fit_verify_profile({})
    denied = api.scope_ballistic_external_board_fit_sync_profile({"profile_id": "external_board_compat_v1_0000000000000000"})
    assert missing["success"] is False and missing["device_io_performed"] is False
    assert denied["success"] is False and denied["device_io_performed"] is False
