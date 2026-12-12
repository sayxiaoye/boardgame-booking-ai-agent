# `bookings` 表设计稿

> 状态：**设计稿，未实施**。对应待办 `2026/12/12_11:55:58`（B 方案）。
> 前置：`2026/12/12_00:29:00`（A 止血，已完成）与 `2026/12/12_12:03:45`（NLU 取消意图，待做）。
> 拍板记录：① 取消后档期用 `host_schedules.status='cancelled'`；② `user_behaviors` 是否瘦身**待定**。

## 1. 现状与代码事实

### 1.1 现在的"预约"不是一个实体

```sql
-- 真实的占用表（db/models.py::HostSchedule）
host_schedules: id, host_id, start_time, end_time, status, booking_id
```

`host_schedules` 语义是**占用**，不是**预约**：

| 缺失 | 后果（已复现） |
|---|---|
| 没有 `user_id` | "我的预约"只能读会话状态 `state["last_saved"]`，**换会话/重启就没了**（`graph/state.py:86`） |
| `status` 只有 `busy` | 没有"已取消"这个状态，档期一旦占用只能删行 |
| 自助单不写档期 | 自助预约**完全不落库**（只写一条 `user_behaviors`），查不到 |
| `booking_id` 存的是档期自身 id | 上一轮为去掉"毫秒时间戳伪单号"改的，但它仍指向自己，导出到任何地方都没有意义 |

### 1.2 取消目前只有一层（会话层）

`graph/nodes/booking.py` 的 `intent == "cancel"` 清空 `draft` / `booking`，**不碰数据库**。
A 止血后文案是"已取消本次填写；之前已经落单的预约不受影响……"（`412 passed`）。

真机证据（2026-12-12）：

```
预约血染钟楼+陈屿（12-13 15:00）→ 确认 → 预约成功
说「取消」→ 只回一条"已取消本次填写…"，host_schedules 那行仍 busy
「我要取消明天下午的预约」→ 被 NLU 判成 slot，直接开始新建一单（走不到取消入口）
```

### 1.3 可用性判断的既有口径（决定取消怎么释放）

```python
# db/repositories/host_repository.py::is_host_available
HostSchedule.status == "busy" and 时间区间重叠
```

**只认 `busy`**。所以把档期改成 `cancelled` 就自动释放，且保留"这条档期曾经存在"的记录。

## 2. 目标 / 非目标

**目标**

1. 一次预约 = 一条 `bookings` 记录，可跨会话按 `user_id` 查
2. 可按照 `bookings.id` 取消：释放档期（`status='cancelled'`）、记录取消时间与原因；多条候选必须先追问再取消（§4.2）
3. 自助预约也有记录（`host_id` / `schedule_id` 为 NULL）
4. 落单与占用档期**在同一个事务里**

**非目标**（明确不做，避免范围膨胀）

- 支付 / 退款金额计算（系统目前只有知识库里的报价文案）
- 改约（先按"取消 + 新建"实现，以后再做原子改约）
- 排队 / 候补 / 多主持人拆单
- 历史数据回填（现有 2 行 11-24 的测试档期不动）

## 3. 数据模型

### 3.1 建表 DDL（SQLite）

```sql
CREATE TABLE bookings (
    id               INTEGER PRIMARY KEY,
    user_id          VARCHAR NOT NULL,           -- 谁的单（"我的预约"与取消都靠它）
    game             VARCHAR NOT NULL,
    game_id          INTEGER,                    -- games.id，查不到就 NULL
    host_type        VARCHAR,                    -- pro_host / staff_guide / self_play / kids_host
    host_id          INTEGER,                    -- 实际主持人；自助为 NULL
    host_name        VARCHAR,                    -- 落单时的名字快照
    player_count     INTEGER,
    start_time       DATETIME NOT NULL,
    end_time         DATETIME NOT NULL,
    duration_minutes INTEGER,
    status           VARCHAR NOT NULL DEFAULT 'booked',   -- booked | cancelled
    schedule_id      INTEGER,                    -- 占用的 host_schedules.id；自助为 NULL
    created_at       DATETIME,
    cancelled_at     DATETIME,
    cancel_reason    VARCHAR                     -- user_cancel | store_cancel
);

CREATE INDEX ix_bookings_user_start ON bookings (user_id, start_time DESC);
CREATE INDEX ix_bookings_status_start ON bookings (status, start_time);
```

