"""
消息构建器

负责构建桌游预约的响应消息
"""

from typing import Dict, Any, List
from config.constants import host_type_label, is_known, REPLY_BOOKING
from config.time_config import time_config


def is_status_question(text: str) -> bool:
    """判断用户是在查当前预约，而不是在发起新预约。"""
    normalized = (text or "").strip().replace(" ", "")
    if not normalized:
        return False
    if any(item in normalized for item in ("我要预约", "帮我预约", "想预约", "预约一场", "帮我约")) and "状态" not in normalized:
        return False
    markers = (
        "预约状态", "当前预约", "我的预约", "预约进度",
        "查预约", "预约了吗", "约了什么", "有没有预约", "约好了吗",
        "我约到哪了", "约到哪了",
    )
    return any(item in normalized for item in markers)


class MessageBuilder:
    """消息构建器"""

    def __init__(self):
        self.missing_info_prompts = {
            "start_time": "请问您想预约哪一天、几点开局？",
            "duration": "请问预计玩多久？",
            "game": "请问想玩哪款桌游？例如血染钟楼、卡卡颂、恐龙小镇。",
            "player_count": "请问一共几位玩家？",
            "host_type": "请问需要哪种主持？专业主持人、店员带玩、自助，或少儿向主持。",
            "preference": "对主持人的风格有偏好吗？没有的话可以直接说没有。",
        }

    def create_appointment_success_message(self, host: Dict[str, Any], appointment_history: Dict[str, Any]) -> str:
        summary = self._booking_summary(appointment_history)
        label = host_type_label(appointment_history.get("host_type"))
        if host.get("is_recommendation"):
            original = host.get("original_host") or {}
            return (
                f"\n{summary}主持人：{host['name']}（{label}）。预约成功！"
                f"（原指定的{original.get('name', '')}时间冲突，{host['name']}同样擅长这类局。）\n"
            )
        return f"\n{summary}主持人：{host['name']}（{label}）。预约成功！\n"

    def create_self_play_success_message(self, appointment_history: Dict[str, Any]) -> str:
        summary = self._booking_summary(appointment_history)
        return f"\n{summary}这场是自助，不安排主持人。预约成功！\n"

    def create_host_recommendation_message(self, original_host: Dict[str, Any],
                                           recommended_host: Dict[str, Any],
                                           appointment_history: Dict[str, Any],
                                           llm=None) -> str:
        game = appointment_history.get("game", "桌游")
        start_time = time_config.format_display(appointment_history.get("start_time"))
        label = host_type_label(appointment_history.get("host_type"))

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
                print(f"LLM生成拒绝消息失败: {exc}")
        return "\n好的。您可以换一个时间，或告诉我其他主持类型，我再帮您看档期。\n"

    def create_appointment_failure_message(self, host_name: str) -> str:
        if is_known(host_name):
            from services.appointment_service import AppointmentService
            host = AppointmentService().get_host_by_name(host_name)
            if host:
                return f"\n抱歉，{host_name}在这个时段没空，也没有同类型的主持人能顶上。请换个时间，或改主持类型。\n"
            return f"\n抱歉，没有找到名为「{host_name}」的主持人。请确认姓名，或改由我们按类型安排。\n"
        return "\n抱歉，这个时段没有合适的主持人空闲。请换个时间，或改成自助（如果这款游戏允许）。\n"

    def create_booking_summary(self, appointment_history: Dict[str, Any]) -> str:
        """落单前的确认摘要（等用户回复"确认"才真正写入）。"""
        game = appointment_history.get("game") or "桌游"
        players = appointment_history.get("player_count") or "-"
        start_time = time_config.format_display(appointment_history.get("start_time")) or "-"
        duration = appointment_history.get("duration") or "-"
        note = "（已按建议时长）" if appointment_history.get("duration_defaulted") else ""
        if appointment_history.get("host_type") == "self_play":
            host = "自助，不安排主持"
        else:
            host = appointment_history.get("host_name") or (
                host_type_label(appointment_history.get("host_type")) or "暂未指定"
            )
            if appointment_history.get("host_carried") and appointment_history.get("host_name"):
                host = f"{host}（沿用上次选的）"
        return (
            f"请确认预约：《{game}》，{players}人，{start_time}，时长{duration}{note}，"
            f"主持：{host}。回复「确认」我就为您锁定。"
        )

    def create_missing_info_questions(self, missing_info: List[str], appointment_history: Dict[str, Any] = None) -> str:
        questions = [self.missing_info_prompts.get(field, f"请补充{field}") for field in missing_info]
        prefix = ""
        history = appointment_history or {}
        if history.get("duration_defaulted") and "duration" not in missing_info and history.get("game"):
            prefix = f"时长先按《{history['game']}》的建议 {history.get('duration')} 安排。"
        return "\n" + prefix + " ".join(questions) + "\n"

    def create_clarify_message(self, question: str, appointment_history: Dict[str, Any] = None) -> str:
        history = appointment_history or {}
        prefix = ""
        if history.get("duration_defaulted") and history.get("game"):
            prefix = f"时长先按《{history['game']}》的建议 {history.get('duration')} 安排。"
        return "\n" + prefix + question + "\n"

    def create_status_message(self, appointment_history: Dict[str, Any], saved: Dict[str, Any] = None) -> str:
        history = appointment_history or {}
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
            from services.host_service import HostService
            host = HostService().get_host_by_id(int(host_id))
        except (TypeError, ValueError):
            return None
        except Exception as exc:
            print(f"查询主持人姓名失败: {exc}")
            return None
        if not host:
            return None
        return host.get("name")

    def _booking_summary(self, appointment_history: Dict[str, Any]) -> str:
        game = appointment_history.get("game") or "桌游"
        players = appointment_history.get("player_count")
        start_time = appointment_history.get("start_time") or ""
        duration = appointment_history.get("duration") or ""
        duration_note = "（已按建议时长安排）" if appointment_history.get("duration_defaulted") else ""
        player_text = f"{players}人，" if players else ""
        return f"已为您预约《{game}》，{player_text}{start_time}，时长{duration}{duration_note}。"
