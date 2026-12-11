"""领域组件。

对话编排在 `graph/`（LangGraph）。这里只保留：
  · 被图调用的领域实现（预约 / 咨询 / 事实问答）
  · 用户行为门面（`user_behavior/facade.py`，偏后台）
"""

# 这里**不做重导出**：需要门面的人直接 `from domain.user_behavior.facade import
# UserBehaviorFacade`，一处 import 比两处更容易追踪（也没有任何调用点需要包根）。

