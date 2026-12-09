"""用户行为服务层：只做转发与错误收口，**不含分析**。

为什么这么薄还要留一层：它和 `appointment_service` / `host_service` 是同一个形状 ——
`services/` 是 domain 的数据门面，统一负责"取连接、抓异常、返回干净的结果"。
分析的**口径**在 domain 侧（`PatternAnalyzer` / `PreferenceManager`），不在这里。

原先这里还住着两样东西，已删除（见 `docs/todo.md` 的 A2 条目）：

- `analyze_user_patterns` 及三个 helper（约 100 行）：全仓零调用，
  且口径与 `PatternAnalyzer.analyze_user_preferences` **不一致**
  （偏好主持人一个要求出现 >1 次，一个取最大值）。留着就是第二套真相。
- `update_user_preference`：调用 repo 时多传了 `confidence_score`，
  repo 只收三个参数 → 每次调用必抛 `TypeError`，又被 `except Exception` 吞成 `False`。
  零调用，所以一直没暴露；偏好写入本来只走 `PreferenceManager` 一条路径。
"""

from typing import Dict, Any, List
from db.db_router import DatabaseRouter, shared_router
import logging

logger = logging.getLogger(__name__)

class UserBehaviorService:
    """用户行为表的数据门面（读写转发，不做分析）。"""

    def __init__(self, db_path: str = 'sqlite:///data/smart_appointment.db', router=None):
        self.db_router = router or shared_router(db_path)
        self.user_behavior_repo = self.db_router.user_behavior

    def record_behavior(self, user_id: str, action_type: str, action_data: Dict[str, Any] = None,
                       host_id: str = None, session_id: str = "default_session") -> bool:
        """记录用户行为"""
        try:
            behavior_id = self.user_behavior_repo.record_behavior(
                user_id=user_id,
                action_type=action_type,
                action_data=action_data,
                host_id=host_id,
                session_id=session_id
            )

            if behavior_id:
                logger.info(f"用户行为记录成功：用户={user_id}, 行为={action_type}, ID={behavior_id}")
                return True
            return False

        except Exception as e:
            logger.error(f"记录用户行为失败：{e}")
            return False

    def get_user_behaviors(self, user_id: str, action_type: str = None,
                          days_back: int = None) -> List[Dict[str, Any]]:
        """获取用户行为记录"""
        try:
            return self.user_behavior_repo.get_user_behaviors(user_id, action_type, days_back)
        except Exception as e:
            logger.error(f"获取用户行为记录失败：{e}")
            return []

    def get_user_preferences(self, user_id: str) -> List[Dict[str, Any]]:
        """读用户偏好表。

        **写**只走 `PreferenceManager`（预约落单时回填）；这里只保留读，
        因为测试要验证"偏好记在当前用户名下"，用服务层读比直接摸 repo 稳定。
        """
        try:
            return self.user_behavior_repo.get_user_preferences(user_id)
        except Exception as e:
            logger.error(f"获取用户偏好失败：{e}")
            return []
