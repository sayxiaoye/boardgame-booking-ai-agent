"""`resume` 的对外契约：模型说 resume，`understand()` 折叠成不带槽的 slot。

为什么单独一个文件：探针（`tools/probe_intents.py`）只看得见 `understand()` 的结果，
所以「继续 → slot」曾经被当成 NLU 判错（待办 2026/12/13_11:23:53）。
实际是这里有一条**故意的改写**：resume 表示"没带新信息，让系统接着问"，
下游没有谁真的处理 resume 这个值，缺什么由 commit 去问。
把这些钉住，免得再被当成 bug 修一遍，也免得有人顺手删掉改写而让 resume 漏到下游。
"""

from __future__ import annotations

import asyncio

from boardgame_booking.graph.nlu import build_chain, understand
from tests.scripted_chat import ScriptedChatModel


def _understand(output: str, text: str = "继续", clarification=None):
    chain = build_chain(ScriptedChatModel(replies=[output]))
    return asyncio.run(understand(chain, text, {}, [], clarification))


def test_resume_becomes_an_empty_slot_turn():
    data = _understand('{"intent":"resume","clear":true,"slots":{}}', clarification="请问您想玩哪款？")
    assert data["intent"] == "slot"
    assert data["slots"] == {}, "不能凭空造槽位值"
    assert data["clear"] is True


def test_resume_drops_any_slots_the_model_volunteered():
    """模型偶尔一边说 resume 一边塞槽位 —— 折叠时必须清空，否则会写出半边数据。"""
    data = _understand('{"intent":"resume","clear":true,"slots":{"game":"卡卡颂"}}')
    assert data["intent"] == "slot"
    assert data["slots"] == {}


def test_resume_is_reachable_at_the_model_layer():
    """提示词确实让模型能输出 resume（折叠是代码层的事，不是判据没生效）。

    这里不跑真模型 —— 真模型的行为由 `tools/probe_intents.py` 覆盖；
    这条只保证 resume 仍是合法的模型意图值，别被从 INTENTS 里删掉。
    """
    from boardgame_booking.graph.nlu import INTENTS

    assert "resume" in INTENTS
