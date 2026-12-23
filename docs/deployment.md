# 部署设计（本机 Docker Desktop → 公网安全改造 → VPS + Caddy）

> 状态：**阶段 1 / 2 已落地并验证（2026-12-22）；阶段 3 仓库配置已落地并本机校验（2026-12-23），VPS/域名上线与恢复演练未执行**
> 路线：先用 Windows 本机 Docker Desktop 验证镜像、数据卷与初始化；再补公网最小安全改造；最后部署到单机低配 Linux VPS + Caddy HTTPS。
> 主线（2026-12-21 拍板）：**单机低配 Linux VPS + Docker Compose（单 worker）+ Caddy HTTPS 反向代理 + 持久化数据卷**。
> 本文件定义三个阶段各自的边界、文件、验收与待标定项；阶段 3 配置已落地，VPS/域名上线与恢复演练待执行。

---

## 1. 现状与代码事实

### 1.1 进程与启动

- 单体 FastAPI 应用：入口 `src/boardgame_booking/main.py` 的 `create_app()`，`lifespan` 启动时执行
  `initialize_system()`；关闭时释放 `chat_runtime`、数据库共享 router 和连接。
- 启动流程：`paths.ensure_data_dir()` → `bootstrap.seed.seed_all()`（只在空表写主持人 / 游戏 / 知识种子，已有数据跳过）
  → 初始化 `knowledge_service` → 预热 `chat_runtime`；任一步抛错会让应用启动失败。
- `SKIP_SYSTEM_INIT=1` 只用于本地前端走查/冒烟；**Docker 与生产都不设置**，否则不初始化知识库与对话运行时。
- 首次空库启动时 `seed_knowledge()` 会调用 `knowledge_service.add_document()` 生成知识向量，因此
  **第一次启动必须能访问 Embedding API 且 Key 有效**；已有知识库数据时跳过种子，不重复调用。
- Python 要求 `>=3.10`，当前开发与测试用 3.12；依赖在 `pyproject.toml` 声明，没有 lockfile。

### 1.2 持久化与运行资源

- `config/paths.py` 是路径的唯一来源：`DATA_DIR` 默认 `<仓库根>/data`，部署时可用环境变量覆盖；
  业务库默认 `sqlite:///<DATA_DIR>/boardgame_booking.db`，可用 `DATABASE_URL` 覆盖；
  checkpointer 固定为 `<DATA_DIR>/checkpoints.db`（SQLite，会有 `-wal` / `-shm` 文件）。
- 当前本地 `data/` 约 11 MB（业务库约 0.5 MB、checkpoints 约 6.7 MB + WAL）；`data/` 已在 `.gitignore`，不入库。
- 嵌入向量与 FAISS 索引在进程内维护；业务库、会话目录/消息、行为记录、turn 诊断都在 SQLite。
- 天气 MCP 是**本机 stdio 子进程**：`config/mcp_servers.py` 定位 `REPO_ROOT / mcp_servers / weather / server.py`，
  用 `sys.executable` 启动；需要仓库根保留 `mcp_servers/`，容器运行时还要能访问外网天气接口。
- 模板与静态资源在包内 `web/templates`、`web/static`，由 `paths.py` 按包目录推导；`REPO_ROOT` 先找
  `pyproject.toml` 的上级目录，找不到（装在 site-packages 的非 editable 安装）就回退到当前工作目录。
- 当前约束是**单进程单 worker**：共享数据库 router、checkpointer、`ChatRuntime.thread_lock`、进程内 FAISS
  与缓存都依赖单进程；不能开 `--workers > 1`，也不能多副本/自动扩缩容。`--reload` 仅限本地开发，不进镜像。

### 1.3 配置与安全现状

- 必填：`SESSION_SECRET`（缺失或仍是示例占位符时 `require_session_secret()` 直接拒绝启动）、
  `LLM_API_KEY` / `EMBEDDING_API_KEY` 等模型配置；详细项见 `.env.example`。
- `/health` 公开；`EXPOSE_FINGERPRINT=0` 时只返回 `{"ok": true}`，默认会暴露 git hash / pid / 知识库篇数；
  Docker 本机 compose 与生产都设为 0。`LANGSMITH_TRACING` / `LANGCHAIN_TRACING_V2` 打开会上报 prompt 与回复原文，
  Docker 本机 compose 与生产都关闭。
