"""每轮对话的诊断记录。

为什么记录
==========
调检索阈值、看 NLU 判断准不准、查 `missing` 哪类最多 —— 以前每次都要写临时脚本，
脚本用完就删，下次重写。这里的取舍：

- **独立一张表** `turn_diagnostics`，与业务表无关、不加外键：它是观测数据，不是领域数据；
- **只有一个写入点**：`end_turn`。任何异常都吞掉 —— 诊断写不进去，不能让用户看不到回复；
- 只存"判断依据"的最小集合：NLU 猜的来源、实际走了哪条路、检索最高分、缺哪类信息；
- 用户原话只留前 60 字：调阈值需要它，但不必留全量；
- 保留 7 天，每 200 次写入清理一次（不做定时任务，开发期够用）。

怎么用
======
    .venv/Scripts/python.exe tools/turn_stats.py     # 看分布
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional

DB_PATH = "data/smart_appointment.db"
KEEP_DAYS = 7
CLEAN_EVERY = 200
FRAGMENT_CHARS = 60

_SCHEMA = """
create table if not exists turn_diagnostics (
    id          integer primary key autoincrement,
    created_at  text    not null,
    user_id     text,
    turn_no     integer,
    fragment    text,
    intent      text,
    source_pref text,
    path        text,
    top_score   real,
    missing     text,
    reply_len   integer
)
"""

_writes_since_clean = 0


def _connect(db_path: Optional[str] = None) -> sqlite3.Connection:
    path = db_path or DB_PATH
    conn = sqlite3.connect(path, timeout=3)
    conn.execute(_SCHEMA)
    return conn


def record(
    *,
    user_id: Any = None,
    turn_no: Any = None,
    fragment: str = "",
    intent: Any = None,
    source_pref: Any = None,
    path: Any = None,
    top_score: Any = None,
    missing: Any = None,
    reply_len: int = 0,
    db_path: Optional[str] = None,
) -> bool:
    """写一条。返回是否写成 —— 调用方不该关心，它永远不抛。"""
    global _writes_since_clean
    try:
        conn = _connect(db_path)
        try:
            conn.execute(
                "insert into turn_diagnostics"
                " (created_at, user_id, turn_no, fragment, intent, source_pref, path, top_score, missing, reply_len)"
                " values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    datetime.now().isoformat(timespec="seconds"),
                    None if user_id is None else str(user_id),
                    turn_no,
                    (str(fragment or "")[:FRAGMENT_CHARS]),
                    intent,
                    source_pref,
                    path,
                    float(top_score) if isinstance(top_score, (int, float)) else None,
                    None if missing is None else str(missing),
                    reply_len,
                ),
            )
            _writes_since_clean += 1
            if _writes_since_clean >= CLEAN_EVERY:
                _writes_since_clean = 0
                _cleanup(conn)
            conn.commit()
            return True
        finally:
            conn.close()
    except Exception:
        return False


def _cleanup(conn: sqlite3.Connection) -> None:
    cutoff = (datetime.now() - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
    conn.execute("delete from turn_diagnostics where created_at < ?", (cutoff,))


def summary(days: int = KEEP_DAYS, db_path: Optional[str] = None) -> Dict[str, Any]:
    """按天窗口汇总：意图分布、走了哪条路、检索分数分位、缺哪类信息。"""
    cutoff = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            "select intent, path, top_score, missing from turn_diagnostics where created_at >= ?",
            (cutoff,),
        ).fetchall()
    finally:
        conn.close()

    def _counts(index: int) -> Dict[str, int]:
        result: Dict[str, int] = {}
        for row in rows:
            key = row[index] or "-"
            result[str(key)] = result.get(str(key), 0) + 1
        return dict(sorted(result.items(), key=lambda item: -item[1]))

    scores = sorted(row[2] for row in rows if row[2] is not None)

    def _pct(p: float) -> Optional[float]:
        if not scores:
            return None
        index = min(len(scores) - 1, max(0, int(round(p * (len(scores) - 1)))))
        return round(scores[index], 3)

    return {
        "turns": len(rows),
        "intent": _counts(0),
        "path": _counts(1),
        "missing": _counts(3),
        "top_score": {
            "n": len(scores),
            "min": round(scores[0], 3) if scores else None,
            "p50": _pct(0.5),
            "p90": _pct(0.9),
            "max": round(scores[-1], 3) if scores else None,
        },
    }
