"""收尾：把这一轮拼成一个气泡，并推进回合号。"""

from __future__ import annotations

from typing import Any, Dict

from agent_graph import diagnostics
from agent_graph.state import State
from agent_graph.text import join_replies

HISTORY_KEEP = 6


def _record_diagnostics(state: State, reply_text: str) -> None:
    """每轮一条观测记录。

    `diagnostics.record()` 内部吞掉所有异常 —— 诊断写不进去，
    不能让用户看不到回复。
    """
    items = state.get("items") or []
    item = items[0] if items else {}
    diag = dict(state.get("diag") or {})

    diagnostics.record(
        user_id=state.get("user_id"),
        turn_no=state.get("turn_no", 0),
        fragment=state.get("user_input", ""),
        intent=item.get("intent"),
        # 模型现在吐 source_pref，老版本吐 source —— 两个都收
        source_pref=item.get("source_pref") or item.get("source"),
        path=diag.get("path"),
        top_score=diag.get("top_score"),
        best_score=diag.get("best_score"),
        missing=item.get("missing"),
        reply_len=len(reply_text),
    )


def make_finish_nodes(deps) -> Dict[str, Any]:
    async def end_turn(state: State) -> Dict[str, Any]:
        parts = [p for p in (state.get("replies") or []) if p]
        if state.get("ask"):
            parts.append(state["ask"])
        text = join_replies(parts, state.get("thoughts"))

        _record_diagnostics(state, text)

        history = list(state.get("history") or [])
        history.append({"user": state.get("user_input", ""), "reply": text})

        return {
            "replies": [text],
            "thoughts": [],
            "ask": "",
            "items": [],
            "cursor": 0,
            "turn_no": state.get("turn_no", 0) + 1,
            "history": history[-HISTORY_KEEP:],
        }
    return {"end_turn": end_turn}
