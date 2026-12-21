# 会话历史恢复（设计与落地记录）

> 状态：**已实现**（2026-12-21）
> 拍板口径：**历史气泡一起恢复**；**新窗口/换设备自动接上最近一条会话**；**清空对话 = 只重置不保留、旧会话直接消失**。
> 补充口径（2026-12-21）：清空后旧窗口拿旧 `conversation_id` 再请求 → 服务端 **404** 并让前端提示刷新；
> 只写**完整或有兜底文案**的轮次，纯中断不写半截消息；`reset` 传不存在的会话 id 返回 **404**。
> 实现口径（2026-12-21）：**每用户强制单活跃会话**（`conversations.user_id` 唯一，创建接口为 get-or-create）；
> 目录校验与消息落库收口在**路由层 helper**，`ProcessUserInput_stream` 只负责图流式；跨业务库与 `checkpoints.db` 清空先删业务目录/消息，再删 checkpoint；`conversation_id` 由服务端生成 `uuid4().hex`。
> 落地验证与实现偏差见 §8。

---

## 1. 落地后的现状与代码事实

### 1.1 会话 id 与持久化

- 前端 `web/templates/index.html` 不再生成会话 UUID：只在 `sessionStorage[CONV_KEY]` 缓存服务端返回的
  `conversation_id`（同标签页刷新保留）；新窗口/新设备打开时走 `GET /api/chat/conversations/latest` 自动恢复；
  退出登录、清空对话、收到 404 时清除本地 id。
- 服务端创建接口 `POST /api/chat/conversations` 生成 `uuid.uuid4().hex`（32 位小写十六进制）；
  `conversations` 表 `user_id` 唯一（每用户强制单活跃会话）+ `conversation_id` 唯一；无活跃会话才插入，
  已有直接返回；并发创建靠唯一约束 + `IntegrityError` 重读返回同一个 id。
- 目录/消息表在 `db/models.py`（`Conversation` / `ConversationMessage`），
  `db/repositories/conversation_repository.py` 做事务读写，`services/conversation_service.py`
  经 `provider.conversation()` 提供给路由层；`conversation_messages` 只存界面消息，不复制执行状态。
- 聊天入口 `/chat/stream` 与 `/chat` 共用 `web/routes.py::_chat_stream_response`：
  - 缺 `conversation_id` → 400；格式不是 `^[0-9a-f]{32}$`、未知、已删除或不属于当前用户 → 404；
    不再回落 `"default"`，也不隐式创建目录行。
  - 路由层先获取 `ChatRuntime.thread_lock(conv_thread_id(user_id, conversation_id))`，锁内校验目录并
    `touch` → 调用 `ProcessUserInput_stream` 流式 → 仅在 `complete`/`fallback` 写 user/assistant 两条消息 →
    释放锁（见 §3.4）。
- `ProcessUserInput_stream` 仍以 `configurable.thread_id = conv_thread_id(key, conversation_id)` 调用图；
  图执行状态（`pending`/`draft`/`booking`）仍在 checkpointer；函数本身不查/不写会话目录表，
  通过可选 `on_outcome` 回调回报 `complete` / `fallback` / `partial_error` / `cancelled`。
- `POST /chat/reset` 与聊天共用同一把 thread 锁：锁内重新校验目录 → 业务库事务删除消息 + 目录行并提交 →
  `runtime.reset_thread` 删除 checkpoint thread（失败只 warning）；缺参 400、格式非法/未知/跨用户 404、
  重复 reset 404。
- Checkpointer 仍是持久 SQLite：`CHECKPOINT_FILE = DATA_DIR / "checkpoints.db"`；业务库默认
  `DB_FILE = DATA_DIR / "boardgame_booking.db"`（`DATABASE_URL` 可覆盖）；两个库独立、无跨库事务；
  清空按“业务库先提交、checkpoint 后删”顺序。
- 登录身份：`api/auth.py::require_login` 从签名 session cookie 取用户；会话/聊天/清空接口都需要登录，
  `user_id` 不来自客户端入参。首页 `/` 公开；`GET /api/auth/me` 未登录返回 `200 {"authenticated": false}`。
- 当前测试基线：`pytest -q` 592 passed, 19 deselected；对话评估 35 条 pass。

### 1.2 前端恢复与界面事实

