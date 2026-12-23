"""SQLite 一致性备份工具。

用 SQLite online backup API 备份 `boardgame_booking.db` 与 `checkpoints.db`
（含 WAL 中已提交的内容），不要直接复制带 `-wal` / `-shm` 的文件。

用法：

    python tools/backup_data.py
    python tools/backup_data.py --data-dir /app/data --keep 7
    python tools/backup_data.py --no-prune

默认备份到 `<DATA_DIR>/backups/<YYYYMMDD_HHMMSS>/`，并只清理同一备份根目录下
匹配时间戳命名的旧快照；`--keep` 初定 7 份（不是上线设定）。
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Iterable, List, Optional

ROOT = Path(__file__).resolve().parents[1]
DB_FILES = ("boardgame_booking.db", "checkpoints.db")
_BACKUP_NAME_RE = re.compile(r"^\d{8}_\d{6}$")


def resolve_data_dir(explicit: Optional[str] = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = (os.getenv("DATA_DIR") or "").strip()
    if env:
        path = Path(env).expanduser()
        return path if path.is_absolute() else ROOT / path
    try:
        from boardgame_booking.config.paths import DATA_DIR

        return Path(DATA_DIR)
    except Exception:
        return ROOT / "data"


def backup_database(source: Path, dest: Path) -> None:
    """用 SQLite backup API 生成一致性快照；源库不存在或快照失败时抛错。"""
    if not source.is_file():
        raise FileNotFoundError(f"数据库不存在：{source}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(source))
    try:
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def _new_backup_dir(backups_root: Path, now: Optional[time.struct_time] = None) -> Path:
    stamp = time.strftime("%Y%m%d_%H%M%S", now or time.localtime())
    candidate = backups_root / stamp
    suffix = 1
    while candidate.exists():
        candidate = backups_root / f"{stamp}_{suffix}"
        suffix += 1
    candidate.mkdir(parents=True)
    return candidate


def prune_backups(backups_root: Path, keep: int) -> List[Path]:
    """按时间戳目录名排序，只保留最近 `keep` 份；返回被删除的目录。"""
    if keep <= 0 or not backups_root.is_dir():
        return []
    candidates = sorted(
        path for path in backups_root.iterdir()
        if path.is_dir() and _BACKUP_NAME_RE.match(path.name)
    )
    removed: List[Path] = []
    for path in candidates[:-keep]:
        shutil.rmtree(path)
        removed.append(path)
    return removed


def backup_all(
    data_dir: Path,
    *,
    keep: int = 7,
    prune: bool = True,
    now: Optional[time.struct_time] = None,
) -> tuple[Path, List[str], List[Path]]:
    """备份 data_dir 下的业务库与 checkpoints；返回 (快照目录, 备份文件名, 清理目录)。"""
    data_dir = Path(data_dir)
    backups_root = data_dir / "backups"
    backups_root.mkdir(parents=True, exist_ok=True)
    dest_dir = _new_backup_dir(backups_root, now=now)
    backed_up: List[str] = []
    try:
        for name in DB_FILES:
            source = data_dir / name
            if not source.is_file():
                continue
            backup_database(source, dest_dir / name)
            backed_up.append(name)
    except Exception:
        # 半成品快照不留在备份目录里
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise
    if not backed_up:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise FileNotFoundError(f"在 {data_dir} 下没有找到可备份的数据库：{', '.join(DB_FILES)}")
    removed = prune_backups(backups_root, keep) if prune else []
    return dest_dir, backed_up, removed


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="备份 boardgame_booking.db 与 checkpoints.db")
    parser.add_argument("--data-dir", default=None, help="数据目录（默认为 DATA_DIR 或 <repo>/data）")
    parser.add_argument("--keep", type=int, default=7, help="保留最近几份快照（初定 7）")
    parser.add_argument("--no-prune", action="store_true", help="不清理旧快照")
    args = parser.parse_args(list(argv) if argv is not None else None)

    data_dir = resolve_data_dir(args.data_dir)
    try:
        dest, files, removed = backup_all(
            data_dir, keep=args.keep, prune=not args.no_prune
        )
    except Exception as exc:
        print(f"备份失败：{exc}")
        return 1
    print(f"备份目录：{dest}")
    print(f"已备份：{', '.join(files)}")
    for path in removed:
        print(f"已清理旧快照：{path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
