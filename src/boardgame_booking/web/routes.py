"""
Web界面路由

处理前端页面渲染和聊天功能
"""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from boardgame_booking.api.auth import require_login
from boardgame_booking.api.chat_handler_graph import ChatRuntime, ProcessUserInput_stream
from boardgame_booking.config.paths import TEMPLATES_DIR
import logging

# 创建logger实例
logger = logging.getLogger(__name__)
# 模板配置
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

# Web路由器
router = APIRouter(tags=["Web界面"])


def _chat_runtime(request: Request) -> ChatRuntime:
    """从 app.state 取对话运行时（由 lifespan 创建）。

    取不到说明 lifespan 没跑（应用没正常启动），这时不该假装能服务。
    """
    runtime = getattr(request.app.state, "chat_runtime", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="对话服务尚未就绪")
    return runtime

class ChatRequest(BaseModel):
    message: str
    state: str | None = None
    # 一次对话一个 id（前端生成）。不传就是 "default" ——
    # 那是"同一用户只有一个窗口"的老行为，传了才能真正多开。
    conversation_id: str | None = None

@router.get("/", response_class=HTMLResponse, summary="主页")
async def read_root(request: Request):
    """渲染主页聊天界面"""
    return templates.TemplateResponse("index.html", {"request": request})

@router.get("/login", response_class=HTMLResponse, summary="登录页")
async def login_page(request: Request):
    return templates.TemplateResponse("login.html", {"request": request})

@router.get("/register", response_class=HTMLResponse, summary="注册页")
async def register_page(request: Request):
    return templates.TemplateResponse("register.html", {"request": request})

@router.post("/chat/stream", summary="流式聊天")
async def chat_stream_endpoint(chat: ChatRequest, request: Request):
    """处理流式聊天请求。未登录在进入 Agent 前拒绝。"""
    user = require_login(request)
    runtime = _chat_runtime(request)
    logger.info("UserQuery user_id=%s | %s", user["id"], chat.message)
    print(f"[UserQuery] user_id={user['id']} | {chat.message}", flush=True)

    async def token_generator():
        async for token in ProcessUserInput_stream(
            chat.message,
            user_id=str(user["id"]),
            runtime=runtime,
            conversation_id=chat.conversation_id or "default",
        ):
            yield token
    return StreamingResponse(token_generator(), media_type="text/plain")

@router.post("/chat/reset", summary="重置当前会话")
async def chat_reset_endpoint(request: Request, conversation_id: str | None = None):
    """清空当前会话：聊天记录、未完成草稿、待回答的问题。

    只删这一条 thread 的检查点；`user_preferences` 和已落单的预约不受影响。
    """
    user = require_login(request)
    runtime = _chat_runtime(request)
    ok = await runtime.reset_thread(str(user["id"]), conversation_id or "default")
    logger.info("会话已重置 user_id=%s conversation=%s ok=%s",
                user["id"], conversation_id or "default", ok)
    return {"reset": ok}


@router.post("/chat", summary="兼容性聊天接口")
async def chat_endpoint(chat: ChatRequest, request: Request):
    """兼容性聊天接口，建议使用/chat/stream"""
    user = require_login(request)
    runtime = _chat_runtime(request)
    logger.info("UserQuery user_id=%s | %s", user["id"], chat.message)
    print(f"[UserQuery] user_id={user['id']} | {chat.message}", flush=True)

    async def token_generator():
        async for token in ProcessUserInput_stream(
            chat.message,
            user_id=str(user["id"]),
            runtime=runtime,
            conversation_id=chat.conversation_id or "default",
        ):
            yield token
    return StreamingResponse(token_generator(), media_type="text/plain")

@router.get("/user_behavior", response_class=HTMLResponse, summary="用户行为分析页面")
async def user_behavior_page(request: Request):
    """用户行为分析页面"""
    return templates.TemplateResponse("user_behavior_analysis.html", {"request": request})

@router.get("/knowledge", response_class=HTMLResponse, summary="知识库管理页面")
async def knowledge_page(request: Request):
    """知识库管理页面"""
    # 通过API层获取知识库数据
    try:
        from boardgame_booking.api.knowledge import get_all_knowledge
        
        # 调用API层函数获取数据
        knowledge_data = await get_all_knowledge()
        documents = knowledge_data.get("documents", [])
        categories = knowledge_data.get("categories", [])
        
        return templates.TemplateResponse("knowledge_management.html", {
            "request": request,
            "documents": documents,
            "categories": categories
        })
    except Exception as e:
        return templates.TemplateResponse("knowledge_management.html", {
            "request": request,
            "documents": [],
            "categories": [],
            "error": str(e)
        })

@router.get("/host", response_class=HTMLResponse, summary="主持人状态页面")
async def host_page(request: Request):
    """主持人状态页面"""
    try:
        from boardgame_booking.api.host import get_all_hosts
        hosts = await get_all_hosts()
        return templates.TemplateResponse("host.html", {
            "request": request,
            "hosts": hosts
        })
    except Exception as e:
        return templates.TemplateResponse("host.html", {
            "request": request,
            "hosts": [],
            "error": str(e)
        })

@router.get("/host_schedule", response_class=HTMLResponse, summary="主持人排班页面")
async def host_schedule_page(request: Request, date: str | None = None):
    """主持人排班页面。date 为 YYYY-MM-DD，缺省为北京时间今天。"""
    from boardgame_booking.api.host import get_all_hosts_schedule, resolve_schedule_date
    from boardgame_booking.config.time_config import time_config

    today_iso = time_config.now().strftime("%Y-%m-%d")
    selected_date = today_iso
    if date:
        try:
            selected_date = resolve_schedule_date(date).strftime("%Y-%m-%d")
        except Exception:
            selected_date = today_iso
    selected_label = resolve_schedule_date(selected_date).strftime("%Y年%m月%d日")
    try:
        schedules_data = await get_all_hosts_schedule(selected_date)
        schedule = [
            {
                "id": item["host_id"],
                "name": item["host_name"],
                "busy_periods": item["busy_periods"],
            }
            for item in schedules_data
        ]
        return templates.TemplateResponse("host_schedule.html", {
            "request": request,
            "schedule": schedule,
            "current_date": selected_label,
            "selected_date": selected_date,
            "today_iso": today_iso,
        })
    except Exception as e:
        logger.error(f"加载主持人排班数据失败: {str(e)}")
        return templates.TemplateResponse("host_schedule.html", {
            "request": request,
            "schedule": [],
            "current_date": selected_label,
            "selected_date": selected_date,
            "today_iso": today_iso,
            "error": str(e)
        })

@router.get("/user_behavior_analysis", response_class=HTMLResponse, summary="用户行为分析页面")
async def user_behavior_analysis_page(request: Request):
    """用户行为分析页面"""
    return templates.TemplateResponse("user_behavior_analysis.html", {"request": request})
