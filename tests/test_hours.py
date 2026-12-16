"""营业时间从知识库读，不写死在代码里。

门店换季、节假日调整只需要在管理页改一条知识；如果写死在 `schedule.py`，
就得改代码 + 重启，而且"改哪个文件"对店里的人是不存在的信息。
"""

from __future__ import annotations

import pytest

from boardgame_booking.domain.factual import hours


@pytest.mark.parametrize(
    "text,expected",
    [
        ("桌游店每天 12:00 到 22:00 营业，全年无休。", (12, 22)),
        ("营业时间 12:00–22:00", (12, 22)),
        ("9:30至21:00", (9, 21)),
        ("早上 10:00 ~ 22:30", (10, 22)),
        ("下午两点到十点", None),        # 中文数字不猜，走默认 + warning
        ("营业时间待定", None),
        ("22:00 到 12:00", None),        # 反了也不认
    ],
)
def test_parse_known_shapes(text, expected):
    assert hours._parse(text) == expected


def test_reads_from_the_knowledge_base():
    """开发库里的那条「营业时间」就是 12:00–22:00 —— 读的是它，不是常量。"""
    assert hours.opening_hours() == (12, 22)
    assert hours.label() == "12:00–22:00"


def test_label_uses_the_given_hours():
    assert hours.label(9, 21) == "09:00–21:00"


def test_a_knowledge_change_is_visible_on_the_next_call(monkeypatch):
    """改了知识，**下一次调用**就要变 —— 这正是删掉缓存的理由。

    有缓存时这条只能靠"谁写谁清"保证；没有缓存，它是结构上成立的。
    """
    monkeypatch.setattr(hours, "_knowledge_texts", lambda: ["营业时间 9:00 到 21:00"])
    assert hours.opening_hours() == (9, 21)

    monkeypatch.setattr(hours, "_knowledge_texts", lambda: ["营业时间 11:00 到 23:00"])
    assert hours.opening_hours() == (11, 23), "同一个进程内必须立刻看到新值"


def test_schedule_stops_hardcoding_the_hours(monkeypatch):
    """把营业时间改成 9–21，11:00 就该算"不在营业时间"。"""
    from datetime import datetime

    import boardgame_booking.domain.factual.schedule as schedule

    eleven = datetime(2026, 11, 24, 11, 0)
    assert schedule.outside_business_hours(eleven) is True      # 12 点才开门

    monkeypatch.setattr(schedule, "opening_hours", lambda: (9, 21))
    assert schedule.outside_business_hours(eleven) is False     # 改成 9 点开门后，11 点在营业内


def test_unreadable_knowledge_falls_back_to_default(monkeypatch):
    monkeypatch.setattr(hours, "_knowledge_texts", lambda: [])
    assert hours.opening_hours() == hours.DEFAULT
