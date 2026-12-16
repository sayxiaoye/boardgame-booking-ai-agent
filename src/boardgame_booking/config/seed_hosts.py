"""主持人种子数据（**只在空表时**由 `bootstrap.seed_all()` 写入）。

上线后改主持人请在管理页改数据库；改这个文件对已有数据库**不生效**。
纯数据，不许写逻辑（守卫：`tests/test_bootstrap.py::test_seed_modules_hold_only_literals`）。
"""

from boardgame_booking.config.host_types import HostType

HOSTS = [
    {
        "name": "陈屿",
        "gender": "男",
        "host_types": [HostType.PRO_HOST.value],
        "specialty": "擅长社交推理与剧本杀控场，规则讲解清晰，适合血染钟楼、阿瓦隆等重策略局",
    },
    {
        "name": "林可",
        "gender": "女",
        "host_types": [HostType.PRO_HOST.value],
        "specialty": "擅长社交推理与剧本杀控场，规则讲解清晰，适合重策略和阵营对抗局",
    },
    {
        "name": "周宁",
        "gender": "男",
        "host_types": [HostType.STAFF_GUIDE.value, HostType.PRO_HOST.value],
        "specialty": "店员带玩经验丰富，适合卡卡颂、璀璨宝石等入门德式，节奏轻快",
    },
    {
        "name": "苏晚",
        "gender": "女",
        "host_types": [HostType.STAFF_GUIDE.value],
        "specialty": "擅长聚会类和轻策略，能带新手快速开局，语气活泼",
    },
    {
        "name": "何安",
        "gender": "男",
        "host_types": [HostType.KIDS_HOST.value],
        "specialty": "少儿向主持，擅长恐龙小镇等儿童桌游，节奏慢、规则口语化",
    },
    {
        "name": "赵朗",
        "gender": "男",
        "host_types": [HostType.KIDS_HOST.value, HostType.STAFF_GUIDE.value],
        "specialty": "少儿与家庭局都能带，耐心讲解，适合亲子",
    },
    {
        "name": "马哲",
        "gender": "男",
        "host_types": [HostType.PRO_HOST.value, HostType.STAFF_GUIDE.value],
        "specialty": "策略德式与阵营游戏都能控场，适合中等复杂度",
    },
    {
        "name": "许清",
        "gender": "女",
        "host_types": [HostType.STAFF_GUIDE.value],
        "specialty": "聚会破冰和轻量桌游，适合朋友局的轻度带领",
    },
]
