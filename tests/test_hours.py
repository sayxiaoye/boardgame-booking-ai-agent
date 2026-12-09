"""营业时间从知识库读，不写死在代码里。

门店换季、节假日调整只需要在管理页改一条知识；如果写死在 `schedule.py`，
就得改代码 + 重启，而且"改哪个文件"对店里的人是不存在的信息。
"""

from __future__ import annotations

import pytest

from domain.factual import hours


@pytest.fixture(autouse=True)
def _fresh_cache():
    hours.invalidate()
    yield
    hours.invalidate()


@pytest.mark.parametrize(
    "text,expected",
    [
        ("桌游店每天 12:00 到 22:00 营业，全年无休。", (12, 22)),
        ("营业时间 12:00–22:00", (12, 22)),
        ("9:30至21:00", (9, 21)),
        ("早上 10:00 ~ 22:30", (10, 22)),
        ("下午两点到十点", None),        # 中文数字不猜，走默认 + warning
        ("营业时间待定", None),
        ("22:00 到 12:00", None),        # 反了也不认
    ],
)
def test_parse_known_shapes(text, expected):
    assert hours._parse(text) == expected


def test_reads_from_the_knowledge_base():
    """开发库里的那条「营业时间」就是 12:00–22:00 —— 读的是它，不是常量。"""
    assert hours.opening_hours() == (12, 22)
    assert hours.label() == "12:00–22:00"


def test_label_follows_the_cache():
    hours._cache = (9, 21)
    assert hours.label() == "09:00–21:00"


def test_schedule_stops_hardcoding_the_hours(monkeypatch):
    """把营业时间改成 9–21，11:00 就该算"不在营业时间"。"""
    from datetime import datetime

    from domain.factual.schedule import outside_business_hours

    eleven = datetime(2026, 11, 24, 11, 0)
    assert outside_business_hours(eleven) is True      # 12 点才开门

    monkeypatch.setattr(hours, "_cache", (9, 21))
    assert outside_business_hours(eleven) is False     # 改成 9 点开门后，11 点在营业内


def test_knowledge_writes_invalidate_hours():
    """谁写知识，谁负责清营业时间缓存。

    缓存失效**不能**从 `KnowledgeService` 里反向触发（那会变成 `services → domain`），
    所以它落在写操作的 API 层。这条守卫防的是"新加了一个写接口，忘了清缓存" ——
    那种情况下用户改完营业时间，前台还会按旧时间算半小时。
    """
    import ast
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "api" / "knowledge.py").read_text(encoding="utf-8")
    writers = {"add_document", "update_document", "delete_document"}

    checked, missing = 0, []
    for fn in ast.walk(ast.parse(source)):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        called = {getattr(c.func, "attr", None) for c in ast.walk(fn) if isinstance(c, ast.Call)}
        if not (called & writers):
            continue
        checked += 1
        clears = any(
            isinstance(c, ast.Call) and getattr(c.func, "attr", "") == "invalidate"
            for c in ast.walk(fn)
        )
        if not clears:
            missing.append(fn.name)

    assert checked >= 3, f"只找到 {checked} 个写接口 —— 守卫本身失效了（接口改名了？）"
    assert not missing, f"这些写接口忘了清营业时间缓存：{missing}"
