# 记忆闭环设计稿：把 `user_preferences` 接回对话

> 状态：**已实现（2026-12-16）** —— 规则：**所有推荐/偏好只出现在追问（含摘要确认）里，
> 用户看到并显式回应后才进入槽位；不静默改写 `draft`**。验证记录见 §9。
> 一句话：落单写 `user_preferences`；每轮召回 top 偏好快照写进 turn 态，**只**用于生成追问里的可见建议。
> 相关：`docs/judgment-map.md`（语言归模型、状态与数据归代码）、`docs/decisions.md`（取舍）、
> `docs/observability.md`（`turn_diagnostics`）。

**话术（已实现，可用于简历 / 面试）**：

> 实现了轻量级用户偏好长期记忆闭环：落单后按规则提取 5 类偏好并累计置信度；新会话每轮召回 top 偏好，
> 作为澄清追问里的可见建议交给用户确认，而不是静默改写槽位。

---

## 1. 为什么做 / 做什么 / 不做什么

### 为什么

「记忆闭环」缺的是最后一段：**采集 → 存储 → 注入下一轮**。前两段已落地（`BookingDatabase` 落单后写
`user_preferences`），第三段是空的 —— 用户每次开新会话都要重新说一遍游戏、时长、主持类型。
不复活已删除的 `recommendation_generator`；只做确定性、可解释的「问句里给建议」。

### 做什么

1. 每轮开始读一次偏好快照（按 confidence 最高的值，per type），放进 turn 层 `state["prefs"]`。
2. 把五类偏好**全部变成追问里的可见建议**，由用户自己确认：
   - `host_type` / `game` / `time`：缺槽追问里带一句提示（例如「上次你选的是「专业主持」」），**不预填**；
   - `duration`：有偏好且与目录建议不同 → 不静默按目录建议定，追问「上次 90 分钟，还是按建议 45 分钟？」；
   - `host`：未点名主持人、候选池里偏好主持人有空 → 先问「上次约的是周宁，他也有空，这次还约他吗？」。
3. 用户回应后才进入 `draft`（或走现有 `agree_host` 流程）；用户的显式输入永远优先。

### 不做什么

- **不**自动填任何偏好值（不需要 `host_type_from_preference` / `duration_from_preference` 这类来源标记）。
- **不**让偏好静默影响主持人选择（`host` 只在追问里出现；不参与「没被问到」时的排序）。
- **不**把偏好塞进 NLU 提示词（违反 `judgment-map.md` 的分工；prompt 变更会牵动对话评估）。
- **不**覆盖本轮/草稿已显式给出的值；**不**覆盖库里的硬事实（人数区间、允许主持类型、主持人档期）。
- **不**新建偏好摘要表/缓存表；**不**做「再来一单」、偏好衰减、TTL；**不**复活推荐模块。
- **不**把偏好写进 `bookings` 当事实；落单仍以 `bookings` 为准。

---

## 2. 现状与代码事实

### 2.1 表与读写路径

| 环节 | 位置 | 事实 |
|---|---|---|
| 表 | `src/boardgame_booking/db/models.py:72` `UserPreference` | `user_id / preference_type / preference_value / confidence_score / last_updated`；`preference_value` NOT NULL |
| 写（唯一入口） | `domain/booking/booking_database.py:102-108` `_record_user_behavior` → `PreferenceManager.update_preferences_from_booking` → `UserBehaviorRepository.update_user_preference` | 落单成功后调用；同 `(user, type, value)` 已存在则 `confidence_score += 1`，否则新增一行；失败只打日志，不影响落单 |
| 写出的五类值 | `domain/user_behavior/preference_manager.py:30-108` | `host` = `str(host_id)`（仅非自助有）；`host_type` = draft 里的规范 code；`game` = 规范游戏名；`time` = `start_time.hour` 归为 `上午(6–12) / 下午(12–18) / 晚上(其余)`；`duration` = 实际分钟数字符串 |
| 读 | `PreferenceManager.get_user_preferences(user_id)`（`:110`） | 按 `confidence_score desc` 取**每 type 第一条**（`get_top_preferences` 可取列表）；`get_preference_summary` 给回访/分析页 |
| 清 | `PreferenceManager.clear_all_preferences`（`:186`） | 目前只有领域方法，没有 HTTP/UI 入口 |
| 现有使用面 | `domain/user_behavior/facade.py`（回访提醒）、`api/user_behavior_analysis.py`（`/analysis`、`/dashboard_data`、`/send-reminder`） | **`graph/` 完全不读** |

