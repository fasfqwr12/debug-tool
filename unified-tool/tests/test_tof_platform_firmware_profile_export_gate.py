"""固件只读 Profile 候选包的一次性聚焦集成门。

本门只验证新生产链：外部身份绑定快照 -> RuntimeProfileHandle -> 无指针 C99
候选包 -> Web API / 工作台下载入口。它不连接设备、不写固件工程、不写 Flash，
也不把合成 Profile 当成真实 T1/V1/F1 或物理测距验证。
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from core.tof_platform.firmware_profile_export_service import (
    FIRMWARE_PROFILE_EXPORT_SCHEMA_VERSION,
    FIRMWARE_PROFILE_INSTALL_SCHEMA_VERSION,
    FIRMWARE_PROFILE_REVIEW_CONFIRMATION,
    FIRMWARE_PROFILE_REVIEW_DECISION,
    FirmwareProfileExportError,
    build_firmware_profile_export,
)
from core.tof_platform.profile_contract import (
    CanonicalBlock,
    ProductMode,
    ProfileContent,
)
from core.tof_platform.profile_snapshot_io import export_profile_snapshot
from tests.tof_platform_runtime_profile_fixtures import (
    build_complete_profile_content_fixture,
)


ROOT = Path(__file__).resolve().parents[1]
CORE_INCLUDE = Path(
    "E:/tof/ruanjianshenzhenxuexi/tof-ranging-core/include"
)


def _request(profile: ProfileContent, target: str) -> dict[str, object]:
    """把 fixture 变为与工作台相同的三重外部身份绑定请求。"""

    exported = export_profile_snapshot(profile)
    identity = exported["identity"]
    return {
        "schema_version": FIRMWARE_PROFILE_EXPORT_SCHEMA_VERSION,
        "target": target,
        "profile_snapshot_json": exported["canonical_json"],
        "expected_sha256": identity["content_sha256"],
        "expected_crc32": identity["content_crc32"],
        "expected_profile_version": identity["profile_version"],
        "review": {
            "schema_version": FIRMWARE_PROFILE_INSTALL_SCHEMA_VERSION,
            "decision": FIRMWARE_PROFILE_REVIEW_DECISION,
            "confirmation": FIRMWARE_PROFILE_REVIEW_CONFIRMATION,
            "reviewer": "pytest-read-only-provider-review",
            "reviewed_at_utc": "2026-07-30T00:00:00Z",
            "profile_sha256": identity["content_sha256"],
            "profile_crc32": identity["content_crc32"],
            "profile_version": identity["profile_version"],
        },
    }


def _j58_profile_with_runtime_compensation() -> ProfileContent:
    """构造可物化的调压 Profile，仅验证接口，不冒充真实 J58 拟合。"""

    base = build_complete_profile_content_fixture(
        product_mode=ProductMode.VOLTAGE_TUNED
    )
    whitelist = tuple(
        {
            "product_mode": int(model.route.product_mode),
            "stage_id": int(model.route.stage_id),
            "signal_class": int(model.route.signal_class),
            "base_model_id": int(model.model_id),
            "base_model_version": int(model.model_version),
            "feature_schema_version": int(model.route.feature_schema_version),
        }
        for model in base.models
    )
    compensation = CanonicalBlock(
        section_id="COMPENSATION",
        schema_version=1,
        payload={
            "algorithm_id": 2,
            "algorithm_version": 1,
            "product_mode": int(ProductMode.VOLTAGE_TUNED),
            "base_model_id": 2,
            "base_model_version": 2,
            "feature_schema_version": 7,
            "allowed_signal_class_mask": (1 << 1) | (1 << 2),
            "model_whitelist": whitelist,
        },
    )
    return ProfileContent(
        versions=base.versions,
        profile_version=base.profile_version,
        product_mode=base.product_mode,
        capability_mask=base.capability_mask,
        stage_configs=base.stage_configs,
        models=base.models,
        global_blocks=(*base.global_blocks, compensation),
    )


def _write_and_syntax_check(tmp_path: Path, package: dict[str, object]) -> None:
    """以公共 C 头文件编译生成源，证明输出不是桌面指针字节的伪文件。"""

    compiler = shutil.which("gcc") or shutil.which("clang")
    if compiler is None:
        pytest.skip("当前环境没有 C99 编译器，无法执行生成包语法门")
    tmp_path.mkdir(parents=True, exist_ok=True)
    files = package["files"]
    assert isinstance(files, list)
    for item in files:
        assert isinstance(item, dict)
        path = tmp_path / str(item["relative_path"])
        path.write_text(str(item["content"]), encoding="utf-8", newline="\n")
    source = next(
        tmp_path / str(item["relative_path"])
        for item in files
        if str(item["relative_path"]).endswith(".c")
    )
    checked = subprocess.run(
        [
            compiler,
            "-std=c99",
            "-fsyntax-only",
            "-I",
            str(tmp_path),
            "-I",
            str(CORE_INCLUDE),
            str(source),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert checked.returncode == 0, checked.stderr or checked.stdout


def test_firmware_profile_export_end_to_end_gate(tmp_path: Path) -> None:
    """一次覆盖 i2/J58、失败关闭、API/页面接线和下载文件的聚焦门。"""

    i2_profile = build_complete_profile_content_fixture(include_i2_compensation=True)
    j58_profile = _j58_profile_with_runtime_compensation()

    for target, profile, provider in (
        ("i2", i2_profile, "I2_TofPublicShadow_GetProfile"),
        ("j58", j58_profile, "J58_TofPublicShadow_GetProfile"),
    ):
        package = build_firmware_profile_export(_request(profile, target))
        assert package["success"] is True
        assert package["status"] == "CANDIDATE_FIRMWARE_PROFILE_EXPORT_READY"
        assert package["provider_symbol"] == provider
        assert package["generator"]["pointer_bytes_not_serialized"] is True
        assert package["firmware_project_written"] is False
        assert package["device_connected"] is False
        assert package["flash_written"] is False
        source = next(
            item["content"]
            for item in package["files"]
            if item["relative_path"].endswith(".c")
        )
        assert provider in source
        assert provider + "StageConfig" in source
        assert "stage_id >= 3U" in source
        assert ".payload = (const void *)&s_tof_profile_" in source or (
            ".payload = (const void *)&s_tof_profile_"
            in next(
                item["content"]
                for item in package["files"]
                if item["relative_path"].endswith(".inc")
            )
        )
        _write_and_syntax_check(tmp_path / target, package)

    wrong_target = _request(i2_profile, "j58")
    with pytest.raises(FirmwareProfileExportError, match="只接受"):
        build_firmware_profile_export(wrong_target)

    bad_identity = dict(_request(i2_profile, "i2"))
    bad_identity["expected_crc32"] = int(bad_identity["expected_crc32"]) ^ 1
    from web_api import tof_platform_api

    api_ready = tof_platform_api.tof_platform_build_firmware_profile_export(
        None, json.dumps(_request(i2_profile, "i2"), ensure_ascii=False)
    )
    assert api_ready["success"] is True
    assert api_ready["provider_symbol"] == "I2_TofPublicShadow_GetProfile"

    blocked = tof_platform_api.tof_platform_build_firmware_profile_export(
        None, json.dumps(bad_identity, ensure_ascii=False)
    )
    assert blocked["success"] is False
    assert blocked["firmware_project_written"] is False
    assert blocked["device_connected"] is False
    assert blocked["flash_written"] is False

    html = (ROOT / "web/pages/tof_training_platform.html").read_text(encoding="utf-8")
    page_js = (ROOT / "web/js/pages/tof_training_platform.js").read_text(encoding="utf-8")
    api_js = (ROOT / "web/js/api.js").read_text(encoding="utf-8")
    assert 'id="tof-build-firmware-profile-export"' in html
    assert 'id="tof-firmware-profile-reviewer"' in html
    assert 'id="tof-firmware-profile-review-approved"' in html
    assert "buildFirmwareProfileExport" in page_js
    assert "downloadFirmwareProfileFile" in page_js
    assert FIRMWARE_PROFILE_REVIEW_CONFIRMATION in page_js
    assert "tof_platform_build_firmware_profile_export" in api_js
    node = shutil.which("node")
    assert node, "聚焦门缺少 Node.js，无法验证工作台脚本语法"
    for path in (
        ROOT / "web/js/api.js",
        ROOT / "web/js/pages/tof_training_platform.js",
    ):
        checked = subprocess.run(
            [node, "--check", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert checked.returncode == 0, checked.stderr or checked.stdout
