"""工具结果 payload 的统一编码与截断。"""

from __future__ import annotations

import json
from typing import Any, Dict

MAX_OBSERVATION_CHARS = 4000


def json_text(data: Dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def truncate_observation(text: str) -> str:
    if len(text) <= MAX_OBSERVATION_CHARS:
        return text
    return text[:MAX_OBSERVATION_CHARS] + "…"
