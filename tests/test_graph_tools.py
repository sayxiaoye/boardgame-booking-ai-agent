"""公共工具层测试：只读/澄清工具本身可复用，执行中间件与具体业务解耦。"""

from __future__ import annotations

import asyncio
import json

from langchain_core.tools import StructuredTool

from boardgame_booking.graph.pending import CLARIFY_FALLBACK_TEXT
from boardgame_booking.graph.tools import (
    CLARIFY_TOOL_NAME,
    ToolExecutionMiddleware,
    build_clarify_tool,
)


def _echo_tool(sink: list):
    async def echo(text: str = "") -> str:
        sink.append(text)
        return json.dumps({"ok": True, "text": text}, ensure_ascii=False)

    return StructuredTool.from_function(coroutine=echo, name="echo", description="回显文本")


def test_middleware_executes_tool_and_records_trace():
    sink = []
    middleware = ToolExecutionMiddleware([_echo_tool(sink)])
    outcome = asyncio.run(
        middleware.execute(
            [{"name": "echo", "args": {"text": "hi"}, "id": "call-1"}],
            messages=[],
        )
    )

    assert sink == ["hi"]
    assert outcome.trace == [{"tool": "echo", "args": {"text": "hi"}, "ok": True}]
    assert outcome.pending_ask is None
    assert outcome.final == ""
    assert len(outcome.messages) == 1
    assert outcome.messages[0].tool_call_id == "call-1"
    assert "hi" in str(outcome.messages[0].content)


def test_middleware_rejects_unknown_tool_without_invoking_it():
    sink = []
    middleware = ToolExecutionMiddleware([_echo_tool(sink)])
    outcome = asyncio.run(
        middleware.execute(
            [{"name": "commit_write", "args": {"game": "卡卡颂"}, "id": "call-write"}],
            messages=[],
        )
    )

    assert sink == []
    assert outcome.trace[0]["ok"] is False
    assert "不允许或未知的工具" in str(outcome.messages[0].content)


def test_middleware_parses_ask_payload_and_stops_remaining_calls():
    sink = []
    tools = [build_clarify_tool(), _echo_tool(sink)]
    middleware = ToolExecutionMiddleware(tools)
    outcome = asyncio.run(
        middleware.execute(
            [
                {
                    "name": CLARIFY_TOOL_NAME,
                    "args": {
                        "question": "你想问哪款游戏的玩法？",
                        "missing": "game",
                        "options": ["血染钟楼", "晴日岛"],
                    },
                    "id": "call-ask",
                },
                {"name": "echo", "args": {"text": "不应执行"}, "id": "call-echo"},
            ],
            messages=[],
        )
    )

    assert outcome.pending_ask == {
        "slot": "game",
        "text": "你想问哪款游戏的玩法？",
        "clarify_round": 1,
        "options": ["血染钟楼", "晴日岛"],
    }
    assert sink == [], "澄清后本轮应立即结束，不再执行后续工具"
    assert len(outcome.trace) == 1
    assert len(outcome.messages) == 1
    assert outcome.final == ""


def test_middleware_returns_fallback_after_clarify_round_limit():
    middleware = ToolExecutionMiddleware([build_clarify_tool()])
    outcome = asyncio.run(
        middleware.execute(
            [{
                "name": CLARIFY_TOOL_NAME,
                "args": {"question": "你想问哪款游戏的玩法？", "missing": "game"},
                "id": "call-ask-3",
            }],
            messages=[],
            clarify_round=2,
        )
    )

    assert outcome.pending_ask is None
    assert outcome.final == CLARIFY_FALLBACK_TEXT
    assert len(outcome.trace) == 1
