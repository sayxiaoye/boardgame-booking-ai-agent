# 草稿与会话的生命周期

> 状态：**部分实现**。§2 是代码事实；§4/§5/§6 的守卫与整单确认已落地（`draft_policy.py` +
> `nodes/guard.py`），§10.1 的阈值仍是初定值，待真实数据标定。
> 相关代码：`agent_graph/nodes/entry.py`、`agent_graph/nodes/guard.py`、
> `agent_graph/draft_policy.py`、`agent_graph/pending.py`、`agent_graph/state.py`、
> `web/templates/index.html`、`api/chat_handler_graph.py`。

## 一、要解决的问题

**现象**：约一小时前聊过某位主持人，之后新开一单，默认主持人还是他，回复直接是
「已记下：《血染钟楼》、9 人、90 分钟、周宁」。

**根因不是"槽位过期"，而是三种不同寿命的东西被放在了同一个 `draft` 里**：

| 东西 | 真实寿命 | 之前的行为 |
|---|---|---|
| 这次要落的单（游戏、人数、时间、时长） | 几分钟到几小时 | 永久保留 |
| 用户点过名的主持人 | 常常"冲着人来的"，接近偏好 | 永久保留，且当普通槽位用 |
| 用户问过"周宁有空吗" | 一问即弃，**根本不该进草稿** | 被当成选人写进草稿 |

第三条已经修掉了（见 §2.3），前两条是本文档要解决的。

## 二、现状（代码事实）

### 2.1 `draft` 没有时间概念

`draft` 存在 checkpointer 的会话状态里，只在三种情况被清空：落单成功、用户说取消、
显式重置。没有任何时间戳，隔一天再说话照样沿用。

字段见 `agent_graph/state.py` 的 `State.draft`（`Dict[str, Any]`，自由结构），
常见键：`game / game_id / player_count / start_time / duration / duration_defaulted /
host_name / host_id / host_type / host_carried`。

### 2.2 `pending` 只按回合数过期，没有时间维度

```python
# agent_graph/pending.py
DEFAULT_TTL_TURNS = 6
def expire(pending, turn_no, ttl=DEFAULT_TTL_TURNS):
    return {k: v for k, v in pending.items() if turn_no - v.get("asked_turn", 0) <= ttl}
```

用户隔三小时回一句「嗯」，`turn_no` 没推进多少，pending 依然有效，会被当成答案。
**过期必须同时管草稿和 pending —— 它们是同一件事的两面。**

### 2.3 咨询污染草稿（已修复）

旧行为：`turn_entry` 无条件把任何 pending 的答案并进 `draft`，且按 `missing[0]`
的字段名硬塞 —— 在咨询里回答「周六下午3点」会被写成 `host_name`。

已改（`agent_graph/nodes/entry.py`）：`source == "consult"` 单独走一条路，答案只进
`item["slots"]` 供这一问的查询使用，不碰 `draft`；`consult.py` 的 `q_host` 增加
`slots.get("host_name")` 回填。

### 2.4 「清空对话」只清前端

`web/templates/index.html` 的 `clearBtn` 只做三件事：克隆欢迎语、清 `chatBox`、
`lastBotBubble = null`。服务端的 `draft`、`pending`、`history`、`turn_no` 全部保留。

用户以为重开，下一句仍会接上旧上下文。

## 三、设计原则

1. **行为信号优先，时间只做兜底。** 换游戏、说「重新约」、时间已过 —— 这些不用等定时器。
   用时间猜意图，猜错两头难受；用用户自己说的话判断，几乎不会错。
2. **不静默丢，也不静默留。** 两种都是替用户做决定。超时后一律「回显 + 二选一」。
3. **一次只问一次。** 整单确认只问一遍，不按片段或槽位反复烦人。

## 四、规则表

分槽判断，不是一个总开关。

