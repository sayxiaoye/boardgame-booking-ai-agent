import logging
import threading
from typing import List, Dict, Any, Optional

from boardgame_booking.config.paths import DEFAULT_DSN
from boardgame_booking.db.db_router import DatabaseRouter, shared_router

logger = logging.getLogger(__name__)


class HostService:
    """主持人服务：种子数据与档期查询。

    主持人名单**只在这里缓存一份**。以前 `responder` 存了一份实例级、
    `consult` 存了一份模块级，加/改主持人时可能一个刷了另一个没刷，
    出现"咨询说没有、预约说有"。
    """

    # 键是库（dsn），值是 (写入版本号, 名单)。按库分开是因为同一个进程里
    # 测试会开好几个临时库；不带版本号则"别人写了库"永远看不见。
    _hosts_cache: Dict[str, Any] = {}
    _cache_lock = threading.RLock()

    @classmethod
    def invalidate_cache(cls) -> None:
        """强制下次读库。

        正常不需要调：仓储层写主持人时会自动 +1 版本号，缓存自己会发现过期。
        只有"绕过仓储直接改库文件"这种场景才需要手动清。
        """
        with cls._cache_lock:
            cls._hosts_cache.clear()

    def __init__(self, db_path: str = DEFAULT_DSN, router=None):
        self._dsn = db_path
        self.db = router or shared_router(db_path)

    def get_all_hosts(self) -> List[Dict[str, Any]]:
        """全部主持人（进程内缓存，返回副本 —— 调用方改了也污染不到缓存）。

        **读路径不写库**：种子只由 `bootstrap.seed_all()` 在启动期写入。
        库是空的就返回空列表并记 error（说明启动期没跑 bootstrap）。
        """
        repo = self.db.hosts
        key = repo.cache_key()          # 哪个库
        version = repo.version()        # 这份名单有没有过期
        cached = HostService._hosts_cache.get(key)
        if cached is not None and cached[0] == version:
            return [dict(host) for host in cached[1]]

        with HostService._cache_lock:
            cached = HostService._hosts_cache.get(key)
            if cached is None or cached[0] != repo.version():
                cached = (repo.version(), repo.get_all_hosts())
                HostService._hosts_cache[key] = cached
        if not cached[1]:
            logger.error("主持人表为空：启动期是否漏了 bootstrap.seed_all()？")
        return [dict(host) for host in cached[1]]

    # 三个查单个/按类型的方法都走缓存名单做内存过滤（8 位，约 1 µs）：
    # 以前每个都先 `initialize_default_hosts()`（≈390 µs）再查库（≈240 µs）。
    def get_host_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        for host in self.get_all_hosts():
            if host["name"] == name:
                return host
        return None

    def get_host_by_id(self, host_id: int) -> Optional[Dict[str, Any]]:
        for host in self.get_all_hosts():
            if host["id"] == host_id:
                return host
        return None

    def get_hosts_by_type(self, host_type: str) -> List[Dict[str, Any]]:
        return [h for h in self.get_all_hosts() if host_type in (h.get("host_types") or [])]

    def get_host_schedules(self, host_id: int, date) -> List[Dict[str, Any]]:
        return self.db.hosts.get_host_schedules(host_id, date)

    def is_host_available(self, host_id: int, start_time, end_time) -> bool:
        return self.db.hosts.is_host_available(host_id, start_time, end_time)

    def get_hosts_count(self) -> int:
        return len(self.get_all_hosts())
