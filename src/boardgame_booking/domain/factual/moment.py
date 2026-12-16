"""把「明天13点」解析成**确定时刻**（要模型）。

和另外两个时间文件的分工：
  · `graph/parse/time.py`  文本里有没有"钟点"线索 —— 纯正则
  · 本文件                        这句话指的是哪个时刻 —— 要模型
  · `graph/clock.py`        时刻怎么存、怎么读、怎么归一 —— 要时区

`has_clock_hint` 来自 `domain/common/text_rules.py`（"这句话里有没有钟点"是判断，
不是编排层的形状解析）—— 这个文件只负责"要模型的那一步"。
"""

import re
from datetime import datetime
from typing import Optional

from boardgame_booking.domain.common.text_rules import has_clock_hint
from boardgame_booking.config.time_config import time_config


_CLOCK = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")


def build_time_prompt(text: str, now: datetime) -> str:
    current = time_config.format_datetime(now) if now.tzinfo else now.strftime("%Y-%m-%d %H:%M")
    return (
        f"当前北京时间是{current}。\n"
        "从用户的话里提取一个开始时刻。\n"
        "只输出 YYYY-MM-DD HH:MM。无法确定时只输出 UNKNOWN。\n"
        "不要输出其他文字。\n"
        f"用户：{text}"
    )


def parse_moment(text: str, llm, now: Optional[datetime] = None) -> Optional[datetime]:
    current = now or time_config.now()
    # 没有钟点线索就别浪费一次模型调用，直接返回 None（调用方会去追问）
    if not has_clock_hint(text):
        return None
    message = llm.invoke(build_time_prompt(text, current))
    content = message.content if hasattr(message, "content") else str(message)
    if "UNKNOWN" in content.upper():
        return None
    matched = _CLOCK.search(content)
    if not matched:
        return None
    return datetime.strptime(matched.group(), "%Y-%m-%d %H:%M")
