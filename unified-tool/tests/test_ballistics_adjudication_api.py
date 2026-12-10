from __future__ import annotations

from core import ballistics_adjudication
from web_api.debug_api import DebugApiMixin


def test_adjudication_apis_force_readonly_contract(monkeypatch):
    """三个裁决 API 的成功结果必须显式声明只读且零设备 I/O。"""
    monkeypatch.setattr(ballistics_adjudication, "summary", lambda: {"success": True, "summary": {"case_count": 52}})
    monkeypatch.setattr(
        ballistics_adjudication,
        "list_cases",
        lambda limit=200, offset=0, model=None, winner=None: {
            "success": True, "rows": [], "limit": limit, "offset": offset,
            "model": model, "winner": winner,
        },
    )
    monkeypatch.setattr(ballistics_adjudication, "get_case", lambda identifier: {"success": True, "case": {"case_id": identifier}})

    api = object.__new__(DebugApiMixin)
    results = [
        api.scope_ballistic_adjudication_summary(),
        api.scope_ballistic_adjudication_list(52, 0, "G7", "local_c"),
        api.scope_ballistic_adjudication_get(49),
    ]

    assert all(result["success"] is True for result in results)
    assert all(result["cache_only"] is True for result in results)
    assert all(result["device_io_performed"] is False for result in results)
    assert results[1]["limit"] == 52
    assert results[1]["model"] == "G7"
    assert results[1]["winner"] == "local_c"


def test_adjudication_apis_keep_readonly_contract_on_errors(monkeypatch):
    """底层异常不能改变“没有访问设备”的事实。"""
    def fail(*_args, **_kwargs):
        raise RuntimeError("offline cache failed")

    monkeypatch.setattr(ballistics_adjudication, "summary", fail)
    monkeypatch.setattr(ballistics_adjudication, "list_cases", fail)
    monkeypatch.setattr(ballistics_adjudication, "get_case", fail)

    api = object.__new__(DebugApiMixin)
    results = [
        api.scope_ballistic_adjudication_summary(),
        api.scope_ballistic_adjudication_list(),
        api.scope_ballistic_adjudication_get(1),
    ]

    assert all(result["success"] is False for result in results)
    assert all(result["cache_only"] is True for result in results)
    assert all(result["device_io_performed"] is False for result in results)
    assert all("offline cache failed" in result["error"] for result in results)


def test_debug_api_mixin_exposes_adjudication_methods():
    """pywebview 暴露层必须绑定完整的摘要、列表和详情入口。"""
    for name in (
        "scope_ballistic_adjudication_summary",
        "scope_ballistic_adjudication_list",
        "scope_ballistic_adjudication_get",
    ):
        assert callable(getattr(DebugApiMixin, name, None))

