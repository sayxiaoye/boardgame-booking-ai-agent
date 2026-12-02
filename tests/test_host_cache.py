"""主持人名单只有一份缓存。

以前 `responder` 存实例级、`consult` 存模块级，加/改主持人时可能一个刷了另一个没刷 ——
出现"咨询说没有、预约说有"。现在缓存只在 `HostService` 里。

（本文件取代了 `test_factual_responder.py::test_host_roster_is_loaded_only_once`：
那条测的是已经被删掉的实例级缓存，断言的是机制而不是不变量。）
"""

from __future__ import annotations

from services.host_service import HostService


def _warm_then_count(monkeypatch):
    """先预热（把种子检查、补性别走完），再开始统计仓储层的读次数。"""
    HostService.invalidate_cache()
    HostService().get_all_hosts()

    service = HostService()
    repo_cls = type(service.db.hosts)
    original = repo_cls.get_all_hosts
    calls = {"n": 0}

    def counting(self):
        calls["n"] += 1
        return original(self)

    monkeypatch.setattr(repo_cls, "get_all_hosts", counting)
    return calls


def test_warm_calls_do_not_touch_the_database(monkeypatch):
    calls = _warm_then_count(monkeypatch)

    first = HostService().get_all_hosts()
    second = HostService().get_all_hosts()

    assert calls["n"] == 0, "热路径不该再读库（包括种子检查）"
    assert [h["name"] for h in first] == [h["name"] for h in second]


def test_invalidate_forces_a_reload(monkeypatch):
    calls = _warm_then_count(monkeypatch)

    HostService.invalidate_cache()
    HostService().get_all_hosts()

    assert calls["n"] >= 1, "失效之后必须重新读一次"


def test_callers_cannot_poison_the_cache(monkeypatch):
    """返回的是副本：调用方改了列表或字典，缓存不受影响。"""
    _warm_then_count(monkeypatch)

    hosts = HostService().get_all_hosts()
    original_len = len(hosts)
    hosts[0]["name"] = "被改掉的"
    hosts.append({"name": "幽灵主持人"})

    again = HostService().get_all_hosts()
    assert again[0]["name"] != "被改掉的"
    assert len(again) == original_len


def test_the_two_callers_share_one_source(monkeypatch):
    """consult 与 responder 拿的是同一份名单，不再是两份缓存。"""
    calls = _warm_then_count(monkeypatch)

    from agent_graph.nodes.consult import _host_names
    from agents.factual.responder import FactualResponder

    names = _host_names()
    hosts = FactualResponder()._load_hosts()

    assert names == {h["name"] for h in hosts}
    assert calls["n"] == 0
