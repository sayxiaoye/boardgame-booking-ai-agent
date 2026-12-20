# 项目知识点地图 — Boardgame Booking AI Agent

总计 45 个知识点。真实面试题 ID 来自 `../interview-prep/references/real_interview_questions.md`（RQ01–RQ19，与 `interview-prep` 共用同一份题库，不要复制）。

## D1 项目定位与整体架构

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D1.1 | 项目解决的业务问题与用户流程 | `README.md`, `src/boardgame_booking/main.py` | RQ01, RQ02, RQ03 |
| D1.2 | 分层职责与依赖方向（Web & Application → API → Orchestration → Domain → Services / Adapters → DB / MCP Servers；叶子层 `config/`、`domain/common/`） | `README.md`, `src/boardgame_booking/main.py`, `src/boardgame_booking/web/`, `src/boardgame_booking/api/`, `src/boardgame_booking/graph/`, `src/boardgame_booking/domain/`, `src/boardgame_booking/services/`, `src/boardgame_booking/adapters/`, `src/boardgame_booking/db/`, `mcp_servers/`, `tests/test_architecture.py` | RQ01 |
| D1.3 | FastAPI 启动与 ChatRuntime lifespan | `src/boardgame_booking/main.py`, `src/boardgame_booking/api/chat_handler_graph.py` | RQ01 |
| D1.4 | Web & Application / API / Orchestration / Domain / Services / Adapters / DB / MCP Servers 端到端链路 | `src/boardgame_booking/main.py`, `src/boardgame_booking/api/chat_handler_graph.py`, `src/boardgame_booking/web/routes.py`, `src/boardgame_booking/graph/graph.py`, `src/boardgame_booking/domain/`, `src/boardgame_booking/services/`, `src/boardgame_booking/adapters/`, `src/boardgame_booking/db/` | RQ01, RQ10 |

## D2 单图编排与意图路由

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D2.1 | LangGraph 主图职责与节点拆分 | `src/boardgame_booking/graph/graph.py`, `src/boardgame_booking/graph/nodes/` | RQ08, RQ15 |
| D2.2 | NLU 拆句与意图理解 | `src/boardgame_booking/graph/nlu.py`, `src/boardgame_booking/graph/nodes/classify.py` | RQ08 |
| D2.3 | State / pending / checkpointer 跨回合续接 | `src/boardgame_booking/graph/state.py`, `src/boardgame_booking/graph/pending.py` | RQ09 |
| D2.4 | 条件边路由与提交子图 | `src/boardgame_booking/graph/graph.py`, `src/boardgame_booking/graph/subgraphs/commit.py` | RQ08, RQ09 |
| D2.5 | 单图编排 vs 多 Agent 进程的取舍 | `src/boardgame_booking/graph/`, `src/boardgame_booking/domain/` | RQ14, RQ15 |

## D3 预约流程与状态管理

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D3.1 | book / commit 节点主流程 | `src/boardgame_booking/graph/nodes/booking.py`, `src/boardgame_booking/graph/nodes/commit.py` | RQ01 |
| D3.2 | draft / booking / agreed_summary 字段设计 | `src/boardgame_booking/graph/state.py`, `src/boardgame_booking/graph/draft_policy.py` | RQ01 |
| D3.3 | 槽位抽取与归一 | `src/boardgame_booking/graph/nlu.py`, `src/boardgame_booking/graph/clock.py` | RQ11 |
| D3.4 | BookingProcessor 组合校验 | `src/boardgame_booking/domain/booking/booking_processor.py` | RQ11 |
| D3.5 | 推荐确认、取消与草稿守卫 | `src/boardgame_booking/graph/nodes/guard.py`, `src/boardgame_booking/graph/draft_policy.py` | RQ09, RQ11 |

## D4 RAG 知识库与分块策略

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D4.1 | 强结构数据不分块 / 走事实层 | `src/boardgame_booking/domain/factual/`, `src/boardgame_booking/services/host_service.py` | RQ04 |
| D4.2 | 长文本分块与知识写入 | `src/boardgame_booking/services/knowledge_service.py` | RQ04 |
| D4.3 | 知识加载、embedding 与 FAISS 索引 | `src/boardgame_booking/services/knowledge_service.py` | RQ05 |
| D4.4 | RAG 质量观测（best_score / top_score） | `src/boardgame_booking/services/knowledge_service.py`, `src/boardgame_booking/graph/diagnostics.py`, `tools/turn_stats.py` | RQ06 |
| D4.5 | 咨询节点：事实库 + 知识库 | `src/boardgame_booking/graph/nodes/consult.py`, `src/boardgame_booking/domain/consultant/` | RQ13 |

## D5 主持人推荐与 Embedding/FAISS

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D5.1 | create_embedding_model 配置 | `src/boardgame_booking/config/model_provider.py` | RQ05 |
| D5.2 | 相似度匹配流程 | `src/boardgame_booking/services/text_embedding.py` | RQ05 |
| D5.3 | 主持人档案与档期推荐 | `src/boardgame_booking/services/host_service.py`, `src/boardgame_booking/domain/booking/host_finder.py` | RQ04 |
| D5.4 | embedding 缓存与性能成本 | `src/boardgame_booking/services/text_embedding.py`, `src/boardgame_booking/services/host_service.py` | RQ10 |

