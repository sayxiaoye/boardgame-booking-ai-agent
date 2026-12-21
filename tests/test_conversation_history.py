"""会话历史恢复：单活跃会话目录 + 界面消息 + 路由层校验/落库。

对应设计稿 `docs/conversation-history.md`；测试重点：
- 每用户强制单活跃会话（get-or-create、唯一约束竞态重读）；
- 目录/消息只在业务库事务里写，流式传输函数不碰目录；
- `/chat/stream` 与 `/chat` 共用校验：缺参 400，未知/已删/他人/格式非法 404；
- 只写完整或兜底轮次；`partial_error` / `cancelled` 不写；
- 清空先删业务库再删 checkpointer (thread 删除失败只 warning)。
"""

from __future__ import annotations

import asyncio
import os
import re
import uuid
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("SKIP_SYSTEM_INIT", "1")


def _register(client, username: str | None = None):
    username = username or "hist-" + uuid.uuid4().hex[:8]
    res = client.post(
        "/api/auth/register",
        json={"username": username, "password": "long-enough", "display_name": "历史用户"},
    )
    assert res.status_code == 200, res.text
    return client


def _create(client) -> str:
    res = client.post("/api/chat/conversations")
    assert res.status_code == 200, res.text
    cid = res.json()["conversation_id"]
    assert re.fullmatch(r"[0-9a-f]{32}", cid)
    return cid


def _fake_stream(chunks, outcome="complete"):
    async def fake_stream(message, user_id, runtime, conversation_id="default", on_outcome=None):
        for chunk in chunks:
            yield chunk
        if on_outcome:
            on_outcome(outcome)
    return fake_stream


# ---------------------------------------------------------------------------
# 服务 / 仓储
# ---------------------------------------------------------------------------


@pytest.fixture
def service(tmp_path):
    from boardgame_booking.db.db_router import DatabaseRouter
    from boardgame_booking.services.conversation_service import ConversationService

    router = DatabaseRouter(f"sqlite:///{(tmp_path / 'conversations.db').as_posix()}")
    svc = ConversationService(router=router)
    yield svc, router
    router.close()


def test_create_or_get_active_is_single_per_user_and_uuid_hex(service):
    svc, _ = service
    first = svc.create_or_get_active("u1")
    assert re.fullmatch(r"[0-9a-f]{32}", first["conversation_id"])
    assert svc.create_or_get_active("u1")["conversation_id"] == first["conversation_id"]
    other = svc.create_or_get_active("u2")
    assert other["conversation_id"] != first["conversation_id"]
    assert svc.get_active("u1")["conversation_id"] == first["conversation_id"]
    assert svc.get_owned("u2", first["conversation_id"]) is None


def test_create_or_get_active_rereads_on_unique_race(service, monkeypatch):
    """另一窗口抢先插入后，create 撞唯一约束 → 重读活跃行返回同一 id。"""
    svc, _ = service
    svc.conversation_repo.create("u-race", "a" * 32)
    real_get = svc.conversation_repo.get_active
    calls = {"n": 0}

    def racing_get(user_id):
        calls["n"] += 1
        if calls["n"] == 1:
            return None  # 第一次检查时另一事务还没提交
        return real_get(user_id)

    monkeypatch.setattr(svc.conversation_repo, "get_active", racing_get)
    row = svc.create_or_get_active("u-race")
    assert row["conversation_id"] == "a" * 32
    assert calls["n"] >= 2


