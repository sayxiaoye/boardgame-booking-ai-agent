"""一轮对话的耗时与 LLM 调用计数（观测数据，不进 state）。

怎么串起来：

- `api/chat_handler_graph.ProcessUserInput_stream` 每轮开始时用 `track_turn()` 开一个
  计数器（记 `time.monotonic()` 起点、`llm_calls = 0`）；
- `LlmCallCounter` 是 LangChain 的 `BaseCallbackHandler`，挂在 `astream` 的
  `config["callbacks"]` 上 —— 节点里每次 `ChatModel.ainvoke/invoke` 都会触发
  `on_chat_model_start`，给当前轮 +1（**不数 embedding**）；
- `graph/nodes/finish.end_turn` 调 `current()` 取这两个数写进 `turn_diagnostics`。

为什么用 contextvar 而不是 state 字段：这是观测数据，不该进会话状态 ——
不用在 `entry.RESET` 里清、不该被 checkpoint 持久化。直接跑图（单测 / 评估脚本）
不经过 `track_turn()`，`current()` 返回 `(None, None)`。
"""

from __future__ import annotations

import contextlib
import time
from contextvars import ContextVar
from typing import Iterator, Optional

from langchain_core.callbacks import BaseCallbackHandler

_turn: ContextVar[Optional[dict]] = ContextVar("turn_metrics", default=None)


@contextlib.contextmanager
def track_turn() -> Iterator[dict]:
    """开启一轮的计数；退出时恢复外层（嵌套也安全）。"""
    metrics = {"started_at": time.monotonic(), "llm_calls": 0}
    token = _turn.set(metrics)
    try:
        yield metrics
    finally:
        _turn.reset(token)


class LlmCallCounter(BaseCallbackHandler):
    """数聊天模型调用次数。同一轮的节点共享这个对象 → 累加进可变的 metrics dict。"""

    def __init__(self, metrics: dict):
        self._metrics = metrics

    def on_chat_model_start(self, serialized, messages, **kwargs) -> None:
        self._metrics["llm_calls"] += 1


def current() -> tuple[Optional[int], Optional[int]]:
    """`(elapsed_ms, llm_calls)`；不在 `track_turn()` 里时是 `(None, None)`。"""
    metrics = _turn.get()
    if metrics is None:
        return None, None
    elapsed_ms = int(round((time.monotonic() - metrics["started_at"]) * 1000))
    return elapsed_ms, metrics["llm_calls"]
