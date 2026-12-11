"""
预约服务层

职责：
1. 封装预约相关的数据库操作
2. 处理预约业务逻辑
3. 提供预约相关的数据服务
"""

from typing import Dict, Any, List, Optional
from datetime import datetime
from db.db_router import DatabaseRouter, shared_router
import logging

logger = logging.getLogger(__name__)


class BookingService:
    """预约服务类"""

    def __init__(self, db_path: str = "sqlite:///data/boardgame_booking.db", router=None):
        self.db_router = router or shared_router(db_path)
        self.host_repo = self.db_router.hosts

    def save_booking(self, host_id, start_time: datetime,
                        end_time: datetime, draft: Dict[str, Any],
                        session_id: str) -> bool:
        """保存预约。

        - **带主持人**：写一条 `host_schedules`（status=busy）占住档期。
        - **自助场次**：不占任何主持人档期，所以这里不写档期表 ——
          预约事实由 `BookingDatabase` 记进 `user_behaviors(action_type="booking")`
          （含游戏、人数、起止时间），查询/推荐都从那里读。
        """
        try:
            if host_id in (None, "", "None"):
                logger.info(
                    "自助场次已确认（不占档期）：游戏=%s，时间=%s 到 %s",
                    draft.get("game"), start_time, end_time,
                )
                return True

            # 预约单号 = 档期行自己的 id。
            # 以前是 `int(time.time()*1000)`：看着像单号，其实是个毫秒时间戳，
            # 同一毫秒两单还会撞；而且和库里任何一行都对不上，查不到"这单是哪条档期"。
            schedule_id = self.host_repo.add_schedule(
                host_id=int(host_id),
                start_time=start_time,
                end_time=end_time,
                status="busy",
            )
            self.host_repo.update_schedule_status(schedule_id, "busy", booking_id=schedule_id)
            logger.info(
                "预约已保存：档期ID=%s, 主持人ID=%s, 时间=%s 到 %s",
                schedule_id, host_id, start_time, end_time,
            )
            return True
        except Exception as exc:
            logger.error("保存预约失败：%s", exc)
            return False

    def get_host_by_id(self, host_id: int) -> Optional[Dict[str, Any]]:
        try:
            return self.host_repo.get_host_by_id(host_id)
        except Exception as exc:
            logger.error("获取主持人信息失败：%s", exc)
            return None

    def get_host_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        try:
            return self.host_repo.get_host_by_name(name)
        except Exception as exc:
            logger.error("获取主持人信息失败：%s", exc)
            return None

    def get_all_hosts(self) -> List[Dict[str, Any]]:
        try:
            return self.host_repo.get_all_hosts()
        except Exception as exc:
            logger.error("获取主持人列表失败：%s", exc)
            return []

    def get_hosts_by_type(self, host_type: str) -> List[Dict[str, Any]]:
        try:
            return self.host_repo.get_hosts_by_type(host_type)
        except Exception as exc:
            logger.error("按主持类型获取主持人失败：%s", exc)
            return []

    def get_host_schedules(self, host_id: int, date) -> List[Dict[str, Any]]:
        try:
            return self.host_repo.get_host_schedules(host_id, date)
        except Exception as exc:
            logger.error("获取主持人排班失败：%s", exc)
            return []

    def is_host_available(self, host_id: int, start_time: datetime, end_time: datetime) -> bool:
        try:
            return self.host_repo.is_host_available(host_id, start_time, end_time)
        except Exception as exc:
            logger.error("检查主持人可用性失败：%s", exc)
            return False

    def get_all_specialties(self) -> List[str]:
        try:
            return self.host_repo.get_all_specialties()
        except Exception as exc:
            logger.error("获取主持人专长失败：%s", exc)
            return []
