"""`tools/backup_data.py`：SQLite online backup 与保留份数清理。"""

from __future__ import annotations

import sqlite3
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import backup_data as tool  # noqa: E402


def _make_db(path: Path, marker: str) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE items (name TEXT)")
    conn.execute("INSERT INTO items VALUES (?)", (marker,))
    conn.commit()
    conn.close()


def _read_items(path: Path):
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return [row[0] for row in conn.execute("SELECT name FROM items")]
    finally:
        conn.close()


def _stamp(hour: int, minute: int = 0, second: int = 0):
    return time.strptime(f"2026-12-22 {hour:02d}:{minute:02d}:{second:02d}", "%Y-%m-%d %H:%M:%S")


def test_backup_uses_sqlite_online_backup_and_includes_wal(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    source = data_dir / "boardgame_booking.db"
    conn = sqlite3.connect(source)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE items (name TEXT)")
    conn.execute("INSERT INTO items VALUES ('wal-row')")
    conn.commit()
    # 保持源连接打开，确认 backup API 复制的是已提交状态而不是裸文件拷贝
    try:
        dest, files, removed = tool.backup_all(data_dir, keep=7, prune=True, now=_stamp(12))
    finally:
        conn.close()
    assert files == ["boardgame_booking.db"]
    assert removed == []
    assert (dest / "boardgame_booking.db").is_file()
    assert _read_items(dest / "boardgame_booking.db") == ["wal-row"]


def test_backup_copies_both_databases(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _make_db(data_dir / "boardgame_booking.db", "booking")
    _make_db(data_dir / "checkpoints.db", "checkpoint")
    dest, files, _ = tool.backup_all(data_dir, now=_stamp(12))
    assert set(files) == {"boardgame_booking.db", "checkpoints.db"}
    assert _read_items(dest / "boardgame_booking.db") == ["booking"]
    assert _read_items(dest / "checkpoints.db") == ["checkpoint"]


def test_retention_only_prunes_backup_directories(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _make_db(data_dir / "boardgame_booking.db", "x")
    backups = data_dir / "backups"
    backups.mkdir()
    (backups / "not-a-backup").mkdir()
    for hour in (10, 11, 12):
        tool.backup_all(data_dir, keep=2, prune=True, now=_stamp(hour))
    remaining = sorted(p.name for p in backups.iterdir() if p.is_dir())
    assert remaining == ["20261222_110000", "20261222_120000", "not-a-backup"]
    assert (backups / "not-a-backup").is_dir(), "不能误删非时间戳目录"


def test_backup_fails_if_no_database_exists(tmp_path):
    data_dir = tmp_path / "empty"
    data_dir.mkdir()
    with pytest.raises(FileNotFoundError):
        tool.backup_all(data_dir)


def test_cli_writes_snapshot_and_reports_path(tmp_path, capsys):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _make_db(data_dir / "boardgame_booking.db", "cli")
    rc = tool.main(["--data-dir", str(data_dir), "--keep", "2"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "备份目录" in out
    snapshots = list((data_dir / "backups").iterdir())
    assert len(snapshots) == 1
    assert (snapshots[0] / "boardgame_booking.db").is_file()
