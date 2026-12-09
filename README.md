# Smart Appointment AI Agent

Smart Appointment AI Agent 是一个面向桌游门店场景的智能预约与咨询系统。基于 FastAPI、LangChain、LangGraph、FAISS 和 SQLite：**一张状态图负责编排**（跨回合追问、路由、状态持久化），**按领域拆开的模块负责具体能力**（事实问答、RAG 咨询、预约规则、行为分析）。实现了登录隔离、事实查询、意图识别、知识问答、主持人档期匹配、预约管理、行为分析和回访提醒。

这个项目把门店前台的高频工作拆开处理：先确认是谁在说话，再判断这句话是在查档期、查游戏、预约，还是问店内知识。预约按游戏、主持类型、人数和时长匹配主持人；自助场次不占档。预约成功后可以带上天气说明，回访提醒则使用该用户自己的称呼、常玩游戏和常约主持人。

## 项目背景

桌游门店前台需要同时处理游戏咨询、人数校验、主持类型选择、主持人排班、顾客预约和偏好记录。游戏越多、主持人类型越细，人工前台越容易漏信息、排错人或排重档。

因此，本项目用 AI Agent 重构这一流程：让系统像智能前台一样理解用户需求。**一张 LangGraph 状态图负责编排**，咨询、预约、事实问答等能力落在领域模块里；行为分析偏后台，不在主对话图热路径。预约槽位是游戏、主持类型、人数和时长；自助场次不占用主持人。

## 核心能力

- **账号与隔离**：注册时保存用户名、密码哈希和称呼。聊天、预约和行为分析都绑定当前登录用户，每个用户有独立的对话状态。
- **事实查询**：在调用分类模型之前，直接回答点名主持人是否有空、当天空档、主持人介绍、游戏人数时长，以及“我的预约”。查完回到待分类，不写入咨询或预约行为。
- **智能任务分类**：其余输入再区分预约、知识咨询，或不支持的支付、统计和其他问题。已经进入预约或咨询后，后续句子继续走当前流程。
- **领域分工**：归类、咨询、预约、行为分析各自是独立的领域模块，由同一张状态图调度；节点只做编排，能力都在模块里。
- **RAG 知识咨询**：规则、地址、收费等叙述性问题走 FAISS 检索，再由大模型生成回答，支持流式输出。
- **智能预约管理**：按游戏目录、主持类型、人数、主持人专长和 `host_schedules` 档期匹配。指定主持人没空时推荐相似主持人并等待确认；自助场次直接保存，不占档。
- **用户行为分析**：预约和咨询记在当前用户名下。回访问候使用注册称呼、常玩游戏、常约主持人，以及 12:00–22:00 内的空闲时间。
- **预约结果里的天气**：预约写入成功后，经本机 stdio MCP（`mcp_servers/weather/server.py`，客户端在 `adapters/mcp/`）查询北京天气并写进成功提示。配置了 `OPENWEATHER_API_KEY` 时请求 OpenWeatherMap，否则使用固定的适宜天气说明。
- **Embedding 缓存优化**：通过数据库缓存和文件缓存减少重复向量计算，提高知识检索性能。
- **数据管理能力**：支持知识库、主持人和用户行为数据的管理，并在数据变化后自动维护索引。
- **日志与兜底机制**：保留关键处理过程日志，在信息不足或异常情况下提供更稳定的降级处理。

## 系统架构

分层方向只有一条：**上面的层可以调下面的层，反过来不行**。

```text
Web & Application      app.py、web/            页面、启动、lifespan
      ↓
API                    api/                    外部接口、按用户隔离、流式输出
      ↓
Orchestration          graph/            状态、路由、跨回合追问续接
      ↓
Domain                 domain/<子模块>/         意图理解、事实问答、预约规则、检索
      ↓
Services               services/               I/O 与外部适配：向量库、数据门面、后台调度
      ↓
DB                     db/                     模型、连接、Repository
```

**`services/` 不是"业务逻辑层"。** LangChain 时期它给 `agents/` 提供能力（预约操作、向量库、推荐）；
迁到 LangGraph 之后，编排进了 `graph/`、规则进了 `domain/`，这一层实际只剩**和外界打交道**：
SQLAlchemy 读写、FAISS、Embedding、密码哈希、调度线程、进程级缓存。

