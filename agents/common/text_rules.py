"""跨域共用的文本判断。

规则：**同一句话的判断，不要放在谁的领域里。**

`is_status_question`（"我的预约到哪一步了"）本来住在 `agents/appointment/message_builder.py`，
于是 `agents/factual`（咨询）为了判断"这是不是在查进度"，必须 import 预约域 ——
两个平级的领域互相引用，谁先改谁就得先读对方。

搬到 `agents/common/` 之后：两边都依赖公共件，没有谁依赖谁。
真正的领域能力（比如生成进度文案）仍然留在各自域里。
"""

from __future__ import annotations

# 明确的"发起预约"说法：出现它们且没提"状态"时，就不是在查进度。
_NEW_BOOKING_MARKERS = ("我要预约", "帮我预约", "想预约", "预约一场", "帮我约")

_STATUS_MARKERS = (
    "预约状态",
    "当前预约",
    "我的预约",
    "预约进度",
    "查预约",
    "预约了吗",
    "约了什么",
    "有没有预约",
    "约好了吗",
    "我约到哪了",
    "约到哪了",
)


def is_status_question(text: str) -> bool:
    """判断用户是在查当前预约，而不是在发起新预约。

    先排除"我要预约…"这类发起动作（除非同时提到"状态"），再看进度类说法。
    """
    normalized = (text or "").strip().replace(" ", "")
    if not normalized:
        return False
    if any(item in normalized for item in _NEW_BOOKING_MARKERS) and "状态" not in normalized:
        return False
    return any(item in normalized for item in _STATUS_MARKERS)