- 页面加载先请求 `/api/auth/me`：未登录只显示欢迎语，不请求历史接口、不创建会话；已登录才恢复。
- 已登录：有 `sessionStorage[CONV_KEY]` → 查 `GET /api/chat/conversations/{id}/messages`
  （404 丢弃 id 并回退 latest）；无 id → 查 `GET /api/chat/conversations/latest`，有会话写入本地并渲染
  全部历史气泡；无会话只显示欢迎语，首次发送前才 `POST /api/chat/conversations`。
- 历史渲染复用 `addMessage` + `updateLastBotMessage`，不新增独立渲染函数；沿用 `[THOUGHT]` / `[REPLY]`
  分割、发言人标签、样式分支、`天气助手` 独立气泡与空标签兜底。
- `/chat/stream` 404 时前端把空机器人气泡写成「❌ 会话已失效，请刷新页面」并清除本地 id，
  不自动带旧 id 重试；`/chat/reset` 收到 404 时按已清空处理并回欢迎语；退出登录清 `sessionStorage[CONV_KEY]`。
- `graph/state.py::history` 仍只保留最近 `HISTORY_KEEP = 6` 轮供 NLU 指代消解，不是完整历史；
  完整界面消息在 `conversation_messages`。`turn_diagnostics` 仍无 `conversation_id`、保留 7 天；
  `user_behaviors.conversation_id` 仍只在行为记录写入。
- 旧 checkpointer thread 不迁移、不在界面/接口恢复；旧客户端 UUID/格式非法 id 返回 404（影响见 §7）。

---

## 2. 拍板规则

| 项 | 决定 | 行为/约束 |
|---|---|---|
| 恢复范围 | **历史气泡 + 会话状态一起恢复** | 打开页面能看到历史 user / assistant 气泡；下一次发言复用同一 `conversation_id` / `thread_id`，旧 `pending` / `draft` 继续有效 |
| 新窗口/新标签/新设备 | **自动接上最近一条会话** | 页面加载时若当前标签页没有 `conversation_id`，从服务端取当前用户唯一活跃会话（含消息）自动恢复，并写回 `sessionStorage` 供本标签页继续使用 |
| 活跃会话数 | **每用户强制单活跃会话** | `conversations.user_id` 唯一；`POST /api/chat/conversations` 是 get-or-create：已有活跃会话直接返回同一 `conversation_id`，没有才创建；两个新窗口同时创建也拿到同一个 id |
| 清空对话 | **只重置不保留，旧会话直接消失** | 先在业务库事务删除该会话 `conversation_messages` + `conversations` 行并提交，再删 checkpointer thread；之后任何接口/界面都查不到；旧窗口持旧 `conversation_id` 再请求 → 服务端 **404** 并提示刷新；前端清本地 id，下次发送前重新创建会话 |
| 会话创建 | **由服务端创建并返回 `conversation_id`** | 服务端生成 `uuid.uuid4().hex`（32 位小写十六进制）；`/chat/stream` 与 `/chat` 只接受当前用户已存在的会话；缺 `conversation_id` → 400；未知/格式非法/已删除/他人会话 id → 404 |
| 校验与落库位置 | **路由层 helper 统一处理** | `/chat/stream`、`/chat` 共用同一套校验与流式落库 helper；`ProcessUserInput_stream` 只负责图流式，不查目录、不写消息表 |
| thread 标识 | 保持 `conv-<user_id>-<conversation_id>` | 不改 `conv_thread_id` 规则；`user_id` 只从登录 session 取；`conversation_id` 来自服务端创建接口 |
| 真相源 | checkpointer 存执行状态；关系表只存目录与界面消息 | `pending` / `draft` / `booking` **不复制**到新表；`conversations` 只记目录元数据，`conversation_messages` 只记界面消息 |

### 非目标（本阶段不做）

- 不做多会话列表 / 侧边栏 / 标题 / 搜索（产品模型是每用户一条强制活跃会话；清空即删除）；
- 不迁移历史遗留的 checkpointer thread（旧 thread 没有目录/消息记录，不出现在新恢复路径；旧数据保留不主动删，后续由清理工具处理；旧客户端 UUID/旧草稿影响见 §7）；
- 不改变 Graph 执行语义（`END`/`START` + `pending` 续接、节点级流式均不变）；
- 不保留隐式创建会话的行为：`/chat/stream` 与 `/chat` 不会因为收到未知的 `conversation_id` 就 upsert（否则被清空的旧 id 会复活）；也不再把缺省 id 落成 `"default"`；
- 不改变 `user_preferences` 与已落单预约的归属/生命周期；
- 不把会话目录/界面消息写进图节点或图状态（`graph/ports.py` 通过 provider 读偏好的现有路径不属于这条限制）。

