"""营业时间：从知识库那条「营业时间」读，**不写死在代码里**。

为什么不硬编码：营业时间是门店可变的运营参数（换季、节假日、临时调整）。
店长在管理页改一句知识就生效，不用改代码 + 重启 + 让所有人重新拉分支。

为什么不走语义检索：这是**结构化事实**，不是"用户可能怎么问"。
按 `category == "营业时间"` 精确取一条，解析里面唯一的那句时间范围。

解析失败就用默认 12:00–22:00 并打 warning —— 一条写坏的知识不该把整店的档期算错。

**为什么在 domain 而不是 services**：这里住着两个"判断"（解析成什么、读不到用什么默认），
以及一个"知识改了要立刻生效"的策略。`services/` 只做 I/O，判断归 `domain/`。
需要读知识库时通过 `KnowledgeService`（`domain → services`，方向朝下）。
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

_cache: Optional[Tuple[int, int]] = None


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
        from services.knowledge_service import KnowledgeService

        docs = KnowledgeService().search_by_category(CATEGORY)
    except Exception as exc:
        logger.warning("读取营业时间失败：%s", exc)
        return []
    return [doc.get("content") or "" for doc in docs]


def opening_hours() -> Tuple[int, int]:
    """(开门小时, 关门小时)。进程内缓存一次。"""
    global _cache
    if _cache is None:
        for text in _knowledge_texts():
            parsed = _parse(text)
            if parsed:
                _cache = parsed
                logger.info("营业时间取自知识库：%s:00–%s:00", *_cache)
                break
        else:
            logger.warning("知识库里没有可解析的营业时间，暂用默认 %s–%s", *DEFAULT)
            _cache = DEFAULT
    return _cache


def label(open_hour: Optional[int] = None, close_hour: Optional[int] = None) -> str:
    """给人看的那个串，例如 `12:00–22:00`。"""
    if open_hour is None or close_hour is None:
        open_hour, close_hour = opening_hours()
    return f"{open_hour:02d}:00–{close_hour:02d}:00"


def invalidate() -> None:
    """知识改了之后调用。

    **调用点在写操作的那一层**（`api/knowledge.py` 的增删改），不在这里自动挂钩：
    `services/` 不许 import `domain/`，所以缓存失效不能从 `KnowledgeService` 里反向触发。
    守卫测试 `test_knowledge_writes_invalidate_hours` 钉住"谁写谁清"。
    """
    global _cache
    _cache = None
