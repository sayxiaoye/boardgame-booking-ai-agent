# 部署设计（单机 VPS + Docker Compose）

> 状态：**设计稿（未实现）**
> 主线（2026-12-21 拍板）：**单机低配 Linux VPS + Docker Compose（单 worker）+ Caddy HTTPS 反向代理 + 持久化数据卷**。
> 本文件只定部署边界、文件清单、安全项与验收；确认后再写 Dockerfile / compose / Caddyfile / 运行代码改动。

---

## 1. 现状与代码事实

### 1.1 进程与启动

- 单体 FastAPI 应用：入口 `src/boardgame_booking/main.py` 的 `create_app()`，`lifespan` 启动时执行
  `initialize_system()`；关闭时释放 `chat_runtime`、数据库共享 router 和连接。
- 启动流程：`paths.ensure_data_dir()` → `bootstrap.seed.seed_all()`（只在空表写主持人 / 游戏 / 知识种子，已有数据跳过）
  → 初始化 `knowledge_service` → 预热 `chat_runtime`；任一步抛错会让应用启动失败。
- `SKIP_SYSTEM_INIT=1` 只用于本地前端走查/冒烟；**生产不能设置**，否则不初始化知识库与对话运行时。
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
  与缓存都依赖单进程；不能开 `--workers > 1`，也不能多副本/自动扩缩容。`--reload` 仅限本地开发。

### 1.3 配置与安全现状

- 必填：`SESSION_SECRET`（缺失或仍是示例占位符时 `require_session_secret()` 直接拒绝启动）、
  `LLM_API_KEY` / `EMBEDDING_API_KEY` 等模型配置；详细项见 `.env.example`。
- `/health` 公开；`EXPOSE_FINGERPRINT=0` 时只返回 `{"ok": true}`，默认会暴露 git hash / pid / 知识库篇数，
  **生产必须设为 0**。`LANGSMITH_TRACING` / `LANGCHAIN_TRACING_V2` 打开会上报 prompt 与回复原文，生产保持关闭。
- 当前安全面（部署前要处理）：
  - `SessionMiddleware` 目前 `https_only=False`、`same_site="lax"`；
  - CORS 目前 `allow_origins=["*"]` 且 `allow_credentials=True`；
  - `/docs`、`/redoc`、`/openapi.json` 默认开启；
  - `/knowledge`、`/user_behavior`、`/host`、`/host_schedule` 页面公开；`/api/knowledge` 的增删改查与
    `/api/hosts` 读接口目前没有 `require_login` 保护；`/api/user_behavior_analysis/*`、聊天、会话接口已有登录校验；
  - 注册/登录开放且没有限流；没有管理员角色/白名单。
- 仓库目前**没有任何部署文件**：无 Dockerfile、compose、Caddyfile、systemd unit；只有 `.env.example`。
- 分层约束：部署文件不应改变仓库分层；`data/`、`.env` 永不进镜像/仓库。

---

## 2. 目标拓扑与拍板规则

### 2.1 拓扑

```text
Internet
  │  DNS A/AAAA → VPS 公网 IP
  ▼
[ Caddy :80 / :443 ]   ← 只暴露 80/443（HTTPS 自动签发与续期）
  │  reverse_proxy app:8001（flush_interval -1，SSE 不缓冲）
  ▼
[ app: FastAPI + uvicorn --workers 1 ]  ← 容器内网 8001，不发布到宿主机
  ├─ /app/data（命名卷 boardgame_data）
  │    ├─ boardgame_booking.db
  │    └─ checkpoints.db（含 WAL/SHM）
  ├─ 天气 MCP stdio 子进程：/app/mcp_servers/weather/server.py
  └─ 出网 HTTPS：LLM / Embedding API、Open-Meteo
```

### 2.2 规则表

