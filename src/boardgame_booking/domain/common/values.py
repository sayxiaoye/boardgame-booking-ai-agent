"""把用户说的话换成**结构化值**：主持类型、人数。

和另外两个家分清楚：

    config/host_types.py    枚举、中文、两者的转换 —— **配置**，定一次就不动
    domain/common/text_rules.py   这是不是某类问题 —— **判断**，会随用户说法长
    domain/common/values.py（本文件）   一句话里的值是什么 —— **转换**

为什么从 `config` 搬出来：`config` 被所有层 import（含 web、db、tests），
把"用户怎么说会被认成什么"放进去，等于让最底层的基础模块承载会演进的业务词表 ——
每次改说法，diff 都出现在所有人都在读的那个文件里。
"""

from __future__ import annotations

from typing import Optional

from boardgame_booking.config.host_types import HOST_TYPE_LABELS, HostType

# 同义词 → 枚举。**只做精确匹配**（见 normalize_host_type 的说明）：
# 别的表是"枚举 + 规范标签"，这里是用户/模型可能原样吐出来的其它写法。
_HOST_TYPE_SYNONYMS = {
    "专业": HostType.PRO_HOST.value,          # 用户口语，追问时会出现
    "店员": HostType.STAFF_GUIDE.value,
    "带玩": HostType.STAFF_GUIDE.value,
    "自己玩": HostType.SELF_PLAY.value,
    "自己看规则": HostType.SELF_PLAY.value,
    "少儿": HostType.KIDS_HOST.value,
    "儿童主持": HostType.KIDS_HOST.value,
}

# 枚举值 + 规范标签 + 同义词，全部精确匹配用
_HOST_TYPE_ALIASES = {
    **{item.value: item.value for item in HostType},
    **{label: code for code, label in HOST_TYPE_LABELS.items()},
    **_HOST_TYPE_SYNONYMS,
}


def is_known(value) -> bool:
    """槽值算不算"填了"。

    和 `normalize_*` / `parse_*` 同族：那边把用户的话变成值，这边判断值有没有效。
    它是判断，所以不放 config（config 只放一对一映射）。
    """
    return value not in (None, "", "未知", "无")


def normalize_host_type(value) -> Optional[str]:
    """把枚举值 / 规范标签 / 同义词**精确**映射成主持类型枚举。

    这里**故意不做子串匹配**。以前是 `for alias in ...: if alias in text`，
    看起来宽容，实际上：
      - 用户说「不专业」会命中「专业」；
      - 而真正的问题根本不在这一层 —— 实测「…，专业主持人」时 NLU 压根没抽 host_type，
        字符串到不了这里。真正的修法是把合法值写进提示词（见 nlu.SYSTEM_PROMPT）。
    认不出就返回 None，由上层给选项追问；那比猜一个错的类型安全。
    """
    if value is None:
        return None
    text = str(value).strip()
    if text in ("", "未知", "无", "None", "null"):
        return None
    return _HOST_TYPE_ALIASES.get(text) or _HOST_TYPE_ALIASES.get(text.lower())


def parse_player_count(value) -> Optional[int]:
    """人数：只认数字形态。

    中文写法（"五个人""仨人"）交给 NLU —— 它认得出；认不出就返回 None 让流程追问。
    这一层曾经特判过 1 和 2，结果是"2 能过、3 不能过"，不是 3 少见，是有人先写了 1 和 2。
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    text = str(value).strip()
    if text in ("", "未知", "无"):
        return None
    digits = "".join(ch for ch in text if ch.isdigit())
    return int(digits) if digits else None
