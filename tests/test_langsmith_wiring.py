"""LangSmith tracing 接线（测评+观测补强 c）：开关、注释块、依赖、天气手动 span。

全部离线：conftest 已把 tracing 硬关，这里的调用都不会上传任何东西。
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

from boardgame_booking.adapters.mcp.weather_client import WeatherMcpClient

ROOT = Path(__file__).resolve().parents[1]


def _traceable_meta(fn) -> dict:
    """langsmith 把 name/run_type 塞在 wrapper 闭包里；从那里读回来做断言。"""
    for cell in getattr(fn, "__closure__", None) or []:
        try:
            value = cell.cell_contents
        except ValueError:  # 空 cell
            continue
        if isinstance(value, dict) and "name" in value:
            return value
    return {}


def test_conftest_hard_disables_tracing():
    assert os.environ["LANGSMITH_TRACING"] == "false"
    assert os.environ["LANGCHAIN_TRACING_V2"] == "false"

    from langsmith.utils import tracing_is_enabled

    assert tracing_is_enabled() is False


def test_env_example_documents_langsmith_as_commented_block():
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    commented = {
        ln.strip().lstrip("#").strip().split("=")[0].strip()
        for ln in lines
        if ln.strip().startswith("#") and "=" in ln
    }
    for key in (
        "LANGSMITH_TRACING",
        "LANGCHAIN_TRACING_V2",
        "LANGSMITH_API_KEY",
        "LANGSMITH_PROJECT",
    ):
        assert key in commented, f".env.example 缺注释掉的 {key}"

    active = {
        ln.split("=")[0].strip()
        for ln in lines
        if ln.strip() and not ln.lstrip().startswith("#")
    }
    assert not any(k.startswith(("LANGSMITH_", "LANGCHAIN_")) for k in active)


def test_pyproject_declares_langsmith_for_direct_import():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    deps_block = text.split("dependencies = [", 1)[1].split("\n]", 1)[0]
    assert any(
        "langsmith" in line and "<1.0" in line for line in deps_block.splitlines()
    )


def test_weather_fetch_is_traceable_tool_span():
    assert getattr(WeatherMcpClient.fetch, "__langsmith_traceable__", False) is True
    meta = _traceable_meta(WeatherMcpClient.fetch)
    assert meta["name"] == "weather_mcp.fetch"
    assert meta["run_type"] == "tool"


def test_weather_fetch_still_returns_sentence_when_tracing_is_off(monkeypatch):
    client = WeatherMcpClient(server_script=Path(__file__))

    async def fake_call(name, arguments):
        assert name == "get_weather"
        text = json.dumps({"status": "ok", "text": "大连今天晴"}, ensure_ascii=False)
        return SimpleNamespace(content=[SimpleNamespace(text=text)], is_error=False)

    monkeypatch.setattr(client, "_call", fake_call)
    sentence = asyncio.run(client.fetch("大连"))
    assert sentence == "大连今天晴"
    assert client.last_status == "ok"
