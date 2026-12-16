"""天气 MCP 客户端：不拉起真子进程，验证 fetch 契约、失败原因与 **teardown 的任务归属**。

最后那条最关键：anyio 的 cancel scope 要求 enter/exit 同一个 task。
以前 `fetch()` 超时后在自己的任务里 `stop()`，session 却是在 lifespan 任务里 enter 的，
于是 `Attempted to exit cancel scope in a different task`，会话半坏。
现在 owner task 独占 session —— 这里直接断言"enter 和 exit 是同一个 task"。
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from boardgame_booking.adapters.mcp import weather_client
from boardgame_booking.adapters.mcp.weather_client import WeatherMcpClient, _text_from_result, parse_payload


class _FakeSession:
    def __init__(self, results=(), *, delay=0.0, error=None):
        self._results = list(results)
        self.delay = delay
        self.error = error
        self.calls = []

    async def initialize(self):
        return None

    async def call_tool(self, name, arguments=None, **kwargs):
        self.calls.append((name, arguments))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return self._results.pop(0)


class _FakeCM:
    """记录 enter/exit 发生在哪个 task —— teardown 守卫就靠它。"""

    def __init__(self, value, events, label):
        self._value = value
        self._events = events
        self._label = label

    async def __aenter__(self):
        task = asyncio.current_task()
        self._events.append(("enter", self._label, task.get_name() if task else ""))
        return self._value

    async def __aexit__(self, *args):
        task = asyncio.current_task()
        self._events.append(("exit", self._label, task.get_name() if task else ""))
        return False


def _install(monkeypatch, session, events):
    monkeypatch.setattr(
        weather_client,
        "stdio_client",
        lambda params: _FakeCM(("read", "write"), events, "stdio"),
    )
    monkeypatch.setattr(
        weather_client,
        "ClientSession",
        lambda read, write: _FakeCM(session, events, "session"),
    )


def _ok(text="北京当前天气：晴天"):
    return SimpleNamespace(content=[SimpleNamespace(text=json.dumps({"status": "ok", "text": text}, ensure_ascii=False))])


# ── 纯函数 ────────────────────────────────────────────────────────────────

def test_text_from_result_joins_text_blocks():
    result = SimpleNamespace(
        content=[
            SimpleNamespace(text="晴，25度"),
            SimpleNamespace(text="湿度40%"),
            SimpleNamespace(data="ignore"),
        ]
    )
    assert _text_from_result(result) == "晴，25度\n湿度40%"


def test_parse_payload_reads_status():
    assert parse_payload('{"status":"no_city","text":""}') == ("no_city", "")
    assert parse_payload('{"status":"ok","text":"晴"}') == ("ok", "晴")


def test_parse_payload_accepts_plain_text_from_older_servers():
    assert parse_payload("晴，25度") == ("ok", "晴，25度")
    assert parse_payload("") == ("empty", "")


# ── fetch 契约 ────────────────────────────────────────────────────────────

def test_fetch_returns_sentence_and_reuses_one_session(monkeypatch):
    session = _FakeSession([_ok("第一次"), _ok("第二次")])
    events = []
    _install(monkeypatch, session, events)
    client = WeatherMcpClient()

    async def run():
        first = await client.fetch("北京")
        second = await client.fetch("北京")
        await client.stop()
        return first, second

    first, second = asyncio.run(run())
    assert (first, second) == ("第一次", "第二次")
    assert client.last_status == "ok"
    assert session.calls == [("get_weather", {"city": "北京"})] * 2
    enters = [e for e in events if e[0] == "enter"]
    assert len(enters) == 2, "stdio 和 session 各 enter 一次，两次 fetch 共用"


def test_fetch_reports_the_status_from_the_server(monkeypatch):
    session = _FakeSession([SimpleNamespace(
        content=[SimpleNamespace(text='{"status":"no_city","text":""}')]
    )])
    _install(monkeypatch, session, [])
    client = WeatherMcpClient()

    async def run():
        text = await client.fetch("火星市")
        await client.stop()
        return text

    assert asyncio.run(run()) == ""
    assert client.last_status == "no_city"


def test_fetch_returns_empty_and_resets_on_tool_error(monkeypatch):
    session = _FakeSession([SimpleNamespace(is_error=True, content=[SimpleNamespace(text="boom")]), _ok("恢复")])
    events = []
    _install(monkeypatch, session, events)
    client = WeatherMcpClient()

    async def run():
        first = await client.fetch("北京")
        second = await client.fetch("北京")   # 应该自动重连
        await client.stop()
        return first, second

    first, second = asyncio.run(run())
    assert first == ""
    assert client.last_status == "ok"          # 第二次成功了
    assert second == "恢复"
    assert len([e for e in events if e[0] == "enter"]) == 4, "出错后要重连（再 enter 两个）"


def test_fetch_timeout_reports_timeout(monkeypatch):
    session = _FakeSession([_ok()], delay=1.0)
    _install(monkeypatch, session, [])
    client = WeatherMcpClient(call_timeout=0.05)

    assert asyncio.run(client.fetch("北京")) == ""
    assert client.last_status == "timeout"


def test_fetch_survives_a_broken_pipe(monkeypatch):
    session = _FakeSession([], error=ConnectionError("broken pipe"))
    _install(monkeypatch, session, [])
    client = WeatherMcpClient()

    assert asyncio.run(client.fetch("北京")) == ""
    assert client.last_status == "error"


# ── teardown：enter 与 exit 必须在同一个 task ─────────────────────────────

def test_exit_runs_in_the_same_task_that_entered(monkeypatch):
    session = _FakeSession([_ok()])
    events = []
    _install(monkeypatch, session, events)
    client = WeatherMcpClient()

    async def run():
        await client.fetch("北京")
        await client.stop()

    asyncio.run(run())

    entered = {label: name for kind, label, name in events if kind == "enter"}
    exited = {label: name for kind, label, name in events if kind == "exit"}
    assert entered == exited, f"enter/exit 跨了任务：{events}"
    assert set(entered.values()) == {"weather-mcp-owner"}


def test_stop_from_another_task_does_not_cross_the_cancel_scope(monkeypatch):
    """旧实现就是在这里炸：session 在 helper task 里 enter，主任务里 stop。"""
    session = _FakeSession([_ok()])
    events = []
    _install(monkeypatch, session, events)
    client = WeatherMcpClient()

    async def start_here():
        await client.start()

    async def run():
        await asyncio.create_task(start_here())   # 换个 task 启动
        await client.fetch("北京")
        await client.stop()                        # 回到主 task 停

    asyncio.run(run())
    assert [e for e in events if e[0] == "exit"], "stop 必须真的关掉 session"


def test_concurrent_fetches_share_one_session(monkeypatch):
    session = _FakeSession([_ok("一"), _ok("二"), _ok("三")])
    events = []
    _install(monkeypatch, session, events)
    client = WeatherMcpClient()

    async def run():
        result = await asyncio.gather(*(client.fetch("北京") for _ in range(3)))
        await client.stop()
        return result

    results = asyncio.run(run())
    assert sorted(results) == sorted(["一", "二", "三"]), "并发时完成顺序不保证，内容要对"
    assert len([e for e in events if e[0] == "enter"]) == 2, "并发也只连一次"


# ── 兼容 ──────────────────────────────────────────────────────────────────

def test_arun_alias_delegates_to_fetch(monkeypatch):
    client = WeatherMcpClient()

    async def run():
        async def fake_fetch(city):
            return f"via-fetch:{city}"

        client.fetch = fake_fetch  # type: ignore[method-assign]
        return await client._arun("Shanghai")

    assert asyncio.run(run()) == "via-fetch:Shanghai"
