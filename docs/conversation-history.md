# 会话历史恢复（设计稿）

> 状态：**设计稿（未实现）**（2026-12-21）
> 拍板口径：**历史气泡一起恢复**；**新窗口/换设备自动接上最近一条会话**；**清空对话 = 只重置不保留、旧会话直接消失**。
> 补充口径（2026-12-21）：清空后旧窗口拿旧 `conversation_id` 再请求 → 服务端 **404** 并让前端提示刷新；
> 只写**完整或有兜底文案**的轮次，纯中断不写半截消息；`reset` 传不存在的会话 id 返回 **404**。
> 实现前不改代码；落地后的验证记录与实现偏差在本文末尾补。

---

## 1. 现状与代码事实

### 1.1 会话 id 与持久化

- 前端在 `src/boardgame_booking/web/templates/index.html`（约 506–519 行）用 `sessionStorage` 生成并保存 `conversation_id`：
  - 每个标签页一个 UUID（`crypto.randomUUID()`，无则时间戳+随机）；
  - 关闭标签页/新开窗口/换设备时取不到旧值；刷新同一标签页时保留。
- 聊天请求把 `conversation_id` 放在 POST `/chat/stream` 的 body 里；`ChatRequest.conversation_id` 可空，缺省回落为 `"default"`（`web/routes.py:36-40`）。
- 服务端 thread 键在 `src/boardgame_booking/graph/graph.py::conv_thread_id(user_id, conversation_id)`：
  `f"conv-{user_id}-{conversation_id or 'default'}"`。
- `src/boardgame_booking/api/chat_handler_graph.py::ProcessUserInput_stream` 把该 thread 放进 LangGraph 调用配置：
  `config={"configurable": {"thread_id": conv_thread_id(key, conversation_id)}}`。
- Checkpointer 是持久化的 SQLite 文件：`config/paths.py` 的 `CHECKPOINT_FILE = DATA_DIR / "checkpoints.db"`；
  `ChatRuntime.start()` 调用 `open_sqlite_checkpointer()`（`AsyncSqliteSaver`），`stop()` 调 `close_checkpointer()`。
  进程重启/重新部署只要 `data/checkpoints.db` 还在，旧 thread 的 `pending`/`draft`/`booking` 仍在。
- 登录身份：`api/auth.py::require_login` 从签名 session cookie（`request.session["user_id"]`）取当前用户；
  `/chat/stream`、`/chat/reset` 都先 `require_login`；`user_id` 不来自客户端入参。

### 1.2 界面与可恢复内容的缺口

- 页面加载时只渲染欢迎语；**没有任何读取历史消息的接口或前端逻辑**，关闭/刷新后聊天区清空。
- `graph/state.py` 的 `history` 只保留最近 `HISTORY_KEEP = 6` 轮（`graph/nodes/finish.py`），且只给 NLU 指代消解用，不是完整会话记录；每轮 turn 层字段会被 `entry.RESET` 重建。
- 现有表中没有"会话目录"或"聊天消息"：
  - `user_behaviors.conversation_id` 只在预约/咨询等行为记录时写入，不是每轮都有；
  - `turn_diagnostics` 没有 `conversation_id` 列，只保留 7 天；
  - 没有 `conversations` / `conversation_messages` 表。
- 现有 `POST /chat/reset?conversation_id=...`（`web/routes.py`）只调用 `ChatRuntime.reset_thread` 删 checkpointer 的 thread，不做其它记录清理；前端成功后调用 `newConversationId()` 生成新 id 并清空聊天区。
- `web/routes.py` 与 `ChatRuntime` 当前按用户缓存 app（`apps: OrderedDict[user_id → app]`），所有会话共享同一个 checkpointer 与同一个用户级 deps。
- 当前测试基线：`pytest -q` 573 passed, 19 deselected；对话评估 35 条 pass。

---

## 2. 拍板规则

| 项 | 决定 | 行为/约束 |
|---|---|---|
| 恢复范围 | **历史气泡 + 会话状态一起恢复** | 打开页面能看到历史 user / assistant 气泡；下一次发言复用同一 `conversation_id` / `thread_id`，旧 `pending` / `draft` 继续有效 |
| 新窗口/新标签/新设备 | **自动接上最近一条会话** | 页面加载时若当前标签页没有 `conversation_id`，从服务端取该用户最近一条会话（含消息）自动恢复，并写回 `sessionStorage` 供本标签页继续使用 |
| 清空对话 | **只重置不保留，旧会话直接消失** | 删除该会话的 `conversation_messages`、`conversations` 记录、checkpointer thread；之后任何接口/界面都查不到；清空后旧窗口持旧 `conversation_id` 再请求 → 服务端 **404** 并提示刷新；前端清空本地 id，下次发送前重新创建会话 |
| 会话创建 | **由服务端创建并返回 `conversation_id`** | 前端首次发送前调用 `POST /api/chat/conversations`；`/chat/stream` 只接受当前用户已存在的会话，未知/已删除/他人会话 id 一律 404 |
| thread 标识 | 保持 `conv-<user_id>-<conversation_id>` | 不改 `conv_thread_id` 规则；`user_id` 只从登录 session 取；`conversation_id` 来自服务端创建接口 |
| 真相源 | checkpointer 存执行状态；关系表只存目录与界面消息 | `pending` / `draft` / `booking` **不复制**到新表；`conversations` 只记目录元数据，`conversation_messages` 只记界面消息 |

