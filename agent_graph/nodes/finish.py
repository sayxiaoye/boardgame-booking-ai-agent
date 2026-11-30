"""收尾：把这一轮拼成一个气泡，并推进回合号。"""

from __future__ import annotations

from typing import Any, Dict

from agent_graph.state import State
from agent_graph.text import join_replies

HISTORY_KEEP = 6


def make_finish_nodes(deps) -> Dict[str, Any]:
    async def end_turn(state: State) -> Dict[str, Any]:
        parts = [p for p in (state.get("replies") or []) if p]
        if state.get("ask"):
            parts.append(state["ask"])
        text = join_replies(parts, state.get("thoughts"))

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
