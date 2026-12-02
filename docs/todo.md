# 待办清单

> **这个文件是待办的唯一来源。** 上下文压缩会丢对话，但不会丢文件。
>
> 约定：
> 1. 每次开工前先读它，别凭记忆列待办；
> 2. 完成一项：把 `- [ ]` 改成 `- [x]`，补上完成日期；
> 3. 回复结尾列出的待办，必须和这里一致 —— 不一致时以本文件为准；
> 4. **编号是稳定的**（聊天里会说"做 #3"），完成也不要重排别人的号。

---

## 代码

- [ ] **#2 · `/health` 暴露 git hash**
  生产前加开关：`EXPOSE_FINGERPRINT=0` 时只回 `{"ok": true}`

- [ ] **#4 · `factual` 依赖 `appointment` 的 `is_status_question`**
  跨域引用（"查进度"的文本谓词）。搬到中性处，或由上层判完再传。

- [ ] **#5 · `responder.py` 218 行混四件事**
  数据访问 / 分派 / 文案拼装 / 时间读取 → 至少把文案拆出去。

- [ ] **#13 · pending 回答合并进 NLU 调用**
  评估结论见 `docs/postmortem.md` §7.7：词表 82.2%、纯 LLM 100%、朴素混合 91.1%、
  强信号混合 100%（省 44% 调用）。但**不要额外调一次模型** —— 实测 0.9s/次，
  而那一轮 NLU 本来就要跑。
  做法：有 pending 时提示词多输出一个字段 `answer_to_pending: accept|reject|unrelated|null`；
  `read_answer()` 保留"整句就是一个词"的快路径；NLU 判 unclear 且有 pending 时才走独立兜底。
  落地顺序：先 A/B（加字段后 intent / 槽位准确率不许掉）→ 再改 `entry.py` 接线。
  高代价动作（清草稿、取消已确认预约）二次确认；未识别时不重复原话，改问"回继续或放弃"。

- [ ] **#16 · 三个解析器合并成 `agent_graph/parse/`**
  `duration.py`（时长）、`clock.normalize_time`（哪一天/几点）、`time_parse.parse_moment`（问句里的时刻）
  现在是三个地方各写一套正则。合并后共用一套"中文数字 → 阿拉伯"和"单位边界"工具，
  同类 bug（子串命中、单位歧义）只在一个文件里犯。**先不动，等 #14 盘点完再决定边界。**

- [ ] **#14 · 语义判断点盘点**
  落 `docs/judgment-map.md`：每个判断点标注「对象是语言还是状态 / 错了会怎样 /
  现在谁在做 / 建议怎么改」。已知错位的：`read_answer()` 的词表、`factual.intent` 的规则表；
  `resolve_game()` 看着像词表，其实真相源在 DB，属于健康的一类。
  产物是一张表 + 优先级，不是代码。

---

## 已知边界（判断过不做，不是忘了）

- 首轮只说"今天、明天都行"（无任何上下文）：行为取决于模型，可能回"没太听清"。
  可接受 —— 先问"预约还是咨询"更合理；两条路都**不会写脏数据**。
- `ask.targets` / NLU 的 `games` 字段暂不做。触发条件：`find_games` 开始误判，
  或出现"这两款哪个更便宜"这类**跨实体比较**。

---

## 已完成

- [x] **#15 · 对话级评估集（轨迹级）**（2026-12-02）
  `tests/fixtures/conversations.json`（18 条）+ `tools/eval_conversations.py`
  （pass / flaky / fail / known 四态，`given._age_minutes` 让"旧草稿"永不过期）。
  **第一次跑就逮到两个真 bug**：
  ① 事实层吐机器时间「陈屿在 2026-12-03 15:00 有空」→ 三处改用 `format_display`
     （新增 `format_display_day` 给"某天的空档"）；
  ② 「一个半小时」被归一成 30 分钟 → `_ONE_AND_HALF` 必须先于"半小时"判断。
  另外把两条 `known_fail`（两游戏一起问 / 否定语境）升成正式用例 —— 它们已经过了。
  ③ 时长解析改成独立模块 `agent_graph/duration.py`：正则咬边界，支持「三个半小时」→210、
     「11.5小时」→690（旧实现因含 "1.5" 算成 90），中文数字只替换紧挨单位的。
     提示词同时要求 duration 带单位；裸小数按小时兜底（模型会丢单位吐 3.5）。
  回归：`pytest` 271 passed；评估 19/19 × 2 遍，0 flaky。

