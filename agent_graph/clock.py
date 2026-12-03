"""统一的时间戳来源。

草稿和待答问题都要打过期判断，时区必须只有一处定义 —— 用 `config.time_config`
的北京时间，不要用 UTC，也不要各节点自己 `datetime.now()`。
"""

from __future__ import annotations

import inspect
import re
from datetime import datetime
from typing import Any, List, Optional

from config.time_config import time_config

# 已经是合法格式（`time_config.format_datetime` 的输出）
CLOCK = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")

# 相对日：长词在前，"大后天"不会被"后天"拆开
_DAY = re.compile(r"大后天|后天|明天|今天")


def candidate_days(text: str) -> List[str]:
    """句子里的候选日，按出现顺序去重。

    「今天、明天都行」→ ['今天', '明天']：用户在给选项，不是在给答案。
    「明天下午3点」   → ['明天']：单一候选，照常往下走。
    """
    return list(dict.fromkeys(_DAY.findall(str(text or ""))))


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
