"""主持类型归一：**精确匹配**，不做子串。

以前是 `for alias in ...: if alias in text` —— 用户说「不专业」会命中「专业」。
但真正的毛病不在这层：实测「…，专业主持人」时 NLU 压根没抽 `host_type`，
字符串到不了这里。所以修法是"提示词给合法值 + 这里只认精确写法"，
认不出就交给上层给选项追问。
"""

from __future__ import annotations

import pathlib

import pytest

from boardgame_booking.config.paths import PACKAGE_DIR
from boardgame_booking.domain.common.values import normalize_host_type
from boardgame_booking.domain.common.wording import host_type_choices
from boardgame_booking.config.host_types import HOST_TYPE_LABELS, HostType, join_host_type_labels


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
    from boardgame_booking.graph.nlu import SYSTEM_PROMPT

    for code in ("pro_host", "staff_guide", "self_play", "kids_host"):
        assert code in SYSTEM_PROMPT, code
    assert "这场是自助" in SYSTEM_PROMPT
    assert "只陈述主持方式" in SYSTEM_PROMPT


def test_choices_are_built_from_one_place():
    """三个形状，一处定义 —— 措辞分叉就是这么长出来的。"""
    assert host_type_choices() == "专业主持人、店员带玩、自助，或少儿向主持"
    assert host_type_choices("plain") == "专业主持人、店员带玩、自助、少儿向主持"
    assert host_type_choices("enum") == (
        "pro_host（专业主持人）、staff_guide（店员带玩）、"
        "self_play（自助）、kids_host（少儿向主持）"
    )


def test_choices_follow_the_enum_order():
    """断言"和枚举一致"，而不是把顺序抄一遍 —— 改 HostType 时这里会自动跟着过。"""
    labels = [HOST_TYPE_LABELS[item.value] for item in HostType]
    for style in ("or", "plain", "enum"):
        got = host_type_choices(style)
        for label in labels:
            assert label in got, (style, label)


def test_the_choice_list_is_written_once():
    """只允许 `domain/common/wording.py` 里出现这串 —— 别处再写一版就说明又分叉了。"""
    root = PACKAGE_DIR
    allowed = root / "domain" / "common" / "wording.py"
    for package in ("domain", "graph"):
        for path in (root / package).rglob("*.py"):
            if path == allowed:
                continue
            text = path.read_text(encoding="utf-8")
            assert "专业主持人、店员带玩" not in text, f"{path} 又硬写了一版可选清单"


def test_prompts_are_rendered_not_left_as_placeholders():
    """`{host_type_choices()}` 曾原样吐给用户 —— f 前缀加在了 dict 的 key 上。

    这类错误语法检查抓不到（普通字符串里的花括号完全合法），只有真机或断言能发现。
    """
    from boardgame_booking.domain.booking.message_builder import MessageBuilder

    prompts = MessageBuilder().missing_info_prompts
    assert "专业主持人" in prompts["host_type"], "可选清单没渲染进去"
    for key, text in prompts.items():
        assert "{" not in text, f"{key} 的文案里还有没渲染的占位符：{text}"


def test_join_refuses_a_single_value():
    """`host_type_label` 与 `join_host_type_labels` 只差一个 s，传错方向必须立刻炸。

    反例（改名前的真实行为）：`host_type_labels("pro_host")` 会把字符串拆成字符，
    吐出「p、r、o、_、h、o、s、t」—— 不报错、类型对、文案全错。
    """
    assert join_host_type_labels(["pro_host", "kids_host"]) == "专业主持人、少儿向主持"
    assert join_host_type_labels(None) == ""
    assert join_host_type_labels(["pro_host", "未知"]) == "专业主持人、未知"   # 认不出的原样留

    with pytest.raises(TypeError):
        join_host_type_labels("pro_host")


def test_api_field_name_is_not_the_function_name():
    """`HostResponse.host_type_labels` 是**对外字段名**，和函数名无关 —— 别跟着改。

    改名那次全局替换就把这个字段一起改了，前端读的是 `host_type_labels`。
    """
    from boardgame_booking.api.host import HostResponse

    assert "host_type_labels" in HostResponse.model_fields
