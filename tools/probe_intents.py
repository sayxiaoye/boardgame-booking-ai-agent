"""意图边界探针：把一句话单独喂给 NLU，看 intent（和 cancel_targets）判得对不对。

为什么要有它：`eval_conversations.py` 断言的是"对话走成什么样"，
34 条用例对着 3 版提示词跑 **全部打平** —— 它测不出意图边界上的差异。
这里只做最小对立对（"还能取消吗" vs "取消吧"、"那人明天有空吗" vs "明天三点4个人"），
才看得出提示词改动到底有没有用。

用法：
    python tools/probe_intents.py                     # 当前提示词
    NLU_RULES_VARIANT=group python tools/probe_intents.py
    python tools/probe_intents.py --runs 3 --json data/probe.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

FIXTURE = ROOT / "tests" / "fixtures" / "intent_probes.json"


def _verdict(probe: dict, got: dict) -> tuple[bool, str]:
    if got.get("intent") != probe["intent"]:
        return False, f"intent={got.get('intent')}"
    want = probe.get("cancel_targets")
    if want is not None:
        have = sorted(got.get("cancel_targets") or [])
        if have != sorted(want):
            return False, f"targets={have}≠{want}"
    return True, ""


async def run(runs: int, as_json: bool) -> int:
    from boardgame_booking.config.model_provider import create_chat_model
    from boardgame_booking.graph.nlu import build_chain, understand

    probes = json.loads(FIXTURE.read_text(encoding="utf-8"))["probes"]
    chain = build_chain(create_chat_model(temperature=0))

    rows, bad = [], 0
    for probe in probes:
        results = [
            await understand(chain, probe["text"], {}, [], probe.get("clarification"))
            for _ in range(runs)
        ]
        verdicts = [_verdict(probe, r) for r in results]
        ok = all(v[0] for v in verdicts)
        bad += 0 if ok else 1
        rows.append(
            {
                "text": probe["text"],
                "expect": probe["intent"],
                "why": probe.get("why", ""),
                "ok": ok,
                "got": [r.get("intent") for r in results],
                "targets": [r.get("cancel_targets") for r in results],
                "bad_reason": verdicts[0][1] if not ok else "",
            }
        )

    if as_json:
        print(json.dumps({"total": len(probes), "bad": bad, "rows": rows}, ensure_ascii=False, indent=1))
        return 0 if bad == 0 else 1

    for row in rows:
        mark = "✓" if row["ok"] else "✗"
        print(f"{mark} {row['text']!r:24} 期望={row['expect']:14} 实得={row['got']}", end="")
        if row["targets"] and any(t is not None for t in row["targets"]):
            print(f" targets={row['targets']}", end="")
        if not row["ok"]:
            print(f"  ← {row['bad_reason']}  ({row['why']})", end="")
        print()
    print(f"\n合计 {len(probes)} 条：对 {len(probes) - bad} · 错 {bad}")
    return 0 if bad == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=1, help="每条跑几遍（看稳定性）")
    parser.add_argument("--json", action="store_true", help="输出 JSON（给 A/B 汇总用）")
    args = parser.parse_args()
    return asyncio.run(run(args.runs, args.json))


if __name__ == "__main__":
    raise SystemExit(main())