- 当前安全面（阶段 2 处理，公网前必须完成）：
  - `SessionMiddleware` 目前 `https_only=False`、`same_site="lax"`；
  - CORS 目前 `allow_origins=["*"]` 且 `allow_credentials=True`；
  - `/docs`、`/redoc`、`/openapi.json` 默认开启；
  - `/knowledge`、`/user_behavior`、`/host`、`/host_schedule` 页面公开；`/api/knowledge` 的增删改查与
    `/api/hosts` 读接口目前没有 `require_login` 保护；`/api/user_behavior_analysis/*`、聊天、会话接口已有登录校验；
  - 注册/登录开放且没有限流；没有管理员角色/白名单。
- 阶段 1 之前仓库没有任何部署文件；阶段 1 新增的文件见 §3。
- 分层约束：部署文件不应改变仓库分层；`data/`、`.env` 永不进镜像/仓库。

---

## 2. 分阶段路线

| 阶段 | 目标 | 范围 | 主要验收 |
|---|---|---|---|
| 阶段 1：本机 Docker Desktop | 先把当前应用装进容器并在本机完整跑通 | `Dockerfile`、`.dockerignore`、`compose.yaml`、`.env.example` 部署占位；只跑 `app`，HTTP 绑定 `127.0.0.1` | 镜像构建成功、非 root、单 worker、`/health` 无指纹、空卷首次种子/知识库初始化成功、重启后数据保留、天气 MCP 与聊天可用 |
| 阶段 2：公网最小安全改造 | 把任何要放上公网的入口收紧 | cookie Secure、CORS、关闭 docs、管理员白名单、注册开关、进程内限流、SQLite online backup；不改业务分层 | 新增安全/权限/限流/脱敏单测通过；现有测试基线保持通过；`docker compose config` 语法检查通过 |
| 阶段 3：VPS + Caddy | 正式公网部署与恢复演练 | 生产 override / `Caddyfile`、域名 HTTPS、Caddy 反代 SSE、备份恢复演练 | HTTPS 与跳转、cookie Secure、SSE 不缓冲、仅 Caddy 暴露 80/443、重建/恢复后数据一致 |

### 2.1 为什么先做本机 Docker Desktop

- 先在已有 Docker Desktop 上验证**镜像可构建、进程能启动、卷能持久化**，把打包问题和公网安全问题分开排查；
- 本机和 VPS 共用同一个 `Dockerfile` 与同一套应用代码，避免为“本地能跑”维护另一套镜像；
- 本机阶段不引入 Caddy、域名、HTTPS、公网防火墙变量，本机 compose **不能当作公网生产配置**。

### 2.2 非目标（当前阶段不做）

- 不做多 worker、多实例、自动扩缩容；不做数据库迁移到 PostgreSQL/外部 checkpointer；
- 不引入 Kubernetes、Serverless、消息队列、Redis；
- 不做 CDN 缓存聊天流式接口（SSE 必须直通）；
- 不做多租户、支付、邮件/短信验证、复杂权限矩阵；公网最小管理员白名单与限流在阶段 2 处理；
- 不自动把本机开发 `data/` 迁移进 Docker 卷（命名卷首次启动按空库种子初始化）。

---

## 3. 阶段 1：本机 Docker Desktop 容器化

### 3.1 拓扑

```text
Windows 宿主机（Docker Desktop，Linux containers）
  │  http://127.0.0.1:8001
  ▼
[ app: FastAPI + uvicorn --workers 1 ]  ← 容器内 0.0.0.0:8001
  ├─ /app/data（命名卷 boardgame_data）
  │    ├─ boardgame_booking.db
  │    └─ checkpoints.db（含 WAL/SHM）
  ├─ 天气 MCP stdio 子进程：/app/mcp_servers/weather/server.py
  └─ 出网 HTTPS：LLM / Embedding API、Open-Meteo
```

### 3.2 文件清单

1. **`Dockerfile`**：`python:3.12-slim`；创建固定 UID/GID `10001` 的非 root 用户 `app`；`WORKDIR /app`；
   复制 `pyproject.toml`、`src/`、`mcp_servers/` 后执行 `pip install --no-cache-dir --index-url "$PIP_INDEX_URL" .`
   （`PIP_INDEX_URL` 是可选构建参数，默认 `https://pypi.org/simple`；内网或下载慢时可改镜像源，不影响运行镜像）；
   `mkdir -p /app/data && chown -R app:app /app`；`USER app`；`EXPOSE 8001`；
   默认命令 `python -m uvicorn boardgame_booking.main:app --host 0.0.0.0 --port 8001 --workers 1 --proxy-headers`。