## D6 用户行为学习与推荐

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D6.1 | 行为记录 | `src/boardgame_booking/domain/user_behavior/behavior_recorder.py` | RQ12 |
| D6.2 | 偏好管理与对话召回（偏好只进追问建议；`turn_entry` 召回 → `commit_ask` 提示/两选 → `commit_lookup` 偏好主持人先问再约；门槛初定 1，一次落单即算偏好，无衰减/多次确认，防误用靠追问+确认） | `src/boardgame_booking/domain/user_behavior/preference_manager.py`, `src/boardgame_booking/domain/booking/preference_hints.py`, `src/boardgame_booking/graph/ports.py`, `src/boardgame_booking/graph/nodes/entry.py`, `src/boardgame_booking/graph/nodes/commit.py`, `src/boardgame_booking/graph/nodes/booking.py`, `src/boardgame_booking/domain/booking/host_finder.py` | RQ12, RQ16 |
| D6.3 | 模式分析 | `src/boardgame_booking/domain/user_behavior/pattern_analyzer.py` | RQ12 |
| D6.4 | 推荐能力（**未实现**，原调度骨架已删） | `src/boardgame_booking/domain/user_behavior/pattern_analyzer.py` | RQ12 |

## D7 API/Web/流式响应与延迟

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D7.1 | ProcessUserInput_stream 入口 | `src/boardgame_booking/api/chat_handler_graph.py` | RQ10 |
| D7.2 | `astream(stream_mode="values")` 节点级流式 | `src/boardgame_booking/api/chat_handler_graph.py`, `src/boardgame_booking/graph/nodes/finish.py` | RQ10 |
| D7.3 | Web routes 与前端协议 `[REPLY]`/`[THOUGHT]` | `src/boardgame_booking/web/routes.py`, `src/boardgame_booking/config/speakers.py`, `src/boardgame_booking/web/templates/` | RQ10 |
| D7.4 | 超时兜底（TURN_TIMEOUT / LLM_TIMEOUT）与首段可见延迟 | `src/boardgame_booking/api/chat_handler_graph.py`, `src/boardgame_booking/config/model_provider.py`, `src/boardgame_booking/graph/turn_metrics.py` | RQ10, RQ11 |

## D8 数据库与持久化

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D8.1 | SQLAlchemy models | `src/boardgame_booking/db/models.py` | RQ05 |
| D8.2 | db_router 与会话管理 | `src/boardgame_booking/db/db_router.py`, `src/boardgame_booking/db/base/session_manager.py` | RQ05 |
| D8.3 | Repository 模式 | `src/boardgame_booking/db/repositories/` | RQ05 |
| D8.4 | SQLite 本地化与 checkpointer | `src/boardgame_booking/db/`, `data/checkpoints.db`, `src/boardgame_booking/graph/graph.py` | RQ05 |

## D9 模型配置、框架选型与工程化

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D9.1 | Chat LLM 与 Embedding provider 分离 | `src/boardgame_booking/config/model_provider.py`, `.env.example` | RQ05 |
| D9.2 | Qwen/OpenAI-compatible/Azure 配置 | `src/boardgame_booking/config/model_provider.py`, `.env.example` | RQ05 |
| D9.3 | LangChain + LangGraph 选型 | `pyproject.toml`, `src/boardgame_booking/graph/`, `src/boardgame_booking/domain/` | RQ07 |
| D9.4 | 评估体系（单测 / 冒烟 / 对话评估+留档+覆盖统计） | `tests/`, `tools/eval_conversations.py`, `tools/eval_coverage.py`, `tests/fixtures/conversations.json` | RQ11 |
| D9.5 | 分层守卫、文档约定与环境配置 | `tests/test_architecture.py`, `tests/test_doc_conventions.py`, `.cursor/skills/setup-environment/` | RQ11 |

## D10 MCP 接入（天气）

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D10.1 | stdio MCP 客户端/服务端、owner task 与注册表 | `src/boardgame_booking/adapters/mcp/weather_client.py`, `mcp_servers/weather/server.py`, `src/boardgame_booking/config/mcp_servers.py`, `src/boardgame_booking/config/store.py` | RQ17 |
| D10.2 | weather_reminder 独立节点与失败降级 | `src/boardgame_booking/graph/nodes/weather.py`, `src/boardgame_booking/graph/graph.py`, `tests/test_adapters_mcp.py` | RQ17 |

## D11 观测与可靠性

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D11.1 | 每轮诊断表与耗时/调用指标（turn_diagnostics / turn_metrics / turn_stats） | `src/boardgame_booking/graph/diagnostics.py`, `src/boardgame_booking/graph/turn_metrics.py`, `tools/turn_stats.py`, `tests/test_diagnostics.py`, `tests/test_turn_metrics.py` | RQ11, RQ18 |
| D11.2 | LLM 超时/重试与 llm_error 分类 | `src/boardgame_booking/config/model_provider.py`, `src/boardgame_booking/domain/common/llm_errors.py`, `src/boardgame_booking/api/chat_handler_graph.py`, `tests/test_llm_reliability.py` | RQ18 |
| D11.3 | LangSmith 零代码追踪与 @traceable 天气边界 | `src/boardgame_booking/adapters/mcp/weather_client.py`, `tests/test_langsmith_wiring.py`, `tests/conftest.py` | RQ19 |
