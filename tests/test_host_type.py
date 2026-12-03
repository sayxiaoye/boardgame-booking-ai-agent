"""主持类型归一：**精确匹配**，不做子串。

以前是 `for alias in ...: if alias in text` —— 用户说「不专业」会命中「专业」。
但真正的毛病不在这层：实测「…，专业主持人」时 NLU 压根没抽 `host_type`，
字符串到不了这里。所以修法是"提示词给合法值 + 这里只认精确写法"，
认不出就交给上层给选项追问。
"""

from __future__ import annotations

import pytest

from agents.common.values import normalize_host_type


@pytest.mark.parametrize(
    "raw,expected",
    [
        # 枚举值
        ("pro_host", "pro_host"),
        ("staff_guide", "staff_guide"),
        ("self_play", "self_play"),
        ("kids_host", "kids_host"),
        # 规范标签
        ("专业主持人", "pro_host"),
        ("店员带玩", "staff_guide"),
        ("自助", "self_play"),
        ("少儿向主持", "kids_host"),
        # 同义词（精确写法才算）
        ("专业", "pro_host"),
        ("店员", "staff_guide"),
        ("自己玩", "self_play"),
        ("少儿", "kids_host"),
        # 空值
        ("", None),
        (None, None),
        ("未知", None),
        ("None", None),
    ],
)
def test_exact_mapping(raw, expected):
    assert normalize_host_type(raw) == expected


def test_fuzzy_matches_are_gone():
    """这些以前会被子串命中，现在一律交给追问。"""
    assert normalize_host_type("不专业") is None
    assert normalize_host_type("专业主持人小姐姐") is None
    assert normalize_host_type("我们不要店员带玩") is None


def test_prompt_tells_the_model_the_allowed_values():
    """提示词里必须写死四个枚举值 —— 抽取的真相源在这里，不在这张表里。"""
    from agent_graph.nlu import SYSTEM_PROMPT

    for code in ("pro_host", "staff_guide", "self_play", "kids_host"):
        assert code in SYSTEM_PROMPT, code
