# services/knowledge_service.py

import asyncio

import numpy as np
import faiss
from typing import List, Dict, Any, Optional
from db.db_router import DatabaseRouter, shared_router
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
    
    def __init__(self, db_path: str = 'sqlite:///data/boardgame_booking.db', router=None):
        # router 可以注入（测试 / 进程级共享）；不传就用进程级那一个
        self.db_router = router or shared_router(db_path)
        self.db = self.db_router.knowledge  # 通过router访问knowledge repository
        self.index = None
        self.document_ids = []  # 维护文档ID与索引位置的映射
        self.initialized = False
        self._built_generation: int | None = None   # 这份 index 是按哪一代数据建的
        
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
                "content": "血染钟楼是一款体量比较大的社交推理游戏。每位玩家抽到的身份都不一样，各自带着一条只有自己知道的能力，白天大家围在一起讨论、投票处决最可疑的人，夜里再按自己的能力行动；出局了也不算离开牌桌，仍然可以发言和投票，所以整局的气氛一直紧绷。主持人负责串联所有夜间行动和结算，玩家不用记规则，专心盘人和演戏就行。适合人多、爱说话、喜欢互相试探的局，一局下来往往能记住每个人的表情。",
                "category": "游戏介绍",
                "keywords": ["血染钟楼", "社交推理", "阵营", "剧本", "规则"]
            },
            {
                "content": "卡卡颂是一款拼图式的轻策略游戏。玩家轮流摸一块地形板块，把它拼到桌面地图上，再决定要不要派自己的小人去占城市、道路、修道院和农田；占住的地方要等地形拼完整才开始算分。规则几分钟就能讲完，但每次放板块都得判断“现在占哪儿、会不会被别人抢先”，属于上手毫无压力、越玩越有点小心思的类型。两个人对坐能玩得很投入，四五个人边聊边玩也热闹。",
                "category": "游戏介绍",
                "keywords": ["卡卡颂", "拼图", "德式", "米宝", "规则"]
            },
            {
                "content": "恐龙小镇是给小朋友准备的恐龙主题游戏。它是店里最没有门槛的一款：规则用大白话讲，一局里回合很短，不会让孩子干坐着等别人；主持人专门带小朋友，会把节奏放慢、随时照顾走神的那一位。重点往往不在输赢，而在让孩子愿意开口、愿意轮流、愿意跟同桌的小伙伴商量。适合学龄前到小学低年级的孩子，家长陪着一起来也很合适。",
                "category": "游戏介绍",
                "keywords": ["恐龙小镇", "儿童", "少儿", "亲子", "规则"]
            },
            {
                "content": "阿瓦隆是一款隐藏身份的阵营对抗游戏。开局每人秘密抽到身份：好人阵营里的梅林知道谁是坏人，但必须藏住自己；坏人阵营的刺客要在最后关头把梅林找出来。每轮由队长挑选队员去执行任务，全桌投票表决，任务成败的次数决定最终胜负。全程靠发言、试探和投票博弈，不需要纸笔，规则十来分钟能讲完，但每局的信息量都很大，喜欢推理和辩论的玩家会很上头，也适合团建凑一桌。",
                "category": "游戏介绍",
                "keywords": ["阿瓦隆", "阵营", "梅林", "身份", "投票", "规则"]
            },
            {
                "content": "璀璨宝石是一款收集与兑换的轻度策略游戏。玩家轮流从桌面拿宝石筹码，用筹码购买发展卡；卡牌会持续提供宝石折扣，买得越多人越省，属于典型的滚雪球式成长。谁先攒够声望点谁赢。规则简单、回合很短、几乎没有文字阅读量，第一次玩的人听两句就能上手，适合新手入门、亲子同桌，也适合熟人想轻松来一局的时候。",
                "category": "游戏介绍",
                "keywords": ["璀璨宝石", "宝石", "发展卡", "轻策略", "规则"]
            },
            {
                "content": "晴日岛是一款岛屿主题的轻中度策略游戏，节奏介于纯娱乐和硬核之间：一局里你会做几次取舍，但不至于让第一次来的人坐在那儿发呆。它既可以自助玩懂，也可以请店员先把规则带一遍；人手够的时候还能上专业主持，把节奏控得更紧。适合三个人左右、想玩点“有点想法”的游戏，又不想开局就被一堆规则淹没的时候。",
                "category": "游戏介绍",
                "keywords": ["晴日岛", "岛屿", "轻策略", "规则"]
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
                embedding = await asyncio.to_thread(embed_input, text_for_embedding)
                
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

    # ------------------------------------------------------------------
    # 增量维护：加一条/改一条/删一条，不该重建整张索引。
    # 之前每次都 `_build_vector_index()` —— 全表读 + 全量 add，
    # 文档到几百篇时改一条知识要卡 1–2 秒。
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

    def _index_consistent(self) -> bool:
        return self.index is not None and self.index.ntotal == len(self.document_ids)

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