---

## 3. 数据设计

新增两张业务表（随现有 `Base.metadata.create_all` 自动建表，见 `db/base/session_manager.py`）：

### 3.1 `conversations`（活跃会话目录，每用户至多一行）

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK autoincrement | 自增主键 |
| `user_id` | string not null | 登录用户的 `users.id` 字符串 |
| `conversation_id` | string not null | 服务端生成的会话 id（32 位小写 hex，与 checkpointer thread 的后半段一致） |
| `created_at` | datetime not null | 创建时间（UTC，沿用现有模型 `datetime.utcnow`） |
| `updated_at` | datetime not null | 最近一次开启/完成对话轮次的时间（UTC） |

约束/索引：

- **唯一约束 `user_id`**：强制每用户至多一条活跃会话；
- **唯一约束 `conversation_id`**：全局唯一，避免冲突；
- `latest` 查询就是 `WHERE user_id = ?`，不再存在多条需要按时间挑选的情况。

写入时机：

- `POST /api/chat/conversations` 执行 get-or-create：无活跃会话时插入新行（服务端生成 `uuid4().hex`，写 `created_at`/`updated_at`）；已有活跃会话直接返回同一 `conversation_id`；
- `/chat/stream`、`/chat` 校验会话已存在且属于当前用户后只更新 `updated_at`，**不隐式创建未知 id**；
- 页面加载不创建空会话；没有活跃会话的用户返回"无会话"。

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
`delete_conversation` 在同一业务库事务里删除该会话全部消息和 `conversations` 行。

**内容约定（初定）**：

- `user`：用户原始输入文本；
- `assistant`：与流式输出完全一致、前端现有 `updateLastBotMessage(text)` 可直接解析的带标签文本（`[THOUGHT][谁]` / `[REPLY][谁]`，即前端流式累积的 `botMsg` 拼接结果）；不为历史恢复新建渲染函数，也不另存结构化 segments，避免两套渲染协议。
- **不存** `pending` / `draft` / `booking` 副本——这些仍由 checkpointer 恢复；消息表只回答"界面上曾经显示过什么"。

### 3.3 写入路径、校验层与失败策略

#### 3.3.1 路由层 helper（统一入口）

- `ProcessUserInput_stream` 保持**纯图流式**：不读会话目录、不写消息表；只负责检查点恢复、图调用、按节点 yield 片段。直调它的现有测试无需创建会话行。
- 新增路由层 helper（放在 `web/routes.py`，或独立 `api/chat_history.py` 由路由调用），供 `/chat/stream` 与 `/chat` 兼容接口共用，负责：
  1. 鉴权（`require_login`）；
  2. 校验 `conversation_id`：缺失 → 400；格式非法/不存在/已删除/不属于当前用户 → 404；
  3. 调用会话服务 `touch` 更新 `updated_at` 并取得归属确认；
  4. 包裹 `ProcessUserInput_stream`，收集本轮实际输出文本；
  5. 只在允许的结束状态下落库。
- 为区分流式的结束原因，`ProcessUserInput_stream` 通过**可选回调**（或返回结构）向调用方回报本轮结果类型，不直接接触会话服务：
  - `complete`：图正常结束；
  - `fallback`：超时兜底、异常且尚未发内容时的兜底、空回复兜底（已产出兜底文案）；
  - `partial_error`：已经发出部分内容后异常，且不再补兜底；
  - `cancelled`：客户端断开/生成器被取消。
- 路由层 helper 仅在 `complete` 或 `fallback` 时写入 `user` + `assistant` 两条消息并更新 `conversations.updated_at`；`partial_error` 与 `cancelled` 不写该轮任何消息（连 `user` 也不补写）。直调 `ProcessUserInput_stream` 未传回调时行为不变，不触碰会话表。

#### 3.3.2 服务方法（无隐式 upsert）

