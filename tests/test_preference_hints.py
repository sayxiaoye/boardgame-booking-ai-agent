"""偏好追问建议的纯规则 / 纯文案单测（不碰 DB、不调模型）。"""

from __future__ import annotations

from boardgame_booking.config.host_types import host_type_label
from boardgame_booking.domain.booking.message_builder import MessageBuilder
from boardgame_booking.domain.booking.preference_hints import (
    apply_duration_preference_rule,
    build_question_overrides,
    duration_question,
    game_hint,
    host_type_hint,
    preferred_duration,
    preferred_host_from_candidates,
    preferred_host_id,
    resolve_duration_choice,
    time_hint,
)


def test_empty_prefs_produce_no_hints_and_no_mutations():
    base = MessageBuilder().missing_info_prompts
    assert build_question_overrides({}, ["game", "host_type", "start_time"], {}, base) == {}
    assert preferred_host_id({}) is None
    assert preferred_duration({}) is None

    draft = {"game": "卡卡颂", "duration": "45分钟", "duration_defaulted": True}
    before = dict(draft)
    apply_duration_preference_rule(draft, {}, 45)
    assert draft == before  # 无偏好时一个键都不加、不改


def test_host_type_hint_checks_allowed_and_known_code():
    label = host_type_label("pro_host")
    hint = host_type_hint({"host_type": "pro_host"}, None)
    assert "上次你选的是" in hint and label in hint

    assert host_type_hint({"host_type": "pro_host"}, ["pro_host", "staff_guide"]) != ""
    assert host_type_hint({"host_type": "pro_host"}, ["staff_guide"]) == ""
    assert host_type_hint({"host_type": "not_a_type"}, None) == ""
    assert host_type_hint({}, None) == ""


def test_game_hint_only_when_still_in_catalog():
    assert game_hint({"game": "卡卡颂"}, ["卡卡颂", "阿瓦隆"]) == "（上次约的是《卡卡颂》，回复游戏名即可）"
    assert game_hint({"game": "已下架游戏"}, ["卡卡颂", "阿瓦隆"]) == ""
    assert game_hint({"game": "卡卡颂"}, None) != ""
    assert game_hint({}, ["卡卡颂"]) == ""


def test_time_hint_only_valid_periods():
    assert time_hint({"time": "下午"}) == "（你通常下午来，要看看下午的时段吗？）"
    assert time_hint({"time": "傍晚"}) == ""
    assert time_hint({}) == ""


def test_duration_question_only_when_different_and_valid():
    q = duration_question({"duration": "90"}, {"game": "卡卡颂"}, 45)
    assert "90" in q and "45" in q and "《卡卡颂》" in q and "按建议" in q
    assert duration_question({"duration": "45"}, {"game": "卡卡颂"}, 45) == ""
    assert duration_question({"duration": "abc"}, {"game": "卡卡颂"}, 45) == ""
    assert duration_question({"duration": "0"}, {"game": "卡卡颂"}, 45) == ""
    assert duration_question({"duration": "999"}, {"game": "卡卡颂"}, 45) == ""
    assert duration_question({"duration": "90"}, {"game": "卡卡颂"}, None) == ""


def test_duration_rule_turns_catalog_default_into_pending_question():
    draft = {"game": "卡卡颂", "duration": "45分钟", "duration_defaulted": True}
    apply_duration_preference_rule(draft, {"duration": "90"}, 45)
    assert "duration" not in draft
    assert draft["duration_defaulted"] is False
    assert draft["duration_pref_pending"] is True

    # 显式给了时长 → 不动，清标记
    draft2 = {"game": "卡卡颂", "duration": "60分钟", "duration_pref_pending": True}
    apply_duration_preference_rule(draft2, {"duration": "90"}, 45, explicit_duration=True)
    assert draft2["duration"] == "60分钟"
    assert "duration_pref_pending" not in draft2

    # 偏好与目录相同 → 不追问，并补回目录默认（切游戏后重算的情形）
    draft3 = {"game": "卡卡颂", "duration_pref_pending": True, "duration_defaulted": False}
    apply_duration_preference_rule(draft3, {"duration": "45"}, 45)
    assert draft3["duration"] == "45分钟"
    assert draft3["duration_defaulted"] is True
    assert "duration_pref_pending" not in draft3


def test_resolve_duration_choice_word_list():
    assert resolve_duration_choice("按建议", 90, 45) == 45
    assert resolve_duration_choice("默认", 90, 45) == 45
    assert resolve_duration_choice("建议时长", 90, 45) == 45
    assert resolve_duration_choice("按上次", 90, 45) == 90
    assert resolve_duration_choice("老样子", 90, 45) == 90
    assert resolve_duration_choice("60分钟", 90, 45) is None
    assert resolve_duration_choice("按上次", None, 45) is None
    assert resolve_duration_choice("按建议", 90, None) is None
    assert resolve_duration_choice("", 90, 45) is None


def test_host_preference_parsing_and_candidate_lookup():
    assert preferred_host_id({"host": "3"}) == 3
    assert preferred_host_id({"host": "abc"}) is None
    assert preferred_host_id({"host": "-1"}) is None
    assert preferred_host_id({"host": "None"}) is None

    candidates = [{"id": 1, "name": "甲"}, {"id": 3, "name": "丙"}]
    picked = preferred_host_from_candidates({"host": "3"}, candidates)
    assert picked is not None and picked["name"] == "丙"
    assert preferred_host_from_candidates({"host": "9"}, candidates) is None
    assert preferred_host_from_candidates({"host": "bad"}, candidates) is None


def test_build_question_overrides_appends_hints_and_duration_question():
    base = MessageBuilder().missing_info_prompts
    prefs = {"host_type": "pro_host", "game": "卡卡颂", "time": "下午", "duration": "90"}
    draft = {"game": "卡卡颂", "duration_pref_pending": True}
    overrides = build_question_overrides(
        prefs,
        ["game", "start_time", "host_type", "duration"],
        draft,
        base,
        catalog_names=["卡卡颂", "阿瓦隆"],
        allowed_host_types=["pro_host"],
        catalog_default_minutes=45,
    )
    assert overrides["host_type"].startswith(base["host_type"])
    assert "上次你选的是" in overrides["host_type"]
    assert overrides["game"].startswith(base["game"]) and "《卡卡颂》" in overrides["game"]
    assert overrides["start_time"].startswith(base["start_time"])
    assert "你通常下午来" in overrides["start_time"]
    assert "时长按上次的 90 分钟" in overrides["duration"]
