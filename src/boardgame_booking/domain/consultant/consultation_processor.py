"""
咨询流程处理器

负责协调整个咨询流程
"""

import logging
from typing import Dict, Any

from .knowledge_retriever import KnowledgeRetriever
from .consultation_classifier import ConsultationClassifier
from .response_generator import ResponseGenerator

# 检索一条都没过阈值时的回答。宁可说没有，也不让模型就着空上下文编。
EMPTY_ANSWER = "抱歉，这个问题店里暂时没有相关资料，建议直接致电门店确认。"

# 检索**坏了**（不是没查到）时的回答。两者必须分开：
# 前者叫用户换个问法，后者叫用户稍后再试 —— 以前一律回"没有相关资料"，
# 等于把系统故障说成了"店里没这个信息"。
UNAVAILABLE_ANSWER = "抱歉，知识库暂时不可用，请稍后再试，或直接致电门店。"

logger = logging.getLogger(__name__)


class ConsultationProcessor:
    """咨询流程处理器"""
    
    def __init__(self, knowledge_retriever: KnowledgeRetriever, 
                 consultation_classifier: ConsultationClassifier,
                 response_generator: ResponseGenerator,
                 user_id: str = None,
                 db_path: str = None):
        self.knowledge_retriever = knowledge_retriever
        self.consultation_classifier = consultation_classifier
        self.response_generator = response_generator
        self.user_id = None if user_id is None else str(user_id)
        # 记行为要落到**同一份库**：不传就用进程默认库。
        # 评估/测试传了自己的工作库，这里不跟着传就会把脏数据写进开发库。
        self.db_path = db_path
        # 最近一次检索的元信息，给上层做观测用（不参与回答逻辑）
        self.last_meta: Dict[str, Any] = {}
    
    async def process_consultation(self, user_input: str, conversation_id: str = "default") -> str:
        """处理标准咨询。

        每一次真实发生的咨询都要记一条行为（`action_type="consultation"`）——
        以前只在 `process_consultation_stream` 里记，而那个方法**全仓没有调用方**，
        所以 2026-11-26 之后 `user_behaviors` 就再没出现过 consultation 记录。
        """
        # 每轮先清空：没走知识库时，上层读到的必须是 None 而不是上一轮的分数
        self.last_meta = {}
        # 1. 检索知识（故障 ≠ 没查到）
        from boardgame_booking.services.knowledge_service import KnowledgeUnavailable

        try:
            knowledge_docs, search_meta = await self.knowledge_retriever.search_knowledge_with_meta(
                user_input, top_k=3
            )
        except KnowledgeUnavailable as exc:
            logger.warning("知识库不可用：%s", exc)
            self.last_meta = {"error": str(exc)}
            await self._record_consultation_behavior(user_input, [], conversation_id)
            return UNAVAILABLE_ANSWER
        self.last_meta = {
            "kb_docs": len(knowledge_docs),
            "top_score": max((d.get("score") or 0) for d in knowledge_docs) if knowledge_docs else None,
            # 被阈值挡掉之前的最高分 —— 没命中时它就是"差多少分"
            "best_score": search_meta.get("best_score"),
            "cut": search_meta.get("cut"),
        }

        # 2. 一条都没过阈值就别调模型 —— 没有依据的回答只会是编的
        if not knowledge_docs:
            await self._record_consultation_behavior(user_input, [], conversation_id)
            return EMPTY_ANSWER

        # 3. 生成响应
        response = await self.response_generator.generate_response(user_input, knowledge_docs)

        await self._record_consultation_behavior(user_input, knowledge_docs, conversation_id)
        return response
    
    async def record_consultation(self, user_input: str, knowledge_docs: list, conversation_id: str = "default"):
        """供不经过 process_consultation 的路径（如只读 ReAct 检索工具）补记行为。"""
        await self._record_consultation_behavior(user_input, knowledge_docs, conversation_id)

    async def _record_consultation_behavior(self, user_input: str, knowledge_docs: list, conversation_id: str):
        """记录咨询行为"""
        if not self.user_id:
            return
        try:
            # 记行为不需要 LLM —— 直接走 provider 的服务实例（facade 会在构造时建一个模型）
            from boardgame_booking.services import provider

            behavior = provider.user_behavior(self.db_path) if self.db_path else provider.user_behavior()
            
            action_data = {
                'question': user_input,
                'knowledge_docs_used': len(knowledge_docs),
                'categories': list(set(doc.get('category', 'unknown') for doc in knowledge_docs)) if knowledge_docs else []
            }
            
            behavior.record_behavior(
                action_type='consultation',
                action_data=action_data,
                conversation_id=conversation_id,
                user_id=self.user_id,
            )
            
        except Exception as behavior_error:
            print(f"记录咨询行为失败：{behavior_error}")
