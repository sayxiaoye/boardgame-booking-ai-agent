"""业务时刻：当前时间、时间戳解析、把用户说法归一成规范时刻。

**文本形状**的解析（钟点线索、候选日、格式正则）在 `graph/parse/time.py`；
这里只管"要时区、要模型"的那部分。
"""

from __future__ import annotations

import inspect
from datetime import datetime
from typing import Any, Optional

from boardgame_booking.graph.parse.time import CLOCK
from boardgame_booking.config.time_config import time_config


def parse_iso(value: Any) -> Optional[datetime]:
    """把时间戳读成带时区的 datetime；读不出来返回 None。"""
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value))
    except (ValueError, TypeError):
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=time_config.BEIJING_TZ)
    return stamp


def now_iso() -> str:
    """当前时刻，北京时间，秒级 ISO 字符串（可直接 `datetime.fromisoformat`）。"""
    return time_config.now().isoformat(timespec="seconds")


async def normalize_time(raw: Any, deps) -> Any:
    """把"周六下午3点"归一成 "2026-12-05 15:00"。

    两处都要用：入口回答追问（回填），以及预约带写入槽位（用户主动给时间）。
    原来这函数私有在 `nodes/entry.py` 里，只有前者会调，后者把原文直接塞进草稿，
    到 `commit_lookup` 才报"预约时间或时长不完整"。

    归一失败就返回原值，交给下游判断 —— 这里不丢数据。
    """
    text = str(raw or "").strip()
    if not text or CLOCK.match(text):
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
