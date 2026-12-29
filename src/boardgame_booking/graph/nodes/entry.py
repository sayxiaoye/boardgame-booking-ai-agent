"""入口节点：先回答，再分类。

顺序就是整个修复。任何"先分类、再说"的实现都会把这个 bug 带回来。
"""

from __future__ import annotations

from typing import Any, Dict

from boardgame_booking.graph.clock import normalize_time, now_iso
from boardgame_booking.graph.parse.time import CLOCK, candidate_days
from boardgame_booking.graph.pending import (
    CLARIFY_FALLBACK_TEXT,
    expire,
    first,
    looks_like_cancel,
    looks_like_vague_answer,
    read_answer,
    resolve,
    upsert,
)
from boardgame_booking.graph.state import State
from boardgame_booking.config.speakers import SPEAKER_ASSISTANT, SPEAKER_BOOKING
from boardgame_booking.domain.booking.preference_hints import (
    preferred_duration,
    resolve_duration_choice,
)
from boardgame_booking.graph.text import line

RESET: Dict[str, Any] = {
    "replies": [],
    # 上一轮的整段文本必须清掉：流式那层靠"这轮有没有 reply_text"判断
    # 哪一份快照是收尾快照（它会把拼好的整段再发一遍）。
    "reply_text": "",
    "thoughts": [],
    "ask": "",
    "items": [],
    "cursor": 0,
    "fragments": [],
    "recheck_text": "",
    "recheck_hint": "",
    "restore_pending": {},
    "agreed_summary": False,
    "changed_slots": False,
    "touched_booking": False,
    "clarify_open": False,
    "pending_answer": "",
    "stop_reason": None,
    "prefs": {},
    "saved_now": False,
}


