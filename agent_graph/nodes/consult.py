"""咨询带：只回答已经明确的问题，不改草稿。

**关键**：咨询自己判断"能不能答"，答不了就自己挂一条 pending。
旧代码把这件事丢给归类，而归类拿不到咨询的必填项 —— 这是必然失败的。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from agent_graph.nlu import build_query
from agent_graph.pending import new_pending
from agent_graph.state import State
from agent_graph.text import line, push
from config.constants import is_known

ASK_TIME = "请问要查哪一天、几点呢？"
ASK_HOST = "请问要查哪一位主持人呢？"
FAIL = "抱歉，暂时无法查询相关信息。"

_HOST_NAMES: Optional[set] = None


def _host_names() -> set:
    """真实主持人姓名集合，用来过滤模型抽错的人名。"""
    global _HOST_NAMES
    if _HOST_NAMES is None:
        try:
            from services.host_service import HostService

            _HOST_NAMES = {h["name"] for h in HostService().get_all_hosts() if h.get("name")}
        except Exception:
            _HOST_NAMES = set()
    return _HOST_NAMES


def _asked_slot(text: str) -> Optional[str]:
    """底层事实接口自己追问时，判断它在问哪个参数。

    必须要求出现"请问" —— 否则"明天下午3点有空的主持人：陈屿…"这种**答案**
    会因为含有"主持人"三个字被误判成追问（真机第一跑就踩了）。
    """
    if "请问" not in text:
        return None
    if "哪一天" in text or "几点" in text:
        return "start_time"
    if "主持人" in text or "哪一位" in text:
        return "host_name"
    return None


def make_consult_nodes(deps) -> Dict[str, Any]:
    async def consult(state: State) -> Dict[str, Any]:
        item = state["items"][state["cursor"]]
        draft = dict(state.get("draft") or {})
        detail = item.get("source") or "auto"
        slots = item.get("slots") or {}

        # 这一问自己的参数（模型可能放在 question_* 或 slots 里，两边都收）
        q_time = item.get("question_time") or slots.get("start_time") or ""
        q_game = item.get("question_game") or slots.get("game") or ""
        q_host = item.get("question_host") or ""
        if q_host and q_host not in _host_names():
            q_host = ""  # 模型抽错的人名不能进查询

        fragment = (item.get("fragment") or "").strip()
        original = (item.get("understood") or fragment).strip()
        # 「谁有空」保留原句：转述容易丢掉"谁"，被认成某个未知人名
        if "谁" in fragment and "有空" in fragment:
            original = fragment

        out: Dict[str, Any] = {"cursor": state.get("cursor", 0) + 1, "draft": draft}

        wants_db = detail in ("db", "both")
        wants_kb = detail in ("kb", "both", "auto")

        # ---- 执行层澄清：咨询自己的必填项 ----
        if wants_db and not is_known(draft.get("start_time")) and not q_time:
            pq = new_pending(
                source="consult",
                original_question=original,
                missing=["start_time"],
                expected="slot_value",
                turn=state.get("turn_no", 0),
                text=line("咨询机器人", ASK_TIME),
                known={k: v for k, v in draft.items() if is_known(v)},
                source_detail=detail,
                fragment_id=fragment or "f0",
            )
            out["pending"] = {**(state.get("pending") or {}), pq["id"]: pq}
            out["replies"] = push(state, pq["text"])
            return out

        query = build_query(
            original,
            draft,
            {"question_time": q_time, "question_host": q_host, "question_game": q_game},
        )
        parts: List[str] = []

        if wants_db and deps.factual is not None:
            try:
                db_text: Optional[str] = await deps.factual.reply(query, None)
            except Exception:
                db_text = None
            if db_text:
                asked = _asked_slot(db_text)
                if asked:
                    # 底层接口自己追问 → 转成正式 pending，而不是把这句话直接丢给用户
                    pq = new_pending(
                        source="consult",
                        original_question=query,
                        missing=[asked],
                        expected="slot_value",
                        turn=state.get("turn_no", 0),
                        text=line("咨询机器人", ASK_TIME if asked == "start_time" else ASK_HOST),
                        known={k: v for k, v in draft.items() if is_known(v)},
                        source_detail=detail,
                    )
                    out["pending"] = {**(state.get("pending") or {}), pq["id"]: pq}
                    out["replies"] = push(state, pq["text"])
                    return out
                parts.append(db_text)

        if wants_kb and deps.consultant is not None:
            try:
                kb_text = await deps.consultant.process_consultation(query)
            except Exception:
                kb_text = None
            if kb_text:
                parts.append(kb_text)

        out["replies"] = push(state, *(parts or [line("咨询机器人", FAIL)]))
        return out

    return {"consult": consult}