2. **`.dockerignore`**：排除 `.git`、`.venv`、`data/`、`*.db`、`*.sqlite*`、`.env`、`.env.*`（保留
   `.env.example` 给构建上下文外使用）、`tests/`、`docs/`、`.cursor/`、缓存、日志等；保留
   `pyproject.toml`、`src/`、`mcp_servers/`。
3. **`compose.yaml`**：compose 项目名 `boardgame-booking-local`；`app` 服务 `build: .`、`env_file: .env`、
   `environment` 覆写 `DATA_DIR=/app/data`、`EXPOSE_FINGERPRINT=0`、LangSmith 两个开关为 `false`；
   `ports: ["127.0.0.1:${APP_PORT:-8001}:8001"]`；`volumes: boardgame_data:/app/data`；
   `restart: unless-stopped`；`stop_grace_period: 30s`；`healthcheck` 用标准库 `urllib` 请求 `/health`，
   `start_period: 120s`；日志 `json-file`，`max-size=10m`、`max-file=3`；命名卷 `boardgame_data`。
4. **`.env.example`**：增加阶段 1 占位注释（`APP_PORT` 只决定宿主机回环端口；首次空卷启动需要
   Embedding Key 与外网；容器内固定 `DATA_DIR=/app/data`），不写任何真实密钥。

### 3.3 规则表

| 项 | 决定 | 行为 / 约束 |
|---|---|---|
| 基础镜像 | `python:3.12-slim` | 与开发运行时一致；构建期 `pip install --no-cache-dir .` |
| 构建上下文 | 仓库根目录 | 镜像中保留 `/app/pyproject.toml`、`/app/src`、`/app/mcp_servers`；`WORKDIR /app`，保证 `REPO_ROOT=/app` 与天气 MCP 路径 |
| 进程用户 | 固定 UID/GID `10001` 的非 root 用户 `app` | `/app/data` 归属该用户；named volume 首次挂载继承镜像目录归属 |
| 应用进程 | 单个 uvicorn worker | `--workers 1`；不写 `--reload`；不配置多副本 |
| 应用端口 | 宿主机只绑定 `127.0.0.1:${APP_PORT:-8001}` | `app` 容器内监听 `0.0.0.0:8001`；默认 `APP_PORT=8001`，与本机旧 uvicorn 冲突时可设 `8010` |
| 数据目录 | 命名卷 `boardgame_data` 挂 `/app/data`，`DATA_DIR=/app/data` | **不要把 Windows `./data` bind mount 进容器**；SQLite + WAL 在 Docker Desktop 文件共享上风险更高；业务库、checkpoints、诊断都在卷里 |
| 命名卷清理 | 默认保留命名卷；未经明确确认禁止 `docker compose down -v` | 清理前先用 `docker compose exec -T app python -c ...` 查 `users` / `bookings` / `conversations` / `conversation_messages` 行数，并用 `docker volume inspect <卷名>` 核对 `CreatedAt`；无法证明该卷是本次测试新建的，只能用 `docker compose down`（不加 `-v`）并保留卷 |
| 数据初始化 | 默认空卷启动 | 不设置 `SKIP_SYSTEM_INIT`；首次启动执行种子、知识库向量初始化；需要有效 Embedding Key 与外网；已有数据卷跳过种子 |
| 环境变量 | 宿主机 `.env`（不进镜像、不进 git）+ Compose `env_file` | `compose.yaml` 的 `environment` 只写非敏感覆写；`SESSION_SECRET` / 模型 Key 只在 `.env` |
| 健康检查 | 容器内 `python -c` 请求 `http://127.0.0.1:8001/health` | 不额外安装 curl；`EXPOSE_FINGERPRINT=0` 下期望 `{"ok": true}`；首次种子可能访问 Embedding API，`start_period` 120s 为初定值 |
| 平滑关闭 | `stop_grace_period: 30s` | 让 lifespan 关闭 `chat_runtime` / 数据库连接；重启会打断在途流式请求，属已知边界 |
| 指标与 trace | `EXPOSE_FINGERPRINT=0`；`LANGSMITH_TRACING=false`、`LANGCHAIN_TRACING_V2=false` | Compose 显式覆写，避免宿主机 `.env` 误开 trace/指纹 |
| 出网依赖 | LLM/Embedding API、Open-Meteo、天气 MCP 子进程 | Docker Desktop 默认 NAT 出网；首次构建拉取 Python 依赖、首次启动调用 Embedding API 都需要网络 |
| 镜像内容 | 不含 `.env`、`data/`、`.git`、`.venv`、测试与文档 | `.dockerignore` + Dockerfile 显式 COPY 双重约束 |

