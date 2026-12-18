"""预约带：只改草稿，不写库。

槽位校验（目录、时长补全、主持类型推断）直接复用
`BookingProcessor.update_history_from_data` —— 那是你调好的业务规则，不该重写。
"""

from __future__ import annotations

from typing import Any, Dict

from boardgame_booking.graph.clock import normalize_time, now_iso
from boardgame_booking.graph.parse.time import candidate_days
# 时长解析在 `graph/parse/duration.py`：正则咬边界、支持"三个半小时"，
# 也不会再让 "11.5小时" 因为含 "1.5" 而被算成 90 分钟。
from boardgame_booking.graph.parse.duration import normalize_duration
from boardgame_booking.graph.pending import first, new_pending, upsert
from boardgame_booking.graph.state import State
from boardgame_booking.config.speakers import SPEAKER_BOOKING
from boardgame_booking.graph.text import known_slots_note, line, push
from boardgame_booking.domain.booking.preference_hints import apply_duration_preference_rule
from boardgame_booking.domain.common.values import is_known


def make_booking_nodes(deps) -> Dict[str, Any]:
    async def book(state: State) -> Dict[str, Any]:
        item = state["items"][state["cursor"]]
        intent = item.get("intent")
        draft = dict(state.get("draft") or {})
        booking = dict(state.get("booking") or {})
        out: Dict[str, Any] = {"cursor": state.get("cursor", 0) + 1, "touched_booking": True}

        if intent == "cancel":
            # 两种取消，语义不同，先分清：
            #   1) 正在填写（草稿非空）→ 只放弃这次填写，不碰数据库
            #   2) 没有草稿 → 真的取消一单，走 BookingDatabase → bookings 表
            if draft:
                out["draft"] = {}
                out["booking"] = {}
                out["stop_reason"] = "cancelled"
                out["replies"] = push(
                    state,
                    line(SPEAKER_BOOKING,
                         "已取消本次填写；之前已经落单的预约不受影响，需要改约请提前 2 小时联系门店。"),
                )
                return out

            database = getattr(deps, "database", None)
            builder = getattr(deps, "message_builder", None)
            if database is None or builder is None:
                out["stop_reason"] = "cancelled"
                out["replies"] = push(state, line(SPEAKER_BOOKING, "现在没法查询预约，请稍后再试。"))
                return out

            # 用户可能直接指定了目标：NLU 给的是**序号**（1 开始），
            # 候选清单在上一轮挂的 pending.known.cancel_ids 里，这里做映射。
            targets = item.get("cancel_targets") or None
            head = first(state.get("pending") or {})
            cancel_ids = ((head or {}).get("known") or {}).get("cancel_ids") or []
            booking_ids = None
            if targets and cancel_ids:
                booking_ids = [cancel_ids[i - 1] for i in targets if 1 <= i <= len(cancel_ids)]
            report = database.cancel_booking(booking_ids)
            status = report.get("status")

            out["stop_reason"] = "cancelled"
            out["draft"] = {}
            out["booking"] = {}

            if cancel_ids:
                # 用户已经选过并处理完，候选问题别留在那里
                out["pending"] = {}

            if status == "ok":
                out["replies"] = push(state, line(SPEAKER_BOOKING,
                                                  builder.create_cancel_success_message(report["cancelled"])))
            elif status == "partial":
                text = builder.create_cancel_success_message(report["cancelled"])
                text += builder.create_cancel_too_late_message(report["too_late"])
                out["replies"] = push(state, line(SPEAKER_BOOKING, text))
            elif status == "too_late":
                out["replies"] = push(state, line(SPEAKER_BOOKING,
                                                  builder.create_cancel_too_late_message(report["too_late"])))
            elif status == "needs_choice":
                text = builder.create_cancel_candidates_message(report["candidates"])
                out["replies"] = push(state, line(SPEAKER_BOOKING, text))
                # 把候选挂在 pending 上：下一句"取消第一个"能拿它对照（NLU 给序号后生效）
                pq = new_pending(
                    source="booking",
                    original_question="取消哪一个预约",
                    missing=[],
                    expected="choice",
                    turn=state.get("turn_no", 0),
                    text=line(SPEAKER_BOOKING, text),
                    known={
                        "cancel_ids": [b["id"] for b in report["candidates"]],
                        # 序号与文字一起存：NLU 的 cancel_targets 是"第几个"，
                        # 而回显/诊断需要知道"第几个是哪一单"。
                        "cancel_lines": [builder._cancel_line(b) for b in report["candidates"]],
                    },
                )
                out["pending"] = upsert(state.get("pending") or {}, pq, drop_sources=("booking",))
                # 本轮到此为止：问题已经问出去了，别再让 commit 接着问"想玩哪款"
                out["stop_reason"] = "clarify_asked"
            elif status == "no_booking":
                out["replies"] = push(state, line(SPEAKER_BOOKING, builder.create_no_booking_message()))
            elif status == "not_found":
                out["replies"] = push(state, line(SPEAKER_BOOKING,
                                                 builder.create_cancel_not_found_message()))
            else:
                out["replies"] = push(state, line(SPEAKER_BOOKING, "现在没法查询预约，请稍后再试。"))
            return out

        if intent == "slot":
            # 正在等"是否换主持人"时改条件 → 视为放弃推荐，按新条件走
            if booking.get("awaiting_confirmation"):
                booking["recommended_host"] = None
                booking["original_host"] = None
                booking["awaiting_confirmation"] = False
                booking["recommendation_kind"] = None
                booking["rejected_preference_host_id"] = None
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
                # duration 偏好时长 ≠ 目录建议时，不静默按目录默认，留作缺槽追问
                catalog = getattr(deps, "catalog", None)
                catalog_minutes = None
                if catalog is not None and is_known(draft.get("game")):
                    try:
                        game_row = catalog.resolve_game(draft.get("game"))
                        catalog_minutes = (game_row or {}).get("duration_min")
                    except Exception:
                        catalog_minutes = None
                apply_duration_preference_rule(
                    draft,
                    state.get("prefs") or {},
                    catalog_minutes,
                    explicit_duration=is_known(data.get("duration")),
                )
                if draft != before:
                    out["changed_slots"] = True
                    booking["rejected_preference_host_id"] = None
                    # 只有真的改了槽才刷新时间戳 —— 否则任何一句闲聊都会延长草稿寿命，
                    # "过期"永远不会发生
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
                    recommendation_kind=None,
                    rejected_preference_host_id=None,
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
                recommendation_kind=None,
                rejected_preference_host_id=None,
                has_show_summary=False,
            )

        elif intent == "reject_host":
            recommended = booking.get("recommended_host") or {}
            if booking.get("recommendation_kind") == "preference" and recommended.get("id") is not None:
                # 拒绝偏好主持人 → 记下 id（同轮找下一位、排除他），不沿用「换时间」文案
                booking.update(
                    recommended_host=None,
                    original_host=None,
                    awaiting_confirmation=False,
                    recommendation_kind=None,
                    rejected_preference_host_id=recommended.get("id"),
                )
                text = (
                    deps.message_builder.create_preference_host_declined_message()
                    if deps.message_builder is not None
                    else "好的，这次换一位主持，我再帮你找同类型有空的主持人。"
                )
            else:
                booking.update(
                    recommended_host=None,
                    original_host=None,
                    awaiting_confirmation=False,
                    recommendation_kind=None,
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
