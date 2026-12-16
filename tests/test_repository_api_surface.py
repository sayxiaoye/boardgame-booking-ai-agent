"""仓储接口面的守卫：**有声明就必须有调用方**。

来由（待办 2026/12/11_23:46:25）：`interfaces.py` 里攒了 4 个零调用方法
（`update_host`、`delete_host`、`get_game_by_name`、`delete_schedule`），
它们有声明、有实现、没人用 —— 既不会被验证，也让"这个系统能做什么"变模糊。
删掉之后在这里立个规矩：**新加写接口必须同时有调用点和测试**，
没有消费方的方法再加回来，这条测试会立刻红。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
from boardgame_booking.config.paths import PACKAGE_DIR
INTERFACES = PACKAGE_DIR / "db" / "base" / "interfaces.py"

# 生产代码目录；`tests/` 不算消费方 —— 只在测试里被调的方法同样是没人用
PACKAGE_DIRS = ("db", "api", "services", "domain", "graph", "web", "bootstrap")
PRODUCTION_DIRS = tuple(PACKAGE_DIR / d for d in PACKAGE_DIRS) + (ROOT / "tools",)
SKIP_PARTS = {"__pycache__", ".venv", "data", "node_modules"}


def _interface_methods() -> list[str]:
    tree = ast.parse(INTERFACES.read_text(encoding="utf-8"))
    return [
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name != "__init__"
    ]


def _call_sites(method: str) -> list[str]:
    """返回真正"调用"它的地方（排除 def 声明本身）。"""
    pattern = re.compile(rf"\b{re.escape(method)}\s*\(")
    defined = re.compile(rf"^\s*(async\s+)?def\s+{re.escape(method)}\s*\(")
    hits: list[str] = []
    for base in PRODUCTION_DIRS:
        for path in base.rglob("*.py"):
            if SKIP_PARTS & set(path.parts):
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if not pattern.search(line):
                    continue
                if defined.match(line):
                    continue
                if line.lstrip().startswith("#"):
                    continue
                hits.append(f"{path.relative_to(ROOT)}:{number}")
    return hits


def test_every_repository_method_has_a_caller():
    dead = {name: _call_sites(name) for name in _interface_methods() if not _call_sites(name)}
    assert dead == {}, (
        "这些接口方法没有任何生产代码调用它们 —— 要么接上调用点，要么删掉：\n"
        + "\n".join(f"  {name}" for name in dead)
    )


def test_the_four_dead_methods_stay_deleted():
    """删掉的那 4 个不该被顺手加回来（加回来请同时给调用点和测试）。"""
    source = INTERFACES.read_text(encoding="utf-8")
    for name in ("update_host", "delete_host", "get_game_by_name", "delete_schedule"):
        assert f"def {name}(" not in source, f"{name} 又回来了 —— 它的调用方是谁？"
