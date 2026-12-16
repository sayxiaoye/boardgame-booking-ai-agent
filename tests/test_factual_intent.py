"""事实问题的说法识别和时间追问。"""

import json
from datetime import datetime
from pathlib import Path

import pytest

from boardgame_booking.domain.factual.intent import RULES, Context, classify_utterance, first_rule, match
from boardgame_booking.domain.factual.responder import ASK_TIME, FactualResponder
from boardgame_booking.domain.factual.moment import build_time_prompt
from boardgame_booking.services.game_catalog_service import GameCatalogService
from boardgame_booking.config.paths import PACKAGE_DIR


HOSTS = ["陈屿", "林可"]
GAME = {
    "name": "血染钟楼",
    "min_players": 5,
    "max_players": 12,
    "duration_min": 90,
    "needs_host": True,
    "allowed_host_types": ["pro_host"],
}


def _resolve(text):
    service = GameCatalogService.__new__(GameCatalogService)
    service.list_games = lambda: [GAME]
    return GameCatalogService.resolve_game(service, text)


def test_booking_phrase_is_not_an_availability_question():
    decision = classify_utterance("帮我预约陈屿明天 13:00 的血染钟楼", HOSTS, _resolve)
    assert decision["kind"] == "booking"


def test_address_rules_and_price_are_not_factual_questions():
    for text in ("门店地址", "血染钟楼怎么玩", "收费"):
        assert classify_utterance(text, HOSTS, _resolve)["kind"] == "none"


def test_zero_or_several_host_names_ask_which_host():
    assert classify_utterance("明天13点有空吗", HOSTS, _resolve)["kind"] == "ask_host"
    assert classify_utterance("陈屿和林可明天13点有空吗", HOSTS, _resolve)["kind"] == "ask_host"


def test_unknown_game_does_not_enter_catalog_fields():
    decision = classify_utterance("麻将几个人", HOSTS, _resolve)
    assert decision["kind"] == "game_missing"


def test_time_prompt_includes_beijing_now_and_skips_booking_parser():
    prompt = build_time_prompt("陈屿明天13点有空吗", datetime(2026, 11, 23, 22, 0))
    assert "2026-11-23 22:00" in prompt
    source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (
            PACKAGE_DIR / "domain" / "factual" / "moment.py",
            PACKAGE_DIR / "domain" / "factual" / "responder.py",
            PACKAGE_DIR / "domain" / "factual" / "intent.py",
        )
    )
    assert "parse_stream" not in source


def test_missing_time_asks_only_for_time_without_knowledge_text():
    calls = []

    def parse_time(text, now):
        calls.append(text)
        return None

    responder = FactualResponder(
        hosts=[{"id": 1, "name": "陈屿", "gender": "男", "host_types": ["pro_host"], "specialty": "推理"}],
        parse_time=parse_time,
    )

    async def run():
        return await responder.reply("陈屿有没有空", None)

    import asyncio

    reply = asyncio.run(run())
    assert reply.text == ASK_TIME
    assert reply.ask == "start_time"      # 自报缺的是时间槽，上层不必再读中文
    assert calls == []
    assert "知识库" not in reply.text


# --------------------------------------------------------------------------- 规则表快照
DATA = Path(__file__).resolve().parent / "fixtures"
CORPUS = json.loads((DATA / "factual_corpus.json").read_text(encoding="utf-8"))
GOLDEN = json.loads((DATA / "factual_intent_golden.json").read_text(encoding="utf-8"))

GAMES = [
    {"name": "血染钟楼", "min_players": 5, "max_players": 12, "duration_min": 90,
     "needs_host": True, "allowed_host_types": ["pro_host"]},
    {"name": "卡卡颂", "min_players": 2, "max_players": 5, "duration_min": 45,
     "needs_host": False, "allowed_host_types": ["self_play", "staff_guide"]},
    {"name": "晴日岛", "min_players": 2, "max_players": 4, "duration_min": 60,
     "needs_host": False, "allowed_host_types": ["self_play", "staff_guide", "pro_host"]},
    {"name": "阿瓦隆", "min_players": 5, "max_players": 10, "duration_min": 45,
     "needs_host": True, "allowed_host_types": ["pro_host", "staff_guide"]},
    {"name": "璀璨宝石", "min_players": 2, "max_players": 4, "duration_min": 30,
     "needs_host": False, "allowed_host_types": ["self_play", "staff_guide"]},
    {"name": "恐龙小镇", "min_players": 2, "max_players": 5, "duration_min": 40,
     "needs_host": True, "allowed_host_types": ["kids_host"]},
]


def _resolve_catalog(text):
    service = GameCatalogService.__new__(GameCatalogService)
    service.list_games = lambda: GAMES
    return GameCatalogService.resolve_game(service, text)


@pytest.fixture(scope="module")
def ctx() -> Context:
    return Context(host_names=CORPUS["hosts"], resolve_game=_resolve_catalog)


@pytest.mark.parametrize("sentence", CORPUS["sentences"])
def test_behaviour_matches_the_snapshot(ctx, sentence):
    """改规则不许顺手改行为：这一句的结果必须和快照一模一样。"""
    assert match(sentence, ctx) == GOLDEN[sentence], sentence


def test_every_rule_row_is_exercised(ctx):
    """表里每一行都要有语料命中，否则等于没测。"""
    fired = {first_rule(sentence, ctx) for sentence in CORPUS["sentences"]}
    never = [name for name, _ in RULES if name not in fired]
    assert not never, f"这些规则没有任何语料命中：{never}"


def test_unknown_input_falls_through_to_none(ctx):
    assert first_rule("……", ctx) is None
    assert match("……", ctx) == {"kind": "none"}


def test_existence_asks_about_the_game_after_you(ctx):
    """「血染钟楼有阿瓦隆吗」问的是阿瓦隆，不是前半句提到的血染。"""
    decision = classify_utterance("血染钟楼有阿瓦隆吗", ctx.host_names, ctx.resolve_game)
    assert decision["kind"] == "game_exists"
    assert decision["game"]["name"] == "阿瓦隆"


def test_existence_with_two_games_keeps_them_all(ctx):
    from boardgame_booking.domain.factual.intent import existence_focus

    decision = classify_utterance("有阿瓦隆和血染吗", ctx.host_names, ctx.resolve_game)
    assert decision["kind"] == "game_exists"
    assert existence_focus("有阿瓦隆和血染吗") == "阿瓦隆和血染"


def test_negated_game_is_not_an_existence_question(ctx):
    """「不要血染」不是问有没有它 —— 不能回「有，《血染钟楼》」。"""
    decision = classify_utterance("不要血染", ctx.host_names, ctx.resolve_game)
    assert decision.get("kind") != "game_exists"
