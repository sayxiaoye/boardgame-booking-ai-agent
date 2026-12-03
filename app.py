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

from config.session_secret import require_session_secret
from config import fingerprint
from services.knowledge_service import KnowledgeService
from services.host_service import HostService
from services.game_catalog_service import GameCatalogService
from services.recommendation_service import RecommendationService
from typing import List, Optional
import logging
import asyncio
from contextlib import asynccontextmanager

# 导入路由
from api import api_routers
from api.core.exceptions import api_exception_handler, general_exception_handler, BusinessException
from web import router as web_router

# 配置日志
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Pydantic模型
from pydantic import BaseModel

class KnowledgeRequest(BaseModel):
    content: str
    category: str
    keywords: List[str] = []

class SearchRequest(BaseModel):
    query: str
    top_k: int = 5
    category: Optional[str] = None


async def initialize_system(application: FastAPI):
    """系统启动时自动初始化。

    需要跨"启动/关闭"共享的对象一律挂到 `application.state`，
    不要用模块级全局 —— 那样同一个进程里就没法并存两个 app 实例。
    """
    if os.getenv("SKIP_SYSTEM_INIT") == "1":
        logger.info("跳过系统初始化")
        return
    try:
        logger.info("🚀 正在初始化智能预约系统...")
        
        # 初始化知识库服务
        logger.info("📚 初始化知识库服务...")
        knowledge_service = KnowledgeService()
        await knowledge_service.initialize()
        
        logger.info("初始化游戏目录...")
        GameCatalogService().initialize_default_games()

        logger.info("初始化主持人数据...")
        HostService().initialize_default_hosts()
        
        # 初始化推荐服务
        logger.info("🎯 启动推荐调度服务...")
        application.state.recommendation_service = RecommendationService()
        if application.state.recommendation_service.start_scheduler():
            logger.info("✅ 推荐调度服务启动成功")
        else:
            logger.warning("⚠️ 推荐调度服务启动失败")

        # 预热对话运行时：把 checkpointer 连接先建好，别让第一个用户请求承担这笔开销
        logger.info("💬 预热对话运行时...")
        await application.state.chat_runtime.start()

        logger.info("✅ 系统初始化完成！")
        
    except Exception as e:
        logger.error(f"❌ 系统初始化失败: {e}")
        raise


async def shutdown_system(application: FastAPI):
    """系统关闭时的清理：停调度器、释放数据库连接。

    少了这一段，进程退出时 aiosqlite 的后台线程还在，uvicorn 就等不到"已关闭"，
    容器里只能靠超时强杀。
    """
    service = getattr(application.state, "recommendation_service", None)
    if service is not None:
        try:
            service.stop_scheduler()
        except Exception as e:
            logger.warning(f"停止推荐调度服务失败: {e}")
        application.state.recommendation_service = None

    runtime = getattr(application.state, "chat_runtime", None)
    if runtime is not None:
        try:
            await runtime.stop()
            logger.info("💬 对话运行时已释放")
        except Exception as e:
            logger.warning(f"释放对话运行时失败: {e}")


@asynccontextmanager
async def lifespan(application: FastAPI):
    """应用生命周期：yield 之前启动，之后清理。

    取代已废弃的 @app.on_event("startup" / "shutdown")：
    启动和关闭在同一个作用域里，拿到的句柄一定关得掉。
    """
    from api.chat_handler_graph import ChatRuntime

    # 先建运行时再初始化：初始化里会用到 chat_runtime.start()
    application.state.chat_runtime = ChatRuntime()
    application.state.recommendation_service = None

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
    session_secret = require_session_secret()

    app = FastAPI(
        title="智能预约AI代理",
        description="提供预约管理、智能咨询、用户行为分析等功能的API服务",
        version="1.0.0",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )

    app.add_middleware(
        SessionMiddleware,
        secret_key=session_secret,
        same_site="lax",
        https_only=False,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],  # 生产环境中应该设置具体的域名
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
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
    app.mount("/static", StaticFiles(directory="web/static"), name="static")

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

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8001)
