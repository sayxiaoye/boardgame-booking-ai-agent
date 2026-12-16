"""lifespan 与 ChatRuntime 的行为。

这些只在进程启停时发生，靠单次请求测不出来，所以单独锁住：
顺序、异常也要清理、运行时对象挂在 app.state 上、连接必须释放。
"""

from __future__ import annotations

import asyncio

import pytest


def _patch_phases(monkeypatch, calls, *, startup_error=None):
    from boardgame_booking import main as app_module

    async def fake_initialize(application):
        calls.append("startup")
        if startup_error is not None:
            raise startup_error

    async def fake_shutdown(application):
        calls.append("shutdown")

    monkeypatch.setattr(app_module, "initialize_system", fake_initialize)
    monkeypatch.setattr(app_module, "shutdown_system", fake_shutdown)
    return app_module


def test_lifespan_runs_startup_then_shutdown(monkeypatch):
    calls = []
    app_module = _patch_phases(monkeypatch, calls)

    async def case():
        async with app_module.lifespan(app_module.app):
            calls.append("serving")
            # 运行时必须在"开始服务"之前就已经挂在 app.state 上
            assert app_module.app.state.chat_runtime is not None

    asyncio.run(case())
    assert calls == ["startup", "serving", "shutdown"]


def test_lifespan_cleans_up_when_body_raises(monkeypatch):
    """应用运行期间抛异常，也必须走到清理。"""
    calls = []
    app_module = _patch_phases(monkeypatch, calls)

    async def case():
        async with app_module.lifespan(app_module.app):
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        asyncio.run(case())
    assert calls == ["startup", "shutdown"]


def test_startup_failure_aborts_before_serving(monkeypatch):
    """初始化失败就该起不来，而不是"起来了但处处报错"。"""
    calls = []
    app_module = _patch_phases(monkeypatch, calls, startup_error=RuntimeError("db down"))

    async def case():
        async with app_module.lifespan(app_module.app):
            calls.append("serving")

    with pytest.raises(RuntimeError):
        asyncio.run(case())
    assert calls == ["startup"]
    assert "serving" not in calls


def test_app_is_wired_with_lifespan_not_on_event():
    """回归：不要再退回已废弃的 on_event。"""
    from boardgame_booking import main as app_module

    assert app_module.app.router.on_startup == []
    assert app_module.app.router.on_shutdown == []
    assert app_module.app.router.lifespan_context is not None


def test_runtime_starts_and_releases_checkpointer(monkeypatch):
    """预热建立的连接，关闭时必须释放（否则进程退不掉）。"""
    import boardgame_booking.api.chat_handler_graph as chat
    from boardgame_booking.graph import memory_checkpointer

    async def fake_open(*args, **kwargs):
        return memory_checkpointer()

    monkeypatch.setattr(chat, "open_sqlite_checkpointer", fake_open)

    async def case():
        runtime = chat.ChatRuntime()
        await runtime.start()
        assert runtime.checkpointer is not None

        await runtime.stop()
        assert runtime.checkpointer is None
        assert runtime.apps == {}

    asyncio.run(case())


def test_runtime_is_per_instance_not_module_global():
    """两个运行时互不影响 —— 这是从模块级全局换过来的核心收益。"""
    import boardgame_booking.api.chat_handler_graph as chat

    first, second = chat.ChatRuntime(), chat.ChatRuntime()
    first.apps["u1"] = object()

    assert "u1" in first.apps
    assert second.apps == {}

    first.reset()
    assert first.apps == {}
