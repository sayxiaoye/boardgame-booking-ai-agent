"""
时间配置模块

统一管理系统时间，确保所有组件使用相同的时间基准
"""

from datetime import datetime, timezone, timedelta
from typing import Any, Optional

# 周一是一周第一天
_WEEKDAYS = "一二三四五六日"


class TimeConfig:
    """时间配置类"""
    
    # 设置北京时区 (UTC+8)
    BEIJING_TZ = timezone(timedelta(hours=8))
    
    @classmethod
    def now(cls) -> datetime:
        """获取当前北京时间"""
        # 先获取UTC时间，然后转换为北京时间
        utc_now = datetime.now(timezone.utc)
        beijing_now = utc_now.astimezone(cls.BEIJING_TZ)
        return beijing_now
    
    @classmethod
    def now_naive(cls) -> datetime:
        """当前北京时间，**去掉 tzinfo**。

        `now()` 返回带时区的值（给人看、写日志）；
        但数据库的 `DateTime` 列不带时区，读出来是 naive 的 ——
        拿它做减法（"距离开局还有多久"）必须两边同口径，否则 aware/naive 相减直接抛 TypeError。
        所以凡是**和库里的时间比较/相减**，用这个。
        """
        return cls.now().replace(tzinfo=None)

    @classmethod
    def today(cls) -> datetime:
        """获取今天的日期（北京时间）"""
        return cls.now().replace(hour=0, minute=0, second=0, microsecond=0)
    
    @classmethod
    def current_date_str(cls, format_str: str = "%Y年%m月%d日") -> str:
        """获取当前日期字符串（北京时间）"""
        return cls.now().strftime(format_str)
    
    @classmethod
    def current_datetime_str(cls, format_str: str = "%Y-%m-%d %H:%M") -> str:
        """获取当前日期时间字符串（北京时间）"""
        return cls.now().strftime(format_str)
    
    @classmethod
    def parse_datetime(cls, date_str: str, format_str: str = "%Y-%m-%d %H:%M") -> Optional[datetime]:
        """解析日期时间字符串为北京时间的datetime对象"""
        try:
            dt = datetime.strptime(date_str, format_str)
            # 如果没有时区信息，假设是北京时间
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=cls.BEIJING_TZ)
            return dt
        except ValueError:
            return None
    
    @classmethod
    def format_datetime(cls, dt: datetime, format_str: str = "%Y-%m-%d %H:%M") -> str:
        """格式化datetime对象为字符串"""
        if dt.tzinfo is None:
            # 如果没有时区信息，假设是北京时间
            dt = dt.replace(tzinfo=cls.BEIJING_TZ)
        elif dt.tzinfo != cls.BEIJING_TZ:
            # 如果是其他时区，转换为北京时间
            dt = dt.astimezone(cls.BEIJING_TZ)
        
        return dt.strftime(format_str)
    
    @classmethod
    def format_display(cls, value: Any, now: Optional[datetime] = None) -> str:
        """把时间说成人话：`今天 15:00` / `明天 15:00` / `12月5日（周六）15:00`。

        **只用于念给用户听的地方**（摘要、回显、追问）。
        写库、比对一律用 `format_datetime` 的 `%Y-%m-%d %H:%M`。

        解析不了就原样返回 —— 展示层不该因为一个怪值抛错。
        """
        dt = cls._coerce(value)
        if dt is None:
            return "" if value is None else str(value)

        current = now or cls.now()
        gap = (dt.date() - current.date()).days
        clock = f"{dt.hour}:{dt.minute:02d}"

        relative = {0: "今天", 1: "明天", 2: "后天", -1: "昨天", -2: "前天"}.get(gap)
        if relative:
            return f"{relative} {clock}"
        if dt.year != current.year:
            return f"{dt.year}年{dt.month}月{dt.day}日（周{_WEEKDAYS[dt.weekday()]}）{clock}"
        return f"{dt.month}月{dt.day}日（周{_WEEKDAYS[dt.weekday()]}）{clock}"

    @classmethod
    def format_display_day(cls, value: Any, now: Optional[datetime] = None) -> str:
        """只要日期部分：`今天` / `明天` / `12月5日（周六）`。**只用于念给用户听。**"""
        dt = cls._coerce(value)
        if dt is None:
            return "" if value is None else str(value)

        current = now or cls.now()
        gap = (dt.date() - current.date()).days
        relative = {0: "今天", 1: "明天", 2: "后天", -1: "昨天", -2: "前天"}.get(gap)
        if relative:
            return relative
        if dt.year != current.year:
            return f"{dt.year}年{dt.month}月{dt.day}日（周{_WEEKDAYS[dt.weekday()]}）"
        return f"{dt.month}月{dt.day}日（周{_WEEKDAYS[dt.weekday()]}）"

    @classmethod
    def _coerce(cls, value: Any) -> Optional[datetime]:
        """把 datetime / "YYYY-MM-DD HH:MM" / ISO 串统一成 datetime，认不出就 None。"""
        if isinstance(value, datetime):
            return value
        text = str(value or "").strip()
        if not text:
            return None
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
            parsed = cls.parse_datetime(text, fmt)
            if parsed is not None:
                return parsed
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            return None

    @classmethod
    def get_business_hours(cls) -> tuple:
        """获取营业时间范围"""
        return (12, 22)  # 12:00 - 22:00
    
    @classmethod
    def is_business_time(cls, dt: Optional[datetime] = None) -> bool:
        """检查是否在营业时间内"""
        if dt is None:
            dt = cls.now()
        
        hour = dt.hour
        start_hour, end_hour = cls.get_business_hours()
        return start_hour <= hour < end_hour


# 创建全局实例
time_config = TimeConfig()