- `db/models.py` 加两张表模型；`db/repositories/conversation_repository.py` 做 CRUD；`services/conversation_service.py` 做业务方法，经 `services/provider.py` 提供给路由层：
  - `create_or_get_active(user_id)`：get-or-create，只被 `POST /api/chat/conversations` 调用；依赖 `user_id` 唯一约束 + 进程内用户锁/`IntegrityError` 重读；
  - `touch(user_id, conversation_id)`：只更新已有行的 `updated_at`，不创建；
  - `append_turn(user_id, conversation_id, user_content, assistant_content)`：事务内写两条消息并更新 `updated_at`；
  - `latest(user_id)`：取该用户唯一活跃会话 + 消息；
  - `list_messages(user_id, conversation_id)`：校验归属后返回消息；
  - `delete_conversation(user_id, conversation_id)`：业务库事务删除消息 + 目录行并提交。
- 不再存在 `ensure` / `upsert` 这类可能被误用的入口；未见目录行的 id 一律不创建。
- 分层边界：**会话目录和界面消息不写进图节点、不放进 graph `State` / checkpointer**；消息收集与落库留在路由层 helper/服务层。现有 `graph/ports.py` 通过 provider 读用户偏好的路径属既有设计，不写成"graph 一律不直连服务"。

#### 3.3.3 跨两个库的清空顺序（已定）

整个 reset 与聊天共用同一把 thread 锁；锁内先重新校验目录，再按固定顺序执行。`reset` 涉及业务库（消息/目录）和
`checkpoints.db`（thread），无法单事务；固定顺序：

1. 业务库事务：删除 `conversation_messages`（该用户该会话）+ 删除 `conversations` 行，**先提交**。提交后 `GET latest`、`GET messages`、`/chat/stream`、`/chat` 的目录校验立刻 404；
2. 再调用 `ChatRuntime.reset_thread(user_id, conversation_id)` 删 checkpointer thread（`adelete_thread`）；
3. 若第 2 步失败：只记 warning，不把第 1 步回滚；结果是一个**无目录、不可见的孤立 thread**，后续可由清理工具处理；`reset` 仍以业务库删除为准返回成功；
4. 重复调用 `reset`：业务库已无该会话行 → 按规则返回 404。

#### 3.3.4 失败策略与已知边界

- 消息落库失败只记 warning，不能影响已经产生的回答；下一轮不重复补写（按当前轮只写一次）；写入顺序 `user` → `assistant`，同一事务。
- 流式结束与 checkpoint 可能不一致（详见 §7）：超时分支即使已发部分内容仍会补一句超时文案；异常分支已发内容则不再补兜底句；消息落库失败也只会 warning。恢复后可能出现"状态往前走了、屏幕少一轮/少半截"。

### 3.4 并发

- 同一活跃会话（同一 `thread_id`）的请求串行由路由层持有 `ChatRuntime.thread_lock(thread_id)`：
  `/chat/stream`、`/chat` 在锁内校验目录 → `touch` → 流式 → 落库；`/chat/reset` 同锁，锁内重新校验目录后
  删除业务行与 checkpoint。等待锁的请求拿到锁后会重新校验目录，已清空/失效则直接 404，不会启动图写回 checkpoint。
- 新会话创建并发：两个新窗口同时 `POST /api/chat/conversations` 时，`conversations.user_id` 唯一约束 + 服务层用户锁（或捕获 `IntegrityError` 后重读）保证只有一个 winner，两边拿到同一个 `conversation_id`。
- 多 worker 部署时进程内锁不够——记为待标定项，后续需要共享锁/数据库版本冲突策略。

---

## 4. 接口与交互

### 4.1 后端接口

所有 `/api/chat/conversations*` 与聊天/清空接口都需要 `require_login`（未登录 401）；`GET /api/auth/me` 例外，未登录返回 200 `{authenticated: false}`。`user_id` 只取登录 session。

