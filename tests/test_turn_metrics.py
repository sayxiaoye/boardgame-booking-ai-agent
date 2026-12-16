"""每轮耗时 / LLM 调用次数的接线：contextvar + LangChain callback。

只测「怎么数、怎么传」，不调真模型、不碰网络。
"""

from __future__ import annotations

import asyncio
import sqlite3
from typing import TypedDict

from langchain_core.messages import HumanMessage
from langgraph.graph import END, START, StateGraph

from boardgame_booking.graph import turn_metrics
from boardgame_booking.graph.turn_metrics import LlmCallCounter, current, track_turn
from tests.scripted_chat import ScriptedChatModel


def test_current_is_none_outside_track_turn():
    assert current() == (None, None)


def test_counter_counts_chat_model_starts_and_track_resets_after_exit():
    with track_turn() as metrics:
        counter = LlmCallCounter(metrics)
        counter.on_chat_model_start(None, [])
        counter.on_chat_model_start(None, [])
        elapsed_ms, calls = current()
        assert calls == 2
        assert isinstance(elapsed_ms, int) and elapsed_ms >= 0
    assert current() == (None, None)


def test_callbacks_in_astream_config_count_llm_calls_inside_nodes():
    """关键接线：callbacks 挂在 astream 的 config 上，节点内部的 llm.ainvoke 也要被数到。"""

    class S(TypedDict):
        msg: str

    async def case():
        llm = ScriptedChatModel(script={"*": "ok"})

        async def node(state):
            await llm.ainvoke([HumanMessage(content="hi")])
            return {"msg": "done"}

        graph = StateGraph(S)
        graph.add_node("node", node)
        graph.add_edge(START, "node")
        graph.add_edge("node", END)
        app = graph.compile()

        with track_turn() as metrics:
            await app.ainvoke({"msg": "start"}, {"callbacks": [LlmCallCounter(metrics)]})
            assert metrics["llm_calls"] == 1

    asyncio.run(case())


def test_end_turn_forwards_metrics_into_diagnostics(monkeypatch):
    from boardgame_booking.graph.nodes import finish

    captured = {}
    monkeypatch.setattr(finish.diagnostics, "record", lambda **kw: captured.update(kw))

    with track_turn() as metrics:
        metrics["llm_calls"] = 3
        finish._record_diagnostics({"user_input": "x"}, "好的")
    assert captured["llm_calls"] == 3
    assert isinstance(captured["elapsed_ms"], int) and captured["elapsed_ms"] >= 0

    finish._record_diagnostics({"user_input": "x"}, "好的")
    assert captured["elapsed_ms"] is None and captured["llm_calls"] is None


def test_chat_stream_writes_elapsed_and_llm_calls_to_diagnostics(monkeypatch, tmp_path):
    """端到端：ProcessUserInput_stream → 图 → end_turn → turn_diagnostics 两个新列有数。"""
    from boardgame_booking.api import chat_handler_graph as ch
    from boardgame_booking.graph import build_app, diagnostics
    from tests.test_graph import J, FakeDB, deps

    db = tmp_path / "diag.db"
    monkeypatch.setattr(diagnostics, "DB_PATH", str(db))

    async def case():
        llm = ScriptedChatModel(script={"*": J(intent="question", source="db")})
        app = build_app(deps(llm, db=FakeDB()))

        runtime = ch.ChatRuntime()
        runtime.apps["u1"] = app

        return [p async for p in ch.ProcessUserInput_stream("你好", "u1", runtime)]

    pieces = asyncio.run(case())
    assert pieces

    conn = sqlite3.connect(db)
    rows = conn.execute("select elapsed_ms, llm_calls from turn_diagnostics").fetchall()
    conn.close()
    assert len(rows) == 1
    elapsed_ms, llm_calls = rows[0]
    assert isinstance(elapsed_ms, int) and elapsed_ms >= 0
    assert isinstance(llm_calls, int) and llm_calls >= 1
    assert turn_metrics.current() == (None, None)
