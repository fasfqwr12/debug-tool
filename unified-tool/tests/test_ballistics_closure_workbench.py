from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path

from core import ballistics_closure_db
from core import ballistics_device_cache
from web_api.debug_api import DebugApiMixin


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_TX = (
    "FE FF FF FE 2A E0 01 5A 00 50 C3 00 00 50 00 64 00 D0 07 7D 00 F4 01 "
    "A0 86 01 00 FF 7F FF 7F 01 88 13 00 00 32 00 78 80 02 E0 01 00 04 58 02 75 EF FF FF EF"
)


class _IdAuditParser(HTMLParser):
    """只检查页面 ID 唯一性，避免页签重构产生重复 DOM 锚点。"""

    def __init__(self) -> None:
        super().__init__()
        self.ids: list[str] = []

    def handle_starttag(self, _tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if attributes.get("id"):
            self.ids.append(str(attributes["id"]))


def test_closure_read_apis_force_cache_only_contract(monkeypatch):
    """全部缓存查询入口必须显式声明只读，且不依赖串口或 BLE 状态。"""

    monkeypatch.setattr(
        ballistics_closure_db,
        "summary",
        lambda: {"success": True, "case_count": 52},
    )
    monkeypatch.setattr(
        ballistics_closure_db,
        "list_cases",
        lambda limit=100, offset=0: {
            "success": True,
            "total": 52,
            "limit": limit,
            "offset": offset,
            "rows": [],
        },
    )
    monkeypatch.setattr(
        ballistics_closure_db,
        "get_case_by_tx",
        lambda tx_hex: {"success": True, "closure": {"tx_hex": tx_hex}},
    )
    monkeypatch.setattr(
        ballistics_device_cache,
        "resolve_external_board",
        lambda params=None, tx_hex=None: {
            "success": True,
            "params": params,
            "tx_hex": tx_hex,
        },
    )
    monkeypatch.setattr(
        ballistics_device_cache,
        "cache_summary",
        lambda: {"success": True, "count": 53},
    )
    monkeypatch.setattr(
        ballistics_device_cache,
        "list_records",
        lambda limit=20: {"success": True, "count": 53, "items": [], "limit": limit},
    )
    monkeypatch.setattr(
        ballistics_device_cache,
        "get_record",
        lambda record_id: {"success": True, "record": {"record_id": record_id}},
    )

    api = object.__new__(DebugApiMixin)
    results = [
        api.scope_ballistic_closure_summary(),
        api.scope_ballistic_closure_list(52, 0),
        api.scope_ballistic_closure_get_by_tx(SAMPLE_TX),
        api.scope_ballistic_device_cache_summary(),
        api.scope_ballistic_device_cache_list(100),
        api.scope_ballistic_device_cache_get("device-test-001"),
        api.scope_ballistic_device_cache_resolve(tx_hex=SAMPLE_TX),
    ]

    assert all(item["success"] is True for item in results)
    assert all(item["cache_only"] is True for item in results)
    assert all(item["device_io_performed"] is False for item in results)


def test_device_cache_read_apis_keep_readonly_contract_on_errors(monkeypatch):
    """缓存底层异常也必须保留只读标志，不能让前端误以为访问过设备。"""

    def fail(*_args, **_kwargs):
        raise RuntimeError("cache read failed")

    monkeypatch.setattr(ballistics_device_cache, "cache_summary", fail)
    monkeypatch.setattr(ballistics_device_cache, "list_records", fail)
    monkeypatch.setattr(ballistics_device_cache, "get_record", fail)
    monkeypatch.setattr(ballistics_device_cache, "resolve_external_board", fail)

    api = object.__new__(DebugApiMixin)
    results = [
        api.scope_ballistic_device_cache_summary(),
        api.scope_ballistic_device_cache_list(200),
        api.scope_ballistic_device_cache_get("device-test-001"),
        api.scope_ballistic_device_cache_resolve(tx_hex=SAMPLE_TX),
    ]

    assert all(item["success"] is False for item in results)
    assert all(item["cache_only"] is True for item in results)
    assert all(item["device_io_performed"] is False for item in results)


def test_scope_page_has_independent_three_way_regression_tab():
    """三方回归必须是独立页签，并保留只读提示、筛选、详情和 CSV 导出。"""

    page = (ROOT / "web" / "pages" / "scope_debug.html").read_text(encoding="utf-8")
    required_fragments = (
        'id="bp-tab-closure"',
        'id="bp-tab-panel-closure"',
        'id="br-closure-model"',
        'id="br-closure-scenario"',
        'id="br-closure-tbody"',
        'id="br-closure-detail"',
        "scope_ballistic_closure_summary",
        "scope_ballistic_closure_list",
        "scope_ballistic_closure_get_by_tx",
        "device_io_performed !== false",
        "exportBallisticClosureCsv",
        "外部弹道板 × 模块化前 C × 模块化后 C",
    )
    for fragment in required_fragments:
        assert fragment in page

    parser = _IdAuditParser()
    parser.feed(page)
    assert len(parser.ids) == len(set(parser.ids))


def test_scope_page_has_independent_external_device_cache_tab():
    """设备板原始缓存必须独立于三方算法表，并支持筛选、详情和CSV。"""

    page = (ROOT / "web" / "pages" / "scope_debug.html").read_text(encoding="utf-8")
    required_fragments = (
        'id="bp-tab-device-cache"',
        'id="bp-tab-panel-device-cache"',
        'id="br-device-cache-evidence"',
        'id="br-device-cache-model"',
        'id="br-device-cache-result"',
        'id="br-device-cache-tbody"',
        'id="br-device-cache-detail"',
        "scope_ballistic_device_cache_summary",
        "scope_ballistic_device_cache_list",
        "scope_ballistic_device_cache_get",
        "summary.cache_only !== true",
        "listed.device_io_performed !== false",
        "renderBallisticDeviceCacheTable",
        "showBallisticDeviceCacheDetail",
        "exportBallisticDeviceCacheCsv",
        "外部设备弹道板原始事务缓存",
        "人工直连候选",
        "正式W515/N32链路",
        "完整52B TX、23B RX",
    )
    for fragment in required_fragments:
        assert fragment in page

    # 外板黑盒模型作为独立页签追加；原始设备缓存页仍须保留。
    assert "['single', 'device-cache', 'closure', 'adjudication', 'external-model']" in page
    init_body = page.split("async init() {", 1)[1].split("async switchBallisticTab", 1)[0]
    assert "await this.refreshLiveStatus(false)" not in init_body
    assert "await this.refreshBallisticDeviceCache(false)" in init_body
    parser = _IdAuditParser()
    parser.feed(page)
    assert len(parser.ids) == len(set(parser.ids))


def test_scope_page_has_independent_algorithm_adjudication_tab():
    """算法裁决必须与原始缓存/原始三方表分离，并展示回绕、统一语义和赢家。"""
    page = (ROOT / "web" / "pages" / "scope_debug.html").read_text(encoding="utf-8")
    required_fragments = (
        'id="bp-tab-adjudication"',
        'id="bp-tab-panel-adjudication"',
        'id="br-adjudication-model"',
        'id="br-adjudication-winner"',
        'id="br-adjudication-tbody"',
        'id="br-adjudication-detail"',
        "scope_ballistic_adjudication_summary",
        "scope_ballistic_adjudication_list",
        "scope_ballistic_adjudication_get",
        "summaryResult.cache_only !== true",
        "listed.device_io_performed !== false",
        "renderBallisticAdjudicationTable",
        "showBallisticAdjudicationDetail",
        "exportBallisticAdjudicationCsv",
        "外板解回绕",
        "周期65536",
        "不是实弹真值",
        "不借用当前C",
    )
    for fragment in required_fragments:
        assert fragment in page

    parser = _IdAuditParser()
    parser.feed(page)
    assert len(parser.ids) == len(set(parser.ids))
