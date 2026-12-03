"""咨询回复的**文案层**（wording）：只说"怎么把算好的值写成一句话"。

这里不查库、不调服务、不看模型 —— 输入是已经算好的值（时刻、名单、排班区间），
输出是一句给人看的话。顺序规则见 `docs/reply-style.md`：

  · 问答：**结论先行**（先"有/明天 15:00"，再补限定）
  · 追问：一次只问一件
  · 拒绝 / 冲突：不行 + 为什么 + 出路

为什么不留在 `responder.py` 里：那边要取数、要分派，改一句话得先翻过三个查询函数；
文案是最常改的东西，应该单独一个文件。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from config.constants import host_type_label, REPLY_CONSULT
from services import store_hours


# --------------------------------------------------------------------------- 固定话术

ASK_TIME = f"{REPLY_CONSULT}请问要查哪一天、几点？"
ASK_HOST = f"{REPLY_CONSULT}请问要查哪一位主持人？"
UNKNOWN_HOST = f"{REPLY_CONSULT}抱歉，没有找到这位主持人。"
UNKNOWN_GAME = f"{REPLY_CONSULT}抱歉，目录里没有这款游戏，我不能确定人数或时长。"


def reply(text: str) -> str:
    """咨询域的统一前缀。"""
    return f"{REPLY_CONSULT}{text}"


# --------------------------------------------------------------------------- 小工具


def clock(value: datetime) -> str:
    return value.strftime("%H:%M")


def ranges(intervals: Iterable[tuple]) -> str:
    return "、".join(f"{clock(start)}–{clock(end)}" for start, end in intervals)


def type_labels(host_types: Optional[List[str]]) -> str:
    return "、".join(label for label in (host_type_label(i) for i in host_types or []) if label)


# --------------------------------------------------------------------------- 某位主持人 · 某个时刻


def moment_closed(when: str, name: str, hours: Optional[str] = None) -> str:
    return f"{when} 不在营业时间 {hours or store_hours.label()} 内，{name}这个时刻没有空。"


def moment_free(when: str, name: str, busy: str) -> str:
    """时间前置：读者第一眼要看到"说的是几点"，主语放后面。"""
    return f"{when}，{name}有空。当天忙碌时段：{busy}。"


def moment_busy(when: str, name: str, start: datetime, end: datetime, busy: str) -> str:
    return f"{when}，{name}没空，重叠排班是 {clock(start)}–{clock(end)}。当天忙碌时段：{busy}。"


def day_closed(date_text: str, name: str) -> str:
    return f"{date_text}，{name}在营业时间内没有空档。"


def day_windows(date_text: str, name: str, windows_text: str) -> str:
    return f"{date_text}，{name}的空档是 {windows_text}。"


# --------------------------------------------------------------------------- 谁有空


def who_closed(when: str, hours: Optional[str] = None) -> str:
    return f"{when}不在营业时间 {hours or store_hours.label()} 内，这个时刻没有空。"


def who_none(when: str) -> str:
    return f"{when}没有主持人有空。"


def who_free(when: str, names: List[str]) -> str:
    return f"{when}有空的主持人：{'、'.join(names)}。"


# --------------------------------------------------------------------------- 主持人档案


def profile_specialty(name: str, specialty: str) -> str:
    return f"{name}的专长是{specialty}。"


def profile_gender(name: str, gender: str) -> str:
    return f"{name}的性别是{gender}。"


def profile_types(name: str, types: str) -> str:
    return f"{name}的主持类型是{types}。"


def profile_all(name: str, gender: str, types: str, specialty: str) -> str:
    return f"{name}，{gender}，主持类型：{types}。专长：{specialty}。"


def host_list(hosts: List[Dict[str, Any]]) -> str:
    if not hosts:
        return "现在没有主持人档案。"
    body = "、".join(
        f"{host['name']}（{type_labels(host.get('host_types')) or '未填写'}）" for host in hosts
    )
    return f"店里有{len(hosts)}位主持人：{body}。"


# --------------------------------------------------------------------------- 游戏


def game_fields_many(games: List[Dict[str, Any]], exists: bool = False) -> str:
    """一句话提了多款：每款一行。

    `exists=True` 时每行前面加「有，」—— 这是"问答结论先行"里的那个结论，
    属于文案，不该留在分派分支里。
    """
    prefix = "有，" if exists else ""
    return "\n".join(prefix + game_fields(game) for game in games)


def game_fields(game: Dict[str, Any]) -> str:
    allowed = type_labels(game.get("allowed_host_types")) or "未填写"
    hosting = "需要主持" if game.get("needs_host") else "可以不安排主持"
    return (
        f"《{game['name']}》适合 {game['min_players']}–{game['max_players']} 人，"
        f"建议时长 {game['duration_min']} 分钟，{hosting}。可选主持：{allowed}。"
    )