| 方法/路径 | 作用 | 返回/错误 |
|---|---|---|
| `POST /api/chat/conversations` | **get-or-create 活跃会话**：已有活跃会话返回原 id；没有时服务端生成 `uuid4().hex` 写入目录 | `200 {"conversation_id": "..."}`；未登录 401 |
| `GET /api/chat/conversations/latest` | 取当前用户唯一活跃会话 + 全部消息（页面无 `sessionStorage` id 时调用） | `200 {"conversation_id": str \| null, "messages": [...]}`；无会话时 `conversation_id: null, messages: []`；未登录 401 |
| `GET /api/chat/conversations/{conversation_id}/messages` | 取指定会话的消息（同标签页刷新时按已知 id 恢复） | `200 {"conversation_id": str, "messages": [...]}`；格式非法/不存在/不属于当前用户 → `404`；未登录 401 |
| `POST /chat/stream` | 现有流式聊天接口；路由 helper 校验会话后流式输出并落库 | 未登录 401；缺 `conversation_id` → `400`；格式非法/不存在/已删除/不属于当前用户 → `404`（前端提示刷新） |
| `POST /chat` | 兼容性聊天接口；**与 `/chat/stream` 共用同一校验与落库 helper** | 与 `/chat/stream` 相同的 400/404/401 语义；不再把缺省 id 落成 `"default"` |
| `POST /chat/reset?conversation_id=...` | **清空当前活跃会话**：先删业务库消息+目录并提交，再删 checkpointer thread；不动 `user_preferences` 与已落单预约 | 未登录 401；缺 `conversation_id` → `400`；格式非法/不存在/不属于当前用户 → `404`；成功 `{"reset": true}`（checkpoint 删除失败只 warning，见 §3.3.3） |

- `conversation_id` 格式：服务端创建接口返回 `uuid.uuid4().hex`（32 位小写十六进制）；所有接口对入参做 `^[0-9a-f]{32}$` 校验，不符合按"不存在"返回 404（聊天/清空接口缺参另行返回 400）。
- 消息 JSON 项初定：

```json
{"role": "user", "content": "...", "created_at": "2026-12-21T02:05:00Z"}
{"role": "assistant", "content": "[REPLY][助手]...", "created_at": "2026-12-21T02:05:01Z"}
```

### 4.2 前端交互流程

1. **页面加载与鉴权**
   - 先请求 `GET /api/auth/me`（未登录是 `200 {"authenticated": false}`）：
     - **未登录**：只显示欢迎语；**不调** `GET latest` / `GET messages`，**不创建**会话，页面无报错。
     - **已登录**：再走下面的恢复流程。
   - 有 `sessionStorage[CONV_KEY]` → 调 `GET /api/chat/conversations/{id}/messages`；成功则渲染历史气泡，失败（404：已清空、格式不对或上一账号留下的 id）则丢弃该 id 走下一步。
   - 没有 id（新标签/关掉重开/换设备）→ 调 `GET /api/chat/conversations/latest`；有会话则把 `conversation_id` 写入 `sessionStorage`，渲染 `messages` 里的全部历史气泡（顺序：先 user 后 assistant 按 `id` 升序）；无会话则显示欢迎语，**暂不创建**。
   - 每次恢复的会话在下次发送时继续使用同一个 `conversation_id`，服务端从 checkpointer 恢复 `pending` / `draft`。
   - 退出登录时清掉 `sessionStorage[CONV_KEY]`；换账号后旧 id 若残留，按 404 → 丢弃 → 取新用户 latest 兜底，不显示上一账号内容。
   - 草稿超过 24 小时：历史气泡照常恢复；下一句发言进入图后由既有 `draft_guard` 作废旧草稿，加载历史时不提前删草稿。
2. **渲染历史**
   - 复用现有消息渲染函数，不新增独立渲染函数：`user` 走 `addMessage(text, 'user')`；每条 `assistant` 先 `addMessage('', 'bot')` 建立气泡、重置 `lastWeatherBubble = null`，再把 `content` 当作流式累积的 `botMsg` 传入现有 `updateLastBotMessage(text)`（沿用其 `[THOUGHT]`/`[REPLY]` 分割、发言人 tag、样式分支、`天气助手` 独立气泡和空标签兜底），确保与实时流式显示一致。
   - 恢复时不要重复追加欢迎语；空会话才显示欢迎语。
3. **发送消息**
   - 若当前标签页还没有 `conversation_id`（首次发送或清空后），先 `POST /api/chat/conversations` get-or-create 活跃会话并把返回 id 写入 `sessionStorage`；再 POST `/chat/stream`，body 带该 id，流式增量渲染不变。
   - 若 `/chat/stream` 返回 404（会话已被清空/失效）：停止打字指示，把空机器人气泡替换为「❌ 会话已失效，请刷新页面」（保留该提示气泡），清除本地 `conversation_id`，不要自动带旧 id 重试。
