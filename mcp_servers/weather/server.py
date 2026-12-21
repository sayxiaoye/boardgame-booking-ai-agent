"""天气 MCP 服务：stdio 暴露 get_weather。

独立进程，不需要 API key。用 Open-Meteo 做地理编码和预报。
启动：python mcp_servers/weather/server.py（由 adapters/mcp/weather_client.py 拉起）
"""

from __future__ import annotations

import asyncio
import json

import httpx

try:
    from mcp.server.mcpserver import MCPServer
except ModuleNotFoundError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as MCPServer

mcp = MCPServer("weather", version="1.0.0")

# 单次 HTTP 的上限：比实测的冷连接耗时（geocoding 0.9s / forecast 2.2s）留出余量
_TIMEOUT = 2.5
# 整次调用的预算，按"要不要先去地理编码"分两档：
#   命中缓存 → 只剩一次预报请求，2.5s 够用；
#   冷启动   → geocoding + forecast 串行，冷连接实测就能到 3.2s，
#              给 2.5s 会出现"上游两次都 200、但结果为空的"约 20% 概率（实测 2/10）。
_BUDGET_CACHED = 2.5
_BUDGET_COLD = 4.0

# 城市 → (lat, lon, name)。桌游店只服务一个城市，命中率接近 100%；
# 上限只为防止有人拿它当通用地理编码器用。
_GEO_CACHE: dict[str, tuple[float, float, str]] = {}
_GEO_CACHE_MAX = 32

# 进程级的 HTTP 连接池：每次调用都新建 AsyncClient 就要重做一次 TLS 握手，
# 实测单次请求 0.9~2.6s；复用连接后是几十毫秒 —— 这比放宽预算有效得多。
_http_client: "httpx.AsyncClient | None" = None
_GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_CURRENT = (
    "temperature_2m,apparent_temperature,relative_humidity_2m,"
    "weather_code,wind_speed_10m,wind_direction_10m"
)
_HOURLY = (
    "temperature_2m,apparent_temperature,relative_humidity_2m,"
    "precipitation_probability,weather_code,wind_speed_10m,wind_direction_10m"
)
# 门店所在城市的时区：Open-Meteo 的 hourly 时间戳按这个时区返回，
# 必须和预约时间（北京时间 naive 字符串）对得上，不能让它按坐标猜（auto）。
_TZ = "Asia/Shanghai"

_WEATHER_TEXT = {
    0: "晴天",
    1: "晴间多云",
    2: "多云",
    3: "阴天",
    45: "雾",
    48: "大雾",
    51: "小毛毛雨",
    53: "毛毛雨",
    55: "大毛毛雨",
    56: "冻毛毛雨",
    57: "强冻毛毛雨",
    61: "小雨",
    63: "中雨",
    65: "大雨",
    66: "冻雨",
    67: "强冻雨",
    71: "小雪",
    73: "中雪",
    75: "大雪",
    77: "雪粒",
    80: "阵雨",
    81: "强阵雨",
    82: "大暴雨",
    85: "小雪阵",
    86: "大雪阵",
    95: "雷暴",
    96: "雷暴+冰雹",
    99: "强雷暴+冰雹",
}
_WIND_DIRS = ("北风", "东北风", "东风", "东南风", "南风", "西南风", "西风", "西北风")
_WIND_LEVELS = (1, 5, 11, 19, 28, 38, 49, 61, 74, 88, 102, 117, 133)


def weather_text(code: object) -> str:
    try:
        key = int(code)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return "未知天气"
    return _WEATHER_TEXT.get(key, "未知天气")


def wind_direction(deg: object) -> str | None:
    if deg is None:
        return None
    try:
        value = float(deg)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    index = int(round((value % 360) / 45)) % 8
    return _WIND_DIRS[index]


def wind_level(speed_kmh: object) -> int | None:
    """风速（km/h）转蒲福风级。刚好达到下一档阈值时进位。"""
    try:
        speed = float(speed_kmh)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    for index, bound in enumerate(_WIND_LEVELS):
        if speed < bound:
            return index
    return 12