def test_touch_append_messages_latest_and_delete_semantics(service):
    svc, router = service
    row = svc.create_or_get_active("u1")
    cid = row["conversation_id"]
    assert svc.touch("u1", cid) is True
    assert svc.touch("u1", "b" * 32) is False
    assert svc.touch("u2", cid) is False

    assert svc.append_turn("u1", "b" * 32, "x", "y") is False
    assert svc.append_turn("u1", cid, "你好", "[REPLY][助手]你好") is True
    msgs = svc.messages("u1", cid)
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[0]["content"] == "你好"
    assert msgs[1]["content"] == "[REPLY][助手]你好"
    assert svc.messages("u2", cid) is None
    assert svc.latest("u1")["conversation_id"] == cid
    assert svc.latest("u1")["messages"] == msgs
    assert svc.latest("u2") is None

    # 其它业务表不受 delete 影响
    from boardgame_booking.db.models import Booking, UserPreference

    with router.session_manager.session_scope() as session:
        session.add(UserPreference(user_id="u1", preference_type="game", preference_value="血染钟楼"))
        session.add(
            Booking(
                user_id="u1",
                game="血染钟楼",
                start_time=datetime(2026, 12, 1, 10, 0),
                end_time=datetime(2026, 12, 1, 11, 0),
                status="booked",
            )
        )
    assert svc.delete_conversation("u2", cid) is False
    assert svc.delete_conversation("u1", cid) is True
    assert svc.delete_conversation("u1", cid) is False
    assert svc.latest("u1") is None
    assert svc.messages("u1", cid) is None
    with router.session_manager.session_scope() as session:
        assert session.query(UserPreference).filter(UserPreference.user_id == "u1").count() == 1
        assert session.query(Booking).filter(Booking.user_id == "u1").count() == 1


def test_unique_user_constraint_at_repo_level(service):
    from sqlalchemy.exc import IntegrityError

    svc, _ = service
    svc.conversation_repo.create("u1", "a" * 32)
    with pytest.raises(IntegrityError):
        svc.conversation_repo.create("u1", "b" * 32)


# ---------------------------------------------------------------------------
# 鉴权 / 接口 / 校验
# ---------------------------------------------------------------------------


def test_conversation_and_chat_endpoints_require_login(app_client):
    assert app_client.get("/api/chat/conversations/latest").status_code == 401
    assert app_client.get("/api/chat/conversations/" + "a" * 32 + "/messages").status_code == 401
    assert app_client.post("/api/chat/conversations").status_code == 401
    assert app_client.post("/chat/stream", json={"message": "你好"}).status_code == 401
    assert app_client.post("/chat", json={"message": "你好"}).status_code == 401
    assert app_client.post("/chat/reset", params={"conversation_id": "a" * 32}).status_code == 401


def test_create_latest_messages_and_ownership(app_client):
    _register(app_client)
    cid = _create(app_client)
    assert _create(app_client) == cid, "get-or-create 必须返回同一活跃会话"

    latest = app_client.get("/api/chat/conversations/latest")
    assert latest.status_code == 200
    assert latest.json() == {"conversation_id": cid, "messages": []}

    msgs = app_client.get(f"/api/chat/conversations/{cid}/messages")
    assert msgs.status_code == 200
    assert msgs.json() == {"conversation_id": cid, "messages": []}

    assert app_client.get(f"/api/chat/conversations/{'a' * 32}/messages").status_code == 404
    assert app_client.get("/api/chat/conversations/not-a-conversation/messages").status_code == 404

    other = TestClient(app_client.app)
    _register(other)
    assert other.get(f"/api/chat/conversations/{cid}/messages").status_code == 404
    assert other.get("/api/chat/conversations/latest").json() == {
        "conversation_id": None, "messages": [],
    }
    other_cid = _create(other)
    assert other_cid != cid
    assert other.get("/api/chat/conversations/latest").json()["conversation_id"] == other_cid


def test_both_chat_endpoints_validate_conversation_and_never_default(app_client, monkeypatch):
    from boardgame_booking.web import routes

    called = []

    async def fake_stream(message, user_id, runtime, conversation_id="default", on_outcome=None):
        called.append(conversation_id)
        yield "ok"
        if on_outcome:
            on_outcome("complete")

    monkeypatch.setattr(routes, "ProcessUserInput_stream", fake_stream)
    _register(app_client)

    for path in ("/chat/stream", "/chat"):
        assert app_client.post(path, json={"message": "你好"}).status_code == 400
        assert app_client.post(path, json={"message": "你好", "conversation_id": "default"}).status_code == 404
        assert app_client.post(path, json={"message": "你好", "conversation_id": "a" * 32}).status_code == 404
        assert app_client.post(path, json={"message": "你好", "conversation_id": "conv-abc"}).status_code == 404

    assert called == []


