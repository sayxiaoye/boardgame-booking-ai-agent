"""按 thread 前缀清理 LangGraph 的检查点库。

`data/checkpoints.db` 里的 `thread_id` 形如 `conv-<user_key>-<conversation_id>`
（见 `graph/graph.py::conv_thread_id`）。删账号不等于删检查点 —— 这两边没有任何
数据库关联，账号删了 thread 还在，于是一个 22 MB 的库全是孤儿。

用法：

    # 先看：哪些 thread 的主人不在了、各占多少
    python tools/prune_checkpoints.py --orphans

    # 真删某一条会话（按前缀）
    python tools/prune_checkpoints.py --prefix conv-116-

    # 真删所有孤儿 + 回收文件空间
    python tools/prune_checkpoints.py --orphans --apply --vacuum

`--apply` 才真的落盘；不带它就是 dry-run（只统计）。
落盘前会自动备份到 `data/checkpoints-backup-<时间>.db`。
"""

from __future__ import annotations

import argparse
import re
import shutil
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "data" / "checkpoints.db"
DEV_DB = ROOT / "data" / "boardgame_booking.db"

# `conv-<user_key>-<conversation_id>`；user_key 是 users.id 的字符串形式
THREAD_RE = re.compile(r"^conv-(\d+)-")


def existing_user_keys() -> set[str]:
    if not DEV_DB.exists():
        return set()
    with sqlite3.connect(DEV_DB) as conn:
        return {str(row[0]) for row in conn.execute("SELECT id FROM users")}


def list_threads(conn: sqlite3.Connection) -> list[tuple[str, int]]:
    return [
        (thread_id, count)
        for thread_id, count in conn.execute(
            "SELECT thread_id, COUNT(*) FROM checkpoints GROUP BY thread_id ORDER BY thread_id"
        )
    ]


def user_key_of(thread_id: str) -> str | None:
    match = THREAD_RE.match(thread_id or "")
    return match.group(1) if match else None


def main() -> int:
    parser = argparse.ArgumentParser(description="按 thread 前缀清理检查点")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--prefix", default="", help="只处理这个 thread_id 前缀（如 conv-116-）")
    parser.add_argument("--orphans", action="store_true", help="处理所有主人已不存在的 thread")
    parser.add_argument("--apply", action="store_true", help="真的删（默认只统计）")
    parser.add_argument("--vacuum", action="store_true", help="删完 VACUUM 回收文件空间")
    args = parser.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"没有这个库：{db_path}")
        return 1
    if not (args.prefix or args.orphans):
        parser.error("要么 --prefix，要么 --orphans")

    users = existing_user_keys()
    conn = sqlite3.connect(db_path)
    threads = list_threads(conn)
    size_before = db_path.stat().st_size

    if args.prefix:
        targets = [t for t, _ in threads if t.startswith(args.prefix)]
    else:
        targets = [
            t for t, _ in threads
            if (user_key_of(t) is not None and user_key_of(t) not in users)
        ]

    print(f"库 {db_path.name}：{len(threads)} 个 thread，{size_before / 1024 / 1024:.1f} MB")
    print(f"现有用户键：{sorted(users) or '（空）'}")
    if not targets:
        print("没有匹配的 thread，什么都不用做。")
        return 0

    saved = sum(count for t, count in threads if t in set(targets))
    print(f"命中 {len(targets)} 个 thread，共 {saved} 条检查点：")
    for thread_id in targets[:20]:
        count = dict(threads)[thread_id]
        print(f"  {thread_id}  ({count})")
    if len(targets) > 20:
        print(f"  …… 另外 {len(targets) - 20} 个")

    if not args.apply:
        print("\n这是 dry-run。加 --apply 才真的删。")
        return 0

    backup = db_path.with_name(f"checkpoints-backup-{time.strftime('%Y%m%d-%H%M%S')}.db")
    shutil.copy2(db_path, backup)
    print(f"\n已备份 → {backup.name}")

    deleted_writes = 0
    deleted_checks = 0
    for thread_id in targets:
        deleted_writes += conn.execute(
            "DELETE FROM writes WHERE thread_id = ?", (thread_id,)
        ).rowcount
        deleted_checks += conn.execute(
            "DELETE FROM checkpoints WHERE thread_id = ?", (thread_id,)
        ).rowcount
    conn.commit()
    print(f"删除检查点 {deleted_checks} 行、写入 {deleted_writes} 行")

    if args.vacuum:
        conn.execute("VACUUM")
        print("VACUUM 完成")

    conn.close()
    size_after = db_path.stat().st_size
    print(f"文件：{size_before / 1024 / 1024:.1f} MB → {size_after / 1024 / 1024:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
