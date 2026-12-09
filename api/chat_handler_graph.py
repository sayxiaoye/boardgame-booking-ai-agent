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
from typing import Any, AsyncGenerator, Dict

from graph import (
    build_app,
    build_live_deps,
    close_checkpointer,
    conv_thread_id,
    open_sqlite_checkpointer,
)
from config.speakers import SPEAKER_ASSISTANT, reply_tag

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

    async def start(self) -> None:
        """建立持久 checkpointer，并拉起进程级天气 MCP 客户端。"""
        if self.checkpointer is None:
            self.checkpointer = await open_sqlite_checkpointer()
        if self.weather is None:
            from adapters.mcp.weather_client import WeatherMcpClient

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

        deps = build_live_deps(
            user_id=key,
            session_id=f"user-{key}",
            weather=self.weather,
        )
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

    `end_turn` 现在会把整轮收敛成一个元素，所以拼接和取第一条目前等价；
    这里仍然全量拼 —— 将来若某条分支绕过收尾节点，也不会静默吞掉后半句。
    """
    return "\n".join(str(item) for item in (result.get("replies") or []) if item)


async def ProcessUserInput_stream(
    user_input,
    user_id: str,
    runtime: ChatRuntime,
    conversation_id: str = "default",
) -> AsyncGenerator[str, None]:
    """按登录用户处理聊天。未登录的请求不得进入这里。"""
    key = str(user_id)
    app = await runtime.get_app(key)
    config = {
        "configurable": {"thread_id": conv_thread_id(key, conversation_id)},
        "recursion_limit": RECURSION_LIMIT,
    }

    # 一轮最多等 TURN_TIMEOUT 秒。卡住时也要把话说出来 ——
    # 之前 worker 卡死时，客户端只能看到"200 + 空 body"，页面就一直白着。
    try:
        result = await asyncio.wait_for(
            app.ainvoke(
                {
                    "user_input": user_input or "",
                    "session_id": f"user-{key}",
                    "user_id": key,
                },
                config,
            ),
            timeout=TURN_TIMEOUT,
        )
    except asyncio.TimeoutError:
        logger.warning("对话超时 user_id=%s input=%r", key, user_input)
        yield f"{reply_tag(SPEAKER_ASSISTANT)}这轮处理时间太长了，请再试一次。"
        return
    except Exception:
        # 不能让异常穿过生成器：响应头已经发出去了，客户端只会收到空内容
        logger.exception("对话处理失败 user_id=%s input=%r", key, user_input)
        yield f"{reply_tag(SPEAKER_ASSISTANT)}处理时出了点问题，请再试一次。"
        return

    text = collect_reply_text(result) or f"{reply_tag(SPEAKER_ASSISTANT)}没有生成回复，请再试一次。"
    for index in range(0, len(text), STREAM_CHUNK):
        yield text[index:index + STREAM_CHUNK]
