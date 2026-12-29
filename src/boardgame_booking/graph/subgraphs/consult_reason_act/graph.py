"""consult ReAct 子图的 Loop 面：节点、路由、编译与 runner。

- `call_model` / `run_tools`：两个图节点，只返回自己负责的字段；
- `route_after_model` / `route_after_tools`：条件边；
- `build_reason_act_consult_graph`：编译子图（无独立 checkpointer）；
- `run_reason_act_consult`：唯一入口 —— 解析本轮主语、装初始消息、跑图、按 `ReasonActConsultResult` 返回。

公共工具层在 `graph/tools/`：本子图只负责组合只读工具 + 澄清工具，
工具执行与澄清上限交给 `ToolExecutionMiddleware`。
只读边界：图上没有任何写库节点；澄清（`pending_ask`）或达到步数/追问上限时立即结束。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph

from boardgame_booking.graph.subgraphs.consult_reason_act.prompts import system_prompt, user_prompt
from boardgame_booking.graph.subgraphs.consult_reason_act.state import (
    ReasonActConsultResult,
    ReasonActConsultState,
)
from boardgame_booking.graph.tools import (
    ALLOWED_TOOL_NAMES,
    MAX_CLARIFY_ROUNDS,
    ToolExecutionMiddleware,
    build_clarify_tool,
    build_readonly_tools,
)

FALLBACK_TEXT = "抱歉，暂时无法查询相关信息。"


def build_reason_act_consult_tools(
    deps,
    conversation_id: str = "default",
    subject_game: Optional[str] = None,
):
    """consult 的工具子集：公共只读工具 + 通用澄清工具。"""
    return [
        *build_readonly_tools(
            deps,
            conversation_id=conversation_id,
            subject_game=subject_game,
        ),
        build_clarify_tool(),
    ]


def resolve_subject_game(
    deps, query: str, prior_fragments: Optional[List[str]] = None
) -> Optional[str]:
    """本轮主语：当前片段优先，其次本轮前面的片段；绝不从旧历史里猜。"""
    catalog = getattr(deps, "catalog", None)
    if catalog is None:
        return None
    for text in [query, *reversed(list(prior_fragments or []))]:
        try:
            matches = catalog.find_games(text) or []
        except Exception:
            matches = []
        names = []
        for game in matches:
            if isinstance(game, dict) and game.get("name"):
                names.append(str(game["name"]))
        names = list(dict.fromkeys(names))
        if len(names) == 1:
            return names[0]
        if len(names) > 1:
            return None
    return None


def build_reason_act_consult_graph(
    deps,
    *,
    max_steps: int,
    conversation_id: str = "default",
    subject_game: Optional[str] = None,
    clarify_round: int = 0,
):
    """编译 consult 专用的只读 ReAct 子图（无独立 checkpointer）。

    clarify_round 是上一轮已经用掉的连续澄清轮次（0/1/2），
    用于在本轮模型再次澄清时控制最多 2 轮上限。
    """
    tools = build_reason_act_consult_tools(
        deps, conversation_id=conversation_id, subject_game=subject_game
    )
    middleware = ToolExecutionMiddleware(
        tools,
        allowed_names=ALLOWED_TOOL_NAMES,
        max_clarify_rounds=MAX_CLARIFY_ROUNDS,
    )
    if deps.llm is None or not hasattr(deps.llm, "bind_tools"):
        raise RuntimeError("当前模型不支持 bind_tools，无法运行 ReAct consult")
    bound_llm = deps.llm.bind_tools(tools)

    async def call_model(state: ReasonActConsultState) -> Dict[str, Any]:
        messages = list(state.get("messages") or [])
        steps = int(state.get("steps") or 0)
        if steps >= max_steps:
            return {"steps": steps, "final": FALLBACK_TEXT}
        response = await bound_llm.ainvoke(messages)
        content = getattr(response, "content", "")
        final = content.strip() if isinstance(content, str) else str(content).strip()
        calls = getattr(response, "tool_calls", None) or []
        if calls and steps + 1 >= max_steps:
            # 最后一次模型调用不再执行新工具，避免无限循环。
            return {"messages": messages + [response], "steps": steps + 1, "final": FALLBACK_TEXT}
        return {
            "messages": messages + [response],
            "steps": steps + 1,
            "final": "" if calls else final,
        }

    def route_after_model(state: ReasonActConsultState) -> str:
        if state.get("final"):
            return END
        messages = state.get("messages") or []
        last = messages[-1] if messages else None
        if getattr(last, "tool_calls", None):
            return "tools"
        return END

    async def run_tools(state: ReasonActConsultState) -> Dict[str, Any]:
        messages = list(state.get("messages") or [])
        last = messages[-1] if messages else None
        calls = getattr(last, "tool_calls", None) or []
        outcome = await middleware.execute(
            calls,
            messages=messages,
            trace=state.get("trace") or [],
            pending_ask=state.get("pending_ask"),
            clarify_round=clarify_round,
        )
        result: Dict[str, Any] = {
            "messages": outcome.messages,
            "trace": outcome.trace,
            "pending_ask": outcome.pending_ask,
        }
        if outcome.final:
            result["final"] = outcome.final
        return result

    def route_after_tools(state: ReasonActConsultState) -> str:
        if state.get("final") or state.get("pending_ask"):
            return END
        return "call_model"

    g = StateGraph(ReasonActConsultState)
    g.add_node("call_model", call_model)
    g.add_node("tools", run_tools)
    g.add_edge(START, "call_model")
    g.add_conditional_edges("call_model", route_after_model, {"tools": "tools", END: END})
    g.add_conditional_edges("tools", route_after_tools, {"call_model": "call_model", END: END})
    return g.compile()


async def run_reason_act_consult(
    deps,
    *,
    query: str,
    draft: Dict[str, Any],
    prior_fragments: Optional[List[str]] = None,
    subject_game: Optional[str] = None,
    history: Optional[List[Dict[str, str]]] = None,
    conversation_id: str = "default",
    max_steps: int = 3,
    clarify_round: int = 0,
) -> ReasonActConsultResult:
    """运行只读 ReAct 咨询子图，返回 final / pending_ask / trace。"""
    if subject_game is None:
        subject_game = resolve_subject_game(deps, query, prior_fragments)
    graph = build_reason_act_consult_graph(
        deps,
        max_steps=max_steps,
        conversation_id=conversation_id,
        subject_game=subject_game,
        clarify_round=clarify_round,
    )
    initial: ReasonActConsultState = {
        "messages": [
            SystemMessage(content=system_prompt()),
            HumanMessage(
                content=user_prompt(
                    query,
                    draft or {},
                    history or [],
                    prior_fragments=prior_fragments,
                    subject_game=subject_game,
                )
            ),
        ],
        "steps": 0,
        "final": "",
        "pending_ask": None,
        "trace": [],
    }
    result = await graph.ainvoke(initial)
    return {
        "text": (result.get("final") or "").strip(),
        "pending_ask": result.get("pending_ask"),
        "trace": result.get("trace") or [],
        "subject_game": subject_game,
    }
