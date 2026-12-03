# 待办清单

> **唯一来源**：上下文压缩会丢对话，不会丢文件。开工前先读，做完同步改状态。
>
> 约定：
> 1. 完成一项 → 改成 `- [x]`、补日期、**移到「已完成」**，不要留在待办区；
> 2. **编号稳定**（聊天里会说"做 #21"），完成也不重排别人的号；
> 3. 回复结尾列的待办必须和这里一致，不一致以本文件为准；
> 4. 新增判断点必须回 `docs/judgment-map.md` 登记。

**状态**：未完成 **3 项** · 已完成 **31 项** · 最后刷新 2026-12-03

---

## 待办（按建议顺序）

- [ ] **#23 · 主持类型可选清单收成一份** —— 同一句话现在有三个版本、措辞已分叉：
  `message_builder.py:26`「专业主持人、店员带玩、自助，**或**少儿向主持」/
  `appointment_processor.py:109`「专业主持人、店员带玩、自助、少儿向主持」/
  `input_parser.py:35`（枚举 + 中文括号）。
  做法：`config/constants.py` 加 `host_type_choices(style="or"|"plain")`，
  `HOST_TYPE_LABELS` 就在那儿，枚举↔中文的家本来在那。**验收**：三处都改成调它，
  文案里不再出现硬写的枚举串；`tests/test_architecture.py` 加一条"源码里不许再出现
  `专业主持人、店员带玩`"。

- [ ] **#24 · `consult._asked_slot()` 不再读中文反推** —— 现在靠
  `if "请问" not in text: return None` + `"哪一天"/"主持人"` 判断下层在问什么，
  改 `wording.ASK_TIME` 的措辞就会**静默失效**（追问不再是正式 pending，下一句丢上下文），
  且测试测不到（测试直接断言中文）。
  做法：`FactualResponder.reply()` 返回结构化缺参（`(text, ask)` 或小对象 `Reply(text, ask)`），
  `consult` 读字段、不读文案；`wording` 只管怎么说，不再承担"这句话的语义"。
  **代价**：动 `reply()` 签名 + 3 个调用点 + 若干测试。**排期**：#23 之后再做。

- [ ] **#25 · 清掉迁移遗留的死文件 / 死类** —— 用可达性扫描（AST 追引用 + 模块级根）找到的，
  全都有 grep 证据：
  | 位置 | 规模 | 证据 |
  |---|---|---|
  | `db/local_db.py` | 163 行 | 全仓 0 引用，连 `db/__init__.py` 都没 import 它 |
  | `api/core/response_models.py` | 78 行 | 只被 `api/core/__init__.py` star-import，没有任何路由用那 6 个模型 |
  | `db/db_router.py: UserBehaviorDBRouter` | ~22 行 | `db/__init__.py` 只导出另外三个 Router |
  | `agent_graph/text.py: thought()` | 3 行 | 同文件的 `push_thought()` 在用，这个没人用 |
  **验收**：删完 `pytest` 全绿、`/health` 正常、`grep` 不再出现这些名字。
  **附带确认**：`api/user_behavior_analysis.py` 的 `router` 与 `router_underscore` 都注册了
  `/dashboard_data`，要判断是故意双入口还是历史重复。

---

## 依赖与顺序

```
#23           独立小改（都是文案）
#24           动 reply() 签名，排在 #23 之后
#25           纯删除，随时可做
```

建议执行序：**#25 → #23 → #24**（#25 是减法，先做不影响别人）

---

## 已知边界（判断过不做，不是忘了）

- 首轮只说"今天、明天都行"（无任何上下文）：行为取决于模型，可能回"没太听清"。
  可接受 —— 先问"预约还是咨询"更合理；两条路都**不会写脏数据**。
- `ask.targets` / NLU 的 `games` 字段暂不做。触发条件：`find_games` 开始误判，
  或出现"这两款哪个更便宜"这类**跨实体比较**。
- 其余"明确不做"的 3 条在 `docs/judgment-map.md` 末尾，写明了理由 —— 没读它之前别推翻。

---

## 已完成（最近在前）

### 2026-12-03

- [x] **改名 + 删死状态 + 修一处漏接** ——
  ① `agents/common/parsing.py` → `values.py`（`parsing` 和 `agent_graph/parse/` 撞名，
  一个是"认槽值"一个是"认时间形状"，同名会让人以为是同一套）；
  ② 删 `busy_periods_dict` + `AppointmentDatabase.update_memory_schedule()`（**只写不读**：
  往全局 dict 里 append 不带日期的 `"15:00"`，跨天就错，且没有任何读方）——
  连带 2 个调用点（`commit.py`、`appointment_processor.py`）和 4 个测试替身；
  忙闲真正来源是 `hosts.get_host_schedules()`（DB），没丢功能；
  ③ **修自己的漏接**：上一轮加了 `wording.game_fields_many()`，但 `responder.py` 还在手写
  `prefix + game_fields(game)` 循环 —— 现在真接上了，真机复验「有阿瓦隆和血染吗」两行都对。

