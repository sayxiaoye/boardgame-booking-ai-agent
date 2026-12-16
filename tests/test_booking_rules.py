"""桌游预约规则：不调用大模型。"""

from pathlib import Path

from boardgame_booking.domain.booking.booking_database import BookingDatabase
from boardgame_booking.domain.booking.booking_processor import BookingProcessor
from boardgame_booking.domain.booking.host_finder import HostFinder
from boardgame_booking.services.game_catalog_service import GameCatalogService
from boardgame_booking.services.host_service import HostService


def _db_url(tmp_path: Path) -> str:
    return "sqlite:///" + (tmp_path / "booking.db").as_posix()


def _processor(tmp_path: Path) -> BookingProcessor:
    db_url = _db_url(tmp_path)
    from boardgame_booking.bootstrap.seed import seed_games, seed_hosts

    catalog = GameCatalogService(db_url)
    hosts = HostService(db_url)
    seed_games(catalog.db)
    seed_hosts(hosts.db)
    return BookingProcessor(catalog=catalog, host_service=hosts)


def _history() -> dict:
    return {
        "game": None,
        "game_id": None,
        "host_type": None,
        "player_count": None,
        "start_time": None,
        "duration": None,
        "duration_defaulted": False,
        "host_name": None,
        "preference": None,
    }


def test_player_count_out_of_range(tmp_path):
    processor = _processor(tmp_path)
    history = _history()
    finished = processor.update_history_from_data(history, {
        "game": "血染钟楼",
        "host_type": "专业主持人",
        "player_count": 2,
        "start_time": "2026-11-24 15:00",
    })
    assert finished is False
    assert "player_count" in history["invalid_fields"]
    assert "不在范围内" in history["clarify_question"]


def test_host_type_not_allowed(tmp_path):
    processor = _processor(tmp_path)
    history = _history()
    finished = processor.update_history_from_data(history, {
        "game": "卡卡颂",
        "host_type": "pro_host",
        "player_count": 3,
        "start_time": "2026-11-24 15:00",
    })
    assert finished is False
    assert "host_type" in history["invalid_fields"]


def test_kids_game_rejects_pro_host(tmp_path):
    processor = _processor(tmp_path)
    history = _history()
    finished = processor.update_history_from_data(history, {
        "game": "恐龙小镇",
        "host_type": "专业主持人",
        "player_count": 3,
        "start_time": "2026-11-24 15:00",
    })
    assert finished is False
    assert "host_type" in history["invalid_fields"]


def test_needs_host_rejects_self_play(tmp_path):
    processor = _processor(tmp_path)
    history = _history()
    finished = processor.update_history_from_data(history, {
        "game": "血染钟楼",
        "host_type": "自助",
        "player_count": 8,
        "start_time": "2026-11-24 15:00",
    })
    assert finished is False
    assert "不能自助" in history["clarify_question"]


def test_self_play_completes_without_host_and_uses_catalog_duration(tmp_path):
    processor = _processor(tmp_path)
    history = _history()
    finished = processor.update_history_from_data(history, {
        "game": "卡卡颂",
        "host_type": "自己玩",
        "player_count": "3人",
        "start_time": "2026-11-24 15:00",
    })
    assert finished is True
    assert history["host_type"] == "self_play"
    assert history["duration"] == "45分钟"
    assert history["duration_defaulted"] is True
    assert processor.requires_host(history) is False


def test_named_host_infers_single_host_type(tmp_path):
    processor = _processor(tmp_path)
    history = _history()
    finished = processor.update_history_from_data(history, {
        "game": "血染钟楼",
        "host_name": "陈屿",
        "player_count": 8,
        "start_time": "2026-11-24 15:00",
    })
    assert finished is True
    assert history["host_type"] == "pro_host"
    assert history["duration"] == "90分钟"


def test_self_play_save_does_not_occupy_host(tmp_path):
    """落单走 BookingDatabase（图的 commit_write 同源），自助不占档。"""
    from datetime import datetime

    db_url = _db_url(tmp_path)
    from boardgame_booking.bootstrap.seed import seed_hosts
    seed_hosts(HostService(db_url).db)
    database = BookingDatabase(user_id=None, db_path=db_url)
    draft = {
        "game": "卡卡颂",
        "host_type": "self_play",
        "player_count": 4,
        "start_time": "2026-11-24 15:00",
        "duration": "45分钟",
    }
    ok = database.save_booking(
        None,
        datetime(2026, 11, 24, 15, 0),
        datetime(2026, 11, 24, 15, 45),
        draft,
        "conv-rules",
    )
    assert ok
    schedules = HostService(db_url).get_host_schedules(
        HostService(db_url).get_host_by_name("陈屿")["id"],
        datetime(2026, 11, 24),
    )
    assert schedules == []


def test_host_type_filter_stays_inside_same_type():
    finder = HostFinder()
    hosts = [
        {"id": 1, "name": "陈屿", "host_types": ["pro_host"]},
        {"id": 2, "name": "苏晚", "host_types": ["staff_guide"]},
    ]
    matched = finder.filter_hosts_by_type(hosts, "pro_host")
    assert [host["name"] for host in matched] == ["陈屿"]
