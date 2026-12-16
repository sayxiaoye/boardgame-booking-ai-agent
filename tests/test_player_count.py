"""人数：**这一层不猜中文数字**，只认阿拉伯数字。

为什么删掉「一个人 → 1」「两个人 → 2」：只特判 1 和 2 的结果是"2 能过、3 不能过"——
不是因为 3 少见，是因为有人先写了 1 和 2。而 NLU 本来就认得出中文写法
（实测「仨人」→3、「五个人」→5），这一层再枚举就永远落后一步。

保留阿拉伯数字：`"6"` 没有歧义，也不需要理解语言，属于确定性处理。
中文写法原样交回，下游 `parse_player_count` 读不出就返回 None，由流程追问 ——
**猜错比追问贵**：1 会被拿去算 min/max，判出"适合 2–5 人，现在是 1 人"这种假冲突。
"""

from __future__ import annotations

import pytest

from boardgame_booking.graph.pending import read_answer

PQ = {"id": "p", "expected": "slot_value", "missing": ["player_count"]}


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("6", 6),
        ("一共6个人", 6),
        ("12个人", 12),
    ],
)
def test_arabic_digits_are_read(raw, expected):
    assert read_answer(raw, PQ) == {"player_count": expected}


@pytest.mark.parametrize(
    "raw",
    [
        "我一个人",      # 曾经特判成 1
        "一个人",
        "单人",
        "两个人",        # 曾经特判成 2
        "我俩",
        "两位",
        "我们十一个人",   # 曾经因为含「一个人」被判成 1（真 bug）
        "二十一个人",
        "三个人",
        "仨人",
        "五个人",
        "十几个人",
        "一家三口",
    ],
)
def test_chinese_counts_are_left_to_the_nlu(raw):
    """一律原样交回：不猜，交给 NLU / 下游追问。"""
    assert read_answer(raw, PQ) == {"player_count": raw}