### 非目标（本阶段不做）

- 不做多会话列表 / 侧边栏 / 标题 / 搜索（产品模型收敛为每用户一条活跃会话；清空即删除）；
- 不迁移历史遗留的 checkpointer thread（旧 thread 没有目录/消息记录，不出现在新恢复路径；旧数据保留不主动删，后续由清理工具处理）；
- 不改变 Graph 执行语义（`END`/`START` + `pending` 续接、节点级流式均不变）；
- 不保留隐式创建会话的行为：`/chat/stream` 不会因为收到一个不存在的 `conversation_id` 就 upsert（否则被清空的旧 id 会复活）；所有新会话先走 `POST /api/chat/conversations`（旧调用方/测试夹具需同步改为先创建）；
- 不改变 `user_preferences` 与已落单预约的归属/生命周期。

---

## 3. 数据设计

新增两张业务表（随现有 `Base.metadata.create_all` 自动建表，见 `db/base/session_manager.py`）：

### 3.1 `conversations`（会话目录）

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK autoincrement | 自增主键 |
| `user_id` | string not null | 登录用户的 `users.id` 字符串 |
| `conversation_id` | string not null | 前端/服务端会话 id（与 checkpointer thread 的后半段一致） |
| `created_at` | datetime not null | 首次创建时间（UTC，沿用现有模型 `datetime.utcnow`） |
| `updated_at` | datetime not null | 最近一次有消息的时间（UTC） |

约束/索引：

- 唯一约束 `(user_id, conversation_id)`；
- 索引 `(user_id, updated_at)`，用于"取当前用户最近一条会话"。

写入时机：

- `POST /api/chat/conversations` 创建行（服务端生成会话 id，写 `created_at`/`updated_at`）；
- `/chat/stream` 校验会话已存在且属于当前用户后只更新 `updated_at`，**不隐式创建未知 id**；
- 页面加载不创建空会话；没有发送过消息的用户返回"无最近会话"。

### 3.2 `conversation_messages`（界面消息）

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK autoincrement | 自增主键（排序用） |
| `user_id` | string not null | 归属校验用 |
| `conversation_id` | string not null | 会话 id |
| `role` | string not null | `user` / `assistant` |
| `content` | text not null | 界面展示内容（见下方约定） |
| `created_at` | datetime not null | 写入时间（UTC） |

索引：`(user_id, conversation_id, id)`；查询按 `id` 升序还原时间顺序。

**内容约定（初定）**：

- `user`：用户原始输入文本；
- `assistant`：与流式输出完全一致、前端现有 `updateLastBotMessage(text)` 可直接解析的带标签文本（`[THOUGHT][谁]` / `[REPLY][谁]`，即前端流式累积的 `botMsg` 拼接结果）；不为历史恢复新建渲染函数，也不另存结构化 segments，避免两套渲染协议。
- **不存** `pending` / `draft` / `booking` 副本——这些仍由 checkpointer 恢复；消息表只回答"界面上曾经显示过什么"。

### 3.3 写入路径与失败策略

- 落点：**API/传输层**而不是图节点内部：
  - 在 `ProcessUserInput_stream` 内用收集器记录本轮前端实际收到/将收到的文本（含正常流式、超时兜底文案、异常兜底文案）；流结束（含兜底）后调用会话服务追加 `user` + `assistant` 两条消息并更新 `conversations.updated_at`。
  - 这样与图执行解耦，checkpointer 里仍只有执行状态；`end_turn` 的 `reply_text` / `diagnostics` 逻辑不动。
- **落库条件（已定）**：只写入**正常完成**或**已产出兜底文案**（超时/异常兜底）的轮次，`user`+`assistant` 两条一起写；客户端纯中断/取消、未完成且无兜底文案的轮次**不写半截内容**（连该轮 user 消息也不补写）。
- 失败策略：消息落库失败只记 warning，不能影响已经生成的回答；下一轮重试不重复补写（按当前轮只写一次）；写入顺序 `user` → `assistant`，同轮原子性尽量放在同一个事务。
- 新服务/仓储分层：`db/models.py` 加模型；`db/repositories/conversation_repository.py` 做 CRUD；`services/conversation_service.py` 做业务方法（ensure/upsert、append_turn、latest、messages、delete）；通过 `services/provider.py` 提供给 API 层；遵守现有分层守卫（services 不 import domain，graph 不直连服务）。

