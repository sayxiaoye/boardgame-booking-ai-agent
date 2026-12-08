"""天气 MCP 客户端：不拉起真子进程，验证超时、复位与 fetch 契约。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from agents.appointment.weather_client import WeatherMcpClient, _text_from_result


def test_text_from_result_joins_text_blocks():
    result = SimpleNamespace(
        content=[
            SimpleNamespace(text="晴，25度"),
            SimpleNamespace(text="湿度40%"),
            SimpleNamespace(data="ignore"),
        ]
    )
    assert _text_from_result(result) == "晴，25度\n湿度40%"


def test_fetch_calls_get_current_weather_and_returns_text():
    client = WeatherMcpClient()
    calls = []

    class FakeSession:
        async def call_tool(self, name, arguments=None, **kwargs):
            calls.append((name, arguments))
            return SimpleNamespace(
                is_error=False,
                content=[SimpleNamespace(text="北京当前天气：晴，气温25°C")],
            )

    async def run():
        client._session = FakeSession()
        return await client.fetch("Beijing")

    text = asyncio.run(run())
    assert calls == [("get_current_weather", {"city": "Beijing"})]
    assert "晴" in text


def test_fetch_returns_empty_on_tool_error_and_resets_session():
    client = WeatherMcpClient()
    stops = []

    class FakeSession:
        async def call_tool(self, name, arguments=None, **kwargs):
            return SimpleNamespace(is_error=True, content=[SimpleNamespace(text="boom")])

    async def fake_stop():
        stops.append(1)
        client._session = None

    async def run():
        client._session = FakeSession()
        client.stop = fake_stop  # type: ignore[method-assign]
        text = await client.fetch("Beijing")
        return text, client._session

    text, session = asyncio.run(run())
    assert text == ""
    assert stops == [1]
    assert session is None


def test_fetch_timeout_resets_session_and_returns_empty():
    client = WeatherMcpClient(call_timeout=0.05)
    stops = []

    class SlowSession:
        async def call_tool(self, name, arguments=None, **kwargs):
            await asyncio.sleep(1)
            return SimpleNamespace(is_error=False, content=[SimpleNamespace(text="晚了")])

    async def fake_stop():
        stops.append(1)
        client._session = None

    async def run():
        client._session = SlowSession()
        client.stop = fake_stop  # type: ignore[method-assign]
        return await client.fetch("Beijing")

    assert asyncio.run(run()) == ""
    assert stops == [1]


def test_dead_session_reconnects_on_next_fetch():
    """子进程挂掉后，下次 fetch 应重新 _ensure_session，而不是一直打死对象。"""
    client = WeatherMcpClient()
    starts = []
    calls = []

    class DeadThenAlive:
        def __init__(self):
            self.alive = False

        async def call_tool(self, name, arguments=None, **kwargs):
            calls.append(self.alive)
            if not self.alive:
                raise ConnectionError("broken pipe")
            return SimpleNamespace(
                is_error=False,
                content=[SimpleNamespace(text="恢复后的晴天")],
            )

    session = DeadThenAlive()

    async def fake_start_unlocked():
        starts.append(1)
        session.alive = True
        client._session = session

    async def fake_stop():
        client._session = None

    async def run():
        client._session = session
        client._start_unlocked = fake_start_unlocked  # type: ignore[method-assign]
        client.stop = fake_stop  # type: ignore[method-assign]
        first = await client.fetch("Beijing")
        second = await client.fetch("Beijing")
        return first, second

    first, second = asyncio.run(run())
    assert first == ""
    assert second == "恢复后的晴天"
    assert starts == [1]
    assert calls == [False, True]


def test_arun_alias_delegates_to_fetch():
    client = WeatherMcpClient()

    async def run():
        async def fake_fetch(city):
            return f"via-fetch:{city}"

        client.fetch = fake_fetch  # type: ignore[method-assign]
        return await client._arun("Shanghai")

    assert asyncio.run(run()) == "via-fetch:Shanghai"
