"""偏好记忆接回对话（图级）：偏好只进追问建议，用户确认后才入槽。"""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace

from boardgame_booking.config.host_types import host_type_label
from boardgame_booking.domain.booking.booking_processor import BookingProcessor
from boardgame_booking.domain.booking.message_builder import MessageBuilder
from boardgame_booking.graph import Deps, build_app, conv_thread_id
from boardgame_booking.graph.nodes.entry import make_entry_nodes
from boardgame_booking.services.game_catalog_service import GameCatalogService
from tests.scripted_chat import ScriptedChatModel
from tests.test_graph import J


class _NoFacts:
    async def reply(self, text, agent=None):
        return None


class FakeFinder:
    """控制偏好候选 / 普通查找结果，不读库。"""

    def __init__(self, preferred=None, normal=None):
        self.preferred = preferred
        self.normal = normal
        self.preferred_calls = []
        self.lookup_calls = []

    def parse_time_and_duration(self, start_time_str, duration_str):
        return datetime(2026, 11, 28, 15, 0), datetime(2026, 11, 28, 16, 0), 60

    def find_preferred_host(self, preferred_host_id, host_type, preference, start_time, end_time):
        self.preferred_calls.append(preferred_host_id)
        if self.preferred and self.preferred.get("id") == preferred_host_id:
            return self.preferred
        return None

    def find_host_with_thought(self, draft, yield_func=None, exclude_host_id=None):
        self.lookup_calls.append(exclude_host_id)
        pref = self.preferred or {}
        if draft.get("host_name") and draft.get("host_name") == pref.get("name"):
            if exclude_host_id is not None and exclude_host_id == pref.get("id"):
                return None
            return self.preferred
        if (
            self.normal
            and exclude_host_id is not None
            and self.normal.get("id") == exclude_host_id
        ):
            return None
        return self.normal


def _deps(replies, preferences=None, finder=None, catalog=None):
    catalog = catalog or GameCatalogService()
    return Deps(
        llm=ScriptedChatModel(replies=list(replies)),
        factual=_NoFacts(),
        consultant=None,
        catalog=catalog,
        host_finder=finder,
        database=None,
        message_builder=MessageBuilder(),
        processor=BookingProcessor(catalog=catalog),
        weather=None,
        time_parser=lambda text: "2026-11-28 15:00" if "3点" in str(text) else None,
        preferences=preferences,
    )


def _cfg(name):
    return {"configurable": {"thread_id": conv_thread_id("u1", name)}, "recursion_limit": 80}


async def _say(app, cfg, text):
    return await app.ainvoke({"user_input": text}, cfg)


def _all_text(state):
    return "\n".join(str(x) for x in (state.get("replies") or [])) + "\n" + str(
        state.get("ask") or ""
    )


# ── 快照读取 ──────────────────────────────────────────────────────────────


def test_turn_entry_loads_prefs_and_swallows_failures():
    node = make_entry_nodes(SimpleNamespace(preferences=lambda: {"duration": "90"}))["turn_entry"]
    out = asyncio.run(node({"turn_no": 1}))
    assert out["prefs"] == {"duration": "90"}

    failing = make_entry_nodes(SimpleNamespace(preferences=lambda: 1 / 0))["turn_entry"]
    assert asyncio.run(failing({"turn_no": 2}))["prefs"] == {}

    plain = make_entry_nodes(SimpleNamespace())["turn_entry"]
    assert asyncio.run(plain({"turn_no": 3}))["prefs"] == {}


def test_build_live_deps_reads_preferences_from_db():
    from boardgame_booking.domain.user_behavior.preference_manager import PreferenceManager
    from boardgame_booking.graph import build_live_deps
    from boardgame_booking.services import provider

    uid = "pref-test-user"
    svc = provider.user_behavior()
    PreferenceManager(svc).update_preferences_from_booking(
        uid,
        {"game": "卡卡颂", "host_type": "self_play"},
        start_time=datetime(2026, 11, 28, 15, 0),
        duration=90,
    )
    deps = build_live_deps(user_id=uid, llm=ScriptedChatModel(script={"*": "x"}), knowledge=False)
    prefs = deps.preferences()
    assert prefs["game"] == "卡卡颂"
    assert prefs["host_type"] == "self_play"
    assert prefs["duration"] == "90"
    assert prefs["time"] == "下午"


# ── host_type 提示 ────────────────────────────────────────────────────────


