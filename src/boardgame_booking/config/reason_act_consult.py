"""咨询只读 ReAct 的开关与步数上限（初定值，不是上线设定）。

默认关闭：先保留确定性 consult 路径；需要试验时在 `.env` 设置
`CONSULT_REASON_ACT=1`，并可用 `CONSULT_REASON_ACT_MAX_STEPS` 控制模型调用上限。
"""

from __future__ import annotations

import os

DEFAULT_MAX_STEPS = 3


def enabled() -> bool:
    raw = (os.getenv("CONSULT_REASON_ACT") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def max_steps() -> int:
    raw = (os.getenv("CONSULT_REASON_ACT_MAX_STEPS") or "").strip()
    if not raw:
        return DEFAULT_MAX_STEPS
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_MAX_STEPS
    if value <= 0:
        return DEFAULT_MAX_STEPS
    return min(value, 10)
