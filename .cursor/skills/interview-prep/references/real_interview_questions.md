# 真实面试问题池 — 桌游智能预约系统

本文是 Boardgame Booking AI Agent 的本地真实面试题库，收录 RQ01–RQ19。只收录明确指向“桌游预约系统 / 桌游智能预约系统 / 多 Agent 预约系统 / 预约系统 Agent”的问题。

严格排除：智能日历、邮箱 email_to_event、周杰伦演唱会工具调用、Response API、LoRA/RLHF 等其他项目或通用八股，除非用户明确要求做跨项目对比。

## 收录原则

1. 问题上下文必须直接出现“桌游”“桌游预约”“预约系统”“多 Agent 预约系统”或“预约系统 Agent”。
2. 紧跟在桌游预约项目介绍后的 RAG / LangChain / 多 Agent / 延迟追问，视为该项目追问。
3. 通用 Agent 问题只有在笔记中要求“结合桌游预约系统回答”时才纳入。
4. 每次模拟面试或真题打卡应优先覆盖高频问题：项目介绍、编排形态（含「多 Agent」真题的澄清答法）、RAG 存储/评估、LangChain 选型、延迟、Agent 评价、偏好记忆、MCP 天气、观测与 LangSmith。

## 真题列表

| ID | 真实问题 | 主题 | 适用场景 | 备注 |
|----|----------|------|----------|------|
| RQ01 | 简单介绍你的项目桌游智能预约系统，怎么去做的？ | 项目综述 | 开场题 | 高频，必须能 2-3 分钟讲清楚。 |
| RQ02 | 介绍一下桌游预约系统。 | 项目综述 | 开场题 | 与 RQ01 等价，可用于不同面试轮次。 |
| RQ03 | 桌游预约系统是你现在在做的吗？ | 项目定位 | 真实性/经历澄清 | 容易引出项目动机、业务合理性、简历包装风险。 |
| RQ04 | 你的项目是如何分块的？ | RAG 分块 | 技术深挖 | 笔记明确用桌游预约系统举例。 |
| RQ05 | 你的 RAG 系统中数据库是如何存储的？ | RAG 存储 | 技术深挖 | 紧跟桌游预约项目介绍后的追问。 |
| RQ06 | 你的 RAG 系统是怎么去评估系统质量的？ | RAG 评估 | 技术深挖 | 应结合检索质量、回答质量、业务成功率。 |
| RQ07 | 为什么用 LangChain 不用 Semantic Kernel？ | 框架选型 | 架构/工程选型 | 出现在桌游预约系统追问链路。 |
| RQ08 | 为什么设计成多 Agent？ | 编排架构 | 架构深挖 | **先澄清现状**：实现是 LangGraph 单图 + 领域模块，不是多 Agent 进程。再讲职责拆分动机与取舍。 |
| RQ09 | 有没有涉及同时要调多个 Agent，或者多个 Agent 之间还有依赖关系？ | Agent 编排 | 架构深挖 | 答图内节点顺序依赖（book→commit、consult↔dispatch）、pending 续接；不要编造 Agent 间 RPC。 |
| RQ10 | 端到端的延迟是多少？ | 性能指标 | 工程指标 | 指 Agent 从输入到第一个输出/最终输出的延迟。 |
| RQ11 | 你评价你的预约系统 Agent 好坏的标准是什么？ | Agent 评估 | 高频主管面 | 必考，需准备指标体系。 |
| RQ12 | 你的这个 Agent 项目任务完成得怎么样，有没有去学习？ | 学习/反思 | 主管面/系统能力 | 关注学习/反思在本项目如何落到行为记录与偏好置信度（不是自动改 prompt）、目标监控、持续优化。 |
| RQ13 | 有没有使用一些知识问答的功能？ | RAG 功能 | 经验确认 | 即“有没有做 RAG”。 |
| RQ14 | 你讲到的两个项目，两个项目最大的区别是啥？能否具体结合你的项目讲？ | 跨项目对比 | 包装识别 | 笔记明确对比邮箱项目与桌游预约系统。 |
| RQ15 | 多 Agent 系统和单 Agent 系统最大的区别是什么？彼此有什么优势？ | 多 Agent 理论 | 通用题结合项目 | 只有结合桌游预约系统时纳入。 |
| RQ16 | 你的用户偏好记忆是怎么接回对话的？怎么避免把一次偶然选择当成长期偏好，或静默改掉用户当前需求？ | 用户记忆/偏好闭环 | 技术深挖 | 源码落点：落单后按规则提取 5 类偏好并累计置信度；`turn_entry` 每轮召回快照；偏好只进澄清追问的可见建议，用户确认后才入槽，不静默改槽；偏好与目录建议不同时给两选问句；偏好主持人先问再约。 |
| RQ17 | 你的 MCP 接入具体是怎么做的？为什么只有一个 server 和一个 tool？ | MCP 天气 | 技术深挖 | 源码落点：stdio MCP 服务端 `mcp_servers/weather/server.py`、owner-task 客户端 `src/boardgame_booking/adapters/mcp/weather_client.py`、注册表 `src/boardgame_booking/config/mcp_servers.py`、门店城市 `src/boardgame_booking/config/store.py`；落单后 `weather_reminder` 节点追加天气，状态语义 `ok / no_city / out_of_range / upstream / timeout / error` 写 `diag.weather`（`out_of_range` = 超出约 15 天预报窗口）；不是 ToolNode 自主调用、不是多 MCP 编排、RAG 未 MCP 化。 |
| RQ18 | 你的 Agent 每轮运行怎么观测？如何定位一轮为什么慢、为什么失败？ | 观测/诊断 | 技术深挖 | 源码落点：`turn_diagnostics` 记 `elapsed_ms`（`tools/turn_stats.py` 看 p50/p95）、`llm_calls`（`LlmCallCounter` 只数 chat model，不数 embedding）、`llm_error ∈ timeout/rate_limit/auth/other`、`stop_reason`、`diag.path/top_score/best_score`；`LLM_TIMEOUT=30s` / `LLM_MAX_RETRIES=1`（初定）透传；整轮异常打断补 `stop_reason=error`。 |
| RQ19 | 你接了 LangSmith 吗？需要写很多埋点吗？ | LangSmith/可观测性 | 技术深挖 | 源码落点：`LANGSMITH_TRACING` + `LANGSMITH_API_KEY` + `LANGSMITH_PROJECT`（老拼写 `LANGCHAIN_TRACING_V2`）环境变量零代码自动追踪 LangChain/LangGraph 节点与 LLM；只有天气 MCP 这个非 Runnable 边界用 `@traceable`；`tests/conftest.py` 顶部硬关 tracing；FAISS/SQL 没加 span。 |

