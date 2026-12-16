"""本项目的 MCP 服务器清单：名字 → 怎么起、超时多少、要哪些环境变量。

**为什么集中在这里**：启动方式和超时是"配置"，不是"实现"。以前它们藏在
`weather_client.py` 里（`_DEFAULT_SERVER` + `Path(__file__).parents[2]`），
所以文件一搬家，那个相对层级就悄悄指错地方 —— 而且错误会被
`commit_write` 的天气分支吞掉，表现只是"约成之后没有天气"。

现在路径只有一个来源：**仓库根 / servers 目录 / 服务名**。客户端只认名字。

新增一个 MCP server 时改这一处：

    SERVERS = {"weather": WEATHER, "calendar": CALENDAR}
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Tuple

from boardgame_booking.config.paths import REPO_ROOT

# mcp_servers/ 在包外（独立进程，可单独部署）；从仓库根定位，不数 `parents[N]`
SERVERS_DIR = REPO_ROOT / "mcp_servers"


@dataclass(frozen=True)
class ServerSpec:
    """一个 MCP server 的启动方式。

    `script` 是仓库相对路径推导出来的绝对路径 —— 不要写死盘符，
    也不要用 `parents[N]` 数层级（那正是这里要消灭的脆弱点）。
    """

    name: str
    subdir: str                       # mcp_servers/<subdir>/server.py
    call_timeout: float = 3.0         # 单次调用上限（秒）
    env_keys: Tuple[str, ...] = ()    # 从父进程透传给子进程的变量名

    @property
    def script(self) -> Path:
        return SERVERS_DIR / self.subdir / "server.py"

    def command(self, script: Path | None = None) -> list[str]:
        """stdio 子进程的命令行（用当前解释器，避免 PATH 上另一个 python）。"""
        return [sys.executable, str(script or self.script)]

    def env(self, source=None) -> Dict[str, str]:
        """只挑声明过的变量 —— 白名单，不是整个 os.environ。"""
        source = os.environ if source is None else source
        return {key: source[key] for key in self.env_keys if source.get(key)}


WEATHER = ServerSpec(
    name="weather",
    subdir="weather",
    # 必须大于服务端的整次预算（命中缓存 2.5s / 冷启动 4.0s），
    # 否则客户端先放弃，表现为"约成之后偶尔没有天气"。
    call_timeout=5.0,
    env_keys=(),
)

SERVERS: Dict[str, ServerSpec] = {spec.name: spec for spec in (WEATHER,)}


def server(name: str) -> ServerSpec:
    try:
        return SERVERS[name]
    except KeyError:
        raise KeyError(f"未登记的 MCP server：{name}（可选：{', '.join(SERVERS)}）") from None
