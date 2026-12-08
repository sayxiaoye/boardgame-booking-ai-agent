"""中文数字 → 阿拉伯数字。**只替换紧挨单位的那些。**

以前的三个解析器（时长、日/时刻、钟点线索）各写一套，改一处漏一处。
共同的那部分只有这一件事：认出"三""两""十二"这类写法。
单独放一个文件，是因为它是唯一需要"知道中文怎么数数"的地方。
"""

from __future__ import annotations

import re
from typing import Optional

_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}

# 只替换"紧挨着单位/半"的中文数字，避免动到"一共""一起"里的"一"
_NUMBER_BEFORE_UNIT = re.compile(
    r"([零〇一二两三四五六七八九十]{1,3})(?=\s*个?\s*(?:半|小时|钟头|分钟|分|点|时|h|H))"
)


def cn_to_int(token: str) -> Optional[int]:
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


def replace_cn_numbers(text: str) -> str:
    """把"紧挨单位"的中文数字换成阿拉伯数字；换不了的保持原样。"""

    def swap(match):
        number = cn_to_int(match.group(1))
        return str(number) if number is not None else match.group(1)

    return _NUMBER_BEFORE_UNIT.sub(swap, text)