- [x] **`config` 只放配置，理解用户的话搬进 `agents/common/`** ——
  `normalize_host_type` / `parse_player_count` 从 `config/constants.py` 搬到
  `agents/common/parsing.py`；`is_status_question` 在 `common/text_rules.py`。
  分界：**config = 定一次就不动的配置契约**（枚举、标签、发言人、`is_known`）；
  **common = 会随用户说法演进的判断与转换**。新增守卫
  `test_config_holds_configuration_not_understanding`（config 不许再长出这两个函数）。

- [x] **#4 · 拆掉 `factual` → `appointment` 的跨域依赖** —— `is_status_question` 搬到
  `agents/common/text_rules.py`（实现原样搬，行为不变）；`message_builder` 改成转出，
  老 import 路径仍可用。新增 `tests/test_architecture.py`：两个领域**顶层**都不许 import 对方
  （函数里的 lazy import 不算 —— 那是"用到时才取"）。

- [x] **#2 · `/health` 的开关** —— `fingerprint.exposed()` 读 `EXPOSE_FINGERPRINT`，
  只认明确关闭值（0/false/no/off）；关掉后 `/health` 只回 `{"ok": true}`。
  **启动日志照打**（日志在服务器侧，不是公开面）。`.env.example` 补了一行说明。
  真机验过两种模式：默认带 git/pid/知识数；设 0 后只剩 ok。

- [x] **文案层改名 + 营业时间移出代码** ——
  ① `copy.py` → `wording.py`（原名和标准库 `copy` 撞、又像"复制文件"）；
  ② 「有，」前缀与多款拼接收进 `wording.game_fields_many()`，分派里不再拼字符串；
  ③ **营业时间从知识库读**：`services/store_hours.py` 按 `category=营业时间` 精确取一条、
  正则解析 `12:00 到 22:00`，缓存；`schedule.py` 与文案都改用它，解析失败回落 12–22 并 warning；
  知识库增删改后调用 `invalidate()`（真机验过：改知识 → 重新读 → 改回）。

- [x] **#5 · `responder.py` 拆文案层** —— 新增 `agents/factual/copy.py`（128 行，纯字符串：
  固定话术、`moment_free/busy/closed`、`who_*`、`day_*`、`profile_*`、`host_list`、`game_fields`）。
  `responder.py` 225 → 207 行，只剩分派 / 取数 / "算完交给文案层"。
  顺带按 `docs/reply-style.md` 把"某天的空档"也改成时间前置：「明天，陈屿的空档是 …」。
  320 passed；评估 26 条全过。

- [x] **#21 · `time_parser` 注入 `FactualResponder`** —— `ports` 新增 `_parse_time`
  （返回 datetime；`Deps.time_parser` 返回字符串，两者契约不同，不能共用一个函数），
  删掉 `_read_time` 里 `create_chat_model()` 的 fallback，改为**没注入直接报错**。
  测试：`test_time_reading_requires_injection`（不注入必炸）+ live deps 端口守卫加一条断言。

- [x] **#22 · 文案顺序规范** —— `docs/reply-style.md`：四类骨架（清单/问答/追问/拒绝冲突）、
  6W 当检查清单不当模板、**反例库**（比正例有用）、代码→规则对照表。
  顺带改掉一条真文案：「陈屿在明天 15:00有空」→「明天 15:00，陈屿有空」（`_moment` 时间前置），
  `tests/test_time_display.py` 钉住。三连问留到 `#5` 拆文案层时一起改。

- [x] **重命名 `time_parse.py` → `moment.py`** —— 三个时间文件（`parse/time.py` 形状、
  `moment.py` 时刻、`clock.py` 时间戳）原来两个几乎同音，改哪个全靠猜。`git mv` + 5 处 import。
- [x] **#16 · 解析器合并成 `agent_graph/parse/`** —— `numbers.py`（中文数字，只换紧挨单位的）/
  `duration.py` / `time.py`（钟点线索、候选日、格式正则）；`clock.py` 只剩业务时刻。
  改边界只改一个文件。纯搬家：318 passed、评估 26 条全过。
  同一轮把 `agents/factual/time_parse.py` 改名 `moment.py` —— 原来三个文件都叫 time，选哪个靠猜。