### 2.2 图里的相关现状

- `graph/ports.py`：`Deps`（`:18-30`）**没有偏好端口**；`build_live_deps(user_id=...)` 在
  `ChatRuntime.get_app`（`api/chat_handler_graph.py:86-100`）里**按用户构建一次并缓存**
  → 快照**不能**在构建 deps 时读（落单会更新偏好，缓存会陈旧）；必须**每轮**读。
- `graph/state.py` / `nodes/entry.py:14-33`：State 分「会话层 / turn 层」，`RESET` 每轮重置 16 个 turn 字段。
- 时长默认：`domain/booking/booking_processor.py:96-98` `_resolve_game`：没给 `duration`（或上一轮只是
  `duration_defaulted`）时自动用目录 `duration_min`，置 `duration_defaulted=True`；
  `message_builder.create_missing_info_questions` / `create_booking_summary` 文案说「已按建议时长」。
- 主持类型推断：`booking_processor.py:101-125` `_infer_host_type`：只有点名主持人时按
  （主持人类型 ∩ 游戏允许类型）唯一才填，否则追问「请选一种主持类型」。
- 缺槽追问：`nodes/commit.py:30-34` `missing_slots`；`:76-103` `commit_ask` →
  `MessageBuilder.create_missing_info_questions(missing, draft)`（`message_builder.py:177-183`）。
- 主持人查找：`domain/booking/host_finder.py:131-182` `find_host_with_thought`：
  点名 → 查该人，没空找同类相似；没点名 → `filter_hosts_by_type` →
  `filter_hosts_by_preference(draft["preference"])`（**用户本轮嘴上说的专长偏好**，不是历史偏好）→
  `find_available_host` 取第一个有空者 → `commit_lookup`（`nodes/commit.py:158-200`）直接写
  `draft.host_name/host_id` 并出摘要确认。
- 主持人推荐确认已有机制：`state.py:69-76` `Booking.recommended_host / original_host /
  awaiting_confirmation / recommendation_declined`；`book` 节点 `agree_host`（`:221-239`）/
  `reject_host`（`:240-250`）处理；`create_recommendation_declined_message` 的拒绝文案是
  「好的。您可以换一个时间，或告诉我其他主持类型，我再帮您看档期。」（为「点名主持人没空」场景写的）。
- NLU 入参：`graph/nlu.py:118-131` `payload_for` 只有 `fragment / draft / clarification / recent`，无偏好。
- 测试现状：`tests/test_user_behavior.py` 覆盖 `PreferenceManager` 读写/清除；`tests/test_personal_activity.py`
  覆盖落单写归属；**graph 层没有偏好注入测试**；对话评估语料用全新临时库用户 → 没有偏好。

---

## 3. 规则表（定稿）

### 3.1 优先级（固定）

| 级 | 来源 | 说明 |
|---|---|---|
| 1 | 用户本轮/草稿**显式**给的值 | 含 pending 回答、澄清回复、本轮 NLU 抽到的槽位；永远优先 |
| 2 | 库里的**硬事实 / 规则** | 游戏目录 `min/max/allowed_host_types`、主持人 `host_types` 与档期、时间合法性；偏好建议必须先过这层校验 |
| 3 | **历史偏好**（`user_preferences` 每类 confidence 最高） | 只以「追问里的建议」形式出现；初定不设置信度阈值（`min_confidence = 1`，见 §7） |
| 4 | 现有系统默认 / 模板追问 | 目录建议时长（仅无偏好差异时）、`commit_ask` 固定问句 |

