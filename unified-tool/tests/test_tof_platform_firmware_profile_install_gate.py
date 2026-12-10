"""只读 ToF Profile Provider 安装服务的一次性聚焦门。

本测试把安装目标全部替换到 pytest 临时目录，只验证候选四件套、Keil 工程
预检、独立授权、原子安装和失败回滚。它不会写 i2/J58 正式工程，不连接设备，
不构建固件，不写 Flash，也不提升 T1/V1/F1 或发布资格。
"""

from __future__ import annotations

import copy
import json
import xml.etree.ElementTree as ET
from dataclasses import replace
from pathlib import Path

import pytest

from core.tof_platform import firmware_profile_install_service as service
from core.tof_platform.firmware_profile_export_service import (
    build_firmware_profile_export,
)
from core.tof_platform.profile_contract import ProductMode
from tests.test_tof_platform_firmware_profile_export_gate import (
    _j58_profile_with_runtime_compensation,
    _request as export_request,
)
from tests.tof_platform_runtime_profile_fixtures import (
    build_complete_profile_content_fixture,
)


def _project_xml(target_name: str, anchor_name: str, extra: str = "") -> str:
    """生成只含一个目标和一个 Shadow Hook 的明文 Keil 工程。"""

    return (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<Project><Targets><Target>\n"
        f"<TargetName>{target_name}</TargetName>\n"
        "<Groups><Group><GroupName>Measuring</GroupName><Files>\n"
        "<File>\n"
        f"<FileName>{anchor_name}</FileName>\n"
        "<FileType>1</FileType>\n"
        f"<FilePath>..\\..\\components\\Measuring\\{anchor_name}</FilePath>\n"
        "</File>\n"
        f"{extra}\n"
        "</Files></Group></Groups>\n"
        "</Target></Targets></Project>\n"
    )


def _candidate(target: str) -> dict[str, object]:
    """复用已通过导出门的Profile fixture生成真实候选四件套。"""

    if target == "i2":
        profile = build_complete_profile_content_fixture(
            product_mode=ProductMode.FREQUENCY_TUNED,
            include_i2_compensation=True,
        )
    else:
        profile = _j58_profile_with_runtime_compensation()
    return build_firmware_profile_export(export_request(profile, target))


def _sandbox_target(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    target_key: str,
    *,
    project_extra: str = "",
) -> service._InstallTarget:
    """将服务内固定目标替换为完全隔离的临时工程。"""

    original = service._TARGETS[target_key]
    root = tmp_path / target_key
    install_dir = root / "generated"
    project_file = root / "project.uvprojx"
    root.mkdir(parents=True, exist_ok=True)
    project_file.write_text(
        _project_xml(target_key.upper(), original.shadow_anchor_name, project_extra),
        encoding="utf-8",
        newline="\n",
    )
    target = replace(original, install_dir=install_dir, project_file=project_file)
    targets = dict(service._TARGETS)
    targets[target_key] = target
    monkeypatch.setattr(service, "_TARGETS", targets)
    return target


def _preflight_request(candidate: dict[str, object]) -> dict[str, object]:
    return {"schema_version": 1, "candidate_package": candidate}


def _install_request(
    candidate: dict[str, object],
    plan_sha: str,
    *,
    confirmation: str = service.FIRMWARE_PROFILE_INSTALL_CONFIRMATION,
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "candidate_package": candidate,
        "expected_install_plan_sha256": plan_sha,
        "authorization": {
            "allow_project_write": True,
            "confirmation": confirmation,
            "operator": "pytest-provider-installer",
            "authorized_at_utc": "2026-07-30T01:00:00Z",
        },
    }


def _installed_payloads(target: service._InstallTarget) -> dict[Path, bytes | None]:
    """只快照安装责任文件，备份审计目录不属于工程回滚内容。"""

    paths = [
        target.install_dir / target.header_name,
        target.install_dir / target.data_name,
        target.install_dir / target.source_name,
        target.install_dir / target.manifest_name,
        target.project_file,
    ]
    return {path: path.read_bytes() if path.is_file() else None for path in paths}


