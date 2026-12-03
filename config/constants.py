"""配置与契约：**一对一映射和纯模板，仅此而已。**

三条分界（详见 `docs/layering.md`）：

    一对一映射 / 纯模板            放这里          HostType、HOST_TYPE_LABELS、
                                                 host_type_label、SPEAKER_、reply_tag

    成句话（连接词、语序、语气）    agents/common/wording.py    host_type_choices

    判断（这句话/这个值算什么）      agents/common/values.py、text_rules.py

判据不是"有没有 def"，而是"这个 def 会不会随着我们想怎么说话而变"。
`tests/test_architecture.py` 用白名单钉住这三个 def。
"""

from enum import Enum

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


def host_type_label(host_type: str | None) -> str:
    """枚举 → 中文标签。标签是**配置**，所以放在这里。"""
    if not host_type:
        return ""
    return HOST_TYPE_LABELS.get(host_type, host_type)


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
