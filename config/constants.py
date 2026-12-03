from enum import Enum

busy_periods_dict = {}  # { host_id: [ {"start": "...", "end": "..."} ] }


class HostType(str, Enum):
    PRO_HOST = "pro_host"
    STAFF_GUIDE = "staff_guide"
    SELF_PLAY = "self_play"
    KIDS_HOST = "kids_host"


HOST_TYPE_LABELS = {
    HostType.PRO_HOST.value: "专业主持人",
    HostType.STAFF_GUIDE.value: "店员带玩",
    HostType.SELF_PLAY.value: "自助",
    HostType.KIDS_HOST.value: "少儿向主持",
}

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


def host_type_label(host_type: str | None) -> str:
    if not host_type:
        return ""
    return HOST_TYPE_LABELS.get(host_type, host_type)


def normalize_host_type(value) -> str | None:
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


def parse_player_count(value):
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


def is_known(value) -> bool:
    return value not in (None, "", "未知", "无")


# ---------------------------------------------------------------- 发言人
# 前端把 `[REPLY][谁]` 里的"谁"渲染成小标签，所以这几个名字就是用户看到的身份。
# `agents/` 只拼文本、不判断流程，所以直接用下面的前缀常量，别再手写中文字面量。
SPEAKER_ASSISTANT = "桌游助手"   # 入口层：澄清、闲聊、取消
SPEAKER_BOOKING = "预约助手"
SPEAKER_CONSULT = "咨询助手"


def reply_tag(speaker: str) -> str:
    """`[REPLY][谁]` 前缀。前端靠它分段，并把"谁"渲染成小标签。"""
    return f"[REPLY][{speaker}]"


def thought_tag(speaker: str) -> str:
    """`[THOUGHT][谁]` 前缀，前端渲染成淡色思考行。"""
    return f"[THOUGHT][{speaker}]"


REPLY_ASSISTANT = reply_tag(SPEAKER_ASSISTANT)
REPLY_BOOKING = reply_tag(SPEAKER_BOOKING)
REPLY_CONSULT = reply_tag(SPEAKER_CONSULT)
THOUGHT_ASSISTANT = thought_tag(SPEAKER_ASSISTANT)
THOUGHT_BOOKING = thought_tag(SPEAKER_BOOKING)
THOUGHT_CONSULT = thought_tag(SPEAKER_CONSULT)
