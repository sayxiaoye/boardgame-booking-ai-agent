"""
Web界面路由

处理前端页面渲染和聊天功能
"""
from __future__ import annotations

import asyncio
import logging
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from boardgame_booking.api.auth import require_admin, require_login
from boardgame_booking.api.chat_handler_graph import ChatRuntime, ProcessUserInput_stream
from boardgame_booking.config.paths import TEMPLATES_DIR
from boardgame_booking.graph import conv_thread_id
from boardgame_booking.services import provider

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
    conversation_id: str | None = None


_CONVERSATION_ID_RE = re.compile(r"^[0-9a-f]{32}$")


def _conversation_service():
    return provider.conversation()


def _require_conversation_id(value: str | None) -> str:
    """聊天/清空缺参 400；格式非法按不存在处理返回 404。"""
    if value is None or not str(value).strip():
        raise HTTPException(status_code=400, detail="缺少 conversation_id")
    conversation_id = str(value).strip()
    if not _CONVERSATION_ID_RE.fullmatch(conversation_id):
        raise HTTPException(status_code=404, detail="会话不存在或已失效")
    return conversation_id


def _require_owned_conversation(user_id: str, value: str | None) -> str:
    conversation_id = _require_conversation_id(value)
    if _conversation_service().get_owned(user_id, conversation_id) is None:
        raise HTTPException(status_code=404, detail="会话不存在或已失效")
    return conversation_id


async def _acquire_thread_lock(runtime, user_id: str, conversation_id: str):
    """获取该会话的 thread 锁（测试替身没有 thread_lock 时退回 None）。

    锁覆盖范围由路由层控制：目录校验 → 流式 → 落库 / 清空业务行 → 删 checkpoint。
    这样 reset 与进行中的流式请求互斥，且拿到锁后会重新校验目录，避免旧 id 复活。
    """
    if not hasattr(runtime, "thread_lock"):
        return None
    lock = runtime.thread_lock(conv_thread_id(str(user_id), conversation_id))
    await lock.acquire()
    return lock


def _release_lock(lock) -> None:
    if lock is not None:
        lock.release()


async def _chat_stream_response(chat: ChatRequest, request: Request) -> StreamingResponse:
    """`/chat/stream` 与 `/chat` 共用：加锁 → 校验目录 → 流式 → 完整/兜底轮次落库。"""
    user = require_login(request)
    runtime = _chat_runtime(request)
    user_id = str(user["id"])
    requested_id = _require_conversation_id(chat.conversation_id)
    lock = await _acquire_thread_lock(runtime, user_id, requested_id)
    try:
        conversation_id = _require_owned_conversation(user_id, requested_id)
        service = _conversation_service()
        if not service.touch(user_id, conversation_id):
            raise HTTPException(status_code=404, detail="会话不存在或已失效")

        logger.info("UserQuery user_id=%s | %s", user["id"], chat.message)
        print(f"[UserQuery] user_id={user['id']} | {chat.message}", flush=True)

        async def token_generator():
            collected: list[str] = []
            outcome = {"kind": "cancelled"}

            def on_outcome(kind: str) -> None:
                outcome["kind"] = kind

            try:
                async for token in ProcessUserInput_stream(
                    chat.message,
                    user_id=user_id,
                    runtime=runtime,
                    conversation_id=conversation_id,
                    on_outcome=on_outcome,
                ):
                    collected.append(token)
                    yield token
            except asyncio.CancelledError:
                raise
            else:
                if outcome["kind"] in ("complete", "fallback") and collected:
                    try:
                        saved = service.append_turn(
                            user_id,
                            conversation_id,
                            chat.message,
                            "".join(collected),
                        )
                        if not saved:
                            logger.warning(
                                "会话目录在流式期间消失，未写入本轮消息 user_id=%s conversation=%s",
                                user_id, conversation_id,
                            )
                    except Exception as exc:
                        logger.warning(
                            "写入会话消息失败 user_id=%s conversation=%s：%s",
                            user_id, conversation_id, exc,
                        )
            finally:
                _release_lock(lock)

        return StreamingResponse(token_generator(), media_type="text/plain")
    except Exception:
        _release_lock(lock)
        raise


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


