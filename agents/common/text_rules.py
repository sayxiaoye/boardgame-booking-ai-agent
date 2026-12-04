"""跨域共用的文本判断。

规则：**同一句话的判断，不要放在谁的领域里。**

`is_status_question`（"我的预约到哪一步了"）本来住在 `agents/appointment/message_builder.py`，
于是 `agents/factual`（咨询）为了判断"这是不是在查进度"，必须 import 预约域 ——
两个平级的领域互相引用，谁先改谁就得先读对方。

搬到 `agents/common/` 之后：两边都依赖公共件，没有谁依赖谁。
真正的领域能力（比如生成进度文案）仍然留在各自域里。
"""

from __future__ import annotations

import re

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


# 用户话里有没有"钟点"线索。"今天""明天"只是日期，不能当时刻用。
_CLOCK_HINT = re.compile(
    r"\d{1,2}\s*[:：]\s*\d{1,2}"          # 15:00 / 15：00
    r"|\d{1,2}\s*点"                      # 3点 / 3点半
    r"|\d{1,2}\s*时(?!间)"                 # 3时（排除"3小时"）
    r"|[零一二两三四五六七八九十]{1,3}\s*点"  # 下午三点
)


def has_clock_hint(text: str | None) -> bool:
    """这句话里有没有说到**具体的钟点**。

    只有日期（"今天""明天""周六"）不算 —— 这类说法应该先追问几点，
    而不是被模型补成 00:00，然后回答"不在营业时间内"。

    住在 `text_rules` 而不是 `agent_graph/parse/`：它是"这句话里有没有某一类东西"，
    和 `is_status_question` 同一族；而 `parse/` 在编排层，领域层不该反向依赖它。
    """
    return bool(_CLOCK_HINT.search(text or ""))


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
