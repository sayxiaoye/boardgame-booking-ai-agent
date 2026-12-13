"""落单带：片段走完才追问；查档、摘要、写入各占一个节点。

按副作用拆分 —— 这是这张图里最值得学的部分：
  commit_check   纯判断
  commit_ask     产生追问（写 pending）
  commit_lookup  读库（查档期）
  commit_summary 只改 state
  commit_write   写库（+ 天气）
每个节点要么纯，要么只有一种副作用。
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List

from graph.pending import new_pending, upsert
from graph.state import State
from config.speakers import SPEAKER_BOOKING
from graph.text import known_slots_note, line, push, push_thought
from domain.common.values import is_known

REQUIRED = ("game", "player_count", "start_time", "duration")


def requires_host(draft: Dict[str, Any]) -> bool:
    return draft.get("host_type") != "self_play"


def missing_slots(draft: Dict[str, Any]) -> List[str]:
    missing = [k for k in REQUIRED if not is_known(draft.get(k))]
    if requires_host(draft) and not draft.get("host_type") and not is_known(draft.get("host_name")):
        missing.append("host_type")
    return missing


def make_commit_nodes(deps) -> Dict[str, Any]:
    async def commit_check(state: State) -> Dict[str, Any]:
        # 本轮已经被显式结束（用户取消 / 澄清已问出 / 草稿守卫问过话）：
        # 别再往下要槽位。`book` 到 `commit` 是**无条件边**，光在 book 里设 stop_reason 不够。
        if state.get("stop_reason"):
            return {"commit_action": "end"}

        if not state.get("touched_booking"):
            return {"commit_action": "end"}

        draft = state.get("draft") or {}

        # 组合自洽性：游戏、人数、主持人凑不到一块时先说清楚，
        # 否则会一路问到"选哪种主持"，而那个选项注定失败。
        # 放在 clarify_open 之前 —— 那句追问本身可能是问不得的。
        if state.get("changed_slots") and deps.processor is not None:
            conflict = deps.processor.check_combination(draft)
            if conflict:
                text = line(SPEAKER_BOOKING, conflict)
                return {"commit_action": "end", "replies": push(state, text)}

        if state.get("clarify_open"):
            # 本回合 book 已经问过澄清（例如"请选一种主持类型"），
            # 再叠一串缺槽问题会让用户一次收到两个问题。
            return {"commit_action": "end"}
        booking = state.get("booking") or {}

        if missing_slots(draft):
            return {"commit_action": "ask"}
        if booking.get("has_show_summary") and state.get("agreed_summary"):
            return {"commit_action": "write"}
        if booking.get("awaiting_confirmation"):
            # 正在等"是否换主持人"，本句没表态，不推进
            return {"commit_action": "end"}
        return {"commit_action": "lookup"}

    def route_commit(state: State) -> str:
        return state.get("commit_action") or "end"

    async def commit_ask(state: State) -> Dict[str, Any]:
        draft = state.get("draft") or {}
        missing = missing_slots(draft)
        builder = deps.message_builder
        text = (
            builder.create_missing_info_questions(missing, draft)
            if builder is not None
            else "请补充：" + "、".join(missing)
        )
        # 先报已收下的，再问缺的 —— 否则追问会像"哑重复"
        text = known_slots_note(draft) + text
        pq = new_pending(
            source="booking",
            original_question="继续当前预约",
            missing=missing,
            expected="free_text",   # 答案可能一句话带多个槽，交给 NLU 抽
            turn=state.get("turn_no", 0),
            text=line(SPEAKER_BOOKING, text),
            known={k: v for k, v in draft.items() if is_known(v)},
        )
        return {
            # 替换旧的预约追问，不追加 —— 否则 first() 会取到过期的那条
            "pending": upsert(state.get("pending") or {}, pq, drop_sources=("booking",)),
            "ask": pq["text"],
            "commit_action": "end",
        }

    async def commit_lookup(state: State) -> Dict[str, Any]:
        draft = dict(state.get("draft") or {})
        booking = dict(state.get("booking") or {})
        builder = deps.message_builder
        thoughts: List[str] = []

        if not requires_host(draft):
            return {"commit_action": "summary", "draft": draft, "booking": booking}

        finder = deps.host_finder
        if finder is None:
            return {"commit_action": "summary", "draft": draft, "booking": booking}

        found = finder.find_host_with_thought(draft, thoughts.append)

        if found is None:
            text = (
                builder.create_booking_failure_message(draft.get("host_name"))
                if builder is not None
                else "这个时段没有合适的主持人，请换个条件。"
            )
            return {
                "commit_action": "end",
                "thoughts": push_thought(state, *thoughts),
                "replies": push(state, line(SPEAKER_BOOKING, text)),
            }

        if found.get("is_recommendation"):
            recommended = found.get("recommended_host") or {}
            original = found.get("original_host") or {}
            booking.update(
                recommended_host=recommended,
                original_host=original,
                awaiting_confirmation=True,
                has_show_summary=False,
            )
            text = (
                builder.create_host_recommendation_message(original, recommended, draft, deps.llm)
                if builder is not None
                else f"{original.get('name')}没空，{recommended.get('name')}可以，是否改约？"
            )
            return {
                "commit_action": "end",
                "thoughts": push_thought(state, *thoughts),
                "booking": booking,
                "replies": push(state, line(SPEAKER_BOOKING, text)),
            }

        # 直接匹配到有空的主持人
        if found.get("name"):
            draft["host_name"] = found["name"]
        if found.get("id") is not None:
            draft["host_id"] = found["id"]
        if not draft.get("host_type"):
            draft["host_type"] = found.get("host_type") or (found.get("host_types") or [None])[0]

        return {"commit_action": "summary", "thoughts": push_thought(state, *thoughts), "draft": draft, "booking": booking}

    async def commit_summary(state: State) -> Dict[str, Any]:
        draft = state.get("draft") or {}
        booking = dict(state.get("booking") or {})
        booking.update(has_show_summary=True, awaiting_summary_confirmation=True)
        builder = deps.message_builder
        text = (
            builder.create_booking_summary(draft)
            if builder is not None
            else "请确认预约信息。"
        )
        # 摘要确认也做成正式 pending（yes_no）：这样下一句"确认"不需要再过一遍分类
        pq = new_pending(
            source="booking",
            original_question="确认预约摘要",
            missing=[],
            expected="yes_no",
            turn=state.get("turn_no", 0),
            text=line(SPEAKER_BOOKING, text),
            known={k: v for k, v in draft.items() if is_known(v)},
        )
        return {
            "commit_action": "end",
            "booking": booking,
            "pending": upsert(state.get("pending") or {}, pq, drop_sources=("booking",)),
            "ask": pq["text"],
        }

    async def commit_write(state: State) -> Dict[str, Any]:
        draft = copy.deepcopy(state.get("draft") or {})
        builder = deps.message_builder
        finder = deps.host_finder
        database = deps.database

        if finder is None or database is None:
            return {
                "commit_action": "end",
                "replies": push(state, line(SPEAKER_BOOKING, "预约保存失败，请重试。")),
            }

        start, end, _ = finder.parse_time_and_duration(draft.get("start_time"), draft.get("duration"))
        if not start or not end:
            return {
                "commit_action": "end",
                "replies": push(state, line(SPEAKER_BOOKING, "预约保存失败，请重试。")),
            }

        self_play = not requires_host(draft)
        host_id = None if self_play else draft.get("host_id")
        # 记行为那一列叫 `session_id`，但语义是"这次对话" —— 存 conversation_id
        conversation_id = state.get("conversation_id") or "default"
        try:
            ok = database.save_booking(host_id, start, end, draft, conversation_id)
        except Exception as exc:
            print(f"[commit_write] save failed: {exc}")
            ok = False

        if not ok:
            # 草稿留下，用户可以重试
            return {
                "commit_action": "end",
                "replies": push(state, line(SPEAKER_BOOKING, "预约保存失败，请重试。")),
            }

        if builder is not None:
            if self_play:
                text = builder.create_self_play_success_message(draft)
            else:
                text = builder.create_booking_success_message(
                    {"name": draft.get("host_name"), "id": host_id}, draft
                )
        else:
            text = "预约成功。"

        weather = ""
        weather_status = "skip"
        if deps.weather is not None:
            try:
                fetch = getattr(deps.weather, "fetch", None) or deps.weather._arun
                weather = await fetch("Beijing") or ""
                weather_status = "ok" if weather else "fail"
            except Exception:
                weather = ""
                weather_status = "fail"

        diag = dict(state.get("diag") or {})
        diag["weather"] = weather_status
        out_text = f"{text.rstrip()}\n{weather}" if weather else text
        return {
            "commit_action": "end",
            "replies": push(state, line(SPEAKER_BOOKING, out_text)),
            "last_saved": draft,
            "draft": {},
            "booking": {},
            "diag": diag,
        }

    return {
        "commit_check": commit_check,
        "route_commit": route_commit,
        "commit_ask": commit_ask,
        "commit_lookup": commit_lookup,
        "commit_summary": commit_summary,
        "commit_write": commit_write,
    }
