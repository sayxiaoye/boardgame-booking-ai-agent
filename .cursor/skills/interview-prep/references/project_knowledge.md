# 项目知识锚点 — Boardgame Booking AI Agent

用于模拟面试时把问题落到真实代码和架构上。

## 总体架构

六层（方向朝下，不得反向）：Web & Application（`main.py`、`web/`）→ API（`api/`）→ Orchestration（`graph/`）→ Domain（`domain/<子模块>/`）→ Services / Adapters（`services/`、`adapters/`）→ DB / MCP Servers（`db/`、`mcp_servers/`）。  
叶子层只有 `src/boardgame_booking/config/` 与 `src/boardgame_booking/domain/common/`（谁都能依赖它们，它们不依赖任何人）；`src/boardgame_booking/adapters/` 与 `services/` 同属 I/O 侧，只做 I/O、没有业务判断：`adapters/` 只讲协议怎么连（MCP stdio、超时、错误翻译、拍平返回），不许 import 业务层（分层守卫 `tests/test_architecture.py`、适配器守卫 `tests/test_adapters_mcp.py`）。

关键入口：
- `src/boardgame_booking/main.py`: FastAPI 应用、lifespan、`ChatRuntime` 预热/关闭 checkpointer。
- `src/boardgame_booking/api/chat_handler_graph.py`: 按登录用户隔离的流式聊天；`app.astream(..., stream_mode="values")` 每跑完一个节点吐一段增量（`_new_segments` 去重；带 `reply_text` 的收尾快照跳过），是**节点级流式**，不是 token 级。
- `src/boardgame_booking/web/routes.py`: 页面与聊天接口（聊天需登录）。

## 编排：一张 LangGraph，不是多套 Agent 进程

关键代码：
- `src/boardgame_booking/graph/graph.py`: 主图（12 个节点）+ `AsyncSqliteSaver` checkpointer。
- `src/boardgame_booking/graph/subgraphs/commit.py`: 提交子图（check / ask / lookup / summary / write）。
- `src/boardgame_booking/graph/state.py`: session / turn 状态契约；`pending` 跨回合续接。
- `src/boardgame_booking/graph/pending.py`: 待答问题 create / resolve / expire / read_answer。
- `src/boardgame_booking/graph/nlu.py`: 拆句 + 意图理解（JSON）。
- `src/boardgame_booking/graph/ports.py`: 外部依赖端口与生产工厂。
- `src/boardgame_booking/graph/nodes/`: entry / guard / classify / booking / consult / commit / weather / finish。

领域模块（被节点调用，自己不做编排）：
- `src/boardgame_booking/domain/factual/`: 事实问答（档期、档案、游戏字段）。
- `src/boardgame_booking/domain/consultant/`: RAG 咨询。
- `src/boardgame_booking/domain/booking/`: 预约规则、主持人匹配、落单文案。
- `src/boardgame_booking/domain/user_behavior/facade.py`: 用户行为门面（记录 / 分析 / 回访文案，本身偏后台）；偏好读取已接回主图每轮（`turn_entry` 经 `Deps.preferences` 召回快照，只进追问建议，不静默改槽）。

面试答题要点：
- **对外口径**：单图编排 + 领域模块。不要答成「多个 Agent 各自跑、互相 RPC」。
- 若真题问「为什么多 Agent」：先澄清当前实现是职责拆分在模块、编排在一张图；再讲取舍——多 Agent 适合独立扩缩容/团队边界，本项目用单图是为了共享 `pending`/`draft`、单一写库点、轨迹可测。
- 跨轮追问不用 `interrupt`：本轮 `END`，下轮 `START`，靠 checkpointer 恢复。
- 唯一写库点：`commit_write`。

## MCP 接入（天气）

关键代码：
- `src/boardgame_booking/adapters/mcp/weather_client.py`: stdio MCP 客户端；**owner task**（`weather-mcp-owner`）独占 session 的 enter/call/exit，`stop()` 只 cancel 该 task，避免跨任务关闭。
- `mcp_servers/weather/server.py`: 独立 MCP server，stdio 暴露 `get_weather`；Open-Meteo，返回 `{"status","text"}` JSON。
- `src/boardgame_booking/config/mcp_servers.py`: 服务器注册表（脚本路径 / 调用超时 / env 白名单）；路径只有一份。客户端 5s > 服务端冷启动预算 4s。
- `src/boardgame_booking/config/store.py`: 门店城市唯一来源；独立节点 `weather_reminder`（`src/boardgame_booking/graph/nodes/weather.py`）显式调用 `fetch(CITY, when)`（`when` 取 `state["last_saved"]["start_time"]`），`commit_write` 只写库；天气服务本身没有默认城市。
- `src/boardgame_booking/graph/nodes/weather.py`（`weather_reminder`，独立节点）：落单成功后追加天气行；失败不影响预约结果，原因记进 `diag.weather`。`commit_write` 只写库。

面试答题要点：
- 只有一个 server、一个 tool，接入点是"落单成功后的附加文案"，不是模型的自主工具调用（没有 ToolNode 循环）。
- 不要说成"多 MCP 服务编排"；也不要说"RAG 已走 MCP"——知识检索仍是应用内 FAISS。
- 状态语义：`ok / no_city / out_of_range / upstream / timeout / error`（`out_of_range` = 预约日期超出约 15 天预报窗口）；查不到就不追加天气，不再吐假晴天。

## 预约流程