## 主题映射

| 主题 | 对应真题 | 推荐追问方向 |
|------|----------|----------------|
| 项目综述 | RQ01, RQ02, RQ03 | 业务问题、用户流程、分层架构、项目合理性。 |
| RAG | RQ04, RQ05, RQ06, RQ13 | 分块策略、FAISS/SQLite、embedding、检索/回答评估。 |
| 框架选型 | RQ07 | LangChain vs Semantic Kernel、项目为什么适合 LangChain。 |
| 编排/Agent 形态 | RQ08, RQ09, RQ14, RQ15 | 单图编排、pending/checkpointer、领域模块依赖、与多 Agent 方案的取舍。 |
| 性能 | RQ10 | 首 token 延迟、端到端延迟、流式输出、瓶颈定位。 |
| 用户记忆/偏好闭环 | RQ12, RQ16 | 落单后提取 5 类偏好并累计置信度；`turn_entry` 每轮召回；只进澄清追问可见建议、用户确认才入槽、不静默改槽。 |
| MCP/外部能力 | RQ17 | 单一 stdio weather server/tool；owner-task 客户端；注册表与门店城市单一来源；落单后 `weather_reminder` 附加天气、失败降级；不是 ToolNode 自主调用、RAG 未 MCP 化。 |
| 观测与可观测性 | RQ18, RQ19 | `turn_diagnostics`（`elapsed_ms` / `llm_calls` / `llm_error` / `stop_reason`）；`turn_stats` 分位数；`LLM_TIMEOUT` / `LLM_MAX_RETRIES` 初定；LangSmith 环境变量零代码追踪、`@traceable` 仅天气 MCP；测试关闭 tracing。 |
| Agent 评估与学习 | RQ11, RQ12 | 任务成功率、轨迹评估、学习/反思落到偏好沉淀与置信度、评估与观测。 |
