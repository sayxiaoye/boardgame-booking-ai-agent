from .base import SessionManager
from boardgame_booking.config.paths import DEFAULT_DSN
from .repositories import (
    BookingRepository, ConversationRepository, GameRepository, HostRepository, KnowledgeRepository,
    UserBehaviorRepository, UserRepository,
)
from typing import Optional


class DatabaseRouter:
    """
    数据库路由器
    
    职责：
    1. 管理数据库连接和会话
    2. 提供统一的数据访问入口
    3. 协调各个Repository的操作
    """
    
    def __init__(self, db_path: str = DEFAULT_DSN):
        """
        初始化数据库路由器
        
        Args:
            db_path: 数据库连接路径
        """
        self.session_manager = SessionManager(db_path)
        
        self.host_repo = HostRepository(self.session_manager)
        self.game_repo = GameRepository(self.session_manager)
        self.knowledge_repo = KnowledgeRepository(self.session_manager)
        self.user_behavior_repo = UserBehaviorRepository(self.session_manager)
        self.user_repo = UserRepository(self.session_manager)
        self.booking_repo = BookingRepository(self.session_manager)
        self.conversation_repo = ConversationRepository(self.session_manager)

    @property
    def bookings(self) -> BookingRepository:
        """获取预约事实仓库"""
        return self.booking_repo

    @property
    def hosts(self) -> HostRepository:
        """获取主持人数据仓库"""
        return self.host_repo

    @property
    def games(self) -> GameRepository:
        """获取游戏目录数据仓库"""
        return self.game_repo

    @property
    def knowledge(self) -> KnowledgeRepository:
        """获取知识库数据仓库"""
        return self.knowledge_repo

    @property
    def users(self) -> UserRepository:
        """获取用户账号仓库"""
        return self.user_repo

    @property
    def user_behavior(self) -> UserBehaviorRepository:
        """获取用户行为数据仓库"""
        return self.user_behavior_repo

    @property
    def conversations(self) -> ConversationRepository:
        """获取会话目录/消息仓库"""
        return self.conversation_repo

    def close(self):
        """关闭数据库连接"""
        self.session_manager.close()


# 为了兼容性，保留原有的类名
class HostDBRouter:
    """主持人数据库路由器（兼容性类）"""

    def __init__(self, db_type='local', **kwargs):
        self.db_router = DatabaseRouter(**kwargs)
        self.host_repo = self.db_router.hosts

    def add_host(self, name, host_types=None, specialty=None, gender=None) -> int:
        return self.host_repo.add_host(name, host_types, specialty, gender)

    def get_host_by_name(self, name: str):
        return self.host_repo.get_host_by_name(name)

    def get_host_by_id(self, host_id: int):
        return self.host_repo.get_host_by_id(host_id)

    def get_all_hosts(self):
        return self.host_repo.get_all_hosts()

    def get_all_specialties(self):
        return self.host_repo.get_all_specialties()

    def get_hosts_by_type(self, host_type: str):
        return self.host_repo.get_hosts_by_type(host_type)

    def add_schedule(self, host_id: int, start_time, end_time, status, booking_id=None) -> int:
        return self.host_repo.add_schedule(host_id, start_time, end_time, status, booking_id)

    def get_host_schedules(self, host_id: int, date):
        return self.host_repo.get_host_schedules(host_id, date)

    def is_host_available(self, host_id: int, start_time, end_time) -> bool:
        return self.host_repo.is_host_available(host_id, start_time, end_time)


class KnowledgeDBRouter:
    """
    知识库数据库路由器（兼容性类）
    
    为保持向后兼容，继续支持原有的接口
    """
    
    def __init__(self, db_type='local', **kwargs):
        self.db_router = DatabaseRouter(**kwargs)
        self.knowledge_repo = self.db_router.knowledge

    def add_document(self, content: str, category: str, keywords=None, embedding=None) -> int:
        return self.knowledge_repo.add_document(content, category, keywords, embedding)

    def get_document(self, doc_id: int):
        return self.knowledge_repo.get_document(doc_id)

    def get_all_documents(self, include_inactive: bool = False):
        return self.knowledge_repo.get_all_documents(include_inactive)

    def update_document(self, doc_id: int, content=None, category=None, keywords=None, embedding=None) -> bool:
        return self.knowledge_repo.update_document(doc_id, content, category, keywords, embedding)

    def delete_document(self, doc_id: int, soft_delete: bool = True) -> bool:
        return self.knowledge_repo.delete_document(doc_id, soft_delete)

    def search_documents_by_category(self, category: str):
        return self.knowledge_repo.search_documents_by_category(category)

    def search_documents_by_keywords(self, keywords):
        return self.knowledge_repo.search_documents_by_keywords(keywords)

    def get_all_categories(self):
        return self.knowledge_repo.get_all_categories()

    def get_documents_count(self) -> int:
        return self.knowledge_repo.get_documents_count()


# ---------------------------------------------------------------------------
# 进程级共享 router：一个进程一个 engine。
#
# 背景：24 处 `XxxService()` 以前各自 `DatabaseRouter()` → `create_engine` +
# `create_all` + `PRAGMA table_info`。一次咨询/一次请求都在做 DDL 检查。
# 现在所有服务默认从这里取；按 dsn 区分，测试用临时库仍然各自独立。
# ---------------------------------------------------------------------------
import threading

# 默认 DSN 来自 `config.paths.DEFAULT_DSN`（绝对路径；cwd 无关）。

_shared: dict[str, "DatabaseRouter"] = {}
_shared_lock = threading.Lock()


def shared_router(db_path: str = DEFAULT_DSN) -> "DatabaseRouter":
    """取这个进程里共享的 router（懒建一次）。"""
    with _shared_lock:
        router = _shared.get(db_path)
        if router is None:
            router = DatabaseRouter(db_path)
            _shared[db_path] = router
        return router


def close_shared() -> None:
    """关闭并丢弃所有共享 router（进程退出 / 测试收尾用）。"""
    with _shared_lock:
        for router in _shared.values():
            try:
                router.close()
            except Exception:
                pass
        _shared.clear()
