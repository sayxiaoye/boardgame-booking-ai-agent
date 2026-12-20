# 项目技术亮点清单（Boardgame Booking AI Agent）

> 从 README、源码提炼，供简历编写时按需选取。每个亮点附带源码锚点、简历话术方向和可量化角度。  
> **口径**：单图编排 + 领域模块；不要写成多套独立 Agent 互调。

## 亮点 1：LangGraph 单图编排与跨回合续接

**源码锚点**：
- `src/boardgame_booking/graph/graph.py`
- `src/boardgame_booking/graph/subgraphs/commit.py`
- `src/boardgame_booking/graph/state.py`
- `src/boardgame_booking/graph/pending.py`
- `src/boardgame_booking/graph/nodes/`
- `src/boardgame_booking/api/chat_handler_graph.py`

**技术要点**：
- 一张 `StateGraph` 负责入口、草稿守卫、拆句理解、预约/咨询分发与提交子图。
- `pending` 结构化记录「问过什么、缺什么、答案回哪」；checkpointer 按 `thread_id` 跨进程恢复。
- 领域能力在 `src/boardgame_booking/domain/factual|consultant|booking`，节点只做编排；写库集中在 `commit_write`。

**简历话术方向**：
- "基于 LangGraph 构建单图对话编排：跨回合追问用 checkpointer + pending 续接，预约/咨询/事实问答由领域模块承接，避免多套 Agent 状态分叉。"
- "将复杂预约拆为意图理解、槽位收集、档期匹配、摘要确认与落单节点，单一写库点降低脏预约风险。"

**可量化角度**：主图/子图节点数、跨回合用例通过率、对话评估用例数、落单失败率、pending 接上率。

## 亮点 2：预约状态管理与智能主持人匹配

**源码锚点**：
- `src/boardgame_booking/domain/booking/booking_processor.py`
- `src/boardgame_booking/domain/booking/host_finder.py`
- `src/boardgame_booking/domain/booking/booking_database.py`
- `src/boardgame_booking/graph/nodes/booking.py`
- `src/boardgame_booking/graph/nodes/commit.py`

**技术要点**：
- 草稿维护游戏、人数、时间、时长、主持类型与点名主持人。
- `HostFinder` 查档期；指定主持人没空时按专长相似度推荐替代者并等待确认。
- 自助场次不占主持人档；组合冲突在追问前拦截。

**简历话术方向**：
- "实现自然语言预约的槽位收集与档期匹配，抽取游戏/人数/时间/主持类型，并结合主持人专长相似度做替代推荐。"

**可量化角度**：槽位抽取完整率、匹配成功率、替代推荐接受率、重复追问次数、预约完成率。

## 亮点 3：分层架构与依赖守卫

**源码锚点**：
- `README.md`
- `src/boardgame_booking/api/`
- `src/boardgame_booking/graph/`
- `src/boardgame_booking/domain/`
- `src/boardgame_booking/services/`
- `src/boardgame_booking/db/`
- `src/boardgame_booking/adapters/`
- `src/boardgame_booking/config/`
- `mcp_servers/`
- `tests/test_architecture.py`

**技术要点**：
- Web & Application → API → Orchestration → Domain → Services / Adapters → DB / MCP Servers；叶子层只有 `src/boardgame_booking/config/`、`src/boardgame_booking/domain/common/`；`adapters/` 属于 I/O 侧（只做协议连接，无业务判断）。
- 架构测试钉住：平级领域不互相顶层 import、services 不 import domain、图文档与代码一致。

**简历话术方向**：
- "设计可测试的分层边界，用架构守卫防止领域耦合与编排层反向依赖，支撑后续扩展到其他本地服务预约场景。"

**可量化角度**：分层数、守卫测试数、可复用服务数、回归模块数。

## 亮点 4：RAG 咨询与 FAISS 知识库检索

