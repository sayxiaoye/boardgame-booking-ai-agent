"""标定知识库检索阈值：先看数据，再动 `MIN_SCORE`。

背景（待办 2026/12/09_22:41:56）：短查询对短文档只有 0.47，被 0.6 的阈值挡掉；
同一条文档换个问法又过线。到底是阈值错了，还是向量检索本身不够，得先把
「不同阈值下漏答多少 / 误答多少」摆出来。

用法：
    python tools/eval_kb_retrieval.py            # 向量 + 词法兜底（不调 LLM，免费）
    python tools/eval_kb_retrieval.py --llm      # 加 LLM 判官（低于阈值时才问，约 1 次/条）
    python tools/eval_kb_retrieval.py --refresh  # 忽略缓存重新算分

指标口径（`tests/fixtures/kb_queries.json` 的标注为准）：
    漏答 = 该答的（expect 有值）没答出来
    答错 = 答了，但 top1 不是 expect 那一篇
    误答 = 不该答的（expect=null）答了
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

FIXTURE = ROOT / "tests" / "fixtures" / "kb_queries.json"
CACHE = ROOT / "data" / ".eval_kb_cache.json"
DB = ROOT / "data" / "boardgame_booking.db"


def load_fixture():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return data["queries"]


async def collect(queries, refresh: bool):
    """每条形如 {"q","expect","top":[{"id","score"}]}，缓存到 data/.eval_kb_cache.json。"""
    from boardgame_booking.services.knowledge_service import KnowledgeService

    svc = KnowledgeService(f"sqlite:///{DB}")
    await svc.initialize()

    cache = {}
    if CACHE.exists() and not refresh:
        cache = json.loads(CACHE.read_text(encoding="utf-8"))
    docs_hash = str(len(svc.get_all_documents()))
    if cache.get("_docs") != docs_hash:
        cache = {}

    out = []
    for item in queries:
        q = item["q"]
        if q in cache.get("scores", {}):
            out.append({**item, "top": cache["scores"][q]})
            continue
        # min_score=0：要的是"过线之前"的分数，才能看差多少
        kept, meta = await svc.search_with_meta(q, top_k=3, min_score=0.0)
        top = [{"id": int(d["id"]), "score": round(float(d.get("score") or 0), 4)} for d in kept]
        out.append({**item, "top": top})
        cache.setdefault("scores", {})[q] = top
        cache["_docs"] = docs_hash
        CACHE.parent.mkdir(exist_ok=True)
        CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def score_rule(rows, decide, cut: float):
    """通用打分：decide(row, cut) -> 答 or 不答。"""
    miss = wrong = false_accept = right = 0
    for row in rows:
        answered = decide(row, cut)
        expect = row["expect"]
        top1 = (row["top"][0]["id"] if row["top"] else None)
        if expect is None:
            if answered:
                false_accept += 1
            continue
        if not answered:
            miss += 1
        elif top1 == expect:
            right += 1
        else:
            wrong += 1
    return {"right": right, "miss": miss, "wrong": wrong, "false_accept": false_accept}


def fmt(name, m, n_pos, n_neg):
    return (f"{name:26} 答对 {m['right']:2}/{n_pos}  漏答 {m['miss']:2}  "
            f"答错 {m['wrong']:2}  误答 {m['false_accept']:2}/{n_neg}")


def kw_hit(query: str, doc: dict) -> bool:
    """词法兜底：问题里出现文档的关键词（双向包含）。"""
    kws = doc.get("keywords") or []
    if isinstance(kws, str):
        try:
            kws = json.loads(kws)
        except Exception:
            kws = [kws]
    for kw in kws:
        kw = str(kw).strip()
        if len(kw) >= 2 and (kw in query or query in kw):
            return True
    return False


def two_gram_hit(query: str, doc: dict) -> bool:
    text = str(doc.get("content") or "") + "".join(doc.get("keywords") or [])
    grams = {query[i:i + 2] for i in range(len(query) - 1)}
    grams = {g for g in grams if all("\u4e00" <= c <= "\u9fff" for c in g)}
    return any(g in text for g in grams)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", action="store_true", help="低于阈值时问一次模型：这条知识能回答吗")
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()

    queries = load_fixture()
    rows = await collect(queries, args.refresh)

    from boardgame_booking.services.knowledge_service import KnowledgeService
    svc = KnowledgeService(f"sqlite:///{DB}")
    await svc.initialize()
    by_id = {int(d["id"]): d for d in svc.get_all_documents()}

    n_pos = sum(1 for r in rows if r["expect"] is not None)
    n_neg = len(rows) - n_pos
    print(f"\n样本：{len(rows)} 条（该答 {n_pos} / 不该答 {n_neg}）\n")

    print("── ① 只看阈值 ──")
    best = None
    for i in range(40, 71, 2):
        cut = i / 100
        m = score_rule(rows, lambda r, c: bool(r["top"]) and r["top"][0]["score"] >= c, cut)
        err = m["miss"] + m["wrong"] + m["false_accept"]
        print(fmt(f"cut={cut:.2f}", m, n_pos, n_neg) + f"  合计错 {err}")
        if best is None or err < best[1]:
            best = (cut, err)
    print(f"→ 单看阈值，最好的是 cut={best[0]:.2f}（错 {best[1]} 条）")

    print("\n── ② 阈值 + 词法兜底（低于阈值时看关键词命中）──")
    for cut in (0.5, 0.55, 0.6):
        def decide(r, c, fn=kw_hit):
            if not r["top"]:
                return False
            top = r["top"][0]
            if top["score"] >= c:
                return True
            doc = by_id.get(top["id"]) or {}
            return fn(r["q"], doc)
        m = score_rule(rows, decide, cut)
        print(fmt(f"cut={cut:.2f} + 关键词", m, n_pos, n_neg))
        m2 = score_rule(rows, lambda r, c: bool(r["top"]) and (r["top"][0]["score"] >= c or two_gram_hit(r["q"], by_id.get(r["top"][0]["id"]) or {})), cut)
        print(fmt(f"cut={cut:.2f} + 2-gram", m2, n_pos, n_neg))

    if args.llm:
        from boardgame_booking.config.model_provider import create_chat_model
        llm = create_chat_model(temperature=0)

        async def judge(q: str, doc: dict) -> bool:
            body = str(doc.get("content") or "")[:300]
            prompt = ("用户问题：" + q + "；知识条目：" + body +
                      "；这条知识能回答用户的问题吗？只回答「能」或「不能」。")
            resp = await llm.ainvoke(prompt)
            return "不能" not in str(getattr(resp, "content", resp))[:6]

        need = {}
        for r in rows:
            for cand in r["top"][:2]:
                if cand["score"] < 0.6:
                    need[(r["q"], cand["id"])] = cand["id"]

        verdict = {}
        t0 = time.time()
        for key in need:
            verdict[key] = await judge(key[0], by_id.get(key[1]) or {})
        elapsed = time.time() - t0
        print()
        print(f"── ③ 阈值 + LLM 判官（{len(need)} 次调用，{elapsed:.1f}s，均 {elapsed/max(len(need),1):.2f}s/次）──")

        for cut in (0.5, 0.55, 0.6):
            def keep_top1(r, c):
                if not r["top"]:
                    return False
                top = r["top"][0]
                return top["score"] >= c or verdict.get((r["q"], top["id"]), False)
            m = score_rule(rows, keep_top1, cut)
            print(fmt(f"cut={cut:.2f} + LLM(top1)", m, n_pos, n_neg))

            def keep_top2(r, c):
                return any(x["score"] >= c or verdict.get((r["q"], x["id"]), False)
                           for x in r["top"][:2])
            m2 = score_rule(rows, keep_top2, cut)
            print(fmt(f"cut={cut:.2f} + LLM(top2)", m2, n_pos, n_neg))

    print("\n── 低于阈值的样本明细（看差多少）──")
    for r in rows:
        if not r["top"]:
            continue
        top = r["top"][0]
        if top["score"] >= 0.6:
            continue
        print(f"  {r['q']!r:22} top1={top['id']}({top['score']:.3f}) 应={r['expect']}"
              f"  kw命中={kw_hit(r['q'], by_id.get(top['id']) or {})}")


if __name__ == "__main__":
    asyncio.run(main())