### 3.4 本机验收清单（阶段 1）

- [ ] `docker compose config --quiet` 无错误；不要把完整 `docker compose config` 输出贴到日志/终端，
      因为 compose 可能展开 `env_file` 里的真实密钥（阶段 2 起统一用 `--quiet` 或脱敏检查）；
- [ ] `docker compose build` 成功；镜像内存在 `/app/pyproject.toml`、`/app/src/boardgame_booking`、
      `/app/mcp_servers/weather/server.py`，不存在 `.env` 与 `data/`；
- [ ] 容器以非 root 用户 `app` 运行；`/app/data` 可写；启动日志出现种子 / 知识库 / 对话运行时初始化完成；
- [ ] `curl http://127.0.0.1:8001/health` 返回 `{"ok": true}`，不含 git hash / pid / 知识库篇数字段；
- [ ] 注册/登录可用；普通聊天正常回复；`/chat/stream` 能逐块输出；天气 MCP 在容器内能启动并返回天气事实与建议；
- [ ] `docker compose restart app` 或 `docker compose up -d --force-recreate`（不删卷）后，账号、历史消息、
      已落单预约、未完成 pending 仍在；
- [ ] `docker compose down` 后命名卷仍在；**未经明确确认禁止 `docker compose down -v`**。清理前先核对容器内数据行数与 `docker volume inspect <卷名>` 的 `CreatedAt`；无法证明该卷是本次测试新建的，只能 `docker compose down` 并保留卷；
- [ ] 新增安全开关/限流/备份等不在阶段 1 实施，留到阶段 2。

### 3.5 已知边界与排障

- 首次空卷启动 seed 需要有效 `EMBEDDING_API_KEY` 与外网；失败时看 `docker compose logs app`，不要在日志里打印 `.env`。
- 本机旧 `uvicorn` 可能占用 8001：先停旧服务，或用 `APP_PORT=8010 docker compose up -d`。
- **硬性禁令（2026-12-22 事故）**：`docker compose down -v` 会删除命名卷 `boardgame-booking-local_boardgame_data`（挂载 `/app/data`）；每次清理前必须查容器内 `users` / `bookings` / `conversations` / `conversation_messages` 行数并用 `docker volume inspect <卷名>` 核对 `CreatedAt`。无法证明该卷是本次测试新建的，只能执行 `docker compose down`（不加 `-v`）并保留卷；**未经用户明确确认禁止执行 `down -v`**。本次阶段 2 冒烟清理曾误删该卷中用户已有数据（含账号、预约、会话、checkpoints），且无法恢复。
- 不要把现有本地 `data/` 直接挂进容器或复制进仓库；需要迁入时先停旧服务，用 SQLite backup 或停服快照方式导入新卷，并单独记录。

---

## 4. 阶段 2：公网最小安全/运维改造

这些是公开放到公网前需要的最小项，不改变业务分层；均按环境变量配置，默认值保持本地开发可用。

1. **会话 cookie Secure**：`SessionMiddleware` 的 `https_only` 改由环境变量控制（如 `SESSION_COOKIE_SECURE=1`），
   生产 `.env` 设为 1，本地默认 false；登录后响应头的 cookie 带 `Secure; HttpOnly; SameSite=Lax`。
2. **CORS 收紧**：`CORSMiddleware` 的 `allow_origins` 从 `["*"]` 改由 `CORS_ORIGINS`（逗号分隔）读取，
   生产填 `https://<域名>`；默认保留本地 `*` 或 `http://127.0.0.1:8001`，并在启动日志打印当前值。
3. **关闭接口文档**：`ENABLE_DOCS=0` 时 `docs_url=None`、`redoc_url=None`；生产设 0，避免公网暴露
   `/docs`、`/redoc`、`/openapi.json`；开发默认开启。
4. **管理面保护**：当前 `/knowledge`、`/user_behavior`、`/host`、`/host_schedule` 页面和
   `/api/knowledge*`、`/api/hosts*` 没有登录保护。新增管理员白名单 `ADMIN_USERNAMES`（逗号分隔用户名）
   与 `require_admin`，保护管理页、`/user_behavior_analysis` 以及知识库/主持人全部接口（包括 `/api/hosts` 读接口）；
   普通用户只保留聊天/个人行为接口；未配置白名单时默认拒绝管理面（开发可在 `.env` 配置自己的用户名）。
   `/api/auth/me` 在已登录时返回 `is_admin`，首页对非管理员隐藏管理导航按钮。本阶段不新增用户表角色字段。