### 3.2 字段来源（都能在现有代码里找到出处，不是凭空加的）

| 字段 | 来源 |
|---|---|
| `game` / `game_id` / `player_count` / `host_type` / `host_id` / `host_name` | `draft` 里的同名键（`commit_write` 落单时的入参） |
| `start_time` / `end_time` | `HostFinder.parse_time_and_duration(start_time, duration)` 的结果 |
| `duration_minutes` | `end - start`（显式存，避免每次算） |
| `user_id` | `graph/ports.py:58` 已经把 `user_id` 传给 `BookingDatabase` |
| `schedule_id` / `status` | 新增，用于释放档期与状态机 |

### 3.3 状态机（先只有两态）

```
        create
   ─────────────▶ booked ──── cancel ────▶ cancelled
                     │                        │
                     │  （未来）到点自动     │  幂等：已取消再取消 = 无操作
                     ▼                        ▼
                 completed（暂不实现）
```

- `booked`：档期 `status='busy'`
- `cancelled`：档期 `status='cancelled'`，`cancelled_at` / `cancel_reason` 有值
- `completed` 暂不引入：没有"到点结算"的需求，先按时间推断

### 3.4 与现有表的关系

```
bookings 1 ──── 0..1 host_schedules   (自助单没有 host_schedules 行)
         n ──── 1   users / hosts / games   (都是弱引用，不建外键约束，与现有风格一致)
```

`host_schedules.booking_id` 语义**变更**：从"档期自身 id"改为 `bookings.id`。列不用改，历史 2 行保持旧值不追改。

## 4. 关键流程

### 4.1 落单（单事务）

现在 `BookingService.save_booking` 里 `host_repo.add_schedule` 自己开一个 `session_scope`，
再写 `bookings` 就是第二个事务 —— 中间失败会出现"档期占了但没预约"或反之。所以：

```python
# db/repositories/booking_repository.py（新增）
def create_with_schedule(self, *, user_id, draft, start, end, host_id) -> int:
    """一个 session_scope 里写 bookings(+host_schedules)，返回 booking.id。"""
    with self.session_manager.session_scope() as session:
        booking = Booking(...status="booked"...)
        session.add(booking)
        session.flush()                       # 拿到 booking.id
        if host_id is not None:
            schedule = HostSchedule(host_id=host_id, start_time=start, end_time=end,
                                    status="busy", booking_id=booking.id)
            session.add(schedule)
            session.flush()
            booking.schedule_id = schedule.id
        return booking.id
```

`services/booking_service.py::save_booking` 改调它。自助单走同一入口（`host_id=None`）。

### 4.2 取消

**规则（已拍板）**

| 条件 | 行为 |
|---|---|
| 距离开局 **≥ 2 小时** | 允许取消 |
| 距离开局 **< 2 小时** | **不允许取消**，回复提示 + 建议致电门店 |
| 已开局（`start_time <= now`） | 不允许取消，按"已过期"处理 |
| 该用户没有未开局的单 | 不声称取消，回"当前没有可取消的预约" |
| 未开局的单**只有一条** | 直接取消，回复这一单的摘要 |
| 未开局的单**有多条** | **不猜**：列出全部未开局的单（编号 + 游戏 + 时间 + 主持人），让用户指定要取消哪一单或哪几单 |
| 用户指定了多单 | 逐单校验 2 小时规则，能取消的取消，不能的说明原因 |

```python
def list_cancellable(self, user_id: str, now) -> list[Booking]:
    """未开局、状态 booked 的单，按 start_time 升序。"""
    return [b for b in self.get_by_user(user_id) if b.status == "booked" and b.start_time > now]

def cancel_many(self, user_id: str, ids: list[int], now) -> CancelReport:
    """逐单处理：< 2 小时或不属于该用户 → 跳过并给原因；其余在一个事务里置 cancelled。"""
    # 一个事务里：bookings.status='cancelled' / cancelled_at / cancel_reason='user_cancel'
    #             host_schedules.status='cancelled'（若有 schedule_id）
    # 更新条件带 WHERE status='booked'（防御性 CAS，见 §8.1-⑤）
```

**多条候选时怎么问（示例）**

> 你还有 2 个未开始的预约：
> ① 《血染钟楼》12-13 15:00，主持人陈屿
> ② 《卡卡颂》12-14 19:00，自助
> 要取消哪一个？也可以说"两个都取消"。

