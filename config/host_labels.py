"""主持类型的**标签访问器**：枚举值 ↔ 中文。

它是行为，不是数据，所以不放在 `config/constants.py`（那里只放表）。
但**必须留在 `config/` 包里**：`services/` 和 `api/` 也在用 ——
搬进 `agents/common/` 会让服务层反向依赖 agent 层。

`host_type_label` 与 `join_host_type_labels` 只差一个 `s`，所以：
  · 后者名字带 `join_`：一眼看出"要一串输入、产出拼接结果"；
  · 后者传进单个字符串时直接 `TypeError` —— 否则会静默吐出「p、r、o、_、h、o、s、t」。
"""

from __future__ import annotations

from config.constants import HOST_TYPE_LABELS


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