### 3.2 每类偏好的交互点（全部在追问里，不预填）

| 偏好类型 | 触发条件 | 出现在哪 | 文案（初定，不押模型措辞） | 用户回应 → 结果 |
|---|---|---|---|---|
| `host_type` | `missing_slots` 含 `host_type`，偏好存在，且（无游戏 或 偏好值 ∈ 游戏 `allowed_host_types`） | `commit_ask` 的 host_type 问句后追加一句 | 原句：`请问需要哪种主持？专业主持、店员主持、自助。` → 追加：`上次你选的是「专业主持」，回复「专业主持」即可。` | 说出类型名 → NLU 抽成显式槽位；说别的类型 → 直接覆盖。**不新增 yes/no 解析** |
| `game` | `missing_slots` 含 `game`，偏好存在且该游戏仍在目录里 | `commit_ask` 的 game 问句后追加 | `请问想玩哪款桌游？例如血染钟楼、卡卡颂、恐龙小镇。（上次约的是《卡卡颂》，回复游戏名即可）` | 说出游戏名 → 显式槽位；不补 → 照常追问 |
| `time` | `missing_slots` 含 `start_time`（或只有日期没钟点），偏好存在 | `commit_ask` 的 start_time 问句后追加 | `请问您想预约哪一天、几点开局？（你通常下午来，要看看周六下午吗？）` | **仍要用户给具体钟点**；不编造 `start_time` |
| `duration` | 用户本轮/草稿未显式给 `duration`；目录已给出建议时长；偏好时长合法、且**与目录建议不同** | 不让 `_resolve_game` 静默按目录默认定 → 留成缺槽，`commit_ask` 追问 | `时长按上次的 90 分钟，还是按《卡卡颂》建议的 45 分钟？回复分钟数即可（回复「按建议」用建议时长）。` | `90分钟` → 显式值；`按建议/默认` → 见 §4.4 的确定性词表取目录建议；说别的分钟数 → 显式值。**无偏好 / 偏好与目录相同 / 用户明说时长 → 维持现状，无额外追问** |
| `host` | `commit_lookup` 阶段：未点名主持人、需要主持、`host_type` 有值；偏好 host 在**当前候选池**内、支持该 `host_type`、该时段**有空** | `commit_lookup` 先问一句，不写 `draft.host_name` | `上次你约的是周宁，这个时段也有空，这次还约周宁吗？回复「好」就约周宁，说「换一位」我另找同类型有空的主持人。` | 「好/是」→ 走现有 `agree_host`（写 `draft.host_name/id`）→ 摘要；「换一位」→ 走 `reject_host`：记下拒绝的 host id、同轮继续找下一位有空者 → 摘要。偏好 host 不在池内/没空 → 不提问，完全走原流程 |

补充约束：

- **`host_type` 偏好出现在 `game` 未知时**只显示「上次选的是…」但不自动填；`game` 确定后发现偏好类型不被允许 → 不再提示（避免把用户往死路引）。
- **`host` 与专长 `draft["preference"]` 的先后**：先按现有 `filter_hosts_by_preference` 过滤专长，再在该候选池里找偏好 host；显式专长要求优先，历史 host 不能把不符合专长的人拉回来。
- **偏好值校验失败一律静默忽略**（不提示、不抛）：未知 `host_type`、已下架游戏、非数字/≤0/>240 的时长、不存在的 host id。
- 追问里**不出现**「不要偏好」的额外快捷词；用户说其他合法值即为覆盖。追问提示不重复出现在摘要里（用户已回应过）。

### 3.3 选型理由（为什么不是别的做法）