判据只有一条：**凡是"默认值 / 兜底 / 判定"，都属于 `domain/`；`services/` 只做 I/O。**
解析与默认值留在 domain，读知识库通过 `KnowledgeService`（方向朝下）。

`config/` 与 `domain/common/` 是**叶子层**：谁都能依赖它们，它们不依赖任何人。
里面放什么按「会不会随说话方式变」判断（守卫在 `tests/test_architecture.py`）：

| 东西 | 位置 | 判据 |
|---|---|---|
| 枚举 / 中文 / 一对一转换 | `config/host_types.py` | 改一次就不动 |
| 发言协议（`[REPLY][谁]`） | `config/speakers.py` | 同上 |
| 成句话（顿号、「，或」） | `domain/common/wording.py` | 随"我们想怎么说"变 |
| 判断与解析（"这句话算什么"） | `domain/common/` | 随"用户怎么说"变 |
| 文本形状（时间、时长、中文数字） | `graph/parse/` | 纯正则、无 IO、无模型 |
| I/O、外部系统、缓存 | `services/` | 有网络 / 磁盘 / 第三方 SDK，**没有业务判断** |

"这句话里有没有钟点"（`has_clock_hint`）这类**判断**住在 `domain/common/text_rules.py`，
而不是 `graph/parse/` —— 后者在编排层，领域层不该反向依赖它。
`tests/test_architecture.py::test_agents_never_import_the_orchestration_layer` 钉住这条。

## 对话编排（graph）

对话由一张 LangGraph 状态图驱动，节点按**副作用**拆分：纯状态 / 一次 LLM / 读库 / 写库 / 产生追问。

```text
START → turn_entry → draft_guard ─┬─(取消 / 守卫已问过)──→ end_turn → END
                                  ├─(接上待答问题)──────→ dispatch
                                  └─(否则) → split → understand → dispatch

dispatch ─┬─ book ───────→ commit ──→ end_turn
          ├─ consult ────→ dispatch
          ├─ chat ───────→ dispatch
          ├─ ask_unclear → dispatch
          └─ end ────────→ end_turn

commit（子图）: check ─┬─ ask / summary / write → END
                       ├─ lookup ──→（再判）check / ask / …
                       └─ end ────→ END
```

一共 11 个节点、一次 `invoke` 跑到 `END`；同一片段循环由 `dispatch` 回到自己完成。
**提交阶段是一块子图**（`commit`）：`commit_check` 分叉到 ask / lookup / summary / write，
其中 lookup 查不到人会回到 check 再查一次。子图和主图共用 `State`、共用 checkpointer。

关键设计：

- **先接答案，再分类。** 每次追问都会记成一条"待答问题"（`source` / `original_question` / `known` / `missing` / `expected`）。下一句进来先尝试归位，接上了就直接回到原业务节点，不再过分类。
- **两层澄清。** 语义层（听不懂你想干嘛）由 `ask_unclear` 负责；执行层（知道你要干嘛但缺人数/时间）由 `consult` / `commit_ask` 自己负责 —— 归类拿不到各业务的必填项，这一层必须业务自己判。
- **跨回合不用 interrupt。** 一次调用跑到 `END` 就结束，下次从 `START` 进，状态由 checkpointer 按 `thread_id` 恢复。 
- **只有一个写库点。** `commit_write`，其余节点都不写数据库。

上图对应的机器可读版本是 [`docs/graph.mmd`](./docs/graph.mmd)（主图）和
[`docs/graph_commit.mmd`](./docs/graph_commit.mmd)（提交子图内部），由 `tools/graph_mermaid.py`
从代码直接导出（`--check` 比对；测试 `test_graph_doc_matches_code` 钉住它不许落后于代码）。

更细的设计见 [`graph/README.md`](./graph/README.md)。

## 领域能力

图里的节点只做编排，具体能力都在 `domain/` 的子模块里。

### 咨询与知识问答

咨询 Agent 负责知识问答场景，使用 RAG 流程从知识库中检索相关内容，再结合大模型生成回答。

```text
咨询任务 → 检索 knowledge_documents → FAISS 相似度搜索 → 流式回答 → 写入当前用户的咨询行为
```

主要职责：

- 回答规则、玩法、地址、收费等知识库问题
- 从知识库检索相关内容并构建提示词
- 生成自然语言回答
- 回答结束后回到待分类

