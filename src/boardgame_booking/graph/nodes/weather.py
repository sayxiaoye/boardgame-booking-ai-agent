"""落单之后的天气提醒（`weather_reminder`）：**单独一个节点**。

为什么从 `commit_write` 里拆出来：
- `commit` 只写库（CQS）。天气是读外部数据，最坏要 5 秒 ——
  混在写库节点里，用户看到"预约成功"也要跟着一起等。
- 独立节点才能按节点流式输出：`commit` 完成 → 先吐"预约成功"，
  `weather_after_commit` 完成 → 天气作为第二条追上来（前端另起一只气泡）。
- 失败必须无害：拿不到天气就什么都不写，绝不影响已经落单的事实。

读的是 `state["last_saved"]`（commit 落单后留在 state 里的那单），
以及**本轮**的 `state["saved_now"]` —— `last_saved` 会跨回合保留，不能单独用它
判断这一轮是否落单，否则上一单会让只追问缺槽的回合也冒出天气。
"""

from __future__ import annotations

from typing import Any, Dict

from boardgame_booking.config.speakers import SPEAKER_WEATHER
from boardgame_booking.config.store import CITY
from boardgame_booking.graph.state import State
from boardgame_booking.graph.text import line, push


def make_weather_nodes(deps) -> Dict[str, Any]:
    async def weather_reminder(state: State) -> Dict[str, Any]:
        saved = state.get("last_saved") or {}
        # 只给“本轮真的写库成功”的预约查天气；last_saved 是会话级最近一单，会过时。
        if not state.get("saved_now") or not saved or deps.weather is None:
            return {}

        # 用户预约的是哪一刻，就问哪一刻的预报 —— 不是"当前天气"。
        # `last_saved` 是落单后的那一单，`start_time` 形如 "2026-12-20 15:00"。
        when = str(saved.get("start_time") or "")
        try:
            fetch = getattr(deps.weather, "fetch", None) or deps.weather._arun
            text = await fetch(CITY, when) or ""
            # 具体原因由客户端记（no_city / out_of_range / upstream / timeout / error）
            status = getattr(deps.weather, "last_status", None) or ("ok" if text else "fail")
        except Exception:
            text, status = "", "error"

        diag = dict(state.get("diag") or {})
        diag["weather"] = status
        out: Dict[str, Any] = {"diag": diag}
        if text:
            out["replies"] = push(state, line(SPEAKER_WEATHER, text))
        return out

    return {"weather_reminder": weather_reminder}