def _round_half_up(value: object) -> int | None:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if number >= 0:
        return int(number + 0.5)
    return int(number - 0.5)


# ── 出门建议 ──────────────────────────────────────────────────────────────
# **阈值是初定值，非上线设定**：按本地气候再调（大连冬天体感常年为负）。
_COLD_FEELS = 0.0       # 体感 < 0°C → 注意防寒
_HOT_FEELS = 30.0       # 体感 ≥ 30°C  → 注意补水
_WINDY_LEVEL = 6        # 风级 ≥ 6    → 注意防风
_RAIN_PROB = 50         # 降水概率 ≥ 50% → 带伞（没有雨字码时也认）
_FALLBACK_ADVICE = "天气不错，适合出门~"
_SNOW_CODES = frozenset({71, 73, 75, 77, 85, 86})
_RAIN_CODES = frozenset({51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99})
_FOG_CODES = frozenset({45, 48})


def _as_float(value: object) -> float | None:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def advice_for(code: object, feels: object, precip: object = None, level: object = None) -> str:
    """按"会发生什么"给**一句**建议；命中多个只取最相关的那条（从高到低优先级）。

    所有阈值都没命中时给一句通用兜底，不再返回空串。
    """
    try:
        c = int(code)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        c = None

    if c in _SNOW_CODES:
        return "有雪，路面滑，出门注意安全~"
    p = _as_float(precip)
    if c in _RAIN_CODES or (p is not None and p >= _RAIN_PROB):
        return "有雨，记得带伞~"
    f = _as_float(feels)
    if f is not None and f < _COLD_FEELS:
        return "很冷，注意防寒~"
    if f is not None and f >= _HOT_FEELS:
        return "天热，注意补水~"
    lv = _as_float(level)
    if lv is not None and lv >= _WINDY_LEVEL:
        return "风大，注意防风~"
    if c in _FOG_CODES:
        return "有雾，路上慢点~"
    return _FALLBACK_ADVICE


def format_weather(
    *,
    name: str,
    temp: object,
    feels: object,
    humidity: object,
    code: object,
    wind_deg: object,
    wind_speed: object,
    low: object,
    high: object,
) -> str:
    """拼成一句话。**缺字段就少说一句**，不要因为少了湿度就整句消失。

    必须有的是城市、气温和天气代码：连气温或天气状况都没有，这句话就没有信息量了。
    体感、湿度、风向风级、当日高低温缺哪个就省略哪一句。
    """
    city = (name or "").strip()
    temp_i = _round_half_up(temp)
    if not city or code is None or temp_i is None:
        return ""
    feels_i = _round_half_up(feels)
    humidity_i = _round_half_up(humidity)
    low_i = _round_half_up(low)
    high_i = _round_half_up(high)

    head = f"{city}当前天气：{weather_text(code)}，气温{temp_i}°C"
    if feels_i is not None:
        head += f"（体感{feels_i}°C）"
    parts = [head]
    if humidity_i is not None:
        parts.append(f"湿度{humidity_i}%")
    direction = wind_direction(wind_deg)
    level = wind_level(wind_speed)
    if direction is not None and level is not None:
        parts.append(f"{direction}{level}级")
    line = "，".join(parts)
    if low_i is not None and high_i is not None:
        line += f"，今日{low_i}~{high_i}°C"
    advice = advice_for(code, feels, None, level)
    return f"{line}。{advice}" if advice else line


def _query_city(city: str) -> str:
    """城市由调用方给。天气服务不认识"门店在哪"，那是 `config/store.py` 的事。"""
    return (city or "").strip()


def _http() -> httpx.AsyncClient:
    """进程级连接池。每次调用新建 client 就要重做一次 TLS 握手（实测 0.9~2.6s）。"""
    global _http_client
    if _http_client is None:
        _http_client = httpx.AsyncClient(timeout=_TIMEOUT)
    return _http_client


