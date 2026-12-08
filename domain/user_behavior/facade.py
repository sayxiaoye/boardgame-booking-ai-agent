"""用户行为的门面（facade）：把三个组件和一个 LLM 组合成对外的入口。

它自己**不含规则**：
  · 记录 / 读记录 → `BehaviorRecorder`
  · 模式与回访时机 → `PatternAnalyzer`
  · 偏好 → `PreferenceManager`
  · 文案 → LLM（一次 `ainvoke`，没有工具循环）

对外：`record_behavior` / `get_user_analysis` / `get_reminder_with_schedule`。

**不叫 agent**：模型在这里只负责"把模板写顺"，不决定下一步做什么 ——
按本项目的判据，那不是 agent。
"""

import logging
from typing import Dict, Any, Optional
from dotenv import load_dotenv
from config.model_provider import create_chat_model
from .behavior_recorder import BehaviorRecorder
from .pattern_analyzer import PatternAnalyzer
from .preference_manager import PreferenceManager

load_dotenv()


class UserBehaviorFacade:
    """用户行为门面：记录、分析、回访文案。"""
    
    def __init__(self):
        self.logger = logging.getLogger(__name__)
        
        # 延迟导入Services避免循环依赖
        self._user_behavior_service = None
        
        # 初始化LLM - 按照其他agent的模式
        self.llm = self._initialize_llm()
        
        # 保留原有组件以维持兼容性
        # 使用用户行为服务而不是直接访问数据库
        try:
            from services.user_behavior_service import UserBehaviorService
            self.behavior_service = UserBehaviorService()
            
            # 为保持兼容性，创建适配器版本的组件
            self.pattern_analyzer = PatternAnalyzer(self.behavior_service)
            self.behavior_recorder = BehaviorRecorder(self.behavior_service)
            self.preference_manager = PreferenceManager(self.behavior_service)
        except ImportError:
            # 向后兼容处理
            from db import DatabaseRouter
            self.db = DatabaseRouter()
            self.behavior_service = None
            self.pattern_analyzer = PatternAnalyzer(self.db.user_behavior)
            self.behavior_recorder = BehaviorRecorder(self.db.user_behavior)
            self.preference_manager = PreferenceManager(self.db.user_behavior)
    
    @property
    def user_behavior_service(self):
        """懒加载用户行为服务"""
        if self._user_behavior_service is None:
            from services.user_behavior_service import UserBehaviorService
            self._user_behavior_service = UserBehaviorService()
        return self._user_behavior_service

    def _initialize_llm(self):
        """初始化通用聊天模型"""
        return create_chat_model(temperature=0.7)
    
    def record_behavior(self, action_type: str, action_data: Dict[str, Any],
                       host_id: str = None, session_id: str = "default_session",
                       user_id: str = None) -> bool:
        """记录当前登录用户的行为。没有用户身份时不写入。"""
        if not user_id:
            self.logger.error("缺少用户身份，拒绝记录行为")
            return False
        try:
            return self.user_behavior_service.record_behavior(
                user_id=str(user_id),
                action_type=action_type,
                action_data=action_data,
                host_id=host_id,
                session_id=session_id
            )
        except Exception as e:
            self.logger.error(f"记录用户行为失败: {str(e)}")
            try:
                return bool(self.behavior_recorder.record_behavior(
                    action_type=action_type,
                    action_data=action_data,
                    host_id=host_id,
                    session_id=session_id,
                    user_id=str(user_id),
                ))
            except Exception as fallback_error:
                self.logger.error(f"回退方法也失败: {str(fallback_error)}")
                return False
    
    def get_user_analysis(self, user_id: str) -> Optional[Dict[str, Any]]:
        """获取用户分析数据"""
        try:
            preferences = self.pattern_analyzer.analyze_user_preferences(user_id)
            if not preferences:
                return None
            
            # 计算距离上次预约的天数
            last_appointment = preferences.get('last_appointment_date')
            days_since_last = None
            if last_appointment:
                from datetime import datetime
                if isinstance(last_appointment, str):
                    last_appointment = datetime.fromisoformat(last_appointment.replace('Z', '+00:00'))
                days_since_last = (datetime.now() - last_appointment).days
            
            return {
                'favorite_host_id': preferences.get('favorite_host_id'),
                'favorite_service': preferences.get('favorite_service'),
                'favorite_duration': preferences.get('favorite_duration'),
                'total_appointments': preferences.get('total_appointments'),
                'days_since_last_appointment': days_since_last,
                'should_send_reminder': self.pattern_analyzer.should_send_return_reminder(user_id)
            }
        except Exception as e:
            self.logger.error(f"获取用户分析失败: {str(e)}")
            return None
    
    def generate_reminder_message(self, user_id: str = "default_user") -> Optional[str]:
        """生成回访提醒消息"""
        try:
            return self.pattern_analyzer.generate_return_message(user_id)
        except Exception as e:
            self.logger.error(f"生成提醒消息失败: {str(e)}")
            return None

    async def generate_personalized_reminder(self, user_id: str,
                                           available_times: list = None,
                                           display_name: str = None) -> Optional[str]:
        """使用LLM生成个性化回访提醒消息"""
        try:
            self.logger.info(f"开始生成个性化提醒，用户ID: {user_id}")
            self.logger.info(f"可用时间: {available_times}")
            
            # 获取用户分析数据
            analysis = self.get_user_analysis(user_id)
            name = (display_name or "").strip() or "您"
            if not analysis or not analysis.get('favorite_host_id'):
                self.logger.info("没有找到用户偏好数据，使用默认消息")
                return f"尊敬的{name}，您好！好久没见了，要不要再约一局桌游？"

            self.logger.info(f"用户分析数据: {analysis}")

            from db import HostDBRouter
            host_db = HostDBRouter()
            host_info = host_db.get_host_by_id(analysis['favorite_host_id'])

            host_name = host_info.get('name', '您常约的主持人') if host_info else '您常约的主持人'
            specialty = host_info.get('specialty', '') if host_info else ''
            game = analysis.get('favorite_service', '桌游')
            duration = analysis.get('favorite_duration', 60)

            times_text = "、".join([t["formatted"] for t in (available_times or [])[:3]]) if available_times else "暂时没有空闲时间"

            prompt = f"""请为桌游店生成一条温暖的回访消息。

客户信息：
- 称呼：{name}
- 常约主持人：{host_name}
- 主持人专长：{specialty}
- 常玩的游戏：{game}
- 常用时长：{duration}分钟
- 主持人空闲时间：{times_text}

要求：
1. 语气亲切温暖
2. 提到主持人和常玩的游戏
3. 如果有空闲时间，自然地提及具体时间
4. 最后邀请客户再约一局
5. 控制在80字以内
6. 直接输出消息内容，不要任何标记"""
            
            self.logger.info(f"准备调用LLM，提示内容长度: {len(prompt)}")
            
            # 调用LLM生成个性化消息
            response = await self.llm.ainvoke([{"role": "user", "content": prompt}])
            generated_message = response.content.strip()
            
            self.logger.info(f"LLM生成的消息: {generated_message}")
            
            return generated_message
            
        except Exception as e:
            self.logger.error(f"LLM生成个性化提醒失败: {type(e).__name__}: {str(e)}")
            # 回退到传统方法
            return self.generate_reminder_message(user_id)

    async def get_reminder_with_schedule(self, user_id: str, display_name: str = None) -> Dict[str, Any]:
        """获取包含时间安排的完整提醒信息"""
        try:
            # 获取用户分析数据
            analysis = self.get_user_analysis(user_id)
            if not analysis or not analysis.get('favorite_host_id'):
                message = await self.generate_personalized_reminder(user_id, [], display_name)
                return {
                    "message": message,
                    "host_available_times": []
                }

            host_id = analysis['favorite_host_id']
            duration = analysis.get('favorite_duration', 60)

            from db import HostDBRouter
            from datetime import datetime, timedelta

            db = HostDBRouter()
            today = datetime.now()
            available_times = []
            
            # 检查今天从当前时间到晚上22点的空闲时段
            current_hour = datetime.now().hour
            start_hour = max(current_hour + 1, 12)

            for hour in range(start_hour, 22):
                check_time = today.replace(hour=hour, minute=0, second=0, microsecond=0)
                end_time = check_time + timedelta(minutes=duration)

                if db.is_host_available(host_id, check_time, end_time):
                    available_times.append({
                        "date": today.strftime("%Y-%m-%d"),
                        "time": f"{hour}:00",
                        "formatted": f"今天{hour}:00"
                    })
            
            # 如果今天没有空闲时间，检查明天
            if not available_times:
                tomorrow = today + timedelta(days=1)
                for hour in range(12, 22):
                    check_time = tomorrow.replace(hour=hour, minute=0, second=0, microsecond=0)
                    end_time = check_time + timedelta(minutes=duration)

                    if db.is_host_available(host_id, check_time, end_time):
                        available_times.append({
                            "date": tomorrow.strftime("%Y-%m-%d"),
                            "time": f"{hour}:00",
                            "formatted": f"明天{hour}:00"
                        })
                        if len(available_times) >= 3:  # 最多显示3个时间
                            break
            
            # 生成个性化消息
            message = await self.generate_personalized_reminder(user_id, available_times, display_name)
            
            return {
                "message": message,
                "host_available_times": available_times
            }

        except Exception as e:
            self.logger.error(f"获取提醒信息失败: {type(e).__name__}: {str(e)}")
            return {
                "message": f"尊敬的{(display_name or '').strip() or '您'}，您好！系统暂时无法查询主持人时间，请稍后再试或直接联系我们预约。",
                "host_available_times": []
            }
