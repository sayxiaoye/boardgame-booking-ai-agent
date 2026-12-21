"""天气 MCP 服务端：Open-Meteo 映射、失败语义（status）与降级拼接。不访问外网。"""

from __future__ import annotations

import asyncio
import json

import pytest

import mcp_servers.weather.server as server

server_mod_parse = server.parse_slot
from mcp_servers.weather.server import (
    advice_for,
    fetch_weather,
    fetch_weather_detail,
    format_weather,
    get_weather,
    weather_text,
    wind_direction,
    wind_level,
)

_SENTENCE = "北京当前天气：晴天，气温12°C（体感10°C），湿度45%，北风3级，今日8~15°C。天气不错，适合出门~"


class _Response:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class _Client:
    def __init__(self, responses, *, blow_up=False, hang=False):
        self._responses = list(responses)
        self.blow_up = blow_up
        self.hang = hang
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, url, params=None):
        self.calls.append((url, params))
        if self.hang:
            await asyncio.sleep(5)
        if self.blow_up:
            raise RuntimeError("network down")
        return self._responses.pop(0)


@pytest.fixture(autouse=True)
def _fresh_state(monkeypatch):
    """模块级缓存和连接池会跨用例存活 —— 每个用例都从干净状态开始。"""
    monkeypatch.setattr(server, "_GEO_CACHE", {})
    monkeypatch.setattr(server, "_http_client", None)
    return server


def _install(monkeypatch, client):
    monkeypatch.setattr(
        "mcp_servers.weather.server.httpx.AsyncClient",
        lambda *args, **kwargs: client,
    )
    monkeypatch.setattr("mcp_servers.weather.server._http", lambda: client)


def _geo(name="北京"):
    return _Response(200, {"results": [{"name": name, "latitude": 39.9, "longitude": 116.4}]})


def _forecast(**overrides):
    current = {
        "temperature_2m": 12.2,
        "apparent_temperature": 9.6,
        "relative_humidity_2m": 45.2,
        "weather_code": 0,
        "wind_speed_10m": 11.0,
        "wind_direction_10m": 0,
    }
    daily = {"temperature_2m_max": [15.2], "temperature_2m_min": [7.6]}
    current.update(overrides.pop("current", {}))
    daily.update(overrides.pop("daily", {}))
    return _Response(200, {"current": current, "daily": daily})


# ── 正常路径 ──────────────────────────────────────────────────────────────

def test_fetch_weather_formats_open_meteo_sentence(monkeypatch):
    client = _Client([_geo(), _forecast()])
    _install(monkeypatch, client)

    assert asyncio.run(fetch_weather("Beijing")) == _SENTENCE
    geo_params = client.calls[0][1]
    forecast_params = client.calls[1][1]
    assert geo_params["name"] == "Beijing"
    assert forecast_params["latitude"] == 39.9
    assert forecast_params["wind_speed_unit"] == "kmh"
    assert "apparent_temperature" in forecast_params["current"]
    assert "relative_humidity_2m" in forecast_params["current"]


def test_detail_reports_ok(monkeypatch):
    _install(monkeypatch, _Client([_geo(), _forecast()]))
    assert asyncio.run(fetch_weather_detail("北京")) == ("ok", _SENTENCE)


# ── 失败语义：三种原因必须分得开 ──────────────────────────────────────────

def test_detail_reports_no_city_when_geocoding_matches_nothing(monkeypatch):
    _install(monkeypatch, _Client([_Response(200, {"results": []})]))
    assert asyncio.run(fetch_weather_detail("火星市")) == ("no_city", "")


def test_detail_reports_upstream_on_non_200(monkeypatch):
    _install(monkeypatch, _Client([_Response(503, {})]))
    assert asyncio.run(fetch_weather_detail("北京")) == ("upstream", "")