| 项 | 决定 | 行为 / 约束 |
|---|---|---|
| 主机 | 1 台低配 Linux VPS | 初定 1–2 vCPU / 2 GB RAM / 20 GB 磁盘，Ubuntu/Debian 类系统；规格与系统版本待标定 |
| 反向代理 | Caddy 容器 | 负责 HTTP→HTTPS 跳转、自动 TLS、安全响应头、SSE 不缓冲；只发布 80/443 |
| 应用进程 | `app` 容器单个 uvicorn worker | `--workers 1`；不写 `--reload`；不配置多副本；`restart: unless-stopped` |
| 应用端口 | 仅 Compose 内网 `expose 8001` | 不写 `ports: 8001:8001`，宿主机防火墙也不放开 8001 |
| 数据目录 | 命名卷挂到 `/app/data`，`DATA_DIR=/app/data` | 业务库、checkpoints、诊断/报告都在卷里；重建容器不丢；镜像和仓库不带 `data/` |
| 构建上下文 | 仓库根目录作为镜像构建上下文 | 镜像中保留 `/app/pyproject.toml`、`/app/src`、`/app/mcp_servers`；`WORKDIR /app`，保证 `REPO_ROOT=/app` 与非 editable 安装都能找到 MCP 脚本 |
| 进程用户 | 非 root 用户运行 app | 数据卷目录归属该用户；镜像不含 `.env`、`data/`、`.git`、`.venv` |
| 环境变量 | 服务器 `.env`（权限 600）+ Compose `env_file` | 不把 secret 写进 Dockerfile、compose 明文或仓库；`SESSION_SECRET`、模型 Key 只在服务器上 |
| 生产开关 | `DATA_DIR=/app/data`、`EXPOSE_FINGERPRINT=0`、`LANGSMITH_TRACING=false`、`LANGCHAIN_TRACING_V2=false` | `SKIP_SYSTEM_INIT` 不设置；启动必须完成种子/知识库/运行时初始化 |
| 平滑关闭 | Compose `stop_grace_period` 初定 30s | 让 lifespan 关闭 `chat_runtime` / 数据库连接；重启会打断在途流式请求，属已知边界 |
| 健康检查 | Compose healthcheck 请求容器内 `/health` | 使用标准库 `urllib`，不额外装 curl；`EXPOSE_FINGERPRINT=0` 下期望 `{"ok": true}`；`start_period` 初定 60s（首次启动可能含 embedding 调用） |
| 域名 | 一个指向 VPS 的域名，由 Caddy 自动签发 | 需要 DNS A 记录与 80/443 入站放行；暂无域名时不能走 Caddy 自动 HTTPS 主线 |
| 出网依赖 | LLM/Embedding API、Open-Meteo、天气 MCP 子进程 | VPS 需放行出网 HTTPS；模型/Embedding 域名与配额可用性需在部署环境验证 |
| 镜像构建 | 基于 `python:3.12-slim`，构建期 `pip install --no-cache-dir .` | 依赖从 `pyproject.toml` 安装；**不**用 `--reload`；保留 `tools/` 是否进镜像待标定 |

### 2.3 非目标（本阶段不做）

- 不做多 worker、多实例、自动扩缩容；不做数据库迁移到 PostgreSQL/外部 checkpointer；
- 不引入 Kubernetes、Serverless、消息队列、Redis；
- 不做 CDN 缓存聊天流式接口（SSE 必须直通）；
- 不做多租户、支付、邮件/短信验证、复杂权限矩阵；公网最小管理员白名单与限流见 §4；
- 不做历史 `data/` 数据迁移上云（本地库是开发数据；线上按空库首次启动+种子初始化）。

---

## 3. 文件与改动清单（待确认后实施）

### 3.1 新增部署文件

1. **`Dockerfile`**
   - `FROM python:3.12-slim`；设置 `PYTHONUNBUFFERED=1`、`PYTHONDONTWRITEBYTECODE=1`；
   - 创建工作用户（非 root）与 `/app/data` 目录并赋权；
   - `WORKDIR /app`，复制 `pyproject.toml`、`src/`、`mcp_servers/` 等必要文件，执行
     `pip install --no-cache-dir .`（非 editable；同时保留 `/app/pyproject.toml` 满足 `REPO_ROOT` 回退）；
   - 暴露 8001；默认命令：
     `python -m uvicorn boardgame_booking.main:app --host 0.0.0.0 --port 8001 --workers 1 --proxy-headers`；
   - 不包含 `.env`、`data/`、`.git/`、`.venv/`、测试缓存。
