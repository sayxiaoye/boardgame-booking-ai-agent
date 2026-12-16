"""FactualResponder 的档案 / 目录 / 档期表述。

从旧的 `test_factual_replies.py` 里救出来的纯领域断言 ——
那套用例其余的都是在测已删除的旧路由链，这里只保留不依赖编排层的部分。
"""

from __future__ import annotations

import asyncio
from datetime import datetime

from boardgame_booking.domain.factual.responder import FactualResponder
from boardgame_booking.services.game_catalog_service import GameCatalogService

GAME = {
    "name": "血染钟楼",
    "min_players": 5,
    "max_players": 12,
    "duration_min": 90,
    "needs_host": True,
    "allowed_host_types": ["pro_host"],
}
HOSTS = [
    {"id": 1, "name": "陈屿", "gender": "男", "host_types": ["pro_host"], "specialty": "社交推理控场"},
    {"id": 2, "name": "林可", "gender": "女", "host_types": ["staff_guide"], "specialty": "轻策略"},
]


class Catalog:
    def resolve_game(self, text):
        service = GameCatalogService.__new__(GameCatalogService)
        service.list_games = lambda: [GAME]
        return GameCatalogService.resolve_game(service, text)

    def find_games(self, text):
        service = GameCatalogService.__new__(GameCatalogService)
        service.list_games = lambda: [GAME]
        return GameCatalogService.find_games(service, text)


def _responder():
    return FactualResponder(hosts=HOSTS, catalog=Catalog())


def _run(responder, text, draft=None) -> str:
    answer = asyncio.run(responder.reply(text, draft))
    return answer.text if answer else ""


def test_unknown_host_and_overlapping_slot_are_stated():
    responder = FactualResponder(
        hosts=HOSTS,
        schedules_of=lambda host_id, moment: [
            {
                "start": datetime(2026, 11, 24, 12, 30),
                "end": datetime(2026, 11, 24, 14, 0),
                "status": "busy",
            }
        ],
        parse_time=lambda text, now: (
            datetime(2026, 11, 24, 10, 0) if "10" in text else datetime(2026, 11, 24, 13, 0)
        ),
    )

    unknown = _run(responder, "王五明天13点有空吗")
    assert "抱歉" in unknown
    assert "没有找到这位主持人" in unknown

    busy = _run(responder, "陈屿明天13点有空吗")
    assert "没空" in busy
    assert "抱歉" not in busy
    assert "12:30–14:00" in busy

    closed = _run(responder, "陈屿明天10点有空吗")
    assert "12:00–22:00" in closed
    assert "没有空" in closed
    assert "抱歉" not in closed


def test_profile_list_and_game_fields_use_records():
    responder = _responder()

    specialty = _run(responder, "陈屿擅长什么")
    assert "社交推理控场" in specialty

    general = _run(responder, "陈屿什么样")
    assert "男" in general
    assert "专业主持人" in general
    assert "社交推理控场" in general

    listing = _run(responder, "店里有哪些主持人")
    assert "2位主持人" in listing
    assert "陈屿（专业主持人）" in listing
    assert "林可（店员带玩）" in listing

    game = _run(responder, "血染钟楼几个人，要不要主持")
    assert "5–12" in game
    assert "90" in game
    assert "需要主持" in game
    assert "专业主持人" in game

    missing = _run(responder, "麻将几个人")
    assert "抱歉" in missing
    assert "目录里没有这款游戏，我不能确定人数或时长" in missing
    assert "5–12" not in missing


# ---------------------------------------------------------------- P6
def test_clock_hint_detection():
    from boardgame_booking.domain.common.text_rules import has_clock_hint

    assert has_clock_hint("下午3点") is True
    assert has_clock_hint("15:00") is True
    assert has_clock_hint("下午三点") is True
    assert has_clock_hint("3时") is True

    assert has_clock_hint("今天") is False
    assert has_clock_hint("明天下午") is False
    assert has_clock_hint("周六") is False
    assert has_clock_hint("3小时") is False   # 时长不是时刻


def test_parse_moment_skips_model_when_no_clock():
    """只有日期没有钟点时，不该调用模型，也不该编出 00:00。"""
    from boardgame_booking.domain.factual.moment import parse_moment

    class Boom:
        def invoke(self, *args, **kwargs):
            raise AssertionError("没有钟点线索时不该调用模型")

    assert parse_moment("今天主持人都谁有空", Boom()) is None
    assert parse_moment("明天", Boom()) is None


def test_parse_moment_accepts_real_clock():
    from boardgame_booking.domain.factual.moment import parse_moment
    from tests.scripted_chat import ScriptedChatModel

    llm = ScriptedChatModel(replies=["2026-11-30 17:00"])
    moment = parse_moment("下午5点", llm)
    assert moment is not None
    assert moment.hour == 17


# ------------------------------------------------------------------ 新增
def test_exists_question_hits_the_game_catalog():
    """「有血染吗」问的是游戏，不该当成主持人问题、也不该回"暂时无法查询"。"""
    from boardgame_booking.domain.factual.intent import classify_utterance

    catalog = GameCatalogService()
    hosts = ["周宁", "陈屿"]

    for text in ("有血染吗", "有没有血染", "血染还能玩吗", "晴日岛有吗"):
        got = classify_utterance(text, hosts, catalog.resolve_game)
        assert got["kind"] == "game_exists", (text, got)

    # 不带游戏名的"有没有"不能误判成游戏
    for text in ("有停车位吗", "有包间吗", "你们有WiFi吗"):
        got = classify_utterance(text, hosts, catalog.resolve_game)
        assert got["kind"] == "none", (text, got)


def test_exists_answer_says_yes_then_the_facts():
    responder = FactualResponder()
    responder._hosts = []          # 不查主持人表
    responder._catalog = GameCatalogService()

    reply = asyncio.run(responder.reply("有血染吗")).text
    assert reply.startswith("[REPLY][咨询助手]有，")
    assert "血染钟楼" in reply
    assert "5–12 人" in reply
    assert "专业主持人" in reply


def test_elliptical_existence_question_still_counts():
    """动词只留在第一段时，「阿瓦隆吗」这种省略式也要认。"""
    from boardgame_booking.domain.factual.intent import classify_utterance

    catalog = GameCatalogService()
    for text in ("阿瓦隆吗", "血染吗", "有血染"):
        got = classify_utterance(text, [], catalog.resolve_game)
        assert got["kind"] == "game_exists", (text, got)


def test_time_reading_requires_injection():
    """没注入 parse_time 就直接报错 —— 别再悄悄 new 一个模型客户端。

    以前 `_read_time` 的 fallback 会 `create_chat_model()`，每条时间问答多 ~28ms，
    而且这种"两条路"的写法根本不会被测试发现（它只会变慢，不会出错）。
    """
    import pytest

    responder = _responder()          # 故意不传 parse_time
    with pytest.raises(RuntimeError):
        _run(responder, "陈屿明天13点有空吗")
