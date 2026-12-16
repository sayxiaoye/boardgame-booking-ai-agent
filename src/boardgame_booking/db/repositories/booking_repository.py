"""预约事实表的读写。

一个不变量：**写 `bookings` 和写它占用的 `host_schedules` 必须在同一个事务里**。
否则会出现"档期占了但没有预约"，或者"预约存在但档期没占（能被重复预订）"。
所以落单走 `create_with_schedule`，不要在外面先建档期再建预约。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from boardgame_booking.config.time_config import time_config
from ..base.session_manager import SessionManager
from ..models import Booking, HostSchedule


class BookingRepository:
    def __init__(self, session_manager: SessionManager):
        self.session_manager = session_manager

    # ------------------------------------------------------------------ 落单

    def create_with_schedule(
        self,
        *,
        user_id: str,
        draft: Dict[str, Any],
        start_time: datetime,
        end_time: datetime,
        host_id: Optional[int] = None,
    ) -> int:
        """写一条预约；带主持人时**同时**占一条档期。返回 `bookings.id`。

        `host_schedules.booking_id` 现在指向 `bookings.id`（以前指向档期自己的 id，
        那个值导出去没有任何意义）。
        """
        with self.session_manager.session_scope() as session:
            booking = Booking(
                user_id=str(user_id),
                game=str(draft.get("game") or ""),
                game_id=_as_int(draft.get("game_id")),
                host_type=draft.get("host_type") or None,
                host_id=host_id,
                host_name=draft.get("host_name") or None,
                player_count=_as_int(draft.get("player_count")),
                start_time=start_time,
                end_time=end_time,
                duration_minutes=int((end_time - start_time).total_seconds() // 60),
                status="booked",
                created_at=time_config.now_naive(),
            )
            session.add(booking)
            session.flush()

            if host_id is not None:
                schedule = HostSchedule(
                    host_id=host_id,
                    start_time=start_time,
                    end_time=end_time,
                    status="busy",
                    booking_id=booking.id,
                )
                session.add(schedule)
                session.flush()
                booking.schedule_id = schedule.id

            return booking.id

    # ------------------------------------------------------------------ 读取

    def get(self, booking_id: int) -> Optional[Dict[str, Any]]:
        with self.session_manager.session_scope() as session:
            booking = session.query(Booking).filter(Booking.id == booking_id).first()
            return _to_dict(booking) if booking else None

    def get_by_user(self, user_id: str, include_cancelled: bool = False) -> List[Dict[str, Any]]:
        with self.session_manager.session_scope() as session:
            query = session.query(Booking).filter(Booking.user_id == str(user_id))
            if not include_cancelled:
                query = query.filter(Booking.status == "booked")
            bookings = query.order_by(Booking.start_time.asc()).all()
            return [_to_dict(b) for b in bookings]

    def get_upcoming(self, user_id: str, now: datetime) -> List[Dict[str, Any]]:
        """未开局且未取消的单，按开局时间升序。"""
        with self.session_manager.session_scope() as session:
            bookings = (
                session.query(Booking)
                .filter(
                    Booking.user_id == str(user_id),
                    Booking.status == "booked",
                    Booking.start_time > now,
                )
                .order_by(Booking.start_time.asc())
                .all()
            )
            return [_to_dict(b) for b in bookings]

    # ------------------------------------------------------------------ 取消

    def cancel(self, booking_id: int, now: datetime, reason: str = "user_cancel") -> bool:
        """把一单置为已取消，并释放它占用的档期。

        条件更新（`WHERE status='booked'`）保证重复调用不会把 `cancelled_at` 反复刷新 ——
        页面目前没有取消按钮，这条只是防御，不是并发设计的前提。
        """
        with self.session_manager.session_scope() as session:
            updated = (
                session.query(Booking)
                .filter(Booking.id == booking_id, Booking.status == "booked")
                .update(
                    {"status": "cancelled", "cancelled_at": now, "cancel_reason": reason},
                    synchronize_session=False,
                )
            )
            if not updated:
                return False

            booking = session.query(Booking).filter(Booking.id == booking_id).first()
            if booking and booking.schedule_id:
                # 只认 busy 的可用性查询会因为这一改自动放开这段时间
                session.query(HostSchedule).filter(
                    HostSchedule.id == booking.schedule_id,
                    HostSchedule.status == "busy",
                ).update({"status": "cancelled"}, synchronize_session=False)
            return True


def _as_int(value: Any) -> Optional[int]:
    try:
        return int(value) if value not in (None, "", "None") else None
    except (TypeError, ValueError):
        return None


def _to_dict(booking: Booking) -> Dict[str, Any]:
    return {
        "id": booking.id,
        "user_id": booking.user_id,
        "game": booking.game,
        "game_id": booking.game_id,
        "host_type": booking.host_type,
        "host_id": booking.host_id,
        "host_name": booking.host_name,
        "player_count": booking.player_count,
        "start_time": booking.start_time,
        "end_time": booking.end_time,
        "duration_minutes": booking.duration_minutes,
        "status": booking.status,
        "schedule_id": booking.schedule_id,
        "created_at": booking.created_at,
        "cancelled_at": booking.cancelled_at,
        "cancel_reason": booking.cancel_reason,
    }