def test_host_type_hint_is_visible_but_not_prefilled():
    async def case():
        d = _deps(
            [
                J(intent="slot", slots={"game": "卡卡颂", "player_count": 4, "start_time": "明天下午3点"}),
                J(intent="slot", slots={"host_type": "staff_guide"}),
            ],
            preferences=lambda: {"host_type": "staff_guide"},
        )
        app = build_app(d)
        c = _cfg("host-type")
        label = host_type_label("staff_guide")

        s1 = await _say(app, c, "预约卡卡颂4个人明天下午3点")
        text1 = _all_text(s1)
        assert "上次你选的是" in text1 and label in text1
        assert not s1.get("draft", {}).get("host_type")  # 用户确认前不入槽

        s2 = await _say(app, c, label)
        assert s2["draft"]["host_type"] == "staff_guide"

    asyncio.run(case())


def test_host_type_question_unchanged_without_prefs():
    async def case():
        d = _deps(
            [J(intent="slot", slots={"game": "卡卡颂", "player_count": 4, "start_time": "明天下午3点"})]
        )
        app = build_app(d)
        s1 = await _say(app, _cfg("no-pref"), "预约卡卡颂4个人明天下午3点")
        text1 = _all_text(s1)
        assert "请问需要哪种主持" in text1
        assert "上次你选的是" not in text1
        assert not s1.get("draft", {}).get("host_type")

    asyncio.run(case())


# ── duration 偏好两选追问 ────────────────────────────────────────────────


def test_duration_preference_asks_and_catalog_choice_fills_catalog_minutes():
    async def case():
        d = _deps(
            [J(intent="slot", slots={"game": "卡卡颂", "player_count": 4, "start_time": "明天下午3点"})],
            preferences=lambda: {"duration": "90"},
        )
        app = build_app(d)
        c = _cfg("dur-a")

        s1 = await _say(app, c, "预约卡卡颂4个人明天下午3点")
        text1 = _all_text(s1)
        assert "时长按上次的 90 分钟" in text1 and "45 分钟" in text1
        assert "duration" not in s1["draft"]
        assert s1["draft"].get("duration_pref_pending") is True

        s2 = await _say(app, c, "按建议")
        assert s2["draft"]["duration"] == "45分钟"
        assert "duration_pref_pending" not in s2["draft"]
        assert "时长按上次" not in _all_text(s2)

    asyncio.run(case())


def test_duration_preference_previous_choice_fills_preferred_minutes():
    async def case():
        d = _deps(
            [J(intent="slot", slots={"game": "卡卡颂", "player_count": 4, "start_time": "明天下午3点"})],
            preferences=lambda: {"duration": "90"},
        )
        app = build_app(d)
        c = _cfg("dur-prev")
        await _say(app, c, "预约卡卡颂4个人明天下午3点")
        s2 = await _say(app, c, "按上次")
        assert s2["draft"]["duration"] == "90分钟"

    asyncio.run(case())


def test_duration_preference_same_as_catalog_keeps_old_default_behavior():
    async def case():
        d = _deps(
            [J(intent="slot", slots={"game": "卡卡颂", "player_count": 4, "start_time": "明天下午3点"})],
            preferences=lambda: {"duration": "45"},
        )
        app = build_app(d)
        s1 = await _say(app, _cfg("dur-same"), "预约卡卡颂4个人明天下午3点")
        assert s1["draft"]["duration"] == "45分钟"
        assert s1["draft"].get("duration_defaulted") is True
        assert "duration_pref_pending" not in s1["draft"]
        assert "时长按上次" not in _all_text(s1)

    asyncio.run(case())


def test_explicit_duration_wins_over_preference():
    async def case():
        d = _deps(
            [
                J(
                    intent="slot",
                    slots={
                        "game": "卡卡颂",
                        "player_count": 4,
                        "start_time": "明天下午3点",
                        "duration": "60分钟",
                    },
                )
            ],
            preferences=lambda: {"duration": "90"},
        )
        app = build_app(d)
        s1 = await _say(app, _cfg("dur-explicit"), "预约卡卡颂4个人明天下午3点玩60分钟")
        assert "60" in str(s1["draft"]["duration"])
        assert "duration_pref_pending" not in s1["draft"]
        assert "时长按上次" not in _all_text(s1)

    asyncio.run(case())


# ── host 偏好先问再约 ────────────────────────────────────────────────────


PREF_HOST = {"id": 7, "name": "周宁", "host_types": ["pro_host"], "host_type": "pro_host"}
NORMAL_HOST = {"id": 8, "name": "林可", "host_types": ["pro_host"], "host_type": "pro_host"}
BLOOD_SLOTS = {
    "game": "血染钟楼",
    "player_count": 6,
    "start_time": "明天下午3点",
    "host_type": "pro_host",
}