5. **开放注册控制**：新增 `ALLOW_REGISTRATION`（默认 true 保持本地测试）；公网初始化管理员后可设 0，
   关闭 `POST /api/auth/register`（返回 403/明确提示）；避免陌生人可注册后占用模型额度或触达管理面。
6. **基础限流**：单 worker 架构下使用进程内固定窗口（不引入 Redis），对 `POST /chat`、`POST /chat/stream`
   （共用 `chat` 桶）和 `POST /api/auth/login`、`POST /api/auth/register`（共用 `auth` 桶）按 client IP 限流，
   超限返回 429 并带 `Retry-After`；阈值用 `RATE_LIMIT_CHAT_COUNT` / `RATE_LIMIT_CHAT_WINDOW_SECONDS`、
   `RATE_LIMIT_AUTH_COUNT` / `RATE_LIMIT_AUTH_WINDOW_SECONDS` 配置，设为 0 可关闭该桶。
   默认 20 次/分钟、10 次/5 分钟是**初定值**、非上线设定；状态保存在单进程内存中，重启清零；
   阶段 3 反向代理后需确认 uvicorn 可信代理头配置，避免所有客户端共用 Caddy 的 IP。
7. **备份与清理工具**：
   - 已新增 `tools/backup_data.py`：用 SQLite online backup API 对 `boardgame_booking.db` 与
     `checkpoints.db` 做一致性快照到 `<DATA_DIR>/backups/<YYYYMMDD_HHMMSS>/`，避免直接拷贝带 WAL 的数据库文件；
     `--keep` 初定保留 7 份、只清理时间戳命名的旧快照；`--no-prune` 可关闭清理；
   - 清理检查点复用现有 `tools/prune_checkpoints.py --orphans --apply --vacuum`；镜像保留
     `/app/tools/backup_data.py` 与 `/app/tools/prune_checkpoints.py`，默认路径与容器 `/app/data` 一致；
   - 备份/清理频率（每日一次、保留 7 份）仍为初定值，备份失败告警与异地备份未做。
8. **测试**：新增 `tests/test_security.py`（开关解析、docs/cookie/CORS、管理员保护、注册开关、限流）与
   `tests/test_backup_data.py`（online backup、WAL、保留份数、CLI）；全量 **610 passed / 19 deselected**，
   部署配置用 `docker compose config --quiet`、构建与冒烟验证。

---

## 5. 阶段 3：VPS + Caddy HTTPS

### 5.1 拓扑

```text
Internet
  │  DNS A/AAAA → VPS 公网 IP
  ▼
[ Caddy :80 / :443 ]   ← 只暴露 80/443（HTTPS 自动签发与续期）
  │  reverse_proxy app:8001（flush_interval -1，SSE 不缓冲）
  ▼
[ app: FastAPI + uvicorn --workers 1 ]  ← 容器内网 8001，不发布到公网
  ├─ /app/data（命名卷 boardgame_data）
  └─ 出网 HTTPS：LLM / Embedding API、Open-Meteo
```

### 5.2 文件与规则（仓库配置已落地，VPS 上线待执行）

- 复用阶段 1 的 `Dockerfile` 与镜像，不维护第二份 Dockerfile；
- 新增 `Caddyfile`：
  - 站点地址 `{$APP_DOMAIN}`（只写域名，不带 `https://`）；Caddy 自动申请/续期证书并启用 HTTP→HTTPS 跳转；
  - `reverse_proxy app:8001` + `flush_interval -1`；`/chat/stream` 跳过压缩，避免 SSE 被压缩/缓存缓冲；
  - 安全头：移除 `Server`、HSTS、`X-Content-Type-Options`、`Referrer-Policy`；
  - `/health`、`/chat/stream` 设置 `Cache-Control: no-store`；访问日志输出到 stdout；
- 新增生产 compose override `compose.prod.yaml`（与基础 `compose.yaml` 叠加，不单独使用）：
  - `app` 用 `ports: !reset []` 清空宿主机端口发布，仅 `expose: "8001"` 在 Compose 内网；
  - `app` 增加 `FORWARDED_ALLOW_IPS: "*"`：app 端口未发布，只有内网 Caddy 能访问，信任其代理头让限流/日志拿到真实客户端 IP；
  - 增加 `caddy:2-alpine` 服务，`ports: ["80:80", "443:443", "443:443/udp"]`，`depends_on app: service_healthy`，
    挂载 `./Caddyfile:/etc/caddy/Caddyfile:ro`、`caddy_data:/data`、`caddy_config:/config`，日志轮转 10m × 3；
  - 已在 Compose v5.8.1 本机校验 `!reset` 语法；VPS 的 Compose 插件需支持 `!reset`（Docker Compose v2.24+ / 当前插件）；
