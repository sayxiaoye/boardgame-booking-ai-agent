"""Agent 层的领域组件。

对话编排已经整体迁到 `agent_graph/`（LangGraph），这里只保留：
  · 被图调用的领域实现（预约 / 咨询 / 事实问答的子模块）
  · 独立的用户行为分析 agent

旧的 `AppointmentAgent` / `ConsultantAgent` / `TaskClassificationAgent`
三个"主控制器"已删除 —— 它们的职责现在由 `agent_graph` 的节点承担。
"""

from .user_behavior_agent import UserBehaviorAgent

__all__ = ["UserBehaviorAgent"]
