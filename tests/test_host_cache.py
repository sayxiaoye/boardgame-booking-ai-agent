"""主持人名单只有一份缓存。

以前 `responder` 存实例级、`consult` 存模块级，加/改主持人时可能一个刷了另一个没刷 ——
出现"咨询说没有、预约说有"。现在缓存只在 `HostService` 里。

（本文件取代了 `test_factual_responder.py::test_host_roster_is_loaded_only_once`：
那条测的是已经被删掉的实例级缓存，断言的是机制而不是不变量。）
"""

from __future__ import annotations

from boardgame_booking.services.host_service import HostService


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

    from boardgame_booking.graph import Deps
    from boardgame_booking.graph.query import prepare_consult_query
    from boardgame_booking.domain.factual.responder import FactualResponder

    facts = FactualResponder()
    names = [h["name"] for h in facts.list_hosts()]
    query = prepare_consult_query(
        Deps(llm=None, factual=facts),
        "谁有空",
        {},
        {"question_host": names[0]},
    )

    assert names[0] in query
    assert calls["n"] == 0


def test_writes_invalidate_the_cache_by_themselves(tmp_path):
    """写库自动失效：不需要任何调用方"记得调 invalidate_cache()"。

    以前缓存只有一个 None/非 None 的布尔状态，谁写了库没人知道，
    只能靠注释提醒 —— 忘了就是"咨询说没有、预约说有"。
    """
    url = "sqlite:///" + (tmp_path / "a.db").as_posix()
    service = HostService(url)
    before = service.get_all_hosts()          # 预热
    assert "临时主持人" not in [h["name"] for h in before]

    service.db.hosts.add_host("临时主持人", ["pro_host"], "测试", "男")

    after = [h["name"] for h in HostService(url).get_all_hosts()]
    assert "临时主持人" in after, "写完之后下一次读必须能看见（不靠手动失效）"


def test_cache_is_keyed_per_database(tmp_path):
    """缓存按库分开。

    这是**结构守卫**而不是行为断言，说清楚为什么：版本号只能挡住"内容过期"
    （有人写库 → 版本变了 → 重读），挡不住"两个库共用一格"——
    两个库内容完全一样时，谁也发现不了，直到某天一边加了人、另一边跟着变。
    所以直接看缓存里是不是每个库一格。
    """
    HostService.invalidate_cache()
    a = HostService("sqlite:///" + (tmp_path / "a.db").as_posix())
    b = HostService("sqlite:///" + (tmp_path / "b.db").as_posix())
    a.get_all_hosts()
    b.get_all_hosts()

    assert len(HostService._hosts_cache) == 2, "两个库应当各占一格缓存"
    assert a._dsn in HostService._hosts_cache and b._dsn in HostService._hosts_cache


def test_version_is_counted_per_database(tmp_path):
    """写 A 库不该让 B 库的名单作废（版本号以前是全局一个数）。"""
    a = HostService("sqlite:///" + (tmp_path / "a.db").as_posix())
    b = HostService("sqlite:///" + (tmp_path / "b.db").as_posix())
    a.get_all_hosts()
    b.get_all_hosts()

    before_a, before_b = a.db.hosts.version(), b.db.hosts.version()
    a.db.hosts.add_host("新人", ["pro_host"], "x", "男")

    assert a.db.hosts.version() == before_a + 1, "A 库自己必须涨"
    assert b.db.hosts.version() == before_b, "B 库不该被牵连"


def test_default_hosts_have_gender(tmp_path):
    """种子数据自带性别（与"老库补列"无关，跟着主持人一起走）。"""
    from boardgame_booking.bootstrap.seed import seed_hosts

    service = HostService("sqlite:///" + (tmp_path / "hosts2.db").as_posix())
    seed_hosts(service.db)
    hosts = {host["name"]: host["gender"] for host in service.get_all_hosts()}
    assert hosts["陈屿"] == "男"
    assert hosts["林可"] == "女"
    assert hosts["苏晚"] == "女"
    assert hosts["许清"] == "女"
    assert set(hosts.values()) <= {"男", "女"}
