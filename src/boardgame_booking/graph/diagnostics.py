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

from boardgame_booking.config.paths import DB_FILE

DB_PATH = str(DB_FILE)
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
    stop_reason text,          -- state 的原因；没有时是 replied / silent
    top_score   real,
    missing     text,
    reply_len   integer,
    weather     text,          -- 约成后天气：ok / no_city / upstream / timeout / error / skip；旧数据可能还有 fail
    elapsed_ms  integer,       -- 本轮耗时（毫秒）：chat 入口开始 → end_turn 前
    llm_calls   integer,       -- 本轮聊天模型调用次数（on_chat_model_start 计数，不含 embedding）
    llm_error   text           -- 本轮第一次被捕获的 LLM 异常：timeout / rate_limit / auth / other
)
"""

_writes_since_clean = 0


# 后加的列：sqlite 的 create table if not exists 不会补列，只能自己 alter
_EXTRA_COLUMNS = {
    "best_score": "real", "stop_reason": "text", "weather": "text",
    "elapsed_ms": "integer", "llm_calls": "integer", "llm_error": "text",
}


def _connect(db_path: Optional[str] = None) -> sqlite3.Connection:
    path = db_path or DB_PATH
    conn = sqlite3.connect(path, timeout=3)
    conn.execute(_SCHEMA)
    _add_missing_columns(conn)
    return conn


def _add_missing_columns(conn: sqlite3.Connection) -> None:
    present = {row[1] for row in conn.execute("pragma table_info(turn_diagnostics)")}
    for name, decl in _EXTRA_COLUMNS.items():
        if name not in present:
            conn.execute(f"alter table turn_diagnostics add column {name} {decl}")
    conn.commit()


def _int_or_none(value: Any) -> Optional[int]:
    """耗时/次数列只存整数；None 或非数字就当没有。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def record(
    *,
    user_id: Any = None,
    turn_no: Any = None,
    fragment: str = "",
    intent: Any = None,
    source_pref: Any = None,
    path: Any = None,
    stop_reason: Any = None,
    top_score: Any = None,
    best_score: Any = None,
    missing: Any = None,
    reply_len: int = 0,
    weather: Any = None,
    elapsed_ms: Any = None,
    llm_calls: Any = None,
    llm_error: Any = None,
    db_path: Optional[str] = None,
) -> bool:
    """写一条。返回是否写成 —— 调用方不该关心，它永远不抛。"""
    global _writes_since_clean
    try:
        conn = _connect(db_path)
        try:
            conn.execute(
                "insert into turn_diagnostics"
                " (created_at, user_id, turn_no, fragment, intent, source_pref, path,"
                "  stop_reason, top_score, best_score, missing, reply_len, weather,"
                "  elapsed_ms, llm_calls, llm_error)"
                " values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    datetime.now().isoformat(timespec="seconds"),
                    None if user_id is None else str(user_id),
                    turn_no,
                    (str(fragment or "")[:FRAGMENT_CHARS]),
                    intent,
                    source_pref,
                    path,
                    stop_reason,
                    float(top_score) if isinstance(top_score, (int, float)) else None,
                    float(best_score) if isinstance(best_score, (int, float)) else None,
                    None if missing is None else str(missing),
                    reply_len,
                    None if weather is None else str(weather),
                    _int_or_none(elapsed_ms),
                    _int_or_none(llm_calls),
                    None if llm_error is None else str(llm_error),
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
            "select intent, path, top_score, missing, best_score, stop_reason, weather,"
            " elapsed_ms, llm_calls, llm_error"
            " from turn_diagnostics where created_at >= ?",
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
    elapsed = sorted(row[7] for row in rows if row[7] is not None)
    calls = sorted(row[8] for row in rows if row[8] is not None)

    def _pct(values: list, p: float) -> Optional[float]:
        """线性插值太绕，按 nearest-rank 取：没数据 → None。"""
        if not values:
            return None
        index = min(len(values) - 1, max(0, int(round(p * (len(values) - 1)))))
        return round(values[index], 3)

    def _stats(values: list) -> Dict[str, Any]:
        if not values:
            return {"n": 0, "min": None, "p50": None, "p95": None, "max": None}
        return {
            "n": len(values),
            "min": values[0],
            "p50": _pct(values, 0.5),
            "p95": _pct(values, 0.95),
            "max": values[-1],
        }

    # 没命中时最接近阈值是多少 —— 阈值定高了的直接证据
    missed = sorted(
        row[4] for row in rows if row[1] == "kb" and row[2] is None and row[4] is not None
    )

    return {
        "turns": len(rows),
        "missed_near_threshold": {
            "n": len(missed),
            "max": round(missed[-1], 3) if missed else None,
            "p90": round(missed[int(len(missed) * 0.9) - 1], 3) if missed else None,
        },
        "intent": _counts(0),
        "path": _counts(1),
        # 这一轮为什么结束（None = 走完了该走的）。以前完全没记，排查只能靠推断
        "stop_reason": _counts(5),
        "weather": _counts(6),
        "missing": _counts(3),
        "top_score": {
            "n": len(scores),
            "min": round(scores[0], 3) if scores else None,
            "p50": _pct(scores, 0.5),
            "p90": _pct(scores, 0.9),
            "max": round(scores[-1], 3) if scores else None,
        },
        # 一轮走了多久、调了几次模型（老数据这两列为空，n 只数有值的行）
        "elapsed_ms": _stats(elapsed),
        "llm_calls": _stats(calls),
        # LLM 失败分类（没失败是 -）
        "llm_error": _counts(9),
    }