### 预约规则与档期匹配

预约 Agent 负责预约相关流程，包括解析用户输入、校验游戏和主持类型、匹配主持人、生成确认消息等。

```text
预约任务 → 解析槽位 → 校验游戏与主持类型 → 查询主持人档期 → 写入预约 → 天气说明
```

主要职责：

- 提取游戏、主持类型、人数、时间和主持人偏好
- 校验人数区间和该游戏允许的主持类型
- 在 `host_schedules` 中检查 12:00–22:00 的忙碌档期；没有忙碌记录视为有空
- 指定主持人没空时推荐相似主持人，确认前留在预约流程
- 自助场次写入预约，不占用主持人
- 信息不全时追问，并保留已经收集的槽位
- 预约写入成功后附上天气说明，然后回到待分类

### 用户行为分析

用户行为 Agent 更偏向后台智能分析，不完全依赖用户显式请求。它会根据交互记录、预约历史和偏好数据分析用户行为，为后续推荐提供依据。

```text
当前用户的行为记录 → 偏好分析 → 空闲档期 → 使用注册称呼生成回访问候
```

主要职责：

- 把咨询和预约记到当前用户
- 分析常玩游戏、常约主持人和常用时长
- 在营业时间内查找该主持人的空闲时段
- 生成回访问候。页面和接口都只看当前登录用户

### 事实问答

事实回复不是第六个分类标签。图在调用分类模型之前，用规则判断这句话能不能直接查库回答。

```text
待分类 → 事实问题 → 读取档期 / 主持人 / 游戏 / 我的预约 → 直接回复 → 回到待分类
```

可以直接回答的包括：

- 某位主持人在某个时刻是否有空，以及当天还有哪些忙碌时段
- 某位主持人在 12:00–22:00 的空档，或这个时刻谁有空
- 主持人的性别、专长和主持类型
- 游戏目录里的人数、建议时长和是否需要主持
- 当前用户自己的预约进度

相对时间会单独做一次解析。有空或没空由档期数据决定，不交给知识库猜测。规则、收费、地址仍走咨询 Agent。带有“我要预约”“帮我预约”的句子仍走预约 Agent。缺了主持人、游戏或时间时，只追问一次，然后回到待分类。

## 核心设计思想

### 1. 先接答案，再分类

每次追问都会记成一条**待答问题**（`source` / `original_question` / `known` / `missing` / `expected`）。
下一句进来先尝试归位：接上了就直接回到原业务节点，不再过分类。

这样"用户答的是上一句"这件事有**结构化的记录**，而不是靠模型的记性，
也不会因为换了一种说法就把上下文丢掉。

### 2. 能查表的问题不走知识库

档期、主持人资料、游戏目录字段和本人的预约进度都有确定数据。这些句子在分类之前直接查库。规则、地址、收费等叙述性内容才进入 RAG，避免模型编造人数、时长或档期。

### 3. 用用户行为让推荐更个性化

系统会把咨询、预约和偏好记在当前用户名下。回访问候会用到常玩游戏和常约主持人，而不是每次都从零开始介绍。

### 4. 分层不是口号，是有守卫的

每层只依赖下一层；`config/` 与 `domain/common/` 是叶子层，谁都能用、它们不用别人。
"什么放哪"的判据写在上面那张表里，并且**写成测试**（`tests/test_architecture.py`）：

- 平级领域不许顶层互相 import
- 不许重建 `config/constants.py` 这种"什么都能放"的模块
- 一句文案只能有一个口径（可选清单、追问句都只许定义一次）
- 文案里不许留未渲染的 `{}`（这个 bug 真发生过，用户看到了 `{host_type_choices()}`）

**`services/` 的边界**：它不许 import `domain/`（有测试钉住，现状 0 条），
也不该出现"默认值 / 兜底 / 阈值"这类判断 —— 出现即说明那段该在 `domain/`。
没有已知例外了：`store_hours` 已迁走；"改知识要清营业时间缓存"这件事因此落在
`api/knowledge.py` 的写接口上（services 不能反向调 domain），
守卫 `test_knowledge_writes_invalidate_hours` 钉住"谁写谁清"。

### 5. 为真实业务场景预留扩展空间

