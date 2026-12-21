"""
Repositories Module

数据访问对象模块，包含：
- 主持人数据仓库
- 游戏目录数据仓库
- 知识库数据仓库
- 用户行为数据仓库
"""

from .host_repository import HostRepository
from .booking_repository import BookingRepository
from .conversation_repository import ConversationRepository
from .game_repository import GameRepository
from .knowledge_repository import KnowledgeRepository
from .user_behavior_repository import UserBehaviorRepository
from .user_repository import UserRepository

__all__ = [
    "HostRepository",
    "BookingRepository",
    "ConversationRepository",
    "GameRepository",
    "KnowledgeRepository",
    "UserBehaviorRepository",
    "UserRepository",
]
