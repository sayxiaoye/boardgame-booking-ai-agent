"""收尾：把这一轮拼成一段文本，并推进回合号。

**一段文本 ≠ 一个气泡**：前端按 `[REPLY][谁]` 切段渲染，
`[REPLY][天气助手]` 会另起一只气泡（落单后的天气附言就是这么分的）。
"""

from __future__ import annotations

from typing import Any, Dict

from boardgame_booking.domain.common.llm_errors import current_llm_error
from boardgame_booking.graph import diagnostics, turn_metrics
from boardgame_booking.graph.state import State
from boardgame_booking.graph.text import join_replies

HISTORY_KEEP = 6


def _record_diagnostics(state: State, reply_text: str) -> None:
    """每轮一条观测记录。

    `diagnostics.record()` 内部吞掉所有异常 —— 诊断写不进去，
    不能让用户看不到回复。
    """
    items = state.get("items") or []
    item = items[0] if items else {}
    diag = dict(state.get("diag") or {})
    # 没记原因的轮次（大多数：正常回答、或某个节点问了句就结束）——
    # 至少区分"说了一句" 和 "什么都没说"。后者才是要排查的异常。
    reason = state.get("stop_reason") or ("replied" if reply_text.strip() else "silent")
    # 耗时 / LLM 调用次数由 chat 入口的 track_turn() 记着（contextvar）；
    # 直接跑图（单测、评估脚本）没有这层 → 两个都是 None。
    elapsed_ms, llm_calls = turn_metrics.current()

    diagnostics.record(
        user_id=state.get("user_id"),
        turn_no=state.get("turn_no", 0),
        fragment=state.get("user_input", ""),
        intent=item.get("intent"),
        # 模型现在吐 source_pref，老版本吐 source —— 两个都收
        source_pref=item.get("source_pref") or item.get("source"),
        path=diag.get("path"),
        stop_reason=reason,
        top_score=diag.get("top_score"),
        best_score=diag.get("best_score"),
        missing=item.get("missing"),
        reply_len=len(reply_text),
        weather=diag.get("weather"),
        elapsed_ms=elapsed_ms,
        llm_calls=llm_calls,
        llm_error=current_llm_error(),
    )


def make_finish_nodes(deps) -> Dict[str, Any]:
    async def end_turn(state: State) -> Dict[str, Any]:
        parts = [p for p in (state.get("replies") or []) if p]
        if state.get("ask"):
            parts.append(state["ask"])
        text = join_replies(parts, state.get("thoughts"))

        _record_diagnostics(state, text)

        history = list(state.get("history") or [])
        history.append({"user": state.get("user_input", ""), "reply": text})

        # `replies` 仍然收敛成一条（非流式调用、历史、测试都依赖这个形状），
        # 但额外留一份 `reply_text`：**带这个字段的快照就是"收尾快照"**，
        # 流式那层靠它认出来并跳过 —— 各段在前面按节点已经吐过了，不能再吐一遍。
        return {
            "replies": [text],
            "reply_text": text,
            "thoughts": [],
            "ask": "",
            "items": [],
            "cursor": 0,
            "turn_no": state.get("turn_no", 0) + 1,
            "history": history[-HISTORY_KEEP:],
        }
    return {"end_turn": end_turn}