| 备选 | 不做 / 不选的理由 |
|---|---|
| 用偏好静默填默认值 | 用户看不到依据；错一次就要在摘要里才发现；改为在追问里可见 |
| 偏好静默影响主持人排序 | 两个候选都有空时用户不知道系统按什么挑的；改为候选有空时先问用户一句 |
| 把偏好写进 NLU payload 让模型参考 | 不可测、prompt 变长牵动评估；且违反 `judgment-map.md` 分工 |
| 自动填 `game` / `start_time` | 错一次整套条件全错，误判成本高于多问一句 |
| 建偏好摘要表 / 缓存 | 多一份需要同步的数据源（你明确反对维护两份真相）；每轮读一次偏好表足够便宜 |
| 复活 `recommendation_generator` | 已删除；本设计不新增 LLM 判断点 |

---

## 4. 实现（读路径、文案与状态）

### 4.1 每轮读一次偏好快照

- `graph/ports.py` 的 `Deps` 新增可选字段：
  `preferences: Optional[Callable[[], Dict[str, str]]] = None`
  （返回如 `{"host": "3", "host_type": "pro_host", "game": "卡卡颂", "time": "下午", "duration": "90"}`）。
  - `build_live_deps` 接成闭包：调 `provider.user_behavior()` / `PreferenceManager.get_user_preferences(user_id)`；
    读失败/异常 → 返回 `{}` 并 `logger.debug`（偏好读不到不能挡预约，也不落 `llm_error`）。
  - 传 callable 而不是快照：`ChatRuntime.get_app` 的 deps 按用户缓存，闭包每轮读新值；落单后下一轮立刻生效。
  - 测试里 `Deps(...)` 默认 `None` → 行为与今天完全一致（现有测试不用改）。
- `turn_entry` 每轮 `state["prefs"] = deps.preferences() if deps.preferences else {}`（字段加入 `entry.RESET` 每轮清；异常 → `{}`）。

### 4.2 新增纯规则/文案模块 `domain/booking/preference_hints.py`

纯函数，不碰 DB、不调 LLM（单测可直接穷举）：

- `preferred_host_id(prefs) -> Optional[int]`：解析 `host`，非法返回 None。
- `preferred_duration(prefs, max_minutes=240) -> Optional[int]`：解析 `duration`，非数字 / ≤0 / >240 返回 None。
- `host_type_hint(prefs, allowed_host_types) -> str`：合法（已知 code 且在允许集合内）才返回提示句；
- `game_hint(prefs, valid_game_names) -> str`：游戏仍在目录才返回提示句；
- `time_hint(prefs) -> str`：`time ∈ 上午/下午/晚上` 才返回提示句；
- `duration_question(prefs, draft, catalog_default_minutes) -> str`：有偏好、合法且 ≠ 目录建议时返回「上次 vs 建议」问句；
- `build_question_overrides(...) -> Dict[str, str]`：按缺槽组合出要替换的追问句（commit_ask 用）；
- `apply_duration_preference_rule(draft, prefs, catalog_default_minutes, explicit_duration=False)`：时长默认规则（偏好与目录建议不同时留成缺槽追问、显式时长优先）；
- `resolve_duration_choice(text, preferred_minutes, catalog_minutes) -> Optional[int]`：两选问句的确定性词表；
- `preferred_host_from_candidates(prefs, candidates) -> Optional[Dict]`：只在传入候选池里找偏好 host（不查库、不看档期）。

### 4.3 调用点

