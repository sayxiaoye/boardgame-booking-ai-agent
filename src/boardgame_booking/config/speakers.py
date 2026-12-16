"""发言协议：把发言人名字变成前端认得的标签前缀。

    [REPLY][谁]     前端按它分段，并把"谁"渲染成小标签
    [THOUGHT][谁]   前端渲染成淡色思考行

为什么单独一个文件：这里是**运行时拼接**（`line(tag, body)` 的 tag 是变量），
而 `constants.py` 只放数据。名字和内容对不上，读的人就得每次想"这个 def 为什么在这儿"。

谁是谁（`SPEAKER_*`）和现成的前缀常量（`REPLY_*` / `THOUGHT_*`）也在这个文件里 ——
一个家族一个文件：名字 → 模板 → 派生前缀，读一遍就懂整套协议。
"""

from __future__ import annotations

# 协议字面量只在这里出现一次。别处判断"这句是不是已经带了标签"用 has_reply_tag()——
# 手写 startswith("[REPLY]") 的话，哪天格式改了，那个地方会**静默**失效
# （前端只渲染能匹配 [REPLY] 的段落，漏标就是一个永远空着的白气泡）。
REPLY_PREFIX = "[REPLY]"
THOUGHT_PREFIX = "[THOUGHT]"


def reply_tag(speaker: str) -> str:
    """`[REPLY][谁]` 前缀。前端靠它分段，并把"谁"渲染成小标签。"""
    return f"[REPLY][{speaker}]"


def thought_tag(speaker: str) -> str:
    """`[THOUGHT][谁]` 前缀，前端渲染成淡色思考行。"""
    return f"[THOUGHT][{speaker}]"


def has_reply_tag(text: str | None) -> bool:
    """这段文本是不是已经带了 `[REPLY]`（领域层有的自带标签，有的只给裸文本）。"""
    return (text or "").lstrip().startswith(REPLY_PREFIX)


# ---------------------------------------------------------------- 发言人
# 前端把 `[REPLY][谁]` 里的"谁"渲染成小标签，所以这几个名字就是用户看到的身份。
# `domain/` 只拼文本、不判断流程，所以直接用下面的前缀常量，别再手写中文字面量。
SPEAKER_ASSISTANT = "桌游助手"   # 入口层：澄清、闲聊、取消
SPEAKER_BOOKING = "预约助手"
SPEAKER_CONSULT = "咨询助手"
SPEAKER_WEATHER = "天气助手"    # 落单后的附言：单独一条，前端另起一只气泡

REPLY_ASSISTANT = reply_tag(SPEAKER_ASSISTANT)
REPLY_BOOKING = reply_tag(SPEAKER_BOOKING)
REPLY_CONSULT = reply_tag(SPEAKER_CONSULT)
REPLY_WEATHER = reply_tag(SPEAKER_WEATHER)
THOUGHT_ASSISTANT = thought_tag(SPEAKER_ASSISTANT)
THOUGHT_BOOKING = thought_tag(SPEAKER_BOOKING)
THOUGHT_CONSULT = thought_tag(SPEAKER_CONSULT)
THOUGHT_WEATHER = thought_tag(SPEAKER_WEATHER)
