"""`tools/prune_checkpoints.py` 的守卫。

清理检查点是**不可逆**操作，所以这里钉住三件事：
解析前缀不能误伤（conversation_id 里有连字符）、dry-run 真的不删、只删给定的前缀。
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import prune_checkpoints as tool  # noqa: E402


def _make_db(path: Path, threads: dict[str, int]) -> Path:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE checkpoints (thread_id TEXT)")
    conn.execute("CREATE TABLE writes (thread_id TEXT)")
    for thread_id, count in threads.items():
        for _ in range(count):
            conn.execute("INSERT INTO checkpoints VALUES (?)", (thread_id,))
            conn.execute("INSERT INTO writes VALUES (?)", (thread_id,))
    conn.commit()
    conn.close()
    return path


def _make_users(path: Path, ids: list[int]) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")
    conn.executemany("INSERT INTO users (id) VALUES (?)", [(i,) for i in ids])
    conn.commit()
    conn.close()


def _threads(path: Path) -> dict[str, int]:
    conn = sqlite3.connect(path)
    rows = dict(conn.execute("SELECT thread_id, COUNT(*) FROM checkpoints GROUP BY 1"))
    conn.close()
    return rows


def test_thread_id_with_dashes_parses_to_the_right_user_key():
    """对话 id 是 UUID，自带连字符 —— 解析必须只取第一段数字。"""
    assert tool.user_key_of("conv-3-4cca4dc7-45f1-4591-a854-60ec4d9a5bf9") == "3"
    assert tool.user_key_of("conv-116-default") == "116"
    assert tool.user_key_of("user-1") is None
    assert tool.user_key_of("") is None


def test_dry_run_deletes_nothing(tmp_path, monkeypatch, capsys):
    db = _make_db(tmp_path / "ck.db", {"conv-116-default": 3, "conv-1-default": 2})
    users = tmp_path / "dev.db"
    _make_users(users, [1])
    monkeypatch.setattr(tool, "DEV_DB", users)
    monkeypatch.setattr(sys, "argv", ["prune", "--db", str(db), "--orphans"])

    tool.main()

    assert _threads(db) == {"conv-116-default": 3, "conv-1-default": 2}
    assert "dry-run" in capsys.readouterr().out


def test_apply_deletes_only_the_given_prefix(tmp_path, monkeypatch):
    db = _make_db(tmp_path / "ck.db", {"conv-116-default": 3, "conv-1-default": 2})
    users = tmp_path / "dev.db"
    _make_users(users, [1])
    monkeypatch.setattr(tool, "DEV_DB", users)
    monkeypatch.setattr(sys, "argv", ["prune", "--db", str(db), "--prefix", "conv-116-", "--apply"])

    tool.main()

    assert _threads(db) == {"conv-1-default": 2}, "别的用户的 thread 不能被动"


def test_orphans_keeps_threads_of_existing_users(tmp_path, monkeypatch):
    db = _make_db(tmp_path / "ck.db", {"conv-116-default": 3, "conv-2-default": 2})
    users = tmp_path / "dev.db"
    _make_users(users, [1, 2])
    monkeypatch.setattr(tool, "DEV_DB", users)
    monkeypatch.setattr(sys, "argv", ["prune", "--db", str(db), "--orphans", "--apply"])

    tool.main()

    assert _threads(db) == {"conv-2-default": 2}


def test_apply_writes_a_backup_first(tmp_path, monkeypatch):
    db = _make_db(tmp_path / "ck.db", {"conv-116-default": 1})
    users = tmp_path / "dev.db"
    _make_users(users, [])
    monkeypatch.setattr(tool, "DEV_DB", users)
    monkeypatch.setattr(sys, "argv", ["prune", "--db", str(db), "--orphans", "--apply"])

    tool.main()

    backups = list(tmp_path.glob("checkpoints-backup-*.db"))
    assert len(backups) == 1, "删之前必须留一份备份"
    assert _threads(backups[0]) == {"conv-116-default": 1}


def test_it_refuses_to_run_without_a_target(tmp_path, monkeypatch):
    db = _make_db(tmp_path / "ck.db", {"conv-1-default": 1})
    monkeypatch.setattr(sys, "argv", ["prune", "--db", str(db)])
    with pytest.raises(SystemExit):
        tool.main()