| 节点/方法 | 改动 |
|---|---|
| `nodes/commit.py` `commit_ask` | 读 `state["prefs"]` + 目录（`list_game_names` / 游戏行的 `allowed_host_types` 与 `duration_min`），用 `build_question_overrides(...)` 生成替换问句传给 builder；`duration_pref_pending` 时 duration 问句为两选问句 |
| `MessageBuilder.create_missing_info_questions` | 新增可选参数 `overrides=None`（默认 None = 旧行为逐字不变）；给定某槽的 override 就用它，否则用原模板；`duration_defaulted` 前缀逻辑不变 |
| `BookingProcessor._resolve_game` | 新增守卫：`draft.get("duration_pref_pending")` 为真且 `duration` 缺失时，**不**自动补目录默认（否则每轮都会被重新填回去） |
| `nodes/booking.py` `book`（`intent == "slot"`） | ① `update_history_from_data` 之后：若本轮显式给了 `duration` → 清 `duration_pref_pending`；② 若 `duration_defaulted` 且本轮没显式给 duration、且 `duration_question(...)` 成立 → `pop("duration")` / `pop("duration_defaulted")` / 置 `draft["duration_pref_pending"] = True`；③ 若偏好时长与目录建议相同（或偏好非法）→ 不动，保持现状目录默认；④ 槽位有变化时清 `booking.rejected_preference_host_id` |
| `nodes/commit.py` `commit_lookup` | 未点名 host_name 时先调 `HostFinder` 的偏好候选检查：若偏好 host 在专长过滤后的 `filter_hosts_by_type` 候选池且 `is_host_available` → 返回新追问分支（不写 draft）：`booking.recommended_host = host`、`booking.recommendation_kind = "preference"`、`booking.awaiting_confirmation = True`，回复 `create_preferred_host_question(host)`；偏好不在池内/没空 → 保持现有路径（不按偏好排序） |
| `state.py` `Booking` | 新增两字段：`recommendation_kind: Optional[Literal["preference", "named_unavailable"]]`、`rejected_preference_host_id: Optional[int]`；现有「点名主持人没空 → 推荐相似主持人」分支记 `recommendation_kind="named_unavailable"`（行为与文案不变） |
| `nodes/booking.py` `reject_host` | 若 `recommendation_kind == "preference"`：`rejected_preference_host_id = recommended_host["id"]`，清 `recommended_host / awaiting_confirmation / recommendation_kind`，回复新文案 `create_preference_host_declined_message()`（「好的，这次换一位主持，我再帮你找同类型有空的主持人。」），同轮继续到 `commit_lookup` 找下一位（候选池排除被拒绝的 id）；否则保持原逻辑（`recommendation_declined=True` + 原拒绝文案） |
| `nodes/booking.py` `agree_host` | 复用现有逻辑（把 `recommended_host` 写入 draft）；顺带清 `recommendation_kind` / `rejected_preference_host_id` |
| `MessageBuilder` | 新增 `create_preferred_host_question(host)`、`create_preference_host_declined_message()`；`create_missing_info_questions` 接受 `overrides`；**摘要 `create_booking_summary` 文案不变**（偏好没有静默填过任何槽，用户都显式说过） |
| `HostFinder` | 新增 `find_preferred_host(preferred_host_id, host_type, preference, start, end) -> Optional[Dict]`：候选池 = `filter_hosts_by_type`（+ 有专长 `preference` 时先过 `filter_hosts_by_preference`），在池内找该 id 且 `is_host_available`；供 `commit_lookup` 用 |

### 4.4 时长两选问句的确定性词表（初定）

当上一轮问出 `duration_pref_pending` 的「上次 90 还是建议 45」问句时，`commit_ask` 的 pending 是
`expected="free_text"`（不是 `slot_value`）—— 所以在 `turn_entry` 的 `duration_pref_pending` 分支里，
先把用户原话过一遍确定性词表（命中就直接落成 `duration` 槽位，不走模型）：

- `按建议` / `默认` / `建议时长` / `按建议时长` → 取目录建议时长（`game.duration_min`）；
- `按上次` / `上次那个` / `老样子` → 取偏好时长；
- 其他含数字 → 走现有 `normalize_duration`（"90分钟" → 90）；
- 都认不出 → 维持原逻辑让 NLU 抽槽位 / 追问。

