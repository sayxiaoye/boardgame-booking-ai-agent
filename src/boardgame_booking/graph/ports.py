"""所有外部依赖的端口 + 一个把现有类接进来的工厂。

领域能力（事实问答、预约规则、知识库、天气等）只通过这里注入图节点。
以后想换模型、换库、换检索，只改这里。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

from boardgame_booking.domain.booking.preference_hints import PREFERENCE_MIN_CONFIDENCE
from boardgame_booking.domain.common.llm_errors import record_llm_error

logger = logging.getLogger(__name__)


@dataclass
class Deps:
    llm: Any
    factual: Optional[Any] = None        # FactualResponder：档期/档案（读库）；reply() 返回 Answer(text, ask)
    consultant: Optional[Any] = None     # ConsultationProcessor：知识库 RAG
    catalog: Optional[Any] = None        # GameCatalogService
    host_finder: Optional[Any] = None    # HostFinder
    database: Optional[Any] = None       # BookingDatabase（落单）
    message_builder: Optional[Any] = None
    processor: Optional[Any] = None      # BookingProcessor：槽位校验规则
    weather: Optional[Any] = None        # WeatherMcpClient（或带 fetch 的替身）
    time_parser: Optional[Any] = None    # "周六下午3点" → "2026-11-28 15:00"
    preferences: Optional[Any] = None    # 每轮调用：() -> {type: value} 偏好快照；None = 无偏好



def build_live_deps(
    user_id: Any,
    llm: Any = None,
    db_path: Optional[str] = None,
    knowledge: bool = True,
    weather: Optional[Any] = None,
) -> Deps:
    """用仓库里现有的类组装真实依赖。**不需要重写任何领域逻辑。**

    `weather` 建议由 ChatRuntime 注入同一份进程级客户端；未传时懒建一个，
    首次 `fetch` 再拉起 MCP 子进程（单测/脚本路径）。
    """
    from boardgame_booking.config.model_provider import create_chat_model

    from boardgame_booking.domain.booking.booking_database import BookingDatabase
    from boardgame_booking.domain.booking.booking_processor import BookingProcessor
    from boardgame_booking.domain.booking.host_finder import HostFinder
    from boardgame_booking.domain.booking.message_builder import MessageBuilder
    from boardgame_booking.adapters.mcp.weather_client import WeatherMcpClient
    from boardgame_booking.domain.factual.responder import FactualResponder
    from boardgame_booking.services.game_catalog_service import GameCatalogService

    llm = llm or create_chat_model(temperature=0)
    message_builder = MessageBuilder()
    host_finder = HostFinder()
    catalog = GameCatalogService()
    database = BookingDatabase(user_id=None if user_id is None else str(user_id), db_path=db_path)
    weather_tool = weather if weather is not None else WeatherMcpClient()

    def _load_preferences() -> dict:
        """每轮读一次用户偏好（confidence 最高且 ≥ 初定阈值）；失败/无用户 → {}。"""
        if user_id is None:
            return {}
        try:
            from boardgame_booking.services import provider
            rows = provider.user_behavior().get_user_preferences(str(user_id)) or []
        except Exception as exc:
            logger.debug("读取用户偏好失败，按无偏好处理：%s", exc)
            return {}
        prefs: dict = {}
        for row in rows:
            ptype = row.get("preference_type")
            value = row.get("preference_value")
            if not ptype or value is None:
                continue
            try:
                confidence = int(row.get("confidence_score") or 0)
            except (TypeError, ValueError):
                confidence = 0
            if confidence < PREFERENCE_MIN_CONFIDENCE:
                continue
            prefs.setdefault(str(ptype), str(value))
        return prefs

    processor = BookingProcessor(catalog=catalog)

    consultant = None
    if knowledge:
        from boardgame_booking.domain.consultant.consultation_classifier import ConsultationClassifier
        from boardgame_booking.domain.consultant.consultation_processor import ConsultationProcessor
        from boardgame_booking.domain.consultant.knowledge_retriever import KnowledgeRetriever
        from boardgame_booking.domain.consultant.response_generator import ResponseGenerator

        consultant = ConsultationProcessor(
            KnowledgeRetriever(llm),
            ConsultationClassifier(llm),
            ResponseGenerator(llm),
            user_id=None if user_id is None else str(user_id),
            db_path=db_path,
        )

    def _time_parser(text: str):
        """复用 factual 层已有的时间解析（内部只有一次 LLM 调用）。"""
        from boardgame_booking.domain.factual.moment import parse_moment
        from boardgame_booking.config.time_config import time_config

        try:
            dt = parse_moment(text, llm)
        except Exception as exc:
            record_llm_error(exc)
            return None
        return time_config.format_datetime(dt) if dt else None

    def _parse_time(text: str, now=None):
        """给 `FactualResponder` 的解析口 —— 返回 **datetime**。

        Deps.time_parser 返回的是格式化字符串（图里写槽位用），两者契约不同，
        不能直接复用同一个函数。
        """
        from boardgame_booking.domain.factual.moment import parse_moment

        try:
            return parse_moment(text, llm, now)
        except Exception as exc:
            record_llm_error(exc)
            return None

    return Deps(
        llm=llm,
        factual=FactualResponder(parse_time=_parse_time),
        consultant=consultant,
        catalog=catalog,
        host_finder=host_finder,
        database=database,
        message_builder=message_builder,
        processor=processor,
        weather=weather_tool,
        time_parser=_time_parser,
        preferences=_load_preferences,
    )