**用户怎么"指定"要取消的那一单**

| 说法 | 怎么解析 |
|---|---|
| "取消第 2 个" | 序号 → 按列表顺序取（列表必须和上一条回复完全一致） |
| "两个都取消" / "1 和 3" | 多选 |
| "取消明天下午那个" | 按时间匹配候选；匹配到多条就再列一次（不能猜） |
| "取消《血染钟楼》那单" | 按游戏名匹配；同样处理多条 |

实现上复用现有 `pending` 机制（`expected="choice"`），候选列表放在 pending 的 `known` 里；
解析交给 NLU 输出结构化目标（序号列表），**不要用词表猜数字**——这与项目已有的"语义判断交给模型"一致。
这条也写进了 NLU 待办的要求里。

**知识库文案要同步**：现在那条「取消与更改」写的是"提前至少 2 小时通知，临时取消可能收取开桌费"，
新规则是"**2 小时内无法在线取消**"。两边不一致会出现"咨询说可以、下单后取消被拒"，
所以知识库那条要一起改（或明确写成"2 小时内请致电门店处理"）。

**状态与留痕**：档期行**保留**，`status='cancelled'`；`bookings` 同样留痕。
取消错了的恢复方式是**重新下一单**，系统**不提供"撤销取消"**（避免再引入一套反向状态迁移）。

**排班展示**：`api/host.py` 的排班接口默认只返回 `status='busy'` 的行 ——
即"确实被预约占用"的主持人档期；`cancelled` 行留在库里（审计/追溯），但**任何接口都不展示**；要看就查库（见 §8.1-②）。

### 4.3 查询"我的预约"

`create_status_message` 改成读 `bookings`：

- 未开局的 `booked` 单，按 `start_time` 升序（`cancelled` 不出现）
- 展示：游戏 / 人数 / 时间 / 主持人（自助单写"自助"）
- 数据来源是数据库，因此**换会话/重启都能查到**（现在的 `last_saved` 只在会话状态里）
- 同步退役 `state["last_saved"]`（保留一版兼容后再删）

### 4.4 取消意图怎么进来（前置条件）

`intent == "cancel"` 目前需要 NLU 判对。真机显示「我要取消明天下午的预约」被判成 `slot`，
所以**必须先修 NLU**（单独待办：取消意图修复），否则整条链路走不到。

## 5. 建表与迁移

| 项 | 结论 |
|---|---|
| 需要删库重建吗 | **不需要**。`Base.metadata.create_all()` 会建缺失的表，老库下次启动自动多出 `bookings` |
| 需要 `ALTER TABLE` 吗 | **不需要**。本方案不给已有表加列（`host_schedules` 只改 `booking_id` 的**语义**，不改列） |
| 历史数据 | 不动。现有档期行没有对应 `bookings`，查询逻辑只按 `bookings` 走，互不影响 |
| `SKIP_SYSTEM_INIT=1` | lifespan 跳过后不会主动建表，但首个 `provider` 调用仍会经 `SessionManager` 执行 `create_all`；读接口仍要容忍"空表"，不要因为 0 行就抛错 |

## 6. 影响面（按文件）

| 文件 | 改动 |
|---|---|
| `db/models.py` | 新增 `Booking` 模型（含索引） |
| `db/repositories/booking_repository.py` | **新增**：`create_with_schedule` / `get_by_user` / `list_cancellable` / `cancel_many` |
| `db/db_router.py`、`db/base/interfaces.py` | 挂上仓储（接口方法必须真有调用方，别又变死代码） |
| `services/booking_service.py` | `save_booking` 走单事务；`cancel_booking` 新接口 |
| `domain/booking/booking_database.py` | 传 `user_id`；取消入口（`session_id` 参数名随 §8.5 一起改） |
| `graph/nodes/commit.py` | `commit_write` 把 `booking.id` / `schedule_id` 写回 state（供本轮回复与后续取消） |
| `graph/nodes/booking.py` | `intent=cancel`：先试真取消，失败才回 A 的文案 |
| `graph/nodes/classify.py` | `status` 分支改读 `bookings` |
| `domain/booking/message_builder.py` | 取消成功/已取消/无单可取消/超时限 四种文案 |
| `api/host.py` | 排班查询默认只取 `status='busy'`；`ScheduleResponse` 字段不变 |
| 测试 | 见 §7 |
| `docs/` | 本文件 + `docs/todo.md`；**改名计划见独立待办**（§8.5） |

