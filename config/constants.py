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

_HOST_TYPE_ALIASES = {
    "pro_host": HostType.PRO_HOST.value,
    "专业主持人": HostType.PRO_HOST.value,
    "专业主持": HostType.PRO_HOST.value,
    "staff_guide": HostType.STAFF_GUIDE.value,
    "店员带玩": HostType.STAFF_GUIDE.value,
    "店员": HostType.STAFF_GUIDE.value,
    "带玩": HostType.STAFF_GUIDE.value,
    "self_play": HostType.SELF_PLAY.value,
    "自助": HostType.SELF_PLAY.value,
    "自己玩": HostType.SELF_PLAY.value,
    "自己看规则": HostType.SELF_PLAY.value,
    "kids_host": HostType.KIDS_HOST.value,
    "少儿向主持": HostType.KIDS_HOST.value,
    "少儿主持": HostType.KIDS_HOST.value,
    "儿童主持": HostType.KIDS_HOST.value,
    "少儿": HostType.KIDS_HOST.value,
}


def host_type_label(host_type: str | None) -> str:
    if not host_type:
        return ""
    return HOST_TYPE_LABELS.get(host_type, host_type)


def normalize_host_type(value) -> str | None:
    """Map a user phrase or enum value onto a host type code."""
    if value is None:
        return None
    text = str(value).strip()
    if text in ("", "未知", "无", "None", "null"):
        return None
    if text in _HOST_TYPE_ALIASES:
        return _HOST_TYPE_ALIASES[text]
    lowered = text.lower()
    if lowered in _HOST_TYPE_ALIASES:
        return _HOST_TYPE_ALIASES[lowered]
    for alias, code in sorted(_HOST_TYPE_ALIASES.items(), key=lambda item: len(item[0]), reverse=True):
        if alias in text or alias in lowered:
            return code
    return None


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