- [x] **#18 · 多实体与否定** —— `_negated()` 只看匹配前 3 字（不要/不玩/除了/不选），
  `不要血染`→None；**「没有血染吗」不算否定**（那是在问有没有）。
  `existence_focus()` 让「血染钟楼有阿瓦隆吗」只答阿瓦隆。目录层 2 + 事实层 3 条测试。
- [x] **#20 · pending 过期：轮次为主，时间只做保险丝** —— 先做过"15 分钟"版被推翻
  （问一句去忙、三小时后回来，按分钟过期会把上下文砍断）。现在按轮次（yes_no 2 轮 /
  其余 6 轮）+ 24 小时保险丝；守卫另记 `resume_asked_at`，同一份草稿只问一次。
- [x] **#13 · pending 回答合并进 NLU** —— 提示词加 `answer_to_pending`；词表认不出时把原问题
  作为上下文交给**同一次**调用（不额外花钱）。**yes_no（摘要确认）故意不接** ——
  那一步判错就是落单、不可逆。
- [x] **#14 · 语义判断点盘点** —— `docs/judgment-map.md`：23 个判断点（语言 17 / 状态与数据 6）。
  结论：状态类一处都不该接模型；语言类当时还剩 3 处靠词表（`#13` `#18` 之后只剩「事实类别」，未立项）。
- [x] **#17 · 人数：这一层不猜中文数字** —— 删掉「一个人→1 / 两个人→2」两个特判。
  教训：只特判 1、2 的结果是"2 能过、3 不能过"——不是 3 少见，是有人先写了 1 和 2。
- [x] **草稿过期只看间隔，不看日历** —— 23:19 建的草稿 00:04 只隔 45 分钟，却因"跨天"被静默清掉。
  现在 30 分钟内静默续用 / 30 分钟~24 小时整单确认 / 超 24 小时作废 / 时间槽已过硬作废。
- [x] **#19 · `host_type` 合法值前移** —— 提示词写明四个枚举及中文对应；`normalize_host_type()`
  改精确映射，18 条测试（含「不专业」「专业主持人小姐姐」必须 None）。真机「…，专业主持人」能抽到。

### 2026-12-02

- [x] **#15 · 对话级评估集（轨迹级）** —— `tests/fixtures/conversations.json` +
  `tools/eval_conversations.py`（pass/flaky/fail/known，`_age_minutes` 让"旧草稿"永不过期）。
  **第一次跑就逮到两个真 bug**：事实层吐机器时间、`一个半小时`→30 分钟。
- [x] **#6 · `/admin` 报 500** —— 两个模板在 git 历史里从没存在过，路由从出生就 500、也没人链接。
  删掉两条路由（现在 404）+ `tests/test_admin_routes.py` 钉住"别加回来"。
- [x] **#7 · 前端不渲染 markdown** —— `web/static/markdown.js`：先转义 HTML 再渲染
  `**粗体**` / `` `代码` `` / 列表 / 标题。顺带修掉 `innerHTML = 原文` 的注入面。
- [x] **#10 · 重启本地服务** —— 旧进程 9:40 起、代码 13:15 改 → 确实在跑三小时前的代码。
- [x] **#12 · 语义判断评估集** —— `pending_answers.json` 45 条 + 4 种策略跑分。
  结论（`docs/postmortem.md` §7.7）：**朴素混合比纯 LLM 差**，词表的误报是唯一原因。
- [x] **修 · 「放弃」被无视 / 守卫重复追问** —— 否定词表缺「放弃」，同时守卫每轮重问。
  补词 + 已有同类 pending 就不再问。
- [x] **#3 · 主持人名单两套缓存** —— 收进 `HostService.get_all_hosts()`（类级、返回副本、可失效）；
  顺带发现 `initialize_default_hosts()` 每次都查库 → 改成冷启动才做种子检查。
- [x] **#1 · 检索"差多少分没过"** —— `search_with_meta()` 返回 `best_score`；诊断表加列（带迁移）。
  实测未命中最高 0.536，离 0.6 只差 0.064。

### 更早

- [x] **P0 · 端到端冒烟**：`pytest -m smoke`，19 条（真模型 + 真库）
- [x] **P1 · 规则表化**：`RULES` 有序表 + 行为快照 + 覆盖率断言、属性词表、实体只吃原话
- [x] **启动指纹**：`config/fingerprint.py` + `GET /health`
- [x] **每轮诊断落库**：`turn_diagnostics` + `tools/turn_stats.py`
- [x] **含糊时间**："今天、明天都行" 不写进草稿，直接追问
- [x] **知识库补齐 6 款游戏介绍**：写法规范见 `docs/knowledge-gaps.md`