def test_detail_reports_upstream_when_forecast_omits_fields(monkeypatch):
    _install(monkeypatch, _Client([_geo(), _Response(200, {"current": {}, "daily": {}})]))
    assert asyncio.run(fetch_weather_detail("北京")) == ("upstream", "")


def test_detail_reports_upstream_on_exception(monkeypatch):
    _install(monkeypatch, _Client([], blow_up=True))
    assert asyncio.run(fetch_weather_detail("北京")) == ("upstream", "")


def test_detail_reports_timeout(monkeypatch):
    _install(monkeypatch, _Client([], hang=True))
    monkeypatch.setattr(server, "_BUDGET_COLD", 0.05)
    assert asyncio.run(fetch_weather_detail("北京")) == ("timeout", "")


def test_fetch_weather_stays_a_plain_string(monkeypatch):
    """老调用方只关心"有没有那句话"，status 走 detail。"""
    _install(monkeypatch, _Client([_Response(200, {"results": []})]))
    assert asyncio.run(fetch_weather("火星市")) == ""


# ── 降级拼接：缺字段少说一句，不整句消失 ──────────────────────────────────

def test_missing_humidity_only_drops_that_clause(monkeypatch):
    _install(monkeypatch, _Client([_geo(), _forecast(current={"relative_humidity_2m": None})]))
    sentence = asyncio.run(fetch_weather("北京"))
    assert "湿度" not in sentence
    assert sentence.startswith("北京当前天气：晴天，气温12°C（体感10°C），北风3级")


def test_missing_wind_only_drops_that_clause(monkeypatch):
    _install(monkeypatch, _Client([_geo(), _forecast(current={"wind_direction_10m": None})]))
    sentence = asyncio.run(fetch_weather("北京"))
    assert "级" not in sentence
    assert "湿度45%" in sentence


def test_missing_daily_range_only_drops_today(monkeypatch):
    _install(monkeypatch, _Client([_geo(), _forecast(daily={"temperature_2m_max": []})]))
    assert asyncio.run(fetch_weather("北京")) == "北京当前天气：晴天，气温12°C（体感10°C），湿度45%，北风3级。天气不错，适合出门~"


def test_missing_temperature_means_no_sentence():
    """连气温都没有，这句话就没有信息量 —— 宁可不给。"""
    assert format_weather(
        name="北京", temp=None, feels=10, humidity=45, code=0,
        wind_deg=0, wind_speed=11, low=8, high=15,
    ) == ""


# ── 缓存与预算 ────────────────────────────────────────────────────────────

def test_empty_city_is_reported_as_no_city(monkeypatch):
    """天气服务不认识"门店在哪" —— 不给城市就是查不到，不会自己编一个默认城市。

    门店城市在 `config/store.py`，由调用方（`commit`）显式传下来。
    """
    client = _Client([_geo(), _forecast()])
    _install(monkeypatch, client)

    assert asyncio.run(fetch_weather_detail("")) == ("no_city", "")
    assert asyncio.run(fetch_weather("")) == ""
    assert client.calls == [], "没给城市就不该发请求"


def test_the_second_call_reuses_the_cached_coordinates(monkeypatch):
    """同一个城市第二次只发预报请求 —— 地理编码是"永远不变的事实"，不该重复问。"""
    client = _Client([_geo(), _forecast(), _forecast()])
    _install(monkeypatch, client)

    assert asyncio.run(fetch_weather("北京")) == _SENTENCE
    assert asyncio.run(fetch_weather("北京")) == _SENTENCE

    urls = [url for url, _ in client.calls]
    assert urls.count("https://geocoding-api.open-meteo.com/v1/search") == 1
    assert urls.count("https://api.open-meteo.com/v1/forecast") == 2


def test_cache_is_per_city(monkeypatch):
    client = _Client([_geo(), _forecast(), _geo(name="上海"), _forecast(), _forecast()])
    _install(monkeypatch, client)

    asyncio.run(fetch_weather("北京"))
    asyncio.run(fetch_weather("上海"))
    asyncio.run(fetch_weather("北京"))

    geos = [p["name"] for url, p in client.calls if url.endswith("/search")]
    assert geos == ["北京", "上海"]


