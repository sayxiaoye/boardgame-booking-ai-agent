# 智能预约系统简历包装参考

> 原则：可以说"已有基础能力，并按成熟 Agent 项目的设计思路做了增强/规划"；不要把尚未完整生产化的能力说成已经全部落地。  
> **现行架构口径**：LangGraph **单图编排** + `src/boardgame_booking/domain/` **领域模块**；不是多套 Agent 进程互调。

## 总体叙事

将项目定位为：面向桌游门店等本地服务业的智能预约与服务咨询系统。

一句话表达：

"系统用一张 LangGraph 状态图编排对话（跨回合追问、路由、落单），把事实查询、RAG 咨询、预约规则和用户偏好记忆拆成领域模块，目标是降低前台重复沟通成本，提高预约成功率和偏好建议的贴合度。"

## 包装方向 1：Agent 记忆功能

**可以包装成**：短期会话状态 + 长期用户偏好。

**已有基础**：
- 短期：checkpointer 中的 `draft` / `pending` / `booking`（`src/boardgame_booking/graph/state.py`）。
- 长期：`UserBehavior`、`UserPreference`、`PreferenceManager`；落单后按规则提取 5 类偏好并累计置信度。
- 对话召回：`turn_entry` 每轮读偏好快照，`preference_hints.py` 把偏好写进澄清追问的可见建议，用户确认后才入槽，不静默改写槽位（这是建议，不是推荐系统）。
- 行为数据：预约/咨询后记录，供偏好与回访使用。

**简历推荐表达**：
- "设计分层记忆：会话草稿与待答问题支撑当前预约；落单后沉淀 5 类长期偏好，新会话每轮将其作为澄清追问里的可见建议交给用户确认，减少重复询问且不静默改写槽位。"

**不要这样写**：
- 不要写"完整长期记忆系统 / 自动压缩 / 商用级自演化"。
- 不要把偏好建议写成"推荐系统 / 自动改写槽位"。
- 不要声称做了单次噪声过滤 / 偏好衰减 / 多次确认机制。

## 包装方向 2：行为沉淀与回访判定（推荐未实现）

**可以包装成**：基于用户行为分析的偏好沉淀与回访判定基础；推荐生成只是后续方向。

**已有基础**：
- `BehaviorRecorder` / `PatternAnalyzer` / 回访问候判定（30 天 / ≥2 单）。
- **没有**推荐生成，也没有调度器——原 `schedule` 骨架与推荐数据层残留已删除；简历不要把推荐写成已落地能力。

**不要这样写**：
- 不要只写"Agent 会学习"；不要声称已自动改写 Prompt 或自动更新知识库。
- 不要写"推荐闭环 / 推荐调度框架 / 定时推荐"。

## 包装方向 3：编排形态（替代旧「父子多 Agent」说法）

**可以包装成**：中心状态图编排 + 专职领域模块执行。

**已有基础**：
- `graph` 主图 + commit 子图负责意图理解、路由、追问与落单。
- `src/boardgame_booking/domain/factual|consultant|booking` 负责领域能力；偏好建议由 `preference_hints.py` 生成，`UserBehaviorFacade` 本身偏后台。

**简历推荐表达**：
- "采用单图编排：图负责状态与副作用边界，领域模块负责预约规则、档期匹配与知识检索。"

**面试被问「为什么多 Agent」时怎么答**：
- 先澄清：实现是单图 + 模块，不是多 Agent 集群。
- 再讲职责拆分的动机（预约/咨询/事实数据源不同）。
- 最后讲取舍：多 Agent 利于独立扩缩与团队边界；本项目优先共享 pending/draft、单一写库与可测轨迹。

**不要这样写**：
- 不要声称子 Agent P2P 通信、动态拉起独立进程。
- 不要把意图分类/路由写成独立主控制器或路由器进程；现行入口是 `src/boardgame_booking/graph/` 单图节点。

## 包装方向 4：MCP 能力接入（已落地）+ RAG 知识层（应用内）

**可以包装成**：预约成功后经本机 stdio MCP 查询天气；知识检索仍是应用内 FAISS。

**已有基础**（都是源码，可被追问）：
- MCP 客户端：`src/boardgame_booking/adapters/mcp/weather_client.py` —— owner task 独占 session、调用超时、失败降级为空串并写 `last_status`。
- MCP 服务端：`mcp_servers/weather/server.py` —— stdio 暴露 `get_weather`，返回 `{"status","text"}`；Open-Meteo，无 API key。
- 注册表：`src/boardgame_booking/config/mcp_servers.py` —— `ServerSpec`（脚本路径 / 调用超时 / env 白名单），客户端按名字取。
- 门店城市：`src/boardgame_booking/config/store.py` 唯一来源；接入点是落单成功后追加一段天气，失败不影响预约结果。
- 轻量知识库：SQLite + Embedding + FAISS + `consult` 节点调用（**应用内**，不是 MCP）。

**不要这样写**：
- 不要把天气这条写成"多 MCP 服务编排"或"工具市场"——目前只有一个 server、一个 tool。
- 不要把 RAG 知识检索说成"已由 MCP Server 提供"；RAG 未 MCP 化。

## 包装强度分级

**保守版**（源码面试优先）：
- 写"LangGraph 单图编排的智能预约系统，含意图理解、预约槽位、RAG 咨询、用户偏好"。
- 少用"多 Agent""自我进化"。

**增强版**（Agent/LLM 岗）：
- 写"单图编排 + 领域模块；按分层记忆、偏好沉淀与回访判定方向增强；MCP 天气接入已落地，RAG 知识层拆分仍属规划"。
- 明确哪些是源码、哪些是规划。

**面试强化版**：
- 可用"状态图编排""长期偏好记忆""偏好沉淀与回访判定""MCP 天气接入"等词，但每个词要有锚点或边界。

## 一句话项目名候选

- 智能预约与服务咨询 Agent 系统
- 基于 LangGraph 的门店智能预约系统
- 单图编排 + RAG 的本地服务业预约助手
- 具备用户偏好记忆的智能预约与咨询系统

## 面试自圆其说检查

- claim 能对应到哪个文件/表/明确规划？
- 「记忆」能否讲到 `pending`/`draft` 与 `UserPreference`？
- 「编排」能否讲到主图节点、commit 子图、checkpointer，而不是虚构的多 Agent 总线？
- 「RAG/MCP」能否讲清：RAG 是应用内 FAISS，MCP 只承载天气这一个外部能力？
- 「学习/沉淀」能否落到行为记录与偏好沉淀（回访问候 / 偏好建议），而不是空泛学习、自动改 prompt 或声称推荐已实现？
