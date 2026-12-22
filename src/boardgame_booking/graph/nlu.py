"""NLU：拆句 + 逐片段理解 + 检索查询拼装。

拆句与理解的纯函数集中在此 —— 只有一份实现。
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from langchain_core.prompts import ChatPromptTemplate

from boardgame_booking.domain.common.wording import host_type_choices
from boardgame_booking.graph.intent_rules import INTENT_NAMES, render_rules

SLOT_FIELDS = ("game", "player_count", "start_time", "duration", "host_type", "host_name")

BOOKING_INTENTS = {
    "slot",
    "cancel",
    "agree_host",
    "reject_host",
    "agree_summary",
    "reject_summary",
    "resume",
}
INTENTS = BOOKING_INTENTS | {"question", "status", "chitchat", "unclear"}

# 听不清时，模型只负责说"缺哪一类"，问句由系统模板出。
#   多给模型自由，它就会问出"只有唯一答案的问题"（真机踩过）。
MISSING_KINDS = ("intent", "entity", "when")

# 提示词 = 头部约定 + 意图判据表（graph/intent_rules.py）+ 输出字段约定。
# 两段分开是刻意的：判据会随用户说法演进，字段几乎不变；混在一起写，
# 往判据里插一句就会切断字段说明（上一版就是这么出错的）。
_HEADER = (
    "你是桌游预约系统的意图理解和歧义判断。"
    "只输出一个 JSON 对象，不要输出解释。"
    f"intent 只能是 {'、'.join(INTENT_NAMES)} 之一。"
    "下面按意图列出判据（定义 / 用户会这么说 / 不是这个 / 和谁的边界），判据以这张表为准："
)

_FIELD_RULES = (
    "—— 以下是输出字段的约定，与上面的意图判据无关 ——"
    "clear 为 true 或 false。不明确时 clear 为 false，并用 missing 指出缺哪一类："
    "intent（不知道用户想做什么）、entity（不知道指哪款游戏或哪位主持人）、"
    "when（时间说不清）。不要自己写问句，问句由系统生成。"
    "understood 是结合上下文后的完整意思。"
    "source_pref 用 db、kb 或 both，表示**先查哪一边**（不是最终判定）："
    "档期、档案、人数、时长用 db，玩法、收费、地址用 kb。"
    "slots 只放这次明确说出的 game、player_count、start_time、duration、host_type、host_name。"
    "cancel_targets 是顶层字段（不放进 slots），只在 cancel 时有值："
    "填用户指到的候选序号（从 1 开始，可多个，例如 [1] 或 [1,3]）；"
    "说「都取消」「两个都取消」就填全部序号；说不清就别猜，clear 置 false；"
    "没有候选列表时必须为 null。"
    f"host_type 只能填 {host_type_choices('enum')} 之一，**不要填中文**；"
    "用户说「自助」「这场是自助」「自己玩」「不用主持」都填 self_play；"
    "「专业」「专业主持人」填 pro_host，「店员」「店员带玩」填 staff_guide，"
    "「少儿」「少儿向主持」填 kids_host。"
    "只陈述主持方式（例如「这场是自助」）也要抽进 slots，即使整句没有预约动词；"
    "不能因为它是陈述句就当成闲聊或 resume。"
    "duration 一律换算成分钟并带单位，写成 \"90分钟\" 这种；"
    "用户说\"三个半小时\"就是 \"210分钟\"，不要输出 3.5 这种裸数字。"
    "question_time、question_game、question_host 只属于这一问，不能写进 slots。"
    "question_host 只填用户这一问点出的真人姓名；问谁有空或只说「主持人」时必须为 null。"
    "clarification 是系统上一轮问用户的问题；不为 null 时，这句话很可能是在回答它。"
    "answer_to_pending 只在 clarification 不为 null 时才有意义："
    "accept（在同意/接受/接着说）、reject（拒绝/不要了/放弃）、"
    "unrelated（没在回答它：问了别的事、含糊、反问）。没有 clarification 时填 null。"
    "answer_to_pending 只表示态度，不改变 intent 的判断。"
    "这时仍要从 fragment 里抽出所有明确说出的槽位（游戏、人数、时间、时长、主持类型、主持人），"
    "不要因为要回答那个问题就忽略其他信息；如果 fragment 完全没在回答它，就按新意图判断。"
    "无法判断时 intent 为 unclear 且 clear 为 false。"
)

SYSTEM_PROMPT = _HEADER + render_rules() + _FIELD_RULES

_FRAGMENT_SPLIT = re.compile(r"[。！？?!；;\n]+")


def split_fragments(text: str) -> List[str]:
    """只按句末标点切开，不决定交给谁。

    **不要**加顿号：`今天、明天都行` 切开会得到孤零零的"今天"，
    被当成听不清；`血染、阿瓦隆几个人` 切出的"血染"会被当成槽位赋值。
    一句话问两款游戏，交给回答层识别多款、分别作答。
    """
    parts = [part.strip() for part in _FRAGMENT_SPLIT.split(text or "") if part.strip()]
    return parts or [""]


def parse_model_output(content: str) -> Dict[str, Any]:
    """解析模型输出。解析不了就当作"不明确"，不用词表猜意图。"""
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text).strip()
        text = re.sub(r"```$", "", text).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    intent = data.get("intent")
    if intent not in INTENTS or not isinstance(data.get("clear"), bool):
        return {}
    if intent == "unclear":
        data["clear"] = False
    return data


def build_chain(llm: Any):
    prompt = ChatPromptTemplate.from_messages([("system", SYSTEM_PROMPT), ("human", "{payload}")])
    return prompt | llm


def payload_for(
    fragment: str,
    draft: Dict[str, Any],
    recent: List[Dict[str, str]],
    pending_text: Optional[str],
) -> str:
    return json.dumps(
        {
            "fragment": fragment,
            "draft": {k: draft.get(k) for k in SLOT_FIELDS},
            "clarification": pending_text,
            "recent": recent[-4:],
        },
        ensure_ascii=False,
    )


async def understand(
    chain: Any,
    fragment: str,
    draft: Dict[str, Any],
    recent: Optional[List[Dict[str, str]]] = None,
    pending_text: Optional[str] = None,
) -> Dict[str, Any]:
    """一个片段 → 一条结构化理解结果。"""
    message = await chain.ainvoke({"payload": payload_for(fragment, draft, recent or [], pending_text)})
    content = message.content if isinstance(getattr(message, "content", None), str) else str(message)
    data = parse_model_output(content)
    if not data:
        return {"intent": "unclear", "clear": False, "missing": "intent", "fragment": fragment}
    data["fragment"] = fragment

    if not data.get("clear") and data.get("slots"):
        # 模型嘴上说"不明确"，但确实抽到了槽位 —— 说明这句话里的信息是明确的。
        # 先把槽位收下，缺什么再由 commit 追问；否则这些信息会被整句丢掉。
        data["intent"] = "slot"
        data["clear"] = True
        data.pop("ask", None)

    if not data.get("clear"):
        # 问句由系统模板生成（classify.UNCLEAR_PROMPTS），模型写的那句一律不用 ——
        # 它会问出"只有唯一答案的问题"，也会每次换个问法。
        # 分类归一化放在这里而不是 parse 里：模型可能给 intent=question 却 clear=false，
        # 只按 intent=="unclear" 归一化会漏掉那一半。
        data.pop("ask", None)
        kind = str(data.get("missing") or "").strip().lower()
        data["missing"] = kind if kind in MISSING_KINDS else "intent"

    targets = data.get("cancel_targets")
    cleaned = []
    if isinstance(targets, list):
        for target in targets:
            try:
                value = int(str(target).strip())
            except (TypeError, ValueError):
                continue
            if value >= 1:
                cleaned.append(value)
    # 字段永远存在（下游不用 `in` 判断）；非 cancel 或没提到目标就是 None
    if data.get("intent") == "cancel":
        data["cancel_targets"] = cleaned or None
    else:
        data["cancel_targets"] = None

    verdict = str(data.get("answer_to_pending") or "").strip().lower()
    data["answer_to_pending"] = verdict if verdict in ("accept", "reject", "unrelated") else None

    if data.get("intent") == "resume":
        # "继续预约 / 接着弄"：不带来新信息，只是让系统接着推进。
        # 当成一个不带槽的 slot —— 缺什么由 commit 去问，别让模型自己编一个问题。
        #
        # 所以 `understand()` 的返回值里**永远不会出现 resume**：探针看到的是 slot，
        # 不要把它当成 NLU 判错（曾经误判过一次，见 tests/test_nlu_resume.py）。
        data["intent"] = "slot"
        data["slots"] = {}
        data["clear"] = True
        data.pop("ask", None)

    return data


def build_query(original: str, draft: Dict[str, Any], item: Dict[str, Any]) -> str:
    """把"原问题 + 已知槽位"拼成检索查询。

    单说一句「下午3点」时，原始问题「谁有空」会丢，所以两边都带上。
    """
    parts = [original]
    when = item.get("question_time") or draft.get("start_time") or ""
    if when and str(when) not in original:
        parts.append(str(when))
    host = item.get("question_host") or ""
    if host and str(host) not in original:
        parts.append(str(host))
    count = draft.get("player_count")
    if count and str(count) not in original:
        parts.append(f"{count}人")
    game = item.get("question_game") or draft.get("game") or ""
    if game and str(game) not in original:
        parts.append(str(game))
    return " ".join(p for p in parts if p)
