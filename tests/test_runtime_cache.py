"""服务生命周期：一个进程一个 router、domain 不自己造服务、缓存有上限。

背景（2026-12-09）：
- 24 处 `XxxService()` 各自 `DatabaseRouter()` → `create_engine` + `create_all`；
- `ChatRuntime.apps` 只增不减，N 个用户 = N×2 个引擎 + N 份 FAISS 索引；
- domain 直接 `HostService()`，测试替身插不进去。

现在的形状：
- `db.shared_router()` 进程级一个 router（按 dsn 区分，测试临时库各自独立）；
- 服务只**接收** router，不再拥有它 → 谁都不需要 `close()`
  （上一版的六个副本、以及后来抽出来的 `owns_router.py` mixin 都删了）；
- 实例由 `services.provider` 持有，domain 只按名字取。
"""

from __future__ import annotations

import asyncio
import ast
import re
from pathlib import Path

import boardgame_booking.api.chat_handler_graph as ch
from boardgame_booking.api.chat_handler_graph import ChatRuntime

ROOT = Path(__file__).resolve().parents[1]
from boardgame_booking.config.paths import PACKAGE_DIR
SERVICES = PACKAGE_DIR / "services"
DOMAIN = PACKAGE_DIR / "domain"


class FakeDeps:
    """只为记账：谁被建、谁被丢。"""

    def __init__(self, uid):
        self.uid = uid


def _patch_builders(monkeypatch, limit):
    built: list[FakeDeps] = []

    def fake_deps(**kwargs):
        deps = FakeDeps(kwargs.get("user_id"))
        built.append(deps)
        return deps

    monkeypatch.setattr(ch, "build_live_deps", fake_deps)
    monkeypatch.setattr(ch, "build_app", lambda deps, checkpointer=None: deps)
    monkeypatch.setattr(ch, "MAX_CACHED_APPS", limit)
    return built


def _touch(runtime: ChatRuntime, uid: str) -> None:
    asyncio.run(runtime.get_app(uid))


# --------------------------------------------------------------------------
# 缓存上限
# --------------------------------------------------------------------------

def test_cache_evicts_the_oldest(monkeypatch):
    built = _patch_builders(monkeypatch, limit=2)
    runtime = ChatRuntime()

    for uid in ("1", "2", "3"):
        _touch(runtime, uid)

    assert list(runtime.apps) == ["2", "3"], "最久没来的那个应被淘汰"
    assert [d.uid for d in built] == ["1", "2", "3"]


def test_using_a_user_again_keeps_it_from_being_evicted(monkeypatch):
    _patch_builders(monkeypatch, limit=2)
    runtime = ChatRuntime()

    for uid in ("1", "2", "1", "3"):     # 1 刚来过，该淘汰 2
        _touch(runtime, uid)

    assert list(runtime.apps) == ["1", "3"]


def test_stop_clears_the_cache(monkeypatch):
    _patch_builders(monkeypatch, limit=10)
    runtime = ChatRuntime()

    for uid in ("1", "2"):
        _touch(runtime, uid)

    asyncio.run(runtime.stop())

    assert runtime.apps == {}
    assert runtime._deps == {}


# --------------------------------------------------------------------------
# 一个进程一个 router / domain 不再自己造服务
# --------------------------------------------------------------------------

def test_services_share_one_router():
    from boardgame_booking.services.host_service import HostService
    from boardgame_booking.services.knowledge_service import KnowledgeService

    assert HostService().db is HostService().db, "同一个 dsn 应该共用一个 router"
    assert KnowledgeService().db_router is HostService().db


def test_no_service_owns_a_router_so_none_defines_close():
    """服务不再拥有 router -> 谁都不该再定义 close()。"""
    with_close = []
    for path in sorted(SERVICES.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(isinstance(n, ast.FunctionDef) and n.name == "close" for n in ast.walk(tree)):
            with_close.append(path.name)
    assert with_close == [], f"服务里又出现了 close()：{with_close}"


def test_services_never_build_their_own_router():
    """服务只能用 shared_router()，不许再直接 DatabaseRouter(...)。"""
    offenders = [
        path.name
        for path in sorted(SERVICES.glob("*.py"))
        if re.search("= *DatabaseRouter[(]", path.read_text(encoding="utf-8"))
    ]
    assert offenders == [], f"这些服务又自己造 router 了：{offenders}"


def test_domain_never_constructs_a_service():
    """domain 只从 services.provider 取实例，不许自己 XxxService()。"""
    pattern = re.compile("(?:Host|Knowledge|GameCatalog|Booking|UserBehavior)Service *[(]")
    offenders = []
    for path in sorted(DOMAIN.rglob("*.py")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.lstrip()
            if stripped.startswith(("from ", "import ")):
                continue          # import 语句本身不算实例化
            if pattern.search(line) and "provider." not in line:
                offenders.append(f"{path.relative_to(ROOT)}:{lineno}")
    assert offenders == [], f"domain 里又出现服务实例化：{offenders}"


def test_building_deps_creates_no_new_engine(monkeypatch):
    """组装一次 deps 不该再建 engine（都是共享 router）。"""
    import boardgame_booking.db.base.session_manager as sm
    from langchain_core.runnables import RunnableLambda
    from boardgame_booking.graph.ports import build_live_deps

    created = []
    original = sm.create_engine
    monkeypatch.setattr(
        sm, "create_engine", lambda *a, **k: (created.append(1), original(*a, **k))[1]
    )

    build_live_deps(
        user_id="probe",
        knowledge=True, llm=RunnableLambda(lambda x: x),
    )

    assert created == [], f"build_live_deps 又新建了 {len(created)} 个 engine"
