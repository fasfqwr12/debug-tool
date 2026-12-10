"""离线三段事务预演页面的静态聚焦门。"""

from pathlib import Path
import re


def test_preview_ui_binds_validated_profile_and_shows_safe_results() -> None:
    root = Path(__file__).resolve().parents[1]
    page = (root / "web/pages/tof_training_platform.html").read_text(encoding="utf-8")
    script = (root / "web/js/pages/tof_training_platform.js").read_text(encoding="utf-8")
    api = (root / "web/js/api.js").read_text(encoding="utf-8")

    for element_id in (
        "tof-preview-capture-transaction",
        "tof-capture-preview-request",
        "tof-capture-preview-status",
        "tof-capture-preview-summary",
        "tof-capture-preview-issues",
        "tof-capture-preview-stages",
    ):
        assert element_id in page
        assert element_id in script

    for contract_key in (
        "profile_snapshot_json",
        "expected_profile_sha256",
        "expected_profile_crc32",
        "expected_profile_version",
        "stage_payloads",
        "temporary_store",
        "data_router",
        "qualification",
    ):
        assert contract_key in script

    assert "previewCaptureTransaction" in script
    assert "tof_platform_preview_capture_transaction" in api
    assert "不连接设备、不写正式数据库、不创建真实 T1" in page
    assert "不训练、不发布、不烧录或写 Flash" in page
    assert "PREVIEW_CONTRACT_ONLY" in script


def test_preview_section_has_only_offline_preview_action() -> None:
    root = Path(__file__).resolve().parents[1]
    page = (root / "web/pages/tof_training_platform.html").read_text(encoding="utf-8")
    section = page.split("离线三段事务预演", 1)[1].split("采集 / 导入与数据准入", 1)[0]

    button_labels = {
        re.sub(r"<[^>]+>", "", label).strip()
        for label in re.findall(r"<button\b[^>]*>(.*?)</button>", section, re.S)
    }
    assert button_labels == {"运行离线事务预演"}
    for forbidden in ("开始训练", "发布参数", "连接设备", "写正式库", "烧录设备"):
        assert forbidden not in button_labels
