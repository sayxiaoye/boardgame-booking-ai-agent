from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional
from datetime import datetime


class BaseHostRepository(ABC):
    """主持人数据访问抽象接口"""

    @abstractmethod
    def add_host(self, name: str, host_types: Optional[List[str]] = None, specialty: Optional[str] = None, gender: Optional[str] = None) -> int:
        """添加主持人"""
        pass

    @abstractmethod
    def get_host_by_id(self, host_id: int) -> Optional[Dict[str, Any]]:
        """根据ID获取主持人信息"""
        pass

    @abstractmethod
    def get_host_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        """根据姓名获取主持人信息"""
        pass

    @abstractmethod
    def get_all_hosts(self) -> List[Dict[str, Any]]:
        """获取所有主持人"""
        pass

    @abstractmethod
    def get_all_specialties(self) -> List[str]:
        """获取所有主持人的专长"""
        pass

    @abstractmethod
    def update_host(self, host_id: int, **updates) -> bool:
        """更新主持人信息"""
        pass

    @abstractmethod
    def delete_host(self, host_id: int) -> bool:
        """删除主持人"""
        pass

    @abstractmethod
    def get_hosts_by_type(self, host_type: str) -> List[Dict[str, Any]]:
        """根据主持类型获取主持人"""
        pass


class BaseGameRepository(ABC):
    """桌游目录数据访问抽象接口"""

    @abstractmethod
    def add_game(self, name: str, min_players: int, max_players: int, duration_min: int,
                 needs_host: bool, allowed_host_types: List[str]) -> int:
        """添加游戏"""
        pass

    @abstractmethod
    def get_all_games(self) -> List[Dict[str, Any]]:
        """获取全部游戏"""
        pass

    @abstractmethod
    def get_game_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        """按名称获取游戏"""
        pass


class BaseScheduleRepository(ABC):
    """主持人排班数据访问抽象接口"""

    @abstractmethod
    def add_schedule(self, host_id: int, start_time: datetime, end_time: datetime,
                    status: str, booking_id: Optional[int] = None) -> int:
        """添加排班"""
        pass

    @abstractmethod
    def get_host_schedules(self, host_id: int, date: datetime) -> List[Dict[str, Any]]:
        """获取主持人指定日期的排班"""
        pass

    @abstractmethod
    def is_host_available(self, host_id: int, start_time: datetime, end_time: datetime) -> bool:
        """检查主持人时间段是否可用"""
        pass

    @abstractmethod
    def update_schedule_status(self, schedule_id: int, status: str, booking_id: Optional[int] = None) -> bool:
        """更新排班状态"""
        pass

    @abstractmethod
    def delete_schedule(self, schedule_id: int) -> bool:
        """删除排班"""
        pass


class BaseKnowledgeRepository(ABC):
    """
    知识库数据访问抽象接口
    
    定义知识库相关的所有数据操作方法
    """
    
    @abstractmethod
    def add_document(self, content: str, category: str, keywords: Optional[List[str]] = None, 
                    embedding: Optional[List[float]] = None) -> int:
        """添加知识文档"""
        pass
    
    @abstractmethod
    def get_document(self, doc_id: int) -> Optional[Dict[str, Any]]:
        """获取指定文档"""
        pass
    
    @abstractmethod
    def get_all_documents(self, include_inactive: bool = False) -> List[Dict[str, Any]]:
        """获取所有文档"""
        pass
    
    @abstractmethod
    def update_document(self, doc_id: int, content: Optional[str] = None, category: Optional[str] = None, 
                       keywords: Optional[List[str]] = None, embedding: Optional[List[float]] = None) -> bool:
        """更新文档"""
        pass
    
    @abstractmethod
    def delete_document(self, doc_id: int, soft_delete: bool = True) -> bool:
        """删除文档（支持软删除）"""
        pass
    
    @abstractmethod
    def search_documents_by_category(self, category: str) -> List[Dict[str, Any]]:
        """按分类搜索文档"""
        pass
    
    @abstractmethod
    def search_documents_by_keywords(self, keywords: List[str]) -> List[Dict[str, Any]]:
        """按关键词搜索文档"""
        pass
    
    @abstractmethod
    def get_all_categories(self) -> List[str]:
        """获取所有分类"""
        pass
    
    @abstractmethod
    def get_documents_count(self) -> int:
        """获取文档总数"""
        pass


class BaseUserBehaviorRepository(ABC):
    """
    用户行为数据访问抽象接口
    
    定义用户行为分析相关的所有数据操作方法
    """
    
    @abstractmethod
    def record_behavior(self, user_id: str, action_type: str, action_data: Optional[Dict[str, Any]] = None,
                       host_id: Optional[int] = None, session_id: Optional[str] = None) -> int:
        """记录用户行为"""
        pass

    @abstractmethod
    def get_user_behaviors(self, user_id: str, action_type: Optional[str] = None, 
                          days_back: Optional[int] = None) -> List[Dict[str, Any]]:
        """获取用户行为历史"""
        pass

    @abstractmethod
    def update_user_preference(self, user_id: str, preference_type: str, preference_value: str) -> bool:
        """更新用户偏好"""
        pass

    @abstractmethod
    def get_user_preferences(self, user_id: str, preference_type: Optional[str] = None) -> List[Dict[str, Any]]:
        """获取用户偏好"""
        pass

    @abstractmethod
    def create_recommendation(self, user_id: str, recommendation_type: str, content: str,
                            host_id: Optional[int] = None) -> int:
        """创建推荐"""
        pass

    @abstractmethod
    def get_pending_recommendations(self, user_id: str) -> List[Dict[str, Any]]:
        """获取待发送的推荐"""
        pass

    @abstractmethod
    def mark_recommendation_sent(self, recommendation_id: int) -> bool:
        """标记推荐为已发送"""
        pass

    @abstractmethod
    def get_user_statistics(self, user_id: str, days_back: int = 30) -> Dict[str, Any]:
        """获取用户统计信息"""
        pass