**源码锚点**：
- `src/boardgame_booking/services/knowledge_service.py`
- `src/boardgame_booking/domain/consultant/knowledge_retriever.py`
- `src/boardgame_booking/graph/nodes/consult.py`
- `src/boardgame_booking/api/knowledge.py`

**技术要点**：
- SQLite 存知识正文；FAISS 语义检索；未过阈值可观测 `best_score`。
- 咨询节点先查事实/目录，再走知识库，降低编造档期与人数的风险。

**简历话术方向**：
- "构建门店咨询轻量 RAG：SQLite + FAISS 承载规则与收费说明；确定性事实走查表，叙述性问题走检索生成。"

**可量化角度**：知识条目数、Top-K 命中率、检索延迟、未命中分数分布、咨询回答准确率。

## 亮点 5：用户行为记录与长期偏好记忆

**源码锚点**：
- `src/boardgame_booking/domain/user_behavior/behavior_recorder.py`
- `src/boardgame_booking/domain/user_behavior/pattern_analyzer.py`
- `src/boardgame_booking/domain/user_behavior/preference_manager.py`
- `src/boardgame_booking/domain/booking/preference_hints.py`
- `src/boardgame_booking/services/user_behavior_service.py`
- `src/boardgame_booking/db/models.py`

**技术要点**：
- 记录咨询/预约行为；落单后按规则提取 5 类偏好（时间段 / 时长 / 游戏 / 主持类型 / 偏好主持人）并累计置信度。
- 回访问候用注册称呼与偏好；偏好记忆已接回主图每轮（`turn_entry` 召回偏好快照 → 只在追问里给可见建议，用户确认后才入槽，不静默改槽）。

**简历话术方向**：
- "将会话草稿与跨会话用户偏好分层存储，用行为记录支撑个性化回访，减少从零介绍。"
- "实现了轻量级用户偏好长期记忆闭环：落单后按规则提取 5 类偏好并累计置信度；新会话每轮召回 top 偏好，作为澄清追问里的可见建议交给用户确认，而不是静默改写槽位。"

**可量化角度**：偏好字段数、行为记录数、重复询问减少比例、回访触达率。

## 亮点 6：行为分析与偏好沉淀（推荐未实现）

**源码锚点**：
- `src/boardgame_booking/domain/user_behavior/pattern_analyzer.py`
- `src/boardgame_booking/domain/user_behavior/facade.py`

**技术要点**：
- 已有行为记录、偏好模型与回访判定（30 天 / ≥2 单）。
- **没有**推荐生成，也没有调度器——原 `schedule` 骨架只打印"本次没有生成新的推荐"，已删除。
- 简历只能写"行为与偏好沉淀"，不要把方向说成能力。

**简历话术方向**：
- "把预约与咨询沉淀成用户偏好信号，用于回访判定与个性化问候；推荐生成列为后续方向。"

**可量化角度**：回访提醒触发数、偏好建议采纳率、坏 case 复盘数。

## 亮点 7：可配置模型 Provider 与 Embedding 匹配

**源码锚点**：
- `src/boardgame_booking/config/model_provider.py`
- `src/boardgame_booking/services/text_embedding.py`
- `pyproject.toml`

**技术要点**：
- Chat 与 Embedding Provider 分离；OpenAI-compatible 后端可切换。
- 知识检索与主持人专长匹配复用 Embedding 能力。

**简历话术方向**：
- "抽象 Chat/Embedding 工厂，降低领域代码对具体模型供应商的耦合。"

**可量化角度**：支持 Provider 数、Embedding 耗时、候选匹配数。

## 亮点 8：FastAPI 流式体验与发言协议

**源码锚点**：
- `src/boardgame_booking/main.py`
- `src/boardgame_booking/api/chat_handler_graph.py`
- `src/boardgame_booking/web/routes.py`
- `src/boardgame_booking/config/speakers.py`
- `src/boardgame_booking/graph/text.py`

