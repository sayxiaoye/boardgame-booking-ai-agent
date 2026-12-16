"""游戏目录种子数据（**只在空表时**由 `bootstrap.seed_all()` 写入）。

上线后改游戏目录请在管理页改数据库；改这个文件对已有数据库**不生效**。
纯数据，不许写逻辑。
"""

from boardgame_booking.config.host_types import HostType

GAMES = [
    {
        "name": "血染钟楼",
        "min_players": 5,
        "max_players": 12,
        "duration_min": 90,
        "needs_host": True,
        "allowed_host_types": [HostType.PRO_HOST.value],
    },
    {
        "name": "卡卡颂",
        "min_players": 2,
        "max_players": 5,
        "duration_min": 45,
        "needs_host": False,
        "allowed_host_types": [HostType.SELF_PLAY.value, HostType.STAFF_GUIDE.value],
    },
    {
        "name": "晴日岛",
        "min_players": 2,
        "max_players": 4,
        "duration_min": 60,
        "needs_host": False,
        "allowed_host_types": [HostType.SELF_PLAY.value, HostType.STAFF_GUIDE.value, HostType.PRO_HOST.value],
    },
    {
        "name": "阿瓦隆",
        "min_players": 5,
        "max_players": 10,
        "duration_min": 45,
        "needs_host": True,
        "allowed_host_types": [HostType.PRO_HOST.value, HostType.STAFF_GUIDE.value],
    },
    {
        "name": "璀璨宝石",
        "min_players": 2,
        "max_players": 4,
        "duration_min": 30,
        "needs_host": False,
        "allowed_host_types": [HostType.SELF_PLAY.value, HostType.STAFF_GUIDE.value],
    },
    {
        "name": "恐龙小镇",
        "min_players": 2,
        "max_players": 5,
        "duration_min": 40,
        "needs_host": True,
        "allowed_host_types": [HostType.KIDS_HOST.value],
    },
]
