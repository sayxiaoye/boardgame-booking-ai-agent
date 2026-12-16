"""graph —— LangGraph 版 Agent 层。

这个包不重复实现任何领域逻辑：
  · 槽位校验、查档、落单、知识库检索、文案    → 复用 domain/ 下已有实现
  · 这里只负责：状态契约、路由、跨回合续接、副作用编排

入口：
    from boardgame_booking.graph import build_app, build_live_deps
"""

from boardgame_booking.graph.graph import (
    build_app,
    close_checkpointer,
    conv_thread_id,
    memory_checkpointer,
    open_sqlite_checkpointer,
)
from boardgame_booking.graph.ports import Deps, build_live_deps
from boardgame_booking.graph.state import Booking, PendingQuestion, State

__all__ = [
    "State",
    "Booking",
    "PendingQuestion",
    "Deps",
    "build_app",
    "build_live_deps",
    "conv_thread_id",
    "memory_checkpointer",
    "open_sqlite_checkpointer",
]
