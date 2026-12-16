"""对比几种策略在「这句话有没有回答我上一个问题」上的准确率。

    A 纯词表      —— 现状：`pending.read_answer()` 的 _YES/_NO 与 resume 词表
    B 纯 LLM      —— 「我问了什么 + 用户说了什么」丢给模型，只要 accept/reject/unrelated
    C 混合(朴素)  —— 词表命中就用，判不出才问 LLM
    D 混合(强信号)—— 只有"整句话就是那个词"才短路，其余全问 LLM

C 和 D 的差别就是本次评估最大的结论：**词表的误报比漏更危险** ——
漏了还能兜底，误报（"我不确定"里有个"不"）直接就错了。

用法：

    .venv/Scripts/python.exe tools/eval_pending_answers.py            # 全跑（有缓存）
    .venv/Scripts/python.exe tools/eval_pending_answers.py --no-llm   # 只跑词表
    .venv/Scripts/python.exe tools/eval_pending_answers.py --show-all # 逐条列出
    .venv/Scripts/python.exe tools/eval_pending_answers.py --fresh    # 忽略缓存重问

语料：`tests/fixtures/pending_answers.json`
缓存：`tools/.eval_cache.json`（第二次跑不再花钱）
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

CORPUS = ROOT / "tests" / "fixtures" / "pending_answers.json"
CACHE = ROOT / "tools" / ".eval_cache.json"

QUESTIONS = {
    "resume": "上次你在约《血染钟楼》6 人，2026-12-04 13:00，90分钟，还要接着这单吗？",
    "yes_no": "2026-12-04 13:00 陈屿有空，要定这位主持人吗？",
}

# 强信号：整句话（去标点）**就是**这个词，不含别的内容
STRONG_ACCEPT = {"好", "好的", "嗯", "对", "是", "要", "行", "可以", "继续", "接着", "就它", "定"}
STRONG_REJECT = {"放弃", "算了", "不了", "取消", "不要", "重来", "清空", "不约了", "不"}

PROMPT = """你是桌游店的预约助手。刚才你问了用户一个问题，现在判断用户的回话是什么意思。

你刚才问的：「{question}」
用户回的：「{text}」

只判断三选一：
- accept：接受/同意/继续
- reject：拒绝/不要了/放弃
- unrelated：没有在回答这个问题（包括问了别的事、含糊、听不出）

注意：「我不确定」「让我想想」属于 unrelated，不算拒绝。
只输出 JSON，不要解释：{{"answer": "accept|reject|unrelated"}}"""


def load_cases() -> list[dict]:
    return json.loads(CORPUS.read_text(encoding="utf-8"))["cases"]


# --------------------------------------------------------------------------- A


def lex_answer(case: dict) -> str:
    """现状：纯词表。判不出（None）算 unrelated —— 系统会继续正常分类。"""
    from boardgame_booking.graph.pending import read_answer

    if case["kind"] == "resume":
        pq = {"id": "eval", "expected": "resume_or_new", "missing": []}
    else:
        pq = {"id": "eval", "expected": "yes_no", "missing": ["start_time"]}

    got = read_answer(case["text"], pq)  # type: ignore[arg-type]
    if not got:
        return "unrelated"
    if "__resume__" in got:
        return "accept" if got["__resume__"] else "reject"
    if "__answer__" in got:
        return "accept" if got["__answer__"] else "reject"
    return "unrelated"


# --------------------------------------------------------------------------- D 的前半


def strong_answer(case: dict) -> str | None:
    core = re.sub(r"[^\w\u4e00-\u9fff]", "", case["text"])
    if core in STRONG_ACCEPT:
        return "accept"
    if core in STRONG_REJECT:
        return "reject"
    return None


# --------------------------------------------------------------------------- B


def _parse(raw: str) -> str:
    text = (raw or "").strip()
    if "```" in text:
        parts = text.split("```")
        if len(parts) > 1:
            text = parts[1]
        if text.startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        return "unrelated"
    try:
        answer = json.loads(text[start : end + 1]).get("answer", "")
    except Exception:
        return "unrelated"
    answer = str(answer).strip().lower()
    return answer if answer in {"accept", "reject", "unrelated"} else "unrelated"


async def build_judge(fresh: bool):
    from boardgame_booking.config.model_provider import create_chat_model

    llm = create_chat_model(temperature=0)
    cache: dict[str, str] = {}
    if CACHE.exists() and not fresh:
        try:
            cache = json.loads(CACHE.read_text(encoding="utf-8"))
        except Exception:
            cache = {}

    async def judge(case: dict) -> str:
        key = case["kind"] + "|" + case["text"]
        if key in cache:
            return cache[key]
        prompt = PROMPT.format(question=QUESTIONS[case["kind"]], text=case["text"])
        reply = await llm.ainvoke(prompt)
        cache[key] = _parse(getattr(reply, "content", reply))
        return cache[key]

    async def flush() -> None:
        CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")

    return judge, flush


# --------------------------------------------------------------------------- 跑分


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-llm", action="store_true", help="只跑词表")
    parser.add_argument("--show-all", action="store_true", help="逐条列出判定")
    parser.add_argument("--fresh", action="store_true", help="忽略缓存，重新问模型")
    args = parser.parse_args()

    cases = load_cases()
    results: dict[str, dict[str, int]] = {}

    def score(strategy: str, case: dict, got: str) -> None:
        row = results.setdefault(strategy, {"ok": 0, "n": 0, "calls": 0})
        row["n"] += 1
        row["ok"] += int(got == case["expect"])
        if args.show_all or got != case["expect"]:
            mark = "✓" if got == case["expect"] else "✗"
            print(f"  {mark} [{strategy:9}] {case['text']:12} 期望 {case['expect']:9} 实际 {got}")

    print(
        f"语料 {len(cases)} 条（resume {sum(c['kind'] == 'resume' for c in cases)} / "
        f"yes_no {sum(c['kind'] == 'yes_no' for c in cases)}）\n"
    )

    for case in cases:
        score("词表", case, lex_answer(case))

    if not args.no_llm:
        judge, flush = await build_judge(args.fresh)
        for case in cases:
            got = await judge(case)
            score("LLM", case, got)

            lex = lex_answer(case)
            score("混合朴素", case, lex if lex != "unrelated" else got)
            if lex == "unrelated":
                results["混合朴素"]["calls"] += 1

            strong = strong_answer(case)
            score("混合强信号", case, strong if strong else got)
            if strong is None:
                results["混合强信号"]["calls"] += 1
        await flush()

    print("\n策略          准确率    错    条数   LLM 调用")
    for name in ("词表", "LLM", "混合朴素", "混合强信号"):
        row = results.get(name)
        if not row:
            continue
        n, ok = row["n"], row["ok"]
        print(f"{name:10} {ok / n * 100:7.1f}%  {n - ok:3}  {n:5}   {row.get('calls', 0):3}")

    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
