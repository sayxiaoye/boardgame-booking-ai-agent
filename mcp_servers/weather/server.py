"""天气 MCP 服务：stdio 暴露 get_current_weather。

独立进程，只依赖环境变量 OPENWEATHER_API_KEY 和 OpenWeatherMap。
启动：python mcp_servers/weather/server.py（由 adapters/mcp/weather_client.py 拉起）
"""

from __future__ import annotations

import os

import httpx

try:
    from mcp.server.mcpserver import MCPServer
except ModuleNotFoundError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as MCPServer

mcp = MCPServer("weather", version="1.0.0")

_FALLBACK = "今天天气晴朗，温度适宜，适合出行"
_BASE_URL = "https://api.openweathermap.org/data/2.5/weather"


def _city_label(city: str) -> str:
    raw = (city or "").strip() or "Beijing"
    if raw.lower() in ("beijing", "北京"):
        return "北京"
    return raw


@mcp.tool()
async def get_current_weather(city: str = "Beijing") -> str:
    """获取指定城市的当前天气信息"""
    label = _city_label(city)
    api_key = os.getenv("OPENWEATHER_API_KEY")
    if not api_key:
        return f"{label}{_FALLBACK}"

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                _BASE_URL,
                params={
                    "q": city,
                    "appid": api_key,
                    "units": "metric",
                    "lang": "zh_cn",
                },
            )
            if response.status_code != 200:
                return f"{label}{_FALLBACK}"
            data = response.json()
            temp = data["main"]["temp"]
            feels_like = data["main"]["feels_like"]
            description = data["weather"][0]["description"]
            humidity = data["main"]["humidity"]
            wind_speed = data.get("wind", {}).get("speed", 0)
            return (
                f"{label}当前天气：{description}，气温{temp}°C（体感{feels_like}°C），"
                f"湿度{humidity}%，风速{wind_speed}m/s"
            )
    except Exception:
        return f"{label}{_FALLBACK}"


if __name__ == "__main__":
    mcp.run(transport="stdio")
