# 简历编写原则（大模型工程师方向）

## 1. 项目描述四段式结构

遵循"背景 -> 目标 -> 过程 -> 结果"逻辑：

- **背景**：业务场景与痛点。例：面向桌游等本地服务业，门店前台的咨询、主持人排班与预约确认。
- **目标**：技术目标。例：通过 LangGraph 单图编排、RAG 知识库和用户偏好记忆降低重复询问，提高预约推荐准确性。
- **过程**：关键实现。例：用 `graph` 统一跨回合状态与路由，领域模块承接预约规则、事实查询与知识检索。
- **结果**：量化效果。例：对话评估用例通过率、槽位抽取完整率、知识库 Top-K 命中、首段可见延迟。

## 2. 技术标签维度

| 维度 | 关键词示例 |
|------|-----------|
| Agent 架构 | LangGraph, StateGraph, Checkpointer, Pending Clarification, Domain Modules, Tool Calling |
| LLM 应用 | LangChain, Prompt Engineering, LLM Provider, OpenAI-compatible API, Streaming Response |
| RAG 检索 | RAG, FAISS, Embedding, Vector Search, Knowledge Base, Retrieval Quality |
| 预约业务 | Scheduling, Host Matching, Preference Learning, Dialogue State, Recommendation |
| 数据与工程 | FastAPI, AsyncGenerator, SQLAlchemy, SQLite, Repository Pattern, Layered Architecture |
| 测试评估 | Scenario Test, Conversation Eval, Smoke Test, Architecture Guard, Latency |

说明：真题里可能出现 "Multi-Agent" 问法；标签与话术优先写 **LangGraph / 单图编排**。若岗位 JD 强依赖 Multi-Agent 关键词，可写"职责拆分的 Agent 化模块 + 单图编排"，面试时按 `packaging_reference.md` 澄清。

## 3. 亮点挖掘与差异化策略

1. **介绍决策过程**：说明为什么用单张状态图而不是多套 Agent 进程，以及领域模块如何拆。
2. **展示问题解决能力**：信息缺失追问、主持人不可用推荐、知识库未命中、模型超时兜底。
3. **强调可复用性**：门店预约抽象为可迁移的本地到店服务自动化。
4. **突出结果**：预约完成率、重复询问、RAG 命中、延迟、测试与评估数量。
5. **保持可解释边界**：规划可以说，但不能冒充已落地。

## 4. 常见误区

| 误区 | 说明 |
|------|------|
| 大而空 | 不要只写"负责大模型 Agent"，要说明图节点、pending、检索怎么做 |
| 工具堆砌 | 只列 LangChain/FAISS 不解释业务价值 |
| 缺乏结果 | 没有量化或建议指标 |
| 逻辑混乱 | 模块很多但讲不清一句话如何进图、出回复 |
| 过度包装 | 把多 Agent 集群、多 MCP 服务编排、完整自学习说成已落地（MCP 目前只有一个 server、一个 tool） |
| 口径过期 | 仍写已删除的多 Agent 主控制器 / 旧聊天入口，而不写现行 `src/boardgame_booking/graph/` 单图路径 |

## 5. 改进建议

- 多用"设计/实现/构建/优化"，少用"参与/协助"。
- 每条 bullet：动作 + 技术方案 + 业务/指标结果。
- 背景段要有门店前台痛点。
- 技术栈顺序跟岗位：Agent 岗先写 LangGraph/编排；RAG 岗先写 FAISS/Embedding；后端岗先写 FastAPI/SQLAlchemy。
- 建议指标必须提醒用户按实测确认。