## 7. 测试清单

**数据层**

1. `create_with_schedule` 一个事务：故意让档期插入失败 → `bookings` 也不存在（原子性）
2. 自助单：`host_id=None` → 没有 `host_schedules` 行，但 `bookings` 有一行
3. `host_schedules.booking_id == bookings.id`
4. 索引存在（可选：`PRAGMA index_list`）

**取消**

5. 正常取消：`bookings.status='cancelled'`、`cancelled_at` 有值、档期 `status='cancelled'`
6. 取消后 `is_host_available` 立刻返回可用（**这是最关键的一条**）
7. 重复取消：幂等，第二次不改任何字段、回复"这单已经取消了"
8. 没有未开局的单：回复不声称取消
9. 别人的单：`user_id` 不匹配 → 拒绝（不能靠猜 id 取消别人的预约）
10. **< 2 小时**：拒绝取消，档期仍 `busy`，回复带"提前 2 小时"与致电建议
11. **已开局**（`start_time <= now`）：拒绝，不走取消逻辑
12. **多条未开局**：不取消任何一单，回复里**逐条列出**（游戏 / 时间 / 主持人 / 编号），提示用户指定
13. **指定多单批量取消**：能取消的都取消，被 2 小时规则挡住的那单单独说明原因
14. 自助单取消：`bookings.status='cancelled'`，但没有档期行要改（`schedule_id IS NULL`）

**展示**

15. `api/host.py` 排班接口**默认不返回** `cancelled` 行（只显示 `busy`）
16. 已取消的行**不出现在任何排班接口**（不提供 `include_cancelled` 开关：没有消费方，加了就是死参数）

**会话**

17. 落单 → 新会话（新 `conversation_id`）问"我的预约" → 能查到（跨会话）
18. 自助单出现在"我的预约"里
19. 已取消的单不出现在"我的预约"的进行中列表里

**回归**

20. 原 `test_summary_then_write` / `test_self_play_completes_without_host...` 全绿
21. `bookings` 表不存在时的脚本路径（`SKIP_SYSTEM_INIT=1`）不崩
22. 取消后**重新下一单**能成功（恢复路径），档期重新变 `busy`

## 8. 已拍板与仍未定

### 8.1 已拍板（2026-12-12）

| # | 问题 | 结论 |
|---|---|---|
| ① | 提前 2 小时 | **硬拦**：≥2 小时允许在对话里取消；<2 小时拒绝并提示（建议致电门店）。已开局同理拒绝 |
| ② | 取消后档期 | **保留**行，`status='cancelled'`；**排班展示默认隐藏**，只显示被预约占用的 `busy` 行 |
| ③ | 取消哪一单 | 没指定就取**未开局**的单；**多条必须追问并列举**，让用户指定一单或几单；不做"猜最近一单" |
| ④ | 时区 | 统一 `config.time_config.BEIJING_TZ`；`created_at` / `cancelled_at` / 起止时间同一口径 |
| ⑤ | 并发 | 页面**没有取消按钮**，只有对话指令，单发 → 实际不存在并发取消；`WHERE status='booked'` 的 CAS 只作防御 |
| ⑥ | 取消错了怎么办 | 留痕但不提供"撤销取消"；恢复 = **重新下一单** |

### 8.2 仍未定

| # | 问题 | 现状 | 备注 |
|---|---|---|---|
| ⑦ | `session_id` 怎么处置 | **已定**：`state` 里改名 `user_key`；`bookings` **先不存会话标识**（理由见 §8.5） | 见 §8.3 / §8.5 |
| ⑧ | `user_behaviors` 是否瘦身 | 见 §10 | 分析程序只读 4 个字段，其余可删 |

### 8.3 `session_id` 到底是什么（结论：它不是会话 id）

代码事实：

```python
# api/chat_handler_graph.py
"session_id": f"user-{key}",                          # ← 每轮都传同一个：user-<用户id>
config = {"configurable": {"thread_id": conv_thread_id(key, conversation_id)}}
# graph/graph.py
def conv_thread_id(user_id, conversation_id=None):
    return f"conv-{user_id}-{conversation_id or 'default'}"
```

