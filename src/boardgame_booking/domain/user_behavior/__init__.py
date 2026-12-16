"""
UserBehavior Module

提供用户行为分析相关的核心组件（简化版）：
- BehaviorRecorder: 行为记录器 - 记录用户操作行为
- PatternAnalyzer: 模式分析器 - 分析用户行为模式和生成回访提醒
- PreferenceManager: 偏好管理器 - 管理用户偏好数据
- UserBehaviorFacade: 门面 - 把上面三个组件和 LLM 组合成对外入口
"""

from .behavior_recorder import BehaviorRecorder
from .facade import UserBehaviorFacade
from .pattern_analyzer import PatternAnalyzer
from .preference_manager import PreferenceManager

__all__ = [
    'BehaviorRecorder',
    'PatternAnalyzer',
    'PreferenceManager',
    'UserBehaviorFacade',
]
