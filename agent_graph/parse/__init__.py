"""把用户话里的"时间和数量"解析成结构化值。**只做解析，不判业务。**

以前这三件事分散在三个地方，各写一套正则：

    agent_graph/duration.py           时长
    agent_graph/clock.py              日/时刻（`CLOCK` `candidate_days`）
    agents/factual/moment.py      钟点线索（`has_clock_hint`）

改一处漏一处（"1.5" 当子串、11.5 小时被判 90 分钟、"一个半小时" 被吞成 30 分钟），
根因都是**没有统一的"边界"概念**。现在它们住在这里，共用 `numbers` 这一份中文数字工具。

    numbers.py   中文数字 → 阿拉伯（只替换紧挨单位的）
    duration.py  时长
    time.py      钟点线索 / 候选日 / 规范格式

**不属于这里**的：`clock.now_iso/parse_iso/normalize_time`（要时区、要模型）、
`moment.parse_moment`（要模型）。那些是"业务时刻"，不是"文本形状"。
"""

from agent_graph.parse.duration import normalize_duration
from agent_graph.parse.time import CLOCK, candidate_days, has_clock_hint

__all__ = ["normalize_duration", "CLOCK", "candidate_days", "has_clock_hint"]
