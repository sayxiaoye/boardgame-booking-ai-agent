"""consult ReAct 子图的私有状态与边界返回契约。

- `ReasonActConsultState`：只在子图内部流转（messages / tool_rounds / model_calls / final / pending_ask / trace），
  不与主图 `State` 共享字段 —— 父子状态不同构，所以在 `nodes/consult.py` 里调用编译好的图，
  而不是把子图挂成主图节点。
- `ReasonActConsultResult`：`run_reason_act_consult` 的返回契约（边界转换的唯一出口），
  含 `text / pending_ask / trace / subject_game / kb_diag`，由 `nodes/consult.py` 转成主图的
  pending / replies / diag。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, TypedDict


class ReasonActConsultState(TypedDict, total=False):
    messages: List[Any]
    tool_rounds: int
    model_calls: int
    final: str
    pending_ask: Optional[Dict[str, Any]]
    trace: List[Dict[str, Any]]


class ReasonActConsultResult(TypedDict):
    text: str
    pending_ask: Optional[Dict[str, Any]]
    trace: List[Dict[str, Any]]
    subject_game: Optional[str]
    kb_diag: Dict[str, Any]
