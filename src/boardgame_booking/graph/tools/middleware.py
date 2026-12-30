"""通用工具执行/澄清中间件。

职责只做四件事，不依赖具体 consult/booking 业务：
1. 校验工具名是否在允许集合中，调用工具并把 observation 包成 ToolMessage；
2. 记录统一的 trace（工具名、参数、成功标记）；
3. 把工具返回的 `{"ask": ...}` 解析成 pending_ask；
4. 强制澄清轮次上限，超限时返回统一的 fallback 文案。

子图只需把 ToolMessage/trace/pending_ask 写回自己的私有 State。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from langchain_core.messages import ToolMessage

from boardgame_booking.graph.pending import CLARIFY_FALLBACK_TEXT
from boardgame_booking.graph.tools.payload import json_text, truncate_observation


@dataclass
class ToolExecutionOutcome:
    messages: List[Any]
    trace: List[Dict[str, Any]] = field(default_factory=list)
    pending_ask: Optional[Dict[str, Any]] = None
    final: str = ""


class ToolExecutionMiddleware:
    """工具执行中间件；每个图实例按自己的工具集与澄清轮次上限构造。"""

    def __init__(
        self,
        tools: Sequence[Any],
        *,
        max_clarify_rounds: int,
        max_tool_calls_per_round: Optional[int],
        allowed_names: Optional[Sequence[str]] = None,
        fallback_text: str = CLARIFY_FALLBACK_TEXT,
    ):
        self.tool_by_name = {tool.name: tool for tool in tools}
        self.allowed_names = tuple(
            allowed_names if allowed_names is not None else self.tool_by_name
        )
        self.max_clarify_rounds = int(max_clarify_rounds)
        self.max_tool_calls_per_round = (
            int(max_tool_calls_per_round)
            if max_tool_calls_per_round is not None
            else None
        )
        self.fallback_text = fallback_text

    @staticmethod
    def _call_parts(call: Any) -> tuple[str, Dict[str, Any], str]:
        if isinstance(call, dict):
            name = call.get("name")
            args = call.get("args")
            call_id = call.get("id")
        else:
            name = getattr(call, "name", None)
            args = getattr(call, "args", None)
            call_id = getattr(call, "id", None)
        return str(name or ""), args if isinstance(args, dict) else {}, str(call_id or "")

    @staticmethod
    def _parse_result(result: Any) -> Optional[Dict[str, Any]]:
        if isinstance(result, dict):
            return result
        if isinstance(result, str):
            try:
                parsed = json.loads(result)
            except Exception:
                return None
            return parsed if isinstance(parsed, dict) else None
        return None

    @staticmethod
    def _clarify_payload(parsed: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not isinstance(parsed, dict) or not parsed.get("ask"):
            return None
        payload: Dict[str, Any] = {
            "slot": str(parsed["ask"]),
            "text": str(parsed.get("text") or ""),
        }
        options = parsed.get("options")
        if isinstance(options, list) and options:
            payload["options"] = list(options)
        return payload

    async def execute(
        self,
        calls: Sequence[Any],
        *,
        messages: Sequence[Any],
        trace: Optional[Sequence[Dict[str, Any]]] = None,
        pending_ask: Optional[Dict[str, Any]] = None,
        clarify_round: int = 0,
    ) -> ToolExecutionOutcome:
        next_messages = list(messages)
        next_trace = list(trace or [])
        current_pending = pending_ask
        clarify_exhausted = False
        tool_calls_seen = 0

        for call in calls or []:
            name, args, call_id = self._call_parts(call)
            if (
                self.max_tool_calls_per_round is not None
                and tool_calls_seen >= self.max_tool_calls_per_round
            ):
                observation = {
                    "ok": False,
                    "error": f"本轮工具调用超过上限（最多 {self.max_tool_calls_per_round} 个），未执行",
                    "skipped": True,
                }
                next_trace.append({
                    "tool": name,
                    "args": args,
                    "ok": False,
                    "skipped": True,
                })
                next_messages.append(
                    ToolMessage(
                        content=truncate_observation(json_text(observation)),
                        tool_call_id=call_id or f"call_{len(next_messages)}",
                    )
                )
                continue
            tool_calls_seen += 1
            parsed = None
            if name not in self.allowed_names or name not in self.tool_by_name:
                observation = {"ok": False, "error": f"不允许或未知的工具：{name}"}
                ok = False
            else:
                try:
                    result = await self.tool_by_name[name].ainvoke(args)
                    observation = {"ok": True, "result": result}
                    ok = True
                except Exception:
                    observation = {"ok": False, "error": "工具执行失败"}
                    ok = False
                parsed = self._parse_result(result) if ok else None
                clarify = self._clarify_payload(parsed)
                if clarify and current_pending is None:
                    if clarify_round >= self.max_clarify_rounds:
                        clarify_exhausted = True
                    else:
                        current_pending = {
                            "slot": clarify["slot"],
                            "text": clarify["text"],
                            "clarify_round": int(clarify_round) + 1,
                        }
                        if "options" in clarify:
                            current_pending["options"] = clarify["options"]

            trace_step = {"tool": name, "args": args, "ok": ok}
            if isinstance(parsed, dict) and isinstance(parsed.get("meta"), dict):
                trace_step["meta"] = dict(parsed["meta"])
            next_trace.append(trace_step)
            next_messages.append(
                ToolMessage(
                    content=truncate_observation(json_text(observation)),
                    tool_call_id=call_id or f"call_{len(next_messages)}",
                )
            )
            if clarify_exhausted or current_pending:
                break

        if clarify_exhausted:
            return ToolExecutionOutcome(
                messages=next_messages,
                trace=next_trace,
                pending_ask=None,
                final=self.fallback_text,
            )
        return ToolExecutionOutcome(
            messages=next_messages,
            trace=next_trace,
            pending_ask=current_pending,
        )
