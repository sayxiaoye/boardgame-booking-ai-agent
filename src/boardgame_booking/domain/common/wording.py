"""共享文案：把枚举写成**给用户的一句话**。

和 `domain/factual/wording.py` 的区别：
  · 本文件只放**两个以上领域都要用**的句子（目前是主持类型的可选清单）；
  · 单个领域自己的话术，仍然留在那个领域的 `wording.py` 里。

为什么这些不放 `config/`：句子里有顿号、「，或」的语序、给模型看的括号格式 ——
它们会随着"我们想怎么说话"变，而 `config/host_types.py` 里只该有改一次就不动的映射。
"""

from __future__ import annotations

from boardgame_booking.config.host_types import HOST_TYPE_LABELS, HostType


def host_type_choices(style: str = "or") -> str:
    """四个主持类型拼成一句可选清单 —— **唯一来源**。

    三种形状是因为三个地方要的东西不一样，措辞曾经各写各的、连连接词都分叉：

        "or"     专业主持人、店员带玩、自助，或少儿向主持     追问用户
        "plain"  专业主持人、店员带玩、自助、少儿向主持       说明规则
        "enum"   pro_host（专业主持人）、staff_guide（店员带玩）、…   给模型看

    顺序跟着 `HostType` 定义走，改枚举就自动同步。
    """
    pairs = [(item.value, HOST_TYPE_LABELS[item.value]) for item in HostType]
    if style == "enum":
        return "、".join(f"{code}（{label}）" for code, label in pairs)
    labels = [label for _, label in pairs]
    if style == "plain":
        return "、".join(labels)
    return "、".join(labels[:-1]) + "，或" + labels[-1]
