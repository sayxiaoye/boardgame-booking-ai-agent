"""一句话 → 归到哪一类事实问题。

一个模块，一件事
----------------
- `RULES` 是**有序表**：从上往下读，`match()` 只认第一条命中的 —— 顺序即优先级。
- 判定细则（`_availability` / `_profile` / `_game` …）都在本文件里，因为都很短。
- `classify_utterance()` 是唯一对外入口，签名与旧实现一致。

为什么是表不是 if 链
--------------------
旧实现是一串 `if any(marker in text ...)`：谁写在前面谁赢，加一条规则看不见它会抢走谁。
「璀璨宝石适合新手吗」被"存在性"抢答，就是这么来的 —— 修的时候只能靠再加一个长度守卫。

表把**顺序写成数据**：改顺序 = 挪一行，看得见影响面。
语料表（`tests/fixtures/factual_corpus.json`）逐句断言"首个命中 = 快照"，
顺序被改动、或某条规则吃到不该吃的句子，测试立刻红。

改规则的姿势
------------
1. 在 `RULES` 里加一行（或在语料表里补一句）；
2. `pytest tests/test_factual_intent.py` —— 逐句比对快照 + 检查每条规则都被命中过；
3. 确认变化是有意的，再跑 `tools/gen_factual_golden.py` 更新快照，并在提交说明里写清哪句变了。

**什么时候该重新拆文件**：`RULES` 超过 15 行，或某一类判定的细则开始需要自己的依赖
（扫目录、读排班）—— 那时再拆 `intent.py`（入口）+ `rules/`（按家族分文件）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from agents.appointment.message_builder import is_status_question

BOOKING_MARKERS = ("我要预约", "帮我预约", "帮我约", "预约一场")
AVAILABILITY_MARKERS = ("有没有空", "谁有空", "哪些时段", "有空", "没空", "空档", "档期")
PROFILE_MARKERS = ("擅长", "专长", "哪些主持人", "有哪些主持人", "性别", "什么样")
GAME_MARKERS = ("几个人", "多少人", "玩多久", "多久", "要不要主持", "哪种主持")
NARRATIVE_MARKERS = (
    "怎么玩", "规则", "攻略", "好玩", "难玩", "难不难", "上手", "新手", "入门", "推荐",
)
PRICE_MARKERS = ("收费", "多少钱")

# "适合新手吗"是属性问题（归知识库），"适合几个人"是参数问题（归目录）——
# 所以只认"适合+人群"，不认光秃秃的"适合"。
_SUITABLE = re.compile(r"适合.{0,4}(新手|小白|入门|孩子|亲子|儿童|聚会|朋友|我)")

# 「有X吗 / 有没有X / X还能玩吗」——问的是"有没有这款游戏"
_QUESTION_TAILS = ("吗", "呢", "么", "嘛", "？", "?")

_TIME_WORDS = (
    "今天", "明天", "后天", "上午", "下午", "晚上", "点", "时", "分",
    "周", "月", "号", "日", "有没有", "有空", "没空", "空档", "档期",
    "哪些", "时段", "谁", "主持人", "擅长", "专长", "性别", "什么样",
    "什么", "怎么", "吗", "呢", "的", "在", "问", "一下", "帮我", "看看",
    "是否", "能不能", "可以", "几个人", "多少人", "玩多久", "多久",
    "要不要主持", "哪种主持", "店里", "有哪些", "介绍",
)
_CJK_NAME = re.compile(r"[\u4e00-\u9fff]{2,}")


@dataclass(frozen=True)
class Context:
    """规则需要的两个外部能力，显式传进来 —— 不读全局。"""

    host_names: Sequence[str]
    resolve_game: Callable[[str], Optional[Dict[str, Any]]]


# --------------------------------------------------------------------------- 工具

def matched_host_names(text: str, host_names: Sequence[str]) -> List[str]:
    """按姓名全称出现的次数收集，长名字优先，去掉被更长名字包含的短名字。"""
    found = [name for name in sorted(host_names, key=len, reverse=True) if name and name in text]
    return [name for name in found if not any(name != other and name in other for other in found)]


def _unmatched_names(text: str, known_names: Sequence[str]) -> List[str]:
    cleaned = text
    for token in list(known_names) + list(_TIME_WORDS):
        cleaned = cleaned.replace(token, " ")
    cleaned = re.sub(r"[0-9０-９:：点分时/\-]", " ", cleaned)
    return [item for item in _CJK_NAME.findall(cleaned) if item not in _TIME_WORDS]


def _has_time_hint(text: str) -> bool:
    hints = ("今天", "明天", "后天", "上午", "下午", "晚上", "点", "时", "周", "月", "号", ":")
    return any(hint in text for hint in hints) or any(ch.isdigit() for ch in text)


def _is_existence_question(text: str) -> bool:
    """「有血染吗」「有没有血染」「能约血染吗」——问的是"店里有没有这款游戏"。

    必须是**存在动词 + 疑问语气**。光有"吗"不算：
    「璀璨宝石适合新手吗」也带"吗"，但问的是适合度，该交给知识库。
    """
    if "有没有" in text:
        return True
    if any(word in text for word in ("能玩", "可以玩", "能约", "可以约")):
        return True
    if "有" in text and any(tail in text for tail in _QUESTION_TAILS):
        # 「X有哪些玩法」「X有几种主持」是在问内容，不是问有没有
        return not any(word in text for word in ("哪些", "什么", "几种", "怎么"))
    return False


def _looks_elliptical(text: str) -> bool:
    """像"名字 + 语气词"的省略问法（「阿瓦隆吗」「有血染」）。"""
    if any(tail in text for tail in _QUESTION_TAILS):
        return True
    return text.lstrip("《\"' ").startswith(("有", "能玩", "可以玩", "能约", "可以约"))


def _strip_existence(text: str) -> str:
    """剥掉动词和语气词，留下可能是游戏名的那一段。

    `resolve_game` 只做整串包含，直接丢"有血染吗"进去是匹配不上的。
    """
    result = text
    for verb in ("有没有", "能玩", "可以玩", "能约", "可以约", "有"):
        result = result.replace(verb, "")
    for tail in _QUESTION_TAILS:
        result = result.replace(tail, "")
    for filler in ("还", "都", "也", "这个", "那款", "这款"):
        result = result.replace(filler, "")
    return result.strip()


# --------------------------------------------------------------------------- 查询细则

def _availability(text: str, host_names: Sequence[str]) -> Dict[str, Any]:
    names = matched_host_names(text, host_names)
    if "哪些时段" in text:
        return _named_or_ask(text, names, "windows")
    if "谁有空" in text or ("谁" in text and "有空" in text):
        return {"kind": "who", "needs_time": not _has_time_hint(text)}
    if len(names) == 1:
        return {"kind": "moment", "host": names[0], "needs_time": not _has_time_hint(text)}
    if len(names) > 1:
        return {"kind": "ask_host", "hosts": names}
    if _unmatched_names(text, names):
        return {"kind": "unknown_host"}
    return {"kind": "ask_host", "hosts": []}


def _named_or_ask(text: str, names: List[str], kind: str) -> Dict[str, Any]:
    if len(names) == 1:
        return {"kind": kind, "host": names[0], "needs_time": not _has_time_hint(text)}
    if len(names) > 1:
        return {"kind": "ask_host", "hosts": names}
    if _unmatched_names(text, names):
        return {"kind": "unknown_host"}
    return {"kind": "ask_host", "hosts": []}


def _profile(text: str, host_names: Sequence[str]) -> Dict[str, Any]:
    if "哪些主持人" in text or "有哪些主持人" in text:
        return {"kind": "host_list"}
    names = matched_host_names(text, host_names)
    if len(names) == 1:
        return {"kind": "host_profile", "host": names[0]}
    if len(names) > 1:
        return {"kind": "ask_host", "hosts": names}
    if _unmatched_names(text, names):
        return {"kind": "unknown_host"}
    return {"kind": "ask_host", "hosts": []}


def _game(text: str, resolve_game: Callable[[str], Optional[Dict[str, Any]]]) -> Dict[str, Any]:
    game = resolve_game(text)
    if game:
        return {"kind": "game_fields", "game": game}
    if _unmatched_names(text, []) or "《" in text:
        return {"kind": "game_missing"}
    return {"kind": "none"}


# --------------------------------------------------------------------------- 规则行
Rule = Callable[[str, Context], Optional[Dict[str, Any]]]


def _rule_booking(text: str, ctx: Context) -> Optional[Dict[str, Any]]:
    if any(marker in text for marker in BOOKING_MARKERS):
        return {"kind": "booking"}
    return None


def _rule_own_status(text: str, ctx: Context) -> Optional[Dict[str, Any]]:
    if is_status_question(text):
        return {"kind": "own_status"}
    return None


def _rule_availability(text: str, ctx: Context) -> Optional[Dict[str, Any]]:
    if any(marker in text for marker in AVAILABILITY_MARKERS):
        return _availability(text, ctx.host_names)
    return None


def _rule_price(text: str, ctx: Context) -> Optional[Dict[str, Any]]:
    # 收费归知识库：命中即停，别让后面的规则再认领
    if any(marker in text for marker in PRICE_MARKERS):
        return {"kind": "none"}
    return None


def _rule_profile(text: str, ctx: Context) -> Optional[Dict[str, Any]]:
    if any(marker in text for marker in PROFILE_MARKERS):
        return _profile(text, ctx.host_names)
    return None


def _rule_narrative(text: str, ctx: Context) -> Optional[Dict[str, Any]]:
    # 玩法 / 属性问题交给知识库：命中即停，别让后面的规则再认领。
    #
    # 这条必须排在 existence 前面：「血染钟楼有攻略吗」带"有…吗"，
    # 以前被存在性规则认领，答成"有，《血染钟楼》适合 5–12 人…"，答非所问。
    # 「适合几个人」是参数问题，所以只按 `_SUITABLE`（适合+人群）匹配，
    # 不用光秃秃的"适合"，否则会把 game_fields 抢走。
    if any(marker in text for marker in NARRATIVE_MARKERS) or _SUITABLE.search(text):
        return {"kind": "none"}
    return None


_EXISTENCE_SLOT = re.compile(r"(?:有没有|能玩|可以玩|能约|可以约|有)([^吗么嘛？?]{1,12})")


def existence_focus(text: str) -> str:
    """存在性问句里，用户实际在问的那一段。

    「血染钟楼有阿瓦隆吗」问的是阿瓦隆，不是前半句提到的血染 ——
    切出「有」后面那段再解析，切不出来才退回整句。
    回答层要用同一个切法，所以抽成函数，别在两处各写一个正则。
    """
    slot = _EXISTENCE_SLOT.search(text)
    return slot.group(1) if slot else _strip_existence(text)


def _rule_existence(text: str, ctx: Context) -> Optional[Dict[str, Any]]:
    if not _is_existence_question(text):
        return None
    game = ctx.resolve_game(existence_focus(text)) or ctx.resolve_game(_strip_existence(text))
    if game:
        return {"kind": "game_exists", "game": game}
    return {"kind": "none"}


def _rule_existence_elliptical(text: str, ctx: Context) -> Optional[Dict[str, Any]]:
    if not _looks_elliptical(text):
        return None
    # 省略式：「阿瓦隆吗」「有血染」—— 只剩"名字 + 语气词"才算问存在。
    # 「璀璨宝石适合新手吗」也带"吗"，但剥完还剩一长串，说明问的是属性，交给知识库。
    stripped = _strip_existence(text)
    game = ctx.resolve_game(stripped)
    if game and len(stripped) <= len(game["name"]) + 1:
        return {"kind": "game_exists", "game": game}
    return None


def _rule_game_fields(text: str, ctx: Context) -> Optional[Dict[str, Any]]:
    if any(marker in text for marker in GAME_MARKERS):
        return _game(text, ctx.resolve_game)
    return None


RULES: Tuple[Tuple[str, Rule], ...] = (
    ("booking", _rule_booking),
    ("own_status", _rule_own_status),
    ("availability", _rule_availability),
    ("price", _rule_price),
    ("profile", _rule_profile),
    ("narrative", _rule_narrative),
    # game_fields 必须排在 existence 前面：
    # 「几个人能玩」含"能玩"，放后面会被存在性规则抢走，答成"有，《X》…"。
    # 「有血染吗」没有"几个人/多久"，所以往下走到 existence 不受影响。
    ("game_fields", _rule_game_fields),
    ("existence", _rule_existence),
    ("existence_elliptical", _rule_existence_elliptical),
)


# --------------------------------------------------------------------------- 入口

def match_with_rule(text: str, ctx: Context) -> Tuple[Optional[str], Dict[str, Any]]:
    """返回 (命中的规则名, 结果)。没命中任何规则时为 (None, {"kind": "none"})。

    规则名只给测试和排查用，**不进**结果字典 —— 结果结构与旧实现保持一致。
    """
    normalized = (text or "").replace(" ", "")
    for name, rule in RULES:
        hit = rule(normalized, ctx)
        if hit is not None:
            return name, hit
    return None, {"kind": "none"}


def match(text: str, ctx: Context) -> Dict[str, Any]:
    return match_with_rule(text, ctx)[1]


def first_rule(text: str, ctx: Context) -> Optional[str]:
    return match_with_rule(text, ctx)[0]


def first_rule(text: str, ctx: Context) -> Optional[str]:
    """哪条规则认领了这句话（测试与排查用）。"""
    return match_with_rule(text, ctx)[0]


# --------------------------------------------------------------------------- 对外入口

def classify_utterance(
    text: str,
    host_names: Sequence[str],
    resolve_game: Callable[[str], Optional[Dict[str, Any]]],
) -> Dict[str, Any]:
    """对外入口：签名与旧实现一致，调用方不用改。"""
    return match(text, Context(host_names=host_names, resolve_game=resolve_game))


__all__ = ["classify_utterance", "Context", "RULES", "match", "first_rule"]
