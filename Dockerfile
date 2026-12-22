FROM python:3.12-slim

ARG PIP_INDEX_URL=https://pypi.org/simple

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/app/data

WORKDIR /app

# 非 root 运行；UID/GID 固定，便于数据卷归属一致。
RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --create-home --shell /usr/sbin/nologin app

# 保留仓库根布局：paths.REPO_ROOT 需要 /app/pyproject.toml，
# 天气 MCP 的 stdio 子进程需要 /app/mcp_servers/weather/server.py。
COPY pyproject.toml ./
COPY src ./src
COPY mcp_servers ./mcp_servers

RUN pip install --no-cache-dir --index-url "$PIP_INDEX_URL" . \
    && mkdir -p /app/data \
    && chown -R app:app /app

USER app

EXPOSE 8001

CMD ["python", "-m", "uvicorn", "boardgame_booking.main:app", "--host", "0.0.0.0", "--port", "8001", "--workers", "1", "--proxy-headers"]