2. **`compose.yaml`**
   - `app`：`build: .`、`env_file: .env`、显式 `environment` 生产开关、`expose: ["8001"]`、
     `volumes: boardgame_data:/app/data`、`restart: unless-stopped`、`stop_grace_period: 30s`、healthcheck；
   - `caddy`：`caddy:2-alpine`（版本待标定）、`ports: ["80:80", "443:443", "443:443/udp"]`（UDP/HTTP3 是否开启待标定）、
     `volumes: ./Caddyfile:/etc/caddy/Caddyfile:ro`、`caddy_data:/data`、`caddy_config:/config`、
     `depends_on: app`、`restart: unless-stopped`；
   - 命名卷：`boardgame_data`、`caddy_data`、`caddy_config`；
   - 日志轮转初定：`json-file`，`max-size=10m`、`max-file=3`。
3. **`Caddyfile`**
   - 站点地址使用环境变量 `{$APP_DOMAIN}`（在 `.env` 配真实域名；不允许没有域名的公网 HTTP 明文上线）；
   - `reverse_proxy app:8001`，显式 `flush_interval -1` 保证 `/chat/stream` 的 SSE 分块立即下发；
   - 反向代理后加基本安全头：`Strict-Transport-Security`、`X-Content-Type-Options`、`Referrer-Policy`、
     `-Server`；不缓存 `/chat/stream`；`/health` 不缓存；
   - 访问日志输出到 stdout。
4. **`.dockerignore`**
   - 排除 `.git`、`.venv`、`data/`、`*.db`、`*.sqlite*`、`__pycache__`、`.pytest_cache`、`.env`、`.env.*`、
     `tests/`、`docs/`、`.cursor/`、日志与临时文件；保留 `pyproject.toml`、`src/`、`mcp_servers/`。
5. **`.env.example` 增补部署变量占位（不写真实值）**
   - `APP_DOMAIN`（Caddy 用）；安全改造涉及的 `SESSION_COOKIE_SECURE`、`CORS_ORIGINS`、`ENABLE_DOCS`、
     `ADMIN_USERNAMES`、`ALLOW_REGISTRATION`、限流阈值等；本阶段只加注释占位，不把真实密钥放进仓库。
6. **部署运维说明**：`docs/deployment.md` 本文件在实现落地后追加「§8 落地记录」；是否新增独立 `scripts/` 备份脚本待
   §3.2 第 5 条确认。

### 3.2 公网最小安全/运维改造（代码）

这些是公开放到公网前需要的最小项，不改变业务分层；均按环境变量配置，默认值保持本地开发可用。

1. **会话 cookie Secure**：`SessionMiddleware` 的 `https_only` 改由环境变量控制（如 `SESSION_COOKIE_SECURE=1`），
   生产 `.env` 设为 1，本地默认 false；登录后响应头的 cookie 带 `Secure; HttpOnly; SameSite=Lax`。
2. **CORS 收紧**：`CORSMiddleware` 的 `allow_origins` 从 `["*"]` 改由 `CORS_ORIGINS`（逗号分隔）读取，
   生产填 `https://<域名>`；默认保留本地 `*` 或 `http://127.0.0.1:8001`，并在启动日志打印当前值。
3. **关闭接口文档**：`ENABLE_DOCS=0` 时 `docs_url=None`、`redoc_url=None`；生产设 0，避免公网暴露
   `/docs`、`/redoc`、`/openapi.json`；开发默认开启。
4. **管理面保护**：当前 `/knowledge`、`/user_behavior`、`/host`、`/host_schedule` 页面和
   `/api/knowledge*`、`/api/hosts*` 没有登录保护。做法为新增管理员白名单 `ADMIN_USERNAMES`（逗号分隔用户名）
   与 `require_admin`，保护管理页与知识库/主持人读写接口；普通用户只保留聊天/个人行为接口；
   未配置白名单时默认拒绝管理面（开发可在 `.env` 配置自己的用户名）。是否把读接口 `/api/hosts` 也列为管理员
   接口、以及是否需要数据库角色字段，待标定；本阶段优先最小白名单，不新增用户表字段。
5. **开放注册控制**：新增 `ALLOW_REGISTRATION`（默认 true 保持本地测试）；公网初始化管理员后可设 0，
   关闭 `POST /api/auth/register`（返回 403/明确提示）；避免陌生人可注册后占用模型额度或触达管理面。
6. **基础限流**：单 worker 架构下使用进程内固定窗口（不引入 Redis），对 `POST /chat`、`POST /chat/stream`、
   `POST /api/auth/login`、`POST /api/auth/register` 按 IP + 路由限流，超限返回 429；阈值是**初定值**、
   非上线设定（如聊天 20 次/分钟、登录/注册 10 次/5 分钟），实现前确认具体数值与是否改为 Caddy/Cloudflare 层。
