"""NLU：拆句 + 逐片段理解 + 检索查询拼装。

最初这三个纯函数放在 `agents/task_classification/sentence_flow.py` 里，
迁移时直接 import 复用。现在旧模块已删除，它们归这里 —— 只有一份实现。
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from langchain_core.prompts import ChatPromptTemplate

from agents.common.wording import host_type_choices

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

SYSTEM_PROMPT = (
    "你是桌游预约系统的意图理解和歧义判断。"
    "只输出一个 JSON 对象，不要输出解释。"
    "intent 只能是 question、slot、status、chitchat、cancel、agree_host、"
    "reject_host、agree_summary、reject_summary、resume、unclear 之一。"
    "question 是问事实（谁有空、这款几人玩、怎么玩）；"
    "slot 是用户在给出要预约的信息（我要预约、4个人、明天三点）。"
    "status 只用于问**自己已经下过的那一单**（我的预约、我约的、预约进度、约上了吗、还能取消吗）——"
    "它的对象永远是「我的单」。问「某位主持人某个时间有没有空」「某人现在忙不忙」是 question，"
    "哪怕句子里出现了人名和时间。"
    "resume 表示用户只想接着推进当前这单预约（继续、接着弄、下一步、继续预约），"
    "这时 slots 必须为空 —— 缺什么由系统自己问，不要替用户编一个问题。"
    "clear 为 true 或 false。不明确时 clear 为 false，并用 missing 指出缺哪一类："
    "intent（不知道用户想做什么）、entity（不知道指哪款游戏或哪位主持人）、"
    "when（时间说不清）。不要自己写问句，问句由系统生成。"
    "注意：「没说时间」不等于不明确 —— 问「谁有空」「有哪些主持人」「血染钟楼几个人」这类，"
    "即使缺参数也要 clear=true，缺的参数由系统后续追问；clear=false 只用于真的听不懂在说什么。"
    "understood 是结合上下文后的完整意思。"
    "source_pref 用 db、kb 或 both，表示**先查哪一边**（不是最终判定）："
    "档期、档案、人数、时长用 db，玩法、收费、地址用 kb。"
    "slots 只放这次明确说出的 game、player_count、start_time、duration、host_type、host_name。"
    f"host_type 只能填 {host_type_choices('enum')} 之一，**不要填中文**；"
    "用户只说「专业」「店员」「自己玩」时，对应上面第一个、第二个、第三个。"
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

    verdict = str(data.get("answer_to_pending") or "").strip().lower()
    data["answer_to_pending"] = verdict if verdict in ("accept", "reject", "unrelated") else None

    if data.get("intent") == "resume":
        # "继续预约 / 接着弄"：不带来新信息，只是让系统接着推进。
        # 当成一个不带槽的 slot —— 缺什么由 commit 去问，别让模型自己编一个问题。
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
