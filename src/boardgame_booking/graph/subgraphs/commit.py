"""预约提交阶段（commit）：装成一个子图。

主图里它原本是 **5 个平铺节点**：

    commit_check ─┬─ commit_ask ────→ end_turn
                  ├─ commit_lookup ─┐   （查不到人：回去再查）
                  ├─ commit_summary ┤
                  ├─ commit_write ──┤
                  └─ end            ↓

装成子图之后：

- 主图少 4 个节点，`docs/graph.mmd` 上一眼能看出"提交"是一块；
- 这段能**单独测**（`build_commit_graph(nodes)` + 直接 `ainvoke` 一个小状态），
  不必拼整张对话图；
- `lookup → check` 的回环留在子图内部，主图的边不会因为它变多。

**为什么 `book` 不一起装进来**：主图有两条路进入这一块 ——
`dispatch --book-->`（处理完片段，接着提交）和 `dispatch --commit-->`
（片段已经走完，只是这轮碰过预约）。后者进来时 `book` 不该再跑。
把 `book` 包进来就得在子图入口再判一次"我是从哪进来的"，
等于把 `route_next` 的判断抄第二遍。所以边界画在 `commit_check`。

子图与主图**共用 `State`**、不单独建 checkpointer —— 父图的 checkpointer
会连同子图的每一步一起存。这一点没有额外配置：子图作为节点挂上去时，
LangGraph 自动沿用父图的持久化。
"""

from __future__ import annotations

from typing import Any, Dict

from langgraph.graph import END, START, StateGraph

from boardgame_booking.graph.state import State

# 子图内部节点（都在 nodes 字典里，由 make_all_nodes 提供）
COMMIT_NODES = (
    "commit_check",
    "commit_ask",
    "commit_lookup",
    "commit_summary",
    "commit_write",
)

# `route_commit` 的返回值 → 子图内的去向
COMMIT_ROUTES: Dict[str, Any] = {
    "ask": "commit_ask",
    "lookup": "commit_lookup",
    "summary": "commit_summary",
    "write": "commit_write",
    "end": END,
}


def build_commit_graph(nodes: Dict[str, Any]):
    """把提交阶段的节点接成一个可独立运行的子图。

    `nodes` 来自 `make_all_nodes(deps)` —— 子图只挑它要的那几个，
    其余节点（entry / booking / consult …）留在主图。
    """
    g = StateGraph(State)

    for name in COMMIT_NODES:
        g.add_node(name, nodes[name])

    g.add_edge(START, "commit_check")

    g.add_conditional_edges("commit_check", nodes["route_commit"], COMMIT_ROUTES)
    # 查不到人 → 再查一次（原来主图里那条 commit_lookup → commit_check 的自环）
    g.add_conditional_edges("commit_lookup", nodes["route_commit"], COMMIT_ROUTES)

    for name in ("commit_ask", "commit_summary", "commit_write"):
        g.add_edge(name, END)

    return g.compile()
