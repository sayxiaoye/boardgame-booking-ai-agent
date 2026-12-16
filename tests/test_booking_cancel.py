"""预约事实表 + 真正的取消。

要守住的三条：

1. 落单**同时**写 `bookings` 和档期（一个事务），档期的 `booking_id` 指向预约 id；
2. 取消把 `bookings.status` 和档期 `status` 都置 `cancelled` —— 于是
   `is_host_available`（只认 `busy`）立刻放开这段时间；
3. 2 小时规则、多条候选、别人的单 —— 都不靠猜。
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from boardgame_booking.bootstrap.seed import seed_hosts
from boardgame_booking.config.time_config import time_config
from boardgame_booking.db.db_router import close_shared, shared_router
from boardgame_booking.services.booking_service import BookingService
from boardgame_booking.services.host_service import HostService

# 相对"明天零点"取基准，不是写死日期：这套用例里有按小时算的（+1h / +48h），
# 写死日期过几天就全落在过去，`cancel_booking` 按真实时钟判 too_late，测试会自己烂掉。
# （2026-12-14 就真烂过一次：`created_at/cancelled_at` 那条 TypeError。）
NOW = (time_config.now_naive() + timedelta(days=1)).replace(minute=0, second=0, microsecond=0)


def _dsn(tmp_path, name="b.db") -> str:
    return "sqlite:///" + (tmp_path / name).as_posix()


@pytest.fixture
def env(tmp_path):
    dsn = _dsn(tmp_path)
    router = shared_router(dsn)
    seed_hosts(router)
    host = HostService(dsn).get_host_by_name("陈屿")
    yield {"dsn": dsn, "router": router, "host": host, "service": BookingService(dsn)}
    close_shared()


def _book(service, host_id, start_hours_ahead=48, user_id="u1", game="血染钟楼"):
    start = NOW + timedelta(hours=start_hours_ahead)
    ok = service.save_booking(
        host_id,
        start,
        start + timedelta(hours=2),
        {"game": game, "player_count": 6, "host_type": "pro_host", "host_name": "陈屿"},
        user_id=user_id,
    )
    assert ok, "落单成功应返回预约 id"
    return start


# ── 落单 ────────────────────────────────────────────────────────────────

def test_booking_writes_booking_and_schedule_together(env):
    start = _book(env["service"], env["host"]["id"])
    bookings = env["router"].bookings.get_by_user("u1")
    assert len(bookings) == 1
    booking = bookings[0]
    assert booking["status"] == "booked"
    assert booking["duration_minutes"] == 120
    assert booking["schedule_id"] is not None

    schedules = env["router"].hosts.get_host_schedules(env["host"]["id"], start)
    busy = [s for s in schedules if s["status"] == "busy"]
    assert len(busy) == 1
    assert busy[0]["booking_id"] == booking["id"], "档期应该指向预约，而不是自己的 id"


def test_self_play_booking_has_a_row_but_no_schedule(env):
    start = _book(env["service"], None, game="卡卡颂")
    booking = env["router"].bookings.get_by_user("u1")[0]
    assert booking["host_id"] is None and booking["schedule_id"] is None
    schedules = env["router"].hosts.get_host_schedules(env["host"]["id"], start)
    assert [s for s in schedules if s["status"] == "busy"] == []


def test_failed_schedule_insert_leaves_no_booking(env, monkeypatch):
    """一个事务：档期写失败，`bookings` 也不能留下半条。"""
    import boardgame_booking.db.repositories.booking_repository as repo_mod

    class Boom:
        def __init__(self, **kwargs):
            raise RuntimeError("档期插入失败")

    monkeypatch.setattr(repo_mod, "HostSchedule", Boom)
    ok = env["service"].save_booking(
        env["host"]["id"], NOW + timedelta(days=3), NOW + timedelta(days=3, hours=2),
        {"game": "血染钟楼", "player_count": 6, "host_type": "pro_host"}, user_id="u1",
    )
    assert ok is None
    assert env["router"].bookings.get_by_user("u1") == []


# ── 取消 ────────────────────────────────────────────────────────────────

def test_cancel_releases_the_slot(env):
    start = _book(env["service"], env["host"]["id"])
    end = start + timedelta(hours=2)
    assert env["router"].hosts.is_host_available(env["host"]["id"], start, end) is False

    report = env["service"].cancel_booking("u1", now=NOW)
    assert report["status"] == "ok"
    assert len(report["cancelled"]) == 1

    booking = env["router"].bookings.get(booking_id=report["cancelled"][0]["id"])
    assert booking["status"] == "cancelled" and booking["cancelled_at"] is not None
    assert env["router"].hosts.is_host_available(env["host"]["id"], start, end) is True
    statuses = {s["status"] for s in env["router"].hosts.get_host_schedules(env["host"]["id"], start)}
    assert statuses == {"cancelled"}


def test_cancel_twice_does_not_touch_the_row_again(env):
    _book(env["service"], env["host"]["id"])
    first = env["service"].cancel_booking("u1", now=NOW)
    assert first["status"] == "ok"

    cancelled_at = env["router"].bookings.get(first["cancelled"][0]["id"])["cancelled_at"]

    second = env["service"].cancel_booking("u1", now=NOW + timedelta(minutes=5))
    assert second["status"] == "no_booking"
    booking = env["router"].bookings.get(first["cancelled"][0]["id"])
    assert booking["cancelled_at"] == cancelled_at, "重复取消不该刷新取消时间"
    # 已取消的单不再出现在"未开局"里
    assert env["service"].get_upcoming_bookings("u1", now=NOW) == []


def test_cancel_within_two_hours_is_refused(env):
    _book(env["service"], env["host"]["id"], start_hours_ahead=1)
    report = env["service"].cancel_booking("u1", now=NOW)
    assert report["status"] == "too_late"
    assert report["cancelled"] == []
    assert env["router"].bookings.get_by_user("u1")[0]["status"] == "booked"


def test_multiple_upcoming_never_guesses(env):
    _book(env["service"], env["host"]["id"], start_hours_ahead=30)
    _book(env["service"], env["host"]["id"], start_hours_ahead=60)
    report = env["service"].cancel_booking("u1", now=NOW)
    assert report["status"] == "needs_choice"
    assert len(report["candidates"]) == 2
    assert env["service"].get_upcoming_bookings("u1", now=NOW) != []  # 一单都没取消


def test_batch_cancel_by_ids(env):
    _book(env["service"], env["host"]["id"], start_hours_ahead=30)
    _book(env["service"], env["host"]["id"], start_hours_ahead=60)
    ids = [b["id"] for b in env["service"].get_upcoming_bookings("u1", now=NOW)]
    report = env["service"].cancel_booking("u1", booking_ids=ids, now=NOW)
    assert report["status"] == "ok"
    assert len(report["cancelled"]) == 2
    assert env["service"].get_upcoming_bookings("u1", now=NOW) == []


def test_cannot_cancel_someone_elses_booking(env):
    other = _book(env["service"], env["host"]["id"], user_id="u2")
    booking_id = env["router"].bookings.get_by_user("u2")[0]["id"]

    report = env["service"].cancel_booking("u1", booking_ids=[booking_id], now=NOW)
    assert report["status"] == "not_found"
    assert env["router"].bookings.get(booking_id)["status"] == "booked"
    assert env["router"].hosts.is_host_available(
        env["host"]["id"], other, other + timedelta(hours=2)
    ) is False


# ── 我的预约（跨会话） ───────────────────────────────────────────────────

def test_upcoming_is_read_from_the_database(env):
    _book(env["service"], env["host"]["id"], start_hours_ahead=30)
    _book(env["service"], env["host"]["id"], start_hours_ahead=60, game="卡卡颂")

    # 换一个 BookingService 实例（模拟另一个会话/进程），照样查得到
    fresh = BookingService(env["dsn"])
    upcoming = fresh.get_upcoming_bookings("u1", now=NOW)
    assert [b["game"] for b in upcoming] == ["血染钟楼", "卡卡颂"]
    assert upcoming[0]["start_time"] < upcoming[1]["start_time"]


def test_timestamps_share_one_timezone(env):
    """`created_at` 与 `cancelled_at` 必须同一口径（北京时间 naive）。

    模型默认值 `datetime.utcnow` 会差 8 小时 —— 同一条记录里两个时区，统计一晚就歪。
    """
    from datetime import datetime as _dt

    start = _book(env["service"], env["host"]["id"], start_hours_ahead=48)
    booking = env["router"].bookings.get_by_user("u1")[0]
    delta = abs((_dt.now() - booking["created_at"]).total_seconds())
    assert delta < 3600, f"created_at 不是本地时间：{booking['created_at']}"

    env["service"].cancel_booking("u1", [booking["id"]])
    after = env["router"].bookings.get_by_user("u1", include_cancelled=True)[0]
    assert abs((after["cancelled_at"] - after["created_at"]).total_seconds()) < 60
