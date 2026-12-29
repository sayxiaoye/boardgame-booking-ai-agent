"""graph 的状态契约（生产版）。

三层分法，判据只有一句：
    **下一句用户输入要读到的信息，必须在 session 层；否则它已经丢了。**

为什么**不用** `Annotated[..., reducer]`（曾经打算加，读完代码后否掉）：

1. **turn 层每个回合要清空**（`entry.RESET` 一次重置 turn 层字段）。
   加了 `operator.add` 之后，返回 `[]` 等于"没变化"，清不掉 —— 见 `text.push()` 的注释。
2. **`pending` 要能删、能按来源删**：`resolve()` 移除一条、`upsert(drop_sources=...)` 一次
   丢掉同类问题。merge reducer 表达不了删除，只能再发明 `None 表示删除` 这种哨兵 ——
   **比现在显式的 `{**old, ...}` 更隐晦**。
3. **这张图没有并行**：没有 `Send`，没有同一 superstep 里的双写。
   reducer 防的"后写覆盖前写"在这里不会发生。

**什么时候该回来看**：引入 `Send` 扇出、或某个字段真的被两个并行节点同时写时。
那时才值得为**那一个字段**加 reducer + 删除哨兵，而不是给全部字段加。
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional, TypedDict

Intent = Literal[
    "slot",
    "cancel",
    "agree_host",
    "reject_host",
    "agree_summary",
    "reject_summary",
    "question",
    "status",
    "chitchat",
    "unclear",
]

PendingSource = Literal["router", "booking", "consult"]

# 本轮为什么到此为止。None = 继续往下走。
# 五个"结束"旗标（cancelled / asked_stop / resume_answered / answer_applied / guard_stop）
# 说的是同一件事，却用了五个字段、三个不同的路由去读 —— 排查时看不出是哪一条让它停的。
StopReason = Literal[
    "cancelled",           # 用户明确取消
    "clarify_asked",       # 入口已经问出澄清（"今天还是明天？"）
    "resume_answered",     # 回答完"接着约 / 重新开一单"
    "pending_answered",    # 回答完一条悬挂问题
    "draft_guard_asked",   # 草稿守卫问过话（续用/作废）
    "clarify_fallback",    # 咨询澄清达到上限或用户回答不知道/随便，终止任务
]
Expected = Literal["slot_value", "yes_no", "choice", "free_text", "resume_or_new"]


class PendingQuestion(TypedDict, total=False):
    """一条"已经问出去、正在等答案"的问题。"""

    id: str
    source: PendingSource          # 答案回来以后直接回哪个节点
    fragment_id: str
    original_question: str         # 补全后的原问题，业务节点靠它"想起来刚才在干嘛"
    known: Dict[str, Any]          # 问的时候已经确定的事实
    missing: List[str]             # 还缺什么
    expected: Expected             # 这句该按什么解析
    asked_turn: int                # **过期主判据**：岔开几轮（yes_no 2 轮，其余 6 轮）
    asked_at: str                  # 问出的时刻（北京时间 ISO），只做 24 小时保险丝
    text: str                      # 已发出的追问文案
    source_detail: Optional[str]   # 咨询细分：db / kb / both
    clarify_round: int             # 连续澄清轮次（最多 2；旧 pending 缺省为 0）


class Booking(TypedDict, total=False):
    """预约草稿的流程标记（槽值本身在 State.draft）。"""

    recommended_host: Optional[Dict[str, Any]]
    original_host: Optional[Dict[str, Any]]
    awaiting_confirmation: bool           # 等用户确认"换主持人"
    awaiting_summary_confirmation: bool   # 等用户确认整张预约摘要
    has_show_summary: bool
    recommendation_declined: bool
    recommendation_kind: Optional[Literal["preference", "named_unavailable"]]  # 主持人建议来源
    rejected_preference_host_id: Optional[int]  # 用户拒绝过的偏好主持人（换条件才清）


class State(TypedDict, total=False):
    # ---------------- 会话层：跨回合 ----------------
    user_key: str          # 用户键（users.id 的字符串形式）—— 不是会话 id
    conversation_id: str   # 服务端创建的活跃会话 id（每用户一条）
    user_id: str
    pending: Dict[str, PendingQuestion]
    draft: Dict[str, Any]        # 预约槽位 + game_id + duration_defaulted + duration_pref_pending
    booking: Booking
    last_saved: Dict[str, Any]   # 最近一次成功落单，供"查进度"用
    saved_now: bool              # 本轮是否真的成功落单（只给 weather_reminder / 诊断判断，避免复用旧 last_saved）
    turn_no: int
    last_seen_at: str            # 用户最近一次说话的时刻（北京时间 ISO），用于统计会话间隔
    history: List[Dict[str, str]]  # 最近几轮 (user, reply)，只做指代消解的辅助线索

    # ---------------- turn 层：每回合重建 ----------------
    user_input: str
    prefs: Dict[str, str]          # 本轮召回的用户偏好快照（只进追问建议，不改槽位）
    fragments: List[str]
    items: List[Dict[str, Any]]
    cursor: int
    replies: List[str]   # 本轮要发的每一段（按顺序；前端按段渲染，天气那段会另起气泡）
    reply_text: str      # 收尾时拼好的整段，给诊断 / history / 非流式接口
    thoughts: List[str]          # [THOUGHT] 行，前端会淡色显示
    ask: str
    touched_booking: bool
    stop_reason: Optional[StopReason]  # 有值 = 本轮到此为止，值是"为什么"
    pending_answer: str              # 词表没认出答案：这一轮请 NLU 顺手判"是不是在回答它"
    recheck_text: str
    recheck_hint: str                # 澄清时把"原问题"作为上下文交给 NLU，而不是拼进句子
    restore_pending: Dict[str, Any]  # 解析失败的答案：先摘下来，NLU 判为闲聊/听不清时再挂回去
    agreed_summary: bool
    changed_slots: bool
    clarify_open: bool               # 本回合已经问过澄清，commit 不要再追问一遍
    diag: Dict[str, Any]            # 本轮的诊断（走了哪条路、检索最高分），end_turn 落库