async def _reset_http() -> None:
    """出过错就把连接池丢掉：复用一个已经断开的连接只会一直失败。"""
    global _http_client
    client, _http_client = _http_client, None
    if client is not None:
        try:
            await client.aclose()
        except Exception:
            pass


def cached_place(city: str):
    """已缓存的城市坐标 (lat, lon, name)，没有则 None。"""
    return _GEO_CACHE.get(_query_city(city))


def _remember(city: str, place: tuple[float, float, str]) -> None:
    if len(_GEO_CACHE) >= _GEO_CACHE_MAX:
        _GEO_CACHE.pop(next(iter(_GEO_CACHE)))
    _GEO_CACHE[city] = place


def parse_slot(when: object) -> tuple[str, int] | None:
    """""2026-12-20 15:00" → ("2026-12-20", 15)；认不出返回 None。"""
    text = str(when or "").strip().replace("T", " ")
    if not text:
        return None
    try:
        date_part, time_part = text.split(" ", 1)
        hour = int(time_part.split(":")[0])
    except (ValueError, IndexError):
        return None
    if len(date_part) != 10 or hour < 0 or hour > 23:
        return None
    return date_part, hour


def format_forecast(
    *,
    name: str,
    date_part: str,
    hour: int,
    temp: object,
    feels: object,
    precip: object,
    code: object,
    wind_deg: object,
    wind_speed: object,
) -> str:
    """预约时段那句话。字段缺了就少说一句（和 `format_weather` 同一套规矩）。"""
    city = (name or "").strip()
    temp_i = _round_half_up(temp)
    if not city or code is None or temp_i is None:
        return ""
    label = f"{date_part[5:].replace('-', '/')} {hour:02d}:00"
    head = f"{city}{label} 预计：{weather_text(code)}，气温{temp_i}°C"
    feels_i = _round_half_up(feels)
    if feels_i is not None:
        head += f"（体感{feels_i}°C）"
    parts = [head]
    precip_i = _round_half_up(precip)
    if precip_i is not None:
        parts.append(f"降水概率{precip_i}%")
    direction = wind_direction(wind_deg)
    level = wind_level(wind_speed)
    if direction is not None and level is not None:
        parts.append(f"{direction}{level}级")
    line = "，".join(parts)
    advice = advice_for(code, feels, precip, level)
    return f"{line}。{advice}" if advice else line


async def _lookup(
    city: str, client: httpx.AsyncClient, place=None, when: str = ""
) -> tuple[str, str]:
    """返回 (status, 句子)。status ∈ ok / no_city / upstream / out_of_range。"""
    slot = parse_slot(when)
    if place is not None:
        return await _at_time(client, place[0], place[1], place[2], slot)

    geo = await client.get(
        _GEO_URL,
        params={"name": _query_city(city), "count": 1, "language": "zh"},
    )
    if geo.status_code != 200:
        return "upstream", ""
    results = (geo.json() or {}).get("results") or []
    if not results:
        return "no_city", ""
    found = results[0]
    lat = found.get("latitude")
    lon = found.get("longitude")
    name = found.get("name") or ""
    if lat is None or lon is None:
        return "no_city", ""

    _remember(city, (float(lat), float(lon), name))
    return await _at_time(client, lat, lon, name, slot)


async def _at_time(client, lat, lon, name, slot) -> tuple[str, str]:
    """有预约时间就查那一刻的预报，没有就查"当前"。"""
    if slot is None:
        return await _forecast(client, lat, lon, name)
    return await _hourly(client, lat, lon, name, slot[0], slot[1])