4. **清空对话**
   - 确认弹窗保持现有文案语义；调用 `/chat/reset?conversation_id=...` 成功后：清掉本地 `sessionStorage` 的 `conversation_id`，清屏只留欢迎语；旧会话的消息、目录记录、checkpoint 按 §3.3.3 顺序删除，任何端都查不到；下次发送前重新创建会话。
5. **多窗口/多标签**
   - 因为"每用户强制单活跃会话 + 新窗口自动接上"，两个窗口默认读同一会话并共享同一 thread；服务端按 thread 串行（见 §3.4）；两个窗口同时首次发送时 `POST /api/chat/conversations` 也返回同一个 id。
   - 如果用户在一个窗口清空，另一窗口持有的旧 id 在服务端已无记录——另一窗口下次发送收到 **404**，前端按上面提示刷新，不会复活旧会话。

---

## 5. 测试清单（实现时逐条落）

### 5.1 单元/仓储/服务

- `conversations`：`user_id` 唯一约束生效；`create_or_get_active` 首次插入、再次调用返回同一 id；两个并发创建请求只产生一行且返回同一个 `conversation_id`；
- `touch`：只更新已有会话 `updated_at`；不存在的 id 不创建行；
- `latest`：有活跃会话返回唯一一行；无会话返回空；
- `append_turn`：user/assistant 两条按序写入、消息按 `id` 升序返回、content 保留带标签文本；
- `delete_conversation`：同事务删该会话全部消息 + 目录行，不删其他用户/其他会话；重复删除表现为不存在；
- 归属校验：用 `user_id + conversation_id` 查询，跨用户拿不到。

### 5.2 API/鉴权

- 未登录访问 `GET latest` / `GET messages` / `POST /api/chat/conversations` / `/chat/stream` / `/chat` / `/chat/reset` → 401；未登录首页只显示欢迎语且不触发历史请求（前端手工/流程验证）；
- A 用户读 B 用户的 `conversation_id` 消息 → 404；
- `GET /latest` 只返回当前用户自己的活跃会话；
- `POST /api/chat/conversations` 成功返回 id 并落目录；再次调用返回同一 id；
- `/chat/stream` 与 `/chat` 共用同一校验：缺 `conversation_id` → 400；格式非法/未创建/已删除/他人的 id → 404；两个接口均不会把缺省值落成 `"default"` 或隐式创建；
- `POST /chat/reset`：缺参 → 400；格式非法/不存在/不属于当前用户 → 404；存在会话删除后：`GET latest` 为 null、`GET messages` 404、checkpointer 该 thread 无状态；第二次 reset 同样 404；`user_preferences` 和已落单预约仍存在；
- 跨两库删除顺序：业务库删除先提交（此时目录/消息接口已 404），随后删 checkpoint；模拟 checkpoint 删除失败只记 warning、业务侧仍 404、不复活；
- 会话 id 格式校验（32 位十六进制）与非法格式 404 语义。

### 5.3 端到端（图 + 传输层）

- 模拟"新标签页/新设备"（不带 `sessionStorage` id）：发一轮消息 → `GET latest` 返回同 `conversation_id` 和完整 user/assistant 气泡 → 下一轮带同 id 发言能接上旧 `pending`（例如追问后回答）；
- 同标签页刷新：带 id 调 messages 接口能还原历史；
- 正常完成与超时兜底：前端显示完整/兜底文案的轮次，恢复后消息表有对应消息；超时且已发部分内容时，落库内容包含已发部分 + 超时兜底句，与屏幕一致；
- 异常已发部分且无兜底：消息表**不写**该轮半截消息；客户端纯中断/取消同样不写；
- 消息落库失败（monkeypatch 抛错）：只 warning，回答不受影响，出现 §7 的已知不一致边界；
- 清空后重新加载：页面回到欢迎语；旧会话不可查；清空后旧窗口发旧 id → 404 且前端提示刷新、不重建旧会话；
- 账号切换：退出后旧 `sessionStorage` id 在新账号下 messages 404 → 丢弃 → 取新账号 latest；不串数据；
- 草稿超过 24 小时：历史气泡仍加载，下一句由现有 draft guard 走作废路径（可直接复用/扩展现有 guard 测试）；
- 并发：同 `conversation_id` 两个请求串行（锁生效、状态不互相覆盖）；两个新窗口同时创建会话返回同一 id；
- 直调 `ProcessUserInput_stream` 的现有测试（`test_graph.py`、`test_llm_reliability.py`、`test_turn_metrics.py`）无需建会话目录即可通过；
- 既有测试：`pytest -q`（落地后 592 passed, 19 deselected）不降；`tests/fixtures/conversations.json` 35 条对话评估保持 pass；
- 浏览器手工冒烟：未登录打开首页只欢迎语→登录对话产生历史→关标签重开自动恢复→换窗口继续→清空消失→退出换账号不串会话；关闭前记录验证结果到本文。

