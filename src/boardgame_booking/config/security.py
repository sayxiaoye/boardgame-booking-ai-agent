"""公网部署相关安全开关的环境变量配置。

所有函数在调用时读取环境变量，而不是在 import 时固化 —— 这样测试可以
`monkeypatch.setenv` 切换开关，新建 app 时也能读到最新值。默认值保持本地开发可用，
生产通过 `.env` 收紧。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, FrozenSet, List


def _flag(name: str, default: bool) -> bool:
    """只把明确的 0/false/no/off 当作关闭；未设置或为空走默认值。"""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off")


def _int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def session_cookie_secure() -> bool:
    """HTTPS 下登录 cookie 是否带 Secure；本地 HTTP 默认关闭。"""
    return _flag("SESSION_COOKIE_SECURE", False)


def docs_enabled() -> bool:
    """是否开放 `/docs`、`/redoc`、`/openapi.json`；开发默认开启，生产设 0。"""
    return _flag("ENABLE_DOCS", True)


def registration_allowed() -> bool:
    """是否允许开放注册；默认 true 保持本地测试，公网初始化管理员后可设 0。"""
    return _flag("ALLOW_REGISTRATION", True)


def cors_origins() -> List[str]:
    """允许的跨域来源。未配置时保留本地开发默认 `["*"]`；配置后按逗号拆分。"""
    raw = (os.getenv("CORS_ORIGINS") or "").strip()
    if not raw:
        return ["*"]
    return [origin.strip().rstrip("/") for origin in raw.split(",") if origin.strip()]


def admin_usernames() -> FrozenSet[str]:
    """管理员用户名白名单；未配置时为空集合（默认拒绝所有管理面访问）。"""
    raw = os.getenv("ADMIN_USERNAMES") or ""
    return frozenset(name.strip() for name in raw.split(",") if name.strip())


def is_admin_username(username: str | None) -> bool:
    return bool(username) and username.strip() in admin_usernames()


@dataclass(frozen=True)
class RateLimitRule:
    limit: int
    window_seconds: float


def rate_limit_rules() -> Dict[str, RateLimitRule]:
    """限流阈值。20 次/分钟、10 次/5 分钟是初定值，不是上线设定。"""
    return {
        "chat": RateLimitRule(
            _int("RATE_LIMIT_CHAT_COUNT", 20),
            _float("RATE_LIMIT_CHAT_WINDOW_SECONDS", 60.0),
        ),
        "auth": RateLimitRule(
            _int("RATE_LIMIT_AUTH_COUNT", 10),
            _float("RATE_LIMIT_AUTH_WINDOW_SECONDS", 300.0),
        ),
    }
