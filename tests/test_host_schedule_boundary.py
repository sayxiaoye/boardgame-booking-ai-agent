"""`get_host_schedules(host_id, date)` 的"当天"边界 —— 回归测试。

**曾经漏掉的**：条件写成「整段完全落在当天」——

    start_time >= 当天零点  AND  end_time < 次日零点

于是 22:00–24:00 的档期（`end_time` 正好等于次日 00:00）被严格 `<` 排除；
跨零点的档期（23:00–01:00）两天都看不见。

**现在**：按「与当天区间 `[00:00, 次日 00:00)` 有交集」判定：

    start_time < 次日零点  AND  end_time > 当天零点

这里的时间全部**写死**，跟跑测试的钟点无关（旧 bug 是白天绿、晚上 10 点红）。
"""

from __future__ import annotations

from datetime import datetime

import pytest

from boardgame_booking.bootstrap.seed import seed_hosts
from boardgame_booking.db.db_router import close_shared, shared_router
from boardgame_booking.services.host_service import HostService

DAY = datetime(2026, 12, 17)
NEXT_DAY = datetime(2026, 12, 18)


@pytest.fixture
def repo(tmp_path):
    dsn = "sqlite:///" + (tmp_path / "s.db").as_posix()
    router = shared_router(dsn)
    seed_hosts(router)
    host_id = HostService(dsn).get_host_by_name("陈屿")["id"]
    yield router.hosts, host_id
    close_shared()


def _starts(repo, host_id, day):
    return sorted(s["start_time"] for s in repo.get_host_schedules(host_id, day))


def test_a_slot_ending_at_midnight_belongs_to_that_day(repo):
    """22:00–24:00：`end_time` == 次日零点 —— 它就是 12-17 的档期。"""
    hosts, host_id = repo
    hosts.add_schedule(host_id, datetime(2026, 12, 17, 22, 0), datetime(2026, 12, 18, 0, 0), "busy")

    assert _starts(hosts, host_id, DAY) == [datetime(2026, 12, 17, 22, 0)]
    assert _starts(hosts, host_id, NEXT_DAY) == [], "它不占 12-18"


def test_a_slot_crossing_midnight_shows_on_both_days(repo):
    """23:00–01:00 跨了零点 —— 两天都该看到它。"""
    hosts, host_id = repo
    hosts.add_schedule(host_id, datetime(2026, 12, 17, 23, 0), datetime(2026, 12, 18, 1, 0), "busy")

    assert _starts(hosts, host_id, DAY) == [datetime(2026, 12, 17, 23, 0)]
    assert _starts(hosts, host_id, NEXT_DAY) == [datetime(2026, 12, 17, 23, 0)]


def test_a_slot_starting_at_midnight_belongs_to_the_next_day(repo):
    """00:00–02:00 从零点整开始 —— 只属于后一天，不算前一天。"""
    hosts, host_id = repo
    hosts.add_schedule(host_id, datetime(2026, 12, 18, 0, 0), datetime(2026, 12, 18, 2, 0), "busy")

    assert _starts(hosts, host_id, DAY) == []
    assert _starts(hosts, host_id, NEXT_DAY) == [datetime(2026, 12, 18, 0, 0)]


def test_a_slot_ending_at_midnight_does_not_leak_into_the_next_day(repo):
    """12-17 22:00–24:00 不能因为在 12-18 查而漏进来（01 版会两边算）。"""
    hosts, host_id = repo
    hosts.add_schedule(host_id, datetime(2026, 12, 17, 20, 0), datetime(2026, 12, 18, 0, 0), "busy")
    hosts.add_schedule(host_id, datetime(2026, 12, 18, 0, 0), datetime(2026, 12, 18, 2, 0), "busy")

    assert _starts(hosts, host_id, DAY) == [datetime(2026, 12, 17, 20, 0)]
    assert _starts(hosts, host_id, NEXT_DAY) == [datetime(2026, 12, 18, 0, 0)]
