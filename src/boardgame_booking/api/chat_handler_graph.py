"""聊天入口（LangGraph 版）。

共享对象（checkpointer、每用户的应用缓存）收在 `ChatRuntime` 里，
由 `lifespan` 创建并挂到 `app.state.chat_runtime`，不再用模块级全局：

  · 一个进程里可以存在多个 app 实例（测试、多租户），状态互不污染
  · 测试可以直接注入替身 runtime，不用去 patch 模块变量
  · 谁创建、谁关闭，责任明确
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Callable, Dict, Optional

from boardgame_booking.graph import (
    build_app,
    build_live_deps,
    close_checkpointer,
    conv_thread_id,
    open_sqlite_checkpointer,
)
from boardgame_booking.config.speakers import SPEAKER_ASSISTANT, reply_tag
from boardgame_booking.domain.common.llm_errors import current_llm_error, track_llm_errors
from boardgame_booking.graph import diagnostics
from boardgame_booking.graph.turn_metrics import LlmCallCounter, current, track_turn

logger = logging.getLogger(__name__)

STREAM_CHUNK = 12      # 前端是打字机效果，按小块吐字
RECURSION_LIMIT = 80   # 一句多片段时循环步数会变多
TURN_TIMEOUT = 90      # 单轮上限：卡住也要给用户一句话，不能永远挂起

# 每用户一套 deps（2 个 engine + 1 份 FAISS 索引），不能只增不减。
# 200 是"同时活跃用户"的量级上限，不是总用户数 —— 超了就淘汰最久没来的那个。
MAX_CACHED_APPS = 200


@dataclass
class ChatRuntime:
    """一个进程内的对话运行时。

    生命周期与 FastAPI 应用一致：`start()` 在启动时调，`stop()` 在关闭时调。
    """

    checkpointer: Any = None
    apps: "OrderedDict[str, Any]" = field(default_factory=OrderedDict)
    weather: Any = None
    _deps: Dict[str, Any] = field(default_factory=dict)   # 只是为了调试/统计方便保留引用
    _thread_locks: Dict[str, asyncio.Lock] = field(default_factory=dict)

    def thread_lock(self, thread_id: str) -> asyncio.Lock:
        """同一 thread 的请求串行（单 worker 前提；不同 thread 不互相阻塞）。"""
        key = str(thread_id)
        lock = self._thread_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._thread_locks[key] = lock
        return lock

    async def start(self) -> None:
        """建立持久 checkpointer，并拉起进程级天气 MCP 客户端。"""
        if self.checkpointer is None:
            self.checkpointer = await open_sqlite_checkpointer()
        if self.weather is None:
            from boardgame_booking.adapters.mcp.weather_client import WeatherMcpClient

            self.weather = WeatherMcpClient()
        try:
            await self.weather.start()
        except Exception as exc:
            # 天气是约成后的附加信息，起不来也不要挡主对话。
            logger.warning("天气 MCP 启动失败，约成后将跳过天气：%s", exc)

    async def stop(self) -> None:
        """释放连接。

        aiosqlite 会养着后台线程，不关的话进程退不掉 ——
        uvicorn 就等不到"已关闭"，容器只能靠超时强杀。
        """
        if self.weather is not None:
            try:
                await self.weather.stop()
            except Exception as exc:
                logger.warning("关闭天气 MCP 失败：%s", exc)
            self.weather = None
        if self.checkpointer is not None:
            await close_checkpointer(self.checkpointer)
            self.checkpointer = None
        self._clear()

    async def get_app(self, user_id: str):
        """每个用户一套依赖（预约库按用户隔离），图本身是共享逻辑。

        缓存有上限：满了淘汰**最久没来**的那个用户，并释放它的引擎。
        """
        key = str(user_id)
        cached = self.apps.get(key)
        if cached is not None:
            self.apps.move_to_end(key)      # LRU：刚来过
            return cached

        deps = build_live_deps(user_id=key, weather=self.weather)
        self.apps[key] = build_app(deps, checkpointer=self.checkpointer)
        self._deps[key] = deps
        self._evict_beyond_limit()
        return self.apps[key]

    def _evict_beyond_limit(self) -> None:
        while len(self.apps) > MAX_CACHED_APPS:
            old_key, _ = self.apps.popitem(last=False)
            self._deps.pop(old_key, None)
            # 注意：**不关数据库**。router 是进程级共享的（`db.shared_router()`），
            # 关掉会把所有用户一起关死。这里释放的只是这个用户的图与索引。
            logger.info("应用缓存超过 %s，淘汰用户 %s", MAX_CACHED_APPS, old_key)

    def _clear(self) -> None:
        self._deps.clear()
        self.apps.clear()
        self._thread_locks.clear()

    def reset(self) -> None:
        """清掉缓存的依赖（登出 / 测试用）。"""
        self._clear()

    async def reset_thread(self, user_id: str, conversation_id: str = "default") -> bool:
        """清掉这条会话的全部检查点 —— 相当于「重新开始」。

        只删这一条 thread，不动别人的会话，也不动 user_preferences 和已落单的预约。
        """
        if self.checkpointer is None:
            return False
        deleter = getattr(self.checkpointer, "adelete_thread", None)
        if deleter is None:
            return False
        await deleter(conv_thread_id(str(user_id), conversation_id))
        return True


def collect_reply_text(result: Dict[str, Any]) -> str:
    """把本轮回复拼成一段文本。

    `end_turn` 会把整段算好放进 `reply_text`（诊断、history 都用它）；
    没有这个字段（老路径 / 只跑子图）时退回去拼 `replies`。
    """
    if result.get("reply_text"):
        return str(result["reply_text"])
    return "\n".join(str(item) for item in (result.get("replies") or []) if item)


def _new_segments(snapshot: Dict[str, Any], seen: Dict[str, Any]) -> list[str]:
    """从一份图状态快照里挑出**还没发过**的片段（思考行、回复段、追问）。

    流式输出靠"每完成一个节点就吐一次"，所以这里只能发增量：
    已经发过的条数记在 `seen` 里。**不要在这里压缩或重排** ——
    拼整段是 `end_turn` 的事。
    """
    fresh: list[str] = []
    if snapshot.get("reply_text"):
        # `end_turn` 收尾快照：各段在前面按节点已经发过了，再发就是重复
        return fresh

    thoughts = snapshot.get("thoughts") or []
    for piece in thoughts[seen["thoughts"]:]:
        if piece:
            fresh.append(piece)
    seen["thoughts"] = len(thoughts)

    replies = snapshot.get("replies") or []
    for piece in replies[seen["replies"]:]:
        if piece:
            fresh.append(piece)
    seen["replies"] = len(replies)

    ask = snapshot.get("ask") or ""
    if ask and ask != seen["ask"]:
        seen["ask"] = ask
        fresh.append(ask)
    return fresh


def _record_failed_turn(user_id: str, user_input: Any) -> None:
    """这一轮被异常打断了（end_turn 没跑到）—— 补一条诊断，至少把 LLM 失败分类留下。"""
    elapsed_ms, llm_calls = current()
    diagnostics.record(
        user_id=user_id,
        fragment=user_input or "",
        stop_reason="error",
        llm_error=current_llm_error(),
        elapsed_ms=elapsed_ms,
        llm_calls=llm_calls,
    )


async def ProcessUserInput_stream(
    user_input,
    user_id: str,
    runtime: ChatRuntime,
    conversation_id: str = "default",
    on_outcome: Optional[Callable[[str], None]] = None,
) -> AsyncGenerator[str, None]:
    """按登录用户处理聊天。未登录的请求不得进入这里。

    **按节点流式**：`astream(..., stream_mode="values")` 每跑完一个节点给一份
    完整状态，这里只发"比上次多的部分"。于是落单成功会先出现在屏幕上，
    天气作为第二个节点、几秒后才追上来（前端见到 `[REPLY][天气助手]` 另起一只气泡）。

    `on_outcome` 由路由层注入：生成器结束时回报 `complete` / `fallback` /
    `partial_error` / `cancelled`，供路由层决定这一轮要不要写会话消息表。
    本函数本身不读写 `conversations` / `conversation_messages`。
    """
    key = str(user_id)
    app = await runtime.get_app(key)
    seen = {"thoughts": 0, "replies": 0, "ask": ""}
    emitted = False
    outcome = "cancelled"

    try:
        # 本轮的耗时 / LLM 调用次数 / 失败分类（contextvar，不进 state）：
        # end_turn 正常收尾时写；异常打断时由 _record_failed_turn 补。
        with track_turn() as metrics, track_llm_errors():
            config = {
                "configurable": {"thread_id": conv_thread_id(key, conversation_id)},
                "recursion_limit": RECURSION_LIMIT,
                "callbacks": [LlmCallCounter(metrics)],
            }
            inputs = {
                "user_input": user_input or "",
                "user_key": key,
                "conversation_id": conversation_id,
                "user_id": key,
            }

            # 一轮最多等 TURN_TIMEOUT 秒。卡住时也要把话说出来 ——
            # 之前 worker 卡死时，客户端只能看到"200 + 空 body"，页面就一直白着。
            try:
                async with asyncio.timeout(TURN_TIMEOUT):
                    async for snapshot in app.astream(inputs, config, stream_mode="values"):
                        for piece in _new_segments(snapshot, seen):
                            emitted = True
                            # 每段单独一块：前端会按 [REPLY] / [THOUGHT] 切段渲染
                            yield piece if piece.endswith("\n") else piece + "\n"
            except (asyncio.TimeoutError, TimeoutError):
                logger.warning("对话超时 user_id=%s input=%r", key, user_input)
                yield f"{reply_tag(SPEAKER_ASSISTANT)}这轮处理时间太长了，请再试一次。"
                outcome = "fallback"
                return
            except Exception:
                # 不能让异常穿过生成器：响应头已经发出去了，客户端只会收到空内容
                logger.exception("对话处理失败 user_id=%s input=%r", key, user_input)
                _record_failed_turn(key, user_input)
                if not emitted:
                    yield f"{reply_tag(SPEAKER_ASSISTANT)}处理时出了点问题，请再试一次。"
                    outcome = "fallback"
                else:
                    outcome = "partial_error"
                return

        if not emitted:
            yield f"{reply_tag(SPEAKER_ASSISTANT)}没有生成回复，请再试一次。"
            outcome = "fallback"
        else:
            outcome = "complete"
    finally:
        if on_outcome is not None:
            try:
                on_outcome(outcome)
            except Exception:
                logger.warning("回报本轮结束状态失败", exc_info=True)