词表只在 `duration_pref_pending` 为真时生效（不影响普通「玩多久」回答）。

### 4.5 观测、回退、维护代价

- **不改表**：不加新表、不改 `turn_diagnostics` 列；不新增 LLM 调用。
- **无开关**：无偏好用户 = 行为与今天完全一致（空快照 / `prefs=None` 文案逐字不变）；回退 = 清偏好或回滚代码。
- 读偏好失败吞掉、不产生 500；偏好只影响问句，**不会**在用户确认前写 `draft` 槽位（测试钉住）。
- 维护代价：新增 1 个纯模块 + 1 个可选参数 + 2 个新 `Booking` 字段 + 1 个 `HostFinder` 方法；没有新增需要人工同步的数据。

---

## 5. 交互示例（before / after）

| 场景 | 现状 | 设计后 |
|---|---|---|
| 老用户（常约专业主持、90 分钟）新会话：「约阿瓦隆，4 人，明天下午 3 点」 | 缺 `host_type` → 追问「请问需要哪种主持？…」 | 追问带提示「上次你选的是「专业主持」，回复「专业主持」即可」→ 用户答「专业主持」才进槽位；用户说「店员主持」则按店员 |
| 老用户：「约卡卡颂 4 人，明天下午 3 点」（没说时长；目录建议 45、上次 90） | `_resolve_game` 静默按目录 45 填好，摘要「（已按建议时长）」 | 不静默定：追问「时长按上次的 90 分钟，还是按《卡卡颂》建议的 45 分钟？回复分钟数即可」→ 用户答「90分钟」→ 摘要时长 90；答「按建议」→ 45；**无偏好/偏好等于 45 → 与现状一致无额外追问** |
| 条件齐了、没点名主持人，偏好主持人周宁有空 | `commit_lookup` 直接挑第一有空者进摘要 | 先问「上次你约的是周宁，这个时段也有空，这次还约周宁吗？」→「好」→ 摘要主持人周宁；「换一位」→ 同轮选另一位同类型有空主持进摘要；周宁没空 → 不提问直接按原流程 |
| 用户只给日期：「周六约卡卡颂 4 人」 | 追问「请问您想预约哪一天、几点开局？」 | 追加「（你通常下午来，要看看周六下午吗？）」——仍要用户给钟点，不自动填 |
| 用户没说游戏：「想约个 4 人局，明天下午 3 点」 | 追问「请问想玩哪款桌游？…」 | 「…（上次约的是《卡卡颂》，回复游戏名即可）」——不自动填 |
| 新用户 / 偏好读取失败 / 偏好值全部校验不过 | 现状全流程 | **完全一致**（空快照，等同于 `prefs=None`） |

---

## 6. 测试清单

### 6.1 纯规则（新 `tests/test_preference_hints.py`）

1. 空偏好 `{}` → 所有 hint 返回空 / None；`duration_question` 不成立。
2. `host_type_hint`：偏好合法（在 `allowed_host_types` 内）才返回提示；游戏不允许 → 不提示；无游戏 → 只提示不校验集合。
3. `game_hint`：偏好游戏仍在目录才提示；已下架 → 不提示。
4. `time_hint`：`上午/下午/晚上` 才提示；非法字符串 → 不提示；永远不改 `start_time`。
5. `duration_question` / `preferred_duration`：偏好 90 ≠ 目录 45 → 生成含两个数字的问句；偏好 == 目录 → None；`abc/0/-5/999` → None。
6. `preferred_host_from_candidates`：偏好 id 在候选池 → 返回该 host；不在池内 → None；非法 id → None。
7. 词表映射（4.4）：`按建议/默认/建议时长` → 目录建议；`按上次/老样子` → 偏好；仅 `duration_pref_pending` 时生效；未置位时不拦截普通回答。

### 6.2 图级（新 `tests/test_preference_memory.py`，沿用 `tests/test_graph.py` 的 `deps()` / `ScriptedChatModel`）

