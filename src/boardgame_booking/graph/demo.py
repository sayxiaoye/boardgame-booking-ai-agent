"""离线演示：五轮对话走完"咨询追问 → 预约追问 → 摘要 → 落单"。

    python -m boardgame_booking.graph.demo

不需要 API Key（模型用 tests/scripted_chat.py 的脚本化假模型）。
"""

from __future__ import annotations

import asyncio
import json

from boardgame_booking.graph import Deps, build_app, conv_thread_id
from boardgame_booking.domain.booking.host_finder import HostFinder
from boardgame_booking.domain.booking.message_builder import MessageBuilder
from tests.scripted_chat import ScriptedChatModel
from boardgame_booking.domain.factual.responder import Answer
from boardgame_booking.config.speakers import REPLY_CONSULT
from boardgame_booking.config.time_config import time_config

# 用未来时刻，别写死 2026-11-28 —— 那会变成"上一单"，草稿守卫会把它清掉
_FUTURE = (time_config.now() + __import__("datetime").timedelta(days=3)).strftime("%Y-%m-%d")


def J(**kw) -> str:
    d = {"clear": True, "intent": "question", "slots": {}, "source": "db"}
    d.update(kw)
    return json.dumps(d, ensure_ascii=False)


class Facts:
    """假的档期端口：有可解析时刻就回答，否则反问时间。"""

    async def reply(self, text, agent=None):
        # 真实的 FactualResponder 能解析 "2026-11-28 15:00"，这里用同样的判据
        if "点" not in text and ":" not in text:
            return Answer(f"{REPLY_CONSULT}请问要查哪一天、几点？", ask="start_time")
        return Answer(f"{REPLY_CONSULT}陈屿在周六 15:00 有空。")


class Consultant:
    async def process_consultation(self, text: str, conversation_id: str = "default") -> str:
        return f"{REPLY_CONSULT}场地费 50 元 / 小时，自助场不额外收主持费。"


class FakeDB:
    def __init__(self):
        self.rows = []

    def save_booking(self, host_id, start, end, history, conversation_id=None):
        self.rows.append({"host_id": host_id, "start": str(start), "end": str(end), **history})
        return True


async def main() -> None:
    llm = ScriptedChatModel(
        replies=[
            # 第 1 轮：咨询，没说时间
            J(intent="question", clear=True, source="db", understood="查询有空的主持人"),
            # 第 3 轮：转预约
            J(
                intent="slot",
                clear=True,
                slots={
                    "game": "卡卡颂",
                    "player_count": 4,
                    "host_type": "self_play",
                    "start_time": f"{_FUTURE} 15:00",
                },
            ),
            # 第 4 轮「90分钟」：预约追问的答案走 NLU 理解
            J(intent="slot", clear=True, slots={"duration": "90分钟"}),
            # 第 5 轮：确认摘要 → 落单
            J(intent="agree_summary", clear=True),
        ]
    )

    db = FakeDB()
    deps = Deps(
        llm=llm,
        factual=Facts(),
        consultant=Consultant(),
        message_builder=MessageBuilder(),
        host_finder=HostFinder(),
        database=db,
        time_parser=lambda text: f"{_FUTURE} 15:00" if "3点" in text else None,
    )
    app = build_app(deps)
    cfg = {"configurable": {"thread_id": conv_thread_id("demo", "1")}, "recursion_limit": 60}

    turns = [
        "主持人都谁有空",
        "周六下午3点",
        "那帮我约4个人玩卡卡颂，自助，周六下午3点",
        "90分钟",
        "确认",
    ]

    state = {}
    for i, text in enumerate(turns, 1):
        before = len(llm.seen)
        state = await app.ainvoke({"user_input": text}, cfg)
        head = next(iter((state.get("pending") or {}).values()), None)
        print(f"\n--- 第 {i} 轮 ---")
        print(f"用户: {text}")
        print(f"回复: {(state.get('replies') or ['<空>'])[0]}")
        print(f"pending: {head.get('text') if head else '无'}")
        print(f"草稿: { {k: v for k, v in (state.get('draft') or {}).items() if v} }")
        print(f"本轮模型调用: {len(llm.seen) - before} 次")

    print(f"\n落库记录: {db.rows}")


if __name__ == "__main__":
    asyncio.run(main())
