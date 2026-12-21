"""`conversation_id` 的端到端管道：前端 → 路由 → thread_id → state。

来由（待办 2026/12/12_13:38:36）：state 里那个字段叫 `session_id`，
值却是 `user-<id>` —— 名字说"会话"，装的是"用户"。
真正区分对话的 `conversation_id` 只在函数签名里有，路由没传、前端没发，
于是**每个用户只有一条 thread** `conv-<id>-default`，多开窗口必然串味。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("SKIP_SYSTEM_INIT", "1")
from boardgame_booking.config.paths import PACKAGE_DIR


@pytest.fixture
def logged_in(app_client):
    app_client.post(
        "/api/auth/register",
        json={"username": "conv-" + os.urandom(4).hex(), "password": "long-enough", "display_name": "小林"},
    )
    return app_client


def _create_conversation(client) -> str:
    res = client.post("/api/chat/conversations")
    assert res.status_code == 200
    return res.json()["conversation_id"]


def test_chat_stream_forwards_conversation_id(logged_in, monkeypatch):
    from boardgame_booking.web import routes

    seen = {}

    async def fake_stream(message, user_id, runtime, conversation_id="default", on_outcome=None):
        seen["conversation_id"] = conversation_id
        seen["user_id"] = user_id
        yield "ok"
        if on_outcome:
            on_outcome("complete")

    monkeypatch.setattr(routes, "ProcessUserInput_stream", fake_stream)
    conversation_id = _create_conversation(logged_in)
    res = logged_in.post(
        "/chat/stream",
        json={"message": "你好", "conversation_id": conversation_id},
    )
    assert res.status_code == 200
    assert seen["conversation_id"] == conversation_id


def test_chat_stream_requires_an_existing_conversation_id(logged_in, monkeypatch):
    from boardgame_booking.web import routes

    called = []

    async def fake_stream(message, user_id, runtime, conversation_id="default", on_outcome=None):
        called.append(conversation_id)
        yield "ok"

    monkeypatch.setattr(routes, "ProcessUserInput_stream", fake_stream)
    missing = logged_in.post("/chat/stream", json={"message": "你好"})
    assert missing.status_code == 400
    unknown = logged_in.post(
        "/chat/stream",
        json={"message": "你好", "conversation_id": "a" * 32},
    )
    assert unknown.status_code == 404
    legacy = logged_in.post(
        "/chat/stream",
        json={"message": "你好", "conversation_id": "conv-abc"},
    )
    assert legacy.status_code == 404
    assert called == []


def test_reset_only_clears_the_conversation_it_is_given(logged_in):
    class FakeRuntime:
        def __init__(self):
            self.seen = []

        async def reset_thread(self, user_id, conversation_id="default"):
            self.seen.append(conversation_id)
            return True

    runtime = FakeRuntime()
    logged_in.app.state.chat_runtime = runtime
    conversation_id = _create_conversation(logged_in)

    res = logged_in.post("/chat/reset", params={"conversation_id": conversation_id})
    assert res.status_code == 200
    assert runtime.seen == [conversation_id], "重置必须只清当前这条会话"


def test_two_conversations_get_two_threads():
    """同一用户、不同 conversation_id → 不同 thread_id（不会互相串 pending/draft）。"""
    from boardgame_booking.graph.graph import conv_thread_id

    a = conv_thread_id("7", "conv-a")
    b = conv_thread_id("7", "conv-b")
    assert a == "conv-7-conv-a"
    assert a != b


def test_state_no_longer_has_a_field_called_session_id():
    """字段名必须和语义一致：`user_key` 是用户，`conversation_id` 是会话。"""
    source = (PACKAGE_DIR / "graph" / "state.py").read_text(encoding="utf-8")
    assert "session_id" not in source
    assert "user_key" in source and "conversation_id" in source


def test_nobody_reads_a_session_id_key_from_state():
    """守卫：state 里的 `"session_id"` 已清零（域层的**列名**不含引号，不受影响）。"""
    offenders = []
    for path in (PACKAGE_DIR / "graph").rglob("*.py"):
        if "__pycache__" in str(path):
            continue
        if '"session_id"' in path.read_text(encoding="utf-8"):
            offenders.append(str(path))
    assert offenders == [], f"还在读 state 的 session_id：{offenders}"
