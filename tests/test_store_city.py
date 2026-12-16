"""门店配置的单一真相源：城市只在 `config/store.py` 出现一次。

来由：天气链路上"大连市"被写了两遍（`graph/nodes/commit.py` 一处、
`mcp_servers/weather/server.py` 的四个默认值各自一遍）。改门店城市要翻三个文件，
而且天气服务本来就不该知道"这家店在哪" —— 它只回答"你给的城市"。

这条守的是**结构**，不是某个字符串：
- 只有 `config/store.py` 允许出现那个城市名；
- 调用方（commit）必须把 `CITY` 传下去；
- 天气服务没有自己的城市默认值。
"""

from __future__ import annotations

import re
from pathlib import Path

from boardgame_booking.config.paths import PACKAGE_DIR
from boardgame_booking.config.store import CITY

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIRS = ("graph", "api", "services", "domain", "db", "web", "bootstrap", "adapters")
TOP_DIRS = ("mcp_servers", "tools")        # 包外：独立进程 / 运维脚本
SKIP_PARTS = {"__pycache__"}


def _files():
    bases = [PACKAGE_DIR / d for d in PACKAGE_DIRS] + [ROOT / d for d in TOP_DIRS]
    for base in bases:
        for path in base.rglob("*.py"):
            if SKIP_PARTS & set(path.parts):
                continue
            yield path


def test_the_city_literal_lives_only_in_config_store():
    offenders = [
        f"{path.relative_to(ROOT)}:{number}"
        for path in _files()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if CITY in line
    ]
    assert offenders == [], (
        f"城市名只该写在 config/store.py，这些地方又写了一遍：{offenders}"
    )


def test_the_weather_node_asks_for_the_configured_city():
    """天气节点（不是 commit）负责拿城市 —— 拿天气是只读的外部调用。"""
    source = (PACKAGE_DIR / "graph" / "nodes" / "weather.py").read_text(encoding="utf-8")
    assert "from boardgame_booking.config.store import CITY" in source
    assert re.search(r"await fetch\(CITY", source), "天气节点必须把 CITY 传下去"

    commit = (PACKAGE_DIR / "graph" / "nodes" / "commit.py").read_text(encoding="utf-8")
    assert "CITY" not in commit, "commit 只写库，不该再管天气"


def test_the_weather_server_has_no_default_city():
    """服务端签名里不该出现城市字面量：不给城市就是 no_city。"""
    source = (ROOT / "mcp_servers" / "weather" / "server.py").read_text(encoding="utf-8")
    for signature in re.findall(r"def (?:fetch_weather|fetch_weather_detail|get_weather)\(([^)]*)\)", source):
        assert "city" in signature
        assert "=" in signature, "签名里要带默认值（空串）"
        assert '""' in signature, f"默认值应是空串而不是城市名：{signature}"


def test_the_weather_client_has_no_default_city():
    """客户端也不猜城市：漏传时服务端回 no_city，不要悄悄查北京。"""
    source = (PACKAGE_DIR / "adapters" / "mcp" / "weather_client.py").read_text(encoding="utf-8")
    for signature in re.findall(r"async def (?:fetch|_arun)\(([^)]*)\)", source):
        assert "city" in signature
        assert 'city: str = ""' in signature, f"默认值应是空串：{signature}"
