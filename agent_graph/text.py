"""回复文本的小工具。

前端按 `[REPLY][谁]` / `[THOUGHT][谁]` 的标签分段渲染（见 web/templates/index.html），
所以这里统一收口，别在节点里手拼字符串。
"""

from __future__ import annotations

from typing import Any


def line(tag: str, text: str) -> str:
    body = (text or "").strip("\n")
    return f"[REPLY][{tag}]{body}"


def thought(tag: str, text: str) -> str:
    return f"[THOUGHT][{tag}] {text}"


def join_replies(parts, thoughts) -> str:
    """一次回复只产出一个字符串，多段用换行分隔。

    旧代码直接把多个 [REPLY] 拼在一起，前端只能显示第一段 —— 这里顺手修掉。
    """
    blocks = [t for t in (thoughts or []) if t]
    blocks += [p for p in (parts or []) if p]
    return "\n".join(blocks) if blocks else line("归类机器人", "好的。")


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