### 3.4 并发

- 新窗口自动接上最近一条会话后，同一用户可能在两个窗口对同一 `thread_id` 发请求。当前 checkpointer 对同一 thread 并发没有业务锁。
- 初定：`ChatRuntime` 内按 `thread_id` 维护进程级 `asyncio.Lock`，同一会话的请求串行执行（单 worker + SQLite 前提下成立）；不同会话不互相阻塞。
- 多 worker 部署时进程内锁不够——记为待标定项，后续需要共享锁/数据库版本冲突策略。

---

## 4. 接口与交互

### 4.1 后端接口（全部 `require_login`，`user_id` 只取 session）

| 方法/路径 | 作用 | 返回/错误 |
|---|---|---|
| `POST /api/chat/conversations` | **新建会话**：服务端生成 `conversation_id` 并写 `conversations` 行 | `200 {"conversation_id": "..."}`；未登录 401 |
| `GET /api/chat/conversations/latest` | 取当前用户最近一条会话 + 消息（页面无 `sessionStorage` id 时调用） | `200 {"conversation_id": str \| null, "messages": [...]}`；无会话时 `conversation_id: null, messages: []` |
| `GET /api/chat/conversations/{conversation_id}/messages` | 取指定会话的消息（同标签页刷新时按已知 id 恢复） | `200 {"conversation_id": str, "messages": [...]}`；会话不存在或不属于当前用户 → `404`（不暴露他人存在性） |
| `POST /chat/stream` | 现有聊天接口；先校验会话属于当前用户，流结束后写消息并更新 `updated_at` | 未登录 401；`conversation_id` 不存在/已删除/不属于当前用户 → **404**（前端提示刷新） |
| `POST /chat/reset?conversation_id=...` | **清空当前会话**：删除消息 + 目录记录 + checkpointer thread；不动 `user_preferences` 与已落单预约 | 成功返回 `{"reset": true}`；会话不存在或不属于当前用户 → **404** |

消息 JSON 项初定：

```json
{"role": "user", "content": "...", "created_at": "2026-12-21T02:05:00Z"}
{"role": "assistant", "content": "[REPLY][助手]...", "created_at": "2026-12-21T02:05:01Z"}
```

### 4.2 前端交互流程

1. **页面加载**
   - 有 `sessionStorage[CONV_KEY]` → 调 `GET /api/chat/conversations/{id}/messages`；成功则渲染历史气泡，失败（404/已清空）则丢弃该 id 走下一步。
   - 没有 id（新标签/关掉重开/换设备）→ 调 `GET /api/chat/conversations/latest`；有会话则把 `conversation_id` 写入 `sessionStorage`，渲染 `messages` 里的全部历史气泡（顺序：先 user 后 assistant 按 `id` 升序）；无会话则显示欢迎语，**暂不创建**。
   - 每次恢复的会话在下次发送时继续使用同一个 `conversation_id`，服务端从 checkpointer 恢复 `pending` / `draft`。
2. **渲染历史**
   - 复用现有消息渲染函数，不新增独立渲染函数：`user` 走 `addMessage(text, 'user')`；每条 `assistant` 先 `addMessage('', 'bot')` 建立气泡、重置 `lastWeatherBubble = null`，再把 `content` 当作流式累积的 `botMsg` 传入现有 `updateLastBotMessage(text)`（沿用其 `[THOUGHT]`/`[REPLY]` 分割、发言人 tag、样式分支、`天气助手` 独立气泡和空标签兜底），确保与实时流式显示一致。
   - 恢复时不要重复追加欢迎语；空会话才显示欢迎语。
3. **发送消息**
   - 若当前标签页还没有 `conversation_id`（首次发送或清空后），先 `POST /api/chat/conversations` 新建会话并把返回 id 写入 `sessionStorage`；再 POST `/chat/stream`，body 带该 id，流式增量渲染不变。
   - 若 `/chat/stream` 返回 404（会话已被清空/失效）：停止打字指示，移除空机器人气泡，提示用户「会话已失效，请刷新页面」，不要自动带旧 id 重试。
4. **清空对话**
   - 确认弹窗保持现有文案语义；调用 `/chat/reset?conversation_id=...` 成功后：清掉本地 `sessionStorage` 的 `conversation_id`，清屏只留欢迎语；旧会话的消息、目录记录、checkpoint 一并删除，任何端都查不到；下次发送前重新创建会话。
