"""咨询带：只回答已经明确的问题，不改草稿。

**关键**：咨询自己判断"能不能答"，答不了就自己挂一条 pending。
旧代码把这件事丢给归类，而归类拿不到咨询的必填项 —— 这是必然失败的。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from boardgame_booking.graph.nlu import build_query
from boardgame_booking.graph.pending import new_pending
from boardgame_booking.graph.state import State
from boardgame_booking.config import reason_act_consult
from boardgame_booking.config.speakers import SPEAKER_CONSULT
from boardgame_booking.config.host_types import host_type_label
from boardgame_booking.domain.common.llm_errors import record_llm_error
from boardgame_booking.domain.common.values import is_known
from boardgame_booking.graph.subgraphs.consult_reason_act import run_reason_act_consult
from boardgame_booking.graph.text import ensure_line, line, push

FAIL = "抱歉，暂时无法查询相关信息。"

# 「把游戏列一遍」的措辞特征
_LIST_HINT = re.compile(r"(都有|有哪些|哪些|哪几|几款|有什么|啥|清单|列表|都能玩|可以玩|都有啥)")


def asks_for_game_list(text: str, catalog=None) -> bool:
    """是不是"把游戏列一遍"这类问题。

    这类问题向量检索天生答不了：top-k 只取片段，集合类问题永远拿不全。
    所以直接读目录表 —— 数据只有一个真相源，增删游戏自动生效，
    不需要再手写一份"游戏清单"文档跟着维护。

    但**点名某一款**（"血染钟楼有什么特色"）不算，那是在问这款游戏的细节。
    """
    t = (text or "").strip()
    if not t or ("游戏" not in t and "桌游" not in t):
        return False
    if not _LIST_HINT.search(t):
        return False
    if catalog is not None:
        try:
            if catalog.resolve_game(t):
                return False
        except Exception:
            pass
    return True


def format_game_list(games: List[Dict[str, Any]]) -> str:
    """把目录里的游戏拼成一条回复（不用模型，避免编）。"""
    if not games:
        return "目前目录里还没有可预约的游戏。"
    lines = ["店里现在可以约这几款："]
    for game in games:
        span = f"{game['min_players']}–{game['max_players']} 人"
        bit = f"· {game['name']}（{span}，约 {game['duration_min']} 分钟"
        labels = "、".join(
            host_type_label(item) for item in (game.get("allowed_host_types") or [])
        )
        if labels:
            bit += f"，{labels}"
        lines.append(bit + "）")
    lines.append("想玩哪一款？我可以帮你查档期。")
    return "\n".join(lines)

def _host_names() -> set:
    """真实主持人姓名集合，用来过滤模型抽错的人名。

    **不在这里缓存** —— 名单缓存只在 `HostService` 里一份。
    每次构造一个 8 元素的 set 可以忽略不计，两份缓存不同步才是真问题。
    """
    try:
        from boardgame_booking.services.host_service import HostService

        return {h["name"] for h in HostService().get_all_hosts() if h.get("name")}
    except Exception:
        return set()


def _numeric_score(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def reason_act_kb_diag(trace: Optional[List[Any]]) -> Dict[str, Any]:
    """从本轮 ReAct trace 汇总知识检索分数。

    一轮可能检索多次：记完成检索里的最高分。失败步骤（meta 为空）不参与。
    没调用知识工具，或本轮检索全部失败时，两个分数都是 None。
    """
    top_scores: List[float] = []
    best_scores: List[float] = []
    for step in trace or []:
        if not isinstance(step, dict) or step.get("tool") != "search_knowledge":
            continue
        meta = step.get("meta")
        if not isinstance(meta, dict):
            continue
        if "top_score" not in meta and "best_score" not in meta:
            continue
        top = _numeric_score(meta.get("top_score"))
        best = _numeric_score(meta.get("best_score"))
        if top is not None:
            top_scores.append(top)
        if best is not None:
            best_scores.append(best)
    return {
        "top_score": max(top_scores) if top_scores else None,
        "best_score": max(best_scores) if best_scores else None,
    }


def make_consult_nodes(deps) -> Dict[str, Any]:
    async def consult(state: State) -> Dict[str, Any]:
        item = state["items"][state["cursor"]]
        draft = dict(state.get("draft") or {})
        # 只是**偏好顺序**，不是判定：先查库，答不上或标了 both 再查知识库。
        # 兼容旧键名 source —— 提示词改了，但模型可能还吐老字段。
        detail = item.get("source_pref") or item.get("source") or "auto"
        slots = item.get("slots") or {}

        # 这一问自己的参数（模型可能放在 question_* 或 slots 里，两边都收）
        q_time = item.get("question_time") or slots.get("start_time") or ""
        q_game = item.get("question_game") or slots.get("game") or ""
        q_host = item.get("question_host") or slots.get("host_name") or ""
        if q_host and q_host not in _host_names():
            q_host = ""  # 模型抽错的人名不能进查询

        fragment = (item.get("fragment") or "").strip()
        # 检索用**用户原话** + 已确认的槽位，不用模型的转述。
        # 实测：转述后分数整体上浮（0.50→0.71），排序被拉平，
        # 唯一相关的那篇文档反而被挤出前 3。
        # 只有"在回答上一问"时例外 —— 那时 understood 里存的是上一轮的原问题。
        if item.get("is_replay"):
            original = (item.get("understood") or fragment).strip()
        else:
            original = fragment
        # 「谁有空」保留原句：转述容易丢掉"谁"，被认成某个未知人名
        if "谁" in fragment and "有空" in fragment:
            original = fragment

        out: Dict[str, Any] = {"cursor": state.get("cursor", 0) + 1, "draft": draft}

        # 列举类问题：向量检索拿不全清单，直接读目录表。
        # 目录是唯一真相源 —— 加/删游戏自动生效，不用维护第二份清单文档。
        if deps.catalog is not None and asks_for_game_list(original, deps.catalog):
            try:
                games = deps.catalog.list_games()
            except Exception:
                games = []
            if games:
                out["replies"] = push(state, line(SPEAKER_CONSULT, format_game_list(games)))
                return out

        # 先查库、答不上再查知识库 —— 两条源互为兜底。
        # 之前是「NLU 说查哪个就只查哪个」：它把「有血染吗」判成知识库，
        # 而这句话在向量库里 0 命中，于是一条现成的档案被白白浪费，最后兜底成"无法查询"。
        # 「both」表示两边都要，用户确实一次问了两个来源的问题。

        # 注意：这里**不预判"查库就必须有时间"**。
        # 只有查档期才需要时间；"有哪些主持人""陈屿擅长什么""某游戏几个人"都不需要。
        # 该不该追问，交给 FactualResponder 自己判断 —— 它返回"请问…"时下面会转成 pending。
        # （之前的前置判断会让"店里有哪些主持人"被追问时间，是真机验证时发现的。）

        query = build_query(
            original,
            draft,
            {"question_time": q_time, "question_host": q_host, "question_game": q_game},
        )
        # 用户**已经点名**游戏时，不要把草稿里的旧游戏拼进查询 ——
        # 否则「阿瓦隆几个人」会被答成"阿瓦隆 + 血染钟楼"两款（草稿里是血染）。
        # 反过来说，用户只说"几个人"没点名时，草稿的游戏是必要的上下文。
        if deps.catalog is not None and deps.catalog.find_games(original):
            query = build_query(
                original,
                {k: v for k, v in draft.items() if k != "game"},
                {"question_time": q_time, "question_host": q_host, "question_game": q_game},
            )

        # ReAct 只读咨询（`CONSULT_REASON_ACT=1` 时启用；默认仍走下面的确定性路径）。
        # 只做只读工具循环，不写库、不改草稿；异常时回退到原路径，保证可用性。
        if (
            reason_act_consult.enabled()
            and deps.llm is not None
            and callable(getattr(deps.llm, "bind_tools", None))
        ):
            prior_fragments = []
            for previous in (state.get("items") or [])[:state.get("cursor", 0)]:
                if isinstance(previous, dict):
                    previous_text = (
                        previous.get("fragment") or previous.get("understood") or ""
                    ).strip()
                    if previous_text:
                        prior_fragments.append(str(previous_text))
            clarify_round = int(item.get("clarify_round") or 0)
            try:
                budgets = reason_act_consult.load_budgets()
                reason_act_out = await run_reason_act_consult(
                    deps,
                    query=query,
                    draft=draft,
                    prior_fragments=prior_fragments,
                    history=state.get("history") or [],
                    conversation_id=state.get("conversation_id") or "default",
                    budgets=budgets,
                    clarify_round=clarify_round,
                )
            except Exception as exc:
                record_llm_error(exc)
            else:
                pending_ask = reason_act_out.get("pending_ask")
                if pending_ask:
                    ask_text = pending_ask.get("text") or "请补充一下需要的信息。"
                    options = pending_ask.get("options") or []
                    if options:
                        ask_text = f"{ask_text}\n可选：{' / '.join(str(opt) for opt in options)}"
                    pq = new_pending(
                        source="consult",
                        original_question=query,
                        missing=[str(pending_ask.get("slot") or "start_time")],
                        expected="slot_value",
                        turn=state.get("turn_no", 0),
                        text=ensure_line(SPEAKER_CONSULT, ask_text),
                        known={k: v for k, v in draft.items() if is_known(v)},
                        source_detail=detail,
                        clarify_round=int(pending_ask.get("clarify_round") or (clarify_round + 1)),
                    )
                    out["pending"] = {**(state.get("pending") or {}), pq["id"]: pq}
                    out["replies"] = push(state, pq["text"])
                    out["diag"] = {
                        "path": "reason_act",
                        **reason_act_kb_diag(reason_act_out.get("trace") or []),
                    }
                    return out

                out["diag"] = {
                    "path": "reason_act",
                    **reason_act_kb_diag(reason_act_out.get("trace") or []),
                }
                out["replies"] = push(
                    state, ensure_line(SPEAKER_CONSULT, reason_act_out.get("text") or FAIL)
                )
                return out

        parts: List[str] = []
        used: List[str] = []          # 观测：这轮实际用到了哪几条数据源

        if deps.factual is not None:
            try:
                answer = await deps.factual.reply(query, None)
            except Exception:
                answer = None
            db_text = answer.text if answer else None
            asked = answer.ask if answer else None
            if db_text:
                if asked:
                    # 底层接口自己追问 → 转成正式 pending，而不是把这句话直接丢给用户
                    pq = new_pending(
                        source="consult",
                        original_question=query,
                        missing=[asked],
                        expected="slot_value",
                        turn=state.get("turn_no", 0),
                        # 用事实层自己写的问句（已带 `[REPLY][咨询助手]` 前缀）——
                        # 上层不再抄一份，否则改文案要改两处，而且两份必然分叉
                        text=db_text,
                        known={k: v for k, v in draft.items() if is_known(v)},
                        source_detail=detail,
                    )
                    out["pending"] = {**(state.get("pending") or {}), pq["id"]: pq}
                    out["replies"] = push(state, pq["text"])
                    return out
                parts.append(ensure_line(SPEAKER_CONSULT, db_text))
                used.append("db")

        if (not parts or detail == "both") and deps.consultant is not None:
            try:
                kb_text = await deps.consultant.process_consultation(
                    query, state.get("conversation_id") or "default"
                )
            except Exception:
                kb_text = None
            if kb_text:
                # generate_response 给的是裸文本，不补标签前端会渲染成白气泡
                parts.append(ensure_line(SPEAKER_CONSULT, kb_text))
                used.append("kb")

        # 只有真的走了知识库才读分数 —— 否则会读到上一轮留下的值
        kb_meta = (getattr(deps.consultant, "last_meta", None) or {}) if "kb" in used else {}
        out["diag"] = {
            "path": "both" if len(used) == 2 else (used[0] if used else "none"),
            "top_score": kb_meta.get("top_score"),
            "best_score": kb_meta.get("best_score"),
        }
        out["replies"] = push(state, *(parts or [line(SPEAKER_CONSULT, FAIL)]))
        return out

    return {"consult": consult}
