"""聊天入口（LangGraph 版）。

旧 `api/chat_handler.py` 保留不动，仅用于对照与回归；
实际流量已经走这里。等旧测试被新隔离测试替代后，可以把旧文件删掉。
"""

from __future__ import annotations

import asyncio
from typing import Any, AsyncGenerator, Dict, Optional
from agent_graph import (
    build_app,
    build_live_deps,
    conv_thread_id,
    open_sqlite_checkpointer,
)

_apps: Dict[str, Any] = {}
_checkpointer: Any = None

STREAM_CHUNK = 12      # 前端是打字机效果，按小块吐字
RECURSION_LIMIT = 80   # 一句多片段时循环步数会变多


async def _get_checkpointer():
    """全进程共享一个持久 checkpointer（跨重启保留 pending）。

    注意：这里**不加 asyncio.Lock**。模块级 Lock 会绑定到创建它的那个事件循环，
    换个 loop 再用就会报 "bound to a different event loop"。
    生产环境应由应用启动钩子预热（见 README），这里的懒加载只是兜底。
    """
    global _checkpointer
    if _checkpointer is None:
        _checkpointer = await open_sqlite_checkpointer()
    return _checkpointer


async def get_chat_app(user_id: str):
    """每个用户一套依赖（预约库按用户隔离），图本身是共享逻辑。"""
    key = str(user_id)
    if key not in _apps:
        deps = build_live_deps(user_id=key, session_id=f"user-{key}")
        _apps[key] = build_app(deps, checkpointer=await _get_checkpointer())
    return _apps[key]


def reset_conversations() -> None:
    """清掉进程内缓存的依赖（测试/登出用）。"""
    _apps.clear()


async def ProcessUserInput_stream(
    user_input,
    user_id: str,
    state=None,
    context=None,
    conversation_id: str = "default",
) -> AsyncGenerator[str, None]:
    """按登录用户处理聊天。未登录的请求不得进入这里。"""
    key = str(user_id)
    app = await get_chat_app(key)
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
