"""测试公共夹具。

`draft_guard` 会判「草稿里的时间槽是不是已经过去了」。测试里用的是固定日期
（2026-11-28 15:00 之类），跑着跑着就变成"过去"了 —— 那样这套断言会随时间腐烂。

所以这里把守卫的时钟钉在一个固定时刻（早于所有测试数据里的日期），
需要别的时刻的用例自己 monkeypatch `graph.nodes.guard._now` 即可。
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Dict

import pytest

# ── 测试环境变量：必须在任何 boardgame_booking import 之前设 ──────────────
# 1) 单测硬关 LangSmith tracing（langsmith 的 get_env_var 有 lru_cache，.env 里也可能开着）。
#    用赋值而不是 setdefault：测试也带真 key 跑，不关就会上传用户原话/预约信息。
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

# 1b) 安全开关在单测里固定回本地默认值，避免开发机 .env 改过生产开关导致用例漂移；
#     需要测开关的分支自己在用例里 monkeypatch.setenv。
os.environ["ADMIN_USERNAMES"] = ""
os.environ["ALLOW_REGISTRATION"] = "1"
os.environ["ENABLE_DOCS"] = "1"
os.environ["SESSION_COOKIE_SECURE"] = "0"
os.environ["CONSULT_REASON_ACT_MAX_TOOL_ROUNDS"] = "3"
os.environ["CONSULT_REASON_ACT_MAX_MODEL_CALLS"] = "4"
os.environ["CONSULT_REASON_ACT_MAX_TOOL_CALLS_PER_ROUND"] = "4"
os.environ["CONSULT_REASON_ACT_MAX_CLARIFY_ROUNDS"] = "2"
os.environ.pop("CORS_ORIGINS", None)
for _name in (
    "RATE_LIMIT_CHAT_COUNT",
    "RATE_LIMIT_CHAT_WINDOW_SECONDS",
    "RATE_LIMIT_AUTH_COUNT",
    "RATE_LIMIT_AUTH_WINDOW_SECONDS",
):
    os.environ.pop(_name, None)

# 2) 数据目录 / 数据库指到会话临时目录：config/paths.py 在 import 时读一次 DATA_DIR /
#    DATABASE_URL 并把 DEFAULT_DSN 绑进各处的默认参数，所以在这里设完之后，
#    SessionManager() / AuthService() / BookingDatabase() / 诊断库 / checkpoints
#    全部落在临时目录 —— 跑测试永远不会写 data/boardgame_booking.db。
_SESSION_DATA_DIR = tempfile.mkdtemp(prefix="boardgame-booking-tests-")
os.environ["DATA_DIR"] = _SESSION_DATA_DIR
os.environ["DATABASE_URL"] = (
    f"sqlite:///{Path(_SESSION_DATA_DIR, 'boardgame_booking.db').as_posix()}"
)
atexit.register(shutil.rmtree, _SESSION_DATA_DIR, ignore_errors=True)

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


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    """共享的 main.app 跨用例累计限流计数会误伤后面的用例；每个用例开始前清零。"""
    import sys

    main_module = sys.modules.get("boardgame_booking.main")
    if main_module is not None:
        limiter = getattr(getattr(main_module.app, "state", None), "rate_limiter", None)
        if limiter is not None:
            limiter.clear()
    yield


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    """真的 FastAPI app，但库指到 tmp_path —— 测试永远不写开发库。

    只隔离 auth 用的那个入口（`services.auth_service.shared_router`）：
    那正是注册/登录落库的地方；其余 provider 在 `SKIP_SYSTEM_INIT=1` 下不会被初始化。
    需要更多端点时，把 provider 的工厂也按同样方式 monkeypatch 到同一个 dsn。
    """
    from fastapi.testclient import TestClient

    from boardgame_booking.db.db_router import DatabaseRouter
    from boardgame_booking.services import auth_service, provider
    from boardgame_booking.services.conversation_service import ConversationService

    dsn = f"sqlite:///{(tmp_path / 'app-test.db').as_posix()}"
    router = DatabaseRouter(dsn)
    monkeypatch.setattr(auth_service, "shared_router", lambda *args, **kwargs: router)
    conversation_service = ConversationService(router=router)
    monkeypatch.setattr(provider, "conversation", lambda *args, **kwargs: conversation_service)
    from boardgame_booking import main as app_module

    with TestClient(app_module.app) as client:
        yield client
    router.close()


# ── 开发库守卫（兜底）：测试不许写 data/boardgame_booking.db ──────────────
# 来由：`test_auth_session` 用真 app + 默认 DSN 注册用户，每跑一次 pytest
# 就多一个 `cookie-xxxxxxxx` 账号，攒到 295 个才发现。
# 主隔离已经是文件顶部的 DATA_DIR / DATABASE_URL（指到会话临时目录）；
# 这里保留一道兜底：整轮测试前后，开发库这几张表的行数必须一致。
DEV_DB = Path(__file__).resolve().parents[1] / "data" / "boardgame_booking.db"
WATCHED_TABLES = (
    "users", "bookings", "user_behaviors", "turn_diagnostics", "user_preferences",
    "conversations", "conversation_messages",
)
_DEV_SNAPSHOT: Dict[str, int] = {}


def _count_dev_tables() -> Dict[str, int]:
    if not DEV_DB.exists():
        return {}
    import sqlite3

    counts: Dict[str, int] = {table: 0 for table in WATCHED_TABLES}
    with sqlite3.connect(DEV_DB) as conn:
        existing = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for table in WATCHED_TABLES:
            if table in existing:
                counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    return counts


def _seed_session_db() -> None:
    """会话临时库按 `config/seed_*.py` 播种主持人和游戏。

    这些测试以前读的是开发库里已播种的数据；现在测试库是全新的空库，
    这里用唯一的种子真相源补上 —— 测试不再依赖开发库当前内容。
    知识库要调 embedding，不在这里播。
    """
    from boardgame_booking.bootstrap.seed import seed_games, seed_hosts
    from boardgame_booking.db.db_router import shared_router

    db = shared_router()
    seed_hosts(db)
    seed_games(db)


def pytest_configure(config):
    _DEV_SNAPSHOT.clear()
    _DEV_SNAPSHOT.update(_count_dev_tables())
    _seed_session_db()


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
