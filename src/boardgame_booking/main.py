"""
FastAPI应用程序

主应用程序入口，配置中间件、路由和异常处理
自动初始化知识库、游戏目录和主持人数据
"""
import os

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware

from boardgame_booking.config.session_secret import require_session_secret
from boardgame_booking.config import fingerprint, paths, reason_act_consult, security
from boardgame_booking.web.rate_limit import RateLimitMiddleware, RateLimiter
import logging
from contextlib import asynccontextmanager

# 导入路由
from boardgame_booking.api import api_routers
from boardgame_booking.api.core.exceptions import api_exception_handler, general_exception_handler, BusinessException
from boardgame_booking.web import router as web_router

# 配置日志
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

async def initialize_system(application: FastAPI):
    """系统启动时自动初始化。

    需要跨"启动/关闭"共享的对象一律挂到 `application.state`，
    不要用模块级全局 —— 那样同一个进程里就没法并存两个 app 实例。
    """
    if os.getenv("SKIP_SYSTEM_INIT") == "1":
        logger.info("跳过系统初始化")
        return
    try:
        # 数据目录可能还不存在（新机器 clone 下来没有 data/）—— SQLite 不会自己建。
        paths.ensure_data_dir()

        logger.info("🚀 正在初始化智能预约系统...")
        
        from boardgame_booking.services import provider

        # **先写种子再初始化索引**：反过来的话，空库会先报一次"知识表为空"的假警报。
        # 种子只在空表时写，所以已有数据库这一步是空转（要不要打日志由 seed_all 自己决定）。
        from boardgame_booking.bootstrap.seed import seed_all

        await seed_all()

        # 初始化知识库服务：**挂到 state 上**，管理页和以后的其他消费者共用这一份。
        logger.info("📚 初始化知识库服务...")
        application.state.knowledge_service = provider.knowledge()
        await application.state.knowledge_service.initialize()
        
        
        # 预热对话运行时：把 checkpointer 连接先建好，别让第一个用户请求承担这笔开销
        logger.info("💬 预热对话运行时...")
        await application.state.chat_runtime.start()

        logger.info("✅ 系统初始化完成！")
        
    except Exception as e:
        logger.error(f"❌ 系统初始化失败: {e}")
        raise


async def shutdown_system(application: FastAPI):
    """系统关闭时的清理：释放数据库连接。

    少了这一段，进程退出时 aiosqlite 的后台线程还在，uvicorn 就等不到"已关闭"，
    容器里只能靠超时强杀。
    """
    application.state.knowledge_service = None

    runtime = getattr(application.state, "chat_runtime", None)
    if runtime is not None:
        try:
            await runtime.stop()
            logger.info("💬 对话运行时已释放")
        except Exception as e:
            logger.warning(f"释放对话运行时失败: {e}")

    # 进程级共享的数据库 router：整个进程只有这一个，退出时统一释放
    from boardgame_booking.db.db_router import close_shared

    close_shared()
    logger.info("🗄️ 数据库连接已释放")


@asynccontextmanager
async def lifespan(application: FastAPI):
    """应用生命周期：yield 之前启动，之后清理。

    取代已废弃的 @app.on_event("startup" / "shutdown")：
    启动和关闭在同一个作用域里，拿到的句柄一定关得掉。
    """
    from boardgame_booking.api.chat_handler_graph import ChatRuntime

    # 先建运行时再初始化：初始化里会用到 chat_runtime.start()
    application.state.chat_runtime = ChatRuntime()

    await initialize_system(application)

    # 启动指纹：跑的哪份代码、几篇知识、哪个端口，一行看明白。
    # 本次会话踩过两次「进程里不是你以为的代码」：路由 404、知识库索引是旧的。
    info = fingerprint.describe()
    application.state.fingerprint = info
    logger.info(fingerprint.startup_line(info))
    if info.get("reload"):
        logger.warning(
            "带 --reload 启动：Windows 上 worker 重启窗口里会出现「端口在听但不响应」，"
            "手动测试建议去掉它"
        )

    try:
        yield
    finally:
        await shutdown_system(application)


def create_app() -> FastAPI:
    """创建FastAPI应用实例"""
    load_dotenv()
    if reason_act_consult.enabled():
        reason_act_consult.load_budgets()
    session_secret = require_session_secret()

    docs_on = security.docs_enabled()
    cors_origins = security.cors_origins()
    app = FastAPI(
        title="智能预约AI代理",
        description="提供预约管理、智能咨询、用户行为分析等功能的API服务",
        version="1.0.0",
        docs_url="/docs" if docs_on else None,
        redoc_url="/redoc" if docs_on else None,
        openapi_url="/openapi.json" if docs_on else None,
        lifespan=lifespan,
    )

    app.add_middleware(
        SessionMiddleware,
        secret_key=session_secret,
        same_site="lax",
        https_only=security.session_cookie_secure(),
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    rate_limiter = RateLimiter(security.rate_limit_rules())
    app.state.rate_limiter = rate_limiter
    app.add_middleware(RateLimitMiddleware, limiter=rate_limiter)
    logger.info(
        "安全配置：docs=%s cors=%s secure_cookie=%s registration=%s admin_whitelist=%d",
        "on" if docs_on else "off",
        cors_origins,
        security.session_cookie_secure(),
        security.registration_allowed(),
        len(security.admin_usernames()),
    )

    # 注册异常处理器
    app.add_exception_handler(BusinessException, api_exception_handler)
    app.add_exception_handler(Exception, general_exception_handler)

    # 注册API路由
    for router in api_routers:
        app.include_router(router)

    # 注册Web界面路由
    app.include_router(web_router)

    # 静态文件
    app.mount("/static", StaticFiles(directory=str(paths.STATIC_DIR)), name="static")

    # 启动/关闭统一交给 lifespan（见上方 @asynccontextmanager），
    # 不再使用已废弃的 @app.on_event("startup")
    @app.get("/health")
    async def health(request: Request):
        """当前进程的指纹。

        改完代码没重启时，这里会显示旧的 `dirty` 快照 —— 比翻文件时间戳快得多。
        生产用 `EXPOSE_FINGERPRINT=0` 关掉：`/health` 是公开面，不该告诉外面跑的是哪一版。
        """
        if not fingerprint.exposed():
            return {"ok": True}
        info = getattr(request.app.state, "fingerprint", None) or fingerprint.describe()
        return {"ok": True, **info}

    return app

# 创建应用实例
app = create_app()