def test_a_failed_lookup_is_not_cached(monkeypatch):
    """上游挂了不能把"查不到"记成坐标缓存，否则这个城市会一直空着。"""
    client = _Client([_Response(503, {}), _geo(), _forecast()])
    _install(monkeypatch, client)

    assert asyncio.run(fetch_weather("北京")) == ""
    assert asyncio.run(fetch_weather("北京")) == _SENTENCE
    assert sum(1 for url, _ in client.calls if url.endswith("/search")) == 2


def test_cold_call_gets_a_wider_budget_than_a_cached_one(monkeypatch):
    """冷启动要串行两次请求（实测最坏 3.2s），预算必须比"只剩一次预报"宽。"""
    recorded = []

    async def fake_wait_for(coro, timeout):
        recorded.append(timeout)
        return await coro

    monkeypatch.setattr(server.asyncio, "wait_for", fake_wait_for)
    _install(monkeypatch, _Client([_geo(), _forecast(), _forecast()]))

    asyncio.run(fetch_weather("北京"))     # 冷
    asyncio.run(fetch_weather("北京"))     # 缓存命中

    assert recorded == [server._BUDGET_COLD, server._BUDGET_CACHED]
    assert server._BUDGET_CACHED < server._BUDGET_COLD


# ── MCP 工具契约 ──────────────────────────────────────────────────────────

def test_tool_returns_status_and_text_as_json(monkeypatch):
    _install(monkeypatch, _Client([_geo(), _forecast()]))
    payload = json.loads(asyncio.run(get_weather("北京")))
    assert payload == {"status": "ok", "text": _SENTENCE}


def test_tool_reports_no_city(monkeypatch):
    _install(monkeypatch, _Client([_Response(200, {"results": []})]))
    payload = json.loads(asyncio.run(get_weather("火星市")))
    assert payload == {"status": "no_city", "text": ""}


# ── 纯函数 ────────────────────────────────────────────────────────────────

# ── 按预约时段查预报 ─────────────────────────────────────────────────────

def _hourly_payload(date="2026-12-20", hour=15, **overrides):
    times = [f"{date}T{h:02d}:00" for h in range(24)]
    data = {
        "temperature_2m": [-2.0] * 24,
        "apparent_temperature": [-6.0] * 24,
        "relative_humidity_2m": [40.0] * 24,
        "precipitation_probability": [30] * 24,
        "weather_code": [3] * 24,
        "wind_speed_10m": [11.0] * 24,
        "wind_direction_10m": [0] * 24,
    }
    for key, value in overrides.items():
        data[key] = [value] * 24
    return _Response(200, {"hourly": {"time": times, **data}})


def test_parse_slot_reads_date_and_hour():
    assert server_mod_parse("2026-12-20 15:00") == ("2026-12-20", 15)
    assert server_mod_parse("2026-12-20T15:00") == ("2026-12-20", 15)
    assert server_mod_parse("") is None
    assert server_mod_parse("明天下午") is None


def test_hourly_forecast_asks_for_that_date_and_hour(monkeypatch):
    client = _Client([_geo(), _hourly_payload()])
    _install(monkeypatch, client)

    status, sentence = asyncio.run(fetch_weather_detail("北京", "2026-12-20 15:00"))
    assert status == "ok"
    assert sentence.startswith("北京12/20 15:00 预计：阴天，气温-2°C（体感-6°C）")
    assert "降水概率30%" in sentence
    params = client.calls[1][1]
    assert params["start_date"] == "2026-12-20"
    assert params["end_date"] == "2026-12-20"
    assert params["timezone"] == "Asia/Shanghai"
    assert "precipitation_probability" in params["hourly"]


