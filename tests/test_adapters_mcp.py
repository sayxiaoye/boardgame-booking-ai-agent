"""适配器层的边界守卫。

`adapters/` 是**叶子**：它只懂"怎么连外部系统"，不懂任何业务。
所以它不许 import 应用里的其它层 —— 一旦它开始 import `domain`，
"换掉 MCP、业务不受影响"这句话就不成立了。

另外两条防的是**搬家事故**：路径和超时曾经写在客户端里（`parents[2]`），
文件一挪就指错地方，而错误被业务层吞掉，表现只是"约成后没有天气"。
现在它们只能来自 `config/mcp_servers.py`，这里把这件事钉住。
"""

from __future__ import annotations

import ast
from pathlib import Path

from boardgame_booking.config.mcp_servers import SERVERS, server

ROOT = Path(__file__).resolve().parents[1]
from boardgame_booking.config.paths import PACKAGE_DIR
FORBIDDEN = ("graph", "domain", "api", "db", "services", "web")


def _imported_roots(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    roots: set[str] = set()
    def root_of(name: str) -> str:
        return name.removeprefix("boardgame_booking.").split(".")[0]

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(root_of(alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(root_of(node.module))
    return roots


def test_adapters_never_import_the_application_layers():
    offenders = {}
    for file in (PACKAGE_DIR / "adapters").rglob("*.py"):
        bad = _imported_roots(file) & set(FORBIDDEN)
        if bad:
            offenders[str(file.relative_to(ROOT))] = sorted(bad)
    assert offenders == {}, f"适配器层反向依赖了业务层：{offenders}"


def test_every_registered_server_script_exists():
    missing = [name for name, spec in SERVERS.items() if not spec.script.is_file()]
    assert missing == [], f"MCP server 脚本不存在：{missing}（改过目录？）"


def test_client_defaults_come_from_the_registry():
    """客户端默认的脚本和超时必须等于清单里的 —— 不允许在客户端另写一份。"""
    from boardgame_booking.adapters.mcp.weather_client import WeatherMcpClient

    spec = server("weather")
    client = WeatherMcpClient()

    assert client._server_script == spec.script
    assert client._call_timeout == spec.call_timeout


def test_env_passes_only_declared_keys():
    spec = server("weather")
    passed = spec.env(source={"OPENWEATHER_API_KEY": "k", "PATH": "/usr/bin"})

    assert passed == {}, "天气服务不需要密钥，白名单为空"
