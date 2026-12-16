"""回复文本的小工具。

前端按 `[REPLY][谁]` / `[THOUGHT][谁]` 的标签分段渲染（见 web/templates/index.html），
所以这里统一收口，别在节点里手拼字符串。
"""

from __future__ import annotations

from typing import Any

from boardgame_booking.domain.common.values import is_known
from boardgame_booking.config.host_types import host_type_label
from boardgame_booking.config.speakers import SPEAKER_ASSISTANT, has_reply_tag, reply_tag
from boardgame_booking.config.time_config import time_config


def known_slots_note(draft: Any) -> str:
    """回显已收下的槽位。

    追问如果一字不差地重复上一句，用户无法判断信息有没有被记住。
    先报一遍"已记下什么"，再问缺的。
    """
    draft = draft or {}
    bits = []
    if is_known(draft.get("game")):
        bits.append(f"《{draft['game']}》")
    if is_known(draft.get("player_count")):
        bits.append(f"{draft['player_count']}人")
    if is_known(draft.get("start_time")):
        # 草稿里存的是 "2026-12-05 15:00"；念给用户听要人话
        bits.append(time_config.format_display(draft["start_time"]))
    if is_known(draft.get("duration")):
        bits.append(str(draft["duration"]))
    if is_known(draft.get("host_name")):
        bits.append(str(draft["host_name"]))
    elif is_known(draft.get("host_type")):
        bits.append(host_type_label(draft["host_type"]))
    return f"已记下：{'、'.join(bits)}。" if bits else ""


def line(tag: str, text: str) -> str:
    body = (text or "").strip("\n")
    return f"{reply_tag(tag)}{body}"


def ensure_line(tag: str, text: str) -> str:
    """已经带 `[REPLY]` 的原样返回，裸文本补上标签。

    领域层有两种返回：`FactualResponder` 自带标签，`ResponseGenerator.generate_response`
    只给裸文本。前端只渲染能匹配 `[REPLY]` 的段落，漏标就是**一个永远空着的白气泡**。
    """
    body = (text or "").strip()
    if not body:
        return ""
    return body if has_reply_tag(body) else line(tag, body)


def join_replies(parts, thoughts) -> str:
    """一次回复只产出一个字符串，多段用换行分隔。

    旧代码直接把多个 [REPLY] 拼在一起，前端只能显示第一段 —— 这里顺手修掉。
    """
    blocks = [t for t in (thoughts or []) if t]
    blocks += [p for p in (parts or []) if p]
    return "\n".join(blocks) if blocks else line(SPEAKER_ASSISTANT, "好的。")


def push(state: Any, *items) -> list:
    """把本回合的回复追加进去。

    `replies` 故意不加 operator.add reducer —— 那样就没法在新回合清空。
    统一用"读旧列表 + 追加"，谁都不会覆盖谁。
    """
    current = list(state.get("replies") or [])
    current.extend(i for i in items if i)
    return current


def push_thought(state: Any, *items) -> list:
    current = list(state.get("thoughts") or [])
    current.extend(i for i in items if i)
    return current
