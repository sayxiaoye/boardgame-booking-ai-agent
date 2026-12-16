"""时长解析：`"三个半小时"` → 210 分钟。

这里全部用正则咬边界，不用 `"1.5" in text` 这种子串判断 ——
那条老实现会把 **"11.5小时"** 也算成 90 分钟（含 "1.5"），而且认不出"三个半小时"。
"""

from __future__ import annotations

import pytest

from boardgame_booking.graph.parse.duration import normalize_duration


@pytest.mark.parametrize(
    "raw,expected",
    [
        # 整数小时
        ("3小时", "180分钟"),
        ("3个小时", "180分钟"),
        ("2h", "120分钟"),
        ("两个小时", "120分钟"),
        ("一十二个小时", "720分钟"),
        # 半点
        ("半小时", "30分钟"),
        ("半个小时", "30分钟"),
        ("一个半小时", "90分钟"),
        ("3小时半", "210分钟"),
        ("三个半小时", "210分钟"),
        ("两个半小时", "150分钟"),
        ("五个半小时", "330分钟"),
        # 小数：单位在，就按小时算
        ("1.5小时", "90分钟"),
        ("5.5小时", "330分钟"),
        ("11.5小时", "690分钟"),  # ← 子串匹配时代这条会变成 90
        ("21.5小时", "1290分钟"),
        # 分钟与裸数字
        ("45分钟", "45分钟"),
        ("45min", "45分钟"),
        ("四十五分钟", "45分钟"),
        ("180", "180分钟"),
        # 认不出就原样返回
        ("未定", "未定"),
        ("3.5", "210分钟"),  # 模型丢掉单位的形态：裸小数按小时
        ("5.5", "330分钟"),
    ],
)
def test_duration_is_normalised(raw, expected):
    assert normalize_duration(raw) == expected


def test_empty_and_none_pass_through():
    assert normalize_duration("") == ""
    assert normalize_duration(None) is None


def test_chinese_numbers_only_swap_next_to_units():
    """别把"一起""一共"里的"一"当数字。"""
    assert normalize_duration("一起玩三个小时") == "180分钟"