| 条件 | 动作 |
|---|---|
| `draft.updated_at` 距今 < 30 分钟 | 静默续用（用户可能只是去问了朋友） |
| 30 分钟 ~ 24 小时 | **整单回显 + 二选一**；未确认前不写任何新槽 |
| > 24 小时，或跨天 | 草稿作废；仅把 `host_name` 作为「上次选的」提示，**不填槽** |
| `start_time < now` | **硬作废，不问**（问「还用昨天下午5点吗」没有意义，且会把单落到过去） |
| `game` 发生变化 | 作废系统推荐的人（已实现 `booking.py`），点名的人保留并重新校验（已实现 `check_combination`） |
| 用户说「重新约 / 换一单 / 另外一单」 | 立即整单作废，不问 |
| `pending.asked_at` 距今 > 15 分钟 | 先清 pending，再判草稿 |

阈值说明见 §10。

## 五、交互

### 5.1 整单确认（不是逐槽）

```
上次你在约《血染钟楼》9 人、周宁，还要接着这单吗？
[接着约]   [重新开一单]
```

| 用户反应 | 处理 |
|---|---|
| 选「接着约」 | 恢复草稿，继续补缺的槽 |
| 选「重新开」 | 清空草稿与 pending，按新的一句走 |
| 不回答，直接说「卡卡颂6个人」 | 视为重新开（新信息覆盖，不卡住用户） |
| 含糊（「都行」「看你」） | 当作接着约 —— 后面摘要还有一道确认闸 |

### 5.2 展示层永远标注来源

摘要里的每个槽都要能看出是「本次说的」还是「沿用上次的」：

```
请确认预约：《阿瓦隆》，8 人，2026-12-01 15:00，时长 120 分钟，
主持：周宁（沿用上次选的）。回复「确认」我就为您锁定。
```

`host_carried` 已经实现了这一条，其余槽位沿用同理。

## 六、数据与节点落点

### 6.1 新增字段

| 位置 | 字段 | 用途 |
|---|---|---|
| `State.draft` | `updated_at`（ISO 字符串） | 每次 `book` **真的改写槽位**时刷新；闲聊不刷新 |
| `PendingQuestion` | `asked_at`（ISO 字符串） | 与既有 `asked_turn` 并存，时间维度用它 |
| `State`（session 层） | `last_seen_at`（ISO 字符串） | 每轮入口刷新，记录「用户刚才说话了」 |

`state.py` 的 `PendingQuestion` 是 TypedDict，加字段记得同步 `new_pending()`。
时间戳一律走 `agent_graph/clock.py: now_iso()`（北京时间、秒级 ISO），不要在节点里自己
`datetime.now()`。

**标定阈值时注意**：沉默时长要取**相邻两次 `last_seen_at` 的差**，不要用
`last_seen_at - draft.updated_at` —— 同一回合里 `updated_at` 是在 LLM 之后才写的，
两者相减可能得到负数。

### 6.2 新增节点 `draft_guard`

插在 `turn_entry` 之后、`route_entry` 之前：

```
START → turn_entry → draft_guard ─┬─ 需要确认 → end_turn
                                  └─ 不需要   → route_entry ─→ {dispatch | split | end_turn}
```

它只做三件事，且**无副作用**（不写库、不改槽）：

1. 清掉超时的 pending
2. 判断草稿是否过期（按 §4 的规则表）
3. 需要时置 `resume_ask` / 建一条 `expected="resume_or_new"` 的 pending，然后结束本轮

放在 `turn_entry` 之后的原因：入口刚处理完「这句话是不是在回答某个 pending」，
此时再判「这份草稿还算不算数」语义最清楚，也不会和回填逻辑打架。

### 6.3 确认问句要走 pending，不能让模型自由发挥

`resume_or_new` 是新的 `Expected` 取值，`read_answer` 里显式解析两种回答；
否则这句问话会被 NLU 当成普通消息，用户回「接着约」可能被识别成新的预约意图。

## 七、与「偏好」分层

同一个名字有两种含义，不能混：

| | 存在哪 | 含义 | 过期 |
|---|---|---|---|
| `draft.host_name` | 会话状态 | 这次这一单临时选的 | 随草稿 |
| `user_preferences` | 数据库 | 「我常约周宁」 | 不过期，用户可改 |

