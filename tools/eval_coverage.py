"""语料覆盖统计：`tests/fixtures/conversations.json` 测到了什么、漏了什么。

用法：

    .venv/Scripts/python.exe tools/eval_coverage.py

看四块（只读语料，不调模型、不连库）：
1. `given`：多少条带初始状态（续用草稿场景），以及 given / draft 里各字段的分布；
2. `expect`：`eval_conversations.check()` 认识的 8 个断言键各被多少条用例用到；
3. 场景关键字：按 `said` 文本做正则匹配，粗粒度看「取消 / 确认 / 推荐 / 天气…」这类场景
   有没有语料。**只是启发式**（按词面匹配，不判断真实意图），用来发现明显缺口，不是精确分类；
4. known_fail 条数。

末尾把零覆盖项单列出来。加断言 / 加语料后对照这张表看缺哪块。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "tests" / "fixtures" / "conversations.json"

# 要和 eval_conversations.check() 认识的 expect 键保持一致
EXPECT_KEYS = (
    "draft_empty", "draft_has", "draft_lacks", "pending_empty",
    "max_asks", "replies_any", "replies_all", "replies_none",
)

# (标签, 正则) —— 粗粒度启发式
SCENARIOS = (
    ("预约创建", r"预约"),
    ("确认落单", r"确认|确定|没问题"),
    ("取消/放弃", r"取消|放弃|退订|不去了"),
    ("改/换", r"改|换"),
    ("人数", r"\d+个人|[一二三四五六七八九十]+个人|几个人|[0-9]+人"),
    ("相对时间", r"明天|今天|后天|上午|下午|晚上|\d+点|分钟|小时"),
    ("咨询/玩法", r"怎么玩|适合|规则|攻略|介绍"),
    ("存在性提问", r"有.*吗|有没有"),
    ("预约查询", r"我的预约|查.*预约|我约了"),
    ("主持类型", r"自助|店员带玩|专业主持"),
    ("主持人/档期", r"谁有空|排班|主持"),
    ("推荐", r"推荐|建议|哪个好"),
    ("天气", r"天气"),
    ("续用/继续", r"继续|接着|刚才|还是"),
)


def _count_keys(cases: list[dict], pick) -> dict:
    counts: dict[str, int] = {}
    for case in cases:
        corpus = pick(case) or {}
        for key in corpus:
            counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def collect_coverage(cases: list[dict]) -> dict:
    """数一遍语料：given / draft 字段、expect 键、场景关键字、known_fail。"""
    expect_counts = {
        key: sum(1 for case in cases if key in (case.get("expect") or {}))
        for key in EXPECT_KEYS
    }
    observed = {key for case in cases for key in (case.get("expect") or {})}
    texts = [" / ".join(str(x) for x in (case.get("said") or [])) for case in cases]
    scenarios = {
        label: sum(1 for text in texts if re.search(pattern, text))
        for label, pattern in SCENARIOS
    }
    return {
        "total": len(cases),
        "given_present": sum(1 for case in cases if case.get("given")),
        "given_absent": sum(1 for case in cases if not case.get("given")),
        "given_keys": _count_keys(cases, lambda c: c.get("given")),
        "draft_keys": _count_keys(cases, lambda c: (c.get("given") or {}).get("draft")),
        "expect_keys": expect_counts,
        "zero_expect_keys": [k for k in EXPECT_KEYS if expect_counts[k] == 0],
        "unknown_expect_keys": sorted(observed - set(EXPECT_KEYS)),
        "scenarios": scenarios,
        "zero_scenarios": [label for label, _ in SCENARIOS if scenarios[label] == 0],
        "known_fail": sum(1 for case in cases if case.get("known_fail")),
    }


def _join(counts: dict) -> str:
    return " · ".join(f"{k}={v}" for k, v in counts.items()) or "（无）"


def render(coverage: dict) -> str:
    lines = [f"语料：{CORPUS.relative_to(ROOT).as_posix()}（{coverage['total']} 条）", ""]

    lines.append("[1] 初始状态 given")
    lines.append(
        f"  带 given：{coverage['given_present']} 条（续用草稿场景） · "
        f"不带：{coverage['given_absent']} 条"
    )
    lines.append(f"  given 键：{_join(coverage['given_keys'])}")
    lines.append(f"  draft 键：{_join(coverage['draft_keys'])}")
    lines.append("")

    lines.append("[2] 断言 expect（check() 认识的键）")
    lines.append(f"  {_join(coverage['expect_keys'])}")
    if coverage["unknown_expect_keys"]:
        lines.append(f"  未登记的 expect 键（check() 不认识？）：{coverage['unknown_expect_keys']}")
    lines.append("")

    lines.append("[3] 场景关键字（said 文本正则启发式）")
    lines.append(f"  {_join(coverage['scenarios'])}")
    lines.append("")

    lines.append(f"[4] known_fail：{coverage['known_fail']} 条")
    lines.append("")

    lines.append("零覆盖清单：")
    if coverage["zero_expect_keys"]:
        lines.append(f"  - 断言：{'、'.join(coverage['zero_expect_keys'])}")
    else:
        lines.append("  - 断言：无")
    if coverage["zero_scenarios"]:
        lines.append(f"  - 场景：{'、'.join(coverage['zero_scenarios'])}")
    else:
        lines.append("  - 场景：无")
    return "\n".join(lines)


def main() -> int:
    cases = json.loads(CORPUS.read_text(encoding="utf-8"))["cases"]
    print(render(collect_coverage(cases)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
