from typing import List, Dict, Any, Optional
from datetime import datetime, timedelta
from ..base.interfaces import BaseHostRepository, BaseScheduleRepository
from ..base.session_manager import SessionManager
from ..models import Host, HostSchedule

# 主持人名单的**写入版本号**，按库分开记。
# `HostService` 在进程内缓存整张名单（热路径不查库），于是"别人改了库"它看不见。
# 以前靠调用方记得调 `invalidate_cache()` —— 忘了就是"咨询说没有、预约说有"。
# 现在写方法自己 +1，读的时候比对版本，过期就重读：不需要谁记得。
# 按库分：写 A 库不该让 B 库的缓存作废（测试里每个用例一个临时库，尤其明显）。
_hosts_versions: Dict[str, int] = {}


class HostRepository(BaseHostRepository, BaseScheduleRepository):
    """主持人信息与排班的数据访问对象"""

    def __init__(self, session_manager: SessionManager):
        self.session_manager = session_manager

    # ── 名单缓存的两块拼图：缓存键（哪个库）与写入版本（这份名单有没有过期）──
    def cache_key(self) -> str:
        return str(self.session_manager.engine.url)

    def version(self) -> int:
        return _hosts_versions.get(self.cache_key(), 0)

    def _bump_version(self) -> None:
        key = self.cache_key()
        _hosts_versions[key] = _hosts_versions.get(key, 0) + 1

    def add_host(self, name: str, host_types: Optional[List[str]] = None, specialty: Optional[str] = None, gender: Optional[str] = None) -> int:
        with self.session_manager.session_scope() as session:
            host = Host(name=name, host_types=host_types or [], specialty=specialty, gender=gender)
            session.add(host)
            session.flush()
            self._bump_version()
            return host.id

    def get_host_by_id(self, host_id: int) -> Optional[Dict[str, Any]]:
        with self.session_manager.session_scope() as session:
            host = session.query(Host).filter(Host.id == host_id).first()
            return self._host_to_dict(host) if host else None

    def get_host_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        with self.session_manager.session_scope() as session:
            host = session.query(Host).filter(Host.name == name).first()
            return self._host_to_dict(host) if host else None

    def get_all_hosts(self) -> List[Dict[str, Any]]:
        with self.session_manager.session_scope() as session:
            hosts = session.query(Host).all()
            return [self._host_to_dict(host) for host in hosts]

    def get_all_specialties(self) -> List[str]:
        with self.session_manager.session_scope() as session:
            specialties = session.query(Host.specialty).distinct().all()
            return [item[0] for item in specialties if item[0]]

    def update_host(self, host_id: int, **updates) -> bool:
        with self.session_manager.session_scope() as session:
            host = session.query(Host).filter(Host.id == host_id).first()
            if not host:
                return False
            for key, value in updates.items():
                if hasattr(host, key):
                    setattr(host, key, value)
            self._bump_version()
            return True

    def delete_host(self, host_id: int) -> bool:
        with self.session_manager.session_scope() as session:
            host = session.query(Host).filter(Host.id == host_id).first()
            if not host:
                return False
            session.delete(host)
            self._bump_version()
            return True

    def get_hosts_by_type(self, host_type: str) -> List[Dict[str, Any]]:
        hosts = self.get_all_hosts()
        return [host for host in hosts if host_type in (host.get("host_types") or [])]

    def add_schedule(self, host_id: int, start_time: datetime, end_time: datetime,
                    status: str, booking_id: Optional[int] = None) -> int:
        with self.session_manager.session_scope() as session:
            schedule = HostSchedule(
                host_id=host_id,
                start_time=start_time,
                end_time=end_time,
                status=status,
                booking_id=booking_id,
            )
            session.add(schedule)
            session.flush()
            return schedule.id

    def get_host_schedules(self, host_id: int, date: datetime) -> List[Dict[str, Any]]:
        with self.session_manager.session_scope() as session:
            start = datetime(date.year, date.month, date.day)
            end = start + timedelta(days=1)
            schedules = session.query(HostSchedule).filter(
                HostSchedule.host_id == host_id,
                HostSchedule.start_time >= start,
                HostSchedule.end_time < end,
            ).all()
            return [self._schedule_to_dict(schedule) for schedule in schedules]

    def is_host_available(self, host_id: int, start_time: datetime, end_time: datetime) -> bool:
        with self.session_manager.session_scope() as session:
            conflict = session.query(HostSchedule).filter(
                HostSchedule.host_id == host_id,
                HostSchedule.status == "busy",
                HostSchedule.start_time < end_time,
                HostSchedule.end_time > start_time,
            ).first()
            return conflict is None

    def update_schedule_status(self, schedule_id: int, status: str, booking_id: Optional[int] = None) -> bool:
        with self.session_manager.session_scope() as session:
            schedule = session.query(HostSchedule).filter(HostSchedule.id == schedule_id).first()
            if not schedule:
                return False
            schedule.status = status
            if booking_id is not None:
                schedule.booking_id = booking_id
            return True

    def delete_schedule(self, schedule_id: int) -> bool:
        with self.session_manager.session_scope() as session:
            schedule = session.query(HostSchedule).filter(HostSchedule.id == schedule_id).first()
            if not schedule:
                return False
            session.delete(schedule)
            return True

    def _host_to_dict(self, host: Host) -> Dict[str, Any]:
        return {
            "id": host.id,
            "name": host.name,
            "gender": host.gender or "",
            "host_types": list(host.host_types or []),
            "specialty": host.specialty or "",
        }

    def _schedule_to_dict(self, schedule: HostSchedule) -> Dict[str, Any]:
        return {
            "id": schedule.id,
            "host_id": schedule.host_id,
            "start_time": schedule.start_time,
            "end_time": schedule.end_time,
            "status": schedule.status,
            "booking_id": schedule.booking_id,
        }