---

## 6. 待标定项

| # | 问题 | 处理 | 状态 |
|---|---|---|---|
| 1 | `assistant.content` 存什么格式 | 存与流式输出一致的带标签文本，前端复用 `updateLastBotMessage` 现解析器 | 初定，实现后可调 |
| 2 | 客户端提前断开流时半截回复是否入消息表 | **已定**：只写入正常完成或已产出兜底文案的轮次；纯中断/`partial_error` 不写半截（该轮 user 消息也不补写） | 已定 |
| 3 | 清空后另一窗口还持有旧 `conversation_id` | **已定**：服务端不存在/已删除 id 一律 404；前端提示刷新，不隐式 upsert 复活旧会话 | 已定 |
| 4 | 同线程并发请求的锁范围 | **已定**：路由层持有 `ChatRuntime.thread_lock(thread_id)`，覆盖“校验→流式→落库”，`/chat/reset` 同锁且锁内重校验；创建并发用 `user_id` 唯一 + 冲突重读；多 worker 需共享锁 | 单 worker 已定，多 worker 待定 |
| 5 | 历史旧 checkpointer thread 是否迁移 | 不迁移、不展示；保留在 DB 不主动删；旧客户端 UUID/旧草稿不可达（见 §7） | 初定 |
| 6 | 消息保留上限 / TTL | 每用户单活跃会话 + 清空即删，暂不做 TTL；后续再评估 | 初定 |
| 7 | `reset` 对不存在会话的返回 | **已定**：缺失 400；格式非法/不存在/不属于当前用户 404 | 已定 |
| 8 | 另一标签页清空后旧页面提示方式 | 初定：发送时收到 404 后提示「会话已失效，请刷新页面」，不自动刷新页面；storage 事件广播后续再说 | 初定 |
| 9 | 旧调用方/测试夹具使用未创建 `conversation_id`（含 `"default"`） | **已定**：直调 `ProcessUserInput_stream` 不查目录、不落库，测试无需建会话；HTTP 调用方先用 `POST /api/chat/conversations` 获取 id；`/chat` 与 `/chat/stream` 不再接受缺省 `"default"` | 已定 |
| 10 | `conversation_id` 格式和字符集 | **已定**：服务端 `uuid.uuid4().hex`（32 位小写 hex）；入参按 `^[0-9a-f]{32}$` 校验；格式非法 404，聊天/清空缺参 400 | 已定 |

---

## 7. 已知边界与上线影响

- **跨库清空的非原子性**：业务库先删并提交，`checkpoints.db` 后删；后者失败会留下不可达孤立 thread，不影响接口 404；只记 warning，后续可由清理工具回收。反向顺序不可取（会留下接口可见但执行状态已丢的窗口）。
- **流式结束与 checkpoint 不一致**：
  - 超时分支：已发部分内容后仍补超时文案——按 `fallback` 落库，恢复后屏幕内容一致；
  - 异常分支：已发部分内容后不补兜底——按 `partial_error` 不落库，刷新后该轮消失，但该轮可能已经把部分图节点推进到 checkpoint；
  - 消息落库失败只 warning——checkpoint 可能已推进，但消息表/恢复界面少一轮；
  - 这是已知边界，不自动补偿；实现时保留日志/诊断，后续需要再评估补偿任务。