def test_chat_stream_persists_complete_and_fallback_turns(app_client, monkeypatch):
    from boardgame_booking.web import routes

    _register(app_client)
    cid = _create(app_client)

    monkeypatch.setattr(
        routes,
        "ProcessUserInput_stream",
        _fake_stream(["[REPLY][助手]你好\n"], outcome="complete"),
    )
    res = app_client.post("/chat/stream", json={"message": "你好", "conversation_id": cid})
    assert res.status_code == 200
    assert "你好" in res.text

    monkeypatch.setattr(
        routes,
        "ProcessUserInput_stream",
        _fake_stream(["部分内容\n", "这轮超时了，请再试一次。\n"], outcome="fallback"),
    )
    res = app_client.post("/chat", json={"message": "再试一次", "conversation_id": cid})
    assert res.status_code == 200

    latest = app_client.get("/api/chat/conversations/latest").json()
    assert latest["conversation_id"] == cid
    msgs = latest["messages"]
    assert [(m["role"], m["content"]) for m in msgs] == [
        ("user", "你好"),
        ("assistant", "[REPLY][助手]你好\n"),
        ("user", "再试一次"),
        ("assistant", "部分内容\n这轮超时了，请再试一次。\n"),
    ]


def test_partial_error_and_cancelled_do_not_write_messages(app_client, monkeypatch):
    from boardgame_booking.web import routes

    _register(app_client)
    cid = _create(app_client)

    monkeypatch.setattr(
        routes,
        "ProcessUserInput_stream",
        _fake_stream(["半截回答\n"], outcome="partial_error"),
    )
    res = app_client.post("/chat/stream", json={"message": "会失败", "conversation_id": cid})
    assert res.status_code == 200
    assert app_client.get("/api/chat/conversations/latest").json()["messages"] == []

    monkeypatch.setattr(
        routes,
        "ProcessUserInput_stream",
        _fake_stream(["半截回答\n"], outcome="cancelled"),
    )
    res = app_client.post("/chat/stream", json={"message": "中断", "conversation_id": cid})
    assert res.status_code == 200
    assert app_client.get("/api/chat/conversations/latest").json()["messages"] == []


