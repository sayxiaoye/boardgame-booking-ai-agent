"""用户行为分析接口：只返回当前登录用户的数据。

**这里为什么直接 import `domain`**（全仓唯一一处 API → 领域）：

    对话入口走 `web/routes.py` → `api/chat_handler_graph.py` → `graph`：
    API → 编排 → 领域，一层层往下。
    但"看我的偏好 / 发回访提醒"不是对话，没有多轮状态要编排 ——
    **跳过编排层直接调领域**是"跳层"，不是"反向"，方向仍然朝下。

**为什么不能收进 `services/`**（#32 讨论过的方案，否掉了）：

    `services/` 在领域层**下面**。把 `UserBehaviorFacade` 的调用挪进服务层，
    就变成 `services → domain` —— 那是真正的反向依赖，比现在这个跳层更糟。
    `tests/test_architecture.py::test_services_never_import_agents` 钉住这条。

什么时候该改：哪天这几个接口也要多轮/追问，它们就该和聊天一样走 `graph`，
由编排层调度 —— 那时这个"跳层"自然消失。
"""

from fastapi import APIRouter, Request
from typing import Optional
from pydantic import BaseModel

from boardgame_booking.api.auth import require_login

router = APIRouter(prefix="/api/user-behavior", tags=["用户行为分析"])


class UserAnalysisResponse(BaseModel):
    """用户分析响应"""
    favorite_host_id: Optional[int] = None
    favorite_host_name: Optional[str] = None
    favorite_service: Optional[str] = None
    favorite_duration: Optional[int] = None
    total_bookings: int = 0
    days_since_last_booking: Optional[int] = None
    should_send_reminder: bool = False


def _facade():
    """门面只在这里构造一次，几个接口共用。"""
    from boardgame_booking.domain.user_behavior.facade import UserBehaviorFacade

    return UserBehaviorFacade()


def _host_name(host_id) -> Optional[str]:
    """主持人名字走服务层（`api → services → db`）—— 别在这一层直接摸 db。"""
    from boardgame_booking.services.host_service import HostService

    host = HostService().get_host_by_id(int(host_id))
    return host.get("name") if host else None


async def get_user_analysis(user_id: str) -> UserAnalysisResponse:
    """获取指定用户的行为分析数据。"""
    try:
        analysis = _facade().get_user_analysis(user_id)

        if not analysis:
            return UserAnalysisResponse()

        host_id = analysis.get("favorite_host_id")
        return UserAnalysisResponse(
            favorite_host_id=host_id,
            favorite_host_name=_host_name(host_id) if host_id else None,
            favorite_service=analysis.get("favorite_service"),
            favorite_duration=analysis.get("favorite_duration"),
            total_bookings=analysis.get("total_bookings", 0),
            days_since_last_booking=analysis.get("days_since_last_booking"),
            should_send_reminder=analysis.get("should_send_reminder", False),
        )
    except Exception as e:
        import logging
        logging.error(f"获取用户分析数据失败: {e}")
        return UserAnalysisResponse()


def _failure_message(display_name: str) -> str:
    name = (display_name or "").strip() or "您"
    return f"尊敬的{name}，您好！系统暂时无法查询主持人时间，请稍后再试或直接联系我们预约。"


@router.get("/analysis", response_model=UserAnalysisResponse)
async def get_current_user_analysis(request: Request):
    user = require_login(request)
    return await get_user_analysis(str(user["id"]))


@router.get("/dashboard_data", response_model=UserAnalysisResponse)
async def get_dashboard_data(request: Request):
    user = require_login(request)
    return await get_user_analysis(str(user["id"]))


class ReminderRequest(BaseModel):
    """旧客户端可能仍提交 user_id，服务端忽略该字段。"""
    user_id: Optional[str] = None


class ReminderResponse(BaseModel):
    message: str
    host_available_times: Optional[list] = None


@router.post("/send-reminder", response_model=ReminderResponse, summary="发送回访提醒")
async def send_reminder(request: Request, body: Optional[ReminderRequest] = None):
    user = require_login(request)
    try:
        result = await _facade().get_reminder_with_schedule(
            str(user["id"]), display_name=user["display_name"]
        )
        return ReminderResponse(
            message=result["message"],
            host_available_times=result["host_available_times"],
        )
    except Exception as e:
        import logging
        logging.error(f"生成回访提醒失败: {e}")
        return ReminderResponse(message=_failure_message(user["display_name"]), host_available_times=[])
