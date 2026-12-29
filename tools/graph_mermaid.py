"""把 StateGraph 的结构导出成 mermaid —— 让文档里的图不再靠手画。

手画的图已经漂过一次（README 漏了 `draft_guard`，`commit_lookup` 的回环也没画）。
这里从**编译后的图本身**取节点和边，所以只要代码变了，`--check` 就会失败。

三张图：

    docs/graph.mmd               主图（commit 是一个方块）
    docs/graph_commit.mmd        提交子图的内部（check / ask / lookup / summary / write）
                                 —— 子图藏起来的细节得有一张自己的图，否则等于把逻辑藏了
    docs/graph_consult_reason_act.mmd consult ReAct 子图的内部（call_model ↔ tools 循环，触顶后 summarize）
                                 —— 它在 consult 节点里调用，主图上同样看不见

用法：

    python tools/graph_mermaid.py            # 写三个文件，并打印节点/边数
    python tools/graph_mermaid.py --check    # 只比对；不一致退出码 1（给测试 / CI 用）

`tests/test_architecture.py::test_graph_doc_matches_code` 用的是同一个 `render()`，
所以"提交的 .mmd 落后于代码"会被测试挡住。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 从 tools/ 直接跑时，sys.path[0] 是 tools/，仓库根不在里面
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

HEADER = """%% 由 tools/graph_mermaid.py 从 graph/ 生成，不要手改。
%% 重新生成：python tools/graph_mermaid.py
"""

# LangGraph draw_mermaid() 会带 YAML front matter（curve: linear）。
# 我们的 HEADER 必须写在最前面；front matter 若夹在注释后，很多预览器会把 `---` 当成边语法报错。
_MERMAID_FRONTMATTER = re.compile(r"\A---\s*\n.*?\n---\s*\n", re.DOTALL)


def _strip_frontmatter(mermaid: str) -> str:
    return _MERMAID_FRONTMATTER.sub("", mermaid)


def _deps():
    """只建结构、不执行。

    节点是闭包，`deps` 在这一步只会被读 `llm`（`classify` 用它建 prompt chain），
    所以给一个 RunnableLambda 当桩就够 —— 不需要模型、不需要数据库。
    """
    from langchain_core.runnables import RunnableLambda

    from boardgame_booking.graph.ports import Deps

    return Deps(llm=RunnableLambda(lambda payload: payload))


def main_graph():
    from boardgame_booking.graph.graph import build_app

    return build_app(_deps()).get_graph()


def commit_graph():
    """提交子图单独画 —— 主图里它只有一个 `commit` 方块。"""
    from boardgame_booking.graph.subgraphs.commit import build_commit_graph
    from boardgame_booking.graph.nodes import make_all_nodes

    return build_commit_graph(make_all_nodes(_deps())).get_graph()


class _StubToolLlm:
    """只用于画图：`bind_tools` 原样返回自己，不调用模型。"""

    def bind_tools(self, tools):
        return self


def consult_reason_act_graph():
    """consult ReAct 子图单独画 —— 它是 consult 节点内调用的局部图，主图上看不见。"""
    from boardgame_booking.config.reason_act_consult import ReasonActBudgets
    from boardgame_booking.graph.ports import Deps
    from boardgame_booking.graph.subgraphs.consult_reason_act import build_reason_act_consult_graph

    # 只画结构，预算值不会影响节点/边；这里用固定结构桩值，不构成运行时配置默认值。
    return build_reason_act_consult_graph(
        Deps(llm=_StubToolLlm()),
        budgets=ReasonActBudgets(
            max_tool_rounds=1,
            max_model_calls=2,
            max_tool_calls_per_round=1,
            max_clarify_rounds=1,
        ),
    ).get_graph()


def targets():
    return [
        (ROOT / "docs" / "graph.mmd", main_graph),
        (ROOT / "docs" / "graph_commit.mmd", commit_graph),
        (ROOT / "docs" / "graph_consult_reason_act.mmd", consult_reason_act_graph),
    ]


def render(factory=main_graph) -> str:
    body = _strip_frontmatter(factory().draw_mermaid())
    return f"{HEADER}\n{body}"


def main() -> int:
    parser = argparse.ArgumentParser(description="导出对话图结构（mermaid）")
    parser.add_argument("--check", action="store_true", help="只比对，不写文件")
    args = parser.parse_args()

    status = 0
    for path, factory in targets():
        body = render(factory)
        rel = path.relative_to(ROOT)

        if args.check:
            current = path.read_text(encoding="utf-8") if path.exists() else ""
            if current.strip() != body.strip():
                print(f"✗ {rel} 与代码不一致 —— 跑一次 python tools/graph_mermaid.py")
                status = 1
            else:
                print(f"✓ {rel} 与代码一致")
            continue

        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        graph = factory()
        print(f"✓ 写入 {rel}：{len(graph.nodes)} 个节点 · {len(graph.edges)} 条边")

    return status


if __name__ == "__main__":
    sys.exit(main())
