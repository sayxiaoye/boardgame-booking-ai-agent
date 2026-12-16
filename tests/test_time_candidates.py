"""候选日识别：用户在给选项时，系统该问，而不是猜。

「今天、明天都行」给了两个候选日、没有具体钟点 —— 交给模型抽时间槽时好时坏
（有时抽成时间槽、有时判"没太听清"）。这条规则把它变成确定性的：直接问"今天还是明天"。
"""

from __future__ import annotations

from boardgame_booking.graph.parse.time import candidate_days


def test_two_days_are_candidates():
    assert candidate_days("今天、明天都行") == ["今天", "明天"]


def test_order_follows_the_sentence():
    assert candidate_days("明天或者后天都行") == ["明天", "后天"]


def test_single_day_is_not_a_choice():
    """只给一个日子是正常回答，不该变成选择题。"""
    assert candidate_days("明天下午3点") == ["明天"]


def test_longest_word_wins():
    """「大后天」不能被拆成「后天」。"""
    assert candidate_days("大后天也行") == ["大后天"]


def test_duplicates_collapse():
    assert candidate_days("今天，今天下午都行") == ["今天"]


def test_no_day_mentioned():
    assert candidate_days("六个人，要专业主持") == []
