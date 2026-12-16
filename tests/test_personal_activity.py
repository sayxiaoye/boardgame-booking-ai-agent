"""按用户隔离预约、偏好、回访和分析。"""

import asyncio
import os
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

os.environ["SKIP_SYSTEM_INIT"] = "1"

from boardgame_booking.config.paths import PACKAGE_DIR
from boardgame_booking.domain.booking.booking_database import BookingDatabase
from boardgame_booking.domain.consultant.consultation_processor import ConsultationProcessor
from boardgame_booking.db.base.session_manager import SessionManager
from boardgame_booking.db.models import Booking, User, UserBehavior, UserPreference
from boardgame_booking.services.user_behavior_service import UserBehaviorService


@pytest.fixture
def client():
    from boardgame_booking import main as app_module

    with TestClient(app_module.app) as test_client:
        yield test_client


def _behavior_count() -> int:
    manager = SessionManager()
    with manager.session_scope() as session:
        return session.query(UserBehavior).count()


def _cleanup(usernames):
    manager = SessionManager()
    with manager.session_scope() as session:
        users = session.query(User).filter(User.username.in_(usernames)).all()
        user_ids = [str(user.id) for user in users]
        if user_ids:
            session.query(UserBehavior).filter(UserBehavior.user_id.in_(user_ids)).delete(synchronize_session=False)
            session.query(UserPreference).filter(UserPreference.user_id.in_(user_ids)).delete(synchronize_session=False)
            session.query(Booking).filter(Booking.user_id.in_(user_ids)).delete(synchronize_session=False)
            session.query(User).filter(User.id.in_([user.id for user in users])).delete(synchronize_session=False)


def test_saved_booking_behavior_and_preferences_belong_to_that_user(tmp_path: Path):
    url = "sqlite:///" + (tmp_path / "booking.db").as_posix()
    database = BookingDatabase(user_id="15", db_path=url)
    saved = database.save_booking(
        None,
        datetime(2026, 11, 24, 13, 0),
        datetime(2026, 11, 24, 14, 30),
        {"game": "血染钟楼", "host_type": "pro_host", "player_count": 4},
        "session-15",
    )
    assert saved is True

    service = UserBehaviorService(url)
    behaviors = service.get_user_behaviors("15", action_type="booking")
    assert len(behaviors) == 1
    assert behaviors[0]["user_id"] == "15"
    assert behaviors[0]["user_id"] != "default_user"
    own_preferences = service.get_user_preferences("15")
    assert any(
        item["preference_type"] == "game" and item["preference_value"] == "血染钟楼"
        for item in own_preferences
    )
    assert service.get_user_preferences("16") == []

    # 「最近一次已确认」同样按用户隔离：16 查不到 15 的预约
    assert service.get_user_behaviors("16", action_type="booking") == []


def test_consultation_record_uses_current_user(monkeypatch):
    captured = {}

    class StubAgent:
        def record_behavior(self, **kwargs):
            captured.update(kwargs)
            return True

    # 记录走 provider 的服务实例（不再每次 new 一个带 LLM 的 facade）
    monkeypatch.setattr("boardgame_booking.services.provider.user_behavior", lambda *a, **k: StubAgent())
    processor = ConsultationProcessor(None, None, None, user_id="42")
    asyncio.run(processor._record_consultation_behavior("怎么玩", [], "session-42"))
    assert captured["user_id"] == "42"
    assert captured["action_type"] == "consultation"
    assert captured["conversation_id"] == "session-42"


def test_every_consultation_is_recorded_even_without_a_hit(monkeypatch):
    """没检索到也要记：咨询确实发生过。以前只有 stream 那条死路径在记。"""
    captured = []

    class StubAgent:
        def record_behavior(self, **kwargs):
            captured.append(kwargs)
            return True

    monkeypatch.setattr("boardgame_booking.services.provider.user_behavior", lambda *a, **k: StubAgent())

    class EmptyRetriever:
        async def search_knowledge_with_meta(self, query, top_k=3):
            return [], {"cut": 0.6, "best_score": 0.3}

    processor = ConsultationProcessor(EmptyRetriever(), None, None, user_id="42")
    asyncio.run(processor.process_consultation("火星上有矿吗", "session-9"))

    assert len(captured) == 1, "一次咨询应该正好记一条"
    assert captured[0]["action_type"] == "consultation"
    assert captured[0]["conversation_id"] == "session-9"
    assert captured[0]["action_data"]["question"] == "火星上有矿吗"
    assert captured[0]["action_data"]["knowledge_docs_used"] == 0


