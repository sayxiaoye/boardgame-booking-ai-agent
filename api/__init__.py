"""API 路由注册。

对话入口在 `web/routes.py`（走 `api/chat_handler_graph.py` → `agent_graph`）。
这里只留与对话无关的 REST 接口：认证、知识库、主持人、用户行为分析。
"""

from .auth import router as auth_router
from .knowledge import router as knowledge_router
from .host import router as host_router
from .user_behavior_analysis import router as user_behavior_analysis_router
from .user_behavior_analysis import router_underscore as user_behavior_analysis_underscore_router

api_routers = [
    auth_router,
    knowledge_router,
    host_router,
    user_behavior_analysis_router,
    user_behavior_analysis_underscore_router,
]
