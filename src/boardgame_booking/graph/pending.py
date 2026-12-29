"""PendingQuestion 的读写原语。

规则只有一条：**没人显式 resolve / cancel / expire，就别动它。**
"每回合顺手清理一下"正是旧代码弄丢上下文的那一下。
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from boardgame_booking.graph.clock import now_iso, parse_iso
from boardgame_booking.graph.state import PendingQuestion
from boardgame_booking.config.time_config import time_config

# 问题也有保质期。**主判据是轮次，时间只做硬上限。**
#
#   轮次代理的是"用户在这句话之前岔开几次" —— 岔开越多，越不是在回答那个问题。
#   时间不是主判据：用户很可能问一句就去忙，三小时后回来接着说，
#   15 分钟就过期会把整段上下文砍断（回来那句变成没有上下文的新句子）。
#
#   但时间需要一个上限：半年后回来一句「好」不该被当成对当年问题的回答。
#   24 小时与草稿的上限同源，只当保险丝，不当判据。
PENDING_TTL_TURNS = {"yes_no": 2}          # 摘要确认离写库最近，只给 2 轮
PENDING_TTL_TURNS_DEFAULT = 6
PENDING_MAX_AGE = timedelta(hours=24)

_YES = ("是", "对", "好", "可以", "行", "嗯", "确认", "没问题", "要", "ok", "yes")
_NO = ("不", "别", "不用", "不是", "取消", "算了", "拒绝", "不要", "no")
# 看起来像"新问题"而不是"回答"，就绝不能拿去填槽
_QUESTION_HINTS = ("吗", "多少", "怎么", "什么", "哪一位", "地址", "收费", "开门", "介绍")
_VAGUE_ANSWERS = (
    "不知道", "不清楚", "不确定", "随便", "都行", "都可以",
    "无所谓", "你定", "没想好", "没意见", "看着办",
)
CLARIFY_FALLBACK_TEXT = "信息不足，暂时无法继续。请补充更具体的信息，或直接致电门店确认。"


def looks_like_vague_answer(text: str) -> bool:
    """用户回复是否属于「不知道 / 随便」这类无信息量答案。"""
    cleaned = re.sub(r"[?？!！。，,、\s]+", "", str(text or "").strip())
    if not cleaned or len(cleaned) > 8:
        return False
    return any(word in cleaned for word in _VAGUE_ANSWERS)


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
    clarify_round: int = 0,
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
        asked_at=now_iso(),
        text=text,
        source_detail=source_detail,
        clarify_round=int(clarify_round or 0),
    )


def first(pending: Dict[str, PendingQuestion]) -> Optional[PendingQuestion]:
    for item in pending.values():
        return item
    return None


def resolve(pending: Dict[str, PendingQuestion], pq_id: str) -> Dict[str, PendingQuestion]:
    return {k: v for k, v in pending.items() if k != pq_id}


def upsert(
    pending: Dict[str, PendingQuestion],
    pq: PendingQuestion,
    drop_sources: tuple = (),
) -> Dict[str, PendingQuestion]:
    """放入一条新追问，并丢掉同类的旧追问。

    为什么必须替换而不能追加：同一件事的追问是"最新一次问法"，
    旧的答案位置早就失效了。堆着不删，`first()` 会取到过期的那条，
    答案就会被塞进错误的槽（真机出现过："3个小时" 被写成了游戏名）。
    """
    kept = {k: v for k, v in pending.items() if v.get("source") not in drop_sources}
    if pq.get("id"):
        kept[pq["id"]] = pq
    return kept


def expire(
    pending: Dict[str, PendingQuestion],
    turn_no: int,
    now: Optional[datetime] = None,
) -> Dict[str, PendingQuestion]:
    """摘掉过期的问题。

    两道闸，**轮次为主**：
      · 轮次：`turn_no - asked_turn` 超过该类型的上限（yes_no 只给 2 轮，其余 6 轮）
      · 时间：间隔超过 24 小时（保险丝，防"很久以后回一句好"）

    缺字段的老数据不动它 —— 宁可多问一次，也别把上下文扔掉。
    """
    current = now or time_config.now()
    kept: Dict[str, PendingQuestion] = {}
    for key, pq in (pending or {}).items():
        pq = pq or {}
        asked = parse_iso(pq.get("asked_at"))
        if asked is not None and current - asked > PENDING_MAX_AGE:
            continue
        ttl = PENDING_TTL_TURNS.get(str(pq.get("expected")), PENDING_TTL_TURNS_DEFAULT)
        if pq.get("asked_turn") is not None and turn_no - int(pq["asked_turn"]) > ttl:
            continue
        kept[key] = pq
    return kept


def read_answer(text: str, pq: PendingQuestion) -> Optional[Dict[str, Any]]:
    """把用户这一句按 expected 解析成槽位增量。

    返回 None 表示"这句不是在回答它"（用户换话题了），此时 pending 必须原样保留。
    """
    raw = (text or "").strip()
    if not raw:
        return None

    expected = pq.get("expected", "free_text")

    # 「取消哪一个预约」的候选选择不在这里解析：
    # 既不是槽位值，也不能被下面的 `looks_like_cancel` 吞成"取消本次填写"
    # （"取消第一个"含"取消"，词表短路会把它判成放弃）。交给 NLU 输出 cancel_targets。
    if (pq.get("known") or {}).get("cancel_ids"):
        return None

    if expected == "yes_no":
        head = raw[:6].lower()
        if any(w in head for w in _NO):
            return {"__answer__": False}
        if any(w in head for w in _YES):
            return {"__answer__": True}
        return None

    if expected == "resume_or_new":
        # 只回答"接着上次那单，还是重新开"这一个问题
        head = raw[:8]
        # 「放弃」是用户最常说的一个，以前不在表里 —— 答案被当成"没在回答"，
        # 于是守卫下一轮又问了一遍同样的问题。
        negative = any(
            word in head
            for word in (
                "重新", "重来", "新的", "另一", "换一", "换个", "不", "算了", "清空",
                "放弃", "不要", "不用", "取消", "清掉", "删掉", "算了",
            )
        )
        positive = any(word in head for word in ("接着", "继续", "还是", "就它", "要", "好", "是", "对", "嗯"))
        if negative:
            return {"__resume__": False}
        if positive:
            return {"__resume__": True}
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
            # 只认阿拉伯数字：这个形态没有歧义，也不需要理解语言。
            # 中文写法（一个人 / 两个人 / 仨人 / 五个人）**一律不猜** ——
            # NLU 认得出（实测「仨人」→3），认不出就交给下游 parse_player_count 返回 None、
            # 由流程追问。曾经只特判 1 和 2，结果是"2 能过、3 不能过"，
            # 不是因为 3 少见，是因为有人先写了 1 和 2。
            digits = re.findall(r"\d+", raw)
            if digits:
                value = int(digits[0])
        return {slot: value}

    return {"__text__": raw}
