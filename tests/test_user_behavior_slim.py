"""`user_behaviors` 瘦身 + 列名对齐（`session_id` → `conversation_id`）。

守三件事：

1. **列名**：`user_behaviors.conversation_id` 就是这次对话的 id（旧名 `session_id`），
   生产代码里再出现 `session_id` 这个词（代码部分，注释不算）就是回潮。
2. **瘦身**：预约的行为流水**只存指针** `{"booking_id": <id>}` ——
   游戏/人数/主持人/时间只住在 `bookings` 表里，抄两遍迟早对不上。
3. **分析口径**：偏好统计读 `bookings`；已取消的单不算；偏好（`user_preferences`）
   照样回填（它吃的是这一单的 draft，不是行为行的 action_data）。
"""

from __future__ import annotations

import pathlib
import uuid
from datetime import datetime, timedelta

import pytest

from boardgame_booking.db.base.session_manager import SessionManager
from boardgame_booking.db.models import Booking, UserBehavior, UserPreference
from boardgame_booking.domain.booking.booking_database import BookingDatabase
from boardgame_booking.services.booking_service import BookingService
from boardgame_booking.services.user_behavior_service import UserBehaviorService

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROD_DIRS = ("domain", "db", "services", "graph", "api", "web", "adapters", "mcp_servers", "config")


@pytest.fixture
def uid():
    value = f"slim-{uuid.uuid4().hex[:8]}"
    yield value
    with SessionManager().session_scope() as session:
        for model in (UserBehavior, UserPreference, Booking):
            session.query(model).filter(model.user_id == value).delete(synchronize_session=False)


@pytest.fixture
def service():
    return UserBehaviorService()


# ------------------------------------------------------------------ 列名
def test_the_column_is_called_conversation_id():
    cols = set(UserBehavior.__table__.columns.keys())
    assert "conversation_id" in cols
    assert "session_id" not in cols, "列名对齐：应叫 conversation_id"


def test_no_production_code_mentions_session_id():
    """守卫：`session_id` 只允许出现在注释/文档里，代码里不许再有。"""
    offenders = []
    for folder in PROD_DIRS:
        for path in (ROOT / folder).rglob("*.py"):
            for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                code = line.split("#", 1)[0]
                if "session_id" in code:
                    offenders.append(f"{path.relative_to(ROOT)}:{no}")
    assert offenders == [], f"这些地方还在用 session_id：{offenders}"


# ------------------------------------------------------------------ 瘦身
def test_booking_behavior_row_is_only_a_pointer(uid, service):
    ok = BookingDatabase(user_id=uid).save_booking(
        None,
        datetime(2026, 12, 22, 15, 0),
        datetime(2026, 12, 22, 15, 45),
        {"game": "卡卡颂", "host_type": "self_play", "player_count": 4},
        "conv-abc",
    )
    assert ok

    from boardgame_booking.db.db_router import shared_router

    bookings = shared_router().bookings.get_by_user(uid)
    assert len(bookings) == 1

    rows = service.get_user_behaviors(uid, action_type="booking")
    assert len(rows) == 1
    row = rows[0]
    assert row["action_data"] == {"booking_id": bookings[0]["id"]}, "流水里只留指针"
    assert row["host_id"] is None, "host_id 不再抄在行为行"
    assert row["conversation_id"] == "conv-abc"

    # 预约事实只在 bookings 里：游戏、人数、时长、时间都在那儿
    assert bookings[0]["game"] == "卡卡颂"
    assert bookings[0]["player_count"] == 4
    assert bookings[0]["duration_minutes"] == 45


def test_preferences_are_still_written_from_the_draft(uid, service):
    BookingDatabase(user_id=uid).save_booking(
        None,
        datetime(2026, 12, 22, 20, 0),
        datetime(2026, 12, 22, 21, 30),
        {"game": "血染钟楼", "host_type": "self_play", "player_count": 6},
        "conv-p",
    )
    prefs = {
        item["preference_type"]: item["preference_value"]
        for item in service.get_user_preferences(uid)
    }
    assert prefs["game"] == "血染钟楼"
    assert prefs["duration"] == "90"
    assert prefs["time"] == "晚上"
    assert prefs["host_type"] == "self_play"


def test_cancelled_bookings_do_not_count_in_analysis(uid):
    """分析读 bookings；已取消的不算（`get_by_user` 默认只看 booked）。"""
    from boardgame_booking.domain.user_behavior.pattern_analyzer import PatternAnalyzer
    from boardgame_booking.services import provider

    # 用相对未来时间，避免写死日期后过了取消门槛引发随时间失效的失败
    start = (datetime.now() + timedelta(days=2)).replace(hour=14, minute=0, second=0, microsecond=0)
    BookingDatabase(user_id=uid).save_booking(
        None, start, start + timedelta(minutes=45),
        {"game": "卡卡颂", "host_type": "self_play"}, "conv-c",
    )
    BookingDatabase(user_id=uid).save_booking(
        None, start + timedelta(days=1), start + timedelta(days=1, minutes=45),
        {"game": "卡卡颂", "host_type": "self_play"}, "conv-c",
    )

    analyzer = PatternAnalyzer(provider.user_behavior(), provider.booking())
    assert analyzer.analyze_user_preferences(uid)["total_bookings"] == 2

    # 取消掉一单（未来时间，满足 2 小时门槛）
    from boardgame_booking.db.db_router import shared_router

    first = shared_router().bookings.get_by_user(uid)[0]
    report = BookingService().cancel_booking(uid, booking_ids=[first["id"]])
    assert report["status"] == "ok"

    assert analyzer.analyze_user_preferences(uid)["total_bookings"] == 1