| 名字 | 真实含义 | 跨会话会变吗 |
|---|---|---|
| `session_id`（state 里） | **就是用户 id**（前面加个 `user-`） | ❌ 永远不变 |
| `conversation_id` | 请求级参数，默认 `"default"` | ✅ 前端换窗口就变 |
| `thread_id` | `conv-<user>-<conversation_id>`，checkpointer 的分区键 | ✅ 变 |

所以：

- 它**不是**"单次对话的 id"；同一个用户的所有对话共用 `user-<id>`。
- 它也**不是** `thread_id`。真正标识一次对话的是 `thread_id`（由 `conversation_id` 派生）。
- 把它当 `bookings.session_id` 存进去没有区分度 —— 只能回答"哪个用户"，而 `user_id` 列已经回答了。

**结论**：`bookings` **不存会话标识**，只存 `user_id`。理由见 §8.5（今天任何会话标识都是常量，
存进去就是一个"看起来有用、其实永远一个值"的字段 —— 正是这一轮在清理的那类东西）。
`state["session_id"]` 的改名计划也在 §8.5。

### 8.4 `session_id` 现在实际起什么作用（证据）

全仓扫描的结果：

| 事实 | 证据 |
|---|---|
| `state["session_id"]` 只有 **2 处读取** | `graph/nodes/commit.py:209`（落单记行为）、`graph/nodes/consult.py:180`（咨询记行为） |
| 没有任何代码**按它查询/判断** | `grep "filter(...session_id"` 为空；`_behavior_to_dict` 只是把它原样返回 |
| `build_live_deps(session_id=...)` 收到后**从未使用** | `graph/ports.py` 里除签名外无 `session_id` 引用（死参数） |
| 库里的值三种形状混杂 | `user-1` / `session-42` / `d2a55b76-…`(UUID) |

结论：它目前是一个**只写不读**的留痕字段，实际作用等于 0；而且它想回答的问题
（"这次操作发生在哪段对话"）被 `user-{key}` 这个值彻底回答了错误的方向 —— 那个值只能回答"哪个用户"，
而 `user_behaviors.user_id` 已经回答了，`bookings.user_id` 也会回答。

**处置（与 §8.3 一致）**：
- `bookings` 不含会话标识列（只有 `user_id`）
- `state["session_id"]` → `user_key`；API 层新增 `conversation_id` 透传（见 §8.5）
- `user_behaviors.session_id` 等 §10 瘦身评估一起定（同源改成 `conversation_id` 或停止写入）
- `build_live_deps(session_id=...)` 这个死参数随改造删掉

### 8.5 改名计划：`session_id → user_key`，并把 `conversation_id` 打通

**两个独立的问题**

1. `state["session_id"]` 的值是 `user-<id>` —— 名字像会话、实际是用户键 → **改名 `user_key`**
2. 真正区分对话的 `conversation_id` **已经存在于函数签名**，但三条链路都没接上：

| 链路 | 现状 |
|---|---|
| `ProcessUserInput_stream(..., conversation_id="default")` | 参数存在，默认 `"default"` |
| `web/routes.py` 调用它 | **没传** → 永远 default |
| `ChatRequest` 模型 | 只有 `message` / `state`，**没有这个字段** |
| 前端 `index.html` | `JSON.stringify({message: text})`，不产生会话 id |

结果：**每个用户只有一条 thread** `conv-<id>-default`，`/chat/reset` 删的也是它。
所以今天任何"会话标识"取到的都是常量 —— 这也是 `bookings` 不建会话列的原因。

**步骤（按依赖顺序，可独立成一条待办）**

1. `graph/state.py`：`session_id` → `user_key`；同步改两处读取（`commit.py:209`、`consult.py:180`）
2. `web/routes.py::ChatRequest` 增加 `conversation_id: str | None`，两个端点透传
3. `api/chat_handler_graph.py`：把 `conversation_id` 放进 `state`；删除 `build_live_deps(session_id=...)` 死参数
4. `web/templates/index.html`：前端生成 `crypto.randomUUID()` 存 `sessionStorage`；"新对话"按钮换 id；`/chat/reset` 带上它
5. `user_behaviors.session_id`：改名 `conversation_id` 或停止写入（与 §10 一起定）

**验收**

- 同一用户开两个"新对话"：各自的 `pending` / `draft` 互不影响（现在会串）
- `/chat/reset` 只清当前对话
- `grep -rn '"session_id"' graph/ api/ domain/` 为 0（DB 列名除外）

**为什么不在 `bookings` 里先放 `thread_id`**

