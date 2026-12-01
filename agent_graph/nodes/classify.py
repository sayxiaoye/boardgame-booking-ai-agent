"""分类带：拆句 → 逐片段理解 → 分发。

对应流程图 left 那一栏，一个节点一个职责。
"""

from __future__ import annotations

from typing import Any, Dict, List

from agent_graph.nlu import BOOKING_INTENTS, build_chain, split_fragments, understand
from agent_graph.pending import first, new_pending, upsert
from agent_graph.state import State
from config.constants import SPEAKER_ASSISTANT, SPEAKER_BOOKING
from agent_graph.text import line, push

# 听不清时的固定话术：问什么由系统定，模型只负责指出"缺哪一类"。
# 让模型自由写问句，它会问出"只有唯一答案的问题"，而且每次换个说法。
UNCLEAR_PROMPTS = {
    "intent": "没太听清 —— 你是想预约、想咨询，还是查一下进度？",
    "entity": "你指的是哪一款游戏，还是哪一位主持人？",
    "when": "具体是哪一天、几点？",
}
UNCLEAR_DEFAULT = "麻烦再说清楚一点，比如想约哪款游戏、几个人。"


def unclear_text(item: Dict[str, Any]) -> str:
    return UNCLEAR_PROMPTS.get(str(item.get("missing") or ""), UNCLEAR_DEFAULT)


def make_classify_nodes(deps) -> Dict[str, Any]:
    chain = build_chain(deps.llm)

    def split(state: State) -> Dict[str, Any]:
        text = state.get("recheck_text") or state.get("user_input", "")
        return {"fragments": split_fragments(text), "recheck_text": ""}

    async def understand_all(state: State) -> Dict[str, Any]:
        head = first(state.get("pending") or {})
        # 澄清的答案没有 pending 了，用 entry 带过来的"原问题"当上下文
        pending_text = state.get("recheck_hint") or (head.get("text") if head else None)
        draft = state.get("draft") or {}
        history = state.get("history") or []
        items: List[Dict[str, Any]] = []
        for fragment in state.get("fragments") or []:
            items.append(await understand(chain, fragment, draft, history, pending_text))
        return {"items": items}

    def dispatch(state: State) -> Dict[str, Any]:
        """纯路由节点，什么都不改 —— 只是给条件边一个落脚点。"""
        return {}

    def route_next(state: State) -> str:
        items = state.get("items") or []
        cursor = state.get("cursor", 0)
        if cursor >= len(items):
            # 本句片段走完了：碰过预约才进 commit
            return "commit" if state.get("touched_booking") else "end_turn"
        item = items[cursor]
        if not item.get("clear"):
            return "unclear"
        intent = item.get("intent")
        if intent in BOOKING_INTENTS:
            return "book"
        if intent == "question":
            return "consult"
        return "chat"

    async def ask_unclear(state: State) -> Dict[str, Any]:
        item = state["items"][state["cursor"]]
        restore = state.get("restore_pending") or {}

        if restore.get("id"):
            # 这句其实是在回答刚才的问题，只是没说清 —— 把原来的问题挂回去重问，
            # 不要再造一条新 pending（否则会越堆越多）。
            return {
                "cursor": state.get("cursor", 0) + 1,
                "pending": {**(state.get("pending") or {}), restore["id"]: restore},
                "replies": push(state, restore.get("text") or line(SPEAKER_ASSISTANT, "请再说清楚一点。")),
            }

        text = unclear_text(item)
        pq = new_pending(
            source="router",
            original_question=item.get("fragment", ""),
            missing=[],
            expected="free_text",
            turn=state.get("turn_no", 0),
            text=line(SPEAKER_ASSISTANT, text),
            fragment_id=item.get("fragment", "f0"),
        )
        return {
            "cursor": state.get("cursor", 0) + 1,
            # 替换同类的旧澄清，不追加 —— 否则 pending 会一行一行堆起来
            "pending": upsert(state.get("pending") or {}, pq, drop_sources=("router",)),
            "replies": push(state, pq["text"]),
        }

    async def chat(state: State) -> Dict[str, Any]:
        item = state["items"][state["cursor"]]
        intent = item.get("intent")
        builder = deps.message_builder
        cursor = state.get("cursor", 0) + 1

        # 用户刚才被追问时间，却回了句闲聊 —— 说明没在回答，把问题挂回去
        restore = state.get("restore_pending") or {}
        restored = (
            {**(state.get("pending") or {}), restore["id"]: restore}
            if restore.get("id") and intent == "chitchat"
            else None
        )

        if intent == "status":
            if builder is not None:
                text = builder.create_status_message(state.get("draft") or {}, state.get("last_saved"))
                out = {"cursor": cursor, "replies": push(state, line(SPEAKER_BOOKING, text))}
            else:
                out = {"cursor": cursor, "replies": push(state, line(SPEAKER_ASSISTANT, "当前没有进行中的预约。"))}
        else:
            text = "好的。" if intent == "chitchat" else unclear_text(item)
            out = {"cursor": cursor, "replies": push(state, line(SPEAKER_ASSISTANT, text))}

        if restored is not None:
            out["pending"] = restored
        return out

    return {
        "split": split,
        "understand": understand_all,
        "dispatch": dispatch,
        "route_next": route_next,
        "ask_unclear": ask_unclear,
        "chat": chat,
    }
