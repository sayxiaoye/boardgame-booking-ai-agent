# Agent 层迁移说明（LangGraph）

## 一、现在的状态

| 项 | 状态 |
|---|---|
| Agent 编排 | ✅ 已全部由 `agent_graph/`（LangGraph StateGraph）承担 |
| Web 入口 | ✅ `web/routes.py` → `api/chat_handler_graph.py` |
| 跨回合状态 | ✅ 会话级 `pending` + `AsyncSqliteSaver`（跨进程保留） |
| 领域逻辑 | ✅ 未重写，全部复用 `agents/` 现有实现 |
| 测试 | ✅ 全量 **62 passed / 0 failed**（删掉 6 个只测旧编排的文件，保留并新增领域/跨回合用例） |
| 旧实现 | ✅ **已删除**：旧编排层、三个主控制器、三个死接口、旧测试一并移除 |

## 二、新架构

```
START → turn_entry ─┬─(取消)──────────────→ end_turn → END
                    ├─(接上 pending)──────→ dispatch
                    └─(否则) → split → understand → dispatch
dispatch ─┬─ book ────────────────────────→ commit_check
          ├─ consult ──────────────────────→ dispatch
          ├─ chat ─────────────────────────→ dispatch
          ├─ ask_unclear ──────────────────→ dispatch
          ├─ commit ───────────────────────→ commit_check
          └─ end ──────────────────────────→ end_turn

commit_check ─┬─ ask ────→ commit_ask ─────→ end_turn
              ├─ lookup ─→ commit_lookup ─┬─ summary → commit_summary → end_turn
              │                           └─ end ────────────────────→ end_turn
              ├─ write ──→ commit_write ──→ end_turn
              └─ end ─────────────────────→ end_turn
```

节点拆分原则：**按副作用拆，不按 if 分支拆**。

| 节点 | 副作用 |
|---|---|
| `turn_entry` | 纯（状态归并 + 时间归一） |
| `split` / `understand` / `dispatch` | 纯 / 一次 LLM / 纯路由 |
| `book` | 纯（改草稿） |
| `consult` | 读库 + 读知识库 |
| `commit_check` | 纯判断 |
| `commit_ask` | 写 pending |
| `commit_lookup` | 读库（查档期） |
| `commit_summary` | 纯 |
| `commit_write` | **唯一写库的地方** |
| `end_turn` | 纯 |

## 三、保留 / 重写 / 删除

### 保留（一行未改）

| 文件 | 用途 |
|---|---|
| `services/*.py` | 领域服务，作为端口注入 |
| `db/**` | 模型、仓储、会话 |
| `agents/factual/*`（`schedule` / `time_parse` / `intent` / `responder`） | 事实回答 + 时间解析，被 `consult` 与 `time_parser` 直接调用 |
| `agents/appointment/host_finder.py` | 查档 + 相似推荐 |
| `agents/appointment/appointment_database.py` | 落单 |
| `agents/appointment/message_builder.py` | 全部用户文案（**只新增了一个 `create_booking_summary`**） |
| `agents/appointment/appointment_processor.py` | 槽位校验规则（`update_history_from_data` 被 `book` 节点调用） |
| `agents/consultant/*` | 知识库 RAG（`consult` 节点调用 `process_consultation`） |
| `config/*` | 模型、时间、常量 |

### 重写

| 文件 | 处理 |
|---|---|
| `agents/task_classification/sentence_flow.py`（650 行） | 逻辑拆进 `agent_graph/nodes/*`；`split_fragments` / `parse_model_output` / `_SYSTEM` 三个纯函数被 `nlu.py` 直接 import 复用 |
| `agents/task_classification/classification_processor.py` | 由 `dispatch` 的条件边取代 |
| `agents/task_classification_agent.py` | 由 `ports.build_live_deps()` 取代 |
| `api/chat_handler.py` | 由 `api/chat_handler_graph.py` 取代（旧文件保留作对照） |

### 删除（可安全删）

| 文件 | 理由 |
|---|---|
| `agents/task_classification/state_manager.py` | `StateEnum` 三态机与图状态并存 = 第二真相源 |
| `agents/task_classification/agent_router.py` | 路由 → `add_conditional_edges`；`[THOUGHT]` 文案移到节点 |
| `agents/task_classification/task_classifier.py` | 只在 fallback 用，prompt 已覆盖 |
| `agents/task_classification/unrelated_handler.py` | 降级为固定回复 |
| `AppointmentProcessor` 里的 `AgentExecutor` / `create_openai_tools_agent` | **本来就是死代码**：`_attach_weather()` 直接调 `weather_tool._arun()`，从未走过 executor |

## 四、验收

```bash
pytest tests/test_agent_graph.py -q        # 11 passed
python -m agent_graph.demo                 # 五轮跑通，落库 1 条
python -m agent_graph.examples.live_chat   # 真实模型 + 真实库
pytest tests/ -q                           # 62 passed / 0 failed
```

真机跑出来的效果（`live_chat`）：

```
第 1 轮  主持人都谁有空      → 请问要查询哪个时间段的主持人档期？   pending 建立
第 2 轮  明天下午3点        → 2026-12-01 15:00 有空的主持人：陈屿、林可…   pending 消费
第 3 轮  那阿瓦隆怎么收费    → 开桌费 68 元/小时 + 专业主持 168 元/场 …   走知识库
```

## 五、剩余工作

1. ~~删旧实现~~ **已完成**：`agents/task_classification/*`、`task_classification_agent.py`、
   `appointment_agent.py`、`consultant_agent.py`、`api/chat_handler.py`、`api/task.py`、
   `api/appointment.py`、`api/consultation.py` 以及 6 个只测旧编排的测试文件全部移除。
   `StateEnum` / `SharedState` 三态机也一并删除。
2. ~~`tests/test_user_behavior_agent.py` 的 9 个失败~~ **已修**：
   那套用例测的是一个不存在的 API，已按真实实现重写；过程中修掉两个真 bug ——
   `BehaviorRecorder.get_user_behaviors` 漏传 `user_id`（永远返回空），
   `clear_preference` 把 None 写进 NOT NULL 字段（清除偏好一直失败）。
3. **启动钩子**：在 FastAPI lifespan 里预热 checkpointer，并注册 `close_checkpointer` 关闭。
4. **流式输出**：现在整段回复按 12 字符切片回吐（保留打字机效果）；
   若要 token 级流式，把 `end_turn` 换成 `astream_events`。
5. **评测**：`tests/test_agent_graph.py` 里的 11 个场景可以作为基线，
   再补"多轮意图漂移""长对话 pending 过期"两类。

## 六、两个关键设计决策

**为什么不用 `interrupt`**
跨轮追问是"本次运行结束、下次重新开始"，不是"同一次运行内暂停"。
用 `interrupt` 会让节点在 resume 时从头重跑，节点里的清理逻辑会重复执行 ——
正好会把 pending 又清一遍。所以：`追问 → END`，下轮 `START → turn_entry`。

**为什么 `pending` 是对象而不是布尔/字符串**
至少要能回答四个问题：答案该回哪个节点（`source`）、原来问的是什么
（`original_question`）、问的时候已知什么（`known`）、这句该按什么解析（`expected`）。
少一个，就会出现"答了但任务没接上"。
