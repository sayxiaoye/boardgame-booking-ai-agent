"""启动期种子：把 `config/seed_*.py` 里的数据写进空表。

**职责边界**（这是 C 方案的核心）：
- 数据在 `config/seed_*.py`
- 执行（写库）在这里，只在**启动期**调用
- `services/` 只做 I/O，读路径**不写库**（CQS）

语义：
- **只在空表时写**。已有数据就跳过 —— 上线后改运营数据请在管理页改库，
  改种子文件对已有数据库不生效。
- 幂等：跑多少次结果一样（第二次开始什么都不做）。
- 失败要响：校验不过直接抛，不让服务带着半份数据起来。
"""

from __future__ import annotations

import logging
from typing import Any

from boardgame_booking.config.host_types import HOST_TYPE_LABELS
from boardgame_booking.config.seed_games import GAMES
from boardgame_booking.config.seed_hosts import HOSTS
from boardgame_booking.config.seed_knowledge import KNOWLEDGE

logger = logging.getLogger(__name__)


def _known_host_type(value: str) -> bool:
    return value in HOST_TYPE_LABELS


def validate() -> None:
    """种子数据的业务约束。错了就在启动时炸，别等运行期出怪结果。"""
    if not HOSTS:
        raise ValueError("主持人种子为空")
    if not GAMES:
        raise ValueError("游戏种子为空")
    if not KNOWLEDGE:
        raise ValueError("知识种子为空")

    names = [h["name"] for h in HOSTS]
    if len(names) != len(set(names)):
        raise ValueError(f"主持人重名：{names}")
    for host in HOSTS:
        if not host.get("name"):
            raise ValueError("主持人缺 name")
        if host.get("gender") not in ("男", "女"):
            raise ValueError(f"{host['name']} 的性别不合法：{host.get('gender')!r}")
        for host_type in host.get("host_types") or []:
            if not _known_host_type(host_type):
                raise ValueError(f"{host['name']} 的主持类型未知：{host_type}")

    game_names = [g["name"] for g in GAMES]
    if len(game_names) != len(set(game_names)):
        raise ValueError(f"游戏重名：{game_names}")
    for game in GAMES:
        if not (1 <= game["min_players"] <= game["max_players"]):
            raise ValueError(f"{game['name']} 的人数区间不合法：{game['min_players']}–{game['max_players']}")
        if game["duration_min"] <= 0:
            raise ValueError(f"{game['name']} 的时长不合法：{game['duration_min']}")
        for host_type in game.get("allowed_host_types") or []:
            if not _known_host_type(host_type):
                raise ValueError(f"{game['name']} 的主持类型未知：{host_type}")

    for doc in KNOWLEDGE:
        if not (doc.get("content") or "").strip():
            raise ValueError("知识条目缺 content")
        if not (doc.get("category") or "").strip():
            raise ValueError("知识条目缺 category")
        if not isinstance(doc.get("keywords"), list):
            raise ValueError(f"知识条目的 keywords 必须是列表：{doc.get('category')}")


def seed_hosts(db: Any) -> int:
    """写主持人。返回实际写入条数（0 = 库里已有数据）。"""
    if db.hosts.get_all_hosts():
        return 0
    for host in HOSTS:
        db.hosts.add_host(
            name=host["name"],
            host_types=host["host_types"],
            specialty=host["specialty"],
            gender=host["gender"],
        )
    logger.info("主持人种子已写入：%s 位", len(HOSTS))
    return len(HOSTS)


def seed_games(db: Any) -> int:
    """写游戏目录。返回实际写入条数（0 = 库里已有数据）。"""
    if db.games.get_all_games():
        return 0
    for game in GAMES:
        db.games.add_game(**game)
    logger.info("游戏目录种子已写入：%s 款", len(GAMES))
    return len(GAMES)


async def seed_knowledge(service: Any) -> int:
    """写知识库。返回实际写入条数（0 = 库里已有数据）。

    走服务自己的 `add_document`：它负责生成向量、清索引代次 —— 直接写仓储会绕开这两步。
    """
    if service.db.get_all_documents():
        return 0
    written = 0
    for doc in KNOWLEDGE:
        ok = await service.add_document(
            content=doc["content"],
            category=doc["category"],
            keywords=doc["keywords"],
        )
        if not ok:
            raise RuntimeError(f"知识种子写入失败：{doc['category']}")
        written += 1
    logger.info("知识种子已写入：%s 条", written)
    return written


async def seed_all() -> None:
    """启动期唯一入口：校验 → 写主持人/游戏 → 写知识。

    日志只在**真的写了**的时候打 info；已有数据时降到 debug ——
    否则每次启动都喊一句"写入种子数据"，实际什么都没做，日志会骗人。
    """
    from boardgame_booking.services import provider

    validate()
    db = provider.host().db
    written = seed_hosts(db) + seed_games(db) + await seed_knowledge(provider.knowledge())
    if written:
        logger.info("种子数据写入完成：共 %s 条（空表首次启动）", written)
    else:
        logger.debug("种子数据已存在，跳过")
