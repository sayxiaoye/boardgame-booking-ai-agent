"""写预约要写真的：预约单号不是时间戳，自助场次也不是"什么都不记"。

对应待办 2026/12/09_21:22:45 的 ②。原来：

    if host_id in (None, "", "None"):
        return True                                   # 只打了行日志
    booking_id = int(time.time() * 1000)              # 伪单号：毫秒时间戳
    host_repo.add_schedule(..., booking_id=booking_id)

两个问题：单号在库里对不上任何一行；同一毫秒两单会撞。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from boardgame_booking.db.db_router import close_shared
from boardgame_booking.services.booking_service import BookingService
from boardgame_booking.services.host_service import HostService
from boardgame_booking.services.user_behavior_service import UserBehaviorService


def _service(tmp_path: Path) -> BookingService:
    url = "sqlite:///" + (tmp_path / "b.db").as_posix()
    svc = BookingService(url)
    svc.host_repo.session_manager  # 触发建库
    return svc


def test_booking_id_is_the_schedule_row(tmp_path: Path):
    url = "sqlite:///" + (tmp_path / "b.db").as_posix()
    from boardgame_booking.bootstrap.seed import seed_hosts

    host_service = HostService(url)
    seed_hosts(host_service.db)
    host = host_service.get_host_by_name("陈屿")

    svc = BookingService(url)
    ok = svc.save_booking(
        host["id"],
        datetime(2026, 12, 20, 15, 0),
        datetime(2026, 12, 20, 17, 0),
        {"game": "卡卡颂", "host_type": "pro_host", "player_count": 4},
    )
    assert ok

    schedules = svc.get_host_schedules(host["id"], datetime(2026, 12, 20))
    busy = [s for s in schedules if s["status"] == "busy"]
    assert len(busy) == 1
    assert busy[0]["booking_id"] == busy[0]["id"], "预约单号应当就是档期行 id"
    assert busy[0]["booking_id"] < 10**10, "不是毫秒时间戳那种伪单号"
    close_shared()


def test_self_play_writes_no_schedule_but_records_the_booking(tmp_path: Path):
    """自助不占档期 —— 但"这单存在过"必须留痕，否则查询/推荐全瞎。"""
    url = "sqlite:///" + (tmp_path / "b.db").as_posix()
    from boardgame_booking.domain.booking.booking_database import BookingDatabase

    database = BookingDatabase(user_id="77", db_path=url)
    ok = database.save_booking(
        None,
        datetime(2026, 12, 21, 10, 0),
        datetime(2026, 12, 21, 12, 0),
        {"game": "璀璨宝石", "host_type": "self", "player_count": 3},
        "s2",
    )
    assert ok

    # 不占任何主持人档期
    from boardgame_booking.db.db_router import shared_router

    router = shared_router(url)
    assert router.hosts.get_all_hosts() == [] or all(
        router.hosts.get_host_schedules(h["id"], datetime(2026, 12, 21)) == []
        for h in router.hosts.get_all_hosts()
    )

    # 行为表里只有一条**指针**（瘦身后不再抄一份预约事实）
    bookings = router.bookings.get_by_user("77")
    assert len(bookings) == 1
    behaviors = UserBehaviorService(url).get_user_behaviors("77", action_type="booking")
    assert len(behaviors) == 1
    assert behaviors[0]["action_data"] == {"booking_id": bookings[0]["id"]}
    assert behaviors[0]["host_id"] is None, "行为行不再抄 host_id（bookings 里有）"
    assert behaviors[0]["conversation_id"] == "s2"
    close_shared()
