"""Agent 层的领域组件。

对话编排已经整体迁到 `graph/`（LangGraph），这里只保留：
  · 被图调用的领域实现（预约 / 咨询 / 事实问答的子模块）
  · 用户行为的门面（`user_behavior/facade.py`，偏后台，不在主图热路径）

旧的 `AppointmentAgent` / `ConsultantAgent` / `TaskClassificationAgent`
三个"主控制器"已删除 —— 它们的职责现在由 `graph` 的节点承担。
"""

# 这里**不做重导出**：需要门面的人直接 `from domain.user_behavior.facade import
# UserBehaviorFacade`，一处 import 比两处更容易追踪（也没有任何调用点需要包根）。

