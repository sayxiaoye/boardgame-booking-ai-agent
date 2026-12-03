"""别人话里的"时间形状"：钟点线索、候选日、机器格式。

只管**从文本里认形状**，不做业务判断：
  · `has_clock_hint` —— 有没有说到具体钟点（"明天"不算，"三点"算）
  · `candidate_days` —— 提到了几个候选日（"今天、明天都行" → 两个，用户在给选项）
  · `CLOCK`          —— 是不是已经是 `2026-12-03 15:00` 这种规范格式

"今天下午5点"到底算不算过去、要不要追问，那是 `draft_policy` / 节点的事。
"""

from __future__ import annotations

import re
from typing import List

# 已经是合法格式（`time_config.format_datetime` 的输出）
CLOCK = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")

# 相对日：长词在前，"大后天"不会被"后天"拆开
_DAY = re.compile(r"大后天|后天|明天|今天")

# 用户话里有没有"钟点"线索。"今天""明天"只是日期，不能当时刻用。
_CLOCK_HINT = re.compile(
    r"\d{1,2}\s*[:：]\s*\d{1,2}"          # 15:00 / 15：00
    r"|\d{1,2}\s*点"                      # 3点 / 3点半
    r"|\d{1,2}\s*时(?!间)"                 # 3时（排除"3小时"）
    r"|[零一二两三四五六七八九十]{1,3}\s*点"  # 下午三点
)


def has_clock_hint(text: str) -> bool:
    """有没有说到具体的钟点。

    只有日期（"今天""明天""周六"）不算 —— 这类说法应该先追问几点，
    而不是被模型补成 00:00，然后回答"不在营业时间内"。
    """
    return bool(_CLOCK_HINT.search(text or ""))


def candidate_days(text: str) -> List[str]:
    """句子里的候选日，按出现顺序去重。

    「今天、明天都行」→ ['今天', '明天']：用户在给选项，不是在给答案。
    「明天下午3点」   → ['明天']：单一候选，照常往下走。
    """
    return list(dict.fromkeys(_DAY.findall(str(text or ""))))
