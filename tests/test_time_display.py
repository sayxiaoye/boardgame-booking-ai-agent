"""展示层的时间格式。

分工：`format_datetime` 给机器看（写库、比对），`format_display` 给人看（摘要、回显）。
两者不能混：库里必须是 `2026-12-05 15:00`，念给用户要"12月5日（周六）15:00"。
"""

from __future__ import annotations

from datetime import datetime

import pytest

from boardgame_booking.config.time_config import time_config

NOW = datetime(2026, 12, 1, 10, 0)  # 周二上午


@pytest.mark.parametrize(
    "value,expected",
    [
        ("2026-12-01 15:00", "今天 15:00"),
        ("2026-12-02 09:30", "明天 9:30"),
        ("2026-12-03 20:00", "后天 20:00"),
        ("2026-11-30 15:00", "昨天 15:00"),
        ("2026-12-05 15:00", "12月5日（周六）15:00"),
        ("2027-01-02 15:00", "2027年1月2日（周六）15:00"),
        ("2026-12-05T15:00:00+08:00", "12月5日（周六）15:00"),
    ],
)
def test_reads_like_a_person_said_it(value, expected):
    assert time_config.format_display(value, now=NOW) == expected


def test_accepts_datetime_too():
    assert time_config.format_display(datetime(2026, 12, 5, 15, 0), now=NOW) == "12月5日（周六）15:00"


def test_keeps_the_original_when_it_cannot_parse():
    """展示层不该因为一个怪值抛错，原样吐回去就行。"""
    assert time_config.format_display("周六下午3点", now=NOW) == "周六下午3点"
    assert time_config.format_display(None, now=NOW) == ""
    assert time_config.format_display("", now=NOW) == ""


def test_machine_format_is_untouched():
    """写库用的仍然是 ISO 形态 —— 别让"好看"渗进存储。"""
    assert time_config.format_datetime(datetime(2026, 12, 5, 15, 0)) == "2026-12-05 15:00"


def test_format_display_day_has_no_clock():
    from datetime import datetime

    from boardgame_booking.config.time_config import time_config

    now = datetime(2026, 12, 2, 9, 0)
    assert time_config.format_display_day("2026-12-02 15:00", now=now) == "今天"
    assert time_config.format_display_day("2026-12-03 15:00", now=now) == "明天"
    assert time_config.format_display_day("2026-12-05 15:00", now=now) == "12月5日（周六）"


def test_factual_answers_never_echo_machine_time():
    """事实层的「谁有空」也必须说人话 —— 曾经吐过 2026-12-03 15:00。"""
    from datetime import datetime, timedelta

    from boardgame_booking.domain.factual.responder import FactualResponder

    moment = (datetime.now() + timedelta(days=1)).replace(
        hour=15, minute=0, second=0, microsecond=0
    )
    replied = FactualResponder()._moment("陈屿", moment, [])

    assert "2026-" not in replied, replied
    assert "陈屿" in replied
    assert "15:00" in replied


def test_factual_moment_leads_with_time():
    """「明天 15:00，陈屿有空」—— 时间前置（docs/reply-style.md §二）。

    反例是「陈屿在明天 15:00有空」：主语卡在时间前面，读者要多扫一眼。
    """
    from datetime import datetime, timedelta

    from boardgame_booking.domain.factual.responder import FactualResponder

    moment = (datetime.now() + timedelta(days=1)).replace(
        hour=15, minute=0, second=0, microsecond=0
    )
    text = FactualResponder()._moment("陈屿", moment, [])

    assert text.startswith("明天 15:00"), text
    assert "陈屿" in text
