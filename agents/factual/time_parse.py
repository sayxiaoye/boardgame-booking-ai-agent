"""把「明天13点」解析成确定时刻。不走预约槽位解析。"""

import re
from datetime import datetime
from typing import Optional

from config.time_config import time_config


_CLOCK = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")

# 用户话里有没有"钟点"线索。"今天""明天"只是日期，不能当时刻用。
_CLOCK_HINT = re.compile(
    r"\d{1,2}\s*[:：]\s*\d{1,2}"          # 15:00 / 15：00
    r"|\d{1,2}\s*点"                       # 3点 / 3点半
    r"|\d{1,2}\s*时(?!间)"                 # 3时（排除"3小时"）
    r"|[零一二两三四五六七八九十]{1,3}\s*点"  # 下午三点
)


def has_clock_hint(text: str) -> bool:
    """有没有说到具体的钟点。

    只有日期（"今天""明天""周六"）不算 —— 这类说法应该先追问几点，
    而不是被模型补成 00:00，然后回答"不在营业时间内"。
    """
    return bool(_CLOCK_HINT.search(text or ""))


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
