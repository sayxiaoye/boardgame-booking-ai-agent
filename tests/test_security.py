"""第二阶段：安全开关、管理员保护、注册开关、限流与 cookie/CORS/docs 行为。"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from boardgame_booking.config import security


def _build_app(monkeypatch, tmp_path):
    """建一个真实 app，但把 auth 用的数据库指到 tmp_path，不碰开发库。"""
    from boardgame_booking import main as app_module
    from boardgame_booking.db.db_router import DatabaseRouter
    from boardgame_booking.services import auth_service, provider
    from boardgame_booking.services.conversation_service import ConversationService

    monkeypatch.setenv("SKIP_SYSTEM_INIT", "1")
    monkeypatch.setenv("SESSION_SECRET", "test-session-secret-" + "x" * 40)
    dsn = f"sqlite:///{(tmp_path / 'security-test.db').as_posix()}"
    router = DatabaseRouter(dsn)
    monkeypatch.setattr(auth_service, "shared_router", lambda *args, **kwargs: router)
    conversation_service = ConversationService(router=router)
    monkeypatch.setattr(provider, "conversation", lambda *args, **kwargs: conversation_service)
    return app_module.create_app(), router


def _register(client, username, password="long-enough", display_name="测试用户"):
    return client.post(
        "/api/auth/register",
        json={"username": username, "password": password, "display_name": display_name},
    )


def _unique(prefix="sec"):
    return prefix + "-" + uuid.uuid4().hex[:8]


def test_security_flag_defaults_and_parsing(monkeypatch):
    monkeypatch.delenv("SESSION_COOKIE_SECURE", raising=False)
    monkeypatch.delenv("ENABLE_DOCS", raising=False)
    monkeypatch.delenv("ALLOW_REGISTRATION", raising=False)
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    monkeypatch.delenv("ADMIN_USERNAMES", raising=False)
    assert security.session_cookie_secure() is False
    assert security.docs_enabled() is True
    assert security.registration_allowed() is True
    assert security.cors_origins() == ["*"]
    assert security.admin_usernames() == frozenset()

    monkeypatch.setenv("SESSION_COOKIE_SECURE", "1")
    monkeypatch.setenv("ENABLE_DOCS", "0")
    monkeypatch.setenv("ALLOW_REGISTRATION", "off")
    monkeypatch.setenv("CORS_ORIGINS", " https://a.example/ , https://b.example ")
    monkeypatch.setenv("ADMIN_USERNAMES", "alice, bob ,")
    assert security.session_cookie_secure() is True
    assert security.docs_enabled() is False
    assert security.registration_allowed() is False
    assert security.cors_origins() == ["https://a.example", "https://b.example"]
    assert security.admin_usernames() == frozenset({"alice", "bob"})
    assert security.is_admin_username("alice") is True
    assert security.is_admin_username("carol") is False


def test_docs_disabled_by_env(monkeypatch, tmp_path):
    monkeypatch.setenv("ENABLE_DOCS", "0")
    app, router = _build_app(monkeypatch, tmp_path)
    try:
        with TestClient(app) as client:
            for path in ("/docs", "/redoc", "/openapi.json"):
                assert client.get(path).status_code == 404, path
            assert client.get("/health").status_code == 200
    finally:
        router.close()


def test_docs_enabled_by_default(monkeypatch, tmp_path):
    monkeypatch.setenv("ENABLE_DOCS", "1")
    app, router = _build_app(monkeypatch, tmp_path)
    try:
        with TestClient(app) as client:
            assert client.get("/docs").status_code == 200
            assert client.get("/openapi.json").status_code == 200
    finally:
        router.close()


def test_session_cookie_has_secure_only_when_enabled(monkeypatch, tmp_path):
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "1")
    app, router = _build_app(monkeypatch, tmp_path)
    try:
        with TestClient(app) as client:
            resp = _register(client, _unique("secure"))
            assert resp.status_code == 200
            assert "secure" in resp.headers.get("set-cookie", "").lower()
    finally:
        router.close()

    monkeypatch.setenv("SESSION_COOKIE_SECURE", "0")
    plain_dir = tmp_path / "plain"
    plain_dir.mkdir()
    app2, router2 = _build_app(monkeypatch, plain_dir)
    try:
        with TestClient(app2) as client:
            resp = _register(client, _unique("plain"))
            assert resp.status_code == 200
            assert "secure" not in resp.headers.get("set-cookie", "").lower()
    finally:
        router2.close()


def test_cors_origins_are_read_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("CORS_ORIGINS", "https://allowed.example, https://second.example/")
    app, router = _build_app(monkeypatch, tmp_path)
    try:
        with TestClient(app) as client:
            allowed = client.get("/health", headers={"Origin": "https://allowed.example"})
            assert allowed.headers.get("access-control-allow-origin") == "https://allowed.example"
            second = client.get("/health", headers={"Origin": "https://second.example"})
            assert second.headers.get("access-control-allow-origin") == "https://second.example"
            denied = client.get("/health", headers={"Origin": "https://evil.example"})
            assert not denied.headers.get("access-control-allow-origin")
    finally:
        router.close()


def test_registration_can_be_closed(monkeypatch, tmp_path):
    monkeypatch.setenv("ALLOW_REGISTRATION", "0")
    app, router = _build_app(monkeypatch, tmp_path)
    try:
        with TestClient(app) as client:
            resp = _register(client, _unique("closed"))
            assert resp.status_code == 403
            assert "注册" in resp.json()["detail"]
    finally:
        router.close()


def test_admin_whitelist_protects_pages_and_apis(monkeypatch, tmp_path):
    monkeypatch.setenv("ADMIN_USERNAMES", "admin-user")
    app, router = _build_app(monkeypatch, tmp_path)
    try:
        with TestClient(app) as client:
            # 匿名：401
            for path in ("/host", "/host_schedule", "/knowledge", "/user_behavior",
                         "/api/hosts/", "/api/knowledge/"):
                assert client.get(path).status_code == 401, path

            # 普通登录用户：403
            assert _register(client, _unique("normal")).status_code == 200
            assert client.get("/api/auth/me").json()["is_admin"] is False
            for path in ("/host", "/host_schedule", "/knowledge", "/user_behavior",
                         "/api/hosts/", "/api/knowledge/"):
                assert client.get(path).status_code == 403, path
            client.post("/api/auth/logout")

            # 白名单里的管理员：放行
            assert _register(client, "admin-user").status_code == 200
            assert client.get("/api/auth/me").json()["is_admin"] is True
            assert client.get("/host").status_code == 200
            assert client.get("/host_schedule").status_code == 200
            assert client.get("/api/hosts/").status_code == 200
            assert client.get("/knowledge").status_code == 200
            assert client.get("/user_behavior").status_code == 200
    finally:
        router.close()


def test_admin_whitelist_default_is_deny_even_for_logged_in_user(monkeypatch, tmp_path):
    monkeypatch.setenv("ADMIN_USERNAMES", "")
    app, router = _build_app(monkeypatch, tmp_path)
    try:
        with TestClient(app) as client:
            assert _register(client, _unique("normal")).status_code == 200
            assert client.get("/host").status_code == 403
            assert client.get("/api/hosts/").status_code == 403
    finally:
        router.close()


def test_rate_limiter_fixed_window_and_reset():
    from boardgame_booking.config.security import RateLimitRule
    from boardgame_booking.web.rate_limit import RateLimiter

    now = [100.0]
    limiter = RateLimiter({"chat": RateLimitRule(2, 10.0)}, clock=lambda: now[0])
    assert limiter.hit("chat", "1.1.1.1") == (True, 0)
    assert limiter.hit("chat", "1.1.1.1") == (True, 0)
    allowed, retry = limiter.hit("chat", "1.1.1.1")
    assert allowed is False and retry == 10
    assert limiter.hit("chat", "2.2.2.2") == (True, 0)  # 按 IP 隔离
    now[0] = 110.0
    assert limiter.hit("chat", "1.1.1.1") == (True, 0)  # 窗口重新开始
    limiter.clear()
    assert limiter.hit("chat", "1.1.1.1") == (True, 0)


def test_auth_rate_limit_returns_429_with_retry_after(monkeypatch, tmp_path):
    monkeypatch.setenv("RATE_LIMIT_AUTH_COUNT", "2")
    monkeypatch.setenv("RATE_LIMIT_AUTH_WINDOW_SECONDS", "60")
    app, router = _build_app(monkeypatch, tmp_path)
    try:
        with TestClient(app) as client:
            assert _register(client, _unique("a")).status_code == 200
            assert _register(client, _unique("b")).status_code == 200
            blocked = _register(client, _unique("c"))
            assert blocked.status_code == 429
            assert blocked.headers.get("retry-after")
            assert "频繁" in blocked.json()["detail"]
    finally:
        router.close()


def test_chat_rate_limit_runs_before_chat_endpoint(monkeypatch, tmp_path):
    monkeypatch.setenv("RATE_LIMIT_CHAT_COUNT", "2")
    monkeypatch.setenv("RATE_LIMIT_CHAT_WINDOW_SECONDS", "60")
    monkeypatch.setenv("RATE_LIMIT_AUTH_COUNT", "10")
    app, router = _build_app(monkeypatch, tmp_path)
    try:
        with TestClient(app) as client:
            assert _register(client, _unique("chat")).status_code == 200
            for _ in range(2):
                resp = client.post("/chat/stream", json={"message": "hi"})
                assert resp.status_code == 400  # 缺 conversation_id，但没被限流
            blocked = client.post("/chat/stream", json={"message": "hi"})
            assert blocked.status_code == 429
            assert blocked.headers.get("retry-after")
    finally:
        router.close()