8. `turn_entry` 每轮读快照：有端口 → `state["prefs"]` 有值；无端口 → `{}`；callable 抛异常 → `{}` 且本轮正常。
9. 每轮新鲜：同一用户落单后（callable 返回新值）下一轮立即读到新值。
10. `host_type` 提示：偏好 `pro_host`、说「约阿瓦隆，4 人，明天下午 3 点」→ 回复含「上次你选的是「专业主持」」，且**该轮结束 `draft` 仍无 `host_type`**；用户答「专业主持」→ 槽位填入；答「店员主持」→ 按店员。无偏好同句 → 追问文案与今天逐字一致。
11. `duration` 两选追问：偏好 90、目录 45、未说时长 → `draft` 无 `duration` 且有 `duration_pref_pending`，追问出现「90」「45」；答「90分钟」→ draft 90、标记清除；答「按建议」→ draft 45；**偏好==目录或无偏好** → 不追问、按目录默认（旧行为不变）。
12. `duration` 显式优先：同句说「玩 60 分钟」→ draft 60，不出现追问。
13. `host` 先问再约：偏好周宁、周宁在候选池且有空 → 本轮回复问「还约周宁吗？」、`draft.host_name` 未填、`booking.awaiting_confirmation` 为真；答「好」→ `draft.host_name=周宁` → 摘要；答「换一位」→ 同轮选另一位有空者（**不是周宁**）→ 摘要；周宁没空 → 不提问，走原 lookup 路径。
14. `host` 与专长 `draft["preference"]` 冲突：专长过滤后偏好 host 不在池内 → 不提问、原流程。
15. 拒绝后换条件（换时间/游戏 → `changed_slots`）→ 清除 `rejected_preference_host_id`，之后满足条件可再次询问。
16. 显式点名主持人 → 不走偏好问题（既有路径不受影响）。
17. 既有「点名主持人没空 → 推荐相似主持人」流程：`recommendation_kind="named_unavailable"`，`agree_host`/`reject_host` 文案与行为不变（回归）。

### 6.3 回归与守卫

18. `pytest -q`：**573 passed, 19 deselected**；`tests/test_architecture.py` 分层守卫不破（新模块在 `domain/booking/`，graph 只通过 `Deps.preferences` 读，不直接查 `user_preferences` 表）。
19. `tools/eval_conversations.py --runs 1`：**35 条全过**（评估用全新临时库用户，无偏好 → 全部走 `prefs=None` 分支，回复不变）。
20. 守卫测试：偏好读取异常不产生 500 / 不落 `llm_error`；**用户确认前偏好不改 `draft`**（提示轮结束后 `draft` 无偏好值）；`bookings` 落单数据不受影响。
21. 手工验证：落单一次 → 新开 `conversation_id` 按 §5 走一遍（host_type 提示、duration 两选、host 确认/换人）→ `clear_all_preferences` 后再发一句，回到今天的行为。

---

## 7. 待标定项（已定 / 仍需拍板）

**规则**：全部偏好只进追问（不静默改槽）；`duration` 用两选追问；`host` 先确认再约。
**已按初定值实现**：`min_confidence = 1`、duration 快捷词表（`按建议/默认`、`按上次/老样子`）、
host 拒绝后同轮继续 lookup 并排除被拒 host、host 忙/不在池内不提示。

