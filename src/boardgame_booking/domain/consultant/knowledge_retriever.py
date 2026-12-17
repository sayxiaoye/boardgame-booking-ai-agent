"""
知识检索器

负责从知识库中检索相关信息
"""

import logging
from typing import List, Dict, Any

from boardgame_booking.domain.common.llm_errors import record_llm_error
from boardgame_booking.services.knowledge_service import MIN_SCORE

logger = logging.getLogger(__name__)

# 低于这个分数不是"没答案"，而是"向量分不清"：短问题对长文档天然偏低。
# 实测 48 条标注里，该答的最惨只有 0.456，不该答的最高 0.536 —— 单靠阈值切不开。
# 所以低于阈值时**问一次模型**：这条知识能不能回答这个问题。


class KnowledgeRetriever:
    """知识检索器"""

    def __init__(self, llm=None):
        from boardgame_booking.services import provider
        self.knowledge_service = provider.knowledge()
        self.llm = llm          # None = 不判官，退回纯阈值（测试/降级场景）
        self.kb_initialized = False
    
    async def initialize(self):
        """初始化知识库服务"""
        if not self.kb_initialized:
            await self.knowledge_service.initialize()
            self.kb_initialized = True
            print("✅ 咨询助手知识库服务已初始化")
    
    async def search_knowledge(self, query: str, top_k: int = 3) -> List[Dict[str, Any]]:
        """搜索相关知识"""
        docs, _ = await self.search_knowledge_with_meta(query, top_k=top_k)
        return docs

    async def search_knowledge_with_meta(self, query: str, top_k: int = 3):
        """搜索 + 返回诊断元信息（阈值、候选数、被挡掉的最高分）。

        两段式：先看分数（够了直接用），分数不够再让模型判一次"这条知识能不能回答"。
        判官只在**低于阈值**时调用，不是每次咨询都问。
        """
        # 确保知识库已初始化
        if not self.kb_initialized:
            await self.initialize()

        # min_score=0：分数由这里决定用不用，不要在半路丢掉候选
        candidates, meta = await self.knowledge_service.search_with_meta(
            query, top_k=top_k, min_score=0.0
        )
        meta["gate"] = "score"

        relevant_docs: List[Dict[str, Any]] = []
        if candidates:
            top = candidates[0]
            if float(top.get("score") or 0) >= MIN_SCORE:
                relevant_docs = [d for d in candidates if float(d.get("score") or 0) >= MIN_SCORE][:top_k]
            else:
                verdict = await self._model_can_answer(query, top)
                meta["gate"] = "model"
                meta["judged_score"] = round(float(top.get("score") or 0), 3)
                meta["judged_ok"] = verdict
                if verdict:
                    relevant_docs = [top]
        meta["kept"] = len(relevant_docs)

        # 记录检索日志
        self._log_search_results(query, relevant_docs)

        return relevant_docs or [], meta

    async def _model_can_answer(self, query: str, doc: Dict[str, Any]) -> bool:
        """低于阈值时问一次模型：这条知识能不能回答这个问题？"""
        if self.llm is None:
            return False
        body = str(doc.get("content") or "")[:300]
        prompt = (
            "用户问题：" + query + "；知识条目：" + body +
            "；这条知识能回答用户的问题吗？只回答「能」或「不能」。"
        )
        try:
            resp = await self.llm.ainvoke(prompt)
            return "不能" not in str(getattr(resp, "content", resp))[:6]
        except Exception as exc:            # 判官自己坏了，不能连累检索
            record_llm_error(exc)
            logger.warning("知识相关性判定失败，退回纯阈值：%s", exc)
            return False
    
    def _log_search_results(self, query: str, relevant_docs: List[Dict[str, Any]]):
        """记录搜索结果日志"""
        if relevant_docs:
            print(f"🔍 知识库检索结果 (查询: '{query}'):")
            for i, doc in enumerate(relevant_docs, 1):
                score = doc.get('score', 0)
                category = doc.get('category', '未知')
                content = doc.get('content', '')[:80]
                print(f"  {i}. [相关度:{score:.3f}] [分类:{category}] {content}...")
            print(f"📊 知识库统计: 共检索到 {len(relevant_docs)} 条相关知识")
        else:
            print(f"⚠️ 知识库检索: 未找到与 '{query}' 相关的知识")