项目目前以本地 SQLite 和单体服务为主。天气已通过本机 stdio MCP 接入；知识库仍是进程内 FAISS。架构上还预留了模型提供商切换、独立 RAG/MCP 知识层、后台任务、缓存优化和云端部署的扩展方向。

## 架构图

![System Architecture](./architecture%20.jpg)

## 技术栈

- **后端框架**：FastAPI、Uvicorn
- **AI 框架**：LangChain、LangGraph（对话编排 + checkpointer）、MCP（天气工具 stdio 服务）
- **大模型接入**：兼容 OpenAI 格式的模型提供商，例如 Qwen、DeepSeek、Zhipu、OpenAI、Azure OpenAI
- **向量检索**：FAISS
- **数据库**：SQLite、SQLAlchemy
- **RAG 能力**：Embedding、向量索引、知识库检索、提示词构建
- **流式响应**：Python AsyncGenerator
- **前端页面**：Jinja2 模板、静态 CSS
- **登录会话**：Starlette SessionMiddleware 签名 cookie
- **天气**：本机 stdio MCP（`adapters/mcp/` 客户端 + `mcp_servers/weather/` 服务端）
- **配置管理**：python-dotenv
- **后台任务**：schedule。启动时会挂上推荐调度，具体推荐生成仍待补全

## 项目结构

```text
├── graph/                     # 对话编排（LangGraph StateGraph）
│   ├── graph.py                      # 主图 11 个节点接线 + checkpointer（AsyncSqliteSaver）
│   ├── subgraphs/commit.py           # 提交子图（check / ask / lookup / summary / write）
│   ├── state.py                      # 三层状态契约：session / draft / turn
│   ├── pending.py                    # 待答问题：创建、归位、过期
│   ├── nlu.py                        # 拆句 / 意图理解 / JSON 容错（含 host_type 枚举约束）
│   ├── ports.py                      # 外部依赖端口 + 生产工厂
│   ├── clock.py                      # 业务时刻（时区、ISO、展示格式入口）
│   ├── text.py                       # 回复行拼装（[REPLY][谁] 前缀、分段、去重）
│   ├── diagnostics.py                # 每轮诊断落库 + 汇总（tools/turn_stats.py 消费）
│   ├── parse/                        # 纯正则：中文数字、时长、时间形状
│   ├── nodes/                        # entry / guard / classify / booking / consult / commit / finish
│   └── examples/live_chat.py         # 真依赖验证脚本
├── domain/                          # 领域实现（不含编排）
│   ├── common/                       # 跨领域共用：判断（text_rules）、值（values）、文案（wording）
│   ├── factual/                      # 事实问答：意图规则表、档期计算、文案、时刻、营业时间
│   ├── consultant/                   # 知识检索、提示词、回答生成
│   ├── appointment/                  # 预约解析、主持人匹配、消息构建
│   ├── user_behavior/                # 行为记录、偏好管理、模式分析
│   └── user_behavior/facade.py       # 门面：记录 / 分析 / 回访文案
├── api/                             # API 编排层（按登录用户隔离）
│   ├── auth.py                       # 注册 / 登录 / 退出
│   ├── chat_handler_graph.py         # 流式聊天（走 graph，SSE）
│   ├── host.py                       # 主持人接口
│   ├── knowledge.py                  # 知识库接口
│   └── user_behavior_analysis.py     # 当前用户的行为分析与回访
├── services/                        # I/O 与外部适配（不放业务判断）
│   ├── appointment_service.py        # 预约表读写
│   ├── knowledge_service.py          # 知识库 + 向量检索（MIN_SCORE=0.6）
│   ├── host_service.py               # 主持人（含唯一缓存）
│   ├── game_catalog_service.py       # 游戏目录与校验
│   ├── recommendation_service.py     # 推荐调度（推荐逻辑仍是 TODO，只有调度骨架）
│   ├── text_embedding.py             # Embedding 与向量索引存取
│   ├── auth_service.py               # 注册 / 登录
│   ├── passwords.py                  # 密码哈希
│   └── user_behavior_service.py      # 行为表读写（内有一份无人调用的分析，待清理）
├── db/                              # 持久化层
│   ├── models.py                     # SQLAlchemy 模型
│   ├── db_router.py                  # 数据库路由
│   ├── base/                         # 会话与接口
│   └── repositories/                 # 各表 Repository
├── config/                          # 配置与契约（叶子层，零反向依赖）
│   ├── host_types.py                 # HostType + 中文 + 两个转换函数
│   ├── speakers.py                   # 发言人、[REPLY][谁] 前缀、协议判断
│   ├── time_config.py                # 北京时间、机器格式 / 展示格式
│   ├── fingerprint.py                # 启动指纹（git / 知识篇数 / pid）
│   ├── model_provider.py             # 模型与 Embedding 工厂
│   ├── settings.py                   # 应用配置
│   └── session_secret.py             # 登录 cookie 密钥校验
├── web/                             # 页面层
│   ├── routes.py                     # 页面路由
│   ├── templates/                    # Jinja2 模板
│   └── static/                       # 静态资源
├── tools/                           # 运维与评估脚本
│   ├── eval_conversations.py         # 对话级评估（跑真模型，四态：pass/flaky/fail/known）
│   ├── eval_pending_answers.py       # 语义判断评估（词表 / LLM / 混合）
│   ├── turn_stats.py                 # 每轮诊断汇总（检索最佳分、未命中阈值）
│   └── gen_factual_golden.py         # 事实问答快照生成
├── tests/                           # 单测 + 冒烟（tests/fixtures 存语料）
├── docs/                            # 设计文档
│   ├── graph.mmd / graph_commit.mmd  # 主图与提交子图（从代码导出，测试钉住）
│   ├── judgment-map.md               # 语义判断点盘点（哪些接模型、哪些永不接）
│   ├── draft-lifecycle.md            # 草稿与 pending 的生命周期
│   ├── observability.md              # 每轮诊断落库
│   ├── reply-style.md                # 文案规范
│   └── postmortem.md                 # 复盘：问题类型、根因、本轮教训
├── app.py                           # 应用入口（lifespan 管理 ChatRuntime）
├── requirements.txt
├── .env.example
└── README.md
```

