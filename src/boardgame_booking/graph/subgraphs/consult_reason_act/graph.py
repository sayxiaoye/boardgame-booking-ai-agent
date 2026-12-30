"""consult ReAct 子图的 Loop 面：节点、路由、编译与 runner。

- `call_model` / `run_tools` / `summarize`：三个图节点；
- `route_after_model` / `route_after_tools`：条件边；
- `build_reason_act_consult_graph`：编译子图（无独立 checkpointer）；
- `run_reason_act_consult`：唯一入口 —— 解析本轮主语、装初始消息、跑图、按 `ReasonActConsultResult` 返回。

公共工具层在 `graph/tools/`：本子图只负责组合只读工具 + 澄清工具，
工具执行与澄清上限交给 `ToolExecutionMiddleware`。
工具轮次达到 `max_tool_rounds` 后不再绑定工具，进入一次无工具的强制总结；
澄清（`pending_ask`）优先结束本轮。只读边界：没有任何写库节点。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph

from boardgame_booking.config.reason_act_consult import ReasonActBudgets
from boardgame_booking.graph.subgraphs.consult_reason_act.prompts import (
    summary_prompt,
    system_prompt,
    user_prompt,
)
from boardgame_booking.graph.subgraphs.consult_reason_act.state import (
    ReasonActConsultResult,
    ReasonActConsultState,
)
from boardgame_booking.graph.tools import (
    ALLOWED_TOOL_NAMES,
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


def _numeric_score(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def reason_act_kb_diag(trace: Optional[List[Any]]) -> Dict[str, Any]:
    """从本轮 ReAct trace 汇总知识检索分数。

    一轮可能检索多次：记完成检索里的最高分。失败步骤（meta 为空）不参与。
    没调用知识工具，或本轮检索全部失败时，两个分数都是 None。
    """
    top_scores: List[float] = []
    best_scores: List[float] = []
    for step in trace or []:
        if not isinstance(step, dict) or step.get("tool") != "search_knowledge":
            continue
        meta = step.get("meta")
        if not isinstance(meta, dict):
            continue
        if "top_score" not in meta and "best_score" not in meta:
            continue
        top = _numeric_score(meta.get("top_score"))
        best = _numeric_score(meta.get("best_score"))
        if top is not None:
            top_scores.append(top)
        if best is not None:
            best_scores.append(best)
    return {
        "top_score": max(top_scores) if top_scores else None,
        "best_score": max(best_scores) if best_scores else None,
    }


def build_reason_act_consult_graph(
    deps,
    *,
    budgets: ReasonActBudgets,
    conversation_id: str = "default",
    subject_game: Optional[str] = None,
    clarify_round: int = 0,
):
    """编译 consult 专用的只读 ReAct 子图（无独立 checkpointer）。

    budgets 是环境变量读取出的四项预算，不在本层设默认值：
    - max_tool_rounds 只限制“执行工具”的轮次；触顶后固定多调用一次无工具总结；
    - max_model_calls 是模型调用总次数硬上限（含总结）；用尽后直接返回兜底，不再调模型；
    - max_tool_calls_per_round 限制单轮执行工具数量，超出部分不执行并回填错误观察；
    - max_clarify_rounds 控制连续澄清追问上限。
    clarify_round 是上一轮已经用掉的连续澄清轮次。
    """
    max_tool_rounds = budgets.max_tool_rounds
    max_model_calls = budgets.max_model_calls
    tools = build_reason_act_consult_tools(
        deps, conversation_id=conversation_id, subject_game=subject_game
    )
    middleware = ToolExecutionMiddleware(
        tools,
        allowed_names=ALLOWED_TOOL_NAMES,
        max_clarify_rounds=budgets.max_clarify_rounds,
        max_tool_calls_per_round=budgets.max_tool_calls_per_round,
    )
    if deps.llm is None or not hasattr(deps.llm, "bind_tools"):
        raise RuntimeError("当前模型不支持 bind_tools，无法运行 ReAct consult")
    bound_llm = deps.llm.bind_tools(tools)

    async def call_model(state: ReasonActConsultState) -> Dict[str, Any]:
        messages = list(state.get("messages") or [])
        model_calls = int(state.get("model_calls") or 0)
        if model_calls >= max_model_calls:
            return {"final": FALLBACK_TEXT}
        response = await bound_llm.ainvoke(messages)
        model_calls += 1
        content = getattr(response, "content", "")
        final = content.strip() if isinstance(content, str) else str(content).strip()
        calls = getattr(response, "tool_calls", None) or []
        if calls and model_calls >= max_model_calls:
            # 模型调用预算用尽：不再执行工具，也没有预算再总结。
            return {
                "messages": messages + [response],
                "model_calls": model_calls,
                "final": FALLBACK_TEXT,
            }
        return {
            "messages": messages + [response],
            "model_calls": model_calls,
            "final": "" if calls else final,
        }

    async def summarize(state: ReasonActConsultState) -> Dict[str, Any]:
        messages = list(state.get("messages") or [])
        model_calls = int(state.get("model_calls") or 0)
        if model_calls >= max_model_calls:
            return {"final": FALLBACK_TEXT}
        summary_messages = messages + [SystemMessage(content=summary_prompt())]
        model_calls += 1
        try:
            response = await deps.llm.ainvoke(summary_messages)
            content = getattr(response, "content", "")
            final = content.strip() if isinstance(content, str) else str(content).strip()
        except Exception:
            final = ""
        if not final:
            final = FALLBACK_TEXT
        return {"messages": summary_messages, "model_calls": model_calls, "final": final}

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
        elif not outcome.pending_ask:
            result["tool_rounds"] = int(state.get("tool_rounds") or 0) + 1
        return result

    def route_after_tools(state: ReasonActConsultState) -> str:
        if state.get("final") or state.get("pending_ask"):
            return END
        if int(state.get("tool_rounds") or 0) >= max_tool_rounds:
            return "summarize"
        if int(state.get("model_calls") or 0) >= max_model_calls:
            return "summarize"
        return "call_model"

    g = StateGraph(ReasonActConsultState)
    g.add_node("call_model", call_model)
    g.add_node("tools", run_tools)
    g.add_node("summarize", summarize)
    g.add_edge(START, "call_model")
    g.add_conditional_edges("call_model", route_after_model, {"tools": "tools", END: END})
    g.add_conditional_edges(
        "tools",
        route_after_tools,
        {"call_model": "call_model", "summarize": "summarize", END: END},
    )
    g.add_edge("summarize", END)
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
    budgets: ReasonActBudgets,
    clarify_round: int = 0,
) -> ReasonActConsultResult:
    """运行只读 ReAct 咨询子图，返回 final / pending_ask / trace。"""
    if subject_game is None:
        subject_game = resolve_subject_game(deps, query, prior_fragments)
    graph = build_reason_act_consult_graph(
        deps,
        budgets=budgets,
        conversation_id=conversation_id,
        subject_game=subject_game,
        clarify_round=clarify_round,
    )
    initial: ReasonActConsultState = {
        "messages": [
            SystemMessage(
                content=system_prompt(
                    max_clarify_rounds=budgets.max_clarify_rounds
                )
            ),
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
        "tool_rounds": 0,
        "model_calls": 0,
        "final": "",
        "pending_ask": None,
        "trace": [],
    }
    result = await graph.ainvoke(initial)
    trace = result.get("trace") or []
    return {
        "text": (result.get("final") or "").strip(),
        "pending_ask": result.get("pending_ask"),
        "trace": trace,
        "subject_game": subject_game,
        "kb_diag": reason_act_kb_diag(trace),
    }
