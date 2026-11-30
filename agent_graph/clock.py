"""统一的时间戳来源。

草稿和待答问题都要打过期判断，时区必须只有一处定义 —— 用 `config.time_config`
的北京时间，不要用 UTC，也不要各节点自己 `datetime.now()`。
"""

from __future__ import annotations

from config.time_config import time_config


def now_iso() -> str:
    """当前时刻，北京时间，秒级 ISO 字符串（可直接 `datetime.fromisoformat`）。"""
    return time_config.now().isoformat(timespec="seconds")
