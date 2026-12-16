"""真依赖跑一遍（会调用真实模型与本地数据库）。

    python -m boardgame_booking.graph.examples.live_chat

只做只读的咨询轮次，不会写预约。
目的：证明图能接上你现有的 FactualResponder / 知识库 / 时间解析，
而不是只能在假端口上跑测试。
"""

from __future__ import annotations

import asyncio

from boardgame_booking.graph import build_app, build_live_deps, conv_thread_id


async def main() -> None:
    deps = build_live_deps(user_id="live-demo")
    try:
        app = build_app(deps)
        cfg = {"configurable": {"thread_id": conv_thread_id("live-demo", "1")}, "recursion_limit": 80}

        turns = [
            "主持人都谁有空",
            "明天下午3点",
            "那阿瓦隆怎么收费",
        ]

        state = {}
        for i, text in enumerate(turns, 1):
            state = await app.ainvoke(
            {"user_input": text, "user_key": "live-demo", "conversation_id": "demo"}, cfg
        )
            head = next(iter((state.get("pending") or {}).values()), None)
            print(f"\n=== 第 {i} 轮 ===")
            print(f"用户: {text}")
            print(f"回复: {(state.get('replies') or ['<空>'])[0]}")
            print(f"pending: {head.get('original_question') if head else '无'}")
            print(f"草稿: { {k: v for k, v in (state.get('draft') or {}).items() if v} }")
    finally:
        weather = getattr(deps, "weather", None)
        if weather is not None and hasattr(weather, "stop"):
            await weather.stop()


if __name__ == "__main__":
    asyncio.run(main())