- **旧客户端与旧草稿**：上线后旧页面/旧客户端带着旧格式 UUID 或不存在的 id 请求 `/chat/stream`、`/chat` 会得到 404，前端提示刷新；刷新后 `GET latest` 为 null（未迁移旧 thread）→ 新建会话。旧 checkpoints.db 里的正在进行的草稿/待答问题无法从界面恢复，也不主动删除；保留给后续清理工具。
- **草稿超过 24 小时**：历史气泡仍全部恢复（消息表不按草稿时效裁剪）；用户下一句进入图后由 `graph/draft_policy.py` 的 `DROP_AFTER = timedelta(hours=24)` 与 `draft_guard` 作废旧草稿，属于既有行为。
- **换账号/退出**：退出登录会清 `sessionStorage[CONV_KEY]`；即便清不掉，同一标签页残留上一用户 id 时 `GET messages` 返回 404，前端丢弃后重新取新用户 `latest`，不显示上一账号内容。
- **两个新窗口同时创建**：强制单活跃会话 + `conversations.user_id` 唯一 + get-or-create 解决，两个窗口最终拿同一 `conversation_id`；如果实现中出现唯一约束冲突，服务层重读活跃行返回即可。

---

## 8. 落地验证（2026-12-21）

- **实现落点**：`db/models.py`（`Conversation` / `ConversationMessage`）、
  `db/repositories/conversation_repository.py`、`services/conversation_service.py`、
  `services/provider.py`（`provider.conversation()`）；`web/routes.py`（3 个会话接口 +
  `/chat/stream` / `/chat` 共用 helper + `/chat/reset` 跨库删除顺序 + thread 锁）；
  `api/chat_handler_graph.py`（`on_outcome` 结束状态回调 + `ChatRuntime.thread_lock`）；
  `web/templates/index.html`（登录门控、历史恢复与渲染、发送前 get-or-create、404 提示刷新、清空/退出清本地 id）。
- **测试**：`pytest -q` → **592 passed, 19 deselected**（`tests/test_conversation_history.py` 19 条；
  `tests/conftest.py` 把 `provider.conversation` 也隔离到 app_client 临时路由，开发库守卫加入
  `conversations` / `conversation_messages` 且缺失表按 0 记录；`tests/test_conversation_id.py`、
  `tests/test_personal_activity.py` 适配“必须先有服务端会话 id”的新契约）。
- **验收加固（2026-12-21 追加）**：
  - 真图 + `memory_checkpointer` 用例：追问一轮 → `GET latest` → 同一 id 回答「卡卡颂」，确认旧 `pending` 被消费、
    不再重问游戏，四轮消息完整落库；
  - 路由层并发用例：同 `conversation_id` 两个请求事件成对 `start → end → start → end`，两轮消息都保留且顺序一致；
  - 清空竞态用例：流式持有锁时 reset 等待（顺序 `chat_start → chat_end → append → delete → reset`）；
    reset 先拿锁时等待中的流式拿到锁后重校验目录返回 404，图不运行；
  - 旧时间消息用例：`latest` 不按 24h 时效裁剪，旧历史仍返回（下一句的草稿作废由既有 `draft_guard` 用例覆盖）。
- **对话评估**：`tools/eval_conversations.py --runs 1` → **35 条 pass / flaky 0 / fail 0 / known 0**。
- **浏览器冒烟（临时数据副本，未写开发库 `data/`）**：
  - 未登录首页：只显示欢迎语；服务端日志仅有 `/`、静态资源与 `/api/auth/me`，无 `/api/chat/conversations*` 请求；
  - 登录发「你好」→ 新标签页自动恢复同 `conversation_id` 与历史气泡 → 清空后旧消息 404、`/latest` 空、回欢迎语；
  - 退出登录清 `sessionStorage`；换账号保留旧 id 时 messages 404 → 丢弃 → 新账号只显示欢迎语与自己的 latest；
  - 同账号浏览器内并发两次 `POST /api/chat/conversations` 返回同一个 id；
  - 带 `[REPLY][天气助手]` 的预约成功历史恢复：渲染出主回复 + `天气助手` 独立气泡（`.bot-weather` 1 个）。
  - 模板 JS 通过 `node --check` 语法检查。
- **实现说明**：thread 锁由路由层持有并覆盖“校验 → 流式 → 落库 / 清空 → 删 checkpoint”；
  `ProcessUserInput_stream` 直调不查目录、不写会话表；消息落库由路由层根据 `on_outcome` 回调状态决定
  （`complete`/`fallback` 写，`partial_error`/`cancelled` 不写）；前端 404 保留提示气泡并清本地 id。