def test_firmware_profile_install_focused_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """一次覆盖双目标、失败关闭、幂等、TOCTOU和写中回滚。"""

    candidates = {key: _candidate(key) for key in ("i2", "j58")}

    # i2/J58 都必须严格识别四件套；预检不能产生任何目标文件或工程变化。
    for key in ("i2", "j58"):
        target = _sandbox_target(monkeypatch, tmp_path, key)
        before = _installed_payloads(target)
        preflight = service.preflight_firmware_profile_install(
            _preflight_request(candidates[key])
        )
        assert preflight["status"] == "PREFLIGHT_READY"
        assert preflight["read_only"] is True
        assert preflight["project_file_modified"] is False
        assert preflight["firmware_files_written"] is False
        assert len(preflight["planned_writes"]) == 5
        assert _installed_payloads(target) == before

    # 候选目标、Manifest和重复工程条目不一致时必须在写入前拒绝。
    bad_target = copy.deepcopy(candidates["i2"])
    bad_target["target"] = "j58"
    with pytest.raises(service.FirmwareProfileInstallError):
        service.preflight_firmware_profile_install(_preflight_request(bad_target))

    bad_manifest = copy.deepcopy(candidates["i2"])
    bad_manifest["manifest"]["candidate_status"] = "INVALID"
    with pytest.raises(service.FirmwareProfileInstallError, match="Manifest"):
        service.preflight_firmware_profile_install(_preflight_request(bad_manifest))

    original_i2 = service._TARGETS["i2"]
    duplicate = (
        "<File>"
        f"<FileName>{original_i2.source_name}</FileName>"
        "<FileType>1</FileType>"
        f"<FilePath>{original_i2.project_source_path}</FilePath>"
        "</File>"
        "<File>"
        f"<FileName>{original_i2.source_name}</FileName>"
        "<FileType>1</FileType>"
        f"<FilePath>{original_i2.project_source_path}</FilePath>"
        "</File>"
    )
    _sandbox_target(monkeypatch, tmp_path / "duplicate", "i2", project_extra=duplicate)
    with pytest.raises(service.FirmwareProfileInstallError, match="重复"):
        service.preflight_firmware_profile_install(_preflight_request(candidates["i2"]))

    # 在新的隔离工程上验证计划SHA、固定确认、成功安装及重复安装幂等。
    target = _sandbox_target(monkeypatch, tmp_path / "install", "i2")
    preflight = service.preflight_firmware_profile_install(
        _preflight_request(candidates["i2"])
    )
    wrong_sha = "0" * 64
    with pytest.raises(service.FirmwareProfileInstallError, match="计划已变化"):
        service.install_firmware_profile_package(
            _install_request(candidates["i2"], wrong_sha)
        )
    with pytest.raises(service.FirmwareProfileInstallError, match="固定确认"):
        service.install_firmware_profile_package(
            _install_request(
                candidates["i2"],
                preflight["install_plan_sha256"],
                confirmation="WRONG_CONFIRMATION",
            )
        )

    installed = service.install_firmware_profile_package(
        _install_request(candidates["i2"], preflight["install_plan_sha256"])
    )
    assert installed["status"] == "INSTALLED_NOT_BUILT"
    assert installed["backup_created"] is True
    assert installed["project_file_modified"] is True
    assert installed["firmware_files_written"] is True
    assert installed["build_started"] is False
    assert installed["device_connected"] is False
    assert installed["flash_written"] is False
    assert installed["release_eligible"] is False
    project_text = target.project_file.read_text(encoding="utf-8")
    project_root = ET.fromstring(project_text)
    provider_rows = [
        row
        for row in project_root.findall(".//File")
        if (row.findtext("FileName") or "").strip() == target.source_name
    ]
    assert len(provider_rows) == 1
    assert (provider_rows[0].findtext("FilePath") or "").strip() == target.project_source_path

    idempotent_plan = service.preflight_firmware_profile_install(
        _preflight_request(candidates["i2"])
    )
    assert idempotent_plan["status"] == "ALREADY_INSTALLED"
    before_idempotent = _installed_payloads(target)
    idempotent = service.install_firmware_profile_package(
        _install_request(candidates["i2"], idempotent_plan["install_plan_sha256"])
    )
    assert idempotent["status"] == "ALREADY_INSTALLED_NOT_BUILT"
    assert idempotent["backup_created"] is False
    assert _installed_payloads(target) == before_idempotent

    # 预检后工程或候选目标状态发生变化，旧计划摘要必须拒绝TOCTOU写入。
    toctou_target = _sandbox_target(monkeypatch, tmp_path / "toctou", "j58")
    toctou_plan = service.preflight_firmware_profile_install(
        _preflight_request(candidates["j58"])
    )
    with toctou_target.project_file.open("a", encoding="utf-8") as stream:
        stream.write("<!-- external mutation -->\n")
    with pytest.raises(service.FirmwareProfileInstallError, match="TOCTOU"):
        service.install_firmware_profile_package(
            _install_request(candidates["j58"], toctou_plan["install_plan_sha256"])
        )

    # 写到第二个责任文件时注入故障；所有工程责任文件必须恢复到写前状态。
    rollback_target = _sandbox_target(monkeypatch, tmp_path / "rollback", "j58")
    rollback_plan = service.preflight_firmware_profile_install(
        _preflight_request(candidates["j58"])
    )
    before_failure = _installed_payloads(rollback_target)
    original_replace = service._atomic_replace_bytes
    calls = {"count": 0}

    def fail_second_write(path: Path, content: bytes) -> None:
        calls["count"] += 1
        if calls["count"] == 2:
            raise OSError("injected provider write failure")
        original_replace(path, content)

    monkeypatch.setattr(service, "_atomic_replace_bytes", fail_second_write)
    with pytest.raises(service.FirmwareProfileInstallError, match="完整回滚"):
        service.install_firmware_profile_package(
            _install_request(candidates["j58"], rollback_plan["install_plan_sha256"])
        )
    assert _installed_payloads(rollback_target) == before_failure
    assert list(rollback_target.install_dir.glob("*.c")) == []
    assert list(rollback_target.install_dir.glob("*.h")) == []
    assert list(rollback_target.install_dir.glob("*.inc")) == []
    assert list(rollback_target.install_dir.glob("*.json")) == []
