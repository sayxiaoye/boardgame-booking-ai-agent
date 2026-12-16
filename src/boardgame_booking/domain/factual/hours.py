"""营业时间：从知识库那条「营业时间」读，**不写死在代码里**。

为什么不硬编码：营业时间是门店可变的运营参数（换季、节假日、临时调整）。
店长在管理页改一句知识就生效，不用改代码 + 重启 + 让所有人重新拉分支。

为什么不走语义检索：这是**结构化事实**，不是"用户可能怎么问"。
按 `category == "营业时间"` 精确取一条，解析里面唯一的那句时间范围。

解析失败就用默认 12:00–22:00 并打 warning —— 一条写坏的知识不该把整店的档期算错。

**为什么在 domain 而不是 services**：这里住着两个"判断"（解析成什么、读不到用什么默认）。
`services/` 只做 I/O，判断归 `domain/`。需要读知识库时通过 `KnowledgeService`（方向朝下）。

**为什么没有缓存**：这里曾经有一份进程内缓存 + `invalidate()`，靠 API 写接口记得调。
实测一次 `search_by_category` 只要 **0.45 ms**（按分类精确查，不走向量），
而缓存要配一整套失效机制（知识可能被另一个进程、脚本或后台任务改），维护成本远大于收益。
缓存的第一原则是"重建成本 ≫ 失效风险成本" —— 这里不成立，所以直接每次现算。
"""

from __future__ import annotations

import logging
import re
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)

CATEGORY = "营业时间"
DEFAULT = (12, 22)

# "12:00 到 22:00" / "12:00–22:00" / "9:30至21:00" / "12 点到 22 点"
_RANGE = re.compile(
    r"(\d{1,2})\s*(?:[:：]\s*(\d{2}))?\s*(?:点)?\s*"
    r"(?:到|至|–|—|－|-|~|〜)\s*"
    r"(\d{1,2})\s*(?:[:：]\s*(\d{2}))?\s*(?:点)?"
)

def _parse(text: str) -> Optional[Tuple[int, int]]:
    match = _RANGE.search(text or "")
    if not match:
        return None
    open_hour, _, close_hour, _ = match.groups()
    start, end = int(open_hour), int(close_hour)
    if not (0 <= start < end <= 24):
        return None
    return start, end


def _knowledge_texts() -> List[str]:
    """取「营业时间」这一类下的所有正文。库读不了不能影响主流程。"""
    try:
        from boardgame_booking.services import provider

        docs = provider.knowledge().search_by_category(CATEGORY)
    except Exception as exc:
        logger.warning("读取营业时间失败：%s", exc)
        return []
    return [doc.get("content") or "" for doc in docs]


def opening_hours() -> Tuple[int, int]:
    """(开门小时, 关门小时)。每次现查（0.45 ms），不做缓存。"""
    for text in _knowledge_texts():
        parsed = _parse(text)
        if parsed:
            logger.debug("营业时间取自知识库：%s:00–%s:00", *parsed)
            return parsed
    logger.warning("知识库里没有可解析的营业时间，暂用默认 %s–%s", *DEFAULT)
    return DEFAULT


def label(open_hour: Optional[int] = None, close_hour: Optional[int] = None) -> str:
    """给人看的那个串，例如 `12:00–22:00`。"""
    if open_hour is None or close_hour is None:
        open_hour, close_hour = opening_hours()
    return f"{open_hour:02d}:00–{close_hour:02d}:00"