## 快速开始

### 1. 创建虚拟环境

```bash
python -m venv .venv
```

Windows PowerShell：

```powershell
.\.venv\Scripts\Activate.ps1
```

Windows CMD：

```cmd
.venv\Scripts\activate.bat
```

macOS 或 Linux：

```bash
source .venv/bin/activate
```

### 2. 安装依赖

```bash
pip install -r requirements.txt
```

### 3. 配置环境变量

复制环境变量模板：

```bash
cp .env.example .env
```

Windows PowerShell 可以使用：

```powershell
Copy-Item .env.example .env
```

然后在 `.env` 中填写模型配置。项目支持 OpenAI 兼容格式的大模型与 Embedding 服务。`SESSION_SECRET` 必须换成一段足够长的随机字符串；缺失或仍是示例占位符时，应用拒绝启动。

```env
MODEL_PROVIDER=qwen
LLM_API_KEY=your_llm_api_key_here
LLM_BASE_URL=your_openai_compatible_chat_base_url_here
LLM_MODEL=your_chat_model_name_here

EMBEDDING_PROVIDER=qwen
EMBEDDING_API_KEY=your_embedding_api_key_here
EMBEDDING_BASE_URL=your_openai_compatible_embedding_base_url_here
EMBEDDING_MODEL=your_embedding_model_name_here

OPENWEATHER_API_KEY=

SESSION_SECRET=replace_with_a_long_random_string

# /health 要不要暴露 git hash / pid。生产设 0，只回 {"ok": true}
# EXPOSE_FINGERPRINT=0
```

数据库默认使用 `sqlite:///data/smart_appointment.db`。需要换路径时设置 `DATABASE_URL`。

常见配置方向：

- Qwen：使用阿里云百炼或 DashScope 的模型、Base URL 和 API Key。
- DeepSeek：可用于聊天模型，Embedding 可搭配其他兼容服务。
- Zhipu：可配置智谱的聊天模型和向量模型。
- Azure OpenAI：将 `MODEL_PROVIDER` 设置为 `azure`，并补充对应的 Azure OpenAI 环境变量。

### 4. 启动服务

```bash
python -m uvicorn app:app --host 127.0.0.1 --port 8001
```

直接运行 `python app.py` 也会监听 `127.0.0.1:8001`。端口被占用时，把命令里的端口改成其他值。