def make_entry_nodes(deps) -> Dict[str, Any]:
    async def turn_entry(state: State) -> Dict[str, Any]:
        turn = state.get("turn_no", 0)
        pending = expire(dict(state.get("pending") or {}), turn)
        prefs: Dict[str, str] = {}
        loader = getattr(deps, "preferences", None)
        if callable(loader):
            try:
                raw_prefs = dict(loader() or {})
                prefs = {str(k): str(v) for k, v in raw_prefs.items() if v is not None}
            except Exception:
                prefs = {}
        # 每轮都记一次"用户刚才说话了"。用它和 draft.updated_at 的差，
        # 就能统计"沉默多久之后回来的" —— 30 分钟 / 24 小时这两个阈值要靠它标定。
        out: Dict[str, Any] = {
            **RESET,
            "pending": pending,
            "last_seen_at": now_iso(),
            "prefs": prefs,
        }

        head = first(pending)
        if not head:
            return out

        # 咨询澄清：用户回「不知道 / 随便」这类无信息量答案，不继续无意义追问。
        if head.get("source") == "consult" and looks_like_vague_answer(state.get("user_input", "")):
            out["pending"] = resolve(pending, head["id"])
            out["stop_reason"] = "clarify_fallback"
            out["replies"] = [line(SPEAKER_ASSISTANT, CLARIFY_FALLBACK_TEXT)]
            return out

        # 「今天、明天都行」：给了两个候选日，就是在给选项，不是在给答案。
        # 交给 NLU 只会时好时坏（有时抽成时间槽、有时判"没太听清"），
        # 而用户其实在等一个选择 —— 直接问他。这条不依赖模型判断。
        if "start_time" in (head.get("missing") or []):
            days = candidate_days(state.get("user_input", ""))
            if len(days) >= 2:
                question = f"{'还是'.join(days)}？大概几点开局？"
                keep = dict(head)
                keep["text"] = line(SPEAKER_BOOKING, question)
                out["pending"] = upsert(pending, keep)
                # 直接写本轮的回复，不要 push(state, …) ——
                # state 里还挂着上一轮那条，push 会把它一起带进来（"已记下…" + 问题）。
                out["replies"] = [keep["text"]]
                out["stop_reason"] = "clarify_asked"
                return out

        answer = read_answer(state.get("user_input", ""), head)
        if answer is None:
            # 词表认不出：可能是换话题，也可能是一句它没覆盖的说法
            # （"就这么办""先放一放吧"）。这句本来就要交给 NLU，
            # 让它顺手判一下"是不是在回答我刚问的" —— 不额外花一次调用。
            # 只对 resume_or_new 这么做：摘要确认（yes_no）一旦判错就是落单，不可逆，
            # 那一层继续只认词表里的"确认/好/是"。
            if head.get("expected") == "resume_or_new":
                out["recheck_text"] = state.get("user_input", "")
                out["recheck_hint"] = head.get("text", "")
                out["pending_answer"] = head.get("id", "")
            return out

        # 时间类回答必须先归一成功，否则不算答案
        if "start_time" in answer:
            normalized = await normalize_time(answer["start_time"], deps)
            if not CLOCK.match(str(normalized)):
                # 没能解析成时刻："下午5点后"这种是区间，"约周宁吧"根本不是时间。
                # 不能直接丢掉（会把用户困在同一个问题里），也不能当真塞进槽 ——
                # 把原话交给 NLU 重新判断，并带上原问题作为上下文。
                out["pending"] = resolve(pending, head["id"])
                out["recheck_text"] = state.get("user_input", "")
                out["recheck_hint"] = head.get("text", "")
                # 先记着：NLU 如果判成闲聊/听不清，说明用户没在回答，把问题挂回去
                out["restore_pending"] = head
                return out
            answer["start_time"] = normalized

        source = head.get("source")

        # 摘要在等"确认"时，用户说"取消/算了" —— 他要放弃的是**这次填写**，
        # 不是回答"不确认"（那样会重新问一遍摘要，看起来像没听懂）。
        if head.get("expected") == "yes_no" and looks_like_cancel(state.get("user_input", "")):
            out["pending"] = {}
            out["draft"] = {}
            out["booking"] = {}
            out["stop_reason"] = "cancelled"
            out["replies"] = [line(SPEAKER_ASSISTANT,
                                   "好的，这次填写先取消；之前已经落单的预约不受影响。")]
            return out

        if "__cancel__" in answer:
            # 两种"取消"要分清：
            #   有草稿 → 放弃这次填写（只清 pending，不动数据库）；
            #   没草稿、但库里有未开局的单 → 可能是"取消第二个"这种事，交给 NLU
            #   （词表只会说"含取消"，分不出对象；候选选择也只能由模型判）；
            #   没草稿、库里也没有单 → 还是老行为：清掉这条追问。
            database = getattr(deps, "database", None)
            try:
                has_upcoming = bool(database is not None and database.get_upcoming_bookings())
            except Exception:
                has_upcoming = False
            if not state.get("draft") and has_upcoming:
                return out
            out["pending"] = {}
            out["stop_reason"] = "cancelled"
            out["replies"] = [line(SPEAKER_ASSISTANT, "好的，这次填写先取消；已经落单的预约不受影响。")]
            return out

        out["pending"] = resolve(pending, head["id"])

        if "__resume__" in answer:
            # 回答的是"接着上次那单 / 重新开一单"
            out["stop_reason"] = "resume_answered"
            if answer["__resume__"]:
                out["booking"] = {**dict(state.get("booking") or {}), "draft_resumed": True}
                out["replies"] = [line(SPEAKER_BOOKING, "好的，接着说 —— 还缺的信息我再问。")]
            else:
                out["draft"] = {}
                out["booking"] = {}
                out["replies"] = [line(SPEAKER_BOOKING, "好，重新开一单。想约哪款游戏、几个人？")]
            return out

        if source == "router":
            # 语义澄清：答案单独交给 NLU，原问题作为上下文（拼进句子会把模型带偏）
            out["recheck_text"] = state.get("user_input", "")
            out["recheck_hint"] = head.get("original_question", "")
            return out

        if source == "booking" and dict(state.get("draft") or {}).get("duration_pref_pending"):
            # duration 两选问句的快捷回答（«按建议»/«按上次»）走确定性词表，不交给模型。
            draft_now = dict(state.get("draft") or {})
            catalog_minutes = None
            catalog = getattr(deps, "catalog", None)
            if catalog is not None and draft_now.get("game"):
                try:
                    game_row = catalog.resolve_game(draft_now.get("game"))
                    catalog_minutes = (game_row or {}).get("duration_min")
                except Exception:
                    catalog_minutes = None
            minutes = resolve_duration_choice(
                state.get("user_input", ""),
                preferred_duration(state.get("prefs") or {}),
                catalog_minutes,
            )
            if minutes is not None:
                value = f"{minutes}分钟"
                draft_now.update({
                    "duration": value,
                    "duration_defaulted": False,
                })
                draft_now.pop("duration_pref_pending", None)
                out["pending"] = resolve(pending, head["id"])
                out["draft"] = draft_now
                out["items"] = [
                    {
                        "intent": "slot",
                        "clear": True,
                        "source": head.get("source_detail") or "auto",
                        "understood": head.get("original_question") or "",
                        "fragment": state.get("user_input", ""),
                        "slots": {"duration": value},
                        "is_replay": True,
                    }
                ]
                out["touched_booking"] = True
                return out

        if source == "booking" and head.get("expected") == "free_text":
            # 预约追问的答案常常一句话回答多个槽（"恐龙小镇、6个人、下午5点"）。
            # 不能硬塞进 missing[0]，否则整句会变成游戏名 ——
            # 带上草稿重新理解一遍，让 NLU 自己抽槽位。
            out["recheck_text"] = state.get("user_input", "")
            out["recheck_hint"] = head.get("text", "")
            return out

        if source == "consult":
            # 咨询是只读的：用户回答"周宁""周六下午3点"只是在说明"查什么"。
            # 一旦并进 draft，一小时后新开一单，默认主持人还是他；
            # 更糟的是按 missing 的字段名硬塞 —— 答个时间也会写成 host_name。
            given = {
                k: v
                for k, v in {**dict(head.get("known") or {}), **answer}.items()
                if not k.startswith("__")
            }
            out["items"] = [
                {
                    "intent": "question",
                    "clear": True,
                    "source": head.get("source_detail") or "auto",
                    "understood": head.get("original_question") or "",
                    "fragment": state.get("user_input", ""),
                    "slots": given,      # 只给这一问的查询用，不落草稿
                    "is_replay": True,
                    "clarify_round": int(head.get("clarify_round") or 0),
                }
            ]
            return out

        draft = dict(state.get("draft") or {})
        known = dict(head.get("known") or {})
        merged = {**known, **answer}
        for key, value in merged.items():
            if not key.startswith("__"):
                draft[key] = value
        # 回填的是用户的原始说法（"周六下午3点"），上面已归一过一次
        if "start_time" in merged:
            draft["start_time"] = await normalize_time(draft.get("start_time"), deps)
        out["draft"] = draft

        intent = "slot" if source == "booking" else "question"
        if "__answer__" in answer:
            intent = "agree_summary" if answer["__answer__"] else "reject_summary"

        out["items"] = [
            {
                "intent": intent,
                "clear": True,
                "source": head.get("source_detail") or "auto",
                "understood": head.get("original_question") or "",
                "fragment": state.get("user_input", ""),
                "slots": {k: v for k, v in answer.items() if not k.startswith("__")},
                "is_replay": True,
            }
        ]
        out["touched_booking"] = source == "booking"
        return out

    def route_entry(state: State) -> str:
        if state.get("stop_reason"):
            return "end_turn"
        return "dispatch" if state.get("items") else "split"

    return {"turn_entry": turn_entry, "route_entry": route_entry}
