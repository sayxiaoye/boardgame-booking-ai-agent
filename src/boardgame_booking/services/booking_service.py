"""
预约服务层

职责：
1. 封装预约相关的数据库操作
2. 处理预约业务逻辑
3. 提供预约相关的数据服务
"""

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from boardgame_booking.config.time_config import time_config
from boardgame_booking.config.paths import DEFAULT_DSN
from boardgame_booking.db.db_router import DatabaseRouter, shared_router

import logging

logger = logging.getLogger(__name__)

# 提前多久以上才允许在对话里取消（**初定值，不是上线设定**）。
MIN_CANCEL_LEAD = timedelta(hours=2)


class BookingService:
    """预约服务类"""

    def __init__(self, db_path: str = DEFAULT_DSN, router=None):
        self.db_router = router or shared_router(db_path)
        self.host_repo = self.db_router.hosts
        self.booking_repo = self.db_router.bookings

    def save_booking(self, host_id, start_time: datetime,
                        end_time: datetime, draft: Dict[str, Any],
                        user_id: Optional[str] = None) -> Optional[int]:
        """保存预约：**一个事务**里写 `bookings`（+ 带主持人时占档期）。

        返回**预约 id**（失败返回 `None`）—— 调用方要拿它当指针记进行为流水。
        - 带主持人：`bookings` + `host_schedules(status=busy)`，档期的 `booking_id` 指向预约 id
        - 自助场次：只写 `bookings`（`host_id` / `schedule_id` 为 NULL）——
          预约事实不再只寄存在 `user_behaviors` 里，跨会话也能查到
        """
        try:
            booking_id = self.booking_repo.create_with_schedule(
                user_id=str(user_id or "anonymous"),
                draft=draft or {},
                start_time=start_time,
                end_time=end_time,
                host_id=None if host_id in (None, "", "None") else int(host_id),
            )
            logger.info(
                "预约已保存：预约ID=%s, 主持人ID=%s, 时间=%s 到 %s",
                booking_id, host_id, start_time, end_time,
            )
            return booking_id
        except Exception as exc:
            logger.error("保存预约失败：%s", exc)
            return None

    def list_user_bookings(self, user_id: str) -> List[Dict[str, Any]]:
        """该用户**有效（booked）**的预约，最旧在前 —— 给模式分析当事实源。"""
        return self.booking_repo.get_by_user(str(user_id))

    def get_upcoming_bookings(self, user_id: str, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """该用户未开局、未取消的单（按开局时间升序）。"""
        return self.booking_repo.get_upcoming(str(user_id), now or time_config.now_naive())

    def cancel_booking(self, user_id: str, booking_ids: Optional[List[int]] = None,
                       now: Optional[datetime] = None) -> Dict[str, Any]:
        """取消预约，返回"该怎么说"所需的全部信息。

        语义（**不猜**）：
        - 没有未开局的单 → `status="no_booking"`
        - 有多条且没指定 → `status="needs_choice"`，把候选带回去让上层列举追问（**一单都不取消**）
        - 指定了 ids → 逐单校验：不属于该用户的算 `not_found`，不足 `MIN_CANCEL_LEAD` 的进 `too_late`

        2 小时是**初定值**（`MIN_CANCEL_LEAD`），不是上线设定。
        """
        now = now or time_config.now_naive()
        upcoming = self.booking_repo.get_upcoming(str(user_id), now)
        by_id = {b["id"]: b for b in upcoming}

        if booking_ids is None:
            if not upcoming:
                return {"status": "no_booking", "cancelled": [], "too_late": [],
                        "candidates": [], "not_found": []}
            if len(upcoming) > 1:
                return {"status": "needs_choice", "cancelled": [], "too_late": [],
                        "candidates": upcoming, "not_found": []}
            booking_ids = [upcoming[0]["id"]]

        cancelled, too_late, not_found = [], [], []
        for booking_id in booking_ids:
            booking = by_id.get(int(booking_id))
            if booking is None:
                not_found.append(int(booking_id))
                continue
            if booking["start_time"] - now < MIN_CANCEL_LEAD:
                too_late.append(booking)
                continue
            if self.booking_repo.cancel(int(booking_id), now):
                cancelled.append(booking)
            else:
                not_found.append(int(booking_id))

        if cancelled and not too_late:
            status = "ok"
        elif cancelled and too_late:
            status = "partial"
        elif too_late and not cancelled:
            status = "too_late"
        else:
            status = "not_found"
        return {"status": status, "cancelled": cancelled, "too_late": too_late,
                "candidates": upcoming, "not_found": not_found}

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
