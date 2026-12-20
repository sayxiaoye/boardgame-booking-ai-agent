"""天气 MCP 客户端（stdio 传输）。

对外：`await client.fetch(city)`，取不到就返回空串，并把原因写进 `last_status`
（`ok` / `no_city` / `out_of_range` / `upstream` / `timeout` / `error`）—— 上层判断"该改文案还是该查网络"时用它。

**为什么有一个 owner task**：anyio 的 cancel scope 要求 enter 与 exit 在同一个 task。
以前 session 在 lifespan 任务里 enter，`fetch` 超时后在调用的任务里 `stop()`，
就会 `Attempted to exit cancel scope in a different task`，把会话搞坏。
现在 `_serve()` 这一个 task 独占 session：enter / call / exit 都在它里面，
`stop()` 只是 cancel 这个 task，退出照样发生在它自己身上。

**这是一层适配器**：只懂"MCP 怎么连、怎么超时、怎么把 content 拍平成文本"，
不知道预约、草稿、槽位。启动方式和超时来自 `config/mcp_servers.py`。
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Optional

from langsmith import traceable
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from boardgame_booking.config.mcp_servers import REPO_ROOT, ServerSpec, server as mcp_server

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


def parse_payload(text: str) -> tuple[str, str]:
    """把工具返回的文本拆成 (status, 句子)。

    服务端返回 `{"status": ..., "text": ...}`；老替身 / 旧版本只给一句话，
    那种情况当 `ok` 处理 —— 格式变了不该把天气整句丢掉。
    """
    raw = (text or "").strip()
    if not raw:
        return "empty", ""
    if raw.startswith("{"):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return "ok", raw
        if isinstance(data, dict):
            return str(data.get("status") or "ok"), str(data.get("text") or "")
    return "ok", raw


async def _close(*context_managers: Any) -> None:
    for cm in context_managers:
        if cm is None:
            continue
        try:
            await cm.__aexit__(None, None, None)
        except Exception as exc:  # 关不掉不该再抛给调用方
            logger.warning("关闭天气 MCP 资源失败：%s", exc)


class WeatherMcpClient:
    """stdio MCP 客户端，工具名 get_weather。"""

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
        self._owner: Optional[asyncio.Task] = None
        self._requests: Optional[asyncio.Queue] = None
        self.last_status: Optional[str] = None

    def _server_params(self) -> StdioServerParameters:
        # env 是"增量"：SDK 会把它合并到 get_default_environment() 之上（含 PATH）
        return StdioServerParameters(
            command=self._spec.command(self._server_script)[0],
            args=[str(self._server_script)],
            env=self._spec.env() or None,
            cwd=str(REPO_ROOT),
        )

    async def start(self) -> None:
        await self._start_owner()

    async def _start_owner(self) -> None:
        if self._owner is not None and not self._owner.done():
            return
        if not self._server_script.is_file():
            raise FileNotFoundError(f"天气 MCP 脚本不存在：{self._server_script}")

        self._requests = asyncio.Queue()
        ready: asyncio.Future = asyncio.get_running_loop().create_future()
        self._owner = asyncio.create_task(self._serve(ready), name="weather-mcp-owner")
        try:
            await ready
        except BaseException:
            await self.stop()
            raise
        logger.info("天气 MCP 已连接：%s", self._server_script.name)

    async def _serve(self, ready: asyncio.Future) -> None:
        """独占 session 的 task：**enter / call / exit 全在这里**。"""
        queue = self._requests
        if queue is None:
            if not ready.done():
                ready.set_exception(RuntimeError("weather mcp 没有请求队列"))
            return

        stdio_cm = session_cm = session = None
        try:
            stdio_cm = stdio_client(self._server_params())
            read, write = await stdio_cm.__aenter__()
            session_cm = ClientSession(read, write)
            session = await session_cm.__aenter__()
            await session.initialize()
        except asyncio.CancelledError:
            await _close(session_cm, stdio_cm)
            raise
        except Exception as exc:
            if not ready.done():
                ready.set_exception(exc)
            await _close(session_cm, stdio_cm)
            return

        if not ready.done():
            ready.set_result(None)

        try:
            while True:
                future, name, arguments = await queue.get()
                try:
                    future.set_result(await session.call_tool(name, arguments))
                except asyncio.CancelledError:
                    if not future.done():
                        future.cancel()
                    raise
                except Exception as exc:
                    if not future.done():
                        future.set_exception(exc)
        except asyncio.CancelledError:
            pass
        finally:
            # 关键：exit 发生在 enter 的那个 task 里
            await _close(session_cm, stdio_cm)
            self._fail_pending(RuntimeError("weather mcp 已停止"))

    def _fail_pending(self, exc: Exception) -> None:
        queue = self._requests
        if queue is None:
            return
        while not queue.empty():
            future, *_ = queue.get_nowait()
            if not future.done():
                future.set_exception(exc)

    async def stop(self) -> None:
        """停掉 owner task（exit 就发生在它自己身上，不跨任务）。可并发调用。"""
        owner, self._owner = self._owner, None
        if owner is None:
            return
        if not owner.done():
            owner.cancel()
        await asyncio.gather(owner, return_exceptions=True)
        self._requests = None

    async def _call(self, name: str, arguments: dict) -> Any:
        if self._owner is None or self._owner.done():
            await self._start_owner()
        if self._requests is None:
            raise RuntimeError("weather mcp 没有请求队列")
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        await self._requests.put((future, name, arguments))
        return await future

    @traceable(name="weather_mcp.fetch", run_type="tool")  # MCP 不是 Runnable，手动挂一个 span；tracing 关着时是空操作
    async def fetch(self, city: str = "", when: str = "") -> str:
        """取天气：给了 `when`（"2026-12-20 15:00"）就查那一刻的预报，否则查当前。

        城市由调用方传入（门店在 `config.store.CITY`）。默认空串：不猜城市，
        让服务端回 `no_city`，避免悄悄查到北京或其它默认地点。
        失败返回空串，原因写进 `last_status`（含 `out_of_range`：日期超出预报窗口），
        不阻断预约成功文案。
        """
        args: dict = {"city": city}
        if when:
            args["when"] = when
        try:
            result = await asyncio.wait_for(
                self._call("get_weather", args),
                timeout=self._call_timeout,
            )
        except asyncio.TimeoutError:
            self.last_status = "timeout"
            logger.warning("天气 MCP 超时 city=%s（%.1fs）", city, self._call_timeout)
            await self.stop()
            return ""
        except Exception as exc:
            self.last_status = "error"
            logger.warning("天气 MCP 调用失败 city=%s：%s", city, exc)
            await self.stop()
            return ""

        if _is_error(result):
            self.last_status = "error"
            logger.warning("天气 MCP 返回错误 city=%s", city)
            await self.stop()
            return ""

        status, sentence = parse_payload(_text_from_result(result))
        self.last_status = status
        if not sentence:
            logger.info("天气 MCP 没有天气 city=%s status=%s", city, status)
        return sentence

    # 兼容旧测试替身 / 未改完的调用点
    async def _arun(self, city: str = "") -> str:
        return await self.fetch(city)