今天它恒为 `conv-<user>-default`，与 `user_id` 一一对应，**没有新增信息**；
一旦打通前端，值才会变 —— 那时需要加列。这是本设计里**唯一需要 `ALTER TABLE` 的地方**，
所以刻意推迟：宁可现在不加，也不要先造一个恒值列（见 §9 风险表）。

## 9. 风险与回滚

| 风险 | 缓解 |
|---|---|
| 单事务改造影响现有落单 | 先加仓储方法 + 测试，再改 `booking_service`；两处并行时以测试兜 |
| `bookings` 与 `user_behaviors` 两份数据 | 本轮不瘦身（拍板②）；先保证 `bookings` 为唯一事实源，`user_behaviors` 只做流水 |
| 取消错了没法恢复 | `cancelled` 留痕；**恢复 = 重新下一单**（不提供"撤销取消"，避免反向状态迁移） |
| 排班页把已取消的档期也显示出来 | 排班接口默认过滤 `status='busy'`，只显示被预约占用的主持人 |
| 以后要给 `bookings` 加会话列 | 需要一次 `ALTER`（`create_all` 不加列）；到那时再决定是否引入 `schema_version` |
| 知识库「取消与更改」那条与实现不一致 | 实现改成"2 小时内不能在线取消"，知识库文案必须同步改（见 §4.2） |
| 回滚 | 删掉模型与仓储即可；老库多出的空表无害（0 行） |

## 10. `user_behaviors` 瘦身的影响评估（拍板②：待定）

### 10.1 现在写了什么、谁在读

落单时 `booking_database._record_user_behavior` 写进 `action_data` 的字段：

```
start_time, end_time, duration, game, host_type, player_count, preference, host_id, host_name
```

全仓**读取**这些字段的地方只有两处：

| 读取方 | 读的字段 | 用途 |
|---|---|---|
| `domain/user_behavior/pattern_analyzer.py::analyze_user_preferences` | `action_data["game"]`（兼容 `project`）、`action_data["duration"]`、`row["host_id"]`、`row["created_at"]` | 最常玩的游戏 / 常用时长 / 最爱主持人 / 总单数 / 上次预约日期 |
| `domain/user_behavior/preference_manager.py::update_preferences_from_booking` | 入参 `action_data` 的 `start_time` / `duration` / `game` / `host_type` | 写 `user_preferences` |

**零读取**的字段：`end_time`、`player_count`、`preference`、`host_name`。

还有一处是"写时计算"：`update_preferences_from_booking` 拿的是**内存里的 dict**，不是从库里回读，
所以瘦身**存库内容**不影响偏好写入 —— 只要落单时那个 dict 还带着这四个键。

### 10.2 三种瘦身幅度的后果

| 方案 | 行为表保留 | 分析模块影响 | 结论 |
|---|---|---|---|
| **A. 只删零读取字段** | `game` / `host_type` / `start_time` / `duration` + `booking_id` | **零影响**：四个被读的字段都还在 | 安全，可立即做 |
| **B. 只留 `booking_id` + 摘要** | `booking_id`、`action_type`、时间戳 | `analyze_user_preferences` 的 `favorite_service` / `favorite_duration` 会变成 `None`（不崩，但分析页退化）；需改成读 `bookings` | 要先改分析程序 |
| **C. 行为表退役** | 不再写 booking 行为 | 分析全部改读 `bookings` | 最干净，但要重写 `pattern_analyzer` + 改 `total_bookings` 口径 |

### 10.3 一个必须注意的坑：历史数据与新数据不同构

如果选 B/C，老的行为行字段是齐的、新的只剩 id —— 同一个统计里混着两种形状，
`favorite_service` 会**静默**偏向老数据。所以真要瘦身，应该：

1. 先切分析程序的数据源到 `bookings`（`bookings` 里 `game` / `host_id` / `start_time` / 时长 / `status` 都有，信息更全）
2. 再决定行为表保留什么（建议只留 `booking_id` 做关联）
3. 加上 `status != 'cancelled'` 过滤 —— 现在 `total_bookings` 把**取消的单也算进去了**，这是切数据源时顺手能修的准确性问题

### 10.4 建议

先做 §10.2 的 **A**（删 4 个没人读的字段，零风险），
B/C 等 `bookings` 落地并跑一段时间后，再单独评估 —— 那时可以拿"分析页输出是否变化"做验收。
