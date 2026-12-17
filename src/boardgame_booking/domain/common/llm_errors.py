"""LLM 调用失败的分类 + 每轮收集（观测用，不进 state）。

怎么串起来：

- 各处的 `except`（NLU、咨询生成、判官、时间解析、推荐文案…）在兜底前调
  `record_llm_error(exc)`：异常归到 `timeout / rate_limit / auth / other` 四类之一，
  并往当前轮的小盒子里放一条；
- `api/chat_handler_graph.ProcessUserInput_stream` 每轮用 `track_llm_errors()` 开盒；
- `end_turn`（或整轮异常打断时 chat 入口补写的诊断）调 `current_llm_error()` 落进
  `turn_diagnostics.llm_error`。

为什么用 contextvar 而不是 state：这是观测数据，不该进会话状态、不该被 checkpoint
持久化。直接跑图（单测 / 评估脚本）不经过 `track_llm_errors()`，`current_llm_error()`
返回 None；`record_llm_error()` 照样返回分类结果（方便单测断言）。
"""

from __future__ import annotations

import contextlib
from contextvars import ContextVar
from typing import Iterator, Optional

LLM_ERROR_KINDS = ("timeout", "rate_limit", "auth", "other")

_turn_errors: ContextVar[Optional[list]] = ContextVar("llm_errors", default=None)


def _status_code(exc: BaseException) -> Optional[int]:
    status = getattr(exc, "status_code", None)
    if not isinstance(status, int):
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
    return status if isinstance(status, int) else None


def classify_llm_error(exc: BaseException) -> str:
    """把模型调用异常归到 `timeout / rate_limit / auth / other`。

    不直接 import openai：靠 `status_code` + 异常类名判断，换 SDK/供应商也不会 ImportError。
    openai 的 APITimeoutError / httpx.TimeoutException 类名里都带 "Timeout"。
    """
    status = _status_code(exc)
    if status == 429:
        return "rate_limit"
    if status in (401, 403):
        return "auth"
    if status == 408:
        return "timeout"
    if isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower():
        return "timeout"
    return "other"


@contextlib.contextmanager
def track_llm_errors() -> Iterator[list]:
    """开启一轮的收集盒；退出时恢复外层（嵌套安全）。"""
    box: list = []
    token = _turn_errors.set(box)
    try:
        yield box
    finally:
        _turn_errors.reset(token)


def record_llm_error(exc: BaseException) -> str:
    """分类并记下这次失败（不在某些轮的收集范围内就只分类不记）。"""
    kind = classify_llm_error(exc)
    box = _turn_errors.get()
    if box is not None:
        box.append(kind)
    return kind


def current_llm_error() -> Optional[str]:
    """本轮第一次被捕获的 LLM 失败分类；没有（或不在收集范围内）就是 None。"""
    box = _turn_errors.get()
    if not box:
        return None
    return box[0]
