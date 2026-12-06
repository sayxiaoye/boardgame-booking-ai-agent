"""主持类型：枚举、中文标签、以及两者的相互转换。

一个家族一个文件。改"专业主持人的中文叫什么"或"加一种主持类型"，
只需要打开这一处 —— 不用再去翻 `constants.py` 和 `host_labels.py` 两个地方。

放在 `config/` 包里的原因：`services/` 和 `api/` 也在用，
搬进 `agents/common/` 会让服务层反向依赖 agent 层
（守卫：`tests/test_architecture.py::test_services_never_import_agents`）。

`host_type_label` 与 `join_host_type_labels` 只差一个 `s`，所以后者名字带 `join_`，
且传进单个字符串时直接 `TypeError` —— 否则会静默吐出「p、r、o、_、h、o、s、t」。
"""

from __future__ import annotations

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
    """枚举 → 中文标签。认不出的原样返回（不吞信息，也不猜）。"""
    if not host_type:
        return ""
    return HOST_TYPE_LABELS.get(host_type, host_type)


def join_host_type_labels(types) -> str:
    """多个主持类型 → 「专业主持人、店员带玩」。

    空值/认不出的标签原样保留（`host_type_label(None)` 返回空串会被跳过）。
    """
    if isinstance(types, str):
        raise TypeError("收的是一串主持类型；单个值请用 host_type_label()")
    return "、".join(label for label in (host_type_label(item) for item in types or []) if label)
