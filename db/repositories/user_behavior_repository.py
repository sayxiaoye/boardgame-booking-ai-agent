from typing import List, Dict, Any, Optional
from datetime import datetime, timedelta
from ..base.interfaces import BaseUserBehaviorRepository
from ..base.session_manager import SessionManager
from ..models import UserBehavior, UserPreference, Host


class UserBehaviorRepository(BaseUserBehaviorRepository):
    """
    用户行为数据访问对象
    
    职责：
    1. 用户行为记录和查询
    2. 用户偏好管理
    3. 推荐系统数据支持
    4. 用户统计信息生成
    """
    
    def __init__(self, session_manager: SessionManager):
        """
        初始化用户行为数据仓库
        
        Args:
            session_manager: 会话管理器
        """
        self.session_manager = session_manager

    def record_behavior(self, user_id: str, action_type: str, action_data: Optional[Dict[str, Any]] = None, 
                       host_id: Optional[int] = None, conversation_id: Optional[str] = None) -> int:
        """
        记录用户行为
        
        Args:
            user_id: 用户ID
            action_type: 行为类型
            action_data: 行为数据
            host_id: 主持人ID
            conversation_id: 会话 id（一次对话一个）
            
        Returns:
            新创建的行为记录ID
        """
        with self.session_manager.session_scope() as session:
            behavior = UserBehavior(
                user_id=user_id,
                action_type=action_type,
                action_data=action_data,
                host_id=self._coerce_host_id(host_id),
                conversation_id=conversation_id
            )
            session.add(behavior)
            session.flush()
            return behavior.id

    def get_user_behaviors(self, user_id: str, action_type: Optional[str] = None, 
                          days_back: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        获取用户行为历史
        
        Args:
            user_id: 用户ID
            action_type: 行为类型过滤
            days_back: 查询多少天内的记录
            
        Returns:
            用户行为列表
        """
        with self.session_manager.session_scope() as session:
            query = session.query(UserBehavior).filter(UserBehavior.user_id == user_id)
            
            if action_type:
                query = query.filter(UserBehavior.action_type == action_type)
            
            if days_back:
                cutoff_date = datetime.utcnow() - timedelta(days=days_back)
                query = query.filter(UserBehavior.created_at >= cutoff_date)
            
            behaviors = query.order_by(UserBehavior.created_at.desc()).all()
            
            return [self._behavior_to_dict(behavior) for behavior in behaviors]

    def get_recent_behaviors(self, user_id: str, limit: int = 10) -> List[Dict[str, Any]]:
        """
        获取用户最近的行为记录
        
        Args:
            user_id: 用户ID
            limit: 返回记录数量限制
            
        Returns:
            最近的行为记录列表
        """
        with self.session_manager.session_scope() as session:
            behaviors = session.query(UserBehavior).filter(
                UserBehavior.user_id == user_id
            ).order_by(UserBehavior.created_at.desc()).limit(limit).all()
            
            return [self._behavior_to_dict(behavior) for behavior in behaviors]

    def update_user_preference(self, user_id: str, preference_type: str, preference_value: str) -> bool:
        """
        更新用户偏好
        
        Args:
            user_id: 用户ID
            preference_type: 偏好类型
            preference_value: 偏好值
            
        Returns:
            更新是否成功
        """
        with self.session_manager.session_scope() as session:
            # 查找现有偏好
            existing = session.query(UserPreference).filter(
                UserPreference.user_id == user_id,
                UserPreference.preference_type == preference_type,
                UserPreference.preference_value == preference_value
            ).first()
            
            if existing:
                # 增加置信度
                existing.confidence_score += 1
                existing.last_updated = datetime.utcnow()
            else:
                # 创建新偏好
                preference = UserPreference(
                    user_id=user_id,
                    preference_type=preference_type,
                    preference_value=preference_value,
                    confidence_score=1
                )
                session.add(preference)
            
            return True

    def get_user_preferences(self, user_id: str, preference_type: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        获取用户偏好
        
        Args:
            user_id: 用户ID
            preference_type: 偏好类型过滤
            
        Returns:
            用户偏好列表
        """
        with self.session_manager.session_scope() as session:
            query = session.query(UserPreference).filter(UserPreference.user_id == user_id)
            
            if preference_type:
                query = query.filter(UserPreference.preference_type == preference_type)
            
            preferences = query.order_by(UserPreference.confidence_score.desc()).all()
            
            return [self._preference_to_dict(preference) for preference in preferences]

    def delete_user_preference(self, user_id: str, preference_type: str) -> bool:
        """删除某类偏好。

        `preference_value` 是 NOT NULL，所以"清除偏好"不能写 None —— 必须删行。
        旧实现写 None，被数据库拒绝，`clear_all_preferences()` 一直是空操作。
        """
        with self.session_manager.session_scope() as session:
            deleted = (
                session.query(UserPreference)
                .filter(
                    UserPreference.user_id == user_id,
                    UserPreference.preference_type == preference_type,
                )
                .delete(synchronize_session=False)
            )
            return bool(deleted)

    def get_top_preferences(self, user_id: str, preference_type: str, limit: int = 5) -> List[Dict[str, Any]]:
        """
        获取用户特定类型的高置信度偏好
        
        Args:
            user_id: 用户ID
            preference_type: 偏好类型
            limit: 返回数量限制
            
        Returns:
            高置信度偏好列表
        """
        with self.session_manager.session_scope() as session:
            preferences = session.query(UserPreference).filter(
                UserPreference.user_id == user_id,
                UserPreference.preference_type == preference_type
            ).order_by(UserPreference.confidence_score.desc()).limit(limit).all()
            
            return [self._preference_to_dict(preference) for preference in preferences]

    def get_user_statistics(self, user_id: str, days_back: int = 30) -> Dict[str, Any]:
        """
        获取用户统计信息
        
        Args:
            user_id: 用户ID
            days_back: 统计天数
            
        Returns:
            用户统计信息字典
        """
        with self.session_manager.session_scope() as session:
            cutoff_date = datetime.utcnow() - timedelta(days=days_back)
            
            # 总行为数
            total_behaviors = session.query(UserBehavior).filter(
                UserBehavior.user_id == user_id,
                UserBehavior.created_at >= cutoff_date
            ).count()
            
            # 预约次数
            booking_count = session.query(UserBehavior).filter(
                UserBehavior.user_id == user_id,
                UserBehavior.action_type == "booking",
                UserBehavior.created_at >= cutoff_date
            ).count()
            
            # 咨询次数
            consultation_count = session.query(UserBehavior).filter(
                UserBehavior.user_id == user_id,
                UserBehavior.action_type == "consultation",
                UserBehavior.created_at >= cutoff_date
            ).count()
            
            # 最常预约的主持人
            from sqlalchemy import func
            favorite_host = session.query(
                UserBehavior.host_id,
                Host.name,
                func.count(UserBehavior.host_id).label('count')
            ).join(Host).filter(
                UserBehavior.user_id == user_id,
                UserBehavior.action_type == "booking",
                UserBehavior.created_at >= cutoff_date
            ).group_by(UserBehavior.host_id, Host.name).order_by(
                func.count(UserBehavior.host_id).desc()
            ).first()
            
            # 最后一次访问
            last_visit = session.query(UserBehavior).filter(
                UserBehavior.user_id == user_id,
                UserBehavior.action_type == "booking",
            ).order_by(UserBehavior.created_at.desc()).first()
            
            return {
                'total_behaviors': total_behaviors,
                'booking_count': booking_count,
                'consultation_count': consultation_count,
                'favorite_host_id': favorite_host[0] if favorite_host else None,
                'favorite_host_name': favorite_host[1] if favorite_host else None,
                'favorite_host_visits': favorite_host[2] if favorite_host else 0,
                'last_visit_date': last_visit.created_at if last_visit else None,
                'days_since_last_visit': (datetime.utcnow() - last_visit.created_at).days if last_visit else None,
                'period_days': days_back
            }

    def get_host_popularity(self, days_back: int = 30) -> List[Dict[str, Any]]:
        """获取主持人受欢迎程度统计"""
        with self.session_manager.session_scope() as session:
            cutoff_date = datetime.utcnow() - timedelta(days=days_back)
            
            from sqlalchemy import func
            
            popularity = session.query(
                UserBehavior.host_id,
                Host.name,
                func.count(UserBehavior.host_id).label('booking_count'),
                func.count(func.distinct(UserBehavior.user_id)).label('unique_users')
            ).join(Host).filter(
                UserBehavior.action_type == "booking",
                UserBehavior.created_at >= cutoff_date
            ).group_by(UserBehavior.host_id, Host.name).order_by(
                func.count(UserBehavior.host_id).desc()
            ).all()
            
            return [
                {
                    'host_id': p[0],
                    'host_name': p[1],
                    'booking_count': p[2],
                    'unique_users': p[3]
                }
                for p in popularity
            ]

    def _coerce_host_id(self, host_id: Optional[int]) -> Optional[int]:
        if host_id in (None, "", "None"):
            return None
        try:
            return int(host_id)
        except (TypeError, ValueError):
            return None

    def _behavior_to_dict(self, behavior: UserBehavior) -> Dict[str, Any]:
        """将行为对象转换为字典"""
        return {
            'id': behavior.id,
            'user_id': behavior.user_id,
            'action_type': behavior.action_type,
            'action_data': behavior.action_data,
            'host_id': behavior.host_id,
            'host_name': behavior.host.name if behavior.host else None,
            'conversation_id': behavior.conversation_id,
            'created_at': behavior.created_at
        }

    def _preference_to_dict(self, preference: UserPreference) -> Dict[str, Any]:
        """将偏好对象转换为字典"""
        return {
            'id': preference.id,
            'user_id': preference.user_id,
            'preference_type': preference.preference_type,
            'preference_value': preference.preference_value,
            'confidence_score': preference.confidence_score,
            'last_updated': preference.last_updated
        }