7. **备份与清理工具**：
   - 新增 `tools/backup_data.py`（或文档化运维命令）：用 SQLite online backup API 对
     `boardgame_booking.db` 与 `checkpoints.db` 做一致性快照到 `DATA_DIR/backups/<timestamp>/`，
     避免直接拷贝带 WAL 的数据库文件；保留份数初定 7 份、频率初定每日一次（初定值）；
   - 清理检查点复用现有 `tools/prune_checkpoints.py --orphans --apply --vacuum`（需保证容器内 `/app/data` 与工具默认
     路径一致，或让工具读 `DATA_DIR`）；清理前自动备份。
8. **日志/健康**：容器日志走 stdout 由 Docker 轮转；`/health` 生产只回 `{"ok": true}`；应用启动日志保留当前
   `startup_line` 但不得在公网响应中返回指纹。
9. **测试**：为上述环境开关/权限/限流/脱敏行为补单元测试，并保留现有 592 条基线；部署配置本身用
   `docker compose config`、构建与冒烟验证（见 §5）。

---

## 4. 公网安全检查表（上线前逐项过）

| 项 | 当前事实 | 目标状态 | 验证方式 |
|---|---|---|---|
| HTTPS | 当前无反向代理；cookie `https_only=False` | Caddy 80→443、自动证书；`SESSION_COOKIE_SECURE=1` | `curl -I http://域名` 跳转 https；登录响应 `Set-Cookie` 含 `Secure; HttpOnly` |
| CORS | `["*"]` + credentials | `CORS_ORIGINS=https://域名` | 跨域恶意外站请求被浏览器拦截；同域页面正常 |
| 接口文档 | `/docs` `/redoc` 开启 | 生产 `ENABLE_DOCS=0`，访问 404 | `curl https://域名/docs` → 404 |
| 管理面 | 知识库/主持人页面与 API 无登录 | `require_admin` 白名单保护；未登录/非管理员 401/403 | 访客访问 `/knowledge`、`POST /api/knowledge/` 被拒 |
| 注册 | 开放且无限流 | 初始化管理员后关闭注册或限流 | 非管理员注册返回明确拒绝；限流返回 429 |
| 模型额度 | 无配额/限流 | 至少聊天/登录限流；供应商侧设额度告警 | 压测/连续请求触发限流；检查账单告警 |
| 指纹 | `/health` 默认暴露版本/pid | `EXPOSE_FINGERPRINT=0` 只回 `{"ok": true}` | `curl https://域名/health` 不出现 git/pid/knowledge 字段 |
| Trace | 可通过 env 打开 LangSmith | 生产 `LANGSMITH_TRACING=false`、`LANGCHAIN_TRACING_V2=false` | 进程 env 与日志确认未上报 |
| 密钥 | `.env` 本地存放 | 服务器 `.env` 权限 600、不进镜像/仓库；Git 历史无真实 Key | `docker compose config`/镜像层无密钥；`docker exec env` 不误打日志 |
| 端口 | 本地 8001 直接可达 | 仅 Caddy 发布 80/443；app 只 expose 8001；SSH 限制来源 | 外部扫描 8001 不通；`docker compose ps` 确认端口映射 |
| 数据 | `data/` 忽略但无备份流程 | 命名卷 + 定期一致性备份 + 恢复演练 | 重建 app 容器后账号/会话/预约/pending 仍在；备份可恢复 |
| SSH/系统 | 未定义 | 密钥登录、禁用弱口令、系统更新；仅必要端口入站 | 公网端口扫描与 SSH 配置检查 |

---

## 5. 验收清单（实现后执行）

### 5.1 本地/构建层

- [ ] `docker compose config` 无错误，且展开结果不含真实密钥、不发布 app:8001；
- [ ] `docker compose build` 成功；镜像内存在 `/app/pyproject.toml`、`/app/mcp_servers/weather/server.py`、
  `/app/src/boardgame_booking`，不存在 `.env` 与 `data/`；
- [ ] 容器以非 root 用户运行；`/app/data` 可写；首次启动日志出现种子/知识库/对话运行时初始化完成；
- [ ] `pytest -q` 现有基线 + 新增安全开关/权限/限流测试全部通过（当前基线 592 passed, 19 deselected）；
- [ ] `node --check` 前端脚本不变（本次部署不改前端逻辑）。

