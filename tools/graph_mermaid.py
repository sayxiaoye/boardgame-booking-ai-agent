"""把 StateGraph 的结构导出成 mermaid —— 让文档里的图不再靠手画。

手画的图已经漂过一次（README 漏了 `draft_guard`，`commit_lookup` 的回环也没画）。
这里从**编译后的图本身**取节点和边，所以只要代码变了，`--check` 就会失败。

用法：

    python tools/graph_mermaid.py            # 写入 docs/graph.mmd，并打印节点/边数
    python tools/graph_mermaid.py --check    # 只比对；不一致退出码 1（给测试 / CI 用）

`tests/test_architecture.py::test_graph_doc_matches_code` 用的是同一个 `render()`，
所以"提交的 .mmd 落后于代码"会被测试挡住。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "docs" / "graph.mmd"

# 从 tools/ 直接跑时，sys.path[0] 是 tools/，仓库根不在里面
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

HEADER = """%% 由 tools/graph_mermaid.py 从 agent_graph/graph.py 生成，不要手改。
%% 重新生成：python tools/graph_mermaid.py
"""


def _build():
    """只建结构、不执行。

    节点是闭包，`deps` 在这一步只会被读 `llm`（`classify` 用它建 prompt chain），
    所以给一个 RunnableLambda 当桩就够 —— 不需要模型、不需要数据库。
    """
    from langchain_core.runnables import RunnableLambda

    from agent_graph.graph import build_app
    from agent_graph.ports import Deps

    stub = Deps(llm=RunnableLambda(lambda payload: payload))
    return build_app(stub).get_graph()


def render() -> str:
    return f"{HEADER}\n{_build().draw_mermaid()}\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="只比对，不写文件")
    args = parser.parse_args()

    body = render()
    rel = TARGET.relative_to(ROOT)

    if args.check:
        current = TARGET.read_text(encoding="utf-8") if TARGET.exists() else ""
        if current.strip() != body.strip():
            print(f"✗ {TARGET.relative_to(ROOT)} 与代码不一致 —— 跑一次 python tools/graph_mermaid.py")
            return 1
        print(f"✓ {TARGET.relative_to(ROOT)} 与代码一致")
        return 0

    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(body, encoding="utf-8")

    graph = _build()
    print(f"✓ 写入 {rel}：{len(graph.nodes)} 个节点 · {len(graph.edges)} 条边")
    return 0


if __name__ == "__main__":
    sys.exit(main())