- 新增生产 env 模板 `.env.production.example`：`APP_DOMAIN`、`SESSION_COOKIE_SECURE=1`、
  `CORS_ORIGINS=https://<域名>`、`ENABLE_DOCS=0`、`ADMIN_USERNAMES`、`ALLOW_REGISTRATION=0`、
  `EXPOSE_FINGERPRINT=0`、`LANGSMITH_TRACING=false`、`LANGCHAIN_TRACING_V2=false`、`SESSION_SECRET` 占位；
  不设 `SKIP_SYSTEM_INIT`；生产 compose 不发布 app 端口，不需要 `APP_PORT`；
- 启动命令（VPS 仓库根目录，`.env` 已从模板填好）：
  ```bash
  docker compose -f compose.yaml -f compose.prod.yaml -p boardgame-booking up -d --build
  ```
  注意：生产数据卷名随 `-p boardgame-booking` 变成 `boardgame-booking_boardgame_data`，与本地 `boardgame-booking-local_boardgame_data` 分离；
  已有数据卷时绝对不要执行 `down -v`；
- 数据：命名卷持久化；上线前做备份，升级前先备份；恢复演练见 §6；
- 安全与运维：`Caddy` 只暴露 80/443；`app` 只在 Compose 内网；SSH 密钥登录、限制来源；Docker 日志轮转。

---

## 6. 总验收清单（分阶段执行）

### 6.1 阶段 1（本机 Docker Desktop）

见 §3.4。完成后记录镜像大小、首次启动耗时、健康检查结果、卷名称与清理命令。

### 6.2 阶段 2（安全改造）

- [ ] 未登录/普通用户访问管理页面与知识库/主持人管理接口被拒（401/403）；
- [ ] 关闭注册后 `POST /api/auth/register` 被拒；超限请求返回 429；
- [ ] `curl https://域名/docs` → 404；`/health` 无指纹；`Set-Cookie` 含 `Secure; HttpOnly`；
- [ ] 备份工具生成可读快照并可恢复；安全开关/权限/限流测试通过。

### 6.3 阶段 3（VPS + Caddy）

> 以下需拿到真实 VPS、域名与 DNS 控制权后逐项执行；当前仓库配置已完成本机校验，但尚未实际上线。

- [ ] `GET https://域名/health` 返回 `{"ok": true}`，无指纹字段；HTTP 自动跳转 HTTPS，证书链正常；
- [ ] 注册/登录（若开放）或管理员预置账号正常；`/chat/stream` 经 Caddy 逐块输出（`curl -N` 无整体缓冲）；
- [ ] 重启/重建 app 容器（不删卷）后：账号、活跃会话、历史消息、已落单预约、未完成 pending 都还在；
- [ ] 天气 MCP 在 VPS 容器内可启动并返回天气事实与建议；备份快照可恢复；
- [ ] 失败/回滚演练：停 app 恢复备份 → 启动后 `/health` 正常、历史数据可读；新镜像失败不覆盖旧镜像；
- [ ] 明确记录：重启/升级会中断在途流式请求；SQLite 卷损坏时必须从备份恢复，不能靠多副本自愈。

---

## 7. 待标定项（初定值，不是上线设定）

