"""
业务服务层模块

包含：
- 知识库服务
- 主持人服务
- 游戏目录服务
- 预约服务
- 用户行为服务
- 推荐调度服务
- 文本嵌入工具
"""

from .text_embedding import (
    embed_input,
    find_best_match_indices,
    save_host_embeddings,
    load_host_embeddings
)
from .knowledge_service import KnowledgeService
from .host_service import HostService
from .game_catalog_service import GameCatalogService
from .appointment_service import AppointmentService
from .user_behavior_service import UserBehaviorService

__all__ = [
    'embed_input',
    'find_best_match_indices',
    'save_host_embeddings',
    'load_host_embeddings',
    'KnowledgeService',
    'HostService',
    'GameCatalogService',
    'AppointmentService',
    'UserBehaviorService',
]
