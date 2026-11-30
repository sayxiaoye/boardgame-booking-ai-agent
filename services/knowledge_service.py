# services/knowledge_service.py

import numpy as np
import faiss
from typing import List, Dict, Tuple, Optional
from db.db_router import DatabaseRouter
from .text_embedding import embed_input
import logging

logger = logging.getLogger(__name__)

# 相似度下限：低于这个分数的片段不进 prompt —— 宁可比 top_k 少，也不要凑满。
#
# 0.6 是**初定的测试值**，不是上线参数。依据是 10 篇文档 / 16 个问题的实测分布：
#   有答案的 8 个问题 top1 落在 0.763–0.864，没有答案的 8 个落在 0.452–0.577。
# 文档变多、问题变长变委婉之后分布会移动，上线前要用真实问题重新标定。
MIN_SCORE = 0.6


class KnowledgeService:
    """知识库服务类 - 结合数据库存储和向量检索"""
    
    def __init__(self, db_path: str = 'sqlite:///data/smart_appointment.db'):
        # 使用统一的DatabaseRouter，符合架构设计
        self.db_router = DatabaseRouter(db_path)
        self.db = self.db_router.knowledge  # 通过router访问knowledge repository
        self.index = None
        self.document_ids = []  # 维护文档ID与索引位置的映射
        self.initialized = False
        
        # 默认知识库内容
        self.default_knowledge = [
            {
                "content": "桌游店每天 12:00 到 22:00 营业，全年无休。建议提前预约桌位和主持人。",
                "category": "营业时间",
                "keywords": ["营业时间", "开门", "关门", "几点", "时间"]
            },
            {
                "content": "收费分为开桌和主持两部分。开桌费 68 元/小时，自助不再另收主持费。店员带玩 88 元/场，专业主持人 168 元/场，少儿向主持 128 元/场。",
                "category": "收费",
                "keywords": ["价格", "收费", "多少钱", "开桌", "主持费"]
            },
            {
                "content": "主持方式有四种：专业主持人负责规则讲解和控场，适合血染钟楼、阿瓦隆这类重策略或阵营局；店员带玩适合卡卡颂、璀璨宝石等入门局；自助只提供桌和游戏，不安排专人；少儿向主持负责恐龙小镇这类儿童局。",
                "category": "主持方式",
                "keywords": ["主持人", "专业主持", "店员带玩", "自助", "少儿", "主持"]
            },
            {
                "content": "门店位于北京海淀区中关村大街27号，地铁 2 号线 A 口向北步行 100 米。",
                "category": "门店地址",
                "keywords": ["地址", "门店信息", "到达方式", "交通"]
            },
            {
                "content": "血染钟楼适合 5 到 12 人，建议 90 分钟，必须由专业主持人控场。玩家分镇民和邪恶阵营，通过发言和投票找出恶魔。",
                "category": "游戏介绍",
                "keywords": ["血染钟楼", "人数", "时长", "规则", "剧本"]
            },
            {
                "content": "卡卡颂适合 2 到 5 人，建议 45 分钟，可以自助，也可以请店员带玩。玩家轮流放置地形板块，用米宝占领城市、道路和修道院得分。",
                "category": "游戏介绍",
                "keywords": ["卡卡颂", "人数", "自助", "规则", "德式"]
            },
            {
                "content": "恐龙小镇适合 2 到 5 名儿童或亲子，建议 40 分钟，只提供少儿向主持。规则口语化，节奏较慢。",
                "category": "游戏介绍",
                "keywords": ["恐龙小镇", "儿童", "少儿", "亲子", "规则"]
            },
            {
                "content": "主持人按类型排班。点名的主持人如果该时段没空，系统会在同一主持类型里推荐专长接近的人，确认后才落单。",
                "category": "预约政策",
                "keywords": ["主持人", "排班", "推荐", "改约", "空档"]
            },
            {
                "content": "如需取消或更改预约，请提前至少 2 小时通知。临时取消可能收取开桌费。",
                "category": "预约政策",
                "keywords": ["取消", "更改", "改期", "退约", "政策"]
            },
            {
                "content": "会员充值 500 元送 50 元，充值 1000 元送 150 元。会员可优先预约热门主持人和周末场次。",
                "category": "会员服务",
                "keywords": ["会员", "充值", "优惠", "折扣", "优先"]
            }
        ]

    async def initialize(self):
        """初始化知识库服务"""
        try:
            # 检查数据库中是否已有数据
            existing_docs = self.db.get_all_documents()
            
            if not existing_docs:
                logger.info("数据库为空，初始化默认知识库")
                await self._create_default_knowledge()
            else:
                logger.info(f"从数据库加载了 {len(existing_docs)} 条知识")
            
            # 构建向量索引
            await self._build_vector_index()
            self.initialized = True
            logger.info("知识库服务初始化完成")
            
        except Exception as e:
            logger.error(f"知识库服务初始化失败: {e}")
            raise

    async def _create_default_knowledge(self):
        """创建默认知识库"""
        for knowledge in self.default_knowledge:
            try:
                # 生成嵌入向量
                text_for_embedding = f"{knowledge['content']} {' '.join(knowledge['keywords'])}"
                embedding = embed_input(text_for_embedding)
                
                # 保存到数据库
                self.db.add_document(
                    content=knowledge['content'],
                    category=knowledge['category'],
                    keywords=knowledge['keywords'],
                    embedding=embedding
                )
                logger.debug(f"添加默认知识: {knowledge['content'][:50]}...")
                
            except Exception as e:
                logger.error(f"添加默认知识失败: {e}")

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
                    embedding = embed_input(text_for_embedding)
                    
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

        except Exception as e:
            logger.error(f"构建向量索引失败: {e}")
            raise

    async def search(self, query: str, top_k: int = 3, category: Optional[str] = None,
                     min_score: Optional[float] = None) -> List[Dict]:
        """搜索相关文档。

        `min_score` 缺省用模块常量 MIN_SCORE：低于它的片段直接丢掉，
        所以返回条数可能少于 top_k —— top_k 是上限，不是配额。
        """
        if not self.initialized or self.index is None:
            logger.warning("知识库服务未初始化或索引不可用")
            return []

        cut = MIN_SCORE if min_score is None else min_score

        try:
            # 生成查询的嵌入向量
            query_embedding = embed_input(query)
            query_array = np.array([query_embedding]).astype('float32')
            
            # 向量搜索
            scores, indices = self.index.search(query_array, min(top_k * 2, len(self.document_ids)))  # 多检索一些候选
            
            results = []
            for score, idx in zip(scores[0], indices[0]):
                if idx < len(self.document_ids):
                    if float(score) < cut:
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
            
            return results
            
        except Exception as e:
            logger.error(f"搜索知识库失败: {e}")
            return []

    async def add_document(self, content: str, category: str, keywords: List[str] = None) -> bool:
        """添加新文档"""
        try:
            if keywords is None:
                keywords = []
            
            # 生成嵌入向量
            text_for_embedding = f"{content} {' '.join(keywords)}"
            embedding = embed_input(text_for_embedding)
            
            # 保存到数据库
            doc_id = self.db.add_document(content, category, keywords, embedding)
            
            # 重建索引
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
                embedding = embed_input(text_for_embedding)
            
            # 更新数据库
            success = self.db.update_document(doc_id, content, category, keywords, embedding)
            
            if success and embedding is not None:
                # 重建索引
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
                # 重建索引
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