async def _hourly(
    client: httpx.AsyncClient, lat, lon, name: str, date_part: str, hour: int
) -> tuple[str, str]:
    """预约时段的小时级预报。超出 Open-Meteo 的窗口（约 15 天）会返回 400 → out_of_range。"""
    response = await client.get(
        _FORECAST_URL,
        params={
            "latitude": lat,
            "longitude": lon,
            "hourly": _HOURLY,
            "start_date": date_part,
            "end_date": date_part,
            "temperature_unit": "celsius",
            "wind_speed_unit": "kmh",
            "timezone": _TZ,
        },
    )
    if response.status_code == 400:
        # 上游明说日期超窗口（"out of allowed range"）—— 不是坏了，是太远
        return "out_of_range", ""
    if response.status_code != 200:
        return "upstream", ""
    hourly = (response.json() or {}).get("hourly") or {}
    times = hourly.get("time") or []
    stamp = f"{date_part}T{hour:02d}:00"
    try:
        index = times.index(stamp)
    except ValueError:
        return "upstream", ""

    def pick(key):
        values = hourly.get(key) or []
        return values[index] if index < len(values) else None

    sentence = format_forecast(
        name=name,
        date_part=date_part,
        hour=hour,
        temp=pick("temperature_2m"),
        feels=pick("apparent_temperature"),
        precip=pick("precipitation_probability"),
        code=pick("weather_code"),
        wind_deg=pick("wind_direction_10m"),
        wind_speed=pick("wind_speed_10m"),
    )
    return ("ok", sentence) if sentence else ("upstream", "")


async def _forecast(client: httpx.AsyncClient, lat, lon, name: str) -> tuple[str, str]:
    forecast = await client.get(
        _FORECAST_URL,
        params={
            "latitude": lat,
            "longitude": lon,
            "current": _CURRENT,
            "daily": "temperature_2m_max,temperature_2m_min",
            "temperature_unit": "celsius",
            "wind_speed_unit": "kmh",
            "timezone": "auto",
            "forecast_days": 1,
        },
    )
    if forecast.status_code != 200:
        return "upstream", ""
    data = forecast.json() or {}
    current = data.get("current") or {}
    daily = data.get("daily") or {}
    highs = daily.get("temperature_2m_max") or []
    lows = daily.get("temperature_2m_min") or []
    # 没有当日高低温不算失败：少说"今日 8~15°C"这一句就够了
    sentence = format_weather(
        name=name,
        temp=current.get("temperature_2m"),
        feels=current.get("apparent_temperature"),
        humidity=current.get("relative_humidity_2m"),
        code=current.get("weather_code"),
        wind_deg=current.get("wind_direction_10m"),
        wind_speed=current.get("wind_speed_10m"),
        low=lows[0] if lows else None,
        high=highs[0] if highs else None,
    )
    return ("ok", sentence) if sentence else ("upstream", "")


async def fetch_weather_detail(city: str = "", when: str = "") -> tuple[str, str]:
    """查天气，返回 (status, 句子)。status ∈ ok / no_city / out_of_range / upstream / timeout。

    为什么要分：以前所有失败都是空串，日志里"城市不存在"和"超时"长得一样，
    没法判断该改文案还是该查网络。
    """
    key = _query_city(city)
    if not key:
        return "no_city", ""
    place = _GEO_CACHE.get(key)
    budget = _BUDGET_CACHED if place else _BUDGET_COLD
    try:
        return await asyncio.wait_for(_lookup(key, _http(), place, when), budget)
    except (asyncio.TimeoutError, httpx.TimeoutException):
        await _reset_http()
        return "timeout", ""
    except Exception:
        await _reset_http()
        return "upstream", ""


async def fetch_weather(city: str = "", when: str = "") -> str:
    """只取句子（空串表示这次没拿到，原因见 `fetch_weather_detail`）。"""
    status, text = await fetch_weather_detail(city, when)
    return text if status == "ok" else ""


@mcp.tool()
async def get_weather(city: str = "", when: str = "") -> str:
    """查天气：给了 `when`（"2026-12-20 15:00"）就查那一刻的预报，否则查当前。

    返回 `{"status": ..., "text": ...}` 的 JSON 字符串：status 区分
    ok / no_city / upstream / timeout / out_of_range（预约日期超出预报窗口，约 15 天），
    text 是给人看的那句话（失败时为空）。
    """
    status, text = await fetch_weather_detail(city, when)
    return json.dumps({"status": status, "text": text}, ensure_ascii=False)


if __name__ == "__main__":
    mcp.run(transport="stdio")
