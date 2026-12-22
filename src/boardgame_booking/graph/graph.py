"""把节点接成图 + checkpointer。

跨轮追问**不用 interrupt**：
    一次 invoke 跑到 END 就结束，下次从 START 重新进，
    但状态由 checkpointer 按 thread_id 恢复。
interrupt 只用于"同一次运行内等人审批"，用在这里会踩节点重跑的坑。
"""

from __future__ import annotations

import os
from typing import Any, Optional

from langgraph.graph import END, START, StateGraph

from boardgame_booking.config.paths import CHECKPOINT_FILE
from boardgame_booking.graph.subgraphs.commit import build_commit_graph
from boardgame_booking.graph.nodes import make_all_nodes
from boardgame_booking.graph.state import State


async def open_sqlite_checkpointer(path: Optional[str] = None):
    """跨进程持久的 checkpointer（异步版）。

    图用 `ainvoke` 跑，所以必须用 AsyncSqliteSaver。
    在应用启动时创建一次并复用，不要每个请求新建连接。
    进程重启后 pending 还在 —— 这是"状态真的持久化了"的唯一证据。
    """
    import aiosqlite
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    target = path or str(CHECKPOINT_FILE)
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    conn = await aiosqlite.connect(target)
    return AsyncSqliteSaver(conn)


def memory_checkpointer():
    from langgraph.checkpoint.memory import MemorySaver

    return MemorySaver()


async def close_checkpointer(saver) -> None:
    """关闭 checkpointer 的连接。

    aiosqlite 会把后台线程养着，不关的话进程退出时会挂住
    （表现就是"测试跑完了但命令不返回"）。
    """
    conn = getattr(saver, "conn", None)
    if conn is None:
        return
    try:
        await conn.close()
    except Exception:
        pass


def build_app(deps, checkpointer: Optional[Any] = None):
    nodes = make_all_nodes(deps)

    # 守卫问过话就结束本轮，否则复用入口自己的分叉逻辑（不复制一份，免得两处漂移）
    def route_guard(state):
        if state.get("stop_reason"):
            return "end_turn"
        return nodes["route_entry"](state)

    nodes["route_guard"] = route_guard

    g = StateGraph(State)

    for name in (
        "turn_entry",
        "draft_guard",
        "split",
        "understand",
        "dispatch",
        "ask_unclear",
        "book",
        "consult",
        "chat",
        "weather_reminder",
        "end_turn",
    ):
        g.add_node(name, nodes[name])

    # 提交阶段（check / ask / lookup / summary / write + 回环）装成一个子图
    g.add_node("commit", build_commit_graph(nodes))

    g.add_edge(START, "turn_entry")

    # 入口先过草稿守卫：上次那单还算不算数，在这一步定
    g.add_edge("turn_entry", "draft_guard")

    # 守卫之后分叉：接上了 pending 就直接进业务，否则才去拆句分类
    g.add_conditional_edges(
        "draft_guard",
        nodes["route_guard"],
        {"dispatch": "dispatch", "split": "split", "end_turn": "end_turn"},
    )

    g.add_edge("split", "understand")
    g.add_edge("understand", "dispatch")

    # 片段循环（旧流程图里的 more 循环）
    g.add_conditional_edges(
        "dispatch",
        nodes["route_next"],
        {
            "book": "book",
            "consult": "consult",
            "chat": "chat",
            "unclear": "ask_unclear",
            "commit": "commit",
            "end_turn": "end_turn",
        },
    )

    for name in ("consult", "chat", "ask_unclear"):
        g.add_edge(name, "dispatch")

    # 片段循环：预约片段处理完后回到 dispatch，继续本句后面的片段（例如「…。这场是自助」）；
    # 所有片段走完再由 route_next 进 commit（未碰过预约时 end_turn）。
    g.add_edge("book", "dispatch")
    # 落单之后先说话（成功文案），再去取天气 —— 拆成两个节点是为了"按节点流式输出"
    g.add_edge("commit", "weather_reminder")
    g.add_edge("weather_reminder", "end_turn")

    g.add_edge("end_turn", END)

    return g.compile(checkpointer=checkpointer or memory_checkpointer())


def conv_thread_id(user_id: Any, conversation_id: Any = None) -> str:
    """thread_id 按会话分，不按用户分。

    按 user_id 分会把同一用户两个窗口的 pending 混在一起。
    """
    return f"conv-{user_id}-{conversation_id or 'default'}"
