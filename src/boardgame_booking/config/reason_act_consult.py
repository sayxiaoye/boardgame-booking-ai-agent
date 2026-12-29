"""咨询只读 ReAct 的开关与预算配置（环境变量唯一源，无代码默认值）。

默认关闭：`CONSULT_REASON_ACT` 未开启时不需要预算配置；一旦启用（`1/true/yes/on`），
以下四项必须全部由环境变量提供且为正整数，缺失或非法直接抛 `ValueError`：
- `CONSULT_REASON_ACT_MAX_TOOL_ROUNDS`
- `CONSULT_REASON_ACT_MAX_MODEL_CALLS`
- `CONSULT_REASON_ACT_MAX_TOOL_CALLS_PER_ROUND`
- `CONSULT_REASON_ACT_MAX_CLARIFY_ROUNDS`

不再在代码里提供这些预算的默认数值；运行值与 `.env` / 部署环境变量一致。
"""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class ReasonActBudgets:
    max_tool_rounds: int
    max_model_calls: int
    max_tool_calls_per_round: int
    max_clarify_rounds: int


_BUDGET_ENV = {
    "max_tool_rounds": "CONSULT_REASON_ACT_MAX_TOOL_ROUNDS",
    "max_model_calls": "CONSULT_REASON_ACT_MAX_MODEL_CALLS",
    "max_tool_calls_per_round": "CONSULT_REASON_ACT_MAX_TOOL_CALLS_PER_ROUND",
    "max_clarify_rounds": "CONSULT_REASON_ACT_MAX_CLARIFY_ROUNDS",
}


def enabled() -> bool:
    raw = (os.getenv("CONSULT_REASON_ACT") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _required_positive_int(name: str) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        raise ValueError(f"启用 CONSULT_REASON_ACT 时必须设置环境变量 {name}")
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"环境变量 {name} 必须是正整数：{raw!r}") from exc
    if value <= 0:
        raise ValueError(f"环境变量 {name} 必须是正整数：{raw!r}")
    return value


def load_budgets() -> ReasonActBudgets:
    """读取四项预算；缺失/非法时直接报错，不提供代码默认值。"""
    values = {
        field: _required_positive_int(env_name)
        for field, env_name in _BUDGET_ENV.items()
    }
    return ReasonActBudgets(**values)
