"""聊天入口（LangGraph 版）。

共享对象（checkpointer、每用户的应用缓存）收在 `ChatRuntime` 里，
由 `lifespan` 创建并挂到 `app.state.chat_runtime`，不再用模块级全局：

  · 一个进程里可以存在多个 app 实例（测试、多租户），状态互不污染
  · 测试可以直接注入替身 runtime，不用去 patch 模块变量
  · 谁创建、谁关闭，责任明确
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Dict

from agent_graph import (
    build_app,
    build_live_deps,
    close_checkpointer,
    conv_thread_id,
    open_sqlite_checkpointer,
)

STREAM_CHUNK = 12      # 前端是打字机效果，按小块吐字
RECURSION_LIMIT = 80   # 一句多片段时循环步数会变多


@dataclass
class ChatRuntime:
    """一个进程内的对话运行时。

    生命周期与 FastAPI 应用一致：`start()` 在启动时调，`stop()` 在关闭时调。
    """

    checkpointer: Any = None
    apps: Dict[str, Any] = field(default_factory=dict)

    async def start(self) -> None:
        """建立持久 checkpointer（跨重启保留待答问题）。"""
        if self.checkpointer is None:
            self.checkpointer = await open_sqlite_checkpointer()

    async def stop(self) -> None:
        """释放连接。

        aiosqlite 会养着后台线程，不关的话进程退不掉 ——
        uvicorn 就等不到"已关闭"，容器只能靠超时强杀。
        """
        if self.checkpointer is not None:
            await close_checkpointer(self.checkpointer)
            self.checkpointer = None
        self.apps.clear()

    async def get_app(self, user_id: str):
        """每个用户一套依赖（预约库按用户隔离），图本身是共享逻辑。"""
        key = str(user_id)
        if key not in self.apps:
            deps = build_live_deps(user_id=key, session_id=f"user-{key}")
            self.apps[key] = build_app(deps, checkpointer=self.checkpointer)
        return self.apps[key]

    def reset(self) -> None:
        """清掉缓存的依赖（登出 / 测试用）。"""
        self.apps.clear()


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
    result = await app.ainvoke(
        {
            "user_input": user_input or "",
            "session_id": f"user-{key}",
            "user_id": key,
        },
        config,
    )
    text = (result.get("replies") or [""])[0]
    for index in range(0, len(text), STREAM_CHUNK):
        yield text[index:index + STREAM_CHUNK]
