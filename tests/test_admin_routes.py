"""`/admin` 两个页面已经删除 —— 别再把它们加回来。

`/admin` 和 `/admin/database` 渲染的模板（`admin_dashboard.html`、`database_admin.html`）
**在 git 历史里从来没有存在过**：路由从写下那天起就是 500，而且没有任何页面链接到它们。
与其补两个没人用的页面，不如让它们不存在 —— 现在访问是 404。

真要做后台面板，那是新功能（要设计、要权限），不是修一个坏链接。
"""

from __future__ import annotations


def test_admin_pages_are_not_exposed():
    from boardgame_booking.main import app

    paths = {getattr(route, "path", "") for route in app.routes}
    assert "/admin" not in paths
    assert "/admin/database" not in paths