- [x] **#6 · `/admin` 报 500**（2026-12-02）
  两个模板在 git 历史里**从来没有存在过** —— 路由从写下那天起就是 500，也没人链接到它们。
  删掉 `/admin`、`/admin/database` 两条路由（现在 404），加 `tests/test_admin_routes.py`
  钉住"别再加回来"。真要做后台面板是新产品，不是修坏链接。

- [x] **#7 · 前端不渲染 markdown**（2026-12-02）
  新增 `web/static/markdown.js`：`md()` 先转义 HTML，再认 `**粗体**`、`` `代码` ``、
  ``` 代码块 ```、`- 列表`、`# 标题`。`index.html` 四处渲染点改用它。
  顺带修掉一个隐患：原来 `innerHTML = 原文`，用户输入里的 `<img onerror>` 会被执行。
  DOM 实测：`<strong>` 1 个、`•` 2 个、星号 0 个、`<img>` 已转义；真机对话正常。

- [x] **#10 · 重启本地服务**（2026-12-02）
  旧进程 9:40:46 启动，代码 13:15 改过 → 确实在跑三小时前的代码。
  现进程：`ddb764b+dirty · 知识库 13 篇 · 端口 8001 · --reload=否`。
  真机验过：「有血染吗」→ 有，《血染钟楼》…；「阿瓦隆怎么玩」→ 正常介绍。

- [x] **#12 · 语义判断评估集**（2026-12-02）
  `tests/fixtures/pending_answers.json`（45 条标注语料）+ `tools/eval_pending_answers.py`
  （4 种策略跑分、带缓存、`--no-llm` 免费模式）。结论写进 `docs/postmortem.md` §7.7：
  **朴素混合比纯 LLM 差**，词表的误报是唯一原因；强信号短路 100% 且省 44% 调用。

- [x] **修 · 「放弃」被无视 / 守卫重复追问**（2026-12-02）
  `resume_or_new` 的否定词表里没有「放弃」，答案被当成"没在回答"；
  同时 `draft_guard` 每轮都会重问，用户看到的是"说了放弃又问一遍"。
  修：补否定词（放弃/不要/不了/取消…）+ 已有同类 pending 就不再问。

- [x] **#3 · 主持人名单两套缓存**（2026-12-02）
  缓存统一收进 `HostService.get_all_hosts()`（类级、返回副本、`invalidate_cache()` 可失效）；
  `responder._load_hosts()` 只在注入名单时用 `self._hosts`，`consult._host_names()` 去掉模块级全局。
  顺带发现：`initialize_default_hosts()` 每次调用都查一次库（种子检查 + 补性别），
  所以改成**冷启动才做种子检查**，热路径零读库。
  测试：`tests/test_host_cache.py` 4 条（热路径 0 次读库、失效重读、副本防污染、两个调用方同一来源）。

- [x] **#1 · 检索"差多少分没过"**（2026-12-02）
  `search_with_meta()` 返回 `best_score`（阈值前的最高分）；诊断表加 `best_score` 列
  （带自动补列迁移）；`turn_stats.py` 输出 `missed_near_threshold`。
  实测：`有停车位吗` 0.536、`你们有WiFi吗` 0.469 —— 离 0.6 只差 0.064。

- [x] **P0 · 端到端冒烟**：`pytest -m smoke`，19 条（真模型 + 真库）
- [x] **P1 · 规则表化**：`RULES` 有序表 + 行为快照 + 覆盖率断言、属性词表、
  实体只吃原话、`source_pref` / `is_replay` 收尾
- [x] **启动指纹**：`config/fingerprint.py` + `GET /health`
- [x] **每轮诊断落库**：`turn_diagnostics` + `tools/turn_stats.py`
- [x] **含糊时间**："今天、明天都行" 不写进草稿，直接追问"今天还是明天"
- [x] **知识库补齐 6 款游戏介绍**：含写法规范 `docs/knowledge-gaps.md`