| 项 | 当前初定/待定 | 说明 |
|---|---|---|
| VPS 规格与系统 | 1–2 vCPU / 2 GB / Ubuntu 或 Debian | 需实测内存峰值与 embedding/FAISS 占用；先买最小规格可升配 |
| 域名与 DNS | 一个真实域名 A 记录指向 VPS | Caddy 自动 HTTPS 的前提；无域名不能按主线公网运行 |
| 管理员方案 | `ADMIN_USERNAMES` 用户名白名单 | 是否改为用户表角色字段/邀请制待确认；涉及现有公开页面测试更新 |
| 注册策略 | 初始化管理员后可关闭注册 | 关闭后如何新增用户（管理员操作/邀请码）本阶段未定 |
| 限流阈值 | 聊天 20 次/分钟、登录注册 10 次/5 分钟 | 进程内固定窗口；真实流量观察后再调；必要时移到 Caddy/Cloudflare |
| 首次启动健康窗口 | `start_period` 120s、`stop_grace_period` 30s | 首次种子会访问 Embedding API；网络慢时可能需加大 |
| 备份 | SQLite online backup，每日一次，保留 7 份 | 频率、保留份数、是否异地（对象存储）待定；备份失败告警待定 |
| 日志 | Docker json-file 10m × 3 | 是否集中采集（向量/云端日志）本阶段不做 |
| 镜像/依赖 | python:3.12-slim、pip install . 无 lockfile | 是否引入锁文件/依赖审计属后续工程化项 |
| HTTP/3 | 已在 `compose.prod.yaml` 初定开启 `443/udp` | 先按 Caddy 默认启用 HTTP/3；若 VPS 防火墙/网络不需要可删掉 UDP 映射，仅保留 TCP 80/443 |
| `tools/` 是否进镜像 | 已复制 `tools/backup_data.py` 与 `tools/prune_checkpoints.py` | 容器内默认路径 `/app/data`；完整 `tools/` 其余开发/评估脚本仍不进镜像 |
| 本机 Docker 测试数据 | 默认全新命名卷；不自动导入现有 `data/` | 需要导入时另做停服快照或 online backup 导入，不把 `data/` 放进仓库/镜像 |

---

## 8. 实现顺序

1. 阶段 1：新增 `Dockerfile`、`.dockerignore`、`compose.yaml`、`.env.example` 部署占位；在本机 Docker Desktop
   构建镜像、空卷启动、验证健康/聊天/天气/重启持久化；记录到本文件 §9；
2. 阶段 2：公网最小安全改造（cookie Secure、CORS、docs 开关、管理员保护、注册开关、限流、备份工具）及单测；
3. 阶段 3：已新增 `Caddyfile`、`compose.prod.yaml`、`.env.production.example` 并完成本机配置校验；
   待 VPS/域名/DNS/密钥就绪后按 §6.3 执行上线与恢复演练；
4. 每阶段完成后同步更新 `docs/todo.md`、`docs/done.md`、`README.md` 测试/部署基线；完成全部后把部署待办剪到 `docs/done.md`。

---

## 9. 落地记录

### 9.1 阶段 1（本机 Docker Desktop）

- 环境：Windows Docker Desktop，Docker `29.10.2`、Compose `v5.8.1`，Linux containers。
- 新增：`Dockerfile`、`.dockerignore`、`compose.yaml`、`.env.example` 部署占位；`docs/deployment.md` 改为三阶段设计。
- 构建：`docker compose config --quiet` 通过；`PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple docker compose build` 成功，
  镜像 `boardgame-booking-ai-agent:local` 约 **681 MB**。本机直连 PyPI 下载慢且无 lockfile 触发 resolver 回溯，
  首次构建约 11 分钟；`PIP_INDEX_URL` 是可选构建参数（默认官方 PyPI）。
- 镜像检查：`uid=10001(app) gid=10001(app)`；`/app/pyproject.toml`、`/app/src/boardgame_booking/main.py`、
  `/app/mcp_servers/weather/server.py` 存在；`/app/.env` 与 `/app/data/boardgame_booking.db` 不存在；
  `/app/data` 归属 `app:app`。
- 启动：因本机开发服务占用 8001，使用 `APP_PORT=8010 docker compose up -d`（只绑定 `127.0.0.1:8010`）。
  空命名卷首次启动完成种子（27 条）与知识库（13 篇，调用 Embedding API）；日志出现「天气 MCP 已连接：server.py」；
  `/health` 返回 `{"ok": true}`；容器健康状态 `healthy`。
- 冒烟：注册测试账号并登录成功；首页 200；`/chat/stream` 聊天、预约确认与成功回复正常；
  预约后天气助手返回事实与建议（「很冷，注意防寒~」）。
- 持久化：`docker compose up -d --force-recreate` 重建 app 容器（保留命名卷）后，
  `users=1`、`bookings=1`、`conversation_messages=6`、`conversations=1` 均保留；原账号登录 200，
  会话最新消息接口返回 6 条；预约记录仍为 `璀璨宝石 / 2026-12-23 15:00 / booked / self_play`。
- 清理：验证后执行 `docker compose down -v` 删除本机测试容器、网络与测试卷 `boardgame-booking-local_boardgame_data`；
  保留本地镜像 `boardgame-booking-ai-agent:local`。未修改用户本地 `data/`。
