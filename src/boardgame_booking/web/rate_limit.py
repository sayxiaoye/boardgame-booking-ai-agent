"""进程内固定窗口限流（单 worker 架构，不引入 Redis）。

只限制有成本和破坏面的 POST 入口：
- 聊天：`POST /chat`、`POST /chat/stream`
- 认证：`POST /api/auth/login`、`POST /api/auth/register`

阈值是初定值，来自 `config.security.rate_limit_rules()`；限流状态按 app 实例保存，
避免同一进程里的测试互相污染。超过阈值返回 429 并带 `Retry-After`。
"""

from __future__ import annotations

import math
import threading
import time
from typing import Callable, Dict, Optional, Tuple

from fastapi.responses import JSONResponse

from boardgame_booking.config.security import RateLimitRule, rate_limit_rules

# 路由 → 限流桶；只命中这些精确路径，避免误伤静态资源等。
RATE_LIMITED_POSTS = {
    "/chat": "chat",
    "/chat/stream": "chat",
    "/api/auth/login": "auth",
    "/api/auth/register": "auth",
}

_MAX_WINDOWS = 4096


class RateLimiter:
    """固定窗口计数器：按（桶, 客户端 IP）记录窗口起点与命中次数。"""

    def __init__(
        self,
        rules: Optional[Dict[str, RateLimitRule]] = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._rules = dict(rules if rules is not None else rate_limit_rules())
        self._clock = clock
        self._lock = threading.Lock()
        self._windows: Dict[Tuple[str, str], Tuple[float, int]] = {}

    def hit(self, bucket: str, key: str) -> Tuple[bool, int]:
        """返回 (是否允许, 需等待秒数)。limit <= 0 表示该桶关闭限流。"""
        rule = self._rules.get(bucket)
        if rule is None or rule.limit <= 0:
            return True, 0
        now = self._clock()
        with self._lock:
            started, count = self._windows.get((bucket, key), (0.0, 0))
            if count == 0 or now - started >= rule.window_seconds:
                self._windows[(bucket, key)] = (now, 1)
                allowed, retry_after = True, 0
            elif count >= rule.limit:
                retry_after = max(1, int(math.ceil(rule.window_seconds - (now - started))))
                allowed = False
            else:
                self._windows[(bucket, key)] = (started, count + 1)
                allowed, retry_after = True, 0

            if len(self._windows) > _MAX_WINDOWS:
                max_window = max(
                    (item.window_seconds for item in self._rules.values() if item.window_seconds > 0),
                    default=0.0,
                )
                self._windows = {
                    window_key: value
                    for window_key, value in self._windows.items()
                    if now - value[0] < max_window
                }
        return allowed, retry_after

    def clear(self) -> None:
        with self._lock:
            self._windows.clear()


class RateLimitMiddleware:
    """ASGI 中间件：在进入路由前检查 POST 限流桶。"""

    def __init__(self, app, limiter: RateLimiter):
        self.app = app
        self.limiter = limiter

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        bucket = None
        if scope.get("method") == "POST":
            bucket = RATE_LIMITED_POSTS.get(scope.get("path", ""))
        if bucket is None:
            await self.app(scope, receive, send)
            return

        client = scope.get("client") or ("unknown", 0)
        allowed, retry_after = self.limiter.hit(bucket, str(client[0]))
        if not allowed:
            response = JSONResponse(
                status_code=429,
                content={"detail": "请求过于频繁，请稍后再试"},
                headers={"Retry-After": str(retry_after)},
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)
