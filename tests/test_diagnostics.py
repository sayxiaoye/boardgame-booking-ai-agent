"""每轮诊断的落库与汇总。

它存在的理由：调检索阈值、看 NLU 判断准不准、查 missing 分布 ——
以前每次都要写临时脚本，写完删、下次重写。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from boardgame_booking.graph import diagnostics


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


def test_records_the_best_score_below_the_threshold(tmp_path):
    """没命中时也要留下"差多少分"—— 这是调阈值的唯一依据。"""
    db = _tmp_db(tmp_path)
    diagnostics.record(path="kb", top_score=None, best_score=0.52, db_path=db)
    diagnostics.record(path="kb", top_score=0.78, best_score=0.78, db_path=db)

    data = diagnostics.summary(db_path=db)

    assert data["path"] == {"kb": 2}
    assert data["missed_near_threshold"]["n"] == 1     # 只统计没命中（top_score 为空）的
    assert data["missed_near_threshold"]["max"] == 0.52


def test_old_table_without_best_score_gets_the_column_added(tmp_path):
    """老库里的表没有 best_score，打开时要自动补列，否则迁移就崩。"""
    db = str(tmp_path / "old.db")
    conn = sqlite3.connect(db)
    conn.execute(
        "create table turn_diagnostics (id integer primary key autoincrement, created_at text,"
        " user_id text, turn_no integer, fragment text, intent text, source_pref text,"
        " path text, top_score real, missing text, reply_len integer)"
    )
    conn.execute("insert into turn_diagnostics (created_at, fragment) values ('2026-01-01T00:00:00', '旧的')")
    conn.commit()
    conn.close()

    assert diagnostics.record(fragment="新的", best_score=0.6, db_path=db)

    conn = sqlite3.connect(db)
    rows = conn.execute("select fragment, best_score from turn_diagnostics order by id").fetchall()
    conn.close()
    assert rows[0] == ("旧的", None)
    assert rows[1] == ("新的", 0.6)


def test_records_stop_reason_and_counts_it(tmp_path):
    """记下"这一轮为什么结束" —— 以前完全没记，排查只能靠推断。"""
    db = _tmp_db(tmp_path)
    diagnostics.record(fragment="算了不要了", stop_reason="cancelled", db_path=db)
    diagnostics.record(fragment="延期？", stop_reason="draft_guard_asked", db_path=db)
    diagnostics.record(fragment="阿瓦隆怎么玩", db_path=db)          # 走完该走的，不记原因

    data = diagnostics.summary(db_path=db)

    assert data["stop_reason"] == {"cancelled": 1, "draft_guard_asked": 1, "-": 1}


def test_old_table_without_stop_reason_gets_the_column_added(tmp_path):
    """老库没有 stop_reason 列，打开时要补上，否则写入直接失败（而 record 又会把异常吞掉）。"""
    db = str(tmp_path / "old2.db")
    conn = sqlite3.connect(db)
    conn.execute(
        "create table turn_diagnostics (id integer primary key autoincrement, created_at text,"
        " user_id text, turn_no integer, fragment text, intent text, source_pref text,"
        " path text, top_score real, missing text, reply_len integer)"
    )
    conn.commit()
    conn.close()

    assert diagnostics.record(fragment="新的", stop_reason="cancelled", db_path=db)

    conn = sqlite3.connect(db)
    cols = {row[1] for row in conn.execute("pragma table_info(turn_diagnostics)")}
    value = conn.execute("select stop_reason from turn_diagnostics").fetchone()[0]
    conn.close()

    assert "stop_reason" in cols
    assert value == "cancelled"


def test_end_turn_derives_replied_or_silent(monkeypatch):
    """没记原因的轮次要能区分"说了一句"和"什么都没说"。

    光靠 `state.stop_reason` 的话，81 轮里有 80 轮是空的 —— 那条列就没有信息量。
    """
    from boardgame_booking.graph.nodes import finish

    captured = {}
    monkeypatch.setattr(finish.diagnostics, "record", lambda **kw: captured.update(kw))

    finish._record_diagnostics({"user_input": "x"}, "好的")
    assert captured["stop_reason"] == "replied"

    finish._record_diagnostics({"user_input": "x"}, "   ")
    assert captured["stop_reason"] == "silent"        # 这轮什么都没说 —— 才是要排查的

    finish._record_diagnostics({"user_input": "x", "stop_reason": "cancelled"}, "好的")
    assert captured["stop_reason"] == "cancelled"     # 有明确原因就用原因


def test_records_weather_status_and_counts_it(tmp_path):
    db = _tmp_db(tmp_path)
    diagnostics.record(fragment="约成了", weather="ok", db_path=db)
    diagnostics.record(fragment="约成了但天气挂了", weather="fail", db_path=db)
    diagnostics.record(fragment="随便问问", db_path=db)

    data = diagnostics.summary(db_path=db)
    assert data["weather"] == {"ok": 1, "fail": 1, "-": 1}


def test_end_turn_forwards_weather_diag(monkeypatch):
    from boardgame_booking.graph.nodes import finish

    captured = {}
    monkeypatch.setattr(finish.diagnostics, "record", lambda **kw: captured.update(kw))

    finish._record_diagnostics(
        {"user_input": "确认预约", "diag": {"weather": "ok"}},
        "预约成功",
    )
    assert captured["weather"] == "ok"


def test_records_elapsed_and_llm_calls_and_summarizes_latency(tmp_path):
    """耗时/调用次数落库；summary 给 min/p50/p95/max。"""
    db = _tmp_db(tmp_path)
    for ms, calls in [(100, 1), (200, 1), (300, 2), (400, 2), (1000, 4)]:
        diagnostics.record(fragment="x", elapsed_ms=ms, llm_calls=calls, db_path=db)

    data = diagnostics.summary(db_path=db)
    assert data["elapsed_ms"] == {"n": 5, "min": 100, "p50": 300, "p95": 1000, "max": 1000}
    assert data["llm_calls"] == {"n": 5, "min": 1, "p50": 2, "p95": 4, "max": 4}


def test_old_table_without_timing_gets_columns_added(tmp_path):
    """老库没有 elapsed_ms / llm_calls：打开时自动补列，老行留空。"""
    db = str(tmp_path / "old3.db")
    conn = sqlite3.connect(db)
    conn.execute(
        "create table turn_diagnostics (id integer primary key autoincrement, created_at text,"
        " user_id text, turn_no integer, fragment text, intent text, source_pref text,"
        " path text, top_score real, missing text, reply_len integer)"
    )
    conn.execute("insert into turn_diagnostics (created_at, fragment) values ('2026-01-01T00:00:00', '旧的')")
    conn.commit()
    conn.close()

    assert diagnostics.record(fragment="新的", elapsed_ms=1234, llm_calls=3, db_path=db)

    conn = sqlite3.connect(db)
    cols = {row[1] for row in conn.execute("pragma table_info(turn_diagnostics)")}
    rows = conn.execute("select fragment, elapsed_ms, llm_calls from turn_diagnostics order by id").fetchall()
    conn.close()
    assert {"elapsed_ms", "llm_calls"} <= cols
    assert rows[0] == ("旧的", None, None)
    assert rows[1] == ("新的", 1234, 3)


def test_timing_columns_ignore_non_numbers(tmp_path):
    db = _tmp_db(tmp_path)
    diagnostics.record(fragment="x", elapsed_ms="abc", llm_calls=None, db_path=db)
    conn = sqlite3.connect(db)
    row = conn.execute("select elapsed_ms, llm_calls from turn_diagnostics").fetchone()
    conn.close()
    assert row == (None, None)
