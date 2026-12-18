"""用户偏好的追问建议（纯规则 / 纯文案：不碰 DB、不调 LLM）。

所有偏好只以**追问里的可见建议**出现，
用户显式回应后才进入草稿；这里不做任何自动填槽。
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, Optional, Sequence

from boardgame_booking.config.host_types import HOST_TYPE_LABELS, host_type_label

# 初定值（不是上线设定）：偏好时长上限 240 分钟；置信度至少 1（一次落单即算偏好）
MAX_PREFERENCE_DURATION_MINUTES = 240
PREFERENCE_MIN_CONFIDENCE = 1

_TIME_PERIODS = ("上午", "下午", "晚上")
_DURATION_RE = re.compile(r"^\d+$")

# duration 追问的确定性回答词表（初定）：只在 duration_pref_pending 为真时生效
_PREFERRED_DURATION_WORDS = ("按上次", "上次那个", "上次的", "老样子", "照旧")
_CATALOG_DURATION_WORDS = ("按建议", "默认", "建议时长", "按建议时长", "用建议")


def preferred_host_id(prefs: Optional[Dict[str, Any]]) -> Optional[int]:
    """`prefs["host"]` → int；空/非法/非正 → None。"""
    raw = (prefs or {}).get("host")
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        value = int(text)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def preferred_duration(
    prefs: Optional[Dict[str, Any]],
    max_minutes: int = MAX_PREFERENCE_DURATION_MINUTES,
) -> Optional[int]:
    """`prefs["duration"]` → 合法分钟数；非纯数字 / ≤0 / >上限 → None。"""
    raw = (prefs or {}).get("duration")
    if raw is None:
        return None
    text = str(raw).strip()
    if not _DURATION_RE.match(text):
        return None
    minutes = int(text)
    if minutes <= 0 or minutes > max_minutes:
        return None
    return minutes


def host_type_hint(
    prefs: Optional[Dict[str, Any]],
    allowed_host_types: Optional[Iterable[str]] = None,
) -> str:
    """缺 host_type 时的提示后缀；偏好值未知或被游戏禁止 → 空串。"""
    value = str((prefs or {}).get("host_type") or "").strip()
    if value not in HOST_TYPE_LABELS:  # 未知 code 一律不提示（host_type_label 会把未知值原样返回）
        return ""
    label = host_type_label(value) or value
    if allowed_host_types is not None and value not in set(allowed_host_types):
        return ""
    return f"上次你选的是「{label}」，回复「{label}」即可。"


def game_hint(
    prefs: Optional[Dict[str, Any]],
    valid_game_names: Optional[Iterable[str]] = None,
) -> str:
    """缺 game 时的提示后缀；偏好游戏已不在目录（传了名单）→ 空串。"""
    value = str((prefs or {}).get("game") or "").strip()
    if not value:
        return ""
    if valid_game_names is not None and value not in set(valid_game_names):
        return ""
    return f"（上次约的是《{value}》，回复游戏名即可）"


def time_hint(prefs: Optional[Dict[str, Any]]) -> str:
    """缺时间时的提示后缀；只认上午/下午/晚上。"""
    value = str((prefs or {}).get("time") or "").strip()
    if value not in _TIME_PERIODS:
        return ""
    return f"（你通常{value}来，要看看{value}的时段吗？）"


def duration_question(
    prefs: Optional[Dict[str, Any]],
    draft: Optional[Dict[str, Any]],
    catalog_default_minutes: Any,
) -> str:
    """时长两选问句：偏好合法且 ≠ 目录建议时才返回，否则空串。"""
    pref_min = preferred_duration(prefs)
    if pref_min is None or catalog_default_minutes is None:
        return ""
    try:
        catalog_min = int(catalog_default_minutes)
    except (TypeError, ValueError):
        return ""
    if catalog_min <= 0 or pref_min == catalog_min:
        return ""
    game = str((draft or {}).get("game") or "").strip()
    suggested = (
        f"《{game}》建议的 {catalog_min} 分钟" if game else f"建议的 {catalog_min} 分钟"
    )
    return (
        f"时长按上次的 {pref_min} 分钟，还是按{suggested}？"
        "回复分钟数即可（回复「按建议」用建议时长）。"
    )


def preferred_host_from_candidates(
    prefs: Optional[Dict[str, Any]],
    candidates: Sequence[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """只在传入候选池里找偏好 host（不查库、不看档期）。"""
    target_id = preferred_host_id(prefs)
    if target_id is None:
        return None
    for host in candidates or []:
        if host.get("id") == target_id:
            return host
    return None


def build_question_overrides(
    prefs: Optional[Dict[str, Any]],
    missing: Sequence[str],
    draft: Optional[Dict[str, Any]],
    base_prompts: Dict[str, str],
    *,
    catalog_names: Optional[Iterable[str]] = None,
    allowed_host_types: Optional[Iterable[str]] = None,
    catalog_default_minutes: Any = None,
) -> Dict[str, str]:
    """按缺槽生成要替换的追问句（没有建议时不出现在返回里）。"""
    overrides: Dict[str, str] = {}
    if not prefs:
        return overrides
    if "host_type" in missing:
        hint = host_type_hint(prefs, allowed_host_types)
        if hint:
            overrides["host_type"] = f"{base_prompts.get('host_type', '')}{hint}"
    if "game" in missing:
        hint = game_hint(prefs, catalog_names)
        if hint:
            overrides["game"] = f"{base_prompts.get('game', '')}{hint}"
    if "start_time" in missing:
        hint = time_hint(prefs)
        if hint:
            overrides["start_time"] = f"{base_prompts.get('start_time', '')}{hint}"
    if "duration" in missing and (draft or {}).get("duration_pref_pending"):
        question = duration_question(prefs, draft, catalog_default_minutes)
        if question:
            overrides["duration"] = question
    return overrides


def resolve_duration_choice(
    text: Optional[str],
    preferred_minutes: Optional[int],
    catalog_minutes: Optional[int],
) -> Optional[int]:
    """duration 两选问句的回答 → 分钟数；不是这两类的快捷说法 → None（交回 NLU/正则）。"""
    compact = re.sub(r"[\s，。！？,.!?「」\"'（）()]", "", text or "")
    if not compact:
        return None
    if any(word in compact for word in _PREFERRED_DURATION_WORDS):
        return preferred_minutes if preferred_minutes and preferred_minutes > 0 else None
    if any(word in compact for word in _CATALOG_DURATION_WORDS):
        if catalog_minutes is None:
            return None
        try:
            value = int(catalog_minutes)
        except (TypeError, ValueError):
            return None
        return value if value > 0 else None
    return None


def apply_duration_preference_rule(
    draft: Dict[str, Any],
    prefs: Optional[Dict[str, Any]],
    catalog_default_minutes: Any,
    *,
    explicit_duration: bool = False,
) -> None:
    """在 `book` 节点里显式槽位归一之后调用。

    - 用户本轮显式给了 duration → 不动它（只清 pending 标记）；
    - 偏好合法且与目录建议不同、且当前时长只是默认/缺失 → 撤掉目录默认，置
      `duration_pref_pending=True`，让 commit_ask 用两选问句追问；
    - 否则：清 pending，并在时长缺失时补回目录默认（保留现状行为）。
    """
    if explicit_duration:
        draft.pop("duration_pref_pending", None)
        return

    pref_min = preferred_duration(prefs)
    catalog_min = None
    if catalog_default_minutes is not None:
        try:
            value = int(catalog_default_minutes)
        except (TypeError, ValueError):
            value = 0
        catalog_min = value if value > 0 else None

    differs = pref_min is not None and catalog_min is not None and pref_min != catalog_min
    if differs:
        duration = draft.get("duration")
        is_blank = duration is None or not str(duration).strip()
        if draft.get("duration_defaulted") or draft.get("duration_pref_pending") or is_blank:
            draft.pop("duration", None)
            draft["duration_defaulted"] = False
            draft["duration_pref_pending"] = True
        return

    if draft.get("duration_pref_pending"):
        draft.pop("duration_pref_pending", None)
    duration = draft.get("duration")
    is_blank = duration is None or not str(duration).strip()
    if is_blank and catalog_min is not None:
        draft["duration"] = f"{catalog_min}分钟"
        draft["duration_defaulted"] = True