### 5.2 部署后冒烟（手工/带真实依赖）

- [ ] `GET https://域名/health` 返回 `{"ok": true}`，无指纹字段；HTTP 自动 301/308 到 HTTPS，证书链正常；
- [ ] 注册/登录（若开放）或管理员预置账号能正常登录；cookie 带 `Secure`；退出后 session 失效；
- [ ] 聊天正常回复；/chat/stream 通过 Caddy 逐块输出（用 `curl -N` 或浏览器观察，无整体缓冲）；
- [ ] 预约追问跨轮 pending 可恢复；天气 MCP 在容器内可启动并返回天气事实与建议；
- [ ] 重启/重建 app 容器（不删卷）后：账号、活跃会话、历史消息、已落单预约、未完成 pending 都还在；
- [ ] 管理面未登录/普通用户不可访问；关闭注册后新注册被拒；超限请求返回 429；
- [ ] 备份脚本生成可读快照，停服恢复后数据一致；`prune_checkpoints.py` 能正常统计/清理。

### 5.3 失败/回滚演练

- [ ] 停 app（或编排层）恢复备份 → 重新启动后 `/health` 正常、历史数据可读；
- [ ] 部署新镜像前先备份；若新镜像启动失败（缺 Key / 初始化失败）不覆盖旧镜像，按文档回滚到上一镜像；
- [ ] 明确记录：重启/升级会中断在途流式请求；SQLite 卷损坏时必须从备份恢复，不能靠多副本自愈。

---

## 6. 待标定项（初定值，不是上线设定）

| 项 | 当前初定/待定 | 说明 |
|---|---|---|
| VPS 规格与系统 | 1–2 vCPU / 2 GB / Ubuntu 或 Debian | 需实测内存峰值与 embedding/FAISS 占用；先买最小规格可升配 |
| 域名与 DNS | 一个真实域名 A 记录指向 VPS | Caddy 自动 HTTPS 的前提；无域名不能按本主线公网运行 |
| 管理员方案 | `ADMIN_USERNAMES` 用户名白名单 | 是否改为用户表角色字段/邀请制待确认；涉及现有公开页面测试更新 |
| 注册策略 | 初始化管理员后可关闭注册 | 关闭后如何新增用户（管理员操作/邀请码）本阶段未定 |
| 限流阈值 | 聊天 20 次/分钟、登录注册 10 次/5 分钟 | 进程内固定窗口；真实流量观察后再调；必要时移到 Caddy/Cloudflare |
| 首次启动健康窗口 | `start_period` 60s、`stop_grace_period` 30s | 首次种子会访问 Embedding API；网络慢时可能需加大 |
| 备份 | SQLite online backup，每日一次，保留 7 份 | 频率、保留份数、是否异地（对象存储）待定；备份失败告警待定 |
| 日志 | Docker json-file 10m × 3 | 是否集中采集（向量/云端日志）本阶段不做 |
| 镜像/依赖 | python:3.12-slim、pip install . 无 lockfile | 是否引入锁文件/依赖审计属后续工程化项 |
| HTTP/3 | Caddy 443/udp 可选 | 先开 TCP 80/443 即可；UDP 开启与否按实际网络验证 |
| `tools/` 是否进镜像 | 待定 | 若要容器内直接跑备份/清理工具，需要复制 `tools/`；否则宿主机用临时容器/挂载执行 |

---

## 7. 实现顺序建议

1. 先写部署文件（Dockerfile / compose / Caddyfile / `.dockerignore`）与 `.env.example` 部署占位；
2. 再写公网最小安全改造（cookie Secure、CORS、docs 开关、管理员保护、注册开关、限流、备份工具）及单测；
3. 本地构建镜像 + Compose 起 Caddy/app，用临时数据卷完成 §5.1、§5.2 中的无外部依赖项；
4. 准备 VPS/域名/密钥，按 §5 做全量冒烟与恢复演练；
5. 落地后在本文件追加「§8 落地记录」，完成 `docs/todo.md` 中对应条目并剪到 `docs/done.md`，更新 README 基线数字。

---

## 8. 落地记录

（尚未实现；实现完成、验证通过后在此追加实际结果、偏差与未完成项。）
