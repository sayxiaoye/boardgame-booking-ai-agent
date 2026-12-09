"""
知识库管理API
"""
from fastapi import APIRouter, HTTPException, Request
from typing import List, Dict, Any, Optional
from pydantic import BaseModel

from domain.factual import hours

router = APIRouter(prefix="/api/knowledge", tags=["知识库管理"])

async def _knowledge_service(request: Request | None = None):
    """取知识库服务：**优先用 lifespan 建好的那一份**（`app.state.knowledge_service`）。

    - 有 request：复用进程级实例，不再每次请求新建一个引擎 + 一份索引；
    - 没有 request（测试 / 脚本直接调）：现建一个，行为和以前一致。

    以前这里每次请求 `KnowledgeService()`，`app.py` 又建了一份然后丢掉 ——
    现在两者合一：启动时建一次挂到 state，这里只取。
    """
    service = None
    if request is not None:
        service = getattr(request.app.state, "knowledge_service", None)

    if service is None:
        from services.knowledge_service import KnowledgeService

        service = KnowledgeService()

    if not service.initialized:
        await service.initialize()
    return service



class KnowledgeItem(BaseModel):
    """管理页表单的提交体。

    与 `web/templates/knowledge_management.html` 的 `handleAddKnowledge` /
    `handleEditKnowledge` 完全对齐：`{content, category, keywords}`。
    以前的 `{question, answer}` 是另一套更早的问答式契约，页面从来没这么发过 ——
    结果 POST/PUT 一进来就被 FastAPI 判 422，连函数体都没执行到。
    """

    content: str
    category: str = "general"
    keywords: List[str] = []


class SearchRequest(BaseModel):
    query: str
    top_k: int = 5
    category: Optional[str] = None


@router.get("/")
async def get_all_knowledge(request: Request):
    """获取所有知识条目"""
    try:
        knowledge_service = await _knowledge_service(request)
        entries = knowledge_service.get_all_documents()
        
        # 安全获取categories，避免出错
        try:
            categories = knowledge_service.get_all_categories()
        except Exception as e:
            print(f"获取categories失败: {e}")
            categories = []
        
        return {
            "documents": entries or [],
            "categories": categories or [],
            "total_count": len(entries) if entries else 0,
            "status": "success"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取知识库失败: {str(e)}")


@router.get("/{knowledge_id}")
async def get_knowledge(knowledge_id: int, request: Request):
    """获取特定知识条目"""
    try:
        knowledge_service = await _knowledge_service(request)
        entry = knowledge_service.get_document(knowledge_id)
        if not entry:
            raise HTTPException(status_code=404, detail="知识条目不存在")
        return {
            "status": "success",
            "data": entry
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取知识条目失败: {str(e)}")


@router.post("/")
async def add_knowledge(item: KnowledgeItem, request: Request):
    """添加新的知识条目"""
    try:
        knowledge_service = await _knowledge_service(request)
        result = await knowledge_service.add_document(
            content=item.content,
            category=item.category,
            keywords=item.keywords,
        )
        hours.invalidate()  # 营业时间那条知识可能刚被改
        return {
            "status": "success",
            "message": "知识条目添加成功",
            "data": result
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"添加知识条目失败: {str(e)}")


@router.put("/{knowledge_id}")
async def update_knowledge(knowledge_id: int, item: KnowledgeItem, request: Request):
    """更新知识条目"""
    try:
        knowledge_service = await _knowledge_service(request)
        result = await knowledge_service.update_document(
            doc_id=knowledge_id,
            content=item.content,
            category=item.category,
            keywords=item.keywords,
        )
        if not result:
            raise HTTPException(status_code=404, detail="知识条目不存在")
        hours.invalidate()  # 营业时间那条知识可能刚被改
        return {
            "status": "success",
            "message": "知识条目更新成功",
            "data": result
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"更新知识条目失败: {str(e)}")


@router.delete("/{knowledge_id}")
async def delete_knowledge(knowledge_id: int, request: Request):
    """删除知识条目"""
    try:
        knowledge_service = await _knowledge_service(request)
        result = await knowledge_service.delete_document(knowledge_id)
        if not result:
            raise HTTPException(status_code=404, detail="知识条目不存在")
        hours.invalidate()  # 营业时间那条知识可能刚被删
        return {
            "status": "success",
            "message": "知识条目删除成功"
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除知识条目失败: {str(e)}")


@router.post("/search")
async def search_knowledge(body: SearchRequest, request: Request):
    """搜索知识库"""
    try:
        knowledge_service = await _knowledge_service(request)
        try:
            results = await knowledge_service.search(
                body.query,
                top_k=body.top_k,
                category=body.category or None,
            )
        except Exception as exc:
            # 检索链路故障 ≠ 没搜到：给 503，让前端能提示"稍后再试"
            from services.knowledge_service import KnowledgeUnavailable

            if isinstance(exc, KnowledgeUnavailable):
                raise HTTPException(status_code=503, detail=f"知识库暂不可用：{exc}") from exc
            raise
        return {
            "status": "success",
            "query": body.query,
            "results": results,
            "total_found": len(results),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"搜索知识库失败: {str(e)}")
