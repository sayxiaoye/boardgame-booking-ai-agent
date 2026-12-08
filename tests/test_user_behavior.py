"""用户行为记录与偏好分析（对齐真实 API）。

历史说明：这一套用例之前测的是一个**并不存在的 API**
（`recommendation_generator` / `insight_provider` / `save_preferences` /
`get_recent_behavior`），所以长期是红的，把真正的问题掩盖了。
现在按实际实现重写，并且顺手修掉了 `BehaviorRecorder.get_user_behaviors`
漏传 `user_id` 的 bug。
"""

from __future__ import annotations

import uuid

import pytest

from domain.user_behavior.facade import UserBehaviorFacade
from db.base.session_manager import SessionManager
from db.models import UserBehavior, UserPreference


@pytest.fixture
def uids():
    """每次跑用全新的 user_id，跑完清理，不污染真实数据。"""
    prefix = f"ubtest-{uuid.uuid4().hex[:8]}"
    values = [f"{prefix}-a", f"{prefix}-b"]
    yield values
    with SessionManager().session_scope() as session:
        session.query(UserBehavior).filter(UserBehavior.user_id.in_(values)).delete(
            synchronize_session=False
        )
        session.query(UserPreference).filter(UserPreference.user_id.in_(values)).delete(
            synchronize_session=False
        )


@pytest.fixture
def agent():
    return UserBehaviorFacade()


# ------------------------------------------------------------------ 1
def test_record_behavior_refuses_without_user_id(agent, uids):
    """没有身份就不写库 —— 这是行为记录的安全边界。"""
    assert agent.record_behavior("appointment", {"game": "卡卡颂"}, user_id=None) is False
    assert agent.behavior_recorder.record_behavior("appointment", {"game": "卡卡颂"}) is None
    assert agent.user_behavior_service.get_user_behaviors(uids[0]) == []


# ------------------------------------------------------------------ 2
def test_record_and_read_back(agent, uids):
    uid = uids[0]
    assert agent.record_behavior("appointment", {"game": "血染钟楼", "duration": 90}, user_id=uid) is True

    rows = agent.user_behavior_service.get_user_behaviors(uid, action_type="appointment")
    assert len(rows) == 1
    assert rows[0]["action_data"]["game"] == "血染钟楼"
    assert rows[0]["action_type"] == "appointment"


# ------------------------------------------------------------------ 3
def test_recorder_can_read_back_the_same_rows(agent, uids):
    """回归：`get_user_behaviors` 曾漏传 user_id，永远返回空列表。"""
    uid = uids[0]
    agent.record_behavior("consultation", {"question": "阿瓦隆怎么收费"}, user_id=uid)

    rows = agent.behavior_recorder.get_user_behaviors(uid, action_type="consultation")
    assert len(rows) == 1

    recent = agent.behavior_recorder.get_recent_behaviors(uid, limit=5)
    assert len(recent) == 1


# ------------------------------------------------------------------ 4
def test_analyze_preferences_from_history(agent, uids):
    uid = uids[0]
    for game, duration in (("血染钟楼", 90), ("血染钟楼", 90), ("卡卡颂", 45)):
        agent.record_behavior("appointment", {"game": game, "duration": duration}, user_id=uid)

    prefs = agent.pattern_analyzer.analyze_user_preferences(uid)
    assert prefs is not None
    assert prefs["total_appointments"] == 3
    assert prefs["favorite_service"] == "血染钟楼"
    assert prefs["favorite_duration"] == 90


# ------------------------------------------------------------------ 5
def test_analyze_returns_none_without_history(agent, uids):
    assert agent.pattern_analyzer.analyze_user_preferences(uids[1]) is None
    assert agent.get_user_analysis(uids[1]) is None


# ------------------------------------------------------------------ 6
def test_return_reminder_needs_enough_history(agent, uids):
    """只有 1 次预约不该被回访；刚来过（未满 30 天）也不该。"""
    uid = uids[0]
    agent.record_behavior("appointment", {"game": "卡卡颂"}, user_id=uid)
    assert agent.pattern_analyzer.should_send_return_reminder(uid) is False

    agent.record_behavior("appointment", {"game": "卡卡颂"}, user_id=uid)
    assert agent.pattern_analyzer.should_send_return_reminder(uid) is False


# ------------------------------------------------------------------ 7
def test_return_message_mentions_favorite_game(agent, uids):
    uid = uids[0]
    agent.record_behavior("appointment", {"game": "卡卡颂", "duration": 60}, user_id=uid)

    message = agent.pattern_analyzer.generate_return_message(uid)
    assert message
    assert "卡卡颂" in message


# ------------------------------------------------------------------ 8
def test_preference_manager_updates_and_reads(agent, uids):
    uid = uids[0]
    agent.preference_manager.update_preferences_from_appointment(
        uid,
        {
            "game": "阿瓦隆",
            "duration": 90,
            "start_time": "2026-11-30T15:00:00",
            "host_type": "pro_host",
        },
    )

    prefs = agent.preference_manager.get_user_preferences(uid)
    assert prefs["game"] == "阿瓦隆"
    assert prefs["duration"] == "90"
    assert prefs["time"] == "下午"
    assert prefs["host_type"] == "pro_host"

    summary = agent.preference_manager.get_preference_summary(uid)
    assert summary["has_game_preference"] is True
    assert summary["preference_count"] >= 3


# ------------------------------------------------------------------ 9
def test_clear_all_preferences(agent, uids):
    uid = uids[0]
    agent.preference_manager.update_preferences_from_appointment(uid, {"game": "晴日岛"})
    assert agent.preference_manager.get_preference_summary(uid)["preference_count"] >= 1

    agent.preference_manager.clear_all_preferences(uid)
    assert agent.preference_manager.get_preference_summary(uid)["preference_count"] == 0


# ------------------------------------------------------------------ 10
def test_two_users_are_isolated(agent, uids):
    first, second = uids
    agent.record_behavior("appointment", {"game": "血染钟楼"}, user_id=first)
    agent.record_behavior("appointment", {"game": "卡卡颂"}, user_id=second)

    assert agent.pattern_analyzer.analyze_user_preferences(first)["favorite_service"] == "血染钟楼"
    assert agent.pattern_analyzer.analyze_user_preferences(second)["favorite_service"] == "卡卡颂"
    assert len(agent.user_behavior_service.get_user_behaviors(first)) == 1


# ------------------------------------------------------------------ 11
def test_get_user_analysis_shape(agent, uids):
    uid = uids[0]
    agent.record_behavior("appointment", {"game": "恐龙小镇", "duration": 45}, user_id=uid)

    analysis = agent.get_user_analysis(uid)
    assert analysis is not None
    for key in ("favorite_service", "total_appointments", "should_send_reminder"):
        assert key in analysis
    assert analysis["favorite_service"] == "恐龙小镇"
