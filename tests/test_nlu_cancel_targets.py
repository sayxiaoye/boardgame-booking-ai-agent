"""NLU 的取消相关输出：`cancel_targets` 只属于 cancel，且必须是干净的序号。

取消意图的**判定**依赖真模型（见 `tools/eval_conversations.py` 与提示词），
这里只钉住与模型无关的那部分：解析、归一化、越界丢弃。
"""

from __future__ import annotations

import asyncio

from boardgame_booking.graph.nlu import build_chain, understand
from tests.scripted_chat import ScriptedChatModel


def _chain(outputs):
    return build_chain(ScriptedChatModel(replies=list(outputs)))


def test_cancel_targets_are_normalized_to_positive_ints():
    chain = _chain([
        '{"intent":"cancel","cancel_targets":["2", 3, 0, -1, "x"],"clear":true}',
    ])
    data = asyncio.run(understand(chain, "两个都取消", {}, [], "要取消哪一个？"))
    assert data["intent"] == "cancel"
    assert data["cancel_targets"] == [2, 3], "只保留 ≥1 的整数"


def test_cancel_targets_are_dropped_for_other_intents():
    """模型给 slot 却顺手填了 cancel_targets —— 那是乱填，不能带到下游。"""
    chain = _chain([
        '{"intent":"slot","cancel_targets":[1],"clear":true,"slots":{"game":"卡卡颂"}}',
    ])
    data = asyncio.run(understand(chain, "卡卡颂，4个人", {}, [], None))
    assert data["intent"] == "slot"
    assert data.get("cancel_targets") is None


def test_missing_cancel_targets_is_none_not_empty_list():
    chain = _chain(['{"intent":"cancel","clear":true}'])
    data = asyncio.run(understand(chain, "取消", {}, [], None))
    assert data["cancel_targets"] is None
