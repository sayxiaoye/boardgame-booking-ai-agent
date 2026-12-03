"""发言协议：把发言人名字变成前端认得的标签前缀。

    [REPLY][谁]     前端按它分段，并把"谁"渲染成小标签
    [THOUGHT][谁]   前端渲染成淡色思考行

为什么单独一个文件：这里是**运行时拼接**（`line(tag, body)` 的 tag 是变量），
而 `constants.py` 只放数据。名字和内容对不上，读的人就得每次想"这个 def 为什么在这儿"。

哪几位发言人（SPEAKER_*）和现成的前缀常量（REPLY_* / THOUGHT_*）仍然在
`config/constants.py` —— 它们是值，通过调用这两个函数生成。
"""

from __future__ import annotations


def reply_tag(speaker: str) -> str:
    """`[REPLY][谁]` 前缀。前端靠它分段，并把"谁"渲染成小标签。"""
    return f"[REPLY][{speaker}]"


def thought_tag(speaker: str) -> str:
    """`[THOUGHT][谁]` 前缀，前端渲染成淡色思考行。"""
    return f"[THOUGHT][{speaker}]"
