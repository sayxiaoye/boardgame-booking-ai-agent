"""营业时间：从知识库那一条「营业时间」读，**不写死在代码里**。

为什么不硬编码：营业时间是门店可变的运营参数（换季、节假日、临时调整）。
店长在管理页改一句知识就生效，不用改代码 + 重启 + 让所有人重新拉分支。

为什么不走语义检索：这是**结构化事实**，不是"用户可能怎么问"。
按 `category == "营业时间"` 精确取一条，解析里面唯一的那句时间范围。

解析失败就用默认 12:00–22:00 并打 warning —— 一条写坏的知识不该把整店的档期算错。
"""

from __future__ import annotations

import logging
import re
from typing import Optional, Tuple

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


def _read_from_kb() -> Optional[Tuple[int, int]]:
    try:
        from db.db_router import DatabaseRouter

        docs = DatabaseRouter().knowledge.search_documents_by_category(CATEGORY)
    except Exception as exc:  # 库读不了不能影响主流程
        logger.warning("读取营业时间失败：%s", exc)
        return None
    for doc in docs:
        parsed = _parse(doc.get("content") or "")
        if parsed:
            return parsed
    return None


def opening_hours() -> Tuple[int, int]:
    """(开门小时, 关门小时)。进程内缓存一次。"""
    global _cache
    if _cache is None:
        _cache = _read_from_kb()
        if _cache is None:
            logger.warning("知识库里没有可解析的营业时间，暂用默认 %s–%s", *DEFAULT)
            _cache = DEFAULT
        else:
            logger.info("营业时间取自知识库：%s:00–%s:00", *_cache)
    return _cache


def label(open_hour: Optional[int] = None, close_hour: Optional[int] = None) -> str:
    """给人看的那个串，例如 `12:00–22:00`。"""
    if open_hour is None or close_hour is None:
        open_hour, close_hour = opening_hours()
    return f"{open_hour:02d}:00–{close_hour:02d}:00"


def invalidate() -> None:
    """知识改了之后调用（目前没有写入口，管理页以后加）。"""
    global _cache
    _cache = None