@router.post("/api/chat/conversations", summary="创建或获取当前活跃会话")
async def create_conversation_endpoint(request: Request):
    user = require_login(request)
    row = _conversation_service().create_or_get_active(str(user["id"]))
    return {"conversation_id": row["conversation_id"]}


@router.get("/api/chat/conversations/latest", summary="获取当前活跃会话与历史消息")
async def latest_conversation_endpoint(request: Request):
    user = require_login(request)
    data = _conversation_service().latest(str(user["id"]))
    if data is None:
        return {"conversation_id": None, "messages": []}
    return data


@router.get("/api/chat/conversations/{conversation_id}/messages", summary="获取会话消息")
async def conversation_messages_endpoint(conversation_id: str, request: Request):
    user = require_login(request)
    cid = _require_conversation_id(conversation_id)
    messages = _conversation_service().messages(str(user["id"]), cid)
    if messages is None:
        raise HTTPException(status_code=404, detail="会话不存在或已失效")
    return {"conversation_id": cid, "messages": messages}


@router.post("/chat/stream", summary="流式聊天")
async def chat_stream_endpoint(chat: ChatRequest, request: Request):
    """处理流式聊天请求。未登录在进入 Agent 前拒绝；目录校验与落库在 helper。"""
    return await _chat_stream_response(chat, request)


@router.post("/chat/reset", summary="重置当前会话")
async def chat_reset_endpoint(request: Request, conversation_id: str | None = None):
    """清空当前会话：先删业务库消息/目录，再删 checkpointer thread。

    只删这一条 thread 的检查点；`user_preferences` 和已落单的预约不受影响。
    与流式请求共用同一把 thread 锁：锁内重新校验目录，避免清空/回复交叉。
    """
    user = require_login(request)
    runtime = _chat_runtime(request)
    user_id = str(user["id"])
    requested_id = _require_conversation_id(conversation_id)
    lock = await _acquire_thread_lock(runtime, user_id, requested_id)
    try:
        cid = _require_owned_conversation(user_id, requested_id)
        service = _conversation_service()
        if not service.delete_conversation(user_id, cid):
            raise HTTPException(status_code=404, detail="会话不存在或已失效")
        try:
            ok = await runtime.reset_thread(user_id, cid)
            if not ok:
                logger.warning(
                    "删除 checkpointer thread 返回 False user_id=%s conversation=%s",
                    user_id, cid,
                )
        except Exception as exc:
            logger.warning(
                "删除 checkpointer thread 失败 user_id=%s conversation=%s：%s",
                user_id, cid, exc,
            )
        logger.info("会话已重置 user_id=%s conversation=%s", user_id, cid)
        return {"reset": True}
    finally:
        _release_lock(lock)


@router.post("/chat", summary="兼容性聊天接口")
async def chat_endpoint(chat: ChatRequest, request: Request):
    """兼容性聊天接口，建议使用 /chat/stream；校验/落库与流式入口共用。"""
    return await _chat_stream_response(chat, request)

@router.get("/user_behavior", response_class=HTMLResponse, summary="用户行为分析页面")
async def user_behavior_page(request: Request):
    """用户行为分析页面（仅管理员）"""
    require_admin(request)
    return templates.TemplateResponse("user_behavior_analysis.html", {"request": request})

@router.get("/knowledge", response_class=HTMLResponse, summary="知识库管理页面")
async def knowledge_page(request: Request):
    """知识库管理页面（仅管理员）"""
    require_admin(request)
    # 通过API层获取知识库数据
    try:
        from boardgame_booking.api.knowledge import get_all_knowledge
        
        # 调用API层函数获取数据（传 request 复用 app.state 里的知识库服务）
        knowledge_data = await get_all_knowledge(request)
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
    """主持人状态页面（仅管理员）"""
    require_admin(request)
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
    """主持人排班页面（仅管理员）。date 为 YYYY-MM-DD，缺省为北京时间今天。"""
    require_admin(request)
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
    """用户行为分析页面（仅管理员）"""
    require_admin(request)
    return templates.TemplateResponse("user_behavior_analysis.html", {"request": request})
