"""进程级服务实例：一个服务一个对象，全部共用一个 router。

为什么不让 domain 自己 `HostService()`：

- 每次 new 都带着一个 router（以前是一个 engine + 一次建表检查）；
- domain 依赖的是具体类，测试里无处插入替身。

这里把它们收成"按名字取一个"的入口。要换实现、要注入假对象，
改这一个文件（或测试里 `provider.reset()` 后 monkeypatch）就够了。

注意：**这个模块不持有状态，实例缓存在函数上**；`reset()` 给测试用。
"""

from functools import lru_cache

from boardgame_booking.db.db_router import DEFAULT_DSN
from boardgame_booking.services.booking_service import BookingService
from boardgame_booking.services.conversation_service import ConversationService
from boardgame_booking.services.game_catalog_service import GameCatalogService
from boardgame_booking.services.host_service import HostService
from boardgame_booking.services.knowledge_service import KnowledgeService
from boardgame_booking.services.user_behavior_service import UserBehaviorService


@lru_cache(maxsize=None)
def host(db_path: str = DEFAULT_DSN) -> HostService:
    return HostService(db_path)


@lru_cache(maxsize=None)
def game_catalog(db_path: str = DEFAULT_DSN) -> GameCatalogService:
    return GameCatalogService(db_path)


@lru_cache(maxsize=None)
def booking(db_path: str = DEFAULT_DSN) -> BookingService:
    return BookingService(db_path)


@lru_cache(maxsize=None)
def knowledge(db_path: str = DEFAULT_DSN) -> KnowledgeService:
    return KnowledgeService(db_path)


@lru_cache(maxsize=None)
def user_behavior(db_path: str = DEFAULT_DSN) -> UserBehaviorService:
    return UserBehaviorService(db_path)


@lru_cache(maxsize=None)
def conversation(db_path: str = DEFAULT_DSN) -> ConversationService:
    return ConversationService(db_path)


def reset() -> None:
    """丢掉落缓存（测试用：换库 / 换替身后重新取）。"""
    for factory in (host, game_catalog, booking, knowledge, user_behavior, conversation):
        factory.cache_clear()
