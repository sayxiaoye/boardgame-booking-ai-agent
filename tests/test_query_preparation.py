"""查询准备单测：通过 fake deps 验证模型 hint 清洗 + query 拼装。"""

from __future__ import annotations

from types import SimpleNamespace

from boardgame_booking.graph.query import build_query, prepare_consult_query


def _deps(*, hosts=(), resolve_game=None, find_games=None):
    factual = None
    if hosts is not None:
        factual = SimpleNamespace(
            list_hosts=lambda: [{"name": name} for name in hosts]
        )
    catalog = None
    if resolve_game is not None or find_games is not None:
        catalog = SimpleNamespace(
            resolve_game=resolve_game or (lambda text: None),
            find_games=find_games or (lambda text: []),
        )
    return SimpleNamespace(factual=factual, catalog=catalog)


def test_prepare_consult_query_drops_unknown_host_but_keeps_original():
    deps = _deps(hosts=["陈屿"])
    query = prepare_consult_query(
        deps,
        "陈屿明天有空吗",
        {},
        {"question_host": "周宁"},
    )

    assert query == "陈屿明天有空吗"
    assert "周宁" not in query


def test_prepare_consult_query_keeps_known_host_and_slots_fallback():
    deps = _deps(hosts=["陈屿"])
    query = prepare_consult_query(
        deps,
        "明天谁有空",
        {},
        {
            "question_host": "",
            "slots": {"host_name": "陈屿", "start_time": "明天15:00"},
        },
    )

    assert query == "明天谁有空 明天15:00 陈屿"


def test_prepare_consult_query_accepts_game_shorthand_via_resolver():
    calls = []

    def resolve_game(text):
        calls.append(text)
        if "血染" in text:
            return {"name": "血染钟楼"}
        return None

    deps = _deps(resolve_game=resolve_game)
    query = prepare_consult_query(
        deps,
        "血染几个人",
        {},
        {"question_game": "血染"},
    )

    assert query == "血染几个人"
    assert calls == ["血染"]


def test_prepare_consult_query_drops_unknown_game_hint():
    deps = _deps(resolve_game=lambda text: None)
    query = prepare_consult_query(
        deps,
        "谁有空",
        {},
        {"question_game": "不存在的游戏"},
    )

    assert query == "谁有空"
    assert "不存在的游戏" not in query


def test_prepare_consult_query_without_ports_drops_model_hints():
    deps = SimpleNamespace(factual=None, catalog=None)
    query = prepare_consult_query(
        deps,
        "谁有空",
        {},
        {"question_host": "陈屿", "question_game": "血染钟楼"},
    )

    assert query == "谁有空"


def test_prepare_consult_query_strips_old_draft_game_when_original_names_game():
    deps = _deps(
        resolve_game=lambda text: {"name": "阿瓦隆"} if "阿瓦隆" in text else None,
        find_games=lambda text: [{"name": "阿瓦隆"}] if "阿瓦隆" in text else [],
    )
    query = prepare_consult_query(
        deps,
        "阿瓦隆几个人",
        {"game": "血染钟楼", "player_count": 6},
        {"question_game": "阿瓦隆"},
    )

    assert query == "阿瓦隆几个人 6人"
    assert "血染钟楼" not in query


def test_prepare_consult_query_keeps_draft_context_when_no_game_named():
    deps = _deps()
    query = prepare_consult_query(
        deps,
        "几个人",
        {"game": "血染钟楼", "player_count": 6},
        {},
    )

    assert query == "几个人 6人 血染钟楼"


def test_build_query_is_pure_string_assembly():
    draft = {"start_time": "明天15:00", "player_count": 6, "game": "血染钟楼"}
    item = {"question_time": "明天15:00", "question_host": "陈屿", "question_game": "血染钟楼"}

    assert build_query("谁有空", draft, item) == "谁有空 明天15:00 陈屿 6人 血染钟楼"
    assert build_query("", {}, {}) == ""