展示时措辞必须区分：「沿用上次选的周宁」 vs 「你常约周宁，要还约他吗」。

## 八、「清空对话」按钮

### 8.1 现状问题

见 §2.4：只清前端，服务端全部保留 —— 名不副实，而且正是「怎么还记得」这类困惑的来源。

### 8.2 三个选项

| 方案 | 做法 | 评价 |
|---|---|---|
| A | 保持纯前端，按钮改叫「清屏」并注明「不影响预约进度」 | 诚实，但用户想要的多半是「重开」 |
| B | 拆成「清屏」+「重新开始」两个动作 | 语义最干净，MVP 多一个按钮 |
| C | 一个按钮 = 真正的重开：清屏 + 后端重置该会话 | 符合心理预期，一处歧义 |

**建议 C。**

### 8.3 实现要点

- 后端加 `POST /chat/reset`：`await runtime.checkpointer.delete_thread(thread_id)`
  （`BaseCheckpointSaver.delete_thread` 在 langgraph 0.2.76 上存在，已确认）
- 前端沿用现有的 `uiConfirm`，危险样式

### 8.4 文案（要说清清什么、不清什么）

```
清空对话
屏幕记录和当前未完成的预约都会被清掉。
已经预约成功的场次不受影响。
[取消]  [清空]
```

| 清 | 不清 |
|---|---|
| 聊天记录 | `user_preferences`（常约的主持人等偏好） |
| 当前草稿 | 已落单的预约（`host_schedules`） |
| 正在等回答的问题（pending） | |

### 8.5 与 §4 的关系

这个按钮就是「草稿 TTL 归零」的手动入口 —— 第二步上线后，它是整单确认框的第三个出口。
两处文案要统一，别一处叫「重新开一单」、一处叫「清空对话」。

## 九、测试清单

| # | 场景 | 期望 |
|---|---|---|
| 1 | 30 分钟内再次说话 | 不问，直接续用草稿 |
| 2 | 31 分钟 | 问一次；选「接着约」→ 槽位保留 |
| 3 | 31 分钟 | 问一次；选「重新开」→ 槽位清空 |
| 4 | 隔天 | 不问，直接作废 |
| 5 | `start_time` 已过去 | 硬作废，并说明一句 |
| 6 | 过期后直接说新游戏 | 不问了，按新的覆盖 |
| 7 | 一轮多片段 | 整单确认只问一次 |
| 8 | pending 超 15 分钟 | 不再把「嗯」当成答案 |
| 9 | 咨询回答「周宁」 | 草稿仍为空（已实现，回归用） |
| 10 | 清空对话 | 服务端 `draft/pending/history` 全空，`turn_no` 归零 |
| 11 | 清空对话 | `user_preferences` 与已落单的预约不受影响 |

## 十、风险与待标定

1. **阈值是推出来的，不是测出来的。** 30 分钟 / 24 小时 / 15 分钟都基于「桌游预约的
   思考中断通常几分钟内结束」这一假设。上线前应导出一批真实会话的相邻消息间隔分布，
   用分位数定值（例：P90 间隔作为「沉默续接」的上界）。
2. **确认问句可能被误分类。** 必须走 pending（§6.3），不能依赖模型识别。
3. **跨天判定依赖时区。** 用 `config.time_config` 的北京时间，不要用 UTC 日期。
4. **`updated_at` 的刷新点要唯一。** 只在 `book` 真正改写槽位时刷新，否则任何一句闲聊
   都会延长草稿寿命，「过期」永远不会发生。

## 十一、落地顺序

1. ✅ **「清空对话」接后端** —— `POST /chat/reset` + `ChatRuntime.reset_thread`
2. ✅ **两个时间戳** —— `draft.updated_at`（改槽才刷新）、`pending.asked_at`、`last_seen_at`
3. ✅ **`draft_guard` 节点 + 整单确认** —— 规则在 `agent_graph/draft_policy.py`，阈值是模块常量
4. ⏳ 拿到真实间隔分布后再回填 §10.1 的阈值