def test_no_when_falls_back_to_current_weather(monkeypatch):
    client = _Client([_geo(), _forecast()])
    _install(monkeypatch, client)

    assert asyncio.run(fetch_weather("北京")) == _SENTENCE
    assert "current" in client.calls[1][1], "没给时间就该问当前"


def test_date_beyond_the_forecast_window_is_out_of_range(monkeypatch):
    """Open-Meteo 只给约 15 天的预报，再远就 400 —— 这不是坏了，是太远。"""
    client = _Client([_geo(), _Response(400, {"reason": "out of allowed range"})])
    _install(monkeypatch, client)

    assert asyncio.run(fetch_weather_detail("北京", "2027-01-15 15:00")) == ("out_of_range", "")


def test_hour_missing_from_the_hourly_list_is_upstream(monkeypatch):
    client = _Client([_geo(), _hourly_payload(date="2026-12-21")])
    _install(monkeypatch, client)

    assert asyncio.run(fetch_weather_detail("北京", "2026-12-20 15:00")) == ("upstream", "")


# ── 出门建议：一句、分优先级、平常不说话 ─────────────────────────────────

def test_snow_outranks_everything_else():
    """雪 + 很冷 + 大风 → 只说最相关的那一句。"""
    assert advice_for(71, -20, 90, 8) == "有雪，路面滑，出门注意安全~"


def test_rain_from_code_or_from_probability():
    assert advice_for(61, 10, None, 2) == "有雨，记得带伞~"
    assert advice_for(3, 10, 50, 2) == "有雨，记得带伞~", "晴天码但降水概率到了也算"
    assert advice_for(3, 10, 49, 2) == "天气不错，适合出门~", "49% 不触发带伞，走兜底"


def test_cold_threshold_is_strictly_below_zero():
    assert advice_for(0, -10.1, 0, 1) == "很冷，注意防寒~"
    assert advice_for(0, -0.1, 0, 1) == "很冷，注意防寒~"
    assert advice_for(0, -4, 0, 3) == "很冷，注意防寒~"
    assert advice_for(0, 0, 0, 1) == "天气不错，适合出门~", "正好 0 不触发防寒（阈值是 <）"


def test_hot_and_windy_and_fog():
    assert advice_for(0, 30, 0, 1) == "天热，注意补水~"
    assert advice_for(0, 29.9, 0, 1) == "天气不错，适合出门~"
    assert advice_for(0, 10, 0, 6) == "风大，注意防风~"
    assert advice_for(0, 10, 0, 5) == "天气不错，适合出门~"
    assert advice_for(45, 10, 0, 1) == "有雾，路上慢点~"


def test_ordinary_weather_gets_fallback_advice():
    """所有阈值都没命中时给通用兜底，不再返回空串。"""
    assert advice_for(0, 15, 0, 2) == "天气不错，适合出门~"
    assert advice_for(2, 15, 10, 2) == "天气不错，适合出门~"


def test_forecast_sentence_carries_the_advice(monkeypatch):
    client = _Client([_geo(), _hourly_payload(weather_code=61, precipitation_probability=80)])
    _install(monkeypatch, client)

    status, sentence = asyncio.run(fetch_weather_detail("北京", "2026-12-20 15:00"))
    assert status == "ok"
    assert sentence.endswith("。有雨，记得带伞~"), sentence


def test_current_weather_sentence_carries_the_advice(monkeypatch):
    client = _Client([_geo(), _forecast(current={"apparent_temperature": -14.0})])
    _install(monkeypatch, client)

    sentence = asyncio.run(fetch_weather("北京"))
    assert sentence.endswith("。很冷，注意防寒~"), sentence


def test_weather_text_clear_sky():
    assert weather_text(0) == "晴天"


def test_wind_direction_north():
    assert wind_direction(0) == "北风"


def test_wind_level_crosses_11_kmh():
    assert wind_level(10.9) == 2
    assert wind_level(11) == 3
