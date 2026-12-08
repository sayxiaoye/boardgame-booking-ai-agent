"""天气 MCP 客户端（stdio 传输）。

对外：`await client.fetch(city)`。进程级复用；锁只护启动/重置，调用本身可并发。
子进程挂掉或超时后会清掉会话，下次自动重连。

**这是一层适配器**：只懂"MCP 怎么连、怎么超时、怎么把 content 拍平成文本"，
不知道预约、草稿、槽位。启动方式和超时来自 `config/mcp_servers.py` ——
这个文件搬到哪一层，路径都不会跟着指错。
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Optional

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from config.mcp_servers import REPO_ROOT, ServerSpec, server as mcp_server

logger = logging.getLogger(__name__)

_WEATHER = mcp_server("weather")


def _text_from_result(result: Any) -> str:
    parts: list[str] = []
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if text:
            parts.append(text)
    return "\n".join(parts).strip()


def _is_error(result: Any) -> bool:
    flag = getattr(result, "is_error", None)
    if flag is None:
        flag = getattr(result, "isError", False)
    return bool(flag)


class WeatherMcpClient:
    """stdio MCP 客户端，工具名 get_current_weather。"""

    def __init__(
        self,
        server_script: Optional[Path] = None,
        *,
        call_timeout: Optional[float] = None,
        spec: ServerSpec = _WEATHER,
    ):
        self._spec = spec
        self._server_script = Path(server_script) if server_script else spec.script
        self._call_timeout = spec.call_timeout if call_timeout is None else call_timeout
        self._lock = asyncio.Lock()
        self._stdio_cm: Any = None
        self._session_cm: Any = None
        self._session: Optional[ClientSession] = None

    def _server_params(self) -> StdioServerParameters:
        # env 是"增量"：SDK 会把它合并到 get_default_environment() 之上（含 PATH）
        return StdioServerParameters(
            command=self._spec.command(self._server_script)[0],
            args=[str(self._server_script)],
            env=self._spec.env() or None,
            cwd=str(REPO_ROOT),
        )

    async def start(self) -> None:
        async with self._lock:
            await self._start_unlocked()

    async def stop(self) -> None:
        async with self._lock:
            await self._stop_unlocked()

    async def _start_unlocked(self) -> None:
        if self._session is not None:
            return
        if not self._server_script.is_file():
            raise FileNotFoundError(f"天气 MCP 脚本不存在：{self._server_script}")

        self._stdio_cm = stdio_client(self._server_params())
        read, write = await self._stdio_cm.__aenter__()
        self._session_cm = ClientSession(read, write)
        self._session = await self._session_cm.__aenter__()
        await self._session.initialize()
        logger.info("天气 MCP 已连接：%s", self._server_script.name)

    async def _stop_unlocked(self) -> None:
        session_cm, stdio_cm = self._session_cm, self._stdio_cm
        self._session = None
        self._session_cm = None
        self._stdio_cm = None
        if session_cm is not None:
            try:
                await session_cm.__aexit__(None, None, None)
            except Exception as exc:
                logger.warning("关闭天气 MCP session 失败：%s", exc)
        if stdio_cm is not None:
            try:
                await stdio_cm.__aexit__(None, None, None)
            except Exception as exc:
                logger.warning("关闭天气 MCP 子进程失败：%s", exc)

    async def _ensure_session(self) -> ClientSession:
        async with self._lock:
            if self._session is None:
                await self._start_unlocked()
            assert self._session is not None
            return self._session

    async def fetch(self, city: str = "Beijing") -> str:
        """约成后取天气；失败返回空串并复位会话，不阻断预约成功文案。"""
        try:
            session = await self._ensure_session()
            result = await asyncio.wait_for(
                session.call_tool("get_current_weather", {"city": city}),
                timeout=self._call_timeout,
            )
            if _is_error(result):
                logger.warning("天气 MCP 返回错误 city=%s", city)
                await self.stop()
                return ""
            text = _text_from_result(result)
            if not text:
                logger.warning("天气 MCP 返回空文本 city=%s", city)
            return text
        except Exception as exc:
            logger.warning("天气 MCP 调用失败 city=%s：%s", city, exc)
            try:
                await self.stop()
            except Exception:
                pass
            return ""

    # 兼容旧测试替身 / 未改完的调用点
    async def _arun(self, city: str = "Beijing") -> str:
        return await self.fetch(city)
