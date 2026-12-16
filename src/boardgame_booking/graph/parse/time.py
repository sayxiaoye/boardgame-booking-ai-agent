"""别人话里的"时间形状"：钟点线索、候选日、机器格式。

只管**从文本里认形状**，不做业务判断：
  · `candidate_days` —— 提到了几个候选日（"今天、明天都行" → 两个，用户在给选项）
  · `CLOCK`          —— 是不是已经是 `2026-12-03 15:00` 这种规范格式

"有没有说到钟点"（`has_clock_hint`）住在 `domain/common/text_rules.py` ——
那是"这句话里有没有某一类东西"的判断，和被编排层独占的"形状解析"不是一回事。

"今天下午5点"到底算不算过去、要不要追问，那是 `draft_policy` / 节点的事。
"""

from __future__ import annotations

import re
from typing import List

# 已经是合法格式（`time_config.format_datetime` 的输出）
CLOCK = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")

# 相对日：长词在前，"大后天"不会被"后天"拆开
_DAY = re.compile(r"大后天|后天|明天|今天")

def candidate_days(text: str) -> List[str]:
    """句子里的候选日，按出现顺序去重。

    「今天、明天都行」→ ['今天', '明天']：用户在给选项，不是在给答案。
    「明天下午3点」   → ['明天']：单一候选，照常往下走。
    """
    return list(dict.fromkeys(_DAY.findall(str(text or ""))))
