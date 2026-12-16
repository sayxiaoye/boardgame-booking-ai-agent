"""意图判据表的守卫。

这张表是 NLU 提示词的唯一来源 —— 漏一行、写空一行、渲染没接上，
都会让模型悄悄退回"自己猜"的状态（「火星上有矿吗」就是这么被塞进闲聊的）。
"""

from __future__ import annotations

from boardgame_booking.graph.intent_rules import INTENT_NAMES, INTENT_RULES, render_rules
from boardgame_booking.graph.nlu import INTENTS, SYSTEM_PROMPT

MID_SENTENCE = ("，", ",", "、", "；", ";", "：", ":")


def test_table_covers_exactly_the_intents_the_validator_accepts():
    """表 ↔ 校验器必须一一对应：加了新意图忘了写判据，这里就红。"""
    assert set(INTENT_NAMES) == INTENTS
    assert len(INTENT_NAMES) == len(set(INTENT_NAMES)), "意图不能重复"


def test_every_rule_is_filled_in():
    for rule in INTENT_RULES:
        assert rule.definition.strip(), f"{rule.intent} 缺定义"
        assert rule.examples, f"{rule.intent} 缺「用户会这么说」"
        assert rule.counterexamples, f"{rule.intent} 缺反例 —— 说明边界没想清楚"
        assert rule.confusable.strip(), f"{rule.intent} 缺「和谁容易混」"
        assert rule.distinction.strip(), f"{rule.intent} 缺边界说明"


def test_counterexamples_are_real_utterances_not_intent_names():
    """反例要是用户真会说的话，不能写成"那个意图"这种代码词汇。"""
    for rule in INTENT_RULES:
        for bad in rule.counterexamples:
            assert bad.strip(), f"{rule.intent} 有空反例"
            assert not bad.startswith("那是"), f"{rule.intent} 的反例在描述而不是举例"
            assert "intent" not in bad, f"{rule.intent} 的反例里出现了字段名"


def test_rendered_rules_reach_the_prompt():
    assert render_rules() in SYSTEM_PROMPT, "nlu 没有用 render_rules()"
    for rule in INTENT_RULES:
        assert f"{rule.intent}：{rule.definition}" in SYSTEM_PROMPT, (
            f"{rule.intent} 的判据没进提示词"
        )
    for rule in INTENT_RULES:
        for text in rule.examples:
            assert text in SYSTEM_PROMPT, f"{rule.intent} 的例子「{text}」没进提示词"


def test_no_line_stops_mid_sentence():
    """每条判据必须自成一句。

    上一版就是把 cancel 的描述插进 status 那句话中间，
    于是「哪怕句子里出现了人名和时间」被留在了句子外面，
    看起来像在修饰下一段的内容。
    """
    for line in render_rules().splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        assert not stripped.endswith(MID_SENTENCE), f"这句没说完就断了：{stripped}"


def test_no_sentence_is_repeated():
    lines = [ln.strip() for ln in render_rules().splitlines() if ln.strip()]
    assert len(lines) == len(set(lines)), "有重复行 —— 判据被复制粘贴过"
