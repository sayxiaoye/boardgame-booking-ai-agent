"""看最近几轮的诊断分布。

    .venv/Scripts/python.exe tools/turn_stats.py            # 默认 7 天
    .venv/Scripts/python.exe tools/turn_stats.py 30         # 最近 30 天

回答的问题：
  - 意图分布：多少是问题、多少是预约
  - 走了哪条路：db / kb / both / none —— "none" 变多说明有环节在漏答
  - 检索分数：kb 路径的 min/p50/p90/max —— 调阈值的依据
  - 缺哪类信息：intent / entity / when
  - 为什么结束：stop_reason（cancel / clarify_asked / pending_answered …），
    没有它就只能靠"这轮没回复"去猜
  - 约成后天气：weather（ok / no_city / upstream / timeout / error / skip / -；旧数据可能有 fail）
  - 每轮耗时：elapsed_ms 的 min/p50/p95/max（毫秒，chat 入口开始 → end_turn 前）
  - LLM 调用次数：llm_calls 的 min/p50/p95/max（聊天模型 on_chat_model_start 计数，不含 embedding）
  - LLM 失败分类：llm_error（timeout / rate_limit / auth / other；没失败为 -）
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from boardgame_booking.graph import diagnostics


def main() -> None:
    days = int(sys.argv[1]) if len(sys.argv) > 1 else diagnostics.KEEP_DAYS
    data = diagnostics.summary(days=days)
    print(json.dumps(data, ensure_ascii=False, indent=2))

    if data["turns"] == 0:
        print("\n（还没有记录：跑几句对话再看）")


if __name__ == "__main__":
    main()
