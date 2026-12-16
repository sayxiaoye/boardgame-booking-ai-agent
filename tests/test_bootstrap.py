"""种子数据：数据在 config/，执行在 bootstrap/，读路径不写库。

这是 C 方案的验收。之前种子字面量塞在三个服务类里，且**读方法会顺手写库**：
`get_host_by_name` → `initialize_default_hosts()` → 空库就 INSERT。
实测一次 `get_host_by_name` 要 646 µs（其中 387 µs 是那次"要不要种"的检查）。

现在：
- `config/seed_*.py` 只放字面量（不许写逻辑，有守卫）
- `bootstrap/seed.py` 只在启动期写，且只在空表时写
- `services/` 的读方法只读；空表说明启动期没跑，记 error
"""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path

import pytest

import boardgame_booking.bootstrap.seed as seed_mod
import boardgame_booking.services.knowledge_service as ks
from boardgame_booking.db.db_router import close_shared, shared_router
from boardgame_booking.services.game_catalog_service import GameCatalogService
from boardgame_booking.services.host_service import HostService
from boardgame_booking.services.knowledge_service import KnowledgeService

ROOT = Path(__file__).resolve().parents[1]
from boardgame_booking.config.paths import PACKAGE_DIR


def _dsn(tmp_path: Path, name: str = "seed.db") -> str:
    return "sqlite:///" + (tmp_path / name).as_posix()


def test_seed_modules_hold_only_literals():
    """种子模块只能是"数据 + 一行 import"，不许长出逻辑（否则又变回服务）。"""
    allowed = (ast.ImportFrom, ast.Assign, ast.Expr)   # Expr = 模块 docstring
    for filename in ("seed_hosts.py", "seed_games.py", "seed_knowledge.py"):
        tree = ast.parse((PACKAGE_DIR / "config" / filename).read_text(encoding="utf-8"))
        offenders = [type(node).__name__ for node in tree.body if not isinstance(node, allowed)]
        assert not offenders, f"{filename} 里出现了非字面量语句：{offenders}"


def test_services_hold_no_seed_data():
    """services 里不许再有种子数据/种子方法（只看真实代码，不看注释）。"""
    offenders = []
    for path in (PACKAGE_DIR / "services").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("initialize_default_"):
                offenders.append(f"{path.name}:def {node.name}")
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "").startswith("initialize_default_"):
                offenders.append(f"{path.name}:call {node.func.attr}")
            if isinstance(node, ast.Attribute) and node.attr in ("default_hosts", "default_games", "default_knowledge"):
                offenders.append(f"{path.name}:{node.attr}")
    assert not offenders, f"services 又长出种子了：{offenders}"


def test_seed_hosts_and_games_are_idempotent(tmp_path):
    db = shared_router(_dsn(tmp_path))
    assert seed_mod.seed_hosts(db) == 8
    assert seed_mod.seed_games(db) == 6
    # 第二次什么都不做
    assert seed_mod.seed_hosts(db) == 0
    assert seed_mod.seed_games(db) == 0
    assert len(db.hosts.get_all_hosts()) == 8
    assert len(db.games.get_all_games()) == 6
    close_shared()


def test_seed_knowledge_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(ks, "embed_input", lambda text: [1.0, 0.0, 0.0, 0.0])
    svc = KnowledgeService(_dsn(tmp_path))
    asyncio.run(svc.initialize())

    assert asyncio.run(seed_mod.seed_knowledge(svc)) == 13
    assert asyncio.run(seed_mod.seed_knowledge(svc)) == 0
    assert len(svc.db.get_all_documents()) == 13
    close_shared()


def test_read_paths_do_not_write(tmp_path):
    """空库上读一次，不能顺手把种子写进去 —— 这是 C 方案的核心不变量。"""
    dsn = _dsn(tmp_path, "empty.db")
    hosts = HostService(dsn)
    assert hosts.get_all_hosts() == []
    assert hosts.get_host_by_name("陈屿") is None
    assert hosts.get_hosts_by_type("pro_host") == []

    assert GameCatalogService(dsn).list_games() == []
    assert shared_router(dsn).hosts.get_all_hosts() == [], "读路径不许写库"
    close_shared()


def test_validate_rejects_out_of_range_players(monkeypatch):
    monkeypatch.setattr(seed_mod, "GAMES", [
        {"name": "坏游戏", "min_players": 5, "max_players": 2,
         "duration_min": 60, "needs_host": False, "allowed_host_types": ["self_play"]},
    ])
    with pytest.raises(ValueError, match="人数区间"):
        seed_mod.validate()


def test_validate_rejects_unknown_host_type(monkeypatch):
    monkeypatch.setattr(seed_mod, "HOSTS", [
        {"name": "假人", "gender": "男", "host_types": ["no_such_type"], "specialty": "x"},
    ])
    with pytest.raises(ValueError, match="主持类型未知"):
        seed_mod.validate()


def test_new_database_has_no_recommendation_table(tmp_path):
    """推荐能力的数据层已删除：新库不该再有 user_recommendations 这张空表。

    原来它"既没实现（零调用），又占着一张表" —— 留着会给人一种"推荐功能存在"的错觉。
    """
    import sqlite3

    from boardgame_booking.db.base.session_manager import SessionManager

    path = tmp_path / "fresh.db"
    SessionManager("sqlite:///" + path.as_posix())
    tables = {r[0] for r in sqlite3.connect(path).execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "user_recommendations" not in tables
