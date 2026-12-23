"""排班接口只展示"被预约占用"的档期 —— 已取消的不出现。

为什么单独一条：`cancelled` 行要留在库里（审计/追溯），但展示层必须过滤掉。
否则用户会看到"取消了、时间却没放出来"的排班，与本轮取消功能的承诺直接矛盾。
"""

from __future__ import annotations

from datetime import datetime

from boardgame_booking.services.host_service import HostService


def _admin_client(app_client, monkeypatch, username="host-admin"):
    """管理接口需要管理员；用完整 app 的 session + 临时用户库拿管理员会话。"""
    monkeypatch.setenv("ADMIN_USERNAMES", username)
    registered = app_client.post(
        "/api/auth/register",
        json={"username": username, "password": "long-enough", "display_name": "排班管理员"},
    )
    assert registered.status_code == 200
    return app_client


def test_cancelled_schedules_are_not_listed(monkeypatch, app_client):
    monkeypatch.setattr(
        HostService, "get_host_by_id",
        lambda self, host_id: {"id": host_id, "name": "陈屿", "gender": "男",
                               "host_types": ["pro_host"], "specialty": ""},
    )
    monkeypatch.setattr(
        HostService, "get_host_schedules",
        lambda self, host_id, day: [
            {"id": 1, "host_id": host_id, "start_time": datetime(2026, 12, 13, 15, 0),
             "end_time": datetime(2026, 12, 13, 16, 30), "status": "busy", "booking_id": 9},
            {"id": 2, "host_id": host_id, "start_time": datetime(2026, 12, 13, 17, 0),
             "end_time": datetime(2026, 12, 13, 18, 0), "status": "cancelled", "booking_id": 10},
        ],
    )

    resp = _admin_client(app_client, monkeypatch).get("/api/hosts/1/schedule")
    assert resp.status_code == 200
    rows = resp.json()
    assert [r["id"] for r in rows] == [1], f"已取消的档期不该出现：{rows}"
    assert rows[0]["status"] == "busy"