关键代码：
- `src/boardgame_booking/graph/nodes/booking.py`: 改草稿、确认/拒绝推荐。
- `src/boardgame_booking/graph/nodes/commit.py`: 缺槽追问、查档、摘要、落单。
- `src/boardgame_booking/domain/booking/booking_processor.py`: 组合校验、槽位更新规则。
- `src/boardgame_booking/domain/booking/host_finder.py`: 档期匹配与相似推荐。
- `src/boardgame_booking/domain/booking/booking_database.py`: 落单。
- `src/boardgame_booking/domain/booking/message_builder.py`: 用户可见文案。

要能解释：
- 必填槽：game、player_count、start_time、duration；非自助还要 host_type / host_name。
- 摘要确认（`yes_no`）只认词表，不接模型——判错会落单。
- 推荐主持人确认时草稿保留，不能提前 reset。

## RAG 与知识问答

关键代码：
- `src/boardgame_booking/services/knowledge_service.py`: 知识加载、向量索引、检索（含 `search_with_meta` / best_score）。
- `src/boardgame_booking/api/knowledge.py`: 知识接口（注意：管理面当前未强制登录）。
- `src/boardgame_booking/domain/consultant/`: 检索、提示词、回答生成。
- `src/boardgame_booking/graph/nodes/consult.py`: 先事实库、再知识库；清单类问题直接读游戏目录。

真实问题答题要点：
- 强结构数据（档期、人数、主持人档案）走事实层/目录，不交给 RAG 编。
- 叙述性内容（规则、收费、地址）走 FAISS + 生成。
- 小规模 SQLite + FAISS；阈值与未命中分数可从 `turn_diagnostics` 回看。

## 主持人匹配与 Embedding

关键代码：
- `src/boardgame_booking/services/text_embedding.py`: embedding 与相似度排序。
- `src/boardgame_booking/services/host_service.py`: 主持人数据与缓存。
- `src/boardgame_booking/domain/booking/host_finder.py`: 推荐入口。

## 用户行为学习与推荐

关键代码：
- `src/boardgame_booking/domain/user_behavior/behavior_recorder.py`
- `src/boardgame_booking/domain/user_behavior/pattern_analyzer.py`
- `src/boardgame_booking/domain/user_behavior/preference_manager.py`
- `src/boardgame_booking/domain/booking/preference_hints.py`（偏好的追问建议/规则）
- 推荐：**未实现**。原先那具 `schedule` 调度骨架只打印"本次没有生成新的推荐"，与推荐的数据层残留
  要做时重新设计——面试别说"有推荐闭环"。
- 偏好记忆接回对话：所有偏好只进追问、
  用户确认后才入槽；`turn_entry` 每轮召回偏好快照进 turn 态，
  `commit_ask` 用 `preference_hints` 生成提示/两选问句，`commit_lookup` 对偏好主持人先问再约。表述——
  「实现了轻量级用户偏好长期记忆闭环：落单后按规则提取 5 类偏好并累计置信度；新会话每轮召回 top 偏好，
  作为澄清追问里的可见建议交给用户确认，而不是静默改写槽位。」

## 模型与配置

关键代码：
- `src/boardgame_booking/config/model_provider.py`: `create_chat_model`, `create_embedding_model`；`LLM_TIMEOUT`（初定 30s）/ `LLM_MAX_RETRIES`（初定 1）透传给两个 Chat provider（非上线设定）。
- `.env.example`: MODEL_PROVIDER 与 EMBEDDING_PROVIDER 分离；`SESSION_SECRET` 必填；LangSmith 可选注释块（`LANGSMITH_TRACING` / `LANGSMITH_API_KEY` / `LANGSMITH_PROJECT` + 老拼写 `LANGCHAIN_TRACING_V2`）。
- `src/boardgame_booking/domain/common/llm_errors.py`: LLM 异常分四类（`timeout / rate_limit / auth / other`）+ contextvar 收集盒，各处 `except` 兜底前记录。

## 性能与评估

真实问题答题要点：
- 流式是**节点级**：`ProcessUserInput_stream` 用 `app.astream(stream_mode="values")`，每个节点跑完吐一段；token 级逐字当前未实现。
- 路径：用户请求 → `src/boardgame_booking/web/routes.py` → `ProcessUserInput_stream` → `astream(stream_mode="values")` → `_new_segments` 按增量发。
- 评估三层：`pytest`（单测+架构守卫；conftest 顶部把 `DATA_DIR`/`DATABASE_URL` 指会话临时库、按 `config/seed_*.py` 播种、并硬关 LangSmith tracing）→ `pytest -m smoke`（真模型）→ `tools/eval_conversations.py`（35 条多轮用例，四态 pass/flaky/fail/known，`--report` 留档 `data/eval_reports/<时间戳>.json`）；改语料后跑 `tools/eval_coverage.py` 看断言/场景覆盖。
- 每轮观测：`turn_diagnostics` 记 `elapsed_ms`（`turn_stats.py` 看 p50/p95）、`llm_calls`（聊天模型调用数，不含 embedding）、`llm_error ∈ timeout/rate_limit/auth/other`；失败分类由各处 `except` 兜底前记录，整轮异常打断时 chat 入口补一条 `stop_reason=error`。
- LangSmith：靠环境变量零代码追踪节点/LLM（`LANGSMITH_TRACING` + `LANGSMITH_API_KEY` + `LANGSMITH_PROJECT`，老拼写 `LANGCHAIN_TRACING_V2`）；`@traceable` 只有天气 MCP 一处（非 Runnable 边界）。
- Agent 好坏标准：任务成功率、槽位抽取、路由是否走对、pending 是否接上、RAG 命中/忠实性、落单正确性、首段可见延迟、LLM 失败分类占比。