5. **多窗口/多标签**
   - 因为"新窗口自动接上最近一条"，两个窗口默认读同一会话并共享同一 thread；服务端按 thread 串行（见 §3.4）。如果用户在一个窗口清空，另一窗口持有的旧 id 在服务端已无记录——另一窗口下次发送收到 **404**，前端按上面提示刷新，不会复活旧会话。

---

## 5. 测试清单（实现时逐条落）

### 5.1 单元/仓储/服务

- `conversations` upsert：首次插入、同会话再次发言只更新 `updated_at`、`(user_id, conversation_id)` 唯一；
- `latest`：按 `updated_at` / `id` 倒序取最新一条、无会话返回空；
- `append_turn`：user/assistant 两条按序写入、消息按 `id` 升序返回、content 保留带标签文本；
- `delete`：删会话同时删该会话全部消息，不删其他用户/其他会话；
- 归属校验：用 `user_id + conversation_id` 查询，跨用户拿不到。

### 5.2 API/鉴权

- 未登录访问两个 GET → 401；
- A 用户读 B 用户的 `conversation_id` 消息 → 404；
- `GET /latest` 只返回当前用户自己的最近会话；
- `POST /api/chat/conversations` 成功返回新 id 并落目录；`/chat/stream` 用未创建/已删除/他人的 id → **404**；
- `POST /chat/reset` 对不存在/不属于当前用户的会话 → **404**；对存在会话删除三类数据后：`GET /latest` 查不到该会话、`GET messages` 404、checkpointer 该 thread 无状态；`user_preferences` 和已落单预约仍存在；
- 会话 id 字符串校验（长度/字符集）与不存在会话的 404 语义。

### 5.3 端到端（图 + 传输层）

- 模拟"新标签页/新设备"（不带 `sessionStorage` id）：发一轮消息 → `GET /latest` 返回同 `conversation_id` 和完整 user/assistant 气泡 → 下一轮带同 id 发言能接上旧 `pending`（例如追问后回答）；
- 同标签页刷新：带 id 调 messages 接口能还原历史；
- 超时/异常兜底：前端显示兜底文案的轮次，恢复后消息表也有对应消息；
- 客户端纯中断（未完成、无兜底文案）：消息表**不写**该轮半截消息；
- 清空后重新加载：页面回到欢迎语；旧会话不可查；清空后旧窗口发旧 id → 404 且前端提示刷新、不重建旧会话；
- 并发：同 `conversation_id` 两个请求串行（锁生效、状态不互相覆盖）——若实现锁则加对应测试；
- 既有测试：`pytest -q`（当前 573 passed, 19 deselected）不降；`tests/fixtures/conversations.json` 35 条对话评估保持 pass；
- 浏览器手工冒烟：登录→对话产生历史→关标签重开自动恢复→换窗口继续→清空消失；关闭前记录验证结果到本文。

---

## 6. 待标定项

| # | 问题 | 初定处理 | 状态 |
|---|---|---|---|
| 1 | `assistant.content` 存什么格式 | 存与流式输出一致的带标签文本，前端复用现解析器 | 初定，实现后可调 |
| 2 | 客户端提前断开流时半截回复是否入消息表 | **已定**：只写入正常完成或已产出兜底文案的轮次；纯中断不写半截（该轮 user 消息也不补写） | 已定 |
| 3 | 清空后另一窗口还持有旧 `conversation_id` | **已定**：服务端不存在/已删除 id 一律 404；前端提示刷新，不隐式 upsert 复活旧会话 | 已定 |
| 4 | 同线程并发请求的锁范围 | 初定：单 worker 内 `ChatRuntime` 按 thread 加 `asyncio.Lock`；多 worker 需共享锁 | 初定，多 worker 待定 |
| 5 | 历史旧 checkpointer thread 是否迁移 | 不迁移、不展示；保留在 DB 不主动删 | 初定 |
| 6 | 消息保留上限 / TTL | 当前每用户一条活跃会话 + 清空即删，暂不做 TTL；后续再评估 | 初定 |
| 7 | `reset` 对不存在会话的返回 | **已定**：会话不存在或不属于当前用户返回 404 | 已定 |
| 8 | 另一标签页清空后旧页面提示方式 | 初定：发送时收到 404 后提示「会话已失效，请刷新页面」，不自动刷新页面；storage 事件广播后续再说 | 初定 |
| 9 | 旧调用方/测试夹具使用未创建 `conversation_id`（含 `"default"`） | 统一先 `POST /api/chat/conversations` 创建再流式；直调 `ProcessUserInput_stream` 的测试夹具同步改为先建会话记录 | 实现时同步 |
