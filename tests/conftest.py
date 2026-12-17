"""测试公共夹具。

`draft_guard` 会判「草稿里的时间槽是不是已经过去了」。测试里用的是固定日期
（2026-11-28 15:00 之类），跑着跑着就变成"过去"了 —— 那样这套断言会随时间腐烂。

所以这里把守卫的时钟钉在一个固定时刻（早于所有测试数据里的日期），
需要别的时刻的用例自己 monkeypatch `graph.nodes.guard._now` 即可。
"""

from __future__ import annotations

import os

# 单测硬关 LangSmith tracing —— 必须在 import app / langchain 之前设
# （langsmith 的 get_env_var 有 lru_cache，且 .env 里可能已开着）。
# 用赋值而不是 setdefault：测试也带真 key 跑，不关就会上传用户原话/预约信息。
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

from datetime import datetime
from pathlib import Path
from typing import Dict

import pytest

from boardgame_booking.graph.nodes import guard as guard_mod
from boardgame_booking.config.time_config import time_config


@pytest.fixture(autouse=True)
def frozen_guard_clock(monkeypatch):
    fixed = datetime(2026, 11, 27, 9, 0, tzinfo=time_config.BEIJING_TZ)
    monkeypatch.setattr(guard_mod, "_now", lambda: fixed)
    return fixed


@pytest.fixture(autouse=True)
def _diagnostics_in_tmp(tmp_path, monkeypatch):
    """测试不许往开发库的 turn_diagnostics 里写。

    每个用例都跑一遍 end_turn，没有这个夹具，跑一次测试就往 data/ 里灌几十行脏数据。
    """
    from boardgame_booking.graph import diagnostics

    monkeypatch.setattr(diagnostics, "DB_PATH", str(tmp_path / "turn_diagnostics.db"))
    return tmp_path


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    """真的 FastAPI app，但库指到 tmp_path —— 测试永远不写开发库。

    只隔离 auth 用的那个入口（`services.auth_service.shared_router`）：
    那正是注册/登录落库的地方；其余 provider 在 `SKIP_SYSTEM_INIT=1` 下不会被初始化。
    需要更多端点时，把 provider 的工厂也按同样方式 monkeypatch 到同一个 dsn。
    """
    from fastapi.testclient import TestClient

    from boardgame_booking.db.db_router import DatabaseRouter
    from boardgame_booking.services import auth_service

    dsn = f"sqlite:///{(tmp_path / 'app-test.db').as_posix()}"
    router = DatabaseRouter(dsn)
    monkeypatch.setattr(auth_service, "shared_router", lambda *args, **kwargs: router)
    from boardgame_booking import main as app_module

    with TestClient(app_module.app) as client:
        yield client
    router.close()


# ── 开发库守卫：测试不许写 data/boardgame_booking.db ──────────────────────
# 来由：`test_auth_session` 用真 app + 默认 DSN 注册用户，每跑一次 pytest
# 就多一个 `cookie-xxxxxxxx` 账号，攒到 295 个才发现。
# 光修一个测试不够 —— 这里统一拦：整轮测试前后，开发库这几张表的行数必须一致。
DEV_DB = Path(__file__).resolve().parents[1] / "data" / "boardgame_booking.db"
WATCHED_TABLES = ("users", "bookings", "user_behaviors", "turn_diagnostics", "user_preferences")
_DEV_SNAPSHOT: Dict[str, int] = {}


def _count_dev_tables() -> Dict[str, int]:
    if not DEV_DB.exists():
        return {}
    import sqlite3

    counts: Dict[str, int] = {}
    with sqlite3.connect(DEV_DB) as conn:
        existing = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for table in WATCHED_TABLES:
            if table in existing:
                counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    return counts


def pytest_configure(config):
    _DEV_SNAPSHOT.clear()
    _DEV_SNAPSHOT.update(_count_dev_tables())


def pytest_sessionfinish(session, exitstatus):
    after = _count_dev_tables()
    dirty = {
        table: (before, after.get(table))
        for table, before in _DEV_SNAPSHOT.items()
        if after.get(table) != before
    }
    if dirty:
        print("")
        print("[开发库被写脏] 测试前后行数不一致：")
        for table, (before, now) in dirty.items():
            print(f"  {table}: {before} → {now}")
        print("  有测试在用真 app / 默认 DSN 写 data/boardgame_booking.db。")
        print("  用 `app_client` 夹具（临时库），或自己 monkeypatch 数据源。")
        session.exitstatus = 1