def test_anonymous_chat_is_rejected_before_agent_and_writes_nothing(client, monkeypatch):
    import boardgame_booking.api.chat_handler_graph as chat_handler

    async def forbidden(self, user_id):
        raise AssertionError("未登录不应创建 Agent")

    monkeypatch.setattr(chat_handler.ChatRuntime, "get_app", forbidden)
    before = _behavior_count()
    response = client.post("/chat/stream", json={"message": "我想预约"})
    assert response.status_code == 401
    assert _behavior_count() == before


def test_public_pages_do_not_require_login_or_write_behavior(client):
    before = _behavior_count()
    for path in ("/host", "/host_schedule", "/knowledge"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.text
    assert _behavior_count() == before


def test_two_users_keep_slots_bookings_analysis_and_logout(client, monkeypatch):
    import boardgame_booking.api.chat_handler_graph as chat_handler

    names = ["path-user-a", "path-user-b"]
    seen = {}
    runtime = client.app.state.chat_runtime
    try:
        runtime.reset()

        class FakeApp:
            """替身图：只记录是哪个用户发的哪句话，用来验证按用户隔离。"""

            def __init__(self, user_id):
                self.user_id = str(user_id)

            async def astream(self, payload, config, stream_mode=None):
                async for snapshot in self._run(payload):
                    yield snapshot

            async def _run(self, payload):
                text = payload["user_input"]
                seen[self.user_id] = text
                if text.startswith("完成预约:"):
                    game = text.split(":", 1)[1]
                    BookingDatabase(user_id=self.user_id).save_booking(
                        None,
                        datetime(2026, 11, 24, 13, 0),
                        datetime(2026, 11, 24, 14, 30),
                        {"game": game, "host_type": "pro_host", "player_count": 4},
                        f"conv-{self.user_id}",
                    )
                yield {"replies": ["ok"]}

        async def fake_get_app(self, user_id):
            return FakeApp(user_id)

        monkeypatch.setattr(chat_handler.ChatRuntime, "get_app", fake_get_app)
        other = TestClient(client.app)
        client.post(
            "/api/auth/register",
            json={"username": names[0], "password": "long-enough", "display_name": "甲用户"},
        )
        other.post(
            "/api/auth/register",
            json={"username": names[1], "password": "long-enough", "display_name": "乙用户"},
        )
        client.post("/chat/stream", json={"message": "未完成预约甲"})
        other.post("/chat/stream", json={"message": "未完成预约乙"})

        manager = SessionManager()
        with manager.session_scope() as session:
            id_by_name = {
                user.username: str(user.id)
                for user in session.query(User).filter(User.username.in_(names))
            }
        assert seen[id_by_name[names[0]]] == "未完成预约甲"
        assert seen[id_by_name[names[1]]] == "未完成预约乙"

        legacy = UserBehaviorService().record_behavior(
            user_id="default_user",
            action_type="booking",
            action_data={"game": "旧的默认记录", "duration": 60},
        )
        assert legacy is True
        client.post("/chat/stream", json={"message": "完成预约:只属于甲"})
        other.post("/chat/stream", json={"message": "完成预约:只属于乙"})
        other.post("/chat/stream", json={"message": "完成预约:只属于乙"})

        analysis_a = client.get("/api/user-behavior/analysis")
        analysis_b = other.get("/api/user-behavior/analysis")
        assert analysis_a.status_code == 200
        assert analysis_a.json()["total_bookings"] == 1
        assert analysis_a.json()["favorite_service"] == "只属于甲"
        assert analysis_b.json()["total_bookings"] == 2
        assert analysis_b.json()["favorite_service"] == "只属于乙"

        page = client.get("/user_behavior")
        assert page.status_code == 200
        assert "default_user" not in page.text

        client.post("/api/auth/logout")
        assert client.get("/api/auth/me").json() == {"authenticated": False}
        assert client.get("/api/user-behavior/analysis").status_code == 401
    finally:
        runtime.reset()
        _cleanup(names)
        manager = SessionManager()
        with manager.session_scope() as session:
            leftovers = session.query(UserBehavior).filter(UserBehavior.user_id == "default_user").all()
            for row in leftovers:
                if (row.action_data or {}).get("game") == "旧的默认记录":
                    session.delete(row)


def test_reminder_for_user_without_preferences_uses_display_name(client):
    username = "reminder-user"
    try:
        registered = client.post(
            "/api/auth/register",
            json={"username": username, "password": "long-enough", "display_name": "星河"},
        )
        assert registered.status_code == 200
        response = client.post("/api/user-behavior/send-reminder", json={})
        assert response.status_code == 200
        message = response.json()["message"]
        assert "星河" in message
        assert "Tom" not in message
        for path in (
            PACKAGE_DIR / "domain" / "user_behavior" / "facade.py",
            PACKAGE_DIR / "api" / "user_behavior_analysis.py",
        ):
            assert "尊敬的Tom" not in path.read_text(encoding="utf-8")
    finally:
        _cleanup([username])
