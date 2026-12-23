"""阶段 3 部署配置守卫：Caddyfile / 生产 compose / 生产 env 示例的关键约束。"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_caddyfile_has_https_headers_and_sse_flush():
    text = (ROOT / "Caddyfile").read_text(encoding="utf-8")
    for snippet in (
        "{$APP_DOMAIN}",
        "@compress not path /chat/stream",
        "encode @compress zstd gzip",
        "reverse_proxy app:8001",
        "flush_interval -1",
        "Strict-Transport-Security",
        "X-Content-Type-Options",
        "Referrer-Policy",
        "-Server",
        "path /health /chat/stream",
        'Cache-Control "no-store"',
        "output stdout",
    ):
        assert snippet in text, f"Caddyfile 缺少：{snippet}"


def test_prod_compose_hides_app_port_and_adds_caddy():
    text = (ROOT / "compose.prod.yaml").read_text(encoding="utf-8")
    for snippet in (
        "ports: !reset []",
        "expose:",
        'FORWARDED_ALLOW_IPS: "*"',
        "image: caddy:2-alpine",
        "condition: service_healthy",
        "APP_DOMAIN: ${APP_DOMAIN:?APP_DOMAIN is required}",
        '"80:80"',
        '"443:443"',
        "443:443/udp",
        "./Caddyfile:/etc/caddy/Caddyfile:ro",
        "caddy_data:/data",
        "caddy_config:/config",
    ):
        assert snippet in text, f"compose.prod.yaml 缺少：{snippet}"


def test_prod_env_example_is_hardened():
    text = (ROOT / ".env.production.example").read_text(encoding="utf-8")
    lines = {line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")}
    for expected in (
        "APP_DOMAIN=your-domain.example",
        "SESSION_COOKIE_SECURE=1",
        "CORS_ORIGINS=https://your-domain.example",
        "ENABLE_DOCS=0",
        "ADMIN_USERNAMES=your_username",
        "ALLOW_REGISTRATION=0",
        "EXPOSE_FINGERPRINT=0",
        "LANGSMITH_TRACING=false",
        "LANGCHAIN_TRACING_V2=false",
        "SESSION_SECRET=replace_with_a_long_random_string",
    ):
        assert expected in lines, f"生产 env 示例缺少或不匹配：{expected}"
    assert "SKIP_SYSTEM_INIT=1" not in "\n".join(lines)
