"""Embedding：进程内复用一个客户端，并把批量文本合成一次请求。

两个坑都是 2026-12-09 抓到的：

1. **每次调用都新建客户端**。原来 `embed_input()` 里直接 `create_embedding_model()` ——
   每次新建 HTTP client、重读环境变量。`find_best_match_indices()` 更糟：
   N 个候选 = N+1 次客户端构造 + N+1 次网络请求。现在客户端懒建一次，候选文本走 `embed_documents` 批量。

2. **同步调用跑在事件循环里**。`async def search_with_meta(...)` 里直接调 `embed_input()`，
   一次检索就把整个 worker 卡住（同进程的 SSE、健康检查全停）。
   异步路径请用 `aembed_input()` / `aembed_many()` —— 它们把阻塞调用丢进线程池。
   （`find_best_match_indices` 仍是同步函数，它由 domain 的同步代码调用，见 docs/todo.md。）
"""

import asyncio
import os
import pickle
import threading

import faiss
import numpy as np

from boardgame_booking.config.model_provider import create_embedding_model
from boardgame_booking.config.paths import HOST_EMBEDDINGS_FILE

_lock = threading.Lock()
_client = None


def _embeddings():
    """进程内只建一次。换 provider 需要重启进程（环境变量本就不该热改）。"""
    global _client
    if _client is None:
        with _lock:
            if _client is None:
                _client = create_embedding_model()
    return _client


def reset_client() -> None:
    """测试用：丢掉已建好的客户端。"""
    global _client
    with _lock:
        _client = None


def embed_input(input_text: str) -> list:
    """单条文本 → 向量。同步调用，异步路径请用 `aembed_input`。"""
    return _embeddings().embed_query(input_text)


def embed_many(texts: list) -> list:
    """多条文本 → 向量。一次请求，别在循环里调 `embed_input`。"""
    texts = list(texts)
    if not texts:
        return []
    return _embeddings().embed_documents(texts)


async def aembed_input(input_text: str) -> list:
    """异步路径用这个：把阻塞的 HTTP 调用挪到线程池，别卡事件循环。"""
    return await asyncio.to_thread(embed_input, input_text)


async def aembed_many(texts: list) -> list:
    return await asyncio.to_thread(embed_many, texts)


def find_best_match_indices(text: str, candidates: list) -> list:
    """按相似度返回所有候选的索引，从高到低。

    候选走**一次** `embed_documents`，查询再走**一次** `embed_query`。
    """
    if not candidates:
        return []
    candidate_embs = np.array(embed_many(candidates)).astype("float32")
    index = faiss.IndexFlatL2(candidate_embs.shape[1])
    index.add(candidate_embs)
    text_emb = np.array([embed_input(text)]).astype("float32")
    _, indices = index.search(text_emb, len(candidates))
    return indices[0][: len(candidates)].tolist()


def save_host_embeddings(embeddings, indices, path=None):
    """保存主持人嵌入向量和索引到本地"""
    path = path or str(HOST_EMBEDDINGS_FILE)
    with open(path, "wb") as f:
        pickle.dump({"embeddings": embeddings, "indices": indices}, f)


def load_host_embeddings(path=None):
    """加载本地保存的嵌入向量和索引"""
    path = path or str(HOST_EMBEDDINGS_FILE)
    if not os.path.exists(path):
        return None, None
    with open(path, "rb") as f:
        data = pickle.load(f)
        return data.get("embeddings"), data.get("indices")