def test_message_write_failure_only_warns(app_client, monkeypatch, caplog):
    from boardgame_booking.services import provider
    from boardgame_booking.web import routes

    _register(app_client)
    cid = _create(app_client)
    svc = provider.conversation()

    def boom(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(svc, "append_turn", boom)
    monkeypatch.setattr(
        routes,
        "ProcessUserInput_stream",
        _fake_stream(["[REPLY][助手]你好\n"], outcome="complete"),
    )
    with caplog.at_level("WARNING"):
        res = app_client.post("/chat/stream", json={"message": "你好", "conversation_id": cid})
    assert res.status_code == 200
    assert "你好" in res.text
    assert app_client.get("/api/chat/conversations/latest").json()["messages"] == []
    assert any("写入会话消息失败" in record.message for record in caplog.records)


def test_reset_validation_and_success(app_client):
    class FakeRuntime:
        def __init__(self, fail=False):
            self.seen = []
            self.fail = fail

        async def reset_thread(self, user_id, conversation_id="default"):
            self.seen.append((user_id, conversation_id))
            if self.fail:
                raise RuntimeError("checkpoint delete failed")
            return True

    _register(app_client)
    cid = _create(app_client)
    runtime = FakeRuntime(fail=True)
    app_client.app.state.chat_runtime = runtime

    assert app_client.post("/chat/reset").status_code == 400
    assert app_client.post("/chat/reset", params={"conversation_id": "default"}).status_code == 404
    assert app_client.post("/chat/reset", params={"conversation_id": "a" * 32}).status_code == 404

    res = app_client.post("/chat/reset", params={"conversation_id": cid})
    assert res.status_code == 200
    assert res.json() == {"reset": True}
    assert runtime.seen == [("1", cid)]
    # checkpoint 删除抛错被吞掉，但业务库目录/消息已经先删并提交
    assert app_client.get("/api/chat/conversations/latest").json() == {
        "conversation_id": None, "messages": [],
    }
    assert app_client.get(f"/api/chat/conversations/{cid}/messages").status_code == 404
    assert app_client.post("/chat/reset", params={"conversation_id": cid}).status_code == 404

    other = TestClient(app_client.app)
    _register(other)
    other_cid = _create(other)
    # 用另一个已登录客户端访问 A 的 id（A 已重置，改成新建一个来验证跨用户 404）
    _register(app_client)
    cid_a = _create(app_client)
    assert other.post("/chat/reset", params={"conversation_id": cid_a}).status_code == 404
    assert other.post("/chat/reset", params={"conversation_id": other_cid}).status_code == 200


def test_direct_stream_callback_outcomes_need_no_conversation():
    """传输函数不查目录：直调时无目录也能跑，并回报本轮结果类型。"""
    from boardgame_booking.api import chat_handler_graph as ch

    class FakeApp:
        def __init__(self, mode):
            self.mode = mode

        async def astream(self, inputs, config, stream_mode=None):
            if self.mode == "complete":
                yield {"replies": ["[REPLY][助手]你好"]}
                return
            if self.mode == "partial_error":
                yield {"replies": ["[REPLY][助手]半截"]}
                raise RuntimeError("boom")
            if self.mode == "fallback":
                raise RuntimeError("boom")

    class FakeRuntime:
        def __init__(self, mode):
            self.mode = mode

        async def get_app(self, user_id):
            return FakeApp(self.mode)

    async def run(mode):
        pieces = []
        outcomes = []
        async for piece in ch.ProcessUserInput_stream(
            "你好",
            "u1",
            FakeRuntime(mode),
            conversation_id="a" * 32,
            on_outcome=outcomes.append,
        ):
            pieces.append(piece)
        return pieces, outcomes

    pieces, outcomes = asyncio.run(run("complete"))
    assert "你好" in "".join(pieces)
    assert outcomes == ["complete"]

    pieces, outcomes = asyncio.run(run("partial_error"))
    assert "半截" in "".join(pieces)
    assert outcomes == ["partial_error"]

    pieces, outcomes = asyncio.run(run("fallback"))
    assert "请再试一次" in "".join(pieces)
    assert outcomes == ["fallback"]


def test_direct_stream_timeout_reports_fallback(monkeypatch):
    from boardgame_booking.api import chat_handler_graph as ch

    class SlowApp:
        async def astream(self, inputs, config, stream_mode=None):
            await asyncio.sleep(1)
            yield {"replies": ["永远到不了"]}

    class FakeRuntime:
        async def get_app(self, user_id):
            return SlowApp()

    monkeypatch.setattr(ch, "TURN_TIMEOUT", 0.01)

    async def run():
        pieces = []
        outcomes = []
        async for piece in ch.ProcessUserInput_stream(
            "你好",
            "u1",
            FakeRuntime(),
            conversation_id="a" * 32,
            on_outcome=outcomes.append,
        ):
            pieces.append(piece)
        return pieces, outcomes

    pieces, outcomes = asyncio.run(run())
    assert outcomes == ["fallback"]
    assert "处理时间太长" in "".join(pieces)


def test_runtime_thread_lock_is_per_thread():
    from boardgame_booking.api.chat_handler_graph import ChatRuntime

    runtime = ChatRuntime()
    assert runtime.thread_lock("conv-1-a") is runtime.thread_lock("conv-1-a")
    assert runtime.thread_lock("conv-1-a") is not runtime.thread_lock("conv-1-b")
    before = runtime.thread_lock("conv-1-a")
    runtime.reset()
    assert runtime.thread_lock("conv-1-a") is not before

# ---------------------------------------------------------------------------
# 真实链路 / 并发 / 竞态 / 时间边界加固
# ---------------------------------------------------------------------------


def test_pending_resumes_after_get_latest_and_same_id_reply(app_client, monkeypatch):
    """真实图 + checkpointer：追问一轮 → 模拟新窗口 GET latest → 同一 id 回答，接上 pending。"""
    from boardgame_booking.api.chat_handler_graph import ChatRuntime
    from boardgame_booking.graph import build_app, memory_checkpointer
    from tests.scripted_chat import ScriptedChatModel
    from tests.test_graph import J, deps as graph_deps

    _register(app_client)
    cid = _create(app_client)
    llm = ScriptedChatModel(
        replies=[
            J(intent="slot", slots={}),                    # 帮我约一局 → 缺 game
            J(intent="slot", slots={"game": "卡卡颂"}),     # 卡卡颂 → 接上 pending
        ]
    )
    graph_app = build_app(graph_deps(llm), checkpointer=memory_checkpointer())

    async def fake_get_app(self, user_id):
        return graph_app

    monkeypatch.setattr(ChatRuntime, "get_app", fake_get_app)

    first = app_client.post(
        "/chat/stream", json={"message": "帮我约一局", "conversation_id": cid}
    )
    assert first.status_code == 200
    assert "哪款桌游" in first.text

    latest = app_client.get("/api/chat/conversations/latest").json()
    assert latest["conversation_id"] == cid
    assert [m["role"] for m in latest["messages"]] == ["user", "assistant"]

    # 新窗口拿到 latest 里的同一个 id 后继续回答上一轮的 pending
    second = app_client.post(
        "/chat/stream",
        json={"message": "卡卡颂", "conversation_id": latest["conversation_id"]},
    )
    assert second.status_code == 200
    assert "哪款桌游" not in second.text, "pending 已被消费，不应重新问游戏"

    latest2 = app_client.get("/api/chat/conversations/latest").json()
    assert [m["role"] for m in latest2["messages"]] == [
        "user", "assistant", "user", "assistant",
    ]
    assert latest2["messages"][2]["content"] == "卡卡颂"


def test_same_conversation_requests_are_serialized_and_both_messages_saved(
    app_client, monkeypatch
):
    """同一 conversation_id 两个并发请求真的排队：不交错、不覆盖，两轮消息都落库。"""
    from starlette.requests import Request

    from boardgame_booking.api.chat_handler_graph import ChatRuntime
    from boardgame_booking.services import auth_service
    from boardgame_booking.web import routes

    username = "serial-" + uuid.uuid4().hex[:8]
    _register(app_client, username)
    cid = _create(app_client)
    user = auth_service.shared_router().users.get_by_username(username)
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/chat/stream",
            "headers": [],
            "session": {"user_id": str(user["id"])},
            "app": app_client.app,
        }
    )
    events = []

    class SlowApp:
        async def astream(self, inputs, config, stream_mode=None):
            text = inputs["user_input"]
            events.append(("start", text))
            await asyncio.sleep(0.05)
            events.append(("end", text))
            yield {"replies": [f"[REPLY][助手]{text}"]}

    async def fake_get_app(self, user_id):
        return SlowApp()

    monkeypatch.setattr(ChatRuntime, "get_app", fake_get_app)

    async def one(text):
        response = await routes._chat_stream_response(
            routes.ChatRequest(message=text, conversation_id=cid), request
        )
        chunks = []
        async for chunk in response.body_iterator:
            chunks.append(chunk)
        return "".join(chunks)

    async def main():
        return await asyncio.gather(one("第一轮"), one("第二轮"))

    r1, r2 = asyncio.run(main())
    assert "第一轮" in r1 and "第二轮" in r2

    # 事件必须成对：start → end → start → end，绝不交错
    kinds = [kind for kind, _ in events]
    assert kinds == ["start", "end", "start", "end"], events
    order = [text for kind, text in events if kind == "start"]

    messages = app_client.get(
        f"/api/chat/conversations/{cid}/messages"
    ).json()["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]
    assert [m["content"] for m in messages if m["role"] == "user"] == order


def test_reset_shares_thread_lock_and_waits_for_inflight_stream(app_client, monkeypatch):
    """进行中的流式持有 thread 锁：reset 等它完成（含落库）后再删业务/checkpoint。"""
    from starlette.requests import Request

    from boardgame_booking.api.chat_handler_graph import ChatRuntime
    from boardgame_booking.services import auth_service, provider
    from boardgame_booking.web import routes

    username = "reset-wait-" + uuid.uuid4().hex[:8]
    _register(app_client, username)
    cid = _create(app_client)
    user = auth_service.shared_router().users.get_by_username(username)
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/chat/stream",
            "headers": [],
            "session": {"user_id": str(user["id"])},
            "app": app_client.app,
        }
    )
    runtime = app_client.app.state.chat_runtime
    events = []
    service = provider.conversation()
    real_append = service.append_turn
    real_delete = service.delete_conversation

    def append_wrapper(*args, **kwargs):
        events.append("append")
        return real_append(*args, **kwargs)

    def delete_wrapper(*args, **kwargs):
        events.append("delete")
        return real_delete(*args, **kwargs)

    async def fake_reset(user_id, conversation_id="default"):
        events.append("reset")
        return True

    monkeypatch.setattr(service, "append_turn", append_wrapper)
    monkeypatch.setattr(service, "delete_conversation", delete_wrapper)
    monkeypatch.setattr(runtime, "reset_thread", fake_reset)

    class SlowApp:
        async def astream(self, inputs, config, stream_mode=None):
            events.append("chat_start")
            await asyncio.sleep(0.05)
            events.append("chat_end")
            yield {"replies": ["[REPLY][助手]完成"]}

    async def fake_get_app(self, user_id):
        return SlowApp()

    monkeypatch.setattr(ChatRuntime, "get_app", fake_get_app)

    async def consume_chat():
        response = await routes._chat_stream_response(
            routes.ChatRequest(message="进行中", conversation_id=cid), request
        )
        async for _ in response.body_iterator:
            pass

    async def do_reset():
        while "chat_start" not in events:
            await asyncio.sleep(0.005)
        return await routes.chat_reset_endpoint(request, conversation_id=cid)

    async def main():
        return await asyncio.gather(consume_chat(), do_reset())

    asyncio.run(main())
    assert events == ["chat_start", "chat_end", "append", "delete", "reset"], events
    assert app_client.get("/api/chat/conversations/latest").json() == {
        "conversation_id": None,
        "messages": [],
    }


