"""
消息构建器

负责构建桌游预约的响应消息
"""

from typing import Dict, Any, List
from boardgame_booking.domain.common.llm_errors import record_llm_error
from boardgame_booking.domain.common.values import is_known
from boardgame_booking.domain.common.wording import host_type_choices
from boardgame_booking.config.speakers import REPLY_BOOKING
from boardgame_booking.config.host_types import host_type_label
from boardgame_booking.config.time_config import time_config


# 这个判断两边都要用（预约域判"是不是新单"，咨询域判"是不是查进度"），
# 实现放在 `domain/common/text_rules.py` —— 平级的领域不该互相 import。
from boardgame_booking.domain.common.text_rules import is_status_question  # noqa: F401


class MessageBuilder:
    """消息构建器"""

    def __init__(self):
        self.missing_info_prompts = {
            "start_time": "请问您想预约哪一天、几点开局？",
            "duration": "请问预计玩多久？",
            "game": "请问想玩哪款桌游？例如血染钟楼、卡卡颂、恐龙小镇。",
            "player_count": "请问一共几位玩家？",
            "host_type": f"请问需要哪种主持？{host_type_choices()}。",
            "preference": "对主持人的风格有偏好吗？没有的话可以直接说没有。",
        }

    def create_booking_success_message(self, host: Dict[str, Any], draft: Dict[str, Any]) -> str:
        summary = self._booking_summary(draft)
        label = host_type_label(draft.get("host_type"))
        if host.get("is_recommendation"):
            original = host.get("original_host") or {}
            return (
                f"\n{summary}主持人：{host['name']}（{label}）。预约成功！"
                f"（原指定的{original.get('name', '')}时间冲突，{host['name']}同样擅长这类局。）\n"
            )
        return f"\n{summary}主持人：{host['name']}（{label}）。预约成功！\n"

    def create_self_play_success_message(self, draft: Dict[str, Any]) -> str:
        summary = self._booking_summary(draft)
        return f"\n{summary}这场是自助，不安排主持人。预约成功！\n"

    def create_upcoming_list_message(self, bookings: List[Dict[str, Any]]) -> str:
        """我的预约（读库，跨会话有效）。"""
        if not bookings:
            return "当前没有进行中的预约。"
        nl = chr(10)
        lines = [f"{i}. {self._cancel_line(b)}" for i, b in enumerate(bookings, start=1)]
        body = nl.join(lines)
        if len(bookings) == 1:
            return f"你有一个进行中的预约：{nl}{body}"
        return f"你有 {len(bookings)} 个进行中的预约：{nl}{body}"

    # ── 取消（只描述数据库里真实发生的事，不猜、不夸大）──────────────

    def _cancel_line(self, booking: Dict[str, Any]) -> str:
        when = time_config.format_display(booking.get("start_time"))
        bits = [f"《{booking.get('game') or '桌游'}》", when]
        if booking.get("player_count"):
            bits.append(f"{booking['player_count']}人")
        host = booking.get("host_name")
        if host:
            bits.append(f"主持人{host}")
        elif booking.get("host_type") == "self_play":
            bits.append("自助")
        return "，".join(bits)

    def create_cancel_success_message(self, bookings: List[Dict[str, Any]]) -> str:
        if len(bookings) == 1:
            return f"已取消：{self._cancel_line(bookings[0])}。这段时间已经放出来了。"
        lines = "；".join(self._cancel_line(b) for b in bookings)
        return f"已取消 {len(bookings)} 个预约：{lines}。这些时间都已经放出来了。"

    def create_cancel_too_late_message(self, bookings: List[Dict[str, Any]]) -> str:
        lines = "；".join(self._cancel_line(b) for b in bookings)
        return ("距开局不足 2 小时，不能在这里取消了：" + lines +
                "。麻烦直接致电门店，我们人工帮您处理。")

    def create_cancel_candidates_message(self, candidates: List[Dict[str, Any]]) -> str:
        """多条未开局：**不猜**，列出来让用户指。"""
        nl = chr(10)
        lines = [f"{i}. {self._cancel_line(b)}" for i, b in enumerate(candidates, start=1)]
        body = nl.join(lines)
        return (f"你还有 {len(candidates)} 个未开始的预约：{nl}{body}{nl}"
                "要取消哪一个？也可以说「两个都取消」。")

    def create_no_booking_message(self) -> str:
        return "当前没有未开始的预约可以取消。"

    def create_cancel_not_found_message(self) -> str:
        return "没找到对应这一单，可以再说一下是哪一个（例如「取消第一个」）。"

    def create_host_recommendation_message(self, original_host: Dict[str, Any],
                                           recommended_host: Dict[str, Any],
                                           draft: Dict[str, Any],
                                           llm=None) -> str:
        game = draft.get("game", "桌游")
        start_time = time_config.format_display(draft.get("start_time"))
        label = host_type_label(draft.get("host_type"))

        if llm:
            try:
                prompt = f"""
你是桌游店预约助手。用户想约{original_host['name']}主持《{game}》，但{original_host['name']}在{start_time}没空。

可改约的主持人：
- 姓名：{recommended_host['name']}
- 主持类型：{label}
- 专长：{recommended_host.get('specialty', '')}

原主持人专长：{original_host.get('specialty', '')}

请生成一段80字以内的推荐，说明原主持人没空，推荐这位同类型主持人，并询问是否改约。只输出给用户看的话。
"""
                response = llm.invoke(prompt)
                generated = response.content.strip() if hasattr(response, "content") else ""
                if generated:
                    return f"\n{generated}\n"
            except Exception as exc:
                record_llm_error(exc)
                print(f"LLM生成推荐消息失败: {exc}")

        return (
            f"\n抱歉，{original_host['name']}在{start_time}没空。"
            f"{recommended_host['name']}也能做{label or '这类'}主持，这个时段有空。"
            f"要改约{recommended_host['name']}吗？\n"
        )

    def create_recommendation_declined_message(self, llm=None) -> str:
        if llm:
            try:
                prompt = "用户拒绝了推荐的桌游主持人。用60字以内表示理解，并建议换时间或重新选主持类型。只输出给用户看的话。"
                response = llm.invoke(prompt)
                generated = response.content.strip() if hasattr(response, "content") else ""
                if generated:
                    return f"\n{generated}\n"
            except Exception as exc:
                record_llm_error(exc)
                print(f"LLM生成拒绝消息失败: {exc}")
        return "\n好的。您可以换一个时间，或告诉我其他主持类型，我再帮您看档期。\n"

    def create_preferred_host_question(self, host: Dict[str, Any]) -> str:
        """候选池里有空的偏好主持人 → 先问用户，不静默选中。"""
        name = (host or {}).get("name") or "上次的主持人"
        return (
            f"上次你约的是{name}，这个时段也有空，这次还约{name}吗？"
            f"回复「好」就约{name}，说「换一位」我另找同类型有空的主持人。"
        )

    def create_preference_host_declined_message(self) -> str:
        return "好的，这次换一位主持，我再帮你找同类型有空的主持人。"

    def create_booking_failure_message(self, host_name: str) -> str:
        if is_known(host_name):
            from boardgame_booking.services import provider
            host = provider.booking().get_host_by_name(host_name)
            if host:
                return f"\n抱歉，{host_name}在这个时段没空，也没有同类型的主持人能顶上。请换个时间，或改主持类型。\n"
            return f"\n抱歉，没有找到名为「{host_name}」的主持人。请确认姓名，或改由我们按类型安排。\n"
        return "\n抱歉，这个时段没有合适的主持人空闲。请换个时间，或改成自助（如果这款游戏允许）。\n"

    def create_booking_summary(self, draft: Dict[str, Any]) -> str:
        """落单前的确认摘要（等用户回复"确认"才真正写入）。"""
        game = draft.get("game") or "桌游"
        players = draft.get("player_count") or "-"
        start_time = time_config.format_display(draft.get("start_time")) or "-"
        duration = draft.get("duration") or "-"
        note = "（已按建议时长）" if draft.get("duration_defaulted") else ""
        if draft.get("host_type") == "self_play":
            host = "自助，不安排主持"
        else:
            host = draft.get("host_name") or (
                host_type_label(draft.get("host_type")) or "暂未指定"
            )
            if draft.get("host_carried") and draft.get("host_name"):
                host = f"{host}（沿用上次选的）"
        return (
            f"请确认预约：《{game}》，{players}人，{start_time}，时长{duration}{note}，"
            f"主持：{host}。回复「确认」我就为您锁定。"
        )

    def create_missing_info_questions(
        self,
        missing_info: List[str],
        draft: Dict[str, Any] = None,
        overrides: Dict[str, str] = None,
    ) -> str:
        overrides = overrides or {}
        questions = [
            overrides.get(field) or self.missing_info_prompts.get(field, f"请补充{field}")
            for field in missing_info
        ]
        prefix = ""
        history = draft or {}
        if history.get("duration_defaulted") and "duration" not in missing_info and history.get("game"):
            prefix = f"时长先按《{history['game']}》的建议 {history.get('duration')} 安排。"
        return "\n" + prefix + " ".join(questions) + "\n"

    def create_clarify_message(self, question: str, draft: Dict[str, Any] = None) -> str:
        history = draft or {}
        prefix = ""
        if history.get("duration_defaulted") and history.get("game"):
            prefix = f"时长先按《{history['game']}》的建议 {history.get('duration')} 安排。"
        return "\n" + prefix + question + "\n"

    def create_status_message(self, draft: Dict[str, Any], saved: Dict[str, Any] = None) -> str:
        history = draft or {}
        parts = []
        if is_known(history.get("game")) or is_known(history.get("start_time")):
            bits = []
            if is_known(history.get("game")):
                bits.append(f"《{history['game']}》")
            if is_known(history.get("player_count")):
                bits.append(f"{history['player_count']}人")
            if is_known(history.get("start_time")):
                bits.append(time_config.format_display(history["start_time"]))
            host_text = self._host_text(history)
            if host_text:
                bits.append(host_text)
            parts.append("进行中的预约：" + "，".join(bits) + "。")
        if saved and (saved.get("game") or saved.get("start_time")):
            saved_bits = []
            if saved.get("game"):
                saved_bits.append(f"《{saved['game']}》")
            if saved.get("player_count"):
                saved_bits.append(f"{saved['player_count']}人")
            if saved.get("start_time"):
                saved_bits.append(time_config.format_display(saved["start_time"]))
            host_text = self._host_text(saved)
            if host_text:
                saved_bits.append(host_text)
            parts.append("最近一次已确认：" + "，".join(saved_bits) + "。")
        if not parts:
            return "\n当前没有进行中的预约，也没有已确认的场次。可以直接告诉我想玩的游戏、人数和时间。\n"
        return "\n" + "".join(parts) + "\n"

    def create_unrelated_message(self) -> str:
        return f"{REPLY_BOOKING}抱歉，我只能处理桌游预约。您可以告诉我想玩的游戏、人数、时间和主持方式。\n"

    def create_parse_error_message(self) -> str:
        return f"{REPLY_BOOKING}\n解析失败，请重试。\n"

    def create_save_failure_message(self) -> str:
        return "\n抱歉，预约保存失败，请重试。\n"

    def _host_text(self, record: Dict[str, Any]) -> str:
        """把已匹配的主持人写成姓名；自助场次没有主持人。"""
        host_type = record.get("host_type")
        if host_type in ("self_play", "自助"):
            return "自助"
        name = self._lookup_host_name(record.get("host_id"))
        if not is_known(name) and is_known(record.get("host_name")):
            name = record.get("host_name")
        label = host_type_label(host_type) if is_known(host_type) else ""
        if is_known(name) and label:
            return f"主持人：{name}（{label}）"
        if is_known(name):
            return f"主持人：{name}"
        return label

    def _lookup_host_name(self, host_id):
        if host_id in (None, "", "未知", "无", "None"):
            return None
        try:
            from boardgame_booking.services import provider
            host = provider.host().get_host_by_id(int(host_id))
        except (TypeError, ValueError):
            return None
        except Exception as exc:
            print(f"查询主持人姓名失败: {exc}")
            return None
        if not host:
            return None
        return host.get("name")

    def _booking_summary(self, draft: Dict[str, Any]) -> str:
        game = draft.get("game") or "桌游"
        players = draft.get("player_count")
        # 念给用户听的时间：和确认摘要一致用 format_display（"明天 15:00"），
        # 不再直接拼库里存的 `YYYY-MM-DD HH:MM`。
        start_time = time_config.format_display(draft.get("start_time")) or ""
        duration = draft.get("duration") or ""
        duration_note = "（已按建议时长安排）" if draft.get("duration_defaulted") else ""
        player_text = f"{players}人，" if players else ""
        return f"已为您预约《{game}》，{player_text}{start_time}，时长{duration}{duration_note}。"
