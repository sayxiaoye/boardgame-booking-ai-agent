"""
预约数据库操作器

负责处理预约相关的数据库操作
注意：现在通过Services层访问数据库，符合分层架构
"""

from boardgame_booking.db.db_router import DEFAULT_DSN
from typing import Dict, Any, List
from datetime import datetime
from boardgame_booking.config.time_config import time_config


class BookingDatabase:
    """预约数据库操作器"""
    
    def __init__(self, user_id: str = None, db_path: str = None):
        # 延迟导入Services避免循环依赖
        self.user_id = None if user_id is None else str(user_id)
        self.db_path = db_path
        self._booking_service = None
        self._user_behavior_service = None
    
    @property
    def booking_service(self):
        """懒加载预约服务"""
        if self._booking_service is None:
            from boardgame_booking.services import provider
            self._booking_service = provider.booking(self.db_path or DEFAULT_DSN)
        return self._booking_service
    
    @property 
    def user_behavior_service(self):
        """懒加载用户行为服务"""
        if self._user_behavior_service is None:
            from boardgame_booking.services import provider
            self._user_behavior_service = provider.user_behavior(self.db_path or DEFAULT_DSN)
        return self._user_behavior_service
    
    def save_booking(self, host_id, start_time: datetime,
                        end_time: datetime, draft: Dict[str, Any],
                        conversation_id: str) -> bool:
        """保存预约信息到数据库（返回是否成功；要 id 用 `booking_id`）"""
        try:
            booking_id = self.booking_service.save_booking(
                host_id, start_time, end_time, draft,
                user_id=self.user_id,
            )
            if booking_id is not None:
                self._record_user_behavior(
                    start_time, end_time, host_id, draft, conversation_id, booking_id,
                )
            return booking_id is not None
        except Exception as exc:
            print(f"保存预约信息到数据库失败：{exc}")
            return False

    def get_upcoming_bookings(self) -> List[Dict[str, Any]]:
        """"我的预约"：库里查，跨会话有效（不再依赖 state 里的 last_saved）。"""
        if not self.user_id:
            return []
        try:
            return self.booking_service.get_upcoming_bookings(self.user_id)
        except Exception as exc:
            print(f"查询进行中预约失败：{exc}")
            return []

    def cancel_booking(self, booking_ids=None) -> Dict[str, Any]:
        """取消预约。`booking_ids=None` 时：只有一条就直接取消，多条返回候选让上层追问。"""
        if not self.user_id:
            return {"status": "not_logged_in", "cancelled": [], "too_late": [],
                    "candidates": [], "not_found": []}
        try:
            return self.booking_service.cancel_booking(self.user_id, booking_ids)
        except Exception as exc:
            print(f"取消预约失败：{exc}")
            return {"status": "error", "cancelled": [], "too_late": [],
                    "candidates": [], "not_found": [], "error": str(exc)}

    def _record_user_behavior(self, start_time: datetime, end_time: datetime,
                            host_id, draft: Dict[str, Any], conversation_id: str,
                            booking_id: int):
        """记一条行为流水 —— **只存指针 `{"booking_id": id}`**。

        预约的事实（游戏/人数/主持人/时间/状态）只在 `bookings` 表里存一份，
        这里不再抄一遍：抄一遍就会出现"行为行说 15:00、预约行说 16:00"的两份真相。
        偏好（`PreferenceManager`）和模式分析（`PatternAnalyzer`）也不读 `action_data` 了 ——
        前者直接用这一单的 draft/时间，后者改读 `bookings`。
        """
        if not self.user_id:
            print("未绑定登录用户，跳过行为记录")
            return
        try:
            stored_host_id = None if host_id in (None, "", "None") else int(host_id)
            self.user_behavior_service.record_behavior(
                user_id=self.user_id,
                action_type="booking",
                action_data={"booking_id": booking_id},
                host_id=stored_host_id,
                conversation_id=conversation_id,
            )
            from boardgame_booking.domain.user_behavior.preference_manager import PreferenceManager
            PreferenceManager(self.user_behavior_service).update_preferences_from_booking(
                self.user_id,
                draft or {},
                start_time=start_time,
                duration=int((end_time - start_time).total_seconds() / 60),
                host_id=stored_host_id,
            )

        except Exception as behavior_error:
            print(f"记录用户行为失败（但预约仍然成功）：{behavior_error}")