| # | 问题 | 提议（初定值） | 备注 |
|---|---|---|---|
| 1 | `min_confidence` 阈值 | **`min_confidence = 1`**（一次落单即算偏好） | 初定值，非上线设定；后续可升到 2 |
| 2 | `duration` 问句里的快捷词表（§4.4） | 支持 `按建议/默认`、`按上次/老样子` 两组 | 纯词表、仅在 `duration_pref_pending` 时生效；要不要做由你定 |
| 3 | `duration_pref_pending` 时用户岔开话题/过期 | 沿用现有 pending 过期规则；标记留在 draft，直到用户给出时长或取消 | 不新增过期逻辑 |
| 4 | `host` 拒绝后是否同轮直接找下一位 | **同轮继续 lookup**（少一轮）；找不到再出既有失败文案 | 备选：让用户再说一句 |
| 5 | `host` 候选无空位/不在池内时是否提示「上次的周宁没空」 | 初版**不提示**，完全走原流程 | 少噪音 |
| 6 | `host_type`/`game`/`time` 提示句的定稿措辞 | 见 §3.2；实施前再对照 `docs/reply-style.md` 润色 | 不押模型措辞 |
| 7 | 偏好是否过期/衰减 | 初版**不做**（不读 `last_updated` 加权） | 表无 TTL |
| 8 | 清除偏好入口（HTTP/UI） | 目前只有 `clear_all_preferences()`；若要加入口，写操作按约定加确认框 | 不在本轮范围 |
| 9 | `turn_diagnostics` 是否加 `pref_used` 列 | 初版**不加**；要统计建议命中率时再加 | 避免扩表 |
| 10 | 「上次那款」之类指代 | **不做**（语义判断，需单独评估） | 追问里提示只说游戏名 |

---

## 8. 实施顺序（已完成，2026-12-16）

1. `domain/booking/preference_hints.py` 纯规则/文案 + `tests/test_preference_hints.py`（不接图，可独立验收）。
2. `Deps.preferences` 端口 + `build_live_deps` 接线 + `turn_entry` 写 `state["prefs"]`（进 `RESET`）+ 单测。
3. `commit_ask` / `MessageBuilder.create_missing_info_questions(prefs=...)` 三类提示（`host_type` / `game` / `time`）+ 图测试。
4. `duration` 两选追问：`duration_pref_pending` 流程（`_resolve_game` 守卫、`book` 判定、pending 词表、问句文案）+ 图测试。
5. `host` 先问再约：`HostFinder` 偏好候选检查、`commit_lookup` 追问分支、`agree_host`/`reject_host` 区分 `recommendation_kind`、新文案 + 图测试。
6. 全量 `pytest` + 评估 35 条回归 + 同步文档（`.cursor` 的 D6.2 与 README 视实现补一行；落地后把本文顶部话术同步到 `.cursor` 的 interview/resume 参考里）。


---

## 9. 落地验证（2026-12-16）

- **新增测试**：`tests/test_preference_hints.py` 9 条（纯规则/文案）+ `tests/test_preference_memory.py` 14 条（图级：快照读取、建库读取、`host_type` 提示不预填/无偏好不变/不允许时不提示、`duration` 按建议/按上次/同目录/显式覆盖、`host` 问→同意/拒绝同轮换人/忙回落/点名跳过/换条件清拒绝、`game`+`time` 只提示）。
- **全量**：`pytest -q` → **573 passed, 19 deselected**（含 `tests/test_doc_conventions.py` 3 条守卫：`.cursor` skill 不引用 `docs/`、现行代码/文档不出现带字母的选项代号、skill 里引用的仓库路径必须存在）。
- **对话评估**：`tools/eval_conversations.py --runs 1` → **35 条 pass**（评估用户无偏好，全部走原路径，回复不变）。
- **实现偏差**：`duration` 快捷词表挂在 `turn_entry`（`pending` 为 `free_text`，见 §4.4），不是 `pending.read_answer(slot_value)`；`host` 拒绝后同轮继续 lookup 并排除被拒绝的 host id（`HostFinder.find_host_with_thought(..., exclude_host_id=...)`）；其余按设计。
- **文档/话术同步**：本文件状态改已实现；`docs/observability.md` / `README.md` 计数与测试行；`.cursor` 的 `knowledge_map`（D6.2）、`project_knowledge`、`project_highlights`（话术改为已实现）。
