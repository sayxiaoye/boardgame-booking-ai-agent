"""每轮诊断的落库与汇总。

它存在的理由：调检索阈值、看 NLU 判断准不准、查 missing 分布 ——
以前每次都要写临时脚本，写完删、下次重写。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from agent_graph import diagnostics


def _tmp_db(tmp_path):
    return str(tmp_path / "diag.db")


def test_record_then_summary_counts_the_turn(tmp_path):
    db = _tmp_db(tmp_path)

    assert diagnostics.record(
        user_id="u1", turn_no=0, fragment="阿瓦隆怎么玩", intent="question",
        source_pref="kb", path="kb", top_score=0.86, missing=None, reply_len=42,
        db_path=db,
    )

    data = diagnostics.summary(db_path=db)
    assert data["turns"] == 1
    assert data["intent"] == {"question": 1}
    assert data["path"] == {"kb": 1}
    assert data["top_score"]["p50"] == 0.86


def test_summary_ignores_rows_outside_the_window(tmp_path):
    db = _tmp_db(tmp_path)
    diagnostics.record(fragment="旧的一轮", path="db", db_path=db)

    # 把这条改到 30 天前
    old = (datetime.now() - timedelta(days=30)).isoformat(timespec="seconds")
    conn = sqlite3.connect(db)
    conn.execute("update turn_diagnostics set created_at = ?", (old,))
    conn.commit()
    conn.close()

    assert diagnostics.summary(days=7, db_path=db)["turns"] == 0
    assert diagnostics.summary(days=60, db_path=db)["turns"] == 1


def test_record_never_raises_when_the_db_is_unusable(tmp_path):
    """诊断写不进去，不能影响用户看到回复。"""
    blocked = tmp_path / "a_directory"
    blocked.mkdir()

    assert diagnostics.record(fragment="随便", db_path=str(blocked)) is False


def test_fragment_is_truncated(tmp_path):
    db = _tmp_db(tmp_path)
    diagnostics.record(fragment="很" * 200, db_path=db)

    conn = sqlite3.connect(db)
    stored = conn.execute("select fragment from turn_diagnostics").fetchone()[0]
    conn.close()

    assert len(stored) == diagnostics.FRAGMENT_CHARS


def test_cleanup_drops_rows_older_than_the_keep_window(tmp_path):
    db = _tmp_db(tmp_path)
    diagnostics.record(fragment="新", db_path=db)

    conn = sqlite3.connect(db)
    old = (datetime.now() - timedelta(days=diagnostics.KEEP_DAYS + 1)).isoformat(timespec="seconds")
    conn.execute(
        "insert into turn_diagnostics (created_at, fragment) values (?, ?)", (old, "陈年")
    )
    conn.commit()
    diagnostics._cleanup(conn)
    conn.commit()
    left = [row[0] for row in conn.execute("select fragment from turn_diagnostics")]
    conn.close()

    assert left == ["新"]