def test_host_preference_asks_first_and_agree_uses_preferred_host():
    async def case():
        finder = FakeFinder(preferred=PREF_HOST, normal=NORMAL_HOST)
        d = _deps(
            [J(intent="slot", slots=BLOOD_SLOTS), J(intent="agree_host")],
            preferences=lambda: {"host": "7"},
            finder=finder,
        )
        app = build_app(d)
        c = _cfg("host-ok")

        s1 = await _say(app, c, "预约血染钟楼6个人明天下午3点专业主持")
        text1 = _all_text(s1)
        assert "上次你约的是周宁" in text1 and "这次还约周宁吗" in text1
        assert not s1["draft"].get("host_name")
        assert s1["booking"].get("awaiting_confirmation") is True
        assert s1["booking"].get("recommendation_kind") == "preference"

        s2 = await _say(app, c, "好")
        assert s2["draft"].get("host_name") == "周宁"
        assert "请确认预约" in _all_text(s2)

    asyncio.run(case())


def test_host_preference_reject_chooses_another_host_same_turn():
    async def case():
        finder = FakeFinder(preferred=PREF_HOST, normal=NORMAL_HOST)
        d = _deps(
            [
                J(intent="slot", slots=BLOOD_SLOTS),
                J(intent="reject_host"),
                J(intent="slot", slots={"player_count": 8}),
            ],
            preferences=lambda: {"host": "7"},
            finder=finder,
        )
        app = build_app(d)
        c = _cfg("host-reject")

        await _say(app, c, "预约血染钟楼6个人明天下午3点专业主持")
        s2 = await _say(app, c, "换一位")
        assert s2["draft"].get("host_name") == "林可"
        assert s2["booking"].get("rejected_preference_host_id") == 7
        text2 = _all_text(s2)
        assert "换一位主持" in text2
        assert "请确认预约" in text2
        assert 7 in finder.lookup_calls  # 同轮把被拒绝的 host 排除后再找

        s3 = await _say(app, c, "改成8个人")
        assert s3["booking"].get("rejected_preference_host_id") is None  # 换条件后清除拒绝记忆

    asyncio.run(case())


def test_host_preference_busy_falls_back_without_question():
    async def case():
        finder = FakeFinder(preferred={"id": 99, "name": "别人"}, normal=NORMAL_HOST)
        d = _deps(
            [J(intent="slot", slots=BLOOD_SLOTS)],
            preferences=lambda: {"host": "7"},
            finder=finder,
        )
        app = build_app(d)
        s1 = await _say(app, _cfg("host-busy"), "预约血染钟楼6个人明天下午3点专业主持")
        assert "上次你约的是" not in _all_text(s1)
        assert s1["draft"].get("host_name") == "林可"
        assert "请确认预约" in _all_text(s1)
        assert finder.preferred_calls == [7]  # 查过偏好但没空/不在池里

    asyncio.run(case())


def test_named_host_skips_preference_question():
    async def case():
        finder = FakeFinder(preferred=PREF_HOST, normal=NORMAL_HOST)
        slots = dict(BLOOD_SLOTS, host_name="周宁")
        d = _deps(
            [J(intent="slot", slots=slots)],
            preferences=lambda: {"host": "7"},
            finder=finder,
        )
        app = build_app(d)
        s1 = await _say(app, _cfg("host-named"), "预约血染钟楼6个人明天下午3点周宁专业主持")
        assert finder.preferred_calls == []
        assert s1["draft"].get("host_name") == "周宁"
        assert "请确认预约" in _all_text(s1)

    asyncio.run(case())


def test_host_type_hint_hidden_when_game_disallows_it():
    async def case():
        # 卡卡颂允许 self_play / staff_guide，不允许 pro_host → 不提示 pro_host
        d = _deps(
            [J(intent="slot", slots={"game": "卡卡颂", "player_count": 4, "start_time": "明天下午3点"})],
            preferences=lambda: {"host_type": "pro_host"},
        )
        app = build_app(d)
        s1 = await _say(app, _cfg("host-type-disallowed"), "预约卡卡颂4个人明天下午3点")
        text1 = _all_text(s1)
        assert "请问需要哪种主持" in text1
        assert "上次你选的是" not in text1

    asyncio.run(case())


def test_game_and_time_preferences_only_show_as_hint_text():
    async def case():
        d = _deps(
            [J(intent="slot", slots={"player_count": 4})],
            preferences=lambda: {"game": "卡卡颂", "time": "下午"},
        )
        app = build_app(d)
        s1 = await _say(app, _cfg("game-time"), "4个人")
        text1 = _all_text(s1)
        assert "上次约的是《卡卡颂》" in text1
        assert "你通常下午来" in text1
        assert not s1["draft"].get("game")
        assert not s1["draft"].get("start_time")

    asyncio.run(case())
