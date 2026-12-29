"""通用澄清工具定义：只产生结构化澄清请求，不写库、不推进业务状态。

返回 payload 中的 `ask` / `text` / `options` 由 middleware 统一解析为
pending_ask；具体如何持久化与恢复由上层图/入口决定。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from langchain_core.tools import StructuredTool

from boardgame_booking.graph.tools.payload import json_text

CLARIFY_TOOL_NAME = "ask_user_question"
CLARIFY_MISSING = ("game", "host_name", "start_time")
MAX_CLARIFY_ROUNDS = 2


def _validate_question(text: str) -> Optional[str]:
    value = str(text or "").strip()
    if not value:
        return "澄清问题不能为空"
    if sum(value.count(mark) for mark in ("?", "？")) > 1:
        return "一次只能问一个核心问题"
    if "\n" in value:
        return "一次只能问一个核心问题"
    return None


def build_clarify_tool() -> StructuredTool:
    async def ask_user_question(
        question: str,
        missing: str = "game",
        options: Optional[List[str]] = None,
    ) -> str:
        """向用户提出一个必要的澄清问题（每次只问一个核心问题，可带 2–5 个选项）。"""
        error = _validate_question(question)
        if error:
            return json_text({"ok": False, "error": error})
        text = str(question).strip()
        slot = str(missing or "").strip()
        if slot not in CLARIFY_MISSING:
            return json_text({
                "ok": False,
                "error": f"missing 只能是 {' / '.join(CLARIFY_MISSING)}",
            })
        cleaned_options: List[str] = []
        for option in options or []:
            value = str(option or "").strip()
            if value and value not in cleaned_options:
                cleaned_options.append(value)
        if cleaned_options and not 2 <= len(cleaned_options) <= 5:
            return json_text({"ok": False, "error": "options 需要 2–5 个有限选项"})
        payload: Dict[str, Any] = {
            "ok": False,
            "ask": slot,
            "text": text,
            "clarify": True,
        }
        if cleaned_options:
            payload["options"] = cleaned_options
        return json_text(payload)

    return StructuredTool.from_function(
        coroutine=ask_user_question,
        name=CLARIFY_TOOL_NAME,
        description=(
            "向用户提出一个必要的澄清问题（每次只问一个核心问题，可带 2–5 个 options）。"
            "仅当业务关键参数缺失且无安全默认、需求有多种解释会产生不同结果、或需要用户做业务选择时使用；"
            "纯事实可用查询工具查到的不要问，不询问密码/密钥等敏感信息，用户要求不要提问时不要用。"
            f"missing 只能是 {' / '.join(CLARIFY_MISSING)}。"
        ),
    )
