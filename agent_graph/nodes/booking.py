"""预约带：只改草稿，不写库。

槽位校验（目录、时长补全、主持类型推断）直接复用
`AppointmentProcessor.update_history_from_data` —— 那是你调好的业务规则，不该重写。
"""

from __future__ import annotations

import re
from typing import Any, Dict

from agent_graph.clock import candidate_days, normalize_time, now_iso
from agent_graph.pending import new_pending, upsert
from agent_graph.state import State
from config.constants import SPEAKER_BOOKING
from agent_graph.text import known_slots_note, line, push
from config.constants import is_known

_HOURS = re.compile(r"(\d+(?:\.\d+)?)\s*(?:个)?\s*(?:小时|钟头|h|hr|hours?)", re.I)
_MINUTES = re.compile(r"(\d+)\s*(?:分钟|分|min|mins|minutes?)", re.I)
_HALF_HOUR = ("半小时", "半个小时")


def normalize_duration(value: Any) -> Any:
    """把时长说法统一成"N分钟"。

    `HostFinder.parse_time_and_duration` 只取数字不看单位，
    所以 "3个小时" 会被当成 3 分钟存进库。这里先归一。
    """
    text = str(value or "").strip()
    if not text:
        return value

    if any(word in text for word in _HALF_HOUR):
        return "30分钟"

    hours = _HOURS.search(text)
    if hours:
        return f"{int(round(float(hours.group(1)) * 60))}分钟"

    minutes = _MINUTES.search(text)
    if minutes:
        return f"{int(minutes.group(1))}分钟"

    if text.isdigit():
        return f"{text}分钟"

    return value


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
            out["replies"] = push(state, line(SPEAKER_BOOKING, "预约已取消。"))
            return out

        if intent == "slot":
            # 正在等"是否换主持人"时改条件 → 视为放弃推荐，按新条件走
            if booking.get("awaiting_confirmation"):
                booking["recommended_host"] = None
                booking["original_host"] = None
                booking["awaiting_confirmation"] = False
                booking["has_show_summary"] = False

            data = {k: v for k, v in (item.get("slots") or {}).items() if is_known(v)}

            # 「今天、明天都行」给的是选项，不是答案。绝不能当槽值存下来：
            # 存进去之后只会报"时间不完整"，而用户以为自己已经说了时间。
            ambiguous_days = candidate_days(data.get("start_time")) if data.get("start_time") else []
            if len(ambiguous_days) >= 2:
                data.pop("start_time", None)

            before = dict(draft)
            if data:
                if deps.processor is not None:
                    deps.processor.update_history_from_data(draft, data)
                else:
                    draft.update(data)
                if draft != before:
                    out["changed_slots"] = True
                    # 只有真的改了槽才刷新时间戳 —— 否则任何一句闲聊都会延长草稿寿命，
                    # "过期"永远不会发生（docs/draft-lifecycle.md §10.4）
                    draft["updated_at"] = now_iso()

            # 换游戏：系统推荐的人是基于旧游戏的条件挑的，作废；
            # 用户点名的人保留 —— 他可能就是冲着这位主持人来的。
            if (
                is_known(before.get("game"))
                and is_known(draft.get("game"))
                and before["game"] != draft["game"]
            ):
                booking.update(
                    recommended_host=None,
                    original_host=None,
                    awaiting_confirmation=False,
                    has_show_summary=False,
                )
                if is_known(draft.get("host_name")):
                    draft["host_carried"] = True
            if is_known(data.get("host_name")):
                # 用户重新点名了，就不算"沿用"
                draft["host_carried"] = False

            # 时长可能是"3个小时"/"2h"，归一成分钟，否则入库会变成 3 分钟
            if is_known(draft.get("duration")):
                draft["duration"] = normalize_duration(draft["duration"])

            # 时间也是：用户**主动**给的时间（不是回答追问）走的是这条路，
            # 原来只有"回答 pending"那条路归一，这里存原文 → commit_lookup 报
            # "预约时间或时长不完整，无法检索主持人"。
            if is_known(draft.get("start_time")):
                draft["start_time"] = await normalize_time(draft["start_time"], deps)

            # 其余槽照收，但时间要问清楚 —— 别把它留在草稿里装作已经定了。
            # 带上"已记下什么"，并设置 clarify_open：否则 commit_check 还会再追问一遍。
            if len(ambiguous_days) >= 2:
                body = f"{'还是'.join(ambiguous_days)}？大概几点开局？"
                question = line(SPEAKER_BOOKING, known_slots_note(draft) + body)
                pq = new_pending(
                    source="booking",
                    original_question=item.get("fragment", ""),
                    missing=["start_time"],
                    expected="slot_value",
                    turn=state.get("turn_no", 0),
                    text=question,
                    known={k: v for k, v in draft.items() if is_known(v)},
                )
                out["pending"] = upsert(state.get("pending") or {}, pq, drop_sources=("booking", "router"))
                out["draft"] = draft
                out["booking"] = booking
                out["clarify_open"] = True
                out["replies"] = [question]
                return out

            clarify = draft.pop("clarify_question", None)
            if clarify and deps.processor is not None and deps.processor.check_combination(draft):
                # 组合本身不可能成立（比如恐龙小镇只收少儿向主持，周宁带不了），
                # 这个选项问了也选不成，交给 commit 报冲突，别让用户白选一次。
                clarify = None
            if clarify:
                # 校验失败（目录没有这款游戏 / 主持类型不匹配）→ 让用户重说一遍，
                # 走 router 层澄清，答案会被拼回原句重新理解。
                pq = new_pending(
                    source="router",
                    original_question=item.get("fragment", ""),
                    missing=[],
                    expected="free_text",
                    turn=state.get("turn_no", 0),
                    text=line(SPEAKER_BOOKING, known_slots_note(draft) + clarify),
                    known={k: v for k, v in draft.items() if is_known(v)},
                )
                # 替换而不是追加：这条澄清已经取代了之前所有的预约追问
                out["pending"] = upsert(
                    state.get("pending") or {}, pq, drop_sources=("booking", "router")
                )
                out["clarify_open"] = True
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
            out["replies"] = push(state, line(SPEAKER_BOOKING, text))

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
