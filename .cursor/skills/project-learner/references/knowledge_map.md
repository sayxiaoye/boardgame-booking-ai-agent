# 项目知识点地图 — Smart Appointment AI Agent

总计 40 个知识点。真实面试题 ID 来自 `../interview-prep/references/real_interview_questions.md`。

## D1 项目定位与整体架构

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D1.1 | 项目解决的业务问题与用户流程 | `README.md`, `app.py` | RQ01, RQ02, RQ03 |
| D1.2 | 分层职责与依赖方向（含编排层） | `README.md`, `api/`, `agent_graph/`, `agents/`, `services/`, `db/` | RQ01 |
| D1.3 | FastAPI 启动与 ChatRuntime lifespan | `app.py`, `api/chat_handler_graph.py` | RQ01 |
| D1.4 | Web/API/图/领域/Service/DB 端到端链路 | `app.py`, `api/chat_handler_graph.py`, `web/routes.py`, `agent_graph/graph.py` | RQ01, RQ10 |

## D2 单图编排与意图路由

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D2.1 | LangGraph 主图职责与节点拆分 | `agent_graph/graph.py`, `agent_graph/nodes/` | RQ08, RQ15 |
| D2.2 | NLU 拆句与意图理解 | `agent_graph/nlu.py`, `agent_graph/nodes/classify.py` | RQ08 |
| D2.3 | State / pending / checkpointer 跨回合续接 | `agent_graph/state.py`, `agent_graph/pending.py` | RQ09 |
| D2.4 | 条件边路由与提交子图 | `agent_graph/graph.py`, `agent_graph/commit_graph.py` | RQ08, RQ09 |
| D2.5 | 单图编排 vs 多 Agent 进程的取舍 | `agent_graph/`, `agents/` | RQ14, RQ15 |

## D3 预约流程与状态管理

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D3.1 | book / commit 节点主流程 | `agent_graph/nodes/booking.py`, `agent_graph/nodes/commit.py` | RQ01 |
| D3.2 | draft / booking / agreed_summary 字段设计 | `agent_graph/state.py`, `docs/draft-lifecycle.md` | RQ01 |
| D3.3 | 槽位抽取与归一 | `agent_graph/nlu.py`, `agents/appointment/input_parser.py`, `agent_graph/clock.py` | RQ11 |
| D3.4 | AppointmentProcessor 组合校验 | `agents/appointment/appointment_processor.py` | RQ11 |
| D3.5 | 推荐确认、取消与草稿守卫 | `agent_graph/nodes/guard.py`, `agent_graph/draft_policy.py` | RQ09, RQ11 |

## D4 RAG 知识库与分块策略

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D4.1 | 强结构数据不分块 / 走事实层 | `agents/factual/`, `services/host_service.py` | RQ04 |
| D4.2 | 长文本分块与知识写入 | `services/knowledge_service.py` | RQ04 |
| D4.3 | 知识加载、embedding 与 FAISS 索引 | `services/knowledge_service.py` | RQ05 |
| D4.4 | RAG 质量观测（best_score / 诊断表） | `agent_graph/diagnostics.py`, `tools/turn_stats.py` | RQ06 |
| D4.5 | 咨询节点：事实库 + 知识库 | `agent_graph/nodes/consult.py`, `agents/consultant/` | RQ13 |

## D5 主持人推荐与 Embedding/FAISS

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D5.1 | create_embedding_model 配置 | `config/model_provider.py` | RQ05 |
| D5.2 | 相似度匹配流程 | `services/text_embedding.py` | RQ05 |
| D5.3 | 主持人档案与档期推荐 | `services/host_service.py`, `agents/appointment/host_finder.py` | RQ04 |
| D5.4 | embedding 缓存与性能成本 | `services/text_embedding.py`, `services/host_service.py` | RQ10 |

## D6 用户行为学习与主动推荐

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D6.1 | 行为记录 | `agents/user_behavior/behavior_recorder.py` | RQ12 |
| D6.2 | 偏好管理 | `agents/user_behavior/preference_manager.py` | RQ12 |
| D6.3 | 模式分析 | `agents/user_behavior/pattern_analyzer.py` | RQ12 |
| D6.4 | RecommendationService 调度（生成逻辑待补） | `services/recommendation_service.py` | RQ12 |

## D7 API/Web/流式响应与延迟

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D7.1 | ProcessUserInput_stream 入口 | `api/chat_handler_graph.py` | RQ10 |
| D7.2 | ainvoke 后切块吐字（非图事件流） | `api/chat_handler_graph.py`, `agent_graph/nodes/finish.py` | RQ10 |
| D7.3 | Web routes 与前端协议 `[REPLY]`/`[THOUGHT]` | `web/routes.py`, `config/speakers.py`, `web/templates/` | RQ10 |
| D7.4 | 超时兜底与首段可见延迟 | `api/chat_handler_graph.py` | RQ10, RQ11 |

## D8 数据库与持久化

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D8.1 | SQLAlchemy models | `db/models.py` | RQ05 |
| D8.2 | db_router 与会话管理 | `db/db_router.py`, `db/base/session_manager.py` | RQ05 |
| D8.3 | Repository 模式 | `db/repositories/` | RQ05 |
| D8.4 | SQLite 本地化与 checkpointer | `db/`, `data/checkpoints.db`, `agent_graph/graph.py` | RQ05 |

## D9 模型配置、框架选型与工程化

| ID | 知识点 | 关键文件 | 关联真题 |
|----|--------|----------|----------|
| D9.1 | Chat LLM 与 Embedding provider 分离 | `config/model_provider.py`, `.env.example` | RQ05 |
| D9.2 | Qwen/OpenAI-compatible/Azure 配置 | `config/model_provider.py`, `.env.example` | RQ05 |
| D9.3 | LangChain + LangGraph 选型 | `requirements.txt`, `agent_graph/`, `agents/` | RQ07 |
| D9.4 | 评估体系（单测 / 冒烟 / 对话评估） | `tests/`, `tools/eval_conversations.py` | RQ11 |
| D9.5 | 分层守卫与环境配置 | `tests/test_architecture.py`, `.cursor/skills/setup-environment/` | RQ11 |
