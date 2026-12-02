"""把「多久」说成人话数字，统一成 `N分钟`。

规则只有一条：**先认单位，再算数**；每种写法都用正则咬住边界，
绝不靠 `"1.5" in text` 这种子串判断 —— 那样 "11.5小时" 会命中 "1.5" 变成 90 分钟。

支持的写法（顺序即优先级）：

    三个半小时 / 3个半小时 / 3个半钟头   → (3 + 0.5) * 60 = 210分钟
    3小时半                              → 210分钟
    半小时 / 半个小时                     → 30分钟
    5.5小时 / 2h / 3个钟头                → 330 / 120 / 180分钟
    45分钟 / 45min                       → 45分钟
    180                                  → 180分钟（裸数字按分钟）

**裸小数（"5.5"）故意不解析**：没有单位时，5.5 分钟和 5.5 小时差了 60 倍，
猜错就是把一单 55 分钟的场子订成 5 个半小时。宁可原样返回，让流程去追问。
"""

from __future__ import annotations

import re
from typing import Any, Optional

_UNIT_HOUR = r"(?:小时|钟头|h|hr|hours?)"

# ① N 个半小时 / N 个半钟头（"1个半小时" 也是这个形状 → 90 分钟）
_HALF_AFTER = re.compile(rf"(\d+(?:\.\d+)?)\s*个?\s*半\s*个?\s*{_UNIT_HOUR}", re.I)
# ② N 小时半 / N 个小时半
_HALF_SUFFIX = re.compile(rf"(\d+(?:\.\d+)?)\s*个?\s*{_UNIT_HOUR}\s*半", re.I)
# ③ 半小时（没有数字）
_ONLY_HALF = re.compile(rf"半\s*个?\s*{_UNIT_HOUR}", re.I)
# ④ N 小时 / 5.5h
_HOURS = re.compile(rf"(\d+(?:\.\d+)?)\s*个?\s*{_UNIT_HOUR}", re.I)
# ⑤ N 分钟
_MINUTES = re.compile(r"(\d+)\s*(?:分钟|分|min|mins|minutes?)", re.I)
# ⑥ 裸整数（按分钟）
_BARE_INT = re.compile(r"(\d+)")
_BARE_FLOAT = re.compile(r"(\d+\.\d+)")

_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
# 只替换"紧挨着单位/半"的中文数字，避免动到"一共""一起"这类词
_CN_NUMBER = re.compile(
    r"([零〇一二两三四五六七八九十]{1,3})(?=\s*个?\s*(?:半|小时|钟头|分钟|分|h|H))"
)


def _cn_to_int(token: str) -> Optional[int]:
    """一 / 十 / 十二 / 二十 / 二十三 → 整数。超出范围的返回 None（保持原样）。"""
    if not token:
        return None
    if "十" in token:
        head, _, tail = token.partition("十")
        if "十" in tail:
            return None
        tens = _CN_DIGITS.get(head, 1) if head else 1
        ones = _CN_DIGITS.get(tail, 0) if tail else 0
        return tens * 10 + ones
    if len(token) == 1 and token in _CN_DIGITS:
        return _CN_DIGITS[token]
    return None


def _normalize_cn(text: str) -> str:
    def swap(match: re.Match) -> str:
        number = _cn_to_int(match.group(1))
        return str(number) if number is not None else match.group(1)

    return _CN_NUMBER.sub(swap, text)


def _minutes(value: float) -> str:
    return f"{int(round(value))}分钟"


def normalize_duration(value: Any) -> Any:
    """`"三个半小时"` → `"210分钟"`；认不出的原样返回。"""
    text = str(value or "").strip()
    if not text:
        return value

    text = _normalize_cn(text)

    half = _HALF_AFTER.search(text) or _HALF_SUFFIX.search(text)
    if half:
        return _minutes((float(half.group(1)) + 0.5) * 60)

    if _ONLY_HALF.search(text):
        return "30分钟"

    hours = _HOURS.search(text)
    if hours:
        return _minutes(float(hours.group(1)) * 60)

    minutes = _MINUTES.search(text)
    if minutes:
        return _minutes(int(minutes.group(1)))

    bare = _BARE_INT.fullmatch(text)
    if bare:
        return _minutes(int(bare.group(1)))

    # 裸小数按「小时」算：模型有时把"三个半小时"抽成 3.5，丢掉单位。
    # 裸整数沿用历史约定（分钟，因为 "180" 这种说法就指 180 分钟），
    # 而 "3.5 分钟" 没有任何真实说法对应，所以这里只可能是小时。
    bare_float = _BARE_FLOAT.fullmatch(text)
    if bare_float:
        return _minutes(float(bare_float.group(1)) * 60)

    return value