- 偏差与后续：`Dockerfile` / `compose.yaml` / `.env.example` 增加可选 `PIP_INDEX_URL` 构建参数（为内网/慢网络保留，
  默认官方 PyPI）；暂无 lockfile，依赖解析耗时较长，锁文件/依赖审计留在后续工程化项。

### 9.2 阶段 2（公网最小安全改造）

- 配置层：新增 `config/security.py`，读取 `SESSION_COOKIE_SECURE`、`CORS_ORIGINS`、`ENABLE_DOCS`、
  `ADMIN_USERNAMES`、`ALLOW_REGISTRATION`、`RATE_LIMIT_*`；均在调用时读环境变量，`.env.example` 已补注释占位。
- HTTP 层：`main.py` 接入 docs 开关、cookie Secure、CORS 来源；新增 `web/rate_limit.py` 固定窗口限流中间件，
  按 app 实例保存状态，超限 429 + `Retry-After`；启动日志打印当前安全配置（不打印密钥）。
- 权限：`api/auth.py` 新增 `require_admin` / 注册开关检查；`/api/knowledge*`、`/api/hosts*` 全部加管理员依赖；
  `/knowledge`、`/user_behavior`、`/user_behavior_analysis`、`/host`、`/host_schedule` 页面加管理员保护；
  未配置白名单默认拒绝；首页对非管理员隐藏管理导航按钮。
- 备份：新增 `tools/backup_data.py`（online backup、WAL 一致性、保留份数清理、CLI）；Dockerfile 复制
  `tools/backup_data.py` 与 `tools/prune_checkpoints.py` 进镜像。
- 测试：`pytest -q` **610 passed, 19 deselected**；新增 `tests/test_security.py` 11 条和
  `tests/test_backup_data.py` 5 条；备份 CLI 对临时数据副本实跑生成 `backups/<timestamp>/boardgame_booking.db`；
  `node --check` 首页脚本语法通过；`docker compose config --quiet` 通过。
- Docker 冒烟：镜像重建后仍有 `uid=10001(app)`、681 MB，含 `config/security.py`、`web/rate_limit.py`、
  `tools/backup_data.py`、`tools/prune_checkpoints.py`；`APP_PORT=8010 docker compose up -d` 后 `/health` 正常，
  匿名访问 `/host`、`/host_schedule`、`/knowledge`、`/user_behavior`、`/api/hosts/`、`/api/knowledge/` 均 401，
  普通登录用户均 403；容器内 `python /app/tools/backup_data.py --keep 2` 成功生成
  `/app/data/backups/20261222_140112/{boardgame_booking.db,checkpoints.db}`；验证后清理测试容器与卷。
- **事故与教训（2026-12-22）**：上述冒烟清理执行了 `docker compose down -v`，误删命名卷中用户已有数据，
  随后重新 `up -d` 创建了空卷导致 `users=0`；以后清理前必须先核对容器内数据行数和
  `docker volume inspect <卷名>` 的 `CreatedAt`，无法证明卷属于本次测试时只用 `docker compose down`（不加 `-v`），
  未经用户明确确认禁止 `down -v`。

---

### 9.3 阶段 3（仓库配置落地，本机校验）

- **配置（本机校验）**：`Caddyfile` 通过 `caddy:2-alpine validate` → `Valid configuration`，
  自动启用 HTTP→HTTPS 跳转；`APP_DOMAIN=example.com docker compose -f compose.yaml -f compose.prod.yaml config --quiet` 通过：
  `services=[app, caddy]`，`app` 无发布端口、`expose=['8001']`，`caddy` 发布 `80/443 tcp + 443/udp`，
  volumes 为 `boardgame_data / caddy_config / caddy_data`。新增 `tests/test_deploy_config.py` 3 条守卫；
  `pytest -q` **613 passed, 19 deselected**，文档/架构守卫 17 passed。
  注：本机 Docker Hub 直连拉取 `caddy:2-alpine` 超时，配置校验使用 `docker.m.daocloud.io/library/caddy:2-alpine` 镜像；
  VPS 上线前需确认其 Docker 网络能拉取 Caddy 镜像，或改用可用镜像源。
- **未执行（需真实 VPS/域名/DNS/SSH 凭据）**：VPS 系统初始化与防火墙、DNS A/AAAA 记录、真实证书签发、
  `https://域名` 与 SSE 逐块输出验收、容器重建持久化、备份恢复与回滚演练；§6.3 清单保持未勾选。
- 阶段 3 未完成：部署待办仍在 `docs/todo.md` 中。
