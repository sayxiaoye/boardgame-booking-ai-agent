"""入口节点：先回答，再分类。

顺序就是整个修复。任何"先分类、再说"的实现都会把这个 bug 带回来。
"""

from __future__ import annotations

import inspect
import re
from typing import Any, Dict

from agent_graph.pending import expire, first, read_answer, resolve
from agent_graph.state import State
from agent_graph.text import line
from config.time_config import time_config

_CLOCK = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")

RESET: Dict[str, Any] = {
    "replies": [],
    "thoughts": [],
    "ask": "",
    "items": [],
    "cursor": 0,
    "fragments": [],
    "recheck_text": "",
    "agreed_summary": False,
    "changed_slots": False,
    "touched_booking": False,
    "cancelled": False,
}


async def _normalize_time(raw: Any, deps) -> Any:
    """把"周六下午3点"归一成 "2026-11-28 15:00"。

    旧实现靠 InputParser 的提示词顺手做掉这件事；回填路径绕过了 LLM，
    所以必须在这里补一次，否则时间格式不合法、入库必失败。
    """
    text = str(raw or "").strip()
    if not text or _CLOCK.match(text):
        return raw
    parser = getattr(deps, "time_parser", None)
    if parser is None:
        return raw
    try:
        got = parser(text)
        if inspect.isawaitable(got):
            got = await got
    except Exception:
        return raw
    if not got:
        return raw
    if isinstance(got, str):
        return got
    try:
        return time_config.format_datetime(got)
    except Exception:
        return raw


def make_entry_nodes(deps) -> Dict[str, Any]:
    async def turn_entry(state: State) -> Dict[str, Any]:
        turn = state.get("turn_no", 0)
        pending = expire(dict(state.get("pending") or {}), turn)
        out: Dict[str, Any] = {**RESET, "pending": pending}

        head = first(pending)
        if not head:
            return out

        answer = read_answer(state.get("user_input", ""), head)
        if answer is None:
            # 不是在回答它：可能是换话题。pending 原样保留，走正常分类。
            return out

        # 时间类回答必须先归一成功，否则不算答案（"嗯"不能当成预约时间）
        if "start_time" in answer:
            normalized = await _normalize_time(answer["start_time"], deps)
            if not _CLOCK.match(str(normalized)):
                return out
            answer["start_time"] = normalized

        source = head.get("source")

        if "__cancel__" in answer:
            # 用户明确放弃：只清 pending，不动已填的槽，整轮到此为止
            out["pending"] = {}
            out["cancelled"] = True
            out["replies"] = [line("归类机器人", "好的，已取消。")]
            return out

        out["pending"] = resolve(pending, head["id"])

        if source == "router":
            # 语义澄清：答案拼回原句，重新理解一次
            out["recheck_text"] = f"{head.get('original_question', '')}，{state.get('user_input', '')}"
            return out

        draft = dict(state.get("draft") or {})
        known = dict(head.get("known") or {})
        merged = {**known, **answer}
        for key, value in merged.items():
            if not key.startswith("__"):
                draft[key] = value
        # 回填的是用户的原始说法（"周六下午3点"），上面已归一过一次
        if "start_time" in merged:
            draft["start_time"] = await _normalize_time(draft.get("start_time"), deps)
        out["draft"] = draft

        intent = "slot" if source == "booking" else "question"
        if "__answer__" in answer:
            intent = "agree_summary" if answer["__answer__"] else "reject_summary"

        out["items"] = [
            {
                "intent": intent,
                "clear": True,
                "source": head.get("source_detail") or "auto",
                "understood": head.get("original_question") or "",
                "fragment": state.get("user_input", ""),
                "slots": {k: v for k, v in answer.items() if not k.startswith("__")},
                "_replayed": True,
            }
        ]
        out["touched_booking"] = source == "booking"
        return out

    def route_entry(state: State) -> str:
        if state.get("cancelled"):
            return "end_turn"
        return "dispatch" if state.get("items") else "split"

    return {"turn_entry": turn_entry, "route_entry": route_entry}
