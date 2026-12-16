# services/knowledge_service.py

import asyncio

import numpy as np
import faiss
from typing import List, Dict, Any, Optional
from boardgame_booking.config.paths import DEFAULT_DSN
from boardgame_booking.db.db_router import DatabaseRouter, shared_router
from .text_embedding import embed_input
import logging

logger = logging.getLogger(__name__)

# 相似度下限：低于这个分数的片段不进 prompt —— 宁可比 top_k 少，也不要凑满。
#
# 0.6 是**初定的测试值**，不是上线参数。依据是 10 篇文档 / 16 个问题的实测分布：
#   有答案的 8 个问题 top1 落在 0.763–0.864，没有答案的 8 个落在 0.452–0.577。
# 文档变多、问题变长变委婉之后分布会移动，上线前要用真实问题重新标定。
# 0.60 → 0.55：`tools/eval_kb_retrieval.py` 在 48 条标注查询上实测，
# 0.60 会挡掉 8 条该答的（"梅林是谁" 只有 0.456），而负例最高只到 0.536。
# 0.55 之下再交给 `domain/consultant/knowledge_retriever.py` 的模型判官兜底。
MIN_SCORE = 0.55


class KnowledgeUnavailable(RuntimeError):
    """检索/索引真的坏了 —— 与"没查到"是两件事。

    以前这两种情况都返回 `([], meta)`，上层只能一律回"没有相关资料"：
    用户被告知"店里没有这个信息"，其实是系统故障。现在故障会抛这里，
    调用方可以回"暂时查不了，请稍后再试"。
    """