> **Windows 上别加 `--reload`。** 改 `.py` 会重启 worker，撞上重启窗口会打断在途对话（前端表现为白气泡）；
> 更麻烦的是它偶尔会进入半死状态：端口仍 `LISTENING`，但所有请求超时，只能重启进程。
> 需要热重载时，用 `--reload` 只跑前端调试，别在真机验证时用。
>
> 启动后看 `GET /health`：会打印进程的 git 版本、知识库篇数、是否带 `--reload`。
> 生产环境用 `EXPOSE_FINGERPRINT=0` 关掉它（只回 `{"ok": true}`）。

启动后可以访问：

- Web 页面：http://127.0.0.1:8001
- 登录：http://127.0.0.1:8001/login
- 注册：http://127.0.0.1:8001/register
- API 文档：http://127.0.0.1:8001/docs
- ReDoc 文档：http://127.0.0.1:8001/redoc

## 测试与评估

三层，各管一件事：

```bash
# 1) 单元 / 契约测试（默认跳过冒烟）
pytest

# 2) 端到端冒烟：真模型 + 真库 + 真图
pytest -m smoke

# 3) 对话级评估：27 条多轮用例，每条跑 N 遍，允许偶发（flaky）单独列出
.venv/Scripts/python.exe tools/eval_conversations.py --runs 2
```

当前基线：

| 项 | 数量 | 说明 |
|---|---|---|
| `pytest` | **367 passed / 19 deselected** | 含分层、协议、文案、单复数等守卫 |
| `pytest -m smoke` | 19 passed | 真模型，慢，默认不跑 |
| 对话级评估 | **27 条 × 2 遍全过** | 断言最终状态 + 轨迹（同一问题最多问几次） |

评估的判定分四态：`pass` / `flaky` / `fail` / `known`（已记录缺陷，通过反而要报喜）。
没全过的用例会连同**实际回复**追加到 `data/eval_failures.jsonl` —— 终端里的细节滚过去就没了，
而 flaky 只能事后看。

其余诊断工具：

```bash
python tools/turn_stats.py              # 每轮诊断汇总（检索最佳分、未命中阈值、缺参）
python tools/eval_pending_answers.py    # 语义判断：词表 / 纯 LLM / 混合 的准确率对比
```

每轮对话的走向（走了哪条路、检索最高分、命中几篇）落在 `turn_diagnostics` 表里，
`/health` 能看到当前进程的知识库篇数与代码版本。

## 主要页面

- 首页聊天与预约入口：`/`。发送消息前需要登录。
- 登录与注册：`/login`、`/register`
- 知识库管理：`/knowledge`，无需登录
- 主持人状态：`/host`，无需登录
- 主持人排班：`/host_schedule`，无需登录
- 用户行为分析：`/user_behavior`。页面可打开，读取分析和发送提醒时需要登录，并且只返回当前用户的数据。

## 后续规划

### 更强的 Agent 自主能力

- 增加 Agent 自我反思机制，让系统能够评估回答质量和预约成功率。
- 引入更完整的多轮推理链，提升复杂预约和冲突处理能力。
- 根据真实用户反馈优化推荐策略。

### 编排与观测增强

- 让编排层暴露事件流，前端可以按节点展示处理进度。
- 补上定时推荐任务里的实际生成逻辑，并让回访可以主动送到用户。
- 把预约、推荐、咨询之间的上下文记忆进一步合并。对话状态已经持久化在 `data/checkpoints.db`
  （按 `thread_id` 分会话），进程重启后 pending 还在 —— 有测试钉住这条。

### 生产化能力

- 为知识库和主持人管理补上权限控制。聊天、预约和行为数据已经按登录用户隔离。
- 实现分类结果里的支付和统计，目前这两类会回复暂不支持。
- 增加更完整的异常处理和边界场景覆盖。
- 优化向量检索性能、缓存策略和响应速度。
- 支持 Docker 部署、云数据库和更标准的日志监控。

## 项目价值

这个项目把 **LangGraph 单图编排 + 领域模块**、RAG、用户行为分析、预约调度放在桌游门店场景中验证，也可以作为学习 AI Agent 工程化、状态图编排、分层架构和业务自动化的综合实践项目。

对外口径注意：本仓库**不是**多套独立 Agent 进程互调；面试若被问「为什么多 Agent」，应如实说成「职责按领域拆模块，编排收敛成一张状态图」，再讲和多 Agent 方案的取舍。



