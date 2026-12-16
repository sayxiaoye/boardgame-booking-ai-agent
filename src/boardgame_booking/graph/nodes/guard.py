"""草稿守卫：进入业务之前先看「上次那单还算不算数」。

放在 turn_entry 之后、route_entry 之前 —— 入口刚处理完"这句是不是在回答某个问题"，
此时再判草稿生命周期语义最清楚。

它只做三件事，且**不写库**：
  · 时间槽已经过去 → 摘掉它并说明一句，本轮继续处理
  · 超过上限 / 跨天 → 静默作废，本轮继续处理
  · 30 分钟 ~ 24 小时 → 整单确认，本轮到此为止（stop_reason=draft_guard_asked）

规则本身在 draft_policy 里，这里只负责接线和措辞。
"""

from __future__ import annotations

from typing import Any, Dict

from boardgame_booking.graph import draft_policy as policy
from boardgame_booking.graph.clock import now_iso, parse_iso
from boardgame_booking.graph.pending import new_pending, upsert
from boardgame_booking.graph.state import State
from boardgame_booking.config.speakers import SPEAKER_BOOKING
from boardgame_booking.graph.text import line, push
from boardgame_booking.config.time_config import time_config


def _now():
    """当前时刻。抽成函数是为了测试能注入固定时钟 —— 守卫的规则依赖"现在几点"。"""
    return time_config.now()


def make_guard_nodes(deps) -> Dict[str, Any]:
    async def draft_guard(state: State) -> Dict[str, Any]:
        draft = dict(state.get("draft") or {})
        booking = dict(state.get("booking") or {})

        # 空草稿、刚回答过"接着约"、或本次已经在续用 —— 都不用管
        if not policy.has_content(draft):
            return {}
        if state.get("stop_reason") == "resume_answered" or booking.get("draft_resumed"):
            return {}

        now = _now()

        # 1) 时间槽已经过去：无条件作废（问"还用昨天下午5点吗"没有意义）
        if policy.start_time_passed(draft, now):
            draft.pop("start_time", None)
            draft["updated_at"] = now.isoformat(timespec="seconds")
            booking["has_show_summary"] = False
            note = "上次约的时间已经过了，我把它清掉了 —— 说个新的时间就行。"
            return {
                "draft": draft,
                "booking": booking,
                "replies": push(state, line(SPEAKER_BOOKING, note)),
            }

        action = policy.decide(draft, now)

        # 2) 隔天 / 超过 24 小时：静默作废，不再打扰（问一句反而多余）
        if action == policy.DROP:
            return {"draft": {}, "booking": {}}

        # 3) 30 分钟 ~ 24 小时：整单确认
        if action == policy.ASK:
            # 已经问过、用户还没回答（可能说了句无关的）→ 别重复问。
            # 以前每轮都会问一次，用户回"放弃"时看起来像"被无视了"。
            if any(
                (pq or {}).get("expected") == "resume_or_new"
                for pq in (state.get("pending") or {}).values()
            ):
                return {}

            # 问题会按 asked_at 过期（15 分钟），但"这份草稿问过没有"要单独记 ——
            # 否则过期之后守卫又会问一遍，变成定时追问。
            asked_at = parse_iso(draft.get("resume_asked_at"))
            changed_at = parse_iso(draft.get("updated_at"))
            if asked_at and (changed_at is None or asked_at >= changed_at):
                return {}

            said = policy.describe(draft)
            text = f"上次你在约{said}，还要接着这单吗？"
            pq = new_pending(
                source="booking",
                original_question="继续上次的预约",
                missing=[],
                expected="resume_or_new",
                turn=state.get("turn_no", 0),
                text=line(SPEAKER_BOOKING, text),
                known={k: v for k, v in draft.items() if k != "updated_at"},
            )
            draft["resume_asked_at"] = now_iso()
            return {
                "draft": draft,
                "pending": upsert(state.get("pending") or {}, pq, drop_sources=("booking", "router", "consult")),
                "stop_reason": "draft_guard_asked",
                "replies": push(state, pq.get("text", "")),
            }

        return {}

    return {"draft_guard": draft_guard}
