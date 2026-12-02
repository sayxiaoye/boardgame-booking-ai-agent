"""测试公共夹具。

`draft_guard` 会判「草稿里的时间槽是不是已经过去了」。测试里用的是固定日期
（2026-11-28 15:00 之类），跑着跑着就变成"过去"了 —— 那样这套断言会随时间腐烂。

所以这里把守卫的时钟钉在一个固定时刻（早于所有测试数据里的日期），
需要别的时刻的用例自己 monkeypatch `agent_graph.nodes.guard._now` 即可。
"""

from __future__ import annotations

from datetime import datetime

import pytest

from agent_graph.nodes import guard as guard_mod
from config.time_config import time_config


@pytest.fixture(autouse=True)
def frozen_guard_clock(monkeypatch):
    fixed = datetime(2026, 11, 27, 9, 0, tzinfo=time_config.BEIJING_TZ)
    monkeypatch.setattr(guard_mod, "_now", lambda: fixed)
    return fixed


@pytest.fixture(autouse=True)
def _diagnostics_in_tmp(tmp_path, monkeypatch):
    """测试不许往开发库的 turn_diagnostics 里写。

    每个用例都跑一遍 end_turn，没有这个夹具，跑一次测试就往 data/ 里灌几十行脏数据。
    """
    from agent_graph import diagnostics

    monkeypatch.setattr(diagnostics, "DB_PATH", str(tmp_path / "turn_diagnostics.db"))
    return tmp_path
