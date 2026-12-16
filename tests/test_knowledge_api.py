"""`api/knowledge.py` 的形状守卫。

历史 bug（2026/12/09 发现）：`add_knowledge` 里写着

    knowledge_service = await app.get_knowledge_service()

而这个函数**从未存在**，`app` 这个名字在该模块里也没导入 → 运行时 `NameError`
→ 被 `except Exception` 吞成 `HTTPException(500)`。于是"新增知识"永远 500，
而 `PUT` / `DELETE` 因为自己 `KnowledgeService()` 反而一直是好的 —— 这个 bug
在真机里从没被走到过，只在读代码时才看得见。

所以这里钉两件事：
1. 不许再出现"裸 `app.xxx`"这种引用了模块里不存在对象的写法；
2. 建实例的地方只允许一处（那天坏掉的那行，就是因为"每处各写一套，漏了一处"）。
"""

from __future__ import annotations

import ast
from pathlib import Path

from boardgame_booking.config.paths import PACKAGE_DIR

MODULE = PACKAGE_DIR / "api" / "knowledge.py"


def test_module_never_touches_an_undefined_app_object():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    offenders = [
        f"app.{node.attr}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "app"
    ]
    assert offenders == [], f"引用了未定义的 app 对象：{offenders}"


def test_only_one_place_builds_the_service():
    source = MODULE.read_text(encoding="utf-8")

    assert "app.get_knowledge_service" not in source
    assert source.count("= KnowledgeService()") == 1, (
        "建实例的地方应该只有 _knowledge_service() 一处（且优先复用 app.state）；"
        "多出来的每一处都可能漏掉 initialize / 缓存失效"
    )
    # 六个接口都从同一个入口取，并且把 request 传进去（复用进程级实例）
    assert source.count("await _knowledge_service(request)") >= 6


def test_knowledge_item_matches_the_dashboard_form():
    """请求体必须长得像管理页实际发出的东西。

    页面发 `{content, category, keywords}`；接口曾经要求 `{question, answer}`，
    两边对不上 → FastAPI 直接 422，连函数体都没进。这条钉住"契约只有一份"。
    """
    from boardgame_booking.api.knowledge import KnowledgeItem

    fields = set(KnowledgeItem.model_fields)
    assert {"content", "category", "keywords"} <= fields
    assert not ({"question", "answer"} & fields), "页面从不发 question/answer"


def test_dashboard_posts_exactly_these_keys():
    """页面这一侧也要钉住，否则改一边就又会 422。"""
    html = (MODULE.parents[1] / "web" / "templates" / "knowledge_management.html").read_text(
        encoding="utf-8"
    )

    assert html.count("content: content") >= 2, "新增与编辑两个表单都要发 content"
    assert html.count("keywords: keywords") >= 2
    assert "question" not in html
