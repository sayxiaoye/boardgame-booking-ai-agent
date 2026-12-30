"""consult 只读 ReAct 子图（由 `graph/nodes/consult.py` 在模型支持 bind_tools 时调用）。

模块按「变更理由」拆三块（公共工具层在 `graph/tools/`）：

    state.py    私有状态 `ReasonActConsultState` + 边界返回契约 `ReasonActConsultResult`
    prompts.py  Policy 面：system / user 提示词文本
    graph.py    Loop 面：call_model / run_tools 节点、路由、编译与 runner

对外只认这里的门面：`nodes/consult.py` 与测试都从包导入，不直接摸内部模块。
"""

from boardgame_booking.graph.subgraphs.consult_reason_act.graph import (
    build_reason_act_consult_graph,
    build_reason_act_consult_tools,
    reason_act_kb_diag,
    resolve_subject_game,
    run_reason_act_consult,
)
from boardgame_booking.graph.subgraphs.consult_reason_act.state import (
    ReasonActConsultResult,
    ReasonActConsultState,
)
from boardgame_booking.graph.tools import (
    ALLOWED_TOOL_NAMES,
    CLARIFY_TOOL_NAME,
    READ_ONLY_TOOL_NAMES,
)

__all__ = [
    "ALLOWED_TOOL_NAMES",
    "CLARIFY_TOOL_NAME",
    "READ_ONLY_TOOL_NAMES",
    "ReasonActConsultResult",
    "ReasonActConsultState",
    "build_reason_act_consult_graph",
    "build_reason_act_consult_tools",
    "reason_act_kb_diag",
    "resolve_subject_game",
    "run_reason_act_consult",
]
