"""启动指纹：让"当前跑的是哪份代码、几篇知识、哪个端口"一眼可见。

为什么需要它
============
本次会话里同一类问题踩了两次，而且两次都不报错：

- 点「清空对话」报 404 —— 进程比代码早 47 分钟，路由压根没加载；
- 新写的游戏介绍检索不到 —— 知识库索引只在 `initialize()` 时建一次。

当时只能靠 `date -r` 比对文件时间、翻 `netstat` 找 PID 来猜。
一行启动日志就能省掉这些。

用法
====
`app.py` 的 lifespan 在系统初始化之后调用 `describe()`，打印 `startup_line()`，
并把结果挂到 `app.state.fingerprint`；`/health` 直接回这几项。
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from boardgame_booking.config.paths import DB_FILE, REPO_ROOT

PROJECT_ROOT = REPO_ROOT


def git_revision() -> str:
    """短 hash；有未提交改动时带 `+dirty`；拿不到 git 就返回 `nogit`。

    `+dirty` 很关键：改了代码但没重启进程时，它正好能指出"跑的不是你刚改的这份"。
    """
    try:
        def _run(*args: str) -> str:
            return subprocess.run(
                args, cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=3
            ).stdout.strip()

        revision = _run("git", "rev-parse", "--short", "HEAD")
        if not revision:
            return "nogit"
        return f"{revision}+dirty" if _run("git", "status", "--porcelain") else revision
    except Exception:
        return "nogit"


def knowledge_docs(db_path: Optional[str] = None) -> int:
    """活跃知识文档数。读库而不是问服务：服务要建索引，太重。"""
    try:
        conn = sqlite3.connect(db_path or str(DB_FILE))
        try:
            row = conn.execute(
                "select count(*) from knowledge_documents where is_active=1"
            ).fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()
    except Exception:
        return -1


def runtime_flags(argv: Optional[list] = None) -> Dict[str, Any]:
    """从命令行认出端口和 `--reload`。uvicorn 的参数就写在 argv 里。"""
    args = list(sys.argv if argv is None else argv)
    port = ""
    if "--port" in args:
        index = args.index("--port")
        port = args[index + 1] if index + 1 < len(args) else ""
    return {"pid": os.getpid(), "port": port, "reload": "--reload" in args}


def exposed() -> bool:
    """`/health` 要不要回指纹。生产用 `EXPOSE_FINGERPRINT=0` 关掉。

    启动日志照打 —— 日志在服务器上本来就有权限；`/health` 是**公开面**，
    git hash 会告诉外面的人"这份代码是哪一版、有没有未提交改动"。

    只认明确的关闭值（0/false/no/off）；没设或设成别的都当开启 ——
    开发环境默认就能看到，才是它存在的意义。
    """
    return os.getenv("EXPOSE_FINGERPRINT", "1").strip().lower() not in ("0", "false", "no", "off")


def describe(argv: Optional[list] = None) -> Dict[str, Any]:
    info: Dict[str, Any] = {"git": git_revision(), "knowledge_docs": knowledge_docs()}
    info.update(runtime_flags(argv))
    return info


def startup_line(info: Dict[str, Any]) -> str:
    port = info.get("port") or "?"
    reload_text = "是" if info.get("reload") else "否"
    return (
        f"[启动] 代码 {info.get('git')} · 知识库 {info.get('knowledge_docs')} 篇 · "
        f"pid {info.get('pid')} · 端口 {port} · --reload={reload_text}"
    )
