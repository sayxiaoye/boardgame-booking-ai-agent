"""预约带：只改草稿，不写库。

槽位校验（目录、时长补全、主持类型推断）直接复用
`AppointmentProcessor.update_history_from_data` —— 那是你调好的业务规则，不该重写。
"""

from __future__ import annotations

from typing import Any, Dict

from agent_graph.pending import new_pending
from agent_graph.state import State
from agent_graph.text import line, push
from config.constants import is_known


def make_booking_nodes(deps) -> Dict[str, Any]:
    async def book(state: State) -> Dict[str, Any]:
        item = state["items"][state["cursor"]]
        intent = item.get("intent")
        draft = dict(state.get("draft") or {})
        booking = dict(state.get("booking") or {})
        out: Dict[str, Any] = {"cursor": state.get("cursor", 0) + 1, "touched_booking": True}

        if intent == "cancel":
            out["draft"] = {}
            out["booking"] = {}
            out["replies"] = push(state, line("预约机器人", "预约已取消。"))
            return out

        if intent == "slot":
            # 正在等"是否换主持人"时改条件 → 视为放弃推荐，按新条件走
            if booking.get("awaiting_confirmation"):
                booking["recommended_host"] = None
                booking["original_host"] = None
                booking["awaiting_confirmation"] = False
                booking["has_show_summary"] = False

            data = {k: v for k, v in (item.get("slots") or {}).items() if is_known(v)}
            if data:
                before = dict(draft)
                if deps.processor is not None:
                    deps.processor.update_history_from_data(draft, data)
                else:
                    draft.update(data)
                if draft != before:
                    out["changed_slots"] = True

            clarify = draft.pop("clarify_question", None)
            if clarify:
                # 校验失败（目录没有这款游戏 / 主持类型不匹配）→ 让用户重说一遍，
                # 走 router 层澄清，答案会被拼回原句重新理解。
                pq = new_pending(
                    source="router",
                    original_question=item.get("fragment", ""),
                    missing=[],
                    expected="free_text",
                    turn=state.get("turn_no", 0),
                    text=line("预约机器人", clarify),
                    known={k: v for k, v in draft.items() if is_known(v)},
                )
                out["pending"] = {**(state.get("pending") or {}), pq["id"]: pq}
                out["replies"] = push(state, pq["text"])
                out["draft"] = draft
                out["booking"] = booking
                return out

            if out.get("changed_slots"):
                booking["has_show_summary"] = False
                booking["awaiting_summary_confirmation"] = False

        elif intent == "agree_host":
            host = booking.get("recommended_host") or {}
            if isinstance(host, dict) and host.get("name"):
                draft["host_name"] = host["name"]
                if host.get("id") is not None:
                    draft["host_id"] = host["id"]
                host_type = host.get("host_type")
                if not host_type and host.get("host_types"):
                    host_type = host["host_types"][0]
                if host_type:
                    draft["host_type"] = host_type
            booking.update(
                recommended_host=None,
                original_host=None,
                awaiting_confirmation=False,
                awaiting_summary_confirmation=False,
                has_show_summary=False,
            )

        elif intent == "reject_host":
            booking.update(
                recommended_host=None,
                original_host=None,
                awaiting_confirmation=False,
                recommendation_declined=True,
            )
            text = "好的。您可以换一个时间，或告诉我其他主持类型，我再帮您看档期。"
            if deps.message_builder is not None:
                text = deps.message_builder.create_recommendation_declined_message(deps.llm)
            out["replies"] = push(state, line("预约机器人", text))

        elif intent == "agree_summary":
            out["agreed_summary"] = True

        elif intent == "reject_summary":
            booking.update(
                awaiting_summary_confirmation=False,
                has_show_summary=False,
            )

        out["draft"] = draft
        out["booking"] = booking
        return out

    return {"book": book}
