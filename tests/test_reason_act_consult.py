"""consult 只读 ReAct 子图测试：7 工具、原始检索证据、pending、只读边界、步数上限与上下文隔离。"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from boardgame_booking.config import reason_act_consult
from boardgame_booking.config.reason_act_consult import ReasonActBudgets
from boardgame_booking.config.store import CITY
from boardgame_booking.domain.factual.responder import FactualResponder
from boardgame_booking.graph import Deps
from boardgame_booking.graph.clock import now_iso
from boardgame_booking.graph.nodes.consult import FAIL, make_consult_nodes
from boardgame_booking.graph.nodes.entry import make_entry_nodes
from boardgame_booking.graph.pending import CLARIFY_FALLBACK_TEXT, new_pending
from boardgame_booking.graph.subgraphs.consult_reason_act import (
    ALLOWED_TOOL_NAMES,
    CLARIFY_TOOL_NAME,
    READ_ONLY_TOOL_NAMES,
    build_reason_act_consult_tools,
    reason_act_kb_diag,
    run_reason_act_consult,
)
from boardgame_booking.graph.subgraphs.consult_reason_act.prompts import system_prompt
from boardgame_booking.services.knowledge_service import KnowledgeUnavailable


class FakeToolChatModel:
    """最小可脚本化的 bind_tools 模型：按顺序返回 AIMessage。"""

    def __init__(self, responses):
        self.responses = list(responses)
        self.bound_tools = []
        self.calls = []

    def bind_tools(self, tools):
        self.bound_tools = [t.name for t in tools]
        return self

    async def ainvoke(self, messages):
        self.calls.append(list(messages))
        if not self.responses:
            return AIMessage(content="没有更多脚本响应")
        return self.responses.pop(0)


class FakeRetriever:
    def __init__(self, kb):
        self.kb = kb

    async def search_knowledge_with_meta(self, query, top_k=3):
        self.kb.calls.append(query)
        plan = getattr(self.kb, "search_plan", None)
        if plan:
            step = plan.pop(0)
            error = step.get("error")
            docs = list(step.get("docs") or [])
        else:
            error = self.kb.error
            docs = list(self.kb.docs)
        if error is not None:
            raise error
        meta = {
            "top_score": docs[0]["score"] if docs else None,
            "best_score": docs[0]["score"] if docs else None,
            "cut": 0.55,
            "gate": "score",
            "kept": len(docs),
        }
        return docs, meta


class FakeKb:
    def __init__(self, answer="场地费 50 元 / 小时。", docs=None, error=None, search_plan=None):
        self.answer = answer
        self.error = error
        self.search_plan = list(search_plan) if search_plan is not None else None
        self.docs = (
            list(docs)
            if docs is not None
            else [
                {
                    "id": 2,
                    "category": "收费",
                    "score": 0.82,
                    "content": "收费分为开桌和主持两部分，场地费 50 元/小时。",
                }
            ]
        )
        self.calls = []          # 只读检索工具收到的 query
        self.legacy_calls = []   # 旧 process_consultation 路径收到的 query
        self.recorded = []       # record_consultation 行为记录
        self.last_meta = {}
        self.knowledge_retriever = FakeRetriever(self)

    async def process_consultation(self, text, session_id="default"):
        self.legacy_calls.append(text)
        self.last_meta = {"top_score": 0.82, "best_score": 0.82}
        return self.answer

    async def record_consultation(self, user_input, knowledge_docs, conversation_id="default"):
        self.recorded.append((user_input, len(knowledge_docs), conversation_id))


class FakeWeather:
    def __init__(self, text="晴，20度"):
        self.text = text
        self.calls = []
        self.last_status = "ok" if text else "out_of_range"

    async def fetch(self, city, when=""):
        self.calls.append((city, when))
        return self.text


_GAME_DEFAULTS = {
    "血染钟楼": {
        "min_players": 5, "max_players": 12, "duration_min": 90,
        "needs_host": True, "allowed_host_types": ["pro_host"],
    },
    "晴日岛": {
        "min_players": 2, "max_players": 4, "duration_min": 60,
        "needs_host": False, "allowed_host_types": ["self_play", "staff_guide", "pro_host"],
    },
}


class FakeCatalog:
    def __init__(self, names=None, games=None):
        if games is not None:
            self.games = [dict(game) for game in games]
        else:
            self.games = [
                {"id": index + 1, "name": name, **_GAME_DEFAULTS.get(name, {})}
                for index, name in enumerate(names or [])
            ]

    def find_games(self, text):
        return [game for game in self.games if game["name"] in str(text)]

    def list_games(self):
        return list(self.games)

    def resolve_game(self, text):
        if not str(text or "").strip():
            return None
        matches = self.find_games(text)
        if len(matches) == 1:
            return matches[0]
        for game in self.games:
            if game["name"] in str(text):
                return game
        return None


HOST = {
    "id": 1,
    "name": "陈屿",
    "gender": "男",
    "host_types": ["pro_host"],
    "specialty": "策略与阵营游戏",
}


def _fixed_time(text, now):
    if "2点" in str(text):
        return datetime(2026, 12, 24, 14, 0)
    if "3点" in str(text):
        return datetime(2026, 12, 24, 15, 0)
    return None


def _responder(hosts=None, schedules=None, parse_time=_fixed_time):
    return FactualResponder(
        hosts=list(hosts) if hosts is not None else [dict(HOST)],
        schedules_of=lambda host_id, moment: list(schedules or []),
        parse_time=parse_time,
        now=lambda: datetime(2026, 12, 24, 10, 0),
    )


def _state(fragment="场地费多少？", **extra):
    item = {
        "intent": "question",
        "source_pref": "kb",
        "fragment": fragment,
        "understood": fragment,
        "slots": {},
    }
    state = {
        "items": [item],
        "cursor": 0,
        "draft": {},
        "pending": {},
        "conversation_id": "c-reason-act",
        "user_id": "u-reason-act",
    }
    state.update(extra)
    return state


def _deps(llm, *, factual=None, consultant=None, weather=None, database=None, catalog=None):
    return Deps(
        llm=llm,
        factual=factual,
        consultant=consultant,
        catalog=catalog,
        weather=weather,
        database=database,
        message_builder=None,
        host_finder=None,
    )


_TEST_BUDGET_ENV = {
    "CONSULT_REASON_ACT_MAX_TOOL_ROUNDS": "3",
    "CONSULT_REASON_ACT_MAX_MODEL_CALLS": "4",
    "CONSULT_REASON_ACT_MAX_TOOL_CALLS_PER_ROUND": "4",
    "CONSULT_REASON_ACT_MAX_CLARIFY_ROUNDS": "2",
}


def _set_budget_env(monkeypatch, **overrides):
    values = {**_TEST_BUDGET_ENV, **{k: str(v) for k, v in overrides.items()}}
    for name, value in values.items():
        monkeypatch.setenv(name, value)


def _call(monkeypatch, deps, state):
    for name, value in _TEST_BUDGET_ENV.items():
        if name not in os.environ:
            monkeypatch.setenv(name, value)
    nodes = make_consult_nodes(deps)
    return asyncio.run(nodes["consult"](state))


def _tools_by_name(deps, **kwargs):
    return {tool.name: tool for tool in build_reason_act_consult_tools(deps, **kwargs)}


def test_reason_act_budgets_require_env(monkeypatch):
    for name in (*_TEST_BUDGET_ENV, "CONSULT_REASON_ACT_MAX_STEPS"):
        monkeypatch.delenv(name, raising=False)
    assert not hasattr(reason_act_consult, "enabled")

    # 没有代码默认值：缺任何一项都直接报错
    with pytest.raises(ValueError):
        reason_act_consult.load_budgets()

    monkeypatch.setenv("CONSULT_REASON_ACT_MAX_TOOL_ROUNDS", "2")
    with pytest.raises(ValueError):
        reason_act_consult.load_budgets()

    _set_budget_env(
        monkeypatch,
        CONSULT_REASON_ACT_MAX_TOOL_ROUNDS="2",
        CONSULT_REASON_ACT_MAX_MODEL_CALLS="5",
        CONSULT_REASON_ACT_MAX_TOOL_CALLS_PER_ROUND="3",
        CONSULT_REASON_ACT_MAX_CLARIFY_ROUNDS="1",
    )
    assert reason_act_consult.load_budgets() == ReasonActBudgets(
        max_tool_rounds=2,
        max_model_calls=5,
        max_tool_calls_per_round=3,
        max_clarify_rounds=1,
    )

    # 旧变量名不兼容，且缺新变量时必须报错
    monkeypatch.delenv("CONSULT_REASON_ACT_MAX_TOOL_ROUNDS", raising=False)
    monkeypatch.setenv("CONSULT_REASON_ACT_MAX_STEPS", "1")
    with pytest.raises(ValueError):
        reason_act_consult.load_budgets()

    _set_budget_env(monkeypatch)
    monkeypatch.setenv("CONSULT_REASON_ACT_MAX_MODEL_CALLS", "bad")
    with pytest.raises(ValueError):
        reason_act_consult.load_budgets()
    monkeypatch.setenv("CONSULT_REASON_ACT_MAX_MODEL_CALLS", "0")
    with pytest.raises(ValueError):
        reason_act_consult.load_budgets()


def test_tools_are_eight_readonly_plus_clarify_and_no_old_lookup_store_facts():
    tools = _tools_by_name(_deps(None, consultant=FakeKb(), factual=_responder()))
    assert set(tools) == set(ALLOWED_TOOL_NAMES)
    assert set(READ_ONLY_TOOL_NAMES).issubset(tools)
    assert CLARIFY_TOOL_NAME in tools
    assert "lookup_store_facts" not in tools
    assert len(tools) == 9


def test_search_knowledge_returns_raw_evidence_without_generating():
    kb = FakeKb(answer="不应该被调用")
    tools = _tools_by_name(_deps(None, consultant=kb))
    result = asyncio.run(tools["search_knowledge"].ainvoke({"query": "场地费"}))

    payload = json.loads(result)
    assert payload["ok"] is True
    assert payload["docs"][0]["content"].startswith("收费分为开桌")
    assert payload["docs"][0]["score"] == 0.82
    assert payload["meta"]["kept"] == 1
    assert payload["meta"]["top_score"] == 0.82
    assert payload["meta"]["best_score"] == 0.82
    assert kb.calls == ["场地费"]
    assert kb.legacy_calls == [], "原始证据工具不能再调用一次生成模型"
    assert len(kb.recorded) == 1
    assert payload["status"] == "ok"


def test_search_knowledge_distinguishes_empty_unavailable_and_error():
    empty = FakeKb(docs=[])
    empty_payload = json.loads(asyncio.run(
        _tools_by_name(_deps(None, consultant=empty))["search_knowledge"].ainvoke({"query": "场地费"})
    ))
    assert empty_payload["ok"] is True
    assert empty_payload["status"] == "empty"
    assert empty_payload["docs"] == []
    assert "暂时没有检索到相关资料" in empty_payload["text"]
    assert empty_payload["meta"]["top_score"] is None
    assert empty.recorded == [("场地费", 0, "default")]

    unavailable = FakeKb(error=KnowledgeUnavailable("faiss 崩了"))
    unavailable_payload = json.loads(asyncio.run(
        _tools_by_name(_deps(None, consultant=unavailable))["search_knowledge"].ainvoke({"query": "场地费"})
    ))
    assert unavailable_payload["ok"] is False
    assert unavailable_payload["status"] == "unavailable"
    assert unavailable_payload["error"] == "knowledge_unavailable"
    assert "暂时不可用" in unavailable_payload["text"]
    assert unavailable_payload["meta"] == {}
    assert unavailable.recorded == [("场地费", 0, "default")]
    assert unavailable_payload != empty_payload

    failed = FakeKb(error=RuntimeError("unexpected boom"))
    failed_payload = json.loads(asyncio.run(
        _tools_by_name(_deps(None, consultant=failed))["search_knowledge"].ainvoke({"query": "场地费"})
    ))
    assert failed_payload["ok"] is False
    assert failed_payload["status"] == "error"
    assert failed_payload["error"] == "knowledge_query_failed"
    assert "查询失败" in failed_payload["text"]
    assert failed_payload["meta"] == {}
    assert failed.recorded == [("场地费", 0, "default")]
    assert failed_payload != empty_payload


def test_system_prompt_keeps_knowledge_policy_without_status_enum():
    prompt = system_prompt(max_clarify_rounds=2)

    assert 'status="empty"' not in prompt
    assert 'status="unavailable"' not in prompt
    assert 'status="error"' not in prompt
    assert "不能把故障说成没有相关资料" in prompt
    assert "不要反复重试" in prompt
    assert "list_games()" in prompt
    assert "完整目录" in prompt


def test_list_games_tool_returns_complete_catalog():
    catalog = FakeCatalog(["血染钟楼", "晴日岛"])
    tools = _tools_by_name(_deps(None, catalog=catalog))

    payload = json.loads(asyncio.run(tools["list_games"].ainvoke({})))

    assert payload["ok"] is True
    assert payload["count"] == 2
    assert [g["name"] for g in payload["games"]] == ["血染钟楼", "晴日岛"]
    assert payload["games"][0]["min_players"] == 5
    assert payload["games"][0]["max_players"] == 12
    assert payload["games"][0]["allowed_host_types"] == ["pro_host"]

    empty_payload = json.loads(asyncio.run(
        _tools_by_name(_deps(None, catalog=FakeCatalog([])))["list_games"].ainvoke({})
    ))
    assert empty_payload["ok"] is True
    assert empty_payload["games"] == []
    assert empty_payload["count"] == 0
    assert "还没有" in empty_payload["text"]


def test_reason_act_consult_lists_games_via_tool(monkeypatch):
    catalog = FakeCatalog(["血染钟楼", "晴日岛"])
    llm = FakeToolChatModel([
        AIMessage(
            content="",
            tool_calls=[{
                "name": "list_games",
                "args": {},
                "id": "call-games",
                "type": "tool_call",
            }],
        ),
        AIMessage(content="店里现在可以约：血染钟楼、晴日岛。"),
    ])
    out = _call(monkeypatch, _deps(llm, catalog=catalog, consultant=FakeKb()), _state("游戏都有什么"))

    assert out["diag"]["path"] == "reason_act"
    assert "血染钟楼" in out["replies"][0]
    tool_messages = [
        message for message in llm.calls[1] if isinstance(message, ToolMessage)
    ]
    assert tool_messages, "第二次模型调用应包含 list_games 的工具结果"
    assert "血染钟楼" in str(tool_messages[0].content)
    assert "晴日岛" in str(tool_messages[0].content)


def test_game_info_returns_catalog_fields_and_rejects_unknown():
    tools = _tools_by_name(_deps(None, catalog=FakeCatalog(["血染钟楼"])))

    ok = asyncio.run(tools["get_game_info"].ainvoke({"game_name": "血染钟楼"}))
    payload = json.loads(ok)
    assert payload["ok"] is True
    assert payload["game"]["min_players"] == 5
    assert payload["game"]["max_players"] == 12
    assert payload["game"]["duration_min"] == 90
    assert payload["game"]["allowed_host_labels"] == "专业主持人"

    missing = asyncio.run(tools["get_game_info"].ainvoke({"game_name": "不存在"}))
    assert json.loads(missing)["error"] == "unknown_game"


def test_host_facts_tools_return_profiles_availability_and_windows():
    schedules = [
        {
            "start_time": datetime(2026, 12, 24, 15, 0),
            "end_time": datetime(2026, 12, 24, 16, 0),
            "status": "busy",
        }
    ]
    facts = _responder(schedules=schedules)
    tools = _tools_by_name(_deps(None, factual=facts))

    listed = json.loads(asyncio.run(tools["list_hosts"].ainvoke({})))
    assert listed["hosts"][0]["name"] == "陈屿"
    assert listed["hosts"][0]["host_type_labels"] == "专业主持人"

    profile = json.loads(asyncio.run(tools["get_host_profile"].ainvoke({"host_name": "陈屿"})))
    assert profile["host"]["gender"] == "男"
    assert profile["host"]["specialty"] == "策略与阵营游戏"

    free_two = json.loads(asyncio.run(tools["who_is_free"].ainvoke({"when": "明天下午2点"})))
    assert free_two["free_hosts"] == ["陈屿"]
    assert free_two["outside_business_hours"] is False

    free_three = json.loads(asyncio.run(tools["who_is_free"].ainvoke({"when": "明天下午3点"})))
    assert free_three["free_hosts"] == []

    schedule = json.loads(
        asyncio.run(tools["get_host_schedule"].ainvoke({"host_name": "陈屿", "when": "明天下午3点"}))
    )
    assert schedule["free_at_when"] is False
    assert schedule["overlap"] == ["2026-12-24 15:00", "2026-12-24 16:00"]
    assert schedule["day_busy"] == [["2026-12-24 15:00", "2026-12-24 16:00"]]
    assert schedule["free_windows"]


def test_host_and_time_tools_ask_for_missing_arguments():
    tools = _tools_by_name(_deps(None, factual=_responder(parse_time=lambda text, now: None)))
    missing_time = json.loads(asyncio.run(tools["who_is_free"].ainvoke({"when": ""})))
    assert missing_time["ask"] == "start_time"

    missing_host = json.loads(asyncio.run(tools["get_host_profile"].ainvoke({"host_name": ""})))
    assert missing_host["ask"] == "host_name"

    unknown = json.loads(asyncio.run(tools["get_host_schedule"].ainvoke({"host_name": "无名", "when": "明天"})))
    assert unknown["error"] == "unknown_host"


def test_reason_act_consult_runs_tool_then_answers(monkeypatch):
    kb = FakeKb()
    kb.last_meta = {"top_score": 0.99, "best_score": 0.99}
    llm = FakeToolChatModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_knowledge",
                        "args": {"query": "场地费多少？"},
                        "id": "call-kb",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="场地费是 50 元 / 小时。"),
        ]
    )
    out = _call(monkeypatch, _deps(llm, consultant=kb), _state())

    assert out["replies"][0].startswith("[REPLY][咨询助手]")
    assert "50 元" in out["replies"][0]
    assert out["diag"]["path"] == "reason_act"
    assert out["diag"]["top_score"] == 0.82
    assert out["diag"]["best_score"] == 0.82
    assert kb.calls == ["场地费多少？"]
    assert kb.legacy_calls == []
    assert len(llm.calls) == 2
    assert llm.bound_tools == list(ALLOWED_TOOL_NAMES)
    assert any(
        isinstance(message, ToolMessage) and "收费分为开桌" in str(message.content)
        for message in llm.calls[1]
    )


def test_reason_act_consult_no_kb_tool_ignores_stale_last_meta(monkeypatch):
    kb = FakeKb()
    kb.last_meta = {"top_score": 0.99, "best_score": 0.99}
    llm = FakeToolChatModel([AIMessage(content="店里一共有 3 位主持人。")])
    out = _call(monkeypatch, _deps(llm, consultant=kb), _state("有哪些主持人"))

    assert out["diag"]["path"] == "reason_act"
    assert out["diag"]["top_score"] is None
    assert out["diag"]["best_score"] is None
    assert kb.calls == []


def test_reason_act_kb_diag_keeps_best_completed_search():
    assert reason_act_kb_diag([]) == {"top_score": None, "best_score": None}
    assert reason_act_kb_diag([
        {"tool": "search_knowledge", "meta": {"top_score": 0.71, "best_score": 0.71}},
        {"tool": "search_knowledge", "meta": {"top_score": 0.82, "best_score": 0.82}},
    ]) == {"top_score": 0.82, "best_score": 0.82}
    assert reason_act_kb_diag([
        {"tool": "search_knowledge", "meta": {"top_score": 0.82, "best_score": 0.82}},
        {"tool": "search_knowledge", "meta": {"top_score": None, "best_score": 0.41}},
    ]) == {"top_score": 0.82, "best_score": 0.82}
    assert reason_act_kb_diag([
        {"tool": "search_knowledge", "meta": {"top_score": 0.82, "best_score": 0.82}},
        {"tool": "search_knowledge", "meta": {}},
    ]) == {"top_score": 0.82, "best_score": 0.82}
    assert reason_act_kb_diag([
        {"tool": "search_knowledge", "meta": {}},
        {"tool": "who_is_free", "ok": True},
    ]) == {"top_score": None, "best_score": None}


def _kb_then_answer_llm(first_query, second_query):
    return FakeToolChatModel(
        [
            AIMessage(
                content="",
                tool_calls=[{
                    "name": "search_knowledge",
                    "args": {"query": first_query},
                    "id": "call-kb-1",
                    "type": "tool_call",
                }],
            ),
            AIMessage(
                content="",
                tool_calls=[{
                    "name": "search_knowledge",
                    "args": {"query": second_query},
                    "id": "call-kb-2",
                    "type": "tool_call",
                }],
            ),
            AIMessage(content="场地费是 50 元 / 小时。"),
        ]
    )


def test_reason_act_consult_keeps_earlier_hit_when_later_search_is_empty(monkeypatch):
    kb = FakeKb(search_plan=[
        {"docs": [{
            "id": 2,
            "category": "收费",
            "score": 0.82,
            "content": "收费分为开桌和主持两部分，场地费 50 元/小时。",
        }]},
        {"docs": []},
    ])
    kb.last_meta = {"top_score": 0.99, "best_score": 0.99}
    out = _call(
        monkeypatch,
        _deps(_kb_then_answer_llm("场地费多少？", "收费标准"), consultant=kb),
        _state(),
    )

    assert out["diag"]["path"] == "reason_act"
    assert out["diag"]["top_score"] == 0.82
    assert out["diag"]["best_score"] == 0.82
    assert kb.calls == ["场地费多少？", "收费标准"]


def test_reason_act_consult_keeps_earlier_hit_when_later_search_fails(monkeypatch):
    kb = FakeKb(search_plan=[
        {"docs": [{
            "id": 2,
            "category": "收费",
            "score": 0.82,
            "content": "收费分为开桌和主持两部分，场地费 50 元/小时。",
        }]},
        {"error": KnowledgeUnavailable("faiss 崩了")},
    ])
    kb.last_meta = {"top_score": 0.99, "best_score": 0.99}
    out = _call(
        monkeypatch,
        _deps(_kb_then_answer_llm("场地费多少？", "收费标准"), consultant=kb),
        _state(),
    )

    assert out["diag"]["path"] == "reason_act"
    assert out["diag"]["top_score"] == 0.82
    assert out["diag"]["best_score"] == 0.82
    assert kb.calls == ["场地费多少？", "收费标准"]


def test_reason_act_consult_pending_ask_keeps_search_scores(monkeypatch):
    kb = FakeKb()
    kb.last_meta = {"top_score": 0.99, "best_score": 0.99}
    llm = FakeToolChatModel([
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "search_knowledge",
                    "args": {"query": "怎么玩"},
                    "id": "call-kb",
                    "type": "tool_call",
                },
                {
                    "name": CLARIFY_TOOL_NAME,
                    "args": {
                        "question": "你想问哪款游戏的玩法？",
                        "missing": "game",
                        "options": ["血染钟楼", "晴日岛"],
                    },
                    "id": "ask-1",
                    "type": "tool_call",
                },
            ],
        )
    ])
    out = _call(
        monkeypatch,
        _deps(llm, consultant=kb, catalog=FakeCatalog(["血染钟楼", "晴日岛"])),
        _state("怎么玩"),
    )

    assert "哪款游戏" in out["replies"][0]
    assert len(out["pending"]) == 1
    assert out["diag"]["path"] == "reason_act"
    assert out["diag"]["top_score"] == 0.82
    assert out["diag"]["best_score"] == 0.82
    assert kb.calls == ["怎么玩"]


def test_reason_act_consult_pending_ask_short_circuits(monkeypatch):
    llm = FakeToolChatModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "who_is_free",
                        "args": {"when": ""},
                        "id": "call-fact",
                        "type": "tool_call",
                    }
                ],
            )
        ]
    )
    out = _call(monkeypatch, _deps(llm, factual=_responder(parse_time=lambda text, now: None)), _state("谁有空"))

    assert "哪一天" in out["replies"][0]
    assert len(out["pending"]) == 1
    pending = next(iter(out["pending"].values()))
    assert pending["missing"] == ["start_time"]
    assert pending["source"] == "consult"
    assert out["draft"] == {}
    assert out["diag"]["path"] == "reason_act"
    assert out["diag"]["top_score"] is None
    assert out["diag"]["best_score"] is None
    assert len(llm.calls) == 1, "缺槽追问应该立即结束，不再让模型改写问句"


def test_reason_act_consult_only_exposes_readonly_tools_and_rejects_others(monkeypatch):
    class WriteDb:
        def save_booking(self, *args, **kwargs):
            raise AssertionError("ReAct 过程中绝不能写库")

    llm = FakeToolChatModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "commit_write",
                        "args": {"draft": {"game": "卡卡颂"}},
                        "id": "call-write",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="我不能执行写操作，只能帮你查询门店信息。"),
        ]
    )
    out = _call(
        monkeypatch,
        _deps(llm, factual=_responder(), consultant=FakeKb(), database=WriteDb()),
        _state("帮我落单"),
    )

    assert "不能执行写操作" in out["replies"][0]
    assert llm.bound_tools == list(ALLOWED_TOOL_NAMES)
    assert any(
        isinstance(message, ToolMessage) and "不允许或未知的工具" in str(message.content)
        for message in llm.calls[1]
    )


def test_reason_act_consult_max_tool_rounds_forces_summary(monkeypatch):
    monkeypatch.setenv("CONSULT_REASON_ACT_MAX_TOOL_ROUNDS", "2")
    kb = FakeKb()
    llm = FakeToolChatModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_knowledge",
                        "args": {"query": "场地费"},
                        "id": "call-a",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_knowledge",
                        "args": {"query": "场地费"},
                        "id": "call-b",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="根据已查询到的资料：场地费 50 元/小时。"),
        ]
    )
    out = _call(monkeypatch, _deps(llm, consultant=kb), _state("场地费"))

    assert "场地费 50 元/小时" in out["replies"][0]
    assert FAIL not in out["replies"][0]
    assert len(llm.calls) == 3, "2 轮工具 + 1 次强制总结"
    assert len(kb.calls) == 2
    summary_messages = llm.calls[2]
    assert any("工具调用预算已用尽" in str(m.content) for m in summary_messages)
    assert out["diag"]["path"] == "reason_act"


def test_reason_act_consult_summary_failure_falls_back(monkeypatch):
    monkeypatch.setenv("CONSULT_REASON_ACT_MAX_TOOL_ROUNDS", "1")
    kb = FakeKb()
    llm = FakeToolChatModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_knowledge",
                        "args": {"query": "场地费"},
                        "id": "call-a",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content=""),
        ]
    )
    out = _call(monkeypatch, _deps(llm, consultant=kb), _state("场地费"))

    assert FAIL in out["replies"][0]
    assert len(llm.calls) == 2
    assert len(kb.calls) == 1


def test_reason_act_consult_max_tool_calls_per_round_limits_extra_calls(monkeypatch):
    monkeypatch.setenv("CONSULT_REASON_ACT_MAX_TOOL_CALLS_PER_ROUND", "1")
    kb = FakeKb()
    llm = FakeToolChatModel([
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "search_knowledge",
                    "args": {"query": "场地费"},
                    "id": "call-1",
                    "type": "tool_call",
                },
                {
                    "name": "search_knowledge",
                    "args": {"query": "主持费"},
                    "id": "call-2",
                    "type": "tool_call",
                },
            ],
        ),
        AIMessage(content="场地费 50 元/小时。"),
    ])
    out = _call(monkeypatch, _deps(llm, consultant=kb), _state("收费"))

    assert "50 元" in out["replies"][0]
    assert kb.calls == ["场地费"], "同一轮超过上限的第二个工具不应执行"
    assert len(llm.calls) == 2
    assert out["diag"]["path"] == "reason_act"


def test_reason_act_consult_max_model_calls_is_hard_cap(monkeypatch):
    monkeypatch.setenv("CONSULT_REASON_ACT_MAX_TOOL_ROUNDS", "5")
    monkeypatch.setenv("CONSULT_REASON_ACT_MAX_MODEL_CALLS", "2")
    kb = FakeKb()
    llm = FakeToolChatModel([
        AIMessage(
            content="",
            tool_calls=[{
                "name": "search_knowledge",
                "args": {"query": "场地费"},
                "id": "call-1",
                "type": "tool_call",
            }],
        ),
        AIMessage(
            content="",
            tool_calls=[{
                "name": "search_knowledge",
                "args": {"query": "主持费"},
                "id": "call-2",
                "type": "tool_call",
            }],
        ),
        AIMessage(content="不应该再调用模型"),
    ])
    out = _call(monkeypatch, _deps(llm, consultant=kb), _state("收费"))

    assert FAIL in out["replies"][0]
    assert len(llm.calls) == 2, "达到 max_model_calls 后不能再调用大模型"
    assert kb.calls == ["场地费"], "第 2 次模型调用返回的 tool_calls 不再执行业务工具"
    assert out["diag"]["path"] == "reason_act"


def test_reason_act_consult_max_clarify_rounds_config(monkeypatch):
    monkeypatch.setenv("CONSULT_REASON_ACT_MAX_CLARIFY_ROUNDS", "1")
    llm = FakeToolChatModel([
        AIMessage(
            content="",
            tool_calls=[{
                "name": CLARIFY_TOOL_NAME,
                "args": {"question": "你想问哪款游戏的玩法？", "missing": "game"},
                "id": "ask-2",
                "type": "tool_call",
            }],
        )
    ])
    state = {
        "items": [{
            "intent": "question",
            "source_pref": "auto",
            "fragment": "怎么玩",
            "understood": "怎么玩",
            "slots": {},
            "clarify_round": 1,
        }],
        "cursor": 0,
        "draft": {},
        "pending": {},
        "conversation_id": "c-reason-act",
        "user_id": "u-reason-act",
    }
    out = _call(monkeypatch, _deps(llm, consultant=FakeKb()), state)

    assert out["replies"][0].endswith(CLARIFY_FALLBACK_TEXT)
    assert out.get("pending", {}) == {}
    assert len(llm.calls) == 1
    system = next(m for m in llm.calls[0] if isinstance(m, SystemMessage))
    assert "最多连续追问 1 轮" in system.content
    assert "最多连续追问 2 轮" not in system.content


def test_reason_act_consult_prompt_uses_configured_clarify_rounds(monkeypatch):
    monkeypatch.setenv("CONSULT_REASON_ACT_MAX_CLARIFY_ROUNDS", "3")
    llm = FakeToolChatModel([
        AIMessage(
            content="",
            tool_calls=[{
                "name": CLARIFY_TOOL_NAME,
                "args": {"question": "你想问哪款游戏的玩法？", "missing": "game"},
                "id": "ask-3",
                "type": "tool_call",
            }],
        )
    ])
    state = {
        "items": [{
            "intent": "question",
            "source_pref": "auto",
            "fragment": "怎么玩",
            "understood": "怎么玩",
            "slots": {},
            "clarify_round": 2,
        }],
        "cursor": 0,
        "draft": {},
        "pending": {},
        "conversation_id": "c-reason-act",
        "user_id": "u-reason-act",
    }
    out = _call(monkeypatch, _deps(llm, consultant=FakeKb()), state)

    system = next(m for m in llm.calls[0] if isinstance(m, SystemMessage))
    assert "最多连续追问 3 轮" in system.content
    assert "最多连续追问 2 轮" not in system.content
    pending = next(iter(out["pending"].values()))
    assert pending["clarify_round"] == 3
    assert not out["replies"][0].endswith(CLARIFY_FALLBACK_TEXT)


def test_reason_act_consult_bind_failure_falls_back_to_legacy(monkeypatch):
    class BrokenBindModel:
        def bind_tools(self, tools):
            raise RuntimeError("model does not support tools")

    kb = FakeKb("legacy 知识库回答")
    _set_budget_env(monkeypatch)
    nodes = make_consult_nodes(_deps(BrokenBindModel(), consultant=kb))
    out = asyncio.run(nodes["consult"](_state("场地费多少？")))

    assert "legacy 知识库回答" in out["replies"][0]
    assert out["diag"]["path"] == "kb"
    assert kb.legacy_calls == ["场地费多少？"]


def test_reason_act_consult_without_llm_keeps_legacy_path(monkeypatch):
    kb = FakeKb("legacy 回答")
    llm = None
    nodes = make_consult_nodes(_deps(llm, consultant=kb))
    out = asyncio.run(nodes["consult"](_state()))

    assert "legacy 回答" in out["replies"][0]
    assert out["diag"]["path"] == "kb"


def test_weather_tool_uses_store_city_and_is_readonly():
    weather = FakeWeather("晴，20度")
    tools = _tools_by_name(_deps(None, weather=weather))

    result = asyncio.run(tools["get_weather"].ainvoke({"when": "2026-12-24 15:00"}))

    assert weather.calls == [(CITY, "2026-12-24 15:00")]
    assert "20度" in str(result)
    assert set(tools) == set(ALLOWED_TOOL_NAMES)


def test_ask_user_question_validates_one_core_question_and_options():
    tools = _tools_by_name(_deps(None))
    tool = tools[CLARIFY_TOOL_NAME]

    empty = json.loads(asyncio.run(tool.ainvoke({"question": "   "})))
    assert empty["ok"] is False and "不能为空" in empty["error"]

    multi = json.loads(asyncio.run(tool.ainvoke({"question": "哪款游戏？几点？"})))
    assert multi["ok"] is False and "一个核心问题" in multi["error"]

    invalid_missing = json.loads(
        asyncio.run(tool.ainvoke({"question": "你想查什么？", "missing": "foo"}))
    )
    assert invalid_missing["ok"] is False and "missing" in invalid_missing["error"]

    invalid_options = json.loads(
        asyncio.run(tool.ainvoke({"question": "你想问哪款游戏？", "options": ["只有一项"]}))
    )
    assert invalid_options["ok"] is False and "options" in invalid_options["error"]

    ok = json.loads(
        asyncio.run(tool.ainvoke({
            "question": "你想问哪款游戏的玩法？",
            "missing": "game",
            "options": ["血染钟楼", "晴日岛"],
        }))
    )
    assert ok["ok"] is False
    assert ok["ask"] == "game"
    assert ok["text"] == "你想问哪款游戏的玩法？"
    assert ok["options"] == ["血染钟楼", "晴日岛"]


def test_reason_act_consult_ask_user_question_creates_pending_and_replay_continues(monkeypatch):
    kb = FakeKb(docs=[{
        "id": 6, "category": "游戏介绍", "score": 0.8,
        "content": "血染钟楼是社交推理游戏，白天讨论投票，夜里按身份行动。",
    }])
    llm1 = FakeToolChatModel([
        AIMessage(
            content="",
            tool_calls=[{
                "name": CLARIFY_TOOL_NAME,
                "args": {
                    "question": "你想问哪款游戏的玩法？",
                    "missing": "game",
                    "options": ["血染钟楼", "晴日岛"],
                },
                "id": "ask-1",
                "type": "tool_call",
            }],
        )
    ])
    catalog = FakeCatalog(["血染钟楼", "晴日岛"])
    out1 = _call(monkeypatch, _deps(llm1, consultant=kb, catalog=catalog), _state("怎么玩"))

    assert "哪款游戏" in out1["replies"][0]
    assert "血染钟楼 / 晴日岛" in out1["replies"][0]
    pending = next(iter(out1["pending"].values()))
    assert pending["missing"] == ["game"]
    assert pending["expected"] == "slot_value"
    assert pending["clarify_round"] == 1
    assert "血染钟楼 / 晴日岛" in pending["text"]
    assert len(llm1.calls) == 1, "澄清工具调用后本轮应立即结束，不再让模型继续"

    # 下一轮：entry 把 pending 回答重放为 consult item，带 clarify_round 和 game 槽位
    llm2 = FakeToolChatModel([
        AIMessage(
            content="",
            tool_calls=[{
                "name": "search_knowledge",
                "args": {"query": "怎么玩"},
                "id": "kb-1",
                "type": "tool_call",
            }],
        ),
        AIMessage(content="《血染钟楼》白天讨论投票、夜里按身份行动。"),
    ])
    replay_state = {
        "items": [{
            "intent": "question",
            "source_pref": "auto",
            "fragment": "血染钟楼",
            "understood": "怎么玩",
            "slots": {"game": "血染钟楼"},
            "is_replay": True,
            "clarify_round": 1,
        }],
        "cursor": 0,
        "draft": {},
        "pending": {},
        "conversation_id": "c-reason-act",
        "user_id": "u-reason-act",
    }
    out2 = _call(monkeypatch, _deps(llm2, consultant=kb, catalog=catalog), replay_state)

    assert "血染钟楼" in out2["replies"][0]
    assert kb.calls == ["血染钟楼 怎么玩"]
    assert out2.get("pending", {}) == {}
    human = next(m for m in llm2.calls[0] if isinstance(m, HumanMessage))
    assert json.loads(human.content)["current_subject_game"] == "血染钟楼"


def test_reason_act_consult_stops_after_two_clarify_rounds(monkeypatch):
    llm = FakeToolChatModel([
        AIMessage(
            content="",
            tool_calls=[{
                "name": CLARIFY_TOOL_NAME,
                "args": {"question": "你想问哪款游戏的玩法？", "missing": "game"},
                "id": "ask-3",
                "type": "tool_call",
            }],
        )
    ])
    state = {
        "items": [{
            "intent": "question",
            "source_pref": "auto",
            "fragment": "怎么玩",
            "understood": "怎么玩",
            "slots": {},
            "clarify_round": 2,
        }],
        "cursor": 0,
        "draft": {},
        "pending": {},
        "conversation_id": "c-reason-act",
        "user_id": "u-reason-act",
    }
    out = _call(monkeypatch, _deps(llm, consultant=FakeKb()), state)

    assert out["replies"][0].endswith(CLARIFY_FALLBACK_TEXT)
    assert out.get("pending", {}) == {}
    assert len(llm.calls) == 1, "达到追问上限后不再让模型循环"


def test_consult_clarify_pending_is_replayed_by_entry_and_resumes_reason_act(monkeypatch):
    kb = FakeKb(docs=[{
        "id": 7, "category": "游戏介绍", "score": 0.8,
        "content": "血染钟楼是社交推理游戏，白天讨论投票，夜里按身份行动。",
    }])
    catalog = FakeCatalog(["血染钟楼", "晴日岛"])
    _set_budget_env(monkeypatch)
    pq = new_pending(
        source="consult",
        original_question="怎么玩",
        missing=["game"],
        expected="slot_value",
        turn=1,
        text="请问你想问哪款游戏的玩法？",
        clarify_round=1,
        source_detail="auto",
    )
    entry_state = {
        "user_input": "血染钟楼",
        "turn_no": 2,
        "pending": {pq["id"]: pq},
        "draft": {},
        "history": [],
    }
    entry_out = asyncio.run(make_entry_nodes(_deps(None, consultant=kb, catalog=catalog))["turn_entry"](entry_state))

    assert entry_out["items"][0]["slots"] == {"game": "血染钟楼"}
    assert entry_out["items"][0]["clarify_round"] == 1
    assert entry_out["pending"] == {}

    llm = FakeToolChatModel([
        AIMessage(
            content="",
            tool_calls=[{
                "name": "search_knowledge",
                "args": {"query": "怎么玩"},
                "id": "kb-resume",
                "type": "tool_call",
            }],
        ),
        AIMessage(content="《血染钟楼》白天讨论投票、夜里按身份行动。"),
    ])
    consult_state = {
        "conversation_id": "c-reason-act",
        "user_id": "u-reason-act",
        "draft": {},
        "pending": {},
        "history": [],
        "items": entry_out["items"],
        "cursor": 0,
    }
    consult_out = asyncio.run(
        make_consult_nodes(_deps(llm, consultant=kb, catalog=catalog))["consult"](consult_state)
    )

    assert "血染钟楼" in consult_out["replies"][0]
    assert kb.calls == ["血染钟楼 怎么玩"]
    assert consult_out.get("pending", {}) == {}


def test_vague_reply_to_consult_pending_returns_fallback():
    pending = {
        "q1": {
            "id": "q1",
            "source": "consult",
            "fragment_id": "f0",
            "original_question": "怎么玩",
            "known": {},
            "missing": ["game"],
            "expected": "slot_value",
            "asked_turn": 1,
            "asked_at": now_iso(),
            "text": "请问你想问哪款游戏的玩法？",
            "source_detail": "auto",
            "clarify_round": 1,
        }
    }
    state = {
        "user_input": "不知道",
        "turn_no": 2,
        "pending": pending,
        "draft": {},
        "history": [],
    }
    import asyncio as _asyncio
    out = _asyncio.run(make_entry_nodes(_deps(None))["turn_entry"](state))

    assert out["stop_reason"] == "clarify_fallback"
    assert out["replies"][0].endswith(CLARIFY_FALLBACK_TEXT)
    assert out["pending"] == {}


def test_run_reason_act_consult_returns_trace_and_handles_empty_final():
    class EmptyModel:
        def bind_tools(self, tools):
            return self

        async def ainvoke(self, messages):
            return AIMessage(content="")

    result = asyncio.run(
        run_reason_act_consult(
            _deps(EmptyModel(), consultant=FakeKb()),
            query="场地费",
            draft={},
            budgets=ReasonActBudgets(
                max_tool_rounds=2,
                max_model_calls=3,
                max_tool_calls_per_round=2,
                max_clarify_rounds=2,
            ),
        )
    )
    assert result["text"] == ""
    assert result["pending_ask"] is None
    assert result["trace"] == []
    assert result["kb_diag"] == {"top_score": None, "best_score": None}


def test_reason_act_second_fragment_inherits_current_turn_subject_and_separates_history(monkeypatch):
    """旧历史有「介绍晴日岛」，本轮第二片段「怎么玩」必须继承血染钟楼。"""
    kb = FakeKb(docs=[{
        "id": 5, "category": "游戏介绍", "score": 0.77,
        "content": "血染钟楼是社交推理游戏，白天讨论投票，夜里按身份行动。",
    }])
    llm = FakeToolChatModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_knowledge",
                        "args": {"query": "怎么玩"},
                        "id": "call-kb",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="《血染钟楼》是一款社交推理游戏，白天讨论投票、夜里行动。"),
        ]
    )
    state = {
        "items": [
            {
                "intent": "question",
                "source_pref": "kb",
                "fragment": "血染钟楼几个人玩",
                "understood": "血染钟楼几个人玩",
                "slots": {},
            },
            {
                "intent": "question",
                "source_pref": "kb",
                "fragment": "怎么玩",
                "understood": "怎么玩",
                "slots": {},
            },
        ],
        "cursor": 1,
        "draft": {},
        "pending": {},
        "conversation_id": "c-reason-act",
        "user_id": "u-reason-act",
        "history": [
            {"user": "介绍晴日岛", "reply": "晴日岛是一款岛屿主题的轻中度策略游戏。"},
        ],
    }
    out = _call(
        monkeypatch,
        _deps(llm, consultant=kb, catalog=FakeCatalog(["血染钟楼", "晴日岛"])),
        state,
    )

    assert "血染钟楼" in out["replies"][0]
    assert kb.calls == ["血染钟楼 怎么玩"]
    human = next(m for m in llm.calls[0] if isinstance(m, HumanMessage))
    payload = json.loads(human.content)
    assert payload["current_question"] == "怎么玩"
    assert payload["current_subject_game"] == "血染钟楼"
    assert payload["current_turn_previous_fragments"] == ["血染钟楼几个人玩"]
    assert payload["earlier_history_reference_only"][0]["user"] == "介绍晴日岛"


def test_reason_act_no_current_subject_does_not_pick_a_game_from_old_history(monkeypatch):
    """本轮和前文都没有主语时，旧历史里的游戏只能作为参考。"""
    llm = FakeToolChatModel([AIMessage(content="请问你想问哪款游戏的玩法？")])
    state = {
        "items": [
            {
                "intent": "question",
                "source_pref": "kb",
                "fragment": "怎么玩",
                "understood": "怎么玩",
                "slots": {},
            }
        ],
        "cursor": 0,
        "draft": {},
        "pending": {},
        "conversation_id": "c-reason-act",
        "user_id": "u-reason-act",
        "history": [
            {"user": "介绍晴日岛", "reply": "晴日岛是一款岛屿主题的轻中度策略游戏。"},
        ],
    }
    out = _call(
        monkeypatch,
        _deps(llm, consultant=FakeKb(), catalog=FakeCatalog(["血染钟楼", "晴日岛"])),
        state,
    )

    assert "哪款游戏" in out["replies"][0]
    human = next(m for m in llm.calls[0] if isinstance(m, HumanMessage))
    payload = json.loads(human.content)
    assert payload["current_subject_game"] is None
    assert payload["current_turn_previous_fragments"] == []
    assert payload["earlier_history_reference_only"][0]["user"] == "介绍晴日岛"
