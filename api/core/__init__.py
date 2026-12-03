"""API 核心组件。

只导出异常与处理器。原来的 `response_models.py`（6 个 Pydantic 模型）已在迁移清理中删除 ——
没有任何路由用过它们，`__all__` 里那串名字也一直是悬空的（`from api.core import *` 会炸，
只是没人这么用）。
"""

from .exceptions import *

__all__ = [
    "BusinessException",
    "api_exception_handler",
    "general_exception_handler",
]
