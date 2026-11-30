"""PendingQuestion 的读写原语。

规则只有一条：**没人显式 resolve / cancel / expire，就别动它。**
"每回合顺手清理一下"正是旧代码弄丢上下文的那一下。
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Dict, List, Optional

from agent_graph.state import PendingQuestion

DEFAULT_TTL_TURNS = 6

_YES = ("是", "对", "好", "可以", "行", "嗯", "确认", "没问题", "要", "ok", "yes")
_NO = ("不", "别", "不用", "不是", "取消", "算了", "拒绝", "不要", "no")
# 看起来像"新问题"而不是"回答"，就绝不能拿去填槽
_QUESTION_HINTS = ("吗", "多少", "怎么", "什么", "哪一位", "地址", "收费", "开门", "介绍")


def looks_like_new_intent(text: str) -> bool:
    raw = text.strip()
    if raw.endswith(("？", "?")):
        return True
    return any(hint in raw for hint in _QUESTION_HINTS)


def looks_like_cancel(text: str) -> bool:
    raw = text.strip()
    return len(raw) <= 6 and any(word in raw for word in _NO)


def new_pending(
    *,
    source: str,
    original_question: str,
    missing: List[str],
    expected: str,
    turn: int,
    text: str,
    fragment_id: str = "f0",
    known: Optional[Dict[str, Any]] = None,
    source_detail: Optional[str] = None,
) -> PendingQuestion:
    return PendingQuestion(
        id=uuid.uuid4().hex[:8],
        source=source,  # type: ignore[arg-type]
        fragment_id=fragment_id,
        original_question=original_question,
        known=dict(known or {}),
        missing=list(missing),
        expected=expected,  # type: ignore[arg-type]
        asked_turn=turn,
        text=text,
        source_detail=source_detail,
    )


def first(pending: Dict[str, PendingQuestion]) -> Optional[PendingQuestion]:
    for item in pending.values():
        return item
    return None


def resolve(pending: Dict[str, PendingQuestion], pq_id: str) -> Dict[str, PendingQuestion]:
    return {k: v for k, v in pending.items() if k != pq_id}


def expire(pending: Dict[str, PendingQuestion], turn_no: int, ttl: int = DEFAULT_TTL_TURNS) -> Dict[str, PendingQuestion]:
    return {k: v for k, v in pending.items() if turn_no - v.get("asked_turn", 0) <= ttl}


def read_answer(text: str, pq: PendingQuestion) -> Optional[Dict[str, Any]]:
    """把用户这一句按 expected 解析成槽位增量。

    返回 None 表示"这句不是在回答它"（用户换话题了），此时 pending 必须原样保留。
    """
    raw = (text or "").strip()
    if not raw:
        return None

    expected = pq.get("expected", "free_text")

    if expected == "yes_no":
        head = raw[:6].lower()
        if any(w in head for w in _NO):
            return {"__answer__": False}
        if any(w in head for w in _YES):
            return {"__answer__": True}
        return None

    # 取消优先于"当槽值"
    if looks_like_cancel(raw):
        return {"__cancel__": True}

    if expected == "choice":
        return {"__choice__": raw}

    if expected == "slot_value":
        if looks_like_new_intent(raw):
            return None
        slot = (pq.get("missing") or ["value"])[0]
        value: Any = raw
        if slot == "player_count":
            digits = re.findall(r"\d+", raw)
            if digits:
                value = int(digits[0])
            elif "一个人" in raw or "单人" in raw:
                value = 1
            elif "两" in raw or "俩" in raw:
                value = 2
        return {slot: value}

    return {"__text__": raw}