**技术要点**：
- FastAPI + AsyncGenerator；`app.astream(stream_mode="values")` 每完成一个节点推送一次增量（节点级流式，非 token 级），预约成功先于天气作为第二条气泡到达。
- `[REPLY][谁]` / `[THOUGHT][谁]` 统一协议，前端按标签切段渲染正式回复与过程说明。

**简历话术方向**：
- "基于 FastAPI 流式接口输出编排结果，用发言人协议区分回复与思考片段，改善复杂预约等待体验。"

**可量化角度**：首段可见延迟、超时兜底成功率、流式接口成功率。

## 亮点 9：MCP 能力接入（已落地）+ RAG 知识层（应用内）

**源码锚点**：
- MCP：`src/boardgame_booking/adapters/mcp/weather_client.py`、`mcp_servers/weather/server.py`、`src/boardgame_booking/config/mcp_servers.py`
- RAG：`src/boardgame_booking/services/knowledge_service.py`、`src/boardgame_booking/domain/consultant/`、`src/boardgame_booking/graph/nodes/consult.py`

**技术要点**：
- 天气走本机 stdio MCP：客户端用 owner task 管 session，状态区分 `ok / no_city / out_of_range / upstream / timeout / error`（`out_of_range` = 超出约 15 天预报窗口），失败返回空串、落单文案照常输出。
- 服务端与客户端分离，启动方式集中在 `src/boardgame_booking/config/mcp_servers.py`；门店城市在 `src/boardgame_booking/config/store.py`，天气服务不猜默认城市。
- 知识检索仍是应用内 FAISS，未拆成独立 MCP 服务 —— 两者别混成"RAG over MCP"。

**简历话术方向**：
- "把天气查询封装为 MCP server，经 stdio 接入对话链路；超时或失败降级，不影响预约主流程。"
- "知识检索保持应用内 FAISS，MCP 只承载外部能力，边界清晰。"

**可量化角度**：MCP 调用超时/降级次数、落单文案完整率、知识命中率。

## 亮点 10：测试与工程化可信度

**源码锚点**：
- `tests/test_graph.py`
- `tests/test_architecture.py`
- `tests/test_smoke.py`
- `tests/test_user_behavior.py`
- `tests/test_eval_tools.py`、`tests/fixtures/conversations.json`
- `tests/test_turn_metrics.py`、`tests/test_llm_reliability.py`、`tests/test_langsmith_wiring.py`
- `tests/test_preference_memory.py`、`tests/test_preference_hints.py`、`tests/test_doc_conventions.py`
- `tools/eval_conversations.py`、`tools/eval_coverage.py`
- `.cursor/skills/setup-environment/`

**技术要点**：
- 覆盖图跨回合、分层守卫、事实意图、预约规则、冒烟与对话级评估；语料 35 条，`--report` 留档 `data/eval_reports/<时间戳>.json`，`tools/eval_coverage.py` 统计断言键/场景覆盖。
- 每轮指标落 `turn_diagnostics`：`elapsed_ms`（p50/p95）、`llm_calls`、`llm_error` 四分类；`LLM_TIMEOUT` / `LLM_MAX_RETRIES` 显式透传。
- LangSmith 靠环境变量零代码追踪 LangGraph 节点与 LLM；`@traceable` 只用在天气 MCP 这个非 Runnable 边界；单测硬关 tracing、数据目录指会话临时库。
- 具备一键环境配置 skill，降低复现成本。

**简历话术方向**：
- "围绕状态图跨回合、架构守卫、事实问答与预约规则建立多层测试；对话评估钉住轨迹级行为，报告留档并统计语料覆盖。"
- "为每轮对话记录耗时、LLM 调用次数与失败分类；接入 LangSmith 做单轮排查，单测硬关上传与临时库隔离。"

**可量化角度**：`pytest` 用例数、冒烟条数、对话评估用例数、报告留档份数、耗时 p50/p95、LLM 错误分类占比、演示成功率。
