"""统一 ToF 诊断库存与补采清单的静态聚焦门。"""

from __future__ import annotations

from pathlib import Path
import re


def test_inventory_workbench_has_required_filters_routes_and_fail_closed_text() -> None:
    root = Path(__file__).resolve().parents[1]
    page = (root / "web/pages/tof_training_platform.html").read_text(encoding="utf-8")
    script = (root / "web/js/pages/tof_training_platform.js").read_text(encoding="utf-8")

    for element_id in (
        "tof-inventory-session-filter",
        "tof-inventory-classification-filter",
        "tof-inventory-reason-filter",
        "tof-inventory-missing-filter",
        "tof-inventory-reflectance-filter",
        "tof-inventory-search",
        "tof-inventory-reset",
        "tof-inventory-visible-count",
    ):
        assert element_id in page
        assert element_id in script

    for contract_key in (
        "inventory_id",
        "inventory_route",
        "reason_codes",
        "missing_fields",
        "recapture_action",
        "filter_facets",
    ):
        assert contract_key in script

    assert "filteredInventoryGroups" in script
    assert "applyInventoryFilters" in script
    assert "TRAINING_DISABLED" in script
    assert "旧库存禁止训练和发布" in page
    assert "必须新采 S0/S1/S2 原子事务" in script


def test_inventory_section_has_no_training_release_or_device_write_action() -> None:
    root = Path(__file__).resolve().parents[1]
    page = (root / "web/pages/tof_training_platform.html").read_text(encoding="utf-8")
    section = page.split("采集 / 导入与数据准入", 1)[1].split("统一闭环的 8 个步骤", 1)[0]

    button_labels = {
        re.sub(r"<[^>]+>", "", label).strip()
        for label in re.findall(r"<button\b[^>]*>(.*?)</button>", section, re.S)
    }
    assert button_labels == {"一键只读扫描现有 i2 数据", "清空筛选"}
    assert "开始训练" not in button_labels
    assert "生成T1" not in button_labels
    assert "写Flash" not in button_labels
    assert "烧录" not in button_labels
    assert "只读" in section
