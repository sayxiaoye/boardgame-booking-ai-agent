"""游戏名解析：从用户的一句话里认出目录中的游戏。

背景：`resolve_game` 原来只做"整串包含"，只有句子**原样**出现完整名字才认得出。
于是"有血染吗""我想玩血染""能约血染吗"全都回"没有这款游戏"，
明明 `games` 表里就有血染钟楼 —— 用户自然会觉得"游戏找不到"。
"""

from __future__ import annotations

import pytest

from boardgame_booking.services.game_catalog_service import GameCatalogService


@pytest.fixture(scope="module")
def catalog():
    return GameCatalogService()


@pytest.mark.parametrize(
    "text,expected",
    [
        # 原样/包含（旧行为，不能退化）
        ("血染钟楼", "血染钟楼"),
        ("那个血染钟楼", "血染钟楼"),
        ("血染", "血染钟楼"),
        # 简称 + 动词 / 语气词 —— 旧实现全部返回 None
        ("有血染吗", "血染钟楼"),
        ("我想玩血染", "血染钟楼"),
        ("血染可以吗", "血染钟楼"),
        ("能约血染吗", "血染钟楼"),
        ("你们有没有那个血染", "血染钟楼"),
        # 完整名字夹在句子中间
        ("血染钟楼还开着吗", "血染钟楼"),
        ("血染钟楼能坐几个人", "血染钟楼"),
        ("阿瓦隆怎么玩", "阿瓦隆"),
        ("恐龙小镇好玩吗", "恐龙小镇"),
    ],
)
def test_finds_the_game_inside_a_sentence(catalog, text, expected):
    game = catalog.resolve_game(text)
    assert game is not None, f"{text} 没认出游戏"
    assert game["name"] == expected


@pytest.mark.parametrize(
    "text",
    [
        "有什么游戏",
        "推荐一下",
        "今天有什么活动",
        "游戏都多少钱",
        "你们几点开门",
        "嗯……那个",
    ],
)
def test_does_not_invent_a_game(catalog, text):
    """没有提游戏就不许瞎认 —— 宁可认不出，也不要乱答。"""
    assert catalog.resolve_game(text) is None


def test_first_mentioned_game_wins(catalog):
    """一句话提到两款：认先说出来的那款。"""
    assert catalog.resolve_game("我想玩血染钟楼和卡卡颂")["name"] == "血染钟楼"
    assert catalog.resolve_game("卡卡颂和血染钟楼")["name"] == "卡卡颂"

def test_lists_every_game_mentioned(catalog):
    """一句话问两款，两款都要被找出来 —— 只取一款就会漏答另一款。"""
    assert [g["name"] for g in catalog.find_games("有血染、阿瓦隆吗")] == ["血染钟楼", "阿瓦隆"]


def test_find_games_keeps_the_order_they_were_said(catalog):
    assert [g["name"] for g in catalog.find_games("阿瓦隆和血染哪个难")] == ["阿瓦隆", "血染钟楼"]


def test_find_games_returns_nothing_when_no_game_mentioned(catalog):
    assert catalog.find_games("今天几点开门") == []


def test_negated_mentions_are_excluded(catalog):
    """「不要血染」不是在选血染；「除了血染」也不是。

    只看紧挨着的前 3 个字 —— 「没有血染吗」是在问有没有它，不能当否定。
    """
    assert catalog.resolve_game("不要血染") is None
    assert catalog.resolve_game("别给我血染") is None
    assert catalog.find_games("除了血染还有啥") == []
    assert [g["name"] for g in catalog.find_games("不要血染，那卡卡颂呢")] == ["卡卡颂"]
    assert catalog.resolve_game("没有血染吗")["name"] == "血染钟楼"


def test_two_games_are_both_found_in_order(catalog):
    assert [g["name"] for g in catalog.find_games("有阿瓦隆和血染吗")] == ["阿瓦隆", "血染钟楼"]
    assert [g["name"] for g in catalog.find_games("血染钟楼有阿瓦隆吗")] == ["血染钟楼", "阿瓦隆"]