def test_reset_first_makes_waiting_stream_get_404_without_running_graph(
    app_client, monkeypatch
):
    """reset 先拿锁并删除后，等待中的流式请求拿到锁重新校验目录 → 404，不重建 checkpoint。"""
    from fastapi import HTTPException
    from starlette.requests import Request

    from boardgame_booking.api.chat_handler_graph import ChatRuntime
    from boardgame_booking.services import auth_service
    from boardgame_booking.web import routes

    username = "reset-first-" + uuid.uuid4().hex[:8]
    _register(app_client, username)
    cid = _create(app_client)
    user = auth_service.shared_router().users.get_by_username(username)
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/chat/stream",
            "headers": [],
            "session": {"user_id": str(user["id"])},
            "app": app_client.app,
        }
    )
    runtime = app_client.app.state.chat_runtime
    reset_entered = asyncio.Event()
    release_reset = asyncio.Event()
    events = []

    async def fake_reset(user_id, conversation_id="default"):
        events.append("reset_in_progress")
        reset_entered.set()
        await release_reset.wait()
        events.append("reset_done")
        return True

    monkeypatch.setattr(runtime, "reset_thread", fake_reset)

    class FakeApp:
        async def astream(self, inputs, config, stream_mode=None):
            events.append("graph_ran")
            yield {"replies": ["[REPLY][助手]不该跑到这里"]}

    async def fake_get_app(self, user_id):
        return FakeApp()

    monkeypatch.setattr(ChatRuntime, "get_app", fake_get_app)

    async def run():
        async def _try_stream():
            try:
                response = await routes._chat_stream_response(
                    routes.ChatRequest(message="排队中", conversation_id=cid), request
                )
                async for _ in response.body_iterator:
                    pass
                outcome["ok"] = True
            except HTTPException as exc:
                outcome["status"] = exc.status_code

        reset_task = asyncio.create_task(
            routes.chat_reset_endpoint(request, conversation_id=cid)
        )
        await reset_entered.wait()
        outcome = {}
        chat_task = asyncio.create_task(_try_stream())

        await asyncio.sleep(0.01)
        assert not chat_task.done(), "流式请求应等待 reset 持有的锁"
        release_reset.set()
        reset_result = await reset_task
        await chat_task
        return reset_result, outcome

    reset_result, outcome = asyncio.run(run())
    assert reset_result == {"reset": True}
    assert outcome == {"status": 404}
    assert "graph_ran" not in events


def test_latest_messages_do_not_drop_old_history(service):
    """消息表不按草稿 24h 时效裁剪：旧会话的历史气泡照常返回。"""
    svc, _ = service
    row = svc.create_or_get_active("u-old")
    cid = row["conversation_id"]
    old = datetime(2025, 1, 1, 8, 0)
    assert svc.conversation_repo.append_turn("u-old", cid, "旧问题", "旧回答", now=old) is True
    latest = svc.latest("u-old")
    assert latest["conversation_id"] == cid
    assert [(m["role"], m["content"]) for m in latest["messages"]] == [
        ("user", "旧问题"),
        ("assistant", "旧回答"),
    ]
