"""公共工具层：只读查询工具与通用澄清/执行中间件。

- `readonly.py`：7 个只读查询工具（依赖 deps 注入，不写库）；
- `clarify.py`：通用澄清工具 `ask_user_question` 与参数校验；
- `middleware.py`：与具体业务无关的工具执行、ToolMessage、pending_ask 与追问上限；
- `payload.py`：工具 payload 的 JSON 编码与截断。

具体业务子图按 scope 组合工具并通过 `ToolExecutionMiddleware` 执行，
不要把 consult 的私有状态或提示词放到这一层。
"""

from boardgame_booking.graph.tools.clarify import (
    CLARIFY_MISSING,
    CLARIFY_TOOL_NAME,
    MAX_CLARIFY_ROUNDS,
    build_clarify_tool,
)
from boardgame_booking.graph.tools.middleware import (
    ToolExecutionMiddleware,
    ToolExecutionOutcome,
)
from boardgame_booking.graph.tools.payload import (
    MAX_OBSERVATION_CHARS,
    json_text,
    truncate_observation,
)
from boardgame_booking.graph.tools.readonly import (
    READ_ONLY_TOOL_NAMES,
    build_readonly_tools,
)

ALLOWED_TOOL_NAMES = READ_ONLY_TOOL_NAMES + (CLARIFY_TOOL_NAME,)

__all__ = [
    "ALLOWED_TOOL_NAMES",
    "CLARIFY_MISSING",
    "CLARIFY_TOOL_NAME",
    "MAX_CLARIFY_ROUNDS",
    "MAX_OBSERVATION_CHARS",
    "READ_ONLY_TOOL_NAMES",
    "ToolExecutionMiddleware",
    "ToolExecutionOutcome",
    "build_clarify_tool",
    "build_readonly_tools",
    "json_text",
    "truncate_observation",
]
