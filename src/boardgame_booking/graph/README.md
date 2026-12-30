# graph —— LangGraph 编排层

**职责边界**：这个包不实现任何业务规则，只负责
**状态契约 / 路由 / 跨回合续接 / 副作用编排**。

槽位校验、查档、落单、知识库检索、文案，全部复用 `domain/` 下已有实现。

---

## 快速开始

```bash
# 离线演示（脚本化模型，不需要 API Key）
python -m boardgame_booking.graph.demo

# 真依赖跑一遍（真实模型 + 本地库，只读，不写预约）
python -m boardgame_booking.graph.examples.live_chat

# 跨回合回归测试
pytest tests/test_graph.py -q
```

---

## 文件职责

| 文件 | 作用 | 一句话 |
|---|---|---|
| `state.py` | 状态契约 | 两层：会话层（pending / draft / booking）/ turn 层 |
| `pending.py` | 待答问题 | create / first / resolve / expire / read_answer |
| `nlu.py` | 拆句 + 理解 | 拆句、意图与槽位理解 |
| `query.py` | 查询准备 | 经 `Deps` 端口清洗模型抽取的 `question_*`（host 对照 `factual.list_hosts()`、game 走 `catalog.resolve_game()`）+ `build_query` 拼装检索 query |
| `ports.py` | 端口 + 工厂 | 领域能力注入图节点的唯一入口 |
| `text.py` | 回复文案 | `[REPLY][谁]` / `[THOUGHT][谁]` 统一收口 |
| `nodes/` | 节点 | 按副作用拆分：entry / classify / booking / consult / commit / finish |
| `graph.py` | 主图接线 | 12 个节点（含 commit 子图与 weather_reminder）+ 条件边 + checkpointer |
| `tools/` | 公共工具层 | `readonly.py` 8 个只读工具 / `clarify.py` 澄清工具 / `middleware.py` 执行与澄清中间件 / `payload.py` 编码截断 |
| `subgraphs/commit.py` | 提交子图 | check / ask / lookup / summary / write |
| `subgraphs/consult_reason_act/` | 咨询 ReAct 子图（模型支持 `bind_tools` 时在 consult 节点内调用） | `state.py` 状态契约 / `prompts.py` 提示词 / `graph.py` 循环接线与 runner；工具从 `graph/tools/` 组合 |
| `demo.py` | 离线演示 | 五轮：咨询追问 → 预约追问 → 摘要 → 落单 |
| `examples/live_chat.py` | 真机验证 | 证明能接上你现有的 FactualResponder / 知识库 |

---

## 接进你的应用

```python
from graph import build_app, build_live_deps, conv_thread_id, open_sqlite_checkpointer

deps = build_live_deps(user_id="42", session_id="user-42")
saver = await open_sqlite_checkpointer()          # 进程启动时建一次
app = build_app(deps, checkpointer=saver)

config = {"configurable": {"thread_id": conv_thread_id("42", "default")}, "recursion_limit": 80}
state = await app.ainvoke({"user_input": user_input, "session_id": "user-42"}, config)
reply = state["replies"][0]
```

Web 层已经切过来了：`api/chat_handler_graph.py`（`web/routes.py` 用它）。

### checkpointer 的三条纪律

1. **启动时建一次，别每请求新建。** 连接有成本，而且 `AsyncSqliteSaver` 绑定事件循环。
2. **`thread_id` 按会话分，不按用户分。** 同一用户开两个窗口就会串 pending。
3. **进程退出前 `await close_checkpointer(saver)`。** aiosqlite 会养后台线程，不关的话进程退不掉
   （表现：测试跑完了但命令不返回）。

生产规模再大就换 `AsyncPostgresSaver`，接口一致。

---

## 为什么跨轮追问不用 `interrupt`

| | interrupt | 多轮对话（本项目） |
|---|---|---|
| 模型 | 一次 invoke 内部挂起，等人给值，继续**同一次**运行 | 一次 invoke 跑完就结束，下次**重新开始** |
| 适合 | 工具调用前的人工审批 | 追问后等用户下一句 |

用 `interrupt` 做追问会踩一个坑：**节点在每次 resume 时会从函数开头重新执行**，
所以节点里的"初始化/清理"会重复跑 —— 正好会把 pending 又清一遍。
官方文档也明确不建议在单节点里用 `while True + interrupt()` 循环。

所以这里的形状是：`追问 → END`，下一轮 `START → turn_entry`，状态由 checkpointer 复原。

---

## 扩展方式（加一个节点）

1. 在对应的 `nodes/*.py` 里加 async 函数，**只返回自己负责的字段**；
2. 在 `nodes/__init__.py` 的工厂里注册；
3. 在 `graph.py` 里 `add_node` + `add_edge` / `add_conditional_edges`；
4. 在 `tests/test_graph.py` 加一个跨回合用例。

---

## 踩过的坑（都写进了测试）

| 坑 | 表现 | 处理 |
|---|---|---|
| `replies` 用列表赋值 | 一句两问只答一个（后一个节点覆盖前一个） | 统一用 `text.push()` 追加 |
| 槽位回填存原文 | "周六下午3点" 直接入库 → `parse_datetime` 失败 | `turn_entry` 里 `time_parser` 归一 |
| 把"嗯"当时间 | 时间归一失败仍消费 pending | 归一失败就**不算答案**，pending 保留 |
| 答案里含"主持人" | 被误判成"在追问主持人" | `_asked_slot` 要求出现"请问" |
| 模型抽错人名 | 查询里塞进脏 host → 查不到 | `_host_names()` 过滤 |
| 模块级 `asyncio.Lock` | 跨事件循环报 `bound to a different event loop` | 不加模块级 Lock |
| `aiosqlite 0.22` | `Connection.is_alive` 被移除，langgraph 0.2.x 报错 | `pyproject.toml` 里锁 `<0.21` |

---

## 现状

- 本包是唯一的对话编排代码。
- 主图、commit 子图与 consult ReAct 子图的 mermaid 由 `tools/graph_mermaid.py` 导出，`tests/test_architecture.py::test_graph_doc_matches_code` 钉住不许落后。
- 回归以 `pytest`（单测 + 架构守卫）和 `pytest -m smoke`（真模型冒烟）为准；对话级评估见 `tools/eval_conversations.py`。