class KnowledgeService:
    """知识库服务类 - 结合数据库存储和向量检索"""

    # 进程内"索引代次"：任何一次写入成功后 +1。
    #
    # 为什么需要它：FAISS 索引是**实例状态**，而实例不止一个 ——
    # `api/knowledge` 每请求建一个、`graph/ports.py` 给每个用户再建一个。
    # 没有代次时，一边写入只重建"自己那份"索引，另一边（咨询链路）永远停在旧索引上，
    # 表现就是"管理页搜得到，聊天搜不到"。
    _generation: int = 0

    @classmethod
    def _bump(cls) -> None:
        """写入成功后调用：让所有实例的索引作废，谁下次搜索谁重建。"""
        cls._generation += 1
    
    def __init__(self, db_path: str = DEFAULT_DSN, router=None):
        # router 可以注入（测试 / 进程级共享）；不传就用进程级那一个
        self.db_router = router or shared_router(db_path)
        self.db = self.db_router.knowledge  # 通过router访问knowledge repository
        self.index = None
        self.document_ids = []  # 维护文档ID与索引位置的映射
        self.initialized = False
        self._built_generation: int | None = None   # 这份 index 是按哪一代数据建的
        
        # 默认知识库内容

    async def initialize(self):
        """初始化知识库服务。

        **幂等**：实例现在是进程级共享的（`services.provider`），
        启动时建过一次之后，咨询链路再调不该重建索引 —— 那是一次全量 embedding + FAISS 重建。
        """
        if self.initialized:
            return

        try:
            # 检查数据库中是否有数据
            existing_docs = self.db.get_all_documents()
            
            if not existing_docs:
                # 读路径不写库：种子由 bootstrap.seed_all() 在启动期写入
                logger.error("知识表为空：启动期是否漏了 bootstrap.seed_all()？")
            else:
                logger.info("从数据库加载了 %s 条知识", len(existing_docs))
            
            # 构建向量索引
            await self._build_vector_index()
            self.initialized = True
            logger.info("知识库服务初始化完成")
            
        except Exception as e:
            logger.error(f"知识库服务初始化失败: {e}")
            raise

    # ------------------------------------------------------------------
    # 增量维护：加一条/改一条/删一条，不该重建整张索引。
    # ------------------------------------------------------------------

    def _index_pos(self, doc_id) -> Optional[int]:
        try:
            return self.document_ids.index(doc_id)
        except ValueError:
            return None

    def _index_add(self, doc_id, embedding) -> bool:
        """把一条向量追加进索引；索引不可用/维度不符就返回 False（调用方回退全量重建）。"""
        if self.index is None or embedding is None:
            return False
        vector = np.array([embedding]).astype("float32")
        if vector.shape[1] != self.index.d:
            return False
        self.index.add(vector)
        self.document_ids.append(doc_id)
        self._built_generation = KnowledgeService._generation
        return True

    def _index_remove(self, doc_id) -> bool:
        """从索引里删掉一条；faiss 会把后面的向量前移，所以同步 pop 同一个位置。"""
        if self.index is None:
            return False
        pos = self._index_pos(doc_id)
        if pos is None:
            return False
        self.index.remove_ids(np.array([pos], dtype="int64"))
        self.document_ids.pop(pos)
        self._built_generation = KnowledgeService._generation
        return True

    async def _build_vector_index(self):
        """构建向量索引"""
        try:
            documents = self.db.get_all_documents()
            if not documents:
                logger.warning("没有文档可用于构建索引")
                return

            embeddings = []
            self.document_ids = []
            
            for doc in documents:
                if doc.get('embedding'):
                    embeddings.append(doc['embedding'])
                    self.document_ids.append(doc['id'])
                else:
                    # 如果没有嵌入向量，生成一个
                    logger.warning(f"文档 {doc['id']} 缺少嵌入向量，正在生成...")
                    text_for_embedding = f"{doc['content']} {' '.join(doc.get('keywords', []))}"
                    embedding = await asyncio.to_thread(embed_input, text_for_embedding)
                    
                    # 更新数据库
                    self.db.update_document(doc['id'], embedding=embedding)
                    
                    embeddings.append(embedding)
                    self.document_ids.append(doc['id'])

            if embeddings:
                # 创建FAISS索引
                embeddings_array = np.array(embeddings).astype('float32')
                dimension = embeddings_array.shape[1]
                self.index = faiss.IndexFlatIP(dimension)  # 内积相似度
                self.index.add(embeddings_array)
                logger.info(f"构建向量索引完成，包含 {len(embeddings)} 个向量")
            else:
                logger.warning("没有有效的嵌入向量，无法构建索引")

            # 记下这份索引对应的数据代次（写方法会 +1）
            self._built_generation = KnowledgeService._generation

        except Exception as e:
            logger.error(f"构建向量索引失败: {e}")
            raise

    async def search(self, query: str, top_k: int = 3, category: Optional[str] = None,
                     min_score: Optional[float] = None) -> List[Dict]:
        """搜索相关文档。

        `min_score` 缺省用模块常量 MIN_SCORE：低于它的片段直接丢掉，
        所以返回条数可能少于 top_k —— top_k 是上限，不是配额。
        """
        docs, _ = await self.search_with_meta(
            query, top_k=top_k, category=category, min_score=min_score
        )
        return docs

    async def search_with_meta(self, query: str, top_k: int = 3, category: Optional[str] = None,
                               min_score: Optional[float] = None):
        """搜索 + 返回诊断元信息。

        `best_score` 是**被阈值挡掉之前**的最高分 —— 调阈值只能靠它：
        只看得到"过线的有多高"，就永远不知道"差多少没过"。
        """
        cut = MIN_SCORE if min_score is None else min_score
        meta: Dict[str, Any] = {"cut": cut, "candidates": 0, "best_score": None, "kept": 0}

        if not self.initialized or self.index is None:
            logger.warning("知识库服务未初始化或索引不可用")
            return [], meta

        try:
            # 数据在别处被写过（另一个实例 / 管理页）？视图过期就重建。
            # 没有代次记录 = 手工构造的替身（测试里 __new__ 出来的），视为最新，不强制重建。
            built = getattr(self, "_built_generation", KnowledgeService._generation)
            if built != KnowledgeService._generation:
                logger.info(
                    "知识库索引已过期（代次 %s → %s），重建中",
                    built, KnowledgeService._generation,
                )
                await self._build_vector_index()
            # 生成查询的嵌入向量
            query_embedding = await asyncio.to_thread(embed_input, query)
            query_array = np.array([query_embedding]).astype('float32')
            
            # 向量搜索
            scores, indices = self.index.search(query_array, min(top_k * 2, len(self.document_ids)))  # 多检索一些候选
            
            results = []
            for score, idx in zip(scores[0], indices[0]):
                if idx < len(self.document_ids):
                    value = float(score)
                    meta["candidates"] += 1
                    if meta["best_score"] is None or value > meta["best_score"]:
                        meta["best_score"] = value
                    if value < cut:
                        continue      # 相关度不够，宁可少给
                    doc_id = self.document_ids[idx]
                    doc = self.db.get_document(doc_id)
                    
                    if doc:
                        # 如果指定了分类过滤
                        if category and doc.get('category') != category:
                            continue
                            
                        doc['score'] = float(score)
                        doc['rank'] = len(results) + 1
                        results.append(doc)
                        
                        # 达到所需数量就停止
                        if len(results) >= top_k:
                            break
            
            meta["kept"] = len(results)
            return results, meta

        except Exception as e:
            logger.error("搜索知识库失败: %s", e)
            raise KnowledgeUnavailable(f"检索失败：{e}") from e

    async def add_document(self, content: str, category: str, keywords: List[str] = None) -> bool:
        """添加新文档"""
        try:
            if keywords is None:
                keywords = []
            
            # 生成嵌入向量
            text_for_embedding = f"{content} {' '.join(keywords)}"
            embedding = await asyncio.to_thread(embed_input, text_for_embedding)
            
            # 保存到数据库
            doc_id = self.db.add_document(content, category, keywords, embedding)

            # 让其它实例的索引作废；自己这份**增量追加**，失败才全量重建
            KnowledgeService._bump()
            if not self._index_add(doc_id, embedding):
                await self._build_vector_index()
            
            logger.info(f"成功添加文档 {doc_id}: {content[:50]}...")
            return True
            
        except Exception as e:
            logger.error(f"添加文档失败: {e}")
            return False

    async def update_document(self, doc_id: int, content: str = None, category: str = None, keywords: List[str] = None) -> bool:
        """更新文档"""
        try:
            # 如果更新了内容或关键词，需要重新生成嵌入向量
            embedding = None
            if content is not None or keywords is not None:
                # 获取当前文档信息
                current_doc = self.db.get_document(doc_id)
                if not current_doc:
                    return False
                
                # 使用新值或保持原值
                final_content = content if content is not None else current_doc['content']
                final_keywords = keywords if keywords is not None else current_doc.get('keywords', [])
                
                # 生成新的嵌入向量
                text_for_embedding = f"{final_content} {' '.join(final_keywords)}"
                embedding = await asyncio.to_thread(embed_input, text_for_embedding)
            
            # 更新数据库
            success = self.db.update_document(doc_id, content, category, keywords, embedding)
            
            if success and embedding is not None:
                KnowledgeService._bump()
                # 先摘掉旧位置再追加；任一步失败就回退全量重建
                if not (self._index_remove(doc_id) and self._index_add(doc_id, embedding)):
                    await self._build_vector_index()
            return success
            
        except Exception as e:
            logger.error(f"更新文档失败: {e}")
            return False

    async def delete_document(self, doc_id: int, soft_delete: bool = True) -> bool:
        """删除文档"""
        try:
            success = self.db.delete_document(doc_id, soft_delete)
            
            if success:
                KnowledgeService._bump()
                if not self._index_remove(doc_id):
                    await self._build_vector_index()
            return success
            
        except Exception as e:
            logger.error(f"删除文档失败: {e}")
            return False

    def get_all_documents(self, include_inactive: bool = False) -> List[Dict]:
        """获取所有文档"""
        return self.db.get_all_documents(include_inactive)

    def get_document(self, doc_id: int) -> Dict:
        """获取指定文档"""
        return self.db.get_document(doc_id)

    def get_all_categories(self) -> List[str]:
        """获取所有分类"""
        return self.db.get_all_categories()

    def get_documents_count(self) -> int:
        """获取文档总数"""
        return self.db.get_documents_count()

    def search_by_category(self, category: str) -> List[Dict]:
        """按分类搜索文档"""
        return self.db.search_documents_by_category(category)

    def search_by_keywords(self, keywords: List[str]) -> List[Dict]:
        """按关键词搜索文档"""
        return self.db.search_documents_by_keywords(keywords)