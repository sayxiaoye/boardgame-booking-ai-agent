"""草稿过期策略（纯函数，不碰 IO，方便单测）。

阈值是**初定值**，依据是「桌游预约的思考中断通常几分钟内结束」这一假设。
上线前要用真实会话间隔重新标定，见 docs/draft-lifecycle.md §10.1。

一句话规则（**只看"距离上次沟通多久"**，不看日历）：
  · 30 分钟内      —— 静默续用（用户可能只是去问了朋友）
  · 30 分钟 ~ 24h  —— 整单确认，问一句要不要接着上次那单
  · 超过 24h       —— 直接作废，不问
  · 时间槽已经过去 —— 无条件作废，问也没有意义

为什么不再按"跨天"作废：23:19 建好的草稿，00:04 回来只隔 45 分钟，
按日历却成了"另一单"，草稿被静默清掉 —— 用户看到的是"我说的话它不记得了"。
间隔本身已经由 24 小时兜住，日历不该再当第二道判据。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, Optional

from config.constants import host_type_label, is_known
from config.time_config import time_config

QUIET_RESUME = timedelta(minutes=30)
DROP_AFTER = timedelta(hours=24)

OK = "ok"
ASK = "ask"
DROP = "drop"

_SLOT_KEYS = (
    "game",
    "player_count",
    "start_time",
    "duration",
    "host_name",
    "host_type",
)


def parse_iso(value: Any) -> Optional[datetime]:
    """把时间戳读成带时区的 datetime；读不出来返回 None。"""
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=time_config.BEIJING_TZ)
    return stamp


def has_content(draft: Optional[Dict[str, Any]]) -> bool:
    draft = draft or {}
    return any(is_known(draft.get(key)) for key in _SLOT_KEYS)


def decide(draft: Dict[str, Any], now: datetime) -> str:
    """这份草稿该怎么处理：ok / ask / drop。"""
    if not has_content(draft):
        return OK

    stamp = parse_iso((draft or {}).get("updated_at"))
    if stamp is None:
        # 老数据没有时间戳：不动它，等下次真正写槽时自然带上
        return OK

    age = now - stamp
    if age < timedelta(0):
        return OK                      # 时钟异常，别乱清
    if age >= DROP_AFTER:
        return DROP
    if age >= QUIET_RESUME:
        return ASK
    return OK


def start_time_passed(draft: Dict[str, Any], now: datetime) -> bool:
    """草稿里的开局时间是不是已经过去了。"""
    raw = (draft or {}).get("start_time")
    if not is_known(raw):
        return False
    stamp = time_config.parse_datetime(str(raw))
    if stamp is None:
        return False
    return stamp <= now


def describe(draft: Dict[str, Any]) -> str:
    """把草稿说成一句话，用于整单确认。

    「《卡卡颂》3 人」连在一起读，其余用逗号隔开 —— 中文里顿号接数字很别扭。
    """
    draft = draft or {}
    parts = []

    head = ""
    if is_known(draft.get("game")):
        head = f"《{draft['game']}》"
    if is_known(draft.get("player_count")):
        head += f"{draft['player_count']} 人"
    if head:
        parts.append(head)

    if is_known(draft.get("start_time")):
        parts.append(str(draft["start_time"]))
    if is_known(draft.get("duration")):
        parts.append(str(draft["duration"]))
    if is_known(draft.get("host_name")):
        parts.append(str(draft["host_name"]))
    elif is_known(draft.get("host_type")):
        parts.append(host_type_label(draft["host_type"]))
    return "，".join(parts)
