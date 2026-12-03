"""**纯数据**：枚举、标签表、发言人名字、以及由它们算出来的前缀常量。

这里**一个 def 都没有**，规则由 `tests/test_architecture.py` 钉住
（`test_constants_is_pure_data`）。有行为的东西各有各的家：

    config/host_labels.py    值 ↔ 中文（host_type_label、join_host_type_labels）
    config/speakers.py       [REPLY][谁] / [THOUGHT][谁] 的拼接（reply_tag、thought_tag）
    agents/common/wording.py 成句的文案（连接词、语序、语气）
    agents/common/values.py  判断与解析（is_known、normalize_*、parse_*）

判据：**会不会随"用户怎么说"或"我们想怎么说"而变**。会变的都不在这儿。
详见 `docs/layering.md`。
"""

from enum import Enum

from config.speakers import reply_tag, thought_tag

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


# ---------------------------------------------------------------- 发言人
# 前端把 `[REPLY][谁]` 里的"谁"渲染成小标签，所以这几个名字就是用户看到的身份。
# `agents/` 只拼文本、不判断流程，所以直接用下面的前缀常量，别再手写中文字面量。
SPEAKER_ASSISTANT = "桌游助手"   # 入口层：澄清、闲聊、取消
SPEAKER_BOOKING = "预约助手"
SPEAKER_CONSULT = "咨询助手"

REPLY_ASSISTANT = reply_tag(SPEAKER_ASSISTANT)
REPLY_BOOKING = reply_tag(SPEAKER_BOOKING)
REPLY_CONSULT = reply_tag(SPEAKER_CONSULT)
THOUGHT_ASSISTANT = thought_tag(SPEAKER_ASSISTANT)
THOUGHT_BOOKING = thought_tag(SPEAKER_BOOKING)
THOUGHT_CONSULT = thought_tag(SPEAKER_CONSULT)
