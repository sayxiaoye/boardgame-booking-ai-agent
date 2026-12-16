"""发言协议的边界：`[REPLY][谁]` 这套标签只在一个文件里拼、在一处判断。

前端按标签分段渲染（`web/templates/index.html`），漏标就是**一个永远空着的白气泡**，
所以"这句是不是已经带了标签"必须和"怎么拼标签"用同一份字面量。
"""

from __future__ import annotations

import pathlib

from boardgame_booking.config.paths import PACKAGE_DIR
from boardgame_booking.config.speakers import REPLY_PREFIX, has_reply_tag, reply_tag, thought_tag


def test_tags_are_built_in_one_place():
    assert reply_tag("预约助手") == "[REPLY][预约助手]"
    assert thought_tag("咨询助手") == "[THOUGHT][咨询助手]"
    assert REPLY_PREFIX == "[REPLY]"


def test_has_reply_tag_accepts_leading_space():
    assert has_reply_tag("[REPLY][预约助手]明天 15:00 有空") is True
    assert has_reply_tag("  [REPLY][咨询助手]有，《阿瓦隆》") is True
    assert has_reply_tag("明天 15:00，陈屿有空。") is False
    assert has_reply_tag("") is False
    assert has_reply_tag(None) is False


def test_protocol_literal_is_not_spelled_out_elsewhere():
    """`"[REPLY]"` 这个字面量只许出现在 config/speakers.py（tests 除外）。

    别处手写，就是等哪天改格式时静默失效的地方。
    """
    root = PACKAGE_DIR
    offenders = []
    for package in ("domain", "graph", "api", "services"):
        for path in (root / package).rglob("*.py"):
            if '"[REPLY]"' in path.read_text(encoding="utf-8"):
                offenders.append(str(path.relative_to(root)))
    assert not offenders, f"这些文件手写了协议字面量：{offenders}"
