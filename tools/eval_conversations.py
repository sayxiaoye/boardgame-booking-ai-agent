"""对话级评估：给定初始状态 + 一串用户话，断言最终状态和「轨迹」。

和 `tests/` 里的单测不同 —— 这里跑**真模型 + 真库**，断言的是这段对话走成什么样，
包括单测根本看不见的东西：**同一个问题在一次对话里问了几次**。

用法：

    .venv/Scripts/python.exe tools/eval_conversations.py             # 全跑，每条 2 遍
    .venv/Scripts/python.exe tools/eval_conversations.py --runs 1    # 快跑
    .venv/Scripts/python.exe tools/eval_conversations.py -k 放弃     # 只跑名字含关键字的
    .venv/Scripts/python.exe tools/eval_conversations.py --show-all  # 每轮回复都打出来

语料：`tests/fixtures/conversations.json`

判定：
    pass    N 遍全过
    flaky   N 遍里有输有赢 —— 模型方差，单独列出来，不要当噪声
    fail    全不过
    known   `known_fail: true` 的用例：已记录的缺陷，失败不算回归，通过反而要报喜
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEV_DB = ROOT / "data" / "boardgame_booking.db"


def _copy_dev_db():
    """把开发库复制成临时工作库，评估只写副本。

    为什么是副本而不是空库：评估要真实的主持人、知识库、游戏目录，
    空库跑出来的分数没有意义；副本既能带真实数据，又不会留痕。
    （不这么做的话，每跑一次评估就往开发库塞几十行 user_behaviors = 'eval'。）
    """
    import shutil
    import tempfile

    if not DEV_DB.exists():
        return DEV_DB
    work_dir = Path(tempfile.mkdtemp(prefix="eval-db-"))
    target = work_dir / "eval.db"
    shutil.copy2(DEV_DB, target)
    return target

sys.path.insert(0, str(ROOT))

CORPUS = ROOT / "tests" / "fixtures" / "conversations.json"


def load_cases() -> list[dict]:
    return json.loads(CORPUS.read_text(encoding="utf-8"))["cases"]


_RELATIVE = re.compile(r"^([+-])(\d+)m$")


def _resolve_relative(value):
    """`"+120m"` → `now + 2 小时`（`YYYY-MM-DD HH:MM`）。

    语料里写死的日期迟早会变成**过去**，而草稿守卫看到过去的时间会直接清掉整单 ——
    于是用例一夜之间从"通过"变成"失败"，看起来像回归，其实是夹具老了。
    `_age_minutes` 只解决 `updated_at`，`start_time` 也得跟着走。
    """
    matched = _RELATIVE.match(str(value or "").strip())
    if not matched:
        return value
    sign = 1 if matched.group(1) == "+" else -1
    when = datetime.now() + timedelta(minutes=sign * int(matched.group(2)))
    return when.strftime("%Y-%m-%d %H:%M")


def build_given(case: dict) -> dict:
    """把语料里的 given 变成可以直接 aupdate_state 的字典。"""
    given = dict(case.get("given") or {})
    age = given.pop("_age_minutes", None)
    draft = dict(given.get("draft") or {})
    if "start_time" in draft:
        draft["start_time"] = _resolve_relative(draft["start_time"])
    if age is not None:
        stamp = datetime.now() - timedelta(minutes=age)
        draft["updated_at"] = stamp.isoformat(timespec="seconds")
    if draft:
        given["draft"] = draft
    return given


# --------------------------------------------------------------------------- 断言


def check(case: dict, replies: list[str], values: dict) -> tuple[bool, list[str]]:
    exp = case.get("expect") or {}
    draft = values.get("draft") or {}
    pending = values.get("pending") or {}
    joined = "\n".join(replies)
    bad: list[str] = []

    if exp.get("draft_empty") and draft:
        bad.append(f"draft 应该清空，实际还有 {sorted(draft)}")
    for key, want in (exp.get("draft_has") or {}).items():
        if draft.get(key) != want:
            bad.append(f"draft[{key}] 期望 {want!r}，实际 {draft.get(key)!r}")
    for key in exp.get("draft_lacks") or []:
        if key in draft:
            bad.append(f"draft 不该有 {key}（实际 {draft[key]!r}）")
    if exp.get("pending_empty") and pending:
        bad.append(f"不该留下悬挂问题，实际 {len(pending)} 个")

    for phrase, cap in (exp.get("max_asks") or {}).items():
        seen = joined.count(phrase)
        if seen > cap:
            bad.append(f"「{phrase}」出现 {seen} 次，上限 {cap} 次")

    for i, words in enumerate(exp.get("replies_any") or []):
        if not words:
            continue
        if i >= len(replies):
            bad.append(f"缺少第 {i + 1} 轮回复")
        elif not any(w in replies[i] for w in words):
            bad.append(f"第 {i + 1} 轮回复应含 {words} 之一，实际：{replies[i][:60]}")
    for word in exp.get("replies_all") or []:
        if word not in joined:
            bad.append(f"回复里应出现「{word}」")
    for word in exp.get("replies_none") or []:
        if word in joined:
            bad.append(f"回复里不该出现「{word}」")

    return (not bad), bad


# --------------------------------------------------------------------------- 跑


async def run_case(case: dict, deps) -> tuple[list[str], dict]:
    from graph import build_app, conv_thread_id

    app = build_app(deps)          # 每次一个新 app：内存 checkpointer，互不传染
    cfg = {
        "configurable": {"thread_id": conv_thread_id("eval", case["name"])},
        "recursion_limit": 80,
    }
    given = build_given(case)
    if given:
        await app.aupdate_state(cfg, given)

    replies: list[str] = []
    for text in case["said"]:
        state = await app.ainvoke({"user_input": text}, cfg)
        replies.append("\n".join(state.get("replies") or []))

    final = await app.aget_state(cfg)
    return replies, dict(final.values or {})


FAIL_LOG = Path(__file__).resolve().parents[1] / "data" / "eval_failures.jsonl"


def log_failures(rows, runs: int) -> int:
    """把没全过的用例连同**实际回复**追加到 `data/eval_failures.jsonl`。

    为什么需要：终端里的「失败细节」滚过去就没了，而后台跑的 flaky 只能事后看。
    只记线索（哪句话、几遍里过几遍、回的什么），定案时不用再复跑十几遍。
    """
    written = 0
    FAIL_LOG.parent.mkdir(parents=True, exist_ok=True)
    with FAIL_LOG.open("a", encoding="utf-8") as f:
        for case, status, wins, fails in rows:
            if status in ("pass", "known-ok", "known"):
                continue
            for bad, replies in fails:
                f.write(json.dumps({
                    "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "case": case["name"],
                    "status": status,
                    "wins": wins,
                    "runs": runs,
                    "said": case["said"],
                    "bad": bad,
                    "replies": replies,
                }, ensure_ascii=False) + "\n")
                written += 1
    return written


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=2, help="每条跑几遍（默认 2）")
    parser.add_argument("-k", dest="keyword", default="", help="只跑名字含该关键字的用例")
    parser.add_argument("--show-all", action="store_true", help="打印每轮回复")
    args = parser.parse_args()

    # 诊断表写到临时文件：评估不能污染开发库的统计
    from graph import diagnostics

    tmp = Path(tempfile.mkdtemp(prefix="evalconv_")) / "diag.db"
    diagnostics.DB_PATH = str(tmp)

    from graph.ports import build_live_deps

    class _StubWeather:
        """评估不拉 MCP 子进程、不打外网；约成后只拼固定文案。"""

        async def fetch(self, city: str = "Beijing") -> str:
            return "北京今天天气晴朗，温度适宜，适合出行"

    # 用开发库的**副本**跑：评估会落单/取消，直接写开发库就是污染
    work_db = _copy_dev_db()
    try:
        deps = build_live_deps(
            user_id="eval",
            session_id="eval",
            db_path=f"sqlite:///{work_db.as_posix()}",
            weather=_StubWeather(),
        )
    except Exception as exc:
        print(f"跳过：拿不到真实依赖（{exc}）")
        return 0

    try:
        cases = [c for c in load_cases() if args.keyword in c["name"]]
        print(f"用例 {len(cases)} 条，每条跑 {args.runs} 遍\n")

        rows = []
        for case in cases:
            wins, fails = 0, []
            for _ in range(args.runs):
                replies, values = await run_case(case, deps)
                ok, bad = check(case, replies, values)
                wins += int(ok)
                if not ok:
                    fails.append((bad, replies))
                if args.show_all:
                    for i, r in enumerate(replies, 1):
                        print(f"    [{case['name']}] 第{i}轮：{r[:100]}")

            if wins == args.runs:
                status = "known-ok" if case.get("known_fail") else "pass"
            elif wins == 0:
                status = "known" if case.get("known_fail") else "FAIL"
            else:
                status = "known-flaky" if case.get("known_fail") else "flaky"
            rows.append((case, status, wins, fails))
            mark = {
                "pass": "✓", "known-ok": "✓", "FAIL": "✗",
                "flaky": "~", "known": "·", "known-flaky": "~",
            }[status]
            print(f"{mark} {case['name']:24} {status:12} {wins}/{args.runs}")

        print("\n--- 失败细节 ---")
        for case, status, wins, fails in rows:
            if status in ("pass", "known-ok", "known"):
                continue
            print(f"\n【{case['name']}】{status}")
            for bad, replies in fails[:1]:
                for line in bad:
                    print(f"  - {line}")
                print(f"  最后回复：{replies[-1][:120] if replies else '(空)'}")

        # 各状态互斥，别把 known-ok 同时算进 pass 和 known
        total = len(rows)
        passed = sum(1 for _, s, _, _ in rows if s == "pass")
        flaky = sum(1 for _, s, _, _ in rows if s in ("flaky", "known-flaky"))
        known = sum(1 for _, s, _, _ in rows if s in ("known", "known-ok"))
        failed = sum(1 for _, s, _, _ in rows if s == "FAIL")
        print(
            f"\n合计 {total} 条：pass {passed} · flaky {flaky} · fail {failed} · "
            f"known {known}"
        )
        files = log_failures(rows, args.runs)
        if files:
            print(f"失败明细已追加 {files} 条 -> {FAIL_LOG}")
        return 0 if failed == 0 else 1
    finally:
        weather = getattr(deps, "weather", None)
        if weather is not None and hasattr(weather, "stop"):
            await weather.stop()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
